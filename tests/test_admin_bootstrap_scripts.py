from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.no_infrastructure


def test_admin_entrypoints_exist_for_mysql_and_postgresql():
    for directory in (ROOT / "db-prod", ROOT / "db-prod-pg"):
        for name in (
            "create-admin-user.sh",
            "create-admin-key.sh",
            "reset-admin-password.sh",
        ):
            wrapper = directory / name
            assert wrapper.exists(), wrapper
            assert "scripts/" in wrapper.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("directory", "expected_type"),
    [("db-prod", "mysql"), ("db-prod-pg", "postgresql")],
)
def test_admin_wrappers_force_database_type_for_their_directory(directory, expected_type):
    """目录即数据库类型：wrapper 必须显式导出 DATABASE_TYPE，不能沿用 .env 默认值。"""
    for name in (
        "create-admin-user.sh",
        "create-admin-key.sh",
        "reset-admin-password.sh",
    ):
        wrapper = (ROOT / directory / name).read_text(encoding="utf-8")
        assert f"export DATABASE_TYPE={expected_type}" in wrapper, name
        assert 'exec "$PYTHON_BIN"' in wrapper, name


def test_pg_baseline_wrapper_offers_admin_bootstrap_with_selected_connection():
    wrapper = (ROOT / "db-prod-pg" / "apply-sql.sh").read_text(encoding="utf-8")

    assert "create_admin_user.py" in wrapper
    assert 'DATABASE_TYPE=postgresql' in wrapper
    assert 'POSTGRES_PASSWORD="$PG_PASSWORD"' in wrapper
    assert "RUN_INIT_ADMIN" in wrapper


def test_pg_apply_wrapper_discovers_all_versioned_sql_files_in_order():
    wrapper = (ROOT / "db-prod-pg" / "apply-sql.sh").read_text(encoding="utf-8")

    assert 'SQL_FILES=()' in wrapper
    # 脚本改用 ls "$DB_DIR"/V*.sql | sort -V 收集迁移脚本，不再是 find -name
    assert 'ls "$DB_DIR"/V*.sql' in wrapper
    assert "sort -V" in wrapper
    # 筛选后的最终列表变量名为 FINAL_SQL_FILES
    assert 'for sql_file in "${FINAL_SQL_FILES[@]}"' in wrapper


def test_pg_apply_wrapper_only_bootstraps_admin_when_baseline_is_included():
    wrapper = (ROOT / "db-prod-pg" / "apply-sql.sh").read_text(encoding="utf-8")

    assert 'BASELINE_INCLUDED=false' in wrapper
    assert 'basename "$sql_file"' in wrapper
    assert 'BASELINE_INCLUDED=true' in wrapper


def test_admin_scripts_use_shared_selected_database_runtime():
    for name in ("create_admin_user.py", "create_admin_key.py", "reset_admin_password.py"):
        source = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "AsyncSessionLocal" in source
        assert "UserRoleRelation" in source
        assert "aiomysql" not in source


def test_admin_scripts_validate_database_config_before_importing_orm():
    """缺连接参数时先在 ORM/engine 构建前给出中文提示，不能只丢驱动层 2003 报错。"""
    for name in ("create_admin_user.py", "create_admin_key.py", "reset_admin_password.py"):
        source = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        ensure_idx = source.index("ensure_database_config()")
        orm_idx = source.index("from app.core.orm import AsyncSessionLocal")
        assert ensure_idx < orm_idx, name
        # app.core.orm import 必须留在函数内部（模块级导入会先建 engine 再校验）
        assert "\n    from app.core.orm import AsyncSessionLocal" in source, name
        assert "\nfrom app.core.orm import AsyncSessionLocal" not in source, name


def test_missing_connection_fields_lists_required_items_for_each_database_type():
    from types import SimpleNamespace

    from scripts._admin_db_bootstrap import missing_connection_fields

    mysql = SimpleNamespace(
        MYSQL_HOST="localhost",
        MYSQL_DB="",
        MYSQL_USER="root",
        MYSQL_PASSWORD=None,
    )
    assert missing_connection_fields("mysql", mysql) == ["MYSQL_DB", "MYSQL_PASSWORD"]

    assert (
        missing_connection_fields(
            "postgresql",
            {
                "POSTGRES_DB": "nanzi_demo",
                "POSTGRES_USER": "postgres",
                "POSTGRES_PASSWORD": "secret",
            },
        )
        == []
    )
    assert missing_connection_fields("postgresql", {}) == [
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    ]


def test_ensure_database_config_hints_missing_postgresql_env(capsys):
    from types import SimpleNamespace

    from scripts._admin_db_bootstrap import ensure_database_config

    fake_settings = SimpleNamespace(
        normalized_database_type="postgresql",
        DATABASE_TYPE="postgresql",
        POSTGRES_HOST="localhost",
        POSTGRES_PORT=5432,
        POSTGRES_DB="nanzi_demo",
        POSTGRES_USER=None,
        POSTGRES_PASSWORD="",
    )

    with pytest.raises(SystemExit) as exc_info:
        ensure_database_config(fake_settings)

    assert exc_info.value.code == 1
    stderr = capsys.readouterr().err
    assert "无法连接 PostgreSQL" in stderr
    assert "POSTGRES_USER" in stderr
    assert "POSTGRES_PASSWORD" in stderr
    assert "项目根 .env" in stderr
    assert "db-prod-pg/" in stderr


def test_ensure_database_config_reports_target_without_leaking_password(capsys):
    from types import SimpleNamespace

    from scripts._admin_db_bootstrap import ensure_database_config

    fake_settings = SimpleNamespace(
        normalized_database_type="postgresql",
        DATABASE_TYPE="postgresql",
        POSTGRES_HOST="db.internal",
        POSTGRES_PORT=5432,
        POSTGRES_DB="nanzi_demo",
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD="top-secret-password",
    )

    assert ensure_database_config(fake_settings) == "postgresql"
    stdout = capsys.readouterr().out
    assert "PostgreSQL" in stdout
    assert "db.internal:5432/nanzi_demo" in stdout
    assert "top-secret-password" not in stdout


def test_reset_admin_password_validates_confirmation_and_minimum_length():
    from scripts.reset_admin_password import validate_password

    assert validate_password("secret1", "secret1") == "secret1"

    with pytest.raises(ValueError, match="至少 6 个字符"):
        validate_password("12345", "12345")
    with pytest.raises(ValueError, match="两次输入的密码不一致"):
        validate_password("secret1", "secret2")
