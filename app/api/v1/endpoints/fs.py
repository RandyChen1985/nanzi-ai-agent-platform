import asyncio
import errno
import fnmatch
import json
import logging
import base64
import os
import re
import shutil
import stat as stat_module
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import asynccontextmanager, contextmanager, nullcontext
from urllib.parse import quote
from typing import Annotated, List, Optional, Dict, Any, Literal
from fastapi import APIRouter, HTTPException, Depends, Query, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from app.schemas.response import StandardResponse
from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.core.redis import get_redis
from app.core.upload_limits import (
    DEFAULT_UPLOAD_MAX_BYTES,
    MAX_FILES_PER_DIRECTORY,
    count_files_for_limit as _count_files_for_limit,
    format_size_limit as _format_size_limit,
    workspace_upload_max_bytes as _workspace_upload_max_bytes,
)
from app.services.fs_team_copy_service import copy_entry_to_team_space
from app.utils.safe_file_response import fd_stream_response, open_verified_file
from app.utils.static_asset_mime import BLOCKED_ASSET_SEGMENTS, SANDBOXED_DOCUMENT_TYPES
from app.utils.static_asset_mime import with_charset_fd
from app.services.fs_serve_ticket import (
    SERVE_TICKET_TTL_SECONDS,
    build_serve_ticket,
    is_blocked_serve_path,
    serve_mime_type,
    verify_serve_ticket,
)
from app.utils.fs_trash import (
    TRASH_DIR_NAME,
    is_any_trash_path as _is_any_trash_path,
    is_logical_team_entry as _is_logical_team_entry,
    is_private_trash_path as _is_trash_path,
    logical_entry_target as _logical_entry_target,
    resolve_owner_workspace_root as _resolve_owner_workspace_root,
    workspaces_root_realpath as _workspaces_root_realpath,
)
from app.models.fs_share import SPACE_STATUS_ENABLED, TARGET_USER, FsShareGrant, FsShareSpace
from app.services.fs_share_access import (
    hydrate_acl_snapshot,
    invalidate_acl_snapshot,
    invalidate_user_acl_snapshots,
)
from app.services.fs_share_policy import MAX_REL_PATH_LENGTH, max_permission
from app.utils.fs_paths import get_data_base_dir, normalize_under_base
from app.utils.fs_ref import (
    REF_PUBLIC,
    REF_TEAM,
    FsRefError,
    _is_ref_safe_segments,
    build_ref,
    resolve_ref,
)
from app.utils.fs_access import (
    TEAM_TRASH_DIR_NAME,
    assert_not_reserved_team_entry_name as _assert_not_reserved_team_entry_name,
    USER_WORKSPACE_RESERVED_DIR_NAMES,
    assert_path_allowed,
    assert_path_writable,
    canonical_fs_path,
    get_allowed_fs_roots,
    get_platform_skills_root,
    get_public_fs_roots,
    get_public_path_prefixes,
    get_team_root,
    get_user_docs_dir,
    get_user_projects_dir,
    get_user_private_workspace_root,
    get_user_sessions_dir,
    get_user_uploads_dir,
    open_upload_storage_file,
    sanitize_upload_storage_name,
    truncate_filename_utf8,
    is_forbidden_platform_skill_path,
    is_session_workdir_path,
    is_team_fs_path,
    is_team_path_allowed,
    is_team_path_writable,
    team_path_permission,
    is_runtime_path_allowed,
    is_fs_admin,
    is_fs_virtual_root,
    is_path_allowed,
    is_path_writable,
    is_public_fs_path,
    is_public_runtime_help_path,
    normalize_fs_path,
    resolve_parent_path,
    resolve_team_shorthand,
    split_team_path,
)
from app.utils.text_encoding import (
    REPLACEMENT_CHAR,
    UTF8,
    TextEncodeError,
    TextEncoding,
    decode_text_bytes,
    detect_text_encoding,
    encode_text_with_encoding,
    find_supported_encoding,
)

logger = logging.getLogger(__name__)


