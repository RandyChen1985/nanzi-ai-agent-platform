"""团队空间文件 / 目录分享的迁移与模型契约。

三列是「个人 file 行 = 历史行语义」的默认值：老数据不回填，读侧按缺省解释。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_mysql_migration_adds_scope_kind_columns():
    sql = (ROOT / "db-prod/V244-add-file-share-scope-and-directory.sql").read_text(encoding="utf-8")
    assert "`source_scope`" in sql and "DEFAULT 'personal'" in sql
    assert "`team_space_id`" in sql
    assert "`share_kind`" in sql and "DEFAULT 'file'" in sql
    assert "idx_ai_file_shares_team_space" in sql


def test_pg_migration_matches_mysql():
    sql = (ROOT / "db-prod-pg/V142-add-file-share-scope-and-directory.sql").read_text(encoding="utf-8")
    assert '"source_scope"' in sql and '"share_kind"' in sql and '"team_space_id"' in sql
    assert "idx_ai_file_shares_team_space" in sql


def test_model_declares_three_columns_and_index():
    from app.models.file_share import FileShare

    columns = FileShare.__table__.columns
    assert "source_scope" in columns and "team_space_id" in columns and "share_kind" in columns
    assert columns["source_scope"].default.arg == "personal"
    assert columns["share_kind"].default.arg == "file"
    assert any(index.name == "idx_ai_file_shares_team_space" for index in FileShare.__table__.indexes)
