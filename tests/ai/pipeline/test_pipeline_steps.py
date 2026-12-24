"""Tests for AgentService pipeline steps (Phase 1)."""

import asyncio
import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.ai.pipeline.context import PipelineContext
from app.services.ai.pipeline.steps.finalize_step import FinalizeStep
from app.services.ai.pipeline.steps.preflight_step import PreflightStep


@pytest.mark.asyncio
async def test_preflight_step_init_chunk_and_success():
    """Verify that PreflightStep emits initial chunk and passes when quota is ok."""
    context = PipelineContext(
        messages=[{"role": "user", "content": "hello world"}],
        user_info={"user_id": 123, "username": "tester"},
        conversation_id="conv_test_1",
    )
    context.lane_user_id = 123

    step = PreflightStep()

    with patch.object(step, "_quota_block_message", new_callable=AsyncMock) as mock_quota, \
         patch("app.services.ai.runtime.session_run_lane.conversation_run_lane.is_locked", new_callable=AsyncMock) as mock_is_locked:
        mock_quota.return_value = None
        mock_is_locked.return_value = False

        chunks = []
        async for chunk in step.run(context):
            chunks.append(chunk)

        assert len(chunks) >= 1
        assert chunks[0]["status"] == "init"
        assert chunks[0]["trace_id"] == context.trace_id
        assert context.execution_status == "success"
        assert context.messages[0]["content"] == "hello world"


@pytest.mark.asyncio
async def test_preflight_step_quota_block():
    """Verify that PreflightStep stops early when user quota is exceeded."""
    context = PipelineContext(
        messages=[{"role": "user", "content": "run query"}],
        user_info={"user_id": 999, "username": "no_quota"},
        conversation_id="conv_test_quota",
    )
    context.lane_user_id = 999

    step = PreflightStep()

    with patch.object(step, "_quota_block_message", new_callable=AsyncMock) as mock_quota:
        mock_quota.return_value = "账户 Token 配额已耗尽，请充值后重试。"

        chunks = []
        async for chunk in step.run(context):
            chunks.append(chunk)

        assert len(chunks) == 2
        assert chunks[0]["status"] == "init"
        assert chunks[1]["type"] == "error"
        assert chunks[1]["status"] == "quota_exceeded"
        assert "配额已耗尽" in chunks[1]["content"]
        assert context.execution_status == "quota_exceeded"


@pytest.mark.asyncio
async def test_finalize_step_token_aggregation_and_status():
    """Verify that FinalizeStep aggregates tokens and reports run status."""
    from app.schemas.agent import AgentExecutionStep

    context = PipelineContext(
        messages=[{"role": "user", "content": "analyze table"}],
        user_info={"user_id": 123},
        conversation_id="conv_test_finalize",
    )
    context.lane_user_id = 123
    context.full_response_content = "Here is your data analysis result."
    context.execution_status = "success"
    context.trace_buffer = [
        AgentExecutionStep(step_number=1, event_type="thought", raw_log="analyzing")
    ]

    step = FinalizeStep()

    with patch("app.services.ai.pipeline.steps.finalize_step.aggregate_tokens_from_trace_buffer") as mock_agg, \
         patch("app.services.ai.agent_service._persist_assistant_message_and_summary", new_callable=AsyncMock) as mock_persist, \
         patch("app.services.ai.agent_service._should_persist_turn_history", return_value=True):
        mock_agg.return_value = (100, 200, 300)

        chunks = []
        async for chunk in step.run(context):
            chunks.append(chunk)

        meta_chunk = next((c for c in chunks if c.get("type") == "meta"), None)
        assert meta_chunk is not None
        assert meta_chunk["prompt_tokens"] == 100
        assert meta_chunk["completion_tokens"] == 200
        assert meta_chunk["total_tokens"] == 300

        status_chunk = next((c for c in chunks if c.get("type") == "run_status"), None)
        assert status_chunk is not None
        assert status_chunk["status"] == "success"
        assert status_chunk["persisting"] is True

        mock_persist.assert_awaited_once()


@pytest.mark.asyncio
async def test_context_step_history_loading_and_window():
    """Verify that ContextStep loads server history, saves user message, and trims context window."""
    from app.services.ai.pipeline.steps.context_step import ContextStep

    context = PipelineContext(
        messages=[{"role": "user", "content": "hello agent"}],
        user_info={"user_id": 123},
        conversation_id="conv_context_test",
    )
    context.shared_state["process_timeline"] = []

    step = ContextStep()

    fake_history = [
        {"role": "user", "content": "prev query"},
        {"role": "assistant", "content": "prev answer"},
    ]

    with patch("app.services.ai.memory_service.memory_service.get_history", new_callable=AsyncMock) as mock_get_history, \
         patch("app.services.ai.memory_service.memory_service.add_message", new_callable=AsyncMock) as mock_add_message, \
         patch("app.services.ai.memory_service.memory_service.get_context_snapshot", new_callable=AsyncMock) as mock_snapshot, \
         patch("app.services.config_service.ConfigService.get", new_callable=AsyncMock) as mock_config:
        mock_get_history.return_value = fake_history
        mock_snapshot.return_value = None
        mock_config.return_value = "50"

        chunks = []
        async for chunk in step.run(context):
            chunks.append(chunk)

        mock_get_history.assert_awaited_once_with("123", "conv_context_test")
        mock_add_message.assert_awaited_once_with(
            "123", "conv_context_test", "user", "hello agent", files=None
        )

        history_log = next((c for c in chunks if c.get("id") == "context:history"), None)
        assert history_log is not None
        assert "会话 conv_context_test" in history_log["details"]
        assert len(context.messages) == 3
        assert context.messages[-1]["content"] == "hello agent"
        assert context.shared_state["user_query"] == "hello agent"
        assert context.user_query == "hello agent"


