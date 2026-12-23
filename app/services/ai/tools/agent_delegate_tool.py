import logging
import asyncio
import contextvars
import json
import re
import uuid
import inspect
import time
from dataclasses import replace
from typing import Optional, Dict, Any, List, Tuple, Iterable
from pydantic import BaseModel, Field, field_validator
from app.services.ai.tools.tool_compat import tool
from app.services.ai.tools.tool_compat import BaseTool
from app.core.context import (
    get_current_agent_context,
    AgentContext,
    execution_options_context,
    set_agent_context,
    set_execution_options_context,
)
from app.core.orm import AsyncSessionLocal
from app.services.ai.agent_manager import (
    MAIN_GENERAL_AGENT_ID,
    MAIN_GENERAL_AGENT_NAMES,
    AgentManagerService,
)
from app.services.permission_service import PermissionService
from app.services.ai.subagent_protocol import (
    EMPTY_SUB_AGENT_RESULT_MESSAGE,
    NEEDS_USER_INPUT_SUB_AGENT_RESULT_MESSAGE,
    SubAgentRequest,
    SubAgentResult,
    SubAgentResultStatus,
    SubAgentStopReason,
    validate_structured_schema,
    validate_structured_output,
)
from app.services.ai.model_override import normalize_model_override
from app.services.ai.turn_decision import TurnDecision
from app.services.ai.delegation_session_store import DelegationSessionStore
from app.services.ai.runtime.agentscope.stream_reconcile import DEFAULT_TOOL_OUTPUT_MAX_LEN
from app.services.secrets.redact import collect_injected_from_context

logger = logging.getLogger(__name__)

#: 委派结果交给调用方的正文上限（字符）。
#:
#: 保留既有 64Ki 字符上限（``DEFAULT_TOOL_OUTPUT_MAX_LEN``）：平台运行时工具结果
#: 已改用可配的 ``tool_result_hard_max_chars`` 并交给 AgentScope 按 token 卸载，
#: 但委派结果不在该改造范围，因此这里仍是更早的截断点，超出部分由下游上下文压缩处理。
DEFAULT_DELEGATION_RESULT_MAX_CHARS = DEFAULT_TOOL_OUTPUT_MAX_LEN

#: 委派上限（系统配置可调，改后无需重启；读不到配置时回退到这些默认值）
#:
#: - ``delegation_max_batch_calls``：一次 ``sub_agent_batch_call`` 允许的任务数；
#: - ``delegation_max_calls_per_agent``：同一轮对同一个子代理的调用次数上限。
#:
#: 常量只是默认值，运行时事实来源是下面的 getter。
MAX_DELEGATION_DEPTH = 1

DELEGATION_MAX_BATCH_CALLS_KEY = "delegation_max_batch_calls"
DEFAULT_MAX_BATCH_DELEGATION_CALLS = 4
MIN_BATCH_DELEGATION_CALLS = 1
MAX_BATCH_DELEGATION_CALLS_LIMIT = 20

DELEGATION_MAX_CALLS_PER_AGENT_KEY = "delegation_max_calls_per_agent"
DEFAULT_MAX_DELEGATION_CALLS_PER_AGENT = 2
MIN_DELEGATION_CALLS_PER_AGENT = 1
MAX_DELEGATION_CALLS_PER_AGENT_LIMIT = 10

#: 委派时要继承给子代理的「本轮运行参数」。
#:
#: 这四个值来自输入框的模型切换面板，语义是「用户为这一轮选定的运行参数」，
#: 不是某个智能体的版本配置。子代理不继承，就会出现「主链路用 gpt-oss、子代理
#: 换回自己的默认模型」，用户在卡片与调用明细里看到的是两套东西。
#: 思考相关的值由子代理模型的真实能力再归一，父模型能思考不代表子代理会被打开。
_INHERITED_RUNTIME_OPTION_KEYS = (
    "model",
    "temperature",
    "thinking_enable",
    "reasoning_effort",
    "image_size",
)

#: 兼容旧引用：语义是「默认值」，实际上限请用 getter。
MAX_BATCH_DELEGATION_CALLS = DEFAULT_MAX_BATCH_DELEGATION_CALLS
MAX_DELEGATION_CALLS_PER_AGENT = DEFAULT_MAX_DELEGATION_CALLS_PER_AGENT

#: 续聊（``resume=true``）单独计数，不挤占上面「同一子代理重查」的额度。
#: 续聊不是重查：它复用上一轮的子会话上下文，代价与语义都不同，共用一份额度会让
#: 「先追问两次、再换问题重查」这种正常用法提前撞墙。
DELEGATION_MAX_RESUME_CALLS_PER_AGENT_KEY = "delegation_max_resume_calls_per_agent"
DEFAULT_MAX_DELEGATION_RESUME_CALLS_PER_AGENT = 2

#: 每个子代理的会话缓存最多保留几轮（一问一答算一轮）。超出丢弃最早的，
#: 避免继续追问时把子代理 prompt 撑到失控；丢最早而非拒绝续聊，是因为
#: 最新几轮才是当前任务的上下文，早期的多半已被结论吸收。
DELEGATION_SESSION_HISTORY_MAX_ROUNDS = 3

_max_batch_delegation_calls = DEFAULT_MAX_BATCH_DELEGATION_CALLS
_max_delegation_calls_per_agent = DEFAULT_MAX_DELEGATION_CALLS_PER_AGENT
_max_delegation_resume_calls_per_agent = DEFAULT_MAX_DELEGATION_RESUME_CALLS_PER_AGENT


def validate_max_batch_delegation_calls(value: Any) -> int:
    """校验 ``delegation_max_batch_calls``：1-20 的整数。"""
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(
            f"delegation_max_batch_calls 必须是整数，范围 "
            f"{MIN_BATCH_DELEGATION_CALLS}-{MAX_BATCH_DELEGATION_CALLS_LIMIT}"
        )
    if not (MIN_BATCH_DELEGATION_CALLS <= parsed <= MAX_BATCH_DELEGATION_CALLS_LIMIT):
        raise ValueError(
            f"delegation_max_batch_calls 必须在 "
            f"{MIN_BATCH_DELEGATION_CALLS}-{MAX_BATCH_DELEGATION_CALLS_LIMIT} 之间，"
            f"当前 {parsed}"
        )
    return parsed


def validate_max_delegation_calls_per_agent(value: Any) -> int:
    """校验 ``delegation_max_calls_per_agent``：1-10 的整数。"""
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(
            f"delegation_max_calls_per_agent 必须是整数，范围 "
            f"{MIN_DELEGATION_CALLS_PER_AGENT}-{MAX_DELEGATION_CALLS_PER_AGENT_LIMIT}"
        )
    if not (
        MIN_DELEGATION_CALLS_PER_AGENT
        <= parsed
        <= MAX_DELEGATION_CALLS_PER_AGENT_LIMIT
    ):
        raise ValueError(
            f"delegation_max_calls_per_agent 必须在 "
            f"{MIN_DELEGATION_CALLS_PER_AGENT}-{MAX_DELEGATION_CALLS_PER_AGENT_LIMIT} 之间，"
            f"当前 {parsed}"
        )
    return parsed


def get_max_batch_delegation_calls() -> int:
    return _max_batch_delegation_calls


def get_max_delegation_calls_per_agent() -> int:
    return _max_delegation_calls_per_agent


def get_max_delegation_resume_calls_per_agent() -> int:
    return _max_delegation_resume_calls_per_agent


def set_max_delegation_resume_calls_per_agent(value: Any) -> None:
    """更新续聊上限（配置保存时热更新；非法值抛 ValueError 由调用方转 400）。"""
    global _max_delegation_resume_calls_per_agent
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(
            f"{DELEGATION_MAX_RESUME_CALLS_PER_AGENT_KEY} 必须是整数，范围 "
            f"{MIN_DELEGATION_CALLS_PER_AGENT}-{MAX_DELEGATION_CALLS_PER_AGENT_LIMIT}"
        )
    if not (
        MIN_DELEGATION_CALLS_PER_AGENT
        <= parsed
        <= MAX_DELEGATION_CALLS_PER_AGENT_LIMIT
    ):
        raise ValueError(
            f"{DELEGATION_MAX_RESUME_CALLS_PER_AGENT_KEY} 必须在 "
            f"{MIN_DELEGATION_CALLS_PER_AGENT}-{MAX_DELEGATION_CALLS_PER_AGENT_LIMIT} 之间，"
            f"当前 {parsed}"
        )
    _max_delegation_resume_calls_per_agent = parsed
    _sync_delegation_tool_texts()


def _sync_delegation_tool_texts() -> None:
    """把当前上限写回工具描述，让模型看到的约束与实际校验一致。"""
    batch = _max_batch_delegation_calls
    per_agent = _max_delegation_calls_per_agent
    calls_field = BatchSubAgentArgs.model_fields.get("calls")
    if calls_field is not None:
        calls_field.description = (
            f"彼此独立、可以并行执行的子代理任务，最多 {batch} 个"
            f"（系统配置 {DELEGATION_MAX_BATCH_CALLS_KEY}，默认 "
            f"{DEFAULT_MAX_BATCH_DELEGATION_CALLS}，上限 "
            f"{MAX_BATCH_DELEGATION_CALLS_LIMIT}）"
        )
    BatchSubAgentTool.description = (
        f"并行委派 1-{batch} 个彼此独立的子智能体任务。"
        f"同一轮对同一个子智能体最多调用 {per_agent} 次"
        f"（系统配置 {DELEGATION_MAX_CALLS_PER_AGENT_KEY}）。"
        "仅用于任务之间互不依赖的场景；有先后依赖时逐次调用 sub_agent_call。"
        "结果按 calls 输入顺序返回，单个任务失败不会丢弃其他结果。"
        "若其中某个子智能体向用户发起提问，只会中断它自己这一路，其余任务照常跑完；"
        "此时先把已完成部分汇报给用户，等用户回答后再用单次 sub_agent_call(resume=True) "
        "让那一个子智能体继续——批量入口本身不支持续聊。"
    )


def set_max_batch_delegation_calls(value: Any) -> None:
    """更新 batch 上限（配置保存时热更新；非法值抛 ValueError 由调用方转 400）。"""
    global _max_batch_delegation_calls
    _max_batch_delegation_calls = validate_max_batch_delegation_calls(value)
    _sync_delegation_tool_texts()


def set_max_delegation_calls_per_agent(value: Any) -> None:
    """更新「同一子代理每轮调用次数」上限。"""
    global _max_delegation_calls_per_agent
    _max_delegation_calls_per_agent = validate_max_delegation_calls_per_agent(value)
    _sync_delegation_tool_texts()


async def refresh_delegation_limits_from_config() -> None:
    """从系统配置同步两个上限。

    每次委派前调用一次：``ConfigService.get`` 自带 Redis + 60s 内存缓存，开销可忽略；
    读配置失败时保持当前值——配置服务异常不能把委派整块打挂。
    """
    try:
        from app.services.config_service import ConfigService

        batch_raw = await ConfigService.get(DELEGATION_MAX_BATCH_CALLS_KEY)
        per_agent_raw = await ConfigService.get(DELEGATION_MAX_CALLS_PER_AGENT_KEY)
        resume_raw = await ConfigService.get(DELEGATION_MAX_RESUME_CALLS_PER_AGENT_KEY)
    except Exception:  # noqa: BLE001 - 配置不可用不应影响委派
        logger.debug("读取委派上限配置失败，沿用当前值", exc_info=True)
        return

    for raw, setter, name in (
        (batch_raw, set_max_batch_delegation_calls, DELEGATION_MAX_BATCH_CALLS_KEY),
        (
            per_agent_raw,
            set_max_delegation_calls_per_agent,
            DELEGATION_MAX_CALLS_PER_AGENT_KEY,
        ),
        (
            resume_raw,
            set_max_delegation_resume_calls_per_agent,
            DELEGATION_MAX_RESUME_CALLS_PER_AGENT_KEY,
        ),
    ):
        if raw is None:
            continue
        try:
            setter(raw)
        except ValueError:
            logger.warning("系统配置 %s 的值非法（%r），沿用当前值", name, raw)

INTERRUPT_SSE_TYPES = frozenset({"permission_required", "external_execution_required", "error"})

EMPTY_DELEGATION_RESULT_MESSAGE = EMPTY_SUB_AGENT_RESULT_MESSAGE


def _batch_result_status(content: str) -> str:
    """Classify the backward-compatible single-call text for batch counters."""
    normalized = str(content or "").strip()
    if normalized.startswith(("错误：", "错误:")):
        return "failed"
    if normalized.startswith(EMPTY_DELEGATION_RESULT_MESSAGE):
        return "failed"
    # 「等待用户回答」既不是失败也不是完成：它这一路还在用户手里。
    # 混成 completed 会让 batch 汇总显示「4 个全部完成」，父直接汇总回复，
    # 把那张没人回答过的提问卡当成已经办好了。
    if normalized.startswith(NEEDS_USER_INPUT_SUB_AGENT_RESULT_MESSAGE):
        return "needs_user_input"
    # 「等待工具授权」同理：确认卡已经弹到主会话，用户在点之前这一路既没完成也没失败。
    # 算成 failed 会让父专家宣称子智能体执行失败，用户以为没救了。
    if normalized.startswith(PERMISSION_PENDING_SUB_AGENT_RESULT_MESSAGE):
        return "needs_user_input"
    return "completed"

PERMISSION_PENDING_SUB_AGENT_RESULT_MESSAGE = "子智能体请求执行受控工具，已暂停等待你授权。"

DELEGATION_INTERRUPT_MESSAGES = {
    "permission_required": (
        f"{PERMISSION_PENDING_SUB_AGENT_RESULT_MESSAGE}"
        "确认卡已发到本会话，请在卡片上选择「允许这一次」「总是允许」或「拒绝」；"
        "在你点选之前子智能体不会继续跑。本轮请勿重复委派同一任务，也不要替用户点选——"
        "用户授权后，用 sub_agent_call(resume=True) 让同一子智能体接着上次的进度继续。"
    ),
    "external_execution_required": (
        "错误：子智能体需要外部执行确认，当前委派模式不支持。请直接打开对应子智能体对话。"
    ),
    "error": "错误：子智能体流式执行失败，委派未完成。",
}


def clean_sub_agent_output(text: str) -> str:
    """滤除 <sql_plan>...</sql_plan> 标签以防上下文污染，支持多行匹配。"""
    if not text:
        return ""
    cleaned = re.sub(r"<sql_plan>.*?</sql_plan>", "", text, flags=re.DOTALL)
    return cleaned.strip()


def _extract_delegation_text(chunk: Dict[str, Any]) -> str:
    """从子 Executor chunk 中提取可交付给主助手的文本（不含 log 进度）。"""
    content = chunk.get("content")
    if content:
        return str(content)
    for key in ("text", "message"):
        value = chunk.get(key)
        if value:
            return str(value)
    return ""


def resolve_delegation_permission_options(
    main_options: Dict[str, Any] | None,
) -> Dict[str, Any]:
    """继承主流程审批策略；默认 ask，避免静默委派绕过写入/外部工具确认。"""
    options = dict(main_options or {})
    options.setdefault("approval_mode", "ask")
    return options


def resolve_delegation_depth(
    current_depth: int,
    requested_max_depth: int | None,
) -> tuple[int, str | None]:
    """Resolve one child depth without allowing a caller to widen the platform cap."""
    child_depth = int(current_depth) + 1
    if requested_max_depth is not None and (
        isinstance(requested_max_depth, bool)
        or not isinstance(requested_max_depth, int)
        or requested_max_depth < 0
    ):
        return child_depth, "depth_exceeded"
    effective_max_depth = MAX_DELEGATION_DEPTH
    if requested_max_depth is not None:
        effective_max_depth = min(effective_max_depth, requested_max_depth)
    if child_depth > effective_max_depth:
        return child_depth, "depth_exceeded"
    return child_depth, None


def _configured_tool_name(item: Any) -> str:
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        return str(item.get("name") or "").strip()
    return str(getattr(item, "name", "") or "").strip()


def _canonical_tool_name(name: str) -> str:
    """把平台侧工具名换算为模型侧调用名（内置别名 + MCP 别名）。

    委派白名单最终要与运行时 ``RuntimeToolSpec.name`` 比较，而 MCP 工具在运行时
    注册的是别名；这里必须用同一口径，否则子智能体的 MCP 工具会被静默过滤。
    """
    from app.services.ai.tools.model_tool_name import to_model_tool_name
    from app.services.ai.tools.registry import AGENTSCOPE_BUILTIN_TOOL_ALIASES

    model_name = to_model_tool_name(name)
    return AGENTSCOPE_BUILTIN_TOOL_ALIASES.get(model_name, model_name)


