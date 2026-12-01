"""Portal GET inbound-events outcome-queries and outcome_query_count fields."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import delete

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventOutcomeQueryLog, EventSource, InboundEvent

PREFIX = "/api/portal/inbound-events"
_TAG = f"evt_oq_{uuid.uuid4().hex[:8]}"


def _admin(admin_api_key: str) -> dict:
    return {"X-API-Key": admin_api_key}


def _user(valid_api_key: str) -> dict:
    return {"X-API-Key": valid_api_key}


@pytest.fixture
async def seeded_event_with_logs():
    source_key = f"{_TAG}_src"
    event_id = str(uuid.uuid4())
    log_ids: list[str] = []
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=str(uuid.uuid4()),
                source_key=source_key,
                name="outcome-query portal",
                enabled=True,
                verify_header="x-signature",
            )
        )
        session.add(
            InboundEvent(
                id=event_id,
                source_key=source_key,
                external_id=f"ext-{event_id[:8]}",
                type="order.paid",
                status="queued",
            )
        )
        base = datetime.utcnow()
        for i, (status_code, reason) in enumerate(
            [(200, None), (403, "ip_denied"), (404, None)]
        ):
            lid = str(uuid.uuid4())
            log_ids.append(lid)
            session.add(
                EventOutcomeQueryLog(
                    id=lid,
                    event_id=event_id,
                    source_key=source_key,
                    http_status=status_code,
                    deny_reason=reason,
                    matched_rule="10.0.*.*" if reason else None,
                    event_status="queued",
                    client_ip="10.0.0.1",
                    user_agent="pytest",
                    created_at=base - timedelta(minutes=i),
                )
            )
        await session.commit()
    try:
        yield {"event_id": event_id, "source_key": source_key, "log_ids": log_ids}
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == event_id
                )
            )
            await session.execute(
                delete(InboundEvent).where(InboundEvent.id == event_id)
            )
            await session.execute(
                delete(EventSource).where(EventSource.source_key == source_key)
            )
            await session.commit()


@pytest.mark.asyncio
async def test_outcome_queries_non_admin_forbidden(
    client: AsyncClient, valid_api_key: str, seeded_event_with_logs
):
    eid = seeded_event_with_logs["event_id"]
    resp = await client.get(
        f"{PREFIX}/{eid}/outcome-queries",
        headers=_user(valid_api_key),
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_outcome_queries_event_not_found(
    client: AsyncClient, admin_api_key: str
):
    missing = str(uuid.uuid4())
    resp = await client.get(
        f"{PREFIX}/{missing}/outcome-queries",
        headers=_admin(admin_api_key),
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "inbound event not found"


@pytest.mark.asyncio
async def test_outcome_queries_list_pagination_and_fields(
    client: AsyncClient, admin_api_key: str, seeded_event_with_logs
):
    eid = seeded_event_with_logs["event_id"]
    resp = await client.get(
        f"{PREFIX}/{eid}/outcome-queries?page=1&size=2",
        headers=_admin(admin_api_key),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 3
    assert len(data["items"]) == 2
    item = data["items"][0]
    for key in (
        "id",
        "http_status",
        "deny_reason",
        "matched_rule",
        "event_status",
        "client_ip",
        "user_agent",
        "created_at",
    ):
        assert key in item, key
    assert data["items"][0]["http_status"] == 200
    assert data["items"][1]["http_status"] == 403

    page2 = await client.get(
        f"{PREFIX}/{eid}/outcome-queries?page=2&size=2",
        headers=_admin(admin_api_key),
    )
    assert page2.status_code == 200
    assert len(page2.json()["data"]["items"]) == 1


@pytest.mark.asyncio
async def test_inbound_event_detail_outcome_aggregates(
    client: AsyncClient, admin_api_key: str, seeded_event_with_logs
):
    eid = seeded_event_with_logs["event_id"]
    resp = await client.get(f"{PREFIX}/{eid}", headers=_admin(admin_api_key))
    assert resp.status_code == 200, resp.text
    body = resp.json()["data"]
    assert body["outcome_query_count"] == 3
    assert body["outcome_query_last_at"] is not None


@pytest.mark.asyncio
async def test_inbound_events_list_includes_outcome_query_count(
    client: AsyncClient, admin_api_key: str, seeded_event_with_logs
):
    sk = seeded_event_with_logs["source_key"]
    eid = seeded_event_with_logs["event_id"]
    resp = await client.get(
        f"{PREFIX}?source_key={sk}",
        headers=_admin(admin_api_key),
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    hit = next(i for i in items if i["id"] == eid)
    assert hit["outcome_query_count"] == 3