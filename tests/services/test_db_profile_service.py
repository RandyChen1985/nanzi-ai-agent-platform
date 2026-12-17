import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.db_connection import DbProfileTask
from app.services.db_profile_service import (
    DbProfileService,
    TASK_STATUS_RUNNING,
    TASK_STATUS_DONE,
    TASK_STATUS_CANCELLED,
    STALE_TASK_MINUTES,
)


def test_extract_result_rows_prefers_rows_then_items():
    assert DbProfileService._extract_result_rows({"rows": [[1]], "items": [[2]]}) == [[1]]
    assert DbProfileService._extract_result_rows({"items": [[2]]}) == [[2]]
    assert DbProfileService._extract_result_rows({}) == []


def test_extract_column_names_from_dict_columns():
    cols = [{"name": "ID", "type": "NUMBER"}, {"name": "NAME", "type": "VARCHAR2"}]
    assert DbProfileService._extract_column_names(cols) == ["ID", "NAME"]


def test_sanitize_sample_value_truncates_long_strings():
    long_text = "x" * 200
    result = DbProfileService._sanitize_sample_value(long_text)
    assert result.endswith("...")
    assert len(result) == 153


def test_truncate_ddl():
    ddl = "A" * 70000
    truncated = DbProfileService._truncate_ddl(ddl)
    assert len(truncated) < len(ddl)
    assert "truncated" in truncated


def test_post_process_scores_penalizes_empty_samples():
    score, temp, reason, ignored = DbProfileService._post_process_scores(
        {"confidence_score": 90, "is_temporary": False, "confidence_reason": "ok"},
        "[]",
        "orders",
    )
    assert score == 60
    assert "样例数据为空" in reason


def test_post_process_scores_penalizes_temp_table_names():
    score, temp, reason, ignored = DbProfileService._post_process_scores(
        {"confidence_score": 90, "is_temporary": False, "confidence_reason": ""},
        json.dumps([{"id": 1}]),
        "tmp_orders",
    )
    assert temp == 1
    assert score == 50
    assert ignored == 1


def test_profile_table_key_is_case_and_space_insensitive_on_mysql():
    assert DbProfileService._profile_table_key("CONFIG_INFO", "mysql") == "config_info"
    assert DbProfileService._profile_table_key(" config_info ", "mysql") == "config_info"


def test_profile_table_key_preserves_case_on_postgresql():
    assert DbProfileService._profile_table_key("Public.Foo", "postgresql") == "Public.Foo"
    assert DbProfileService._profile_table_key("Public.foo", "postgresql") == "Public.foo"


def test_normalize_tables_info_dedupes_case_insensitive_names():
    tables = [
        {"name": "CONFIG_INFO", "comment": "配置表", "type": "table"},
        {"name": "config_info", "comment": "重复", "type": "table"},
        {"name": " V_USERS ", "comment": "", "type": "view"},
        {"name": "", "comment": "", "type": "table"},
    ]
    normalized = DbProfileService._normalize_tables_info(tables, "mysql")
    assert [item["name"] for item in normalized] == ["CONFIG_INFO", "V_USERS"]


def test_normalize_tables_info_preserves_case_distinct_names_on_postgresql():
    tables = [
        {"name": "public.Foo", "comment": "大写", "type": "table"},
        {"name": "public.foo", "comment": "小写", "type": "table"},
    ]
    normalized = DbProfileService._normalize_tables_info(tables, "postgresql")
    assert [item["name"] for item in normalized] == ["public.Foo", "public.foo"]


def test_postgres_legacy_profile_reused_when_case_variant_is_unique():
    old_profile = SimpleNamespace(table_name="config_info")
    existing = {"config_info": old_profile}

    DbProfileService._adopt_postgres_legacy_profiles(
        existing,
        [{"name": "CONFIG_INFO", "type": "table"}],
    )

    assert list(existing) == ["CONFIG_INFO"]
    assert existing["CONFIG_INFO"] is old_profile


def test_postgres_legacy_profile_not_adopted_when_multiple_case_variants_are_unclaimed():
    old_profile = SimpleNamespace(table_name="config_info")
    existing = {"config_info": old_profile}

    DbProfileService._adopt_postgres_legacy_profiles(
        existing,
        [
            {"name": "CONFIG_INFO", "type": "table"},
            {"name": "Config_Info", "type": "table"},
        ],
    )

    assert existing == {"config_info": old_profile}


