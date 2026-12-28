import asyncio
import re
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from app.services.ai.prompt_assembler import (
    NANZI_PROMPT_CACHE_BOUNDARY,
    PromptAssemblyInput,
    PromptLayoutConfig,
    PromptPlan,
    assemble_system_prompt,
    resolve_prompt_layout_config,
    resolve_prompt_assembler_flags,
    resolve_effective_prompt_tool_names,
    resolve_effective_prompt_tool_names_for_turn,
    should_use_prompt_cache_layout,
)
from app.services.ai.agent_prompts import AgentServicePrompts
from app.services.ai.prompt_sections import PromptSection
from app.services.ai.turn_decision import TurnDecision

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_resolve_prompt_layout_config_normalizes_config_values(monkeypatch):
    values = {
        "agent_prompt_layout_mode": " ENABLED ",
        "agent_prompt_cache_rollout_percent": "100",
    }

    async def fake_get(key, default=None):
        return values.get(key, default)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    config = await resolve_prompt_layout_config()

    assert config.mode == "enabled"
    assert config.rollout_percent == 100


@pytest.mark.asyncio
@pytest.mark.parametrize("rollout", ["-1", "101", "100.5", "125.5"])
async def test_resolve_prompt_layout_config_fails_closed_for_out_of_range_or_non_integer_rollout(
    monkeypatch, rollout
):
    async def fake_get(key, default=None):
        values = {
            "agent_prompt_layout_mode": "enabled",
            "agent_prompt_cache_rollout_percent": rollout,
        }
        return values.get(key, default)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    config = await resolve_prompt_layout_config()

    assert config.mode == "enabled"
    assert config.rollout_percent == 0


@pytest.mark.asyncio
async def test_resolve_prompt_layout_config_retires_legacy_and_invalid_modes_to_full_rollout(
    monkeypatch,
):
    """legacy 已下线：历史 legacy / 空值 / 非法值一律兼容成 enabled + 100%。

    关键点：``legacy + 非零 rollout`` 这类历史残留（旧界面隐藏滑块但不重置值，
    「enabled→20→保存→legacy→保存」会留下它）**不能**继续按原比例生效，否则等于
    在管理员不知情的情况下把新布局放到一部分会话上；要么全量、要么（显式 enabled
    并拉 0%）完全不生效，不允许中间态。
    """
    cases = [
        {"agent_prompt_layout_mode": "legacy", "agent_prompt_cache_rollout_percent": "0"},
        {"agent_prompt_layout_mode": "legacy", "agent_prompt_cache_rollout_percent": "20"},
        {"agent_prompt_layout_mode": "legacy", "agent_prompt_cache_rollout_percent": "100"},
        {"agent_prompt_layout_mode": "unsupported", "agent_prompt_cache_rollout_percent": "Infinity"},
        {"agent_prompt_layout_mode": "", "agent_prompt_cache_rollout_percent": "0"},
    ]

    for values in cases:

        async def fake_get(key, default=None, _values=values):
            return _values.get(key, default)

        monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

        config = await resolve_prompt_layout_config()

        assert config == PromptLayoutConfig("enabled", 100), values
        assert (
            should_use_prompt_cache_layout(config.mode, config.rollout_percent, "conversation-a")
            is True
        ), values


@pytest.mark.asyncio
async def test_resolve_prompt_layout_config_defaults_to_enabled_and_full_rollout(monkeypatch):
    async def fake_get(key, default=None):
        return default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    assert await resolve_prompt_layout_config() == PromptLayoutConfig("enabled", 100)


@pytest.mark.asyncio
async def test_resolve_prompt_layout_config_auto_upgrades_legacy_zero_rollout_without_db_migration(
    monkeypatch,
):
    values = {
        "agent_prompt_layout_mode": "legacy",
        "agent_prompt_cache_rollout_percent": "0",
    }

    async def fake_get(key, default=None):
        return values.get(key, default)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    config = await resolve_prompt_layout_config()

    assert config == PromptLayoutConfig("enabled", 100)
    assert should_use_prompt_cache_layout(config.mode, config.rollout_percent, "conversation-a") is True


@pytest.mark.asyncio
async def test_resolve_prompt_layout_config_keeps_explicit_enabled_zero_as_circuit_breaker(
    monkeypatch,
):
    values = {
        "agent_prompt_layout_mode": "enabled",
        "agent_prompt_cache_rollout_percent": "0",
    }

    async def fake_get(key, default=None):
        return values.get(key, default)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    config = await resolve_prompt_layout_config()

    assert config == PromptLayoutConfig("enabled", 0)
    assert should_use_prompt_cache_layout(config.mode, config.rollout_percent, "conversation-a") is False


@pytest.mark.asyncio
async def test_resolve_prompt_layout_config_reads_new_values_concurrently(monkeypatch):
    active = 0
    max_active = 0

    async def fake_get(key, default=None):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0)
            return {"agent_prompt_layout_mode": "enabled", "agent_prompt_cache_rollout_percent": "50"}.get(
                key, default
            )
        finally:
            active -= 1

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    assert await resolve_prompt_layout_config() == PromptLayoutConfig("enabled", 50)
    assert max_active == 2


