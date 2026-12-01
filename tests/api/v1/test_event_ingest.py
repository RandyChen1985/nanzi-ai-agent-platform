"""Public event webhook ingest: HMAC auth, idempotent enqueue."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventRoute, EventSource, InboundEvent

SOURCE_KEY = f"evt_ingest_t5_{uuid.uuid4().hex[:10]}"
SECRET = "whsec_ingest_test_secret"
VERIFY_HEADER = "x-signature"
ROUTE_ID = f"route-{uuid.uuid4().hex[:8]}"


def _sign(body: bytes, secret: str = SECRET, *, prefix: str | None = None) -> str:
    """Build signature header value; default prefix=None (raw hex)."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if prefix:
        return f"{prefix}{digest}"
    return digest


def _mapping_spec() -> dict:
    return {
        "external_id": "$.data.id",
        "type_template": "order.{$.data.kind}",
        "subject": "$.data.id",
        "summary": "$.data.note",
        "ping_when": {"path": "$.data.kind", "equals": "ping"},
    }


@pytest.fixture
async def seeded_source_and_route():
    """Insert enabled source + route; cleanup by source_key / route id only."""
    source_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=source_id,
                source_key=SOURCE_KEY,
                name="ingest-test-source",
                enabled=True,
                verify_header=VERIFY_HEADER,
                # null/empty → ingest passes prefix=None (raw hex, no sha256=).
                verify_prefix=None,
                secret_ref=f"plaintext:{SECRET}",
                mapping_spec=_mapping_spec(),
                ip_policy_json=[{"pattern": "0.0.0.0", "action": "allow"}],
            )
        )
        session.add(
            EventRoute(
                id=ROUTE_ID,
                source_key=SOURCE_KEY,
                type_pattern="order.*",
                dispatch_mode="direct",
                target_agent_id="agent-test-target",
                priority=10,
                enabled=True,
            )
        )
        await session.commit()
    try:
        yield
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(InboundEvent).where(InboundEvent.source_key == SOURCE_KEY)
            )
            await session.execute(
                delete(EventRoute).where(EventRoute.id == ROUTE_ID)
            )
            await session.execute(
                delete(EventSource).where(EventSource.source_key == SOURCE_KEY)
            )
            await session.commit()


@pytest.mark.asyncio
async def test_ingest_wrong_signature_401(
    client: AsyncClient, seeded_source_and_route
):
    body = json.dumps(
        {"data": {"id": "ord-1", "kind": "paid", "note": "n"}}
    ).encode("utf-8")
    resp = await client.post(
        f"/api/v1/events/in/{SOURCE_KEY}",
        content=body,
        headers={
            "Content-Type": "application/json",
            VERIFY_HEADER: "sha256=deadbeef",
        },
    )
    assert resp.status_code == 401, resp.text


