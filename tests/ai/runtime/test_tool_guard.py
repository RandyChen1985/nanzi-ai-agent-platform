"""未注册工具调用（ghost tool）拦截说明的回归测试。"""

from types import SimpleNamespace

import pytest

from app.services.ai.runtime.agentscope.tool_guard import (
    describe_unregistered_tool_call,
)

MCP_PLATFORM_TOOL_NAME = "mcp-public-admin-ivsom-mcp-server:mcp_query_abnormal_list"
MCP_MODEL_TOOL_NAME = "mcp_mcp-public-admin-ivsom-mcp-server_mcp_query_abnor_c243c57fdb"


def _mcp_spec() -> SimpleNamespace:
    return SimpleNamespace(name=MCP_MODEL_TOOL_NAME, display_name=MCP_PLATFORM_TOOL_NAME)


def test_unregistered_tool_call_explains_mcp_alias_mismatch():
    described = describe_unregistered_tool_call(MCP_PLATFORM_TOOL_NAME, [_mcp_spec()])

    assert described["title"] == f"⚠️ 工具调用已拦截: {MCP_PLATFORM_TOOL_NAME}"
    assert "内部标识" in described["details"]
    assert MCP_MODEL_TOOL_NAME in described["details"]
    assert "模型已收到错误反馈" in described["details"]


def test_unregistered_tool_call_keeps_generic_message_for_unknown_name():
    described = describe_unregistered_tool_call("made_up_tool", [_mcp_spec()])

    assert described["title"] == "⚠️ 工具调用已拦截: made_up_tool"
    assert "未在本轮注册" in described["details"]
    assert "未在本智能体注册" not in described["details"]


def test_unregistered_tool_call_tolerates_specs_without_display_name():
    described = describe_unregistered_tool_call("Bash", [SimpleNamespace(name="Read")])

    assert "未在本轮注册" in described["details"]


def test_unregistered_tool_call_reports_effective_version_and_registered_count():
    """排障要能一眼看出「对话实际用的是哪个版本」。

    配置页保存的是草稿，只有发布后的版本才在对话中生效。旧文案只说
    "可能未发布"，却不给出当前生效的版本，用户只能靠猜。
    """
    described = describe_unregistered_tool_call(
        "made_up_tool",
        [_mcp_spec(), SimpleNamespace(name="Read")],
        agent_version="v3",
    )

    assert "未在本轮注册" in described["details"]
    assert "本轮生效配置 v3" in described["details"]
    assert "共注册 2 个工具" in described["details"]


def test_unregistered_tool_call_without_version_still_reports_count():
    described = describe_unregistered_tool_call(
        "made_up_tool",
        [SimpleNamespace(name="Read")],
    )

    assert "共注册 1 个工具" in described["details"]
    assert "本轮生效配置" not in described["details"]


@pytest.mark.asyncio
async def test_event_stream_ghost_tool_card_carries_effective_version():
    """事件流拦截卡片要带上本轮生效版本，用户才能对照配置页里未发布的草稿。"""
    from app.services.ai.runtime.agentscope.event_stream import (
        map_standard_agentscope_event,
        new_native_stream_state,
    )

    state = new_native_stream_state()
    event = SimpleNamespace(
        type="TOOL_CALL_START",
        tool_call_id="t1",
        tool_call_name="search_knowledge_base",
    )

    chunks = [
        chunk
        async for chunk in map_standard_agentscope_event(
            event,
            state=state,
            tools=[SimpleNamespace(name="Read")],
            agent_version="v3",
        )
    ]

    error_chunks = [
        chunk
        for chunk in chunks
        if chunk.get("status") == "error" and chunk.get("category") == "tool"
    ]
    assert len(error_chunks) == 1
    assert error_chunks[0]["title"] == "⚠️ 工具调用已拦截: search_knowledge_base"
    assert "本轮生效配置 v3" in error_chunks[0]["details"]
    assert "共注册 1 个工具" in error_chunks[0]["details"]


# ---------------------------------------------------------------------------
# 工具名缺失（框架占位符 ``unknown``）不应被当成「模型幻觉了不存在的工具」
# ---------------------------------------------------------------------------
#
# 背景：AgentScope 在流式 tool call 的首个 delta 缺 ``function.name`` 时，用字面量
# ``"unknown"`` 建 ToolCallBlock，且后续 delta 补上的 name 不会回写已建的 block
# （见 agentscope/model/_openai_chat/_model.py 的 ``delta_name or "unknown"``）。
# 于是白名单把占位符当成了「模型调用了未注册工具」，排障日志与拦截卡片都在误导：
# 真实原因是**上游这次 tool call 没给工具名**，不是模型幻觉。