def resolve_delegation_tool_filter(
    configured_tools: Iterable[Any],
    requested_filter: Iterable[str] | None,
) -> tuple[list[str] | None, str | None]:
    """Return a request-scoped tool allowlist that can only narrow configured tools."""
    if requested_filter is None:
        return None, None

    available = {
        _canonical_tool_name(name)
        for name in (_configured_tool_name(item) for item in configured_tools)
        if name
    }
    resolved: list[str] = []
    seen: set[str] = set()
    for raw_name in requested_filter:
        name = _canonical_tool_name(str(raw_name or "").strip())
        if not name:
            return None, "unknown_tool"
        if name not in available:
            return None, "unknown_tool"
        if name not in seen:
            resolved.append(name)
            seen.add(name)
    return resolved, None


def _structured_from_text(text: str) -> Any:
    candidate = str(text or "").strip()
    if candidate.startswith("```") and candidate.endswith("```"):
        lines = candidate.splitlines()
        candidate = "\n".join(lines[1:-1]).strip()
    try:
        return json.loads(candidate)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _annotate_subagent_trace(
    trace_buffer: List[Any],
    start_index: int,
    *,
    metadata: Dict[str, Any],
    stop_reason: str,
) -> None:
    """Attach non-sensitive parent/child metadata to steps emitted by one child run."""
    annotated_metadata = {**metadata, "stop_reason": stop_reason}
    for step in list(trace_buffer)[start_index:]:
        if isinstance(step, dict):
            step_meta = dict(step.get("meta_info") or {})
            step_meta["subagent"] = annotated_metadata
            step["meta_info"] = step_meta
            continue
        step_meta = dict(getattr(step, "meta_info", None) or {})
        step_meta["subagent"] = annotated_metadata
        step.meta_info = step_meta


def _put_subagent_lifecycle_log(
    ctx: AgentContext,
    *,
    log_id: str,
    metadata: Dict[str, Any],
    status: str,
    details: str,
    started_at: int,
    execution_time_ms: int | None = None,
) -> None:
    """Expose one compact delegation lifecycle event to the live thought card."""
    if not ctx.event_queue:
        return
    display_name = metadata.get("display_name") or metadata.get("agent_name") or "子代理"
    payload = {
        "type": "log",
        "id": log_id,
        "title": f"调用子代理: {display_name}",
        "details": details,
        "status": status,
        "category": "agent",
        "started_at": started_at,
        "subagent": dict(metadata),
    }
    if execution_time_ms is not None:
        payload["execution_time_ms"] = execution_time_ms
    ctx.event_queue.put_nowait(payload)


def _normalize_agent_name(value: str | None) -> str:
    return (value or "").lower().replace("-", "_").strip()


def _normalize_delegation_query(value: str | None) -> str:
    return " ".join((value or "").strip().split())


def _delegation_signature(agent_name: str | None, query: str | None) -> str:
    return f"{_normalize_agent_name(agent_name)}:{_normalize_delegation_query(query)}"


def _rollback_delegation_resume_attempt(
    ctx: "AgentContext", *, agent_name: str | None
) -> None:
    """本次续聊没能成立时退回额度。

    额度是在执行之前扣的（必须在真正调用模型前拦住超额）。如果这一路超时、抛异常或
    以 error 中断收尾，子代理其实没被续上——不退回的话，两次网关抖动就能把额度耗光，
    用户第三次追问直接收到「已达上限」，而一次都没真正续聊成功。
    """
    key = _normalize_agent_name(agent_name)
    counts = ctx.delegation_resume_call_counts
    current = counts.get(key, 0)
    if current <= 0:
        return
    if current == 1:
        counts.pop(key, None)
    else:
        counts[key] = current - 1


def _rollback_delegation_attempt(
    ctx: "AgentContext",
    *,
    agent_name: str | None,
    query: str | None,
    rollback_agent_count: bool = False,
) -> None:
    """退回非续聊委派的同问签名（可选同步退回每子代理总次数）。

    - 超时 / 瞬时执行异常：只退回 signature、保留 agent_counts，允许同轮重试 1 次
      同时仍受 `max_calls_per_agent` 上限兜底防死循环；
    - 并发提问卡 / 审批卡占位冲突：任务尚未拿到用户交互权，同时退回 signature 与
      agent_counts，让前一张卡处理完后可正常重新委派。
    """
    sig = _delegation_signature(agent_name, query)
    sig_counts = ctx.delegation_call_counts
    sig_cur = sig_counts.get(sig, 0)
    if sig_cur <= 1:
        sig_counts.pop(sig, None)
    else:
        sig_counts[sig] = sig_cur - 1

    if rollback_agent_count:
        key = _normalize_agent_name(agent_name)
        agent_counts = ctx.delegation_agent_call_counts
        cur = agent_counts.get(key, 0)
        if cur <= 1:
            agent_counts.pop(key, None)
        else:
            agent_counts[key] = cur - 1


def _record_delegation_attempt(
    ctx: AgentContext,
    *,
    agent_name: str,
    display_name: str,
    query: str,
    resume: bool = False,
) -> str | None:
    agent_key = _normalize_agent_name(agent_name)

    if resume:
        # 续聊单独计数：它复用上一轮子会话，和「换问题重查」是两种操作。
        # 共用一份额度会让「先追问两次、再换问题重查」这种正常用法提前撞墙。
        resume_counts = ctx.delegation_resume_call_counts
        max_resume_calls = get_max_delegation_resume_calls_per_agent()
        if resume_counts.get(agent_key, 0) >= max_resume_calls:
            return (
                f"错误：本轮已对 `{agent_name}`（{display_name}）续聊 "
                f"{max_resume_calls} 次，已达上限（系统配置 "
                f"{DELEGATION_MAX_RESUME_CALLS_PER_AGENT_KEY}）。"
                "请基于已有结果回答，或改用一个全新的 sub_agent_call（不带 resume）。"
                "若「换问题重查」的额度也已用完，请直接基于已有结果给出结论。"
            )
        resume_counts[agent_key] = resume_counts.get(agent_key, 0) + 1
        return None

    signature = _delegation_signature(agent_name, query)
    call_counts = ctx.delegation_call_counts
    if call_counts.get(signature, 0) >= 1:
        return (
            f"错误：本轮已经对 `{agent_name}`（{display_name}）使用相同问题执行过一次 sub_agent_call。"
            "请勿重复委派；请基于上一次工具结果回答，或向用户说明子智能体结果不足。"
        )

    agent_key = _normalize_agent_name(agent_name)
    agent_counts = ctx.delegation_agent_call_counts
    max_calls_per_agent = get_max_delegation_calls_per_agent()
    if agent_counts.get(agent_key, 0) >= max_calls_per_agent:
        return (
            f"错误：本轮已多次委派 `{agent_name}`（{display_name}），系统已阻止继续重复调用"
            f"（同一子智能体每轮最多 {max_calls_per_agent} 次，可由系统配置 "
            f"{DELEGATION_MAX_CALLS_PER_AGENT_KEY} 调整）。"
            "请基于已有子智能体结果回答，或向用户说明需要切换到对应子智能体对话继续处理。"
        )

    call_counts[signature] = call_counts.get(signature, 0) + 1
    agent_counts[agent_key] = agent_counts.get(agent_key, 0) + 1
    return None


async def _record_sub_session_history(
    ctx: AgentContext,
    *,
    agent_key: str,
    query: str,
    answer: str | None,
    resume: bool = False,
) -> None:
    """把本轮委派写进子会话缓存，供后续 ``resume=true`` 复用。

    只写 ``user`` 轮是合法的：子代理提问被中断时（``needs_user_input``）它这一轮
    没有终态正文，缓存成「问 + 用户后续补充」反而更贴近真实对话。

    ``resume=False`` 表示这是一次**全新会话**，必须从空历史起步（覆盖写）。否则
    「q1 委派 → q2 换问题重查 → q3 续聊」会把 q1、q2 两份互不相干的会话拼成一份，
    子代理把无关任务的旧结论当成自己上一轮说过的，沿用错误口径。
    """
    history = (
        list(ctx.delegation_session_histories.get(agent_key) or []) if resume else []
    )
    # 与读侧同口径：上一轮只有「问」没有「答」时合并成一条，别在缓存里留下
    # 连续两条 user（严格校验角色交替的网关会直接 400）。
    if history and history[-1].get("role") == "user":
        previous = str(history[-1].get("content") or "")
        history[-1] = {
            "role": "user",
            "content": f"{previous}\n\n{query}".strip(),
        }
    else:
        history.append({"role": "user", "content": query})
    if answer and answer.strip():
        history.append({"role": "assistant", "content": answer})

    max_messages = DELEGATION_SESSION_HISTORY_MAX_ROUNDS * 2
    if len(history) > max_messages:
        history = history[-max_messages:]
    # 截断可能让历史以 assistant 开头（正常对话必须从 user 起），丢掉孤儿回复
    if history and history[0].get("role") == "assistant":
        history = history[1:]

    ctx.delegation_session_histories[agent_key] = history
    # 同时落到共享缓存：用户回答提问卡是**新一轮请求**，ctx 会重建，
    # 只写进程内缓存的话 resume 永远拿不到上一轮，用户得把条件重讲一遍。
    store = await DelegationSessionStore.from_runtime()
    # 落库前重新读一次内存：batch 里同一子代理的两路（或模型并行发的两次委派）共享
    # 同一份内存列表，各自序列化本地快照先后落地时，先完成那一路会把后一路覆盖掉
    # —— 下一轮 resume 静默丢掉内容，还没有任何日志。
    await store.save(
        user_id=ctx.user_id,
        conversation_id=ctx.conversation_id,
        agent_key=agent_key,
        history=list(ctx.delegation_session_histories.get(agent_key) or history),
    )


async def _load_sub_session_history(
    ctx: AgentContext,
    *,
    agent_key: str,
) -> List[Dict[str, str]]:
    """取子会话历史：先看本轮内存，没有再回落到跨轮共享缓存。"""
    cached = list(ctx.delegation_session_histories.get(agent_key) or [])
    if cached:
        return cached

    store = await DelegationSessionStore.from_runtime()
    shared = await store.load(
        user_id=ctx.user_id,
        conversation_id=ctx.conversation_id,
        agent_key=agent_key,
    )
    if shared:
        # 回填内存，避免同轮内再次 resume 又读一次 Redis
        ctx.delegation_session_histories[agent_key] = list(shared)
    return shared


def _matches_requested_agent(agent: Any, requested_name: str) -> bool:
    target_clean = _normalize_agent_name(requested_name)
    agent_name = getattr(agent, "name", None)
    if agent_name and _normalize_agent_name(agent_name) == target_clean:
        return True
    display_name = getattr(agent, "display_name", None)
    if display_name and display_name.strip() == requested_name.strip():
        return True
    if display_name and display_name.lower().strip() == requested_name.lower().strip():
        return True
    return False


async def can_delegate_to_agent(
    session: Any,
    *,
    user_id: int | str | None,
    is_admin: bool,
    target_agent_id: str,
) -> bool:
    if not user_id or is_admin:
        return True
    perm_service = PermissionService(session)
    return await perm_service.check_permission(int(user_id), "agent", str(target_agent_id))


#: 保留默认权限校验函数引用：filter_delegable_agents 仅在未被单测 monkeypatch 时
#: 走批量权限集合快路径，兼顾生产消除 N+1 与单测替身兼容。
_DEFAULT_CAN_DELEGATE_TO_AGENT = can_delegate_to_agent
#: 同理保留 PermissionService 与 check_permission 的默认引用，见 _permission_chain_stubbed。
_DEFAULT_PERMISSION_SERVICE = PermissionService
_DEFAULT_CHECK_PERMISSION = getattr(PermissionService, "check_permission", None)


def _permission_chain_stubbed() -> bool:
    """默认 ``PermissionService.check_permission`` 是否被单测替换过。

    既有用例用 ``patch("PermissionService.check_permission", ...)`` 注入授权结果；
    批量快路径读的是 ``get_user_permissions``，会绕过该替身并读到「空权限集合」，
    把用例断言悄悄变成「全部不可委派」。因此只要这一层被替换就回落到逐条判定。

    整个 ``PermissionService`` 被整体替换（替身自带 ``get_user_permissions``）时不算——
    那种替身本身就是在模拟批量接口。
    """
    if PermissionService is not _DEFAULT_PERMISSION_SERVICE:
        return False
    return getattr(PermissionService, "check_permission", None) is not _DEFAULT_CHECK_PERMISSION


async def load_delegable_system_agent_candidates(session: Any) -> List[Any]:
    """加载「未配置白名单时」的可委派候选：已启用的系统级智能体。

    配置了 ``delegable_agent_ids`` 的智能体不再走这里——它按名单里的 ID 直接取行
    （见 ``load_agents_by_delegation_ids``），从而能把用户自建智能体也纳入候选。
    无论哪条路，最终都汇聚到 ``resolve_effective_delegable_agents`` 这一个出口。

    不要在调用方各自复用 ``AgentManagerService.list_agents``：那是 **UI 可见性**口径，
    按 ``created_by`` 归属过滤，而工具/后台链路普遍拿不到 user，会退化成
    「created_by 必须为空字符串」，把全部系统级智能体（``created_by='admin'``）
    整批剃成空列表。
    """
    from sqlalchemy import select

    from app.models.agent import AIAgent

    stmt = select(AIAgent).where(
        AIAgent.is_enabled == True,
        AIAgent.is_system == True,
    )
    return list((await session.execute(stmt)).scalars().all())


DELEGATION_TOOL_NAME = "sub_agent_call"
DELEGATION_BATCH_TOOL_NAME = "sub_agent_batch_call"

#: 单条「子代理思考」日志保留的最大字符数。
#: 思考是逐 token 累积的，一轮就能几千字；作为时间线明细可以有，但也得有上限——
#: 否则一条 SSE 帧能带上万字，前端渲染和落库都吃不消。超出部分截断并显式标注。
DELEGATION_SUBAGENT_REASONING_MAX_CHARS = 4000


def is_main_general_agent_target(agent: Any) -> bool:
    """该智能体是否是主助手（系统兜底入口）——它**不能**作为委派目标。

    为什么必须排除：

    1. 主助手是 ``AssistantAgentRunner`` 的兜底入口，tools 里通常没有 ``sub_agent_call``，
       靠 ``has_delegation_tool`` 的 ``is_main_general_agent`` 特判**隐式挂载**委派工具。
       别的智能体把它当子专家委派进来时，它的执行深度已经是 1（``MAX_DELEGATION_DEPTH``），
       一旦按自身能力再委派只会撞 ``depth_exceeded``，白跑一轮。
    2. 语义上它是「无法明确分类的请求」的落点，把它当子专家等于让专家把问题再丢回万金油，
       既拿不到更专的答案，又白白多一轮上下文。

    判定同时认固定 ID 与兼容 slug：主助手被改名、或被历史数据记为 ``assistant`` /
    ``general-chat`` 时同样挡得住（与 ``AgentManagerService._is_main_general_agent_record``
    以及运行时 ``is_main_general_agent`` 同一份口径）。
    """
    if agent is None:
        return False
    agent_id = str(getattr(agent, "id", "") or "").strip()
    name = str(getattr(agent, "name", "") or "").strip().lower()
    return agent_id == MAIN_GENERAL_AGENT_ID or name in MAIN_GENERAL_AGENT_NAMES


#: 调用参数命中这些键（名字归一化后）即视为主助手：``main`` / ``assistant`` /
#: ``general-chat`` 与固定 ID。归一化与 ``_normalize_agent_name`` 同口径（小写、连字符转下划线）。
_MAIN_AGENT_NAME_KEYS = frozenset(
    {str(name or "").strip().lower().replace("-", "_") for name in MAIN_GENERAL_AGENT_NAMES}
    | {MAIN_GENERAL_AGENT_ID.strip().lower().replace("-", "_")}
)


