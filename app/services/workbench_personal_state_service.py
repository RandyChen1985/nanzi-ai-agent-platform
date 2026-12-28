"""工作台「今日关键待办」「专注与里程碑」的卡片级状态（Redis）。

状态按 user id + widget id 隔离：待办和里程碑存 Hash（字段级写入，避免多标签页
整份覆盖）；专注计时状态存 JSON 并用 WATCH/MULTI 做读改写，浏览器仅按 ends_at
计算显示。user id 永远由 API 从登录态给，客户端只传 widget id。
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Iterable, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import WatchError

logger = logging.getLogger(__name__)

MAX_PERSONAL_TODOS = 50
MAX_PERSONAL_MILESTONES = 10
MAX_TODO_TEXT_CHARS = 200
MAX_MILESTONE_TITLE_CHARS = 48
MIN_FOCUS_MINUTES = 5
MAX_FOCUS_MINUTES = 90
DEFAULT_FOCUS_MINUTES = 25
FOCUS_CAS_ATTEMPTS = 5
MAX_WIDGET_ID_CHARS = 64
PERSONAL_STATE_ACTIVE_TTL_SECONDS = 180 * 86400
PERSONAL_STATE_EXPIRE_TTL_SECONDS = 7 * 86400

WIDGET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TODO_ID_RE = WIDGET_ID_RE
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

FOCUS_ACTION_KINDS = {
    "focus_start",
    "focus_pause",
    "focus_reset",
    "focus_set_duration",
}
TODO_ACTION_KINDS = {"add_todo", "toggle_todo", "delete_todo"}
MILESTONE_ACTION_KINDS = {"add_milestone", "delete_milestone"}


class WorkbenchPersonalStateValidationError(ValueError):
    """个人工作台数据不合法。"""


class WorkbenchPersonalStateConflictError(Exception):
    """个人工作台状态并发更新冲突（WATCH/MULTI 重试耗尽）。"""


class WorkbenchPersonalStateAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget_id: str = Field(min_length=1, max_length=MAX_WIDGET_ID_CHARS)
    kind: Literal[
        "add_todo",
        "toggle_todo",
        "delete_todo",
        "add_milestone",
        "delete_milestone",
        "focus_start",
        "focus_pause",
        "focus_reset",
        "focus_set_duration",
    ]
    id: Optional[str] = Field(default=None, max_length=64)
    text: Optional[str] = Field(default=None, max_length=MAX_TODO_TEXT_CHARS)
    done: Optional[bool] = None
    title: Optional[str] = Field(default=None, max_length=MAX_MILESTONE_TITLE_CHARS)
    target_date: Optional[str] = Field(default=None, max_length=10)
    minutes: Optional[int] = Field(
        default=None,
        ge=MIN_FOCUS_MINUTES,
        le=MAX_FOCUS_MINUTES,
    )


def _validated_widget_id(raw: Optional[str]) -> str:
    widget_id = (raw or "").strip()
    if not widget_id:
        raise WorkbenchPersonalStateValidationError("缺少工作台组件 ID")
    if len(widget_id) > MAX_WIDGET_ID_CHARS:
        raise WorkbenchPersonalStateValidationError(
            f"工作台组件 ID 不能超过 {MAX_WIDGET_ID_CHARS} 个字符"
        )
    if not WIDGET_ID_RE.match(widget_id):
        raise WorkbenchPersonalStateValidationError("工作台组件 ID 格式无效")
    return widget_id


def _todos_key(user_id: int, widget_id: str) -> str:
    return f"agent:workbench:personal:todos:{int(user_id)}:{widget_id}"


def _milestones_key(user_id: int, widget_id: str) -> str:
    return f"agent:workbench:personal:milestones:{int(user_id)}:{widget_id}"


def _focus_key(user_id: int, widget_id: str) -> str:
    return f"agent:workbench:personal:focus:{int(user_id)}:{widget_id}"


def _decode(value: Any) -> Optional[str]:
    if value is None:
        return None
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _now_ms(now_ms: Optional[int]) -> int:
    return int(time.time() * 1000) if now_ms is None else int(now_ms)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def _validated_item_id(raw: Optional[str], prefix: str) -> str:
    item_id = (raw or "").strip()
    if not item_id:
        return _new_id(prefix)
    if not WIDGET_ID_RE.match(item_id):
        raise WorkbenchPersonalStateValidationError("ID 格式无效")
    return item_id


def _validated_existing_item_id(raw: Optional[str], missing_message: str) -> str:
    item_id = (raw or "").strip()
    if not item_id:
        raise WorkbenchPersonalStateValidationError(missing_message)
    if not WIDGET_ID_RE.match(item_id):
        raise WorkbenchPersonalStateValidationError("ID 格式无效")
    return item_id


def _validated_todo_text(raw: Optional[str]) -> str:
    text = (raw or "").strip()
    if not text:
        raise WorkbenchPersonalStateValidationError("待办内容不能为空")
    if len(text) > MAX_TODO_TEXT_CHARS:
        raise WorkbenchPersonalStateValidationError(
            f"待办内容不能超过 {MAX_TODO_TEXT_CHARS} 个字符"
        )
    return text


def _validated_milestone_title(raw: Optional[str]) -> str:
    title = (raw or "").strip()
    if not title:
        raise WorkbenchPersonalStateValidationError("里程碑标题不能为空")
    if len(title) > MAX_MILESTONE_TITLE_CHARS:
        raise WorkbenchPersonalStateValidationError(
            f"里程碑标题不能超过 {MAX_MILESTONE_TITLE_CHARS} 个字符"
        )
    return title


def _validated_target_date(raw: Optional[str]) -> str:
    target_date = (raw or "").strip()
    if not DATE_RE.match(target_date):
        raise WorkbenchPersonalStateValidationError("里程碑日期格式应为 YYYY-MM-DD")
    try:
        datetime.strptime(target_date, "%Y-%m-%d")
    except ValueError as exc:
        raise WorkbenchPersonalStateValidationError("里程碑日期无效") from exc
    return target_date


def _parse_json_object(raw: Any) -> Optional[Dict[str, Any]]:
    text = _decode(raw)
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_todos(raw_hash: Dict[Any, Any]) -> List[Dict[str, Any]]:
    todos: List[Dict[str, Any]] = []
    for raw_id, raw_value in raw_hash.items():
        item_id = _decode(raw_id) or ""
        data = _parse_json_object(raw_value)
        if not item_id or data is None:
            continue
        text = str(data.get("text") or "").strip()[:MAX_TODO_TEXT_CHARS]
        if not text:
            continue
        todos.append(
            {
                "id": item_id,
                "text": text,
                "done": bool(data.get("done", False)),
                "created_at": _as_int(data.get("created_at")),
            }
        )
    todos.sort(key=lambda item: (-item["created_at"], item["id"]))
    return todos


def _normalize_milestones(raw_hash: Dict[Any, Any]) -> List[Dict[str, Any]]:
    milestones: List[Dict[str, Any]] = []
    for raw_id, raw_value in raw_hash.items():
        item_id = _decode(raw_id) or ""
        data = _parse_json_object(raw_value)
        if not item_id or data is None:
            continue
        title = str(data.get("title") or "").strip()[:MAX_MILESTONE_TITLE_CHARS]
        target_date = str(data.get("target_date") or "")
        if not title or not DATE_RE.match(target_date):
            continue
        try:
            datetime.strptime(target_date, "%Y-%m-%d")
        except ValueError:
            continue
        milestones.append(
            {
                "id": item_id,
                "title": title,
                "target_date": target_date,
                "created_at": _as_int(data.get("created_at")),
            }
        )
    milestones.sort(key=lambda item: (item["created_at"], item["target_date"], item["id"]))
    return milestones


def _default_focus_state() -> Dict[str, Any]:
    return {
        "duration_minutes": DEFAULT_FOCUS_MINUTES,
        "remaining_seconds": DEFAULT_FOCUS_MINUTES * 60,
        "ends_at": None,
        "updated_at": 0,
    }


def _normalize_focus_state(raw: Any) -> Dict[str, Any]:
    data = raw if isinstance(raw, dict) else _parse_json_object(raw)
    if data is None:
        return _default_focus_state()
    try:
        duration = int(data.get("duration_minutes", DEFAULT_FOCUS_MINUTES))
    except (TypeError, ValueError):
        duration = DEFAULT_FOCUS_MINUTES
    duration = max(MIN_FOCUS_MINUTES, min(MAX_FOCUS_MINUTES, duration))
    try:
        remaining = int(data.get("remaining_seconds", duration * 60))
    except (TypeError, ValueError):
        remaining = duration * 60
    remaining = max(0, min(duration * 60, remaining))
    ends_at_raw = data.get("ends_at")
    try:
        ends_at = int(ends_at_raw) if ends_at_raw is not None else None
    except (TypeError, ValueError):
        ends_at = None
    return {
        "duration_minutes": duration,
        "remaining_seconds": remaining,
        "ends_at": ends_at,
        "updated_at": _as_int(data.get("updated_at")),
    }


def _focus_view(state: Dict[str, Any], now_ms: int) -> Dict[str, Any]:
    duration = int(state["duration_minutes"])
    ends_at = state.get("ends_at")
    if ends_at is not None:
        remaining = max(0, math.ceil((int(ends_at) - now_ms) / 1000))
        running = remaining > 0
        return {
            "duration_minutes": duration,
            "remaining_seconds": remaining,
            "running": running,
            "finished": not running,
            "ends_at": int(ends_at),
            "updated_at": int(state.get("updated_at") or 0),
        }
    remaining = max(0, min(duration * 60, int(state["remaining_seconds"])))
    return {
        "duration_minutes": duration,
        "remaining_seconds": remaining,
        "running": False,
        "finished": remaining <= 0,
        "ends_at": None,
        "updated_at": int(state.get("updated_at") or 0),
    }


async def get_personal_state(
    redis: Any,
    *,
    user_id: int,
    widget_id: str,
    now_ms: Optional[int] = None,
) -> Dict[str, Any]:
    widget_key = _validated_widget_id(widget_id)
    now = _now_ms(now_ms)
    async with redis.pipeline(transaction=False) as pipe:
        pipe.hgetall(_todos_key(user_id, widget_key))
        pipe.hgetall(_milestones_key(user_id, widget_key))
        pipe.get(_focus_key(user_id, widget_key))
        raw_todos, raw_milestones, raw_focus = await pipe.execute()
    focus_state = _normalize_focus_state(raw_focus)
    return {
        "todos": _normalize_todos(raw_todos or {}),
        "milestones": _normalize_milestones(raw_milestones or {}),
        "focus": _focus_view(focus_state, now),
        "server_now_ms": now,
    }


async def _set_personal_widgets_ttl(
    redis: Any,
    user_id: int,
    widget_ids: Iterable[str],
    ttl_seconds: int,
) -> None:
    if redis is None:
        return
    valid_ids = [
        wid
        for raw in widget_ids
        if (wid := str(raw or "").strip()) and WIDGET_ID_RE.match(wid)
    ]
    if not valid_ids:
        return
    ttl = max(1, int(ttl_seconds))
    try:
        async with redis.pipeline(transaction=False) as pipe:
            for wid in valid_ids:
                pipe.expire(_todos_key(user_id, wid), ttl)
                pipe.expire(_milestones_key(user_id, wid), ttl)
                pipe.expire(_focus_key(user_id, wid), ttl)
            await pipe.execute()
    except Exception as exc:
        logger.warning(
            "更新工作台个人卡片 Redis TTL 失败 user_id=%s widgets=%s ttl=%s: %s",
            user_id,
            valid_ids,
            ttl,
            exc,
        )


async def mark_personal_widgets_expiring(
    redis: Any,
    user_id: int,
    widget_ids: Iterable[str],
    ttl_seconds: int = PERSONAL_STATE_EXPIRE_TTL_SECONDS,
) -> None:
    """best-effort 为已从布局移除的个人卡片键设置短期过期（默认 7 天）。"""
    await _set_personal_widgets_ttl(redis, user_id, widget_ids, ttl_seconds)


async def restore_personal_widgets_ttl(
    redis: Any,
    user_id: int,
    widget_ids: Iterable[str],
    ttl_seconds: int = PERSONAL_STATE_ACTIVE_TTL_SECONDS,
) -> None:
    """best-effort 为重新出现于布局的个人卡片键恢复活跃长 TTL（默认 180 天）。"""
    await _set_personal_widgets_ttl(redis, user_id, widget_ids, ttl_seconds)


async def _add_hash_item_atomically(
    redis: Any,
    *,
    key: str,
    item_id: str,
    value: str,
    max_items: int,
    limit_message: str,
    conflict_label: str,
) -> None:
    """WATCH/MULTI 原子完成「已存在则幂等，否则判上限后新增」的读改写。

    HLEN 与 HSETNX 分开执行时，多个标签页可以让两次检查都看到 49 条，最后都
    写入成功。这里把读取和写入放进同一段 WATCH 事务里：任一并发写者改动同一
    Hash 都会让 EXEC 失败并重试；重试时先查字段是否存在，再查上限，确保满额
    时的同 id 幂等重试不会被误判为超限。
    """
    for _ in range(FOCUS_CAS_ATTEMPTS):
        try:
            async with redis.pipeline(transaction=True) as pipe:
                await pipe.watch(key)
                if await pipe.hget(key, item_id) is not None:
                    # 同 id 重复提交（网络重试）不覆盖已有项，即使当前已经满额。
                    return
                if int(await pipe.hlen(key) or 0) >= max_items:
                    raise WorkbenchPersonalStateValidationError(limit_message)
                pipe.multi()
                pipe.hsetnx(key, item_id, value)
                pipe.expire(key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                await pipe.execute()
                return
        except WatchError:
            continue
    raise WorkbenchPersonalStateConflictError(
        f"{conflict_label}正被并发更新，请稍后重试"
    )


async def _apply_todo_action(
    redis: Any,
    *,
    user_id: int,
    widget_id: str,
    action: WorkbenchPersonalStateAction,
    now_ms: int,
) -> None:
    key = _todos_key(user_id, widget_id)
    kind = action.kind
    if kind == "add_todo":
        text = _validated_todo_text(action.text)
        item_id = _validated_item_id(action.id, "todo")
        value = json.dumps(
            {"text": text, "done": False, "created_at": now_ms},
            ensure_ascii=False,
        )
        await _add_hash_item_atomically(
            redis,
            key=key,
            item_id=item_id,
            value=value,
            max_items=MAX_PERSONAL_TODOS,
            limit_message=f"最多保留 {MAX_PERSONAL_TODOS} 条待办",
            conflict_label="待办",
        )
        return
    item_id = _validated_existing_item_id(action.id, "缺少待办 ID")
    if kind == "toggle_todo":
        if action.done is None:
            raise WorkbenchPersonalStateValidationError("缺少待办完成状态")
        for _ in range(FOCUS_CAS_ATTEMPTS):
            try:
                async with redis.pipeline(transaction=True) as pipe:
                    await pipe.watch(key)
                    raw = await pipe.hget(key, item_id)
                    data = _parse_json_object(raw)
                    if data is None:
                        # 字段在 HGET 与 HSET 之间被删除：返回成功但不写回旧值。
                        return
                    data["done"] = bool(action.done)
                    pipe.multi()
                    pipe.hset(key, item_id, json.dumps(data, ensure_ascii=False))
                    pipe.expire(key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                    await pipe.execute()
                    return
            except WatchError:
                continue
        raise WorkbenchPersonalStateConflictError("待办正被并发更新，请稍后重试")
    if kind == "delete_todo":
        await redis.hdel(key, item_id)
        await redis.expire(key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)


async def _apply_milestone_action(
    redis: Any,
    *,
    user_id: int,
    widget_id: str,
    action: WorkbenchPersonalStateAction,
    now_ms: int,
) -> None:
    key = _milestones_key(user_id, widget_id)
    if action.kind == "add_milestone":
        title = _validated_milestone_title(action.title)
        target_date = _validated_target_date(action.target_date)
        item_id = _validated_item_id(action.id, "ms")
        value = json.dumps(
            {"title": title, "target_date": target_date, "created_at": now_ms},
            ensure_ascii=False,
        )
        await _add_hash_item_atomically(
            redis,
            key=key,
            item_id=item_id,
            value=value,
            max_items=MAX_PERSONAL_MILESTONES,
            limit_message=f"最多保留 {MAX_PERSONAL_MILESTONES} 个里程碑",
            conflict_label="里程碑",
        )
        return
    item_id = _validated_existing_item_id(action.id, "缺少里程碑 ID")
    await redis.hdel(key, item_id)
    await redis.expire(key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)


def _mutate_focus_state(
    state: Dict[str, Any], *, kind: str, now_ms: int, action: WorkbenchPersonalStateAction
) -> None:
    view = _focus_view(state, now_ms)
    if kind == "focus_start":
        if view["running"]:
            return
        remaining = int(view["remaining_seconds"])
        if remaining <= 0:
            remaining = int(state["duration_minutes"]) * 60
        state["remaining_seconds"] = remaining
        state["ends_at"] = now_ms + remaining * 1000
    elif kind == "focus_pause":
        if state.get("ends_at") is not None:
            state["remaining_seconds"] = int(view["remaining_seconds"])
            state["ends_at"] = None
    elif kind == "focus_reset":
        state["ends_at"] = None
        state["remaining_seconds"] = int(state["duration_minutes"]) * 60
    elif kind == "focus_set_duration":
        if view["running"]:
            raise WorkbenchPersonalStateValidationError("专注计时正在运行，请先暂停后再修改时长")
        if action.minutes is None:
            raise WorkbenchPersonalStateValidationError("缺少专注时长")
        state["duration_minutes"] = int(action.minutes)
        state["remaining_seconds"] = int(action.minutes) * 60
        state["ends_at"] = None
    state["updated_at"] = now_ms


async def _apply_focus_action(
    redis: Any,
    *,
    user_id: int,
    widget_id: str,
    action: WorkbenchPersonalStateAction,
    now_ms: int,
) -> None:
    key = _focus_key(user_id, widget_id)
    for _ in range(FOCUS_CAS_ATTEMPTS):
        try:
            async with redis.pipeline(transaction=True) as pipe:
                await pipe.watch(key)
                raw = await pipe.get(key)
                state = _normalize_focus_state(raw)
                if (
                    action.kind == "focus_set_duration"
                    and action.minutes is not None
                    and int(action.minutes) == int(state["duration_minutes"])
                ):
                    # 同值重试直接成功返回，不写 Redis、不重置剩余秒数；即使
                    # 计时正在运行也不应报「请先暂停」（旧客户端重复提交防御）。
                    return
                _mutate_focus_state(
                    state, kind=action.kind, now_ms=now_ms, action=action
                )
                pipe.multi()
                pipe.set(key, json.dumps(state, ensure_ascii=False))
                pipe.expire(key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                await pipe.execute()
                return
        except WatchError:
            continue
    raise WorkbenchPersonalStateConflictError("专注计时正被并发更新，请稍后重试")


async def apply_personal_action(
    redis: Any,
    *,
    user_id: int,
    action: WorkbenchPersonalStateAction | Dict[str, Any],
    now_ms: Optional[int] = None,
) -> Dict[str, Any]:
    payload = (
        action
        if isinstance(action, WorkbenchPersonalStateAction)
        else WorkbenchPersonalStateAction.model_validate(action)
    )
    widget_id = _validated_widget_id(payload.widget_id)
    now = _now_ms(now_ms)
    if payload.kind in TODO_ACTION_KINDS:
        await _apply_todo_action(
            redis, user_id=user_id, widget_id=widget_id, action=payload, now_ms=now
        )
    elif payload.kind in MILESTONE_ACTION_KINDS:
        await _apply_milestone_action(
            redis, user_id=user_id, widget_id=widget_id, action=payload, now_ms=now
        )
    elif payload.kind in FOCUS_ACTION_KINDS:
        await _apply_focus_action(
            redis, user_id=user_id, widget_id=widget_id, action=payload, now_ms=now
        )
    else:  # pragma: no cover - Literal 已在模型校验拦截
        raise WorkbenchPersonalStateValidationError("不支持的待办/专注动作")
    return await get_personal_state(
        redis, user_id=user_id, widget_id=widget_id, now_ms=now
    )
