"""应用目录 status_badge 计算矩阵（验收 A3）。"""

from __future__ import annotations

import pytest

from app.services.app_center.catalog import AppRecord
from app.services.app_center.status_badge import compute_status_badge

pytestmark = pytest.mark.no_infrastructure


def _rec(**kwargs):
    base = dict(
        app_id="x",
        name="x",
        path="/x",
        runtime_enabled=True,
        bound_agent_id="agt_1",
        listing_status="published",
    )
    base.update(kwargs)
    return AppRecord(**base)


def test_status_badge_available():
    assert compute_status_badge(_rec()) == "可用"


def test_status_badge_demo_when_no_agent():
    assert compute_status_badge(_rec(bound_agent_id=None)) == "示意"


def test_status_badge_disabled():
    assert compute_status_badge(_rec(runtime_enabled=False)) == "停用"


def test_status_badge_draft():
    assert compute_status_badge(_rec(listing_status="draft")) == "草稿"


def test_status_badge_unpublished_is_none():
    assert compute_status_badge(_rec(listing_status="unpublished")) is None