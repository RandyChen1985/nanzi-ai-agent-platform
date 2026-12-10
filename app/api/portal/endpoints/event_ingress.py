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

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_admin
from app.core.orm import get_db_session
from app.services.auth_service import AuthService
from app.models.event_ingress import (
    EventOutcomeQueryLog,
    EventRoute,
    EventSource,
    InboundEvent,
)
from app.schemas.event_ingress import (
    DryRunMappedEvent,
    DryRunOut,
    DryRunRequest,
    IntegrationProbeOut,
    IntegrationProbeRequest,
    IntegrationProbeStepOut,
    EventRouteCreate,
    EventRouteListData,
    EventRouteOut,
    EventRouteUpdate,
    EventSourceCreate,
    EventSourceListData,
    EventSourceOut,
    EventSourceUpdate,
    IpPolicyRule,
    InboundEventListData,
    InboundEventOut,
    OutcomeQueryLogListData,
    OutcomeQueryLogOut,
    MappingAssistOut,
    MappingAssistRequest,
    MappingDraftSave,
    SecretRotateOut,
    SourceMdDocumentPreview,
    SourceMdImportApplyOut,
    SourceMdImportApplyRequest,
    SourceMdImportPreviewOut,
    SourceMdImportPreviewRequest,
    SourceMdRoutePreview,
)
from app.services.events.dispatch_queue import enqueue_event_dispatch
from app.services.events.integration_probe import run_integration_probe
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
from app.services.events.source_md import (
    SourceMdDocument,
    SourceMdError,
    document_from_orm,
    dumps_source_md,
    loads_source_md,
)
from app.services.events.source_md_ai import normalize_markdown, render_readable_body
from app.services.events.verify import EventVerifyError, verify_hmac_sha256

logger = logging.getLogger(__name__)

router = APIRouter()

#: 排队中只是等领取，重放无意义；仅失败 / 待介入可补队。
_REPLAYABLE_STATUSES = frozenset({"failed", "awaiting"})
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


def _map_ip_policy(json_val: Any) -> Optional[List[IpPolicyRule]]:
    if json_val is None:
        return None
    if not isinstance(json_val, list):
        return None
    return [IpPolicyRule.model_validate(entry) for entry in json_val]


def _source_out(row: EventSource) -> EventSourceOut:
    out = EventSourceOut.model_validate(row)
    out.secret_ref = mask_secret_ref_for_api(row.secret_ref)
    out.ip_policy = _map_ip_policy(row.ip_policy_json)
    return out


def _route_out(row: EventRoute) -> EventRouteOut:
    return EventRouteOut.model_validate(row)


def _event_out(
    row: InboundEvent,
    *,
    outcome_query_count: int = 0,
    outcome_query_last_at: Optional[datetime] = None,
) -> InboundEventOut:
    out = InboundEventOut.model_validate(row)
    out.outcome_query_count = outcome_query_count
    out.outcome_query_last_at = outcome_query_last_at
    return out


async def _outcome_query_counts_by_event_ids(
    db: AsyncSession, event_ids: List[str]
) -> Dict[str, int]:
    if not event_ids:
        return {}
    result = await db.execute(
        select(EventOutcomeQueryLog.event_id, func.count())
        .where(EventOutcomeQueryLog.event_id.in_(event_ids))
        .group_by(EventOutcomeQueryLog.event_id)
    )
    return {str(eid): int(cnt) for eid, cnt in result.all() if eid is not None}


async def _outcome_query_stats_for_event(
    db: AsyncSession, event_id: str
) -> tuple[int, Optional[datetime]]:
    row = (
        await db.execute(
            select(
                func.count(EventOutcomeQueryLog.id),
                func.max(EventOutcomeQueryLog.created_at),
            ).where(EventOutcomeQueryLog.event_id == event_id)
        )
    ).one()
    count = int(row[0] or 0)
    last_at = row[1]
    return count, last_at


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


def _owner_user_id_from_admin(admin: Dict) -> Optional[int]:
    owner_raw = admin.get("user_id") if isinstance(admin, dict) else None
    if owner_raw is None and isinstance(admin, dict):
        owner_raw = admin.get("id")
    try:
        return int(owner_raw) if owner_raw is not None else None
    except (TypeError, ValueError):
        return None


