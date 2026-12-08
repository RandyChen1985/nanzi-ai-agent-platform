"""未注册工具调用（ghost tool）的拦截说明构造。

运行时白名单只认模型侧调用名：MCP 工具注册的是别名，而平台内部标识是
``server_name:tool_name``。模型若照抄平台内部标识（提示词清单、历史消息或技能文档
里出现过），拦截说明必须点明口径差异，否则"未在本智能体注册"会误导排障。
"""

from __future__ import annotations

from typing import Any, Iterable

_GHOST_TOOL_TITLE_PREFIX = "⚠️ 工具调用已拦截"

#: AgentScope 在流式 tool call 首包缺 ``function.name`` 时的占位符
#: （见 ``agentscope/model/_openai_chat/_model.py`` 的 ``delta_name or "unknown"``）。
#: 它是框架哨兵值，**不代表模型真的调用了名为 unknown 的工具**。
_PLACEHOLDER_TOOL_NAME = "unknown"


def is_placeholder_tool_name(tool_name: Any) -> bool:
    """判断工具名是否只是框架的占位符（即上游这次没给 ``function.name``）。"""
    return str(tool_name or "").strip().lower() == _PLACEHOLDER_TOOL_NAME



def registered_model_name_for(tool_name: str, tools: Iterable[Any] | None) -> str:
    """返回与该平台标识对应的已注册模型调用名；未注册时返回空串。"""
    if not tool_name:
        return ""
    for tool in tools or ():
        if str(getattr(tool, "display_name", "") or "") == tool_name:
            return str(getattr(tool, "name", "") or "")
    return ""


def describe_unregistered_tool_call(
    tool_name: str,
    tools: Iterable[Any] | None,
    *,
    agent_version: str | None = None,
) -> dict[str, str]:
    """构造拦截卡片的标题与详情。

    ``agent_version`` 是**本轮实际生效**的版本号。配置页保存的是草稿，只有发布
    后的版本才在对话中生效；旧文案只说"可能未发布"却不给出生效版本，用户只能靠
    猜。这里把生效版本与本轮注册的工具数一起写出来，让排障能直接对照。
    """
    name = str(tool_name or "")
    tool_list = list(tools or ())
    model_name = registered_model_name_for(name, tool_list)
    if model_name:
        details = (
            f"工具 `{name}` 是本平台 MCP 工具的内部标识，不是模型调用名；"
            f"本轮实际注册的调用名是 `{model_name}`。"
            f"调用已按名称口径不一致拦截，模型已收到错误反馈，将重新生成回答。"
        )
    else:
        effective = (
            f"本轮生效配置 {agent_version}，共注册 {len(tool_list)} 个工具。"
            if agent_version
            else f"本轮共注册 {len(tool_list)} 个工具。"
        )
        details = (
            f"工具 `{name}` 未在本轮注册的工具名单中（可能未绑定、未发布、已下线或名称有误）。"
            f"{effective}"
            f"模型已收到错误反馈，将重新生成回答。"
        )
    return {"title": f"{_GHOST_TOOL_TITLE_PREFIX}: {name}", "details": details}


def describe_missing_tool_name(
    tool_name: str,
    tools: Iterable[Any] | None,
    *,
    tool_call_id: str = "",
    agent_version: str | None = None,
) -> dict[str, str]:
    """构造「工具名缺失」的拦截说明。

    与 :func:`describe_unregistered_tool_call` 的区别：这里的工具名是**框架占位符**，
    真实原因是上游流式 tool call 没带 ``function.name``（首包 name 为空时 AgentScope
    用字面量 ``unknown`` 兜底，且后续 delta 补上的 name 不会回写已建的 block）。
    因此文案必须把排障方向指向「上游流式输出 / tool parser」，而不是「工具没注册或没发布」
    ——后者会把用户引到配置页白排查一圈。
    """
    name = str(tool_name or "")
    tool_list = list(tools or ())
    effective = (
        f"本轮生效配置 {agent_version}，共注册 {len(tool_list)} 个工具。"
        if agent_version
        else f"本轮共注册 {len(tool_list)} 个工具。"
    )
    call_hint = f"（tool_call_id={tool_call_id}）" if tool_call_id else ""
    placeholder_hint = (
        f"function.name 为空，框架暂以占位符 `{name}` 记录{call_hint}，"
        if name
        else f"function.name 为空{call_hint}，"
    )
    details = (
        "本次 tool call 没有携带工具名：上游流式返回的首个 chunk 里 "
        f"{placeholder_hint}"
        "这并不表示模型调用了不存在的工具。"
        f"{effective}"
        "模型已收到错误反馈，将重新生成；若反复出现，请检查上游 tool parser 的流式输出配置。"
    )
    return {
        "title": f"{_GHOST_TOOL_TITLE_PREFIX}: 工具名缺失",
        "details": details,
    }


def describe_ghost_tool_call(
    tool_name: str,
    tools: Iterable[Any] | None,
    *,
    tool_call_id: str = "",
    agent_version: str | None = None,
) -> dict[str, str]:
    """统一构造 ghost tool 拦截卡片，避免 START/END 两处文案分叉。

    框架占位符 ``unknown``（或空工具名）走「工具名缺失」说明；其余走「未注册工具」说明。
    """
    if is_placeholder_tool_name(tool_name) or not str(tool_name or "").strip():
        return describe_missing_tool_name(
            tool_name,
            tools,
            tool_call_id=tool_call_id,
            agent_version=agent_version,
        )
    return describe_unregistered_tool_call(
        tool_name,
        tools,
        agent_version=agent_version,
    )
