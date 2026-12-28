import pytest
import asyncio
from unittest.mock import AsyncMock, patch
from datetime import datetime
from sqlalchemy import select, delete

from app.models.task import AgentScheduledTask
from app.services.ai.scheduler_service import scheduler_service
from app.core.orm import AsyncSessionLocal
from app.models.user import User
from app.services.ai.scheduler_service import (
    _build_scheduled_task_prompt,
    _is_incomplete_task_result,
    _new_task_run_conversation_id,
    _normalize_task_metrics,
    _should_alert_delivery_failure,
    _should_alert_failure,
    _task_constraints_from_config,
    _task_permission_options,
    execution_timeout_from_task_config,
    retry_policy_from_task_config,
)


@pytest.fixture(autouse=True)
def _ignore_foreign_scheduler_leader_lease(monkeypatch):
    """别让本机另一个存活节点（如 dev uvicorn）持有的 scheduler leader 租约挡住这几个用例。

    它们验证的是本进程 start/stop/upsert 的调度器行为。本机开着 dev 服务时 Redis 的
    ``lock:scheduler_leader`` 会被持续续租，``start()`` 于是进入 Standby、``_scheduler``
    保持 None，用例随机失败。这里只把 leader 租约的获取降级为「无锁单实例」；
    其它执行锁仍走真实实现。
    """

    from app.services.ai import scheduler_service as scheduler_module

    original_acquire = scheduler_module._acquire_redis_lock

    async def fake_acquire(lock_key, ttl_sec, *, label):
        if lock_key == scheduler_module._SCHEDULER_LEADER_LOCK_KEY:
            return ""
        return await original_acquire(lock_key, ttl_sec, label=label)

    monkeypatch.setattr(scheduler_module, "_acquire_redis_lock", fake_acquire)


@pytest.mark.no_infrastructure
def test_task_permission_options_auto_allow_runtime_tools():
    assert _task_permission_options() == {"approval_mode": "unattended"}
    assert _task_permission_options({"approval_mode": "ask"}) == {"approval_mode": "ask"}
    assert _task_permission_options({"approval_mode": "deny"}) == {"approval_mode": "deny"}
    assert _task_permission_options({"approval_mode": "unattended"}) == {
        "approval_mode": "unattended"
    }


@pytest.mark.no_infrastructure
def test_task_run_conversation_id_is_unique_child_conversation():
    first = _new_task_run_conversation_id("task_conv_abc123")
    second = _new_task_run_conversation_id("task_conv_abc123")

    assert first.startswith("task_conv_abc123_run_")
    assert second.startswith("task_conv_abc123_run_")
    assert first != second
    assert len(first) <= 50


@pytest.mark.no_infrastructure
def test_scheduled_task_prompt_requires_real_tool_execution():
    prompt = _build_scheduled_task_prompt(24, "主助手(Main)", "检查机器负载并发送钉钉")

    assert "【🌐 TaskCenter 自动化全局执行规则】" in prompt
    assert "无人值守模式" in prompt
    assert "工具驱动执行" in prompt
    assert "最终可见正文只交付结果" in prompt
    assert "禁止在正文中输出中间思考" in prompt
    assert "【📋 任务执行指令 - ID: 24】@主助手(Main)" in prompt
    assert "检查机器负载并发送钉钉" in prompt
    assert "【结果通知说明】" not in prompt


@pytest.mark.no_infrastructure
def test_scheduled_task_prompt_appends_notification_channels_supplement():
    prompt = _build_scheduled_task_prompt(
        24,
        "主助手(Main)",
        "检查机器负载",
        notification_channels=["portal", "dingtalk"],
    )

    assert "检查机器负载" in prompt
    assert "【结果通知说明】" in prompt
    assert "TaskCenter 统一投递" in prompt
    assert "无需、也不应调用" in prompt
    assert "send_portal_notification" in prompt
    assert "send_dingtalk_message" in prompt
    assert "禁止夹带中间思考" in prompt
    assert "最终可见正文只交付结果" in prompt


