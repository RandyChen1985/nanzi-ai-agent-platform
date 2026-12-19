"""迁移契约：漂移告警忽略记录信息（ignored_at / ignored_by）MySQL V237 + PG V135。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]


def test_mysql_migration_adds_ignore_metadata_columns():
    source = (ROOT / "db-prod/V237-add-drift-alert-ignore-meta.sql").read_text(encoding="utf-8")

    assert "ALTER TABLE `meta_schema_drift_alerts`" in source
    assert "ADD COLUMN `ignored_at` DATETIME NULL" in source
    assert "ADD COLUMN `ignored_by` VARCHAR(100) NULL" in source
    assert "AFTER `status`" in source
    assert "AFTER `ignored_at`" in source


def test_postgres_migration_adds_ignore_metadata_columns():
    source = (ROOT / "db-prod-pg/V135-add-drift-alert-ignore-meta.sql").read_text(encoding="utf-8")

    assert 'ALTER TABLE "meta_schema_drift_alerts"' in source
    assert 'ADD COLUMN IF NOT EXISTS "ignored_at" TIMESTAMP NULL' in source
    assert 'ADD COLUMN IF NOT EXISTS "ignored_by" VARCHAR(100) NULL' in source
    assert "COMMENT ON COLUMN" in source


def test_orm_model_exposes_ignore_metadata_columns():
    from app.models.metadata import MetaSchemaDriftAlert

    cols = MetaSchemaDriftAlert.__table__.columns
    assert "ignored_at" in cols
    assert cols["ignored_at"].nullable is True
    assert "ignored_by" in cols
    assert cols["ignored_by"].nullable is True
    assert cols["ignored_by"].type.length == 100
