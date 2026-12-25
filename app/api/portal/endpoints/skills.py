import asyncio
import os
import shutil
import logging
import re
import io
import tempfile
import uuid
import zipfile
import tarfile
from io import BytesIO
from typing import List, Dict, Any, Optional, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile, File, Form
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.upload_limits import (
    MAX_FILES_PER_DIRECTORY,
    SKILL_DIR_MAX_BYTES,
    SKILL_DIR_MAX_FILES,
    SKILL_PACKAGE_MAX_BYTES,
    SKILL_PACKAGE_MAX_MB,
    count_files_under,
)
from app.core.dependencies import require_api_key, require_permission
from app.core.orm import get_db_session
from app.models.skill_publication import SkillPublication
from app.models.user import User
from app.services.ai.agent_manager import AgentManagerService
from app.services.skill_rename_service import (
    RESERVED_SKILL_IDS,
    SKILL_ID_PATTERN,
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
    DELETED_ACTOR_NAME,
    PublicationConflictError,
    PublicationNotFoundError,
    SnapshotFileError,
    approve_publication,
    get_publication_history,
    get_publication_version,
    list_pending_publications,
    list_publication_lineages,
    list_published_publications,
    read_snapshot_text_file,
    reject_publication,
    revoke_published_version,
)
from app.utils.skill_metadata import (
    build_default_skill_md,
    get_skill_group,
    is_skill_enabled,
    parse_skill_frontmatter,
    set_skill_group_in_file,
)

logger = logging.getLogger(__name__)
router = APIRouter()
skill_platform_admin = require_permission("element", "element:skills:admin")
skill_publication_reviewer = skill_platform_admin

def _content_disposition_attachment(filename: str) -> str:
    """RFC 5987 兼容的 Content-Disposition 头，安全支持中文/特殊字符文件名。"""
    from urllib.parse import quote

    clean = str(filename or "download").replace("\r", "").replace("\n", "")
    ascii_fallback = re.sub(r'[^A-Za-z0-9._-]', "_", clean) or "download"
    encoded = quote(clean, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


async def _read_upload_limited(
    upload: UploadFile,
    max_bytes: int,
    *,
    too_large_detail: str,
) -> bytes:
    """分块流式读取 UploadFile，超过 max_bytes 立刻中断返回 413 防止 OOM。"""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail=too_large_detail)
        chunks.append(chunk)
    return b"".join(chunks)


def _directory_total_bytes(root: str, *, stop_above: int | None = None) -> int:
    """统计目录总占用字节数（跳过软链）。

    ``stop_above`` 只适合做「是否已经超限」的快速探测：命中后会立即返回一个略大于阈值
    的截断值，而不是真实总占用。**不要**把截断值用于 ``existing - old_size + new_size``
    这类增量配额判断——真实目录可能超出很多，减去旧文件大小后会被误算回上限以内。
    需要精确预算时不要传该参数。
    """
    total = 0
    if not root or not os.path.isdir(root):
        return 0
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(current, d))]
        for name in filenames:
            full = os.path.join(current, name)
            if os.path.islink(full):
                continue
            try:
                total += os.path.getsize(full)
            except OSError:
                continue
            if stop_above is not None and total > stop_above:
                return total
    return total


def _reject_symlink_segments(base_dir: str, relative_path: str, *, allow_leaf_symlink: bool = False) -> None:
    """逐段校验相对路径内不存在符号链接目录/文件，防止经目录内软链绕过边界或覆盖目标。

    先按路径栈归约 `..` / `.`（若 `..` 弹出越过 base_dir 立刻 403），确保后续逐段检测的
    路径与 `os.path.normpath(os.path.join(base_dir, relative_path))` 完全一致，彻底堵住
    `a/../symlink/SKILL.md` 这类先下潜再回退导致的漏检。
    """
    cleaned = relative_path.replace("\\", "/").lstrip("/")
    if not cleaned:
        return
    stack: list[str] = []
    for part in cleaned.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            if not stack:
                raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界")
            stack.pop()
            continue
        stack.append(part)
    cursor = base_dir
    last_idx = len(stack) - 1
    for idx, part in enumerate(stack):
        cursor = os.path.join(cursor, part)
        if os.path.islink(cursor):
            if allow_leaf_symlink and idx == last_idx:
                return
            raise HTTPException(status_code=403, detail="安全拦截：不允许访问符号链接")


def _validate_visible_relative_path(raw_path: str, *, allow_empty: bool = False) -> str:
    """校验在线编辑/上传子路径不含隐藏段（'.' 开头）、反斜杠或相对穿越段。"""
    if not raw_path or not raw_path.strip():
        if allow_empty:
            return ""
        raise HTTPException(status_code=400, detail="文件路径不能为空")
    if "\\" in raw_path:
        raise HTTPException(status_code=400, detail="文件路径不允许包含反斜杠")
    stripped = raw_path.strip().lstrip("/")
    parts = [p for p in stripped.split("/") if p]
    if not parts:
        if allow_empty:
            return ""
        raise HTTPException(status_code=400, detail="文件路径不能为空")
    if any(part in {".", ".."} for part in parts):
        raise HTTPException(status_code=400, detail="文件路径不允许包含 '.' 或 '..' 目录段")
    if any(part.startswith(".") for part in parts):
        raise HTTPException(status_code=400, detail="不允许操作以 '.' 开头的隐藏文件或文件夹")
    return "/".join(parts)


def _validate_upload_filename(raw_name: Optional[str]) -> str:
    """校验上传文件名必须为单段可见文件名，防止 `../SKILL.md` 或 `.env` 越出目标目录。"""
    name = (raw_name or "").strip()
    if not name:
        return "uploaded_file"
    if "/" in name or "\\" in name or name in {".", ".."}:
        raise HTTPException(status_code=400, detail="上传文件名不允许包含路径分隔符或相对目录段")
    if name.startswith("."):
        raise HTTPException(status_code=400, detail="不允许上传以 '.' 开头的隐藏文件")
    return name


def extract_archive_atomically_into(
    content: bytes,
    filename: str,
    target_dir: str,
    *,
    skill_root: str,
) -> None:
    """先在临时目录完整解压并只读预检总预算/软链/类型冲突，再合并进目标目录，失败不残留半截文件。"""
    skill_root_real = os.path.realpath(skill_root)
    if not os.path.isdir(skill_root_real):
        raise HTTPException(status_code=404, detail="目标技能目录不存在")
    target_real = os.path.realpath(target_dir)
    if os.path.islink(target_dir) or os.path.islink(target_real):
        raise HTTPException(status_code=400, detail="目标目录包含符号链接，已拦截写入")
    if os.path.exists(target_real) and not os.path.isdir(target_real):
        raise HTTPException(status_code=400, detail="目标路径已存在同名文件，无法解压为目录")

    existing_files = count_files_under(skill_root_real, stop_above=MAX_EXTRACTED_FILES)
    existing_bytes = _directory_total_bytes(skill_root_real)

    parent = os.path.dirname(skill_root_real)
    staged = tempfile.mkdtemp(prefix=f".{os.path.basename(skill_root_real)}-arch-", dir=parent)
    try:
        safe_extract_archive(content, filename, staged)

        # 阶段 1：完整只读预扫描——先校验 target_real 祖先链无软链/同名文件冲突，
        # 再校验净增量配额与包内所有目录/文件无冲突；任何失败均不触碰目标目录（不留空目录）。
        if target_real != skill_root_real:
            rel_target = os.path.relpath(target_real, skill_root_real).replace("\\", "/")
            cursor = skill_root_real
            for seg in [p for p in rel_target.split("/") if p and p != "."]:
                cursor = os.path.join(cursor, seg)
                if os.path.islink(cursor):
                    raise HTTPException(status_code=400, detail="目标目录包含符号链接，已拦截写入")
                if os.path.exists(cursor) and not os.path.isdir(cursor):
                    raise HTTPException(
                        status_code=400,
                        detail=f"目标路径 {rel_target} 已存在同名文件，无法创建目录",
                    )
        net_added_files = 0
        net_added_bytes = 0
        dirs_to_create: list[str] = []
        file_moves: list[tuple[str, str]] = []
        for current, _dirnames, filenames in os.walk(staged, followlinks=False):
            rel_dir = os.path.relpath(current, staged)
            dest_dir = target_real if rel_dir == "." else os.path.join(target_real, rel_dir)
            if rel_dir != ".":
                cursor = target_real
                for seg in rel_dir.replace("\\", "/").split("/"):
                    cursor = os.path.join(cursor, seg)
                    if os.path.islink(cursor):
                        raise HTTPException(status_code=400, detail="目标目录包含符号链接，已拦截写入")
                    if os.path.exists(cursor) and not os.path.isdir(cursor):
                        raise HTTPException(
                            status_code=400,
                            detail=f"目标路径 {rel_dir} 已存在同名文件，无法创建目录",
                        )
                dirs_to_create.append(dest_dir)
            for fname in filenames:
                src_file = os.path.join(current, fname)
                dst_file = os.path.join(dest_dir, fname)
                if os.path.islink(dst_file):
                    raise HTTPException(status_code=400, detail="目标文件为符号链接，已拦截覆盖")
                if os.path.isdir(dst_file):
                    rel_file = fname if rel_dir == "." else f"{rel_dir}/{fname}"
                    raise HTTPException(
                        status_code=400,
                        detail=f"目标路径 {rel_file} 已存在同名目录，无法用文件覆盖",
                    )
                src_size = os.path.getsize(src_file)
                if os.path.isfile(dst_file):
                    net_added_bytes += src_size - os.path.getsize(dst_file)
                else:
                    net_added_files += 1
                    net_added_bytes += src_size
                file_moves.append((src_file, dst_file))

        if existing_files + net_added_files > MAX_EXTRACTED_FILES:
            raise HTTPException(
                status_code=400,
                detail=f"技能目录文件数将超过上限（{MAX_EXTRACTED_FILES} 个），请精简后上传",
            )
        if existing_bytes + net_added_bytes > MAX_EXTRACTED_BYTES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"技能目录总占用将超过上限（{MAX_EXTRACTED_BYTES // (1024 * 1024)}MB），"
                    "请拆分后上传"
                ),
            )

        # 阶段 2：预检全部通过后统一建目录并用 os.replace 原子覆写，避免 shutil.move 移入目录
        os.makedirs(target_real, exist_ok=True)
        for dest_dir in dirs_to_create:
            os.makedirs(dest_dir, exist_ok=True)
        for src_file, dst_file in file_moves:
            os.replace(src_file, dst_file)
    finally:
        if os.path.exists(staged):
            shutil.rmtree(staged, ignore_errors=True)
    try:
        from app.services.ai.runtime.agentscope.workspace import (
            schedule_skill_discovery_cache_global_invalidation,
        )

        schedule_skill_discovery_cache_global_invalidation(reason="upload_skill_archive")
    except Exception:
        pass


