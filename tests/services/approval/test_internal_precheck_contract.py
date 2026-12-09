"""内部预审纯函数契约：哈希、能力映射、对外状态。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.services.approval.internal_precheck import (
    CapabilityRoute,
    InternalPrecheckError,
    create_or_replay,
    get_by_request_key,
    payload_hash,
    precheck_public_payload,
    public_status,
    resolve_capability,
)

pytestmark = pytest.mark.no_infrastructure

_VALID_REQUEST_KEY = "a" * 64

_SAMPLE_BODY = {
    "capability_key": "travel_apply",
    "review_generation": 1,
    "owner_user_id": 42,
    "task_uuid": "550e8400-e29b-41d4-a716-446655440000",
    "source_ref": {
        "source_system": "picc",
        "request_id": "req-1",
        "source_task_key": "stk-abc",
        "workflow_id": 63,
        "node_id": None,
        "flow_id": None,
    },
    "request_key": _VALID_REQUEST_KEY,
}


def _body(**overrides):
    merged = dict(_SAMPLE_BODY)
    merged.update(overrides)
    return merged


class _ScalarResult:
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row


class FakeSession:
    def __init__(self, *, existing=None, integrity_on_flush: bool = False):
        self.existing = existing
        self.integrity_on_flush = integrity_on_flush
        self.added: list = []
        self.rollback_called = False

    async def execute(self, _stmt):
        return _ScalarResult(self.existing)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        if self.integrity_on_flush:
            raise IntegrityError("insert", {}, Exception())

    async def rollback(self):
        self.rollback_called = True


def test_payload_hash_stable_for_same_body():
    h1 = payload_hash(_SAMPLE_BODY)
    h2 = payload_hash(dict(_SAMPLE_BODY))
    assert h1 == h2
    assert len(h1) == 64


def test_payload_hash_changes_when_review_generation_changes():
    base = payload_hash(_SAMPLE_BODY)
    bumped = dict(_SAMPLE_BODY, review_generation=2)
    assert payload_hash(bumped) != base


def test_payload_hash_missing_source_ref_fields_are_null():
    body = {
        "capability_key": "travel_apply",
        "review_generation": 1,
        "owner_user_id": 1,
        "task_uuid": "t",
    }
    h = payload_hash(body)
    assert h == payload_hash(body)


def test_resolve_capability_travel_apply():
    route = resolve_capability("travel_apply", {})
    assert route == CapabilityRoute(
        source_key="approval-travel-review",
        event_type="approval.travel_review",
    )


def test_resolve_capability_travel_expense_requires_flow_id():
    with pytest.raises(InternalPrecheckError) as exc:
        resolve_capability("travel_expense", {})
    err = exc.value
    assert err.status_code == 422
    assert err.error_code == "capability_unsupported"

    with pytest.raises(InternalPrecheckError):
        resolve_capability("travel_expense", {"flow_id": ""})


def test_resolve_capability_travel_expense_ok():
    route = resolve_capability("travel_expense", {"flow_id": "KSCCL-1"})
    assert route == CapabilityRoute(
        source_key="approval-travel-expense-review",
        event_type="approval.travel_expense_review",
    )


@pytest.mark.parametrize("bad_key", ["", "manual", "unknown_cap", "  "])
def test_resolve_capability_rejects_unsupported(bad_key: str):
    with pytest.raises(InternalPrecheckError) as exc:
        resolve_capability(bad_key, {"flow_id": "x"})
    assert exc.value.error_code == "capability_unsupported"
    assert exc.value.status_code == 422


def test_public_status_queued_is_pending():
    assert public_status("queued", None) == "pending"
    assert public_status("received", None) == "pending"
    assert public_status("routed", None) == "pending"


def test_public_status_dispatching_stale_needs_review():
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
    old = now - timedelta(seconds=901)
    assert (
        public_status("dispatching", old, now=now, stale_after_s=900)
        == "needs_review"
    )


def test_public_status_dispatching_fresh_is_running():
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
    fresh = now - timedelta(seconds=100)
    assert public_status("dispatching", fresh, now=now) == "running"
    assert public_status("dispatching", None, now=now) == "running"


def test_public_status_dispatched_with_card():
    assert public_status("dispatched", None, has_card=True) == "succeeded"
    assert public_status("dispatched", None, has_card=False) == "failed"


def test_public_status_failed_and_unmatched():
    assert public_status("failed", None) == "failed"
    assert public_status("unmatched", None) == "failed"


def test_public_status_default_stale_threshold_shares_worker_config(monkeypatch):
    """阈值单一：public_status 默认僵死阈值与 worker 共用 EVENT_DISPATCH_STALE_S，不再写死 900。"""
    from app.services.events import dispatch_worker as dw

    monkeypatch.delenv("EVENT_DISPATCH_STALE_S", raising=False)
    assert dw._dispatch_stale_after_s() == 900
    now = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
    assert (
        public_status("dispatching", now - timedelta(seconds=901), now=now)
        == "needs_review"
    )
    assert public_status("dispatching", now - timedelta(seconds=899), now=now) == "running"

    monkeypatch.setenv("EVENT_DISPATCH_STALE_S", "300")
    assert dw._dispatch_stale_after_s() == 300
    assert (
        public_status("dispatching", now - timedelta(seconds=301), now=now)
        == "needs_review"
    )
    assert public_status("dispatching", now - timedelta(seconds=299), now=now) == "running"
    # 显式传参仍优先（worker 回收的 stale_after_s 覆盖同理）
    assert (
        public_status(
            "dispatching", now - timedelta(seconds=301), now=now, stale_after_s=900
        )
        == "running"
    )


@pytest.mark.asyncio
async def test_create_or_replay_rejects_invalid_owner(monkeypatch):
    session = FakeSession()
    enqueue = AsyncMock()
    fake_ingest = AsyncMock()
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event", fake_ingest, raising=False
    )

    async def load_user(_uid: int):
        return None

    with pytest.raises(InternalPrecheckError) as exc:
        await create_or_replay(
            session,  # type: ignore[arg-type]
            producer_user_id=1,
            body=_body(),
            load_user=load_user,
            load_primary_route_id=AsyncMock(return_value="route-1"),
            enqueue=enqueue,
        )
    assert exc.value.error_code == "owner_invalid"
    enqueue.assert_not_awaited()
    fake_ingest.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_or_replay_same_key_same_hash_replays_without_enqueue(monkeypatch):
    digest = payload_hash(_body())
    existing = SimpleNamespace(
        id="evt-existing",
        request_payload_hash=digest,
    )
    session = FakeSession(existing=existing)
    enqueue = AsyncMock()
    fake_ingest = AsyncMock()
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event", fake_ingest, raising=False
    )

    async def load_user(_uid: int):
        return SimpleNamespace(status=1)

    out = await create_or_replay(
        session,  # type: ignore[arg-type]
        producer_user_id=9,
        body=_body(),
        load_user=load_user,
        load_primary_route_id=AsyncMock(return_value="route-1"),
        enqueue=enqueue,
    )
    assert out is existing
    enqueue.assert_not_awaited()
    fake_ingest.assert_not_awaited()
    assert not session.added


@pytest.mark.asyncio
async def test_create_or_replay_same_key_different_hash_conflicts(monkeypatch):
    existing = SimpleNamespace(
        id="evt-existing",
        request_payload_hash="dead" * 16,
    )
    session = FakeSession(existing=existing)
    enqueue = AsyncMock()
    fake_ingest = AsyncMock()
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event", fake_ingest, raising=False
    )

    async def load_user(_uid: int):
        return SimpleNamespace(status=1)

    with pytest.raises(InternalPrecheckError) as exc:
        await create_or_replay(
            session,  # type: ignore[arg-type]
            producer_user_id=9,
            body=_body(),
            load_user=load_user,
            load_primary_route_id=AsyncMock(return_value="route-1"),
            enqueue=enqueue,
        )
    assert exc.value.status_code == 409
    assert exc.value.error_code == "payload_conflict"
    enqueue.assert_not_awaited()
    fake_ingest.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_or_replay_new_event_delegates_to_ingest_event(monkeypatch):
    """建行 + 入队收敛到 ingest_event（唯一写入器），extra 透传预审列。"""
    digest = payload_hash(_body())
    created = SimpleNamespace(id="evt-new", request_payload_hash=digest)
    session = FakeSession(existing=None)
    enqueue = AsyncMock()
    fake_ingest = AsyncMock(return_value=(created, True))
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event", fake_ingest, raising=False
    )

    async def load_user(_uid: int):
        return SimpleNamespace(status=1)

    event = await create_or_replay(
        session,  # type: ignore[arg-type]
        producer_user_id=3,
        body=_body(),
        load_user=load_user,
        load_primary_route_id=AsyncMock(return_value="route-1"),
        enqueue=enqueue,
    )
    assert event is created
    # 入队已由 ingest_event 承担；本函数不再自建行
    enqueue.assert_not_awaited()
    assert not session.added
    fake_ingest.assert_awaited_once()
    args = fake_ingest.await_args.args
    assert args == (session,)
    kwargs = fake_ingest.await_args.kwargs
    assert kwargs["source_key"] == "approval-travel-review"
    assert kwargs["external_id"] == _VALID_REQUEST_KEY
    assert kwargs["event_type"] == "approval.travel_review"
    assert kwargs["request_key"] == _VALID_REQUEST_KEY
    detail = json.loads(kwargs["detail"])
    assert detail["capability_key"] == "travel_apply"
    assert detail["review_generation"] == 1
    assert detail["task_uuid"] == _SAMPLE_BODY["task_uuid"]
    assert detail["source_ref"]["source_task_key"] == "stk-abc"
    extra = kwargs["extra"]
    assert extra["producer_user_id"] == 3
    assert extra["executor_user_id"] == 42
    assert extra["task_uuid"] == _SAMPLE_BODY["task_uuid"]
    assert extra["source_task_key"] == "stk-abc"
    assert extra["request_payload_hash"] == digest
    assert extra["review_generation"] == 1


@pytest.mark.asyncio
async def test_create_or_replay_ingest_duplicate_same_hash_replays(monkeypatch):
    """request_key 预检未命中、ingest 幂等命中同参 → 重放返回同一行。"""
    digest = payload_hash(_body())
    winner = SimpleNamespace(id="evt-winner", request_payload_hash=digest)
    session = FakeSession(existing=None)
    enqueue = AsyncMock()
    fake_ingest = AsyncMock(return_value=(winner, False))
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event", fake_ingest, raising=False
    )

    async def load_user(_uid: int):
        return SimpleNamespace(status=1)

    out = await create_or_replay(
        session,  # type: ignore[arg-type]
        producer_user_id=3,
        body=_body(),
        load_user=load_user,
        load_primary_route_id=AsyncMock(return_value="route-1"),
        enqueue=enqueue,
    )
    assert out is winner
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_or_replay_ingest_duplicate_conflict_409(monkeypatch):
    """同 request_key 但业务参数不一致（含 ingest 幂等撞车）→ 409 payload_conflict。"""
    winner = SimpleNamespace(id="evt-winner", request_payload_hash="beef" * 16)
    session = FakeSession(existing=None)
    enqueue = AsyncMock()
    fake_ingest = AsyncMock(return_value=(winner, False))
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event", fake_ingest, raising=False
    )

    async def load_user(_uid: int):
        return SimpleNamespace(status=1)

    with pytest.raises(InternalPrecheckError) as exc:
        await create_or_replay(
            session,  # type: ignore[arg-type]
            producer_user_id=3,
            body=_body(),
            load_user=load_user,
            load_primary_route_id=AsyncMock(return_value="route-1"),
            enqueue=enqueue,
        )
    assert exc.value.status_code == 409
    assert exc.value.error_code == "payload_conflict"
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_by_request_key_not_found():
    session = FakeSession(existing=None)
    with pytest.raises(InternalPrecheckError) as exc:
        await get_by_request_key(
            session,  # type: ignore[arg-type]
            producer_user_id=1,
            request_key=_VALID_REQUEST_KEY,
        )
    assert exc.value.status_code == 404
    assert exc.value.error_code == "not_found"


def _complete_card_text() -> str:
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
                "行程完整，可以出差。\n"
                "\n"
                "**【建议】**\n"
                "同意。"
            ),
            "溯源": {"流程数字ID": "1", "单据编号": "KSCCL20260001", "工作流ID": "63"},
        },
        ensure_ascii=False,
    )


def test_dispatched_complete_card_is_succeeded():
    event = SimpleNamespace(
        status="dispatched",
        updated_at=datetime.now(UTC),
        dispatch={"summary": f"```json\n{_complete_card_text()}\n```"},
        task_uuid="550e8400-e29b-41d4-a716-446655440000",
        executor_user_id=42,
        request_key=_VALID_REQUEST_KEY,
        review_generation=1,
        source_task_key="task-1",
        id="956a2497-9376-4c6d-9195-ae1bdd44f107",
    )
    payload = precheck_public_payload(event)
    assert payload["status"] == "succeeded"
    assert payload["run_id"] == payload["event_id"]
    # review_content 为透传结论卡：两键卡原样透出（以 skill 契约为准）
    assert "行程完整" in payload["review_content"]["AI总结"]  # 结论在 AI总结
    assert payload["review_content"]["溯源"]["流程数字ID"] == "1"
    assert "【结论】" in payload["review_content"]["AI总结"]


def test_dispatched_without_complete_card_is_failed():
    event = SimpleNamespace(
        status="dispatched",
        updated_at=datetime.now(UTC),
        dispatch={"summary": "我觉得可以批"},
        task_uuid="550e8400-e29b-41d4-a716-446655440000",
        executor_user_id=42,
        request_key=_VALID_REQUEST_KEY,
        review_generation=1,
        source_task_key=None,
        id="956a2497-9376-4c6d-9195-ae1bdd44f107",
    )
    payload = precheck_public_payload(event)
    assert payload["status"] == "failed"
    assert payload["review_content"] is None