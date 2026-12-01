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
        """按用户与会话清理过期的挂起恢复快照，避免历史删改/截断后残留。"""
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
        pattern = f"{memory_service.KEY_PREFIX}:{normalized_user}:pending:*"
        try:
            keys_to_delete: list[Any] = []
            async for key in redis.scan_iter(match=pattern):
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
                "[PendingAgentScopeStore] clear_conversation failed (conv=%s): %s",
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