def requested_agent_is_main(agent_name: Any) -> bool:
    """按调用参数判断目标是不是主助手——不依赖候选池，名字本身就是身份。

    候选池已由 ``filter_delegable_agents`` 剔掉 main，若只靠候选匹配，模型点名 ``main``
    时会被兜底成「未找到该智能体」或「不在名单内」，用户看不懂真正原因。
    """
    return str(agent_name or "").strip().lower().replace("-", "_") in _MAIN_AGENT_NAME_KEYS


# 名单只有一份（见 ``resolve_delegation_allowlist``），批量委派内部复用
# ``sub_agent_call`` 时不再需要「当前是谁在调」的 ContextVar——那套机制存在的前提
# 是两个工具各有一份名单，现在前提没了，留着只会让后来者以为还能分开配。


def _delegable_ids_of_tool_config(item: Any) -> tuple[bool, Optional[List[str]]]:
    """从单个工具配置项里读调度白名单，返回 ``(是否显式配置, 名单)``。

    配置项有三种历史形态：``str``（老格式只存名字）、``dict``（版本表 JSON）、
    ``ToolConfigItem``（运行时）。三种都要认，否则老智能会读成「未配置」。
    """
    if item is None:
        return False, None
    if isinstance(item, dict):
        raw = item.get("delegable_agent_ids")
    else:
        raw = getattr(item, "delegable_agent_ids", None)
    if raw is None:
        return False, None
    cleaned: List[str] = []
    seen: set[str] = set()
    for value in raw:
        agent_id = str(value or "").strip()
        if agent_id and agent_id not in seen:
            seen.add(agent_id)
            cleaned.append(agent_id)
    return True, cleaned


def ensure_delegation_tool_pair(tools: Any, *, as_dict: bool = False) -> List[Any]:
    """让两个委派工具在配置里始终成对出现，并清掉 batch 上遗留的名单字段。

    页面只暴露 ``sub_agent_call`` 一个开关：勾选它 = 同时拥有串行与并行委派。
    但配置层必须成对——只存 ``sub_agent_call`` 的话，模型就没有
    ``sub_agent_batch_call`` 这个入口，「并发汇总」场景直接不可用；反过来只存
    batch 的老版本，串行委派又会消失。

    历史版本可能只勾了其中一个（甚至两个都勾、各带一份名单），这里统一补齐/清理：
    名单只认 ``sub_agent_call`` 那份，batch 上的 ``delegable_agent_ids`` 丢弃。

    ``as_dict=True`` 时补出来的项写成 ``{"name": ...}``（落库形态）；否则补字符串，
    与 ``get_tools`` 的输入约定一致。
    """
    items = list(tools or [])
    names = {_configured_tool_name(item) for item in items}
    if not names & {DELEGATION_TOOL_NAME, DELEGATION_BATCH_TOOL_NAME}:
        return items

    result: List[Any] = []
    for item in items:
        if isinstance(item, dict) and _configured_tool_name(item) == DELEGATION_BATCH_TOOL_NAME:
            item = {k: v for k, v in item.items() if k != "delegable_agent_ids"}
        result.append(item)

    for missing in (DELEGATION_TOOL_NAME, DELEGATION_BATCH_TOOL_NAME):
        if missing not in names:
            result.append({"name": missing} if as_dict else missing)
    return result


def has_delegation_tool(agent_config: Any) -> bool:
    """当前智能体到底有没有委派能力：配置里勾了委派工具，或主助手运行时隐式挂载。

    ``list_available_agents`` 是**隐式工具**，任何智能体都能调。它若不看这一层，
    就会出现「列出一堆可委派智能体 → 用户挑一个 → 模型说自己没工具」的自相矛盾：
    目录暗示了能力，运行时却没有。所有「能不能委派」的判断都应走这里。
    """
    if agent_config is None:
        return False

    for item in getattr(agent_config, "tools", None) or []:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = item.get("name")
        else:
            name = getattr(item, "name", None)
        if str(name or "").strip() in (DELEGATION_TOOL_NAME, DELEGATION_BATCH_TOOL_NAME):
            return True

    # 主助手（通用对话兜底 Agent）由 AssistantAgentRunner 在运行时隐式挂载委派工具，
    # 它的 tools 配置里通常没有这一项，不能因此判定为「没有委派能力」。
    try:
        from app.services.ai.skill_resolver import is_main_general_agent

        return is_main_general_agent(agent_config)
    except Exception:
        return False


def resolve_delegation_allowlist(
    configured_tools: Iterable[Any] | None,
    *,
    tool_name: str = DELEGATION_TOOL_NAME,
) -> tuple[bool, Optional[List[str]]]:
    """解析当前智能体的调度白名单。

    语义（见 docs/superpowers/specs/2026-11-03-sub-agent-delegation-allowlist-design.md）：
    - ``(False, None)``：未配置 → 系统级全量、自建不可委派（与历史行为一致）
    - ``(True, [])``：显式清空 → 任何智能体都不许委派
    - ``(True, [...])``：只许名单内的

    **两个委派工具共用同一份名单**：``sub_agent_call`` 与 ``sub_agent_batch_call``
    是同一件事的串行/并行两种形态，配置入口也只有一个。早先允许各配一份，结果是
    「只配 batch」时 batch 收窄、``sub_agent_call`` 反而按未配置走系统级全量——
    同一份名单在两个工具上语义相反：既让批量名单形同虚设（绕过白名单），也让
    「团里配好了成员却调不到」无解（自建成员只有名单生效才进候选）。

    现在 ``sub_agent_call`` 是唯一事实源；``sub_agent_batch_call`` 上历史遗留的
    ``delegable_agent_ids`` 只作为兜底读取，保证存量配置不丢，保存时由前端清掉。
    ``tool_name`` 参数保留只为兼容既有调用方，不再影响解析结果。
    """
    for candidate in (DELEGATION_TOOL_NAME, DELEGATION_BATCH_TOOL_NAME):
        own: Any = None
        for item in configured_tools or []:
            if _configured_tool_name(item) == candidate:
                own = item
                break
        configured, ids = _delegable_ids_of_tool_config(own)
        if configured:
            return True, ids
    return False, None


def is_delegation_explicitly_disabled(configured_tools: Iterable[Any] | None) -> bool:
    """判断调度白名单是否被显式清空（``delegable_agent_ids = []``）。

    用于提示词能力表与运行时工具注册的同源裁剪：名单显式为空时，任何子智能体
    都不可委派，应同步隐藏 ``sub_agent_call`` 与 ``sub_agent_batch_call``，
    避免模型反复尝试调用必然失败的委派工具。
    """
    allowlist_configured, allowlist = resolve_delegation_allowlist(configured_tools)
    return bool(allowlist_configured and not allowlist)


async def load_agents_by_delegation_ids(session: Any, agent_ids: Iterable[str]) -> List[Any]:
    """按白名单里的 ID 直接取智能体行（含用户自建，不做 is_system 过滤）。"""
    from sqlalchemy import select

    from app.models.agent import AIAgent

    ids = [str(a or "").strip() for a in agent_ids or [] if str(a or "").strip()]
    if not ids:
        return []
    stmt = select(AIAgent).where(AIAgent.id.in_(ids))
    return list((await session.execute(stmt)).scalars().all())


async def load_accessible_personal_agents(
    session: Any,
    *,
    user_name: str | None,
    is_admin: bool = False,
) -> List[Any]:
    """用户自建的、已启用的智能体（管理员看全部，普通用户只看本人创建的）。"""
    from sqlalchemy import select

    from app.models.agent import AIAgent

    conditions = [
        AIAgent.is_system.is_(False),
        AIAgent.is_enabled.is_(True),
    ]
    if not is_admin:
        if not (user_name or "").strip():
            return []
        conditions.append(AIAgent.created_by == user_name)

    stmt = select(AIAgent).where(*conditions)
    return list((await session.execute(stmt)).scalars().all())


async def filter_delegable_agents(
    session: Any,
    agents: Iterable[Any],
    *,
    user_id: int | str | None,
    is_admin: bool,
    user_name: str | None,
    current_agent_id: str | None,
    allow_personal: bool = False,
) -> List[Any]:
    """权限层过滤。

    系统级要求 ``agent:<id>`` 显式授权（走 PermissionService）；用户自建要求
    ``created_by`` 是本人。``allow_personal=False`` 时自建智能体一律不进结果——
    这是未配置白名单时的历史行为，自建只有被显式写进白名单才「开通」。

    刻意**不**在这里排除 ``is_expert_team_lead``（专家团主专家）：智能委派（routingMode
    为 auto 时由主助手发起）面对的是「一个智能体」，团主被委派进来后因
    ``MAX_DELEGATION_DEPTH = 1`` 无法再调度自己的成员，此时他就是一个普通专家——
    这是设计语义，不是漏洞。要用团的完整能力得由用户在输入框选定团主（深度 0 起步）；
    白名单里把团主选为子专家也是合法用法（它在别处就是普通专才），此时提示词会按
    深度改口为「只能用个人能力」，不会推它去撞 depth_exceeded。因此**别在这里补一道
    排除**：那会把「未配置白名单 = 系统级全量」和「显式白名单」两个口径同时改窄，
    且没有任何界面提示。

    但**主助手（main）必须排除**，这与团主专家完全相反：它不是「另一个专家」，而是
    整个系统的兜底入口，被委派进来时深度已是 1、自身又被隐式挂了委派工具，只会撞
    ``depth_exceeded``；语义上也只是把问题丢回万金油。见 ``is_main_general_agent_target``。
    排除放在权限层（而不是候选加载处），是为了让「未配置白名单」和「白名单里写了 main」
    两条路径都收敛到同一结果。
    """
    candidates_list = list(agents or [])
    # 批量预取用户权限集合，消除循环内对每个无权限系统智能体的 N+1 查库。
    # 若 can_delegate_to_agent 已被单测 monkeypatch，则回落到逐条调用保持兼容
    # （下面靠 `is` 身份判定识别替身；任何模块级包装都会让它退回慢路径，方向安全）。
    #
    # 注意：这里会把 roles 里的 admin 提升为 effective_is_admin，与
    # PermissionService.check_permission 的 "admins bypass" 同口径——原实现只信
    # 调用方传入的 is_admin，遇到 user_info 缺 role 的调用方会漏掉管理员应有的全量授权。
    permitted_system_ids: Optional[set[str]] = None
    effective_is_admin = bool(is_admin)
    has_system_candidate = any(bool(getattr(a, "is_system", False)) for a in candidates_list)
    has_other_personal_candidate = bool(allow_personal) and any(
        not bool(getattr(a, "is_system", False))
        and (not user_name or str(getattr(a, "created_by", "") or "") != str(user_name))
        for a in candidates_list
    )
    if (
        not effective_is_admin
        and user_id
        and can_delegate_to_agent is _DEFAULT_CAN_DELEGATE_TO_AGENT
        and not _permission_chain_stubbed()
        and (has_system_candidate or has_other_personal_candidate)
    ):
        try:
            perm_service = PermissionService(session)
            if hasattr(perm_service, "get_user_permissions"):
                perms = await perm_service.get_user_permissions(int(user_id))
                if "admin" in (getattr(perms, "roles", None) or []):
                    effective_is_admin = True
                elif has_system_candidate:
                    perms_obj = getattr(perms, "permissions", None)
                    permitted_system_ids = {
                        str(aid)
                        for aid in (getattr(perms_obj, "agents", None) or [])
                        if aid
                    }
        except Exception:
            logger.debug(
                "[agent_delegate_tool] Batch permission preload failed; falling back to per-agent check",
                exc_info=True,
            )
            permitted_system_ids = None

    delegable: List[Any] = []
    for agent in candidates_list:
        if not getattr(agent, "is_enabled", False):
            continue
        if is_main_general_agent_target(agent):
            continue
        is_system = bool(getattr(agent, "is_system", False))
        if not is_system and not allow_personal:
            continue
        agent_id = str(getattr(agent, "id", "") or "")
        if current_agent_id and agent_id == str(current_agent_id):
            continue
        if is_system:
            if effective_is_admin or not user_id:
                delegable.append(agent)
                continue
            if permitted_system_ids is not None:
                if agent_id in permitted_system_ids:
                    delegable.append(agent)
                continue
            if await can_delegate_to_agent(
                session,
                user_id=user_id,
                is_admin=effective_is_admin,
                target_agent_id=agent_id,
            ):
                delegable.append(agent)
            continue
        # 自建：管理员可跨人配置，普通用户只认本人创建的（分享是副本语义，
        # 对方接受后 created_by 就是他自己，天然满足）。
        created_by = str(getattr(agent, "created_by", "") or "")
        if effective_is_admin or (user_name and created_by == str(user_name)):
            delegable.append(agent)
    return delegable


async def filter_delegable_system_agents(
    session: Any,
    agents: Iterable[Any],
    *,
    user_id: int | str | None,
    is_admin: bool,
    current_agent_id: str | None,
) -> List[Any]:
    """系统级专用过滤（历史入口，保留供旧调用方使用）。"""
    return await filter_delegable_agents(
        session,
        agents,
        user_id=user_id,
        is_admin=is_admin,
        user_name=None,
        current_agent_id=current_agent_id,
        allow_personal=False,
    )



#: 通讯录专长摘要中忽略的通用/内置基础工具（保留能区分业务专长的工具与 MCP 服务名）。
_GENERIC_HINT_IGNORED_TOOLS = frozenset({
    "sub_agent_call",
    "sub_agent_batch_call",
    "todo_write",
    "memory_search",
    "fetch_user_long_term_memory",
    "update_user_preference",
    "get_myinfo",
    "get_current_model",
    "session_status",
    "get_runtime_capabilities",
    "ask_user_question",
    "request_user_confirmation",
    "list_available_agents",
    "list_available_skills",
    "read_skill_instruction",
    "list_accessible_datasets",
    "list_accessible_knowledge_bases",
    "list_accessible_directories",
    "directory_tree_navigator",
    "publish_generated_file",
})


def _build_agent_delegation_hint(
    agent: Any,
    *,
    tools: Iterable[Any] | None = None,
    engine_config: Optional[Dict[str, Any]] = None,
) -> str:
    """从已加载的智能体与发布版本工具中提炼紧凑专长摘要（零额外查库）。"""
    parts: List[str] = []
    engine_type = str(getattr(agent, "engine_type", None) or "").strip().upper()
    if engine_type in {"RAGFLOW", "OPENCLAW"}:
        parts.append(f"外部引擎:{engine_type}")

    cfg = engine_config if isinstance(engine_config, dict) else (getattr(agent, "engine_config", None) or {})
    if isinstance(cfg, dict):
        kb_ids = [v for v in (cfg.get("dataset_ids") or []) if str(v or "").strip()]
        if kb_ids:
            parts.append(f"绑定{len(kb_ids)}个知识库")

    try:
        from app.services.ai.metadata_dataset_scope import extract_bound_metadata_dataset_ids

        bound_ds_ids = extract_bound_metadata_dataset_ids(tools)
        if bound_ds_ids:
            parts.append(f"绑定{len(bound_ds_ids)}个数据集")
    except Exception:
        pass

    specialized: List[str] = []
    seen_special: set[str] = set()
    for item in tools or []:
        if isinstance(item, dict) and item.get("enabled", True) is False:
            continue
        if hasattr(item, "enabled") and getattr(item, "enabled", True) is False:
            continue
        raw_name = _configured_tool_name(item).strip()
        if not raw_name or raw_name in _GENERIC_HINT_IGNORED_TOOLS:
            continue
        if ":" in raw_name:
            server = raw_name.split(":", 1)[0].strip()
            label = f"MCP:{server}" if server else raw_name
        else:
            label = raw_name
        if label not in seen_special:
            seen_special.add(label)
            specialized.append(label)
            if len(specialized) >= 4:
                break
    if specialized:
        parts.append("工具:" + "/".join(specialized))

    return "；".join(parts)


def _attach_delegation_hint(agent: Any, hint: str) -> None:
    if not hint:
        return
    try:
        setattr(agent, "_delegation_hint", hint)
    except Exception:
        pass


