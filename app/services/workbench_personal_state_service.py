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
from typing import Any, Dict, Iterable, List, Literal, NamedTuple, Optional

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
# 个人卡片归属缓存仅作热路径加速；即使极端故障未同步删键，5 分钟内也会自然过期回源 DB。
PERSONAL_LAYOUT_WIDGETS_CACHE_TTL_SECONDS = 300
PERSONAL_LAYOUT_VERSION_TTL_SECONDS = 180 * 86400
PERSONAL_WIDGET_TYPES = frozenset({"notes", "focus_countdown"})
_PERSONAL_LEGACY_FAMILIES = ("todos", "milestones", "focus")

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


def _legacy_migrated_key(user_id: int, widget_id: str, family: str) -> str:
    """旧布局 config 一次性迁移标记；带 TTL，随卡片移除/重新出现一起续期或过期。"""
    return f"agent:workbench:personal:legacy-migrated:{family}:{int(user_id)}:{widget_id}"


def _layout_widgets_cache_key(user_id: int) -> str:
    """当前布局内个人卡片 id -> type 的缓存，供个人状态接口做 O(1) 归属校验。"""
    return f"agent:workbench:personal:layout-widgets:{int(user_id)}"


def _layout_version_key(user_id: int) -> str:
    """布局状态高水位版本；保证提交后的异步同步与缓存回填不能回退。"""
    return f"agent:workbench:personal:layout-version:{int(user_id)}"


class PersonalWidgetLayoutCache(NamedTuple):
    version: tuple[int, int]
    widget_types: Dict[str, str]


def _normalize_layout_state_version(value: Any) -> Optional[tuple[int, int]]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    row_id, revision = value
    if (
        isinstance(row_id, bool)
        or isinstance(revision, bool)
        or not isinstance(row_id, int)
        or not isinstance(revision, int)
        or row_id < 0
        or revision < 0
    ):
        return None
    return int(row_id), int(revision)


def _parse_layout_state_version(raw: Any) -> Optional[tuple[int, int]]:
    text = _decode(raw)
    if not text:
        return None
    try:
        return _normalize_layout_state_version(json.loads(text))
    except (TypeError, ValueError):
        return None


