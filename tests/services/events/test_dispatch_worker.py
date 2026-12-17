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
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _source(**kwargs):
    defaults = {"source_key": "erp", "owner_user_id": 7}
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _patch_process(monkeypatch, event, routes, *, source=None, claim=True):
    """Wire claim + source + sessions for process_inbound_event happy path."""
    if source is None:
        source = _source()

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    # claim session + persist session (and maybe more)
    monkeypatch.setattr(
        dw, "AsyncSessionLocal", MagicMock(return_value=session)
    )
    monkeypatch.setattr(dw, "_claim_inbound_event", AsyncMock(return_value=claim))
    monkeypatch.setattr(dw, "_load_event", AsyncMock(return_value=event))
    monkeypatch.setattr(
        dw, "_load_enabled_routes_for_hits", AsyncMock(return_value=list(routes))
    )
    monkeypatch.setattr(dw, "_load_event_source", AsyncMock(return_value=source))
    # Optional channel-① hook — may be absent on §10 base-only builds.
    monkeypatch.setattr(
        dw,
        "notify_event_dispatch_outcome",
        AsyncMock(return_value=None),
        raising=False,
    )

    async def persist(_session, ev, *, status, dispatch):
        ev.status = status
        ev.dispatch = dispatch
        return True

    monkeypatch.setattr(dw, "_persist_dispatch", persist)
    return session


def test_build_event_prompt_fixed_event_context():
    """路由提示词模板已废弃：固定组装事件上下文（prompt = 任务说明 + 技能 + 上下文）。"""
    event = _event()
    prompt = dw.build_event_prompt(event)
    assert prompt.startswith("事件上下文：")
    assert "类型：order.paid" in prompt
    assert "外部单号：ord-9" in prompt
    assert "摘要：paid" in prompt


def test_build_event_prompt_node_prompt_line():
    """节点提示词（detail）非空必达 prompt；空值/缺失时整行剔除不留尾巴。"""
    prompt = dw.build_event_prompt(_event(detail="重点核对发票与行程"))
    assert "节点要求：重点核对发票与行程" in prompt

    prompt_empty = dw.build_event_prompt(_event(detail=""))
    assert "节点要求" not in prompt_empty
    assert "摘要：paid" in prompt_empty

    prompt_none = dw.build_event_prompt(_event(detail=None))
    assert "节点要求" not in prompt_none
    assert "摘要：paid" in prompt_none


