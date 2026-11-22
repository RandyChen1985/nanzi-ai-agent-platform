"""应用中心业务审计（旁路写入，失败不打断主流程）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.core.orm import AsyncSessionLocal
from app.models.app_catalog_audit import AppCatalogAuditLog

logger = logging.getLogger(__name__)


class AppCenterAuditService:
    @staticmethod
    async def log(
        *,
        app_id: str,
        action: str,
        user: Optional[Dict[str, Any]] = None,
        detail: Optional[Dict[str, Any]] = None,
        status_code: int = 200,
        client_ip: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> bool:
        key = (app_id or "").strip()
        if not key or not (action or "").strip():
            return False
        actor = user or {}
        try:
            user_id = int(actor["user_id"]) if actor.get("user_id") is not None else None
        except (TypeError, ValueError):
            user_id = None
        user_name = actor.get("user_name") or actor.get("username")
        try:
            async with AsyncSessionLocal() as session:
                session.add(
                    AppCatalogAuditLog(
                        app_id=key,
                        action=str(action).strip(),
                        user_id=user_id,
                        user_name=str(user_name) if user_name else None,
                        status_code=int(status_code),
                        detail=detail or None,
                        client_ip=client_ip,
                        error_message=error_message,
                    )
                )
                await session.commit()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "app_center audit write failed action=%s app_id=%s err=%s",
                action,
                key,
                exc,
            )
            return False

    @staticmethod
    async def list_recent(
        *,
        app_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        lim = max(1, min(int(limit or 50), 200))
        async with AsyncSessionLocal() as session:
            stmt = select(AppCatalogAuditLog).order_by(AppCatalogAuditLog.created_at.desc())
            if app_id and str(app_id).strip():
                stmt = stmt.where(AppCatalogAuditLog.app_id == str(app_id).strip())
            stmt = stmt.limit(lim)
            rows = list((await session.execute(stmt)).scalars().all())
        out: List[Dict[str, Any]] = []
        for row in rows:
            out.append(
                {
                    "id": row.id,
                    "app_id": row.app_id,
                    "action": row.action,
                    "user_id": row.user_id,
                    "user_name": row.user_name,
                    "status_code": row.status_code,
                    "detail": row.detail,
                    "created_at": row.created_at.isoformat(sep=" ", timespec="seconds")
                    if row.created_at
                    else None,
                }
            )
        return out
