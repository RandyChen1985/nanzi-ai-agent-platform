"""场景 App 通道②调用（只读样板 / 通用 invoke）。"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Mapping, Optional

from app.services.app_center.catalog import AppRecord
from app.services.app_center.runtime import AppCenterGateError, assert_app_callable


DEFAULT_EXPENSE_PROMPT = (
    "你是费用分析助手。请基于平台已绑定的数据能力，给出一份简短的费用概览与异常提示"
    "（只读分析，不要声称已写入任何业务系统）。若缺少真实数据，请明确说明假设与局限。"
)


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
) -> Dict[str, Any]:
    """门禁通过后调用绑定 Agent；返回可追溯字段。"""
    record: AppRecord = assert_app_callable(
        user,
        app_id,
        require_agent_binding=True,
    )
    text = (prompt or "").strip() or (
        DEFAULT_EXPENSE_PROMPT if app_id == "expense" else "请基于当前应用上下文给出简要分析。"
    )
    run = await run_app_agent(
        agent_id=str(record.bound_agent_id),
        prompt=text,
        user_info=user or {},
        app_id=app_id,
    )
    status = str(run.get("status") or "success")
    if status not in ("success", "ok", "done", "completed"):
        # awaiting_* / error 等不得伪装成功
        raise AppCenterGateError(
            code="agent_not_ready",
            message=f"Agent 未完成可用结果（status={status}）",
            http_status=502,
        )

    conversation_id = run.get("conversation_id")
    trace_id = run.get("trace_id") or ""
    execution_id = str(trace_id or conversation_id or "")
    return {
        "ok": True,
        "app_id": app_id,
        "agent_id": record.bound_agent_id,
        "status": status,
        "content": run.get("content") or "",
        "trace_id": trace_id or None,
        "conversation_id": conversation_id,
        "execution_id": execution_id,
    }
