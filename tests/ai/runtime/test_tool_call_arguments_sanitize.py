"""回放给上游的 ``tool_calls[].function.arguments`` 净化契约。

背景（线上 400，2026-12-08）：上游 vLLM 的 streaming 路径对畸形 tool call 是**宽松**的，
畸形 ``arguments`` 会正常流式返回并被我们存进历史；而 history-replay 路径
（``vllm/entrypoints/chat_utils.py`` 的 ``_postprocess_messages``）会对客户端回放的每条
assistant tool call 重新做**无保护** ``json.loads``。于是坏值一旦进历史，之后每一轮请求
都 400，重试无效、会话不可恢复（vLLM 上游已用 PR #48922 修复该解析，但我们不能假设
所有部署都升级了）。

线上报错原文：``Extra data: line 1 column 299 (char 298)``——含义是「已解析出一个完整
JSON，第 299 列起还有多余内容」，即 ``arguments`` 里第一份 JSON 恰好 298 字符、后面还
跟着第二段。本模块在**发请求前**把这类值收敛成上游能接受的对象：

1. 已是合法 JSON **对象** → 原样保留（不碰，不做无谓拷贝）；
2. 完整 JSON 后跟多余内容（重复下发 / 拼接）→ **保留第一份完整对象**，这是原始意图，
   比替换成 ``{}`` 更能保住工具参数语义；
3. 实在取不出对象（截断、垃圾、``[1,2]`` 这类非 object）→ 退化为 ``{}``；
4. 空字符串保持原样：上游只对非空 arguments 做解析，空串本身是合法的「无参数」写法。

约定：**净化自身绝不能反过来打断模型调用**——异常整体兜住并退回未净化的入参，
只留一条日志；那比原本的 400 更糟。
"""

import logging
import types

import pytest


pytestmark = pytest.mark.no_infrastructure

LOGGER_NAME = "app.services.ai.runtime.agentscope.tool_call_arguments_sanitize"
ISSUE_MARKER = "ToolCallArguments"


@pytest.fixture(autouse=True)
def _reset_report_cache():
    """报告去重是进程级缓存，测试之间必须清零，否则用例互相影响。"""
    module = __import__(LOGGER_NAME, fromlist=["_REPORTED_ISSUES"])
    module._REPORTED_ISSUES.clear()
    yield
    module._REPORTED_ISSUES.clear()


def _assistant_with_calls(*calls):
    """构造一条带 tool_calls 的 assistant 消息；``calls`` 为 (id, name, arguments) 三元组。"""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
            for call_id, name, arguments in calls
        ],
    }


def _arguments_of(messages, index=0, call_index=0):
    return messages[index]["tool_calls"][call_index]["function"]["arguments"]


def _issues(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER_NAME and ISSUE_MARKER in record.getMessage()
    ]