@router.get("/stats", summary="获取技能调用统计数据")
async def get_skills_stats(
    user_info: dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """只读统计：仅返回当前用户可见的平台公共技能统计，绝不暴露他人私有个人技能。"""
    from app.services.ai.skills_stats_service import skills_stats_service

    raw_stats = await skills_stats_service.get_stats()
    can_manage = await _user_can_manage_platform_skills(user_info, session)

    visible_platform_ids: set[str] = set()
    forbidden_fold: set[str] = set()
    if not can_manage:
        try:
            from app.services.ai.skills.policy import get_forbidden_skill_ids_with_resolution

            forbidden_ids, resolved = await get_forbidden_skill_ids_with_resolution(
                user_info.get("user_id") or user_info.get("id"), global_only=True
            )
            if not resolved:
                return {"total": {}, "trend": {date: {} for date in (raw_stats.get("trend") or {})}}
            forbidden_fold = {str(s).strip().casefold() for s in forbidden_ids if str(s).strip()}
        except Exception:
            return {"total": {}, "trend": {date: {} for date in (raw_stats.get("trend") or {})}}

    try:
        if os.path.isdir(settings.SKILLS_DIR):
            for entry in os.listdir(settings.SKILLS_DIR):
                if entry.startswith("."):
                    continue
                entry_path = os.path.join(settings.SKILLS_DIR, entry)
                if not os.path.isdir(entry_path) or os.path.islink(entry_path):
                    continue
                if not can_manage:
                    if entry.casefold() in forbidden_fold:
                        continue
                    meta = parse_skill_metadata(entry, os.path.join(entry_path, "SKILL.md"))
                    if not is_skill_enabled(meta):
                        continue
                visible_platform_ids.add(entry)
    except OSError:
        visible_platform_ids = set()

    filtered_total = {
        sid: cnt
        for sid, cnt in (raw_stats.get("total") or {}).items()
        if sid in visible_platform_ids
    }
    filtered_trend = {
        date: {
            sid: cnt
            for sid, cnt in (day_counts or {}).items()
            if sid in visible_platform_ids
        }
        for date, day_counts in (raw_stats.get("trend") or {}).items()
    }
    return {"total": filtered_total, "trend": filtered_trend}


@router.get("/bindings", summary="获取公共技能显式绑定的智能体")
async def get_skill_bindings(
    user_info: dict = Depends(skill_platform_admin),
    session: AsyncSession = Depends(get_db_session),
):
    """
    反查平台技能被哪些智能体显式白名单绑定（skills_custom=true）。
    每个智能体优先取 DRAFT，否则 PUBLISHED。与调用统计无关。
    """
    bindings = await AgentManagerService.get_skill_explicit_bindings(session)
    return {"status": "success", "bindings": bindings}


# Schema defined for creating new skills
class SkillCreateRequest(BaseModel):
    id: str
    name: str
    description: str
    #: 业务分组，写进 SKILL.md 的 frontmatter（`group: …`）。空 / 缺省 = 未分组。
    group: Optional[str] = None


class SkillGroupUpdateRequest(BaseModel):
    """只改业务分组，正文不动。"""

    group: Optional[str] = None

class FileEditRequest(BaseModel):
    path: str
    content: str

class SkillRenameRequest(BaseModel):
    new_skill_id: str


class SkillAssetCreateRequest(BaseModel):
    path: str
    type: Literal["file", "folder"]


class RejectPublicationRequest(BaseModel):
    comment: str


class SkillEnvBindingItemRequest(BaseModel):
    var_name: str
    #: ``fixed``（固定凭据）| ``rule``（按身份规则匹配）| ``context``（上下文属性）| ``unbound``（暂不绑定）
    strategy: str = "fixed"
    secret_id: str = ""
    value_path: str = ""
    rule: Optional[Dict[str, Any]] = None


class SkillEnvBindingsSaveRequest(BaseModel):
    is_global: bool = False
    items: List[SkillEnvBindingItemRequest] = []


class RevokePublicationRequest(BaseModel):
    comment: str


EDITABLE_TEXT_EXTENSIONS = {
    ".md", ".py", ".js", ".ts", ".json", ".txt", ".yaml", ".yml",
    ".ini", ".conf", ".sql", ".sh",
}

#: 技能 ID 白名单与保留字：**唯一实现**在 skill_rename_service，这里只做别名，
#: 避免端点/重命名/发布服务三份口径各自漂移。运行时按同一正则过滤扫描结果，
#: 放行正则之外的名字只会造出「管理页看得见、模型永远看不到」的幽灵技能。
_SKILL_ID_PATTERN = SKILL_ID_PATTERN

#: 与 /skills 下更早注册的字面路由同名的保留字。放行会被路由遮蔽（例如名为 stats 的技能
#: 详情请求会命中统计接口），因此一律不允许创建。
_RESERVED_SKILL_IDS = RESERVED_SKILL_IDS


def validate_secure_skill_path(skill_id: str, relative_path: str = "") -> str:
    """严格校验 skill_id 与 relative_path，防御路径穿越。

    改为**白名单**而不是黑名单：此前只挡 ``/`` ``\\`` ``..``，于是 ``skill_id="."`` 能通过
    ——``os.path.join(SKILLS_DIR, ".")`` 就是技能库根目录本身，``commonpath`` 自比也相等，
    DELETE 端点随后 ``rmtree`` 会删掉**整个公共技能库**。白名单顺带挡住中文、点开头、
    空格等运行时本来就不认的名字。

    ID 的格式/长度/保留字校验收敛到 :func:`skill_rename_service.validate_skill_id`
    （create / rename / delete / 导入 / 上传全部走它），这里只负责路径边界。
    """
    try:
        skill_id = validate_skill_id(skill_id)
    except SkillRenameError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # 用 realpath 而不是 abspath：abspath 不解析软链，技能目录里一条指向库外的
    # 软链就能让「只读接口对全部登录用户开放」变成任意文件读取。
    skills_dir_abs = os.path.realpath(settings.SKILLS_DIR)
    raw_skill_base = os.path.join(skills_dir_abs, skill_id)
    if os.path.islink(raw_skill_base):
        raise HTTPException(status_code=403, detail="安全拦截：技能目录不允许为符号链接")
    skill_base_dir = os.path.realpath(raw_skill_base)

    # 白名单已排除 "."/".."，这里再显式要求严格位于技能库之下（纵深防御）
    try:
        if skill_base_dir == skills_dir_abs or os.path.commonpath(
            [skills_dir_abs, skill_base_dir]
        ) != skills_dir_abs:
            raise HTTPException(status_code=403, detail="安全拦截：技能路径越界")
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="安全拦截：技能路径越界") from exc

    if not relative_path:
        return skill_base_dir

    _reject_symlink_segments(skill_base_dir, relative_path)
    target_path = os.path.realpath(os.path.join(skill_base_dir, relative_path.lstrip("/")))
    try:
        if os.path.commonpath([skill_base_dir, target_path]) != skill_base_dir:
            raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界")
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="安全拦截：文件子路径越界") from exc

    return target_path


async def _user_can_manage_platform_skills(
    user: Dict[str, Any],
    session: Optional[AsyncSession],
) -> bool:
    """当前 HTTP 用户是否可管理平台技能（``element:skills:admin``）。

    与 ``require_permission`` 同口径：admin 角色直接放行；其余按权限表判定。
    只有「已经确定这个技能会被锁罩挡住」时才调用，避免给正常列表/详情请求平添查询。
    拿不到可用 session（例如旧测试直接调用端点）时按无管理权限处理，宁可多锁一层。
    """
    if str(user.get("role") or "").strip() == "admin":
        return True
    try:
        user_id = int(user.get("user_id") or user.get("id") or "")
    except (TypeError, ValueError):
        return False
    if session is None or not hasattr(session, "execute"):
        return False
    try:
        from app.services.permission_service import PermissionService

        return bool(
            await PermissionService(session).check_permission(
                user_id, "element", "element:skills:admin"
            )
        )
    except Exception:  # noqa: BLE001 - 权限查询失败按无权限（fail-closed）
        logger.warning(
            "[Skills] Failed to check platform skill admin permission: user=%s",
            user_id,
            exc_info=True,
        )
        return False


def _platform_skill_lock_denial(
    *,
    forbidden: bool,
    enabled: Any,
    can_manage: bool,
) -> Optional[str]:
    """锁罩原因的**唯一**口吻：禁用与无权限是两回事，不能混成一句「不可用」。"""
    if can_manage:
        return None
    disabled = not is_skill_enabled({"enabled": enabled})
    if forbidden and disabled:
        return "该技能已被禁用，且当前账号无使用权限，无法查看技能内容"
    if forbidden:
        return "当前账号无使用权限，无法查看技能内容"
    if disabled:
        return "该技能已被禁用，无法查看技能内容"
    return None


async def _resolve_platform_skill_content_access(
    skill_id: str,
    meta: Dict[str, Any],
    user: Dict[str, Any],
    session: Optional[AsyncSession],
) -> tuple[bool, Optional[str]]:
    """返回 ``(forbidden, 拒绝查看的原因)``；可查看时原因为 ``None``。

    列表页仍会把被禁/禁用技能列出来，但普通用户不能进入详情或经其它只读接口读内容。
    列表为了可用性在权限查询失败时沿用 fail-open；这里的点请求不再照搬：已经精确点了
    某个技能却无法校验是否被禁，不能把“未知”当成“可读”，否则权限服务抖动会直接放行
    正文。查询失败时管理员仍放行，其余用户返回 503。

    只取用户级全局禁用：技能工作台没有 agent 上下文，详情接口也没有 agent_id 参数；
    智能体级 ``forbidden_skills`` 只用于会话挂载清单，不能张冠李戴成全局禁用。
    """
    try:
        from app.services.ai.skills.policy import get_forbidden_skill_ids_with_resolution

        forbidden_ids, resolved = await get_forbidden_skill_ids_with_resolution(
            user.get("user_id") or user.get("id"), global_only=True
        )
    except Exception:  # noqa: BLE001 - 查询异常同样视为“未知”，不得放行正文
        logger.warning("[Skills] Failed to resolve forbidden skills for %s", skill_id, exc_info=True)
        forbidden_ids, resolved = set(), False

    if not resolved:
        if await _user_can_manage_platform_skills(user, session):
            return False, None
        raise HTTPException(
            status_code=503, detail="暂时无法校验技能访问权限，请稍后重试"
        )
    forbidden_fold = {str(sid).strip().casefold() for sid in forbidden_ids}
    forbidden = str(skill_id).strip().casefold() in forbidden_fold

    denial: Optional[str] = None
    if forbidden or not is_skill_enabled(meta):
        can_manage = await _user_can_manage_platform_skills(user, session)
        denial = _platform_skill_lock_denial(
            forbidden=forbidden,
            enabled=meta.get("enabled"),
            can_manage=can_manage,
        )
    return forbidden, denial


