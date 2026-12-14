"""db-prod 是 MySQL 迁移树，禁止混入 PostgreSQL dollar-quote。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]
DB_PROD = ROOT / "db-prod"


def test_db_prod_sql_has_no_postgres_dollar_quotes():
    offenders: list[str] = []
    for path in sorted(DB_PROD.glob("V*.sql")):
        text = path.read_text(encoding="utf-8")
        if "$tpl$" in text or "$body$" in text:
            offenders.append(path.name)
    assert not offenders, (
        "db-prod MySQL 脚本不得使用 PostgreSQL dollar-quote（如 $tpl$）："
        + ", ".join(offenders)
    )
