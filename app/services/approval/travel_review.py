"""差旅审核结论卡：固定检查清单（Rule）+ LLM 语义合并 + 代码汇总。

第一期钉死出差申请（``workflowId=63``）。``建议动作`` 只建议，不自动 submit。
Rule 函数与 ``merge_travel_review_card`` 供工具/显式降级使用；**产品主路径**以 Agent
挂载技能后输出的完整结论卡为准，服务侧不得静默把 Rule 结果当真相源。
详见 ``docs/superpowers/specs/2026-11-27-travel-review-checklist-design.md``。

契约定稿（唯一契约本体：技能 ``references/output-contract.md``，中文键）：顶层四键
``决策``（可批|需核对|违规拦截）/``风险``（绿|黄|红）/``AI总结``/``溯源``
（{流程数字ID,单据编号,工作流ID}）。**全部展示内容都在 ``AI总结``**（五段 Markdown：
【报销摘要】【费用明细】【结论】【风险点】【建议】），禁止展示内容写在 ``AI总结``
之外。消费侧一律读中文键。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from html import unescape
from typing import Any, Mapping

from app.services.approval.md_summary import _md_risk_items

logger = logging.getLogger(__name__)

# —— 结论卡中文契约枚举（技能 references/output-contract.md）——
DECISIONS = frozenset({"可批", "需核对", "违规拦截"})
ACTIONS = frozenset({"通过", "驳回", "退回"})
RISKS = frozenset({"绿", "黄", "红"})
RISK_POINT_CONCLUSIONS = frozenset({"不通过", "存疑"})
# 顶层白名单：契约「禁止任何其它顶层字段」；校验对白名单外键放行仅记日志，避免误杀
CARD_KEYS = frozenset({"AI总结", "溯源"})

# 内部检查清单结果码（Rule/LLM 语义合并机器用；属 skill 脚本契约，非结论卡契约）
CHECK_RESULTS = frozenset({"pass", "warn", "fail", "skip"})

RULE_CHECK_IDS = (
    "form_is_travel",
    "prior_reject",
    "purpose_present",
    "itinerary_present",
    "date_consistency",
    "project_meta",
    "attachment_hint",
)
LLM_CHECK_IDS = frozenset({"purpose_quality", "reject_addressed"})
HARD_CHECK_IDS = frozenset(
    {
        "form_is_travel",
        "prior_reject",
        "purpose_present",
        "itinerary_present",
        "project_meta",
        "reject_addressed",
    }
)

CHECK_TITLES: dict[str, str] = {
    "form_is_travel": "是否出差单",
    "prior_reject": "历史退回/驳回",
    "purpose_present": "出差说明非空",
    "purpose_quality": "事由是否说清",
    "itinerary_present": "出差明细齐全",
    "date_consistency": "天数与起止一致",
    "project_meta": "项目出差元数据",
    "attachment_hint": "附件提示",
    "reject_addressed": "退回是否已回应",
}

CHECK_EVIDENCE: dict[str, str] = {
    "form_is_travel": "field",
    "prior_reject": "trail",
    "purpose_present": "field",
    "purpose_quality": "field",
    "itinerary_present": "field",
    "date_consistency": "field",
    "project_meta": "field",
    "attachment_hint": "field",
    "reject_addressed": "trail",
}

_REJECT_STATUSES = frozenset({"退回", "驳回", "强制收回"})
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_NBSP_RE = re.compile(r"(?:&nbsp;|\xa0)+", re.IGNORECASE)


class TravelReviewParseError(ValueError):
    """Agent 输出无法解析为结论卡 / 语义片段。"""


def _clean_text(value: Any) -> str:
    text = unescape(str(value if value is not None else ""))
    text = _NBSP_RE.sub(" ", text)
    return text.strip()


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (list, dict)) and not value:
        return True
    if isinstance(value, (int, float)) and value == 0:
        return False
    return not _clean_text(value)


def _parse_date(value: Any) -> datetime | None:
    text = _clean_text(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19] if " " in text else text[:10], fmt)
        except ValueError:
            continue
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d")
    except ValueError:
        return None


def _check(
    check_id: str,
    *,
    result: str,
    note: str,
    engine: str = "rule",
) -> dict[str, Any]:
    return {
        "id": check_id,
        "title": CHECK_TITLES.get(check_id, check_id),
        "result": result,
        "evidence": CHECK_EVIDENCE.get(check_id, "field"),
        "engine": engine,
        "note": note,
    }


def normalize_travel_detail(detail: Mapping[str, Any] | None) -> dict[str, Any]:
    """统一 ``fields`` / ``approval_trail`` 与旧 ``field_values`` / ``approval_values``。"""
    raw = dict(detail or {})
    fields_raw = raw.get("fields")
    if not isinstance(fields_raw, dict):
        fields_raw = raw.get("field_values")
    fields: dict[str, Any] = {}
    if isinstance(fields_raw, dict):
        for key, value in fields_raw.items():
            if isinstance(value, str):
                fields[str(key)] = _clean_text(value)
            elif isinstance(value, list):
                cleaned_rows: list[Any] = []
                for row in value:
                    if isinstance(row, dict):
                        cleaned_rows.append(
                            {
                                rk: _clean_text(rv) if isinstance(rv, str) else rv
                                for rk, rv in row.items()
                            }
                        )
                    else:
                        cleaned_rows.append(row)
                fields[str(key)] = cleaned_rows
            else:
                fields[str(key)] = value

    trail_raw = raw.get("approval_trail")
    if not isinstance(trail_raw, list):
        trail_raw = raw.get("approval_values")
    trail: list[dict[str, Any]] = []
    if isinstance(trail_raw, list):
        for row in trail_raw:
            if not isinstance(row, dict):
                continue
            status = _clean_text(row.get("status") or row.get("操作类型"))
            trail.append(
                {
                    "node_id": _clean_text(row.get("node_id") or row.get("节点ID")),
                    "node_name": _clean_text(row.get("node_name") or row.get("节点名称")),
                    "approver_name": _clean_text(
                        row.get("approver_name") or row.get("操作人员")
                    ),
                    "status": status,
                    "acted_at": _clean_text(row.get("acted_at") or row.get("操作时间")),
                    "comment": _clean_text(row.get("comment") or row.get("签字意见")),
                    "email": _clean_text(row.get("email")),
                }
            )

    attachments = raw.get("attachments")
    if not isinstance(attachments, list):
        attachments = []

    has_travel_keys = ("出差说明" in fields) or ("出差明细" in fields)
    # 仅有「是否来自金山云出差申请」的门禁单不算出差单
    is_travel_form = has_travel_keys

    request_id = _clean_text(
        raw.get("request_id") or raw.get("requestid") or raw.get("requestId")
    )
    flow_name = _clean_text(
        raw.get("flow_name")
        or raw.get("title")
        or raw.get("category_label")
        or fields.get("标题")
    )
    status_label = _clean_text(
        raw.get("status_label") or raw.get("flow_node_name") or raw.get("status")
    )
    workflow_id = _clean_text(raw.get("workflow_id") or raw.get("workflowId") or "63") or "63"
    node_id = _clean_text(raw.get("node_id") or raw.get("currentNodeId"))
    bill_no = _clean_text(
        raw.get("单据编号")
        or raw.get("bill_no")
        or raw.get("单号")
        or fields.get("单据编号")
    )

    return {
        "request_id": request_id,
        "workflow_id": workflow_id,
        "node_id": node_id,
        "bill_no": bill_no,
        "flow_name": flow_name,
        "status_label": status_label,
        "fields": fields,
        "trail": trail,
        "attachments": attachments,
        "is_travel_form": is_travel_form,
    }


def _summarize_itinerary(value: Any) -> str:
    if not isinstance(value, list) or not value:
        return ""
    parts: list[str] = []
    for row in value:
        if not isinstance(row, dict):
            continue
        mode = _clean_text(row.get("交通方式")) or "?"
        src = _clean_text(row.get("出发地点"))
        dst = _clean_text(row.get("到达地点"))
        parts.append(f"{src}→{dst}·{mode}")
    return "；".join(parts)


def _money_md(value: Any) -> str:
    """金额 → 千分位两位小数 + 加粗红色（契约通用总则）；无法解析按原文。"""
    text = _clean_text(value)
    if not text:
        return ""
    try:
        amount = float(text.replace(",", ""))
    except ValueError:
        return text
    return f'<span style="color:red">**{amount:,.2f}**</span>'


def _summary_section_lines(view: Mapping[str, Any]) -> list[str]:
    """【报销摘要】字段行：字段名直接开头、空值显示 ``-``；无数据返回空（省段）。"""
    fields = view.get("fields") if isinstance(view.get("fields"), dict) else {}
    if not fields:
        return []

    def first_value(keys: tuple[str, ...]) -> str:
        for key in keys:
            raw_value = fields.get(key)
            text = _clean_text(raw_value)
            if text:
                return f"{raw_value:g}" if isinstance(raw_value, (int, float)) else text
        return ""

    if any(key in fields for key in ("出差说明", "出差明细", "出差人")):
        # 出差申请单：申请字段行
        rows = (
            ("申请人", ("申请人", "出差人")),
            ("申请人部门", ("申请人部门", "出差人部门")),
            ("出差说明", ("出差说明",)),
            ("出发日期", ("出发日期",)),
            ("最终返回日期", ("最终返回日期",)),
            ("出差天数(天)", ("出差天数(天)", "出差天数")),
            ("出差起、止城市（含经停）", ("出差起、止城市（含经停）",)),
        )
        lines = [f"{label}：{first_value(keys) or '-'}" for label, keys in rows]
    else:
        # 费用/差旅报销单：固定 8 行（差旅报销 B 格式部门在公司前）
        company = ("报销公司", ("报销公司",))
        dept = ("报销部门", ("报销部门",))
        if str(view.get("bill_no") or "").upper().startswith("KSCCL"):
            order = (dept, company)
        else:
            order = (company, dept)
        lines = [
            f"{label}：{first_value(keys) or '-'}"
            for label, keys in (("报销人", ("报销人",)), *order, ("报销事由", ("报销事由",)))
        ]
        for label, keys in (
            ("实际支付金额", ("实际支付金额",)),
            ("申请报销金额", ("申请报销金额",)),
        ):
            lines.append(f"{label}：{_money_md(first_value(keys)) or '-'}")
        lines += [
            f"{label}：{first_value(keys) or '-'}"
            for label, keys in (("币种", ("币种",)), ("结算方式", ("结算方式",)))
        ]
    return lines if any(not line.endswith("：-") for line in lines) else []


def _detail_md_table(view: Mapping[str, Any]) -> str:
    """【费用明细】表格；无明细行返回空串（省段）。

    费用行按契约 A/B 格式（差旅报销 B 只列申请报销金额 > 0 的行；费用报销 A
    超 5 行加序号列并写共计行）；行程行（出差明细）用交通五列表。
    """
    fields = view.get("fields") if isinstance(view.get("fields"), dict) else {}
    rows_raw = fields.get("费用明细")
    if not isinstance(rows_raw, list) or not rows_raw:
        rows_raw = fields.get("出差明细")
    rows = (
        [row for row in rows_raw if isinstance(row, dict)]
        if isinstance(rows_raw, list)
        else []
    )
    if not rows:
        return ""

    if any("交通方式" in row for row in rows):
        columns = ("交通方式", "出发地点", "到达地点", "开始日期", "结束日期")
        lines = [
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join("---" for _ in columns) + " |",
        ]
        for row in rows:
            lines.append(
                "| " + " | ".join(_clean_text(row.get(col)) or "-" for col in columns) + " |"
            )
        return "\n".join(lines)

    def row_value(row: Mapping[str, Any], *keys: str) -> str:
        for key in keys:
            text = _clean_text(row.get(key))
            if text:
                return text
        return ""

    def money_bold(text: str) -> str:
        if not text:
            return ""
        try:
            return f"**{float(text.replace(',', '')):,.2f}**"
        except ValueError:
            return text

    is_travel_expense = str(view.get("bill_no") or "").upper().startswith("KSCCL")
    if is_travel_expense:
        # B · 差旅报销：四列，申请报销金额 <= 0 的行不展示
        columns = ("费用类型", "申请报销金额", "实际报销金额", "预算占用月份")
        shown = [
            row
            for row in rows
            if _amount_is_positive(row_value(row, "申请报销金额"))
        ]
    else:
        # A · 费用报销：五列，全量展示
        columns = ("费用承担部门", "费用项目", "申请报销金额", "实际报销金额", "预算占用月份")
        shown = rows
    if not shown:
        return ""

    def cell(row: Mapping[str, Any], column: str) -> str:
        if column == "费用类型":
            return row_value(row, "费用类型", "费用项目") or "-"
        if column == "费用项目":
            return row_value(row, "费用项目", "费用类型") or "-"
        if column == "实际报销金额":
            return money_bold(row_value(row, "实际报销金额", "实报金额")) or "-"
        if column == "申请报销金额":
            return money_bold(row_value(row, "申请报销金额")) or "-"
        return row_value(row, column) or "-"

    aligns = ["---:" if col in ("申请报销金额", "实际报销金额") else "---" for col in columns]
    indexed = (not is_travel_expense) and len(shown) > 5
    header = (("| 序号 | " + " | ".join(columns)) if indexed else ("| " + " | ".join(columns))) + " |"
    align_row = ("| ---: | " if indexed else "| ") + " | ".join(aligns) + " |"
    lines = [header, align_row]
    for index, row in enumerate(shown, start=1):
        cells = [cell(row, col) for col in columns]
        if indexed:
            cells = [str(index), *cells]
        lines.append("| " + " | ".join(cells) + " |")
    if indexed:
        lines.append(f"共计 {len(shown)} 条明细")
    return "\n".join(lines)


def _amount_is_positive(text: str) -> bool:
    """申请报销金额 > 0 判定（B 格式过滤用）；无法解析时不过滤（信息不丢）。"""
    if not text:
        return True
    try:
        return float(text.replace(",", "")) > 0
    except ValueError:
        return True


def run_travel_rule_checks(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    """确定性检查项（不含 LLM 语义项）。"""
    fields = view.get("fields") if isinstance(view.get("fields"), dict) else {}
    trail = view.get("trail") if isinstance(view.get("trail"), list) else []
    attachments = view.get("attachments") if isinstance(view.get("attachments"), list) else []
    is_travel = bool(view.get("is_travel_form"))
    checks: list[dict[str, Any]] = []

    checks.append(
        _check(
            "form_is_travel",
            result="pass" if is_travel else "fail",
            note="检出出差说明/明细字段" if is_travel else "非出差单（缺出差说明/明细字段）",
        )
    )

    reject_rows = [r for r in trail if isinstance(r, dict) and r.get("status") in _REJECT_STATUSES]
    if reject_rows:
        last = reject_rows[-1]
        note = (
            f"{last.get('approver_name') or '上级'}@"
            f"{last.get('node_name') or '审批节点'}："
            f"{last.get('comment') or '（无签字意见）'}"
        )
        checks.append(_check("prior_reject", result="fail", note=note))
    else:
        checks.append(_check("prior_reject", result="pass", note="无退回/驳回记录"))

    if not is_travel:
        for cid in (
            "purpose_present",
            "itinerary_present",
            "date_consistency",
            "project_meta",
            "attachment_hint",
        ):
            checks.append(_check(cid, result="skip", note="非出差单，跳过"))
        return checks

    purpose = _clean_text(fields.get("出差说明"))
    checks.append(
        _check(
            "purpose_present",
            result="pass" if purpose else "fail",
            note="事由非空" if purpose else "缺少出差说明",
        )
    )

    itinerary = fields.get("出差明细")
    if not isinstance(itinerary, list) or not itinerary:
        checks.append(_check("itinerary_present", result="fail", note="无出差明细行"))
    else:
        incomplete = False
        for row in itinerary:
            if not isinstance(row, dict):
                incomplete = True
                break
            if (
                _is_empty(row.get("交通方式"))
                or _is_empty(row.get("出发地点"))
                or _is_empty(row.get("到达地点"))
                or _is_empty(row.get("开始日期"))
            ):
                incomplete = True
                break
        if incomplete:
            checks.append(
                _check(
                    "itinerary_present",
                    result="warn",
                    note="明细行存在，但缺交通/起止/日期",
                )
            )
        else:
            checks.append(
                _check(
                    "itinerary_present",
                    result="pass",
                    note=_summarize_itinerary(itinerary) or f"{len(itinerary)} 行明细",
                )
            )

    start = _parse_date(fields.get("出发日期"))
    end = _parse_date(fields.get("最终返回日期"))
    days_raw = fields.get("出差天数(天)")
    if start is None or end is None or _is_empty(days_raw):
        checks.append(_check("date_consistency", result="skip", note="缺出发/返回日期或天数"))
    else:
        try:
            days_val = float(days_raw)
        except (TypeError, ValueError):
            checks.append(_check("date_consistency", result="warn", note="天数无法解析"))
        else:
            span = (end.date() - start.date()).days + 1
            overrun = False
            if isinstance(itinerary, list):
                for row in itinerary:
                    if not isinstance(row, dict):
                        continue
                    rs = _parse_date(row.get("开始日期"))
                    re_ = _parse_date(row.get("结束日期"))
                    if rs and rs.date() < start.date():
                        overrun = True
                    if re_ and re_.date() > end.date():
                        overrun = True
            if abs(days_val - float(span)) <= 0.5 and not overrun:
                checks.append(
                    _check(
                        "date_consistency",
                        result="pass",
                        note=f"天数 {days_val:g} 与跨度 {span} 日一致",
                    )
                )
            else:
                checks.append(
                    _check(
                        "date_consistency",
                        result="warn",
                        note=(
                            f"天数 {days_val:g} 与跨度 {span} 日不一致"
                            + ("，或明细日期越界" if overrun else "")
                        ),
                    )
                )

    project = _clean_text(fields.get("是否项目出差"))
    if project == "是":
        if any(
            not _is_empty(fields.get(k))
            for k in ("商机编号", "商机名称", "项目类型")
        ):
            checks.append(_check("project_meta", result="pass", note="项目/商机信息已填"))
        else:
            checks.append(
                _check("project_meta", result="fail", note="项目出差但商机/项目类型皆空")
            )
    else:
        checks.append(
            _check(
                "project_meta",
                result="skip",
                note="非项目出差" if project else "未标注是否项目出差",
            )
        )

    attach_field = _clean_text(fields.get("附件"))
    has_attach = bool(attach_field) or bool(attachments)
    checks.append(
        _check(
            "attachment_hint",
            result="pass" if has_attach else "warn",
            note="已有附件" if has_attach else "无附件（提示，不单独阻断）",
        )
    )
    return checks


def _index_checks(checks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        str(c.get("id")): c
        for c in checks
        if isinstance(c, dict) and str(c.get("id") or "").strip()
    }


def summarize_from_checks(
    checks: list[dict[str, Any]],
    *,
    view: Mapping[str, Any] | None = None,
    headline: str | None = None,
    suggested_comment: str | None = None,
) -> dict[str, Any]:
    """由内部检查清单汇总两键中文结论卡（Rule 降级路径出卡）。

    ``AI总结`` 为契约五段 Markdown（【报销摘要】【费用明细】【结论】【风险点】
    【建议】，无数据的段省略），全部展示内容都在其中；出参仅 ``AI总结``/``溯源``
    两键，分流由消费方从 ``AI总结`` 推断，不含多余键。
    """
    by_id = _index_checks(checks)
    view = view or {}
    status_label = _clean_text(view.get("status_label"))

    def result_of(cid: str) -> str:
        item = by_id.get(cid) or {}
        return str(item.get("result") or "skip")

    hard_fails = [
        c
        for c in checks
        if str(c.get("result")) == "fail" and str(c.get("id")) in HARD_CHECK_IDS
    ]
    soft_warns = [c for c in checks if str(c.get("result")) == "warn"]
    unresolved_reject = result_of("prior_reject") == "fail" and result_of(
        "reject_addressed"
    ) in {"fail", "warn", "skip"}

    if result_of("form_is_travel") == "fail":
        decision, action, risk = "违规拦截", "退回", "红"
        default_headline = "非出差申请单，不按差旅预审结论处理"
        default_comment = "请确认流程类型；本清单仅适用于出差申请。"
    elif unresolved_reject:
        decision, action, risk = "需核对", "退回", "黄"
        note = (by_id.get("prior_reject") or {}).get("note") or "上级已退回"
        default_headline = (
            f"存在退回记录，当前在「{status_label or '审批中'}」；需先处理退回意见"
        )
        default_comment = f"建议驳回或退回申请人：{note}。请补充必要性说明或调整行程后再报。"
    elif hard_fails:
        decision, action, risk = "违规拦截", "退回", "红"
        default_headline = "关键检查未通过，建议退回补齐"
        default_comment = "建议退回申请人补齐必填信息后再审。"
    elif soft_warns:
        decision, action, risk = "可批", "通过", "黄"
        default_headline = "主项通过，存在提示项，批准前请扫一眼"
        default_comment = "建议批准；请留意提示项。"
    else:
        decision, action, risk = "可批", "通过", "绿"
        default_headline = "检查项均通过，未见阻断性问题"
        default_comment = "建议批准。"

    # 风险点：fail→不通过、warn→存疑；不通过优先，契约 0～2 条
    points: list[dict[str, str]] = []
    for want_result in ("fail", "warn"):
        for c in checks:
            if str(c.get("result")) != want_result:
                continue
            if len(points) >= 2:
                break
            cid = str(c.get("id") or "")
            points.append(
                {
                    "问题": str(c.get("note") or c.get("title") or cid),
                    "结论": "不通过" if want_result == "fail" else "存疑",
                    "依据": str(c.get("title") or cid),
                }
            )
        if len(points) >= 2:
            break

    # 全部展示内容汇成 AI总结（契约五段 Markdown，无数据的段省略）
    md: list[str] = []

    def add_section(title: str, body_lines: list[str]) -> None:
        if not body_lines:
            return
        if md:
            md.append("")
        md.append(f"**【{title}】**")
        md.extend(body_lines)

    detail_md = _detail_md_table(view)
    add_section("报销摘要", _summary_section_lines(view))
    add_section("费用明细", detail_md.splitlines() if detail_md else [])
    add_section("结论", [(headline or "").strip() or default_headline])
    add_section(
        "风险点",
        [f"- {p['问题']}（{p['结论']}）" for p in points],
    )
    add_section("建议", [(suggested_comment or "").strip() or default_comment])
    return {
        "AI总结": "\n".join(md),
        "溯源": {
            "流程数字ID": view.get("request_id") or "",
            "单据编号": view.get("bill_no") or "",
            "工作流ID": view.get("workflow_id") or "63",
        },
    }


def merge_travel_review_card(
    detail: Mapping[str, Any],
    *,
    rule_checks: list[dict[str, Any]] | None = None,
    agent_partial: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Rule checks + Agent 语义片段 → 完整中文结论卡；rule hard 不可被覆盖。

    ``agent_partial`` 为内部检查清单语义片段（``checks``/``headline``/
    ``suggested_comment``，与 ``rule_checks`` 同属 skill 脚本契约词汇），
    **不是**结论卡契约；出参一律中文键。
    """
    view = normalize_travel_detail(detail)
    rules = list(rule_checks if rule_checks is not None else run_travel_rule_checks(view))
    by_id = _index_checks(rules)

    partial = dict(agent_partial or {})
    llm_checks_raw = partial.get("checks")
    if isinstance(llm_checks_raw, list):
        for item in llm_checks_raw:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            if cid not in LLM_CHECK_IDS:
                continue
            # 不可覆盖已存在的 rule 同 id（目录上 LLM 项本就不在 RULE 列表）
            if cid in by_id and by_id[cid].get("engine") == "rule":
                continue
            result = str(item.get("result") or "skip").strip()
            if result not in CHECK_RESULTS:
                result = "warn"
            by_id[cid] = _check(
                cid,
                result=result,
                note=_clean_text(item.get("note")) or "模型已给出判定",
                engine="llm",
            )

    # 应存在但未给出的语义项：
    # - 调用过模型却缺项 → warn「模型未给出」（影响 soft）
    # - 纯 Rule 出卡（agent_partial 为空）→ skip，不把「没跑模型」当成业务警告
    agent_invoked = bool(partial)
    if view.get("is_travel_form") and not _is_empty(
        (view.get("fields") or {}).get("出差说明")
    ):
        if "purpose_quality" not in by_id:
            by_id["purpose_quality"] = _check(
                "purpose_quality",
                result="warn" if agent_invoked else "skip",
                note="模型未给出" if agent_invoked else "未调用模型",
                engine="llm",
            )
    else:
        by_id.setdefault(
            "purpose_quality",
            _check("purpose_quality", result="skip", note="无事由或非出差单", engine="llm"),
        )

    if str((by_id.get("prior_reject") or {}).get("result")) == "fail":
        if "reject_addressed" not in by_id:
            by_id["reject_addressed"] = _check(
                "reject_addressed",
                result="skip",
                note="模型未给出" if agent_invoked else "未调用模型",
                engine="llm",
            )
    else:
        by_id.setdefault(
            "reject_addressed",
            _check("reject_addressed", result="skip", note="无退回，跳过", engine="llm"),
        )

    # 稳定顺序：规则目录 + 语义项
    ordered_ids = list(RULE_CHECK_IDS) + ["purpose_quality", "reject_addressed"]
    checks = [by_id[i] for i in ordered_ids if i in by_id]

    summary = summarize_from_checks(
        checks,
        view=view,
        headline=_clean_text(partial.get("headline")) or None,
        suggested_comment=_clean_text(partial.get("suggested_comment")) or None,
    )
    # AI总结 以 summarize 产出为准（agent_partial 的语义片段已按 merge 语义并入
    # 【结论】/【建议】段），不再覆盖；出参两键，不含多余键
    return validate_travel_review_card(dict(summary))