def _mask_document_secret_for_preview(secret: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Align with default MD export: never echo ``secret.value`` on preview API."""
    raw = dict(secret or {})
    if raw.get("mode") == "plaintext" and raw.get("value"):
        return {"mode": "ref", "hint": "configured"}
    redacted = dict(raw)
    redacted.pop("value", None)
    if redacted.get("mode") == "plaintext":
        return {"mode": "ref", "hint": "configured"}
    return redacted or {"mode": "ref", "hint": "missing"}


def _document_to_preview(doc: SourceMdDocument) -> SourceMdDocumentPreview:
    return SourceMdDocumentPreview(
        source_key=doc.source_key,
        name=doc.name,
        description=doc.description,
        enabled=doc.enabled,
        verify_header=doc.verify_header,
        verify_prefix=doc.verify_prefix,
        secret=_mask_document_secret_for_preview(doc.secret),
        mapping=dict(doc.mapping or {}),
        routes=[
            SourceMdRoutePreview(
                type_pattern=r.type_pattern,
                dispatch_mode=r.dispatch_mode,  # type: ignore[arg-type]
                target_agent_id=r.target_agent_id,
                priority=r.priority,
                enabled=r.enabled,
            )
            for r in doc.routes
        ],
    )


def _flatten_document_payload(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Accept flat preview shape or frontmatter-like ``verify`` nesting."""
    payload = dict(raw)
    verify = payload.get("verify")
    if isinstance(verify, dict):
        payload.setdefault("verify_header", verify.get("header") or "x-signature")
        if "prefix" in verify and "verify_prefix" not in payload:
            payload["verify_prefix"] = verify.get("prefix")
        if "secret" in verify and "secret" not in payload:
            payload["secret"] = verify.get("secret")
    return payload


async def _resolve_source_md_document(
    *,
    markdown: Optional[str],
    document: Optional[Dict[str, Any]],
    use_ai: bool,
) -> SourceMdDocument:
    if markdown and str(markdown).strip():
        text = str(markdown)
        if use_ai:
            try:
                text = await normalize_markdown(text)
            except SourceMdError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            return loads_source_md(text)
        except SourceMdError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if document and isinstance(document, dict):
        try:
            return SourceMdDocument.from_dict(_flatten_document_payload(document))
        except SourceMdError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise HTTPException(
        status_code=400,
        detail="markdown or document is required",
    )


async def _routes_for_source(db: AsyncSession, source_key: str) -> List[EventRoute]:
    result = await db.execute(
        select(EventRoute)
        .where(EventRoute.source_key == source_key)
        .order_by(EventRoute.priority.asc(), EventRoute.id.asc())
    )
    return list(result.scalars().all())


async def _source_by_key(
    db: AsyncSession, source_key: str
) -> Optional[EventSource]:
    result = await db.execute(
        select(EventSource).where(EventSource.source_key == source_key)
    )
    return result.scalar_one_or_none()


def _route_align_key(source_key: str, type_pattern: str, target_agent_id: str) -> tuple:
    return (source_key, type_pattern, target_agent_id)


def _missing_route_warning(
    existing: List[EventRoute], md_keys: set
) -> Optional[str]:
    orphan = [
        r
        for r in existing
        if _route_align_key(
            r.source_key or "", r.type_pattern, r.target_agent_id
        )
        not in md_keys
    ]
    if not orphan:
        return None
    return (
        f"库中另有 {len(orphan)} 条路由未出现在 MD 中，应用时不会删除"
    )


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
        owner_user_id=_owner_user_id_from_admin(admin),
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


@router.post("/event-sources/import/preview")
async def preview_event_source_md(
    payload: SourceMdImportPreviewRequest,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Parse MD into a structured preview — no DB writes."""
    doc = await _resolve_source_md_document(
        markdown=payload.markdown,
        document=None,
        use_ai=payload.use_ai,
    )
    existing = await _source_by_key(db, doc.source_key)
    warnings: List[str] = []
    if existing is not None:
        warnings.append(f"来源 `{doc.source_key}` 已存在，确认后将覆盖名称/验签/映射草稿等字段")
        existing_routes = await _routes_for_source(db, doc.source_key)
        md_keys = {
            _route_align_key(doc.source_key, r.type_pattern, r.target_agent_id)
            for r in doc.routes
        }
        miss = _missing_route_warning(existing_routes, md_keys)
        if miss:
            warnings.append(miss)
    secret = doc.secret or {}
    if secret.get("mode") == "plaintext" and secret.get("value"):
        warnings.append("预览含明文密钥；确认应用后将写入 plaintext: 引用（仅开发/本机路径）")
    warnings.append("映射将写入草稿，不会自动发布")

    out = SourceMdImportPreviewOut(
        document=_document_to_preview(doc),
        warnings=warnings,
        exists=existing is not None,
        source_id=existing.id if existing is not None else None,
    )
    return {"data": out.model_dump(mode="json")}


@router.post("/event-sources/import/apply")
async def apply_event_source_md(
    payload: SourceMdImportApplyRequest,
    admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Upsert source + draft mapping + routes from MD / preview document."""
    doc = await _resolve_source_md_document(
        markdown=payload.markdown,
        document=payload.document,
        use_ai=payload.use_ai,
    )
    try:
        mapping_spec_from_dict(doc.mapping)
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"invalid mapping: {exc}"
        ) from exc

    existing = await _source_by_key(db, doc.source_key)
    created = existing is None
    warnings: List[str] = []

    verify_prefix = (doc.verify_prefix or "").strip() or None
    if existing is None:
        row = EventSource(
            id=str(uuid.uuid4()),
            source_key=doc.source_key.strip(),
            name=doc.name.strip(),
            description=doc.description,
            enabled=bool(doc.enabled),
            verify_header=doc.verify_header or "x-signature",
            verify_prefix=verify_prefix,
            secret_ref=None,
            mapping_spec=None,
            mapping_draft=dict(doc.mapping),
            owner_user_id=_owner_user_id_from_admin(admin),
        )
        db.add(row)
    else:
        row = existing
        row.name = doc.name.strip()
        row.description = doc.description
        if not payload.keep_enabled:
            row.enabled = bool(doc.enabled)
        row.verify_header = doc.verify_header or "x-signature"
        row.verify_prefix = verify_prefix
        row.mapping_draft = dict(doc.mapping)
        row.updated_at = datetime.utcnow()

    secret = doc.secret or {}
    if secret.get("mode") == "plaintext":
        value = secret.get("value")
        if value is None or str(value) == "":
            raise HTTPException(
                status_code=400,
                detail="secret.mode=plaintext requires a non-empty value",
            )
        row.secret_ref = f"{PLAINTEXT_SECRET_PREFIX}{value}"
        warnings.append("已写入 plaintext: 密钥引用（开发路径）")

    existing_routes = await _routes_for_source(db, doc.source_key)
    by_key = {
        _route_align_key(r.source_key or "", r.type_pattern, r.target_agent_id): r
        for r in existing_routes
    }
    md_keys: set = set()
    applied_routes: List[EventRoute] = []
    for route_doc in doc.routes:
        key = _route_align_key(
            doc.source_key, route_doc.type_pattern, route_doc.target_agent_id
        )
        md_keys.add(key)
        hit = by_key.get(key)
        if hit is None:
            hit = EventRoute(
                id=str(uuid.uuid4()),
                source_key=doc.source_key,
                type_pattern=route_doc.type_pattern,
                dispatch_mode=route_doc.dispatch_mode,
                target_agent_id=route_doc.target_agent_id,
                priority=route_doc.priority,
                enabled=route_doc.enabled,
            )
            db.add(hit)
        else:
            hit.dispatch_mode = route_doc.dispatch_mode
            hit.priority = route_doc.priority
            hit.enabled = route_doc.enabled
            hit.updated_at = datetime.utcnow()
        applied_routes.append(hit)

    miss = _missing_route_warning(existing_routes, md_keys)
    if miss:
        warnings.append(miss)
    warnings.append("映射已写入草稿，请试投后发布")

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="source_key conflict during apply",
        ) from None

    await db.refresh(row)
    for r in applied_routes:
        await db.refresh(r)

    out = SourceMdImportApplyOut(
        source=_source_out(row),
        routes=[_route_out(r) for r in applied_routes],
        warnings=warnings,
        created=created,
    )
    return {"data": out.model_dump(mode="json")}


