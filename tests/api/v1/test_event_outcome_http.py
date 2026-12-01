"""GET /api/v1/events/{event_id} Bearer auth and outcome JSON."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventOutcomeQueryLog, EventSource, InboundEvent

ALLOW_ALL_IP = [{"pattern": "0.0.0.0", "action": "allow"}]

SHOP_KEY = f"evt_http_shop_{uuid.uuid4().hex[:10]}"
OPS_KEY = f"evt_http_ops_{uuid.uuid4().hex[:10]}"
SHOP_SECRET = f"shop-{uuid.uuid4().hex}"
OPS_SECRET = f"ops-{uuid.uuid4().hex}"
EVENT_ID = str(uuid.uuid4())


@pytest.fixture
async def seeded_shop_event():
    """Insert shop + ops sources and one shop inbound event; scoped cleanup."""
    shop_id = str(uuid.uuid4())
    ops_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=shop_id,
                source_key=SHOP_KEY,
                name="outcome-http-shop",
                enabled=True,
                verify_header="x-signature",
                secret_ref=f"plaintext:{SHOP_SECRET}",
                ip_policy_json=ALLOW_ALL_IP,
            )
        )
        session.add(
            EventSource(
                id=ops_id,
                source_key=OPS_KEY,
                name="outcome-http-ops",
                enabled=True,
                verify_header="x-signature",
                secret_ref=f"plaintext:{OPS_SECRET}",
                ip_policy_json=ALLOW_ALL_IP,
            )
        )
        session.add(
            InboundEvent(
                id=EVENT_ID,
                source_key=SHOP_KEY,
                external_id=f"ext-{EVENT_ID[:8]}",
                type="order.paid",
                status="queued",
                route_hits=["route-shop"],
                dispatch={"route_id": "route-shop", "attempts": 0},
            )
        )
        await session.commit()
    try:
        yield EVENT_ID
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == EVENT_ID
                )
            )
            await session.execute(
                delete(InboundEvent).where(InboundEvent.id == EVENT_ID)
            )
            await session.execute(
                delete(EventSource).where(
                    EventSource.source_key.in_([SHOP_KEY, OPS_KEY])
                )
            )
            await session.commit()


@pytest.fixture
def shop_bearer() -> str:
    return SHOP_SECRET


@pytest.fixture
def ops_bearer() -> str:
    return OPS_SECRET


async def _count_outcome_query_logs(event_id: str) -> int:
    async with AsyncSessionLocal() as session:
        return (
            await session.execute(
                select(func.count())
                .select_from(EventOutcomeQueryLog)
                .where(EventOutcomeQueryLog.event_id == event_id)
            )
        ).scalar_one()


@pytest.mark.asyncio
async def test_get_event_outcome_requires_bearer(client: AsyncClient):
    resp = await client.get("/api/v1/events/evt-missing")
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_event_outcome_malformed_bearer_401(client: AsyncClient):
    for header in ("Token abc", "Bearer", "Basic s3cret"):
        resp = await client.get(
            "/api/v1/events/evt-missing",
            headers={"Authorization": header},
        )
        assert resp.status_code == 401, (header, resp.text)
        assert resp.json()["detail"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_event_outcome_wrong_bearer_401(
    client: AsyncClient, seeded_shop_event: str
):
    resp = await client.get(
        f"/api/v1/events/{seeded_shop_event}",
        headers={"Authorization": "Bearer not-the-shop-secret"},
    )
    assert resp.status_code == 401, resp.text
    assert resp.json()["detail"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_event_outcome_other_source_404(
    client: AsyncClient, seeded_shop_event: str, ops_bearer: str
):
    resp = await client.get(
        f"/api/v1/events/{seeded_shop_event}",
        headers={"Authorization": f"Bearer {ops_bearer}"},
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == "没有这条事件"


@pytest.mark.asyncio
async def test_get_event_outcome_missing_event_404(
    client: AsyncClient, seeded_shop_event: str, shop_bearer: str
):
    missing = str(uuid.uuid4())
    resp = await client.get(
        f"/api/v1/events/{missing}",
        headers={"Authorization": f"Bearer {shop_bearer}"},
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == "没有这条事件"


@pytest.mark.asyncio
async def test_get_event_outcome_ok(
    client: AsyncClient, seeded_shop_event: str, shop_bearer: str
):
    resp = await client.get(
        f"/api/v1/events/{seeded_shop_event}",
        headers={"Authorization": f"bearer {shop_bearer}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["event"] == seeded_shop_event
    assert body["routed"] == ["route-shop"]
    assert body["paused"] == []
    assert "runs" in body
    assert body["runs"][0]["state"] == "queued"
    assert body["runs"][0]["rule"] == "route-shop"
    assert body["runs"][0]["finishedAt"] is None


@pytest.mark.asyncio
async def test_get_event_outcome_401_writes_no_log(
    client: AsyncClient, seeded_shop_event: str
):
    before = await _count_outcome_query_logs(seeded_shop_event)
    resp = await client.get(
        f"/api/v1/events/{seeded_shop_event}",
        headers={"Authorization": "Bearer wrong-secret"},
    )
    assert resp.status_code == 401, resp.text
    after = await _count_outcome_query_logs(seeded_shop_event)
    assert after == before


@pytest.mark.asyncio
async def test_get_event_outcome_ip_denied_writes_log(
    client: AsyncClient, seeded_shop_event: str, shop_bearer: str
):
    """Empty IP policy → 403 and audit row with ip_denied."""
    async with AsyncSessionLocal() as session:
        shop = (
            await session.execute(
                select(EventSource).where(EventSource.source_key == SHOP_KEY)
            )
        ).scalar_one()
        shop.ip_policy_json = None
        await session.commit()

    resp = await client.get(
        f"/api/v1/events/{seeded_shop_event}",
        headers={"Authorization": f"Bearer {shop_bearer}"},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "来源 IP 未在允许范围内"

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(EventOutcomeQueryLog)
                .where(EventOutcomeQueryLog.event_id == seeded_shop_event)
                .order_by(EventOutcomeQueryLog.created_at.desc())
            )
        ).scalars().first()
        assert row is not None
        assert row.http_status == 403
        assert row.deny_reason == "ip_denied"
        assert row.source_key == SHOP_KEY


@pytest.mark.asyncio
async def test_get_event_outcome_404_writes_log(
    client: AsyncClient, seeded_shop_event: str, shop_bearer: str
):
    missing = str(uuid.uuid4())
    before = await _count_outcome_query_logs(missing)
    resp = await client.get(
        f"/api/v1/events/{missing}",
        headers={"Authorization": f"Bearer {shop_bearer}"},
    )
    assert resp.status_code == 404, resp.text
    after = await _count_outcome_query_logs(missing)
    assert after == before + 1
    async with AsyncSessionLocal() as session:
        await session.execute(
            delete(EventOutcomeQueryLog).where(
                EventOutcomeQueryLog.event_id == missing
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_get_event_outcome_200_writes_log(
    client: AsyncClient, seeded_shop_event: str, shop_bearer: str
):
    before = await _count_outcome_query_logs(seeded_shop_event)
    resp = await client.get(
        f"/api/v1/events/{seeded_shop_event}",
        headers={"Authorization": f"Bearer {shop_bearer}"},
    )
    assert resp.status_code == 200, resp.text
    after = await _count_outcome_query_logs(seeded_shop_event)
    assert after == before + 1

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(EventOutcomeQueryLog)
                .where(EventOutcomeQueryLog.event_id == seeded_shop_event)
                .order_by(EventOutcomeQueryLog.created_at.desc())
            )
        ).scalars().first()
        assert row is not None
        assert row.http_status == 200
        assert row.event_status == "queued"
        assert row.source_key == SHOP_KEY


DENY_KEY = f"evt_http_deny_{uuid.uuid4().hex[:10]}"
ALLOW_KEY = f"evt_http_allow_{uuid.uuid4().hex[:10]}"
SHARED_SECRET = f"shared-{uuid.uuid4().hex}"
DUP_EVENT_ID = str(uuid.uuid4())


@pytest.fixture
async def seeded_shared_bearer_any_of_allow():
    """Two sources, same Bearer: deny-all vs 0.0.0.0 allow; event on allow source."""
    deny_id = str(uuid.uuid4())
    allow_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=deny_id,
                source_key=DENY_KEY,
                name="outcome-http-deny",
                enabled=True,
                verify_header="x-signature",
                secret_ref=f"plaintext:{SHARED_SECRET}",
                ip_policy_json=None,
            )
        )
        session.add(
            EventSource(
                id=allow_id,
                source_key=ALLOW_KEY,
                name="outcome-http-allow",
                enabled=True,
                verify_header="x-signature",
                secret_ref=f"plaintext:{SHARED_SECRET}",
                ip_policy_json=ALLOW_ALL_IP,
            )
        )
        session.add(
            InboundEvent(
                id=DUP_EVENT_ID,
                source_key=ALLOW_KEY,
                external_id=f"ext-{DUP_EVENT_ID[:8]}",
                type="order.paid",
                status="queued",
                route_hits=["route-allow"],
                dispatch={"route_id": "route-allow", "attempts": 0},
            )
        )
        await session.commit()
    try:
        yield DUP_EVENT_ID
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == DUP_EVENT_ID
                )
            )
            await session.execute(
                delete(InboundEvent).where(InboundEvent.id == DUP_EVENT_ID)
            )
            await session.execute(
                delete(EventSource).where(
                    EventSource.source_key.in_([DENY_KEY, ALLOW_KEY])
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_get_event_outcome_shared_bearer_any_of_ip_allow_200(
    client: AsyncClient, seeded_shared_bearer_any_of_allow: str
):
    """Same Bearer on deny + allow sources: any-of IP allow → 200 for allow-source event."""
    resp = await client.get(
        f"/api/v1/events/{seeded_shared_bearer_any_of_allow}",
        headers={"Authorization": f"Bearer {SHARED_SECRET}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["event"] == seeded_shared_bearer_any_of_allow
    assert body["routed"] == ["route-allow"]
