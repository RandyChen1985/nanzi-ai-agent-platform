from __future__ import annotations

import json

import pytest
from redis.exceptions import WatchError

pytestmark = pytest.mark.no_infrastructure

WIDGET_ID = "widget-a"


class _FakePipeline:
    def __init__(self, redis, *, transaction: bool = True):
        self._redis = redis
        self._transaction = transaction
        self._watching: list[str] = []
        self._snapshot: dict[str, object] = {}
        self._queued: list[tuple] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def watch(self, *keys):
        self._watching = list(keys)
        self._snapshot = {key: self._redis._watch_snapshot(key) for key in keys}

    def hgetall(self, key):
        if not self._transaction:
            self._queued.append(("hgetall", key))
            return self
        return self._redis.hgetall(key)

    def get(self, key):
        if not self._transaction:
            self._queued.append(("get", key))
            return self
        return self._redis.get(key)

    async def hget(self, key, field):
        return await self._redis.hget(key, field)

    async def hlen(self, key):
        return await self._redis.hlen(key)

    def multi(self):
        self._queued = []

    def set(self, key, value, ex=None):
        self._queued.append(("set", key, value))
        if ex is not None:
            self._queued.append(("expire", key, ex))
        return self

    def hset(self, key, field, value):
        self._queued.append(("hset", key, field, value))
        return self

    def hsetnx(self, key, field, value):
        self._queued.append(("hsetnx", key, field, value))
        return self

    def expire(self, key, ttl):
        self._queued.append(("expire", key, ttl))
        return self

    async def execute(self):
        if self._transaction:
            for key in self._watching:
                if self._redis._watch_snapshot(key) != self._snapshot.get(key):
                    raise WatchError("watched key changed")
        else:
            self._redis.non_tx_pipeline_executes += 1
        results = []
        for operation in self._queued:
            op = operation[0]
            if op == "hgetall":
                _, key = operation
                results.append(await self._redis.hgetall(key))
            elif op == "get":
                _, key = operation
                results.append(await self._redis.get(key))
            elif op == "set":
                _, key, value = operation
                self._redis.values[key] = value
                results.append(True)
            elif op == "hset":
                _, key, field, value = operation
                results.append(await self._redis.hset(key, field, value))
            elif op == "hsetnx":
                _, key, field, value = operation
                results.append(await self._redis.hsetnx(key, field, value))
            elif op == "expire":
                _, key, ttl = operation
                results.append(await self._redis.expire(key, ttl))
            else:  # pragma: no cover - 测试桩未实现的命令
                raise AssertionError(f"unsupported pipeline op: {op}")
        self._queued = []
        return results


class FakeRedis:
    def __init__(self):
        self.hashes: dict[str, dict[str, str]] = {}
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.non_tx_pipeline_executes: int = 0

    def _watch_snapshot(self, key):
        if key in self.values:
            return ("value", self.values[key])
        if key in self.hashes:
            return ("hash", tuple(sorted(self.hashes[key].items())))
        return ("missing", None)

    async def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    async def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value
        return 1

    async def hsetnx(self, key, field, value):
        bucket = self.hashes.setdefault(key, {})
        if field in bucket:
            return 0
        bucket[field] = value
        return 1

    async def hdel(self, key, field):
        bucket = self.hashes.get(key)
        if bucket is None:
            return 0
        removed = 1 if bucket.pop(field, None) is not None else 0
        if not bucket:
            self.hashes.pop(key, None)
            self.ttls.pop(key, None)
        return removed

    async def hlen(self, key):
        return len(self.hashes.get(key, {}))

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, ex=None):
        self.values[key] = value
        if ex is not None:
            self.ttls[key] = int(ex)
        return True

    async def expire(self, key, ttl):
        if key in self.values or key in self.hashes:
            self.ttls[key] = int(ttl)
            return 1
        return 0

    def pipeline(self, transaction=True):
        return _FakePipeline(self, transaction=transaction)


def _action(kind: str, **kwargs):
    from app.services.workbench_personal_state_service import WorkbenchPersonalStateAction

    kwargs.setdefault("widget_id", WIDGET_ID)
    return WorkbenchPersonalStateAction(kind=kind, **kwargs)


@pytest.mark.asyncio
async def test_personal_state_defaults_are_empty_and_widget_scoped():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=1_700_000_000_000)
    assert state["todos"] == []
    assert state["milestones"] == []
    assert state["focus"]["duration_minutes"] == 25
    assert state["focus"]["remaining_seconds"] == 1500
    assert state["focus"]["running"] is False
    assert state["focus"]["finished"] is False
    assert state["server_now_ms"] == 1_700_000_000_000

    await _run_action(redis, user_id=7, kind="add_todo", text="我的待办", now_ms=1_000)
    assert len((await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=2_000))["todos"]) == 1
    assert (await get_personal_state(redis, user_id=8, widget_id=WIDGET_ID, now_ms=2_000))["todos"] == []


async def _run_action(redis, *, user_id: int, now_ms: int, **payload):
    from app.services.workbench_personal_state_service import apply_personal_action

    return await apply_personal_action(
        redis, user_id=user_id, action=_action(**payload), now_ms=now_ms
    )