def test_valid_arguments_are_left_untouched():
    """合法 arguments 原样保留，且无改动时返回原对象（不做无谓拷贝）。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    messages = [
        _assistant_with_calls(("call_1", "Bash", '{"command": "ls -la"}')),
        {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
    ]

    result = sanitize_tool_call_arguments(messages)

    assert _arguments_of(result) == '{"command": "ls -la"}'
    assert result is messages, "没有任何改动时不应复制（保持对象身份）"


def test_duplicated_json_keeps_the_first_object():
    """线上形态：同一份 arguments 拼了两遍 —— 保留第一份，还原真实参数。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    single = '{"command": "ls -la /workspace", "description": "list files"}'
    messages = [
        _assistant_with_calls(("call_1", "Bash", single + single)),
        {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
    ]

    result = sanitize_tool_call_arguments(messages)

    assert _arguments_of(result) == single
    # 净化后的值必须真的是单个合法对象
    import json

    assert json.loads(_arguments_of(result)) == {
        "command": "ls -la /workspace",
        "description": "list files",
    }


def test_json_with_trailing_text_keeps_the_first_object():
    """完整 JSON 后跟一段文本（模型把解释写进了 arguments）——同样只保留对象。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    body = '{"path": "/workspace/a.md"}'
    messages = [_assistant_with_calls(("call_1", "read_file", body + " 已读取"))]

    result = sanitize_tool_call_arguments(messages)

    assert _arguments_of(result) == body


def test_unrecoverable_arguments_degrade_to_empty_object():
    """截断到无法取出任何完整对象时退化为 ``{}``，绝不放行坏值。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    messages = [_assistant_with_calls(("call_1", "Bash", '{"command": "ls -la /wor'))]

    result = sanitize_tool_call_arguments(messages)

    assert _arguments_of(result) == "{}"


def test_non_object_json_degrades_to_empty_object():
    """合法但不是 object 的 JSON（数组 / 字符串）同样不可回放，退化为 ``{}``。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    for payload in ("[1, 2, 3]", '"just a string"', "42", "null"):
        messages = [_assistant_with_calls(("call_1", "Bash", payload))]
        result = sanitize_tool_call_arguments(messages)
        assert _arguments_of(result) == "{}", payload


def test_empty_arguments_are_left_as_is():
    """空字符串 arguments 是合法的「无参数」写法，上游不会解析，保持原样。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    messages = [_assistant_with_calls(("call_1", "get_time", ""))]

    result = sanitize_tool_call_arguments(messages)

    assert result is messages
    assert _arguments_of(result, call_index=0) == ""


def test_whitespace_only_arguments_degrade_to_empty_object():
    """非空纯空白（如 "  "）在 Python 为 truthy，上游 json.loads 会直接 400，应收敛为 `{}`。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    for payload in ("  ", "\n\t "):
        messages = [_assistant_with_calls(("call_ws", "get_time", payload))]
        result = sanitize_tool_call_arguments(messages)
        assert _arguments_of(result) == "{}", repr(payload)


def test_messages_without_tool_calls_are_untouched():
    """普通用户 / 系统消息、以及没有 tool_calls 的 assistant 消息一律不碰。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    messages = [
        {"role": "system", "content": "you are helpful"},
        {"role": "user", "content": '{"not": "a tool call"}'},
        {"role": "assistant", "content": "plain reply"},
    ]

    result = sanitize_tool_call_arguments(messages)

    assert result is messages


def test_input_messages_are_not_mutated():
    """净化不得原地污染入参：调用方可能还在用它（统计 / 落盘）。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    single = '{"command": "ls"}'
    original_arg = single + single
    messages = [_assistant_with_calls(("call_1", "Bash", original_arg))]

    result = sanitize_tool_call_arguments(messages)

    assert _arguments_of(result) == single
    assert _arguments_of(messages) == original_arg, "入参必须保持原样"


def test_each_dirty_call_is_named_in_the_log(caplog):
    """日志必须点名到 tool_call（id + 工具名 + 长度），否则下次仍只能靠 char 数反推。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    single = '{"command": "ls"}'
    messages = [
        _assistant_with_calls(
            ("call_good", "Bash", '{"command": "pwd"}'),
            ("call_bad", "Bash", single + single),
        )
    ]

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        sanitize_tool_call_arguments(messages)

    issues = _issues(caplog)
    assert len(issues) == 1, issues
    assert "call_bad" in issues[0]
    assert "Bash" in issues[0]
    # 干净的那条不该被点名
    assert "call_good" not in issues[0]


def test_sanitize_failure_never_breaks_the_request(monkeypatch, caplog):
    """净化自身异常必须整体兜住并退回未净化的入参——否则比原本的 400 更糟。"""
    module = __import__(
        "app.services.ai.runtime.agentscope.tool_call_arguments_sanitize",
        fromlist=["sanitize_tool_call_arguments"],
    )

    def _explode(_messages):
        raise RuntimeError("boom")

    monkeypatch.setattr(module, "_sanitize_messages", _explode)
    messages = [_assistant_with_calls(("call_1", "Bash", '{"a": 1}'))]

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        result = module.sanitize_tool_call_arguments(messages)

    assert result is messages
    assert any("ToolCallArguments" in r.getMessage() for r in caplog.records)


def test_malformed_message_shapes_are_tolerated():
    """上游/历史里可能混进非 dict 的 tool_call —— 不认识的形状按原样放行。"""
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_tool_call_arguments,
    )

    messages = [
        {"role": "assistant", "tool_calls": "not-a-list"},
        {"role": "assistant", "tool_calls": [types.SimpleNamespace(id="x")]},
        "not-a-dict",
    ]

    result = sanitize_tool_call_arguments(messages)

    assert result == messages


# ---------------------------------------------------------------------------
# 接入点：净化必须发生在 formatter 之后、请求发出之前
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_formatter_sanitizes_arguments_before_request_is_sent():
    """OpenAI formatter 产出的就是请求 body，坏 arguments 必须在这一层被收敛。"""
    from agentscope.message import Msg, ToolCallBlock

    from app.services.ai.runtime.agentscope.models import sanitizing_formatter

    single = '{"command": "ls -la"}'
    message = Msg(
        role="assistant",
        name="assistant",
        content=[
            ToolCallBlock(id="call_bad", name="Bash", input=single + single),
        ],
    )

    formatted = await sanitizing_formatter().format([message])

    assistant = next(item for item in formatted if item.get("tool_calls"))
    assert assistant["tool_calls"][0]["function"]["arguments"] == single


def test_platform_model_installs_the_sanitizing_formatter():
    """防回归：工厂建出来的模型必须带净化 formatter，别被人悄悄换回默认的。"""
    from agentscope.formatter import OpenAIChatFormatter

    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_chat_model,
        sanitizing_formatter,
    )

    model = create_openai_chat_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://llm.example.com/v1",
            model="qwen3.8",
            streaming=False,
        )
    )

    assert isinstance(model.formatter, OpenAIChatFormatter)
    assert type(model.formatter) is type(sanitizing_formatter())


def test_report_cache_is_bounded():
    """去重缓存以 tool_call_id 为键（空间无限），长跑进程不能无限增长。

    与 `tool_schema_sanitize` 的去重不同：那里的键是工具名（有限集合），这里的
    `call_id` 每条工具调用都不同。一次线上会话可能只有几处畸形，但进程跑上几个月
    仍会缓慢累积，属于不该留的隐患。
    """
    from app.services.ai.runtime.agentscope import tool_call_arguments_sanitize as module

    limit = module._MAX_REPORTED_ISSUES
    single = '{"command": "ls"}'
    poisoned = single + single
    messages = [
        _assistant_with_calls(
            *[(f"call_{index}", "Bash", poisoned) for index in range(limit + 50)]
        )
    ]

    result = module.sanitize_tool_call_arguments(messages)

    # 全部都要被修好（不能因为缓存有界就漏修）
    assert all(
        call["function"]["arguments"] == single
        for call in result[0]["tool_calls"]
    )
    assert len(module._REPORTED_ISSUES) <= limit
