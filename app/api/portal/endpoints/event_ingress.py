"""Portal management APIs for enterprise event ingress.

Admin-only (``require_admin``). Covers event sources, routes, dry-run, inbound
events list/detail, and failed/queued replay. AI mapping assist is Task 8.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_admin
from app.core.orm import get_db_session
from app.models.event_ingress import EventRoute, EventSource, InboundEvent
from app.schemas.event_ingress import (
    DryRunMappedEvent,
    DryRunOut,
    DryRunRequest,
    EventRouteCreate,
    EventRouteListData,
    EventRouteOut,
    EventRouteUpdate,
    EventSourceCreate,
    EventSourceListData,
    EventSourceOut,
    EventSourceUpdate,
    InboundEventListData,
    InboundEventOut,
    MappingAssistOut,
    MappingAssistRequest,
    MappingDraftSave,
    SecretRotateOut,
)
from app.services.events.dispatch_queue import enqueue_event_dispatch
from app.services.events.ingest_service import (
    ENCRYPTED_SECRET_PREFIX,
    PLAINTEXT_SECRET_PREFIX,
    build_encrypted_secret_ref,
    get_secret,
    mapping_spec_from_dict,
    type_pattern_matches,
)
from app.services.events.mapping_assist import MappingAssistError, suggest_mapping
from app.services.events.mapping_engine import apply_mapping
from app.services.events.verify import EventVerifyError, verify_hmac_sha256

logger = logging.getLogger(__name__)

router = APIRouter()

_REPLAYABLE_STATUSES = frozenset({"failed", "queued", "awaiting"})
_RAW_PREVIEW_MAX = 512
_MASKED_PLAINTEXT_SECRET_REF = f"{PLAINTEXT_SECRET_PREFIX}********"
_MASKED_ENCRYPTED_SECRET_REF = f"{ENCRYPTED_SECRET_PREFIX}********"


def mask_secret_ref_for_api(secret_ref: Optional[str]) -> Optional[str]:
    """Never echo raw secret material on GET/list/update responses.

    Rotate still returns plaintext once via ``SecretRotateOut.secret``.
    """
    if not secret_ref:
        return secret_ref
    if secret_ref.startswith(PLAINTEXT_SECRET_PREFIX):
        return _MASKED_PLAINTEXT_SECRET_REF
    if secret_ref.startswith(ENCRYPTED_SECRET_PREFIX):
        return _MASKED_ENCRYPTED_SECRET_REF
    return secret_ref


def _source_out(row: EventSource) -> EventSourceOut:
    out = EventSourceOut.model_validate(row)
    out.secret_ref = mask_secret_ref_for_api(row.secret_ref)
    return out


def _route_out(row: EventRoute) -> EventRouteOut:
    return EventRouteOut.model_validate(row)


def _event_out(row: InboundEvent) -> InboundEventOut:
    return InboundEventOut.model_validate(row)


async def _get_source_or_404(db: AsyncSession, source_id: str) -> EventSource:
    row = await db.get(EventSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="event source not found")
    return row


async def _get_route_or_404(db: AsyncSession, route_id: str) -> EventRoute:
    row = await db.get(EventRoute, route_id)
    if row is None:
        raise HTTPException(status_code=404, detail="event route not found")
    return row


async def _get_event_or_404(db: AsyncSession, event_id: str) -> InboundEvent:
    row = await db.get(InboundEvent, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail="inbound event not found")
    return row


async def _match_routes(
    db: AsyncSession, *, source_key: str, event_type: str
) -> List[EventRoute]:
    result = await db.execute(
        select(EventRoute)
        .where(
            EventRoute.enabled.is_(True),
            (EventRoute.source_key == source_key) | (EventRoute.source_key.is_(None)),
        )
        .order_by(EventRoute.priority.asc(), EventRoute.id.asc())
    )
    candidates = list(result.scalars().all())
    return [r for r in candidates if type_pattern_matches(event_type, r.type_pattern)]


# ---------------------------------------------------------------------------
# Event sources CRUD
# ---------------------------------------------------------------------------


@router.get("/event-sources")
async def list_event_sources(
    enabled: Optional[bool] = Query(None),
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    stmt = select(EventSource).order_by(EventSource.created_at.desc())
    if enabled is not None:
        stmt = stmt.where(EventSource.enabled.is_(enabled))
    rows = list((await db.execute(stmt)).scalars().all())
    return {
        "data": EventSourceListData(
            items=[_source_out(r) for r in rows],
            total=len(rows),
        ).model_dump(mode="json")
    }


@router.post("/event-sources")
async def create_event_source(
    payload: EventSourceCreate,
    admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    verify_prefix = (payload.verify_prefix or "").strip() or None
    owner_raw = admin.get("user_id") if isinstance(admin, dict) else None
    if owner_raw is None and isinstance(admin, dict):
        owner_raw = admin.get("id")
    try:
        owner_user_id = int(owner_raw) if owner_raw is not None else None
    except (TypeError, ValueError):
        owner_user_id = None
    row = EventSource(
        id=str(uuid.uuid4()),
        source_key=payload.source_key.strip(),
        name=payload.name.strip(),
        description=payload.description,
        enabled=payload.enabled,
        verify_header=payload.verify_header or "x-signature",
        verify_prefix=verify_prefix,
        secret_ref=None,
        mapping_spec=None,
        mapping_draft=None,
        owner_user_id=owner_user_id,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="source_key already exists",
        ) from None
    await db.refresh(row)
    return {"data": _source_out(row).model_dump(mode="json")}


@router.get("/event-sources/{source_id}")
async def get_event_source(
    source_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = await _get_source_or_404(db, source_id)
    return {"data": _source_out(row).model_dump(mode="json")}


@router.patch("/event-sources/{source_id}")
async def update_event_source(
    source_id: str,
    payload: EventSourceUpdate,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = await _get_source_or_404(db, source_id)
    data = payload.model_dump(exclude_unset=True)
    if "verify_prefix" in data:
        raw_prefix = data["verify_prefix"]
        data["verify_prefix"] = (raw_prefix or "").strip() or None
    for key, value in data.items():
        setattr(row, key, value)
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return {"data": _source_out(row).model_dump(mode="json")}


@router.delete("/event-sources/{source_id}")
async def delete_event_source(
    source_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Soft-disable: set ``enabled=False`` (history / routes remain readable)."""
    row = await _get_source_or_404(db, source_id)
    row.enabled = False
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return {"data": _source_out(row).model_dump(mode="json")}


