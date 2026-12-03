"""智能审批领域编排：inbox / case / stats / submit / writeback / adopt。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from app.services.approval.domain import weaver_gateway as gateway
from app.services.approval.domain.writeback import (
    WritebackOrchestrator,
    changes_to_main_data,
    default_writeback,
)
from app.services.approval.domain.errors import (
    CaseNotFoundError,
    RunNotFoundError,
    UncsUnconfirmedError,
    WeaverUnavailableError,
    WritebackRunningError,
)
from app.services.approval.domain.review_runner import (
    ReviewRunner,
    get_default_review_runner,
)
from app.services.approval.travel_events import resolve_owner_user_id
from app.services.approval.domain.models import (
    QUEUE_ROLES,
    CaseDetail,
    CaseSummary,
    InboxPage,
    QueueRole,
    QueueStats,
)
from app.services.approval.domain.queueing import (
    BADGE_BY_QUEUE,
    case_id_for_request,
    is_travel_pending,
    map_pending_to_queue,
    request_id_from_case_id,
    risk_sort_key,
    travel_card_list_fields,
)

logger = logging.getLogger(__name__)

# 办结/已办
_PORTAL_MODULE_PENDING = 1
_PORTAL_MODULE_DONE = 8


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _summary_text(item: Any) -> str:
    summary = getattr(item, "summary", None) or {}
    if not isinstance(summary, dict):
        return ""
    for key in ("amount_text", "amount", "brief", "description", "summary_text"):
        val = summary.get(key)
        if val not in (None, ""):
            return str(val)
    return ""


def _node_name(item: Any) -> str:
    summary = getattr(item, "summary", None) or {}
    if isinstance(summary, dict):
        for key in ("node_name", "current_node_name", "nodeName"):
            if summary.get(key):
                return str(summary[key])
    return ""


def _node_role(item: Any) -> str:
    summary = getattr(item, "summary", None) or {}
    if isinstance(summary, dict):
        role = summary.get("node_role") or summary.get("nodeRole")
        if role in ("review", "approve"):
            return str(role)
        name = _node_name(item)
        if "审" in name and "批" not in name:
            return "review"
        if "批" in name:
            return "approve"
    return "approve"


def _badge_for_queue(queue: QueueRole, item: Any) -> str:
    summary = getattr(item, "summary", None) or {}
    if isinstance(summary, dict):
        explicit = summary.get("ai_badge") or summary.get("badge")
        if explicit:
            return str(explicit)
    return BADGE_BY_QUEUE.get(queue, "未分析")


def pending_item_to_summary(
    item: Any,
    *,
    portal_module: int | None = None,
    handler_name: str = "",
) -> Optional[CaseSummary]:
    """无 AI 态（``map_pending_to_queue`` 为 ``None``）时返回 ``None``，不进三档。"""
    request_id = str(getattr(item, "request_id", "") or "")
    queue = map_pending_to_queue(item, portal_module=portal_module)
    if queue is None:
        return None
    summary = getattr(item, "summary", None) or {}
    if not isinstance(summary, dict):
        summary = {}

    external = {
        "system": "weaver",
        "request_id": request_id,
        "workflow_name": str(
            summary.get("workflow_name")
            or summary.get("workflowName")
            or getattr(item, "category_label", "")
            or ""
        ),
        "node_name": _node_name(item),
        "node_role": _node_role(item),
        "status": str(summary.get("status") or "pending"),
        "open_in_weaver_url": getattr(item, "external_url", None),
        "sys_code": str(summary.get("sys_code") or summary.get("sysCode") or ""),
        "workflow_id": str(
            summary.get("workflow_id")
            or summary.get("workflowId")
            or summary.get("flow_id")
            or ""
        ),
        "task_id": str(summary.get("task_id") or summary.get("taskId") or ""),
        "node_id": str(
            summary.get("node_id")
            or summary.get("current_node_id")
            or summary.get("currentNodeId")
            or ""
        ),
        "mobile_wflow_url": str(
            summary.get("mobile_wflow_url") or summary.get("mobileWflowUrl") or ""
        ),
        "category": getattr(item, "category", None) or summary.get("category") or "",
    }

    risk = summary.get("risk")
    conf = summary.get("conf") or summary.get("confidence")
    if conf == "medium":
        conf = "mid"
    sug = str(summary.get("sug_text") or summary.get("suggestion") or "")
    ai = summary.get("ai") if isinstance(summary.get("ai"), dict) else None

    return CaseSummary(
        case_id=case_id_for_request(request_id),
        queue=queue,
        badge=_badge_for_queue(queue, item),
        title=str(getattr(item, "title", "") or request_id),
        applicant_name=str(getattr(item, "applicant_name", "") or ""),
        summary=_summary_text(item),
        arrived_at=_iso(getattr(item, "submitted_at", None)),
        handler_name=handler_name,
        post_key=str(summary.get("post_key") or _node_role(item) or "dept_approve"),
        external=external,
        node_name=_node_name(item),
        ai_badge=_badge_for_queue(queue, item),
        risk=str(risk) if risk is not None else None,
        conf=str(conf) if conf is not None else None,
        sug_text=sug,
        ai=ai,
    )


def detail_to_case(
    detail: Any,
    *,
    queue: QueueRole = "decide",
    handler_name: str = "",
) -> CaseDetail:
    request_id = str(getattr(detail, "request_id", "") or "")
    fields_raw = getattr(detail, "fields", None) or {}
    if isinstance(fields_raw, dict):
        field_list = [{"key": k, "value": v} for k, v in fields_raw.items()]
    elif isinstance(fields_raw, list):
        field_list = list(fields_raw)
    else:
        field_list = []

    attachments = getattr(detail, "attachments", None) or []
    snapshot = {
        "snapshot_id": f"snap_{request_id}",
        "fetched_at": _iso(datetime.now(timezone.utc)),
        "fields": field_list,
        "attachments": list(attachments) if isinstance(attachments, list) else [],
    }
    external = {
        "system": "weaver",
        "request_id": request_id,
        "workflow_name": str(getattr(detail, "category_label", "") or ""),
        "node_name": "",
        "node_role": "approve",
        "status": str(getattr(detail, "status", "") or ""),
        "open_in_weaver_url": getattr(detail, "external_url", None),
        "category": getattr(detail, "category", None) or "",
    }
    return CaseDetail(
        case_id=case_id_for_request(request_id),
        queue=queue,
        badge=BADGE_BY_QUEUE.get(queue, "未分析"),
        title=str(getattr(detail, "title", "") or request_id),
        applicant_name=str(getattr(detail, "applicant_name", "") or ""),
        summary="",
        arrived_at=_iso(getattr(detail, "submitted_at", None)),
        handler_name=handler_name,
        post_key="dept_approve",
        external=external,
        snapshot=snapshot,
        ai=None,
        node_name="",
        state="opened",
    )


class SmartApprovalDomainService:
    """领域服务。可注入 ``client`` / ``oidc`` / ``writeback`` 便于单测。"""

    def __init__(
        self,
        *,
        client: Any | None = None,
        oidc: Any | None = None,
        writeback: WritebackOrchestrator | None = None,
        review_runner: ReviewRunner | None = None,
    ) -> None:
        self._client = client
        self._oidc = oidc
        self._writeback = writeback or default_writeback
        self._review_runner = review_runner

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        return gateway.build_weaver_client()

    def _get_oidc(self, user: Mapping[str, Any] | None, **oidc_kwargs: Any) -> Any:
        if self._oidc is not None:
            return self._oidc
        return gateway.resolve_portal_oidc(user, **oidc_kwargs)

    def _get_review_runner(self) -> ReviewRunner:
        if self._review_runner is not None:
            return self._review_runner
        return get_default_review_runner()

    async def start_review_run(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        force: bool = False,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        user_id: Any = None,
    ) -> dict[str, Any]:
        oidc = self._get_oidc(
            user,
            authorization=oidc_authorization,
            authorization_mode=oidc_authorization_mode,
        )
        request_id = request_id_from_case_id(case_id)
        if not request_id:
            raise CaseNotFoundError(case_id)
        runner = self._get_review_runner()
        return await runner.start_review_run(
            case_id=case_id,
            request_id=request_id,
            oidc=oidc,
            force=force,
            user_id=resolve_owner_user_id(user, explicit=user_id),
        )

    async def get_review_run(
        self,
        user: Mapping[str, Any],
        case_id: str,
        run_id: str,
        *,
        advance_if_pending: bool = True,
    ) -> dict[str, Any]:
        _ = user
        runner = self._get_review_runner()
        try:
            rec = runner.get_review_run(case_id, run_id)
        except KeyError as exc:
            raise RunNotFoundError(run_id) from exc
        if advance_if_pending and str(rec.get("status") or "") == "pending":
            try:
                rec = await runner.advance_review_run(run_id)
            except KeyError as exc:
                raise RunNotFoundError(run_id) from exc
        return rec

    async def start_trial_runs(
        self,
        user: Mapping[str, Any],
        *,
        request_ids: Sequence[str],
        force: bool = False,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        user_id: Any = None,
        items: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        oidc = self._get_oidc(
            user,
            authorization=oidc_authorization,
            authorization_mode=oidc_authorization_mode,
        )
        runner = self._get_review_runner()
        owner = resolve_owner_user_id(user, explicit=user_id)
        item_list = [dict(x) for x in (items or []) if isinstance(x, Mapping)]
        if item_list:
            from app.services.approval import travel_expense_events as tee

            expense_items: list[dict[str, Any]] = []
            travel_ids: list[str] = []
            for it in item_list:
                # 分流只认 agent / workflow=-801；禁止「有 flow_id 就算报销」误伤出差
                if tee.is_expense_trial_item(it):
                    expense_items.append(dict(it))
                else:
                    rid = str(it.get("request_id") or it.get("requestId") or "").strip()
                    if rid:
                        travel_ids.append(rid)
            out_runs: list[dict[str, Any]] = []
            seen: list[str] = []
            if expense_items:
                exp = await runner.start_expense_trial_runs(
                    items=expense_items,
                    oidc=oidc,
                    force=force,
                    user_id=owner,
                )
                out_runs.extend(list(exp.get("runs") or []))
                seen.extend(list(exp.get("request_ids") or []))
            travel_ids.extend(
                str(x).strip() for x in (request_ids or []) if str(x).strip()
            )
            # 去重且保持顺序
            travel_unique: list[str] = []
            for rid in travel_ids:
                if rid and rid not in travel_unique and rid not in seen:
                    travel_unique.append(rid)
            if travel_unique:
                tr = await runner.start_trial_runs(
                    request_ids=travel_unique,
                    oidc=oidc,
                    force=force,
                    user_id=owner,
                )
                out_runs.extend(list(tr.get("runs") or []))
                seen.extend(list(tr.get("request_ids") or []))
            return {"runs": out_runs, "count": len(out_runs), "request_ids": seen}

        return await runner.start_trial_runs(
            request_ids=list(request_ids),
            oidc=oidc,
            force=force,
            user_id=owner,
        )

    async def _load_travel_review_card_row(
        self, request_id: str
    ) -> tuple[Optional[str], Optional[dict[str, Any]]]:
        """返回 ``(event_id, 结论卡)``。有事件但还没出卡时，事件 id 仍返回。"""
        rid = str(request_id or "").strip()
        if not rid:
            return None, None
        try:
            from app.core.orm import AsyncSessionLocal
            from app.services.approval import travel_events as te
        except Exception as exc:  # noqa: BLE001
            logger.warning("travel card import failed: %s", exc)
            return None, None
        try:
            async with AsyncSessionLocal() as session:
                event = await te.find_existing_travel_review_event(
                    session, request_id=rid
                )
            if event is None:
                return None, None
            event_id = str(getattr(event, "id", "") or "") or None
            status = str(getattr(event, "status", "") or "")
            dispatch = getattr(event, "dispatch", None)
            if status != "dispatched" or not isinstance(dispatch, Mapping):
                return event_id, None
            if not te._dispatch_blob_present(dispatch):  # noqa: SLF001
                return event_id, None
            return event_id, te.resolve_card_from_dispatch(dispatch)
        except Exception as exc:  # noqa: BLE001
            logger.warning("travel card load failed for %s: %s", rid, exc)
            return None, None

    async def _load_travel_review_card(self, request_id: str) -> Optional[dict[str, Any]]:
        """读已有出差预审结论卡（只认 Agent 完整卡）；无结论返回 ``None``。"""
        _event_id, card = await self._load_travel_review_card_row(request_id)
        return card

    async def _load_travel_card_fields(self, request_id: str) -> Optional[dict[str, Any]]:
        """读已有出差预审结论卡并摊成 inbox 字段；无结论返回 ``None``。"""
        card = await self._load_travel_review_card(request_id)
        if card is None:
            return None
        return travel_card_list_fields(card)

    async def get_latest_travel_review(
        self,
        user: Mapping[str, Any],
        case_id: str,
    ) -> dict[str, Any]:
        """只读已有结论卡，不触发 Agent / 不读 OA。

        picc 独立后端 ``get_case`` 不带 AI 时，前端用此接口灌检查清单。
        """
        _ = user
        request_id = request_id_from_case_id(case_id)
        if not request_id:
            raise CaseNotFoundError(case_id)
        event_id, card = await self._load_travel_review_card_row(request_id)
        if card is None:
            return {
                "case_id": case_id,
                "request_id": request_id,
                "status": "missing",
                "review_content": None,
                "event_id": event_id,
            }
        return {
            "case_id": case_id,
            "request_id": request_id,
            "status": "ready",
            "review_content": card,
            "event_id": event_id,
        }

    async def _kick_travel_handoff(
        self,
        user: Mapping[str, Any],
        request_ids: Sequence[str],
        *,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        limit: int = 5,
    ) -> None:
        """Agent 先接手：对尚无结论的出差单静默启动预审（不 force）。

        不阻塞 inbox：后台 task 跑，避免列表接口被 Portal 详情拖过前端超时。
        """
        import asyncio

        targets = [str(rid) for rid in list(request_ids)[: max(0, int(limit))] if str(rid).strip()]
        if not targets:
            return

        async def _run() -> None:
            for rid in targets:
                try:
                    await self.start_review_run(
                        user,
                        case_id_for_request(rid),
                        force=False,
                        oidc_authorization=oidc_authorization,
                        oidc_authorization_mode=oidc_authorization_mode,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("travel handoff kick failed for %s: %s", rid, exc)

        try:
            asyncio.create_task(_run())
        except Exception as exc:  # noqa: BLE001
            logger.warning("travel handoff schedule failed: %s", exc)

    async def _prepare_travel_pending_items(
        self,
        raw_items: Sequence[Any],
        *,
        user: Mapping[str, Any],
        handler: str,
        portal_module: int,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        kick_missing: bool = True,
    ) -> list[CaseSummary]:
        """本期只保留出差；注入结论卡；缺卡则踢 Agent，且不进三档。"""
        travel_items = [it for it in raw_items if is_travel_pending(it)]
        missing: list[str] = []
        mapped: list[CaseSummary] = []
        for it in travel_items:
            rid = str(getattr(it, "request_id", "") or "")
            fields = await self._load_travel_card_fields(rid)
            summary = getattr(it, "summary", None)
            if not isinstance(summary, dict):
                summary = {}
                try:
                    it.summary = summary
                except Exception:  # noqa: BLE001
                    pass
            if fields:
                summary.update({k: v for k, v in fields.items() if v is not None})
            else:
                missing.append(rid)
                continue
            row = pending_item_to_summary(
                it, portal_module=portal_module, handler_name=handler
            )
            if row is not None:
                mapped.append(row)
        if kick_missing and missing:
            await self._kick_travel_handoff(
                user,
                missing,
                oidc_authorization=oidc_authorization,
                oidc_authorization_mode=oidc_authorization_mode,
            )
        return mapped

    async def list_inbox(
        self,
        user: Mapping[str, Any],
        *,
        role: QueueRole = "decide",
        q: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
    ) -> dict[str, Any]:
        if role not in QUEUE_ROLES:
            role = "decide"

        client = self._get_client()
        oidc = self._get_oidc(
            user,
            authorization=oidc_authorization,
            authorization_mode=oidc_authorization_mode,
        )
        user_id = gateway.user_identifier_from(user)
        handler = str(user.get("real_name") or user.get("user_name") or user_id)

        offset = 0
        if cursor:
            try:
                offset = max(0, int(cursor))
            except ValueError:
                offset = 0

        # done 走已办模块；其余从待办拉取后再按 queue 过滤
        portal_module = _PORTAL_MODULE_DONE if role == "done" else _PORTAL_MODULE_PENDING
        # 多拉一些再过滤，避免过滤后空页；上限 200
        fetch_limit = min(200, max(limit * 3, limit))

        result = await gateway.query_pending(
            client,
            oidc=oidc,
            user_identifier=user_id,
            limit=fetch_limit,
            offset=offset,
            search_key=q,
            portal_module=portal_module,
        )
        raw_items = list(getattr(result, "items", None) or [])
        if role == "done":
            mapped = [
                m
                for m in (
                    pending_item_to_summary(
                        it,
                        portal_module=portal_module,
                        handler_name=handler,
                    )
                    for it in raw_items
                )
                if m is not None
            ]
        else:
            mapped = await self._prepare_travel_pending_items(
                raw_items,
                user=user,
                handler=handler,
                portal_module=portal_module,
                oidc_authorization=oidc_authorization,
                oidc_authorization_mode=oidc_authorization_mode,
                kick_missing=True,
            )
        filtered = [m for m in mapped if m.queue == role]
        if role in {"decide", "confirm"}:
            filtered.sort(key=lambda m: (risk_sort_key(m.risk), m.arrived_at or ""))
        page_items = filtered[:limit]
        next_cursor = None
        # 粗略游标：还有更多原始页或过滤后截断
        total = getattr(result, "total", None)
        if len(raw_items) >= fetch_limit or (
            isinstance(total, int) and offset + fetch_limit < total
        ):
            next_cursor = str(offset + fetch_limit)
        elif len(filtered) > limit:
            next_cursor = str(offset + fetch_limit)

        page = InboxPage(
            items=page_items,
            next_cursor=next_cursor,
            total=len(filtered)
            if role != "done"
            else (total if isinstance(total, int) else len(filtered)),
            role=role,
        )
        return page.to_dict()

    async def get_stats(
        self,
        user: Mapping[str, Any],
        *,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
    ) -> dict[str, Any]:
        client = self._get_client()
        oidc = self._get_oidc(
            user,
            authorization=oidc_authorization,
            authorization_mode=oidc_authorization_mode,
        )
        user_id = gateway.user_identifier_from(user)
        handler = str(user.get("real_name") or user.get("user_name") or user_id)

        pending = await gateway.query_pending(
            client,
            oidc=oidc,
            user_identifier=user_id,
            limit=200,
            offset=0,
            portal_module=_PORTAL_MODULE_PENDING,
        )
        mapped = await self._prepare_travel_pending_items(
            list(getattr(pending, "items", None) or []),
            user=user,
            handler=handler,
            portal_module=_PORTAL_MODULE_PENDING,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
            kick_missing=True,
        )
        stats = QueueStats()
        for summary in mapped:
            setattr(stats, summary.queue, getattr(stats, summary.queue) + 1)

        try:
            done = await gateway.query_pending(
                client,
                oidc=oidc,
                user_identifier=user_id,
                limit=1,
                offset=0,
                portal_module=_PORTAL_MODULE_DONE,
            )
            done_total = getattr(done, "total", None)
            stats.done = int(done_total) if done_total is not None else len(
                getattr(done, "items", None) or []
            )
        except WeaverUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001 — 已办统计失败不拖垮整条
            logger.warning("stats done count failed: %s", exc)
            stats.done = 0

        return stats.to_dict()

    async def get_case(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        category: str | None = None,
    ) -> dict[str, Any]:
        client = self._get_client()
        oidc = self._get_oidc(
            user,
            authorization=oidc_authorization,
            authorization_mode=oidc_authorization_mode,
        )
        request_id = request_id_from_case_id(case_id)
        if not request_id:
            raise CaseNotFoundError(case_id)

        handler = str(user.get("real_name") or user.get("user_name") or "")
        cat = (category or "pulsar").strip() or "pulsar"

        try:
            detail = await gateway.fetch_detail(
                client,
                oidc=oidc,
                request_id=request_id,
                category=cat,
            )
        except WeaverUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            # 尝试识别「未找到」
            msg = str(exc).lower()
            errno = getattr(exc, "errno", None)
            if errno in (10001, "10001") or "未找到" in str(exc) or "not found" in msg:
                raise CaseNotFoundError(case_id) from exc
            raise WeaverUnavailableError(f"读单失败: {exc}") from exc

        if detail is None:
            raise CaseNotFoundError(case_id)

        case = detail_to_case(detail, queue="decide", handler_name=handler)
        payload = case.to_dict()
        # 注入已有差旅结论卡（含检查清单），打开案卷即可看到，不必再点重新预审
        fields = await self._load_travel_card_fields(request_id)
        if fields:
            queue = fields.get("queue")
            if isinstance(queue, str) and queue in QUEUE_ROLES:
                payload["queue"] = queue
                payload["badge"] = fields.get("badge") or BADGE_BY_QUEUE.get(
                    queue, payload.get("badge")
                )
            for key in ("risk", "conf", "sug_text"):
                if fields.get(key) is not None:
                    payload[key] = fields[key]
            brief = fields.get("brief") or fields.get("summary_text")
            if brief:
                payload["summary"] = brief
            if isinstance(fields.get("ai"), dict):
                payload["ai"] = fields["ai"]
            if isinstance(fields.get("checks"), list):
                payload["checks"] = fields["checks"]
        return payload

    async def refresh_snapshot(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        category: str | None = None,
    ) -> dict[str, Any]:
        """刷新读单快照：与 ``get_case`` 同路径重拉 ``fetch_detail``。"""
        return await self.get_case(
            user,
            case_id,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
            category=category,
        )

    async def submit_case(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        action: str,
        comment: str = "",
        idempotency_key: str | None = None,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        sys_code: str = "",
        workflow_name: str = "",
        business_key: str = "",
        mobile_wflow_url: str = "",
        reject_node_id: str = "",
        main_data: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        del idempotency_key  # S1：幂等键预留，提交仍转发 weaver
        client = self._get_client()
        oidc = self._get_oidc(
            user,
            authorization=oidc_authorization,
            authorization_mode=oidc_authorization_mode,
        )
        request_id = request_id_from_case_id(case_id)
        if not request_id:
            raise CaseNotFoundError(case_id)

        user_id = gateway.user_identifier_from(user)
        result = await gateway.submit_action(
            client,
            oidc=oidc,
            action=action,
            request_id=request_id,
            user_identifier=user_id,
            comment=comment,
            business_key=business_key or request_id,
            sys_code=sys_code,
            workflow_name=workflow_name,
            mobile_wflow_url=mobile_wflow_url,
            reject_node_id=reject_node_id,
            main_data=main_data,
        )
        success = bool(getattr(result, "success", True))
        message = str(getattr(result, "message", "") or ("已提交" if success else "提交失败"))
        return {
            "ok": success,
            "external_status": "submitted" if success else "failed",
            "message": message,
            "request_id": request_id,
            "case_id": case_id_for_request(request_id),
            "acted_at": _iso(getattr(result, "acted_at", None)),
            "source": "weaver",
        }

    async def open_authorized(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        category: str | None = None,
    ) -> dict[str, Any]:
        """签发「在泛微打开」链接。

        1. 读详情拿 ``open_in_weaver_url`` / ``request_id``（禁止 fixture 假链）
        2. 若配置了 ``KSYUN_OA_SSO_APP_ID`` 且用户有邮箱 → ``getToken`` 签发带 ssoToken 的 JSP
        3. 否则退回详情里的可打开 URL（仍须为受信 https）
        """
        case = await self.get_case(
            user,
            case_id,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
            category=category,
        )
        external = case.get("external") if isinstance(case, dict) else None
        base_url = ""
        request_id = ""
        if isinstance(external, dict):
            raw = external.get("open_in_weaver_url") or external.get("external_url")
            if raw is not None:
                base_url = str(raw).strip()
            request_id = str(external.get("request_id") or "").strip()
        if not request_id:
            request_id = request_id_from_case_id(case_id)
        if not base_url and not request_id:
            raise WeaverUnavailableError(
                "流程中心未返回可打开链接；请在详情接口确认 external_url / open_in_weaver_url"
            )

        from app.services.approval.weaver.config import load_config
        from app.services.approval.weaver.sso import (
            PortalSsoError,
            build_authorized_open_url,
            build_oa_sso_document_url,
            host_from_url,
            login_id_from_user,
        )

        cfg = load_config()
        app_id = (cfg.sso_app_id or "").strip()
        try:
            if app_id and request_id:
                login_id = login_id_from_user(dict(user) if user else None)
                if base_url:
                    url = await build_authorized_open_url(
                        target_url=base_url,
                        request_id=request_id,
                        login_id=login_id,
                        app_id=app_id,
                    )
                else:
                    from app.services.approval.weaver.sso import fetch_oa_sso_token

                    seed = (cfg.detail_url or cfg.todo_url or "").strip()
                    if not seed:
                        raise PortalSsoError("无法解析 OA 主机；请配置 KSYUN_OA_DETAIL_URL")
                    host = host_from_url(seed)
                    token = await fetch_oa_sso_token(
                        host=host, app_id=app_id, login_id=login_id
                    )
                    url = build_oa_sso_document_url(
                        host=host, sso_token=token, request_id=request_id
                    )
                return {
                    "case_id": case_id,
                    "url": url,
                    "source": "weaver",
                    "channel": "sso_get_token",
                    "message": "已签发打开链接（SSO）",
                }
        except PortalSsoError as exc:
            # 有 SSO 配置但签发失败：不回退假链；有 base_url 时可退回详情原链
            if not base_url:
                raise WeaverUnavailableError(str(exc)) from exc
            logger.warning("open_authorized SSO failed, fallback detail url: %s", exc)

        if not base_url:
            raise WeaverUnavailableError(
                "流程中心未返回可打开链接；请配置 KSYUN_OA_SSO_APP_ID 或详情 external_url"
            )
        return {
            "case_id": case_id,
            "url": base_url,
            "source": "weaver",
            "channel": "detail_url",
            "message": "已签发打开链接",
        }

    async def start_writeback(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        changes: Sequence[Mapping[str, Any]] | None = None,
        note: str = "",
        context: Mapping[str, Any] | None = None,
        wait: bool = True,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
    ) -> dict[str, Any]:
        """确认写入：browser fill+save 优先，否则 weaver mainData 暂存。

        ``wait=True``（默认）供 adopt 同步拿 main_data；HTTP 202 请传 ``wait=False``
        或调用 ``enqueue_writeback``。
        """
        del oidc_authorization, oidc_authorization_mode
        _ = user
        change_list = [dict(c) for c in (changes or []) if isinstance(c, Mapping)]
        ctx = dict(context or {})
        return await self._writeback.start_writeback(
            case_id,
            changes=change_list,
            note=note,
            wait=wait,
            **ctx,
        )

    async def enqueue_writeback(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        changes: Sequence[Mapping[str, Any]] | None = None,
        note: str = "",
        context: Mapping[str, Any] | None = None,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
    ) -> dict[str, Any]:
        """HTTP 202：创建 pending 任务并后台执行。"""
        return await self.start_writeback(
            user,
            case_id,
            changes=changes,
            note=note,
            context=context,
            wait=False,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
        )

    def get_writeback(self, case_id: str, writeback_id: str) -> dict[str, Any]:
        return self._writeback.get_writeback(case_id, writeback_id)

    @staticmethod
    def _uncs_pending(
        case_payload: Mapping[str, Any] | None,
        uncs_acked: Sequence[str] | None,
    ) -> list[str]:
        ai = (case_payload or {}).get("ai") if case_payload else None
        if not isinstance(ai, Mapping):
            return []
        uncs = ai.get("uncs") or []
        if not isinstance(uncs, list):
            return []
        acked = set(uncs_acked or [])
        pending: list[str] = []
        for item in uncs:
            if not isinstance(item, Mapping):
                continue
            uid = str(item.get("id") or item.get("text") or "").strip()
            if not uid:
                continue
            if item.get("acked"):
                continue
            if uid not in acked:
                pending.append(uid)
        return pending

    async def adopt_case(
        self,
        user: Mapping[str, Any],
        case_id: str,
        *,
        mode: str = "adopt",
        action: str = "approve",
        comment: str = "",
        changes: Sequence[Mapping[str, Any]] | None = None,
        uncs_acked: Sequence[str] | None = None,
        idempotency_key: str | None = None,
        oidc_authorization: str | None = None,
        oidc_authorization_mode: str | None = None,
        sys_code: str = "",
        workflow_name: str = "",
        business_key: str = "",
        mobile_wflow_url: str = "",
        reject_node_id: str = "",
        browser_context: Mapping[str, Any] | None = None,
        case_payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """一键采纳：校验 uncs → 可选 writeback → weaver submit（不点浏览器批准）。"""
        _ = mode
        if self._writeback.case_has_running_writeback(case_id):
            raise WritebackRunningError()

        payload = case_payload
        if payload is None:
            try:
                payload = await self.get_case(
                    user,
                    case_id,
                    oidc_authorization=oidc_authorization,
                    oidc_authorization_mode=oidc_authorization_mode,
                )
            except CaseNotFoundError:
                raise
            except WeaverUnavailableError:
                payload = {}
            except Exception as exc:  # noqa: BLE001
                logger.warning("adopt get_case soft-fail: %s", exc)
                payload = {}

        missing = self._uncs_pending(payload, uncs_acked)
        if missing:
            raise UncsUnconfirmedError(
                f"不确定点未确认: {', '.join(missing)}"
            )

        writeback_result: dict[str, Any] | None = None
        staged_main: list[dict[str, str]] = []
        change_list = [dict(c) for c in (changes or []) if isinstance(c, Mapping)]
        if change_list:
            writeback_result = await self.start_writeback(
                user,
                case_id,
                changes=change_list,
                note="adopt",
                context=browser_context,
                wait=True,
                oidc_authorization=oidc_authorization,
                oidc_authorization_mode=oidc_authorization_mode,
            )
            wb_id = str(writeback_result.get("writeback_id") or "")
            staged_main = self._writeback.get_staged_main_data(case_id, wb_id or None)
            if not staged_main:
                raw = writeback_result.get("main_data")
                if isinstance(raw, list) and raw:
                    staged_main = list(raw)
                else:
                    staged_main = changes_to_main_data(change_list)

        submit = await self.submit_case(
            user,
            case_id,
            action=action,
            comment=comment or "一键采纳",
            idempotency_key=idempotency_key,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
            sys_code=sys_code,
            workflow_name=workflow_name,
            business_key=business_key,
            mobile_wflow_url=mobile_wflow_url,
            reject_node_id=reject_node_id,
            main_data=staged_main or None,
        )
        return {
            "ok": bool(submit.get("ok")),
            "mode": mode or "adopt",
            "adopt_status": "submitted" if submit.get("ok") else "failed",
            "writeback": writeback_result,
            "writeback_status": (
                (writeback_result or {}).get("status")
                if writeback_result
                else "skipped"
            ),
            "submit": submit,
            "case_id": case_id,
            "message": "已编排采纳（writeback→submit）",
        }



# 模块级默认实例；测试可替换
default_service = SmartApprovalDomainService()