@pytest.mark.asyncio
async def test_context_step_without_conversation_id():
    """Verify that ContextStep skips server history when conversation_id is None."""
    from app.services.ai.pipeline.steps.context_step import ContextStep

    context = PipelineContext(
        messages=[{"role": "user", "content": "one shot test"}],
        user_info={"user_id": 123},
        conversation_id=None,
    )
    context.shared_state["process_timeline"] = []

    step = ContextStep()

    with patch("app.services.ai.memory_service.memory_service.get_history", new_callable=AsyncMock) as mock_get_history:
        chunks = []
        async for chunk in step.run(context):
            chunks.append(chunk)

        mock_get_history.assert_not_called()
        history_log = next((c for c in chunks if c.get("id") == "context:history"), None)
        assert history_log is not None
        assert "未绑定会话" in history_log["details"]
        assert len(context.messages) == 1



@pytest.mark.asyncio
async def test_assemble_step_prompt_building_and_boundary():
    """Verify that AssembleStep compiles layered system prompt and injects boundary."""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep
    from app.services.ai.agent_prompts import AgentServicePrompts

    class DummyAgentConfig:
        name = "test_bot"
        system_prompt = "You are a helpful test bot."
        engine_type = "LOCAL"

    dummy_config = DummyAgentConfig()
    context = PipelineContext(
        messages=[{"role": "user", "content": "help me"}],
        user_info={"user_id": 123},
        conversation_id="conv_prompt_1",
    )
    context.shared_state["agent_config"] = dummy_config
    context.shared_state["preparation_started_at"] = 0

    step = AssembleStep()

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_assembler_flags",
        new_callable=AsyncMock,
    ) as mock_flags:
        mock_flags.return_value = (True, True)

        chunks = []
        async for chunk in step.run(context):
            chunks.append(chunk)

        # 验证能力目录日志
        catalog_log = next((c for c in chunks if c.get("id") == "capability:catalog"), None)
        assert catalog_log is not None

        # 验证 Prompt 组装日志
        assembly_log = next((c for c in chunks if c.get("id") == "prompt:assembly"), None)
        assert assembly_log is not None

        # 验证准备就绪日志
        prep_log = next((c for c in chunks if c.get("id") == "preparation:auth_context_capability"), None)
        assert prep_log is not None
        assert prep_log["status"] == "success"

        # 验证系统提示词边界保护
        assert AgentServicePrompts.CHAT_HISTORY_BOUNDARY_PROMPT.strip() in dummy_config.system_prompt
        assert "You are a helpful test bot." in dummy_config.system_prompt
        assert context.shared_state.get("preparation_ready") is True


async def _run_assemble_step_with_user_info(user_info, *, engine_type: str = "LOCAL"):
    """跑一遍 AssembleStep，返回回写后的 system prompt。"""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep

    class DummyAgentConfig:
        name = "test_bot"
        system_prompt = "You are a helpful test bot."

    dummy_config = DummyAgentConfig()
    dummy_config.engine_type = engine_type
    context = PipelineContext(
        messages=[{"role": "user", "content": "查一下昨天的 PUE 峰值"}],
        user_info=user_info,
        conversation_id="conv_task_constraints_1",
    )
    context.shared_state["agent_config"] = dummy_config
    context.shared_state["preparation_started_at"] = 0

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_assembler_flags",
        new_callable=AsyncMock,
    ) as mock_flags:
        mock_flags.return_value = (True, True)
        _ = [chunk async for chunk in AssembleStep().run(context)]

    return dummy_config.system_prompt


@pytest.mark.asyncio
async def test_assemble_step_injects_task_constraints_into_system_prompt():
    """任务约束必须真的落到 assembled system prompt 末尾，而不只是被传参。

    这是「调度器 user_info → 装配步骤 → 提示词组装」整条链路的唯一行为级断言：
    其余测试分别锁段落内容、渲染路径与源码接线，但都不足以证明运行时真的生效。
    """
    system_prompt = await _run_assemble_step_with_user_info(
        {
            "user_id": 123,
            "is_scheduled_task": True,
            "task_constraints": "用无序列表呈现；禁止输出图表代码块。",
        }
    )

    assert "## 任务约束（冲突裁决）" in system_prompt
    assert "<task_constraints>" in system_prompt
    assert "用无序列表呈现；禁止输出图表代码块。" in system_prompt
    assert system_prompt.rstrip().endswith("</task_constraints>")


@pytest.mark.asyncio
async def test_assemble_step_omits_task_constraints_when_absent_or_blank():
    """未填写约束时 system prompt 不得出现该段（交互式链路零影响）。"""
    without_key = await _run_assemble_step_with_user_info({"user_id": 123})
    blank = await _run_assemble_step_with_user_info({"user_id": 123, "task_constraints": "   "})

    assert "## 任务约束（冲突裁决）" not in without_key
    assert "## 任务约束（冲突裁决）" not in blank
    assert without_key == blank


@pytest.mark.asyncio
async def test_assemble_step_system_prompt_override():
    """Verify that AssembleStep handles execution-option system_prompt_override correctly."""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep

    class DummyAgentConfig:
        name = "test_bot"
        system_prompt = "Normal prompt."
        engine_type = "LOCAL"

    dummy_config = DummyAgentConfig()
    context = PipelineContext(
        messages=[{"role": "user", "content": "debug test"}],
        user_info={"user_id": 123},
        execution_options={"system_prompt_override": "DEBUG_OVERRIDE_PROMPT"},
    )
    context.shared_state["agent_config"] = dummy_config

    step = AssembleStep()

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
    ):
        chunks = []
        async for chunk in step.run(context):
            chunks.append(chunk)

    debug_chunk = next((c for c in chunks if c.get("title") == "Debug: Prompt Override"), None)
    assert debug_chunk is not None
    assert "DEBUG_OVERRIDE_PROMPT" in dummy_config.system_prompt


