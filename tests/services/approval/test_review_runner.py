"""差旅预审 run 编排（mock Portal + mock 事件派发路径）。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.services.approval.domain.review_runner import ReviewRunStore, ReviewRunner
from app.services.approval.weaver.oidc import PortalOidcHeaders

pytestmark = pytest.mark.no_infrastructure


class _FakeClient:
    def __init__(self, data: dict[str, Any]):
        self._data = data
        self.calls: list[str] = []

    async def call_detail_api(self, *, business_key: str, oidc: Any) -> dict[str, Any]:
        self.calls.append(business_key)
        return {"errno": 10000, "errmsg": "ok", "data": self._data}


def _agent_summary(*, comment: str = "不允许去") -> str:
    """两键结论卡：展示内容全在 AI总结（五段 Markdown，无内容段省略）。"""
    return json.dumps(
        {
            "AI总结": (
                "**【报销摘要】**\n"
                "报销人：谢阅\n"
                "报销公司：北京金山云网络技术有限公司\n"
                "报销部门：参谋部/信息技术部\n"
                "报销事由：合作伙伴大会\n"
                '实际支付金额：<span style="color:red">**1,864.19**</span>\n'
                '申请报销金额：<span style="color:red">**1,864.19**</span>\n'
                "币种：CNY\n"
                "结算方式：银行代发\n"
                "\n"
                "**【费用明细】**\n"
                "| 费用类型 | 申请报销金额 | 实际报销金额 | 预算占用月份 |\n"
                "| --- | ---: | ---: | --- |\n"
                '| 住宿费 | **440.00** | <span style="color:red">**440.00**</span> | 2026-11 |\n'
                "\n"
                "**【结论】**\n"
                f"存在历史退回记录，需先处理退回意见：{comment}。\n"
                "\n"
                "**【风险点】**\n"
                f"- 上级已退回：{comment}（不通过）\n"
                "\n"
                "**【建议】**\n"
                f"建议驳回或退回申请人：{comment}。"
            ),
            "溯源": {
                "流程数字ID": "2107180",
                "工作流ID": "63",
            },
        },
        ensure_ascii=False,
    )


@pytest.fixture
def detail_data() -> dict[str, Any]:
    return {
        "requestid": "2107180",
        "flow_name": "金山云出差申请",
        "flow_node_name": "加签审批",
        "field_values": {
            "出差说明": "合作伙伴大会",
            "出差天数(天)": 3,
            "附件": "",
            "是否项目出差": "否",
            "出差明细": [],
        },
        "approval_values": [
            {
                "节点名称": "直属上级",
                "操作人员": "李春",
                "操作类型": "退回",
                "签字意见": "不允许去",
            }
        ],
        "工作流ID": "63",
        "node_id": "1535",
    }


@pytest.mark.asyncio
async def test_advance_review_run_event_agent_path(detail_data: dict[str, Any]):
    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    ingested: list[dict[str, Any]] = []
    processed: list[str] = []

    async def fake_ingest(*, request_id: str, detail: dict, run_id: str) -> str:
        ingested.append(
            {"流程数字ID": request_id, "run_id": run_id, "detail": detail}
        )
        return "evt-real-1"

    async def fake_process(event_id: str) -> str:
        processed.append(event_id)
        return "dispatched"

    loads = {"n": 0}

    async def fake_loader(event_id: str) -> dict[str, Any] | None:
        assert event_id == "evt-real-1"
        loads["n"] += 1
        # 启动时尚未派发；advance 内联 process 后再出卡
        if loads["n"] == 1:
            return None
        return {"summary": _agent_summary()}

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=fake_process,
        dispatch_loader=fake_loader,
    )

    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    assert started["status"] == "pending"
    run_id = started["run_id"]

    done = await runner.advance_review_run(run_id)
    assert done["status"] == "succeeded"
    assert "存在历史退回记录" in done["review_content"]["AI总结"]  # 结论在 AI总结，消费方自行推断
    assert done["review_content"]["溯源"]["流程数字ID"] == "2107180"
    assert "不允许去" in done["review_content"]["AI总结"]
    assert done["event_id"] == "evt-real-1"
    assert processed == ["evt-real-1"]
    assert len(ingested) == 1
    assert ingested[0]["run_id"] == run_id
    # 完整 Agent 卡：全程不预拉 OA
    assert client.calls == []
    assert "field_values" not in ingested[0]["detail"]

    polled = runner.get_review_run("case_2107180", run_id)
    assert polled["status"] == "succeeded"


@pytest.mark.asyncio
async def test_start_reuses_existing_dispatch_card_without_reprocess(
    detail_data: dict[str, Any],
):
    """同一 requestId 已有结论时，启动直接 succeeded，不再内联 process。"""
    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    processed: list[str] = []

    async def fake_ingest(**_kwargs: Any) -> str:
        return "evt-done"

    async def fake_process(event_id: str) -> str:
        processed.append(event_id)
        return "dispatched"

    async def fake_state(_event_id: str) -> dict[str, Any]:
        return {"status": "dispatched", "dispatch": {"summary": _agent_summary()}}

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=fake_process,
        event_state_loader=fake_state,
    )
    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
        force=False,
    )
    assert started["status"] == "succeeded"
    assert "存在历史退回记录" in started["review_content"]["AI总结"]  # 结论在 AI总结
    assert started["event_id"] == "evt-done"
    assert processed == []


@pytest.mark.asyncio
async def test_advance_stays_pending_while_worker_still_dispatching(
    detail_data: dict[str, Any],
):
    """worker 已抢占 claim 时，advance 不得立刻标 failed，应继续 pending 等轮询。"""
    store = ReviewRunStore()
    client = _FakeClient(detail_data)

    async def fake_ingest(**_kwargs: Any) -> str:
        return "evt-inflight"

    async def fake_process(_event_id: str) -> None:
        # 模拟 process_inbound_event claim lost
        return None

    async def fake_loader(_event_id: str) -> None:
        return None

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=fake_process,
        dispatch_loader=fake_loader,
        poll_attempts=2,
        poll_interval_s=0.01,
    )
    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    mid = await runner.advance_review_run(started["run_id"])
    assert mid["status"] == "pending"
    assert mid["review_content"] is None
    assert mid.get("error") is None


@pytest.mark.asyncio
async def test_production_advance_only_reads_dispatch_state(
    detail_data: dict[str, Any],
):
    """生产路径（默认 process）advance 只读 state，不内联跑 Agent。"""
    from app.services.approval import travel_events as te

    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    processed: list[str] = []

    async def fake_ingest(**_kwargs: Any) -> str:
        return "evt-busy"

    async def spy_process(event_id: str) -> str:
        processed.append(event_id)
        return "dispatched"

    async def fake_loader(_event_id: str) -> None:
        return None

    async def fake_state(_event_id: str) -> dict[str, Any]:
        return {"status": "dispatching", "dispatch": None}

    # 显式使用默认 process 身份 → _inline_process=False
    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=te.process_travel_review_event,
        dispatch_loader=fake_loader,
        event_state_loader=fake_state,
    )
    # 即使有人挂了 spy，生产判定也不该走 inline；这里验证默认路径不调注入 spy
    runner._event_process = spy_process  # type: ignore[method-assign]
    runner._inline_process = False

    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    mid = await runner.advance_review_run(started["run_id"])
    assert mid["status"] == "pending"
    assert processed == []


@pytest.mark.asyncio
async def test_production_advance_waits_read_only_when_still_queued(
    detail_data: dict[str, Any], monkeypatch
):
    """queued 态 advance 只读等待：不 kick、不补队、不改事件，留待后续轮询。"""
    from app.services.approval import travel_events as te

    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    enqueued: list[str] = []

    async def fake_ingest(**_kwargs: Any) -> str:
        return "evt-queued"

    async def spy_enqueue(event_id: str) -> None:
        enqueued.append(event_id)

    async def fake_state(_event_id: str) -> dict[str, Any]:
        return {"status": "queued", "dispatch": None}

    monkeypatch.setattr(
        "app.services.events.dispatch_queue.enqueue_event_dispatch", spy_enqueue
    )

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=te.process_travel_review_event,
        event_state_loader=fake_state,
    )
    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    mid = await runner.advance_review_run(started["run_id"])
    assert mid["status"] == "pending"
    assert mid.get("error") is None
    assert enqueued == []


@pytest.mark.asyncio
async def test_advance_succeeds_on_later_poll_after_pending(
    detail_data: dict[str, Any],
):
    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    loads = {"n": 0}

    async def fake_ingest(**_kwargs: Any) -> str:
        return "evt-later"

    async def fake_process(_event_id: str) -> None:
        return None

    async def fake_loader(_event_id: str) -> dict[str, Any] | None:
        loads["n"] += 1
        if loads["n"] < 2:
            return None
        return {"content": _agent_summary(comment="稍后出卡")}

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=fake_process,
        dispatch_loader=fake_loader,
        poll_attempts=3,
        poll_interval_s=0.01,
    )
    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    done = await runner.advance_review_run(started["run_id"])
    assert done["status"] == "succeeded"
    assert "稍后出卡" in done["review_content"]["AI总结"]
    assert loads["n"] >= 2


@pytest.mark.asyncio
async def test_advance_fails_without_agent_output_or_fallback(
    detail_data: dict[str, Any],
):
    store = ReviewRunStore()
    client = _FakeClient(detail_data)

    async def fake_ingest(**_kwargs: Any) -> str:
        return "evt-empty"

    async def fake_process(_event_id: str) -> str:
        return "failed"

    async def fake_loader(_event_id: str) -> dict[str, Any]:
        return {"summary": "不是合法 JSON", "error": "agent status=failed"}

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=fake_process,
        dispatch_loader=fake_loader,
    )
    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    done = await runner.advance_review_run(started["run_id"])
    # 无完整 Agent 卡 → 失败；事件中心不做 Rule 降级出卡
    assert done["status"] == "failed"
    assert done.get("review_content") is None
    assert client.calls == []


@pytest.mark.asyncio
async def test_advance_fails_when_agent_dispatch_empty(
    detail_data: dict[str, Any],
):
    store = ReviewRunStore()
    client = _FakeClient(detail_data)

    async def fake_ingest(**_kwargs: Any) -> str:
        return "evt-fallback"

    async def fake_process(_event_id: str) -> str:
        return "failed"

    async def fake_loader(_event_id: str) -> dict[str, Any]:
        return {}

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=fake_process,
        dispatch_loader=fake_loader,
    )

    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    done = await runner.advance_review_run(started["run_id"])
    assert done["status"] == "failed"
    assert done.get("review_content") is None
    assert client.calls == []


@pytest.mark.asyncio
async def test_start_does_not_prefetch_oa_detail_into_ingest(
    detail_data: dict[str, Any],
):
    """启动/试跑只入站 request_id；不得 call_detail_api 把表单塞进事件。"""
    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    ingested: list[dict[str, Any]] = []

    async def fake_ingest(*, request_id: str, detail: dict, run_id: str, **_kw: Any) -> str:
        ingested.append({"流程数字ID": request_id, "run_id": run_id, "detail": dict(detail)})
        return f"evt-{run_id}"

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=lambda _eid: _dispatch_ok(_eid),
        dispatch_loader=lambda _eid: _empty_dispatch(),
    )
    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
    )
    assert started["status"] == "pending"
    assert client.calls == []
    assert len(ingested) == 1
    detail = ingested[0]["detail"]
    assert detail.get("流程数字ID") == "2107180" or detail.get("requestid") == "2107180"
    assert "field_values" not in detail
    assert "合作伙伴大会" not in json.dumps(detail, ensure_ascii=False)


async def _empty_dispatch() -> dict[str, Any]:
    return {}


@pytest.mark.asyncio
async def test_trial_runs_ingest_on_start(detail_data: dict[str, Any]):
    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    ingest_calls: list[str] = []

    async def fake_ingest(*, request_id: str, detail: dict, run_id: str, user_id: int | None = None) -> str:
        ingest_calls.append(f"{request_id}:{run_id}:{user_id}")
        assert "field_values" not in detail
        return f"evt-{run_id}"

    async def noop_process(_eid: str) -> str:
        return "dispatched"

    async def noop_loader(_eid: str) -> dict[str, Any]:
        return {}

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=noop_process,
        dispatch_loader=noop_loader,
    )

    oidc = PortalOidcHeaders(authorization="Bearer x", authorization_mode="public")
    out = await runner.start_trial_runs(
        request_ids=["2107180"], oidc=oidc, user_id=7
    )
    assert out["count"] == 1
    row = out["runs"][0]
    assert row["request_id"] == "2107180"
    assert row["event_id"].startswith("evt-tr_")
    assert len(ingest_calls) == 1
    assert ingest_calls[0].startswith("2107180:tr_")
    assert ingest_calls[0].endswith(":7")
    assert client.calls == []


@pytest.mark.asyncio
async def test_trial_runs_hydrate_existing_card_without_waiting_advance(
    detail_data: dict[str, Any],
):
    """能力侧已有结论时，试跑启动即 succeeded（同一 requestId 不重跑）。"""
    store = ReviewRunStore()
    client = _FakeClient(detail_data)
    processed: list[str] = []

    async def fake_ingest(**kwargs: Any) -> str:
        return f"evt-{kwargs['run_id']}"

    async def fake_process(eid: str) -> str:
        processed.append(eid)
        return await _dispatch_ok(eid)

    async def fake_state(_eid: str) -> dict[str, Any]:
        return {"status": "dispatched", "dispatch": {"summary": _agent_summary()}}

    runner = ReviewRunner(
        store=store,
        client_factory=lambda: client,
        event_ingest=fake_ingest,
        event_process=fake_process,
        event_state_loader=fake_state,
    )
    oidc = PortalOidcHeaders(authorization="Bearer x", authorization_mode="public")

    out = await runner.start_trial_runs(request_ids=["2107180", "2107180"], oidc=oidc)
    assert len(out["runs"]) == 2
    for row in out["runs"]:
        assert row["status"] == "succeeded"
        assert row["run_id"]
    assert processed == []


async def _dispatch_ok(event_id: str) -> str:
    _ = event_id
    return "dispatched"


@pytest.mark.asyncio
async def test_start_ingests_through_real_session_with_user_id(
    detail_data: dict[str, Any], monkeypatch
):
    from app.services.approval import travel_events as te

    captured: dict[str, Any] = {}

    async def fake_ingest(
        session: Any,
        *,
        request_id: str,
        detail: dict[str, Any],
        run_id: str,
        owner_user_id: Any = None,
    ) -> str:
        captured["session"] = session
        captured["流程数字ID"] = request_id
        captured["run_id"] = run_id
        captured["owner"] = owner_user_id
        captured["detail"] = dict(detail)
        assert detail.get("流程数字ID") == "2107180" or detail.get("requestid") == "2107180"
        assert "field_values" not in detail
        return "evt-from-db"

    class _SessionCM:
        async def __aenter__(self) -> dict[str, bool]:
            return {"db": True}

        async def __aexit__(self, *_exc: Any) -> bool:
            return False

    monkeypatch.setattr(te, "ingest_travel_review_event", fake_ingest)
    monkeypatch.setattr("app.core.orm.AsyncSessionLocal", lambda: _SessionCM())

    runner = ReviewRunner(
        store=ReviewRunStore(),
        client_factory=lambda: _FakeClient(detail_data),
    )
    started = await runner.start_review_run(
        case_id="case_2107180",
        request_id="2107180",
        oidc=PortalOidcHeaders(authorization="Bearer x", authorization_mode="public"),
        user_id=7,
    )
    assert started["status"] == "pending"
    assert started["event_id"] == "evt-from-db"
    assert captured["session"] == {"db": True}
    assert captured["owner"] == 7
    assert captured["流程数字ID"] == "2107180"
    assert captured["run_id"] == started["run_id"]


def test_public_event_id_hides_evt_underscore_placeholder():
    """trial-runs / review/runs 对外 event_id 须为入站 UUID，不得泄漏 evt_ 占位。"""
    assert ReviewRunner._public_event_id(None) is None
    assert ReviewRunner._public_event_id("") is None
    assert ReviewRunner._public_event_id("evt_tr_abc") is None
    assert (
        ReviewRunner._public_event_id("1d891df9-2f87-410d-8bbb-7d7cab3f29a2")
        == "1d891df9-2f87-410d-8bbb-7d7cab3f29a2"
    )
    # 历史测试假 id 用 evt- 连字符，仍视为已入站键
    assert ReviewRunner._public_event_id("evt-tr_abc") == "evt-tr_abc"
    pub = ReviewRunner._public(
        {
            "run_id": "tr_x",
            "case_id": "c1",
            "流程数字ID": "1",
            "status": "pending",
            "review_content": None,
            "event_id": "evt_tr_x",
            "error": None,
        }
    )
    assert pub["event_id"] is None