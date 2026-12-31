"""生成中切换审批模式：运行时覆盖存储、有效模式解析与工具判定。"""

import pytest
from agentscope.permission import PermissionBehavior, PermissionDecision

from app.services.ai.runtime.agentscope.runtime_approval_mode import (
    is_approval_mode_widening,
    normalize_runtime_approval_mode,
    resolve_runtime_approval_mode,
    runtime_approval_modes,
)
from app.services.ai.runtime.agentscope.tools import (
    AgentScopeNativeApprovalTool,
    AgentScopeRuntimeTool,
    RuntimeToolSpec,
)


pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _clear_runtime_modes(monkeypatch):
    async def _no_redis():
        return None

    monkeypatch.setattr("app.core.redis.get_redis", _no_redis)
    runtime_approval_modes.clear_all()
    yield
    runtime_approval_modes.clear_all()


def _runtime_tool(*, name="write_tool", scope="ask", approval_mode="ask"):
    return AgentScopeRuntimeTool(
        RuntimeToolSpec(
            name=name,
            description="runtime approval mode switch test",
            parameters_schema={"type": "object", "properties": {}},
            source_type="static",
            callable=lambda: "ok",
            permission_scope=scope,
        ),
        approval_mode=approval_mode,
        user_id="101",
        conversation_id="c1",
    )


class _NativeAskTool:
    name = "NativeWrite"
    description = "fake native ask tool"
    input_schema = {"type": "object", "properties": {}}
    is_read_only = False

    def check_permissions(self, tool_input, context):
        return PermissionDecision(
            behavior=PermissionBehavior.ASK,
            message="native safety ask",
            decision_reason="native_safety_ask",
            bypass_immune=True,
        )


def test_normalize_runtime_approval_mode_accepts_known_values():
    assert normalize_runtime_approval_mode("allow") == "allow"
    assert normalize_runtime_approval_mode(" ASK ") == "ask"
    assert normalize_runtime_approval_mode("unattended") == "unattended"
    assert normalize_runtime_approval_mode("deny") == "deny"


def test_normalize_runtime_approval_mode_rejects_unknown_values():
    assert normalize_runtime_approval_mode("bogus") is None
    assert normalize_runtime_approval_mode(None) is None
    assert normalize_runtime_approval_mode("") is None
    assert normalize_runtime_approval_mode(1) is None


def test_is_approval_mode_widening_orders_modes():
    assert is_approval_mode_widening("ask", "allow") is True
    assert is_approval_mode_widening("ask", "unattended") is True
    assert is_approval_mode_widening("allow", "unattended") is True
    assert is_approval_mode_widening("deny", "ask") is True
    # 相同或收严都不算放宽
    assert is_approval_mode_widening("allow", "allow") is False
    assert is_approval_mode_widening("allow", "ask") is False
    assert is_approval_mode_widening("unattended", "allow") is False
    assert is_approval_mode_widening("ask", "deny") is False
    # 非法值一律不放宽
    assert is_approval_mode_widening("ask", "bogus") is False
    assert is_approval_mode_widening("bogus", "allow") is False


@pytest.mark.asyncio
async def test_runtime_approval_mode_store_set_get_clear():
    assert await runtime_approval_modes.get("101", "c1") is None

    assert await runtime_approval_modes.set("101", "c1", "allow") is True
    assert await runtime_approval_modes.get("101", "c1") == "allow"

    assert await runtime_approval_modes.set("101", "c1", "unattended") is True
    assert await runtime_approval_modes.get("101", "c1") == "unattended"

    await runtime_approval_modes.clear("101", "c1")
    assert await runtime_approval_modes.get("101", "c1") is None


@pytest.mark.asyncio
async def test_runtime_approval_mode_store_rejects_invalid_write():
    assert await runtime_approval_modes.set("101", "c1", "bogus") is False
    assert await runtime_approval_modes.get("101", "c1") is None


@pytest.mark.asyncio
async def test_runtime_approval_mode_store_isolates_users_and_conversations():
    await runtime_approval_modes.set("101", "c1", "allow")
    await runtime_approval_modes.set("101", "c2", "unattended")
    await runtime_approval_modes.set("102", "c1", "allow")

    assert await runtime_approval_modes.get("101", "c1") == "allow"
    assert await runtime_approval_modes.get("101", "c2") == "unattended"
    assert await runtime_approval_modes.get("102", "c1") == "allow"
    assert await runtime_approval_modes.get("103", "c1") is None


