"""差旅审核事件入站与 dispatch.summary 解析（Agent 主路径）。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

from app.services.approval import travel_events as te
from app.services.approval.travel_review import TravelReviewParseError

pytestmark = pytest.mark.no_infrastructure


def _agent_complete_card_json(*, request_id: str = "2107180") -> str:
    """Agent 完整卡：含可展示 checks。"""
    return json.dumps(
        {
            "decision": "pass",
            "suggested_action": "approve",
            "risk": "green",
            "confidence": "high",
            "headline": "Agent 完整自治",
            "reasons": [],
            "field_checks": [],
            "suggested_comment": "同意",
            "checks": [
                {
                    "id": "purpose_present",
                    "title": "出差说明非空",
                    "result": "pass",
                    "note": "Agent rule 项",
                    "engine": "llm",
                },
                {
                    "id": "purpose_quality",
                    "title": "事由是否说清",
                    "result": "pass",
                    "note": "语义 OK",
                    "engine": "llm",
                },
            ],
            "source": {
                "request_id": request_id,
                "workflow_id": "63",
                "node_id": "1535",
                "flow_name": "金山云出差申请",
            },
        },
        ensure_ascii=False,
    )


def test_resolve_complete_agent_card_without_rule_merge():
    """完整 Agent 卡直出，不 merge 服务端 Rule。"""
    dispatch = {"summary": _agent_complete_card_json()}
    card = te.resolve_card_from_dispatch(
        dispatch,
        detail={"field_values": {"出差说明": "x"}},  # 故意塞表单，也应被忽略
    )
    assert card["decision"] == "pass"
    assert card["headline"] == "Agent 完整自治"
    assert card.get("degraded") is not True
    by_id = {c["id"]: c for c in card["checks"]}
    assert by_id["purpose_present"]["result"] == "pass"


def test_resolve_incomplete_agent_card_raises():
    """不完整卡不平台 merge / 不降级出卡。"""
    dispatch = {
        "summary": json.dumps(
            {
                "decision": "challenge",
                "suggested_action": "reject",
                "risk": "yellow",
                "confidence": "high",
                "headline": "缺 checks",
                "reasons": [],
                "suggested_comment": "不允许去",
                "source": {"request_id": "2107180", "workflow_id": "63"},
            },
            ensure_ascii=False,
        )
    }
    with pytest.raises(TravelReviewParseError):
        te.resolve_card_from_dispatch(
            dispatch,
            detail={"field_values": {"出差说明": "合作伙伴大会"}},
        )


def test_resolve_without_agent_output_raises_even_with_detail():
    """无 Agent 输出时不平台 Rule 出卡。"""
    with pytest.raises(TravelReviewParseError):
        te.resolve_card_from_dispatch(
            {"summary": ""},
            detail={"requestid": "1", "field_values": {"出差说明": "x"}},
        )


def test_resolve_card_without_detail_or_summary_raises():
    with pytest.raises(TravelReviewParseError):
        te.resolve_card_from_dispatch({"summary": ""}, detail=None)


def test_build_ingest_body_is_request_id_clue_only():
    body = te.build_travel_review_ingest_body(
        request_id="99",
        run_id="tr_0001",
        detail={"requestid": "99", "flow_name": "出差", "fields": {"出差说明": "会"}},
    )
    parsed = json.loads(body.decode())
    assert parsed == {
        "request_id": "99",
        "run_id": "tr_0001",
        "workflow_id": "63",
    }
    assert "_detail_snapshot_for_degraded" not in parsed
    assert "agent_input" not in parsed
    assert "fields" not in parsed


def test_travel_route_prompt_does_not_interpolate_detail():
    """节点提示词走 {detail} 占位（事件列）；试跑表单数据不进「节点要求」行。"""
    assert "节点要求：{detail}" in te.TRAVEL_REVIEW_PROMPT_TEMPLATE
    msg = te.build_travel_review_user_message(
        event_type="approval.travel_review",
        summary="差旅预审 request=2107180",
        detail={
            "request_id": "2107180",
            "field_values": {"出差说明": "秘密事由"},
        },
    )
    assert "2107180" in msg
    assert "get_weaver_workflow_detail" in msg
    assert "秘密事由" not in msg


def test_external_id_is_per_call_with_run_id():
    """调用一次记录一次：键含 run_id；无 run_id 仅作读卡兼容。"""
    assert te.travel_review_external_id(request_id="2107180") == "travel-review:2107180"
    assert (
        te.travel_review_external_id(request_id="2107180", run_id="tr_0001")
        == "travel-review:2107180:tr_0001"
    )
    assert (
        te.travel_review_external_id(request_id="2107180", run_id="tr_0002")
        != te.travel_review_external_id(request_id="2107180", run_id="tr_0001")
    )
    assert te.travel_review_legacy_external_id_prefix(request_id="2107180") == (
        "travel-review:2107180:"
    )
async def test_process_travel_review_event_delegates(monkeypatch):
    seen: list[str] = []

    async def fake_process(event_id: str):
        seen.append(event_id)
        return "dispatched"

    monkeypatch.setattr(
        "app.services.events.dispatch_worker.process_inbound_event",
        fake_process,
    )
    status = await te.process_travel_review_event("evt-abc")
    assert status == "dispatched"
    assert seen == ["evt-abc"]


class _ScriptedSession:
    def __init__(self, rows: list[Any]):
        self._rows = list(rows)
        self.added: list[Any] = []
        self.flushed = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, _stmt: Any) -> Any:
        row = self._rows.pop(0) if self._rows else None

        class _Result:
            def scalars(self) -> _Result:
                return self

            def first(self) -> Any:
                return row

        return _Result()


@pytest.mark.asyncio
async def test_ensure_source_and_route_creates_when_missing():
    session = _ScriptedSession([None, None, None])
    source, route = await te.ensure_travel_review_source_and_route(
        session, owner_user_id="7"
    )
    assert source.source_key == te.TRAVEL_REVIEW_SOURCE_KEY
    assert source.id == te.TRAVEL_REVIEW_SOURCE_ID
    assert source.owner_user_id == 7
    assert source.enabled is True
    assert route.id == te.TRAVEL_REVIEW_ROUTE_ID
    assert route.type_pattern == te.TRAVEL_REVIEW_EVENT_TYPE
    assert route.target_agent_id == "sys-agent-travel-review"
    assert route.priority == 10
    assert session.flushed == 1
    assert session.added == [source, route]


@pytest.mark.asyncio
async def test_ensure_fills_owner_and_aligns_seed_route_target():
    from app.models.event_ingress import EventRoute, EventSource

    source = EventSource(
        id=te.TRAVEL_REVIEW_SOURCE_ID,
        source_key=te.TRAVEL_REVIEW_SOURCE_KEY,
        name="差旅审核",
        enabled=False,
        verify_header="x-signature",
        owner_user_id=None,
    )
    route = EventRoute(
        id=te.TRAVEL_REVIEW_ROUTE_ID,
        source_key=te.TRAVEL_REVIEW_SOURCE_KEY,
        type_pattern=te.TRAVEL_REVIEW_EVENT_TYPE,
        dispatch_mode="direct",
        target_agent_id="old-agent",
        priority=10,
        enabled=False,
        prompt_template=None,
    )
    session = _ScriptedSession([source, route])
    got_source, got_route = await te.ensure_travel_review_source_and_route(
        session, owner_user_id=9
    )
    assert got_source is source
    assert source.enabled is True
    assert source.owner_user_id == 9
    assert got_route is route
    assert route.enabled is True
    assert route.target_agent_id == "sys-agent-travel-review"
    assert route.prompt_template == te.TRAVEL_REVIEW_PROMPT_TEMPLATE
    assert session.added == []


@pytest.mark.asyncio
async def test_ensure_does_not_clobber_other_route_target():
    from app.models.event_ingress import EventRoute, EventSource

    source = EventSource(
        id="src-other",
        source_key=te.TRAVEL_REVIEW_SOURCE_KEY,
        name="差旅审核",
        enabled=True,
        verify_header="x-signature",
        owner_user_id=3,
    )
    route = EventRoute(
        id="route-custom",
        source_key=te.TRAVEL_REVIEW_SOURCE_KEY,
        type_pattern=te.TRAVEL_REVIEW_EVENT_TYPE,
        dispatch_mode="direct",
        target_agent_id="custom-agent",
        priority=5,
        enabled=False,
    )
    session = _ScriptedSession([source, None, route])
    await te.ensure_travel_review_source_and_route(session, owner_user_id=8)
    assert source.owner_user_id == 3
    assert route.target_agent_id == "custom-agent"
    assert route.enabled is True


@pytest.mark.asyncio
async def test_ingest_delegates_to_ingest_event_thin_wrapper(monkeypatch):
    """薄封装：只组装键/payload + ensure 来源路由，写入器唯一归属 ingest_event。"""
    captured: dict[str, Any] = {}
    ensured: dict[str, Any] = {}

    class _Event:
        id = "evt-ingest-1"

    async def fake_ensure(_session: Any, *, owner_user_id: Any = None) -> None:
        ensured["owner"] = owner_user_id
        ensured["session"] = _session

    async def fake_ingest_event(_session: Any, **kwargs: Any):
        captured.update(kwargs)
        return _Event(), True

    monkeypatch.setattr(te, "ensure_travel_review_source_and_route", fake_ensure)
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event",
        fake_ingest_event,
        raising=False,
    )

    session = object()
    event_id = await te.ingest_travel_review_event(
        session,  # type: ignore[arg-type]
        request_id="2107180",
        detail={"flow_name": "出差", "requestid": "2107180"},
        run_id="tr_0001",
        owner_user_id=7,
    )
    assert event_id == "evt-ingest-1"
    assert ensured["owner"] == 7
    assert ensured["session"] is session
    assert captured["source_key"] == te.TRAVEL_REVIEW_SOURCE_KEY
    assert captured["event_type"] == te.TRAVEL_REVIEW_EVENT_TYPE
    # run_id 复合键语义原样保留
    assert captured["external_id"] == "travel-review:2107180:tr_0001"
    assert captured["subject"] == "出差·2107180"
    assert captured["summary"] == "差旅预审 run=tr_0001 request=2107180"
    # detail 列仍是「单号线索」payload JSON
    assert json.loads(captured["detail"]) == {
        "request_id": "2107180",
        "run_id": "tr_0001",
        "workflow_id": "63",
    }
    assert captured["raw_hash"] == hashlib.sha256(
        captured["detail"].encode("utf-8")
    ).hexdigest()
    assert "2107180" in captured["raw_preview"]
    # owner 经 extra 透传（派发身份列）
    assert captured["extra"] == {"executor_user_id": 7}


def test_ingest_signature_keeps_no_force_or_enqueue_switch():
    """入站薄封装不设开关：force / enqueue 参数已删。"""
    import inspect

    params = inspect.signature(te.ingest_travel_review_event).parameters
    assert "force" not in params
    assert "enqueue" not in params


def test_resolve_owner_user_id_prefers_explicit_numeric():
    assert te.resolve_owner_user_id({"user_id": 3}, explicit="8") == 8
    assert te.resolve_owner_user_id({"user_id": "alice", "id": 4}) == 4
    assert te.coerce_owner_user_id("0") is None
    assert te.coerce_owner_user_id(True) is None


def test_travel_review_event_rank_prefers_dispatched_over_superseded():
    class _E:
        def __init__(self, status: str, dispatch: Any, updated_at: Any = None):
            self.status = status
            self.dispatch = dispatch
            self.updated_at = updated_at

    from datetime import datetime, timedelta

    newer = datetime(2026, 11, 26, 13, 30, 0)
    older = datetime(2026, 11, 26, 5, 0, 0)
    cancelled = _E(
        "failed",
        {"cancelled": True, "error": "superseded"},
        newer,
    )
    done = _E(
        "dispatched",
        {"summary": '{"decision":"challenge"}'},
        older,
    )
    assert te._travel_review_event_rank(done) < te._travel_review_event_rank(cancelled)
    rows = [cancelled, done]
    rows.sort(key=te._travel_review_event_rank)
