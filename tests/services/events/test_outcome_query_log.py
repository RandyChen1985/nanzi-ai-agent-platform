"""Event outcome query access audit rows."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventOutcomeQueryLog, EventSource

SOURCE_KEY = f"evt_oql_{uuid.uuid4().hex[:10]}"
EVENT_ID = str(uuid.uuid4())


@pytest.fixture
async def seeded_source():
    source_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=source_id,
                source_key=SOURCE_KEY,
                name="outcome-query-log",
                enabled=True,
                verify_header="x-signature",
                secret_ref="plaintext:unused",
            )
        )
        await session.commit()
    try:
        yield
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == EVENT_ID
                )
            )
            await session.execute(
                delete(EventSource).where(EventSource.source_key == SOURCE_KEY)
            )
            await session.commit()


@pytest.mark.asyncio
async def test_record_outcome_query_inserts_row(seeded_source):
    from app.services.events.outcome_query_log import record_outcome_query

    async with AsyncSessionLocal() as session:
        await record_outcome_query(
            session,
            event_id=EVENT_ID,
            source_key=SOURCE_KEY,
            http_status=200,
            event_status="queued",
            client_ip="203.0.113.1",
            user_agent="pytest",
        )

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == EVENT_ID
                )
            )
        ).scalar_one_or_none()
        assert row is not None
        assert row.event_id == EVENT_ID
        assert row.source_key == SOURCE_KEY
        assert row.http_status == 200
        assert row.event_status == "queued"
        assert row.client_ip == "203.0.113.1"
        assert row.user_agent == "pytest"
        await session.execute(
            delete(EventOutcomeQueryLog).where(
                EventOutcomeQueryLog.event_id == EVENT_ID
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_record_outcome_query_swallows_commit_failure(monkeypatch):
    from app.services.events.outcome_query_log import record_outcome_query

    class _FailingLogSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def add(self, _row):
            pass

        async def commit(self):
            raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(
        "app.services.events.outcome_query_log.AsyncSessionLocal",
        _FailingLogSession,
    )

    async with AsyncSessionLocal() as session:
        await record_outcome_query(
            session,
            event_id=EVENT_ID,
            source_key=SOURCE_KEY,
            http_status=200,
            event_status="queued",
            client_ip="127.0.0.1",
            user_agent="pytest",
        )