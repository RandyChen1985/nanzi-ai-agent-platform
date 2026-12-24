"""ChatBI / Data runner 也要消费 AgentContext.event_queue（技能启用日志等旁路事件）。"""

import pytest

from app.core.context import AgentContext, get_current_agent_context, set_agent_context
from app.schemas.agent import ChatConfig
from app.services.ai.runners.data_agent_runner import DataAgentRunner

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_data_runner_yields_event_queue_logs():
    config = ChatConfig(
        agent_id="data-agent",
        agent_name="DataAgent",
        model_name="gpt-4o",
        temperature=0.0,
        system_prompt="You are a data agent.",
        tools=[],
        capabilities=["data_query"],
    )
    set_agent_context(
        AgentContext(
            agent_id="data-agent",
            agent_name="DataAgent",
            user_id=1,
            skills_custom=False,
            skills=[],
        )
    )
    runner = DataAgentRunner(config, "trace-data-event-queue", [])
    skill_log = {
        "type": "log",
        "id": "skill_enabled_data-skill",
        "title": "已启用技能: 数据技能",
        "details": "已读取完整技能说明，本轮可直接按该技能执行。scope=global",
        "status": "success",
        "skill_scope": "global",
    }

    async def fake_execute_raw(_history):
        get_current_agent_context().event_queue.put_nowait(skill_log)
        yield {"content": "正文"}

    runner._execute_raw = fake_execute_raw
    chunks = []
    try:
        async for chunk in runner.execute([]):
            chunks.append(chunk)
    finally:
        set_agent_context(None)

    assert {"content": "正文"} in chunks
    assert skill_log in chunks