async def _seed_todos(
    redis, count: int, *, user_id: int = 7, widget_id: str = WIDGET_ID
) -> None:
    for index in range(count):
        await _run_action(
            redis,
            user_id=user_id,
            widget_id=widget_id,
            kind="add_todo",
            id=f"seed-todo-{index}",
            text=f"种子待办 {index}",
            now_ms=1_000 + index,
        )


async def _seed_milestones(
    redis, count: int, *, user_id: int = 7, widget_id: str = WIDGET_ID
) -> None:
    for index in range(count):
        await _run_action(
            redis,
            user_id=user_id,
            widget_id=widget_id,
            kind="add_milestone",
            id=f"seed-ms-{index}",
            title=f"种子里程碑 {index}",
            target_date="2027-01-01",
            now_ms=1_000 + index,
        )


@pytest.mark.asyncio
async def test_todo_add_toggle_and_delete_are_ordered_and_idempotent():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    await _run_action(redis, user_id=7, kind="add_todo", id="t1", text="第一条", now_ms=1_000)
    await _run_action(redis, user_id=7, kind="add_todo", id="t2", text="第二条", now_ms=2_000)
    # 同 id 重复提交（网络重试）不能覆盖第一条，也不应新增第二条。
    await _run_action(redis, user_id=7, kind="add_todo", id="t1", text="覆盖？", now_ms=3_000)

    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=4_000)
    assert [(t["id"], t["text"]) for t in state["todos"]] == [("t2", "第二条"), ("t1", "第一条")]

    await _run_action(redis, user_id=7, kind="toggle_todo", id="t1", done=True, now_ms=5_000)
    await _run_action(redis, user_id=7, kind="toggle_todo", id="missing", done=True, now_ms=5_000)
    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=6_000)
    assert state["todos"][1]["done"] is True

    await _run_action(redis, user_id=7, kind="delete_todo", id="t1", now_ms=7_000)
    await _run_action(redis, user_id=7, kind="delete_todo", id="t1", now_ms=7_000)
    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=8_000)
    assert [t["id"] for t in state["todos"]] == ["t2"]


@pytest.mark.asyncio
async def test_todo_validation_and_limit():
    from app.services.workbench_personal_state_service import (
        MAX_PERSONAL_TODOS,
        WorkbenchPersonalStateValidationError,
        get_personal_state,
    )

    redis = FakeRedis()
    with pytest.raises(WorkbenchPersonalStateValidationError):
        await _run_action(redis, user_id=7, kind="add_todo", id="t0", text="   ", now_ms=1)
    for i in range(MAX_PERSONAL_TODOS):
        await _run_action(redis, user_id=7, kind="add_todo", id=f"t{i}", text=f"待办{i}", now_ms=i + 2)
    with pytest.raises(WorkbenchPersonalStateValidationError, match="最多"):
        await _run_action(redis, user_id=7, kind="add_todo", id="overflow", text="超了", now_ms=999)
    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=1000)
    assert len(state["todos"]) == MAX_PERSONAL_TODOS


@pytest.mark.asyncio
async def test_milestones_add_sort_delete_and_invalid_date():
    from app.services.workbench_personal_state_service import (
        WorkbenchPersonalStateValidationError,
        get_personal_state,
    )

    redis = FakeRedis()
    await _run_action(redis, user_id=7, kind="add_milestone", id="m2", title="二阶段", target_date="2027-02-01", now_ms=2_000)
    await _run_action(redis, user_id=7, kind="add_milestone", id="m1", title="一阶段", target_date="2027-01-01", now_ms=1_000)
    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=5_000)
    assert [m["id"] for m in state["milestones"]] == ["m1", "m2"]

    with pytest.raises(WorkbenchPersonalStateValidationError):
        await _run_action(redis, user_id=7, kind="add_milestone", id="bad", title="坏日期", target_date="2026-02-30", now_ms=5_000)
    await _run_action(redis, user_id=7, kind="delete_milestone", id="m1", now_ms=6_000)
    assert [m["id"] for m in (await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=7_000))["milestones"]] == ["m2"]


@pytest.mark.asyncio
async def test_focus_start_pause_reset_and_finish_use_server_time():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    t = 1_700_000_000_000
    started = await _run_action(redis, user_id=7, kind="focus_start", now_ms=t)
    assert started["focus"]["running"] is True
    assert started["focus"]["remaining_seconds"] == 1500
    assert started["focus"]["ends_at"] == t + 1_500_000

    mid = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=t + 600_000)
    assert mid["focus"]["remaining_seconds"] == 900

    paused = await _run_action(redis, user_id=7, kind="focus_pause", now_ms=t + 600_000)
    assert paused["focus"]["running"] is False
    assert paused["focus"]["remaining_seconds"] == 900

    resumed = await _run_action(redis, user_id=7, kind="focus_start", now_ms=t + 700_000)
    assert resumed["focus"]["ends_at"] == t + 700_000 + 900_000

    finished = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=t + 2_000_000)
    assert finished["focus"]["remaining_seconds"] == 0
    assert finished["focus"]["running"] is False
    assert finished["focus"]["finished"] is True

    reset = await _run_action(redis, user_id=7, kind="focus_reset", now_ms=t + 2_000_000)
    assert reset["focus"]["remaining_seconds"] == 1500
    assert reset["focus"]["finished"] is False