@pytest.mark.asyncio
async def test_route_step_mention_and_config():
    """Verify that RouteStep extracts @mention and routes correctly."""
    from app.services.ai.pipeline.steps.route_step import RouteStep

    context = PipelineContext(
        messages=[{"role": "user", "content": "@finance_expert 请帮我分析 Q3 财报"}],
        user_info={"user_id": 123},
        conversation_id="conv_route_1",
    )
    context.user_query = "@finance_expert 请帮我分析 Q3 财报"

    step = RouteStep()

    class DummyAgentConfig:
        name = "finance_expert"
        agent_name = "finance_expert"
        agent_display_name = "财务专家"
        system_prompt = "You are a finance expert."
        engine_type = "LOCAL"

    context.shared_state["agent_config"] = DummyAgentConfig()

    chunks = []
    async for chunk in step.run(context):
        chunks.append(chunk)

    assert context.agent_name == "finance_expert"
    assert context.user_query == "请帮我分析 Q3 财报"
    assert context.shared_state["agent_name"] == "finance_expert"
    assert context.shared_state["user_query"] == "请帮我分析 Q3 财报"


@pytest.mark.asyncio
async def test_route_step_permission_denial_stops_before_runtime_setup():
    """入口智能体鉴权失败后不得继续挂载工具或解析模型。"""
    from app.services.ai.pipeline.steps.route_step import RouteStep

    class DummyAgentConfig:
        agent_id = "restricted"
        agent_name = "restricted_agent"
        agent_display_name = "受限智能体"
        agent_type = "GENERAL"
        capabilities = []
        tools = []
        engine_config = {}

    class DeniedRouteService:
        runtime_resolution_called = False

        def _start_route_resolution(self, *, route_events, resolve_kwargs):
            async def resolve():
                return (
                    DummyAgentConfig(),
                    None,
                    1.0,
                    "当前用户无权访问该智能体",
                )

            return asyncio.create_task(resolve())

        async def _resolve_runtime_model_info_safe(self, **kwargs):
            self.runtime_resolution_called = True
            return None

    service = DeniedRouteService()
    context = PipelineContext(
        messages=[{"role": "user", "content": "执行受限任务"}],
        user_info={"user_id": 123},
        conversation_id="conv_permission_denied",
    )
    context.user_query = "执行受限任务"

    with patch(
        "app.services.ai.pipeline.steps.route_step.apply_session_mcp_tools_to_agent_config"
    ) as apply_mcp:
        chunks = [chunk async for chunk in RouteStep(service).run(context)]

    assert any(
        chunk.get("type") == "error"
        and chunk.get("status") == "denied"
        and "无权访问" in str(chunk.get("content") or "")
        for chunk in chunks
    )
    assert context.execution_status == "denied"
    assert context.shared_state["execution_status"] == "denied"
    assert context.shared_state.get("agent_config") is None
    assert service.runtime_resolution_called is False
    apply_mcp.assert_not_called()


@pytest.mark.asyncio
async def test_assemble_step_context_setup_failure_is_fail_closed():
    """用户与资源权限上下文初始化失败时必须中止提示词组装。"""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep

    class DummyAgentConfig:
        agent_id = "agent-1"
        agent_name = "test_agent"
        agent_display_name = "测试智能体"
        system_prompt = "system"
        engine_type = "LOCAL"
        engine_config = {}

    context = PipelineContext(
        messages=[{"role": "user", "content": "读取受保护数据"}],
        user_info={"user_id": 123},
        conversation_id="conv_context_failure",
    )
    context.shared_state["agent_config"] = DummyAgentConfig()

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
        side_effect=RuntimeError("permission scope load failed"),
    ):
        with pytest.raises(RuntimeError, match="permission scope load failed"):
            _ = [chunk async for chunk in AssembleStep().run(context)]

    assert context.shared_state["preparation_ready"] is False


@pytest.mark.asyncio
async def test_route_step_scopes_reusable_result_and_updates_turn_decision():
    """知识轮次的结果复用必须按类型重验，并传给实际执行决策。"""
    from app.services.ai.pipeline.steps.route_step import RouteStep
    from app.services.ai.reusable_result import ReusableResultDecision

    class DummyAgentConfig:
        agent_id = "knowledge-agent"
        agent_name = "knowledge_agent"
        agent_display_name = "知识助手"
        agent_type = "KNOWLEDGE"
        capabilities = ["knowledge_base"]
        tools = []
        engine_config = {}

    class ReuseService:
        def __init__(self):
            self.allowed_types = []

        async def _resolve_reusable_result_decision(self, **kwargs):
            self.allowed_types.append(kwargs.get("allowed_result_types"))
            return ReusableResultDecision(
                mode="reuse",
                result={"result_id": "knowledge-result-1", "result_type": "knowledge"},
                reason="selected_result_explicit",
            )

    service = ReuseService()
    context = PipelineContext(
        messages=[{"role": "user", "content": "继续总结上面的知识库结果"}],
        user_info={"user_id": 123},
        agent_id="knowledge-agent",
        reusable_result_id="knowledge-result-1",
    )
    context.user_query = "继续总结上面的知识库结果"
    context.shared_state["agent_config"] = DummyAgentConfig()

    with patch(
        "app.services.ai.pipeline.steps.route_step.apply_session_mcp_tools_to_agent_config"
    ):
        chunks = [chunk async for chunk in RouteStep(service).run(context)]

    decision = context.shared_state["turn_decision"]
    assert service.allowed_types == [None, {"knowledge"}]
    assert decision.turn_kind == "knowledge"
    assert decision.reusable_result_mode == "reuse"
    assert decision.reusable_result_id == "knowledge-result-1"
    assert decision.reusable_result_reason == "selected_result_explicit"
    assert [chunk.get("status") for chunk in chunks if chunk.get("type") == "reusable_result_status"] == [
        "reused"
    ]


