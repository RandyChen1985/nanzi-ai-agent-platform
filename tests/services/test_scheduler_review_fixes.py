"""定时任务模块 Review 修复回归测试（无基础设施依赖）。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.ai import scheduler_service as sched_mod
from app.services.platform_timezone import (
    clear_platform_timezone_cache,
    set_cached_platform_timezone,
    to_naive_platform_datetime,
)
from app.services.task_execution_options import (
    normalize_requires_tool_execution,
    requires_tool_execution_from_task_config,
)

pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]


class _FakeExecuteResult:
    def __init__(self, *, scalar_one=None, scalars_list=None):
        self._scalar_one = scalar_one
        self._scalars_list = scalars_list if scalars_list is not None else []

    def scalar_one_or_none(self):
        return self._scalar_one

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._scalars_list))


class _FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)
        self.executed = []
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execute(self, stmt):
        self.executed.append(stmt)
        if self._responses:
            return self._responses.pop(0)
        return _FakeExecuteResult()

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True


def _session_factory(sessions):
    queue = list(sessions)

    def _factory():
        return queue.pop(0)

    return _factory


# ── 1. requires_tool_execution 选项与提示词 ───────────────────────────────────


def test_requires_tool_execution_defaults_true_and_respects_explicit_false():
    assert requires_tool_execution_from_task_config(None) is True
    assert requires_tool_execution_from_task_config({}) is True
    assert requires_tool_execution_from_task_config({"requires_tool_execution": "false"}) is True
    assert requires_tool_execution_from_task_config({"requires_tool_execution": True}) is True
    assert requires_tool_execution_from_task_config({"requires_tool_execution": False}) is False
    assert normalize_requires_tool_execution(False) is False
    assert normalize_requires_tool_execution("false") is None


def test_build_scheduled_task_prompt_relaxes_tool_rule_when_disabled():
    strict_prompt = sched_mod._build_scheduled_task_prompt(1, "主助手", "生成早报")
    relaxed_prompt = sched_mod._build_scheduled_task_prompt(
        1, "主助手", "生成早报", requires_tool_execution=False
    )

    assert "工具驱动执行" in strict_prompt
    assert "工具驱动执行" not in relaxed_prompt
    assert "直接交付执行" in relaxed_prompt


# ── 2. 时区 naive 换算（MySQL / PostgreSQL 双库对齐）────────────────────────────


def test_to_naive_platform_datetime_converts_aware_to_platform_wall_clock():
    clear_platform_timezone_cache()
    try:
        set_cached_platform_timezone("Asia/Shanghai")
        utc_dt = datetime(2026, 12, 2, 0, 30, 0, tzinfo=timezone.utc)
        converted = to_naive_platform_datetime(utc_dt)
        assert converted is not None
        assert converted.tzinfo is None
        assert converted == datetime(2026, 12, 2, 8, 30, 0)

        naive_dt = datetime(2026, 12, 2, 9, 0, 0)
        assert to_naive_platform_datetime(naive_dt) == naive_dt
        assert to_naive_platform_datetime(None) is None
    finally:
        clear_platform_timezone_cache()


# ── 3. 执行期校验：停用用户 / 不存在智能体 / 停用智能体 / 无权智能体 ──────────────


@pytest.mark.asyncio
async def test_scheduled_task_blocks_inactive_user():
    task = SimpleNamespace(
        id=101,
        user_id=7,
        name="每日巡检",
        conversation_id="task_conv_101",
        agent_id="agent_a",
        prompt="查一下",
        status=1,
        config={},
    )
    inactive_user = SimpleNamespace(
        id=7, user_name="resigned", real_name="离职员工", role="user", status=0, email=None, dept_code=None
    )

    s0 = _FakeSession([_FakeExecuteResult(scalar_one=task)])
    s1 = _FakeSession([
        _FakeExecuteResult(scalar_one=task),
        _FakeExecuteResult(scalar_one=inactive_user),
    ])

    mark_failure = AsyncMock(return_value={"consecutive_failures": 1})
    send_alert = AsyncMock()
    chat_mock = AsyncMock()

    with (
        patch.object(sched_mod, "AsyncSessionLocal", side_effect=_session_factory([s0, s1])),
        patch.object(sched_mod, "_acquire_task_execution_lock", new=AsyncMock(return_value="tok")),
        patch.object(sched_mod, "_release_task_execution_lock", new=AsyncMock()),
        patch.object(sched_mod, "_start_lock_heartbeat", return_value=None),
        patch.object(sched_mod, "_mark_task_failure", new=mark_failure),
        patch.object(sched_mod, "_send_task_failure_alert", new=send_alert),
        patch("app.services.ai.agent_service.agent_service.chat_completion", new=chat_mock),
    ):
        await sched_mod._scheduled_task_wrapper(101)

    chat_mock.assert_not_awaited()
    mark_failure.assert_awaited_once()
    assert "停用" in mark_failure.call_args.kwargs["error"]
    assert mark_failure.call_args.kwargs.get("increment_trigger") is True
    send_alert.assert_awaited_once()
    assert 101 not in sched_mod._LOCAL_RUNNING_TASK_IDS


@pytest.mark.asyncio
async def test_scheduled_task_blocks_disabled_agent_instead_of_fallback():
    task = SimpleNamespace(
        id=102,
        user_id=8,
        name="报表任务",
        conversation_id="task_conv_102",
        agent_id="agent_disabled",
        prompt="查数据",
        status=1,
        config={},
    )
    active_user = SimpleNamespace(
        id=8, user_name="alice", real_name="Alice", role="user", status=1, email=None, dept_code=None
    )
    disabled_agent = SimpleNamespace(id="agent_disabled", display_name="已下线专家", is_enabled=False)

    s0 = _FakeSession([_FakeExecuteResult(scalar_one=task)])
    s1 = _FakeSession([
        _FakeExecuteResult(scalar_one=task),
        _FakeExecuteResult(scalar_one=active_user),
        _FakeExecuteResult(scalar_one=disabled_agent),
    ])

    mark_failure = AsyncMock(return_value={"consecutive_failures": 1})
    chat_mock = AsyncMock()

    with (
        patch.object(sched_mod, "AsyncSessionLocal", side_effect=_session_factory([s0, s1])),
        patch.object(sched_mod, "_acquire_task_execution_lock", new=AsyncMock(return_value="tok")),
        patch.object(sched_mod, "_release_task_execution_lock", new=AsyncMock()),
        patch.object(sched_mod, "_start_lock_heartbeat", return_value=None),
        patch.object(sched_mod, "_mark_task_failure", new=mark_failure),
        patch.object(sched_mod, "_send_task_failure_alert", new=AsyncMock()),
        patch("app.services.ai.agent_service.agent_service.chat_completion", new=chat_mock),
    ):
        await sched_mod._scheduled_task_wrapper(102)

    chat_mock.assert_not_awaited()
    mark_failure.assert_awaited_once()
    assert "已停用" in mark_failure.call_args.kwargs["error"]


@pytest.mark.asyncio
async def test_scheduled_task_blocks_revoked_agent_permission():
    task = SimpleNamespace(
        id=103,
        user_id=9,
        name="权限被回收任务",
        conversation_id="task_conv_103",
        agent_id="agent_private",
        prompt="查数据",
        status=1,
        config={},
    )
    active_user = SimpleNamespace(
        id=9, user_name="bob", real_name="Bob", role="user", status=1, email=None, dept_code=None
    )
    enabled_agent = SimpleNamespace(id="agent_private", display_name="私有专家", is_enabled=True)

    s0 = _FakeSession([_FakeExecuteResult(scalar_one=task)])
    s1 = _FakeSession([
        _FakeExecuteResult(scalar_one=task),
        _FakeExecuteResult(scalar_one=active_user),
        _FakeExecuteResult(scalar_one=enabled_agent),
    ])

    mark_failure = AsyncMock(return_value={"consecutive_failures": 1})
    chat_mock = AsyncMock()

    with (
        patch.object(sched_mod, "AsyncSessionLocal", side_effect=_session_factory([s0, s1])),
        patch.object(sched_mod, "_acquire_task_execution_lock", new=AsyncMock(return_value="tok")),
        patch.object(sched_mod, "_release_task_execution_lock", new=AsyncMock()),
        patch.object(sched_mod, "_start_lock_heartbeat", return_value=None),
        patch.object(sched_mod, "_mark_task_failure", new=mark_failure),
        patch.object(sched_mod, "_send_task_failure_alert", new=AsyncMock()),
        patch(
            "app.services.ai.agent_manager.AgentManagerService.list_allowed_agents",
            new=AsyncMock(return_value=[SimpleNamespace(id="other_agent")]),
        ),
        patch("app.services.ai.agent_service.agent_service.chat_completion", new=chat_mock),
    ):
        await sched_mod._scheduled_task_wrapper(103)

    chat_mock.assert_not_awaited()
    mark_failure.assert_awaited_once()
    assert "无权使用" in mark_failure.call_args.kwargs["error"]


# ── 4. 僵尸 running 清理：Redis 异常/离线 & 本地运行中绝不误杀 ───────────────────


@pytest.mark.asyncio
async def test_cleanup_stale_running_skips_when_redis_unavailable_or_error():
    svc = sched_mod.TaskSchedulerService()
    running_task = SimpleNamespace(
        id=201,
        config={"task_metrics": {"last_status": "running"}},
    )
    write_mock = AsyncMock()

    # 场景 1: redis_client is None -> 跳过，不误杀
    with (
        patch.object(sched_mod.redis, "redis_client", None),
        patch.object(sched_mod, "_write_task_metrics", new=write_mock),
    ):
        await svc._cleanup_stale_running_tasks()
    write_mock.assert_not_awaited()

    # 场景 2: redis.get 抛异常 -> 跳过，不误杀
    flaky_redis = MagicMock()
    flaky_redis.get = AsyncMock(side_effect=ConnectionError("redis timeout"))
    s_db = _FakeSession([_FakeExecuteResult(scalars_list=[running_task])])
    with (
        patch.object(sched_mod.redis, "redis_client", flaky_redis),
        patch.object(sched_mod, "AsyncSessionLocal", return_value=s_db),
        patch.object(sched_mod, "_write_task_metrics", new=write_mock),
    ):
        await svc._cleanup_stale_running_tasks()
    write_mock.assert_not_awaited()

    # 场景 3: 本进程正在运行 -> 跳过，不误杀
    ok_redis = MagicMock()
    ok_redis.get = AsyncMock(return_value=None)
    s_db2 = _FakeSession([_FakeExecuteResult(scalars_list=[running_task])])
    sched_mod._LOCAL_RUNNING_TASK_IDS.add(201)
    try:
        with (
            patch.object(sched_mod.redis, "redis_client", ok_redis),
            patch.object(sched_mod, "AsyncSessionLocal", return_value=s_db2),
            patch.object(sched_mod, "_write_task_metrics", new=write_mock),
        ):
            await svc._cleanup_stale_running_tasks()
        write_mock.assert_not_awaited()
    finally:
        sched_mod._LOCAL_RUNNING_TASK_IDS.discard(201)


# ── 5. 审计日志分区维护任务：Redis 为 None 时降级放行 ────────────────────────────


@pytest.mark.asyncio
async def test_audit_log_maintenance_degrades_when_redis_is_none():
    expand_mock = AsyncMock()
    prune_mock = AsyncMock(return_value={"audit": 0})
    mcp_prune_mock = AsyncMock(return_value=0)
    inbox_purge_mock = AsyncMock(return_value=0)

    with (
        patch.object(sched_mod.redis, "redis_client", None),
        patch.object(sched_mod, "AsyncSessionLocal", return_value=_FakeSession([])),
        patch("app.services.partition_service.PartitionService.expand_partitions", new=expand_mock),
        patch("app.services.partition_service.PartitionService.prune_expired_logs", new=prune_mock),
        patch("app.services.config_service.ConfigService.get", new=AsyncMock(return_value="90")),
        patch("app.services.mcp.outbound_audit.prune_mcp_outbound_audit_logs", new=mcp_prune_mock),
        patch(
            "app.services.portal_notification_service.PortalNotificationService.purge_older_than",
            new=inbox_purge_mock,
        ),
    ):
        await sched_mod._system_audit_log_maintenance_job()

    expand_mock.assert_awaited_once()
    prune_mock.assert_awaited_once()


# ── 6. Leader 租约锁防多启 ──────────────────────────────────────────────────────


def test_holds_leader_lock_requires_token_and_running_scheduler():
    svc = object.__new__(sched_mod.TaskSchedulerService)
    svc._leader_lock_token = None
    svc._scheduler = None
    assert svc.holds_leader_lock() is False

    fake = MagicMock()
    fake.running = True
    svc._scheduler = fake
    svc._leader_lock_token = "tok"
    assert svc.holds_leader_lock() is True

    fake.running = False
    assert svc.holds_leader_lock() is False


@pytest.mark.asyncio
async def test_scheduler_start_enters_standby_when_leader_lock_held_by_another_node():
    svc = object.__new__(sched_mod.TaskSchedulerService)
    svc._scheduler = None
    svc._leader_lock_token = None
    svc._leader_heartbeat = None
    svc._standby_task = None
    svc._tz_reloading = False
    svc._stopping = False

    try:
        with patch.object(sched_mod, "_acquire_redis_lock", new=AsyncMock(return_value=None)):
            await svc.start()

        assert svc._scheduler is None
        assert svc._leader_lock_token is None
        assert svc.holds_leader_lock() is False
        assert svc._standby_task is not None and not svc._standby_task.done()
    finally:
        await svc.stop()
        assert svc._standby_task is None


@pytest.mark.asyncio
async def test_scheduler_shuts_down_and_enters_standby_on_leader_lock_lost():
    svc = object.__new__(sched_mod.TaskSchedulerService)
    fake_scheduler = MagicMock()
    fake_scheduler.running = True
    svc._scheduler = fake_scheduler
    svc._leader_lock_token = "old-token"
    svc._leader_heartbeat = None
    svc._standby_task = None
    svc._tz_reloading = False
    svc._stopping = False

    try:
        await svc._on_leader_lock_lost()
        fake_scheduler.shutdown.assert_called_once_with(wait=False)
        assert svc._scheduler is None
        assert svc._leader_lock_token is None
        assert svc._standby_task is not None and not svc._standby_task.done()
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_start_releases_lock_on_cancellation():
    import asyncio

    svc = object.__new__(sched_mod.TaskSchedulerService)
    svc._scheduler = None
    svc._leader_lock_token = None
    svc._leader_heartbeat = None
    svc._standby_task = None
    svc._reconcile_jobs_cache = None
    svc._tz_reloading = False
    svc._stopping = False

    release_mock = AsyncMock()
    with (
        patch.object(sched_mod, "_acquire_redis_lock", new=AsyncMock(return_value="tok-cancel")),
        patch.object(sched_mod, "_start_lock_heartbeat", return_value=None),
        patch.object(sched_mod, "_release_redis_lock", new=release_mock),
        patch.object(sched_mod, "_build_jobstore_url", side_effect=asyncio.CancelledError()),
    ):
        with pytest.raises(asyncio.CancelledError):
            await svc.start()

    release_mock.assert_awaited_once()
    assert svc._leader_lock_token is None
    assert svc._scheduler is None


@pytest.mark.asyncio
async def test_timezone_reload_does_not_revive_scheduler_after_stop():
    svc = object.__new__(sched_mod.TaskSchedulerService)
    fake_scheduler = MagicMock()
    fake_scheduler.running = True
    svc._scheduler = fake_scheduler
    svc._leader_lock_token = None
    svc._leader_heartbeat = None
    svc._standby_task = None
    svc._reconcile_jobs_cache = None
    svc._tz_reloading = False
    svc._stopping = False

    start_mock = AsyncMock()

    async def _shutdown_and_mark_stopping():
        svc._scheduler = None
        svc._stopping = True

    with (
        patch.object(svc, "_shutdown_local_scheduler", side_effect=_shutdown_and_mark_stopping),
        patch.object(svc, "start", new=start_mock),
    ):
        await svc.apply_platform_timezone_change()

    start_mock.assert_not_awaited()
    assert svc._scheduler is None


# ── 7. 非法 cron 清理旧 Job（含仅有残留 retry job 的情况）──────────────────────


@pytest.mark.asyncio
async def test_add_job_to_memory_removes_stale_job_and_retry_when_cron_invalid():
    svc = object.__new__(sched_mod.TaskSchedulerService)
    fake_scheduler = MagicMock()
    stale_retry = SimpleNamespace(id="task_55_retry_1", trigger="old")
    fake_scheduler.get_job.side_effect = lambda jid: stale_retry if jid == "task_55_retry_1" else None
    svc._scheduler = fake_scheduler
    svc._reconcile_jobs_cache = {"task_55_retry_1": stale_retry}

    bad_task = SimpleNamespace(id=55, name="坏表达式任务", cron_expr="0 0 1 * 1")
    await svc._add_job_to_memory(bad_task)

    fake_scheduler.remove_job.assert_called_with("task_55_retry_1")


# ── 8. 多节点对账：平台时区变更触发异步重载 ─────────────────────────────────────


@pytest.mark.asyncio
async def test_reconcile_platform_timezone_triggers_reload_on_change():
    clear_platform_timezone_cache()
    set_cached_platform_timezone("Asia/Shanghai")
    svc = object.__new__(sched_mod.TaskSchedulerService)
    svc._scheduler = SimpleNamespace(timezone="Asia/Shanghai")
    svc._tz_reloading = False

    spawned = []

    def _fake_spawn(coro, *, label=""):
        spawned.append(label)
        coro.close()
        return MagicMock()

    try:
        with (
            patch("app.services.config_service.ConfigService.get", new=AsyncMock(return_value="UTC")),
            patch.object(sched_mod, "spawn_background_task", side_effect=_fake_spawn),
        ):
            changed = await svc.reconcile_platform_timezone()
        assert changed is True
        assert spawned == ["reconcile_platform_timezone"]
    finally:
        clear_platform_timezone_cache()


# ── 9. AI 工具 get_my_tasks 仅查当前用户（即使 admin）───────────────────────────


@pytest.mark.asyncio
async def test_get_my_tasks_tool_always_scopes_to_current_user():
    from app.services.ai.tools.task_manager_tools import get_my_tasks

    admin_ctx = SimpleNamespace(user_id=1, is_admin=True)
    list_mock = AsyncMock(return_value=[])

    with (
        patch("app.services.ai.tools.task_manager_tools.get_current_agent_context", return_value=admin_ctx),
        patch("app.services.ai.tools.task_manager_tools.AsyncSessionLocal", return_value=_FakeSession([])),
        patch("app.services.ai.tools.task_manager_tools.TaskCenterService.list_tasks", new=list_mock),
    ):
        raw_fn = getattr(get_my_tasks, "func", get_my_tasks)
        result = await raw_fn()

    assert "no scheduled tasks" in result
    list_mock.assert_awaited_once()
    assert list_mock.call_args.kwargs["user_id"] == 1
    assert list_mock.call_args.kwargs["is_admin"] is False


# ── 10. 静态契约守卫：系统任务 misfire、巡检 task_metrics、chatbi 时区、验证脚本 ──


def test_scheduler_review_fixes_static_contracts():
    sched_src = (ROOT / "app/services/ai/scheduler_service.py").read_text(encoding="utf-8")
    meta_src = (ROOT / "app/api/portal/endpoints/metadata.py").read_text(encoding="utf-8")
    monitor_src = (ROOT / "app/api/portal/endpoints/chatbi_monitors.py").read_text(encoding="utf-8")
    verify_src = (ROOT / "tests/verify_scheduler_trigger.py").read_text(encoding="utf-8")

    # 6 个系统每日维护任务均带 misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC
    assert sched_src.count("misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC") >= 6
    # 对账循环纳入平台时区与第三方用户同步
    assert "await scheduler_service.reconcile_platform_timezone()" in sched_src
    assert "await scheduler_service.reschedule_third_party_user_sync()" in sched_src
    # 巡检接口对齐 task_metrics
    assert 'task_cfg.get("task_metrics")' in meta_src
    assert 'merged_config["task_metrics"]' in meta_src
    # ChatBI 监控订阅使用平台时区而非硬编码 Asia/Shanghai
    assert 'timezone="Asia/Shanghai"' not in monitor_src
    assert "get_cached_platform_timezone()" in monitor_src
    # 验证脚本兼容隔离运行会话前缀
    assert "_task_run_conversation_prefix" in verify_src
