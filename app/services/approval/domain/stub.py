"""智能审批内存 stub（``source: fixture``）。

weaver / OIDC 未接线时供 picc 联调；与 ``test_domain_stub`` / API 契约对齐。
真实 weaver 编排见同包 ``service.SmartApprovalDomainService``。
"""

from __future__ import annotations

import copy
import itertools
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.services.approval.errors import (
    CASE_NOT_FOUND,
    INVALID_ROLE,
    INVALID_VERDICT,
    RUN_NOT_FOUND,
    UNCS_UNCONFIRMED,
    WEAVER_SUBMIT_CONFLICT,
    WRITEBACK_NOT_FOUND,
    ApprovalDomainError,
)

INBOX_ROLES = frozenset({"decide", "confirm", "auto", "done"})


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _seed_cases() -> Dict[str, Dict[str, Any]]:
    now = _utcnow()
    return {
        "case_bx_11842": {
            "case_id": "case_bx_11842",
            "queue": "decide",
            "badge": "需你决策",
            "title": "客户招待费报销",
            "applicant_name": "王磊",
            "summary": "王磊报销客户招待费 ¥3,280.00",
            "arrived_at": "2026-11-25T06:20:00Z",
            "handler_name": "张敏",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "11842",
                "workflow_name": "费用报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "pending",
            },
            "snapshot": {
                "snapshot_id": "snap_11842",
                "fetched_at": now,
                "fields": [
                    {"key": "amount", "label": "报销金额", "value": "3280.00"},
                    {"key": "vendor", "label": "商户", "value": "某某餐饮"},
                ],
                "attachments": [
                    {
                        "id": "att_1",
                        "att_id": "att_1",
                        "name": "发票.pdf",
                        "mime": "application/pdf",
                    }
                ],
            },
            "ai": {
                "sug_text": "修正后写入",
                "sug_action": "revise_write",
                "summary": "金额与发票不一致",
                "risk": "yellow",
                "conf": "low",
                "findings": [],
                "changes": [
                    {
                        "field_key": "amount",
                        "old_value": "3280.00",
                        "new_value": "3250.00",
                        "source": "ocr_accepted",
                    }
                ],
                "uncs": [],
                "basis": [],
                "pref": "",
            },
            "timeline": [
                {"at": "2026-11-25T06:20:00Z", "kind": "arrived", "message": "进入待办"},
            ],
        },
        "case_bx_confirm": {
            "case_id": "case_bx_confirm",
            "queue": "confirm",
            "badge": "待你确认",
            "title": "市内交通费报销",
            "applicant_name": "周倩",
            "summary": "市内交通费 ¥86.00",
            "arrived_at": "2026-11-25T05:10:00Z",
            "handler_name": "张敏",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "confirm1",
                "workflow_name": "费用报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "pending",
            },
            "snapshot": {
                "snapshot_id": "snap_confirm",
                "fetched_at": now,
                "fields": [{"key": "amount", "label": "报销金额", "value": "86.00"}],
                "attachments": [],
            },
            "ai": {
                "sug_text": "采纳并提交",
                "sug_action": "adopt_submit",
                "summary": "票面一致",
                "risk": "green",
                "conf": "high",
                "findings": [],
                "changes": [],
                "uncs": [],
                "basis": [],
                "pref": "",
            },
            "timeline": [],
        },
        "case_bx_auto": {
            "case_id": "case_bx_auto",
            "queue": "auto",
            "badge": "AI 已自动处理",
            "title": "手机话费报销",
            "applicant_name": "陈凯",
            "summary": "手机话费 ¥128.00；L1 已自动处理",
            "arrived_at": "2026-11-25T03:02:00Z",
            "handler_name": "张敏",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "auto1",
                "workflow_name": "费用报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "auto_done",
            },
            "snapshot": {
                "snapshot_id": "snap_auto",
                "fetched_at": now,
                "fields": [{"key": "amount", "label": "报销金额", "value": "128.00"}],
                "attachments": [],
            },
            "ai": {
                "sug_text": "抽查归档",
                "sug_action": "sample",
                "summary": "L1 自动",
                "risk": "green",
                "conf": "high",
                "findings": [],
                "changes": [],
                "uncs": [],
                "basis": [],
                "pref": "",
                "auto_level": "L1",
            },
            "timeline": [],
        },
        "case_bx_done": {
            "case_id": "case_bx_done",
            "queue": "done",
            "badge": "已处理",
            "title": "差旅住宿费报销",
            "applicant_name": "刘洋",
            "summary": "已人工采纳并提交",
            "arrived_at": "2026-11-24T08:40:00Z",
            "handler_name": "张敏",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "done1",
                "workflow_name": "费用报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "submitted",
            },
            "snapshot": {
                "snapshot_id": "snap_done",
                "fetched_at": now,
                "fields": [{"key": "amount", "label": "报销金额", "value": "680.00"}],
                "attachments": [],
            },
            "ai": {
                "sug_text": "—",
                "sug_action": None,
                "summary": "已提交",
                "risk": "green",
                "conf": "mid",
                "findings": [],
                "changes": [],
                "uncs": [],
                "basis": [],
                "pref": "",
            },
            "timeline": [],
        },
        "case_bx_uncs": {
            "case_id": "case_bx_uncs",
            "queue": "decide",
            "badge": "需你决策",
            "title": "不确定点样例单",
            "applicant_name": "测试",
            "summary": "含未确认不确定点",
            "arrived_at": "2026-11-25T07:00:00Z",
            "handler_name": "张敏",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "uncs1",
                "workflow_name": "费用报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "pending",
            },
            "snapshot": {
                "snapshot_id": "snap_uncs",
                "fetched_at": now,
                "fields": [],
                "attachments": [],
            },
            "ai": {
                "sug_text": "确认后采纳",
                "sug_action": "adopt_submit",
                "summary": "有不确定点",
                "risk": "yellow",
                "conf": "low",
                "findings": [],
                "changes": [],
                "uncs": [
                    {"id": "u1", "text": "不确定点一", "hint": ""},
                    {"id": "u2", "text": "不确定点二", "hint": ""},
                ],
                "basis": [],
                "pref": "",
            },
            "timeline": [],
        },
        "case_bx_conflict": {
            "case_id": "case_bx_conflict",
            "queue": "confirm",
            "badge": "待你确认",
            "title": "提交冲突样例单",
            "applicant_name": "冲突",
            "summary": "用于幂等/冲突测试",
            "arrived_at": "2026-11-25T07:30:00Z",
            "handler_name": "张敏",
            "post_key": "finance_review",
            "external": {
                "system": "fixture",
                "request_id": "conflict1",
                "workflow_name": "费用报销",
                "node_name": "财务审核",
                "node_role": "review",
                "status": "pending",
            },
            "snapshot": {
                "snapshot_id": "snap_conflict",
                "fetched_at": now,
                "fields": [],
                "attachments": [],
            },
            "ai": {
                "sug_text": "提交",
                "sug_action": "approve",
                "summary": "",
                "risk": "green",
                "conf": "high",
                "findings": [],
                "changes": [],
                "uncs": [],
                "basis": [],
                "pref": "",
            },
            "timeline": [],
            "_submitted": False,
        },
    }


