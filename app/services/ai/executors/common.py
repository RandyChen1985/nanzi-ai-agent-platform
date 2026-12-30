"""Executor 公共工具：历史转换、Token 提取、XML 工具解析。"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import uuid
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, TypeVar

from app.services.ai.runtime.agentscope.compat import AIMessage, BaseMessage, HumanMessage, SystemMessage
from app.services.ai.executors.prompts import SharedPrompts
from app.services.ai.runtime.agentscope.tool_result_context import is_trusted_tool_result_context
from app.utils.fs_paths import get_data_base_dir, normalize_under_base

logger = logging.getLogger(__name__)

# 流式 LLM 输出失败时的最大尝试次数（含首次）
MODEL_STREAM_MAX_RETRIES = 2

_TRANSIENT_STREAM_KEYWORDS = (
    "connection",
    "timeout",
    "reset",
    "index out of range",
    "unexpected",
    "temporarily unavailable",
    "502",
    "503",
    "504",
)

T = TypeVar("T")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
USER_MESSAGE_CONTEXT_DIVIDER = "\n\n---\n\n"
VISION_SIDECAR_RE = re.compile(
    r"<vision_sidecar\b[^>]*>.*?</vision_sidecar>",
    re.DOTALL | re.IGNORECASE,
)


def extract_vision_sidecar_blocks(content: str) -> str:
    """提取已落库的图片旁路解析块，供历史轮次复用。"""
    return "\n\n".join(
        match.group(0).strip() for match in VISION_SIDECAR_RE.finditer(content or "")
    )


def has_vision_sidecar(content: Any) -> bool:
    return bool(VISION_SIDECAR_RE.search(str(content or "")))


def _plain_user_text(content: str) -> str:
    """历史轮次仅保留用户可见纯文字，剥离附件系统指令块，但保留图片旁路解析。"""
    raw = content or ""
    sidecar = extract_vision_sidecar_blocks(raw)
    divider_match = re.search(r"\n*\s*---\s*\n*", raw)
    if divider_match:
        visible = raw[:divider_match.start()].strip()
    else:
        visible = raw.strip()
    if sidecar and sidecar not in visible:
        return f"{visible}\n\n{sidecar}".strip()
    return visible


def _normalize_file_ext(ext: str = "", url: str = "") -> str:
    if not ext and url:
        ext = os.path.splitext(url)[1]
    ext = ext.lower().strip()
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    return ext


def _is_image_attachment(file_obj: Dict[str, Any]) -> bool:
    if file_obj.get("type") in ("skill", "knowledge_base", "local_dir"):
        return False
    return _normalize_file_ext(file_obj.get("ext", ""), file_obj.get("url", "")) in IMAGE_EXTENSIONS


def _within_data_base(path: str) -> Optional[str]:
    """把 path 解引用后确认落在平台数据根内；越界返回 None。

    用于收口 `files[].url` 这类**请求体可控**字段：它们只应该指向平台自己管理的落点
    （uploads / 会话工作区 / 生成产物），绝不能指向宿主机任意路径（review C8）。
    """
    if not path:
        return None
    try:
        real = os.path.realpath(path)
        data_base = os.path.realpath(get_data_base_dir())
    except (OSError, ValueError):
        return None
    if real == data_base or real.startswith(data_base + os.sep):
        return real
    return None


_PASSTHROUGH_NON_FILE_TYPES = frozenset({"skill", "knowledge_base"})


def _resolve_effective_user_info(
    user_info: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """获取当前附件鉴权用的用户身份：显式入参优先，其次读 ContextVar。"""
    if isinstance(user_info, dict) and user_info:
        return user_info
    try:
        from app.utils.context import current_user_info

        ctx_user = current_user_info.get()
        if isinstance(ctx_user, dict) and ctx_user:
            return ctx_user
    except Exception:
        pass
    try:
        from app.core.context import get_current_agent_context

        agent_ctx = get_current_agent_context()
        if agent_ctx is not None and getattr(agent_ctx, "user_id", None) is not None:
            dimensions = getattr(agent_ctx, "user_dimensions", None) or {}
            user_name = None
            if isinstance(dimensions, dict):
                raw_name = dimensions.get("user_name") or dimensions.get("username")
                user_name = str(raw_name).strip() if raw_name is not None else None
            return {
                "user_id": agent_ctx.user_id,
                "id": agent_ctx.user_id,
                "user_name": user_name or None,
                "username": user_name or None,
                "role": "admin" if bool(getattr(agent_ctx, "is_admin", False)) else "user",
            }
    except Exception:
        pass
    return None


def _is_local_attachment_path_allowed(
    real_path: str,
    user_info: Optional[Dict[str, Any]] = None,
) -> bool:
    """对非 `/static/uploads/` 的本地路径执行用户级访问控制（防跨用户/未授权团队/禁访目录）。

    `user_info is None` 时不再无条件放行，改走 `is_path_allowed(real_path, None)`（fail-closed，
    仅放行公共可读目录且排除被禁技能、`.versions` 与团队 `.trash`；Review H4）。
    """
    try:
        from app.utils.fs_access import (
            is_forbidden_platform_skill_path,
            is_path_allowed,
            is_team_fs_path,
        )
        from app.utils.fs_versions import is_versions_path

        if is_versions_path(real_path):
            return False
        if is_team_fs_path(real_path) and any(
            part.casefold() == ".trash" for part in real_path.replace("\\", "/").split("/")
        ):
            return False
        if is_forbidden_platform_skill_path(real_path, user_info):
            return False
        return is_path_allowed(real_path, user_info)
    except Exception:
        logger.debug("[attachments] 本地附件路径鉴权异常，按拒绝处理", exc_info=True)
        return False


def _is_static_upload_authorized_in_session(
    parts: List[str],
    uploads_root: str,
) -> bool:
    """检查非头像的 `/static/uploads/<rel>` 是否已登记在当前会话授权附件白名单中。"""
    try:
        from app.core.context import get_current_agent_context

        ctx = get_current_agent_context()
        if ctx is None:
            return False
        target_rel = "/".join(parts)
        target_real = os.path.realpath(os.path.join(uploads_root, *parts))
        for item in list(getattr(ctx, "authorized_attachment_paths", None) or []) + list(
            getattr(ctx, "current_turn_attachment_paths", None) or []
        ):
            candidate = str(item or "").strip()
            if not candidate:
                continue
            if os.path.realpath(candidate) == target_real:
                return True
            for prefix in ("/app/data/uploads/", "/static/uploads/"):
                if candidate.startswith(prefix):
                    cand_rel = candidate[len(prefix):].replace("\\", "/").strip("/")
                    cand_parts = [p for p in cand_rel.split("/") if p not in ("", ".")]
                    if cand_parts and all(p != ".." for p in cand_parts):
                        if "/".join(cand_parts) == target_rel:
                            return True
    except Exception:
        return False
    return False


def _is_static_upload_parts_allowed(
    parts: List[str],
    user_info: Optional[Dict[str, Any]],
    *,
    uploads_root: Optional[str] = None,
    require_session_whitelist: bool = False,
) -> bool:
    """校验 `/static/uploads/<parts>` 的用户归属权（Review H2）。"""
    if not parts or any(part == ".." for part in parts):
        return False
    try:
        from app.utils.fs_access import is_fs_admin

        if is_fs_admin(user_info):
            return True
    except Exception:
        return False
    if user_info is None:
        return False
    raw_uid = user_info.get("user_id")
    if raw_uid in (None, ""):
        raw_uid = user_info.get("id")
    uid_str = str(raw_uid or "").strip()
    if parts[0].lower() == "avatars":
        return len(parts) >= 2 and bool(uid_str) and parts[1] == uid_str
    if not require_session_whitelist:
        return True
    root = uploads_root or os.path.realpath(os.path.join(get_data_base_dir(), "uploads"))
    return _is_static_upload_authorized_in_session(parts, root)


def _resolve_static_upload_local_path(
    url: str,
    user_info: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """把 `/static/uploads/...` 安全解析为 `<data>/uploads/...` 下的真实文件路径并执行归属校验。"""
    prefix = "/static/uploads/"
    if not url.startswith(prefix):
        return None
    rel = url[len(prefix):].replace("\\", "/").strip("/")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    uploads_root = os.path.realpath(os.path.join(get_data_base_dir(), "uploads"))
    if not _is_static_upload_parts_allowed(
        parts,
        user_info,
        uploads_root=uploads_root,
        require_session_whitelist=True,
    ):
        return None
    # 严格按完整相对子路径解析，不做跨子目录 basename 回退（防 `avatars/<self>/victim.png` 回退读根目录）
    candidate = os.path.join(uploads_root, *parts)
    real = os.path.realpath(candidate)
    if (real == uploads_root or real.startswith(uploads_root + os.sep)) and os.path.isfile(real):
        return real
    return None


def _resolve_image_local_path(
    file_obj: Dict[str, Any],
    user_info: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    ftype = str(file_obj.get("type") or "").strip().lower()
    if ftype in _PASSTHROUGH_NON_FILE_TYPES:
        return None
    url = str(file_obj.get("url") or "").strip()
    if not url:
        return None

    effective_user = _resolve_effective_user_info(user_info)
    if url.startswith("/static/uploads/"):
        return _resolve_static_upload_local_path(url, user_info=effective_user)

    safe_path = normalize_under_base(url, get_data_base_dir())
    if safe_path:
        real = _within_data_base(safe_path)
        if real and os.path.isfile(real):
            return real if _is_local_attachment_path_allowed(real, effective_user) else None

    if ftype == "local_file" or os.path.isabs(url):
        # 只认平台数据根内的路径，并严格校验 `is_path_allowed` 与禁访目录（review C8 / H4）。
        real = _within_data_base(url)
        if real and os.path.isfile(real):
            return real if _is_local_attachment_path_allowed(real, effective_user) else None

    return None


def _attachment_abs_path(
    file_obj: Dict[str, Any],
    user_info: Optional[Dict[str, Any]] = None,
) -> str:
    ftype = str(file_obj.get("type") or "").strip().lower()
    if ftype in _PASSTHROUGH_NON_FILE_TYPES:
        return ""
    url = str(file_obj.get("url") or "").strip()
    effective_user = _resolve_effective_user_info(user_info)
    if ftype in ("local_file", "local_dir"):
        # 这条分支决定了「注入给模型的服务器绝对路径」，必须同时满足数据根边界与用户 ACL。
        candidate = normalize_under_base(url, get_data_base_dir()) or url
        real = _within_data_base(candidate)
        if not real or not _is_local_attachment_path_allowed(real, effective_user):
            return ""
        return real
    if url.startswith("/static/uploads/"):
        rel = url[len("/static/uploads/"):].replace("\\", "/").strip("/")
        parts = [part for part in rel.split("/") if part not in ("", ".")]
        if not parts or any(part == ".." for part in parts):
            return ""
        if not _is_static_upload_parts_allowed(
            parts, effective_user, require_session_whitelist=False
        ):
            return ""
        # 保留多级相对子路径（如 avatars/<uid>/x.png），不再截断为 basename（review M3）
        return f"/app/data/uploads/{'/'.join(parts)}"
    normalized = normalize_under_base(url, get_data_base_dir())
    if normalized:
        real = _within_data_base(normalized)
        if not real or not _is_local_attachment_path_allowed(real, effective_user):
            return ""
        return real
    if url and (url.startswith("/") or os.path.isabs(url)):
        real = _within_data_base(url)
        if not real or not _is_local_attachment_path_allowed(real, effective_user):
            return ""
        return real
    return url or "/app/data/uploads/unknown"


def _encode_image_data_url(local_path: str, ext: str = "") -> Optional[str]:
    if not ext:
        ext = os.path.splitext(local_path)[1]
    ext_cleaned = _normalize_file_ext(ext).lstrip(".")
    if ext_cleaned == "jpg":
        ext_cleaned = "jpeg"
    try:
        with open(local_path, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode("utf-8")
        return f"data:image/{ext_cleaned};base64,{encoded_string}"
    except Exception as e:
        logger.warning("Failed to read local image for vision: %s", e)
        return None


def is_retryable_stream_error(exc: Exception) -> bool:
    """判断流式输出异常是否属于可重试的 transient 错误。"""
    if isinstance(exc, (ConnectionError, TimeoutError, IndexError, KeyError, ValueError, RuntimeError)):
        return True
    msg = str(exc).lower()
    return any(keyword in msg for keyword in _TRANSIENT_STREAM_KEYWORDS)


def build_stream_retry_log(exc: Exception, attempt: int, max_retries: int = MODEL_STREAM_MAX_RETRIES) -> Dict[str, Any]:
    wait_time = 2 ** attempt
    return {
        "type": "log",
        "id": f"retry_{uuid.uuid4().hex[:8]}",
        "title": "⚠️ 模型响应异常，正在重试",
        "details": (
            f"流式输出中断: {str(exc)}。"
            f" {wait_time}s 后进行第 {attempt + 2} 次尝试..."
        ),
        "status": "warning",
    }


def build_stream_error_log(exc: Exception, *, title: str = "⚠️ 模型响应异常") -> Dict[str, Any]:
    return {
        "type": "log",
        "id": f"err_{uuid.uuid4().hex[:8]}",
        "title": title,
        "details": f"流式输出中断: {str(exc)}",
        "status": "error",
    }


async def stream_with_retry(
    stream_factory: Callable[[], AsyncIterator[T]],
    *,
    max_retries: int = MODEL_STREAM_MAX_RETRIES,
    allow_retry: Callable[[], bool] = lambda: True,
) -> AsyncIterator[T]:
    """对 async stream 做整流重试；仅在 allow_retry() 为真且错误可重试时生效。"""
    last_err: Optional[Exception] = None
    for attempt in range(max_retries):
        try:
            async for item in stream_factory():
                yield item
            return
        except Exception as exc:
            last_err = exc
            should_retry = (
                attempt < max_retries - 1
                and allow_retry()
                and is_retryable_stream_error(exc)
            )
            if not should_retry:
                raise
            await asyncio.sleep(2 ** attempt)
    if last_err:
        raise last_err


def extract_tokens_from_message(msg: Any) -> dict:
    """从 runtime message/chunk 提取 token 用量，归一化 OpenAI-compatible cached tokens。"""
    res = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cache_input_tokens": 0,
        "usage_source": "unavailable",
    }
    if not msg:
        return res
    if hasattr(msg, "usage_metadata") and msg.usage_metadata:
        um = msg.usage_metadata
        res["prompt_tokens"] = int(um.get("input_tokens") or 0)
        res["completion_tokens"] = int(um.get("output_tokens") or 0)
        res["total_tokens"] = int(
            um.get("total_tokens") or (res["prompt_tokens"] + res["completion_tokens"])
        )
        res["usage_source"] = "usage_metadata"
        details = um.get("input_token_details") or {}
        if isinstance(details, dict) and "cache_read" in details:
            res["cache_input_tokens"] = int(details.get("cache_read") or 0)
            res["usage_source"] = "input_token_details.cache_read"
        elif "cache_read_input_tokens" in um:
            res["cache_input_tokens"] = int(um.get("cache_read_input_tokens") or 0)
            res["usage_source"] = "cache_read_input_tokens"
        elif "cache_input_tokens" in um:
            res["cache_input_tokens"] = int(um.get("cache_input_tokens") or 0)
            res["usage_source"] = "cache_input_tokens"
        return res
    if hasattr(msg, "response_metadata") and isinstance(msg.response_metadata, dict):
        tu = msg.response_metadata.get("token_usage")
        if isinstance(tu, dict):
            res["prompt_tokens"] = int(tu.get("prompt_tokens") or tu.get("input_tokens") or 0)
            res["completion_tokens"] = int(tu.get("completion_tokens") or tu.get("output_tokens") or 0)
            res["total_tokens"] = int(
                tu.get("total_tokens") or (res["prompt_tokens"] + res["completion_tokens"])
            )
            res["usage_source"] = "token_usage"
            prompt_details = tu.get("prompt_tokens_details")
            if isinstance(prompt_details, dict) and "cached_tokens" in prompt_details:
                res["cache_input_tokens"] = int(prompt_details.get("cached_tokens") or 0)
                res["usage_source"] = "openai_prompt_tokens_details"
            elif "cache_read_input_tokens" in tu:
                res["cache_input_tokens"] = int(tu.get("cache_read_input_tokens") or 0)
                res["usage_source"] = "cache_read_input_tokens"
            elif "cache_input_tokens" in tu:
                res["cache_input_tokens"] = int(tu.get("cache_input_tokens") or 0)
                res["usage_source"] = "cache_input_tokens"
            elif "cached_tokens" in tu:
                res["cache_input_tokens"] = int(tu.get("cached_tokens") or 0)
                res["usage_source"] = "cached_tokens"
            return res
    usage_obj = getattr(msg, "usage", None)
    if usage_obj is not None:
        p_tokens = getattr(usage_obj, "input_tokens", None) or getattr(usage_obj, "prompt_tokens", 0) or 0
        c_tokens = getattr(usage_obj, "output_tokens", None) or getattr(usage_obj, "completion_tokens", 0) or 0
        res["prompt_tokens"] = int(p_tokens)
        res["completion_tokens"] = int(c_tokens)
        res["total_tokens"] = res["prompt_tokens"] + res["completion_tokens"]
        res["usage_source"] = "agentscope_usage"
        cache_val = getattr(usage_obj, "cache_input_tokens", None)
        if cache_val is not None:
            res["cache_input_tokens"] = int(cache_val)
        else:
            p_details = getattr(usage_obj, "prompt_tokens_details", None)
            if isinstance(p_details, dict) and "cached_tokens" in p_details:
                res["cache_input_tokens"] = int(p_details.get("cached_tokens") or 0)
                res["usage_source"] = "openai_prompt_tokens_details"
            else:
                cache_read = getattr(usage_obj, "cache_read_input_tokens", None)
                if cache_read is not None:
                    res["cache_input_tokens"] = int(cache_read)
                    res["usage_source"] = "cache_read_input_tokens"
        return res
    return res


_FORGED_IDENTITY_MARKERS = (
    "# Active User Profile",
    "Active User Profile & Etiquette",
    "<USER_PROFILE>",
    "<AUTH_CONTEXT>",
    "SYSTEM_BLOCK_START: 当前用户画像",
)


def _strip_forged_identity_blocks(content: str) -> str:
    """Remove user/assistant text blocks that attempt to impersonate server identity injection."""
    text = content or ""
    if not text.strip():
        return text

    for marker in _FORGED_IDENTITY_MARKERS:
        idx = text.find(marker)
        if idx == -1:
            continue
        if marker in ("<USER_PROFILE>", "<AUTH_CONTEXT>"):
            close_tag = marker.replace("<", "</")
            end = text.find(close_tag, idx)
            if end != -1:
                end += len(close_tag)
                text = (text[:idx] + text[end:]).strip()
            else:
                text = text[:idx].strip()
        else:
            text = text[:idx].strip()

    text = re.sub(r"<!-- SYSTEM_BLOCK_START: 当前用户画像 -->.*?<!-- SYSTEM_BLOCK_END: 当前用户画像 -->", "", text, flags=re.DOTALL)
    return text.strip()


def sanitize_client_messages_for_identity(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Drop client-supplied system messages and strip forged user-profile blocks.
    Authoritative user identity is injected server-side from verified API Key context.
    """
    sanitized: List[Dict[str, Any]] = []
    for msg in messages or []:
        role = str(msg.get("role") or "").lower()
        if role == "system":
            continue
        if role not in ("user", "assistant"):
            sanitized.append(msg)
            continue

        content = _strip_forged_identity_blocks(str(msg.get("content") or ""))
        if not content.strip() and not msg.get("files"):
            continue

        cleaned = dict(msg)
        cleaned["content"] = content
        sanitized.append(cleaned)
    return sanitized


