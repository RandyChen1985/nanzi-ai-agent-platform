"""文件系统浏览/预览的用户级访问控制（公共目录 + 本人私有工作区）。"""
from __future__ import annotations

import os
import re
import logging
import uuid
from functools import lru_cache
from typing import Any, BinaryIO

from fastapi import HTTPException

from app.utils.fs_paths import get_data_base_dir, normalize_under_base

logger = logging.getLogger(__name__)

PUBLIC_DATA_SUBDIRS: tuple[str, ...] = ("branding", "skills", "docs")
PUBLIC_RUNTIME_FILE_NAMES: tuple[str, ...] = ("FAQ.md", "README.md")
USER_WORKSPACE_RESERVED_DIR_NAMES = frozenset(
    {
        "docs",
        "projects",
        "uploads",
        "sandbox",
        ".trash",
        "skills",
        "sessions",
    }
)
SESSION_DIR_NAME_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
UPLOAD_NAME_ALLOCATION_ATTEMPTS = 100


def sanitize_upload_storage_name(filename: str | None) -> str:
    """清理路径分隔符与控制字符，保留可读原名；清洗后为空或点目录名则回落 upload。"""
    raw_name = str(filename or "").replace("/", "_").replace("\\", "_")
    clean_name = re.sub(r"[\x00-\x1f\x7f]", "_", raw_name).strip()
    if not clean_name or clean_name in {".", ".."}:
        return "upload"
    return clean_name


MAX_FILENAME_UTF8_BYTES = 255


def _truncate_utf8_prefix(text: str, max_bytes: int) -> str:
    """按 UTF-8 字节上限安全截断字符串，绝不截断多字节字符中间。"""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def truncate_filename_utf8(
    filename: str,
    *,
    prefix: str = "",
    suffix: str = "",
    max_bytes: int = MAX_FILENAME_UTF8_BYTES,
) -> str:
    """拼接 ``prefix + stem + suffix + ext`` 并确保总 UTF-8 字节数不超过 ``max_bytes``。

    Linux EXT4/XFS/overlayfs 单段文件名硬上限为 255 字节：当原文件名本身已接近 255 字节，
    重名上传追加 ``_xxxx``、移入回收站追加 ``<ts>_<hex>_`` 或回收站恢复追加 ``_restoredN``
    都会超过 255 字节触发 ``ENAMETOOLONG``（500），造成合法文件“建得出、删不掉”。
    """
    stem, extension = os.path.splitext(filename)
    overhead = len(prefix.encode("utf-8")) + len(suffix.encode("utf-8"))
    ext_bytes = len(extension.encode("utf-8"))
    # 若扩展名自身异常过长导致留不下 stem，退化为整体按单串截断
    if overhead + ext_bytes >= max_bytes:
        keep = max(1, max_bytes - overhead)
        return f"{prefix}{_truncate_utf8_prefix(filename, keep)}{suffix}"
    max_stem_bytes = max(1, max_bytes - overhead - ext_bytes)
    safe_stem = _truncate_utf8_prefix(stem, max_stem_bytes) or "f"
    return f"{prefix}{safe_stem}{suffix}{extension}"


def build_upload_storage_name(filename: str | None, suffix: str | None = None) -> str:
    """保留可读原名，仅清理路径/控制字符，并追加短唯一后缀（重名时才用）。"""
    clean_name = sanitize_upload_storage_name(filename)
    short_suffix = (suffix or uuid.uuid4().hex[:4]).strip()
    return truncate_filename_utf8(clean_name, suffix=f"_{short_suffix}")


def _create_upload_file(directory: str, storage_name: str) -> tuple[str, BinaryIO] | None:
    """排他创建（``xb``）；名字已被占用时返回 None，绝不覆盖已有文件。"""
    path = os.path.normpath(os.path.join(directory, storage_name))
    try:
        return path, open(path, "xb")
    except (FileExistsError, IsADirectoryError):
        # 同名目录占位也算重名：此时应改名写入，而不是把 OSError 抛给调用方变成 500。
        return None


def open_upload_storage_file(directory: str, filename: str | None) -> tuple[str, BinaryIO]:
    """原子地分配上传文件名：默认保留原文件名，仅在重名时追加短后缀。

    绝大多数上传不会重名，直接用原名对两端都更友好：用户在文件浏览器里看到的就是
    自己上传的名字，AI 侧拿到的路径也是可读真名；只有确实冲突时才回退到
    ``原名_xxxx.ext``，并由 ``"xb"`` 的排他创建保证已有文件永不被覆盖。
    """
    initial_name = truncate_filename_utf8(sanitize_upload_storage_name(filename))
    created = _create_upload_file(directory, initial_name)
    if created is not None:
        return created

    for _ in range(UPLOAD_NAME_ALLOCATION_ATTEMPTS):
        # 基于已截断的 initial_name 派生重名后缀，保证与首次尝试共享同一扩展名语义
        created = _create_upload_file(directory, build_upload_storage_name(initial_name))
        if created is not None:
            return created
    raise FileExistsError("无法为上传文件分配唯一存储名")


def get_platform_skills_root() -> str | None:
    """Platform skills directory (Docker: data/skills, local dev: ~/.agents/skills)."""
    try:
        from app.core.config import settings

        raw = getattr(settings, "SKILLS_DIR", None)
    except Exception:
        return None
    if not raw:
        return None
    skills_root = os.path.normpath(os.path.abspath(str(raw)))
    if os.path.isdir(skills_root):
        return skills_root
    return None


def is_fs_admin(user_info: dict[str, Any] | None) -> bool:
    if not user_info:
        return False
    return str(user_info.get("role") or "").strip().lower() == "admin"


def canonical_fs_path(path: str) -> str:
    """路径比较与授权判定的唯一口径：绝对化 → 解引用软链 → normpath。

    浏览列表里下发的 ``path`` 全部来自 ``normalize_fs_path()``（已解引用），
    任何拿未解引用路径（例如直接拼接出来的 ``agent_workspaces/<user_key>``）与之比较的地方，
    在 data 根或工作区根是软链的部署上都会静默失配——表现为回收站入口消失、
    工作区整片被误判只读。比较两侧都过这个函数，就不会再踩。
    """
    return os.path.normpath(os.path.realpath(str(path or "")))


def get_public_data_roots(base: str | None = None) -> list[str]:
    data_base = base or get_data_base_dir()
    roots: list[str] = []
    for name in PUBLIC_DATA_SUBDIRS:
        candidate = os.path.normpath(os.path.join(data_base, name))
        if os.path.isdir(candidate):
            roots.append(candidate)
    return sorted(set(roots))


def get_public_fs_roots(base: str | None = None) -> list[str]:
    """Public browse roots: data subdirs plus configured platform skills dir.

    两点口径要求，缺一个都会让「公共资源」直接错给用户看：

    1. **同名根只留一个，``SKILLS_DIR`` 优先**。本地开发或 ``data/skills`` 未挂载时，
       ``SKILLS_DIR`` 会回退到 ``~/.agents/skills``，此时 ``data/skills``（空占位）与技能库
       同名，不去重的话列表里会并排出现两个都叫 ``skills`` 的目录，用户只能靠点进去猜。
    2. **返回 realpath**。列表/可写判定拿到的路径都经 ``normalize_fs_path()`` 解引用过软链，
       这里不过一遍 realpath，data 根是软链时公共根会与授权判定全线失配。
    """
    roots: list[str] = []
    seen_names: set[str] = set()
    skills_root = get_platform_skills_root()
    if skills_root:
        canonical_skills = canonical_fs_path(skills_root)
        roots.append(canonical_skills)
        seen_names.add(os.path.basename(canonical_skills))
    for root in get_public_data_roots(base):
        canonical = canonical_fs_path(root)
        name = os.path.basename(canonical)
        if name in seen_names:
            continue
        seen_names.add(name)
        roots.append(canonical)
    return sorted(set(roots))