def test_build_event_prompt_raw_preview_passthrough():
    """事件负载 raw_preview 全量透传（workflow_id 等入参进 Agent prompt）。"""
    event = _event(
        raw_preview='{"request_id":"1296345035503763456","workflow_id":"1294597808582926337"}'
    )
    prompt = dw.build_event_prompt(event)
    assert "事件负载：" in prompt
    assert "1294597808582926337" in prompt
    assert "1296345035503763456" in prompt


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
    )

    calls: list[dict] = []

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        calls.append(
            {
                "agent_id": agent_id,
                "prompt": prompt,
                "dispatch_mode": dispatch_mode,
                "owner_user_id": owner_user_id,
            }
        )
        return {
            "agent_id": agent_id,
            "trace_id": "trace-1",
            "conversation_id": "conv-1",
            "content": "ok",
            "status": "success",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    _patch_process(monkeypatch, event, [route])

    status = await dw.process_inbound_event("evt-1")

    assert status == "dispatched"
    assert event.status == "dispatched"
    assert len(calls) == 1
    assert calls[0]["agent_id"] == "agent-order-handler"
    assert calls[0]["agent_id"] != "sys-agent-chat"
    assert calls[0]["dispatch_mode"] == "direct"
    assert calls[0]["prompt"].startswith("事件上下文：")
    assert "类型：order.paid" in calls[0]["prompt"]
    assert calls[0]["owner_user_id"] == 7
    assert event.dispatch["target_agent_id"] == "agent-order-handler"
    assert event.dispatch["dispatch_mode"] == "direct"
    assert "sys-agent-chat" not in str(event.dispatch)


@pytest.mark.asyncio
async def test_dispatch_persists_output_and_finished_at(monkeypatch):
    event = _event(route_hits=["route-direct"])
    route = _route(id="route-direct", target_agent_id="agent-x")

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        return {
            "agent_id": agent_id,
            "trace_id": "tr-9",
            "conversation_id": "c-9",
            "content": "整理完了",
            "status": "success",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    _patch_process(monkeypatch, event, [route])

    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    assert event.dispatch["output"] == "整理完了"
    assert event.dispatch.get("started_at")
    assert event.dispatch.get("finished_at")
    assert event.dispatch["started_at"] <= event.dispatch["finished_at"]
    assert isinstance(event.dispatch.get("duration_ms"), int)
    assert event.dispatch["duration_ms"] >= 0
    assert event.dispatch["run_id"] == "tr-9"


@pytest.mark.asyncio
async def test_dispatch_persists_full_json_without_truncation(monkeypatch):
    event = _event(route_hits=["route-direct"])
    route = _route(id="route-direct", target_agent_id="agent-x")
    huge = '{"decision":"pass","headline":"' + ("差旅" * 1500) + '","source":{"request_id":"1"}}'
    assert len(huge) > 2000
    fenced = f"```json\n{huge}\n```"

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        return {
            "agent_id": agent_id,
            "trace_id": "tr-json",
            "conversation_id": "c-json",
            "content": fenced,
            "status": "success",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    _patch_process(monkeypatch, event, [route])

    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    output = event.dispatch["output"]
    assert "content" not in event.dispatch and "summary" not in event.dispatch
    assert len(output) > 2000
    assert not output.strip().startswith("```")
    import json

    assert json.loads(output)["decision"] == "pass"


@pytest.mark.asyncio
async def test_orchestrated_records_mode_same_call_path(monkeypatch):
    event = _event(route_hits=["route-orch"])
    route = _route(
        id="route-orch",
        dispatch_mode="orchestrated",
        target_agent_id="agent-team-lead",
    )

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        return {
            "agent_id": agent_id,
            "trace_id": "t-orch",
            "conversation_id": "c-orch",
            "status": "success",
            "content": '{"AI总结":"x"}',
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    _patch_process(monkeypatch, event, [route])

    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    assert event.dispatch["dispatch_mode"] == "orchestrated"
    assert event.dispatch["target_agent_id"] == "agent-team-lead"


@pytest.mark.asyncio
async def test_failed_after_retries_sets_status_failed(monkeypatch):
    event = _event(route_hits=["route-x"])
    route = _route(id="route-x", target_agent_id="agent-x")

    attempts = {"n": 0}

    async def always_fail(agent_id, prompt, *, dispatch_mode, owner_user_id):
        attempts["n"] += 1
        raise RuntimeError("llm down")

    monkeypatch.setattr(dw, "run_event_agent", always_fail)
    assert dw.MAX_DISPATCH_ATTEMPTS == 5
    _patch_process(monkeypatch, event, [route])

    with patch("asyncio.sleep", new=AsyncMock()) as sleep:
        status = await dw.process_inbound_event("evt-1")

    assert status == "failed"
    assert event.status == "failed"
    assert attempts["n"] == 5
    assert "llm down" in event.dispatch["error"]
    assert event.dispatch["attempts"] == 5
    assert event.dispatch["target_agent_id"] == "agent-x"
    assert sleep.await_count == 4


@pytest.mark.asyncio
async def test_agent_error_status_retries_then_failed(monkeypatch):
    """方案 1：Agent 返回 error 也计失败并自动重试，满额停 failed。"""
    event = _event(route_hits=["route-x"])
    route = _route(id="route-x", target_agent_id="agent-x")
    calls = {"n": 0}

    async def always_error(agent_id, prompt, *, dispatch_mode, owner_user_id):
        calls["n"] += 1
        return {
            "agent_id": agent_id,
            "status": "error",
            "content": "tool blew up",
            "trace_id": f"t-{calls['n']}",
            "conversation_id": "c-err",
        }

    monkeypatch.setattr(dw, "run_event_agent", always_error)
    _patch_process(monkeypatch, event, [route])

    with patch("asyncio.sleep", new=AsyncMock()):
        status = await dw.process_inbound_event("evt-1")

    assert status == "failed"
    assert event.status == "failed"
    assert calls["n"] == 5
    assert event.dispatch["attempts"] == 5
    assert "agent status=error" in event.dispatch["error"]
    assert event.dispatch["conversation_id"] == "c-err"
    assert event.dispatch["output"] == "tool blew up"


@pytest.mark.asyncio
async def test_agent_error_then_success_stops_retrying(monkeypatch):
    event = _event(route_hits=["route-x"])
    route = _route(id="route-x", target_agent_id="agent-x")
    calls = {"n": 0}

    async def fail_once(agent_id, prompt, *, dispatch_mode, owner_user_id):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"agent_id": agent_id, "status": "failed", "content": "temp"}
        return {
            "agent_id": agent_id,
            "status": "success",
            "content": "ok",
            "trace_id": "t-ok",
        }

    monkeypatch.setattr(dw, "run_event_agent", fail_once)
    _patch_process(monkeypatch, event, [route])

    with patch("asyncio.sleep", new=AsyncMock()):
        status = await dw.process_inbound_event("evt-1")

    assert status == "dispatched"
    assert calls["n"] == 2
    assert event.dispatch["attempts"] == 2
    assert event.dispatch["output"] == "ok"


@pytest.mark.asyncio
async def test_missing_event_skipped(monkeypatch):
    monkeypatch.setattr(dw, "_claim_inbound_event", AsyncMock(return_value=False))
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
        return_value={
            "content": "hi",
            "trace_id": "tr",
            "agent_name": "A",
            "status": "success",
        }
    )
    fake_service = SimpleNamespace(chat_completion=mock_chat)
    monkeypatch.setattr(
        "app.services.ai.agent_service.agent_service",
        fake_service,
        raising=False,
    )

    with patch.dict("sys.modules", {}):
        import app.services.ai.agent_service as agent_service_mod

        monkeypatch.setattr(agent_service_mod, "agent_service", fake_service)

        result = await dw.run_event_agent(
            "agent-keep-me",
            "hello event",
            dispatch_mode="direct",
            owner_user_id=42,
        )

    mock_chat.assert_awaited_once()
    kwargs = mock_chat.await_args.kwargs
    assert kwargs["agent_id"] == "agent-keep-me"
    assert kwargs["agent_id"] != "sys-agent-chat"
    assert kwargs["messages"][0]["content"] == "hello event"
    assert result["agent_id"] == "agent-keep-me"
    assert result["trace_id"] == "tr"
    user_info = kwargs["user_info"]
    assert user_info["role"] != "admin"
    assert user_info["role"] == "user"
    assert user_info["user_id"] == 42
    assert user_info.get("is_event_dispatch") is True
    assert "internal_precheck" not in user_info
    assert kwargs.get("permission_options") == {"approval_mode": "allow"}

    mock_chat.reset_mock()
    token = dw._internal_precheck_dispatch.set(True)
    try:
        await dw.run_event_agent(
            "agent-keep-me",
            "hello event",
            dispatch_mode="direct",
            owner_user_id=42,
        )
    finally:
        dw._internal_precheck_dispatch.reset(token)
    marked = mock_chat.await_args.kwargs["user_info"]
    assert marked["internal_precheck"] is True
    assert marked["user_id"] == 42


def test_resolve_event_dispatch_user_info_refuses_zero():
    with pytest.raises(dw.EventDispatchIdentityError):
        dw.resolve_event_dispatch_user_info(0)
    with pytest.raises(dw.EventDispatchIdentityError):
        dw.resolve_event_dispatch_user_info(None)

    info = dw.resolve_event_dispatch_user_info(99)
    assert info["user_id"] == 99
    assert info["role"] == "user"
    assert info["role"] != "admin"


@pytest.mark.asyncio
async def test_awaiting_permission_marked_failed_not_waiting(monkeypatch):
    """事件无人值守：工具确认应落失败，不能标 awaiting/等待中。"""
    event = _event(route_hits=["route-x"])
    route = _route(id="route-x", target_agent_id="agent-x")

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        return {
            "agent_id": agent_id,
            "status": "awaiting_permission",
            "content": "",
            "trace_id": "tr-wait",
            "conversation_id": "c-wait",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    _patch_process(monkeypatch, event, [route])

    status = await dw.process_inbound_event("evt-1")
    assert status == "failed"
    assert event.status == "failed"
    assert event.status != "awaiting"
    assert event.status != "dispatched"
    assert event.dispatch.get("agent_status") == "awaiting_permission"
    assert "无人值守" in str(event.dispatch.get("error") or "")


@pytest.mark.asyncio
async def test_claim_lost_skips_without_agent(monkeypatch):
    event = _event(route_hits=["route-x"])
    calls = {"n": 0}

    async def boom(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("must not run agent")

    monkeypatch.setattr(dw, "run_event_agent", boom)
    _patch_process(monkeypatch, event, [], claim=False)

    status = await dw.process_inbound_event("evt-1")
    assert status is None
    assert calls["n"] == 0


@pytest.mark.asyncio
async def test_start_worker_respects_disable_env(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_WORKER", "0")
    monkeypatch.setattr(dw, "_worker_task", None)
    task = dw.start_event_dispatch_worker()
    assert task is None


@pytest.mark.asyncio
async def test_startup_reclaim_only_stale_dispatching(monkeypatch):
    """启动回收（reclaim_stale_dispatching 唯一入口）只打过期 dispatching；新鲜执行中的不回收。"""
    from datetime import datetime, timedelta

    fresh = _event(id="evt-fresh", status="dispatching", route_hits=["route-x"])
    fresh.updated_at = datetime.utcnow()
    orphan = _event(id="evt-orphan", status="dispatching", route_hits=["route-x"])
    orphan.updated_at = datetime.utcnow() - timedelta(seconds=1200)
    enqueued: list[str] = []

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [fresh, orphan]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))

    async def fake_enqueue(eid: str):
        enqueued.append(eid)

    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch",
        fake_enqueue,
    )

    n = await dw.reclaim_stale_dispatching()
    assert n == 1
    assert fresh.status == "dispatching"
    assert orphan.status == "queued"
    assert orphan.dispatch is None
    assert enqueued == ["evt-orphan"]
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_startup_reclaim_skips_fresh_dispatching(monkeypatch):
    fresh = _event(id="evt-alive", status="dispatching", route_hits=["route-x"])
    from datetime import datetime

    fresh.updated_at = datetime.utcnow()
    enqueued: list[str] = []

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [fresh]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch",
        AsyncMock(side_effect=lambda eid: enqueued.append(eid)),
    )

    n = await dw.reclaim_stale_dispatching()
    assert n == 0
    assert fresh.status == "dispatching"
    assert enqueued == []
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_reclaim_skips_cross_node_redis_inflight_lease(monkeypatch):
    """多实例：他节点仍在跑时，本机不得因 updated_at 过期误回收（防双跑）。"""
    from datetime import datetime, timedelta

    remote = _event(id="evt-remote", status="dispatching", route_hits=["route-x"])
    remote.updated_at = datetime.utcnow() - timedelta(seconds=1200)
    enqueued: list[str] = []

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [remote]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch",
        AsyncMock(side_effect=lambda eid: enqueued.append(eid)),
    )
    # 本进程无 in-flight，但 Redis 租约显示他节点仍在跑
    assert not dw.is_event_dispatch_in_flight("evt-remote")
    monkeypatch.setattr(
        dw,
        "is_event_dispatch_inflight_anywhere",
        AsyncMock(return_value=True),
    )

    n = await dw.reclaim_stale_dispatching()
    assert n == 0
    assert remote.status == "dispatching"
    assert enqueued == []
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_one_marks_and_clears_redis_inflight_lease(monkeypatch):
    """_run_one 进出必须打/清跨节点租约，供其它实例 reclaim 可见。"""
    marks: list[str] = []
    clears: list[str] = []

    monkeypatch.setattr(
        dw,
        "mark_event_dispatch_inflight",
        AsyncMock(side_effect=lambda eid, **kw: marks.append(str(eid))),
    )
    monkeypatch.setattr(
        dw,
        "clear_event_dispatch_inflight",
        AsyncMock(side_effect=lambda eid: clears.append(str(eid))),
    )
    monkeypatch.setattr(dw, "process_inbound_event", AsyncMock(return_value="failed"))

    await dw._run_one("evt-lease-1")
    assert marks == ["evt-lease-1"]
    assert clears == ["evt-lease-1"]
    assert not dw.is_event_dispatch_in_flight("evt-lease-1")