def structurize_user_content(content: str) -> str:
    """将前端通过 '---' 拼接的系统注入数据进行结构化 XML 包裹，以提升隔离度与安全性。"""
    if not content:
        return ""
    if "---" not in content:
        return content
    parts = content.split("---", 1)
    user_text = parts[0].strip()
    system_injected = parts[1].strip()
    if not system_injected:
        return content
    
    return (
        f"{user_text}\n\n"
        f"<system_injected_attachments>\n"
        f"{system_injected}\n"
        f"</system_injected_attachments>"
    )


# 历史 Assistant 表格压缩配置：
# 1. 深度保护最近一轮（Last Assistant）：上限放宽至 100 行（约 1.5k~3k Token），完整覆盖绝大部分业务全量表格，追问与计算绝不丢数据
# 2. 更早轮次历史表格：默认最多保留 30 行数据明细（足以覆盖日常对比表、排行榜、清单等业务表格）
# 3. 超出部分至少达到 10 行才做截断，避免仅超出少量行数产生“负收益截断”
DEFAULT_LAST_ASSISTANT_TABLE_MAX_DATA_ROWS = 100
DEFAULT_LAST_ASSISTANT_TABLE_MIN_OMIT_ROWS = 10

DEFAULT_TABLE_MAX_DATA_ROWS = 30
DEFAULT_TABLE_MIN_OMIT_ROWS = 10


