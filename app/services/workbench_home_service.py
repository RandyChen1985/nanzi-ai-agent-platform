from __future__ import annotations

from datetime import datetime, timezone
import inspect
import logging
from typing import Any, Dict, Iterable, List, Mapping, Sequence

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession


logger = logging.getLogger(__name__)


SOURCE_NAMES = (
    "notifications",
    "tasks",
    "reports",
    "artifacts",
    "conversations",
    "agents",
    "scenarios",
    "running",
)

PERSONAL_RESOURCE_DEFS = (
    # 前两项是资源入口：打开工作台最想先看到「我有什么能用」，
    # 所以排在记忆/Token 这些过程性数据之前。
    {"key": "knowledge", "label": "我的知识库", "unit": "个", "tab": "square"},
    {"key": "datasets", "label": "我的数据集", "unit": "个", "tab": "square"},
    {"key": "memory", "label": "我的记忆", "unit": "条", "tab": "memory"},
    {"key": "tokens", "label": "我的 Token", "unit": "本月", "tab": "tokens"},
    {"key": "data", "label": "我的数据门户", "unit": "份报表", "tab": "data"},
    {"key": "skills", "label": "我的技能", "unit": "个", "tab": "skills"},
    {"key": "mcp", "label": "我的 MCP", "unit": "个服务", "tab": "mcp"},
    {"key": "tasks", "label": "我的任务", "unit": "个", "tab": "tasks"},
    {"key": "inbox", "label": "我的站内消息", "unit": "条未读", "tab": "inbox"},
)

SEVERITY_ORDER = {"critical": 3, "warning": 2, "info": 1}

ARTIFACT_TYPE_LABELS = {
    "word": "Word 文档",
    "excel": "Excel 表格",
    "export": "导出文件",
    "document": "文档",
    "doc": "文档",
    "markdown": "Markdown 文档",
    "md": "Markdown 文档",
    "txt": "文本文件",
}


