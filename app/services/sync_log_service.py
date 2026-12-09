"""同步日志服务：写入、查询、清理。

写入必须**完全旁路** —— 与 app/services/login_log_service.py 同一套思路：
同步本身已经跑完了，日志写不进去是运维问题，不能让管理员看到「同步失败」，
更不能把已经建好的账号回滚掉。

保留期 90 天：同步一天最多 24 条（每小时档），90 天不过两千行，
比登录日志小两个数量级，但足够回答「上周那次同步为什么少了 3 个人」。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import AsyncSessionLocal
from app.models.sync_log import (
    SYNC_SOURCE_LDAP,
    SYNC_SOURCE_THIRD_PARTY,
    SYNC_TRIGGER_MANUAL,
    SYNC_TRIGGER_SCHEDULE,
    SyncLog,
)

logger = logging.getLogger(__name__)

#: 保留天数。清理挂在每天 03:10 的审计维护任务里。
SYNC_LOG_RETENTION_DAYS = 90

#: 合法来源与触发方式（查询接口据此校验入参）
VALID_SOURCES = (SYNC_SOURCE_LDAP, SYNC_SOURCE_THIRD_PARTY)
VALID_TRIGGERS = (SYNC_TRIGGER_SCHEDULE, SYNC_TRIGGER_MANUAL)


class SyncLogService:
    @staticmethod
    async def record(
        *,
        source: str,
        trigger: str,
        mode: str,
        created: int = 0,
        updated: int = 0,
        skipped: int = 0,
        failed: int = 0,
        duration_ms: int = 0,
        operator: str = "",
        error_summary: str = "",
        detail: Optional[Dict[str, Any]] = None,
        db: Optional[AsyncSession] = None,
    ) -> None:
        """写一条同步记录。**任何异常都吞掉**，只告警。

        这条约束是刻意的：日志是观测手段，不是业务流程的一部分。
        如果在这里抛错，管理员会看到「同步失败」而实际账号已经建好了。
        """
        session, is_local = await SyncLogService._get_session(db)
        try:
            session.add(
                SyncLog(
                    source=(source or "").strip()[:32] or SYNC_SOURCE_LDAP,
                    trigger_type=(trigger or "").strip()[:16] or SYNC_TRIGGER_MANUAL,
                    mode=(mode or "").strip()[:32] or "both",
                    created=max(0, int(created or 0)),
                    updated=max(0, int(updated or 0)),
                    skipped_count=max(0, int(skipped or 0)),
                    failed_count=max(0, int(failed or 0)),
                    duration_ms=max(0, int(duration_ms or 0)),
                    operator=(operator or "")[:64],
                    error_summary=(error_summary or "")[:500],
                    detail_json=json.dumps(detail, ensure_ascii=False)[:60000]
                    if detail
                    else None,
                    created_at=datetime.now(),
                )
            )
            await session.commit()
        except Exception as exc:  # noqa: BLE001 - 日志失败绝不外抛
            logger.warning("写入同步日志失败（不影响同步本身）: %s", exc)
            try:
                await session.rollback()
            except Exception:  # pragma: no cover
                pass
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def _get_session(db: Optional[AsyncSession]):
        if db is not None:
            return db, False
        return AsyncSessionLocal(), True

    @staticmethod
    async def list_logs(
        *,
        source: str,
        trigger: Optional[str] = None,
        only_failed: bool = False,
        days: Optional[int] = None,
        limit: int = 20,
        offset: int = 0,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """分页查询某个来源的同步记录（不含明细，明细单独取）。"""
        session, is_local = await SyncLogService._get_session(db)
        try:
            stmt = select(SyncLog).where(SyncLog.source == source)
            if trigger in VALID_TRIGGERS:
                stmt = stmt.where(SyncLog.trigger_type == trigger)
            if only_failed:
                # 「有失败」包括两种情况：个别人失败（failed_count>0），
                # 或整次失败（error_summary 非空）
                stmt = stmt.where(
                    (SyncLog.failed_count > 0) | (SyncLog.error_summary != "")
                )
            if days and days > 0:
                since = datetime.now() - timedelta(days=days)
                stmt = stmt.where(SyncLog.created_at >= since)

            total = (
                await session.execute(
                    select(func.count()).select_from(stmt.subquery())
                )
            ).scalar() or 0

            rows = (
                (
                    await session.execute(
                        stmt.order_by(SyncLog.created_at.desc(), SyncLog.id.desc())
                        .limit(max(1, min(limit, 100)))
                        .offset(max(0, offset))
                    )
                )
                .scalars()
                .all()
            )
            items: List[Dict[str, Any]] = [row.to_dict() for row in rows]
            return {"items": items, "total": int(total)}
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def get_detail(log_id: int, db: Optional[AsyncSession] = None) -> Optional[Dict[str, Any]]:
        """取单条记录（含失败明细）。点开某一行时才调用。"""
        session, is_local = await SyncLogService._get_session(db)
        try:
            row = await session.get(SyncLog, int(log_id))
            return row.to_dict(include_detail=True) if row else None
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def latest(source: str, db: Optional[AsyncSession] = None) -> Optional[Dict[str, Any]]:
        """最近一条记录。参数页的「上次同步」摘要用它，不解析明细。"""
        session, is_local = await SyncLogService._get_session(db)
        try:
            row = (
                await session.execute(
                    select(SyncLog)
                    .where(SyncLog.source == source)
                    .order_by(SyncLog.created_at.desc(), SyncLog.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            return row.to_dict() if row else None
        finally:
            if is_local:
                await session.close()

    @staticmethod
    def schedule_label(schedule: str) -> str:
        """把周期值翻成人话。参数页摘要条直接展示这个。"""
        return {
            "off": "仅手动",
            "hourly": "每小时",
            "daily": "每天 02:00",
            "weekly": "每周一 02:00",
        }.get((schedule or "").strip().lower(), "仅手动")

    @staticmethod
    def next_run_at(schedule: str) -> Optional[str]:
        """按周期推算下次运行时间（平台时区），推算不出返回 None。

        与调度器的 cron 定义保持一致：
          hourly → 下一个整点；daily → 明天 02:00；weekly → 下周一 02:00。
        这里只做展示，真正执行仍由 APScheduler 负责 —— 因此用「推算」而不是
        去问调度器要 next_run_time，避免多节点下读到别的节点的调度状态。
        """
        key = (schedule or "").strip().lower()
        if key not in ("hourly", "daily", "weekly"):
            return None
        try:
            from app.services.platform_timezone import platform_now

            now = platform_now()
            if key == "hourly":
                candidate = (now + timedelta(hours=1)).replace(
                    minute=0, second=0, microsecond=0
                )
            else:
                candidate = (now + timedelta(days=1)).replace(
                    hour=2, minute=0, second=0, microsecond=0
                )
                if key == "weekly":
                    # 下周一 02:00：先到明天 02:00，再顺延到周一
                    days_ahead = (7 - candidate.weekday()) % 7 or 7
                    candidate = candidate + timedelta(days=days_ahead)
            return candidate.strftime("%Y-%m-%d %H:%M")
        except Exception as exc:  # noqa: BLE001 - 时区异常不该挡住摘要条
            logger.warning("推算下次同步时间失败: %s", exc)
            return None

    @staticmethod
    async def purge_expired(
        retention_days: int = SYNC_LOG_RETENTION_DAYS,
        db: Optional[AsyncSession] = None,
    ) -> int:
        """删除超过保留期的记录，返回删除行数。"""
        session, is_local = await SyncLogService._get_session(db)
        try:
            cutoff = datetime.now() - timedelta(days=max(1, retention_days))
            result = await session.execute(
                delete(SyncLog).where(SyncLog.created_at < cutoff)
            )
            await session.commit()
            return int(result.rowcount or 0)
        except Exception as exc:  # noqa: BLE001 - 清理失败只告警
            logger.warning("清理同步日志失败: %s", exc)
            try:
                await session.rollback()
            except Exception:  # pragma: no cover
                pass
            return 0
        finally:
            if is_local:
                await session.close()