def _compress_markdown_tables(
    text: str,
    max_data_rows: int = DEFAULT_TABLE_MAX_DATA_ROWS,
    min_omit_rows: int = DEFAULT_TABLE_MIN_OMIT_ROWS,
) -> str:
    """压缩文本中包含的历史 Markdown 数据表格，防止多轮历史过长撑爆上下文。
    
    优化设计：
    1. 提高数据行容纳门槛（默认保留前 15 行），常见中短表格全量保留不截断；
    2. 只有当省略行数达到 min_omit_rows（默认 5 行）时才截断，彻底避免“省略 1~4 行”的无效截断；
    3. 折叠提示使用外挂引用块标记，不再伪装成 Markdown 表格单元格，防止模型在后续轮次将其当做表格数据回显复述。
    """
    if not text or "|" not in text:
        return text
    lines = text.splitlines()
    output_lines = []
    in_table = False
    table_lines = []

    def do_compress(tbl: List[str]) -> List[str]:
        # Markdown 表格至少需要 1 行表头 + 1 行分隔线
        if len(tbl) <= 2:
            return tbl
        header = tbl[:2]
        data_rows = tbl[2:]
        if len(data_rows) <= max_data_rows:
            return tbl
        omitted = len(data_rows) - max_data_rows
        # 若超出行数不足 min_omit_rows，节省 token 收益极低却损害数据完整性，故全量保留
        if omitted < min_omit_rows:
            return tbl

        kept_data = data_rows[:max_data_rows]
        # 使用独立的系统说明引用行，不作为表格行伪造单元格，避免 LLM 将其识别为表格数据在追问中回显
        notice = f"> [系统说明：更早历史表格数据较长，此处已折叠后续 {omitted} 行明细]"
        return header + kept_data + [notice]

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            in_table = True
            table_lines.append(line)
        else:
            if in_table:
                output_lines.extend(do_compress(table_lines))
                table_lines = []
                in_table = False
            output_lines.append(line)
    if in_table:
        output_lines.extend(do_compress(table_lines))
    return "\n".join(output_lines)