@router.post("/event-sources/{source_id}/secret/rotate")
async def rotate_event_source_secret(
    source_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Generate a new HMAC secret; return plaintext once.

    Stores ``secret_ref`` as ``enc:v1:<ciphertext>`` (platform encrypt). Does **not**
    write new ``plaintext:`` refs. Gap: still not a credentials-center secret_key
    with grants/audit/rotation overlap (§10).
    """
    row = await _get_source_or_404(db, source_id)
    plaintext = secrets.token_urlsafe(32)
    secret_ref = build_encrypted_secret_ref(plaintext)
    if secret_ref.startswith(PLAINTEXT_SECRET_PREFIX):
        raise HTTPException(
            status_code=500,
            detail="refusing to persist plaintext: secret_ref",
        )
    row.secret_ref = secret_ref
    row.updated_at = datetime.utcnow()
    await db.commit()
    out = SecretRotateOut(
        secret=plaintext,
        secret_ref=mask_secret_ref_for_api(secret_ref) or secret_ref,
        note=(
            "plaintext returned once; secret_ref stored as enc:v1: (at-rest). "
            "Gap: credentials-center secret_key / grants / audit not wired yet."
        ),
        follow_up="credentials center secret_key wiring",
    )
    return {"data": out.model_dump()}


@router.put("/event-sources/{source_id}/mapping/draft")
async def save_mapping_draft(
    source_id: str,
    payload: MappingDraftSave,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = await _get_source_or_404(db, source_id)
    # Validate shape early so bad drafts fail before dry-run/publish.
    try:
        mapping_spec_from_dict(payload.mapping_draft)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"invalid mapping_draft: {exc}"
        ) from exc
    row.mapping_draft = payload.mapping_draft
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return {"data": _source_out(row).model_dump(mode="json")}


@router.post("/event-sources/{source_id}/mapping/publish")
async def publish_mapping(
    source_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = await _get_source_or_404(db, source_id)
    if not row.mapping_draft:
        raise HTTPException(status_code=400, detail="mapping_draft is empty")
    try:
        mapping_spec_from_dict(row.mapping_draft)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"invalid mapping_draft: {exc}"
        ) from exc
    row.mapping_spec = dict(row.mapping_draft)
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return {"data": _source_out(row).model_dump(mode="json")}


@router.post("/event-sources/{source_id}/mapping/assist")
async def assist_mapping(
    source_id: str,
    payload: MappingAssistRequest,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """AI config-time helper: draft mapping from samples; write ``mapping_draft`` only.

    Does **not** publish ``mapping_spec``. Secrets in samples are redacted before
    the prompt. Admin-only like other event portal routes.
    """
    row = await _get_source_or_404(db, source_id)
    current_mapping = row.mapping_draft or row.mapping_spec
    try:
        draft = await suggest_mapping(
            sample_headers=payload.sample_headers,
            sample_body=payload.sample_body,
            user_hint=payload.user_hint,
            source_name=row.name,
            source_description=row.description,
            verify_header=row.verify_header,
            verify_prefix=row.verify_prefix,
            current_mapping=current_mapping if isinstance(current_mapping, dict) else None,
        )
    except MappingAssistError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - LLM infra failures
        logger.exception("mapping assist LLM failed for source_id=%s", source_id)
        raise HTTPException(
            status_code=502, detail=f"mapping assist failed: {exc}"
        ) from exc

    mapping_dict = draft.to_mapping_dict()
    try:
        mapping_spec_from_dict(mapping_dict)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"invalid mapping draft: {exc}"
        ) from exc

    # Config-time only: never touch published mapping_spec here.
    # Persist assist suggestions for verify_* onto the source so ingest can use them.
    row.mapping_draft = mapping_dict
    if draft.verify_header:
        row.verify_header = draft.verify_header.strip() or row.verify_header
    # Empty / null draft prefix clears the stored prefix (no prefix on verify).
    row.verify_prefix = (draft.verify_prefix or "").strip() or None
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)

    out = MappingAssistOut(
        mapping_draft=mapping_dict,
        verify_header=draft.verify_header,
        verify_prefix=draft.verify_prefix,
        notes=draft.notes,
        discarded_fields=list(draft.discarded_fields),
        source=_source_out(row),
    )
    return {"data": out.model_dump(mode="json")}


@router.post("/event-sources/{source_id}/dry-run")
async def dry_run_event_source(
    source_id: str,
    payload: DryRunRequest,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Apply mapping + show would-be routes; default neither persists nor enqueues."""
    row = await _get_source_or_404(db, source_id)
    verified: Optional[bool] = None

    body_bytes = json.dumps(payload.body, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if payload.verify:
        secret_ref = row.secret_ref or ""
        if not secret_ref:
            raise HTTPException(status_code=400, detail="source secret_ref is empty")
        try:
            secret = await get_secret(secret_ref)
            verify_prefix = (row.verify_prefix or "").strip() or None
            verify_hmac_sha256(
                body=body_bytes,
                headers=payload.headers or {},
                secret=secret,
                header_name=row.verify_header or "x-signature",
                prefix=verify_prefix,
            )
            verified = True
        except EventVerifyError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    mapping_data: Optional[Dict[str, Any]] = None
    if payload.use_draft and row.mapping_draft:
        mapping_data = row.mapping_draft
    elif row.mapping_spec:
        mapping_data = row.mapping_spec
    elif row.mapping_draft:
        mapping_data = row.mapping_draft
    if not mapping_data:
        raise HTTPException(status_code=400, detail="no mapping_draft or mapping_spec")

    try:
        spec = mapping_spec_from_dict(mapping_data)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"invalid mapping: {exc}") from exc

    mapped = apply_mapping(payload.body, spec)
    if not mapped:
        return {
            "data": DryRunOut(
                ignored=True,
                events=[],
                routed=[],
                verified=verified,
                persisted_event_id=None,
                queued=False,
            ).model_dump()
        }

    events_out = [
        DryRunMappedEvent(
            external_id=ev.external_id,
            type=ev.type,
            subject=ev.subject,
            summary=ev.summary,
            detail=ev.detail,
            link=ev.link,
        )
        for ev in mapped
    ]
    primary = mapped[0]
    routes = await _match_routes(
        db, source_key=row.source_key, event_type=primary.type
    )
    routed = [r.id for r in routes]

    persisted_event_id: Optional[str] = None
    queued = False

    if payload.persist:
        if not primary.external_id:
            raise HTTPException(status_code=400, detail="mapped event missing external_id")
        event_id = str(uuid.uuid4())
        preview = body_bytes.decode("utf-8")
        if len(preview) > _RAW_PREVIEW_MAX:
            preview = preview[:_RAW_PREVIEW_MAX]
        inbound = InboundEvent(
            id=event_id,
            source_key=row.source_key,
            external_id=primary.external_id,
            type=primary.type,
            subject=primary.subject,
            summary=primary.summary,
            detail=primary.detail,
            link=primary.link,
            status="queued" if (payload.enqueue and routed) else (
                "unmatched" if not routed else "received"
            ),
            route_hits=routed,
            dispatch=None,
            raw_hash=hashlib.sha256(body_bytes).hexdigest(),
            raw_preview=preview,
        )
        db.add(inbound)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(
                status_code=409, detail="event already exists for this external_id"
            ) from None
        persisted_event_id = event_id
        if payload.enqueue and routed:
            await enqueue_event_dispatch(event_id)
            queued = True

    return {
        "data": DryRunOut(
            ignored=False,
            events=events_out,
            routed=routed,
            verified=verified,
            persisted_event_id=persisted_event_id,
            queued=queued,
        ).model_dump()
    }


# ---------------------------------------------------------------------------
# Event routes CRUD
# ---------------------------------------------------------------------------


@router.get("/event-routes")
async def list_event_routes(
    source_key: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    stmt = select(EventRoute).order_by(
        EventRoute.priority.asc(), EventRoute.created_at.desc()
    )
    if source_key is not None:
        stmt = stmt.where(EventRoute.source_key == source_key)
    if enabled is not None:
        stmt = stmt.where(EventRoute.enabled.is_(enabled))
    rows = list((await db.execute(stmt)).scalars().all())
    return {
        "data": EventRouteListData(
            items=[_route_out(r) for r in rows],
            total=len(rows),
        ).model_dump(mode="json")
    }


@router.post("/event-routes")
async def create_event_route(
    payload: EventRouteCreate,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = EventRoute(
        id=str(uuid.uuid4()),
        source_key=payload.source_key,
        type_pattern=payload.type_pattern,
        dispatch_mode=payload.dispatch_mode,
        target_agent_id=payload.target_agent_id,
        priority=payload.priority,
        enabled=payload.enabled,
        prompt_template=payload.prompt_template,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {"data": _route_out(row).model_dump(mode="json")}


@router.get("/event-routes/{route_id}")
async def get_event_route(
    route_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = await _get_route_or_404(db, route_id)
    return {"data": _route_out(row).model_dump(mode="json")}


@router.patch("/event-routes/{route_id}")
async def update_event_route(
    route_id: str,
    payload: EventRouteUpdate,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = await _get_route_or_404(db, route_id)
    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        setattr(row, key, value)
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return {"data": _route_out(row).model_dump(mode="json")}


@router.delete("/event-routes/{route_id}")
async def delete_event_route(
    route_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Soft-disable route (enabled=False)."""
    row = await _get_route_or_404(db, route_id)
    row.enabled = False
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return {"data": _route_out(row).model_dump(mode="json")}


# ---------------------------------------------------------------------------
# Inbound events
# ---------------------------------------------------------------------------


@router.get("/inbound-events")
async def list_inbound_events(
    source_key: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    filters = []
    if source_key:
        filters.append(InboundEvent.source_key == source_key)
    if status_filter:
        filters.append(InboundEvent.status == status_filter)

    count_stmt = select(func.count()).select_from(InboundEvent)
    list_stmt = select(InboundEvent).order_by(InboundEvent.created_at.desc())
    for f in filters:
        count_stmt = count_stmt.where(f)
        list_stmt = list_stmt.where(f)

    total = int((await db.execute(count_stmt)).scalar_one())
    rows = list(
        (
            await db.execute(list_stmt.offset((page - 1) * size).limit(size))
        ).scalars().all()
    )
    return {
        "data": InboundEventListData(
            items=[_event_out(r) for r in rows],
            total=total,
        ).model_dump(mode="json")
    }


@router.get("/inbound-events/{event_id}")
async def get_inbound_event(
    event_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    row = await _get_event_or_404(db, event_id)
    return {"data": _event_out(row).model_dump(mode="json")}


@router.post("/inbound-events/{event_id}/replay")
async def replay_inbound_event(
    event_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Re-enqueue ``failed`` / ``queued`` / ``awaiting`` events (claim mutex via queued)."""
    row = await _get_event_or_404(db, event_id)
    if row.status not in _REPLAYABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                "only failed/queued/awaiting events can be replayed "
                f"(status={row.status})"
            ),
        )
    row.status = "queued"
    row.updated_at = datetime.utcnow()
    await db.commit()
    await enqueue_event_dispatch(event_id)
    await db.refresh(row)
    return {"data": _event_out(row).model_dump(mode="json")}