@pytest.mark.asyncio
async def test_focus_duration_validation_and_no_change_while_running():
    from app.services.workbench_personal_state_service import (
        WorkbenchPersonalStateValidationError,
        get_personal_state,
    )

    redis = FakeRedis()
    changed = await _run_action(redis, user_id=7, kind="focus_set_duration", minutes=30, now_ms=1_000)
    assert changed["focus"]["duration_minutes"] == 30
    assert changed["focus"]["remaining_seconds"] == 1800

    await _run_action(redis, user_id=7, kind="focus_start", now_ms=2_000)
    with pytest.raises(WorkbenchPersonalStateValidationError, match="运行"):
        await _run_action(redis, user_id=7, kind="focus_set_duration", minutes=40, now_ms=3_000)
    assert (await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=3_000))["focus"]["duration_minutes"] == 30


@pytest.mark.asyncio
async def test_focus_watch_conflict_retries_then_succeeds():
    from app.services.workbench_personal_state_service import apply_personal_action

    redis = FakeRedis()
    calls = {"n": 0}

    class _ConflictOncePipeline(_FakePipeline):
        async def execute(self):
            if not self._transaction:
                return await super().execute()
            calls["n"] += 1
            if calls["n"] == 1:
                # 模拟 execute 前被别的请求改了 watched key。
                redis.values[f"agent:workbench:personal:focus:7:{WIDGET_ID}"] = "{}"
                raise WatchError("watched key changed")
            return await super().execute()

    redis.pipeline = lambda transaction=True: _ConflictOncePipeline(
        redis, transaction=transaction
    )
    state = await apply_personal_action(
        redis,
        user_id=7,
        action=_action("focus_start"),
        now_ms=1_000,
    )
    assert state["focus"]["running"] is True
    assert calls["n"] >= 2


@pytest.mark.asyncio
async def test_toggle_todo_does_not_resurrect_concurrently_deleted_item():
    redis = FakeRedis()
    await _run_action(
        redis, user_id=7, kind="add_todo", id="t1", text="会被并发删除", now_ms=1_000
    )
    original_hget = redis.hget
    deleted = {"done": False}

    async def hget_then_delete(key, field):
        value = await original_hget(key, field)
        if not deleted["done"]:
            deleted["done"] = True
            # 模拟另一次 delete_todo 恰好在本次 HGET 与 HSET 之间提交。
            await redis.hdel(key, field)
        return value

    redis.hget = hget_then_delete

    state = await _run_action(
        redis, user_id=7, kind="toggle_todo", id="t1", done=True, now_ms=2_000
    )

    assert deleted["done"] is True
    assert state["todos"] == []


@pytest.mark.asyncio
async def test_add_todo_limit_check_is_atomic_under_concurrent_insert():
    from app.services.workbench_personal_state_service import (
        MAX_PERSONAL_TODOS,
        WorkbenchPersonalStateValidationError,
        _todos_key,
        get_personal_state,
    )

    redis = FakeRedis()
    await _seed_todos(redis, MAX_PERSONAL_TODOS - 1)
    key = _todos_key(7, WIDGET_ID)
    original_hlen = redis.hlen
    raced = {"done": False}

    async def hlen_then_insert(key_arg):
        value = await original_hlen(key_arg)
        if not raced["done"]:
            raced["done"] = True
            # 模拟另一个并发 add 在本次 HLEN 之后、HSETNX 之前落库。
            await redis.hset(
                key_arg,
                "concurrent-todo",
                json.dumps(
                    {"text": "并发新增", "done": False, "created_at": 9_998},
                    ensure_ascii=False,
                ),
            )
        return value

    redis.hlen = hlen_then_insert

    with pytest.raises(WorkbenchPersonalStateValidationError, match="最多"):
        await _run_action(
            redis,
            user_id=7,
            kind="add_todo",
            id="overflow-todo",
            text="不应落库",
            now_ms=9_999,
        )

    assert raced["done"] is True
    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=10_000)
    assert len(state["todos"]) == MAX_PERSONAL_TODOS
    assert all(todo["id"] != "overflow-todo" for todo in state["todos"])
    assert any(todo["id"] == "concurrent-todo" for todo in state["todos"])
    assert len(redis.hashes[key]) == MAX_PERSONAL_TODOS


