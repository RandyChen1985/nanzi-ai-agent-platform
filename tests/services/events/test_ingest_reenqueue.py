"""统一幂等语义（唯一写入器 ``ingest_event``）：同键命中 = 纯幂等。

- 不新建、不重跑终态（dispatched/failed/awaiting/unmatched/dispatching 一律不动）；
- 仅已有行是 queued/received 且其 id 不在 Redis 队列里时补一次入队（LPUSH）；
- 想重跑 = 调用方换 run_id 走新 external_id（复合键）。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.schemas.event_ingress import IngestResult
from app.services.events import ingest_service as ing

pytestmark = pytest.mark.no_infrastructure

_ALLOW_ALL_IP_POLICY = [{"pattern": "0.0.0.0", "action": "allow"}]
_CLIENT_IP = "127.0.0.1"


def _source() -> SimpleNamespace:
    return SimpleNamespace(
        source_key="erp",
        enabled=True,
        secret_ref="plaintext:secret",
        verify_header="x-signature",
        verify_prefix="",
        mapping_spec={
            "external_id": "data.id",
            "type_template": "order.{data.kind}",
        },
        ip_policy_json=_ALLOW_ALL_IP_POLICY,
    )


def _session() -> MagicMock:
    session = MagicMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


def _existing(
    event_id: str, external_id: str, status: str, *, dispatch=None
) -> SimpleNamespace:
    return SimpleNamespace(
        id=event_id,
        source_key="erp",
        external_id=external_id,
        status=status,
        route_hits=["route-a"],
        dispatch=dispatch,
    )


def _patch_inbound(monkeypatch) -> list:
    holder: list = []

    class FakeInbound:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            holder.append(self)

    monkeypatch.setattr(ing, "InboundEvent", FakeInbound)
    return holder


def _patch_webhook_prereqs(monkeypatch) -> None:
    monkeypatch.setattr(
        ing, "_load_enabled_source", AsyncMock(return_value=_source())
    )
    monkeypatch.setattr(ing, "get_secret", AsyncMock(return_value="secret"))
    monkeypatch.setattr(ing, "verify_hmac_sha256", MagicMock())


# ---------------------------------------------------------------------------
# ingest_event：新建
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_event_new_routed_commits_then_enqueues(monkeypatch):
    """新建命中路由：先落库（queued）再入队，返回 (event, created=True)。"""
    session = _session()
    order: list[str] = []

    async def _commit() -> None:
        order.append("commit")

    async def _enqueue(_event_id: str) -> None:
        order.append("enqueue")

    session.commit = AsyncMock(side_effect=_commit)
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        ing,
        "_match_routes",
        AsyncMock(return_value=[SimpleNamespace(id="route-a")]),
    )
    monkeypatch.setattr(ing, "enqueue_event_dispatch", AsyncMock(side_effect=_enqueue))

    event, created = await ing.ingest_event(
        session,
        source_key="erp",
        external_id="ord-1",
        event_type="order.paid",
        summary="s",
    )
    assert created is True
    assert event.status == "queued"
    assert event.route_hits == ["route-a"]
    assert event.summary == "s"
    session.add.assert_called_once()
    assert order == ["commit", "enqueue"]


@pytest.mark.asyncio
async def test_ingest_event_new_unmatched_no_enqueue(monkeypatch):
    """新建无路由：status=unmatched，落库但不入队。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[]))
    enqueue = AsyncMock()
    monkeypatch.setattr(ing, "enqueue_event_dispatch", enqueue)

    event, created = await ing.ingest_event(
        session,
        source_key="erp",
        external_id="ord-2",
        event_type="order.unknown",
    )
    assert created is True
    assert event.status == "unmatched"
    assert event.route_hits == []
    enqueue.assert_not_awaited()
    session.commit.assert_awaited_once()  # unmatched 也由写入器落库


