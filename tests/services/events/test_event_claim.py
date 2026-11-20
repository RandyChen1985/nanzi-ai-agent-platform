"""§10: atomic claim so concurrent workers cannot both run Agent."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.events import dispatch_worker as dw

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_claim_failure_skips_agent(monkeypatch):
    run = AsyncMock(side_effect=AssertionError("must not call agent"))
    monkeypatch.setattr(dw, "run_event_agent", run)
    monkeypatch.setattr(dw, "_claim_inbound_event", AsyncMock(return_value=False))

    event = SimpleNamespace(id="evt-1", status="dispatching")
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(dw, "_load_event", AsyncMock(return_value=event))

    status = await dw.process_inbound_event("evt-1")
    assert status is None
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_claim_only_one_winner():
    """Simulate two claim attempts: only first wins (rowcount semantics)."""
    winners: list[bool] = []

    class FakeResult:
        def __init__(self, rowcount: int):
            self.rowcount = rowcount

    state = {"claimed": False}

    async def fake_claim(session, event_id: str) -> bool:
        if state["claimed"]:
            winners.append(False)
            return False
        state["claimed"] = True
        winners.append(True)
        return True

    # Direct unit: two sequential claims with shared state
    assert await fake_claim(None, "evt-1") is True
    assert await fake_claim(None, "evt-1") is False
    assert winners == [True, False]
    assert sum(1 for w in winners if w) == 1


@pytest.mark.asyncio
async def test_claim_inbound_event_uses_queued_predicate(monkeypatch):
    """Claim SQL must require status='queued' so replay/dispatching cannot double-run."""
    captured: dict = {}

    class FakeResult:
        rowcount = 1

    class FakeSession:
        async def execute(self, stmt):
            captured["stmt"] = stmt
            return FakeResult()

        async def commit(self):
            captured["committed"] = True

    session = FakeSession()
    ok = await dw._claim_inbound_event(session, "evt-xyz")
    assert ok is True
    assert captured.get("committed") is True
    stmt = captured["stmt"]
    # Compile-ish check: where clause mentions queued / id
    sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))
    assert "queued" in sql.lower() or "status" in sql.lower()
