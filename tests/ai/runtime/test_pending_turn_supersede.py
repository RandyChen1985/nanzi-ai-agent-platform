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
        #: 全局 SET 失败（模拟 Redis 整体抖动）
        self.set_error: Exception | None = None
        #: 只让这些键的 SET 失败（模拟「水位写进去了/没写进去」的定点故障）
        self.fail_set_keys: set[str] = set()
        self.expire_error: Exception | None = None
        self.getdel_error: Exception | None = None
        #: 模拟 Redis 服务端时钟；None 表示不提供（实现应回落到应用侧时钟）
        self.server_seconds: float | None = None

    async def set(self, key, value, ex=None):
        if self.set_error is not None:
            raise self.set_error
        if key in self.fail_set_keys:
            raise RuntimeError(f"simulated SET failure for {key}")
        self.store[key] = value
        if ex is not None:
            self.expires[key] = ex
        return True

    async def get(self, key):
        return self.store.get(key)

    async def getdel(self, key):
        if self.getdel_error is not None:
            raise self.getdel_error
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

    async def time(self):
        if self.server_seconds is None:
            raise RuntimeError("server time not configured")
        seconds = int(self.server_seconds)
        microseconds = int(round((self.server_seconds - seconds) * 1_000_000))
        return (seconds, microseconds)

    async def expire(self, key, ttl):
        if self.expire_error is not None:
            raise self.expire_error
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


# ---------------------------------------------------------------------------
# 以下是 review 追加的契约（对应 4 处真实缺陷）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_parent_new_turn_supersedes_subagent_pending(fake):
    """委派子智能体的挂起卡：父会话开新一轮后同样必须作废。

    子代理跑在 `child_session_{run_id}` 上、执行链不过 PipelineRunner，所以它
    永远不会推进自己的水位；它的卡一旦被误恢复，走 `_handoff_subagent_permission`
    会给**父会话**写会话级工具授权。因此父会话水位必须能判掉子会话的旧卡。
    """
    store = PendingAgentScopeStore()
    child = _snapshot("req-child", conversation_id="child_session_abc", created_at=time.time() - 60)
    child.delegation = {
        "parent_conversation_id": "c1",
        "run_id": "subrun_1",
        "agent_name": "DataAgent",
        "depth": 1,
    }
    await store.register(child)

    await store.begin_new_turn("u1", "c1")

    assert await store.peek("req-child", user_id="u1") is None
    assert await store.pop("req-child", user_id="u1") is None


@pytest.mark.asyncio
async def test_subagent_pending_alive_while_parent_turn_is_live(fake):
    """父会话水位早于子卡的创建时间（正在这一轮里等用户点）：不得误伤。"""
    store = PendingAgentScopeStore()
    await store.begin_new_turn("u1", "c1")

    child = _snapshot("req-child", conversation_id="child_session_abc")
    child.delegation = {"parent_conversation_id": "c1", "run_id": "subrun_1"}
    await store.register(child)

    assert await store.peek("req-child", user_id="u1") is not None


@pytest.mark.asyncio
async def test_pop_keeps_snapshot_when_turn_mark_lookup_raises(fake):
    """GETDEL 之后的水位判定即使抛异常，也不得让确认结果凭空消失。

    `_turn_mark_key` 内部走 `require_user_id`，对 `user_id=None`（滚动升级窗口里
    旧版本写入、缺 user_id 字段的载荷）会抛 MissingUserIdentityError。若让它冒出
    外层的宽 except，快照已被删除却返回 None —— 用户点确认只会看到「已过期」。
    """
    store = PendingAgentScopeStore()
    fake.store["conversation:u1:pending:req-noid"] = json.dumps(
        {
            "request_id": "req-noid",
            "kind": "permission",
            "user_id": None,
            "conversation_id": "c1",
            "created_at": time.time(),
        }
    )

    assert await store.pop("req-noid", user_id="u1") is not None


