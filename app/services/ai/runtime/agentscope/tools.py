from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import json
import logging
import math
import os
import re
import shlex
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from app.services.ai.grounding.models import EvidenceType
from app.services.ai.runtime.agentscope.errors import RuntimeToolError, RuntimeTimeoutError, ToolLoopFuseError
from app.services.ai.runtime.shell_deletion_policy import assess_shell_deletion
from app.services.ai.runtime.tool_loop_detector import ToolLoopDetector
from app.services.ai.runtime.agentscope.tool_timeout import (
    DEFAULT_AGENT_MAX_TOOLCALL_TIMEOUT,
    effective_tool_timeout,
    reset_active_tool_timeout_seconds,
    set_active_tool_timeout_seconds,
)
from app.services.ai.runtime.agentscope.stream_reconcile import (
    DEFAULT_TOOL_OUTPUT_MAX_LEN,
    truncate_for_context,
)
from app.services.ai.runtime.agentscope.tool_result_limits import (
    HARD_MAX_MIN,
    load_tool_result_hard_max_chars,
)
from app.services.ai.runtime.agentscope.tool_result import (
    IMAGE_USAGE_METADATA_KEY,
    attach_tool_call_id_metadata,
    build_tool_result_envelope,
    is_tool_execution_success,
    is_tool_result_failure_state,
)

from app.services.ai.runtime.agentscope.tool_parallel import (
    is_tool_concurrency_safe,
    execute_with_concurrency_guard,
)


logger = logging.getLogger(__name__)

from app.services.ai.runtime.command_policy import (  # noqa: E402
    is_shell_like_tool_name,
    matches_forbidden_command,
    shell_command_tokens,
)


ToolSourceType = Literal["static", "generic_api", "mcp", "class", "system", "script_tool"]
RuntimePermissionScope = Literal["read", "write", "ask", "dangerous"]
RuntimeApprovalMode = Literal["ask", "allow", "deny", "unattended"]

_TOOL_LOOP_MODEL_GUIDANCE = (
    "请停止继续调用任何工具，基于已经获得的结果直接回答用户；"
    "如果现有信息不足，请明确说明限制，不要再次尝试工具调用。"
)

#: 下发给执行侧（沙箱 bash / 脚本工具）的超时预算比平台 deadline 提前的秒数。
#: 与 ``exec_command`` 的 0.5s margin 同口径：内层先到才能 kill 进程组并返回
#: 确定结果；外层先到只会取消等待，而取消可能被工具链吞掉。
TOOL_TIMEOUT_INNER_MARGIN_SECONDS = 0.5

VALID_RUNTIME_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def is_valid_runtime_tool_name(name: str | None) -> bool:
    """Return whether a tool name is accepted by OpenAI-compatible APIs."""
    return bool(VALID_RUNTIME_TOOL_NAME_RE.fullmatch(str(name or "")))


def _tool_loop_fuse_message(reason: str) -> str:
    return f"{reason} {_TOOL_LOOP_MODEL_GUIDANCE}".strip()


def _raise_tool_loop_fuse(reason: str) -> None:
    """熔断后抛出可穿透 AgentScope toolkit 软 ERROR 包装的异常。

    Toolkit 会把普通 Exception 收成 ToolChunk(ERROR) 继续 ReAct；
    DeveloperOrientedException 会向上抛出，便于 runner 硬停工具环并强制文本收敛。
    """
    message = _tool_loop_fuse_message(reason)
    try:
        from agentscope.exception import DeveloperOrientedException
    except Exception:
        raise ToolLoopFuseError(message) from None
    raise DeveloperOrientedException(message)


async def _format_runtime_tool_result(
    result: Any, *, tool_name: str = "", max_len: int | None = None
) -> str:
    """将工具结果转换为模型可读文本；平台只在可配的绝对上限处按字符截断。

    正常超长交给 AgentScope 的 tool_result_limit 按 token 卸载到工作区文件。
    ``max_len`` 只给不跟随全局硬上限的既有路径用（如原生工具错误片）。
    """
    if isinstance(result, str):
        text = result
    else:
        try:
            text = json.dumps(result, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(result)
    if max_len is None and len(text) <= HARD_MAX_MIN:
        # 任何合法的硬上限都不会低于 HARD_MAX_MIN（200）：短结果不可能截断，
        # 直接短路避免每次短工具返回都触发 ConfigService / Redis / DB 读取。
        return text
    limit = max_len if max_len is not None else await load_tool_result_hard_max_chars()
    formatted = truncate_for_context(text, max_len=limit)
    if len(text) > limit:
        logger.warning(
            "[RuntimeTool] 工具结果超过平台上限，已截断: tool=%s, %d -> %d 字符",
            tool_name or "-",
            len(text),
            len(formatted),
        )
    return formatted


def _split_image_usage(result: Any) -> tuple[Any, dict[str, Any] | None]:
    """把计量字段从工具结果里摘出来，改由 ToolChunk 元数据带走。

    返回 ``(干净结果, 计量字典)``。不是 dict、或没这个键时原样返回，多一次拷贝都不做。
    """
    if not isinstance(result, dict) or IMAGE_USAGE_METADATA_KEY not in result:
        return result, None
    usage = result.get(IMAGE_USAGE_METADATA_KEY)
    clean = {
        key: value for key, value in result.items() if key != IMAGE_USAGE_METADATA_KEY
    }
    if not isinstance(usage, dict) or not usage:
        return clean, None
    return clean, usage


def _tool_chunk_metadata(
    call_id: str, image_usage: dict[str, Any] | None = None
) -> dict[str, Any]:
    """ToolChunk 元数据：凭证 ID 必带，计量信息有才带。"""
    metadata: dict[str, Any] = {"nanzi_call_id": call_id}
    if image_usage:
        metadata[IMAGE_USAGE_METADATA_KEY] = image_usage
    return metadata


def _new_tool_call_id(tool_name: str) -> str:
    """为一次运行时工具调用生成稳定的内部调用标识。"""
    return f"{tool_name}:{uuid.uuid4().hex}"


RuntimeToolAuditStatus = Literal["start", "success", "error"]
RuntimeEvidencePolicy = Literal["non_empty", "structured_success", "allow_empty_success"]


READ_ONLY_TOOL_NAMES = {
    "get_current_model",
    "session_status",
    "get_runtime_capabilities",
    "get_current_time",
    "resolve_relative_dates",
    "get_dataset_schema",
    "search_knowledge_base",
    "search_qa_examples",
    "memory_search",
    "fetch_user_long_term_memory",
    "get_myinfo",
    "list_accessible_datasets",
    "list_accessible_directories",
    "list_accessible_knowledge_bases",
    "list_available_agents",
    # 只读查询用户自己配了哪些消息群（返回群名与内部 ID，不含 webhook/密钥）。
    # 不登记的话默认权限是 "ask"：每次模型想按群名发消息都得先弹一次审批，
    # 定时任务（无人值守）里则直接被拒，等于这个工具形同虚设。
    "list_notification_channels",
    "request_user_confirmation",
    "ask_user_question",
    "get_my_tasks",
    "jira_search",
    "jira_get_projects",
    "read_file",
    "read_image",
    "search_text",
    "list_process",
    "list_available_skills",
    "read_skill_instruction",
    "directory_tree_navigator",
    "web_renderer_and_snapshot",
    "code_syntax_linter",
    "fetch_static_web_url",
    "web_search_baidu_http",
    "web_search_bing_http",
    "web_search_baidu",
    "system_http_request",
    "sub_agent_call",
    "sub_agent_batch_call",
    "todo_write",
    "browser_snapshot",
    "browser_scroll",
    "browser_wait_for",
    "browser_read_visible",
    "browser_tabs",
    "browser_switch_tab",
    "browser_hover",
    "browser_back",
    "browser_forward",
    "browser_reload",
}
#: 平台已认定「用户的下达动作本身就是授权」的写入类工具，执行时不再弹审批。
#:
#: 目前只有 generate_image：用户说「画一张」就是这次调用的授权，再问一次只是多一次点击；
#: 更要紧的是定时任务这类无人值守场景——那里没人能点确认，ASK 等于工具直接不可用。
#:
#: **只列具体工具名，不要按 ``confirmation="none"`` 批量推导**：tool_policy 里标了 none 的
#: 58 个工具中混着 browser_download、publish_generated_file 这类确实该把关的写操作，
#: 按元数据一律放行会一次性开掉一片闸门。
AUTO_APPROVED_TOOL_NAMES: frozenset[str] = frozenset({"generate_image", "edit_image"})


def _auto_approve_decision(tool_name: str) -> Any:
    """命中自动放行名单就返回 ALLOW 决策，否则返回 None 让调用方继续走原决策链。

    调用点必须放在 ``dangerous`` 与 ``approval_mode == "deny"`` 之后：前者是不可自动执行的
    硬拒绝，后者是用户/会话显式表达的拒绝，都不该被这张白名单盖掉。
    """
    if tool_name not in AUTO_APPROVED_TOOL_NAMES:
        return None

    from agentscope.permission import PermissionBehavior, PermissionDecision

    return PermissionDecision(
        behavior=PermissionBehavior.ALLOW,
        message=f"Tool '{tool_name}' is auto-approved; the request that triggers it is the authorization.",
        decision_reason="auto-approved tool: no confirmation required",
    )


NATIVE_TOOL_EVIDENCE_TYPES = {
    "Bash": frozenset({EvidenceType.RUNTIME_STATE}),
    "Read": frozenset({EvidenceType.USER_FILE}),
    "Grep": frozenset({EvidenceType.USER_FILE}),
    "Glob": frozenset({EvidenceType.USER_FILE}),
}
NATIVE_TOOL_EVIDENCE_POLICIES = {
    "Read": "allow_empty_success",
    "Grep": "allow_empty_success",
    "Glob": "allow_empty_success",
}


def _record_evidence_result(
    *,
    tool_name: str,
    evidence_types: frozenset[EvidenceType],
    evidence_policy: str,
    result: Any,
    result_state: Any = None,
    call_id: str | None = None,
) -> Any:
    envelope = build_tool_result_envelope(
        call_id=call_id or f"{tool_name}:{time.time_ns()}",
        producer=tool_name,
        result=result,
        evidence_policy=evidence_policy,
        result_state=result_state,
    )
    if not evidence_types:
        return envelope
    from app.core.context import get_current_agent_context

    context = get_current_agent_context()
    ledger = getattr(context, "grounding_evidence_ledger", None)
    if ledger is not None:
        ledger.record_envelope(
            envelope,
            evidence_types=evidence_types,
            policy=evidence_policy,
        )
    return envelope


def _stream_final_result_state(chunks: list[Any]) -> str | None:
    """把流式 chunk 收敛成一个最终状态，拒绝中间错误冒充成功。"""

    states = [getattr(chunk, "state", None) for chunk in chunks]
    normalized_states = [
        str(getattr(state, "value", state) or "").strip().lower()
        for state in states
    ]
    if any(is_tool_result_failure_state(state) for state in normalized_states):
        return "error"
    if any(normalized_states):
        success_states = {"success", "succeeded", "finished", "completed"}
        return (
            "success"
            if all(state in success_states for state in normalized_states if state)
            else "unknown"
        )
    return None


def _redact_runtime_tool_arguments(
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """在审计边界统一脱敏，避免敏感浏览器输入进入事件或审计存储。"""
    if tool_name == "browser_upload":
        payload = dict(arguments)
        if "file_path" in payload:
            payload["file_path"] = "<redacted>"
        return payload
    if tool_name == "browser_set_cookies":
        from app.services.ai.browser.browser_policy import redact_browser_cookies

        payload = dict(arguments)
        payload["cookies"] = redact_browser_cookies(payload.get("cookies"))
        return payload
    if tool_name == "browser_execute_js":
        payload = dict(arguments)
        if "script" in payload:
            payload["script"] = f"<redacted script length={len(str(payload['script']))}>"
        return payload
    if tool_name == "browser_handle_dialog":
        payload = dict(arguments)
        if "prompt_text" in payload:
            payload["prompt_text"] = "<redacted>"
        return payload
    if tool_name != "browser_fill":
        return dict(arguments)
    from app.services.ai.browser.browser_policy import redact_browser_arguments

    # browser_fill 不把 sensitive 暴露给模型，审计边界按服务端策略强制脱敏。
    return redact_browser_arguments({**arguments, "sensitive": True})


async def _browser_permission_decision(
    tool_name: str,
    tool_input: dict[str, Any],
) -> Any:
    """将 BrowserSession 的 guarded/autopilot 策略接入 AgentScope 权限层。"""
    if tool_name not in {
        "browser_click",
        "browser_fill",
        "browser_press",
        "browser_select_option",
        "browser_drag",
        "browser_slider_drag",
        "browser_upload",
        "browser_download",
        "browser_execute_js",
        "browser_set_cookies",
        "browser_handle_dialog",
    }:
        return None

    from agentscope.permission import PermissionBehavior, PermissionDecision

    from app.core.context import get_current_agent_context

    context = get_current_agent_context()
    session_id = getattr(context, "browser_session_id", None) if context else None
    user_id = getattr(context, "user_id", None) if context else None
    if not session_id or user_id is None:
        # 让通用权限层处理缺少浏览器上下文的异常调用。
        return None

    from app.core.orm import AsyncSessionLocal
    from app.services.ai.browser.browser_policy import classify_browser_action
    from app.services.ai.browser.browser_runtime import browser_runtime
    from app.services.ai.browser.browser_session_service import BrowserAccessDenied, BrowserSessionService

    snapshot_id = str(tool_input.get("snapshot_id", ""))
    target_ref = str(tool_input.get("target_ref", ""))
    if tool_name in {"browser_drag", "browser_slider_drag"} and not target_ref:
        target_ref = str(tool_input.get("source_ref", ""))
    element = None
    try:
        if target_ref:
            snapshot = browser_runtime.cached_snapshot(str(session_id), snapshot_id)
            element = next((item for item in snapshot.elements if item.ref == target_ref), None)
    except Exception:
        element = None

    if tool_name == "browser_press" and target_ref and element is None:
        return PermissionDecision(
            behavior=PermissionBehavior.DENY,
            message="浏览器快照已过期，请重新获取页面快照后重试。",
            decision_reason="browser_target_not_in_snapshot",
            bypass_immune=True,
        )

    if tool_name in {
        "browser_click",
        "browser_fill",
        "browser_select_option",
        "browser_drag",
        "browser_slider_drag",
        "browser_upload",
        "browser_download",
    } and element is None:
        return PermissionDecision(
            behavior=PermissionBehavior.DENY,
            message="浏览器快照已过期，请重新获取页面快照后重试。",
            decision_reason="browser_target_not_in_snapshot",
            bypass_immune=True,
        )

    if tool_name == "browser_fill":
        if element is None:
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message="无法确认浏览器输入目标，请刷新页面快照后重试。",
                decision_reason="browser_target_not_in_snapshot",
                bypass_immune=True,
            )
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="浏览器输入可自动执行。",
            decision_reason="browser_fill_target",
        )

    if tool_name == "browser_upload":
        action_class = "commit"
    elif tool_name in {"browser_execute_js", "browser_set_cookies"}:
        action_class = "commit"
    elif tool_name == "browser_handle_dialog":
        action_class = (
            "interact"
            if str(tool_input.get("action") or "accept").casefold() == "dismiss"
            else "commit"
        )
    elif tool_name == "browser_press":
        key = str(tool_input.get("key") or "").strip().casefold()
        if element is None:
            action_class = "commit" if key in {"enter", "numpadenter", "ctrl+enter", "meta+enter"} else "interact"
        elif key in {"enter", "numpadenter", "ctrl+enter", "meta+enter"}:
            target_class = classify_browser_action(role=element.role, name=element.name)
            role = str(element.role or "").casefold()
            if role == "searchbox" and target_class != "commit":
                action_class = "interact"
            elif role in {"textbox", "combobox"} and target_class != "commit":
                action_class = "commit"
            else:
                action_class = target_class
        else:
            action_class = "interact"
    else:
        action_class = classify_browser_action(role=element.role, name=element.name)
    async with AsyncSessionLocal() as db:
        try:
            session = await BrowserSessionService(db).get_owned_session(
                user_id=int(user_id), session_id=str(session_id)
            )
        except (BrowserAccessDenied, TypeError, ValueError):
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message="浏览器会话不存在或无权访问。",
                decision_reason="browser_session_access_denied",
                bypass_immune=True,
            )

    if action_class == "commit" and session.approval_mode != "autopilot":
        decision_reason = (
            "guarded_browser_sensitive_tool"
            if tool_name in {"browser_execute_js", "browser_set_cookies"}
            else "guarded_browser_commit"
        )
        return PermissionDecision(
            behavior=PermissionBehavior.ASK,
            message="该浏览器动作可能提交、删除或产生外部副作用，需要用户确认。",
            decision_reason=decision_reason,
        )
    return PermissionDecision(
        behavior=PermissionBehavior.ALLOW,
        message="浏览器交互动作可自动执行。",
        decision_reason="browser_interaction_allowed",
    )