def get_public_runtime_file_targets() -> list[str]:
    """Return exact application-root files exposed through public read links."""
    project_root = get_public_runtime_help_root()
    return [os.path.join(project_root, name) for name in PUBLIC_RUNTIME_FILE_NAMES]


def get_user_private_workspace_root(user_info: dict[str, Any] | None) -> str | None:
    if not user_info:
        return None
    from app.services.ai.runtime.agentscope.workspace import (
        default_workspace_root,
        extract_workspace_identity,
        resolve_workspace_user_key,
    )

    user_id, user_name = extract_workspace_identity(user_info=user_info)
    if user_id is None:
        return None
    user_key = resolve_workspace_user_key(user_id=user_id, user_name=user_name)
    # 统一 realpath 口径：列表/search/可写判定里的目标路径都经 `normalize_fs_path()` 解引用过软链，
    # 这里不解引用的话，data 根或 agent_workspaces 是软链的部署会与目录内条目失配
    # （表现为「我的目录」不出现回收站入口、整片目录被误判只读；前端 user_workspace_root 也来自这里）。
    return canonical_fs_path(os.path.join(default_workspace_root(), user_key))


def get_user_uploads_dir(user_info: dict[str, Any] | None) -> str | None:
    """用户会话附件目录：agent_workspaces/{user_key}/uploads（仅本人可访问）。"""
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return None
    return os.path.normpath(os.path.join(private_root, "uploads"))


def get_user_docs_dir(user_info: dict[str, Any] | None) -> str | None:
    """用户文档目录：agent_workspaces/{user_key}/docs（AI 默认落盘，跨会话共享）。"""
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return None
    return os.path.normpath(os.path.join(private_root, "docs"))


def get_user_projects_dir(user_info: dict[str, Any] | None) -> str | None:
    """用户项目目录：agent_workspaces/{user_key}/projects（成套工程，跨会话共享）。"""
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return None
    return os.path.normpath(os.path.join(private_root, "projects"))


def get_user_sessions_dir(user_info: dict[str, Any] | None) -> str | None:
    """用户会话目录容器：agent_workspaces/{user_key}/sessions。"""
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return None
    return os.path.normpath(os.path.join(private_root, "sessions"))


def is_session_dir_name(name: str) -> bool:
    """判断目录名是否为会话 ID（sessions/ 下或旧版用户根下的直接子目录）。"""
    cleaned = str(name or "").strip()
    if not cleaned or cleaned in USER_WORKSPACE_RESERVED_DIR_NAMES:
        return False
    return bool(SESSION_DIR_NAME_RE.match(cleaned)) or cleaned.startswith("conv_")


def is_session_workdir_path(user_root: str, target_path: str) -> bool:
    """判断目标路径是否为可自动创建的会话工作目录（含旧版平铺路径）。"""
    norm_target = os.path.normpath(target_path)
    norm_root = os.path.normpath(user_root)
    if not norm_target.startswith(norm_root + os.sep):
        return False
    rel = os.path.relpath(norm_target, norm_root)
    parts = rel.split(os.sep)
    if len(parts) == 2 and parts[0] == "sessions" and is_session_dir_name(parts[1]):
        return True
    if len(parts) == 1 and is_session_dir_name(parts[0]):
        return True
    return False


def get_user_sandbox_dir(user_info: dict[str, Any] | None) -> str | None:
    """用户 SQLite 临时沙箱目录：agent_workspaces/{user_key}/sandbox（仅本人可访问）。"""
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return None
    return os.path.normpath(os.path.join(private_root, "sandbox"))


def get_allowed_fs_roots(user_info: dict[str, Any] | None) -> list[str]:
    """可访问根集合（canonical、物理目录不重复）。

    公共根用 `get_public_access_roots()` 而不是展示用的 `get_public_fs_roots()`：
    后者同名只留一个，若拿来当访问集合，回退场景下 `data/skills` 会变成
    「判定为公共但读不到」（`is_public_fs_path` 为 True、`is_path_allowed` 为 False），
    点进去直接 403。逻辑别名只进判定集合（`get_public_path_prefixes`），不进这里，
    否则「授权根汇总」（文件选择器 / 聊天抽屉）会把同一物理目录列两遍。
    """
    data_base = get_data_base_dir()
    if is_fs_admin(user_info):
        return [data_base]

    roots = get_public_access_roots(data_base)
    private_root = get_user_private_workspace_root(user_info)
    if private_root:
        roots.append(private_root)
    # 文件选择器 / 聊天抽屉要能看到团队根；只有拿得到任一空间快照时才追加，
    # 判定本身仍走 `is_team_path_allowed`（`is_path_allowed` / `is_runtime_path_allowed`
    # 里的团队分支都在通用根循环之前，这里只是「根汇总」的展示口径）。
    if _team_spaces_acl(user_info):
        roots.append(get_team_root())
    return sorted(set(roots))


def _canonical_runtime_path(path: str, base: str | None = None) -> str:
    """Resolve runtime paths without applying legacy workspace-prefix aliases."""
    raw_path = str(path or "")
    data_base = os.path.normpath(base or get_data_base_dir())
    if raw_path == "/app/data":
        raw_path = data_base
    elif raw_path.startswith("/app/data/"):
        raw_path = os.path.join(data_base, raw_path.removeprefix("/app/data/"))
    return os.path.normpath(os.path.realpath(os.path.abspath(raw_path)))


def get_public_runtime_help_root() -> str:
    """Return the service application root whose direct ``*.md`` files are help sources."""
    return os.path.realpath(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))


def is_public_runtime_help_path(path: str) -> bool:
    """Allow only a canonical, direct child Markdown file under the service root."""
    normalized = _canonical_runtime_path(path)
    root = get_public_runtime_help_root()
    return (
        os.path.dirname(normalized) == root
        and os.path.basename(normalized).endswith(".md")
    )


def get_public_runtime_help_files() -> list[str]:
    """List existing direct service-root Markdown files exposed as read-only help."""
    root = get_public_runtime_help_root()
    try:
        names = os.listdir(root)
    except OSError:
        return []

    files: list[str] = []
    for name in sorted(names):
        if not name.endswith(".md"):
            continue
        candidate = _canonical_runtime_path(os.path.join(root, name))
        if is_public_runtime_help_path(candidate) and os.path.isfile(candidate):
            files.append(candidate)
    return sorted(set(files))


