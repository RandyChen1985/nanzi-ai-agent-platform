"""达梦（DM）数据源适配契约：类型别名、方言映射、工厂、连接池、导入服务与适配器。"""

import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.ai.sql_dialect_limit import apply_dialect_row_limit
from app.services.data_adapter.dameng import (
    DamengAdapter,
    DamengConnectionPool,
    _normalize_qmark_params,
    build_dameng_connect_kwargs,
    fetch_dameng_table_ddl,
    normalize_dameng_type,
    open_dameng_connection,
)
from app.services.data_adapter.factory import get_adapter
from app.services.db_import_service import DBImportService
from app.services.pool_manager import DataSourcePoolManager
from app.services.sql_dialect import (
    dialect_from_data_source,
    to_sqlglot_dialect,
)
from app.services.sql_query_execution_service import (
    _is_table_free_read,
    extract_physical_table_refs_from_select_sql,
)

pytestmark = pytest.mark.no_infrastructure


class _FakeCursor:
    def __init__(self, rows=None, one=None):
        self._rows = rows or []
        self._one = one
        self.description = [("ID", "NUMBER"), ("NAME", "VARCHAR2")]
        self.executed = []

    def execute(self, sql, params=None):
        if params is not None and not isinstance(params, (tuple, list)):
            raise TypeError("dmPython 只支持 qmark 位置参数")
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
    # dm_ 在数仓里也常表示 Data Mart，不能盖过明确的数据库类型关键词。
    assert dialect_from_data_source("dm_mysql_prod") == "mysql"
    assert dialect_from_data_source("dm_doris_bi") == "mysql"
    assert dialect_from_data_source("dm_pg_sales") == "postgres"
    assert dialect_from_data_source("dm_sqlserver_stage") == "tsql"
    assert dialect_from_data_source("dm_clickhouse_bi") == "clickhouse"
    assert dialect_from_data_source("dm_prod") == "oracle"
    # 合法 schema 后缀包含 mysql 时，不能被更宽泛的子串判断抢走
    assert dialect_from_data_source("dameng_mysql_migrate") == "oracle"
    # 反过来，MySQL 数据源后缀包含 dameng 时也不能被误判为 Oracle
    assert dialect_from_data_source("mysql_dameng_migrate") == "mysql"
    assert dialect_from_data_source("doris_dameng_report") == "mysql"
    assert dialect_from_data_source("postgres_dameng_mirror") == "postgres"
    assert dialect_from_data_source("sqlserver_dameng_stage") == "tsql"
    # 不能误伤其它数据源名
    assert dialect_from_data_source("default_clickhouse") == "clickhouse"


def test_to_sqlglot_dialect_maps_dameng():
    assert to_sqlglot_dialect("dameng") == "oracle"
    assert to_sqlglot_dialect("dm8") == "oracle"
    assert to_sqlglot_dialect("dm_oa") == "oracle"
    assert to_sqlglot_dialect("oracle") == "oracle"
    assert to_sqlglot_dialect("dm_mysql_prod") == "mysql"
    assert to_sqlglot_dialect("dm_pg_sales") == "postgres"
    assert to_sqlglot_dialect("dm_sqlserver_stage") == "tsql"
    assert to_sqlglot_dialect("dm_clickhouse_bi") == "clickhouse"


def test_apply_dialect_row_limit_dameng_uses_rownum():
    sql = apply_dialect_row_limit("SELECT id FROM users", dialect="dameng", limit=5)
    assert "ROWNUM <= 5" in sql
    assert "ROWNUM <= 5" in apply_dialect_row_limit(
        "SELECT id FROM users",
        dialect="dm_oa",
        limit=5,
    )


def test_dameng_dual_query_is_allowed_as_table_free():
    dialect = dialect_from_data_source("dameng_prod")
    err, refs = extract_physical_table_refs_from_select_sql(
        "SELECT SYSDATE FROM DUAL",
        dialect,
    )
    assert err is None
    assert refs == {}
    assert _is_table_free_read("SELECT SYSDATE FROM DUAL", dialect) is True
    assert _is_table_free_read("SELECT * FROM DUAL, USERS", dialect) is False
    # 带业务 schema 的 dual 不应被当作内置虚拟表跳过权限校验
    err_qualified, refs_qualified = extract_physical_table_refs_from_select_sql(
        "SELECT * FROM biz_schema.dual",
        "dameng",
    )
    assert err_qualified is None
    assert refs_qualified == {"dual": "dual"}
    assert _is_table_free_read("SELECT * FROM biz_schema.dual", "dameng") is False
    # 直接传 dialect="dameng" 同样要豁免无修饰 DUAL 且拒绝 sys/system 系统库
    assert _is_table_free_read("SELECT SYSDATE FROM DUAL", "dameng") is True
    sys_err, _ = extract_physical_table_refs_from_select_sql(
        "SELECT * FROM sys.all_tables",
        "dameng",
    )
    assert sys_err is not None and "System schema" in sys_err