@pytest.mark.asyncio
async def test_add_milestone_limit_check_is_atomic_under_concurrent_insert():
    from app.services.workbench_personal_state_service import (
        MAX_PERSONAL_MILESTONES,
        WorkbenchPersonalStateValidationError,
        _milestones_key,
        get_personal_state,
    )

    redis = FakeRedis()
    await _seed_milestones(redis, MAX_PERSONAL_MILESTONES - 1)
    key = _milestones_key(7, WIDGET_ID)
    original_hlen = redis.hlen
    raced = {"done": False}

    async def hlen_then_insert(key_arg):
        value = await original_hlen(key_arg)
        if not raced["done"]:
            raced["done"] = True
            await redis.hset(
                key_arg,
                "concurrent-milestone",
                json.dumps(
                    {
                        "title": "并发新增",
                        "target_date": "2027-01-01",
                        "created_at": 9_998,
                    },
                    ensure_ascii=False,
                ),
            )
        return value

    redis.hlen = hlen_then_insert

    with pytest.raises(WorkbenchPersonalStateValidationError, match="最多"):
        await _run_action(
            redis,
            user_id=7,
            kind="add_milestone",
            id="overflow-ms",
            title="不应落库",
            target_date="2027-01-01",
            now_ms=9_999,
        )

    assert raced["done"] is True
    state = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=10_000)
    assert len(state["milestones"]) == MAX_PERSONAL_MILESTONES
    assert all(item["id"] != "overflow-ms" for item in state["milestones"])
    assert any(item["id"] == "concurrent-milestone" for item in state["milestones"])
    assert len(redis.hashes[key]) == MAX_PERSONAL_MILESTONES


@pytest.mark.asyncio
async def test_add_existing_todo_id_at_limit_is_idempotent():
    from app.services.workbench_personal_state_service import (
        MAX_PERSONAL_TODOS,
        _todos_key,
        get_personal_state,
    )

    redis = FakeRedis()
    await _seed_todos(redis, MAX_PERSONAL_TODOS)
    before = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=5_000)

    state = await _run_action(
        redis,
        user_id=7,
        kind="add_todo",
        id="seed-todo-0",
        text="重试时不应覆盖原内容",
        now_ms=6_000,
    )

    assert state["todos"] == before["todos"]
    assert len(redis.hashes[_todos_key(7, WIDGET_ID)]) == MAX_PERSONAL_TODOS


@pytest.mark.asyncio
async def test_add_existing_milestone_id_at_limit_is_idempotent():
    from app.services.workbench_personal_state_service import (
        MAX_PERSONAL_MILESTONES,
        _milestones_key,
        get_personal_state,
    )

    redis = FakeRedis()
    await _seed_milestones(redis, MAX_PERSONAL_MILESTONES)
    before = await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=5_000)

    state = await _run_action(
        redis,
        user_id=7,
        kind="add_milestone",
        id="seed-ms-0",
        title="重试时不应覆盖原标题",
        target_date="2028-01-01",
        now_ms=6_000,
    )

    assert state["milestones"] == before["milestones"]
    assert (
        len(redis.hashes[_milestones_key(7, WIDGET_ID)])
        == MAX_PERSONAL_MILESTONES
    )


@pytest.mark.asyncio
async def test_focus_set_duration_same_value_does_not_reset_paused_progress():
    from app.services.workbench_personal_state_service import _focus_key

    redis = FakeRedis()
    await _run_action(
        redis, user_id=7, kind="focus_set_duration", minutes=30, now_ms=1_000
    )
    await _run_action(redis, user_id=7, kind="focus_start", now_ms=2_000)
    paused = await _run_action(
        redis, user_id=7, kind="focus_pause", now_ms=602_000
    )
    assert paused["focus"]["remaining_seconds"] == 1_200

    raw_before = await redis.get(_focus_key(7, WIDGET_ID))
    state = await _run_action(
        redis, user_id=7, kind="focus_set_duration", minutes=30, now_ms=700_000
    )

    assert state["focus"] == paused["focus"]
    assert state["focus"]["remaining_seconds"] == 1_200
    assert await redis.get(_focus_key(7, WIDGET_ID)) == raw_before


@pytest.mark.asyncio
async def test_focus_set_duration_same_value_while_running_is_noop():
    from app.services.workbench_personal_state_service import _focus_key

    redis = FakeRedis()
    await _run_action(
        redis, user_id=7, kind="focus_set_duration", minutes=30, now_ms=1_000
    )
    started = await _run_action(redis, user_id=7, kind="focus_start", now_ms=2_000)
    assert started["focus"]["ends_at"] == 1_802_000
    raw_before = await redis.get(_focus_key(7, WIDGET_ID))

    state = await _run_action(
        redis, user_id=7, kind="focus_set_duration", minutes=30, now_ms=500_000
    )

    assert state["focus"]["running"] is True
    assert state["focus"]["remaining_seconds"] == 1_302
    assert state["focus"]["ends_at"] == started["focus"]["ends_at"]
    assert await redis.get(_focus_key(7, WIDGET_ID)) == raw_before


