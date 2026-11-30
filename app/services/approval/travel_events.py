"""差旅审核 · 事件中心入站与 Agent 结论卡解析。

主路径：确保来源 ``approval-travel-review`` 与路由指向
``sys-agent-travel-review``，写入 ``approval.travel_review`` 入站事件并入队。
``process_inbound_event`` 之后从 ``dispatch.summary`` 解析 v0.1 JSON。

仅当 ``TRAVEL_REVIEW_RULES_FALLBACK=1`` 时，Agent 失败才回退规则卡。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from typing import Any, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.approval.travel_review import (
    TravelReviewParseError,
    build_agent_prompt_payload,
    build_travel_review_card,
    merge_travel_review_card,
    parse_agent_partial_json,
    parse_agent_review_json,
    run_travel_rule_checks,
    normalize_travel_detail,
)

logger = logging.getLogger(__name__)

TRAVEL_REVIEW_SOURCE_KEY = "approval-travel-review"
TRAVEL_REVIEW_EVENT_TYPE = "approval.travel_review"
TRAVEL_REVIEW_SOURCE_ID = "src-approval-travel-review"
TRAVEL_REVIEW_ROUTE_ID = "route-approval-travel-review"
TRAVEL_REVIEW_AGENT_ID_DEFAULT = "sys-agent-travel-review"
TRAVEL_REVIEW_PROMPT_TEMPLATE = (
    "你是差旅预审助手。平台已完成确定性检查（见输入 JSON 的 agent_input.rule_checks，只读，禁止改写其 result）。\n"
    "请仅评价 agent_input.llm_check_ids 中的语义项，并给出 headline 与 suggested_comment。\n"
    "只输出一个 JSON 对象，不要 Markdown 围栏以外的文字。格式：\n"
    '{"checks":[{"id":"purpose_quality|reject_addressed","result":"pass|warn|fail|skip","note":"..."}],'
    '"headline":"...","suggested_comment":"..."}\n'
    "禁止发明目录外的检查 id；禁止输出 decision/risk（由平台汇总）。\n"
    "类型：{type}\n"
    "摘要：{summary}\n"
    "输入 JSON（请重点使用 agent_input）：{detail}"
)
_REENQUEUE_STATUSES = frozenset({"queued", "received"})
_RESET_ON_FORCE_STATUSES = frozenset(
    {"failed", "awaiting", "dispatching", "unmatched", "dispatched"}
)


def rules_fallback_enabled() -> bool:
    raw = str(os.environ.get("TRAVEL_REVIEW_RULES_FALLBACK") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def travel_review_agent_id() -> str:
    raw = str(os.environ.get("TRAVEL_REVIEW_AGENT_ID") or "").strip()
    return raw or TRAVEL_REVIEW_AGENT_ID_DEFAULT


def coerce_owner_user_id(value: Any) -> Optional[int]:
    """派发身份必须是正整数；用户名等非数字一律不当 owner。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if not text or not text.isdigit():
        return None
    uid = int(text)
    return uid if uid > 0 else None


def resolve_owner_user_id(
    user: Mapping[str, Any] | None = None,
    *,
    explicit: Any = None,
) -> Optional[int]:
    owner = coerce_owner_user_id(explicit)
    if owner is not None:
        return owner
    if not isinstance(user, Mapping):
        return None
    owner = coerce_owner_user_id(user.get("user_id"))
    if owner is not None:
        return owner
    return coerce_owner_user_id(user.get("id"))


def travel_review_external_id(*, request_id: str, run_id: str | None = None) -> str:
    """每待办一条入站：幂等键只含 requestId（``run_id`` 保留参数兼容旧调用，不参与键）。"""
    _ = run_id
    return f"travel-review:{request_id.strip()}"


def travel_review_legacy_external_id_prefix(*, request_id: str) -> str:
    """旧键 ``travel-review:{requestId}:{runId}`` 前缀，用于复用历史结论。"""
    return f"travel-review:{request_id.strip()}:"


