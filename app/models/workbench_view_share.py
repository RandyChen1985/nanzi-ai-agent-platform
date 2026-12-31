from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Index,
    JSON,
    String,
    UniqueConstraint,
)

from app.core.orm import Base


class PortalWorkbenchViewShare(Base):
    """工作台视图分享批次。

    一次分享动作只保存一份视图快照与一组原始目标；部门/角色在发送时解析成
    启用账号，逐人状态落在 ``PortalWorkbenchViewShareRecipient``。这样即使
    接收人很多，视图快照也不会被重复存储，发出记录还能按原目标回显。
    """

    __tablename__ = "portal_workbench_view_shares"

    id = Column(String(36), primary_key=True)
    source_user_id = Column(BigInteger, nullable=False)
    source_view_id = Column(String(64), nullable=False)
    name = Column(String(32), nullable=False)
    snapshot_json = Column(JSON, nullable=False)
    message = Column(String(120), nullable=True)
    targets_json = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    __table_args__ = (
        Index("idx_wb_view_share_source", "source_user_id", "created_at"),
    )


class PortalWorkbenchViewShareRecipient(Base):
    """工作台视图分享的逐接收人状态。"""

    __tablename__ = "portal_workbench_view_share_recipients"

    id = Column(String(36), primary_key=True)
    share_id = Column(String(36), nullable=False)
    target_user_id = Column(BigInteger, nullable=False)
    status = Column(String(16), nullable=False, default="PENDING")
    accepted_view_id = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    responded_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "share_id",
            "target_user_id",
            name="ux_portal_workbench_view_share_recipient",
        ),
        Index("idx_wb_view_share_recipients_share", "share_id", "status"),
        Index(
            "idx_wb_view_share_recipients_target",
            "target_user_id",
            "status",
            "created_at",
        ),
    )
