"""内部预审：规范哈希、能力路由、创建/查询与对外状态。"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_ingress import InboundEvent

_REQUEST_KEY_RE = re.compile(r"^[0-9a-f]{64}$")

_HASH_FIELDS = (
    "capability_key",
    "flow_id",
    "node_id",
    "owner_user_id",
    "request_id",
    "review_generation",
    "source_system",
    "source_task_key",
    "task_uuid",
    "workflow_id",
)


class InternalPrecheckError(Exception):
    """内部预审业务校验失败。"""

    def __init__(self, *, status_code: int, error_code: str, message: str) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class CapabilityRoute:
    source_key: str
    event_type: str


def _source_ref_value(source_ref: Mapping | None, key: str):
    if not source_ref:
        return None
    if key not in source_ref:
        return None
    value = source_ref[key]
    if value is None:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    return value


def payload_hash(body: Mapping) -> str:
    source_ref = body.get("source_ref")
    if not isinstance(source_ref, Mapping):
        source_ref = None

    payload = {
        "capability_key": body.get("capability_key"),
        "review_generation": int(body["review_generation"]),
        "owner_user_id": int(body["owner_user_id"]),
        "task_uuid": body.get("task_uuid"),
        "source_system": _source_ref_value(source_ref, "source_system"),
        "request_id": _source_ref_value(source_ref, "request_id"),
        "source_task_key": _source_ref_value(source_ref, "source_task_key"),
        "workflow_id": _source_ref_value(source_ref, "workflow_id"),
        "node_id": _source_ref_value(source_ref, "node_id"),
        "flow_id": _source_ref_value(source_ref, "flow_id"),
    }
    ordered = {key: payload[key] for key in _HASH_FIELDS}
    canonical = json.dumps(
        ordered,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def resolve_capability(capability_key: str, source_ref: Mapping) -> CapabilityRoute:
    key = (capability_key or "").strip()
    if key == "travel_apply":
        return CapabilityRoute(
            source_key="approval-travel-review",
            event_type="approval.travel_review",
        )
    if key == "travel_expense":
        flow_id = _source_ref_value(source_ref, "flow_id")
        if flow_id is None:
            raise InternalPrecheckError(
                status_code=422,
                error_code="capability_unsupported",
                message="差旅报销预审需要填写流程标识 flow_id",
            )
        return CapabilityRoute(
            source_key="approval-travel-expense-review",
            event_type="approval.travel_expense_review",
        )
    raise InternalPrecheckError(
        status_code=422,
        error_code="capability_unsupported",
        message="不支持该预审能力",
    )


def public_status(
    status: str,
    updated_at: datetime | None,
    *,
    now: datetime | None = None,
    stale_after_s: int | None = None,
    has_card: bool = False,
) -> str:
    normalized = (status or "").strip().lower()
    if normalized in {"received", "queued", "routed"}:
        return "pending"
    if normalized == "dispatching":
        # 僵死阈值只认 EVENT_DISPATCH_STALE_S（与 dispatch_worker 回收共用一处配置）
        if stale_after_s is None:
            stale_after_s = _dispatch_stale_after_s()
        reference = now if now is not None else datetime.now(UTC)
        if updated_at is not None and updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        threshold = reference.timestamp() - stale_after_s
        if updated_at is None:
            return "running"
        if updated_at.timestamp() > threshold:
            return "running"
        return "needs_review"
    if normalized == "dispatched":
        return "succeeded" if has_card else "failed"
    if normalized in {"failed", "unmatched"}:
        return "failed"
    return "failed"


def _validate_request_key(request_key: str) -> str:
    key = (request_key or "").strip()
    if not _REQUEST_KEY_RE.match(key):
        raise InternalPrecheckError(
            status_code=422,
            error_code="capability_unsupported",
            message="request_key 须为 64 位小写十六进制",
        )
    return key


def _owner_status(user: Any) -> int | None:
    if user is None:
        return None
    status = getattr(user, "status", None)
    if status is None and isinstance(user, Mapping):
        status = user.get("status")
    if status is None:
        return None
    try:
        return int(status)
    except (TypeError, ValueError):
        return None


async def _find_by_request_key(
    session: AsyncSession,
    *,
    producer_user_id: int,
    request_key: str,
) -> InboundEvent | None:
    result = await session.execute(
        select(InboundEvent).where(
            InboundEvent.producer_user_id == producer_user_id,
            InboundEvent.request_key == request_key,
        )
    )
    return result.scalar_one_or_none()


def _replay_or_conflict(existing: InboundEvent, digest: str) -> InboundEvent:
    if existing.request_payload_hash == digest:
        return existing
    raise InternalPrecheckError(
        status_code=409,
        error_code="payload_conflict",
        message="同一把键的业务参数不一致",
    )


def _detail_json(body: Mapping, source_ref: Mapping | None) -> str:
    payload = {
        "capability_key": body.get("capability_key"),
        "review_generation": int(body["review_generation"]),
        "task_uuid": body.get("task_uuid"),
        "source_ref": dict(source_ref) if source_ref else {},
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _dispatch_stale_after_s() -> int:
    from app.services.events.dispatch_worker import _dispatch_stale_after_s

    return _dispatch_stale_after_s()


def review_content_from_event(event: InboundEvent) -> dict[str, Any] | None:
    """终态结论卡与差旅/报销读卡同一条解析：完整卡才算有结果。"""
    if (event.status or "").strip().lower() != "dispatched":
        return None
    dispatch = event.dispatch
    if not isinstance(dispatch, Mapping):
        return None
    try:
        from app.services.approval.travel_events import resolve_card_from_dispatch

        card = resolve_card_from_dispatch(dispatch)
    except Exception:  # noqa: BLE001 — 解析不出完整卡即视为没有结论
        return None
    return card if isinstance(card, dict) else None


def precheck_public_payload(
    event: InboundEvent,
    *,
    review_content: dict[str, Any] | None | object = ...,
) -> dict[str, Any]:
    if review_content is ...:
        card = review_content_from_event(event)
    else:
        card = review_content  # type: ignore[assignment]
    has_card = isinstance(card, dict)
    pub = public_status(
        str(event.status or ""),
        getattr(event, "updated_at", None),
        stale_after_s=_dispatch_stale_after_s(),
        has_card=has_card,
    )
    return {
        "task_uuid": event.task_uuid,
        "owner_user_id": str(event.executor_user_id),
        "request_key": event.request_key,
        "review_generation": event.review_generation,
        "source_task_key": event.source_task_key,
        "run_id": event.id,
        "event_id": event.id,
        "status": pub,
        "review_content": card if has_card else None,
        "error_code": None,
    }


async def create_or_replay(
    session: AsyncSession,
    *,
    producer_user_id: int,
    body: Mapping,
    load_user: Callable[[int], Awaitable[Any]],
    load_primary_route_id: Callable[[str], Awaitable[str | None]],
    enqueue: Callable[[str], Awaitable[None]],
) -> InboundEvent:
    """建行 + 入队统一走 ``ingest_event``（进站唯一写入器）。

    本函数只保留预审侧业务语义：request_key 幂等（同键同参重放）、
    同键业务参数不一致 409（``_replay_or_conflict``）、执行人校验。
    ``load_primary_route_id`` / ``enqueue`` 仅为调用方签名保留，路由匹配与
    入队均由 ``ingest_event`` 承担。
    """
    request_key = _validate_request_key(str(body.get("request_key") or ""))

    owner_user_id = int(body["owner_user_id"])
    owner = await load_user(owner_user_id)
    if _owner_status(owner) != 1:
        raise InternalPrecheckError(
            status_code=422,
            error_code="owner_invalid",
            message="执行人无效",
        )

    source_ref = body.get("source_ref")
    if not isinstance(source_ref, Mapping):
        source_ref = None
    route = resolve_capability(str(body.get("capability_key") or ""), source_ref or {})
    digest = payload_hash(body)

    existing = await _find_by_request_key(
        session, producer_user_id=producer_user_id, request_key=request_key
    )
    if existing is not None:
        return _replay_or_conflict(existing, digest)

    from app.services.events.ingest_service import ingest_event

    event, _created = await ingest_event(
        session,
        source_key=route.source_key,
        external_id=request_key,
        event_type=route.event_type,
        detail=_detail_json(body, source_ref),
        request_key=request_key,
        extra={
            "producer_user_id": producer_user_id,
            "executor_user_id": owner_user_id,
            "task_uuid": body.get("task_uuid"),
            "source_task_key": _source_ref_value(source_ref, "source_task_key"),
            "request_payload_hash": digest,
            "review_generation": int(body["review_generation"]),
        },
    )
    # 幂等命中（同 source_key+external_id 撞车）仍按预审语义判重放 / 409
    return _replay_or_conflict(event, digest)


async def get_by_request_key(
    session: AsyncSession,
    *,
    producer_user_id: int,
    request_key: str,
) -> InboundEvent:
    key = _validate_request_key(request_key)
    event = await _find_by_request_key(
        session, producer_user_id=producer_user_id, request_key=key
    )
    if event is None:
        raise InternalPrecheckError(
            status_code=404,
            error_code="not_found",
            message="没有这条预审",
        )
    return event