def build_travel_review_ingest_body(
    *,
    request_id: str,
    detail: Mapping[str, Any],
    run_id: str,
) -> bytes:
    """入站 body：保留 portal ``detail`` 供 runner；附带 ``agent_input`` 供提示词聚焦。"""
    detail_dict = dict(detail)
    payload = {
        "request_id": request_id,
        "run_id": run_id,
        "workflow_id": detail_dict.get("workflow_id")
        or detail_dict.get("workflowId")
        or "63",
        "detail": detail_dict,
        "agent_input": build_agent_prompt_payload(detail_dict),
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _checks_usable(card: Mapping[str, Any] | None) -> bool:
    """结论卡是否已有可展示的检查项（非空且非全 skip）。"""
    if not isinstance(card, Mapping):
        return False
    checks = card.get("checks")
    if not isinstance(checks, list) or not checks:
        return False
    for item in checks:
        if not isinstance(item, dict):
            continue
        if str(item.get("result") or "").strip().lower() not in {"", "skip"}:
            return True
    return False


def resolve_card_from_dispatch(
    dispatch: Mapping[str, Any] | None,
    *,
    detail: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """从派发结局解析结论卡并与 Rule checks 合并。

    优先 ``content`` / ``summary``：完整卡或语义 partial 均可。
    旧版完整卡若 ``checks`` 为空且有详情，用 Rule 回填清单后再汇总。
    Agent 失败时：有详情则 **始终** Rule-only 出卡（检查清单主路径）；
    ``TRAVEL_REVIEW_RULES_FALLBACK=0`` 且无详情时才抛错。
    """
    detail_dict = dict(detail) if isinstance(detail, Mapping) else None
    rule_checks = None
    if detail_dict is not None:
        rule_checks = run_travel_rule_checks(normalize_travel_detail(detail_dict))

    blobs: list[str] = []
    if isinstance(dispatch, Mapping):
        for key in ("content", "agent_content", "summary"):
            text = str(dispatch.get(key) or "").strip()
            if text and text not in blobs:
                blobs.append(text)

    last_exc: TravelReviewParseError | None = None
    for blob in blobs:
        try:
            full = parse_agent_review_json(blob)
            # 旧 Agent 全量卡常无 checks：有详情时补 Rule 清单，避免 UI 空白
            if detail_dict is not None and not _checks_usable(full):
                partial = {
                    "headline": full.get("headline"),
                    "suggested_comment": full.get("suggested_comment"),
                    "checks": [
                        c
                        for c in (full.get("checks") or [])
                        if isinstance(c, dict)
                    ],
                }
                return merge_travel_review_card(
                    detail_dict, rule_checks=rule_checks, agent_partial=partial
                )
            return full
        except TravelReviewParseError as exc:
            last_exc = exc
        if detail_dict is None:
            continue
        try:
            partial = parse_agent_partial_json(blob)
            return merge_travel_review_card(
                detail_dict, rule_checks=rule_checks, agent_partial=partial
            )
        except TravelReviewParseError as exc:
            last_exc = exc
            continue

    # Rule-only：有详情则成功出卡（清单设计下 Rule 为必留真相源）
    if detail_dict is not None:
        return build_travel_review_card(detail_dict)

    if last_exc is not None:
        raise last_exc
    if rules_fallback_enabled():
        raise TravelReviewParseError("无详情，无法规则出卡")
    raise TravelReviewParseError("事件派发未返回可解析的 Agent 结论卡")


def build_travel_review_user_message(
    *,
    event_type: str,
    summary: str,
    detail: Mapping[str, Any],
) -> str:
    """构造派发给 Agent 的用户消息（摘要 + rule_checks，非整包噪声）。"""
    payload = build_agent_prompt_payload(detail)
    return TRAVEL_REVIEW_PROMPT_TEMPLATE.format(
        type=event_type,
        summary=summary,
        detail=json.dumps(payload, ensure_ascii=False),
    )


async def load_event_dispatch(event_id: str) -> Optional[dict[str, Any]]:
    state = await load_event_state(event_id)
    return state.get("dispatch") if state else None


async def load_event_state(event_id: str) -> Optional[dict[str, Any]]:
    """读取入站事件 ``status`` + ``dispatch``，供预审轮询判断是否仍在派发。"""
    from app.core.orm import AsyncSessionLocal
    from app.services.events.dispatch_worker import _load_event

    async with AsyncSessionLocal() as session:
        event = await _load_event(session, event_id)
        if event is None:
            return None
        raw = getattr(event, "dispatch", None)
        return {
            "status": str(getattr(event, "status", "") or ""),
            "dispatch": dict(raw) if isinstance(raw, dict) else None,
        }


async def process_travel_review_event(event_id: str) -> Optional[str]:
    from app.services.events.dispatch_worker import process_inbound_event

    return await process_inbound_event(event_id)


async def reclaim_stale_travel_dispatch(
    event_id: str, *, stale_after_s: int = 900
) -> bool:
    """``dispatching`` 超过阈值（热重载杀 worker 常见）则打回 ``queued``。

    默认 900s：差旅 Agent 单次模型调用常 120–180s，过短会在 kick/轮询时误回收、清空 dispatch。
    """
    eid = str(event_id or "").strip()
    if not eid:
        return False
    from datetime import datetime, timedelta, timezone

    from app.core.orm import AsyncSessionLocal
    from app.services.events.dispatch_worker import _load_event

    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        seconds=max(30, int(stale_after_s))
    )
    async with AsyncSessionLocal() as session:
        event = await _load_event(session, eid)
        if event is None:
            return False
        if str(getattr(event, "status", "") or "") != "dispatching":
            return False
        updated = getattr(event, "updated_at", None)
        if updated is not None and updated > cutoff:
            return False
        event.status = "queued"
        event.dispatch = None
        await session.commit()
        logger.warning(
            "travel review reclaim: %s dispatching→queued (stale)", eid
        )
        return True


async def kick_travel_review_dispatch(event_id: str, *, cooldown_s: int = 30) -> bool:
    """若事件仍排队，补一次 Redis 入队（防热重载丢消息）。

    用短 TTL 锁避免 picc 高频轮询把同一 id 刷爆队列。返回是否真正 LPUSH。
    """
    eid = str(event_id or "").strip()
    if not eid:
        return False
    try:
        await reclaim_stale_travel_dispatch(eid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("travel review kick: reclaim failed for %s: %s", eid, exc)

    from app.core import redis as redis_mod
    from app.services.events.dispatch_queue import enqueue_event_dispatch

    client = redis_mod.redis_client
    if client is None:
        logger.warning("travel review kick: redis unavailable for %s", eid)
        return False
    lock_key = f"nanzi:events:dispatch:kick:{eid}"
    try:
        got = await client.set(lock_key, "1", nx=True, ex=max(5, int(cooldown_s)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("travel review kick: lock failed for %s: %s", eid, exc)
        got = True  # 锁失败仍尝试入队一次
    if not got:
        return False
    try:
        await enqueue_event_dispatch(eid)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("travel review kick: enqueue failed for %s: %s", eid, exc)
        return False


async def _select_first(session: AsyncSession, stmt: Any) -> Any:
    result = await session.execute(stmt)
    return result.scalars().first()


async def _find_travel_source(session: AsyncSession) -> Any:
    from app.models.event_ingress import EventSource

    return await _select_first(
        session,
        select(EventSource).where(EventSource.source_key == TRAVEL_REVIEW_SOURCE_KEY),
    )


async def _find_travel_route(session: AsyncSession) -> Any:
    from app.models.event_ingress import EventRoute

    owned = await _select_first(
        session,
        select(EventRoute).where(EventRoute.id == TRAVEL_REVIEW_ROUTE_ID),
    )
    if owned is not None:
        return owned
    return await _select_first(
        session,
        select(EventRoute).where(
            EventRoute.source_key == TRAVEL_REVIEW_SOURCE_KEY,
            EventRoute.type_pattern == TRAVEL_REVIEW_EVENT_TYPE,
        ),
    )


# 差旅入站主路径会直接写标准事件；仍提供确定性映射，便于事件中心 MD 导出/迁移。
TRAVEL_REVIEW_MAPPING_SPEC: dict[str, Any] = {
    "external_id": "$.request_id",
    "type_template": TRAVEL_REVIEW_EVENT_TYPE,
    "subject": "$.request_id",
    "summary": "$.summary",
}


def _fill_source(source: Any, *, owner_user_id: Optional[int]) -> None:
    source.enabled = True
    if owner_user_id is not None and not getattr(source, "owner_user_id", None):
        source.owner_user_id = owner_user_id
    if not getattr(source, "mapping_spec", None) and not getattr(source, "mapping_draft", None):
        source.mapping_spec = dict(TRAVEL_REVIEW_MAPPING_SPEC)
        source.mapping_draft = dict(TRAVEL_REVIEW_MAPPING_SPEC)


def _fill_route(route: Any, *, agent_id: str) -> None:
    route.enabled = True
    if not str(getattr(route, "dispatch_mode", None) or "").strip():
        route.dispatch_mode = "direct"
    if not str(getattr(route, "prompt_template", None) or "").strip():
        route.prompt_template = TRAVEL_REVIEW_PROMPT_TEMPLATE
    # 种子行的目标跟着 TRAVEL_REVIEW_AGENT_ID；别人建的同类型路由不改目标。
    if str(getattr(route, "id", "") or "") == TRAVEL_REVIEW_ROUTE_ID or not str(
        getattr(route, "target_agent_id", None) or ""
    ).strip():
        route.target_agent_id = agent_id


async def ensure_travel_review_source_and_route(
    session: AsyncSession,
    *,
    owner_user_id: Any = None,
) -> tuple[Any, Any]:
    """幂等确保差旅审核事件来源与路由存在，并在 owner 为空时写入派发身份。"""
    from app.models.event_ingress import EventRoute, EventSource

    uid = coerce_owner_user_id(owner_user_id)
    agent_id = travel_review_agent_id()
    source = await _find_travel_source(session)
    route = await _find_travel_route(session)
    if source is None:
        source = EventSource(
            id=TRAVEL_REVIEW_SOURCE_ID,
            source_key=TRAVEL_REVIEW_SOURCE_KEY,
            name="差旅审核",
            description=(
                "智能审批中心内部入站：出差申请预审。"
                "不走外部 HMAC；派发身份在试跑时写入 owner_user_id。"
            ),
            enabled=True,
            verify_header="x-signature",
            verify_prefix=None,
            secret_ref=None,
            mapping_spec=dict(TRAVEL_REVIEW_MAPPING_SPEC),
            mapping_draft=dict(TRAVEL_REVIEW_MAPPING_SPEC),
            owner_user_id=uid,
        )
        session.add(source)
    else:
        _fill_source(source, owner_user_id=uid)

    if route is None:
        route = EventRoute(
            id=TRAVEL_REVIEW_ROUTE_ID,
            source_key=TRAVEL_REVIEW_SOURCE_KEY,
            type_pattern=TRAVEL_REVIEW_EVENT_TYPE,
            dispatch_mode="direct",
            target_agent_id=agent_id,
            priority=10,
            enabled=True,
            prompt_template=TRAVEL_REVIEW_PROMPT_TEMPLATE,
        )
        session.add(route)
    else:
        _fill_route(route, agent_id=agent_id)

    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        source = await _find_travel_source(session)
        route = await _find_travel_route(session)
        if source is None or route is None:
            raise
        _fill_source(source, owner_user_id=uid)
        _fill_route(route, agent_id=agent_id)
        await session.flush()
    return source, route


async def _reenqueue_if_pending(event: Any, *, enqueue: bool) -> None:
    if not enqueue:
        return
    hits = event.route_hits if isinstance(event.route_hits, list) else []
    if not hits or str(event.status or "") not in _REENQUEUE_STATUSES:
        return
    from app.services.events.dispatch_queue import enqueue_event_dispatch

    try:
        await enqueue_event_dispatch(str(event.id))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "travel review ingest: enqueue failed for %s: %s", event.id, exc
        )


async def _reset_event_for_retry(
    session: AsyncSession,
    event: Any,
    *,
    detail: Mapping[str, Any],
    run_id: str,
    request_id: str,
    enqueue: bool,
) -> str:
    """force 重试：清空旧结局，重新排队派发。"""
    from app.services.events.dispatch_queue import enqueue_event_dispatch
    from app.services.events.ingest_service import _match_routes, _raw_preview

    body = build_travel_review_ingest_body(
        request_id=request_id,
        detail=detail,
        run_id=run_id,
    )
    routes = await _match_routes(
        session,
        source_key=TRAVEL_REVIEW_SOURCE_KEY,
        event_type=TRAVEL_REVIEW_EVENT_TYPE,
    )
    routed = [r.id for r in routes]
    event.detail = body.decode("utf-8")
    event.raw_hash = hashlib.sha256(body).hexdigest()
    event.raw_preview = _raw_preview(body)
    event.summary = f"差旅预审 run={run_id} request={request_id}"[:512]
    event.dispatch = None
    event.route_hits = routed or None
    event.status = "queued" if routed else "unmatched"
    await session.commit()
    if enqueue and routed:
        try:
            await enqueue_event_dispatch(str(event.id))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "travel review ingest: re-enqueue failed for %s: %s",
                event.id,
                exc,
            )
    return str(event.id)


def _dispatch_blob_present(dispatch: Any) -> bool:
    if not isinstance(dispatch, Mapping):
        return False
    for key in ("content", "agent_content", "summary"):
        if str(dispatch.get(key) or "").strip():
            return True
    return False


def _travel_review_event_rank(event: Any) -> tuple[int, float]:
    """越小越优先：有结论 > 进行中 > 普通失败 > 被 supersede 取消；同档取较新。"""
    status = str(getattr(event, "status", "") or "")
    dispatch = getattr(event, "dispatch", None)
    updated = getattr(event, "updated_at", None)
    try:
        # 负时间戳：同档内越新越小
        fresh = -float(updated.timestamp()) if updated is not None else 0.0
    except Exception:  # noqa: BLE001
        fresh = 0.0
    if status == "dispatched" and _dispatch_blob_present(dispatch):
        return (0, fresh)
    if status in {"queued", "received", "routed", "dispatching", "awaiting"}:
        return (1, fresh)
    if status == "failed" and isinstance(dispatch, Mapping) and dispatch.get(
        "cancelled"
    ):
        return (9, fresh)
    if status == "failed":
        return (5, fresh)
    return (3, fresh)


async def find_existing_travel_review_event(
    session: AsyncSession, *, request_id: str
) -> Any:
    """按 requestId 找已有入站：规范键优先，再在旧 ``…:{runId}`` 行里挑最优。"""
    from app.models.event_ingress import InboundEvent
    from app.services.events.ingest_service import _load_existing_event

    rid = str(request_id or "").strip()
    if not rid:
        return None
    source_key = TRAVEL_REVIEW_SOURCE_KEY
    canonical = travel_review_external_id(request_id=rid)
    existing = await _load_existing_event(
        session, source_key=source_key, external_id=canonical
    )
    if existing is not None:
        rank, _ = _travel_review_event_rank(existing)
        # 规范键若只是 supersede 失败壳，继续看历史有结论的行
        if rank < 9:
            return existing

    prefix = travel_review_legacy_external_id_prefix(request_id=rid)
    stmt = select(InboundEvent).where(
        InboundEvent.source_key == source_key,
        InboundEvent.external_id.like(f"{prefix}%"),
    )
    result = await session.execute(stmt)
    rows = list(result.scalars().all())
    if not rows:
        return None if existing is None else existing
    rows.sort(key=_travel_review_event_rank)
    best = rows[0]
    best_rank, _ = _travel_review_event_rank(best)
    if best_rank >= 9:
        # 全是被取消的失败壳 → 当作没有，允许新建规范键
        return None
    return best


async def ingest_travel_review_event(
    session: AsyncSession,
    *,
    request_id: str,
    detail: Mapping[str, Any],
    run_id: str,
    owner_user_id: Any = None,
    enqueue: bool = True,
    force: bool = False,
) -> str:
    """确保来源/路由，写入入站事件并入队派发。同一 requestId 默认只一条事件。

    ``force=True`` 时，若已有事件处于失败/卡住/已派发，则清空结局并重新入队。
    """
    from app.models.event_ingress import InboundEvent
    from app.services.events.dispatch_queue import enqueue_event_dispatch
    from app.services.events.ingest_service import (
        _load_existing_event,
        _match_routes,
        _raw_preview,
    )

    await ensure_travel_review_source_and_route(
        session, owner_user_id=owner_user_id
    )

    source_key = TRAVEL_REVIEW_SOURCE_KEY
    event_type = TRAVEL_REVIEW_EVENT_TYPE
    external_id = travel_review_external_id(request_id=request_id, run_id=run_id)
    existing = await find_existing_travel_review_event(
        session, request_id=request_id
    )
    if existing is not None:
        status = str(getattr(existing, "status", "") or "")
        if force and status in _RESET_ON_FORCE_STATUSES:
            # 旧键迁到规范幂等键，避免同单多行
            if str(getattr(existing, "external_id", "") or "") != external_id:
                conflict = await _load_existing_event(
                    session, source_key=source_key, external_id=external_id
                )
                if conflict is None:
                    existing.external_id = external_id
            return await _reset_event_for_retry(
                session,
                existing,
                detail=detail,
                run_id=run_id,
                request_id=request_id,
                enqueue=enqueue,
            )
        await session.commit()
        await _reenqueue_if_pending(existing, enqueue=enqueue)
        return str(existing.id)

    body = build_travel_review_ingest_body(
        request_id=request_id,
        detail=detail,
        run_id=run_id,
    )
    raw_hash = hashlib.sha256(body).hexdigest()
    flow_name = str(detail.get("flow_name") or "差旅审核")
    subject = f"{flow_name}·{request_id}"
    summary = f"差旅预审 request={request_id}"

    routes = await _match_routes(
        session, source_key=source_key, event_type=event_type
    )
    routed = [r.id for r in routes]
    event_id = str(uuid.uuid4())
    inbound = InboundEvent(
        id=event_id,
        source_key=source_key,
        external_id=external_id,
        type=event_type,
        subject=subject[:512],
        summary=summary[:512],
        detail=body.decode("utf-8"),
        link=None,
        status="queued" if routed else "unmatched",
        route_hits=routed or None,
        dispatch=None,
        raw_hash=raw_hash,
        raw_preview=_raw_preview(body),
    )
    session.add(inbound)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        await ensure_travel_review_source_and_route(
            session, owner_user_id=owner_user_id
        )
        existing = await find_existing_travel_review_event(
            session, request_id=request_id
        )
        if existing is None:
            raise
        await session.commit()
        await _reenqueue_if_pending(existing, enqueue=enqueue)
        return str(existing.id)

    if enqueue and routed:
        try:
            await enqueue_event_dispatch(event_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "travel review ingest: enqueue failed for %s: %s", event_id, exc
            )
    elif not routed:
        logger.warning(
            "travel review ingest: no route for %s type=%s", event_id, event_type
        )
    return event_id