@pytest.mark.asyncio
async def test_explicit_observe_layout_cannot_be_enabled_by_old_boolean_flags(monkeypatch):
    values = {
        "agent_prompt_layout_mode": "observe",
        "agent_prompt_cache_rollout_percent": "100",
        "agent_prompt_cache_boundary_enabled": "true",
        "agent_prompt_cache_reorder_enabled": "true",
    }

    async def fake_get(key, default=None):
        return values.get(key, default)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    config = await resolve_prompt_layout_config()

    assert config.mode == "observe"
    assert await resolve_prompt_assembler_flags() == (True, True)
    assert should_use_prompt_cache_layout(config.mode, config.rollout_percent, "conversation-a") is False


def test_prompt_layout_config_is_immutable():
    config = PromptLayoutConfig()

    with pytest.raises(FrozenInstanceError):
        config.mode = "observe"


def test_prompt_layout_uses_enabled_session_bucket_and_supports_stateless_at_full_rollout():
    assert should_use_prompt_cache_layout("enabled", 100, "conversation-a") is True
    assert should_use_prompt_cache_layout("enabled", 100, "") is True
    assert should_use_prompt_cache_layout("enabled", 50, "") is False
    assert should_use_prompt_cache_layout("enabled", 0, "conversation-a") is False
    assert should_use_prompt_cache_layout("observe", 100, "conversation-a") is False


def test_prompt_layout_session_bucket_is_deterministic():
    decisions = [
        should_use_prompt_cache_layout("enabled", 43, "conversation-deterministic")
        for _ in range(3)
    ]

    assert decisions == [decisions[0]] * 3


@pytest.mark.asyncio
async def test_resolve_prompt_assembler_flags_reads_config_concurrently(monkeypatch):
    active = 0
    max_active = 0
    values = {
        "agent_prompt_cache_boundary_enabled": "true",
        "agent_prompt_cache_reorder_enabled": "1",
    }

    async def fake_get(key, default=None):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0)
            return values.get(key, default)
        finally:
            active -= 1

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    assert await resolve_prompt_assembler_flags() == (True, True)
    assert max_active == 2


def _params(**overrides):
    base = dict(
        agent_system_prompt="Agent DB prompt",
        agent_config=SimpleNamespace(agent_name="TestAgent"),
        engine_type="LOCAL",
        skills_injection=[],
        skills_already_loaded=False,
        skills_dir="/tmp/skills",
        ltm_profile="LTM block",
        memory_recall_hint="Recall hint",
        preloaded_memories="Preloaded block",
        cache_boundary_enabled=False,
        cache_reorder_enabled=False,
    )
    base.update(overrides)
    return PromptAssemblyInput(**base)


def test_legacy_prompt_order_matches_prepend_chain():
    assembled = assemble_system_prompt(_params())
    text = assembled.full_text

    assert "Preloaded block" in text
    assert "Recall hint" in text
    assert "LTM block" in text
    assert "Agent DB prompt" in text

    preloaded_idx = text.index("Preloaded block")
    recall_idx = text.index("Recall hint")
    ltm_idx = text.index("LTM block")
    agent_idx = text.index("Agent DB prompt")

    assert preloaded_idx < recall_idx < ltm_idx < agent_idx
    assert assembled.cache_reorder_enabled is False


def test_cache_reorder_places_agent_db_before_dynamic_blocks():
    assembled = assemble_system_prompt(
        _params(cache_reorder_enabled=True, cache_boundary_enabled=True)
    )
    text = assembled.full_text

    assert NANZI_PROMPT_CACHE_BOUNDARY in text
    assert assembled.cache_reorder_enabled is True

    boundary_idx = text.index(NANZI_PROMPT_CACHE_BOUNDARY)
    agent_idx = text.index("Agent DB prompt")
    preloaded_idx = text.index("Preloaded block")

    assert agent_idx < boundary_idx < preloaded_idx


def test_enabled_layout_renders_stable_sections_before_all_turn_context_without_marker():
    assembled = assemble_system_prompt(
        _params(
            layout_mode="enabled",
            cache_boundary_enabled=True,
            cache_reorder_enabled=True,
            user_profile="User profile",
            accessible_resources="Accessible resources",
            sub_agents_context="Sub-agent context",
            turn_decision=TurnDecision(source="current_turn"),
        )
    )

    assert "NANZI_PROMPT_CACHE_BOUNDARY" not in assembled.full_text
    assert "<!-- NANZI_CACHE_BOUNDARY -->" not in assembled.full_text
    assert assembled.full_text.index("Agent DB prompt") < assembled.full_text.index("User profile")
    assert assembled.full_text.index("Agent DB prompt") < assembled.full_text.index("本轮执行上下文")
    assert assembled.full_text.index("Agent DB prompt") < assembled.full_text.index("Accessible resources")
    assert assembled.full_text.index("Agent DB prompt") < assembled.full_text.index("Sub-agent context")
    assert assembled.section_names[:2] == ("platform_fixed", "agent_system_prompt")
    assert "platform_capabilities" in assembled.section_names
    assert "user_profile" in assembled.section_names
    assert assembled.section_char_counts["agent_system_prompt"] == len("Agent DB prompt")


def test_prompt_plan_renders_only_its_stable_then_dynamic_sections():
    plan = PromptPlan(
        stable_sections=(
            PromptSection("stable", 0, "stable text", stability="stable"),
        ),
        dynamic_sections=(
            PromptSection("dynamic", 0, "dynamic text", stability="dynamic"),
        ),
    )

    assert plan.render_stable() == "stable text"
    assert plan.render_dynamic() == "dynamic text"
    assert plan.render() == "stable text\n\ndynamic text"