def test_postgres_case_variant_does_not_steal_exact_matched_profile():
    exact_profile = SimpleNamespace(table_name="foo")
    existing = {"foo": exact_profile}

    DbProfileService._adopt_postgres_legacy_profiles(
        existing,
        [{"name": "Foo", "type": "table"}, {"name": "foo", "type": "table"}],
    )

    assert existing == {"foo": exact_profile}


@pytest.mark.asyncio
async def test_fetch_sample_data_dameng_preserves_quoted_table_case():
    adapter = AsyncMock()
    adapter.execute_sql.return_value = {
        "columns": [{"name": "ID", "type": "NUMBER"}],
        "items": [[1]],
    }
    await DbProfileService._fetch_sample_data(adapter, "dameng", "Config_Info")
    executed_sql = adapter.execute_sql.await_args.args[0]
    assert 'SELECT * FROM "Config_Info" WHERE ROWNUM <= 3' == executed_sql


@pytest.mark.asyncio
async def test_fetch_sample_data_dameng_falls_back_to_uppercase():
    adapter = AsyncMock()
    adapter.execute_sql.side_effect = [
        RuntimeError("invalid table or view"),
        {"columns": [{"name": "ID", "type": "NUMBER"}], "items": [[1]]},
    ]

    result = await DbProfileService._fetch_sample_data(adapter, "dameng", "config_info")

    assert json.loads(result) == [{"ID": 1}]
    executed = [call.args[0] for call in adapter.execute_sql.await_args_list]
    assert executed == [
        'SELECT * FROM "config_info" WHERE ROWNUM <= 3',
        'SELECT * FROM "CONFIG_INFO" WHERE ROWNUM <= 3',
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("db_type", "table_name", "expected_sql"),
    [
        ("dameng", 'weird"table', 'SELECT * FROM "weird""table" WHERE ROWNUM <= 3'),
        ("oracle", 'weird"table', 'SELECT * FROM "weird""table" WHERE ROWNUM <= 3'),
        ("mysql", "weird`table", "SELECT * FROM `weird``table` LIMIT 3"),
    ],
)
async def test_fetch_sample_data_escapes_identifier_quotes(db_type, table_name, expected_sql):
    adapter = AsyncMock()
    adapter.execute_sql.return_value = {
        "columns": [{"name": "ID", "type": "NUMBER"}],
        "items": [[1]],
    }

    await DbProfileService._fetch_sample_data(adapter, db_type, table_name)

    assert adapter.execute_sql.await_args.args[0] == expected_sql


def test_is_task_stale():
    fresh = DbProfileTask(
        connection_id=1,
        status=TASK_STATUS_RUNNING,
        total_tables=10,
        processed_tables=1,
        updated_at=datetime.now(),
    )
    stale = DbProfileTask(
        connection_id=1,
        status=TASK_STATUS_RUNNING,
        total_tables=10,
        processed_tables=1,
        updated_at=datetime.now() - timedelta(minutes=STALE_TASK_MINUTES + 1),
    )
    assert DbProfileService._is_task_stale(fresh) is False
    assert DbProfileService._is_task_stale(stale) is True


@pytest.mark.asyncio
async def test_fetch_sample_data_builds_json():
    adapter = AsyncMock()
    adapter.execute_sql.return_value = {
        "columns": [{"name": "ID", "type": "int"}],
        "items": [[1], [2]],
    }
    result = await DbProfileService._fetch_sample_data(adapter, "mysql", "orders")
    parsed = json.loads(result)
    assert len(parsed) == 2
    assert parsed[0]["ID"] == 1


@pytest.mark.asyncio
async def test_should_stop_when_task_cancelled():
    cancelled_task = MagicMock()
    cancelled_task.status = TASK_STATUS_CANCELLED

    with patch.object(DbProfileService, "get_task_status", AsyncMock(return_value=cancelled_task)):
        assert await DbProfileService._should_stop_profiling(1) is True


