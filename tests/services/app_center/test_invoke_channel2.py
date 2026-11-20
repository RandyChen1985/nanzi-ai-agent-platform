"""应用中心通道② invoke 单测（mock Agent，不打真实 LLM）。"""

from __future__ import annotations

import pytest

from app.services.app_center.catalog import AppRecord, reset_registry_for_tests
from app.services.app_center.invoke import invoke_app_channel2
from app.services.app_center.runtime import AppCenterGateError

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _restore_registry():
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


@pytest.mark.asyncio
async def test_invoke_requires_agent_binding(monkeypatch):
    async def _boom(**kwargs):
        raise AssertionError("should not call agent")

    monkeypatch.setattr(
        "app.services.app_center.invoke.run_app_agent",
        _boom,
    )
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2({"user_id": 7}, "expense")
    assert ei.value.code == "agent_unbound"


@pytest.mark.asyncio
async def test_invoke_returns_execution_id(monkeypatch):
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/dashboard/apps/expense",
                runtime_enabled=True,
                bound_agent_id="agt_demo",
            )
        }
    )

    async def _fake_run(**kwargs):
        assert kwargs["agent_id"] == "agt_demo"
        assert "费用" in kwargs["prompt"] or kwargs["prompt"]
        return {
            "content": "本月费用平稳，无重大异常。",
            "status": "success",
            "trace_id": "tr-exp-1",
            "conversation_id": "app_expense_abc",
            "agent_id": "agt_demo",
        }

    monkeypatch.setattr(
        "app.services.app_center.invoke.run_app_agent",
        _fake_run,
    )
    out = await invoke_app_channel2({"user_id": 7}, "expense")
    assert out["ok"] is True
    assert out["execution_id"] == "tr-exp-1"
    assert out["conversation_id"] == "app_expense_abc"
    assert "平稳" in out["content"]


@pytest.mark.asyncio
async def test_invoke_rejects_awaiting_status(monkeypatch):
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/dashboard/apps/expense",
                runtime_enabled=True,
                bound_agent_id="agt_demo",
            )
        }
    )

    async def _fake_run(**kwargs):
        return {
            "content": "",
            "status": "awaiting_permission",
            "trace_id": "tr-wait",
            "conversation_id": "c1",
        }

    monkeypatch.setattr(
        "app.services.app_center.invoke.run_app_agent",
        _fake_run,
    )
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2({"user_id": 7}, "expense")
    assert ei.value.code == "agent_not_ready"
    assert ei.value.http_status == 502


@pytest.mark.asyncio
async def test_invoke_respects_runtime_disabled(monkeypatch):
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/dashboard/apps/expense",
                runtime_enabled=False,
                bound_agent_id="agt_demo",
            )
        }
    )

    async def _boom(**kwargs):
        raise AssertionError("disabled app must not run")

    monkeypatch.setattr(
        "app.services.app_center.invoke.run_app_agent",
        _boom,
    )
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2({"user_id": 7}, "expense")
    assert ei.value.code == "runtime_disabled"
