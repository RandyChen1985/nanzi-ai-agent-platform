"""resume 流也要把 ctx.event_queue 的旁路事件并回主输出。"""

import asyncio
from types import SimpleNamespace

import pytest

from app.core.context import AgentContext, get_current_agent_context, set_agent_context
from app.schemas.agent import ChatConfig
from app.services.ai.runners.assistant_agent_runner import AssistantAgentRunner
from app.services.ai.runners.chatbi import resume_stream as chatbi_resume_stream
from app.services.ai.runners.data_agent_runner import DataAgentRunner

pytestmark = pytest.mark.no_infrastructure


def _config() -> ChatConfig:
    return ChatConfig(
        agent_id="resume-agent",
        agent_name="ResumeAgent",
        model_name="test-model",
        temperature=0.0,
        system_prompt="Base prompt",
        tools=[],
    )


def _new_ctx() -> AgentContext:
    return AgentContext(
        agent_id="resume-agent",
        agent_name="ResumeAgent",
        user_id=1,
        event_queue=asyncio.Queue(),
    )


def _skill_log() -> dict:
    return {
        "type": "log",
        "id": "skill_enabled_demo",
        "title": "已启用技能: Demo",
        "status": "success",
    }


@pytest.mark.asyncio
async def test_assistant_resume_stream_merges_event_queue(monkeypatch):
    original_queue = asyncio.Queue()
    ctx = _new_ctx()
    ctx.event_queue = original_queue
    set_agent_context(ctx)
    skill_log = _skill_log()

    async def fake_resume(self, *, pending, resume_event, external_execution_results=None):
        current = get_current_agent_context()
        assert current is not None and current.event_queue is not None
        current.event_queue.put_nowait(skill_log)
        yield {"content": "恢复完成"}

    monkeypatch.setattr(
        AssistantAgentRunner, "_resume_agentscope_native_stream", fake_resume
    )
    runner = AssistantAgentRunner(_config(), "trace-resume", [])
    try:
        chunks = [
            chunk
            async for chunk in runner.resume_agentscope_external_execution(
                SimpleNamespace(reply_id="reply-1"), execution_results=[]
            )
        ]
    finally:
        set_agent_context(None)

    assert skill_log in chunks
    assert ctx.event_queue is original_queue


@pytest.mark.asyncio
async def test_data_resume_stream_merges_event_queue(monkeypatch):
    original_queue = asyncio.Queue()
    ctx = _new_ctx()
    ctx.event_queue = original_queue
    set_agent_context(ctx)
    skill_log = _skill_log()

    async def fake_resume(runner, pending, *, execution_results):
        current = get_current_agent_context()
        assert current is not None and current.event_queue is not None
        current.event_queue.put_nowait(skill_log)
        yield {"content": "恢复完成"}

    monkeypatch.setattr(
        chatbi_resume_stream, "resume_agentscope_external_execution", fake_resume
    )
    runner = DataAgentRunner(_config(), "trace-resume", [])
    try:
        chunks = [
            chunk
            async for chunk in runner.resume_agentscope_external_execution(
                SimpleNamespace(reply_id="reply-1"), execution_results=[]
            )
        ]
    finally:
        set_agent_context(None)

    assert skill_log in chunks
    assert ctx.event_queue is original_queue
