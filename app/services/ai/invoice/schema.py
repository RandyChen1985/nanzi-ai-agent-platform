"""发票字段空壳、规范化与模型 JSON 解析。"""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

from app.services.ai.invoice.types import FIELD_KEYS

_DATE_YMD = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$")
_DATE_CN = re.compile(r"^(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?$")
_JSON_OBJECT = re.compile(r"\{[\s\S]*\}")


def empty_fields() -> Dict[str, Any]:
    return {key: None for key in FIELD_KEYS}


def _normalize_date(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    match = _DATE_YMD.match(text) or _DATE_CN.match(text)
    if not match:
        return text
    year, month, day = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    try:
        return f"{year:04d}-{month:02d}-{day:02d}"
    except (ValueError, OverflowError):
        return text


def _normalize_amount(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip().replace(",", "").replace("￥", "").replace("$", "")
    if not text:
        return None
    try:
        return float(Decimal(text))
    except (InvalidOperation, ValueError):
        return None


def _normalize_str(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


_AMOUNT_KEYS = frozenset({"amount_net", "tax_amount", "amount_total"})


def normalize_fields(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    base = empty_fields()
    if not isinstance(raw, dict):
        return base
    for key in FIELD_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key in _AMOUNT_KEYS:
            base[key] = _normalize_amount(value)
        elif key == "invoice_date":
            base[key] = _normalize_date(value)
        elif key == "currency":
            cur = _normalize_str(value)
            base[key] = cur.upper() if cur else None
        else:
            base[key] = _normalize_str(value)
    return base


def parse_model_json(text: str) -> Optional[Dict[str, Any]]:
    raw = str(text or "").strip()
    if not raw:
        return None
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
        if raw.lower().startswith("json"):
            raw = raw[4:].lstrip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    match = _JSON_OBJECT.search(str(text or ""))
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def build_result_shell(
    *,
    ok: bool = True,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
    region: Optional[str] = None,
    region_detected: Optional[str] = None,
    verify_mode_applied: str = "auto",
    fields: Optional[Dict[str, Any]] = None,
    field_status: Optional[Dict[str, Any]] = None,
    candidates: Optional[Dict[str, Any]] = None,
    warnings: Optional[list] = None,
    needs_user_confirm: Optional[list] = None,
    models_used: Optional[list] = None,
    timing_ms: Optional[int] = None,
) -> Dict[str, Any]:
    return {
        "ok": bool(ok),
        "error_code": error_code,
        "error_message": error_message,
        "region": region,
        "region_detected": region_detected,
        "verify_mode_applied": verify_mode_applied,
        "fields": fields if fields is not None else empty_fields(),
        "field_status": field_status or {},
        "candidates": candidates or {},
        "warnings": list(warnings or []),
        "needs_user_confirm": list(needs_user_confirm or []),
        "models_used": list(models_used or []),
        "timing_ms": timing_ms,
    }
