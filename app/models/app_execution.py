"""应用中心通道②执行记录。

对应 ``db-prod/V235-app-center-phase2-catalog-and-executions.sql`` /
``db-prod-pg/V135-app-center-phase2-catalog-and-executions.sql``。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Column, DateTime, Index, String, UniqueConstraint

from app.core.orm import Base


def _naive_utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AppExecution(Base):
    """``ai_app_executions`` 单行。"""

    __tablename__ = "ai_app_executions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    execution_id = Column(String(128), nullable=False)
    app_id = Column(String(64), nullable=False, index=True)
    agent_id = Column(String(64), nullable=True)
    user_id = Column(BigInteger, nullable=True)
    status = Column(String(32), nullable=False, default="pending")
    prompt_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=_naive_utc_now)
    finished_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("execution_id", name="uk_ai_app_executions_execution_id"),
        Index("idx_exec_app_user", "app_id", "user_id", "created_at"),
        Index("idx_exec_status", "status", "created_at"),
    )