def _item_value(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _notification_payload(item: Any) -> Dict[str, Any]:
    raw = _item_value(item, "payload", {})
    return raw if isinstance(raw, dict) else {}


def normalize_notifications(notifications: Iterable[Any]) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for item in notifications:
        if bool(_item_value(item, "is_read", False)) or _item_value(item, "read_at") is not None:
            continue
        notification_type = str(
            _item_value(
                item,
                "notification_type",
                _item_value(item, "type", _item_value(item, "category", "")),
            )
            or ""
        ).lower()
        payload = _notification_payload(item) or (
            _item_value(item, "meta_info", {})
            if isinstance(_item_value(item, "meta_info", {}), dict)
            else {}
        )
        level = str(_item_value(item, "level", payload.get("severity") or "info")).lower()
        resource_type = str(_item_value(item, "resource_type", "") or "")
        task_failed = notification_type in {"task_failed", "task_failure", "scheduled_task_failed"} or (
            resource_type == "scheduled_task" and level in {"error", "critical"}
        )
        report_run = resource_type == "saved_report_run"
        action = (
            "open_task_log"
            if task_failed
            else "open_report"
            if report_run and level in {"error", "critical"}
            else "open_digest"
            if report_run
            else str(payload.get("action") or "open_notification")
        )
        if action not in {"open_task_log", "open_digest", "open_report", "open_conversation"}:
            continue
        target = {
            key: payload[key]
            for key in ("task_id", "run_id", "trace_id", "report_id", "conversation_id", "agent_id")
            if payload.get(key) is not None
        }
        resource_id = _item_value(item, "resource_id")
        if report_run and resource_id is not None:
            target["run_id"] = str(resource_id)
        if task_failed and "task_id" not in target and resource_id is not None and str(resource_id).strip():
            target["task_id"] = str(resource_id)
        created_at = _item_value(item, "created_at")
        normalized.append(
            {
                "id": f"notification:{_item_value(item, 'id')}",
                "business_key": str(payload.get("business_key") or f"notification:{_item_value(item, 'id')}"),
                "type": notification_type or "notification",
                "title": str(_item_value(item, "title", "待处理事项")),
                "subtitle": str(payload.get("subtitle") or "站内通知"),
                "occurred_at": created_at.isoformat() if isinstance(created_at, datetime) else str(created_at or ""),
                "status": "failed" if task_failed else str(payload.get("status") or "unread"),
                "severity": "critical" if task_failed or level in {"error", "critical"} else ("warning" if level == "warning" else "info"),
                "action": action,
                "target": target,
            }
        )
    return normalized


def _dedupe(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    seen = set()
    for item in items:
        key = str(item.get("business_key") or item.get("id") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(dict(item))
    return result


def _sort_limit(
    items: Iterable[Dict[str, Any]],
    *,
    limit: int,
    severity_first: bool = False,
) -> List[Dict[str, Any]]:
    def key(item: Dict[str, Any]):
        occurred_at = str(item.get("occurred_at") or "")
        if severity_first:
            return (SEVERITY_ORDER.get(str(item.get("severity") or "info"), 0), occurred_at)
        return (occurred_at,)

    return sorted(_dedupe(items), key=key, reverse=True)[:limit]


def _dedupe_conversations(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep the newest workbench row for each conversation target."""
    latest: Dict[str, Dict[str, Any]] = {}
    without_target: List[Dict[str, Any]] = []
    for item in items:
        target = item.get("target") or {}
        conversation_id = target.get("conversation_id") or item.get("conversation_id")
        if not conversation_id:
            without_target.append(dict(item))
            continue

        key = str(conversation_id)
        current = latest.get(key)
        occurred_at = str(item.get("occurred_at") or "")
        current_occurred_at = str((current or {}).get("occurred_at") or "")
        if current is None or occurred_at > current_occurred_at:
            latest[key] = dict(item)

    return [*without_target, *latest.values()]


def _next_scheduled(task_items: Sequence[Dict[str, Any]]) -> Dict[str, Any] | None:
    scheduled = [
        item
        for item in task_items
        if item.get("next_run_at") and item.get("status") != "stopped"
    ]
    return min(scheduled, key=lambda item: str(item.get("next_run_at"))) if scheduled else None


def _complete_source_status(source_status: Mapping[str, str]) -> Dict[str, str]:
    return {name: str(source_status.get(name) or "empty") for name in SOURCE_NAMES}


def _normalize_personal_resources(
    personal_resources: Sequence[Mapping[str, Any]] | None = None,
) -> List[Dict[str, Any]]:
    by_key = {
        str(item.get("key")): dict(item)
        for item in (personal_resources or [])
        if isinstance(item, Mapping) and item.get("key")
    }
    normalized: List[Dict[str, Any]] = []
    for spec in PERSONAL_RESOURCE_DEFS:
        raw = by_key.get(spec["key"], {})
        value = raw.get("value")
        try:
            numeric = int(value) if value is not None else 0
        except (TypeError, ValueError):
            numeric = 0
        status = str(raw.get("status") or ("ok" if numeric > 0 else "empty"))
        if status not in {"ok", "empty", "error"}:
            status = "empty"
        normalized.append(
            {
                "key": spec["key"],
                "label": str(raw.get("label") or spec["label"]),
                "value": numeric,
                "unit": str(raw.get("unit") or spec["unit"]),
                "tab": str(raw.get("tab") or spec["tab"]),
                "status": status,
            }
        )
    return normalized


def build_workbench_payload(
    *,
    now: datetime,
    notifications: Sequence[Any],
    task_items: Sequence[Dict[str, Any]],
    report_items: Sequence[Dict[str, Any]],
    conversation_items: Sequence[Dict[str, Any]],
    agent_items: Sequence[Dict[str, Any]],
    scenario_items: Sequence[Dict[str, Any]],
    source_status: Mapping[str, str],
    running_items: Sequence[Dict[str, Any]] = (),
    personal_resources: Sequence[Mapping[str, Any]] = (),
    recent_task_run_items: Sequence[Dict[str, Any]] = (),
    artifact_items: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    attention = normalize_notifications(notifications)
    attention.extend(item for item in task_items if item.get("needs_attention"))
    attention = _sort_limit(attention, limit=5, severity_first=True)
    latest_results = _sort_limit([*report_items, *artifact_items], limit=4)
    resume_items = _sort_limit(_dedupe_conversations(conversation_items), limit=4)
    # 最近任务列：执行历史，不是任务配置列表
    recent_tasks = _sort_limit(recent_task_run_items, limit=4)
    running = _sort_limit(running_items, limit=8)
    has_history = bool(attention or latest_results or resume_items or recent_tasks or running)
    mode = "active" if attention else ("quiet" if has_history else "new_user")

    return {
        "mode": mode,
        "attention": attention,
        "latest_results": latest_results,
        "resume_items": resume_items,
        "recent_tasks": recent_tasks,
        "favorite_agents": list(agent_items[:6]),
        "recommended_scenarios": [
            item for item in scenario_items if item.get("available", True)
        ][:4],
        "running_items": running,
        "next_scheduled_item": _next_scheduled(task_items),
        "personal_resources": _normalize_personal_resources(personal_resources),
        "source_status": _complete_source_status(source_status),
        "generated_at": now.isoformat(),
    }


def _status(items: Sequence[Any]) -> str:
    return "ok" if items else "empty"


def _try_savepoint(db: Any):
    """兼容真实 AsyncSession 与测试假 Session；跳过 AsyncMock 等协程替身。"""
    if db is None:
        return None
    begin_nested = getattr(db, "begin_nested", None)
    if not callable(begin_nested) or inspect.iscoroutinefunction(begin_nested):
        return None
    candidate = begin_nested()
    if inspect.isawaitable(candidate) and not hasattr(candidate, "__aenter__"):
        close = getattr(candidate, "close", None)
        if callable(close):
            close()
        return None
    if hasattr(candidate, "__aenter__") and hasattr(candidate, "__aexit__"):
        return candidate
    return None


async def _safe_load(
    name: str,
    loader,
    *,
    db: AsyncSession | None = None,
) -> tuple[Any, str]:
    try:
        savepoint = _try_savepoint(db)
        if savepoint is not None:
            # PostgreSQL 下任意 SQL 报错都会把整个事务置为 aborted；用 SAVEPOINT 隔离单源查询，
            # 防止某个卡片源异常导致后续数据源全部级联失败。
            async with savepoint:
                value = loader()
                if inspect.isawaitable(value):
                    value = await value
        else:
            value = loader()
            if inspect.isawaitable(value):
                value = await value
        return value, _status(value if isinstance(value, Sequence) else [value] if value else [])
    except Exception:
        logger.warning("Workbench source %s failed", name, exc_info=True)
        return [], "error"


async def _load_notifications(db: AsyncSession, user_id: int) -> List[Any]:
    from app.services.portal_notification_service import PortalNotificationService

    return list(
        await PortalNotificationService.list_for_user(
            db, user_id, limit=20, offset=0, unread_only=True
        )
    )


async def _load_tasks(
    db: AsyncSession,
    user_id: int,
    user: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    """加载当前用户归属的定时任务（不依赖 menu:task_center，对齐个人中心「我的任务」）。"""
    from app.models.task import AgentScheduledTask

    _ = user  # 保留签名兼容调用方
    target_uid = int(user_id) if user_id is not None else 0

    result = await db.execute(
        select(AgentScheduledTask)
        .where(AgentScheduledTask.user_id == target_uid)
        .order_by(desc(AgentScheduledTask.updated_at))
        .limit(20)
    )
    items: List[Dict[str, Any]] = []
    for row in result.scalars().all():
        row_status = int(row.status or 0)
        # 执行异常从 config.task_metrics 判定：调度器从不写 status=2（死枚举），
        # 真实执行态在 metrics.last_status / health_status 里。
        raw_cfg = getattr(row, "config", None)
        cfg = raw_cfg if isinstance(raw_cfg, dict) else {}
        metrics = cfg.get("task_metrics") if isinstance(cfg.get("task_metrics"), dict) else {}
        is_active = row_status == 1
        is_failed = is_active and (
            metrics.get("last_status") == "failed"
            or metrics.get("health_status") == "error"
        )
        if is_failed:
            status_key = "failed"
            subtitle = "定时任务执行异常"
        elif is_active:
            status_key = "scheduled"  # 调度已启用，非“正在跑”
            subtitle = "定时任务 · 已启用"
        else:
            status_key = "stopped"
            subtitle = "定时任务 · 已暂停"
        occurred_ts = row.last_run_at or row.updated_at or row.created_at
        items.append(
            {
                "id": f"task:{row.id}",
                "business_key": f"task:{row.id}:status:{row.status}:{metrics.get('last_status') or '-'}",
                "type": "task_failure" if is_failed else "scheduled_task",
                "title": row.name,
                "subtitle": subtitle,
                "occurred_at": occurred_ts.isoformat() if occurred_ts else "",
                "status": status_key,
                "severity": "critical" if is_failed else "info",
                "action": "open_task_log" if is_failed else "open_task",
                "target": {"task_id": row.id, "run_id": row.last_run_id},
                "needs_attention": is_failed,
                # 已暂停任务在库里可能残留过期的 next_run_at，不能抢占「下次执行」。
                "next_run_at": row.next_run_at.isoformat() if (is_active and row.next_run_at) else None,
            }
        )
    return items


def _normalize_task_run_status(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value in {"success", "completed", "ok"}:
        return "success"
    if value in {"running", "in_progress", "processing"}:
        return "running"
    if value in {"pending", "awaiting_permission", "awaiting_external_execution"}:
        return "pending"
    if value in {"failed", "error", "rejected", "denied", "no_tool_execution"}:
        return "failed"
    return value or "success"


def _compact_workbench_text(raw: Any, *, limit: int = 48) -> str:
    """工作台卡片短文案：去掉换行/Markdown 噪声并截断。"""
    import re

    text = str(raw or "")
    text = text.replace("\r", "\n")
    text = re.sub(r"[`*_#>|]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _task_run_to_workbench_item(row: Mapping[str, Any]) -> Dict[str, Any]:
    status = _normalize_task_run_status(row.get("status"))
    created_at = row.get("created_at")
    if hasattr(created_at, "isoformat"):
        occurred_at = created_at.isoformat()
    else:
        occurred_at = str(created_at or "")
    task_name = _compact_workbench_text(row.get("task_name"), limit=36) or "任务执行"
    agent_name = _compact_workbench_text(row.get("agent_name"), limit=28)
    duration_raw = row.get("execution_time_ms")
    try:
        duration_ms = float(duration_raw) if duration_raw is not None else None
    except (TypeError, ValueError):
        duration_ms = None
    return {
        "id": f"task-run:{row.get('id')}",
        "business_key": f"task-run:{row.get('id')}",
        "type": "task_run",
        "title": task_name,
        # 仅助手名；不塞 query/summary（自动化提示词前缀雷同，截断无信息量）
        "subtitle": agent_name,
        "occurred_at": occurred_at,
        "status": status,
        "severity": "critical" if status == "failed" else "info",
        "execution_time_ms": duration_ms,
        "action": "open_task_run",
        "target": {
            key: value
            for key, value in {
                "task_id": row.get("task_id"),
                "run_id": row.get("id"),
                "trace_id": row.get("trace_id"),
            }.items()
            if value is not None
        },
    }


async def _load_recent_task_runs(
    db: AsyncSession,
    user_id: int,
    user: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    """加载当前用户最近的定时任务执行历史（工作台「最近任务」列）。"""
    from app.services.task_center_service import TaskCenterService

    _ = user
    rows, _total = await TaskCenterService.list_execution_history(
        db,
        page=1,
        page_size=8,
        owner_user_id=user_id,
        # 工作台只展示「我的」执行记录
        is_admin=False,
    )
    return [_task_run_to_workbench_item(row) for row in rows]


async def _load_portal_activity(
    db: AsyncSession,
    user_id: int,
    role_ids: Sequence[int],
    now: datetime,
) -> Dict[str, List[Dict[str, Any]]]:
    """数据门户侧的报表活动（最近产出 / 运行记录）。

    会话刻意不从门户取：门户首页「最近分析」只认 ChatBI 会话，工作台要覆盖
    全部智能体的普通对话，见 :func:`_load_conversations`。
    """
    from app.services.data_portal_home_service import DataPortalHomeService

    payload = await DataPortalHomeService.build(
        db,
        user_id=user_id,
        role_ids=role_ids,
        now=now,
        include_conversations=False,
    )
    reports: List[Dict[str, Any]] = []
    for raw in payload.get("recent_analysis", []):
        if raw.get("type") == "conversation":
            continue
        item = dict(raw)
        item["business_key"] = (
            f"report-run:{item.get('run_id')}"
            if item.get("run_id") is not None
            else f"conversation:{item.get('conversation_id')}"
        )
        item["target"] = {
            key: item[key]
            for key in ("report_id", "run_id", "conversation_id")
            if item.get(key) is not None
        }
        item["id"] = f"{item.get('type')}:{item.get('id')}"
        reports.append(item)
    return {"reports": reports}


async def _load_conversations(db: AsyncSession, user_id: int) -> List[Dict[str, Any]]:
    """工作台「最近会话」：当前用户与全部智能体的普通对话。

    与「智能助手」历史列表同语义：按会话去重、排除 task_conv_ 定时任务会话。
    """
    from app.services.workbench_conversation_service import list_recent_conversations

    return await list_recent_conversations(db, user_id=user_id)


async def _load_artifacts(db: AsyncSession, user_id: int) -> List[Dict[str, Any]]:
    """加载当前用户最近未过期的 AI 产物（聊天中生成/保存的文档与导出，附带下载链接）。"""
    from app.models.artifact import AiArtifact
    from app.services.ai.tools.generated_file_service import (
        build_artifact_token,
        build_download_url,
    )
    from app.services.app_public_url_service import get_app_public_url

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    result = await db.execute(
        select(AiArtifact)
        .where(
            AiArtifact.owner_user_id == user_id,
            AiArtifact.expires_at.isnot(None),
            AiArtifact.expires_at > now_utc,
        )
        .order_by(desc(AiArtifact.created_at))
        .limit(8)
    )
    rows = list(result.scalars().all())
    if not rows:
        return []
    try:
        public_base_url = await get_app_public_url()
    except Exception:  # noqa: BLE001
        public_base_url = ""
    items: List[Dict[str, Any]] = []
    for row in rows:
        artifact_id = str(_item_value(row, "id") or "").strip()
        expires_at = _item_value(row, "expires_at")
        if not artifact_id or not isinstance(expires_at, datetime):
            continue
        filename = str(_item_value(row, "filename") or "AI 产物")
        artifact_type = str(_item_value(row, "artifact_type") or "").strip().lower()
        type_label = ARTIFACT_TYPE_LABELS.get(artifact_type, "文件")
        token = build_artifact_token(artifact_id, expires_at)
        download_url = build_download_url(
            artifact_id, token, public_base_url=public_base_url
        )
        created_at = _item_value(row, "created_at")
        conversation_id = _item_value(row, "conversation_id")
        items.append(
            {
                "id": f"artifact:{artifact_id}",
                "business_key": f"artifact:{artifact_id}",
                "type": "artifact",
                "title": filename,
                "subtitle": f"AI 产物 · {type_label}",
                "occurred_at": (
                    created_at.isoformat()
                    if isinstance(created_at, datetime)
                    else str(created_at or "")
                ),
                "status": "success",
                "severity": "info",
                "action": "download_artifact",
                "source": "ai_artifact",
                "target": {
                    key: value
                    for key, value in {
                        "artifact_id": artifact_id,
                        "conversation_id": conversation_id,
                        "filename": filename,
                        "download_url": download_url,
                    }.items()
                    if value is not None and value != ""
                },
            }
        )
    return items


async def _load_saved_report_running_items(
    db: AsyncSession,
    user_id: int,
) -> List[Dict[str, Any]]:
    from app.models.saved_report import PortalSavedReport, PortalSavedReportRun

    result = await db.execute(
        select(PortalSavedReportRun, PortalSavedReport.title)
        .join(PortalSavedReport, PortalSavedReport.id == PortalSavedReportRun.report_id)
        .where(
            PortalSavedReportRun.user_id == user_id,
            PortalSavedReportRun.status == "running",
        )
        .order_by(desc(PortalSavedReportRun.started_at))
        .limit(10)
    )
    items: List[Dict[str, Any]] = []
    for run, title in result.all():
        started_at = run.started_at or run.finished_at
        items.append(
            {
                "id": f"saved-report-run:{run.id}",
                "business_key": f"saved-report-run:{run.id}",
                "type": "saved_report_run",
                "title": str(title or "未命名报表"),
                "subtitle": "正在生成报表",
                "occurred_at": started_at.isoformat() if started_at else "",
                "status": "running",
                "severity": "info",
                "action": "open_report",
                "source": "saved_report_run",
                "target": {"report_id": str(run.report_id), "run_id": int(run.id)},
            }
        )
    return items


async def _load_running_items(
    db: AsyncSession,
    user_id: int,
) -> tuple[List[Dict[str, Any]], str]:
    report_items, report_status = await _safe_load(
        "saved_report_runs",
        lambda: _load_saved_report_running_items(db, user_id),
        db=db,
    )
    return list(report_items or []), report_status


async def _load_agents(db: AsyncSession, user: Mapping[str, Any]) -> List[Dict[str, Any]]:
    from app.services.ai.agent_manager import AgentManagerService

    agents = await AgentManagerService.list_allowed_agents(db, user=user)
    return [
        {
            "id": str(agent.id),
            "name": str(agent.display_name or agent.name),
            "description": str(agent.description or ""),
            # 卡片头像优先用智能体自己的形象，前端未配置时回退首字
            "avatar_url": str(getattr(agent, "avatar_url", "") or ""),
            "execution_count": int(getattr(agent, "execution_count", 0) or 0),
            "action": "open_agent",
            "target": {"agent_id": str(agent.id)},
        }
        for agent in sorted(
            agents,
            key=lambda value: (
                int(getattr(value, "execution_count", 0) or 0),
                int(getattr(value, "sort_order", 0) or 0),
            ),
            reverse=True,
        )
    ]


def _load_scenarios(user: Mapping[str, Any]) -> List[Dict[str, Any]]:
    from app.services.scenario_template_service import ScenarioTemplateService

    # 与工作台 / 智能助手路由守卫同权：仅 admin 或具备 menu:ai_chat 时返回推荐场景
    menus = (user.get("permissions") or {}).get("menus") or []
    if user.get("role") != "admin" and "menu:ai_chat" not in menus:
        return []

    items: List[Dict[str, Any]] = []
    for summary in ScenarioTemplateService.list_templates():
        raw = summary.model_dump() if hasattr(summary, "model_dump") else dict(summary)
        items.append(
            {
                "id": str(raw["id"]),
                "name": str(raw["name"]),
                "description": str(raw.get("description") or ""),
                "category": str(raw.get("category") or ""),
                "recommended": bool(raw.get("recommended")),
                "available": True,
                "action": "open_scenario",
                "target": {"scenario_id": str(raw["id"])},
            }
        )
    return sorted(items, key=lambda item: bool(item["recommended"]), reverse=True)


def _resource_card(
    key: str,
    *,
    value: int,
    status: str | None = None,
    unit: str | None = None,
) -> Dict[str, Any]:
    spec = next(item for item in PERSONAL_RESOURCE_DEFS if item["key"] == key)
    numeric = max(0, int(value or 0))
    return {
        "key": key,
        "label": spec["label"],
        "value": numeric,
        "unit": unit or spec["unit"],
        "tab": spec["tab"],
        "status": status or ("ok" if numeric > 0 else "empty"),
    }


async def _count_accessible_knowledge_bases(db: AsyncSession, user: Mapping[str, Any]) -> int:
    """我能访问的知识库数量。

    与「资源广场 › 已授权」**同一口径**：只数广场里真能看到的那批库。
    两处各写一份的后果是卡片写 32、点进去只有 29——内置库（chatbi-example-meta、
    meta-*）与「有授权但元数据未同步」的 id 会被其中一边算成存在，用户以为库丢了。
    """
    from app.models.knowledge import KnowledgeBaseMetadata
    from app.services.knowledge_dataset_filters import is_internal_dataset_name
    from app.services.permission_service import PermissionService

    user_id = int(user["user_id"])
    stmt = select(
        KnowledgeBaseMetadata.ragflow_dataset_id, KnowledgeBaseMetadata.name
    ).where(KnowledgeBaseMetadata.status != "deleted")

    if str(user.get("role") or "") != "admin":
        access = await PermissionService(db).get_knowledge_base_access(
            user_id, user.get("user_name")
        )
        accessible = [str(item) for item in (access.get("accessible_ids") or set())]
        if not accessible:
            return 0
        stmt = stmt.where(KnowledgeBaseMetadata.ragflow_dataset_id.in_(accessible))

    rows = (await db.execute(stmt)).all()
    return sum(1 for _dataset_id, name in rows if not is_internal_dataset_name(name))


async def _count_accessible_metadata_datasets(
    db: AsyncSession, user: Mapping[str, Any]
) -> int:
    """我能访问的数据集数量：与数据集选择器同一口径，避免两处数字打架。

    广场的数据集目录可以被管理员关闭（只走手工授权）。关闭后广场里没有这一栏，
    卡片却还显示「11 个」、点进去是「管理员暂未开放」，所以这里也必须归零。
    """
    from app.services.config_service import (
        RESOURCE_SQUARE_SHOW_DATASETS_KEY,
        ConfigService,
    )
    from app.services.metadata_service import MetadataService

    try:
        raw = await ConfigService.get(RESOURCE_SQUARE_SHOW_DATASETS_KEY, "true")
    except Exception:  # noqa: BLE001 - 读不到配置按默认开，别把整张卡片打挂
        raw = "true"
    if str(raw).strip().lower() in {"false", "0", "no", "off"}:
        return 0

    rows = await MetadataService.list_accessible_dataset_options(
        db,
        user_id=int(user["user_id"]),
        is_admin=str(user.get("role") or "") == "admin",
        status=1,
    )
    return len(rows)


async def _count_memory_items(user_id: int) -> int:
    from app.services.ai.daily_summary_service import DailySummaryService
    from app.services.ai.memory_index_service import MemoryIndexService
    from app.services.ai.memory_service import ltm_service

    uid = str(user_id)
    sessions = await MemoryIndexService.list_summaries(uid, limit=200)
    dailies = await DailySummaryService.list_daily_summaries(uid, limit=200)
    ltm = await ltm_service.fetch_memory(uid)
    preferences = len(ltm) if isinstance(ltm, Mapping) else 0
    return len(sessions or []) + len(dailies or []) + max(0, preferences)


async def _count_month_tokens(db: AsyncSession, user: Mapping[str, Any], now: datetime) -> int:
    from app.models.audit import AgentExecutionHistory

    username = str(user.get("user_name") or user.get("username") or "").strip()
    if not username:
        return 0
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    stmt = select(func.coalesce(func.sum(AgentExecutionHistory.total_tokens), 0)).where(
        AgentExecutionHistory.created_at >= month_start,
        AgentExecutionHistory.created_at <= now,
        AgentExecutionHistory.username == username,
    )
    value = (await db.execute(stmt)).scalar()
    return int(value or 0)


async def _count_data_portal_reports(
    db: AsyncSession,
    user_id: int,
    role_ids: Sequence[int],
) -> int:
    from app.models.saved_report import PortalSavedReport, PortalSavedReportShare

    visible_conditions = [PortalSavedReport.owner_user_id == user_id]
    visible_conditions.append(
        PortalSavedReport.shares.any(
            (PortalSavedReportShare.target_type == "user")
            & (PortalSavedReportShare.target_id == user_id)
        )
    )
    if role_ids:
        visible_conditions.append(
            PortalSavedReport.shares.any(
                (PortalSavedReportShare.target_type == "role")
                & (PortalSavedReportShare.target_id.in_([int(v) for v in role_ids]))
            )
        )
    stmt = select(func.count()).select_from(PortalSavedReport).where(
        or_(*visible_conditions),
        PortalSavedReport.status == "active",
    )
    return int((await db.execute(stmt)).scalar() or 0)


def _count_personal_skills(user: Mapping[str, Any]) -> int:
    import os

    from app.services.ai.skill_resolver import (
        get_user_personal_skills_dir,
        iter_personal_skill_dirs,
    )

    skills_dir = get_user_personal_skills_dir(dict(user))
    if not skills_dir or not os.path.isdir(skills_dir):
        return 0
    # 兼容历史遗留的 .seed 布局，否则计数恒为 0
    return len(iter_personal_skill_dirs(skills_dir))


async def _count_personal_mcp(db: AsyncSession, user_id: int) -> int:
    from app.models.mcp import McpServer

    stmt = select(func.count()).select_from(McpServer).where(
        McpServer.scope == "personal",
        McpServer.user_id == user_id,
    )
    return int((await db.execute(stmt)).scalar() or 0)


async def _count_personal_tasks(db: AsyncSession, user_id: int) -> int:
    from app.models.saved_report import PortalSavedReportSubscription
    from app.models.task import AgentScheduledTask

    agent_count = int(
        (
            await db.execute(
                select(func.count()).select_from(AgentScheduledTask).where(
                    AgentScheduledTask.user_id == user_id
                )
            )
        ).scalar()
        or 0
    )
    report_count = int(
        (
            await db.execute(
                select(func.count()).select_from(PortalSavedReportSubscription).where(
                    PortalSavedReportSubscription.user_id == user_id
                )
            )
        ).scalar()
        or 0
    )
    return agent_count + report_count


async def _count_inbox_unread(db: AsyncSession, user_id: int) -> int:
    from app.services.portal_notification_service import PortalNotificationService

    return await PortalNotificationService.unread_count(db, user_id)


async def _load_personal_resources(
    db: AsyncSession,
    *,
    user_id: int,
    role_ids: Sequence[int],
    user: Mapping[str, Any],
    now: datetime,
) -> List[Dict[str, Any]]:
    cards: Dict[str, Dict[str, Any]] = {}

    async def _put(key: str, loader, *, uses_db: bool = True):
        try:
            savepoint = _try_savepoint(db) if uses_db else None
            if savepoint is not None:
                async with savepoint:
                    value = loader()
                    if inspect.isawaitable(value):
                        value = await value
            else:
                value = loader()
                if inspect.isawaitable(value):
                    value = await value
            cards[key] = _resource_card(key, value=int(value or 0))
        except Exception:
            logger.warning("Workbench personal resource %s failed", key, exc_info=True)
            cards[key] = _resource_card(key, value=0, status="error")

    await _put("knowledge", lambda: _count_accessible_knowledge_bases(db, user))
    await _put("datasets", lambda: _count_accessible_metadata_datasets(db, user))
    await _put("memory", lambda: _count_memory_items(user_id), uses_db=False)
    await _put("tokens", lambda: _count_month_tokens(db, user, now))
    await _put("data", lambda: _count_data_portal_reports(db, user_id, role_ids))
    await _put("skills", lambda: _count_personal_skills(user), uses_db=False)
    await _put("mcp", lambda: _count_personal_mcp(db, user_id))
    await _put("tasks", lambda: _count_personal_tasks(db, user_id))
    await _put("inbox", lambda: _count_inbox_unread(db, user_id))
    return _normalize_personal_resources([cards[spec["key"]] for spec in PERSONAL_RESOURCE_DEFS])


async def _enrich_scenario_user(
    db: AsyncSession,
    *,
    user_id: int,
    user: Mapping[str, Any],
) -> Mapping[str, Any]:
    """require_api_key 返回的 user 不含 permissions.menus；非管理员按需回源菜单权限供 _load_scenarios 判定。"""
    if user.get("role") == "admin":
        return user
    if (user.get("permissions") or {}).get("menus") is not None:
        return user
    try:
        from app.services.permission_service import PermissionService

        savepoint = _try_savepoint(db)
        if savepoint is not None:
            async with savepoint:
                menus = list(await PermissionService(db).get_user_menu_codes(int(user_id)))
        else:
            menus = list(await PermissionService(db).get_user_menu_codes(int(user_id)))
        return {**user, "permissions": {**(user.get("permissions") or {}), "menus": menus}}
    except Exception:
        logger.warning("Workbench scenario menu lookup failed for user_id=%s", user_id, exc_info=True)
        return user


class WorkbenchHomeService:
    @staticmethod
    async def build(
        db: AsyncSession,
        *,
        user_id: int,
        role_ids: Sequence[int] = (),
        user: Mapping[str, Any],
        now: datetime | None = None,
    ) -> Dict[str, Any]:
        current_time = now or datetime.now()
        notifications, notification_status = await _safe_load(
            "notifications", lambda: _load_notifications(db, user_id), db=db
        )
        tasks, task_status = await _safe_load(
            "tasks", lambda: _load_tasks(db, user_id, user), db=db
        )
        task_runs, task_run_status = await _safe_load(
            "task_runs", lambda: _load_recent_task_runs(db, user_id, user), db=db
        )
        portal, portal_status = await _safe_load(
            "reports",
            lambda: _load_portal_activity(db, user_id, role_ids, current_time),
            db=db,
        )
        artifacts, artifact_status = await _safe_load(
            "artifacts", lambda: _load_artifacts(db, user_id), db=db
        )
        conversations, conversation_status = await _safe_load(
            "conversations", lambda: _load_conversations(db, user_id), db=db
        )
        running_items, running_status = await _load_running_items(db, user_id)
        agents, agent_status = await _safe_load(
            "agents", lambda: _load_agents(db, user), db=db
        )
        scenario_user = await _enrich_scenario_user(db, user_id=user_id, user=user)
        scenarios, scenario_status = await _safe_load(
            "scenarios", lambda: _load_scenarios(scenario_user)
        )
        personal_resources = await _load_personal_resources(
            db,
            user_id=user_id,
            role_ids=role_ids,
            user=user,
            now=current_time,
        )
        portal = portal if isinstance(portal, dict) else {}
        reports = portal.get("reports", [])
        artifact_items = artifacts if isinstance(artifacts, list) else []

        # 任务来源：配置列表失败态 + 执行历史；任一失败则标 error
        combined_task_status = (
            "error"
            if "error" in {task_status, task_run_status}
            else ("ok" if task_status == "ok" or task_run_status == "ok" else "empty")
        )

        return build_workbench_payload(
            now=current_time,
            notifications=notifications,
            task_items=tasks,
            recent_task_run_items=task_runs if isinstance(task_runs, list) else [],
            report_items=reports,
            artifact_items=artifact_items,
            conversation_items=conversations,
            agent_items=agents,
            scenario_items=scenarios,
            running_items=running_items,
            personal_resources=personal_resources,
            source_status={
                "notifications": notification_status,
                "tasks": combined_task_status,
                "reports": portal_status if reports else ("error" if portal_status == "error" else "empty"),
                "artifacts": artifact_status,
                "conversations": conversation_status,
                "agents": agent_status,
                "scenarios": scenario_status,
                "running": running_status,
            },
        )
