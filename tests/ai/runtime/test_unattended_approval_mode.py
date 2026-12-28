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
from app.services.ai.runtime.shell_deletion_policy import assess_shell_deletion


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
    assert _normalize_runtime_approval_mode("  UNATTENDED  ") == "unattended"
    assert _normalize_runtime_approval_mode(" Allow ") == "allow"
    assert _normalize_runtime_approval_mode("DENY") == "deny"


def test_normalize_runtime_approval_mode_still_falls_back_to_ask():
    assert _normalize_runtime_approval_mode("bogus") == "ask"
    assert _normalize_runtime_approval_mode(None) == "ask"
    assert _normalize_runtime_approval_mode("") == "ask"
    assert _normalize_runtime_approval_mode("   ") == "ask"
    assert _normalize_runtime_approval_mode(False) == "ask"  # type: ignore[arg-type]
    assert _normalize_runtime_approval_mode(0) == "ask"  # type: ignore[arg-type]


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


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf $TARGET",
        "rm -rf ${TARGET}/sub",
        "rm -rf $DIR/*",
        "rm -rf $(echo /)",
        "for f in $LIST; do rm -rf \"$f\"; done",
        "rm -rf 'unclosed",
        "bash -c \"bash -c 'bash -c \\\"bash -c \\\\\\'rm -rf ./tmp\\\\\\'\\\"'\"",
        "python3 -c 'import os; os.remove(target)'",
        "python3 -c 'import subprocess; subprocess.run(cmd, shell=True)'",
        "node -e 'require(\"fs\").rmSync(target)'",
        "rm -rf ./tmp/safe && rm -rf $DYNAMIC_TARGET",
    ],
)
def test_shell_deletion_policy_marks_unanalyzable_commands(tmp_path, command):
    decision = assess_shell_deletion(command, cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is False


def test_shell_deletion_policy_keeps_static_safe_delete_analyzable(tmp_path):
    decision = assess_shell_deletion("rm -rf ./tmp/foo", cwd=tmp_path)

    assert decision.action == "ask"
    assert decision.analyzable is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command",
    [
        "rm -rf $TARGET",
        "rm -rf ${TARGET}/foo",
        "rm -rf $(echo /)",
        "python3 -c 'import os; os.remove(target)'",
        "rm -rf ./tmp/safe && rm -rf $DYNAMIC_TARGET",
    ],
)
async def test_unattended_denies_unanalyzable_deletion_in_runtime_tool(command):
    unattended_decision = await _runtime_tool(
        name="Bash", approval_mode="unattended"
    ).check_permissions({"command": command}, None)
    ask_decision = await _runtime_tool(
        name="Bash", approval_mode="ask"
    ).check_permissions({"command": command}, None)
    allow_decision = await _runtime_tool(
        name="Bash", approval_mode="allow"
    ).check_permissions({"command": command}, None)

    assert unattended_decision.behavior == PermissionBehavior.DENY
    assert unattended_decision.bypass_immune is True
    assert ask_decision.behavior == PermissionBehavior.ASK
    assert allow_decision.behavior == PermissionBehavior.ASK


@pytest.mark.asyncio
async def test_unattended_denies_unanalyzable_deletion_in_native_tool():
    class _NativeBashTool(_NativeAskTool):
        name = "Bash"

    unattended_tool = AgentScopeNativeApprovalTool(
        _NativeBashTool(),
        approval_mode="unattended",
        permission_scope="ask",
    )
    allow_tool = AgentScopeNativeApprovalTool(
        _NativeBashTool(),
        approval_mode="allow",
        permission_scope="ask",
    )

    static_decision = await unattended_tool.check_permissions(
        {"command": "rm -rf ./tmp/foo"}, None
    )
    dynamic_unattended = await unattended_tool.check_permissions(
        {"command": "rm -rf $TARGET"}, None
    )
    dynamic_allow = await allow_tool.check_permissions(
        {"command": "rm -rf $TARGET"}, None
    )

    assert static_decision.behavior == PermissionBehavior.ALLOW
    assert dynamic_unattended.behavior == PermissionBehavior.DENY
    assert dynamic_unattended.bypass_immune is True
    assert dynamic_allow.behavior == PermissionBehavior.ASK