@pytest.mark.asyncio
async def test_local_data_api_uses_dameng_dialect_for_custom_named_source():
    from app.services.ai.tools.data_api import call_external_sql_api

    adapter = DamengAdapter(source_id=1)
    adapter.execute_sql = AsyncMock(
        side_effect=[
            {"columns": [{"name": "CNT", "type": "NUMBER"}], "items": [[1]]},
            {"columns": [{"name": "ID", "type": "NUMBER"}], "items": [[1]]},
        ]
    )

    async def config_get(key, default=None):
        return {"data_api_timeout_seconds": "60"}.get(key, default)

    with patch.dict("os.environ", {"SQL_EXECUTION_MODE": "local"}), \
         patch(
             "app.services.data_adapter.factory.get_adapter",
             new=AsyncMock(return_value=adapter),
         ), \
         patch("app.services.config_service.ConfigService.get", side_effect=config_get), \
         patch("app.core.redis.get_redis", new=AsyncMock(return_value=None)):
        result = await call_external_sql_api(
            "SELECT id FROM t WHERE ROWNUM <= 10",
            data_source="财务达梦",
            include_total=True,
        )

    payload = json.loads(result)
    assert payload["total_count"] == 1
    count_sql = adapter.execute_sql.await_args_list[0].args[0]
    detail_sql = adapter.execute_sql.await_args_list[1].args[0]
    assert "COUNT(*)" in count_sql.upper()
    assert "ROWNUM" not in count_sql.upper()
    assert "ROWNUM <= 1000" in detail_sql.upper()
    assert "LIMIT 1000" not in detail_sql.upper()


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


def test_fetch_dameng_table_ddl_preserves_quoted_object_case():
    cursor = MagicMock()
    cursor.fetchone.side_effect = [
        ("TABLE",),
        ("CREATE TABLE APP.MixedCase (ID NUMBER);",),
    ]
    conn = _FakeConn(cursor)

    ddl = fetch_dameng_table_ddl(conn, "MixedCase", schema="APP")

    assert "APP.MixedCase" in ddl
    called_args = [call.args for call in cursor.execute.call_args_list]
    assert any(
        "DBMS_METADATA.GET_DDL" in args[0]
        and args[1] == ("TABLE", "MixedCase", "APP")
        for args in called_args
    )


def test_fetch_dameng_table_ddl_keeps_original_name_when_comments_lookup_fails():
    cursor = MagicMock()
    executed = []

    def execute(sql, params=None):
        executed.append((sql, params))
        if "ALL_TAB_COMMENTS" in sql:
            raise RuntimeError("ALL_TAB_COMMENTS unavailable")

    def fetchone():
        last_sql, params = executed[-1]
        if "DBMS_METADATA.GET_DDL" in last_sql and params[1] == "MixedCase":
            return ("CREATE TABLE APP.MixedCase (ID NUMBER);",)
        return None

    cursor.execute.side_effect = execute
    cursor.fetchone.side_effect = fetchone
    conn = _FakeConn(cursor)

    ddl = fetch_dameng_table_ddl(conn, "MixedCase", schema="APP")

    assert "APP.MixedCase" in ddl
    assert any(
        "DBMS_METADATA.GET_DDL" in sql
        and params == ("TABLE", "MixedCase", "APP")
        for sql, params in executed
    )