@pytest.mark.asyncio
async def test_assemble_step_restores_knowledge_context_and_ltm():
    """知识轮次必须执行专用增强和显式数据集上下文，并注入 LTM。"""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep
    from app.services.ai.turn_decision import TurnDecision

    class DummyAgentConfig:
        agent_id = "knowledge-agent"
        agent_name = "knowledge_agent"
        agent_display_name = "知识助手"
        system_prompt = "knowledge system"
        engine_type = "LOCAL"
        engine_config = {"dataset_ids": ["kb-1"]}

    config = DummyAgentConfig()
    preflight_ctx = SimpleNamespace(
        skills_injection=[],
        matched_skills_to_log=[],
        effective_prompt_tool_names=[],
        delegable_agent_count=0,
        roster_loaded=False,
        agent_system_prompt=config.system_prompt,
        sub_agents_context=None,
        memory_recall_hint=None,
        preloaded_memories_text=None,
        user_profile=None,
        accessible_resources=None,
        ltm_profile="长期偏好：使用中文",
        ltm_loaded_data={"language": "zh-CN"},
    )
    context = PipelineContext(
        messages=[{"role": "user", "content": "查询知识库"}],
        user_info={"user_id": 123},
        knowledge_dataset_ids=["kb-1"],
    )
    context.user_query = "查询知识库"
    context.shared_state.update(
        {
            "agent_config": config,
            "preflight_ctx": preflight_ctx,
            "turn_decision": TurnDecision(
                route_status="resolved",
                turn_kind="knowledge",
                capability="knowledge_search",
            ),
        }
    )
    assembled = SimpleNamespace(
        full_text="assembled prompt",
        stable_prefix="",
        dynamic_suffix="",
        cache_boundary_enabled=False,
        cache_reorder_enabled=False,
        section_names=[],
        section_char_counts={},
    )

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
    ) as setup_context, patch(
        "app.services.ai.context_manager.AgentContextManager.enrich_for_knowledge_turn",
        new_callable=AsyncMock,
        return_value=config,
    ) as enrich_knowledge, patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_assembler_flags",
        new_callable=AsyncMock,
        return_value=(False, False),
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.assemble_system_prompt",
        return_value=assembled,
    ) as assemble_prompt:
        _ = [chunk async for chunk in AssembleStep().run(context)]

    enrich_knowledge.assert_awaited_once_with(config, user_query="查询知识库")
    assert setup_context.await_count == 2
    assert setup_context.await_args_list[1].kwargs["require_explicit_dataset"] is True
    assert assemble_prompt.call_args.args[0].ltm_profile == "长期偏好：使用中文"
    assert context.ltm_profile == "长期偏好：使用中文"


@pytest.mark.asyncio
async def test_assemble_step_emits_skill_log_and_raw_prompt_debug_event():
    """模块化组装步骤必须保留技能匹配日志与原始提示词调试协议。"""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep

    class DummyAgentConfig:
        agent_id = "agent-1"
        agent_name = "main"
        agent_display_name = "主助手"
        system_prompt = "system"
        engine_type = "LOCAL"
        engine_config = {}

    class SkillLogService:
        @staticmethod
        def _build_skill_log_chunk(skill_id, skill_name, details_msg):
            return {
                "type": "log",
                "id": f"skill:{skill_id}",
                "title": skill_name,
                "details": details_msg,
                "status": "success",
            }

    config = DummyAgentConfig()
    preflight_ctx = SimpleNamespace(
        skills_injection=["skill instruction"],
        matched_skills_to_log=[("skill-1", "测试技能", "已匹配")],
        effective_prompt_tool_names=[],
        delegable_agent_count=0,
        roster_loaded=False,
        agent_system_prompt=config.system_prompt,
        sub_agents_context=None,
        memory_recall_hint=None,
        preloaded_memories_text=None,
        user_profile=None,
        accessible_resources=None,
        ltm_profile=None,
        ltm_loaded_data=None,
    )
    context = PipelineContext(
        messages=[{"role": "user", "content": "使用测试技能"}],
        user_info={"user_id": 123},
        execution_options={"return_raw_prompt": True},
    )
    context.user_query = "使用测试技能"
    context.shared_state.update(
        {"agent_config": config, "preflight_ctx": preflight_ctx}
    )
    assembled = SimpleNamespace(
        full_text="assembled prompt",
        stable_prefix="",
        dynamic_suffix="",
        cache_boundary_enabled=False,
        cache_reorder_enabled=False,
        section_names=[],
        section_char_counts={},
    )

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_assembler_flags",
        new_callable=AsyncMock,
        return_value=(False, False),
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.assemble_system_prompt",
        return_value=assembled,
    ):
        chunks = [chunk async for chunk in AssembleStep(SkillLogService()).run(context)]

    assert any(chunk.get("id") == "skill:skill-1" for chunk in chunks)
    raw_prompt = next(
        chunk
        for chunk in chunks
        if chunk.get("type") == "debug" and chunk.get("subtype") == "raw_prompt"
    )
    assert raw_prompt["data"] == context.messages


