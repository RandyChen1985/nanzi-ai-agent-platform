"""发票识别编排：auto / always / off。"""
from __future__ import annotations

import base64
import logging
import os
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set

from app.services.ai.invoice.merge import merge_field_maps
from app.services.ai.invoice.prompts import (
    primary_extract_prompt,
    region_only_prompt,
    secondary_fields_prompt,
)
from app.services.ai.invoice.rules import validate_invoice_fields
from app.services.ai.invoice.schema import (
    build_result_shell,
    empty_fields,
    normalize_fields,
    parse_model_json,
)
from app.services.ai.invoice.types import CRITICAL_FIELDS, VERIFY_MODES

logger = logging.getLogger(__name__)

VisionInvoke = Callable[[str, str, str], Awaitable[str]]


def image_path_to_data_url(path: str) -> str:
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext == "jpg":
        ext = "jpeg"
    with open(path, "rb") as handle:
        raw = handle.read()
    return f"data:image/{ext};base64,{base64.b64encode(raw).decode('utf-8')}"


def _detect_region(payload: Dict[str, Any], requested: str) -> Optional[str]:
    requested = (requested or "auto").strip().lower()
    if requested in {"cn", "overseas"}:
        return requested
    raw = payload.get("region")
    if raw is None:
        return None
    value = str(raw).strip().lower()
    if value in {"cn", "overseas"}:
        return value
    return None


