from __future__ import annotations

import logging
from typing import Any

from app.schemas.agent import ChatConfig
from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

logger = logging.getLogger(__name__)

# 上下文中保留的图片数量上限。按产品要求写死，不走 ConfigService。
# AgentScope 2.0.9 新增 ContextConfig.max_image_num（上游默认 5）；平台显式取 5
# 与之对齐并固化，避免上游日后调整该默认值时平台行为被静默改变。
# 超限时最旧的图片会在上下文压缩阶段被卸载到 workspace 并替换为记录路径的
# hint——平台已通过 get_workspace_offloader 提供 offloader，故被移出的图片仍可
# 按路径找回，不是丢弃。
MAX_CONTEXT_IMAGE_NUM = 5


def _config_flag_enabled(raw: Any, *, default: bool = True) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


async def load_injection_config(*, inject_runtime_state: bool | None = None) -> Any:
    """Build AgentScope InjectionConfig with platform timezone.

    AgentScope 默认已开启 runtime state 注入（时区 UTC）。此处显式绑定
    ``platform_timezone``；可用系统配置 ``agentscope_inject_runtime_state``
    关闭。可选 ``agentscope_inject_time_interval_hours`` 控制时间重复注入间隔。
    不改变工具链 / HITL，仅影响上下文 hint。
    """
    from agentscope.agent import InjectionConfig
    from app.services.config_service import ConfigService
    from app.services.platform_timezone import get_cached_platform_timezone

    keys = {"agentscope_inject_time_interval_hours": "0.5"}
    if inject_runtime_state is None:
        keys["agentscope_inject_runtime_state"] = "true"

    configs = await ConfigService.get_many(keys)

    enabled = inject_runtime_state
    if enabled is None:
        raw = configs.get("agentscope_inject_runtime_state")
        enabled = _config_flag_enabled(raw, default=True)

    interval_raw = configs.get("agentscope_inject_time_interval_hours")
    try:
        time_interval = float(interval_raw) if interval_raw not in (None, "") else 0.5
    except (TypeError, ValueError):
        time_interval = 0.5
    time_interval = min(max(time_interval, 0.0), 24.0)

    return InjectionConfig(
        inject_runtime_state=bool(enabled),
        timezone=get_cached_platform_timezone(),
        time_interval=time_interval,
    )