def test_inflight_lease_helpers_exist():
    assert callable(dw.mark_event_dispatch_inflight)
    assert callable(dw.clear_event_dispatch_inflight)
    assert callable(dw.is_event_dispatch_inflight_anywhere)
    assert dw.DISPATCH_INFLIGHT_KEY_PREFIX.startswith("nanzi:events:")


def test_reclaim_alias_removed():
    """收口：启动不再有独立别名回收器，只保留 reclaim_stale_dispatching 一个入口。"""
    assert not hasattr(dw, "reclaim_orphaned_dispatching_on_startup")
    assert callable(dw.reclaim_stale_dispatching)
    assert callable(dw.reclaim_stale_queued)


@pytest.mark.asyncio
async def test_reclaim_stale_queued_only_orphans(monkeypatch):
    """兜底补队：仅对超时且不在 Redis 队列、不在飞的 queued 事件重新入队。"""
    from datetime import datetime, timedelta

    fresh = _event(id="evt-q-fresh", status="queued", route_hits=["route-x"])
    fresh.updated_at = datetime.utcnow()
    in_redis = _event(id="evt-q-redis", status="queued", route_hits=["route-x"])
    in_redis.updated_at = datetime.utcnow() - timedelta(seconds=180)
    in_flight = _event(id="evt-q-flight", status="queued", route_hits=["route-x"])
    in_flight.updated_at = datetime.utcnow() - timedelta(seconds=180)
    no_routes = _event(id="evt-q-noroute", status="queued", route_hits=[])
    no_routes.updated_at = datetime.utcnow() - timedelta(seconds=180)
    orphan = _event(id="evt-q-orphan", status="queued", route_hits=["route-x"])
    orphan.updated_at = datetime.utcnow() - timedelta(seconds=180)

    enqueued: list[str] = []
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [
        fresh,
        in_redis,
        in_flight,
        no_routes,
        orphan,
    ]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(
        dw,
        "_in_flight_event_ids",
        {"evt-q-flight"},
    )
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.list_queued_event_ids",
        AsyncMock(return_value={"evt-q-redis"}),
    )
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch",
        AsyncMock(side_effect=lambda eid: enqueued.append(eid)),
    )

    n = await dw.reclaim_stale_queued(stale_after_s=60)
    assert n == 1
    assert enqueued == ["evt-q-orphan"]
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_uses_executor_user_id_not_source_owner(monkeypatch):
    event = _event(route_hits=["route-direct"], executor_user_id=42)
    route = _route(id="route-direct", target_agent_id="agent-x")
    calls: list[int] = []

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        calls.append(owner_user_id)
        return {
            "agent_id": agent_id,
            "trace_id": "tr-ex",
            "conversation_id": "c-ex",
            "status": "success",
            "content": '{"AI总结":"x"}',
        }

    mock_lookup = AsyncMock(return_value=42)
    monkeypatch.setattr(dw, "load_active_executor_user_id", mock_lookup)
    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    _patch_process(monkeypatch, event, [route], source=_source(owner_user_id=7))

    status = await dw.process_inbound_event("evt-1")
    assert status == "dispatched"
    assert calls == [42]
    mock_lookup.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalid_executor_fails_without_agent(monkeypatch):
    event = _event(route_hits=["route-x"], executor_user_id=99)
    route = _route(id="route-x", target_agent_id="agent-x")
    calls = {"n": 0}

    async def boom(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("must not run agent")

    mock_lookup = AsyncMock(
        side_effect=dw.EventDispatchIdentityError(
            "事件执行人无效或已停用 (executor_user_id=99)"
        )
    )
    monkeypatch.setattr(dw, "load_active_executor_user_id", mock_lookup)
    monkeypatch.setattr(dw, "run_event_agent", boom)
    _patch_process(monkeypatch, event, [route])

    status = await dw.process_inbound_event("evt-1")
    assert status == "failed"
    assert event.status == "failed"
    assert calls["n"] == 0
    assert "执行人" in str(event.dispatch.get("error") or "")


@pytest.mark.asyncio
async def test_request_key_without_executor_does_not_use_source_owner(monkeypatch):
    event = _event(
        route_hits=["route-x"],
        executor_user_id=None,
        request_key="ab" * 32,
    )
    route = _route(id="route-x", target_agent_id="agent-x")
    calls = {"agent": 0, "source": 0}

    async def boom(*_args, **_kwargs):
        calls["agent"] += 1
        raise AssertionError("must not run agent")

    async def source_load(*_args, **_kwargs):
        calls["source"] += 1
        return _source(owner_user_id=7)

    monkeypatch.setattr(dw, "run_event_agent", boom)
    _patch_process(monkeypatch, event, [route], source=_source(owner_user_id=7))
    monkeypatch.setattr(dw, "_load_event_source", source_load)

    status = await dw.process_inbound_event("evt-1")
    assert status == "failed"
    assert calls == {"agent": 0, "source": 0}
    assert "执行人" in str(event.dispatch.get("error") or "")


@pytest.mark.asyncio
async def test_reclaim_stale_dispatching_skips_request_key(monkeypatch):
    from datetime import datetime, timedelta

    stale = datetime.utcnow() - timedelta(seconds=1200)
    external = _event(
        id="evt-ext", status="dispatching", route_hits=["route-x"]
    )
    external.updated_at = stale
    internal = _event(
        id="evt-int",
        status="dispatching",
        route_hits=["route-x"],
        request_key="rk-precheck-1",
    )
    internal.updated_at = stale
    enqueued: list[str] = []

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [external, internal]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch",
        AsyncMock(side_effect=lambda eid: enqueued.append(eid)),
    )

    n = await dw.reclaim_stale_dispatching(stale_after_s=60)
    assert n == 1
    assert external.status == "queued"
    assert external.dispatch is None
    assert internal.status == "dispatching"
    assert enqueued == ["evt-ext"]