@pytest.mark.asyncio
async def test_toggle_todo_watch_conflict_exhaustion_returns_conflict_error():
    from app.services.workbench_personal_state_service import (
        FOCUS_CAS_ATTEMPTS,
        WorkbenchPersonalStateConflictError,
    )

    redis = FakeRedis()
    await _run_action(
        redis, user_id=7, kind="add_todo", id="t1", text="并发冲突", now_ms=1_000
    )
    attempts = {"n": 0}

    class _AlwaysConflictPipeline(_FakePipeline):
        async def execute(self):
            if not self._transaction:
                return await super().execute()
            attempts["n"] += 1
            raise WatchError("watched key changed")

    redis.pipeline = lambda transaction=True: _AlwaysConflictPipeline(
        redis, transaction=transaction
    )

    with pytest.raises(WorkbenchPersonalStateConflictError, match="并发"):
        await _run_action(
            redis, user_id=7, kind="toggle_todo", id="t1", done=True, now_ms=2_000
        )

    assert attempts["n"] == FOCUS_CAS_ATTEMPTS

    attempts["n"] = 0
    with pytest.raises(WorkbenchPersonalStateConflictError, match="并发"):
        await _run_action(
            redis, user_id=7, kind="add_todo", id="t2", text="新待办", now_ms=3_000
        )
    assert attempts["n"] == FOCUS_CAS_ATTEMPTS

    attempts["n"] = 0
    with pytest.raises(WorkbenchPersonalStateConflictError, match="并发"):
        await _run_action(
            redis, user_id=7, kind="focus_start", now_ms=4_000
        )
    assert attempts["n"] == FOCUS_CAS_ATTEMPTS


@pytest.mark.asyncio
async def test_personal_state_is_isolated_by_user_id_and_widget_id():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    await _run_action(
        redis,
        user_id=7,
        widget_id="widget-one",
        kind="add_todo",
        id="same-id",
        text="一号卡片",
        now_ms=1_000,
    )
    await _run_action(
        redis,
        user_id=7,
        widget_id="widget-two",
        kind="add_todo",
        id="same-id",
        text="二号卡片",
        now_ms=1_000,
    )
    await _run_action(
        redis,
        user_id=7,
        widget_id="widget-one",
        kind="add_milestone",
        id="ms-one",
        title="一号里程碑",
        target_date="2027-01-01",
        now_ms=1_000,
    )
    await _run_action(
        redis,
        user_id=7,
        widget_id="widget-one",
        kind="focus_start",
        now_ms=2_000,
    )
    await _run_action(
        redis,
        user_id=8,
        widget_id="widget-one",
        kind="add_todo",
        id="user-eight",
        text="八号用户",
        now_ms=1_000,
    )

    one = await get_personal_state(
        redis, user_id=7, widget_id="widget-one", now_ms=2_000
    )
    two = await get_personal_state(
        redis, user_id=7, widget_id="widget-two", now_ms=2_000
    )
    other_user = await get_personal_state(
        redis, user_id=8, widget_id="widget-one", now_ms=2_000
    )

    assert [todo["text"] for todo in one["todos"]] == ["一号卡片"]
    assert [todo["text"] for todo in two["todos"]] == ["二号卡片"]
    assert [item["title"] for item in one["milestones"]] == ["一号里程碑"]
    assert two["milestones"] == []
    assert one["focus"]["running"] is True
    assert two["focus"]["running"] is False
    assert [todo["text"] for todo in other_user["todos"]] == ["八号用户"]

    # 动作只影响目标 widget，其它 widget 的快照不变。
    await _run_action(
        redis,
        user_id=7,
        widget_id="widget-one",
        kind="delete_todo",
        id="same-id",
        now_ms=3_000,
    )
    assert (
        await get_personal_state(
            redis, user_id=7, widget_id="widget-one", now_ms=3_000
        )
    )["todos"] == []
    assert [
        todo["text"]
        for todo in (
            await get_personal_state(
                redis, user_id=7, widget_id="widget-two", now_ms=3_000
            )
        )["todos"]
    ] == ["二号卡片"]


@pytest.mark.asyncio
async def test_legacy_account_level_keys_are_not_read_or_overwritten():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    legacy_todos = {
        "legacy-todo": json.dumps(
            {"text": "旧账号级待办", "done": False, "created_at": 1_000},
            ensure_ascii=False,
        )
    }
    legacy_milestones = {
        "legacy-ms": json.dumps(
            {"title": "旧账号级里程碑", "target_date": "2027-01-01", "created_at": 1_000},
            ensure_ascii=False,
        )
    }
    legacy_focus = json.dumps(
        {"duration_minutes": 55, "remaining_seconds": 600, "ends_at": None, "updated_at": 1_000}
    )
    redis.hashes["agent:workbench:personal:todos:7"] = dict(legacy_todos)
    redis.hashes["agent:workbench:personal:milestones:7"] = dict(legacy_milestones)
    redis.values["agent:workbench:personal:focus:7"] = legacy_focus

    state = await get_personal_state(
        redis, user_id=7, widget_id=WIDGET_ID, now_ms=5_000
    )
    assert state["todos"] == []
    assert state["milestones"] == []
    assert state["focus"]["duration_minutes"] == 25
    assert state["focus"]["remaining_seconds"] == 1_500

    await _run_action(
        redis,
        user_id=7,
        widget_id=WIDGET_ID,
        kind="add_todo",
        id="new-todo",
        text="新卡片待办",
        now_ms=6_000,
    )
    assert redis.hashes["agent:workbench:personal:todos:7"] == legacy_todos
    assert redis.hashes["agent:workbench:personal:milestones:7"] == legacy_milestones
    assert redis.values["agent:workbench:personal:focus:7"] == legacy_focus
    assert list(redis.hashes[f"agent:workbench:personal:todos:7:{WIDGET_ID}"]) == [
        "new-todo"
    ]


