"""契约：每轮对话开头的挂起快照清理不得扫全库 keyspace。

`context_step` 每轮普通对话都会调 `clear_conversation`。旧实现用
`SCAN MATCH conversation:{uid}:pending:*` 全库遍历，且没传 `count`（服务端默认 10），
于是单次空扫要 `keyspace / 10` 次串行往返：二十万键下 redis-py 实测 3.07s
（本机环回、RTT 0.09ms 的乐观下界；线上容器网络下只会更慢），这段延迟直接压在
本轮首 token 之前。

现在的约定：
1. `register` 时在会话级索引 SET 里登记 request_id；
2. `clear_conversation` 只 `SMEMBERS` + `DEL`，往返次数与 keyspace 无关；
3. `pop` 消费掉快照后同步摘除索引成员；
4. 索引自身不可用（Redis 异常 / 索引键丢失）时降级为 SCAN 兜底，且必须带
   有界的 `count`，不能退回默认 10 的逐趟全库爬。
"""
import pytest

from app.services.ai.runtime.agentscope.pending_store import (
    PENDING_CONFIRMATION_TTL_SECONDS,
    PendingAgentScopeSnapshot,
    PendingAgentScopeStore,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.no_infrastructure]


class FakeRedis:
    """只实现 pending_store 用到的命令，并记录 SCAN 调用次数。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.expires: dict[str, int] = {}
        self.scan_calls: list[tuple[str | None, int | None]] = []
        self.smembers_error: Exception | None = None
        self.sadd_error: Exception | None = None
        #: smembers 返回后立刻执行（用来模拟「读到成员之后、删除之前」的并发写入）
        self.after_smembers: object | None = None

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
        if self.sadd_error is not None:
            raise self.sadd_error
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
        if self.smembers_error is not None:
            raise self.smembers_error
        members = set(self.sets.get(key) or ())
        hook = self.after_smembers
        if hook is not None:
            await hook(key)
        return members

    async def expire(self, key, ttl):
        self.expires[key] = ttl
        return True

    async def scan_iter(self, match=None, count=None):
        self.scan_calls.append((match, count))
        prefix = (match or "").replace("*", "")
        for key in list(self.store.keys()):
            if key.startswith(prefix):
                yield key


def _snapshot(request_id: str, *, user_id: str = "u1", conversation_id: str | None = "c1"):
    return PendingAgentScopeSnapshot(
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


@pytest.fixture
def fake(monkeypatch):
    client = FakeRedis()

    async def _get_redis():
        return client

    monkeypatch.setattr("app.core.redis.get_redis", _get_redis)
    return client


@pytest.mark.asyncio
async def test_clear_conversation_does_not_scan_keyspace(fake):
    """清理只按会话索引删除，不发起全库 SCAN，也不误删其它会话。"""
    store = PendingAgentScopeStore()
    await store.register(_snapshot("req-c1"))
    await store.register(_snapshot("req-c2", conversation_id="c2"))

    await store.clear_conversation("u1", "c1")

    assert fake.scan_calls == [], "清理挂起快照不应再扫全库 keyspace"
    assert "conversation:u1:pending:req-c1" not in fake.store
    assert "conversation:u1:pending:req-c2" in fake.store


@pytest.mark.asyncio
async def test_register_indexes_request_id_with_snapshot_ttl(fake):
    """索引成员随快照一起登记，且过期时间与快照一致。"""
    store = PendingAgentScopeStore()
    await store.register(_snapshot("req-c1"))

    index_key = "conversation:u1:c1:pending_ids"
    assert fake.sets.get(index_key) == {"req-c1"}
    assert fake.expires.get(index_key) == PENDING_CONFIRMATION_TTL_SECONDS


@pytest.mark.asyncio
async def test_pop_removes_index_member(fake):
    """快照被消费后索引成员同步摘除，避免索引无限增长。"""
    store = PendingAgentScopeStore()
    await store.register(_snapshot("req-c1"))

    consumed = await store.pop("req-c1", user_id="u1")

    assert consumed is not None
    assert fake.sets.get("conversation:u1:c1:pending_ids") == set()


@pytest.mark.asyncio
async def test_clear_conversation_falls_back_to_bounded_scan(fake):
    """索引不可用时降级为 SCAN 兜底，但必须带 count，不能退回默认 10。"""
    store = PendingAgentScopeStore()
    fake.store["conversation:u1:pending:legacy-1"] = (
        '{"request_id": "legacy-1", "conversation_id": "c1", "user_id": "u1"}'
    )
    fake.store["conversation:u1:pending:legacy-2"] = (
        '{"request_id": "legacy-2", "conversation_id": "c9", "user_id": "u1"}'
    )
    fake.smembers_error = RuntimeError("redis index unavailable")

    await store.clear_conversation("u1", "c1")

    assert fake.scan_calls, "索引不可用时应走 SCAN 兜底"
    assert all(count and count >= 500 for _match, count in fake.scan_calls), (
        "兜底 SCAN 必须带足够大的 count，否则又会变成上万次往返"
    )
    assert "conversation:u1:pending:legacy-1" not in fake.store
    assert "conversation:u1:pending:legacy-2" in fake.store


@pytest.mark.asyncio
async def test_index_write_failure_keeps_snapshot_single_copy(fake):
    """索引只是加速结构：写失败不得让快照在 Redis 与内存兜底里各留一份。"""
    store = PendingAgentScopeStore()
    fake.sadd_error = RuntimeError("index write boom")

    await store.register(_snapshot("req-c1"))

    assert "conversation:u1:pending:req-c1" in fake.store, "快照本身必须已落盘"
    assert store._memory_fallback == {}, "索引写失败不应触发内存兜底，否则会出现双份快照"
    assert await store.pop("req-c1", user_id="u1") is not None


@pytest.mark.asyncio
async def test_clear_conversation_keeps_concurrently_added_index_member(fake):
    """清理期间新登记的挂起快照不能被「删索引键」一起带走。

    `SMEMBERS` 与 `DEL` 之间若有同会话的新快照 `SADD` 进来，直接 DEL 索引键会把它
    的成员删掉，那条快照就永久失去索引（清理不到了）。
    """
    store = PendingAgentScopeStore()
    await store.register(_snapshot("req-old"))

    async def _add_new_member(key):
        fake.sets.setdefault(key, set()).add("req-new")
        fake.store["conversation:u1:pending:req-new"] = "{}"

    fake.after_smembers = _add_new_member

    await store.clear_conversation("u1", "c1")

    index_key = "conversation:u1:c1:pending_ids"
    assert fake.sets.get(index_key) == {"req-new"}, "并发写入的成员不该被清理带走"
    assert "conversation:u1:pending:req-old" not in fake.store
