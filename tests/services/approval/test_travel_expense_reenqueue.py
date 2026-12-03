"""报销按次建行后：同 run 竞态才触达已有行；跨次调用见 per_call_record。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.services.approval import travel_expense_events as tee

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_expense_same_run_integrity_returns_existing(monkeypatch):
    existing = SimpleNamespace(
        id="exp-same-run",
        status="queued",
        external_id="travel-expense:r1:1335378827825512449:tr_same",
        route_hits=["route-x"],
    )
    session = MagicMock()
    session.add = MagicMock()
    session.commit = AsyncMock(side_effect=IntegrityError("", {}, None))
    session.rollback = AsyncMock()
    enqueue = AsyncMock()

    monkeypatch.setattr(
        "app.models.event_ingress.InboundEvent",
        lambda **kwargs: SimpleNamespace(**kwargs),
    )
    monkeypatch.setattr(tee, "ensure_travel_expense_source_and_route", AsyncMock())
    monkeypatch.setattr(
        tee, "find_existing_travel_expense_event", AsyncMock(return_value=existing)
    )
    monkeypatch.setattr(
        "app.services.events.ingest_service._match_routes",
        AsyncMock(return_value=[SimpleNamespace(id="route-x")]),
    )
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch", enqueue
    )

    eid = await tee.ingest_travel_expense_event(
        session,
        request_id="r1",
        flow_id="1335378827825512449",
        detail={},
        run_id="tr_same",
        owner_user_id=1,
    )
    assert eid == "exp-same-run"
    enqueue.assert_awaited_once_with("exp-same-run")