def _is_path_within_root(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def resolve_platform_skill_id_for_path(path: str) -> str | None:
    """把路径归属到平台技能根下的第一段目录名，也就是**技能 id**。

    ``settings.SKILLS_DIR`` 下的目录名就是技能 id：``skill_resolver._scan_skill_dir`` 直接
    用 ``item``（目录名）解析 Frontmatter（``_parse_skill_frontmatter(item, ...)`` →
    ``meta["id"] = item``），注入器与 ``build_skill_attachment_hint`` 也都按
    ``os.path.join(settings.SKILLS_DIR, skill_id, "SKILL.md")`` 拼路径。

    与"沙箱技能副本目录名"必须区分开：``sandbox/skills-<令牌>/.seed`` 下的目录名由
    AgentScope 按 SKILL.md 的 ``name`` 生成（历史会话快照曾用 ``sanitize(name)`` 且带
    ``_1`` 后缀），跟技能 id 无关。这里只认平台技能根，且只比**第一段完整目录名**
    （不做前缀匹配），``alpha_1`` / 非 ASCII 目录名不会被 "alpha" 误伤。
    """
    skills_root = get_platform_skills_root()
    if not skills_root:
        return None
    normalized = _canonical_runtime_path(path)
    real_root = os.path.realpath(skills_root)
    if not _is_path_within_root(normalized, real_root):
        return None
    relative = os.path.relpath(normalized, real_root)
    if relative in (os.curdir, os.pardir) or relative.startswith(os.pardir + os.sep):
        return None
    first_segment = relative.split(os.sep, 1)[0]
    return first_segment or None


@lru_cache(maxsize=512)
def _is_platform_skill_enabled_snapshot(
    skill_md_path: str,
    _mtime_ns: int,
    _size: int,
    _ctime_ns: int,
    _inode: int,
) -> bool:
    """读判定用的 enabled 快照。

    缓存键除 mtime + size 外还带 ctime + inode：``cp -p`` / 备份恢复可以故意保留前两者，
    只有“内容变过”的 ctime 与换过文件的 inode 才能兜住 enabled 已翻转仍命中旧值的边界。
    """
    from app.utils.skill_metadata import is_skill_enabled, parse_skill_frontmatter

    meta = parse_skill_frontmatter(os.path.basename(os.path.dirname(skill_md_path)), skill_md_path)
    return is_skill_enabled(meta)


def _is_sandbox_skills_snapshot_path(path: str, user_info: dict[str, Any] | None) -> bool:
    """路径是否落在用户私有工作区下的 `.seed` 沙箱技能快照目录（sandbox/skills*）。

    容器回退 `.seed` 模式时会把历史布局副本写入 `<user_workdir>/sandbox/skills-<layout>/.seed/`，
    禁用技能后旧快照可能滞留；非管理员不得经文件浏览器或原生 Read/Glob/Grep 读取该内部目录。
    """
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return False
    normalized = _canonical_runtime_path(path)
    real_private = os.path.realpath(private_root)
    if not _is_path_within_root(normalized, real_private):
        return False
    rel = os.path.relpath(normalized, real_private).replace("\\", "/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    return (
        len(parts) >= 2
        and parts[0].casefold() == "sandbox"
        and (
            parts[1].casefold() == "skills"
            or parts[1].casefold().startswith("skills-")
        )
    )


def _legacy_personal_skill_seed_platform_id(
    path: str, user_info: dict[str, Any] | None
) -> str | None:
    """历史个人技能根 ``<workspace>/skills/.seed/<skill_id>`` 里的**公共技能副本** ID。

    K8s 早期把 AgentScope 的公共+个人整体 seed 到个人技能根；其中与当前公共技能同 ID
    的目录在列表里已被当作公共副本排除。读守卫同样要把它们视为平台技能，否则禁用
    后用户还能从文件浏览器/原生 Read 读到旧副本。仅在 ID 当前仍是平台技能时认，避免
    把用户同 ID 的合法个人 .seed 技能误封。
    """
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return None
    normalized = _canonical_runtime_path(path)
    real_private = os.path.realpath(private_root)
    if not _is_path_within_root(normalized, real_private):
        return None
    parts = [
        p
        for p in os.path.relpath(normalized, real_private).replace("\\", "/").split("/")
        if p not in ("", ".")
    ]
    if len(parts) < 3 or parts[0].casefold() != "skills" or parts[1].casefold() != ".seed":
        return None
    from app.services.ai.skill_resolver import platform_skill_id_set

    return parts[2] if parts[2] in platform_skill_id_set() else None


def _is_legacy_personal_skill_seed_subtree(
    path: str, user_info: dict[str, Any] | None
) -> bool:
    """是否位于本人技能根的历史 ``.seed`` 子树（含目录本身）。

    仅按单个平台技能 ID 识别不够：用户可以先改名/移动 ``.seed`` 这个父目录，
    让所有后代路径都失去 ``.seed`` 特征，从而绕开历史副本读守卫。该目录只作为
    AgentScope 的历史快照使用，个人技能接口有平铺优先的回退读取，不需要通过
    文件浏览器改写它；因此对非管理员整棵子树保持只读，避免重命名绕过。
    """
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return False
    normalized = _canonical_runtime_path(path)
    real_private = os.path.realpath(private_root)
    if not _is_path_within_root(normalized, real_private):
        return False
    parts = [
        p
        for p in os.path.relpath(normalized, real_private).replace("\\", "/").split("/")
        if p not in ("", ".")
    ]
    return (
        len(parts) >= 2
        and parts[0].casefold() == "skills"
        and parts[1].casefold() == ".seed"
    )


def is_forbidden_platform_skill_path(
    path: str,
    user_info: dict[str, Any] | None,
) -> bool:
    """路径是否落在当前不可读的公共技能目录下（管理员恒为 False）。

    两条不可读来源：当前账号被权限侧 ``forbidden_skills`` 禁用（同步判定，fail-open，
    见 ``policy.is_platform_skill_id_forbidden``），或技能自身 ``enabled: false``。
    后者此前只在聊天筛选/技能工作台生效，技能根仍在公共可读根里，普通用户可从
    文件浏览器或原生 Read/Glob/Grep 直接读到禁用技能的 SKILL.md 与脚本，构成绕过；
    所以必须与 forbidden 在同一个读判定里收口。
    同时封堵私有工作区下 `sandbox/skills*` 内部 `.seed` 沙箱快照目录的直接读取。
    """
    if is_fs_admin(user_info):
        return False
    if _is_sandbox_skills_snapshot_path(path, user_info):
        from app.services.ai.skills.platform_admin import can_manage_platform_skills

        return not can_manage_platform_skills(user_info)
    skill_id = _legacy_personal_skill_seed_platform_id(path, user_info)
    if not skill_id:
        skill_id = resolve_platform_skill_id_for_path(path)
    if not skill_id:
        return False
    # 页面管理与文件访问都必须认同一个 `element:skills:admin`：否则非系统 admin
    # 在技能工作台能打开禁用技能，一到文件浏览器 / 原生工具却又被误锁。
    # 放在确认“确实是平台技能路径”之后，绝大多数非技能路径不必进权限缓存。
    from app.services.ai.skills.platform_admin import can_manage_platform_skills

    if can_manage_platform_skills(user_info):
        return False
    from app.services.ai.skills.policy import is_platform_skill_id_forbidden

    if is_platform_skill_id_forbidden(skill_id, user_info):
        return True

    skills_root = get_platform_skills_root()
    if not skills_root:
        return False
    skill_md_path = os.path.join(os.path.realpath(skills_root), skill_id, "SKILL.md")
    try:
        stat = os.stat(skill_md_path)
    except OSError:
        # 没 SKILL.md 的技能在列表里按 enabled 默认 true 处理，这里保持同口径。
        return False
    return not _is_platform_skill_enabled_snapshot(
        skill_md_path,
        stat.st_mtime_ns,
        stat.st_size,
        stat.st_ctime_ns,
        stat.st_ino,
    )


def is_runtime_path_allowed(
    path: str,
    user_info: dict[str, Any] | None,
) -> bool:
    """Strictly authorize a path already destined for a native runtime tool.

    Unlike the browser/API compatibility resolver, this function never
    rewrites arbitrary absolute paths containing ``agent_workspaces/``.
    Authorization is evaluated against the same canonical path passed to the
    native file tool.
    """
    normalized = _canonical_runtime_path(path)
    if (
        normalized in get_public_runtime_file_targets()
        or is_public_runtime_help_path(normalized)
    ):
        return True
    # 被禁公共技能必须在白名单之前收口：技能根整体是公共可读根，
    # 只看白名单等于把被禁技能的正文继续暴露给 Read/Glob/Grep。
    if is_forbidden_platform_skill_path(normalized, user_info):
        return False
    # 团队空间：必须在下面的通用授权根循环之前收口，否则团队根会放行整片 `data/team`。
    # 必须直接用 `_is_path_within_root(normalized, get_team_root())`，严禁调用会走
    # `normalize_under_base` 别名重写的 `is_team_fs_path`（否则他方团队空间下的
    # `agent_workspaces/` 子目录会被重映射从而跳过团队 ACL 并落入下方通用根放行）。
    team_root = os.path.realpath(get_team_root())
    if _is_path_within_root(normalized, team_root):
        from app.utils.fs_versions import is_versions_path

        # `.versions` 历史副本对 AI 读侧一律拒绝，admin / owner 也不例外
        if is_versions_path(normalized):
            return False
        # 团队总根 `data/team` 本身不作为运行时扫描/读入口，避免递归跨空间泄漏
        if normalized == team_root:
            return False
        if is_fs_admin(user_info):
            return True
        return _team_permission(normalized, user_info) is not None
    return any(
        _is_path_within_root(normalized, os.path.realpath(root))
        for root in get_allowed_fs_roots(user_info)
        if os.path.realpath(root) != team_root
    )


def is_shared_file_read_allowed(
    resolved_path: str,
    user_info: dict[str, Any] | None,
) -> bool:
    """同步判定全局共享目录（data/uploads、data/generated_files）是否属于当前用户或当前会话。

    平台 ``read_file`` 与 AgentScope 主运行时原生 ``Read`` 共用这一份白名单，避免两处口径分裂：
    管理员可读；普通用户只放行当前会话授权/当轮附件、本人头像目录、本人产物目录、
    以及当前会话已发布的共享产物 ``data/generated_files/<32hex>/<file>``（禁读 manifest.json）。
    """
    data_base = os.path.realpath(get_data_base_dir())
    uploads_root = os.path.realpath(os.path.join(data_base, "uploads"))
    generated_root = os.path.realpath(os.path.join(data_base, "generated_files"))
    # 只对共享目录本身生效：调用方（原生 Read）会把它当兜底放行入口，绝不能凭管理员身份
    # 放行任意宿主路径（如 /etc/passwd）。管理员的 data 根本来已由 is_runtime_path_allowed 放行。
    in_shared_roots = (
        resolved_path == uploads_root
        or resolved_path.startswith(uploads_root + os.sep)
        or resolved_path == generated_root
        or resolved_path.startswith(generated_root + os.sep)
    )
    if not in_shared_roots:
        return False
    if is_fs_admin(user_info):
        return True
    if user_info is None:
        return False

    raw_uid = user_info.get("user_id")
    if raw_uid in (None, ""):
        raw_uid = user_info.get("id")
    uid_str = str(raw_uid or "").strip()

    try:
        from app.core.context import get_current_agent_context

        ctx = get_current_agent_context()
        if ctx is not None:
            for item in list(getattr(ctx, "authorized_attachment_paths", None) or []) + list(
                getattr(ctx, "current_turn_attachment_paths", None) or []
            ):
                candidate = str(item or "").strip()
                if not candidate:
                    continue
                if os.path.realpath(candidate) == resolved_path:
                    return True
                for prefix in ("/app/data/uploads/", "/static/uploads/"):
                    if not candidate.startswith(prefix):
                        continue
                    rel = candidate[len(prefix) :].replace("\\", "/").strip("/")
                    parts = [part for part in rel.split("/") if part not in ("", ".")]
                    if not parts or any(part == ".." for part in parts):
                        continue
                    mapped = os.path.realpath(os.path.join(uploads_root, *parts))
                    if (
                        mapped == uploads_root or mapped.startswith(uploads_root + os.sep)
                    ) and mapped == resolved_path:
                        return True
                    if len(parts) == 1:
                        flat = os.path.realpath(os.path.join(uploads_root, parts[0]))
                        if flat == resolved_path:
                            return True
            if (
                (resolved_path == generated_root or resolved_path.startswith(generated_root + os.sep))
                and os.path.basename(resolved_path).casefold() != "manifest.json"
            ):
                for url in list(getattr(ctx, "published_download_urls", None) or []):
                    m = re.search(
                        r"/api/v1/chat/generated-files/([0-9a-f]{32})(?:[/?#]|$)",
                        str(url or ""),
                        re.IGNORECASE,
                    )
                    if not m:
                        continue
                    art_dir = os.path.realpath(os.path.join(generated_root, m.group(1)))
                    if resolved_path.startswith(art_dir + os.sep):
                        return True
    except Exception:
        pass

    if uid_str and (resolved_path == uploads_root or resolved_path.startswith(uploads_root + os.sep)):
        own_avatar_dir = os.path.realpath(os.path.join(uploads_root, "avatars", uid_str))
        if resolved_path == own_avatar_dir or resolved_path.startswith(own_avatar_dir + os.sep):
            return True

    if resolved_path == generated_root or resolved_path.startswith(generated_root + os.sep):
        if os.path.basename(resolved_path).casefold() == "manifest.json":
            return False
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                extract_workspace_identity,
                resolve_workspace_user_key,
            )

            uid_val, uname_val = extract_workspace_identity(user_info=user_info)
            if uid_val is not None:
                user_key = resolve_workspace_user_key(user_id=uid_val, user_name=uname_val)
                own_gen_dir = os.path.realpath(os.path.join(generated_root, user_key))
                if resolved_path == own_gen_dir or resolved_path.startswith(own_gen_dir + os.sep):
                    return True
        except Exception:
            pass
    return False


