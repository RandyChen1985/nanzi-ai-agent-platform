"""报销：调用一次记录一次——external_id 含 run_id，每次入站新建行。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.approval import travel_expense_events as tee

pytestmark = pytest.mark.no_infrastructure


def test_expense_external_id_includes_run_id():
    assert (
        tee.travel_expense_external_id(
            request_id="-1341117",
            flow_id="1335378827825512449",
            run_id="tr_0002_aaa",
        )
        == "travel-expense:-1341117:1335378827825512449:tr_0002_aaa"
    )
    assert (
        tee.travel_expense_external_id(
            request_id="-1341117",
            flow_id="1335378827825512449",
            run_id="tr_0002_bbb",
        )
        != tee.travel_expense_external_id(
            request_id="-1341117",
            flow_id="1335378827825512449",
            run_id="tr_0002_aaa",
        )
    )


@pytest.mark.asyncio
async def test_expense_ingest_always_inserts_new_row(monkeypatch):
    """同 request+flow 再调用（新 run_id）必须新建，不得复用旧行。"""
    added: list[Any] = []

    class FakeInbound:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            added.append(self)

    session = MagicMock()
    session.add = MagicMock(side_effect=lambda obj: None)
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    enqueue = AsyncMock()

    monkeypatch.setattr("app.models.event_ingress.InboundEvent", FakeInbound)
    monkeypatch.setattr(tee, "ensure_travel_expense_source_and_route", AsyncMock())
    monkeypatch.setattr(
        tee, "find_existing_travel_expense_event", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        "app.services.events.ingest_service._match_routes",
        AsyncMock(return_value=[SimpleNamespace(id="route-x")]),
    )
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch", enqueue
    )

    eid1 = await tee.ingest_travel_expense_event(
        session,
        request_id="-1341117",
        flow_id="1335378827825512449",
        detail={},
        run_id="tr_run_1",
        owner_user_id=1,
    )
    eid2 = await tee.ingest_travel_expense_event(
        session,
        request_id="-1341117",
        flow_id="1335378827825512449",
        detail={},
        run_id="tr_run_2",
        owner_user_id=1,
    )
    assert eid1 != eid2
    assert len(added) == 2
    assert added[0].external_id.endswith(":tr_run_1")
    assert added[1].external_id.endswith(":tr_run_2")
    assert enqueue.await_count == 2
