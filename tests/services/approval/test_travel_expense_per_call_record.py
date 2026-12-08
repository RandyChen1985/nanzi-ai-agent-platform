"""报销：调用一次记录一次——external_id 含 run_id，每次入站一键一行。

薄封装契约：键/负载组装在 ``travel_expense_events``，写入/幂等/入队唯一归属
``ingest_service.ingest_event``。
"""

from __future__ import annotations

from typing import Any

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
async def test_expense_ingest_delegates_per_run_with_node_prompt(monkeypatch):
    """同 request+flow 再调用（新 run_id）必须换键；node_prompt 落 detail 列。"""
    captured: list[dict[str, Any]] = []
    ensured: list[Any] = []

    class _Event:
        def __init__(self, eid: str) -> None:
            self.id = eid

    async def fake_ensure(_session: Any, *, owner_user_id: Any = None) -> None:
        ensured.append(owner_user_id)

    async def fake_ingest_event(_session: Any, **kwargs: Any):
        captured.append(kwargs)
        return _Event(f"evt-{len(captured)}"), True

    monkeypatch.setattr(tee, "ensure_travel_expense_source_and_route", fake_ensure)
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event",
        fake_ingest_event,
        raising=False,
    )

    session = object()
    eid1 = await tee.ingest_travel_expense_event(
        session,  # type: ignore[arg-type]
        request_id="-1341117",
        flow_id="1335378827825512449",
        detail={},
        run_id="tr_run_1",
        owner_user_id=1,
        node_prompt="节点提示A",
    )
    eid2 = await tee.ingest_travel_expense_event(
        session,  # type: ignore[arg-type]
        request_id="-1341117",
        flow_id="1335378827825512449",
        detail={},
        run_id="tr_run_2",
        owner_user_id=1,
        node_prompt="节点提示B",
    )
    assert eid1 == "evt-1"
    assert eid2 == "evt-2"
    assert ensured == [1, 1]
    # run_id 复合键语义原样保留：每次调用键不同
    assert captured[0]["external_id"] == (
        "travel-expense:-1341117:1335378827825512449:tr_run_1"
    )
    assert captured[1]["external_id"] == (
        "travel-expense:-1341117:1335378827825512449:tr_run_2"
    )
    # node_prompt 落 detail 列（经 {detail} 进 Agent prompt）
    assert captured[0]["detail"] == "节点提示A"
    assert captured[1]["detail"] == "节点提示B"
    # 事件元数据只落 raw_preview（经 {raw_preview} 透传给 Agent）
    assert "1335378827825512449" in captured[0]["raw_preview"]
    assert "节点提示A" not in captured[0]["raw_preview"]
    assert captured[0]["event_type"] == tee.TRAVEL_EXPENSE_EVENT_TYPE
    assert captured[0]["source_key"] == tee.TRAVEL_EXPENSE_SOURCE_KEY
    assert captured[0]["extra"] == {"executor_user_id": 1}


@pytest.mark.asyncio
async def test_expense_same_run_delegates_stable_idempotent_key(monkeypatch):
    """同 run 重复入站：同一 external_id 交 ingest_event 幂等，返回同一行 id。"""
    seen: list[dict[str, Any]] = []

    class _Event:
        id = "exp-same-run"

    async def fake_ingest_event(_session: Any, **kwargs: Any):
        seen.append(kwargs)
        return _Event(), False  # created=False：幂等命中

    monkeypatch.setattr(tee, "ensure_travel_expense_source_and_route", _noop_async)
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event",
        fake_ingest_event,
        raising=False,
    )

    session = object()
    eid1 = await tee.ingest_travel_expense_event(
        session,  # type: ignore[arg-type]
        request_id="r1",
        flow_id="1335378827825512449",
        detail={},
        run_id="tr_same",
        owner_user_id=1,
    )
    eid2 = await tee.ingest_travel_expense_event(
        session,  # type: ignore[arg-type]
        request_id="r1",
        flow_id="1335378827825512449",
        detail={},
        run_id="tr_same",
        owner_user_id=1,
    )
    assert eid1 == eid2 == "exp-same-run"
    assert seen[0]["external_id"] == seen[1]["external_id"] == (
        "travel-expense:r1:1335378827825512449:tr_same"
    )


async def _noop_async(*_args: Any, **_kwargs: Any) -> None:
    return None


def test_expense_ingest_signature_keeps_no_force_or_enqueue_switch():
    """入站薄封装不设开关：force / enqueue 参数已删。"""
    import inspect

    params = inspect.signature(tee.ingest_travel_expense_event).parameters
    assert "force" not in params
    assert "enqueue" not in params
