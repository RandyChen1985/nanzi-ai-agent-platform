"""符号循环的回归：跨 SSE 分片检测，保留正常正文并防止结束时补回。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.ai.runtime.stream_repetition_detector import StreamRepetitionDetector
from app.services.ai.runtime.agentscope.event_stream import new_native_stream_state
from app.services.ai.runtime.agentscope.process_narration import (
    on_model_call_end,
    on_model_call_start,
    on_text_delta,
)


PREFIX = "识别结果：这是一个公开的示例页面。\n\n"
UNIT = "</invoke>\n}\n' \n"


@pytest.mark.parametrize("chunk_size", [1, 8, 32, 128, 10000])
@pytest.mark.parametrize("unit", [UNIT, "} ’ ", "'", "</label> "])
def test_detects_symbol_loops_independently_of_sse_chunks(chunk_size, unit):
    detector = StreamRepetitionDetector()
    text = PREFIX + unit * 296 + "这段后续文本也不应绕过拦截。"
    for start in range(0, len(text), chunk_size):
        verdict = detector.feed(text[start:start + chunk_size])
        if verdict.fused:
            break
    assert verdict.fused
    assert verdict.repeated_suffix_length > 0


@pytest.mark.parametrize("chunk_size", [1, 11, 10000])
@pytest.mark.parametrize("text", [
    "```xml\n" + UNIT * 30 + "```\n",
    "~~~text\n" + "} ’ " * 100 + "~~~\n",
    ("| 标签 | 值 |\n| --- | --- |\n| </invoke> | {} |\n") * 30,
    "这是正常正文。\n" + ("*" * 100) + "\n后面是新的说明。",
    "\n".join(f'<item id="{i}">不同内容{i}</item>' for i in range(100)),
    '[' + ','.join(['""'] * 100) + ']',
    '[' + ','.join(['{}'] * 100) + ']',
])
def test_keeps_code_tables_formatting_and_different_xml_rows(chunk_size, text):
    detector = StreamRepetitionDetector()
    for start in range(0, len(text), chunk_size):
        assert not detector.feed(text[start:start + chunk_size]).fused


def test_symbol_loop_does_not_bridge_ignored_code_blocks():
    detector = StreamRepetitionDetector()
    assert not detector.feed((UNIT * 10 + "```text\n代码\n```\n") * 3).fused


@pytest.mark.parametrize("chunk_size", [1, 32, 10000])
def test_candidate_retracts_repeated_tail_and_preserves_normal_answer(chunk_size):
    state = new_native_stream_state(candidate_answer_enabled=True)
    events = []
    text = PREFIX + '''"}'；} \n</label> \n''' + UNIT * 296
    for start in range(0, len(text), chunk_size):
        events.extend(on_text_delta(state, text[start:start + chunk_size]))
        if state.get("repetition_fused"):
            break
    assert state.get("repetition_fused")
    assert state["full_content"].strip() == PREFIX.strip()
    assert any(e["type"] == "retraction" for e in events)
    assert sum(e["type"] == "error" for e in events) == 1
    assert on_text_delta(state, UNIT * 100) == []
    on_model_call_end(state)
    assert state["full_content"].strip() == PREFIX.strip()
    on_model_call_start(state)
    assert not state["repetition_fused"]
    assert not state["repetition_detector"].is_fused


@pytest.mark.asyncio
async def test_reconciliation_never_replays_fused_agent_text():
    from app.services.ai.runners.assistant_agent_runner import AssistantAgentRunner

    runner = object.__new__(AssistantAgentRunner)
    state = new_native_stream_state(candidate_answer_enabled=True)
    on_text_delta(state, PREFIX + UNIT * 296)
    with patch(
        "app.services.ai.runners.assistant_agent_runner.extract_latest_assistant_text",
        side_effect=AssertionError("熔断后不得再回填 Agent 原文"),
    ):
        chunks = [c async for c in runner._reconcile_reply_after_stream(
            agent=SimpleNamespace(), state=state, native_model=SimpleNamespace(),
        )]
    assert chunks == []
    assert state["full_content"].strip() == PREFIX.strip()


@pytest.mark.asyncio
async def test_resumed_turn_does_not_save_polluted_agent_checkpoint():
    from app.schemas.agent import ChatConfig
    from app.services.ai.runners.assistant_agent_runner import AssistantAgentRunner

    runner = AssistantAgentRunner(
        config=ChatConfig(agent_id="test", agent_name="main", model_name="fake", system_prompt="test", temperature=0, tools=[]),
        trace_id="resume-symbol-loop-test", trace_buffer=[], user_info={"user_id": "1"}, conversation_id="test-conversation",
    )
    runner._last_turn_tool_meta = {"repetition_fused": True}
    with patch("app.services.ai.session_tool_artifact.persist_turn_artifact_candidate", new_callable=AsyncMock, return_value=None), patch(
        "app.services.ai.runners.assistant_agent_runner.agent_state_store.save", new_callable=AsyncMock,
    ) as save:
        chunks = [c async for c in runner._finalize_resume_turn_artifacts_and_state(
            agent=SimpleNamespace(state="polluted"), tools=[], native_model=SimpleNamespace(model="fake"), agent_name="main", interrupted=False,
        )]
    assert chunks == []
    save.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stop_on_error", [False, True])
async def test_assistant_closes_source_before_error_and_never_consumes_later_events(stop_on_error):
    from app.schemas.agent import ChatConfig
    from app.services.ai.runners.assistant_agent_runner import AssistantAgentRunner

    runner = AssistantAgentRunner(
        config=ChatConfig(agent_id="sys-agent-chat", agent_name="main", model_name="fake", system_prompt="test", temperature=0, tools=[]),
        trace_id="symbol-loop-test", trace_buffer=[], user_info={"user_id": "1"},
    )
    closed = False
    consumed_after_loop = False

    async def events():
        nonlocal closed, consumed_after_loop
        try:
            yield SimpleNamespace(type="TEXT_BLOCK_DELTA", delta=PREFIX)
            for _ in range(296):
                yield SimpleNamespace(type="TEXT_BLOCK_DELTA", delta=UNIT)
            consumed_after_loop = True
            yield SimpleNamespace(type="MODEL_CALL_END")
        finally:
            closed = True

    state = new_native_stream_state(candidate_answer_enabled=True)
    stream = runner._stream_agentscope_native_events(
        event_stream=events(), agent=None, tools=[], native_model=SimpleNamespace(model="fake"), state=state,
    )
    chunks = []
    with patch("app.services.config_service.ConfigService.get", new_callable=AsyncMock, return_value="local"), patch(
        "app.services.ai.runtime.agentscope.workspace.resolve_sandbox_logical_root", new_callable=AsyncMock, return_value="/workspace",
    ):
        try:
            async for chunk in stream:
                chunks.append(chunk)
                if chunk.get("type") == "error":
                    assert closed
                    if stop_on_error:
                        break
        finally:
            await stream.aclose()
    assert closed
    assert not consumed_after_loop
    assert state["full_content"].strip() == PREFIX.strip()
    assert sum(c.get("type") == "error" for c in chunks) == 1
    assert all(UNIT not in str(s.tool_output) for s in runner.trace_buffer)


@pytest.mark.asyncio
async def test_chatbi_stops_symbol_loop_without_final_guard_or_replay():
    from app.services.ai.runners.chatbi.react_stream import stream_agentscope_events
    from app.services.ai.runners.chatbi.run_state import DataRunState

    class Runner:
        _execution_backend = None
        config = SimpleNamespace(agent_version="v1")

        def _build_stream_state(self, state, stream_meta):
            return {}

        def _runtime_agent_name(self):
            return "DataAgent"

        def _has_sql_plan(self, text):
            return False

        def _emit_final_guard(self, state):
            raise AssertionError("熔断后不能再次生成回答")

    closed = False

    async def events():
        nonlocal closed
        try:
            yield SimpleNamespace(type="TEXT_BLOCK_DELTA", delta=PREFIX + UNIT * 296)
            raise AssertionError("熔断后不能继续消费上游事件")
        finally:
            closed = True

    state = DataRunState(requires_fresh_data=False)
    chunks = [c async for c in stream_agentscope_events(
        Runner(), event_stream=events(), tools=[], native_model=SimpleNamespace(model="fake"), state=state,
    )]
    assert closed
    assert state.repetition_fused
    assert state.full_content.strip() == PREFIX.strip()
    assert [c["type"] for c in chunks] == ["retraction", "error"]


@pytest.mark.asyncio
async def test_real_agentscope_sdk_stops_reading_provider_stream():
    """真实 SDK + 本地假 HTTP 流，不调用外部模型，也不连接数据库。"""
    import asyncio
    import json
    import httpx
    from openai import AsyncOpenAI
    from agentscope.agent import Agent
    from agentscope.message import Msg, TextBlock
    from app.schemas.agent import ChatConfig
    from app.services.ai.runners.assistant_agent_runner import AssistantAgentRunner
    from app.services.ai.runtime.agentscope.models import AgentScopeModelConfig, create_openai_chat_model

    class Wire(httpx.AsyncByteStream):
        consumed = 0
        closed = False

        async def __aiter__(self):
            for text in [PREFIX, *([UNIT] * 296)]:
                self.consumed += 1
                data = {"id": "fake-response", "object": "chat.completion.chunk", "created": 0,
                        "model": "fake", "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}
                yield ("data: " + json.dumps(data) + "\n\n").encode()
            yield b"data: [DONE]\n\n"

        async def aclose(self):
            self.closed = True

    wire = Wire()
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire),
    )) as http:
        model = create_openai_chat_model(AgentScopeModelConfig(api_key="fake", base_url="https://fake.invalid/v1", model="fake"))
        await model.client.close()
        model.client = AsyncOpenAI(api_key="fake", base_url="https://fake.invalid/v1", http_client=http)
        agent = Agent(name="main", system_prompt="测试", model=model)
        runner = AssistantAgentRunner(
            config=ChatConfig(agent_id="test", agent_name="main", model_name="fake", system_prompt="test", temperature=0, tools=[]),
            trace_id="sdk-symbol-loop-test", trace_buffer=[], user_info={"user_id": "1"},
        )
        state = new_native_stream_state(candidate_answer_enabled=True)
        with patch("app.services.config_service.ConfigService.get", new_callable=AsyncMock, return_value="local"), patch(
            "app.services.ai.runtime.agentscope.workspace.resolve_sandbox_logical_root", new_callable=AsyncMock, return_value="/workspace",
        ), patch.object(runner, "_emit_first_model_call_wait", new_callable=AsyncMock):
            chunks = [c async for c in runner._stream_agentscope_native_events(
                event_stream=agent.reply_stream(Msg(name="user", role="user", content=[TextBlock(text="测试")])),
                agent=agent, tools=[], native_model=model, state=state,
            )]
        for _ in range(20):
            await asyncio.sleep(0)
        assert wire.consumed < 50
        assert wire.closed
        assert state["full_content"].strip() == PREFIX.strip()
        assert sum(c.get("type") == "error" for c in chunks) == 1