async def _ensure_platform_skill_content_access(
    skill_id: str,
    meta: Dict[str, Any],
    user: Dict[str, Any],
    session: Optional[AsyncSession],
) -> bool:
    forbidden, denial = await _resolve_platform_skill_content_access(
        skill_id, meta, user, session
    )
    if denial:
        raise HTTPException(status_code=403, detail=denial)
    return forbidden


def validate_new_asset_path(skill_id: str, relative_path: str, asset_type: str) -> str:
    """校验新建资产路径，并返回技能根目录内的绝对路径。"""
    if not relative_path or not relative_path.strip():
        raise HTTPException(status_code=400, detail="资产名称不能为空")
    if os.path.isabs(relative_path) or relative_path.startswith("/"):
        raise HTTPException(status_code=400, detail="资产路径必须是相对路径")

    target_path = validate_secure_skill_path(skill_id, relative_path)
    if "\\" in relative_path:
        raise HTTPException(status_code=400, detail="资产路径不允许包含反斜杠")
    normalized_path = relative_path.replace("\\", "/")
    path_parts = [part for part in normalized_path.split("/") if part]
    if any(part in {".", ".."} for part in path_parts):
        raise HTTPException(status_code=400, detail="资产路径不允许包含相对目录段")
    if any(part.startswith(".") and part not in {".", ".."} for part in path_parts):
        raise HTTPException(status_code=400, detail="不允许创建隐藏文件或文件夹")

    if asset_type == "file":
        _, ext = os.path.splitext(target_path.lower())
        if ext not in EDITABLE_TEXT_EXTENSIONS:
            raise HTTPException(status_code=400, detail="只允许新建可在线编辑的文本类文件")
    return target_path

def _skill_display_path(skill_dir: str) -> str:
    """技能目录的**前端展示路径**：短、可辨识、不暴露无关的主机绝对路径。

    历史实现写死 ``f"data/skills/{skill_id}"``：平台与个人技能共用同一个元数据函数，
    于是「我的技能」卡片也显示 ``data/skills/xxx``，而个人技能的真身在
    ``<工作区根>/<user_key>/skills/xxx``——用户会以为两类技能在同一目录，发布确认框里
    也会把"打包的是哪个目录"说错。

    规则（按优先级，命中即返回）：

    1. 平台数据根 ``/app/data`` 下 → 相对 ``/app``：容器内即
       ``data/skills/<id>`` 与 ``data/agent_workspaces/<user_key>/skills/<id>``；
    2. 用户工作区根下 → 相对其祖父目录：本地开发同样得到
       ``data/agent_workspaces/<user_key>/skills/<id>``；
    3. ``$HOME`` 下 → ``~/…``（本地开发时平台技能根 ``~/.agents/skills`` 走这条）；
    4. 其它 → 原样返回绝对路径（宁可长，也不编一个看起来合理的假路径）。
    """
    try:
        path = os.path.abspath(str(skill_dir or ""))
    except Exception:  # noqa: BLE001
        return str(skill_dir or "")

    def _under(base: str) -> bool:
        if not base:
            return False
        return path == base or path.startswith(base + os.sep)

    if _under("/app/data"):
        return os.path.relpath(path, "/app")
    try:
        from app.services.ai.runtime.agentscope.workspace import default_workspace_root

        workspace_root = os.path.abspath(default_workspace_root())
        if _under(workspace_root):
            # 相对「data 目录」→ data/agent_workspaces/<user_key>/skills/<id>
            return os.path.relpath(path, os.path.dirname(os.path.dirname(workspace_root)))
    except Exception:  # noqa: BLE001 - 路径展示失败不能影响列表
        pass
    home = os.path.expanduser("~")
    if home and _under(home):
        return "~/" + os.path.relpath(path, home)
    return path


def parse_skill_metadata(skill_id: str, skill_md_path: str) -> dict:
    """读取技能元数据（列表/详情/资源范围共用），解析委托给唯一实现。

    这里曾是**第三份** frontmatter 解析器：不剥 BOM、还自带一套「默认 name=id、
    description=暂无技能描述、enabled=true」的兜底，于是同一个 SKILL.md 在列表页与运行时
    可能给出不同结果（BOM 文件在运行时是禁用、在列表页永远是启用）。现在统一委托
    :func:`app.utils.skill_metadata.parse_skill_frontmatter`，只在其上补齐本页需要的字段
    与默认值语义：

    * ``path``：前端展示用的路径，由技能目录真实位置反推（见 :func:`_skill_display_path`），
      平台技能与个人技能因此显示各自不同的前缀；
    * ``name``：缺省回落技能 ID；``description``：缺省回落「暂无技能描述」；
    * ``enabled``：缺省 ``"true"``（字符串，与 frontmatter 原生形态一致，判定统一走
      :func:`app.utils.skill_metadata.is_skill_enabled`）。

    代价是 YAML 块标量（``description: >-`` 多行）不再被拼接——该能力只有这份解析器有，
    而所有消费方（运行时、注入、列表）都以 skill_metadata 的单行口径为准，保留两套只会
    继续漂移。多行描述请写成单行或改用 ``\\n``。
    """
    meta = parse_skill_frontmatter(skill_id, skill_md_path)
    metadata = {
        "id": skill_id,
        "name": (meta.get("name") or skill_id),
        "description": (meta.get("description") or "").strip() or "暂无技能描述",
        # 真实位置（平台技能库 / 个人工作区各自不同），由技能目录反推，见
        # _skill_display_path 的规则说明。
        "path": _skill_display_path(os.path.dirname(str(skill_md_path or "")) or skill_id),
        "enabled": str(meta.get("enabled", "true")),
        # 业务分组：单值，只服务技能工作台的页签与筛选（不参与权限、不进 AI 提示词）。
        # 平台与个人技能共用这一个解析函数，所以两边同时就有了。
        "group": get_skill_group(meta),
    }
    return metadata

def get_path_modified_at(path: str) -> int:
    try:
        if os.path.exists(path):
            return int(os.path.getmtime(path))
    except OSError:
        pass
    return 0

def get_skill_modified_at(skill_dir: str, skill_md_path: str) -> int:
    return max(get_path_modified_at(skill_dir), get_path_modified_at(skill_md_path))

def get_file_tree(dir_path: str, base_path: str) -> list:
    """
    递归读取技能文件夹物理文件树结构
    """
    tree = []
    if not os.path.exists(dir_path) or os.path.islink(dir_path):
        return tree
    base_real = os.path.realpath(base_path)
    try:
        for item in sorted(os.listdir(dir_path)):
            if item.startswith("."):
                continue  # 忽略隐藏文件
            full_path = os.path.join(dir_path, item)
            # 拒绝跟随符号链接：防止暴露宿主机外部目录或因循环软链触发 RecursionError
            if os.path.islink(full_path):
                continue
            full_real = os.path.realpath(full_path)
            try:
                if os.path.commonpath([base_real, full_real]) != base_real:
                    continue
            except ValueError:
                continue
            rel_path = os.path.relpath(full_path, base_path)
            is_dir = os.path.isdir(full_path)

            node = {
                "name": item,
                "path": rel_path,
                "is_dir": is_dir,
                "modified_at": get_path_modified_at(full_path),
            }
            if is_dir:
                node["children"] = get_file_tree(full_path, base_path)
            else:
                try:
                    node["size"] = os.path.getsize(full_path)
                except Exception:
                    node["size"] = 0
            tree.append(node)
    except Exception as e:
        logger.error(f"[Skills] Error generating tree for {dir_path}: {e}")
    return tree

async def _resolve_platform_publishers(
    session: AsyncSession, platform_skill_ids: list[str]
) -> dict[str, dict[str, Any]]:
    """按平台技能 ID 反查「由谁发布」，供技能列表展示归属。

    平台技能的 SKILL.md 里只有 ``platform_skill_id``，没有作者，所以只能回
    ``skill_publications.source_user_id`` 取；作者被删后该列为 NULL，显示「已注销用户」。
    同时带回谱系 ID：管理员的「发布历史」按 ``publication_id`` 查，平台技能 ID 不能替代。

    查询失败返回空表：技能列表的可用性优先于展示归属（与 forbidden 标记同一策略）。
    """
    if not platform_skill_ids:
        return {}

    try:
        rows = (
            await session.execute(
                select(
                    SkillPublication.platform_skill_id,
                    SkillPublication.id,
                    SkillPublication.source_user_id,
                ).where(SkillPublication.platform_skill_id.in_(platform_skill_ids))
            )
        ).all()
    except Exception:
        logger.warning("[Skills] Failed to resolve publishers for the catalog", exc_info=True)
        return {}

    owner_ids = {int(owner_id) for _, _, owner_id in rows if owner_id is not None}
    names: dict[int, str] = {}
    if owner_ids:
        try:
            user_rows = (
                await session.execute(
                    select(User.id, User.real_name, User.user_name).where(User.id.in_(owner_ids))
                )
            ).all()
        except Exception:
            logger.warning("[Skills] Failed to resolve publisher names", exc_info=True)
            user_rows = []
        for user_id, real_name, user_name in user_rows:
            display = (real_name or user_name or "").strip()
            if display:
                names[int(user_id)] = display

    publishers: dict[str, dict[str, Any]] = {}
    for platform_skill_id, publication_id, owner_id in rows:
        if owner_id is None:
            publishers[platform_skill_id] = {
                "publication_id": publication_id,
                "user_id": None,
                "name": DELETED_ACTOR_NAME,
            }
            continue
        # 用户行在但姓名全空：退回 ID，别显示一个空格
        publishers[platform_skill_id] = {
            "publication_id": publication_id,
            "user_id": int(owner_id),
            "name": names.get(int(owner_id)) or f"用户 {int(owner_id)}",
        }
    return publishers