@router.get("/event-sources/{source_id}/export.md")
async def export_event_source_md(
    source_id: str,
    include_secret: int = Query(0, ge=0, le=1),
    readable: int = Query(1, ge=0, le=1),
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Export one source as Markdown (DB remains source of truth)."""
    row = await _get_source_or_404(db, source_id)
    mapping = row.mapping_spec or row.mapping_draft
    if not mapping:
        raise HTTPException(
            status_code=400,
            detail="source has no mapping_spec or mapping_draft to export",
        )
    routes = await _routes_for_source(db, row.source_key)
    try:
        doc = document_from_orm(
            source_key=row.source_key,
            name=row.name,
            description=row.description,
            enabled=bool(row.enabled),
            verify_header=row.verify_header or "x-signature",
            verify_prefix=row.verify_prefix,
            secret_ref=row.secret_ref,
            mapping=mapping,
            routes=[
                {
                    "type_pattern": r.type_pattern,
                    "dispatch_mode": r.dispatch_mode,
                    "target_agent_id": r.target_agent_id,
                    "priority": r.priority,
                    "enabled": r.enabled,
                }
                for r in routes
            ],
        )
    except SourceMdError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if readable:
        doc.body = await render_readable_body(doc)
    else:
        doc.body = ""

    want_secret = bool(include_secret)
    md = dumps_source_md(doc, include_secret=want_secret)
    if want_secret:
        logger.info(
            "event_source_md_export_with_secret source_id=%s source_key=%s",
            row.id,
            row.source_key,
        )

    filename = f"event-source-{row.source_key}.md"
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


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
    if "ip_policy" in data:
        from app.services.events.ip_policy import normalize_ip_policy

        try:
            raw_policy = data.pop("ip_policy")
            if raw_policy is None:
                data["ip_policy_json"] = None
            else:
                data["ip_policy_json"] = normalize_ip_policy(raw_policy)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
    """Apply mapping + show would-be routes; default neither persists nor enqueues.

    ``persist=true`` 是真实进站试投：建行 / 路由匹配 / 入队统一走 ``ingest_event``
    （进站唯一写入器）；``persist=false`` 只做映射与路由预览，不落库。
    """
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
        preview = body_bytes.decode("utf-8")
        if len(preview) > _RAW_PREVIEW_MAX:
            preview = preview[:_RAW_PREVIEW_MAX]
        from app.services.events.ingest_service import ingest_event

        inbound, _created = await ingest_event(
            db,
            source_key=row.source_key,
            external_id=primary.external_id,
            event_type=primary.type,
            subject=primary.subject,
            summary=primary.summary,
            detail=primary.detail,
            link=primary.link,
            raw_hash=hashlib.sha256(body_bytes).hexdigest(),
            raw_preview=preview,
        )
        persisted_event_id = str(inbound.id)
        queued = str(getattr(inbound, "status", "") or "").strip().lower() == "queued"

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


@router.post("/event-sources/{source_id}/integration-probe")
async def probe_event_source_integration(
    source_id: str,
    request: Request,
    payload: Optional[IntegrationProbeRequest] = None,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """管理员一键验通：IP / HMAC 入站 / 路由 / 查结局（不等待 Agent done）。"""
    row = await _get_source_or_404(db, source_id)
    client_ip = AuthService.resolve_client_ip(request)
    body = payload.body if payload is not None else None
    result = await run_integration_probe(
        db, row, client_ip=client_ip, body=body
    )
    out = IntegrationProbeOut(
        ok=result.ok,
        event_id=result.event_id,
        probe_external_id=result.probe_external_id,
        steps=[
            IntegrationProbeStepOut(
                id=s.id,
                ok=s.ok,
                title=s.title,
                detail=s.detail,
                skipped=s.skipped,
            )
            for s in result.steps
        ],
    )
    return {"data": out.model_dump(mode="json")}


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
    q: Optional[str] = Query(None, description="关键字：外部编号/摘要/主题模糊"),
    type_filter: Optional[str] = Query(None, alias="type", description="事件类型模糊"),
    created_from: Optional[str] = Query(None, description="创建时间起（ISO 日期或日期时间）"),
    created_to: Optional[str] = Query(None, description="创建时间止（ISO 日期或日期时间）"),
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
    if q and q.strip():
        kw = f"%{q.strip()}%"
        filters.append(
            or_(
                InboundEvent.external_id.like(kw),
                InboundEvent.summary.like(kw),
                InboundEvent.subject.like(kw),
            )
        )
    if type_filter and type_filter.strip():
        filters.append(InboundEvent.type.like(f"%{type_filter.strip()}%"))
    if created_from and created_from.strip():
        try:
            filters.append(
                InboundEvent.created_at >= datetime.fromisoformat(created_from.strip())
            )
        except ValueError:
            raise HTTPException(status_code=422, detail="created_from 不是合法时间")
    if created_to and created_to.strip():
        try:
            filters.append(
                InboundEvent.created_at <= datetime.fromisoformat(created_to.strip())
            )
        except ValueError:
            raise HTTPException(status_code=422, detail="created_to 不是合法时间")

    count_stmt = select(func.count()).select_from(InboundEvent)
    # 同单幂等复用只推 updated_at；按最近活动倒序，再请求的行会浮到前面
    list_stmt = select(InboundEvent).order_by(InboundEvent.updated_at.desc())
    for f in filters:
        count_stmt = count_stmt.where(f)
        list_stmt = list_stmt.where(f)

    total = int((await db.execute(count_stmt)).scalar_one())
    rows = list(
        (
            await db.execute(list_stmt.offset((page - 1) * size).limit(size))
        ).scalars().all()
    )
    counts = await _outcome_query_counts_by_event_ids(db, [r.id for r in rows])
    return {
        "data": InboundEventListData(
            items=[
                _event_out(r, outcome_query_count=counts.get(r.id, 0))
                for r in rows
            ],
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
    oq_count, oq_last = await _outcome_query_stats_for_event(db, event_id)
    return {
        "data": _event_out(
            row,
            outcome_query_count=oq_count,
            outcome_query_last_at=oq_last,
        ).model_dump(mode="json")
    }


@router.get("/inbound-events/{event_id}/outcome-queries")
async def list_outcome_queries(
    event_id: str,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    await _get_event_or_404(db, event_id)
    filters = [EventOutcomeQueryLog.event_id == event_id]
    count_stmt = select(func.count()).select_from(EventOutcomeQueryLog).where(*filters)
    list_stmt = (
        select(EventOutcomeQueryLog)
        .where(*filters)
        .order_by(EventOutcomeQueryLog.created_at.desc())
    )
    total = int((await db.execute(count_stmt)).scalar_one())
    rows = list(
        (
            await db.execute(list_stmt.offset((page - 1) * size).limit(size))
        ).scalars().all()
    )
    return {
        "data": OutcomeQueryLogListData(
            items=[OutcomeQueryLogOut.model_validate(r) for r in rows],
            total=total,
        ).model_dump(mode="json")
    }


@router.post("/inbound-events/{event_id}/replay")
async def replay_inbound_event(
    event_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """Re-enqueue ``failed`` / ``awaiting`` events (claim mutex via queued).

    重放就两步：置 ``status="queued"`` + 清 ``dispatch``，再 ``enqueue_event_dispatch``；
    不自建其它入队/回收逻辑（回收/补队只在 dispatch_worker 一处）。
    """
    row = await _get_event_or_404(db, event_id)
    if row.status not in _REPLAYABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                "only failed/awaiting events can be replayed "
                f"(status={row.status})"
            ),
        )
    row.status = "queued"
    row.dispatch = None
    await db.commit()
    await enqueue_event_dispatch(event_id)
    await db.refresh(row)
    return {"data": _event_out(row).model_dump(mode="json")}


#: 可停止（未跑完）与可删除（终态）的状态集合
_STOPPABLE_STATUSES = frozenset({"queued", "dispatching"})
_DELETABLE_STATUSES = frozenset(
    {"dispatched", "failed", "awaiting", "unmatched", "cancelled"}
)


def _retrigger_external_id(old: str) -> str:
    """重新触发 = 新一次运行：复合键（≥3 段）换尾段 run_id；否则补一段流水。"""
    parts = (old or "").split(":")
    if len(parts) >= 3:
        parts[-1] = uuid.uuid4().hex
        return ":".join(parts)
    return f"{old}:{uuid.uuid4().hex}"


@router.post("/inbound-events/{event_id}/stop")
async def stop_inbound_event(
    event_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """停止未跑完的事件：``queued`` / ``dispatching`` → ``cancelled`` 终态。

    ``dispatching`` 为协作式停止：worker 落卡前检查状态，已取消则放弃落卡。
    """
    row = await _get_event_or_404(db, event_id)
    if row.status not in _STOPPABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                "only queued/dispatching events can be stopped "
                f"(status={row.status})"
            ),
        )
    row.status = "cancelled"
    row.dispatch = {"cancelled": True, "error": "手动停止"}
    await db.commit()
    await db.refresh(row)
    return {"data": _event_out(row).model_dump(mode="json")}


@router.post("/inbound-events/{event_id}/re-trigger")
async def retrigger_inbound_event(
    event_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """重新触发：按原 payload 复制为新事件（换 run_id）重新执行。

    与重放（replay）的区别：replay 复用原事件补队重跑；re-trigger 产出**新事件**
    （新一次运行），任何状态都可触发，历史互不覆盖。
    """
    row = await _get_event_or_404(db, event_id)
    new_ext = _retrigger_external_id(row.external_id or "")
    raw_preview = row.raw_preview or ""
    try:
        payload = json.loads(raw_preview)
        if isinstance(payload, dict):
            payload["run_id"] = new_ext.rsplit(":", 1)[-1]
            raw_preview = json.dumps(payload, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        pass
    new_row = InboundEvent(
        id=str(uuid.uuid4()),
        source_key=row.source_key,
        external_id=new_ext,
        type=row.type,
        subject=row.subject,
        summary=row.summary,
        detail=row.detail,
        link=row.link,
        status="queued",
        route_hits=list(row.route_hits or []),
        raw_hash=row.raw_hash,
        raw_preview=raw_preview,
        producer_user_id=row.producer_user_id,
        executor_user_id=row.executor_user_id,
    )
    db.add(new_row)
    await db.commit()
    await enqueue_event_dispatch(str(new_row.id))
    await db.refresh(new_row)
    return {"data": _event_out(new_row).model_dump(mode="json")}


@router.delete("/inbound-events/{event_id}")
async def delete_inbound_event(
    event_id: str,
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """删除终态事件；未跑完（queued/dispatching）先停止再删除。"""
    row = await _get_event_or_404(db, event_id)
    if row.status not in _DELETABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                "only terminal events can be deleted "
                f"(status={row.status}); stop it first"
            ),
        )
    await db.delete(row)
    await db.commit()
    return {"data": {"deleted": event_id}}


@router.post("/inbound-events/batch-action")
async def batch_action_inbound_events(
    payload: Dict[str, Any],
    _admin: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """批量操作：``{action: replay|stop|re-trigger|delete, ids: [...]}``。

    逐条执行单条处理器，返回 ``{succeeded, failed:[{id, error}]}`` 明细，
    单条失败不影响其余（前端按明细提示）。
    """
    action = str(payload.get("action") or "")
    ids = [str(i) for i in (payload.get("ids") or []) if i]
    handlers = {
        "replay": replay_inbound_event,
        "stop": stop_inbound_event,
        "re-trigger": retrigger_inbound_event,
        "delete": delete_inbound_event,
    }
    if action not in handlers:
        raise HTTPException(
            status_code=400,
            detail="action must be replay|stop|re-trigger|delete",
        )
    if not ids:
        raise HTTPException(status_code=400, detail="ids required")
    if len(ids) > 200:
        raise HTTPException(status_code=400, detail="too many ids (max 200)")
    succeeded: List[str] = []
    failed: List[Dict[str, Any]] = []
    for eid in ids:
        try:
            await handlers[action](eid, _admin=_admin, db=db)
            succeeded.append(eid)
        except HTTPException as exc:
            failed.append({"id": eid, "error": str(exc.detail)})
        except Exception as exc:  # noqa: BLE001 - 单条失败不拖垮整批
            await db.rollback()
            failed.append({"id": eid, "error": str(exc)})
    return {"data": {"succeeded": succeeded, "failed": failed}}
