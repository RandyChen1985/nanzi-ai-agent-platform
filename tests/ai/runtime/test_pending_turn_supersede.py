"""契约：用户发出新消息后，上一轮的挂起审批快照不得再被恢复。

背景：`context_step` 每轮开头会清理上一轮残留的挂起快照，现在清理靠会话级索引
SET 定位（见 `test_pending_store_clear_index.py`），索引本身是尽力而为的加速结构：

- 刚升级上线时，老快照本来就不在索引里；
- `register` 时 `SADD` 失败只打 warning，快照照样落盘；
- 索引键被淘汰/丢失。

这三种情况下 `SMEMBERS` 只会返回空集合而**不会报错**，兜底 SCAN 不触发。于是旧
快照仍在 TTL 内，恢复入口（只校验「存在 + 归属用户」）仍能把它恢复出来——用户点了
上一轮遗留的确认卡，就会带着几分钟前的上下文再跑一轮，甚至放行旧轮次里的工具调用。

正确性不能依赖清理是否成功，必须由恢复入口自己判定「这份快照是不是已经被新一轮
作废」：`begin_new_turn` 每轮推进一次会话级水位，`created_at` 早于水位的快照一律
作废。
"""
import json
import time

import pytest

from app.services.ai.runtime.agentscope.pending_store import (
    PendingAgentScopeSnapshot,
    PendingAgentScopeStore,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.no_infrastructure]


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.expires: dict[str, int] = {}

    async def set(self, key, value, ex=None):
        self.store[key] = value
        if ex is not None:
            self.expires[key] = ex
        return True

    async def get(self, key):
        return self.store.get(key)

    async def getdel(self, key):
        return self.store.pop(key, None)

    async def delete(self, *keys):
        removed = 0
        for key in keys:
            if self.store.pop(key, None) is not None:
                removed += 1
            if self.sets.pop(key, None) is not None:
                removed += 1
        return removed

    async def sadd(self, key, *members):
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(members)
        return len(bucket) - before

    async def srem(self, key, *members):
        bucket = self.sets.get(key)
        if not bucket:
            return 0
        removed = 0
        for member in members:
            if member in bucket:
                bucket.discard(member)
                removed += 1
        return removed

    async def smembers(self, key):
        return set(self.sets.get(key) or ())

    async def expire(self, key, ttl):
        self.expires[key] = ttl
        return True

    async def scan_iter(self, match=None, count=None):
        prefix = (match or "").replace("*", "")
        for key in list(self.store.keys()):
            if key.startswith(prefix):
                yield key


@pytest.fixture
def fake(monkeypatch):
    client = FakeRedis()

    async def _get_redis():
        return client

    monkeypatch.setattr("app.core.redis.get_redis", _get_redis)
    return client


def _snapshot(
    request_id: str,
    *,
    created_at: float | None = None,
    conversation_id: str = "c1",
    user_id: str = "u1",
):
    snapshot = PendingAgentScopeSnapshot(
        request_id=request_id,
        kind="permission",
        user_id=user_id,
        conversation_id=conversation_id,
        trace_id="trace-1",
        reply_id="reply-1",
        agent_name="GeneralAgent",
        tool_call={"id": "call_1", "name": "bash", "input": "{}"},
        agent_state={},
        stream_state={},
        runner_context={},
    )
    if created_at is not None:
        snapshot.created_at = created_at
    return snapshot


@pytest.mark.asyncio
async def test_new_turn_blocks_legacy_snapshot_missing_from_index(fake):
    """核心场景：索引里没有这份快照（升级残留 / 索引写失败），新一轮仍必须作废它。"""
    store = PendingAgentScopeStore()
    # 只有快照键，没有 pending_ids 索引成员：模拟索引缺失
    old = _snapshot("req-legacy", created_at=time.time() - 60)
    fake.store[f"conversation:u1:pending:{old.request_id}"] = json.dumps(
        {
            "request_id": old.request_id,
            "kind": "permission",
            "user_id": "u1",
            "conversation_id": "c1",
            "created_at": old.created_at,
        }
    )

    await store.begin_new_turn("u1", "c1")

    assert await store.pop("req-legacy", user_id="u1") is None, (
        "用户已发新消息，上一轮遗留的审批快照不得再被恢复"
    )