@pytest.mark.no_infrastructure
def test_incomplete_task_result_detects_pending_and_busy_states():
    assert _is_incomplete_task_result({
        "status": "awaiting_external_execution",
        "content": "需要外部执行",
    })
    assert _is_incomplete_task_result({
        "status": "awaiting_permission",
        "content": "需要确认",
    })
    assert _is_incomplete_task_result({
        "status": "error",
        "content": "当前会话正在处理中，请稍后再试。",
    })
    assert _is_incomplete_task_result({
        "status": "error",
        "content": "自动任务未实际调用任何工具，本次只产生了模型回复。",
    })
    assert _is_incomplete_task_result({
        "status": "error",
        "content": "模型调用失败",
    })
    assert not _is_incomplete_task_result({
        "status": "success",
        "content": "执行完成",
    })


@pytest.mark.no_infrastructure
def test_task_metrics_normalization_and_alert_cadence():
    metrics = _normalize_task_metrics({
        "task_metrics": {
            "trigger_count": "2",
            "failure_count": "1",
            "consecutive_failures": "3",
            "health_status": "error",
        }
    })

    assert metrics["trigger_count"] == 2
    assert metrics["success_count"] == 0
    assert metrics["failure_count"] == 1
    assert metrics["consecutive_failures"] == 3
    assert metrics["health_status"] == "error"
    assert _should_alert_failure(metrics)
    assert _should_alert_failure({"consecutive_failures": 1})
    assert not _should_alert_failure({"consecutive_failures": 2})


@pytest.mark.no_infrastructure
def test_task_metrics_defaults_include_delivery_fields():
    """结果投递状态与任务执行成败解耦，指标里单独记录 delivery 维度。"""
    metrics = _normalize_task_metrics({})

    assert metrics["last_delivery_status"] is None
    assert metrics["last_delivery_error"] is None
    assert metrics["last_delivery_at"] is None
    assert metrics["delivery_failure_streak"] == 0

    metrics = _normalize_task_metrics({"task_metrics": {"delivery_failure_streak": "2"}})
    assert metrics["delivery_failure_streak"] == 2


@pytest.mark.no_infrastructure
def test_delivery_failure_alert_cadence():
    assert _should_alert_delivery_failure({"delivery_failure_streak": 1})
    assert not _should_alert_delivery_failure({"delivery_failure_streak": 2})
    assert _should_alert_delivery_failure({"delivery_failure_streak": 3})
    assert _should_alert_delivery_failure({"delivery_failure_streak": 6})
    assert not _should_alert_delivery_failure({"delivery_failure_streak": 0})


@pytest.mark.no_infrastructure
def test_execution_timeout_from_task_config_clamped():
    assert execution_timeout_from_task_config(None) == 1800
    assert execution_timeout_from_task_config({}) == 1800
    assert execution_timeout_from_task_config({"execution_timeout_seconds": "600"}) == 600
    assert execution_timeout_from_task_config({"execution_timeout_seconds": 10}) == 60
    assert execution_timeout_from_task_config({"execution_timeout_seconds": 999999}) == 7200
    assert execution_timeout_from_task_config({"execution_timeout_seconds": "abc"}) == 1800


@pytest.mark.no_infrastructure
def test_retry_policy_from_task_config_defaults_and_clamps():
    assert retry_policy_from_task_config(None) == (0, 300)
    assert retry_policy_from_task_config({}) == (0, 300)
    assert retry_policy_from_task_config({"max_retries": 2, "retry_delay_seconds": 600}) == (2, 600)
    assert retry_policy_from_task_config({"max_retries": 99, "retry_delay_seconds": 5}) == (3, 60)
    assert retry_policy_from_task_config({"max_retries": -1, "retry_delay_seconds": 999999}) == (0, 3600)

