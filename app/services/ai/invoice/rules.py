"""发票字段确定性规则校验（不调 LLM）。"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from app.services.ai.invoice.types import (
    AMOUNT_TOLERANCE,
    CN_REQUIRED,
    CRITICAL_FIELDS,
    OVERSEAS_REQUIRED,
    RuleResult,
)

_TAX_ID_RE = re.compile(r"^[0-9A-Z]{15,20}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_DATE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_invoice_fields(fields: Dict[str, Any], region: str) -> RuleResult:
    failures: List[str] = []
    low: List[str] = []
    region_key = (region or "auto").strip().lower()

    required = CN_REQUIRED if region_key == "cn" else OVERSEAS_REQUIRED if region_key == "overseas" else (
        CN_REQUIRED | OVERSEAS_REQUIRED
    )
    # auto：至少要有 amount_total + 任一票号类字段
    if region_key == "auto":
        if fields.get("amount_total") is None:
            low.append("amount_total")
        if not fields.get("invoice_number") and not fields.get("invoice_no"):
            low.append("invoice_number")
            low.append("invoice_no")
    else:
        for key in required:
            if fields.get(key) in (None, ""):
                low.append(key)

    net = fields.get("amount_net")
    tax = fields.get("tax_amount")
    total = fields.get("amount_total")
    if isinstance(net, (int, float)) and isinstance(tax, (int, float)) and isinstance(total, (int, float)):
        if abs((net + tax) - total) > AMOUNT_TOLERANCE:
            failures.append("价税合计与净额+税额不一致")

    for key in ("amount_net", "tax_amount", "amount_total"):
        value = fields.get(key)
        if isinstance(value, (int, float)) and value < 0:
            failures.append(f"{key} 不能为负数")

    date = fields.get("invoice_date")
    if date and not _DATE_ISO.match(str(date)):
        failures.append("invoice_date 格式无效")

    if region_key in {"cn", "auto"}:
        for tax_key in ("seller_tax_id", "buyer_tax_id"):
            tax_id = fields.get(tax_key)
            if tax_id and not _TAX_ID_RE.match(str(tax_id).upper().replace(" ", "")):
                failures.append(f"{tax_key} 形态不符合启发式")

    currency = fields.get("currency")
    if currency and not _CURRENCY_RE.match(str(currency)):
        failures.append("currency 须为 3 位字母")

    # 缺关键字段也算低置信
    for key in CRITICAL_FIELDS:
        if key in low:
            continue
        if region_key == "cn" and key in {"invoice_no", "vendor_vat", "vendor_name"}:
            continue
        if region_key == "overseas" and key in {"invoice_number", "invoice_code", "seller_tax_id"}:
            continue
        if fields.get(key) in (None, "") and key in (
            required if region_key != "auto" else {"amount_total", "invoice_date"}
        ):
            if key not in low:
                low.append(key)

    # 去重保序
    seen = set()
    low_unique: List[str] = []
    for item in low:
        if item not in seen:
            seen.add(item)
            low_unique.append(item)

    return RuleResult(ok=not failures, failures=failures, low_confidence_fields=low_unique)