@pytest.mark.asyncio
async def test_execution_step_dispatch_and_stream():
    """Verify that ExecutionStep emits meta and yields executed chunks."""
    from app.services.ai.pipeline.steps.execution_step import ExecutionStep

    class DummyAgentConfig:
        name = "sql_bot"
        agent_name = "sql_bot"
        agent_display_name = "SQL小助手"
        system_prompt = "SQL Helper"
        engine_type = "LOCAL"
        model_name = "gpt-4o"

    context = PipelineContext(
        messages=[{"role": "user", "content": "SELECT 1"}],
        user_info={"user_id": 123},
        conversation_id="conv_exec_1",
    )
    context.shared_state["agent_config"] = DummyAgentConfig()

    class DummyExecutor:
        async def execute(self, messages):
            yield {"content": "Data: "}
            yield {"content": "1"}

    mock_agent_service = MagicMock()
    mock_agent_service._dispatch_executor = AsyncMock(return_value=DummyExecutor())

    step = ExecutionStep(mock_agent_service)

    chunks = []
    async for chunk in step.run(context):
        chunks.append(chunk)

    meta_chunk = next((c for c in chunks if c.get("type") == "meta"), None)
    assert meta_chunk is not None
    assert meta_chunk["agent_name"] == "sql_bot"

    assert context.full_response_content == "Data: 1"
    assert context.execution_status == "success"


@pytest.mark.asyncio
async def test_execution_step_writes_partial_content_before_next_chunk():
    """流被取消前，已经发送的正文必须同步存在于 PipelineContext。"""
    from app.services.ai.pipeline.steps.execution_step import ExecutionStep

    class DummyAgentConfig:
        agent_name = "stream_agent"
        agent_display_name = "流式助手"
        agent_type = "GENERAL"
        model_name = "test-model"

    class DummyExecutor:
        async def execute(self, messages):
            yield {"type": "answer_delta", "content": "部分回答"}
            yield {"type": "answer_delta", "content": "不会读取"}

    service = MagicMock()
    service._dispatch_executor = AsyncMock(return_value=DummyExecutor())
    context = PipelineContext(
        messages=[{"role": "user", "content": "流式回答"}],
        user_info={"user_id": 123},
    )
    context.user_query = "流式回答"
    context.shared_state["agent_config"] = DummyAgentConfig()

    stream = ExecutionStep(service).run(context)
    try:
        assert (await stream.__anext__())["type"] == "meta"
        assert (await stream.__anext__())["content"] == "部分回答"
        assert context.full_response_content == "部分回答"
        assert context.shared_state["full_response_content"] == "部分回答"
    finally:
        await stream.aclose()


@pytest.mark.asyncio
async def test_execution_step_reusable_fallback_clears_previous_saved_result():
    from app.services.ai.pipeline.steps.execution_step import ExecutionStep

    class DummyAgentConfig:
        name = "sql_bot"
        agent_name = "sql_bot"
        agent_display_name = "SQL小助手"
        system_prompt = "SQL Helper"
        engine_type = "LOCAL"
        model_name = "gpt-4o"

    class DummyExecutor:
        async def execute(self, messages):
            yield {
                "type": "reusable_result_status",
                "status": "saved",
                "result_id": "old-final-result",
            }
            yield {"type": "reusable_result_status", "status": "fallback"}
            yield {"content": "探查参考回答"}

    service = MagicMock()
    service._dispatch_executor = AsyncMock(return_value=DummyExecutor())
    context = PipelineContext(
        messages=[{"role": "user", "content": "按房间看出货数量"}],
        user_info={"user_id": 123},
    )
    context.shared_state["agent_config"] = DummyAgentConfig()

    chunks = [chunk async for chunk in ExecutionStep(service).run(context)]

    assert "reusable_result_status" not in context.shared_state
    assert any(chunk.get("type") == "reusable_result_status" for chunk in chunks)


@pytest.mark.asyncio
async def test_pipeline_runner_full_chain():
    """Verify that PipelineRunner runs sequentially and executes cleanly."""
    from app.services.ai.pipeline.runner import PipelineRunner
    from app.services.ai.pipeline.steps.preflight_step import PreflightStep
    from app.services.ai.pipeline.steps.finalize_step import FinalizeStep

    class StepA(PreflightStep):
        async def run(self, ctx):
            ctx.shared_state["step_a"] = True
            yield {"status": "init", "step": "A"}

    class StepB(FinalizeStep):
        async def run(self, ctx):
            ctx.shared_state["step_b"] = True
            yield {"type": "run_status", "status": ctx.execution_status, "step": "B"}

    runner = PipelineRunner([StepA(), StepB()])

    context = PipelineContext(
        messages=[{"role": "user", "content": "test runner"}],
        user_info={"user_id": 123},
    )

    chunks = []
    async for chunk in runner.run(context):
        chunks.append(chunk)

    assert len(chunks) == 2
    assert chunks[0]["step"] == "A"
    assert chunks[1]["step"] == "B"
    assert context.shared_state.get("step_a") is True
    assert context.shared_state.get("step_b") is True


@pytest.mark.asyncio
async def test_pipeline_runner_short_circuit():
    """Verify that PipelineRunner skips middle steps on quota_exceeded and finalizes."""
    from app.services.ai.pipeline.runner import PipelineRunner
    from app.services.ai.pipeline.base import BasePipelineStep
    from app.services.ai.pipeline.steps.finalize_step import FinalizeStep

    class BlockStep(BasePipelineStep):
        async def run(self, ctx):
            ctx.execution_status = "quota_exceeded"
            yield {"type": "error", "status": "quota_exceeded"}

    class MiddleStep(BasePipelineStep):
        async def run(self, ctx):
            ctx.shared_state["middle_ran"] = True
            yield {"content": "should not run"}

    class EndStep(FinalizeStep):
        async def run(self, ctx):
            ctx.shared_state["end_ran"] = True
            yield {"type": "run_status", "status": ctx.execution_status}

    runner = PipelineRunner([BlockStep(), MiddleStep(), EndStep()])
    context = PipelineContext(
        messages=[{"role": "user", "content": "blocked query"}],
        user_info={"user_id": 123},
    )

    chunks = []
    async for chunk in runner.run(context):
        chunks.append(chunk)

    assert context.shared_state.get("middle_ran") is None
    assert context.shared_state.get("end_ran") is True
    assert len(chunks) == 2
    assert chunks[0]["status"] == "quota_exceeded"
    assert chunks[1]["type"] == "run_status"