def build_detail_digest(detail: Mapping[str, Any]) -> dict[str, Any]:
    """喂给 Agent 的低噪声摘要。"""
    view = normalize_travel_detail(detail)
    fields = view["fields"]
    rejects = [
        r
        for r in view["trail"]
        if isinstance(r, dict) and r.get("status") in _REJECT_STATUSES
    ]
    return {
        "request_id": view["request_id"],
        "flow_name": view["flow_name"],
        "status_label": view["status_label"],
        "is_travel_form": view["is_travel_form"],
        "applicant": fields.get("申请人"),
        "department": fields.get("申请人部门") or fields.get("出差人部门"),
        "project_travel": fields.get("是否项目出差"),
        "opportunity_id": fields.get("商机编号"),
        "opportunity_name": fields.get("商机名称"),
        "project_type": fields.get("项目类型"),
        "purpose": fields.get("出差说明"),
        "start_date": fields.get("出发日期"),
        "end_date": fields.get("最终返回日期"),
        "days": fields.get("出差天数(天)"),
        "cities": fields.get("出差起、止城市（含经停）"),
        "itinerary_summary": _summarize_itinerary(fields.get("出差明细")),
        "has_attachment": bool(_clean_text(fields.get("附件")))
        or bool(view["attachments"]),
        "reject_trail": rejects,
    }


