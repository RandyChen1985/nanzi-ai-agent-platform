"""运行时反哺后台任务等待策略单测：不得因外部物理库慢而无限拖住响应关闭。"""

import asyncio

import pytest

from app.services.ai.runners.data_agent_runner import _await_drift_tasks

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_await_drift_tasks_returns_quickly_and_keeps_pending_task_running():
    started = asyncio.Event()

    async def slow():
        started.set()
        await asyncio.sleep(10)

    slow_task = asyncio.create_task(slow())
    await started.wait()
    loop = asyncio.get_running_loop()
    start = loop.time()
    pending = await _await_drift_tasks([slow_task], timeout=0.05)
    elapsed = loop.time() - start

    assert pending == 1
    assert elapsed < 1.0
    assert not slow_task.cancelled()
    assert not slow_task.done()

    slow_task.cancel()
    try:
        await slow_task
    except asyncio.CancelledError:
        pass


@pytest.mark.asyncio
async def test_await_drift_tasks_waits_for_fast_task_completion():
    async def fast():
        await asyncio.sleep(0.01)

    task = asyncio.create_task(fast())
    pending = await _await_drift_tasks([task], timeout=1.0)

    assert pending == 0
    assert task.done()