@pytest.mark.asyncio
async def test_pipeline_runner_tracks_stream_events_in_timeline():
    """流水线透传的 Todo/日志必须进入最终可持久化时间线。"""
    from app.services.ai.pipeline.runner import PipelineRunner
    from app.services.ai.pipeline.base import BasePipelineStep

    class TodoStep(BasePipelineStep):
        async def run(self, ctx):
            yield {
                "type": "todo_update",
                "todos": [{"content": "检查权限", "status": "in_progress"}],
            }

    class EndStep(FinalizeStep):
        async def run(self, ctx):
            yield {"type": "run_status", "status": ctx.execution_status}

    context = PipelineContext(
        messages=[{"role": "user", "content": "执行任务"}],
        user_info={"user_id": 123},
    )
    _ = [chunk async for chunk in PipelineRunner([TodoStep(), EndStep()]).run(context)]

    assert context.shared_state["process_timeline"][0]["kind"] == "todo"
    assert context.shared_state["process_timeline"][0]["todos"][0]["content"] == "检查权限"


@pytest.mark.asyncio
async def test_finalize_completes_todo_and_retracts_untrusted_content_before_status():
    """成功终态必须先校正正文和 Todo，再发布 run_status 与持久化。"""
    context = PipelineContext(
        messages=[{"role": "user", "content": "生成文件"}],
        user_info={"user_id": 123},
        conversation_id="conv_finalize_guard",
    )
    context.lane_user_id = 123
    context.user_query = "生成文件"
    context.full_response_content = "安全正文 /api/v1/chat/generated-files/fake?token=bad"
    context.shared_state["process_timeline"] = [
        {
            "kind": "todo",
            "id": "todo_current",
            "title": "任务清单",
            "todos": [{"content": "生成文件", "status": "in_progress"}],
        }
    ]

    with patch(
        "app.services.ai.agent_service._filter_current_turn_download_urls",
        return_value="安全正文",
    ), patch(
        "app.services.ai.agent_service._persist_assistant_message_and_summary",
        new_callable=AsyncMock,
    ) as persist, patch(
        "app.services.ai.agent_service._should_persist_turn_history",
        return_value=True,
    ), patch(
        "app.services.ai.agent_service.AuditManager.log_transaction",
        new_callable=AsyncMock,
    ):
        chunks = [chunk async for chunk in FinalizeStep().run(context)]

    event_types = [chunk.get("type") for chunk in chunks]
    assert event_types.index("retraction") < event_types.index("todo_update") < event_types.index("run_status")
    assert context.full_response_content == "安全正文"
    assert persist.await_args.kwargs["content"] == "安全正文"
    assert persist.await_args.kwargs["process_timeline"][0]["counts"]["completed"] == 1


@pytest.mark.asyncio
async def test_finalize_awaiting_user_records_audit_for_history_replay():
    """主动提问轮必须落库，否则历史回放永久缺失该轮。

    历史会话列表与历史消息都读 ai_agent_execution_history。awaiting_user 的恢复
    方式是用户下一条消息开启新轮次，本轮不会再有收尾机会，因此必须在此落库；
    status 保持暂停态本身，不得被记成已完成事务。
    """
    context = PipelineContext(
        messages=[{"role": "user", "content": "需要确认"}],
        user_info={"user_id": 123},
    )
    context.execution_status = "awaiting_user"
    context.user_query = "需要确认"

    with patch(
        "app.services.ai.agent_service.AuditManager.log_transaction",
        new_callable=AsyncMock,
    ) as audit:
        _ = [chunk async for chunk in FinalizeStep().run(context)]

    audit.assert_awaited_once()
    assert audit.await_args.args[5] == "awaiting_user", "暂停态必须如实落库，不能记成已完成"


@pytest.mark.asyncio
async def test_finalize_awaiting_user_fills_empty_content_with_question_text():
    """提问轮正文为空时，必须用提问原文补一条正文，否则模型上下文里是空 assistant。

    提问（ask_user_question）轮模型通常只调工具不说话，正文为空；历史里每条这样的
    消息都会变成空的 assistant。模型下一轮只能靠 tool_run_text 反推问过什么，一旦该
    通道缺失（多智能体/子代理/压缩后），用户回答就成了没来由的一句话。
    """
    context = PipelineContext(
        messages=[{"role": "user", "content": "帮我配扣费规则"}],
        user_info={"user_id": 123},
        conversation_id="conv_ask_fill",
    )
    context.lane_user_id = 123
    context.user_query = "帮我配扣费规则"
    context.execution_status = "awaiting_user"
    context.full_response_content = ""
    context.shared_state["process_timeline"] = [
        {
            "kind": "log",
            "id": "user_question_uq_1",
            "category": "user_question",
            "title": "需要用户回答",
            "details": "在线率达标线设多少？",
            "status": "pending",
            "user_question": {
                "question": "在线率达标线设多少？",
                "options": [{"id": "a", "label": "98%"}, {"id": "b", "label": "95%"}],
            },
        }
    ]

    with patch(
        "app.services.ai.agent_service._persist_assistant_message_and_summary",
        new_callable=AsyncMock,
    ) as persist, patch(
        "app.services.ai.agent_service._should_persist_turn_history",
        return_value=True,
    ), patch(
        "app.services.ai.agent_service.AuditManager.log_transaction",
        new_callable=AsyncMock,
    ) as audit:
        chunks = [chunk async for chunk in FinalizeStep().run(context)]

    retraction = next(chunk for chunk in chunks if chunk.get("type") == "retraction")
    assert "在线率达标线设多少？" in retraction["content"]
    assert context.full_response_content == retraction["content"]
    assert "在线率达标线设多少？" in persist.await_args.kwargs["content"]
    assert "在线率达标线设多少？" in audit.await_args.args[3]


