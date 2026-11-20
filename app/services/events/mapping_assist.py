"""AI mapping assist — config-time only helper to simplify entry.

Calls the platform LLM with redacted sample headers/body, then schema-validates
the model JSON into a MappingSpec-compatible draft. Never used on the webhook
hot path; never auto-publishes (caller writes ``mapping_draft`` only).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional

from app.core.llm.client import get_llm_async
from app.services.ai.runtime.agentscope.chat import chat_client_from_handle
from app.services.ai.runtime.agentscope.messages import RuntimeContentBlock, RuntimeMessage
from app.utils.masking import mask_sensitive_data

logger = logging.getLogger(__name__)

_MAPPING_KEYS = frozenset(
    {"external_id", "type_template", "subject", "summary", "detail", "link", "ping_when"}
)
_REQUIRED_MAPPING_KEYS = frozenset({"external_id", "type_template"})

# Simple dotted JSON paths only (optional ``$.`` / ``$`` prefix). No brackets,
# filters, wildcards, or script-like segments — engine cannot evaluate them.
_PATH_RE = re.compile(r"^\$?(?:\.[\w]+)+$|^\$\.?$|^[\w]+(?:\.[\w]+)*$")
_TEMPLATE_PATH_RE = re.compile(r"\{(\$?[\w.]+)\}")

# Obvious token / signature shapes that may appear under non-sensitive header names.
_TOKEN_VALUE_RE = re.compile(
    r"(?i)\b("
    r"bearer\s+[A-Za-z0-9\-._~+/]+=*"
    r"|sha256=[A-Fa-f0-9]{16,}"
    r"|sk-[A-Za-z0-9\-_]{8,}"
    r"|[A-Fa-f0-9]{32,}"
    r"|[A-Za-z0-9_\-]{40,}"
    r")\b"
)

_REDACTED = "***REDACTED***"

_SYSTEM_PROMPT = """你是企业事件来源「映射录入助手」。目的是**简化管理员录入**：根据样例 HTTP 头与 JSON body，以及本源已有配置，草稿化可发布的字段映射与验签头名。

硬性约束：
1. 只输出一个 JSON 对象，不要 Markdown，不要解释性前后文。
2. 运行时不会调用你；结果仅供人编辑、试投后手动发布。
3. 不要回显或猜测完整密钥 / Token；样例可能已脱敏。
4. 路径只能用简单点路径（如 `$.data.order.id` 或 `data.order.id`），禁止数组下标、通配、过滤器、脚本。
5. `type_template` 可用字面量与 `{$.path}` / `{path}` 占位符拼接。
6. 若提供了 current_mapping：在其上修正；合法且仍适用的字段请保留，不要无故清空；仅补齐缺失、修正非法或不匹配样例的字段。
7. 平台标准字段固定为：external_id（必填）、type_template（必填）、subject、summary、detail、link、ping_when。不要发明其它映射键。