@pytest.mark.asyncio
async def test_ingest_event_enqueue_failure_keeps_queued(monkeypatch):
    """入队失败：status 留 queued 作兜底、不改；行已提交可被补队愈。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        ing,
        "_match_routes",
        AsyncMock(return_value=[SimpleNamespace(id="route-a")]),
    )
    monkeypatch.setattr(
        ing,
        "enqueue_event_dispatch",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )

    event, created = await ing.ingest_event(
        session,
        source_key="erp",
        external_id="ord-3",
        event_type="order.paid",
    )
    assert created is True
    assert event.status == "queued"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_ingest_event_extra_passthrough(monkeypatch):
    """extra 透传给 InboundEvent 的其它列。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        ing, "_load_existing_event_by_request", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[]))

    event, created = await ing.ingest_event(
        session,
        source_key="erp",
        external_id="ord-4",
        event_type="expense.review",
        request_key="rk-9",
        extra={
            "producer_user_id": 7,
            "executor_user_id": 8,
            "task_uuid": "t-1",
            "source_task_key": "sk-1",
            "request_payload_hash": "abc",
            "review_generation": 2,
        },
    )
    assert created is True
    assert event.producer_user_id == 7
    assert event.executor_user_id == 8
    assert event.task_uuid == "t-1"
    assert event.source_task_key == "sk-1"
    assert event.request_payload_hash == "abc"
    assert event.review_generation == 2
    assert event.request_key == "rk-9"


@pytest.mark.asyncio
async def test_ingest_event_extra_unknown_key_raises(monkeypatch):
    """extra 只允许 InboundEvent 已有列名，未知键报 ValueError 且不落库。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=None)
    )

    with pytest.raises(ValueError, match="unknown InboundEvent columns: nope"):
        await ing.ingest_event(
            session,
            source_key="erp",
            external_id="ord-5",
            event_type="order.paid",
            extra={"nope": 1},
        )
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_ingest_event_extra_route_hits_skips_matching(monkeypatch):
    """extra 预置 route_hits 时以 extra 为准，不再匹配路由。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=None)
    )
    match = AsyncMock(side_effect=AssertionError("must not match routes"))
    monkeypatch.setattr(ing, "_match_routes", match)
    enqueue = AsyncMock()
    monkeypatch.setattr(ing, "enqueue_event_dispatch", enqueue)

    event, created = await ing.ingest_event(
        session,
        source_key="erp",
        external_id="ord-6",
        event_type="order.paid",
        extra={"route_hits": ["route-x"]},
    )
    assert created is True
    assert event.route_hits == ["route-x"]
    assert event.status == "queued"
    enqueue.assert_awaited_once_with(event.id)
    match.assert_not_awaited()


@pytest.mark.asyncio
async def test_ingest_event_tail_external_id_gets_uuid_suffix(monkeypatch):
    """external_id 尾段（run_id）为空：补 uuid4 后缀，同单号每次投递都是新事件。"""
    session = _session()
    rows = _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[]))

    event, created = await ing.ingest_event(
        session,
        source_key="erp",
        external_id="expense:1:",
        event_type="expense.review",
    )
    assert created is True
    assert event.external_id.startswith("expense:1:")
    assert event.external_id != "expense:1:"
    assert not event.external_id.endswith(":")
    assert rows[0].external_id == event.external_id


