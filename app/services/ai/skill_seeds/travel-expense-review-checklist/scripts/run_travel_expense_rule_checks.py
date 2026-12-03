#!/usr/bin/env python3
"""差旅报销确定性规则（对齐 Mozi kingcloud-travel-review 的脚本优先口径）。

输入：``run_named_sql_query`` 返回的 JSON（含 datasets / meta）。
输出：``rule_checks`` + ``llm_check_ids`` + ``receipt_inventory``；模型只许做后者。

字段用费控包英文列名（travel_main.purpose 等），不是 Mozi 中文标签。
消费凭证正文采用人工复核：只登记清单（read_state=NOT_REQUESTED），不下载/OCR。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

FLOW_RE = re.compile(r"^(?:[0-9]{10,32}|KSCCL[0-9]{8,32})$", re.I)
ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "references"
DEFAULT_CTRIP_CUTOFF = "2026-12-01"

# 其他类型里不属于餐标的费用（签证等）
NON_MEAL_KEYWORDS = (
    "签证",
    "visa",
    "护照",
    "保险",
    "保费",
    "服务费代订",
    "票务",
    "机票改签",
)
NON_MEAL_LABELS = (
    ("签证", ("签证", "visa")),
    ("护照", ("护照",)),
    ("保险", ("保险", "保费")),
    ("代订服务费", ("服务费代订",)),
    ("票务", ("票务",)),
    ("机票改签", ("机票改签",)),
)


def _load_input() -> dict[str, Any]:
    """支持：argv JSON 字符串、argv 文件路径、或 stdin。优先短路径，避免 Bash 粘贴大段 JSON。"""
    raw = ""
    if len(sys.argv) > 1 and str(sys.argv[1]).strip():
        arg = str(sys.argv[1]).strip()
        path = Path(arg)
        # 非 JSON 开头且是文件 → 按路径读（取数工具落盘后的 script_input_path）
        if (not arg.startswith("{") and not arg.startswith("[")) and path.is_file():
            try:
                raw = path.read_text(encoding="utf-8")
            except OSError as exc:
                return {"ok": False, "error": f"read input file failed: {exc}"}
        else:
            raw = arg
    else:
        raw = sys.stdin.read()
    raw = raw.strip()
    if not raw:
        return {"ok": False, "error": "empty input"}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid json: {exc}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "input must be object"}
    return data


#: 与 Mozi ``item_label`` 对齐：给人看的中文核验项目名；``id`` 仍是机器码。
_ITEM_LABELS: dict[str, str] = {
    "flow_id_valid": "报销请求ID格式",
    "main_present": "费控主表命中",
    "has_expenses": "费用明细",
    "has_itinerary": "行程明细",
    "invoice_amount_align": "金额与发票",
    "payment_present": "收款信息",
    "B04_ctrip_train_dup": "商旅火车订单重复",
    "B04_airfare": "机票报销资格",
    "B04_airfare_whitelist": "机票报销资格",
    "B04_verified_whitelist_rail": "乘车人、行程与席别",
    "B05_total": "住宿申请总额与超标扣减",
    "B06_overseas_daily_cap": "境外餐饮是否超过80美元餐标",
    "B06_other_non_meal": "其他类型中的非餐饮费用",
    "purpose_quality": "出差事由质量",
}


def _item_label_for(cid: str, *, item_label: str | None = None) -> str:
    explicit = str(item_label or "").strip()
    if explicit:
        return explicit
    key = str(cid or "").strip()
    if key in _ITEM_LABELS:
        return _ITEM_LABELS[key]
    if key.startswith("B02_"):
        return "行程日期"
    if key.startswith("B05_invoice_"):
        return "住宿记录"
    if key.startswith("B07_cover_"):
        return "金额与发票"
    if key.startswith("B04_"):
        return "交通核验"
    if key.startswith("B06_"):
        return "境外餐标"
    if key.startswith("B07_"):
        return "金额与发票"
    return key


def _check(
    cid: str,
    result: str,
    note: str,
    *,
    engine: str = "rule",
    rule_id: str | None = None,
    category: str | None = None,
    item_label: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": cid,
        "item_label": _item_label_for(cid, item_label=item_label),
        "result": result,
        "note": note,
        "engine": engine,
    }
    if rule_id:
        out["rule_id"] = rule_id
    if category:
        out["category"] = category
    return out


def _money(value: Any) -> Decimal | None:
    try:
        d = Decimal(str(value).strip().replace(",", ""))
        return d if d.is_finite() else None
    except (InvalidOperation, AttributeError, TypeError, ValueError):
        return None


def _as_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:10]).date()
    except ValueError:
        return None


def _load_whitelist() -> set[str]:
    path = REF / "travel-whitelist.json"
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    people = data.get("people") if isinstance(data, dict) else None
    names: set[str] = set()
    if isinstance(people, list):
        for p in people:
            if isinstance(p, dict):
                n = str(p.get("姓名") or p.get("name") or "").strip()
                if n:
                    names.add(n)
            elif isinstance(p, str) and p.strip():
                names.add(p.strip())
    return names


def _normalize_currency(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    aliases = {
        "CNY": "CNY",
        "RMB": "CNY",
        "人民币": "CNY",
        "USD": "USD",
        "美元": "USD",
        "美金": "USD",
        "HKD": "HKD",
        "港币": "HKD",
        "港元": "HKD",
        "SGD": "SGD",
        "新加坡元": "SGD",
        "JPY": "JPY",
        "日元": "JPY",
        "EUR": "EUR",
        "欧元": "EUR",
        "MYR": "MYR",
        "INR": "INR",
        "RUB": "RUB",
    }
    if text in aliases:
        return aliases[text]
    return aliases.get(text.upper(), text.upper())


def _load_overseas_cap() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "cap_usd_per_day": Decimal("80"),
        "rate_table_label": "公司币种汇率表",
        "meal_keywords": [
            "餐",
            "餐饮",
            "用餐",
            "饭",
            "食堂",
            "饭店",
            "餐厅",
            "meal",
            "food",
            "restaurant",
        ],
        "rates_to_cny": {
            "CNY": Decimal("1.00000"),
            "USD": Decimal("6.70880"),
            "HKD": Decimal("0.85539"),
            "SGD": Decimal("5.18710"),
            "RUB": Decimal("0.08123"),
            "INR": Decimal("0.08430"),
            "MYR": Decimal("1.62673"),
        },
    }
    path = REF / "overseas-daily-cap.json"
    if not path.is_file():
        return defaults
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return defaults
    if not isinstance(raw, dict):
        return defaults
    out = dict(defaults)
    cap = _money(raw.get("cap_usd_per_day"))
    if cap is not None and cap > 0:
        out["cap_usd_per_day"] = cap
    label = str(raw.get("rate_table_label") or "").strip()
    if label:
        out["rate_table_label"] = label
    keywords = raw.get("meal_keywords")
    if isinstance(keywords, list) and keywords:
        out["meal_keywords"] = [str(k).strip() for k in keywords if str(k).strip()]
    rates = raw.get("rates_to_cny")
    if isinstance(rates, dict):
        parsed: dict[str, Decimal] = {}
        for code, value in rates.items():
            amount = _money(value)
            key = _normalize_currency(code) or str(code or "").strip().upper()
            if key and amount is not None and amount > 0:
                parsed[key] = amount
        if parsed:
            out["rates_to_cny"] = parsed
    return out


def _to_usd_with_rate_table(
    daily: Decimal, currency: str, config: dict[str, Any]
) -> tuple[Decimal | None, dict[str, str], str]:
    rates = config.get("rates_to_cny") or {}
    label = str(config.get("rate_table_label") or "公司币种汇率表")
    usd_cny = rates.get("USD")
    if usd_cny is None or usd_cny <= 0:
        return None, {}, "公司汇率表缺少美元兑人民币汇率"
    if currency == "USD":
        return (
            daily,
            {"rate_source": label, "usd_cny_rate": str(usd_cny)},
            f"申报币种为美元，按原币比较（{label}美元汇率{usd_cny}）",
        )
    unit_cny = rates.get(currency)
    if unit_cny is None:
        return None, {}, f"公司汇率表无币种{currency}，无法换算"
    daily_cny = (daily * unit_cny).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    daily_usd = (daily_cny / usd_cny).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    facts = {
        "rate_source": label,
        "unit_to_cny": str(unit_cny),
        "usd_cny_rate": str(usd_cny),
        "daily_cny": str(daily_cny),
    }
    if currency == "CNY":
        note = f"按{label}美元汇率{usd_cny}"
    else:
        note = f"按{label}{currency}汇率{unit_cny}、美元汇率{usd_cny}"
    return daily_usd, facts, note


def _ctrip_cutoff() -> str:
    # 与查询包 catalog 对齐；技能包内无 catalog 时用默认
    candidate = (
        ROOT.parent.parent
        / "sql_query_packages"
        / "kingcloud-travel-expense"
        / "query_catalog.json"
    )
    if candidate.is_file():
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
            cut = str(data.get("ctrip_train_dup_cutoff") or "").strip()
            if cut:
                return cut
        except (OSError, json.JSONDecodeError):
            pass
    return DEFAULT_CTRIP_CUTOFF


def _active_expenses(expenses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    active: list[dict[str, Any]] = []
    for row in expenses:
        amt = _money(row.get("amount") or row.get("bxje"))
        if amt is None:
            active.append(row)
        elif amt != 0:
            active.append(row)
    return active


def _parse_products(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    return []


def _checks_presence(
    *,
    flow_id: str,
    main: list[Any],
    expenses: list[Any],
    itinerary: list[Any],
    invoices: list[Any],
    payment: list[Any],
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if not flow_id or not FLOW_RE.match(flow_id):
        checks.append(
            _check(
                "flow_id_valid",
                "error",
                f"报销请求ID「{flow_id or '空'}」格式不符，须为费控请求ID或KSCCL单号字符串。",
                rule_id="N1",
                category="取数",
            )
        )
    else:
        checks.append(
            _check(
                "flow_id_valid",
                "pass",
                f"报销请求ID「{flow_id}」格式有效（费控请求ID或KSCCL）。",
                rule_id="N1",
                category="取数",
            )
        )

    if len(main) == 1:
        bill = ""
        if isinstance(main[0], dict):
            bill = str(
                main[0].get("bill_number")
                or main[0].get("KSCCL")
                or main[0].get("requestid")
                or ""
            ).strip()
        checks.append(
            _check(
                "main_present",
                "pass",
                f"费控主表唯一命中{('，单号 ' + bill) if bill else ''}。",
                rule_id="N1",
                category="取数",
            )
        )
    elif len(main) == 0:
        checks.append(
            _check(
                "main_present",
                "error",
                "按报销请求ID未命中费控主表，无法继续核对费用与发票。",
                rule_id="N1",
                category="取数",
            )
        )
    else:
        checks.append(
            _check(
                "main_present",
                "error",
                f"费控主表命中 {len(main)} 行（须唯一），请核实取数条件。",
                rule_id="N1",
                category="取数",
            )
        )

    if expenses:
        checks.append(
            _check(
                "has_expenses",
                "pass",
                f"已读取费用明细 {len(expenses)} 行，将按实际申报金额进入分类核验。",
                rule_id="N1",
                category="取数",
            )
        )
    else:
        checks.append(
            _check(
                "has_expenses",
                "skip",
                "未读取到费用明细行，该项没有可核数据。",
                rule_id="N1",
                category="取数",
            )
        )

    if itinerary:
        checks.append(
            _check(
                "has_itinerary",
                "pass",
                f"已读取实际行程 {len(itinerary)} 段，用于对照出差申请与消费日期。",
                rule_id="N1",
                category="取数",
            )
        )
    else:
        checks.append(
            _check(
                "has_itinerary",
                "skip",
                "无实际行程行，行程日期类检查不适用或降级。",
                rule_id="N1",
                category="取数",
            )
        )

    if not (invoices and expenses):
        checks.append(
            _check(
                "invoice_amount_align",
                "skip",
                "缺少发票或费用明细，跳过整单金额粗对齐。",
                rule_id="B07",
                category="金额与发票",
            )
        )

    if payment:
        checks.append(
            _check(
                "payment_present",
                "pass",
                f"已读取收款信息 {len(payment)} 行（本版不审核账号真实性，仅确认有收款数据）。",
                rule_id="N1",
                category="取数",
            )
        )
    else:
        checks.append(
            _check(
                "payment_present",
                "warn",
                "未读取到收款信息行；本版不因此判违规，请财务按需核实打款信息。",
                rule_id="N1",
                category="取数",
            )
        )
    return checks


def _check_b02_application(
    main: dict[str, Any],
    applications: list[dict[str, Any]],
    itinerary: list[dict[str, Any]],
    whitelist: set[str],
) -> dict[str, Any] | None:
    has_app = bool(applications) or bool(
        str(main.get("application_ids") or "").strip()
    ) or bool(str(main.get("application_numbers") or "").strip()) or any(
        str(r.get("application_id") or "").strip() for r in itinerary
    )
    if has_app:
        return None
    name = str(main.get("reimburser_name") or "").strip()
    matched = bool(name) and name in whitelist
    shown = name or "报销人"
    if matched:
        note = f"本单未关联出差申请；{shown}在高管白名单内，无需出差申请。"
        result = "pass"
    else:
        note = (
            f"本单未关联出差申请，{shown}不在高管白名单内，"
            "请财务核实是否有其他适用资格或说明。"
        )
        result = "warn"
    return _check(
        "B02_no_application",
        result,
        note,
        rule_id="B02",
        category="行程日期",
    )


def _check_b02_dates(
    applications: list[dict[str, Any]],
    itinerary: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_id: dict[str, list[dict[str, Any]]] = {}
    for row in applications:
        by_id.setdefault(str(row.get("application_id") or ""), []).append(row)
    out: list[dict[str, Any]] = []
    for row in itinerary:
        row_id = str(row.get("row_id") or row.get("seq") or len(out))
        raw_app = row.get("application_id")
        explicit = raw_app not in (None, "", "None", "null")
        app_id = str(raw_app) if explicit else None
        if explicit:
            candidates = by_id.get(app_id or "", [])
        else:
            candidates = [
                app
                for app in applications
                if not (
                    row.get("traveler")
                    and app.get("traveler")
                    and str(row["traveler"]).strip() != str(app["traveler"]).strip()
                )
            ]
        if len(candidates) != 1:
            out.append(
                _check(
                    f"B02_{row_id}",
                    "warn",
                    "行程未唯一对应出差申请，需财务确认；不按最小日期偏差自动认定。",
                    rule_id="B02",
                    category="日期差异",
                )
            )
            continue
        app = candidates[0]
        ps = _as_date(app.get("departure"))
        pe = _as_date(app.get("return_date"))
        a = _as_date(row.get("actual_start"))
        b = _as_date(row.get("actual_end"))
        if not ps or not pe or not a or not b:
            out.append(
                _check(
                    f"B02_{row_id}",
                    "warn",
                    "行程或申请日期缺失，无法做 B02 偏差比对。",
                    rule_id="B02",
                    category="日期差异",
                )
            )
            continue
        if b < a:
            out.append(
                _check(
                    f"B02_{row_id}",
                    "error",
                    "实际行程日期区间倒置。",
                    rule_id="B02",
                    category="日期差异",
                )
            )
            continue
        if pe < ps:
            continue  # 测库脏数据：申请倒置，跳过
        early = max((ps - a).days, 0)
        late = max((b - pe).days, 0)
        deviation = max(early, late)
        moves = "、".join(
            ([f"提前{early}天开始"] if early else [])
            + ([f"延后{late}天结束"] if late else [])
        )
        if deviation == 0:
            out.append(
                _check(
                    f"B02_{row_id}",
                    "pass",
                    "实际行程在关联出差申请期间内。",
                    rule_id="B02",
                    category="日期差异",
                )
            )
        elif deviation <= 2:
            out.append(
                _check(
                    f"B02_{row_id}",
                    "warn",
                    f"较出差申请{moves}，超出申请期间达{deviation}天（≤2天），请财务确认。",
                    rule_id="B02",
                    category="日期差异",
                )
            )
        else:
            out.append(
                _check(
                    f"B02_{row_id}",
                    "fail",
                    f"较出差申请{moves}，超出申请期间达{deviation}天（>2天），预审不通过。",
                    rule_id="B02",
                    category="日期差异",
                )
            )
    return out


def _check_b04_airfare(
    expenses: list[dict[str, Any]],
    reimburser: str,
    whitelist: set[str],
) -> dict[str, Any] | None:
    air = [
        e
        for e in expenses
        if str(e.get("category") or "") in ("飞机", "机票")
        and (_money(e.get("amount")) or Decimal(0)) > 0
    ]
    if not air:
        return None
    claimed = sum((_money(e.get("amount")) or Decimal(0) for e in air), Decimal(0))
    name = reimburser or "报销人"
    matched = bool(name) and name in whitelist
    if matched:
        return _check(
            "B04_airfare_whitelist",
            "pass",
            f"{name}在高管白名单内，可报销机票；申报{claimed:.2f}元。",
            rule_id="B04",
            category="飞机",
        )
    return _check(
        "B04_airfare_whitelist",
        "warn",
        f"{name}不在高管白名单内，申报机票{claimed:.2f}元，请财务核实邮件或其他审批说明。",
        rule_id="B04",
        category="飞机",
    )


def _address_text(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, list):
        return " ".join(str(x) for x in raw if x is not None)
    text = str(raw).strip()
    if not text:
        return ""
    if text.startswith("[") or text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(parsed, list):
            return " ".join(str(x) for x in parsed if x is not None)
        if isinstance(parsed, dict):
            return " ".join(str(v) for v in parsed.values() if v is not None)
    return text


def _strip_city_label(label: str) -> str:
    text = str(label or "").strip()
    if text.startswith("中国"):
        text = text[2:]
    if text.endswith("市"):
        text = text[:-1]
    return text


def _check_b04_verified_whitelist_rail(
    *,
    expenses: list[dict[str, Any]],
    products: list[dict[str, Any]],
    invoices: list[dict[str, Any]],
    itinerary: list[dict[str, Any]],
    reimburser: str,
    whitelist: set[str],
) -> dict[str, Any] | None:
    """白名单报销人 + 单张铁路票核心事实齐全 → 直接 PASS（对齐 Mozi verified_whitelist_rail）。"""
    matched = bool(reimburser) and reimburser in whitelist
    if not matched:
        return None
    rail_expenses = [
        e
        for e in expenses
        if str(e.get("category") or "") == "火车票"
        and (_money(e.get("amount")) or Decimal(0)) > 0
    ]
    if len(rail_expenses) != 1:
        return None
    railway = [
        p
        for p in products
        if any(
            p.get(k)
            for k in (
                "rail_passenger_name",
                "rail_name_raw",
                "rail_train_number",
                "rail_seat_type",
            )
        )
    ]
    if len(railway) != 1:
        return None
    expense, ticket = rail_expenses[0], railway[0]
    if str(expense.get("invoice_ids") or "").strip() != str(ticket.get("invoice_id") or "").strip():
        return None
    passenger = str(
        ticket.get("rail_passenger_name") or ticket.get("rail_name_raw") or ""
    ).strip()
    seat = str(ticket.get("rail_seat_type") or "").strip()
    if passenger != reimburser or not seat:
        return None
    inv_by_id = {
        str(i.get("invoice_id") or ""): i for i in invoices if i.get("invoice_id") is not None
    }
    inv = inv_by_id.get(str(ticket.get("invoice_id") or "")) or {}
    claimed = _money(expense.get("amount"))
    fare = _money(inv.get("total") or ticket.get("fare") or ticket.get("票价"))
    if claimed is None or fare is None or not (Decimal(0) < claimed <= fare):
        return None
    travel_date = str(ticket.get("rail_travel_date") or "")[:10]
    departure = str(ticket.get("rail_departure_station") or "")
    arrival = str(ticket.get("rail_arrival_station") or "")
    if not travel_date or not departure or not arrival:
        return None
    for row in itinerary:
        start = str(row.get("actual_start") or "")[:10]
        end = str(row.get("actual_end") or "")[:10]
        if not start or not end:
            continue
        cities = [
            _strip_city_label(c)
            for c in re.split(r"[,，、]", str(row.get("cities") or ""))
            if str(c).strip()
        ]
        if start <= travel_date <= end and any(
            c and departure.startswith(c) for c in cities
        ) and any(c and arrival.startswith(c) for c in cities):
            return _check(
                "B04_verified_whitelist_rail",
                "pass",
                f"{reimburser}于{travel_date}由{departure}到{arrival}，与实际行程相符；"
                f"票面{fare:.2f}元，申报{claimed:.2f}元；{reimburser}在高管白名单内，"
                f"铁路席别不限（本票{seat}）。",
                rule_id="B04",
                category="火车票",
            )
    return None


def _check_b05_lodging(
    main: dict[str, Any],
    expenses: list[dict[str, Any]],
    invoices: list[dict[str, Any]],
    products: list[dict[str, Any]],
    itinerary: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """境内住宿：逐票标准 + 申请总额超标扣减（对齐 Mozi _lodging_checks）。"""
    overseas = str(main.get("overseas") or "").lower() in ("1", "true", "是", "yes")
    if overseas:
        return []
    lodging = [
        e
        for e in expenses
        if str(e.get("category") or "") == "住宿费"
        and (_money(e.get("amount")) or Decimal(0)) > 0
    ]
    if not lodging:
        return [
            _check(
                "B05_empty",
                "pass",
                "没有住宿票，默认通过。",
                rule_id="B05",
                category="住宿费",
                item_label="住宿费",
            )
        ]
    linked = {
        v.strip()
        for e in lodging
        for v in str(e.get("invoice_ids") or "").split(",")
        if v.strip()
    }
    invs = [i for i in invoices if str(i.get("invoice_id") or "") in linked] if linked else []
    prod_by_inv = {
        str(p.get("invoice_id") or ""): p for p in products if p.get("invoice_id") is not None
    }
    itinerary = itinerary or []
    checks: list[dict[str, Any]] = []
    item_caps: dict[str, dict[str, Any]] = {}

    for inv in invs:
        iid = str(inv.get("invoice_id") or "")
        amount = _money(inv.get("total"))
        prod = prod_by_inv.get(iid) or {}
        lines = _parse_products(prod.get("products"))
        names = " ".join(str(x.get("name") or "") for x in lines) or str(
            prod.get("content") or ""
        )
        seller = str(inv.get("seller") or "")
        lodging_label = seller or "住宿记录"
        lodging_words = ("住宿", "房费")
        is_lodging_item = any(w in names for w in lodging_words + ("酒店", "宾馆", "旅馆"))
        # 品目不是住宿：与 Mozi 一样记需关注，不直接判不通过。
        if names and not is_lodging_item:
            checks.append(
                _check(
                    f"B05_invoice_{iid}",
                    "warn",
                    f"住宿费关联发票品目为「{names[:48]}」，与住宿不符。",
                    rule_id="B05",
                    category="住宿费",
                    item_label=lodging_label,
                )
            )
            continue

        address = _address_text(prod.get("seller_address"))
        city = None
        if re.search(r"酒店|宾馆|旅馆|饭店|客栈", seller) and not re.search(
            r"携程|旅行网|订房|代订|旅游服务", seller
        ):
            candidates = re.findall(r"(?:省|自治区)([^省市区县]{2,6})市", address) or re.findall(
                r"^([^省市区县]{2,6})市", address
            )
            city = candidates[0] if len(set(candidates)) == 1 else None
            if not city:
                district = re.match(
                    r"^([^省市区县]{2,6}?)(?:经济技术开发区|开发区|高新区)", address.strip()
                )
                cities = [
                    _strip_city_label(label)
                    for row in itinerary
                    for label in re.split(r"[,，、]", str(row.get("cities") or ""))
                    if str(label).strip()
                ]
                if district and any(label.endswith(district.group(1)) for label in cities):
                    city = district.group(1)
            if not city:
                matches = [c for c in ("北京", "上海", "广州", "深圳") if seller.startswith(c)]
                city = matches[0] if len(matches) == 1 else None
        if not city:
            city = next((c for c in ("北京", "上海", "广州", "深圳") if c in seller), None)

        rate = (
            Decimal("500")
            if city in ("北京", "上海", "广州", "深圳")
            else (Decimal("350") if city else None)
        )
        pure_room = bool(lines) and all(
            any(w in str(p.get("name") or "") for w in ("住宿", "房费")) for p in lines
        )
        qty = None
        unit = ""
        if len(lines) == 1:
            qty = _money(lines[0].get("qty"))
            unit = str(lines[0].get("muint") or lines[0].get("unit") or "").strip()

        currency = _normalize_currency(inv.get("currency") or main.get("currency") or "CNY")
        unit_cost = ""
        if pure_room and amount is not None and qty is not None and qty > 0 and unit in (
            "",
            "天",
            "晚",
        ):
            unit_label = "含税每晚" if unit else "含税每计费单位"
            unit_cost = f"{unit_label}{amount / qty:.2f}元。"

        allowed: Decimal | None = None
        if amount is None or amount <= 0 or not rate or not pure_room or currency != "CNY":
            reason = unit_cost + "住宿城市、金额币种或纯住宿范围未明确，请财务核实。"
            if amount is None or amount <= 0:
                reason = "住宿关联发票金额不明，请财务核实。"
            checks.append(
                _check(
                    f"B05_invoice_{iid}",
                    "warn",
                    reason,
                    rule_id="B05",
                    category="住宿费",
                    item_label=lodging_label,
                )
            )
            item_caps[iid] = {"amount": amount, "allowed": None}
            continue

        if amount <= rate:
            allowed = amount
            checks.append(
                _check(
                    f"B05_invoice_{iid}",
                    "pass",
                    f"{city}住宿含税{amount:.2f}元，未超过{rate:.0f}元/晚标准，标准核验通过。",
                    rule_id="B05",
                    category="住宿费",
                    item_label=lodging_label,
                )
            )
        elif (
            qty is not None
            and qty > 0
            and qty == qty.to_integral_value()
            and unit in ("", "天", "晚")
        ):
            cap = min(amount, qty * rate)
            allowed = cap
            excess = amount - cap
            status = "warn" if excess else "pass"
            reason = (
                unit_cost
                + f"{city}住宿含税{amount:.2f}元，住宿数量{qty:g}"
                + ("（单位未填，按住宿数量折算）" if not unit else unit)
                + f"，按{rate:.0f}元/晚折算额度{qty * rate:.2f}元"
            )
            if excess:
                reason += f"，票面超出{excess:.2f}元，需结合住宿申请总额核对是否扣减。"
            else:
                reason += "，标准核验通过。"
            checks.append(
                _check(
                    f"B05_invoice_{iid}",
                    status,
                    reason,
                    rule_id="B05",
                    category="住宿费",
                    item_label=lodging_label,
                )
            )
        else:
            checks.append(
                _check(
                    f"B05_invoice_{iid}",
                    "warn",
                    f"{city}住宿含税{amount:.2f}元，超过一晚{rate:.0f}元标准，数量或适用单位无法确定；"
                    "请财务查看本笔消费凭证确认晚数后核算。",
                    rule_id="B05",
                    category="住宿费",
                    item_label=lodging_label,
                )
            )
            item_caps[iid] = {"amount": amount, "allowed": None}
            continue
        item_caps[iid] = {"amount": amount, "allowed": allowed}

    requested = sum((_money(e.get("amount")) or Decimal(0) for e in lodging), Decimal(0))
    face_values = [_money(i.get("total")) for i in invs]
    coverage_ok = (
        len(invs) == len(linked)
        and bool(invs)
        and all(v is not None and v >= 0 for v in face_values)
        and all(
            _normalize_currency(e.get("currency") or main.get("currency") or "CNY") == "CNY"
            for e in lodging
        )
    )
    face = sum((v for v in face_values if v is not None), Decimal(0))
    known_excess = Decimal(0)
    for iid, cap_info in item_caps.items():
        amt = cap_info.get("amount")
        allowed = cap_info.get("allowed")
        if amt is not None and allowed is not None and amt > allowed:
            known_excess += amt - allowed
    ceiling = face - known_excess

    # 超标票：按申请总额是否已扣减改写结论
    for idx, c in enumerate(list(checks)):
        cid = str(c.get("id") or "")
        if not cid.startswith("B05_invoice_"):
            continue
        iid = cid[len("B05_invoice_") :]
        cap_info = item_caps.get(iid) or {}
        amt = cap_info.get("amount")
        allowed = cap_info.get("allowed")
        if amt is None or allowed is None or amt <= allowed:
            continue
        base_reason = str(c.get("note") or "").split("，需结合")[0]
        keep_label = str(c.get("item_label") or "住宿记录")
        if coverage_ok and requested >= face:
            checks[idx] = _check(
                cid,
                "fail",
                base_reason
                + f"；住宿申请总额{requested:.2f}元未低于发票合计{face:.2f}元，未扣减该超标部分。",
                rule_id="B05",
                category="住宿费",
                item_label=keep_label,
            )
        elif coverage_ok and requested <= ceiling:
            checks[idx] = _check(
                cid,
                "pass",
                base_reason
                + f"；住宿申请{requested:.2f}元较票面合计扣减{face - requested:.2f}元，"
                f"足以覆盖已识别超标合计{known_excess:.2f}元。本项按总额扣减核验通过，不认定已逐票分摊。",
                rule_id="B05",
                category="住宿费",
                item_label=keep_label,
            )
        else:
            checks[idx] = _check(
                cid,
                "warn",
                base_reason + "；申请总额不足以唯一确认本笔超标部分是否已扣减，请财务核实扣减分配。",
                rule_id="B05",
                category="住宿费",
                item_label=keep_label,
            )

    unknown = sum(1 for c in checks if c.get("result") == "warn")
    invoice_fails = [c for c in checks if c.get("result") == "fail"]
    if invs:
        over_cap = coverage_ok and requested > ceiling
        status = "fail" if over_cap or invoice_fails else (
            "warn" if unknown or not coverage_ok else "pass"
        )
        reason = (
            f"住宿申请{requested:.2f}元，关联发票合计{face:.2f}元，"
            f"已识别票面超标准金额{known_excess:.2f}元。"
        )
        if invoice_fails and not over_cap:
            reason += "存在住宿关联发票不合格项，汇总不通过。"
        elif over_cap:
            reason += (
                f"按已知标准需至少扣减{known_excess:.2f}元，当前申请仍高于上限{ceiling:.2f}元；"
                "超标部分未足额扣减。"
            )
        elif status == "pass":
            reason += "各笔标准及汇总扣减核验通过。"
        else:
            reason += "仍有住宿数量、范围或扣减归属需核实。"
        if unknown:
            reason += f"另有{unknown}笔住宿需结合消费凭证核实。"
        checks.append(
            _check("B05_total", status, reason, rule_id="B05", category="住宿费")
        )
    elif lodging:
        checks.append(
            _check(
                "B05_total",
                "pass",
                "没有住宿票，默认通过。",
                rule_id="B05",
                category="住宿费",
                item_label="住宿费",
            )
        )
    return checks


def _invoice_blob(invoice: dict[str, Any], products: list[dict[str, Any]]) -> str:
    parts = [
        str(invoice.get("seller") or ""),
        str(invoice.get("remark") or ""),
        str(invoice.get("type") or ""),
    ]
    iid = str(invoice.get("invoice_id") or "")
    for product in products or []:
        if str(product.get("invoice_id") or "") != iid:
            continue
        parts.append(str(product.get("content") or ""))
        parts.append(str(product.get("remark") or ""))
        for row in _parse_products(product.get("products")):
            parts.append(str(row.get("name") or ""))
    return " ".join(parts)


def _non_meal_labels(
    other_rows: list[tuple[dict[str, Any], Decimal]],
    invoices: list[dict[str, Any]],
    products: list[dict[str, Any]],
) -> list[str]:
    parts: list[str] = []
    linked: set[str] = set()
    for expense, _amount in other_rows:
        parts.append(str(expense.get("remark") or ""))
        linked.update(
            part.strip()
            for part in str(expense.get("invoice_ids") or "").split(",")
            if part.strip()
        )
    for invoice in invoices:
        if str(invoice.get("invoice_id") or "") in linked:
            parts.append(_invoice_blob(invoice, products))
    blob = " ".join(parts).lower()
    return [
        label
        for label, words in NON_MEAL_LABELS
        if any(word.lower() in blob for word in words)
    ]


def _meal_evidence_hit(
    expense: dict[str, Any],
    invoices: list[dict[str, Any]],
    products: list[dict[str, Any]],
    keywords: list[str],
) -> str | None:
    parts = [str(expense.get("remark") or ""), str(expense.get("category") or "")]
    invoice_ids = {
        part.strip()
        for part in str(expense.get("invoice_ids") or "").split(",")
        if part.strip()
    }
    for product in products:
        if invoice_ids and str(product.get("invoice_id") or "") not in invoice_ids:
            continue
        parts.append(str(product.get("content") or ""))
        parts.append(str(product.get("remark") or ""))
        for row in _parse_products(product.get("products")):
            parts.append(str(row.get("name") or ""))
    for invoice in invoices:
        if invoice_ids and str(invoice.get("invoice_id") or "") not in invoice_ids:
            continue
        parts.append(str(invoice.get("seller") or ""))
        parts.append(str(invoice.get("remark") or ""))
    blob = " ".join(parts)
    return next(
        (word for word in keywords if word and word.lower() in blob.lower()), None
    )


def _resolve_overseas_meal_amount(
    expenses: list[dict[str, Any]],
    invoices: list[dict[str, Any]],
    products: list[dict[str, Any]],
    keywords: list[str],
) -> dict[str, Any] | None:
    """其他类型优先拆出餐饮金额；混合签证等时扣除非餐票面。"""
    other_rows: list[tuple[dict[str, Any], Decimal]] = []
    for expense in expenses:
        amount = _money(expense.get("amount"))
        if amount is None or amount <= 0:
            continue
        if str(expense.get("category") or "").strip() != "其他类型":
            continue
        other_rows.append((expense, amount))
    if not other_rows:
        return None

    claim_total = sum((amount for _, amount in other_rows), Decimal("0"))
    labels = _non_meal_labels(other_rows, invoices, products)
    meal_hits: list[str] = []
    remark_bits: list[str] = []
    for expense, _amount in other_rows:
        remark_bits.append(str(expense.get("remark") or ""))
        hit = _meal_evidence_hit(expense, invoices, products, keywords)
        if hit:
            meal_hits.append(hit)
    remark = " ".join(remark_bits)

    direct = re.search(
        r"(?:餐饮(?:开支|费用|费)?|用餐(?:费)?|餐费)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)",
        remark,
    )
    if direct:
        meal_amount = _money(direct.group(1))
        if meal_amount and Decimal(0) < meal_amount <= claim_total:
            return {
                "meal_amount": meal_amount,
                "other_total": claim_total,
                "excluded_amount": claim_total - meal_amount,
                "meal_hits": meal_hits or ["餐"],
                "split_method": "备注餐饮金额",
                "non_meal_labels": labels,
                "excluded_notes": [],
                "rows": len(other_rows),
            }

    mixed = ("签证" in remark or "visa" in remark.lower()) and any(
        word in remark for word in ("餐", "餐饮", "用餐", "meal", "food")
    )
    excluded = Decimal("0")
    excluded_notes: list[str] = []
    if mixed:
        linked: set[str] = set()
        for expense, _amount in other_rows:
            linked.update(
                part.strip()
                for part in str(expense.get("invoice_ids") or "").split(",")
                if part.strip()
            )
        for invoice in invoices:
            iid = str(invoice.get("invoice_id") or "")
            if linked and iid not in linked:
                continue
            blob = _invoice_blob(invoice, products)
            if not any(word.lower() in blob.lower() for word in NON_MEAL_KEYWORDS):
                seller = str(invoice.get("seller") or "")
                if not (("签证" in remark) and re.search(r"旅|签证|visa", seller, re.I)):
                    continue
            amount = _money(invoice.get("total"))
            if amount and amount > 0:
                excluded += amount
                excluded_notes.append(f"{invoice.get('seller') or '发票'}{amount:.2f}")
        if Decimal(0) < excluded < claim_total:
            return {
                "meal_amount": claim_total - excluded,
                "other_total": claim_total,
                "excluded_amount": excluded,
                "meal_hits": meal_hits or ["餐"],
                "split_method": "其他类型扣除非餐发票",
                "non_meal_labels": labels,
                "excluded_notes": excluded_notes,
                "rows": len(other_rows),
            }

    return {
        "meal_amount": claim_total,
        "other_total": claim_total,
        "excluded_amount": Decimal("0"),
        "meal_hits": meal_hits,
        "split_method": (
            "其他类型全额按餐标"
            if meal_hits
            else "其他类型全额按餐标（未识别到餐饮关键词）"
        ),
        "non_meal_labels": labels,
        "excluded_notes": [],
        "rows": len(other_rows),
    }


def _check_b06_other_non_meal(meal_check: dict[str, Any] | None) -> dict[str, Any] | None:
    """其他类型除餐饮外还报了签证等 → 单独需关注。"""
    if not meal_check:
        return None
    facts = meal_check.get("facts") if isinstance(meal_check.get("facts"), dict) else {}
    excluded = _money(facts.get("excluded_non_meal_amount")) or Decimal(0)
    labels = [
        str(label) for label in (facts.get("non_meal_labels") or []) if str(label).strip()
    ]
    if excluded <= 0 and not labels:
        return None
    currency = str(facts.get("currency") or "")
    unit = "元" if currency in ("CNY", "") else currency
    total = facts.get("other_type_total")
    meal_amount = facts.get("meal_amount")
    if excluded > 0:
        notes = [
            str(note) for note in (facts.get("excluded_notes") or []) if str(note).strip()
        ]
        detail_bits: list[str] = []
        if labels:
            detail_bits.append("、".join(labels))
        if notes:
            detail_bits.append("发票：" + "、".join(note + unit for note in notes))
        detail = "；".join(detail_bits)
        result = (
            f"其他类型合计{total}{unit}，除餐饮{meal_amount}{unit}外，"
            f"另报销非餐饮费用{excluded:.2f}{unit}"
            + (f"（{detail}）" if detail else "")
            + "，该部分不适用餐标"
        )
        action = "请财务核对该笔费用的票据和金额"
    else:
        result = (
            f"其他类型{total}{unit}中含非餐饮内容（{'、'.join(labels)}），"
            "金额未能拆分，已全额按餐饮核算餐标"
        )
        action = "请财务核对非餐饮部分的金额和票据"
    return _check(
        "B06_other_non_meal",
        "warn",
        f"{result}，{action}。",
        rule_id="B06-NONMEAL",
        category="其他类型",
    )


def _check_b06_overseas(
    main: dict[str, Any],
    expenses: list[dict[str, Any]],
    itinerary: list[dict[str, Any]],
    invoices: list[dict[str, Any]] | None = None,
    products: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    overseas = str(main.get("overseas") or "").lower() in ("1", "true", "是", "yes")
    if not overseas:
        return None
    cfg = _load_overseas_cap()
    cap = cfg.get("cap_usd_per_day") or Decimal("80")
    keywords = [str(k) for k in (cfg.get("meal_keywords") or []) if str(k).strip()]
    resolved = _resolve_overseas_meal_amount(
        expenses, invoices or [], products or [], keywords
    )
    if not resolved:
        return None

    meal_amount = resolved["meal_amount"]
    days = Decimal("0")
    for row in itinerary:
        value = _money(row.get("allowance_days"))
        if value is not None and value > 0:
            days += value

    currency = _normalize_currency(main.get("currency"))
    for e in expenses:
        if str(e.get("category") or "").strip() != "其他类型":
            continue
        ccy = _normalize_currency(e.get("currency"))
        if ccy:
            currency = ccy
            break

    meal_label = f"餐饮费用{meal_amount}{currency or ''}"
    facts = {
        "currency": currency or "",
        "meal_amount": str(meal_amount),
        "other_type_total": str(resolved["other_total"]),
        "excluded_non_meal_amount": str(resolved.get("excluded_amount") or "0"),
        "split_method": resolved.get("split_method"),
        "non_meal_labels": list(resolved.get("non_meal_labels") or []),
        "excluded_notes": list(resolved.get("excluded_notes") or []),
    }
    if days <= 0:
        out = _check(
            "B06_overseas_daily_cap",
            "warn",
            f"识别到{meal_label}，但缺少可用的行程补助天数，无法核算是否超过{cap}美元餐标，请财务核实。",
            rule_id="B06",
            category="境外餐标",
        )
        out["facts"] = facts
        return out
    if not currency:
        out = _check(
            "B06_overseas_daily_cap",
            "warn",
            f"识别到{meal_label}，但币种缺失，无法与{cap}美元餐标比较，请财务核实。",
            rule_id="B06",
            category="境外餐标",
        )
        out["facts"] = facts
        return out
    daily = (meal_amount / days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    daily_usd, _rate_facts, rate_note = _to_usd_with_rate_table(daily, currency, cfg)
    if daily_usd is None:
        out = _check(
            "B06_overseas_daily_cap",
            "warn",
            f"{meal_label}，补助天数{days}，日均{daily}{currency}，{rate_note}，"
            f"无法与{cap}美元餐标比较，请财务核实。",
            rule_id="B06",
            category="境外餐标",
        )
        out["facts"] = facts
        return out

    split_note = ""
    excluded_amt = resolved.get("excluded_amount") or Decimal(0)
    if excluded_amt:
        notes = resolved.get("excluded_notes") or []
        split_note = (
            f"；其他类型合计{resolved['other_total']}{currency}，"
            f"已扣除非餐{excluded_amt}{currency}"
            + (f"（{'、'.join(notes)}）" if notes else "")
        )
    elif resolved.get("split_method"):
        split_note = f"；{resolved['split_method']}"

    amount_line = (
        f"{meal_label}；补助天数{days}天；日均{daily}{currency}"
        + (f"（约合{daily_usd}美元）" if currency != "USD" else f"（{daily_usd}美元）")
        + f"；餐标{cap}美元/天；{'已超标' if daily_usd > cap else '未超标'}"
        + f"；{rate_note}{split_note}"
    )
    if daily_usd > cap:
        out = _check(
            "B06_overseas_daily_cap",
            "fail",
            f"{amount_line}，预审不通过。",
            rule_id="B06",
            category="境外餐标",
        )
    else:
        out = _check(
            "B06_overseas_daily_cap",
            "pass",
            f"{amount_line}。",
            rule_id="B06",
            category="境外餐标",
        )
    out["facts"] = facts
    return out


def _build_receipt_inventory(
    attachments: list[dict[str, Any]],
    expenses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """消费凭证人工复核清单：正文 NOT_REQUESTED，不含发票原件。"""
    expense_categories = {
        str(e.get("row_id") or ""): str(e.get("category") or "") or "整单材料"
        for e in expenses
        if e.get("row_id") is not None
    }
    files: dict[str, dict[str, Any]] = {}
    for row in attachments:
        role = str(row.get("role") or "")
        if role == "发票原件":
            continue
        fid = str(row.get("file_id") or "").strip()
        if not fid:
            continue
        files[fid] = {
            "file_id": fid,
            "name": row.get("name") or "",
            "role": role or "消费凭证",
            "expense_row_id": row.get("expense_row_id"),
            "category": expense_categories.get(str(row.get("expense_row_id") or ""))
            or ("整单材料" if not row.get("expense_row_id") else "消费凭证"),
            "read_state": "NOT_REQUESTED",
            "pages": None,
            "attempts": 0,
        }
    return list(files.values())


def _check_b04_ctrip_train_dup(
    *,
    expenses: list[dict[str, Any]],
    applications: list[dict[str, Any]],
    products: list[dict[str, Any]],
    ctrip_orders: list[dict[str, Any]],
    ctrip_meta: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """B04-CTRIP-TRAIN：同出发日公司已付火车单 → fail；出发日≥cutoff 不查重。"""
    has_rail = any(
        str(e.get("category") or "") == "火车票"
        and (_money(e.get("amount")) or Decimal(0)) > 0
        for e in expenses
    )
    if not has_rail:
        return None
    app_numbers = [
        str(a.get("number") or "").strip()
        for a in applications
        if str(a.get("number") or "").strip()
    ]
    meta = ctrip_meta if isinstance(ctrip_meta, dict) else {}
    if meta.get("application_numbers"):
        app_numbers = [str(x).strip() for x in meta["application_numbers"] if str(x).strip()]
    if not app_numbers:
        return _check(
            "B04_ctrip_train_dup",
            "skip",
            "本单无关联出差申请单号，不执行商旅火车重复核验。",
            rule_id="B04-CTRIP-TRAIN",
            category="火车票",
        )
    if meta.get("query_error"):
        return _check(
            "B04_ctrip_train_dup",
            "warn",
            "读取商旅火车订单失败：" + str(meta["query_error"])[:180],
            rule_id="B04-CTRIP-TRAIN",
            category="火车票",
        )
    if meta.get("skipped_reason") and not ctrip_orders:
        return _check(
            "B04_ctrip_train_dup",
            "skip",
            str(meta["skipped_reason"]),
            rule_id="B04-CTRIP-TRAIN",
            category="火车票",
        )

    cutoff = str(meta.get("dup_cutoff") or _ctrip_cutoff())
    claim_dates: list[tuple[str, dict[str, Any]]] = []
    for p in products:
        day = str(p.get("rail_travel_date") or "")[:10]
        if day:
            claim_dates.append((day, p))
    if not claim_dates:
        return _check(
            "B04_ctrip_train_dup",
            "warn",
            "有出差申请且申报火车票，但未解析到铁路乘车日期，无法完成商旅同日重复核验。",
            rule_id="B04-CTRIP-TRAIN",
            category="火车票",
        )

    scoped: list[dict[str, Any]] = []
    skipped_new = 0
    for order in ctrip_orders:
        order_day = str(
            order.get("departure_date") or order.get("商旅出发日期") or ""
        )[:10]
        if order_day and order_day >= cutoff:
            skipped_new += 1
            continue
        scoped.append(order)

    hits: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for day, ticket in claim_dates:
        for order in scoped:
            order_day = str(
                order.get("departure_date") or order.get("商旅出发日期") or ""
            )[:10]
            if order_day == day:
                hits.append((day, ticket, order))
    if hits:
        day, ticket, order = hits[0]
        passenger = (
            ticket.get("rail_passenger_name")
            or order.get("passenger_name")
            or order.get("乘车人")
            or ""
        )
        app_no = (
            order.get("matched_application_number")
            or order.get("关联出差申请单号")
            or app_numbers[0]
        )
        oid = order.get("order_id") or order.get("商旅订单号") or ""
        return _check(
            "B04_ctrip_train_dup",
            "fail",
            f"重复报销：乘车日{day}与出差申请{app_no}下公司支付商旅火车订单出发日一致"
            f"（乘车人{passenger}／订单{oid}）。",
            rule_id="B04-CTRIP-TRAIN",
            category="火车票",
        )

    app_text = "、".join(app_numbers)
    if scoped:
        note = (
            f"出差申请{app_text}下，{cutoff} 前公司已付商旅火车订单{len(scoped)}条，"
            "与自报火车票无同日重复。"
        )
    elif skipped_new:
        note = (
            f"出差申请{app_text}下商旅火车订单出发日均在 {cutoff} 及以后（{skipped_new}条），"
            "按规则不查重，视为通过。"
        )
    else:
        note = f"出差申请{app_text}下未查到公司已付商旅火车订单，无重复报销。"
    if skipped_new and scoped:
        note += f"另有 {skipped_new} 条出发日≥{cutoff} 的订单已排除查重。"
    return _check(
        "B04_ctrip_train_dup",
        "pass",
        note,
        rule_id="B04-CTRIP-TRAIN",
        category="火车票",
    )


def _check_b07_coverage(
    expenses: list[dict[str, Any]],
    invoices: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """申报 ≤ 票面允许；申报高于票面即不通过，不另设百分比容差。"""
    out: list[dict[str, Any]] = []
    if not expenses or not invoices:
        return out
    by_inv = {
        str(i.get("invoice_id") or ""): i for i in invoices if i.get("invoice_id") is not None
    }
    for e in _active_expenses(expenses):
        cat = str(e.get("category") or "") or "费用"
        claimed = _money(e.get("amount")) or Decimal(0)
        if claimed <= 0:
            continue
        ids = [x.strip() for x in str(e.get("invoice_ids") or "").split(",") if x.strip()]
        if not ids:
            continue
        face = sum(
            (_money((by_inv.get(i) or {}).get("total")) or Decimal(0) for i in ids),
            Decimal(0),
        )
        if face <= 0:
            continue
        if claimed > face:
            out.append(
                _check(
                    f"B07_cover_{e.get('row_id') or e.get('seq')}",
                    "fail",
                    f"{cat}申报{claimed:.2f}元高于关联发票合计{face:.2f}元。",
                    rule_id="B07",
                    category=cat,
                )
            )
        else:
            out.append(
                _check(
                    f"B07_cover_{e.get('row_id') or e.get('seq')}",
                    "pass",
                    f"{cat}申报{claimed:.2f}元 ≤ 票面{face:.2f}元（允许部分申报）。",
                    rule_id="B07",
                    category=cat,
                )
            )
    return out


# ---------------------------------------------------------------------------
# 财务展示归类：对齐 Mozi summary.items
# 结论卡只展示 display_checks（按审核依据合并）；rule_checks 保留全量供排查。
# ---------------------------------------------------------------------------
_SUMMARY_VERSION = 1
_N1_IDS = frozenset(
    {
        "flow_id_valid",
        "main_present",
        "has_expenses",
        "has_itinerary",
        "payment_present",
    }
)
_N1_SURFACE_IDS = frozenset({"flow_id_valid", "main_present", "has_expenses"})
# 每张单据都返回这些检查项。没有可核数据时默认通过，不省略。
_ALWAYS_BASIS = (
    "取数完整",
    "行程日期",
    "住宿费",
    "飞机",
    "火车票",
    "金额与发票",
    "境外餐标",
    "其他类型",
    "出差事由",
)
_SUMMARY_ORDER = _ALWAYS_BASIS
_DEFAULT_PASS_NOTE = "本项没有可核数据，默认通过。"
_SUMMARY_JUDGMENT = {
    "fail": "不通过",
    "attention": "需关注",
    "pass": "通过",
    "pending": "待判断",
    "incomplete": "预审未完成",
}
_SUMMARY_VERDICT = {
    "fail": ("PRECHECK_FAIL", "预审不通过"),
    "attention": ("PRECHECK_ATTENTION", "需关注"),
    "pass": ("PRECHECK_PASS", "预审通过"),
    "incomplete": ("PRECHECK_INCOMPLETE", "预审未完成"),
}


def _is_displayable(check: dict[str, Any]) -> bool:
    return str(check.get("result") or "") in ("pass", "warn", "fail", "error")


def _is_non_pass_result(check: dict[str, Any]) -> bool:
    return str(check.get("result") or "") in ("fail", "warn")


def _decision_of_results(checks: list[dict[str, Any]]) -> str:
    if any(str(c.get("result")) == "error" for c in checks):
        return "incomplete"
    if any(str(c.get("result")) == "fail" for c in checks):
        return "fail"
    if any(_is_non_pass_result(c) for c in checks):
        return "attention"
    return "pass"


def _n1_should_surface(checks: list[dict[str, Any]]) -> bool:
    """取数自检默认不进财务清单；仅关键项 fail/warn 时收成一行「取数完整」。"""
    for check in checks:
        cid = str(check.get("id") or "")
        if cid not in _N1_IDS and str(check.get("rule_id") or "") != "N1":
            continue
        result = str(check.get("result") or "")
        if result == "fail":
            return True
        if cid in _N1_SURFACE_IDS and result == "warn":
            return True
    return False


def _summary_title(check: dict[str, Any]) -> str:
    cid = str(check.get("id") or "")
    rid = str(check.get("rule_id") or "")
    cat = str(check.get("category") or "").strip()
    if cid in _N1_IDS or rid == "N1":
        return "取数完整"
    if rid == "B02" or cat in ("日期差异", "出差申请", "行程日期"):
        return "行程日期"
    if rid == "B05" or cat == "住宿费":
        return "住宿费"
    if rid == "B07" or cat in ("金额覆盖", "金额与发票"):
        return "金额与发票"
    if rid == "B06" or cat in ("境外餐标", "其他类型"):
        return cat if cat in ("境外餐标", "其他类型") else "境外餐标"
    if rid in ("B04", "B04-CTRIP-TRAIN") or cat in ("火车票", "飞机", "机票"):
        if cat in ("飞机", "机票") or "air" in cid.lower():
            return "飞机"
        return "火车票"
    if cid == "purpose_quality" or cat == "出差事由":
        return "出差事由"
    return cat or "其他事项"


def _plain_note_parts(notes: list[Any]) -> tuple[list[str], list[str]]:
    """拆结果句与「请财务…」动作；去掉内部口径。"""
    internal = re.compile(
        r"先按|不据此|不因此|适配器|确定性|本版不审核账号|仅确认有收款"
    )
    action_re = re.compile(r"(?:请|需|由|建议)财务[^。；;]*$")
    results: list[str] = []
    actions: list[str] = []
    for note in notes:
        for clause in re.split(r"[。；;\n]+", str(note or "")):
            clause = clause.strip(" ，,")
            if not clause or internal.search(clause):
                continue
            hit = action_re.search(clause)
            if hit:
                action = hit.group(0).strip()
                clause = clause[: hit.start()].rstrip(" ，,")
                if action and action not in actions:
                    actions.append(action)
            if clause and clause not in results:
                results.append(clause)
    return results, actions


def _merge_summary_item(title: str, checks: list[dict[str, Any]]) -> dict[str, Any]:
    decision = _decision_of_results(checks)
    if decision == "incomplete":
        errors = [c for c in checks if str(c.get("result")) == "error"]
        results, _ = _plain_note_parts([c.get("note") for c in errors])
        if not results:
            results = ["核心数据未完成，暂不出该项业务结论"]
        return {
            "key": title,
            "title": title,
            "decision": "incomplete",
            "judgment": _SUMMARY_JUDGMENT["incomplete"],
            "result": "；".join(r.rstrip("。；") for r in results) + "。",
            "action": "",
            "brief": "",
            "check_ids": [str(c.get("id") or "") for c in checks if c.get("id")],
        }
    # 问题项优先；通过项补一句概要
    bad = [c for c in checks if _is_non_pass_result(c)]
    good = [c for c in checks if not _is_non_pass_result(c)]
    focus = bad if bad else good
    results, actions = _plain_note_parts([c.get("note") for c in focus])
    if bad and good and decision != "fail":
        # 有关注时附带已通过侧一句，避免只剩负面
        extra, _ = _plain_note_parts([c.get("note") for c in good[:2]])
        for line in extra:
            if line not in results:
                results.append(line)
    if not results:
        results = ["已核验，未发现异常"] if decision == "pass" else ["存在待核实事项"]
    if decision == "attention" and not actions:
        actions = ["请财务核实"]
    if len(actions) > 1:
        actions = [a for a in actions if a.rstrip("。") != "请财务核实"] or actions[:1]
    result_text = "；".join(r.rstrip("。；") for r in results) + "。"
    action_text = (
        ("；".join(a.rstrip("。；") for a in actions) + "。") if actions else ""
    )
    return {
        "key": title,
        "title": title,
        "decision": decision,
        "judgment": _SUMMARY_JUDGMENT[decision],
        "result": result_text,
        "action": action_text,
        "brief": "",
        "check_ids": [str(c.get("id") or "") for c in checks if c.get("id")],
    }


def _build_summary(
    checks: list[dict[str, Any]],
    *,
    main: dict[str, Any] | None = None,
    receipts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """按审核依据归类，供财务清单 / 结论卡展示。"""
    main = main or {}
    groups: dict[str, list[dict[str, Any]]] = {}
    for check in checks:
        if not isinstance(check, dict) or not _is_displayable(check):
            continue
        # 收款信息不进财务清单，也不把「取数完整」打成需关注。
        if str(check.get("id") or "") == "payment_present":
            continue
        title = _summary_title(check)
        if title in {"收款信息", "收款", "结算方式", "银行代发"}:
            continue
        groups.setdefault(title, []).append(check)

    items = [_merge_summary_item(title, groups[title]) for title in groups]
    for item in items:
        if item["title"] == "取数完整" and item["decision"] == "pass":
            item["result"] = "取数关键项已核验。"
            item["action"] = ""
    present = {str(item["title"]) for item in items}
    purpose = str(main.get("purpose") or "").strip()
    for title in _ALWAYS_BASIS:
        if title in present:
            continue
        if title == "出差事由" and purpose:
            items.append(_purpose_slot(purpose))
        else:
            items.append(_default_pass_basis(title))
    items.sort(
        key=lambda item: (
            _SUMMARY_ORDER.index(item["title"])
            if item["title"] in _SUMMARY_ORDER
            else len(_SUMMARY_ORDER)
        )
    )
    counts = {
        key: sum(item["decision"] == key for item in items)
        for key in ("fail", "attention", "pass", "pending", "incomplete")
    }
    # 取数失败或行程倒置不出业务结论。待判断和不通过、需关注分开。没有数据的项已记为通过。
    has_error = any(str(c.get("result")) == "error" for c in checks)
    overall = (
        "incomplete"
        if has_error
        else "fail"
        if counts["fail"]
        else "attention"
        if counts["attention"]
        else "pass"
    )
    extras = []
    if counts["pending"]:
        extras.append(f"{counts['pending']}项待判断")
    extra_text = ("，" + "，".join(extras)) if extras else ""
    if overall == "incomplete":
        headline = "核心数据未完成，暂不出预审结论"
    elif overall == "pass":
        headline = (
            f"{counts['pass']}项审核依据核验通过"
            if counts["pass"]
            else "未发现超标或待核实事项"
        )
        headline += extra_text
    else:
        parts = ([f"{counts['fail']}项不通过"] if counts["fail"] else []) + (
            [f"{counts['attention']}项需关注"] if counts["attention"] else []
        )
        if counts["pass"]:
            parts.append(f"其余{counts['pass']}项核验通过")
        headline = "、".join(parts) + extra_text
    context: list[str] = []
    overseas = str(main.get("overseas") or "").lower()
    if overseas not in ("", "0", "false", "否"):
        context.append("境外报销")
    receipt_counts: dict[str, int] = {}
    for receipt in receipts or ():
        category = str(receipt.get("category") or "").strip()
        if category and category != "整单材料":
            receipt_counts[category] = receipt_counts.get(category, 0) + 1
    notes: list[str] = []
    if receipt_counts:
        notes.append(
            "消费凭证正文未读（"
            + "、".join(f"{k}{v}份" for k, v in receipt_counts.items())
            + "），财务可按需查看。"
        )
    code, label = _SUMMARY_VERDICT[overall]
    return {
        "version": _SUMMARY_VERSION,
        "verdict": {"code": code, "label": label, "decision": overall},
        "headline": headline,
        "counts": counts,
        "context": context,
        "items": items,
        "notes": notes,
    }


def _default_pass_basis(title: str) -> dict[str, Any]:
    return {
        "key": title,
        "title": title,
        "decision": "pass",
        "judgment": _SUMMARY_JUDGMENT["pass"],
        "result": _DEFAULT_PASS_NOTE,
        "action": "",
        "brief": "",
        "check_ids": [],
    }


def _purpose_slot(purpose: str) -> dict[str, Any]:
    """出差事由留给模型改写这一行，不另起一行，也不提前判通过。"""
    return {
        "key": "出差事由",
        "title": "出差事由",
        "decision": "pending",
        "judgment": _SUMMARY_JUDGMENT["pending"],
        "result": f"事由原文：{purpose}。须改写本项判断，不得删除或另起一行。",
        "action": "",
        "brief": "",
        "check_ids": ["purpose_quality"],
    }


def _display_checks_from_summary(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """结论卡 checks：一条审核依据一行，不再平铺明细规则。"""
    out: list[dict[str, Any]] = []
    for item in summary.get("items") or []:
        if not isinstance(item, dict):
            continue
        decision = str(item.get("decision") or "pass")
        result = {
            "fail": "fail",
            "attention": "warn",
            "pass": "pass",
            "pending": "pending",
            "incomplete": "error",
        }.get(decision, "pass")
        note = str(item.get("result") or "").strip()
        action = str(item.get("action") or "").strip()
        if action:
            note = f"{note.rstrip('。')}。{action}" if note else action
        title = str(item.get("title") or "审核依据").strip() or "审核依据"
        key = str(item.get("key") or title).strip() or title
        out.append(
            {
                "id": f"basis_{key}",
                "item_label": title,
                "result": result,
                "note": note,
                "engine": "rule",
                "category": title,
                "check_ids": list(item.get("check_ids") or []),
            }
        )
    return out


def _empty_script_error(error: str, *, check_id: str = "main_present") -> dict[str, Any]:
    checks = [_check(check_id, "fail", error, rule_id="N1", category="取数")]
    summary = _build_summary(checks)
    return {
        "ok": False,
        "error": error,
        "rule_checks": checks,
        "summary": summary,
        "display_checks": _display_checks_from_summary(summary),
        "llm_check_ids": [],
    }


def evaluate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """对 ``run_named_sql_query`` 返回体跑确定性规则；CLI / 平台工具共用。"""
    if not isinstance(payload, dict):
        return _empty_script_error("input must be object")
    if payload.get("ok") is False and "datasets" not in payload:
        return _empty_script_error(str(payload.get("error") or "取数失败"))

    datasets = payload.get("datasets") if isinstance(payload.get("datasets"), dict) else {}
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    flow_id = str(meta.get("flow_id") or "").strip()

    main_rows = datasets.get("travel_main") if isinstance(datasets.get("travel_main"), list) else []
    expenses = (
        datasets.get("travel_expenses")
        if isinstance(datasets.get("travel_expenses"), list)
        else []
    )
    itinerary = (
        datasets.get("travel_itinerary")
        if isinstance(datasets.get("travel_itinerary"), list)
        else []
    )
    invoices = (
        datasets.get("travel_invoices")
        if isinstance(datasets.get("travel_invoices"), list)
        else []
    )
    products = (
        datasets.get("travel_products")
        if isinstance(datasets.get("travel_products"), list)
        else []
    )
    payment = (
        datasets.get("travel_payment")
        if isinstance(datasets.get("travel_payment"), list)
        else []
    )
    applications = (
        datasets.get("travel_applications")
        if isinstance(datasets.get("travel_applications"), list)
        else []
    )
    attachments = (
        datasets.get("travel_attachments")
        if isinstance(datasets.get("travel_attachments"), list)
        else []
    )
    ctrip_orders = (
        datasets.get("travel_ctrip_train")
        if isinstance(datasets.get("travel_ctrip_train"), list)
        else []
    )
    ctrip_meta = meta.get("ctrip_train") if isinstance(meta.get("ctrip_train"), dict) else {}

    main0 = main_rows[0] if main_rows and isinstance(main_rows[0], dict) else {}
    reimburser = str(main0.get("reimburser_name") or "").strip()
    whitelist = _load_whitelist()
    receipt_inventory = _build_receipt_inventory(attachments, expenses)

    checks: list[dict[str, Any]] = []
    checks.extend(
        _checks_presence(
            flow_id=flow_id,
            main=main_rows,
            expenses=expenses,
            itinerary=itinerary,
            invoices=invoices,
            payment=payment,
        )
    )

    b02_no = _check_b02_application(main0, applications, itinerary, whitelist)
    if b02_no:
        checks.append(b02_no)
    checks.extend(_check_b02_dates(applications, itinerary))

    air = _check_b04_airfare(expenses, reimburser, whitelist)
    if air:
        checks.append(air)

    verified_rail = _check_b04_verified_whitelist_rail(
        expenses=expenses,
        products=products,
        invoices=invoices,
        itinerary=itinerary,
        reimburser=reimburser,
        whitelist=whitelist,
    )
    if verified_rail:
        checks.append(verified_rail)

    ctrip = _check_b04_ctrip_train_dup(
        expenses=expenses,
        applications=applications,
        products=products,
        ctrip_orders=ctrip_orders,
        ctrip_meta=ctrip_meta,
    )
    if ctrip:
        checks.append(ctrip)

    checks.extend(
        _check_b05_lodging(main0, expenses, invoices, products, itinerary)
    )

    b06 = _check_b06_overseas(
        main0, expenses, itinerary, invoices=invoices, products=products
    )
    if b06:
        checks.append(b06)
    b06_nonmeal = _check_b06_other_non_meal(b06)
    if b06_nonmeal:
        checks.append(b06_nonmeal)

    checks.extend(_check_b07_coverage(expenses, invoices))

    fails = [c for c in checks if c["result"] == "fail"]
    warns = [c for c in checks if c["result"] == "warn"]
    errors = [c for c in checks if c["result"] == "error"]
    ok = len(fails) == 0 and len(errors) == 0
    summary = _build_summary(
        checks, main=main0, receipts=receipt_inventory
    )
    display_checks = _display_checks_from_summary(summary)
    return {
        "ok": ok,
        "rule_checks": checks,
        # 财务清单 / 结论卡用归类后的 display_checks；rule_checks 保留明细
        "summary": summary,
        "display_checks": display_checks,
        # 仅事由等仍留给模型；发票品目 vs 费用类别已由 B05 脚本覆盖时勿再让模型改写
        "llm_check_ids": ["purpose_quality"],
        "receipt_policy": "manual_review",
        "receipt_inventory": receipt_inventory,
        "hint": {
            "fail_count": len(fails),
            "warn_count": len(warns),
            "flow_id": flow_id,
            "rule_source": "mozi-kingcloud-travel-review-1.3.1",
            "dataset_errors": meta.get("dataset_errors"),
            "attachments_expected": len(receipt_inventory),
            "receipt_policy": "manual_review",
            "display_check_count": len(display_checks),
        },
    }


def main() -> int:
    out = evaluate_payload(_load_input())
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