@pytest.mark.asyncio
async def test_memory_fallback_snapshot_respects_turn_mark(fake):
    """register 期间 Redis 抖动落到内存兜底的卡，同样受水位管辖（跨 worker 场景）。

    同进程的 `begin_new_turn` 会把内存兜底一并清掉，所以只能用两个 store 实例模拟
    多 worker：worker B 推进水位，worker A 的内存兜底没人清，必须靠门禁兜住。
    """
    worker_a = PendingAgentScopeStore()
    fake.set_error = RuntimeError("redis unstable")
    await worker_a.register(_snapshot("req-mem", created_at=time.time() - 60))
    fake.set_error = None
    assert worker_a._memory_fallback, "前提：快照应落在内存兜底表里"

    worker_b = PendingAgentScopeStore()
    await worker_b.begin_new_turn("u1", "c1")

    assert await worker_a.peek("req-mem", user_id="u1") is None
    assert await worker_a.pop("req-mem", user_id="u1") is None


@pytest.mark.asyncio
async def test_turn_mark_write_failure_falls_back_to_scan_cleanup(fake):
    """水位写不进去时，这一轮既没有门禁也没有索引 → 必须降级 SCAN 把残留清掉。"""
    store = PendingAgentScopeStore()
    fake.store["conversation:u1:pending:stale"] = json.dumps(
        {
            "request_id": "stale",
            "kind": "permission",
            "user_id": "u1",
            "conversation_id": "c1",
            "created_at": time.time() - 60,
        }
    )
    fake.fail_set_keys.add("conversation:u1:c1:turn_marked_at")

    await store.begin_new_turn("u1", "c1")

    assert "conversation:u1:pending:stale" not in fake.store, (
        "水位不可靠时必须由清理兜底，否则旧卡又能被恢复"
    )


@pytest.mark.asyncio
async def test_history_truncate_supersedes_current_turn_pending(fake):
    """截断/删除历史后，这张**当前轮**的卡也必须作废。

    它不是「上一轮」，所以水位原本管不到它；而清理只认索引成员，索引缺成员
    （升级残留 / SADD 失败 / 键被淘汰）时清不掉，旧快照里的 agent_state 会被
    重新写回刚被截断的会话——这是相对「全库 SCAN 清理」版本的真实倒退。
    """
    from unittest.mock import AsyncMock, patch

    from app.api.v1.endpoints.chat import _clear_conversation_runtime_state
    from app.services.ai.runtime.agentscope.state_store import agent_state_store
    from app.services.ai.runtime.conversation_stream_journal import (
        conversation_stream_journal,
    )

    fake.store["conversation:u1:pending:req-current"] = json.dumps(
        {
            "request_id": "req-current",
            "kind": "permission",
            "user_id": "u1",
            "conversation_id": "c1",
            "created_at": time.time(),
        }
    )

    with patch.object(agent_state_store, "delete", AsyncMock()), patch.object(
        conversation_stream_journal, "clear", AsyncMock()
    ):
        await _clear_conversation_runtime_state("u1", "c1")

    store = PendingAgentScopeStore()
    assert await store.pop("req-current", user_id="u1") is None, (
        "截断历史后旧卡仍可恢复，会把旧 AgentState 写回被截断的会话"
    )


@pytest.mark.asyncio
async def test_index_expire_failure_does_not_leak_ttl_less_key(fake):
    """SADD 成功但 EXPIRE 失败时，不能留下一个永不过期的索引键。"""
    store = PendingAgentScopeStore()
    fake.expire_error = RuntimeError("EXPIRE boom")

    await store.register(_snapshot("req-x"))

    index_key = "conversation:u1:c1:pending_ids"
    assert index_key not in fake.sets, "无 TTL 的索引键会永久泄漏"


@pytest.mark.asyncio
async def test_fallback_scan_survives_corrupted_payload(fake):
    """兜底 SCAN 里遇到损坏载荷，不能整次放弃（那是索引不可用时的唯一补偿）。"""
    store = PendingAgentScopeStore()
    fake.store["conversation:u1:pending:broken"] = "{not json"
    fake.store["conversation:u1:pending:stale"] = json.dumps(
        {
            "request_id": "stale",
            "kind": "permission",
            "user_id": "u1",
            "conversation_id": "c1",
            "created_at": time.time() - 60,
        }
    )
    fake.fail_set_keys.add("conversation:u1:c1:turn_marked_at")

    await store.begin_new_turn("u1", "c1")

    assert "conversation:u1:pending:stale" not in fake.store