def test_parse_column_types_from_ddl():
    ddl = """
    CREATE TABLE orders (
      id INT PRIMARY KEY,
      `user_name` VARCHAR(100),
      created_at DATETIME
    );
    """
    types = DbProfileService._parse_column_types_from_ddl(ddl)
    assert types["id"] == "INT"
    assert types["user_name"] == "VARCHAR(100)"
    assert types["created_at"] == "DATETIME"


def test_profile_to_import_table_maps_columns():
    profile = MagicMock()
    profile.table_name = "orders"
    profile.ai_term = "订单表"
    profile.ai_description = "存储订单"
    profile.ai_tags = ["交易"]
    profile.ddl = "CREATE TABLE orders (id INT, amount DECIMAL(10,2));"
    profile.columns_profile = [
        {"name": "id", "term": "订单ID", "desc": "主键"},
        {"name": "amount", "term": "金额", "desc": "订单金额"},
    ]

    table = DbProfileService._profile_to_import_table(profile)
    assert table["physical_name"] == "orders"
    assert table["term"] == "订单表"
    assert len(table["columns"]) == 2
    assert table["columns"][0]["type"] == "INT"
    assert table["columns"][1]["type"] == "DECIMAL(10,2)"


def test_normalize_page_clamps_values():
    page, size = DbProfileService._normalize_page(0, 9999)
    assert page == 1
    assert size == 200
    page, size = DbProfileService._normalize_page(3, 50)
    assert page == 3
    assert size == 50


@pytest.mark.asyncio
async def test_reconcile_marks_done_when_all_profiles_finished():
    task = DbProfileTask(
        connection_id=1,
        status=TASK_STATUS_RUNNING,
        total_tables=4816,
        processed_tables=4815,
        current_table="last_table",
        updated_at=datetime.now(),
    )
    db = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    with patch.object(DbProfileService, "get_task_status", AsyncMock(return_value=task)), patch.object(
        DbProfileService, "_get_profile_status_counts", AsyncMock(return_value={2: 4816})
    ):
        result = await DbProfileService.reconcile_profiling_task_status(db, 1, commit=True)

    assert result.status == TASK_STATUS_DONE
    assert result.processed_tables == 4816
    assert result.current_table is None
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_reconcile_keeps_running_when_pending_tables_remain():
    task = DbProfileTask(
        connection_id=1,
        status=TASK_STATUS_RUNNING,
        total_tables=100,
        processed_tables=10,
        updated_at=datetime.now(),
    )
    db = AsyncMock()
    db.commit = AsyncMock()

    with patch.object(DbProfileService, "get_task_status", AsyncMock(return_value=task)), patch.object(
        DbProfileService,
        "_get_profile_status_counts",
        AsyncMock(return_value={0: 90, 2: 10}),
    ):
        result = await DbProfileService.reconcile_profiling_task_status(db, 1, commit=True)

    assert result.status == TASK_STATUS_RUNNING
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_resets_stale_running_tables():
    task = DbProfileTask(
        connection_id=1,
        status=TASK_STATUS_RUNNING,
        total_tables=10,
        processed_tables=9,
        updated_at=datetime.now() - timedelta(minutes=STALE_TASK_MINUTES + 1),
    )
    db = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock()
    db.flush = AsyncMock()

    with patch.object(DbProfileService, "get_task_status", AsyncMock(return_value=task)), patch.object(
        DbProfileService,
        "_get_profile_status_counts",
        AsyncMock(return_value={1: 1, 2: 9}),
    ):
        result = await DbProfileService.reconcile_profiling_task_status(db, 1, commit=True)

    assert result.status == TASK_STATUS_RUNNING
    db.execute.assert_awaited_once()
    db.commit.assert_not_awaited()


def test_apply_profile_order_defaults_to_table_name_asc():
    from sqlalchemy import select
    from app.models.db_connection import DbTableProfile

    stmt = DbProfileService._apply_profile_order(select(DbTableProfile))
    order_sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "table_name" in order_sql.lower()
    assert "asc" in order_sql.lower()


def test_apply_profile_order_supports_confidence_desc():
    from sqlalchemy import select
    from app.models.db_connection import DbTableProfile

    stmt = DbProfileService._apply_profile_order(
        select(DbTableProfile), sort_by="confidence_score", sort_order="desc"
    )
    order_sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "confidence_score" in order_sql.lower()
    assert "desc" in order_sql.lower()