JSON Schema（字段语义）：
{
  "mapping": {
    "external_id": "string path — 必填，业务唯一号",
    "type_template": "string — 必填，事件类型",
    "subject": "string path or null — 主题",
    "summary": "string path or null — 摘要",
    "detail": "string path or null — 详情",
    "link": "string path or null — 跳转链接",
    "ping_when": {"path": "string path", "equals": any} or null — 心跳忽略
  },
  "verify_header": "建议的签名头名，如 x-signature / X-Hub-Signature-256",
  "verify_prefix": "可选，如 sha256=；无前缀则 null",
  "notes": "一两句中文说明：对方字段如何对应平台字段，方便人核对"
}
"""


def merge_mapping_with_current(
    ai_mapping: Mapping[str, Any],
    current_mapping: Optional[Mapping[str, Any]],
) -> tuple[Dict[str, Any], tuple[str, ...]]:
    """Overlay AI mapping onto a validated current draft.

    AI-provided keys win; keys omitted by AI keep the current validated value.
    Returns ``(merged, discarded_from_current_cleanup)``.
    """
    base: Dict[str, Any] = {}
    discarded_current: tuple[str, ...] = ()
    if current_mapping:
        try:
            base, discarded_current = validate_mapping_dict(dict(current_mapping))
        except MappingAssistError:
            # Current draft incomplete/invalid — start empty; AI must supply requireds.
            base, discarded_current = {}, ()

    merged = dict(base)
    for key, value in ai_mapping.items():
        if key in _MAPPING_KEYS:
            merged[key] = value

    # Re-validate required fields on the merge result.
    cleaned, discarded_merged = validate_mapping_dict(merged)
    discarded = tuple(dict.fromkeys([*discarded_current, *discarded_merged]))
    return cleaned, discarded


@dataclass(frozen=True)
class MappingDraft:
    """Validated AI suggestion ready to store as ``EventSource.mapping_draft``."""

    mapping: Dict[str, Any]
    verify_header: Optional[str] = None
    verify_prefix: Optional[str] = None
    notes: Optional[str] = None
    discarded_fields: tuple[str, ...] = field(default_factory=tuple)

    def to_mapping_dict(self) -> Dict[str, Any]:
        """MappingSpec-compatible dict (no verify_* / notes)."""
        return dict(self.mapping)


class MappingAssistError(ValueError):
    """Raised when the model output cannot yield a usable mapping draft."""


def redact_samples_for_prompt(
    sample_headers: Optional[Mapping[str, Any]],
    sample_body: Any,
) -> tuple[Dict[str, Any], Any]:
    """Mask secrets / token-like values before they enter the LLM prompt."""
    headers_in = dict(sample_headers or {})
    # Key-aware masking first (Authorization, secret, token, …).
    headers = mask_sensitive_data(headers_in)
    body = mask_sensitive_data(sample_body)
    # Value-shape fallback for signature / opaque token strings.
    if isinstance(headers, dict):
        headers = {str(k): _redact_tokenish(v) for k, v in headers.items()}
    body = _redact_tokenish_tree(body)
    return headers if isinstance(headers, dict) else {}, body


def _redact_tokenish(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    if value in ("******", _REDACTED):
        return value
    if _TOKEN_VALUE_RE.fullmatch(value.strip()) or _TOKEN_VALUE_RE.search(value):
        return _TOKEN_VALUE_RE.sub(_REDACTED, value)
    return value


def _redact_tokenish_tree(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _redact_tokenish_tree(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_tokenish_tree(v) for v in value]
    return _redact_tokenish(value)


def _is_legal_path(path: str) -> bool:
    cleaned = (path or "").strip()
    if not cleaned:
        return False
    # Reject brackets / wildcards / recursive descent early.
    if any(ch in cleaned for ch in "[]*()") or ".." in cleaned:
        return False
    return bool(_PATH_RE.match(cleaned))


def _is_legal_type_template(template: str) -> bool:
    text = (template or "").strip()
    if not text:
        return False
    for match in _TEMPLATE_PATH_RE.finditer(text):
        if not _is_legal_path(match.group(1)):
            return False
    # Bare path-only templates without braces are allowed as constant types.
    return True


def _extract_json_object(raw: str) -> Dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        raise MappingAssistError("empty model response")

    candidates = [text]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())

    decoder = json.JSONDecoder()
    last_error: Optional[Exception] = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
            last_error = MappingAssistError("model JSON root is not an object")
        except json.JSONDecodeError as exc:
            last_error = exc

        for start, ch in enumerate(candidate):
            if ch != "{":
                continue
            try:
                parsed, _end = decoder.raw_decode(candidate[start:])
            except json.JSONDecodeError as exc:
                last_error = exc
                continue
            if isinstance(parsed, dict):
                return parsed

    raise MappingAssistError(f"cannot parse model JSON: {last_error}")


def validate_mapping_dict(raw: Mapping[str, Any]) -> tuple[Dict[str, Any], tuple[str, ...]]:
    """Schema-validate MappingSpec fields; discard illegal paths / unknown keys.

    Returns ``(cleaned_mapping, discarded_field_names)``.
    Raises ``MappingAssistError`` if required fields are missing after cleanup.
    """
    if not isinstance(raw, Mapping):
        raise MappingAssistError("mapping must be an object")

    discarded: list[str] = []
    cleaned: Dict[str, Any] = {}

    for key in raw.keys():
        if key not in _MAPPING_KEYS:
            discarded.append(str(key))

    for key in _MAPPING_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if value is None:
            continue

        if key == "type_template":
            if not isinstance(value, str) or not _is_legal_type_template(value):
                discarded.append(key)
                continue
            cleaned[key] = value.strip()
            continue

        if key == "ping_when":
            if not isinstance(value, Mapping):
                discarded.append(key)
                continue
            path = value.get("path")
            if not isinstance(path, str) or not _is_legal_path(path):
                discarded.append(key)
                continue
            # Drop unknown ping_when keys.
            cleaned[key] = {"path": path.strip(), "equals": value.get("equals")}
            continue

        # Path fields: external_id / subject / summary / detail / link
        if not isinstance(value, str) or not _is_legal_path(value):
            discarded.append(key)
            continue
        cleaned[key] = value.strip()

    missing = [k for k in _REQUIRED_MAPPING_KEYS if k not in cleaned]
    if missing:
        raise MappingAssistError(
            f"mapping missing required fields after validation: {', '.join(missing)}"
        )

    return cleaned, tuple(discarded)


def parse_model_mapping_response(raw_text: str) -> MappingDraft:
    """Parse + validate LLM JSON into a MappingDraft (no IO)."""
    data = _extract_json_object(raw_text)
    mapping_raw = data.get("mapping")
    if mapping_raw is None and any(k in data for k in _REQUIRED_MAPPING_KEYS):
        # Tolerate models that flatten MappingSpec fields to the root.
        mapping_raw = {k: data.get(k) for k in _MAPPING_KEYS if k in data}
    if not isinstance(mapping_raw, Mapping):
        raise MappingAssistError("response missing mapping object")

    mapping, discarded = validate_mapping_dict(mapping_raw)

    verify_header = data.get("verify_header")
    if verify_header is not None:
        verify_header = str(verify_header).strip() or None
        if verify_header and len(verify_header) > 64:
            verify_header = verify_header[:64]

    verify_prefix = data.get("verify_prefix")
    if verify_prefix is not None:
        verify_prefix = str(verify_prefix).strip() or None

    notes = data.get("notes")
    if notes is not None:
        notes = str(notes).strip() or None

    return MappingDraft(
        mapping=mapping,
        verify_header=verify_header,
        verify_prefix=verify_prefix,
        notes=notes,
        discarded_fields=discarded,
    )


def _build_user_prompt(
    *,
    safe_headers: Mapping[str, Any],
    safe_body: Any,
    user_hint: Optional[str],
    source_name: Optional[str] = None,
    source_description: Optional[str] = None,
    verify_header: Optional[str] = None,
    verify_prefix: Optional[str] = None,
    current_mapping: Optional[Mapping[str, Any]] = None,
) -> str:
    parts = [
        "请根据以下样例与本源已有配置，生成/修正映射录入草案（仅配置态，简化录入）。",
        "",
        "sample_headers:",
        json.dumps(safe_headers, ensure_ascii=False, indent=2),
        "",
        "sample_body:",
        json.dumps(safe_body, ensure_ascii=False, indent=2),
    ]
    meta: Dict[str, Any] = {}
    if source_name and str(source_name).strip():
        meta["source_name"] = str(source_name).strip()
    if source_description and str(source_description).strip():
        meta["source_description"] = str(source_description).strip()
    if verify_header and str(verify_header).strip():
        meta["verify_header"] = str(verify_header).strip()
    if verify_prefix is not None:
        meta["verify_prefix"] = str(verify_prefix).strip() or None
    if meta:
        parts.extend(["", "source_context:", json.dumps(meta, ensure_ascii=False, indent=2)])
    if current_mapping:
        parts.extend(
            [
                "",
                "current_mapping（请在此基础上修正，勿无故清空合法字段）:",
                json.dumps(dict(current_mapping), ensure_ascii=False, indent=2),
            ]
        )
    if user_hint and str(user_hint).strip():
        parts.extend(["", "user_hint:", str(user_hint).strip()])
    return "\n".join(parts)


async def suggest_mapping(
    *,
    sample_headers: Optional[Mapping[str, Any]] = None,
    sample_body: Any = None,
    user_hint: Optional[str] = None,
    source_name: Optional[str] = None,
    source_description: Optional[str] = None,
    verify_header: Optional[str] = None,
    verify_prefix: Optional[str] = None,
    current_mapping: Optional[Mapping[str, Any]] = None,
) -> MappingDraft:
    """Call platform LLM and return a schema-validated MappingDraft.

    When ``current_mapping`` is provided, AI results are overlaid onto the
    validated current draft (AI keys win; omitted keys keep current).

    Tests must mock ``get_llm_async`` / ``chat_client_from_handle``.
    """
    if sample_body is None:
        raise MappingAssistError("sample_body is required")

    safe_headers, safe_body = redact_samples_for_prompt(sample_headers, sample_body)
    # Defense in depth: never put obvious full secrets into the prompt string.
    user_text = _build_user_prompt(
        safe_headers=safe_headers,
        safe_body=safe_body,
        user_hint=user_hint,
        source_name=source_name,
        source_description=source_description,
        verify_header=verify_header,
        verify_prefix=verify_prefix,
        current_mapping=current_mapping,
    )

    llm = await get_llm_async()
    if not llm:
        raise MappingAssistError("LLM not configured")

    chat_client = chat_client_from_handle(llm)
    messages = [
        RuntimeMessage(
            role="system",
            content=[RuntimeContentBlock(type="text", text=_SYSTEM_PROMPT)],
        ),
        RuntimeMessage(
            role="user",
            content=[RuntimeContentBlock(type="text", text=user_text)],
        ),
    ]
    raw_text = await chat_client.generate_text(messages)
    logger.info("mapping assist LLM returned chars=%s", len(raw_text or ""))
    draft = parse_model_mapping_response(raw_text or "")
    if not current_mapping:
        return draft

    merged, discarded = merge_mapping_with_current(draft.mapping, current_mapping)
    return MappingDraft(
        mapping=merged,
        verify_header=draft.verify_header,
        verify_prefix=draft.verify_prefix,
        notes=draft.notes,
        discarded_fields=tuple(dict.fromkeys([*draft.discarded_fields, *discarded])),
    )