def agent_travel_review_card_is_complete(card: Mapping[str, Any] | None) -> bool:
    """Agent 完整结论卡快速判定（两键契约）：``AI总结`` 非空、``溯源`` 是对象。

    契约定稿两键（``AI总结``/``溯源``）；``溯源.流程数字ID`` 必填面由
    ``validate_travel_review_card`` 把关。
    """
    if not isinstance(card, Mapping):
        return False
    if not str(card.get("AI总结") or "").strip():
        return False
    return isinstance(card.get("溯源"), dict)


def build_agent_prompt_payload(
    detail: Mapping[str, Any],
    *,
    rule_checks: list[dict[str, Any]] | None = None,
    prefetch_rules: bool = True,
) -> dict[str, Any]:
    view = normalize_travel_detail(detail)
    if rule_checks is not None:
        rules = rule_checks
    elif prefetch_rules:
        rules = run_travel_rule_checks(view)
    else:
        rules = None
    llm_ids = ["purpose_quality"]
    if rules and any(
        c.get("id") == "prior_reject" and c.get("result") == "fail" for c in rules
    ):
        llm_ids.append("reject_addressed")
    out: dict[str, Any] = {
        "detail_digest": build_detail_digest(detail),
        "llm_check_ids": llm_ids,
        "output_schema": {
            "checks": [{"id": "purpose_quality|reject_addressed", "result": "pass|warn|fail|skip", "note": "..."}],
            "headline": "一句话",
            "suggested_comment": "建议批注",
        },
    }
    if rules is not None:
        out["rule_checks"] = rules
    return out


