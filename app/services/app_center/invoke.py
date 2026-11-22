"""场景 App 通道②调用（方案 B：异步 pending + GET 查询）。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from typing import Any, Dict, Mapping, Optional

from app.services.app_center.audit_service import AppCenterAuditService
from app.services.app_center.catalog import AppRecord
from app.services.app_center.invoke_result_store import (
    get_invoke_result_payload,
    put_invoke_result,
)
from app.services.app_center.runtime import (
    AppCenterGateError,
    assert_app_callable_async,
)

logger = logging.getLogger(__name__)

DEFAULT_EXPENSE_PROMPT = (
    "你是费用分析助手。请基于平台已绑定的数据能力，给出一份简短的费用概览与异常提示"
    "（只读分析，不要声称已写入任何业务系统）。若缺少真实数据，请明确说明假设与局限。"
)

_TERMINAL = frozenset({"success", "failed", "timeout", "awaiting"})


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


def _is_admin(user: Optional[Mapping[str, Any]]) -> bool:
    if not user:
        return False
    if user.get("is_admin") or user.get("admin"):
        return True
    role = str(user.get("role") or "").lower()
    if role in ("admin", "superadmin", "root"):
        return True
    perms = user.get("permissions") or []
    if isinstance(perms, (list, tuple, set)) and "element:app_center:manage" in perms:
        return True
    return False


def _outcome_state(status: str) -> str:
    """对齐事件底座 outcome.state 语义（queued/done/cancelled/paused）。"""
    s = (status or "").strip().lower()
    if s in ("pending", "running"):
        return "queued"
    if s in ("success", "ok", "done", "completed"):
        return "done"
    if s in ("awaiting", "awaiting_permission"):
        return "paused"
    if s in ("timeout", "failed", "error", "cancelled"):
        return "cancelled"
    return "queued"


def _schedule_invoke_job(coro: Any) -> None:
    """默认 create_task；单测可 monkeypatch 为立即 await。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("app_center: no running loop to schedule invoke job")
        return

    async def _wrapped() -> None:
        try:
            await coro
        except Exception as exc:  # noqa: BLE001
            logger.exception("app_center invoke background job failed: %s", exc)

    loop.create_task(_wrapped())


