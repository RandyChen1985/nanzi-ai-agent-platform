import logging
import uuid
import asyncio
import time
from datetime import datetime
from typing import List, Dict, Any, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.services.app_public_url_service import get_app_public_url
from app.core.orm import AsyncSessionLocal, engine
from app.core import redis
from app.models.task import AgentScheduledTask
from app.models.user import User
from app.models.saved_report import (
    PortalSavedReport,
    PortalSavedReportDigestDelivery,
    PortalSavedReportRun,
    PortalSavedReportSubscription,
)
from app.services.cron_compat import to_apscheduler_crontab, validate_standard_crontab
from app.services.platform_timezone import (
    get_cached_platform_timezone,
    platform_now_naive,
)

logger = logging.getLogger(__name__)

BUSY_CONVERSATION_MESSAGE = "当前会话正在处理中"
NO_TOOL_EXECUTION_MESSAGE = "自动任务未实际调用任何工具"
TASK_RUN_CONVERSATION_SUFFIX_LEN = len("_run_") + 12
MAX_CONVERSATION_ID_LEN = 50
INCOMPLETE_TASK_STATUSES = frozenset({"awaiting_permission", "awaiting_external_execution"})
FAILED_TASK_STATUSES = frozenset({"error"})
TASK_METRICS_KEY = "task_metrics"
TASK_METRIC_DEFAULTS = {
    "trigger_count": 0,
    "success_count": 0,
    "failure_count": 0,
    "skipped_count": 0,
    "consecutive_failures": 0,
    "health_status": "unknown",
    "last_status": None,
    "last_message": None,
    "last_error": None,
    "last_trace_id": None,
    "last_started_at": None,
    "last_finished_at": None,
    "last_alert_at": None,
    # 结果投递与任务执行状态解耦：投递失败不改变任务执行成败
    "last_delivery_status": None,
    "last_delivery_error": None,
    "last_delivery_at": None,
    "delivery_failure_streak": 0,
}

# 执行超时：调度层对单次运行包一层总超时，防止卡住的 LLM/工具调用无限占用
TASK_EXECUTION_TIMEOUT_KEY = "execution_timeout_seconds"
DEFAULT_TASK_EXECUTION_TIMEOUT_SEC = 1800
MIN_TASK_EXECUTION_TIMEOUT_SEC = 60
MAX_TASK_EXECUTION_TIMEOUT_SEC = 7200

# 失败重试：仅定时触发的运行参与重试，手动触发不重试
TASK_MAX_RETRIES_KEY = "max_retries"
TASK_RETRY_DELAY_KEY = "retry_delay_seconds"
MAX_TASK_RETRIES = 3
DEFAULT_TASK_RETRY_DELAY_SEC = 300
MIN_TASK_RETRY_DELAY_SEC = 60
MAX_TASK_RETRY_DELAY_SEC = 3600
SCHEDULER_RECONCILE_INTERVAL_SEC = 30
# 系统级每日维护任务容忍重启/短时阻塞的 misfire 宽限期（秒）；APScheduler 默认仅 1s，极易整天漏跑
SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC = 3600

# 站内信保留天数：随每日 system_audit_log_maintenance 任务一并清理，写死为 30 天
PORTAL_NOTIFICATION_RETENTION_DAYS = 30

# 执行期互斥锁：短 TTL + 周期心跳续期，进程存活期间不掉锁，崩溃/重启后最多 180 秒自动解锁
_TASK_EXEC_LOCK_PREFIX = "lock:task_exec:"
_SAVED_REPORT_LOCK_PREFIX = "lock:saved_report_sub:"
# 调度器 Leader 租约锁：防止多副本或 uvicorn --workers > 1 同时拉起 APScheduler 争夺同一 JobStore
_SCHEDULER_LEADER_LOCK_KEY = "lock:scheduler_leader"
_SCHEDULER_LEADER_LOCK_TTL_SEC = 45
_SCHEDULER_LEADER_RETRY_INTERVAL_SEC = 15
_TASK_EXEC_LOCK_TTL_BUFFER_SEC = 300
_TASK_EXEC_LOCK_HEARTBEAT_TTL_SEC = 180
_TASK_EXEC_LOCK_RENEW_INTERVAL_SEC = 60
_RELEASE_LOCK_SCRIPT = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) else return 0 end"
)
_RENEW_LOCK_SCRIPT = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('expire', KEYS[1], tonumber(ARGV[2])) else return 0 end"
)

#: 后台异步任务强引用集合：避免 Python GC 回收未完成任务，并记录未捕获异常。
_BACKGROUND_TASKS: set[asyncio.Task] = set()
#: 本进程当前正在执行中的定时任务 ID 集合，防止 Redis 抖动时僵尸清理误杀本节点活任务。
_LOCAL_RUNNING_TASK_IDS: set[int] = set()


def spawn_background_task(coro: Any, *, label: str = "background_task") -> asyncio.Task:
    """安全拉起后台协程：保活强引用并在结束时清理与记错。"""
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)

    def _on_done(done_task: asyncio.Task) -> None:
        _BACKGROUND_TASKS.discard(done_task)
        if done_task.cancelled():
            return
        try:
            exc = done_task.exception()
        except Exception:  # noqa: BLE001
            return
        if exc is not None:
            logger.error("❌ Background task '%s' failed: %s", label, exc, exc_info=exc)

    task.add_done_callback(_on_done)
    return task


