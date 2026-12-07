"""会话附件路径守卫（Review C8 的入口侧防线）。

背景：附件 `url` 是**前端自报字段**。`type=local_file` 没有任何认证含义，
而 Agent 侧会把它当成「服务器上的真实路径」写进提示词（"其真实的绝对路径是：…"），
模型随后用 Bash / 读文件工具去访问。因此只要有人手工构造请求，就能把
`/etc/passwd`、`/app/.env` 或**别人的工作区**塞进会话，既是路径探测，也是外发通道。

工具层（`executors/common.py` 的 `_within_data_base`、`document_paths.resolve_document_input_path`）
已经按数据根收窄了真正读取的位置，这里是**第二道**：在消息进入 pipeline / 落库之前，
把不可能是当前用户可读资源的附件条目直接摘掉，避免非法路径被写进会话历史与提示词。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Iterable

logger = logging.getLogger(__name__)

#: 这些类型的 `url` 不是文件系统路径，由各自的清洗逻辑负责（技能挂载 / 知识库）。
PASSTHROUGH_ATTACHMENT_TYPES = frozenset({"skill", "knowledge_base"})

#: 平台静态资源前缀：`/static/uploads/<name>` 映射到 `<data>/uploads/<name>`。
_STATIC_UPLOADS_PREFIX = "/static/uploads/"

#: 不指向服务器文件系统的 URL 形态直接放行（公网链接、平台静态资源、逻辑工作区 URI）。
_REMOTE_URL_PREFIXES = ("http://", "https://", "data:", "workspace://")

#: 必须强制走 ACL 校验的敏感相对路径前缀（无论目标是否存在，绝不盲放他人工作区或团队路径）。
_SENSITIVE_RELATIVE_PREFIXES = (
    "agent_workspaces",
    "team",
    "data/agent_workspaces",
    "data/team",
)


def _uploads_root() -> str:
    from app.utils.fs_access import get_data_base_dir

    return os.path.realpath(os.path.join(get_data_base_dir(), "uploads"))


def _extract_user_id_str(user_info: Dict[str, Any] | None) -> str:
    if not isinstance(user_info, dict):
        return ""
    raw_uid = user_info.get("user_id")
    if raw_uid in (None, ""):
        raw_uid = user_info.get("id")
    return str(raw_uid or "").strip()


def _is_sensitive_relative_path(raw: str) -> bool:
    """折叠 `.`、反斜杠与连续斜杠后判定是否指向敏感根（agent_workspaces / team）。"""
    parts = [
        part.lower()
        for part in raw.replace("\\", "/").split("/")
        if part not in ("", ".")
    ]
    if not parts:
        return False
    if parts[0] in ("agent_workspaces", "team"):
        return True
    if parts[0] == "data" and len(parts) >= 2 and parts[1] in ("agent_workspaces", "team"):
        return True
    # 拦截隐藏在任意子路径中的敏感工作区/团队段
    if any(part in ("agent_workspaces", "team") for part in parts):
        return True
    return False


def _is_candidate_in_sensitive_data_root(candidate: str, data_base: str) -> bool:
    """结合 `normalize_under_base` 的实际落点判断是否进入 `agent_workspaces` 或 `team`。"""
    if not candidate:
        return False
    real_cand = os.path.realpath(candidate)
    real_base = os.path.realpath(data_base)
    for sub in ("agent_workspaces", "team"):
        sub_root = os.path.realpath(os.path.join(real_base, sub))
        if real_cand == sub_root or real_cand.startswith(sub_root + os.sep):
            return True
    return False


def _is_static_uploads_parts_allowed(
    parts: list[str],
    user_info: Dict[str, Any] | None,
    *,
    source: str = "chat",
    trusted_urls: set[str] | None = None,
) -> bool:
    """校验 `/static/uploads/<parts>` 的访问归属（Review H2）。

    `/api/v1/chat/upload` 已将新会话附件全部落盘至 `agent_workspaces/<user_key>/uploads/`，
    全局 `data/uploads/` 仅含用户头像（`avatars/<uid>/...`）及历史遗留上传：
    - 管理员全部放行；
    - `avatars/<uid>/...` 仅允许本人（非管理员禁止伪造引用他人头像，即使出现在历史里）；
    - 其它路径仅允许管理员、服务端已持久化历史（`source == "context_step_history"`）或
      显式传入的 `trusted_urls`（防止普通用户在外部请求里伪造任意他人 `data/uploads/` 路径）。
    """
    if not parts or any(part == ".." for part in parts):
        return False
    try:
        from app.utils.fs_access import is_fs_admin

        if is_fs_admin(user_info):
            return True
    except Exception:
        return False

    uid_str = _extract_user_id_str(user_info)
    if parts[0].lower() == "avatars":
        return len(parts) >= 2 and bool(uid_str) and parts[1] == uid_str

    if source == "context_step_history":
        return True
    if trusted_urls:
        norm_rel = "/".join(parts)
        norm_url = _STATIC_UPLOADS_PREFIX + norm_rel
        if norm_url in trusted_urls or norm_rel in trusted_urls:
            return True
    return False


def _is_uploads_real_path_allowed(
    real: str,
    user_info: Dict[str, Any] | None,
    *,
    source: str = "chat",
    trusted_urls: set[str] | None = None,
) -> bool:
    """校验落入 `<data>/uploads` 真实磁盘路径的归属，复用与 `/static/uploads/` 同一口径。"""
    uploads_root = _uploads_root()
    if real == uploads_root:
        try:
            from app.utils.fs_access import is_fs_admin

            return is_fs_admin(user_info)
        except Exception:
            return False
    rel = os.path.relpath(real, uploads_root).replace("\\", "/")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    return _is_static_uploads_parts_allowed(
        parts, user_info, source=source, trusted_urls=trusted_urls
    )


def _is_real_path_allowed(real: str, user_info: Dict[str, Any] | None) -> bool:
    try:
        from app.utils.fs_access import (
            is_forbidden_platform_skill_path,
            is_path_allowed,
            is_team_fs_path,
        )
        from app.utils.fs_versions import is_versions_path

        if is_versions_path(real):
            return False
        if is_team_fs_path(real) and any(
            part.casefold() == ".trash" for part in real.replace("\\", "/").split("/")
        ):
            return False
        if is_forbidden_platform_skill_path(real, user_info):
            return False
        return is_path_allowed(real, user_info)
    except Exception:  # pragma: no cover - 判定异常时 fail-closed
        logger.debug("[attachments] 附件路径鉴权失败，按拒绝处理", exc_info=True)
        return False


def attachment_url_allowed(
    url: str,
    user_info: Dict[str, Any] | None,
    *,
    source: str = "chat",
    trusted_urls: set[str] | None = None,
) -> bool:
    """这条附件 `url` 是否可能指向当前用户可读的资源。

    放行规则（与 HTTP 侧 `is_path_allowed` 同口径，不再另立一套）：

    - 空串 / `http(s)://` / `data:` / `workspace://`：不指向服务器文件系统直接放行；
    - `/static/uploads/<path>`：校验无 `..` 穿越段并强制归属校验（仅管理员、本人头像、
      服务端历史 `context_step_history` 或显式 `trusted_urls` 放行）；
    - 其它 `/static/…`：禁止含 `..` 穿越段；
    - 相对路径：禁止含 `..` 穿越段；折叠 `.` / 连续斜杠后命中敏感前缀或经 `normalize_under_base`
      落入 `agent_workspaces/`、`team/`、`uploads/` 时强制校验归属与 ACL；
    - 绝对路径：先经 `normalize_under_base` 兼容 `/app/data/...` 逻辑前缀再 `realpath` 校验，
      必须存在且通过归属与 `is_path_allowed` 校验。
    """
    raw = str(url or "").strip()
    if not raw:
        return True
    if raw.startswith(_REMOTE_URL_PREFIXES):
        return True
    if raw.startswith(_STATIC_UPLOADS_PREFIX):
        rel = raw[len(_STATIC_UPLOADS_PREFIX):].replace("\\", "/").strip("/")
        parts = [part for part in rel.split("/") if part not in ("", ".")]
        return _is_static_uploads_parts_allowed(
            parts, user_info, source=source, trusted_urls=trusted_urls
        )
    if raw.startswith("/static/"):
        # 其余 `/static/…` 是前端静态资源（branding、favicon 等），至少不许出现 `..` 段
        return ".." not in raw.replace("\\", "/").split("/")
    if not os.path.isabs(raw):
        if ".." in raw.replace("\\", "/").split("/"):
            return False
        from app.utils.fs_paths import get_data_base_dir, normalize_under_base

        data_base = get_data_base_dir()
        candidate = normalize_under_base(raw, data_base)
        sensitive = _is_sensitive_relative_path(raw) or (
            bool(candidate) and _is_candidate_in_sensitive_data_root(candidate, data_base)
        )
        if sensitive:
            if not candidate:
                return False
            real = os.path.realpath(candidate)
            return _is_real_path_allowed(real, user_info)
        if candidate:
            real_candidate = os.path.realpath(candidate)
            uploads_root = _uploads_root()
            if real_candidate == uploads_root or real_candidate.startswith(uploads_root + os.sep):
                return _is_uploads_real_path_allowed(
                    real_candidate, user_info, source=source, trusted_urls=trusted_urls
                )
            if os.path.isfile(real_candidate) or os.path.isdir(real_candidate):
                return _is_real_path_allowed(real_candidate, user_info)
        # 不存在且非敏感的相对路径（如 `docs/x.md`）交给工具层按白名单解析
        return True

    from app.utils.fs_paths import get_data_base_dir, normalize_under_base

    mapped = normalize_under_base(raw, get_data_base_dir())
    real = os.path.realpath(mapped or raw)
    if not (os.path.isfile(real) or os.path.isdir(real)):
        # 不存在的绝对路径没有任何正当用途，只可能是探测
        return False
    uploads_root = _uploads_root()
    if real == uploads_root or real.startswith(uploads_root + os.sep):
        return _is_uploads_real_path_allowed(
            real, user_info, source=source, trusted_urls=trusted_urls
        )
    return _is_real_path_allowed(real, user_info)


def sanitize_attachment_paths(
    messages: Iterable[Any],
    user_info: Dict[str, Any] | None,
    *,
    source: str = "chat",
    trusted_urls: Iterable[str] | None = None,
) -> int:
    """原地摘掉 `messages[].files[]` 中 url 不合法的条目，返回被摘掉的数量。

    只改内存里的消息快照，不回写数据库；摘掉之后 `SkillInjector` / 提示词重建都不会
    再引用这条路径，模型也就看不到它。
    """
    trusted_set = {str(u).strip() for u in trusted_urls if str(u or "").strip()} if trusted_urls else None
    removed = 0
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        files = msg.get("files")
        if not isinstance(files, list) or not files:
            continue
        kept: list[Any] = []
        for item in files:
            if not isinstance(item, dict):
                kept.append(item)
                continue
            ftype = str(item.get("type") or "").strip().lower()
            if ftype in PASSTHROUGH_ATTACHMENT_TYPES:
                kept.append(item)
                continue
            url = item.get("url")
            if attachment_url_allowed(
                str(url or ""),
                user_info,
                source=source,
                trusted_urls=trusted_set,
            ):
                kept.append(item)
                continue
            removed += 1
            logger.warning(
                "[attachments] 拒绝非法附件路径（来源=%s, type=%s, url=%s）",
                source,
                ftype or "unknown",
                str(url or "")[:200],
            )
        if len(kept) != len(files):
            msg["files"] = kept
    return removed
