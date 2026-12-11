from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.services.ai.runtime.agentscope.pending_store import (
    PendingAgentScopeSnapshot,
    pending_agentscope_store,
)
from app.services.ai.runtime.agentscope.serialize import (
    resolve_awaitables,
    serialize_agent_state,
    serialize_jsonable,
)

# Backward-compatible aliases for existing tests / imports.
_resolve_snapshot_awaitables = resolve_awaitables
_serialize_agent_state = serialize_agent_state


@dataclass
class PendingAgentScopeConfirmation:
    """In-process handle; cross-process resume uses serialized snapshot only."""

    request_id: str
    snapshot: PendingAgentScopeSnapshot
    agent: Any | None = None
    runner: Any | None = None
    tools: list[Any] = field(default_factory=list)
    native_model: Any | None = None
    tool_call: Any | None = None
    state: dict[str, Any] = field(default_factory=dict)

    @property
    def reply_id(self) -> str:
        return self.snapshot.reply_id

    @property
    def trace_id(self) -> str:
        return self.snapshot.trace_id

    @property
    def user_id(self) -> str | None:
        return self.snapshot.user_id

    def is_expired(self, now: float | None = None) -> bool:
        return self.snapshot.is_expired(now)

    @classmethod
    def from_snapshot(cls, snapshot: PendingAgentScopeSnapshot) -> PendingAgentScopeConfirmation:
        tool_call = _deserialize_tool_call(snapshot.tool_call)
        return cls(
            request_id=snapshot.request_id,
            snapshot=snapshot,
            tool_call=tool_call,
            state=snapshot.stream_state,
        )


async def _serialize_tool_call(
    tool_call: Any,
    *,
    awaitable_cache: dict[int, Any] | None = None,
) -> dict[str, Any]:
    if hasattr(tool_call, "model_dump"):
        if hasattr(tool_call, "suggested_rules"):
            suggested_rules = await resolve_awaitables(
                getattr(tool_call, "suggested_rules"),
                path="tool_call.suggested_rules",
                awaitable_cache=awaitable_cache,
            )
            # Keep the live AgentScope object JSON-safe as it is also held by
            # agent.state.context and may be persisted again after resume.
            try:
                tool_call.suggested_rules = suggested_rules or []
            except Exception:
                pass
        serialized = await serialize_jsonable(
            tool_call,
            path="tool_call",
            awaitable_cache=awaitable_cache,
        )
        if isinstance(serialized, dict):
            return serialized
    return {
        "id": getattr(tool_call, "id", ""),
        "name": getattr(tool_call, "name", ""),
        "input": getattr(tool_call, "input", ""),
    }


def _deserialize_tool_call(payload: dict[str, Any]) -> Any:
    try:
        from agentscope.message import ToolCallBlock

        return ToolCallBlock(**payload)
    except Exception:
        return payload


