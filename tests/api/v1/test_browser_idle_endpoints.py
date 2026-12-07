"""浏览器会话空闲字段与「保持活跃」端点契约。

面板上的空闲计时/倒计时全来自这两个接口：

- ``GET /browser/sessions/{id}`` 与 ``/sessions/active`` 必须带 idle 字段；
- ``POST /browser/sessions/{id}/touch`` 负责「保持活跃」，要有 409（会话不在运行）
  与 429（续期太频繁）两种明确失败，而不是让用户以为按钮坏了。
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import browser as browser_endpoints
from app.api.v1.endpoints.browser import (
    get_browser_session,
    list_active_browser_sessions,
    touch_browser_session,
)

pytestmark = pytest.mark.no_infrastructure

USER_INFO = {"id": 7, "user_name": "chenxiaolong", "role": "user"}

SESSION = SimpleNamespace(
    id="sess-1",
    profile_id="prof-1",
    attached_conversation_id="conv-1",
    current_url="https://www.baidu.com/",
    page_title="百度一下，你就知道",
    approval_mode="guarded",
    status="active",
    last_seen_at=None,
    created_at=datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc),
    updated_at=datetime(2026, 12, 7, 8, 30, tzinfo=timezone.utc),
)

SNAPSHOT: dict[str, Any] = {
    "idle_seconds": 750,
    "idle_seconds_left": 1050,
    "effective_idle_seconds": 1800,
    "idle_multiplier": 1.0,
    "busy": False,
    "last_used_at": datetime(2026, 12, 7, 8, 17, 30, tzinfo=timezone.utc),
}


class FakeSessionService:
    def __init__(self, _db: Any) -> None:
        pass

    async def get_owned_session(self, *, user_id: int, session_id: str):
        if session_id != SESSION.id:
            raise browser_endpoints.BrowserAccessDenied("会话不存在")
        return SESSION

    async def list_owned_active(self, *, user_id: int):
        return [SESSION]


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    monkeypatch.setattr(browser_endpoints, "BrowserSessionService", FakeSessionService)
    browser_endpoints._browser_touch_last_at.clear()
    yield
    browser_endpoints._browser_touch_last_at.clear()


@pytest.mark.asyncio
async def test_get_session_returns_idle_fields(monkeypatch):
    async def fake_snapshot(_session_id: str, **_kwargs):
        return dict(SNAPSHOT)

    monkeypatch.setattr(browser_endpoints.browser_runtime, "idle_snapshot", fake_snapshot)

    resp = await get_browser_session("sess-1", user_info=USER_INFO, db=object())

    assert resp.id == "sess-1"
    assert resp.idle_seconds == 750
    assert resp.idle_seconds_left == 1050
    assert resp.effective_idle_seconds == 1800
    assert resp.busy is False
    assert resp.last_used_at == SNAPSHOT["last_used_at"]


@pytest.mark.asyncio
async def test_active_sessions_each_carry_idle_fields(monkeypatch):
    async def fake_snapshot(_session_id: str, **_kwargs):
        return dict(SNAPSHOT)

    monkeypatch.setattr(browser_endpoints.browser_runtime, "idle_snapshot", fake_snapshot)

    sessions = await list_active_browser_sessions(user_info=USER_INFO, db=object())

    assert len(sessions) == 1
    assert sessions[0].idle_seconds_left == 1050


@pytest.mark.asyncio
async def test_idle_failure_does_not_break_session_query(monkeypatch):
    """空闲计时拿不到（多副本 / 进程刚重启）时，会话查询仍要成功。"""

    async def boom(_session_id: str, **_kwargs):
        raise RuntimeError("handle missing")

    monkeypatch.setattr(browser_endpoints.browser_runtime, "idle_snapshot", boom)

    resp = await get_browser_session("sess-1", user_info=USER_INFO, db=object())
    assert resp.id == "sess-1"
    # 字段留空而不是整条 500：面板会退回「只报阈值」
    assert resp.idle_seconds is None


@pytest.mark.asyncio
async def test_touch_refreshes_and_returns_snapshot(monkeypatch):
    async def fake_snapshot(_session_id: str, **_kwargs):
        return dict(SNAPSHOT, idle_seconds=0, idle_seconds_left=1800)

    async def fake_touch(_session_id: str):
        return {"touched": True, "reason": "refreshed"}

    monkeypatch.setattr(browser_endpoints.browser_runtime, "idle_snapshot", fake_snapshot)
    monkeypatch.setattr(browser_endpoints.browser_runtime, "touch_session", fake_touch)

    resp = await touch_browser_session("sess-1", user_info=USER_INFO, db=object())
    assert resp.idle_seconds == 0
    assert resp.idle_seconds_left == 1800


@pytest.mark.asyncio
async def test_touch_on_stopped_session_returns_409(monkeypatch):
    async def fake_touch(_session_id: str):
        return {"touched": False, "reason": "session_not_running"}

    monkeypatch.setattr(browser_endpoints.browser_runtime, "touch_session", fake_touch)

    with pytest.raises(HTTPException) as excinfo:
        await touch_browser_session("sess-1", user_info=USER_INFO, db=object())

    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["reason_code"] == "browser_session_not_running"


@pytest.mark.asyncio
async def test_touch_is_rate_limited(monkeypatch):
    calls = {"n": 0}

    async def fake_snapshot(_session_id: str, **_kwargs):
        return dict(SNAPSHOT, idle_seconds=0)

    async def fake_touch(_session_id: str):
        calls["n"] += 1
        return {"touched": True, "reason": "refreshed"}

    monkeypatch.setattr(browser_endpoints.browser_runtime, "idle_snapshot", fake_snapshot)
    monkeypatch.setattr(browser_endpoints.browser_runtime, "touch_session", fake_touch)

    await touch_browser_session("sess-1", user_info=USER_INFO, db=object())
    with pytest.raises(HTTPException) as excinfo:
        await touch_browser_session("sess-1", user_info=USER_INFO, db=object())

    assert excinfo.value.status_code == 429
    assert excinfo.value.detail["reason_code"] == "browser_touch_rate_limited"
    assert 1 <= excinfo.value.detail["retry_after_seconds"] <= 60
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_touch_rejects_foreign_session(monkeypatch):
    """别人的会话不能续期：归属校验先于任何计时操作。"""

    async def fake_touch(_session_id: str):  # pragma: no cover - 不应被调用
        raise AssertionError("touch 不该在归属校验失败后执行")

    monkeypatch.setattr(browser_endpoints.browser_runtime, "touch_session", fake_touch)

    with pytest.raises(HTTPException) as excinfo:
        await touch_browser_session("other-session", user_info=USER_INFO, db=object())
    assert excinfo.value.status_code == 404
