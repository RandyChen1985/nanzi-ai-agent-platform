"""会话「当前轮运行时审批模式」存储：生成中被用户临时放宽 · 立即生效。

- 审批模式本来是每轮请求经 ``permission_options`` 传入、runner 构造工具实例时固化
  （``self.approval_mode``）。本模块提供一个会话级的运行时覆盖，让工具在下一次
  ``check_permissions`` 时读到用户刚切换的模式，而不是继续用本轮开局时的值。
- 覆盖绑定到「轮次」：每次新一轮开始（``begin_turn``）把轮次 epoch 加一并记下本轮
  基准模式；旧轮写入的覆盖因 epoch 不匹配而自动失效。这样即便清理失败也不会把
  上一轮的放宽带进下一轮（fail-closed）。
- 写入走原子比较：目标必须比本轮基准模式、当前生效覆盖都更宽松（仅放宽，不收严），
  并发请求下较低目标无法覆盖已写入的较高目标。
- Redis 优先、进程内存兜底。读不到覆盖一律回退到工具实例的固化值（fail-closed，
  不会因为存储故障而放宽）。Redis 可用时它是唯一权威来源，内存兜底只在 Redis
  不可用时参与判定，避免别处清除后本进程还拿旧值放行。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from app.services.ai.conversation_identity import require_user_id
from app.services.ai.memory_service import memory_service

logger = logging.getLogger(__name__)

RUNTIME_APPROVAL_MODE_TTL_SECONDS = 24 * 60 * 60
RUNTIME_APPROVAL_MODE_KEY_TEMPLATE = "{prefix}:{user_id}:runtime_approval:{conversation_id}"
RUNTIME_APPROVAL_TURN_KEY_TEMPLATE = (
    "{prefix}:{user_id}:runtime_approval_turn:{conversation_id}"
)

VALID_RUNTIME_APPROVAL_MODES = frozenset({"ask", "allow", "deny", "unattended"})

# 严格度：越靠右越宽松。运行时只允许「目标严格度 > 当前严格度」的切换。
_APPROVAL_MODE_RANK = {"deny": 0, "ask": 1, "allow": 2, "unattended": 3}

# 新一轮开始：epoch+1、记下本轮基准模式，并删除上一轮的覆盖（同一脚本内原子完成）。
_BEGIN_TURN_SCRIPT = """
local raw = redis.call('GET', KEYS[1])
local epoch = 0
if raw then
  local ok, obj = pcall(cjson.decode, raw)
  if ok and obj and obj.epoch then epoch = tonumber(obj.epoch) or 0 end
end
epoch = epoch + 1
local base = ARGV[1]
local payload = {epoch = epoch}
if base ~= '' then payload.base = base end
local encoded = cjson.encode(payload)
redis.call('SET', KEYS[1], encoded, 'EX', tonumber(ARGV[2]))
redis.call('DEL', KEYS[2])
return encoded
"""

# 原子比较并写入：目标必须严格宽松于 客户端当前值 / 本轮基准 / 当前生效覆盖。
# KEYS[1]=覆盖键，KEYS[2]=轮次键；ARGV: 目标, 客户端当前值(可空), TTL。
_SET_IF_WIDENING_SCRIPT = """
local rank = {deny = 0, ask = 1, allow = 2, unattended = 3}
local target = ARGV[1]
local from = ARGV[2]
local ttl = tonumber(ARGV[3])
local turn_raw = redis.call('GET', KEYS[2])
local epoch = 0
local base = nil
if turn_raw then
  local ok, obj = pcall(cjson.decode, turn_raw)
  if ok and obj and obj.epoch then epoch = tonumber(obj.epoch) or 0 end
  if ok and obj and obj.base then base = obj.base end
else
  -- 尚未记录轮次（例如测试或生成刚开始的极短窗口）：建一个 epoch=0 的伪轮次，
  -- 等真正的 begin_turn 把 epoch 推到 1 后，这条覆盖会自动失效。
  redis.call('SET', KEYS[2], cjson.encode({epoch = 0}), 'EX', ttl)
end
local current = nil
local overlay_raw = redis.call('GET', KEYS[1])
if overlay_raw then
  local ok, obj = pcall(cjson.decode, overlay_raw)
  if ok and obj and obj.mode and obj.epoch ~= nil and tonumber(obj.epoch) == epoch then
    current = obj.mode
  end
