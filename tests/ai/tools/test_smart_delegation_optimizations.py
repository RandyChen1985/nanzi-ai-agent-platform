"""智能委派流程与提示词布局优化回归测试。

覆盖：
1. 传统/observe 布局分支与非 LOCAL 引擎分支保留 sub_agents_context（不丢通讯录与专家团身份段）；
2. 空白名单（delegable_agent_ids=[]）时提示词能力表与运行时工具同源隐藏委派工具；
3. 自动委派主链路下强查数识别、幻觉守卫与授权知识库目录匹配；
4. 专家团主专家接入工具预检委派信息并复用 AgentContext.delegable_agents_snapshot；
5. 通讯录专长摘要提取、超阈值紧凑视图与 list_available_agents 关键词/能力筛选；
6. filter_delegable_agents 批量权限集合优化（消除 N+1 查库）；
7. sub_agent_call 支持 context_summary 背景约束透传。
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.context import AgentContext, set_agent_context
from app.schemas.agent import ChatConfig
from app.services.ai.agent_prompts import AgentServicePrompts
from app.services.ai.agent_roster import (
    COMPACT_ROSTER_THRESHOLD,
    build_sub_agents_context,
)
from app.services.ai.knowledge_catalog import (
    AuthorizedKnowledgeCatalog,
    KnowledgeBaseCatalogItem,
)
from app.services.ai.prompt_assembler import (
    PromptAssemblyInput,
    assemble_system_prompt,
    resolve_effective_prompt_tool_names,
)
from app.services.ai.request_decision import RequestCapability, RequestSource
from app.services.ai.runners.assistant_agent_runner import AssistantAgentRunner
from app.services.ai.tools.agent_delegate_tool import (
    _build_agent_delegation_hint,
    filter_delegable_agents,
    is_delegation_explicitly_disabled,
    sub_agent_call,
)
from app.services.ai.tools.resource_catalog_tools import list_available_agents
from app.services.ai.turn_decision import TurnDecision

pytestmark = pytest.mark.no_infrastructure


def test_observe_and_non_local_prompt_layouts_preserve_sub_agents_context():
    """observe / 传统非重排分支与非 LOCAL 分支都必须保留 sub_agents_context。"""
    sub_ctx = "## 你的团队：数据专家团\n\n## 可委派子智能体清单 (可用通讯录)\n- `chat-bi`"
    local_assembled = assemble_system_prompt(
        PromptAssemblyInput(
            agent_system_prompt="Agent prompt",
            agent_config=SimpleNamespace(tools=[]),
            engine_type="LOCAL",
            skills_injection=[],
            skills_already_loaded=True,
            skills_dir="skills",
            layout_mode="observe",
            cache_boundary_enabled=False,
            cache_reorder_enabled=False,
            sub_agents_context=sub_ctx,
        )
    )
    assert sub_ctx in local_assembled.full_text

    external_assembled = assemble_system_prompt(
        PromptAssemblyInput(
            agent_system_prompt="Agent prompt",
            agent_config=SimpleNamespace(tools=[]),
            engine_type="RAGFLOW",
            skills_injection=[],
            skills_already_loaded=True,
            skills_dir="skills",
            layout_mode="observe",
            sub_agents_context=sub_ctx,
        )
    )
    assert sub_ctx in external_assembled.full_text


def test_empty_allowlist_hides_delegation_tools_in_prompt_and_runtime_names():
    """delegable_agent_ids=[] 时，提示词工具清单与全局能力表必须同步隐藏委派工具。"""
    agent_cfg = SimpleNamespace(
        agent_id="sys-agent-chat",
        agent_name="main",
        tools=[{"name": "sub_agent_call", "delegable_agent_ids": []}],
    )
    assert is_delegation_explicitly_disabled(agent_cfg.tools) is True

    effective_names = resolve_effective_prompt_tool_names(agent_cfg)
    assert "sub_agent_call" not in effective_names
    assert "sub_agent_batch_call" not in effective_names
    assert "todo_write" in effective_names

    # 即使外部显式传了包含 sub_agent_call 的 runtime_tool_names，能力表也应按空白名单裁剪
    global_prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        "base",
        agent_config=agent_cfg,
        runtime_tool_names={"sub_agent_call", "sub_agent_batch_call", "get_myinfo"},
    )
    assert "必须调用 sub_agent_call" not in global_prompt
    assert "sub_agent_batch_call" not in global_prompt


def test_automatic_delegation_detects_strong_data_query_and_runs_hallucination_guard():
    """自动委派主链路对强业务查数诉求必须触发 DATA_QUERY 决策并激活幻觉守卫。"""
    cfg = ChatConfig(
        agent_id="sys-agent-chat",
        agent_name="main",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="main",
        tools=[],
    )
    runner = AssistantAgentRunner(
        config=cfg,
        trace_id="t-auto-data",
        trace_buffer=[],
        user_info={"role": "user", "user_id": "2"},
        turn_decision=TurnDecision.for_default_main_delegation(cfg),
    )

    query = "查询本月各部门销售额和订单数排名"
    assert runner._should_run_data_hallucination_guard(query) is True

    decision = runner._resolve_grounding_request_decision(query)
    assert decision.source is RequestSource.INTERNAL_STRUCTURED_DATA
    assert decision.capability is RequestCapability.DATA_QUERY
    assert decision.should_delegate is True
    assert decision.delegate_capability == "data_query"


def test_automatic_delegation_uses_cached_knowledge_catalog_to_avoid_false_kb_delegation():
    """自动委派挂载授权知识库目录后，泛化词无高置信命中时不得误升级为知识库委派。"""
    cfg = ChatConfig(
        agent_id="sys-agent-chat",
        agent_name="main",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="main",
        tools=[],
    )
    runner = AssistantAgentRunner(
        config=cfg,
        trace_id="t-auto-kb",
        trace_buffer=[],
        user_info={"role": "user", "user_id": "2"},
        turn_decision=TurnDecision.for_default_main_delegation(cfg),
    )
    runner._cached_knowledge_catalog = AuthorizedKnowledgeCatalog(
        status="available",
        items=(
            KnowledgeBaseCatalogItem(
                ragflow_dataset_id="kb-hr",
                name="员工考勤与请假制度手册",
                description="包含年假、病假、调休和考勤打卡规则",
            ),
        ),
    )

    matched = runner._resolve_grounding_request_decision("查一下公司年假和请假制度规定")
    assert matched.source is RequestSource.INTERNAL_DOCS
    assert matched.should_delegate is True
    assert matched.delegate_capability == "knowledge_base"

    unmatched = runner._resolve_grounding_request_decision("查一下量子计算最新行业政策手册")
    assert unmatched.should_delegate is False
    assert unmatched.knowledge_fallback_allowed is True


@pytest.mark.asyncio
async def test_expert_team_lead_resolves_delegation_info_and_reuses_context_snapshot():
    """专家团主专家（非 Main）同样能获取委派预检信息，且优先复用 AgentContext 快照免二次查库。"""
    team_lead_cfg = ChatConfig(
        agent_id="team-lead-1",
        agent_name="ops-team-lead",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="team lead",
        tools=[{"name": "sub_agent_call", "delegable_agent_ids": ["member-1"]}],
    )
    member = SimpleNamespace(
        id="member-1",
        name="ops-data",
        display_name="运维数据专家",
        capabilities=["data_query"],
        sort_order=10,
    )
    ctx = AgentContext(
        agent_id="team-lead-1",
        agent_name="ops-team-lead",
        user_id=1,
        delegable_agents_snapshot=[member],
    )
    set_agent_context(ctx)
    try:
        runner = AssistantAgentRunner(
            config=team_lead_cfg,
            trace_id="t-team",
            trace_buffer=[],
            user_info={"role": "user", "user_id": "1"},
        )
        with patch(
            "app.services.ai.agent_roster.resolve_delegable_system_agents_for_user",
            AsyncMock(side_effect=AssertionError("不应在快照可用时重新查库")),
        ):
            aliases, cap_map, alias_map = await runner._resolve_available_sub_agent_delegation_info()
    finally:
        set_agent_context(None)

    assert aliases is not None
    assert "ops-data" in aliases
    assert "运维数据专家" in aliases
    assert cap_map == {"data_query": ["ops-data"]}
    # 别名 → 规范英文标识：显式点名按身份去重，中文/下划线变体不会再被算成多个目标
    assert alias_map["ops-data"] == "ops-data"
    assert alias_map["运维数据专家"] == "ops-data"


def test_build_sub_agents_context_renders_hint_and_switches_to_compact_mode():
    """通讯录应展示专长摘要，且候选超过阈值时自动切换为紧凑模式。"""
    agent = SimpleNamespace(
        id="a1",
        name="finance-bi",
        display_name="财务查数专家",
        description="负责财务口径与应收应付分析",
        capabilities=["data_query"],
        engine_type="LOCAL",
        engine_config={"dataset_ids": ["kb-1", "kb-2"]},
    )
    hint = _build_agent_delegation_hint(
        agent,
        tools=[
            {"name": "get_dataset_schema", "metadata_dataset_ids": [10, 11]},
            {"name": "erp_mcp:query_invoice"},
            {"name": "memory_search"},
        ],
    )
    assert "绑定2个知识库" in hint
    assert "绑定2个数据集" in hint
    assert "MCP:erp_mcp" in hint
    assert "memory_search" not in hint

    agent._delegation_hint = hint
    normal_text = build_sub_agents_context([agent])
    assert normal_text is not None
    assert "**专长摘要**:" in normal_text
    assert "MCP:erp_mcp" in normal_text

    many_agents = [
        SimpleNamespace(
            id=f"a-{idx}",
            name=f"expert-{idx}",
            display_name=f"专家{idx}",
            description="负责某项专项业务分析" * 10,
            capabilities=["general_chat"],
            _delegation_hint="工具:custom_tool",
        )
        for idx in range(COMPACT_ROSTER_THRESHOLD + 2)
    ]
    compact_text = build_sub_agents_context(many_agents)
    assert compact_text is not None
    assert "已切换为紧凑视图" in compact_text
    assert "list_available_agents(keyword=..., capability=...)" in compact_text


@pytest.mark.asyncio
async def test_filter_delegable_agents_batches_system_permission_lookup():
    """非管理员校验多个系统智能体时只调一次 get_user_permissions，避免 N+1 查库。"""
    agents = [
        SimpleNamespace(id="sys-1", name="a1", is_enabled=True, is_system=True),
        SimpleNamespace(id="sys-2", name="a2", is_enabled=True, is_system=True),
        SimpleNamespace(id="sys-3", name="a3", is_enabled=True, is_system=True),
    ]
    fake_perms = SimpleNamespace(
        roles=["user"],
        permissions=SimpleNamespace(agents=["sys-1", "sys-3"]),
    )
    perm_instance = MagicMock()
    perm_instance.get_user_permissions = AsyncMock(return_value=fake_perms)
    perm_instance.check_permission = AsyncMock(
        side_effect=AssertionError("批量权限集合路径下不应逐条调用 check_permission")
    )

    with patch(
        "app.services.ai.tools.agent_delegate_tool.PermissionService",
        return_value=perm_instance,
    ):
        allowed = await filter_delegable_agents(
            session=MagicMock(),
            agents=agents,
            user_id=42,
            is_admin=False,
            user_name="alice",
            current_agent_id="sys-agent-chat",
        )

    assert [a.id for a in allowed] == ["sys-1", "sys-3"]
    perm_instance.get_user_permissions.assert_awaited_once_with(42)


@pytest.mark.asyncio
async def test_list_available_agents_supports_keyword_and_capability_filters():
    """list_available_agents 支持按 keyword / capability 过滤，并在筛空时给出清晰 note。"""
    bi_agent = SimpleNamespace(
        id="sys-bi",
        name="chat-bi",
        display_name="数据智能助手",
        description="负责销售与财务查数",
        capabilities=["data_query"],
        is_system=True,
        _delegation_hint="绑定2个数据集；工具:MCP:erp_mcp",
    )
    kb_agent = SimpleNamespace(
        id="sys-kb",
        name="knowledge-base",
        display_name="制度知识助手",
        description="负责员工手册与制度文档检索",
        capabilities=["knowledge_base"],
        is_system=True,
    )
    ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        user_dimensions={"user_name": "admin"},
    )
    set_agent_context(ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    try:
        with (
            patch(
                "app.services.ai.tools.resource_catalog_tools.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.agent_manager.AgentManagerService.get_active_agent_config",
                AsyncMock(
                    return_value=SimpleNamespace(
                        agent_id="sys-agent-chat",
                        agent_name="main",
                        tools=[],
                    )
                ),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.resolve_accessible_agents_for_user",
                AsyncMock(return_value=[bi_agent, kb_agent]),
            ),
            patch(
                "app.services.ai.agent_roster.resolve_delegable_system_agents_for_user",
                AsyncMock(return_value=[bi_agent, kb_agent]),
            ),
        ):
            filtered_raw = await list_available_agents.func(keyword="财务", capability="data_query")
            filtered = json.loads(filtered_raw)
            assert filtered["count"] == 1
            assert filtered["total_delegable_count"] == 2
            assert filtered["items"][0]["agent_name"] == "chat-bi"
            assert filtered["items"][0]["delegation_hint"] == "绑定2个数据集；工具:MCP:erp_mcp"

            hint_raw = await list_available_agents.func(keyword="erp_mcp")
            hint_res = json.loads(hint_raw)
            assert hint_res["count"] == 1
            assert hint_res["items"][0]["agent_name"] == "chat-bi"

            empty_raw = await list_available_agents.func(keyword="不存在领域")
            empty_res = json.loads(empty_raw)
            assert empty_res["count"] == 0
            assert empty_res["total_delegable_count"] == 2
            assert "去掉筛选条件" in empty_res["note"]
    finally:
        set_agent_context(None)


@pytest.mark.asyncio
async def test_sub_agent_call_injects_context_summary_into_child_history():
    """sub_agent_call 传入 context_summary 时应结构化注入子代理首条消息。"""
    target_row = SimpleNamespace(
        id="agent-bi",
        name="chat-bi",
        display_name="数据专家",
        is_enabled=True,
        is_system=True,
    )
    target_cfg = ChatConfig(
        agent_id="agent-bi",
        agent_name="chat-bi",
        agent_display_name="数据专家",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="bi",
        tools=[],
        capabilities=["data_query"],
    )
    captured_history = []

    class FakeExecutor:
        async def execute(self, history):
            captured_history.extend(history)
            yield {"content": "本月总销售额 120 万"}

    ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        conversation_id="conv-ctx-1",
    )
    set_agent_context(ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    fake_store = MagicMock(save=AsyncMock(), load=AsyncMock(return_value=[]))
    try:
        with (
            patch(
                "app.services.ai.tools.agent_delegate_tool.refresh_delegation_limits_from_config",
                AsyncMock(),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_timeout_seconds",
                AsyncMock(return_value=60.0),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_result_max_chars",
                AsyncMock(return_value=8000),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AgentManagerService.get_active_agent_config",
                AsyncMock(side_effect=[SimpleNamespace(agent_id="sys-agent-chat", tools=[]), target_cfg]),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.resolve_delegable_agent_stages",
                AsyncMock(return_value=([target_row], [target_row], [target_row])),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._dispatch_sub_agent_executor",
                AsyncMock(return_value=FakeExecutor()),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.DelegationSessionStore.from_runtime",
                AsyncMock(return_value=fake_store),
            ),
        ):
            out = await sub_agent_call.func(
                agent_name="chat-bi",
                query="汇总华东区销售额",
                context_summary="时间范围：2026年11月；仅统计已结算订单",
            )
    finally:
        set_agent_context(None)

    assert "120 万" in out
    assert len(captured_history) == 1
    assert "[父会话背景约束]" in captured_history[0]["content"]
    assert "时间范围：2026年11月" in captured_history[0]["content"]
    assert "[本轮任务]\n汇总华东区销售额" in captured_history[0]["content"]
    # 写回子会话缓存的历史也必须保留背景约束，确保后续 resume=True 续聊不丢口径。
    saved_history = fake_store.save.await_args.kwargs["history"]
    assert "[父会话背景约束]" in saved_history[0]["content"]
    assert "仅统计已结算订单" in saved_history[0]["content"]


@pytest.mark.asyncio
async def test_resolve_delegation_result_max_chars_falls_back_on_config_error():
    """ConfigService/Redis 短暂异常时 _resolve_delegation_result_max_chars 应回退默认值而非打挂委派。"""
    from app.services.ai.tools.agent_delegate_tool import (
        DEFAULT_DELEGATION_RESULT_MAX_CHARS,
        _resolve_delegation_result_max_chars,
    )

    with patch(
        "app.services.config_service.ConfigService.get",
        AsyncMock(side_effect=ConnectionError("redis down")),
    ):
        assert await _resolve_delegation_result_max_chars() == DEFAULT_DELEGATION_RESULT_MAX_CHARS


def _observe_assembly(*, cache_boundary: bool, cache_reorder: bool, sub_ctx: str):
    return assemble_system_prompt(
        PromptAssemblyInput(
            agent_system_prompt="Agent prompt",
            agent_config=SimpleNamespace(tools=[]),
            engine_type="LOCAL",
            skills_injection=[],
            skills_already_loaded=True,
            skills_dir="skills",
            layout_mode="observe",
            cache_boundary_enabled=cache_boundary,
            cache_reorder_enabled=cache_reorder,
            sub_agents_context=sub_ctx,
        )
    )


def test_observe_layout_keeps_roster_after_cache_boundary():
    """传统/观测布局下通讯录必须落在缓存 boundary 之后，且不得进 stable_prefix。

    成员一变就改稳定前缀会把整段可缓存前缀打穿，与 enabled 布局把通讯录当
    dynamic section 的口径冲突。
    """
    from app.services.ai.prompt_assembler import NANZI_PROMPT_CACHE_BOUNDARY

    sub_ctx = "## 你的团队：数据专家团\n\n## 可委派子智能体清单 (可用通讯录)\n- `chat-bi`"
    assembled = _observe_assembly(cache_boundary=True, cache_reorder=False, sub_ctx=sub_ctx)

    assert NANZI_PROMPT_CACHE_BOUNDARY in assembled.full_text
    head, _, tail = assembled.full_text.partition(NANZI_PROMPT_CACHE_BOUNDARY)
    assert sub_ctx not in head
    assert sub_ctx in tail
    assert sub_ctx not in assembled.stable_prefix
    assert "sub_agents_context" in assembled.section_names
    assert assembled.section_char_counts["sub_agents_context"] == len(sub_ctx)


def test_observe_reorder_layout_keeps_roster_in_dynamic_suffix():
    """cache_reorder 分支（观察期遗留开关）同样不能静默丢掉通讯录。"""
    sub_ctx = "## 可委派子智能体清单 (可用通讯录)\n- `chat-bi`"
    assembled = _observe_assembly(cache_boundary=True, cache_reorder=True, sub_ctx=sub_ctx)

    assert sub_ctx in assembled.full_text
    assert sub_ctx in assembled.dynamic_suffix
    assert sub_ctx not in assembled.stable_prefix


@pytest.mark.asyncio
async def test_filter_delegable_agents_falls_back_when_permission_check_is_stubbed():
    """单测替换 PermissionService.check_permission 时必须回落逐条判定。

    批量快路径读的是 get_user_permissions，绕过替身后会读到空权限集合，把
    「已授权」的用例静默变成「全部不可委派」。
    """
    agents = [SimpleNamespace(id="sys-1", name="a1", is_enabled=True, is_system=True)]
    with (
        patch(
            "app.services.ai.tools.agent_delegate_tool.PermissionService.check_permission",
            AsyncMock(return_value=True),
        ),
        patch(
            "app.services.ai.tools.agent_delegate_tool.PermissionService.get_user_permissions",
            AsyncMock(side_effect=AssertionError("权限链路被替换后不应再走批量快路径")),
        ),
    ):
        allowed = await filter_delegable_agents(
            session=MagicMock(),
            agents=agents,
            user_id=42,
            is_admin=False,
            user_name="alice",
            current_agent_id="sys-agent-chat",
        )

    assert [a.id for a in allowed] == ["sys-1"]


def test_explicit_knowledge_selection_opens_docs_route_without_catalog():
    """用户本轮显式选了知识库时，即便没拿到授权目录也走知识库路由（不是通用问答）。"""
    cfg = ChatConfig(
        agent_id="sys-agent-chat",
        agent_name="main",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="main",
        tools=[],
    )
    runner = AssistantAgentRunner(
        config=cfg,
        trace_id="t-kb-ctx",
        trace_buffer=[],
        user_info={"role": "user", "user_id": "2"},
        turn_decision=TurnDecision.for_default_main_delegation(cfg),
    )
    ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=2,
        knowledge_dataset_ids=["kb-1"],
    )
    set_agent_context(ctx)
    try:
        decision = runner._resolve_grounding_request_decision("内部对此有哪些书面规定")
    finally:
        set_agent_context(None)

    assert decision.source is RequestSource.INTERNAL_DOCS
    assert decision.should_delegate is True
    assert decision.delegate_capability == "knowledge_base"


def test_historical_knowledge_attachment_does_not_force_knowledge_route():
    """历史消息继承的 knowledge_dataset_ids 不得作为本轮证据强制打开知识库路由。"""
    cfg = ChatConfig(
        agent_id="sys-agent-chat",
        agent_name="main",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="main",
        tools=[],
    )
    runner = AssistantAgentRunner(
        config=cfg,
        trace_id="t-kb-hist",
        trace_buffer=[],
        user_info={"role": "user", "user_id": "2"},
        turn_decision=TurnDecision.for_default_main_delegation(cfg),
    )
    ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=2,
        # 历史消息里曾经挂过知识库附件，但本轮未显式选定任何知识库
        knowledge_dataset_ids=["kb-old"],
        current_turn_knowledge_dataset_ids=[],
    )
    set_agent_context(ctx)
    try:
        # 与上条用例使用完全相同的 query 做严格对照：
        # 本轮显式选库会打开 INTERNAL_DOCS，而仅历史继承（current_turn=[]）不得强开知识库路由。
        decision = runner._resolve_grounding_request_decision("内部对此有哪些书面规定")
    finally:
        set_agent_context(None)

    assert decision.source is RequestSource.GENERAL
    assert decision.should_delegate is False
    assert decision.requires_knowledge_search is False


def test_sub_agent_call_repeat_signature_ignores_context_summary():
    """同轮对同一子智能体用相同裸 query 仅改写 context_summary，应被重复委派去重拦截。"""
    from app.services.ai.tools.agent_delegate_tool import (
        _configured_tool_name,
        _record_delegation_attempt,
    )

    assert _configured_tool_name("  execute_sql_query  ") == "execute_sql_query"
    assert _configured_tool_name({"name": " sub_agent_call "}) == "sub_agent_call"

    ctx = AgentContext(agent_id="sys-agent-chat", agent_name="main", user_id=1)
    first = _record_delegation_attempt(
        ctx,
        agent_name="chat-bi",
        display_name="数智分析",
        query="汇总华东区销售额",
    )
    second = _record_delegation_attempt(
        ctx,
        agent_name="chat-bi",
        display_name="数智分析",
        query="汇总华东区销售额",
    )
    assert first is None
    assert second is not None and "相同问题" in second


def test_snapshot_delegable_agent_detaches_from_orm_object():
    """delegable_agents_snapshot 应转为纯数据只读对象，彻底脱离 ORM 实例。"""
    from app.core.context import DelegableAgentSnapshot, snapshot_delegable_agent

    class FakeOrmAgent:
        id = "agent-bi"
        name = "chat-bi"
        display_name = "数智分析"
        description = "查业务指标"
        capabilities = ["data_query", ""]
        sort_order = 10
        # 生产侧由 _attach_delegation_hint 写入的是 _delegation_hint（带下划线）
        _delegation_hint = "绑定2个数据集；工具:MCP:erp"

        @property
        def lazy_relation(self):
            raise AssertionError("快照转换不应触发任何 ORM 关系属性")

    snap = snapshot_delegable_agent(FakeOrmAgent())
    assert isinstance(snap, DelegableAgentSnapshot)
    assert snap.id == "agent-bi"
    assert snap.name == "chat-bi"
    assert snap.capabilities == ("data_query",)
    assert snap.sort_order == 10
    assert snap.delegation_hint == "绑定2个数据集；工具:MCP:erp"
    assert snap._delegation_hint == "绑定2个数据集；工具:MCP:erp"


@pytest.mark.asyncio
async def test_filter_delegable_agents_promotes_admin_role_for_personal_only_candidates():
    """候选全为自建智能体且调用方未传 is_admin 时，库中 admin 角色同样应放行跨人自建智能体。"""
    agents = [
        SimpleNamespace(
            id="personal-other",
            name="other-bot",
            is_enabled=True,
            is_system=False,
            created_by="bob",
        )
    ]
    fake_perms = SimpleNamespace(
        roles=["admin"],
        permissions=SimpleNamespace(agents=[]),
    )
    with patch(
        "app.services.ai.tools.agent_delegate_tool.PermissionService.get_user_permissions",
        AsyncMock(return_value=fake_perms),
    ) as mock_get_perms:
        allowed = await filter_delegable_agents(
            session=MagicMock(),
            agents=agents,
            user_id=9,
            is_admin=False,
            user_name="alice",
            current_agent_id="sys-agent-chat",
            allow_personal=True,
        )

    assert [a.id for a in allowed] == ["personal-other"]
    mock_get_perms.assert_awaited_once_with(9)


# ---------------------------------------------------------------------------
# 显式点名委派：别名必须按「智能体身份」折叠，否定句不得反向强推
# ---------------------------------------------------------------------------


def test_explicit_single_sub_agent_alias_variants_collapse_to_one_target():
    """同一智能体的英文名 / 下划线变体 / 中文展示名命中时只能算 1 个目标。

    否则「让 chat-bi 查一下」会被误判成多目标并强推 sub_agent_batch_call，
    对同一专家重复派发（其中一路还会被同轮同问去重拦掉）。
    """
    from app.services.ai.tool_nudge_policy import _resolve_explicit_sub_agent_targets
    from app.services.ai.tools.agent_delegate_tool import (
        delegable_agent_alias_map,
        delegable_agent_name_aliases,
    )

    agent = SimpleNamespace(name="chat-bi", display_name="数智分析")
    names = delegable_agent_name_aliases([agent])
    alias_map = delegable_agent_alias_map([agent])

    assert _resolve_explicit_sub_agent_targets(
        "让 chat-bi 查一下上个月销售额", names, alias_map=alias_map
    ) == ["chat-bi"]
    assert _resolve_explicit_sub_agent_targets(
        "让数智分析(chat-bi)查一下销售额", names, alias_map=alias_map
    ) == ["chat-bi"]
    assert _resolve_explicit_sub_agent_targets(
        "让 chat_bi 查一下销售额", names, alias_map=alias_map
    ) == ["chat-bi"]
    assert _resolve_explicit_sub_agent_targets(
        "让数智分析查一下销售额", names, alias_map=alias_map
    ) == ["chat-bi"]

    # 真正的多专家点名仍要识别成 2 个目标（批量委派语义不能丢）
    other = SimpleNamespace(name="finance-expense", display_name="财务专家")
    names_two = delegable_agent_name_aliases([agent, other])
    map_two = delegable_agent_alias_map([agent, other])
    assert _resolve_explicit_sub_agent_targets(
        "分别让 chat-bi 和 finance-expense 查一下", names_two, alias_map=map_two
    ) == ["chat-bi", "finance-expense"]

    # 没有 alias_map 的旧调用方：至少按 `-`/`_` 归一身份去重，不再重复计数
    assert len(_resolve_explicit_sub_agent_targets("让 chat-bi 查一下", {"chat-bi", "chat_bi"})) == 1

    # 只传 alias_map（不传别名集合）也要能命中
    assert _resolve_explicit_sub_agent_targets("让 chat-bi 查一下", None, alias_map=alias_map) == ["chat-bi"]

    # 多目标顺序按「智能体身份的最小命中位置」还原：中文名先出现时不能被后面的英文别名顶到后面
    assert _resolve_explicit_sub_agent_targets(
        "分别让数智分析和财务专家查一下（其中数智分析就是chat-bi）",
        names_two,
        alias_map=map_two,
    ) == ["chat-bi", "finance-expense"]


def test_explicit_sub_agent_nudge_respects_negation():
    """用户喊停时不得强推委派（与 Office / 图片 nudge 的否定守卫同口径）。"""
    from app.services.ai.tool_nudge_policy import _resolve_explicit_sub_agent_targets
    from app.services.ai.tools.agent_delegate_tool import (
        delegable_agent_alias_map,
        delegable_agent_name_aliases,
    )

    agent = SimpleNamespace(name="chat-bi", display_name="数智分析")
    names = delegable_agent_name_aliases([agent])
    alias_map = delegable_agent_alias_map([agent])

    for query in (
        "不要让 chat-bi 查，你自己估算一个数就行",
        "不用调用 chat-bi，按常识解释即可",
        "别让 chat-bi 查了",
        "无需委派 chat-bi，直接回答",
        "不要交给 chat-bi，你自己算",
        "不要再调用 chat-bi 了",
        "不要重复委派 chat-bi",
        "do not call chat-bi, just answer",
        "don't delegate to chat-bi",
    ):
        assert _resolve_explicit_sub_agent_targets(query, names, alias_map=alias_map) == [], query

    # 只否定了「自己估算」，真正要求委派 → 不能误伤
    assert _resolve_explicit_sub_agent_targets(
        "不要自己估算，让 chat-bi 查一下", names, alias_map=alias_map
    ) == ["chat-bi"]
    # 否定的是「问我」而不是委派动作 → 后面的显式委派不能被一刀切掉
    assert _resolve_explicit_sub_agent_targets(
        "不要问我细节，直接让 chat-bi 查一下", names, alias_map=alias_map
    ) == ["chat-bi"]
    # 「分别」不能被当成「别」否定
    assert _resolve_explicit_sub_agent_targets(
        "分别让数智分析查一下", names, alias_map=alias_map
    ) == ["chat-bi"]


# ---------------------------------------------------------------------------
# 工具便签必须落在 System Prompt 尾部，不能打穿可缓存前缀
# ---------------------------------------------------------------------------


def test_tool_nudge_is_appended_after_stable_prefix():
    """nudge 追加到末尾：stable prefix 逐字节不变，便签位置在动态段之后。"""
    import inspect

    assembled = assemble_system_prompt(
        PromptAssemblyInput(
            agent_system_prompt="Agent prompt",
            agent_config=SimpleNamespace(tools=[]),
            engine_type="LOCAL",
            skills_injection=[],
            skills_already_loaded=True,
            skills_dir="skills",
            layout_mode="enabled",
            cache_boundary_enabled=True,
            cache_reorder_enabled=False,
        )
    )
    nudge = "【本轮工具优先】必须先调用 sub_agent_call 获取真实数据。"

    merged = AssistantAgentRunner._append_tool_nudge(assembled.full_text, nudge)

    assert merged.startswith(assembled.stable_prefix)
    assert merged == f"{assembled.full_text}\n\n{nudge}"

    # 源码层守卫：不允许再把便签拼到 system 内容最前面
    source = inspect.getsource(AssistantAgentRunner)
    assert 'f"{tool_nudge.message}\\n\\n{native_system_content}"' not in source
    assert 'f"{fallback_nudge.message}\\n\\n{native_system_content}"' not in source
    # 跨会话回忆的纠偏提示同样不能拼在稳定前缀前面
    assert 'f"{MEMORY_SEARCH_CORRECTION_MSG}\\n\\n"' not in source


# ---------------------------------------------------------------------------
# 委派执行复用本轮白名单/权限/就绪快照，不再逐路重跑三层解析
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sub_agent_call_reuses_delegable_snapshot_without_full_resolution():
    """快照命中目标时不应再跑 resolve_delegable_agent_stages（batch 每路都进来的重查询）。"""
    from app.core.context import DelegableAgentSnapshot

    target_cfg = ChatConfig(
        agent_id="agent-bi",
        agent_name="chat-bi",
        agent_display_name="数据专家",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="bi",
        tools=[],
        capabilities=["data_query"],
    )

    class FakeExecutor:
        async def execute(self, history):
            yield {"content": "快照命中，已执行"}

    ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        conversation_id="conv-snapshot-1",
        delegable_agents_snapshot=[
            DelegableAgentSnapshot(id="agent-bi", name="chat-bi", display_name="数据专家")
        ],
    )
    set_agent_context(ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    fake_store = MagicMock(save=AsyncMock(), load=AsyncMock(return_value=[]))
    try:
        with (
            patch(
                "app.services.ai.tools.agent_delegate_tool.refresh_delegation_limits_from_config",
                AsyncMock(),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_timeout_seconds",
                AsyncMock(return_value=60.0),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_result_max_chars",
                AsyncMock(return_value=8000),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AgentManagerService.get_active_agent_config",
                AsyncMock(return_value=target_cfg),
            ) as mock_get_active_config,
            patch(
                "app.services.ai.tools.agent_delegate_tool.resolve_delegable_agent_stages",
                AsyncMock(side_effect=AssertionError("快照命中时不应重新做三层解析")),
            ) as mock_stages,
            patch(
                "app.services.ai.tools.agent_delegate_tool._dispatch_sub_agent_executor",
                AsyncMock(return_value=FakeExecutor()),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.DelegationSessionStore.from_runtime",
                AsyncMock(return_value=fake_store),
            ),
        ):
            out = await sub_agent_call.func(agent_name="数据专家", query="汇总华东区销售额")
    finally:
        set_agent_context(None)

    assert "快照命中，已执行" in out
    mock_stages.assert_not_awaited()
    # 快路径只查目标生效配置；caller（用于白名单）延后到未命中分支，这里不应被查
    mock_get_active_config.assert_awaited_once()


# ---------------------------------------------------------------------------
# 委派执行深水区修复：并发审批冲突 / bound_only 隔离 / 附件与浏览器透传 / batch 协议 / 重试回滚
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_permission_request_returns_error_and_rolls_back_attempt():
    """并发第二路审批被单槽拦截时必须返回 error（不可伪装成等待授权），并退回签名与次数。"""
    import asyncio
    from app.core.context import DelegableAgentSnapshot
    from app.services.ai.tools.agent_delegate_tool import (
        PERMISSION_PENDING_SUB_AGENT_RESULT_MESSAGE,
        _consume_sub_agent_stream,
    )

    # 1. 流消费层：已有一路占用审批卡时，第二路必须以 error 终止并标出 concurrent_card_rejected
    eq = asyncio.Queue()
    stream_ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        event_queue=eq,
        delegation_pending_permissions={"subrun_other": "pending"},
    )
    out_state: dict = {}

    async def second_stream():
        yield {"type": "permission_required", "permission_request_id": "perm_2"}

    text, interrupt = await _consume_sub_agent_stream(
        second_stream(),
        main_ctx=stream_ctx,
        sub_display_name="运维专家",
        subagent_metadata={"display_name": "运维专家", "run_id": "subrun_second"},
        out_state=out_state,
    )
    assert interrupt == "error"
    assert "同一时刻只允许一张审批卡" in text
    assert out_state.get("concurrent_card_rejected") is True
    assert eq.empty()

    # 2. 端到端 sub_agent_call：返回真实拒绝文案（不冒充已弹窗等待授权），并退回签名与次数
    target_cfg = ChatConfig(
        agent_id="agent-ops",
        agent_name="ops-expert",
        agent_display_name="运维专家",
        model_name="gpt-4o",
        temperature=0.3,
        system_prompt="ops",
        tools=[],
        capabilities=["general"],
    )

    class FakePermExecutor:
        async def execute(self, history):
            yield {"type": "permission_required", "permission_request_id": "perm_2"}

    main_ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        conversation_id="conv-perm-conflict",
        delegation_pending_permissions={"subrun_other": "pending"},
        delegable_agents_snapshot=[
            DelegableAgentSnapshot(id="agent-ops", name="ops-expert", display_name="运维专家")
        ],
    )
    set_agent_context(main_ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    try:
        with (
            patch(
                "app.services.ai.tools.agent_delegate_tool.refresh_delegation_limits_from_config",
                AsyncMock(),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_timeout_seconds",
                AsyncMock(return_value=60.0),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_result_max_chars",
                AsyncMock(return_value=8000),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AgentManagerService.get_active_agent_config",
                AsyncMock(return_value=target_cfg),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._dispatch_sub_agent_executor",
                AsyncMock(return_value=FakePermExecutor()),
            ),
        ):
            out = await sub_agent_call.func(agent_name="ops-expert", query="重启测试服务")
    finally:
        set_agent_context(None)

    assert "同一时刻只允许一张审批卡" in out
    assert not out.startswith(PERMISSION_PENDING_SUB_AGENT_RESULT_MESSAGE)
    # 并发占位被拒：签名和次数均已回滚，允许稍后重委派同一任务
    assert main_ctx.delegation_call_counts == {}
    assert main_ctx.delegation_agent_call_counts == {}


@pytest.mark.asyncio
async def test_bound_only_sub_agent_isolates_dataset_ids_and_inherits_rag_params():
    """bound_only 知识库子智能体不得混入主会话 dataset_ids，并应归一化透传嵌套 rag_params。"""
    from app.core.context import DelegableAgentSnapshot, get_current_agent_context
    from app.services.ai.knowledge_utils import resolve_bound_dataset_ids

    kb_hr = "a" * 32
    kb_main_other = "b" * 32
    kb_main_selected = "c" * 32

    target_cfg = ChatConfig(
        agent_id="agent-hr-kb",
        agent_name="hr-kb",
        agent_display_name="HR制度专家",
        model_name="gpt-4o",
        temperature=0.2,
        system_prompt="hr",
        tools=[],
        capabilities=["knowledge_base"],
        engine_config={
            "scope_gate": "bound_only",
            "dataset_ids": [kb_hr],
            "rag_params": {"similarity_threshold": 0.45, "top_k": 8},
        },
    )

    observed: dict = {}

    class CapturingExecutor:
        async def execute(self, history):
            sub_ctx = get_current_agent_context()
            observed["dataset_ids"] = list(sub_ctx.dataset_ids)
            observed["knowledge_dataset_ids"] = list(sub_ctx.knowledge_dataset_ids)
            observed["current_turn_kb"] = list(sub_ctx.current_turn_knowledge_dataset_ids or [])
            observed["engine_dataset_ids"] = list((sub_ctx.engine_config or {}).get("dataset_ids") or [])
            observed["rag_params"] = dict(sub_ctx.rag_params or {})
            observed["resolved_bound"] = resolve_bound_dataset_ids()
            yield {"content": "年假规定已查到"}

    main_ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        conversation_id="conv-bound-only",
        dataset_ids=[kb_main_other, kb_main_selected],
        knowledge_dataset_ids=[kb_main_selected],
        current_turn_knowledge_dataset_ids=[kb_main_selected],
        delegable_agents_snapshot=[
            DelegableAgentSnapshot(id="agent-hr-kb", name="hr-kb", display_name="HR制度专家")
        ],
    )
    set_agent_context(main_ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    fake_store = MagicMock(save=AsyncMock(), load=AsyncMock(return_value=[]))
    try:
        with (
            patch(
                "app.services.ai.tools.agent_delegate_tool.refresh_delegation_limits_from_config",
                AsyncMock(),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_timeout_seconds",
                AsyncMock(return_value=60.0),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_result_max_chars",
                AsyncMock(return_value=8000),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AgentManagerService.get_active_agent_config",
                AsyncMock(return_value=target_cfg),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._dispatch_sub_agent_executor",
                AsyncMock(return_value=CapturingExecutor()),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.DelegationSessionStore.from_runtime",
                AsyncMock(return_value=fake_store),
            ),
        ):
            out = await sub_agent_call.func(agent_name="hr-kb", query="年假有几天")
    finally:
        set_agent_context(None)

    assert "年假规定已查到" in out
    assert observed["dataset_ids"] == [kb_hr]
    assert observed["engine_dataset_ids"] == [kb_hr]
    assert observed["knowledge_dataset_ids"] == []
    assert observed["current_turn_kb"] == []
    assert observed["resolved_bound"] == [kb_hr]
    assert observed["rag_params"]["similarity_threshold"] == 0.45
    assert observed["rag_params"]["top_k"] == 8


@pytest.mark.asyncio
async def test_sub_agent_inherits_attachments_and_batch_syncs_browser_session_id():
    """sub_ctx 应透传附件白名单与 browser_session_id，且 batch 执行的新 browser_session_id 须回写 main_ctx。"""
    import asyncio
    from app.core.context import DelegableAgentSnapshot, get_current_agent_context
    from app.services.ai.tools.agent_delegate_tool import sub_agent_batch_call

    target_cfg = ChatConfig(
        agent_id="agent-doc",
        agent_name="doc-analyst",
        agent_display_name="文档分析专家",
        model_name="gpt-4o",
        temperature=0.2,
        system_prompt="doc",
        tools=[],
        capabilities=["general"],
    )

    captured: dict = {}

    class BrowserAndDocExecutor:
        async def execute(self, history):
            sub_ctx = get_current_agent_context()
            captured["authorized_attachments"] = list(sub_ctx.authorized_attachment_paths)
            captured["current_turn_attachments"] = list(sub_ctx.current_turn_attachment_paths)
            captured["inherited_browser_sid"] = sub_ctx.browser_session_id
            yield {"type": "browser_session", "session_id": "bs_child_new"}
            yield {"content": "附件解析完成"}

    eq = asyncio.Queue()
    main_ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        conversation_id="conv-attach-batch",
        event_queue=eq,
        authorized_attachment_paths=["/uploads/report.xlsx", "/uploads/old.pdf"],
        current_turn_attachment_paths=["/uploads/report.xlsx"],
        browser_session_id="bs_parent_init",
        delegable_agents_snapshot=[
            DelegableAgentSnapshot(id="agent-doc", name="doc-analyst", display_name="文档分析专家")
        ],
    )
    set_agent_context(main_ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    fake_store = MagicMock(save=AsyncMock(), load=AsyncMock(return_value=[]))
    try:
        with (
            patch(
                "app.services.ai.tools.agent_delegate_tool.refresh_delegation_limits_from_config",
                AsyncMock(),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_timeout_seconds",
                AsyncMock(return_value=60.0),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_result_max_chars",
                AsyncMock(return_value=8000),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AgentManagerService.get_active_agent_config",
                AsyncMock(return_value=target_cfg),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._dispatch_sub_agent_executor",
                AsyncMock(return_value=BrowserAndDocExecutor()),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.DelegationSessionStore.from_runtime",
                AsyncMock(return_value=fake_store),
            ),
        ):
            raw = await sub_agent_batch_call.ainvoke(
                {"calls": [{"agent_name": "doc-analyst", "query": "解析上传的报表"}]}
            )
    finally:
        set_agent_context(None)

    assert "附件解析完成" in raw
    assert captured["authorized_attachments"] == ["/uploads/report.xlsx", "/uploads/old.pdf"]
    assert captured["current_turn_attachments"] == ["/uploads/report.xlsx"]
    assert captured["inherited_browser_sid"] == "bs_parent_init"
    # batch 子协程产出的新 browser_session_id 必须回写到真正的 main_ctx，而非留在临时副本上
    assert main_ctx.browser_session_id == "bs_child_new"


@pytest.mark.asyncio
async def test_batch_permission_required_names_target_and_uses_permission_hint():
    """批量委派中子代理停在工具授权时，单路须点名 agent_name，batch hint 须指向授权确认卡。"""
    import asyncio
    import json
    from app.core.context import DelegableAgentSnapshot
    from app.services.ai.tools.agent_delegate_tool import sub_agent_batch_call

    target_cfg = ChatConfig(
        agent_id="agent-ops",
        agent_name="ops-expert",
        agent_display_name="运维专家",
        model_name="gpt-4o",
        temperature=0.2,
        system_prompt="ops",
        tools=[],
        capabilities=["general"],
    )

    class PermPauseExecutor:
        async def execute(self, history):
            yield {"content": "已完成日志初查。"}
            yield {"type": "permission_required", "permission_request_id": "perm_batch_1"}

    main_ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        conversation_id="conv-batch-perm",
        event_queue=asyncio.Queue(),
        delegable_agents_snapshot=[
            DelegableAgentSnapshot(id="agent-ops", name="ops-expert", display_name="运维专家")
        ],
    )
    set_agent_context(main_ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    fake_store = MagicMock(save=AsyncMock(), load=AsyncMock(return_value=[]))
    try:
        with (
            patch(
                "app.services.ai.tools.agent_delegate_tool.refresh_delegation_limits_from_config",
                AsyncMock(),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_timeout_seconds",
                AsyncMock(return_value=60.0),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_result_max_chars",
                AsyncMock(return_value=8000),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AgentManagerService.get_active_agent_config",
                AsyncMock(return_value=target_cfg),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._dispatch_sub_agent_executor",
                AsyncMock(return_value=PermPauseExecutor()),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.DelegationSessionStore.from_runtime",
                AsyncMock(return_value=fake_store),
            ),
        ):
            payload = json.loads(
                await sub_agent_batch_call.ainvoke(
                    {"calls": [{"agent_name": "ops-expert", "query": "清理过期日志"}]}
                )
            )
    finally:
        set_agent_context(None)

    assert payload["waiting_user_count"] == 1
    assert "ops-expert" in payload["results"][0]["content"]
    assert "已完成日志初查。" in payload["results"][0]["content"]
    assert "授权确认卡" in payload["hint"]
    assert "提问卡" not in payload["hint"]


def test_rollback_delegation_attempt_allows_retry_while_keeping_agent_cap():
    """超时/异常回滚同问 signature 但保留每子代理总次数，既可重试一次又不突破每轮上限。"""
    from app.services.ai.tools.agent_delegate_tool import (
        _record_delegation_attempt,
        _rollback_delegation_attempt,
    )

    ctx = AgentContext(agent_id="sys-agent-chat", agent_name="main", user_id=1)
    assert _record_delegation_attempt(ctx, agent_name="chat-bi", display_name="数智分析", query="查销售额") is None
    # 模拟超时退回 signature（不退回 agent_counts）
    _rollback_delegation_attempt(ctx, agent_name="chat-bi", query="查销售额", rollback_agent_count=False)
    assert ctx.delegation_call_counts == {}
    assert ctx.delegation_agent_call_counts["chat_bi"] == 1
    # 同轮可合法重试一次相同 query
    assert _record_delegation_attempt(ctx, agent_name="chat-bi", display_name="数智分析", query="查销售额") is None
    assert ctx.delegation_agent_call_counts["chat_bi"] == 2
    # 再次退回 signature 后仍会被每子代理默认 2 次上限拦住，防死循环
    _rollback_delegation_attempt(ctx, agent_name="chat-bi", query="查销售额", rollback_agent_count=False)
    blocked = _record_delegation_attempt(ctx, agent_name="chat-bi", display_name="数智分析", query="查销售额")
    assert blocked is not None and "最多" in blocked


@pytest.mark.asyncio
async def test_ragflow_sub_agent_dispatch_receives_merged_sub_engine_config():
    """外部引擎（如 RAGExecutor）读 self.config.engine_config，dispatch 必须拿到归一化后的 sub_engine_config。"""
    from app.core.context import DelegableAgentSnapshot

    kb_main = "a" * 32
    kb_sub = "b" * 32
    original_engine_cfg = {"dataset_ids": [kb_sub], "chat_id": "rag-1"}
    target_cfg = ChatConfig(
        agent_id="agent-rag",
        agent_name="rag-expert",
        agent_display_name="知识库专家",
        model_name="gpt-4o",
        temperature=0.2,
        system_prompt="rag",
        tools=[],
        capabilities=["knowledge_base"],
        engine_type="RAGFLOW",
        engine_config=dict(original_engine_cfg),
    )

    dispatched_configs: list = []

    class FakeRagExecutor:
        async def execute(self, history):
            yield {"content": "检索完成"}

    async def fake_dispatch(cfg, *args, **kwargs):
        dispatched_configs.append(cfg)
        return FakeRagExecutor()

    main_ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=1,
        is_admin=True,
        conversation_id="conv-rag-dispatch",
        dataset_ids=[kb_main],
        delegable_agents_snapshot=[
            DelegableAgentSnapshot(id="agent-rag", name="rag-expert", display_name="知识库专家")
        ],
    )
    set_agent_context(main_ctx)
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    fake_store = MagicMock(save=AsyncMock(), load=AsyncMock(return_value=[]))
    try:
        with (
            patch(
                "app.services.ai.tools.agent_delegate_tool.refresh_delegation_limits_from_config",
                AsyncMock(),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_timeout_seconds",
                AsyncMock(return_value=60.0),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._resolve_delegation_result_max_chars",
                AsyncMock(return_value=8000),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.AgentManagerService.get_active_agent_config",
                AsyncMock(return_value=target_cfg),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool._dispatch_sub_agent_executor",
                side_effect=fake_dispatch,
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.DelegationSessionStore.from_runtime",
                AsyncMock(return_value=fake_store),
            ),
        ):
            out = await sub_agent_call.func(agent_name="rag-expert", query="查内部制度")
    finally:
        set_agent_context(None)

    assert "检索完成" in out
    assert len(dispatched_configs) == 1
    assert set(dispatched_configs[0].engine_config["dataset_ids"]) == {kb_main, kb_sub}
    # 原配置对象不得被就地污染
    assert target_cfg.engine_config["dataset_ids"] == [kb_sub]


@pytest.mark.asyncio
async def test_list_available_agents_marks_personal_agent_as_not_in_allowlist_not_not_ready():
    """未配置白名单时，用户已发布的自建智能体应标为 not_in_allowlist，不能误报 not_ready。"""
    import json
    from app.services.ai.tools.resource_catalog_tools import list_available_agents

    caller_config = SimpleNamespace(
        agent_id="sys-agent-chat",
        agent_name="main",
        tools=[],
    )
    personal_agent = SimpleNamespace(
        id="personal-1",
        name="my-bot",
        display_name="我的个人助手",
        description="自建专才",
        capabilities=["general"],
        is_system=False,
        is_enabled=True,
        created_by="alice",
    )
    ctx = AgentContext(
        agent_id="sys-agent-chat",
        agent_name="main",
        user_id=7,
        is_admin=False,
        user_dimensions={"user_name": "alice"},
    )
    fake_db_cm = MagicMock()
    fake_db_cm.__aenter__ = AsyncMock(return_value=MagicMock())
    fake_db_cm.__aexit__ = AsyncMock(return_value=False)
    set_agent_context(ctx)
    try:
        with (
            patch(
                "app.services.ai.tools.resource_catalog_tools.AsyncSessionLocal",
                return_value=fake_db_cm,
            ),
            patch(
                "app.services.ai.agent_manager.AgentManagerService.get_active_agent_config",
                AsyncMock(return_value=caller_config),
            ),
            patch(
                "app.services.ai.agent_roster.resolve_delegable_system_agents_for_user",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.ai.tools.agent_delegate_tool.resolve_accessible_agents_for_user",
                AsyncMock(return_value=[personal_agent]),
            ),
        ):
            payload = json.loads(await list_available_agents.ainvoke({}))
    finally:
        set_agent_context(None)

    assert payload["blocked_count"] == 1
    assert payload["blocked"][0]["blocked_reason"] == "not_in_allowlist"
    assert "自建智能体默认不参与全局委派" in payload["blocked"][0]["blocked_explain"]