def _layout_cache_payload(
    version: tuple[int, int], widget_types: Dict[str, str]
) -> str:
    return json.dumps(
        {
            "version": [int(version[0]), int(version[1])],
            "widgets": {
                str(k): str(v)
                for k, v in widget_types.items()
                if v in PERSONAL_WIDGET_TYPES
            },
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _parse_layout_cache_snapshot(raw: Any) -> Optional[PersonalWidgetLayoutCache]:
    text = _decode(raw)
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    version = _normalize_layout_state_version(parsed.get("version"))
    widgets = parsed.get("widgets")
    if version is None or not isinstance(widgets, dict):
        return None
    return PersonalWidgetLayoutCache(
        version=version,
        widget_types={
            str(widget_id): str(widget_type)
            for widget_id, widget_type in widgets.items()
            if str(widget_type) in PERSONAL_WIDGET_TYPES
        },
    )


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
    text = (raw or "").replace("\x00", "").strip()
    if not text:
        raise WorkbenchPersonalStateValidationError("待办内容不能为空")
    if len(text) > MAX_TODO_TEXT_CHARS:
        raise WorkbenchPersonalStateValidationError(
            f"待办内容不能超过 {MAX_TODO_TEXT_CHARS} 个字符"
        )
    return text


def _validated_milestone_title(raw: Optional[str]) -> str:
    title = (raw or "").replace("\x00", "").strip()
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
        text = str(data.get("text") or "").replace("\x00", "").strip()[:MAX_TODO_TEXT_CHARS]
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
        title = str(data.get("title") or "").replace("\x00", "").strip()[:MAX_MILESTONE_TITLE_CHARS]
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
                for family in _PERSONAL_LEGACY_FAMILIES:
                    pipe.expire(_legacy_migrated_key(user_id, wid, family), ttl)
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


def _queue_personal_widget_ttl(pipe: Any, user_id: int, widget_id: str, ttl: int) -> None:
    pipe.expire(_todos_key(user_id, widget_id), ttl)
    pipe.expire(_milestones_key(user_id, widget_id), ttl)
    pipe.expire(_focus_key(user_id, widget_id), ttl)
    for family in _PERSONAL_LEGACY_FAMILIES:
        pipe.expire(_legacy_migrated_key(user_id, widget_id, family), ttl)


async def _write_personal_widget_layout_state(
    redis: Any,
    user_id: int,
    *,
    version: tuple[int, int],
    widget_types: Dict[str, str],
    removed_widget_ids: Iterable[str],
    refresh_ttls: bool,
    failure_message: str,
) -> bool:
    normalized_version = _normalize_layout_state_version(version)
    if normalized_version is None:
        raise WorkbenchPersonalStateValidationError("布局状态版本无效")
    cache_key = _layout_widgets_cache_key(user_id)
    version_key = _layout_version_key(user_id)
    payload = _layout_cache_payload(normalized_version, widget_types)
    current_widget_ids = {
        str(widget_id)
        for widget_id, widget_type in widget_types.items()
        if widget_type in PERSONAL_WIDGET_TYPES
    }
    removed = {
        str(widget_id)
        for widget_id in removed_widget_ids
        if str(widget_id) and str(widget_id) not in current_widget_ids
    }

    for _ in range(FOCUS_CAS_ATTEMPTS):
        try:
            async with redis.pipeline(transaction=True) as pipe:
                await pipe.watch(version_key, cache_key)
                current_gate = _parse_layout_state_version(await pipe.get(version_key))
                cached_snapshot = _parse_layout_cache_snapshot(await pipe.get(cache_key))
                known_versions = [
                    candidate
                    for candidate in (
                        current_gate,
                        cached_snapshot.version if cached_snapshot is not None else None,
                    )
                    if candidate is not None
                ]
                current_version = (
                    max(known_versions) if known_versions else None
                )
                if current_version is not None and normalized_version < current_version:
                    return False
                pipe.multi()
                pipe.set(
                    version_key,
                    json.dumps(list(normalized_version), separators=(",", ":")),
                    ex=PERSONAL_LAYOUT_VERSION_TTL_SECONDS,
                )
                pipe.set(
                    cache_key,
                    payload,
                    ex=PERSONAL_LAYOUT_WIDGETS_CACHE_TTL_SECONDS,
                )
                if refresh_ttls:
                    for widget_id in current_widget_ids:
                        _queue_personal_widget_ttl(
                            pipe,
                            user_id,
                            widget_id,
                            PERSONAL_STATE_ACTIVE_TTL_SECONDS,
                        )
                    for widget_id in removed:
                        _queue_personal_widget_ttl(
                            pipe,
                            user_id,
                            widget_id,
                            PERSONAL_STATE_EXPIRE_TTL_SECONDS,
                        )
                await pipe.execute()
                return True
        except WatchError:
            continue
    raise WorkbenchPersonalStateConflictError(failure_message)


async def sync_personal_widget_layout_state(
    redis: Any,
    user_id: int,
    *,
    version: tuple[int, int],
    widget_types: Dict[str, str],
    removed_widget_ids: Iterable[str] = (),
) -> bool:
    """按单调布局版本同步个人卡片 TTL 与 id -> type 缓存。

    版本采用 (layout 行自增 id, revision)：同一行内 revision 递增；重置删除行后用
    旧行 id + (revision + 1) 作为墓碑版本，下一次首次保存的新行 id 必然更大。因此保存、
    重置、删除后重建之间的版本仍保持单调。相同的版本允许幂等重试，旧版本直接拒绝。
    """
    if redis is None:
        return False
    return await _write_personal_widget_layout_state(
        redis,
        user_id,
        version=version,
        widget_types=widget_types,
        removed_widget_ids=removed_widget_ids,
        refresh_ttls=True,
        failure_message="工作台个人卡片状态版本发生并发冲突，请稍后重试",
    )


async def invalidate_personal_widget_layout_cache(
    redis: Any,
    user_id: int,
) -> None:
    """删除个人卡片 id -> type 缓存，强制下次请求回源数据库。"""
    if redis is None:
        return
    try:
        await redis.delete(_layout_widgets_cache_key(user_id))
    except Exception:
        logger.warning(
            "删除工作台个人卡片归属缓存失败 user_id=%s", user_id, exc_info=True
        )


async def get_cached_personal_widget_layout_snapshot(
    redis: Any,
    user_id: int,
) -> Optional[PersonalWidgetLayoutCache]:
    """读取当前版本的个人卡片映射；缓存版本落后于高水位时视为未命中。"""
    if redis is None:
        return None
    try:
        async with redis.pipeline(transaction=False) as pipe:
            pipe.get(_layout_version_key(user_id))
            pipe.get(_layout_widgets_cache_key(user_id))
            raw_gate, raw_cache = await pipe.execute()
    except Exception:
        return None
    gate_version = _parse_layout_state_version(raw_gate)
    snapshot = _parse_layout_cache_snapshot(raw_cache)
    if gate_version is None or snapshot is None or snapshot.version != gate_version:
        return None
    return snapshot


CacheWriteStatus = Literal["written", "stale", "unavailable"]


async def cache_personal_widget_layout_types_with_status(
    redis: Any,
    user_id: int,
    widget_types: Dict[str, str],
    *,
    version: tuple[int, int],
) -> CacheWriteStatus:
    """按单调版本门控回填个人卡片映射，区分已写入 / 版本落后被拒 / Redis 故障。"""
    if redis is None:
        return "unavailable"
    try:
        written = await _write_personal_widget_layout_state(
            redis,
            user_id,
            version=version,
            widget_types=widget_types,
            removed_widget_ids=(),
            refresh_ttls=False,
            failure_message="缓存工作台个人卡片布局映射时版本冲突",
        )
        return "written" if written else "stale"
    except WorkbenchPersonalStateConflictError as exc:
        logger.warning(
            "缓存工作台个人卡片布局映射发生并发冲突 user_id=%s: %s", user_id, exc
        )
        return "stale"
    except Exception as exc:
        logger.warning(
            "缓存工作台个人卡片布局映射失败 user_id=%s: %s", user_id, exc
        )
        return "unavailable"


async def cache_personal_widget_layout_types(
    redis: Any,
    user_id: int,
    widget_types: Dict[str, str],
    *,
    version: tuple[int, int],
) -> bool:
    """仅在版本不旧于当前高水位时写缓存，返回是否真正写入。"""
    return (
        await cache_personal_widget_layout_types_with_status(
            redis, user_id, widget_types, version=version
        )
        == "written"
    )


async def get_cached_personal_widget_layout_types(
    redis: Any,
    user_id: int,
) -> Optional[Dict[str, str]]:
    snapshot = await get_cached_personal_widget_layout_snapshot(redis, user_id)
    return snapshot.widget_types if snapshot is not None else None


def _legacy_bounded_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        if isinstance(value, bool):
            return default
        elif isinstance(value, float) and not math.isfinite(value):
            return default
        else:
            number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, number))