def is_runtime_path_writable(
    path: str,
    user_info: dict[str, Any] | None,
) -> bool:
    """AI（原生 Write/Edit）能否写这条路径。

    - 本人私有工作区：可写；
    - 团队空间：只有该路径本身被**写**授权覆盖才可写（走 `_team_permission`，
      因此「根上 write + 深层 read」的收窄语义在这里同样成立；祖先目录不可写）；
    - 历史副本目录 `.versions` 与回收站 `.trash` 及团队总根 `data/team`：一律不可写；
    - 其余一律不可写（公共目录、他人工作区、data 根）。
    """
    if not path:
        return False
    normalized = _canonical_runtime_path(path)
    team_root = os.path.realpath(get_team_root())
    if _is_path_within_root(normalized, team_root):
        from app.utils.fs_versions import is_versions_path

        if normalized == team_root:
            return False
        if is_versions_path(normalized):
            return False
        rel_from_team = os.path.relpath(normalized, team_root)
        parts = [p for p in rel_from_team.split(os.sep) if p and p != "."]
        # `data/team/<slug>/.trash`（含其下任意路径）禁止 AI 直接写入或篡改
        if len(parts) >= 2 and _is_team_trash_rel("/".join(parts[1:])):
            return False
        if is_fs_admin(user_info):
            # 与 HTTP 侧 `is_path_writable()` 的 admin 分支对齐（见 is_runtime_path_allowed），
            # 放行具体团队空间子路径与已存在的团队空间根目录 `data/team/<slug>`（供 Office
            # 文档写工具校验 target_dir），同时禁止在团队总根 `data/team/` 下直接建普通文件。
            return len(parts) >= 2 or os.path.isdir(normalized)
        return _team_permission(normalized, user_info) == "write"
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return False
    if not _is_path_within_root(normalized, os.path.realpath(private_root)):
        return False
    if not is_fs_admin(user_info):
        if _is_sandbox_skills_snapshot_path(normalized, user_info):
            return False
        if _is_legacy_personal_skill_seed_subtree(normalized, user_info):
            return False
        if _legacy_personal_skill_seed_platform_id(normalized, user_info):
            return False
    return True


