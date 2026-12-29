from typing import List, Dict, Any, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import case, func, select

from app.core.orm import get_db_session
from app.core.dependencies import require_api_key
from app.schemas.task import (
    TaskCreate,
    TaskUpdate,
    TaskResponse,
    TaskLogResponse,
    TaskExecutionHistoryItem,
)
from app.services.task_center_service import TaskCenterService
from app.schemas.response import StandardResponse, ListResponse
from app.models.saved_report import PortalSavedReport, PortalSavedReportRun, PortalSavedReportSubscription
from app.models.task import AgentScheduledTask
from app.models.user import User
from app.services.resource_scope_normalizer import (
    has_any_resource,
    normalize_resource_scope_for_user,
)
from app.services.platform_timezone import to_naive_platform_datetime
from app.services.task_execution_options import (
    VALID_APPROVAL_MODES,
    normalize_reasoning_effort,
    normalize_requires_tool_execution,
    normalize_temperature,
    normalize_thinking_enable,
)

router = APIRouter()


async def _task_owner_info(db: AsyncSession, owner_user_id: Any) -> Dict[str, Any]:
    """任务按所有者身份执行，资源范围也必须按所有者的授权目录校验。"""
    try:
        parsed_user_id = int(owner_user_id)
    except (TypeError, ValueError):
        parsed_user_id = owner_user_id
    owner = (await db.execute(select(User).where(User.id == parsed_user_id))).scalar_one_or_none()
    if owner is None:
        raise HTTPException(status_code=404, detail="任务所有者不存在")
    return {
        "user_id": owner.id,
        "user_name": owner.user_name,
        "real_name": owner.real_name,
        "role": owner.role,
    }


