"""Bearer → EventSource lookup for outcome queries (plaintext: P0)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventSource, InboundEvent

SHOP_KEY = f"evt_out_shop_{uuid.uuid4().hex[:10]}"
OPS_KEY = f"evt_out_ops_{uuid.uuid4().hex[:10]}"
SHOP_SECRET = f"shop-{uuid.uuid4().hex}"
OPS_SECRET = f"ops-{uuid.uuid4().hex}"
EVENT_ID = str(uuid.uuid4())


def _finder():
    from app.services.events import event_outcome as mod

    fn = getattr(mod, "find_source_for_bearer", None)
    assert callable(fn), "find_source_for_bearer is not implemented"
    return fn


@pytest.fixture
async def seeded_shop_and_ops():
    """Shop event plus a second source; delete only these keys."""
    shop_id = str(uuid.uuid4())
    ops_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=shop_id,
                source_key=SHOP_KEY,
                name="outcome-auth-shop",
                enabled=True,
                verify_header="x-signature",
                secret_ref=f"plaintext:{SHOP_SECRET}",
            )
        )
        session.add(
            EventSource(
                id=ops_id,
                source_key=OPS_KEY,
                name="outcome-auth-ops",
                enabled=True,
                verify_header="x-signature",
                secret_ref=f"plaintext:{OPS_SECRET}",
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
            )
        )
        await session.commit()
    try:
        yield
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(InboundEvent).where(InboundEvent.id == EVENT_ID)
            )
            await session.execute(
                delete(EventSource).where(
                    EventSource.source_key.in_([SHOP_KEY, OPS_KEY])
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_find_source_for_bearer_empty_token_is_none():
    find_source_for_bearer = _finder()

    class _UnusedSession:
        async def execute(self, *_args, **_kwargs):
            raise AssertionError("empty token must not query the database")

    assert await find_source_for_bearer(_UnusedSession(), "") is None


@pytest.mark.asyncio
async def test_find_source_for_bearer_matches_plaintext(seeded_shop_and_ops):
    find_source_for_bearer = _finder()
    async with AsyncSessionLocal() as session:
        shop = await find_source_for_bearer(session, SHOP_SECRET)
        missing = await find_source_for_bearer(session, "not-a-real-secret")
    assert shop is not None
    assert shop.source_key == SHOP_KEY
    assert missing is None


@pytest.mark.asyncio
async def test_find_sources_for_bearer_allows_shared_secret(seeded_shop_and_ops):
    """Shared plaintext secret must not raise; returns all matching sources."""
    from app.services.events.event_outcome import find_sources_for_bearer
    from app.services.events.ingest_service import PLAINTEXT_SECRET_PREFIX

    shared = f"shared-{uuid.uuid4().hex}"
    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(EventSource).where(
                    EventSource.source_key.in_([SHOP_KEY, OPS_KEY])
                )
            )
        ).scalars().all()
        for row in rows:
            row.secret_ref = f"{PLAINTEXT_SECRET_PREFIX}{shared}"
        await session.commit()

    async with AsyncSessionLocal() as session:
        found = await find_sources_for_bearer(session, shared)
    assert {r.source_key for r in found} == {SHOP_KEY, OPS_KEY}


@pytest.mark.asyncio
async def test_outcome_wrong_source_is_none(seeded_shop_and_ops):
    """Shop event + ops bearer: resolved source does not own the event (caller → 404)."""
    find_source_for_bearer = _finder()
    async with AsyncSessionLocal() as session:
        ops = await find_source_for_bearer(session, OPS_SECRET)
        event = (
            await session.execute(
                select(InboundEvent).where(InboundEvent.id == EVENT_ID)
            )
        ).scalar_one_or_none()
    assert ops is not None
    assert ops.source_key == OPS_KEY
    assert event is not None
    visible = event if event.source_key == ops.source_key else None
    assert visible is None