@pytest.mark.asyncio
async def test_registry_peek_drops_superseded_item(fake):
    """作废的句柄不该滞留在 _items 里等 TTL（与 pop_async 的处置口径一致）。"""
    from app.services.ai.runtime.agentscope.confirmations import (
        PendingAgentScopeConfirmation,
        PendingAgentScopeConfirmationRegistry,
    )
    from app.services.ai.runtime.agentscope.pending_store import (
        pending_agentscope_store,
    )

    await pending_agentscope_store.begin_new_turn("u1", "c1")
    registry = PendingAgentScopeConfirmationRegistry()
    registry._items["req-mem"] = PendingAgentScopeConfirmation.from_snapshot(
        _snapshot("req-mem", created_at=time.time() - 60)
    )

    assert await registry.peek_async("req-mem", user_id="u1") is None
    assert "req-mem" not in registry._items


@pytest.mark.asyncio
async def test_superseded_request_is_distinguishable_from_expired(fake):
    """被新一轮作废的卡要与「不存在/已过期」区分开，否则用户不知道是自己开了新轮。

    `peek` 对两种情况都返回 None（这是对的，恢复流程不该拿到它），所以需要一个
    按 request_id 查因的入口：快照还在（peek 不删）、只是被水位判掉。
    """
    from app.services.ai.runtime.agentscope.pending_store import (
        pending_agentscope_store,
    )

    store = PendingAgentScopeStore()
    # 索引缺成员（升级残留 / SADD 失败）：清理清不掉，快照仍在，只能靠水位判掉
    fake.store["conversation:u1:pending:req-stale"] = json.dumps(
        {
            "request_id": "req-stale",
            "kind": "external",
            "user_id": "u1",
            "conversation_id": "c1",
            "created_at": time.time() - 60,
        }
    )
    await store.begin_new_turn("u1", "c1")

    assert await store.peek("req-stale", user_id="u1") is None
    assert await store.is_superseded_by_id("req-stale", user_id="u1") is True
    # 真正不存在 / 已消费的请求不该被误报成「作废」
    assert await store.is_superseded_by_id("req-missing", user_id="u1") is False


@pytest.mark.asyncio
async def test_registry_pop_does_not_drop_item_when_redis_fails(fake):
    """`store.pop` 因 Redis 异常返回 None 时，不能把内存句柄当成「已作废」丢掉。

    `pop_async` 现在用 `store.pop` 的消费结果做权威判定（窗口更小、少一次重复的
    水位 GET），但消费失败 ≠ 作废：Redis 抖动期间必须保住可用性，否则用户点了
    没有任何反应。
    """
    from app.services.ai.runtime.agentscope.confirmations import (
        PendingAgentScopeConfirmation,
        PendingAgentScopeConfirmationRegistry,
    )

    registry = PendingAgentScopeConfirmationRegistry()
    registry._items["req-live"] = PendingAgentScopeConfirmation.from_snapshot(
        _snapshot("req-live")
    )
    fake.getdel_error = RuntimeError("redis hiccup")

    assert await registry.pop_async("req-live", user_id="u1") is not None


@pytest.mark.asyncio
async def test_turn_mark_and_snapshot_share_redis_clock(fake):
    """水位与快照创建时刻都必须取 Redis 服务端时钟。

    两者若一个用应用侧 `time.time()`、一个用别的东西，跨机器部署时 pod 之间的时钟
    漂移就会让「同一轮的合法快照」被判成上一轮残留（用户正在等的那张卡点不动），
    或者反过来让旧卡逃过作废。同源比较才是唯一稳妥的做法。
    """
    store = PendingAgentScopeStore()
    now = time.time()

    fake.server_seconds = now - 100.0
    await store.begin_new_turn("u1", "c1")
    mark = float(fake.store["conversation:u1:c1:turn_marked_at"])
    assert abs(mark - fake.server_seconds) < 1, "水位应取 Redis 服务端时钟"

    fake.server_seconds = now - 40.0
    await store.register(_snapshot("req-x"))
    created = json.loads(fake.store["conversation:u1:pending:req-x"])["created_at"]
    assert abs(created - fake.server_seconds) < 1, "快照创建时刻应取 Redis 服务端时钟"

    # 同一轮内（快照晚于水位）仍可恢复
    assert await store.peek("req-x", user_id="u1") is not None