@pytest.mark.asyncio
async def test_ingest_good_signature_200_queued(
    client: AsyncClient, seeded_source_and_route
):
    body = json.dumps(
        {"data": {"id": "ord-ok-1", "kind": "paid", "note": "ship it"}}
    ).encode("utf-8")
    enqueue = AsyncMock()
    with patch(
        "app.services.events.ingest_service.enqueue_event_dispatch",
        enqueue,
    ):
        resp = await client.post(
            f"/api/v1/events/in/{SOURCE_KEY}",
            content=body,
            headers={
                "Content-Type": "application/json",
                VERIFY_HEADER: _sign(body),
            },
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["duplicate"] is False
    assert data["ignored"] is False
    assert data["queued"] is True
    assert data["event_id"]
    assert data["event"] == data["event_id"]
    assert ROUTE_ID in data["routed"]
    enqueue.assert_awaited_once_with(data["event_id"])


@pytest.mark.asyncio
async def test_ingest_duplicate_reenqueues_when_still_queued(
    client: AsyncClient, seeded_source_and_route
):
    """§10: duplicate while status=queued must re-enqueue (queue breakpoint heal)."""
    payload = {"data": {"id": "ord-dup-1", "kind": "paid", "note": "once"}}
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        VERIFY_HEADER: _sign(body),
    }
    enqueue = AsyncMock()
    with patch(
        "app.services.events.ingest_service.enqueue_event_dispatch",
        enqueue,
    ):
        first = await client.post(
            f"/api/v1/events/in/{SOURCE_KEY}", content=body, headers=headers
        )
        second = await client.post(
            f"/api/v1/events/in/{SOURCE_KEY}", content=body, headers=headers
        )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["queued"] is True
    assert first.json()["duplicate"] is False
    assert second.json()["duplicate"] is True
    assert second.json()["queued"] is True
    assert second.json()["event_id"] == first.json()["event_id"]
    assert enqueue.await_count == 2
    enqueue.assert_awaited_with(first.json()["event_id"])

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(InboundEvent).where(
                    InboundEvent.source_key == SOURCE_KEY,
                    InboundEvent.external_id == "ord-dup-1",
                )
            )
        ).scalars().all()
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_ingest_ping_ignored_no_enqueue(
    client: AsyncClient, seeded_source_and_route
):
    body = json.dumps(
        {"data": {"id": "p1", "kind": "ping", "note": "health"}}
    ).encode("utf-8")
    enqueue = AsyncMock()
    with patch(
        "app.services.events.ingest_service.enqueue_event_dispatch",
        enqueue,
    ):
        resp = await client.post(
            f"/api/v1/events/in/{SOURCE_KEY}",
            content=body,
            headers={
                "Content-Type": "application/json",
                VERIFY_HEADER: _sign(body),
            },
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ignored"] is True
    assert data["queued"] is False
    assert data["event_id"] is None
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_ingest_empty_ip_policy_403(client: AsyncClient, seeded_source_and_route):
    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(EventSource).where(EventSource.source_key == SOURCE_KEY)
            )
        ).scalar_one()
        row.ip_policy_json = None
        await session.commit()

    body = json.dumps(
        {"data": {"id": "ord-ip-deny", "kind": "paid", "note": "n"}}
    ).encode("utf-8")
    resp = await client.post(
        f"/api/v1/events/in/{SOURCE_KEY}",
        content=body,
        headers={
            "Content-Type": "application/json",
            VERIFY_HEADER: _sign(body),
        },
    )
    assert resp.status_code == 403, resp.text
    detail = resp.json()["detail"]
    assert "not allowed" in detail.lower() or "未在允许范围内" in detail


@pytest.mark.asyncio
async def test_ingest_unknown_source_404(client: AsyncClient):
    body = b'{"data":{"id":"x","kind":"paid"}}'
    resp = await client.post(
        "/api/v1/events/in/__no_such_event_source__",
        content=body,
        headers={
            "Content-Type": "application/json",
            VERIFY_HEADER: _sign(body),
        },
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_ingest_with_verify_prefix_sha256(
    client: AsyncClient, seeded_source_and_route
):
    """When source.verify_prefix is set, header must carry that prefix."""
    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(EventSource).where(EventSource.source_key == SOURCE_KEY)
            )
        ).scalar_one()
        row.verify_prefix = "sha256="
        await session.commit()

    body = json.dumps(
        {"data": {"id": "ord-pref-1", "kind": "paid", "note": "prefixed"}}
    ).encode("utf-8")
    enqueue = AsyncMock()
    with patch(
        "app.services.events.ingest_service.enqueue_event_dispatch",
        enqueue,
    ):
        # Raw hex (no prefix) must fail when verify_prefix is configured.
        bad = await client.post(
            f"/api/v1/events/in/{SOURCE_KEY}",
            content=body,
            headers={
                "Content-Type": "application/json",
                VERIFY_HEADER: _sign(body, prefix=None),
            },
        )
        assert bad.status_code == 401, bad.text

        good = await client.post(
            f"/api/v1/events/in/{SOURCE_KEY}",
            content=body,
            headers={
                "Content-Type": "application/json",
                VERIFY_HEADER: _sign(body, prefix="sha256="),
            },
        )
    assert good.status_code == 200, good.text
    assert good.json()["queued"] is True
    enqueue.assert_awaited_once()
