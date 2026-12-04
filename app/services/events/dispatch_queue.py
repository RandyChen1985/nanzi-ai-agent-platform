"""Redis list queue for asynchronous inbound-event dispatch.

Producer (ingest) LPUSHes ``event_id``; consumer (worker) BRPOPs.
Key namespace ``nanzi:events:*`` is isolated from task-lock keys.
"""

from __future__ import annotations

from app.core import redis as redis_mod

DISPATCH_QUEUE_KEY = "nanzi:events:dispatch"


async def enqueue_event_dispatch(event_id: str) -> None:
    """Push ``event_id`` onto the dispatch queue (LPUSH)."""
    client = redis_mod.redis_client
    if client is None:
        raise RuntimeError("Redis client is not initialized")
    await client.lpush(DISPATCH_QUEUE_KEY, event_id)


async def dispatch_queue_length() -> int:
    """Return ``LLEN`` of the dispatch queue; 0 when Redis is unavailable or empty."""
    client = redis_mod.redis_client
    if client is None:
        return 0
    return int(await client.llen(DISPATCH_QUEUE_KEY))


async def dequeue_event_dispatch(timeout: int = 5) -> str | None:
    """Pop one ``event_id`` from the dispatch queue (BRPOP).

    Returns ``None`` when the wait times out or Redis is unavailable.
    """
    client = redis_mod.redis_client
    if client is None:
        return None
    result = await client.brpop(DISPATCH_QUEUE_KEY, timeout=timeout)
    if result is None:
        return None
    _key, value = result
    return value


async def list_queued_event_ids() -> set[str] | None:
    """Return all ``event_id``s currently in Redis queue, or ``None`` if Redis is unavailable."""
    client = redis_mod.redis_client
    if client is None:
        return None
    items = await client.lrange(DISPATCH_QUEUE_KEY, 0, -1)
    return {str(x) for x in (items or []) if x is not None}