def _merge_personal_skill_candidates(
    platform_items: List[Dict[str, Any]],
    user: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """把当前用户的个人技能并入技能候选（智能体技能配置面板专用）。

    为什么需要它：智能体开启「自定义技能」后，白名单是**硬边界**——个人技能也必须出现在
    名单里才能被该智能体使用。如果候选列表只有平台技能，管理员就永远选不到个人技能，
    用户的个人技能会被无声地挡在门外。

    合并规则与运行时保持一致：**同名时个人版覆盖公共版**，同一个 id 只返回一条，
    并标 ``overrides_platform`` 让面板说明「勾它跑的是我的这一版」。所以面板不需要
    （也无法）表达「只要公共版不要个人版」。

    个人技能的 ``forbidden`` 恒为 False：``forbidden_skills`` 是平台技能的权限项，
    个人技能属于用户自己的资产，不在其作用范围（与 policy 侧口径一致）。

    这里刻意不吞异常静默：拿不到个人技能目录只意味着「这次没有个人候选」，
    记 warning 即可，不能让整个技能列表 500——那会让配置面板彻底打不开。
    """
    try:
        from app.services.ai.skill_resolver import (
            SCOPE_PERSONAL,
            get_user_personal_skills_dir,
            scan_skill_dir_cached,
        )

        personal_dir = get_user_personal_skills_dir(user)
        if not personal_dir or not os.path.isdir(personal_dir):
            return platform_items

        platform_ids = {str(item.get("id") or "") for item in platform_items}
        personal_items: List[Dict[str, Any]] = []
        for meta in scan_skill_dir_cached(personal_dir, SCOPE_PERSONAL, allow_seed=True):
            skill_id = str(meta.get("id") or "").strip()
            if not skill_id:
                continue
            personal_items.append(
                {
                    "id": skill_id,
                    "name": meta.get("name") or skill_id,
                    "description": meta.get("description") or "暂无技能描述",
                    # enabled 保持 frontmatter 原生形态（字符串），
                    # 判定统一走 is_skill_enabled，不在这里另造一套布尔口径
                    "enabled": meta.get("enabled", "true"),
                    "modified_at": meta.get("modified_at"),
                    "scope": SCOPE_PERSONAL,
                    "overrides_platform": skill_id in platform_ids,
                    "forbidden": False,
                    "publication_id": None,
                    "publisher": None,
                }
            )
        if not personal_items:
            return platform_items

        personal_ids = {item["id"] for item in personal_items}
        # 个人版覆盖同名公共版：candidates 里同一个 id 只能出现一次，
        # 否则管理员会以为可以「勾公共版不勾个人版」——运行时做不到这件事。
        merged = [
            item for item in platform_items if str(item.get("id") or "") not in personal_ids
        ]
        merged.extend(personal_items)
        return merged
    except Exception as exc:  # noqa: BLE001 - 个人候选缺失不该让面板打不开
        logger.warning("[Skills] Failed to merge personal skill candidates: %s", exc)
        return platform_items


@router.get("", response_model=Dict[str, Any])
async def list_skills(
    user: Dict = Depends(require_api_key),
    agent_id: Optional[str] = Query(
        None,
        description="会话所属智能体；传入后 forbidden 标记并入该智能体的智能体级禁用",
    ),
    include_personal: bool = Query(
        False,
        description=(
            "并入当前用户的个人技能（智能体技能配置面板用）。"
            "同名时个人版覆盖公共版，同一个 id 只返回一条，并标 overrides_platform"
        ),
    ),
    session: AsyncSession = Depends(get_db_session),
):
    """
    扫描技能物理目录，解析 SKILL.md 返回技能列表。
    平台技能目录可供登录用户查询和使用；创建、编辑、删除等管理操作
    仍由 element:skills:admin 单独保护。

    每条带 ``forbidden`` 标记：被权限侧禁用（forbidden_skills）的公共技能**仍会返回**——
    前端要显示"技能还在、只是被管理员禁用"而不是让它凭空消失，但会据此置灰不可挂载。
    被禁用 / 无权限的普通用户请求不再下发 ``description`` 与 ``path``（保留识别字段），
    平台技能管理员例外；内容读取接口同步拒绝返回正文，不能只靠前端遮住。

    ``agent_id`` 决定 ``forbidden`` 的作用域：传了就是「全局 ∪ 该智能体」，不传只有全局。
    这个参数不能省——漏传时前端会把"只在该智能体被禁"的技能显示为可挂载，用户挂上后
    被后端 ``drop_forbidden_skill_items`` 静默丢弃（只写 warning 日志），界面全无反馈，
    用户只会以为技能坏了。带上它，技能中心在该智能体里直接置灰，连试都试不了。
    """
    skills_list = []
    if not os.path.exists(settings.SKILLS_DIR):
        return {"status": "success", "data": []}

    # 策略查询失败不能让整个技能列表 500：退化为“不标记”，但描述 / 路径仍要脱敏，
    # 不能把“无法确认权限”当成“没有 forbidden”。
    try:
        from app.services.ai.skills.policy import get_forbidden_skill_ids_with_resolution

        forbidden_skill_ids, forbidden_resolved = await get_forbidden_skill_ids_with_resolution(
            user.get("user_id") or user.get("id"), agent_id
        )
    except Exception:
        logger.warning("[Skills] Failed to resolve forbidden skills for the catalog", exc_info=True)
        forbidden_skill_ids = set()
        forbidden_resolved = False

    forbidden_skill_ids_fold = {
        str(sid).strip().casefold() for sid in forbidden_skill_ids if str(sid).strip()
    }
    try:
        for item in sorted(os.listdir(settings.SKILLS_DIR)):
            item_path = os.path.join(settings.SKILLS_DIR, item)
            if os.path.isdir(item_path) and not os.path.islink(item_path) and not item.startswith("."):
                skill_md = os.path.join(item_path, "SKILL.md")
                meta = parse_skill_metadata(item, skill_md)
                meta["modified_at"] = get_skill_modified_at(item_path, skill_md)
                meta["forbidden"] = str(item).strip().casefold() in forbidden_skill_ids_fold
                skills_list.append(meta)
    except Exception as e:
        logger.error(f"[Skills] Failed to list skills: {e}")
        raise HTTPException(status_code=500, detail=str(e))
        
    # 发布归属：平台技能目录里没有作者信息（SKILL.md 只落 platform_skill_id），
    # 只能回发布谱系反查。查不到就是 None，前端不占位。
    publishers = await _resolve_platform_publishers(session, [item["id"] for item in skills_list])
    for item in skills_list:
        info = publishers.get(item["id"])
        # publication_id 单独给：管理员的「发布历史」要按谱系 ID 查，平台技能 ID 不能替代
        item["publication_id"] = info["publication_id"] if info else None
        item["publisher"] = {"user_id": info["user_id"], "name": info["name"]} if info else None
        item["scope"] = "global"
        item["overrides_platform"] = False

    # 被禁用 / 当前账号无权限的公共技能仍留在目录里（让用户知道「谁被锁了」），
    # 但描述与物理路径此刻已经是秘密：前端不渲染之外，清单接口本身也不能再下发。
    # 管理员例外，否则会失去管理时需要的上下文。
    locked_platform_items = [
        item
        for item in skills_list
        if item.get("forbidden") or not is_skill_enabled(item)
    ]
    if locked_platform_items or not forbidden_resolved:
        can_manage = await _user_can_manage_platform_skills(user, session)
    else:
        can_manage = False
    if locked_platform_items:
        for item in locked_platform_items:
            if _platform_skill_lock_denial(
                forbidden=bool(item.get("forbidden")),
                enabled=item.get("enabled"),
                can_manage=can_manage,
            ):
                item["description"] = ""
                item["path"] = ""
                item["publisher"] = None
                item["publication_id"] = None
                item["modified_at"] = 0
    if not forbidden_resolved and not can_manage:
        # 权限集合未知时仍返回条目（列表可用），但全部平台条目的描述 / 路径 / 发布元信息先按下发
        # 秘密处理；否则 forbidden 技能会在权限服务故障期间从清单漏出正文摘要。
        for item in skills_list:
            item["description"] = ""
            item["path"] = ""
            item["publisher"] = None
            item["publication_id"] = None
            item["modified_at"] = 0

    if include_personal:
        skills_list = _merge_personal_skill_candidates(skills_list, user)

    return {"status": "success", "data": skills_list}


@router.get("/publication-requests", summary="列出待审核的平台技能发布申请")
async def list_skill_publication_requests(
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    return {"status": "success", "data": await list_pending_publications(session)}


@router.get("/publication-requests/{version_id}", summary="查看平台技能发布申请")
async def get_skill_publication_request(
    version_id: str,
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await get_publication_version(session, version_id=version_id, include_snapshot=True)
        snapshot_path = data.get("snapshot_path")
        if snapshot_path and os.path.isdir(snapshot_path):
            data["file_tree"] = get_file_tree(snapshot_path, snapshot_path)
            skill_md_path = os.path.join(snapshot_path, "SKILL.md")
            if os.path.exists(skill_md_path):
                with open(skill_md_path, "r", encoding="utf-8", errors="replace") as handle:
                    data["skill_md_content"] = handle.read()
        return {"status": "success", "data": data}
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/publication-requests/{version_id}/file", summary="读取发布申请快照内的文本文件")
async def get_skill_publication_request_file(
    version_id: str,
    path: str,
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    """读取审核快照里的单个文本文件，用于核验 scripts/ 等可执行内容。

    审核面板此前只看得到 SKILL.md，而技能包允许携带任意脚本与资源文件——等于
    「审核通过」会把从未被人看过的可执行代码发布进公共技能库，而界面文案却写着
    「审查文件 Diff 与代码合规性」。这里按**快照**（提交那一刻的不可变副本）读取，
    保证审的与将要发布的确实是同一份内容。

    安全约束：只读、只允许文本扩展名、单文件 1MB 上限，且路径在 ``realpath`` 解析后
    必须仍落在该 version 的快照目录内（软链接同样无法越界）。
    """
    try:
        data = await get_publication_version(session, version_id=version_id, include_snapshot=True)
        content = read_snapshot_text_file(data.get("snapshot_path") or "", path)
        return {"status": "success", "path": path, "content": content}
    except HTTPException:
        raise
    except SnapshotFileError as exc:
        # 越界 / 不存在 / 非文本 / 过大：都是调用方问题，不该报 500
        status_code = 404 if "不存在" in str(exc) else 400
        raise HTTPException(status_code=status_code, detail=str(exc))
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        logger.error("[Skills] Failed to read publication snapshot file %s: %s", path, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/publication-requests/{version_id}/credential-audit", summary="对发布申请快照执行凭据规范扫描体检")
async def audit_skill_publication_request_credentials(
    version_id: str,
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    """只读静态扫描发布申请快照内的 Python/Bash 脚本并联动凭据元数据核验。

    仅读取脚本静态源码与凭据元数据（绝不解密明文、不执行脚本），帮助审核员在批准前
    拦截硬编码密钥、误用环境变量以及引用不存在/未开启脚本可用的凭据。
    """
    try:
        data = await get_publication_version(session, version_id=version_id, include_snapshot=True)
        snapshot_path = data.get("snapshot_path") or ""
        if not snapshot_path or not os.path.isdir(snapshot_path):
            raise HTTPException(status_code=404, detail="发布快照目录不存在")

        user_id = str(user.get("user_id") or user.get("id") or "")
        dept_code = str(user.get("dept_code") or "") or None
        is_system_admin = str(user.get("role") or "") == "admin"
        report = await audit_skill_directory(
            session,
            skill_dir=snapshot_path,
            skill_id=str(data.get("platform_skill_id") or data.get("source_skill_id") or version_id),
            user_id=user_id,
            dept_code=dept_code,
            include_all_system=is_system_admin,
        )
        return {"status": "success", "data": report}
    except HTTPException:
        raise
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        logger.error("[Skills] Failed to audit publication snapshot %s: %s", version_id, exc)
        raise HTTPException(status_code=500, detail="脚本凭据体检失败")


@router.post("/publication-requests/{version_id}/approve", summary="通过并发布平台技能")
async def approve_skill_publication_request(
    version_id: str,
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        data = await approve_publication(session, version_id=version_id, reviewer=user)
        await session.commit()
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="approve_platform_skill")
        except Exception:  # noqa: BLE001
            pass
        return {"status": "success", "data": data}
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PublicationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/publication-requests/{version_id}/reject", summary="驳回平台技能发布申请")
async def reject_skill_publication_request(
    version_id: str,
    req: RejectPublicationRequest,
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    if not req.comment.strip():
        raise HTTPException(status_code=422, detail="驳回原因不能为空")
    try:
        data = await reject_publication(
            session,
            version_id=version_id,
            reviewer=user,
            comment=req.comment,
        )
        return {"status": "success", "data": data}
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PublicationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/publications", summary="列出当前已发布的平台技能（供下架使用）")
async def list_publications(
    include_revoked: bool = Query(
        False,
        description="true 时返回「曾经发布过」的谱系（含已下架），用于查看历史",
    ),
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    """列出平台技能发布记录，权限沿用 ``element:skills:admin``。

    默认只返回「当前线上版本」那一条：``SUPERSEDED`` 历史版本、已驳回/已撤销/已下架的
    版本都不在可下架范围内，列出来只会让管理员点了得到 409。

    ``include_revoked=true`` 换成另一套视图：每条**曾经发布过**的谱系一行（含已下架），
    用于「技能下架后仍能点开历史」。两个视图都只读，不改变任何状态判定。
    """
    if include_revoked:
        items = await list_publication_lineages(session)
    else:
        items = await list_published_publications(session)
    return {"status": "success", "data": {"items": items}}


@router.get("/publication-history", summary="查看任意平台技能的发布/审核历史")
async def get_skill_publication_history(
    publication_id: str = Query(..., description="发布谱系 ID（已发布列表里的 publication_id）"),
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    """管理员视角：按 ``publication_id`` 查看任意作者的谱系时间线。

    用 ``publication_id`` 而不是 ``skill_id`` 定位：个人技能 ID 只在作者自己的目录里唯一，
    不同用户可以有同名技能；只有谱系 ID 能精确指向「这一条发布记录」。
    权限沿用 ``element:skills:admin``，与「待审核 / 已发布」一致。
    """
    try:
        data = await get_publication_history(session, publication_id=publication_id)
        return {"status": "success", "data": data}
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        logger.error("[Skills] Failed to load publication history %s: %s", publication_id, exc)
        raise HTTPException(status_code=500, detail="获取技能发布历史失败")


@router.post("/publications/{version_id}/revoke", summary="下架已发布的平台技能")
async def revoke_skill_publication(
    version_id: str,
    req: RevokePublicationRequest,
    user: Dict = Depends(skill_publication_reviewer),
    session: AsyncSession = Depends(get_db_session),
):
    """下架：撤回已发布版本，技能从公共库消失，但保留可重新发布的能力。

    与删除的区别：**保留**发布谱系（``platform_skill_id`` / ``snapshot_path``），作者可以
    在原技能上重新提交、重新审核，复用同一个平台技能 ID 重新物化目录。

    返回该发布谱系的 payload 加上 ``synced`` / ``warnings``（与重命名、删除同一风格）：
    下架会让公共技能目录真的消失，因此智能体白名单与会话挂载里的引用必须同步清理，
    清理不了的要在 ``warnings`` 里如实告知，不能静默留下断链。
    """
    if not (req.comment or "").strip():
        raise HTTPException(status_code=422, detail="下架原因不能为空")
    try:
        data = await revoke_published_version(
            session,
            version_id=version_id,
            reviewer=user,
            comment=req.comment,
        )
    except PublicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PublicationConflictError as exc:
        # 重复下架 / 非当前发布版本 / 未发布：都是状态冲突，必须 409 而不是 500
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    # 主操作（REVOKED / 下架原因 / current_version=None）要先落库。后面
    # remove_skill_references 的各个「尽力而为」子步骤在失败时会 rollback 本会话，
    # 若此时主状态还只在同一个未提交事务里，会被一起回滚而目录已经删除。
    await session.commit()

    platform_skill_id = data.get("platform_skill_id")
    report = await remove_skill_references(
        session, skill_id=platform_skill_id or "", scope="global", actor=user
    )
    try:
        from app.services.ai.runtime.agentscope.workspace import (
            invalidate_skill_discovery_cache_globally,
        )

        await invalidate_skill_discovery_cache_globally(reason="revoke_platform_skill")
    except Exception:  # noqa: BLE001
        pass
    data.update({"synced": report.get("synced", {}), "warnings": report.get("warnings", [])})
    return {
        "status": "success",
        "data": data,
        "message": f"平台技能 {data.get('name') or platform_skill_id} 已下架",
    }


@router.get("/{skill_id}/preview", response_model=Dict[str, Any])
async def preview_skill_md(
    skill_id: str,
    user: Dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """
    只读预览 SKILL.md，供聊天页技能抽屉与只读模式下的技能详情使用。

    仅需登录：已启用的平台技能可供普通用户查看；被禁用或当前账号无权限时禁止读正文。
    平台技能管理员例外，否则无法管理被停用的技能。创建/编辑/删除等管理动作仍由
    ``element:skills:admin`` 单独保护。
    """
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="技能未找到")

        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        meta = parse_skill_metadata(skill_id, skill_md_path)
        await _ensure_platform_skill_content_access(skill_id, meta, user, session)

        skill_md_content = ""
        if os.path.exists(skill_md_path):
            with open(skill_md_path, "r", encoding="utf-8", errors="replace") as f:
                skill_md_content = f.read()

        return {
            "status": "success",
            "data": {
                "id": skill_id,
                "name": meta.get("name", skill_id),
                "description": meta.get("description", ""),
                "skill_md_content": skill_md_content,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to preview SKILL.md for {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("", response_model=Dict[str, Any])
async def create_skill(
    req: SkillCreateRequest,
    user: Dict = Depends(skill_platform_admin)
):
    """
    在线新建技能目录并初始化默认 SKILL.md 模版
    """
    try:
        skill_dir = validate_secure_skill_path(req.id)
        if os.path.exists(skill_dir):
            raise HTTPException(status_code=400, detail="该技能ID已存在")

        os.makedirs(os.path.dirname(skill_dir), exist_ok=True)
        try:
            # exists 检查与创建之间另一请求仍可能抢先；排他 mkdir 才是真正的占位。
            os.mkdir(skill_dir)
        except FileExistsError as exc:
            raise HTTPException(status_code=400, detail="该技能ID已存在") from exc
        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")

        default_content = build_default_skill_md(req.name, req.description, req.group)

        # x 模式不覆盖并发出现的同名 SKILL.md（该目录刚由我们独占创建）。
        with open(skill_md_path, "x", encoding="utf-8") as f:
            f.write(default_content)

        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="create_skill")
        except Exception:
            pass

        return {"status": "success", "message": f"技能 {req.id} 创建成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to create skill {req.id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{skill_id}/group", response_model=Dict[str, Any])
async def update_skill_group(
    skill_id: str,
    req: SkillGroupUpdateRequest,
    user: Dict = Depends(skill_platform_admin),
):
    """设置 / 清除**平台技能**的业务分组（只改 SKILL.md frontmatter 里那一行）。

    单开一个端点而不是复用「编辑 SKILL.md 文件」：后者要求前端把整份正文回传，而列表页
    只持有元数据——真按那条路走就得先读全文再覆盖，中间任何时序差（有人正好在网页编辑器
    里改过正文）都会把正文冲掉。这里只动分组行，正文一个字节不碰。

    分组写进文件而不是数据库，是为了让它在复制 / 分享 / 发布时跟着技能走；代价是改分组
    等于改文件，因此必须走这个接口（而不是让前端直接拼文件内容）。
    """
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        if not os.path.exists(skill_md_path):
            raise HTTPException(status_code=404, detail="技能不存在或缺少 SKILL.md")
        if not set_skill_group_in_file(skill_md_path, req.group):
            raise HTTPException(status_code=500, detail="写入技能分组失败，请确认文件可写")
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="set_skill_group")
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": "success",
            "group": get_skill_group(parse_skill_frontmatter(skill_id, skill_md_path)),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to update group for {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{skill_id}", response_model=Dict[str, Any])
async def get_skill_detail(
    skill_id: str,
    user: Dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """
    获取指定技能的详情，包括 SKILL.md 文本和物理目录树。

    只读接口：已启用的平台技能对登录用户可见；被禁用或当前账号无权限的技能只能
    在列表里看到锁定后的识别信息，详情内容一律 403。平台技能管理员保留管理入口。
    """
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="技能未找到")
            
        skill_md_path = os.path.join(skill_dir, "SKILL.md")
        if os.path.islink(skill_md_path):
            raise HTTPException(status_code=403, detail="安全拦截：SKILL.md 不允许为符号链接")
        meta = parse_skill_metadata(skill_id, skill_md_path)
        forbidden = await _ensure_platform_skill_content_access(
            skill_id, meta, user, session
        )

        skill_md_content = ""
        if os.path.exists(skill_md_path):
            with open(skill_md_path, "r", encoding="utf-8", errors="replace") as f:
                skill_md_content = f.read()

        file_tree = get_file_tree(skill_dir, skill_dir)

        return {
            "status": "success",
            "data": {
                "id": skill_id,
                "name": meta.get("name", skill_id),
                "description": meta.get("description", ""),
                # 完整技能路径：详情抽屉要展示全文（卡片上那行是 truncate 的）
                "path": meta.get("path", ""),
                "forbidden": forbidden,
                "skill_md_content": skill_md_content,
                "file_tree": file_tree
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to fetch detail for {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{skill_id}/files", response_model=Dict[str, Any])
async def get_skill_file_content(
    skill_id: str,
    path: str,
    user: Dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """
    在线读取指定技能目录下的文本文件内容 (如脚本文件)。

    只读接口：已启用的技能对登录用户可见；被禁用 / 无权限的公共技能与详情一样
    不可读内容，平台技能管理员例外。仍受 ``EDITABLE_TEXT_EXTENSIONS`` 白名单限制，
    二进制与非文本文件（含无扩展名文件）不可读。写入走 PUT 同路径，仍需
    ``element:skills:admin``。
    """
    try:
        file_path = validate_secure_skill_path(skill_id, path)
        _validate_visible_relative_path(path)
        skill_dir = validate_secure_skill_path(skill_id)
        meta = parse_skill_metadata(skill_id, os.path.join(skill_dir, "SKILL.md"))
        await _ensure_platform_skill_content_access(skill_id, meta, user, session)
        if not os.path.isfile(file_path):
            raise HTTPException(status_code=404, detail="文件不存在")
            
        # 安全阻断：禁止读取非文本类型
        _, ext = os.path.splitext(file_path.lower())
        if ext not in EDITABLE_TEXT_EXTENSIONS:
            raise HTTPException(status_code=400, detail="只允许在线读取文本类配置文件及脚本")
            
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
            
        return {"status": "success", "content": content}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to read file {path} in {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{skill_id}/credential-audit", summary="对平台技能脚本执行凭据规范扫描体检")
async def audit_platform_skill_credentials(
    skill_id: str,
    user: Dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """只读静态扫描平台技能目录内的 Python/Bash 脚本，结合凭据元数据输出体检报告。"""
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="技能未找到")

        meta = parse_skill_metadata(skill_id, os.path.join(skill_dir, "SKILL.md"))
        await _ensure_platform_skill_content_access(skill_id, meta, user, session)

        user_id = str(user.get("user_id") or user.get("id") or "")
        dept_code = str(user.get("dept_code") or "") or None
        is_system_admin = str(user.get("role") or "") == "admin"
        report = await audit_skill_directory(
            session,
            skill_dir=skill_dir,
            skill_id=skill_id,
            user_id=user_id,
            dept_code=dept_code,
            include_all_system=is_system_admin,
            scope="global",
        )
        return {"status": "success", "data": report}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[Skills] Failed to audit skill %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="脚本凭据体检失败")


def _can_manage_platform_skill_global_env(user: Dict[str, Any]) -> bool:
    """仅系统管理员（role == 'admin'）可维护平台技能的全局默认凭据绑定。

    与凭据中心（secrets.py `_is_admin`）及 MCP / API / 脚本工具全局绑定口径保持
    100% 一致：全局默认绑定动的是系统级凭据，若放开给非系统管理员，在存在未授权
    系统凭据时整表保存会造成静默误删。
    """
    return str(user.get("role") or "") == "admin"


@router.get("/{skill_id}/env-bindings", summary="获取平台技能的环境变量凭据绑定")
async def get_platform_skill_env_bindings(
    skill_id: str,
    user: Dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """查询平台技能的全局默认绑定 + 当前用户的个人覆盖绑定（绝不返回凭据明文）。"""
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="技能未找到")

        meta = parse_skill_metadata(skill_id, os.path.join(skill_dir, "SKILL.md"))
        await _ensure_platform_skill_content_access(skill_id, meta, user, session)

        user_id = str(user.get("user_id") or user.get("id") or "")
        dept_code = str(user.get("dept_code") or "") or None
        is_system_admin = _can_manage_platform_skill_global_env(user)
        data = await get_skill_env_bindings(
            session,
            scope="global",
            skill_id=skill_id,
            user_id=user_id,
            dept_code=dept_code,
            can_edit_global=is_system_admin,
            include_all_system=is_system_admin,
        )
        return {"status": "success", "data": data}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[Skills] Failed to load env bindings for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="加载技能环境变量绑定失败")


@router.put("/{skill_id}/env-bindings", summary="保存平台技能的环境变量凭据绑定")
async def update_platform_skill_env_bindings(
    skill_id: str,
    req: SkillEnvBindingsSaveRequest,
    user: Dict = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
):
    """整表原子保存平台技能的个人覆盖绑定或管理员全局默认绑定。"""
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.exists(skill_dir) or not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="技能未找到")

        meta = parse_skill_metadata(skill_id, os.path.join(skill_dir, "SKILL.md"))
        await _ensure_platform_skill_content_access(skill_id, meta, user, session)

        user_id = str(user.get("user_id") or user.get("id") or "")
        dept_code = str(user.get("dept_code") or "") or None
        actor_name = str(user.get("real_name") or user.get("user_name") or user.get("username") or "") or None
        is_system_admin = _can_manage_platform_skill_global_env(user)
        data = await save_skill_env_bindings(
            session,
            scope="global",
            skill_id=skill_id,
            items=[item.model_dump() for item in req.items],
            is_global=bool(req.is_global),
            user_id=user_id,
            actor_name=actor_name,
            dept_code=dept_code,
            can_edit_global=is_system_admin,
            is_system_admin=is_system_admin,
        )
        return {"status": "success", "data": data, "message": "技能环境变量绑定已保存"}
    except SkillEnvPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except SkillEnvBindingError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[Skills] Failed to save env bindings for %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail="保存技能环境变量绑定失败")

@router.get("/{skill_id}/export", summary="导出平台技能为 zip 压缩包")
async def export_skill_archive(
    skill_id: str,
    user: Dict = Depends(skill_platform_admin),
):
    """把整个技能目录打包下载，便于备份或迁移到其它环境/账号。"""
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="技能不存在")
        payload = build_skill_archive(skill_dir, arc_prefix=f"{skill_id}/")
        headers = {
            "Content-Disposition": f'attachment; filename="{skill_id}.zip"',
            "Content-Length": str(len(payload)),
        }
        return Response(content=payload, media_type="application/zip", headers=headers)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[Skills] Failed to export skill %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{skill_id}/download", summary="下载平台技能内的单个文件")
async def download_skill_file(
    skill_id: str,
    path: str,
    user: Dict = Depends(skill_platform_admin),
):
    """下载技能包内的单个文件（脚本、资源、说明文档等）。"""
    try:
        file_path = validate_secure_skill_path(skill_id, path)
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
        logger.error("[Skills] Failed to download file %s in %s: %s", path, skill_id, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@router.put("/{skill_id}/files", response_model=Dict[str, Any])
async def edit_skill_file(
    skill_id: str,
    req: FileEditRequest,
    user: Dict = Depends(skill_platform_admin)
):
    """
    编辑修改指定技能目录下的文本文件内容 (如 SKILL.md 或脚本)
    """
    try:
        # 先校验请求路径（含越界/非法 ID），再判技能目录是否存在：非法路径永远先
        # 得 403，不会因为「目录恰好不存在」被降到 404 而泄露存在性/顺序差异。
        file_path = validate_secure_skill_path(skill_id, req.path)
        _validate_visible_relative_path(req.path)
        skill_root = validate_secure_skill_path(skill_id)
        if not os.path.isdir(skill_root):
            raise HTTPException(status_code=404, detail="目标技能不存在")
        if os.path.isdir(file_path):
            raise HTTPException(status_code=400, detail="目标路径是目录，无法作为文件保存")
        
        # 安全阻断：禁止操作非文本类型
        _, ext = os.path.splitext(file_path.lower())
        if ext not in EDITABLE_TEXT_EXTENSIONS:
            raise HTTPException(status_code=400, detail="只允许在线编辑保存文本类配置文件及脚本")
            
        # 限制文件大小在 2MB 以内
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
            
        # 确保父级文件夹存在
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        
        # 直接 open("w") 会先把 SKILL.md 截成空文件：空 frontmatter 默认 enabled=true，
        # 读写并发时可能短暂绕过禁用。复用现有原子写（同目录临时文件 + replace）。
        from app.utils.skill_metadata import _atomic_write_text

        _atomic_write_text(file_path, req.content)
        # 技能发现/沙箱指纹缓存有 60 秒 TTL，任意文件改写都可能影响内容指纹或 enabled 状态：
        # 统一跨 Worker 失效。
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="edit_skill_md")
        except Exception:  # noqa: BLE001 - 缓存失效失败不该让保存报错
            pass
            
        return {"status": "success", "message": "保存成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to edit file {req.path} in {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/{skill_id}/files", response_model=Dict[str, Any])
async def create_skill_asset(
    skill_id: str,
    req: SkillAssetCreateRequest,
    user: Dict = Depends(skill_platform_admin)
):
    """在技能目录内显式创建空文本文件或文件夹。"""
    try:
        target_path = validate_new_asset_path(skill_id, req.path, req.type)
        parent_path = os.path.dirname(target_path)
        if not os.path.isdir(parent_path):
            raise HTTPException(status_code=400, detail="目标父文件夹不存在")
        if os.path.exists(target_path):
            raise HTTPException(status_code=409, detail="同名文件或文件夹已存在")

        # 「新建空文件」同样是技能目录的写入口：不判累计的话，循环建 0 字节文件
        # 就能绕过解压侧的文件数预算（目录不占文件预算，故只有 file 需要判）。
        if req.type != "folder":
            skill_root = validate_secure_skill_path(skill_id)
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

        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="create_skill_asset")
        except Exception:
            pass

        return {"status": "success", "message": "创建成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to create asset {req.path} in {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/{skill_id}/upload", response_model=Dict[str, Any])
async def upload_skill_file(
    skill_id: str,
    folder: Optional[str] = Form(None),
    file: UploadFile = File(...),
    user: Dict = Depends(skill_platform_admin)
):
    """
    上传物理文件（如 Python 辅助脚本）到指定的技能子目录下，单文件上限 10MB
    """
    try:
        sub_dir = _validate_visible_relative_path(folder or "", allow_empty=True)
        file_name = _validate_upload_filename(file.filename)
        target_path = validate_secure_skill_path(skill_id, os.path.join(sub_dir, file_name))

        # 单文件上传是技能目录的第二个写入口：先验目录存在，再校验文件数与总字节预算。
        skill_root = validate_secure_skill_path(skill_id)
        if not os.path.isdir(skill_root):
            raise HTTPException(status_code=404, detail="目标技能不存在")
        if os.path.isdir(target_path):
            raise HTTPException(status_code=400, detail="目标路径已存在同名目录，无法上传覆盖")
        existing_files = await asyncio.to_thread(
            count_files_under, skill_root, stop_above=MAX_FILES_PER_DIRECTORY
        )
        if os.path.exists(target_path):
            # 覆盖同名文件不新增 inode，不该被文件数上限拦住
            incoming_files = 0
        else:
            incoming_files = 1
        if existing_files + incoming_files > MAX_FILES_PER_DIRECTORY:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"技能 {skill_id} 文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                    "请先清理不再需要的文件后再上传"
                ),
            )

        # 流式分块读取并校验 10MB 上限，避免大请求体一次性读入内存致 OOM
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
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="upload_skill_file")
        except Exception:
            pass
            
        return {"status": "success", "message": f"文件 {file_name} 上传成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to upload file in {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/{skill_id}/files", response_model=Dict[str, Any])
async def delete_skill_file(
    skill_id: str,
    path: str,
    user: Dict = Depends(skill_platform_admin)
):
    """
    删除技能文件夹下的单个指定文件或子文件夹
    """
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        # 先按词法归约并校验位于 skill_dir 之内，再对归约后的相对路径逐段拦中间目录软链
        # （允许末端文件本身是软链以便安全 unlink），杜绝 `a/../symlink/SKILL.md` 绕过。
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

        # 安全防御：按归一化相对路径禁止直接删除技能根文件 SKILL.md（防御 ./SKILL.md 等绕过）
        if normalized_rel.lower() == "skill.md":
            raise HTTPException(status_code=400, detail="禁止直接删除核心规范文件 SKILL.md")

        if os.path.islink(target_path):
            os.unlink(target_path)
        elif os.path.isdir(target_path):
            shutil.rmtree(target_path)
        else:
            os.remove(target_path)

        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="delete_skill_file")
        except Exception:
            pass

        return {"status": "success", "message": "删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to delete file {path} in {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/{skill_id}", response_model=Dict[str, Any])
async def delete_entire_skill(
    skill_id: str,
    user: Dict = Depends(skill_platform_admin),
    session: AsyncSession = Depends(get_db_session),
):
    """彻底注销并递归清空删除技能根目录，同时清理三处引用。

    删除与重命名面对的是**同一套引用**，只做 ``shutil.rmtree`` 会留下三类断链：

    * ``ai_agent_versions.skills`` 白名单里留着已消失的 ID（管理员看不出智能体为什么少一个技能）；
    * Redis 会话挂载里的技能 chip 指向不存在的技能（用户点开是空的）；
    * ``skill_publications`` 里仍有一条指向不存在平台技能的「已发布」记录。

    发布血缘的处理取舍是**标记下架而不是物理删除**（见
    :func:`skill_publication_service.mark_platform_skill_publications_revoked` 的说明）：
    删记录会毁掉审核审计轨迹，并让作者重新提交时拿到一个全新的平台技能 ID（唯一索引），
    历史发布、智能体白名单、会话挂载就再也回不来了。标记下架则保留
    ``platform_skill_id`` 与 ``snapshot_path``，重新提交 → 重新审核即可复用同一 ID 重新物化。
    **快照目录刻意保留**：它是重新上架的唯一来源，删掉技能就真的不可恢复了。

    返回与重命名同样的 ``synced`` / ``warnings``：主操作（删目录）不回滚，引用同步尽力而为
    并如实回报，不静默成功。
    """
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.exists(skill_dir):
            raise HTTPException(status_code=404, detail="技能目录不存在")

        shutil.rmtree(skill_dir)
        # 少数老单测直接调用本函数（拿到的是 Depends 占位对象而非真实会话），
        # remove_skill_references 用鸭子类型识别并跳过依赖数据库的同步、写进 warnings。
        report = await remove_skill_references(
            session,
            skill_id=skill_id,
            scope="global",
            actor=user,
        )
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="delete_platform_skill")
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": "success",
            "data": report,
            "message": f"技能 {skill_id} 已被物理彻底移除",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to delete skill directory {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


#: 压缩包解压后的总量与文件数上限。上传本身已限 100MB，但高压缩比归档（zip bomb）
#: 可以把它膨胀成数 GB——个人技能上传是普通用户可用的入口，因此必须卡住解压侧。
#: 按上传上限的 5 倍留余量：正常技能包里压缩率本来就高，卡太紧会误伤。
#:
#: 数字本身已上移到 ``app.core.upload_limits``：技能目录还有第二个写入口
#: （模型侧的 write_skill_file 工具），两处必须共用同一份预算，否则口径会漂。
MAX_EXTRACTED_BYTES = SKILL_DIR_MAX_BYTES

#: 文件数上限是**独立维度**，不是体积上限的补充：0 字节文件的 ``file_size`` 为 0，
#: 实测 45KB 的 zip 就能解出 500 个空文件（每条约 90 字节归档开销）——按体积上限
#: 100MB 放行时，条目数可以到百万级。失控的文件数会耗尽 inode（ENOSPC 会连累所有
#: 上传/DB/日志写入），并让解压耗时按条目数线性增长。
#:
#: 口径是**目录累计**（目标目录已有文件数 + 本次归档文件数），不是「单次归档条目数」：
#: 只数单次的话，对同一个技能反复解包即可无限累计。数值统一到
#: ``app.core.upload_limits.MAX_FILES_PER_DIRECTORY``（与工作空间解压、各上传入口同一份）。
MAX_EXTRACTED_FILES = SKILL_DIR_MAX_FILES


def _guard_extract_budget(
    written_bytes: int, written_files: int, existing_files: int = 0
) -> None:
    """解压预算校验：超限即中止（避免高压缩比归档撑爆磁盘、或小文件洪水耗尽 inode）。

    ``existing_files`` 是目标目录**解压前**已有的文件数：文件数按「目录累计」判，
    否则对同一个技能反复解包就能无限累计，上限只拦单次。
    """
    if existing_files + written_files > MAX_EXTRACTED_FILES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"压缩包解压后技能目录文件数超过上限（{MAX_EXTRACTED_FILES} 个，"
                f"已有 {existing_files} 个）"
            ),
        )
    if written_bytes > MAX_EXTRACTED_BYTES:
        raise HTTPException(
            status_code=400,
            detail=(
                "压缩包解压后体积超过上限"
                f"（{MAX_EXTRACTED_BYTES // (1024 * 1024)}MB），请拆分后上传"
            ),
        )


def _assert_safe_extract_target(target_dir_real: str, parts: list[str]) -> str:
    """校验解压目标路径不逃逸且中间路径不含符号链接。"""
    current = target_dir_real
    for part in parts[:-1]:
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise HTTPException(status_code=400, detail="目标目录包含符号链接，已拦截解压写入")
    target_path = os.path.join(target_dir_real, *parts)
    if os.path.islink(target_path):
        raise HTTPException(status_code=400, detail="目标文件为符号链接，已拦截覆盖写入")
    target_real = os.path.realpath(target_path)
    try:
        if os.path.commonpath([target_dir_real, target_real]) != target_dir_real:
            raise HTTPException(status_code=400, detail="压缩包内包含非法越权路径")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="压缩包内包含非法越权路径") from exc
    return target_path


def safe_extract_archive(content: bytes, filename: str, target_dir: str):
    """
    安全解包 ZIP 或 TAR 压缩文件到指定的目标目录下。
    对解压出来的所有路径进行防路径穿越 (Zip Slip) 与防符号链接跟随校验。
    """
    os.makedirs(target_dir, exist_ok=True)
    target_dir_abs = os.path.realpath(target_dir)

    # 累计口径：目标目录解压前已有的文件也占预算（只数本次归档会被反复解包绕过）。
    existing_files = count_files_under(target_dir_abs, stop_above=MAX_EXTRACTED_FILES)

    file_like = BytesIO(content)
    lower_filename = filename.lower()
    
    if lower_filename.endswith(".zip"):
        try:
            with zipfile.ZipFile(file_like) as zf:
                written_bytes = 0
                written_files = 0
                for member in zf.infolist():
                    # 忽略 ZIP 内的符号链接条目（Unix mode 0o120000）
                    if ((member.external_attr >> 16) & 0o170000) == 0o120000:
                        continue
                    # 规范化路径分割符并忽略当前目录段 "."（如 `zip -r pkg.zip .` 产生的 `./SKILL.md`）
                    parts = [
                        p
                        for p in member.filename.replace("\\", "/").split("/")
                        if p and p != "."
                    ]
                    if not parts:
                        continue
                    if any(part == ".." for part in parts):
                        raise HTTPException(status_code=400, detail="压缩包内包含非法越权路径")
                    if any(part.startswith(".") for part in parts):
                        continue
                    if "__MACOSX" in parts:
                        continue

                    # 防范路径穿越与符号链接逃逸：拼接并验证
                    target_path = _assert_safe_extract_target(target_dir_abs, parts)
                    
                    if member.is_dir():
                        os.makedirs(target_path, exist_ok=True)
                    else:
                        # 先按归档里声明的大小拦一道（少写盘），写盘时再按实际字节复核
                        written_files += 1
                        written_bytes += max(0, int(member.file_size or 0))
                        _guard_extract_budget(written_bytes, written_files, existing_files)
                        os.makedirs(os.path.dirname(target_path), exist_ok=True)
                        actual = 0
                        with zf.open(member) as source, open(target_path, "wb") as target:
                            while True:
                                chunk = source.read(1024 * 1024)
                                if not chunk:
                                    break
                                actual += len(chunk)
                                if written_bytes - int(member.file_size or 0) + actual > MAX_EXTRACTED_BYTES:
                                    raise HTTPException(
                                        status_code=400,
                                        detail=(
                                            "压缩包解压后体积超过上限"
                                            f"（{MAX_EXTRACTED_BYTES // (1024 * 1024)}MB），请拆分后上传"
                                        ),
                                    )
                                target.write(chunk)
                        written_bytes += actual - max(0, int(member.file_size or 0))
        except zipfile.BadZipFile:
            raise HTTPException(status_code=400, detail="无效或损坏的 ZIP 文件")
            
    elif lower_filename.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz")):
        try:
            with tarfile.open(fileobj=file_like, mode="r:*") as tf:
                written_bytes = 0
                written_files = 0
                for member in tf.getmembers():
                    parts = [
                        p
                        for p in member.name.replace("\\", "/").split("/")
                        if p and p != "."
                    ]
                    if not parts:
                        continue
                    if any(part == ".." for part in parts):
                        raise HTTPException(status_code=400, detail="压缩包内包含非法越权路径")
                    if any(part.startswith(".") for part in parts):
                        continue
                    if "__MACOSX" in parts:
                        continue

                    target_path = _assert_safe_extract_target(target_dir_abs, parts)
                    
                    if member.isdir():
                        os.makedirs(target_path, exist_ok=True)
                    elif member.isreg():  # 仅解压普通文件（symlink/hardlink 一律不落盘）
                        written_files += 1
                        written_bytes += max(0, int(member.size or 0))
                        _guard_extract_budget(written_bytes, written_files, existing_files)
                        os.makedirs(os.path.dirname(target_path), exist_ok=True)
                        fileobj = tf.extractfile(member)
                        if fileobj:
                            actual = 0
                            with open(target_path, "wb") as target:
                                while True:
                                    chunk = fileobj.read(1024 * 1024)
                                    if not chunk:
                                        break
                                    actual += len(chunk)
                                    if (
                                        written_bytes - max(0, int(member.size or 0)) + actual
                                        > MAX_EXTRACTED_BYTES
                                    ):
                                        raise HTTPException(
                                            status_code=400,
                                            detail=(
                                                "压缩包解压后体积超过上限"
                                                f"（{MAX_EXTRACTED_BYTES // (1024 * 1024)}MB），请拆分后上传"
                                            ),
                                        )
                                    target.write(chunk)
                            written_bytes += actual - max(0, int(member.size or 0))
        except tarfile.TarError:
            raise HTTPException(status_code=400, detail="无效或损坏的 TAR 归档文件")
    else:
        raise HTTPException(status_code=400, detail="不支持的压缩格式。仅支持 .zip, .tar, .tar.gz, .tgz, .tar.bz2")


#: 导出/打包时一律跳过的目录与文件：隐藏项（含 .seed 快照）、Python 缓存
_EXPORT_SKIP_DIRS = frozenset({"__pycache__", "node_modules", ".git"})
_EXPORT_SKIP_SUFFIXES = (".pyc", ".pyo", ".pyd")


def _export_should_skip(name: str) -> bool:
    return name.startswith(".") or name in _EXPORT_SKIP_DIRS or name.endswith(_EXPORT_SKIP_SUFFIXES)


def build_skill_archive(skill_dir: str, *, arc_prefix: str = "") -> bytes:
    """把技能目录打包为 zip 字节流，路径为包内相对路径（拒绝打包符号链接）。

    导出是「技能可以搬走、可以备份」的基本能力：此前平台只进不出，用户想复用只能
    手动去磁盘上找目录。隐藏项与 Python 缓存不打包（``.seed`` 是运行时快照，
    ``__pycache__``/``*.pyc`` 是编译产物，都属于「本来就不该跟着走」的东西）。
    """
    skill_dir_real = os.path.realpath(skill_dir)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for current, dirnames, filenames in os.walk(skill_dir_real, followlinks=False):
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not _export_should_skip(d)
                and not os.path.islink(os.path.join(current, d))
            )
            for filename in sorted(filenames):
                if _export_should_skip(filename):
                    continue
                full_path = os.path.join(current, filename)
                if os.path.islink(full_path) or not os.path.isfile(full_path):
                    continue
                full_real = os.path.realpath(full_path)
                try:
                    if os.path.commonpath([skill_dir_real, full_real]) != skill_dir_real:
                        continue
                except ValueError:
                    continue
                relative = os.path.relpath(full_real, skill_dir_real).replace(os.sep, "/")
                archive.write(full_real, arcname=f"{arc_prefix}{relative}")
    return buffer.getvalue()


def atomic_import_skill_package(
    content: bytes,
    filename: str,
    skill_dir: str,
    *,
    overwrite: bool = True,
) -> None:
    """把压缩包原子地导入为技能目录（解压 → 校验 → ``os.replace`` 替换）。

    此前两侧 import 端点都是「先 ``rmtree`` 旧技能、再解包、失败再 ``rmtree``」：一个损坏
    的包、或缺 ``SKILL.md`` 的包，会让**新旧两份同时消失**，且没有任何备份。这里改成与
    :func:`app.services.skill_publication_service.materialize_snapshot` 同样的 staged +
    backup 模式：校验全部通过后才替换，任何一步失败都保留原技能。

    ``SKILL.md`` 一律按**精确大小写**校验：消费方（resolver / 注入 / 沙箱）都只认
    ``SKILL.md``，放行 ``skill.md`` 会造出「列表里有、处处读不到」的幽灵技能。
    """
    skill_dir = os.path.abspath(skill_dir)
    parent = os.path.dirname(skill_dir)
    os.makedirs(parent, exist_ok=True)
    staged = tempfile.mkdtemp(prefix=f".{os.path.basename(skill_dir)}-import-", dir=parent)
    backup: str | None = None
    try:
        safe_extract_archive(content, filename, staged)

        # 平铺外层文件夹：解包后只有一个子目录且其内含精确大小写的 SKILL.md 时，把内容提上来；
        # 先将外层单目录改名为临时目录名，避免 foo/foo 同名子目录移入自身报 shutil.Error。
        visible_items = [i for i in os.listdir(staged) if not i.startswith(".")]
        if len(visible_items) == 1:
            single_sub = os.path.join(staged, visible_items[0])
            if os.path.isdir(single_sub) and "SKILL.md" in os.listdir(single_sub):
                temp_sub = os.path.join(staged, f".flatten-{uuid.uuid4().hex}")
                os.rename(single_sub, temp_sub)
                for item in os.listdir(temp_sub):
                    shutil.move(os.path.join(temp_sub, item), os.path.join(staged, item))
                os.rmdir(temp_sub)

        if "SKILL.md" not in os.listdir(staged) or not os.path.isfile(
            os.path.join(staged, "SKILL.md")
        ):
            raise HTTPException(
                status_code=400,
                detail="导入失败：压缩包根目录下必须包含核心规范文件 SKILL.md",
            )

        if os.path.exists(skill_dir):
            if not overwrite:
                raise HTTPException(
                    status_code=400,
                    detail=f"技能 {os.path.basename(skill_dir)} 已存在，请开启 overwrite 以覆盖导入",
                )
            backup = os.path.join(
                parent, f".{os.path.basename(skill_dir)}.backup-{uuid.uuid4().hex}"
            )
            os.replace(skill_dir, backup)
        os.replace(staged, skill_dir)
        staged = ""
        if backup:
            shutil.rmtree(backup, ignore_errors=True)
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache,
            )

            invalidate_skill_discovery_cache(reason="import_skill_package")
        except Exception:
            pass
    except Exception:
        if staged and os.path.exists(staged):
            shutil.rmtree(staged, ignore_errors=True)
        if backup and os.path.exists(backup):
            # 回滚：把原技能放回去，宁可留下备份也不丢用户数据
            if os.path.exists(skill_dir):
                shutil.rmtree(skill_dir, ignore_errors=True)
            os.replace(backup, skill_dir)
        raise


@router.post("/{skill_id}/upload-archive", response_model=Dict[str, Any])
async def upload_skill_archive(
    skill_id: str,
    folder: Optional[str] = Form(None),
    file: UploadFile = File(...),
    user: Dict = Depends(skill_platform_admin)
):
    """
    上传 zip/tar 压缩包并解压到指定技能的子目录下，单个压缩包上限 100MB
    """
    try:
        sub_dir = _validate_visible_relative_path(folder or "", allow_empty=True)
        skill_root = validate_secure_skill_path(skill_id)
        if not os.path.isdir(skill_root):
            raise HTTPException(status_code=404, detail="目标技能不存在")
        target_dir = validate_secure_skill_path(skill_id, sub_dir)

        content = await _read_upload_limited(
            file,
            SKILL_PACKAGE_MAX_BYTES,
            too_large_detail=f"上传的压缩文件大小不能超出 {SKILL_PACKAGE_MAX_MB}MB 限制",
        )

        file_name = file.filename if file.filename else "archive.zip"
        # 先在临时目录完整解压并校验预算，再合并进目标目录，失败不残留半截文件。
        await run_in_threadpool(
            extract_archive_atomically_into,
            content,
            file_name,
            target_dir,
            skill_root=skill_root,
        )
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="upload_skill_archive")
        except Exception:  # noqa: BLE001
            pass

        return {"status": "success", "message": f"技能压缩包 {file_name} 上传解压成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to upload and extract archive for skill {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/import", response_model=Dict[str, Any])