async def _extract_with_chain(
    *,
    chain: List[str],
    data_url: str,
    prompt: str,
    vision_invoke: VisionInvoke,
    models_used: List[str],
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    last_error = "extract_invalid"
    for model in chain:
        try:
            text = await vision_invoke(model, data_url, prompt)
            models_used.append(model)
            parsed = parse_model_json(text)
            if parsed is not None:
                return parsed, None
            last_error = "extract_invalid"
        except Exception as exc:  # noqa: BLE001
            logger.warning("invoice vision call failed model=%s: %s", model, exc)
            models_used.append(model)
            last_error = "all_models_failed"
    return None, last_error


def _contested_from_rules(fields: Dict[str, Any], region: str) -> Set[str]:
    result = validate_invoice_fields(fields, region or "auto")
    contested: Set[str] = set(result.low_confidence_fields)
    if not result.ok:
        # 金额类规则失败时复核金额字段
        for key in ("amount_net", "tax_amount", "amount_total"):
            contested.add(key)
    for key in CRITICAL_FIELDS:
        if fields.get(key) in (None, ""):
            contested.add(key)
    return contested


async def run_invoice_recognition(
    *,
    image_path: str,
    region: str = "auto",
    verify_mode: str = "auto",
    vision_invoke: VisionInvoke,
    chain: List[str],
    data_url: Optional[str] = None,
) -> Dict[str, Any]:
    started = time.perf_counter()
    mode = (verify_mode or "auto").strip().lower()
    if mode not in VERIFY_MODES:
        mode = "auto"
    models_used: List[str] = []
    warnings: List[str] = []

    if not chain:
        return build_result_shell(
            ok=False,
            error_code="no_vision_model",
            error_message="未配置可用的多模态模型",
            verify_mode_applied=mode,
            timing_ms=int((time.perf_counter() - started) * 1000),
        )

    try:
        url = data_url or image_path_to_data_url(image_path)
    except Exception as exc:  # noqa: BLE001
        return build_result_shell(
            ok=False,
            error_code="path_invalid",
            error_message=str(exc),
            verify_mode_applied=mode,
            timing_ms=int((time.perf_counter() - started) * 1000),
        )

    primary_raw, err = await _extract_with_chain(
        chain=chain,
        data_url=url,
        prompt=primary_extract_prompt(region),
        vision_invoke=vision_invoke,
        models_used=models_used,
    )
    if primary_raw is None:
        return build_result_shell(
            ok=False,
            error_code=err or "all_models_failed",
            error_message="所有多模态模型均未能返回可用 JSON",
            verify_mode_applied=mode,
            models_used=models_used,
            timing_ms=int((time.perf_counter() - started) * 1000),
        )

    primary_fields = normalize_fields(primary_raw)
    region_detected = _detect_region(primary_raw, region)
    effective_region = region_detected or ((region or "auto").strip().lower() if region != "auto" else "auto")

    # region=auto 且不确定：尝试第二台只判 region
    if (region or "auto").strip().lower() == "auto" and region_detected is None and len(chain) > 1:
        secondary_models = [m for m in chain if m not in models_used] or chain[1:]
        if secondary_models:
            try:
                text = await vision_invoke(secondary_models[0], url, region_only_prompt())
                models_used.append(secondary_models[0])
                parsed = parse_model_json(text) or {}
                region_detected = _detect_region(parsed, "auto")
                if region_detected:
                    effective_region = region_detected
            except Exception as exc:  # noqa: BLE001
                logger.warning("invoice region-only verify failed: %s", exc)

    needs_confirm: List[str] = []
    if (region or "auto").strip().lower() == "auto" and region_detected is None:
        needs_confirm.append("region")
        warnings.append("未能确定票种（国内/海外），请确认")

    rule = validate_invoice_fields(primary_fields, effective_region if effective_region != "auto" else "auto")
    secondary_fields: Optional[Dict[str, Any]] = None
    contested: Optional[Set[str]] = None
    secondary_triggered = False

    remaining = [m for m in chain if m not in models_used]
    if not remaining and len(chain) > 1:
        # 允许复用链上第二台（主抽可能已用过多台）
        remaining = [m for m in chain[1:] if m != models_used[0]] if models_used else chain[1:]

    if mode == "off":
        if not rule.ok or rule.low_confidence_fields:
            needs_confirm.extend(rule.low_confidence_fields)
            for failure in rule.failures:
                warnings.append(failure)
            warnings.append("未启用互验（verify_mode=off）")
            for key in rule.low_confidence_fields:
                if primary_fields.get(key) is not None and key in (
                    "amount_total",
                    "invoice_number",
                    "invoice_no",
                ):
                    # 规则失败的金额：置空要求确认
                    pass
            if not rule.ok:
                for key in ("amount_net", "tax_amount", "amount_total"):
                    if key not in needs_confirm:
                        needs_confirm.append(key)
                    primary_fields[key] = None
        merge = merge_field_maps(primary_fields, None)
        needs_confirm.extend(merge.needs_user_confirm)
        warnings.extend(merge.warnings)
        field_status = merge.field_status
        candidates = merge.candidates
        fields = merge.fields
    elif mode == "always":
        if not remaining:
            warnings.append("仅单模型，无法互验")
            merge = merge_field_maps(primary_fields, None)
            needs_confirm.extend(merge.needs_user_confirm)
            warnings.extend(merge.warnings)
            field_status = merge.field_status
            candidates = merge.candidates
            fields = merge.fields
        else:
            secondary_triggered = True
            sec_raw, _ = await _extract_with_chain(
                chain=remaining[:1],
                data_url=url,
                prompt=primary_extract_prompt(effective_region if effective_region != "auto" else "auto"),
                vision_invoke=vision_invoke,
                models_used=models_used,
            )
            secondary_fields = normalize_fields(sec_raw or {})
            merge = merge_field_maps(primary_fields, secondary_fields, contested=None)
            needs_confirm.extend(merge.needs_user_confirm)
            warnings.extend(merge.warnings)
            if not rule.ok:
                warnings.extend(rule.failures)
            field_status = merge.field_status
            candidates = merge.candidates
            fields = merge.fields
    else:
        # auto
        contested = _contested_from_rules(primary_fields, effective_region if effective_region != "auto" else "auto")
        if not rule.ok:
            warnings.extend(rule.failures)
        if contested and remaining:
            secondary_triggered = True
            sec_raw, _ = await _extract_with_chain(
                chain=remaining[:1],
                data_url=url,
                prompt=secondary_fields_prompt(contested),
                vision_invoke=vision_invoke,
                models_used=models_used,
            )
            secondary_fields = normalize_fields(sec_raw or {})
            # 只保留争议键
            secondary_fields = {
                k: secondary_fields.get(k) for k in contested
            }
            merge = merge_field_maps(primary_fields, secondary_fields, contested=contested)
            needs_confirm.extend(merge.needs_user_confirm)
            warnings.extend(merge.warnings)
            field_status = merge.field_status
            candidates = merge.candidates
            fields = merge.fields
        else:
            if contested and not remaining:
                warnings.append("需要复核但无可用第二模型")
                needs_confirm.extend(sorted(contested))
                for key in contested:
                    if key in ("amount_net", "tax_amount", "amount_total") and not rule.ok:
                        primary_fields[key] = None
            merge = merge_field_maps(primary_fields, None)
            needs_confirm.extend(merge.needs_user_confirm)
            warnings.extend(merge.warnings)
            field_status = merge.field_status
            candidates = merge.candidates
            fields = merge.fields

    # 去重 confirm
    seen = set()
    confirm_unique: List[str] = []
    for item in needs_confirm:
        if item and item not in seen:
            seen.add(item)
            confirm_unique.append(item)

    result = build_result_shell(
        ok=True,
        region=effective_region if effective_region != "auto" else region_detected,
        region_detected=region_detected,
        verify_mode_applied=mode,
        fields=fields,
        field_status=field_status,
        candidates=candidates,
        warnings=list(dict.fromkeys(warnings)),
        needs_user_confirm=confirm_unique,
        models_used=models_used,
        timing_ms=int((time.perf_counter() - started) * 1000),
    )
    result["_secondary_triggered"] = secondary_triggered
    return result