def _clean_assistant_text(
    content: str,
    strip_thought: bool = False,
    compress_tables: bool = True,
    max_data_rows: int = DEFAULT_TABLE_MAX_DATA_ROWS,
    min_omit_rows: int = DEFAULT_TABLE_MIN_OMIT_ROWS,
) -> str:
    """清洗 Assistant 历史回复内容，剥离高消耗低价值的 XML 调用、思维链和图表配置。"""
    if not content:
        return ""
    
    # 1. 剥离工具调用 function_calls
    content = re.sub(r"<function_calls>.*?</function_calls>", "", content, flags=re.DOTALL | re.IGNORECASE)
    content = re.sub(r"<function_calls>.*", "", content, flags=re.DOTALL | re.IGNORECASE)  # 兼容未闭合的

    # 2. 剥离 Thought/Think 思考链
    if strip_thought:
        content = re.sub(r"<thought>.*?</thought>", "", content, flags=re.DOTALL | re.IGNORECASE)
        content = re.sub(r"<thought>.*", "", content, flags=re.DOTALL | re.IGNORECASE)
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL | re.IGNORECASE)
        content = re.sub(r"<think>.*", "", content, flags=re.DOTALL | re.IGNORECASE)

    # 3. 压缩 Markdown 表格 (仅非最近一轮历史的大表格压缩)
    if compress_tables:
        content = _compress_markdown_tables(
            content,
            max_data_rows=max_data_rows,
            min_omit_rows=min_omit_rows,
        )

    # 4. 剥离 ```chart JSON 块
    content = re.sub(r"```chart\s*\{.*?\}(.*?)\n```", "", content, flags=re.DOTALL | re.IGNORECASE)
    content = re.sub(r"```chart\s*\[.*?\](.*?)\n```", "", content, flags=re.DOTALL | re.IGNORECASE)
    content = re.sub(r"```chart\s*.*?\n```", "", content, flags=re.DOTALL | re.IGNORECASE)

    return content.strip()


