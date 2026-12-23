"""多智能体并行编排：secondary 智能体绕过 AssembleStep，也要有可用技能目录。"""

from unittest.mock import MagicMock, patch

import pytest

from app.schemas.agent import ChatConfig
from app.services.ai.agent_service import AgentService
from app.services.ai.skills import catalog as catalog_module
from app.services.ai.turn_decision import TurnDecision

pytestmark = pytest.mark.no_infrastructure

TURN_DECISION = TurnDecision(
    route_status="resolved",
    turn_kind="general",
    source="general",
    capability="answer",
    provenance="router",
)


class _Executor:
    step_counter = 0

    async def execute(self, _messages):
        yield {"type": "log", "title": "ok", "status": "success"}
        yield {"content": "完成"}


@pytest.mark.asyncio
async def test_secondary_agent_gets_skill_catalog_before_dispatch(monkeypatch):
    primary = ChatConfig(
        agent_id="primary",
        agent_name="PrimaryAgent",
        system_prompt="P\n\n" + catalog_module.CATALOG_HEADER + "\n- 主智能体已有目录",
        tools=[],
        capabilities=[],
        model_name="test-model",
        temperature=0.0,
        engine_config={"dataset_ids": ["11111111111111111111111111111111"]},
    )
    secondary = ChatConfig(
        agent_id="secondary",
        agent_name="SecondaryAgent",
        system_prompt="S",
        tools=[],
        capabilities=[],
        model_name="test-model",
        temperature=0.0,
    )
    captured = {}

    async def fake_dispatch(config, *args, **kwargs):
        captured[config.agent_id] = config.system_prompt
        return _Executor()

    async def fake_catalog(user_info, agent_config):
        assert agent_config.agent_id == "secondary"
        return catalog_module.CATALOG_HEADER + "\n- 多智能体目录（skill_id: multi-skill，personal）"

    async def fake_synthesis(*args, **kwargs):
        yield {"content": "ok"}

    monkeypatch.setattr("app.services.ai.dispatcher.AgentDispatcher.dispatch", fake_dispatch)
    monkeypatch.setattr("app.services.ai.skills.catalog.build_skill_catalog_block", fake_catalog)

    service = AgentService()
    with (
        patch(
            "app.services.ai.agent_manager.AgentManagerService.get_active_agent_config",
            return_value=secondary,
        ),
        patch.object(
            AgentService,
            "_synthesize_multi_agent_results",
            MagicMock(side_effect=fake_synthesis),
        ),
    ):
        async for _chunk in service._execute_multi_agent(
            primary,
            ["secondary-id"],
            "hello",
            [],
            "trace-catalog",
            [],
            {},
            None,
            None,
            None,
            None,
            TURN_DECISION,
        ):
            pass

    assert captured["primary"].count("[Available Skills Catalog]") == 1
    assert captured["primary"].endswith("主智能体已有目录")
    assert "[Available Skills Catalog]" in captured["secondary"]
    assert "multi-skill" in captured["secondary"]


@pytest.mark.asyncio
async def test_parallel_agents_get_isolated_skill_context(monkeypatch):
    """并发 task 的 AgentContext 不能共享：各自 skills 白名单 / agent_id 必须独立。"""
    from app.core.context import AgentContext, set_agent_context

    primary = ChatConfig(
        agent_id="primary",
        agent_name="PrimaryAgent",
        system_prompt="P\n\n" + catalog_module.CATALOG_HEADER + "\n- 主智能体已有目录",
        tools=[],
        capabilities=[],
        model_name="test-model",
        temperature=0.0,
        engine_config={"dataset_ids": ["11111111111111111111111111111111"]},
    )
    secondary = ChatConfig(
        agent_id="secondary",
        agent_name="SecondaryAgent",
        system_prompt="S",
        tools=[],
        capabilities=[],
        model_name="test-model",
        temperature=0.0,
        agent_version="secondary-v2",
        engine_config={"dataset_ids": ["22222222222222222222222222222222"], "scope_gate": "bound_only"},
        skills_custom=True,
        skills=["child-only-skill"],
    )
    observed = {}

    class ContextCapturingExecutor:
        step_counter = 0

        def __init__(self, config):
            self.config = config

        async def execute(self, _messages):
            from app.core.context import get_current_agent_context

            observed[self.config.agent_id] = get_current_agent_context()
            yield {"content": "done"}

    async def fake_dispatch(config, *args, **kwargs):
        return ContextCapturingExecutor(config)

    async def fake_catalog(user_info, agent_config):
        return catalog_module.CATALOG_HEADER + "\n- 多智能体目录（skill_id: multi-skill，personal）"

    async def fake_synthesis(*args, **kwargs):
        yield {"content": "ok"}

    monkeypatch.setattr("app.services.ai.dispatcher.AgentDispatcher.dispatch", fake_dispatch)
    monkeypatch.setattr("app.services.ai.skills.catalog.build_skill_catalog_block", fake_catalog)
    base_ctx = AgentContext(
        agent_id="primary",
        agent_name="PrimaryAgent",
        user_id=1,
        agent_version="primary-v1",
        dataset_ids=["11111111111111111111111111111111"],
        agent_dataset_ids=["11111111111111111111111111111111"],
        engine_config={"dataset_ids": ["11111111111111111111111111111111"]},
        skills_custom=False,
        skills=[],
    )
    base_ctx._recorded_skill_activations = {"primary-preloaded"}
    base_ctx._skill_enabled_logged_ids = {"primary-preloaded"}
    set_agent_context(base_ctx)
    try:
        service = AgentService()
        with (
            patch(
                "app.services.ai.agent_manager.AgentManagerService.get_active_agent_config",
                return_value=secondary,
            ),
            patch.object(
                AgentService,
                "_synthesize_multi_agent_results",
                MagicMock(side_effect=fake_synthesis),
            ),
        ):
            async for _chunk in service._execute_multi_agent(
                primary,
                ["secondary-id"],
                "hello",
                [],
                "trace-context-isolation",
                [],
                {},
                None,
                None,
                None,
                None,
                TURN_DECISION,
            ):
                pass
    finally:
        set_agent_context(None)

    primary_ctx = observed["primary"]
    secondary_ctx = observed["secondary"]
    assert primary_ctx is not base_ctx
    assert secondary_ctx is not base_ctx
    assert primary_ctx is not secondary_ctx
    assert primary_ctx.agent_id == "primary"
    assert secondary_ctx.agent_id == "secondary"
    assert primary_ctx.skills_custom is False
    assert secondary_ctx.skills_custom is True
    assert secondary_ctx.skills == ["child-only-skill"]
    assert secondary_ctx.event_queue is None
    assert secondary_ctx.agent_version == "secondary-v2"
    assert secondary_ctx.engine_config.get("scope_gate") == "bound_only"
    assert secondary_ctx.agent_dataset_ids == ["22222222222222222222222222222222"]
    assert secondary_ctx.dataset_ids == ["22222222222222222222222222222222"]
    assert secondary_ctx.knowledge_dataset_ids == []
    assert primary_ctx.agent_version == "primary-v1"
    # primary 的已记录集合要原样保留，否则重读已预载技能会重复记账。
    assert getattr(primary_ctx, "_recorded_skill_activations", set()) == {
        "primary-preloaded"
    }
    assert getattr(primary_ctx, "_skill_enabled_logged_ids", set()) == {
        "primary-preloaded"
    }
    # secondary 不能继承 primary 的集合，否则会漏记自己的激活。
    assert getattr(secondary_ctx, "_recorded_skill_activations", set()) == set()
    assert getattr(secondary_ctx, "_skill_enabled_logged_ids", set()) == set()
