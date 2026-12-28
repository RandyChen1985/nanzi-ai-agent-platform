"""「无人值守」审批模式：跳过全部人工确认，但不越过硬性拒绝。"""

import pytest
from agentscope.permission import PermissionBehavior, PermissionDecision

from app.services.ai.runtime.agentscope import tools as tools_module
from app.services.ai.runtime.agentscope.tools import (
    AgentScopeNativeApprovalTool,
    AgentScopeRuntimeTool,
    RuntimeToolSpec,
    _normalize_runtime_approval_mode,
)


pytestmark = pytest.mark.no_infrastructure


def _runtime_tool(*, name="write_tool", scope="ask", approval_mode="unattended"):
    return AgentScopeRuntimeTool(
        RuntimeToolSpec(
            name=name,
            description="unattended approval mode test",
            parameters_schema={"type": "object", "properties": {}},
            source_type="static",
            callable=lambda: "ok",
            permission_scope=scope,
        ),
        approval_mode=approval_mode,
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


def test_normalize_runtime_approval_mode_accepts_unattended():
    assert _normalize_runtime_approval_mode("unattended") == "unattended"


def test_normalize_runtime_approval_mode_still_falls_back_to_ask():
    assert _normalize_runtime_approval_mode("bogus") == "ask"
    assert _normalize_runtime_approval_mode(None) == "ask"


@pytest.mark.asyncio
async def test_unattended_allows_ask_scope_runtime_tool():
    decision = await _runtime_tool(approval_mode="unattended").check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_unattended_allows_what_allow_only_asks_for():
    """自动批准仍会为 bypass_immune 的删除保护弹确认，无人值守不再停。"""
    tool_input = {"command": "rm -rf ./tmp"}

    allow_decision = await _runtime_tool(
        name="Bash", approval_mode="allow"
    ).check_permissions(tool_input, None)
    unattended_decision = await _runtime_tool(
        name="Bash", approval_mode="unattended"
    ).check_permissions(tool_input, None)

    assert allow_decision.behavior == PermissionBehavior.ASK
    assert unattended_decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_unattended_keeps_read_scope_available():
    decision = await _runtime_tool(
        scope="read", approval_mode="unattended"
    ).check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_unattended_still_denies_dangerous_scope():
    decision = await _runtime_tool(
        scope="dangerous", approval_mode="unattended"
    ).check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_dangerous_scope_still_denies_before_browser_allows(monkeypatch):
    """危险的 browser_* 不允许被浏览器判定返回的 ALLOW 提前放行。"""

    async def fake_browser_decision(tool_name, tool_input):
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="autopilot",
            decision_reason="browser_interaction_allowed",
        )

    monkeypatch.setattr(tools_module, "_browser_permission_decision", fake_browser_decision)

    decision = await _runtime_tool(
        name="browser_click", scope="dangerous", approval_mode="unattended"
    ).check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_unattended_does_not_bypass_command_blacklist(monkeypatch):
    async def fake_blacklist(*args, **kwargs):
        return PermissionDecision(
            behavior=PermissionBehavior.DENY,
            message="blocked",
            decision_reason="hit_user_command_blacklist",
            bypass_immune=True,
        )

    monkeypatch.setattr(tools_module, "_enforce_command_blacklist", fake_blacklist)

    decision = await _runtime_tool(
        name="Bash", approval_mode="unattended"
    ).check_permissions({"command": "echo hi"}, None)

    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_unattended_skips_guarded_browser_confirmation(monkeypatch):
    async def fake_browser_decision(tool_name, tool_input):
        return PermissionDecision(
            behavior=PermissionBehavior.ASK,
            message="guarded",
            decision_reason="guarded_browser_commit",
        )

    monkeypatch.setattr(tools_module, "_browser_permission_decision", fake_browser_decision)

    allow_decision = await _runtime_tool(
        name="browser_click", approval_mode="allow"
    ).check_permissions({}, None)
    unattended_decision = await _runtime_tool(
        name="browser_click", approval_mode="unattended"
    ).check_permissions({}, None)

    assert allow_decision.behavior == PermissionBehavior.ASK
    assert unattended_decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_unattended_keeps_browser_permission_denies(monkeypatch):
    async def fake_browser_decision(tool_name, tool_input):
        return PermissionDecision(
            behavior=PermissionBehavior.DENY,
            message="browser target is not in snapshot",
            decision_reason="browser_target_not_in_snapshot",
            bypass_immune=True,
        )

    monkeypatch.setattr(tools_module, "_browser_permission_decision", fake_browser_decision)

    decision = await _runtime_tool(
        name="browser_click", approval_mode="unattended"
    ).check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_unattended_allows_native_safety_ask():
    tool = AgentScopeNativeApprovalTool(
        _NativeAskTool(),
        approval_mode="unattended",
        permission_scope="ask",
    )

    decision = await tool.check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_unattended_still_denies_deletion_protection():
    decision = await _runtime_tool(
        name="Bash", approval_mode="unattended"
    ).check_permissions({"command": "rm -rf /"}, None)

    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_unattended_still_denies_path_access_violation():
    class _PathDeniedNativeTool(_NativeAskTool):
        def check_path_access(self, tool_input):
            raise PermissionError("path is outside the workspace")

    tool = AgentScopeNativeApprovalTool(
        _PathDeniedNativeTool(),
        approval_mode="unattended",
        permission_scope="ask",
    )

    decision = await tool.check_permissions({}, None)

    assert decision.behavior == PermissionBehavior.DENY