async def _filter_ready_delegable_agents(session: Any, agents: Iterable[Any]) -> List[Any]:
    """就绪层过滤：必须有可加载的发布版本，且主类型所需资源/工具齐全。

    与候选来源解耦——系统级候选和「白名单点名」的候选走同一套就绪判定，
    否则白名单里的自建智能体会绕过发布版本检查，委派到半残配置上。
    """
    import json
    from app.services.ai.agent_readiness import evaluate_agent_readiness
    from app.services.ai.agent_types import resolve_agent_type
    from app.services.ai.knowledge_utils import load_system_default_dataset_ids

    permitted = list(agents or [])
    if not permitted:
        return []

    # 系统级默认知识库数据集：KNOWLEDGE_BASE 类型智能体未显式绑定时的运行时兜底，
    # 就绪判定必须认同一口径，否则内置「知识库助手」会出现"能用但不能委派"。
    default_dataset_ids = await load_system_default_dataset_ids()

    # 批量读取本地专家的最新发布版本，消除 N 次串行 DB 查询
    local_agents = [
        a for a in permitted
        if getattr(a, "engine_type", None) not in ("RAGFLOW", "OPENCLAW")
    ]
    local_agent_ids = [str(getattr(a, "id", "") or "") for a in local_agents if getattr(a, "id", None)]

    published_versions: Optional[Dict[str, Any]] = {}
    if local_agent_ids and hasattr(AgentManagerService, "_latest_published_versions_by_agent"):
        try:
            published_versions = await AgentManagerService._latest_published_versions_by_agent(
                session, local_agent_ids
            )
        except Exception as exc:
            logger.debug("[agent_delegate_tool] Batch version load fallback: %s", exc)
            published_versions = None
    elif local_agent_ids:
        published_versions = None

    runnable: List[Any] = []
    skipped_readiness_reasons: List[str] = []
    for agent in permitted:
        if not getattr(agent, "is_enabled", True):
            continue

        agent_id = str(getattr(agent, "id", "") or "")
        agent_slug = str(getattr(agent, "name", "") or "")
        agent_type = resolve_agent_type(agent)
        engine_type = getattr(agent, "engine_type", None)

        if engine_type in ("RAGFLOW", "OPENCLAW"):
            readiness = evaluate_agent_readiness(
                agent_type=agent_type,
                capabilities=getattr(agent, "capabilities", None) or [],
                engine_config=getattr(agent, "engine_config", None) or {},
                tools=[],
                has_published_version=True,
                default_dataset_ids=default_dataset_ids,
            )
            if readiness.ready:
                _attach_delegation_hint(
                    agent,
                    _build_agent_delegation_hint(
                        agent,
                        tools=[],
                        engine_config=getattr(agent, "engine_config", None) or {},
                    ),
                )
                runnable.append(agent)
            else:
                skipped_readiness_reasons.append(f"{agent_slug or agent_id}(external:{readiness.missing})")
            continue

        if published_versions is not None:
            version = published_versions.get(agent_id)
            if not version:
                skipped_readiness_reasons.append(f"{agent_slug or agent_id}(no_published_version)")
                continue
            tools_list = getattr(version, "tools", None) or []
            if isinstance(tools_list, str):
                try:
                    tools_list = json.loads(tools_list)
                except Exception:
                    tools_list = []
            readiness = evaluate_agent_readiness(
                agent_type=agent_type,
                # 关键：capabilities / engine_config 只存在于 ai_agents，版本表没有这两列。
                # 早期实现从 version 上 getattr 取，恒为 {}，导致 KNOWLEDGE_BASE 类型
                # 永远缺 knowledge_base_binding、永远无法被委派。
                capabilities=getattr(agent, "capabilities", None) or [],
                engine_config=getattr(agent, "engine_config", None) or {},
                tools=tools_list or [],
                has_published_version=True,
                default_dataset_ids=default_dataset_ids,
            )
            if readiness.ready:
                _attach_delegation_hint(
                    agent,
                    _build_agent_delegation_hint(
                        agent,
                        tools=tools_list or [],
                        engine_config=getattr(agent, "engine_config", None) or {},
                    ),
                )
                runnable.append(agent)
            else:
                skipped_readiness_reasons.append(f"{agent_slug or agent_id}({readiness.missing})")
        else:
            # Fallback 逐个加载配置
            config = await AgentManagerService.get_active_agent_config(
                session,
                agent_id=agent_id,
            )
            if not config:
                skipped_readiness_reasons.append(f"{agent_slug or agent_id}(no_active_config)")
                continue
            readiness = evaluate_agent_readiness(
                agent_type=agent_type,
                capabilities=config.capabilities,
                engine_config=config.engine_config,
                tools=config.tools,
                has_published_version=True,
                default_dataset_ids=default_dataset_ids,
            )
            if readiness.ready:
                _attach_delegation_hint(
                    agent,
                    _build_agent_delegation_hint(
                        agent,
                        tools=config.tools,
                        engine_config=config.engine_config,
                    ),
                )
                runnable.append(agent)
            else:
                skipped_readiness_reasons.append(f"{agent_slug or agent_id}({readiness.missing})")

    if skipped_readiness_reasons:
        logger.debug(
            "[DelegationReadiness] 本轮跳过 %d 个未就绪智能体: %s",
            len(skipped_readiness_reasons),
            ", ".join(skipped_readiness_reasons),
        )

    return sorted(
        runnable,
        key=lambda agent: (
            -int(getattr(agent, "sort_order", 0) or 0),
            str(getattr(agent, "id", "") or ""),
        ),
    )


async def resolve_runnable_delegable_system_agents(
    session: Any,
    agents: Iterable[Any],
    *,
    user_id: int | str | None,
    is_admin: bool,
    current_agent_id: str | None,
) -> List[Any]:
    """Return permitted system agents that have a loadable, ready runtime."""
    permitted = await filter_delegable_system_agents(
        session,
        agents,
        user_id=user_id,
        is_admin=is_admin,
        current_agent_id=current_agent_id,
    )
    return await _filter_ready_delegable_agents(session, permitted)


async def resolve_accessible_agents_for_user(
    session: Any,
    *,
    user_id: int | str | None,
    is_admin: bool,
    user_name: str | None = None,
) -> List[Any]:
    """「这个用户能碰到哪些智能体」，与当前智能体的委派工具/白名单**无关**。

    必须和「我能委派哪些」分开：用户问「我有那些智能体权限」问的是授权，
    不该因为当前这个智能体没装委派工具就答成 0 个。后者由
    ``resolve_delegable_agent_stages`` 在前面再叠一层工具与名单。
    """
    system_agents = await load_delegable_system_agent_candidates(session)
    personal_agents = await load_accessible_personal_agents(
        session,
        user_name=user_name,
        is_admin=is_admin,
    )
    return await filter_delegable_agents(
        session,
        list(system_agents) + list(personal_agents),
        user_id=user_id,
        is_admin=is_admin,
        user_name=user_name,
        # 传 None 表示不剔除自身，由调用方用 is_current 标注。
        current_agent_id=None,
        allow_personal=True,
    )


async def resolve_delegable_agent_stages(
    session: Any,
    *,
    user_id: int | str | None,
    is_admin: bool,
    user_name: str | None = None,
    current_agent_id: str | None = None,
    allowlist_configured: bool = False,
    allowlist: Optional[Iterable[str]] = None,
) -> tuple[List[Any], List[Any], List[Any]]:
    """按「白名单 → 权限 → 就绪」三段过滤，返回三层结果。

    返回 ``(名单层候选, 权限层通过, 就绪层可用)``。``sub_agent_call`` 需要中间层
    才能把「不在名单」和「无权限」区分成不同错误码，因此这里不做封装；对外统一
    用 ``resolve_effective_delegable_agents`` 取第三层，保证三处消费方同源。
    """
    if allowlist_configured:
        agent_ids = [str(a or "").strip() for a in (allowlist or []) if str(a or "").strip()]
        # 显式清空：任何智能体都不许委派，不必再查库
        candidates = await load_agents_by_delegation_ids(session, agent_ids) if agent_ids else []
    else:
        candidates = await load_delegable_system_agent_candidates(session)

    permitted = await filter_delegable_agents(
        session,
        candidates,
        user_id=user_id,
        is_admin=is_admin,
        user_name=user_name,
        current_agent_id=current_agent_id,
        allow_personal=allowlist_configured,
    )
    ready = await _filter_ready_delegable_agents(session, permitted)
    return candidates, permitted, ready


async def resolve_effective_delegable_agents(
    session: Any,
    *,
    user_id: int | str | None,
    is_admin: bool,
    user_name: str | None = None,
    current_agent_id: str | None = None,
    allowlist_configured: bool = False,
    allowlist: Optional[Iterable[str]] = None,
) -> List[Any]:
    """本次请求**真正可委派**的智能体集合：白名单 ∧ 权限 ∧ 就绪。

    这是委派链的**唯一出口**，三处消费方必须都走它，否则会出现
    「通讯录列了 A → 模型调 A → 被白名单挡掉」的事故：
    1. ``sub_agent_call`` / ``sub_agent_batch_call`` 的运行时校验；
    2. ``build_sub_agents_context`` 注入的可委派通讯录；
    3. ``list_available_agents`` 目录工具。

    ``allowlist_configured`` 为 False 时保持历史口径（仅系统级）；为 True 时以名单
    为准，名单里的自建智能体才「开通」。
    """
    _, _, ready = await resolve_delegable_agent_stages(
        session,
        user_id=user_id,
        is_admin=is_admin,
        user_name=user_name,
        current_agent_id=current_agent_id,
        allowlist_configured=allowlist_configured,
        allowlist=allowlist,
    )
    return ready



def delegable_agent_name_aliases(agents: Iterable[Any]) -> set[str]:
    aliases: set[str] = set()
    for agent in agents or []:
        name = getattr(agent, "name", None)
        if name:
            name_str = str(name)
            aliases.add(name_str)
            aliases.add(name_str.replace("_", "-"))
            aliases.add(name_str.replace("-", "_"))
        display_name = getattr(agent, "display_name", None)
        if display_name:
            aliases.add(str(display_name))
    return aliases


def delegable_agent_alias_map(agents: Iterable[Any]) -> Dict[str, str]:
    """别名 → 规范英文 `agent.name` 的映射（同一智能体多别名指向同一身份）。

    显式点名识别必须按**身份**去重：`chat-bi`、`chat_bi`、中文展示名三个别名都指向
    同一个智能体，若按别名串去重，「让 chat-bi 查一下」会被误判成两个目标，进而
    强推 `sub_agent_batch_call` 对同一专家重复派发（一路还会被同轮同问去重拦掉）。
    """
    mapping: Dict[str, str] = {}
    for agent in agents or []:
        canonical = str(getattr(agent, "name", None) or "").strip()
        if not canonical:
            continue
        for alias in delegable_agent_name_aliases([agent]):
            if alias:
                mapping.setdefault(alias, canonical)
    return mapping


def finalize_delegation_output(
    full_output: str,
    *,
    max_chars: int = DEFAULT_DELEGATION_RESULT_MAX_CHARS,
) -> str:
    return finalize_delegation_result(full_output, max_chars=max_chars).to_tool_text()


def finalize_delegation_result(
    full_output: str,
    *,
    target_agent_id: str | None = None,
    target_agent_name: str | None = None,
    capability: str | None = None,
    max_chars: int = DEFAULT_DELEGATION_RESULT_MAX_CHARS,
    run_id: str | None = None,
    parent_trace_id: str | None = None,
    parent_conversation_id: str | None = None,
    child_trace_id: str | None = None,
    child_session_id: str | None = None,
    structured: dict[str, Any] | None = None,
    status: SubAgentResultStatus | None = None,
) -> SubAgentResult:
    """Create a typed result after output cleaning and size limiting."""
    cleaned_output = clean_sub_agent_output(full_output)
    if not cleaned_output.strip():
        if structured is not None:
            cleaned_output = json.dumps(structured, ensure_ascii=False)
        elif status is SubAgentResultStatus.NEEDS_USER_INPUT:
            # 子代理在等用户回答：正文为空是正常态，不能写成 EMPTY，
            # 否则父会以为它没干活，进而重复委派或替用户编答案。
            return SubAgentResult(
                status=SubAgentResultStatus.NEEDS_USER_INPUT,
                target_agent_id=target_agent_id,
                target_agent_name=target_agent_name,
                content=NEEDS_USER_INPUT_SUB_AGENT_RESULT_MESSAGE,
                capability=capability,
                run_id=run_id,
                parent_trace_id=parent_trace_id,
                parent_conversation_id=parent_conversation_id,
                child_trace_id=child_trace_id,
                child_session_id=child_session_id,
            )
        else:
            return SubAgentResult(
                status=SubAgentResultStatus.EMPTY,
                target_agent_id=target_agent_id,
                target_agent_name=target_agent_name,
                content=EMPTY_DELEGATION_RESULT_MESSAGE,
                capability=capability,
                run_id=run_id,
                parent_trace_id=parent_trace_id,
                parent_conversation_id=parent_conversation_id,
                child_trace_id=child_trace_id,
                child_session_id=child_session_id,
            )
    if len(cleaned_output) > max_chars:
        cleaned_output = (
            cleaned_output[:max_chars]
            + "\n\n...[因数据量过大，子代理回复已被系统自动截断]"
        )
        return SubAgentResult(
            status=SubAgentResultStatus.COMPLETED,
            target_agent_id=target_agent_id,
            target_agent_name=target_agent_name,
            content=cleaned_output,
            truncated=True,
            capability=capability,
            run_id=run_id,
            parent_trace_id=parent_trace_id,
            parent_conversation_id=parent_conversation_id,
            child_trace_id=child_trace_id,
            child_session_id=child_session_id,
            structured=structured,
        )
    return SubAgentResult(
        status=SubAgentResultStatus.COMPLETED,
        target_agent_id=target_agent_id,
        target_agent_name=target_agent_name,
        content=cleaned_output,
        capability=capability,
        run_id=run_id,
        parent_trace_id=parent_trace_id,
        parent_conversation_id=parent_conversation_id,
        child_trace_id=child_trace_id,
        child_session_id=child_session_id,
        structured=structured,
    )


async def _resolve_delegation_timeout_seconds() -> float:
    from app.services.ai.runtime.agentscope.tool_timeout import (
        get_active_tool_timeout_seconds,
        load_agent_max_toolcall_timeout,
        parse_agent_version_toolcall_timeout,
    )

    active_timeout = get_active_tool_timeout_seconds()
    if active_timeout is not None and active_timeout > 0:
        return float(active_timeout)

    current_context = get_current_agent_context()
    snapshot = getattr(current_context, "agent_max_toolcall_timeout_seconds", None) if current_context else None
    if snapshot is not None:
        parsed_version_timeout = parse_agent_version_toolcall_timeout(snapshot)
        if parsed_version_timeout is not None:
            return parsed_version_timeout

    return await load_agent_max_toolcall_timeout()


async def _resolve_delegation_result_max_chars() -> int:
    try:
        from app.services.config_service import ConfigService

        raw = await ConfigService.get(
            "sub_agent_delegation_result_max_chars",
            str(DEFAULT_DELEGATION_RESULT_MAX_CHARS),
        )
        return max(500, int(raw))
    except Exception:  # noqa: BLE001 - Redis/配置异常时回退默认值，不能打挂委派
        logger.debug("读取 sub_agent_delegation_result_max_chars 失败，沿用默认值", exc_info=True)
        return DEFAULT_DELEGATION_RESULT_MAX_CHARS


async def _persist_delegated_user_question(
    main_ctx: AgentContext,
    chunk: Dict[str, Any],
    sub_display_name: str,
    run_id: str,
) -> str | None:
    """把子代理的提问登记到**父会话**，返回错误说明（None 表示成功）。

    子代理跑在 ``child_session_{run_id}`` 上，用户回答的回执是按父会话校验的；
    若原样登记在子会话下，回执必然查不到、卡片也就永远等不到答案。
    """
    conversation_id = str(main_ctx.conversation_id or "").strip()
    if main_ctx.user_id is None or not conversation_id:
        return "委派子智能体的提问无法登记到主会话（缺少用户或会话标识）。"

    # UserQuestionStore 每个会话只有一个 active 槽位：batch 里两个子代理同时发卡，
    # 后登记的会把先登记的标成 superseded，用户只看到最后一张、前面几张被静默吃掉。
    # 这里用本轮共享标记保证同一时刻只放行一张。
    pending = main_ctx.delegation_pending_questions
    existing_run_id = next(iter(pending), None)
    if existing_run_id and existing_run_id != run_id:
        logger.info(
            "[Delegation] 已有委派 %s 占用提问卡，拒绝 %s 的并发提问",
            existing_run_id,
            run_id,
        )
        return (
            "本轮已有另一个子智能体在向用户提问，同一时刻只允许一张提问卡。"
            "请把你要确认的点写进结论，等当前问题答完后再重新委派。"
        )
    pending[run_id] = "pending"

    from app.services.ai.user_question import persist_user_question_event

    event = dict(chunk)
    event["source_agent_display_name"] = sub_display_name
    try:
        await persist_user_question_event(
            event=event,
            user_id=main_ctx.user_id,
            conversation_id=conversation_id,
        )
    except Exception:  # noqa: BLE001 - 登记失败要显式上报，不能静默丢卡
        logger.exception("[Delegation] 登记子智能体提问到父会话失败")
        pending.pop(run_id, None)
        return "委派子智能体的提问无法登记到主会话，请稍后重试。"
    return None


