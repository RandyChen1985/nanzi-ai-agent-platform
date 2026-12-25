"""个人技能管理 API — agent_workspaces/{user_key}/skills/{skill_id}/

权限：仅需已登录（require_api_key），用户只能操作自己的技能，无需 skills_management 菜单权限。
路由挂载于 /api/portal/skills/personal（在 api.py 中注册为 personal_skills router）。
"""

import asyncio
import os
import shutil
import logging
import re
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile, File, Form
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_api_key
from app.utils.skill_metadata import (
    build_default_skill_md,
    get_skill_group,
    parse_skill_frontmatter,
    set_skill_group_in_file,
)
from app.core.upload_limits import (
    MAX_FILES_PER_DIRECTORY,
    SKILL_PACKAGE_MAX_BYTES,
    SKILL_PACKAGE_MAX_MB,
    count_files_under,
)
from app.core.orm import get_db_session
from app.services.ai.skill_resolver import (
    get_user_personal_skills_dir,
    iter_personal_skill_dirs,
    resolve_personal_skill_dir,
)
from app.services.skill_rename_service import (
    SkillRenameError,
    remove_skill_references,
    rename_skill,
    validate_skill_id,
)
from app.services.skill_credential_audit import audit_skill_directory
from app.services.skill_env_binding_service import (
    SkillEnvBindingError,
    SkillEnvPermissionError,
    get_skill_env_bindings,
    save_skill_env_bindings,
)
from app.services.skill_publication_service import (
    PublicationConflictError,
    PublicationNotFoundError,
    get_publication_history,
    list_my_publication_summaries,
    submit_personal_skill,
    withdraw_personal_skill_publication,
)
from app.services.skill_share_service import (
    ShareConflictError,
    ShareNotFoundError,
    SharePermissionError,
    accept_share,
    annotate_personal_skills,
    list_received_shares,
    list_sent_shares,
    reject_share,
    search_share_targets,
    share_menu_counts,
    share_skill,
    withdraw_share,
)

# 复用平台技能中的辅助函数
from app.api.portal.endpoints.skills import (
    MAX_EXTRACTED_BYTES,
    SkillCreateRequest,
    SkillEnvBindingsSaveRequest,
    FileEditRequest,
    SkillAssetCreateRequest,
    EDITABLE_TEXT_EXTENSIONS,
    _content_disposition_attachment,
    _directory_total_bytes,
    _read_upload_limited,
    parse_skill_metadata,
    get_file_tree,
    get_skill_modified_at,
    SkillGroupUpdateRequest,
    atomic_import_skill_package,
    build_skill_archive,
    extract_archive_atomically_into,
)

logger = logging.getLogger(__name__)
router = APIRouter()


async def _invalidate_personal_skill_caches(reason: str) -> None:
    """个人技能写入口统一清发现缓存并递增跨 Worker 版本号（失败不阻断主流程）。"""
    try:
        from app.services.ai.runtime.agentscope.workspace import (
            invalidate_skill_discovery_cache_globally,
        )

        await invalidate_skill_discovery_cache_globally(reason=reason)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# 内部辅助：推导并校验个人技能目录
# ---------------------------------------------------------------------------

def _get_personal_skills_root(user_info: dict) -> str:
    """获取当前用户的个人技能根目录，不存在则自动创建。"""
    skills_dir = get_user_personal_skills_dir(user_info)
    if not skills_dir:
        raise HTTPException(status_code=400, detail="无法解析用户工作区，请确认账号信息完整")
    os.makedirs(skills_dir, exist_ok=True)
    return skills_dir


def _validate_personal_skill_path(
    user_info: dict,
    skill_id: str,
    relative_path: str = "",
) -> str:
    """校验 skill_id 和可选的 relative_path，防御路径穿越攻击，返回绝对路径。

    ID 的格式/长度/保留字校验收敛到 :func:`skill_rename_service.validate_skill_id`
    （与平台技能同一份实现）：此前这里只有 ``^[a-zA-Z0-9_-]+$``，既没有 128 长度上限
    （超长 ID 落库到 ``VARCHAR(128)`` 的发布血缘列会被截断/报错），也不挡保留字。
    """
    try:
        skill_id = validate_skill_id(skill_id)
    except SkillRenameError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    skills_root = os.path.realpath(_get_personal_skills_root(user_info))
    # 存量技能可能位于历史遗留的 .seed 布局下（K8s 未修复期的产物）：先定位真实
    # 目录，找不到再回退到规范平铺位置（新建技能走这条）。否则编辑 .seed 里的技能
    # 会在平铺处新建一份副本，出现「同一技能两份」。
    resolved_existing = resolve_personal_skill_dir(skills_root, skill_id)
    raw_skill_base = resolved_existing or os.path.join(skills_root, skill_id)
    if os.path.islink(raw_skill_base):
        raise HTTPException(status_code=403, detail="安全拦截：个人技能目录不允许为符号链接")
    skill_base = os.path.realpath(raw_skill_base)

    try:
        if os.path.commonpath([skills_root, skill_base]) != skills_root:
            raise HTTPException(status_code=403, detail="安全拦截：个人技能路径越界")
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="安全拦截：个人技能路径越界") from exc

    if not relative_path:
        return skill_base

    from app.api.portal.endpoints.skills import _reject_symlink_segments

    _reject_symlink_segments(skill_base, relative_path)
    raw_target = os.path.join(skill_base, relative_path.lstrip("/"))
    if os.path.islink(raw_target):
        raise HTTPException(status_code=403, detail="安全拦截：不允许访问符号链接")
    target = os.path.realpath(raw_target)
    try:
        if os.path.commonpath([skill_base, target]) != skill_base:
            raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界")
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界") from exc
    return target


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------

