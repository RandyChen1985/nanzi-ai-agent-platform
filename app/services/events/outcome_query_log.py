"""Audit rows for bearer-authenticated event outcome queries."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings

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


async def prune_outcome_query_logs(
    session: AsyncSession,
    retention_days: int = 30,
    *,
    batch_size: int = 5000,
) -> int:
    """删除早于保留期的结局查询审计行，返回删除总数。

    ``created_at`` 以 UTC 写入，阈值同样用 UTC。
    """
    if retention_days <= 0:
        return 0

    threshold = datetime.utcnow() - timedelta(days=retention_days)
    table = EventOutcomeQueryLog.__tablename__
    if settings.normalized_database_type == "postgresql":
        sql = text(
            f'DELETE FROM "{table}" WHERE ctid IN ('
            f'SELECT ctid FROM "{table}" WHERE created_at < :threshold '
            f"LIMIT :batch_size)"
        )
    else:
        sql = text(
            f"DELETE FROM `{table}` WHERE created_at < :threshold LIMIT :batch_size"
        )

    deleted_total = 0
    while True:
        result = await session.execute(
            sql, {"threshold": threshold, "batch_size": batch_size}
        )
        await session.commit()
        deleted = int(result.rowcount or 0)
        deleted_total += deleted
        if deleted < batch_size:
            break
    if deleted_total:
        logger.info(
            "Pruned %s outcome query log rows older than %s days",
            deleted_total,
            retention_days,
        )
    return deleted_total