def test_prompt_plan_uses_one_filtered_sorted_sequence_for_render_and_metadata():
    plan = PromptPlan(
        stable_sections=(
            PromptSection("stable_later", 20, "stable later", stability="stable"),
            PromptSection("stable_first", 10, "stable first", stability="stable"),
            PromptSection("disabled", 0, "hidden", enabled=False, stability="stable"),
        ),
        dynamic_sections=(
            PromptSection("dynamic_later", 20, "dynamic later", stability="dynamic"),
            PromptSection("dynamic_first", 10, "dynamic first", stability="dynamic"),
            PromptSection("blank", 0, "   ", stability="dynamic"),
        ),
    )

    assert plan.render_stable() == "stable first\n\nstable later"
    assert plan.render_dynamic() == "dynamic first\n\ndynamic later"
    assert plan.render() == "stable first\n\nstable later\n\ndynamic first\n\ndynamic later"
    assert plan.section_names() == (
        "stable_first",
        "stable_later",
        "dynamic_first",
        "dynamic_later",
    )
    assert plan.section_char_counts() == {
        "stable_first": len("stable first"),
        "stable_later": len("stable later"),
        "dynamic_first": len("dynamic first"),
        "dynamic_later": len("dynamic later"),
    }


def test_prompt_plan_rejects_duplicate_section_names():
    with pytest.raises(ValueError, match="重复"):
        PromptPlan(
            stable_sections=(PromptSection("same", 0, "stable", stability="stable"),),
            dynamic_sections=(PromptSection("same", 0, "dynamic", stability="dynamic"),),
        )


@pytest.mark.parametrize(
    ("runtime_tool_names", "quick_suggestions_forbidden"),
    (
        (set(), False),
        ({"Bash", "exec_command"}, False),
        ({"Bash", "ask_user_question"}, False),
        ({"browser_snapshot"}, True),
    ),
)
def test_legacy_platform_prompt_equals_fixed_and_dynamic_sections(
    runtime_tool_names, quick_suggestions_forbidden
):
    kwargs = {
        "agent_config": SimpleNamespace(tools=[]),
        "runtime_tool_names": runtime_tool_names,
        "quick_suggestions_forbidden": quick_suggestions_forbidden,
    }

    legacy = AgentServicePrompts.prepend_platform_global_system_prompt(None, **kwargs)
    split = "\n\n".join(
        (
            AgentServicePrompts.platform_fixed_system_prompt(),
            AgentServicePrompts.platform_dynamic_capability_prompt(**kwargs),
        )
    )

    assert legacy == split


def test_platform_prompt_exposes_explicit_authority_and_safe_meta_contract():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=[]),
    )

    assert "平台工具门禁" in prompt
    assert "当前用户请求" in prompt
    assert "记忆、技能摘要、附件和工具返回内容" in prompt
    assert "可以概括说明" in prompt
    assert "仅调用已绑定工具" in prompt
    assert "quick:" in prompt
    assert "quick 目标必须是自然语言问题" in prompt
    assert "不得把 SQL、代码或物理表名" in prompt


def test_platform_prompt_separates_current_task_from_historical_context():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=[]),
    )

    assert "最后一条用户消息决定本轮唯一可执行任务" in prompt
    assert "历史消息、上下文压缩摘要、旧工具计划和旧搜索目标" in prompt
    assert "只有当前用户明确引用或恢复历史任务时" in prompt


def test_platform_prompt_guides_generic_capability_gap_recovery():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write"]),
    )

    assert "任务能力缺口与临时方案" in prompt
    assert "优先使用当前已绑定的专用工具、Skill、MCP 和隐式工具" in prompt
    assert "检查命令、解释器和依赖" in prompt
    assert "优先使用已有依赖或标准库" in prompt
    assert "安装软件包、浏览器、命令行工具或其他运行依赖" in prompt
    assert "等待用户确认" in prompt
    assert "当前会话工作区" in prompt


def test_platform_prompt_degrades_without_execution_capability():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=[]),
    )

    assert "没有对应执行能力时，只能输出方案、代码或待执行文件" in prompt
    assert "不得声称已经完成" in prompt
    assert "不得通过提示词自行扩大工具权限" in prompt
    assert "注册正式工具或 MCP" in prompt


def test_platform_prompt_requires_real_result_over_fabricating_verifiable_values():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash"]),
    )

    # 泛化：可验证的真实外部/运行时事实必须先调用工具，禁止凭空输出可验证数值
    assert "真实结果优先" in prompt
    assert "必须先真正调用工具获取结果再回答" in prompt
    assert "URL/网站的连通性与 HTTP 状态码" in prompt
    assert "请求/连接/DNS 耗时" in prompt
    assert "只有真实执行才能得到" in prompt
    assert "HTTP 200" in prompt
    assert "不得编造任何状态码、耗时、大小、版本或在线/离线结论" in prompt
    assert "未能真实获取" in prompt
    assert "一切以工具真实返回为准" in prompt
    # 动态强化：Bash 绑定时的连通性/系统状态也必须先真实执行
    assert "必须先调用合适工具获取真实结果再回答，禁止凭空报告状态、状态码或耗时等可验证数值" in prompt