@pytest.fixture
async def cleanup_tasks():
    yield
    async with AsyncSessionLocal() as session:
        # 只清本套测试自己建的（test_user 名下）。原先这里是
        # delete(AgentScheduledTask) —— 无 WHERE，跑一次测试就把所有真实用户
        # 的定时任务清空，且立即 commit。测试连的是真实开发库，没有任何隔离。
        from app.models.user import User

        await session.execute(
            delete(AgentScheduledTask).where(
                AgentScheduledTask.user_id.in_(
                    select(User.id).where(User.user_name == "test_user")
                )
            )
        )
        await session.commit()

@pytest.mark.asyncio
async def test_scheduler_lifecycle():
    """Test start and stop of scheduler."""
    try:
        await scheduler_service.start()
        assert scheduler_service._scheduler.running is True
        
        await scheduler_service.stop()
        assert scheduler_service._scheduler is None
    finally:
        if scheduler_service._scheduler and scheduler_service._scheduler.running:
            await scheduler_service.stop()

@pytest.fixture
async def seed_test_agent():
    """确保 test_agent 存在且启用，供执行期智能体校验通过。"""
    from app.models.agent import AIAgent

    async with AsyncSessionLocal() as session:
        agent = (await session.execute(select(AIAgent).where(AIAgent.id == "test_agent"))).scalar_one_or_none()
        created = False
        if agent is None:
            agent = AIAgent(
                id="test_agent",
                name="test_agent",
                display_name="test_agent",
                is_enabled=True,
                is_system=True,
            )
            session.add(agent)
            await session.commit()
            created = True
        elif not agent.is_enabled:
            agent.is_enabled = True
            await session.commit()
    try:
        yield agent
    finally:
        if created:
            async with AsyncSessionLocal() as session:
                await session.execute(delete(AIAgent).where(AIAgent.id == "test_agent"))
                await session.commit()


@pytest.mark.asyncio
async def test_upsert_and_run_task(seed_data, seed_test_agent, cleanup_tasks):
    """Test adding a task and manually running it."""
    async with AsyncSessionLocal() as session:
        # Get test user
        res = await session.execute(select(User).where(User.user_name == "test_user"))
        user = res.scalar_one()
        
        # Create a task
        task = AgentScheduledTask(
            name="Test Task",
            user_id=user.id,
            agent_id="test_agent",
            conversation_id="test_conv",
            cron_expr="0 0 * * *", # Daily at midnight
            prompt="Hello world",
            status=1
        )
        session.add(task)
        await session.commit()
        await session.refresh(task)
        
        # Start scheduler
        await scheduler_service.start()
        
        try:
            # Sync to scheduler
            await scheduler_service.upsert_task(task)
            
            # Verify it's in scheduler
            job = scheduler_service._scheduler.get_job(f"task_{task.id}")
            assert job is not None
            
            # Mock agent_service & allowed agents
            with patch(
                "app.services.ai.agent_manager.AgentManagerService.list_allowed_agents",
                new=AsyncMock(return_value=[seed_test_agent]),
            ), patch("app.services.ai.agent_service.agent_service.chat_completion", new_callable=AsyncMock) as mock_chat:
                mock_chat.return_value = {"content": "Mocked Response"}
                
                # Run manually
                await scheduler_service.run_task(task.id, is_manual=True)
                
                # Verify mock was called
                mock_chat.assert_called_once()
                args, kwargs = mock_chat.call_args
                assert kwargs["agent_id"] == "test_agent"
                assert kwargs["conversation_id"].startswith("test_conv_run_")
                assert kwargs["conversation_id"] != "test_conv"
                msg_content = kwargs["messages"][0]["content"]
                # 实现文案已改为「【📋 任务执行指令 - ID: {id}】@agent」
                assert "任务执行指令 - ID: " in msg_content
                assert "@test_agent" in msg_content
                # 正文改为「【📋 任务执行指令 - ID: {id}】@agent」后直接跟原始 prompt，
                # 不再有「请立即实际执行任务」「任务内容：」这两个包装前缀
                assert "Hello world" in msg_content
                assert kwargs["user_info"]["user_id"] == user.id
                assert kwargs["user_info"]["is_scheduled_task"] is True
                assert kwargs["user_info"]["requires_tool_execution"] is True
                
            # Verify DB was updated - use a fresh session to avoid cache
            async with AsyncSessionLocal() as verify_session:
                stmt = select(AgentScheduledTask).where(AgentScheduledTask.id == task.id)
                res = await verify_session.execute(stmt)
                updated_task = res.scalar_one()
                assert updated_task.run_count == 1
                assert updated_task.last_run_at is not None
        finally:
            await scheduler_service.stop()

