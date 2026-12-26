from __future__ import annotations

import json

import pytest
from redis.exceptions import WatchError

pytestmark = pytest.mark.no_infrastructure


class _FakePipeline:
    def __init__(self, redis):
        self._redis = redis
        self._watching: list[str] = []
        self._snapshot: dict[str, str | None] = {}
        self._queued: list[tuple[str, str]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def watch(self, *keys):
        self._watching = list(keys)
        self._snapshot = {key: self._redis.values.get(key) for key in keys}

    async def get(self, key):
        return self._redis.values.get(key)

    def multi(self):
        self._queued = []

    def set(self, key, value):
        self._queued.append((key, value))

    async def execute(self):
        for key in self._watching:
            if self._redis.values.get(key) != self._snapshot.get(key):
                raise WatchError("watched key changed")
        for key, value in self._queued:
            self._redis.values[key] = value
        return [True for _ in self._queued]


class FakeRedis:
    def __init__(self):
        self.hashes: dict[str, dict[str, str]] = {}
        self.values: dict[str, str] = {}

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
        return 1 if self.hashes.get(key, {}).pop(field, None) is not None else 0

    async def hlen(self, key):
        return len(self.hashes.get(key, {}))

    async def get(self, key):
        return self.values.get(key)

    def pipeline(self, transaction=True):
        return _FakePipeline(self)


def _action(kind: str, **kwargs):
    from app.services.workbench_personal_state_service import WorkbenchPersonalStateAction

    return WorkbenchPersonalStateAction(kind=kind, **kwargs)


@pytest.mark.asyncio
async def test_personal_state_defaults_are_empty_and_account_scoped():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    state = await get_personal_state(redis, user_id=7, now_ms=1_700_000_000_000)
    assert state["todos"] == []
    assert state["milestones"] == []
    assert state["focus"]["duration_minutes"] == 25
    assert state["focus"]["remaining_seconds"] == 1500
    assert state["focus"]["running"] is False
    assert state["focus"]["finished"] is False
    assert state["server_now_ms"] == 1_700_000_000_000

    await _run_action(redis, user_id=7, kind="add_todo", text="我的待办", now_ms=1_000)
    assert len((await get_personal_state(redis, user_id=7, now_ms=2_000))["todos"]) == 1
    assert (await get_personal_state(redis, user_id=8, now_ms=2_000))["todos"] == []


async def _run_action(redis, *, user_id: int, now_ms: int, **payload):
    from app.services.workbench_personal_state_service import apply_personal_action

    return await apply_personal_action(
        redis, user_id=user_id, action=_action(**payload), now_ms=now_ms
    )


@pytest.mark.asyncio
async def test_todo_add_toggle_and_delete_are_ordered_and_idempotent():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    await _run_action(redis, user_id=7, kind="add_todo", id="t1", text="第一条", now_ms=1_000)
    await _run_action(redis, user_id=7, kind="add_todo", id="t2", text="第二条", now_ms=2_000)
    # 同 id 重复提交（网络重试）不能覆盖第一条，也不应新增第二条。
    await _run_action(redis, user_id=7, kind="add_todo", id="t1", text="覆盖？", now_ms=3_000)

    state = await get_personal_state(redis, user_id=7, now_ms=4_000)
    assert [(t["id"], t["text"]) for t in state["todos"]] == [("t2", "第二条"), ("t1", "第一条")]

    await _run_action(redis, user_id=7, kind="toggle_todo", id="t1", done=True, now_ms=5_000)
    await _run_action(redis, user_id=7, kind="toggle_todo", id="missing", done=True, now_ms=5_000)
    state = await get_personal_state(redis, user_id=7, now_ms=6_000)
    assert state["todos"][1]["done"] is True

    await _run_action(redis, user_id=7, kind="delete_todo", id="t1", now_ms=7_000)
    await _run_action(redis, user_id=7, kind="delete_todo", id="t1", now_ms=7_000)
    state = await get_personal_state(redis, user_id=7, now_ms=8_000)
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
    state = await get_personal_state(redis, user_id=7, now_ms=1000)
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
    state = await get_personal_state(redis, user_id=7, now_ms=5_000)
    assert [m["id"] for m in state["milestones"]] == ["m1", "m2"]

    with pytest.raises(WorkbenchPersonalStateValidationError):
        await _run_action(redis, user_id=7, kind="add_milestone", id="bad", title="坏日期", target_date="2026-02-30", now_ms=5_000)
    await _run_action(redis, user_id=7, kind="delete_milestone", id="m1", now_ms=6_000)
    assert [m["id"] for m in (await get_personal_state(redis, user_id=7, now_ms=7_000))["milestones"]] == ["m2"]


@pytest.mark.asyncio
async def test_focus_start_pause_reset_and_finish_use_server_time():
    from app.services.workbench_personal_state_service import get_personal_state

    redis = FakeRedis()
    t = 1_700_000_000_000
    started = await _run_action(redis, user_id=7, kind="focus_start", now_ms=t)
    assert started["focus"]["running"] is True
    assert started["focus"]["remaining_seconds"] == 1500
    assert started["focus"]["ends_at"] == t + 1_500_000

    mid = await get_personal_state(redis, user_id=7, now_ms=t + 600_000)
    assert mid["focus"]["remaining_seconds"] == 900

    paused = await _run_action(redis, user_id=7, kind="focus_pause", now_ms=t + 600_000)
    assert paused["focus"]["running"] is False
    assert paused["focus"]["remaining_seconds"] == 900

    resumed = await _run_action(redis, user_id=7, kind="focus_start", now_ms=t + 700_000)
    assert resumed["focus"]["ends_at"] == t + 700_000 + 900_000

    finished = await get_personal_state(redis, user_id=7, now_ms=t + 2_000_000)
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
    assert (await get_personal_state(redis, user_id=7, now_ms=3_000))["focus"]["duration_minutes"] == 30


@pytest.mark.asyncio
async def test_focus_watch_conflict_retries_then_succeeds():
    from app.services.workbench_personal_state_service import apply_personal_action

    redis = FakeRedis()
    real_pipeline = redis.pipeline
    calls = {"n": 0}

    class _ConflictOncePipeline(_FakePipeline):
        async def execute(self):
            calls["n"] += 1
            if calls["n"] == 1:
                # 模拟 execute 前被别的请求改了 watched key。
                redis.values["agent:workbench:personal:focus:7"] = "{}"
                raise WatchError("watched key changed")
            return await super().execute()

    redis.pipeline = lambda transaction=True: _ConflictOncePipeline(redis)
    state = await apply_personal_action(
        redis,
        user_id=7,
        action=_action("focus_start"),
        now_ms=1_000,
    )
    assert state["focus"]["running"] is True
    assert calls["n"] >= 2
