"""Phase 2：管理端新建/元数据、门禁空 permissions。"""

from __future__ import annotations

import re
from unittest.mock import AsyncMock

import pytest

from app.api.portal.endpoints.app_center import _APP_ID_RE
from app.services.app_center.catalog import (
    AppRecord,
    get_app_record,
    persist_meta_fields,
    reset_registry_for_tests,
)
from app.services.app_center.runtime import AppCenterGateError, assert_app_callable

pytestmark = pytest.mark.no_infrastructure

_APP_ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@pytest.fixture(autouse=True)
def _restore_registry(monkeypatch):
    monkeypatch.delenv("APP_CENTER_EXPENSE_AGENT_ID", raising=False)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_EXPENSE_AGENT_ID",
        None,
        raising=False,
    )
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


def test_app_id_regex_accepts_and_rejects():
    assert _APP_ID_RE.fullmatch("expense")
    assert _APP_ID_RE.fullmatch("inbox-digest")
    assert _APP_ID_RE.fullmatch("a1-b2-c3")
    assert _APP_ID_PATTERN.pattern == _APP_ID_RE.pattern
    assert not _APP_ID_RE.fullmatch("Expense")
    assert not _APP_ID_RE.fullmatch("bad_id")
    assert not _APP_ID_RE.fullmatch("-leading")
    assert not _APP_ID_RE.fullmatch("trailing-")


@pytest.mark.asyncio
async def test_create_app_conflict(monkeypatch):
    from app.services.app_center import catalog

    async def _noop_insert(**kwargs):
        return AppRecord(
            app_id=kwargs["app_id"],
            name=kwargs["name"],
            path=kwargs["path"],
            runtime_enabled=True,
            listing_status="draft",
        )

    monkeypatch.setattr(
        "app.services.app_center.catalog_store.insert_catalog_row",
        AsyncMock(side_effect=_noop_insert),
    )
    await catalog.create_app(
        app_id="demo-widget",
        name="Demo",
        path="/dashboard/apps/demo-widget",
    )
    with pytest.raises(ValueError, match="conflict"):
        await catalog.create_app(
            app_id="demo-widget",
            name="Dup",
            path="/dashboard/apps/demo-widget",
        )


@pytest.mark.asyncio
async def test_meta_patch_updates_registry(monkeypatch):
    reset_registry_for_tests(
        {
            "demo-widget": AppRecord(
                app_id="demo-widget",
                name="旧名",
                path="/dashboard/apps/demo-widget",
                runtime_enabled=True,
                listing_status="draft",
            )
        }
    )
    updated = AppRecord(
        app_id="demo-widget",
        name="新名",
        path="/dashboard/apps/demo-widget",
        runtime_enabled=True,
        listing_status="draft",
        description="desc",
    )

    monkeypatch.setattr(
        "app.services.app_center.catalog_store.update_meta_fields",
        AsyncMock(return_value=updated),
    )
    record = await persist_meta_fields(
        "demo-widget",
        patches={"name": "新名", "description": "desc"},
    )
    assert record is not None
    assert record.name == "新名"
    assert get_app_record("demo-widget").name == "新名"


def test_empty_permissions_list_raises_open_denied():
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 7, "permissions": []}, "expense")
    assert ei.value.code == "open_denied"
    assert ei.value.http_status == 403