def build_runtime_middlewares(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    agent_name: str | None = None,
    trace_id: str | None = None,
) -> list[Any]:
    """Assemble Agent middlewares: forbidden-tool DENY + audit + model-call stats.

    ``GracefulFinishMiddleware`` 无条件挂载，开关在其内部懒加载——保持本函数同步，
    避免波及全部调用方与既有装配契约测试。
    """
    from app.services.ai.runtime.agentscope.middleware import (
        BashSandboxParentLinkMiddleware,
        GracefulFinishMiddleware,
        ModelCallStatsMiddleware,
        ToolPermissionMiddleware,
    )
    from app.core.context import get_current_agent_context

    runtime_context = get_current_agent_context()
    runtime_info = dict(
        getattr(runtime_context, "runtime_model_info", {}) or {}
    ) if runtime_context else {}

    async def _forbidden_tools_deny_override(
        *,
        agent: Any,
        input_kwargs: dict[str, Any],
        decision: Any,
    ) -> Any:
        del agent, decision
        from app.services.ai.runtime.agentscope.tools import (
            enforce_command_forbidden,
            enforce_tool_forbidden,
        )

        tool = input_kwargs.get("tool")
        tool_call = input_kwargs.get("tool_call")
        tool_name = getattr(tool, "name", None) or getattr(tool_call, "name", None)
        if not tool_name:
            return None
        tool_decision = await enforce_tool_forbidden(str(tool_name), user_id)
        if tool_decision is not None:
            return tool_decision
        # 命令黑名单必须在这里再拦一次：引擎的「只读快速通道」(Step 3) 会先于工具的
        # check_permissions (Step 4) 直接返回 ALLOW，而平台的命令校验原先只挂在后者，
        # 于是 `cat /etc/passwd` 这类只读命令完全绕过禁用。deny_override 包裹在整个权限
        # 解析之外，是唯一能覆盖快速通道的位置。
        tool_input = input_kwargs.get("tool_input")
        if isinstance(tool_input, dict):
            return await enforce_command_forbidden(str(tool_name), tool_input, user_id)
        return None

    middlewares: list[Any] = [
        ToolPermissionMiddleware(
            user_id=user_id,
            conversation_id=conversation_id,
            agent_name=agent_name,
            deny_override=_forbidden_tools_deny_override,
        ),
        BashSandboxParentLinkMiddleware(),
    ]
    # 委派子代理的模型调用明细归入父会话的记录键：消息底部「用量」取自共享
    # trace_buffer（含子代理），明细若留在 child_session_* 键下会与总量对不上，
    # 且前端弹窗按主会话 + 主 trace 过滤，永远查不到。
    stats_conversation_id: str | None = None
    stats_trace_id: str | None = None
    subagent_meta: dict[str, Any] | None = None
    if runtime_context is not None:
        try:
            delegation_depth = int(getattr(runtime_context, "delegation_depth", 0) or 0)
        except (TypeError, ValueError):
            delegation_depth = 0
        parent_conversation_id = str(
            getattr(runtime_context, "parent_conversation_id", None) or ""
        ).strip()
        if delegation_depth > 0 and parent_conversation_id:
            stats_conversation_id = parent_conversation_id
            stats_trace_id = (
                str(getattr(runtime_context, "parent_trace_id", None) or "").strip()
                or trace_id
            )
            subagent_meta = {
                "agent_name": agent_name or getattr(runtime_context, "agent_name", None),
                "run_id": getattr(runtime_context, "delegation_run_id", None),
                "child_trace_id": trace_id,
                "parent_trace_id": stats_trace_id,
                "child_session_id": conversation_id,
            }
    if conversation_id:
        middlewares.append(
            ModelCallStatsMiddleware(
                user_id=user_id,
                conversation_id=conversation_id,
                agent_name=agent_name,
                trace_id=trace_id,
                stats_conversation_id=stats_conversation_id,
                record_trace_id=stats_trace_id,
                subagent_meta=subagent_meta,
                physical_window=runtime_info.get("physical_window"),
                history_budget=runtime_info.get("history_budget"),
                overhead_reservation=runtime_info.get("overhead_reservation_tokens"),
                completion_reserve=runtime_info.get("completion_reserve_tokens"),
                request_input_budget=runtime_info.get("request_input_budget"),
                prompt_overhead_reservation=runtime_info.get(
                    "prompt_overhead_reservation_tokens"
                ),
                prompt_layout_mode=runtime_info.get("prompt_layout_mode"),
            )
        )
    # 渐进式收尾：步数将尽时让模型基于已有信息作答，替代框架的硬中断。
    # 开关由中间件在首次推理时懒加载（见 GracefulFinishMiddleware）。
    middlewares.append(GracefulFinishMiddleware())
    # Langfuse 追踪放在最内层：AgentScope 官方 TracingMiddleware 负责产出
    # invoke_agent / chat / execute_tool 层级，LangfuseContextMiddleware 紧接着在
    # 它建立的 reply span 上补平台身份（user.id / session.id / trace metadata）。
    # 两者都只在全局 TracerProvider 就绪时才真正工作，未接入时是零开销直通。
    middlewares.extend(
        _build_langfuse_middlewares(
            user_id=user_id,
            conversation_id=conversation_id,
            agent_name=agent_name,
            trace_id=trace_id,
        )
    )
    return middlewares


def _build_langfuse_middlewares(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    agent_name: str | None,
    trace_id: str | None,
) -> list[Any]:
    """构造追踪用的两个中间件（TracingMiddleware + LangfuseContextMiddleware）。"""
    from agentscope.middleware import TracingMiddleware

    from app.services.ai.observability.context_middleware import LangfuseContextMiddleware

    return [
        TracingMiddleware(),
        LangfuseContextMiddleware(
            user_id=user_id,
            conversation_id=conversation_id,
            agent_name=agent_name,
            trace_id=trace_id,
        ),
    ]


