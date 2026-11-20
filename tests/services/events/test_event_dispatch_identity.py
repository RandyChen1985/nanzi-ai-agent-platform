"""§10: event dispatch must use source owner_user_id and refuse user_id=0."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.events import dispatch_worker as dw

pytestmark = pytest.mark.no_infrastructure


def test_resolve_refuses_missing_owner():
    with pytest.raises(dw.EventDispatchIdentityError):
        dw.resolve_event_dispatch_user_info(None)


def test_resolve_refuses_zero_owner():
    with pytest.raises(dw.EventDispatchIdentityError):
        dw.resolve_event_dispatch_user_info(0)


def test_resolve_refuses_negative_owner():
    with pytest.raises(dw.EventDispatchIdentityError):
        dw.resolve_event_dispatch_user_info(-1)


def test_resolve_uses_owner_user_id():
    info = dw.resolve_event_dispatch_user_info(42)
    assert info["user_id"] == 42
    assert info["role"] == "user"
    assert info["role"] != "admin"
    assert info.get("is_event_dispatch") is True


@pytest.mark.asyncio
async def test_process_refuses_when_owner_missing(monkeypatch):
    event = SimpleNamespace(
        id="evt-1",
        source_key="erp",
        external_id="ord-1",
        type="order.paid",
        subject=None,
        summary="paid",
        detail=None,
        link=None,
        status="queued",
        route_hits=["route-1"],
        dispatch=None,
    )
    route = SimpleNamespace(
        id="route-1",
        priority=10,
        enabled=True,
        dispatch_mode="direct",
        target_agent_id="agent-x",
        prompt_template=None,
    )
    source = SimpleNamespace(source_key="erp", owner_user_id=None)

    run = AsyncMock(side_effect=AssertionError("must not call agent"))
    monkeypatch.setattr(dw, "run_event_agent", run)
    monkeypatch.setattr(dw, "_claim_inbound_event", AsyncMock(return_value=True))

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(dw, "_load_event", AsyncMock(return_value=event))
    monkeypatch.setattr(
        dw, "_load_enabled_routes_for_hits", AsyncMock(return_value=[route])
    )
    monkeypatch.setattr(dw, "_load_event_source", AsyncMock(return_value=source))

    persisted: list[tuple[str, dict]] = []

    async def persist(_session, ev, *, status, dispatch):
        ev.status = status
        ev.dispatch = dispatch
        persisted.append((status, dispatch))

    monkeypatch.setattr(dw, "_persist_dispatch", persist)

    status = await dw.process_inbound_event("evt-1")
    assert status == "failed"
    assert event.status == "failed"
    assert "owner" in (event.dispatch.get("error") or "").lower()
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_process_refuses_owner_user_id_zero(monkeypatch):
    event = SimpleNamespace(
        id="evt-1",
        source_key="erp",
        type="order.paid",
        subject=None,
        summary="x",
        detail=None,
        link=None,
        external_id="e",
        status="queued",
        route_hits=["route-1"],
        dispatch=None,
    )
    route = SimpleNamespace(
        id="route-1",
        priority=10,
        enabled=True,
        dispatch_mode="direct",
        target_agent_id="agent-x",
        prompt_template=None,
    )
    source = SimpleNamespace(source_key="erp", owner_user_id=0)

    run = AsyncMock(side_effect=AssertionError("must not call agent"))
    monkeypatch.setattr(dw, "run_event_agent", run)
    monkeypatch.setattr(dw, "_claim_inbound_event", AsyncMock(return_value=True))
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(dw, "_load_event", AsyncMock(return_value=event))
    monkeypatch.setattr(
        dw, "_load_enabled_routes_for_hits", AsyncMock(return_value=[route])
    )
    monkeypatch.setattr(dw, "_load_event_source", AsyncMock(return_value=source))

    async def persist(_session, ev, *, status, dispatch):
        ev.status = status
        ev.dispatch = dispatch

    monkeypatch.setattr(dw, "_persist_dispatch", persist)

    status = await dw.process_inbound_event("evt-1")
    assert status == "failed"
    assert event.status == "failed"
    run.assert_not_awaited()
