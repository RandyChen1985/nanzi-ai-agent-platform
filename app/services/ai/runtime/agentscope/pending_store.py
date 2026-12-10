from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from app.services.ai.memory_service import memory_service
from app.services.ai.conversation_identity import require_user_id

logger = logging.getLogger(__name__)

PENDING_CONFIRMATION_TTL_SECONDS = 600
PENDING_KEY_SUFFIX = "pending_perm"
#: 会话级索引 SET 的键后缀：`conversation:{uid}:{cid}:pending_ids`。
#:
#: 仅靠快照键 `conversation:{uid}:pending:{request_id}` 无法反查「某个会话有哪些
#: 挂起快照」——键名里没有 conversation_id，清一个会话就得 SCAN 全库再逐个 GET
#: 比对。`context_step` 每轮普通对话都会清理一次，等于每轮付一次 O(keyspace)
#: 的全库遍历（且 SCAN 未传 count，服务端默认 10，往返次数再放大到 keyspace/10）。
#: 有了这个索引，清理只需 SMEMBERS + DEL，往返次数与 keyspace 无关。
PENDING_INDEX_SUFFIX = "pending_ids"
#: 索引不可用时兜底 SCAN 的批量大小。
#:
#: 不传 count 时服务端默认 10，全库遍历就变成 keyspace/10 次串行往返。实测
#: 20 万键下 redis-py 单次空扫 3.07s，改成 count=500 后降到几十毫秒。
PENDING_CLEANUP_SCAN_COUNT = 500


def _as_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore")
    return str(value)


@dataclass
class PendingAgentScopeSnapshot:
    request_id: str
    kind: Literal["permission", "external"]
    user_id: str | None
    conversation_id: str | None
    trace_id: str
    reply_id: str
    agent_name: str
    tool_call: dict[str, Any]
    agent_state: dict[str, Any]
    stream_state: dict[str, Any]
    runner_context: dict[str, Any]
    evidence_receipts: list[dict[str, Any]] = field(default_factory=list)
    # 委派来源：子智能体自己发起的权限确认要记住「哪个父会话的哪个子智能体」，
    # 确认后才可能把授权结果交回父会话继续，而不是在内部子会话里自生自灭。
    # 主会话自身的确认没有这一层，一律为空 dict（旧快照读回同样落到空 dict）。
    delegation: dict[str, Any] = field(default_factory=dict)
    # 挂起那一刻的「本轮知识库证据」（用户手选/会话固定/最后一条 user 消息附件）。
    # 恢复轮（授权确认、外部执行提交）是新的请求协程，contextvar 里没有上一轮的
    # AgentContext；不把这份证据随快照落盘，恢复后只能回落到会话级的
    # ``knowledge_dataset_ids``（含历史附件），「仅本轮证据可打开知识库路由」的口径就断了。
    # 旧快照没有该字段读回为 None，与历史行为一致（由调用方决定是否回落）。
    current_turn_knowledge_dataset_ids: list[str] | None = None
    created_at: float = field(default_factory=time.time)

    def is_expired(self, now: float | None = None) -> bool:
        now = now or time.time()
        return now - self.created_at > PENDING_CONFIRMATION_TTL_SECONDS