@pytest.mark.asyncio
async def test_reclaim_stale_queued_includes_request_key_orphan(monkeypatch):
    from datetime import datetime, timedelta

    orphan = _event(
        id="evt-rk-orphan",
        status="queued",
        route_hits=["route-x"],
        request_key="rk-orphan",
    )
    orphan.updated_at = datetime.utcnow() - timedelta(seconds=180)
    enqueued: list[str] = []

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [orphan]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.list_queued_event_ids",
        AsyncMock(return_value=set()),
    )
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch",
        AsyncMock(side_effect=lambda eid: enqueued.append(eid)),
    )

    n = await dw.reclaim_stale_queued(stale_after_s=60)
    assert n == 1
    assert enqueued == ["evt-rk-orphan"]


@pytest.mark.asyncio
async def test_reclaim_stale_queued_skips_when_redis_unavailable(monkeypatch):
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.list_queued_event_ids",
        AsyncMock(return_value=None),
    )
    n = await dw.reclaim_stale_queued(stale_after_s=60)
    assert n == 0


@pytest.mark.asyncio
async def test_reclaim_stale_queued_immediate_rescues_fresh_orphans(monkeypatch):
    """启动恢复（immediate=True）：忽略时间阈值，新鲜孤儿也立即补队——
    重启/队列丢失后不留「已落库但没人处理」的空窗。"""
    from datetime import datetime

    fresh = _event(id="evt-q-fresh2", status="queued", route_hits=["route-x"])
    fresh.updated_at = datetime.utcnow()
    in_redis = _event(id="evt-q-redis2", status="queued", route_hits=["route-x"])
    in_redis.updated_at = datetime.utcnow()

    enqueued: list[str] = []
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [fresh, in_redis]
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()

    monkeypatch.setattr(dw, "AsyncSessionLocal", MagicMock(return_value=session))
    monkeypatch.setattr(dw, "_in_flight_event_ids", set())
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.list_queued_event_ids",
        AsyncMock(return_value={"evt-q-redis2"}),
    )
    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch",
        AsyncMock(side_effect=lambda eid: enqueued.append(eid)),
    )

    # 默认（周期）模式：新鲜孤儿按阈值跳过
    n = await dw.reclaim_stale_queued(stale_after_s=60)
    assert n == 0

    # immediate（启动恢复）：新鲜孤儿也补队
    n = await dw.reclaim_stale_queued(immediate=True)
    assert n == 1
    assert enqueued == ["evt-q-fresh2"]


