"""资源范围收敛：把客户端提交的资源 token 收敛为用户可见目录中的可信快照。

会话（EmbedChat）与定时任务共用同一套语义：不在授权目录内的数据集 / 知识库 /
技能 / MCP 条目一律丢弃，范围只能收窄，不能借此扩大权限。
"""

from __future__ import annotations

import os
from typing import Any, Dict

from sqlalchemy.ext.asyncio import AsyncSession

def has_any_resource(scope: Dict[str, Any] | None) -> bool:
    """判断范围内是否挂载了任何资源（project_name 不算资源）。"""
    source = scope or {}
    return any(
        source.get(key)
        for key in ("datasets", "knowledge_bases", "skills", "mcp_tools")
    )


async def normalize_resource_scope_for_user(
    db: AsyncSession,
    user_info: Dict[str, Any],
    raw_scope: Dict[str, Any],
) -> Dict[str, Any]:
    """把客户端提交的资源 token 收敛为指定用户可见目录中的可信快照。"""
    from app.models.knowledge import KnowledgeBaseMetadata
    from app.services.metadata_service import MetadataService
    from app.core.config import settings
    from app.services.ai.skill_resolver import get_user_personal_skills_dir
    from app.services.permission_service import PermissionService
    # 直接依赖唯一解析器，不再反向 import 端点模块（此处曾 import
    # app.api.portal.endpoints.skills.parse_skill_metadata，服务层依赖 API 层会把整棵
    # 路由依赖拖进资源收敛路径，也让「解析口径」多绕一层）
    from app.utils.skill_metadata import (
        is_skill_enabled,
        normalize_skill_scope,
        parse_skill_frontmatter,
    )
    from sqlalchemy import and_, select
    from sqlalchemy.orm import joinedload

    raw_scope = raw_scope if isinstance(raw_scope, dict) else {}
    raw_user_id = user_info.get("user_id") or user_info.get("id")
    try:
        user_id = int(raw_user_id) if raw_user_id is not None else None
    except (TypeError, ValueError):
        user_id = None
    is_admin = user_info.get("role") == "admin"
    datasets = await MetadataService.list_accessible_dataset_options(
        db, user_id=user_id, is_admin=is_admin, status=1
    )
    dataset_by_token: Dict[str, Any] = {}
    for dataset in datasets:
        for token in (
            dataset.id,
            dataset.name,
            getattr(dataset, "dataset_name", None),
        ):
            if token is not None and str(token).strip():
                dataset_by_token[str(token).strip().casefold()] = dataset

    def normalize_dataset(item: Any) -> Dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        dataset = next(
            (
                dataset_by_token.get(str(item.get(key) or "").strip().casefold())
                for key in ("id", "dataset_name", "name")
                if str(item.get(key) or "").strip().casefold() in dataset_by_token
            ),
            None,
        )
        if dataset is None:
            return None
        return {
            "id": str(dataset.id),
            "name": str(getattr(dataset, "display_name", None) or dataset.name or dataset.id),
            "dataset_name": str(dataset.name or ""),
            "description": str(getattr(dataset, "description", None) or ""),
        }

    kb_access = await PermissionService(db).get_knowledge_base_access(
        int(user_id), user_info.get("user_name")
    ) if user_id is not None else {"is_admin": False, "accessible_ids": set()}
    kb_stmt = select(KnowledgeBaseMetadata).where(KnowledgeBaseMetadata.status != "deleted")
    kb_rows = list((await db.execute(kb_stmt)).scalars().all())
    allowed_kb_ids = kb_access.get("accessible_ids")
    kb_by_token: Dict[str, Any] = {}
    for kb in kb_rows:
        if allowed_kb_ids is not None and str(kb.ragflow_dataset_id) not in allowed_kb_ids:
            continue
        for token in (kb.ragflow_dataset_id, kb.name, kb.id):
            if token is not None and str(token).strip():
                kb_by_token[str(token).strip().casefold()] = kb

    def normalize_kb(item: Any) -> Dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        kb = next(
            (
                kb_by_token.get(str(item.get(key) or "").strip().casefold())
                for key in ("id", "dataset_id", "name")
                if str(item.get(key) or "").strip().casefold() in kb_by_token
            ),
            None,
        )
        if kb is None:
            return None
        return {
            "id": str(kb.ragflow_dataset_id),
            "name": str(kb.name or kb.ragflow_dataset_id),
            "description": str(kb.description or ""),
        }

    skill_by_token: Dict[tuple[str, str], Dict[str, Any]] = {}
    forbidden_global_skill_ids: set[str] = set()
    allow_global_skills = bool(is_admin)
    if not is_admin:
        if user_id is not None:
            try:
                from app.services.ai.skills.policy import (
                    get_forbidden_skill_ids_with_resolution,
                )

                raw_forbidden, resolved = await get_forbidden_skill_ids_with_resolution(
                    user_id, global_only=True
                )
                if resolved:
                    allow_global_skills = True
                    forbidden_global_skill_ids = {
                        str(sid).strip().casefold()
                        for sid in (raw_forbidden or ())
                        if str(sid).strip()
                    }
            except Exception:
                # 权限查询失败时不能把空集当「没有禁用」；本轮资源范围直接不保留
                # 任何平台技能（个人技能不依赖这份禁用集合，仍可正常收敛）。
                allow_global_skills = False

    def collect_skills(root: str, scope_name: str, *, allow_seed: bool = False) -> None:
        if not root:
            return
        real_root = os.path.realpath(root)
        if not os.path.isdir(real_root):
            return
        if allow_seed:
            # 个人技能源可能仍是历史遗留的 .seed 布局（K8s 未修复期的产物）
            from app.services.ai.skill_resolver import iter_personal_skill_dirs

            candidates = list(iter_personal_skill_dirs(root))
        else:
            try:
                entries = os.listdir(root)
            except OSError:
                return
            candidates = [
                (skill_id, os.path.join(root, skill_id))
                for skill_id in entries
                if not skill_id.startswith(".")
            ]
        for skill_id, skill_dir in candidates:
            if scope_name == "global" and not allow_global_skills:
                continue
            if scope_name == "global" and skill_id.casefold() in forbidden_global_skill_ids:
                continue
            # 技能目录与 SKILL.md 都不允许是软链；词法路径在根内但 realpath 越界的
            # 同根挂载软链也一并拒绝，避免把自己的范围指向任意宿主文件。
            if os.path.islink(skill_dir):
                continue
            real_skill_dir = os.path.realpath(skill_dir)
            try:
                if os.path.commonpath([real_root, real_skill_dir]) != real_root:
                    continue
            except ValueError:
                continue
            skill_md = os.path.join(skill_dir, "SKILL.md")
            if os.path.islink(skill_md) or not os.path.isfile(skill_md):
                continue
            try:
                if os.path.commonpath([real_root, os.path.realpath(skill_md)]) != real_root:
                    continue
            except ValueError:
                continue
            meta = parse_skill_frontmatter(skill_id, skill_md)
            if not is_skill_enabled(meta):
                continue
            skill_by_token[(scope_name, skill_id.casefold())] = {
                "id": skill_id,
                "name": str(meta.get("name") or skill_id),
                "description": str(meta.get("description") or ""),
                "scope": scope_name,
            }

    collect_skills(str(getattr(settings, "SKILLS_DIR", "") or ""), "global")
    try:
        collect_skills(
            str(get_user_personal_skills_dir(user_info) or ""),
            "personal",
            allow_seed=True,
        )
    except Exception:
        pass

    normalized_skills: list[Dict[str, Any]] = []
    for item in raw_scope.get("skills", []) or []:
        if not isinstance(item, dict):
            continue
        skill_id = str(item.get("id") or "").strip()
        requested_scope = str(item.get("scope") or "").strip().lower()
        normalized_scope = normalize_skill_scope(requested_scope, source="resource_scope")
        if normalized_scope == "personal":
            candidates = [("personal", skill_id.casefold())]
        elif normalized_scope:
            candidates = [("global", skill_id.casefold())]
        else:
            candidates = [("global", skill_id.casefold()), ("personal", skill_id.casefold())]
        skill = next((skill_by_token.get(key) for key in candidates if skill_by_token.get(key)), None)
        if skill:
            normalized_skills.append(skill)

    from app.models.mcp import McpServer, McpToolCache

    mcp_personal_cond = and_(
        McpServer.scope == "personal",
        McpServer.user_id == int(user_id) if user_id is not None else -1,
    )
    # 会话动态挂载仅允许个人已发布 MCP；平台 MCP 走智能体版本配置
    mcp_stmt = (
        select(McpToolCache)
        .join(McpToolCache.server)
        .options(joinedload(McpToolCache.server))
        .where(
            McpToolCache.is_published == True,  # noqa: E712
            McpToolCache.is_available == True,  # noqa: E712
            mcp_personal_cond if user_id is not None else False,
        )
    )
    mcp_rows = list((await db.execute(mcp_stmt)).scalars().unique().all())
    mcp_by_token: Dict[str, Dict[str, Any]] = {}
    for row in mcp_rows:
        server = row.server
        snapshot = {
            "id": str(row.id),
            "name": str(row.tool_name or ""),
            "description": str(row.tool_description or ""),
            "server_name": str(getattr(server, "server_name", None) or "Unknown"),
            "scope": str(getattr(server, "scope", None) or "global"),
        }
        if not snapshot["name"]:
            continue
        for token in (snapshot["id"], snapshot["name"]):
            if token.strip():
                mcp_by_token[token.strip().casefold()] = snapshot

    normalized_mcp_tools: list[Dict[str, Any]] = []
    seen_mcp_names: set[str] = set()
    for item in raw_scope.get("mcp_tools", []) or []:
        if not isinstance(item, dict):
            continue
        matched = None
        for key in ("id", "name"):
            token = str(item.get(key) or "").strip().casefold()
            if token and token in mcp_by_token:
                matched = mcp_by_token[token]
                break
        if not matched:
            continue
        name = matched["name"]
        if name in seen_mcp_names:
            continue
        seen_mcp_names.add(name)
        normalized_mcp_tools.append(matched)

    return {
        "project_name": str(raw_scope.get("project_name") or "").strip()[:100],
        "datasets": [item for raw in raw_scope.get("datasets", []) or [] if (item := normalize_dataset(raw))],
        "knowledge_bases": [item for raw in raw_scope.get("knowledge_bases", []) or [] if (item := normalize_kb(raw))],
        "skills": normalized_skills,
        "mcp_tools": normalized_mcp_tools,
    }