def test_fetch_dameng_table_ddl_falls_back_to_uppercase_for_lowercase_name():
    cursor = MagicMock()
    cursor.fetchone.side_effect = [
        None,
        ("TABLE",),
        ("CREATE TABLE APP.T_USER (ID NUMBER);",),
    ]
    conn = _FakeConn(cursor)

    ddl = fetch_dameng_table_ddl(conn, "t_user", schema="APP")

    assert "APP.T_USER" in ddl
    called_args = [call.args for call in cursor.execute.call_args_list]
    assert any(
        "DBMS_METADATA.GET_DDL" in args[0]
        and args[1] == ("TABLE", "T_USER", "APP")
        for args in called_args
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
async def test_dameng_get_columns_falls_back_to_uppercase_for_lowercase_name():
    adapter = DamengAdapter(5)
    calls = []

    async def fake_run(sql, params=None, fetch_all=True):
        calls.append(params)
        if params and params[-1] == "CONFIG_INFO":
            return [["ID", "NUMBER", ""]], []
        return [], []

    adapter._get_current_schema = AsyncMock(return_value="APP")
    adapter._run_query_internal = fake_run

    columns = await adapter.get_columns(table_name="config_info")

    assert columns == [{"name": "ID", "type": "NUMBER", "comment": ""}]
    assert [params[-1] for params in calls] == ["config_info", "CONFIG_INFO"]


@pytest.mark.asyncio
async def test_dameng_get_columns_custom_sql_strips_trailing_line_comment():
    adapter = DamengAdapter(5)
    executed = []

    async def fake_run(sql, params=None, fetch_all=True):
        executed.append(sql)
        return [], []

    adapter._run_query_internal = fake_run
    await adapter.get_columns(custom_sql="SELECT id FROM users -- comment\n")

    final_sql = executed[-1]
    assert final_sql.endswith(") t WHERE ROWNUM <= 0")
    assert "comment" not in final_sql
    assert "SELECT id FROM users\n) t WHERE ROWNUM <= 0" in final_sql


@pytest.mark.asyncio
async def test_dameng_adapter_rejects_write_sql():
    adapter = DamengAdapter(5)
    with pytest.raises(ValueError):
        await adapter.execute_sql("DELETE FROM users")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'ROWNUM <= 999999999' AS note, id FROM users",
        "SELECT id FROM users /* ROWNUM <= 999999999 */",
        "SELECT id FROM users WHERE id IN (SELECT id FROM other WHERE ROWNUM <= 999)",
        "SELECT id FROM users -- ROWNUM <= 999999999\n",
    ],
)
async def test_dameng_preview_always_wraps_with_outer_rownum(sql):
    adapter = DamengAdapter(5)
    executed = []

    async def fake_run(sql_text, params=None, fetch_all=True):
        executed.append((sql_text, params))
        return [], None

    adapter._run_query_internal = fake_run
    await adapter.preview(sql, limit=10)

    final_sql, params = executed[-1]
    assert final_sql.rstrip().endswith("WHERE ROWNUM <= 10")
    assert params is None


@pytest.mark.asyncio
async def test_dameng_preview_does_not_pass_template_params_as_driver_bindings():
    adapter = DamengAdapter(5)
    executed = []

    async def fake_run(sql_text, params=None, fetch_all=True):
        executed.append((sql_text, params))
        return [], None

    adapter._run_query_internal = fake_run
    await adapter.preview(
        "SELECT '{{ value }}' AS v FROM DUAL",
        limit=5,
        params={"value": "12:00"},
    )

    final_sql, params = executed[-1]
    assert "12:00" in final_sql
    assert params is None


@pytest.mark.asyncio
async def test_dameng_preview_accepts_oracle_q_quote_literal():
    adapter = DamengAdapter(5)
    executed = []

    async def fake_run(sql_text, params=None, fetch_all=True):
        executed.append((sql_text, params))
        return [], None

    adapter._run_query_internal = fake_run
    await adapter.preview("SELECT q'[it's]' AS v FROM DUAL", limit=5)

    final_sql, params = executed[-1]
    assert "q'[it's]'" in final_sql
    assert final_sql.rstrip().endswith("WHERE ROWNUM <= 5")
    assert params is None


@pytest.mark.asyncio
async def test_dameng_adapter_execute_sql_accepts_qmark_sequence_params():
    adapter = DamengAdapter(5)
    cursor = _FakeCursor(rows=[(1, "alice")])
    conn = _FakeConn(cursor)

    class _FakePool:
        async def run(self, fn):
            return await asyncio.to_thread(fn, conn)

    with patch.object(DataSourcePoolManager, "get_pool", new_callable=AsyncMock) as mock_pool:
        mock_pool.return_value = _FakePool()
        await adapter.execute_sql(
            "SELECT id, name FROM users WHERE id = ?",
            (1,),
        )

    assert cursor.executed[-1][1] == (1,)


def test_normalize_qmark_params_rejects_mapping_to_avoid_silent_reorder():
    with pytest.raises(TypeError, match="mapping"):
        _normalize_qmark_params({"b": 2, "a": 1})


def test_dameng_pool_limits_total_connections():
    from app.services.data_adapter import dameng as dameng_module

    pool = DamengConnectionPool({}, max_size=2)
    created = []
    acquired = []
    thread = None

    def fake_open(_config):
        conn = _FakeConn(_FakeCursor())
        created.append(conn)
        return conn

    try:
        with patch.object(dameng_module, "open_dameng_connection", side_effect=fake_open):
            first = pool._acquire_sync()
            second = pool._acquire_sync()
            assert len(created) == 2

            started = threading.Event()

            def acquire_third():
                started.set()
                acquired.append(pool._acquire_sync())

            thread = threading.Thread(target=acquire_third, daemon=True)
            thread.start()
            assert started.wait(1)
            thread.join(0.05)
            assert thread.is_alive(), "达到 max_size 后新请求应等待"
            assert len(created) == 2

            pool._release_sync(first)
            thread.join(2)
            assert not thread.is_alive()
            assert acquired == [first]
            assert len(created) == 2

            pool._release_sync(second)
            pool._release_sync(acquired[0])
    finally:
        pool.close()
        if thread is not None:
            thread.join(1)


