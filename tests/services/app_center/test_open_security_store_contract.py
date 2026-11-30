"""开放安全列：迁移文件、ORM 与对外映射不得泄露凭证哈希。"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from app.models.app_catalog import AppCatalogEntry, JsonText
from app.services.app_center.catalog import AppRecord
from app.services.app_center.catalog_store import (
    build_open_security_updates,
    record_to_public_dict,
    row_to_record,
    update_open_security_fields,
)

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]


def test_migrations_declare_open_security_columns():
    mysql = (ROOT / "db-prod/V237-app-open-api-security.sql").read_text(encoding="utf-8")
    pg = (ROOT / "db-prod-pg/V137-app-open-api-security.sql").read_text(encoding="utf-8")
    for text in (mysql, pg):
        assert "open_capability_packs" in text
        assert "app_secret_hash" in text
        assert "app_ip_allowlist" in text
    assert mysql.count("ADD COLUMN") >= 4
    assert "ADD COLUMN IF NOT EXISTS" in pg
    assert "JSONB" in pg
    assert "TEXT" in mysql


class _Dialect:
    def __init__(self, name: str) -> None:
        self.name = name


def test_json_text_stays_string_on_mysql_and_object_on_pg():
    column_type = JsonText()
    raw = '["app.gate"]'
    assert column_type.process_bind_param(raw, _Dialect("mysql")) == raw
    assert column_type.process_bind_param(raw, _Dialect("postgresql")) == ["app.gate"]
    assert column_type.process_result_value(["127.0.0.1"], _Dialect("postgresql")) == '["127.0.0.1"]'


def test_orm_has_open_security_columns():
    cols = {c.name for c in AppCatalogEntry.__table__.columns}
    for name in (
        "open_capability_packs_json",
        "app_secret_hash",
        "app_secret_prefix",
        "app_ip_allowlist_json",
    ):
        assert name in cols


def test_app_record_open_security_fields_default_and_hide_hash():
    names = {field.name for field in dataclasses.fields(AppRecord)}
    assert "app_secret_hash" not in names
    rec = AppRecord(app_id="x", name="X", path="/x", runtime_enabled=True)
    assert rec.open_capability_packs == ()
    assert rec.has_app_secret is False
    assert rec.app_secret_prefix is None
    assert rec.app_ip_allowlist == ()


def test_row_to_record_tolerates_legacy_row_without_open_security():
    class Legacy:
        app_id = "legacy"
        name = "旧应用"
        path = "/legacy"
        runtime_enabled = True
        bound_agent_id = None
        listing_status = "published"
        description = None
        full_description = None
        category = None
        keywords_json = None
        capabilities_json = None
        icon = None
        tone = None
        publisher = None
        permissions_hint = None
        sort_order = 100

    rec = row_to_record(Legacy())  # type: ignore[arg-type]
    assert rec.has_app_secret is False
    assert rec.app_secret_prefix is None
    assert rec.open_capability_packs == ()
    assert rec.app_ip_allowlist == ()
    data = record_to_public_dict(rec)
    assert "app_secret_hash" not in data
    assert data["has_app_secret"] is False


def test_public_dict_exposes_prefix_not_secret_hash():
    row = AppCatalogEntry(
        app_id="expense",
        name="费用分析",
        path="/dashboard/apps/expense",
        listing_status="published",
        runtime_enabled=True,
        sort_order=20,
    )
    row.app_secret_hash = "hashed-secret-value"
    row.app_secret_prefix = "abcd1234"
    row.open_capability_packs_json = '["app.gate"]'
    row.app_ip_allowlist_json = '["127.0.0.1"]'

    rec = row_to_record(row)
    assert rec.has_app_secret is True
    assert rec.app_secret_prefix == "abcd1234"
    assert rec.open_capability_packs == ("app.gate",)
    assert rec.app_ip_allowlist == ("127.0.0.1",)

    data = record_to_public_dict(rec)
    assert data["has_app_secret"] is True
    assert data["app_secret_prefix"] == "abcd1234"
    assert data["open_capability_packs"] == ["app.gate"]
    assert data["app_ip_allowlist"] == ["127.0.0.1"]
    assert "app_secret_hash" not in data
    assert "hashed-secret-value" not in repr(data)


def test_build_open_security_updates_maps_columns_and_skips_omitted():
    patches = build_open_security_updates(
        open_capability_packs=["app.gate", " "],
        app_ip_allowlist=[],
        app_secret_hash="deadbeef",
        app_secret_prefix="1234567890abcdefEXTRA",
    )
    assert patches == {
        "open_capability_packs_json": '["app.gate"]',
        "app_ip_allowlist_json": "[]",
        "app_secret_hash": "deadbeef",
        "app_secret_prefix": "1234567890abcdef",
    }
    assert "has_app_secret" not in patches
    assert build_open_security_updates(open_capability_packs=["app.invoke"]) == {
        "open_capability_packs_json": '["app.invoke"]',
    }
    assert build_open_security_updates(app_secret_hash=None) == {"app_secret_hash": None}
    assert build_open_security_updates(app_secret_hash="  ") == {"app_secret_hash": None}
    with pytest.raises(ValueError):
        build_open_security_updates(app_ip_allowlist="127.0.0.1")
    assert callable(update_open_security_fields)