async def _ensure_agent_selectable(
    db: AsyncSession,
    user_info: Dict[str, Any],
    agent_id: Any,
) -> None:
    """定时任务只能绑定「存在 + 已启用 + 当前用户有权使用」的智能体。

    任务按所有者身份执行，入口不校验时，普通用户可直接调 API 绑定别人的私有
    智能体或已停用智能体，把任务变成越权执行入口（前端下拉只是第一道防线）。
    """
    from app.models.agent import AIAgent
    from app.services.ai.agent_manager import AgentManagerService

    key = str(agent_id or "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="agent_id 不能为空")

    agent = await db.get(AIAgent, key)
    if agent is None:
        raise HTTPException(status_code=404, detail="智能体不存在")
    if not agent.is_enabled:
        raise HTTPException(status_code=400, detail="智能体已停用，无法绑定定时任务")

    if user_info.get("role") == "admin":
        return

    allowed = await AgentManagerService.list_allowed_agents(db, user=user_info)
    if key not in {item.id for item in allowed}:
        raise HTTPException(status_code=403, detail="无权使用该智能体")


# 任务约束指令会进入 system prompt，必须限制体量：超限直接拒绝保存，
# 不做静默截断——否则用户会误以为约束已完整生效。
TASK_CONSTRAINTS_MAX_CHARS = 2000


async def _sanitize_task_config(
    db: AsyncSession,
    owner_info: Dict[str, Any],
    config: Any,
    *,
    existing_config: Any = None,
) -> Any:
    """收敛资源范围，并只保留合法的任务级模型思考与温度覆盖值。"""
    if not isinstance(config, dict):
        return config
    sanitized = dict(config)
    # PATCH 的 config 是整包替换。新客户端或外部脚本省略 approval_mode 时，
    # 不能把库里已有的 ask/deny 静默删掉后落到最松的新默认 unattended；
    # 只有本次显式提交 null / 空串才按「未填」语义删除该键。
    if (
        "approval_mode" not in sanitized
        and isinstance(existing_config, dict)
        and "approval_mode" in existing_config
    ):
        existing_mode = existing_config.get("approval_mode")
        if not (
            existing_mode is None
            or (isinstance(existing_mode, str) and not existing_mode.strip())
        ):
            sanitized["approval_mode"] = existing_mode
    if "approval_mode" in sanitized:
        raw_approval_mode = sanitized.get("approval_mode")
        if raw_approval_mode is None or (
            isinstance(raw_approval_mode, str) and not raw_approval_mode.strip()
        ):
            sanitized.pop("approval_mode", None)
        elif isinstance(raw_approval_mode, str) and raw_approval_mode.strip().lower() in VALID_APPROVAL_MODES:
            sanitized["approval_mode"] = raw_approval_mode.strip().lower()
        else:
            # 兼容历史老脏任务整包 PATCH：仅当库中原先就存着完全相同的非法脏值
            # （用户本次未修改 approval_mode）时安全收敛为 "ask"；新建或主动提交新非法值仍严格 400。
            is_unchanged_legacy_dirty = (
                isinstance(existing_config, dict)
                and "approval_mode" in existing_config
                and type(existing_config.get("approval_mode")) is type(raw_approval_mode)
                and existing_config.get("approval_mode") == raw_approval_mode
            )
            if is_unchanged_legacy_dirty:
                sanitized["approval_mode"] = "ask"
            else:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"无效的审批模式 approval_mode: {raw_approval_mode!r}，"
                        f"仅支持: {', '.join(sorted(VALID_APPROVAL_MODES))}"
                    ),
                )
    if "task_constraints" in sanitized:
        raw_constraints = sanitized.get("task_constraints")
        constraints = str(raw_constraints).strip() if raw_constraints is not None else ""
        if not constraints:
            sanitized.pop("task_constraints", None)
        elif len(constraints) > TASK_CONSTRAINTS_MAX_CHARS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"任务约束指令最多 {TASK_CONSTRAINTS_MAX_CHARS} 个字符，"
                    f"当前 {len(constraints)} 个"
                ),
            )
        else:
            sanitized["task_constraints"] = constraints
    if "thinking_enable" in sanitized:
        thinking_enable = normalize_thinking_enable(sanitized.get("thinking_enable"))
        if thinking_enable is None:
            sanitized.pop("thinking_enable", None)
        else:
            sanitized["thinking_enable"] = thinking_enable
            if thinking_enable is False:
                sanitized.pop("reasoning_effort", None)
    if "reasoning_effort" in sanitized:
        reasoning_effort = normalize_reasoning_effort(sanitized.get("reasoning_effort"))
        if reasoning_effort is None:
            sanitized.pop("reasoning_effort", None)
        else:
            sanitized["reasoning_effort"] = reasoning_effort
    if "notification_channel_groups" in sanitized:
        # 任务级「发到哪个群」。只做结构归一（合法渠道 + 正整数），不在这里查库
        # 校验群是否还存在：群被删是随时可能发生的运行期事实，投递时会用
        # resolve_channel 复核，并在失效时降级发默认群且留痕。
        from app.services.task_notification_channels import normalize_channel_groups

        groups = normalize_channel_groups(sanitized.get("notification_channel_groups"))
        if groups:
            sanitized["notification_channel_groups"] = groups
        else:
            sanitized.pop("notification_channel_groups", None)
    if "temperature" in sanitized:
        temperature = normalize_temperature(sanitized.get("temperature"))
        if temperature is None:
            sanitized.pop("temperature", None)
        else:
            sanitized["temperature"] = temperature
    if "requires_tool_execution" in sanitized:
        requires_tool = normalize_requires_tool_execution(sanitized.get("requires_tool_execution"))
        if requires_tool is None:
            sanitized.pop("requires_tool_execution", None)
        else:
            sanitized["requires_tool_execution"] = requires_tool
    if "resource_scope" not in sanitized:
        return sanitized
    normalized = await normalize_resource_scope_for_user(
        db, owner_info, sanitized.get("resource_scope") or {}
    )
    if has_any_resource(normalized) or normalized.get("project_name"):
        sanitized["resource_scope"] = normalized
    else:
        sanitized.pop("resource_scope", None)
    return sanitized