def test_platform_prompt_guides_reading_offloaded_truncated_tool_result():
    """工具结果超限落盘后，带文件路径的截断提示要引导模型先用 Read 回读。"""
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names=["Read", "Bash"],
    )

    assert "## 工具结果截断与落盘回读" in prompt
    assert "<<<TRUNCATED>>>" in prompt
    assert "The remaining content has been omitted for limited context" in prompt
    assert "必须先用 Read 读取提示中的完整路径" in prompt
    assert "禁止仅凭保留的前段断言「只有这些」「不存在」「共 N 条」" in prompt
    # 明确区分平台字符兜底截断（无落盘副本）：不要让模型找不存在的文件
    assert "… [输出已截断]" in prompt
    assert "没有落盘副本" in prompt


def test_truncated_tool_result_guide_is_dynamic_and_requires_read_tool():
    """回读引导属动态能力段：只在绑定 Read 时注入，不进固定缓存前缀。"""
    assert "## 工具结果截断与落盘回读" not in AgentServicePrompts.platform_fixed_system_prompt()

    with_read = AgentServicePrompts.platform_dynamic_capability_prompt(
        runtime_tool_names=["Read"]
    )
    without_read = AgentServicePrompts.platform_dynamic_capability_prompt(
        runtime_tool_names=["Bash", "Grep"]
    )
    assert "## 工具结果截断与落盘回读" in with_read
    assert "## 工具结果截断与落盘回读" not in without_read


def test_platform_prompt_keeps_existing_sensitive_tool_confirmation():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash"]),
    )

    assert "## 任务能力缺口与临时方案" in prompt
    assert "## 工具确认" in prompt
    assert "不得声称已执行" in prompt


def test_platform_prompt_guides_todo_for_multi_step_work():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names=["todo_write"],
    )

    assert "todo_write" in prompt
    assert "多个执行步骤" in prompt
    assert "单步问答、单次检索和单次查询不要调用" in prompt


def test_platform_prompt_requires_publishing_generated_files_for_download():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={"Write", "publish_generated_file"},
    )

    assert "publish_generated_file" in prompt
    assert "生成下载地址" in prompt
    assert "download_url" in prompt
    assert "不得返回物理路径或臆造链接" in prompt


def test_platform_prompt_describes_bound_office_read_write_tools():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={
            "word_document_read",
            "word_document_write",
            "excel_document_read",
            "excel_document_write",
        },
    )

    assert "word_document_read" in prompt
    assert "word_document_write" in prompt
    assert "excel_document_read" in prompt
    assert "excel_document_write" in prompt
    assert "Word/Excel" in prompt
    assert "artifact.download_url" in prompt
    assert "必须优先调用对应的 *_read 工具" in prompt
    assert "必须优先调用对应的 *_write 工具" in prompt


def test_platform_prompt_does_not_claim_unbound_office_tools():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={"word_document_write"},
    )

    assert "word_document_write" in prompt
    assert "excel_document_write" not in prompt
    assert "excel_document_read" not in prompt
    assert "Word/Excel" not in prompt
    assert "Word 文件" in prompt


def test_platform_prompt_office_write_does_not_require_duplicate_publish():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={"word_document_write", "publish_generated_file"},
    )

    assert "word_document_write" in prompt
    assert "不要再次调用 publish_generated_file" in prompt


def test_platform_prompt_inventory_uses_effective_runtime_tool_names():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["search_knowledge_base", "memory_search"]),
        runtime_tool_names={"memory_search"},
    )

    assert "## 本轮可用工具" in prompt
    assert "- memory_search:" in prompt
    assert "- search_knowledge_base:" not in prompt


def test_platform_prompt_inventory_keeps_configured_knowledge_tool_for_knowledge_turn():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["search_knowledge_base"]),
        runtime_tool_names={"search_knowledge_base"},
    )

    assert "- search_knowledge_base:" in prompt


def test_session_status_prompt_explains_runtime_snapshot_trigger():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={"session_status"},
    )

    assert "session_status" in prompt
    assert "会话、设备、模型上下文、工作区、沙箱策略和后端运行环境" in prompt
    assert "只读" in prompt
    assert "优先调用 **session_status**" in prompt


def test_session_status_prompt_guidance_is_absent_when_tool_is_unavailable():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={"get_current_model"},
    )

    assert "会话、设备、模型上下文、工作区、沙箱策略和后端运行环境" not in prompt
    assert "优先调用 **session_status**" not in prompt


def test_effective_prompt_tool_names_uses_configured_tools_and_enabled_flag():
    config = SimpleNamespace(
        agent_name="TestAgent",
        tools=[
            "search_knowledge_base",
            {"name": "execute_sql_query", "enabled": False},
        ],
    )

    names = resolve_effective_prompt_tool_names(config)

    assert "search_knowledge_base" in names
    assert "execute_sql_query" not in names


def test_effective_prompt_tool_names_exposes_configured_tools():
    config = SimpleNamespace(
        agent_name="TestAgent",
        tools=["Bash", "excel_document_write"],
    )
    names = resolve_effective_prompt_tool_names(config)

    assert "excel_document_write" in names
    assert "Bash" in names


@pytest.mark.asyncio
async def test_effective_prompt_tool_names_filters_acquisition_tools_on_reuse():
    config = SimpleNamespace(
        agent_name="TestAgent",
        tools=["sub_agent_call", "execute_sql_query", "write_file"],
    )
    decision = TurnDecision(
        reusable_result_mode="reuse",
        reusable_result_id="result-1",
    )

    names = await resolve_effective_prompt_tool_names_for_turn(
        config,
        current_user_query="生成分析报告",
        turn_decision=decision,
    )

    assert "write_file" in names
    assert "sub_agent_call" not in names
    assert "execute_sql_query" not in names