@pytest.mark.asyncio
async def test_widget_id_is_required_and_validated():
    from pydantic import ValidationError

    from app.services.workbench_personal_state_service import (
        WorkbenchPersonalStateAction,
        WorkbenchPersonalStateValidationError,
        apply_personal_action,
        get_personal_state,
    )

    with pytest.raises(ValidationError):
        WorkbenchPersonalStateAction(kind="focus_start")
    with pytest.raises(ValidationError):
        WorkbenchPersonalStateAction(kind="focus_start", widget_id="x" * 65)

    redis = FakeRedis()
    for bad_widget_id in ("", "   ", "x" * 65, "bad:id", "bad*id", "has space", "中文id"):
        with pytest.raises(WorkbenchPersonalStateValidationError):
            await get_personal_state(
                redis, user_id=7, widget_id=bad_widget_id, now_ms=1_000
            )
    for valid_widget_id in ("w-notes-1", "w-focus-1", "notes-123", "widget_a"):
        state = await get_personal_state(
            redis, user_id=7, widget_id=valid_widget_id, now_ms=1_000
        )
        assert state["todos"] == []

    with pytest.raises(WorkbenchPersonalStateValidationError):
        await apply_personal_action(
            redis,
            user_id=7,
            action=WorkbenchPersonalStateAction(kind="focus_start", widget_id="   "),
            now_ms=1_000,
        )


@pytest.mark.asyncio
async def test_item_id_whitelist_applies_to_all_todo_and_milestone_actions():
    from app.services.workbench_personal_state_service import (
        WorkbenchPersonalStateValidationError,
    )

    redis = FakeRedis()
    for bad_id in ("bad:id", "bad*id", "with space", "../x"):
        with pytest.raises(WorkbenchPersonalStateValidationError, match="ID 格式无效"):
            await _run_action(
                redis, user_id=7, kind="add_todo", id=bad_id, text="内容", now_ms=1_000
            )
        with pytest.raises(WorkbenchPersonalStateValidationError, match="ID 格式无效"):
            await _run_action(
                redis, user_id=7, kind="toggle_todo", id=bad_id, done=True, now_ms=1_000
            )
        with pytest.raises(WorkbenchPersonalStateValidationError, match="ID 格式无效"):
            await _run_action(
                redis, user_id=7, kind="delete_todo", id=bad_id, now_ms=1_000
            )
        with pytest.raises(WorkbenchPersonalStateValidationError, match="ID 格式无效"):
            await _run_action(
                redis,
                user_id=7,
                kind="add_milestone",
                id=bad_id,
                title="里程碑",
                target_date="2027-01-01",
                now_ms=1_000,
            )
        with pytest.raises(WorkbenchPersonalStateValidationError, match="ID 格式无效"):
            await _run_action(
                redis, user_id=7, kind="delete_milestone", id=bad_id, now_ms=1_000
            )


@pytest.mark.asyncio
async def test_get_personal_state_uses_single_non_tx_pipeline_and_writes_refresh_ttl():
    from app.services.workbench_personal_state_service import (
        PERSONAL_STATE_ACTIVE_TTL_SECONDS,
        _focus_key,
        _milestones_key,
        _todos_key,
        get_personal_state,
        mark_personal_widgets_expiring,
        restore_personal_widgets_ttl,
    )

    redis = FakeRedis()
    await get_personal_state(redis, user_id=7, widget_id=WIDGET_ID, now_ms=1_000)
    assert redis.non_tx_pipeline_executes == 1

    await _run_action(
        redis, user_id=7, kind="add_todo", id="t1", text="待办", now_ms=1_000
    )
    await _run_action(
        redis,
        user_id=7,
        kind="add_milestone",
        id="m1",
        title="里程碑",
        target_date="2027-01-01",
        now_ms=1_000,
    )
    await _run_action(redis, user_id=7, kind="focus_start", now_ms=1_000)

    todos_k = _todos_key(7, WIDGET_ID)
    milestones_k = _milestones_key(7, WIDGET_ID)
    focus_k = _focus_key(7, WIDGET_ID)
    assert redis.ttls[todos_k] == PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert redis.ttls[milestones_k] == PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert redis.ttls[focus_k] == PERSONAL_STATE_ACTIVE_TTL_SECONDS

    # 移除卡片 -> 设置 7 天短过期
    await mark_personal_widgets_expiring(redis, 7, [WIDGET_ID])
    assert redis.ttls[todos_k] == 7 * 86400
    assert redis.ttls[milestones_k] == 7 * 86400
    assert redis.ttls[focus_k] == 7 * 86400

    # 重新出现 -> 恢复 180 天长 TTL
    await restore_personal_widgets_ttl(redis, 7, [WIDGET_ID])
    assert redis.ttls[todos_k] == PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert redis.ttls[milestones_k] == PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert redis.ttls[focus_k] == PERSONAL_STATE_ACTIVE_TTL_SECONDS

    # Redis 异常时 best-effort 不抛出
    class _BrokenRedis:
        def pipeline(self, transaction=False):
            raise RuntimeError("boom")

    await mark_personal_widgets_expiring(_BrokenRedis(), 7, [WIDGET_ID])
    await restore_personal_widgets_ttl(_BrokenRedis(), 7, [WIDGET_ID])


