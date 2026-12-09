"""V2 四队列分流：Agent 先接手后再入档；无 AI 态不进「需你决策」。

结论卡契约（顶层两键）：``AI总结``（Markdown 五段全文：【报销摘要】【费用明细】
【结论】【风险点】【建议】，**全部展示内容在此**）、``溯源``。展示派生与分流唯一
口径为 ``AI总结``（段解析共用 ``md_summary``）：【结论】段定分流档位、【风险点】
段定风险等级与 boundary。对外出参（summary / ``ai.boundary``）字段名与码值保持
英文/原样（picc 依赖），仅换取值来源为 ``AI总结``。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from app.services.approval.domain.models import QUEUE_ROLES, QueueRole
from app.services.approval.md_summary import _md_risk_items as _parse_risk_items
from app.services.approval.md_summary import _md_section

# 第一期只做出差申请 Agent（workflowId=63）
TRAVEL_WORKFLOW_IDS = frozenset({"63"})
TRAVEL_NAME_MARKERS = ("出差",)

BADGE_BY_QUEUE: dict[str, str] = {
    "decide": "需你决策",
    "confirm": "待你确认",
    "auto": "AI 已自动处理",
    "done": "已处理",
}

# 对外风险码排序（picc 按码着色）；取值本身从 AI总结【风险点】段推断
_RISK_RANK = {"red": 0, "yellow": 1, "green": 2}

# 风险点.结论 → 对外展示词（沿用旧检查清单展示词表：不通过→未通过）
_CHECK_RESULT_LABEL = {
    "不通过": "未通过",
    "存疑": "存疑",
}


def _pick(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return None


def _summary_of(item: Any) -> dict[str, Any]:
    if isinstance(getattr(item, "summary", None), dict):
        return dict(item.summary)
    if isinstance(item, Mapping) and isinstance(item.get("summary"), dict):
        return dict(item["summary"])
    return {}


def is_travel_pending(item: Any) -> bool:
    """是否出差申请待办（本期唯一有 Agent 的流程）。"""
    summary = _summary_of(item)
    wid = str(
        _pick(summary, "workflowId", "workflow_id", "workflowid")
        or getattr(item, "workflow_id", None)
        or ""
    ).strip()
    if wid in TRAVEL_WORKFLOW_IDS:
        return True
    hay = " ".join(
        [
            str(_pick(summary, "workflow_name", "workflowName") or ""),
            str(getattr(item, "category_label", "") or ""),
            str(getattr(item, "title", "") or ""),
        ]
    )
    return any(marker in hay for marker in TRAVEL_NAME_MARKERS)


def map_travel_card_to_queue(card: Mapping[str, Any]) -> QueueRole:
    """出差结论卡 → 三档（与中文契约三态对齐）。

    分流是**消费方自己的业务**：从 ``AI总结`` 的【结论】段推断——含「违规拦截」/
    「需核对」→ decide；含「可批」且无【风险点】→ auto；含「可批」但有风险点 → confirm。
    输出契约只有 ``AI总结``/``溯源`` 两键，不为分流准备字段。
    """
    ai = str(card.get("AI总结") or "")
    concl = _md_section(ai, "结论")
    if "违规拦截" in concl or "需核对" in concl:
        return "decide"
    if "可批" in concl:
        return "confirm" if _md_section(ai, "风险点").strip() else "auto"
    return "decide"


def _boundary_items(md: str) -> list[dict[str, str]]:
    """【风险点】条目 → picc ``ai.boundary`` 结构 ``[{item, result, detail}]``。"""
    return [
        {
            "item": it["问题"],
            "result": _CHECK_RESULT_LABEL.get(it["结论"], it["结论"] or "—"),
            "detail": "",
        }
        for it in _parse_risk_items(md)
    ]


def _risk_from_ai_summary(ai: str) -> str:
    """从【风险点】段推断风险码（顶层无风险锚点）：不通过→red、存疑→yellow、无→green。"""
    points_md = _md_section(ai, "风险点")
    if "（不通过）" in points_md:
        return "red"
    if "（存疑）" in points_md:
        return "yellow"
    return "green"


def travel_card_ai_for_ui(card: Mapping[str, Any]) -> dict[str, Any]:
    """结论卡 → picc ``ai.boundary`` / summary 可用结构。

    **展示内容与风险等级全部取自 ``AI总结``（Markdown 五段）**；
    对外字段名与码值保持英文/原样（picc 依赖）。
    """
    ai_summary = str(card.get("AI总结") or "")
    risk = _risk_from_ai_summary(ai_summary)
    return {
        "summary": ai_summary,
        "risk": risk or None,
        "conf": None,
        "risk_text": {"red": "高风险", "yellow": "中风险", "green": "低风险"}.get(
            risk, ""
        ),
        "conf_text": "",
        "boundary": _boundary_items(ai_summary),
        "pref": _md_section(ai_summary, "建议"),
        "findings": [],
        "changes": [],
        "uncs": [],
        "basis": [],
    }


def _checks_summary_text(items: list[dict[str, str]] | None) -> str:
    """风险点条目 → 计数摘要；对外格式保持原样（不通过→fail、存疑→warn）。"""
    fail = sum(1 for it in items or [] if str(it.get("result")) == "未通过")
    warn = sum(1 for it in items or [] if str(it.get("result")) == "存疑")
    return f"{fail} fail · {warn} warn · 0 pass"


def travel_card_list_fields(card: Mapping[str, Any]) -> dict[str, Any]:
    """把结论卡摊成 inbox summary / CaseSummary 可用字段。

    展示字段全部从 ``AI总结`` 派生：brief/summary_text ←【结论】段，
    sug_text/suggestion ←【建议】段，checks/checks_summary ←【风险点】段，
    queue/risk 也从 ``AI总结`` 推断（输出契约只有 ``AI总结``/``溯源`` 两键）。
    出参键名保持不变（picc / 前端依赖）。
    """
    ai_summary = str(card.get("AI总结") or "")
    queue = map_travel_card_to_queue(card)
    risk = _risk_from_ai_summary(ai_summary)
    brief = _md_section(ai_summary, "结论")
    sug = _md_section(ai_summary, "建议")
    items = _boundary_items(ai_summary)
    ai = travel_card_ai_for_ui(card)
    return {
        "queue": queue,
        "risk": risk,
        "conf": None,
        "confidence": None,
        "sug_text": sug,
        "suggestion": sug,
        "ai_badge": BADGE_BY_QUEUE[queue],
        "badge": BADGE_BY_QUEUE[queue],
        "brief": brief,
        "summary_text": brief,
        "checks": items,
        "checks_summary": _checks_summary_text(items),
        "ai": ai,
        "auto_level": "L2" if queue == "auto" else None,
        "needs_human_ack": queue in {"decide", "confirm"},
    }


def risk_sort_key(risk: Any) -> int:
    return _RISK_RANK.get(str(risk or "").strip().lower(), 9)


def map_pending_to_queue(
    item: Any,
    *,
    portal_module: int | None = None,
) -> Optional[QueueRole]:
    """把流程中心待办映射到 ``decide|confirm|auto|done``；无 AI 态返回 ``None``。

    规则：
    1. 办结/已办模块 → ``done``
    2. summary 显式 ``queue`` → 直接用
    3. 有置信/风险等 AI 线索 → 按分流粗分
    4. **否则 ``None``（Agent 尚未接手，不进三档）**
    """
    if portal_module in (7, 8):  # 办结 / 已办
        return "done"

    summary = _summary_of(item)

    explicit = _pick(summary, "queue", "ai_queue", "role")
    if isinstance(explicit, str) and explicit in QUEUE_ROLES:
        return explicit  # type: ignore[return-value]

    status = str(
        _pick(summary, "status", "flow_status", "external_status") or ""
    ).lower()
    if status in {"done", "finished", "closed", "archived", "completed"}:
        return "done"

    conf_raw = _pick(summary, "conf", "confidence", "ai_conf")
    risk_raw = str(_pick(summary, "risk", "ai_risk") or "").lower()
    uncs = _pick(summary, "uncs", "uncertainties") or []
    has_changes = bool(_pick(summary, "changes", "proposed_changes"))
    needs_ack = bool(_pick(summary, "needs_human_ack", "needs_ack"))
    auto_level = str(_pick(summary, "auto_level", "autoLevel") or "").upper()
    node_role = str(_pick(summary, "node_role", "nodeRole") or "").lower()

    has_ai_state = any(
        [
            conf_raw is not None,
            risk_raw,
            uncs,
            has_changes,
            needs_ack,
            auto_level,
            _pick(summary, "ai_badge", "sug_action", "sug_text", "brief", "headline"),
        ]
    )
    if not has_ai_state:
        return None

    conf_num: Optional[float] = None
    if isinstance(conf_raw, (int, float)):
        conf_num = float(conf_raw)
    elif isinstance(conf_raw, str):
        lowered = conf_raw.strip().lower()
        if lowered in {"low", "l"}:
            conf_num = 0.3
        elif lowered in {"mid", "medium", "m"}:
            conf_num = 0.6
        elif lowered in {"high", "h"}:
            conf_num = 0.9
        else:
            try:
                conf_num = float(lowered)
            except ValueError:
                conf_num = None

    uncs_list = uncs if isinstance(uncs, list) else []
    if (conf_num is not None and conf_num < 0.55) or uncs_list or risk_raw == "red":
        return "decide"
    if has_changes or needs_ack:
        return "confirm"
    if auto_level in {"L1", "L2"} or node_role == "approve":
        return "auto"
    return "confirm"


def case_id_for_request(request_id: str) -> str:
    rid = (request_id or "").strip()
    if not rid:
        return "case_unknown"
    if rid.startswith("case_"):
        return rid
    return f"case_{rid}"


def request_id_from_case_id(case_id: str) -> str:
    cid = (case_id or "").strip()
    if cid.startswith("case_"):
        return cid[len("case_") :]
    return cid
