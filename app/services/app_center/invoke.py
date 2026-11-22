"""场景 App 通道②调用（只读样板 / 通用 invoke）。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from typing import Any, Dict, Mapping, Optional

from app.services.app_center.audit_service import AppCenterAuditService
from app.services.app_center.catalog import AppRecord
from app.services.app_center.runtime import (
    AppCenterGateError,
    assert_app_callable_async,
)

logger = logging.getLogger(__name__)

DEFAULT_EXPENSE_PROMPT = (
    "你是费用分析助手。请基于平台已绑定的数据能力，给出一份简短的费用概览与异常提示"
    "（只读分析，不要声称已写入任何业务系统）。若缺少真实数据，请明确说明假设与局限。"
)


def _default_invoke_timeout_seconds() -> float:
    try:
        from app.core.config import settings

        raw = getattr(settings, "APP_CENTER_INVOKE_TIMEOUT_SECONDS", 25)
        value = float(raw if raw is not None else 25)
        return value if value > 0 else 25.0
    except Exception:  # noqa: BLE001
        return 25.0


def __getattr__(name: str) -> float:
    if name == "INVOKE_TIMEOUT_SECONDS":
        return _default_invoke_timeout_seconds()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _invoke_timeout_seconds(record: Optional[AppRecord] = None) -> float:
    if record is not None:
        custom = getattr(record, "invoke_timeout_seconds", None)
        if custom is not None:
            value = float(custom)
            if value > 0:
                return value
    return _default_invoke_timeout_seconds()


def _prompt_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _user_id_int(user: Optional[Mapping[str, Any]]) -> Optional[int]:
    if not user:
        return None
    for key in ("user_id", "id", "u_id"):
        raw = user.get(key)
        if raw is None or raw == "" or raw == 0 or raw == "0":
            continue
        try:
            return int(raw)
        except (TypeError, ValueError):
            continue
    return None


async def _best_effort_execution_log(
    *,
    execution_id: str,
    app_id: str,
    status: str,
    agent_id: Optional[str],
    user: Optional[Mapping[str, Any]],
    prompt_hash: Optional[str],
) -> None:
    eid = (execution_id or "").strip() or f"app-exec-{uuid.uuid4().hex}"
    try:
        from app.services.app_center.catalog_store import insert_execution

        await insert_execution(
            execution_id=eid,
            app_id=app_id,
            status=status,
            agent_id=agent_id,
            user_id=_user_id_int(user),
            prompt_hash=prompt_hash,
            finished=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: execution log skipped: %s", exc)


async def run_app_agent(
    *,
    agent_id: str,
    prompt: str,
    user_info: Mapping[str, Any],
    app_id: str,
) -> Dict[str, Any]:
    """可被测试 monkeypatch 的 Agent 入口；默认走 agent_service.chat_completion。"""
    from app.services.ai.agent_service import agent_service

    conversation_id = f"app_{app_id}_{uuid.uuid4().hex[:16]}"
    result = await agent_service.chat_completion(
        messages=[{"role": "user", "content": prompt}],
        agent_id=agent_id,
        conversation_id=conversation_id,
        user_info=dict(user_info),
        enable_multi_agent=True,
    )
    out: Dict[str, Any] = dict(result or {})
    out.setdefault("conversation_id", conversation_id)
    out.setdefault("agent_id", agent_id)
    return out


async def invoke_app_channel2(
    user: Optional[Mapping[str, Any]],
    app_id: str,
    *,
    prompt: Optional[str] = None,
    agent_id: Optional[str] = None,
) -> Dict[str, Any]:
    """门禁通过后调用绑定 Agent；返回可追溯字段。"""
    try:
        record: AppRecord = await assert_app_callable_async(
            user,
            app_id,
            require_agent_binding=True,
        )
    except AppCenterGateError as err:
        await AppCenterAuditService.log(
            app_id=app_id,
            action="invoke",
            user=user,
            status_code=err.http_status,
            error_message=err.code,
            detail={"gate_code": err.code},
        )
        raise

    # 调用目标：调用方显式指定的 agent_id 优先，回退到 App 注册的默认绑定
    resolved_agent_id = (agent_id or "").strip() or str(record.bound_agent_id)

    text = (prompt or "").strip() or (
        DEFAULT_EXPENSE_PROMPT if app_id == "expense" else "请基于当前应用上下文给出简要分析。"
    )
    phash = _prompt_hash(text)
    timeout = _invoke_timeout_seconds(record)
    try:
        run = await asyncio.wait_for(
            run_app_agent(
                agent_id=resolved_agent_id,
                prompt=text,
                user_info=user or {},
                app_id=app_id,
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError as exc:
        await AppCenterAuditService.log(
            app_id=app_id,
            action="invoke",
            user=user,
            status_code=504,
            error_message="invoke_timeout",
            detail={"timeout_seconds": timeout, "agent_id": resolved_agent_id},
        )
        await _best_effort_execution_log(
            execution_id=f"app-timeout-{app_id}-{uuid.uuid4().hex[:12]}",
            app_id=app_id,
            status="timeout",
            agent_id=resolved_agent_id,
            user=user,
            prompt_hash=phash,
        )
        raise AppCenterGateError(
            code="invoke_timeout",
            message="Agent 执行超时，请稍后查询结果",
            http_status=504,
        ) from exc

    status = str(run.get("status") or "success")
    if status not in ("success", "ok", "done", "completed"):
        await AppCenterAuditService.log(
            app_id=app_id,
            action="invoke",
            user=user,
            status_code=502,
            error_message="agent_not_ready",
            detail={"status": status, "agent_id": resolved_agent_id},
        )
        conversation_id = run.get("conversation_id")
        trace_id = run.get("trace_id") or ""
        failed_exec_id = str(trace_id or conversation_id or f"app-fail-{uuid.uuid4().hex[:12]}")
        await _best_effort_execution_log(
            execution_id=failed_exec_id,
            app_id=app_id,
            status="failed",
            agent_id=resolved_agent_id,
            user=user,
            prompt_hash=phash,
        )
        raise AppCenterGateError(
            code="agent_not_ready",
            message=f"Agent 未完成可用结果（status={status}）",
            http_status=502,
        )

    conversation_id = run.get("conversation_id")
    trace_id = run.get("trace_id") or ""
    execution_id = str(trace_id or conversation_id or "")
    await AppCenterAuditService.log(
        app_id=app_id,
        action="invoke",
        user=user,
        status_code=200,
        detail={
            "agent_id": resolved_agent_id,
            "execution_id": execution_id,
            "status": status,
            "has_prompt": bool((prompt or "").strip()),
        },
    )
    await _best_effort_execution_log(
        execution_id=execution_id or f"app-ok-{uuid.uuid4().hex[:12]}",
        app_id=app_id,
        status="success",
        agent_id=resolved_agent_id,
        user=user,
        prompt_hash=phash,
    )
    return {
        "ok": True,
        "app_id": app_id,
        "agent_id": resolved_agent_id,
        "status": status,
        "content": run.get("content") or "",
        "trace_id": trace_id or None,
        "conversation_id": conversation_id,
        "execution_id": execution_id,
    }
