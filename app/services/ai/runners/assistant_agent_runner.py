import time
import uuid
import json
import inspect
import logging
import re
import asyncio
import contextlib
import os
import posixpath
from dataclasses import replace
from typing import List, Dict, Any, AsyncGenerator, Optional, Sequence, Set
from datetime import datetime

from app.services.ai.runtime.agentscope.compat import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from app.schemas.agent import ChatConfig, AgentExecutionStep
from app.core.context import get_current_agent_context
from app.core.orm import AsyncSessionLocal
from app.services.ai.tools.registry import ToolRegistry
from app.services.ai.config import AgentConfigProvider
from app.services.ai.temperature import (
    coerce_temperature,
    resolve_effective_temperature,
    session_temperature_override,
)
from app.services.ai.model_override import (
    resolve_effective_model_name,
    session_model_override,
)
from app.services.ai.executors.base import BaseExecutor
from app.services.ai.grounding.ledger import EvidenceLedger
from app.services.ai.grounding.models import EvidenceType, FactFreshness
from app.services.ai.grounding.policy import (
    FactRequirement,
    GroundingRiskLevel,
    contains_grounding_fact_signal,
    is_non_concrete_execution_summary,
    requires_complete_result_evidence,
    resolve_fact_requirement,
)
from app.services.ai.grounding.service import GroundingService
from app.services.ai.knowledge_citation_ledger import new_turn_knowledge_citation_ledger
from app.services.ai.intent_service import (
    IntentType,
    looks_like_dynamic_public_fact_query,
    looks_like_knowledge_query,
    looks_like_public_profile_lookup,
    looks_like_runtime_diagnostic_query,
    looks_like_strong_business_data_request,
    looks_like_web_search_query,
)
from app.services.ai.skill_resolver import is_main_general_agent
from app.services.ai.request_decision import (
    RequestCapability,
    RequestDecision,
    RequestSource,
    resolve_request_decision,
)
from app.services.ai.turn_decision import TurnDecision
from app.services.ai.executors.common import (
    convert_history_to_messages,
    extract_tokens_from_message,
    normalize_messages_for_llm,
    MODEL_STREAM_MAX_RETRIES,
    build_stream_retry_log,
    build_stream_error_log,
    is_retryable_stream_error,
)
from app.services.ai.executors.prompts import AssistantPrompts
from app.services.ai.runtime.agentscope.agent_runtime import (
    build_model_config,
    build_tools_fingerprint,
    load_context_config,
)
from app.services.ai.runtime.agentscope.build_progress import (
    BuildStageTimer,
    emit_build_progress,
    format_build_details,
)
from app.services.ai.runtime.agentscope.chat import compat_to_runtime_messages, to_agentscope_messages
from app.services.ai.runtime.agentscope.state_store import agent_state_store
from app.services.ai.runtime.agentscope.event_stream import (
    extract_latest_assistant_text,
    is_interrupt_sse_chunk,
    map_standard_agentscope_event,
    new_native_stream_state,
)
from app.services.ai.runtime.agentscope.tool_guard import describe_ghost_tool_call
from app.services.ai.runtime.agentscope.tool_result_limits import (
    DEFAULTS as DEFAULT_TOOL_RESULT_LIMITS,
    load_tool_result_limits,
)
from app.services.ai.runtime.agentscope.tool_result import (
    build_final_tool_result_context,
    build_tool_result_envelope,
    extract_tool_result_error_reason,
    image_usage_from_metadata,
    is_tool_result_error,
    normalize_tool_result_state,
    tool_call_id_from_metadata,
)
from app.services.ai.runtime.agentscope import process_narration as process_narration_events
from app.services.ai.runtime.agentscope.text_sanitize import sanitize_assistant_stream_text
from app.services.ai.runtime.agentscope.stream_reconcile import (
    build_tool_review_lines,
    GENERIC_SYNTHESIS_EMPTY_FALLBACK,
    compute_stream_reconcile_gap,
    extract_tool_summary,
    format_tool_args_for_display,
    needs_tool_synthesis_fallback,
    truncate_for_display,
)
from app.services.ai.runtime.agentscope.session_lock import (
    SessionLockTimeout,
    agentscope_session_lock,
)
from app.services.ai.runtime.agentscope.workspace import (
    DockerSandboxUnavailableError,
    WorkspacePrepareTrace,
    _workspace_native_name_for_spec,
    bind_configured_tools_to_workspace,
    build_host_only_workspace,
    get_local_workspace,
    get_workspace_execution_backend,
    get_workspace_offloader,
)
from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError
from app.services.ai.runtime.sandbox_errors import SandboxUnavailableError
from app.services.ai.runtime.sandbox_degradation import (
    clear_sandbox_degraded,
    set_sandbox_degraded,
)
from app.services.ai.runtime.agentscope.errors import extract_tool_loop_fuse_message
from app.services.ai.runtime.agentscope.tools import (
    RuntimeToolSpec,
    runtime_tool_spec_from_legacy_tool,
)
from app.services.ai.runtime.agentscope.tool_choice_compat import (
    tool_choice_for_model,
)
from app.services.ai.runtime.agentscope.tools import build_toolkit
from app.services.ai.tool_capability import (
    AgentScopeToolConsumer,
    RegistryToolProvider,
    resolve_tool_capabilities,
)
from app.services.ai.runtime.tool_loop_detector import ToolLoopDetector

logger = logging.getLogger(__name__)

# AgentScope `_agent.py` 在「还有工具停在 ASKING」时构造的 Exit 占位文案。
# 它来自框架、不是模型输出，被当成助手正文转发/落库就是一条纯垃圾回答。
_AWAITING_PERMISSION_EXIT_TEXT = (
    "I'm waiting for your permission or the external execution to finish."
)


_FILE_TOOL_OPERATIONS = {
    "Read": "read",
    "Write": "write",
    "Edit": "edit",
    "Glob": "search",
    "Grep": "search",
}


def _workspace_trace_details(trace: WorkspacePrepareTrace | None) -> str:
    """把工作区准备的分段摘要拼成卡片 details 的后缀（没有内容就不加）。

    卡片右侧显示的是整段墙钟，但「为什么这么慢」只有分段摘要能回答：沙箱现场重建、
    技能全量播种、会话初始化三者代价差两个数量级。
    """
    summary = trace.summary() if trace is not None else ""
    return f"（{summary}）" if summary else ""


def _extract_agentscope_tool_call_input(agent: Any, tool_id: str) -> Any:
    """Read the final tool input saved in AgentScope's assistant context.

    AgentScope 2.x streams tool arguments as deltas, but the authoritative
    ``ToolCallBlock`` is also saved in ``agent.state.context`` before the tool
    runs.  The context is a useful fallback when a provider emits an empty or
    malformed argument delta while still executing the parsed tool call.
    """
    if agent is None or not tool_id:
        return None
    context = getattr(getattr(agent, "state", None), "context", None)
    if not isinstance(context, (list, tuple)):
        return None

    for message in reversed(context):
        blocks: Any = None
        get_content_blocks = getattr(message, "get_content_blocks", None)
        if callable(get_content_blocks):
            try:
                blocks = get_content_blocks("tool_call")
            except Exception:
                blocks = None
        elif isinstance(message, dict):
            blocks = message.get("content")
        if not isinstance(blocks, (list, tuple)):
            blocks = [blocks] if blocks is not None else []

        for block in reversed(blocks):
            block_id = (
                block.get("id")
                if isinstance(block, dict)
                else getattr(block, "id", None)
            )
            if str(block_id or "") != str(tool_id):
                continue
            return (
                block.get("input")
                if isinstance(block, dict)
                else getattr(block, "input", None)
            )
    return None


def _parse_tool_args_object(value: Any) -> Dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = json.loads(value)
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def _resolve_agentscope_tool_args(
    agent: Any,
    tool_id: str,
    streamed_args: Any,
) -> Dict[str, Any]:
    """Resolve tool args without changing the model-facing tool contract."""
    streamed = _parse_tool_args_object(streamed_args)
    saved = _parse_tool_args_object(
        _extract_agentscope_tool_call_input(agent, tool_id)
    )
    if streamed:
        return streamed
    if saved is not None:
        return saved
    if streamed is not None:
        return streamed
    return {"input": streamed_args} if streamed_args else {}


def _logical_file_tool_path(
    raw_path: Any,
    *,
    sandbox_policy: str | None = None,
    logical_root: str = "/workspace",
) -> str | None:
    """Convert an authorized backend file-tool path to a safe logical path.

    ``sandbox_policy="local"`` 时 Bash 与宿主文件工具同根，后端真实路径就是模型
    实际使用的路径，不能再映射进沙箱命名空间——否则 local 模式下时间线展示的
    技能/文档路径与实际执行环境不符（与系统提示词、目录清单自相矛盾）。
    ``logical_root`` 是沙箱内的逻辑工作区根：docker/k8s 为 ``/workspace``，
    e2b 为 ``/home/user/workspace``，ssh 为管理员配置的 remote workdir。
    ``sandbox_policy`` 未传（``None``）时保持历史的 ``/workspace`` 行为。
    """
    raw = str(raw_path or "").strip().replace("\\", "/")
    if not raw:
        return None
    normalized = posixpath.normpath(raw)
    if normalized in {".", ".."} or normalized.startswith("../"):
        return None
    policy = str(sandbox_policy or "").strip().lower()
    if policy == "local":
        # local：后端路径即真实路径，绝对路径原样展示；相对路径保持相对形态，
        # 不再臆造 /workspace 前缀（那里在 local 下不存在）。
        return normalized
    root = (logical_root or "/workspace").rstrip("/") or "/workspace"
    if normalized == root or normalized.startswith(root + "/"):
        return normalized

    parts = [part for part in normalized.split("/") if part and part != "."]
    if not parts:
        return None

    # Public docs/skills and user workspaces may arrive as backend-service
    # paths (for example /app/data/docs or /app/data/agent_workspaces/<key>).
    for index in range(len(parts) - 1):
        if parts[index : index + 2] == ["data", "docs"]:
            suffix = parts[index + 2 :]
            return posixpath.join(root, "public", "docs", *suffix) if suffix else posixpath.join(root, "public", "docs")
        # 公共技能：/workspace/skills 是**逻辑根**，实际技能目录在其点开头的隐藏子目录
        # .seed/ 下（AgentScope 的 seed 布局，会随其装配状态变化）。这里产出的是展示用
        # 元数据，保持与目录清单一致的逻辑命名空间即可，不追到 seed 子目录内部——把
        # 内部布局写死迟早失效（历史教训：曾把 /app/data/skills/<id>/SKILL.md 写进提示词）。
        if parts[index : index + 2] == ["data", "skills"]:
            suffix = parts[index + 2 :]
            return posixpath.join(root, "skills", *suffix) if suffix else posixpath.join(root, "skills")

    if "agent_workspaces" in parts:
        index = parts.index("agent_workspaces")
        suffix = parts[index + 2 :]
        allowed_roots = {"docs", "sessions", "uploads", "skills", ".trash"}
        if not suffix:
            return root
        if suffix[0] in allowed_roots:
            return posixpath.join(root, *suffix)
        return None

    # Relative file-tool arguments are relative to the user workspace. Keep
    # them in the same logical namespace instead of dropping the metadata.
    if not normalized.startswith("/"):
        return posixpath.join(root, normalized)

    # Service-root help files are intentionally not mounted into Bash, but
    # /app/<name>.md is the documented backend path for Read/Glob/Grep.
    if normalized.startswith("/app/") and normalized.count("/") == 2 and normalized.endswith(".md"):
        return normalized
    return None


def _build_invoice_tool_metadata(
    tool_name: str,
    tool_output: Any = None,
) -> Dict[str, Any] | None:
    """Build safe invoice recognition metadata for timeline cards."""
    if str(tool_name or "") != "recognize_invoice":
        return None
    payload = tool_output
    if isinstance(payload, str):
        text = payload.strip()
        if not text:
            return None
        try:
            import json as _json

            payload = _json.loads(text)
        except Exception:
            return None
    if not isinstance(payload, dict):
        return None
    try:
        from app.services.ai.tools.invoice_recognition_tool import build_invoice_metadata

        return build_invoice_metadata(payload)
    except Exception:
        return None


def _build_file_tool_metadata(
    tool_name: str,
    tool_args: Dict[str, Any],
    tool_output: Any = None,
    *,
    sandbox_policy: str | None = None,
    logical_root: str = "/workspace",
) -> Dict[str, Any] | None:
    """Build safe, logical-path metadata for workspace file tools."""
    tool_name = str(tool_name or "")
    document_type = (
        "word"
        if tool_name.startswith("word_document_")
        else "excel"
        if tool_name.startswith("excel_document_")
        else None
    )
    if document_type:
        action = str(tool_args.get("action") or "")
        raw_path = str(tool_args.get("output_filename") or tool_args.get("path") or "").strip()
        if not raw_path:
            return None
        output = tool_output if isinstance(tool_output, dict) else {}
        artifact = output.get("artifact") if isinstance(output.get("artifact"), dict) else {}
        changes = output.get("changes") if isinstance(output.get("changes"), dict) else {}
        metadata: Dict[str, Any] = {
            "operation": "read" if tool_name.endswith("_read") else "write",
            "document_type": document_type,
            "action": action,
            "target_type": "file",
            "path": os.path.basename(raw_path),
            "file_name": os.path.basename(raw_path),
        }
        extension = os.path.splitext(raw_path)[1]
        if extension:
            metadata["file_extension"] = extension
        output_data = output.get("data") if isinstance(output.get("data"), dict) else {}
        if document_type == "word" and tool_name.endswith("_read") and action == "read_content":
            raw_start = output_data.get("start")
            if raw_start is None:
                raw_start = tool_args.get("start")
            raw_limit = output_data.get("limit")
            if raw_limit is None:
                raw_limit = tool_args.get("limit")
            metadata["paragraph_range"] = {
                "start": 0 if raw_start is None else raw_start,
                "limit": 20 if raw_limit is None else raw_limit,
            }
        elif document_type == "word" and tool_name.endswith("_read") and action == "read_tables":
            raw_start = output_data.get("start")
            if raw_start is None:
                raw_start = tool_args.get("start")
            raw_limit = output_data.get("limit")
            if raw_limit is None:
                raw_limit = tool_args.get("limit")
            metadata["table_range"] = {
                "start": 0 if raw_start is None else raw_start,
                "limit": 10 if raw_limit is None else raw_limit,
            }
        if document_type == "excel":
            if tool_args.get("sheet_name"):
                metadata["sheet_name"] = str(tool_args["sheet_name"])
            if tool_args.get("cell_range"):
                metadata["cell_range"] = str(tool_args["cell_range"])
        if changes:
            metadata["changes"] = changes
        if artifact.get("size") is not None:
            metadata["size_bytes"] = artifact["size"]
        if artifact.get("mime_type"):
            metadata["mime_type"] = artifact["mime_type"]
        return metadata

    operation = _FILE_TOOL_OPERATIONS.get(tool_name)
    if operation is None:
        return None

    path_key = "file_path" if tool_name in {"Read", "Write", "Edit"} else "path"
    raw_path = _logical_file_tool_path(
        tool_args.get(path_key),
        sandbox_policy=sandbox_policy,
        logical_root=logical_root,
    )
    if raw_path is None:
        return None

    metadata: Dict[str, Any] = {
        "operation": operation,
        "path": raw_path,
        "target_type": "file" if path_key == "file_path" else "directory",
        "file_name": os.path.basename(raw_path) if path_key == "file_path" else None,
    }
    if path_key == "file_path":
        extension = os.path.splitext(raw_path)[1]
        if extension:
            metadata["file_extension"] = extension
        if tool_name == "Read":
            offset = tool_args.get("offset")
            limit = tool_args.get("limit")
            if offset is not None or limit is not None:
                metadata["range"] = {
                    key: value
                    for key, value in (("start", offset), ("limit", limit))
                    if value is not None
                }
    else:
        if tool_args.get("pattern"):
            metadata["pattern"] = str(tool_args["pattern"])
        if tool_args.get("glob"):
            metadata["glob"] = str(tool_args["glob"])
    return metadata


def _is_grounding_bufferable_chunk(chunk: Dict[str, Any]) -> bool:
    """Only buffer legacy untyped answer text that still needs grounding review.

    Typed answer_delta / retraction / promote events are already the user
    visible stream. Buffering them would hide token-by-token output until the
    model call finished. Grounding still audits the accumulated text after
    the stream, and appends a warning without delaying the answer.
    """
    chunk_type = str(chunk.get("type") or "")
    if chunk_type in {
        "process_narration",
        "process_narration_commit",
        "process_narration_promote",
        "answer_delta",
        "retraction",
    }:
        return False
    return not chunk_type and "content" in chunk


def _is_strict_evidence_bufferable_chunk(chunk: Dict[str, Any]) -> bool:
    """在当前轮证据门禁下暂存所有可能成为最终正文的文本事件。"""
    chunk_type = str(chunk.get("type") or "")
    if chunk_type in {
        "answer_delta",
        "process_narration_promote",
        "retraction",
    }:
        return True
    return not chunk_type and "content" in chunk


def _is_subagent_handoff_interrupt_chunk(chunk: Dict[str, Any]) -> bool:
    """是否为委派子代理经旁路队列发出的交接暂停事件（父轮次当场结束、不走主会话 resume）。"""
    chunk_type = str(chunk.get("type") or "")
    if chunk_type == "permission_required":
        return bool(chunk.get("subagent") or chunk.get("source_agent_display_name"))
    if chunk_type == "user_question":
        return bool(chunk.get("source_agent_display_name") or chunk.get("source_agent_name"))
    return False


class _ForcedFirstToolChoiceModel:
    """仅在首个模型调用上注入 tool_choice，强制本轮优先走工具；其后恢复模型原生行为。"""

    def __init__(self, inner: Any, tool_choice: Any):
        self._inner = inner
        self._tool_choice = tool_choice_for_model(inner, tool_choice)
        self._consumed = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if not self._consumed and self._tool_choice is not None:
            kwargs["tool_choice"] = self._tool_choice
            self._consumed = True
        result = self._inner(*args, **kwargs)
        if inspect.isawaitable(result):
            return await result
        return result


def _first_tool_timeout_seconds(tools: Sequence[Any]) -> float | None:
    """取本轮工具实际生效的超时秒数。

    超时在 ``apply_configured_agent_tool_timeout`` 里按「版本级优先、否则全局」
    解析后写进每个 spec 的 ``timeout_seconds``，所以这里读第一个非空值即可，
    不再重复读一次配置。
    """

    for tool in tools or ():
        value = getattr(tool, "timeout_seconds", None)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if value > 0:
            return float(value)
    return None


