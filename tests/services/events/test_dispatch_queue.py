"""Redis list queue for async event dispatch (LPUSH / BRPOP)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core import redis as redis_mod
from app.services.events.dispatch_queue import (
    DISPATCH_QUEUE_KEY,
    dequeue_event_dispatch,
    dispatch_queue_length,
    enqueue_event_dispatch,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture
def fake_redis(monkeypatch):
    client = MagicMock()
    client.lpush = AsyncMock(return_value=1)
    client.brpop = AsyncMock(return_value=None)
    client.llen = AsyncMock(return_value=0)
    monkeypatch.setattr(redis_mod, "redis_client", client)
    return client


@pytest.mark.asyncio
async def test_enqueue_lpushes_event_id_to_dispatch_key(fake_redis):
    await enqueue_event_dispatch("evt-42")

    fake_redis.lpush.assert_awaited_once_with(DISPATCH_QUEUE_KEY, "evt-42")
    assert DISPATCH_QUEUE_KEY == "nanzi:events:dispatch"


@pytest.mark.asyncio
async def test_dequeue_brpops_and_returns_event_id(fake_redis):
    fake_redis.brpop = AsyncMock(
        return_value=(DISPATCH_QUEUE_KEY, "evt-99")
    )

    event_id = await dequeue_event_dispatch(timeout=3)

    fake_redis.brpop.assert_awaited_once_with(DISPATCH_QUEUE_KEY, timeout=3)
    assert event_id == "evt-99"


@pytest.mark.asyncio
async def test_dispatch_queue_length_llen_on_dispatch_key(fake_redis):
    fake_redis.llen = AsyncMock(return_value=7)

    length = await dispatch_queue_length()

    fake_redis.llen.assert_awaited_once_with(DISPATCH_QUEUE_KEY)
    assert length == 7


@pytest.mark.asyncio
async def test_dispatch_queue_length_returns_zero_when_empty_queue(fake_redis):
    fake_redis.llen = AsyncMock(return_value=0)

    length = await dispatch_queue_length()

    assert length == 0


@pytest.mark.asyncio
async def test_dispatch_queue_length_returns_zero_without_redis(monkeypatch):
    monkeypatch.setattr(redis_mod, "redis_client", None)

    length = await dispatch_queue_length()

    assert length == 0


@pytest.mark.asyncio
async def test_dequeue_returns_none_on_timeout(fake_redis):
    fake_redis.brpop = AsyncMock(return_value=None)

    event_id = await dequeue_event_dispatch()

    fake_redis.brpop.assert_awaited_once_with(DISPATCH_QUEUE_KEY, timeout=5)
    assert event_id is None


def test_redis_socket_timeout_exceeds_dispatch_brpop():
    """空队列 BRPOP 会阻塞至 DEQUEUE_TIMEOUT；socket_timeout 更短会反复 TimeoutError。"""
    from app.core.redis import _redis_connect_kwargs
    from app.services.events.dispatch_worker import DEQUEUE_TIMEOUT_SEC

    kwargs = _redis_connect_kwargs(decode_responses=True)
    assert float(kwargs["socket_timeout"]) > float(DEQUEUE_TIMEOUT_SEC)