@router.get("", summary="列出当前用户的个人技能")
async def list_personal_skills(
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """扫描用户个人技能目录，解析 SKILL.md 返回列表。

    列表同时带上 ``shared_from``（该技能是否由「收到的分享」落地而来）与
    ``share_count``（该技能当前有效分享人数），前端卡片据此展示来源与分享入口。
    """
    skills_root = _get_personal_skills_root(user)
    skills_list = []
    try:
        # 兼容历史遗留的 .seed 布局：直接 os.listdir 会跳过点开头目录，导致
        # 「文件都在、列表却为空」
        for item, item_path in iter_personal_skill_dirs(skills_root):
            skill_md = os.path.join(item_path, "SKILL.md")
            meta = parse_skill_metadata(item, skill_md)
            meta["scope"] = "personal"
            meta["modified_at"] = get_skill_modified_at(item_path, skill_md)
            skills_list.append(meta)
    except Exception as e:
        logger.error("[PersonalSkills] Failed to list skills: %s", e)
        raise HTTPException(status_code=500, detail=str(e))

    try:
        annotations = await annotate_personal_skills(session, user=user)
    except Exception as exc:  # 分享标注失败不该让整个「我的技能」列表不可用
        logger.warning("[PersonalSkills] Failed to annotate shares: %s", exc)
        annotations = {"shared_from": {}, "share_counts": {}}
    published_by_personal_id: dict = {}
    try:
        uid_raw = user.get("user_id") or user.get("id")
        if uid_raw is not None:
            from app.services.skill_publication_service import get_user_published_skill_lineage

            lineage = await get_user_published_skill_lineage(session, user_id=int(uid_raw))
            published_by_personal_id = lineage.get("personal_to_platform") or {}
    except Exception as exc:  # 发布血缘标注失败不影响个人技能列表
        logger.debug("[PersonalSkills] Failed to annotate publication lineage: %s", exc)
    for meta in skills_list:
        skill_id = meta.get("id")
        meta["shared_from"] = annotations["shared_from"].get(skill_id)
        meta["share_count"] = annotations["share_counts"].get(skill_id, 0)
        pub_info = published_by_personal_id.get(skill_id)
        if pub_info:
            meta["platform_skill_id"] = pub_info.get("platform_skill_id")
            if pub_info.get("publication_version") is not None:
                meta["publication_version"] = pub_info.get("publication_version")
    return {"status": "success", "data": skills_list}


# ---------------------------------------------------------------------------
# 点对点分享
#
# 路由顺序有讲究：``/share-targets`` 只有一段，必须注册在 ``/{skill_id}`` 之前，
# 否则会被当成「技能 ID 叫 share-targets」。
# ---------------------------------------------------------------------------

def _share_http_exception(exc: Exception) -> HTTPException:
    """把分享服务的领域异常翻译成 HTTP 状态码。"""
    if isinstance(exc, ShareNotFoundError):
        return HTTPException(status_code=404, detail="分享记录不存在")
    if isinstance(exc, SharePermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ShareConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail="个人技能不存在")
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail="技能分享操作失败")