async def _consume_sub_agent_stream(
    sub_stream: Any,
    *,
    main_ctx: AgentContext,
    sub_display_name: str,
    structured_result: Dict[str, Any] | None = None,
    subagent_metadata: Dict[str, Any] | None = None,
    run_id: str = "",
    out_state: Dict[str, Any] | None = None,
) -> Tuple[str, str | None]:
    """消费子代理流，返回 (正文, 中断类型或 None)。"""
    full_output = ""
    interrupt_type: str | None = None

    reasoning_buffer: list[str] = []
    reasoning_seq = 0

    async def flush_subagent_reasoning() -> None:
        """把攒下的子代理思考作为**一条折叠日志**投给父会话。

        三条边界（缺一条都会踩坑）：
        1. 不并进 `full_output`——reasoning 帧逐 token 累积，很容易顶到委派结果上限，
           真正的结论反而被截掉；
        2. 不并进父会话正文——那会让父智能体的回答里混进子代理的推理；
        3. 走 `log` 帧、带上 `subagent` 元数据，前端会把它挂进**子代理容器**里，
           默认折叠，想看才展开。这样既不占屏，也把「这是子代理想的」和主代理区分开。
        """
        nonlocal reasoning_seq
        text = "".join(reasoning_buffer).strip()
        reasoning_buffer.clear()
        if not text or main_ctx.event_queue is None:
            return
        if len(text) > DELEGATION_SUBAGENT_REASONING_MAX_CHARS:
            text = text[:DELEGATION_SUBAGENT_REASONING_MAX_CHARS] + "\n\n…（思考过长，已截断）"
        reasoning_seq += 1
        payload: Dict[str, Any] = {
            "type": "log",
            "id": f"subagent_reasoning:{run_id or sub_display_name}:{reasoning_seq}",
            "title": f"[{sub_display_name}] 子代理思考",
            "details": text,
            "status": "success",
            "category": "reasoning",
            "reasoning": True,
        }
        if subagent_metadata is not None:
            payload["subagent"] = dict(subagent_metadata)
        await main_ctx.event_queue.put(payload)

    async for chunk in sub_stream:
        chunk_type = str(chunk.get("type") or "")
        # 任何非思考帧到达，先把攒下的思考落一次：思考轮次之间夹着工具调用，
        # 不在这里落，多轮思考会粘成一大坨、前面的轮次全被后面的覆盖。
        if chunk_type not in {"reasoning_content", "thinking"}:
            await flush_subagent_reasoning()
        if structured_result is not None and isinstance(chunk.get("structured"), dict):
            structured_result["value"] = chunk["structured"]
        if chunk_type == "tool_progress":
            # 进度是瞬态装饰：按 tool_call_id 定位主聊天里**已存在**的工具卡。
            # 必须在这里拦下且放在正文提取之前 —— 进度帧带 ``message``（进度文案），
            # 而 ``_extract_delegation_text`` 恰好会读 ``message``，漏过去就会把
            # 「检索数据集 3/10」拼成子代理的最终回答。
            if main_ctx.event_queue:
                await main_ctx.event_queue.put(chunk)
            continue
        if chunk_type in {"reasoning_content", "thinking"}:
            # 思考流不是交付正文：不进 `full_output`（会把结论挤掉）、不进父会话正文。
            # 但它也不是垃圾——用户要能分辨「这段是子代理想的」，所以先攒着，
            # 由 `flush_subagent_reasoning` 作为折叠日志挂到子代理容器里。
            if chunk_type == "reasoning_content":
                delta = str(chunk.get("content") or "")
                if delta:
                    reasoning_buffer.append(delta)
            continue
        if chunk_type == "user_question":
            # 子代理在委派中向用户提问：先登记到父会话，登记成功才把卡片放到主聊天流。
            # 先登记后转发是刻意的——登记失败却把卡发出去，用户答了也回不来，
            # 那是最糟的体验（看着能操作，实际是死的）。
            persist_error = await _persist_delegated_user_question(
                main_ctx, chunk, sub_display_name, run_id=run_id or sub_display_name
            )
            if persist_error:
                full_output = persist_error
                if out_state is not None and "同一时刻只允许一张提问卡" in persist_error:
                    out_state["concurrent_card_rejected"] = True
                interrupt_type = "error"
                break
            # 直接赋值而不是 setdefault：build_user_question_sse 总会输出这个键
            # （缺值是空串），setdefault 永远不会生效，前端就只能显示英文 slug。
            chunk["source_agent_display_name"] = sub_display_name
            if out_state is not None:
                # 把「它问了什么」带回去写进会话缓存：否则续聊时子代理看不到
                # 自己问过这句，很可能把同一个问题再问用户一遍。
                out_state["asked_question"] = str(chunk.get("question") or "").strip()
            if main_ctx.event_queue:
                await main_ctx.event_queue.put(chunk)
            interrupt_type = "user_question"
            logger.info(
                "[Delegation] Sub-agent '%s' asked the user a question; pausing delegation",
                sub_display_name,
            )
            break
        if chunk_type in INTERRUPT_SSE_TYPES:
            interrupt_type = chunk_type
            if chunk_type == "error":
                # 错误事件是终止信号，保留其真实内容供上层工具结果展示；
                # 不能继续把后续正文拼成一次成功委派的输出。
                full_output = _extract_delegation_text(chunk)
                logger.warning(
                    "[Delegation] Sub-agent '%s' interrupted with %s during delegation",
                    sub_display_name,
                    chunk_type,
                )
                break
            if chunk_type == "permission_required":
                # 权限确认必须交回主会话：子智能体没有自己的用户交互面，把事件转发进
                # 父流，确认卡才会在主会话弹出来。这里只「暂停」不「失败」——挂起快照
                # 已在子流内部登记（TTL 内有效），用户点选后由父专家 resume 继续。
                #
                # 但同一时刻只能放行一张：前端 pendingPermission 是单槽字段，batch 里
                # 两个子代理同时要授权时，后到的会直接覆盖前一张卡，前一个子代理就
                # 永远拿不到授权、挂死在内部子会话里。让后到的明确失败，父专家至少
                # 能看到原因并重新委派。
                permission_run_key = str(
                    (subagent_metadata or {}).get("run_id") or sub_display_name
                )
                occupied_permission = next(
                    iter(main_ctx.delegation_pending_permissions), None
                )
                if occupied_permission and occupied_permission != permission_run_key:
                    full_output = (
                        "本轮已有另一个子智能体在等待工具授权，同一时刻只允许一张审批卡。"
                        "请等当前授权完成后再重新委派，或改用不需要授权的操作。"
                    )
                    if out_state is not None:
                        out_state["concurrent_card_rejected"] = True
                    # 必须按 error 终止（与并发提问卡被拒同口径），否则下游会丢弃上述
                    # 原因文案，反而谎称「已弹出审批卡等待点选」并计入 waiting_user_count。
                    interrupt_type = "error"
                    logger.info(
                        "[Delegation] 已有委派 %s 占用审批卡，拒绝 %s 的并发审批请求",
                        occupied_permission,
                        permission_run_key,
                    )
                    break
                main_ctx.delegation_pending_permissions[permission_run_key] = "pending"
                chunk["source_agent_display_name"] = sub_display_name
                if subagent_metadata is not None:
                    chunk["subagent"] = dict(subagent_metadata)
                if main_ctx.event_queue:
                    try:
                        await main_ctx.event_queue.put(chunk)
                    except Exception:
                        main_ctx.delegation_pending_permissions.pop(permission_run_key, None)
                        logger.exception("[Delegation] 转发子智能体工具授权事件到父会话失败")
                        full_output = "委派子智能体的工具授权请求无法转发到主会话，请稍后重试。"
                        interrupt_type = "error"
                        break
                logger.info(
                    "[Delegation] Sub-agent '%s' is waiting for tool permission; "
                    "confirmation card forwarded to parent session",
                    sub_display_name,
                )
                break
            logger.warning(
                "[Delegation] Sub-agent '%s' interrupted with %s during delegation",
                sub_display_name,
                chunk_type,
            )
            break

        if chunk_type in {"process_narration", "process_narration_commit"}:
            # 委派对主聊天只穿透工具日志，不转发子代理过程旁白。
            # 旁白若计入工具结果，会与随后的 promote/正文重复。
            continue

        if chunk_type == "retraction":
            # 兼容旧流：retraction 用新正文整体替换已积累内容。
            full_output = str(chunk.get("content") or "")
            continue

        text = _extract_delegation_text(chunk)
        if text:
            full_output += text
        elif chunk_type == "log" and main_ctx.event_queue:
            title = chunk.get("title", "")
            chunk["title"] = f"[{sub_display_name}] {title}"
            if subagent_metadata is not None:
                chunk["subagent"] = dict(subagent_metadata)
            await main_ctx.event_queue.put(chunk)
        elif chunk_type in {"browser_session", "browser_refresh"} and main_ctx.event_queue:
            sub_session_id = chunk.get("session_id")
            if sub_session_id:
                main_ctx.browser_session_id = str(sub_session_id)
            await main_ctx.event_queue.put(chunk)
        elif chunk_type == "citation" and main_ctx.event_queue:
            # 引用详情必须原样穿透到主聊天流：它不属于委派正文
            # （_extract_delegation_text 只认 content/text/message），不在这里转发就会被
            # 静默丢弃，主助手回答里的 [ID:n] 便没有任何切片可展开——这正是
            # 「委派后引用列表整块消失、点序号只提示引用详情加载中」的根因。
            await main_ctx.event_queue.put(chunk)

    # 收尾兜底：最后一段思考后面可能没有任何帧，不落就会丢。
    await flush_subagent_reasoning()

    return full_output, interrupt_type