def test_platform_prompt_prefers_mermaid_for_structural_diagrams_only():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=[]),
    )

    assert "流程图、原理图、系统架构图、组织架构图" in prompt
    assert "优先使用 Mermaid" in prompt
    assert "```mermaid" in prompt
    assert "```chart``` / ECharts" in prompt
    assert "Mermaid 仅用于流程图" in prompt


def test_platform_prompt_applies_echarts_contract_to_all_numeric_data_charts():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=[]),
    )

    assert "全平台数据图表" in prompt
    assert "趋势、排名、分类、占比" in prompt
    assert "禁止使用 Mermaid、xychart" in prompt
    assert "必须使用 ```chart``` 代码块" in prompt
    assert "series 必须是数组" in prompt
    assert "禁止 JavaScript 函数" in prompt
    assert "不得使用根节点 type + data.datasets" in prompt
    assert "candlestick" in prompt
    assert "line、bar、pie、scatter、gauge、radar、funnel、heatmap、treemap、candlestick" in prompt


def test_multi_agent_synthesis_prompt_keeps_global_echarts_contract():
    prompt = AgentServicePrompts.MULTI_AGENT_SYNTHESIS_SYSTEM

    assert "全平台数据图表" in prompt
    assert "禁止使用 Mermaid、xychart" in prompt
    assert "必须使用 ```chart``` 代码块" in prompt


def test_interactive_prompt_keeps_inspirational_quick_suggestions_by_default():
    assembled = assemble_system_prompt(_params())

    assert "普通交互式会话" in assembled.full_text
    assert "尽可能提供 2-3 个" in assembled.full_text
    assert "quick_suggestions_forbidden=true" not in assembled.full_text


def test_platform_prompt_prioritizes_explicit_question_requests():
    assembled = assemble_system_prompt(_params())

    assert "用户明确要求提问" in assembled.full_text
    assert "主动互动模式" in assembled.full_text
    assert "列出问题" in assembled.full_text


def test_automatic_delivery_prompt_forbids_quick_suggestions():
    assembled = assemble_system_prompt(_params(quick_suggestions_forbidden=True))

    assert "quick_suggestions_forbidden=true" in assembled.full_text
    assert "定时任务、订阅任务" in assembled.full_text
    assert "禁止输出任何 quick" in assembled.full_text
    assert "普通交互式会话中，回答完成后尽可能提供" not in assembled.full_text


def test_dynamic_builder_uses_the_canonical_core_prompt_once():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        "Agent prompt",
        agent_config=SimpleNamespace(tools=[]),
    )

    # 品牌名可由品牌个性化配置覆盖，按实际生效值断言
    from app.services.branding_settings_service import BrandingSettingsService

    brand = BrandingSettingsService.get_prompt_brand_name()
    assert prompt.count(f"[{brand} · 全局守则]") == 1
    assert prompt.count("## 权威与冲突") == 1
    assert prompt.endswith("Agent prompt")


def test_skill_prompt_keeps_workflow_below_platform_permissions():
    prompt = AgentServicePrompts.skills_profile(
        [
            "=== 已匹配技能: report (ID: report) ===\n"
            "- 完整指令: 未预载；执行前必须调用 read_skill_instruction"
        ]
    )

    assert "不扩大平台权限" in prompt
    assert "工具门禁" in prompt


def test_prompt_includes_normalized_turn_context_without_replacing_agent_prompt():
    assembled = assemble_system_prompt(
        _params(
            turn_decision=TurnDecision(
                source="internal_structured_data",
                capability="data_query",
                semantic_intent="DATA_QUERY",
                relation_to_previous="new_topic",
                reference_mode="new_query",
                freshness_requirement="realtime",
                needs_fresh_data=True,
                allows_data_route=True,
            )
        )
    )

    assert "## 本轮执行上下文（平台路由快照）" in assembled.full_text
    assert "请求来源：internal_structured_data" in assembled.full_text
    assert "路由层已允许进入结构化业务数据能力" in assembled.full_text
    assert assembled.full_text.index("本轮执行上下文") < assembled.full_text.index("Agent DB prompt")
    assert "turn_decision" in assembled.section_names
    assert assembled.section_char_counts["turn_decision"] > 0


def test_prompt_includes_accessible_resources_as_a_separate_dynamic_section():
    assembled = assemble_system_prompt(
        _params(
            user_profile="<USER_PROFILE>\n- Account Name: alice\n</USER_PROFILE>",
            accessible_resources=(
                "## 当前用户可访问的内部资源摘要\n"
                "### 知识库\n"
                "- 蔚来汽车手册：辅助驾驶和车辆使用说明"
            ),
        )
    )

    assert "蔚来汽车手册" in assembled.full_text
    assert assembled.section_names.index("user_profile") < assembled.section_names.index(
        "accessible_resources"
    )
    assert assembled.section_names.index("accessible_resources") < assembled.section_names.index(
        "agent_system_prompt"
    )
    assert assembled.section_char_counts["accessible_resources"] > 0


