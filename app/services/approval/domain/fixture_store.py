"""智能审批内存 fixture（S1 stub）。

无 weaver 环境时可独立支撑 inbox / case / submit / runs / writebacks / sample。
测试通过 ``reset_fixture_store_for_tests`` 复位。不调用 Mozi HTTP。
"""

from __future__ import annotations

import itertools
import threading
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Optional

from app.services.approval.domain.errors import ApprovalDomainError
from app.services.approval.domain.models import QUEUE_ROLES, QueueRole

_lock = threading.RLock()
_run_seq = itertools.count(1)
_wb_seq = itertools.count(1)
_sample_seq = itertools.count(1)

_cases: dict[str, dict[str, Any]] = {}
_runs: dict[str, dict[str, Any]] = {}
_writebacks: dict[str, dict[str, Any]] = {}
_samples: list[dict[str, Any]] = []
_timelines: dict[str, list[dict[str, Any]]] = {}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _seed() -> dict[str, dict[str, Any]]:
    arrived = "2026-11-25T06:20:00Z"
    return {
        "case_bx_11842": {
            "case_id": "case_bx_11842",
            "queue": "decide",
            "badge": "需决策",
            "title": "客户招待费报销",
            "applicant_name": "王磊",
            "summary": "¥3,280.00 · 招待",
            "arrived_at": arrived,
            "handler_name": "演示审核员",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "11842",
                "workflow_name": "费用报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "pending",
                "open_in_weaver_url": None,
            },
            "snapshot": {
                "snapshot_id": "snap_11842",
                "fetched_at": arrived,
                "fields": [{"key": "amount", "value": "3280.00"}],
                "attachments": [],
            },
            "ai": {
                "sug_text": "建议核对发票抬头",
                "sug_action": "approve",
                "risk": "yellow",
                "conf": 0.71,
                "uncs": [
                    {"id": "u1", "text": "发票抬头与合同主体不一致", "acked": False},
                ],
                "findings": [],
                "changes": [],
            },
            "state": "decide_ready",
            "submit_lock": None,
            "submit_result": None,
            "pending_writeback_id": None,
        },
        "case_bx_11850": {
            "case_id": "case_bx_11850",
            "queue": "confirm",
            "badge": "待确认",
            "title": "差旅费待确认",
            "applicant_name": "李倩",
            "summary": "¥1,860.00",
            "arrived_at": arrived,
            "handler_name": "演示审核员",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "11850",
                "workflow_name": "差旅报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "pending",
                "open_in_weaver_url": None,
            },
            "snapshot": {
                "snapshot_id": "snap_11850",
                "fetched_at": arrived,
                "fields": [{"key": "amount", "value": "1860.00"}],
                "attachments": [],
            },
            "ai": {
                "sug_text": "建议通过",
                "sug_action": "approve",
                "risk": "green",
                "conf": 0.93,
                "uncs": [],
                "findings": [],
                "changes": [],
            },
            "state": "confirm_ready",
            "submit_lock": None,
            "submit_result": None,
            "pending_writeback_id": None,
        },
        "case_bx_11861": {
            "case_id": "case_bx_11861",
            "queue": "auto",
            "badge": "已自动",
            "title": "办公用品采购",
            "applicant_name": "赵敏",
            "summary": "¥420.00",
            "arrived_at": arrived,
            "handler_name": "岗位数字员工",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "11861",
                "workflow_name": "采购申请",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "auto_done",
                "open_in_weaver_url": None,
            },
            "snapshot": {
                "snapshot_id": "snap_11861",
                "fetched_at": arrived,
                "fields": [],
                "attachments": [],
            },
            "ai": {
                "sug_text": "L1 已自动处理",
                "sug_action": "approve",
                "risk": "green",
                "conf": 0.97,
                "uncs": [],
                "auto_level": "L1",
                "findings": [],
                "changes": [],
            },
            "state": "auto_replay",
            "submit_lock": None,
            "submit_result": None,
            "pending_writeback_id": None,
        },
        "case_bx_done_01": {
            "case_id": "case_bx_done_01",
            "queue": "done",
            "badge": "已处理",
            "title": "培训费报销",
            "applicant_name": "周杰",
            "summary": "¥1,200.00",
            "arrived_at": arrived,
            "handler_name": "演示审核员",
            "post_key": "dept_approve",
            "external": {
                "system": "fixture",
                "request_id": "11900",
                "workflow_name": "费用报销",
                "node_name": "部门审批",
                "node_role": "approve",
                "status": "submitted",
                "open_in_weaver_url": None,
            },
            "snapshot": {
                "snapshot_id": "snap_11900",
                "fetched_at": arrived,
                "fields": [],
                "attachments": [],
            },
            "ai": None,
            "state": "done",
            "submit_lock": "case_bx_done_01:node:user:submit:v1",
            "submit_result": {
                "ok": True,
                "external_status": "submitted",
                "message": "已提交",
                "idempotency_key": "case_bx_done_01:node:user:submit:v1",
            },
            "pending_writeback_id": None,
        },
    }