def convert_history_to_messages(
    history: List[Dict[str, str]],
    strip_thought: bool = False,
    user_info: Optional[Dict[str, Any]] = None,
) -> List[BaseMessage]:
    """将平台 messages 转为 runtime BaseMessage 列表（含附件/多模态），并执行历史消息裁剪。"""
    effective_user_info = _resolve_effective_user_info(user_info)
    messages: List[BaseMessage] = []
    last_user_idx: Optional[int] = None
    last_assistant_idx: Optional[int] = None
    for idx in range(len(history) - 1, -1, -1):
        if last_user_idx is None and history[idx].get("role") == "user":
            last_user_idx = idx
        if last_assistant_idx is None and history[idx].get("role") == "assistant":
            last_assistant_idx = idx
        if last_user_idx is not None and last_assistant_idx is not None:
            break

    for idx, m in enumerate(history):
        role = m["role"]
        content = m["content"]
        if role == "user":
            # 历史轮：仅纯文字，不带附件/图片/系统指令
            if idx != last_user_idx:
                messages.append(HumanMessage(content=_plain_user_text(content)))
                continue

            files = m.get("files")
            img_files: List[Dict[str, Any]] = []
            non_img_files: List[Dict[str, Any]] = []
            skip_images = has_vision_sidecar(content)
            if files:
                for f in files:
                    if f.get("type") in ("skill", "knowledge_base"):
                        continue
                    if _is_image_attachment(f):
                        if not skip_images:
                            img_files.append(f)
                    else:
                        non_img_files.append(f)

            attachment_prompt = ""
            if non_img_files:
                attachment_entries: List[str] = []
                for f in non_img_files:
                    abs_path = _attachment_abs_path(f, user_info=effective_user_info)
                    if not abs_path:
                        continue
                    filename = f.get("filename", "未知文件")
                    size_str = (
                        f"{(f.get('size', 0) / 1024):.1f} KB" if f.get("size") else "未知大小"
                    )
                    attachment_entries.append(f"- 文件名: {filename} (大小: {size_str})")
                    attachment_entries.append(f"  服务器内绝对路径: {abs_path}")
                if attachment_entries:
                    lines = [
                        "",
                        "<backend_injected_attachments>",
                        "用户随附上传了非图片附件信息，已保存在服务器：",
                        *attachment_entries,
                        "</backend_injected_attachments>",
                    ]
                    attachment_prompt = "\n".join(lines)

            final_text = structurize_user_content(content) + attachment_prompt

            if img_files:
                multimodal_content = [{"type": "text", "text": final_text}]
                for f in img_files:
                    local_path = _resolve_image_local_path(f, user_info=effective_user_info)
                    base64_data = (
                        _encode_image_data_url(local_path, f.get("ext", ""))
                        if local_path
                        else None
                    )
                    raw_url = str(f.get("url") or "").strip()
                    img_url = base64_data or (
                        raw_url
                        if raw_url.startswith(("http://", "https://", "data:"))
                        else ""
                    )
                    if img_url:
                        multimodal_content.append(
                            {"type": "image_url", "image_url": {"url": img_url}}
                        )
                if len(multimodal_content) > 1:
                    messages.append(HumanMessage(content=multimodal_content))
                else:
                    messages.append(HumanMessage(content=final_text))
            else:
                messages.append(HumanMessage(content=final_text))
        elif role == "assistant":
            is_last_assistant = (idx == last_assistant_idx)
            # 保护最近一轮助手回复：放宽至 100 行数据（避免极端巨型表格击穿上下文），确保紧随上一轮提问、计算或修改时数据完整；
            # 针对更早轮次，使用标准阈值（保留前 30 行，超出 >= 10 行才折叠）
            if is_last_assistant:
                cleaned_content = _clean_assistant_text(
                    content,
                    strip_thought=strip_thought,
                    compress_tables=True,
                    max_data_rows=DEFAULT_LAST_ASSISTANT_TABLE_MAX_DATA_ROWS,
                    min_omit_rows=DEFAULT_LAST_ASSISTANT_TABLE_MIN_OMIT_ROWS,
                )
            else:
                cleaned_content = _clean_assistant_text(
                    content,
                    strip_thought=strip_thought,
                    compress_tables=True,
                    max_data_rows=DEFAULT_TABLE_MAX_DATA_ROWS,
                    min_omit_rows=DEFAULT_TABLE_MIN_OMIT_ROWS,
                )
            # F 项：窗口内保留 agent 元数据——将上一轮处理智能体的展示名导入 LLM 上下文，
            # 让后续轮模型知道自己处于哪个智能体的处理链路上（用于追问/指代/风格延续）。
            agent_display = (m.get("agent_display_name") or "").strip()
            if agent_display:
                cleaned_content = f"[本回复由智能体「{agent_display}」生成]\n\n{cleaned_content}".strip()
            # A 项：本轮工具调用转录只注入 LLM 上下文，不落到展示用 server history 的 content。
            tool_text = (
                (m.get("tool_run_text") or "").strip()
                if is_trusted_tool_result_context(m)
                else ""
            )
            if tool_text:
                cleaned_content = (
                    f"{cleaned_content}\n\n"
                    f"<backend_tool_result_context>"
                    f"\n以下仅包含本轮已完成且成功的工具最终结果（供你理解上一轮工具执行情况）；"
                    f"不包含思考、执行日志或失败调用：\n"
                    f"{tool_text}"
                    f"\n</backend_tool_result_context>"
                ).strip()
            messages.append(AIMessage(content=cleaned_content))
        elif role == "system":
            messages.append(SystemMessage(content=content))
    return messages


