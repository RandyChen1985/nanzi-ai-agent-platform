"""writeback / adopt 编排单测（mock browser，不启真浏览器）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.approval.domain.errors import (
    NotImplementedDomainError,
    UncsUnconfirmedError,
    WritebackRunningError,
)
from app.services.approval.domain.service import SmartApprovalDomainService
from app.services.approval.domain.writeback import (
    WritebackOrchestrator,
    reset_writebacks_for_tests,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _reset_wb():
    reset_writebacks_for_tests()
    yield
    reset_writebacks_for_tests()


@pytest.mark.asyncio
async def test_writeback_uses_browser_executor_when_available():
    calls: list[dict] = []

    async def fake_browser(**kwargs):
        calls.append(kwargs)
        return {
            "status": "verified",
            "channel": "browser",
            "verified_fields": [
                {"field_key": "amount", "value": "3250.00", "match": True}
            ],
            "message": "filled",
        }

    orch = WritebackOrchestrator(
        browser_probe=lambda: True,
        browser_executor=fake_browser,
        form_helpers_available=False,
    )
    started = await orch.run_writeback(
        "case_11842",
        changes=[{"field_key": "amount", "new_value": "3250.00"}],
    )
    assert started["status"] == "verified"
    assert started["channel"] == "browser"
    assert calls and calls[0]["case_id"] == "case_11842"
    polled = orch.get_writeback("case_11842", started["writeback_id"])
    assert polled["verified_fields"][0]["field_key"] == "amount"


@pytest.mark.asyncio
async def test_writeback_falls_back_to_weaver_main_data():
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        browser_executor=None,
        form_helpers_available=True,
    )
    out = await orch.run_writeback(
        "case_11842",
        changes=[{"field_key": "amount", "new_value": "3250.00", "source": "ocr"}],
    )
    assert out["status"] == "verified"
    assert out["channel"] == "weaver_main_data"
    assert out["main_data"] == [{"fieldName": "amount", "fieldValue": "3250.00"}]


@pytest.mark.asyncio
async def test_writeback_clear_not_implemented_without_paths():
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        browser_executor=None,
        form_helpers_available=False,
    )
    with pytest.raises(NotImplementedDomainError):
        await orch.run_writeback(
            "case_11842",
            changes=[{"field_key": "amount", "new_value": "1"}],
        )


@pytest.mark.asyncio
async def test_writeback_running_blocks_second_start():
    gate = asyncio.Event()

    async def slow_browser(**kwargs):
        await gate.wait()
        return {"status": "verified", "channel": "browser"}

    orch = WritebackOrchestrator(
        browser_probe=lambda: True,
        browser_executor=slow_browser,
        form_helpers_available=False,
    )
    first = await orch.start_writeback(
        "case_x",
        changes=[{"field_key": "a", "new_value": "1"}],
        wait=False,
    )
    assert first["status"] == "pending"
    with pytest.raises(Exception) as ei:
        await orch.start_writeback(
            "case_x",
            changes=[{"field_key": "a", "new_value": "2"}],
            wait=False,
        )
    assert getattr(ei.value, "code", "") == "writeback_running"
    gate.set()
    await asyncio.sleep(0)  # let background task finish


@pytest.mark.asyncio
async def test_adopt_blocks_on_uncs_unconfirmed():
    client = AsyncMock()
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        form_helpers_available=True,
    )
    svc = SmartApprovalDomainService(
        client=client,
        oidc=SimpleNamespace(authorization="Bearer t"),
        writeback=orch,
    )
    with pytest.raises(UncsUnconfirmedError):
        await svc.adopt_case(
            {"user_name": "alice"},
            "case_11842",
            action="approve",
            case_payload={
                "case_id": "case_11842",
                "ai": {"uncs": [{"id": "u1", "text": "金额存疑"}]},
            },
            uncs_acked=[],
        )
    client.approve.assert_not_called()


@pytest.mark.asyncio
async def test_adopt_writeback_then_submit_with_main_data():
    client = AsyncMock()
    client.approve = AsyncMock(
        return_value=SimpleNamespace(success=True, message="ok", acted_at=None)
    )
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        form_helpers_available=True,
    )
    svc = SmartApprovalDomainService(
        client=client,
        oidc=SimpleNamespace(authorization="Bearer t"),
        writeback=orch,
    )
    out = await svc.adopt_case(
        {"user_name": "alice"},
        "case_11842",
        action="approve",
        comment="采纳",
        changes=[{"field_key": "amount", "new_value": "3250.00"}],
        uncs_acked=["u1"],
        case_payload={
            "case_id": "case_11842",
            "ai": {"uncs": [{"id": "u1"}]},
        },
    )
    assert out["ok"] is True
    assert out["writeback"]["channel"] == "weaver_main_data"
    assert out["submit"]["ok"] is True
    client.approve.assert_awaited_once()
    req = client.approve.await_args.kwargs["request"]
    assert req.main_data == [{"fieldName": "amount", "fieldValue": "3250.00"}]


@pytest.mark.asyncio
async def test_adopt_blocks_when_writeback_running():
    gate = asyncio.Event()

    async def slow_browser(**kwargs):
        await gate.wait()
        return {"status": "verified", "channel": "browser"}

    orch = WritebackOrchestrator(
        browser_probe=lambda: True,
        browser_executor=slow_browser,
        form_helpers_available=False,
    )
    await orch.start_writeback(
        "case_11842",
        changes=[{"field_key": "a", "new_value": "1"}],
        wait=False,
    )
    svc = SmartApprovalDomainService(
        client=AsyncMock(),
        oidc=SimpleNamespace(authorization="Bearer t"),
        writeback=orch,
    )
    with pytest.raises(WritebackRunningError):
        await svc.adopt_case(
            {"user_name": "alice"},
            "case_11842",
            action="approve",
            case_payload={"ai": {"uncs": []}},
        )
    gate.set()
    await asyncio.sleep(0)