def test_platform_prompt_enforces_html_interactive_app_output():
    from app.services.ai.agent_prompts import AgentServicePrompts

    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(None)
    assert "HTML 交互应用" in prompt
    assert "必须直接在回答正文中输出包含完整结构的 ```html 代码块" in prompt
    assert "严禁" in prompt
    assert "除非用户明确表达“保存为文件”、“下载”或“导出”" in prompt


# MCP 工具的平台内部标识（server_name:tool_name）与模型侧 Function Calling 名不同，
# 提示词清单必须给出模型侧可调用名，否则模型照抄平台标识会被运行时白名单拦截。
MCP_PLATFORM_TOOL_NAME = "mcp-public-admin-ivsom-mcp-server:mcp_query_abnormal_list"
MCP_MODEL_TOOL_NAME = "mcp_mcp-public-admin-ivsom-mcp-server_mcp_query_abnor_c243c57fdb"


def _prompt_inventory_names(prompt: str) -> set[str]:
    """解析「本轮可用工具」清单中的工具调用名（忽略摘要与说明行）。"""
    lines = prompt.split("## 本轮可用工具", 1)[1].splitlines()[1:]
    names: set[str] = set()
    started = False
    for line in lines:
        match = re.match(r"^- ([A-Za-z0-9_:-]+)(?::\s|\s*$)", line)
        if not match:
            if started:
                break
            continue
        started = True
        names.add(match.group(1))
    return names


def test_prompt_tool_inventory_lists_mcp_tools_by_model_callable_name():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={MCP_PLATFORM_TOOL_NAME},
    )

    assert f"- {MCP_MODEL_TOOL_NAME}" in prompt
    assert MCP_PLATFORM_TOOL_NAME not in prompt


def test_prompt_tool_inventory_names_satisfy_function_calling_contract():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={MCP_PLATFORM_TOOL_NAME, "session_status", "Bash"},
    )

    names = _prompt_inventory_names(prompt)

    assert names == {"Bash", "session_status", MCP_MODEL_TOOL_NAME}
    for name in names:
        assert re.fullmatch(r"[a-zA-Z0-9_-]+", name), name


def test_prompt_tool_inventory_documents_mcp_alias_rule_when_mcp_tools_present():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={MCP_PLATFORM_TOOL_NAME},
    )

    assert "平台内部标识" in prompt
    assert MCP_MODEL_TOOL_NAME in prompt


def test_prompt_tool_inventory_omits_mcp_alias_rule_without_mcp_tools():
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={"session_status", "Bash"},
    )

    assert "平台内部标识" not in prompt


def test_effective_prompt_tool_names_render_as_agreed_mcp_callable_name():
    config = SimpleNamespace(
        agent_name="TestAgent",
        tools=[{"name": MCP_PLATFORM_TOOL_NAME, "enabled": True}],
    )

    configured = resolve_effective_prompt_tool_names(config)
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names=configured,
    )

    inventory = _prompt_inventory_names(prompt)

    assert MCP_MODEL_TOOL_NAME in inventory
    assert MCP_PLATFORM_TOOL_NAME not in prompt


def test_prompt_inventory_mcp_name_matches_registered_model_tool_name():
    """清单里的 MCP 调用名必须等于 MCP 工厂实际注册给模型的名字。"""
    from app.models.mcp import McpToolCache
    from app.services.ai.tools.mcp_factory import McpToolFactory

    record = McpToolCache(
        id="tool-1",
        server_id="server-1",
        tool_name=MCP_PLATFORM_TOOL_NAME,
        tool_description="查询异常列表",
        parameter_schema='{"type": "object", "properties": {}}',
        is_published=True,
        is_available=True,
    )

    registered_name = McpToolFactory.create_tool(record).name
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        runtime_tool_names={record.tool_name},
    )

    assert registered_name == MCP_MODEL_TOOL_NAME
    assert _prompt_inventory_names(prompt) == {registered_name}


# ── 任务约束指令（task_constraints）────────────────────────────────────────


THREE_PATHS = (
    pytest.param({}, id="legacy-plain"),
    pytest.param({"cache_reorder_enabled": True, "cache_boundary_enabled": True}, id="legacy-cache-reorder"),
    pytest.param({"layout_mode": "enabled"}, id="enabled-plan"),
)


@pytest.mark.parametrize("path_kwargs", THREE_PATHS)
def test_task_constraints_blank_is_never_injected(path_kwargs):
    assembled = assemble_system_prompt(_params(task_constraints="   ", **path_kwargs))

    assert "## 任务约束（冲突裁决）" not in assembled.full_text
    assert "task_constraints" not in assembled.section_names


@pytest.mark.parametrize("path_kwargs", THREE_PATHS)
def test_task_constraints_appended_to_system_tail(path_kwargs):
    assembled = assemble_system_prompt(
        _params(task_constraints="禁止输出图表代码块；用无序列表呈现。", **path_kwargs)
    )

    assert assembled.full_text.rstrip().endswith("</task_constraints>")
    assert "禁止输出图表代码块；用无序列表呈现。" in assembled.full_text
    assert "task_constraints" in assembled.section_names


@pytest.mark.parametrize("path_kwargs", THREE_PATHS)
def test_task_constraints_section_char_count_tracks_content(path_kwargs):
    assembled = assemble_system_prompt(_params(task_constraints="禁止图表", **path_kwargs))

    assert assembled.section_char_counts["task_constraints"] > 0