@pytest.mark.asyncio
async def test_native_dangerous_scope_denies_before_deletion_ask_and_path_checker():
    """AgentScopeNativeApprovalTool 的 dangerous 硬拒绝必须先于 deletion_decision 与 path_checker。"""
    path_checker_called = False

    class _DangerousNativeBash(_NativeAskTool):
        name = "Bash"

        def check_path_access(self, tool_input):
            nonlocal path_checker_called
            path_checker_called = True

    tool = AgentScopeNativeApprovalTool(
        _DangerousNativeBash(),
        approval_mode="unattended",
        permission_scope="dangerous",
    )
    decision = await tool.check_permissions({"command": "rm -rf ./tmp/foo"}, None)

    assert decision.behavior == PermissionBehavior.DENY
    assert decision.decision_reason == "dangerous runtime tool scope"
    assert path_checker_called is False


@pytest.mark.asyncio
async def test_deny_approval_mode_denies_normal_shell_deletion_instead_of_ask():
    """approval_mode='deny' 下普通删除直接返回 DENY，而不是被删除保护降级成 ASK。"""
    runtime_decision = await _runtime_tool(
        name="Bash", approval_mode="deny"
    ).check_permissions({"command": "rm -rf ./tmp/foo"}, None)
    assert runtime_decision.behavior == PermissionBehavior.DENY
    assert runtime_decision.decision_reason == "runtime approval mode: deny"

    class _NativeBashTool(_NativeAskTool):
        name = "Bash"

    native_decision = await AgentScopeNativeApprovalTool(
        _NativeBashTool(),
        approval_mode="deny",
        permission_scope="ask",
    ).check_permissions({"command": "rm -rf ./tmp/foo"}, None)
    assert native_decision.behavior == PermissionBehavior.DENY
    assert native_decision.decision_reason == "runtime approval mode: deny"

    # 受保护根目录硬拒绝仍优先于 deny 模式
    hard_deny = await _runtime_tool(
        name="Bash", approval_mode="deny"
    ).check_permissions({"command": "rm -rf /"}, None)
    assert hard_deny.behavior == PermissionBehavior.DENY
    assert hard_deny.decision_reason == "protected_shell_deletion"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command",
    [
        "cd /; rm -rf etc",
        "echo ok\nrm -rf /",
        "nohup rm -rf /",
        "{ rm -rf /; }",
        "A=r; B=m; $A$B -rf /",
        "sh <<'EOF'\nrm -rf /\nEOF",
        "echo 'import os; os.remove(\"/etc/passwd\")' | python3",
        "ln -s /etc pwn; rm -rf pwn/*",
        'echo "foo; python3 <<\'PY\'\n"; rm -rf /\nPY',
        "echo hi # comment\npython3 <<'PY'\nimport os\nos.remove('/etc')\nPY",
        "cat <<EOF\n$(rm -rf /)\nEOF",
        "cd ~+; rm -rf ../../../../../etc",
        "ruby -e 'FileUtils.rm_rf(\"/etc\")'",
        "php -r 'unlink(\"/etc/passwd\")'",
        "lua -e 'os.remove(\"/etc/passwd\")'",
        "source <(echo 'rm -rf /')",
        ". <(echo 'rm -rf /')",
        "chrt -f 10 rm -rf /",
        "taskset -c 0 rm -rf /",
        "su -c 'rm -rf /'",
        "runuser -u root -- rm -rf /",
    ],
)
async def test_unattended_denies_known_shell_deletion_bypasses(command):
    decision = await _runtime_tool(
        name="Bash", approval_mode="unattended"
    ).check_permissions({"command": command}, None)

    assert decision.behavior == PermissionBehavior.DENY


@pytest.mark.asyncio
async def test_unattended_does_not_deny_assignment_only_command_without_deletion():
    decision = await _runtime_tool(
        name="Bash", approval_mode="unattended"
    ).check_permissions({"command": "FOO=remove; echo hi"}, None)

    assert decision.behavior == PermissionBehavior.ALLOW