async def import_skill_package(
    file: UploadFile = File(...),
    overwrite: bool = Form(False),
    user: Dict = Depends(skill_platform_admin)
):
    """
    上传压缩包导入为新技能，解压至技能目录。解包后必须包含 SKILL.md。
    """
    try:
        filename = file.filename if file.filename else "imported_skill.zip"
        base_name, _ = os.path.splitext(filename)
        if base_name.lower().endswith(".tar"):
            base_name, _ = os.path.splitext(base_name)
            
        skill_id = re.sub(r"[^a-zA-Z0-9_\-]", "", base_name).strip()
        if not skill_id:
            raise HTTPException(status_code=400, detail="无法从文件名中提取合法的技能ID")
            
        skill_dir = validate_secure_skill_path(skill_id)
        
        if os.path.exists(skill_dir) and not overwrite:
            raise HTTPException(status_code=400, detail=f"技能 {skill_id} 已存在，请开启 overwrite 以覆盖导入")
            
        content = await _read_upload_limited(
            file,
            SKILL_PACKAGE_MAX_BYTES,
            too_large_detail=f"导入文件大小超出 {SKILL_PACKAGE_MAX_MB}MB 限制",
        )
            
        # 解压 + 校验 + 目录替换整段都是同步文件操作，同样交给线程池执行。
        await run_in_threadpool(
            atomic_import_skill_package,
            content,
            filename,
            skill_dir,
            overwrite=overwrite,
        )
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="import_skill_package")
        except Exception:  # noqa: BLE001
            pass
            
        return {"status": "success", "message": f"技能 {skill_id} 导入成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to import skill package: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{skill_id}/rename", summary="重命名平台技能并同步引用")