@pytest.mark.asyncio
async def test_layout_and_personal_state_share_widget_id_validation_contract():
    from app.services.workbench_layout_service import (
        WorkbenchLayoutValidationError,
        normalize_and_validate_layout,
    )
    from app.services.workbench_personal_state_service import (
        WorkbenchPersonalStateValidationError,
        get_personal_state,
    )

    redis = FakeRedis()
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "default",
                "name": "首页",
                "widgets": [
                    {"id": "w_notes-01", "type": "notes", "span": 4},
                    {"id": "w-focus_02", "type": "focus_countdown", "span": 4},
                ],
            }
        ]
    )
    for widget in normalized["views"][0]["widgets"]:
        state = await get_personal_state(
            redis, user_id=7, widget_id=widget["id"], now_ms=1_000
        )
        assert state["todos"] == []

    for invalid_id in ("bad:id", "has space", "中文id", "a" * 65):
        with pytest.raises(WorkbenchLayoutValidationError):
            normalize_and_validate_layout(
                views=[
                    {
                        "id": "default",
                        "name": "首页",
                        "widgets": [{"id": invalid_id, "type": "notes", "span": 4}],
                    }
                ]
            )
        with pytest.raises(WorkbenchPersonalStateValidationError):
            await get_personal_state(
                redis, user_id=7, widget_id=invalid_id, now_ms=1_000
            )


@pytest.mark.asyncio
async def test_personal_widget_layout_type_cache_roundtrip():
    from app.services.workbench_personal_state_service import (
        PERSONAL_LAYOUT_WIDGETS_CACHE_TTL_SECONDS,
        _layout_widgets_cache_key,
        cache_personal_widget_layout_types,
        get_cached_personal_widget_layout_snapshot,
        get_cached_personal_widget_layout_types,
    )

    redis = FakeRedis()
    assert await get_cached_personal_widget_layout_types(redis, 7) is None

    await cache_personal_widget_layout_types(
        redis,
        7,
        {
            "w-notes": "notes",
            "w-focus": "focus_countdown",
            "w-kpi": "kpi",
        },
        version=(10, 2),
    )
    assert await get_cached_personal_widget_layout_types(redis, 7) == {
        "w-notes": "notes",
        "w-focus": "focus_countdown",
    }
    cache_key = _layout_widgets_cache_key(7)
    assert redis.ttls[cache_key] == PERSONAL_LAYOUT_WIDGETS_CACHE_TTL_SECONDS
    snapshot = await get_cached_personal_widget_layout_snapshot(redis, 7)
    assert snapshot is not None
    assert snapshot.version == (10, 2)

    redis.values[cache_key] = "not-json"
    assert await get_cached_personal_widget_layout_types(redis, 7) is None


@pytest.mark.asyncio
async def test_stale_layout_version_cannot_overwrite_cache_or_restore_ttl():
    from app.services.workbench_personal_state_service import (
        PERSONAL_STATE_ACTIVE_TTL_SECONDS,
        PERSONAL_STATE_EXPIRE_TTL_SECONDS,
        _layout_version_key,
        _todos_key,
        cache_personal_widget_layout_types,
        get_cached_personal_widget_layout_snapshot,
        get_cached_personal_widget_layout_types,
        sync_personal_widget_layout_state,
    )

    redis = FakeRedis()
    redis.hashes[_todos_key(7, "w-old")] = {
        "seed": '{"text":"旧","done":false,"created_at":1}'
    }
    redis.hashes[_todos_key(7, "w-new")] = {
        "seed": '{"text":"新","done":false,"created_at":1}'
    }
    assert await sync_personal_widget_layout_state(
        redis,
        7,
        version=(20, 2),
        widget_types={"w-new": "notes"},
        removed_widget_ids={"w-old"},
    )
    assert redis.ttls[_todos_key(7, "w-old")] == PERSONAL_STATE_EXPIRE_TTL_SECONDS
    assert redis.ttls[_todos_key(7, "w-new")] == PERSONAL_STATE_ACTIVE_TTL_SECONDS

    # 旧保存/旧读取的回调晚到：不能把已移除卡片恢复为活跃，也不能写回旧映射。
    assert not await sync_personal_widget_layout_state(
        redis,
        7,
        version=(20, 1),
        widget_types={"w-old": "notes"},
        removed_widget_ids={"w-new"},
    )
    assert not await cache_personal_widget_layout_types(
        redis,
        7,
        {"w-old": "notes"},
        version=(19, 9),
    )
    assert redis.ttls[_todos_key(7, "w-old")] == PERSONAL_STATE_EXPIRE_TTL_SECONDS
    assert redis.ttls[_todos_key(7, "w-new")] == PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert await get_cached_personal_widget_layout_types(redis, 7) == {
        "w-new": "notes"
    }

    # 高水位版本前进但缓存尚未跟着更新时，旧缓存快照不得命中。
    redis.values[_layout_version_key(7)] = "[20,3]"
    assert await get_cached_personal_widget_layout_snapshot(redis, 7) is None


