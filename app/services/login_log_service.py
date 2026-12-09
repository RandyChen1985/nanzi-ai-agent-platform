"""登录日志的写入、查询与清理。

**写入必须是旁路**：独立 session、任何异常只记 WARNING、绝不向上抛。
登录是主链路，日志不能变成它的单点故障 —— 数据库抖动时宁可丢日志，也不能让人登不进来。

记录范围：所有登录方式（local / sso / ldap / apikey），成功与失败一律记录。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.login_log import LoginLog

logger = logging.getLogger(__name__)

MAX_UA_BYTES = 255
MAX_DETAIL_BYTES = 500
MAX_PAGE_SIZE = 200


def _clip(value: Optional[str], max_bytes: int) -> Optional[str]:
    """按 UTF-8 字节截断，避免超出 VARCHAR 长度被库拒绝。"""
    if not value:
        return None
    raw = str(value).replace("\x00", "")
    encoded = raw.encode("utf-8")
    if len(encoded) <= max_bytes:
        return raw
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _parse_datetime(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except (TypeError, ValueError):
            continue
    return None


class LoginLogService:
    @staticmethod
    async def record(
        *,
        user_name: str,
        auth_method: str,
        success: bool,
        user_id: Optional[int] = None,
        login_type: Optional[str] = None,
        reason: Optional[str] = None,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> None:
        """写一条登录日志。失败不抛异常、不影响调用方。"""
        try:
            async with AsyncSessionLocal() as session:
                session.add(
                    LoginLog(
                        user_id=user_id,
                        user_name=(user_name or "").strip().lower()[:64],
                        auth_method=auth_method,
                        login_type=_clip(login_type, 16),
                        success=1 if success else 0,
                        # 列宽 reason 48 / client_ip 50：超长会让整条 INSERT 被库拒绝，
                        # 结果是一条日志都不留（只余一条 WARNING），比截断更糟。
                        reason=None if success else _clip(reason, 48),
                        client_ip=_clip(client_ip, 50),
                        user_agent=_clip(user_agent, MAX_UA_BYTES),
                        detail=_clip(detail, MAX_DETAIL_BYTES),
                        created_at=datetime.now(),
                    )
                )
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - 旁路：绝不能影响登录
            logger.warning(
                "写入登录日志失败（不影响登录）: user=%s method=%s err=%r",
                user_name, auth_method, exc,
            )

    @staticmethod
    def _serialize(row: LoginLog) -> Dict[str, Any]:
        return {
            "id": row.id,
            "user_id": row.user_id,
            "user_name": row.user_name,
            "auth_method": row.auth_method,
            "login_type": row.login_type,
            "success": bool(row.success),
            "reason": row.reason,
            "client_ip": row.client_ip,
            "user_agent": row.user_agent,
            "detail": row.detail,
            "created_at": (
                row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else None
            ),
        }

    @staticmethod
    async def query(
        *,
        user_name: Optional[str] = None,
        auth_method: Optional[str] = None,
        success: Optional[bool] = None,
        reason: Optional[str] = None,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        cursor_id: Optional[int] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """按条件分页查询。

        游标分页（id 倒序），不用 OFFSET：登录日志持续写入，
        深分页时 LIMIT 50 OFFSET 100000 会在业务高峰拖慢库。
        """
        limit = max(1, min(MAX_PAGE_SIZE, int(limit or 50)))
        async with AsyncSessionLocal() as session:
            stmt = select(LoginLog)
            if user_name:
                # 转义 % / _ / \：参数化不会注入，但不转义时输入一个 % 就是全表扫，
                # 而这张表按 180 天保留、量级会到千万行。
                # 用 "/" 作转义符而不是反斜杠：MySQL 的字符串字面量本身就把 \\ 当转义，
                # 再叠加 LIKE 的 ESCAPE 很容易变成双重转义，结果或误伤、或失效。
                kw = (
                    user_name.strip().lower()
                    .replace("/", "//")
                    .replace("%", "/%")
                    .replace("_", "/_")
                )
                stmt = stmt.where(LoginLog.user_name.like(f"%{kw}%", escape="/"))
            if auth_method:
                stmt = stmt.where(LoginLog.auth_method == auth_method)
            if success is not None:
                stmt = stmt.where(LoginLog.success == (1 if success else 0))
            if reason:
                stmt = stmt.where(LoginLog.reason == reason)
            if start:
                stmt = stmt.where(LoginLog.created_at >= start)
            if end:
                stmt = stmt.where(LoginLog.created_at <= end)
            if cursor_id:
                stmt = stmt.where(LoginLog.id < cursor_id)

            rows: List[LoginLog] = (
                await session.execute(
                    stmt.order_by(LoginLog.id.desc()).limit(limit + 1)
                )
            ).scalars().all()

            has_more = len(rows) > limit
            page = rows[:limit]
            return {
                "items": [LoginLogService._serialize(r) for r in page],
                "next_cursor": page[-1].id if (has_more and page) else None,
            }

    @staticmethod
    async def stats(
        *,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """成功/失败/方式分布聚合，供查询页顶部的统计卡使用。"""
        from sqlalchemy import func

        async with AsyncSessionLocal() as session:
            stmt = select(
                LoginLog.auth_method,
                LoginLog.success,
                func.count().label("cnt"),
            ).group_by(LoginLog.auth_method, LoginLog.success)
            if start:
                stmt = stmt.where(LoginLog.created_at >= start)
            if end:
                stmt = stmt.where(LoginLog.created_at <= end)

            rows = (await session.execute(stmt)).fetchall()

        by_method: Dict[str, Dict[str, int]] = {}
        total_success = 0
        total_failure = 0
        for method, success_flag, count in rows:
            bucket = by_method.setdefault(method or "unknown", {"success": 0, "failure": 0})
            if success_flag:
                bucket["success"] += int(count)
                total_success += int(count)
            else:
                bucket["failure"] += int(count)
                total_failure += int(count)

        total = total_success + total_failure
        return {
            "total": total,
            "success": total_success,
            "failure": total_failure,
            "failure_rate": round(total_failure / total * 100, 1) if total else 0.0,
            "by_method": by_method,
        }

    @staticmethod
    async def purge_expired(retention_days: int) -> int:
        """删除超过保留期的记录，返回删除行数。"""
        # 与 config_service.LDAP_INTEGER_KEYS 的 (30, 3650) 对齐：
        # 读侧下界原来写 1，管理员填 1 也能保存成功并真的只保留 1 天日志 ——
        # 而登录日志正是排查 LDAP 问题的凭据。
        days = max(30, min(3650, int(retention_days or 180)))
        cutoff = datetime.now() - timedelta(days=days)
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                delete(LoginLog).where(LoginLog.created_at < cutoff)
            )
            await session.commit()
            return int(result.rowcount or 0)