@pytest.mark.asyncio
async def test_finalize_awaiting_user_keeps_model_text_when_present():
    """模型自己已经说了话时不得被补全文本覆盖。"""
    context = PipelineContext(
        messages=[{"role": "user", "content": "帮我配扣费规则"}],
        user_info={"user_id": 123},
    )
    context.execution_status = "awaiting_user"
    context.full_response_content = "我需要确认一下你的口径。"
    context.shared_state["process_timeline"] = [
        {
            "kind": "log",
            "id": "user_question_uq_1",
            "category": "user_question",
            "title": "需要用户回答",
            "details": "在线率达标线设多少？",
            "user_question": {"question": "在线率达标线设多少？"},
        }
    ]

    with patch(
        "app.services.ai.agent_service.AuditManager.log_transaction",
        new_callable=AsyncMock,
    ):
        chunks = [chunk async for chunk in FinalizeStep().run(context)]

    assert context.full_response_content == "我需要确认一下你的口径。"
    assert not any(chunk.get("type") == "retraction" for chunk in chunks)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "suspended_status",
    ["awaiting_permission", "awaiting_external_execution"],
)
async def test_finalize_suspended_resumable_statuses_persist_audit_immediately(
    suspended_status: str,
):
    """挂起轮必须当场落库，避免用户放弃审批/外部执行后本轮历史凭空消失。"""
    context = PipelineContext(
        messages=[{"role": "user", "content": "需要授权"}],
        user_info={"user_id": 123},
    )
    context.execution_status = suspended_status
    context.user_query = "需要授权"

    with patch(
        "app.services.ai.agent_service.AuditManager.log_transaction",
        new_callable=AsyncMock,
        return_value=True,
    ) as audit:
        _ = [chunk async for chunk in FinalizeStep().run(context)]

    audit.assert_awaited_once()
    assert audit.await_args.args[5] == suspended_status


@pytest.mark.asyncio
async def test_pipeline_runner_sanitizes_unhandled_step_exception():
    """步骤异常必须通过统一错误呈现，不能泄露密码和内部路径。"""
    from app.services.ai.pipeline.runner import PipelineRunner
    from app.services.ai.pipeline.base import BasePipelineStep

    class BadStep(BasePipelineStep):
        async def run(self, ctx):
            raise RuntimeError("password=top-secret /private/internal/path")
            yield

    class EndStep(FinalizeStep):
        async def run(self, ctx):
            yield {"type": "run_status", "status": ctx.execution_status}

    safe_error = {
        "type": "error",
        "status": "error",
        "content": "执行失败，请稍后重试。",
        "error_detail": {"raw_error": "password=[REDACTED] [internal path]"},
    }
    context = PipelineContext(
        messages=[{"role": "user", "content": "触发异常"}],
        user_info={"user_id": 123},
    )

    with patch(
        "app.services.ai.agent_service._enrich_terminal_error_chunk",
        new_callable=AsyncMock,
        return_value=safe_error,
    ) as enrich_error:
        chunks = [chunk async for chunk in PipelineRunner([BadStep(), EndStep()]).run(context)]

    error_chunk = next(chunk for chunk in chunks if chunk.get("type") == "error")
    assert error_chunk == safe_error
    assert "top-secret" not in str(error_chunk)
    assert "/private/internal/path" not in str(error_chunk)
    enrich_error.assert_awaited_once()


@pytest.mark.asyncio
async def test_finalize_step_rolls_back_orphan_user_message_on_failure():
    """当本轮没有可持久化的输出时，FinalizeStep 应当安全回滚预写入的孤儿 User 消息。"""
    context = PipelineContext(
        messages=[{"role": "user", "content": "测试孤儿消息"}],
        user_info={"user_id": 123},
        conversation_id="conv_orphan_test",
    )
    context.lane_user_id = "123"
    context.execution_status = "error"
    context.shared_state["context_user_message"] = {"role": "user", "content": "测试孤儿消息"}

    with patch(
        "app.services.ai.memory_service.memory_service.rollback_last_user_message",
        new_callable=AsyncMock,
        return_value=True,
    ) as mock_rollback:
        _ = [chunk async for chunk in FinalizeStep().run(context)]

    mock_rollback.assert_awaited_once_with(
        user_id="123",
        conversation_id="conv_orphan_test",
        expected_content="测试孤儿消息",
    )


@pytest.mark.asyncio
async def test_assemble_step_uses_enabled_layout_only_for_selected_conversation():
    """AssembleStep 在 enabled 模式下只对命中灰度比例的会话启用缓存布局。"""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep
    from app.services.ai.prompt_assembler import PromptLayoutConfig

    class DummyAgentConfig:
        system_prompt = "You are assistant."
        engine_type = "LOCAL"

    step = AssembleStep()

    context_hit = PipelineContext(
        messages=[{"role": "user", "content": "hi"}],
        user_info={"user_id": 123},
        conversation_id="conv_hit",
    )
    context_hit.shared_state["agent_config"] = DummyAgentConfig()

    context_miss = PipelineContext(
        messages=[{"role": "user", "content": "hi"}],
        user_info={"user_id": 123},
        conversation_id="conv_miss",
    )
    context_miss.shared_state["agent_config"] = DummyAgentConfig()

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_assembler_flags",
        new_callable=AsyncMock,
        return_value=(False, False),
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_layout_config",
        new_callable=AsyncMock,
        return_value=PromptLayoutConfig(mode="enabled", rollout_percent=50),
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.should_use_prompt_cache_layout",
        side_effect=lambda mode, pct, cid: cid == "conv_hit",
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.assemble_system_prompt",
        wraps=assemble_system_prompt if "assemble_system_prompt" in locals() else None,
    ) as mock_assemble:
        from app.services.ai.prompt_assembler import assemble_system_prompt as real_assemble
        mock_assemble.side_effect = real_assemble

        _ = [chunk async for chunk in step.run(context_hit)]
        assert mock_assemble.call_args.args[0].prompt_layout_mode == "enabled"

        mock_assemble.reset_mock()
        _ = [chunk async for chunk in step.run(context_miss)]
        assert mock_assemble.call_args.args[0].prompt_layout_mode == "legacy"


