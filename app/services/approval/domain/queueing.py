"""V2 四队列分流：Agent 先接手后再入档；无 AI 态不进「需你决策」。"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from app.services.approval.domain.models import QUEUE_ROLES, QueueRole

# 第一期只做出差申请 Agent（workflowId=63）
TRAVEL_WORKFLOW_IDS = frozenset({"63"})
TRAVEL_NAME_MARKERS = ("出差",)

BADGE_BY_QUEUE: dict[str, str] = {
    "decide": "需你决策",
    "confirm": "待你确认",
    "auto": "AI 已自动处理",
    "done": "已处理",
}

_RISK_RANK = {"red": 0, "yellow": 1, "green": 2}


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


def _has_hard_fail_checks(card: Mapping[str, Any]) -> bool:
    checks = card.get("checks")
    if not isinstance(checks, list):
        return False
    hard_ids = {
        "form_is_travel",
        "prior_reject",
        "purpose_present",
        "itinerary_present",
        "project_meta",
        "reject_addressed",
    }
    for item in checks:
        if not isinstance(item, dict):
            continue
        if str(item.get("result") or "") != "fail":
            continue
        if str(item.get("id") or "") in hard_ids:
            return True
    return False


def map_travel_card_to_queue(card: Mapping[str, Any]) -> QueueRole:
    """出差结论卡 → 三档（与检查清单汇总对齐）。

    hard fail / challenge / reject_suggest / red → decide；
    仅 soft warn（pass+yellow）→ confirm；
    全绿 → auto。confidence 不单独改队列。
    """
    risk = str(card.get("risk") or "").strip().lower()
    decision = str(card.get("decision") or "").strip().lower()

    if (
        decision in {"challenge", "reject_suggest"}
        or risk == "red"
        or _has_hard_fail_checks(card)
    ):
        return "decide"
    if decision == "pass" and risk == "green":
        return "auto"
    if decision == "pass" and risk == "yellow":
        return "confirm"
    # 兼容旧卡：无 risk 时按 decision
    if decision == "pass":
        return "confirm"
    return "decide"


_CHECK_RESULT_LABEL = {
    "pass": "通过",
    "ok": "通过",
    "warn": "提示",
    "fail": "未通过",
    "skip": "跳过",
    "info": "跳过",
}


def travel_card_ai_for_ui(card: Mapping[str, Any]) -> dict[str, Any]:
    """结论卡 → picc ``ai.boundary`` / summary 可用结构。"""
    from app.services.approval.travel_review import CHECK_TITLES

    checks = card.get("checks") if isinstance(card.get("checks"), list) else []
    boundary: list[dict[str, str]] = []
    for item in checks:
        if not isinstance(item, dict):
            continue
        result = str(item.get("result") or "").strip().lower()
        if result == "skip":
            continue
        cid = str(item.get("id") or "").strip()
        title = str(item.get("title") or CHECK_TITLES.get(cid) or cid or "检查项")
        engine = str(item.get("engine") or "").strip()
        note = str(item.get("note") or "").strip()
        detail_parts = [p for p in (f"判定:{engine}" if engine else "", note) if p]
        boundary.append(
            {
                "item": title,
                "result": _CHECK_RESULT_LABEL.get(result, result or "—"),
                "detail": " · ".join(detail_parts),
            }
        )
    risk = str(card.get("risk") or "").strip().lower()
    conf_raw = str(card.get("confidence") or card.get("conf") or "").strip().lower()
    conf = {"medium": "mid", "mid": "mid", "high": "high", "low": "low"}.get(
        conf_raw, conf_raw or None
    )
    return {
        "summary": str(card.get("headline") or "").strip(),
        "risk": risk or None,
        "conf": conf,
        "risk_text": {"red": "高风险", "yellow": "中风险", "green": "低风险"}.get(
            risk, ""
        ),
        "conf_text": {"high": "高", "mid": "中", "medium": "中", "low": "低"}.get(
            conf_raw or (conf or ""), ""
        ),
        "boundary": boundary,
        "pref": str(card.get("suggested_comment") or "").strip(),
        "findings": [],
        "changes": [],
        "uncs": [],
        "basis": [],
    }


def travel_card_list_fields(card: Mapping[str, Any]) -> dict[str, Any]:
    """把结论卡摊成 inbox summary / CaseSummary 可用字段。"""
    from app.services.approval.travel_review import checks_summary_text

    queue = map_travel_card_to_queue(card)
    risk = str(card.get("risk") or "").strip().lower() or None
    conf_raw = str(card.get("confidence") or card.get("conf") or "").strip().lower()
    conf = {"medium": "mid", "mid": "mid", "high": "high", "low": "low"}.get(
        conf_raw, conf_raw or None
    )
    action = str(card.get("suggested_action") or "").strip()
    action_label = {
        "approve": "建议批准",
        "reject": "建议驳回",
        "return": "建议退回",
    }.get(action, action)
    headline = str(card.get("headline") or "").strip()
    checks = card.get("checks") if isinstance(card.get("checks"), list) else []
    ai = travel_card_ai_for_ui(card)
    return {
        "queue": queue,
        "risk": risk,
        "conf": conf,
        "confidence": conf_raw or conf,
        "sug_text": action_label,
        "suggestion": action_label,
        "ai_badge": BADGE_BY_QUEUE[queue],
        "badge": BADGE_BY_QUEUE[queue],
        "brief": headline,
        "summary_text": headline,
        "checks": checks,
        "checks_summary": checks_summary_text(checks),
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
