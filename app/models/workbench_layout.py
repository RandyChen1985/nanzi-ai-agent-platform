from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, JSON, String

from app.core.orm import Base


class PortalWorkbenchLayout(Base):
    """个人工作台自定义布局配置（每用户一行）。"""

    __tablename__ = "portal_workbench_layouts"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, unique=True)
    active_view_id = Column(String(64), nullable=False, default="default")
    layout_json = Column(JSON, nullable=False)
    schema_version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    __table_args__ = (
        Index("ux_portal_workbench_layouts_user", "user_id", unique=True),
        Index("idx_portal_workbench_layouts_updated", "updated_at"),
    )