@pytest.mark.asyncio
async def test_legacy_notes_config_migration_is_idempotent_and_never_overwrites():
    from app.services.workbench_personal_state_service import (
        PERSONAL_STATE_ACTIVE_TTL_SECONDS,
        WIDGET_ID_RE,
        _legacy_migrated_key,
        _todos_key,
        get_personal_state,
        migrate_legacy_personal_widget_config,
    )

    redis = FakeRedis()
    legacy = {
        "items": [
            {"id": "old:todo", "text": "旧待办", "done": True},
            {"id": "t2", "text": "第二条", "done": False},
        ],
        "unknown": "ignored",
    }
    migrated = await migrate_legacy_personal_widget_config(
        redis,
        user_id=7,
        widget_id=WIDGET_ID,
        widget_type="notes",
        legacy_config=legacy,
        now_ms=1_000,
    )
    assert migrated is True
    state = await get_personal_state(
        redis, user_id=7, widget_id=WIDGET_ID, now_ms=1_000
    )
    assert [item["text"] for item in state["todos"]] == ["旧待办", "第二条"]
    assert state["todos"][0]["done"] is True
    # 非法旧 id 生成合法新 id，保证迁移后的条目仍可勾选/删除。
    assert all(WIDGET_ID_RE.match(item["id"]) for item in state["todos"])
    todos_key = _todos_key(7, WIDGET_ID)
    marker_key = _legacy_migrated_key(7, WIDGET_ID, "todos")
    assert redis.ttls[todos_key] == PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert redis.ttls[marker_key] == PERSONAL_STATE_ACTIVE_TTL_SECONDS

    # 再次读取旧配置不会重复迁移；用户清空新 key 后也不会把旧数据复活。
    assert (
        await migrate_legacy_personal_widget_config(
            redis,
            user_id=7,
            widget_id=WIDGET_ID,
            widget_type="notes",
            legacy_config=legacy,
            now_ms=2_000,
        )
        is False
    )
    redis.hashes.pop(todos_key, None)
    assert (
        await migrate_legacy_personal_widget_config(
            redis,
            user_id=7,
            widget_id=WIDGET_ID,
            widget_type="notes",
            legacy_config=legacy,
            now_ms=3_000,
        )
        is False
    )
    assert todos_key not in redis.hashes

    # 新 key 已有数据时绝不能覆盖，只补迁移标记。
    other = FakeRedis()
    await _run_action(
        other,
        user_id=7,
        kind="add_todo",
        widget_id="w-notes-existing",
        id="existing",
        text="已有的新数据",
        now_ms=1_000,
    )
    assert (
        await migrate_legacy_personal_widget_config(
            other,
            user_id=7,
            widget_id="w-notes-existing",
            widget_type="notes",
            legacy_config=legacy,
            now_ms=2_000,
        )
        is False
    )
    existing_state = await get_personal_state(
        other, user_id=7, widget_id="w-notes-existing", now_ms=2_000
    )
    assert [item["text"] for item in existing_state["todos"]] == ["已有的新数据"]
    assert _legacy_migrated_key(7, "w-notes-existing", "todos") in other.values


@pytest.mark.asyncio
async def test_legacy_focus_config_migrates_duration_and_milestones_separately():
    from app.services.workbench_personal_state_service import (
        _focus_key,
        _legacy_migrated_key,
        get_personal_state,
        migrate_legacy_personal_widget_config,
    )

    redis = FakeRedis()
    legacy = {
        "focus_minutes": "45",
        "milestones": [
            {"id": "bad:id", "title": "阶段评审", "target_date": "2027-01-01"},
            {"id": "m2", "title": "", "target_date": "2027-01-02"},
        ],
    }
    assert (
        await migrate_legacy_personal_widget_config(
            redis,
            user_id=7,
            widget_id="w-focus",
            widget_type="focus_countdown",
            legacy_config=legacy,
            now_ms=5_000,
        )
        is True
    )
    state = await get_personal_state(
        redis, user_id=7, widget_id="w-focus", now_ms=5_000
    )
    assert state["focus"]["duration_minutes"] == 45
    assert state["focus"]["remaining_seconds"] == 45 * 60
    assert state["focus"]["running"] is False
    assert [item["title"] for item in state["milestones"]] == ["阶段评审"]
    assert redis.values[_focus_key(7, "w-focus")]
    assert _legacy_migrated_key(7, "w-focus", "focus") in redis.values
    assert _legacy_migrated_key(7, "w-focus", "milestones") in redis.values

    # 非有限数值回落默认时长，不抛 OverflowError。
    other = FakeRedis()
    await migrate_legacy_personal_widget_config(
        other,
        user_id=7,
        widget_id="w-focus-inf",
        widget_type="focus_countdown",
        legacy_config={"focus_minutes": float("inf")},
        now_ms=1_000,
    )
    inf_state = await get_personal_state(
        other, user_id=7, widget_id="w-focus-inf", now_ms=1_000
    )
    assert inf_state["focus"]["duration_minutes"] == 25
