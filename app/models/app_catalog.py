"""应用中心 catalog（Phase 1 + Phase 2 能力声明列）。

对应迁移 ``db-prod/V233-create-app-catalog.sql``、
``db-prod-pg/V133-create-app-catalog.sql``，Phase 2 扩展
``db-prod/V235-app-center-phase2-catalog-and-executions.sql`` /
``db-prod-pg/V135-app-center-phase2-catalog-and-executions.sql``，
商店分发字段
``db-prod/V236-app-center-storefront-fields.sql`` /
``db-prod-pg/V136-app-center-storefront-fields.sql``。

``listing_status``（发现）与 ``runtime_enabled``（运行）分立，见 ADR §3.6。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.core.orm import Base

LISTING_STATUSES = ("draft", "published", "unpublished")
APP_TYPES = ("internal", "external", "native", "api_only", "event_only")
OPEN_MODES = ("route", "tab", "iframe")
VISIBILITY_MODES = ("all", "dept", "role")


def _naive_utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AppCatalogEntry(Base):
    """应用中心登记行。"""

    __tablename__ = "ai_app_catalog"

    id = Column(Integer, primary_key=True, autoincrement=True)
    app_id = Column(String(64), nullable=False)
    name = Column(String(128), nullable=False)
    description = Column(String(512), nullable=True)
    full_description = Column(Text, nullable=True)
    category = Column(String(64), nullable=True)
    keywords_json = Column(Text, nullable=True)
    capabilities_json = Column(Text, nullable=True)
    path = Column(String(256), nullable=False)
    icon = Column(String(32), nullable=True)
    tone = Column(String(32), nullable=True)
    publisher = Column(String(128), nullable=True)
    permissions_hint = Column(String(512), nullable=True)
    #: draft | published | unpublished
    listing_status = Column(String(16), nullable=False, default="draft")
    runtime_enabled = Column(Boolean, nullable=False, default=True)
    bound_agent_id = Column(String(64), nullable=True)
    #: Phase 2 接入形态与扩展绑定
    app_type = Column(String(32), nullable=False, default="internal")
    external_url = Column(String(512), nullable=True)
    bound_event_topics = Column(Text, nullable=True)
    api_key_enabled = Column(Boolean, nullable=False, default=False)
    invoke_timeout_seconds = Column(Integer, nullable=False, default=25)
    #: route | tab | iframe（商店分发打开方式）
    open_mode = Column(String(16), nullable=False, default="route")
    #: all | dept | role
    visibility_mode = Column(String(16), nullable=False, default="all")
    visibility_scope = Column(String(256), nullable=True)
    sso_enabled = Column(Boolean, nullable=False, default=True)
    version_label = Column(String(32), nullable=True)
    sort_order = Column(Integer, nullable=False, default=100)
    created_at = Column(DateTime, nullable=False, default=_naive_utc_now)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=_naive_utc_now,
        onupdate=_naive_utc_now,
    )

    __table_args__ = (
        UniqueConstraint("app_id", name="uk_ai_app_catalog_app_id"),
        Index("idx_ai_app_catalog_listing_sort", "listing_status", "sort_order"),
    )
