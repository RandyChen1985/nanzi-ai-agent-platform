"""Webhook ingest: verify → map → idempotent persist → match routes → enqueue.

Runtime path **must not** call LLM. Secret resolution is a deliberate hook for
Task 6/7 credentials-center wiring; P0 accepts a ``plaintext:`` test marker.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_ingress import EventRoute, EventSource, InboundEvent
from app.schemas.event_ingress import IngestResult
from app.services.events.dispatch_queue import enqueue_event_dispatch
from app.services.events.mapping_engine import MappingSpec, StandardEvent, apply_mapping
from app.services.events.verify import EventVerifyError, verify_hmac_sha256

logger = logging.getLogger(__name__)

#: Test / local-only marker. Production sources should store a credentials-center
#: ref; Task 6/7 will resolve those via :func:`get_secret`.
PLAINTEXT_SECRET_PREFIX = "plaintext:"

_RAW_PREVIEW_MAX = 512


class EventSourceNotFound(Exception):
    """Source key missing or disabled (map to HTTP 404)."""


async def get_secret(secret_ref: str) -> str:
    """Resolve ``secret_ref`` to HMAC secret material.

    **P0 stub (Task 5):**
    - ``plaintext:<value>`` → returns ``<value>`` (pytest / local only).
    - Any other ref → ``EventVerifyError`` unless this function is monkeypatched.

    **Task 6/7:** replace / extend this hook to load from the credentials center
    (do not put plaintext secrets into ``mapping_spec`` or route JSON).
    Never call LLM from this path.
    """
    if secret_ref.startswith(PLAINTEXT_SECRET_PREFIX):
        return secret_ref[len(PLAINTEXT_SECRET_PREFIX) :]
    raise EventVerifyError(
        f"secret_ref resolution not implemented for {secret_ref!r}; "
        "use plaintext:… for tests or monkeypatch get_secret"
    )


def mapping_spec_from_dict(data: Optional[Mapping[str, Any]]) -> MappingSpec:
    """Build MappingSpec from a published ``EventSource.mapping_spec`` JSON object."""
    if not data:
        raise ValueError("mapping_spec is empty")
    return MappingSpec(
        external_id=str(data["external_id"]),
        type_template=str(data["type_template"]),
        subject=data.get("subject"),
        summary=data.get("summary"),
        detail=data.get("detail"),
        link=data.get("link"),
        ping_when=data.get("ping_when"),
    )


def type_pattern_matches(event_type: str, pattern: str) -> bool:
    """Exact match, or ``prefix.*`` matching ``prefix`` and ``prefix.<rest>``."""
    if pattern.endswith(".*"):
        prefix = pattern[:-2]
        return event_type == prefix or event_type.startswith(prefix + ".")
    return event_type == pattern


def _headers_as_str_map(headers: Mapping[str, str]) -> dict[str, str]:
    return {str(k): str(v) for k, v in headers.items()}


def _raw_preview(body: bytes) -> str:
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        text = body.decode("utf-8", errors="replace")
    if len(text) <= _RAW_PREVIEW_MAX:
        return text
    return text[:_RAW_PREVIEW_MAX]


async def _load_enabled_source(
    session: AsyncSession, source_key: str
) -> EventSource:
    result = await session.execute(
        select(EventSource).where(EventSource.source_key == source_key)
    )
    source = result.scalar_one_or_none()
    if source is None or not source.enabled:
        raise EventSourceNotFound(source_key)
    return source


async def _match_routes(
    session: AsyncSession, *, source_key: str, event_type: str
) -> list[EventRoute]:
    result = await session.execute(
        select(EventRoute)
        .where(
            EventRoute.enabled.is_(True),
            or_(
                EventRoute.source_key == source_key,
                EventRoute.source_key.is_(None),
            ),
        )
        .order_by(EventRoute.priority.asc(), EventRoute.id.asc())
    )
    candidates = list(result.scalars().all())
    return [r for r in candidates if type_pattern_matches(event_type, r.type_pattern)]


async def _load_existing_event(
    session: AsyncSession, *, source_key: str, external_id: str
) -> Optional[InboundEvent]:
    result = await session.execute(
        select(InboundEvent).where(
            InboundEvent.source_key == source_key,
            InboundEvent.external_id == external_id,
        )
    )
    return result.scalar_one_or_none()


def _route_ids(routes: Sequence[EventRoute]) -> list[str]:
    return [r.id for r in routes]


async def ingest_webhook(
    session: AsyncSession,
    source_key: str,
    body: bytes,
    headers: Mapping[str, str],
) -> IngestResult:
    """Verify, map, persist idempotently, match routes, enqueue at most once.

    Raises:
        EventSourceNotFound: missing or disabled source.
        EventVerifyError: bad / missing signature or unresolvable secret.
        ValueError: body is not JSON object or mapping_spec invalid / missing external_id.
    """
    source = await _load_enabled_source(session, source_key)

    secret_ref = source.secret_ref or ""
    if not secret_ref:
        raise EventVerifyError("source secret_ref is empty")
    secret = await get_secret(secret_ref)

    # null/empty verify_prefix → no prefix (raw hex); e.g. "sha256=" when set.
    verify_prefix = (source.verify_prefix or "").strip() or None
    verify_hmac_sha256(
        body=body,
        headers=_headers_as_str_map(headers),
        secret=secret,
        header_name=source.verify_header or "x-signature",
        prefix=verify_prefix,
    )

    try:
        raw = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("request body must be JSON") from exc
    if not isinstance(raw, dict):
        raise ValueError("request body must be a JSON object")

    spec = mapping_spec_from_dict(source.mapping_spec)
    mapped: list[StandardEvent] = apply_mapping(raw, spec)
    if not mapped:
        return IngestResult(
            event_id=None,
            duplicate=False,
            routed=[],
            queued=False,
            ignored=True,
        )

    std = mapped[0]
    if not std.external_id:
        raise ValueError("mapped event missing external_id")

    raw_hash = hashlib.sha256(body).hexdigest()
    existing = await _load_existing_event(
        session, source_key=source_key, external_id=std.external_id
    )
    if existing is not None:
        hits = existing.route_hits if isinstance(existing.route_hits, list) else []
        return IngestResult(
            event_id=existing.id,
            duplicate=True,
            routed=[str(x) for x in hits],
            queued=False,
            ignored=False,
        )

    event_id = str(uuid.uuid4())
    inbound = InboundEvent(
        id=event_id,
        source_key=source_key,
        external_id=std.external_id,
        type=std.type,
        subject=std.subject,
        summary=std.summary,
        detail=std.detail,
        link=std.link,
        status="received",
        route_hits=None,
        dispatch=None,
        raw_hash=raw_hash,
        raw_preview=_raw_preview(body),
    )
    session.add(inbound)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        existing = await _load_existing_event(
            session, source_key=source_key, external_id=std.external_id
        )
        if existing is None:
            raise
        hits = existing.route_hits if isinstance(existing.route_hits, list) else []
        return IngestResult(
            event_id=existing.id,
            duplicate=True,
            routed=[str(x) for x in hits],
            queued=False,
            ignored=False,
        )

    routes = await _match_routes(
        session, source_key=source_key, event_type=std.type
    )
    routed = _route_ids(routes)
    inbound.route_hits = routed

    if routed:
        inbound.status = "queued"
        # Commit before enqueue so a worker cannot dequeue an invisible row.
        await session.commit()
        await enqueue_event_dispatch(event_id)
        return IngestResult(
            event_id=event_id,
            duplicate=False,
            routed=routed,
            queued=True,
            ignored=False,
        )

    inbound.status = "unmatched"
    await session.flush()
    return IngestResult(
        event_id=event_id,
        duplicate=False,
        routed=[],
        queued=False,
        ignored=False,
    )