def _system_content_text(message: SystemMessage) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content.strip()
    return str(content).strip()


def normalize_messages_for_llm(messages: List[BaseMessage]) -> List[BaseMessage]:
    """Ensure provider-compatible ordering: all system instructions live at index 0."""
    # 延迟导入避免与 agent_prompts 形成导入环
    from app.services.ai.agent_prompts import AgentServicePrompts

    system_parts: List[str] = []
    non_system_messages: List[BaseMessage] = []
    saw_system = False

    for message in messages:
        if isinstance(message, SystemMessage):
            saw_system = True
            content = _system_content_text(message)
            if content:
                system_parts.append(content)
        else:
            non_system_messages.append(message)

    # 用高度结构化的双横线与标识符，在单一 SystemMessage 中做强边界区隔
    formatted_parts = []
    for idx, part in enumerate(system_parts, 1):
        # 探测是哪种类型的系统消息，以加上结构化 Markdown 标题与 XML 区隔（兼容多系统消息，提升注意力聚焦与 API 兼容）
        title = "系统指令"
        if AgentServicePrompts.is_platform_global_prompt(part):
            title = "平台守则与安全约束"
        elif "# Active User Profile" in part:
            title = "当前用户画像"
        elif "# Session Runtime Context" in part:
            title = "会话运行时上下文"
        elif "[Active Skills Loaded]" in part:
            title = "已匹配挂载技能"
        elif "[Memory Profile]" in part:
            title = "长期记忆设定"
        elif "[System Preloaded Memories]" in part:
            title = "主动预加载记忆"
        elif "[早前对话摘录]" in part:
            title = "早前对话摘录（上下文压缩）"

        formatted_parts.append(
            f"<!-- SYSTEM_BLOCK_START: {title} -->\n"
            f"=========================================\n"
            f"## SECTION {idx}: {title}\n"
            f"=========================================\n"
            f"{part}\n"
            f"<!-- SYSTEM_BLOCK_END: {title} -->"
        )

    merged_system = SystemMessage(content="\n\n".join(formatted_parts))
    return [merged_system] + non_system_messages