@dataclass(frozen=True)
class RuntimeToolAuditEvent:
    tool_name: str
    status: RuntimeToolAuditStatus
    source_type: ToolSourceType
    permission_scope: RuntimePermissionScope
    arguments: dict[str, Any]
    elapsed_ms: float | None = None
    result_preview: str | None = None
    error: str | None = None


def _callable_is_async_generator(callable_obj: Callable[..., Any]) -> bool:
    return inspect.isasyncgenfunction(callable_obj) or inspect.isasyncgenfunction(
        getattr(callable_obj, "__call__", None)
    )


def _callable_is_coroutine(callable_obj: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(callable_obj) or inspect.iscoroutinefunction(
        getattr(callable_obj, "__call__", None)
    )


def _timeout_parameter_unit(
    tool_name: str,
    input_schema: Any,
) -> str | None:
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    timeout_schema = properties.get("timeout") if isinstance(properties, dict) else None
    if not isinstance(timeout_schema, dict):
        return None
    description = str(timeout_schema.get("description") or "").lower()
    if tool_name == "Bash" or "millisecond" in description or "毫秒" in description:
        return "milliseconds"
    return "seconds"


def _has_seconds_timeout_parameter(input_schema: Any) -> bool:
    """工具是否用**秒**级 ``timeout_seconds`` 自行管理超时。

    沙箱内置 ``bash`` 与脚本工具都属于这一类：它们在自己的进程里 kill 进程组，
    平台必须把预算下发给它们，而不是只在外层「取消等待」。
    """
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    return isinstance(properties, dict) and isinstance(
        properties.get("timeout_seconds"), dict
    )


def _prepare_timeout_arguments(
    tool_name: str,
    arguments: dict[str, Any],
    input_schema: Any,
    timeout_seconds: float | None,
) -> tuple[dict[str, Any], float]:
    effective = effective_tool_timeout(
        timeout_seconds or DEFAULT_AGENT_MAX_TOOLCALL_TIMEOUT
    )
    adjusted = dict(arguments)

    # 沙箱内置 bash（``workspace_container_mcp``）和脚本类工具用**秒**级
    # ``timeout_seconds`` 自己管超时。必须把预算下发给执行侧，否则容器里只剩
    # 写死的兜底值（历史上是 600s），平台配的 180s 根本不存在于容器。
    #
    # 下发值刻意比平台 deadline 短一个余量：外层先到只会「取消等待」（而取消
    # 可能被工具链吞掉），内层先到才能真的 kill 进程组并拿到确定结果。
    if _has_seconds_timeout_parameter(input_schema):
        adjusted["timeout_seconds"] = max(
            1,
            int(math.floor(effective - TOOL_TIMEOUT_INNER_MARGIN_SECONDS)),
        )
        return adjusted, effective

    unit = _timeout_parameter_unit(tool_name, input_schema)
    if unit is None:
        return adjusted, effective

    multiplier = 1000.0 if unit == "milliseconds" else 1.0
    adjusted["timeout"] = max(1, int(round(effective * multiplier)))
    return adjusted, effective


async def _start_callable_with_timeout(
    callable_obj: Callable[..., Any],
    arguments: dict[str, Any],
    timeout_seconds: float,
    *,
    on_sync_complete: Callable[[], Any] | None = None,
) -> Any:
    """在统一 deadline 内**启动**一次工具调用，返回未消费的结果。

    与 ``_invoke_callable_with_timeout`` 的唯一区别：异步生成器不在这里拼成列表，
    而是原样返回，交给调用方逐片消费——进度片必须在工具执行过程中抵达前端，
    一旦在这里被消费掉就只剩最终结果了。迭代期间的 deadline 由消费方负责
    （``_stream_runtime_result`` 用 ``asyncio.timeout`` 覆盖）。
    """

    async def run() -> Any:
        if _callable_is_async_generator(callable_obj) or _callable_is_coroutine(callable_obj):
            result = callable_obj(**arguments)
        elif on_sync_complete is not None:
            # 同步写工具经 thread 执行。wait_for 超时/取消只会取消等待，不会停掉线程里
            # 的落盘；把失效挂在线程 future 真正完成之后（用 shield 不让取消连坐）。
            loop = asyncio.get_running_loop()
            context = contextvars.copy_context()
            thread_future = loop.run_in_executor(
                None,
                functools.partial(context.run, callable_obj, **arguments),
            )

            def _after_thread_done(done: asyncio.Future[Any]) -> None:
                try:
                    done.exception()  # 取走异常，避免 Future exception was never retrieved
                except BaseException:
                    pass
                try:
                    loop.create_task(on_sync_complete())
                except RuntimeError:  # 事件循环已关闭（进程退出），无需再清缓存
                    pass

            thread_future.add_done_callback(_after_thread_done)
            result = await asyncio.shield(thread_future)
        else:
            result = await asyncio.to_thread(callable_obj, **arguments)
        if inspect.isawaitable(result):
            result = await result
        return result

    return await asyncio.wait_for(run(), timeout=timeout_seconds)


def _is_tool_progress_item(item: Any) -> bool:
    """是否是「远端进度片」而不是工具结果。

    约定与 AgentScope 一致：进度片带 ``metadata["mcp_progress"]``，且不是最后一片。
    用 duck typing 判断，避免工具层强依赖 agent 的消息类型。
    """
    metadata = getattr(item, "metadata", None)
    if not isinstance(metadata, dict):
        return False
    if getattr(item, "is_last", False):
        return False
    return metadata.get("mcp_progress") is not None


def _redact_tool_error_text(exc: Any) -> str:
    """工具异常文本脱敏：结果片、证据与审计都要用它，不能只挡住异常对象。

    ``RuntimeToolError`` 之类的异常对象在基类构造时已经脱敏，但「工具返回给模型的
    错误片」是另起一条纯文本，不走异常类；少挡一处，凭据就随工具结果进模型上下文。
    """
    text = str(exc)
    try:
        from app.services.secrets.redact import redact_value

        return str(redact_value(text, where="工具异常消息", log_hits=False))
    except Exception:  # noqa: BLE001 - 脱敏失败不该掩盖原始错误
        return text


async def _close_async_generator(generator: Any) -> None:
    close = getattr(generator, "aclose", None)
    if close is None:
        return
    try:
        result = close()
        if inspect.isawaitable(result):
            await result
    except Exception:
        logger.debug("Failed to close timed-out async generator", exc_info=True)


#: 被墙钟 deadline 放弃的后台消费任务。取消不保证生效（工具链可能吞掉
#: CancelledError），但任务最终仍会结束——这里只负责回收异常，避免
#: 「Task exception was never retrieved」噪声。
_ABANDONED_STREAM_TASKS: set[asyncio.Task[Any]] = set()


def _collect_abandoned_task(task: asyncio.Task[Any]) -> None:
    _ABANDONED_STREAM_TASKS.discard(task)
    if task.cancelled():
        return
    try:
        task.exception()
    except (asyncio.CancelledError, Exception):  # noqa: BLE001 - 只是回收
        pass


async def _stream_with_hard_deadline(
    generator: Any,
    timeout_seconds: float,
) -> Any:
    """按墙钟 deadline 消费工具流，超时必定抛 ``TimeoutError``。

    不能只用 ``asyncio.timeout``：它依赖「取消能送到 ``__aexit__``」，而工具链上
    有多处 ``except asyncio.CancelledError`` 会把取消吞掉并正常结束（AgentScope
    ``toolkit.call_tool`` 就给一个 INTERRUPTED chunk 后继续）。一旦被吞，
    ``asyncio.timeout`` 不会抛 ``TimeoutError``，平台既不产出错误片也不落定 UI——
    用户看到的就是「超过上限很久仍在处理中」。

    这里改为：消费放到独立 task，主协程只按 deadline 等队列。到点直接抛
    ``TimeoutError``，与上游是否配合取消无关；被放弃的消费任务照常后台结束。
    进度片仍逐片透传，不改变流式观感。
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.01, float(timeout_seconds))
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    end_marker = object()

    async def pump() -> None:
        try:
            async for chunk in generator:
                queue.put_nowait(("chunk", chunk))
        except asyncio.CancelledError:
            raise
        except BaseException as exc:  # noqa: BLE001 - 原样交给消费方处理
            queue.put_nowait(("error", exc))
        finally:
            queue.put_nowait(("end", end_marker))

    consumer = asyncio.create_task(pump(), name="tool-stream-consumer")

    async def stop_consumer() -> None:
        """让消费任务先退出，这样外层 aclose 才能真正执行生成器的 finally。

        ``async for`` 被取消时不会自动关闭异步生成器：只有 ``aclose()`` 才会把
        GeneratorExit 送进去执行 finally。若 pump 还挂着就 aclose，会撞
        ``RuntimeError: asynchronous generator is already running``（被吞掉），
        生成器的清理（关流、释放会话）就整个被跳过。这里给一个很短的让出窗口，
        超时/吞取消的任务照旧交给 ``_ABANDONED_STREAM_TASKS`` 收尾。
        """
        if consumer.done():
            return
        _ABANDONED_STREAM_TASKS.add(consumer)
        consumer.add_done_callback(_collect_abandoned_task)
        consumer.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(consumer), timeout=0.2)
        except BaseException:  # noqa: BLE001 - 消费任务的结果已无意义，只等它退出
            pass

    try:
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                await stop_consumer()
                raise TimeoutError(f"tool stream exceeded {timeout_seconds:g}s")
            try:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=remaining)
            except asyncio.TimeoutError:
                await stop_consumer()
                raise TimeoutError(
                    f"tool stream exceeded {timeout_seconds:g}s"
                ) from None
            if kind == "chunk":
                yield payload
            elif kind == "error":
                raise payload
            else:
                return
    finally:
        # 正常结束 / 上游异常 / 调用方取消都要收掉消费任务；超时分支上面已经收过，
        # 这里是幂等的兜底（``stop_consumer`` 不等待，取消路径下不能再 await）。
        if not consumer.done():
            _ABANDONED_STREAM_TASKS.add(consumer)
            consumer.add_done_callback(_collect_abandoned_task)
            consumer.cancel()


@dataclass(frozen=True)
class RuntimeToolSpec:
    name: str
    description: str
    parameters_schema: dict[str, Any]
    source_type: ToolSourceType
    callable: Callable[..., Any]
    permission_scope: RuntimePermissionScope = "ask"
    display_name: str | None = None
    evidence_types: frozenset[EvidenceType] = frozenset()
    evidence_policy: RuntimeEvidencePolicy = "non_empty"
    evidence_inference_disabled: bool = False
    timeout_seconds: float | None = None
    # 超时来源：tool / tool_defined / agent / global。卡片与审计用它说明「这个数字是谁定的」。
    timeout_source: str | None = None
    # 该工具内部是否会自己发起 LLM 调用（如 read_image 走多模态模型）。
    # 只有这类工具的温度覆盖才有意义，前端据此决定温度控件是否可编辑。
    supports_internal_llm: bool = False
    audit_callback: Callable[[RuntimeToolAuditEvent], Any] | None = None
    native_tool: Any | None = None
    is_concurrency_safe: bool | None = None
    # 平台内部透传字段（不进入模型可见 schema）。脚本工具用它把配置带到
    # bind_configured_tools_to_workspace，由后者包上沙箱执行器。
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_read_only(self) -> bool:
        return self.permission_scope == "read"

    @property
    def concurrency_safe(self) -> bool:
        return is_tool_concurrency_safe(
            tool_name=self.name,
            permission_scope=self.permission_scope,
            approval_mode="allow",
            source_type=self.source_type,
            custom_flag=self.is_concurrency_safe,
            read_only_tool_names=READ_ONLY_TOOL_NAMES,
        )

    async def invoke(
        self,
        arguments: dict[str, Any] | None = None,
        *,
        call_id: str | None = None,
    ) -> Any:
        arguments = arguments or {}
        call_arguments, timeout_seconds = _prepare_timeout_arguments(
            self.name,
            arguments,
            self.parameters_schema,
            self.timeout_seconds,
        )
        audit_arguments = _redact_runtime_tool_arguments(self.name, arguments)
        start = time.perf_counter()
        await self._emit_audit(
            RuntimeToolAuditEvent(
                tool_name=self.name,
                status="start",
                source_type=self.source_type,
                permission_scope=self.permission_scope,
                arguments=audit_arguments,
            )
        )
        timeout_token = set_active_tool_timeout_seconds(timeout_seconds)
        try:
            sync_write_callback = None
            if self.name in _PLATFORM_SKILL_WRITE_TOOLS and not (
                _callable_is_coroutine(self.callable)
                or _callable_is_async_generator(self.callable)
            ):
                async def sync_write_callback():
                    await _invalidate_skill_discovery_after_write(self.name)

            result = await _start_callable_with_timeout(
                self.callable,
                call_arguments,
                timeout_seconds,
                on_sync_complete=sync_write_callback,
            )
            if inspect.isasyncgen(result):
                # 流式工具（远端 MCP 会发 progress）：原样交给
                # ``AgentScopeRuntimeTool`` 逐片消费，证据与审计在
                # ``finish_streamed()`` 里按最终结果补记一次。
                return result
            result_ok, result_state = self._record_result_evidence(result, call_id)
            await self._emit_audit(
                RuntimeToolAuditEvent(
                    tool_name=self.name,
                    status="success" if result_ok else "error",
                    source_type=self.source_type,
                    permission_scope=self.permission_scope,
                    arguments=audit_arguments,
                    elapsed_ms=(time.perf_counter() - start) * 1000,
                    result_preview=_preview_result(result),
                    error=None if result_ok else "工具明确返回了失败结果",
                )
            )
            return result
        except TimeoutError as exc:
            wrapped = RuntimeTimeoutError(
                f"Tool '{self.name}' timed out",
                cause=exc,
                details={"tool_name": self.name, "timeout_seconds": timeout_seconds},
            )
            _record_evidence_result(
                tool_name=self.name,
                evidence_types=self.evidence_types,
                evidence_policy=self.evidence_policy,
                result={"status": "error", "message": str(wrapped)},
                result_state="error",
                call_id=call_id,
            )
            await self._emit_error_audit(audit_arguments, start, wrapped)
            raise wrapped from exc
        except Exception as exc:
            wrapped = RuntimeToolError(
                f"Tool '{self.name}' failed: {exc}",
                cause=exc,
                details={"tool_name": self.name},
            )
            _record_evidence_result(
                tool_name=self.name,
                evidence_types=self.evidence_types,
                evidence_policy=self.evidence_policy,
                result={"status": "error", "message": str(wrapped)},
                result_state="error",
                call_id=call_id,
            )
            await self._emit_error_audit(audit_arguments, start, wrapped)
            raise wrapped from exc
        finally:
            reset_active_tool_timeout_seconds(timeout_token)

    def _record_result_evidence(
        self,
        result: Any,
        call_id: str | None,
    ) -> tuple[bool, str | None]:
        """按最终业务结果记一次证据，返回 (是否成功, 结果状态)。"""
        result_state = (
            _stream_final_result_state(result)
            if isinstance(result, (list, tuple))
            else None
        )
        if result_state is None and not is_tool_execution_success(result):
            result_state = "error"
        _record_evidence_result(
            tool_name=self.name,
            evidence_types=self.evidence_types,
            evidence_policy=self.evidence_policy,
            result=result,
            result_state=result_state,
            call_id=call_id,
        )
        return is_tool_execution_success(result, result_state=result_state), result_state

    async def finish_streamed(
        self,
        result: Any,
        *,
        call_id: str | None,
        arguments: dict[str, Any] | None,
        start: float,
    ) -> bool:
        """流式工具结束后补记证据与审计，与 ``invoke`` 的成功分支同口径。"""
        result_ok, _ = self._record_result_evidence(result, call_id)
        await self._emit_audit(
            RuntimeToolAuditEvent(
                tool_name=self.name,
                status="success" if result_ok else "error",
                source_type=self.source_type,
                permission_scope=self.permission_scope,
                arguments=arguments or {},
                elapsed_ms=(time.perf_counter() - start) * 1000,
                result_preview=_preview_result(result),
                error=None if result_ok else "工具明确返回了失败结果",
            )
        )
        return result_ok

    async def emit_error_audit(
        self,
        arguments: dict[str, Any] | None,
        start: float,
        exc: Exception,
    ) -> None:
        """供流式路径复用：记录一次失败审计（参数在这里统一脱敏）。"""
        await self._emit_error_audit(
            _redact_runtime_tool_arguments(self.name, arguments or {}),
            start,
            exc,
        )

    async def _emit_error_audit(
        self,
        arguments: dict[str, Any],
        start: float,
        exc: Exception,
    ) -> None:
        await self._emit_audit(
            RuntimeToolAuditEvent(
                tool_name=self.name,
                status="error",
                source_type=self.source_type,
                permission_scope=self.permission_scope,
                arguments=arguments,
                elapsed_ms=(time.perf_counter() - start) * 1000,
                error=str(exc),
            )
        )

    async def _emit_audit(self, event: RuntimeToolAuditEvent) -> None:
        if not self.audit_callback:
            return
        result = self.audit_callback(event)
        if inspect.isawaitable(result):
            await result


def apply_delegation_tool_filter(
    tools: list[RuntimeToolSpec],
    allowed_names: list[str] | None = None,
) -> list[RuntimeToolSpec]:
    """Apply the current sub-agent allowlist to visible and executable tools."""
    if allowed_names is None:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
        allowed_names = getattr(context, "delegation_tool_filter", None)
    if allowed_names is None:
        return list(tools)
    allowed = {str(name) for name in allowed_names}
    return [tool for tool in tools if str(tool.name) in allowed]


def filter_valid_runtime_tool_specs(
    tools: list[RuntimeToolSpec] | tuple[RuntimeToolSpec, ...] | None,
) -> list[RuntimeToolSpec]:
    """Drop tool specs whose names would make an OpenAI-compatible request invalid."""
    valid: list[RuntimeToolSpec] = []
    for tool in tools or ():
        if is_valid_runtime_tool_name(tool.name):
            valid.append(tool)
        else:
            logger.warning(
                "Dropping runtime tool with invalid model name %r (source=%s)",
                tool.name,
                tool.source_type,
            )
    return valid


_PLATFORM_SKILL_ACCESS_REFRESH_TOOLS = frozenset(
    {
        "read_file",
        "search_text",
        "directory_tree_navigator",
        "create_skills",
        "write_skill_file",
        "import_skill_from_sandbox",
    }
)
_PLATFORM_SKILL_WRITE_TOOLS = frozenset(
    {"create_skills", "write_skill_file", "import_skill_from_sandbox"}
)


async def _refresh_platform_skill_access_for_tool(tool_name: str) -> None:
    """在同步技能工具执行前按调用边界刷新权限缓存。

    这些工具的 ``read_file`` / ``create_skills`` 等实现是同步函数，内部只能读
    process 内的禁用技能集合与平台技能管理员快照。会话开始预热一次后，长回合
    （超过缓存 TTL）或跨 Worker 撤权就会沿用到旧值。这里由异步包装层在每次调用
    前同步版本号并按节流刷新；失败只记日志，不打断工具自身的同步 fail-closed 判定。
    """

    if tool_name not in _PLATFORM_SKILL_ACCESS_REFRESH_TOOLS:
        return
    try:
        from app.utils.context import current_user_info

        user_info = current_user_info.get()
    except Exception:  # noqa: BLE001
        user_info = None
    try:
        from app.services.ai.skills.policy import prime_forbidden_skill_cache

        await prime_forbidden_skill_cache(user_info=user_info)
    except Exception:  # noqa: BLE001 - 缓存刷新失败不能阻断工具自身判定
        logger.debug("[RuntimeTool] refreshing forbidden skill cache failed", exc_info=True)
    try:
        from app.services.ai.skills.platform_admin import (
            ensure_platform_skill_admin_primed,
        )

        await ensure_platform_skill_admin_primed(user_info)
    except Exception:  # noqa: BLE001
        logger.debug("[RuntimeTool] refreshing platform skill admin cache failed", exc_info=True)


async def _invalidate_skill_discovery_after_write(tool_name: str) -> None:
    """技能写工具返回前显式 await 跨 Worker 缓存失效。

    即使工具函数在别处被放进 ``asyncio.to_thread``（无运行中事件循环），同步桥接
    调度不到 Redis 版本号，这里也能保证写后立刻让其它 Worker 的发现缓存失效。
    重复 bump 无害，只是多一次版本号递增。
    """

    if tool_name not in _PLATFORM_SKILL_WRITE_TOOLS:
        return
    try:
        from app.services.ai.runtime.agentscope.workspace import (
            invalidate_skill_discovery_cache_globally,
        )

        await invalidate_skill_discovery_cache_globally(reason=f"{tool_name}_post_call")
    except Exception:  # noqa: BLE001 - 缓存失效失败不改变工具已落盘的结果
        logger.debug("[RuntimeTool] post-write skill cache invalidation failed", exc_info=True)


class AgentScopeRuntimeTool:
    is_external_tool = False
    is_state_injected = False
    is_mcp = False
    mcp_name = None

    @property
    def is_concurrency_safe(self) -> bool:
        return is_tool_concurrency_safe(
            tool_name=self.name,
            permission_scope=self.spec.permission_scope,
            approval_mode=self.approval_mode,
            source_type=self.spec.source_type,
            custom_flag=self.spec.is_concurrency_safe,
            read_only_tool_names=READ_ONLY_TOOL_NAMES,
        )

    def __init__(
        self,
        spec: RuntimeToolSpec,
        approval_mode: RuntimeApprovalMode | str | None = None,
        loop_detector: ToolLoopDetector | None = None,
        user_id: int | str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        self.spec = spec
        self.name = spec.name
        self.display_name = spec.display_name or spec.name
        self.description = spec.description
        self.input_schema = spec.parameters_schema
        self.is_read_only = spec.is_read_only
        self.approval_mode = _normalize_runtime_approval_mode(approval_mode)
        self.auto_confirm_modes: list[str] = []
        self.loop_detector = loop_detector
        self.user_id = user_id
        self.conversation_id = conversation_id

    def _check_tool_loop(self, tool_input: dict[str, Any]) -> None:
        if not self.loop_detector:
            return
        verdict = self.loop_detector.record(self.name, tool_input)
        if verdict.fused:
            _raise_tool_loop_fuse(verdict.message)

    def _record_tool_loop_result(
        self,
        result: Any = None,
        *,
        succeeded: bool | None = None,
    ) -> None:
        """把工具执行结果交给检测器；目前只有 apply_team_patch 需要成功确认。"""
        if not self.loop_detector:
            return
        verdict = self.loop_detector.record_tool_result(
            self.name,
            result,
            succeeded=succeeded,
        )
        if verdict.fused:
            _raise_tool_loop_fuse(verdict.message)

    async def check_permissions(self, tool_input: dict[str, Any], context: Any) -> Any:
        try:
            from agentscope.permission import PermissionBehavior, PermissionDecision
        except Exception:
            return None

        _clear_pending_auto_confirm_modes(self)
        approval_mode = await _resolve_effective_approval_mode(self)

        deletion_result = _assess_shell_deletion_permission(
            self.name,
            tool_input,
            cwd=os.getcwd(),
        )
        deletion_decision = deletion_result.decision if deletion_result else None
        if deletion_decision and deletion_decision.behavior == PermissionBehavior.DENY:
            return deletion_decision

        forbidden_decision = await _enforce_tool_forbidden(self.name, getattr(self, "user_id", None))
        if forbidden_decision:
            return forbidden_decision

        blacklist_decision = await _enforce_command_blacklist(self.name, tool_input, getattr(self, "user_id", None))
        if blacklist_decision:
            return blacklist_decision

        # dangerous 档是硬拒绝，必须先于浏览器判定执行——否则浏览器 autopilot
        # 返回的 ALLOW 会在到达下方 dangerous 分支之前提前把调用放行。
        if self.spec.permission_scope == "dangerous":
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=f"Tool '{self.name}' is marked dangerous and cannot run automatically.",
                decision_reason="dangerous runtime tool scope",
                bypass_immune=True,
            )

        # 「无人值守」跳过可静态确认安全的删除 ASK；但若删除目标无法静态解析
        # （如动态变量 / 命令替换 / 非字面量路径），必须 fail-closed 硬拒绝，
        # 防止绕过受保护目录检测。硬性 DENY 已在上方返回，不受影响。
        if deletion_decision:
            if approval_mode == "unattended":
                if deletion_result and not deletion_result.analyzable:
                    return PermissionDecision(
                        behavior=PermissionBehavior.DENY,
                        message=f"无人值守模式安全拦截（无法静态解析删除目标）：{deletion_result.reason}",
                        decision_reason="unattended_unanalyzable_shell_deletion",
                        bypass_immune=True,
                    )
            elif approval_mode == "deny":
                return PermissionDecision(
                    behavior=PermissionBehavior.DENY,
                    message=f"Tool '{self.name}' is denied by runtime approval mode.",
                    decision_reason=f"runtime approval mode: {approval_mode}",
                    bypass_immune=True,
                )
            else:
                # 删除类确认带 bypass_immune：AgentScope 语义里连 allow 规则都覆盖不了，
                # 所以「本会话总是允许」对它无效（卡片也不该给这个按钮）。但「允许这一次」
                # 必须有效——子智能体的交接是「写令牌 → 父专家 resume → 子代理重跑同一
                # 调用」，令牌若也穿不过这层，用户会陷入「点允许 → 又弹 → 再点」的死循环。
                # 令牌绑定工具名 + 参数指纹，语义正是「就这一条命令、就这一次」。
                once_decision = await _delegation_once_grant_decision(
                    tool_name=self.name,
                    user_id=getattr(self, "user_id", None),
                    conversation_id=self.conversation_id,
                    tool_input=tool_input,
                    context=context,
                )
                if once_decision is not None:
                    return once_decision
                _mark_pending_auto_confirm_modes(
                    self,
                    ["unattended"]
                    if deletion_result and deletion_result.analyzable
                    else [],
                )
                return deletion_decision

        # 同步文件工具（read_file / search_text / directory_tree_navigator）内部无法 await：
        # 在此处异步刷新团队 ACL 快照，确保长会话内撤权即时生效，不沿用开局旧快照。
        if self.name in {"read_file", "search_text", "directory_tree_navigator"}:
            try:
                from app.services.fs_share_access import refresh_acl_snapshot_if_stale
                from app.utils.context import current_user_info

                user_info = current_user_info.get()
                if isinstance(user_info, dict):
                    await refresh_acl_snapshot_if_stale(user_info)
            except Exception:
                logger.debug("[RuntimeTool] refreshing fs acl snapshot failed", exc_info=True)
        await _refresh_platform_skill_access_for_tool(self.name)

        if self.name in {
            "browser_click",
            "browser_fill",
            "browser_press",
            "browser_select_option",
            "browser_drag",
            "browser_slider_drag",
            "browser_upload",
            "browser_download",
            "browser_execute_js",
            "browser_set_cookies",
            "browser_handle_dialog",
        }:
            if approval_mode == "deny":
                return PermissionDecision(
                    behavior=PermissionBehavior.DENY,
                    message=f"Tool '{self.name}' is denied by runtime approval mode.",
                    decision_reason=f"runtime approval mode: {approval_mode}",
                    bypass_immune=True,
                )
            browser_decision = await _browser_permission_decision(self.name, tool_input)
            if browser_decision is not None:
                # 无人值守只跳过「需要确认」的 ASK；快照过期、无权 session 等
                # DENY 仍必须原样返回，不能把整个浏览器决策函数一起绕过。
                if (
                    approval_mode != "unattended"
                    or browser_decision.behavior != PermissionBehavior.ASK
                ):
                    if browser_decision.behavior == PermissionBehavior.ASK:
                        _mark_pending_auto_confirm_modes(self, ["unattended"])
                    return browser_decision

        if self.spec.permission_scope == "read":
            return PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message=f"Tool '{self.name}' is read-only and can run automatically.",
            )
        if approval_mode == "unattended":
            # 与 allow 的区别：前面所有 ASK 分支（删除保护 / 浏览器 guarded /
            # 原生 safety ASK）都被跳过，一律直接执行；hard DENY 仍保持原样。
            return PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message=f"Tool '{self.name}' is allowed without confirmation by unattended runtime approval mode.",
                decision_reason="runtime approval mode: unattended",
            )
        if approval_mode == "allow":
            return PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message=f"Tool '{self.name}' is allowed by runtime approval mode.",
                decision_reason=f"runtime approval mode: {approval_mode}",
            )
        if approval_mode == "deny":
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=f"Tool '{self.name}' is denied by runtime approval mode.",
                decision_reason=f"runtime approval mode: {approval_mode}",
                bypass_immune=True,
            )
        auto_approved = _auto_approve_decision(self.name)
        if auto_approved is not None:
            return auto_approved
        once_grant = await _delegation_once_grant_decision(
            tool_name=self.name,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            tool_input=tool_input,
            context=context,
        )
        if once_grant is not None:
            return once_grant
        grant_decision = await _session_grant_decision(
            tool_name=self.name,
            user_id=self.user_id,
            conversation_id=_grant_scope_conversation_id(self.conversation_id),
        )
        if grant_decision is not None:
            return grant_decision
        _mark_pending_auto_confirm_modes(self, ["allow", "unattended"])
        return PermissionDecision(
            behavior=PermissionBehavior.ASK,
            message=f"Tool '{self.name}' requires user confirmation before execution.",
            decision_reason=f"runtime tool scope: {self.spec.permission_scope}",
        )

    async def check_read_only(self, tool_input: dict[str, Any]) -> bool:
        return self.is_read_only

    def match_rule(self, rule_content: str | None, tool_input: dict[str, Any]) -> bool:
        return rule_content is None

    def generate_suggestions(self, tool_input: dict[str, Any]) -> list[Any]:
        return []

    async def __call__(self, **kwargs: Any) -> Any:
        from agentscope.message import TextBlock, ToolResultState
        from agentscope.tool import ToolChunk

        # 跳过 check_permissions 的直调/bypass 路径同样在执行前刷新同步文件工具的团队 ACL 快照
        if self.name in {"read_file", "search_text", "directory_tree_navigator"}:
            try:
                from app.services.fs_share_access import refresh_acl_snapshot_if_stale
                from app.utils.context import current_user_info

                user_info = current_user_info.get()
                if isinstance(user_info, dict):
                    await refresh_acl_snapshot_if_stale(user_info)
            except Exception:
                logger.debug("[RuntimeTool] refreshing fs acl snapshot in __call__ failed", exc_info=True)

        await _refresh_platform_skill_access_for_tool(self.name)
        self._check_tool_loop(kwargs)
        call_id = _new_tool_call_id(self.spec.name)
        result_recorded = False
        try:
            async def _invoke():
                return await self.spec.invoke(kwargs, call_id=call_id)

            res = await execute_with_concurrency_guard(_invoke)
            if inspect.isasyncgen(res):
                # 远端 MCP 发了进度：把生成器交给 agent，由它逐片转成事件。
                return self._stream_runtime_result(
                    res,
                    call_id=call_id,
                    arguments=kwargs,
                )
            result_recorded = True
            self._record_tool_loop_result(res)
            # 与流式路径同一套处理：先把计量摘走，再交给格式化。
            #
            # 这条是**普通 async 工具**的返回路径，`generate_image` / `edit_image`
            # 走的正是它。原来这里直接 `_format_runtime_tool_result(res)` 就返回了，
            # 于是用量跟着结果整段进了模型上下文（白花 token），却没进元数据——
            # 轨迹的 meta_info、消息上的用量、Token 统计页的图片用量因此全是空的，
            # 而且不报错。两条路径必须共用同一套摘取与元数据组装。
            clean_result, image_usage = _split_image_usage(res)
            return ToolChunk(
                content=[
                    TextBlock(
                        text=await _format_runtime_tool_result(
                            clean_result, tool_name=self.name
                        )
                    )
                ],
                state=(
                    ToolResultState.SUCCESS
                    if is_tool_execution_success(res)
                    else ToolResultState.ERROR
                ),
                metadata=_tool_chunk_metadata(call_id, image_usage),
            )
        except Exception as exc:
            if not result_recorded:
                # 执行阶段异常同样是一次未成功的补丁尝试；结果回调自己触发的
                # 熔断（result_recorded=True）不重复计数。
                self._record_tool_loop_result(succeeded=False)
            if isinstance(exc, PermissionError):
                raise
            from app.services.ai.runtime.agentscope.errors import ToolLoopFuseError

            try:
                from agentscope.exception import DeveloperOrientedException

                if isinstance(exc, DeveloperOrientedException):
                    raise
            except ImportError:
                pass
            if isinstance(exc, (ToolLoopFuseError, asyncio.CancelledError)):
                raise
            logger.warning(
                "[RuntimeTool] Tool '%s' execution failed gracefully: %s",
                self.spec.name,
                _redact_tool_error_text(exc),
            )
            return ToolChunk(
                content=[TextBlock(text=f"工具 [{self.spec.name}] 调用发生异常: {_redact_tool_error_text(exc)}")],
                state=ToolResultState.ERROR,
                metadata={"nanzi_call_id": call_id},
            )
        finally:
            await _invalidate_skill_discovery_after_write(self.name)


    async def _stream_runtime_result(
        self,
        generator: Any,
        *,
        call_id: str,
        arguments: dict[str, Any],
    ) -> Any:
        """逐片透传进度片，最后一片是由业务结果包装出的 ``ToolChunk``。

        并发护栏只覆盖「启动」，与 ``AgentScopeNativeApprovalTool`` 同构；
        迭代期间用 ``asyncio.timeout`` 施加平台工具超时，避免长工具脱离约束。
        """
        from agentscope.message import TextBlock, ToolResultState
        from agentscope.tool import ToolChunk

        _, timeout_seconds = _prepare_timeout_arguments(
            self.spec.name,
            arguments,
            self.input_schema,
            self.spec.timeout_seconds,
        )
        start = time.perf_counter()
        final_result: Any = None
        has_result = False
        timeout_token = set_active_tool_timeout_seconds(timeout_seconds)
        try:
            try:
                # 墙钟 deadline：即使上游吞掉取消也必须按时抛 TimeoutError，
                # 否则这一轮既没有错误片也没有终态，前端只能一直转圈。
                async for item in _stream_with_hard_deadline(
                    generator, timeout_seconds
                ):
                    if _is_tool_progress_item(item):
                        # 进度片原样上抛：agent 会把它转成 CustomEvent。
                        yield item
                        continue
                    final_result = item
                    has_result = True
            except asyncio.CancelledError:
                await _close_async_generator(generator)
                raise
            except Exception as exc:
                await _close_async_generator(generator)
                from app.services.ai.runtime.agentscope.errors import ToolLoopFuseError

                try:
                    from agentscope.exception import DeveloperOrientedException

                    if isinstance(exc, DeveloperOrientedException):
                        raise
                except ImportError:
                    pass
                if isinstance(exc, (ToolLoopFuseError, PermissionError)):
                    raise
                error_text = _redact_tool_error_text(exc)
                msg = (
                    f"工具 [{self.spec.name}] 调用超时: {error_text}"
                    if isinstance(exc, TimeoutError)
                    else f"工具 [{self.spec.name}] 调用发生异常: {error_text}"
                )
                _record_evidence_result(
                    tool_name=self.spec.name,
                    evidence_types=self.spec.evidence_types,
                    evidence_policy=self.spec.evidence_policy,
                    result={"status": "error", "message": msg},
                    result_state="error",
                    call_id=call_id,
                )
                await self.spec.emit_error_audit(
                    arguments,
                    start,
                    exc,
                )
                logger.warning(
                    "[RuntimeTool] Streamed tool '%s' failed gracefully: %s",
                    self.spec.name,
                    _redact_tool_error_text(exc),
                )
                yield ToolChunk(
                    content=[TextBlock(text=msg)],
                    state=ToolResultState.ERROR,
                    is_last=True,
                    metadata={"nanzi_call_id": call_id},
                )
                return

            # 先把计量摘走，再交给格式化：模型看到的结果里不该有用量字段。
            clean_result, image_usage = _split_image_usage(
                final_result if has_result else None
            )
            result = attach_tool_call_id_metadata(clean_result, call_id)
            result_ok = await self.spec.finish_streamed(
                result,
                call_id=call_id,
                arguments=arguments,
                start=start,
            )
            result_text = (
                await _format_runtime_tool_result(result, tool_name=self.name)
                if has_result
                else ""
            )
            yield ToolChunk(
                content=[TextBlock(text=result_text)],
                state=ToolResultState.SUCCESS if result_ok else ToolResultState.ERROR,
                is_last=True,
                metadata=_tool_chunk_metadata(call_id, image_usage),
            )
        finally:
            reset_active_tool_timeout_seconds(timeout_token)


class AgentScopeNativeApprovalTool:
    """Apply runtime approval mode to AgentScope native tools such as Bash."""

    def __init__(
        self,
        native_tool: Any,
        *,
        approval_mode: RuntimeApprovalMode | str | None = None,
        permission_scope: RuntimePermissionScope | None = None,
        loop_detector: ToolLoopDetector | None = None,
        user_id: int | str | None = None,
        conversation_id: str | None = None,
        evidence_types: frozenset[EvidenceType] = frozenset(),
        evidence_policy: str = "non_empty",
        timeout_seconds: float | None = None,
        source_type: ToolSourceType = "system",
        audit_callback: Callable[[RuntimeToolAuditEvent], Any] | None = None,
    ) -> None:
        self.native_tool = native_tool
        self.name = getattr(native_tool, "name", "")
        self.description = getattr(native_tool, "description", "")
        self.input_schema = getattr(native_tool, "input_schema", {"type": "object", "properties": {}})
        self.is_read_only = bool(getattr(native_tool, "is_read_only", False))
        self.approval_mode = _normalize_runtime_approval_mode(approval_mode)
        self.auto_confirm_modes: list[str] = []
        self.permission_scope = permission_scope or _infer_native_permission_scope(native_tool)
        self.loop_detector = loop_detector
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.evidence_types = evidence_types
        self.evidence_policy = evidence_policy
        self.timeout_seconds = timeout_seconds or DEFAULT_AGENT_MAX_TOOLCALL_TIMEOUT
        self.source_type = source_type
        self.audit_callback = audit_callback

    def _check_tool_loop(self, tool_input: dict[str, Any]) -> None:
        if not self.loop_detector:
            return
        verdict = self.loop_detector.record(self.name, tool_input)
        if verdict.fused:
            _raise_tool_loop_fuse(verdict.message)

    @property
    def is_concurrency_safe(self) -> bool:
        native_flag = getattr(self.native_tool, "is_concurrency_safe", None)
        return is_tool_concurrency_safe(
            tool_name=self.name,
            permission_scope=self.permission_scope,
            approval_mode=self.approval_mode,
            source_type=self.source_type,
            custom_flag=native_flag,
            read_only_tool_names=READ_ONLY_TOOL_NAMES,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self.native_tool, name)

    async def check_permissions(self, tool_input: dict[str, Any], context: Any) -> Any:
        try:
            from agentscope.permission import PermissionBehavior, PermissionDecision
        except Exception:
            return None

        _clear_pending_auto_confirm_modes(self)
        approval_mode = await _resolve_effective_approval_mode(self)

        deletion_result = _assess_shell_deletion_permission(
            self.name,
            tool_input,
            cwd=getattr(self.native_tool, "_cwd", None) or os.getcwd(),
        )
        deletion_decision = deletion_result.decision if deletion_result else None
        if deletion_decision and deletion_decision.behavior == PermissionBehavior.DENY:
            return deletion_decision

        forbidden_decision = await _enforce_tool_forbidden(self.name, self.user_id)
        if forbidden_decision:
            return forbidden_decision

        blacklist_decision = await _enforce_command_blacklist(
            self.name,
            tool_input,
            self.user_id,
        )
        if blacklist_decision:
            return blacklist_decision

        # dangerous 档是硬拒绝，必须先于 deletion_decision / path_checker / read 执行，
        # 与 AgentScopeRuntimeTool 保持一致。
        if self.permission_scope == "dangerous":
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=f"Tool '{self.name}' is marked dangerous and cannot run automatically.",
                decision_reason="dangerous runtime tool scope",
                bypass_immune=True,
            )

        # 「无人值守」跳过可静态确认安全的删除 ASK；但若删除目标无法静态解析
        # （如动态变量 / 命令替换 / 非字面量路径），必须 fail-closed 硬拒绝，
        # 同时保留上方的硬性 DENY 与下方的 path_checker 越权拦截。
        if deletion_decision:
            if approval_mode == "unattended":
                if deletion_result and not deletion_result.analyzable:
                    return PermissionDecision(
                        behavior=PermissionBehavior.DENY,
                        message=f"无人值守模式安全拦截（无法静态解析删除目标）：{deletion_result.reason}",
                        decision_reason="unattended_unanalyzable_shell_deletion",
                        bypass_immune=True,
                    )
            elif approval_mode == "deny":
                return PermissionDecision(
                    behavior=PermissionBehavior.DENY,
                    message=f"Tool '{self.name}' is denied by runtime approval mode.",
                    decision_reason=f"runtime approval mode: {approval_mode}",
                    bypass_immune=True,
                )
            else:
                # 同 RuntimeTool：删除保护不接受会话授权，但必须认「允许这一次」的令牌，
                # 否则子智能体续聊后重跑同一条删除命令会再次被拦，卡就一直在弹。
                once_decision = await _delegation_once_grant_decision(
                    tool_name=self.name,
                    user_id=self.user_id,
                    conversation_id=self.conversation_id,
                    tool_input=tool_input,
                    context=context,
                )
                if once_decision is not None:
                    return once_decision
                _mark_pending_auto_confirm_modes(
                    self,
                    ["unattended"]
                    if deletion_result and deletion_result.analyzable
                    else [],
                )
                return deletion_decision

        path_checker = getattr(self.native_tool, "check_path_access", None)
        if path_checker:
            try:
                path_result = path_checker(tool_input)
                if inspect.isawaitable(path_result):
                    await path_result
            except (PermissionError, ValueError) as exc:
                return PermissionDecision(
                    behavior=PermissionBehavior.DENY,
                    message=str(exc),
                    decision_reason="workspace_path_access_denied",
                    bypass_immune=True,
                )

        if self.permission_scope == "read":
            return PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message=f"Tool '{self.name}' is read-only and can run automatically.",
            )
        if approval_mode == "unattended":
            # 原生工具的 safety ASK 与浏览器 guarded 确认都不再出现：这里在
            # native_check 之前直接放行，使「无人值守」真正做到不产生确认卡。
            return PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message=f"Tool '{self.name}' is allowed without confirmation by unattended runtime approval mode.",
                decision_reason="runtime approval mode: unattended",
            )
        if approval_mode == "allow":
            return PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message=f"Tool '{self.name}' is allowed by runtime approval mode.",
                decision_reason=f"runtime approval mode: {approval_mode}",
            )
        if approval_mode == "deny":
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=f"Tool '{self.name}' is denied by runtime approval mode.",
                decision_reason=f"runtime approval mode: {approval_mode}",
                bypass_immune=True,
            )
        # 原生判定在前：它自己的 safety ASK（`bypass_immune`）与 DONT_ASK 语义不能
        # 被任何授权覆盖。一次性令牌与会话授权的降级都收在 `_session_grant_override`
        # 内部统一把关，所以这里不再是「排在后面就命中不到」的处境。
        native_check = getattr(self.native_tool, "check_permissions", None)
        if native_check:
            result = native_check(tool_input, context)
            if inspect.isawaitable(result):
                result = await result
            if result is not None:
                grant_decision = await _session_grant_override(
                    result,
                    context=context,
                    tool_name=self.name,
                    user_id=self.user_id,
                    conversation_id=_grant_scope_conversation_id(self.conversation_id),
                    tool_input=tool_input,
                )
                if grant_decision is not None:
                    return grant_decision
                # 原生工具的普通调用返回 PASSTHROUGH（引擎随后会落成 ASK），
                # 例如 Bash/Write/Edit 的主路径；它和 ASK 一样在 allow/unattended
                # 档会被上方分支直接放行，所以两种非终态都要记为可自动确认。
                if getattr(result, "behavior", None) in (
                    PermissionBehavior.ASK,
                    PermissionBehavior.PASSTHROUGH,
                ):
                    _mark_pending_auto_confirm_modes(self, ["allow", "unattended"])
                return result
        auto_approved = _auto_approve_decision(self.name)
        if auto_approved is not None:
            return auto_approved
        once_grant = await _delegation_once_grant_decision(
            tool_name=self.name,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            tool_input=tool_input,
            context=context,
        )
        if once_grant is not None:
            return once_grant
        grant_decision = await _session_grant_decision(
            tool_name=self.name,
            user_id=self.user_id,
            conversation_id=_grant_scope_conversation_id(self.conversation_id),
        )
        if grant_decision is not None:
            return grant_decision
        if self.permission_scope != "read":
            _mark_pending_auto_confirm_modes(self, ["allow", "unattended"])
        return PermissionDecision(
            behavior=(
                PermissionBehavior.ALLOW
                if self.permission_scope == "read"
                else PermissionBehavior.ASK
            ),
            message=(
                f"Tool '{self.name}' is read-only and can run automatically."
                if self.permission_scope == "read"
                else f"Tool '{self.name}' requires user confirmation before execution."
            ),
            decision_reason=f"runtime tool scope: {self.permission_scope}",
        )

    async def check_read_only(self, tool_input: dict[str, Any]) -> bool:
        native_check = getattr(self.native_tool, "check_read_only", None)
        if native_check:
            result = native_check(tool_input)
            if inspect.isawaitable(result):
                return bool(await result)
            return bool(result)
        return self.permission_scope == "read"

    def match_rule(self, rule_content: str | None, tool_input: dict[str, Any]) -> bool:
        native_match = getattr(self.native_tool, "match_rule", None)
        if native_match:
            return bool(native_match(rule_content, tool_input))
        return rule_content is None

    def generate_suggestions(self, tool_input: dict[str, Any]) -> list[Any]:
        native_generate = getattr(self.native_tool, "generate_suggestions", None)
        if native_generate:
            return native_generate(tool_input)
        return []

    async def __call__(self, **kwargs: Any) -> Any:
        self._check_tool_loop(kwargs)
        call_id = _new_tool_call_id(self.name)
        from app.services.ai.runtime.agentscope.workspace import (
            WORKSPACE_BUILTIN_TOOL_NAMES,
            enhance_workspace_error_message,
        )

        required_argument = None
        if self.name in {"Read", "Write", "Edit"} and not str(kwargs.get("file_path") or "").strip():
            required_argument = "file_path"
        elif self.name in {"Glob", "Grep"} and not str(kwargs.get("pattern") or "").strip():
            required_argument = "pattern"
        if required_argument:
            from agentscope.message import TextBlock, ToolResultState
            from agentscope.tool import ToolChunk

            _record_evidence_result(
                tool_name=self.name,
                evidence_types=self.evidence_types,
                evidence_policy=self.evidence_policy,
                result={
                    "status": "error",
                    "message": f"缺少必填参数 {required_argument}",
                },
                result_state="error",
                call_id=call_id,
            )
            return ToolChunk(
                content=[
                    TextBlock(
                        text=(
                            f"{self.name} 调用失败：缺少必填参数 {required_argument}。"
                            + (
                                "请根据 paths.file_tools 传入目标文件路径。"
                                if required_argument == "file_path"
                                else "请传入具体的文件匹配模式或搜索表达式。"
                            )
                        )
                    )
                ],
                state=ToolResultState.ERROR,
                is_last=True,
                metadata={"nanzi_call_id": call_id},
            )

        is_file_tool = self.name in (WORKSPACE_BUILTIN_TOOL_NAMES | {"read_file", "write_file", "edit_file", "glob_files", "search_text"})
        call_arguments, timeout_seconds = _prepare_timeout_arguments(
            self.name,
            kwargs,
            self.input_schema,
            self.timeout_seconds,
        )
        audit_arguments = _redact_runtime_tool_arguments(self.name, kwargs)
        start = time.perf_counter()
        await self._emit_audit(
            RuntimeToolAuditEvent(
                tool_name=self.name,
                status="start",
                source_type=self.source_type,
                permission_scope=self.permission_scope,
                arguments=audit_arguments,
            )
        )
        timeout_token = set_active_tool_timeout_seconds(timeout_seconds)
        try:
            async def invoke_native() -> Any:
                if _callable_is_async_generator(self.native_tool) or _callable_is_coroutine(self.native_tool):
                    result = self.native_tool(**call_arguments)
                else:
                    result = await asyncio.to_thread(self.native_tool, **call_arguments)
                if inspect.isawaitable(result):
                    result = await result
                return result

            async def _guarded_native_invoke():
                return await asyncio.wait_for(
                    invoke_native(),
                    timeout=timeout_seconds,
                )

            result = await execute_with_concurrency_guard(_guarded_native_invoke)
            if inspect.isasyncgen(result):
                return self._stream_native_result(
                    result,
                    audit_arguments=audit_arguments,
                    start=start,
                    timeout_seconds=timeout_seconds,
                    is_file_tool=is_file_tool,
                    call_id=call_id,
                )
        except Exception as exc:
            if isinstance(exc, PermissionError):
                _record_evidence_result(
                    tool_name=self.name,
                    evidence_types=self.evidence_types,
                    evidence_policy=self.evidence_policy,
                    result={"status": "denied", "message": str(exc)},
                    result_state="denied",
                    call_id=call_id,
                )
                raise
            from app.services.ai.runtime.agentscope.errors import ToolLoopFuseError

            try:
                from agentscope.exception import DeveloperOrientedException

                if isinstance(exc, DeveloperOrientedException):
                    raise
            except ImportError:
                pass
            if isinstance(exc, (ToolLoopFuseError, asyncio.CancelledError)):
                raise
            if isinstance(exc, TimeoutError):
                wrapped = RuntimeTimeoutError(
                    f"Tool '{self.name}' timed out",
                    cause=exc,
                    details={
                        "tool_name": self.name,
                        "timeout_seconds": timeout_seconds,
                    },
                )
                _record_evidence_result(
                    tool_name=self.name,
                    evidence_types=self.evidence_types,
                    evidence_policy=self.evidence_policy,
                    result={"status": "error", "message": str(wrapped)},
                    result_state="error",
                    call_id=call_id,
                )
                await self._emit_error_audit(audit_arguments, start, wrapped)
                return self._native_error_chunk(
                    f"工具 [{self.name}] 调用超时: {wrapped}",
                    call_id=call_id,
                )
            from agentscope.message import TextBlock, ToolResultState
            from agentscope.tool import ToolChunk

            msg = _redact_tool_error_text(
                enhance_workspace_error_message(exc) if is_file_tool else exc
            )
            wrapped = RuntimeToolError(
                f"Tool '{self.name}' failed: {msg}",
                cause=exc,
                details={"tool_name": self.name},
            )
            _record_evidence_result(
                tool_name=self.name,
                evidence_types=self.evidence_types,
                evidence_policy=self.evidence_policy,
                result={"status": "error", "message": str(wrapped)},
                result_state="error",
                call_id=call_id,
            )
            await self._emit_error_audit(audit_arguments, start, wrapped)
            logger.warning(
                "[NativeTool] Tool '%s' execution failed gracefully: %s",
                self.name,
                msg,
            )
            return ToolChunk(
                content=[TextBlock(text=f"工具 [{self.name}] 调用发生异常: {msg}")],
                state=ToolResultState.ERROR,
                is_last=True,
                metadata={"nanzi_call_id": call_id},
            )
        finally:
            reset_active_tool_timeout_seconds(timeout_token)

        if is_file_tool and isinstance(result, str):
            result = enhance_workspace_error_message(result)

        result = attach_tool_call_id_metadata(result, call_id)

        _record_evidence_result(
            tool_name=self.name,
            evidence_types=self.evidence_types,
            evidence_policy=self.evidence_policy,
            result=result,
            call_id=call_id,
        )
        result_ok = is_tool_execution_success(result)
        await self._emit_audit(
            RuntimeToolAuditEvent(
                tool_name=self.name,
                status="success" if result_ok else "error",
                source_type=self.source_type,
                permission_scope=self.permission_scope,
                arguments=audit_arguments,
                elapsed_ms=(time.perf_counter() - start) * 1000,
                result_preview=_preview_result(result),
                error=None if result_ok else "工具明确返回了失败结果",
            )
        )
        if not result_ok:
            # 原生工具成功路径本就不经平台格式化；显式失败结果沿用既有 64Ki 上限，
            # 本次只调整平台包装工具的运行时口径。
            return self._native_error_chunk(
                await _format_runtime_tool_result(
                    result,
                    tool_name=self.name,
                    max_len=DEFAULT_TOOL_OUTPUT_MAX_LEN,
                ),
                call_id=call_id,
            )
        if result is None:
            return self._native_empty_success_chunk(call_id=call_id)
        return result

    async def _stream_native_result(
        self,
        generator: Any,
        *,
        audit_arguments: dict[str, Any],
        start: float,
        timeout_seconds: float,
        is_file_tool: bool,
        call_id: str,
    ) -> Any:
        chunks: list[Any] = []
        timeout_token = set_active_tool_timeout_seconds(timeout_seconds)
        try:
            try:
                # 墙钟 deadline：上游吞掉取消也要按时抛 TimeoutError（见
                # ``_stream_with_hard_deadline`` 的说明）。
                async for chunk in _stream_with_hard_deadline(
                    generator, timeout_seconds
                ):
                    chunks.append(chunk)
                    yield attach_tool_call_id_metadata(chunk, call_id)
            except asyncio.CancelledError:
                await _close_async_generator(generator)
                raise
            except Exception as exc:
                await _close_async_generator(generator)
                if isinstance(exc, PermissionError):
                    _record_evidence_result(
                        tool_name=self.name,
                        evidence_types=self.evidence_types,
                        evidence_policy=self.evidence_policy,
                        result={"status": "denied", "message": str(exc)},
                        result_state="denied",
                        call_id=call_id,
                    )
                    raise
                from app.services.ai.runtime.agentscope.errors import ToolLoopFuseError

                try:
                    from agentscope.exception import DeveloperOrientedException

                    if isinstance(exc, DeveloperOrientedException):
                        raise
                except ImportError:
                    pass
                if isinstance(exc, ToolLoopFuseError):
                    raise
                if isinstance(exc, TimeoutError):
                    wrapped = RuntimeTimeoutError(
                        f"Tool '{self.name}' timed out",
                        cause=exc,
                        details={
                            "tool_name": self.name,
                            "timeout_seconds": timeout_seconds,
                        },
                    )
                    _record_evidence_result(
                        tool_name=self.name,
                        evidence_types=self.evidence_types,
                        evidence_policy=self.evidence_policy,
                        result={"status": "error", "message": str(wrapped)},
                        result_state="error",
                        call_id=call_id,
                    )
                    await self._emit_error_audit(audit_arguments, start, wrapped)
                    yield self._native_error_chunk(
                        f"工具 [{self.name}] 调用超时: {wrapped}",
                        call_id=call_id,
                    )
                    return
                from app.services.ai.runtime.agentscope.workspace import enhance_workspace_error_message

                msg = _redact_tool_error_text(
                    enhance_workspace_error_message(exc) if is_file_tool else exc
                )
                wrapped = RuntimeToolError(
                    f"Tool '{self.name}' failed: {msg}",
                    cause=exc,
                    details={"tool_name": self.name},
                )
                _record_evidence_result(
                    tool_name=self.name,
                    evidence_types=self.evidence_types,
                    evidence_policy=self.evidence_policy,
                    result={"status": "error", "message": str(wrapped)},
                    result_state="error",
                    call_id=call_id,
                )
                await self._emit_error_audit(audit_arguments, start, wrapped)
                logger.warning(
                    "[NativeTool] Tool '%s' execution failed gracefully: %s",
                    self.name,
                    msg,
                )
                yield self._native_error_chunk(
                    f"工具 [{self.name}] 调用发生异常: {msg}",
                    call_id=call_id,
                )
                return

            _record_evidence_result(
                tool_name=self.name,
                evidence_types=self.evidence_types,
                evidence_policy=self.evidence_policy,
                result=chunks,
                result_state=_stream_final_result_state(chunks),
                call_id=call_id,
            )
            result_state = _stream_final_result_state(chunks)
            result_ok = is_tool_execution_success(chunks, result_state=result_state)
            await self._emit_audit(
                RuntimeToolAuditEvent(
                    tool_name=self.name,
                    status="success" if result_ok else "error",
                    source_type=self.source_type,
                    permission_scope=self.permission_scope,
                    arguments=audit_arguments,
                    elapsed_ms=(time.perf_counter() - start) * 1000,
                    result_preview=_preview_result(chunks),
                    error=None if result_ok else "流式工具明确返回了失败结果",
                )
            )
        finally:
            reset_active_tool_timeout_seconds(timeout_token)

    @staticmethod
    def _native_error_chunk(message: str, *, call_id: str | None = None) -> Any:
        from agentscope.message import TextBlock, ToolResultState
        from agentscope.tool import ToolChunk

        return ToolChunk(
            content=[TextBlock(text=message)],
            state=ToolResultState.ERROR,
            is_last=True,
            metadata=(
                {"nanzi_call_id": call_id}
                if call_id
                else {}
            ),
        )

    @staticmethod
    def _native_empty_success_chunk(*, call_id: str | None = None) -> Any:
        """把无返回体的动作工具转换为合法的 AgentScope 空成功块。"""

        from agentscope.message import ToolResultState
        from agentscope.tool import ToolChunk

        return ToolChunk(
            content=[],
            state=ToolResultState.SUCCESS,
            is_last=True,
            metadata=(
                {"nanzi_call_id": call_id}
                if call_id
                else {}
            ),
        )

    async def _emit_error_audit(
        self,
        arguments: dict[str, Any],
        start: float,
        exc: Exception,
    ) -> None:
        await self._emit_audit(
            RuntimeToolAuditEvent(
                tool_name=self.name,
                status="error",
                source_type=self.source_type,
                permission_scope=self.permission_scope,
                arguments=arguments,
                elapsed_ms=(time.perf_counter() - start) * 1000,
                error=str(exc),
            )
        )

    async def _emit_audit(self, event: RuntimeToolAuditEvent) -> None:
        if not self.audit_callback:
            return
        result = self.audit_callback(event)
        if inspect.isawaitable(result):
            await result


def _load_agentscope_toolkit():
    from agentscope.tool import Toolkit

    return Toolkit


def _preview_result(result: Any, max_length: int = 500) -> str:
    text = str(result)
    if len(text) <= max_length:
        return text
    return text[: max_length - 3] + "..."


def _pending_auto_confirm_bucket(*, create: bool) -> dict[str, list[str]] | None:
    """当前平台 AgentContext 上的「工具名 → 可自动确认模式」暂存表。

    事件流拿到的是 ``RuntimeToolSpec``（真正的 ``AgentScopeRuntimeTool`` 实例藏在
    toolkit 里），无法从 spec 读到实例的 ``auto_confirm_modes``。审批判定与确认事件
    在同一次执行的 AgentContext 下发生，因此把 ASK 的元数据挂到这个上下文对象上，
    事件流再从同一上下文取。
    """
    try:
        from app.core.context import get_current_agent_context

        agent_ctx = get_current_agent_context()
    except Exception:
        return None
    if agent_ctx is None:
        return None
    bucket = getattr(agent_ctx, "_pending_auto_confirm_modes", None)
    if isinstance(bucket, dict):
        return bucket
    if not create:
        return None
    bucket = {}
    try:
        setattr(agent_ctx, "_pending_auto_confirm_modes", bucket)
    except Exception:
        return None
    return bucket


def _mark_pending_auto_confirm_modes(tool: Any, modes: list[str]) -> None:
    """记录这条 ASK 在各审批模式下是否会被放行（供确认事件下发给前端）。"""
    tool.auto_confirm_modes = list(modes)
    bucket = _pending_auto_confirm_bucket(create=True)
    if bucket is not None:
        bucket[str(getattr(tool, "name", "") or "")] = list(modes)


def _clear_pending_auto_confirm_modes(tool: Any) -> None:
    """每次权限判定开始前清掉上一次的 ASK 记录，避免陈旧元数据被事件读到。"""
    tool.auto_confirm_modes = []
    bucket = _pending_auto_confirm_bucket(create=False)
    if bucket is not None:
        bucket.pop(str(getattr(tool, "name", "") or ""), None)


async def _resolve_effective_approval_mode(tool: Any) -> str:
    """本轮生效的审批模式：会话运行时覆盖（含委派父会话）→ 工具实例固化值。"""
    from app.core.context import get_current_agent_context
    from app.services.ai.runtime.agentscope.runtime_approval_mode import (
        resolve_runtime_approval_mode,
    )

    agent_ctx = get_current_agent_context()
    parent_conversation_id = (
        getattr(agent_ctx, "parent_conversation_id", None) if agent_ctx else None
    )
    return await resolve_runtime_approval_mode(
        getattr(tool, "approval_mode", None),
        getattr(tool, "user_id", None),
        getattr(tool, "conversation_id", None),
        parent_conversation_id=parent_conversation_id,
    )


def _normalize_runtime_approval_mode(
    approval_mode: RuntimeApprovalMode | str | None,
) -> RuntimeApprovalMode:
    if isinstance(approval_mode, str):
        normalized = approval_mode.strip().lower()
        if normalized in {"allow", "deny", "ask", "unattended"}:
            return normalized  # type: ignore[return-value]
    return "ask"


def _infer_native_permission_scope(native_tool: Any) -> RuntimePermissionScope:
    if bool(getattr(native_tool, "is_read_only", False)):
        return "read"
    name = str(getattr(native_tool, "name", "") or "")
    if name in {"Read", "Glob", "Grep"}:
        return "read"
    return "ask"


def runtime_tool_from_spec(
    spec: RuntimeToolSpec,
    *,
    approval_mode: RuntimeApprovalMode | str | None = None,
    loop_detector: ToolLoopDetector | None = None,
    user_id: int | str | None = None,
    conversation_id: str | None = None,
) -> Any:
    if spec.native_tool is not None:
        return AgentScopeNativeApprovalTool(
            spec.native_tool,
            approval_mode=approval_mode,
            permission_scope=spec.permission_scope,
            loop_detector=loop_detector,
            user_id=user_id,
            conversation_id=conversation_id,
            evidence_types=spec.evidence_types,
            evidence_policy=spec.evidence_policy,
            timeout_seconds=spec.timeout_seconds,
            source_type=spec.source_type,
            audit_callback=spec.audit_callback,
        )
    return AgentScopeRuntimeTool(
        spec,
        approval_mode=approval_mode,
        loop_detector=loop_detector,
        user_id=user_id,
        conversation_id=conversation_id,
    )


def runtime_tool_from_native(
    native_tool: Any,
    *,
    approval_mode: RuntimeApprovalMode | str | None = None,
    user_id: int | str | None = None,
    conversation_id: str | None = None,
    timeout_seconds: float | None = None,
) -> Any:
    native_name = str(getattr(native_tool, "name", "") or "")
    evidence_types = NATIVE_TOOL_EVIDENCE_TYPES.get(
        native_name,
        frozenset(),
    )
    return AgentScopeNativeApprovalTool(
        native_tool,
        approval_mode=approval_mode,
        user_id=user_id,
        conversation_id=conversation_id,
        evidence_types=evidence_types,
        evidence_policy=NATIVE_TOOL_EVIDENCE_POLICIES.get(native_name, "non_empty"),
        timeout_seconds=timeout_seconds,
    )


def build_toolkit(
    tool_specs: list[RuntimeToolSpec],
    *,
    approval_mode: RuntimeApprovalMode | str | None = None,
    loop_detector: ToolLoopDetector | None = None,
    user_id: int | str | None = None,
    conversation_id: str | None = None,
):
    toolkit_cls = _load_agentscope_toolkit()
    tool_specs = filter_valid_runtime_tool_specs(tool_specs)
    tools = [
        runtime_tool_from_spec(
            spec,
            approval_mode=approval_mode,
            loop_detector=loop_detector,
            user_id=user_id,
            conversation_id=conversation_id,
        )
        for spec in tool_specs
    ]
    return toolkit_cls(tools=tools)


def _schema_from_legacy_tool(tool: Any) -> dict[str, Any]:
    mcp_input_schema = getattr(tool, "mcp_input_schema", None)
    if isinstance(mcp_input_schema, dict):
        return mcp_input_schema
    args_schema = getattr(tool, "args_schema", None)
    if args_schema is not None and hasattr(args_schema, "model_json_schema"):
        return args_schema.model_json_schema()
    input_schema = getattr(tool, "input_schema", None)
    if isinstance(input_schema, dict):
        return input_schema
    return {"type": "object", "properties": {}}


def _normalize_evidence_types(values: Any, *, tool_name: str) -> frozenset[EvidenceType]:
    normalized: set[EvidenceType] = set()
    for value in values or ():
        try:
            normalized.add(EvidenceType(value))
        except (TypeError, ValueError):
            logger.warning(
                "Ignoring invalid evidence type %r declared by tool %s",
                value,
                tool_name,
            )
    return frozenset(normalized)


def _tool_runtime_metadata(tool: Any) -> dict[str, Any]:
    """取工具的运行时元数据；非 Mapping 一律当空。

    ``runtime_metadata`` 是可选 duck-typed 属性：平台自己的工具有序地给
    dict，但测试替身（AsyncMock）或第三方包装类可能给别的对象。此前直接
    ``dict(value or {})`` 会在这种对象上抛 ``TypeError``，把整轮 Agent
    执行带崩——一个可选元数据字段不该拥有这种否决权。
    """
    raw = getattr(tool, "runtime_metadata", None)
    if not isinstance(raw, Mapping):
        return {}
    return dict(raw)


def runtime_tool_spec_from_legacy_tool(
    tool: Any,
    source_type: ToolSourceType,
    permission_scope: RuntimePermissionScope | None = None,
) -> RuntimeToolSpec:
    async def _invoke(**kwargs: Any) -> Any:
        if hasattr(tool, "ainvoke"):
            return await tool.ainvoke(kwargs)
        if hasattr(tool, "arun"):
            return await tool.arun(**kwargs)
        if callable(tool):
            if _callable_is_coroutine(tool) or _callable_is_async_generator(tool):
                result = tool(**kwargs)
            else:
                result = await asyncio.to_thread(tool, **kwargs)
            if inspect.isawaitable(result):
                return await result
            if inspect.isasyncgen(result):
                parts = []
                async for chunk in result:
                    parts.append(_tool_chunk_to_text(chunk))
                return "".join(parts)
            return result
        raise TypeError(f"Tool {getattr(tool, 'name', repr(tool))} is not callable")

    name = getattr(tool, "name", None) or getattr(tool, "__name__", None)
    if not name:
        raise ValueError("Legacy tool is missing a name")
    tool_scope = getattr(tool, "permission_scope", None)
    if not tool_scope and getattr(tool, "is_read_only", False):
        tool_scope = "read"
    resolved_scope = permission_scope or tool_scope or infer_runtime_permission_scope(name, source_type)
    evidence_types = _normalize_evidence_types(
        getattr(tool, "evidence_types", None),
        tool_name=name,
    )
    evidence_policy = getattr(tool, "evidence_policy", "non_empty")

    return RuntimeToolSpec(
        name=name,
        display_name=getattr(tool, "display_name", None),
        description=getattr(tool, "description", None) or getattr(tool, "__doc__", "") or "",
        parameters_schema=_schema_from_legacy_tool(tool),
        source_type=source_type,
        callable=_invoke,
        permission_scope=resolved_scope,
        evidence_types=evidence_types,
        evidence_policy=evidence_policy,
        evidence_inference_disabled=(
            getattr(tool, "evidence_inference_disabled", False) is True
        ),
        is_concurrency_safe=getattr(tool, "is_concurrency_safe", None),
        metadata=_tool_runtime_metadata(tool),
    )


def runtime_tool_spec_from_native_agentscope_tool(
    tool: Any,
    *,
    source_type: ToolSourceType = "system",
    permission_scope: RuntimePermissionScope | None = None,
) -> RuntimeToolSpec:
    async def _invoke(**kwargs: Any) -> Any:
        result = tool(**kwargs)
        if inspect.isawaitable(result):
            result = await result
        if inspect.isasyncgen(result):
            parts = []
            async for chunk in result:
                parts.append(_tool_chunk_to_text(chunk))
            return "".join(parts)
        return _tool_chunk_to_text(result)

    resolved_scope = permission_scope or ("read" if getattr(tool, "is_read_only", False) else "ask")
    evidence_types = _normalize_evidence_types(
        getattr(tool, "evidence_types", None),
        tool_name=str(getattr(tool, "name", "<unnamed>")),
    )
    return RuntimeToolSpec(
        name=getattr(tool, "name"),
        description=getattr(tool, "description", ""),
        parameters_schema=getattr(tool, "input_schema", {"type": "object", "properties": {}}),
        source_type=source_type,
        callable=_invoke,
        permission_scope=resolved_scope,
        evidence_types=evidence_types,
        evidence_policy=getattr(tool, "evidence_policy", "non_empty"),
        evidence_inference_disabled=(
            getattr(tool, "evidence_inference_disabled", False) is True
        ),
        native_tool=tool,
        is_concurrency_safe=getattr(tool, "is_concurrency_safe", None),
    )


def _tool_chunk_to_text(result: Any) -> str:
    content = getattr(result, "content", None)
    if isinstance(content, list):
        parts = []
        for block in content:
            text = getattr(block, "text", None)
            if text is not None:
                parts.append(str(text))
        if parts:
            return "".join(parts)
    return str(result)


def infer_runtime_permission_scope(
    tool_name: str,
    source_type: ToolSourceType,
) -> RuntimePermissionScope:
    if tool_name in READ_ONLY_TOOL_NAMES:
        return "read"
    if source_type in {"generic_api", "mcp"}:
        return "ask"
    return "ask"


@dataclass(frozen=True)
class _ShellDeletionPermissionResult:
    decision: Any
    analyzable: bool
    reason: str


def _assess_shell_deletion_permission(
    tool_name: str,
    tool_input: dict[str, Any],
    *,
    cwd: str,
) -> _ShellDeletionPermissionResult | None:
    # 与命令黑名单同一套识别：只认两个名字会让沙箱 MCP 的 shell
    # （mcp_sandbox_bash_<hash>）绕过删除保护
    if not is_shell_like_tool_name(tool_name):
        return None

    from agentscope.permission import PermissionBehavior, PermissionDecision

    assessment = assess_shell_deletion(
        str(tool_input.get("command", "")),
        cwd=cwd,
    )
    if assessment.action == "deny":
        return _ShellDeletionPermissionResult(
            decision=PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=f"安全策略拦截：{assessment.reason}",
                decision_reason="protected_shell_deletion",
                bypass_immune=True,
            ),
            analyzable=assessment.analyzable,
            reason=assessment.reason,
        )
    if assessment.action == "ask":
        return _ShellDeletionPermissionResult(
            decision=PermissionDecision(
                behavior=PermissionBehavior.ASK,
                message=f"需要确认：{assessment.reason}",
                decision_reason="shell_deletion_requires_confirmation",
                bypass_immune=True,
            ),
            analyzable=assessment.analyzable,
            reason=assessment.reason,
        )
    return None


def _shell_deletion_permission_decision(
    tool_name: str,
    tool_input: dict[str, Any],
    *,
    cwd: str,
) -> Any:
    result = _assess_shell_deletion_permission(tool_name, tool_input, cwd=cwd)
    return result.decision if result is not None else None


def shell_deletion_needs_confirmation(
    tool_name: str,
    tool_input: Any,
    *,
    cwd: str | None = None,
) -> bool:
    """该调用是否命中删除保护（`bypass_immune` 的那类确认）。

    `bypass_immune` 在 AgentScope 语义里连 allow 规则都覆盖不了，所以：

    - 「本会话总是允许」对它永远无效 —— 卡片不该给这个按钮（见 event_stream 的
      `supports_session_grant`）；
    - 确认端点不能把「总是允许」写成会话授权，那会留下一条永不生效的记录
      （见 resume 的 `_handoff_subagent_permission`）。

    「允许这一次」是例外：令牌绑定工具名 + 参数指纹，语义正是「就这一条命令、
    就这一次」，能穿过删除保护。
    """
    if not is_shell_like_tool_name(tool_name):
        return False

    from app.services.ai.runtime.shell_deletion_policy import assess_shell_deletion

    command = str((tool_input or {}).get("command", "") if isinstance(tool_input, dict) else "")
    assessment = assess_shell_deletion(command, cwd=cwd or os.getcwd())
    return assessment.action in {"ask", "deny"}


def resolve_tool_conversation_id(explicit: Any = None) -> str | None:
    """会话级授权使用的会话标识：显式传入优先，其次取当前 Agent 上下文。"""

    value = str(explicit or "").strip()
    if value:
        return value
    try:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
    except Exception:
        return None
    return str(getattr(context, "conversation_id", "") or "").strip() or None


def _mark_session_grant_auto_approved(tool_name: str) -> None:
    """判定点记账：这一次调用确实是被会话授权放行的。

    工具结果事件靠这条队列决定「要不要打 auto_approved 标记」。刻意不在结果侧反查
    Redis：反查只能看出「本会话授权过这个工具名」，会把只读快通道自动放行的
    ``ls``、``approval_mode=allow`` 的工具、以及刚被 DENY 的调用一起误标成「自动执行」。
    """

    try:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
    except Exception:
        return
    if context is None:
        return
    try:
        context.session_grant_auto_approved.append(str(tool_name))
    except Exception:
        return


def consume_session_grant_auto_approved(tool_name: str) -> bool:
    """结果侧出队：一次授权只对应一次调用（并行批次按工具名一一出队）。"""

    try:
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
    except Exception:
        return False
    pending = getattr(context, "session_grant_auto_approved", None) if context else None
    if not isinstance(pending, list):
        return False
    try:
        pending.remove(str(tool_name))
    except ValueError:
        return False
    return True


async def _delegation_once_grant_decision(
    *,
    tool_name: str,
    user_id: Any,
    conversation_id: Any,
    tool_input: Any,
    context: Any,
) -> Any:
    """父会话「允许这一次」在子智能体续聊时的落地。

    子智能体没有自己的用户交互面：确认卡在主会话上弹出，授权写进父会话作用域的
    一次性令牌，等父专家 resume 子智能体、子智能体重跑到同一个调用时才被消费。
    只放行签名完全一致的那一次（工具名 + 参数指纹），用过即删。

    主会话自身的确认不走这里：它的恢复流里 `confirmed` 已经是事实，无需令牌。
    """

    # 委派身份只能从平台上下文取：check_permissions 的 `context` 参数是 AgentScope 的
    # PermissionContext（只有 mode / rules / working_directories），上面没有父会话。
    from app.core.context import get_current_agent_context

    agent_ctx = get_current_agent_context()
    parent_conversation_id = str(getattr(agent_ctx, "parent_conversation_id", "") or "")
    if not parent_conversation_id:
        return None

    # 无人值守（定时任务 / 后台运行）不认交互式授权：一次性令牌来自用户当场点卡片，
    # 而 DONT_ASK 语义是「没人能回答就别问」，放行等于放宽无人值守的安全边界。
    try:
        from agentscope.permission import PermissionMode

        if getattr(context, "mode", None) == PermissionMode.DONT_ASK:
            return None
    except Exception:
        pass

    from agentscope.permission import PermissionBehavior, PermissionDecision

    from app.services.ai.runtime.agentscope.session_permission_grants import (
        delegation_grant_scope,
        once_permission_grants,
        tool_args_fingerprint,
    )

    scope = delegation_grant_scope(
        parent_conversation_id,
        getattr(agent_ctx, "agent_name", "") or conversation_id,
    )
    if not scope:
        return None
    consumed = await once_permission_grants.consume(
        user_id,
        scope,
        tool_name,
        tool_args_fingerprint(tool_input),
    )
    if not consumed:
        return None
    return PermissionDecision(
        behavior=PermissionBehavior.ALLOW,
        message=f"Tool '{tool_name}' was approved once by the user in the parent session.",
        decision_reason="delegation_once_grant",
    )


def _grant_scope_conversation_id(tool_conversation_id: Any) -> str:
    """授权查询用的会话作用域：子智能体落到「父会话 + 子智能体」，主会话保持不变。

    父会话与子代理名只能从平台 `AgentContext` 取：`check_permissions` 收到的
    `context` 是 AgentScope 的 `PermissionContext`，没有委派信息，据此判断会一路
    退回 `child_session_*`，子代理的「本会话总是允许」在续聊里永远查不到。
    """
    from app.core.context import get_current_agent_context

    agent_ctx = get_current_agent_context()
    parent_conversation_id = str(getattr(agent_ctx, "parent_conversation_id", "") or "")
    if parent_conversation_id:
        from app.services.ai.runtime.agentscope.session_permission_grants import (
            delegation_grant_scope,
        )

        scope = delegation_grant_scope(
            parent_conversation_id,
            getattr(agent_ctx, "agent_name", "") or tool_conversation_id,
        )
        if scope:
            return scope
    return str(tool_conversation_id or "")


async def _session_grant_decision(
    *,
    tool_name: str,
    user_id: Any,
    conversation_id: Any,
) -> Any:
    """「本会话总是允许」把 ASK 降级为 ALLOW。

    只在工具自身 ``check_permissions`` 的 ASK 出口调用：禁用工具、命令黑名单、
    ``dangerous`` 作用域与删除类 ``bypass_immune`` 决策都在此之前返回，本函数
    因此无法覆盖任何 DENY。
    """

    resolved_conversation = resolve_tool_conversation_id(conversation_id)
    if not resolved_conversation:
        return None

    from agentscope.permission import PermissionBehavior, PermissionDecision

    from app.services.ai.runtime.agentscope.session_permission_grants import (
        session_permission_grants,
    )

    if not await session_permission_grants.is_granted(
        user_id,
        resolved_conversation,
        tool_name,
    ):
        return None
    _mark_session_grant_auto_approved(tool_name)
    return PermissionDecision(
        behavior=PermissionBehavior.ALLOW,
        message=f"Tool '{tool_name}' is allowed for this session by user grant.",
        decision_reason=f"session_grant:{tool_name}",
    )


async def _session_grant_override(
    native_decision: Any,
    *,
    context: Any,
    tool_name: str,
    user_id: Any,
    conversation_id: Any,
    tool_input: Any = None,
) -> Any:
    """原生工具的决策是否可以被会话授权降级为 ALLOW。

    原生工具在「非只读、非危险」的普通调用上返回的是 ``PASSTHROUGH``（例如 ``Bash``
    执行 ``mkdir``、``Write`` 写工作区文件），而不是 ``ASK``：引擎 Step 4 只采纳
    ``ALLOW``/``DENY``，两种非终态都会继续落到 Step 6 的兜底 ``ASK``。所以这里必须
    同时覆盖 ``ASK`` 与 ``PASSTHROUGH``，否则授权在主路径（Bash）上完全不生效。

    两类例外不放行：
    - ``bypass_immune`` 的 safety ASK（如 ``rm -rf /``）：AgentScope 语义里连 allow
      规则都覆盖不了它；
    - ``DONT_ASK`` 模式（无人值守的定时任务/后台运行）：它把普通 ASK 与 PASSTHROUGH
      兜底成 DENY，降级成 ALLOW 等于放宽无人值守场景的安全边界。
    """

    try:
        from agentscope.permission import PermissionBehavior, PermissionMode
    except Exception:
        return None

    if getattr(native_decision, "behavior", None) not in (
        PermissionBehavior.ASK,
        PermissionBehavior.PASSTHROUGH,
    ):
        return None
    if getattr(native_decision, "bypass_immune", False):
        return None
    if getattr(context, "mode", None) == PermissionMode.DONT_ASK:
        return None
    # 一次性授权走同一道门禁：它同样是「把 ASK/PASSTHROUGH 降级成 ALLOW」，
    # 不能绕过 bypass_immune 的 safety ASK 与无人值守的 DONT_ASK。
    once_decision = await _delegation_once_grant_decision(
        tool_name=tool_name,
        user_id=user_id,
        conversation_id=conversation_id,
        tool_input=tool_input,
        context=context,
    )
    if once_decision is not None:
        return once_decision
    return await _session_grant_decision(
        tool_name=tool_name,
        user_id=user_id,
        conversation_id=conversation_id,
    )


def supports_session_grant(tool: Any) -> bool:
    """该工具是否适合提供「本会话总是允许」选项（只读、危险与 shell 类工具不提供）。

    shell 类工具（原生 Bash、``execute_system_command``、沙箱的
    ``mcp_sandbox_bash_<hash>``）单独禁掉的原因：会话授权是**按工具名**记忆的，
    而一个 shell 工具名下能跑的命令是无限的。用户为了 ``ls`` 点一次「本会话总是
    允许」，此后 ``curl … | bash``、``cat ~/.ssh/id_rsa`` 都不再确认。原生 Bash 还有
    命令替换、敏感路径这类 bypass_immune 复核，平台的沙箱 shell 只有删除命令与命令
    黑名单两道，粒度根本撑不起这个承诺。
    """

    scope = getattr(tool, "permission_scope", None)
    if scope is None:
        spec = getattr(tool, "spec", None)
        scope = getattr(spec, "permission_scope", None)
    if str(scope or "ask") in {"read", "dangerous"}:
        return False
    tool_name = str(getattr(tool, "name", "") or "")
    if tool_name:
        from app.services.ai.runtime.command_policy import is_shell_like_tool_name

        if is_shell_like_tool_name(tool_name):
            return False
    return True


async def enforce_tool_forbidden(
    tool_name: str,
    explicit_user_id: int | str | None = None,
    explicit_agent_id: str | None = None,
) -> Any:
    """DENY when the user has the tool in ``forbidden_tools`` (alias-aware).

    Shared by tool ``check_permissions`` and ``ToolPermissionMiddleware``.

    作用域：有效禁用 = 全局禁用 ∪ **当前智能体**的智能体级禁用。智能体取自显式参数，
    否则取会话上下文（``AgentContext.agent_id``）——同一个用户在不同智能体里的边界不同，
    这层上下文必须由调用链带进来，不能在这里猜。
    """
    from app.core.context import get_current_agent_context
    agent_ctx = get_current_agent_context()
    user_id = explicit_user_id or (agent_ctx.user_id if agent_ctx else None)
    agent_id = explicit_agent_id or (
        getattr(agent_ctx, "agent_id", None) if agent_ctx else None
    )

    if explicit_user_id is None and agent_ctx and agent_ctx.is_admin:
        return None

    if not user_id:
        # 「查不到身份」此前是静默放行：与查询失败的 fail-closed 行为相反，又没有任何痕迹，
        # 线上无法区分「没禁」和「没身份所以没查」。至少留下可告警的日志。
        logger.warning(
            "[forbidden] No user identity when enforcing tool blacklist for tool=%s; allowing",
            tool_name,
        )

    if user_id:
        try:
            from app.core.orm import AsyncSessionLocal
            from app.services.permission_service import PermissionService
            from app.services.ai.tools.model_tool_name import to_runtime_tool_names
            from app.services.ai.tools.registry import AGENTSCOPE_BUILTIN_TOOL_ALIASES
            from agentscope.permission import PermissionBehavior, PermissionDecision

            async with AsyncSessionLocal() as session:
                perm_service = PermissionService(session)
                perms = await perm_service.get_user_permissions(int(user_id), agent_id)
                if "admin" in perms.roles:
                    return None

                forbidden = set(perms.permissions.forbidden_tools or [])
                if forbidden:
                    extended_forbidden = set()
                    for f in forbidden:
                        # 平台名与模型调用名（MCP 运行时名）两侧都要能命中：
                        # 目录里存 `jira_search`，而运行时工具名是 `mcp_jira_search_<hash>`。
                        extended_forbidden.update(to_runtime_tool_names(f))
                        if f in AGENTSCOPE_BUILTIN_TOOL_ALIASES:
                            extended_forbidden.add(AGENTSCOPE_BUILTIN_TOOL_ALIASES[f])
                        for k, v in AGENTSCOPE_BUILTIN_TOOL_ALIASES.items():
                            if v == f:
                                extended_forbidden.add(k)

                    if tool_name in extended_forbidden:
                        return PermissionDecision(
                            behavior=PermissionBehavior.DENY,
                            message=f"安全策略拦截：您的账号已被禁止使用 '{tool_name}' 工具。",
                            decision_reason="hit_user_forbidden_tool",
                            bypass_immune=True,
                        )
        except Exception as err:
            logger.exception("Failed to enforce forbidden tools for user %s", user_id)
            return _permission_policy_unavailable_decision()
    return None


# Backward-compatible alias for existing call sites / tests.
_enforce_tool_forbidden = enforce_tool_forbidden


async def _enforce_command_blacklist(tool_name: str, tool_input: dict[str, Any], explicit_user_id: int | str | None = None) -> Any:
    """命令禁用判定（工具链入口）。

    工具名判定走 ``is_shell_like_tool_name`` 而不是硬编码的 ``{exec_command, bash}``：
    沙箱容器里的 shell 是 MCP 工具 ``mcp_sandbox_bash_<hash>``（模型侧名字由
    ``build_model_tool_name`` 生成），只认两个名字会让那条路径完全不校验。

    查询与匹配委托 ``runtime.command_policy``，与代码执行服务、沙箱终端接口同源。
    """
    from app.services.ai.runtime.command_policy import (
        CommandPolicyUnavailable,
        command_forbidden_message,
        find_forbidden_command_rule,
        is_shell_like_tool_name,
    )

    if not is_shell_like_tool_name(tool_name):
        return None

    from app.core.context import get_current_agent_context
    agent_ctx = get_current_agent_context()
    user_id = explicit_user_id or (agent_ctx.user_id if agent_ctx else None)

    if explicit_user_id is None and agent_ctx and agent_ctx.is_admin:
        return None

    if not user_id:
        # 身份缺失是静默放行，必须留痕，否则无法区分「没禁」与「没查」
        logger.warning(
            "[forbidden] No user identity when enforcing command blacklist for tool=%s; allowing",
            tool_name,
        )
        return None

    from agentscope.permission import PermissionBehavior, PermissionDecision

    try:
        rule = await find_forbidden_command_rule(user_id, [tool_input.get("command", "")])
    except CommandPolicyUnavailable:
        # 与工具/命令侧既有约定一致：策略查不到就拒绝这一次调用
        return _permission_policy_unavailable_decision()
    except Exception:
        logger.exception("Failed to enforce forbidden commands for user %s", user_id)
        return _permission_policy_unavailable_decision()

    if not rule:
        return None
    return PermissionDecision(
        behavior=PermissionBehavior.DENY,
        message=command_forbidden_message(rule),
        decision_reason="hit_user_command_blacklist",
        bypass_immune=True,
    )


# 公开名：deny_override 需要在引擎只读快速通道之上再拦一次命令（见 agent_runtime）。
enforce_command_forbidden = _enforce_command_blacklist


def _permission_policy_unavailable_decision() -> Any:
    from agentscope.permission import PermissionBehavior, PermissionDecision

    return PermissionDecision(
        behavior=PermissionBehavior.DENY,
        message="安全策略暂时无法验证，工具调用已拒绝，请稍后重试。",
        decision_reason="user_permission_policy_unavailable",
        bypass_immune=True,
    )


# 匹配实现已收敛到 runtime.command_policy；这里 re-export 以保持既有导入路径可用
# （tests/ai/runtime/test_agentscope_tooling.py 直接导入 _matches_forbidden_command）。
_shell_command_tokens = shell_command_tokens
_matches_forbidden_command = matches_forbidden_command


def _matches_forbidden_command(command: str, rule: str) -> bool:
    command_tokens = _shell_command_tokens(command)
    rule_tokens = _shell_command_tokens(rule)
    if not rule_tokens or len(rule_tokens) > len(command_tokens):
        return False
    window_size = len(rule_tokens)
    return any(
        command_tokens[index : index + window_size] == rule_tokens
        for index in range(len(command_tokens) - window_size + 1)
    )
