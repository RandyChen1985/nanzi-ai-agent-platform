"""§8.2 D4：出站 A 通知关联同一次 execution（run_id）。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.events import dispatch_worker as dw

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_notify_correlates_run_id(monkeypatch):
    created: dict = {}

    class FakeNotif:
        id = 99

    async def fake_create(db, **kwargs):
        created.update(kwargs)
        return FakeNotif()

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def commit(self):
            return None

    monkeypatch.setattr(
        "app.core.orm.AsyncSessionLocal", MagicMock(return_value=FakeSession())
    )
    monkeypatch.setattr(
        "app.services.portal_notification_service.PortalNotificationService.create",
        fake_create,
    )

    notif_id = await dw.notify_event_dispatch_outcome(
        owner_user_id=7,
        event_id="evt-1",
        status="dispatched",
        dispatch={
            "run_id": "tr-abc",
            "trace_id": "tr-abc",
            "target_agent_id": "agent-x",
            "summary": "done",
        },
        event_type="order.paid",
        summary="paid",
    )
    assert notif_id == 99
    assert created["user_id"] == 7
    assert created["resource_type"] == "event_dispatch"
    assert created["resource_id"] == "tr-abc"
    assert created["metadata"]["event_id"] == "evt-1"
    assert created["metadata"]["run_id"] == "tr-abc"


@pytest.mark.asyncio
async def test_process_notifies_on_success(monkeypatch):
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

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        return {
            "agent_id": agent_id,
            "status": "success",
            "trace_id": "tr-notify",
            "conversation_id": "c1",
            "content": "ok",
        }

    notify = AsyncMock(return_value=55)
    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    monkeypatch.setattr(dw, "notify_event_dispatch_outcome", notify)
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
        return True

    monkeypatch.setattr(dw, "_persist_dispatch", persist)

    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    notify.assert_awaited_once()
    kwargs = notify.await_args.kwargs
    assert kwargs["owner_user_id"] == 7
    assert kwargs["status"] == "dispatched"
    assert kwargs["dispatch"]["run_id"] == "tr-notify"