@pytest.mark.asyncio
async def test_peek_hides_superseded_snapshot(fake):
    """恢复入口先 peek 后 pop：peek 也必须看不到被作废的快照。"""
    store = PendingAgentScopeStore()
    old = _snapshot("req-legacy", created_at=time.time() - 60)
    await store.register(old)

    await store.begin_new_turn("u1", "c1")

    assert await store.peek("req-legacy", user_id="u1") is None


@pytest.mark.asyncio
async def test_snapshot_created_in_current_turn_is_resumable(fake):
    """同一轮内挂起的快照不得被自己的轮次水位误伤。"""
    store = PendingAgentScopeStore()
    await store.begin_new_turn("u1", "c1")

    await store.register(_snapshot("req-current"))

    assert await store.peek("req-current", user_id="u1") is not None
    assert await store.pop("req-current", user_id="u1") is not None


@pytest.mark.asyncio
async def test_missing_turn_mark_keeps_legacy_behaviour(fake):
    """没有轮次水位（老数据 / 该会话首次走新代码）时保持可恢复，不做无根据的拒绝。"""
    store = PendingAgentScopeStore()
    await store.register(_snapshot("req-legacy", created_at=time.time() - 300))

    assert await store.peek("req-legacy", user_id="u1") is not None


@pytest.mark.asyncio
async def test_begin_new_turn_marks_watermark_with_ttl(fake):
    """水位键要带 TTL，避免每个会话常驻一个永久键。"""
    store = PendingAgentScopeStore()

    await store.begin_new_turn("u1", "c1")

    mark_key = "conversation:u1:c1:turn_marked_at"
    assert mark_key in fake.store
    assert fake.expires.get(mark_key)


@pytest.mark.asyncio
async def test_registry_rejects_superseded_in_process_item(fake):
    """跨 worker：水位由别的进程推进，本进程内存里的旧句柄同样不能恢复。

    `pop_async`/`peek_async` 命中本进程 `_items` 时会直接返回内存对象、不落 store，
    若不在内存分支上过门禁，多 worker 部署下这条捷径就是绕过口。
    """
    from app.services.ai.runtime.agentscope.confirmations import (
        PendingAgentScopeConfirmation,
        PendingAgentScopeConfirmationRegistry,
    )
    from app.services.ai.runtime.agentscope.pending_store import (
        pending_agentscope_store,
    )

    stale = _snapshot("req-mem", created_at=time.time() - 60)
    # 另一个 worker 推高了水位（不动本进程内存）
    await pending_agentscope_store.begin_new_turn("u1", "c1")

    registry = PendingAgentScopeConfirmationRegistry()
    registry._items["req-mem"] = PendingAgentScopeConfirmation.from_snapshot(stale)

    assert await registry.peek_async("req-mem", user_id="u1") is None
    assert await registry.pop_async("req-mem", user_id="u1") is None


@pytest.mark.asyncio
async def test_registry_begin_new_turn_purges_in_process_items(fake):
    """本进程自己开新轮时，内存句柄要一并摘掉，不留同一轮的第二个恢复入口。"""
    from app.services.ai.runtime.agentscope.confirmations import (
        PendingAgentScopeConfirmation,
        PendingAgentScopeConfirmationRegistry,
    )

    registry = PendingAgentScopeConfirmationRegistry()
    registry._items["req-mem"] = PendingAgentScopeConfirmation.from_snapshot(
        _snapshot("req-mem")
    )

    await registry.begin_new_turn("u1", "c1")

    assert registry._items == {}
    assert "conversation:u1:c1:turn_marked_at" in fake.store