@tool
async def sub_agent_call(
    agent_name: str,
    query: str,
    max_depth: int | None = None,
    tool_filter: list[str] | None = None,
    output_schema: dict[str, Any] | None = None,
    resume: bool = False,
    context_summary: str | None = None,
) -> str:
    """委派其他专有子智能体执行特定任务（如查数、查手册）。禁止未调用本工具就编造数据或流程。

    Args:
        agent_name: 目标子智能体的英文名称标识（如 data-agent，knowledge-base）
        query: 委派的具体任务指令或查询词（须完成指代消解，写清完整实体与诉求）
        resume: 是否接着该子智能体上一轮的会话继续，默认 false。仅当本轮已经成功委派过
            同一个 agent_name、且需要补充条件或追问时才设为 true；首次委派、换问题重查
            都保持 false。无可用会话时会自动降级为全新会话。注意每轮对同一个子智能体的
            续聊次数有上限（由系统配置决定，通常只有 1-2 次）：达到上限后不要再追问，
            请基于已有结果直接回答；此时「换问题重查」的额度通常也已用完。
        context_summary: 可选。父会话中与本子任务相关的精简背景约束（如前文约定的时间范围、
            业务口径、筛选条件或格式要求），帮助子智能体在隔离上下文中准确理解任务，无需把整段历史原样拷贝。
            若需更换查询条件重新委派，请直接体现在 query 中，勿仅改写本字段重复调用同一问题。
    """
    # 每次委派前同步一次上限配置（ConfigService 自带 Redis + 60s 内存缓存，代价可忽略）。
    # 放在上下文检查之前：纯配置读取，不依赖执行上下文。
    await refresh_delegation_limits_from_config()

    main_ctx = get_current_agent_context()
    if not main_ctx:
        return "错误：无法获取当前执行上下文，委派失败。"

    run_id = f"subrun_{uuid.uuid4().hex}"
    parent_trace_id = getattr(main_ctx, "trace_id", None)
    child_depth, depth_error = resolve_delegation_depth(
        main_ctx.delegation_depth,
        max_depth,
    )
    delegation_request = SubAgentRequest(
        target_agent_name=(agent_name or "").strip(),
        query=_normalize_delegation_query(query),
        caller_agent_id=str(main_ctx.agent_id),
        caller_agent_name=str(main_ctx.agent_name),
        delegation_depth=main_ctx.delegation_depth,
        approval_mode=str(
            (main_ctx.permission_options or {}).get("approval_mode") or "ask"
        ),
        run_id=run_id,
        parent_trace_id=parent_trace_id,
        parent_conversation_id=main_ctx.conversation_id,
        max_depth=max_depth,
        tool_filter=list(tool_filter) if tool_filter is not None else None,
        output_schema=output_schema,
    )

    # 1. 嵌套深度检查 (Depth Check)
    if depth_error:
        return SubAgentResult(
            status=SubAgentResultStatus.DEPTH_EXCEEDED,
            target_agent_name=(agent_name or "").strip() or None,
            content=(
                f"错误：检测到多级智能体嵌套委派调用（当前深度 {main_ctx.delegation_depth}），"
                "拒绝执行以防死循环。"
            ),
            run_id=run_id,
            parent_trace_id=parent_trace_id,
            parent_conversation_id=main_ctx.conversation_id,
            error_code=depth_error,
        ).to_tool_text()

    schema_error = validate_structured_schema(output_schema) if output_schema is not None else None
    if schema_error:
        return SubAgentResult(
            status=SubAgentResultStatus.INVALID_OUTPUT,
            target_agent_name=(agent_name or "").strip() or None,
            content=f"错误：output_schema 无效：{schema_error}。",
            run_id=run_id,
            parent_trace_id=parent_trace_id,
            parent_conversation_id=main_ctx.conversation_id,
            error_code="invalid_schema",
        ).to_tool_text()

    # 2. 校验目标智能体是否存在并加载配置
    target_config = None
    async with AsyncSessionLocal() as session:
        # 白名单只在「快照未命中、需要完整三层解析」时才会被用到（含其错误分支的文案），
        # 所以延后到 fallback 分支再查 main 的生效配置：快照命中时 batch 的每一路都能
        # 省掉这次多余的配置查询。
        allowlist_configured = False
        allowlist: Optional[List[str]] = None
        caller_user_name = str((main_ctx.user_dimensions or {}).get("user_name") or "") or None

        # 自委派用上下文里的标识直接比对，不再回查 AIAgent 行：
        # 少一次查询，也不会因为测试替身缺 session.get 而误判。
        requested_key = _normalize_agent_name(agent_name)
        self_keys = {
            _normalize_agent_name(getattr(main_ctx, "agent_name", None)),
            _normalize_agent_name(getattr(main_ctx, "agent_id", None)),
        }
        if requested_key and requested_key in self_keys:
            return SubAgentResult(
                status=SubAgentResultStatus.FAILED,
                target_agent_name=(agent_name or "").strip() or None,
                content="错误：主智能体无法委派调用自身。",
                run_id=run_id,
                parent_trace_id=parent_trace_id,
                parent_conversation_id=main_ctx.conversation_id,
                error_code="self_delegation",
            ).to_tool_text()

        # 主助手是系统兜底入口，不能作为委派目标（候选池已在权限层剔除，这里给出准确原因）。
        # 放在 self 判定之后：main 自己调自己仍然先报 self_delegation。
        if requested_agent_is_main(agent_name):
            return SubAgentResult(
                status=SubAgentResultStatus.FAILED,
                target_agent_name=(agent_name or "").strip() or None,
                content=(
                    "错误：`main`（主助手）是系统兜底入口，不能作为委派目标。"
                    "请从当前可委派的专家智能体中选择；若只是需要通用对话，直接回答用户即可，"
                    "不必委派。"
                ),
                run_id=run_id,
                parent_trace_id=parent_trace_id,
                parent_conversation_id=main_ctx.conversation_id,
                error_code="main_agent_not_delegable",
            ).to_tool_text()

        # 快路径：本轮 AssembleStep 已把「白名单 ∧ 权限 ∧ 就绪」三层结果算好并挂在
        # AgentContext 快照上。命中目标时直接复用，省掉一次全表候选 + 权限 + 全部已发布
        # 版本批量查询（batch 的每一路都会走到这里，串行委派同样受益）。
        # 只在「快照非空且命中」时启用：未命中仍走完整三层解析，保留 not_ready /
        # permission_denied / not_in_allowlist / not_found 的精确错误码。
        snapshot_agents = list(getattr(main_ctx, "delegable_agents_snapshot", None) or [])
        matched_agent = (
            next((a for a in snapshot_agents if _matches_requested_agent(a, agent_name)), None)
            if snapshot_agents
            else None
        )
        candidate_agents: List[Any] = []
        permitted_agents: List[Any] = []
        delegable_agents: List[Any] = []

        if matched_agent is not None:
            # 使用匹配到的正确的英文标识名重新加载配置
            target_config = await AgentManagerService.get_active_agent_config(
                session, agent_name=matched_agent.name
            )
            if not target_config:
                # 快照与生效配置短暂不一致（刚下线 / 切换了发布版本）：回退完整解析，
                # 由后面的错误分支给出准确原因，避免把「未就绪」误报成「未找到」。
                matched_agent = None

        if matched_agent is None:
            # 调度白名单来自「当前智能体生效版本」的工具配置。主助手在运行时会隐式挂载
            # sub_agent_call，只有 tools 里真实存在该项才认白名单，否则一律按未配置处理
            # （= 系统级全量），保证老智能体的行为不变。
            caller_config = await AgentManagerService.get_active_agent_config(
                session, agent_id=str(main_ctx.agent_id)
            )
            # 名单只有一份：串行与批量委派都从 sub_agent_call 读（batch 上的历史字段兜底）。
            allowlist_configured, allowlist = resolve_delegation_allowlist(
                getattr(caller_config, "tools", None) if caller_config else None
            )

            # 三层结果都要：可委派的、通过权限但未就绪的、连权限都没过的，分别对应三种错误。
            candidate_agents, permitted_agents, delegable_agents = await resolve_delegable_agent_stages(
                session,
                user_id=main_ctx.user_id,
                is_admin=main_ctx.is_admin,
                user_name=caller_user_name,
                current_agent_id=main_ctx.agent_id,
                allowlist_configured=allowlist_configured,
                allowlist=allowlist,
            )

            # 名字可能和上下文里的 agent_name 不同（同一智能体被改名、或按别名调用），
            # 所以还要拿候选行按 id 再比一次，否则「调自己」会被当成「无权访问」。
            self_by_candidate = next(
                (a for a in candidate_agents if _matches_requested_agent(a, agent_name)),
                None,
            )
            if self_by_candidate is not None and str(
                getattr(self_by_candidate, "id", "")
            ) == str(main_ctx.agent_id):
                return SubAgentResult(
                    status=SubAgentResultStatus.FAILED,
                    target_agent_name=(agent_name or "").strip() or None,
                    content="错误：主智能体无法委派调用自身。",
                    run_id=run_id,
                    parent_trace_id=parent_trace_id,
                    parent_conversation_id=main_ctx.conversation_id,
                    error_code="self_delegation",
                ).to_tool_text()

            for a in delegable_agents:
                if _matches_requested_agent(a, agent_name):
                    matched_agent = a
                    break

            if matched_agent is not None:
                # 使用匹配到的正确的英文标识名重新加载配置
                target_config = await AgentManagerService.get_active_agent_config(
                    session, agent_name=matched_agent.name
                )

        # [CR Fix] 阻止自委派 (matched_agent.id == main_ctx.agent_id)
        if matched_agent is not None and target_config and str(
            target_config.agent_id
        ) == str(main_ctx.agent_id):
            return SubAgentResult(
                status=SubAgentResultStatus.FAILED,
                target_agent_name=(agent_name or "").strip() or None,
                content="错误：主智能体无法委派调用自身。",
                run_id=run_id,
                parent_trace_id=parent_trace_id,
                parent_conversation_id=main_ctx.conversation_id,
                error_code="self_delegation",
            ).to_tool_text()

        if not target_config:
            unavailable_match = next(
                (a for a in permitted_agents if _matches_requested_agent(a, agent_name)),
                None,
            )
            if unavailable_match is not None:
                return SubAgentResult(
                    status=SubAgentResultStatus.FAILED,
                    target_agent_id=str(getattr(unavailable_match, "id", "") or "") or None,
                    target_agent_name=str(getattr(unavailable_match, "display_name", None) or unavailable_match.name),
                    content=(
                        f"错误：智能体 `{unavailable_match.name}`（{unavailable_match.display_name or unavailable_match.name}）"
                        "当前尚未就绪，缺少可加载的发布版本或主类型所需的资源/工具。"
                        "请完成配置并发布后重试。"
                    ),
                    run_id=run_id,
                    parent_trace_id=parent_trace_id,
                    parent_conversation_id=main_ctx.conversation_id,
                    error_code="agent_not_ready",
                ).to_tool_text()
            # 命中候选池但被权限层挡掉：白名单在内、权限不在；或系统级没有 agent 授权。
            blocked_match = next(
                (a for a in candidate_agents if _matches_requested_agent(a, agent_name)),
                None,
            )
            if blocked_match is not None:
                blocked_display = getattr(blocked_match, "display_name", None) or blocked_match.name
                return SubAgentResult(
                    status=SubAgentResultStatus.PERMISSION_DENIED,
                    target_agent_id=str(getattr(blocked_match, "id", "") or "") or None,
                    target_agent_name=str(blocked_display),
                    content=(
                        f"错误：当前用户无权使用智能体 `{blocked_match.name}`（{blocked_display}）。"
                        "系统级智能体需要管理员在角色权限中授予该智能体的访问权，"
                        "你自己的智能体则须由本人创建。请联系管理员开通后再试。"
                    ),
                    run_id=run_id,
                    parent_trace_id=parent_trace_id,
                    parent_conversation_id=main_ctx.conversation_id,
                    error_code="agent_permission_denied",
                ).to_tool_text()

            # 连候选池都没命中。配置了白名单就明确说「不在名单里」，
            # 这比笼统的 not_found 有用得多——用户能直接去改配置。
            if allowlist_configured:
                available = ", ".join(
                    f"`{a.name}` ({a.display_name or a.name})" for a in delegable_agents
                ) or "（当前名单内没有可用智能体）"
                return SubAgentResult(
                    status=SubAgentResultStatus.FAILED,
                    target_agent_name=(agent_name or "").strip() or None,
                    content=(
                        f"错误：智能体 `{agent_name}` 未被加入本智能体的委派名单，因此不可调用。"
                        f"如确需使用，请在本智能体的 `sub_agent_call` 工具配置「调度范围」中加入它；"
                        f"当前名单内可用：{available}。"
                    ),
                    run_id=run_id,
                    parent_trace_id=parent_trace_id,
                    parent_conversation_id=main_ctx.conversation_id,
                    error_code="agent_not_in_allowlist",
                ).to_tool_text()

            # 无论如何都找不到，只列出当前用户可委派的候选，供模型自我纠错
            candidates = [
                f"`{a.name}` ({a.display_name or a.name})"
                for a in delegable_agents
            ]
            candidates_str = ", ".join(candidates)
            return SubAgentResult(
                status=SubAgentResultStatus.FAILED,
                target_agent_name=(agent_name or "").strip() or None,
                content=(
                    f"错误：未找到名为 '{agent_name}' 的已启用智能体。请重新反思问题，并只能从以下当前可委派的候选智能体列表中选择正确的英文标识 (agent_name) 进行 `sub_agent_call` 调用：{candidates_str}"
                ),
                run_id=run_id,
                parent_trace_id=parent_trace_id,
                parent_conversation_id=main_ctx.conversation_id,
                error_code="agent_not_found",
            ).to_tool_text()

    # 4. 构造子代理独立上下文 (Sandbox Isolation)
    # 续聊时把上一轮缓存拼在最前面；缓存缺失（首次就问、或已被轮次上限挤掉）时
    # 自动降级为全新会话——宁可丢上下文，也不能让子代理拿到半截历史。
    history_cache_key = _normalize_agent_name(
        target_config.agent_name or delegation_request.target_agent_name
    )
    cached_sub_history: List[Dict[str, str]] = []
    if resume:
        cached_sub_history = await _load_sub_session_history(
            main_ctx, agent_key=history_cache_key
        )
        if not cached_sub_history:
            # 降级成事实上的全新会话。必须把 resume 改回 False：否则会白扣一次续聊
            # 额度（默认只有 2 次）、绕过「相同问题不许重复委派」的签名检查，
            # 还会在前端时间线上写一个假的「续聊 #N」把排查带偏。
            resume = False
            logger.info(
                "[Delegation] resume=true 但无可用会话缓存，降级为全新会话 target=%s",
                agent_name,
            )
    normalized_context_summary = (context_summary or "").strip()
    if normalized_context_summary:
        # 限制单次背景摘要长度，避免父助手把整段长历史塞进子上下文
        if len(normalized_context_summary) > 1500:
            normalized_context_summary = normalized_context_summary[:1500].rstrip() + "…"
        effective_sub_query = (
            f"[父会话背景约束]\n{normalized_context_summary}\n\n"
            f"[本轮任务]\n{delegation_request.query}"
        )
    else:
        effective_sub_query = delegation_request.query

    # 续聊拼接必须保持 user/assistant 交替：缓存末条是 user 时（提问轮没记下
    # 自己问了什么），直接再追加一条 user 会拼出连续两条 user，部分网关会直接
    # 400（roles must alternate）。这种情况合并成同一条，语义上也更贴近「一次说清」。
    sub_history = list(cached_sub_history)
    if sub_history and sub_history[-1].get("role") == "user":
        previous_query = str(sub_history[-1].get("content") or "")
        sub_history[-1] = {
            "role": "user",
            "content": f"{previous_query}\n\n{effective_sub_query}".strip(),
        }
    else:
        sub_history.append({"role": "user", "content": effective_sub_query})
    # 读侧也要裁：写侧把缓存裁到上限后，这里又追加了一条 user，实际交给子代理的
    # 历史会多出整整一轮（配置说 3 轮，子代理看到 3.5 轮）。
    max_history_messages = DELEGATION_SESSION_HISTORY_MAX_ROUNDS * 2
    if len(sub_history) > max_history_messages:
        sub_history = sub_history[-max_history_messages:]
        if sub_history and sub_history[0].get("role") == "assistant":
            sub_history = sub_history[1:]
    sub_display_name = target_config.agent_display_name or target_config.agent_name or agent_name
    from app.services.ai.tools.registry import ToolRegistry

    available_tools = list(target_config.tools or [])
    available_tools.extend(ToolRegistry.get_system_implicit_tools())
    resolved_tool_filter, filter_error = resolve_delegation_tool_filter(
        available_tools,
        tool_filter,
    )
    if filter_error:
        return SubAgentResult(
            status=SubAgentResultStatus.PERMISSION_DENIED,
            target_agent_id=str(target_config.agent_id),
            target_agent_name=sub_display_name,
            content="错误：tool_filter 只能选择目标智能体已配置且可用的工具。",
            run_id=run_id,
            parent_trace_id=parent_trace_id,
            parent_conversation_id=main_ctx.conversation_id,
            error_code=filter_error,
        ).to_tool_text()

    repeat_error = _record_delegation_attempt(
        main_ctx,
        agent_name=target_config.agent_name or delegation_request.target_agent_name,
        display_name=sub_display_name,
        # 重复委派签名固定按裸 query 计算，避免仅微调 context_summary 绕过同轮同问去重拦截。
        query=delegation_request.query,
        resume=resume,
    )
    if repeat_error:
        return repeat_error

    child_session_id = f"child_session_{run_id}"

    # [CR Fix] 知识库范围隔离：目标子智能体开启 scope_gate="bound_only" 时严格钉死在
    # 它自己的绑定库，绝不把主上下文的全平台 dataset_ids 或手选库混进去；非 bound_only
    # 场景保持既有合并口径。
    from app.services.ai.knowledge_utils import merge_dataset_id_sources
    from app.services.ai.context_manager import _normalize_rag_params

    raw_target_engine_config = dict(target_config.engine_config or {})
    target_bound_only = (
        str(raw_target_engine_config.get("scope_gate") or "").strip().lower() == "bound_only"
    )
    target_agent_dataset_ids = merge_dataset_id_sources(
        raw_target_engine_config.get("dataset_ids")
    )
    if target_bound_only:
        effective_dataset_ids = list(target_agent_dataset_ids)
        sub_knowledge_dataset_ids: List[str] = []
        sub_current_turn_kb_ids: Optional[List[str]] = []
    else:
        effective_dataset_ids = list(set(main_ctx.dataset_ids or []))
        if target_agent_dataset_ids:
            effective_dataset_ids = merge_dataset_id_sources(
                effective_dataset_ids,
                target_agent_dataset_ids,
            )
        sub_knowledge_dataset_ids = list(main_ctx.knowledge_dataset_ids or [])
        sub_current_turn_kb_ids = (
            list(main_ctx.current_turn_knowledge_dataset_ids)
            if main_ctx.current_turn_knowledge_dataset_ids is not None
            else None
        )

    sub_engine_config = dict(raw_target_engine_config)
    sub_engine_config["dataset_ids"] = effective_dataset_ids
    sub_rag_params = _normalize_rag_params(sub_engine_config)

    sub_permission_options = resolve_delegation_permission_options(main_ctx.permission_options)
    if resolved_tool_filter is not None:
        sub_permission_options["delegation_tool_filter"] = list(resolved_tool_filter)

    child_trace_id = f"sub_{uuid.uuid4().hex[:8]}"
    trace_start_index = len(main_ctx.trace_buffer or [])
    lifecycle_log_id = f"subagent_{run_id}"
    lifecycle_started_at = int(time.time() * 1000)
    delegation_batch = getattr(main_ctx, "delegation_batch", None)
    subagent_metadata = {
        "display_name": sub_display_name,
        "agent_name": target_config.agent_name or agent_name,
        "run_id": run_id,
        "parent_trace_id": parent_trace_id,
        "child_trace_id": child_trace_id,
        "parent_conversation_id": main_ctx.conversation_id,
        "child_session_id": child_session_id,
        "tool_filter": list(resolved_tool_filter) if resolved_tool_filter is not None else None,
        # 续聊标记：前端据此显示「续聊 #N」，排查时也能看出这一轮是接上一轮还是重开。
        "resume": bool(resume),
        "resume_index": (
            main_ctx.delegation_resume_call_counts.get(history_cache_key, 0)
            if resume
            else 0
        ),
    }
    # 并行委派：带上批次键与序号，前端才能把同一批收成一个块并显示「2/3」。
    if isinstance(delegation_batch, dict) and delegation_batch.get("batch_id"):
        subagent_metadata["batch_id"] = str(delegation_batch["batch_id"])
        subagent_metadata["batch_index"] = int(delegation_batch.get("index") or 0)
        subagent_metadata["batch_total"] = int(delegation_batch.get("total") or 1)
    _put_subagent_lifecycle_log(
        main_ctx,
        log_id=lifecycle_log_id,
        metadata=subagent_metadata,
        status="pending",
        details="正在委派子代理处理请求。",
        started_at=lifecycle_started_at,
    )

    # 数据集范围：子智能体自己的工具级绑定优先；没有绑定就继承主上下文。
    # 必须与 schema 检索、执行门禁同一口径，否则委派链路会再次出现
    # 「schema 给 A、执行按主上下文手选的 B 判定」的互斥。
    from app.services.ai.metadata_dataset_scope import (
        extract_bound_metadata_dataset_ids,
    )

    sub_bound_metadata_ids = extract_bound_metadata_dataset_ids(
        getattr(target_config, "tools", None)
    )
    if not sub_bound_metadata_ids:
        sub_bound_metadata_ids = list(main_ctx.bound_metadata_dataset_ids or [])

    # 创建一个专属子上下文，隔离历史，但保留用户信息、附件白名单和 API Key 供子工具鉴权
    sub_ctx = AgentContext(
        agent_id=str(target_config.agent_id),
        agent_name=target_config.agent_name,
        dataset_ids=effective_dataset_ids,
        knowledge_dataset_ids=sub_knowledge_dataset_ids,
        current_turn_knowledge_dataset_ids=sub_current_turn_kb_ids,
        agent_dataset_ids=target_agent_dataset_ids,
        require_explicit_dataset=False,
        engine_type=target_config.engine_type or "LOCAL",
        engine_config=sub_engine_config,
        rag_params=sub_rag_params,
        user_id=main_ctx.user_id,
        # 本轮手选 / 会话固定的元数据集范围必须跟着委派走：子 context 是新建的，
        # 不显式继承就等于「主助手选了数据集、委派出去的专家不受限」，
        # 而 ChatBI 恰好几乎总是通过委派执行。
        metadata_dataset_ids=list(main_ctx.metadata_dataset_ids or []),
        bound_metadata_dataset_ids=sub_bound_metadata_ids,
        authorized_attachment_paths=list(main_ctx.authorized_attachment_paths or []),
        current_turn_attachment_paths=list(main_ctx.current_turn_attachment_paths or []),
        conversation_id=child_session_id,
        parent_conversation_id=main_ctx.conversation_id,
        child_session_id=child_session_id,
        browser_session_id=main_ctx.browser_session_id,
        is_admin=main_ctx.is_admin,
        api_key=main_ctx.api_key,
        user_dimensions=main_ctx.user_dimensions,
        delegation_depth=main_ctx.delegation_depth + 1,  # 深度加 1
        trace_id=child_trace_id,
        parent_trace_id=parent_trace_id,
        agent_max_toolcall_timeout_seconds=main_ctx.agent_max_toolcall_timeout_seconds,
        delegation_run_id=run_id,
        delegation_tool_filter=(
            list(resolved_tool_filter)
            if resolved_tool_filter is not None
            else None
        ),
        trace_buffer=main_ctx.trace_buffer,  # 共用 trace 收集物理步骤
        event_queue=main_ctx.event_queue,  # 传递 event_queue 用于流式穿透
        permission_options=sub_permission_options,
        # 共享主 runner 的事实取证账本，使子智能体工具调用产生的取证凭证回流到主链路。
        # 依赖顺序：主 runner._execute_raw 在调用本工具前必须已完成 ctx.grounding_evidence_ledger 初始化。
        grounding_evidence_ledger=main_ctx.grounding_evidence_ledger,
        # 共享主会话的引用台账。`new_turn_knowledge_citation_ledger` 在 depth>0 时
        # 只在 ctx 上已有实例时沿用，这里不传就等于让子代理另起一套发号空间，
        # 从 [ID:1] 重新开始，与主会话已有的编号撞车。
        knowledge_citation_ledger=main_ctx.knowledge_citation_ledger,
        published_download_urls=main_ctx.published_download_urls,
        skills_custom=bool(getattr(target_config, "skills_custom", False)),
        skills=list(getattr(target_config, "skills", None) or []),
    )
    # Pydantic may copy list fields while validating the model; explicitly keep
    # the same mutable registry so URLs issued by the child flow back to main.
    sub_ctx.published_download_urls = main_ctx.published_download_urls
    # 同理：`trace_buffer=...` 传进构造函数只是 Pydantic 复制的副本，注释声称的
    # 「共用 trace 收集物理步骤」并不成立，子代理写的步骤会落在随后被丢弃的 list 上。
    sub_ctx.trace_buffer = main_ctx.trace_buffer
    if main_ctx.grounding_evidence_ledger is None:
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "[sub_agent_call] grounding_evidence_ledger is None when delegating to sub-agent '%s'. "
            "Evidence receipts from the sub-agent will NOT be recorded in the main runner's ledger. "
            "Ensure the main runner has completed _execute_raw initialization before delegation.",
            agent_name,
        )

    # [CR Fix] 从 main_ctx 还原 user_info 并传给 dispatch，避免 session lock 和维度缺失
    user_info = {
        "user_id": main_ctx.user_id,
        "role": "admin" if main_ctx.is_admin else "user",
        "api_key": main_ctx.api_key,
        "user_name": main_ctx.user_dimensions.get("user_name") if main_ctx.user_dimensions else None,
        "real_name": main_ctx.user_dimensions.get("real_name") if main_ctx.user_dimensions else None,
        # 凭据定位规则可以按 user.email 命中。子代理若跑在独立执行上下文里，
        # ContextVar 不会传过去，只能靠这里显式带；不带就与修复前一样失效。
        "email": main_ctx.user_dimensions.get("email") if main_ctx.user_dimensions else None,
        "dept_code": main_ctx.user_dimensions.get("dept_code") if main_ctx.user_dimensions else None,
        "org_path": main_ctx.user_dimensions.get("org_path") if main_ctx.user_dimensions else None,
        "extra_data": main_ctx.user_dimensions.get("extra_data") if main_ctx.user_dimensions else None,
    } if main_ctx else None

    delegation_timeout = await _resolve_delegation_timeout_seconds()
    result_max_chars = await _resolve_delegation_result_max_chars()
    delegation_request = replace(
        delegation_request,
        capability=next(
            (
                str(capability)
                for capability in (getattr(target_config, "capabilities", None) or [])
                if str(capability) in {"data_query", "knowledge_base"}
            ),
            None,
        ),
        timeout_seconds=delegation_timeout,
        run_id=run_id,
        parent_trace_id=parent_trace_id,
        parent_conversation_id=main_ctx.conversation_id,
        child_session_id=child_session_id,
        max_depth=max_depth,
        tool_filter=list(resolved_tool_filter) if resolved_tool_filter is not None else None,
        output_schema=output_schema,
    )

    # 临时切换到子 Context 运行。execution_options 也要一并保存：
    # 子代理 setup_context 会把它覆盖成 {"delegated_sub_agent": True}，
    # 只恢复 agent_context 会让主智能体在同一 task 的后续轮次被误判成无人值守，
    # 连它自己的业务确认卡、范围确认卡都会被拒。
    # 注意顺序：必须在 dispatch 之前取，子执行器要拿它把本轮数据集范围带过去。
    original_ctx = get_current_agent_context()
    original_execution_options = dict(execution_options_context.get() or {})

    # 外部引擎（如 RAGExecutor）直接读取 self.config.engine_config 而非 sub_ctx，
    # 必须把已按 bound_only / 主上下文归并好的 sub_engine_config 同步到副本上，且不污染原配置。
    dispatch_target_config = (
        target_config.model_copy(update={"engine_config": sub_engine_config})
        if hasattr(target_config, "model_copy")
        else target_config
    )

    sub_executor = await _dispatch_sub_agent_executor(
        dispatch_target_config,
        effective_sub_query,
        sub_history,
        trace_id=child_trace_id,
        trace_buffer=main_ctx.trace_buffer,
        permission_options=sub_permission_options,
        user_info=user_info,
        conversation_id=child_session_id,
        turn_decision=TurnDecision.for_direct_agent_selection(dispatch_target_config),
        parent_execution_options=original_execution_options,
    )

    set_agent_context(sub_ctx)
    # 进入子智能体执行前暂清父级对 sub_agent_call 本身设置的活跃超时上下文，
    # 避免子智能体内的工具误读成父工具的 timeout_seconds；子自己的工具调用时会按需重新设置。
    from app.services.ai.runtime.agentscope.tool_timeout import (
        reset_active_tool_timeout_seconds,
        set_active_tool_timeout_seconds,
    )

    original_tool_timeout_token = set_active_tool_timeout_seconds(None)

    full_output = ""
    structured_holder: Dict[str, Any] = {}
    # 流消费过程中要带回来的附加状态（例如子代理问了什么），随中断结果一起用。
    consume_state: Dict[str, Any] = {}
    sub_stream = None
    interrupt_type: str | None = None

    try:
        sub_stream = sub_executor.execute(sub_history)

        async def consume_stream():
            nonlocal full_output, interrupt_type
            full_output, interrupt_type = await _consume_sub_agent_stream(
                sub_stream,
                main_ctx=main_ctx,
                sub_display_name=sub_display_name,
                structured_result=structured_holder,
                subagent_metadata=subagent_metadata,
                run_id=run_id,
                out_state=consume_state,
            )

        await asyncio.wait_for(consume_stream(), timeout=delegation_timeout)

    except asyncio.TimeoutError:
        timeout_message = (
            f"错误：调用子智能体 '{sub_display_name}' 响应超时（已达 {int(delegation_timeout)} 秒限制）。"
        )
        logger.warning(
            "[Delegation] Sub-agent '%s' timed out after %.0f seconds.",
            agent_name,
            delegation_timeout,
        )
        if main_ctx.event_queue:
            _put_subagent_lifecycle_log(
                main_ctx,
                log_id=lifecycle_log_id,
                metadata=subagent_metadata,
                status="error",
                details=f"子智能体未能在 {int(delegation_timeout)} 秒内返回数据，强制中断并释放资源。",
                started_at=lifecycle_started_at,
            )
        _annotate_subagent_trace(
            main_ctx.trace_buffer or [],
            trace_start_index,
            metadata=subagent_metadata,
            stop_reason=SubAgentStopReason.TIMEOUT.value,
        )
        if resume:
            _rollback_delegation_resume_attempt(
                main_ctx,
                agent_name=target_config.agent_name or delegation_request.target_agent_name,
            )
        else:
            _rollback_delegation_attempt(
                main_ctx,
                agent_name=target_config.agent_name or delegation_request.target_agent_name,
                query=delegation_request.query,
                rollback_agent_count=False,
            )
        return SubAgentResult(
            status=SubAgentResultStatus.TIMEOUT,
            target_agent_id=str(target_config.agent_id),
            target_agent_name=sub_display_name,
            content=timeout_message,
            error_code="timeout",
            capability=delegation_request.capability,
            run_id=run_id,
            parent_trace_id=parent_trace_id,
            parent_conversation_id=main_ctx.conversation_id,
            child_trace_id=child_trace_id,
            child_session_id=child_session_id,
        ).to_tool_text()
    except asyncio.CancelledError:
        _put_subagent_lifecycle_log(
            main_ctx,
            log_id=lifecycle_log_id,
            metadata=subagent_metadata,
            status="error",
            details="子代理执行已取消。",
            started_at=lifecycle_started_at,
        )
        _annotate_subagent_trace(
            main_ctx.trace_buffer or [],
            trace_start_index,
            metadata=subagent_metadata,
            stop_reason=SubAgentStopReason.CANCELLED.value,
        )
        raise
    except Exception as e:
        logger.error(f"[Delegation] Error executing sub-agent '{agent_name}': {e}", exc_info=True)
        _put_subagent_lifecycle_log(
            main_ctx,
            log_id=lifecycle_log_id,
            metadata=subagent_metadata,
            status="error",
            details=f"子智能体执行失败：{str(e)}",
            started_at=lifecycle_started_at,
        )
        _annotate_subagent_trace(
            main_ctx.trace_buffer or [],
            trace_start_index,
            metadata=subagent_metadata,
            stop_reason=SubAgentStopReason.FAILED.value,
        )
        if resume:
            _rollback_delegation_resume_attempt(
                main_ctx,
                agent_name=target_config.agent_name or delegation_request.target_agent_name,
            )
        else:
            _rollback_delegation_attempt(
                main_ctx,
                agent_name=target_config.agent_name or delegation_request.target_agent_name,
                query=delegation_request.query,
                rollback_agent_count=False,
            )
        return SubAgentResult(
            status=SubAgentResultStatus.FAILED,
            target_agent_id=str(target_config.agent_id),
            target_agent_name=sub_display_name,
            content=f"错误：调用子智能体 '{sub_display_name}' 时发生异常：{str(e)}",
            error_code="execution_error",
            capability=delegation_request.capability,
            run_id=run_id,
            parent_trace_id=parent_trace_id,
            parent_conversation_id=main_ctx.conversation_id,
            child_trace_id=child_trace_id,
            child_session_id=child_session_id,
        ).to_tool_text()
    finally:
        if sub_stream and inspect.isasyncgen(sub_stream):
            try:
                await sub_stream.aclose()
            except Exception as close_err:
                logger.warning(f"Failed to close sub-agent generator stream: {close_err}")
        reset_active_tool_timeout_seconds(original_tool_timeout_token)
        set_agent_context(original_ctx)
        set_execution_options_context(original_execution_options)

    if interrupt_type:
        if interrupt_type == "user_question":
            # 子代理正常停下等用户回答：既不是失败也不是空产出。
            interrupt_status = SubAgentResultStatus.NEEDS_USER_INPUT
            interrupt_reason = SubAgentStopReason.NEEDS_USER_INPUT
        elif interrupt_type == "permission_required":
            # 不是拒绝：确认卡已弹到主会话，等用户点选。按「等用户输入」归类，
            # 批次统计与前端才不会把它显示成子智能体执行失败。
            interrupt_status = SubAgentResultStatus.NEEDS_USER_INPUT
            interrupt_reason = SubAgentStopReason.NEEDS_USER_INPUT
        else:
            interrupt_status = SubAgentResultStatus.INTERRUPTED
            interrupt_reason = SubAgentStopReason.INTERRUPTED
        _annotate_subagent_trace(
            main_ctx.trace_buffer or [],
            trace_start_index,
            metadata=subagent_metadata,
            stop_reason=interrupt_reason.value,
        )
        if interrupt_type == "user_question":
            # 文案必须点明「是哪个子代理在等」：父在批量或多子代理场景下要据此决定
            # resume 谁。指错了对象，那个子代理会把「用户已回答某某」当新任务从零重跑，
            # 结论跟真正提问的那个毫无关系。前缀保留通用文案，_batch_result_status
            # 用 startswith 识别它。
            resume_target = str(target_config.agent_name or agent_name)
            interrupt_message = (
                f"{NEEDS_USER_INPUT_SUB_AGENT_RESULT_MESSAGE}"
                f"\n发起提问的子智能体：{resume_target}（{sub_display_name}）。"
                f"用户回答后请用 sub_agent_call(agent_name=\"{resume_target}\", resume=True) 继续。"
            )
            # 子代理可能是「先写出半份结论、再问一句」。那半份正文不能丢：父要么据此
            # 先汇报已完成部分（batch 的 hint 就是这么要求的），要么至少知道它已经
            # 做到哪一步。放在通用文案之后，保住 _batch_result_status 的 startswith 识别。
            partial_output = str(full_output or "").strip()
            if partial_output:
                interrupt_message += (
                    "\n\n（子智能体本次已完成的部分，可直接采纳）\n" + partial_output
                )
        elif interrupt_type == "permission_required":
            interrupt_message = DELEGATION_INTERRUPT_MESSAGES["permission_required"]
            partial_output = str(full_output or "").strip()
            # 批量委派或已有阶段产出时补充具体子代理标识与阶段正文；单次纯暂停保持既有精确文案契约。
            if isinstance(delegation_batch, dict) or partial_output:
                resume_target = str(target_config.agent_name or agent_name)
                interrupt_message += (
                    f"\n等待工具授权的子智能体：{resume_target}（{sub_display_name}）。"
                    f'用户授权后请用 sub_agent_call(agent_name="{resume_target}", resume=True) 继续。'
                )
            if partial_output:
                interrupt_message += (
                    "\n\n（子智能体本次已完成的部分，可直接采纳）\n" + partial_output
                )
        elif interrupt_type == "error" and full_output.strip():
            interrupt_message = full_output.strip()
            if not interrupt_message.startswith(("错误：", "错误:")):
                interrupt_message = f"错误：{interrupt_message}"
        else:
            interrupt_message = DELEGATION_INTERRUPT_MESSAGES.get(
                interrupt_type,
                f"子智能体执行被中断（{interrupt_type}）。",
            )
        if interrupt_type == "error":
            if resume:
                # 这一路以错误收尾，子代理没被续上，额度要退回（user_question 不退：
                # 子代理确实跑到了提问点，这一轮是有进展的）。
                _rollback_delegation_resume_attempt(
                    main_ctx,
                    agent_name=target_config.agent_name or delegation_request.target_agent_name,
                )
            elif (consume_state or {}).get("concurrent_card_rejected"):
                # 并发提问/审批单槽被占位拒绝：该子代理未拿到交互权，同时退回签名与次数，
                # 让前一张卡处理完后可按提示重新委派同一任务。
                _rollback_delegation_attempt(
                    main_ctx,
                    agent_name=target_config.agent_name or delegation_request.target_agent_name,
                    query=delegation_request.query,
                    rollback_agent_count=True,
                )
        if interrupt_type == "user_question":
            # 停在「等用户回答」这一轮也要缓存它问了什么：用户答完后 resume 续聊，
            # 子代理才接得上同一件事，而不是把问题当成新任务重做一遍。
            asked_question = str((consume_state or {}).get("asked_question") or "").strip()
            await _record_sub_session_history(
                main_ctx,
                agent_key=history_cache_key,
                query=effective_sub_query,
                answer=f"（向用户确认）{asked_question}" if asked_question else None,
                resume=resume,
            )
        elif interrupt_type == "permission_required":
            # 停在授权点同样要缓存：父专家按续聊指令 resume 时若读到空缓存，会降级成
            # 全新会话——子智能体丢掉原始任务，也复现不出同一份工具参数，一次性授权
            # 按参数指纹匹配就永远命不中，用户刚点的「允许」等于白点。
            await _record_sub_session_history(
                main_ctx,
                agent_key=history_cache_key,
                query=effective_sub_query,
                answer="（等待用户授权工具调用）",
                resume=resume,
            )
        _put_subagent_lifecycle_log(
            main_ctx,
            log_id=lifecycle_log_id,
            metadata=subagent_metadata,
            status="success" if interrupt_type in {"user_question", "permission_required"} else "error",
            # 时间线是给用户看的：interrupt_message 是写给模型的协议指令
            # （「本轮请勿重复提问…用 resume=True…」），不能原样展示给用户。
            details=(
                "已向用户提问，等待回答"
                if interrupt_type == "user_question"
                else (
                    "已请求工具授权，等待用户在确认卡上点选"
                    if interrupt_type == "permission_required"
                    else interrupt_message
                )
            ),
            started_at=lifecycle_started_at,
        )
        return SubAgentResult(
            status=interrupt_status,
            target_agent_id=str(target_config.agent_id),
            target_agent_name=sub_display_name,
            content=interrupt_message,
            error_code=(
                None
                if interrupt_type in {"user_question", "permission_required"}
                else ("stream_error" if interrupt_type == "error" else "interrupted")
            ),
            interrupt_type=interrupt_type,
            capability=delegation_request.capability,
            run_id=run_id,
            parent_trace_id=parent_trace_id,
            parent_conversation_id=main_ctx.conversation_id,
            child_trace_id=child_trace_id,
            child_session_id=child_session_id,
            stop_reason=interrupt_reason,
        ).to_tool_text()

    structured = structured_holder.get("value")
    if output_schema is not None and structured is None:
        structured = _structured_from_text(clean_sub_agent_output(full_output))
    if output_schema is not None:
        valid, reason = validate_structured_output(structured, output_schema)
        if not valid:
            _annotate_subagent_trace(
                main_ctx.trace_buffer or [],
                trace_start_index,
                metadata=subagent_metadata,
                stop_reason=SubAgentStopReason.INVALID_OUTPUT.value,
            )
            _put_subagent_lifecycle_log(
                main_ctx,
                log_id=lifecycle_log_id,
                metadata=subagent_metadata,
                status="error",
                details=f"子智能体结构化输出不符合约定：{reason}",
                started_at=lifecycle_started_at,
            )
            return SubAgentResult(
                status=SubAgentResultStatus.INVALID_OUTPUT,
                target_agent_id=str(target_config.agent_id),
                target_agent_name=sub_display_name,
                content=f"错误：子智能体结构化输出不符合约定：{reason}",
                error_code="invalid_output",
                capability=delegation_request.capability,
                run_id=run_id,
                parent_trace_id=parent_trace_id,
                parent_conversation_id=main_ctx.conversation_id,
                child_trace_id=child_trace_id,
                child_session_id=child_session_id,
                stop_reason=SubAgentStopReason.INVALID_OUTPUT,
            ).to_tool_text()

    result = finalize_delegation_result(
        full_output,
        target_agent_id=str(target_config.agent_id),
        target_agent_name=sub_display_name,
        max_chars=result_max_chars,
        capability=delegation_request.capability,
        run_id=run_id,
        parent_trace_id=parent_trace_id,
        parent_conversation_id=main_ctx.conversation_id,
        child_trace_id=child_trace_id,
        child_session_id=child_session_id,
        structured=structured if isinstance(structured, dict) else None,
    )
    _annotate_subagent_trace(
        main_ctx.trace_buffer or [],
        trace_start_index,
        metadata=subagent_metadata,
        stop_reason=result.stop_reason.value if result.stop_reason else SubAgentStopReason.COMPLETED.value,
    )
    _put_subagent_lifecycle_log(
        main_ctx,
        log_id=lifecycle_log_id,
        metadata={
            **subagent_metadata,
            "stop_reason": result.stop_reason.value if result.stop_reason else SubAgentStopReason.COMPLETED.value,
        },
        status="success",
        details="子代理已完成委派任务。",
        started_at=lifecycle_started_at,
        execution_time_ms=int(time.time() * 1000) - lifecycle_started_at,
    )
    # 5. 写回子会话缓存，供后续 resume 复用。
    # 只有完成态才走到这里：子代理提问停下时，interrupt 分支已经把「问 + 它问的原话」
    # 写进缓存并直接返回，不会落到这段代码。
    if result.status is SubAgentResultStatus.COMPLETED:
        await _record_sub_session_history(
            main_ctx,
            agent_key=history_cache_key,
            query=effective_sub_query,
            answer=result.content,
            resume=resume,
        )
    logger.info(
        "[Delegation] target=%s status=%s chars=%s truncated=%s",
        sub_display_name,
        result.status.value,
        len(result.content),
        result.truncated,
    )
    return result.to_tool_text()