def is_fs_virtual_root(path: str | None, base: str | None = None) -> bool:
    """是否「授权根汇总」目标：空 path，或指向 data 根本身。

    逻辑前缀与真实路径都认：`get_data_base_dir()` 已统一 realpath，但旧书签、外部集成
    仍可能给未解引用的 `<repo>/data` 这类逻辑路径；只认真实路径会让 `prefer=*` 的
    空值短路失效，并把「data 根」当成一个普通目录去鉴权。
    """
    data_base = base or get_data_base_dir()
    if not path:
        return True
    if os.path.normpath(path) == os.path.normpath(data_base):
        return True
    return canonical_fs_path(path) == canonical_fs_path(data_base)


def normalize_fs_path(path: str, base: str | None = None) -> str | None:
    normalized = normalize_under_base(path, base or get_data_base_dir())
    if normalized:
        # Resolve symlink components before checking authorization boundaries.
        return os.path.normpath(os.path.realpath(normalized))

    skills_root = get_platform_skills_root()
    if not skills_root:
        return None

    raw_path = str(path or "")
    if raw_path.startswith("/app/data/skills/"):
        raw_path = os.path.join(get_data_base_dir(), "skills", raw_path.removeprefix("/app/data/skills/"))
    elif raw_path == "/app/data/skills":
        data_skills = os.path.join(get_data_base_dir(), "skills")
        if os.path.isdir(data_skills):
            return os.path.normpath(os.path.realpath(data_skills))

    # 与 `get_public_fs_roots()` 同口径：技能根可能是软链（~/.agents/skills），
    # 不解引用的话这里返回 None，公共技能目录会整片变成「无权访问」。
    real_skills_root = canonical_fs_path(skills_root)
    candidate = os.path.realpath(os.path.abspath(raw_path))
    if candidate == real_skills_root or candidate.startswith(real_skills_root + os.sep):
        return os.path.normpath(candidate)

    if not os.path.isabs(raw_path):
        slash_rel = raw_path.replace("\\", "/")
        parts = slash_rel.split("/")
        if any(part == ".." for part in parts):
            return None
        trimmed = slash_rel[2:] if slash_rel.startswith("./") else slash_rel
        if not trimmed or trimmed.startswith("/"):
            return None
        joined = os.path.normpath(
            os.path.realpath(os.path.join(real_skills_root, trimmed))
        )
        if joined == real_skills_root or joined.startswith(real_skills_root + os.sep):
            return joined
    return None


def is_public_fs_path(path: str | None, base: str | None = None) -> bool:
    """判断路径是否属于公共目录（branding, skills, docs 等平台公共资源）。"""
    if not path:
        return False
    data_base = base or get_data_base_dir()
    prefixes = get_public_path_prefixes(data_base)
    under_base = normalize_under_base(path, data_base)
    if under_base:
        # 逻辑前缀与解引用后的真实路径都试：软链部署下前缀集合是真实路径，只看 under_base 永不命中。
        for candidate in (under_base, canonical_fs_path(under_base)):
            for root in prefixes:
                if candidate == root or candidate.startswith(root + os.sep):
                    return True

    normalized = normalize_fs_path(path, base)
    if not normalized:
        return False
    for root in get_public_path_prefixes(base):
        if normalized == root or normalized.startswith(root + os.sep):
            return True
    return False


def get_public_path_prefixes(base: str | None = None) -> list[str]:
    """判定「这条路径算不算公共资源」用的前缀集合（逻辑路径与真实路径**两套都在**）。

    与 `get_public_fs_roots()` 的区别：后者是**展示**用的根列表，同名只保留一个；
    这里要把 data 下所有公共子目录都算上（包括与 `SKILLS_DIR` 同名的空占位）。
    否则回退场景（本地开发 / data/skills 未挂载）下 `data/skills` 会被判成非公共：
    管理员看它的删除菜单从「永久删除」变成「移入回收站」，点下去又被保护逻辑 400。

    为什么两套口径都留：data 根是软链时，`under_base` 这类逻辑路径（旧书签、外部集成拼的
    `<repo>/data/docs/...`）与真实路径不是同一个字符串。只留真实路径会把「公共目录里挂的
    软链」整片判成无权访问（`data/docs/platform -> 外部目录` 这条能力是代码里明写支持的）；
    只留逻辑路径则在软链部署下把授权根比空。无软链时两套字符串相同，set 自动合并。
    """
    raw_roots = list(get_public_data_roots(base))
    skills_root = get_platform_skills_root()
    if skills_root:
        raw_roots.append(skills_root)
    roots: list[str] = []
    for root in raw_roots:
        roots.append(os.path.normpath(root))
        roots.append(canonical_fs_path(root))
    return sorted(set(roots))


def get_public_access_roots(base: str | None = None) -> list[str]:
    """可访问公共根（canonical、**不按名字去重**，但不含逻辑别名）。

    与两个兄弟函数的区别：
    - `get_public_fs_roots()`：展示用，同名只留一个（`data/skills` 会被 SKILLS_DIR 顶掉）；
    - `get_public_path_prefixes()`：判定用，逻辑路径与真实路径两套都留；
    - 本函数：授权用，真实路径一套、物理目录不重复——直接塞双口径会让「授权根汇总」
      （文件选择器 / 聊天抽屉）把同一目录列两遍。
    """
    roots = [canonical_fs_path(root) for root in get_public_data_roots(base)]
    skills_root = get_platform_skills_root()
    if skills_root:
        roots.append(canonical_fs_path(skills_root))
    return sorted(set(roots))


#: 历史副本目录名（与 `fs_versions.TEAM_VERSIONS_DIR_NAME` 同值）。
#: 这里只用于**便宜的字符串预筛**，真正的判定仍由 `fs_versions.is_versions_path()` 做——
#: 它需要解软链并反查空间根，而 `/fs/list` 逐条调用 `is_path_writable()`，不能每条都付这个代价。
VERSIONS_DIR_SEGMENT = (os.sep + ".versions").casefold()
TEAM_ROOT_DIR_NAME = "team"
#: 团队空间回收站目录名（`<data>/team/<slug>/.trash`）。
#: 只有所有者 / 平台管理员能看能还原（规格 §7），因此它必须在判定层收口，
#: 不能只靠「列表里不渲染」——成员直接拼路径仍会走 `is_team_path_allowed`。
TEAM_TRASH_DIR_NAME = ".trash"


