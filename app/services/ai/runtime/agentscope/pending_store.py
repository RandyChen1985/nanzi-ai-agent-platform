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
#: 会话级「新一轮开始」水位的键后缀：`conversation:{uid}:{cid}:turn_marked_at`。
#:
#: 清理索引是尽力而为的加速结构（升级残留、`SADD` 失败、键被淘汰时都会缺成员，
#: 而 `SMEMBERS` 此时只返回空集合、**不会报错**，兜底 SCAN 也就不会触发）。因此
#: 「这份快照是否已被新一轮作废」不能靠清理是否成功来保证，必须由恢复入口自己判：
#: `created_at` 早于水位的快照一律视为上一轮残留，不再恢复。
PENDING_TURN_MARK_SUFFIX = "turn_marked_at"
#: 水位键 TTL。只需比快照 TTL 活得久：水位的作用是「快照还在的时候判断它是否属于
#: 旧轮」，快照最多活 600 秒，留 6 倍余量即可。不设 7 天那么长——每个活跃会话
#: （含每次委派的 child_session_*）都会常驻一个键，白白放大 keyspace。
PENDING_TURN_MARK_TTL_SECONDS = max(6 * PENDING_CONFIRMATION_TTL_SECONDS, 3600)
#: 索引不可用时兜底 SCAN 的批量大小。
#:
#: 不传 count 时服务端默认 10，全库遍历就变成 keyspace/10 次串行往返。实测
#: 20 万键下 redis-py 单次空扫 3.07s，改成 count=500 后降到几十毫秒。
PENDING_CLEANUP_SCAN_COUNT = 500


def _as_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore")
    return str(value)