end
local bases = {}
if from ~= '' then bases[#bases + 1] = from end
if base then bases[#bases + 1] = base end
if current then bases[#bases + 1] = current end
if #bases == 0 then
  return {0, ''}
end
local target_rank = rank[target] or -1
for _, b in ipairs(bases) do
  if target_rank <= (rank[b] or -1) then
    return {0, current or base or from or ''}
  end
end
redis.call('SET', KEYS[1], cjson.encode({mode = target, epoch = epoch}), 'EX', ttl)
return {1, target}
"""


def normalize_runtime_approval_mode(raw: Any) -> str | None:
    """返回合法模式；非法/缺失返回 None（与工具侧「未知值回退 ask」刻意区分）。"""
    if not isinstance(raw, str):
        return None
    normalized = raw.strip().lower()
    if normalized in VALID_RUNTIME_APPROVAL_MODES:
        return normalized
    return None


def is_approval_mode_widening(current: Any, target: Any) -> bool:
    """目标严格度是否严格大于当前（相同/收严/非法值都返回 False）。"""
    current_mode = normalize_runtime_approval_mode(current)
    target_mode = normalize_runtime_approval_mode(target)
    if current_mode is None or target_mode is None:
        return False
    return _APPROVAL_MODE_RANK[target_mode] > _APPROVAL_MODE_RANK[current_mode]


def _load_turn(raw: Any) -> tuple[int, str | None] | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="ignore")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        payload = json.loads(raw)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    try:
        epoch = int(payload.get("epoch") or 0)
    except Exception:
        return None
    base = normalize_runtime_approval_mode(payload.get("base"))
    return epoch, base


def _load_overlay(raw: Any) -> tuple[str, int] | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="ignore")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        payload = json.loads(raw)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    mode = normalize_runtime_approval_mode(payload.get("mode"))
    try:
        epoch = int(payload.get("epoch"))
    except Exception:
        return None
    if mode is None:
        return None
    return mode, epoch


class RuntimeApprovalModeStore:
    """Redis 优先、进程内存兜底的运行时审批模式表。"""

    def __init__(self) -> None:
        # 覆盖键 -> (mode, epoch, expires_at)
        self._memory_overlays: dict[str, tuple[str, int, float]] = {}
        # 轮次键 -> (epoch, base_mode, expires_at)
        self._memory_turns: dict[str, tuple[int, str | None, float]] = {}
        self._memory_lock = asyncio.Lock()

    # ---------------------------------------------------------------- helpers

    def _identity(
        self, user_id: Any, conversation_id: Any
    ) -> tuple[str, str] | None:
        try:
            resolved_user = require_user_id(user_id)
        except Exception:
            return None
        resolved_conversation = str(conversation_id or "").strip()
        if not resolved_conversation:
            return None
        return resolved_user, resolved_conversation

    def _keys(self, user_id: Any, conversation_id: Any) -> tuple[str, str] | None:
        identity = self._identity(user_id, conversation_id)
        if identity is None:
            return None
        resolved_user, resolved_conversation = identity
        prefix = memory_service.KEY_PREFIX
        return (
            RUNTIME_APPROVAL_MODE_KEY_TEMPLATE.format(
                prefix=prefix,
                user_id=resolved_user,
                conversation_id=resolved_conversation,
            ),
            RUNTIME_APPROVAL_TURN_KEY_TEMPLATE.format(
                prefix=prefix,
                user_id=resolved_user,
                conversation_id=resolved_conversation,
            ),
        )

    def key_for(self, user_id: Any, conversation_id: Any) -> str | None:
        keys = self._keys(user_id, conversation_id)
        return keys[0] if keys else None

    def _memory_turn_get(
        self, turn_key: str, *, now: float
    ) -> tuple[int, str | None, float] | None:
        entry = self._memory_turns.get(turn_key)
        if entry is None:
            return None
        if entry[2] <= now:
            self._memory_turns.pop(turn_key, None)
            return None
        return entry

    def _memory_overlay_get(
        self, key: str, *, now: float
    ) -> tuple[str, int, float] | None:
        entry = self._memory_overlays.get(key)
        if entry is None:
            return None
        if entry[2] <= now:
            self._memory_overlays.pop(key, None)
            return None
        return entry

    # ------------------------------------------------------------------ turn

    async def begin_turn(
        self, user_id: Any, conversation_id: Any, base_mode: Any = None
    ) -> int | None:
        """开始新一轮：epoch+1、记录本轮基准模式，并使上一轮的覆盖失效。"""
        keys = self._keys(user_id, conversation_id)
        if keys is None:
            return None
        overlay_key, turn_key = keys
        base = normalize_runtime_approval_mode(base_mode)

        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                raw = await redis.eval(
                    _BEGIN_TURN_SCRIPT,
                    2,
                    turn_key,
                    overlay_key,
                    base or "",
                    RUNTIME_APPROVAL_MODE_TTL_SECONDS,
                )
                parsed = _load_turn(raw)
                return parsed[0] if parsed else None
        except Exception as exc:  # pragma: no cover - Redis 异常走内存兜底
            logger.warning(
                "[RuntimeApprovalMode] Redis begin_turn failed, falling back to memory: %s",
                exc,
            )

        async with self._memory_lock:
            now = time.time()
            previous = self._memory_turn_get(turn_key, now=now)
            epoch = (previous[0] if previous else 0) + 1
            self._memory_turns[turn_key] = (
                epoch,
                base,
                now + RUNTIME_APPROVAL_MODE_TTL_SECONDS,
            )
            self._memory_overlays.pop(overlay_key, None)
            return epoch

    async def get_turn_base(self, user_id: Any, conversation_id: Any) -> str | None:
        keys = self._keys(user_id, conversation_id)
        if keys is None:
            return None
        _, turn_key = keys
        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                parsed = _load_turn(await redis.get(turn_key))
                return parsed[1] if parsed else None
        except Exception as exc:  # pragma: no cover - Redis 异常走内存兜底
            logger.warning(
                "[RuntimeApprovalMode] Redis turn lookup failed, falling back to memory: %s",
                exc,
            )
        async with self._memory_lock:
            parsed = self._memory_turn_get(turn_key, now=time.time())
            return parsed[1] if parsed else None

    # ----------------------------------------------------------------- write

    async def set(self, user_id: Any, conversation_id: Any, mode: Any) -> bool:
        """无条件写入当前轮覆盖（单测/初始化用；业务写入走 ``set_if_widening``）。"""
        normalized = normalize_runtime_approval_mode(mode)
        keys = self._keys(user_id, conversation_id)
        if normalized is None or keys is None:
            return False
        overlay_key, turn_key = keys

        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                parsed = _load_turn(await redis.get(turn_key))
                if parsed is None:
                    parsed = (0, None)
                    await redis.set(
                        turn_key,
                        json.dumps({"epoch": 0}),
                        ex=RUNTIME_APPROVAL_MODE_TTL_SECONDS,
                    )
                await redis.set(
                    overlay_key,
                    json.dumps({"mode": normalized, "epoch": parsed[0]}),
                    ex=RUNTIME_APPROVAL_MODE_TTL_SECONDS,
                )
                return True
        except Exception as exc:  # pragma: no cover - Redis 异常走内存兜底
            logger.warning(
                "[RuntimeApprovalMode] Redis set failed, falling back to memory: %s",
                exc,
            )

        async with self._memory_lock:
            now = time.time()
            parsed = self._memory_turn_get(turn_key, now=now)
            if parsed is None:
                self._memory_turns[turn_key] = (
                    0,
                    None,
                    now + RUNTIME_APPROVAL_MODE_TTL_SECONDS,
                )
                epoch = 0
            else:
                epoch = parsed[0]
            self._memory_overlays[overlay_key] = (
                normalized,
                epoch,
                now + RUNTIME_APPROVAL_MODE_TTL_SECONDS,
            )
            return True

    async def set_if_widening(
        self,
        user_id: Any,
        conversation_id: Any,
        mode: Any,
        *,
        from_mode: Any = None,
    ) -> tuple[bool, str | None]:
        """原子地「比较并写入」；返回 (是否写入, 最终生效模式)。

        最终生效模式在并发下可能仍是更宽松的一方（未写入时返回当前生效值）。
        """
        target = normalize_runtime_approval_mode(mode)
        keys = self._keys(user_id, conversation_id)
        if target is None or keys is None:
            return False, None
        overlay_key, turn_key = keys
        from_normalized = normalize_runtime_approval_mode(from_mode) or ""

        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                raw = await redis.eval(
                    _SET_IF_WIDENING_SCRIPT,
                    2,
                    overlay_key,
                    turn_key,
                    target,
                    from_normalized,
                    RUNTIME_APPROVAL_MODE_TTL_SECONDS,
                )
                if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                    applied = bool(int(raw[0] or 0))
                    effective = normalize_runtime_approval_mode(raw[1])
                    return applied, effective
                return False, None
        except Exception as exc:  # pragma: no cover - Redis 异常走内存兜底
            logger.warning(
                "[RuntimeApprovalMode] Redis set_if_widening failed, falling back to memory: %s",
                exc,
            )

        async with self._memory_lock:
            now = time.time()
            parsed = self._memory_turn_get(turn_key, now=now)
            if parsed is None:
                parsed = (0, None, now + RUNTIME_APPROVAL_MODE_TTL_SECONDS)
                self._memory_turns[turn_key] = parsed
            epoch, base, _ = parsed
            overlay = self._memory_overlay_get(overlay_key, now=now)
            current = (
                overlay[0] if overlay is not None and overlay[1] == epoch else None
            )
            bases = [
                b
                for b in (
                    normalize_runtime_approval_mode(from_normalized),
                    base,
                    current,
                )
                if b
            ]
            if not bases:
                return False, None
            if any(not is_approval_mode_widening(b, target) for b in bases):
                effective = current or base or normalize_runtime_approval_mode(from_normalized)
                return False, effective
            self._memory_overlays[overlay_key] = (
                target,
                epoch,
                now + RUNTIME_APPROVAL_MODE_TTL_SECONDS,
            )
            return True, target

    # ------------------------------------------------------------------ read

    async def get_active_mode(self, user_id: Any, conversation_id: Any) -> str | None:
        """当前轮生效的覆盖；轮次 epoch 不匹配（上一轮残留）一律视为无覆盖。"""
        keys = self._keys(user_id, conversation_id)
        if keys is None:
            return None
        overlay_key, turn_key = keys

        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                turn = _load_turn(await redis.get(turn_key))
                if turn is None:
                    return None
                overlay = _load_overlay(await redis.get(overlay_key))
                if overlay is None or overlay[1] != turn[0]:
                    return None
                return overlay[0]
        except Exception as exc:  # pragma: no cover - Redis 异常走内存兜底
            logger.warning(
                "[RuntimeApprovalMode] Redis lookup failed, falling back to memory: %s",
                exc,
            )

        async with self._memory_lock:
            now = time.time()
            turn = self._memory_turn_get(turn_key, now=now)
            if turn is None:
                return None
            overlay = self._memory_overlay_get(overlay_key, now=now)
            if overlay is None or overlay[1] != turn[0]:
                return None
            return overlay[0]

    async def get(self, user_id: Any, conversation_id: Any) -> str | None:
        """兼容旧调用：等价于当前轮生效的覆盖。"""
        return await self.get_active_mode(user_id, conversation_id)

    async def clear(self, user_id: Any, conversation_id: Any) -> None:
        """只清覆盖、不动轮次基准；下一个 begin_turn 也会原子地清掉覆盖。"""
        keys = self._keys(user_id, conversation_id)
        if keys is None:
            return
        overlay_key, _ = keys

        async with self._memory_lock:
            self._memory_overlays.pop(overlay_key, None)
        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                await redis.delete(overlay_key)
        except Exception as exc:  # pragma: no cover - Redis 异常不影响清理
            logger.warning("[RuntimeApprovalMode] Redis clear failed: %s", exc)

    def clear_all(self) -> None:
        """仅测试用：清空进程内存兜底。"""
        self._memory_overlays.clear()
        self._memory_turns.clear()


runtime_approval_modes = RuntimeApprovalModeStore()


async def resolve_runtime_approval_mode(
    default_mode: Any,
    user_id: Any,
    conversation_id: Any,
    *,
    parent_conversation_id: Any = None,
) -> str:
    """本轮生效的审批模式：本会话覆盖 → 父会话覆盖 → 实例固化值。

    子智能体（委派）的工具实例带的是子会话 id，用户的切换写在父会话上，所以沿
    委派关系再查一次父会话；都读不到时回退到实例固化值（fail-closed）。
    """
    candidates: list[Any] = [conversation_id]
    if parent_conversation_id:
        candidates.append(parent_conversation_id)
    for candidate in candidates:
        override = await runtime_approval_modes.get(user_id, candidate)
        if override:
            return override

    normalized_default = normalize_runtime_approval_mode(default_mode)
    return normalized_default or "ask"


__all__ = [
    "RUNTIME_APPROVAL_MODE_TTL_SECONDS",
    "RuntimeApprovalModeStore",
    "is_approval_mode_widening",
    "normalize_runtime_approval_mode",
    "resolve_runtime_approval_mode",
    "runtime_approval_modes",
]