def _is_team_trash_rel(rel: str) -> bool:
    """`rel` 是否落在空间回收站里（大小写不敏感）。

    为什么不能直接比原串：macOS(APFS) / Windows 上 `.TRASH` 与 `.trash` 是**同一个目录**，
    而 `realpath` 不会把大小写改回来。判定若区分大小写，成员手拼 `.../.TRASH/...`
    就能列出、预览、写入别人删掉的文件——规格 §7 要求「成员手拼路径必须 403」。
    """
    lowered = str(rel or "").casefold()
    prefix = TEAM_TRASH_DIR_NAME.casefold()
    return lowered == prefix or lowered.startswith(prefix + "/")


def get_team_root(base: str | None = None) -> str:
    """团队空间根：`<data>/team`。

    刻意**不放进** `PUBLIC_DATA_SUBDIRS`：公共根的 `is_public_fs_path()` 身上挂着
    「列表只读标 / 管理员永久删除 / 禁止移动 / scope=public 搜索」四件事，混进来会击穿
    「公共=只读」这个不变量。
    """
    return canonical_fs_path(os.path.join(base or get_data_base_dir(), TEAM_ROOT_DIR_NAME))


def is_team_fs_path(path: str | None) -> bool:
    if not path:
        return False
    normalized = normalize_fs_path(path)
    if not normalized:
        return False
    root = get_team_root()
    return normalized == root or normalized.startswith(root + os.sep)


def assert_not_reserved_team_entry_name(parent: str, name: str | None) -> None:
    """团队目录里禁止落成与保留目录同名的条目（`.versions` / `.trash`）。

    只对团队目标生效：私有工作区里叫 `.versions` 的文件只是个被列表隐藏的普通文件，
    不值得为它改全局命名规则。而团队空间里同名**文件**会把该空间的覆盖写历史整体打死
    （见 upload 端点里的说明），同名**目录**则会顶掉回收站/历史目录本身。

    放在这里而不是端点里：写团队空间的入口现在有两处（HTTP 上传/复制、AI 工具
    ``copy_to_team_space``），保留名是数据模型的约束，不该由入口各自抄一份。
    """
    if not is_team_fs_path(parent):
        return
    from app.utils.fs_versions import TEAM_VERSIONS_DIR_NAME

    # 只比**最后一段**：上传时 `file.filename` 可能带路径前缀（`"a/.versions"`），
    # 整串比较会被绕过——最终落盘用的却是 `basename`，于是团队目录里真的出现一个叫
    # `.versions` 的普通文件，该空间此后每次覆盖写都在 makedirs 上 500 且删不掉。
    normalized = os.path.basename(str(name or "").replace("\\", "/")).strip().casefold()
    if normalized in {TEAM_TRASH_DIR_NAME.casefold(), TEAM_VERSIONS_DIR_NAME.casefold()}:
        raise HTTPException(
            status_code=400,
            detail=f"「{name}」是团队空间的保留名称（回收站 / 历史副本），不能用作文件名。",
        )


def _team_spaces_acl(user_info: dict[str, Any] | None) -> dict[str, Any]:
    acl = (user_info or {}).get("fs_acl") or {}
    spaces = acl.get("spaces")
    return spaces if isinstance(spaces, dict) else {}


def resolve_team_shorthand(
    relative: str, user_info: dict[str, Any] | None
) -> str | None:
    """把「`<空间名>` / `<slug>` + 相对路径」这种简写解析成团队目录的绝对路径。

    为什么需要：AI 在回复里给用户的文件链接，常写成 `share_space/元旦PPT/README.md`
    （空间展示名当第一段），而聊天里的链接会被渲染成
    `/fs/preview?path=share_space/…`。后端按相对路径只会在本人 docs / 会话目录里找，
    找不到就落到「安全越权拦截：无权访问其他用户的私有目录或非授权路径」——
    文件明明就在团队空间里、右侧面板也打得开，用户只会以为权限坏了。

    **只在当前用户的授权快照里找**：快照只含他有权限的空间，所以这个函数既不需要查库，
    也不会把别人的空间名当成可解析目标（解析不到就当普通相对路径处理）。
    """
    text = str(relative or "").replace("\\", "/").strip()
    if not text or text.startswith("/") or ":" in text.split("/", 1)[0]:
        return None
    head, _, rest = text.partition("/")
    wanted = head.strip().casefold()
    if not wanted:
        return None
    team_root = get_team_root()
    for entry in _team_spaces_acl(user_info).values():
        if not isinstance(entry, dict):
            continue
        slug = str(entry.get("slug") or "")
        name = str(entry.get("name") or "")
        if not slug:
            continue
        if wanted not in {slug.casefold(), name.casefold()}:
            continue
        candidate = os.path.join(team_root, slug, *[p for p in rest.split("/") if p])
        normalized = os.path.normpath(candidate)
        space_dir = os.path.join(team_root, slug)
        if not (normalized == space_dir or normalized.startswith(space_dir + os.sep)):
            return None
        return normalized
    return None


def split_team_path(path: str, user_info: dict[str, Any] | None) -> tuple[str, str] | None:
    """把绝对路径拆成 (space_id, rel_path)；不在任何已授权空间目录下时返回 None。

    rel_path 用 POSIX 分隔符、不带首尾斜杠，与 `fs_share_policy.normalize_rel_path` 同口径。
    """
    normalized = normalize_fs_path(path)
    if not normalized:
        return None
    root = get_team_root()
    if not (normalized == root or normalized.startswith(root + os.sep)):
        return None
    relative = os.path.relpath(normalized, root)
    parts = relative.split(os.sep)
    if not parts or parts[0] in ("", "."):
        return None
    space_dir, rest = parts[0], parts[1:]
    for space_id, entry in _team_spaces_acl(user_info).items():
        if entry.get("slug") == space_dir:
            return space_id, "/".join(part for part in rest if part not in ("", "."))
    return None


def _team_permission(path: str, user_info: dict[str, Any] | None) -> str | None:
    """该路径在团队空间内的有效权限（read / write / None）。

    必须走 `effective_permission`（最深前缀说了算），不能用「任一 write 前缀覆盖就算可写」：
    那样根上的 write 永远无法在更深目录用 read 收窄，"归档后只许看"的场景就没法配。
    """
    from app.services.fs_share_policy import effective_permission
    from app.utils.fs_versions import is_versions_path

    # `.versions` 必须在 owner 分支之前收口：历史副本只由备份模块生成，且只能经
    # `/fs/versions` 三个受控接口查看，任何角色（含所有者与管理员）都不允许直读直写。
    if is_versions_path(path):
        return None
    hit = split_team_path(path, user_info)
    if not hit:
        return None
    space_id, rel = hit
    entry = _team_spaces_acl(user_info).get(space_id) or {}
    # 所有者恒可读写（.versions 已在上方拒绝），不受任何目录授权影响：
    # 否则「把 /归档 授权给财务部只读」而所有者恰好在财务部时，他会在自己的空间里被降级成只读，
    # 一次误授权就能把空间锁死，只能进数据库救。
    if entry.get("owner"):
        return "write"
    # 团队回收站只对所有者 / 管理员开放（规格 §7「仅 owner/admin 可见可还原」）。
    # 根上的 write 授权会按前缀覆盖 `.trash`；不在判定层拦，成员直接拼
    # `.../team/<slug>/.trash` 就能列出、预览甚至下载别人删掉的文件。
    if _is_team_trash_rel(rel):
        return None
    try:
        return effective_permission(entry.get("prefixes") or {}, rel)
    except ValueError:
        logger.warning("[fs_acl] 团队路径非法，按无权限处理: %.120s", path)
        return None