@router.post("/", response_model=StandardResponse[TaskResponse])
async def create_task(
    task_in: TaskCreate,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Create a new scheduled task.
    """
    raw_user_id = user_info.get("user_id") or user_info.get("id")
    user_id = int(raw_user_id) if raw_user_id is not None else None
    await _ensure_agent_selectable(db, user_info, task_in.agent_id)
    owner_info = await _task_owner_info(db, user_id)
    config = await _sanitize_task_config(db, owner_info, task_in.config)
    try:
        task = await TaskCenterService.create_task(
            db, user_id, task_in.name, task_in.agent_id, task_in.cron_expr, task_in.prompt, source="web", config=config
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StandardResponse(data=TaskResponse.from_orm(task))

@router.get("/", response_model=StandardResponse[List[TaskResponse]])
async def list_tasks(
    mine_only: bool = Query(default=False, description="仅查询当前用户自己创建的定时任务"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """
    List all scheduled tasks for the current user.
    """
    raw_user_id = user_info.get("user_id") or user_info.get("id")
    user_id = int(raw_user_id) if raw_user_id is not None else None
    only_mine = mine_only is True
    if only_mine and user_id is None:
        return StandardResponse(data=[])
    is_admin = False if only_mine else (user_info.get("role") == "admin")
    tasks = await TaskCenterService.list_tasks(db, user_id, is_admin)
    return StandardResponse(data=[TaskResponse.from_orm(t) for t in tasks])


def _extract_user_id(user_info: Dict[str, Any]) -> int:
    raw = user_info.get("user_id") if user_info.get("user_id") is not None else user_info.get("id")
    if raw is None:
        raise HTTPException(status_code=401, detail="无法识别当前用户")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="用户标识格式无效") from exc


@router.get("/report-subscriptions")
async def list_report_subscriptions(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = _extract_user_id(user_info)
    stmt = (
        select(PortalSavedReportSubscription, PortalSavedReport, User)
        .join(PortalSavedReport, PortalSavedReport.id == PortalSavedReportSubscription.report_id)
        .join(User, User.id == PortalSavedReportSubscription.user_id)
    )
    if user_info.get("role") != "admin":
        stmt = stmt.where(PortalSavedReportSubscription.user_id == user_id)
    rows = (await db.execute(stmt.order_by(PortalSavedReportSubscription.created_at.desc()))).all()
    from app.services.ai.scheduler_service import scheduler_service

    # 一次性 GROUP BY + CASE WHEN 聚合：消除 N+1 查询，且兼容 PostgreSQL（PG 不支持 SUM(boolean)）。
    counts_by_sub: Dict[int, tuple[int, int, int]] = {}
    sub_ids = [int(subscription.id) for subscription, _, _ in rows]
    if sub_ids:
        agg_stmt = (
            select(
                PortalSavedReportRun.task_id,
                func.count(PortalSavedReportRun.id),
                func.sum(case((PortalSavedReportRun.status == "success", 1), else_=0)),
                func.sum(case((PortalSavedReportRun.status == "error", 1), else_=0)),
            )
            .where(PortalSavedReportRun.task_id.in_(sub_ids))
            .group_by(PortalSavedReportRun.task_id)
        )
        for tid, total_c, ok_c, err_c in (await db.execute(agg_stmt)).all():
            if tid is not None:
                counts_by_sub[int(tid)] = (
                    int(total_c or 0),
                    int(ok_c or 0),
                    int(err_c or 0),
                )

    items = []
    for subscription, report, owner in rows:
        trigger_count, success_count, failure_count = counts_by_sub.get(
            int(subscription.id), (0, 0, 0)
        )
        items.append({
            "id": -int(subscription.id),
            "subscription_id": int(subscription.id),
            "task_type": "saved_report",
            "name": report.title,
            "user_id": int(subscription.user_id),
            "creator_name": owner.real_name or owner.user_name,
            "agent_id": "saved_report",
            "agent_name": "黄金报表",
            "conversation_id": "",
            "source": "saved_report",
            "cron_expr": subscription.cron_expr,
            "prompt": report.description or f"定时运行黄金报表：{report.title}",
            "status": 1 if subscription.status == "active" else 0,
            "run_count": success_count,
            "trigger_count": trigger_count,
            "success_count": success_count,
            "failure_count": failure_count,
            "skipped_count": 0,
            "consecutive_failures": int(subscription.consecutive_failures or 0),
            "health_status": "error" if subscription.status == "error" else ("warning" if subscription.consecutive_failures else ("healthy" if success_count else "unknown")),
            "last_status": "error" if subscription.last_error else ("success" if subscription.last_run_id else None),
            "last_error": subscription.last_error,
            "last_attempt_at": subscription.last_run_at.isoformat() if subscription.last_run_at else None,
            "last_run_at": subscription.last_run_at,
            "last_run_id": str(subscription.last_run_id) if subscription.last_run_id else None,
            "next_run_at": scheduler_service.get_saved_report_subscription_next_run_time(
                subscription.id,
                cron_expr=subscription.cron_expr,
                status=subscription.status,
                timezone_name=subscription.timezone,
            ) or subscription.next_run_at,
            "created_at": subscription.created_at,
            "updated_at": subscription.updated_at,
            "report_id": report.id,
        })
    return StandardResponse(data=items)


async def _owned_report_subscription(db: AsyncSession, subscription_id: int, user_info: Dict[str, Any]):
    row = (await db.execute(select(PortalSavedReportSubscription).where(
        PortalSavedReportSubscription.id == subscription_id
    ))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="报表订阅不存在")
    if user_info.get("role") == "admin":
        return row
    if int(row.user_id) != _extract_user_id(user_info):
        raise HTTPException(status_code=403, detail="只有订阅所有者可以执行此操作")
    return row


@router.patch("/report-subscriptions/{subscription_id}/status")
async def update_report_subscription_status(subscription_id: int, payload: Dict[str, Any],
                                            user_info=Depends(require_api_key), db: AsyncSession = Depends(get_db_session)):
    row = await _owned_report_subscription(db, subscription_id, user_info)
    row.status = "active" if bool(payload.get("active")) else "paused"
    from app.services.ai.scheduler_service import scheduler_service
    if row.status == "active":
        await scheduler_service.upsert_saved_report_subscription(row)
        row.next_run_at = to_naive_platform_datetime(
            scheduler_service.get_saved_report_subscription_next_run_time(
                row.id,
                cron_expr=row.cron_expr,
                status=row.status,
                timezone_name=row.timezone,
            )
        )
    else:
        await scheduler_service.remove_saved_report_subscription(row.id)
        row.next_run_at = None
    await db.flush()
    return StandardResponse(data={"success": True, "status": row.status})


@router.post("/report-subscriptions/{subscription_id}/run")
async def run_report_subscription(subscription_id: int, user_info=Depends(require_api_key), db: AsyncSession = Depends(get_db_session)):
    await _owned_report_subscription(db, subscription_id, user_info)
    from app.services.ai.scheduler_service import _saved_report_subscription_wrapper, spawn_background_task
    spawn_background_task(
        _saved_report_subscription_wrapper(subscription_id, is_manual=True),
        label=f"manual_saved_report_subscription_{subscription_id}",
    )
    return StandardResponse(data={"message": "报表订阅已触发"})


@router.delete("/report-subscriptions/{subscription_id}")
async def delete_report_subscription(subscription_id: int, user_info=Depends(require_api_key), db: AsyncSession = Depends(get_db_session)):
    row = await _owned_report_subscription(db, subscription_id, user_info)
    from app.services.ai.scheduler_service import scheduler_service
    await scheduler_service.remove_saved_report_subscription(row.id)
    await db.delete(row)
    await db.flush()
    return StandardResponse(data={"success": True})


@router.get(
    "/execution-history",
    response_model=StandardResponse[ListResponse[TaskExecutionHistoryItem]],
    summary="任务执行记录（管理员看全部，普通用户仅看自己的）",
)
async def list_execution_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Optional[str] = Query(None, description="执行状态，如 success / failed"),
    task_id: Optional[int] = Query(None, description="限定某个定时任务"),
    q: Optional[str] = Query(None, description="关键词：任务名/创建人/摘要/Trace"),
    start_at: Optional[datetime] = Query(None, description="开始时间（含）"),
    end_at: Optional[datetime] = Query(None, description="结束时间（含）"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    is_admin = user_info.get("role") == "admin"
    raw_user_id = user_info.get("user_id") or user_info.get("id")
    owner_user_id = int(raw_user_id) if raw_user_id is not None and not is_admin else None
    items, total = await TaskCenterService.list_execution_history(
        db,
        page=page,
        page_size=page_size,
        status=status,
        task_id=task_id,
        q=q,
        start_at=start_at,
        end_at=end_at,
        owner_user_id=owner_user_id,
        is_admin=is_admin,
    )
    return StandardResponse(
        data=ListResponse(
            items=[TaskExecutionHistoryItem.model_validate(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


def _check_task_ownership(task: AgentScheduledTask, user_info: Dict[str, Any]) -> None:
    if user_info.get("role") == "admin":
        return
    raw_user_id = user_info.get("user_id") or user_info.get("id")
    if raw_user_id is None or int(task.user_id) != int(raw_user_id):
        raise HTTPException(status_code=403, detail="Permission denied")


@router.get("/{task_id}", response_model=StandardResponse[TaskResponse])
async def get_task(
    task_id: int,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get task details.
    """
    task = await TaskCenterService.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    _check_task_ownership(task, user_info)
    return StandardResponse(data=TaskResponse.from_orm(task))

@router.patch("/{task_id}", response_model=StandardResponse[TaskResponse])
async def update_task(
    task_id: int,
    task_in: TaskUpdate,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Update a task definition or status.
    """
    task = await TaskCenterService.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    _check_task_ownership(task, user_info)

    payload = task_in.model_dump(exclude_unset=True)
    agent_changed = bool(payload.get("agent_id")) and payload["agent_id"] != task.agent_id
    owner_info: Dict[str, Any] = {}
    if agent_changed or "config" in payload:
        owner_info = await _task_owner_info(db, task.user_id)
    if agent_changed:
        # 任务按所有者身份执行：改绑校验必须看 owner 的权限，而不是当前操作人
        await _ensure_agent_selectable(db, owner_info, payload["agent_id"])
    preserve_missing_approval_mode = True
    if "config" in payload:
        raw_config = payload["config"]
        if raw_config is None:
            preserve_missing_approval_mode = False
        elif isinstance(raw_config, dict) and "approval_mode" in raw_config:
            raw_mode = raw_config.get("approval_mode")
            if raw_mode is None or (
                isinstance(raw_mode, str) and not raw_mode.strip()
            ):
                # 显式提交空值才允许服务层按“未填”删除旧档；省略字段时
                # 服务层会保留 existing 中的 approval_mode。
                preserve_missing_approval_mode = False
        payload["config"] = await _sanitize_task_config(
            db,
            owner_info,
            payload["config"],
            existing_config=task.config,
        )

    try:
        updated = await TaskCenterService.update_task(
            db,
            task_id,
            payload,
            preserve_missing_approval_mode=preserve_missing_approval_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StandardResponse(data=TaskResponse.from_orm(updated))

@router.delete("/{task_id}", response_model=StandardResponse[Dict[str, bool]])
async def delete_task(
    task_id: int,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Delete a scheduled task.
    """
    task = await TaskCenterService.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    _check_task_ownership(task, user_info)
        
    await TaskCenterService.delete_task(db, task_id)
    return StandardResponse(data={"success": True})

@router.post("/{task_id}/run", response_model=StandardResponse[Dict[str, str]])
async def run_task_immediately(
    task_id: int,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Manually trigger a task execution now.
    """
    from app.services.ai.scheduler_service import scheduler_service, spawn_background_task
    
    task = await TaskCenterService.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    _check_task_ownership(task, user_info)
    
    # Trigger async（保活强引用 + 异常日志）
    spawn_background_task(
        scheduler_service.run_task(task_id, is_manual=True),
        label=f"manual_task_{task_id}",
    )
    
    return StandardResponse(data={"message": "Task triggered successfully"})

@router.get("/{task_id}/logs", response_model=StandardResponse[ListResponse[TaskLogResponse]])
async def get_task_logs(
    task_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get execution history for a specific task.
    """
    task = await TaskCenterService.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    _check_task_ownership(task, user_info)
        
    logs, total = await TaskCenterService.get_task_logs(db, task_id, page, page_size)
    items = [TaskLogResponse.from_orm(l) for l in logs]
    
    return StandardResponse(data=ListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size
    ))
