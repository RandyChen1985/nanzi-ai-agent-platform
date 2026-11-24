"""商店分发 B1/B2：slug、审核目标态、发布字段透传。"""

from __future__ import annotations

import pytest

from app.api.portal.endpoints.app_center import _slugify_app_id
from app.services.app_center.catalog import AppRecord, reset_registry_for_tests
from app.services.app_center.catalog_store import record_to_public_dict

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _restore_registry():
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


def test_slugify_app_id_from_chinese_and_url_like_names():
    assert _slugify_app_id("Hello World") == "hello-world"
    assert _slugify_app_id("  AI-Resume  ") == "ai-resume"
    assert _slugify_app_id("@@@") == ""
    assert _slugify_app_id("my app v2") == "my-app-v2"


def test_public_dict_includes_storefront_fields():
    rec = AppRecord(
        app_id="demo-store",
        name="演示店",
        path="/dashboard/apps/demo-store",
        runtime_enabled=True,
        listing_status="draft",
        app_type="external",
        external_url="https://example.com/app",
        open_mode="tab",
        visibility_mode="dept",
        visibility_scope="研发部",
        sso_enabled=False,
        version_label="v1.0.0",
    )
    data = record_to_public_dict(rec)
    assert data["open_mode"] == "tab"
    assert data["visibility_mode"] == "dept"
    assert data["visibility_scope"] == "研发部"
    assert data["sso_enabled"] is False
    assert data["version_label"] == "v1.0.0"
    assert data["external_url"] == "https://example.com/app"