@pytest.mark.asyncio
async def test_manual_task_busy_does_not_update_run_metadata(seed_data, seed_test_agent, cleanup_tasks):
    """A busy conversation response means the task did not actually execute."""
    async with AsyncSessionLocal() as session:
        res = await session.execute(select(User).where(User.user_name == "test_user"))
        user = res.scalar_one()

        task = AgentScheduledTask(
            name="Busy Test",
            user_id=user.id,
            agent_id="test_agent",
            conversation_id="test_conv_busy",
            cron_expr="0 0 * * *",
            prompt="Hello world",
            status=1,
        )
        session.add(task)
        await session.commit()
        await session.refresh(task)

        with patch(
            "app.services.ai.agent_manager.AgentManagerService.list_allowed_agents",
            new=AsyncMock(return_value=[seed_test_agent]),
        ), patch("app.services.ai.agent_service.agent_service.chat_completion", new_callable=AsyncMock) as mock_chat:
            mock_chat.return_value = {
                "trace_id": "busy-trace",
                "status": "error",
                "content": "当前会话正在处理中，请稍后再试。",
            }

            await scheduler_service.run_task(task.id, is_manual=True)

        async with AsyncSessionLocal() as verify_session:
            stmt = select(AgentScheduledTask).where(AgentScheduledTask.id == task.id)
            res = await verify_session.execute(stmt)
            updated_task = res.scalar_one()
            assert updated_task.run_count == 0
            assert updated_task.last_run_id is None
            assert updated_task.last_run_at is None

@pytest.mark.asyncio
async def test_disable_task(seed_data, cleanup_tasks):
    """Test disabling a task removes it from scheduler."""
    async with AsyncSessionLocal() as session:
        res = await session.execute(select(User).where(User.user_name == "test_user"))
        user = res.scalar_one()
        
        task = AgentScheduledTask(
            name="Disable Test",
            user_id=user.id,
            agent_id="test_agent",
            conversation_id="test_conv_disable",
            cron_expr="0 0 * * *",
            prompt="Bye world",
            status=1
        )
        session.add(task)
        await session.commit()
        await session.refresh(task)
        
        await scheduler_service.start()
        try:
            await scheduler_service.upsert_task(task)
            assert scheduler_service._scheduler.get_job(f"task_{task.id}") is not None
            
            # Disable
            task.status = 0
            await scheduler_service.upsert_task(task)
            assert scheduler_service._scheduler.get_job(f"task_{task.id}") is None
            
        finally:
            await scheduler_service.stop()


@pytest.mark.no_infrastructure
def test_task_constraints_from_config_reads_trimmed_text():
    assert (
        _task_constraints_from_config({"task_constraints": "  禁止图表  "})
        == "禁止图表"
    )


@pytest.mark.no_infrastructure
@pytest.mark.parametrize(
    "raw_config",
    [None, "not-a-dict", {}, {"task_constraints": None}, {"task_constraints": "   "}],
)
def test_task_constraints_from_config_returns_empty_for_absent_or_blank(raw_config):
    assert _task_constraints_from_config(raw_config) == ""