@pytest.mark.asyncio
async def test_runtime_approval_mode_store_fails_closed_without_identity():
    assert await runtime_approval_modes.set(None, "c1", "allow") is False
    assert await runtime_approval_modes.set("101", "", "allow") is False
    assert await runtime_approval_modes.get(None, "c1") is None


@pytest.mark.asyncio
async def test_resolve_runtime_approval_mode_prefers_override_then_default():
    assert await resolve_runtime_approval_mode("ask", "101", "c1") == "ask"

    await runtime_approval_modes.set("101", "c1", "allow")
    assert await resolve_runtime_approval_mode("ask", "101", "c1") == "allow"


@pytest.mark.asyncio
async def test_resolve_runtime_approval_mode_falls_back_to_parent_conversation():
    await runtime_approval_modes.set("101", "parent-c", "unattended")

    resolved = await resolve_runtime_approval_mode(
        "ask", "101", "child-c", parent_conversation_id="parent-c"
    )
    assert resolved == "unattended"


@pytest.mark.asyncio
async def test_resolve_runtime_approval_mode_prefers_own_conversation_over_parent():
    await runtime_approval_modes.set("101", "parent-c", "unattended")
    await runtime_approval_modes.set("101", "child-c", "allow")

    resolved = await resolve_runtime_approval_mode(
        "ask", "101", "child-c", parent_conversation_id="parent-c"
    )
    assert resolved == "allow"


@pytest.mark.asyncio
async def test_runtime_tool_uses_runtime_override_for_allow():
    await runtime_approval_modes.set("101", "c1", "allow")
    decision = await _runtime_tool(approval_mode="ask").check_permissions({}, None)
    assert decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_runtime_tool_runtime_override_can_deny():
    await runtime_approval_modes.set("101", "c1", "deny")
    decision = await _runtime_tool(approval_mode="allow").check_permissions({}, None)
    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_runtime_tool_generic_ask_records_auto_confirm_modes():
    tool = _runtime_tool(approval_mode="ask")
    decision = await tool.check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.ASK
    assert tool.auto_confirm_modes == ["allow", "unattended"]


@pytest.mark.asyncio
async def test_runtime_tool_deletion_ask_only_auto_confirms_under_unattended():
    tool = _runtime_tool(name="Bash", approval_mode="ask")
    decision = await tool.check_permissions({"command": "rm -rf ./tmp"}, None)

    assert decision.behavior == PermissionBehavior.ASK
    assert tool.auto_confirm_modes == ["unattended"]


@pytest.mark.asyncio
async def test_runtime_tool_unanalyzable_deletion_never_auto_confirms():
    tool = _runtime_tool(name="Bash", approval_mode="ask")
    decision = await tool.check_permissions(
        {"command": "rm -rf $TARGET_DIR"}, None
    )

    assert decision.behavior == PermissionBehavior.ASK
    assert tool.auto_confirm_modes == []


@pytest.mark.asyncio
async def test_runtime_tool_unanalyzable_deletion_still_denied_under_unattended():
    await runtime_approval_modes.set("101", "c1", "unattended")
    decision = await _runtime_tool(name="Bash", approval_mode="ask").check_permissions(
        {"command": "rm -rf $TARGET_DIR"}, None
    )

    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_native_tool_uses_runtime_override_and_records_auto_modes():
    await runtime_approval_modes.set("101", "c1", "allow")
    tool = AgentScopeNativeApprovalTool(
        _NativeAskTool(),
        approval_mode="ask",
        user_id="101",
        conversation_id="c1",
    )
    decision = await tool.check_permissions({}, None)
    assert decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_native_tool_generic_ask_records_auto_confirm_modes():
    tool = AgentScopeNativeApprovalTool(
        _NativeAskTool(),
        approval_mode="ask",
        user_id="101",
        conversation_id="c1",
    )
    decision = await tool.check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.ASK
    assert tool.auto_confirm_modes == ["allow", "unattended"]


def test_event_stream_pending_auto_confirm_modes_reads_tool_instance():
    from app.services.ai.runtime.agentscope.event_stream import (
        _pending_auto_confirm_modes,
    )

    class _Tool:
        name = "write_tool"
        auto_confirm_modes = ["allow", "unattended"]

    assert _pending_auto_confirm_modes("write_tool", [_Tool()], None) == [
        "allow",
        "unattended",
    ]
    # 查不到工具定义时保守地不给任何自动确认模式
    assert _pending_auto_confirm_modes("other_tool", [_Tool()], None) == []
    # 工具尚未做过权限判定时也不自动确认
    class _Unmarked:
        name = "native_tool"

    assert _pending_auto_confirm_modes("native_tool", [_Unmarked()], None) == []