class BatchSubAgentCall(BaseModel):
    """One independent item in a batch delegation request."""

    agent_name: str = Field(description="目标子智能体名称")
    query: str = Field(description="交给子智能体的独立任务")
    max_depth: int | None = Field(default=None, description="可选的最大委派深度")
    tool_filter: list[str] | None = Field(default=None, description="可选的子代理工具白名单")
    output_schema: dict[str, Any] | None = Field(default=None, description="可选的结构化输出约束")
    context_summary: str | None = Field(default=None, description="可选的父会话精简背景约束")

    @field_validator("agent_name", "query")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError("agent_name/query 不能为空")
        return normalized


class BatchSubAgentArgs(BaseModel):
    """Arguments accepted by the parallel delegation tool."""

    calls: list[BatchSubAgentCall] = Field(
        description="彼此独立、可以并行执行的子代理任务，最多 4 个"
    )

    @field_validator("calls")
    @classmethod
    def _bounded_calls(cls, value: list[BatchSubAgentCall]) -> list[BatchSubAgentCall]:
        if not value:
            raise ValueError("calls 不能为空")
        # 这里是绝对上限（schema 层），实际生效上限由系统配置在 ainvoke 里校验：
        # Pydantic validator 是同步的，读不了异步配置，不能把它写死成 4。
        if len(value) > MAX_BATCH_DELEGATION_CALLS_LIMIT:
            raise ValueError(
                f"calls 最多 {MAX_BATCH_DELEGATION_CALLS_LIMIT} 个"
                f"（系统配置 {DELEGATION_MAX_BATCH_CALLS_KEY}）"
            )
        return value


