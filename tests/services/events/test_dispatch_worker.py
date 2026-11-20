"""Unit tests for inbound-event dispatch worker (mocked agent entrypoint)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.events import dispatch_worker as dw

pytestmark = pytest.mark.no_infrastructure


def _event(**kwargs):
    defaults = {
        "id": "evt-1",
        "source_key": "erp",
        "external_id": "ord-9",
        "type": "order.paid",
        "subject": "Order 9",
        "summary": "paid",
        "detail": "detail-text",
        "link": "https://example/9",
        "status": "queued",
        "route_hits": ["route-hi", "route-lo"],
        "dispatch": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _route(**kwargs):
    defaults = {
        "id": "route-hi",
        "priority": 10,
        "enabled": True,
        "dispatch_mode": "direct",
        "target_agent_id": "agent-order-handler",
        "prompt_template": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_build_event_prompt_uses_template_fields():
    event = _event()
    prompt = dw.build_event_prompt(
        event, "Handle {type}: {summary} ({external_id})"
    )
    assert prompt == "Handle order.paid: paid (ord-9)"


def test_build_event_prompt_default_summary():
    event = _event(summary="paid ok")
    assert dw.build_event_prompt(event, None) == "[order.paid] paid ok"


def test_select_primary_route_lowest_priority_number():
    routes = [
        _route(id="b", priority=50, target_agent_id="agent-b"),
        _route(id="a", priority=10, target_agent_id="agent-a"),
        _route(id="c", priority=10, target_agent_id="agent-c"),
    ]
    chosen = dw.select_primary_route(routes)
    assert chosen is not None
    assert chosen.id == "a"
    assert chosen.target_agent_id == "agent-a"


def test_worker_enabled_flag(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_WORKER", "0")
    assert dw.is_event_dispatch_worker_enabled() is False
    monkeypatch.setenv("EVENT_DISPATCH_WORKER", "1")
    assert dw.is_event_dispatch_worker_enabled() is True


@pytest.mark.asyncio
async def test_direct_keeps_target_agent_id_never_sys_agent_chat(monkeypatch):
    """direct mode must call run_event_agent with the route target as-is."""
    event = _event(route_hits=["route-direct"])
    route = _route(
        id="route-direct",
        dispatch_mode="direct",
        target_agent_id="agent-order-handler",
        prompt_template="Do {type}",
    )

    calls: list[dict] = []

    async def fake_run(agent_id, prompt, *, dispatch_mode):
        calls.append(
            {
                "agent_id": agent_id,
                "prompt": prompt,
                "dispatch_mode": dispatch_mode,
            }
        )
        return {
            "agent_id": agent_id,
            "trace_id": "trace-1",
            "conversation_id": "conv-1",
            "content": "ok",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)

    session_load = MagicMock()
    session_load.__aenter__ = AsyncMock(return_value=session_load)
    session_load.__aexit__ = AsyncMock(return_value=None)

    persist_session = MagicMock()
    persist_session.__aenter__ = AsyncMock(return_value=persist_session)
    persist_session.__aexit__ = AsyncMock(return_value=None)

    # First session: load event + routes; second: persist success.
    sessions = [session_load, persist_session]
    session_factory = MagicMock(side_effect=sessions)

    async def load_event(_session, event_id):
        assert event_id == "evt-1"
        return event

    async def load_routes(_session, hit_ids):
        assert hit_ids == ["route-direct"]
        return [route]

    async def persist(_session, ev, *, status, dispatch):
        ev.status = status
        ev.dispatch = dispatch

    monkeypatch.setattr(dw, "AsyncSessionLocal", session_factory)
    monkeypatch.setattr(dw, "_load_event", load_event)
    monkeypatch.setattr(dw, "_load_enabled_routes_for_hits", load_routes)
    monkeypatch.setattr(dw, "_persist_dispatch", persist)

    status = await dw.process_inbound_event("evt-1")

    assert status == "dispatched"
    assert event.status == "dispatched"
    assert len(calls) == 1
    assert calls[0]["agent_id"] == "agent-order-handler"
    assert calls[0]["agent_id"] != "sys-agent-chat"
    assert calls[0]["dispatch_mode"] == "direct"
    assert calls[0]["prompt"] == "Do order.paid"
    assert event.dispatch["target_agent_id"] == "agent-order-handler"
    assert event.dispatch["dispatch_mode"] == "direct"
    assert "sys-agent-chat" not in str(event.dispatch)


@pytest.mark.asyncio
async def test_dispatch_persists_summary_and_finished_at(monkeypatch):
    event = _event(route_hits=["route-direct"])
    route = _route(id="route-direct", target_agent_id="agent-x")

    async def fake_run(agent_id, prompt, *, dispatch_mode):
        return {
            "agent_id": agent_id,
            "trace_id": "tr-9",
            "conversation_id": "c-9",
            "content": "整理完了",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)

    session_load = MagicMock()
    session_load.__aenter__ = AsyncMock(return_value=session_load)
    session_load.__aexit__ = AsyncMock(return_value=None)

    persist_session = MagicMock()
    persist_session.__aenter__ = AsyncMock(return_value=persist_session)
    persist_session.__aexit__ = AsyncMock(return_value=None)

    sessions = [session_load, persist_session]
    session_factory = MagicMock(side_effect=sessions)

    async def load_event(_session, event_id):
        assert event_id == "evt-1"
        return event

    async def load_routes(_session, hit_ids):
        assert hit_ids == ["route-direct"]
        return [route]

    async def persist(_session, ev, *, status, dispatch):
        ev.status = status
        ev.dispatch = dispatch

    monkeypatch.setattr(dw, "AsyncSessionLocal", session_factory)
    monkeypatch.setattr(dw, "_load_event", load_event)
    monkeypatch.setattr(dw, "_load_enabled_routes_for_hits", load_routes)
    monkeypatch.setattr(dw, "_persist_dispatch", persist)

    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    assert event.dispatch["summary"] == "整理完了"
    assert event.dispatch.get("finished_at")
    assert event.dispatch["run_id"] == "tr-9"


@pytest.mark.asyncio
async def test_orchestrated_records_mode_same_call_path(monkeypatch):
    event = _event(route_hits=["route-orch"])
    route = _route(
        id="route-orch",
        dispatch_mode="orchestrated",
        target_agent_id="agent-team-lead",
    )

    async def fake_run(agent_id, prompt, *, dispatch_mode):
        return {
            "agent_id": agent_id,
            "trace_id": "t-orch",
            "conversation_id": "c-orch",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(dw, "_load_event", AsyncMock(return_value=event))
    monkeypatch.setattr(
        dw, "_load_enabled_routes_for_hits", AsyncMock(return_value=[route])
    )

    async def persist(_session, ev, *, status, dispatch):
        ev.status = status
        ev.dispatch = dispatch

    monkeypatch.setattr(dw, "_persist_dispatch", persist)

    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    assert event.dispatch["dispatch_mode"] == "orchestrated"
    assert event.dispatch["target_agent_id"] == "agent-team-lead"


@pytest.mark.asyncio
async def test_failed_after_retries_sets_status_failed(monkeypatch):
    event = _event(route_hits=["route-x"])
    route = _route(id="route-x", target_agent_id="agent-x")

    attempts = {"n": 0}

    async def always_fail(agent_id, prompt, *, dispatch_mode):
        attempts["n"] += 1
        raise RuntimeError("llm down")

    monkeypatch.setattr(dw, "run_event_agent", always_fail)
    monkeypatch.setattr(dw, "MAX_DISPATCH_ATTEMPTS", 3)

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(dw, "_load_event", AsyncMock(return_value=event))
    monkeypatch.setattr(
        dw, "_load_enabled_routes_for_hits", AsyncMock(return_value=[route])
    )

    async def persist(_session, ev, *, status, dispatch):
        ev.status = status
        ev.dispatch = dispatch

    monkeypatch.setattr(dw, "_persist_dispatch", persist)

    with patch("asyncio.sleep", new=AsyncMock()):
        status = await dw.process_inbound_event("evt-1")

    assert status == "failed"
    assert event.status == "failed"
    assert attempts["n"] == 3
    assert "llm down" in event.dispatch["error"]
    assert event.dispatch["attempts"] == 3
    assert event.dispatch["target_agent_id"] == "agent-x"


@pytest.mark.asyncio
async def test_missing_event_skipped(monkeypatch):
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(dw, "_load_event", AsyncMock(return_value=None))

    status = await dw.process_inbound_event("missing")
    assert status is None


@pytest.mark.asyncio
async def test_run_event_agent_calls_chat_completion(monkeypatch):
    """Lock chosen entrypoint name: agent_service.chat_completion."""
    mock_chat = AsyncMock(
        return_value={"content": "hi", "trace_id": "tr", "agent_name": "A"}
    )
    fake_service = SimpleNamespace(chat_completion=mock_chat)
    monkeypatch.setattr(
        "app.services.ai.agent_service.agent_service",
        fake_service,
        raising=False,
    )
    monkeypatch.setenv("EVENT_DISPATCH_USER_ID", "42")

    with patch.dict("sys.modules", {}):
        # Import path used inside run_event_agent
        import app.services.ai.agent_service as agent_service_mod

        monkeypatch.setattr(agent_service_mod, "agent_service", fake_service)

        result = await dw.run_event_agent(
            "agent-keep-me",
            "hello event",
            dispatch_mode="direct",
        )

    mock_chat.assert_awaited_once()
    kwargs = mock_chat.await_args.kwargs
    assert kwargs["agent_id"] == "agent-keep-me"
    assert kwargs["agent_id"] != "sys-agent-chat"
    assert kwargs["messages"][0]["content"] == "hello event"
    assert result["agent_id"] == "agent-keep-me"
    assert result["trace_id"] == "tr"
    # Must not bypass agent ACL with a synthetic admin identity.
    user_info = kwargs["user_info"]
    assert user_info["role"] != "admin"
    assert user_info["role"] == "user"
    assert user_info["user_id"] == 42
    assert user_info.get("is_event_dispatch") is True


def test_resolve_event_dispatch_user_info_never_admin(monkeypatch):
    monkeypatch.delenv("EVENT_DISPATCH_USER_ID", raising=False)
    info = dw.resolve_event_dispatch_user_info()
    assert info["role"] != "admin"
    assert info["user_id"] == 0

    monkeypatch.setenv("EVENT_DISPATCH_USER_ID", "99")
    info2 = dw.resolve_event_dispatch_user_info()
    assert info2["user_id"] == 99
    assert info2["role"] == "user"


@pytest.mark.asyncio
async def test_start_worker_respects_disable_env(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_WORKER", "0")
    # Reset module globals
    monkeypatch.setattr(dw, "_worker_task", None)
    task = dw.start_event_dispatch_worker()
    assert task is None
