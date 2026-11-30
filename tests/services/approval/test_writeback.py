"""智能审批 writeback / adopt 编排（mock，不连真实浏览器 / 泛微）。

Preference contract (this task): mainData via form_write first; browser optional fallback.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.approval.domain.errors import (
    ApprovalDomainError,
    NotImplementedDomainError,
    WeaverUnavailableError,
)
from app.services.approval.domain.service import SmartApprovalDomainService
from app.services.approval.domain.writeback import (
    WritebackOrchestrator,
    changes_to_main_data,
    reset_writeback_store_for_tests,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _reset_wb():
    reset_writeback_store_for_tests()
    yield
    reset_writeback_store_for_tests()


def test_changes_to_main_data_uses_form_write_helpers():
    rows = changes_to_main_data(
        [
            {"field_key": "amount", "new_value": "3250.00", "source": "ocr_accepted"},
            {"fieldName": "remark", "fieldValue": "ok"},
        ]
    )
    assert rows == [
        {"fieldName": "amount", "fieldValue": "3250.00"},
        {"fieldName": "remark", "fieldValue": "ok"},
    ]


@pytest.mark.asyncio
async def test_writeback_prefers_browser_executor():
    browser = AsyncMock(
        return_value={
            "status": "verified",
            "message": "browser ok",
            "verified_fields": [
                {"field_key": "amount", "value": "3250.00", "match": True}
            ],
        }
    )
    form = AsyncMock()
    orch = WritebackOrchestrator(
        browser_probe=lambda: True,
        browser_executor=browser,
        form_writer=form,
    )
    started = await orch.start_writeback(
        "case_11842",
        changes=[{"field_key": "amount", "new_value": "3250.00"}],
        note="核对",
        wait=True,
    )
    assert started["status"] == "verified"
    assert started["channel"] == "browser"
    browser.assert_awaited_once()
    form.assert_not_awaited()
    polled = orch.get_writeback("case_11842", started["writeback_id"])
    assert polled["status"] == "verified"
    assert polled["verified_fields"][0]["match"] is True


@pytest.mark.asyncio
async def test_writeback_falls_back_to_weaver_main_data():
    form = AsyncMock(
        return_value={
            "status": "verified",
            "message": "mainData ready",
            "main_data": [{"fieldName": "amount", "fieldValue": "1"}],
        }
    )
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        browser_executor=AsyncMock(),
        form_writer=form,
    )
    started = await orch.start_writeback(
        "case_11842",
        changes=[{"field_key": "amount", "new_value": "1"}],
        wait=True,
    )
    assert started["status"] == "verified"
    assert started["channel"] == "weaver_main_data"
    assert started["main_data"] == [{"fieldName": "amount", "fieldValue": "1"}]
    form.assert_awaited_once()


@pytest.mark.asyncio
async def test_writeback_clear_failure_when_neither_path():
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        browser_executor=None,
        form_writer=None,
        form_helpers_available=False,
    )
    with pytest.raises(NotImplementedDomainError) as ei:
        await orch.start_writeback(
            "case_11842",
            changes=[{"field_key": "amount", "new_value": "1"}],
            wait=True,
        )
    assert ei.value.code == "not_implemented"


@pytest.mark.asyncio
async def test_writeback_running_blocks_second_job():
    hang = AsyncMock(side_effect=lambda **kwargs: __import__("asyncio").sleep(60))
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        form_writer=hang,
        form_helpers_available=True,
    )
    first = await orch.start_writeback(
        "case_11842",
        changes=[{"field_key": "a", "new_value": "1"}],
        wait=False,
    )
    assert first["status"] == "pending"
    with pytest.raises(ApprovalDomainError) as ei:
        await orch.start_writeback(
            "case_11842",
            changes=[{"field_key": "b", "new_value": "2"}],
            wait=False,
        )
    assert ei.value.code == "writeback_running"
    assert ei.value.http_status == 409


@pytest.mark.asyncio
async def test_adopt_blocks_uncs_unconfirmed():
    client = AsyncMock()
    svc = SmartApprovalDomainService(
        client=client, oidc=SimpleNamespace(authorization="Bearer t")
    )

    async def _case(*_a, **_k):
        return {
            "case_id": "case_1",
            "ai": {"uncs": [{"id": "u1", "text": "金额存疑"}]},
            "external": {"request_id": "1"},
        }

    svc.get_case = _case  # type: ignore[method-assign]
    with pytest.raises(ApprovalDomainError) as ei:
        await svc.adopt_case(
            {"user_name": "alice"},
            "case_1",
            action="approve",
            uncs_acked=[],
        )
    assert ei.value.code == "uncs_unconfirmed"
    client.approve.assert_not_called()


@pytest.mark.asyncio
async def test_adopt_writeback_then_submit_with_main_data():
    client = AsyncMock()
    client.approve = AsyncMock(
        return_value=SimpleNamespace(success=True, message="已同意", acted_at=None)
    )
    form = AsyncMock(
        return_value={
            "status": "verified",
            "message": "packed",
            "main_data": [{"fieldName": "amount", "fieldValue": "3250.00"}],
        }
    )
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        form_writer=form,
    )
    svc = SmartApprovalDomainService(
        client=client,
        oidc=SimpleNamespace(authorization="Bearer t"),
        writeback=orch,
    )

    async def _case(*_a, **_k):
        return {
            "case_id": "case_11842",
            "ai": {"uncs": [{"id": "u1"}]},
            "external": {"request_id": "11842"},
        }

    svc.get_case = _case  # type: ignore[method-assign]

    out = await svc.adopt_case(
        {"user_name": "alice"},
        "case_11842",
        action="approve",
        comment="采纳",
        changes=[{"field_key": "amount", "new_value": "3250.00"}],
        uncs_acked=["u1"],
    )
    assert out["ok"] is True
    assert out["adopt_status"] == "submitted"
    assert out["writeback"]["status"] == "verified"
    assert out["submit"]["ok"] is True
    call_kwargs = client.approve.await_args.kwargs
    req = call_kwargs["request"]
    assert req.main_data == [{"fieldName": "amount", "fieldValue": "3250.00"}]


@pytest.mark.asyncio
async def test_adopt_writeback_running_conflict():
    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        form_writer=AsyncMock(
            side_effect=lambda **kwargs: __import__("asyncio").sleep(60)
        ),
        form_helpers_available=True,
    )
    await orch.start_writeback(
        "case_9",
        changes=[{"field_key": "a", "new_value": "1"}],
        wait=False,
    )
    svc = SmartApprovalDomainService(
        client=AsyncMock(),
        oidc=SimpleNamespace(authorization="Bearer t"),
        writeback=orch,
    )

    async def _case(*_a, **_k):
        return {"case_id": "case_9", "ai": {"uncs": []}, "external": {}}

    svc.get_case = _case  # type: ignore[method-assign]
    with pytest.raises(ApprovalDomainError) as ei:
        await svc.adopt_case(
            {"user_name": "alice"},
            "case_9",
            action="approve",
            changes=[{"field_key": "b", "new_value": "2"}],
        )
    assert ei.value.code == "writeback_running"


@pytest.mark.asyncio
async def test_writeback_weaver_unavailable_from_form_writer():
    async def _boom(**_kwargs):
        raise WeaverUnavailableError("OIDC missing")

    orch = WritebackOrchestrator(
        browser_probe=lambda: False,
        form_writer=_boom,
    )
    with pytest.raises(WeaverUnavailableError):
        await orch.start_writeback(
            "case_x",
            changes=[{"field_key": "a", "new_value": "1"}],
            wait=True,
        )