# ingest_event：每请求一条（同键不拦截，external_id 消歧后新建）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_same_external_id_disambiguates_and_creates(monkeypatch):
    """同键重复推送不再拦截：external_id 消歧为 …#2 后新建，每请求一条。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing,
        "_load_existing_event",
        AsyncMock(side_effect=[_existing("evt-old", "ord-1", "dispatched"), None]),
    )
    monkeypatch.setattr(
        ing, "_match_routes", AsyncMock(return_value=[SimpleNamespace(id="route-a")])
    )
    enqueue = AsyncMock()
    monkeypatch.setattr(ing, "enqueue_event_dispatch", enqueue)

    event, created = await ing.ingest_event(
        session, source_key="erp", external_id="ord-1", event_type="order.paid"
    )
    assert created is True
    assert event.external_id == "ord-1#2"
    assert event.status == "queued"
    session.add.assert_called_once()
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_disambiguation_skips_taken_suffixes(monkeypatch):
    """#2 已被占用时递进到 #3（消歧只认库内唯一约束）。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing,
        "_load_existing_event",
        AsyncMock(
            side_effect=[
                _existing("evt-1", "ord-1", "dispatched"),
                _existing("evt-2", "ord-1#2", "dispatched"),
                None,
            ]
        ),
    )
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[]))
    monkeypatch.setattr(ing, "enqueue_event_dispatch", AsyncMock())

    event, created = await ing.ingest_event(
        session, source_key="erp", external_id="ord-1", event_type="order.paid"
    )
    assert created is True
    assert event.external_id == "ord-1#3"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", ["dispatched", "failed", "awaiting", "unmatched", "dispatching"]
)
async def test_terminal_or_running_hit_still_creates_new(monkeypatch, status):
    """终态/进行中同键也新建（每请求一条，不再「不重跑」拦截）。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(
        ing,
        "_load_existing_event",
        AsyncMock(side_effect=[_existing("evt-t", "ord-1", status), None]),
    )
    monkeypatch.setattr(
        ing, "_match_routes", AsyncMock(return_value=[SimpleNamespace(id="route-a")])
    )
    monkeypatch.setattr(ing, "enqueue_event_dispatch", AsyncMock())

    event, created = await ing.ingest_event(
        session, source_key="erp", external_id="ord-1", event_type="order.paid"
    )
    assert created is True
    assert event.external_id == "ord-1#2"


@pytest.mark.asyncio
async def test_request_key_no_longer_idempotent(monkeypatch):
    """request_key 同键不再拦截：每请求一条（request_key 查重已移除）。"""
    session = _session()
    _patch_inbound(monkeypatch)
    monkeypatch.setattr(ing, "_load_existing_event", AsyncMock(return_value=None))
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[]))
    monkeypatch.setattr(ing, "enqueue_event_dispatch", AsyncMock())

    event, created = await ing.ingest_event(
        session,
        source_key="erp",
        external_id="ord-1",
        event_type="order.paid",
        request_key="req-1",
    )
    assert created is True
    assert event.request_key == "req-1"
    session.add.assert_called_once()


@pytest.mark.asyncio
async def test_integrity_error_race_disambiguates_and_retries(monkeypatch):
    """并发竞态撞唯一键：消歧后重试落库（不再回落旧事件）。"""
    session = _session()
    _patch_inbound(monkeypatch)
    # 主查 None → flush 撞键 → 消歧查 #2 为 None → 重试 flush 成功
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(side_effect=[None, None])
    )
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[]))
    monkeypatch.setattr(ing, "enqueue_event_dispatch", AsyncMock())
    session.flush = AsyncMock(
        side_effect=[IntegrityError("INSERT", {}, Exception("dup")), None]
    )

    event, created = await ing.ingest_event(
        session, source_key="erp", external_id="ord-1", event_type="order.paid"
    )
    assert created is True
    assert event.external_id == "ord-1#2"
    assert session.add.call_count == 2


@pytest.mark.asyncio
async def test_webhook_same_key_creates_new_event(monkeypatch):
    """webhook 同键重推：duplicate=False，新事件照常入队（每请求一条）。"""
    existing = _existing("evt-done", "ord-2", "dispatched", dispatch={"output": "old"})
    session = _session()
    enqueue = AsyncMock()
    _patch_webhook_prereqs(monkeypatch)
    monkeypatch.setattr(
        ing, "_match_routes", AsyncMock(return_value=[SimpleNamespace(id="route-a")])
    )
    monkeypatch.setattr(ing, "enqueue_event_dispatch", enqueue)
    monkeypatch.setattr(
        ing,
        "_load_existing_event",
        AsyncMock(side_effect=[existing, None]),
    )

    body = b'{"data":{"id":"ord-2","kind":"paid"}}'
    result = await ing.ingest_webhook(
        session,
        "erp",
        body,
        {"x-signature": "unused"},
        client_ip=_CLIENT_IP,
    )
    assert isinstance(result, IngestResult)
    assert result.duplicate is False
    assert result.queued is True
    assert result.event_id != "evt-done"
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_enqueue_failure_after_commit_leaves_queued(monkeypatch):
    """If Redis enqueue fails after DB commit, status stays queued for later heal."""
    source = _source()
    route = SimpleNamespace(id="route-a")

    rows = _patch_inbound(monkeypatch)
    session = _session()
    monkeypatch.setattr(ing, "_load_enabled_source", AsyncMock(return_value=source))
    monkeypatch.setattr(ing, "get_secret", AsyncMock(return_value="secret"))
    monkeypatch.setattr(ing, "verify_hmac_sha256", MagicMock())
    monkeypatch.setattr(ing, "_load_existing_event", AsyncMock(return_value=None))
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[route]))
    monkeypatch.setattr(
        ing,
        "enqueue_event_dispatch",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )

    body = b'{"data":{"id":"ord-new","kind":"paid"}}'
    result = await ing.ingest_webhook(
        session,
        "erp",
        body,
        {"x-signature": "unused"},
        client_ip=_CLIENT_IP,
    )

    # queued=事件处于排队派发态（status=queued）；本次 LPUSH 失败，留 queued
    # 作兜底，下次同键投递的幂等补队或回收任务会再入队。
    assert result.queued is True
    assert result.duplicate is False
    assert result.event_id
    assert rows[0].status == "queued"
    session.commit.assert_awaited()
