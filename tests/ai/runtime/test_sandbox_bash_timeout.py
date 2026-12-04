"""沙箱内置 ``bash`` 必须按平台下发的 ``timeout_seconds`` 收尾，并终止整个进程组。

背景（真实故障）：旧实现是 ``subprocess.run(..., timeout=600)``，且工具签名里没有
timeout 参数。平台配 180s 时容器侧要跑满 600s；即使到了 600s，``subprocess.run``
也只 kill 直接子进程 ``bash``，``python train.py`` / 后台任务会成孤儿继续运行。
"""

from __future__ import annotations

import json
import os
import time

import pytest

from app.services.ai.runtime.agentscope import workspace_container_mcp as mcp_module

pytestmark = pytest.mark.no_infrastructure


def _inline_namespace(root: str) -> dict:
    """执行内联网关脚本（去掉 ``mcp.run`` 阻塞）并返回其命名空间。"""
    source = mcp_module._INLINE_SERVER
    compile(source, "<sandbox-inline-server>", "exec")
    code = source.replace('mcp.run(transport="stdio")', "")

    class _FakeMCP:
        def tool(self):
            def decorator(fn):
                return fn

            return decorator

        def run(self, *args, **kwargs) -> None:
            pass

    namespace: dict = {"__name__": "sandbox_inline_server", "FastMCP": _FakeMCP}
    exec(compile(code, "<sandbox-inline-server>", "exec"), namespace)  # noqa: S102
    namespace["_ROOT"] = root
    return namespace


def test_bash_has_no_hardcoded_600s_timeout():
    """默认兜底值与上限都在模块常量里，便于和平台口径对齐。"""
    namespace = _inline_namespace("/tmp")

    assert namespace["_DEFAULT_BASH_TIMEOUT_SECONDS"] == 600
    assert namespace["_MAX_BASH_TIMEOUT_SECONDS"] == 86400
    assert callable(namespace["_terminate_process_group"])


def test_bash_runs_command_and_reports_exit_code(tmp_path):
    namespace = _inline_namespace(str(tmp_path))

    payload = json.loads(namespace["bash"]("echo hi", timeout_seconds=5))

    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert payload["stdout"].strip() == "hi"


def test_bash_kills_process_group_when_timeout_reached(tmp_path):
    """到点必须返回 timed_out，并且后台子进程一起被收掉。"""
    namespace = _inline_namespace(str(tmp_path))
    pid_file = tmp_path / "child.pid"
    command = f"sleep 30 & echo $! > {pid_file}; wait"

    started = time.perf_counter()
    payload = json.loads(namespace["bash"](command, timeout_seconds=0.3))
    elapsed = time.perf_counter() - started

    assert elapsed < 5, f"timeout_seconds 没生效，耗时 {elapsed:.1f}s"
    assert payload["ok"] is False
    assert payload["timed_out"] is True
    assert payload["killed"] is True
    # 平台专用标记：结果片状态纠正只认它，避免误判用户命令自己打印的 JSON
    assert payload["_nanzi_timed_out"] is True

    child_pid = int(pid_file.read_text().strip())
    deadline = time.monotonic() + 3
    alive = True
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            alive = False
            break
        time.sleep(0.05)
    assert alive is False, f"超时后子进程 {child_pid} 仍然存活"


def test_bash_rejects_non_positive_budget_and_falls_back(tmp_path):
    """``0``/非法值走兜底预算，而不是变成「永不超时」。"""
    namespace = _inline_namespace(str(tmp_path))

    payload = json.loads(namespace["bash"]("echo ok", timeout_seconds=0))
    assert payload["ok"] is True

    payload = json.loads(namespace["bash"]("echo ok", timeout_seconds="bad"))
    assert payload["ok"] is True


def _chunk(payload: bytes | str, state) -> object:
    from agentscope.message import TextBlock
    from agentscope.tool import ToolChunk

    text = payload if isinstance(payload, str) else payload.decode()
    return ToolChunk(
        content=[TextBlock(text=text)],
        state=state,
        is_last=True,
    )


def test_timed_out_result_is_marked_as_error_state():
    """容器超时返回的是「函数正常返回 + timed_out 字段」，MCP 会当成功。

    卡片必须显示失败、证据也按失败记账，否则用户看到绿色的「成功」以为自己
    的命令跑完了。
    """
    from agentscope.message import ToolResultState

    from app.services.ai.runtime.agentscope.workspace import (
        _augment_sandbox_bash_chunk,
    )

    payload = json.dumps(
        {
            "ok": False,
            "timed_out": True,
            "killed": True,
            "error": "command timed out after 1s and was terminated",
        }
    )
    chunk = _chunk(payload, ToolResultState.SUCCESS)

    updated = _augment_sandbox_bash_chunk(chunk, command="sleep 5")

    assert updated.state == ToolResultState.ERROR
    # 超时结果不做文案增强：保留可解析的 JSON（含 stdout/stderr）
    assert updated.content[0].text == payload


def test_normal_result_keeps_success_state():
    from agentscope.message import ToolResultState

    from app.services.ai.runtime.agentscope.workspace import (
        _augment_sandbox_bash_chunk,
    )

    payload = json.dumps({"ok": True, "exit_code": 0, "stdout": "hi\n"})
    chunk = _chunk(payload, ToolResultState.SUCCESS)

    updated = _augment_sandbox_bash_chunk(chunk, command="echo hi")

    assert updated.state == ToolResultState.SUCCESS


def test_user_printed_timed_out_json_is_not_misread_as_timeout():
    """用户命令自己打印 ``{"timed_out": true}`` 不能被当成这条命令超时。"""
    from agentscope.message import ToolResultState

    from app.services.ai.runtime.agentscope.workspace import (
        _augment_sandbox_bash_chunk,
    )

    payload = json.dumps({"ok": True, "timed_out": True, "stdout": "probe\n"})
    chunk = _chunk(payload, ToolResultState.SUCCESS)

    updated = _augment_sandbox_bash_chunk(chunk, command="echo '{\"timed_out\": true}'")

    assert updated.state == ToolResultState.SUCCESS


@pytest.mark.asyncio
async def test_canonical_wrapper_normalizes_timeout_for_non_docker_backends():
    """SSH / E2B 不经过 Docker/K8s 的 chunk 增强层，状态归一要在通用包装里兜住。"""
    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk

    from app.services.ai.runtime.agentscope.workspace import (
        _CanonicalWorkspaceNativeTool,
    )

    payload = json.dumps(
        {"ok": False, "timed_out": True, "_nanzi_timed_out": True, "error": "timed out"}
    )

    class FakeSshBash:
        name = "bash"

        async def __call__(self, **kwargs):
            return ToolChunk(
                content=[TextBlock(text=payload)],
                state=ToolResultState.SUCCESS,
                is_last=True,
            )

    wrapped = _CanonicalWorkspaceNativeTool(FakeSshBash(), "Bash")
    result = wrapped(command="sleep 5")

    assert hasattr(result, "__await__")
    chunk = await result
    assert chunk.state == ToolResultState.ERROR