def test_task_constraints_injected_for_non_local_engine_legacy_path():
    """非 LOCAL 引擎（RAGFlow / OpenClaw）的 legacy 分支同样要注入约束。

    平台规则段只在 LOCAL 引擎产出，但「任务约束」是任务级要求，
    不能因为引擎类型而静默失效——否则同一字段的行为随智能体类型变化。
    """
    assembled = assemble_system_prompt(
        _params(task_constraints="禁止输出图表代码块。", engine_type="RAGFLOW")
    )

    assert assembled.full_text.rstrip().endswith("</task_constraints>")
    assert "禁止输出图表代码块。" in assembled.full_text


def test_task_constraints_blank_not_injected_for_non_local_engine():
    assembled = assemble_system_prompt(_params(task_constraints="   ", engine_type="RAGFLOW"))

    assert "## 任务约束（冲突裁决）" not in assembled.full_text



@pytest.mark.asyncio
async def test_effective_prompt_tool_names_keep_delegation_tool_on_receipt_even_if_force_reuse(
    monkeypatch,
):
    """force_reuse 不能绕过「提问回执」判定。

    `resolve_effective_prompt_tool_names_for_turn` 过去写 `if force_reuse or should_inject(...)`，
    短路让回执判断根本没机会执行；而运行时侧的 `filter_tools_for_reusable_result`
    是把 force_reuse 传进同一个函数里判的。两边一旦不同步，就会出现「提示词清单
    里没有 sub_agent_call，运行时其实有」的假拦截。
    """
    from app.services.ai import session_tool_artifact as artifact_mod

    receipt = (
        "【用户回答】\n"
        "问题: 请问您计划哪一天从上海出发去北京?\n"
        "所选选项: 今天（2026-11-10） (today)\n"
        "interaction_type: question\n"
        "question_id: uq_f28dca64d3f1d785\n"
        'selected_option_ids: ["today"]\n'
        "custom_input: \n"
        "请继续完成提问前尚未完成的项，不要只处理本次提问涉及的那一项。"
    )
    config = SimpleNamespace(
        agent_name="TestAgent",
        tools=["sub_agent_call", "execute_sql_query", "write_file"],
    )
    decision = TurnDecision(
        reusable_result_mode="reuse",
        reusable_result_id="result-1",
    )
    artifact = artifact_mod.build_artifact_payload(
        tool_name="sub_agent_call",
        tool_args={"agent_name": "chat-bi"},
        tool_output="上海到北京的高铁共 42 班。",
        source_type="system",
        user_question="查上海到北京的火车票",
        trace_id="trace-1",
    )

    async def _fake_load(*args, **kwargs):
        return artifact

    monkeypatch.setattr(
        "app.services.ai.session_tool_artifact.load_session_tool_artifact", _fake_load
    )

    names = await resolve_effective_prompt_tool_names_for_turn(
        config,
        current_user_query=receipt,
        turn_decision=decision,
    )

    assert "sub_agent_call" in names, (
        "提问回执轮即便被判为 reuse，也不能把委派工具从提示词清单里删掉"
    )


def test_team_copy_guidance_only_when_tool_is_bound():
    """`copy_to_team_space` 的用法只在工具真绑定时出现。

    这段指引原先被塞进 `_PLATFORM_FILE_PATH_ANTI_BLIND_GUESS_RULES`——那条只要绑了任一
    文件工具就会注入。于是「绑了 Write 但没绑复制工具」的智能体会读到「用 copy_to_team_space」，
    然后去调一个不存在的工具。提示词里出现的工具必须在清单里，这是平台一贯口径。
    """
    with_tool = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write", "copy_to_team_space"]),
    )
    without_tool = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write"]),
    )

    assert "copy_to_team_space" in with_tool
    assert "整目录进团队空间" in with_tool
    assert "overwrite=true" in with_tool
    assert "copy_to_team_space" not in without_tool
    assert "整目录进团队空间" not in without_tool


def test_team_patch_guidance_only_when_tool_is_bound():
    """`apply_team_patch` 的草稿工作流只在工具真绑定时出现。"""
    with_tool = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write", "apply_team_patch"]),
        sandbox_policy="docker",
    )
    without_tool = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write"]),
        sandbox_policy="docker",
    )

    assert "apply_team_patch" in with_tool
    assert "base_sha256" in with_tool
    assert "team-drafts" in with_tool
    assert "apply_team_patch" not in without_tool
    assert "team-drafts" not in without_tool


def test_team_patch_draft_workflow_requires_a_shell_tool():
    """没有 Bash 就无从 cp/diff/sha256sum，不能只凭补丁工具绑定注入这套工作流。"""
    without_shell = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Read", "Write", "apply_team_patch"]),
        sandbox_policy="docker",
    )

    assert "team-drafts" not in without_shell
    assert "sha256sum" not in without_shell


@pytest.mark.parametrize("policy", ["local", "e2b", "ssh"])
def test_team_patch_guidance_never_points_to_sandbox_path_without_readonly_mount(policy):
    """local/e2b/ssh 没有团队只读挂载，不能给出 /workspace/.team 或沙箱草稿流程。"""
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write", "apply_team_patch"]),
        sandbox_policy=policy,
    )

    assert "/workspace/.team" not in prompt
    assert "team-drafts" not in prompt
    assert "禁止用 Bash 直接写团队目录" in prompt
    assert "apply_team_patch" in prompt
    assert "base_sha256" in prompt


