from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_ingress import EventSource
from app.services.events.agent_output import outcome_run_ext, outcome_run_output
from app.services.events.ingest_service import (
    ENCRYPTED_SECRET_PREFIX,
    PLAINTEXT_SECRET_PREFIX,
    get_secret,
)


async def find_sources_for_bearer(
    session: AsyncSession, token: str
) -> list[EventSource]:
    """Match Bearer token to EventSource rows.

    - Legacy ``plaintext:<token>`` equality (shared secrets may hit many rows).
    - ``enc:v1:`` rows: decrypt via ``get_secret`` and compare.
    Callers must still check ``event.source_key`` against the returned set.
    """
    if not token:
        return []
    plaintext_ref = f"{PLAINTEXT_SECRET_PREFIX}{token}"
    rows = list(
        (
            await session.execute(
                select(EventSource).where(
                    or_(
                        EventSource.secret_ref == plaintext_ref,
                        EventSource.secret_ref.like(f"{ENCRYPTED_SECRET_PREFIX}%"),
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    matched: list[EventSource] = []
    for row in rows:
        ref = row.secret_ref or ""
        if ref == plaintext_ref:
            matched.append(row)
            continue
        if ref.startswith(ENCRYPTED_SECRET_PREFIX):
            try:
                if await get_secret(ref) == token:
                    matched.append(row)
            except Exception:  # noqa: BLE001 - skip undecryptable
                continue
    return matched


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
    started_at = dispatch.get("started_at")
    finished_at = dispatch.get("finished_at")
    duration_ms = dispatch.get("duration_ms")
    error = dispatch.get("error")

    paused: list[Any] = []
    if status == "dispatched":
        # V1 output 必须给全量正文（不截断）；内容结构由 agent / skill 的输出契约决定
        state, output, err, events = "done", outcome_run_output(dispatch), None, []
    elif status == "awaiting":
        # ADR §10：awaiting_* 不得映射为 done
        state = "paused"
        output = outcome_run_output(dispatch)
        err = error or dispatch.get("agent_status")
        events = None
        paused = [str(run_id)]
    elif status == "failed":
        state, output, err, events = "cancelled", None, error, []
    elif status == "dispatching":
        # 对外露出「执行中」，勿伪装成 queued（调用方需区分排队 vs 在跑）
        state, output, err, events = "running", None, None, None
    else:
        state, output, err, events = "queued", None, (error if attempts else None), None

    return {
        "event": event.id,
        "routed": routed,
        "paused": paused,
        "runs": [
            {
                "run": run_id,
                "rule": rule,
                "state": state,
                "attempts": attempts,
                "error": err,
                "startedAt": started_at,
                "finishedAt": finished_at,
                "durationMs": duration_ms,
                "output": output,
                "ext": outcome_run_ext(dispatch),
                "events": events,
                "notificationId": dispatch.get("notification_id"),
            }
        ],
    }
