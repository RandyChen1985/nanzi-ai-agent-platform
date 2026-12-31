"""工作台视图分享双库迁移契约（MySQL V250 / PostgreSQL V148）。

分享需要保留「一次分享 + 每人状态」两层数据：批次表存视图快照和目标摘要，
接收人表按启用账号逐人去重。两个数据库的字段、唯一约束和索引必须保持同一口径，
否则某个环境会出现重复接收、漏状态或无法按接收人查询。
"""

from pathlib import Path

import pytest

from app.models.workbench_view_share import (
    PortalWorkbenchViewShare,
    PortalWorkbenchViewShareRecipient,
)

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]
MYSQL = ROOT / "db-prod" / "V250-create_workbench_view_shares.sql"
PG = ROOT / "db-prod-pg" / "V148-create_workbench_view_shares.sql"

SHARE_COLUMNS = (
    "id",
    "source_user_id",
    "source_view_id",
    "name",
    "snapshot_json",
    "message",
    "targets_json",
    "created_at",
)
RECIPIENT_COLUMNS = (
    "id",
    "share_id",
    "target_user_id",
    "status",
    "accepted_view_id",
    "created_at",
    "responded_at",
)


def _sql_only(path: Path) -> str:
    """剥掉 SQL 行注释，避免注释里的列名让「缺列」检查失效。"""
    return "\n".join(
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("--")
    )


def test_models_expose_expected_table_and_columns():
    assert PortalWorkbenchViewShare.__tablename__ == "portal_workbench_view_shares"
    assert (
        PortalWorkbenchViewShareRecipient.__tablename__
        == "portal_workbench_view_share_recipients"
    )
    assert set(SHARE_COLUMNS) <= set(PortalWorkbenchViewShare.__table__.columns.keys())
    assert set(RECIPIENT_COLUMNS) <= set(
        PortalWorkbenchViewShareRecipient.__table__.columns.keys()
    )


@pytest.mark.parametrize("path", [MYSQL, PG])
def test_migration_files_exist_and_are_idempotent(path: Path):
    assert path.is_file(), f"缺少迁移文件: {path}"
    sql = _sql_only(path).replace("`", "")
    assert "CREATE TABLE IF NOT EXISTS portal_workbench_view_shares" in sql
    assert "CREATE TABLE IF NOT EXISTS portal_workbench_view_share_recipients" in sql
    assert "DROP TABLE" not in sql.upper()


@pytest.mark.parametrize("path", [MYSQL, PG])
def test_migration_has_every_model_column(path: Path):
    sql = _sql_only(path)
    missing = [
        column
        for column in SHARE_COLUMNS + RECIPIENT_COLUMNS
        if column not in sql
    ]
    assert not missing, f"{path.name} 缺少列: {missing}"


@pytest.mark.parametrize("path", [MYSQL, PG])
def test_recipient_uniqueness_and_lookup_indexes(path: Path):
    sql = _sql_only(path)
    assert "ux_portal_workbench_view_share_recipient" in sql
    assert "idx_wb_view_share_recipients_target" in sql
    assert "idx_wb_view_share_recipients_share" in sql
    assert "idx_wb_view_share_source" in sql


@pytest.mark.parametrize("path", [MYSQL, PG])
def test_terminal_columns_stay_nullable(path: Path):
    sql = _sql_only(path).replace("`", "").replace('"', "")
    assert "accepted_view_id" in sql
    assert "responded_at" in sql
    lines = sql.splitlines()
    for column in ("accepted_view_id", "responded_at", "message"):
        definitions = [
            line for line in lines
            if line.strip().startswith(f"{column} ")
        ]
        assert definitions, f"{path.name} 未定义 {column}"
        for definition in definitions:
            assert "NOT NULL" not in definition, f"{path.name} 的 {column} 不应为 NOT NULL"


@pytest.mark.parametrize("path", [MYSQL, PG])
def test_models_keep_no_physical_foreign_keys(path: Path):
    """与部门、工作台布局保持一致：用户删除由应用层清理，不依赖数据库级联。"""
    assert "FOREIGN KEY" not in _sql_only(path).upper()
    for table in (
        PortalWorkbenchViewShare.__table__,
        PortalWorkbenchViewShareRecipient.__table__,
    ):
        assert not table.foreign_key_constraints


def test_mysql_and_pg_use_native_json_and_comment_style():
    mysql_sql = _sql_only(MYSQL)
    pg_sql = _sql_only(PG)
    assert "JSON" in mysql_sql
    assert "COMMENT=" in mysql_sql
    assert "JSONB" in pg_sql
    assert "COMMENT ON TABLE" in pg_sql
    assert "COMMENT ON COLUMN" in pg_sql
