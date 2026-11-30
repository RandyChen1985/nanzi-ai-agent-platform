"""Elastic dispatch worker loop: parallelism, slot holding, CAS persist."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.events import dispatch_worker as dw

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_persist_dispatch_cas_requires_dispatching(monkeypatch):
    session = MagicMock()
    result_ok = MagicMock(rowcount=1)
    result_miss = MagicMock(rowcount=0)
    session.execute = AsyncMock(side_effect=[result_ok, result_miss])
    session.commit = AsyncMock()
    event = SimpleNamespace(id="evt-cas", status="dispatching")

    ok = await dw._persist_dispatch(
        session, event, status="dispatched", dispatch={"x": 1}
    )
    assert ok is True
    assert event.status == "dispatched"

    event2 = SimpleNamespace(id="evt-cas", status="dispatching")
    lost = await dw._persist_dispatch(
        session, event2, status="dispatched", dispatch={"x": 1}
    )
    assert lost is False
    assert event2.status == "dispatching"


@pytest.mark.asyncio
async def test_loop_parallel_when_target_above_one(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_DYNAMIC", "0")
    monkeypatch.setenv("EVENT_DISPATCH_CONCURRENCY_MAX", "3")
    monkeypatch.setattr(dw, "DEQUEUE_TIMEOUT_SEC", 0.05)

    ids = asyncio.Queue()
    for i in range(3):
        ids.put_nowait(f"evt-{i}")

    active = {"n": 0, "max": 0}
    lock = asyncio.Lock()
    dequeue_calls = {"n": 0}

    async def fake_queue_len():
        return 10

    async def fake_dequeue(timeout=5):
        if dw._stop_event.is_set():
            return None
        dequeue_calls["n"] += 1
        try:
            return ids.get_nowait()
        except asyncio.QueueEmpty:
            await asyncio.sleep(0.01)
            return None

    async def slow_process(event_id: str):
        async with lock:
            active["n"] += 1
            active["max"] = max(active["max"], active["n"])
        await asyncio.sleep(0.12)
        async with lock:
            active["n"] -= 1
        return "dispatched"

    monkeypatch.setattr(dw, "dispatch_queue_length", fake_queue_len)
    monkeypatch.setattr(dw, "dequeue_event_dispatch", fake_dequeue)
    monkeypatch.setattr(dw, "process_inbound_event", slow_process)
    dw._stop_event.clear()
    dw._in_flight.clear()

    loop_task = asyncio.create_task(dw.dispatch_worker_loop())
    try:
        for _ in range(40):
            await asyncio.sleep(0.05)
            if active["max"] >= 2:
                break
    finally:
        dw._stop_event.set()
        await asyncio.wait_for(loop_task, timeout=2)
        dw._in_flight.clear()

    assert active["max"] >= 2


@pytest.mark.asyncio
async def test_retry_holds_slot_in_in_flight(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_DYNAMIC", "0")
    monkeypatch.setenv("EVENT_DISPATCH_CONCURRENCY_MAX", "2")
    monkeypatch.setattr(dw, "DEQUEUE_TIMEOUT_SEC", 0.05)

    attempts = {"n": 0}
    in_retry = asyncio.Event()
    done = asyncio.Event()

    async def fake_queue_len():
        return 1

    gave_id = {"once": False}

    async def fake_dequeue(timeout=5):
        if dw._stop_event.is_set():
            return None
        if not gave_id["once"]:
            gave_id["once"] = True
            return "evt-retry"
        await asyncio.sleep(0.01)
        return None

    async def retry_process(event_id: str):
        for attempt in range(1, 3):
            attempts["n"] += 1
            if attempt == 1:
                in_retry.set()
                await asyncio.sleep(0.2)
            await asyncio.sleep(0)
        done.set()
        return "dispatched"

    monkeypatch.setattr(dw, "dispatch_queue_length", fake_queue_len)
    monkeypatch.setattr(dw, "dequeue_event_dispatch", fake_dequeue)
    monkeypatch.setattr(dw, "process_inbound_event", retry_process)
    dw._stop_event.clear()
    dw._in_flight.clear()

    loop_task = asyncio.create_task(dw.dispatch_worker_loop())
    try:
        await asyncio.wait_for(in_retry.wait(), timeout=2)
        assert len(dw._in_flight) >= 1
        await asyncio.wait_for(done.wait(), timeout=2)
        assert attempts["n"] == 2
    finally:
        dw._stop_event.set()
        await asyncio.wait_for(loop_task, timeout=2)
        dw._in_flight.clear()


@pytest.mark.asyncio
async def test_full_slots_skip_dequeue(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_DYNAMIC", "0")
    monkeypatch.setenv("EVENT_DISPATCH_CONCURRENCY_MAX", "1")
    monkeypatch.setattr(dw, "DEQUEUE_TIMEOUT_SEC", 0.05)

    blocked = asyncio.Event()
    release = asyncio.Event()
    dequeue_calls = {"n": 0}

    async def fake_queue_len():
        return 5

    async def fake_dequeue(timeout=5):
        dequeue_calls["n"] += 1
        return "evt-block"

    async def block_process(event_id: str):
        blocked.set()
        await release.wait()
        return None

    monkeypatch.setattr(dw, "dispatch_queue_length", fake_queue_len)
    monkeypatch.setattr(dw, "dequeue_event_dispatch", fake_dequeue)
    monkeypatch.setattr(dw, "process_inbound_event", block_process)
    dw._stop_event.clear()
    dw._in_flight.clear()

    loop_task = asyncio.create_task(dw.dispatch_worker_loop())
    try:
        await asyncio.wait_for(blocked.wait(), timeout=2)
        before = dequeue_calls["n"]
        await asyncio.sleep(0.12)
        assert dequeue_calls["n"] == before
    finally:
        release.set()
        dw._stop_event.set()
        await asyncio.wait_for(loop_task, timeout=3)
        dw._in_flight.clear()


@pytest.mark.asyncio
async def test_stop_drains_in_flight(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_DYNAMIC", "0")
    monkeypatch.setenv("EVENT_DISPATCH_CONCURRENCY_MAX", "1")
    monkeypatch.setattr(dw, "DEQUEUE_TIMEOUT_SEC", 0.05)

    started = asyncio.Event()
    finish_gate = asyncio.Event()

    async def fake_queue_len():
        return 1

    async def fake_dequeue(timeout=5):
        if not started.is_set():
            started.set()
            return "evt-stop"
        await asyncio.sleep(0.05)
        return None

    async def slow_process(event_id: str):
        await finish_gate.wait()
        return "dispatched"

    monkeypatch.setattr(dw, "dispatch_queue_length", fake_queue_len)
    monkeypatch.setattr(dw, "dequeue_event_dispatch", fake_dequeue)
    monkeypatch.setattr(dw, "process_inbound_event", slow_process)

    dw._stop_event.clear()
    dw._in_flight.clear()
    dw._worker_task = asyncio.create_task(dw.dispatch_worker_loop())

    await asyncio.wait_for(started.wait(), timeout=2)
    assert len(dw._in_flight) == 1

    stop_task = asyncio.create_task(dw.stop_event_dispatch_worker())
    await asyncio.sleep(0.05)
    finish_gate.set()
    await stop_task

    assert dw._worker_task is None