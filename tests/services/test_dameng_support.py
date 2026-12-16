"""达梦（DM）数据源适配契约：类型别名、方言映射、工厂、连接池、导入服务与适配器。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.ai.sql_dialect_limit import apply_dialect_row_limit
from app.services.data_adapter.dameng import (
    DamengAdapter,
    build_dameng_connect_kwargs,
    normalize_dameng_type,
)
from app.services.data_adapter.factory import get_adapter
from app.services.db_import_service import DBImportService
from app.services.pool_manager import DataSourcePoolManager
from app.services.sql_dialect import (
    dialect_from_data_source,
    to_sqlglot_dialect,
)

pytestmark = pytest.mark.no_infrastructure


class _FakeCursor:
    def __init__(self, rows=None, one=None):
        self._rows = rows or []
        self._one = one
        self.description = [("ID", "NUMBER"), ("NAME", "VARCHAR2")]
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._one

    def close(self):
        pass


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.closed = False

    def cursor(self):
        return self._cursor

    def close(self):
        self.closed = True


def test_normalize_dameng_type_aliases():
    assert normalize_dameng_type("dameng")
    assert normalize_dameng_type("DM")
    assert normalize_dameng_type("dm8")
    assert not normalize_dameng_type("mysql")


def test_build_dameng_connect_kwargs_defaults():
    kwargs = build_dameng_connect_kwargs({"host": "dm.local", "user": "SYSDBA", "password": "pw"})
    assert kwargs == {
        "user": "SYSDBA",
        "password": "pw",
        "server": "dm.local",
        "port": 5236,
    }


def test_dialect_from_data_source_dameng_maps_to_oracle():
    assert dialect_from_data_source("dameng_prod") == "oracle"
    assert dialect_from_data_source("dm_oa") == "oracle"
    assert dialect_from_data_source("dm8_report") == "oracle"
    # 不能误伤其它数据源名
    assert dialect_from_data_source("default_clickhouse") == "clickhouse"


def test_to_sqlglot_dialect_maps_dameng():
    assert to_sqlglot_dialect("dameng") == "oracle"
    assert to_sqlglot_dialect("dm8") == "oracle"
    assert to_sqlglot_dialect("oracle") == "oracle"


def test_apply_dialect_row_limit_dameng_uses_rownum():
    sql = apply_dialect_row_limit("SELECT id FROM users", dialect="dameng", limit=5)
    assert "ROWNUM <= 5" in sql


@pytest.mark.asyncio
async def test_factory_returns_dameng_adapter():
    db_config = SimpleNamespace(id=11, name="dameng_prod", db_type="dameng")

    with patch("app.core.orm.AsyncSessionLocal") as mock_session_local, \
         patch(
             "app.services.db_connection_service.DbConnectionService.get_config_by_name",
             new_callable=AsyncMock,
         ) as mock_get:
        mock_get.return_value = db_config
        mock_session_local.return_value.__aenter__ = AsyncMock(return_value=MagicMock())
        mock_session_local.return_value.__aexit__ = AsyncMock(return_value=False)

        adapter = await get_adapter("dameng_prod")
        assert adapter.__class__.__name__ == "DamengAdapter"
        assert adapter.source_id == 11


@pytest.mark.asyncio
async def test_pool_manager_create_dameng_pool():
    config = SimpleNamespace(
        host="dm.local",
        port=5236,
        database_name="SPIDER_TEST",
        db_user="SYSDBA",
        password="pw",
    )

    pool = await DataSourcePoolManager._create_dameng_pool(config)
    assert pool.__class__.__name__ == "DamengConnectionPool"
    assert pool._config["host"] == "dm.local"
    assert pool._config["port"] == 5236
    assert pool._config["database"] == "SPIDER_TEST"


@pytest.mark.asyncio
async def test_db_import_service_dameng_connection_and_tables():
    mock_dm = MagicMock()
    cursor = _FakeCursor(rows=[("USERS", "用户表", "TABLE"), ("V_USERS", "", "VIEW")], one=("SYSDBA",))
    conn = _FakeConn(cursor)
    mock_dm.connect.return_value = conn

    config = {
        "host": "dm.local",
        "port": 5236,
        "user": "SYSDBA",
        "password": "pw",
        "database": "",
    }

    with patch.dict("sys.modules", {"dmPython": mock_dm}):
        ok = await DBImportService.test_dameng_connection(config)
        tables = await DBImportService.get_dameng_tables(config)

    assert ok is True
    assert tables == [
        {"name": "USERS", "comment": "用户表", "type": "table"},
        {"name": "V_USERS", "comment": "", "type": "view"},
    ]
    # 未填 schema 时不额外执行 SET SCHEMA
    assert all("SET SCHEMA" not in sql for sql, _ in cursor.executed)
    # 表列表必须显式按当前模式 OWNER 过滤，不能信任 USER_* 视图的隐式范围
    assert any(
        "ALL_TAB_COMMENTS" in sql and "OWNER = ?" in sql and params == ("SYSDBA",)
        for sql, params in cursor.executed
    )


@pytest.mark.asyncio
async def test_db_import_service_dameng_tables_filtered_by_configured_schema():
    mock_dm = MagicMock()
    cursor = _FakeCursor(rows=[("CONFIG_INFO", "配置表", "TABLE")], one=("WHZSCQ_DEV",))
    conn = _FakeConn(cursor)
    mock_dm.connect.return_value = conn

    config = {
        "host": "dm.local",
        "port": 5236,
        "user": "SYSDBA",
        "password": "pw",
        "database": "WHZSCQ_DEV",
    }

    with patch.dict("sys.modules", {"dmPython": mock_dm}):
        tables = await DBImportService.get_dameng_tables(config)

    assert tables == [{"name": "CONFIG_INFO", "comment": "配置表", "type": "table"}]
    assert any('SET SCHEMA "WHZSCQ_DEV"' in sql for sql, _ in cursor.executed)
    assert any(
        "ALL_TAB_COMMENTS" in sql and "OWNER = ?" in sql and params == ("WHZSCQ_DEV",)
        for sql, params in cursor.executed
    )


@pytest.mark.asyncio
async def test_db_import_service_dameng_ddl_uses_dbms_metadata():
    mock_dm = MagicMock()
    cursor = MagicMock()
    cursor.fetchone = MagicMock(
        side_effect=[
            ("WHZSCQ_DEV",),
            ("TABLE",),
            ("CREATE TABLE WHZSCQ_DEV.USERS (ID NUMBER);",),
        ]
    )
    conn = _FakeConn(cursor)
    mock_dm.connect.return_value = conn

    with patch.dict("sys.modules", {"dmPython": mock_dm}):
        ddl = await DBImportService.get_dameng_ddl(
            {"host": "dm.local", "port": 5236, "user": "SYSDBA", "password": "pw", "database": "WHZSCQ_DEV"},
            ["USERS"],
        )

    assert "CREATE TABLE WHZSCQ_DEV.USERS" in ddl
    assert conn.closed is True
    ddl_calls = [call.args for call in cursor.execute.call_args_list]
    assert any("ALL_TAB_COMMENTS" in args[0] and "OWNER = ?" in args[0] for args in ddl_calls)
    assert any(
        "DBMS_METADATA.GET_DDL" in args[0]
        and len(args) > 1
        and args[1] == ("TABLE", "USERS", "WHZSCQ_DEV")
        for args in ddl_calls
    )


@pytest.mark.asyncio
async def test_dameng_adapter_execute_sql_and_preview():
    adapter = DamengAdapter(5)
    cursor = _FakeCursor(rows=[(1, "alice")])
    conn = _FakeConn(cursor)

    class _FakePool:
        async def run(self, fn):
            return await asyncio.to_thread(fn, conn)

    with patch.object(DataSourcePoolManager, "get_pool", new_callable=AsyncMock) as mock_pool:
        mock_pool.return_value = _FakePool()
        res = await adapter.execute_sql("SELECT id, name FROM users")
        preview = await adapter.preview("SELECT id, name FROM users", limit=3)

    assert res["columns"][0]["name"] == "ID"
    assert res["items"] == [[1, "alice"]]
    assert "ROWNUM <= 3" in cursor.executed[-1][0]
    assert preview["rows"] == [[1, "alice"]]


@pytest.mark.asyncio
async def test_dameng_adapter_rejects_write_sql():
    adapter = DamengAdapter(5)
    with pytest.raises(ValueError):
        await adapter.execute_sql("DELETE FROM users")
