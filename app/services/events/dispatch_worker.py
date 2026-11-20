"""Async worker: dequeue inbound events and start the target Agent.

Route selection (documented choice)
-----------------------------------
Dispatch **once** using the highest-priority matching route among the
event's ``route_hits``: load those ``EventRoute`` rows that are still
``enabled``, then pick the lowest ``priority`` number (ties broken by
``id`` ascending). Ingest already stores hits in priority order, but the
worker re-resolves against live route rows so a disabled route is skipped.
P0 does **not** fan-out to every hit.

Agent entrypoint (chosen path)
------------------------------
Production calls ``agent_service.chat_completion`` — the same non-streaming
entry used by ``scheduler_service.run_task`` /
``_scheduled_task_wrapper``. Tests monkeypatch ``run_event_agent`` so no
real LLM is required.

``direct`` vs ``orchestrated`` (spec §3.4)
-----------------------------------------
Both modes call the same entrypoint with the route's ``target_agent_id``
as-is. The worker **never** rewrites the target to ``sys-agent-chat``.
``orchestrated`` only records ``dispatch_mode=orchestrated``; any
delegation is agent config, not worker-side routing.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventRoute, InboundEvent
from app.services.events.dispatch_queue import dequeue_event_dispatch

logger = logging.getLogger(__name__)

MAX_DISPATCH_ATTEMPTS = 3
DEQUEUE_TIMEOUT_SEC = 5
_SUMMARY_MAX = 2000


def _truncate_summary(text: Optional[str]) -> str:
    raw = (text or "").strip()
    if len(raw) <= _SUMMARY_MAX:
        return raw
    return raw[:_SUMMARY_MAX]


def resolve_event_dispatch_user_info() -> dict[str, Any]:
    """Build the user_info passed into ``agent_service.chat_completion``.

    Documented choice
    -----------------
    Scheduled tasks (``scheduler_service``) load the **real task owner** from
    DB and pass that user's ``user_id`` / ``role`` / email / dept — so agent
    ACL and credential grants apply as the owner. ``EventSource`` has no
    ``owner_user_id`` yet, so we cannot mirror that path.

    Instead we use a configurable service identity via
    ``EVENT_DISPATCH_USER_ID`` (default ``0``) with a **non-admin** ``role``
    (``user``). That avoids the previous ``role: admin`` / ``user_id: 0``
    bypass of agent ACL. Point ``EVENT_DISPATCH_USER_ID`` at a dedicated
    platform user that has been granted the agents the routes target.
    """
    raw = (os.environ.get("EVENT_DISPATCH_USER_ID") or "0").strip()
    try:
        user_id = int(raw)
    except ValueError:
        logger.warning(
            "EVENT_DISPATCH_USER_ID=%r is not an int; falling back to 0", raw
        )
        user_id = 0
    return {
        "user_id": user_id,
        "user_name": "event-dispatch",
        "real_name": "Event Dispatch",
        "role": "user",
        "source": "event_dispatch",
        "is_event_dispatch": True,
    }

_worker_task: Optional[asyncio.Task[None]] = None
_stop_event = asyncio.Event()

_EVENT_PROMPT_FIELDS = (
    "id",
    "source_key",
    "external_id",
    "type",
    "subject",
    "summary",
    "detail",
    "link",
)


def is_event_dispatch_worker_enabled() -> bool:
    """Return False when ``EVENT_DISPATCH_WORKER`` is 0/false/off (tests/local)."""
    raw = os.environ.get("EVENT_DISPATCH_WORKER", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def event_field_map(event: InboundEvent) -> dict[str, str]:
    """Standard event fields available to ``prompt_template`` placeholders."""
    return {
        key: "" if getattr(event, key, None) is None else str(getattr(event, key))
        for key in _EVENT_PROMPT_FIELDS
    }


def build_event_prompt(event: InboundEvent, prompt_template: Optional[str]) -> str:
    """Fill ``prompt_template`` with standard fields, or a default summary line."""
    fields = event_field_map(event)
    template = (prompt_template or "").strip()
    if template:
        # Support both ``{summary}`` and ``{{summary}}`` style tokens.
        rendered = template
        for key, value in fields.items():
            rendered = rendered.replace("{{" + key + "}}", value)
            rendered = rendered.replace("{" + key + "}", value)
        return rendered

    summary = fields.get("summary") or fields.get("subject") or ""
    event_type = fields.get("type") or "event"
    if summary:
        return f"[{event_type}] {summary}"
    return f"Inbound event {event_type} (id={fields.get('id', '')})"


def select_primary_route(routes: Sequence[EventRoute]) -> Optional[EventRoute]:
    """Highest priority = lowest ``priority`` number; tie-break by ``id``."""
    if not routes:
        return None
    return sorted(routes, key=lambda r: (int(r.priority), str(r.id)))[0]


async def run_event_agent(
    agent_id: str,
    prompt: str,
    *,
    dispatch_mode: str,
) -> dict[str, Any]:
    """Run one agent turn for an inbound event.

    **Chosen entrypoint:** ``agent_service.chat_completion``.
    Tests should monkeypatch this function; do not call the LLM in unit tests.
    """
    # Chosen agent entrypoint: agent_service.chat_completion
    from app.services.ai.agent_service import agent_service

    conversation_id = f"event_{uuid.uuid4().hex}"
    user_info = {
        **resolve_event_dispatch_user_info(),
        "dispatch_mode": dispatch_mode,
    }
    result = await agent_service.chat_completion(
        messages=[{"role": "user", "content": prompt}],
        agent_id=agent_id,
        conversation_id=conversation_id,
        user_info=user_info,
        enable_multi_agent=True,
    )
    out: dict[str, Any] = dict(result or {})
    out.setdefault("conversation_id", conversation_id)
    out.setdefault("agent_id", agent_id)
    return out


async def _load_event(session, event_id: str) -> Optional[InboundEvent]:
    result = await session.execute(
        select(InboundEvent).where(InboundEvent.id == event_id)
    )
    return result.scalar_one_or_none()


async def _load_enabled_routes_for_hits(
    session, route_hit_ids: Sequence[str]
) -> list[EventRoute]:
    if not route_hit_ids:
        return []
    result = await session.execute(
        select(EventRoute).where(
            EventRoute.id.in_(list(route_hit_ids)),
            EventRoute.enabled.is_(True),
        )
    )
    return list(result.scalars().all())


def _normalize_route_hits(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if x is not None and str(x)]


async def _persist_dispatch(
    session,
    event: InboundEvent,
    *,
    status: str,
    dispatch: dict[str, Any],
) -> None:
    event.status = status
    event.dispatch = dispatch
    event.updated_at = datetime.utcnow()
    await session.commit()


async def process_inbound_event(event_id: str) -> Optional[str]:
    """Dequeue handler: load event, pick primary route, run agent with retries.

    Returns the terminal status (``dispatched`` / ``failed``) or ``None`` when
    the event is missing / skipped.
    """
    async with AsyncSessionLocal() as session:
        event = await _load_event(session, event_id)
        if event is None:
            logger.warning("event dispatch: inbound event %s not found; skip", event_id)
            return None
        if event.status == "dispatched":
            logger.info("event dispatch: %s already dispatched; skip", event_id)
            return "dispatched"

        hit_ids = _normalize_route_hits(event.route_hits)
        routes = await _load_enabled_routes_for_hits(session, hit_ids)
        route = select_primary_route(routes)
        if route is None:
            dispatch = {
                "error": "no enabled route in route_hits",
                "route_hits": hit_ids,
                "attempts": 0,
            }
            await _persist_dispatch(
                session, event, status="failed", dispatch=dispatch
            )
            return "failed"

        target_agent_id = str(route.target_agent_id)
        dispatch_mode = str(route.dispatch_mode or "direct")
        prompt = build_event_prompt(event, route.prompt_template)
        # Snapshot scalars before long agent call (session may expire).
        event_id_snap = event.id
        route_id_snap = route.id

    last_error: Optional[str] = None
    run_result: Optional[dict[str, Any]] = None
    attempts = 0
    for attempt in range(1, MAX_DISPATCH_ATTEMPTS + 1):
        attempts = attempt
        try:
            run_result = await run_event_agent(
                target_agent_id,
                prompt,
                dispatch_mode=dispatch_mode,
            )
            # Guard: direct must keep the configured agent id.
            called_agent = str(
                (run_result or {}).get("agent_id") or target_agent_id
            )
            if called_agent != target_agent_id:
                raise RuntimeError(
                    f"agent id rewritten: expected {target_agent_id!r}, "
                    f"got {called_agent!r}"
                )
            last_error = None
            break
        except Exception as exc:  # noqa: BLE001 - retry then mark failed
            last_error = str(exc)
            logger.warning(
                "event dispatch: attempt %s/%s failed for %s: %s",
                attempt,
                MAX_DISPATCH_ATTEMPTS,
                event_id_snap,
                exc,
                exc_info=True,
            )
            if attempt < MAX_DISPATCH_ATTEMPTS:
                await asyncio.sleep(0.05 * attempt)

    async with AsyncSessionLocal() as session:
        event = await _load_event(session, event_id_snap)
        if event is None:
            logger.warning(
                "event dispatch: event %s disappeared after run", event_id_snap
            )
            return None

        if last_error is None and run_result is not None:
            finished_at = (
                datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            )
            dispatch = {
                "dispatch_mode": dispatch_mode,
                "target_agent_id": target_agent_id,
                "route_id": route_id_snap,
                "attempts": attempts,
                "conversation_id": run_result.get("conversation_id"),
                "trace_id": run_result.get("trace_id"),
                "run_id": run_result.get("trace_id") or run_result.get("run_id"),
                "agent_name": run_result.get("agent_name"),
                "summary": _truncate_summary(run_result.get("content")),
                "finished_at": finished_at,
            }
            await _persist_dispatch(
                session, event, status="dispatched", dispatch=dispatch
            )
            return "dispatched"

        finished_at = (
            datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        )
        dispatch = {
            "dispatch_mode": dispatch_mode,
            "target_agent_id": target_agent_id,
            "route_id": route_id_snap,
            "attempts": attempts,
            "error": last_error or "unknown dispatch error",
            "finished_at": finished_at,
        }
        await _persist_dispatch(session, event, status="failed", dispatch=dispatch)
        return "failed"


async def dispatch_worker_loop() -> None:
    """Single-consumer loop: BRPOP event_id → process_inbound_event."""
    logger.info("Event dispatch worker loop started")
    while not _stop_event.is_set():
        try:
            event_id = await dequeue_event_dispatch(timeout=DEQUEUE_TIMEOUT_SEC)
        except Exception as exc:  # noqa: BLE001
            logger.warning("event dispatch: dequeue error: %s", exc, exc_info=True)
            await asyncio.sleep(1)
            continue

        if event_id is None:
            continue

        try:
            await process_inbound_event(event_id)
        except Exception as exc:  # noqa: BLE001 - keep loop alive
            logger.error(
                "event dispatch: unhandled error for %s: %s",
                event_id,
                exc,
                exc_info=True,
            )
    logger.info("Event dispatch worker loop stopped")


def start_event_dispatch_worker() -> Optional[asyncio.Task[None]]:
    """Spawn the background loop when enabled; idempotent."""
    global _worker_task
    if not is_event_dispatch_worker_enabled():
        logger.info("EVENT_DISPATCH_WORKER disabled; not starting dispatch worker")
        return None
    if _worker_task is not None and not _worker_task.done():
        return _worker_task
    _stop_event.clear()
    _worker_task = asyncio.create_task(
        dispatch_worker_loop(), name="event-dispatch-worker"
    )
    logger.info("Event dispatch worker task created")
    return _worker_task


async def stop_event_dispatch_worker() -> None:
    """Signal the loop to exit and await the task briefly."""
    global _worker_task
    if _worker_task is None:
        return
    _stop_event.set()
    try:
        await asyncio.wait_for(_worker_task, timeout=5.0)
    except asyncio.TimeoutError:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        logger.warning("Event dispatch worker stop timed out; cancelled")
    _worker_task = None
    _stop_event.clear()
    logger.info("Event dispatch worker stopped")