def resolve_native_system_content(messages: List[BaseMessage], fallback: str) -> str:
    """取原生 Agent 的 system 内容：优先归一化后的首条系统消息。

    原生 Agent 把 system prompt 单独传给 Agent，inputs 又用 `runtime_messages[1:]`
    跳过首条系统消息。这里必须取 normalize_messages_for_llm 合并后的 index 0，
    否则 history 里的 system 注入（宿主 business_context、上下文压缩摘要等）
    会在这条有工具的路径上被静默丢掉。
    """
    first = messages[0] if messages else None
    if isinstance(first, SystemMessage):
        content = _system_content_text(first)
        if content:
            return content
    return fallback


def append_system_instruction(messages: List[BaseMessage], content: str) -> None:
    """Append a runtime instruction without creating a mid-conversation SystemMessage."""
    instruction = (content or "").strip()
    if not instruction:
        return
    messages.append(SystemMessage(content=instruction))
    messages[:] = normalize_messages_for_llm(messages)


def parse_xml_tool_calls(content: str) -> List[Dict[str, Any]]:
    """解析模型输出的 <function_calls> XML 工具调用块。"""
    tool_calls: List[Dict[str, Any]] = []
    match = re.search(r"<function_calls>(.*?)</function_calls>", content, re.DOTALL | re.IGNORECASE)
    if not match:
        match = re.search(r"<function_calls>(.*)", content, re.DOTALL | re.IGNORECASE)
    if not match:
        return tool_calls
    xml_content = match.group(0)
    try:
        from xml.etree import ElementTree as ET

        fixed_xml = xml_content.replace("</invokefunction_calls>", "</invoke></function_calls>")
        if not fixed_xml.endswith("</function_calls>"):
            fixed_xml += "</function_calls>"
        root = ET.fromstring(fixed_xml)
        for invoke in root.findall("invoke"):
            name = invoke.get("name")
            args = {}
            for param in invoke.findall("parameter"):
                p_name = param.get("name")
                p_value = param.text
                if p_name:
                    args[p_name] = p_value
            if name:
                tool_calls.append({"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}"})
    except Exception:
        pass
    return tool_calls


def tools_include_named(tools: List[Any], tool_name: str) -> bool:
    for t in tools or []:
        if getattr(t, "name", None) == tool_name:
            return True
    return False