@pytest.mark.asyncio
async def test_assemble_step_records_layout_mode_and_prompt_plan_in_debug_meta():
    """AssembleStep 在 return_raw_prompt 时应记录 prompt_layout_mode 与 plan 统计。"""
    from app.services.ai.pipeline.steps.assemble_step import AssembleStep
    from app.services.ai.prompt_assembler import PromptLayoutConfig

    class DummyAgentConfig:
        system_prompt = "You are assistant."
        engine_type = "LOCAL"

    debug_opts = {"return_raw_prompt": True}
    context = PipelineContext(
        messages=[{"role": "user", "content": "hi"}],
        user_info={"user_id": 123},
        conversation_id="conv_observe",
        execution_options=debug_opts,
    )
    context.shared_state["agent_config"] = DummyAgentConfig()

    step = AssembleStep()

    with patch(
        "app.services.ai.context_manager.AgentContextManager.setup_context",
        new_callable=AsyncMock,
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_assembler_flags",
        new_callable=AsyncMock,
        return_value=(False, False),
    ), patch(
        "app.services.ai.pipeline.steps.assemble_step.resolve_prompt_layout_config",
        new_callable=AsyncMock,
        return_value=PromptLayoutConfig(mode="observe", rollout_percent=100),
    ):
        _ = [chunk async for chunk in step.run(context)]

    from app.core.context import get_current_agent_context

    ctx = get_current_agent_context()
    if ctx and isinstance(ctx.runtime_model_info, dict):
        assert ctx.runtime_model_info.get("prompt_layout_mode") == "observe"

    meta = debug_opts.get("prompt_assembler_meta") or {}
    assert meta.get("prompt_layout_mode") == "observe"
    assert meta.get("effective_prompt_layout_mode") == "observe"
    assert "stable_chars" in meta
    assert "dynamic_chars" in meta


@pytest.mark.asyncio
async def test_context_step_advances_turn_watermark():
    """每轮普通对话必须推进会话水位（begin_new_turn 而非裸清理）。

    恢复入口靠「快照 created_at < 会话水位」判定上一轮残留。若这里退回
    clear_conversation，水位永不前进，索引缺成员时旧审批就能被误点恢复。
    """
    from app.services.ai.pipeline.steps.context_step import ContextStep
    from app.services.ai.runtime.agentscope.confirmations import (
        pending_agentscope_confirmations,
    )

    context = PipelineContext(
        messages=[{"role": "user", "content": "hello again"}],
        user_info={"user_id": 123},
        conversation_id="conv_turn_mark",
    )
    context.shared_state["process_timeline"] = []
    step = ContextStep()

    with patch.object(
        pending_agentscope_confirmations, "begin_new_turn", new_callable=AsyncMock
    ) as mock_begin, patch.object(
        pending_agentscope_confirmations, "clear_conversation", new_callable=AsyncMock
    ) as mock_clear, patch(
        "app.services.ai.memory_service.memory_service.get_history",
        new_callable=AsyncMock,
    ) as mock_get_history, patch(
        "app.services.ai.memory_service.memory_service.add_message",
        new_callable=AsyncMock,
    ), patch(
        "app.services.ai.memory_service.memory_service.get_context_snapshot",
        new_callable=AsyncMock,
    ) as mock_snapshot, patch(
        "app.services.config_service.ConfigService.get", new_callable=AsyncMock
    ) as mock_config:
        mock_get_history.return_value = []
        mock_snapshot.return_value = None
        mock_config.return_value = "50"

        async for _chunk in step.run(context):
            pass

    mock_begin.assert_awaited_once_with("123", "conv_turn_mark")
    mock_clear.assert_not_called()


@pytest.mark.asyncio
async def test_assemble_step_injects_skill_catalog_block(monkeypatch):
    """每轮 AssembleStep 必须把可用技能目录拼进 system prompt。"""
    from app.services.ai.pipeline.steps import assemble_step as assemble_step_module

    async def fake_build_skill_catalog_render(user_info, agent_config):
        return SimpleNamespace(
            text="[Available Skills Catalog]\n- 目录测试技能（skill_id: catalog-skill，personal）：测试描述",
            total=1,
        )

    monkeypatch.setattr(
        assemble_step_module, "build_skill_catalog_render", fake_build_skill_catalog_render
    )

    system_prompt = await _run_assemble_step_with_user_info({"user_id": 123})

    assert "[Available Skills Catalog]" in system_prompt
    assert "catalog-skill" in system_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("engine_type", ["RAGFLOW", "OPENCLAW"])
async def test_assemble_step_skips_skill_catalog_for_non_local_engine(monkeypatch, engine_type):
    """远端托管引擎没有本地 read_skill_instruction 工具，AssembleStep 不应构建或注入目录。"""
    from app.services.ai.pipeline.steps import assemble_step as assemble_step_module

    called = False

    async def fake_build_skill_catalog_render(user_info, agent_config):
        nonlocal called
        called = True
        return SimpleNamespace(
            text="[Available Skills Catalog]\n- should-not-appear",
            total=1,
        )

    monkeypatch.setattr(
        assemble_step_module, "build_skill_catalog_render", fake_build_skill_catalog_render
    )

    system_prompt = await _run_assemble_step_with_user_info(
        {"user_id": 123},
        engine_type=engine_type,
    )

    assert called is False
    assert "[Available Skills Catalog]" not in system_prompt
