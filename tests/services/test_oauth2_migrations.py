"""OAuth2 迁移文件与配置默认值的静态一致性检查。"""

import re
from pathlib import Path

import pytest

from app.services.oauth2_config import OAUTH2_CONFIG_DEFAULTS

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MYSQL = ROOT / "db-prod/V249-add-oauth2-login.sql"
PG = ROOT / "db-prod-pg/V147-add-oauth2-login.sql"


def test_migrations_exist_and_create_bindings():
    for path in (MYSQL, PG):
        assert path.exists(), path
        sql = path.read_text(encoding="utf-8")
        assert "ai_agent_oauth2_bindings" in sql
        assert "ux_oauth2_binding_provider_subject" in sql
        assert "ON DELETE CASCADE" in sql.upper()


def test_migrations_insert_every_default_config_key():
    for path in (MYSQL, PG):
        sql = path.read_text(encoding="utf-8")
        for key, value in OAUTH2_CONFIG_DEFAULTS.items():
            assert f"'{key}'" in sql
            if key != "oauth2_default_business_roles":
                assert f"'{value}'" in sql
        assert "oauth2_client_secret" in sql
        assert "oauth2secret" not in sql


def test_migrations_are_idempotent():
    mysql = MYSQL.read_text(encoding="utf-8")
    pg = PG.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS" in mysql
    assert "INSERT IGNORE" in mysql
    assert "CREATE TABLE IF NOT EXISTS" in pg
    assert "ON CONFLICT" in pg
    assert "DO NOTHING" in pg