class ApprovalDomainService:
    """进程内 fixture 领域服务。"""

    def __init__(self) -> None:
        self._cases = _seed_cases()
        self._runs: Dict[str, Dict[str, Any]] = {}
        self._writebacks: Dict[str, Dict[str, Any]] = {}
        self._samples: Dict[str, Dict[str, Any]] = {}
        self._idempotency: Dict[str, Dict[str, Any]] = {}
        self._preferences: Dict[str, List[Dict[str, Any]]] = {}
        self._rule_suggestions: Dict[str, List[Dict[str, Any]]] = {}
        self._radius: Dict[str, Any] = {
            "max_amount": 200,
            "expense_types": ["市内交通费", "手机话费"],
            "auto_level": "L1",
            "conf_threshold": 0.85,
        }
        self._run_seq = itertools.count(1)
        self._wb_seq = itertools.count(1)
        self._sample_seq = itertools.count(1)
        self._pref_seq = itertools.count(1)
        self._rule_seq = itertools.count(1)
        self._recall_seq = itertools.count(1)

    def _require(self, case_id: str) -> Dict[str, Any]:
        case = self._cases.get(case_id)
        if case is None:
            raise ApprovalDomainError(
                CASE_NOT_FOUND,
                "案卷不存在或无权查看",
                http_status=404,
            )
        return case

    def list_inbox(
        self,
        *,
        role: str = "decide",
        q: str = "",
        cursor: Optional[str] = None,
        limit: int = 20,
    ) -> Dict[str, Any]:
        if role not in INBOX_ROLES:
            raise ApprovalDomainError(
                INVALID_ROLE,
                f"role 须为 decide|confirm|auto|done，收到 {role!r}",
                http_status=422,
            )
        limit = max(1, min(int(limit or 20), 100))
        needle = (q or "").strip().lower()
        items = []
        for c in self._cases.values():
            if c.get("queue") != role:
                continue
            if needle and needle not in (
                f"{c.get('title','')} {c.get('summary','')} {c.get('applicant_name','')}"
            ).lower():
                continue
            items.append(
                {
                    "case_id": c["case_id"],
                    "queue": c["queue"],
                    "title": c["title"],
                    "applicant_name": c["applicant_name"],
                    "summary": c["summary"],
                    "arrived_at": c["arrived_at"],
                    "ai_badge": c.get("badge"),
                    "badge": c.get("badge"),
                    "node_name": (c.get("external") or {}).get("node_name"),
                    "handler_name": c.get("handler_name"),
                    "risk": (c.get("ai") or {}).get("risk"),
                    "conf": (c.get("ai") or {}).get("conf"),
                    "sug_text": (c.get("ai") or {}).get("sug_text"),
                    "source": "fixture",
                }
            )
        offset = 0
        if cursor:
            try:
                offset = max(0, int(cursor))
            except ValueError:
                offset = 0
        page = items[offset : offset + limit]
        next_cursor = str(offset + limit) if offset + limit < len(items) else None
        return {
            "items": page,
            "next_cursor": next_cursor,
            "role": role,
            "total": len(items),
            "source": "fixture",
        }

    def get_stats(self) -> Dict[str, Any]:
        counts = {k: 0 for k in ("decide", "confirm", "auto", "done")}
        for c in self._cases.values():
            q = c.get("queue")
            if q in counts:
                counts[q] += 1
        todo = counts["decide"] + counts["confirm"]
        return {
            "today": {
                "todo": todo,
                "decide": counts["decide"],
                "confirm": counts["confirm"],
                "auto": counts["auto"],
                "done": counts["done"],
            },
            "source": "fixture",
        }

    def get_post_me(self, *, user_id: Any = None, user_name: str = "") -> Dict[str, Any]:
        stats = self.get_stats()
        return {
            "post_key": "finance_review",
            "post_name": "财务审核岗",
            "agent_id": None,
            "user_id": user_id,
            "user_name": user_name,
            "today": stats["today"],
            "radius": copy.deepcopy(self._radius),
            "trust_trend_7d": [0.82, 0.84, 0.85, 0.86, 0.88, 0.9, 0.91],
            "circuit": {"open": False, "reason": None},
            "source": "fixture",
        }

    def update_radius(
        self,
        *,
        max_amount: Optional[float] = None,
        expense_types: Optional[List[str]] = None,
        auto_level: Optional[str] = None,
        conf_threshold: Optional[float] = None,
        enabled: Optional[bool] = None,
    ) -> Dict[str, Any]:
        if max_amount is not None:
            self._radius["max_amount"] = max_amount
        if expense_types is not None:
            self._radius["expense_types"] = list(expense_types)
        if auto_level is not None:
            self._radius["auto_level"] = auto_level
        if conf_threshold is not None:
            self._radius["conf_threshold"] = conf_threshold
        if enabled is not None:
            self._radius["enabled"] = bool(enabled)
        return {
            "ok": True,
            "radius": copy.deepcopy(self._radius),
            "source": "fixture",
            "message": "已更新自动半径（fixture）",
        }

    def get_case(self, case_id: str) -> Dict[str, Any]:
        case = copy.deepcopy(self._require(case_id))
        case.pop("_submitted", None)
        case["source"] = "fixture"
        return case

    def refresh_snapshot(self, case_id: str) -> Dict[str, Any]:
        case = self._require(case_id)
        snap = case.setdefault("snapshot", {})
        snap["fetched_at"] = _utcnow()
        snap["snapshot_id"] = f"snap_{case_id}_{snap['fetched_at']}"
        case.setdefault("timeline", []).append(
            {
                "at": snap["fetched_at"],
                "kind": "refresh_snapshot",
                "message": "已刷新快照（fixture）",
            }
        )
        return self.get_case(case_id)

    def get_timeline(self, case_id: str) -> Dict[str, Any]:
        case = self._require(case_id)
        return {
            "case_id": case_id,
            "items": list(case.get("timeline") or []),
            "source": "fixture",
        }

    def start_review_run(self, case_id: str, *, force: bool = False) -> Dict[str, Any]:
        self._require(case_id)
        _ = force
        run_id = f"rr_{next(self._run_seq):02d}"
        rec = {
            "run_id": run_id,
            "case_id": case_id,
            "kind": "review",
            "status": "pending",
            "review_content": None,
        }
        self._runs[run_id] = rec
        return {"run_id": run_id, "status": "pending", "case_id": case_id}

    def get_review_run(self, case_id: str, run_id: str) -> Dict[str, Any]:
        self._require(case_id)
        rec = self._runs.get(run_id)
        if rec is None or rec.get("case_id") != case_id:
            raise ApprovalDomainError(RUN_NOT_FOUND, "预审 run 不存在", http_status=404)
        return {
            "run_id": rec["run_id"],
            "case_id": case_id,
            "status": rec["status"],
            "review_content": rec.get("review_content"),
        }

    def advance_review_run(self, run_id: str) -> Dict[str, Any]:
        rec = self._runs.get(run_id)
        if rec is None:
            raise ApprovalDomainError(RUN_NOT_FOUND, "预审 run 不存在", http_status=404)
        rec["status"] = "succeeded"
        rec["review_content"] = {
            "summary": "fixture 预审完成",
            "sug_action": "approve",
            "risk": "green",
            "conf": "high",
            "findings": [],
            "changes": [],
            "uncs": [],
        }
        return self.get_review_run(rec["case_id"], run_id)

    def start_approve_run(self, case_id: str, *, force: bool = False) -> Dict[str, Any]:
        self._require(case_id)
        _ = force
        run_id = f"ar_{next(self._run_seq):02d}"
        rec = {
            "run_id": run_id,
            "case_id": case_id,
            "kind": "approve",
            "status": "pending",
            "approve_content": None,
        }
        self._runs[run_id] = rec
        return {"run_id": run_id, "status": "pending", "case_id": case_id}

    def get_approve_run(self, case_id: str, run_id: str) -> Dict[str, Any]:
        self._require(case_id)
        rec = self._runs.get(run_id)
        if rec is None or rec.get("case_id") != case_id:
            raise ApprovalDomainError(RUN_NOT_FOUND, "审批建议 run 不存在", http_status=404)
        return {
            "run_id": rec["run_id"],
            "case_id": case_id,
            "status": rec["status"],
            "approve_content": rec.get("approve_content"),
        }

    def advance_approve_run(self, run_id: str) -> Dict[str, Any]:
        rec = self._runs.get(run_id)
        if rec is None:
            raise ApprovalDomainError(RUN_NOT_FOUND, "审批建议 run 不存在", http_status=404)
        rec["status"] = "succeeded"
        rec["approve_content"] = {
            "summary": "fixture 审批建议完成",
            "sug_action": "approve",
            "risk": "green",
            "conf": "high",
            "comment": "建议同意（fixture）",
        }
        return self.get_approve_run(rec["case_id"], run_id)

    def start_writeback(
        self,
        case_id: str,
        *,
        changes: Optional[List[Dict[str, Any]]] = None,
        note: str = "",
    ) -> Dict[str, Any]:
        self._require(case_id)
        wb_id = f"wb_{next(self._wb_seq):02d}"
        self._writebacks[wb_id] = {
            "writeback_id": wb_id,
            "case_id": case_id,
            "status": "pending",
            "changes": list(changes or []),
            "note": note,
        }
        return {"writeback_id": wb_id, "status": "pending"}

    def get_writeback(self, case_id: str, writeback_id: str) -> Dict[str, Any]:
        self._require(case_id)
        rec = self._writebacks.get(writeback_id)
        if rec is None or rec.get("case_id") != case_id:
            raise ApprovalDomainError(
                WRITEBACK_NOT_FOUND, "writeback 不存在", http_status=404
            )
        return {
            "writeback_id": rec["writeback_id"],
            "case_id": case_id,
            "status": rec["status"],
            "verified_fields": [],
            "message": "",
        }

    def submit(
        self,
        case_id: str,
        *,
        action: str = "approve",
        comment: str = "",
        idempotency_key: Optional[str] = None,
        operator: str = "",
    ) -> Dict[str, Any]:
        if action not in ("approve", "reject", "return"):
            raise ApprovalDomainError(
                "invalid_action",
                "action 须为 approve|reject|return",
                http_status=400,
            )
        if idempotency_key and idempotency_key in self._idempotency:
            return copy.deepcopy(self._idempotency[idempotency_key])

        case = self._require(case_id)
        if case.get("_submitted"):
            raise ApprovalDomainError(
                WEAVER_SUBMIT_CONFLICT,
                "该案卷已提交，幂等键不同视为冲突",
                http_status=409,
            )

        case["_submitted"] = True
        case["queue"] = "done"
        case["badge"] = "已处理"
        case["external"]["status"] = "submitted"
        at = _utcnow()
        case.setdefault("timeline", []).append(
            {
                "at": at,
                "kind": "submit",
                "message": f"{operator or 'user'} {action}: {comment or '（无备注）'}",
                "action": action,
            }
        )
        result = {
            "ok": True,
            "external_status": "submitted",
            "message": "已提交（fixture，未调泛微）",
            "case_id": case_id,
            "action": action,
            "source": "fixture",
        }
        if idempotency_key:
            self._idempotency[idempotency_key] = copy.deepcopy(result)
        return result

    def manual(
        self,
        case_id: str,
        *,
        reason: str = "",
        operator: str = "",
    ) -> Dict[str, Any]:
        case = self._require(case_id)
        case["queue"] = "decide"
        case["badge"] = "需你决策"
        case.setdefault("timeline", []).append(
            {
                "at": _utcnow(),
                "kind": "manual",
                "message": f"{operator or 'user'} 转人工: {reason or '（无原因）'}",
            }
        )
        return {
            "ok": True,
            "case_id": case_id,
            "queue": "decide",
            "message": "已转人工（fixture）",
            "source": "fixture",
        }

    def adopt(
        self,
        case_id: str,
        *,
        mode: str = "adopt",
        action: str = "approve",
        comment: str = "",
        changes: Optional[List[Dict[str, Any]]] = None,
        uncs_acked: Optional[List[str]] = None,
        idempotency_key: Optional[str] = None,
        operator: str = "",
    ) -> Dict[str, Any]:
        _ = mode
        if idempotency_key and idempotency_key in self._idempotency:
            return copy.deepcopy(self._idempotency[idempotency_key])

        case = self._require(case_id)
        uncs = list((case.get("ai") or {}).get("uncs") or [])
        acked = set(uncs_acked or [])
        pending = [u.get("id") or u.get("text") for u in uncs if (u.get("id") or u.get("text")) not in acked]
        if pending:
            raise ApprovalDomainError(
                UNCS_UNCONFIRMED,
                "仍有不确定点未确认，禁止一键采纳",
                http_status=409,
            )

        _ = changes
        submit_result = self.submit(
            case_id,
            action=action,
            comment=comment or "一键采纳",
            idempotency_key=None,
            operator=operator,
        )
        result = {
            "ok": True,
            "adopt_status": "orchestrated",
            "writeback_status": "skipped_fixture",
            "submit": submit_result,
            "case_id": case_id,
            "source": "fixture",
            "message": "已编排采纳（fixture）",
        }
        if idempotency_key:
            self._idempotency[idempotency_key] = copy.deepcopy(result)
        return result

    def sample(
        self,
        case_id: str,
        *,
        verdict: str,
        note: str = "",
        recall_same_type: bool = False,
    ) -> Dict[str, Any]:
        self._require(case_id)
        if verdict not in ("ok", "doubt", "bad"):
            raise ApprovalDomainError(
                INVALID_VERDICT,
                "verdict 须为 ok|doubt|bad",
                http_status=400,
            )
        sample_id = f"sp_{next(self._sample_seq):02d}"
        rec = {
            "sample_id": sample_id,
            "case_id": case_id,
            "status": "pending",
            "verdict": verdict,
            "note": note,
            "recall_same_type": recall_same_type,
        }
        self._samples[sample_id] = rec
        return {
            "sample_id": sample_id,
            "status": "pending",
            "verdict": verdict,
            "case_id": case_id,
        }

    def batch_adopt(
        self,
        case_ids: List[str],
        *,
        action: str = "approve",
        comment: str = "",
        operator: str = "",
    ) -> Dict[str, Any]:
        results: List[Dict[str, Any]] = []
        for cid in case_ids or []:
            try:
                results.append(
                    {
                        "case_id": cid,
                        "ok": True,
                        "result": self.adopt(
                            cid,
                            action=action,
                            comment=comment or "批量采纳",
                            operator=operator,
                        ),
                    }
                )
            except ApprovalDomainError as exc:
                results.append(
                    {
                        "case_id": cid,
                        "ok": False,
                        "code": exc.code,
                        "message": exc.message,
                    }
                )
        succeeded = sum(1 for r in results if r.get("ok"))
        return {
            "ok": succeeded == len(results) and bool(results),
            "succeeded": succeeded,
            "failed": len(results) - succeeded,
            "results": results,
            "source": "fixture",
            "message": f"批量采纳完成（成功 {succeeded}/{len(results)}）",
        }

    def batch_manual(
        self,
        case_ids: List[str],
        *,
        reason: str = "",
        operator: str = "",
    ) -> Dict[str, Any]:
        results: List[Dict[str, Any]] = []
        for cid in case_ids or []:
            try:
                results.append(
                    {
                        "case_id": cid,
                        "ok": True,
                        "result": self.manual(
                            cid, reason=reason or "批量转人工", operator=operator
                        ),
                    }
                )
            except ApprovalDomainError as exc:
                results.append(
                    {
                        "case_id": cid,
                        "ok": False,
                        "code": exc.code,
                        "message": exc.message,
                    }
                )
        succeeded = sum(1 for r in results if r.get("ok"))
        return {
            "ok": succeeded == len(results) and bool(results),
            "succeeded": succeeded,
            "failed": len(results) - succeeded,
            "results": results,
            "source": "fixture",
            "message": f"批量转人工完成（成功 {succeeded}/{len(results)}）",
        }

    def set_preferences(
        self,
        case_id: str,
        *,
        pref: str = "",
        note: str = "",
        operator: str = "",
    ) -> Dict[str, Any]:
        case = self._require(case_id)
        text = (pref or note or "").strip()
        ai = case.setdefault("ai", {})
        if text:
            ai["pref"] = text
        pref_id = f"pref_{next(self._pref_seq):02d}"
        rec = {
            "preference_id": pref_id,
            "case_id": case_id,
            "pref": text,
            "note": note or "",
            "operator": operator or "",
            "at": _utcnow(),
        }
        self._preferences.setdefault(case_id, []).append(rec)
        case.setdefault("timeline", []).append(
            {
                "at": rec["at"],
                "kind": "preference",
                "message": f"{operator or 'user'} 偏好反馈: {text or '（空）'}",
            }
        )
        return {
            "ok": True,
            "preference_id": pref_id,
            "case_id": case_id,
            "pref": text,
            "source": "fixture",
            "message": "已记录偏好（fixture）",
        }

    def recall(
        self,
        case_id: str,
        *,
        note: str = "",
        scope: str = "same_type",
        operator: str = "",
    ) -> Dict[str, Any]:
        case = self._require(case_id)
        post_key = case.get("post_key")
        recalled: List[str] = []
        for other in self._cases.values():
            if other.get("case_id") == case_id:
                continue
            if scope == "same_type" and other.get("post_key") != post_key:
                continue
            if other.get("queue") in ("auto", "confirm", "done"):
                other["queue"] = "decide"
                other["badge"] = "需你决策"
                other.setdefault("timeline", []).append(
                    {
                        "at": _utcnow(),
                        "kind": "recall",
                        "message": f"因 {case_id} 召回同类重审",
                    }
                )
                recalled.append(other["case_id"])
        recall_id = f"rc_{next(self._recall_seq):02d}"
        case.setdefault("timeline", []).append(
            {
                "at": _utcnow(),
                "kind": "recall",
                "message": f"{operator or 'user'} 召回同类: {note or '（无备注）'} → {len(recalled)} 单",
            }
        )
        return {
            "ok": True,
            "recall_id": recall_id,
            "case_id": case_id,
            "scope": scope or "same_type",
            "recalled_case_ids": recalled,
            "count": len(recalled),
            "note": note or "",
            "source": "fixture",
            "message": f"已召回 {len(recalled)} 张同类单（fixture）",
        }

    def rule_suggestions(
        self,
        case_id: str,
        *,
        suggestion: str = "",
        kind: str = "radius",
        note: str = "",
        operator: str = "",
    ) -> Dict[str, Any]:
        self._require(case_id)
        text = (suggestion or note or "").strip() or "调整自动半径/阈值建议"
        sug_id = f"rs_{next(self._rule_seq):02d}"
        rec = {
            "suggestion_id": sug_id,
            "case_id": case_id,
            "kind": kind or "radius",
            "suggestion": text,
            "status": "pending_review",
            "operator": operator or "",
            "at": _utcnow(),
        }
        self._rule_suggestions.setdefault(case_id, []).append(rec)
        case = self._cases[case_id]
        case.setdefault("timeline", []).append(
            {
                "at": rec["at"],
                "kind": "rule_suggestion",
                "message": f"{operator or 'user'} 提交规则建议: {text}",
            }
        )
        return {
            "ok": True,
            "suggestion_id": sug_id,
            "case_id": case_id,
            "kind": rec["kind"],
            "suggestion": text,
            "status": "pending_review",
            "source": "fixture",
            "message": "已生成规则/阈值调整建议（fixture）",
        }

    def get_attachment(self, case_id: str, att_id: str) -> Dict[str, Any]:
        case = self._require(case_id)
        snap = case.get("snapshot") or {}
        attachments = list(snap.get("attachments") or [])
        found: Optional[Dict[str, Any]] = None
        for att in attachments:
            aid = str(att.get("id") or att.get("att_id") or "")
            if aid == att_id:
                found = att
                break
        if found is None:
            raise ApprovalDomainError(
                "attachment_not_found",
                f"附件不存在: {att_id}",
                http_status=404,
            )
        return {
            "case_id": case_id,
            "att_id": att_id,
            "name": found.get("name") or att_id,
            "mime": found.get("mime") or "application/octet-stream",
            "bytes_available": False,
            "url": None,
            "source": "fixture",
            "message": "附件元数据（fixture；字节流尚未代理）",
            "code": "attachment_bytes_unavailable",
        }

    def open_authorized(self, case_id: str) -> Dict[str, Any]:
        case = self._require(case_id)
        ext = case.get("external") or {}
        existing = ext.get("open_in_weaver_url")
        request_id = ext.get("request_id") or case_id
        url = (
            existing
            or f"https://weaver.example.invalid/workflow/request/ViewRequestForwardSPA.jsp?requestid={request_id}&ssoToken=fixture"
        )
        return {
            "case_id": case_id,
            "url": url,
            "source": "fixture",
            "message": "已签发打开链接（fixture 占位）",
        }