@pytest.mark.asyncio
async def test_ask_metadata_reaches_event_stream_via_agent_context():
    """事件流只拿得到 RuntimeToolSpec，必须能从 AgentContext 读回 ASK 的可自动确认模式。"""
    from types import SimpleNamespace

    from app.core.context import AgentContext, get_current_agent_context, set_agent_context
    from app.services.ai.runtime.agentscope.event_stream import (
        _pending_auto_confirm_modes,
    )

    set_agent_context(AgentContext(agent_id="a1", agent_name="test-agent"))
    try:
        tool = _runtime_tool(approval_mode="ask")
        decision = await tool.check_permissions({}, None)
        assert decision.behavior == PermissionBehavior.ASK

        spec_like = SimpleNamespace(name="write_tool")
        assert _pending_auto_confirm_modes("write_tool", [spec_like], None) == [
            "allow",
            "unattended",
        ]

        # 后续判为 ALLOW 时，旧 ASK 元数据必须清掉，不能被别的事件误读
        await runtime_approval_modes.set("101", "c1", "allow")
        allow_decision = await tool.check_permissions({}, None)
        assert allow_decision.behavior == PermissionBehavior.ALLOW
        bucket = getattr(get_current_agent_context(), "_pending_auto_confirm_modes", {})
        assert "write_tool" not in bucket
        assert _pending_auto_confirm_modes("write_tool", [spec_like], None) == []
    finally:
        set_agent_context(None)


class _NativePassthroughTool:
    name = "NativeBash"
    description = "fake native passthrough tool"
    input_schema = {"type": "object", "properties": {}}
    is_read_only = False

    def check_permissions(self, tool_input, context):
        return PermissionDecision(
            behavior=PermissionBehavior.PASSTHROUGH,
            message="native passthrough",
            decision_reason="native_passthrough",
        )


@pytest.mark.asyncio
async def test_native_tool_passthrough_records_auto_confirm_modes():
    """原生工具普通调用返回 PASSTHROUGH，引擎会落成 ASK，也必须能被自动确认。"""
    tool = AgentScopeNativeApprovalTool(
        _NativePassthroughTool(),
        approval_mode="ask",
        user_id="101",
        conversation_id="c1",
    )
    decision = await tool.check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.PASSTHROUGH
    assert tool.auto_confirm_modes == ["allow", "unattended"]


@pytest.mark.asyncio
async def test_begin_turn_invalidates_previous_overlay_and_records_base():
    await runtime_approval_modes.set("101", "c1", "allow")
    assert await runtime_approval_modes.get("101", "c1") == "allow"

    epoch = await runtime_approval_modes.begin_turn("101", "c1", "ask")

    assert epoch is not None
    assert await runtime_approval_modes.get("101", "c1") is None
    assert await runtime_approval_modes.get_turn_base("101", "c1") == "ask"


@pytest.mark.asyncio
async def test_set_if_widening_respects_turn_base():
    await runtime_approval_modes.begin_turn("101", "c1", "allow")

    applied, effective = await runtime_approval_modes.set_if_widening(
        "101", "c1", "ask", from_mode="deny"
    )
    assert applied is False
    assert effective == "allow"
    assert await runtime_approval_modes.get("101", "c1") is None

    applied, effective = await runtime_approval_modes.set_if_widening(
        "101", "c1", "unattended", from_mode="ask"
    )
    assert applied is True
    assert effective == "unattended"


@pytest.mark.asyncio
async def test_set_if_widening_never_overwrites_wider_concurrent_target():
    await runtime_approval_modes.begin_turn("101", "c1", "ask")
    applied, _ = await runtime_approval_modes.set_if_widening(
        "101", "c1", "unattended", from_mode="ask"
    )
    assert applied is True

    applied, effective = await runtime_approval_modes.set_if_widening(
        "101", "c1", "allow", from_mode="ask"
    )

    assert applied is False
    assert effective == "unattended"
    assert await runtime_approval_modes.get("101", "c1") == "unattended"


@pytest.mark.asyncio
async def test_set_if_widening_requires_a_known_base_mode():
    await runtime_approval_modes.begin_turn("101", "c1", None)

    applied, effective = await runtime_approval_modes.set_if_widening(
        "101", "c1", "allow"
    )

    assert applied is False
    assert effective is None
    assert await runtime_approval_modes.get("101", "c1") is None