def _granted_prefix_ancestor(prefixes: dict[str, Any], rel: str) -> bool:
    """`rel` 是否是某个已授权前缀的**祖先目录**（空串=空间根）。

    只用于「能不能点进去看」，不用于读内容：授权 `docs` 的成员必须能列空间根、能点进
    `docs`，但空间根与兄弟目录本身并没有读权限（`effective_permission` 对它们仍是 None）。
    """
    # 大小写敏感：Linux 上 `docs` 与 `DOCS` 是两个真实目录，把 `docs` 的授权前缀当
    # `DOCS` 的祖先会允许成员枚举同名异大小写目录。收窄防绕过的口径见 effective_permission。
    target = str(rel or "").strip("/")
    for prefix in prefixes:
        normalized_prefix = str(prefix or "").strip("/")
        if not normalized_prefix:
            # 空前缀 = 空间根授权，`_team_permission` 已经覆盖，这里不用再判
            continue
        if target == "" or normalized_prefix.startswith(target + "/"):
            return True
    return False


def is_team_path_allowed(path: str, user_info: dict[str, Any] | None) -> bool:
    """团队路径「**可见/可进入**」判定（列表、目录树、下钻用）。

    两条放行口径：

    1. 该路径被授权覆盖（`_team_permission` 非 None）；
    2. 该路径是某个授权前缀的**祖先目录**（空间根 / 中间层），即「遍历放行」。

    第 2 条是目录级授权主流程的前提：只授权 `/docs` 的成员若不能进空间根，UI 上「只读」
    的空间点进去就是 403，等于目录级授权不可用。

    注意：**读写内容**的判定不走这里——原生文件工具用 `is_runtime_path_allowed`（严格按
    `_team_permission`），写权限仍只看 `is_team_path_writable`（`== "write"`）。
    """
    from app.utils.fs_versions import is_versions_path

    if is_versions_path(path):
        return False
    if is_fs_admin(user_info):
        return True
    normalized = normalize_fs_path(path)
    if not normalized:
        return False
    # 团队根：只要快照里有任一空间就能列出（列表里再按空间过滤）
    if normalized == get_team_root():
        return bool(_team_spaces_acl(user_info))
    hit = split_team_path(normalized, user_info)
    if not hit:
        return False
    space_id, rel = hit
    entry = _team_spaces_acl(user_info).get(space_id) or {}
    # 回收站只给所有者（管理员已在函数开头的 `is_fs_admin` 分支放行）。
    # 否则「能进空间根 / 能写全空间」的成员可以直接拼路径看到别人的删除项。
    if _is_team_trash_rel(rel) and not entry.get("owner"):
        return False
    if _team_permission(normalized, user_info) is not None:
        return True
    # 所有者恒可读写整空间，其祖先目录自然也放行（.versions 已在顶部拒绝）
    if entry.get("owner"):
        return True
    return _granted_prefix_ancestor(entry.get("prefixes") or {}, rel)


def team_path_permission(path: str, user_info: dict[str, Any] | None) -> str | None:
    """团队路径的**内容权限**：只有该路径本身被授权覆盖才返回 read/write。

    与 `is_team_path_allowed()`（可进入语义，祖先目录也放行）刻意分开：列表项徽标
    用这个函数，否则「只授权 /docs」的成员会看到父目录标成只读，点进去却发现文件读不到。
    """
    from app.utils.fs_versions import is_versions_path

    if is_versions_path(path):
        return None
    if is_fs_admin(user_info):
        return "write"
    normalized = normalize_fs_path(path)
    if not normalized:
        return None
    return _team_permission(normalized, user_info)


def is_team_path_writable(path: str, user_info: dict[str, Any] | None) -> bool:
    from app.utils.fs_versions import is_versions_path

    if is_versions_path(path):
        return False
    if is_fs_admin(user_info):
        return True
    return _team_permission(path, user_info) == "write"


def is_path_allowed(path: str, user_info: dict[str, Any] | None) -> bool:
    data_base = get_data_base_dir()
    under_base = normalize_under_base(path, data_base)
    if is_public_runtime_help_path(path):
        return True
    normalized = normalize_fs_path(path)
    # `.versions` 校验必须同时检查解引用后的真实路径（normalized）：
    # 若仅对未解引用的原始 path 做字符串预筛，工作区内指向 `.versions` 的软链可绕过禁访。
    if (
        VERSIONS_DIR_SEGMENT in str(path or "").casefold()
        or (normalized and VERSIONS_DIR_SEGMENT in normalized.casefold())
    ):
        from app.utils.fs_versions import is_versions_path

        if is_versions_path(path) or (normalized and is_versions_path(normalized)):
            return False
    if is_fs_admin(user_info):
        # `normalized` 是**已解引用**的真实路径，`data_base` 可能仍是逻辑路径
        # （部署把 data 软链到别的盘、测试 monkeypatch 成别名路径）。两侧必须同口径比较，
        # 否则软链部署下管理员访问 data 内任意目录都会被判「安全越权」。
        data_root = canonical_fs_path(data_base)
        public_roots = [canonical_fs_path(r) for r in get_public_access_roots(data_base)]
        if normalized and (
            _is_path_within_root(normalized, data_base)
            or _is_path_within_root(normalized, data_root)
            or any(_is_path_within_root(normalized, root) for root in public_roots)
        ):
            return True
        # 仅当逻辑路径位于平台只读公共目录（如运维挂的 data/docs/platform 软链）时才允许解引用越出 data_base；
        # 严禁放行 agent_workspaces/ 或 team/ 下指向宿主机外部路径的符号链接。
        if under_base:
            prefixes = get_public_path_prefixes(data_base)
            for candidate in (under_base, canonical_fs_path(under_base)):
                for root in prefixes:
                    if candidate == root or candidate.startswith(root + os.sep):
                        return True
        return False

    # 0. 被禁公共技能：技能根整体是公共可读根，白名单会直接放行被禁技能的正文文件，
    #    所以这一步必须发生在白名单之前（管理员已在上面返回，不受影响）。
    #    必须同时校验原始 path、归一化后的 normalized 与逻辑路径 under_base：
    #    否则传入相对路径 "skills/<被禁id>/SKILL.md" 时，_canonical_runtime_path 按 cwd 解析
    #    会漏判，随后第 1 步用 normalized 命中公共允许根直接放行。
    if (
        is_forbidden_platform_skill_path(path, user_info)
        or (normalized and is_forbidden_platform_skill_path(normalized, user_info))
        or (under_base and is_forbidden_platform_skill_path(under_base, user_info))
    ):
        return False

    # 0.5 团队空间：`data/team/<slug>` 整片必须在这里收口。绝不能落到下面的通用授权根
    #     循环——`get_allowed_fs_roots` 里有团队根，循环会把整片 `data/team` 放行。
    if is_team_fs_path(path):
        return is_team_path_allowed(path, user_info)

    # 1. 检查物理规范化路径
    if normalized:
        for root in get_allowed_fs_roots(user_info):
            if normalized == root or normalized.startswith(root + os.sep):
                return True

    # 2. 检查逻辑挂载路径（仅支持只读公共目录如 data/docs 下运维软链至平台官方文档；
    #    严禁将用户可写的 private_root 纳入逻辑白名单，否则用户在沙箱内建 `ln -s /app/.env ...`
    #    会经逻辑前缀放行，导致任意宿主机文件读取与目录枚举）
    if under_base:
        if is_other_user_workspace_path(under_base, user_info):
            return False
        prefixes = get_public_path_prefixes()
        for candidate in (under_base, canonical_fs_path(under_base)):
            for root in prefixes:
                if candidate == root or candidate.startswith(root + os.sep):
                    return True

    return False