class AssistantAgentRunner(BaseExecutor):
    def __init__(
        self,
        config: ChatConfig,
        trace_id: str,
        trace_buffer: List[AgentExecutionStep],
        execution_options: Dict[str, Any] = None,
        user_info: Optional[Dict[str, Any]] = None,
        conversation_id: Optional[str] = None,
        permission_options: Dict[str, Any] = None,
        turn_decision: Optional[TurnDecision] = None,
        current_user_query: Optional[str] = None,
    ):
        super().__init__(config, trace_id, trace_buffer, execution_options, user_info, conversation_id, permission_options)
        self.turn_decision = turn_decision or TurnDecision(
            route_status="failed",
            provenance="missing_turn_decision",
        )
        # A 项：本轮工具调用元数据（tool_names/args/outputs/data）流结束后落于此，
        # 供保存点读取并跨轮持久化，避免污染 assistant 展示内容。
        self._last_turn_tool_meta: Optional[Dict[str, Any]] = None
        # 工具结果长度上限（展示 / 跨轮单条 / 清单 / 合计）：每轮流式开始时读一次系统配置，
        # 同步方法（resolve_tool_run_text、_build_tool_observation）从这取，避免在同步栈里 await。
        self._tool_result_limits: Dict[str, int] = dict(DEFAULT_TOOL_RESULT_LIMITS)
        self._execution_backend: str | None = None
        self.current_user_query = current_user_query
        # 构建分段耗时：`_build_native_agent` 只返回对象、不 yield，所以用旁路事件
        # 把各阶段耗时推到时间线；首个模型调用开始时再补记「首 token 前的静默段」。
        self._build_timer: BuildStageTimer | None = None
        self._build_timing_details: str = ""
        self._build_total_ms: float = 0.0
        self._build_finished_at: float | None = None
        self._first_model_call_wait_logged: bool = False

    def _runtime_is_delegated_sub_agent(self) -> bool:
        """当前 runner 是否跑在委派子代理里。"""
        from app.core.context import execution_options_context

        options = execution_options_context.get() or {}
        value = options.get("delegated_sub_agent")
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

    def _runtime_user_id(self) -> str | None:
        if not self.user_info:
            return None
        return str(self.user_info.get("user_id") or self.user_info.get("id") or "") or None

    def _runtime_user_name(self) -> str | None:
        if not self.user_info:
            return None
        raw_name = self.user_info.get("user_name") or self.user_info.get("username")
        if not raw_name:
            return None
        name = str(raw_name).strip()
        return name or None

    def _runtime_agent_name(self) -> str:
        return self.config.agent_name or "AssistantAgent"

    def _runner_context(self, *, system_content: str, max_steps: int) -> Dict[str, Any]:
        return {
            "runner_type": "assistant",
            "config": self.config.model_dump(),
            "execution_options": self.execution_options,
            "permission_options": self.permission_options,
            "system_content": system_content,
            "max_steps": max_steps,
            "turn_decision": (
                self.turn_decision.model_dump(mode="json")
                if self.turn_decision is not None
                else None
            ),
            "current_user_query": self.current_user_query,
        }

    @classmethod
    def from_runner_context(
        cls,
        *,
        runner_context: Dict[str, Any],
        trace_id: str,
        trace_buffer: List[AgentExecutionStep] | None = None,
        user_info: Optional[Dict[str, Any]] = None,
        conversation_id: Optional[str] = None,
    ) -> "AssistantAgentRunner":
        config = ChatConfig(**runner_context["config"])
        runner = cls(
            config=config,
            trace_id=trace_id,
            trace_buffer=trace_buffer or [],
            # 兼容升级前写入的挂起快照（旧 key 为 debug_options）。
            execution_options=(
                runner_context.get("execution_options")
                or runner_context.get("debug_options")
            ),
            permission_options=runner_context.get("permission_options"),
            user_info=user_info,
            conversation_id=conversation_id,
            turn_decision=TurnDecision.model_validate(runner_context["turn_decision"]),
            current_user_query=runner_context.get("current_user_query"),
        )
        return runner

    @staticmethod
    def _extract_last_user_query(history: List[Dict[str, str]]) -> str:
        for msg in reversed(history or []):
            if msg.get("role") == "user":
                return str(msg.get("content") or "")
        return ""

    def _current_user_query(self, history: List[Dict[str, str]]) -> str:
        """Return the request submitted in this turn, with history as fallback only."""
        if self.current_user_query is not None:
            return str(self.current_user_query)
        return self._extract_last_user_query(history)

    def _is_direct_agent_selection(self) -> bool:
        """专家模式 / @提及 / 显式 agent_id 直达，不走主专家自动委派。"""
        return bool(
            self.turn_decision is not None
            and self.turn_decision.provenance == "direct_agent_selection"
        )

    def _should_run_data_hallucination_guard(self, user_query: str) -> bool:
        """仅主助手自动委派链路 + 明确查数诉求时启用，防止无 DB 连接时编造业务数据。"""
        if not is_main_general_agent(self.config):
            return False
        if self._is_direct_agent_selection():
            return False
        if looks_like_web_search_query(user_query):
            return False

        semantic_intent = str(self.turn_decision.semantic_intent or "").strip().upper()
        if self.turn_decision.turn_kind == "data_query" or semantic_intent == IntentType.DATA_QUERY.value:
            return True
        if self.turn_decision.turn_kind == "general":
            # 仅在真正做过外层语义分类且明确判为通用/未知时提前退出；
            # 主助手自动委派链路 (provenance == "automatic_delegation") 未跑外层路由，
            # semantic_intent 为空，需继续按强业务查数词兜底检查，防止无 DB 时编造数据。
            if semantic_intent in {IntentType.GENERAL.value, IntentType.UNKNOWN.value}:
                return False
            if semantic_intent == "" and self.turn_decision.provenance != "automatic_delegation":
                return False
        return looks_like_strong_business_data_request(user_query)

    @staticmethod
    def _chunk_indicates_tool_attempt(chunk: Dict[str, Any]) -> bool:
        """本轮是否已发起/待确认工具调用（含 permission 待确认，不含 memory_search）。"""
        if chunk.get("type") == "log" and chunk.get("category") == "tool":
            tool_name = str(chunk.get("title", "") or "")
            return "memory_search" not in tool_name
        chunk_type = str(chunk.get("type") or "")
        if chunk_type in {"permission_required", "external_execution_required"}:
            return True
        tool_call = chunk.get("tool_call")
        if isinstance(tool_call, dict) and tool_call.get("name"):
            return str(tool_call.get("name")) != "memory_search"
        return False

    def _is_hallucinated_data_reply(self, text: str) -> bool:
        text_clean = text.strip()
        if not text_clean:
            return False
        import re
        # 1. 假装已自动转派 ChatBI 或正在检索内部数据集
        fake_data_process_patterns = (
            r"自动.{0,12}(衔接|接入|调用|转交).{0,12}(ChatBI|数据智能助手|数据分析专家)",
            r"我将.{0,12}(衔接|接入|调用|转交).{0,12}(ChatBI|数据智能助手|数据分析专家)",
            r"(正在|开始|为您).{0,12}(检索|查询|查找).{0,12}(数据集|业务数据|指标)",
            r"数据查询未成功",
        )
        if any(re.search(pattern, text_clean, re.IGNORECASE) for pattern in fake_data_process_patterns):
            return True
        # 2. 表格 + 内网 IP：典型编造资产/主机清单（联网搜索摘要表格通常无内网 IP）
        has_markdown_table = "|" in text_clean and "---" in text_clean
        ip_pattern = r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"
        if has_markdown_table and re.search(ip_pattern, text_clean):
            return True
        # 3. 表格 + 内部业务对象字段：区分于联网资料整理类表格
        internal_table_signals = (
            "主机名", "资产", "工单", "告警", "设备清单", "机房", "机柜",
            "数据集", "字段名", "表结构", "sql",
        )
        if has_markdown_table and any(sig in text_clean for sig in internal_table_signals):
            return True
        return False

    @staticmethod
    def _agent_field(agent: Any, field: str, default: Any = None) -> Any:
        if isinstance(agent, dict):
            return agent.get(field, default)
        return getattr(agent, field, default)

    @classmethod
    def _agent_has_capability(cls, agent: Any, capability: str) -> bool:
        capabilities = cls._agent_field(agent, "capabilities", []) or []
        return capability in capabilities

    @classmethod
    def _build_sub_agent_candidates_by_capability(cls, agents: Any) -> Dict[str, List[str]]:
        candidates: Dict[str, List[str]] = {}
        ordered_agents = sorted(
            agents or [],
            key=lambda agent: (
                -int(cls._agent_field(agent, "sort_order", 0) or 0),
                str(cls._agent_field(agent, "id", "") or ""),
            ),
        )
        for agent in ordered_agents:
            agent_name = str(cls._agent_field(agent, "name", "") or "").strip()
            if not agent_name:
                continue
            for capability in cls._agent_field(agent, "capabilities", []) or []:
                capability_key = str(capability or "").strip()
                if not capability_key:
                    continue
                names = candidates.setdefault(capability_key, [])
                if agent_name not in names:
                    names.append(agent_name)
        return candidates

    @classmethod
    def _build_sub_agent_targets_by_capability(cls, agents: Any) -> Dict[str, str]:
        """兼容旧调用：每个 capability 仍返回排序后的首个候选。"""
        return {
            capability: names[0]
            for capability, names in cls._build_sub_agent_candidates_by_capability(agents).items()
            if names
        }

    async def _resolve_available_sub_agent_delegation_info(
        self,
    ) -> tuple[Optional[Set[str]], Dict[str, List[str]], Dict[str, str]]:
        from app.services.ai.tools.agent_delegate_tool import (
            delegable_agent_alias_map,
            delegable_agent_name_aliases,
            has_delegation_tool,
            is_delegation_explicitly_disabled,
        )

        # 所有具备委派能力的智能体（主助手 + 配置了 sub_agent_call 的专家团主专家）
        # 均应拿到可用成员别名与能力映射，使显式点名/批量委派预检对专家团同样生效。
        if not has_delegation_tool(self.config):
            return None, {}, {}
        if is_delegation_explicitly_disabled(getattr(self.config, "tools", None)):
            return set(), {}, {}
        try:
            # 优先复用本轮 AssembleStep._fetch_roster 已解析并挂到上下文的快照，
            # 避免同一轮重复查库和权限校验。
            current_ctx = get_current_agent_context()
            snapshot = (
                getattr(current_ctx, "delegable_agents_snapshot", None)
                if current_ctx is not None
                and str(getattr(current_ctx, "agent_id", "") or "")
                == str(getattr(self.config, "agent_id", "") or "")
                else None
            )
            if snapshot is not None:
                delegable_agents = list(snapshot)
            else:
                from app.services.ai.agent_roster import (
                    resolve_delegable_system_agents_for_user,
                )

                async with AsyncSessionLocal() as session:
                    # 与目录/专家清单/通讯录共用同一出口；走 UI 可见性口径会因拿不到 user
                    # 而恒空，导致别名集合与能力候选都为空、模型挑不到委派目标。
                    # configured_tools 让调度白名单在这里同样生效——否则别名集合会放过
                    # 被白名单挡掉的智能体，模型以为能调、实际必被拒。
                    delegable_agents = await resolve_delegable_system_agents_for_user(
                        session,
                        user_info=self.user_info,
                        current_agent_id=self.config.agent_id,
                        configured_tools=getattr(self.config, "tools", None),
                    )
            return (
                delegable_agent_name_aliases(delegable_agents),
                self._build_sub_agent_candidates_by_capability(delegable_agents),
                delegable_agent_alias_map(delegable_agents),
            )
        except Exception as exc:
            logger.warning("[AssistantAgentRunner] Failed to resolve sub-agent availability: %s", exc)
            return None, {}, {}

    async def _resolve_available_sub_agent_names(self) -> Optional[Set[str]]:
        names, _, _ = await self._resolve_available_sub_agent_delegation_info()
        return names

    @staticmethod
    def _append_tool_nudge(system_content: str, message: str) -> str:
        """把工具便签追加到 System Prompt **末尾**，而不是拼在最前面。

        稳定前缀（平台规则 + 智能体发布提示词）必须保持从第 0 个字符开始一致，否则
        每一轮命中 nudge（查数、知识库、显式点名、todo、Office 等）都会让供应商的
        prefix cache 整段失效。追加到末尾既保住可缓存前缀，也贴合长上下文里
        「末尾内容注意力更强」的阅读习惯。
        """
        nudge = str(message or "").strip()
        if not nudge:
            return system_content
        base = str(system_content or "").rstrip()
        return f"{base}\n\n{nudge}" if base else nudge

    async def _prefetch_auto_delegation_knowledge_catalog(self, user_query: str) -> None:
        """在自动委派主链路下，仅对命中知识库候分词的请求按需预取授权知识库目录。

        避免绕过授权目录的高置信匹配而仅凭泛化词误委派知识库子代理，同时对非知识库请求保持零 DB 开销。
        本轮会在 ``_execute_raw``（外层接地门禁）与 ``_execute_core``（内层预检）各调一次，
        幂等键按 ``plain_query`` 绑定，第二次命中即直接返回。
        """
        from app.utils.skill_metadata import extract_plain_user_query

        plain_query = extract_plain_user_query(user_query)
        if getattr(self, "_cached_knowledge_catalog_query", None) == plain_query:
            return
        if self.turn_decision is None:
            # 路由结论还没就绪时**不能**写幂等键：否则同一个 query 后续调用会被永久跳过，
            # 目录永远加载不到。这里只作废旧目录，等 turn_decision 就绪后重新判定。
            self._cached_knowledge_catalog = None
            return
        self._cached_knowledge_catalog_query = plain_query
        self._cached_knowledge_catalog = None
        if (
            self.turn_decision.provenance != "automatic_delegation"
            or getattr(self.turn_decision, "knowledge_catalog_status", None)
        ):
            return
        if not looks_like_knowledge_query(plain_query):
            return
        user_info = self.user_info or {}
        raw_uid = user_info.get("user_id") or user_info.get("id")
        if raw_uid is None:
            return
        try:
            uid = int(raw_uid)
        except (TypeError, ValueError):
            return
        try:
            from app.services.ai.knowledge_catalog import load_authorized_knowledge_catalog

            self._cached_knowledge_catalog = await load_authorized_knowledge_catalog(
                user_id=uid,
                user_name=user_info.get("user_name") or user_info.get("username"),
                is_admin=user_info.get("role") == "admin",
            )
        except Exception as exc:
            logger.debug("[AssistantAgentRunner] Prefetch knowledge catalog skipped: %s", exc)
            self._cached_knowledge_catalog = None

    def _resolve_grounding_request_decision(self, user_query: str) -> RequestDecision:
        if self.turn_decision is not None:
            decision = self.turn_decision.to_request_decision()
            if getattr(decision, "knowledge_catalog_status", None):
                return decision
            if decision.source not in {RequestSource.UNKNOWN, RequestSource.GENERAL}:
                return decision
            current_ctx = get_current_agent_context()
            # 「本轮显式知识库上下文」严格只认本轮证据（本轮请求手选/会话固定知识库，
            # 或最后一条 user 消息的知识库附件），不得把历史消息里曾经挂过的知识库附件
            # 当成本轮强开知识库路由的信号（见 request_decision.py 契约）。
            # 智能体发布版本绑定的库属于**能力**而非本轮证据，由 ``has_knowledge_binding`` 表达。
            if current_ctx is None:
                has_explicit_knowledge_context = False
            elif getattr(current_ctx, "current_turn_knowledge_dataset_ids", None) is not None:
                has_explicit_knowledge_context = bool(
                    current_ctx.current_turn_knowledge_dataset_ids
                )
            else:
                # 兼容未经过 AssembleStep 直接构造 AgentContext 的调用/单测
                has_explicit_knowledge_context = bool(
                    getattr(current_ctx, "knowledge_dataset_ids", None)
                )
            knowledge_catalog = getattr(self, "_cached_knowledge_catalog", None)
            inferred = resolve_request_decision(
                user_query,
                semantic_intent=self.turn_decision.semantic_intent,
                semantic_confidence=self.turn_decision.semantic_confidence,
                semantic_domain=self.turn_decision.semantic_domain,
                semantic_operation=self.turn_decision.semantic_operation,
                fact_kind=self.turn_decision.fact_kind,
                freshness_requirement=self.turn_decision.freshness_requirement,
                time_scope=self.turn_decision.time_scope,
                reference_mode=self.turn_decision.reference_mode,
                needs_fresh_data=self.turn_decision.needs_fresh_data,
                max_age_seconds=self.turn_decision.max_age_seconds,
                requires_source_timestamp=self.turn_decision.requires_source_timestamp,
                has_explicit_knowledge_context=has_explicit_knowledge_context,
                knowledge_catalog=knowledge_catalog,
            )
            if inferred.source is not RequestSource.UNKNOWN:
                return inferred
            is_auto_delegation = self.turn_decision.provenance == "automatic_delegation"
            if (
                self._is_direct_agent_selection() or is_auto_delegation
            ) and looks_like_strong_business_data_request(user_query):
                return resolve_request_decision(
                    user_query,
                    semantic_intent=IntentType.DATA_QUERY,
                    semantic_confidence=1.0,
                    has_explicit_knowledge_context=has_explicit_knowledge_context,
                    knowledge_catalog=knowledge_catalog,
                )
            return decision
        return RequestDecision(
            source=RequestSource.UNKNOWN,
            capability=RequestCapability.ANSWER,
            confidence=0.0,
            reasoning="missing turn decision",
        )

    @staticmethod
    def _parse_grounding_retry_evidence_types(action: Any) -> frozenset[EvidenceType]:
        if not isinstance(action, dict) or action.get("type") != "retry":
            return frozenset()
        evidence_types: set[EvidenceType] = set()
        for value in action.get("required_evidence_types") or []:
            try:
                evidence_types.add(EvidenceType(value))
            except (TypeError, ValueError):
                continue
        return frozenset(evidence_types)

    @staticmethod
    def _select_grounding_retry_tool(
        tools: List[Any],
        required_types: frozenset[EvidenceType],
    ) -> Any:
        if not required_types:
            return None
        return next(
            (
                tool
                for tool in tools
                if bool(
                    frozenset(getattr(tool, "evidence_types", None) or ())
                    & required_types
                )
            ),
            None,
        )

    @staticmethod
    def _should_buffer_grounding_output(
        requirement: FactRequirement,
        *,
        run_data_guard: bool,
    ) -> bool:
        return bool(
            run_data_guard
            or requirement.required
            or requirement.scrutinize_unknown_output
        )

    def _should_enable_candidate_answer_streaming(
        self,
        *,
        grounding_enabled: bool,
        grounding_requirement: FactRequirement,
        run_data_guard: bool,
        evidence_contracts: tuple[dict[str, Any], ...],
    ) -> bool:
        """仅为没有当轮证据责任的一般对话放开候选正文。

        判断基于路由和已建立的证据合同，而非文本启发式；任何无法确认
        责任边界的旧入口都保持保守协议。是否缓冲 grounding 输出在此处
        收敛推导，调用方无需重复计算。
        """
        decision = self.turn_decision
        if not (
            decision is not None
            and str(decision.turn_kind or "").strip().lower() == "general"
        ):
            return False
        buffer_output = (
            grounding_enabled
            and self._should_buffer_grounding_output(
                grounding_requirement,
                run_data_guard=run_data_guard,
            )
        )
        return bool(
            not grounding_requirement.required
            and not grounding_requirement.scrutinize_unknown_output
            and not buffer_output
            and not evidence_contracts
        )

    @staticmethod
    def _normalize_grounding_block_mode(value: Any) -> str:
        mode = str(value or "strict_buffer").strip().lower()
        return mode if mode in {"strict_buffer", "stream_with_retraction"} else "strict_buffer"

    @staticmethod
    def _grounding_decision_metadata(requirement: FactRequirement) -> Dict[str, Any]:
        return {
            "decision_origin": requirement.decision_origin,
            "decision_confidence": requirement.decision_confidence,
            "evidence_mode": requirement.evidence_mode,
            "accepted_evidence_types": sorted(
                evidence_type.value for evidence_type in requirement.accepted_types
            ),
            "decision_conflicts": list(requirement.decision_conflicts),
        }

    @staticmethod
    def _resolve_current_turn_evidence_types(
        tool_name: str,
        tools: List[Any],
    ) -> frozenset[EvidenceType]:
        """Return evidence types that make a mounted tool a current-turn source."""
        normalized_name = str(tool_name or "").strip()
        target_tool = next(
            (
                tool
                for tool in tools or []
                if str(getattr(tool, "name", "") or "").strip() == normalized_name
            ),
            None,
        )
        if target_tool is None:
            return frozenset()

        from app.services.ai.tool_policy import resolve_tool_metadata

        evidence_types = frozenset(getattr(target_tool, "evidence_types", None) or ())
        permission_scope = str(
            getattr(target_tool, "permission_scope", "") or ""
        ).strip().lower()
        try:
            metadata = resolve_tool_metadata(target_tool)
        except Exception:
            # 预检异常时仍依据运行时的最小安全声明判断证据类型，避免异常路径
            # 把严格门禁一并绕过。
            return evidence_types if permission_scope == "read" else frozenset()
        if getattr(metadata, "nudge_mode", "") != "evidence":
            return frozenset()
        return evidence_types

    @staticmethod
    def _build_tool_preflight_evidence_metadata(
        tool_nudge: Any,
        tools: List[Any],
        evidence_contracts: Optional[List[Any]] = None,
        *,
        grounding_enabled: bool = True,
    ) -> Dict[str, Any]:
        """Return safe metadata for a nudge that requires current-turn evidence."""
        evidence_types = AssistantAgentRunner._resolve_current_turn_evidence_types(
            str(getattr(tool_nudge, "tool_name", "") or ""),
            tools,
        )
        required = bool(
            grounding_enabled
            and getattr(tool_nudge, "should_force_first_call", False)
            and evidence_types
        )
        metadata: Dict[str, Any] = {
            "current_turn_evidence_required": required,
            "required_evidence_types": sorted(
                str(getattr(item, "value", item)) for item in evidence_types
            )
            if required
            else [],
        }
        if evidence_contracts:
            metadata["evidence_contracts"] = [
                contract.to_dict()
                if hasattr(contract, "to_dict")
                else dict(contract)
                for contract in evidence_contracts
            ]
        return metadata

    @staticmethod
    def _parse_evidence_contracts(raw_contracts: Any) -> tuple[dict[str, Any], ...]:
        if not isinstance(raw_contracts, list):
            return ()
        contracts: list[dict[str, Any]] = []
        for raw in raw_contracts:
            if not isinstance(raw, dict):
                continue
            tool_name = str(raw.get("tool_name") or "").strip()
            evidence_types: list[str] = []
            for value in raw.get("required_evidence_types") or []:
                try:
                    evidence_types.append(EvidenceType(value).value)
                except (TypeError, ValueError):
                    continue
            if tool_name and evidence_types:
                contracts.append(
                    {
                        "tool_name": tool_name,
                        "required_evidence_types": sorted(set(evidence_types)),
                        "freshness": str(raw.get("freshness") or "current_turn"),
                    }
                )
        return tuple(contracts)

    @staticmethod
    def _resolve_contract_freshness(value: Any) -> FactFreshness | None:
        normalized = str(value or "current_turn").strip().lower()
        if normalized == "current_turn":
            return FactFreshness.DYNAMIC
        try:
            return FactFreshness(normalized)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _resolve_resume_evidence_contracts(
        state: Dict[str, Any],
        tools: List[Any] | None = None,
    ) -> tuple[dict[str, Any], ...]:
        """只恢复首次预检保存的合同，不在 resume 热路径重新规划。

        ``tools`` 参数保留是为了兼容已有测试和外部调用方，但有意不使用。
        旧快照没有合同字段时按空合同继续，由当前轮已有的工具结果/grounding
        门禁负责校验，避免工具集变更后凭用户原话生成一套不一致的新合同。
        """
        if "evidence_contracts" in state:
            return AssistantAgentRunner._parse_evidence_contracts(
                state.get("evidence_contracts")
            )
        return ()

    @staticmethod
    def _evidence_contracts_satisfied(
        contracts: tuple[dict[str, Any], ...],
        *,
        candidate_text: str,
        ledger: EvidenceLedger,
    ) -> tuple[bool, str]:
        if not contracts:
            return True, ""
        try:
            has_concrete_claim = (
                contains_grounding_fact_signal(candidate_text)
                and not is_non_concrete_execution_summary(candidate_text)
            )
        except Exception:
            has_concrete_claim = True
        allow_truncated = not requires_complete_result_evidence(candidate_text)
        for contract in contracts:
            try:
                required_types = frozenset(
                    EvidenceType(value)
                    for value in contract["required_evidence_types"]
                )
            except (TypeError, ValueError, KeyError):
                return False, "evidence contract contains an invalid evidence type"
            freshness = AssistantAgentRunner._resolve_contract_freshness(
                contract.get("freshness")
            )
            if freshness is None:
                return False, "evidence contract contains an invalid freshness"
            producer = contract["tool_name"]
            if not ledger.has_fresh_evidence_from_producer(
                producer,
                required_types,
                freshness=freshness,
                allow_reuse=freshness is FactFreshness.REUSE_PREVIOUS,
                allow_truncated=allow_truncated,
            ):
                return False, f"evidence contract missing fresh receipt from {producer}"
            if has_concrete_claim and not ledger.has_candidate_overlap_from_producer(
                candidate_text,
                producer,
                required_types,
                freshness=freshness,
                allow_reuse=freshness is FactFreshness.REUSE_PREVIOUS,
                allow_truncated=allow_truncated,
            ):
                return False, f"answer is not correlated with evidence contract {producer}"
        return True, ""

    @staticmethod
    def _should_block_current_turn_evidence(
        *,
        grounding_decision: Any,
        contracts_satisfied: bool,
        contracts_reason: str,
        required_evidence_types: frozenset[EvidenceType],
    ) -> bool:
        """按风险等级决定阻断当前轮具体结论还是降级提示。

        没有成功收据、证据过期、来源冲突和合同格式错误意味着事实没有可靠
        来源，必须阻断。若对应外部工具已经成功返回，仅因模型改写后无法通过
        marker 关联校验，则保留回答并提示用户核对，避免把合理的自然语言改写
        当成硬错误。内部数据和知识库仍属于高风险事实域，不走该降级路径。
        """
        reason = str(contracts_reason or "").strip().lower()
        correlation_only = reason.startswith(
            "answer is not correlated with evidence contract"
        ) or str(getattr(grounding_decision, "reason", "")).strip().lower() == (
            "matching evidence type exists but the answer is not correlated with its content"
        )
        if correlation_only and not (
            required_evidence_types
            & {EvidenceType.INTERNAL_DATA, EvidenceType.INTERNAL_KNOWLEDGE}
        ):
            return False

        if not contracts_satisfied:
            return True

        risk_level = getattr(grounding_decision, "risk_level", None)
        try:
            return GroundingRiskLevel(risk_level) is GroundingRiskLevel.HIGH
        except (TypeError, ValueError):
            return True

    @staticmethod
    def _build_downgraded_grounding_warning(
        *,
        grounding_audit: Any,
        grounding_decision: Any,
        contracts_reason: str,
    ) -> Dict[str, Any]:
        """为已取证但关联度不足的回答生成中风险提示。"""
        warning_chunk = getattr(grounding_audit, "warning_chunk", None)
        warning_risk = (
            warning_chunk.get("grounding_risk")
            if isinstance(warning_chunk, dict)
            else None
        )
        if not isinstance(warning_risk, dict) or warning_risk.get("level") == "high":
            return GroundingService.warning_chunk(
                risk_level=GroundingRiskLevel.MEDIUM,
                reason=(
                    contracts_reason
                    or "matching evidence exists but answer correlation is incomplete"
                ),
                required_types=getattr(
                    grounding_decision, "required_evidence_types", frozenset()
                ),
                available_types=getattr(
                    grounding_decision, "available_evidence_types", frozenset()
                ),
            )
        return warning_chunk

    @staticmethod
    def _current_turn_grounding_ledger(ledger: EvidenceLedger) -> EvidenceLedger:
        """构造只含当前轮可复核收据的审计视图。"""
        reusable_freshness = FactFreshness.REUSE_PREVIOUS.value
        snapshot = ledger.to_snapshot()
        current_turn_snapshot = [
            receipt
            for receipt in snapshot
            if receipt.get("freshness") != reusable_freshness
        ]
        if len(current_turn_snapshot) == len(snapshot):
            return ledger
        return EvidenceLedger.from_snapshot(
            current_turn_snapshot,
            user_id=ledger.user_id,
            conversation_id=ledger.conversation_id,
        )

    def _resolve_turn_grounding_requirement(
        self,
        user_query: str,
        ctx: Any,
    ) -> FactRequirement:
        requirement = resolve_fact_requirement(
            self._resolve_grounding_request_decision(user_query)
        )
        grounding_action = (
            self.execution_options.get("grounding_action")
            if self._grounding_enabled()
            else None
        )
        if isinstance(grounding_action, dict) and grounding_action.get("type") == "method":
            return FactRequirement(
                required=False,
                accepted_types=frozenset(),
                scrutinize_unknown_output=True,
                evidence_mode="optional",
                decision_origin="explicit",
                decision_confidence=1.0,
            )
        retry_types = self._parse_grounding_retry_evidence_types(
            grounding_action
        )
        if retry_types:
            return FactRequirement(
                required=True,
                accepted_types=retry_types,
                evidence_mode="required",
                decision_origin="explicit",
                decision_confidence=1.0,
            )
        current_turn_paths = getattr(ctx, "current_turn_attachment_paths", None) or []
        references_file = bool(
            re.search(r"(?:附件|文件|文档|表格|工作簿|日志)(?:里|中|内|的|内容|数据)?", user_query or "", re.I)
        )
        references_attachment_continuation = bool(
            re.search(
                r"(?:第?\s*[一二三四五六七八九十百两\d]+\s*页|上一页|下一页|"
                r"第?\s*[一二三四五六七八九十百两\d]+\s*(?:个)?(?:sheet|工作表)|"
                r"sheet\s*\d+)",
                user_query or "",
                re.I,
            )
        )
        has_relevant_attachment = bool(current_turn_paths) or bool(
            getattr(ctx, "authorized_attachment_paths", None)
            and (references_file or references_attachment_continuation)
        )
        if has_relevant_attachment:
            return replace(
                requirement,
                required=True,
                accepted_types=(
                    requirement.accepted_types
                    | frozenset({EvidenceType.USER_FILE})
                ),
            )
        return requirement

    @staticmethod
    def _refine_unknown_requirement_from_evidence(
        requirement: FactRequirement,
        *,
        user_query: str,
        ledger: EvidenceLedger,
    ) -> FactRequirement:
        if not requirement.scrutinize_unknown_output:
            return requirement

        from app.services.ai.memory_recall_policy import (
            looks_like_cross_session_recall_query,
        )
        from app.utils.skill_metadata import extract_plain_user_query

        plain_query = extract_plain_user_query(user_query)
        signal_contracts = (
            (looks_like_strong_business_data_request(plain_query), EvidenceType.INTERNAL_DATA),
            (
                looks_like_web_search_query(plain_query)
                or looks_like_dynamic_public_fact_query(plain_query)
                or looks_like_public_profile_lookup(plain_query),
                EvidenceType.PUBLIC_WEB,
            ),
            (looks_like_runtime_diagnostic_query(plain_query), EvidenceType.RUNTIME_STATE),
            (looks_like_knowledge_query(plain_query), EvidenceType.INTERNAL_KNOWLEDGE),
            (
                looks_like_cross_session_recall_query(plain_query),
                EvidenceType.CONVERSATION_MEMORY,
            ),
        )
        for has_signal, evidence_type in signal_contracts:
            if has_signal and ledger.has_valid_evidence({evidence_type}):
                return replace(
                    requirement,
                    required=True,
                    accepted_types=frozenset({evidence_type}),
                    evidence_mode="required",
                    decision_origin="lexical",
                    decision_confidence=1.0,
                )
        return requirement

    async def _merge_agent_context_event_stream(
        self,
        core_stream: AsyncGenerator[Dict[str, Any], None],
        ctx: Any,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """合并主执行流与 ctx.event_queue 旁路事件流，并保证尾部队列事件无损排空。"""
        from app.core.context import set_agent_context

        event_queue: asyncio.Queue = asyncio.Queue()
        # 记下原来的队列，收尾时归还。知识库 runner 每次反思重试都会再合并一层，
        # 若把 ctx.event_queue 永久留在自己的局部队列上，合并结束后才投递的旁路事件
        # （沙箱进度、todo 快照、后台任务）会进一个再没人消费的队列，永久丢失。
        previous_event_queue = getattr(ctx, "event_queue", None) if ctx is not None else None
        if ctx is not None:
            ctx.event_queue = event_queue
        out_queue: asyncio.Queue = asyncio.Queue()

        async def read_core() -> None:
            if ctx:
                set_agent_context(ctx)
            try:
                async for chunk in core_stream:
                    await out_queue.put(("core", chunk))
            except asyncio.CancelledError:
                await out_queue.put(("cancelled", None))
                raise
            except Exception as exc:
                await out_queue.put(("error", exc))
            finally:
                await out_queue.put(("core_done", None))

        async def read_queue() -> None:
            try:
                while True:
                    item = await event_queue.get()
                    if item == "DONE":
                        event_queue.task_done()
                        break
                    await out_queue.put(("queue", item))
                    event_queue.task_done()
            except asyncio.CancelledError:
                pass
            finally:
                with contextlib.suppress(Exception):
                    out_queue.put_nowait(("queue_done", None))

        t1 = asyncio.create_task(read_core())
        t2 = asyncio.create_task(read_queue())

        core_done = False
        queue_done = False
        try:
            while not (core_done and queue_done) or not out_queue.empty():
                tag, val = await out_queue.get()
                if tag == "core":
                    yield val
                elif tag == "queue":
                    yield val
                elif tag == "cancelled":
                    raise asyncio.CancelledError()
                elif tag == "core_done":
                    core_done = True
                    # 主流已结束，向 event_queue 发送排空哨兵，让 read_queue 将队列内
                    # 剩余子代理/工具日志全部转入 out_queue 后再自然收尾，避免固定超时竞态丢事件。
                    event_queue.put_nowait("DONE")
                elif tag == "queue_done":
                    queue_done = True
                elif tag == "error":
                    raise val
                out_queue.task_done()
        finally:
            t1.cancel()
            t2.cancel()
            for pending in (t1, t2):
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await pending
            with contextlib.suppress(Exception):
                event_queue.put_nowait("DONE")
            if ctx is not None:
                ctx.event_queue = previous_event_queue

    async def execute(
        self,
        history: List[Dict[str, str]],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        from app.services.ai.runtime.agentscope.trace_context import TraceSpanContext
        async with TraceSpanContext(
            trace_buffer=self.trace_buffer,
            event_type="agent_execution",
            span_name="AssistantAgentRunner",
        ):
            async for chunk in self._execute_raw(history):
                yield chunk

    async def _execute_raw(
        self,
        history: List[Dict[str, str]]
    ) -> AsyncGenerator[Dict[str, Any], None]:
        from app.utils.skill_metadata import extract_plain_user_query

        user_query = self._current_user_query(history)
        plain_user_query = extract_plain_user_query(user_query)
        grounding_enabled = self._grounding_enabled()
        run_data_guard = (
            grounding_enabled
            and self._should_run_data_hallucination_guard(plain_user_query)
        )
        ctx = self._ensure_agent_context()
        shared_ledger = (
            getattr(ctx, "grounding_evidence_ledger", None)
            if getattr(ctx, "delegation_depth", 0) > 0
            else None
        )
        self._evidence_ledger = shared_ledger or EvidenceLedger(
            user_id=self._runtime_user_id(),
            conversation_id=self.conversation_id,
        )
        ctx.grounding_evidence_ledger = self._evidence_ledger
        # 本轮知识库引用编号台账：工具用它发放整轮全局唯一的 [ID:n]，回答收尾时
        # 才能把正文里的引用反查回正确的切片，避免多次检索导致引用错配。
        new_turn_knowledge_citation_ledger(ctx)
        # 在外层计算 grounding_requirement 之前先完成自动委派知识库目录按需预取，
        # 保证外层接地门禁与内层 _execute_core 预检使用完全一致的目录证据。
        await self._prefetch_auto_delegation_knowledge_catalog(plain_user_query)
        grounding_requirement = (
            self._resolve_turn_grounding_requirement(plain_user_query, ctx)
            if grounding_enabled
            else FactRequirement(required=False, accepted_types=frozenset())
        )
        buffer_output = (
            grounding_enabled
            and self._should_buffer_grounding_output(
                grounding_requirement,
                run_data_guard=run_data_guard,
            )
        )

        chunks_buffer = []
        full_text = ""
        has_attempted_tool = False
        self_interrupted = False
        subagent_handoff_interrupted = False
        trace_start_index = len(self.trace_buffer)
        strict_tool_evidence_required = False
        strict_tool_evidence_types = frozenset()
        strict_evidence_contracts: tuple[dict[str, Any], ...] = ()
        grounding_block_mode = self._normalize_grounding_block_mode(
            self.execution_options.get("grounding_block_mode")
        )

        from app.core.context import set_agent_context

        async for chunk in self._merge_agent_context_event_stream(self._execute_core(history), ctx):
            if is_interrupt_sse_chunk(chunk):
                if _is_subagent_handoff_interrupt_chunk(chunk):
                    subagent_handoff_interrupted = True
                else:
                    self_interrupted = True

            if (
                chunk.get("type") == "log"
                and chunk.get("category") == "tool_preflight"
                and grounding_enabled
                and chunk.get("current_turn_evidence_required") is True
            ):
                parsed_types = set()
                for raw_type in chunk.get("required_evidence_types") or []:
                    try:
                        parsed_types.add(EvidenceType(raw_type))
                    except (TypeError, ValueError):
                        continue
                if parsed_types:
                    strict_tool_evidence_required = True
                    strict_tool_evidence_types = frozenset(parsed_types)
                    strict_evidence_contracts = self._parse_evidence_contracts(
                        chunk.get("evidence_contracts")
                    )
                    grounding_block_mode = self._normalize_grounding_block_mode(
                        chunk.get("grounding_block_mode", grounding_block_mode)
                    )
                    buffer_output = True
                    grounding_requirement = replace(
                        grounding_requirement,
                        required=True,
                        accepted_types=strict_tool_evidence_types,
                        block_unsupported_facts=True,
                        freshness=FactFreshness.DYNAMIC,
                        allow_conversation_reuse=False,
                        evidence_mode="required",
                        decision_origin="tool_preflight",
                        decision_confidence=1.0,
                    )

            if self._chunk_indicates_tool_attempt(chunk):
                has_attempted_tool = True

            if buffer_output:
                full_text = process_narration_events.accumulate_visible_answer(full_text, chunk)
            should_buffer_chunk = buffer_output and (
                _is_grounding_bufferable_chunk(chunk)
                or (
                    strict_tool_evidence_required
                    and _is_strict_evidence_bufferable_chunk(chunk)
                )
            )
            stream_strict_chunk = (
                strict_tool_evidence_required
                and grounding_block_mode == "stream_with_retraction"
                and _is_strict_evidence_bufferable_chunk(chunk)
            )
            if should_buffer_chunk and not stream_strict_chunk:
                chunks_buffer.append(chunk)
            else:
                yield chunk

        if not buffer_output:
            return

        # 权限确认/外部执行挂起时，当前轮尚未完成，不能提前把暂存文本判定为无证据。
        # 恢复入口会根据挂起的工具重新建立同一轮证据门禁。
        # 若因自身挂起丢弃了 chunks_buffer 中的暂存正文，同步清理未下发给用户的 synthesis 轨迹，
        # 避免出现「轨迹有最终回答、对话区空白」的账目分裂。
        if self_interrupted:
            if chunks_buffer:
                self._prune_unemitted_synthesis_traces(trace_start_index)
            return

        # 仅发生子代理旁路交接挂起时，父轮次当场结束（不走主会话 resume）。
        # 若主助手未产出任何引导正文则直接结束，避免对着空文本误触发 grounding 降级文案；
        # 若主助手已生成引导正文，则继续走完下方 grounding 审核，既不丢弃正文也不绕过反幻觉门禁。
        if subagent_handoff_interrupted and not chunks_buffer and not full_text.strip():
            return

        should_intercept = (
            run_data_guard
            and not has_attempted_tool
            and self._is_hallucinated_data_reply(full_text)
        )

        audit_ledger = (
            self._current_turn_grounding_ledger(self._evidence_ledger)
            if strict_tool_evidence_required
            else self._evidence_ledger
        )
        evaluated_requirement = self._refine_unknown_requirement_from_evidence(
            grounding_requirement,
            user_query=user_query,
            ledger=audit_ledger,
        )
        grounding_audit = GroundingService.audit(
            requirement=evaluated_requirement,
            candidate_text=full_text,
            ledger=audit_ledger,
        )
        grounding_decision = grounding_audit.decision
        contracts_satisfied, contracts_reason = self._evidence_contracts_satisfied(
            strict_evidence_contracts,
            candidate_text=full_text,
            ledger=audit_ledger,
        )
        current_turn_evidence_blocked = self._should_block_current_turn_evidence(
            grounding_decision=grounding_decision,
            contracts_satisfied=contracts_satisfied,
            contracts_reason=contracts_reason,
            required_evidence_types=strict_tool_evidence_types,
        )

        if strict_tool_evidence_required and (
            grounding_audit.should_warn or not contracts_satisfied
        ):
            if current_turn_evidence_blocked:
                logger.warning(
                    "[AssistantAgentRunner] Current-turn evidence gate blocked answer: %s",
                    contracts_reason or grounding_decision.reason,
                )
                guidance = GroundingService.guided_response(
                    candidate_text=full_text,
                    reason=grounding_decision.reason,
                    required_types=frozenset(
                        strict_tool_evidence_types
                        or grounding_decision.required_evidence_types
                    ),
                    available_types=grounding_decision.available_evidence_types,
                    contracts_reason=contracts_reason,
                )
                yield {
                    "type": "log",
                    "id": f"grounding_guidance_{uuid.uuid4().hex[:8]}",
                    "title": "已切换为安全说明",
                    "details": (
                        "当前没有足够可核对依据，未展示未经核实的具体结论；"
                        "可以补充查询条件后继续。"
                    ),
                    "status": "warning",
                    "category": "grounding",
                    "grounding_downgraded": True,
                    "grounding_decision": self._grounding_decision_metadata(
                        evaluated_requirement
                    ),
                }
                self._sync_downgraded_synthesis_trace(trace_start_index, guidance.content)
                if grounding_block_mode == "stream_with_retraction":
                    yield {
                        "type": "retraction",
                        "content": guidance.content,
                        "grounding_downgraded": True,
                        "final": True,
                    }
                else:
                    yield {
                        "type": "answer_delta",
                        "content": guidance.content,
                        "phase": "synthesis",
                        "grounding_downgraded": True,
                    }
            else:
                logger.warning(
                    "[AssistantAgentRunner] Current-turn evidence gate downgraded to warning: %s",
                    contracts_reason or grounding_decision.reason,
                )
                for chunk in chunks_buffer:
                    yield chunk
                yield {
                    "type": "log",
                    "id": f"grounding_warning_{uuid.uuid4().hex[:8]}",
                    "title": "事实来源风险提示已追加",
                    "details": (
                        "本轮已获得工具结果，但回答与结果的关联度不足，"
                        "已保留回答并提示核对原始来源。"
                    ),
                    "status": "warning",
                    "category": "grounding",
                    "grounding_blocked": False,
                    "grounding_downgraded": True,
                    "grounding_decision": self._grounding_decision_metadata(
                        evaluated_requirement
                    ),
                }
                yield self._build_downgraded_grounding_warning(
                    grounding_audit=grounding_audit,
                    grounding_decision=grounding_decision,
                    contracts_reason=contracts_reason,
                )
        elif should_intercept:
            logger.warning(
                f"[AssistantAgentRunner] Potential hallucination retained with risk warning. "
                f"run_data_guard={run_data_guard}, has_attempted_tool={has_attempted_tool}. "
                f"looks_hallucinated={self._is_hallucinated_data_reply(full_text)}. "
                f"Generated: {full_text[:200]}..."
            )
            for chunk in chunks_buffer:
                yield chunk
            yield {
                "type": "log",
                "id": f"data_general_guard_{uuid.uuid4().hex[:8]}",
                "title": "事实来源风险提示已追加",
                "details": "检测到回答包含尚未完全核实的内部数据表述，已保留正文并追加风险提示。",
                "status": "warning",
                "category": "grounding",
                "grounding_decision": self._grounding_decision_metadata(
                    evaluated_requirement
                ),
            }
            yield GroundingService.warning_chunk(
                risk_level=GroundingRiskLevel.HIGH,
                reason="legacy data hallucination signal matched without a trusted tool attempt",
                required_types=frozenset({EvidenceType.INTERNAL_DATA}),
                available_types=self._evidence_ledger.available_evidence_types,
            )
        elif grounding_audit.should_warn:
            logger.warning(
                "[AssistantAgentRunner] Ungrounded factual response retained with warning: %s",
                grounding_decision.reason,
            )
            for chunk in chunks_buffer:
                yield chunk
            yield {
                "type": "log",
                "id": f"grounding_{uuid.uuid4().hex[:8]}",
                "title": "事实来源风险提示已追加",
                "details": grounding_decision.reason,
                "status": "warning",
                "category": "grounding",
                "grounding_decision": self._grounding_decision_metadata(
                    evaluated_requirement
                ),
            }
            yield grounding_audit.warning_chunk
        else:
            for chunk in chunks_buffer:
                yield chunk

        # 回答已完整产出，此刻才能判定模型真正引用了哪些知识库切片（工具路径引用量）。
        await self._record_knowledge_citation_metrics(full_text, ctx)

    def _prune_unemitted_synthesis_traces(self, start_index: int) -> None:
        """丢弃被严格缓冲拦截、未下发给用户的本轮 synthesis 轨迹。

        仅作用于本轮（`start_index` 之后）且属于当前主助手自身（无 `subagent` 元数据）的
        `event_type == "synthesis"` 步骤：0-token 步骤直接移除；若该步骤承载独立合成模型的
        非零 Token（如 synthesis_fallback），保留计量但清除未下发正文并标注 suppressed。
        """
        if not self.trace_buffer or start_index >= len(self.trace_buffer):
            return
        kept = list(self.trace_buffer[:start_index])
        for step in self.trace_buffer[start_index:]:
            meta = getattr(step, "meta_info", None)
            is_subagent_step = isinstance(meta, dict) and bool(meta.get("subagent"))
            if getattr(step, "event_type", None) != "synthesis" or is_subagent_step:
                kept.append(step)
                continue
            has_tokens = bool(
                (getattr(step, "prompt_tokens", 0) or 0)
                or (getattr(step, "completion_tokens", 0) or 0)
                or (getattr(step, "total_tokens", 0) or 0)
            )
            if not has_tokens:
                continue
            step.tool_output = {"content": "", "suppressed_by_interrupt": True}
            step.raw_log = ""
            kept.append(step)
        self.trace_buffer[:] = kept

    def _sync_downgraded_synthesis_trace(
        self,
        start_index: int,
        replacement_content: str,
    ) -> None:
        """grounding 门禁将正文降级替换为安全说明后，同步更新轨迹里的 synthesis 内容。"""
        if not self.trace_buffer or start_index >= len(self.trace_buffer):
            return
        for idx in range(len(self.trace_buffer) - 1, start_index - 1, -1):
            step = self.trace_buffer[idx]
            meta = getattr(step, "meta_info", None)
            is_subagent_step = isinstance(meta, dict) and bool(meta.get("subagent"))
            if getattr(step, "event_type", None) == "synthesis" and not is_subagent_step:
                step.tool_output = {
                    "content": replacement_content,
                    "grounding_downgraded": True,
                }
                step.raw_log = replacement_content
                break

    async def _record_knowledge_citation_metrics(self, full_text: str, ctx: Any) -> None:
        """统计本轮回答里真正被引用的知识库切片。

        引用量只能靠扫回答正文的 `[ID:n]` 得到，因此必须等回答生成完毕；编号由知识库
        工具经引用台账在整轮内全局发放，所以可以直接反查回切片元数据。埋点属旁路统计，
        失败绝不影响回答产出。
        """
        try:
            ledger = (
                getattr(ctx, "knowledge_citation_ledger", None) if ctx is not None else None
            )
            entries = getattr(ledger, "entries", None)
            if not entries or not full_text:
                return

            import re

            cited_ref_ids = set(re.findall(r"\[ID:\s*(\d+)\]", full_text))
            if not cited_ref_ids:
                return

            from app.services.knowledge_metrics_service import KnowledgeMetricsService

            await KnowledgeMetricsService.record_citation_hits_for_refs(entries, cited_ref_ids)
        except Exception as metric_err:
            logger.warning(
                "[AssistantAgentRunner] Knowledge citation metrics recording failed: %s",
                metric_err,
            )

    async def _execute_core(
        self,
        history: List[Dict[str, str]]
    ) -> AsyncGenerator[Dict[str, Any], None]:
        from app.services.ai.multimodal_support import (
            resolve_gate_model_names,
            run_multimodal_gate,
        )

        user_query = self._current_user_query(history)

        # 主链路与合成模型都可能收到这批图片，闸门按两者的合集判定。
        gate_models = resolve_gate_model_names(self.config)
        async for chunk in run_multimodal_gate(
            history,
            gate_models,
            user_id=self._runtime_user_id(),
            conversation_id=self.conversation_id,
        ):
            yield chunk
            if chunk.get("status") == "error" and not chunk.get("type"):
                return

        # 1. Prepare LLM
        tools = await self._resolve_runtime_tools_from_config()
        tools = self._apply_knowledge_fallback_budget(tools)
        # 入口处的 run_config 只能下发全局超时；版本级覆盖要等工具解析完才知道。
        # 这里补发解析后的实际值，前端「已耗时 / 上限」才与真实失败时刻一致。
        resolved_tool_timeout = _first_tool_timeout_seconds(tools)
        if resolved_tool_timeout is not None:
            yield {
                "type": "run_config",
                "agent_max_toolcall_timeout": int(resolved_tool_timeout),
            }
        for event in self._tool_resolution_log_events():
            yield event

        # 2. Build Messages
        system_content = self.config.system_prompt or ""
        grounding_action = (
            self.execution_options.get("grounding_action")
            if self._grounding_enabled()
            else None
        )
        use_cache_layout = await self._using_cache_layout()
        if use_cache_layout:
            # enabled 灰度桶：动态块后置，稳定（系统提示）在前。
            dynamic_appends = []
            if isinstance(grounding_action, dict) and grounding_action.get("type") == "method":
                dynamic_appends.append(
                    "【安全回答模式】本轮只提供查询步骤、分析框架或排查方法；"
                    "不得输出未经工具核实的具体数据、状态、排名或动态事实。"
                )
            route_hint = AssistantPrompts.turn_decision_context(self.turn_decision)
            if (
                route_hint
                and route_hint not in system_content
                and "本轮执行上下文（平台路由快照）" not in system_content
                and "【本轮执行决策（仅供参考）】" not in system_content
            ):
                dynamic_appends.append(route_hint)
            if dynamic_appends:
                system_content = f"{system_content}\n\n" + "\n\n".join(dynamic_appends)
        else:
            # legacy/observe：还原传统行为（动态块前置），确保默认路径不被灰度改动。
            if isinstance(grounding_action, dict) and grounding_action.get("type") == "method":
                system_content = (
                    "【安全回答模式】本轮只提供查询步骤、分析框架或排查方法；"
                    "不得输出未经工具核实的具体数据、状态、排名或动态事实。\n\n"
                    f"{system_content}"
                )
            route_hint = AssistantPrompts.turn_decision_context(self.turn_decision)
            if route_hint:
                system_content = f"{route_hint}\n\n{system_content}"

        from app.services.ai.session_tool_artifact import (
            build_session_tool_artifact_context_message,
            filter_tools_for_reusable_result,
            insert_session_tool_artifact_context,
            load_session_tool_artifact,
        )

        _user_q_for_artifact = user_query
        _preferred_reusable_result_id = str(
            getattr(self.turn_decision, "reusable_result_id", None) or ""
        ).strip() or None
        _force_reuse = (
            str(getattr(self.turn_decision, "reusable_result_mode", "none") or "none")
            .strip()
            .lower()
            == "reuse"
        )
        _session_artifact = await load_session_tool_artifact(
            self._runtime_user_id(),
            self.conversation_id,
            preferred_result_id=_preferred_reusable_result_id,
        )
        session_artifact_context = build_session_tool_artifact_context_message(
            _session_artifact,
            user_question=_user_q_for_artifact,
            force_reuse=_force_reuse,
        )
        tools = filter_tools_for_reusable_result(
            tools,
            user_question=_user_q_for_artifact,
            artifact=_session_artifact,
            force_reuse=_force_reuse,
        )

        from app.services.ai.time_anchor import append_time_anchor_for_user_question

        system_content = append_time_anchor_for_user_question(
            system_content,
            user_query,
            prepend=not use_cache_layout,
        )

        # 最后一道对齐：提示词里的「本轮可用工具」是 preflight 阶段算的，上面的
        # 可复用结果裁剪只改 tools。清单里留着调不到的工具会让模型照着调用、撞
        # ghost tool 白名单白跑一轮，所以这里按最终 tools 重写该段。
        # 注：不再因已注入时间锚点而移除 get_current_time / resolve_relative_dates，
        # 避免与智能体自定义提示词冲突触发 ToolGuard 拦截报红（重复取时由 ToolLoopDetector 熔断兜底）。
        from app.services.ai.agent_prompts import prune_unregistered_tool_inventory

        system_content = prune_unregistered_tool_inventory(
            system_content,
            {str(getattr(tool, "name", "") or "") for tool in tools},
        )

        # 3. Execution Mode Selection
        if not tools:
            # --- Simple Mode (No Tools) ---
            # AgentService 已按最终模型的 history_budget 完成窗口选择和摘录。
            # 这里不能再次按固定条数截断，否则会把平台注入的早前对话摘录丢掉。
            pruned_history = history
            runtime_messages = [SystemMessage(content=system_content)]
            runtime_messages.extend(convert_history_to_messages(pruned_history, strip_thought=True))
            if session_artifact_context:
                runtime_messages = insert_session_tool_artifact_context(
                    runtime_messages,
                    HumanMessage(content=session_artifact_context),
                )
            runtime_messages = normalize_messages_for_llm(runtime_messages)

            start_synthesis = time.time()
            yield {"type": "log", "id": f"syn_s_{uuid.uuid4().hex[:8]}", "title": "准备回答", "details": "正在生成回答...", "status": "success"}

            # Use Synthesizer for simple mode
            llm = await AgentConfigProvider.get_synthesis_llm(streaming=True, config=self.config)
            self._record_effective_temperature(llm)
            self._record_effective_model(llm)

            full_content = ""
            content_emitted = False
            accumulated_msg = None
            stream_succeeded = False
            for stream_attempt in range(MODEL_STREAM_MAX_RETRIES):
                accumulated_msg = None
                try:
                    async for chunk in llm.astream(normalize_messages_for_llm(runtime_messages)):
                        if accumulated_msg is None:
                            accumulated_msg = chunk
                        else:
                            accumulated_msg += chunk
                        if chunk.content:
                            if not content_emitted:
                                yield {"type": "log", "id": f"gen_s_{uuid.uuid4().hex[:8]}", "title": "开始生成回复", "status": "success"}
                            content_emitted = True
                            full_content += chunk.content
                            yield {
                                "type": "answer_delta",
                                "content": chunk.content,
                                "phase": "synthesis",
                            }
                    stream_succeeded = True
                    break
                except Exception as stream_err:
                    logger.error(
                        f"[AssistantAgentRunner] Simple mode stream failed "
                        f"(attempt {stream_attempt + 1}/{MODEL_STREAM_MAX_RETRIES}): {stream_err}"
                    )
                    if (
                        stream_attempt < MODEL_STREAM_MAX_RETRIES - 1
                        and not content_emitted
                        and is_retryable_stream_error(stream_err)
                    ):
                        yield build_stream_retry_log(stream_err, stream_attempt)
                        await asyncio.sleep(2 ** stream_attempt)
                        continue
                    yield build_stream_error_log(stream_err)
                    return
            if not stream_succeeded:
                return

            tokens = extract_tokens_from_message(accumulated_msg)

            # Record final answer as a trace step
            self._increment_step()
            self.trace_buffer.append(AgentExecutionStep(
                step_number=self.step_counter,
                event_type="synthesis",
                agent_name=self.config.agent_name,
                # 合成阶段用的是 get_synthesis_llm 的句柄，它已含会话覆盖与合成覆盖；
                # 读版本配置会让审计轨迹记成另一个模型。
                model=resolve_effective_model_name(
                    recorded_model=getattr(llm, "model", None)
                    or getattr(llm, "model_name", None),
                    session_model=session_model_override(),
                    config_model=self.config.model_name,
                ),
                temperature=self._effective_temperature_for_trace(),
                tool_output={"content": full_content},
                raw_log=full_content,
                execution_time_ms=(time.time() - start_synthesis) * 1000,
                prompt_tokens=tokens["prompt_tokens"],
                completion_tokens=tokens["completion_tokens"],
                total_tokens=tokens["total_tokens"],
                timestamp=datetime.fromtimestamp(start_synthesis)
            ))
            return

        from app.services.ai.runtime.agentscope.workspace import (
            append_session_workspace_sandbox_to_system_prompt,
            normalize_runtime_messages_workspace_paths_for_sandbox,
        )

        system_content = await append_session_workspace_sandbox_to_system_prompt(
            system_content,
            user_id=self._runtime_user_id(),
            user_name=self._runtime_user_name(),
            user_info=self.user_info,
            conversation_id=self.conversation_id,
            tools=tools,
        )
        # AgentService 已按最终模型的 history_budget 完成窗口选择和摘录；
        # runner 只消费这份上下文，不再维护另一套固定条数上限。
        pruned_history = history
        runtime_messages = [SystemMessage(content=system_content)]
        runtime_messages.extend(convert_history_to_messages(pruned_history, strip_thought=True))
        if session_artifact_context:
            runtime_messages = insert_session_tool_artifact_context(
                runtime_messages,
                HumanMessage(content=session_artifact_context),
            )
        runtime_messages = await normalize_runtime_messages_workspace_paths_for_sandbox(
            runtime_messages,
            user_id=self._runtime_user_id(),
            user_name=self._runtime_user_name(),
            user_info=self.user_info,
        )
        runtime_messages = normalize_messages_for_llm(runtime_messages)

        # --- ReAct Mode (With Tools) ---
        from app.services.config_service import ConfigService
        max_steps_str = await ConfigService.get("agent_max_iterations")
        MAX_STEPS = int(max_steps_str) if max_steps_str else 5

        from app.services.ai.memory_recall_policy import (
            MEMORY_SEARCH_CORRECTION_MSG,
            looks_like_cross_session_recall_query,
            tools_include_memory_search,
        )
        from app.services.memory_config_service import MemoryConfigService
        from app.utils.skill_metadata import extract_plain_user_query

        _preflight_user_query = extract_plain_user_query(user_query)

        memory_search_available = tools_include_memory_search(tools)
        recall_query_pending = False
        if memory_search_available:
            try:
                enabled = await MemoryConfigService.get_bool("memory_service_enabled", True)
                recall_query_pending = enabled and looks_like_cross_session_recall_query(
                    _preflight_user_query
                )
            except Exception:
                recall_query_pending = looks_like_cross_session_recall_query(
                    _preflight_user_query
                )

        native_system_content = system_content
        if recall_query_pending:
            # 与工具便签同口径：追加到 System Prompt 末尾，别把可缓存的稳定前缀打穿。
            native_system_content = self._append_tool_nudge(
                native_system_content, MEMORY_SEARCH_CORRECTION_MSG
            )

        # 工具预检（Tool Preflight）：由本轮已绑定工具的 name+description 与问题相关度驱动，
        # 识别该不该用工具、用哪个，并按配置力度促发模型调用（记忆类有专门便签，故跳过）。
        # 模式 agent_tool_preflight_mode：off=关闭；soft=普通工具注入便签；hard=便签+首步强制调用。
        # 证据型只读工具即使在 soft 模式也必须首步取证，避免模型凭上下文直接生成动态事实。
        preflight_tool_choice = None
        from app.services.ai.tool_nudge_policy import (
            extract_active_skill_state,
            is_automatic_delivery_context,
            is_tool_meta_query,
            looks_like_explicit_user_question_request,
        )

        (
            _has_active_skills,
            _has_full_preloaded_skill,
            _summary_only_skill_ids,
        ) = extract_active_skill_state(system_content)

        _preflight_ctx = self._ensure_agent_context()
        await self._prefetch_auto_delegation_knowledge_catalog(_preflight_user_query)
        grounding_request_decision = self._resolve_grounding_request_decision(_preflight_user_query)
        grounding_enabled = self._grounding_enabled()
        turn_grounding_requirement = (
            self._resolve_turn_grounding_requirement(_preflight_user_query, _preflight_ctx)
            if grounding_enabled
            else FactRequirement(required=False, accepted_types=frozenset())
        )
        grounding_requires_tool = (
            turn_grounding_requirement.required
            and not is_tool_meta_query(_preflight_user_query)
        )
        retry_evidence_types = (
            self._parse_grounding_retry_evidence_types(
                self.execution_options.get("grounding_action")
            )
            if grounding_enabled
            else frozenset()
        )
        interactive_question_allowed = not is_automatic_delivery_context(
            self.user_info,
            self.execution_options,
        )
        explicit_user_question_requested = (
            interactive_question_allowed
            and looks_like_explicit_user_question_request(_preflight_user_query)
            and any(tool.name == "ask_user_question" for tool in tools)
        )
        preflight_mode = "soft"
        grounding_block_mode = self._normalize_grounding_block_mode(
            self.execution_options.get("grounding_block_mode")
        )
        evidence_contracts: tuple[dict[str, Any], ...] = ()
        try:
            if explicit_user_question_requested or not recall_query_pending:
                preflight_mode = str(
                    await ConfigService.get("agent_tool_preflight_mode", "soft") or "soft"
                ).strip().lower()
                if (
                    grounding_enabled
                    and "grounding_block_mode" not in self.execution_options
                ):
                    try:
                        grounding_block_mode = self._normalize_grounding_block_mode(
                            await ConfigService.get(
                                "agent_grounding_block_mode",
                                "strict_buffer",
                            )
                        )
                    except Exception:
                        grounding_block_mode = "strict_buffer"
                if (
                    explicit_user_question_requested
                    or grounding_requires_tool
                    or preflight_mode not in {"off", "false", "0", "none"}
                ):
                    from app.services.ai.tool_nudge_policy import (
                        ToolNudge,
                        resolve_tool_nudge,
                        resolve_tool_nudge_plan,
                    )

                    (
                        available_sub_agent_names,
                        sub_agent_candidates_by_capability,
                        available_sub_agent_alias_map,
                    ) = await self._resolve_available_sub_agent_delegation_info()
                    matching_retry_tool = self._select_grounding_retry_tool(
                        tools,
                        retry_evidence_types,
                    )
                    evidence_plan = None
                    if matching_retry_tool is not None:
                        tool_nudge = ToolNudge(
                            tool_name=matching_retry_tool.name,
                            score=1.0,
                            message=(
                                "【重新取证要求】必须先调用该工具取得匹配的外部事实凭证，"
                                "再根据真实结果回答；工具失败时不得补写具体事实。"
                            ),
                            force_first_call=True,
                        )
                    else:
                        evidence_plan = (
                            None
                            if _has_full_preloaded_skill
                            else resolve_tool_nudge_plan(
                                _preflight_user_query,
                                tools,
                            )
                        )
                        if evidence_plan is not None:
                            evidence_contracts = tuple(
                                contract.to_dict()
                                for contract in evidence_plan.evidence_contracts
                            )
                            tool_nudge = replace(
                                evidence_plan.primary,
                                message=evidence_plan.message,
                            )
                        else:
                            tool_nudge = resolve_tool_nudge(
                                _preflight_user_query,
                                tools,
                                available_sub_agent_names=available_sub_agent_names,
                                available_sub_agent_alias_map=available_sub_agent_alias_map,
                                sub_agent_candidates_by_capability=sub_agent_candidates_by_capability,
                                semantic_intent=getattr(self.turn_decision, "semantic_intent", None),
                                semantic_confidence=getattr(self.turn_decision, "semantic_confidence", None),
                                turn_intent=self.turn_decision.semantic_intent,
                                request_decision=grounding_request_decision,
                                turn_decision=self.turn_decision,
                                exclude_tools=(
                                    {"ask_user_question"}
                                    if not interactive_question_allowed
                                    else None
                                ),
                                allow_explicit_question=interactive_question_allowed,
                                has_active_skills=_has_active_skills,
                                has_full_preloaded_skill=_has_full_preloaded_skill,
                                summary_only_skill_ids=_summary_only_skill_ids,
                            )
                    if tool_nudge is None and grounding_requires_tool:
                        capability_name = next(
                            (
                                capability
                                for evidence_type, capability in {
                                    EvidenceType.INTERNAL_DATA: "data_query",
                                    EvidenceType.INTERNAL_KNOWLEDGE: "knowledge_base",
                                    EvidenceType.PUBLIC_WEB: "web_search",
                                    EvidenceType.RUNTIME_STATE: "runtime_tool",
                                    EvidenceType.USER_FILE: "file_read",
                                    EvidenceType.CONVERSATION_MEMORY: "memory_search",
                                }.items()
                                if evidence_type in turn_grounding_requirement.accepted_types
                            ),
                            None,
                        ) or {
                            RequestCapability.DATA_QUERY: "data_query",
                            RequestCapability.KNOWLEDGE_SEARCH: "knowledge_base",
                        }.get(grounding_request_decision.capability)
                        raw_candidates = (
                            sub_agent_candidates_by_capability.get(capability_name)
                            if capability_name
                            else None
                        )
                        candidates: List[str] = []
                        if isinstance(raw_candidates, list):
                            candidates = [str(name).strip() for name in raw_candidates if str(name).strip()]
                        elif raw_candidates:
                            name = str(raw_candidates).strip()
                            if name:
                                candidates = [name]
                        has_delegate_tool = any(tool.name == "sub_agent_call" for tool in tools)
                        if candidates and has_delegate_tool and capability_name in {
                            "data_query",
                            "knowledge_base",
                        }:
                            from app.services.ai.tool_nudge_policy import (
                                build_semantic_sub_agent_nudge_message,
                            )

                            intent_label = (
                                "ChatBI 业务数据、指标或资产查询"
                                if capability_name == "data_query"
                                else "内部制度、SOP或操作规程查询"
                            )
                            tool_nudge = ToolNudge(
                                tool_name="sub_agent_call",
                                score=1.0,
                                message=(
                                    "【事实取证要求】本轮回答依赖外部事实。"
                                    + build_semantic_sub_agent_nudge_message(
                                        capability=capability_name,
                                        candidates=candidates,
                                        intent_label=intent_label,
                                    )
                                ),
                                force_first_call=True,
                            )
                    if tool_nudge is not None:
                        native_system_content = self._append_tool_nudge(
                            native_system_content, tool_nudge.message
                        )
                        force_applied = False
                        if (
                            grounding_requires_tool
                            or preflight_mode == "hard"
                            or tool_nudge.should_force_first_call
                        ):
                            preflight_tool_choice = self._build_preflight_tool_choice(
                                tool_nudge.recommended_force_mode()
                            )
                            force_applied = preflight_tool_choice is not None
                        evidence_metadata = self._build_tool_preflight_evidence_metadata(
                            tool_nudge,
                            tools,
                            evidence_contracts=(
                                list(evidence_plan.evidence_contracts)
                                if evidence_plan is not None
                                else None
                            ),
                            grounding_enabled=grounding_enabled,
                        )
                        logger.info(
                            "[ToolPreflight] mode=%s tool=%s score=%s forced=%s",
                            preflight_mode,
                            tool_nudge.tool_name,
                            tool_nudge.score,
                            force_applied,
                        )
                        yield {
                            "type": "log",
                            "id": f"tool_preflight_{uuid.uuid4().hex[:8]}",
                            "title": "工具预检：建议调用工具" if not force_applied else "工具预检：本轮优先调用工具",
                            "details": (
                                f"本轮问题与已绑定工具「{tool_nudge.tool_name}」相关"
                                f"（相关度 {tool_nudge.score}），"
                                + ("已要求模型先调用工具再作答。" if force_applied else "已提示模型优先调用该工具。")
                            ),
                            "status": "success",
                            "category": "tool_preflight",
                            "force_first_call": force_applied,
                            "grounding_block_mode": grounding_block_mode,
                            **evidence_metadata,
                            "tool_metadata": (
                                tool_nudge.metadata.to_dict()
                                if tool_nudge.metadata is not None
                                else None
                            ),
                        }
        except Exception as preflight_err:
            logger.warning("[ToolPreflight] Failed to resolve tool preflight: %s", preflight_err)
            from app.services.ai.tool_nudge_policy import resolve_evidence_tool_fallback_nudge

            fallback_nudge = resolve_evidence_tool_fallback_nudge(
                _preflight_user_query,
                tools,
            )
            if fallback_nudge is not None:
                native_system_content = self._append_tool_nudge(
                    native_system_content, fallback_nudge.message
                )
                preflight_tool_choice = self._build_preflight_tool_choice(
                    fallback_nudge.recommended_force_mode()
                )
                force_applied = preflight_tool_choice is not None
                evidence_metadata = self._build_tool_preflight_evidence_metadata(
                    fallback_nudge,
                    tools,
                    grounding_enabled=grounding_enabled,
                )
                yield {
                    "type": "log",
                    "id": f"tool_preflight_fallback_{uuid.uuid4().hex[:8]}",
                    "title": "工具预检异常：已启用证据保护",
                    "details": (
                        f"工具预检暂时异常，已锁定证据工具「{fallback_nudge.tool_name}」；"
                        "必须先取得本轮工具结果，再回答动态事实。"
                    ),
                    "status": "warning",
                    "category": "tool_preflight",
                    "force_first_call": force_applied,
                    "grounding_block_mode": grounding_block_mode,
                    "preflight_fallback": True,
                    **evidence_metadata,
                    "tool_metadata": (
                        fallback_nudge.metadata.to_dict()
                        if fallback_nudge.metadata is not None
                        else None
                    ),
                }

        if (
            tools
            and all(isinstance(t, RuntimeToolSpec) for t in tools)
        ):
            native_model_handle = await AgentConfigProvider.get_configured_llm(streaming=True, config=self.config)
            self._record_effective_temperature(native_model_handle)
            self._record_effective_model(native_model_handle)
            native_model = getattr(native_model_handle, "native_model", None)
            if native_model is not None:
                async for chunk in self._execute_with_agentscope_native_agent(
                    native_model=native_model,
                    tools=tools,
                    system_content=native_system_content,
                    runtime_messages=runtime_messages,
                    max_steps=MAX_STEPS,
                    initial_tool_choice=preflight_tool_choice,
                    grounding_block_mode=grounding_block_mode,
                    evidence_contracts=evidence_contracts,
                    candidate_answer_enabled=self._should_enable_candidate_answer_streaming(
                        grounding_enabled=grounding_enabled,
                        grounding_requirement=turn_grounding_requirement,
                        run_data_guard=self._should_run_data_hallucination_guard(
                            _preflight_user_query
                        ),
                        evidence_contracts=evidence_contracts,
                    ),
                ):
                    yield chunk
                return
            yield {
                "type": "error",
                "status": "error",
                "content": "当前模型适配器未提供 AgentScope native_model，无法执行 AgentScope 原生工具链。",
            }
            return

        yield {
            "type": "error",
            "status": "error",
            "content": "Assistant 工具链必须使用 AgentScope RuntimeToolSpec；旧 ReAct fallback 已移除。",
        }

    @staticmethod
    def _build_preflight_tool_choice(force_mode: str) -> Any:
        """根据预检建议构造 AgentScope ToolChoice；模型不支持时返回 None 以回退软促发。"""
        if not force_mode:
            return None
        try:
            from agentscope.tool import ToolChoice

            return ToolChoice(mode=force_mode)
        except Exception as exc:
            logger.warning("[ToolPreflight] Build ToolChoice failed (fallback to soft): %s", exc)
            return None

    @staticmethod
    async def _create_tool_loop_detector() -> ToolLoopDetector:
        from app.services.config_service import ConfigService
        from app.services.ai.runtime.tool_loop_detector import (
            DEFAULT_GLOBAL_LIMIT,
            DEFAULT_PING_PONG_THRESHOLD,
        )

        (
            enabled_raw,
            threshold_raw,
            ping_pong_raw,
            global_limit_raw,
        ) = await asyncio.gather(
            ConfigService.get("agent_tool_loop_detection_enabled", "true"),
            ConfigService.get("agent_tool_loop_fuse_threshold", "3"),
            ConfigService.get(
                "agent_tool_loop_ping_pong_threshold",
                str(DEFAULT_PING_PONG_THRESHOLD),
            ),
            ConfigService.get(
                "agent_tool_loop_global_limit",
                str(DEFAULT_GLOBAL_LIMIT),
            ),
        )
        enabled = str(enabled_raw or "").strip().lower() in {"1", "true", "yes", "on"}
        try:
            threshold = max(1, int(threshold_raw))
        except (TypeError, ValueError):
            threshold = 3
        try:
            ping_pong_threshold = max(0, int(ping_pong_raw))
        except (TypeError, ValueError):
            ping_pong_threshold = DEFAULT_PING_PONG_THRESHOLD
        try:
            global_limit = max(0, int(global_limit_raw))
        except (TypeError, ValueError):
            global_limit = DEFAULT_GLOBAL_LIMIT
        return ToolLoopDetector(
            threshold=threshold,
            enabled=enabled,
            ping_pong_threshold=ping_pong_threshold,
            global_limit=global_limit,
        )

    async def _execute_with_agentscope_native_agent(
        self,
        *,
        native_model: Any,
        tools: List[RuntimeToolSpec],
        system_content: str,
        runtime_messages: List[BaseMessage],
        max_steps: int,
        initial_tool_choice: Any = None,
        grounding_block_mode: str = "strict_buffer",
        evidence_contracts: tuple[dict[str, Any], ...] = (),
        candidate_answer_enabled: bool = False,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        agent_name = self._runtime_agent_name()
        tools_fingerprint = build_tools_fingerprint(self.config, tools)
        model_name = getattr(native_model, "model", self.config.model_name)
        loop_detector = await self._create_tool_loop_detector()
        try:
            async with agentscope_session_lock.hold(
                user_id=self._runtime_user_id(),
                conversation_id=self.conversation_id,
                agent_name=agent_name,
                ttl_seconds=300,
            ):
                persisted = await agent_state_store.load(
                    self._runtime_user_id(),
                    self.conversation_id,
                    agent_name,
                )
                restored_state = None
                if persisted:
                    if persisted.matches(
                        tools_fingerprint=tools_fingerprint,
                        agent_name=agent_name,
                    ):
                        try:
                            from agentscope.state import AgentState

                            restored_state = AgentState.model_validate(persisted.state)
                        except Exception as exc:
                            logger.warning("[AssistantAgentRunner] Failed to restore AgentState: %s", exc)
                    else:
                        logger.warning(
                            "[AssistantAgentRunner] Tools fingerprint mismatch for agent=%s (stored=%s, current=%s). "
                            "Resetting conversation state to prevent tool call conflicts.",
                            agent_name, persisted.tools_fingerprint, tools_fingerprint
                        )
                        yield {
                            "type": "log",
                            "id": f"state_reset_{uuid.uuid4().hex[:8]}",
                            "title": "智能体配置变更：历史会话状态已重置",
                            "details": "检测到绑定的工具集或模型配置发生改变，为防工具调用崩溃，已重置运行时状态。",
                            "status": "warning",
                        }

                agent = await self._build_native_agent(
                    native_model=native_model,
                    tools=tools,
                    system_content=system_content,
                    max_steps=max_steps,
                    restored_state=restored_state,
                    primary_model_name=str(model_name or ""),
                    loop_detector=loop_detector,
                )
                # hard 预检：仅在「首步模型调用」注入 tool_choice，强制本轮先走工具，
                # 之后的 ReAct 步骤恢复模型自主决策，避免死循环或答非所问。
                if initial_tool_choice is not None and getattr(agent, "model", None) is not None:
                    agent.model = _ForcedFirstToolChoiceModel(agent.model, initial_tool_choice)
                if restored_state and restored_state.context:
                    latest_user_messages = self._latest_user_runtime_messages(runtime_messages)
                    inputs = to_agentscope_messages(compat_to_runtime_messages(latest_user_messages))
                else:
                    inputs = to_agentscope_messages(compat_to_runtime_messages(runtime_messages[1:]))

                state = new_native_stream_state(
                    system_content=system_content,
                    max_steps=max_steps,
                    candidate_answer_enabled=candidate_answer_enabled,
                )
                state["execution_backend"] = self._execution_backend
                state["grounding_block_mode"] = self._normalize_grounding_block_mode(
                    grounding_block_mode
                )
                state["evidence_contracts"] = [
                    dict(contract) for contract in evidence_contracts
                ]
                self._session_artifact_turn = {
                    "user_question": "",
                    "trace_id": self.trace_id,
                    "best": None,
                }
                state["user_query"] = next(
                    (
                        str(getattr(message, "content", ""))
                        for message in reversed(runtime_messages)
                        if isinstance(message, HumanMessage)
                    ),
                    "",
                )
                self._session_artifact_turn["user_question"] = state["user_query"]
                from app.services.ai.business_confirmation import arm_cancel_confirmation_gate

                arm_cancel_confirmation_gate(state["user_query"])
                interrupted = False
                try:
                    async for chunk in self._stream_agentscope_native_events(
                        event_stream=agent.reply_stream(inputs),
                        agent=agent,
                        tools=tools,
                        native_model=native_model,
                        state=state,
                    ):
                        if is_interrupt_sse_chunk(chunk):
                            interrupted = True
                        yield chunk
                except Exception as stream_exc:
                    fuse_message = extract_tool_loop_fuse_message(stream_exc)
                    if fuse_message is None:
                        raise
                    async for chunk in self._stream_tool_loop_fuse_convergence(
                        state=state,
                        native_model=native_model,
                        fuse_message=fuse_message,
                    ):
                        yield chunk

                # A 项：流结束后捕获本轮工具元数据，供保存点跨轮持久化。
                self._last_turn_tool_meta = state

                if self.conversation_id:
                    from app.services.ai.session_tool_artifact import persist_turn_artifact_candidate
                    from app.services.ai.reusable_result import build_reusable_result_status_event

                    if getattr(self, "_defer_native_state_save", False):
                        # 门禁还没放行的轮次不能把可复用结果落库：知识库幻觉重试时这一轮的
                        # 答案会被丢掉，但它的查询结果一旦落盘就变成「可用结果」，
                        # 下一轮会直接拿被驳回的数据去答。暂存到 flush 时点统一落。
                        self._pending_turn_artifact = {
                            "user_id": self._runtime_user_id(),
                            "conversation_id": self.conversation_id,
                            "turn_state": getattr(self, "_session_artifact_turn", None),
                            "clear_if_empty": not interrupted,
                        }
                    else:
                        saved_meta = await persist_turn_artifact_candidate(
                            user_id=self._runtime_user_id(),
                            conversation_id=self.conversation_id,
                            turn_state=getattr(self, "_session_artifact_turn", None),
                            clear_if_empty=not interrupted,
                        )
                        if saved_meta:
                            yield build_reusable_result_status_event(
                                status="saved",
                                payload=saved_meta,
                            )
                if not interrupted and not state.get("repetition_fused") and self.conversation_id:
                    if getattr(self, "_defer_native_state_save", False):
                        self._pending_native_state_save = {
                            "user_id": self._runtime_user_id(),
                            "conversation_id": self.conversation_id,
                            "agent_name": agent_name,
                            "agent_version": self.config.agent_version,
                            "tools_fingerprint": tools_fingerprint,
                            "model_name": str(model_name) if model_name else None,
                            "state": agent.state,
                        }
                    else:
                        await agent_state_store.save(
                            user_id=self._runtime_user_id(),
                            conversation_id=self.conversation_id,
                            agent_name=agent_name,
                            agent_version=self.config.agent_version,
                            tools_fingerprint=tools_fingerprint,
                            model_name=str(model_name) if model_name else None,
                            state=agent.state,
                        )
        except SessionLockTimeout:
            yield {
                "type": "error",
                "status": "error",
                "content": "当前会话正在处理中，请稍后再试。",
            }

    async def _flush_pending_native_state_save(self) -> Optional[Dict[str, Any]]:
        """在确认本轮回答已通过上层门禁后落盘暂存的 AgentState 与本轮可复用结果。

        返回可复用结果的元数据（若落了），调用方负责把它转成 `reusable_result_status`
        事件发给客户端——flush 发生在生成器末尾，仍可 yield。
        """
        artifact_payload = getattr(self, "_pending_turn_artifact", None)
        self._pending_turn_artifact = None
        saved_meta: Optional[Dict[str, Any]] = None
        if isinstance(artifact_payload, dict):
            try:
                from app.services.ai.session_tool_artifact import persist_turn_artifact_candidate

                saved_meta = await persist_turn_artifact_candidate(**artifact_payload)
            except Exception as exc:  # noqa: BLE001 - 结果落盘失败不该影响回答
                logger.warning("[TurnArtifact] deferred persist failed: %s", exc)

        payload = getattr(self, "_pending_native_state_save", None)
        self._pending_native_state_save = None
        if not isinstance(payload, dict) or not payload.get("conversation_id"):
            return saved_meta
        # 这一轮的回答已经生成好了，state 落盘失败只影响下一轮的记忆连续性，
        # 不该把用户已经看到的内容变成错误轮。
        try:
            await agent_state_store.save(**payload)
        except Exception as exc:  # noqa: BLE001 - 落盘失败降级为告警
            logger.warning("[NativeStateSave] flush failed: %s", exc)
        return saved_meta

    #: 工作区准备进度卡的固定 id。
    #: 刻意与 ``workspace:sandbox``（沙箱容器拉起，由 LazySandboxWorkspaceProxy.
    #: ensure_ready 负责）区分开：两者可能在同一轮先后出现，而前端按 id merge，
    #: 共用 id 会互相覆盖标题与状态。
    WORKSPACE_PREPARE_LOG_ID = "workspace:prepare"

    async def _emit_workspace_prepare_log(
        self,
        *,
        status: str,
        started_at: Optional[float] = None,
        details: Optional[str] = None,
    ) -> None:
        """把「工作区准备」进度推进前端执行时间线（尽力而为，绝不阻断构建）。

        ``_build_native_agent`` 只返回 Agent 对象、本身不 yield，没法直接往 SSE 写
        事件；但 ``_execute_raw`` 的 merge_streams 此刻已在实时消费
        ``AgentContext.event_queue``，因此从这条旁路投递就能让用户看到进度。
        队列缺失时（离线单测、非流式旁路）静默跳过。
        """
        try:
            from app.core.context import get_current_agent_context

            ctx = get_current_agent_context()
            queue = getattr(ctx, "event_queue", None)
            if queue is None:
                return
            # 子代理也会走 _build_native_agent，但它们的事件已经归到「委派智能体」容器里，
            # 再往准备父节点挂一张同 id 的卡会让多个子代理互相覆盖状态。
            if getattr(ctx, "delegation_depth", 0) or getattr(ctx, "parent_conversation_id", None):
                return
            payload: Dict[str, Any] = {
                "type": "log",
                "id": self.WORKSPACE_PREPARE_LOG_ID,
                "parent_id": "preparation:auth_context_capability",
                "title": "工作区准备",
                "status": status,
                "category": "system",
            }
            if details:
                payload["details"] = details
            if started_at is not None:
                payload["execution_time_ms"] = max(
                    1.0, (time.monotonic() - started_at) * 1000.0
                )
            await queue.put(payload)
        except Exception as exc:  # noqa: BLE001 - 进度日志是旁路，失败不影响本轮
            logger.debug(
                "[AssistantAgentRunner] workspace prepare log skipped (status=%s): %s",
                status,
                exc,
            )

    async def _build_native_agent(
        self,
        *,
        native_model: Any,
        tools: List[RuntimeToolSpec],
        system_content: str,
        max_steps: int,
        restored_state: Any = None,
        primary_model_name: str,
        loop_detector: ToolLoopDetector | None = None,
    ) -> Any:
        from agentscope.agent import Agent, ReActConfig
        from app.services.ai.runtime.agentscope.agent_runtime import (
            build_runtime_middlewares,
            load_injection_config,
        )

        build_timer = BuildStageTimer()
        self._build_timer = build_timer
        self._build_timing_details = ""
        self._build_total_ms = 0.0
        self._build_finished_at = None
        self._first_model_call_wait_logged = False
        # 先挂 pending：构建期间只有 keepalive 心跳，用户需要知道系统在准备而不是卡死。
        await emit_build_progress(
            status="pending",
            details="正在装配工作区、工具与会话状态…",
        )

        context_config = await load_context_config()
        model_config = await build_model_config(
            config=self.config,
            primary_model_name=primary_model_name,
        )
        injection_config = await load_injection_config()
        build_timer.mark("config")
        # 沙箱失败策略：一律降级为宿主本地工作区（文件工具可用、Bash 工具移除），保证聊天
        # 不被沙箱拉不起阻断（“你好”等纯对话可继续；需要执行的轮次模型会看到 Bash 不可用
        # 而说明，而不是整轮报错）。沙箱恢复后下一轮自动回到完整模式（清除降级标记）。
        sandbox_degraded = False
        # 工作区准备是本轮第一段「只返回对象、不产出事件」的阻塞：E2B/SSH 会在这里
        # 真建连，所有策略都要做技能播种与 LocalWorkspace.initialize，整体被 90s 的
        # wait_for 兜着。这段时间执行时间线一个字都不会动，所以先挂一张进度卡。
        prepare_started_at = time.monotonic()
        # 分段测量：慢在沙箱获取、技能播种还是会话初始化，必须能一眼看出来——这段是
        # 首 token 前最长、也最不稳定的一段（容器被回收时可能是分钟级）。
        prepare_trace = WorkspacePrepareTrace()
        await self._emit_workspace_prepare_log(status="pending")
        try:
            workspace = await asyncio.wait_for(
                get_local_workspace(
                    user_id=self._runtime_user_id(),
                    user_name=self._runtime_user_name(),
                    user_info=self.user_info,
                    conversation_id=self.conversation_id,
                    skills_custom=bool(getattr(self.config, "skills_custom", False)),
                    allowed_global_skills=list(getattr(self.config, "skills", None) or []),
                    lazy_sandbox=True,
                    prepare_trace=prepare_trace,
                ),
                timeout=90.0,
            )
        except (
            DockerSandboxUnavailableError,
            K8sSandboxUnavailableError,
            # 基类兜住 e2b / ssh / local 等其余策略的失败：它们此前静默返回 None，
            # 会被当成"工作区已就绪"，导致 Bash 落回宿主执行。
            SandboxUnavailableError,
            asyncio.TimeoutError,
        ) as exc:
            if isinstance(exc, asyncio.TimeoutError):
                logger.warning(
                    "[agent] Sandbox workspace init timed out (conversation=%s); treating as unavailable: %s",
                    self.conversation_id,
                    exc,
                )
                # 按当前生效的策略选择异常类型：此前一律包成 K8s 异常，导致 Docker
                # 超时被反向标成 K8s（日志与降级原因误导）。
                from app.services.config_service import (
                    ConfigService,
                    resolve_effective_sandbox_policy,
                )

                try:
                    timeout_policy = resolve_effective_sandbox_policy(
                        await ConfigService.get("sandbox_policy", "local"), "local"
                    )
                except Exception:
                    timeout_policy = "k8s"
                if timeout_policy == "docker":
                    exc = DockerSandboxUnavailableError(
                        "sandbox workspace init timeout",
                        reason_code="docker_workspace_start_failed",
                        user_message="沙箱启动超时（可能镜像构建或拉取较慢），已按沙箱不可用处理，可稍后重试。",
                    )
                else:
                    exc = K8sSandboxUnavailableError(
                        "sandbox workspace init timeout",
                        reason_code="k8s_workspace_init_timeout",
                        user_message="沙箱启动超时（可能镜像拉取或集群调度较慢），已按沙箱不可用处理，可稍后重试。",
                    )
            logger.warning(
                "[agent] Sandbox workspace unavailable (conversation=%s); degrading to host local workspace, Bash disabled: %s",
                self.conversation_id,
                exc,
            )
            await set_sandbox_degraded(
                self._runtime_user_id(),
                str(self.conversation_id or ""),
                "沙箱当前不可用，本轮已降级为本地执行（Bash 与脚本工具不可用）；沙箱恢复后将自动恢复。",
            )
            sandbox_degraded = True
            await self._emit_workspace_prepare_log(
                status="error",
                started_at=prepare_started_at,
                details=(
                    "沙箱当前不可用，本轮已降级为本地执行（Bash 与脚本工具不可用），"
                    "沙箱恢复后自动恢复。"
                    + _workspace_trace_details(prepare_trace)
                ),
            )
            workspace = (
                None,
                await build_host_only_workspace(
                    user_id=self._runtime_user_id(),
                    user_name=self._runtime_user_name(),
                    user_info=self.user_info,
                    conversation_id=self.conversation_id,
                    skills_custom=bool(getattr(self.config, "skills_custom", False)),
                    allowed_global_skills=list(getattr(self.config, "skills", None) or []),
                ),
            )
            # 移除沙箱 Bash 工具，剩余文件工具由宿主工作区承载。
            # 脚本工具同样依赖沙箱通道：留着它会在**平台后端进程**里跑用户脚本，
            # 与「不静默降级到宿主机」的承诺冲突，所以一并摘掉。
            tools = [
                spec for spec in tools
                if _workspace_native_name_for_spec(spec) != "Bash"
                and str(getattr(spec, "source_type", "")) != "script_tool"
            ]
        else:
            # 仅当真实沙箱已就绪（非尚未拉起的惰性代理）时才清除历史降级提示；
            # 惰性代理尚未验证容器/Pod 可用性，由其 ensure_ready() 真正拉起成功后再清除。
            from app.services.ai.runtime.agentscope.workspace import (
                LazySandboxWorkspaceProxy,
                _normalize_workspace_pair,
            )

            sandbox_part, _ = _normalize_workspace_pair(workspace)
            is_unstarted_lazy_proxy = (
                isinstance(sandbox_part, LazySandboxWorkspaceProxy)
                and getattr(sandbox_part, "_real_sandbox_ws", None) is None
            )
            if not is_unstarted_lazy_proxy:
                await clear_sandbox_degraded(self._runtime_user_id(), str(self.conversation_id or ""))
            await self._emit_workspace_prepare_log(
                status="success",
                started_at=prepare_started_at,
                details=f"工作区已就绪。{_workspace_trace_details(prepare_trace)}",
            )
        build_timer.mark("workspace")
        # 工作区准备的内部实测（沙箱获取 / 技能播种 / 会话初始化）：父行是本段墙钟，
        # 子行是那次构建的分段，两者刻意不强求相加相等（见 format_build_details）。
        for _stage_name, _stage_ms in prepare_trace.stages:
            build_timer.record(f"workspace:{_stage_name}", _stage_ms)
        if prepare_trace.joined_inflight:
            build_timer.record("workspace:joined", prepare_trace.total_ms)
        # 仅挂载 agent 后端配置的工具；已配置的 Bash/Read 等换成会话 workdir 版本，不额外注入未绑定的内置工具。
        tools = await bind_configured_tools_to_workspace(
            workspace,
            tools,
            user_info=self.user_info,
            sandbox_degraded=sandbox_degraded,
        )
        build_timer.mark("tool_bind")
        self._execution_backend = get_workspace_execution_backend(workspace)
        toolkit = AgentScopeToolConsumer(builder=build_toolkit).consume_specs(
            tools,
            approval_mode=self.permission_options.get("approval_mode"),
            loop_detector=loop_detector,
            user_id=self._runtime_user_id(),
            conversation_id=self.conversation_id,
        )
        build_timer.mark("toolkit")
        middlewares = build_runtime_middlewares(
            user_id=self._runtime_user_id(),
            conversation_id=self.conversation_id,
            agent_name=self._runtime_agent_name(),
            trace_id=self.trace_id,
        )
        build_timer.mark("middleware")
        agent = Agent(
            name=self._runtime_agent_name(),
            system_prompt=system_content,
            model=native_model,
            toolkit=toolkit,
            state=restored_state,
            offloader=get_workspace_offloader(workspace),
            model_config=model_config,
            context_config=context_config,
            injection_config=injection_config,
            react_config=ReActConfig(max_iters=max_steps),
            middlewares=middlewares,
        )
        build_timer.mark("agent")
        await self._emit_build_timing()
        return agent

    async def _emit_build_timing(self) -> None:
        """把构建分段耗时推到时间线（旁路，见 ``build_progress``）。

        ``_build_native_agent`` 只返回 Agent 对象、不 yield；构建期间 ``_execute_raw``
        的 merge_streams 正在消费 ``AgentContext.event_queue``，因此从这里投递就能让
        用户看到「这一段等了多久、花在哪」。
        """
        timer = getattr(self, "_build_timer", None)
        if timer is None:
            return
        total_ms = timer.elapsed_ms()
        details = format_build_details(timer.stages(), total_ms)
        self._build_timing_details = details
        self._build_total_ms = total_ms
        self._build_finished_at = time.monotonic()
        await emit_build_progress(
            status="success",
            details=details,
            execution_time_ms=total_ms,
        )

    async def _emit_first_model_call_wait(self) -> None:
        """首个模型调用开始：补记「REPLY_START 到真正发请求」的静默段。

        这段覆盖 AgentScope 在首轮推理前的 ``compress_context()``（超阈值时是一次
        额外的模型调用，期间没有任何事件）与入参准备。只补一次：后续模型调用之间的
        等待已由「模型调用」卡本身可见。
        """
        if getattr(self, "_first_model_call_wait_logged", False):
            return
        details = getattr(self, "_build_timing_details", "")
        finished_at = getattr(self, "_build_finished_at", None)
        if not details or finished_at is None:
            return
        self._first_model_call_wait_logged = True
        wait_ms = max(0.0, (time.monotonic() - finished_at) * 1000.0)
        await emit_build_progress(
            status="success",
            details=f"{details}\n首次模型调用前 {wait_ms:.0f}ms（含上下文压缩/入参准备）",
            execution_time_ms=getattr(self, "_build_total_ms", 0.0),
        )

    @staticmethod
    def _latest_user_runtime_messages(
        runtime_messages: List[BaseMessage],
    ) -> List[BaseMessage]:
        latest: List[BaseMessage] = []
        for message in reversed(runtime_messages):
            if isinstance(message, HumanMessage):
                latest.append(message)
                continue
            if latest:
                break
        return list(reversed(latest))

    async def _stream_agentscope_native_events(
        self,
        *,
        event_stream: Any,
        agent: Any,
        tools: List[RuntimeToolSpec],
        native_model: Any,
        state: Dict[str, Any],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        tool_names: Dict[str, str] = state["tool_names"]
        tool_args_text: Dict[str, str] = state["tool_args_text"]
        tool_outputs: Dict[str, str] = state["tool_outputs"]
        tool_data: Dict[str, List[Dict[str, Any]]] = state.setdefault("tool_data", {})
        tool_started_at: Dict[str, float] = state["tool_started_at"]

        # 工具调用元数据里的路径展示要跟随执行策略：local 下后端真实路径就是模型
        # 实际使用的路径，不能再映射成 /workspace 逻辑路径（一轮读一次即可，命中配置缓存）。
        display_sandbox_policy: str | None = None
        display_logical_root = "/workspace"
        try:
            from app.services.config_service import ConfigService, resolve_effective_sandbox_policy
            from app.services.ai.runtime.agentscope.workspace import (
                resolve_sandbox_logical_root,
            )

            display_sandbox_policy = resolve_effective_sandbox_policy(
                await ConfigService.get("sandbox_policy", "local"), "local"
            )
            # e2b 的逻辑根是 /home/user/workspace、ssh 由管理员配置，展示不能写死 /workspace。
            display_logical_root = (
                await resolve_sandbox_logical_root(display_sandbox_policy) or "/workspace"
            )
        except Exception:  # pragma: no cover - 展示层降级
            display_sandbox_policy = None
            display_logical_root = "/workspace"

        # 工具结果长度上限同样一轮读一次（Redis 缓存）：改配置后下一轮即生效，无需重启。
        self._tool_result_limits = await load_tool_result_limits()

        async def on_tool_result_end(event: Any) -> AsyncGenerator[Dict[str, Any], None]:
            process_narration_events.on_tool_result_end(state)
            tool_id = getattr(event, "tool_call_id", "")
            tool_name = tool_names.get(tool_id, "")

            # 工具封装层先生成内部凭证 ID，AgentScope 结果事件才带有模型侧
            # tool_call_id。此处完成一次性对齐，避免账本收据与执行链路脱节。
            internal_call_id = tool_call_id_from_metadata(event)
            if internal_call_id and internal_call_id != tool_id:
                ledger = getattr(self, "_evidence_ledger", None)
                if ledger is not None:
                    ledger.rebind_call_id(internal_call_id, str(tool_id or ""))

            # 方案二：ghost 工具检测 —— 若该工具在 TOOL_CALL_START 时已被标记为未知工具，
            # 跳过正常的 observation 处理，只给用户输出错误提示。
            # LLM 侧已由 AgentScope 框架在内部把 TOOL_RESULT_END 写入 context，
            # 下一轮 LLM 会看到工具调用失败，此处不需要额外注入。
            ghost_tool_ids: set = state.get("ghost_tool_ids") or set()
            if tool_id in ghost_tool_ids:
                logger.warning(
                    "[ToolGuard] Ghost tool result received for tool='%s' tool_id=%s, suppressing observation.",
                    tool_name,
                    tool_id,
                )
                yield {
                    "type": "log",
                    "id": tool_id,
                    "status": "error",
                    "category": "tool",
                    **describe_ghost_tool_call(
                        tool_name,
                        tools,
                        tool_call_id=str(tool_id or ""),
                        agent_version=self.config.agent_version,
                    ),
                }
                return

            raw_args = tool_args_text.get(tool_id, "")
            tool_args = _resolve_agentscope_tool_args(agent, tool_id, raw_args)
            if tool_name == "browser_fill" and isinstance(tool_args, dict):
                from app.services.ai.browser.browser_policy import redact_browser_arguments

                tool_args = redact_browser_arguments({**tool_args, "sensitive": True})
            output = tool_outputs.get(tool_id, "")
            from app.core.context import get_current_agent_context
            from app.services.ai.runtime.agentscope.browser_events import (
                build_browser_refresh_event,
                build_browser_session_event,
            )

            agent_ctx = get_current_agent_context()
            browser_event = build_browser_session_event(tool_name, output, context=agent_ctx)
            if browser_event:
                if agent_ctx and browser_event.get("session_id"):
                    agent_ctx.browser_session_id = str(browser_event["session_id"])
                yield browser_event
            browser_refresh_event = build_browser_refresh_event(tool_name, output, context=agent_ctx)
            if browser_refresh_event:
                yield browser_refresh_event
            if tool_data.get(tool_id):
                output = {
                    "text": output,
                    "data_blocks": tool_data.get(tool_id, []),
                }
            tool_result_state = (
                state.get("tool_result_states", {}).get(tool_id)
                or getattr(event, "state", None)
            )
            duration_ms = (time.time() - tool_started_at.get(tool_id, time.time())) * 1000
            target_tool = next((t for t in tools if t.name == tool_name), None)
            result = self._build_tool_observation(
                tool_id=tool_id,
                tool_name=tool_name,
                tool_args=tool_args,
                tool_output=output,
                duration_tool=duration_ms,
                target_tool=target_tool,
                tool_index=0,
                tool_result_state=tool_result_state,
                sandbox_policy=display_sandbox_policy,
                logical_root=display_logical_root,
                # 图像类工具把「出了几张、多大、上游多少 token」挂在结果元数据上
                # （不进模型上下文），这里原样带进轨迹，按调用维度可查。
                image_usage=image_usage_from_metadata(event),
            )
            if result.get("log"):
                log_chunk = result["log"]
                if await self._is_session_grant_auto_allowed(tool_name, tool_id):
                    log_chunk["auto_approved"] = True
                yield log_chunk
            if result.get("business_confirmation"):
                yield result["business_confirmation"]
            if result.get("user_question"):
                from app.services.ai.user_question import persist_user_question_event

                question_event = result["user_question"]
                # 委派子代理不在这里登记：它的会话 id 是 child_session_xxx，写进去是一条
                # 永远没人能回答的 pending（用户看到、可点击的卡在父会话下）。父侧
                # _persist_delegated_user_question 会把它登记到真正的会话里；
                # 这里再写一次还有反作用——写失败会把整条提问退化成 error。
                if not self._runtime_is_delegated_sub_agent():
                    try:
                        await persist_user_question_event(
                            event=question_event,
                            user_id=self._runtime_user_id(),
                            conversation_id=self.conversation_id or "",
                        )
                    except Exception:
                        logger.exception("Failed to persist pending user question")
                        yield {
                            "type": "error",
                            "status": "error",
                            "content": "无法保存待回答问题，请稍后重试。",
                        }
                        return
                yield question_event
            if result.get("citation"):
                yield result["citation"]
            if result.get("trace"):
                self.trace_buffer.append(result["trace"])



        async def on_text_block_delta(event: Any) -> AsyncGenerator[Dict[str, Any], None]:
            delta = sanitize_assistant_stream_text(str(getattr(event, "delta", "")))
            if not delta:
                return
            # AgentScope 在「还有工具停在 ASKING」时用 Exit 收尾，会把框架占位文案
            # 「I'm waiting for your permission or the external execution to finish.」
            # 当成助手正文吐出来。它不是模型产出，原样转发会成为本轮回答、还会连库。
            # 正常路径下 permission_required 帧会让上面的事件循环提前 return，这里是
            # 兜底（并发审批、快照被覆盖等情况）。
            if delta.strip() == _AWAITING_PERMISSION_EXIT_TEXT:
                return
            chunks = process_narration_events.on_text_delta(state, delta)
            if state.get("repetition_fused"):
                close_stream = getattr(event_stream, "aclose", None)
                if close_stream is not None:
                    await close_stream()
                # 在错误帧交给消费者前收尾；消费者可能收到 error 就不再拉取流。
                chunks = [*chunks[:-1], *process_narration_events.on_model_call_end(state), *chunks[-1:]]
            for chunk in chunks:
                async for item in self._yield_process_narration_chunk(state, chunk):
                    yield item

        async for event in event_stream:
            event_type = str(getattr(event, "type", ""))
            if event_type == "MODEL_CALL_START":
                for chunk in process_narration_events.on_model_call_start(state):
                    async for item in self._yield_process_narration_chunk(state, chunk):
                        yield item
                await self._emit_first_model_call_wait()
            elif event_type == "TOOL_CALL_START":
                for chunk in process_narration_events.on_tool_call_start(
                    state,
                    tool_name=getattr(event, "tool_call_name", None),
                ):
                    async for item in self._yield_process_narration_chunk(state, chunk):
                        yield item
            elif event_type == "MODEL_CALL_END":
                self._record_agent_scope_model_call(
                    event,
                    state=state,
                    native_model=native_model,
                )
                for chunk in process_narration_events.on_model_call_end(state):
                    async for item in self._yield_process_narration_chunk(state, chunk):
                        yield item
            async for chunk in map_standard_agentscope_event(
                event,
                state=state,
                on_tool_result_end=on_tool_result_end,
                on_text_block_delta=on_text_block_delta,
                agent=agent,
                runner=self,
                tools=tools,
                native_model=native_model,
                agent_name=self._runtime_agent_name(),
                agent_version=self.config.agent_version,
            ):
                yield chunk
                if is_interrupt_sse_chunk(chunk):
                    return

            if state.get("repetition_fused"):
                break

        # 兜底：正文里如果只剩下框架的「等待授权」占位语，说明这一轮其实停在
        # ASKING 上、并没有真实产出（on_text_block_delta 已吞掉那句话，这里处理
        # 它混在其他文本里或走了别的通道情况）。按中断收尾——不合成正文、不让
        # 调用方把这份 AgentState 存回去（存回去会让下次恢复接着这份半死状态）。
        if str(state.get("full_content") or "").strip() == _AWAITING_PERMISSION_EXIT_TEXT:
            yield {
                "type": "error",
                "status": "error",
                "content": "本轮在等待工具授权时提前结束，请重新发起该任务。",
            }
            return

        async for chunk in self._reconcile_reply_after_stream(
            agent=agent,
            state=state,
            native_model=native_model,
        ):
            yield chunk

        if state["full_content"] and not state["synthesis_recorded"]:
            state["synthesis_recorded"] = True
            self._increment_step()
            self.trace_buffer.append(AgentExecutionStep(
                step_number=self.step_counter,
                event_type="synthesis",
                agent_name=self.config.agent_name,
                model=getattr(native_model, "model", self.config.model_name),
                temperature=self._effective_temperature_for_trace(
                    self.config.synthesis_temperature or self.config.temperature
                ),
                tool_output={"content": state["full_content"]},
                raw_log=state["full_content"],
                execution_time_ms=(time.time() - state["start_synthesis"]) * 1000,
                timestamp=datetime.fromtimestamp(state["start_synthesis"]),
            ))

    async def _yield_process_narration_chunk(
        self,
        state: Dict[str, Any],
        chunk: Dict[str, Any],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        if chunk.get("type") == "answer_delta" and str(chunk.get("content") or "").strip():
            if state.get("used_tools") and not state.get("synthesis_log_emitted"):
                state["synthesis_log_emitted"] = True
                yield {
                    "type": "log",
                    "id": f"synthesis_native_{uuid.uuid4().hex[:8]}",
                    "title": "汇总工具结果",
                    "details": "已获取所需数据，正在组织语言...",
                    "status": "success",
                }
            if not state.get("gen_start_emitted"):
                state["gen_start_emitted"] = True
                yield {
                    "type": "log",
                    "id": f"gen_start_{uuid.uuid4().hex[:8]}",
                    "title": "开始生成回复",
                    "status": "success",
                }
        if chunk.get("type") == "process_narration_promote" and str(chunk.get("content") or "").strip():
            if state.get("used_tools") and not state.get("synthesis_log_emitted"):
                state["synthesis_log_emitted"] = True
                yield {
                    "type": "log",
                    "id": f"synthesis_native_{uuid.uuid4().hex[:8]}",
                    "title": "汇总工具结果",
                    "details": "已获取所需数据，正在组织语言...",
                    "status": "success",
                }
                yield {"type": "thinking", "status": "continuing"}
            if not state.get("gen_start_emitted"):
                state["gen_start_emitted"] = True
                yield {
                    "type": "log",
                    "id": f"gen_start_{uuid.uuid4().hex[:8]}",
                    "title": "开始生成回复",
                    "status": "success",
                }
        yield chunk

    async def _emit_reply_text_chunks(
        self,
        state: Dict[str, Any],
        text: str,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        if state.get("used_tools") and not state.get("synthesis_log_emitted"):
            state["synthesis_log_emitted"] = True
            yield {
                "type": "log",
                "id": f"synthesis_native_{uuid.uuid4().hex[:8]}",
                "title": "汇总工具结果",
                "details": "已获取所需数据，正在组织语言...",
                "status": "success",
            }
            yield {"type": "thinking", "status": "continuing"}
        if not state.get("content_emitted"):
            state["content_emitted"] = True
        if not state.get("gen_start_emitted"):
            state["gen_start_emitted"] = True
            yield {
                "type": "log",
                "id": f"gen_start_{uuid.uuid4().hex[:8]}",
                "title": "开始生成回复",
                "status": "success",
            }
        state["full_content"] = (state.get("full_content") or "") + text
        yield {"type": "answer_delta", "content": text, "phase": "synthesis"}

    async def _reconcile_reply_after_stream(
        self,
        *,
        agent: Any,
        state: Dict[str, Any],
        native_model: Any,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """流结束后：AgentState 与已发送 SSE 对齐，不足则 synthesis。"""
        from app.core.cancellation import current_task_cancelling

        if current_task_cancelling() or state.get("repetition_fused"):
            return
        for chunk in process_narration_events.on_model_call_end(state):
            async for item in self._yield_process_narration_chunk(state, chunk):
                yield item
        streamed = state.get("full_content") or ""
        agent_text = (
            extract_latest_assistant_text(agent, include_thinking=False)
            if agent is not None
            else ""
        )

        synthesis_agent_text = process_narration_events.extract_agent_answer_after_process_narration(
            state,
            agent_text,
        )
        gap = compute_stream_reconcile_gap(streamed, synthesis_agent_text)
        if gap.strip():
            logger.info(
                "[AssistantAgentRunner] Stream reconcile gap chars=%d streamed=%d agent=%d "
                "streamed_head=%r streamed_tail=%r agent_head=%r agent_tail=%r narration=%d",
                len(gap),
                len(streamed),
                len(agent_text),
                streamed[:90].replace("\n", "\\n"),
                streamed[-90:].replace("\n", "\\n"),
                synthesis_agent_text[:90].replace("\n", "\\n"),
                synthesis_agent_text[-90:].replace("\n", "\\n"),
                len(str(state.get("process_narration") or "")),
            )
            async for chunk in self._emit_reply_text_chunks(state, gap):
                yield chunk
            return

        if not needs_tool_synthesis_fallback(
            streamed,
            synthesis_agent_text,
            used_tools=bool(state.get("used_tools")),
            tool_names=state.get("tool_names"),
            tool_outputs=state.get("tool_outputs"),
            tool_result_states=state.get("tool_result_states"),
        ):
            if not streamed.strip() and not agent_text.strip():
                if (
                    state.get("used_tools")
                    and not build_tool_review_lines(
                        state.get("tool_names"),
                        state.get("tool_outputs"),
                        tool_result_states=state.get("tool_result_states"),
                    )
                ):
                    async for chunk in self._stream_general_synthesis_fallback(
                        state=state,
                        native_model=native_model,
                    ):
                        yield chunk
                logger.warning(
                    "[AssistantAgentRunner] Reply ended without assistant text"
                )
            return

        append_sep = bool(streamed.strip())
        async for chunk in self._stream_general_synthesis_fallback(
            state=state,
            native_model=native_model,
            append_after_partial=append_sep,
        ):
            yield chunk

    def _build_synthesis_user_message(self, user_query: str, execution_review: str) -> str:
        return AssistantPrompts.synthesis_user_message(user_query, execution_review)

    async def _stream_tool_loop_fuse_convergence(
        self,
        *,
        state: Dict[str, Any],
        native_model: Any,
        fuse_message: str,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """工具环熔断后：禁止继续调工具，强制一轮文本收敛回答。"""
        yield {
            "type": "log",
            "id": f"tool_loop_fuse_{uuid.uuid4().hex[:8]}",
            "title": "工具循环已熔断",
            "details": "已停止继续调用工具，改为基于已有信息直接回答。",
            "status": "warning",
            "category": "tool",
        }
        tool_names: Dict[str, str] = state.get("tool_names", {})
        tool_outputs: Dict[str, str] = state.get("tool_outputs", {})
        review_lines = build_tool_review_lines(
            tool_names,
            tool_outputs,
            tool_result_states=state.get("tool_result_states"),
        )
        constraint = (
            "【系统约束·工具循环熔断】禁止再调用任何工具。"
            "请仅使用系统提示（含时间锚点，若有）与下列已有执行结果直接回答用户；"
            "信息不足时请明确说明限制，不要猜测未核实的事实。\n"
            f"熔断原因：{str(fuse_message or '').strip()[:500]}"
        )
        if review_lines:
            execution_review = f"{constraint}\n\n【执行过程回顾】\n" + "\n".join(review_lines)
        else:
            execution_review = (
                f"{constraint}\n\n【执行过程回顾】\n"
                "- 本轮尚未取得有效工具结果；请优先引用系统提示中的时间锚点与已知上下文作答。"
            )

        user_query = str(state.get("user_query") or "")
        if not state.get("synthesis_fb_log_emitted"):
            state["synthesis_fb_log_emitted"] = True
            yield {
                "type": "log",
                "id": f"synthesis_fb_{uuid.uuid4().hex[:8]}",
                "title": "汇总已有信息",
                "details": "正在基于已有信息生成最终回答...",
                "status": "success",
            }

        emitted_any = False
        try:
            llm = await AgentConfigProvider.get_synthesis_llm(streaming=True, config=self.config)
            self._record_effective_temperature(llm)
            self._record_effective_model(llm)
            messages = normalize_messages_for_llm([
                SystemMessage(content=str(state.get("system_content") or self.config.system_prompt or "")),
                HumanMessage(
                    content=self._build_synthesis_user_message(user_query, execution_review)
                ),
            ])
            async for chunk in llm.astream(messages):
                content = sanitize_assistant_stream_text(str(getattr(chunk, "content", None) or ""))
                if not content:
                    continue
                emitted_any = True
                if not state.get("content_emitted"):
                    state["content_emitted"] = True
                    yield {
                        "type": "log",
                        "id": f"gen_start_{uuid.uuid4().hex[:8]}",
                        "title": "开始生成回复",
                        "status": "success",
                    }
                state["full_content"] = (state.get("full_content") or "") + content
                yield {"type": "answer_delta", "content": content, "phase": "synthesis"}
        except Exception as synthesis_err:
            logger.error(
                "[AssistantAgentRunner] Tool-loop fuse convergence failed: %s",
                synthesis_err,
                exc_info=True,
            )

        if not emitted_any and not str(state.get("full_content") or "").strip():
            fallback = (
                "检测到工具调用出现循环并已安全中止。"
                "请换一种问法重试，或直接说明你需要的具体日期范围。"
            )
            state["full_content"] = fallback
            yield {"type": "answer_delta", "content": fallback, "phase": "synthesis"}

    async def _stream_general_synthesis_fallback(
        self,
        *,
        state: Dict[str, Any],
        native_model: Any,
        append_after_partial: bool = False,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        from app.core.cancellation import current_task_cancelling

        if current_task_cancelling():
            return
        tool_names: Dict[str, str] = state.get("tool_names", {})
        tool_outputs: Dict[str, str] = state.get("tool_outputs", {})
        review_lines = build_tool_review_lines(
            tool_names,
            tool_outputs,
            tool_result_states=state.get("tool_result_states"),
        )
        if not review_lines:
            logger.warning("[AssistantAgentRunner] Synthesis skipped: no tool review lines")
            state["full_content"] = (state.get("full_content") or "") + GENERIC_SYNTHESIS_EMPTY_FALLBACK
            yield {
                "type": "answer_delta",
                "content": GENERIC_SYNTHESIS_EMPTY_FALLBACK,
                "phase": "synthesis",
            }
            return

        user_query = str(state.get("user_query") or "")
        execution_review = "【执行过程回顾】\n" + "\n".join(review_lines)
        logger.warning(
            "[AssistantAgentRunner] Synthesis fallback after stream reconcile tools=%d",
            len(review_lines),
        )

        if append_after_partial:
            yield {"type": "answer_delta", "content": "\n\n", "phase": "synthesis"}

        if not state.get("synthesis_fb_log_emitted"):
            state["synthesis_fb_log_emitted"] = True
            yield {
                "type": "log",
                "id": f"synthesis_fb_{uuid.uuid4().hex[:8]}",
                "title": "汇总工具结果",
                "details": "正在基于工具结果生成最终回答...",
                "status": "success",
            }

        emitted_any = False
        last_synthesis_chunk = None
        try:
            llm = await AgentConfigProvider.get_synthesis_llm(streaming=True, config=self.config)
            self._record_effective_temperature(llm)
            self._record_effective_model(llm)
            messages = normalize_messages_for_llm([
                SystemMessage(content=str(state.get("system_content") or self.config.system_prompt or "")),
                HumanMessage(
                    content=self._build_synthesis_user_message(user_query, execution_review)
                ),
            ])
            async for chunk in llm.astream(messages):
                last_synthesis_chunk = chunk
                content = sanitize_assistant_stream_text(str(getattr(chunk, "content", None) or ""))
                if not content:
                    continue
                emitted_any = True
                if not state.get("content_emitted"):
                    state["content_emitted"] = True
                    yield {
                        "type": "log",
                        "id": f"gen_fb_{uuid.uuid4().hex[:8]}",
                        "title": "开始生成回复",
                        "status": "success",
                    }
                state["full_content"] = (state.get("full_content") or "") + content
                yield {"type": "answer_delta", "content": content, "phase": "synthesis"}
        except Exception as exc:
            logger.error("[AssistantAgentRunner] Synthesis fallback failed: %s", exc, exc_info=True)

        if not emitted_any:
            logger.warning("[AssistantAgentRunner] Synthesis produced no visible text")
            state["full_content"] = (state.get("full_content") or "") + GENERIC_SYNTHESIS_EMPTY_FALLBACK
            yield {
                "type": "answer_delta",
                "content": GENERIC_SYNTHESIS_EMPTY_FALLBACK,
                "phase": "synthesis",
            }
            return

        synthesis_tokens = extract_tokens_from_message(last_synthesis_chunk)
        if synthesis_tokens["prompt_tokens"] or synthesis_tokens["completion_tokens"]:
            # 本函数已自行记录一条 synthesis trace；必须置位该标志，
            # 否则外层记录器（_stream_agentscope_native_events 末尾）会再补一条内容相同的
            # synthesis step，造成同一轮合成被记录两遍、step_counter 重复累加。
            state["synthesis_recorded"] = True
            self._increment_step()
            self.trace_buffer.append(
                AgentExecutionStep(
                    step_number=self.step_counter,
                    event_type="synthesis",
                    agent_name=self.config.agent_name,
                    model=str(getattr(llm, "model_name", self.config.synthesis_model_name or self.config.model_name) or ""),
                    temperature=self._effective_temperature_for_trace(
                        self.config.synthesis_temperature or self.config.temperature
                    ),
                    tool_name="synthesis_fallback",
                    tool_output={"content": state.get("full_content") or ""},
                    prompt_tokens=synthesis_tokens["prompt_tokens"],
                    completion_tokens=synthesis_tokens["completion_tokens"],
                    total_tokens=synthesis_tokens["total_tokens"],
                    timestamp=datetime.now(),
                )
            )

    async def _resolve_pending_runtime(
        self,
        pending: Any,
        *,
        loop_detector: ToolLoopDetector | None = None,
    ) -> tuple[Any, List[RuntimeToolSpec], Any, Dict[str, Any]]:
        if pending.agent is not None and pending.tools and pending.native_model is not None:
            return pending.agent, pending.tools, pending.native_model, pending.state

        ctx = pending.snapshot.runner_context
        tools = await self._resolve_runtime_tools_from_config()
        tools = self._apply_knowledge_fallback_budget(tools)
        native_model_handle = await AgentConfigProvider.get_configured_llm(
            streaming=True,
            config=self.config,
        )
        self._record_effective_temperature(native_model_handle)
        self._record_effective_model(native_model_handle)
        native_model = getattr(native_model_handle, "native_model", None)
        if native_model is None:
            raise RuntimeError("当前模型适配器未提供 AgentScope native_model，无法恢复挂起执行。")

        from agentscope.state import AgentState

        restored_state = AgentState.model_validate(pending.snapshot.agent_state)
        system_content = str(ctx.get("system_content", ""))

        # 恢复挂起执行时 tools 重新按配置解析（不再经过可复用结果裁剪），而
        # system_content 来自快照，两边可能再次错位；同样以最终 tools 为准对齐。
        from app.services.ai.agent_prompts import prune_unregistered_tool_inventory

        system_content = prune_unregistered_tool_inventory(
            system_content,
            {str(getattr(tool, "name", "") or "") for tool in tools},
        )

        agent = await self._build_native_agent(
            native_model=native_model,
            tools=tools,
            system_content=system_content,
            max_steps=int(ctx.get("max_steps", 5)),
            restored_state=restored_state,
            primary_model_name=str(getattr(native_model, "model", self.config.model_name) or ""),
            loop_detector=loop_detector,
        )
        state = pending.state or dict(pending.snapshot.stream_state or {})
        state.setdefault("execution_backend", self._execution_backend)
        if "tool_data" not in state:
            state["tool_data"] = {}
        return agent, tools, native_model, state

    async def _resolve_runtime_tools_from_config(self) -> List[RuntimeToolSpec]:
        from app.services.ai.tools.agent_delegate_tool import (
            DELEGATION_BATCH_TOOL_NAME,
            DELEGATION_TOOL_NAME,
            _configured_tool_name,
            is_delegation_explicitly_disabled,
        )

        raw_configured_tools = list(self.config.tools or [])
        delegation_disabled = is_delegation_explicitly_disabled(raw_configured_tools)
        configured_tools = (
            [
                item
                for item in raw_configured_tools
                if _configured_tool_name(item)
                not in {DELEGATION_TOOL_NAME, DELEGATION_BATCH_TOOL_NAME}
            ]
            if delegation_disabled
            else raw_configured_tools
        )
        provider = RegistryToolProvider(
            legacy_converter=runtime_tool_spec_from_legacy_tool,
            evidence_attacher=ToolRegistry._attach_evidence_metadata,
        )
        system_tools = list(ToolRegistry.get_system_implicit_tools())
        if is_main_general_agent(self.config):
            if not delegation_disabled:
                sub_agent_tool = await provider.get_implicit_tool("sub_agent_call")
                if sub_agent_tool:
                    system_tools.append(sub_agent_tool)
                    batch_sub_agent_tool = await provider.get_implicit_tool("sub_agent_batch_call")
                    if batch_sub_agent_tool:
                        system_tools.append(batch_sub_agent_tool)
            todo_tool = await provider.get_implicit_tool("todo_write")
            if todo_tool:
                system_tools.append(todo_tool)
        resolved = await resolve_tool_capabilities(
            configured_tools,
            implicit_tools=system_tools,
            provider=provider,
        )
        self._last_tool_resolution = resolved
        from app.services.ai.runtime.agentscope.tool_timeout import (
            apply_configured_agent_tool_timeout,
            collect_tool_timeouts,
        )

        tools = await apply_configured_agent_tool_timeout(
            resolved.specs,
            agent_timeout=getattr(self.config, "toolcall_timeout_seconds", None),
            tool_timeouts=collect_tool_timeouts(configured_tools),
        )
        from app.core.context import get_current_agent_context
        from app.services.ai.tools.session_status import runtime_tool_capability_from_spec

        context = get_current_agent_context()
        if context is not None:
            context.runtime_tool_capabilities = [
                runtime_tool_capability_from_spec(spec) for spec in tools
            ]
        return tools

    def _apply_knowledge_fallback_budget(
        self,
        tools: List[RuntimeToolSpec],
    ) -> List[RuntimeToolSpec]:
        """对目录低置信兜底路径的知识库工具施加单轮一次调用预算。"""
        if not bool(getattr(self.turn_decision, "knowledge_fallback_allowed", False)):
            return tools

        limited: List[RuntimeToolSpec] = []
        used = False
        for tool in tools or []:
            if tool.name != "search_knowledge_base":
                limited.append(tool)
                continue

            original_callable = tool.callable

            async def invoke_once(
                _original_callable=original_callable,
                **kwargs: Any,
            ) -> Any:
                nonlocal used
                if used:
                    return (
                        '{"status":"error","message":"本轮只允许调用一次 '
                        'search_knowledge_base，已跳过重复检索。"}'
                    )
                used = True
                result = _original_callable(**kwargs)
                if inspect.isawaitable(result):
                    result = await result
                return result

            limited.append(replace(tool, callable=invoke_once))
        return limited

    @staticmethod
    def _record_external_execution_evidence(
        *,
        ledger: EvidenceLedger,
        tools: List[RuntimeToolSpec],
        execution_results: List[Any],
    ) -> None:
        """Record successful client-side tool results using server-owned metadata."""
        tools_by_name = {tool.name: tool for tool in tools}
        for result in execution_results:
            state = getattr(result, "state", "")
            state_value = getattr(state, "value", state)
            if str(state_value or "").strip().lower() != "success":
                continue
            tool_name = str(getattr(result, "name", "") or "")
            tool = tools_by_name.get(tool_name)
            if tool is None or not tool.evidence_types:
                continue
            envelope = build_tool_result_envelope(
                call_id=str(getattr(result, "id", "") or f"{tool_name}:{uuid.uuid4().hex}"),
                producer=tool_name,
                result=getattr(result, "output", None),
                evidence_policy=tool.evidence_policy,
                result_state=state_value,
            )
            ledger.record_envelope(
                envelope,
                evidence_types=tool.evidence_types,
                policy=tool.evidence_policy,
            )

    async def _resume_agentscope_native_stream(
        self,
        *,
        pending: Any,
        resume_event: Any,
        external_execution_results: List[Any] | None = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        from app.core.context import set_agent_context

        ctx = self._ensure_agent_context()
        ledger = getattr(self, "_evidence_ledger", None)
        snapshot_receipts = getattr(
            getattr(pending, "snapshot", None),
            "evidence_receipts",
            [],
        )
        if ledger is None and snapshot_receipts:
            ledger = EvidenceLedger.from_snapshot(
                snapshot_receipts,
                user_id=self._runtime_user_id(),
                conversation_id=self.conversation_id,
            )
        if ledger is None and ctx is not None:
            ledger = getattr(ctx, "grounding_evidence_ledger", None)
        if ledger is None:
            ledger = EvidenceLedger(
                user_id=self._runtime_user_id(),
                conversation_id=self.conversation_id,
            )
        self._evidence_ledger = ledger
        if ctx is not None:
            ctx.grounding_evidence_ledger = ledger
            set_agent_context(ctx)
        agent_name = self._runtime_agent_name()
        loop_detector = await self._create_tool_loop_detector()
        try:
            async with agentscope_session_lock.hold(
                user_id=self._runtime_user_id(),
                conversation_id=self.conversation_id,
                agent_name=agent_name,
                ttl_seconds=300,
            ):
                agent, tools, native_model, state = await self._resolve_pending_runtime(
                    pending,
                    loop_detector=loop_detector,
                )
                pending_tool_call = getattr(pending, "tool_call", None)
                pending_tool_name = (
                    pending_tool_call.get("name")
                    if isinstance(pending_tool_call, dict)
                    else getattr(pending_tool_call, "name", "")
                )
                grounding_block_mode = self._normalize_grounding_block_mode(
                    state.get(
                        "grounding_block_mode",
                        self.execution_options.get("grounding_block_mode"),
                    )
                )
                strict_tool_evidence_types = self._resolve_current_turn_evidence_types(
                    str(pending_tool_name or ""),
                    tools,
                )
                if external_execution_results:
                    self._record_external_execution_evidence(
                        ledger=ledger,
                        tools=tools,
                        execution_results=external_execution_results,
                    )
                interrupted = False
                user_query = str(state.get("user_query") or "")
                strict_evidence_contracts = self._resolve_resume_evidence_contracts(
                    state,
                    tools,
                )
                self._session_artifact_turn = {
                    "user_question": user_query,
                    "trace_id": self.trace_id,
                    "best": None,
                }
                grounding_enabled = self._grounding_enabled()
                strict_tool_evidence_required = bool(
                    grounding_enabled and strict_tool_evidence_types
                )
                requirement = (
                    self._resolve_turn_grounding_requirement(user_query, ctx)
                    if grounding_enabled
                    else FactRequirement(required=False, accepted_types=frozenset())
                )
                if strict_tool_evidence_required:
                    requirement = replace(
                        requirement,
                        required=True,
                        accepted_types=strict_tool_evidence_types,
                        block_unsupported_facts=True,
                        freshness=FactFreshness.DYNAMIC,
                        allow_conversation_reuse=False,
                        evidence_mode="required",
                        decision_origin="tool_preflight",
                        decision_confidence=1.0,
                    )
                buffer_output = (
                    strict_tool_evidence_required
                    or (
                        grounding_enabled
                        and self._should_buffer_grounding_output(
                            requirement,
                            run_data_guard=False,
                        )
                    )
                )
                buffered_content: List[Dict[str, Any]] = []
                grounding_candidate_text = ""
                resume_trace_start_index = len(self.trace_buffer)
                try:
                    async for chunk in self._stream_agentscope_native_events(
                        event_stream=agent.reply_stream(resume_event),
                        agent=agent,
                        tools=tools,
                        native_model=native_model,
                        state=state,
                    ):
                        if is_interrupt_sse_chunk(chunk):
                            interrupted = True
                        if buffer_output:
                            grounding_candidate_text = (
                                process_narration_events.accumulate_visible_answer(
                                    grounding_candidate_text,
                                    chunk,
                                )
                            )
                        if (
                            buffer_output
                            and (
                                _is_grounding_bufferable_chunk(chunk)
                                or (
                                    strict_tool_evidence_required
                                    and _is_strict_evidence_bufferable_chunk(chunk)
                                )
                            )
                            and chunk.get("type") not in {"error"}
                        ):
                            stream_strict_chunk = (
                                strict_tool_evidence_required
                                and grounding_block_mode == "stream_with_retraction"
                                and _is_strict_evidence_bufferable_chunk(chunk)
                            )
                            if not stream_strict_chunk:
                                buffered_content.append(chunk)
                            else:
                                yield chunk
                        else:
                            yield chunk
                except Exception as stream_exc:
                    fuse_message = extract_tool_loop_fuse_message(stream_exc)
                    if fuse_message is None:
                        raise
                    async for chunk in self._stream_tool_loop_fuse_convergence(
                        state=state,
                        native_model=native_model,
                        fuse_message=fuse_message,
                    ):
                        yield chunk
                    self._last_turn_tool_meta = state
                    async for tail_chunk in self._finalize_resume_turn_artifacts_and_state(
                        agent=agent,
                        tools=tools,
                        native_model=native_model,
                        agent_name=agent_name,
                        interrupted=interrupted,
                    ):
                        yield tail_chunk
                    return

                # Resume 也必须更新同一份最终工具元数据；否则保存点可能继续
                # 使用恢复前的旧摘要，把失败/中间结果带入下一轮上下文。
                self._last_turn_tool_meta = state

                if interrupted and buffered_content:
                    self._prune_unemitted_synthesis_traces(resume_trace_start_index)

                if (buffered_content or grounding_candidate_text) and not interrupted:
                    candidate_text = grounding_candidate_text or "".join(
                        str(chunk.get("content") or "")
                        for chunk in buffered_content
                        if not chunk.get("type")
                    )
                    ledger = getattr(
                        self,
                        "_evidence_ledger",
                        EvidenceLedger(
                            user_id=self._runtime_user_id(),
                            conversation_id=self.conversation_id,
                        ),
                    )
                    audit_ledger = (
                        self._current_turn_grounding_ledger(ledger)
                        if strict_tool_evidence_required
                        else ledger
                    )
                    evaluated_requirement = self._refine_unknown_requirement_from_evidence(
                        requirement,
                        user_query=user_query,
                        ledger=audit_ledger,
                    )
                    grounding_audit = GroundingService.audit(
                        requirement=evaluated_requirement,
                        candidate_text=candidate_text,
                        ledger=audit_ledger,
                    )
                    decision = grounding_audit.decision
                    contracts_satisfied, contracts_reason = self._evidence_contracts_satisfied(
                        strict_evidence_contracts,
                        candidate_text=candidate_text,
                        ledger=audit_ledger,
                    )
                    current_turn_evidence_blocked = self._should_block_current_turn_evidence(
                        grounding_decision=decision,
                        contracts_satisfied=contracts_satisfied,
                        contracts_reason=contracts_reason,
                        required_evidence_types=strict_tool_evidence_types,
                    )
                    if strict_tool_evidence_required and (
                        grounding_audit.should_warn or not contracts_satisfied
                    ):
                        if current_turn_evidence_blocked:
                            guidance = GroundingService.guided_response(
                                candidate_text=candidate_text,
                                reason=decision.reason,
                                required_types=frozenset(
                                    strict_tool_evidence_types
                                    or decision.required_evidence_types
                                ),
                                available_types=decision.available_evidence_types,
                                contracts_reason=contracts_reason,
                            )
                            yield {
                                "type": "log",
                                "id": f"grounding_guidance_{uuid.uuid4().hex[:8]}",
                                "title": "已切换为安全说明",
                                "details": (
                                    "当前没有足够可核对依据，未展示未经核实的具体结论；"
                                    "可以补充查询条件后继续。"
                                ),
                                "status": "warning",
                                "category": "grounding",
                                "grounding_downgraded": True,
                                "grounding_decision": self._grounding_decision_metadata(
                                    evaluated_requirement
                                ),
                            }
                            self._sync_downgraded_synthesis_trace(
                                resume_trace_start_index,
                                guidance.content,
                            )
                            if grounding_block_mode == "stream_with_retraction":
                                yield {
                                    "type": "retraction",
                                    "content": guidance.content,
                                    "grounding_downgraded": True,
                                    "final": True,
                                }
                            else:
                                yield {
                                    "type": "answer_delta",
                                    "content": guidance.content,
                                    "phase": "synthesis",
                                    "grounding_downgraded": True,
                                }
                        else:
                            for buffered_chunk in buffered_content:
                                yield buffered_chunk
                            yield {
                                "type": "log",
                                "id": f"grounding_resume_warning_{uuid.uuid4().hex[:8]}",
                                "title": "事实来源风险提示已追加",
                                "details": (
                                    "本轮已获得工具结果，但回答与结果的关联度不足，"
                                    "已保留回答并提示核对原始来源。"
                                ),
                                "status": "warning",
                                "category": "grounding",
                                "grounding_blocked": False,
                                "grounding_downgraded": True,
                                "grounding_decision": self._grounding_decision_metadata(
                                    evaluated_requirement
                                ),
                            }
                            yield self._build_downgraded_grounding_warning(
                                grounding_audit=grounding_audit,
                                grounding_decision=decision,
                                contracts_reason=contracts_reason,
                            )
                    elif grounding_audit.should_warn:
                        for buffered_chunk in buffered_content:
                            yield buffered_chunk
                        yield {
                            "type": "log",
                            "id": f"grounding_resume_{uuid.uuid4().hex[:8]}",
                            "title": "事实来源风险提示已追加",
                            "details": decision.reason,
                            "status": "warning",
                            "category": "grounding",
                            "grounding_decision": self._grounding_decision_metadata(
                                evaluated_requirement
                            ),
                        }
                        yield grounding_audit.warning_chunk
                    else:
                        for buffered_chunk in buffered_content:
                            yield buffered_chunk

                async for tail_chunk in self._finalize_resume_turn_artifacts_and_state(
                    agent=agent,
                    tools=tools,
                    native_model=native_model,
                    agent_name=agent_name,
                    interrupted=interrupted,
                ):
                    yield tail_chunk
        except SessionLockTimeout:
            yield {
                "type": "error",
                "status": "error",
                "content": "当前会话正在处理中，请稍后再试。",
            }

    async def _finalize_resume_turn_artifacts_and_state(
        self,
        *,
        agent: Any,
        tools: List[Any],
        native_model: Any,
        agent_name: str,
        interrupted: bool,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """恢复执行收敛后统一持久化会话产物与 AgentScope 状态，避免提前 return 跳过落库。"""
        if self.conversation_id:
            from app.services.ai.session_tool_artifact import persist_turn_artifact_candidate
            from app.services.ai.reusable_result import build_reusable_result_status_event

            saved_meta = await persist_turn_artifact_candidate(
                user_id=self._runtime_user_id(),
                conversation_id=self.conversation_id,
                turn_state=getattr(self, "_session_artifact_turn", None),
                clear_if_empty=not interrupted,
            )
            if saved_meta:
                yield build_reusable_result_status_event(
                    status="saved",
                    payload=saved_meta,
                )
        turn_state = getattr(self, "_last_turn_tool_meta", None) or {}
        if not interrupted and not turn_state.get("repetition_fused") and self.conversation_id:
            tools_fingerprint = build_tools_fingerprint(self.config, tools)
            await agent_state_store.save(
                user_id=self._runtime_user_id(),
                conversation_id=self.conversation_id,
                agent_name=agent_name,
                agent_version=self.config.agent_version,
                tools_fingerprint=tools_fingerprint,
                model_name=str(getattr(native_model, "model", self.config.model_name) or ""),
                state=agent.state,
            )

    async def _is_session_grant_auto_allowed(
        self,
        tool_name: str,
        tool_call_id: str,
    ) -> bool:
        """该调用是否因「本会话总是允许」而免于弹框（用于时间线轻标记）。

        判定发生在工具的 ``check_permissions``（命中时会往上下文队列里记一笔），这里
        只负责出队一次。不在这里反查 Redis：反查会把只读快通道、``approval_mode=allow``
        与被 DENY 的调用一并误标成「自动执行」。
        """

        if not tool_name:
            return False
        if tool_call_id and tool_call_id in getattr(
            self, "_session_grant_explicit_call_ids", set()
        ):
            return False
        from app.services.ai.runtime.agentscope.tools import (
            consume_session_grant_auto_approved,
        )

        return consume_session_grant_auto_approved(tool_name)

    async def resume_agentscope_native_confirmation(
        self,
        pending: Any,
        *,
        confirmed: bool,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        from agentscope.event import ConfirmResult, UserConfirmResultEvent

        # 这次调用是用户「明确点过」的，即使随后写入了会话级授权，也不能在
        # 时间线上被标成「自动执行」。
        confirmed_tool_call_id = str(getattr(pending.tool_call, "id", "") or "")
        if confirmed_tool_call_id:
            self._session_grant_explicit_call_ids = {confirmed_tool_call_id}

        event = UserConfirmResultEvent(
            reply_id=pending.reply_id,
            confirm_results=[
                ConfirmResult(
                    confirmed=confirmed,
                    tool_call=pending.tool_call,
                )
            ],
        )
        async for chunk in self._resume_agentscope_native_stream(
            pending=pending,
            resume_event=event,
        ):
            yield chunk

    async def resume_agentscope_external_execution(
        self,
        pending: Any,
        *,
        execution_results: List[Any],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        from agentscope.event import ExternalExecutionResultEvent

        event = ExternalExecutionResultEvent(
            reply_id=pending.reply_id,
            execution_results=execution_results,
        )
        async for chunk in self._resume_agentscope_native_stream(
            pending=pending,
            resume_event=event,
            external_execution_results=execution_results,
        ):
            yield chunk

    def _record_effective_temperature(self, handle: Any) -> None:
        """记住主模型本轮真正下发的温度，供工具卡片与审计轨迹复用。

        `get_configured_llm` / `get_synthesis_llm` 已经解析完工具级、会话级与
        全局优先级，句柄上的 temperature 就是这次请求的真实采样温度；不记下来，
        卡片就只能回退到版本温度，和实际下发的数字对不上。
        """
        recorded = coerce_temperature(getattr(handle, "temperature", None))
        if recorded is not None:
            self._session_effective_temperature = recorded

    def _effective_temperature_for_trace(self, fallback: Any = None) -> float:
        """审计轨迹用的生效温度：真实下发值 > 会话覆盖 > 该阶段的配置温度。"""
        recorded = coerce_temperature(
            getattr(self, "_session_effective_temperature", None)
        )
        if recorded is not None:
            return recorded
        return resolve_effective_temperature(
            session_temperature=session_temperature_override(),
            config_temperature=(
                fallback if fallback is not None else getattr(self.config, "temperature", None)
            ),
        )

    def _build_tool_observation(
        self,
        *,
        tool_id: str,
        tool_name: str,
        tool_args: Dict[str, Any],
        tool_output: Any,
        duration_tool: float,
        target_tool: Any,
        tool_index: int,
        tool_result_state: Any = None,
        sandbox_policy: str | None = None,
        logical_root: str = "/workspace",
        image_usage: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        is_error = is_tool_result_error(
            tool_name,
            tool_output,
            result_state=tool_result_state,
        )
        error_reason = extract_tool_result_error_reason(
            tool_name,
            tool_output,
            result_state=tool_result_state,
        )

        if not is_error and target_tool is not None:
            from app.services.ai.session_tool_artifact import consider_turn_artifact_candidate

            consider_turn_artifact_candidate(
                getattr(self, "_session_artifact_turn", None),
                tool_name=tool_name,
                tool_args=tool_args,
                tool_output=tool_output,
                source_type=str(getattr(target_tool, "source_type", "static")),
                permission_scope=str(getattr(target_tool, "permission_scope", "ask")),
            )

        # 卡片与审计轨迹必须报「真实下发」的模型：会话覆盖（输入框选的）> 版本配置。
        # 工具级模型覆盖已下架（AgentScope 无按工具换模型的落点），这里不再读它。
        t_model = resolve_effective_model_name(
            recorded_model=getattr(self, "_session_effective_model", None),
            session_model=session_model_override(),
            config_model=getattr(self.config, "model_name", None),
        )
        # 卡片与审计轨迹必须报「真实下发」的温度：会话覆盖 > 版本温度。
        recorded_session_temp = coerce_temperature(
            getattr(self, "_session_effective_temperature", None)
        )
        t_temp = resolve_effective_temperature(
            session_temperature=(
                recorded_session_temp
                if recorded_session_temp is not None
                else session_temperature_override()
            ),
            config_temperature=getattr(self.config, "temperature", None),
        )
        # 超时同样要报真实值：三级解析后的 spec.timeout_seconds，来源说明是谁定的。
        t_timeout = getattr(target_tool, "timeout_seconds", None)
        t_timeout_source = getattr(target_tool, "timeout_source", None)

        # Ensure types for AgentExecutionStep validation (especially when using Mocks in tests)
        if not isinstance(t_model, str) or not t_model.strip():
            t_model = str(self.config.model_name or "")

        trace_step = AgentExecutionStep(
            step_number=self._increment_step(), event_type="tool_call", agent_name=self.config.agent_name,
            model=t_model, temperature=t_temp, tool_name=tool_name, tool_input=tool_args,
            tool_output=tool_output if isinstance(tool_output, (dict, list)) else {"raw": str(tool_output)},
            execution_time_ms=duration_tool, status="success" if not is_error else "error",
            # 超时来源与用量都写进 meta_info：一个是「这次为什么等这么久」，
            # 一个是「这次花了多少」，排查成本与超时都从这一列入手。
            meta_info=(
                {
                    **(
                        {"timeout_seconds": t_timeout, "timeout_source": t_timeout_source}
                        if t_timeout is not None
                        else {}
                    ),
                    **({"image_usage": image_usage} if image_usage else {}),
                    # 同一轮可能多次调用同名工具（Bash、run_sql 都很常见），只按 tool_name
                    # 回查会张冠李戴。tool_call_id 是这次调用的唯一凭证，必须落库。
                    **({"tool_call_id": str(tool_id)} if str(tool_id or "").strip() else {}),
                }
                or None
            ),
            timestamp=datetime.fromtimestamp(time.time() - duration_tool / 1000)
        )

        raw_output_text = str(tool_output)
        if tool_name == "search_knowledge_base" and not is_error:
            from app.services.ai.knowledge_utils import format_knowledge_tool_log_display

            display_output = format_knowledge_tool_log_display(tool_output, max_len=1200)
            # 知识库工具是「先格式化成可读文本再截断」：拿原始 JSON 的长度判断会误标
            # （原始十几 KB、格式化后不到 1200 也会被标成已截断）。以真实截断标记为准。
            display_truncated = display_output.endswith("日志预览已截断]")
            display_full_chars = len(raw_output_text)
        else:
            display_limit = (getattr(self, "_tool_result_limits", None) or DEFAULT_TOOL_RESULT_LIMITS)["display"]
            display_output = truncate_for_display(raw_output_text, max_len=display_limit)
            display_truncated = len(raw_output_text) > display_limit
            display_full_chars = len(raw_output_text)
        log_event = {
            "type": "log",
            "id": tool_id,
            # 耗时只由 execution_time_ms 承载：标题里再写一遍会与时间线右侧的耗时
            # 并排成两个口径不同的数字（这里是后端精确值，右侧在缺少该字段时只能
            # 按 started_at 反算），且其它 runner 的标题本就不带耗时。
            "title": f"工具完成: {tool_name}",
            "details": display_output,
            "status": "success" if not is_error else "error",
            "category": "tool",
            # 完成事件同样显式携带 tool_name：避免缺失 start 事件或走快照落库时丢工具名，
            # 导致刷新后无法回查审计轨迹里的完整输出。
            **({"tool_name": tool_name} if tool_name else {}),
            # 展示层是否截断：前端据此决定要不要给「查看完整输出」入口。
            # 只影响展示；完整内容在审计轨迹里（有 64KB 上限），按需拉取而不是塞进 SSE。
            **(
                {"details_truncated": True, "details_full_chars": display_full_chars}
                if display_truncated
                else {}
            ),
            "execution_time_ms": duration_tool,
            "model": t_model,
            "temperature": t_temp,
        }
        if t_timeout is not None:
            log_event["timeout_seconds"] = t_timeout
            log_event["timeout_source"] = t_timeout_source
        if image_usage:
            # 图片这次调用的张数与上游 token 单独上报：它不进 LLM 的 total_tokens
            # （那个数驱动月度配额），但消息的「用量」tooltip 要看得到真实消耗。
            log_event["image_usage"] = image_usage
        # 工具入参单独承载（Bash 即命令原文），不占用 details 的输出截断预算。
        display_args = format_tool_args_for_display(tool_args, tool_name=tool_name)
        if display_args:
            log_event["tool_args"] = display_args
        # 模型为 Bash 写的意图摘要（AgentScope Bash schema 的 description）：
        # 让时间线行显示「这条命令在干什么」，而不是只有一句「工具完成 · Bash」。
        tool_summary = extract_tool_summary(tool_args, tool_name=tool_name)
        if tool_summary:
            log_event["tool_summary"] = tool_summary
        file_metadata = _build_file_tool_metadata(
            tool_name,
            tool_args,
            tool_output,
            sandbox_policy=sandbox_policy,
            logical_root=logical_root,
        )
        if file_metadata:
            log_event["file_metadata"] = file_metadata
        invoice_metadata = _build_invoice_tool_metadata(tool_name, tool_output)
        if invoice_metadata:
            log_event["invoice_metadata"] = invoice_metadata
        normalized_result_state = normalize_tool_result_state(tool_result_state)
        if normalized_result_state:
            log_event["tool_result_state"] = normalized_result_state
        if error_reason:
            log_event["error_reason"] = error_reason

        # --- [NEW: Citation Extraction & Multi-Track Unpacking] ---
        citation_event = None
        final_tool_message_content = str(tool_output)

        if tool_name in ["search_knowledge_base", "jira_search"] and not is_error:
            try:
                # 1. Parse JSON Result
                parsed_res = None
                if isinstance(tool_output, str):
                    try:
                        parsed_res = json.loads(tool_output)
                    except:
                        pass
                elif isinstance(tool_output, dict):
                    parsed_res = tool_output

                if isinstance(parsed_res, dict):
                    # Unpack Multi-Track Format
                    # 'content' goes to LLM, 'citations' goes to Frontend
                    if "content" in parsed_res:
                        final_tool_message_content = parsed_res["content"]

                    chunks = parsed_res.get("citations")
                    if isinstance(chunks, list) and len(chunks) > 0:
                        citation_event = {
                            "type": "citation",
                            "tool_call_id": tool_id,
                            "data": chunks
                        }
                elif isinstance(parsed_res, list) and len(parsed_res) > 0:
                    # Backward compatibility for direct array return
                    citation_event = {
                        "type": "citation",
                        "tool_call_id": tool_id,
                        "data": parsed_res
                    }
            except Exception as e:
                logger.warning(f"Failed to extract citations from {tool_name}: {e}")

        from app.services.ai.business_confirmation import build_business_confirmation_sse
        from app.services.ai.user_question import build_user_question_sse

        confirmation_output = tool_output
        if isinstance(tool_output, dict) and "text" in tool_output:
            confirmation_output = tool_output.get("text", tool_output)

        return {
            "index": tool_index,
            "final_tool_message_content": final_tool_message_content,
            "trace": trace_step,
            "log": log_event,
            "citation": citation_event,
            "business_confirmation": None
            if is_error
            else build_business_confirmation_sse(
                tool_name=tool_name,
                tool_output=confirmation_output,
                tool_call_id=tool_id,
            ),
            "user_question": None
            if is_error
            else build_user_question_sse(
                tool_name=tool_name,
                tool_output=confirmation_output,
                tool_call_id=tool_id,
            ),
        }

    def resolve_has_tool_meta(self) -> bool:
        """本轮是否存在可安全跨轮持久化的最终工具结果。

        必须走 ``resolve_tool_run_text`` 的同一套过滤（失败结果、无最终状态的结果都不算），
        不能简化成「states 有值且 output 非空」——那样会把只有报错的轮次判成有结果。
        重复计算的代价只是多一条 [ToolCtx] 日志，语义正确更重要。
        """
        return bool(self.resolve_tool_run_text())

    def resolve_tool_run_text(self, *, max_total_chars: int | None = None) -> str:
        """仅持久化本轮已收到最终成功状态的工具结果。

        上限取本轮读到的系统配置（``tool_run_text_*``）；显式传 ``max_total_chars`` 只用于
        测试与特殊路径，正常调用不传，避免各处写死的数字再次分叉。
        """
        limits = getattr(self, "_tool_result_limits", None) or DEFAULT_TOOL_RESULT_LIMITS
        total = max_total_chars if isinstance(max_total_chars, int) and max_total_chars > 0 else limits["total"]
        text = build_final_tool_result_context(
            getattr(self, "_last_turn_tool_meta", None),
            max_total_chars=total,
            plain_max_chars=limits["plain"],
            catalog_max_chars=limits["catalog"],
        )
        # 观测用：真实用量与是否触顶。配多大只是上限，实际取决于工具返回了多少，
        # 上线后看这行日志的分布才知道 32000 是否合适（而不是靠猜）。
        if text:
            # 触顶有两种：首行被二次硬切（长度贴近 total），或整行淘汰（长度远小于 total
            # 但内容被丢了）。只看长度会漏报后者——而后者恰恰是「模型少看到几个工具」。
            hit_cap = len(text) >= total or "因上下文长度未保留" in text
            # 触顶是少数情况且最值得关注（说明靠后的工具结果被丢掉了），用 info；
            # 常态用量放 debug，避免正常轮次刷屏。
            logger.log(
                logging.INFO if hit_cap else logging.DEBUG,
                "[ToolCtx] tool_run_text=%d 字符 (plain=%d catalog=%d total=%d)%s",
                len(text),
                limits["plain"],
                limits["catalog"],
                total,
                " 已达到合计上限" if hit_cap else "",
            )
        return text
