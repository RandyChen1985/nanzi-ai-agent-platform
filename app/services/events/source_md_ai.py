"""AI helpers for event-source Markdown exchange (config-time only).

- ``normalize_markdown``: valid MD passes through; dirty / prose drafts go through
  the platform LLM and are re-serialized to ``nanzi.event_source/v1``.
- ``render_readable_body``: deterministic Chinese review body (no LLM); used by
  export ``readable=1``.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Mapping, Optional

from app.core.llm.client import get_llm_async
from app.services.ai.runtime.agentscope.chat import chat_client_from_handle
from app.services.ai.runtime.agentscope.messages import RuntimeContentBlock, RuntimeMessage
from app.services.events.source_md import (
    SOURCE_MD_SCHEMA,
    SourceMdDocument,
    SourceMdError,
    SourceMdRoute,
    dumps_source_md,
    loads_source_md,
)
from app.utils.masking import mask_sensitive_data

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = f"""你是企业事件来源「Markdown 配置整理助手」。把管理员粘贴的半成品说明 / 残缺 YAML / 自然语言，整理成可导入的事件来源配置。

硬性约束：
1. 只输出一个 JSON 对象，不要 Markdown 围栏外的解释。
2. 运行时 webhook 不会调用你；结果仅供人预览后导入。
3. 不要编造或回显完整密钥；secret 只用 {{"mode":"ref","hint":"missing"}} 或保留文稿里已有的 plaintext（若有）。
4. mapping 路径只能用简单点路径（如 $.data.id），禁止数组下标、通配、过滤器。
5. schema 必须是 "{SOURCE_MD_SCHEMA}"。
6. mapping 必填 external_id 与 type_template；routes 为数组（可空）。

