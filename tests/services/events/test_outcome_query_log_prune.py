"""事件结局查询审计：30 天保留期清理。"""

from __future__ import annotations

import inspect
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventOutcomeQueryLog
from app.services.ai import scheduler_service
from app.services.events.outcome_query_log import prune_outcome_query_logs

MARKER = f"evt_oql_prune_{uuid.uuid4().hex[:8]}"
OLD_ID = str(uuid.uuid4())
FRESH_ID = str(uuid.uuid4())


@pytest.fixture
async def seeded_rows():
    now = datetime.utcnow()
    async with AsyncSessionLocal() as session:
        session.add(
            EventOutcomeQueryLog(
                id=OLD_ID,
                event_id=MARKER,
                source_key=MARKER,
                http_status=200,
                created_at=now - timedelta(days=35),
            )
        )
        session.add(
            EventOutcomeQueryLog(
                id=FRESH_ID,
                event_id=MARKER,
                source_key=MARKER,
                http_status=404,
                created_at=now - timedelta(days=1),
            )
        )
        await session.commit()
    try:
        yield
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == MARKER
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_prune_outcome_query_logs_keeps_rows_within_retention(seeded_rows):
    async with AsyncSessionLocal() as session:
        deleted = await prune_outcome_query_logs(session, retention_days=30)
        assert deleted == 1

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == MARKER
                )
            )
        ).scalars().all()
        assert len(rows) == 1
        assert rows[0].id == FRESH_ID


@pytest.mark.asyncio
async def test_prune_outcome_query_logs_skips_when_retention_disabled(seeded_rows):
    async with AsyncSessionLocal() as session:
        assert await prune_outcome_query_logs(session, retention_days=0) == 0

    async with AsyncSessionLocal() as session:
        count = (
            await session.execute(
                select(EventOutcomeQueryLog).where(
                    EventOutcomeQueryLog.event_id == MARKER
                )
            )
        ).scalars().all()
        assert len(count) == 2


def test_audit_maintenance_job_prunes_outcome_query_logs():
    assert scheduler_service.OUTCOME_QUERY_LOG_RETENTION_DAYS == 30
    source = inspect.getsource(scheduler_service._system_audit_log_maintenance_job)
    assert "prune_outcome_query_logs(" in source
    assert "OUTCOME_QUERY_LOG_RETENTION_DAYS" in source
    purge_block = source.split("prune_outcome_query_logs(")[1].split(")")[0]
    assert "retention_days" not in purge_block