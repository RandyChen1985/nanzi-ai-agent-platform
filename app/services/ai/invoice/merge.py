"""双源字段合并：冲突置 null，绝不编造。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from app.services.ai.invoice.schema import empty_fields
from app.services.ai.invoice.types import AMOUNT_TOLERANCE, CRITICAL_FIELDS, FIELD_KEYS, MergeOutcome


def _is_empty(value: Any) -> bool:
    return value is None or value == ""


def _values_equal(a: Any, b: Any) -> bool:
    if _is_empty(a) and _is_empty(b):
        return True
    if _is_empty(a) or _is_empty(b):
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= AMOUNT_TOLERANCE
    return str(a).strip() == str(b).strip()


def merge_field_maps(
    primary: Dict[str, Any],
    secondary: Optional[Dict[str, Any]],
    *,
    contested: Optional[Set[str]] = None,
) -> MergeOutcome:
    fields = empty_fields()
    field_status: Dict[str, Dict[str, Any]] = {}
    candidates: Dict[str, List[Any]] = {}
    needs_user_confirm: List[str] = []
    warnings: List[str] = []

    primary = primary or {}
    secondary = secondary if isinstance(secondary, dict) else None
    keys = list(FIELD_KEYS)
    if contested is not None:
        # 非争议字段只取 primary；争议字段走对齐
        for key in keys:
            if key not in contested:
                fields[key] = primary.get(key)
                if not _is_empty(fields[key]):
                    field_status[key] = {
                        "confidence": "high",
                        "source": "primary",
                        "rule_ok": True,
                    }

    align_keys = keys if contested is None else [k for k in keys if k in contested]

    for key in align_keys:
        p_val = primary.get(key)
        s_val = secondary.get(key) if secondary is not None else None

        if secondary is None:
            fields[key] = p_val
            if not _is_empty(p_val):
                source = "single_source"
                field_status[key] = {
                    "confidence": "medium" if key in CRITICAL_FIELDS else "high",
                    "source": source,
                    "rule_ok": True,
                }
                if key in CRITICAL_FIELDS:
                    needs_user_confirm.append(key)
                    warnings.append(f"{key} 仅单源结果，建议确认")
            continue

        p_empty, s_empty = _is_empty(p_val), _is_empty(s_val)
        if p_empty and s_empty:
            fields[key] = None
            continue
        if not p_empty and s_empty:
            fields[key] = p_val
            field_status[key] = {
                "confidence": "medium",
                "source": "single_source",
                "rule_ok": True,
            }
            if key in CRITICAL_FIELDS:
                needs_user_confirm.append(key)
                warnings.append(f"{key} 仅主模型有值")
            continue
        if p_empty and not s_empty:
            fields[key] = s_val
            field_status[key] = {
                "confidence": "medium",
                "source": "single_source",
                "rule_ok": True,
            }
            if key in CRITICAL_FIELDS:
                needs_user_confirm.append(key)
                warnings.append(f"{key} 仅复核模型有值")
            continue
        if _values_equal(p_val, s_val):
            fields[key] = p_val
            field_status[key] = {
                "confidence": "high",
                "source": "agreed",
                "rule_ok": True,
            }
            continue

        # 冲突：置 null
        fields[key] = None
        candidates[key] = [p_val, s_val]
        field_status[key] = {
            "confidence": "conflict",
            "source": "needs_user_confirm",
            "rule_ok": False,
        }
        needs_user_confirm.append(key)

    # 去重保序
    seen = set()
    confirm_unique: List[str] = []
    for item in needs_user_confirm:
        if item not in seen:
            seen.add(item)
            confirm_unique.append(item)

    return MergeOutcome(
        fields=fields,
        field_status=field_status,
        candidates=candidates,
        needs_user_confirm=confirm_unique,
        warnings=warnings,
    )
