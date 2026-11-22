"""发票识别共享常量与类型。"""
from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional

VERIFY_MODES = frozenset({"auto", "always", "off"})
DEFAULT_VERIFY_MODE = "auto"

FIELD_KEYS = (
    "invoice_code",
    "invoice_number",
    "invoice_date",
    "buyer_name",
    "buyer_tax_id",
    "seller_name",
    "seller_tax_id",
    "currency",
    "amount_net",
    "tax_amount",
    "amount_total",
    "invoice_no",
    "vendor_name",
    "vendor_vat",
    "bill_to",
    "line_items_summary",
)

CRITICAL_FIELDS = frozenset(
    {
        "amount_total",
        "invoice_number",
        "invoice_code",
        "invoice_no",
        "invoice_date",
        "seller_tax_id",
        "vendor_vat",
        "vendor_name",
    }
)

AMOUNT_TOLERANCE = 0.05

CN_REQUIRED = frozenset({"invoice_number", "amount_total", "invoice_date"})
OVERSEAS_REQUIRED = frozenset({"invoice_no", "amount_total", "invoice_date"})


class RuleResult(NamedTuple):
    ok: bool
    failures: List[str]
    low_confidence_fields: List[str]


class MergeOutcome(NamedTuple):
    fields: Dict[str, Any]
    field_status: Dict[str, Dict[str, Any]]
    candidates: Dict[str, List[Any]]
    needs_user_confirm: List[str]
    warnings: List[str]