def _legacy_unique_id(raw: Any, prefix: str, index: int, seen: set[str]) -> str:
    candidate = str(raw).strip() if raw is not None else ""
    if not candidate or not WIDGET_ID_RE.match(candidate):
        candidate = f"{prefix}-{index + 1}"
    base = candidate
    suffix = 2
    while candidate in seen:
        suffix_text = f"-{suffix}"
        candidate = f"{base[:MAX_WIDGET_ID_CHARS - len(suffix_text)]}{suffix_text}"
        suffix += 1
    seen.add(candidate)
    return candidate


def _legacy_todo_fields(config: Dict[str, Any], *, now_ms: int) -> List[tuple[str, str]]:
    raw_items = config.get("items")
    if not isinstance(raw_items, list):
        return []
    fields: List[tuple[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_items):
        if len(fields) >= MAX_PERSONAL_TODOS:
            break
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").replace("\x00", "").strip()[:MAX_TODO_TEXT_CHARS]
        if not text:
            continue
        item_id = _legacy_unique_id(item.get("id"), "legacy-todo", index, seen)
        value = json.dumps(
            {
                "text": text,
                "done": bool(item.get("done", False)),
                "created_at": now_ms - index,
            },
            ensure_ascii=False,
        )
        fields.append((item_id, value))
    return fields


def _legacy_milestone_fields(config: Dict[str, Any], *, now_ms: int) -> List[tuple[str, str]]:
    raw_items = config.get("milestones")
    if not isinstance(raw_items, list):
        return []
    fields: List[tuple[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_items):
        if len(fields) >= MAX_PERSONAL_MILESTONES:
            break
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").replace("\x00", "").strip()[:MAX_MILESTONE_TITLE_CHARS]
        target_date = str(item.get("target_date") or "").strip()
        if not title or not DATE_RE.match(target_date):
            continue
        try:
            datetime.strptime(target_date, "%Y-%m-%d")
        except ValueError:
            continue
        item_id = _legacy_unique_id(item.get("id"), "legacy-ms", index, seen)
        value = json.dumps(
            {
                "title": title,
                "target_date": target_date,
                "created_at": now_ms + index,
            },
            ensure_ascii=False,
        )
        fields.append((item_id, value))
    return fields


async def _migrate_hash_family(
    redis: Any,
    *,
    key: str,
    marker_key: str,
    fields: List[tuple[str, str]],
) -> bool:
    if not fields:
        return False
    for _ in range(FOCUS_CAS_ATTEMPTS):
        try:
            async with redis.pipeline(transaction=True) as pipe:
                await pipe.watch(key, marker_key)
                if await pipe.get(marker_key) is not None:
                    return False
                if int(await pipe.hlen(key) or 0) > 0:
                    pipe.multi()
                    pipe.set(marker_key, "1")
                    pipe.expire(marker_key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                    await pipe.execute()
                    return False
                pipe.multi()
                for field, value in fields:
                    pipe.hset(key, field, value)
                pipe.expire(key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                pipe.set(marker_key, "1")
                pipe.expire(marker_key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                await pipe.execute()
                return True
        except WatchError:
            continue
    raise WorkbenchPersonalStateConflictError(
        "旧版个人卡片数据正在被并发迁移，请稍后重试"
    )


async def _migrate_string_family(
    redis: Any,
    *,
    key: str,
    marker_key: str,
    value: str,
) -> bool:
    for _ in range(FOCUS_CAS_ATTEMPTS):
        try:
            async with redis.pipeline(transaction=True) as pipe:
                await pipe.watch(key, marker_key)
                if await pipe.get(marker_key) is not None:
                    return False
                if await pipe.get(key) is not None:
                    pipe.multi()
                    pipe.set(marker_key, "1")
                    pipe.expire(marker_key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                    await pipe.execute()
                    return False
                pipe.multi()
                pipe.set(key, value)
                pipe.expire(key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                pipe.set(marker_key, "1")
                pipe.expire(marker_key, PERSONAL_STATE_ACTIVE_TTL_SECONDS)
                await pipe.execute()
                return True
        except WatchError:
            continue
    raise WorkbenchPersonalStateConflictError(
        "旧版个人卡片数据正在被并发迁移，请稍后重试"
    )


async def migrate_legacy_personal_widget_config(
    redis: Any,
    *,
    user_id: int,
    widget_id: str,
    widget_type: str,
    legacy_config: Any,
    now_ms: Optional[int] = None,
) -> bool:
    """把旧布局 ``widget.config`` 中的个人卡片数据一次性迁移到 per-widget Redis key。

    - 只在对应新 key 为空时写入，已有新数据绝不覆盖；
    - 每个数据族用独立迁移标记保证「只迁一次」：用户之后清空新 key 也不会把旧配置
      重新迁回来；标记随卡片 TTL 一起续期/过期；
    - 旧 item/milestone id 不符合新接口白名单时生成合法 id，保证迁移后的条目仍可编辑；
    - Redis 错误向上抛出，由布局保存方决定是否中止以保住旧配置。
    """
    if redis is None or widget_type not in PERSONAL_WIDGET_TYPES:
        return False
    try:
        clean_widget_id = _validated_widget_id(widget_id)
    except WorkbenchPersonalStateValidationError:
        return False
    config = legacy_config if isinstance(legacy_config, dict) else {}
    now = _now_ms(now_ms)
    migrated = False

    if widget_type == "notes":
        fields = _legacy_todo_fields(config, now_ms=now)
        if fields:
            migrated = await _migrate_hash_family(
                redis,
                key=_todos_key(user_id, clean_widget_id),
                marker_key=_legacy_migrated_key(user_id, clean_widget_id, "todos"),
                fields=fields,
            ) or migrated
        return migrated

    fields = _legacy_milestone_fields(config, now_ms=now)
    if fields:
        migrated = await _migrate_hash_family(
            redis,
            key=_milestones_key(user_id, clean_widget_id),
            marker_key=_legacy_migrated_key(user_id, clean_widget_id, "milestones"),
            fields=fields,
        ) or migrated
    if "focus_minutes" in config:
        duration = _legacy_bounded_int(
            config.get("focus_minutes"),
            DEFAULT_FOCUS_MINUTES,
            MIN_FOCUS_MINUTES,
            MAX_FOCUS_MINUTES,
        )
        state = {
            "duration_minutes": duration,
            "remaining_seconds": duration * 60,
            "ends_at": None,
            "updated_at": now,
        }
        migrated = await _migrate_string_family(
            redis,
            key=_focus_key(user_id, clean_widget_id),
            marker_key=_legacy_migrated_key(user_id, clean_widget_id, "focus"),
            value=json.dumps(state, ensure_ascii=False),
        ) or migrated
    return migrated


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