class BatchSubAgentTool(BaseTool):
    """Run independent one-shot delegations concurrently and return ordered results."""

    name = "sub_agent_batch_call"
    description = (
        "并行委派 1-4 个彼此独立的子智能体任务。"
        "仅用于任务之间互不依赖的场景；有先后依赖时逐次调用 sub_agent_call。"
        "结果按 calls 输入顺序返回，单个任务失败不会丢弃其他结果。"
        "若其中某个子智能体向用户发起提问，只会中断它自己这一路，其余任务照常跑完；"
        "此时先把已完成部分汇报给用户，等用户回答后再用单次 sub_agent_call(resume=True) "
        "让那一个子智能体继续——批量入口本身不支持续聊。"
    )
    args_schema = BatchSubAgentArgs

    async def ainvoke(self, arguments: dict[str, Any] | None = None) -> str:
        try:
            args = BatchSubAgentArgs.model_validate(arguments or {})
        except Exception as exc:
            return json.dumps(
                {
                    "status": "error",
                    "error": f"批量委派入参无效: {exc}",
                },
                ensure_ascii=False,
            )

        # 先同步系统配置里的上限，再按实际值校验：schema 只能挡住绝对上限。
        await refresh_delegation_limits_from_config()
        max_calls = get_max_batch_delegation_calls()
        if len(args.calls) > max_calls:
            return json.dumps(
                {
                    "status": "error",
                    "error": (
                        f"批量委派一次最多 {max_calls} 个任务"
                        f"（系统配置 {DELEGATION_MAX_BATCH_CALLS_KEY}），"
                        f"已收到 {len(args.calls)} 个。"
                    ),
                },
                ensure_ascii=False,
            )
        main_ctx = get_current_agent_context()
        if not main_ctx:
            return json.dumps(
                {"status": "error", "error": "错误：无法获取当前执行上下文，批量委派失败。"},
                ensure_ascii=False,
            )

        batch_id = f"subbatch_{uuid.uuid4().hex[:12]}"
        batch_total = len(args.calls)

        async def run_one(index: int, call: BatchSubAgentCall) -> dict[str, Any]:
            task_ctx = main_ctx.model_copy(
                deep=False,
                update={
                    "trace_buffer": [],
                    # 每个任务拿到**自己的**批次信息（单次委派为 None）。
                    # 必须写进 task_ctx 而不是 main_ctx：几个任务并发跑，
                    # 写共享实例会互相覆盖，最后全都标成同一个 index。
                    "delegation_batch": {
                        "batch_id": batch_id,
                        "index": index,
                        "total": batch_total,
                    },
                },
            )
            original_ctx = get_current_agent_context()
            set_agent_context(task_ctx)
            try:
                content = await sub_agent_call.func(
                    **call.model_dump(exclude_none=True)
                )
                return {
                    "index": index,
                    "agent_name": call.agent_name,
                    "status": _batch_result_status(str(content or "")),
                    "content": str(content or ""),
                    "trace_buffer": task_ctx.trace_buffer,
                    "browser_session_id": task_ctx.browser_session_id,
                }
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(
                    "[Delegation] Batch item failed: agent=%s index=%s",
                    call.agent_name,
                    index,
                )
                return {
                    "index": index,
                    "agent_name": call.agent_name,
                    "status": "failed",
                    "content": f"错误：批量委派子智能体 '{call.agent_name}' 失败：{exc}",
                    "trace_buffer": task_ctx.trace_buffer,
                }
            finally:
                set_agent_context(original_ctx)

        child_contexts = [contextvars.copy_context() for _ in args.calls]
        tasks = [
            asyncio.create_task(run_one(index, call), context=child_ctx)
            for (index, call), child_ctx in zip(enumerate(args.calls), child_contexts)
        ]
        try:
            raw_results = await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            # 显式回收所有并发子协程注入过的凭据明文，防止返回聚合结果时遗漏脱敏
            for child_ctx in child_contexts:
                collect_injected_from_context(child_ctx)

        results: list[dict[str, Any]] = []
        for item in raw_results:
            main_ctx.trace_buffer.extend(item.pop("trace_buffer", []))
            child_browser_sid = item.pop("browser_session_id", None)
            if child_browser_sid:
                main_ctx.browser_session_id = str(child_browser_sid)
            results.append(item)

        failed_count = sum(item["status"] == "failed" for item in results)
        waiting_count = sum(item["status"] == "needs_user_input" for item in results)
        waiting_permission_count = sum(
            item["status"] == "needs_user_input"
            and str(item.get("content") or "").strip().startswith(
                PERMISSION_PENDING_SUB_AGENT_RESULT_MESSAGE
            )
            for item in results
        )
        waiting_question_count = max(0, waiting_count - waiting_permission_count)
        payload: dict[str, Any] = {
            "status": "completed",
            "results": results,
            "completed_count": sum(item["status"] == "completed" for item in results),
            "failed_count": failed_count,
            "waiting_user_count": waiting_count,
        }
        if waiting_count:
            # 区分提问卡与工具授权确认卡，避免工具授权暂停时误导用户去找「提问卡」。
            if waiting_permission_count and waiting_question_count:
                payload["hint"] = (
                    f"本次批量委派有 {waiting_question_count} 个子智能体发起了提问、"
                    f"{waiting_permission_count} 个子智能体正在等待工具授权确认。"
                    "请先汇报已完成部分的结果，再明确告诉用户在提问卡/确认卡上完成操作；"
                    "不要把它们说成已完成，也不要替用户作答或点选。用户操作后用 "
                    "sub_agent_call(resume=True) 让对应子智能体接着做。"
                )
            elif waiting_permission_count:
                payload["hint"] = (
                    f"本次批量委派有 {waiting_permission_count} 个子智能体正在等待工具授权确认并已暂停。"
                    "请先汇报已完成部分的结果，再明确告诉用户在授权确认卡上选择「允许」或「拒绝」；"
                    "不要把它们说成已完成，也不要替用户点选。用户授权后用 "
                    "sub_agent_call(resume=True) 让对应子智能体接着做。"
                )
            else:
                payload["hint"] = (
                    f"本次批量委派有 {waiting_count} 个子智能体已向用户发起提问并停下等待回答。"
                    "请先汇报已完成部分的结果，再明确告诉用户还有提问卡需要回答；"
                    "不要把它们说成已完成，也不要替用户作答。用户回答后用 "
                    "sub_agent_call(resume=True) 让对应子智能体接着做。"
                )
        return json.dumps(payload, ensure_ascii=False)


sub_agent_batch_call = BatchSubAgentTool()


async def _dispatch_sub_agent_executor(
    target_config: Any,
    query: str,
    sub_history: List[Dict[str, str]],
    *,
    trace_id: str,
    trace_buffer: List[Any],
    permission_options: Dict[str, Any],
    user_info: Dict[str, Any] | None,
    conversation_id: str | None,
    turn_decision: TurnDecision,
    parent_execution_options: Dict[str, Any] | None = None,
) -> Any:
    from app.services.ai.dispatcher import AgentDispatcher

    # 子代理 setup_context 会用这里的 options 覆盖掉主链路的，
    # 所以数据集范围必须显式带过去，否则委派后的 schema 检索 / SQL 执行
    # 又退回「用户可访问的全部数据集」。
    sub_execution_options: Dict[str, Any] = {"delegated_sub_agent": True}
    parent_scope = (parent_execution_options or {}).get("metadata_dataset_scope")
    if isinstance(parent_scope, dict) and parent_scope:
        sub_execution_options["metadata_dataset_scope"] = parent_scope
    # 无人值守标记必须透传：定时 / 订阅任务里的子代理同样没有在线用户，
    # 少了这一项它会把提问卡塞进没人消费的队列（见 is_system_receipt_message 同源判定）。
    if (parent_execution_options or {}).get("unattended"):
        sub_execution_options["unattended"] = True
    # 本轮的运行参数（模型 / 温度 / 思考开关 / 推理强度）也要带过去：它们是用户
    # 在输入框里为「这一轮」选定的，子代理没有理由退回自己的版本配置——否则主链路
    # 用 gpt-oss、子代理偷偷换回另一个模型，卡片、调用明细与用户预期三边对不上。
    # 取值一律用 `is not None` 判断：0.0 温度与 False（关思考）都是合法覆盖。
    # 思考相关的值由子代理模型的真实能力再归一一次（`resolve_reasoning_settings`），
    # 所以父模型能思考、子代理不能时不会被错误打开。
    for option_key in _INHERITED_RUNTIME_OPTION_KEYS:
        if option_key not in (parent_execution_options or {}):
            continue
        option_value = (parent_execution_options or {})[option_key]
        if option_key == "model":
            option_value = normalize_model_override(option_value)
        if option_value is None:
            continue
        sub_execution_options[option_key] = option_value

    # 委派子智能体不走 AssembleStep 的 prompt 组装，派发前补挂它自己的可用技能目录
    # （复用与主流程同一份目录构造 / 预算 / 权限过滤；幂等）。
    from app.services.ai.skills.catalog import attach_skill_catalog_to_config

    await attach_skill_catalog_to_config(target_config, user_info)

    return await AgentDispatcher.dispatch(
        target_config,
        query,
        sub_history,
        trace_id=trace_id,
        trace_buffer=trace_buffer,
        # 委派链只有一种「问用户」的通道：ask_user_question 被放行后，卡片由
        # _consume_sub_agent_stream 转登记到父会话并直达用户；业务确认卡
        # （business_confirmation）仍没有透传通道，会被白名单过滤掉且回执查不到。
        # 打这个标记让下游按非交互处理其余交互类工具。
        execution_options=sub_execution_options,
        permission_options=permission_options,
        user_info=user_info,
        conversation_id=conversation_id,
        turn_decision=turn_decision,
    )