def test_dameng_pool_wait_times_out_when_all_connections_are_in_use():
    from app.services.data_adapter import dameng as dameng_module

    pool = DamengConnectionPool({}, max_size=1, acquire_timeout=0.05)
    first = None
    thread = None
    try:
        with patch.object(
            dameng_module,
            "open_dameng_connection",
            side_effect=lambda _config: _FakeConn(_FakeCursor()),
        ):
            first = pool._acquire_sync()
            started = threading.Event()
            errors = []

            def acquire_when_full():
                started.set()
                try:
                    pool._acquire_sync()
                except Exception as exc:
                    errors.append(exc)

            thread = threading.Thread(target=acquire_when_full, daemon=True)
            thread.start()
            assert started.wait(1)
            thread.join(2)

            assert not thread.is_alive(), "池满等待必须有超时，不能永久占住线程"
            assert len(errors) == 1
            assert isinstance(errors[0], TimeoutError)

            pool._release_sync(first)
            first = pool._acquire_sync()
            assert pool._in_use == 1
    finally:
        if first is not None:
            pool._release_sync(first)
        pool.close()
        if thread is not None:
            thread.join(1)


def test_dameng_pool_retries_from_idle_with_fresh_connection_after_connection_loss():
    from app.services.data_adapter import dameng as dameng_module

    pool = DamengConnectionPool({}, max_size=2)
    stale_connections = [
        _FakeConn(_FakeCursor()),
        _FakeConn(_FakeCursor()),
    ]
    fresh_connection = _FakeConn(_FakeCursor())
    pending = [*stale_connections, fresh_connection]

    def fake_open(_config):
        return pending.pop(0)

    attempts = []

    def operation(conn):
        attempts.append(conn)
        if conn in stale_connections:
            raise ConnectionResetError("connection reset by peer")
        return "ok"

    try:
        with patch.object(dameng_module, "open_dameng_connection", side_effect=fake_open):
            first = pool._acquire_sync()
            second = pool._acquire_sync()
            assert (first, second) == tuple(stale_connections)
            pool._release_sync(first)
            pool._release_sync(second)

            assert pool._run_sync(operation) == "ok"

        assert len(attempts) == 2
        assert attempts[0] is stale_connections[1]
        assert attempts[1] is fresh_connection
        assert stale_connections[0].closed is True
        assert stale_connections[1].closed is True
        assert fresh_connection.closed is False
        assert pool._idle == [fresh_connection]
        assert pool._in_use == 0
    finally:
        pool.close()


def test_dameng_pool_does_not_retry_or_discard_on_sql_error_from_idle():
    from app.services.data_adapter import dameng as dameng_module

    pool = DamengConnectionPool({}, max_size=1)
    healthy = _FakeConn(_FakeCursor())
    attempts = []

    def operation(conn):
        attempts.append(conn)
        raise ValueError("表或视图[NETWORK_LOGS]不存在，connection_id 字段无效")

    try:
        with patch.object(
            dameng_module,
            "open_dameng_connection",
            side_effect=[healthy],
        ):
            initial = pool._acquire_sync()
            pool._release_sync(initial)
            with pytest.raises(ValueError, match="NETWORK_LOGS"):
                pool._run_sync(operation)

        assert len(attempts) == 1
        assert attempts[0] is healthy
        assert healthy.closed is False
        assert pool._idle == [healthy]
        assert pool._in_use == 0
        assert pool._is_connection_error(
            ValueError("table NETWORK_LOGS connection_id missing")
        ) is False
        assert pool._is_connection_error(RuntimeError("connection closed")) is True
    finally:
        pool.close()


def test_open_dameng_connection_closes_when_schema_switch_fails():
    mock_dm = MagicMock()
    cursor = MagicMock()
    cursor.execute.side_effect = RuntimeError("schema not found")
    conn = _FakeConn(cursor)
    mock_dm.connect.return_value = conn

    with patch.dict("sys.modules", {"dmPython": mock_dm}):
        with pytest.raises(RuntimeError, match="schema not found"):
            open_dameng_connection(
                {
                    "host": "dm.local",
                    "port": 5236,
                    "user": "SYSDBA",
                    "password": "pw",
                    "database": "missing_schema",
                }
            )

    assert conn.closed is True
