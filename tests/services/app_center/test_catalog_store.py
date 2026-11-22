"""Phase 1 catalog store：发现态与运行态分立（无库单测）。"""

from __future__ import annotations

import pytest

from app.models.app_catalog import AppCatalogEntry
from app.services.app_center.catalog import (
    AppRecord,
    list_published_app_records,
    reset_registry_for_tests,
    set_listing_status,
    set_runtime_enabled,
)
from app.services.app_center.catalog_store import filter_published, row_to_record
from app.services.app_center.runtime import AppCenterGateError, assert_app_callable

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _restore(monkeypatch):
    monkeypatch.delenv("APP_CENTER_EXPENSE_AGENT_ID", raising=False)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_EXPENSE_AGENT_ID",
        None,
        raising=False,
    )
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


def test_filter_published_excludes_unpublished():
    rows = (
        AppRecord("a", "A", "/a", True, listing_status="published"),
        AppRecord("b", "B", "/b", True, listing_status="unpublished"),
        AppRecord("c", "C", "/c", True, listing_status="draft"),
    )
    assert [r.app_id for r in filter_published(rows)] == ["a"]


def test_list_published_respects_memory_listing_status():
    set_listing_status("expense", "unpublished")
    ids = {r.app_id for r in list_published_app_records()}
    assert "expense" not in ids
    assert "approval" in ids


def test_unpublish_does_not_block_runtime_gate():
    """目录下架 ≠ 运行停用：仍可按 app_id 调用（门禁只看 runtime）。"""
    set_listing_status("expense", "unpublished")
    set_runtime_enabled("expense", True)
    record = assert_app_callable({"user_id": 7}, "expense")
    assert record.app_id == "expense"


def test_runtime_disabled_still_blocks_when_published():
    set_listing_status("expense", "published")
    set_runtime_enabled("expense", False)
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 7}, "expense")
    assert ei.value.code == "runtime_disabled"


def test_row_to_record_maps_json_fields():
    row = AppCatalogEntry(
        app_id="expense",
        name="费用分析",
        path="/dashboard/apps/expense",
        listing_status="published",
        runtime_enabled=True,
        keywords_json='["费用","分析"]',
        capabilities_json='["Agent"]',
        sort_order=20,
    )
    rec = row_to_record(row)
    assert rec.keywords == ("费用", "分析")
    assert rec.capabilities == ("Agent",)
    assert rec.listing_status == "published"
