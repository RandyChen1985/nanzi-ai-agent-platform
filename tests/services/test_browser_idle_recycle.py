"""浏览器空闲会话：快照、续期与巡检调度契约。

背景（用户核实）：``clean_idle_sessions()`` 的代码早就写好了，但**全仓没有任何生产调用**
——只有单测调过它，``main.py`` 只在关机时 ``shutdown()``。于是空闲的 headless Chromium
只增不减（每个约 150–300MB），只能靠用户手动结束会话或重启服务。

这组断言锁四件事：

1. 空闲快照与回收判据同源（worker 的 ``last_active_at``），拿不到就返回全 ``None``；
2. ``touch_session`` 只刷新计时，不碰页面；会话不在本进程时明确返回未命中；
3. ``clean_idle_sessions`` 真的被定时任务调用了（否则等于没修）；
4. 巡检任务可重复启动（幂等）且能干净停止。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from app.services.ai.browser import browser_runtime as runtime_module
from app.services.ai.browser.browser_runtime import BrowserRuntime
from app.services.ai.browser.browser_worker import BrowserWorker

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "app/main.py"


def _worker() -> BrowserWorker:
    return BrowserWorker(url_validator=lambda url: url, request_validator=lambda url: url)


def _handle(last_active_at: float) -> Mock:
    handle = Mock()
    handle.last_active_at = last_active_at
    handle.touch = Mock()
    return handle


@pytest.mark.asyncio
async def test_idle_snapshot_without_session_is_unknown():
    worker = _worker()
    snap = await worker.idle_snapshot("missing", idle_seconds=1800)

    # 「不知道」不能伪装成「刚活动过」：两个计数都必须是 None
    assert snap["idle_seconds"] is None
    assert snap["idle_seconds_left"] is None
    assert snap["last_used_at"] is None
    # 阈值仍然要给，界面靠它说「空闲 30 分钟会被回收」
    assert snap["effective_idle_seconds"] == 1800
    assert snap["idle_multiplier"] == 1.0


@pytest.mark.asyncio
async def test_idle_snapshot_matches_reaper_criteria():
    worker = _worker()
    loop = asyncio.get_running_loop()
    worker._handles = {"s1": _handle(1000.0 - 720)}  # 已空闲 12 分钟

    with pytest.MonkeyPatch().context() as m:
        m.setattr(loop, "time", lambda: 1000.0)
        snap = await worker.idle_snapshot("s1", idle_seconds=1800)

    assert snap["idle_seconds"] == 720
    assert snap["idle_seconds_left"] == 1080
    assert snap["effective_idle_seconds"] == 1800
    # 墙钟时间由空闲秒数反推，不能把 monotonic 直接透给前端
    assert isinstance(snap["last_used_at"], datetime)
    assert snap["last_used_at"].tzinfo is not None
    delta = (datetime.now(timezone.utc) - snap["last_used_at"]).total_seconds()
    assert 715 <= delta <= 725


@pytest.mark.asyncio
async def test_idle_snapshot_passes_busy_through():
    worker = _worker()
    loop = asyncio.get_running_loop()
    worker._handles = {"s1": _handle(1000.0 - 5)}

    with pytest.MonkeyPatch().context() as m:
        m.setattr(loop, "time", lambda: 1000.0)
        snap = await worker.idle_snapshot("s1", idle_seconds=1800, busy=True)

    assert snap["busy"] is True
    # 忙碌时依旧如实报空闲秒数，由界面决定怎么讲（「操作中 · 不会关闭」）
    assert snap["idle_seconds"] == 5


@pytest.mark.asyncio
async def test_touch_refreshes_last_active_at():
    worker = _worker()
    handle = _handle(0.0)
    worker._handles = {"s1": handle}

    result = await worker.touch_session("s1")
    assert result == {"touched": True, "reason": "refreshed"}
    handle.touch.assert_called_once()


@pytest.mark.asyncio
async def test_touch_without_session_reports_miss():
    worker = _worker()
    result = await worker.touch_session("missing")
    assert result == {"touched": False, "reason": "session_not_running"}


@pytest.mark.asyncio
async def test_runtime_marks_busy_for_ai_action_and_human_control():
    runtime = BrowserRuntime()
    runtime.worker.idle_snapshot = AsyncMock(
        return_value={"idle_seconds": 1, "idle_seconds_left": 2, "busy": False}
    )

    # AI 正在执行动作
    runtime.get_ai_action = lambda session_id: {"action": "click"}  # type: ignore[assignment]
    await runtime.idle_snapshot("s1")
    assert runtime.worker.idle_snapshot.await_args.kwargs["busy"] is True

    # 人工接管
    runtime.get_ai_action = lambda session_id: None  # type: ignore[assignment]
    runtime.control_state = lambda session_id: {"owner": "human", "reason": "manual"}  # type: ignore[assignment]
    await runtime.idle_snapshot("s1")
    assert runtime.worker.idle_snapshot.await_args.kwargs["busy"] is True

    # 都没有 → 空闲态
    runtime.control_state = lambda session_id: {"owner": "ai", "reason": None}  # type: ignore[assignment]
    await runtime.idle_snapshot("s1")
    assert runtime.worker.idle_snapshot.await_args.kwargs["busy"] is False


@pytest.mark.asyncio
async def test_reaper_loop_calls_clean_idle_sessions():
    """核心回归：清理函数必须真的被调度调用（这正是原来缺失的那一环）。"""
    calls = {"n": 0}

    async def fake_clean(*_args, **_kwargs):
        calls["n"] += 1
        return []

    original = runtime_module.browser_runtime.clean_idle_sessions
    runtime_module.browser_runtime.clean_idle_sessions = fake_clean  # type: ignore[assignment]
    try:
        task = runtime_module.start_browser_session_reaper(interval_seconds=0.01)
        await asyncio.sleep(0.06)
        await runtime_module.stop_browser_session_reaper()
        assert task.done()
    finally:
        runtime_module.browser_runtime.clean_idle_sessions = original  # type: ignore[assignment]

    assert calls["n"] >= 2


@pytest.mark.asyncio
async def test_reaper_start_is_idempotent_and_stoppable():
    task1 = runtime_module.start_browser_session_reaper(interval_seconds=60)
    task2 = runtime_module.start_browser_session_reaper(interval_seconds=60)
    assert task1 is task2
    await runtime_module.stop_browser_session_reaper()
    assert task1.cancelled() or task1.done()
    # 停掉之后再启动是新任务，不会复用已取消的那个
    task3 = runtime_module.start_browser_session_reaper(interval_seconds=60)
    assert task3 is not task1
    await runtime_module.stop_browser_session_reaper()


def test_reaper_wired_into_app_lifespan():
    """断言启动/关停都接在 main.py 上——只加函数不接线等于没修。"""
    source = MAIN.read_text(encoding="utf-8")
    assert "start_browser_session_reaper()" in source
    assert "stop_browser_session_reaper" in source
    # 启动点必须在 lifespan 里、且与沙箱回收器相邻（同一批后台任务）
    assert source.index("start_docker_workspace_reaper()") < source.index(
        "start_browser_session_reaper()"
    )
