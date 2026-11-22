"""目录 status_badge：由 listing / runtime / 绑定推导（详细设计 §4.2）。"""

from __future__ import annotations

from typing import Optional

from app.services.app_center.catalog import AppRecord


def compute_status_badge(record: AppRecord) -> Optional[str]:
    """返回用户/管理可见徽标；unpublished 返回 None（用户目录应过滤）。"""
    listing = (record.listing_status or "").strip() or "draft"
    if listing == "unpublished":
        return None
    if listing == "draft":
        return "草稿"
    if listing != "published":
        return "草稿"
    if not record.runtime_enabled:
        return "停用"
    if (record.bound_agent_id or "").strip():
        return "可用"
    return "示意"