async def _best_effort_execution_log(
    *,
    execution_id: str,
    app_id: str,
    status: str,
    agent_id: Optional[str],
    user: Optional[Mapping[str, Any]],
    prompt_hash: Optional[str],
    finished: bool = True,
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
            finished=finished,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: execution log skipped: %s", exc)


async def _best_effort_execution_update(execution_id: str, *, status: str) -> None:
    try:
        from app.services.app_center.catalog_store import update_execution_finished

        await update_execution_finished(execution_id, status=status)
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: execution update skipped: %s", exc)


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


async def _run_invoke_job(
    *,
    execution_id: str,
    app_id: str,
    agent_id: str,
    prompt: str,
    prompt_hash: str,
    user: Optional[Mapping[str, Any]],
    timeout: float,
) -> None:
    uid = _user_id_int(user)
    base = {
        "execution_id": execution_id,
        "app_id": app_id,
        "agent_id": agent_id,
        "user_id": uid,
        "status": "running",
        "ok": False,
    }
    await put_invoke_result(execution_id, base)

    try:
        run = await asyncio.wait_for(
            run_app_agent(
                agent_id=agent_id,
                prompt=prompt,
                user_info=user or {},
                app_id=app_id,
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        await AppCenterAuditService.log(
            app_id=app_id,
            action="invoke",
            user=user,
            status_code=504,
            error_message="invoke_timeout",
            detail={"timeout_seconds": timeout, "agent_id": agent_id, "execution_id": execution_id},
        )
        await _best_effort_execution_update(execution_id, status="timeout")
        await put_invoke_result(
            execution_id,
            {
                **base,
                "status": "timeout",
                "ok": False,
                "error_code": "invoke_timeout",
                "message": "Agent 执行超时，请稍后查询结果",
                "outcome": {"state": "cancelled", "error": "invoke_timeout"},
            },
        )
        return

    status = str(run.get("status") or "success")
    conversation_id = run.get("conversation_id")
    trace_id = run.get("trace_id") or ""
    if status not in ("success", "ok", "done", "completed"):
        await AppCenterAuditService.log(
            app_id=app_id,
            action="invoke",
            user=user,
            status_code=502,
            error_message="agent_not_ready",
            detail={"status": status, "agent_id": agent_id, "execution_id": execution_id},
        )
        final_status = "awaiting" if "awaiting" in status else "failed"
        await _best_effort_execution_update(execution_id, status=final_status)
        await put_invoke_result(
            execution_id,
            {
                **base,
                "status": final_status,
                "ok": False,
                "error_code": "agent_not_ready",
                "message": f"Agent 未完成可用结果（status={status}）",
                "agent_status": status,
                "content": run.get("content") or "",
                "trace_id": trace_id or None,
                "conversation_id": conversation_id,
                "outcome": {
                    "state": _outcome_state(final_status),
                    "error": "agent_not_ready",
                    "agent_status": status,
                },
            },
        )
        return

    await AppCenterAuditService.log(
        app_id=app_id,
        action="invoke",
        user=user,
        status_code=200,
        detail={
            "agent_id": agent_id,
            "execution_id": execution_id,
            "status": status,
            "has_prompt": bool(prompt),
            "trace_id": trace_id or None,
            "conversation_id": conversation_id,
        },
    )
    await _best_effort_execution_update(execution_id, status="success")
    await put_invoke_result(
        execution_id,
        {
            **base,
            "status": "success",
            "ok": True,
            "content": run.get("content") or "",
            "trace_id": trace_id or None,
            "conversation_id": conversation_id,
            "outcome": {"state": "done", "summary": (run.get("content") or "")[:500]},
        },
    )


async def invoke_app_channel2(
    user: Optional[Mapping[str, Any]],
    app_id: str,
    *,
    prompt: Optional[str] = None,
    agent_id: Optional[str] = None,
) -> Dict[str, Any]:
    """门禁通过后异步启动 Agent；立即返回 ``pending`` + ``execution_id``。"""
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

    resolved_agent_id = (agent_id or "").strip() or str(record.bound_agent_id)
    text = (prompt or "").strip() or (
        DEFAULT_EXPENSE_PROMPT if app_id == "expense" else "请基于当前应用上下文给出简要分析。"
    )
    phash = _prompt_hash(text)
    timeout = _invoke_timeout_seconds(record)
    execution_id = f"app-exec-{uuid.uuid4().hex}"
    uid = _user_id_int(user)

    await put_invoke_result(
        execution_id,
        {
            "execution_id": execution_id,
            "app_id": app_id,
            "agent_id": resolved_agent_id,
            "user_id": uid,
            "status": "pending",
            "ok": False,
            "outcome": {"state": "queued"},
        },
    )
    await _best_effort_execution_log(
        execution_id=execution_id,
        app_id=app_id,
        status="pending",
        agent_id=resolved_agent_id,
        user=user,
        prompt_hash=phash,
        finished=False,
    )

    _schedule_invoke_job(
        _run_invoke_job(
            execution_id=execution_id,
            app_id=app_id,
            agent_id=resolved_agent_id,
            prompt=text,
            prompt_hash=phash,
            user=dict(user) if user else None,
            timeout=timeout,
        )
    )

    await AppCenterAuditService.log(
        app_id=app_id,
        action="invoke",
        user=user,
        status_code=202,
        detail={
            "agent_id": resolved_agent_id,
            "execution_id": execution_id,
            "status": "pending",
            "has_prompt": bool((prompt or "").strip()),
        },
    )

    return {
        "ok": True,
        "app_id": app_id,
        "agent_id": resolved_agent_id,
        "status": "pending",
        "execution_id": execution_id,
        "outcome": {"state": "queued"},
    }


async def get_invoke_outcome(
    user: Optional[Mapping[str, Any]],
    execution_id: str,
    *,
    app_id: Optional[str] = None,
) -> Dict[str, Any]:
    """查询异步 invoke 结果（对齐事件 outcome 的 state 字段）。"""
    eid = (execution_id or "").strip()
    if not eid:
        raise AppCenterGateError(
            code="unknown_execution",
            message="execution_id 无效",
            http_status=404,
        )
    payload = await get_invoke_result_payload(eid)
    if payload is None:
        raise AppCenterGateError(
            code="unknown_execution",
            message="执行记录不存在或已过期",
            http_status=404,
        )

    if app_id and str(payload.get("app_id") or "") != str(app_id).strip():
        raise AppCenterGateError(
            code="unknown_execution",
            message="执行记录与应用不匹配",
            http_status=404,
        )

    owner = payload.get("user_id")
    uid = _user_id_int(user)
    if owner is not None and uid is not None and int(owner) != int(uid) and not _is_admin(user):
        raise AppCenterGateError(
            code="forbidden",
            message="无权查看该执行",
            http_status=403,
        )

    status = str(payload.get("status") or "pending")
    outcome = payload.get("outcome")
    if not isinstance(outcome, dict):
        outcome = {"state": _outcome_state(status)}

    return {
        "ok": bool(payload.get("ok")) if status in _TERMINAL else False,
        "app_id": payload.get("app_id"),
        "agent_id": payload.get("agent_id"),
        "status": status,
        "execution_id": eid,
        "content": payload.get("content") or "",
        "trace_id": payload.get("trace_id"),
        "conversation_id": payload.get("conversation_id"),
        "error_code": payload.get("error_code"),
        "message": payload.get("message"),
        "outcome": outcome,
    }
