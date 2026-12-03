"""Webhook ingest: verify → map → idempotent persist → match routes → enqueue.

Runtime path **must not** call LLM. Secret resolution supports legacy
``plaintext:`` (tests / old rows) and at-rest ``enc:v1:`` (platform encrypt).
Full credentials-center grants/audit wiring remains a known gap (§10).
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
from app.services.events.ip_policy import assert_ip_allowed
from app.services.events.mapping_engine import MappingSpec, StandardEvent, apply_mapping
from app.services.events.verify import EventVerifyError, verify_hmac_sha256
from app.utils.masking import mask_sensitive_data

logger = logging.getLogger(__name__)

#: Legacy / test-only marker. New rotates must not write this prefix.
PLAINTEXT_SECRET_PREFIX = "plaintext:"
#: At-rest encryption via platform API-key manager (same pattern as MCP auth).
#: Gap: not yet a credentials-center ``secret_key`` with grants/audit/rotation overlap.
ENCRYPTED_SECRET_PREFIX = "enc:v1:"

_RAW_PREVIEW_MAX = 512
#: 主动调用（入站）时：本进程真在跑的不打断；僵死 dispatching 与其它状态一律重置入队。
#: 查结局轮询不走此路径（只读）。
_ACTIVE_RUN_STATUSES = frozenset({"dispatching"})


def is_event_dispatch_in_flight(event_id: str) -> bool:
    """可 monkeypatch；默认问本进程 dispatch worker。"""
    from app.services.events.dispatch_worker import (
        is_event_dispatch_in_flight as _live,
    )

    return bool(_live(event_id))


class EventSourceNotFound(Exception):
    """Source key missing or disabled (map to HTTP 404)."""


def build_encrypted_secret_ref(plaintext: str) -> str:
    """Encrypt HMAC material for ``EventSource.secret_ref`` (no plaintext: writes)."""
    from app.utils.encryption import get_api_key_manager

    cipher = get_api_key_manager().encrypt_api_key(plaintext)
    return f"{ENCRYPTED_SECRET_PREFIX}{cipher}"


async def get_secret(secret_ref: str) -> str:
    """Resolve ``secret_ref`` to HMAC secret material.

    - ``plaintext:<value>`` → legacy / pytest only (still readable).
    - ``enc:v1:<ciphertext>`` → decrypt via platform key manager.
    - Other refs → ``EventVerifyError`` (credentials-center key lookup not wired).

    Never call LLM from this path.
    """
    if secret_ref.startswith(PLAINTEXT_SECRET_PREFIX):
        return secret_ref[len(PLAINTEXT_SECRET_PREFIX) :]
    if secret_ref.startswith(ENCRYPTED_SECRET_PREFIX):
        from app.utils.encryption import get_api_key_manager

        cipher = secret_ref[len(ENCRYPTED_SECRET_PREFIX) :]
        try:
            return get_api_key_manager().decrypt_api_key(cipher)
        except Exception as exc:  # noqa: BLE001
            raise EventVerifyError(
                f"failed to decrypt enc:v1: secret_ref: {exc}"
            ) from exc
    raise EventVerifyError(
        f"secret_ref resolution not implemented for {secret_ref!r}; "
        "use enc:v1:… (rotate) or plaintext:… (legacy tests) or monkeypatch get_secret. "
        "Credentials-center secret_key wiring is still a §10 gap."
    )


async def _maybe_reenqueue_duplicate(
    session: AsyncSession, existing: InboundEvent
) -> IngestResult:
    """同键再调用：仍返回同一事件行（幂等），但主动调用须入队执行。

    - ``dispatching`` 且本进程真在跑：不打断、不写库（避免空 commit 刷新 updated_at）。
    - 僵死 ``dispatching`` / 其它有路由状态：清空结局 → ``queued`` → LPUSH。
    """
    hits = existing.route_hits if isinstance(existing.route_hits, list) else []
    routed = [str(x) for x in hits]
    status = str(existing.status or "")
    if not routed:
        return IngestResult(
            event_id=existing.id,
            duplicate=True,
            routed=routed,
            queued=False,
            ignored=False,
        )
    if status in _ACTIVE_RUN_STATUSES and is_event_dispatch_in_flight(
        str(existing.id)
    ):
        return IngestResult(
            event_id=existing.id,
            duplicate=True,
            routed=routed,
            queued=False,
            ignored=False,
        )
    existing.status = "queued"
    existing.dispatch = None
    try:
        await session.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "event ingest: reset duplicate for re-run failed %s: %s",
            existing.id,
            exc,
            exc_info=True,
        )
        await session.rollback()
        return IngestResult(
            event_id=existing.id,
            duplicate=True,
            routed=routed,
            queued=False,
            ignored=False,
        )
    try:
        await enqueue_event_dispatch(existing.id)
        return IngestResult(
            event_id=existing.id,
            duplicate=True,
            routed=routed,
            queued=True,
            ignored=False,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "event ingest: re-enqueue failed for duplicate %s: %s",
            existing.id,
            exc,
            exc_info=True,
        )
        return IngestResult(
            event_id=existing.id,
            duplicate=True,
            routed=routed,
            queued=False,
            ignored=False,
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
    masked = mask_sensitive_data(text)
    if not isinstance(masked, str):
        masked = json.dumps(masked, ensure_ascii=False)
    if len(masked) <= _RAW_PREVIEW_MAX:
        return masked
    return masked[:_RAW_PREVIEW_MAX]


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
    *,
    client_ip: str,
) -> IngestResult:
    """Verify, map, persist idempotently, match routes, enqueue at most once.

    Raises:
        EventSourceNotFound: missing or disabled source.
        IpPolicyError: client IP not allowed by source ``ip_policy_json``.
        EventVerifyError: bad / missing signature or unresolvable secret.
        ValueError: body is not JSON object or mapping_spec invalid / missing external_id.
    """
    source = await _load_enabled_source(session, source_key)

    assert_ip_allowed(client_ip, source.ip_policy_json)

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
        return await _maybe_reenqueue_duplicate(session, existing)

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
        return await _maybe_reenqueue_duplicate(session, existing)

    routes = await _match_routes(
        session, source_key=source_key, event_type=std.type
    )
    routed = _route_ids(routes)
    inbound.route_hits = routed

    if routed:
        inbound.status = "queued"
        # Commit before enqueue so a worker cannot dequeue an invisible row.
        await session.commit()
        try:
            await enqueue_event_dispatch(event_id)
        except Exception as exc:  # noqa: BLE001
            # Leave status=queued so a later duplicate/retry can re-enqueue (§10).
            logger.error(
                "ingest: enqueue failed after commit for %s: %s",
                event_id,
                exc,
                exc_info=True,
            )
            return IngestResult(
                event_id=event_id,
                duplicate=False,
                routed=routed,
                queued=False,
                ignored=False,
            )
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
