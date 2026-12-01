"""Audit rows for bearer-authenticated event outcome queries."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventOutcomeQueryLog

logger = logging.getLogger(__name__)


async def record_outcome_query(
    _session: AsyncSession,
    *,
    event_id: str | None,
    source_key: str | None,
    http_status: int,
    deny_reason: str | None = None,
    matched_rule: str | None = None,
    event_status: str | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Persist one outcome query attempt; failures never propagate to the caller."""
    try:
        async with AsyncSessionLocal() as session:
            session.add(
                EventOutcomeQueryLog(
                    id=str(uuid.uuid4()),
                    event_id=event_id,
                    source_key=source_key,
                    http_status=http_status,
                    deny_reason=deny_reason,
                    matched_rule=matched_rule,
                    event_status=event_status,
                    client_ip=client_ip,
                    user_agent=user_agent,
                )
            )
            await session.commit()
    except Exception as exc:
        logger.warning(
            "event outcome query log write failed event=%s status=%s: %s",
            event_id,
            http_status,
            exc,
        )