def validate_travel_review_card(card: dict[str, Any]) -> dict[str, Any]:
    """按 skill 契约校验结论卡（唯一契约本体：技能 ``references/output-contract.md``）。

    契约定稿：顶层只认 ``AI总结``/``溯源`` 两键；必填 ``AI总结`` 非空（**全部展示
    内容都在这里**，五段 Markdown：【报销摘要】【费用明细】【结论】【风险点】
    【建议】）、``溯源.流程数字ID``。分流（决策/风险）由消费方从 ``AI总结`` 推断，
    不是输出契约字段。白名单外顶层键放行仅记日志（不强制）。
    """
    if not isinstance(card, dict):
        raise TravelReviewParseError("结论卡必须是对象")
    ai_summary = str(card.get("AI总结") or "").strip()
    if not ai_summary:
        raise TravelReviewParseError("AI总结 不能为空（全部展示内容都在 AI总结 里）")
    card["AI总结"] = ai_summary

    source = card.get("溯源")
    if not isinstance(source, dict):
        raise TravelReviewParseError("溯源 必须是对象")
    if not str(source.get("流程数字ID") or "").strip():
        raise TravelReviewParseError("溯源.流程数字ID 必填")

    extra_keys = [key for key in card if key not in CARD_KEYS]
    if extra_keys:
        logger.warning("结论卡含白名单外顶层字段（放行）：%s", extra_keys)
    return card


