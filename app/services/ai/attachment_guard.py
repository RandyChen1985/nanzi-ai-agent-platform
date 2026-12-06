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

#: 不指向服务器文件系统的 URL 形态直接放行（公网链接、平台静态资源）。
_REMOTE_URL_PREFIXES = ("http://", "https://", "data:")


def _uploads_root() -> str:
    from app.utils.fs_access import get_data_base_dir

    return os.path.realpath(os.path.join(get_data_base_dir(), "uploads"))


def attachment_url_allowed(url: str, user_info: Dict[str, Any] | None) -> bool:
    """这条附件 `url` 是否可能指向当前用户可读的资源。

    放行规则（与 HTTP 侧 `is_path_allowed` 同口径，不再另立一套）：

    - 空串 / 相对路径 / 逻辑工作区路径：交给工具层解析（它有自己的白名单收窄）；
    - `http(s)://`、`data:`、其它 `/static/…`：不指向服务器文件系统；
    - `/static/uploads/<name>`：要求 `<data>/uploads/<name>` 真实存在；
    - 绝对路径：realpath 后必须是 `is_path_allowed`（公共读目录 / 本人私有工作区 /
      已授权的团队路径，他人工作区会被拒），且附件必须是真实存在的东西。
    """
    raw = str(url or "").strip()
    if not raw:
        return True
    if raw.startswith(_REMOTE_URL_PREFIXES):
        return True
    if raw.startswith(_STATIC_UPLOADS_PREFIX):
        # `/static/uploads/...` 是**平台托管**路径：保留相对子路径（`avatars/<uid>/x.png`
        # 这类多级资源真实存在，只取 basename 会误伤），但只校验**形状**、不要求文件存在。
        #
        # 不查存在性的理由：这条前缀只能映射到 `<data>/uploads/` 之内，本身就是安全面；
        # 文件被清理/尚未落盘时摘掉整个附件只会把「文件丢了」变成「附件莫名消失」，
        # 而守卫的职责是挡跨用户与宿主路径，不是替业务做可用性判断（review 复核）。
        rel = raw[len(_STATIC_UPLOADS_PREFIX):].replace("\\", "/").strip("/")
        parts = [part for part in rel.split("/") if part not in ("", ".")]
        return bool(parts) and all(part != ".." for part in parts)
    if raw.startswith("/static/"):
        # 其余 `/static/…` 是前端静态资源（branding、favicon 等），本身不指向可读的
        # 服务器文件。这里不再无条件放行：至少不许出现 `..` 段，否则
        # `/static/../etc/passwd` 这种字符串会以「静态资源」的名义混进提示词
        # （工具层还会再收口，但入口防线没有理由替它放行）。
        return ".." not in raw.replace("\\", "/").split("/")
    if not os.path.isabs(raw):
        # 相对路径（`docs/x.md`）与 `workspace://…` 逻辑路径由工具层按白名单解析
        return True

    real = os.path.realpath(raw)
    if not (os.path.isfile(real) or os.path.isdir(real)):
        # 不存在的绝对路径没有任何正当用途，只可能是探测
        return False
    if real == _uploads_root() or real.startswith(_uploads_root() + os.sep):
        return True
    try:
        from app.utils.fs_access import is_path_allowed

        return is_path_allowed(real, user_info)
    except Exception:  # pragma: no cover - 判定异常时 fail-closed
        logger.debug("[attachments] 附件路径鉴权失败，按拒绝处理", exc_info=True)
        return False


def sanitize_attachment_paths(
    messages: Iterable[Any],
    user_info: Dict[str, Any] | None,
    *,
    source: str = "chat",
) -> int:
    """原地摘掉 `messages[].files[]` 中 url 不合法的条目，返回被摘掉的数量。

    只改内存里的消息快照，不回写数据库；摘掉之后 `SkillInjector` / 提示词重建都不会
    再引用这条路径，模型也就看不到它。
    """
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
            if attachment_url_allowed(str(url or ""), user_info):
                kept.append(item)
                continue
            removed += 1
            logger.warning(
                "[attachments] 拒绝非法附件路径（来源=%s, type=%s, url=%s）",
                source,
                ftype or "unknown",
                str(url or "")[:200],
            )
        if removed:
            msg["files"] = kept
    return removed