@router.get("/share-targets", summary="搜索可以接收分享的用户")
async def search_personal_skill_share_targets(
    keyword: str = "",
    limit: int = 20,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await search_share_targets(session, user=user, keyword=keyword, limit=limit)
        return {"status": "success", "data": data}
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise _share_http_exception(exc)
        logger.error("[PersonalSkills] Failed to search share targets: %s", exc)
        raise HTTPException(status_code=500, detail="搜索用户失败")


@router.get("/shares/summary", summary="技能分享的菜单计数")
async def get_personal_skill_share_summary(
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await share_menu_counts(session, user=user)
        return {"status": "success", "data": data}
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise _share_http_exception(exc)
        logger.error("[PersonalSkills] Failed to load share summary: %s", exc)
        raise HTTPException(status_code=500, detail="加载分享计数失败")


@router.get("/shares/sent", summary="我发出的技能分享")
async def list_personal_skill_sent_shares(
    status: str = "",
    limit: int = 100,
    offset: int = 0,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await list_sent_shares(
            session, user=user, status=status or None, limit=limit, offset=offset
        )
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_domain(exc)
        logger.error("[PersonalSkills] Failed to list sent shares: %s", exc)
        raise HTTPException(status_code=500, detail="加载我的分享失败")


@router.delete("/shares/sent/{share_id}", summary="撤回尚未被接受的技能分享")
async def withdraw_personal_skill_share(
    share_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await withdraw_share(session, user=user, share_id=share_id)
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_domain(exc)
        logger.error("[PersonalSkills] Failed to withdraw share %s: %s", share_id, exc)
        raise HTTPException(status_code=500, detail="撤回分享失败")


@router.get("/shares/received", summary="我收到的技能分享")
async def list_personal_skill_received_shares(
    status: str = "PENDING",
    limit: int = 100,
    offset: int = 0,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await list_received_shares(
            session, user=user, status=status, limit=limit, offset=offset
        )
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_domain(exc)
        logger.error("[PersonalSkills] Failed to list received shares: %s", exc)
        raise HTTPException(status_code=500, detail="加载收到的分享失败")


@router.post("/shares/received/{share_id}/accept", summary="接受技能分享并安装到我的技能")
async def accept_personal_skill_share(
    share_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await accept_share(session, user=user, share_id=share_id)
        await session.commit()
        await _invalidate_personal_skill_caches("accept_personal_skill_share")
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_domain(exc)
        logger.error("[PersonalSkills] Failed to accept share %s: %s", share_id, exc)
        raise HTTPException(status_code=500, detail="接受分享失败")


@router.post("/shares/received/{share_id}/reject", summary="拒绝技能分享")
async def reject_personal_skill_share(
    share_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await reject_share(session, user=user, share_id=share_id)
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_domain(exc)
        logger.error("[PersonalSkills] Failed to reject share %s: %s", share_id, exc)
        raise HTTPException(status_code=500, detail="拒绝分享失败")


def _raise_if_domain(exc: Exception) -> None:
    if isinstance(
        exc,
        (ShareNotFoundError, SharePermissionError, ShareConflictError, FileNotFoundError, ValueError),
    ):
        raise _share_http_exception(exc)


class PersonalSkillShareCreateRequest(BaseModel):
    target_user_ids: List[int] = Field(default_factory=list)
    message: Optional[str] = None


class PersonalSkillRenameRequest(BaseModel):
    new_skill_id: str = Field(..., min_length=1, max_length=128)


@router.post("/{skill_id}/shares", summary="把个人技能分享给指定用户")
async def create_personal_skill_share(
    skill_id: str,
    payload: PersonalSkillShareCreateRequest,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    # 兼容老单测 / 内部直接调用传入 dict 的写法；真实 HTTP 请求由 FastAPI
    # 按 Pydantic Schema 校验（target_user_ids 必须是 list[int]，不会把 "123" 拆成 3 个用户）。
    if isinstance(payload, dict):
        payload = PersonalSkillShareCreateRequest.model_validate(payload)
    try:
        data = await share_skill(
            session,
            user=user,
            skill_id=skill_id,
            target_user_ids=payload.target_user_ids,
            message=payload.message,
        )
        return {"status": "success", "data": data}
    except Exception as exc:
        _raise_if_domain(exc)
        logger.error("[PersonalSkills] Failed to share skill %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="分享技能失败")


# ---------------------------------------------------------------------------
# 新建
# ---------------------------------------------------------------------------

@router.post("", summary="新建个人技能")
async def create_personal_skill(
    req: SkillCreateRequest,
    user: dict = Depends(require_api_key),
):
    """在用户个人目录下新建技能文件夹并初始化默认 SKILL.md。"""
    try:
        skill_dir = _validate_personal_skill_path(user, req.id)
        if os.path.exists(skill_dir):
            raise HTTPException(status_code=400, detail="该个人技能 ID 已存在")

        os.makedirs(skill_dir, exist_ok=True)
        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        # 与平台技能共用同一份模板（含可选的分组行），避免两边各拼一份后字段漂移
        default_content = build_default_skill_md(req.name, req.description, req.group)
        with open(skill_md_path, "w", encoding="utf-8") as f:
            f.write(default_content)
        await _invalidate_personal_skill_caches("create_personal_skill")
        return {"status": "success", "message": f"个人技能 {req.id} 创建成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to create skill %s: %s", req.id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 详情
# ---------------------------------------------------------------------------

@router.get("/{skill_id}", summary="获取个人技能详情")
async def get_personal_skill_detail(
    skill_id: str,
    user: dict = Depends(require_api_key),
):
    """获取个人技能的 SKILL.md 内容和文件目录树。"""
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能未找到")

        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        skill_md_content = ""
        if os.path.exists(skill_md_path):
            with open(skill_md_path, "r", encoding="utf-8", errors="replace") as f:
                skill_md_content = f.read()

        meta = parse_skill_metadata(skill_id, skill_md_path)
        file_tree = get_file_tree(skill_dir, skill_dir)
        return {
            "status": "success",
            "data": {
                "id": skill_id,
                "name": meta.get("name", skill_id),
                "description": meta.get("description", ""),
                # 完整技能路径：详情抽屉要展示全文（卡片上那行是 truncate 的）
                "path": meta.get("path", ""),
                "scope": "personal",
                "skill_md_content": skill_md_content,
                "file_tree": file_tree,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to fetch detail for %s: %s", skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{skill_id}/credential-audit", summary="对个人技能脚本执行凭据规范扫描体检")
async def audit_personal_skill_credentials(
    skill_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """只读静态扫描当前用户个人技能目录内的 Python/Bash 脚本并联动其可见凭据元数据核验。"""
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能未找到")

        user_id = str(user.get("user_id") or user.get("id") or "")
        dept_code = str(user.get("dept_code") or "") or None
        report = await audit_skill_directory(
            session,
            skill_dir=skill_dir,
            skill_id=skill_id,
            user_id=user_id,
            dept_code=dept_code,
            include_all_system=False,
            scope="personal",
        )
        return {"status": "success", "data": report}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to audit skill %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="脚本凭据体检失败")


@router.get("/{skill_id}/env-bindings", summary="获取个人技能的环境变量凭据绑定")
async def get_personal_skill_env_bindings(
    skill_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """查询当前用户个人技能的环境变量凭据绑定（绝不返回凭据明文）。"""
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能未找到")

        user_id = str(user.get("user_id") or user.get("id") or "")
        dept_code = str(user.get("dept_code") or "") or None
        data = await get_skill_env_bindings(
            session,
            scope="personal",
            skill_id=skill_id,
            user_id=user_id,
            dept_code=dept_code,
            can_edit_global=False,
            include_all_system=False,
        )
        return {"status": "success", "data": data}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to load env bindings for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="加载技能环境变量绑定失败")


@router.put("/{skill_id}/env-bindings", summary="保存个人技能的环境变量凭据绑定")
async def update_personal_skill_env_bindings(
    skill_id: str,
    req: SkillEnvBindingsSaveRequest,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """整表原子保存当前用户个人技能的环境变量凭据绑定。"""
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能未找到")

        user_id = str(user.get("user_id") or user.get("id") or "")
        dept_code = str(user.get("dept_code") or "") or None
        actor_name = str(user.get("real_name") or user.get("user_name") or user.get("username") or "") or None
        data = await save_skill_env_bindings(
            session,
            scope="personal",
            skill_id=skill_id,
            items=[item.model_dump() for item in req.items],
            is_global=False,
            user_id=user_id,
            actor_name=actor_name,
            dept_code=dept_code,
            can_edit_global=False,
            is_system_admin=False,
        )
        return {"status": "success", "data": data, "message": "技能环境变量绑定已保存"}
    except SkillEnvPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except SkillEnvBindingError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to save env bindings for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="保存技能环境变量绑定失败")


@router.put("/{skill_id}/group", summary="设置个人技能的业务分组")
async def update_personal_skill_group(
    skill_id: str,
    req: SkillGroupUpdateRequest,
    user: dict = Depends(require_api_key),
):
    """设置 / 清除**个人技能**的业务分组（只改 SKILL.md frontmatter 里那一行）。

    与平台技能同一个实现（``set_skill_group_in_file``），区别只有路径解析与鉴权：
    个人技能先按当前用户解析根目录，再用 :func:`_validate_personal_skill_path` 挡路径穿越。
    """
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        if not os.path.exists(skill_md_path):
            raise HTTPException(status_code=404, detail="个人技能不存在或缺少 SKILL.md")
        if not set_skill_group_in_file(skill_md_path, req.group):
            raise HTTPException(status_code=500, detail="写入技能分组失败，请确认文件可写")
        await _invalidate_personal_skill_caches("set_personal_skill_group")
        return {
            "status": "success",
            "group": get_skill_group(parse_skill_frontmatter(skill_id, skill_md_path)),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to update group for %s: %s", skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 预览（供聊天页技能抽屉使用）
# ---------------------------------------------------------------------------

@router.put("/{skill_id}/rename", summary="重命名个人技能并同步引用")
async def rename_personal_skill(
    skill_id: str,
    req: PersonalSkillRenameRequest,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """重命名个人技能。

    除目录改名外，还会同步发布谱系里的来源技能 ID（``skill_publications.
    source_personal_skill_id``）与会话里已挂载的技能 chip（Redis）。发布谱系不同步的话，
    该技能的历史发布记录会变成「源技能已不存在」的孤儿。
    """
    if isinstance(req, dict):
        req = PersonalSkillRenameRequest.model_validate(req)
    try:
        new_skill_id = req.new_skill_id
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能不存在")
        report = await rename_skill(
            session,
            current_dir=skill_dir,
            old_skill_id=skill_id,
            new_skill_id=new_skill_id,
            scope="personal",
            actor=user,
        )
        await _invalidate_personal_skill_caches("rename_personal_skill")
        return {
            "status": "success",
            "data": report,
            "message": f"个人技能已重命名为 {report['skill_id']}",
        }
    except SkillRenameError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to rename skill %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{skill_id}/export", summary="导出个人技能为 zip 压缩包")
async def export_personal_skill_archive(skill_id: str, user: dict = Depends(require_api_key)):
    """把个人技能目录打包下载，便于备份、迁移或分享给同事。

    个人技能此前只能上传进来、没有任何取回通道：想备份或换个账号复用，只能去服务器
    磁盘上手工找目录。导出与导入（``upload-archive`` / ``import``）互为逆向操作。
    """
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能不存在")
        payload = build_skill_archive(skill_dir, arc_prefix=f"{skill_id}/")
        headers = {
            "Content-Disposition": f'attachment; filename="{skill_id}.zip"',
            "Content-Length": str(len(payload)),
        }
        return Response(content=payload, media_type="application/zip", headers=headers)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to export skill %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{skill_id}/download", summary="下载个人技能内的单个文件")
async def download_personal_skill_file(
    skill_id: str,
    path: str,
    user: dict = Depends(require_api_key),
):
    """下载个人技能包内的单个文件。"""
    try:
        from app.api.portal.endpoints.skills import _validate_visible_relative_path

        file_path = _validate_personal_skill_path(user, skill_id, path)
        _validate_visible_relative_path(path)
        if not os.path.isfile(file_path):
            raise HTTPException(status_code=404, detail="文件不存在")
        filename = os.path.basename(file_path)
        with open(file_path, "rb") as handle:
            payload = handle.read()
        headers = {
            "Content-Disposition": _content_disposition_attachment(filename),
            "Content-Length": str(len(payload)),
        }
        return Response(content=payload, media_type="application/octet-stream", headers=headers)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to download file %s in %s: %s", path, skill_id, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{skill_id}/preview", summary="预览个人技能 SKILL.md")
async def preview_personal_skill(
    skill_id: str,
    user: dict = Depends(require_api_key),
):
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能未找到")

        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        skill_md_content = ""
        if os.path.exists(skill_md_path):
            with open(skill_md_path, "r", encoding="utf-8", errors="replace") as f:
                skill_md_content = f.read()

        meta = parse_skill_metadata(skill_id, skill_md_path)
        return {
            "status": "success",
            "data": {
                "id": skill_id,
                "name": meta.get("name", skill_id),
                "description": meta.get("description", ""),
                "scope": "personal",
                "skill_md_content": skill_md_content,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to preview %s: %s", skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 读取文件
# ---------------------------------------------------------------------------

@router.get("/{skill_id}/files", summary="读取个人技能文件内容")
async def get_personal_skill_file(
    skill_id: str,
    path: str,
    user: dict = Depends(require_api_key),
):
    try:
        from app.api.portal.endpoints.skills import _validate_visible_relative_path

        file_path = _validate_personal_skill_path(user, skill_id, path)
        _validate_visible_relative_path(path)
        if not os.path.isfile(file_path):
            raise HTTPException(status_code=404, detail="文件不存在")

        _, ext = os.path.splitext(file_path.lower())
        if ext not in EDITABLE_TEXT_EXTENSIONS:
            raise HTTPException(status_code=400, detail="只允许在线读取文本类文件")

        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        return {"status": "success", "content": content}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to read file %s in %s: %s", path, skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 编辑文件
# ---------------------------------------------------------------------------

@router.put("/{skill_id}/files", summary="编辑个人技能文件")
async def edit_personal_skill_file(
    skill_id: str,
    req: FileEditRequest,
    user: dict = Depends(require_api_key),
):
    try:
        from app.api.portal.endpoints.skills import _validate_visible_relative_path

        file_path = _validate_personal_skill_path(user, skill_id, req.path)
        _validate_visible_relative_path(req.path)
        skill_root = _validate_personal_skill_path(user, skill_id)
        if not os.path.isdir(skill_root):
            raise HTTPException(status_code=404, detail="个人技能不存在")
        if os.path.isdir(file_path):
            raise HTTPException(status_code=400, detail="目标路径是目录，无法作为文件保存")
        _, ext = os.path.splitext(file_path.lower())
        if ext not in EDITABLE_TEXT_EXTENSIONS:
            raise HTTPException(status_code=400, detail="只允许在线编辑文本类文件")
        encoded_bytes = req.content.encode("utf-8")
        if len(encoded_bytes) > 2 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件大小超出 2MB 在线编辑限制")
        if not os.path.exists(file_path):
            existing_files = await asyncio.to_thread(
                count_files_under, skill_root, stop_above=MAX_FILES_PER_DIRECTORY
            )
            if existing_files + 1 > MAX_FILES_PER_DIRECTORY:
                raise HTTPException(
                    status_code=400,
                    detail=f"技能 {skill_id} 文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个）",
                )
        existing_bytes = await asyncio.to_thread(_directory_total_bytes, skill_root)
        old_size = os.path.getsize(file_path) if os.path.isfile(file_path) else 0
        if existing_bytes - old_size + len(encoded_bytes) > MAX_EXTRACTED_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"技能目录总占用超过 {MAX_EXTRACTED_BYTES // (1024 * 1024)}MB 上限",
            )

        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(req.content)
        # 技能发现/沙箱指纹缓存有 60 秒 TTL；任意文件改写都可能改掉 enabled 或内容指纹，
        # 写入口必须立即失效并通知其他 Worker。
        await _invalidate_personal_skill_caches(reason="edit_skill_md")
        return {"status": "success", "message": "保存成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to edit file %s in %s: %s", req.path, skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 新建资产（文件/文件夹）
# ---------------------------------------------------------------------------

@router.post("/{skill_id}/files", summary="在个人技能目录内新建文件或文件夹")
async def create_personal_skill_asset(
    skill_id: str,
    req: SkillAssetCreateRequest,
    user: dict = Depends(require_api_key),
):
    try:
        if not req.path or not req.path.strip():
            raise HTTPException(status_code=400, detail="资产名称不能为空")
        if os.path.isabs(req.path) or req.path.startswith("/"):
            raise HTTPException(status_code=400, detail="资产路径必须是相对路径")
        if "\\" in req.path:
            raise HTTPException(status_code=400, detail="资产路径不允许包含反斜杠")
        path_parts = [part for part in req.path.replace("\\", "/").split("/") if part]
        if not path_parts or any(part in {".", ".."} for part in path_parts):
            raise HTTPException(status_code=400, detail="资产路径不允许包含相对目录段")
        if any(part.startswith(".") for part in path_parts):
            raise HTTPException(status_code=400, detail="不允许创建以 '.' 开头的隐藏文件或文件夹")

        skill_root = _validate_personal_skill_path(user, skill_id)
        if not os.path.isdir(skill_root):
            raise HTTPException(status_code=404, detail="个人技能不存在")
        target_path = _validate_personal_skill_path(user, skill_id, req.path)
        if req.type == "file":
            _, ext = os.path.splitext(target_path.lower())
            if ext not in EDITABLE_TEXT_EXTENSIONS:
                raise HTTPException(status_code=400, detail="只允许新建可在线编辑的文本类文件")

        parent_path = os.path.dirname(target_path)
        if not os.path.isdir(parent_path):
            raise HTTPException(status_code=400, detail="目标父文件夹不存在")
        if os.path.exists(target_path):
            raise HTTPException(status_code=409, detail="同名文件或文件夹已存在")

        if req.type != "folder":
            existing_files = await asyncio.to_thread(
                count_files_under, skill_root, stop_above=MAX_FILES_PER_DIRECTORY
            )
            if existing_files + 1 > MAX_FILES_PER_DIRECTORY:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"技能 {skill_id} 文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                        "请先清理不再需要的文件后再创建"
                    ),
                )

        if req.type == "folder":
            os.mkdir(target_path)
        else:
            with open(target_path, "x", encoding="utf-8"):
                pass
        await _invalidate_personal_skill_caches("create_personal_skill_asset")
        return {"status": "success", "message": "创建成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to create asset %s in %s: %s", req.path, skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 上传文件
# ---------------------------------------------------------------------------

@router.post("/{skill_id}/upload", summary="上传文件到个人技能目录")
async def upload_personal_skill_file(
    skill_id: str,
    folder: Optional[str] = Form(None),
    file: UploadFile = File(...),
    user: dict = Depends(require_api_key),
):
    try:
        from app.api.portal.endpoints.skills import (
            _validate_upload_filename,
            _validate_visible_relative_path,
        )

        sub_dir = _validate_visible_relative_path(folder or "", allow_empty=True)
        file_name = _validate_upload_filename(file.filename)
        skill_root = _validate_personal_skill_path(user, skill_id)
        if not os.path.isdir(skill_root):
            raise HTTPException(status_code=404, detail="个人技能不存在")
        target_path = _validate_personal_skill_path(
            user, skill_id, os.path.join(sub_dir, file_name)
        )
        if os.path.isdir(target_path):
            raise HTTPException(status_code=400, detail="目标路径已存在同名目录，无法上传覆盖")

        # 与平台技能同一份文件数预算（目录累计口径）
        existing_files = await asyncio.to_thread(
            count_files_under, skill_root, stop_above=MAX_FILES_PER_DIRECTORY
        )
        # 覆盖同名文件不新增 inode，不该被文件数上限拦住
        incoming_files = 0 if os.path.exists(target_path) else 1
        if existing_files + incoming_files > MAX_FILES_PER_DIRECTORY:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"技能 {skill_id} 文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                    "请先清理不再需要的文件后再上传"
                ),
            )

        content = await _read_upload_limited(
            file,
            10 * 1024 * 1024,
            too_large_detail="上传文件大小超出 10MB 限制",
        )
        existing_bytes = await asyncio.to_thread(_directory_total_bytes, skill_root)
        old_size = os.path.getsize(target_path) if os.path.isfile(target_path) else 0
        if existing_bytes - old_size + len(content) > MAX_EXTRACTED_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"技能目录总占用超过 {MAX_EXTRACTED_BYTES // (1024 * 1024)}MB 上限",
            )

        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        with open(target_path, "wb") as f:
            f.write(content)
        await _invalidate_personal_skill_caches("upload_personal_skill_file")
        return {"status": "success", "message": f"文件 {file_name} 上传成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to upload file in %s: %s", skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{skill_id}/upload-archive", summary="上传压缩包并解压到个人技能目录")
async def upload_personal_skill_archive(
    skill_id: str,
    folder: Optional[str] = Form(None),
    file: UploadFile = File(...),
    user: dict = Depends(require_api_key),
):
    try:
        from app.api.portal.endpoints.skills import _validate_visible_relative_path

        sub_dir = _validate_visible_relative_path(folder or "", allow_empty=True)
        skill_root = _validate_personal_skill_path(user, skill_id)
        if not os.path.isdir(skill_root):
            raise HTTPException(status_code=404, detail="个人技能不存在")
        target_dir = _validate_personal_skill_path(user, skill_id, sub_dir)
        content = await _read_upload_limited(
            file,
            SKILL_PACKAGE_MAX_BYTES,
            too_large_detail=f"上传的压缩文件大小不能超出 {SKILL_PACKAGE_MAX_MB}MB 限制",
        )

        file_name = file.filename if file.filename else "archive.zip"
        await run_in_threadpool(
            extract_archive_atomically_into,
            content,
            file_name,
            target_dir,
            skill_root=skill_root,
        )
        await _invalidate_personal_skill_caches("upload_personal_skill_archive")
        return {"status": "success", "message": f"技能压缩包 {file_name} 上传解压成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to upload archive in %s: %s", skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 删除文件
# ---------------------------------------------------------------------------

@router.delete("/{skill_id}/files", summary="删除个人技能目录下的文件或子文件夹")
async def delete_personal_skill_file(
    skill_id: str,
    path: str,
    user: dict = Depends(require_api_key),
):
    try:
        from app.api.portal.endpoints.skills import _reject_symlink_segments

        skill_dir = _validate_personal_skill_path(user, skill_id)
        target_path = os.path.normpath(os.path.join(skill_dir, path.lstrip("/")))
        try:
            if os.path.commonpath([skill_dir, target_path]) != skill_dir:
                raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界")
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界") from exc
        if target_path == skill_dir:
            raise HTTPException(status_code=400, detail="禁止通过文件接口删除技能根目录，请使用删除技能接口")
        normalized_rel = os.path.relpath(target_path, skill_dir).replace("\\", "/")
        _reject_symlink_segments(skill_dir, normalized_rel, allow_leaf_symlink=True)
        if not os.path.exists(target_path) and not os.path.islink(target_path):
            raise HTTPException(status_code=404, detail="目标文件不存在")

        skill_dir_real = os.path.realpath(skill_dir)
        if not os.path.islink(target_path):
            target_real = os.path.realpath(target_path)
            try:
                if os.path.commonpath([skill_dir_real, target_real]) != skill_dir_real:
                    raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界")
            except ValueError as exc:
                raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界") from exc
            if target_real == skill_dir_real:
                raise HTTPException(status_code=400, detail="禁止通过文件接口删除技能根目录，请使用删除技能接口")

        if normalized_rel.lower() == "skill.md":
            raise HTTPException(status_code=400, detail="禁止直接删除核心规范文件 SKILL.md")

        if os.path.islink(target_path):
            os.unlink(target_path)
        elif os.path.isdir(target_path):
            shutil.rmtree(target_path)
        else:
            os.remove(target_path)
        await _invalidate_personal_skill_caches("delete_personal_skill_file")
        return {"status": "success", "message": "删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to delete %s in %s: %s", path, skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 删除整个技能
# ---------------------------------------------------------------------------

@router.delete("/{skill_id}", summary="彻底删除个人技能")
async def delete_personal_skill(
    skill_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """彻底删除个人技能目录，并清理会话挂载里的引用。

    个人技能同样会被挂进会话（Redis ``resource_scope_v1.skills``，带 30 天 TTL）：只删目录
    不清理，用户下次打开历史会话会看到一个指向不存在技能的空 chip。发布血缘**不在这里
    处理**：个人副本删掉不影响已经发布的平台技能（那是一份独立的快照与目录），要下架得走
    技能管理端的下架功能——清理函数会在这种情况下明确提示，而不是替用户悄悄下架。
    """
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.exists(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能目录不存在")
        shutil.rmtree(skill_dir)
        report = await remove_skill_references(
            session,
            skill_id=skill_id,
            scope="personal",
            actor=user,
        )
        await _invalidate_personal_skill_caches("delete_personal_skill")
        return {
            "status": "success",
            "data": report,
            "message": f"个人技能 {skill_id} 已物理删除",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to delete skill %s: %s", skill_id, e)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# 提交为平台技能
# ---------------------------------------------------------------------------

@router.post("/{skill_id}/publication-requests", summary="提交个人技能为平台技能")
async def submit_personal_skill_publication(
    skill_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await submit_personal_skill(session, user=user, skill_id=skill_id)
        return {"status": "success", "data": data}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="个人技能不存在或缺少 SKILL.md")
    except FileExistsError:
        # 同名 vN 快照目录已存在（并发提交 / 上次写入失败残留）：这是状态冲突而不是
        # 服务端未知错误，返回 409 让前端提示「稍后重试 / 已有待审版本」。
        raise HTTPException(status_code=409, detail="该技能已有待审核版本或快照正在生成，请刷新后重试")
    except PublicationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to submit publication for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="提交平台技能审核失败")


@router.post("/{skill_id}/publication-requests/withdraw", summary="撤销个人技能发布审核")
async def withdraw_personal_skill_publication_request(
    skill_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await withdraw_personal_skill_publication(session, user=user, skill_id=skill_id)
        return {"status": "success", "data": data}
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PublicationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to withdraw publication for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="撤销平台技能审核失败")


@router.get("/{skill_id}/publication-history", summary="查看个人技能的发布/审核历史")
async def get_personal_skill_publication_history(
    skill_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """作者视角的发布时间线：提交、通过、驳回、撤销、下架逐条列出。

    固定用当前登录用户过滤，因此**读不到别人的谱系**——不存在「传别人 skill_id」越权
    的可能；从未提交过的技能返回 404（而不是空时间线），让前端能区分「没历史」和
    「查错了」。
    """
    try:
        user_id = int(user.get("user_id") or user.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="用户身份无效")
    try:
        data = await get_publication_history(session, user_id=user_id, skill_id=skill_id)
        return {"status": "success", "data": data}
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to load publication history for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="获取技能发布历史失败")


@router.get("/{skill_id}/publication-status", summary="获取个人技能发布状态")
async def get_personal_skill_publication_status(
    skill_id: str,
    user: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        try:
            user_id = int(user.get("user_id") or user.get("id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="用户身份无效")
        summaries = await list_my_publication_summaries(
            session,
            user_id=user_id,
            skill_ids=[skill_id],
        )
        data = summaries.get(
            skill_id,
            {
                "skill_id": skill_id,
                "publication_status": "UNPUBLISHED",
                "current_public_version": None,
                "pending_version": None,
            },
        )
        return {"status": "success", "data": data}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.error("[PersonalSkills] Failed to fetch publication status for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="获取技能发布状态失败")


# ---------------------------------------------------------------------------
# 导入压缩包
# ---------------------------------------------------------------------------

@router.post("/import", summary="导入压缩包为个人技能")
async def import_personal_skill_package(
    file: UploadFile = File(...),
    overwrite: bool = Form(False),
    user: dict = Depends(require_api_key),
):
    """上传 zip/tar 压缩包，解压到个人技能目录。解包后必须包含 SKILL.md。"""
    try:
        filename = file.filename if file.filename else "imported_skill.zip"
        base_name, _ = os.path.splitext(filename)
        if base_name.lower().endswith(".tar"):
            base_name, _ = os.path.splitext(base_name)

        skill_id = re.sub(r"[^a-zA-Z0-9_\-]", "", base_name).strip()
        if not skill_id:
            raise HTTPException(status_code=400, detail="无法从文件名中提取合法的技能 ID")

        skill_dir = _validate_personal_skill_path(user, skill_id)
        if os.path.exists(skill_dir) and not overwrite:
            raise HTTPException(
                status_code=400,
                detail=f"个人技能 {skill_id} 已存在，请开启 overwrite 以覆盖导入",
            )

        content = await _read_upload_limited(
            file,
            SKILL_PACKAGE_MAX_BYTES,
            too_large_detail=f"导入文件大小超出 {SKILL_PACKAGE_MAX_MB}MB 限制",
        )

        await run_in_threadpool(
            atomic_import_skill_package,
            content,
            filename,
            skill_dir,
            overwrite=overwrite,
        )
        await _invalidate_personal_skill_caches("import_personal_skill_package")

        return {"status": "success", "message": f"个人技能 {skill_id} 导入成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("[PersonalSkills] Failed to import skill package: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{skill_id}/toggle", summary="启用或禁用个人技能")
async def toggle_personal_skill(
    skill_id: str,
    enabled: bool,
    user: dict = Depends(require_api_key),
):
    try:
        skill_dir = _validate_personal_skill_path(user, skill_id)
        if not os.path.exists(skill_dir):
            raise HTTPException(status_code=404, detail="个人技能不存在")
        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        
        from app.utils.skill_metadata import toggle_skill_enabled_in_file
        success = toggle_skill_enabled_in_file(skill_md_path, enabled)
        if not success:
            # 这是文件内容问题（缺 SKILL.md 或缺可识别的 frontmatter），不是服务端故障：
            # 返回 400 让用户看到原因，此前报 500 会让人以为平台坏了，且技能永远禁不掉。
            raise HTTPException(
                status_code=400,
                detail="无法切换启用状态：SKILL.md 缺失或缺少可识别的 YAML frontmatter",
            )
        await _invalidate_personal_skill_caches("toggle_personal_skill")
        return {"status": "success", "message": f"技能已{'启用' if enabled else '禁用'}"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[PersonalSkills] Failed to toggle skill {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))