async def _prime_forbidden_skill_cache(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> None:
    """文件系统接口的前置预热：被禁技能 / 平台技能管理员判定都是同步函数，只能读进程内缓存。

    不带这层预热时，用户直接调 /api/v1/chat/fs/* 会落在"缓存未命中即放行"的窗口里，
    被禁技能的 SKILL.md 仍然读得到；非系统 admin 的 `element:skills:admin` 管理员也会
    被 disabled 读闸误锁。依赖对象与各端点自身的 require_api_key 相同，FastAPI 复用同一份
    认证结果（不会重复认证）；查询失败只降级，不阻断接口。
    """
    try:
        from app.services.ai.skills.policy import prime_forbidden_skill_cache

        await prime_forbidden_skill_cache(user_info=user_info)
    except Exception:
        logger.debug("[fs] priming forbidden skill cache failed", exc_info=True)
    try:
        from app.services.ai.skills.platform_admin import (
            ensure_platform_skill_admin_primed,
        )

        await ensure_platform_skill_admin_primed(user_info, db)
    except Exception:
        logger.debug("[fs] priming platform skill admin permission failed", exc_info=True)


async def hydrate_fs_acl(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> None:
    """把团队授权快照灌进 user_info。

    做成**路由级依赖**而不是每个端点各调一次：FastAPI 对同一 (callable, scope) 的依赖
    有缓存，路由级和端点级拿到的是**同一个 dict 对象**——原地写回就够了，端点里
    `is_path_allowed()` / `is_path_writable()` 这些同步判定读的就是这份 `fs_acl`。
    """
    # 身份字典的键是 `user_id`（认证层口径），`fs_share_access._user_id_of()` 两种键都认，
    # 这里不再往 dict 里塞别名——多一个同值键只会让下游「到底该读哪个」继续分裂。
    try:
        await hydrate_acl_snapshot(db, user_info)
    except Exception:
        # 迁移（V226/V126）还没执行时，`ai_fs_share_*` 不存在，这条依赖挂在整个 fs 路由上。
        # 不兜住的话「我的目录 / 公共资源」这些跟团队空间无关的功能会一起 500——
        # 一个可选功能的新表没建，不该让整个工作空间页打不开。
        logger.warning("[fs] 团队空间授权快照加载失败，按“无团队空间”降级", exc_info=True)
        user_info["fs_acl"] = {"spaces": {}}


router = APIRouter(
    dependencies=[Depends(_prime_forbidden_skill_cache), Depends(hydrate_fs_acl)]
)

@router.get("/path-permission", summary="按路径查询当前用户的团队内容权限")
async def get_path_permission(
    path: str,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """按路径返回当前用户对团队空间的**内容级**权限（read / write / null）。

    给「按绝对路径打开的入口」（如画布的 sourcePath）补权限字段用：那里只有路径，
    没有条目列表的 my_permission。只读查询，不做任何写操作；非团队路径 is_team=false。
    """
    normalized = normalize_fs_path(path)
    if not normalized:
        return StandardResponse(
            data={"path": path, "is_team": False, "my_permission": None, "team_space_id": None, "team_rel_path": None}
        )
    is_team = is_team_fs_path(normalized)
    permission = team_path_permission(normalized, user_info) if is_team else None
    hit = None
    if is_team:
        from app.utils.fs_access import split_team_path

        hit = split_team_path(normalized, user_info)
        if hit is None and is_fs_admin(user_info):
            # 管理员可看任意空间，不必在 ACL 快照里被授权；但 split_team_path 只认快照，
            # 所以空 id / rel_path 会让前端把团队路径误当个人路径（分享弹窗退化成文件名匹配）。
            relative = os.path.relpath(
                canonical_fs_path(normalized), canonical_fs_path(get_team_root())
            )
            parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
            if parts and parts[0] != "..":
                slug, rel = parts[0], "/".join(parts[1:])
                if "~d" not in slug:
                    space_id = (
                        await db.execute(
                            select(FsShareSpace.id).where(
                                FsShareSpace.slug == slug,
                                FsShareSpace.status == SPACE_STATUS_ENABLED,
                            )
                        )
                    ).scalar_one_or_none()
                    if space_id:
                        hit = (str(space_id), rel)
        if hit is None:
            # 解析不到启用空间（停用 / 墓碑 / 不存在）：admin 的 team_path_permission 短路
            # 仍会返回 write，但这不是可分享权限——否则会打开一个必失败的分享入口。
            permission = None
    return StandardResponse(
        data={
            "path": normalized,
            "is_team": is_team,
            "my_permission": permission,
            "team_space_id": str(hit[0]) if hit else None,
            "team_rel_path": hit[1] if hit else None,
        }
    )


#: 目录预览的静态资源端点：**故意不挂鉴权依赖**。
#:
#: 画布把 HTML 放进 iframe 时，页面处于 opaque origin（sandbox 不含 allow-same-origin），
#: 既没有 Cookie 也发不出自定义头；能力只能由签名 URL 承载。签发点在 `router` 上，
#: 走的是与 `/preview` 完全一致的 ACL，这里只校验签名与路径归属。
serve_router = APIRouter()

#: serve 侧路径闸门：签发时只保证入口（前缀 + 文件名）≤ `MAX_REL_PATH_LENGTH`，深层子资源的
#: 完整 rel_path 会更长，所以这里用独立的、更宽的阈值；段数上限用来兜住「上千段路径触发
#: 上千次 HMAC」这一放大面。
MAX_SERVE_PATH_LENGTH = 2048
MAX_SERVE_PATH_SEGMENTS = 16

TRASH_META_FILENAME = ".trash_meta.json"
# 平台内部保留点文件/目录：即使开启 show_hidden=true 也永远不对外展示，
# 且禁止通过新建/重命名造出同名项（大小写不敏感，兼容 macOS/Windows）。
#: 与「静态资源服务」共用同一份保留项清单：两处各写一份，迟早会在某一边漏掉新加的保留项。
ALWAYS_HIDDEN_DOT_NAMES = frozenset(name.casefold() for name in BLOCKED_ASSET_SEGMENTS)


def _is_always_hidden_dot_name(name: str) -> bool:
    return str(name or "").casefold() in ALWAYS_HIDDEN_DOT_NAMES


WORKSPACE_RECENT_FILES_MAX = 20
WORKSPACE_RECENT_REDIS_PREFIX = "agent:workspace_recent_files:"
WORKSPACE_BROWSER_PREFS_REDIS_PREFIX = "agent:workspace_browser_prefs:"
SEARCH_SKIP_DIR_NAMES = frozenset({
    "node_modules",
    "__pycache__",
    ".git",
    ".venv",
    "venv",
})
SEARCH_MAX_SCANNED_NODES = 50_000
BATCH_DOWNLOAD_MAX_FILES = 2000
BATCH_DOWNLOAD_MAX_BYTES = 500 * 1024 * 1024
# 私有工作区根下「只在沙箱内部使用」的目录：对用户在「我的目录」里没有可操作价值，列表里隐藏。
# - public/：容器内 /workspace/public/docs 的**只读挂载点**，内容来自 data/docs，
#   宿主侧这个目录永远是空的（二次挂载把内容遮住了）；用户往里放文件既看不到也读不到。
# - personal-skills/：历史布局遗留（新版本的个人技能源是 skills/，见 _personal_skills_dir）。
# 隐藏作用于列表、递归搜索与**文件夹上传**：既然用户看不到，就绝不能让它变成「上传成功了却找不到」。
# 单看某个路径（?path=.../public 直达、删除/移动等操作）仍照旧可用，不拦。
HIDDEN_PRIVATE_ROOT_DIR_NAMES = frozenset({"public", "personal-skills"})

# 单段文件名/目录名上限：Linux 的 NAME_MAX=255 是**字节**语义（EXT4 / XFS / overlayfs 一致），
# 不是字符数。新建条目（create-entry）与文件夹上传必须共用同一个常量与同一条校验，
# 否则会口径分裂成「网页上能建出来的目录名，文件夹上传时反而被 400 拒掉」
# （按字符判 200 时，70 个中文字的目录名 = 210 字节：建得出来，却传不进去）。
MAX_PATH_SEGMENT_BYTES = 255

# 文件夹上传：相对路径的最大层级。深度上限防深层嵌套把目录树撑坏。
MAX_UPLOAD_RELATIVE_DEPTH = 20
# 相对路径总长上限：20 层 × 255 字节也够不到 PATH_MAX(4096)，卡在 1024 是为了
# 在建目录之前就给出 400 而不是让 os.makedirs 抛 ENAMETOOLONG → 500。
MAX_UPLOAD_RELATIVE_PATH_LEN = 1024
USAGE_CACHE_TTL_SECONDS = 30.0
_workspace_usage_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
# 「目录文件数已满」的短缓存随 `count_files_for_limit` 一起下沉到 `app/core/upload_limits.py`
# （HTTP 端点与 AI 工具共用同一份计数口径与同一条 1 秒 TTL）。
_trash_meta_lock = threading.Lock()


def _invalidate_usage_cache(path_or_root: Optional[str] = None) -> None:
    """失效工作区容量统计缓存：传入具体路径时仅失效所属工作区，否则清空全部。"""
    if not path_or_root:
        _workspace_usage_cache.clear()
        return
    owner_root = _resolve_owner_workspace_root(path_or_root)
    if owner_root:
        _workspace_usage_cache.pop(owner_root, None)
    else:
        _workspace_usage_cache.pop(os.path.normpath(path_or_root), None)


def _can_show_trash_in_dir(directory: str, user_info: Optional[Dict[str, Any]]) -> bool:
    """判断 `.trash` 入口在该目录下对当前用户是否属于可见列表项。"""
    if user_info is None:
        return True
    private_root = get_user_private_workspace_root(user_info)
    if private_root and _same_path(directory, private_root):
        return True
    if is_fs_admin(user_info) and _is_user_workspace_root_dir(directory):
        return True
    if (
        is_team_fs_path(directory)
        and _same_path(os.path.dirname(canonical_fs_path(directory)), get_team_root())
        and not os.path.basename(canonical_fs_path(directory)).startswith(".")
    ):
        team_ctx = _team_trash_context(directory, user_info)
        if team_ctx:
            _, entry_acl = team_ctx
            return bool(entry_acl.get("owner") or is_fs_admin(user_info))
    return False


def _dir_is_empty(
    directory: str,
    user_info: Optional[Dict[str, Any]] = None,
    *,
    show_hidden: bool = False,
) -> Optional[bool]:
    """目录里有没有用户可见条目。返回 `None` 表示读不到，调用方**不要**据此标「空」。

    口径与 `_list_directory_entries` 严格对齐：默认跳过隐藏点条目（仅在允许看到 `.trash`
    的根目录下计入 `.trash`）；开启 `show_hidden` 时计入普通点条目但仍排除平台内部保留项、
    私有根隐藏目录、被禁公共技能、未授权团队条目及越界软链。
    """
    try:
        hide_internal = _is_user_workspace_root_dir(directory)
        allow_trash_entry = _can_show_trash_in_dir(directory, user_info)
        # 回收站内的正常删除项均带 `<ts>_<hex>_` 前缀（不以 `.` 开头）；
        # 进入回收站目录时强制关闭 show_hidden，避免 .DS_Store 等杂项点文件污染回收站。
        effective_show_hidden = show_hidden and not (
            user_info is not None and _is_any_trash_path(directory, user_info)
        )
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.startswith("."):
                    if entry.name == TRASH_DIR_NAME and allow_trash_entry:
                        return False
                    if not effective_show_hidden or _is_always_hidden_dot_name(entry.name):
                        continue
                if hide_internal and entry.name in HIDDEN_PRIVATE_ROOT_DIR_NAMES:
                    try:
                        if entry.is_dir():
                            continue
                    except OSError:
                        continue
                if user_info is not None:
                    if entry.is_symlink() and not is_path_allowed(entry.path, user_info):
                        continue
                    if entry.name.startswith(".") and not is_path_allowed(entry.path, user_info):
                        continue
                    if is_forbidden_platform_skill_path(entry.path, user_info):
                        continue
                    if is_team_fs_path(entry.path) and not is_team_path_allowed(
                        entry.path, user_info
                    ):
                        continue
                return False
    except Exception:
        # 任何读取异常（权限、不存在、名字编码异常…）都只降级成「未知」。
        # 绝不能抛出：调用点外层是 `except Exception: continue`，一抛这条目录就从列表里消失了。
        return None
    return True


WORKSPACE_BROWSER_TYPE_FILTERS = frozenset({
    "all",
    "folder",
    "image",
    "markdown",
    "document",
    "html",
    "code",
    "spreadsheet",
    "presentation",
    "archive",
    "video",
    "audio",
    "data",
})

IMAGE_PREVIEW_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
IMAGE_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

class FileItem(BaseModel):
    name: str = Field(..., description="文件名或目录名")
    path: str = Field(..., description="绝对路径")
    ref: Optional[str] = Field(
        None,
        description=(
            "资源标识（mine/... | pub/... | team/<space_id>/... | user/<user_key>/...）；"
            "无法表达时为 null，前端回退 path"
        ),
    )
    is_dir: bool = Field(..., description="是否是目录")
    size: int = Field(..., description="文件大小（字节），目录为0")
    mtime: float = Field(..., description="修改时间戳")
    is_user_workspace: bool = Field(False, description="是否为当前用户的 AI 工作目录根")
    is_public: bool = Field(False, description="是否为公共只读目录或文件")
    readonly: bool = Field(False, description="是否为只读项")
    my_permission: Optional[str] = Field(
        None, description="团队空间内的我的权限：read / write；非团队路径为 null"
    )
    team_space_id: Optional[str] = Field(
        None, description="该条目所属团队空间 id；非团队路径为 null（前端据此渲染空间徽标，不再靠路径反推）"
    )
    is_empty: Optional[bool] = Field(
        None,
        description=(
            "目录是否为空；文件恒为 null；读不到/无权限也返回 null。"
            "前端只在 true 时显示「空」——绝不把「没读到」说成「空的」"
        ),
    )

class FileListResponse(BaseModel):
    current_path: str = Field(..., description="当前浏览的绝对路径")
    current_ref: Optional[str] = Field(
        None, description="当前目录的资源标识；无法表达时为 null（前端回退 current_path）"
    )
    parent_path: Optional[str] = Field(None, description="上级目录绝对路径，若在根目录则为 None")
    parent_ref: Optional[str] = Field(
        None, description="上级目录的资源标识，若在根目录或无法表达则为 None"
    )
    is_root: bool = Field(..., description="是否已在安全根目录")
    items: List[FileItem] = Field(..., description="子文件和子目录列表")
    scope: str = Field(..., description="当前可见范围：admin_all / user_scoped")
    writable: bool = Field(False, description="当前目录是否允许新建文件/文件夹")
    user_workspace_root: Optional[str] = Field(None, description="当前用户私有工作区根路径")
    is_virtual_root: bool = Field(False, description="是否为授权根目录汇总视图（非真实单一路径目录）")
    is_public_dir: bool = Field(
        False,
        description="当前是否处于公共资源（平台只读目录）视图，前端据此展示只读标识",
    )
    team_space_id: Optional[str] = Field(
        None, description="当前目录所属团队空间 id；非团队路径为 null"
    )
    hidden_count: int = Field(
        0,
        description="当前目录下可随 show_hidden 开关展示的点开头隐藏条目总数（不含平台内部保留项）",
    )


class FileSearchResponse(BaseModel):
    items: List[FileItem] = Field(..., description="匹配的文件/目录")
    query: str = Field(..., description="搜索关键词")
    search_root: str = Field(..., description="搜索起始目录")
    truncated: bool = Field(False, description="结果是否因上限被截断")


def _is_user_workspace_path(path: str, user_info: Dict[str, Any] | None) -> bool:
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return False
    return os.path.normpath(path) == os.path.normpath(private_root)


def _team_space_id_for(path: str, user_info: Dict[str, Any] | None) -> Optional[str]:
    """路径所属的团队空间 id（非团队路径返回 None）。

    与 `build_ref()` 共用 `split_team_path()`：只认快照里已授权的空间。管理员浏览
    未授权空间时拿不到 id（与 ref 同口径），前端回退到「无空间徽标」。
    """
    if not path or user_info is None:
        return None
    hit = split_team_path(path, user_info)
    return hit[0] if hit else None


async def _team_space_ref_for_path(
    db: AsyncSession, path: str | None
) -> Optional[str]:
    """管理员浏览「快照里没有」的团队空间时，按磁盘 slug 反查 space_id 生成 ref。

    `build_ref()` 是同步的、只读快照（列表每个条目都要调，不能查库）。管理员进别人的
    空间时快照里没有该空间，地址栏就会退回绝对路径。这里只在**当前目录 / 父目录**这一层
    补一次查库：子项仍由前端按 path 请求，响应里的 `current_ref` 再把地址栏改写回 ref。
    """
    if not path or not is_team_fs_path(path):
        return None
    relative = os.path.relpath(
        canonical_fs_path(path), canonical_fs_path(get_team_root())
    )
    parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
    if not parts or parts[0] == "..":
        return None
    slug, rest = parts[0], parts[1:]
    space_id = (
        await db.execute(
            select(FsShareSpace.id).where(
                FsShareSpace.slug == slug,
                FsShareSpace.status == SPACE_STATUS_ENABLED,
            )
        )
    ).scalar_one_or_none()
    if not space_id:
        return None
    if rest and not _is_ref_safe_segments(rest):
        return None
    return "/".join([REF_TEAM, str(space_id), *rest]) if rest else f"{REF_TEAM}/{space_id}"


def _append_fs_entry(
    results: List[FileItem],
    entry_path: str,
    is_dir: bool,
    *,
    user_info: Dict[str, Any] | None = None,
) -> None:
    # 兜底：结果项必须单独过一遍授权判定。调用方（递归搜索）里任何一处漏过滤都会把
    # 未授权路径的**名字与 mtime** 直接下发，而「名字 + 修改时间」本身就泄露了
    # 别人的目录结构（团队空间里等于泄露未授权空间名）。
    if user_info is not None and not is_path_allowed(entry_path, user_info):
        return
    try:
        stat = os.stat(entry_path)
        is_user_ws = _is_user_workspace_path(entry_path, user_info)
        is_pub = is_public_fs_path(entry_path)
        is_writable = is_path_writable(entry_path, user_info)
        in_team = is_team_fs_path(entry_path)
        results.append(
            FileItem(
                name=os.path.basename(entry_path),
                path=entry_path,
                ref=build_ref(entry_path, user_info),
                team_space_id=_team_space_id_for(entry_path, user_info),
                is_dir=is_dir,
                size=0 if is_dir else stat.st_size,
                mtime=stat.st_mtime,
                is_user_workspace=is_user_ws,
                is_public=is_pub,
                readonly=not is_writable,
                # 搜索结果项与列表项必须同口径：前端靠 my_permission 渲染徽标与操作菜单，
                # 少了它，搜索视图里团队文件会既没有徽标、又按"非团队"走完整菜单。
                # 只给「内容权限」：祖先目录（可进入但不可读）保持 null，
                # 否则只授权 /docs 的成员会在父目录上看到「只读」徽标却读不到文件。
                my_permission=(
                    team_path_permission(entry_path, user_info) if in_team else None
                ) if user_info is not None else None,
            )
        )
    except OSError:
        pass


def _team_space_acl_entry(user_info: Dict[str, Any], space_id: str) -> Dict[str, Any]:
    """取授权快照里某个空间的条目（缺失或结构异常时给空字典）。"""
    spaces = (user_info.get("fs_acl") or {}).get("spaces")
    if not isinstance(spaces, dict):
        return {}
    entry = spaces.get(space_id)
    return entry if isinstance(entry, dict) else {}


def _team_trash_context(path: str, user_info: Dict[str, Any]) -> Optional[tuple[str, Dict[str, Any]]]:
    """解析团队路径所属空间的 `(slug, 快照条目)`；定位不到已授权空间时返回 None。

    普通用户只能看到授权快照里有的空间（`split_team_path` 只认同快照里的 slug）。
    平台管理员要能管理整片 `data/team`，即使没有该空间的授权快照（未授权、也非所有者），
    这条管理路径也必须成立——否则「管理员可见团队回收站」是空话。此时按磁盘目录名兜底：
    `data/team/<slug>` 的目录名就是 slug。
    """
    hit = split_team_path(path, user_info)
    if hit:
        entry = _team_space_acl_entry(user_info, hit[0])
        if entry.get("slug"):
            return str(entry["slug"]), entry
    if not is_fs_admin(user_info):
        return None
    relative = os.path.relpath(canonical_fs_path(path), canonical_fs_path(get_team_root()))
    parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
    if not parts or parts[0] == "..":
        return None
    return parts[0], {"slug": parts[0], "owner": False}


def _list_directory_entries(
    target_path: str,
    user_info: Dict[str, Any],
    *,
    show_hidden: bool = False,
) -> tuple[List[FileItem], int]:
    items: List[FileItem] = []
    hidden_count = 0
    # 回收站内的已删除项均带 `<ts>_<hex>_` 前缀；在回收站内强制不展开点文件也不统计 hidden_count
    in_trash_dir = _is_any_trash_path(target_path, user_info)
    effective_show_hidden = show_hidden and not in_trash_dir
    # 私有根（本人或他人的）下的沙箱内部目录一律不展示，见 _is_user_workspace_root_dir
    hide_internal_dirs = _is_user_workspace_root_dir(target_path)
    try:
        with os.scandir(target_path) as entries:
            for entry in entries:
                is_dot_entry = entry.name.startswith(".")
                if is_dot_entry and (in_trash_dir or _is_always_hidden_dot_name(entry.name)):
                    # 平台内部保留项（.trash / .trash_meta.json / .versions / .versions_archive / .deleted）
                    # 及回收站内任何点文件绝不随 show_hidden 外露；.trash 仅走下方授权根目录的专用回收站白名单。
                    continue
                # 私有根下的沙箱内部目录（public 空挂载点 / personal-skills 历史布局）不对用户展示
                if hide_internal_dirs and entry.name in HIDDEN_PRIVATE_ROOT_DIR_NAMES:
                    if entry.is_dir():
                        continue
                # 越界软链不得暴露目标元数据（存在性、大小、mtime、目录是否为空）
                if entry.is_symlink() and not is_path_allowed(entry.path, user_info):
                    continue
                if is_dot_entry and not is_path_allowed(entry.path, user_info):
                    continue
                if is_forbidden_platform_skill_path(entry.path, user_info):
                    continue
                # 团队空间：没授权给当前用户的空间目录整片不出现（空间根下按 slug 逐条判）
                in_team = is_team_fs_path(entry.path)
                if in_team and not is_team_path_allowed(entry.path, user_info):
                    continue
                try:
                    stat = entry.stat()
                    is_dir = entry.is_dir()
                    if is_dot_entry:
                        # 仅在 stat 可读后再计入 hidden_count，避免悬空软链等不可展示项虚增计数
                        hidden_count += 1
                        if not effective_show_hidden:
                            continue
                    is_user_ws = _is_user_workspace_path(entry.path, user_info)
                    is_pub = is_public_fs_path(entry.path)
                    is_writable = is_path_writable(entry.path, user_info)
                    # 团队空间内的条目按快照给出「我的权限」（最深前缀说了算），
                    # 前端据此显示读/写徽标；非团队路径保持 null。
                    my_permission: Optional[str] = None
                    if in_team:
                        my_permission = team_path_permission(entry.path, user_info)
                    items.append(
                        FileItem(
                            name=entry.name,
                            path=entry.path,
                            ref=build_ref(entry.path, user_info),
                            team_space_id=_team_space_id_for(entry.path, user_info),
                            is_dir=is_dir,
                            size=0 if is_dir else stat.st_size,
                            mtime=stat.st_mtime,
                            is_user_workspace=is_user_ws,
                            is_public=is_pub,
                            readonly=not is_writable,
                            my_permission=my_permission,
                            is_empty=(
                                _dir_is_empty(entry.path, user_info, show_hidden=effective_show_hidden)
                                if is_dir
                                else None
                            ),
                        )
                    )
                except Exception:
                    continue
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取目录失败: {str(exc)}") from exc

    private_root = get_user_private_workspace_root(user_info)
    if private_root and _same_path(target_path, private_root):
        trash_path = os.path.join(private_root, TRASH_DIR_NAME)
        if not any(i.path == trash_path for i in items):
            try:
                os.makedirs(trash_path, exist_ok=True)
                stat = os.stat(trash_path)
                items.append(
                    FileItem(
                        name=TRASH_DIR_NAME,
                        path=trash_path,
                        ref=build_ref(trash_path, user_info),
                        team_space_id=_team_space_id_for(trash_path, user_info),
                        is_dir=True,
                        size=0,
                        mtime=stat.st_mtime,
                        is_user_workspace=False,
                        is_public=False,
                        readonly=False,
                        is_empty=_dir_is_empty(trash_path, user_info),
                    )
                )
            except OSError:
                pass

    # 团队空间根：只给所有者 / 管理员露出空间回收站（排除 `.deleted` 等点开头容器目录）。
    # `.trash` 被上面的点号过滤挡掉了，不显式追加的话所有者永远看不到、也还原不了。
    if (
        is_team_fs_path(target_path)
        and _same_path(os.path.dirname(target_path), get_team_root())
        and not os.path.basename(os.path.normpath(target_path)).startswith(".")
    ):
        team_ctx = _team_trash_context(target_path, user_info)
        if team_ctx:
            _, entry_acl = team_ctx
            if entry_acl.get("owner") or is_fs_admin(user_info):
                trash_path = os.path.join(target_path, TRASH_DIR_NAME)
                try:
                    os.makedirs(trash_path, mode=0o770, exist_ok=True)
                    stat = os.stat(trash_path)
                    items.append(
                        FileItem(
                            name=TRASH_DIR_NAME,
                            path=trash_path,
                            ref=build_ref(trash_path, user_info),
                            team_space_id=_team_space_id_for(trash_path, user_info),
                            is_dir=True,
                            size=0,
                            mtime=stat.st_mtime,
                            is_user_workspace=False,
                            is_public=False,
                            readonly=False,
                            my_permission="write" if entry_acl.get("owner") else None,
                            is_empty=_dir_is_empty(trash_path, user_info),
                        )
                    )
                except OSError:
                    pass

    items.sort(key=lambda x: (not x.is_dir, x.name.lower()))
    return items, hidden_count


def _list_virtual_root_entries(user_info: Dict[str, Any]) -> List[FileItem]:
    items: List[FileItem] = []
    for root in get_allowed_fs_roots(user_info):
        if not os.path.isdir(root):
            continue
        try:
            stat = os.stat(root)
            is_user_ws = _is_user_workspace_path(root, user_info)
            is_pub = is_public_fs_path(root)
            is_writable = is_path_writable(root, user_info)
            items.append(
                FileItem(
                    name=os.path.basename(root),
                    path=root,
                    ref=build_ref(root, user_info),
                    team_space_id=_team_space_id_for(root, user_info),
                    is_dir=True,
                    size=0,
                    mtime=stat.st_mtime,
                    is_user_workspace=is_user_ws,
                    is_public=is_pub,
                    readonly=not is_writable,
                    is_empty=_dir_is_empty(root, user_info),
                )
            )
        except OSError:
            continue

    def _sort_key(item: FileItem) -> tuple[int, str]:
        return (0 if item.is_user_workspace else 1, item.name.lower())

    items.sort(key=_sort_key)
    return items


def _same_path(left: str, right: str) -> bool:
    """路径相等判定：两侧统一 realpath 口径后再比。

    `assert_path_allowed()` 返回的路径已解引用软链，而 `agent_workspaces/<user_key>`
    这类路径是直接拼接出来的；data 根是软链时混比会静默失配（回收站入口消失、
    保留目录不再自动创建），所以比较一律走这里。
    """
    return canonical_fs_path(left) == canonical_fs_path(right)


def _is_user_workspace_root_dir(target_path: str) -> bool:
    """是否是**某个**用户的工作区根（`<agent_workspaces>/<user_key>`）。

    判定口径是「父目录就是 agent_workspaces 根」，所以对本人根和他人根同时成立：
    沙箱内部目录（`public` / `personal-skills`）的隐藏与上传拦截必须对两边一致，
    否则普通用户看不到的目录、管理员在「全部用户工作区」里却看得到，排查问题时两边对不上。
    """
    try:
        from app.services.ai.runtime.agentscope.workspace import default_workspace_root

        parent = os.path.dirname(os.path.normpath(canonical_fs_path(target_path)))
        return _same_path(parent, default_workspace_root())
    except Exception:
        # 解析失败时宁可不隐藏：隐藏是展示优化，不该因配置异常把用户的目录藏掉
        return False


def _list_public_root_entries(
    user_info: Dict[str, Any] | None = None,
) -> List[FileItem]:
    """「公共资源」根视图：只含平台公共只读根（branding / docs / skills …）。

    与 `_list_virtual_root_entries()`（文件选择器、聊天抽屉使用的「授权根汇总」）分开：
    汇总视图有意包含本人私有工作区根，直接拿来当公共资源展示，普通用户会在
    「公共资源」里看到自己的 `demo2__8`，管理员则看到整个 data 根，语义与受众都不对。
    """
    items: List[FileItem] = []
    for root in get_public_fs_roots(get_base_dir()):
        if not os.path.isdir(root):
            continue
        try:
            stat = os.stat(root)
            items.append(
                FileItem(
                    name=os.path.basename(root),
                    path=root,
                    ref=build_ref(root, user_info),
                    team_space_id=_team_space_id_for(root, user_info),
                    is_dir=True,
                    size=0,
                    mtime=stat.st_mtime,
                    is_user_workspace=False,
                    is_public=True,
                    # 公共根不提供上传/新建入口；普通用户无写权限，管理员进入子目录后可维护。
                    readonly=True,
                    is_empty=_dir_is_empty(root, user_info),
                )
            )
        except OSError:
            continue
    items.sort(key=lambda item: item.name.lower())
    return items


def _contains_parent_path_segment(path: str | None) -> bool:
    if not path:
        return False
    return ".." in str(path).replace("\\", "/").split("/")


def _name_matches_search_keyword(name: str, keyword: str) -> bool:
    """Substring match by default; fnmatch when query contains glob wildcards."""
    lower_name = name.lower()
    lower_keyword = keyword.lower()
    if any(ch in lower_keyword for ch in "*?"):
        return fnmatch.fnmatch(lower_name, lower_keyword)
    return lower_keyword in lower_name


def get_base_dir() -> str:
    return get_data_base_dir()


def _user_workspace_root_for_response(user_info: Dict[str, Any]) -> Optional[str]:
    return get_user_private_workspace_root(user_info)


def _validate_path_segment_name(segment: str, *, label: str = "名称") -> None:
    """路径单段名校验（新建条目与文件夹上传共用，`MAX_PATH_SEGMENT_BYTES`）。

    - 长度按 UTF-8 **字节**判：Linux 的 NAME_MAX=255 是字节语义，按字符判会让
      「86 个中文字的目录名」在 macOS 上看起来能过、到生产容器里 ENAMETOOLONG → 500；
      更糟的是与另一处口径不同，会出现「建得出来却传不进去」的目录名。
    - 控制字符（含 NUL）会让 os.makedirs / open 抛 ValueError → 500，必须在建目录前挡住。
    """
    try:
        encoded = segment.encode("utf-8")
    except UnicodeEncodeError:
        # 孤立代理项等无法编码的字符：落盘一定会失败，直接 400 而不是 500
        raise HTTPException(status_code=400, detail=f"{label}含非法字符。") from None
    if len(encoded) > MAX_PATH_SEGMENT_BYTES:
        raise HTTPException(status_code=400, detail=f"{label}过长。")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in segment):
        raise HTTPException(status_code=400, detail=f"{label}含非法控制字符。")


def _validate_new_entry_basename(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="名称不能为空。")
    if cleaned in (".", ".."):
        raise HTTPException(status_code=400, detail="非法名称。")
    if _is_always_hidden_dot_name(cleaned):
        raise HTTPException(status_code=400, detail=f"「{cleaned}」为系统保留名称，不能使用。")
    if "/" in cleaned or "\\" in cleaned:
        raise HTTPException(status_code=400, detail="名称不能包含路径分隔符。")
    _validate_path_segment_name(cleaned)
    return cleaned


def _ref_provided(ref: Optional[str]) -> bool:
    """是否传了 ref。空串按"未提供"处理：地址栏被清空后不该 400。

    刻意不 `strip()`：`mine/a ` 里的尾随空格可能是真实文件名的一部分，归一化会让
    ref 指到另一个对象。只有"完全空串"才视为未提供。
    """
    return isinstance(ref, str) and ref != ""


async def _resolve_ref_or_path(
    ref: Optional[str],
    path: Optional[str],
    user_info: Dict[str, Any],
    db: AsyncSession,
) -> Optional[str]:
    """ref 优先于 path；ref 的语法错误统一转成 HTTPException。

    **这里只做寻址，不做授权**：返回值仍要交给 `assert_path_allowed()` /
    `assert_path_writable()`，ref 不是权限凭据（规格 §13.5 不变量 1）。
    """
    if not _ref_provided(ref):
        return path
    try:
        return await resolve_ref(ref, user_info, db)
    except FsRefError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


async def _require_target_path(
    ref: Optional[str],
    path: Optional[str],
    user_info: Dict[str, Any],
    db: AsyncSession,
    *,
    missing_detail: str = "缺少 path 或 ref 参数。",
) -> str:
    """ref/path 二选一的端点用：解析成功但两边都没给时 400，而不是让 None 流进下游。"""
    resolved = await _resolve_ref_or_path(ref, path, user_info, db)
    if not resolved:
        raise HTTPException(status_code=400, detail=missing_detail)
    return resolved


@router.get("/list",
    response_model=StandardResponse[FileListResponse],
    summary="浏览服务器文件系统",
    description="普通用户仅可浏览公共目录与本人 agent_workspaces；管理员可浏览完整 data 沙箱。",
)
async def list_files(
    path: Optional[str] = Query(None, description="要浏览的绝对路径，如果不传默认返回授权根目录"),
    ref: Optional[str] = Query(
        None,
        description=(
            "资源标识（mine | mine/<rel> | pub | pub/<root>/<rel> | team/<space_id>/<rel> | "
            "user/<user_key>/<rel> | root），优先于 path；只是寻址，仍逐请求过 ACL"
        ),
    ),
    prefer: Optional[Literal["user_root", "public_root"]] = Query(
        None,
        description=(
            "path 为空时的落点偏好：user_root=本人私有工作区（工作空间页「我的目录」首屏），"
            "public_root=平台公共根汇总（工作空间页「公共资源」，只含只读公共目录）。"
        ),
    ),
    show_hidden: bool = Query(
        False,
        description="是否显示以 . 开头的隐藏文件与目录（平台内部保留项始终屏蔽）",
    ),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    base_dir = get_base_dir()

    # 只有"用 path 寻址"时才需要这条 legacy 校验：ref 由 resolve_ref 自己做语法收口
    # （`..` 在那里是 400），给了 ref 时 path 应该被彻底忽略。
    if not _ref_provided(ref) and _contains_parent_path_segment(path):
        raise HTTPException(
            status_code=403,
            detail="安全越权拦截：禁止访问安全根目录以外的文件系统空间。",
        )

    # ref 优先：解析出来的绝对路径接下来完全走既有逻辑（assert_path_allowed 等），
    # 与直接传 path 是**同一条**鉴权链。
    path = await _resolve_ref_or_path(ref, path, user_info, db)
    public_ref_requested = _ref_provided(ref) and ref == REF_PUBLIC

    # 工作空间页「公共资源」：只要平台公共根，绝不掺入任何人的私有工作区。
    # 空 path 的默认语义（授权根汇总）保持不变——文件选择器、保存对话框、聊天抽屉都在用。
    # `ref=pub` 是同一个视图的 ref 入口（解析结果就是 data 根，故用 is_fs_virtual_root 判）。
    if (prefer == "public_root" or public_ref_requested) and is_fs_virtual_root(path, base_dir):
        public_items = await run_in_threadpool(_list_public_root_entries, user_info)
        return StandardResponse(data=FileListResponse(
            current_path=base_dir,
            current_ref=REF_PUBLIC,
            parent_path=None,
            parent_ref=None,
            is_root=True,
            scope="admin_all" if is_fs_admin(user_info) else "user_scoped",
            items=public_items,
            writable=False,
            user_workspace_root=_user_workspace_root_for_response(user_info),
            is_virtual_root=True,
            is_public_dir=True,
        ))

    # 工作空间页首屏：带 prefer=user_root 且未指定 path 时，直接落本人私有工作区，
    # 不再返回「授权根汇总」。文件选择器 / 保存对话框 / 聊天抽屉都不传这个参数，
    # 所以空 path 的既有语义（虚拟根）保持不变。
    if prefer == "user_root" and is_fs_virtual_root(path, base_dir):
        preferred_root = get_user_private_workspace_root(user_info)
        if preferred_root:
            try:
                os.makedirs(preferred_root, mode=0o700, exist_ok=True)
            except OSError:
                # 建不出来就退回原有默认（管理员落 data 根，普通用户落虚拟根），不打断浏览。
                logger.warning(
                    "[fs] 无法创建用户工作区目录 %s，prefer=user_root 降级",
                    preferred_root,
                    exc_info=True,
                )
            else:
                path = preferred_root

    # `ref=mine` 是「我的目录」首屏的 ref 形态：等价于 prefer=user_root 的落点。
    # 首次访问时私有根可能还不存在（列表只对 trash/uploads/docs/sessions 补建），
    # 这里补一次创建，与上面 prefer 分支同口径；失败就按普通 404 走，不吞异常语义。
    if _ref_provided(ref) and path:
        preferred_root = get_user_private_workspace_root(user_info)
        if (
            preferred_root
            and not os.path.exists(path)
            and _same_path(path, preferred_root)
        ):
            try:
                os.makedirs(preferred_root, mode=0o700, exist_ok=True)
            except OSError:
                logger.warning(
                    "[fs] 无法创建用户工作区目录 %s（ref=mine）",
                    preferred_root,
                    exc_info=True,
                )

    if is_fs_virtual_root(path, base_dir) and not is_fs_admin(user_info):
        virtual_items = await run_in_threadpool(_list_virtual_root_entries, user_info)
        return StandardResponse(data=FileListResponse(
            current_path=base_dir,
            current_ref=None,
            parent_path=None,
            parent_ref=None,
            is_root=True,
            scope="user_scoped",
            items=virtual_items,
            writable=False,
            user_workspace_root=_user_workspace_root_for_response(user_info),
            is_virtual_root=True,
        ))

    target_path = assert_path_allowed(path or base_dir, user_info)
    private_root = get_user_private_workspace_root(user_info)
    if private_root:
        trash_path = os.path.join(private_root, TRASH_DIR_NAME)
        if _same_path(target_path, trash_path):
            os.makedirs(trash_path, exist_ok=True)
    uploads_path = get_user_uploads_dir(user_info)
    if uploads_path and _same_path(target_path, uploads_path):
        os.makedirs(uploads_path, mode=0o700, exist_ok=True)
    docs_path = get_user_docs_dir(user_info)
    if docs_path and _same_path(target_path, docs_path):
        os.makedirs(docs_path, mode=0o700, exist_ok=True)
    # 项目目录与 docs 同级：从左栏「我的项目」首次点进来时目录可能还没建
    projects_path = get_user_projects_dir(user_info)
    if projects_path and _same_path(target_path, projects_path):
        os.makedirs(projects_path, mode=0o700, exist_ok=True)
    sessions_path = get_user_sessions_dir(user_info)
    if sessions_path and _same_path(target_path, sessions_path):
        os.makedirs(sessions_path, mode=0o700, exist_ok=True)
    if not os.path.exists(target_path) and private_root:
        if is_session_workdir_path(private_root, target_path):
            os.makedirs(target_path, mode=0o700, exist_ok=True)
    if not os.path.exists(target_path):
        raise HTTPException(status_code=404, detail="请求的路径不存在。")
    if not os.path.isdir(target_path):
        raise HTTPException(status_code=400, detail="请求的路径不是一个目录。")

    parent_path = resolve_parent_path(target_path, user_info)
    is_root = parent_path is None
    scope = "admin_all" if is_fs_admin(user_info) else "user_scoped"

    # 响应侧让前端「只拿 ref 就能继续走」：正常路径由 build_ref 反推（不含主机信息），
    # 反推不出来时（管理员浏览任意 data 子目录）退回请求里的 ref，仍是合法标识。
    current_ref = (
        build_ref(target_path, user_info)
        or await _team_space_ref_for_path(db, target_path)
        or (ref if _ref_provided(ref) else None)
    )
    parent_ref = (
        build_ref(parent_path, user_info)
        or await _team_space_ref_for_path(db, parent_path)
    ) if parent_path else None

    dir_items, hidden_count = await run_in_threadpool(
        _list_directory_entries, target_path, user_info, show_hidden=show_hidden
    )
    return StandardResponse(data=FileListResponse(
        current_path=target_path,
        current_ref=current_ref,
        parent_path=parent_path,
        parent_ref=parent_ref,
        is_root=is_root,
        scope=scope,
        items=dir_items,
        writable=is_path_writable(target_path, user_info) and not _is_any_trash_path(target_path, user_info) and not (is_fs_admin(user_info) and _same_path(target_path, get_base_dir())),
        user_workspace_root=_user_workspace_root_for_response(user_info),
        is_virtual_root=False,
        # 公共根及其子目录一律标记，前端据此持续显示只读标识。
        is_public_dir=is_public_fs_path(target_path),
        team_space_id=_team_space_id_for(target_path, user_info),
        hidden_count=hidden_count,
    ))


TEXT_PREVIEW_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".sql", ".py", ".js", ".ts",
    ".jsx", ".tsx", ".mjs", ".cjs", ".vue", ".sh", ".bash", ".xml", ".html", ".css",
    ".yaml", ".yml", ".ini", ".conf", ".toml", ".log", ".env", ".htm",
    ".go", ".java", ".c", ".cpp", ".h", ".hpp", ".rs", ".rb", ".diff", ".patch",
}

TEXT_PREVIEW_BASENAMES = frozenset({
    "dockerfile",
    "makefile",
    "readme",
    "license",
    "procfile",
    "gemfile",
    "rakefile",
})

# 常见点开头纯文本配置文件（与前端 documentPreviewFormats.ts 的 TEXT_DOTFILES 保持同口径）
TEXT_PREVIEW_DOTFILES = frozenset({
    ".env",
    ".gitignore",
    ".gitattributes",
    ".gitmodules",
    ".gitconfig",
    ".dockerignore",
    ".editorconfig",
    ".npmrc",
    ".yarnrc",
    ".nvmrc",
    ".prettierrc",
    ".prettierignore",
    ".eslintrc",
    ".eslintignore",
    ".stylelintrc",
    ".babelrc",
    ".browserslistrc",
    ".bashrc",
    ".bash_profile",
    ".zshrc",
    ".zprofile",
    ".profile",
    ".python-version",
    ".node-version",
    ".tool-versions",
    ".cursorrules",
    ".cursorignore",
    ".clauderules",
    ".flake8",
    ".pylintrc",
    ".htaccess",
})


def _is_previewable_text_file(path_or_name: str) -> bool:
    basename = os.path.basename(str(path_or_name or ""))
    lowered = basename.lower()
    if not lowered:
        return False
    if lowered in TEXT_PREVIEW_BASENAMES:
        return True
    if lowered in TEXT_PREVIEW_DOTFILES or lowered.startswith(".env."):
        return True
    # 「整名即扩展名」的点文件（.env / .log / .md）：os.path.splitext(".env") 返回空扩展名，
    # 而前端 getWorkspaceFileExtension 按 split(".") 认为它带 .env 扩展名。两边必须同口径，
    # 否则前端判「可编辑可预览」、后端一律 400，用户看到的编辑器一保存就报错。
    if lowered.startswith(".") and lowered.count(".") == 1:
        return lowered in TEXT_PREVIEW_EXTENSIONS
    ext = os.path.splitext(lowered)[1]
    if ext:
        return ext in TEXT_PREVIEW_EXTENSIONS
    return False

OFFICE_PREVIEW_EXTENSIONS = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
}

MAX_WRITE_BYTES = 5 * 1024 * 1024

#: 覆盖写前读原文件做编码探测的上限。文本写入本身限 5MB，这里留一倍余量让正常文件
#: 都能读全文；超过这个体量的文件只探测头部（前端会带上自己基于全文探测的编码，
#: 见 `FileWriteRequest.text_encoding`）。
ORIGINAL_TEXT_SCAN_BYTES = 10 * 1024 * 1024

#: 预览时探测文本编码的取样上限。64KB 足够判断 UTF-8 / GBK / UTF-16，且不必为一次
#: 预览把几十 MB 的日志整读一遍。
TEXT_PREVIEW_ENCODING_PROBE_BYTES = 64 * 1024

#: ``TextEncoding.name`` → IANA charset，用于 ``/fs/preview`` 的 Content-Type。
_TEXT_ENCODING_CHARSETS = {
    "utf-8": "utf-8",
    "utf-8-sig": "utf-8",
    "gb18030": "gb18030",
    "utf-16-le": "utf-16le",
    "utf-16-be": "utf-16be",
}


def _encoding_detection_is_conclusive(
    head: bytes, encoding: TextEncoding, *, truncated: bool
) -> bool:
    """这次探测结论是否**足以否定调用方指定的编码**。

    只有「文件自身就能说明问题」时才算确定：

    - 有 BOM：字节序标记是硬证据；
    - UTF-16：NUL 密度 + 同侧分布已排除其他解释；
    - GB18030：严格解码成功、且 UTF-8 严格解码失败，基本只有 GBK 系能解释；
    - UTF-8：仅在**含非 ASCII 字节**且**读到了全文**时确定。全 ASCII 的内容在
      UTF-8 / GBK 下字节完全一样，"判成 utf-8"只是名义上的；而截断读取时头部的
      「合法 UTF-8」也可能只是巧合（后面才是真正的 GBK 字节），此时绝不能否决调用方
      基于全文得出的结论。
    """
    if not head:
        return False
    if encoding.bom:
        return True
    if encoding.name in {"gb18030", "utf-16-le", "utf-16-be"}:
        return True
    if encoding is UTF8:
        return (not truncated) and any(byte >= 0x80 for byte in head)
    return True


def _text_preview_media_type(path: str) -> str:
    """按文件**真实**编码声明 charset。

    ``FileResponse`` 看到 ``text/*`` 会自动补 ``charset=utf-8``——对 GBK 文件这是句谎话，
    而 ``FileResponse`` 只发原始字节、不做转码：浏览器（以及任何直接打开这个预览链接的
    地方）会照着这个声明把中文解成 U+FFFD。所以这里先探一下真实编码，再声明对应的
    charset：GBK 文件回 ``charset=gb18030``，浏览器自己就能正确显示。

    画布与只读预览弹窗并不依赖这个响应头（它们取字节自行探测），这条主要是让「直接在
    浏览器打开预览链接」「iframe / img 之类无法自己解码的宿主」也能显示正确。
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(TEXT_PREVIEW_ENCODING_PROBE_BYTES + 1)
    except OSError:
        return "text/plain; charset=utf-8"
    truncated = len(head) > TEXT_PREVIEW_ENCODING_PROBE_BYTES
    probe = head[:TEXT_PREVIEW_ENCODING_PROBE_BYTES]
    encoding = detect_text_encoding(probe, truncated=truncated)
    # 前缀全是 ASCII 时探测结果没有区分力（UTF-8 / GBK 字节完全一样，却可能只覆盖了
    # 大文件的开头）。这时宁可不声明 charset：浏览器会自己试探，而声明错了它就会照错解。
    if encoding is UTF8 and not any(byte >= 0x80 for byte in probe):
        return "text/plain"
    charset = _TEXT_ENCODING_CHARSETS.get(encoding.name, "utf-8")
    return f"text/plain; charset={charset}"


class FileWriteRequest(BaseModel):
    path: Optional[str] = Field(
        None, description="文件绝对路径，须在本人工作目录内（与 ref 二选一）"
    )
    ref: Optional[str] = Field(None, description="资源标识，优先于 path")
    content: str = Field(..., description="文件文本内容")
    conversation_id: Optional[str] = Field(None, description="所属会话 ID（用于解析相对路径）")
    text_encoding: Optional[str] = Field(
        None,
        description=(
            "调用方探测到的**原文件**编码（utf-8 / utf-8-sig / gb18030 / utf-16-le / utf-16-be）。"
            "写入一律按该编码落盘，避免把 GBK 文件悄悄转成 UTF-8；缺省时由服务端读原文件自行探测。"
        ),
    )


class FileWriteResponse(BaseModel):
    path: str = Field(..., description="已写入文件的绝对路径")
    size: int = Field(..., description="写入后文件大小（字节）")
    mtime: float = Field(..., description="写入后修改时间戳")
    encoding: Optional[str] = Field(None, description="本次实际写入使用的编码")


class CopyToTeamSpaceRequest(BaseModel):
    source_path: Optional[str] = Field(
        None, description="源文件/目录绝对路径（须在本人工作区内）"
    )
    source_ref: Optional[str] = Field(None, description="源资源标识，优先于 source_path")
    target_dir: str = Field(..., description="目标团队空间目录绝对路径（需可编辑权限）")


class CopyToTeamSpaceResponse(BaseModel):
    source_name: str = Field(..., description="源条目名")
    target_path: str = Field(..., description="复制后的目标绝对路径")
    target_dir: str = Field(..., description="目标目录绝对路径")
    is_dir: bool = Field(False, description="源是否是目录")
    copied_files: int = Field(1, description="实际复制的文件数")
    copied_bytes: int = Field(0, description="实际复制的总字节数")


class VersionItem(BaseModel):
    """团队文件的一个历史版本（覆盖写之前自动留下的副本）。"""

    version_id: str = Field(..., description="版本标识（回滚/预览时原样传回）")
    stamp: str = Field(..., description="备份时间戳，如 20261204-153012")
    size: int = Field(..., description="该版本大小（字节）")
    mtime: float = Field(..., description="备份时间戳（秒）")
    is_latest: bool = Field(False, description="是否是最近一次覆盖前的版本")


class VersionListResponse(BaseModel):
    path: str = Field(..., description="文件绝对路径")
    versions: List[VersionItem] = Field(default_factory=list)


class VersionRestoreRequest(BaseModel):
    path: str = Field(..., description="文件绝对路径（须在团队空间内）")
    version_id: str = Field(..., min_length=1, description="要回滚到的版本标识")


class VersionRestoreResponse(BaseModel):
    path: str
    version_id: str
    size: int
    backup_of_previous: Optional[str] = Field(
        None, description="回滚前的当前内容被另存成的版本标识（可再回滚回去）"
    )


class CopyToWorkspaceRequest(BaseModel):
    source_path: Optional[str] = Field(
        None, description="要复制的文件绝对路径（本人可读即可，含公共只读目录）；与 source_ref 二选一"
    )
    source_ref: Optional[str] = Field(None, description="源文件资源标识，优先于 source_path")
    target_dir: Optional[str] = Field(
        None,
        description="目标目录绝对路径，须在本人工作区内；不传则落在本人工作区根目录",
    )
    target_ref: Optional[str] = Field(None, description="目标目录资源标识，优先于 target_dir")


class CopyToWorkspaceResponse(BaseModel):
    path: str = Field(..., description="复制后新文件的绝对路径")
    name: str = Field(..., description="复制后新文件名（重名时会带短后缀）")
    size: int = Field(..., description="文件大小（字节）")


class FileEntryCreateRequest(BaseModel):
    parent_path: Optional[str] = Field(
        None, description="父目录绝对路径，须在本人工作目录内（与 parent_ref 二选一）"
    )
    parent_ref: Optional[str] = Field(None, description="父目录资源标识，优先于 parent_path")
    name: str = Field(..., description="新建文件或文件夹名称")
    kind: Literal["file", "dir"] = Field("file", description="file=文件，dir=文件夹")
    content: str = Field("", description="新建文件的初始文本内容")


class FileEntryCreateResponse(BaseModel):
    path: str = Field(..., description="新建项绝对路径")
    name: str = Field(..., description="名称")
    is_dir: bool = Field(..., description="是否为目录")
    size: int = Field(..., description="大小（字节）")
    mtime: float = Field(..., description="修改时间戳")


def _resolve_fs_file_path(
    path: str,
    conversation_id: Optional[str],
    user_info: Dict[str, Any],
    *,
    workspace_root: str,
    must_exist: bool = True,
) -> str:
    from app.services.ai.runtime.agentscope.workspace import (
        resolve_legacy_session_workdir,
        resolve_session_workdir,
        resolve_user_docs_dir,
        resolve_user_workspace_root,
    )

    safe_path: str | None = None
    root = workspace_root
    raw_path = str(path or "").strip()
    user_id = user_info.get("user_id") or user_info.get("id")
    user_name = user_info.get("user_name") or user_info.get("username")

    user_workspaces_root = resolve_user_workspace_root(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )

    # 1. 优先处理 /workspace 容器沙箱逻辑路径（自动映射到当前用户的宿主机工作区）
    is_logical_workspace = (
        raw_path == "/workspace"
        or raw_path.startswith("/workspace/")
        or raw_path == "workspace"
        or raw_path.startswith("workspace/")
    )
    if is_logical_workspace and user_workspaces_root:
        if raw_path in {"/workspace", "workspace"}:
            rel_part = ""
        elif raw_path.startswith("/workspace/"):
            rel_part = raw_path[len("/workspace/"):].lstrip("/\\")
        else:
            rel_part = raw_path[len("workspace/"):].lstrip("/\\")

        # 1.1 直接在 user_workspaces_root 下匹配物理文件
        if os.path.isdir(user_workspaces_root) or not must_exist:
            candidate = normalize_under_base(rel_part, user_workspaces_root)
            if candidate and (not must_exist or os.path.isfile(candidate)) and is_path_allowed(candidate, user_info):
                safe_path = candidate

        # 1.2 若未直接命中，尝试在当前会话的 session_workdir 中匹配
        if not safe_path and conversation_id and rel_part:
            session_workdir = resolve_session_workdir(
                root=root,
                user_id=user_id,
                user_name=user_name,
                user_info=user_info,
                conversation_id=conversation_id,
            )
            if os.path.isdir(session_workdir):
                candidate = normalize_under_base(rel_part, session_workdir)
                if candidate and (not must_exist or os.path.isfile(candidate)) and is_path_allowed(candidate, user_info):
                    safe_path = candidate

        # 1.3 若未命中，尝试在 docs_workdir 中匹配
        if not safe_path and rel_part:
            docs_workdir = resolve_user_docs_dir(
                root=root,
                user_id=user_id,
                user_name=user_name,
                user_info=user_info,
            )
            if os.path.isdir(docs_workdir):
                candidate = normalize_under_base(rel_part, docs_workdir)
                if candidate and (not must_exist or os.path.isfile(candidate)) and is_path_allowed(candidate, user_info):
                    safe_path = candidate

    if not safe_path and conversation_id and not raw_path.startswith("/") and not raw_path.startswith("/app/data"):
        docs_workdir = resolve_user_docs_dir(
            root=root,
            user_id=user_id,
            user_name=user_name,
            user_info=user_info,
        )
        if os.path.isdir(docs_workdir) or not must_exist:
            candidate = normalize_under_base(raw_path, docs_workdir)
            if candidate and (not must_exist or os.path.isfile(candidate)) and is_path_allowed(candidate, user_info):
                safe_path = candidate

        if not safe_path:
            session_workdir = resolve_session_workdir(
                root=root,
                user_id=user_id,
                user_name=user_name,
                user_info=user_info,
                conversation_id=conversation_id,
            )
            if os.path.isdir(session_workdir):
                candidate = normalize_under_base(raw_path, session_workdir)
                if candidate and (not must_exist or os.path.isfile(candidate)) and is_path_allowed(candidate, user_info):
                    safe_path = candidate

        if not safe_path:
            legacy_session_workdir = resolve_legacy_session_workdir(
                root=root,
                user_id=user_id,
                user_name=user_name,
                user_info=user_info,
                conversation_id=conversation_id,
            )
            if legacy_session_workdir != session_workdir and os.path.isdir(legacy_session_workdir):
                candidate = normalize_under_base(raw_path, legacy_session_workdir)
                if candidate and (not must_exist or os.path.isfile(candidate)) and is_path_allowed(candidate, user_info):
                    safe_path = candidate

        if not safe_path:
            if user_workspaces_root and os.path.isdir(user_workspaces_root):
                for cid_dir in os.listdir(user_workspaces_root):
                    candidate_dir = os.path.join(user_workspaces_root, cid_dir)
                    if not os.path.isdir(candidate_dir):
                        continue
                    candidate = normalize_under_base(raw_path, candidate_dir)
                    if candidate and (not must_exist or os.path.isfile(candidate)) and is_path_allowed(candidate, user_info):
                        safe_path = candidate
                        break

    # 团队空间简写：AI 在回复里给用户的链接常写成 `<空间名>/<相对路径>`
    # （如 `share_space/元旦PPT/README.md`），渲染器会把它变成
    # `/fs/preview?path=share_space/…`。按相对路径只会在本人 docs / 会话目录里找，
    # 找不到就报「安全越权拦截」——文件明明在团队空间里、右侧面板也打得开。
    # 这里只在**当前用户的授权快照**里按空间名 / slug 命中一次，命不中就照常回落。
    if not safe_path:
        team_candidate = resolve_team_shorthand(raw_path, user_info)
        if (
            team_candidate
            and (not must_exist or os.path.isfile(team_candidate))
            and is_path_allowed(team_candidate, user_info)
            and (
                is_fs_admin(user_info)
                or not is_team_fs_path(team_candidate)
                or team_path_permission(team_candidate, user_info) is not None
            )
        ):
            safe_path = team_candidate

    if not safe_path:
        candidate = normalize_under_base(raw_path) or normalize_fs_path(raw_path)
        if (
            candidate
            and (not must_exist or os.path.isfile(candidate))
            and is_path_allowed(candidate, user_info)
            and (
                is_fs_admin(user_info)
                or not is_team_fs_path(candidate)
                or team_path_permission(candidate, user_info) is not None
            )
        ):
            safe_path = candidate

    if not safe_path:
        # 团队简写能定位到目录、但用户在该路径上没有权限（或空间已停用）：给一条能行动的
        # 提示，别让「团队成员看到团队文件的链接却打不开」被读成平台坏了。
        blocked_team = resolve_team_shorthand(raw_path, user_info)
        if blocked_team and (
            not is_path_allowed(blocked_team, user_info)
            or (
                not is_fs_admin(user_info)
                and is_team_fs_path(blocked_team)
                and team_path_permission(blocked_team, user_info) is None
            )
        ):
            raise HTTPException(
                status_code=403,
                detail="你在该团队空间路径上没有访问权限（可能只授权了其它目录，或空间已停用）。",
            )
        if blocked_team:
            # 能定位、也有权限，那就是文件真的不在这个位置
            raise HTTPException(status_code=404, detail="文件不存在。")
        candidate = normalize_under_base(raw_path) or normalize_fs_path(raw_path)
        if candidate and (
            not is_path_allowed(candidate, user_info)
            or (
                not is_fs_admin(user_info)
                and is_team_fs_path(candidate)
                and team_path_permission(candidate, user_info) is None
            )
        ):
            raise HTTPException(
                status_code=403,
                detail="安全越权拦截：无权访问其他用户的私有目录或非授权路径。",
            )
        raise HTTPException(status_code=404, detail="文件不存在。")

    _assert_workspace_symlink_contained(safe_path)
    return safe_path


def _assert_workspace_symlink_contained(path: str) -> None:
    """用户工作区里的软链不能把「预览 / 下载 / 写入」引到 `data/` 之外。

    判定层（`is_path_allowed`）比的是**逻辑路径前缀**，而真正打开文件时内核会跟随软链。
    用户在自己的工作区（`agent_workspaces/<key>/`，容器里就是 `/workspace`）里
    `ln -s /proc/self/environ x.md`，再 `GET /fs/preview?path=<own>/x.md`，就能读到
    API 进程能读的任意文件（`.env`、代码、`/proc/self/*`）——这是沙箱外逃。

    只约束**用户可写的两片区域**（`agent_workspaces/` 与团队空间）：
    `data/docs/platform -> 仓库根` 这类**运维**放的软链是代码明写支持的能力
    （见 `fs_access.get_public_path_prefixes`），全量套 `_assert_no_symlink_escape`
    会把平台公共文档一起打死，所以这里只比「realpath 仍落在 data 根内」。
    """
    try:
        real = os.path.realpath(path)
        data_base = os.path.realpath(get_data_base_dir())
    except OSError:
        return
    logical = os.path.normpath(path)
    workspaces_root = _workspaces_root_realpath()
    team_root = canonical_fs_path(get_team_root())
    logical_parent_real = os.path.realpath(os.path.dirname(logical) or logical)
    # 绝不能调用会解引用叶节点软链的 `is_team_fs_path(logical)`：指向 data/ 外部的软链
    # 经 realpath 后必然不在 team_root 内，调它会恒返 False 从而 100% 跳过防护。
    in_user_scope = (
        logical.startswith(workspaces_root + os.sep)
        or logical_parent_real.startswith(workspaces_root + os.sep)
        or logical.startswith(team_root + os.sep)
        or logical_parent_real.startswith(team_root + os.sep)
    )
    if not in_user_scope:
        return
    if real == data_base or real.startswith(data_base + os.sep):
        return
    raise HTTPException(
        status_code=403,
        detail="安全越权拦截：该条目是指向平台数据目录之外的符号链接，已拒绝访问。",
    )


@router.get(
    "/preview",
    summary="预览服务器文件内容",
    description="在安全根目录内读取图片或常规文本/PDF文件内容，供 EmbedChat 画布和数据渲染使用。",
)
async def preview_file(
    path: Optional[str] = Query(None, description="文件绝对路径，须在安全根目录内（与 ref 二选一）"),
    ref: Optional[str] = Query(None, description="资源标识，优先于 path"),
    conversation_id: Optional[str] = Query(None, description="所属会话 ID"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    target = await _require_target_path(ref, path, user_info, db)
    workspace_root = await resolve_workspace_root()
    safe_path = _resolve_fs_file_path(
        target, conversation_id, user_info, workspace_root=workspace_root, must_exist=True,
    )

    ext = os.path.splitext(safe_path)[1].lower()
    if ext in IMAGE_PREVIEW_EXTENSIONS:
        # 缩略图与画布都靠这个端点出图，而它返回的是**原图**（环境里没有 Pillow，
        # 没有缩略图接口）：generated/ 里常见 5~7MB 一张。没有缓存头时，每进一次
        # 目录都是一次真实 GET —— FileResponse 只带 ETag/Last-Modified，浏览器仍要
        # 逐个发条件请求，日志与磁盘 IO 都按图片张数放大。
        #   private：内容属于某个人/某个会话，不能落进 CDN 或代理的共享缓存；
        #   max-age=300：短到同名文件被覆盖后 5 分钟内能看到新图（生成类文件名带
        #   时间戳，覆盖是少数场景），长到反复进出目录时不再重复下载。
        return FileResponse(
            safe_path,
            media_type=IMAGE_MEDIA_TYPES.get(ext, "application/octet-stream"),
            headers={"Cache-Control": "private, max-age=300"},
        )
    if _is_previewable_text_file(safe_path):
        # 声明**真实**编码而不是写死 utf-8：文件可能是 GBK（Windows 中文 Excel 另存的
        # CSV）或带 BOM 的 UTF-16，而 FileResponse 是原样发送字节、不做转码。写死
        # charset=utf-8 等于对客户端说谎——浏览器会照它把中文解成 U+FFFD，且不可逆。
        # 画布 / 只读预览弹窗另外还会取字节自行探测（frontend/src/utils/textEncoding.ts），
        # 这里主要是让「直接打开预览链接」的宿主也能正确显示。
        media_type = await run_in_threadpool(_text_preview_media_type, safe_path)
        # 必须用 headers 显式钉住 content-type：Starlette 对 `text/*` 会自动补上
        # `; charset=utf-8`，那正是本函数要避免的「对 GBK 文件说谎」。
        return FileResponse(safe_path, media_type=media_type, headers={"content-type": media_type})
    if ext == ".pdf":
        return FileResponse(safe_path, media_type="application/pdf")
    if ext in OFFICE_PREVIEW_EXTENSIONS:
        return FileResponse(
            safe_path,
            media_type=OFFICE_PREVIEW_EXTENSIONS[ext],
            filename=os.path.basename(safe_path),
        )
    raise HTTPException(status_code=400, detail="不支持预览该类型的文件。")


MAX_CHECK_EXISTS_PATHS = 100
MAX_CHECK_EXISTS_PATH_LENGTH = 1024


class CheckExistsRequest(BaseModel):
    paths: List[str] = Field(
        default_factory=list,
        max_length=MAX_CHECK_EXISTS_PATHS,
        description="待校验的候选文件路径列表（单次最多 100 条）",
    )
    conversation_id: Optional[str] = Field(default=None, description="所属会话 ID")


class CheckExistsResponse(BaseModel):
    exists: Dict[str, bool] = Field(
        default_factory=dict,
        description="各候选路径在当前用户工作区/授权范围内是否真实存在且可打开",
    )


def _check_fs_paths_exist(
    paths: List[str],
    conversation_id: Optional[str],
    user_info: Dict[str, Any],
    *,
    workspace_root: str,
) -> Dict[str, bool]:
    """批量判定候选路径是否真实存在且在当前用户授权范围内。

    与 `/preview` 复用同一套 `_resolve_fs_file_path(..., must_exist=True)`（含软链越权校验）：
    - 403 越权与 404 不存在统一折叠为 False，绝不向调用方泄漏权限差异或宿主机物理路径；
    - 仅用于前端决定是否为消息里的候选路径渲染 `[打开]` 按钮。
    """
    result: Dict[str, bool] = {}
    seen: set[str] = set()
    for raw in paths:
        if not isinstance(raw, str):
            continue
        if raw in seen:
            continue
        seen.add(raw)
        cleaned = raw.strip()
        if not cleaned or len(cleaned) > MAX_CHECK_EXISTS_PATH_LENGTH or "\x00" in cleaned:
            result[raw] = False
            continue
        try:
            _resolve_fs_file_path(
                cleaned,
                conversation_id,
                user_info,
                workspace_root=workspace_root,
                must_exist=True,
            )
            result[raw] = True
        except HTTPException:
            result[raw] = False
        except (OSError, ValueError):
            result[raw] = False
    return result


@router.post(
    "/check-exists",
    response_model=StandardResponse[CheckExistsResponse],
    summary="批量校验消息中的候选文件路径是否可打开",
    description="复用工作区文件解析与权限校验，仅返回布尔映射，用于决定消息渲染时是否展示 [打开] 按钮。",
)
async def check_fs_paths_exist(
    body: CheckExistsRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    if not body.paths:
        return StandardResponse(data=CheckExistsResponse(exists={}))

    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    workspace_root = await resolve_workspace_root()
    exists_map = await run_in_threadpool(
        _check_fs_paths_exist,
        body.paths,
        body.conversation_id,
        user_info,
        workspace_root=workspace_root,
    )
    return StandardResponse(data=CheckExistsResponse(exists=exists_map))


def _is_path_within_root(parent: str, child: str) -> bool:
    """`child` 是否落在 `parent` 之内（都先 realpath，软链一并解掉）。"""
    parent_real = os.path.realpath(str(parent or ""))
    child_real = os.path.realpath(str(child or ""))
    if not parent_real or not child_real:
        return False
    parent_real = parent_real.rstrip(os.sep)
    if not parent_real:
        # `parent` 是 `/` 时 rstrip 会得到空串，任何绝对路径都会「命中」——直接拒绝
        return False
    return child_real == parent_real or child_real.startswith(parent_real + os.sep)


def _quote_rel_path(rel_path: str) -> str:
    """逐段 URL 编码，保留 `/` 作为层级分隔。"""
    return "/".join(quote(part, safe="") for part in str(rel_path or "").split("/") if part)


def _build_serve_ticket_payload(safe_path: str) -> Dict[str, Any]:
    """把已过 ACL 的文件路径换算成「目录级签名 URL」。

    票据签的是**入口文件所在目录**（见 `app/services/fs_serve_ticket.py`）：
    单文件票据会让同目录 `./css/style.css`、`./js/app.js` 全部 403。

    统一用 `realpath` 两侧比较：URL 里的层级必须是磁盘上真实存在的层级，否则
    `data/docs/platform -> 仓库根` 这类运维软链会把「目录预览」变成「托管整个仓库」。
    """
    data_root = os.path.realpath(get_data_base_dir())
    real_file = os.path.realpath(str(safe_path or ""))
    if not real_file or not os.path.isfile(real_file):
        raise HTTPException(status_code=400, detail="只有文件支持目录预览。")
    if not _is_path_within_root(data_root, real_file):
        raise HTTPException(status_code=403, detail="该文件不在可静态托管的目录内。")

    real_dir = os.path.dirname(real_file)
    if real_dir == data_root:
        raise HTTPException(status_code=403, detail="文件位于数据根目录，不能按目录托管预览。")

    rel_dir = os.path.relpath(real_dir, data_root).replace(os.sep, "/")
    rel_file = f"{rel_dir}/{os.path.basename(real_file)}"
    # 超过平台 rel_path 上限的深路径不做目录预览：宁可在签发点 400 让前端回退 srcdoc，
    # 也不要签出一张 serve 侧必然 403 的 URL —— 那会在 iframe 里显示一段错误 JSON。
    if len(rel_file) > MAX_REL_PATH_LENGTH:
        raise HTTPException(status_code=400, detail="路径过深，暂不支持目录预览。")
    if is_blocked_serve_path(rel_file):
        raise HTTPException(status_code=403, detail="点文件或平台保留目录不支持目录预览。")

    expires_at = int(time.time()) + SERVE_TICKET_TTL_SECONDS
    signature = build_serve_ticket(rel_dir, expires_at)
    base_url = f"/api/v1/chat/fs/serve/{signature}/{expires_at}/{_quote_rel_path(rel_dir)}"
    return {
        "base_url": base_url,
        "entry_url": f"{base_url}/{quote(os.path.basename(real_file), safe='')}",
        "prefix": rel_dir,
        "expires_at": expires_at,
    }


class ServeTicketRequest(BaseModel):
    path: Optional[str] = Field(None, description="文件绝对路径或工作区路径（与 ref 二选一）")
    ref: Optional[str] = Field(None, description="资源标识，优先于 path")
    artifact_id: Optional[str] = Field(
        None,
        max_length=64,
        description="AI 产物 ID（与 path/ref 三选一；按产物归属换取其所在目录的预览票据）",
    )
    conversation_id: Optional[str] = Field(None, description="所属会话 ID（用于解析相对路径）")


class ServeTicketResponse(BaseModel):
    base_url: str = Field(..., description="入口文件所在目录的签名地址（不含文件名）")
    entry_url: str = Field(..., description="入口 HTML 的签名地址，直接作为 iframe src")
    prefix: str = Field(..., description="被签目录（相对 data 根），同目录与子目录都在授权范围内")
    expires_at: int = Field(..., description="票据过期时间（unix 秒）")


def _assert_serve_dir_readable(real_dir: str, user_info: Dict[str, Any]) -> None:
    """目录级预览要求「整个目录可读」，否则宁可回退 srcdoc 单文件预览。

    团队授权允许落在**单个文件**上（`rel_path: docs/report.html`）：此时该用户只应读到
    这一个文件，而票据签的是目录，同目录兄弟文件会被一起放开。`is_path_allowed` 对团队
    路径是「可进入」语义（祖先目录也放行），所以还要用 `team_path_permission` 做内容判定。
    """
    if not is_path_allowed(real_dir, user_info):
        raise HTTPException(status_code=403, detail="该目录不可访问，无法按目录预览。")
    if is_team_fs_path(real_dir) and team_path_permission(real_dir, user_info) is None:
        raise HTTPException(
            status_code=403,
            detail="只授权了单个文件（或更深目录），不支持按目录预览。",
        )
    # 禁止普通用户对平台技能根本身签发目录级票据：技能根包含所有公共技能子目录，
    # 若根下存在任意非点文件，对其签目录票据会覆盖整个 skills/ 树，绕过被禁技能拦截。
    if not is_fs_admin(user_info):
        skills_root = get_platform_skills_root()
        if skills_root and os.path.realpath(real_dir) == os.path.realpath(skills_root):
            raise HTTPException(
                status_code=403,
                detail="平台技能根目录不支持按目录预览。",
            )


async def _resolve_owned_artifact_path(
    artifact_id: str,
    user_info: Dict[str, Any],
    db: AsyncSession,
) -> tuple[str, Optional[str]]:
    """按 AI 产物 ID 解析工作区内的真实文件路径，校验归属与有效期。

    产物（如带 `css/`、`js/` 的子目录原型页）登记在 `ai_artifacts` 中，前端只有
    `download_url` 与 `artifact_id`。目录级预览需要真实路径才能换签名票据，
    因此在这里按产物归属反查，避免把服务器路径暴露给前端后再回传。
    """
    from datetime import datetime, timezone

    from app.models.artifact import AiArtifact

    raw_user_id = user_info.get("user_id") or user_info.get("id")
    try:
        user_id = int(raw_user_id) if raw_user_id is not None else None
    except (TypeError, ValueError):
        user_id = None
    if user_id is None:
        raise HTTPException(status_code=403, detail="无权访问该产物。")

    raw_id = str(artifact_id or "").strip()
    if not raw_id or len(raw_id) > 64:
        raise HTTPException(status_code=404, detail="产物不存在或已过期。")
    record = await db.get(AiArtifact, raw_id) if db is not None else None
    if record is None or int(getattr(record, "owner_user_id", 0) or 0) != user_id:
        raise HTTPException(status_code=404, detail="产物不存在或已过期。")
    expires_at = getattr(record, "expires_at", None)
    if expires_at is not None:
        exp = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)
        if exp <= datetime.now(timezone.utc):
            raise HTTPException(status_code=404, detail="产物不存在或已过期。")
    storage_path = str(getattr(record, "storage_path", "") or "").strip()
    if not storage_path:
        raise HTTPException(status_code=404, detail="产物不存在或已过期。")
    conversation_id = str(getattr(record, "conversation_id", "") or "").strip() or None
    return storage_path, conversation_id


@router.post(
    "/serve-ticket",
    response_model=StandardResponse[ServeTicketResponse],
    summary="换取目录预览票据（多文件 HTML 画布）",
    description=(
        "为工作区里的 HTML 换一张「目录级」签名票据：画布用它做 iframe src，"
        "同目录的 css / js / json 随相对引用一起可读。\n\n"
        "授权链与 /preview 完全一致（ref/path 寻址 → 路径归属 → ACL → 软链约束），"
        "票据只承载「已鉴权过一次」这一事实，TTL 10 分钟。"
    ),
)
async def create_serve_ticket(
    payload: ServeTicketRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    if payload.artifact_id:
        target, conversation_id = await _resolve_owned_artifact_path(
            payload.artifact_id, user_info, db
        )
    else:
        target = await _require_target_path(payload.ref, payload.path, user_info, db)
        conversation_id = payload.conversation_id
    workspace_root = await resolve_workspace_root()
    safe_path = _resolve_fs_file_path(
        target,
        conversation_id,
        user_info,
        workspace_root=workspace_root,
        must_exist=True,
    )
    _assert_workspace_symlink_contained(safe_path)
    # 目录级签名会放开整个目录：先确认「这个目录本身可读」，否则只授权单文件的团队
    # 场景会被放大成「同目录所有文件可读」（详见 `_assert_serve_dir_readable`）。
    _assert_serve_dir_readable(os.path.dirname(os.path.realpath(safe_path)), user_info)
    return StandardResponse(data=ServeTicketResponse(**_build_serve_ticket_payload(safe_path)))


@serve_router.get(
    "/serve/{sig}/{exp}/{rel_path:path}",
    summary="目录预览静态资源（签名即能力，免鉴权）",
    description=(
        "画布 iframe 的真实地址。签名与过期时间放在**路径段**里：iframe 内的相对引用"
        "（`./css/style.css`）解析时会把 query 丢掉，放 query 会让资源全部变未授权。\n\n"
        "只服务文件、不列目录；realpath 必须同时落在 data 根与被签目录内，"
        "`.trash` / `.versions` 等平台保留项一律拒绝。"
    ),
)
async def serve_workspace_file(
    sig: str,
    exp: int,
    rel_path: str,
):
    # 先做长度/段数闸门再验签：未授权的超长路径不该触发逐级 HMAC 循环（URL 上限内也能塞上千段）。
    # 阈值刻意比 `MAX_REL_PATH_LENGTH`（512，签发时限的是「前缀 + 文件名」）宽：深层子资源的
    # 完整 rel_path 本来就是「前缀 + 子路径」，用 512 会把合法资源卡在门外。
    # 先拦截原始路径长度、控制字符（含 %00 / \r / \n / \t）与反斜杠规范化后的段数：
    # 绝不能先 `.strip()` 再检控制字符（会漏掉首尾 \r/\n/\t 且造成验签与落盘口径分裂），
    # 也不能在 replace("\\", "/") 之前只数 "/"（`a\a\...\a` 可绕过 16 段限制触发 O(N²) DoS）。
    if (
        not rel_path
        or len(rel_path) > MAX_SERVE_PATH_LENGTH
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in rel_path)
    ):
        raise HTTPException(status_code=403, detail="非法的预览路径。")

    normalized = str(rel_path).replace("\\", "/")
    if (
        normalized.count("/") > MAX_SERVE_PATH_SEGMENTS
        or normalized.startswith("/")
        or ".." in normalized.split("/")
    ):
        raise HTTPException(status_code=403, detail="非法的预览路径。")
    if is_blocked_serve_path(normalized):
        raise HTTPException(status_code=403, detail="点文件或平台保留目录（回收站 / 历史版本）不允许预览。")

    # 验签要逐级 realpath + HMAC（O(段数²) 的同步磁盘调用）：挪进线程池，
    # 否则未授权请求就能把事件循环卡住（实测 64 段路径比短路径慢约 48 倍）。
    ticket = await run_in_threadpool(verify_serve_ticket, rel_path, exp, sig)
    if not ticket:
        raise HTTPException(status_code=403, detail="预览链接无效或已过期，请重新打开预览。")

    data_root = os.path.realpath(get_data_base_dir())
    # 词法拼接而不是 `normalize_under_base`：后者带「幻觉前缀重映射」兼容逻辑，路径里只要
    # 出现 `agent_workspaces/` 子串就会被改写到别处，把合法目录（如
    # `docs/agent_workspaces/site/index.html`）静默踢成 403。`..` / 绝对路径已在上面拦掉，
    # 这里只需保证拼接结果不越出 data 根，realpath 随后再复核一次。
    segments = [segment for segment in normalized.split("/") if segment]
    candidate = os.path.normpath(os.path.join(data_root, *segments)) if segments else ""
    if not _is_path_within_root(data_root, candidate or ""):
        raise HTTPException(status_code=403, detail="预览路径越界。")
    real_file = os.path.realpath(candidate)
    # 用**验签返回的真实根**（签发时那份）做包含判定，不要在这里重新 realpath 前缀：
    # 目录被换成软链时，重算出来的根会跟着链走到攻击者指定的位置。
    if not _is_path_within_root(ticket.real_root, real_file):
        # 票据只覆盖入口页所在子树；`../` 跨出去属于预期失败（设计文档 §5.2）
        raise HTTPException(status_code=403, detail="该资源不在本次预览的目录范围内。")
    # 保留项判定再跑一次**解析后的真实路径**：字符串层拦不到「软链指向 .trash」这类形态
    real_rel = os.path.relpath(real_file, data_root).replace(os.sep, "/")
    if is_blocked_serve_path(real_rel):
        raise HTTPException(status_code=403, detail="点文件或平台保留目录（回收站 / 历史版本）不允许预览。")

    if not os.path.isfile(real_file):
        raise HTTPException(status_code=404, detail="文件不存在。")

    # **先打开、再核对**：`realpath` 判定与真正读取之间如果按路径 open 第二次，攻击者可以
    # 在这个窗口里把某一段换成软链，读到其他用户目录或服务器密文。
    # `open_verified_file` 只认 `[ticket.real_root]`（绝不能混入 `data_root`，否则 `_is_within`
    # 的 any() 会架空目录票据边界），并对 fd 反查的真实路径再次校验 `is_blocked_serve_path`。
    def _validate_opened_serve_path(opened_real: str) -> bool:
        if not _is_path_within_root(data_root, opened_real):
            return False
        opened_rel = os.path.relpath(opened_real, data_root).replace(os.sep, "/")
        return not is_blocked_serve_path(opened_rel)

    fd, file_stat = open_verified_file(
        real_file,
        [ticket.real_root],
        validate_real_path=_validate_opened_serve_path,
    )
    try:
        # 按**请求的**扩展名给 MIME（与浏览器期望一致）；charset 从同一个 fd 探测，
        # 不再按路径 open 一次（那会把刚堵上的窗口还回来）。
        media_type = await run_in_threadpool(with_charset_fd, serve_mime_type(normalized), fd)

        # `no-cache` 而不是 `max-age=300`：目录预览的常态是「改完再看一眼」，强缓存会让
        # 保存后的 css/js 继续是旧的。别在这里承诺 304：Starlette 的 FileResponse 不处理
        # `If-None-Match`，这条链路每次都是重新传输。
        headers: Dict[str, str] = {
            "Cache-Control": "private, no-cache",
            # iframe 是 opaque origin（sandbox 无 allow-same-origin），`fetch()` 与
            # `<script type="module">` 都以 CORS 模式发出、Origin 序列化为 `null`。
            # 全局 CORSMiddleware 只在 `ALLOWED_ORIGINS=*` 时回显 null（收敛成真实域名后不回显），
            # 不显式给这一条，「推荐配置」下模块与数据请求会静默失败。
            "Access-Control-Allow-Origin": "null",
            "Vary": "Origin",
        }
        if media_type.startswith(SANDBOXED_DOCUMENT_TYPES):
            # 即使有人把签名地址直接贴进新标签页，页面同样被沙箱化（不给 allow-same-origin）。
            # HTML / SVG / XML 都要：它们都能执行脚本，管不到顶层导航就等于给了同源 XSS 口子。
            headers["Content-Security-Policy"] = (
                "sandbox allow-scripts allow-forms allow-modals allow-popups"
            )
        if media_type == "application/octet-stream":
            headers["Content-Disposition"] = "attachment"
        return fd_stream_response(
            fd, media_type=media_type, size=file_stat.st_size, headers=headers
        )
    except BaseException:
        os.close(fd)
        raise


@router.get(
    "/download",
    summary="下载工作空间文件（不限文件格式）",
    description=(
        "与 /preview 共用路径归属校验，但不做扩展名白名单：zip 等二进制文件、"
        "无扩展名文件都以 attachment 原样返回。预览白名单只约束「能否在画布渲染」，"
        "不应连带剥夺用户下载自己工作区文件的能力。"
    ),
)
async def download_file(
    path: Optional[str] = Query(None, description="文件绝对路径，须在安全根目录内（与 ref 二选一）"),
    ref: Optional[str] = Query(None, description="资源标识，优先于 path"),
    conversation_id: Optional[str] = Query(None, description="所属会话 ID"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    target = await _require_target_path(ref, path, user_info, db)
    workspace_root = await resolve_workspace_root()
    safe_path = _resolve_fs_file_path(
        target, conversation_id, user_info, workspace_root=workspace_root, must_exist=True,
    )
    if not os.path.isfile(safe_path):
        raise HTTPException(status_code=400, detail="目标不是文件，无法下载。")

    return FileResponse(
        safe_path,
        media_type="application/octet-stream",
        filename=os.path.basename(safe_path),
        content_disposition_type="attachment",
    )


def _fs_file_snapshot_matches(
    current: os.stat_result, expected: os.stat_result
) -> bool:
    """当前目录项是否仍是预检时的同一份普通文件。"""
    return (
        stat_module.S_ISREG(current.st_mode)
        and current.st_dev == expected.st_dev
        and current.st_ino == expected.st_ino
        and current.st_size == expected.st_size
        and current.st_mtime_ns == expected.st_mtime_ns
    )


@router.put(
    "/write",
    response_model=StandardResponse[FileWriteResponse],
    summary="写入工作空间文本文件",
    description="仅允许写入本人 agent_workspaces 目录内的文本类文件。",
)
async def write_file(
    body: FileWriteRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root

    target = await _require_target_path(body.ref, body.path, user_info, db)
    workspace_root = await resolve_workspace_root()
    safe_path = _resolve_fs_file_path(
        target,
        body.conversation_id,
        user_info,
        workspace_root=workspace_root,
        must_exist=True,
    )
    writable_path = assert_path_writable(safe_path, user_info)
    if _is_any_trash_path(writable_path, user_info):
        raise HTTPException(status_code=403, detail="回收站内的文件只读，请先还原后再编辑。")

    if not _is_previewable_text_file(writable_path):
        raise HTTPException(status_code=400, detail="不支持写入该类型的文件。")

    requested_encoding: Optional[TextEncoding] = None
    if body.text_encoding:
        requested_encoding = find_supported_encoding(body.text_encoding)
        if requested_encoding is None:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的目标编码: {body.text_encoding}",
            )

    # 覆盖写必须**沿用原文件编码**：用户从 Windows 传来的 GBK CSV，编辑保存后若被悄悄
    # 写成 UTF-8，他下载回去用 Excel 双击打开又是一片乱码（Excel 只认 BOM）。
    # 同时这里顺带拿到原文，用于下面那条 fail-closed 检查。
    def _read_original_text_sync() -> (
        tuple[str, TextEncoding, bytes, bool, bool, os.stat_result]
    ):
        fd = os.open(
            writable_path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            handle = os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            # 快照必须取「读取前」的文件身份，并在同一 fd 上读完后再核对一次。
            # 如果只取读取后的 fstat，原地写者在我们读到一半时完成写入，会把
            # 混合正文和更新后的 stat 一起当成稳定快照，锁内复核也就形同虚设。
            original_stat = os.fstat(handle.fileno())
            head = handle.read(ORIGINAL_TEXT_SCAN_BYTES + 1)
            after_read_stat = os.fstat(handle.fileno())
        if not _fs_file_snapshot_matches(after_read_stat, original_stat):
            raise HTTPException(
                status_code=409,
                detail=(
                    "文件在读取过程中发生了变化，已放弃本次写入；"
                    "请刷新当前内容后重试。"
                ),
            )
        truncated = len(head) > ORIGINAL_TEXT_SCAN_BYTES
        head = head[:ORIGINAL_TEXT_SCAN_BYTES]
        text, encoding, lossy = decode_text_bytes(head, truncated=truncated)
        return text, encoding, head, lossy, truncated, original_stat

    try:
        (
            original_text,
            detected_encoding,
            original_head,
            original_lossy,
            original_truncated,
            original_stat,
        ) = await run_in_threadpool(_read_original_text_sync)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"读取原文件失败: {exc}") from exc

    # 调用方（画布）是基于**全文**探测的，比这里的头部探测准（头部恰好全是 ASCII 的
    # GBK 文件只有全文能判准），所以默认采信它；缺省才用服务端探测结果。
    target_encoding = requested_encoding or detected_encoding
    if requested_encoding is not None:
        if requested_encoding.name == detected_encoding.name:
            # 同一个编码也要用探测结果：它带着「原文有没有 BOM」这一事实。用调用方那个
            # 「标准形态」会把原文没有的 BOM 写进去（无 BOM 的 UTF-16 尤其明显），
            # 也会把原文有的 BOM 弄丢（Excel 认出 UTF-8 靠的就是它）。
            target_encoding = detected_encoding
        elif _encoding_detection_is_conclusive(
            original_head, detected_encoding, truncated=original_truncated
        ):
            # 原文件字节能**确定**判出另一种编码：不能任由调用方指定的编码覆盖它。
            # 画布侧的状态是组件级 ref，切换面板 / CSV 加载失败时可能残留上一个文件的值。
            target_encoding = detected_encoding
            logger.info(
                "[fs/write] 调用方指定编码 %s 与原文件实际编码 %s 不一致，按原文件编码写入: %s",
                requested_encoding.name,
                detected_encoding.name,
                writable_path,
            )

    # Fail-closed（一）：原文件自身就不是该编码的合法文本（严格解码失败 / 疑似二进制）。
    # 这种文件一旦被覆盖写，原字节就彻底没了；而且「原文含 U+FFFD」会让下面那条
    # 「新内容含 U+FFFD 而原文不含」的比较失效——BOM + GBK 正文正是这种情形：
    # 文件写着 UTF-8 BOM，正文其实是 GBK，两端的容错解码都会产出 U+FFFD。
    # 编辑它没有意义（用户看到的就是乱码），直接拒绝，让用户重新上传正确编码的文件。
    if original_lossy:
        raise HTTPException(
            status_code=409,
            detail=(
                "已拒绝写入：原文件的内容无法按其编码完整解码（或疑似二进制），"
                "继续编辑只会覆盖掉原始字节。"
                "请在本地用正确的编码另存为 UTF-8 后重新上传（含 CP936 单字节 € 等特殊字符的"
                "文件属于此类），或先在文件浏览器中删除它再上传新版本。"
            ),
        )

    # Fail-closed（二）：U+FFFD 是「我不知道这里原本是什么」的替换字符，不是原始字节。
    # 原文件没有、提交内容却有，说明前端拿到的是解码失败的乱码——写回去就永久丢掉原文
    # （私有工作区没有 `.versions` 可回滚）。宁可报错，也不要留下不可恢复的损坏。
    if REPLACEMENT_CHAR in body.content and REPLACEMENT_CHAR not in original_text:
        raise HTTPException(
            status_code=409,
            detail=(
                "已拒绝写入：提交内容中含无法还原的乱码字符（U+FFFD），而原文件里没有。"
                f"原文件编码为 {detected_encoding.name}，继续保存会把原文永久覆盖。"
                "请刷新预览后重试；若文件确实不是 UTF-8，请确认预览已正确解码后再编辑。"
            ),
        )

    try:
        encoded = encode_text_with_encoding(body.content, target_encoding)
    except TextEncodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if len(encoded) > MAX_WRITE_BYTES:
        raise HTTPException(status_code=400, detail="文件内容过大，超过写入上限。")

    def _write_text_sync(
        expected_stat: Optional[os.stat_result] = None,
    ) -> os.stat_result:
        # 原子覆写（同目录临时文件 + os.replace）：避免磁盘满、IO 异常或并发读时，
        # 原地 `open(..., "wb")` 截断导致原文件永久清零或读到半截内容。
        parent_dir = os.path.dirname(writable_path)
        existing_mode: Optional[int] = None
        try:
            current_stat = os.lstat(writable_path)
        except FileNotFoundError as exc:
            if expected_stat is not None:
                raise HTTPException(
                    status_code=409,
                    detail="文件在写入前已被删除或移动，已放弃本次写入。",
                ) from exc
        except OSError:
            current_stat = None
        else:
            if expected_stat is not None and not _fs_file_snapshot_matches(
                current_stat, expected_stat
            ):
                raise HTTPException(
                    status_code=409,
                    detail="文件在写入前已发生变化，已放弃本次写入；请刷新后重试。",
                )
            existing_mode = stat_module.S_IMODE(current_stat.st_mode)
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=parent_dir,
                prefix=".write-",
                suffix=".tmp",
                delete=False,
            ) as tmp_handle:
                tmp_path = tmp_handle.name
                tmp_handle.write(encoded)
                tmp_handle.flush()
                os.fsync(tmp_handle.fileno())
            if existing_mode is not None:
                try:
                    os.chmod(tmp_path, existing_mode)
                except OSError:
                    pass
            if expected_stat is not None:
                try:
                    current_before_replace = os.lstat(writable_path)
                except FileNotFoundError as exc:
                    raise HTTPException(
                        status_code=409,
                        detail="文件在写入前已被删除或移动，已放弃本次写入。",
                    ) from exc
                if not _fs_file_snapshot_matches(
                    current_before_replace, expected_stat
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="文件在写入前已发生变化，已放弃本次写入；请刷新后重试。",
                    )
            os.replace(tmp_path, writable_path)
            tmp_path = ""
            from app.utils.team_write_guard import fsync_directory

            fsync_directory(parent_dir)
            return os.stat(writable_path)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    # 团队空间：覆盖写会永久丢掉旧内容（回收站只兜住「删除」）。与 AI 侧同口径，
    # 在路径级团队写锁保护下「覆盖前留历史 → 原子落盘」；备份失败就放弃写入（fail-closed）。
    if is_team_fs_path(writable_path):
        from app.utils.fs_versions import (
            VersionSourceChangedError,
            VersionsPathError,
            backup_team_file_before_overwrite,
            prune_team_file_versions,
        )
        from app.utils.team_write_guard import (
            TeamWriteLockError,
            team_file_write_lock,
        )

        def _backup_and_write_team_sync() -> os.stat_result:
            try:
                with team_file_write_lock(writable_path):
                    # 锁内复核：预检阶段读到的文件必须仍是同一份普通文件，且内容未被
                    # 其他写者改动。已删除 / 已改名 / 被替换成另一种类型时返回 409，
                    # 不能因为备份返回 None 就重新创建文件（复活已删除文件）。
                    try:
                        current_stat = os.lstat(writable_path)
                    except FileNotFoundError as exc:
                        raise HTTPException(
                            status_code=409,
                            detail="目标文件已被删除或移动，已放弃本次写入；请刷新后重试。",
                        ) from exc
                    except OSError as exc:
                        raise HTTPException(
                            status_code=409,
                            detail=f"无法复核目标文件状态，已放弃本次写入: {exc}",
                        ) from exc
                    if not _fs_file_snapshot_matches(current_stat, original_stat):
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                "文件在打开后被其他操作修改，已放弃本次写入；"
                                "请刷新当前内容后重试。"
                            ),
                        )
                    backup_path: Optional[str] = None
                    try:
                        backup_path = backup_team_file_before_overwrite(
                            writable_path,
                            prune=False,
                            expected_stat=current_stat,
                        )
                        if not backup_path:
                            raise HTTPException(
                                status_code=500,
                                detail="无法保留覆盖前的历史副本，已放弃本次写入。",
                            )
                    except VersionSourceChangedError as exc:
                        raise HTTPException(
                            status_code=409,
                            detail=f"目标文件在备份前发生变化或为符号链接，已放弃本次写入: {exc}",
                        ) from exc
                    except VersionsPathError as exc:
                        raise HTTPException(status_code=403, detail=str(exc)) from exc
                    except OSError as exc:
                        raise HTTPException(
                            status_code=500,
                            detail=f"无法保留覆盖前的历史副本，已放弃本次写入: {exc}",
                        ) from exc
                    try:
                        written = _write_text_sync(expected_stat=current_stat)
                    except BaseException as exc:
                        # 写入在 replace 前失败：目标未变，本次新建的重复备份应当
                        # 回收；若目标已被其他写者改动，则保留备份作为唯一旧内容。
                        try:
                            target_now = os.lstat(writable_path)
                            target_unchanged = _fs_file_snapshot_matches(
                                target_now, current_stat
                            )
                        except OSError:
                            target_unchanged = False
                        if target_unchanged:
                            try:
                                os.unlink(backup_path)
                            except OSError:
                                logger.warning(
                                    "[fs/write] 清理失败写入的新建历史副本失败: %s",
                                    backup_path,
                                    exc_info=True,
                                )
                        if isinstance(exc, OSError):
                            raise HTTPException(
                                status_code=500,
                                detail=f"写入文件失败: {exc}",
                            ) from exc
                        raise
                    try:
                        prune_team_file_versions(
                            writable_path,
                            protect={os.path.basename(backup_path)},
                        )
                    except Exception:  # noqa: BLE001 - 清理失败不影响已成功的写入
                        logger.warning(
                            "[fs/write] 写入成功但清理团队文件旧历史失败: %s",
                            writable_path,
                            exc_info=True,
                        )
                    return written
            except TeamWriteLockError as exc:
                raise HTTPException(
                    status_code=503,
                    detail=f"团队空间写锁不可用，已中止本次写入: {exc}",
                ) from exc

        stat = await run_in_threadpool(_backup_and_write_team_sync)
    else:
        try:
            stat = await run_in_threadpool(_write_text_sync)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"写入文件失败: {exc}") from exc

    _invalidate_usage_cache(writable_path)
    return StandardResponse(
        data=FileWriteResponse(
            path=writable_path,
            size=stat.st_size,
            mtime=stat.st_mtime,
            encoding=target_encoding.name,
        )
    )


# --------------------------------------------------------------------------- #
# 个人工作区 → 团队空间（复制，不是移动）
#
# 已有 `copy-to-workspace` 是**反方向**（团队/公共 → 本人工作区）且只处理单文件、
# 目标硬编码为私有根，不能拿来改：那会破坏「复制到我的工作区」的语义。
#
# 三条刻意的不变：
# 1. **只复制不移动**。跨权限边界的移动会让源文件从用户个人目录消失，而个人目录
#    是他自己的"保险箱"，不该被一次「共享出去」的动作清空。
# 2. **源只接受本人工作区**。允许从公共目录或别人的目录往团队空间灌文件是另一个
#    授权决策（等于绕开「公共=只读」），本次不做。
# 3. **目标必须有写权限**，判定走 `team_path_permission`（严格口径：这条目录本身
#    被授权覆盖），不能用 `is_team_path_allowed`（那是「可进入」语义，读授权也放行）。
# --------------------------------------------------------------------------- #


@router.post(
    "/copy-to-team-space",
    response_model=StandardResponse[CopyToTeamSpaceResponse],
    summary="把个人工作区的文件/目录复制到团队空间",
    description=(
        "源必须是本人工作区内的文件或目录；目标必须是团队空间目录，且当前用户对它有"
        "**可编辑**权限。只复制不移动，源文件保留。目标已有同名文件时按上传规则追加短后缀，"
        "目录则要求目标不存在同名项（避免静默合并）。递归复制会跳过点开头目录/文件与软链；"
        "若**被复制的条目本身**以点开头（如 .git、.env），直接拒绝而不是静默跳过。"
    ),
)
async def copy_to_team_space(
    body: CopyToTeamSpaceRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    source_input = await _require_target_path(
        body.source_ref, body.source_path, user_info, db
    )
    target_input = await _resolve_ref_or_path(None, body.target_dir, user_info, db)
    if not target_input:
        raise HTTPException(status_code=400, detail="缺少目标目录。")

    # 判权与复制口径全在 service 里（AI 工具 copy_to_team_space 复用同一份实现）。
    # 端点这边只负责 ref/path 解析、把 HTTPException 原样抛出、以及复制成功后的缓存失效。
    try:
        result = await run_in_threadpool(
            copy_entry_to_team_space,
            source=source_input,
            target_dir=target_input,
            user_info=user_info,
        )
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"复制失败: {exc}") from exc

    # 防御性失效：`/fs/usage` 的缓存键是本人私有工作区根，团队路径命中不到它，
    # 这一行实际是 no-op（与下沉前的端点逐行一致，保留以免行为漂移）。
    _invalidate_usage_cache(result.target_path)
    return StandardResponse(
        data=CopyToTeamSpaceResponse(
            source_name=result.source_name,
            target_path=result.target_path,
            target_dir=result.target_dir,
            is_dir=result.is_dir,
            copied_files=result.copied_files,
            copied_bytes=result.copied_bytes,
        )
    )


# --------------------------------------------------------------------------- #
# 团队文件的历史版本
#
# 覆盖写前会自动把旧内容留在 `<space>/.versions/`（见 `app/utils/fs_versions.py`）。
# 没有读取入口的话，这份副本等于不存在——出事时只能让运维进机器捞文件。
#
# 权限口径：
# - 列出 / 预览：能**读**这个文件就行（read 或 write）；
# - 回滚：需要**写**权限（回滚就是一次覆盖写）；
# - 非团队路径一律 400：私有工作区没有版本机制，别让前端以为「没历史」是 bug。
# --------------------------------------------------------------------------- #


def _require_team_version_target(
    path: Optional[str], user_info: Dict[str, Any], *, need_write: bool
) -> str:
    """校验路径是团队文件且当前用户有相应权限，返回规范化路径。"""
    if not path:
        raise HTTPException(status_code=400, detail="缺少 path 参数。")
    normalized = assert_path_allowed(path, user_info)
    if not is_team_fs_path(normalized):
        raise HTTPException(
            status_code=400, detail="只有团队空间内的文件才有历史版本。"
        )
    # 历史副本是按**路径字符串**镜像存放的：文件被移动 / 改名 / 删除后，旧路径下的
    # `.versions/...` 仍在，而授权是挂在目录上的。不校验「文件还在」的话，只被授权
    # 旧目录的成员可以从旧路径继续读到那份正文（当前正文他其实已经无权看），
    # 删除后的正文也能从历史里读到——绕过了回收站「只有 owner/admin 能还原」的语义。
    if not os.path.isfile(normalized):
        raise HTTPException(
            status_code=404, detail="文件不存在（已移动、改名或删除），无法查看历史版本。"
        )
    permission = team_path_permission(normalized, user_info)
    if need_write:
        if permission != "write":
            raise HTTPException(
                status_code=403, detail="回滚需要该目录的可编辑权限（你当前是只读或未授权）。"
            )
    elif permission not in {"read", "write"}:
        raise HTTPException(status_code=403, detail="无权查看该团队空间文件的版本历史。")
    return normalized


@router.get(
    "/versions",
    response_model=StandardResponse[VersionListResponse],
    summary="列出团队文件的历史版本",
    description=(
        "返回覆盖写之前自动留下的旧版本（新 → 旧）。非团队空间文件没有版本机制，会返回 400。"
        "版本数量有上限（同一文件最多 20 份），超出时最早的已被清理。"
    ),
)
async def list_file_versions(
    path: Optional[str] = Query(None, description="文件绝对路径（须在团队空间内）"),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.utils.fs_versions import list_file_versions as _list

    normalized = _require_team_version_target(path, user_info, need_write=False)
    raw = await run_in_threadpool(_list, normalized)
    versions = [
        VersionItem(
            version_id=str(item["version_id"]),
            stamp=str(item["stamp"]),
            size=int(item["size"]),
            mtime=float(item["mtime"]),
            is_latest=(index == 0),
        )
        for index, item in enumerate(raw)
    ]
    return StandardResponse(
        data=VersionListResponse(path=normalized, versions=versions)
    )


@router.get(
    "/versions/preview",
    summary="预览团队文件的某个历史版本",
    description=(
        "返回该版本的内容。文本类文件按 UTF-8 文本返回（`kind=text`），"
        "其它类型返回 base64（`kind=binary`），避免把二进制塞进 JSON 字符串。"
    ),
)
async def preview_file_version(
    path: Optional[str] = Query(None, description="文件绝对路径（须在团队空间内）"),
    version_id: str = Query(..., description="版本标识，来自 /versions"),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.utils.fs_versions import (
        VersionNotFoundError,
        VersionTooLargeError,
        VersionsIOError,
        VersionsPathError,
        read_file_version as _read,
    )

    normalized = _require_team_version_target(path, user_info, need_write=False)
    try:
        # 大小上限交给 `read_file_version` 在**读之前**判：历史副本是原文件的完整拷贝，
        # 先整读再比大小等于让一次预览把整个文件吃进内存。
        payload = await run_in_threadpool(
            _read, normalized, version_id, max_bytes=MAX_WRITE_BYTES
        )
    except VersionTooLargeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except VersionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except VersionsIOError as exc:
        # 磁盘读失败（含权限 / 并发删除）不是「版本不存在」，别用 404 掩盖真实故障
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except VersionsPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 支持 UTF-8 / UTF-16 / GB18030 探测并结合 looks_like_binary_text 过滤，
    # 避免不含 NUL 的纯二进制或伪 UTF-16 历史版本被误当成文本乱码预览。
    decoded_text: Optional[str] = None
    try:
        candidate_text, candidate_enc, lossy = decode_text_bytes(payload, truncated=False)
        if not lossy:
            # 严格校验原编码无替换字符才视为纯文本
            strict_text = candidate_enc.decode(payload)
            if strict_text == candidate_text:
                decoded_text = strict_text
    except UnicodeDecodeError:
        decoded_text = None
    if decoded_text is not None:
        data: Dict[str, Any] = {"kind": "text", "content": decoded_text}
    else:
        data = {
            "kind": "binary",
            "content": base64.b64encode(payload).decode("ascii"),
        }
    data.update({"path": normalized, "version_id": version_id, "size": len(payload)})
    return StandardResponse(data=data)


@router.post(
    "/versions/restore",
    response_model=StandardResponse[VersionRestoreResponse],
    summary="把团队文件回滚到某个历史版本",
    description=(
        "回滚本身也是一次覆盖写，**回滚前的当前内容会被再次备份**——所以点错了还能退回来。"
        "需要该目录的可编辑权限。"
    ),
)
async def restore_file_version(
    body: VersionRestoreRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    from app.utils.fs_versions import (
        VersionNotFoundError,
        VersionSourceChangedError,
        VersionsIOError,
        VersionsPathError,
        restore_file_version as _restore,
    )
    from app.utils.team_write_guard import TeamWriteLockError

    normalized = _require_team_version_target(body.path, user_info, need_write=True)
    try:
        result = await run_in_threadpool(_restore, normalized, body.version_id)
    except VersionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except VersionSourceChangedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except VersionsIOError as exc:
        if isinstance(exc.__cause__, VersionSourceChangedError):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # 回滚中途的磁盘失败必须报 500：报 404 会让用户以为「历史被清理了」，
        # 而真实原因是写不进去（磁盘满 / 权限 / 并发删除）。
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except TeamWriteLockError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"团队空间写锁不可用，已中止本次回滚: {exc}",
        ) from exc
    except VersionsPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _invalidate_usage_cache(normalized)
    return StandardResponse(
        data=VersionRestoreResponse(
            path=str(result["path"]),
            version_id=str(result["version_id"]),
            size=int(result["size"]),
            backup_of_previous=result.get("backup_of_previous"),
        )
    )


@router.post(
    "/create-entry",
    response_model=StandardResponse[FileEntryCreateResponse],
    summary="在工作空间新建文件或文件夹",
    description="仅允许在本人 agent_workspaces 目录内新建。",
)
async def create_fs_entry(
    body: FileEntryCreateRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    parent_input = await _require_target_path(
        body.parent_ref, body.parent_path, user_info, db
    )
    parent_path = assert_path_allowed(parent_input, user_info)
    parent_writable = assert_path_writable(parent_path, user_info)
    if not os.path.isdir(parent_writable):
        raise HTTPException(status_code=400, detail="目标路径不是目录。")
    if _is_any_trash_path(parent_writable, user_info):
        raise HTTPException(status_code=403, detail="不能在回收站内新建文件或文件夹。")

    name = _validate_new_entry_basename(body.name)
    if (
        body.kind == "dir"
        and _is_user_workspace_root_dir(parent_writable)
        and name in HIDDEN_PRIVATE_ROOT_DIR_NAMES
    ):
        raise HTTPException(
            status_code=400,
            detail=f"「{name}」是沙箱内部保留目录名，创建后无法在文件浏览器中展示，请更换名称。",
        )
    _assert_not_reserved_team_entry_name(parent_writable, name)
    target = os.path.normpath(os.path.join(parent_writable, name))
    # `.versions` 既不能当父目录，也不能作为新建条目的落点。
    _assert_not_team_versions_path(parent_writable)
    _assert_not_team_versions_path(target)
    # 校验解引用后的最终落点同样可写（拦截悬空/既有软链及团队空间预配只读子目录）。
    assert_path_writable(os.path.realpath(target), user_info)
    if os.path.lexists(target):
        raise HTTPException(status_code=409, detail="同名文件或目录已存在。")

    # 新建文件同样占目录的文件个数预算（目录立不占文件预算）。
    if body.kind == "file":
        existing_files = await asyncio.to_thread(_count_files_for_limit, parent_writable)
        if existing_files + 1 > MAX_FILES_PER_DIRECTORY:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"目标目录文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                    "请先清理不再需要的文件后再创建"
                ),
            )

    try:
        stat = await run_in_threadpool(
            _create_fs_entry_locked_sync,
            target,
            body.kind,
            body.content,
            name,
        )
    except HTTPException:
        raise
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="同名文件或目录已存在。") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"创建失败: {exc}") from exc

    _invalidate_usage_cache(target)
    return StandardResponse(
        data=FileEntryCreateResponse(
            path=target,
            name=name,
            is_dir=body.kind == "dir",
            size=0 if body.kind == "dir" else stat.st_size,
            mtime=stat.st_mtime,
        )
    )


# 分块落盘大小：避免把整个文件读进内存（旧实现一次性 read 会造成与文件等量的内存峰值）。
UPLOAD_CHUNK_BYTES = 1024 * 1024
FORBIDDEN_UPLOAD_EXTENSIONS = {".exe", ".bat", ".sh", ".cmd", ".com", ".msi", ".php", ".jsp", ".asp", ".py", ".pl"}
# 公共目录（如 skills）内本身包含可读的 .py/.sh 脚本，复制进本人工作区时仅拦截高危可执行/服务端脚本扩展名。
# 注意：这是「复制到本人工作区」的策略；「复制到团队空间」用的是 service 里的同名集合
# （`fs_team_copy_service.FORBIDDEN_COPY_EXTENSIONS`）。两者今日同值，但**刻意各存一份**：
# 团队侧要防的是「凭据/可执行文件进全员可读路径」，工作区侧要防的是「公共目录里的脚本被
# 拉进个人空间」，共用同一个对象会让任一侧的增删都悄悄改掉另一侧。
FORBIDDEN_COPY_EXTENSIONS = {".exe", ".bat", ".cmd", ".com", ".msi", ".php", ".jsp", ".asp"}


def _is_path_within(child: str, parent: str) -> bool:
    """child 是否在 parent 之内（含相等）；两侧都 realpath，防软链把写入引到别处。"""
    try:
        parent_real = os.path.realpath(parent)
        return os.path.commonpath((os.path.realpath(child), parent_real)) == parent_real
    except ValueError:
        return False


def _make_write_guard(user_info: Dict[str, Any]):
    """构造「该落点能否写入」回调，供文件夹上传与压缩包解压**逐条**校验。

    为什么需要：`upload` / `extract` 入口只校验了**父目录**可写。团队空间支持「空间根
    `write` + 深层子目录 `read` 收窄」，此时父目录通过、子目录只读——沿途不复验，
    一次 `relative_path=archive/sub` 的上传或一个含 `archive/injected.txt` 的压缩包
    就能把文件写进只读子目录，整片收窄策略形同虚设。
    """

    def _can_write(landing: str) -> bool:
        try:
            if _is_any_trash_path(landing, user_info):
                return False
            real_landing = os.path.realpath(landing)
            if _is_any_trash_path(real_landing, user_info):
                return False
            if not is_team_fs_path(real_landing):
                # 非团队路径不在这里逐条判：入口的 `assert_path_writable(父目录)` 已经覆盖，
                # 私有工作区也没有「深层只读收窄」这回事。若在这里重复判一次，
                # 无 `role`/`user_id` 的场景（脚本、单测、部分服务间调用）会因为解析不出
                # 私有根而被误判成不可写，把一个加固措施变成误伤（review P0 复核）。
                return True
            # 团队路径必须逐层判定：`is_path_writable` 走快照 ACL
            # （`team_path_permission == "write"`，根 write + 深层 read 收窄在这里生效）。
            return is_path_writable(real_landing, user_info)
        except Exception:
            logger.debug("[fs] 落点写权限判定异常，按不可写处理: %s", landing, exc_info=True)
            return False

    return _can_write


def _strip_matching_relative_prefix(
    filename: Optional[str],
    relative_path: Optional[str],
) -> Optional[str]:
    """剥离浏览器 webkitdirectory 自动塞进 multipart filename 的匹配目录前缀。

    通过 `<input webkitdirectory>` 上传文件夹时，若客户端 `FormData.append("file", file)`
    未显式传第三个 `filename` 参数，浏览器会把 `Content-Disposition` 里的 `filename`
    填成 `file.webkitRelativePath`（如 `folder/sub/a.txt`），同时 query 的 `relative_path`
    已经是 `folder/sub`。若不做兜底，后续 `sanitize_upload_storage_name` 会把 `/` 换成 `_`，
    落盘成 `folder/sub/folder_sub_a.txt`。

    安全约束：仅当 `filename` 精确以 `<规范化后的 relative_path>/` 开头且剩余部分不含路径
    分隔符时才剥离；不匹配或含额外路径段的输入原样交给 `sanitize_upload_storage_name`。
    """
    if not filename or not relative_path:
        return filename
    rel_parts = [
        seg for seg in str(relative_path).replace("\\", "/").strip("/").split("/") if seg
    ]
    if not rel_parts:
        return filename
    raw_filename = str(filename)
    # 优先按 `/` 前缀匹配：POSIX 允许文件名自身包含 `\`（如 `Q1\Q2.pdf`），
    # 不能先全局 replace("\\", "/")，否则会把文件名里的 `\` 误判成路径分隔符导致放弃剥离。
    posix_prefix = "/".join(rel_parts) + "/"
    if raw_filename.startswith(posix_prefix):
        remainder = raw_filename[len(posix_prefix) :]
        if remainder and "/" not in remainder:
            return remainder
    # 兼容 Windows 反斜杠风格前缀（`folder\sub\a.txt`）
    win_prefix = "\\".join(rel_parts) + "\\"
    if raw_filename.startswith(win_prefix):
        remainder = raw_filename[len(win_prefix) :]
        if remainder and "/" not in remainder and "\\" not in remainder:
            return remainder
    return filename


def _resolve_upload_target_dir(
    parent: str,
    relative_path: Optional[str],
    *,
    reserved_top_names: frozenset[str] = frozenset(),
    can_write_path: Optional[Any] = None,
) -> tuple[str, List[str]]:
    """把「文件夹上传」的相对**目录**解析成落盘目录，并逐级创建缺失目录。

    `relative_path` 只表示目录（不含文件名）：文件名以 multipart 的 filename 为准，
    否则「路径最后一段」与「上传文件名」不一致时无法判断该信谁。

    安全边界（每一条都是真实攻击面）：
    - 只接受相对路径：绝对路径、Windows 盘符、``..``、``.``、空段、以 ``.`` 开头的段
      （隐藏目录 / ``.trash``）一律拒绝；
    - ``parent`` 是用户工作区根时，``reserved_top_names`` 里的**首段**目录名拒绝：
      ``public`` 是容器内只读挂载点（写进去等于丢文件），``personal-skills`` 是历史布局，
      两者在「我的目录」列表里本身就被隐藏了，放进来用户既看不到也删不掉；
    - 逐级创建，**每一级都 realpath 校验仍落在父目录内**：父目录里若已有指向外部的
      软链目录（``parent/x -> /etc``），直接 join 就会把文件写到系统目录里；
    - 已存在的同名条目不是目录、或本身是软链时拒绝，不覆盖、不跟随；
    - 层级上限 + 单段名长度上限（与 create-entry 共用 `_validate_path_segment_name`）。
    """
    parent_real = os.path.realpath(parent)
    # 只把反斜杠归一成斜杠；不做 strip()——`name `（尾随空格）是合法目录名，
    # 用 strip 会静默改名，用户看到服务端目录名和本地不一致。
    raw = str(relative_path or "").replace("\\", "/")
    if not raw.strip():
        return parent_real, []

    # 只挡真正的 Windows 绝对路径（`C:/x`、`C:\\x`）：POSIX 下 `a:b` 是合法文件名，
    # 早先按 `^[a-zA-Z]:` 判会把它误拒。
    if raw.startswith("/") or re.match(r"^[a-zA-Z]:[\\/]", raw):
        raise HTTPException(status_code=400, detail="文件夹上传的路径必须是相对路径。")

    parts = [seg for seg in raw.strip("/").split("/") if seg]
    if not parts:
        return parent_real, []
    if len(parts) > MAX_UPLOAD_RELATIVE_DEPTH:
        raise HTTPException(
            status_code=400,
            detail=f"文件夹层级过深（最多 {MAX_UPLOAD_RELATIVE_DEPTH} 层）。",
        )
    if reserved_top_names and parts[0] in reserved_top_names:
        raise HTTPException(
            status_code=400,
            detail=(
                f"「{parts[0]}」是系统保留目录，不能作为上传目标。"
                "它是沙箱内部用的目录，放进去的文件在文件浏览器里看不到；"
                "请先在本地把这个文件夹改名（例如 my-project）再整体上传。"
            ),
        )
    for seg in parts:
        if seg in (".", "..") or seg.startswith("."):
            raise HTTPException(status_code=400, detail=f"文件夹名不合法：{seg}")
        _validate_path_segment_name(seg, label="文件夹名")
    if sum(len(seg.encode("utf-8", "surrogatepass")) + 1 for seg in parts) > MAX_UPLOAD_RELATIVE_PATH_LEN:
        raise HTTPException(status_code=400, detail="上传路径过长。")

    current = parent_real
    created: List[str] = []
    try:
        for seg in parts:
            current = os.path.join(current, seg)
            if os.path.lexists(current):
                # 「同名文件/软链」先报：这条提示对用户最可行动（换个名字或删掉旧项）。
                # 软链无论指向哪里都不跟随，所以不必先跑写权限判定（那会把它误报成 403）。
                if os.path.islink(current) or not os.path.isdir(current):
                    raise HTTPException(
                        status_code=409,
                        detail=f"目标路径已存在同名文件或软链，无法写入：{seg}",
                    )
            if can_write_path is not None and not can_write_path(current):
                raise HTTPException(
                    status_code=403,
                    detail=f"目标子目录无写入权限（只读收窄或未授权）：{seg}",
                )
            if not os.path.lexists(current):
                os.makedirs(current, mode=0o700, exist_ok=True)
                created.append(current)
            if not _is_path_within(current, parent_real):
                raise HTTPException(
                    status_code=403,
                    detail="安全越权拦截：上传路径超出当前目录。",
                )
    except HTTPException:
        # 失败回滚：只删本次自己建出来的空目录（已存在的目录一律不碰）
        for path in reversed(created):
            try:
                os.rmdir(path)
            except OSError:
                break
        raise
    except OSError as exc:
        for path in reversed(created):
            try:
                os.rmdir(path)
            except OSError:
                break
        raise HTTPException(status_code=500, detail=f"创建上传目录失败: {exc}") from exc

    return os.path.normpath(current), created


def _prune_created_dirs(created: List[str]) -> None:
    """删掉**本次上传自己创建**的空目录（由深到浅）。

    只动 `created` 里的路径，绝不从目标目录一路 rmdir 到父目录：那样会把用户本来就有
    的空目录一起删掉（上传一个超大文件失败，就删了人家建好的 `site/assets/`）。
    `rmdir` 遇到非空即失败并停止——并发场景下别的请求刚写进文件时不会误删。
    """
    for path in reversed(created):
        try:
            os.rmdir(path)
        except OSError:
            break


def _assert_not_team_versions_path(path: str) -> None:
    """`.versions`（团队文件覆盖前的历史副本）不可作为任何写入口的落点。

    `assert_path_writable()` 已按判定层拦住了普通用户，但 upload / extract / move /
    create-entry 的**管理员分支**会跳过它（管理员在 data 下全盘可写），所以这几个
    入口必须单独收口。不拦的后果不是越权读写业务文件，而是能把伪造的历史副本塞进
    `.versions`——它会被 `/fs/versions` 当成「可回滚的版本」，还会挤占 20 份保留配额
    （未来时间戳排在最后，永远清不掉）。
    """
    from app.utils.fs_versions import VersionsPathError, assert_not_versions_path

    try:
        assert_not_versions_path(path)
    except VersionsPathError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


async def _assert_team_entry_mutable(
    source: str,
    user_info: Dict[str, Any],
    db: AsyncSession,
    *,
    is_dir: bool,
) -> None:
    """团队条目的删除/改名/移动前的**双向**边界检查（review H2）。

    - 软链条目：只校验其物理存放父目录是否在团队空间且可写，不跟随目标，也不涉及子树授权；
    - 向上：父目录只读或未授权时，目录条目一律拒绝（防止在无权父目录下改名/删/移走授权根
      目录并牵连改写同目录其他成员授权）；单文件条目仅在「当前用户精确有 write 且该路径未
      授权给其他成员/部门/角色」时放行；
    - 向下：父目录可写也不代表能整棵删掉/移动其中「只读收窄」的子目录——那会把别人的只读
      可见性一起抹掉（授权随条目被摘除）。

    管理员与空间所有者不受目录授权限制，直接放行。
    """
    if is_fs_admin(user_info):
        return
    if os.path.islink(source):
        parent_dir = os.path.dirname(os.path.normpath(source))
        if not parent_dir or not is_team_fs_path(parent_dir):
            return
        if team_path_permission(parent_dir, user_info) != "write":
            raise HTTPException(
                status_code=403,
                detail="无权在该目录的上级目录中执行此操作（上级目录只读或未授权）。",
            )
        return
    if not is_team_fs_path(source):
        return

    hit = split_team_path(source, user_info)
    if hit and _team_space_acl_entry(user_info, hit[0]).get("owner"):
        return

    try:
        my_uid = int(user_info.get("user_id") or user_info.get("id") or 0)
    except (TypeError, ValueError):
        my_uid = 0

    parent = os.path.dirname(os.path.normpath(source))
    team_root = canonical_fs_path(get_team_root())
    if parent and os.path.normpath(parent) != team_root and is_team_fs_path(parent):
        if team_path_permission(parent, user_info) != "write":
            if is_dir:
                raise HTTPException(
                    status_code=403,
                    detail="无权在只读或未授权的上级目录中重命名、移动或删除该子目录。",
                )
            if team_path_permission(source, user_info) != "write":
                raise HTTPException(
                    status_code=403,
                    detail="无权在该目录的上级目录中执行此操作（上级目录只读或未授权）。",
                )
            if db is not None and hit and hit[1]:
                other_grant = (
                    await db.execute(
                        select(FsShareGrant.id)
                        .where(
                            FsShareGrant.space_id == hit[0],
                            FsShareGrant.rel_path == hit[1],
                            or_(
                                FsShareGrant.target_type != TARGET_USER,
                                FsShareGrant.target_id != my_uid,
                            ),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if other_grant is not None:
                    raise HTTPException(
                        status_code=403,
                        detail="该文件在只读上级目录下同时授权给其他成员或部门，无法直接改名、移动或删除。",
                    )

    if db is None:
        return
    scope = await _resolve_team_grant_scope(db, source, user_info)
    if not scope or not scope[1]:
        return
    space_id, rel, owner_user_id = scope
    if my_uid and int(owner_user_id) == my_uid:
        return
    escaped = rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    # 目录检查自身及整棵子树，单文件同样在搬盘前预检自身是否挂有只读授权（避免先改盘再在行锁里 403 回滚）
    rel_condition = (
        or_(
            FsShareGrant.rel_path == rel,
            FsShareGrant.rel_path.like(f"{escaped}/%", escape="\\"),
        )
        if is_dir
        else FsShareGrant.rel_path == rel
    )
    readonly_rows = (
        await db.execute(
            select(FsShareGrant.rel_path)
            .where(
                FsShareGrant.space_id == space_id,
                rel_condition,
                FsShareGrant.permission != "write",
            )
            .limit(1)
        )
    ).all()
    if readonly_rows:
        raise HTTPException(
            status_code=403,
            detail=(
                "该目录下存在只读授权的子目录，整棵删除/移动会一并撤销这些授权；"
                "请先让空间所有者或管理员调整授权。"
            ),
        )


async def _assert_team_destination_writable(
    destination: str,
    user_info: Dict[str, Any],
    db: AsyncSession,
    *,
    is_dir: bool,
) -> None:
    """校验重命名/移动的目标落点在团队空间内可写且未撞上预配的只读收窄前缀。"""
    if is_fs_admin(user_info) or not is_team_fs_path(destination):
        return
    hit = split_team_path(destination, user_info)
    if hit and _team_space_acl_entry(user_info, hit[0]).get("owner"):
        return
    if team_path_permission(destination, user_info) != "write":
        raise HTTPException(
            status_code=403,
            detail="目标路径在团队空间内无写权限（存在预配的只读收窄或未授权）。",
        )
    if db is None:
        return
    dest_scope = await _resolve_team_grant_scope(db, destination, user_info)
    if not dest_scope or not dest_scope[1]:
        return
    try:
        my_uid = int(user_info.get("user_id") or user_info.get("id") or 0)
    except (TypeError, ValueError):
        my_uid = 0
    if my_uid and int(dest_scope[2]) == my_uid:
        return
    space_id, dest_rel, _owner_user_id = dest_scope
    escaped = dest_rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    # 同步检查目标路径自身（rel_path == dest_rel）及目录场景下的子路径（dest_rel/%）：
    # 防止把已授权给其他成员 write 的源条目搬到预配了 read 的目标位后借碰撞合并静默升权。
    path_cond = (
        or_(
            FsShareGrant.rel_path == dest_rel,
            FsShareGrant.rel_path.like(f"{escaped}/%", escape="\\"),
        )
        if is_dir
        else (FsShareGrant.rel_path == dest_rel)
    )
    readonly_descendant = (
        await db.execute(
            select(FsShareGrant.rel_path)
            .where(
                FsShareGrant.space_id == space_id,
                path_cond,
                FsShareGrant.permission != "write",
            )
            .limit(1)
        )
    ).first()
    if readonly_descendant:
        raise HTTPException(
            status_code=403,
            detail="目标路径或其子路径存在预配的只读授权，无法重命名或移动到该位置。",
        )


def _resolve_writable_dir_path(path: str, user_info: Dict[str, Any]) -> str:
    """解析目标容器目录的可写真实路径（upload / extract / move target_dir 专用）。

    必须经 realpath 完全解引用并校验真实目录可写：绝不允许工作区内的目录符号链接
    把写入/解压/移动重定向到安全根目录或其他用户目录之外（管理员同样必须落于 data 根内）。
    """
    _assert_not_team_versions_path(path)
    safe_path = assert_path_allowed(path, user_info)
    _assert_not_team_versions_path(safe_path)
    return assert_path_writable(safe_path, user_info)


def _resolve_writable_entry_path(path: str, user_info: Dict[str, Any]) -> str:
    """解析待删/改/移源条目的可写路径。admin 可操作 data 根内目录，普通用户仅限本人私有/团队可写目录。

    若源条目本身是符号链接（含悬空软链），只校验其所在父目录的写权限并返回链接本身路径，
    避免 `realpath` 解引用导致悬空软链报 404 或误删链接指向的目标。
    注意：不得用于校验 upload/extract/move 的目标容器目录（容器目录必须走 `_resolve_writable_dir_path`）。
    """
    raw_candidate = normalize_under_base(path, get_base_dir())
    if raw_candidate and os.path.islink(raw_candidate):
        parent_dir = os.path.dirname(raw_candidate)
        safe_parent = assert_path_allowed(parent_dir, user_info)
        _assert_not_team_versions_path(safe_parent)
        safe_parent = assert_path_writable(safe_parent, user_info)
        return os.path.normpath(os.path.join(safe_parent, os.path.basename(raw_candidate)))

    _assert_not_team_versions_path(path)
    safe_path = assert_path_allowed(path, user_info)
    _assert_not_team_versions_path(safe_path)
    return assert_path_writable(safe_path, user_info)


def _parse_trashed_entry_name(trashed_name: str) -> str:
    match = re.match(r"^\d+_[a-f0-9]{8}_(.+)$", trashed_name)
    if match:
        return match.group(1)
    return trashed_name


def _resolve_restore_target_path(restore_dir: str, original_name: str) -> str:
    target = os.path.normpath(os.path.join(restore_dir, original_name))
    if not os.path.lexists(target):
        return target
    for index in range(1, 100):
        candidate_name = truncate_filename_utf8(original_name, suffix=f"_restored{index}")
        candidate = os.path.normpath(os.path.join(restore_dir, candidate_name))
        if not os.path.lexists(candidate):
            return candidate
    raise HTTPException(status_code=409, detail="恢复失败：目标位置存在过多同名文件。")


def _trash_root_for(user_info: Dict[str, Any]) -> str:
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        raise HTTPException(status_code=403, detail="无法解析用户工作目录。")
    # 与 assert_path_allowed() 的返回值（realpath）保持同一口径，否则 data 根为软链时
    # 回收站保护与归属推断会双双失配。
    return os.path.normpath(os.path.join(os.path.realpath(private_root), TRASH_DIR_NAME))


def _trash_meta_path(trash_dir: str) -> str:
    return os.path.join(trash_dir, TRASH_META_FILENAME)


def _load_trash_meta(trash_dir: str) -> Dict[str, Dict[str, Any]]:
    meta_path = _trash_meta_path(trash_dir)
    if not os.path.isfile(meta_path):
        return {}
    try:
        with open(meta_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_trash_meta(trash_dir: str, meta: Dict[str, Dict[str, Any]]) -> bool:
    """写入回收站元数据，返回是否成功。

    必须把失败告诉调用方：团队子树删除时，这条记录里带着**从库里摘下来的授权行**
    （`share_grants`）。写失败却当成功继续删授权，`.trash_meta.json` 里就没有副本，
    `restore-entry` 再也插不回来 —— 磁盘满/目录不可写时会不可恢复地丢权限数据
    （review P0 复核）。
    """
    meta_path = _trash_meta_path(trash_dir)
    tmp_path = f"{meta_path}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        os.makedirs(trash_dir, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(meta, handle, ensure_ascii=False)
        os.replace(tmp_path, meta_path)
        return True
    except OSError:
        logger.warning("[fs] 回收站元数据写入失败: %s", meta_path, exc_info=True)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False


def _record_trash_meta(
    trash_dir: str,
    trashed_name: str,
    original_dir: str,
    original_name: str,
    *,
    extra: Optional[Dict[str, Any]] = None,
) -> bool:
    with _trash_meta_lock:
        meta = _load_trash_meta(trash_dir)
        record: Dict[str, Any] = {
            "original_dir": os.path.normpath(original_dir),
            "original_name": original_name,
            "deleted_at": time.time(),
        }
        if extra:
            record.update(extra)
        meta[trashed_name] = record
        return _save_trash_meta(trash_dir, meta)


def _peek_trash_meta(trash_dir: str, trashed_name: str) -> Optional[Dict[str, Any]]:
    """只读读取一条回收站元数据（不删除记录）。

    恢复流程必须「先 peek、搬文件成功后再 pop」：此前直接在搬文件前 pop，
    一旦 shutil.move 抛错（原目录暂不可写、跨设备、重名过多触发 409），
    记录已经落盘删除，该条目就永久失去原目录信息，重试只能回落到工作区根。
    """
    with _trash_meta_lock:
        record = _load_trash_meta(trash_dir).get(trashed_name)
    return record if isinstance(record, dict) else None


def _pop_trash_meta(trash_dir: str, trashed_name: str) -> Optional[Dict[str, Any]]:
    with _trash_meta_lock:
        meta = _load_trash_meta(trash_dir)
        record = meta.pop(trashed_name, None)
        if record is not None:
            _save_trash_meta(trash_dir, meta)
        return record if isinstance(record, dict) else None


def _clear_trash_meta(trash_dir: str) -> None:
    with _trash_meta_lock:
        meta_path = _trash_meta_path(trash_dir)
        try:
            if os.path.lexists(meta_path):
                os.remove(meta_path)
        except OSError:
            pass


def _assert_not_trash_root(path: str, user_info: Dict[str, Any]) -> str:
    raw_candidate = normalize_under_base(path, get_base_dir())
    if raw_candidate and os.path.islink(raw_candidate):
        parent_dir = os.path.dirname(raw_candidate)
        safe_parent = assert_path_allowed(parent_dir, user_info)
        safe_path = os.path.normpath(os.path.join(safe_parent, os.path.basename(raw_candidate)))
    else:
        safe_path = assert_path_allowed(path, user_info)
    norm_safe = os.path.normpath(safe_path)
    if norm_safe.casefold() == _trash_root_for(user_info).casefold():
        raise HTTPException(status_code=400, detail="回收站目录不可重命名或删除。")
    owner_root = _resolve_owner_workspace_root(norm_safe)
    if (
        owner_root
        and norm_safe.casefold()
        == os.path.normpath(os.path.join(owner_root, TRASH_DIR_NAME)).casefold()
    ):
        raise HTTPException(status_code=400, detail="回收站目录不可重命名或删除。")
    return safe_path


def _is_protected_root_entry(norm_path: str, user_info: Dict[str, Any]) -> bool:
    """判断路径是否为系统根目录、用户工作区根目录或根级系统保留目录。

    只拦截根级结构，不误伤用户在项目子目录下自建的同名 `docs`/`uploads` 等目录。
    """
    norm_base = canonical_fs_path(get_base_dir())
    # agent_workspaces 自身也可能是挂载软链：用 realpath 口径，和 _resolve_owner_workspace_root 一致，
    # 否则「任意用户工作区根不可删改」这一层会整体失效。
    workspaces_root = _workspaces_root_realpath()
    # 与 is_public_fs_path 同源（含被展示层去重隐藏的 data/skills 占位），保护范围不能比判定窄。
    public_roots = {os.path.normpath(root) for root in get_public_path_prefixes(norm_base)}

    if norm_path in {norm_base, workspaces_root} or norm_path in public_roots:
        return True

    parent = os.path.dirname(norm_path)
    # 任意用户的私有工作区根目录（agent_workspaces/<user_key>）本身不可删改
    if parent == workspaces_root:
        return True
    # 团队根 `<data>/team` 本身不可删改：它是所有空间目录的容器，删掉/改名等于把全部
    # 团队空间连同授权一起搬走（授权里的 slug 全部失配）。团队根只能由空间管理侧维护。
    if norm_path == canonical_fs_path(get_team_root()):
        return True
    # 团队空间根（`<data>/team/<slug>`）本身不可删改：它是 slug 与所有授权的锚点，
    # 且删除会把它自己挪进自己的 `.trash`（必然失败），只能由空间管理侧处理停用。
    if parent == canonical_fs_path(get_team_root()):
        return True
    # 团队空间的历史副本目录 `.versions` 不可删改：它是覆盖写的唯一回滚来源，
    # 允许删除/重命名等于把回滚能力一起删掉（且模型完全可能"清理目录"时顺手删它）。
    from app.utils.fs_versions import is_versions_path

    # 只保护**目录**：误建成同名普通文件或软链时必须允许删除，
    # 否则该空间的覆盖写会永久 500 且谁都没法清理。
    if is_versions_path(norm_path) and os.path.isdir(norm_path) and not os.path.islink(norm_path):
        return True

    private_root = get_user_private_workspace_root(user_info)
    norm_private = os.path.normpath(private_root) if private_root else None
    if norm_private and norm_path == norm_private:
        return True

    # 根级系统保留目录不可删改：本人/他人工作区根的直接子级，以及平台 data 根的直接子级
    # （data 根下的 docs / skills 已由 public_roots 覆盖，这里补上 uploads / sessions / sandbox，
    #  它们在 data 根下是平台级目录，与前端 WORKSPACE_ROOT_PROTECTED_NAMES 保持同一口径）
    basename = os.path.basename(norm_path)
    if basename.casefold() in {name.casefold() for name in USER_WORKSPACE_RESERVED_DIR_NAMES}:
        if (
            (norm_private and parent == norm_private)
            or parent == norm_base
            or os.path.dirname(parent) == workspaces_root
        ):
            return True
    return False


def _assert_mutable_entry_path(path: str, user_info: Dict[str, Any]) -> str:
    """校验待重命名/删除/移动路径：先保留回收站根专属提示，再拦截回收站子树与系统保留目录。"""
    _assert_not_trash_root(path, user_info)
    source = _resolve_writable_entry_path(path, user_info)
    norm_source = os.path.normpath(source)
    if _is_any_trash_path(norm_source, user_info):
        raise HTTPException(status_code=400, detail="回收站内的条目不支持重命名、移动或普通删除，请使用恢复或彻底删除。")
    if _is_protected_root_entry(norm_source, user_info):
        raise HTTPException(status_code=400, detail="系统保留目录或工作区根目录不可重命名或删除。")
    return source


def _assert_not_trash_internal_entry(norm_safe: str, trash_root: str) -> None:
    """拦截对回收站内部元数据与归档目录（`.trash_meta.json` / `.versions_archive` 等）的还原/清除。"""
    try:
        rel = os.path.relpath(norm_safe, trash_root)
    except ValueError:
        return
    parts = [part for part in rel.split(os.sep) if part not in ("", ".")]
    if any(_is_always_hidden_dot_name(part) for part in parts):
        raise HTTPException(
            status_code=403,
            detail="回收站内部元数据与版本归档目录不允许直接还原或删除。",
        )


def _resolve_trash_entry_context(path: str, user_info: Dict[str, Any]) -> tuple[str, str, str]:
    """校验回收站条目路径，返回 (条目绝对路径, 归属工作区根目录, 归属回收站根目录)。"""
    raw_candidate = normalize_under_base(path, get_base_dir())
    if raw_candidate and os.path.islink(raw_candidate):
        safe_parent = assert_path_allowed(os.path.dirname(raw_candidate), user_info)
        safe_path = os.path.normpath(os.path.join(safe_parent, os.path.basename(raw_candidate)))
    else:
        safe_path = assert_path_allowed(path, user_info)
    norm_safe = os.path.normpath(safe_path)
    # 软链（含悬空或指向外部的软链）必须按其所在父目录判断所属回收站，绝不跟随软链目标。
    owner_probe = _logical_entry_target(norm_safe)
    # 团队空间：条目落进**空间自己的** `.trash`，还原 / 清空只放给所有者与管理员。
    # 这一步必须在「个人 .trash」判断之前：团队路径不归任何人的私有工作区。
    if is_team_fs_path(owner_probe):
        team_ctx = _team_trash_context(owner_probe, user_info)
        if team_ctx:
            slug, entry_acl = team_ctx
            space_dir = os.path.join(get_team_root(), slug)
            trash_root = os.path.normpath(os.path.join(space_dir, TRASH_DIR_NAME))
            # 只接受回收站内（含回收站根）的路径：否则所有者可以借 purge 直接永久
            # 删除空间里的正常文件、借 restore 把任意条目"挪"到空间根，绕开回收站。
            if norm_safe != trash_root and not norm_safe.startswith(trash_root + os.sep):
                raise HTTPException(status_code=403, detail="只能操作回收站内的文件或文件夹。")
            # 成员删错了要请管理员还原：授权快照里的写权限不覆盖回收站的操作权。
            if not (entry_acl.get("owner") or is_fs_admin(user_info)):
                raise HTTPException(status_code=403, detail="团队回收站只有空间所有者或平台管理员可以操作。")
            if norm_safe == trash_root:
                raise HTTPException(status_code=400, detail="不能对回收站目录本身执行该操作。")
            _assert_not_trash_internal_entry(norm_safe, trash_root)
            return norm_safe, os.path.normpath(space_dir), trash_root

    if _is_trash_path(owner_probe, user_info):
        private_root = get_user_private_workspace_root(user_info)
        if not private_root:
            raise HTTPException(status_code=403, detail="无法解析用户工作目录。")
        trash_root = _trash_root_for(user_info)
        if norm_safe == trash_root:
            raise HTTPException(status_code=400, detail="不能对回收站目录本身执行该操作。")
        _assert_not_trash_internal_entry(norm_safe, trash_root)
        return norm_safe, os.path.normpath(os.path.realpath(private_root)), trash_root

    # 管理员可操作其他用户工作区回收站内的条目，还原也落回原用户工作区
    if is_fs_admin(user_info):
        owner_root = _resolve_owner_workspace_root(owner_probe)
        if owner_root:
            owner_trash = os.path.normpath(os.path.join(owner_root, TRASH_DIR_NAME))
            if norm_safe == owner_trash:
                raise HTTPException(status_code=400, detail="不能对回收站目录本身执行该操作。")
            if norm_safe.startswith(owner_trash + os.sep):
                _assert_not_trash_internal_entry(norm_safe, owner_trash)
                return norm_safe, owner_root, owner_trash

    raise HTTPException(status_code=403, detail="只能操作回收站内的文件或文件夹。")


def _assert_trash_entry_path(path: str, user_info: Dict[str, Any]) -> str:
    source, _, _ = _resolve_trash_entry_context(path, user_info)
    return source


def _team_trash_dir_for(user_info: Dict[str, Any], source_path: Optional[str]) -> Optional[str]:
    """团队条目删除时落进**空间自己的** `.trash`，绝不落个人回收站。"""
    if not source_path:
        return None
    owner_probe = _logical_entry_target(source_path)
    if not is_team_fs_path(owner_probe):
        return None
    team_ctx = _team_trash_context(owner_probe, user_info)
    if not team_ctx:
        raise HTTPException(status_code=403, detail="无权在该团队空间内删除文件。")
    slug, _ = team_ctx
    trash = os.path.join(get_team_root(), slug, TRASH_DIR_NAME)
    try:
        os.makedirs(trash, mode=0o770, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"创建团队回收站失败: {exc}") from exc
    return os.path.normpath(trash)


def _trash_dir_for(user_info: Dict[str, Any], source_path: Optional[str] = None) -> str:
    """定位删除时应落入的回收站目录：团队条目落空间回收站，管理员删他人文件落原用户回收站。"""
    team_trash = _team_trash_dir_for(user_info, source_path)
    if team_trash:
        return team_trash
    if source_path and is_fs_admin(user_info):
        owner_root = _resolve_owner_workspace_root(_logical_entry_target(source_path))
        if owner_root:
            trash = os.path.normpath(os.path.join(owner_root, TRASH_DIR_NAME))
            os.makedirs(trash, exist_ok=True)
            return trash
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        raise HTTPException(status_code=403, detail="无法解析用户工作目录。")
    trash = os.path.join(os.path.realpath(private_root), TRASH_DIR_NAME)
    os.makedirs(trash, exist_ok=True)
    return trash


def _resolve_trash_dir_to_empty(path: Optional[str], user_info: Dict[str, Any]) -> str:
    """定位「清空回收站」的目标目录。

    `delete-entry` 已支持 admin 把他人文件落回原用户 `.trash`、`restore-entry` 支持 admin
    还原他人回收站条目；清空也必须按归属定位，否则管理员在他人回收站视图点「清空回收站」
    实际清掉的是自己的回收站，而他人文件原封不动。
    """
    if not path:
        return _trash_dir_for(user_info)
    safe_path = assert_path_allowed(path, user_info)
    norm_safe = os.path.normpath(safe_path)
    # 团队空间：清空的是**空间自己的** `.trash`，同样只放给所有者与管理员。
    # 必须限定在回收站内：`_empty_trash_sync` 会把目标目录下的非点号条目全部删掉，
    # 若接受空间根本身，一次「清空回收站」就会清空整个团队空间。
    if is_team_fs_path(norm_safe):
        team_ctx = _team_trash_context(norm_safe, user_info)
        if team_ctx:
            slug, entry_acl = team_ctx
            trash_root = os.path.normpath(os.path.join(get_team_root(), slug, TRASH_DIR_NAME))
            if norm_safe != trash_root and not norm_safe.startswith(trash_root + os.sep):
                raise HTTPException(status_code=403, detail="只能清空有权访问的回收站目录。")
            if not (entry_acl.get("owner") or is_fs_admin(user_info)):
                raise HTTPException(status_code=403, detail="团队回收站只有空间所有者或平台管理员可以操作。")
            return trash_root

    if _is_trash_path(norm_safe, user_info):
        return _trash_root_for(user_info)
    if is_fs_admin(user_info):
        owner_root = _resolve_owner_workspace_root(norm_safe)
        if owner_root:
            owner_trash = os.path.normpath(os.path.join(owner_root, TRASH_DIR_NAME))
            if norm_safe == owner_trash or norm_safe.startswith(owner_trash + os.sep):
                return owner_trash
    raise HTTPException(status_code=403, detail="只能清空有权访问的回收站目录。")


class FileRenameRequest(BaseModel):
    path: Optional[str] = Field(None, description="待重命名项绝对路径（与 ref 二选一）")
    ref: Optional[str] = Field(None, description="待重命名项资源标识，优先于 path")
    new_name: str = Field(..., description="新名称（不含路径）")


class FileDeleteRequest(BaseModel):
    # 同时用于 delete-entry / restore-entry / purge-entry（后两者只操作回收站内的条目）
    path: Optional[str] = Field(None, description="待操作项绝对路径（与 ref 二选一）")
    ref: Optional[str] = Field(None, description="待操作项资源标识，优先于 path")


class FileRenameResponse(BaseModel):
    path: str
    name: str
    is_dir: bool
    mtime: float


class FileDeleteResponse(BaseModel):
    path: str
    trashed_path: str


class FileUploadResponse(BaseModel):
    path: str
    # 用户选择的原始文件名
    name: str
    # 实际落盘名（默认等于 name，仅在重名时追加短后缀）：UI 据此解释「为什么名字变了」
    stored_name: Optional[str] = None
    size: int
    mtime: float


async def _resolve_team_grant_scope(
    db: AsyncSession,
    path: str,
    user_info: Dict[str, Any],
) -> Optional[tuple[str, str, int]]:
    """把团队空间内的路径解析成 `(space_id, rel_path, owner_user_id)`。

    - 符号链接条目一律返回 None：软链本身不拥有也不应联动任何团队空间 DB 授权，
      避免私有工作区内的恶意软链指向团队目录时跨空间篡改/删除团队授权（review round2 C1）。
    - 非团队路径返回 None。优先走 `split_team_path`（快照里 slug → space_id）；
      仅平台管理员在没有快照时才按磁盘目录名反查 `FsShareSpace.slug` 兜底。
    """
    if not path or os.path.islink(path) or not is_team_fs_path(path):
        return None
    hit = split_team_path(path, user_info)
    if hit:
        space_id, rel = hit
    else:
        if not is_fs_admin(user_info):
            return None
        relative = os.path.relpath(canonical_fs_path(path), canonical_fs_path(get_team_root()))
        parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
        if not parts or parts[0] == "..":
            return None
        slug, rel = parts[0], "/".join(parts[1:])
        space_id = (
            await db.execute(select(FsShareSpace.id).where(FsShareSpace.slug == slug))
        ).scalar_one_or_none()
        if not space_id:
            return None
    owner_user_id = (
        await db.execute(
            select(FsShareSpace.owner_user_id).where(FsShareSpace.id == space_id)
        )
    ).scalar_one_or_none()
    return str(space_id), rel, int(owner_user_id or 0)


async def _invalidate_team_grant_caches(
    affected_user_ids: set[int],
    changed_count: int,
    has_non_user: bool,
    owner_user_id: int = 0,
) -> None:
    """按实际变更的授权目标精准失效 ACL 快照。

    - 未触动任何授权行时直接跳过，避免热路径广播失效；
    - 涉及部门/角色（非 TARGET_USER）授权时必须推高全局版本号（`invalidate_acl_snapshot`），
      否则这些部门/角色成员的缓存不会失效；
    - 仅涉及指定个人用户时，只需失效这些用户键（`invalidate_user_acl_snapshots`）。
    """
    if changed_count <= 0:
        return
    uids = {int(uid) for uid in affected_user_ids if int(uid) > 0}
    if owner_user_id and int(owner_user_id) > 0:
        uids.add(int(owner_user_id))
    if has_non_user:
        await invalidate_acl_snapshot(uids or None)
    elif uids:
        await invalidate_user_acl_snapshots(uids)


async def _migrate_team_grants_for_path_change(
    db: AsyncSession,
    space_id: str,
    old_rel: str,
    new_rel: str,
    *,
    allow_readonly_change: bool = True,
) -> tuple[set[int], int, bool]:
    """路径变更（重命名 / 空间内移动）后同步迁移该子树的授权 `rel_path`。

    同一事务，失败由调用方回滚文件系统操作。返回
    `(affected_user_ids, changed_count, has_non_user)` 供调用方精准清缓存。

    - 在空间行锁（`FOR UPDATE`）下加载待迁授权，逐条校验目标 `rel_path` 长度不超 512；
    - 若目标路径上已存在同一 `(space_id, target_rel, target_type, target_id)` 的预配授权，
      按 `max_permission` 合并权限并删掉旧行，避免唯一键碰撞导致 `IntegrityError` 500。
    """
    await db.execute(
        select(FsShareSpace.id).where(FsShareSpace.id == space_id).with_for_update()
    )
    escaped = (
        old_rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    subtree_condition = or_(
        FsShareGrant.rel_path == old_rel,
        FsShareGrant.rel_path.like(f"{escaped}/%", escape="\\"),
    )
    old_rows = (
        await db.execute(
            select(FsShareGrant).where(
                FsShareGrant.space_id == space_id,
                subtree_condition,
            )
        )
    ).scalars().all()
    if not old_rows:
        return set(), 0, False

    # 在空间行锁内复验只读授权：防止磁盘搬移窗口内管理员新落库的只读收窄被非所有者绕过。
    if not allow_readonly_change and any(row.permission != "write" for row in old_rows):
        raise HTTPException(
            status_code=403,
            detail="该目录或其子目录存在只读授权，无法完成改名或移动；请先联系空间所有者或管理员调整授权。",
        )

    planned: list[tuple[FsShareGrant, str]] = []
    for row in old_rows:
        target_rel = f"{new_rel}{row.rel_path[len(old_rel):]}"
        if len(target_rel) > MAX_REL_PATH_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"目标路径过长，超出目录授权路径上限（{MAX_REL_PATH_LENGTH} 字符），无法同步授权。",
            )
        planned.append((row, target_rel))

    target_rels = {target_rel for _, target_rel in planned}
    existing_rows = (
        await db.execute(
            select(FsShareGrant).where(
                FsShareGrant.space_id == space_id,
                FsShareGrant.rel_path.in_(target_rels),
            )
        )
    ).scalars().all()
    # MySQL 默认 _ci 唯一索引对 rel_path 大小写不敏感：同时按精确与 casefold 建立碰撞映射，
    # 且先删除合并的旧行并 flush，再更新保留行的 rel_path，避免 1062 Duplicate entry。
    existing_exact_map = {
        (row.rel_path, row.target_type, int(row.target_id)): row
        for row in existing_rows
    }
    existing_ci_map = {
        (row.rel_path.casefold(), row.target_type, int(row.target_id)): row
        for row in existing_rows
    }

    affected_user_ids: set[int] = set()
    has_non_user = False
    to_update: list[tuple[FsShareGrant, str]] = []
    deleted_any = False
    for row, target_rel in planned:
        if row.target_type == TARGET_USER:
            affected_user_ids.add(int(row.target_id))
        else:
            has_non_user = True
        conflict = existing_exact_map.get(
            (target_rel, row.target_type, int(row.target_id))
        ) or existing_ci_map.get(
            (target_rel.casefold(), row.target_type, int(row.target_id))
        )
        if conflict is not None and conflict.id != row.id:
            if not allow_readonly_change and conflict.permission != "write" and row.permission == "write":
                raise HTTPException(
                    status_code=403,
                    detail="目标路径存在只读授权约束，无法通过改名或移动覆盖权限；请联系空间所有者或管理员。",
                )
            merged_perm = max_permission(row.permission, conflict.permission) or conflict.permission
            conflict.permission = merged_perm
            conflict.include_children = bool(row.include_children or conflict.include_children)
            await db.delete(row)
            deleted_any = True
        else:
            to_update.append((row, target_rel))

    if deleted_any:
        await db.flush()
    for row, target_rel in to_update:
        row.rel_path = target_rel
    await db.flush()
    return affected_user_ids, len(old_rows), has_non_user


async def _restore_parked_grants(
    db: AsyncSession,
    space_id: str,
    old_rel: str,
    new_rel: str,
    parked: Any,
) -> tuple[set[int], int, bool]:
    """把随条目一起删除的目录级授权按**新路径**重新插回（restore 共用）。

    在空间行锁（`FOR UPDATE`）下与 `PUT /grants` 串行，返回
    `(affected_user_ids, changed_count, has_non_user)`。
    """
    if not parked or not space_id:
        return set(), 0, False
    from app.models.department import DEPARTMENT_STATUS_ENABLED, Department
    from app.models.fs_share import PERMISSIONS, TARGET_DEPT, TARGET_ROLE, TARGET_TYPES
    from app.models.permission import Role
    from app.models.user import USER_STATUS_ENABLED, User

    await db.execute(
        select(FsShareSpace.id).where(FsShareSpace.id == space_id).with_for_update()
    )
    old_prefix = str(old_rel or "").strip("/")
    new_prefix = str(new_rel or "").strip("/")
    # 先校验格式并批量查库确认目标对象仍存在且处于启用状态：
    # 防止删用户/部门/角色后再从回收站还原目录时复活悬挂授权，破坏「防 ID 复用越权」不变量。
    candidates: list[tuple[str, str, int, str, bool, Any]] = []
    by_type: dict[str, set[int]] = {TARGET_USER: set(), TARGET_DEPT: set(), TARGET_ROLE: set()}
    for item in parked:
        if not isinstance(item, dict):
            continue
        rel = str(item.get("rel_path") or "").strip("/")
        if old_prefix:
            if rel == old_prefix:
                target_rel = new_prefix
            elif rel.startswith(old_prefix + "/"):
                target_rel = f"{new_prefix}{rel[len(old_prefix):]}"
            else:
                continue
        else:
            # 授权就挂在被删条目本身（旧前缀为空）时不可能是「子树」形态，直接跳过
            continue
        if len(target_rel) > MAX_REL_PATH_LENGTH:
            raise ValueError(
                f"恢复后的目录授权路径超出上限（{MAX_REL_PATH_LENGTH} 字符）: {target_rel}"
            )
        target_type = str(item.get("target_type") or "")
        permission = str(item.get("permission") or "")
        if target_type not in TARGET_TYPES or permission not in PERMISSIONS:
            continue
        try:
            target_id = int(item.get("target_id") or 0)
        except (TypeError, ValueError):
            continue
        if target_id <= 0:
            continue
        candidates.append(
            (target_rel, target_type, target_id, permission, bool(item.get("include_children")), item.get("created_by"))
        )
        by_type[target_type].add(target_id)

    if not candidates:
        return set(), 0, False

    active_users: set[int] = set()
    if by_type[TARGET_USER]:
        rows = (
            await db.execute(
                select(User.id).where(
                    User.id.in_(list(by_type[TARGET_USER])),
                    User.status == USER_STATUS_ENABLED,
                )
            )
        ).scalars().all()
        active_users = {int(uid) for uid in rows}

    active_depts: set[int] = set()
    if by_type[TARGET_DEPT]:
        rows = (
            await db.execute(
                select(Department.id).where(
                    Department.id.in_(list(by_type[TARGET_DEPT])),
                    Department.status == DEPARTMENT_STATUS_ENABLED,
                )
            )
        ).scalars().all()
        active_depts = {int(did) for did in rows}

    active_roles: set[int] = set()
    if by_type[TARGET_ROLE]:
        rows = (
            await db.execute(select(Role.id).where(Role.id.in_(list(by_type[TARGET_ROLE]))))
        ).scalars().all()
        active_roles = {int(rid) for rid in rows}

    affected: set[int] = set()
    changed_count = 0
    has_non_user = False
    for target_rel, target_type, target_id, permission, include_children, created_by in candidates:
        if target_type == TARGET_USER and target_id not in active_users:
            continue
        if target_type == TARGET_DEPT and target_id not in active_depts:
            continue
        if target_type == TARGET_ROLE and target_id not in active_roles:
            continue
        exists = (
            await db.execute(
                select(FsShareGrant.id).where(
                    FsShareGrant.space_id == space_id,
                    FsShareGrant.rel_path == target_rel,
                    FsShareGrant.target_type == target_type,
                    FsShareGrant.target_id == target_id,
                )
            )
        ).scalar_one_or_none()
        if exists:
            continue
        db.add(
            FsShareGrant(
                space_id=space_id,
                rel_path=target_rel,
                target_type=target_type,
                target_id=target_id,
                permission=permission,
                include_children=include_children,
                created_by=created_by,
            )
        )
        changed_count += 1
        if target_type == TARGET_USER:
            affected.add(target_id)
        else:
            has_non_user = True
    if changed_count > 0:
        await db.flush()
    return affected, changed_count, has_non_user


@router.post(
    "/rename-entry",
    response_model=StandardResponse[FileRenameResponse],
    summary="重命名工作空间文件或文件夹",
)
async def rename_fs_entry(
    body: FileRenameRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    source_input = await _require_target_path(body.ref, body.path, user_info, db)
    source = _assert_mutable_entry_path(source_input, user_info)
    if not os.path.lexists(source):
        raise HTTPException(status_code=404, detail="文件或目录不存在。")
    new_name = _validate_new_entry_basename(body.new_name)
    target = os.path.normpath(os.path.join(os.path.dirname(source), new_name))
    if os.path.lexists(target):
        raise HTTPException(status_code=409, detail="目标名称已存在。")
    # 团队目录里不能把条目改名为保留名（`.trash` / `.versions`）
    _assert_not_reserved_team_entry_name(os.path.dirname(source), new_name)
    _assert_not_team_versions_path(target)
    # 私有工作区根的沙箱内部目录名不能经「改名」造出来：建完即隐身，用户既看不到也删不掉。
    if (
        new_name in HIDDEN_PRIVATE_ROOT_DIR_NAMES
        and _is_user_workspace_root_dir(os.path.dirname(source))
    ):
        raise HTTPException(
            status_code=400,
            detail=f"「{new_name}」是沙箱内部保留目录名，创建后无法在文件浏览器中展示，请更换名称。",
        )

    is_symlink_entry = os.path.islink(source)
    is_dir_entry = os.path.isdir(source) and not is_symlink_entry
    # 改名之前取授权范围：软链不参与任何 DB 授权迁移或历史版本迁移。
    team_scope = None if is_symlink_entry else await _resolve_team_grant_scope(db, source, user_info)
    await _assert_team_entry_mutable(source, user_info, db, is_dir=is_dir_entry)
    await _assert_team_destination_writable(target, user_info, db, is_dir=is_dir_entry)

    try:
        # 写锁内完成排他落位与历史副本迁移；历史迁移失败时 helper 会回退条目移动。
        moved_versions = await run_in_threadpool(
            _move_entry_with_versions_sync,
            source,
            os.path.dirname(source),
            new_name,
            is_dir=is_dir_entry,
            is_symlink=is_symlink_entry,
        )
        stat = os.lstat(target) if os.path.islink(target) else os.stat(target)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="目标名称已存在。") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"重命名失败: {exc}") from exc

    if team_scope:
        space_id, old_rel, owner_user_id = team_scope
        parent_rel = old_rel.rsplit("/", 1)[0] if "/" in old_rel else ""
        new_rel = f"{parent_rel}/{new_name}" if parent_rel else new_name
        try:
            my_uid = int(user_info.get("user_id") or user_info.get("id") or 0)
        except (TypeError, ValueError):
            my_uid = 0
        allow_readonly_change = is_fs_admin(user_info) or (
            bool(my_uid) and int(owner_user_id) == my_uid
        )
        if old_rel:
            try:
                affected, changed_count, has_non_user = await _migrate_team_grants_for_path_change(
                    db,
                    space_id,
                    old_rel,
                    new_rel,
                    allow_readonly_change=allow_readonly_change,
                )
                await db.commit()
            except Exception as exc:
                # 授权迁移失败就把文件系统改名回退：留着「新目录名 + 旧授权路径」比
                # 直接失败更糟——成员看不到任何报错，只是突然失去访问。
                await db.rollback()
                await run_in_threadpool(
                    _revert_entry_move_sync,
                    target,
                    os.path.dirname(source),
                    os.path.basename(source),
                    moved_versions,
                    is_dir=is_dir_entry,
                )
                if isinstance(exc, HTTPException):
                    raise
                raise HTTPException(
                    status_code=500,
                    detail=f"重命名失败：目录授权路径同步失败，已回退本次改名: {exc}",
                ) from exc
            await _invalidate_team_grant_caches(
                affected, changed_count, has_non_user, owner_user_id
            )

    return StandardResponse(
        data=FileRenameResponse(
            path=target,
            name=new_name,
            is_dir=os.path.isdir(target) and not os.path.islink(target),
            mtime=stat.st_mtime,
        )
    )


def _remove_path_sync(path: str) -> None:
    if os.path.islink(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def _move_entry_exclusive_sync(src: str, dest_dir: str, basename: str) -> str:
    """把条目移入目标目录，且绝不覆盖同名条目、不暴露 0 字节空文件窗口。

    - 目录：先 `lexists` 复检再 `os.rename`（跨设备 EXDEV 时 `copytree(dirs_exist_ok=False)` + `rmtree`）；
    - 符号链接：用 `os.symlink(readlink(src), target)` 原子排他落位，再 `os.unlink(src)`；
    - 普通文件：优先同卷 `os.link(src, target)` + `os.unlink(src)`（内核原子排他且无 0 字节窗口）；
      跨卷 `EXDEV` 时先复制到目标目录隐藏临时文件再 `os.link` 原子发布；仅当底层文件系统
      不支持硬链时回退 `O_CREAT|O_EXCL` 占位 + `os.replace`。
    """
    target = os.path.normpath(os.path.join(dest_dir, basename))
    is_symlink = os.path.islink(src)
    is_real_dir = os.path.isdir(src) and not is_symlink
    if is_real_dir:
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, "destination exists", target)
        try:
            os.rename(src, target)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            shutil.copytree(src, target, symlinks=True, dirs_exist_ok=False)
            shutil.rmtree(src)
        return target

    if is_symlink:
        link_dest = os.readlink(src)
        os.symlink(link_dest, target)
        try:
            os.unlink(src)
        except OSError:
            try:
                os.unlink(target)
            except OSError:
                pass
            raise
        return target

    hardlink_unsupported_errnos = (
        errno.EPERM,
        errno.EOPNOTSUPP,
        getattr(errno, "ENOTSUP", 45),
        errno.EMLINK,
        errno.ENOSYS,
    )

    def _publish_cross_device_file() -> None:
        # 使用固定短长度隐藏临时名，避免 240~255 字节合法文件名跨卷搬移触发 ENAMETOOLONG
        tmp_path = os.path.join(dest_dir, f".mvtmp-{uuid.uuid4().hex}")
        try:
            shutil.copy2(src, tmp_path)
            try:
                os.link(tmp_path, target)
            except OSError as link_exc:
                if link_exc.errno == errno.EEXIST:
                    raise FileExistsError(errno.EEXIST, "destination exists", target) from link_exc
                if link_exc.errno not in hardlink_unsupported_errnos:
                    raise
                placeholder_fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(placeholder_fd)
                try:
                    os.replace(tmp_path, target)
                except OSError:
                    try:
                        os.remove(target)
                    except OSError:
                        pass
                    raise
            else:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            try:
                os.unlink(src)
            except OSError:
                try:
                    os.unlink(target)
                except OSError:
                    pass
                raise
        finally:
            if os.path.lexists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    try:
        os.link(src, target)
    except OSError as exc:
        if exc.errno == errno.EEXIST:
            raise FileExistsError(errno.EEXIST, "destination exists", target) from exc
        if exc.errno == errno.EXDEV:
            _publish_cross_device_file()
            return target
        if exc.errno not in hardlink_unsupported_errnos:
            raise
        # 少数不支持硬链的文件系统回退 O_CREAT|O_EXCL 占位 + os.replace
        placeholder_fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(placeholder_fd)
        try:
            os.replace(src, target)
        except OSError as rep_exc:
            try:
                os.remove(target)
            except OSError:
                pass
            if rep_exc.errno == errno.EXDEV:
                _publish_cross_device_file()
                return target
            raise
        return target

    try:
        os.unlink(src)
    except OSError:
        try:
            os.unlink(target)
        except OSError:
            pass
        raise
    return target


@contextmanager
def _team_entry_locked(paths: List[str], *, is_dir: bool):
    """为团队条目的文件系统操作加写锁；非团队路径不加锁。"""
    from app.utils.team_write_guard import (
        TeamWriteLockError,
        team_all_files_write_lock,
        team_files_write_lock,
    )

    relevant = [path for path in paths if path]
    if not relevant or not any(is_team_fs_path(path) for path in relevant):
        with nullcontext():
            yield
        return
    try:
        lock_ctx = (
            team_all_files_write_lock()
            if is_dir
            else team_files_write_lock(relevant)
        )
        with lock_ctx:
            yield
    except TeamWriteLockError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"团队空间写锁不可用，已中止本次操作: {exc}",
        ) from exc


@asynccontextmanager
async def _team_entry_locked_async(paths: List[str], *, is_dir: bool):
    """异步版本的结构写锁；仅团队路径加锁，锁不可用时返回 503。"""
    from app.utils.team_write_guard import (
        TeamWriteLockError,
        team_all_files_write_lock_async,
        team_files_write_lock_async,
    )

    relevant = [path for path in paths if path]
    if not relevant or not any(is_team_fs_path(path) for path in relevant):
        yield
        return
    try:
        lock_ctx = (
            team_all_files_write_lock_async()
            if is_dir
            else team_files_write_lock_async(relevant)
        )
        async with lock_ctx:
            yield
    except TeamWriteLockError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"团队空间写锁不可用，已中止本次操作: {exc}",
        ) from exc


def _move_entry_with_versions_sync(
    source: str,
    target_dir: str,
    new_name: str,
    *,
    is_dir: bool,
    is_symlink: bool,
) -> list[tuple[str, str]]:
    """在写锁内完成「移动条目 + 迁移团队历史副本」；历史迁移失败时回退条目移动。"""
    from app.utils.fs_versions import relocate_team_versions

    target = os.path.normpath(os.path.join(target_dir, new_name))
    with _team_entry_locked([source, target], is_dir=is_dir):
        _move_entry_exclusive_sync(source, target_dir, new_name)
        if is_symlink:
            return []
        try:
            return relocate_team_versions(source, target, is_dir=is_dir)
        except OSError:
            try:
                _move_entry_exclusive_sync(
                    target, os.path.dirname(source), os.path.basename(source)
                )
            except OSError:
                logger.warning(
                    "[fs] 历史副本迁移失败后的条目回退也失败，请人工处理: %s -> %s",
                    target,
                    source,
                    exc_info=True,
                )
            raise


def _revert_entry_move_sync(
    target: str,
    original_dir: str,
    original_name: str,
    moved_versions: list[tuple[str, str]],
    *,
    is_dir: bool,
) -> None:
    """授权迁移失败后的回退：在写锁内把条目与历史副本搬回原位（best-effort）。"""
    from app.utils.fs_versions import rollback_relocated_versions

    source = os.path.normpath(os.path.join(original_dir, original_name))
    try:
        with _team_entry_locked([target, source], is_dir=is_dir):
            _move_entry_exclusive_sync(target, original_dir, original_name)
            if moved_versions:
                rollback_relocated_versions(moved_versions)
    except Exception:  # noqa: BLE001 - 回退失败不能掩盖原始异常
        logger.warning(
            "[fs] 改名/移动回退失败，请人工处理: %s -> %s",
            target,
            source,
            exc_info=True,
        )


def _trash_entry_with_versions_sync(
    source: str,
    trash_dir: str,
    trashed_name: str,
    *,
    is_dir: bool,
    is_symlink: bool,
) -> bool:
    """在写锁内把条目隔离历史副本并移入回收站；失败时回退历史隔离。"""
    from app.utils.fs_versions import (
        archive_versions_for_trash,
        restore_versions_from_trash,
    )

    target = os.path.normpath(os.path.join(trash_dir, trashed_name))
    original_name = os.path.basename(source)
    with _team_entry_locked([source, target], is_dir=is_dir):
        archived = False
        if not is_symlink:
            archived = archive_versions_for_trash(
                source,
                trash_dir,
                trashed_name,
                is_dir=is_dir,
            )
        try:
            shutil.move(source, target)
        except OSError:
            if archived:
                try:
                    restore_versions_from_trash(
                        trash_dir,
                        trashed_name,
                        source,
                        is_dir=is_dir,
                        original_name=original_name,
                    )
                except OSError:
                    logger.error(
                        "[fs] 删除失败后历史副本回迁失败，请人工处理: %s",
                        source,
                        exc_info=True,
                    )
            raise
        return archived


def _rollback_trashed_entry_sync(
    trashed_path: str,
    source: str,
    trash_dir: str,
    trashed_name: str,
    *,
    is_dir: bool,
    archived_versions: bool,
) -> None:
    """数据库失败后的删除回滚：在写锁内把条目与历史副本搬回原位（best-effort）。"""
    from app.utils.fs_versions import restore_versions_from_trash

    try:
        with _team_entry_locked([source, trashed_path], is_dir=is_dir):
            try:
                shutil.move(trashed_path, source)
            except OSError:
                logger.error(
                    "[fs] 删除回滚条目失败，请人工处理: %s -> %s",
                    trashed_path,
                    source,
                    exc_info=True,
                )
            if archived_versions:
                try:
                    restore_versions_from_trash(
                        trash_dir,
                        trashed_name,
                        source,
                        is_dir=is_dir,
                        original_name=os.path.basename(source),
                    )
                except OSError:
                    logger.error(
                        "[fs] 删除回滚历史副本失败，请人工处理: %s",
                        source,
                        exc_info=True,
                    )
    except Exception:  # noqa: BLE001 - 回退失败不能掩盖原始异常
        logger.warning(
            "[fs] 删除回滚获取写锁失败，请人工处理: %s",
            source,
            exc_info=True,
        )


def _restore_entry_with_versions_sync(
    source: str,
    restore_dir: str,
    target_name: str,
    *,
    is_direct_trash_child: bool,
    trash_root: str,
    trashed_basename: str,
    is_dir: bool,
    is_symlink: bool,
    original_name: str,
) -> bool:
    """在写锁内把回收站条目移回目标位置并回迁历史副本。"""
    from app.utils.fs_versions import restore_versions_from_trash

    target = os.path.normpath(os.path.join(restore_dir, target_name))
    with _team_entry_locked([source, target], is_dir=is_dir):
        _move_entry_exclusive_sync(source, restore_dir, target_name)
        if not is_direct_trash_child or is_symlink:
            return False
        try:
            return bool(
                restore_versions_from_trash(
                    trash_root,
                    trashed_basename,
                    target,
                    is_dir=is_dir,
                    original_name=original_name,
                )
            )
        except OSError:
            logger.warning(
                "[fs] 历史版本回迁失败（条目已还原，历史留在回收站归档区）: %s",
                target,
                exc_info=True,
            )
            return False


def _rollback_restored_entry_sync(
    target: str,
    source: str,
    trash_root: str,
    trashed_basename: str,
    *,
    is_dir: bool,
    restored_versions: bool,
) -> None:
    """授权回填失败后的恢复回滚：在写锁内重新隔离历史并搬回回收站（best-effort）。"""
    from app.utils.fs_versions import archive_versions_for_trash

    try:
        with _team_entry_locked([target, source], is_dir=is_dir):
            if restored_versions:
                try:
                    archive_versions_for_trash(
                        target,
                        trash_root,
                        trashed_basename,
                        is_dir=is_dir,
                    )
                except OSError:
                    logger.error(
                        "[fs] 授权回填失败后重新隔离历史副本失败: %s",
                        target,
                        exc_info=True,
                    )
            try:
                shutil.move(target, source)
            except OSError:
                logger.error(
                    "[fs] 授权回填失败后回退回收站条目失败，请人工处理: %s -> %s",
                    target,
                    source,
                    exc_info=True,
                )
    except Exception:  # noqa: BLE001 - 回退失败不能掩盖原始异常
        logger.warning(
            "[fs] 恢复回退获取写锁失败，请人工处理: %s",
            target,
            exc_info=True,
        )


def _purge_trash_entry_sync(
    source: str,
    trash_root: str,
    *,
    is_dir: bool,
    is_trash_child: bool,
) -> None:
    """在写锁内彻底删除回收站条目（含归档历史与元数据）。"""
    with _team_entry_locked([source], is_dir=is_dir):
        _remove_path_sync(source)
        if is_trash_child:
            from app.utils.fs_versions import purge_archived_versions

            purge_archived_versions(trash_root, os.path.basename(source))
            _pop_trash_meta(trash_root, os.path.basename(source))


def _empty_trash_locked_sync(trash_dir: str) -> int:
    """清空回收站；团队回收站按目录结构操作锁全部条带。"""
    with _team_entry_locked([trash_dir], is_dir=True):
        return _empty_trash_sync(trash_dir)


def _create_fs_entry_locked_sync(
    target: str,
    kind: str,
    content: str,
    name: str,
) -> os.stat_result:
    """新建条目：写入锁内排他创建并落盘；新建目录则锁全部条带防止结构竞态。"""
    from app.utils.team_write_guard import fsync_directory

    parent = os.path.dirname(target) or "."
    with _team_entry_locked([target], is_dir=(kind == "dir")):
        if kind == "dir":
            os.makedirs(target, exist_ok=False)
        else:
            ext = os.path.splitext(name)[1].lower()
            if ext and not _is_previewable_text_file(name):
                raise HTTPException(status_code=400, detail="不支持创建该类型的文件。")
            encoded = content.encode("utf-8")
            if len(encoded) > MAX_WRITE_BYTES:
                raise HTTPException(status_code=400, detail="文件内容过大，超过写入上限。")
            # 使用排他创建模式 "x"：消除 lexists 与 open 之间因 await 产生的 TOCTOU 静默覆盖
            with open(target, "x", encoding="utf-8", newline="") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        fsync_directory(parent)
        return os.stat(target)


def _extract_archive_locked_sync(
    archive_path: str,
    target_dir: str,
    subdir: Optional[str],
    *,
    max_total_bytes: int,
    max_entries: int,
    blocked_first_segments: tuple[str, ...],
    can_write_path: Any,
):
    """团队解压按目录结构写锁执行：期间禁止改名/删除及覆盖写，防半成品被人替换。"""
    from app.services.workspace_archive import extract_archive

    with _team_entry_locked([target_dir], is_dir=True):
        return extract_archive(
            archive_path,
            target_dir,
            subdir,
            max_total_bytes=max_total_bytes,
            max_entries=max_entries,
            blocked_first_segments=blocked_first_segments,
            can_write_path=can_write_path,
        )


@router.post(
    "/delete-entry",
    response_model=StandardResponse[FileDeleteResponse],
    summary="删除工作空间文件或文件夹（移入回收站）",
)
async def delete_fs_entry(
    body: FileDeleteRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    source_input = await _require_target_path(body.ref, body.path, user_info, db)
    source = _assert_mutable_entry_path(source_input, user_info)
    if not os.path.lexists(source):
        raise HTTPException(status_code=404, detail="文件或目录不存在。")

    # admin 删除公共目录内容时直接永久删除（公共目录不属于任何人的回收站；软链按其逻辑父目录判定）
    if is_fs_admin(user_info) and is_public_fs_path(_logical_entry_target(source)):
        try:
            await run_in_threadpool(_remove_path_sync, source)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"删除失败: {exc}") from exc
        _invalidate_usage_cache(source)
        return StandardResponse(
            data=FileDeleteResponse(path=source, trashed_path="")
        )

    basename = os.path.basename(source)
    original_dir = os.path.dirname(source)
    is_symlink_entry = os.path.islink(source)
    is_dir_entry = os.path.isdir(source) and not is_symlink_entry
    await _assert_team_entry_mutable(source, user_info, db, is_dir=is_dir_entry)
    trash_dir = _trash_dir_for(user_info, source_path=source)
    # 回收站名要拼「时间戳_UUID_原名」，原文件名本身可能已接近 255 字节：
    # 必须按 UTF-8 字节截断 stem，否则合法长文件名会「建得出、删不掉」（ENAMETOOLONG → 500）。
    trashed_name = truncate_filename_utf8(
        basename, prefix=f"{int(time.time())}_{uuid.uuid4().hex[:8]}_"
    )
    trashed_path = os.path.normpath(os.path.join(trash_dir, trashed_name))

    # 软链条目不参与团队授权暂存与历史版本隔离，绝不联动目标空间的 DB/版本。
    team_scope = None if is_symlink_entry else await _resolve_team_grant_scope(db, source, user_info)

    # 先完成磁盘版本隔离与条目搬移，再对空间行加 FOR UPDATE 锁摘除授权：
    # ① 避免大目录搬运期间长时间占用空间行锁阻塞并发授权；
    # ② 搬运窗口内若有并发新写入的授权也会在加锁后被一并捕获暂存，杜绝孤儿授权。
    try:
        archived_versions = await run_in_threadpool(
            _trash_entry_with_versions_sync,
            source,
            trash_dir,
            trashed_name,
            is_dir=is_dir_entry,
            is_symlink=is_symlink_entry,
        )
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"删除失败：历史版本隔离或条目搬移失败: {exc}",
        ) from exc

    async def _rollback_trashed_files() -> None:
        await run_in_threadpool(
            _rollback_trashed_entry_sync,
            trashed_path,
            source,
            trash_dir,
            trashed_name,
            is_dir=is_dir_entry,
            archived_versions=archived_versions,
        )

    parked_grants: List[Dict[str, Any]] = []
    parked_condition = None
    space_lock_acquired = False
    if team_scope and team_scope[1]:
        space_id, old_rel, owner_user_id = team_scope
        try:
            my_uid = int(user_info.get("user_id") or user_info.get("id") or 0)
        except (TypeError, ValueError):
            my_uid = 0
        can_remove_readonly = is_fs_admin(user_info) or (
            bool(my_uid) and int(owner_user_id) == my_uid
        )
        try:
            await db.execute(
                select(FsShareSpace.id).where(FsShareSpace.id == space_id).with_for_update()
            )
            space_lock_acquired = True
            escaped_rel = (
                old_rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            parked_condition = or_(
                FsShareGrant.rel_path == old_rel,
                FsShareGrant.rel_path.like(f"{escaped_rel}/%", escape="\\"),
            )
            grant_rows = (
                await db.execute(
                    select(FsShareGrant).where(
                        FsShareGrant.space_id == space_id,
                        parked_condition,
                    )
                )
            ).scalars().all()
            # 行锁内复验：若在搬移窗口内管理员并发新增了只读授权，非所有者/管理员必须中止并回滚，
            # 防止借 TOCTOU 窗口把只读收窄目录连同授权一起摘除。
            if not can_remove_readonly and any(row.permission != "write" for row in grant_rows):
                await db.rollback()
                space_lock_acquired = False
                await _rollback_trashed_files()
                raise HTTPException(
                    status_code=403,
                    detail="该目录或其子目录存在只读授权，无法直接删除；请先让空间所有者或管理员调整授权。",
                )
            parked_grants = [
                {
                    "target_type": row.target_type,
                    "target_id": int(row.target_id),
                    "rel_path": row.rel_path,
                    "permission": row.permission,
                    "include_children": bool(row.include_children),
                    "created_by": row.created_by,
                }
                for row in grant_rows
            ]
        except HTTPException:
            raise
        except Exception as exc:
            await db.rollback()
            await _rollback_trashed_files()
            raise HTTPException(
                status_code=500, detail=f"删除失败：读取目录授权失败，已回滚: {exc}"
            ) from exc
        if not parked_grants:
            # 无挂接授权时立即释放行锁，避免把锁带进后续步骤或请求收尾
            await db.rollback()
            space_lock_acquired = False

    meta_written = await run_in_threadpool(
        _record_trash_meta,
        trash_dir,
        trashed_name,
        original_dir,
        basename,
        extra=(
            {
                "share_grants": parked_grants,
                "share_space_id": team_scope[0],
                "share_rel_path": team_scope[1],
            }
            if parked_grants and team_scope
            else None
        ),
    )

    if not meta_written and parked_grants and team_scope:
        if space_lock_acquired:
            await db.rollback()
        await _rollback_trashed_files()
        raise HTTPException(
            status_code=500,
            detail="删除失败：回收站元数据写入失败，已回滚，授权未变更。请检查磁盘空间或回收站目录权限。",
        )

    if parked_grants and team_scope and parked_condition is not None:
        space_id, _old_rel, owner_user_id = team_scope
        try:
            await db.execute(
                sa_delete(FsShareGrant).where(
                    FsShareGrant.space_id == space_id,
                    parked_condition,
                )
            )
            await db.commit()
        except Exception as exc:  # noqa: BLE001 - DB 与文件系统必须同生共死
            await db.rollback()
            await _rollback_trashed_files()
            await run_in_threadpool(_pop_trash_meta, trash_dir, trashed_name)
            raise HTTPException(
                status_code=500,
                detail=f"删除失败：目录授权摘除失败，已回滚本次删除: {exc}",
            ) from exc
        affected_users = {
            int(item["target_id"])
            for item in parked_grants
            if item.get("target_type") == TARGET_USER
        }
        has_non_user = any(item.get("target_type") != TARGET_USER for item in parked_grants)
        await _invalidate_team_grant_caches(
            affected_users, len(parked_grants), has_non_user, owner_user_id
        )
    _invalidate_usage_cache(source)
    return StandardResponse(
        data=FileDeleteResponse(path=source, trashed_path=trashed_path)
    )


class FileRestoreResponse(BaseModel):
    path: str
    name: str
    is_dir: bool
    mtime: float
    restored_to_original_dir: bool = False
    original_name: Optional[str] = None


class FilePurgeResponse(BaseModel):
    path: str


class FileEmptyTrashResponse(BaseModel):
    deleted_count: int


@router.post(
    "/restore-entry",
    response_model=StandardResponse[FileRestoreResponse],
    summary="从回收站恢复文件或文件夹",
    description="优先恢复至删除前的原目录，原目录不存在时恢复至所属工作区根目录；重名自动追加 _restored 后缀。",
)
async def restore_fs_entry(
    body: FileDeleteRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    source_input = await _require_target_path(body.ref, body.path, user_info, db)
    source, owner_root, trash_root = _resolve_trash_entry_context(source_input, user_info)
    if not os.path.lexists(source):
        raise HTTPException(status_code=404, detail="文件或目录不存在。")

    trashed_basename = os.path.basename(source)
    is_direct_trash_child = os.path.normpath(os.path.dirname(source)) == trash_root
    # 只读读取元数据：必须等 shutil.move 成功后才 pop，否则一次瞬时失败就会永久丢掉原目录信息
    meta = await run_in_threadpool(_peek_trash_meta, trash_root, trashed_basename) if is_direct_trash_child else None
    original_name = (
        str(meta.get("original_name") or "").strip() if meta else ""
    ) or _parse_trashed_entry_name(trashed_basename)
    # 元数据里的原名必须是单段文件名：库内记录虽由服务端写入，仍按不可信输入校验，
    # 避免记录被外部改写后借 `../` 把恢复目标挪出工作区。
    if os.path.basename(original_name) != original_name:
        original_name = _parse_trashed_entry_name(trashed_basename)

    restore_dir = owner_root
    restored_to_original_dir = False
    if meta and meta.get("original_dir"):
        candidate_dir = os.path.normpath(os.path.realpath(str(meta["original_dir"])))
        is_under_owner = candidate_dir == owner_root or candidate_dir.startswith(owner_root + os.sep)
        if is_under_owner and not _is_any_trash_path(candidate_dir, user_info) and os.path.isdir(candidate_dir):
            restore_dir = candidate_dir
            restored_to_original_dir = True

    is_symlink_entry = os.path.islink(source)
    is_dir_entry = os.path.isdir(source) and not is_symlink_entry
    target = _resolve_restore_target_path(restore_dir, original_name)
    # 恢复落点同样受保留名/历史副本目录约束：回收站元数据即使被改写，
    # 也不能把条目录成 `.versions/...` 或团队保留目录而反过来污染历史与授权。
    _assert_not_team_versions_path(target)
    _assert_not_reserved_team_entry_name(restore_dir, os.path.basename(target))
    restored_versions = False
    try:
        # 写锁内完成排他落位与历史副本回迁；历史回迁失败只告警，不阻断条目恢复。
        restored_versions = await run_in_threadpool(
            _restore_entry_with_versions_sync,
            source,
            restore_dir,
            os.path.basename(target),
            is_direct_trash_child=is_direct_trash_child,
            trash_root=trash_root,
            trashed_basename=trashed_basename,
            is_dir=is_dir_entry,
            is_symlink=is_symlink_entry,
            original_name=original_name,
        )
        stat = os.lstat(target) if os.path.islink(target) else os.stat(target)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="恢复失败：目标位置已存在同名条目。") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"恢复失败: {exc}") from exc
    if is_direct_trash_child:
        # 随条目一起删除的目录级授权：按**还原后的新路径**插回（目录名可能已带 _restoredN）。
        # 回填失败时同步把条目搬回回收站并重新隔离历史副本，绝不返回假 200 留下不可重试的僵尸 meta。
        parked_grants = None if is_symlink_entry else (meta or {}).get("share_grants")
        if parked_grants:
            try:
                new_scope = await _resolve_team_grant_scope(db, target, user_info)
                if new_scope:
                    affected, changed_count, has_non_user = await _restore_parked_grants(
                        db,
                        new_scope[0],
                        str((meta or {}).get("share_rel_path") or ""),
                        new_scope[1],
                        parked_grants,
                    )
                    await db.commit()
                    await _invalidate_team_grant_caches(
                        affected, changed_count, has_non_user, new_scope[2]
                    )
            except Exception as exc:
                await db.rollback()
                await run_in_threadpool(
                    _rollback_restored_entry_sync,
                    target,
                    source,
                    trash_root,
                    trashed_basename,
                    is_dir=is_dir_entry,
                    restored_versions=restored_versions,
                )
                raise HTTPException(
                    status_code=500,
                    detail=f"恢复失败：目录授权回填失败，已回滚至回收站，请稍后重试: {exc}",
                ) from exc
        # 搬移与授权恢复均成功后才删除元数据
        await run_in_threadpool(_pop_trash_meta, trash_root, trashed_basename)
    _invalidate_usage_cache(owner_root)
    return StandardResponse(
        data=FileRestoreResponse(
            path=target,
            name=os.path.basename(target),
            is_dir=os.path.isdir(target) and not os.path.islink(target),
            mtime=stat.st_mtime,
            restored_to_original_dir=restored_to_original_dir,
            original_name=original_name,
        )
    )


@router.post(
    "/purge-entry",
    response_model=StandardResponse[FilePurgeResponse],
    summary="永久删除回收站内的文件或文件夹",
)
async def purge_fs_entry(
    body: FileDeleteRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    source_input = await _require_target_path(body.ref, body.path, user_info, db)
    source, owner_root, trash_root = _resolve_trash_entry_context(source_input, user_info)
    if not os.path.lexists(source):
        raise HTTPException(status_code=404, detail="文件或目录不存在。")
    is_dir_entry = os.path.isdir(source) and not os.path.islink(source)
    is_trash_child = os.path.normpath(os.path.dirname(source)) == trash_root
    try:
        await run_in_threadpool(
            _purge_trash_entry_sync,
            source,
            trash_root,
            is_dir=is_dir_entry,
            is_trash_child=is_trash_child,
        )
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"永久删除失败: {exc}") from exc
    _invalidate_usage_cache(owner_root)
    return StandardResponse(data=FilePurgeResponse(path=source))


def _empty_trash_sync(trash_dir: str) -> int:
    deleted_count = 0
    for name in os.listdir(trash_dir):
        if name.startswith("."):
            continue
        entry = os.path.join(trash_dir, name)
        if os.path.islink(entry):
            os.unlink(entry)
        elif os.path.isdir(entry):
            shutil.rmtree(entry)
        elif os.path.isfile(entry):
            os.remove(entry)
        else:
            continue
        deleted_count += 1
    _clear_trash_meta(trash_dir)
    # `.versions_archive` 是点开头目录，上面的循环会跳过它；清空回收站必须显式销毁，
    # 否则「已清空」的团队历史副本仍躺在回收站里（且能经 restore 残留逻辑回流）。
    from app.utils.fs_versions import purge_archived_versions

    purge_archived_versions(trash_dir)
    return deleted_count


@router.post(
    "/empty-trash",
    response_model=StandardResponse[FileEmptyTrashResponse],
    summary="清空回收站（永久删除全部回收项）",
    description="缺省清空当前用户自己的回收站；显式传 path 时按该路径归属（含管理员浏览他人工作区）清空对应回收站。",
)
async def empty_trash(
    path: Annotated[
        Optional[str],
        Query(description="目标回收站目录（回收站根或其子树）；缺省为当前用户自己的回收站"),
    ] = None,
    ref: Optional[str] = Query(None, description="目标回收站资源标识，优先于 path"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    trash_target = await _resolve_ref_or_path(ref, path, user_info, db)
    trash_dir = _resolve_trash_dir_to_empty(trash_target, user_info)
    try:
        deleted_count = await run_in_threadpool(_empty_trash_locked_sync, trash_dir)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"清空回收站失败: {exc}") from exc
    _invalidate_usage_cache(trash_dir)
    return StandardResponse(data=FileEmptyTrashResponse(deleted_count=deleted_count))


@router.post(
    "/copy-to-workspace",
    response_model=StandardResponse[CopyToWorkspaceResponse],
    summary="把公共只读文件复制到本人工作区",
    description=(
        "公共目录（branding / skills / docs 等）只读，分享只支持本人工作区内的文件。"
        "本接口把公共文件复制一份到本人工作区，让「复制后分享」成为一步可达的操作，"
        "而不是逼用户先下载再上传。源文件不受影响，复制得到独立副本。"
    ),
)
async def copy_to_workspace(
    body: CopyToWorkspaceRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    import shutil

    source_input = await _require_target_path(
        body.source_ref, body.source_path, user_info, db
    )
    source = assert_path_allowed(source_input, user_info)
    if (
        is_team_fs_path(source)
        and not is_fs_admin(user_info)
        and team_path_permission(source, user_info) is None
    ):
        raise HTTPException(status_code=403, detail="安全越权拦截：无权读取该团队文件。")
    # 先单独判存在：assert_path_allowed 只校验前缀归属，不校验存在性，
    # 否则不存在的路径会一路走到下面的 isfile 判断，被误报成「不能复制目录」。
    if not os.path.exists(source):
        raise HTTPException(status_code=404, detail="源文件不存在。")
    # 只处理文件：目录复制涉及递归遍历与体积预算，不在这个「复制后分享」的场景里
    if not os.path.isfile(source):
        raise HTTPException(status_code=400, detail="只能复制文件，不能复制目录。")

    # 目标只能落在**本人**私有工作区内——这是本接口的语义（「复制到我的工作区」）。
    # 不能复用 _resolve_writable_entry_path：它对 admin 直接放行，会允许管理员把文件
    # 复制进公共目录，那就和「公共目录只读」自相矛盾了。
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        raise HTTPException(status_code=403, detail="当前账号没有私有工作区。")
    private_norm = os.path.normpath(private_root)
    target_input = await _resolve_ref_or_path(
        body.target_ref, body.target_dir, user_info, db
    )
    if target_input:
        target_dir = os.path.normpath(assert_path_allowed(target_input, user_info))
        if target_dir != private_norm and not target_dir.startswith(private_norm + os.sep):
            raise HTTPException(status_code=403, detail="只能复制到本人工作区内。")
        target_dir = assert_path_writable(target_dir, user_info)
    else:
        target_dir = assert_path_writable(private_root, user_info)

    if not os.path.isdir(target_dir):
        raise HTTPException(status_code=400, detail="目标路径不是目录。")
    if _is_any_trash_path(target_dir, user_info):
        raise HTTPException(status_code=403, detail="不能复制到回收站内。")

    size = os.path.getsize(source)
    if size > _workspace_upload_max_bytes():
        raise HTTPException(
            status_code=413,
            detail=f"文件大小超出 {_format_size_limit(_workspace_upload_max_bytes())} 上限",
        )

    existing_files = await asyncio.to_thread(_count_files_for_limit, target_dir)
    if existing_files + 1 > MAX_FILES_PER_DIRECTORY:
        raise HTTPException(
            status_code=413,
            detail=(
                f"目标目录文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                "请先清理不再需要的文件后再复制"
            ),
        )

    # 同样先清洗再判扩展名：磁盘上的公共文件可能叫 `"evil.php "`（尾随空格），
    # 黑名单比对原串会被绕过，而落盘时会被 strip 成真正的 `.php`（review H3）。
    source_name = sanitize_upload_storage_name(os.path.basename(source))
    ext = os.path.splitext(source_name)[1].lower()
    if ext in FORBIDDEN_COPY_EXTENSIONS:
        raise HTTPException(status_code=403, detail=f"禁止复制该类型文件: {ext}")

    # 复用上传的命名分配：原名优先、重名追加短后缀、排他创建保证不覆盖已有文件
    def _copy_file_sync() -> tuple[str, int]:
        target, handle = open_upload_storage_file(target_dir, source_name)
        try:
            with handle:
                # 分块拷贝：公共目录里可能有几十 MB 的手册，不该整个读进内存
                with open(source, "rb") as src_handle:
                    shutil.copyfileobj(src_handle, handle, length=UPLOAD_CHUNK_BYTES)
            return target, os.stat(target).st_size
        except OSError:
            # 半途失败要清掉残留，否则用户会看到 0 字节的「副本」
            try:
                os.remove(target)
            except OSError:
                pass
            raise

    try:
        target, copied_size = await run_in_threadpool(_copy_file_sync)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"复制失败: {exc}") from exc

    _invalidate_usage_cache(target)
    return StandardResponse(
        data=CopyToWorkspaceResponse(
            path=target,
            name=os.path.basename(target),
            size=copied_size,
        )
    )


def _open_upload_target_dir_fd(target_dir: str) -> int:
    """打开已校验的上传目录 fd；发布阶段只用 fd 核对身份，不再按路径重建。"""
    return os.open(
        target_dir,
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0),
    )


def _create_upload_temp_in_dir(dir_fd: int) -> tuple[int, str]:
    """在上传目录 fd 内建隐藏临时文件；流式写入期间不占用任何团队结构锁。"""
    for _ in range(100):
        name = f".upload-{uuid.uuid4().hex}.tmp"
        try:
            fd = os.open(
                name,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0),
                0o666,
                dir_fd=dir_fd,
            )
        except OSError as exc:
            if exc.errno in (
                errno.EEXIST,
                errno.EISDIR,
                getattr(errno, "ELOOP", -1),
            ):
                continue
            raise
        return fd, name
    raise OSError("无法在上传目录创建唯一的临时文件。")


def _upload_dir_path_matches(dir_fd: int, target_dir: str) -> bool:
    """目录路径是否仍指向预检时打开的同一个 inode；改名/删除后绝不复建旧路径。"""
    try:
        by_path = os.stat(target_dir, follow_symlinks=False)
        by_fd = os.fstat(dir_fd)
    except OSError:
        return False
    return (
        stat_module.S_ISDIR(by_path.st_mode)
        and stat_module.S_ISDIR(by_fd.st_mode)
        and by_path.st_dev == by_fd.st_dev
        and by_path.st_ino == by_fd.st_ino
    )


def _upload_temp_still_matches(
    dir_fd: int,
    temp_name: str,
    expected_stat: Optional[os.stat_result],
    expected_size: Optional[int] = None,
) -> bool:
    """临时文件目录项是否仍是本轮创建的那一个 inode。"""
    if expected_stat is None:
        return False
    try:
        current = os.stat(
            temp_name, dir_fd=dir_fd, follow_symlinks=False
        )
    except OSError:
        return False
    return (
        stat_module.S_ISREG(current.st_mode)
        and current.st_dev == expected_stat.st_dev
        and current.st_ino == expected_stat.st_ino
        and (expected_size is None or current.st_size == expected_size)
    )


def _publish_upload_temp(dir_fd: int, temp_name: str, storage_name: str) -> str:
    """短临界区内把临时文件发布为唯一最终名；先 O_EXCL 占位，绝不覆盖既有文件。"""
    from app.utils.fs_access import (
        UPLOAD_NAME_ALLOCATION_ATTEMPTS,
        build_upload_storage_name,
    )

    initial_name = truncate_filename_utf8(
        sanitize_upload_storage_name(storage_name)
    )
    candidates = [initial_name]
    for _ in range(UPLOAD_NAME_ALLOCATION_ATTEMPTS):
        candidates.append(build_upload_storage_name(initial_name))

    for candidate in candidates:
        try:
            placeholder_fd = os.open(
                candidate,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0),
                0o666,
                dir_fd=dir_fd,
            )
        except OSError as exc:
            if exc.errno in (
                errno.EEXIST,
                errno.EISDIR,
                getattr(errno, "ELOOP", -1),
            ):
                continue
            raise
        placeholder_stat = os.fstat(placeholder_fd)
        os.close(placeholder_fd)
        try:
            current = os.stat(candidate, dir_fd=dir_fd, follow_symlinks=False)
            if (
                not stat_module.S_ISREG(current.st_mode)
                or current.st_dev != placeholder_stat.st_dev
                or current.st_ino != placeholder_stat.st_ino
            ):
                raise HTTPException(
                    status_code=409,
                    detail="上传目标在发布前被其他操作占用，已放弃本次上传。",
                )
            os.replace(
                temp_name,
                candidate,
                src_dir_fd=dir_fd,
                dst_dir_fd=dir_fd,
            )
            return candidate
        except BaseException:
            # 只回收自己建的占位文件；若已被别的写者替换，绝不动它的新内容。
            try:
                current = os.stat(candidate, dir_fd=dir_fd, follow_symlinks=False)
                if (
                    current.st_dev == placeholder_stat.st_dev
                    and current.st_ino == placeholder_stat.st_ino
                ):
                    os.unlink(candidate, dir_fd=dir_fd)
            except OSError:
                pass
            raise
    raise FileExistsError("无法为上传文件分配唯一存储名")


@router.post(
    "/upload",
    response_model=StandardResponse[FileUploadResponse],
    summary="上传文件到工作空间指定目录",
)
async def upload_to_workspace(
    parent_path: Optional[str] = Query(
        None, description="目标目录绝对路径（与 parent_ref 二选一）"
    ),
    parent_ref: Optional[str] = Query(None, description="目标目录资源标识，优先于 parent_path"),
    relative_path: Optional[str] = Query(
        None,
        description=(
            "文件夹上传时该文件**所在目录**相对 parent_path 的路径（如 `website/src`，不含文件名）。"
            "缺省等于直接上传到 parent_path；服务端逐级创建缺失目录并校验路径不出父目录。"
            "文件名始终取 multipart 的 filename，两者不会互相覆盖。"
        ),
    ),
    file: UploadFile = File(...),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    parent_input = await _require_target_path(
        parent_ref, parent_path, user_info, db
    )
    parent = _resolve_writable_dir_path(parent_input, user_info)
    if not os.path.isdir(parent):
        raise HTTPException(status_code=400, detail="目标路径不是目录。")
    if _is_any_trash_path(parent, user_info):
        raise HTTPException(status_code=403, detail="不能上传文件到回收站。")

    # 扩展名与文件数校验都要**早于建目录**：403 / 413 是最常见的拒绝分支，
    # 先逐级 makedirs 再拒绝会让被拒的请求在工作区里凭空留下一个空文件夹。
    #
    # 必须先剥离与 relative_path 精确匹配的目录前缀（兼容 webkitdirectory 未传 filename
    # 第三参数的客户端），再清洗并按 255 字节截断，最后对「原始名」和「截断后实际落盘名」
    # 同时校验黑名单与保留名：防止构造超长伪后缀（如 `"a"*251 + ".php." + "x"*260`）
    # 在截断后暴露 `.php` 绕过扩展名黑名单。
    raw_filename = _strip_matching_relative_prefix(file.filename, relative_path)
    requested_name = sanitize_upload_storage_name(raw_filename)
    storage_name = truncate_filename_utf8(requested_name)
    for candidate_name in (requested_name, storage_name):
        ext = os.path.splitext(candidate_name)[1].lower()
        if ext in FORBIDDEN_UPLOAD_EXTENSIONS:
            raise HTTPException(status_code=403, detail=f"禁止上传该类型文件: {ext}")
        _assert_not_reserved_team_entry_name(parent, os.path.basename(candidate_name))
        base_candidate = os.path.basename(candidate_name)
        # 拦截平台内部保留点名（含 .trash / .versions / .trash_meta.json / .versions_archive / .deleted）：
        # 既防止新用户上传同名 .trash 普通文件打死回收站，也防止上传永久隐身无法在 UI 清理的元数据文件。
        if _is_always_hidden_dot_name(base_candidate):
            raise HTTPException(
                status_code=400,
                detail=f"「{base_candidate}」是平台内部保留文件名，禁止上传。",
            )

    max_bytes = _workspace_upload_max_bytes()
    original_name = requested_name or "upload"

    # 文件个数按「目录累计」判：单文件上传没有次数限制，不判累计就等于没有上限
    # （循环上传一万个小文件，体积上限一次都不会触发，但 inode 会被吃光）。
    existing_files = await asyncio.to_thread(_count_files_for_limit, parent)
    if existing_files + 1 > MAX_FILES_PER_DIRECTORY:
        raise HTTPException(
            status_code=413,
            detail=(
                f"目标目录文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                "请先清理不再需要的文件后再上传"
            ),
        )

    # 文件夹上传：把相对路径解析成真实落盘目录（逐级建目录 + 软链/穿越防护）。
    # `created_dirs` 是本次新建的目录，任何后续失败都只回滚这一份，绝不动用户既有目录。
    # parent 正好是用户工作区根时，public / personal-skills 不能当上传目标：列表里已经隐藏了，
    # 写进 public/docs 的内容在容器内还会被平台只读挂载遮住（等于丢文件）。
    reserved_top_names = (
        HIDDEN_PRIVATE_ROOT_DIR_NAMES if _is_user_workspace_root_dir(parent) else frozenset()
    )
    # 建目录/realpath 是阻塞 IO，放入线程池；逐级 + 最终落点都要过写权限：
    # 团队空间「深层只读收窄」只能靠这条拦截，
    # 否则 `relative_path=archive/sub` 就能把文件写进只读子目录（见 review C2）。
    write_guard = _make_write_guard(user_info)
    from app.utils.team_write_guard import run_blocking_result_cancellation_safe

    target_dir = ""
    created_dirs: List[str] = []
    dir_fd = -1
    temp_name = ""
    temp_identity: Optional[os.stat_result] = None
    handle: Any = None
    published = False
    try:
        # 阶段一：只在结构锁内解析/创建目录并落下隐藏临时文件，随后立即释放锁。
        async with _team_entry_locked_async([parent], is_dir=True):
            target_dir, created_dirs = (
                await run_blocking_result_cancellation_safe(
                    _resolve_upload_target_dir,
                    parent,
                    relative_path,
                    reserved_top_names=reserved_top_names,
                    can_write_path=write_guard,
                    on_cancelled_result=lambda result: _prune_created_dirs(
                        result[1]
                    ),
                )
            )
            if _is_any_trash_path(target_dir, user_info):
                raise HTTPException(status_code=403, detail="不能上传文件到回收站。")
            candidate_upload_path = os.path.join(target_dir, storage_name)
            if not write_guard(target_dir) or not write_guard(candidate_upload_path):
                raise HTTPException(
                    status_code=403,
                    detail="目标路径在团队空间内无写权限（只读收窄或未授权）。",
                )
            dir_fd = _open_upload_target_dir_fd(target_dir)
            temp_fd, temp_name = _create_upload_temp_in_dir(dir_fd)
            temp_identity = os.fstat(temp_fd)
            try:
                handle = os.fdopen(temp_fd, "wb")
            except BaseException:
                os.close(temp_fd)
                raise

        # 阶段二：网络读取与分块写临时文件完全不持有团队结构锁。
        written = 0
        while True:
            chunk = await file.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            written += len(chunk)
            if written > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"文件大小超出 {_format_size_limit(max_bytes)} 上限",
                )
            await run_blocking_result_cancellation_safe(handle.write, chunk)
        await run_blocking_result_cancellation_safe(handle.flush)
        await run_blocking_result_cancellation_safe(os.fsync, handle.fileno())
        handle.close()
        handle = None

        # 阶段三：短临界区只做身份校验与原子发布；目录被删/改名就失败，绝不重建旧路径。
        async with _team_entry_locked_async([target_dir], is_dir=True):
            if not _upload_dir_path_matches(dir_fd, target_dir):
                raise HTTPException(
                    status_code=409,
                    detail="上传目标目录在传输过程中已被移动或删除，已放弃本次上传。",
                )
            if not _upload_temp_still_matches(
                dir_fd, temp_name, temp_identity, written
            ):
                raise HTTPException(
                    status_code=409,
                    detail="上传临时文件在传输过程中发生变化，已放弃本次上传。",
                )
            stored_name = _publish_upload_temp(dir_fd, temp_name, storage_name)
            temp_name = ""
            published = True
            target = os.path.join(target_dir, stored_name)
        stat = os.stat(target)
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"上传失败: {exc}") from exc
    finally:
        if handle is not None and not handle.closed:
            try:
                handle.close()
            except (OSError, ValueError, RuntimeError):
                pass
        if temp_name and dir_fd >= 0:
            try:
                if temp_identity is None or _upload_temp_still_matches(
                    dir_fd, temp_name, temp_identity
                ):
                    os.unlink(temp_name, dir_fd=dir_fd)
            except OSError:
                pass
        prune_created_dirs = not published and (
            dir_fd < 0 or _upload_dir_path_matches(dir_fd, target_dir)
        )
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass
        if prune_created_dirs:
            _prune_created_dirs(created_dirs)
    _invalidate_usage_cache(target)
    return StandardResponse(
        data=FileUploadResponse(
            path=target,
            name=original_name,
            stored_name=stored_name,
            size=stat.st_size,
            mtime=stat.st_mtime,
        )
    )


class FileArchiveExtractRequest(BaseModel):
    archive_path: Optional[str] = Field(
        None, description="压缩包绝对路径（只需可读）；与 archive_ref 二选一"
    )
    archive_ref: Optional[str] = Field(None, description="压缩包资源标识，优先于 archive_path")
    target_dir: Optional[str] = Field(None, description="解压目标目录绝对路径（必须可写）")
    target_ref: Optional[str] = Field(None, description="解压目标目录资源标识，优先于 target_dir")
    subdir: Optional[str] = Field(
        None,
        description="目标目录下的子文件夹名；缺省取压缩包名去后缀，空串表示直接解到目标目录",
    )


class FileArchiveExtractResponse(BaseModel):
    path: str
    file_count: int
    total_bytes: int
    skipped: List[Dict[str, str]] = Field(default_factory=list)


@router.post(
    "/extract",
    response_model=StandardResponse[FileArchiveExtractResponse],
    summary="解压工作空间内的压缩包",
    description=(
        "支持 zip / tar / tar.gz / tgz。源压缩包只需可读（公共只读目录也可），"
        "目标目录必须可写；路径穿越、符号链接与压缩炸弹在服务端拦截，失败会回滚。"
    ),
)
async def extract_fs_archive(
    body: FileArchiveExtractRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    from starlette.concurrency import run_in_threadpool

    from app.services.workspace_archive import (
        ArchiveExtractError,
        extract_limits_from_settings,
    )

    archive_input = await _require_target_path(
        body.archive_ref, body.archive_path, user_info, db
    )
    source = assert_path_allowed(archive_input, user_info)
    if (
        is_team_fs_path(source)
        and not is_fs_admin(user_info)
        and team_path_permission(source, user_info) is None
    ):
        raise HTTPException(status_code=403, detail="安全越权拦截：无权读取该团队压缩包。")
    if not os.path.isfile(source):
        raise HTTPException(status_code=404, detail="压缩包不存在或不是文件。")

    target_input = await _require_target_path(
        body.target_ref, body.target_dir, user_info, db
    )
    target_dir = _resolve_writable_dir_path(target_input, user_info)
    if not os.path.isdir(target_dir):
        raise HTTPException(status_code=400, detail="目标路径不是目录。")
    if _is_any_trash_path(target_dir, user_info):
        raise HTTPException(status_code=403, detail="不能解压到回收站内。")
    # 与 create-entry 一致：工作区内的符号链接不能把写入引到授权目录之外
    if not is_fs_admin(user_info):
        assert_path_writable(os.path.realpath(target_dir), user_info)

    max_total_bytes, max_entries = extract_limits_from_settings()
    # 团队空间：目标目录本身已经拦过 `.versions` / `.trash`，但**成员名**同样是一条写路径
    # （`subdir` 留空时成员直接落在空间根）。不拦住的话，一个成员名写成
    # `.versions/docs/a.md.20991231-235959` 的包就能伪造「未来时间戳」的历史副本——
    # 判定层那套「`.versions` 只由备份模块写」的承诺会被整包绕过。
    # 团队空间拦 `.versions` / `.trash`；私有工作区根同步拦沙箱内部保留目录与 `.trash`；
    # 其余目录也拦 `.trash`（防止压缩包把条目解进回收站目录）。
    if is_team_fs_path(target_dir):
        blocked_first_segments: tuple[str, ...] = (".versions", TEAM_TRASH_DIR_NAME)
    elif _is_user_workspace_root_dir(target_dir):
        blocked_first_segments = tuple(HIDDEN_PRIVATE_ROOT_DIR_NAMES) + (TRASH_DIR_NAME,)
    else:
        blocked_first_segments = (TRASH_DIR_NAME,)
    try:
        # 解压是同步 IO：丢线程池，避免大包把事件循环堵住
        result = await run_in_threadpool(
            _extract_archive_locked_sync,
            source,
            os.path.realpath(target_dir),
            body.subdir,
            max_total_bytes=max_total_bytes,
            max_entries=max_entries,
            blocked_first_segments=blocked_first_segments,
            # 团队成员名逐条复验写权限：目标目录可写不代表成员落点可写（深层只读收窄）。
            can_write_path=_make_write_guard(user_info),
        )
    except ArchiveExtractError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    _invalidate_usage_cache(target_dir)
    return StandardResponse(
        data=FileArchiveExtractResponse(
            path=result.path,
            file_count=result.file_count,
            total_bytes=result.total_bytes,
            skipped=result.skipped,
        )
    )


@router.get(
    "/search",
    response_model=StandardResponse[FileSearchResponse],
    summary="搜索服务器文件",
    description="在授权目录及其子目录中按文件名模糊搜索。",
)
async def search_files(
    q: str = Query(..., min_length=1, max_length=100, description="搜索关键词"),
    path: Optional[str] = Query(None, description="搜索起始目录，默认在全部授权目录内搜索"),
    ref: Optional[str] = Query(None, description="搜索起始目录的资源标识，优先于 path"),
    max_results: int = Query(80, ge=1, le=200, description="最大返回条数"),
    scope: Optional[Literal["public", "team"]] = Query(
        None,
        description=(
            "范围限定：public=只在平台公共根内搜索（工作空间页「公共资源」视图用）；"
            "team=只在当前团队空间的授权前缀内搜索（必须传 path）"
        ),
    ),
    show_hidden: bool = Query(
        False,
        description="是否包含以 . 开头的隐藏文件与目录（仍跳过 .git/.venv 及平台内部保留项）",
    ),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    keyword = q.strip().lower()
    if not keyword:
        raise HTTPException(status_code=400, detail="搜索关键词不能为空。")

    base_dir = get_base_dir()
    # ref 优先：解析成绝对路径后，下面的范围判定（scope=team/public 的硬校验）全部照旧。
    path = await _resolve_ref_or_path(ref, path, user_info, db)
    if scope == "team":
        # 团队范围搜索必须限定到具体空间目录：团队根 / data 根下搜会把别人授权的
        # 空间一起扫进来，用户看到的命中点进去还可能没权限。
        if not path:
            raise HTTPException(status_code=400, detail="团队范围搜索必须指定具体空间目录。")
        target = assert_path_allowed(path, user_info)
        if not is_team_fs_path(target):
            raise HTTPException(status_code=400, detail="团队范围搜索只能限定在团队空间内。")
        if os.path.normpath(target) == os.path.normpath(get_team_root()):
            raise HTTPException(
                status_code=400,
                detail="团队范围搜索必须指定具体团队空间，不能在团队根上搜索。",
            )
        search_roots = [target]
        search_root_label = target
    elif scope == "public":
        # 「公共资源」视图里的搜索只能命中公共资源本身：走授权根汇总去搜，
        # 会把本人私有目录里的同名文件一起返回，用户在公共资源页却点不到它。
        if path and not is_fs_virtual_root(path, base_dir):
            if not is_public_fs_path(path):
                raise HTTPException(
                    status_code=400,
                    detail="公共范围搜索只能限定在平台公共目录内。",
                )
            search_roots = [assert_path_allowed(path, user_info)]
        else:
            search_roots = [root for root in get_public_fs_roots(base_dir) if os.path.isdir(root)]
        search_root_label = base_dir
    else:
        # 非管理员在虚拟根（data 根）下搜索时，应遍历全部授权目录而非 data 根本身
        if path and is_fs_virtual_root(path, base_dir) and not is_fs_admin(user_info):
            path = None

        if path:
            search_roots = [assert_path_allowed(path, user_info)]
            search_root_label = search_roots[0]
        elif is_fs_admin(user_info):
            search_roots = [get_base_dir()]
            search_root_label = search_roots[0]
        else:
            search_roots = [root for root in get_allowed_fs_roots(user_info) if os.path.isdir(root)]
            search_root_label = get_base_dir()

    if not search_roots:
        raise HTTPException(status_code=404, detail="没有可搜索的授权目录。")

    # 公共范围搜索只能命中公共资源：`os.walk` 默认会跟进软链目录，
    # 公共目录里若挂了指向私有区的软链，命中会被当成公共结果返回。
    only_public = scope == "public"

    def _search_files_sync() -> tuple[List[FileItem], bool]:
        found: List[FileItem] = []
        is_truncated = False
        scanned_nodes = 0

        for search_root in search_roots:
            for root, dirs, files in os.walk(search_root):
                norm_root = os.path.normpath(root)
                if not is_path_allowed(norm_root, user_info):
                    dirs[:] = []
                    continue
                if only_public and not is_public_fs_path(norm_root):
                    dirs[:] = []
                    continue
                if only_public:
                    dirs[:] = [d for d in dirs if is_public_fs_path(os.path.join(root, d))]

                dirs[:] = sorted(
                    d
                    for d in dirs
                    if (
                        not d.startswith(".")
                        or (show_hidden and not _is_always_hidden_dot_name(d))
                    )
                    and d not in SEARCH_SKIP_DIR_NAMES
                    # 列表里隐藏的沙箱内部目录，搜索也不能命中：否则「搜得到、列不出」，
                    # 点进去还得手拼 ?path=。只在名字命中时才做父目录判定，避免每个目录都 realpath。
                    and not (
                        d in HIDDEN_PRIVATE_ROOT_DIR_NAMES
                        and _is_user_workspace_root_dir(norm_root)
                    )
                    and not is_forbidden_platform_skill_path(os.path.join(root, d), user_info)
                    # 目录本身也要过授权：从团队根（或 data 根）搜索时，未授权空间/他人
                    # 工作区必须在**进入之前**就被剪掉，否则子目录里的命中会连同空间名、
                    # 目录名的 mtime 一起被搜出来（递归进不去，名字已经泄露了）。
                    and is_path_allowed(os.path.join(root, d), user_info)
                )

                for name in dirs:
                    scanned_nodes += 1
                    if scanned_nodes > SEARCH_MAX_SCANNED_NODES:
                        is_truncated = True
                        break
                    if _name_matches_search_keyword(name, keyword):
                        _append_fs_entry(found, os.path.join(root, name), True, user_info=user_info)
                        if len(found) >= max_results:
                            is_truncated = True
                            break
                if is_truncated:
                    break

                for name in sorted(files):
                    if name.startswith(".") and (
                        not show_hidden or _is_always_hidden_dot_name(name)
                    ):
                        continue
                    scanned_nodes += 1
                    if scanned_nodes > SEARCH_MAX_SCANNED_NODES:
                        is_truncated = True
                        break
                    file_path = os.path.join(root, name)
                    if is_forbidden_platform_skill_path(file_path, user_info):
                        continue
                    # 团队空间里「能进祖先目录」不代表能读直属文件：只授权 `a/b/docs` 的成员
                    # 能进 `a`、`a/b`，但这两层下的其他文件不得出现在搜索结果里
                    # （否则文件名、大小、mtime 全泄露，见 review C6）。
                    if is_team_fs_path(file_path):
                        if team_path_permission(file_path, user_info) is None:
                            continue
                    elif not is_path_allowed(file_path, user_info):
                        continue
                    if _name_matches_search_keyword(name, keyword):
                        _append_fs_entry(found, file_path, False, user_info=user_info)
                        if len(found) >= max_results:
                            is_truncated = True
                            break
                if is_truncated:
                    break
            if is_truncated:
                break

        found.sort(key=lambda x: (not x.is_dir, x.name.lower()))
        return found, is_truncated

    results, truncated = await run_in_threadpool(_search_files_sync)

    return StandardResponse(
        data=FileSearchResponse(
            items=results,
            query=q.strip(),
            search_root=search_root_label,
            truncated=truncated,
        )
    )


class WorkspaceRecentFileItem(BaseModel):
    # path 与 ref 至少给一个；ref 优先。响应侧 path 一定会被填上（前端旧逻辑仍按 path 渲染），
    # 同时补 ref，让「最近文件」也能整条只拿 ref 继续走。
    path: Optional[str] = Field(None, description="文件绝对路径（与 ref 二选一）")
    ref: Optional[str] = Field(None, description="文件资源标识，优先于 path")
    name: str = Field(..., description="展示用文件名")
    mtime: float = Field(..., description="最后访问时间戳（秒）")


class WorkspaceRecentFilesPayload(BaseModel):
    items: List[WorkspaceRecentFileItem] = Field(default_factory=list)


class WorkspaceRecentFilesResponse(BaseModel):
    items: List[WorkspaceRecentFileItem] = Field(default_factory=list)


def _workspace_recent_redis_key(user_id: int) -> str:
    return f"{WORKSPACE_RECENT_REDIS_PREFIX}{user_id}"


def _is_trash_path_segment(path: str) -> bool:
    norm = os.path.normpath(path).replace("\\", "/").casefold()
    marker = TRASH_DIR_NAME.casefold()
    return f"/{marker}/" in f"{norm}/" or norm == marker or norm.endswith(f"/{marker}")


async def _resolve_recent_file_refs(
    items: List[WorkspaceRecentFileItem],
    user_info: Dict[str, Any],
    db: AsyncSession,
) -> List[WorkspaceRecentFileItem]:
    """把最近文件条目里的 ref 解析成绝对路径（ref 优先），坏的条目直接丢弃。

    「最近文件」是缓存数据：一条 ref 失效（空间被停用、文件被删）不该让整批保存/读取
    500，这与 `_sanitize_workspace_recent_files()` 丢弃无效路径是同一条口径。
    """
    resolved: List[WorkspaceRecentFileItem] = []
    for raw in items:
        raw_ref = raw.ref if _ref_provided(raw.ref) else None
        raw_path = raw.path
        if raw_ref:
            try:
                raw_path = await resolve_ref(raw_ref, user_info, db)
            except FsRefError as exc:
                logger.info(
                    "[fs] recent-files 忽略无法解析的 ref=%s: %s", raw_ref, exc.detail
                )
                continue
        resolved.append(raw.model_copy(update={"path": raw_path, "ref": raw_ref}))
    return resolved


def _sanitize_workspace_recent_files(
    items: List[WorkspaceRecentFileItem],
    user_info: Dict[str, Any],
) -> List[WorkspaceRecentFileItem]:
    from app.utils.fs_versions import is_versions_path

    seen: set[str] = set()
    cleaned: List[WorkspaceRecentFileItem] = []
    for raw in items:
        path = str(raw.path or "").strip()
        if not path or _is_trash_path_segment(path):
            continue
        normalized = normalize_fs_path(path)
        if not normalized or not is_path_allowed(normalized, user_info):
            continue
        if (
            _is_trash_path_segment(normalized)
            or _is_any_trash_path(normalized, user_info)
            or is_versions_path(normalized)
        ):
            continue
        if not os.path.isfile(normalized):
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        name = str(raw.name or os.path.basename(normalized) or normalized).strip()
        if not name:
            name = os.path.basename(normalized)
        if len(name) > 255:
            name = name[:255]
        try:
            mtime = float(raw.mtime)
        except (TypeError, ValueError):
            mtime = time.time()
        if mtime <= 0:
            mtime = time.time()
        cleaned.append(
            WorkspaceRecentFileItem(
                path=normalized,
                ref=build_ref(normalized, user_info),
                name=name,
                mtime=mtime,
            )
        )
        if len(cleaned) >= WORKSPACE_RECENT_FILES_MAX:
            break
    return cleaned


@router.get(
    "/recent-files",
    response_model=StandardResponse[WorkspaceRecentFilesResponse],
    summary="获取当前用户的工作空间最近访问文件",
)
async def get_workspace_recent_files(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    redis = await get_redis()
    if not redis:
        return StandardResponse(data=WorkspaceRecentFilesResponse(items=[]))

    user_id = int(user_info["user_id"])
    key = _workspace_recent_redis_key(user_id)
    try:
        raw = await redis.get(key)
    except Exception as e:
        logger.error("Failed to get workspace recent files from Redis: %s", e)
        return StandardResponse(data=WorkspaceRecentFilesResponse(items=[]))

    if not raw:
        return StandardResponse(data=WorkspaceRecentFilesResponse(items=[]))

    try:
        decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        parsed = json.loads(decoded)
        raw_items = parsed.get("items") if isinstance(parsed, dict) else parsed
        if not isinstance(raw_items, list):
            raw_items = []
        stored_items = [
            WorkspaceRecentFileItem.model_validate(item) for item in raw_items
        ]
        stored_items = await _resolve_recent_file_refs(stored_items, user_info, db)
        items = _sanitize_workspace_recent_files(stored_items, user_info)
    except Exception as e:
        logger.warning("Failed to parse workspace recent files JSON: %s", e)
        items = []

    return StandardResponse(data=WorkspaceRecentFilesResponse(items=items))


@router.put(
    "/recent-files",
    response_model=StandardResponse[WorkspaceRecentFilesResponse],
    summary="保存当前用户的工作空间最近访问文件",
)
async def save_workspace_recent_files(
    body: WorkspaceRecentFilesPayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    redis = await get_redis()
    if not redis:
        raise HTTPException(status_code=503, detail="Redis 服务不可用")

    user_id = int(user_info["user_id"])
    key = _workspace_recent_redis_key(user_id)
    resolved_items = await _resolve_recent_file_refs(body.items, user_info, db)
    items = _sanitize_workspace_recent_files(resolved_items, user_info)
    payload = WorkspaceRecentFilesResponse(items=items)

    try:
        await redis.set(key, payload.model_dump_json())
    except Exception as e:
        logger.error("Failed to save workspace recent files to Redis: %s", e)
        raise HTTPException(status_code=500, detail="保存最近文件记录失败")

    return StandardResponse(data=payload, message="最近文件记录已保存")


class WorkspaceBrowserPrefs(BaseModel):
    include_subdirs: bool = Field(True, description="搜索时是否包含子目录")
    type_filter: str = Field("all", description="文件类型筛选")
    show_hidden: bool = Field(False, description="是否显示以 . 开头的隐藏文件与目录")


class WorkspaceBrowserPrefsPayload(BaseModel):
    include_subdirs: Optional[bool] = Field(None, description="搜索时是否包含子目录")
    type_filter: Optional[str] = Field(None, description="文件类型筛选")
    show_hidden: Optional[bool] = Field(None, description="是否显示以 . 开头的隐藏文件与目录")


def _workspace_browser_prefs_redis_key(user_id: int) -> str:
    return f"{WORKSPACE_BROWSER_PREFS_REDIS_PREFIX}{user_id}"


def _sanitize_workspace_browser_prefs(
    raw: WorkspaceBrowserPrefsPayload | WorkspaceBrowserPrefs | Dict[str, Any] | None,
) -> WorkspaceBrowserPrefs:
    include_subdirs = True
    type_filter = "all"
    show_hidden = False
    if raw is not None:
        if isinstance(raw, dict):
            include_subdirs = raw.get("include_subdirs", True)
            type_filter = raw.get("type_filter", "all")
            show_hidden = raw.get("show_hidden", False)
        else:
            include_subdirs = getattr(raw, "include_subdirs", True)
            type_filter = getattr(raw, "type_filter", "all")
            show_hidden = getattr(raw, "show_hidden", False)
    if not isinstance(include_subdirs, bool):
        include_subdirs = True
    if not isinstance(show_hidden, bool):
        show_hidden = False
    type_filter = str(type_filter or "all").strip().lower()
    if type_filter not in WORKSPACE_BROWSER_TYPE_FILTERS:
        type_filter = "all"
    return WorkspaceBrowserPrefs(
        include_subdirs=include_subdirs,
        type_filter=type_filter,
        show_hidden=show_hidden,
    )


@router.get(
    "/browser-prefs",
    response_model=StandardResponse[WorkspaceBrowserPrefs],
    summary="获取当前用户的工作空间浏览偏好",
)
async def get_workspace_browser_prefs(
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    redis = await get_redis()
    if not redis:
        return StandardResponse(data=WorkspaceBrowserPrefs())

    user_id = int(user_info["user_id"])
    key = _workspace_browser_prefs_redis_key(user_id)
    try:
        raw = await redis.get(key)
    except Exception as e:
        logger.error("Failed to get workspace browser prefs from Redis: %s", e)
        return StandardResponse(data=WorkspaceBrowserPrefs())

    if not raw:
        return StandardResponse(data=WorkspaceBrowserPrefs())

    try:
        decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        parsed = json.loads(decoded)
        prefs = _sanitize_workspace_browser_prefs(parsed)
    except Exception as e:
        logger.warning("Failed to parse workspace browser prefs JSON: %s", e)
        prefs = WorkspaceBrowserPrefs()

    return StandardResponse(data=prefs)


@router.put(
    "/browser-prefs",
    response_model=StandardResponse[WorkspaceBrowserPrefs],
    summary="保存当前用户的工作空间浏览偏好",
)
async def save_workspace_browser_prefs(
    body: WorkspaceBrowserPrefsPayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    redis = await get_redis()
    if not redis:
        raise HTTPException(status_code=503, detail="Redis 服务不可用")

    user_id = int(user_info["user_id"])
    key = _workspace_browser_prefs_redis_key(user_id)

    existing = WorkspaceBrowserPrefs()
    try:
        raw = await redis.get(key)
        if raw:
            decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            existing = _sanitize_workspace_browser_prefs(json.loads(decoded))
    except Exception as e:
        logger.warning("Failed to read existing workspace browser prefs: %s", e)

    merged = WorkspaceBrowserPrefs(
        include_subdirs=body.include_subdirs if body.include_subdirs is not None else existing.include_subdirs,
        type_filter=body.type_filter if body.type_filter is not None else existing.type_filter,
        show_hidden=body.show_hidden if body.show_hidden is not None else existing.show_hidden,
    )
    prefs = _sanitize_workspace_browser_prefs(merged)

    try:
        await redis.set(key, prefs.model_dump_json())
    except Exception as e:
        logger.error("Failed to save workspace browser prefs to Redis: %s", e)
        raise HTTPException(status_code=500, detail="保存浏览偏好失败")

    return StandardResponse(data=prefs, message="浏览偏好已保存")


class FileMoveRequest(BaseModel):
    path: Optional[str] = Field(None, description="待移动的文件或目录绝对路径（与 ref 二选一）")
    ref: Optional[str] = Field(None, description="待移动项资源标识，优先于 path")
    target_dir: Optional[str] = Field(None, description="目标父目录绝对路径")
    target_ref: Optional[str] = Field(None, description="目标父目录资源标识，优先于 target_dir")


class FileMoveResponse(BaseModel):
    path: str
    name: str
    is_dir: bool
    mtime: float


@router.post(
    "/move-entry",
    response_model=StandardResponse[FileMoveResponse],
    summary="移动工作空间文件或文件夹到指定目录",
)
async def move_fs_entry(
    body: FileMoveRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    source_input = await _require_target_path(body.ref, body.path, user_info, db)
    target_input = await _require_target_path(
        body.target_ref, body.target_dir, user_info, db
    )
    source = _assert_mutable_entry_path(source_input, user_info)
    if not os.path.lexists(source):
        raise HTTPException(status_code=404, detail="源文件或目录不存在。")
    # 公共目录是平台只读资源：admin 删除它们是「永久删除」，但移动等于把公共资源搬进私有工作区，
    # 软链按其逻辑所在父目录判定，防止把公共目录内的运维软链搬进私有工作区。
    is_symlink_entry = os.path.islink(source)
    if is_public_fs_path(_logical_entry_target(source)):
        raise HTTPException(status_code=403, detail="公共目录为只读资源，不支持移动；请使用「复制到我的目录」。")

    # 团队空间同理，而且后果更重：move 是「搬走」不是「复制」，有写权限的成员把共享文件移进
    # 自己的私有工作区后，其他成员就再也看不到它了。跨空间移动也会绕过两边各自的授权。
    # 团队文件只允许在**同一个空间内**移动；移出请用「复制到我的目录」。
    # 软链按逻辑存放位置（父目录）判定是否属于团队空间，绝不跟随链接目标绕过跨边界拦截。
    team_move_scope: Optional[tuple[str, str, int]] = None
    team_target_rel: Optional[str] = None
    if _is_logical_team_entry(source):
        source_scope = await _resolve_team_grant_scope(
            db, _logical_entry_target(source), user_info
        ) if is_symlink_entry else await _resolve_team_grant_scope(db, source, user_info)
        # 先把相对路径归一化再查 scope（兼容管理员传相对路径 `team/<slug>/sub`），
        # 同时保持「先判跨空间 403，再判目标写权限」的准确错误提示顺序。
        normalized_target_probe = (
            normalize_fs_path(target_input) or normalize_under_base(target_input) or target_input
            if target_input
            else ""
        )
        target_scope = (
            await _resolve_team_grant_scope(db, normalized_target_probe, user_info)
            if normalized_target_probe
            else None
        )
        if (
            not source_scope
            or not target_scope
            or source_scope[0] != target_scope[0]
        ):
            raise HTTPException(
                status_code=403,
                detail="团队文件只能在同一个空间内移动；移出请使用「复制到我的目录」。",
            )
        if not is_symlink_entry:
            team_move_scope = source_scope
            team_target_rel = target_scope[1]

    target_dir = _resolve_writable_dir_path(target_input, user_info)
    if not os.path.isdir(target_dir):
        raise HTTPException(status_code=400, detail="目标路径不是目录。")
    if _is_any_trash_path(target_dir, user_info):
        raise HTTPException(status_code=403, detail="不能移动到回收站内，请使用删除操作。")
    if not is_fs_admin(user_info):
        assert_path_writable(os.path.realpath(target_dir), user_info)

    norm_source = os.path.normpath(source)
    norm_target_dir = os.path.normpath(target_dir)
    if os.path.dirname(norm_source) == norm_target_dir:
        raise HTTPException(status_code=400, detail="目标目录与当前所在目录相同。")
    if not is_symlink_entry and os.path.isdir(norm_source) and (
        norm_target_dir == norm_source or norm_target_dir.startswith(norm_source + os.sep)
    ):
        raise HTTPException(status_code=400, detail="不能将目录移动到自身或其子目录中。")

    basename = os.path.basename(norm_source)
    destination = os.path.normpath(os.path.join(norm_target_dir, basename))
    if os.path.lexists(destination):
        raise HTTPException(status_code=409, detail=f"目标目录已存在同名项：{basename}")

    # 跨边界移动必须与反向对称：私有 → 团队空间绝不放行（含私有目录里指向团队空间的软链）。
    if is_team_fs_path(norm_target_dir) and not _is_logical_team_entry(norm_source):
        raise HTTPException(
            status_code=403,
            detail="个人工作区的文件不能直接移入团队空间；请使用「复制到团队空间」后自行删除原件。",
        )
    if is_public_fs_path(norm_target_dir):
        raise HTTPException(
            status_code=403,
            detail="公共目录为只读资源，不支持移入；如需发布请联系管理员。",
        )
    _assert_not_reserved_team_entry_name(norm_target_dir, basename)
    _assert_not_team_versions_path(destination)
    if (
        basename in HIDDEN_PRIVATE_ROOT_DIR_NAMES
        and _is_user_workspace_root_dir(norm_target_dir)
    ):
        raise HTTPException(
            status_code=400,
            detail=f"「{basename}」是沙箱内部保留目录名，移动后无法在文件浏览器中展示，请先改名。",
        )

    # 团队双向边界检查与目标落点写权限检查必须在**搬运之前**。
    is_dir_entry = os.path.isdir(norm_source) and not is_symlink_entry
    await _assert_team_entry_mutable(norm_source, user_info, db, is_dir=is_dir_entry)
    await _assert_team_destination_writable(destination, user_info, db, is_dir=is_dir_entry)

    try:
        moved_versions = await run_in_threadpool(
            _move_entry_with_versions_sync,
            norm_source,
            norm_target_dir,
            basename,
            is_dir=is_dir_entry,
            is_symlink=is_symlink_entry,
        )
        destination = os.path.normpath(os.path.join(norm_target_dir, basename))
        stat = os.lstat(destination) if os.path.islink(destination) else os.stat(destination)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=f"目标目录已存在同名项：{basename}") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"移动失败: {exc}") from exc

    # 团队空间：授权是按**路径字符串**挂在目录上的，移动必须同步迁移整棵子树的 `rel_path`。
    if team_move_scope:
        space_id, old_rel, owner_user_id = team_move_scope
        new_rel = f"{team_target_rel}/{basename}" if team_target_rel else basename
        try:
            my_uid = int(user_info.get("user_id") or user_info.get("id") or 0)
        except (TypeError, ValueError):
            my_uid = 0
        allow_readonly_change = is_fs_admin(user_info) or (
            bool(my_uid) and int(owner_user_id) == my_uid
        )
        if old_rel and new_rel != old_rel:
            try:
                affected, changed_count, has_non_user = await _migrate_team_grants_for_path_change(
                    db,
                    space_id,
                    old_rel,
                    new_rel,
                    allow_readonly_change=allow_readonly_change,
                )
                await db.commit()
            except Exception as exc:
                await db.rollback()
                await run_in_threadpool(
                    _revert_entry_move_sync,
                    destination,
                    os.path.dirname(norm_source),
                    basename,
                    moved_versions,
                    is_dir=is_dir_entry,
                )
                if isinstance(exc, HTTPException):
                    raise
                raise HTTPException(
                    status_code=500,
                    detail=f"移动失败：目录授权路径同步失败，已回退本次移动: {exc}",
                ) from exc
            await _invalidate_team_grant_caches(
                affected, changed_count, has_non_user, owner_user_id
            )

    _invalidate_usage_cache(norm_source)
    _invalidate_usage_cache(destination)
    return StandardResponse(
        data=FileMoveResponse(
            path=destination,
            name=basename,
            is_dir=os.path.isdir(destination) and not os.path.islink(destination),
            mtime=stat.st_mtime,
        )
    )


class BatchDownloadRequest(BaseModel):
    paths: List[str] = Field(
        default_factory=list, max_length=200, description="要打包下载的文件或目录路径列表"
    )
    refs: List[str] = Field(
        default_factory=list,
        max_length=200,
        description="要打包下载的资源标识列表（优先于 paths，二者可混用）",
    )
    archive_name: Optional[str] = Field(None, max_length=120, description="可选的压缩包显示文件名")
    include_hidden: bool = Field(
        False,
        description="打包目录时是否包含以 . 开头的隐藏文件与目录（仍排除 .git 与平台内部保留项）",
    )


def _cleanup_temp_file(path: str) -> None:
    try:
        if path and os.path.lexists(path):
            os.remove(path)
    except OSError:
        pass


def _assert_no_symlink_escape(path: str, user_info: Dict[str, Any]) -> str:
    """校验路径解引用（realpath）后仍落在授权范围内，拒绝软链把读取引向沙箱之外。

    普通用户在工作区里放一个指向 `.env`、宿主卷或其他挂载点的软链时，`assert_path_allowed`
    会命中「逻辑挂载路径」分支、放行**未解引用**的路径；随后 `os.path.isfile` / `open` /
    `zf.write` 都会跟随软链读到 `data/` 之外的内容。这里再做一次真实路径归属校验。

    平台官方帮助文档（服务根下的直连 .md，公共 docs 里以软链形式暴露）按既有口径放行，
    平台技能根（skills）也属公共可读资源。
    """
    if not path:
        raise HTTPException(status_code=400, detail="非法路径。")
    if is_public_runtime_help_path(path):
        return path
    real_path = os.path.realpath(path)
    scope_roots = [os.path.realpath(root) for root in get_allowed_fs_roots(user_info)]
    skills_root = get_platform_skills_root()
    if skills_root:
        scope_roots.append(os.path.realpath(skills_root))
    if not any(real_path == root or real_path.startswith(root + os.sep) for root in scope_roots):
        raise HTTPException(
            status_code=403,
            detail="安全越权拦截：符号链接指向授权范围之外，已拒绝访问。",
        )
    return path


class _CleanupFileResponse(FileResponse):
    """下载结束（正常 / 416 / 客户端断连）后必定清理临时文件。

    starlette 的 `FileResponse` 只会在正常发完 body 后执行 `background`：Range 不可满足时
    提前 `return` 416、客户端中途断开时 `send` 抛异常，这两条路径都不会执行 background，
    `/tmp/workspace_dl_*.zip` 会永久残留（单次畸形 Range 就能钉住一个最大 500MB 的包）。
    """

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[override]
        try:
            await super().__call__(scope, receive, send)
        finally:
            _cleanup_temp_file(self.path)


def _can_zip_dir_recurse(path: str, user_info: Dict[str, Any]) -> bool:
    """批量下载的**目录**剪枝口径：团队空间用「可进入」，其余用严格读。

    只授权 `a/b/docs` 的成员选中 `a` 打包时，`a`、`a/b` 只是授权前缀的祖先目录：
    按严格读口径会被剪掉，最终得到一个空 ZIP（review H7）。按「可进入」放行后，
    其下的**文件**仍逐个走 `_can_zip_recurse` 严格判定，不会多打一份未授权内容。
    """
    if is_team_fs_path(path):
        return is_team_path_allowed(path, user_info)
    return _can_zip_recurse(path, user_info)


def _can_zip_recurse(path: str, user_info: Dict[str, Any]) -> bool:
    """批量下载递归时的逐条白名单。

    顶层源路径只过了一次 `assert_path_allowed`，而团队空间的「可进入」语义会放行
    授权前缀的**祖先目录**（为了让只授权 `/docs` 的成员能点进空间根）。把这种放行
    当成「可递归读取」，会让成员选中空间根 / 团队根后把未授权目录甚至整个
    `data/team` 打包走。团队路径必须用严格口径（`_team_permission` 非空）。
    """
    if is_team_fs_path(path):
        return is_runtime_path_allowed(path, user_info)
    return is_path_allowed(path, user_info)


@router.post(
    "/batch-download",
    summary="打包下载多个文件或目录（ZIP）",
)
async def batch_download_files(
    body: BatchDownloadRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    if len(body.paths) + len(body.refs) > 200:
        raise HTTPException(status_code=413, detail="单次最多选择 200 个文件或目录。")

    # ref 与 path 可混用：ref 先解析成绝对路径，之后与 path 走完全相同的鉴权与打包逻辑。
    raw_sources: List[str] = []
    for raw_ref in body.refs:
        resolved = await _resolve_ref_or_path(raw_ref, None, user_info, db)
        if resolved:
            raw_sources.append(resolved)
    raw_sources.extend(body.paths)

    resolved_sources: List[str] = []
    seen_sources: set[str] = set()
    for raw_path in raw_sources:
        safe = assert_path_allowed(raw_path, user_info)
        safe = _assert_no_symlink_escape(safe, user_info)
        norm_safe = os.path.normpath(safe)
        if norm_safe in seen_sources:
            continue
        if not os.path.exists(norm_safe):
            raise HTTPException(status_code=404, detail=f"路径不存在：{os.path.basename(norm_safe) or norm_safe}")
        seen_sources.add(norm_safe)
        resolved_sources.append(norm_safe)

    if not resolved_sources:
        raise HTTPException(status_code=400, detail="请至少选择一个可下载的文件或目录。")

    def _build_zip_sync() -> str:
        tmp_fd, tmp_path = tempfile.mkstemp(prefix="workspace_dl_", suffix=".zip")
        os.close(tmp_fd)
        total_files = 0
        total_bytes = 0
        used_arcnames: set[str] = set()

        def _unique_arcname(candidate: str) -> str:
            clean = candidate.replace("\\", "/").lstrip("/")
            if clean not in used_arcnames:
                used_arcnames.add(clean)
                return clean
            trailing_slash = "/" if clean.endswith("/") else ""
            stem_path = clean[:-1] if trailing_slash else clean
            base, ext = os.path.splitext(stem_path)
            for idx in range(1, 1000):
                alt = f"{base}_{idx}{ext}{trailing_slash}"
                if alt not in used_arcnames:
                    used_arcnames.add(alt)
                    return alt
            return f"{base}_{uuid.uuid4().hex[:6]}{ext}{trailing_slash}"

        try:
            written_entries = 0
            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for src in resolved_sources:
                    base_label = os.path.basename(src) or "workspace"
                    # 直接选中的文件已通过 assert_path_allowed 校验（兼容公共 docs 下的官方软链文档）
                    if os.path.isfile(src):
                        if is_forbidden_platform_skill_path(src, user_info):
                            continue
                        from app.utils.fs_versions import is_versions_path as _is_versions_path_top

                        if _is_versions_path_top(src):
                            # 历史副本只经 `/fs/versions` 三个受控接口访问：批量下载是旁路，
                            # 一旦放行就等于绕过版本审计与保留策略（review H7）。
                            # 与目录递归里的处理保持一致：**跳过这一条**而不是整批失败——
                            # 用户勾了 10 个文件，只因其中一个落在 `.versions` 就让整批 403，
                            # 既没有可行动提示，也让人以为打包功能坏了。
                            logger.info("[fs] 批量下载跳过历史副本文件: %s", src)
                            continue
                        # 顶层单文件同样要过严格读口径：入口那次 `assert_path_allowed`
                        # 对团队路径是「可进入」语义，不能当成可读（review H7）。
                        if not _can_zip_recurse(src, user_info):
                            continue
                        size = os.path.getsize(src)
                        total_files += 1
                        total_bytes += size
                        if total_files > BATCH_DOWNLOAD_MAX_FILES:
                            raise HTTPException(
                                status_code=413,
                                detail=f"打包文件数超出上限（{BATCH_DOWNLOAD_MAX_FILES} 个），请分批下载。",
                            )
                        if total_bytes > BATCH_DOWNLOAD_MAX_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail=f"打包总大小超出上限（{_format_size_limit(BATCH_DOWNLOAD_MAX_BYTES)}），请分批下载。",
                            )
                        zf.write(src, _unique_arcname(base_label))
                        written_entries += 1
                    elif os.path.isdir(src):
                        has_any = False
                        for walk_root, dirs, files in os.walk(src, followlinks=False):
                            dirs[:] = [
                                d
                                for d in sorted(dirs)
                                if (
                                    not d.startswith(".")
                                    or (
                                        body.include_hidden
                                        and not _is_always_hidden_dot_name(d)
                                        and d != ".git"
                                    )
                                )
                                and not os.path.islink(os.path.join(walk_root, d))
                                and not is_forbidden_platform_skill_path(os.path.join(walk_root, d), user_info)
                                # 递归必须按「严格读」口径逐目录剪枝：团队空间里
                                # `is_path_allowed` 会为「授权前缀的祖先目录」放行（可进入语义），
                                # 拿它判断递归就会把未授权的兄弟目录/其他空间一起打包。
                                # `is_runtime_path_allowed` 只认「这条路径本身被授权覆盖」，
                                # 与 AI 的 Glob/Grep 回退同一条线。
                                and _can_zip_dir_recurse(os.path.join(walk_root, d), user_info)
                            ]
                            for fname in sorted(files):
                                if fname.startswith(".") and (
                                    not body.include_hidden
                                    or _is_always_hidden_dot_name(fname)
                                ):
                                    continue
                                fpath = os.path.join(walk_root, fname)
                                # 目录内软链一律跳过：目录本身已通过 _assert_no_symlink_escape 的
                                # realpath 校验，任何内部软链都可能是通往外部的跳板。
                                if os.path.islink(fpath):
                                    continue
                                if is_forbidden_platform_skill_path(fpath, user_info):
                                    continue
                                from app.utils.fs_versions import is_versions_path as _is_versions_path

                                if _is_versions_path(fpath):
                                    continue
                                if not _can_zip_recurse(fpath, user_info):
                                    continue
                                size = os.path.getsize(fpath)
                                total_files += 1
                                total_bytes += size
                                if total_files > BATCH_DOWNLOAD_MAX_FILES:
                                    raise HTTPException(
                                        status_code=413,
                                        detail=f"打包文件数超出上限（{BATCH_DOWNLOAD_MAX_FILES} 个），请分批下载。",
                                    )
                                if total_bytes > BATCH_DOWNLOAD_MAX_BYTES:
                                    raise HTTPException(
                                        status_code=413,
                                        detail=f"打包总大小超出上限（{_format_size_limit(BATCH_DOWNLOAD_MAX_BYTES)}），请分批下载。",
                                    )
                                rel = os.path.relpath(fpath, src).replace("\\", "/")
                                zf.write(fpath, _unique_arcname(f"{base_label}/{rel}"))
                                has_any = True
                                written_entries += 1
                        if not has_any:
                            # 空目录保留目录条目且走去重，避免多选同名空目录写入重复 ZipInfo
                            zf.writestr(_unique_arcname(f"{base_label}/"), "")
                            written_entries += 1
            if written_entries == 0:
                raise HTTPException(status_code=400, detail="选中的项目中没有可打包下载的文件。")
            return tmp_path
        except Exception:
            _cleanup_temp_file(tmp_path)
            raise

    zip_path = await run_in_threadpool(_build_zip_sync)
    raw_name = (body.archive_name or "").strip()
    if not raw_name:
        if len(resolved_sources) == 1:
            raw_name = f"{os.path.basename(resolved_sources[0]) or 'workspace'}.zip"
        else:
            raw_name = f"workspace-files-{len(resolved_sources)}.zip"
    if not raw_name.lower().endswith(".zip"):
        raw_name = f"{raw_name}.zip"
    safe_download_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", raw_name)

    return _CleanupFileResponse(
        zip_path,
        media_type="application/zip",
        filename=safe_download_name,
        content_disposition_type="attachment",
    )


class WorkspaceUsageResponse(BaseModel):
    total_bytes: int = Field(0, description="当前用户工作区已用总字节数（不含回收站）")
    file_count: int = Field(0, description="当前用户工作区文件总数（不含回收站）")
    trash_bytes: int = Field(0, description="回收站占用字节数")
    trash_count: int = Field(0, description="回收站顶层条目数")
    upload_max_bytes: int = Field(DEFAULT_UPLOAD_MAX_BYTES, description="单文件上传大小上限（字节）")


def _compute_workspace_usage_sync(private_root: str) -> Dict[str, int]:
    total_bytes = 0
    file_count = 0
    trash_bytes = 0
    trash_count = 0
    if not os.path.isdir(private_root):
        return {
            "total_bytes": 0,
            "file_count": 0,
            "trash_bytes": 0,
            "trash_count": 0,
        }

    norm_root = os.path.normpath(private_root)
    trash_root = os.path.normpath(os.path.join(norm_root, TRASH_DIR_NAME))
    for walk_root, dirs, files in os.walk(norm_root, followlinks=False):
        norm_walk = os.path.normpath(walk_root)
        in_trash = norm_walk == trash_root or norm_walk.startswith(trash_root + os.sep)
        if norm_walk == trash_root:
            trash_count = sum(1 for n in dirs if not n.startswith(".")) + sum(
                1 for n in files if not n.startswith(".")
            )
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(walk_root, d))]
        for fname in files:
            if in_trash and fname == TRASH_META_FILENAME:
                continue
            fpath = os.path.join(walk_root, fname)
            if os.path.islink(fpath):
                continue
            try:
                fsize = os.path.getsize(fpath)
            except OSError:
                continue
            if in_trash:
                trash_bytes += fsize
            else:
                total_bytes += fsize
                file_count += 1

    return {
        "total_bytes": total_bytes,
        "file_count": file_count,
        "trash_bytes": trash_bytes,
        "trash_count": trash_count,
    }


@router.get(
    "/usage",
    response_model=StandardResponse[WorkspaceUsageResponse],
    summary="获取当前用户工作空间容量与上传配额信息",
)
async def get_workspace_usage(
    refresh: bool = Query(False, description="是否忽略短缓存强制重算"),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    private_root = get_user_private_workspace_root(user_info)
    upload_max_bytes = _workspace_upload_max_bytes()
    if not private_root:
        return StandardResponse(data=WorkspaceUsageResponse(upload_max_bytes=upload_max_bytes))

    # 缓存键必须与 _invalidate_usage_cache()（经 _resolve_owner_workspace_root 得到的 realpath）同口径，
    # 否则 data 根为软链时写入的缓存永远失效不掉，容量统计会一直停在旧值。
    norm_root = os.path.normpath(os.path.realpath(private_root))
    now = time.monotonic()
    cached = _workspace_usage_cache.get(norm_root)
    if not refresh and cached and (now - cached[0]) < USAGE_CACHE_TTL_SECONDS:
        stats = cached[1]
    else:
        stats = await run_in_threadpool(_compute_workspace_usage_sync, norm_root)
        _workspace_usage_cache[norm_root] = (now, stats)

    return StandardResponse(
        data=WorkspaceUsageResponse(
            total_bytes=stats["total_bytes"],
            file_count=stats["file_count"],
            trash_bytes=stats["trash_bytes"],
            trash_count=stats["trash_count"],
            upload_max_bytes=upload_max_bytes,
        )
    )
