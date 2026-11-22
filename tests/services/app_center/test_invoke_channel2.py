"""应用中心通道② invoke 单测（mock Agent，不打真实 LLM）。"""

from __future__ import annotations

import asyncio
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
    # 显式带 open 权限，避免 assert_app_callable_async 去真实库 enrich 成空集。
    base = {"user_id": 7, "permissions": ["element:app_center:open"]}
    base.update(extra)
    return base


@pytest.mark.asyncio
async def test_invoke_requires_agent_binding(monkeypatch):
    async def _boom(**kwargs):
        raise AssertionError("should not call agent")

    monkeypatch.setattr(
        "app.services.app_center.invoke.run_app_agent",
        _boom,
    )
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2(_user(), "expense")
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
    out = await invoke_app_channel2(_user(), "expense")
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
        await invoke_app_channel2(_user(), "expense")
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
        await invoke_app_channel2(_user(), "expense")
    assert ei.value.code == "runtime_disabled"


def _expense_bound(**kwargs):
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
async def test_invoke_timeout(monkeypatch):
    """run_app_agent 超时时抛 invoke_timeout / HTTP 504。"""
    reset_registry_for_tests({"expense": _expense_bound()})

    async def _slow(**kwargs):
        await asyncio.sleep(999)

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _slow)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_INVOKE_TIMEOUT_SECONDS",
        0.05,
        raising=False,
    )
    monkeypatch.setattr(
        "app.services.app_center.invoke.AppCenterAuditService.log",
        AsyncMock(),
    )
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2(_user(), "expense")
    assert ei.value.code == "invoke_timeout"
    assert ei.value.http_status == 504


@pytest.mark.asyncio
async def test_invoke_success_writes_audit(monkeypatch):
    reset_registry_for_tests({"expense": _expense_bound()})
    logs = AsyncMock()

    async def _fake_run(**kwargs):
        return {
            "content": "ok",
            "status": "success",
            "trace_id": "tr-1",
            "conversation_id": "c1",
            "agent_id": "agt_demo",
        }

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    monkeypatch.setattr("app.services.app_center.invoke.AppCenterAuditService.log", logs)
    out = await invoke_app_channel2(_user(), "expense")
    assert out["ok"] is True
    assert logs.await_count == 1
    kwargs = logs.await_args.kwargs
    assert kwargs["action"] == "invoke"
    assert kwargs["status_code"] == 200
    assert kwargs["detail"]["execution_id"] == "tr-1"


@pytest.mark.asyncio
async def test_invoke_timeout_writes_audit(monkeypatch):
    reset_registry_for_tests({"expense": _expense_bound()})
    logs = AsyncMock()

    async def _slow(**kwargs):
        await asyncio.sleep(999)

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _slow)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_INVOKE_TIMEOUT_SECONDS",
        0.05,
        raising=False,
    )
    monkeypatch.setattr("app.services.app_center.invoke.AppCenterAuditService.log", logs)
    with pytest.raises(AppCenterGateError):
        await invoke_app_channel2(_user(), "expense")
    assert logs.await_count == 1
    kwargs = logs.await_args.kwargs
    assert kwargs["status_code"] == 504
    assert kwargs.get("error_message") == "invoke_timeout"


# ── A14：多 Agent 路由 ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_invoke_uses_explicit_agent_id(monkeypatch):
    """请求指定 agent_id 时，实际调用该 agent，而非 bound_agent_id。"""
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/x",
                runtime_enabled=True,
                bound_agent_id="agt_default",
            )
        }
    )
    called_with: dict = {}

    async def _fake_run(*, agent_id, **kwargs):
        called_with["agent_id"] = agent_id
        return {
            "content": "ok",
            "status": "success",
            "trace_id": "tr-1",
            "conversation_id": "c1",
            "agent_id": agent_id,
        }

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    await invoke_app_channel2(_user(), "expense", agent_id="agt_specific")
    assert called_with["agent_id"] == "agt_specific"


@pytest.mark.asyncio
async def test_invoke_falls_back_to_bound_agent_id(monkeypatch):
    """不指定 agent_id 时，回退使用 bound_agent_id。"""
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/x",
                runtime_enabled=True,
                bound_agent_id="agt_default",
            )
        }
    )
    called_with: dict = {}

    async def _fake_run(*, agent_id, **kwargs):
        called_with["agent_id"] = agent_id
        return {
            "content": "ok",
            "status": "success",
            "trace_id": "tr-1",
            "conversation_id": "c1",
            "agent_id": agent_id,
        }

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    await invoke_app_channel2(_user(), "expense")  # 不传 agent_id
    assert called_with["agent_id"] == "agt_default"


@pytest.mark.asyncio
async def test_invoke_requires_bound_agent_even_with_explicit_agent_id():
    """即使调用方指定了 agent_id，门禁仍要求 bound_agent_id 非空。"""
    reset_registry_for_tests(
        {
            "unbound_app": AppRecord(
                app_id="unbound_app",
                name="未绑定应用",
                path="/x",
                runtime_enabled=True,
                bound_agent_id=None,
            )
        }
    )
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2(_user(), "unbound_app", agent_id="agt_other")
    assert ei.value.code == "agent_unbound"
    assert ei.value.http_status == 409