def test_team_patch_guidance_uses_sandbox_view_only_with_docker_or_k8s():
    docker_prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write", "apply_team_patch"]),
        sandbox_policy="docker",
    )

    assert "/workspace/.team" in docker_prompt
    assert "team-drafts" in docker_prompt
    assert "diff 返回 1 属正常" in docker_prompt
    assert "shasum -a 256" in docker_prompt
    assert "不要用交互式 `vi`" in docker_prompt


def test_team_patch_guidance_hides_sandbox_path_when_k8s_mount_capability_is_false(
    monkeypatch,
):
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.k8s_team_mounts_capability_sync",
        lambda: False,
    )
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write", "apply_team_patch"]),
        sandbox_policy="k8s",
    )

    assert "/workspace/.team" not in prompt
    assert "team-drafts" not in prompt


@pytest.mark.parametrize(
    ("failure_active", "expect_view"),
    [(True, False), (False, True)],
)
def test_team_patch_guidance_follows_k8s_user_mount_failure_state(
    monkeypatch, failure_active, expect_view
):
    """K8s 每用户挂载熔断必须同步到提示词；未熔断且确有挂载条目时才给只读视图。"""
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.k8s_team_mounts_capability_sync",
        lambda: True,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.plan_from_user_snapshot",
        lambda user_info: SimpleNamespace(
            entries=[SimpleNamespace(space_id="sp-1")],
            signature="sig",
        ),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._sandbox_user_key_from_user_info",
        lambda user_info: "k8s-user",
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._k8s_team_mount_failure_active",
        lambda user_key, signature: failure_active,
    )

    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write", "apply_team_patch"]),
        sandbox_policy="k8s",
        user_info={"user_id": 1, "user_name": "k8s-user"},
    )

    if expect_view:
        assert "/workspace/.team" in prompt
        assert "team-drafts" in prompt
    else:
        assert "/workspace/.team" not in prompt
        assert "team-drafts" not in prompt


def test_team_patch_guidance_mentions_only_bound_fallback_tools():
    """提示词里引用的 Write/Edit/Office/复制工具必须真的绑定了。"""
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "apply_team_patch"]),
        sandbox_policy="docker",
    )
    segment = prompt.split("团队文本文件的片段修改", 1)[1].split("\n- **", 1)[0]

    for name in (
        "`Write`",
        "`Edit`",
        "word_document_write",
        "excel_document_write",
        "copy_to_team_space",
    ):
        assert name not in segment

    full_prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(
            tools=[
                "Bash",
                "Write",
                "Edit",
                "word_document_write",
                "excel_document_write",
                "copy_to_team_space",
                "apply_team_patch",
            ]
        ),
        sandbox_policy="docker",
    )
    full_segment = full_prompt.split("团队文本文件的片段修改", 1)[1].split("\n- **", 1)[0]
    for name in (
        "`Write`",
        "`Edit`",
        "word_document_write",
        "excel_document_write",
        "copy_to_team_space",
    ):
        assert name in full_segment


@pytest.mark.parametrize("policy", ["local", "e2b", "ssh"])
def test_team_copy_guidance_avoids_sandbox_paths_without_readonly_mount(policy):
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=SimpleNamespace(tools=["Bash", "Write", "copy_to_team_space"]),
        sandbox_policy=policy,
    )
    segment = prompt.split("整目录进团队空间", 1)[1].split("\n- **", 1)[0]

    assert "/workspace/.team" not in segment
    assert "/workspace/projects" not in segment
    assert "禁止用 Bash 直接写团队目录" in prompt


@pytest.mark.parametrize("layout_mode", ["legacy", "enabled"])
def test_prompt_assembly_passes_sandbox_policy_to_team_guidance(layout_mode):
    docker = assemble_system_prompt(
        _params(
            runtime_tool_names={"Bash", "apply_team_patch"},
            sandbox_policy="docker",
            layout_mode=layout_mode,
        )
    )
    local = assemble_system_prompt(
        _params(
            runtime_tool_names={"Bash", "apply_team_patch"},
            sandbox_policy="local",
            layout_mode=layout_mode,
        )
    )

    assert "/workspace/.team" in docker.full_text
    assert "team-drafts" in docker.full_text
    assert "/workspace/.team" not in local.full_text
    assert "team-drafts" not in local.full_text


@pytest.mark.parametrize("layout_mode", ["legacy", "enabled"])
def test_prompt_assembly_passes_user_info_to_k8s_team_guidance(
    monkeypatch, layout_mode
):
    """legacy 与 enabled 两条装配路径都必须把当前用户上下文传给挂载判定。"""
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.k8s_team_mounts_capability_sync",
        lambda: True,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.plan_from_user_snapshot",
        lambda user_info: SimpleNamespace(
            entries=[SimpleNamespace(space_id="sp-1")],
            signature="sig",
        ),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._sandbox_user_key_from_user_info",
        lambda user_info: "k8s-user",
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._k8s_team_mount_failure_active",
        lambda user_key, signature: True,
    )

    assembled = assemble_system_prompt(
        _params(
            runtime_tool_names={"Bash", "apply_team_patch"},
            sandbox_policy="k8s",
            user_info={"user_id": 1, "user_name": "k8s-user"},
            layout_mode=layout_mode,
        )
    )

    assert "/workspace/.team" not in assembled.full_text
    assert "team-drafts" not in assembled.full_text
