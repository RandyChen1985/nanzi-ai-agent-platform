from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, JSON, String

from app.core.orm import Base


class PortalWorkbenchLayout(Base):
    """个人工作台自定义布局配置（每用户一行）。"""

    __tablename__ = "portal_workbench_layouts"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False)
    active_view_id = Column(String(64), nullable=False, default="default")
    default_view_id = Column(String(64), nullable=True, default=None)
    layout_json = Column(JSON, nullable=False)
    schema_version = Column(Integer, nullable=False, default=1)
    # 乐观锁：每次保存递增。旧标签页拿着旧 revision 的整份布局提交时必须拒绝，
    # 不能把别人刚建好的视图覆盖掉。
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    __table_args__ = (
        Index("ux_portal_workbench_layouts_user", "user_id", unique=True),
        Index("idx_portal_workbench_layouts_updated", "updated_at"),
    )


class PortalWorkbenchTemplate(Base):
    """个人工作台的「我的模板」（每用户可保存多份视图模板）。"""

    __tablename__ = "portal_workbench_templates"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False)
    name = Column(String(32), nullable=False)
    template_json = Column(JSON, nullable=False)
    schema_version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    __table_args__ = (
        Index("ux_portal_workbench_templates_user_name", "user_id", "name", unique=True),
        Index("idx_portal_workbench_templates_user_updated", "user_id", "updated_at"),
    )
