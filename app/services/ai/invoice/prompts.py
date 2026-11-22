"""发票多模态抽取提示词。"""
from __future__ import annotations

from typing import Iterable, Optional

_FIELD_LIST = (
    "invoice_code, invoice_number, invoice_date, buyer_name, buyer_tax_id, "
    "seller_name, seller_tax_id, currency, amount_net, tax_amount, amount_total, "
    "invoice_no, vendor_name, vendor_vat, bill_to, line_items_summary, region"
)


def primary_extract_prompt(region: str) -> str:
    region = (region or "auto").strip().lower()
    region_hint = {
        "cn": "这是中国增值税发票，优先填写 invoice_code/invoice_number/购销方税号，currency 通常为 CNY。",
        "overseas": "这是海外 Invoice，优先填写 invoice_no/vendor_name/vendor_vat/currency/bill_to。",
        "auto": "先判断是中国增值税发票还是海外 Invoice，写入 region 为 cn 或 overseas，再填对应字段。",
    }.get(region, "先判断票种。")
    return (
        "你是票据结构化抽取器。只输出一个 JSON 对象，不要 Markdown，不要解释。\n"
        f"{region_hint}\n"
        f"字段键（缺失填 null）：{_FIELD_LIST}\n"
        "金额用数字；日期尽量 YYYY-MM-DD；不要编造看不清的字段，看不清填 null。\n"
        "JSON 顶层必须包含 region（cn 或 overseas）。"
    )


def secondary_fields_prompt(field_names: Iterable[str]) -> str:
    names = ", ".join(sorted({str(n).strip() for n in field_names if str(n).strip()}))
    return (
        "你是票据字段复核器。只输出一个 JSON 对象，不要 Markdown。\n"
        f"只填写这些键，其它键不要出现：{names}\n"
        "看不清填 null；不要编造。"
    )


def region_only_prompt() -> str:
    return (
        "判断图片是中国增值税发票还是海外 Invoice。"
        '只输出 JSON：{"region":"cn"} 或 {"region":"overseas"} 或 {"region":null}。'
        "不要其它文字。"
    )