def _seed_timelines() -> dict[str, list[dict[str, Any]]]:
    return {
        "case_bx_11842": [
            {
                "at": "2026-11-25T06:20:00Z",
                "actor": "system",
                "action": "opened",
                "message": "进入待办",
            },
            {
                "at": "2026-11-25T06:21:00Z",
                "actor": "agent",
                "action": "reviewed",
                "message": "预审完成",
            },
        ],
        "case_bx_11850": [
            {
                "at": "2026-11-25T06:20:00Z",
                "actor": "system",
                "action": "opened",
                "message": "进入待确认",
            }
        ],
        "case_bx_11861": [
            {
                "at": "2026-11-25T06:20:00Z",
                "actor": "agent",
                "action": "auto",
                "message": "L1 自动处理",
            }
        ],
    }


def reset_fixture_store_for_tests() -> None:
    global _run_seq, _wb_seq, _sample_seq, _cases, _runs, _writebacks, _samples, _timelines
    with _lock:
        _run_seq = itertools.count(1)
        _wb_seq = itertools.count(1)
        _sample_seq = itertools.count(1)
        _cases = _seed()
        _runs = {}
        _writebacks = {}
        _samples = []
        _timelines = _seed_timelines()


# 模块加载即播种，便于非测试路径直用
reset_fixture_store_for_tests()


def _require_case(case_id: str) -> dict[str, Any]:
    case = _cases.get(case_id)
    if case is None:
        raise ApprovalDomainError(
            "case_not_found",
            f"案卷不存在或无权访问: {case_id}",
            http_status=404,
        )
    return case


