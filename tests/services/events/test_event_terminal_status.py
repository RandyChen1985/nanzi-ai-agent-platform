"""§10: agent awaiting/error must not map to dispatched/done."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.events import dispatch_worker as dw
from app.services.events.event_outcome import build_event_outcome

pytestmark = pytest.mark.no_infrastructure


def test_awaiting_permission_outcome_is_not_done():
    out = build_event_outcome(
        SimpleNamespace(
            id="evt-1",
            status="awaiting",
            route_hits=["route-a"],
            dispatch={
                "route_id": "route-a",
                "run_id": "tr-1",
                "agent_status": "awaiting_permission",
                "attempts": 1,
                "finished_at": "2026-11-20T01:00:00Z",
            },
        )
    )
    assert out["runs"][0]["state"] != "done"
    assert out["runs"][0]["state"] in {"waiting", "paused", "queued"}


def test_error_status_outcome_is_not_done():
    out = build_event_outcome(
        SimpleNamespace(
            id="evt-1",
            status="failed",
            route_hits=["route-a"],
            dispatch={
                "route_id": "route-a",
                "error": "agent status=error",
                "agent_status": "error",
                "attempts": 1,
            },
        )
    )
    assert out["runs"][0]["state"] != "done"
    assert out["runs"][0]["state"] == "cancelled"


def test_classify_agent_run_status():
    assert dw.classify_agent_run_status({"status": "success"}) == "success"
    assert dw.classify_agent_run_status({"status": "OK"}) == "success"
    assert dw.classify_agent_run_status({"status": "awaiting_permission"}) == "error"
    assert dw.classify_agent_run_status({"status": "awaiting_user"}) == "awaiting"
    assert dw.classify_agent_run_status({"status": "error"}) == "error"
    assert dw.classify_agent_run_status({}) == "success"  # missing → treat as success


@pytest.mark.asyncio
async def test_awaiting_permission_persists_failed_not_dispatched(monkeypatch):
    event = SimpleNamespace(
        id="evt-1",
        source_key="erp",
        external_id="e1",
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
    source = SimpleNamespace(source_key="erp", owner_user_id=7)

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id=None):
        return {
            "agent_id": agent_id,
            "status": "awaiting_permission",
            "trace_id": "tr-wait",
            "conversation_id": "c-wait",
            "content": "need approval",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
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
    assert event.status != "dispatched"
    assert event.status != "awaiting"
    outcome = build_event_outcome(event)
    assert outcome["runs"][0]["state"] == "cancelled"
    assert outcome["runs"][0]["state"] != "done"


@pytest.mark.asyncio
async def test_agent_error_status_persists_failed(monkeypatch):
    event = SimpleNamespace(
        id="evt-1",
        source_key="erp",
        external_id="e1",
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
    source = SimpleNamespace(source_key="erp", owner_user_id=7)

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id=None):
        return {
            "agent_id": agent_id,
            "status": "error",
            "trace_id": "tr-err",
            "content": "boom",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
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
    assert "error" in (event.dispatch.get("error") or "").lower() or event.dispatch.get(
        "agent_status"
    ) == "error"
