"""平台工具超时预算要下发给执行侧，不能只在平台侧「取消等待」。

历史故障：沙箱内置 ``bash`` 的工具签名里没有 timeout 参数，平台
``_prepare_timeout_arguments`` 自然也无处注入，容器里只剩写死的 600s 兜底；
平台配 180s 时既杀不掉命令，也等不到「已终止」的结果。
"""

from __future__ import annotations

import pytest

from app.services.ai.runtime.agentscope.tools import _prepare_timeout_arguments

pytestmark = pytest.mark.no_infrastructure


CONTAINER_BASH_SCHEMA = {
    "type": "object",
    "properties": {
        "command": {"type": "string"},
        "description": {"type": "string"},
        "timeout_seconds": {"type": "number"},
    },
    "required": ["command"],
}

BUILTIN_BASH_SCHEMA = {
    "type": "object",
    "properties": {
        "command": {"type": "string"},
        "timeout": {"type": "integer", "description": "Timeout in milliseconds"},
    },
    "required": ["command"],
}


def test_seconds_timeout_is_injected_with_margin():
    """秒级执行预算比平台 deadline 提前一点：内层先到才能 kill 进程组。"""
    arguments, effective = _prepare_timeout_arguments(
        "Bash",
        {"command": "sleep 5"},
        CONTAINER_BASH_SCHEMA,
        180,
    )

    assert effective == 180.0
    assert arguments["timeout_seconds"] == 179
    assert "timeout" not in arguments


def test_seconds_timeout_has_floor_of_one_second():
    arguments, effective = _prepare_timeout_arguments(
        "Bash",
        {"command": "sleep 5"},
        CONTAINER_BASH_SCHEMA,
        1,
    )

    assert effective == 1.0
    assert arguments["timeout_seconds"] == 1


def test_milliseconds_bash_timeout_is_unchanged():
    """内置 Bash（毫秒语义）保持原行为，不受秒级注入影响。"""
    arguments, effective = _prepare_timeout_arguments(
        "Bash",
        {"command": "sleep 5"},
        BUILTIN_BASH_SCHEMA,
        180,
    )

    assert effective == 180.0
    assert arguments["timeout"] == 180000
    assert "timeout_seconds" not in arguments


def test_tools_without_timeout_parameter_are_untouched():
    arguments, effective = _prepare_timeout_arguments(
        "Grep",
        {"pattern": "x"},
        {"type": "object", "properties": {}},
        42,
    )

    assert effective == 42.0
    assert arguments == {"pattern": "x"}


def test_lazy_sandbox_bash_schema_exposes_budget_parameter():
    """懒加载代理在拉起沙箱前只有内置 Bash 的 schema（毫秒 timeout）。

    不补 ``timeout_seconds``，平台超时就下不到容器——这是「180s 上限、命令跑到
    600s」的直接成因，必须有回归守卫。
    """
    from app.services.ai.runtime.agentscope.workspace import LazySandboxBashNativeTool

    tool = LazySandboxBashNativeTool(proxy=object())

    assert "timeout_seconds" in tool.input_schema["properties"]
    arguments, effective = _prepare_timeout_arguments(
        "Bash",
        {"command": "sleep 5"},
        tool.input_schema,
        180,
    )
    assert effective == 180.0
    assert arguments == {"command": "sleep 5", "timeout_seconds": 179}


def test_lazy_sandbox_bash_does_not_inject_millisecond_timeout():
    """补了秒级参数后，不能再注入内置 Bash 的毫秒 ``timeout``（容器不认它）。"""
    from agentscope.tool import Bash

    from app.services.ai.runtime.agentscope.workspace import LazySandboxBashNativeTool

    tool = LazySandboxBashNativeTool(proxy=object(), input_schema=Bash.input_schema)
    arguments, _ = _prepare_timeout_arguments(
        "Bash",
        {"command": "sleep 5"},
        tool.input_schema,
        180,
    )

    assert "timeout" not in arguments
    assert arguments["timeout_seconds"] == 179