class PendingAgentScopeStore:
    """Redis-backed pending confirmation/external-execution snapshots."""

    def __init__(self) -> None:
        self._memory_fallback: dict[str, PendingAgentScopeSnapshot] = {}

    def _user_id(self, user_id: str | int | None) -> str:
        return require_user_id(user_id)

    def _key(self, user_id: str | int | None, request_id: str) -> str:
        return (
            f"{memory_service.KEY_PREFIX}:{self._user_id(user_id)}:"
            f"pending:{request_id}"
        )

    def _index_key(
        self,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> str | None:
        """会话级索引键；没有 conversation_id 的快照不进索引（也无从按会话清理）。"""
        if not conversation_id:
            return None
        return (
            f"{memory_service.KEY_PREFIX}:{self._user_id(user_id)}:"
            f"{conversation_id}:{PENDING_INDEX_SUFFIX}"
        )

    async def _discard_index_member(self, redis: Any, snapshot: PendingAgentScopeSnapshot) -> None:
        """把已消费的快照从会话索引里摘掉。

        必须自成 try：调用方（pop）已经用 GETDEL 把快照取走了，这里若把异常抛上去
        会落进外层 `except` 的「Redis 失败 → 回退内存查表」分支，结果是快照被删了
        却返回 None，确认结果凭空丢失。
        """
        try:
            index_key = self._index_key(snapshot.user_id, snapshot.conversation_id)
            if index_key:
                await redis.srem(index_key, snapshot.request_id)
        except Exception as exc:
            logger.warning(
                "[PendingAgentScopeStore] index cleanup skipped (request=%s): %s",
                snapshot.request_id,
                exc,
            )

    def _user_matches(
        self,
        snapshot: PendingAgentScopeSnapshot,
        user_id: str | int | None,
    ) -> bool:
        if snapshot.user_id is None or user_id is None:
            return False
        return str(snapshot.user_id) == str(user_id)

    async def register(self, snapshot: PendingAgentScopeSnapshot) -> PendingAgentScopeSnapshot:
        await self.prune()
        from app.core.redis import get_redis

        redis = await get_redis()
        if redis:
            key = self._key(snapshot.user_id, snapshot.request_id)
            try:
                await redis.set(
                    key,
                    json.dumps(asdict(snapshot), ensure_ascii=False),
                    ex=PENDING_CONFIRMATION_TTL_SECONDS,
                )
            except Exception as exc:
                logger.warning("[PendingAgentScopeStore] Redis save failed: %s", exc)
                self._memory_fallback[snapshot.request_id] = snapshot
                return snapshot
            # 索引写在快照落盘之后、且自成 try：索引只是清理用的加速结构，
            # 写失败最多让这个会话的清理退化成 SCAN 兜底（或等 TTL 自愈），
            # 绝不能因此把快照再塞一份到内存兜底表里（那样 pop 会拿到两份状态）。
            #
            # 索引与快照同 TTL：索引只会比成员更晚过期，清理时多删一个不存在的键
            # 没有副作用，因此不需要额外的一致性维护。
            index_key = self._index_key(snapshot.user_id, snapshot.conversation_id)
            if index_key:
                try:
                    await redis.sadd(index_key, snapshot.request_id)
                    await redis.expire(index_key, PENDING_CONFIRMATION_TTL_SECONDS)
                except Exception as exc:
                    logger.warning(
                        "[PendingAgentScopeStore] index write skipped (request=%s): %s",
                        snapshot.request_id,
                        exc,
                    )
        else:
            self._memory_fallback[snapshot.request_id] = snapshot
        return snapshot

    async def pop(self, request_id: str, *, user_id: str | int | None = None) -> PendingAgentScopeSnapshot | None:
        await self.prune()
        from app.core.redis import get_redis

        redis = await get_redis()
        if redis:
            key = self._key(user_id, request_id)
            try:
                # 用 GETDEL 原子取删，避免 get+delete 两个往返之间存在并发双消费窗口
                # （多 worker / 按钮连点并发恢复时会双读到同一快照）。
                raw = await redis.getdel(key)
                if raw:
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8")
                    snapshot = self._from_dict(json.loads(raw))
                    if snapshot and not snapshot.is_expired():
                        await self._discard_index_member(redis, snapshot)
                        return snapshot
            except Exception as exc:
                logger.warning("[PendingAgentScopeStore] Redis pop failed: %s", exc)

        snapshot = self._memory_fallback.get(request_id)
        if snapshot and snapshot.is_expired():
            self._memory_fallback.pop(request_id, None)
            return None
        if snapshot and not self._user_matches(snapshot, user_id):
            return None
        if snapshot:
            self._memory_fallback.pop(request_id, None)
        return snapshot

    async def peek(self, request_id: str, *, user_id: str | int | None = None) -> PendingAgentScopeSnapshot | None:
        await self.prune()
        from app.core.redis import get_redis

        redis = await get_redis()
        if redis:
            key = self._key(user_id, request_id)
            try:
                raw = await redis.get(key)
                if raw:
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8")
                    snapshot = self._from_dict(json.loads(raw))
                    if snapshot and not snapshot.is_expired():
                        return snapshot
            except Exception as exc:
                logger.warning("[PendingAgentScopeStore] Redis peek failed: %s", exc)
        snapshot = self._memory_fallback.get(request_id)
        if snapshot and snapshot.is_expired():
            self._memory_fallback.pop(request_id, None)
            return None
        # 内存兜底分支同样要校验归属：Redis 分支的 key 里带 user_id 天然隔离，
        # 这里只按 request_id 取值。缺了这一步，Redis 异常期间用户 B 拿到用户 A 的
        # request_id 就能 peek 出 A 的会话（确认接口随后还会据此释放 A 的会话锁）。
        # 只在**显式传了** user_id 时校验：调用方不传是既有的「按 request_id 直取」
        # 语义，保持原行为，免得改成无条件校验后把不带用户维度的调用点全部判空。
        if snapshot and user_id is not None and not self._user_matches(snapshot, user_id):
            return None
        return snapshot

    async def prune(self) -> None:
        now = time.time()
        expired = [
            request_id
            for request_id, snapshot in self._memory_fallback.items()
            if snapshot.is_expired(now)
        ]
        for request_id in expired:
            self._memory_fallback.pop(request_id, None)

    def clear(self) -> None:
        self._memory_fallback.clear()

    async def clear_conversation(
        self,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> None:
        """按用户与会话清理过期的挂起恢复快照，避免历史删改/截断后残留。

        `context_step` **每轮普通对话**都会调用本方法（防旧快照里的 AgentState 在
        新轮次收尾时写回、以及 TTL 内旧 request_id 还能把上一轮恢复出来），所以它
        必须是 O(1) 量级：按会话索引 SET 取出 request_id 直接删，往返次数与 Redis
        keyspace 无关。旧实现是 `SCAN MATCH conversation:{uid}:pending:*` 全库遍历，
        keyspace 十万级时单次空扫要上万次往返，直接压在本轮首 token 之前。

        索引只覆盖本版本之后注册的快照；更早的残留键 TTL 仅 10 分钟，会自动过期，
        不需要为它们付一次全库扫描。
        """
        if user_id is None or not conversation_id:
            return
        target_conv = str(conversation_id)
        for request_id in [
            req_id
            for req_id, snapshot in self._memory_fallback.items()
            if str(snapshot.conversation_id or "") == target_conv
            and self._user_matches(snapshot, user_id)
        ]:
            self._memory_fallback.pop(request_id, None)

        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        try:
            normalized_user = self._user_id(user_id)
        except ValueError:
            return
        index_key = self._index_key(user_id, target_conv)
        if not index_key:
            return
        try:
            members = await redis.smembers(index_key)
        except Exception as exc:
            # 索引读不出来（Redis 抖动 / 索引键被淘汰）时不能就地放弃：旧语义是
            # 「这个会话的挂起快照一定清干净」，漏清的后果是新轮次状态被旧快照覆盖。
            logger.warning(
                "[PendingAgentScopeStore] index read failed (conv=%s), falling back to SCAN: %s",
                target_conv,
                exc,
            )
            await self._scan_and_delete_conversation(redis, normalized_user, target_conv)
            return
        keys_to_delete = [
            self._key(user_id, _as_text(member)) for member in (members or ())
        ]
        keys_to_delete.append(index_key)
        try:
            await redis.delete(*keys_to_delete)
        except Exception as exc:
            logger.warning(
                "[PendingAgentScopeStore] clear_conversation failed (conv=%s): %s",
                target_conv,
                exc,
            )

    async def _scan_and_delete_conversation(
        self,
        redis: Any,
        normalized_user: str,
        target_conv: str,
    ) -> None:
        """降级路径：索引不可用时才扫 keyspace，且必须带 count 批量。"""
        pattern = f"{memory_service.KEY_PREFIX}:{normalized_user}:pending:*"
        try:
            keys_to_delete: list[Any] = []
            async for key in redis.scan_iter(
                match=pattern, count=PENDING_CLEANUP_SCAN_COUNT
            ):
                raw = await redis.get(key)
                if not raw:
                    continue
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")
                data = json.loads(raw)
                if str(data.get("conversation_id") or "") == target_conv:
                    keys_to_delete.append(key)
            if keys_to_delete:
                await redis.delete(*keys_to_delete)
        except Exception as exc:
            logger.warning(
                "[PendingAgentScopeStore] clear_conversation fallback failed (conv=%s): %s",
                target_conv,
                exc,
            )

    @staticmethod
    def _from_dict(data: dict[str, Any]) -> PendingAgentScopeSnapshot | None:
        try:
            return PendingAgentScopeSnapshot(
                request_id=str(data["request_id"]),
                kind=data.get("kind", "permission"),
                user_id=data.get("user_id"),
                conversation_id=data.get("conversation_id"),
                trace_id=str(data.get("trace_id", "")),
                reply_id=str(data.get("reply_id", "")),
                agent_name=str(data.get("agent_name", "")),
                tool_call=dict(data.get("tool_call") or {}),
                agent_state=dict(data.get("agent_state") or {}),
                stream_state=dict(data.get("stream_state") or {}),
                runner_context=dict(data.get("runner_context") or {}),
                evidence_receipts=list(data.get("evidence_receipts") or []),
                delegation=dict(data.get("delegation") or {}),
                current_turn_knowledge_dataset_ids=(
                    [str(item) for item in data["current_turn_knowledge_dataset_ids"]]
                    if isinstance(data.get("current_turn_knowledge_dataset_ids"), list)
                    else None
                ),
                created_at=float(data.get("created_at", time.time())),
            )
        except Exception as exc:
            logger.warning("[PendingAgentScopeStore] Invalid snapshot payload: %s", exc)
            return None

    def new_request_id(self) -> str:
        return f"perm_{uuid.uuid4().hex}"


pending_agentscope_store = PendingAgentScopeStore()