def test_placeholder_tool_name_detects_only_the_framework_sentinel():
    from app.services.ai.runtime.agentscope.tool_guard import is_placeholder_tool_name

    for name in ("unknown", "UNKNOWN", " unknown ", "Unknown"):
        assert is_placeholder_tool_name(name) is True, name
    for name in ("Bash", "unknown_tool", "", None):
        assert is_placeholder_tool_name(name) is False, name


def test_missing_tool_name_card_points_at_missing_name_not_hallucination():
    """卡片要说明「没给工具名」，不能再说「未在本轮注册」。"""
    from app.services.ai.runtime.agentscope.tool_guard import describe_missing_tool_name

    described = describe_missing_tool_name(
        "unknown",
        [SimpleNamespace(name="Read"), SimpleNamespace(name="Bash")],
        tool_call_id="chatcmpl-tool-bb72d69d77d97214",
        agent_version="v3",
    )

    assert "工具名缺失" in described["title"]
    assert "function.name" in described["details"]
    assert "chatcmpl-tool-bb72d69d77d97214" in described["details"]
    assert "本轮生效配置 v3" in described["details"]
    assert "共注册 2 个工具" in described["details"]
    # 关键反向断言：不能再把用户/模型引向「注册名单」方向
    assert "未在本轮注册" not in described["details"]


@pytest.mark.asyncio
async def test_event_stream_reports_missing_tool_name_for_placeholder():
    """事件流遇到占位符应走「工具名缺失」分支，而不是「未注册工具」分支。"""
    from app.services.ai.runtime.agentscope.event_stream import (
        map_standard_agentscope_event,
        new_native_stream_state,
    )

    state = new_native_stream_state()
    event = SimpleNamespace(
        type="TOOL_CALL_START",
        tool_call_id="chatcmpl-tool-123",
        tool_call_name="unknown",
    )

    chunks = [
        chunk
        async for chunk in map_standard_agentscope_event(
            event,
            state=state,
            tools=[SimpleNamespace(name="Read")],
            agent_version="v3",
        )
    ]

    error_chunks = [
        chunk
        for chunk in chunks
        if chunk.get("status") == "error" and chunk.get("category") == "tool"
    ]
    assert len(error_chunks) == 1
    assert "工具名缺失" in error_chunks[0]["title"]
    assert "未在本轮注册" not in error_chunks[0]["details"]
    # 仍需按 ghost 处理，避免后续把空名工具的脏 observation 当成真实结果
    assert "chatcmpl-tool-123" in state.get("ghost_tool_ids", set())


def test_describe_ghost_tool_call_dispatches_placeholder_and_unregistered():
    """统一入口必须按占位符与未注册工具分流，防止 START/END 两处口径分叉。"""
    from app.services.ai.runtime.agentscope.tool_guard import describe_ghost_tool_call

    tools = [SimpleNamespace(name="Read")]

    missing = describe_ghost_tool_call(
        "unknown",
        tools,
        tool_call_id="chatcmpl-tool-123",
        agent_version="v3",
    )
    assert "工具名缺失" in missing["title"]
    assert "未在本轮注册" not in missing["details"]
    assert "chatcmpl-tool-123" in missing["details"]

    blank = describe_ghost_tool_call(
        "",
        tools,
        tool_call_id="chatcmpl-tool-empty",
        agent_version="v3",
    )
    assert "工具名缺失" in blank["title"]
    assert "占位符 ``" not in blank["details"]

    unregistered = describe_ghost_tool_call(
        "made_up_tool",
        tools,
        tool_call_id="chatcmpl-tool-456",
        agent_version="v3",
    )
    assert unregistered["title"] == "⚠️ 工具调用已拦截: made_up_tool"
    assert "未在本轮注册" in unregistered["details"]


def test_assistant_runner_ghost_result_does_not_overwrite_placeholder_copy():
    """防回归：assistant_agent_runner 的 on_tool_result_end 必须走统一入口 describe_ghost_tool_call，
    否则 TOOL_RESULT_END 会用同 id 把「工具名缺失」卡片覆盖回「未在本轮注册」。
    """
    from pathlib import Path

    runner_source = (
        Path(__file__).resolve().parents[3]
        / "app/services/ai/runners/assistant_agent_runner.py"
    ).read_text(encoding="utf-8")

    assert "describe_ghost_tool_call" in runner_source
    assert "describe_unregistered_tool_call" not in runner_source