async def load_context_config() -> Any:
    """Build AgentScope ContextConfig from platform settings.

    ``max_image_num`` 例外：按产品要求写死为 :data:`MAX_CONTEXT_IMAGE_NUM`，
    不读系统配置。
    """
    from agentscope.agent import ContextConfig
    from app.services.config_service import ConfigService
    from app.services.ai.runtime.agentscope.tool_result_limits import (
        AGENTSCOPE_TOOL_RESULT_LIMIT_KEY,
        DEFAULT_AGENTSCOPE_TOOL_RESULT_LIMIT,
        coerce_agentscope_tool_result_limit,
    )

    configs = await ConfigService.get_many({
        "agentscope_context_trigger_ratio": "0.8",
        "agentscope_context_reserve_ratio": "0.1",
        # 单条工具结果的 token 上限（AgentScope 单位是 token），现在在系统配置页可调，
        # 默认 64k。平台侧不再在 64Ki 字符处预截断运行时工具结果，只保留可配的
        # 字符绝对上限（tool_result_hard_max_chars）；超过这里由 AgentScope 卸载。
        # 原值 2000 会让中等规模的 MCP 查询结果被拆成「上下文 + 落盘文件」两段，
        # 且落盘文件只含被省略的尾部，模型据此无法还原完整结果。
        AGENTSCOPE_TOOL_RESULT_LIMIT_KEY: str(DEFAULT_AGENTSCOPE_TOOL_RESULT_LIMIT),
    })

    def _float(val: Any, default: float) -> float:
        try:
            return float(val) if val not in (None, "") else default
        except (TypeError, ValueError):
            return default

    trigger_ratio = _float(configs.get("agentscope_context_trigger_ratio"), 0.8)
    reserve_ratio = _float(configs.get("agentscope_context_reserve_ratio"), 0.1)
    tool_result_limit = coerce_agentscope_tool_result_limit(
        configs.get(AGENTSCOPE_TOOL_RESULT_LIMIT_KEY)
    )

    trigger_ratio = min(max(trigger_ratio, 0.5), 0.89)
    reserve_ratio = min(max(reserve_ratio, 0.05), trigger_ratio - 0.05)

    return ContextConfig(
        trigger_ratio=trigger_ratio,
        reserve_ratio=reserve_ratio,
        tool_result_limit=tool_result_limit,
        max_image_num=MAX_CONTEXT_IMAGE_NUM,
    )


async def build_model_config(
    *,
    config: ChatConfig | None,
    primary_model_name: str,
) -> Any:
    """Build AgentScope ModelConfig with optional fallback model."""
    from agentscope.agent import ModelConfig
    from app.services.ai.config import AgentConfigProvider

    fallback_model = None
    try:
        fallback_handle = await AgentConfigProvider.get_fallback_llm(
            streaming=True,
            config=config,
            exclude_model=primary_model_name,
        )
        fallback_model = (
            getattr(fallback_handle, "native_model", None) if fallback_handle else None
        )
    except Exception as exc:
        logger.warning("[agent_runtime] Failed to load fallback model: %s", exc)
    return ModelConfig(fallback_model=fallback_model, max_retries=0)


def _content_trimmed_tool_names() -> frozenset[str]:
    """会被「本轮内容」裁剪掉的工具名。

    运行时有两条裁剪会改变工具集，但它们取决于**这一轮问什么**，与已保存的运行时
    状态是否还能复用无关：

    - ``filter_tools_for_reusable_result``：命中可复用结果时移除事实获取工具；
    - ``filter_redundant_time_tools``：system prompt 已带时间锚点时移除取时工具。

    把它们算进指纹，会让「追问上一条结果」的下一轮被误判成配置变更，进而丢掉
    上下文（含完整工具结果）与压缩摘要。更麻烦的是正常轮次会裁剪、挂起恢复路径
    不裁剪（``_resolve_pending_runtime`` 明说不经过可复用结果裁剪），两条路径
    同一份配置算出两个指纹、必然互相判为不一致。
    """

    from app.services.ai.session_tool_artifact import REUSABLE_RESULT_ACQUISITION_TOOLS
    from app.services.ai.time_anchor import TIME_QUERY_TOOL_NAMES

    return frozenset(REUSABLE_RESULT_ACQUISITION_TOOLS) | frozenset(TIME_QUERY_TOOL_NAMES)


def build_tools_fingerprint(
    config: ChatConfig,
    tools: list[RuntimeToolSpec],
) -> str:
    """运行时状态的兼容性指纹：只描述「配置层工具集」的稳定形态。

    剔除按内容裁剪的工具后，正常轮次与挂起恢复路径对同一份配置给出同一个值，
    只有真正换了模型 / 智能体版本 / 工具绑定才会变。
    """

    import hashlib
    import json

    unstable = _content_trimmed_tool_names()
    tool_names = sorted(str(getattr(spec, "name", "") or "") for spec in tools)
    tool_names = [name for name in tool_names if name and name not in unstable]
    payload = {
        "agent_name": config.agent_name,
        "agent_version": config.agent_version,
        "model_name": config.model_name,
        "tools": tool_names,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
