"""2026-11-22 详细设计 §11 补充：未迁入 channel2 / runtime_gate 的边角审计。"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.services.app_center.catalog import AppRecord, reset_registry_for_tests
from app.services.app_center.invoke import invoke_app_channel2
from app.services.app_center.runtime import AppCenterGateError

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _restore_registry(monkeypatch):
    monkeypatch.delenv("APP_CENTER_EXPENSE_AGENT_ID", raising=False)
    monkeypatch.delenv("APP_CENTER_BOUND_AGENT_EXPENSE", raising=False)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_EXPENSE_AGENT_ID",
        None,
        raising=False,
    )
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_INVOKE_TIMEOUT_SECONDS",
        25,
        raising=False,
    )
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


def _user(**extra):
    base = {"user_id": 7, "permissions": ["element:app_center:open"]}
    base.update(extra)
    return base


def _expense(**kwargs):
    base = dict(
        app_id="expense",
        name="费用分析",
        path="/dashboard/apps/expense",
        runtime_enabled=True,
        bound_agent_id="agt_demo",
        listing_status="published",
    )
    base.update(kwargs)
    return AppRecord(**base)


@pytest.mark.asyncio
async def test_invoke_agent_not_ready_writes_audit(monkeypatch):
    reset_registry_for_tests({"expense": _expense()})
    logs = AsyncMock()
    jobs = []

    def _schedule(coro):
        jobs.append(coro)

    async def _fake_run(**kwargs):
        return {"content": "", "status": "awaiting_permission", "trace_id": "tr-w"}

    monkeypatch.setattr("app.services.app_center.invoke._schedule_invoke_job", _schedule)
    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    monkeypatch.setattr("app.services.app_center.invoke.AppCenterAuditService.log", logs)
    out = await invoke_app_channel2(_user(), "expense")
    assert out["status"] == "pending"
    while jobs:
        await jobs.pop(0)
    assert any(c.kwargs.get("status_code") == 502 for c in logs.await_args_list)
    fail = [c for c in logs.await_args_list if c.kwargs.get("status_code") == 502][0]
    assert fail.kwargs["action"] == "invoke"
    assert fail.kwargs.get("error_message") == "agent_not_ready"