def assert_path_allowed(path: str, user_info: dict[str, Any] | None) -> str:
    data_base = get_data_base_dir()
    if not is_path_allowed(path, user_info):
        if not normalize_under_base(path, data_base) and not normalize_fs_path(path):
            raise HTTPException(
                status_code=403,
                detail="安全越权拦截：禁止访问安全根目录以外的文件系统空间。",
            )
        raise HTTPException(
            status_code=403,
            detail="安全越权拦截：无权访问其他用户的私有目录或非授权路径。",
        )
    normalized = normalize_fs_path(path)
    data_root = canonical_fs_path(data_base)
    admin_within_scope = bool(
        normalized
        and is_fs_admin(user_info)
        and (
            _is_path_within_root(normalized, data_base)
            or _is_path_within_root(normalized, data_root)
            or any(
                _is_path_within_root(normalized, canonical_fs_path(r))
                for r in get_public_access_roots(data_base)
            )
        )
    )
    if normalized and (
        admin_within_scope
        or any(normalized == r or normalized.startswith(r + os.sep) for r in get_allowed_fs_roots(user_info))
    ):
        return normalized
    under_base = normalize_under_base(path, data_base)
    if under_base:
        return under_base
    return normalized or path


def is_path_writable(path: str, user_info: dict[str, Any] | None) -> bool:
    """判断路径是否可写。

    - admin：路径在 data 根下（含公共目录）均可写。
    - 普通用户：仅允许写入本人 agent_workspaces 私有目录。
    - 团队空间：按快照有效权限判定；**历史副本目录 `.versions` 一律不可写**。
    """
    normalized = normalize_fs_path(path)
    if not normalized:
        return False
    # `.versions` 在 admin 分支之前收口：历史副本只由备份模块生成，谁都不能直接写。
    # 不在这里拦，`upload` / `create-entry` / `extract` / 移动目标这些走
    # `assert_path_writable()` 的入口就能往历史目录里塞文件，进而伪造「最新版本」。
    #
    # 先做**字符串**预筛再调 `is_versions_path()`：后者要解软链 + 反查空间根，
    # 而 `/fs/list` 对每个条目都会调一次 `is_path_writable()`，无差别地加上这一层
    # 等于给列表接口每条多一次 realpath。
    if VERSIONS_DIR_SEGMENT in normalized.casefold():
        from app.utils.fs_versions import is_versions_path

        if is_versions_path(normalized):
            return False
    if is_fs_admin(user_info):
        # 与 `is_path_allowed` 同口径：logic 路径与 realpath 两套都认，
        # 否则 data 根是软链时管理员连自己刚通过 `is_path_allowed` 的目录都会被判只读。
        data_base = get_data_base_dir()
        return _is_path_within_root(normalized, data_base) or _is_path_within_root(
            normalized, canonical_fs_path(data_base)
        )
    # 团队空间：按快照有效权限判定（同一 slug 下深层 read 可收窄根上的 write）。
    if is_team_fs_path(path):
        return is_team_path_writable(path, user_info)
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return False
    if not (normalized == private_root or normalized.startswith(private_root + os.sep)):
        return False
    if _is_sandbox_skills_snapshot_path(normalized, user_info):
        return False
    if _is_legacy_personal_skill_seed_subtree(normalized, user_info):
        return False
    if _legacy_personal_skill_seed_platform_id(normalized, user_info):
        return False
    return True


def assert_path_writable(path: str, user_info: dict[str, Any] | None) -> str:
    normalized = normalize_fs_path(path)
    if not normalized:
        raise HTTPException(
            status_code=403,
            detail="安全越权拦截：禁止访问安全根目录以外的文件系统空间。",
        )
    # 单独给一条提示：`.versions` 是团队文件覆盖前的历史副本，只由备份模块生成。
    # 混在「仅允许写入本人 AI 工作目录」里会让人以为是权限没配好。
    if VERSIONS_DIR_SEGMENT in normalized.casefold():
        from app.utils.fs_versions import is_versions_path

        if is_versions_path(normalized):
            raise HTTPException(
                status_code=403,
                detail=(
                    "团队空间的历史副本目录（.versions）不可写入：它只用于保存覆盖前的旧版本，"
                    "要回滚请用文件菜单里的「历史版本」。"
                ),
            )
    if not is_path_writable(normalized, user_info):
        raise HTTPException(
            status_code=403,
            detail="仅允许写入本人 AI 工作目录内的文件。",
        )
    return normalized


def resolve_parent_path(current_path: str, user_info: dict[str, Any] | None) -> str | None:
    data_base = get_data_base_dir()
    normalized = assert_path_allowed(current_path, user_info)
    if is_fs_admin(user_info):
        data_root = canonical_fs_path(data_base)
        if normalized == data_base or normalized == data_root:
            return None
        public_roots = [canonical_fs_path(r) for r in get_public_access_roots(data_base)]
        if normalized in public_roots and not (
            _is_path_within_root(normalized, data_base)
            or _is_path_within_root(normalized, data_root)
        ):
            return None
        parent = os.path.dirname(normalized)
        if parent == normalized:
            return None
        if (
            _is_path_within_root(parent, data_base)
            or _is_path_within_root(parent, data_root)
            or any(_is_path_within_root(parent, root) for root in public_roots)
        ):
            return parent
        return None

    allowed_roots = get_allowed_fs_roots(user_info)
    if normalized in allowed_roots:
        return None

    # 团队空间根（`<data>/team/<slug>`）视为一级根：它的上一级 `<data>/team` 只是所有
    # 空间的容器，既没有浏览价值（整片目录都会按未授权 403），`build_ref()` 也表达不出它，
    # 会让地址栏被迫回退成绝对路径（§13.5 不变量 2）。空间管理统一走 team-spaces 接口。
    if (
        is_team_fs_path(normalized)
        and normalized != get_team_root()
        and os.path.dirname(normalized) == get_team_root()
    ):
        return None

    parent = os.path.dirname(normalized)
    if parent in allowed_roots or is_path_allowed(parent, user_info):
        return parent
    return None


def is_other_user_workspace_path(path: str, user_info: dict[str, Any] | None) -> bool:
    """True when path is under agent_workspaces but not the current user's root."""
    normalized = normalize_fs_path(path)
    if not normalized:
        return False
    workspaces_root = canonical_fs_path(
        os.path.join(get_data_base_dir(), "agent_workspaces")
    )
    if not (normalized == workspaces_root or normalized.startswith(workspaces_root + os.sep)):
        return False
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return True
    return not (
        normalized == private_root or normalized.startswith(private_root + os.sep)
    )