async def _server_now(redis: Any) -> float:
    """取 Redis 服务端时钟（秒，带小数），失败时回落到本进程时钟。

    「水位时刻」与「快照创建时刻」必须同源，否则跨机器部署时两个 pod 之间的时钟
    漂移就能让判定出错：写水位的 pod 时钟快 → 同一轮的合法快照被判成上一轮残留
    （用户正在等的那张卡点不动）；时钟慢 → 旧卡逃过作废。用 Redis 的时钟做唯一
    时间源，同一个 Redis 实例返回的就是同一个时钟，与 worker 在哪台机上无关。
    """
    try:
        seconds, microseconds = await redis.time()
        return float(int(seconds)) + float(int(microseconds)) / 1_000_000
    except Exception:
        return time.time()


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

    def _turn_mark_key(
        self,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> str | None:
        if not conversation_id:
            return None
        return (
            f"{memory_service.KEY_PREFIX}:{self._user_id(user_id)}:"
            f"{conversation_id}:{PENDING_TURN_MARK_SUFFIX}"
        )

    async def begin_new_turn(
        self,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> None:
        """标记「这个会话开始了一轮新的用户消息」，然后尽力清理上一轮残留。

        水位先写再清理：即使清理没清到（索引缺成员），恢复入口也会拿水位把旧快照
        判掉——正确性不依赖清理是否成功。恢复轮本身不经过 `context_step`，所以不会
        推进水位，同轮挂起的快照因此仍可恢复。
        """
        if user_id is None or not conversation_id:
            return
        from app.core.redis import get_redis

        redis = await get_redis()
        if redis:
            mark_key = self._turn_mark_key(user_id, conversation_id)
            if mark_key:
                try:
                    await redis.set(
                        mark_key,
                        repr(await _server_now(redis)),
                        ex=PENDING_TURN_MARK_TTL_SECONDS,
                    )
                except Exception as exc:
                    # 水位没写进去 = 本轮的门禁失效。此时不能只打日志就放过：索引若也
                    # 缺成员（升级残留 / SADD 失败 / 键被淘汰），旧卡就又能被恢复。
                    # 降级去扫一遍该用户的残留键——这条是异常路径，付一次全库扫描换
                    # 正确性，可接受。
                    logger.warning(
                        "[PendingAgentScopeStore] turn mark write failed (conv=%s), "
                        "falling back to SCAN cleanup: %s",
                        conversation_id,
                        exc,
                    )
                    try:
                        await self._scan_and_delete_conversation(
                            redis, self._user_id(user_id), conversation_id
                        )
                    except Exception as scan_exc:
                        logger.warning(
                            "[PendingAgentScopeStore] fallback cleanup failed (conv=%s): %s",
                            conversation_id,
                            scan_exc,
                        )
        await self.clear_conversation(user_id, conversation_id)

    async def is_superseded(self, snapshot: PendingAgentScopeSnapshot) -> bool:
        """公开版作废判定：给「内存里还有同会话旧句柄」的调用方用。

        `PendingAgentScopeConfirmationRegistry` 的 `pop_async`/`peek_async` 命中本进程
        `_items` 时会直接返回内存对象、根本不落 Redis；多 worker 下水位可能是别的进程
        推进的，那条捷径必须自己过来过一遍门禁。
        """
        from app.core.redis import get_redis

        try:
            redis = await get_redis()
        except Exception as exc:
            logger.warning(
                "[PendingAgentScopeStore] turn mark lookup failed: %s",
                exc,
            )
            return False
        return await self._is_superseded(redis, snapshot)

    async def is_superseded_by_id(
        self,
        request_id: str,
        *,
        user_id: str | int | None = None,
    ) -> bool:
        """按 request_id 判断「这份快照是存在但已被新一轮作废」还是「压根没有」。

        `peek`/`pop` 对两种情形都返回 None（恢复流程不该拿到作废的卡），但错误提示
        要说清楚原因：用户看到「不存在或已过期」只会以为系统坏了，实际是他自己又发了
        一条消息。快照仍在（peek 不删），所以这里能读到。
        """
        from app.core.redis import get_redis

        try:
            redis = await get_redis()
        except Exception:
            return False
        if redis is None:
            return False
        try:
            raw = await redis.get(self._key(user_id, request_id))
        except Exception:
            return False
        if not raw:
            return False
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="ignore")
        try:
            snapshot = self._from_dict(json.loads(raw))
        except (TypeError, ValueError):
            return False
        if snapshot is None:
            return False
        return await self._is_superseded(redis, snapshot)

    async def _read_turn_mark(
        self,
        redis: Any,
        user_id: str | int | None,
        conversation_id: str | None,
    ) -> float | None:
        """读会话水位；读不到（无键 / TTL 过期 / 身份缺失 / 异常）一律返回 None。"""
        try:
            mark_key = self._turn_mark_key(user_id, conversation_id)
            if not mark_key:
                return None
            raw = await redis.get(mark_key)
            if not raw:
                return None
            return float(_as_text(raw))
        except Exception as exc:
            logger.warning(
                "[PendingAgentScopeStore] turn mark read failed (conv=%s): %s",
                conversation_id,
                exc,
            )
            return None

    async def _is_superseded(self, redis: Any, snapshot: PendingAgentScopeSnapshot) -> bool:
        """该快照是否属于「已经被用户新消息作废的上一轮」。

        全身 fail-open：水位读不到（键不存在 / TTL 已过 / Redis 异常 / 载荷缺
        `user_id`，后者会让 `require_user_id` 抛 `MissingUserIdentityError`）时一律
        放行——那是「无从判定」，不是「确定作废」。这里刻意不兜底去 SCAN 找残留键：
        快照键名不含 conversation_id，兜底等于把每轮的 O(1) 又变回全库遍历，而正确性
        由水位保证，不依赖清理是否成功。

        除本会话水位外还要查**父会话**水位：委派子智能体跑在 `child_session_{run_id}`
        上、执行链不过 PipelineRunner，永远不会推进自己的水位；而它的卡一旦被误恢复，
        `_handoff_subagent_permission` 会给**父会话**写会话级工具授权。父会话一开新轮，
        这些子卡同样作废。
        """
        if redis is None:
            return False
        try:
            conversation_ids: list[str] = []
            candidates = (
                snapshot.conversation_id,
                (snapshot.delegation or {}).get("parent_conversation_id"),
            )
            for conv in candidates:
                text = str(conv or "")
                if text and text not in conversation_ids:
                    conversation_ids.append(text)
            for conv in conversation_ids:
                mark = await self._read_turn_mark(redis, snapshot.user_id, conv)
                if mark is not None and snapshot.created_at < mark:
                    return True
            return False
        except Exception as exc:
            # 走到这里是意料之外的数据形态；宁可放行也不要把确认结果判成「已作废」。
            logger.warning(
                "[PendingAgentScopeStore] superseded check failed (request=%s): %s",
                snapshot.request_id,
                exc,
            )
            return False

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
            # 创建时刻与水位同源（Redis 服务端时钟），跨机器部署时判定才可靠。
            snapshot.created_at = await _server_now(redis)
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
                    # SADD 成功而 EXPIRE 失败会留下一个没有 TTL 的索引键（永久泄漏，
                    # 且 `SMEMBERS` 会一直把它当有效索引）。补偿删掉它：索引丢了只是
                    # 退化成 SCAN 兜底，泄漏则是永久的。
                    try:
                        await redis.delete(index_key)
                    except Exception:
                        pass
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
                        if await self._is_superseded(redis, snapshot):
                            # 已被用户的新消息作废：快照刚被 GETDEL 取走，直接丢弃。
                            # 不返回、不恢复——否则会带着几分钟前的上下文再跑一轮，
                            # 甚至放行上一轮里的工具调用。索引/清理是否成功与这里无关。
                            logger.info(
                                "[PendingAgentScopeStore] drop superseded snapshot "
                                "(request=%s conv=%s)",
                                snapshot.request_id,
                                snapshot.conversation_id,
                            )
                            return None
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
            # 内存兜底同样要过水位门禁：跨 worker 时水位是别的进程推进的，本进程的
            # `_memory_fallback` 不会被那边的 `begin_new_turn` 清掉。
            if await self.is_superseded(snapshot):
                return None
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
                        # peek 不删（恢复流程「先校验后消费」），只把已作废的藏起来。
                        if await self._is_superseded(redis, snapshot):
                            return None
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
        if snapshot and await self.is_superseded(snapshot):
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
        try:
            if keys_to_delete:
                await redis.delete(*keys_to_delete)
            # 只摘自己消费掉的成员，**不删整个索引键**：`SMEMBERS` 与删除之间若有同
            # 会话的新快照 `SADD` 进来，DEL 会把它的成员一起带走，那条快照就永久失去
            # 索引（清理不到它，只能等水位或 TTL 兜）。空索引键交给 TTL(600s) 回收，
            # 一个空 SET 的内存代价可以忽略。
            if members:
                await redis.srem(
                    index_key, *[_as_text(member) for member in members]
                )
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
                # 逐键容错：这是索引不可用时唯一的补偿路径，不能因为一个载荷损坏就
                # 整次放弃（旧实现正是这样，任一坏键就能让该会话全部快照都清不掉）。
                try:
                    data = json.loads(raw)
                except (TypeError, ValueError):
                    logger.warning(
                        "[PendingAgentScopeStore] skip corrupted pending payload key=%s",
                        key,
                    )
                    continue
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
