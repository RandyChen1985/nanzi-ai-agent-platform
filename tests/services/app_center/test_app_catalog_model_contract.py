"""Phase 1–2：ai_app_catalog / ai_app_executions 迁移与 ORM 契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.models.app_catalog import (
    APP_TYPES,
    OPEN_MODES,
    VISIBILITY_MODES,
    AppCatalogEntry,
    LISTING_STATUSES,
)
from app.models.app_execution import AppExecution

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
MYSQL_PHASE1 = ROOT / "db-prod" / "V233-create-app-catalog.sql"
PG_PHASE1 = ROOT / "db-prod-pg" / "V133-create-app-catalog.sql"
MYSQL_PHASE2 = ROOT / "db-prod" / "V235-app-center-phase2-catalog-and-executions.sql"
PG_PHASE2 = ROOT / "db-prod-pg" / "V135-app-center-phase2-catalog-and-executions.sql"
MYSQL_STOREFRONT = ROOT / "db-prod" / "V236-app-center-storefront-fields.sql"
PG_STOREFRONT = ROOT / "db-prod-pg" / "V136-app-center-storefront-fields.sql"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少迁移：{path}"
    return path.read_text(encoding="utf-8")


def test_listing_statuses_are_stable():
    assert LISTING_STATUSES == ("draft", "published", "unpublished")


def test_app_types_are_stable():
    assert APP_TYPES == ("internal", "external", "native", "api_only", "event_only")


def test_orm_tablename_and_key_columns():
    assert AppCatalogEntry.__tablename__ == "ai_app_catalog"
    cols = {c.name for c in AppCatalogEntry.__table__.columns}
    for name in (
        "app_id",
        "name",
        "path",
        "listing_status",
        "runtime_enabled",
        "bound_agent_id",
        "app_type",
        "external_url",
        "bound_event_topics",
        "api_key_enabled",
        "invoke_timeout_seconds",
        "open_mode",
        "visibility_mode",
        "visibility_scope",
        "sso_enabled",
        "version_label",
        "open_capability_packs_json",
        "app_secret_hash",
        "app_secret_prefix",
        "app_ip_allowlist_json",
        "sort_order",
        "category",
        "description",
        "full_description",
        "keywords_json",
        "capabilities_json",
        "icon",
        "tone",
        "publisher",
        "permissions_hint",
    ):
        assert name in cols


def test_open_and_visibility_modes_are_stable():
    assert OPEN_MODES == ("route", "tab", "iframe")
    assert VISIBILITY_MODES == ("all", "dept", "role")


def test_app_execution_orm_columns():
    assert AppExecution.__tablename__ == "ai_app_executions"
    cols = {c.name for c in AppExecution.__table__.columns}
    for name in (
        "id",
        "execution_id",
        "app_id",
        "agent_id",
        "user_id",
        "status",
        "prompt_hash",
        "created_at",
        "finished_at",
    ):
        assert name in cols
    constraint_names = {
        c.name for c in AppExecution.__table__.constraints if getattr(c, "name", None)
    }
    assert "uk_ai_app_executions_execution_id" in constraint_names


def test_migrations_create_table_and_seed_apps():
    for path in (MYSQL_PHASE1, PG_PHASE1):
        sql = _read(path)
        assert "ai_app_catalog" in sql
        assert "CREATE TABLE IF NOT EXISTS" in sql.upper() or "create table if not exists" in sql.lower()
        assert "listing_status" in sql
        assert "runtime_enabled" in sql
        assert "bound_agent_id" in sql
        for app_id in ("approval", "expense", "inbox-digest", "ops-checklist"):
            assert app_id in sql
        assert "NOT EXISTS" in sql.upper()


def test_phase2_migrations_extend_catalog_and_create_executions():
    for path in (MYSQL_PHASE2, PG_PHASE2):
        sql = _read(path)
        assert "ai_app_catalog" in sql
        for col in (
            "app_type",
            "external_url",
            "bound_event_topics",
            "api_key_enabled",
            "invoke_timeout_seconds",
        ):
            assert col in sql
        assert "ai_app_executions" in sql
        assert "execution_id" in sql
        assert "idx_exec_app_user" in sql
        assert "idx_exec_status" in sql
        assert "ai_app_access_stats" not in sql


def test_storefront_migrations_add_open_visibility_sso():
    for path in (MYSQL_STOREFRONT, PG_STOREFRONT):
        sql = _read(path)
        assert "ai_app_catalog" in sql
        for col in (
            "open_mode",
            "visibility_mode",
            "visibility_scope",
            "sso_enabled",
            "version_label",
        ):
            assert col in sql