async def rename_platform_skill(
    skill_id: str,
    req: SkillRenameRequest,
    user: Dict = Depends(skill_platform_admin),
    session: AsyncSession = Depends(get_db_session),
):
    """重命名平台技能。

    技能 ID 就是目录名，同时被智能体的自定义技能白名单、以及会话里已挂载的技能
    chip（Redis）引用。这里一次性同步这三处，并把同步结果如实返回；重命名是低频
    管理操作，静默断链（技能还在但哪都挂不上）比不支持重命名更糟。
    """
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.isdir(skill_dir):
            raise HTTPException(status_code=404, detail="技能不存在")
        report = await rename_skill(
            session,
            current_dir=skill_dir,
            old_skill_id=skill_id,
            new_skill_id=req.new_skill_id,
            scope="global",
        )
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(reason="rename_platform_skill")
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": "success",
            "data": report,
            "message": f"技能已重命名为 {report['skill_id']}",
        }
    except SkillRenameError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("[Skills] Failed to rename skill %s: %s", skill_id, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@router.put("/{skill_id}/toggle", summary="启用或禁用平台技能")
async def toggle_skill(
    skill_id: str,
    enabled: bool,
    user: dict = Depends(skill_platform_admin),
):
    try:
        skill_dir = validate_secure_skill_path(skill_id)
        if not os.path.exists(skill_dir):
            raise HTTPException(status_code=404, detail="技能不存在")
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
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache_globally,
            )

            await invalidate_skill_discovery_cache_globally(
                reason="toggle_skill_enabled" if enabled else "toggle_skill_disabled"
            )
        except Exception:  # noqa: BLE001
            pass
        return {"status": "success", "message": f"技能已{'启用' if enabled else '禁用'}"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Skills] Failed to toggle skill {skill_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))