def parse_agent_partial_json(text: str) -> dict[str, Any]:
    """解析 Agent 语义片段（允许只有 checks/headline/comment）。

    兼容 markdown 围栏与前后说明文字：能抽出 JSON 对象即采信。
    """
    raw = (text or "").strip()
    if not raw:
        raise TravelReviewParseError("Agent 输出为空")
    from app.services.events.agent_output import coerce_json_object_text

    pure = coerce_json_object_text(raw)
    if pure is None:
        m = _FENCE_RE.search(raw)
        if m:
            raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TravelReviewParseError("Agent 输出不是合法 JSON") from exc
    else:
        data = json.loads(pure)
    if not isinstance(data, dict):
        raise TravelReviewParseError("Agent JSON 根必须是对象")
    return data


def parse_agent_review_json(text: str) -> dict[str, Any]:
    """完整中文结论卡直接校验；否则当作 partial（调用方应再 merge）。

    """
    data = parse_agent_partial_json(text)

    # 完整卡判定（两键契约）：AI总结 非空 + 溯源 是对象
    if agent_travel_review_card_is_complete(data):
        return validate_travel_review_card(data)
    raise TravelReviewParseError("Agent 输出不是完整结论卡；请使用 merge_travel_review_card")


def build_travel_review_card(
    detail: dict[str, Any],
    *,
    degraded: bool = False,
) -> dict[str, Any]:
    """Rule 汇总出中文卡；``degraded=True`` 时标记显式降级（非 Agent 完整自治）。"""
    card = merge_travel_review_card(detail, agent_partial=None)
    if degraded:
        # 降级标记放溯源.degraded；顶层 degraded 为历史标记（白名单外顶层键，
        # 校验只放行记日志，不再新增此类键）
        card["degraded"] = True
        source = dict(card.get("溯源") or {})
        source["degraded"] = True
        source["engine"] = "rule"
        card["溯源"] = source
    return card


def checks_summary_text(
    ai_summary: str | list[dict[str, Any]] | None,
) -> str:
    """``AI总结``【风险点】段 → 计数摘要文本；对外格式保持原样（不通过→fail、存疑→warn）。

    契约把展示内容全部收进 ``AI总结``，顶层已无 ``风险点[]``：入参传 ``AI总结``
    Markdown，从 ``- 问题（不通过|存疑）`` 行计数。兼容旧 ``风险点`` 列表入参
    （按 ``结论`` 键计数）。
    """
    if isinstance(ai_summary, str):
        items: list[Mapping[str, Any]] = list(_md_risk_items(ai_summary))
    else:
        items = [item for item in (ai_summary or []) if isinstance(item, Mapping)]
    counts = {"不通过": 0, "存疑": 0}
    for item in items:
        conclusion = str(item.get("结论") or "").strip()
        if conclusion in counts:
            counts[conclusion] += 1
    return f"{counts['不通过']} fail · {counts['存疑']} warn · 0 pass"
