"""回放给上游的 ``tool_calls[].function.arguments`` 净化。

背景（线上 400，2026-12-08）：上游 vLLM 的 streaming 路径对畸形 tool call 是**宽松**的，
畸形 ``arguments`` 会正常流式返回、被我们存进历史；而 history-replay 路径
（``vllm/entrypoints/chat_utils.py`` 的 ``_postprocess_messages``）会对客户端回放的每条
assistant tool call 重新做**无保护** ``json.loads``。于是坏值一旦进历史，之后每一轮请求
都 400，且重试无效——会话不可恢复，只能丢弃（vLLM 上游已用 PR #48922 修复该解析，
但我们不能假设所有部署都升级了）。

线上报错原文：``Extra data: line 1 column 299 (char 298)``——含义是「已解析出一个完整
JSON，第 299 列起还有多余内容」，即 ``arguments`` 里第一份 JSON 恰好 298 字符、后面还
跟着第二段（同一次生成里 argument 片段被重复下发）。

本模块在**发请求前**把这类值收敛成上游能接受的对象：

1. 已是合法 JSON **对象** → 原样保留（不碰，不做无谓拷贝）；
2. 完整 JSON 后跟多余内容 → **保留第一份完整对象**（按字符切片，原样保留模型的原始
   数字/转义写法），这比替换成 ``{}`` 更能保住工具参数语义；
3. 取不出对象（截断、垃圾、``[1,2,3]`` 这类非 object）→ 退化为 ``{}``；
4. 空字符串保持原样：上游只对非空 arguments 做解析，空串本身是合法的「无参数」写法。

约定：**净化自身绝不能反过来打断模型调用**——异常整体兜住并退回未净化的入参，只留一条
日志；那比原本的 400 更糟。同一 ``(tool_call_id, 原因)`` 每进程只报一次，因为坏值会随
历史每轮重放，逐个刷日志没有额外信息量。
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

#: 日志标记，供运维按关键字检索。
_ISSUE_MARKER = "ToolCallArguments"

#: 已报告过的 ``(tool_call_id, 原因)`` 签名，避免随历史每轮重放重复刷屏。
_REPORTED_ISSUES: set[str] = set()

#: 去重缓存上限。键里含 ``tool_call_id``（每条工具调用都不同，空间无限），而进程可能
#: 连跑数月，因此必须设界；超过时整体清空（代价是同一条畸形可能再报一次，可接受）。
#: 注意这与 ``tool_schema_sanitize`` 的去重不同——那边的键是工具名，本身有限。
_MAX_REPORTED_ISSUES = 1024

#: 日志里回显的原始片段长度上限。
_HEAD_CHARS = 120

#: 无法还原对象时使用的占位值（vLLM 侧 PR #48922 的同类做法）。
_EMPTY_OBJECT = "{}"

#: 原因分类：完整 JSON 之后还有多余内容（线上形态）。
_REASON_EXTRA_DATA = "extra-data"

#: 原因分类：能解析但不是 JSON 对象。
_REASON_NOT_OBJECT = "not-object"

#: 原因分类：完全解析不出 JSON。
_REASON_UNPARSABLE = "unparsable"


def sanitize_tool_call_arguments(messages: Any) -> Any:
    """净化回放 messages 里 assistant ``tool_calls`` 的 ``arguments``。

    入参形如 OpenAI Chat Completions 的 ``messages``（``list[dict]``），返回清洗后的
    列表；**没有任何改动时原样返回入参**（保持对象身份，不做无谓拷贝）。不改动入参
    本身——调用方可能还在用它做统计或落盘。
    """
    if not isinstance(messages, list):
        return messages
    try:
        return _sanitize_messages(messages)
    except Exception:
        logger.warning(
            "[%s] sanitize failed, replaying messages unchanged",
            _ISSUE_MARKER,
            exc_info=True,
        )
        return messages


def sanitize_response_input_items(items: Any) -> Any:
    """净化 Responses API 回放输入里的 ``function_call.arguments``。

    Responses 的 input item 把 Chat 的 ``assistant.tool_calls[].function``
    展平为顶层 ``{"type": "function_call", "call_id", "name", "arguments"}``。
    只需复用同一套 JSON 对象修复规则；无改动时保持入参对象身份。
    """
    if not isinstance(items, list):
        return items
    try:
        return _sanitize_response_input_items(items)
    except Exception:
        logger.warning(
            "[%s] sanitize failed, replaying response items unchanged",
            _ISSUE_MARKER,
            exc_info=True,
        )
        return items


def _sanitize_response_input_items(items: list[Any]) -> Any:
    sanitized: list[Any] | None = None

    for item_index, item in enumerate(items):
        if not isinstance(item, dict) or item.get("type") != "function_call":
            continue
        arguments = item.get("arguments")
        if not isinstance(arguments, str):
            continue

        repaired, reason = _repair_arguments(arguments)
        if repaired is None:
            continue

        # 复用 Chat 形态的日志点名：function_call 使用 call_id/name 两个顶层字段。
        _report_repair(
            arguments,
            repaired,
            reason,
            {
                "id": item.get("call_id"),
                "function": {"name": item.get("name")},
            },
        )
        if sanitized is None:
            sanitized = list(items)
        sanitized[item_index] = {**item, "arguments": repaired}

    return sanitized if sanitized is not None else items


def _sanitize_messages(messages: list[Any]) -> Any:
    """遍历 messages，返回替换了坏 arguments 的新列表（无改动时返回原对象）。"""
    sanitized: list[Any] | None = None

    for message_index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        if message.get("role") != "assistant":
            continue
        tool_calls = message.get("tool_calls")
        if not isinstance(tool_calls, list) or not tool_calls:
            continue

        repaired_calls: list[Any] | None = None
        for call_index, tool_call in enumerate(tool_calls):
            if not isinstance(tool_call, dict):
                continue
            function = tool_call.get("function")
            if not isinstance(function, dict):
                continue
            arguments = function.get("arguments")
            if not isinstance(arguments, str):
                continue

            repaired, reason = _repair_arguments(arguments)
            if repaired is None:
                continue

            _report_repair(arguments, repaired, reason, tool_call)
            if repaired_calls is None:
                repaired_calls = list(tool_calls)
            repaired_calls[call_index] = {
                **tool_call,
                "function": {**function, "arguments": repaired},
            }

        if repaired_calls is not None:
            if sanitized is None:
                sanitized = list(messages)
            sanitized[message_index] = {
                **message,
                "tool_calls": repaired_calls,
            }

    return sanitized if sanitized is not None else messages


def _repair_arguments(arguments: str) -> tuple[str | None, str]:
    """返回 ``(修复后的值, 原因)``；无需修改时返回 ``(None, "")``。"""
    if arguments == "":
        # 空 arguments 表示「无参数」，上游不会解析，保持原样。
        return None, ""

    stripped = arguments.strip()
    if not stripped:
        # 非空纯空白（如 "  "）在 Python 中为 truthy，上游 `if args: json.loads(args)`
        # 会直接抛 JSONDecodeError 导致 400，必须收敛为 `{}`。
        return _EMPTY_OBJECT, _REASON_UNPARSABLE

    try:
        parsed, end = json.JSONDecoder().raw_decode(stripped)
    except ValueError:
        return _EMPTY_OBJECT, _REASON_UNPARSABLE

    if not isinstance(parsed, dict):
        return _EMPTY_OBJECT, _REASON_NOT_OBJECT

    if end >= len(stripped):
        # 恰好一个完整对象，无多余内容。
        return None, ""

    # 完整对象之后还有多余内容：按字符切片保留第一份，原样保留模型的数字/转义写法。
    return stripped[:end], _REASON_EXTRA_DATA


def _report_repair(
    arguments: str,
    repaired: str,
    reason: str,
    tool_call: dict[str, Any],
) -> None:
    """点名到具体 tool_call（id / 工具名 / 原因 / 长度 / 原始片段）。"""
    call_id = str(tool_call.get("id") or "")
    function = tool_call.get("function")
    name = str((function or {}).get("name") or "")

    signature = f"{call_id}:{reason}"
    if signature in _REPORTED_ISSUES:
        return
    if len(_REPORTED_ISSUES) >= _MAX_REPORTED_ISSUES:
        _REPORTED_ISSUES.clear()
    _REPORTED_ISSUES.add(signature)

    logger.warning(
        "[%s] replay arguments repaired (id=%s name=%s reason=%s "
        "original_length=%d repaired_length=%d head=%r)",
        _ISSUE_MARKER,
        call_id,
        name,
        reason,
        len(arguments),
        len(repaired),
        arguments[:_HEAD_CHARS],
    )
