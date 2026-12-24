"""技能目录 3 个预算参数迁移：MySQL V241 与 PostgreSQL V139 必须同语义。

参数在运行时本来有默认值；但要在系统配置页显示、保存和审计，就必须在
``system_configs`` 里有可编辑行。迁移必须幂等，两方言逐字段一致，说明不超
``description VARCHAR(255)``。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]
MYSQL_MIGRATION = ROOT / "db-prod" / "V241-add-skill-catalog-configs.sql"
PG_MIGRATION = ROOT / "db-prod-pg" / "V139-add-skill-catalog-configs.sql"
EXPECTED_DEFAULTS = {
    "skill_catalog_max_chars": "4000",
    "skill_catalog_desc_chars": "100",
    "skill_catalog_max_entries": "50",
}

ROW_RE = re.compile(
    r"\(\s*'(skill_catalog_[a-z_]+)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'agent_context'\s*,\s*(0|FALSE)\s*\)",
    re.IGNORECASE,
)


def _rows(path: Path) -> dict[str, tuple[str, str]]:
    rows = {}
    for key, value, description, is_secret in ROW_RE.findall(path.read_text(encoding="utf-8")):
        rows[key] = (value, description)
    return rows


def test_both_dialect_migrations_exist():
    assert MYSQL_MIGRATION.is_file(), "缺少 MySQL 技能目录配置迁移 V241"
    assert PG_MIGRATION.is_file(), "缺少 PostgreSQL 技能目录配置迁移 V139"


def test_both_dialects_seed_same_three_rows():
    mysql_rows = _rows(MYSQL_MIGRATION)
    pg_rows = _rows(PG_MIGRATION)
    assert set(mysql_rows) == set(EXPECTED_DEFAULTS)
    assert mysql_rows == pg_rows
    for key, expected in EXPECTED_DEFAULTS.items():
        value, description = mysql_rows[key]
        assert value == expected
        assert description.strip()
        assert len(description) <= 255


def test_skill_catalog_migrations_are_idempotent():
    mysql_sql = MYSQL_MIGRATION.read_text(encoding="utf-8")
    pg_sql = PG_MIGRATION.read_text(encoding="utf-8")
    assert "INSERT IGNORE" in mysql_sql
    assert "ON CONFLICT" in pg_sql and "DO NOTHING" in pg_sql
