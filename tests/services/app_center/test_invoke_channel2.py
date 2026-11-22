"""应用中心通道② invoke 单测（方案 B：pending + 后台任务 + GET outcome）。"""

from __future__ import annotations

import asyncio
from typing import Any, List
from unittest.mock import AsyncMock

import pytest

from app.services.app_center.catalog import AppRecord, reset_registry_for_tests
from app.services.app_center.invoke import get_invoke_outcome, invoke_app_channel2
from app.services.app_center.invoke_result_store import clear_memory_for_tests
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
    clear_memory_for_tests()
    yield
    clear_memory_for_tests()
    reset_registry_for_tests()


def _user(**extra):
    base = {"user_id": 7, "permissions": ["element:app_center:open"]}
    base.update(extra)
    return base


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


def _patch_inline_scheduler(monkeypatch) -> List[Any]:
    """把 create_task 换成收集协程，便于单测 await 跑完。"""
    jobs: List[Any] = []

    def _schedule(coro: Any) -> None:
        jobs.append(coro)

    monkeypatch.setattr("app.services.app_center.invoke._schedule_invoke_job", _schedule)
    return jobs


async def _drain(jobs: List[Any]) -> None:
    while jobs:
        await jobs.pop(0)


@pytest.mark.asyncio
async def test_invoke_requires_agent_binding(monkeypatch):
    async def _boom(**kwargs):
        raise AssertionError("should not call agent")

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _boom)
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2(_user(), "expense")
    assert ei.value.code == "agent_unbound"


@pytest.mark.asyncio
async def test_invoke_returns_pending_then_result(monkeypatch):
    reset_registry_for_tests({"expense": _expense_bound()})
    jobs = _patch_inline_scheduler(monkeypatch)

    async def _fake_run(**kwargs):
        assert kwargs["agent_id"] == "agt_demo"
        return {
            "content": "本月费用平稳，无重大异常。",
            "status": "success",
            "trace_id": "tr-exp-1",
            "conversation_id": "app_expense_abc",
            "agent_id": "agt_demo",
        }

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    out = await invoke_app_channel2(_user(), "expense")
    assert out["ok"] is True
    assert out["status"] == "pending"
    assert out["execution_id"].startswith("app-exec-")
    assert out["outcome"]["state"] == "queued"

    await _drain(jobs)
    result = await get_invoke_outcome(_user(), out["execution_id"], app_id="expense")
    assert result["status"] == "success"
    assert result["ok"] is True
    assert "平稳" in result["content"]
    assert result["conversation_id"] == "app_expense_abc"
    assert result["outcome"]["state"] == "done"


@pytest.mark.asyncio
async def test_invoke_rejects_awaiting_status(monkeypatch):
    reset_registry_for_tests({"expense": _expense_bound()})
    jobs = _patch_inline_scheduler(monkeypatch)

    async def _fake_run(**kwargs):
        return {
            "content": "",
            "status": "awaiting_permission",
            "trace_id": "tr-wait",
            "conversation_id": "c1",
        }

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    out = await invoke_app_channel2(_user(), "expense")
    await _drain(jobs)
    result = await get_invoke_outcome(_user(), out["execution_id"], app_id="expense")
    assert result["status"] == "awaiting"
    assert result["ok"] is False
    assert result["error_code"] == "agent_not_ready"
    assert result["outcome"]["state"] == "paused"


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

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _boom)
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2(_user(), "expense")
    assert ei.value.code == "runtime_disabled"


@pytest.mark.asyncio
async def test_invoke_timeout(monkeypatch):
    """后台任务超时后 GET 为 timeout，POST 本身不抛。"""
    reset_registry_for_tests({"expense": _expense_bound()})
    jobs = _patch_inline_scheduler(monkeypatch)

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
    out = await invoke_app_channel2(_user(), "expense")
    assert out["status"] == "pending"
    await _drain(jobs)
    result = await get_invoke_outcome(_user(), out["execution_id"], app_id="expense")
    assert result["status"] == "timeout"
    assert result["error_code"] == "invoke_timeout"
    assert result["outcome"]["state"] == "cancelled"


@pytest.mark.asyncio
async def test_invoke_success_writes_audit(monkeypatch):
    reset_registry_for_tests({"expense": _expense_bound()})
    jobs = _patch_inline_scheduler(monkeypatch)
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
    await _drain(jobs)
    assert out["status"] == "pending"
    assert logs.await_count >= 2
    codes = [c.kwargs.get("status_code") for c in logs.await_args_list]
    assert 202 in codes
    assert 200 in codes
    done = [c for c in logs.await_args_list if c.kwargs.get("status_code") == 200][0]
    assert done.kwargs["detail"]["execution_id"] == out["execution_id"]


@pytest.mark.asyncio
async def test_invoke_timeout_writes_audit(monkeypatch):
    reset_registry_for_tests({"expense": _expense_bound()})
    jobs = _patch_inline_scheduler(monkeypatch)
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
    out = await invoke_app_channel2(_user(), "expense")
    await _drain(jobs)
    assert any(
        c.kwargs.get("status_code") == 504 and c.kwargs.get("error_message") == "invoke_timeout"
        for c in logs.await_args_list
    )
    assert out["execution_id"]


@pytest.mark.asyncio
async def test_invoke_uses_explicit_agent_id(monkeypatch):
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
    jobs = _patch_inline_scheduler(monkeypatch)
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
    await _drain(jobs)
    assert called_with["agent_id"] == "agt_specific"


@pytest.mark.asyncio
async def test_invoke_falls_back_to_bound_agent_id(monkeypatch):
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
    jobs = _patch_inline_scheduler(monkeypatch)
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
    await invoke_app_channel2(_user(), "expense")
    await _drain(jobs)
    assert called_with["agent_id"] == "agt_default"


@pytest.mark.asyncio
async def test_invoke_requires_bound_agent_even_with_explicit_agent_id():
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


@pytest.mark.asyncio
async def test_get_invoke_forbidden_other_user(monkeypatch):
    reset_registry_for_tests({"expense": _expense_bound()})
    jobs = _patch_inline_scheduler(monkeypatch)

    async def _fake_run(**kwargs):
        return {"content": "x", "status": "success", "conversation_id": "c1"}

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    out = await invoke_app_channel2(_user(user_id=7), "expense")
    await _drain(jobs)
    with pytest.raises(AppCenterGateError) as ei:
        await get_invoke_outcome(_user(user_id=99), out["execution_id"], app_id="expense")
    assert ei.value.code == "forbidden"