@pytest.mark.asyncio
async def test_finish_discards_outcome_when_cancelled_during_run(monkeypatch):
    """协作式停止：执行期间被手动取消 → 结局不落库，事件保持 cancelled。"""
    event = _event(route_hits=["route-x"], status="queued")

    async def fake_run(agent_id, prompt, *, dispatch_mode, owner_user_id):
        event.status = "cancelled"  # 模拟执行期间被停止
        return {
            "agent_id": agent_id,
            "status": "success",
            "content": '{"AI总结":"x"}',
            "trace_id": "t",
        }

    monkeypatch.setattr(dw, "run_event_agent", fake_run)
    _patch_process(
        monkeypatch, event, [_route(id="route-x", target_agent_id="agent-x")]
    )

    status = await dw.process_inbound_event("evt-1")
    assert status == "cancelled"
    assert event.status == "cancelled"
    assert event.dispatch is None  # 结局被放弃，不覆盖


def test_is_empty_agent_output_detects_truncated_json():
    """截断检测：开头像 JSON 却解析失败（撞 max_tokens）→ 判未完成；空壳同判。"""
    assert dw._is_empty_agent_output({"content": ""}) is True
    assert dw._is_empty_agent_output({"content": "```"}) is True
    # 拦腰截断的 JSON（341B 案形态）
    truncated = '{"AI总结": "**【流程摘要】**\\n主要内容：2025年5月K617/K6'
    assert dw._is_empty_agent_output({"content": truncated}) is True
    # 完整 JSON 与非 JSON 文本（其它业务合法输出）不误判
    assert dw._is_empty_agent_output({"content": '{"AI总结":"x","溯源":{}}'}) is False
    assert dw._is_empty_agent_output({"content": "普通的文本输出"}) is False