def _public_case(case: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(case)
    out["source"] = "fixture"
    out.pop("submit_lock", None)
    out.pop("submit_result", None)
    out.pop("pending_writeback_id", None)
    return out


def list_inbox(
    *,
    role: str = "decide",
    q: str = "",
    cursor: Optional[str] = None,
    limit: int = 20,
) -> dict[str, Any]:
    del cursor
    role_key: QueueRole
    if role not in QUEUE_ROLES:
        raise ApprovalDomainError(
            "invalid_role",
            f"role 须为 {list(QUEUE_ROLES)}",
            http_status=422,
        )
    role_key = role  # type: ignore[assignment]
    needle = (q or "").strip().lower()
    limit = max(1, min(int(limit or 20), 100))
    with _lock:
        items = []
        for case in _cases.values():
            if case.get("queue") != role_key:
                continue
            blob = f"{case.get('title','')} {case.get('summary','')} {case.get('applicant_name','')}".lower()
            if needle and needle not in blob:
                continue
            items.append(
                {
                    "case_id": case["case_id"],
                    "queue": case["queue"],
                    "badge": case.get("badge"),
                    "title": case.get("title"),
                    "applicant_name": case.get("applicant_name"),
                    "summary": case.get("summary"),
                    "arrived_at": case.get("arrived_at"),
                    "handler_name": case.get("handler_name"),
                    "post_key": case.get("post_key"),
                    "node_name": (case.get("external") or {}).get("node_name"),
                    "node_role": (case.get("external") or {}).get("node_role"),
                    "ai_badge": case.get("badge"),
                }
            )
    items.sort(key=lambda row: row.get("arrived_at") or "", reverse=True)
    return {
        "source": "fixture",
        "items": items[:limit],
        "next_cursor": None,
        "total": len(items),
        "role": role_key,
    }


def get_stats() -> dict[str, Any]:
    with _lock:
        counts = {role: 0 for role in QUEUE_ROLES}
        for case in _cases.values():
            q = case.get("queue")
            if q in counts:
                counts[q] += 1
    return {
        "source": "fixture",
        "decide": counts["decide"],
        "confirm": counts["confirm"],
        "auto": counts["auto"],
        "done": counts["done"],
        "today": dict(counts),
    }


def get_post_me(*, user_id: int | str = 0, user_name: str = "") -> dict[str, Any]:
    stats = get_stats()
    return {
        "source": "fixture",
        "post_key": "finance_review",
        "post_name": "财务审核岗",
        "agent_id": "agt_finance_review_stub",
        "handler": {"user_id": user_id, "user_name": user_name},
        "today": stats["today"],
        "radius": {"enabled": True, "max_amount": 5000, "auto_level": "L1"},
        "trust_trend_7d": [0.8, 0.82, 0.85, 0.84, 0.86, 0.88, 0.9],
        "circuit": {"open": False, "reason": None},
    }


def get_case(case_id: str) -> dict[str, Any]:
    with _lock:
        return _public_case(_require_case(case_id))


def refresh_snapshot(case_id: str) -> dict[str, Any]:
    with _lock:
        case = _require_case(case_id)
        snap = dict(case.get("snapshot") or {})
        snap["fetched_at"] = _now()
        case["snapshot"] = snap
        return _public_case(case)


def get_timeline(case_id: str) -> dict[str, Any]:
    with _lock:
        _require_case(case_id)
        items = deepcopy(_timelines.get(case_id) or [])
    return {"source": "fixture", "items": items}


def submit_case(
    case_id: str,
    *,
    action: str,
    comment: str = "",
    idempotency_key: Optional[str] = None,
    operator: str = "",
) -> dict[str, Any]:
    del operator
    action_key = (action or "").strip().lower()
    if action_key not in {"approve", "reject", "return"}:
        raise ApprovalDomainError(
            "invalid_submit_action",
            "action 须为 approve/reject/return",
            http_status=422,
        )
    with _lock:
        case = _require_case(case_id)
        key = (idempotency_key or "").strip() or f"{case_id}:node:user:{action_key}:v1"
        existing = case.get("submit_lock")
        if existing:
            if existing == key and case.get("submit_result"):
                return deepcopy(case["submit_result"])
            raise ApprovalDomainError(
                "weaver_submit_conflict",
                "提交并发或幂等冲突",
                http_status=409,
            )
        result = {
            "ok": True,
            "external_status": "submitted",
            "message": "已提交（fixture）",
            "action": action_key,
            "comment": comment or "",
            "idempotency_key": key,
            "case_id": case_id,
        }
        case["submit_lock"] = key
        case["submit_result"] = result
        case["queue"] = "done"
        case["badge"] = "已处理"
        case["state"] = "done"
        ext = dict(case.get("external") or {})
        ext["status"] = "submitted"
        case["external"] = ext
        return deepcopy(result)


def manual_case(case_id: str, *, reason: str = "", operator: str = "") -> dict[str, Any]:
    del operator
    with _lock:
        case = _require_case(case_id)
        case["queue"] = "decide"
        case["badge"] = "需决策"
        case["state"] = "manual"
        _timelines.setdefault(case_id, []).append(
            {
                "at": _now(),
                "actor": "user",
                "action": "manual",
                "message": reason or "转人工",
            }
        )
    return {"ok": True, "case_id": case_id, "queue": "decide", "reason": reason or ""}


def adopt_case(
    case_id: str,
    *,
    mode: str = "adopt",
    action: str = "approve",
    comment: str = "",
    changes: Optional[list[dict[str, Any]]] = None,
    uncs_acked: Optional[list[str]] = None,
    idempotency_key: Optional[str] = None,
    operator: str = "",
) -> dict[str, Any]:
    with _lock:
        case = _require_case(case_id)
        ai = case.get("ai") or {}
        pending = [u for u in (ai.get("uncs") or []) if not u.get("acked")]
        acked = set(uncs_acked or [])
        missing = [u.get("id") for u in pending if u.get("id") not in acked]
        if missing:
            raise ApprovalDomainError(
                "uncs_unconfirmed",
                f"不确定点未确认: {', '.join(str(x) for x in missing)}",
                http_status=409,
            )
        for u in ai.get("uncs") or []:
            if u.get("id") in acked:
                u["acked"] = True
    writeback = None
    if changes:
        writeback = start_writeback(case_id, changes=changes, note="adopt")
    submit = submit_case(
        case_id,
        action=action,
        comment=comment,
        idempotency_key=idempotency_key,
        operator=operator,
    )
    return {
        "ok": True,
        "mode": mode or "adopt",
        "adopt_status": "submitted",
        "writeback": writeback,
        "submit": submit,
    }


def start_review_run(case_id: str, *, force: bool = False) -> dict[str, Any]:
    del force
    with _lock:
        _require_case(case_id)
        run_id = f"rr_{next(_run_seq):02d}"
        record = {
            "run_id": run_id,
            "case_id": case_id,
            "status": "pending",
            "created_at": _now(),
            "review_content": None,
        }
        _runs[run_id] = record
        return {"run_id": run_id, "status": "pending", "case_id": case_id}


def get_review_run(case_id: str, run_id: str) -> dict[str, Any]:
    with _lock:
        _require_case(case_id)
        run = _runs.get(run_id)
        if run is None or run.get("case_id") != case_id:
            raise ApprovalDomainError("run_not_found", "预审 run 不存在", http_status=404)
        return deepcopy(run)


def start_writeback(
    case_id: str,
    *,
    changes: Optional[list[dict[str, Any]]] = None,
    note: str = "",
) -> dict[str, Any]:
    with _lock:
        case = _require_case(case_id)
        pending = case.get("pending_writeback_id")
        if pending and _writebacks.get(pending, {}).get("status") in {"pending", "running"}:
            raise ApprovalDomainError(
                "writeback_running",
                "写入在途，请稍后重试",
                http_status=409,
            )
        wb_id = f"wb_{next(_wb_seq):02d}"
        record = {
            "writeback_id": wb_id,
            "case_id": case_id,
            "status": "pending",
            "note": note or "",
            "changes": list(changes or []),
            "created_at": _now(),
            "message": None,
            "verified_fields": None,
        }
        _writebacks[wb_id] = record
        case["pending_writeback_id"] = wb_id
        return {"writeback_id": wb_id, "status": "pending"}


def get_writeback(case_id: str, writeback_id: str) -> dict[str, Any]:
    with _lock:
        _require_case(case_id)
        wb = _writebacks.get(writeback_id)
        if wb is None or wb.get("case_id") != case_id:
            raise ApprovalDomainError(
                "writeback_not_found",
                "写入任务不存在",
                http_status=404,
            )
        return deepcopy(wb)


def sample_case(
    case_id: str,
    *,
    verdict: str,
    note: str = "",
    recall_same_type: bool = False,
) -> dict[str, Any]:
    verdict_key = (verdict or "").strip().lower()
    if verdict_key not in {"ok", "doubt", "bad"}:
        raise ApprovalDomainError(
            "invalid_sample_verdict",
            "verdict 须为 ok/doubt/bad",
            http_status=422,
        )
    with _lock:
        _require_case(case_id)
        sample_id = f"sp_{next(_sample_seq):02d}"
        record = {
            "sample_id": sample_id,
            "case_id": case_id,
            "verdict": verdict_key,
            "note": note or "",
            "recall_same_type": bool(recall_same_type),
            "status": "pending",
            "created_at": _now(),
        }
        _samples.append(record)
        return {
            "sample_id": sample_id,
            "status": "pending",
            "verdict": verdict_key,
            "case_id": case_id,
        }
