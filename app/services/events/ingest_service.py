"""Event ingest: verify → map → idempotent write → match routes → enqueue.

``ingest_event`` 是唯一事件写入器（每请求一条→匹配路由→落库→入队）；``ingest_webhook``
只做 HTTP 侧的验签 / IP 策略 / JSON 解析 / 映射，然后调用 ``ingest_event``。
语义：**每请求一次执行一次**——同键不拦截，external_id 自动消歧后新建；
同业务键完整历史按 external_id 前缀可溯。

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
from app.services.events.dispatch_queue import (
    enqueue_event_dispatch,
    list_queued_event_ids,
)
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

_RAW_PREVIEW_MAX = 8192
#: InboundEvent 全部列名：extra 只允许这些键（未知键报 ValueError）。
_INBOUND_EVENT_COLUMNS = frozenset(c.name for c in InboundEvent.__table__.columns)
#: 幂等命中时允许补一次入队的非终态；其余（dispatched/failed/awaiting/unmatched/
#: dispatching）一律不动、不重跑。想重跑 = 换 run_id 走新 external_id。
_PENDING_STATUSES = frozenset({"queued", "received"})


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


async def _load_existing_event_by_request(
    session: AsyncSession, *, producer_user_id: Any, request_key: str
) -> Optional[InboundEvent]:
    """按 ``uk_inbound_event_producer_request``（producer_user_id, request_key）查重。"""
    stmt = select(InboundEvent).where(InboundEvent.request_key == request_key)
    if producer_user_id is None:
        stmt = stmt.where(InboundEvent.producer_user_id.is_(None))
    else:
        stmt = stmt.where(InboundEvent.producer_user_id == producer_user_id)
    stmt = stmt.order_by(InboundEvent.created_at.asc(), InboundEvent.id.asc())
    result = await session.execute(stmt)
    return result.scalars().first()


async def _disambiguate_external_id(
    session: AsyncSession, *, source_key: str, external_id: str
) -> str:
    """同键重复时给 external_id 追加唯一序号（``#2``、``#3``…），每请求一条独立事件。

    口径：**每请求一次执行一次**——幂等拦截已移除，重复推送不再复用旧事件；
    库内唯一约束（source_key+external_id）由序号消歧保证，同一业务键的完整
    历史按 ``external_id`` 前缀可溯。
    """
    base = external_id
    for n in range(2, 52):  # 序号位有限，防极端/测试替身下的无限循环
        suffix = f"#{n}"
        candidate = base[: 255 - len(suffix)] + suffix
        existing = await _load_existing_event(
            session, source_key=source_key, external_id=candidate
        )
        if existing is None:
            return candidate
    suffix = "#" + uuid.uuid4().hex[:8]
    return base[: 255 - len(suffix)] + suffix


async def ingest_event(
    session: AsyncSession,
    *,
    source_key: str,
    external_id: str,
    event_type: str,
    subject: Optional[str] = None,
    summary: Optional[str] = None,
    detail: Optional[str] = None,
    link: Optional[str] = None,
    request_key: Optional[str] = None,
    raw_hash: Optional[str] = None,
    raw_preview: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> tuple[InboundEvent, bool]:
    """唯一事件写入器：每请求一条→匹配路由→落库→入队。返回 (event, created)。

    - **每请求一次执行一次**：同键重复推送不拦截，external_id 自动消歧
      （``…#2``、``…#3``）后新建独立事件；同业务键历史按 external_id 前缀可溯。
      库内唯一约束（source_key+external_id）由消歧序号保证。
    - 新建：匹配路由（_match_routes）→ 有路由 status="queued" 并入队（入队失败留
      queued 作兜底，不改 status）；无路由 status="unmatched"。
    - extra：透传给 InboundEvent 的其它列（producer_user_id/executor_user_id/
      task_uuid/source_task_key/request_payload_hash/review_generation/route_hits 等），
      只允许 InboundEvent 已有列名，未知键报 ValueError。extra 提供 route_hits 时
      以 extra 为准（不再匹配路由）；id 可由 extra 指定；status/dispatch 由写入器
      统一决定；显式参数非 None 时覆盖 extra 同名列。
    - external_id 以 ":" 结尾（复合键空流水段）时补 uuid4().hex 兜底（保留现有行为）。
    """
    if extra:
        unknown = sorted(set(extra) - _INBOUND_EVENT_COLUMNS)
        if unknown:
            raise ValueError(
                "extra contains unknown InboundEvent columns: "
                + ", ".join(unknown)
            )
    values: dict[str, Any] = dict(extra or {})

    # 复合幂等键尾段（流水号/run_id）为空时兜底唯一后缀：同单号每次投递可独立重跑；
    # 带流水号的同一次触发重投仍走下方幂等查重。
    if external_id.endswith(":"):
        external_id = external_id + uuid.uuid4().hex

    eff_request_key = (
        str(request_key or "").strip()
        or str(values.get("request_key") or "").strip()
        or None
    )
    producer_user_id = values.get("producer_user_id")

    # 每请求一次执行一次：同键不拦截，external_id 自动消歧（…#2）后照常新建
    if await _load_existing_event(
        session, source_key=source_key, external_id=external_id
    ) is not None:
        external_id = await _disambiguate_external_id(
            session, source_key=source_key, external_id=external_id
        )

    # extra 可预置 route_hits（调用方自己匹配过）；否则由写入器统一匹配路由
    if "route_hits" in values:
        routed = [str(x) for x in (values.get("route_hits") or [])]
    else:
        routes = await _match_routes(
            session, source_key=source_key, event_type=event_type
        )
        routed = _route_ids(routes)

    values.update(
        id=values.get("id") or str(uuid.uuid4()),
        source_key=source_key,
        external_id=external_id,
        type=event_type,
        status="queued" if routed else "unmatched",
        route_hits=list(routed),
        dispatch=None,
    )
    for key, val in (
        ("subject", subject),
        ("summary", summary),
        ("detail", detail),
        ("link", link),
        ("request_key", eff_request_key),
        ("raw_hash", raw_hash),
        ("raw_preview", raw_preview),
    ):
        if val is not None:
            values[key] = val

    inbound = InboundEvent(**values)
    session.add(inbound)
    try:
        await session.flush()
    except IntegrityError:
        # 撞唯一键的并发竞态：消歧后重试一次（每请求一条口径下不回落幂等拦截）
        await session.rollback()
        external_id = await _disambiguate_external_id(
            session, source_key=source_key, external_id=external_id
        )
        values["external_id"] = external_id
        inbound = InboundEvent(**values)
        session.add(inbound)
        await session.flush()

    # 落库先行（含 unmatched），写入器自己保证可见
    await session.commit()
    if routed:
        try:
            await enqueue_event_dispatch(str(inbound.id))
        except Exception as exc:  # noqa: BLE001
            # Leave status=queued so a later duplicate/retry can re-enqueue (§10).
            logger.error(
                "ingest: enqueue failed after commit for %s: %s",
                inbound.id,
                exc,
                exc_info=True,
            )
    return inbound, True


async def ingest_webhook(
    session: AsyncSession,
    source_key: str,
    body: bytes,
    headers: Mapping[str, str],
    *,
    client_ip: str,
) -> IngestResult:
    """HTTP 入站收薄层：验签 / IP 策略 / JSON 解析 / 映射 → ``ingest_event``。

    不再直接写 InboundEvent / 入队；幂等与路由语义以 ``ingest_event`` 为准。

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

    event, created = await ingest_event(
        session,
        source_key=source_key,
        external_id=std.external_id,
        event_type=std.type,
        subject=std.subject,
        summary=std.summary,
        detail=std.detail,
        link=std.link,
        raw_hash=hashlib.sha256(body).hexdigest(),
        raw_preview=_raw_preview(body),
    )
    hits = event.route_hits if isinstance(event.route_hits, list) else []
    return IngestResult(
        event_id=str(event.id),
        duplicate=not created,
        routed=[str(x) for x in hits],
        queued=str(event.status or "") == "queued",
        ignored=False,
    )