JSON Schema：
{{
  "schema": "{SOURCE_MD_SCHEMA}",
  "source_key": "稳定英文键，小写连字符",
  "name": "中文显示名",
  "description": "可选说明",
  "enabled": true,
  "verify_header": "x-signature",
  "verify_prefix": "sha256=" 或 null,
  "secret": {{"mode":"ref","hint":"missing"}},
  "mapping": {{
    "external_id": "$.path",
    "type_template": "type.or.{{$.path}}",
    "subject": null,
    "summary": null,
    "detail": null,
    "link": null
  }},
  "routes": [
    {{
      "type_pattern": "prefix.*",
      "dispatch_mode": "direct",
      "target_agent_id": "agent-id",
      "priority": 100,
      "enabled": true,
      "prompt_template": null
    }}
  ],
  "body": "可选中文说明正文"
}}
"""

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def _extract_json_object(raw: str) -> Dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        raise SourceMdError("AI 返回为空，无法整理 Markdown")
    candidates = [text]
    fenced = _JSON_FENCE_RE.search(text)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    decoder = json.JSONDecoder()
    last_error: Optional[Exception] = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
            last_error = SourceMdError("AI JSON 根节点不是对象")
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
    raise SourceMdError(f"无法解析 AI JSON：{last_error}")


def _document_from_ai_payload(data: Mapping[str, Any]) -> SourceMdDocument:
    payload = dict(data)
    verify = payload.get("verify")
    if isinstance(verify, dict):
        payload.setdefault("verify_header", verify.get("header") or "x-signature")
        if "prefix" in verify and "verify_prefix" not in payload:
            payload["verify_prefix"] = verify.get("prefix")
        if "secret" in verify and "secret" not in payload:
            payload["secret"] = verify.get("secret")
    payload.setdefault("schema", SOURCE_MD_SCHEMA)
    # from_dict does not read schema; loads path does. Use from_dict for structure.
    return SourceMdDocument.from_dict(payload)


async def normalize_markdown(markdown: str) -> str:
    """Return importable ``nanzi.event_source/v1`` Markdown.

    Already-valid documents pass through unchanged. Otherwise call the platform
    LLM, validate into ``SourceMdDocument``, and re-dump. Raises ``SourceMdError``
    when the model is unavailable or output cannot be validated.
    """
    text = markdown if isinstance(markdown, str) else str(markdown or "")
    try:
        loads_source_md(text)
        return text
    except SourceMdError:
        pass

    safe_text = mask_sensitive_data(text)
    if not isinstance(safe_text, str):
        safe_text = str(safe_text)

    llm = await get_llm_async()
    if not llm:
        raise SourceMdError(
            "文稿不是合法事件来源 MD，且未配置大模型，无法自动整理；"
            "请补全 YAML frontmatter（schema: nanzi.event_source/v1）后再导入"
        )

    chat_client = chat_client_from_handle(llm)
    messages = [
        RuntimeMessage(
            role="system",
            content=[RuntimeContentBlock(type="text", text=_SYSTEM_PROMPT)],
        ),
        RuntimeMessage(
            role="user",
            content=[
                RuntimeContentBlock(
                    type="text",
                    text=(
                        "请把下面的半成品整理成合规 JSON（字段见系统说明）：\n\n"
                        f"{safe_text}"
                    ),
                )
            ],
        ),
    ]
    raw_text = await chat_client.generate_text(messages)
    logger.info("source_md_ai normalize LLM returned chars=%s", len(raw_text or ""))
    try:
        data = _extract_json_object(raw_text or "")
        doc = _document_from_ai_payload(data)
    except SourceMdError:
        raise
    except Exception as exc:  # noqa: BLE001 — surface as importable error
        raise SourceMdError(f"AI 整理结果无法校验：{exc}") from exc

    # Prefer AI body; else keep original prose as body for human review.
    if not (doc.body or "").strip():
        doc.body = text.strip()[:4000]
    return dumps_source_md(doc, include_secret=doc.secret.get("mode") == "plaintext")


async def render_readable_body(doc: SourceMdDocument) -> str:
    """Build a short Chinese Markdown body from structured fields (no LLM)."""
    lines: List[str] = [
        f"# {doc.name}",
        "",
        f"- **来源键**：`{doc.source_key}`",
        f"- **启用**：{'是' if doc.enabled else '否'}",
    ]
    if doc.description:
        lines.extend(["", "## 说明", "", str(doc.description).strip(), ""])

    lines.extend(
        [
            "## 验签",
            "",
            f"- 请求头：`{doc.verify_header}`",
            f"- 前缀：`{doc.verify_prefix or '（无）'}`",
            "- 密钥：导出默认已脱敏；本机勾选「含明文」才可见。",
            "",
            "## 映射（导入仅入草稿）",
            "",
        ]
    )
    mapping = doc.mapping or {}
    for key in ("external_id", "type_template", "subject", "summary", "detail", "link"):
        if key in mapping and mapping[key] is not None:
            lines.append(f"- `{key}` → `{mapping[key]}`")
    if "ping_when" in mapping and mapping["ping_when"] is not None:
        lines.append(f"- `ping_when` → `{mapping['ping_when']!r}`")

    lines.extend(["", "## 路由", ""])
    if not doc.routes:
        lines.append("（无路由）")
    else:
        for idx, route in enumerate(doc.routes, start=1):
            lines.append(
                f"{idx}. `{route.type_pattern}` → `{route.target_agent_id}` "
                f"（{route.dispatch_mode}，优先级 {route.priority}，"
                f"{'启用' if route.enabled else '停用'}）"
            )

    lines.extend(
        [
            "",
            "> 导入后映射写入草稿，需试投确认后再发布；MD 未列出的既有路由不会被删除。",
            "",
            "## 外部对接（查结局）",
            "",
            f"- 入站：`POST /api/v1/events/in/{doc.source_key}`",
            "- 查结局：`GET /api/v1/events/{event}`，`Authorization: Bearer <来源密钥>`",
            "- 平台**不**主动回调对方 URL；对接方用入站应答中的 `event` 轮询 `runs[].summary`。",
            "- 入站/查结局均校验来源 IP 策略；未配置或未放行返回 403。",
            "- `runs[].state`：`queued` / `running` / `paused` / `done` / `cancelled`（无 `claimed`）。",
            "- 完整 curl 与字段说明：事件中心「帮助 → 给对方看的对接说明」（与本「配置 Markdown」分离）。",
            "",
        ]
    )
    return "\n".join(lines)