def _clamp_int(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def execution_timeout_from_task_config(config: Optional[Dict[str, Any]]) -> int:
    cfg = config if isinstance(config, dict) else {}
    return _clamp_int(
        cfg.get(TASK_EXECUTION_TIMEOUT_KEY),
        default=DEFAULT_TASK_EXECUTION_TIMEOUT_SEC,
        minimum=MIN_TASK_EXECUTION_TIMEOUT_SEC,
        maximum=MAX_TASK_EXECUTION_TIMEOUT_SEC,
    )


def retry_policy_from_task_config(config: Optional[Dict[str, Any]]) -> tuple:
    """返回 (max_retries, retry_delay_seconds)。默认不重试。"""
    cfg = config if isinstance(config, dict) else {}
    max_retries = _clamp_int(cfg.get(TASK_MAX_RETRIES_KEY), default=0, minimum=0, maximum=MAX_TASK_RETRIES)
    delay = _clamp_int(
        cfg.get(TASK_RETRY_DELAY_KEY),
        default=DEFAULT_TASK_RETRY_DELAY_SEC,
        minimum=MIN_TASK_RETRY_DELAY_SEC,
        maximum=MAX_TASK_RETRY_DELAY_SEC,
    )
    return max_retries, delay


def _task_execution_lock_key(task_id: int) -> str:
    return f"{_TASK_EXEC_LOCK_PREFIX}{task_id}"


def _task_id_from_job_id(job_id: str) -> Optional[int]:
    if not job_id.startswith("task_"):
        return None
    raw_id = job_id[len("task_"):].split("_retry_", 1)[0]
    try:
        return int(raw_id)
    except (TypeError, ValueError):
        return None


def _saved_report_subscription_id_from_job_id(job_id: str) -> Optional[int]:
    prefix = "saved_report_subscription_"
    if not job_id.startswith(prefix):
        return None
    try:
        return int(job_id[len(prefix):])
    except (TypeError, ValueError):
        return None


def _saved_report_lock_key(subscription_id: int) -> str:
    return f"{_SAVED_REPORT_LOCK_PREFIX}{subscription_id}"


async def _acquire_redis_lock(lock_key: str, ttl_sec: int, *, label: str) -> Optional[str]:
    """获取具名 Redis 互斥锁。返回锁 token；Redis 不可用时降级为不加锁（返回空串）。"""
    if redis.redis_client is None:
        logger.warning("Redis unavailable, %s runs without execution lock.", label)
        return ""
    token = uuid.uuid4().hex
    try:
        acquired = await redis.redis_client.set(lock_key, token, ex=ttl_sec, nx=True)
    except Exception as lock_err:
        logger.warning("Failed to acquire execution lock for %s: %s", label, lock_err)
        return ""
    return token if acquired else None


async def _renew_redis_lock(lock_key: str, token: Optional[str], ttl_sec: int) -> bool:
    if not token or redis.redis_client is None:
        return False
    try:
        renewed = await redis.redis_client.eval(_RENEW_LOCK_SCRIPT, 1, lock_key, token, str(ttl_sec))
        return bool(renewed)
    except Exception as renew_err:
        logger.warning("Failed to renew execution lock %s: %s", lock_key, renew_err)
        return True  # 网络抖动时不立刻停止续期，下次继续尝试


async def _release_redis_lock(lock_key: str, token: Optional[str], *, label: str) -> None:
    if not token or redis.redis_client is None:
        return
    try:
        await redis.redis_client.eval(_RELEASE_LOCK_SCRIPT, 1, lock_key, token)
    except Exception as unlock_err:
        logger.warning("Failed to release execution lock for %s: %s", label, unlock_err)


def _start_lock_heartbeat(
    lock_key: str,
    token: Optional[str],
    ttl_sec: int,
    *,
    on_lost: Optional[Any] = None,
) -> Optional[asyncio.Task]:
    if not token:
        return None
    interval = max(10, min(_TASK_EXEC_LOCK_RENEW_INTERVAL_SEC, max(10, ttl_sec // 3)))

    async def _loop() -> None:
        while True:
            await asyncio.sleep(interval)
            still_held = await _renew_redis_lock(lock_key, token, ttl_sec)
            if not still_held:
                # 续期失败 = 锁已过期或被别的节点拿走，当前执行已失去互斥保护。
                # 不打日志的话，双跑在现场只表现为「用户收到两条通知」，事后无从追查。
                logger.warning(
                    "⚠️ Lost task execution lock %s (ttl=%ss); another worker may now run "
                    "the same task concurrently.",
                    lock_key,
                    ttl_sec,
                )
                if callable(on_lost):
                    try:
                        await on_lost()
                    except Exception as cb_err:  # noqa: BLE001
                        logger.warning("Lock lost callback failed for %s: %s", lock_key, cb_err)
                return

    return asyncio.create_task(_loop())


async def _stop_lock_heartbeat(heartbeat: Optional[asyncio.Task]) -> None:
    if heartbeat is None:
        return
    heartbeat.cancel()
    try:
        await heartbeat
    except (asyncio.CancelledError, Exception):
        pass


async def _acquire_task_execution_lock(task_id: int, ttl_sec: int) -> Optional[str]:
    """获取任务执行期互斥锁。返回锁 token；Redis 不可用时降级为不加锁（返回空 token）。"""
    return await _acquire_redis_lock(
        _task_execution_lock_key(task_id), ttl_sec, label=f"task {task_id}"
    )


async def _release_task_execution_lock(task_id: int, token: Optional[str]) -> None:
    await _release_redis_lock(
        _task_execution_lock_key(task_id), token, label=f"task {task_id}"
    )


def _task_permission_options(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from app.services.task_execution_options import permission_options_from_task_config

    return permission_options_from_task_config(config)


def _now_iso() -> str:
    return platform_now_naive().isoformat(timespec="seconds")


def _task_config(task: AgentScheduledTask) -> Dict[str, Any]:
    return dict(task.config or {})


def _normalize_task_metrics(config: Dict[str, Any]) -> Dict[str, Any]:
    raw = config.get(TASK_METRICS_KEY)
    metrics = dict(raw) if isinstance(raw, dict) else {}
    normalized = {**TASK_METRIC_DEFAULTS, **metrics}
    for key in ("trigger_count", "success_count", "failure_count", "skipped_count", "consecutive_failures", "delivery_failure_streak"):
        try:
            normalized[key] = int(normalized.get(key) or 0)
        except (TypeError, ValueError):
            normalized[key] = 0
    return normalized


def _task_metrics(task: AgentScheduledTask) -> Dict[str, Any]:
    return _normalize_task_metrics(_task_config(task))


async def _write_task_metrics(
    session: AsyncSession,
    task: AgentScheduledTask,
    metrics: Dict[str, Any],
) -> None:
    # 写入前重读最新 config，避免任务执行/投递期间用户在前端 PATCH 的新配置被旧快照覆盖
    latest_config = (
        await session.execute(
            select(AgentScheduledTask.config).where(AgentScheduledTask.id == task.id)
        )
    ).scalar_one_or_none()
    config = dict(latest_config) if isinstance(latest_config, dict) else _task_config(task)
    config[TASK_METRICS_KEY] = metrics
    await session.execute(
        update(AgentScheduledTask)
        .where(AgentScheduledTask.id == task.id)
        .values(config=config)
    )
    await session.commit()
    task.config = config


async def _mark_task_attempt_started(session: AsyncSession, task: AgentScheduledTask) -> Dict[str, Any]:
    metrics = _task_metrics(task)
    metrics["trigger_count"] += 1
    metrics["last_status"] = "running"
    metrics["last_message"] = "任务已触发，正在执行"
    metrics["last_error"] = None
    metrics["last_started_at"] = _now_iso()
    await _write_task_metrics(session, task, metrics)
    return metrics


async def _mark_task_success(
    session: AsyncSession,
    task: AgentScheduledTask,
    *,
    trace_id: Optional[str],
    message: str,
) -> Dict[str, Any]:
    metrics = _task_metrics(task)
    metrics["success_count"] += 1
    metrics["consecutive_failures"] = 0
    metrics["health_status"] = "healthy"
    metrics["last_status"] = "success"
    metrics["last_message"] = message
    metrics["last_error"] = None
    metrics["last_trace_id"] = trace_id
    metrics["last_finished_at"] = _now_iso()
    await _write_task_metrics(session, task, metrics)
    return metrics


async def _mark_task_failure(
    session: AsyncSession,
    task: AgentScheduledTask,
    *,
    trace_id: Optional[str],
    error: str,
    increment_trigger: bool = False,
) -> Dict[str, Any]:
    metrics = _task_metrics(task)
    if increment_trigger:
        metrics["trigger_count"] += 1
        metrics["last_started_at"] = _now_iso()
    metrics["failure_count"] += 1
    metrics["consecutive_failures"] += 1
    metrics["health_status"] = "error" if metrics["consecutive_failures"] >= 3 else "warning"
    metrics["last_status"] = "failed"
    metrics["last_message"] = "任务执行失败"
    metrics["last_error"] = error
    metrics["last_trace_id"] = trace_id
    metrics["last_finished_at"] = _now_iso()
    await _write_task_metrics(session, task, metrics)
    return metrics


async def _mark_task_skipped(
    session: AsyncSession,
    task: AgentScheduledTask,
    *,
    reason: str,
    preserve_running: bool = False,
) -> Dict[str, Any]:
    metrics = _task_metrics(task)
    metrics["skipped_count"] += 1
    if preserve_running and metrics.get("last_status") == "running":
        # 另一实例正在执行时只记录跳过次数，不把正在运行的状态覆写成 skipped
        metrics["last_skipped_at"] = _now_iso()
    else:
        metrics["health_status"] = "skipped"
        metrics["last_status"] = "skipped"
        metrics["last_message"] = reason
        metrics["last_finished_at"] = _now_iso()
    await _write_task_metrics(session, task, metrics)
    return metrics


async def _record_task_delivery_result(
    session: AsyncSession,
    task: AgentScheduledTask,
    *,
    ok: bool,
    notes: List[str],
) -> Dict[str, Any]:
    """记录结果通知投递状态；与任务执行成败解耦，只写 delivery 维度字段。"""
    metrics = _task_metrics(task)
    metrics["last_delivery_status"] = "success" if ok else "failed"
    metrics["last_delivery_error"] = None if ok else ("; ".join(notes)[:1000] or "投递失败")
    metrics["last_delivery_at"] = _now_iso()
    if ok:
        metrics["delivery_failure_streak"] = 0
    else:
        metrics["delivery_failure_streak"] = int(metrics.get("delivery_failure_streak") or 0) + 1
        metrics["last_message"] = "任务执行成功，但结果通知投递失败"
    await _write_task_metrics(session, task, metrics)
    return metrics


def _should_alert_delivery_failure(metrics: Dict[str, Any]) -> bool:
    streak = int(metrics.get("delivery_failure_streak") or 0)
    return streak == 1 or (streak > 0 and streak % 3 == 0)


def _task_run_conversation_prefix(task_conversation_id: str) -> str:
    base = (task_conversation_id or f"task_conv_{uuid.uuid4().hex[:12]}").strip()
    max_base_len = MAX_CONVERSATION_ID_LEN - TASK_RUN_CONVERSATION_SUFFIX_LEN
    return base[:max_base_len]


def _new_task_run_conversation_id(task_conversation_id: str) -> str:
    return f"{_task_run_conversation_prefix(task_conversation_id)}_run_{uuid.uuid4().hex[:12]}"


def _task_constraints_from_config(task_config: Any) -> str:
    """取出任务级「任务约束指令」（用户填写的裸文本），未填写时返回空串。

    返回裸文本而非包装后的段落：裁决声明与 <task_constraints> 标签由提示词
    组装层统一施加，保证包装只有一处实现。
    """
    if not isinstance(task_config, dict):
        return ""
    return str(task_config.get("task_constraints") or "").strip()


def _build_scheduled_task_prompt(
    task_id: int,
    agent_display_name: str,
    prompt: str,
    notification_channels: Optional[List[str]] = None,
    notification_channel_groups: Optional[Dict[str, int]] = None,
    requires_tool_execution: bool = True,
) -> str:
    from app.services.task_notification_channels import build_notification_delivery_supplement

    tool_rule = (
        "2. 工具驱动执行：若任务涉及数据查询、系统交互或业务计算，必须立即发起真正的工具调用 (Tool Call) 收集数据。\n"
        "3. 结果生成要求：只有在所有必要的工具调用执行成功并获取数据后，才能整理最终的分析结论。\n"
        if requires_tool_execution
        else "2. 直接交付执行：按任务要求直接生成清晰、完整的业务结果；如任务确需外部数据再按需调用工具。\n"
        "3. 结果生成要求：确保最终输出内容完整、可直接交付阅读。\n"
    )
    global_rules = (
        "【🌐 TaskCenter 自动化全局执行规则】\n"
        "1. 无人值守模式：本次为后台自动触发运行，严禁向用户询问确认、索要参数或输出“准备开始/执行思路”等无意义聊天话术。\n"
        f"{tool_rule}"
        "4. 最终可见正文只交付结果：只输出面向终端用户的业务结论（含必要的标题、表格、建议）；"
        "禁止在正文中输出中间思考、执行规划、自我独白或工具过程复盘"
        "（如 “I'll / Let me / I need to / 我先 / 让我 / 接下来我要…”、缺少车站信息时如何兜底等叙述）。"
        "思考若走模型独立思考通道即可，绝不可写入最终回复正文；本轮推送将直接采用该正文。\n"
        "5. 禁增追问推荐：本次为后台离线交付，末尾严禁输出“您可能还想了解”、交互式推荐问题列表或快捷按钮（如 quick:xxx）。"
    )

    user_task = (
        f"【📋 任务执行指令 - ID: {task_id}】@{agent_display_name}\n"
        f"{str(prompt or '').strip()}"
    )

    parts = [global_rules, user_task]

    supplement = build_notification_delivery_supplement(
        notification_channels or [], notification_channel_groups
    )
    if supplement:
        parts.append(supplement)

    return "\n\n".join(parts)


def _is_busy_task_result(result: Dict[str, Any]) -> bool:
    status = str((result or {}).get("status") or "").lower()
    content = str((result or {}).get("content") or "")
    return status == "error" and BUSY_CONVERSATION_MESSAGE in content


def _is_no_tool_execution_result(result: Dict[str, Any]) -> bool:
    status = str((result or {}).get("status") or "").lower()
    content = str((result or {}).get("content") or "")
    return status == "error" and NO_TOOL_EXECUTION_MESSAGE in content


def _is_incomplete_task_result(result: Dict[str, Any]) -> bool:
    """本次运行是否未成功交付。

    只看整轮最终状态：中途某一步工具失败但最终产出了结果的运行仍算成功，
    与执行历史里记录的整轮状态保持同一口径。
    """
    status = str((result or {}).get("status") or "").lower()
    return (
        status in INCOMPLETE_TASK_STATUSES
        or status in FAILED_TASK_STATUSES
        or _is_busy_task_result(result)
        or _is_no_tool_execution_result(result)
    )


def _task_result_error(result: Dict[str, Any]) -> str:
    status = str((result or {}).get("status") or "error")
    content = str((result or {}).get("content") or "").strip()
    if _is_busy_task_result(result):
        return "当前会话正在处理中，本次触发已跳过"
    if _is_no_tool_execution_result(result):
        return "自动任务未实际调用任何工具"
    if status in INCOMPLETE_TASK_STATUSES:
        return f"任务未完成，当前状态：{status}"
    return content[:500] or f"任务执行失败，状态：{status}"


def _should_alert_failure(metrics: Dict[str, Any]) -> bool:
    consecutive = int(metrics.get("consecutive_failures") or 0)
    return consecutive == 1 or consecutive % 3 == 0


async def _send_task_failure_alert(
    user_id: int,
    task: AgentScheduledTask,
    *,
    trace_id: Optional[str],
    error: str,
    metrics: Dict[str, Any],
    kind: str = "execution",
) -> None:
    """任务失败/投递失败告警。

    站内信始终投递（保证用户能看到）；外部渠道优先走任务勾选的通知渠道，
    未勾选任何外部渠道时回退钉钉（兼容旧行为）。
    """
    try:
        from app.services.notification_service import NotificationService
        from app.services.portal_notification_service import PortalNotificationService
        from app.services.task_notification_channels import channels_from_task_config

        if kind == "delivery":
            title = f"TaskCenter 任务通知投递失败：{task.name}"
            streak_line = f"- 连续投递失败：{metrics.get('delivery_failure_streak', 0)} 次\n"
        else:
            title = f"TaskCenter 任务失败：{task.name}"
            streak_line = f"- 连续失败：{metrics.get('consecutive_failures', 0)} 次\n"
        content = (
            f"- 任务ID：{task.id}\n"
            f"- 任务名称：{task.name}\n"
            f"- Trace：{trace_id or '-'}\n"
            f"{streak_line}"
            f"- 错误原因：{error}\n"
            f"- 时间：{_now_iso()}"
        )

        from app.services.task_notification_channels import channel_groups_from_task_config

        task_config = _task_config(task)
        channels = channels_from_task_config(task_config)
        alert_groups = channel_groups_from_task_config(task_config)
        external_channels = [c for c in channels if c != "portal"] or ["dingtalk"]
        from app.services.task_notification_delivery import send_external_channel

        alerted = False
        async with AsyncSessionLocal() as db:
            try:
                await PortalNotificationService.create(
                    db,
                    user_id=user_id,
                    title=title,
                    content=content,
                    level="error",
                    category="task_center",
                    resource_type="scheduled_task",
                    resource_id=str(task.id),
                    metadata={"task_id": task.id, "task_name": task.name, "trace_id": trace_id, "alert_kind": kind},
                )
                await db.commit()
                alerted = True
            except Exception as portal_err:
                logger.warning("Task alert portal delivery failed for task %s: %s", task.id, portal_err)

            # 复用任务结果投递那一份实现：邮件没有 channel_id 参数、群失效要降级
            # 发默认群，这两条都得和正文投递完全一致，各写一遍必然漂移。
            for channel in external_channels:
                try:
                    ok, send_err = await send_external_channel(
                        db,
                        user_id=user_id,
                        channel=channel,
                        title=title,
                        body=content,
                        group_id=alert_groups.get(channel),
                    )
                except Exception as send_exc:  # noqa: BLE001 - 单个渠道炸掉不能连累其余渠道
                    ok, send_err = False, f"{channel}:{send_exc}"
                if ok:
                    alerted = True
                else:
                    logger.warning(
                        "Task alert delivery failed for task %s via %s: %s", task.id, channel, send_err
                    )

        if not alerted:
            return

        alert_at = _now_iso()
        metrics["last_alert_at"] = alert_at
        async with AsyncSessionLocal() as db:
            latest = (await db.execute(select(AgentScheduledTask).where(AgentScheduledTask.id == task.id))).scalar_one_or_none()
            if latest:
                # 基于库内最新 metrics 只更新 last_alert_at，避免发告警期间若有新触发被旧 metrics 覆盖
                latest_metrics = _task_metrics(latest)
                latest_metrics["last_alert_at"] = alert_at
                await _write_task_metrics(db, latest, latest_metrics)
    except Exception as alert_err:
        logger.warning("Task failure alert failed for task %s: %s", task.id, alert_err, exc_info=True)


def _schedule_task_retry(task_id: int, retry_attempt: int, delay_sec: int) -> bool:
    """失败后安排一次性延迟重试；调度器不可用时降级为进程内延迟协程。"""
    from apscheduler.triggers.date import DateTrigger
    from datetime import timedelta

    scheduler = scheduler_service._scheduler
    if scheduler and scheduler.running:
        run_at = datetime.now(scheduler.timezone) + timedelta(seconds=delay_sec)
        scheduler.add_job(
            _scheduled_task_wrapper,
            DateTrigger(run_date=run_at),
            id=f"task_{task_id}_retry_{retry_attempt}",
            args=[task_id],
            kwargs={"retry_attempt": retry_attempt},
            replace_existing=True,
            misfire_grace_time=3600,
        )
        return True

    async def _delayed_retry():
        await asyncio.sleep(delay_sec)
        await _scheduled_task_wrapper(task_id, retry_attempt=retry_attempt)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    spawn_background_task(_delayed_retry(), label=f"task_{task_id}_retry_{retry_attempt}")
    return True


async def _handle_task_execution_failure(
    session: AsyncSession,
    task: AgentScheduledTask,
    *,
    trace_id: Optional[str],
    error: str,
    is_manual: bool,
    retry_attempt: int,
    task_config: Dict[str, Any],
) -> None:
    """统一失败处理：写失败指标 → 有重试额度则安排重试（并暂缓告警）→ 否则按节流告警。"""
    metrics = await _mark_task_failure(session, task, trace_id=trace_id, error=error)

    max_retries, retry_delay = retry_policy_from_task_config(task_config)
    if not is_manual and retry_attempt < max_retries:
        next_attempt = retry_attempt + 1
        if _schedule_task_retry(task.id, next_attempt, retry_delay):
            metrics["last_message"] = (
                f"任务执行失败，{retry_delay} 秒后自动重试（第 {next_attempt}/{max_retries} 次）"
            )
            await _write_task_metrics(session, task, metrics)
            logger.info(
                "🔁 Task %s retry %s/%s scheduled in %ss.", task.id, next_attempt, max_retries, retry_delay
            )
            return

    if _should_alert_failure(metrics):
        await _send_task_failure_alert(
            task.user_id, task, trace_id=trace_id, error=error, metrics=metrics
        )


async def _scheduled_task_wrapper(task_id: int, is_manual: bool = False, retry_attempt: int = 0):
    """
    Top-level wrapper function for task execution to avoid APScheduler serialization issues.
    """
    # Delay import to avoid circular dependencies
    from app.services.ai.agent_service import agent_service

    logger.info(f"🔔 Triggering {'MANUAL ' if is_manual else 'SCHEDULED '}task {task_id} (attempt={retry_attempt})")

    # ── 阶段 0：短连接读取任务元数据 + 活跃性检查（无需持锁）──
    # 只在读写的短窗口内持有连接，读完立即归还，避免在整个执行周期（最长 execution_timeout 秒）占用连接池连接。
    async with AsyncSessionLocal() as session:
        stmt = select(AgentScheduledTask).where(AgentScheduledTask.id == task_id)
        result = await session.execute(stmt)
        task = result.scalar_one_or_none()

        # If manual, we allow running even if paused (status=0)
        if not task or (task.status != 1 and not is_manual):
            logger.warning(f"⏩ Task {task_id} skipped: Not found or not active (Status: {task.status if task else 'N/A'}).")
            return

        task_config = _task_config(task)
        execution_timeout = execution_timeout_from_task_config(task_config)

        # 快照后续需要的标量字段：阶段 0 结束（session 关闭）后 task 会被 detached/expired，
        # 直接访问其属性会抛 DetachedInstanceError，因此先取出纯值备用。
        task_id_snapshot = task.id
        task_user_id = task.user_id
        task_name = task.name
        task_conversation_id = task.conversation_id
        task_agent_id = task.agent_id
        task_prompt = task.prompt

    # 阶段 0 连接已归还连接池。

    # ── 阶段 1：执行期互斥锁（Redis 短 TTL + 后台心跳续期，无需 DB 连接）──
    # 崩溃/重启后最多 180s 自动释放，不再像固定长 TTL 那样卡死 35~125 分钟。
    lock_key = _task_execution_lock_key(task_id_snapshot)
    lock_ttl = _TASK_EXEC_LOCK_HEARTBEAT_TTL_SEC
    lock_token = await _acquire_task_execution_lock(task_id_snapshot, lock_ttl)
    if lock_token is None:
        logger.warning(f"⏩ Task {task_id} skipped: an execution is already in progress (locked).")
        async with AsyncSessionLocal() as locked_session:
            locked_task = (
                await locked_session.execute(
                    select(AgentScheduledTask).where(AgentScheduledTask.id == task_id_snapshot)
                )
            ).scalar_one_or_none()
            if locked_task is not None:
                await _mark_task_skipped(
                    locked_session,
                    locked_task,
                    reason="任务正在执行中，本次触发已跳过",
                    preserve_running=True,
                )
        return

    lock_heartbeat = _start_lock_heartbeat(lock_key, lock_token, lock_ttl)
    _LOCAL_RUNNING_TASK_IDS.add(task_id_snapshot)
    try:

        # ── 阶段 1.1：用户/Agent 元数据 + 活跃性/权限复核 + 标记「已开始」（短连接，写后即释放）──
        is_metadata_inspection = task_config.get("task_type") == "metadata_inspection"
        async with AsyncSessionLocal() as session:
            # 阶段 0 结束后的 task 已 detached/expired，需重新按 id 查询以绑定本连接，
            # 供下面的 _mark_task_* helper（内部会访问 task.config）使用。
            phase1_task = (
                await session.execute(
                    select(AgentScheduledTask).where(AgentScheduledTask.id == task_id_snapshot)
                )
            ).scalar_one_or_none()
            if phase1_task is None:
                logger.error(f"Task {task_id} disappeared before execution; aborting.")
                return

            # 3. User Impersonation + 状态校验
            user_stmt = select(User).where(User.id == task_user_id)
            user_result = await session.execute(user_stmt)
            user = user_result.scalar_one_or_none()

            if not user:
                logger.error(f"Task {task_id} failed: User {task_user_id} not found.")
                err_msg = f"任务用户不存在：{task_user_id}"
                metrics = await _mark_task_failure(
                    session,
                    phase1_task,
                    trace_id=None,
                    error=err_msg,
                    increment_trigger=True,
                )
                if _should_alert_failure(metrics):
                    await _send_task_failure_alert(task_user_id, phase1_task, trace_id=None, error=err_msg, metrics=metrics)
                return

            user_status = getattr(user, "status", 1)
            if isinstance(user_status, int) and not isinstance(user_status, bool) and user_status != 1:
                logger.warning(f"Task {task_id} blocked: User {task_user_id} is inactive (status={user_status}).")
                err_msg = f"任务所有者账号已停用：{user.user_name or task_user_id}"
                metrics = await _mark_task_failure(
                    session,
                    phase1_task,
                    trace_id=None,
                    error=err_msg,
                    increment_trigger=True,
                )
                if _should_alert_failure(metrics):
                    await _send_task_failure_alert(task_user_id, phase1_task, trace_id=None, error=err_msg, metrics=metrics)
                return

            from app.services.task_execution_options import requires_tool_execution_from_task_config

            task_constraints = _task_constraints_from_config(task_config)
            requires_tool_execution = requires_tool_execution_from_task_config(task_config)
            user_info = {
                "user_id": user.id,
                "user_name": user.user_name,
                "real_name": user.real_name,
                # 凭据定位可以按 user.email 命中，定时任务没有请求上下文，
                # 不在这里带上就永远取不到。
                "email": getattr(user, "email", None),
                "role": user.role,
                # 部门要带上：凭据中心的授权可以是「部门级」（grantee_type='dept'）。
                # 少了这一项，管理员授给部门的系统凭据在定时任务里会全部判成
                # `denied_by_grant`——而同样的任务手动点一次却是正常的，很难查。
                "dept_code": getattr(user, "dept_code", None),
                "is_scheduled_task": True,
                "quick_suggestions_forbidden": True,
                "task_name": task_name,
                "requires_tool_execution": requires_tool_execution,
            }
            if task_constraints:
                user_info["task_constraints"] = task_constraints

            # 3.1 Fetch & Validate Agent (防止已停用/删除/撤权智能体静默回退到主助手或越权执行)
            if is_metadata_inspection:
                agent_display_name = task_agent_id or "系统巡检引擎"
            else:
                from app.models.agent import AIAgent
                from app.services.ai.agent_manager import AgentManagerService

                agent_stmt = select(AIAgent).where(AIAgent.id == task_agent_id)
                agent_obj = (await session.execute(agent_stmt)).scalar_one_or_none()
                if agent_obj is None:
                    err_msg = f"绑定的智能体不存在或已被删除：{task_agent_id}"
                    logger.warning(f"Task {task_id} blocked: {err_msg}")
                    metrics = await _mark_task_failure(
                        session,
                        phase1_task,
                        trace_id=None,
                        error=err_msg,
                        increment_trigger=True,
                    )
                    if _should_alert_failure(metrics):
                        await _send_task_failure_alert(task_user_id, phase1_task, trace_id=None, error=err_msg, metrics=metrics)
                    return

                if not bool(getattr(agent_obj, "is_enabled", True)):
                    err_msg = f"绑定的智能体已停用：{agent_obj.display_name or task_agent_id}"
                    logger.warning(f"Task {task_id} blocked: {err_msg}")
                    metrics = await _mark_task_failure(
                        session,
                        phase1_task,
                        trace_id=None,
                        error=err_msg,
                        increment_trigger=True,
                    )
                    if _should_alert_failure(metrics):
                        await _send_task_failure_alert(task_user_id, phase1_task, trace_id=None, error=err_msg, metrics=metrics)
                    return

                if user.role != "admin":
                    allowed_agents = await AgentManagerService.list_allowed_agents(session, user=user_info)
                    allowed_ids = {str(item.id) for item in allowed_agents}
                    if str(task_agent_id) not in allowed_ids:
                        err_msg = f"任务所有者已无权使用该智能体：{agent_obj.display_name or task_agent_id}"
                        logger.warning(f"Task {task_id} blocked: {err_msg}")
                        metrics = await _mark_task_failure(
                            session,
                            phase1_task,
                            trace_id=None,
                            error=err_msg,
                            increment_trigger=True,
                        )
                        if _should_alert_failure(metrics):
                            await _send_task_failure_alert(task_user_id, phase1_task, trace_id=None, error=err_msg, metrics=metrics)
                        return

                agent_display_name = agent_obj.display_name or task_agent_id

            # 4. Execute via Agent Service
            # 标记「已开始」并提交（_mark_task_attempt_started 内部会 commit），
            # 随后离开本 with 块立即释放连接，让长 LLM 调用不再占用连接池连接。
            await _mark_task_attempt_started(session, phase1_task)

        # ── 特殊系统任务分支：元数据物理一致性巡检（无需调用 LLM 与外部 Agent）──
        if task_config.get("task_type") == "metadata_inspection":
            logger.info(
                f"⚡ [元数据定时巡检] 🚀 巡检任务启动 | 任务ID: {task_id_snapshot} | 任务名称: '{task_name}' | "
                f"执行用户: {task_user_id} | 巡检范围: 仅扫描开启状态数据集 (active_only=True)"
            )
            inspection_error: Optional[str] = None
            inspection_summary = ""
            start_time = time.time()
            run_conversation_id = _new_task_run_conversation_id(task_conversation_id)
            trace_id = str(uuid.uuid4())
            ds_cnt = tbl_cnt = missing_tbl_cnt = stale_cnt = new_cnt = mismatch_cnt = missing_comment_cnt = drift_cnt = failed_cnt = ignored_cnt = 0
            expired_ignored_cnt = auto_closed_cnt = 0
            try:
                from app.services.metadata_inspection_service import MetadataInspectionService
                from app.services.metadata_sync_log_service import metadata_sync_log_service
                sync_task = await metadata_sync_log_service.create_task(0)
                inspection_task_id = sync_task.task_id
                logger.info(f"⚡ [元数据定时巡检] 正在直连物理数据库比对各数据集表结构与字段定义...")
                async with AsyncSessionLocal() as insp_session:
                    res = await MetadataInspectionService.inspect_all_datasets(
                        insp_session, task_id=inspection_task_id, active_only=True
                    )
                    ds_cnt = res.get("datasets_scanned", 0)
                    tbl_cnt = res.get("tables_scanned", 0)
                    missing_tbl_cnt = res.get("missing_tables_count", 0)
                    stale_cnt = res.get("stale_count", 0)
                    new_cnt = res.get("new_count", 0)
                    mismatch_cnt = res.get("mismatch_count", 0)
                    missing_comment_cnt = res.get("missing_comment_count", 0)
                    ignored_cnt = res.get("ignored_suppressed_count", 0)
                    expired_ignored_cnt = res.get("expired_ignored_count", 0)
                    auto_closed_cnt = res.get("auto_closed_pending_count", 0)
                    drift_cnt = res.get("drift_datasets_count", 0)
                    failed_cnt = res.get("failed_datasets_count", 0)
                    if (
                        missing_tbl_cnt == 0
                        and stale_cnt == 0
                        and new_cnt == 0
                        and mismatch_cnt == 0
                        and missing_comment_cnt == 0
                        and failed_cnt == 0
                    ):
                        if ignored_cnt > 0:
                            inspection_summary = f"元数据巡检完成：共扫描 {ds_cnt} 个开启状态数据集、{tbl_cnt} 张表，无待处理漂移差异（另有 {ignored_cnt} 处已忽略差异不再提示）。"
                        else:
                            inspection_summary = f"元数据巡检完成：共扫描 {ds_cnt} 个开启状态数据集、{tbl_cnt} 张表，物理结构完全一致，无漂移差异。"
                    else:
                        diff_parts = []
                        if missing_tbl_cnt > 0:
                            diff_parts.append(f"{missing_tbl_cnt} 张表物理缺失")
                        if stale_cnt > 0:
                            diff_parts.append(f"{stale_cnt} 处字段物理缺失")
                        if new_cnt > 0:
                            diff_parts.append(f"{new_cnt} 处物理新增")
                        if mismatch_cnt > 0:
                            diff_parts.append(f"{mismatch_cnt} 处类型不一致")
                        if missing_comment_cnt > 0:
                            diff_parts.append(f"{missing_comment_cnt} 处备注缺失")
                        inspection_summary = f"元数据巡检完成：扫描 {ds_cnt} 个开启状态数据集、{tbl_cnt} 张表；在 {drift_cnt} 个数据集中检出 {'、'.join(diff_parts)}"
                        if failed_cnt > 0:
                            inspection_summary += f"（{failed_cnt} 个数据集连接异常）"
                        if ignored_cnt > 0:
                            inspection_summary += f"；另有 {ignored_cnt} 处已忽略差异不再提示"
                    if inspection_summary and (expired_ignored_cnt or auto_closed_cnt):
                        reconcile_parts = []
                        if expired_ignored_cnt:
                            reconcile_parts.append(f"{expired_ignored_cnt} 条已忽略记录自动失效")
                        if auto_closed_cnt:
                            reconcile_parts.append(f"{auto_closed_cnt} 条待处理告警自动关闭")
                        inspection_summary = (
                            inspection_summary.rstrip("。")
                            + f"；差异对账：{'、'.join(reconcile_parts)}。"
                        )
            except Exception as e:
                inspection_error = str(e)
                logger.error(f"❌ [元数据定时巡检] 巡检执行异常中断: {e}", exc_info=True)

            execution_time_ms = (time.time() - start_time) * 1000
            logger.info(
                f"📊 [元数据定时巡检] 物理比对结束 | 耗时: {execution_time_ms:.1f}ms | 开启数据集: {ds_cnt} 个 | "
                f"表: {tbl_cnt} 张 | 差异项: 表缺失 {missing_tbl_cnt}, 字段缺失 {stale_cnt}, 新增 {new_cnt}, 类型不匹配 {mismatch_cnt}, 备注缺失 {missing_comment_cnt}, 已忽略不再提示 {ignored_cnt}, 忽略自动失效 {expired_ignored_cnt}, 待处理自动关闭 {auto_closed_cnt}, 连接失败 {failed_cnt}"
            )
            logger.info(f"📋 [元数据定时巡检] 结论汇报: {inspection_summary or inspection_error}")

            # 写入审计轨迹与历史记录到 agent_execution_history / trace，使任务中心「执行历史回溯」可查询
            try:
                from app.services.ai.audit import AuditManager
                from app.schemas.agent import AgentExecutionStep

                trace_steps = [
                    AgentExecutionStep(
                        step_number=1,
                        event_type="tool_call",
                        agent_name="系统巡检引擎",
                        tool_name="metadata_inspect_all",
                        tool_input={"active_only": True},
                        tool_output={"content": inspection_summary or inspection_error},
                        execution_time_ms=execution_time_ms,
                        status="success" if not inspection_error else "error",
                        error_message=inspection_error,
                    )
                ]
                await AuditManager.save_trace_logs(trace_id, trace_steps)

                history_saved = await AuditManager.save_history(
                    trace_id=trace_id,
                    agent_id=task_agent_id or "system_metadata_inspection",
                    user_info=user_info,
                    query=task_name or "全量元数据物理结构巡检",
                    summary=inspection_summary or inspection_error or "全量元数据物理结构巡检完成",
                    status="success" if not inspection_error else "error",
                    execution_time_ms=execution_time_ms,
                    conversation_id=run_conversation_id,
                    agent_version="system",
                    agent_name="system_metadata_inspection",
                    agent_display_name="系统巡检引擎",
                    prompt_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                    process_timeline=[
                        {
                            "event_type": "tool_call",
                            "tool_name": "metadata_inspect_all",
                            "execution_time_ms": execution_time_ms,
                            "tool_input": {"active_only": True},
                            "tool_output": {"content": inspection_summary or inspection_error},
                        }
                    ],
                )
                if history_saved:
                    logger.info(f"💾 [元数据定时巡检] 审计历史与链路已保存 | TraceID: {trace_id} | 会话ID: {run_conversation_id}")
                else:
                    logger.error(f"🚫 [元数据定时巡检] 审计历史未落库 | TraceID: {trace_id} | 会话ID: {run_conversation_id}")
            except Exception as audit_err:
                logger.warning(f"⚠️ [元数据定时巡检] 记录审计历史失败: {audit_err}", exc_info=True)

            async with AsyncSessionLocal() as session:
                fresh_task = (
                    await session.execute(select(AgentScheduledTask).where(AgentScheduledTask.id == task_id_snapshot))
                ).scalar_one_or_none()
                if fresh_task is not None:
                    if inspection_error:
                        await _handle_task_execution_failure(
                            session,
                            fresh_task,
                            trace_id=trace_id,
                            error=inspection_error,
                            is_manual=is_manual,
                            retry_attempt=retry_attempt,
                            task_config=task_config,
                        )
                    else:
                        await session.execute(
                            update(AgentScheduledTask)
                            .where(AgentScheduledTask.id == task_id_snapshot)
                            .values(
                                last_run_id=trace_id,
                                last_run_at=platform_now_naive(),
                                run_count=AgentScheduledTask.run_count + 1,
                            )
                        )
                        await session.commit()
                        await _mark_task_success(
                            session,
                            fresh_task,
                            trace_id=trace_id,
                            message=inspection_summary,
                        )

            # ── 触发告警通知：仅当检出结构性漂移差异或执行错误时，向勾选渠道投递（站内信必选）；
            #    备注缺失仅计入巡检摘要与日志，不单独触发外部通知 ──
            has_drift_alert = bool(
                inspection_error
                or missing_tbl_cnt > 0
                or stale_cnt > 0
                or new_cnt > 0
                or mismatch_cnt > 0
                or failed_cnt > 0
            )

            configured_channels = list(task_config.get("notification_channels") or ["portal"])
            if "portal" not in configured_channels:
                configured_channels.insert(0, "portal")

            if has_drift_alert:
                alert_channels = configured_channels
                alert_title = "⚠️ 元数据定时巡检检出 Schema 漂移差异"
                if inspection_error:
                    alert_title = "❌ 元数据定时巡检执行异常告警"

                body_lines = [
                    f"- **任务名称**：{task_name}",
                    f"- **巡检时间**：{platform_now_naive().strftime('%Y-%m-%d %H:%M:%S')}",
                    f"- **巡检结论**：{inspection_summary or inspection_error}",
                ]
                if not inspection_error:
                    body_lines.append(
                        "\n> 💡 **治理建议**：物理库表结构发生变动，请前往【元数据管理 ➔ 全局巡检】大盘查看详细差异并进行人机协同处置。"
                    )
                alert_body = "\n".join(body_lines)

                logger.warning(
                    f"📢 [元数据定时巡检] 检出结构漂移或执行异常！准备向用户 {task_user_id} 派发告警通知 | 目标渠道: {alert_channels}"
                )

                try:
                    from app.services.portal_notification_service import PortalNotificationService
                    from app.services.task_notification_channels import (
                        channel_groups_from_task_config,
                    )
                    from app.services.task_notification_delivery import (
                        send_external_channel,
                    )

                    async with AsyncSessionLocal() as notify_session:
                        # 1. 站内信（始终投递并 commit 事务，确保通知持久化且对管理员可见）
                        if "portal" in alert_channels:
                            try:
                                target_uids = {int(task_user_id)}
                                try:
                                    # 若任务创建者不是主管理员 admin，则额外抄送主管理员
                                    main_admin_id = (
                                        await notify_session.execute(
                                            select(User.id).where(User.user_name == "admin")
                                        )
                                    ).scalar_one_or_none()
                                    if main_admin_id:
                                        target_uids.add(int(main_admin_id))
                                except Exception as ue:
                                    logger.debug(f"Query main admin user id fallback: {ue}")

                                for uid in target_uids:
                                    await PortalNotificationService.create(
                                        notify_session,
                                        user_id=uid,
                                        title=alert_title,
                                        content=alert_body,
                                        level="warning" if not inspection_error else "error",
                                        category="task_center",
                                        resource_type="scheduled_task",
                                        resource_id=str(task_id_snapshot),
                                        metadata={
                                            "source": "metadata_cron_inspection",
                                            "task_id": task_id_snapshot,
                                            "task_name": task_name,
                                        },
                                    )
                                await notify_session.commit()
                                logger.info(f"  ✉️ [站内信] 告警通知已成功持久化落库 | 接收用户IDs: {list(target_uids)}")
                            except Exception as pe:
                                await notify_session.rollback()
                                logger.warning(f"  ❌ [站内信] 投递落库失败: {pe}", exc_info=True)

                        # 2. 外部机器人 / 邮件通知（钉钉/企微/飞书/邮件），透传任务指定的群并复用失效降级
                        alert_groups = channel_groups_from_task_config(task_config)
                        ext_names = {
                            "dingtalk": "钉钉群机器人",
                            "wechat_work": "企业微信群机器人",
                            "feishu": "飞书群机器人",
                            "email": "邮件通知",
                        }
                        for ch in alert_channels:
                            if ch == "portal" or ch not in ext_names:
                                continue
                            ch_name = ext_names[ch]
                            try:
                                success, detail = await send_external_channel(
                                    notify_session,
                                    user_id=task_user_id,
                                    channel=ch,
                                    title=alert_title,
                                    body=alert_body,
                                    group_id=alert_groups.get(ch),
                                )
                                if success:
                                    logger.info(f"  🚀 [{ch_name}] 通知已成功派发: {detail}")
                                else:
                                    logger.warning(f"  ⚠️ [{ch_name}] 派发失败: {detail}")
                            except Exception as ee:
                                logger.warning(f"  ❌ [{ch_name}] 派发异常: {ee}")
                except Exception as ne:
                    logger.error(f"❌ [元数据定时巡检] 通知调度失败: {ne}", exc_info=True)
            else:
                logger.info(
                    f"ℹ️ [元数据定时巡检] 物理结构与元数据完全一致（0 表缺失、0 字段缺失、0 新增、0 类型不一致、0 连接异常）。"
                    f"根据规则「仅当发现漂移/异常时通知」，本次巡检跳过通知派发（已配置渠道: {configured_channels}）。"
                )

            logger.info(f"🏁 [元数据定时巡检] 任务全流程执行结束 | 任务ID: {task_id_snapshot} | 总耗时: {execution_time_ms:.1f}ms")
            return

        # ── 阶段 2：长 LLM 调用。此时不持有任何数据库连接 ──
        from app.services.task_notification_channels import channels_from_task_config
        from app.services.task_execution_options import (
            execution_options_from_task_config,
            knowledge_dataset_ids_from_scope,
            metadata_dataset_ids_from_scope,
            permission_options_from_task_config,
            resource_scope_from_task_config,
        )

        resource_scope = resource_scope_from_task_config(task_config)
        execution_options = execution_options_from_task_config(task_config)
        knowledge_ids = knowledge_dataset_ids_from_scope(resource_scope)
        metadata_ids = metadata_dataset_ids_from_scope(resource_scope)
        # 提前统一计算通知渠道，阶段2构建 prompt 与阶段3通知投递共用，避免重复调用。
        notification_channels = channels_from_task_config(task_config)
        # 任务级「发到哪个群」：与渠道同源取一次，提示词与阶段3投递共用
        from app.services.task_notification_channels import channel_groups_from_task_config

        notification_channel_groups = channel_groups_from_task_config(task_config)

        full_prompt = _build_scheduled_task_prompt(
            task_id_snapshot,
            agent_display_name,
            task_prompt,
            notification_channels=notification_channels,
            notification_channel_groups=notification_channel_groups,
            requires_tool_execution=requires_tool_execution,
        )
        run_conversation_id = _new_task_run_conversation_id(task_conversation_id)

        logger.info(
            "🚀 Executing task %s ('%s') | Agent: %s | TaskConvID: %s | RunConvID: %s | Timeout: %ss",
            task_id_snapshot,
            task_name,
            task_agent_id,
            task_conversation_id,
            run_conversation_id,
            execution_timeout,
        )

        # NOTE: We don't generate trace_id here, we let agent_service generate it
        # and capture it from the response to ensure consistency with Audit Logs.
        result: Optional[Dict[str, Any]] = None
        execution_error: Optional[str] = None
        try:
            result = await asyncio.wait_for(
                agent_service.chat_completion(
                    messages=[{"role": "user", "content": full_prompt}],
                    agent_id=task_agent_id,
                    conversation_id=run_conversation_id,
                    user_info=user_info,
                    enable_multi_agent=True,
                    execution_options=execution_options,
                    permission_options=permission_options_from_task_config(task_config),
                    knowledge_dataset_ids=knowledge_ids or None,
                    metadata_dataset_ids=metadata_ids or None,
                ),
                timeout=execution_timeout,
            )
        except asyncio.TimeoutError:
            execution_error = f"任务执行超时（超过 {execution_timeout} 秒），本次运行已中断"
            logger.error(f"❌ Task {task_id} execution timed out: {execution_error}")
        except Exception as exec_e:
            execution_error = str(exec_e)
            logger.error(f"❌ Task {task_id} execution raised error: {exec_e}", exc_info=True)

        trace_id = result.get('trace_id') if result else None

        if execution_error is None:
            content_preview = (result or {}).get('content', '')[:100]
            logger.info(f"✅ Task {task_id} finished. Trace: {trace_id}. Response: {content_preview}...")

        # ── 阶段 3：执行结果落库 + 结果通知投递（短连接，重新读取任务实体）──
        async with AsyncSessionLocal() as session:
            # 阶段 1.1 结束后的 task 已 detached，重新按 id 查询以绑定到本连接。
            fresh_task = (
                await session.execute(select(AgentScheduledTask).where(AgentScheduledTask.id == task_id_snapshot))
            ).scalar_one_or_none()

            if execution_error is not None:
                logger.error(f"❌ Task {task_id} execution failed: {execution_error}")
                if fresh_task is not None:
                    await _handle_task_execution_failure(
                        session,
                        fresh_task,
                        trace_id=trace_id,
                        error=execution_error,
                        is_manual=is_manual,
                        retry_attempt=retry_attempt,
                        task_config=task_config,
                    )
                return

            if fresh_task is None:
                logger.error(f"Task {task_id}: record disappeared during execution; skipping metadata update.")
                return

            if _is_incomplete_task_result(result):
                error = _task_result_error(result)
                logger.warning(
                    "⏸️ Task %s skipped run metadata update because execution did not complete. status=%s trace=%s error=%s",
                    task_id,
                    result.get("status"),
                    trace_id,
                    error,
                )
                if _is_busy_task_result(result):
                    await _mark_task_skipped(session, fresh_task, reason=error)
                else:
                    await _handle_task_execution_failure(
                        session,
                        fresh_task,
                        trace_id=trace_id,
                        error=error,
                        is_manual=is_manual,
                        retry_attempt=retry_attempt,
                        task_config=task_config,
                    )
                return

            # 5. Update Task Metadata (Atomic update)
            # 执行成功先落库，结果通知投递单独记录，投递失败不再把任务标失败。
            await session.execute(
                update(AgentScheduledTask)
                .where(AgentScheduledTask.id == task_id_snapshot)
                .values(
                    last_run_id=trace_id,
                    last_run_at=platform_now_naive(),
                    run_count=AgentScheduledTask.run_count + 1
                )
            )
            await session.commit()
            await _mark_task_success(
                session,
                fresh_task,
                trace_id=trace_id,
                message="任务执行成功",
            )
            logger.info(f"📊 Updated run_count and last_run_id for task {task_id}")

            # 6. 结果通知投递（与任务执行状态解耦）
            if notification_channels:
                delivery_ok = False
                delivery_notes: List[str] = []
                try:
                    from app.services.task_notification_delivery import ensure_task_notification_deliveries

                    delivery_ok, delivery_notes = await ensure_task_notification_deliveries(
                        session,
                        user_id=task_user_id,
                        task_name=task_name,
                        channels=notification_channels,
                        trace_id=trace_id,
                        content=str(result.get("content") or ""),
                        reasoning_content=str(result.get("reasoning_content") or "") or None,
                        channel_groups=notification_channel_groups,
                    )
                except Exception as delivery_err:
                    logger.error(f"❌ Task {task_id} notification delivery raised: {delivery_err}", exc_info=True)
                    delivery_notes = [str(delivery_err)]
                    # 投递可能把共享会话弄脏（各渠道内部的 flush 已失败）。不在这里回滚，
                    # 下面 _record_task_delivery_result 的 SELECT 会直接 PendingRollbackError，
                    # 把「通知没发出去」升级成「连失败都记不下来、告警也发不出」。
                    try:
                        await session.rollback()
                    except Exception as rollback_err:  # noqa: BLE001 - 连接已坏时回滚也会失败
                        logger.warning(
                            "Task %s delivery rollback failed: %s", task_id, rollback_err
                        )
                logger.info(
                    "📬 Task %s notification delivery trace=%s ok=%s notes=%s",
                    task_id,
                    trace_id,
                    delivery_ok,
                    delivery_notes,
                )
                delivery_metrics = await _record_task_delivery_result(
                    session, fresh_task, ok=delivery_ok, notes=delivery_notes
                )
                if not delivery_ok and _should_alert_delivery_failure(delivery_metrics):
                    error = "任务执行成功，但结果通知投递失败：" + "; ".join(delivery_notes)
                    await _send_task_failure_alert(
                        task_user_id, fresh_task, trace_id=trace_id, error=error,
                        metrics=delivery_metrics, kind="delivery",
                    )
    finally:
        _LOCAL_RUNNING_TASK_IDS.discard(task_id_snapshot)
        await _stop_lock_heartbeat(lock_heartbeat)
        await _release_task_execution_lock(task_id_snapshot, lock_token)


async def _system_audit_log_maintenance_job():
    """
    System-level background job to auto-expand partitions and prune expired logs.
    """
    logger.info("⏰ Starting system audit log partition maintenance job...")

    # 分布式锁（分钟级 key + nx=True + TTL）：避免多副本同时触发重复执行分区扩容/清理。
    # 与 _system_memory_consolidation_job / _system_knowledge_metrics_sync_job 保持一致：
    # Redis 不可用时降级放行，防止日志分区漏扩导致写审计日志报错。
    lock_key = (
        f"lock:system_audit_log_maintenance:"
        f"{platform_now_naive().strftime('%Y%m%d%H%M')}"
    )
    if redis.redis_client is not None:
        try:
            if not await redis.redis_client.set(lock_key, "locked", ex=3600, nx=True):
                logger.warning(
                    "⏩ System audit log maintenance skipped: lock already acquired by another node."
                )
                return
        except Exception as lock_err:
            logger.warning(
                "System audit log maintenance: redis lock unavailable, running without lock: %s",
                lock_err,
            )

    try:
        from app.services.partition_service import PartitionService
        from app.services.config_service import ConfigService
        from app.services.portal_notification_service import PortalNotificationService
        
        async with AsyncSessionLocal() as db_session:
            # 1. 自动扩容未来分区
            await PartitionService.expand_partitions(db_session)
            
            # 2. 自动清理过期日志
            retention_str = await ConfigService.get("audit_log_retention_days", default="90")
            try:
                retention_days = int(retention_str)
            except (ValueError, TypeError):
                retention_days = 90
                
            res = await PartitionService.prune_expired_logs(db_session, retention_days)
            # MCP 出站审计是普通表（无分区），使用同一保留天数做批量清理；它按 UTC
            # 记录时间，清理阈值也由该服务内部用 UTC 计算。
            from app.services.mcp.outbound_audit import prune_mcp_outbound_audit_logs

            mcp_deleted = await prune_mcp_outbound_audit_logs(retention_days)
            res = {**res, "sys_mcp_outbound_audit_logs": {"deleted_rows": mcp_deleted}}
            # 站内信同样按保留期清理（保留天数写死，不随审计日志配置变化）。
            # 复用同一任务与同一分布式锁：站内信清理失败不应中断分区与审计清理。
            try:
                inbox_deleted = await PortalNotificationService.purge_older_than(
                    db_session, PORTAL_NOTIFICATION_RETENTION_DAYS
                )
                res = {**res, "portal_notifications": {"deleted_rows": inbox_deleted}}
            except Exception as inbox_err:
                await db_session.rollback()
                logger.warning(f"⚠️ Failed to purge expired portal notifications: {inbox_err}")
                res = {**res, "portal_notifications": {"error": str(inbox_err)}}
            logger.info(f"✅ System audit log partition maintenance completed. Result: {res}")
    except Exception as e:
        logger.error(f"❌ Failed to run system audit log partition maintenance: {e}", exc_info=True)


async def _system_memory_consolidation_job():
    """
    系统级定时任务：每天凌晨对所有活跃用户的相似记忆进行合并整理与降噪。
    """
    logger.info("⏰ Starting system memory consolidation job...")
    
    # 1. 分布式锁 (ex=3600 nx=True)
    lock_key = f"lock:system_memory_consolidation:{platform_now_naive().strftime('%Y%m%d%H%M')}"
    if redis.redis_client is not None:
        try:
            if not await redis.redis_client.set(lock_key, "locked", ex=3600, nx=True):
                logger.warning("⏩ System memory consolidation skipped: lock already acquired by another node.")
                return
        except Exception as lock_err:
            # 拿不到锁 ≠ 不能干活。这是日频维护任务，锁只为省掉多节点重复劳动；
            # Redis 一挂就整天不跑，记忆不再整理且没人会发现。重复跑一遍最坏是浪费 CPU。
            logger.warning(
                "System memory consolidation: redis lock unavailable, running without lock: %s",
                lock_err,
            )
        
    try:
        from app.services.ai.memory_index_service import MemoryIndexService
        
        # 2. 查询所有启用的用户
        async with AsyncSessionLocal() as session:
            stmt = select(User.id).where(User.status == 1)
            result = await session.execute(stmt)
            user_ids = result.scalars().all()
            
        logger.info(f"Loaded {len(user_ids)} active users for memory consolidation.")
        
        # 3. 逐个用户执行记忆降噪合并
        for u_id in user_ids:
            try:
                # 传入 str(u_id) 因为记忆是以 string 作为 user_id 键存储的
                await MemoryIndexService.consolidate_user_memories(str(u_id))
            except Exception as ex:
                logger.error(f"❌ Failed to consolidate memory for user {u_id}: {ex}")
                
        logger.info("✅ System memory consolidation job finished successfully.")
    except Exception as e:
        logger.error(f"❌ Failed to run system memory consolidation job: {e}", exc_info=True)


async def _system_knowledge_metrics_sync_job():
    """
    系统级定时任务：每天凌晨 3:30 运行知识库及文档被引用和检索指标同步落库。
    """
    logger.info("⏰ Starting system knowledge metrics sync job...")
    
    lock_key = f"lock:system_knowledge_metrics_sync:{platform_now_naive().strftime('%Y%m%d%H%M')}"
    # 判空是必须的：不判的话 redis_client 为 None 时 .set 抛 AttributeError，被下面
    # except 接住后「碰巧」放行——行为是对的，但每天白打一条 warning，且语义靠意外成立。
    if redis.redis_client is not None:
        try:
            if not await redis.redis_client.set(lock_key, "locked", ex=300, nx=True):
                logger.warning("⏩ System knowledge metrics sync skipped: lock already acquired by another node.")
                return
        except Exception as lock_err:
            logger.warning(
                "System knowledge metrics sync: redis lock unavailable, running without lock: %s",
                lock_err,
            )
        
    try:
        from app.services.knowledge_metrics_service import KnowledgeMetricsService
        await KnowledgeMetricsService.sync_redis_metrics_to_db()
        logger.info("✅ System knowledge metrics sync job finished successfully.")
    except Exception as e:
        logger.error(f"❌ Failed to run system knowledge metrics sync job: {e}", exc_info=True)


async def _system_update_check_job():
    """系统级定时任务：每天凌晨 4:00 检查上游是否发布了新版本。

    结果落在 Redis（``agent:update_check:latest``，TTL 24h），前端打开「关于」
    读缓存即可——所以这个任务只负责「把最新结论刷新掉」，不需要通知任何人。
    锁与刷新逻辑都在 service 里（``refresh_daily``），这里只兜异常：
    检查失败不该让调度器刷一屏堆栈。
    """
    try:
        from app.services.update_check_service import refresh_daily

        await refresh_daily()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"⚠️ Failed to run system update check job: {e}", exc_info=True)


async def _system_mcp_definition_probe_job():
    """系统级定时任务：每天凌晨 4:30 只读探测 MCP 工具定义的远端变更。

    为什么放在 4:30 而不是跟其它任务挤在一起：这条任务要逐个连远端 ``tools/list``，
    是外部请求而不是纯 DB 操作。2:00/3:00/3:30/4:00 那四条已经错开，这条接在最后。

    为什么只探「启用中的平台服务」：

    - 个人服务是用户自己建的，后台探它等于替别人做决定，且失败率更高；
    - 禁用服务探了也没意义，只会刷出一堆 unreachable 干扰「服务挂了」的判断；
    - 需要用户签名的服务由探测层降级成 ``needs_user``，这里不特殊处理。

    探测本身**不改任何已生效的定义**，只写差异记录；所以即使误报也只是多一条待办，
    不会有「半夜把工具悄悄下线」的风险。
    """
    logger.info("⏰ Starting MCP definition probe job...")

    lock_key = f"lock:system_mcp_definition_probe:{platform_now_naive().strftime('%Y%m%d%H%M')}"
    if redis.redis_client is not None:
        try:
            if not await redis.redis_client.set(lock_key, "locked", ex=1800, nx=True):
                logger.warning("⏩ MCP definition probe skipped: lock already acquired by another node.")
                return
        except Exception as lock_err:
            # 探测是只读的，重复跑最多多写一次相同的差异记录（有唯一 pending 去重），
            # 宁可多跑也不要整天不探。
            logger.warning(
                "MCP definition probe: redis lock unavailable, running without lock: %s",
                lock_err,
            )

    try:
        from app.models.mcp import McpServer
        from app.services.mcp.definition_probe import (
            DETECTED_NIGHTLY,
            notify_admins_about_changes,
            probe_servers,
        )

        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(McpServer.id).where(
                        McpServer.scope == "global",
                        McpServer.enabled_status == 1,
                    )
                )
            ).scalars().all()
        server_ids = [str(row) for row in rows]
        if not server_ids:
            logger.info("MCP definition probe: no enabled platform MCP server, skipped.")
            return

        results = await probe_servers(
            server_ids, detected_by=DETECTED_NIGHTLY, skip_disabled=True
        )
        changed = [item for item in results if item.get("status") == "changed"]
        unreachable = [item for item in results if item.get("status") == "unreachable"]
        if changed:
            sent = await notify_admins_about_changes(results)
            logger.info(
                "✅ MCP definition probe: %s 个服务有定义变更，已通知 %s 位管理员。",
                len(changed), sent,
            )
        else:
            logger.info("✅ MCP definition probe finished: 未发现定义变更。")
        if unreachable:
            logger.warning(
                "MCP definition probe: %s 个服务本次不可达（不会改动任何工具定义）。",
                len(unreachable),
            )
    except Exception as e:  # noqa: BLE001 - 巡检失败不能刷一屏堆栈
        logger.error(f"❌ Failed to run MCP definition probe job: {e}", exc_info=True)


async def _system_third_party_user_sync_job():
    """系统级定时任务：从第三方数据源同步用户。"""
    logger.info("⏰ Starting third-party user sync job...")

    lock_key = f"lock:system_third_party_user_sync:{platform_now_naive().strftime('%Y%m%d%H%M')}"
    if redis.redis_client is not None:
        try:
            if not await redis.redis_client.set(lock_key, "locked", ex=3600, nx=True):
                logger.warning("⏩ Third-party user sync skipped: lock already acquired by another node.")
                return
        except Exception as lock_err:
            # 同上：同步是 upsert，重复执行安全，宁可多跑也不要整天不同步。
            logger.warning(
                "Third-party user sync: redis lock unavailable, running without lock: %s",
                lock_err,
            )

    try:
        from app.services.user_sync_service import UserSyncService

        config = await UserSyncService.get_config()
        if not config.enabled or config.schedule == "off":
            logger.info("Third-party user sync is disabled, skipping.")
            return

        async with AsyncSessionLocal() as session:
            result = await UserSyncService.run_sync(
                session, trigger="schedule", operator="system"
            )
            logger.info(
                "✅ Third-party user sync finished. created=%s updated=%s failed=%s",
                result["created"],
                result["updated"],
                result["failed"],
            )
    except Exception as e:
        logger.error(f"❌ Failed to run third-party user sync job: {e}", exc_info=True)


def _ldap_schedule_to_cron(schedule: str):
    """LDAP 同步周期 → CronTrigger 参数。与第三方同步的选项保持一致。"""
    if schedule == "hourly":
        return {"minute": 0}
    if schedule == "daily":
        return {"hour": 2, "minute": 0}
    if schedule == "weekly":
        return {"day_of_week": "mon", "hour": 2, "minute": 0}
    return None


async def _system_ldap_user_sync_job():
    """系统级定时任务：从 LDAP / AD 目录同步用户。"""
    logger.info("⏰ Starting LDAP user sync job...")

    lock_key = f"lock:system_ldap_user_sync:{platform_now_naive().strftime('%Y%m%d%H%M')}"
    if redis.redis_client is not None:
        try:
            if not await redis.redis_client.set(lock_key, "locked", ex=3600, nx=True):
                logger.warning("⏩ LDAP user sync skipped: lock held by another node.")
                return
        except Exception as lock_err:  # noqa: BLE001
            # 同步是幂等 upsert，重复执行安全；宁可多跑也不要整天不同步
            logger.warning(
                "LDAP user sync: redis lock unavailable, running without lock: %s", lock_err
            )

    try:
        from app.services.ldap_config import load_ldap_config
        from app.services.ldap_sync_service import LdapSyncService

        cfg = await load_ldap_config()
        # 落库判据要复查一遍：任务可能在改配置的瞬间已经在跑，或多节点上
        # 另一个节点还没收到移除；此时不能再按旧配置继续同步。
        if not cfg.enabled or not cfg.sync_enabled or cfg.sync_schedule == "off":
            logger.info(
                "LDAP user sync is disabled, skipping. (enabled=%s sync_enabled=%s schedule=%s)",
                cfg.enabled, cfg.sync_enabled, cfg.sync_schedule,
            )
            return

        # sync() 语义：Names 为 None 表示该侧全量，空列表表示该侧不处理
        result = await LdapSyncService.sync(
            create_names=None if cfg.sync_scope in ("both", "create_only") else [],
            refresh_names=None if cfg.sync_scope in ("both", "refresh_only") else [],
            trigger="schedule",
            operator="system",
        )
        logger.info(
            "✅ LDAP user sync finished. created=%s updated=%s skipped=%s failed=%s truncated=%s",
            result["created"], result["updated"],
            len(result["skipped"]), len(result["failed"]),
            result.get("truncated", False),
        )

        # 存量归位**只干跑不落库**。
        #
        # 这个动作是把一批 local 账号翻成 ldap，翻完他们的本地密码登录就失效了，
        # 而且没有回退接口。手工入口刻意默认 dry_run=True 并注释「必须先出名单让人确认」；
        # 定时任务若替管理员按了确认，一旦当晚目录或网络抖动，次日全公司只剩
        # LDAP 一条登录路径（ldap_enabled 也被关掉时两条路同时断）。
        # 因此这里只统计并提示，真正归位保留给同步抽屉里的「确认标记」。
        if cfg.sync_scope in ("both", "create_only"):
            retag = await LdapSyncService.retag_legacy(dry_run=True)
            if retag.get("truncated"):
                logger.warning(
                    "LDAP 存量归位干跑：目录返回达上限 %s，超出部分未纳入统计",
                    retag.get("directory_limit") or 5000,
                )
            pending = len(retag.get("would_tag") or [])
            if pending:
                logger.info(
                    "LDAP 存量归位待确认：%s 个 local 账号在目录里存在，"
                    "请到「用户管理 › 同步 LDAP 用户 › 账号来源归位」执行",
                    pending,
                )
    except Exception as e:  # noqa: BLE001 - 定时任务失败不能刷一屏堆栈
        logger.error(f"❌ Failed to run LDAP user sync job: {e}", exc_info=True)


async def _system_login_log_purge_job():
    """每天清理过期登录日志，保留天数取 login_log_retention_days。"""
    try:
        from app.services.config_service import ConfigService
        from app.services.login_log_service import LoginLogService

        raw = await ConfigService.get("login_log_retention_days") or "180"
        try:
            days = int(raw)
        except (TypeError, ValueError):
            days = 180
        removed = await LoginLogService.purge_expired(days)
        logger.info("🧹 Login log purge finished: retention_days=%s removed=%s", days, removed)

        # 同步日志同一个时间点清理（保留 90 天，比登录日志短两个数量级）
        try:
            from app.services.sync_log_service import SyncLogService

            sync_removed = await SyncLogService.purge_expired()
            logger.info("🧹 Sync log purge finished: removed=%s", sync_removed)
        except Exception as sync_exc:  # noqa: BLE001 - 同步日志清理失败不影响登录日志
            logger.warning("Failed to purge sync logs: %s", sync_exc)
    except Exception as e:  # noqa: BLE001
        logger.error(f"❌ Failed to purge login logs: {e}", exc_info=True)


async def _system_scheduler_reconcile_job():
    """从共享任务库对账，接收关闭本地 scheduler 的 API 节点写入。"""
    # 先对账平台时区：若其他 API 节点修改了 platform_timezone，异步重启调度器使 Cron 生效
    tz_reloading = False
    try:
        tz_reloading = await scheduler_service.reconcile_platform_timezone()
    except Exception as exc:
        logger.warning("Failed to reconcile platform timezone: %s", exc, exc_info=True)

    if not tz_reloading:
        try:
            await scheduler_service.reload_tasks()
            await scheduler_service.reload_saved_report_subscriptions()
            await scheduler_service.reschedule_third_party_user_sync()
            logger.info("🔄 Scheduler task definitions reconciled from database.")
        except Exception as exc:
            logger.warning("Failed to reconcile scheduler task definitions: %s", exc, exc_info=True)
    # 残留 running 状态也必须周期清理：只在 start() 里清一次时，重启那次清理几乎
    # 必然被「死进程残留的锁还没到期」挡掉，之后再没有第二次机会，任务状态会永远
    # 停在「执行中」。这里每 30 秒重试，锁 TTL 到期后的下一轮就能收拾掉。
    try:
        await scheduler_service._cleanup_stale_running_tasks()
    except Exception as exc:
        logger.warning("Failed to clean up stale running tasks: %s", exc, exc_info=True)


async def _saved_report_subscription_wrapper(subscription_id: int, is_manual: bool = False):
    from app.api.portal.endpoints.saved_reports import ExecuteReportRequest, _execute_saved_report_impl
    from app.services.portal_notification_service import PortalNotificationService
    from app.services.notification_service import NotificationService
    from app.services.saved_report_digest_service import (
        build_deterministic_digest,
        enrich_digest_with_ai,
        render_mobile_markdown,
    )
    trigger_label = "手动触发" if is_manual else "定时触发"

    lock_key = _saved_report_lock_key(subscription_id)
    lock_ttl = _TASK_EXEC_LOCK_HEARTBEAT_TTL_SEC
    lock_token = await _acquire_redis_lock(
        lock_key, lock_ttl, label=f"saved_report_subscription {subscription_id}"
    )
    if lock_token is None:
        logger.warning(
            "⏩ Saved report subscription %s skipped: an execution is already in progress (locked).",
            subscription_id,
        )
        return

    lock_heartbeat = _start_lock_heartbeat(lock_key, lock_token, lock_ttl)

    async def send_external(db, subscription, user_id, title, content, *, failure: bool):
        if failure and not (subscription.consecutive_failures == 1 or subscription.consecutive_failures % 3 == 0):
            return
        senders = {
            "dingtalk": NotificationService.send_dingtalk,
            "wechat_work": NotificationService.send_wechat_work,
            "feishu": NotificationService.send_feishu,
            "email": NotificationService.send_email,
        }
        for channel in subscription.external_channels or []:
            sender = senders.get(channel)
            if sender:
                try:
                    ok, error = await sender(db, user_id, title, content)
                    if not ok:
                        logger.warning("Saved report external notification failed: channel=%s error=%s", channel, error)
                except Exception as ext_exc:  # noqa: BLE001 - 单渠道失败不阻断其余渠道
                    logger.warning("Saved report external notification raised: channel=%s error=%s", channel, ext_exc)
                    # 防止前序渠道查库异常污染共享会话，影响后续渠道
                    try:
                        await db.rollback()
                    except Exception:
                        pass

    try:
        # ── 阶段 1（短连接）：校验、执行报表、提交运行状态与告警状态，随后立即归还连接 ──
        executed_ok = False
        subscription = None
        report = None
        user = None
        run = None
        alert_evaluation = None

        async with AsyncSessionLocal() as db:
            subscription = (await db.execute(select(PortalSavedReportSubscription).where(
                PortalSavedReportSubscription.id == subscription_id
            ))).scalar_one_or_none()
            if subscription is None or (subscription.status != "active" and not is_manual):
                return
            report = (await db.execute(select(PortalSavedReport).where(
                PortalSavedReport.id == subscription.report_id
            ))).scalar_one_or_none()
            user = (await db.execute(select(User).where(User.id == subscription.user_id))).scalar_one_or_none()
            if report is None or user is None or user.status != 1 or int(report.owner_user_id) != int(subscription.user_id):
                subscription.status = "error"
                subscription.last_error = "报表所有权或订阅用户状态已失效"
                await db.commit()
                return

            # 提前快照纯标量字段：若 _execute_saved_report_impl 内部异常导致会话失效/对象过期，
            # 防止在 except 分支读取 ORM 属性时触发同步懒加载（MissingGreenlet）
            report_id_snapshot = report.id
            report_title_snapshot = report.title
            user_id_snapshot = user.id

            user_info = {
                "user_id": str(user.id), "user_name": user.user_name, "real_name": user.real_name,
                "role": user.role, "dept_code": user.dept_code, "org_path": user.org_path,
                "extra_data": user.extra_data,
                "is_subscription_task": True,
                "quick_suggestions_forbidden": True,
            }
            try:
                await _execute_saved_report_impl(
                    report.id, ExecuteReportRequest(params=subscription.params or {}), None, user_info, db,
                    trigger_type="scheduled", task_id=subscription.id,
                )
                run = (await db.execute(select(PortalSavedReportRun).where(
                    PortalSavedReportRun.report_id == report.id,
                    PortalSavedReportRun.task_id == subscription.id,
                ).order_by(PortalSavedReportRun.id.desc()).limit(1))).scalar_one_or_none()
                subscription.last_run_id = run.id if run else None
                subscription.last_run_at = platform_now_naive()
                subscription.consecutive_failures = 0
                subscription.last_error = None
                from app.services.saved_report_subscription_service import evaluate_alert_condition
                alert_evaluation = evaluate_alert_condition(
                    getattr(subscription, "alert_condition", None),
                    run.result_snapshot if run else None,
                    getattr(subscription, "alert_state", None),
                )
                subscription.alert_state = alert_evaluation.next_state
                # 先提交报表执行结果与告警状态，随后离开 with 块归还连接，避免 AI 摘要/外部推送占着连接池
                await db.commit()
                executed_ok = True
            except Exception as exc:
                # 先清理可能被 _execute_saved_report_impl 内部异常标脏的事务，避免下面查询/落库 PendingRollbackError
                failure_err = str(getattr(exc, "detail", exc))[:10000]
                try:
                    await db.rollback()
                except Exception:
                    pass
                fresh_sub = (await db.execute(select(PortalSavedReportSubscription).where(
                    PortalSavedReportSubscription.id == subscription_id
                ))).scalar_one_or_none()
                if fresh_sub is None:
                    return
                fresh_sub.last_run_at = platform_now_naive()
                fresh_sub.consecutive_failures = int(fresh_sub.consecutive_failures or 0) + 1
                fresh_sub.last_error = failure_err
                run = (await db.execute(select(PortalSavedReportRun).where(
                    PortalSavedReportRun.report_id == report_id_snapshot,
                    PortalSavedReportRun.task_id == fresh_sub.id,
                ).order_by(PortalSavedReportRun.id.desc()).limit(1))).scalar_one_or_none()
                fresh_sub.last_run_id = run.id if run else None
                title = f"报表运行失败：{report_title_snapshot}"
                failure_content = f"触发方式：{trigger_label}\n{fresh_sub.last_error}"
                await PortalNotificationService.create(
                    db, user_id=user_id_snapshot, title=title,
                    content=failure_content, level="error", resource_type="saved_report_run",
                    resource_id=str(run.id) if run else None,
                    metadata={"report_id": report_id_snapshot, "report_title": report_title_snapshot, "subscription_id": fresh_sub.id},
                )
                # 先持久化失败状态与站内信，再走外部告警，避免外部渠道查库异常回滚失败记录
                await db.commit()
                if fresh_sub.notify_on_failure:
                    async with AsyncSessionLocal() as alert_db:
                        await send_external(alert_db, fresh_sub, user_id_snapshot, title, failure_content, failure=True)
                return

        # ── 阶段 2（无 DB 连接）：构建简报并调用 AI 摘要，绝不持有数据库连接 ──
        if executed_ok and subscription is not None and report is not None and user is not None and alert_evaluation is not None:
            if subscription.notify_on_success and alert_evaluation.hit:
                try:
                    digest = build_deterministic_digest(report, run, subscription.params or {})
                    digest = await enrich_digest_with_ai(
                        digest,
                        enabled=bool(getattr(subscription, "ai_analysis_enabled", True)),
                        analysis_instruction=getattr(subscription, "analysis_instruction", None),
                    )
                    public_base = await get_app_public_url()
                    report_url = (
                        f"{public_base}/dashboard/chat?dataset_portal=1&report_id={report.id}&run_id={run.id}"
                        if public_base and run else ""
                    )

                    # ── 阶段 3（短连接 + 逐渠道隔离）：单渠道异常绝不回滚站内信或其余渠道 ──
                    async with AsyncSessionLocal() as delivery_db:
                        try:
                            async with delivery_db.begin_nested():
                                title, content = render_mobile_markdown(digest, report_url, "inbox")
                                await PortalNotificationService.create(
                                    delivery_db, user_id=user.id, title=title, content=content, level="success",
                                    resource_type="saved_report_run", resource_id=str(run.id) if run else None,
                                    metadata={
                                        "report_id": report.id,
                                        "report_title": report.title,
                                        "subscription_id": subscription.id,
                                        "digest_mode": digest.get("generation_mode"),
                                        "trigger_evidence": alert_evaluation.evidence,
                                    },
                                )
                                if run:
                                    delivery_db.add(PortalSavedReportDigestDelivery(
                                        run_id=run.id, subscription_id=subscription.id, channel="inbox",
                                        digest_payload=digest, trigger_evidence=alert_evaluation.evidence,
                                        title=title, content=content, status="success",
                                        ai_status=digest.get("ai_status") or "disabled", sent_at=platform_now_naive(),
                                    ))
                            await delivery_db.commit()
                        except Exception as inbox_error:
                            logger.exception("Saved report inbox digest delivery failed: %s", type(inbox_error).__name__)
                            try:
                                await delivery_db.rollback()
                            except Exception:
                                pass

                        senders = {
                            "dingtalk": NotificationService.send_dingtalk,
                            "wechat_work": NotificationService.send_wechat_work,
                            "feishu": NotificationService.send_feishu,
                            "email": NotificationService.send_email,
                        }
                        for channel in subscription.external_channels or []:
                            sender = senders.get(channel)
                            if sender is None:
                                continue
                            channel_title, channel_content = render_mobile_markdown(digest, report_url, channel)
                            try:
                                ok, error = await sender(delivery_db, user.id, channel_title, channel_content)
                            except Exception as channel_exc:  # noqa: BLE001 - 单渠道异常隔离
                                ok, error = False, str(channel_exc)
                                logger.warning(
                                    "Saved report digest external sender raised: channel=%s error=%s",
                                    channel, channel_exc,
                                )
                                # 清理可能被 sender 内部查询污染的事务状态（前序已 commit，不影响已提交记录）
                                try:
                                    await delivery_db.rollback()
                                except Exception:
                                    pass
                            if not ok:
                                logger.warning("Saved report digest delivery failed: channel=%s error=%s", channel, error)
                            if run:
                                try:
                                    async with delivery_db.begin_nested():
                                        delivery_db.add(PortalSavedReportDigestDelivery(
                                            run_id=run.id, subscription_id=subscription.id, channel=channel,
                                            digest_payload=digest, trigger_evidence=alert_evaluation.evidence,
                                            title=channel_title, content=channel_content,
                                            status="success" if ok else "failed",
                                            error_message=None if ok else error,
                                            ai_status=digest.get("ai_status") or "disabled",
                                            sent_at=platform_now_naive(),
                                        ))
                                    await delivery_db.commit()
                                except Exception as audit_exc:
                                    logger.warning(
                                        "Saved report digest audit write failed: channel=%s error=%s",
                                        channel, audit_exc,
                                    )
                                    try:
                                        await delivery_db.rollback()
                                    except Exception:
                                        pass
                except Exception as digest_error:
                    logger.exception("Saved report digest generation or audit failed: %s", type(digest_error).__name__)
    finally:
        await _stop_lock_heartbeat(lock_heartbeat)
        await _release_redis_lock(
            lock_key, lock_token, label=f"saved_report_subscription {subscription_id}"
        )


def _append_url_query(url: str, params: Dict[str, Any]) -> str:
    """把驱动参数拼到 SQLAlchemy URL 的 query 上（已存在同名参数则不覆盖）。"""
    query = url.split("?", 1)[1] if "?" in url else ""
    existing_keys = {part.split("=", 1)[0] for part in query.split("&") if part}
    extra = [
        f"{key}={value}"
        for key, value in params.items()
        if key not in existing_keys and value is not None
    ]
    if not extra:
        return url
    separator = "&" if query else "?"
    return f"{url}{separator}{'&'.join(extra)}"


def _build_jobstore_url() -> str:
    """给 APScheduler jobstore 的**同步**连接串补上驱动级超时。

    为什么必须补：``SQLAlchemyJobStore`` 用的是同步 pymysql/psycopg，而
    ``AsyncIOScheduler.start()`` 与随后每一次 ``add_job()`` 都在**事件循环线程里**
    直接执行 SQL。两个坏处叠加起来就是「启动无声挂死」：

    - 默认没有 connect/read 超时：主库不可达时 SYN 重传要挂 1~2 分钟；
    - 同步执行会堵住事件循环，``asyncio.wait_for`` 的计时器根本轮不上，
      上层再怎么加 deadline 都救不回来。

    更常见也更隐蔽的一种卡法是「库是通的、但表被元数据锁挡住」：迁移脚本里的
    ``ALTER TABLE`` 未提交时，jobstore 建表/写入等 MDL 会一直等下去，MySQL 默认
    ``lock_wait_timeout`` 是一年，等于永久。补上 read/write 超时后，这类等待会变成
    N 秒后的驱动异常，由 ``app/main.py`` lifespan 里已有的 ``except`` 降级成
    「服务以无调度器状态运行」，而不是整个 API 起不来。
    """
    params: Dict[str, Any] = {"connect_timeout": settings.DATABASE_CONNECT_TIMEOUT}
    if settings.normalized_database_type != "postgresql":
        # pymysql 支持语句级读写超时；libpq（psycopg）没有对应参数，pg 侧只能靠
        # connect_timeout + 服务端自身的 statement_timeout。
        params["read_timeout"] = settings.DATABASE_SYNC_READ_TIMEOUT
        params["write_timeout"] = settings.DATABASE_SYNC_READ_TIMEOUT
    return _append_url_query(settings.DATABASE_SYNC_URL, params)


class TaskSchedulerService:
    _instance = None
    _scheduler: Optional[AsyncIOScheduler] = None
    _leader_lock_token: Optional[str] = None
    _leader_heartbeat: Optional[asyncio.Task] = None
    _standby_task: Optional[asyncio.Task] = None
    _reconcile_jobs_cache: Optional[Dict[str, Any]] = None
    _tz_reloading: bool = False
    _stopping: bool = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(TaskSchedulerService, cls).__new__(cls)
        return cls._instance

    async def _stop_standby_loop(self) -> None:
        task = self._standby_task
        self._standby_task = None
        if task is not None and not task.done():
            current = asyncio.current_task()
            if task is not current:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

    def _ensure_standby_loop(self) -> None:
        """抢锁失败后进入 Standby 待命：滚动发布或主节点崩溃后自动接管 Leader。"""
        if self._stopping:
            return
        if self._standby_task is not None and not self._standby_task.done():
            return

        async def _standby_loop() -> None:
            while not self._stopping:
                await asyncio.sleep(_SCHEDULER_LEADER_RETRY_INTERVAL_SEC)
                if self._stopping:
                    return
                if self._scheduler and self._scheduler.running:
                    return
                try:
                    await self.start(_from_standby=True)
                    if self._scheduler and self._scheduler.running:
                        logger.info("✅ Standby 节点已接管调度器 Leader 租约并成功启动 APScheduler。")
                        return
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Standby 节点尝试接管调度器失败，将继续重试: %s", exc, exc_info=True)

        self._standby_task = asyncio.create_task(_standby_loop())

    async def _on_leader_lock_lost(self) -> None:
        """Leader 租约丢失（如 Redis 重启/网络分区）时立刻停用本地调度器并切回 Standby，杜绝脑裂双跑。"""
        logger.error(
            "⚠️ 调度器 Leader 租约丢失（%s），立即停止本地 APScheduler 并切回 Standby 待命模式。",
            _SCHEDULER_LEADER_LOCK_KEY,
        )
        self._leader_lock_token = None
        self._leader_heartbeat = None
        if self._scheduler:
            try:
                if self._scheduler.running:
                    self._scheduler.shutdown(wait=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Shutdown scheduler after losing leader lock failed: %s", exc)
            self._scheduler = None
        if not self._stopping:
            self._ensure_standby_loop()

    async def _release_leader_lock(self) -> None:
        await _stop_lock_heartbeat(self._leader_heartbeat)
        self._leader_heartbeat = None
        if self._leader_lock_token:
            await _release_redis_lock(
                _SCHEDULER_LEADER_LOCK_KEY,
                self._leader_lock_token,
                label="scheduler_leader",
            )
            self._leader_lock_token = None

    async def start(self, *, _from_standby: bool = False, _from_reload: bool = False):
        if not _from_standby and not _from_reload:
            self._stopping = False
        if self._stopping:
            return
        if self._scheduler and self._scheduler.running:
            return

        # 多副本 / 滚动发布 / uvicorn --workers > 1 防双跑保护：
        # 仅持有 Leader 租约锁的实例拉起 APScheduler；未抢到锁时转入 Standby 定期重试接管，
        # 避免 K8s RollingUpdate 或单机崩溃重启后陷入永久无调度器状态。
        # 无 Redis 时 _acquire_redis_lock 返回空串降级放行，保证单实例正常启动。
        leader_token = await _acquire_redis_lock(
            _SCHEDULER_LEADER_LOCK_KEY,
            _SCHEDULER_LEADER_LOCK_TTL_SEC,
            label="scheduler_leader",
        )
        if leader_token is None:
            logger.warning(
                "⏳ 调度器 Leader 租约（%s）当前由其他存活节点持有，本节点进入 Standby 待命模式"
                "（每 %ss 重试接管；若非滚动发布/高可用部署，请检查是否多节点同时开启了 TASK_SCHEDULER_ENABLED=true）。",
                _SCHEDULER_LEADER_LOCK_KEY,
                _SCHEDULER_LEADER_RETRY_INTERVAL_SEC,
            )
            if not _from_standby and not self._stopping:
                self._ensure_standby_loop()
            return

        self._leader_lock_token = leader_token or None
        self._leader_heartbeat = _start_lock_heartbeat(
            _SCHEDULER_LEADER_LOCK_KEY,
            leader_token,
            _SCHEDULER_LEADER_LOCK_TTL_SEC,
            on_lost=self._on_leader_lock_lost,
        )

        try:
            # jobstore 是同步驱动：连接串必须自带 connect/read 超时，否则库不可达或
            # 表被元数据锁挡住时会在事件循环线程里无限期等待（详见 _build_jobstore_url）。
            db_url = _build_jobstore_url()
            # Use a custom table name to ensure a clean slate and match project conventions
            job_stores = {
                # jobstore 是同步 engine，且会长期持有连接：MySQL 重启或 wait_timeout
                # 到点后旧连接失效且不会自愈（默认没有 pre_ping/recycle），表现为
                # 调度任务静默停摆。这里与主库保持同样的回收策略。
                'default': SQLAlchemyJobStore(
                    url=db_url,
                    tablename='ai_agent_scheduler_jobs',
                    engine_options={
                        "pool_pre_ping": True,
                        "pool_recycle": settings.MYSQL_POOL_RECYCLE,
                    },
                )
            }
            from pytz import timezone
            from app.services.platform_timezone import get_cached_platform_timezone, refresh_platform_timezone

            # 这次读库是启动链上的第二个挂起点：它读 system_configs，库被元数据锁挡住时
            # 会一直等下去。调用方（lifespan）虽然也有 deadline，但这里先自己掐表，
            # 让「卡在读配置」这件事有独立的、语义明确的日志，而不是笼统的装载超时。
            try:
                await asyncio.wait_for(refresh_platform_timezone(), timeout=5)
            except asyncio.TimeoutError:
                logger.warning(
                    "刷新平台时区超时（5s），调度器沿用上一次缓存的时区继续装载，"
                    "请检查主库 system_configs 是否被锁或不可达。"
                )
            except Exception as exc:
                logger.warning("Failed to refresh platform timezone before scheduler start: %s", exc)

            tz = timezone(get_cached_platform_timezone())

            # 启动前再次确认尚未进入停止流程（防止 stop() 与 refresh_platform_timezone 并发交错）
            if self._stopping:
                await self._release_leader_lock()
                return

            # 先启动局部实例、成功后再挂到 self 上：start() 内部会同步建表（jobstore
            # start），一旦它超时/报错，self._scheduler 保持 None，shutdown 路径不会再去
            # 碰一个半初始化的调度器（sync shutdown 同样会同步访问 jobstore）。
            scheduler = AsyncIOScheduler(jobstores=job_stores, timezone=tz)
            boot_started = time.monotonic()
            scheduler.start()
            self._scheduler = scheduler
            logger.info(
                "⏱️ APScheduler 启动完成（jobstore 建连/建表就绪）耗时 %.2fs",
                time.monotonic() - boot_started,
            )

            # 注册系统日志与分区清理常驻任务，每日凌晨 2:00 运行
            self._scheduler.add_job(
                _system_audit_log_maintenance_job,
                CronTrigger(hour=2, minute=0, timezone=tz),
                id="system_audit_log_maintenance",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
            )

            # 注册系统记忆降噪合并任务，每日凌晨 3:00 运行
            self._scheduler.add_job(
                _system_memory_consolidation_job,
                CronTrigger(hour=3, minute=0, timezone=tz),
                id="system_memory_consolidation",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
            )

            # 注册知识库运营数据归并同步任务，每日凌晨 3:30 运行
            self._scheduler.add_job(
                _system_knowledge_metrics_sync_job,
                CronTrigger(hour=3, minute=30, timezone=tz),
                id="system_knowledge_metrics_sync",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
            )

            # 注册平台版本检测任务，每日凌晨 4:00 运行
            # （错开上面三条常驻任务，别在同一个时间窗口抢外部请求与 DB IO）
            self._scheduler.add_job(
                _system_update_check_job,
                CronTrigger(hour=4, minute=0, timezone=tz),
                id="system_update_check",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
            )

            # 注册 MCP 工具定义探测任务，每日凌晨 4:30 运行
            # 只读探测：发现远端定义与本地不一致时写变更记录 + 通知管理员，不改动任何工具。
            self._scheduler.add_job(
                _system_mcp_definition_probe_job,
                CronTrigger(hour=4, minute=30, timezone=tz),
                id="system_mcp_definition_probe",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
            )

            # API 节点可能关闭本地调度器；由唯一的启用节点定期从任务库对账，
            # 让新增、修改、停用和删除在不重启调度节点的情况下最终生效。
            self._scheduler.add_job(
                _system_scheduler_reconcile_job,
                IntervalTrigger(seconds=SCHEDULER_RECONCILE_INTERVAL_SEC, timezone=tz),
                id="system_scheduler_reconcile",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=SCHEDULER_RECONCILE_INTERVAL_SEC,
            )

            await self.reschedule_third_party_user_sync()
            # LDAP 同步与登录日志清理同样需要「启动 + 30s 对账」重新注册，
            # 否则多节点重启后任务会丢（与第三方同步同样的坑）。
            #
            # 但这两个必须各自隔离：外层 except 是 BaseException，它会
            # shutdown 整个调度器再 re-raise。LDAP 配置异常不该让全平台
            # 的定时任务（含第三方同步、报表订阅、AI 任务）一起停摆。
            for label, factory in (
                ("ldap_user_sync", self.reschedule_ldap_user_sync),
                ("login_log_purge", self.ensure_login_log_purge_job),
            ):
                try:
                    await factory()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "注册 %s 定时任务失败（不影响其它任务）: %s", label, exc, exc_info=True
                    )

            now = datetime.now(tz)
            logger.info(
                "🚀 Agent Task Scheduler started (tz=%s). Current Scheduler Time: %s",
                get_cached_platform_timezone(),
                now,
            )
            await self.reload_tasks()
            await self.reload_saved_report_subscriptions()
            await self._cleanup_stale_running_tasks()
        except BaseException:
            # 捕获 BaseException（包含 Python 3.11 的 asyncio.CancelledError），
            # 确保启动超时取消时也能立即释放 Leader 租约与心跳任务。
            if self._scheduler:
                try:
                    if self._scheduler.running:
                        self._scheduler.shutdown(wait=False)
                except Exception:
                    pass
                self._scheduler = None
            await self._release_leader_lock()
            raise

    async def _cleanup_stale_running_tasks(self):
        """清理残留的 running 状态：进程崩溃/重启会让 metrics 永远停在「正在执行」。

        启动时调一次，之后由 30 秒周期的对账 Job 反复调用——只清一次的话，重启那次
        几乎总会被「死进程的锁还没到期」挡掉，之后再无人收拾。

        安全边界：
        - 本进程正在执行的任务（_LOCAL_RUNNING_TASK_IDS）绝不误杀；
        - Redis 不可用或查询锁异常时跳过清理（30 秒后重试），绝不把抖动当成无锁而误杀正常长任务。
        """
        if redis.redis_client is None:
            logger.debug("Skipping stale running task cleanup: Redis unavailable.")
            return

        try:
            async with AsyncSessionLocal() as session:
                result = await session.execute(select(AgentScheduledTask))
                tasks = result.scalars().all()
                cleaned = 0
                for task in tasks:
                    metrics = _task_metrics(task)
                    if metrics.get("last_status") != "running":
                        continue
                    if task.id in _LOCAL_RUNNING_TASK_IDS:
                        continue  # 本节点正在执行
                    try:
                        if await redis.redis_client.get(_task_execution_lock_key(task.id)):
                            continue  # 本节点或其他节点正在执行
                    except Exception as lock_err:
                        logger.warning(
                            "Skip stale running cleanup for task %s: failed to inspect Redis lock: %s",
                            task.id,
                            lock_err,
                        )
                        continue
                    metrics["last_status"] = "failed"
                    metrics["last_message"] = "执行被中断"
                    metrics["last_error"] = "检测到服务重启，上一次执行未正常结束"
                    metrics["last_finished_at"] = _now_iso()
                    await _write_task_metrics(session, task, metrics)
                    cleaned += 1
                if cleaned:
                    logger.info("🧹 Cleaned up %s stale 'running' task metric(s).", cleaned)
        except Exception as exc:
            logger.warning("Failed to clean up stale running tasks: %s", exc, exc_info=True)

    async def _shutdown_local_scheduler(self) -> None:
        if self._scheduler:
            if self._scheduler.running:
                self._scheduler.shutdown(wait=False)
            self._scheduler = None
            logger.info("🛑 Agent Task Scheduler stopped.")
        await self._release_leader_lock()

    async def stop(self):
        self._stopping = True
        await self._stop_standby_loop()
        await self._shutdown_local_scheduler()

    async def apply_platform_timezone_change(self) -> None:
        """Reboot scheduler so Cron jobs pick up the new platform timezone."""
        if not self._scheduler or self._tz_reloading or self._stopping:
            return
        self._tz_reloading = True
        try:
            logger.info(
                "♻️ Reloading scheduler after platform timezone change → %s",
                get_cached_platform_timezone(),
            )
            await self._shutdown_local_scheduler()
            if self._stopping:
                return
            await self.start(_from_reload=True)
        finally:
            self._tz_reloading = False

    async def reconcile_platform_timezone(self) -> bool:
        """对账数据库中的平台时区：多节点下若非调度节点修改了时区，异步重载本调度器。"""
        if not self._scheduler or self._tz_reloading or self._stopping:
            return False

        from app.services.config_service import ConfigService
        from app.services.platform_timezone import (
            DEFAULT_PLATFORM_TIMEZONE,
            PLATFORM_TIMEZONE_CONFIG_KEY,
            set_cached_platform_timezone,
            validate_timezone_name,
        )
        from app.services.ai.time_anchor import get_default_timezone

        raw = await ConfigService.get(PLATFORM_TIMEZONE_CONFIG_KEY, DEFAULT_PLATFORM_TIMEZONE)
        desired_tz = validate_timezone_name(raw, fallback=DEFAULT_PLATFORM_TIMEZONE)
        tz_obj = getattr(self._scheduler, "timezone", None)
        raw_zone = getattr(tz_obj, "zone", None) or getattr(tz_obj, "key", None)
        if isinstance(raw_zone, str) and raw_zone:
            current_tz = raw_zone
        elif isinstance(tz_obj, str) and tz_obj:
            current_tz = tz_obj
        else:
            current_tz = get_cached_platform_timezone()
        if desired_tz == current_tz and desired_tz == get_cached_platform_timezone():
            return False

        set_cached_platform_timezone(desired_tz)
        get_default_timezone.cache_clear()
        logger.info(
            "🌍 Detected platform timezone change in database (%s → %s), scheduling reload.",
            current_tz,
            desired_tz,
        )
        spawn_background_task(
            self.apply_platform_timezone_change(),
            label="reconcile_platform_timezone",
        )
        return True

    async def reload_tasks(self):
        if not self._scheduler:
            return

        # 一次性读取当前全部 Job 快照，消除 N+1 同步 SQLAlchemyJobStore 查询对事件循环的阻塞
        existing_jobs = {job.id: job for job in self._scheduler.get_jobs()}
        active_task_ids = set()
        prev_cache = self._reconcile_jobs_cache
        self._reconcile_jobs_cache = existing_jobs
        try:
            async with AsyncSessionLocal() as session:
                stmt = select(AgentScheduledTask).where(AgentScheduledTask.status == 1)
                result = await session.execute(stmt)
                tasks = result.scalars().all()
                for task in tasks:
                    active_task_ids.add(task.id)
                    await self._add_job_to_memory(task)
        finally:
            self._reconcile_jobs_cache = prev_cache

        for job_id in list(existing_jobs.keys()):
            task_id = _task_id_from_job_id(job_id)
            if task_id is not None and task_id not in active_task_ids:
                if self._scheduler.get_job(job_id):
                    self._scheduler.remove_job(job_id)
        logger.info(f"Loaded {len(tasks)} active tasks into scheduler.")

    async def reload_saved_report_subscriptions(self):
        if not self._scheduler:
            return

        existing_jobs = {job.id: job for job in self._scheduler.get_jobs()}
        active_subscription_ids = set()
        prev_cache = self._reconcile_jobs_cache
        self._reconcile_jobs_cache = existing_jobs
        try:
            async with AsyncSessionLocal() as session:
                result = await session.execute(select(PortalSavedReportSubscription).where(
                    PortalSavedReportSubscription.status == "active"
                ))
                subscriptions = result.scalars().all()
                for subscription in subscriptions:
                    active_subscription_ids.add(subscription.id)
                    try:
                        await self.upsert_saved_report_subscription(subscription)
                    except Exception as e:
                        # 单条订阅装载失败不得中断其余订阅（曾经会让后续订阅全部不排期，
                        # 甚至在 start() 里冒泡导致应用启动失败）
                        logger.error(
                            f"❌ Failed to schedule subscription {subscription.id}: {e}", exc_info=True
                        )
        finally:
            self._reconcile_jobs_cache = prev_cache

        for job_id in list(existing_jobs.keys()):
            subscription_id = _saved_report_subscription_id_from_job_id(job_id)
            if subscription_id is not None and subscription_id not in active_subscription_ids:
                if self._scheduler.get_job(job_id):
                    self._scheduler.remove_job(job_id)
        logger.info("Loaded %s active saved report subscriptions into scheduler.", len(subscriptions))

    async def upsert_saved_report_subscription(self, subscription: PortalSavedReportSubscription):
        if not self._scheduler:
            return
        job_id = f"saved_report_subscription_{subscription.id}"
        jobs_cache = self._reconcile_jobs_cache
        existing_job = (
            jobs_cache.get(job_id)
            if jobs_cache is not None
            else self._scheduler.get_job(job_id)
        )
        try:
            trigger = CronTrigger.from_crontab(
                to_apscheduler_crontab(subscription.cron_expr),
                timezone=subscription.timezone or get_cached_platform_timezone(),
            )
        except (ValueError, KeyError) as e:
            # 历史脏表达式（6 段、日 + 周同时限定等）不能拖垮整个装载流程：
            # 这里只跳过这一条，并摘掉可能残留的旧 job，避免继续按旧排期运行。
            logger.error(
                f"❌ Subscription {subscription.id} has invalid cron_expr '{subscription.cron_expr}': {e}. "
                f"Skipping scheduling. Please fix the cron expression in the subscription settings."
            )
            if existing_job:
                self._scheduler.remove_job(job_id)
            return
        if existing_job and subscription.status == "active" and repr(existing_job.trigger) == repr(trigger):
            return
        if existing_job:
            self._scheduler.remove_job(job_id)
        if subscription.status == "active":
            self._scheduler.add_job(
                _saved_report_subscription_wrapper,
                trigger,
                id=job_id, args=[subscription.id], replace_existing=True, misfire_grace_time=3600,
            )

    async def remove_saved_report_subscription(self, subscription_id: int):
        if not self._scheduler:
            return
        job_id = f"saved_report_subscription_{subscription_id}"
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)

    @staticmethod
    def _compute_next_fire_time(
        cron_expr: Optional[str],
        *,
        timezone_name: Optional[str] = None,
    ) -> Optional[datetime]:
        """多节点下本节点未启用本地调度器时，直接用 CronTrigger 兜底计算下次执行时间。"""
        if not cron_expr:
            return None
        try:
            from pytz import timezone as pytz_timezone

            tz = pytz_timezone(timezone_name or get_cached_platform_timezone())
            trigger = CronTrigger.from_crontab(to_apscheduler_crontab(cron_expr), timezone=tz)
            return trigger.get_next_fire_time(None, datetime.now(tz))
        except Exception:  # noqa: BLE001 - 非法表达式返回 None，不阻断列表
            return None

    def get_saved_report_subscription_next_run_time(
        self,
        subscription_id: int,
        *,
        cron_expr: Optional[str] = None,
        status: Optional[str] = None,
        timezone_name: Optional[str] = None,
    ) -> Optional[datetime]:
        if self._scheduler:
            job = self._scheduler.get_job(f"saved_report_subscription_{subscription_id}")
            return job.next_run_time if job else None
        if status == "active" and cron_expr:
            return self._compute_next_fire_time(cron_expr, timezone_name=timezone_name)
        return None

    async def _add_job_to_memory(self, task: AgentScheduledTask):
        if not self._scheduler:
            return

        job_id = f"task_{task.id}"
        jobs_cache = self._reconcile_jobs_cache
        existing_job = (
            jobs_cache.get(job_id)
            if jobs_cache is not None
            else self._scheduler.get_job(job_id)
        )
        try:
            # 先走平台口径校验（5 段 + 「日」与「周」不得同时限定）：APScheduler 会接受
            # `0 0 1 * 1` 这类表达式并按 AND 语义排期，结果几乎永不触发且不报错。
            # 老库里遗留的这类任务必须落到下面的清理分支，而不是继续占着一个假排期。
            validate_standard_crontab(task.cron_expr)
            trigger = CronTrigger.from_crontab(
                to_apscheduler_crontab(task.cron_expr),
                timezone=get_cached_platform_timezone(),
            )
        except (ValueError, KeyError) as e:
            logger.error(
                f"❌ Task {task.id} ('{task.name}') has invalid cron_expr '{task.cron_expr}': {e}. "
                f"Skipping scheduling. Please fix the cron expression in the task configuration."
            )
            # 摘除可能残留的旧 Job 及重试 Job，避免任务配置失效后仍按旧排期执行
            has_any_task_job = jobs_cache is None or any(
                _task_id_from_job_id(jid) == task.id for jid in jobs_cache
            )
            if has_any_task_job:
                await self.remove_task(task.id)
            return

        if existing_job and repr(existing_job.trigger) == repr(trigger):
            return

        # Defensive cleanup: remove if exists
        if existing_job:
            self._scheduler.remove_job(job_id)
            logger.info(f"Removed stale job {job_id} from memory")

        try:
            # Use top-level wrapper function
            self._scheduler.add_job(
                _scheduled_task_wrapper,
                trigger,
                id=job_id,
                args=[task.id],
                replace_existing=True,
                misfire_grace_time=3600
            )
            next_run = self.get_next_run_time(task.id)
            logger.info(f"✅ Successfully scheduled task {task.id} ('{task.name}'). Next run: {next_run}")
        except Exception as e:
            logger.error(f"❌ Failed to schedule task {task.id}: {e}", exc_info=True)

    async def run_task(self, task_id: int, is_manual: bool = False):
        """External entry point for manual triggering."""
        await _scheduled_task_wrapper(task_id, is_manual=is_manual)

    async def upsert_task(self, task: AgentScheduledTask):
        if not self._scheduler:
            logger.warning(f"⚠️ Scheduler not running, skipping upsert for task {task.id}")
            return

        if task.status == 1:
            await self._add_job_to_memory(task)
        else:
            # 暂停/停用时同步摘掉可能待触发的重试 Job，避免残留
            await self.remove_task(task.id)

    async def remove_task(self, task_id: int):
        """彻底摘除任务的调度 Job（含未执行的重试 Job），用于删除任务/删除用户。"""
        if not self._scheduler:
            return
        job_ids = [f"task_{task_id}"] + [
            f"task_{task_id}_retry_{attempt}" for attempt in range(1, MAX_TASK_RETRIES + 1)
        ]
        for job_id in job_ids:
            if self._scheduler.get_job(job_id):
                self._scheduler.remove_job(job_id)

    def get_next_run_time(
        self,
        task_id: int,
        *,
        cron_expr: Optional[str] = None,
        status: Optional[int] = None,
    ) -> Optional[datetime]:
        if self._scheduler:
            job = self._scheduler.get_job(f"task_{task_id}")
            return job.next_run_time if job else None
        if status == 1 and cron_expr:
            return self._compute_next_fire_time(cron_expr)
        return None

    async def reschedule_third_party_user_sync(self, config=None):
        """根据第三方用户同步配置注册/移除定时任务（幂等，供启动与 30s 对账调用）。"""
        if not self._scheduler:
            return

        from pytz import timezone
        from app.services.user_sync_service import UserSyncService

        tz = timezone(get_cached_platform_timezone())
        job_id = "system_third_party_user_sync"
        existing_job = self._scheduler.get_job(job_id)

        cfg = config or await UserSyncService.get_config()
        if not cfg.enabled or cfg.schedule == "off":
            if existing_job:
                self._scheduler.remove_job(job_id)
                logger.info("Third-party user sync scheduler: disabled (removed job)")
            return

        cron_kwargs = UserSyncService.schedule_to_cron(cfg.schedule)
        if not cron_kwargs:
            if existing_job:
                self._scheduler.remove_job(job_id)
            return

        trigger = CronTrigger(timezone=tz, **cron_kwargs)
        if existing_job and repr(existing_job.trigger) == repr(trigger):
            return

        if existing_job:
            self._scheduler.remove_job(job_id)

        self._scheduler.add_job(
            _system_third_party_user_sync_job,
            trigger,
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
        )
        logger.info("Third-party user sync scheduler registered: schedule=%s", cfg.schedule)

    async def reschedule_ldap_user_sync(self, config=None):
        """按 ldap_sync_schedule 注册/移除 LDAP 同步任务（幂等）。"""
        if not self._scheduler:
            return

        from pytz import timezone

        from app.services.ldap_config import load_ldap_config

        tz = timezone(get_cached_platform_timezone())
        job_id = "system_ldap_user_sync"
        existing_job = self._scheduler.get_job(job_id)

        cfg = config or await load_ldap_config()
        # 两个开关都开才跑：关同步要能立刻移除任务（管理员明确要求「禁用后之前
        # 注册的同步任务也要删掉」），关登录时同步也没有意义（连不上目录）。
        runnable = cfg.enabled and cfg.sync_enabled
        cron_kwargs = _ldap_schedule_to_cron(cfg.sync_schedule) if runnable else None
        if not cron_kwargs:
            if existing_job:
                self._scheduler.remove_job(job_id)
                logger.info(
                    "LDAP user sync scheduler: 已移除任务（enabled=%s sync_enabled=%s schedule=%s）",
                    cfg.enabled, cfg.sync_enabled, cfg.sync_schedule,
                )
            return

        trigger = CronTrigger(timezone=tz, **cron_kwargs)
        if existing_job and repr(existing_job.trigger) == repr(trigger):
            return
        if existing_job:
            self._scheduler.remove_job(job_id)

        self._scheduler.add_job(
            _system_ldap_user_sync_job,
            trigger,
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
        )
        logger.info("LDAP user sync scheduler registered: schedule=%s", cfg.sync_schedule)

    async def ensure_login_log_purge_job(self):
        """登录日志清理任务不随 LDAP 开关变化，独立注册一次即可。"""
        if not self._scheduler:
            return

        from pytz import timezone

        job_id = "system_login_log_purge"
        if self._scheduler.get_job(job_id):
            return
        tz = timezone(get_cached_platform_timezone())
        self._scheduler.add_job(
            _system_login_log_purge_job,
            CronTrigger(timezone=tz, hour=3, minute=10),
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=SYSTEM_JOB_MISFIRE_GRACE_TIME_SEC,
        )
        logger.info("Login log purge scheduler registered: 每天 03:10")

scheduler_service = TaskSchedulerService()