class PendingAgentScopeConfirmationRegistry:
    def __init__(self) -> None:
        self._items: dict[str, PendingAgentScopeConfirmation] = {}

    async def register(
        self,
        *,
        kind: str,
        agent: Any,
        runner: Any,
        tools: list[Any],
        native_model: Any,
        tool_call: Any,
        reply_id: str,
        trace_id: str,
        user_id: str | None = None,
        conversation_id: str | None = None,
        agent_name: str,
        state: dict[str, Any] | None = None,
        runner_context: dict[str, Any] | None = None,
        delegation: dict[str, Any] | None = None,
    ) -> PendingAgentScopeConfirmation:
        await self.prune()
        request_id = pending_agentscope_store.new_request_id()
        evidence_ledger = getattr(runner, "_evidence_ledger", None)
        awaitable_cache: dict[int, Any] = {}
        serialized_tool_call = await _serialize_tool_call(
            tool_call,
            awaitable_cache=awaitable_cache,
        )
        serialized_agent_state = await serialize_agent_state(
            agent.state,
            awaitable_cache=awaitable_cache,
        )
        serialized_stream_state = await serialize_jsonable(
            state or {},
            path="stream_state",
            awaitable_cache=awaitable_cache,
        )
        serialized_runner_context = await serialize_jsonable(
            runner_context or {},
            path="runner_context",
            awaitable_cache=awaitable_cache,
        )
        if not isinstance(serialized_stream_state, dict):
            serialized_stream_state = {"value": serialized_stream_state}
        if not isinstance(serialized_runner_context, dict):
            serialized_runner_context = {"value": serialized_runner_context}
        # 「本轮知识库证据」必须随快照落盘：恢复轮是新请求协程，contextvar 里没有上一轮的
        # AgentContext，只有快照能把「用户这一轮选/挂了哪个库」带给恢复后的 runner。
        from app.core.context import get_current_agent_context

        active_ctx = get_current_agent_context()
        snapshot = PendingAgentScopeSnapshot(
            request_id=request_id,
            kind=kind,
            user_id=str(user_id) if user_id is not None else None,
            conversation_id=conversation_id,
            trace_id=trace_id,
            reply_id=reply_id,
            agent_name=agent_name,
            tool_call=serialized_tool_call,
            agent_state=serialized_agent_state,
            stream_state=serialized_stream_state,
            runner_context=serialized_runner_context,
            evidence_receipts=(
                evidence_ledger.to_snapshot()
                if evidence_ledger is not None
                else []
            ),
            delegation=dict(delegation or {}),
            current_turn_knowledge_dataset_ids=(
                list(active_ctx.current_turn_knowledge_dataset_ids)
                if active_ctx is not None
                and active_ctx.current_turn_knowledge_dataset_ids is not None
                else None
            ),
        )
        await pending_agentscope_store.register(snapshot)
        request = PendingAgentScopeConfirmation(
            request_id=request_id,
            snapshot=snapshot,
            agent=agent,
            runner=runner,
            tools=tools,
            native_model=native_model,
            tool_call=tool_call,
            state=state or {},
        )
        self._items[request_id] = request
        return request

    def pop(self, request_id: str) -> PendingAgentScopeConfirmation | None:
        """Sync pop for same-process tests; production uses pop_async."""
        self.prune_sync()
        request = self._items.pop(request_id, None)
        if request and request.is_expired():
            return None
        return request

    async def pop_async(
        self,
        request_id: str,
        *,
        user_id: str | int | None = None,
    ) -> PendingAgentScopeConfirmation | None:
        self.prune_sync()
        request = self._items.get(request_id)
        if request and not request.is_expired():
            if request.user_id and user_id is not None and str(request.user_id) != str(user_id):
                return None
            # 用 `store.pop` 的消费结果做权威判定：它内部先 GETDEL 再比水位，比「先
            # 判定、后消费」少一次重复的水位 GET，窗口也更小。消费失败 ≠ 作废——Redis
            # 抖动时 consumed 也是 None，必须再看一眼水位才敢丢句柄，否则用户点了没反应。
            consumed = await pending_agentscope_store.pop(request_id, user_id=user_id)
            self._items.pop(request_id, None)
            if consumed is None and await pending_agentscope_store.is_superseded(
                request.snapshot
            ):
                return None
            return request
        if request:
            self._items.pop(request_id, None)

        snapshot = await pending_agentscope_store.pop(request_id, user_id=user_id)
        if not snapshot:
            return None
        return PendingAgentScopeConfirmation.from_snapshot(snapshot)

    def peek(self, request_id: str) -> PendingAgentScopeConfirmation | None:
        self.prune_sync()
        request = self._items.get(request_id)
        if request and request.is_expired():
            self._items.pop(request_id, None)
            return None
        return request

    async def peek_async(
        self,
        request_id: str,
        *,
        user_id: str | int | None = None,
    ) -> PendingAgentScopeConfirmation | None:
        """非破坏式读取：先查内存，再查 Redis 快照，均不删除。

        供恢复流程「先校验、后消费」使用：避免在配额/会话锁校验失败或用户取消时，
        快照已被 pop 删除导致确认结果丢失、无法重试。
        """
        self.prune_sync()
        request = self._items.get(request_id)
        if request and not request.is_expired():
            if request.user_id and user_id is not None and str(request.user_id) != str(user_id):
                return None
            # 内存命中也要过「新一轮水位」门禁：多 worker 下水位由别的进程推进，
            # 不走 store 的捷径不能绕过作废判定。命中即摘掉句柄——作废的确认不该
            # 在内存里滞留到 TTL 过期（与 pop_async 的处置口径保持一致）。
            if await pending_agentscope_store.is_superseded(request.snapshot):
                self._items.pop(request_id, None)
                return None
            return request
        if request:
            self._items.pop(request_id, None)

        snapshot = await pending_agentscope_store.peek(request_id, user_id=user_id)
        if not snapshot:
            return None
        return PendingAgentScopeConfirmation.from_snapshot(snapshot)

    def prune_sync(self) -> None:
        now = time.time()
        expired = [
            request_id
            for request_id, request in self._items.items()
            if request.is_expired(now)
        ]
        for request_id in expired:
            self._items.pop(request_id, None)

    async def prune(self) -> None:
        self.prune_sync()
        await pending_agentscope_store.prune()

    def clear(self) -> None:
        self._items.clear()
        pending_agentscope_store.clear()

    def _purge_conversation_items(
        self,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> None:
        """摘掉本进程内存里的同会话挂起句柄（Redis 侧由 store 负责）。"""
        if user_id is None or not conversation_id:
            return
        target_user = str(user_id)
        target_conv = str(conversation_id)
        for request_id in [
            req_id
            for req_id, req in self._items.items()
            if str(req.snapshot.conversation_id or "") == target_conv
            and (req.user_id is None or str(req.user_id) == target_user)
        ]:
            self._items.pop(request_id, None)

    async def clear_conversation(
        self,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> None:
        """清理指定用户与会话下的全部挂起工具确认与外部执行快照。"""
        if user_id is None or not conversation_id:
            return
        self._purge_conversation_items(user_id, conversation_id)
        await pending_agentscope_store.clear_conversation(user_id, conversation_id)

    async def is_superseded_by_id(
        self,
        request_id: str,
        *,
        user_id: str | int | None = None,
    ) -> bool:
        """按 request_id 区分「存在但已被新一轮作废」与「压根没有」（供错误提示用）。"""
        return await pending_agentscope_store.is_superseded_by_id(
            request_id, user_id=user_id
        )

    async def begin_new_turn(
        self,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> None:
        """新一轮用户消息开始：推进会话水位，并尽力清理上一轮的挂起快照。

        清理是尽力而为（索引可能缺成员），正确性由水位保证：恢复入口会把
        `created_at` 早于水位的快照判为上一轮残留并拒绝恢复。
        """
        if user_id is None or not conversation_id:
            return
        # 先推进水位再摘本进程句柄：反过来的话，两者之间有一段「内存句柄已摘、Redis
        # 快照还在、水位还是旧的」窗口，并发的其它 worker 仍能恢复它。
        await pending_agentscope_store.begin_new_turn(user_id, conversation_id)
        self._purge_conversation_items(user_id, conversation_id)


pending_agentscope_confirmations = PendingAgentScopeConfirmationRegistry()
