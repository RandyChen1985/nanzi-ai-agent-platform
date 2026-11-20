from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_ingress import EventSource
from app.services.events.ingest_service import PLAINTEXT_SECRET_PREFIX


async def find_sources_for_bearer(
    session: AsyncSession, token: str
) -> list[EventSource]:
    """Match Bearer token to EventSource rows via ``plaintext:`` equality.

    Demo/shared secrets may hit multiple sources; callers must check
    ``event.source_key`` against the returned set (not assume uniqueness).
    """
    if not token:
        return []
    ref = f"{PLAINTEXT_SECRET_PREFIX}{token}"
    rows = (
        await session.execute(select(EventSource).where(EventSource.secret_ref == ref))
    ).scalars().all()
    return list(rows)


async def find_source_for_bearer(
    session: AsyncSession, token: str
) -> Optional[EventSource]:
    """Return one matching source, or ``None`` if zero matches.

    Prefer :func:`find_sources_for_bearer` when the token may be shared.
    """
    rows = await find_sources_for_bearer(session, token)
    if not rows:
        return None
    return rows[0]


def build_event_outcome(event: Any) -> dict[str, Any]:
    """Return autoloop-shaped eventOutcome dict (JSON-ready)."""
    route_hits = list(event.route_hits or [])
    dispatch = event.dispatch if isinstance(getattr(event, "dispatch", None), dict) else {}
    status = str(getattr(event, "status", "") or "")

    if status == "unmatched" or (status in {"received"} and not route_hits):
        return {"event": event.id, "routed": [], "paused": [], "runs": []}

    routed = [str(x) for x in route_hits]
    rule = str(dispatch.get("route_id") or (routed[0] if routed else ""))
    attempts = int(dispatch.get("attempts") or 0)
    run_id = dispatch.get("run_id") or dispatch.get("trace_id") or "pending"
    finished_at = dispatch.get("finished_at")
    error = dispatch.get("error")

    if status == "dispatched":
        state, summary, err, events = "done", dispatch.get("summary"), None, []
    elif status == "failed":
        state, summary, err, events = "cancelled", None, error, []
    else:
        state, summary, err, events = "queued", None, (error if attempts else None), None

    return {
        "event": event.id,
        "routed": routed,
        "paused": [],
        "runs": [
            {
                "run": run_id,
                "rule": rule,
                "state": state,
                "attempts": attempts,
                "error": err,
                "finishedAt": finished_at,
                "summary": summary,
                "events": events,
            }
        ],
    }