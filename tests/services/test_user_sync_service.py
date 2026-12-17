import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.schemas.user_sync import (
    ThirdPartyUserSyncConfig,
    ThirdPartyUserSyncExtraDataMapping,
    ThirdPartyUserSyncFieldMap,
)
from app.services.user_sync_service import UserSyncService


def test_build_select_sql_mysql():
    field_map = ThirdPartyUserSyncFieldMap(
        user_name="login_name",
        real_name="display_name",
        remark="dept",
    )
    sql = UserSyncService._build_select_sql("hr_users", field_map, "mysql")
    assert "FROM `hr_users`" in sql
    assert "`login_name` AS user_name" in sql


def test_build_select_sql_with_extra_data_mappings():
    field_map = ThirdPartyUserSyncFieldMap(user_name="login_name")
    mappings = [
        ThirdPartyUserSyncExtraDataMapping(json_key="id", source_column="user_id"),
        ThirdPartyUserSyncExtraDataMapping(json_key="dept", source_column="dept_code"),
    ]
    sql = UserSyncService._build_select_sql("hr_users", field_map, "mysql", mappings)
    assert "`user_id` AS __extra__id" in sql
    assert "`dept_code` AS __extra__dept" in sql


def test_build_select_sql_dameng_uses_double_quotes():
    field_map = ThirdPartyUserSyncFieldMap(user_name="LOGIN_NAME", real_name="DISPLAY_NAME")
    sql = UserSyncService._build_select_sql("USERS", field_map, "dameng")
    assert 'FROM "USERS"' in sql
    assert '"LOGIN_NAME" AS "user_name"' in sql
    assert '"DISPLAY_NAME" AS "real_name"' in sql
    assert "`" not in sql


def test_db_type_with_surrounding_whitespace_is_normalized_for_quoting():
    field_map = ThirdPartyUserSyncFieldMap(user_name="LOGIN_NAME")

    sql = UserSyncService._build_select_sql("USERS", field_map, " dameng ")

    assert 'FROM "USERS"' in sql
    assert '"LOGIN_NAME" AS "user_name"' in sql
    assert UserSyncService._quote_alias("user_name", " DM8 ") == '"user_name"'


def test_normalize_external_user_accepts_uppercase_driver_aliases():
    mapping = ThirdPartyUserSyncExtraDataMapping(json_key="dept", source_column="dept")
    row = {
        "USER_NAME": " alice ",
        "REAL_NAME": "Alice",
        "REMARK": "研发",
        "EMAIL": "alice@example.com",
        "DEPT_CODE": "D1",
        "__EXTRA__DEPT": "引擎",
    }

    result = UserSyncService._normalize_external_user(row, [mapping])

    assert result == {
        "user_name": "alice",
        "real_name": "Alice",
        "remark": "研发",
        "email": "alice@example.com",
        "extra_data": '{"dept": "引擎"}',
        "dept_code": "D1",
    }


def test_build_extra_data_json():
    row = {
        "user_name": "alice",
        "__extra__id": 100,
        "__extra__dept": "RD",
    }
    mappings = [
        ThirdPartyUserSyncExtraDataMapping(json_key="id", source_column="user_id"),
        ThirdPartyUserSyncExtraDataMapping(json_key="dept", source_column="dept_code"),
    ]
    payload = UserSyncService._build_extra_data_json(row, mappings)
    assert payload == '{"id": 100, "dept": "RD"}'


def test_build_extra_data_json_null_as_empty_string():
    row = {
        "user_name": "alice",
        "__extra__id": 100,
        "__extra__dept": None,
    }
    mappings = [
        ThirdPartyUserSyncExtraDataMapping(json_key="id", source_column="user_id"),
        ThirdPartyUserSyncExtraDataMapping(json_key="dept", source_column="dept_code"),
    ]
    payload = UserSyncService._build_extra_data_json(row, mappings)
    assert payload == '{"id": 100, "dept": ""}'


def test_normalize_external_user():
    row = {"user_name": " alice ", "real_name": "Bob", "remark": None}
    result = UserSyncService._normalize_external_user(row)
    assert result == {
        "user_name": "alice",
        "real_name": "Bob",
        "remark": None,
        "email": None,
        "extra_data": None,
        "dept_code": None,
    }


def test_normalize_external_user_requires_username():
    assert UserSyncService._normalize_external_user({"user_name": "  "}) is None
    assert UserSyncService._normalize_external_user({}) is None


def test_format_sync_remark():
    assert UserSyncService._format_sync_remark(None) == "第三方同步"
    assert UserSyncService._format_sync_remark("研发部") == "第三方同步: 研发部"
    assert UserSyncService._format_sync_remark("第三方同步: 已有") == "第三方同步: 已有"


def test_schedule_to_cron():
    assert UserSyncService.schedule_to_cron("hourly") == {"minute": 0}
    assert UserSyncService.schedule_to_cron("daily") == {"hour": 2, "minute": 0}
    assert UserSyncService.schedule_to_cron("off") is None


def test_default_config_roundtrip():
    cfg = UserSyncService._default_config()
    assert cfg.enabled is False
    assert cfg.schedule == "off"
    assert cfg.field_map.user_name == ""


@pytest.mark.asyncio
async def test_run_sync_creates_new_user_by_username():
    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()

    config = ThirdPartyUserSyncConfig(
        enabled=True,
        connection_config_id=1,
        table_name="hr_users",
        field_map=ThirdPartyUserSyncFieldMap(user_name="login_name"),
    )
    external = [{"user_name": "alice", "real_name": "Alice", "remark": "研发", "extra_data": None}]

    with patch.object(UserSyncService, "fetch_external_users", AsyncMock(return_value=external)), \
         patch("app.services.user_sync_service.AuthService.generate_api_key", AsyncMock()) as mock_create:
        result = await UserSyncService.run_sync(db, config=config)

    assert result == {
        "created": 1, "updated": 0, "failed": 0,
        "dept_linked": 0, "dept_skipped": 0,
    }
    mock_create.assert_awaited_once()
    assert mock_create.await_args.kwargs["user_name"] == "alice"
    assert "user_id" not in mock_create.await_args.kwargs


@pytest.mark.asyncio
async def test_run_sync_updates_existing_user_by_username():
    db = AsyncMock()
    existing = SimpleNamespace(id=9, user_name="alice", real_name="Old", remark="old")
    db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=existing)))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()

    config = ThirdPartyUserSyncConfig(
        enabled=True,
        connection_config_id=1,
        table_name="hr_users",
        field_map=ThirdPartyUserSyncFieldMap(user_name="login_name"),
    )
    external = [{"user_name": "alice", "real_name": "Alice", "remark": "研发", "extra_data": None}]

    with patch.object(UserSyncService, "fetch_external_users", AsyncMock(return_value=external)), \
         patch("app.services.user_sync_service.AuthService.generate_api_key", AsyncMock()) as mock_create:
        result = await UserSyncService.run_sync(db, config=config)

    assert result == {
        "created": 0, "updated": 1, "failed": 0,
        "dept_linked": 0, "dept_skipped": 0,
    }
    mock_create.assert_not_called()
    assert existing.real_name == "Alice"
    assert existing.remark == "第三方同步: 研发"
