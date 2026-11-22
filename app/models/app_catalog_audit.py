"""应用中心 catalog 变更审计。

对应 ``db-prod/V234-create-app-catalog-audit-logs.sql`` /
``db-prod-pg/V134-create-app-catalog-audit-logs.sql``。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, JSON, String, Text

from app.core.orm import Base


def _naive_utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AppCatalogAuditLog(Base):
    """谁在何时对某个 app 做了上架/启停/绑定。"""

    __tablename__ = "ai_app_catalog_audit_logs"
    __table_args__ = (
        Index("idx_acal_app_created", "app_id", "created_at"),
        Index("idx_acal_action_created", "action", "created_at"),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    app_id = Column(String(64), nullable=False, index=True)
    action = Column(String(64), nullable=False)
    user_id = Column(BigInteger, nullable=True)
    user_name = Column(String(64), nullable=True)
    status_code = Column(Integer, nullable=False, default=200)
    detail = Column(JSON, nullable=True)
    client_ip = Column(String(50), nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_naive_utc_now, index=True)
