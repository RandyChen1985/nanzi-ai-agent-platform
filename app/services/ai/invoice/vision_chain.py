"""发票识别多模态候选链与 verify_mode 解析。"""
from __future__ import annotations

import logging
from typing import Any, List, Optional

from app.services.ai.invoice.types import DEFAULT_VERIFY_MODE, VERIFY_MODES

logger = logging.getLogger(__name__)

CONFIG_PRIMARY = "invoice_vision_primary"
CONFIG_SECONDARY = "invoice_vision_secondary"
CONFIG_FALLBACKS = "invoice_vision_fallbacks"
CONFIG_VERIFY_DEFAULT = "invoice_verify_mode_default"


def resolve_verify_mode(arg: Optional[str], default_from_config: Optional[str]) -> str:
    candidate = str(arg or "").strip().lower()
    if candidate in VERIFY_MODES:
        return candidate
    config_val = str(default_from_config or "").strip().lower()
    if config_val in VERIFY_MODES:
        return config_val
    return DEFAULT_VERIFY_MODE


def _split_models(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    parts = []
    for piece in str(raw).replace(";", ",").split(","):
        name = piece.strip()
        if name:
            parts.append(name)
    return parts


async def resolve_invoice_vision_chain() -> List[str]:
    """有序去重：primary → secondary → fallbacks；primary 空则回退 multimodal_model_name。"""
    from app.services.ai.multimodal_support import (
        MULTIMODAL_CONFIG_KEY,
        model_supports_multimodal,
    )
    from app.services.config_service import ConfigService

    primary = (await ConfigService.get(CONFIG_PRIMARY) or "").strip()
    if not primary:
        primary = (await ConfigService.get(MULTIMODAL_CONFIG_KEY) or "").strip()
    secondary = (await ConfigService.get(CONFIG_SECONDARY) or "").strip()
    fallbacks_raw = await ConfigService.get(CONFIG_FALLBACKS)

    ordered: List[str] = []
    for name in [primary, secondary, *_split_models(fallbacks_raw)]:
        if not name or name in ordered:
            continue
        try:
            supports = await model_supports_multimodal(name)
        except Exception:  # noqa: BLE001
            logger.warning("invoice vision chain: failed to check model %s", name, exc_info=True)
            supports = None
        if supports is False:
            continue
        ordered.append(name)
    return ordered


async def resolve_default_verify_mode() -> str:
    from app.services.config_service import ConfigService

    raw = await ConfigService.get(CONFIG_VERIFY_DEFAULT)
    return resolve_verify_mode(None, raw)


async def invoke_vision_json(*, model: str, image_data_url: str, prompt: str) -> str:
    """调用指定多模态模型，返回文本（期望为 JSON）。"""
    from app.services.ai.config import AgentConfigProvider
    from app.services.ai.runtime.agentscope.compat import HumanMessage

    human = HumanMessage(
        content=[
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ]
    )
    llm = await AgentConfigProvider.get_configured_llm(
        streaming=False,
        model_override=model,
        temp_override=0.0,
    )
    response = await llm.ainvoke([human])
    content = getattr(response, "content", None)
    if isinstance(content, list):
        parts = [str(item.get("text") if isinstance(item, dict) else item) for item in content]
        return "".join(parts).strip()
    return str(content or response or "").strip()
