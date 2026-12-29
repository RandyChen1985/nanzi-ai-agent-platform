"""Unit tests for 方案 A — database-error-driven schema-stale correction."""

import pytest

from app.services.ai.chatbi_sql_query_binding import (
    bindings_to_table_columns,
    extract_schema_table_bindings,
)
from app.services.ai.runners.chatbi.schema_stale_correction import (
    build_stale_correction,
    build_stale_repair_hint,
    classify_stale,
    is_stale_driver_error,
)
from app.services.ai.runners.chatbi.repair_policy import (
    current_repair_kind,
    reset_state_for_repair,
)
from app.services.ai.runners.chatbi.run_state import DataRunState


pytestmark = pytest.mark.no_infrastructure

_SCHEMA = """
dataset: pue_metrics
table_name: device_pue
columns: device_id, region, cpu_power, cpu_power_old, pue

dataset: room_assets
table_name: asset_info
columns: id, asset_name, owner
"""


@pytest.fixture
def schema_state():
    schema_output = _SCHEMA.strip()
    table_bindings = extract_schema_table_bindings(schema_output)
    schema_table_columns = bindings_to_table_columns(table_bindings)
    return schema_output, table_bindings, schema_table_columns


# ---------------------------------------------------------------- 驱动条件

def test_is_stale_driver_error_recognizes_unknown_column():
    assert is_stale_driver_error("Error: unknown column 'cpu_power_old'")
    assert is_stale_driver_error("column 'region' does not exist")
    assert is_stale_driver_error('ORA-00904: "CPU_POWER": invalid identifier')


def test_is_stale_driver_error_rejects_other_errors():
    assert is_stale_driver_error("syntax error near 'SELECT'") is False
    assert is_stale_driver_error("division by zero") is False


# ---------------------------------------------------------------- 编造 vs 真实过时

def test_classify_stale_drops_only_schema_declared_column(schema_state):
    _, _, schema_columns = schema_state
    table_keys = set(schema_columns.keys())

    real = classify_stale("cpu_power_old", table_keys=table_keys, schema_columns=schema_columns)
    assert real.safe_to_drop is True
    assert real.table_key is not None

    fabricated = classify_stale("made_up_power", table_keys=table_keys, schema_columns=schema_columns)
    assert fabricated.safe_to_drop is False  # schema 未声明 -> 编造，绝不删

    qualified = classify_stale("asset_info.owner", table_keys=table_keys, schema_columns=schema_columns)
    assert qualified.safe_to_drop is True


def test_build_stale_correction_no_drop_when_only_fabricated(schema_state):
    _, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "unknown column 'totally_made_up'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
    )
    assert correction.usable is False
    assert correction.corrected_schema_output == ""
    assert [s for s in correction.stale_columns if s.safe_to_drop] == []


def test_build_stale_correction_drops_real_stale_column(schema_state):
    schema_output, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "unknown column 'cpu_power_old'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
    )
    assert correction.usable is True
    assert correction.corrected_schema_output != ""
    # 剔除后不应再包含失效列
    assert "cpu_power_old" not in correction.corrected_schema_output
    # 剩余列里应仍有该表其余列
    assert any("cpu_power" in cols for cols in correction.remaining_table_columns.values())
    assert "cpu_power_old" not in sum(correction.remaining_table_columns.values(), [])


def test_build_stale_correction_drops_multiple_columns_in_same_table(schema_state):
    """测试单表同时剔除多个失效列，验证所有失效列均被移除且不发生字典覆盖。"""
    schema_output, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "unknown column 'cpu_power_old' and unknown column 'region'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
    )
    assert correction.usable is True
    assert "cpu_power_old" not in correction.corrected_schema_output
    assert "region" not in correction.corrected_schema_output
    # device_pue 剩余列中不应含这二者，但应保留其他列
    device_cols = correction.remaining_table_columns.get("device_pue", [])
    assert "cpu_power_old" not in device_cols
    assert "region" not in device_cols
    assert "device_id" in device_cols
    assert "cpu_power" in device_cols


def test_classify_stale_with_table_prefix_prefers_exact_table():
    """测试带表名前缀时优先精准匹配对应表，避免被无序遍历或同名字段误伤。"""
    schema_columns = {
        "device_pue": ["id", "status", "cpu_power"],
        "asset_info": ["id", "status", "owner"],
    }
    table_keys = set(schema_columns.keys())

    # asset_info.status 明确指定了 asset_info
    col = classify_stale("asset_info.status", table_keys=table_keys, schema_columns=schema_columns)
    assert col.safe_to_drop is True
    assert col.table_key == "asset_info"

    # device_pue.status 明确指定了 device_pue
    col2 = classify_stale("device_pue.status", table_keys=table_keys, schema_columns=schema_columns)
    assert col2.safe_to_drop is True
    assert col2.table_key == "device_pue"


def test_build_stale_repair_hint_lists_dropped_and_remaining(schema_state):
    _, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "unknown column 'cpu_power_old'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
    )
    hint = build_stale_repair_hint(correction)
    assert "cpu_power_old" in hint
    assert "device_pue" in hint and "cpu_power" in hint
    assert "禁止" in hint


# ---------------------------------------------------------------- repair policy / 熔断

def test_repair_kind_stale_column_corrected(schema_state):
    _, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "unknown column 'cpu_power_old'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
    )
    state = DataRunState()
    state.stale_columns_dropped = [
        {"field_name": s.field_name, "table_key": s.table_key} for s in correction.stale_columns if s.safe_to_drop
    ]
    state.corrected_schema_output = correction.corrected_schema_output
    state.corrected_table_columns = correction.remaining_table_columns
    state.stale_correction_applied = True

    assert current_repair_kind(state) == "stale_column_corrected"


def test_repair_kind_suppressed_after_consumed(schema_state):
    _, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "unknown column 'cpu_power_old'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
    )
    state = DataRunState()
    state.corrected_schema_output = correction.corrected_schema_output
    state.corrected_table_columns = correction.remaining_table_columns
    state.stale_correction_applied = True
    assert current_repair_kind(state) == "stale_column_corrected"

    # 进入修复（reset_state_for_repair）后熔断为已消费，不再反复触发。
    reset_state_for_repair(state)
    assert state.stale_repair_consumed is True
    assert current_repair_kind(state) != "stale_column_corrected"


def test_stale_correction_not_applied_when_nothing_to_drop(schema_state):
    # 全为编造列 -> 不设 corrected_schema_output -> 不进入 stale 修复 kind
    _, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "unknown column 'ghost_field'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
    )
    assert correction.usable is False
    state = DataRunState()
    # 模拟 tool_result_handlers 只在 usable 时才设置这些字段
    if correction.usable:
        state.corrected_schema_output = correction.corrected_schema_output
        state.stale_correction_applied = True
    assert current_repair_kind(state) != "stale_column_corrected"


def test_apply_sql_tool_result_syncs_schema_table_columns(schema_state):
    """测试 apply_sql_tool_result 在过时列剔除时，同步将 state.schema_table_columns 更新为剩余有效列。"""
    from unittest.mock import MagicMock
    from app.services.ai.runners.chatbi.tool_result_handlers import apply_sql_tool_result

    schema_output, table_bindings, schema_columns = schema_state
    state = DataRunState()
    state.schema_completed = True
    state.table_bindings = table_bindings
    state.schema_table_columns = dict(schema_columns)

    runner = MagicMock()
    runner._is_sql_repeat_gate_block.return_value = False
    runner._is_sql_static_gate_block.return_value = False
    runner._is_time_range_gate_block.return_value = False
    runner._is_sql_sandbox_gate_block.return_value = False
    runner._is_sql_plan_gate_block.return_value = False
    runner._is_failed_sql_repeat_gate_block.return_value = False
    runner._is_schema_gate_block.return_value = False
    runner._try_parse_json_output.return_value = {}
    runner._detect_empty_result.return_value = ""
    runner._is_diagnostic_sql.return_value = False
    runner._detect_sql_error.return_value = (True, "Error: unknown column 'cpu_power_old'")
    runner._is_sql_fatal_error.return_value = False
    runner._normalize_sql_text.return_value = "select cpu_power_old from device_pue"
    runner._is_sql_schema_preflight_error.return_value = False
    runner._is_schema_reference_sql_error.return_value = True

    apply_sql_tool_result(
        runner,
        state,
        tool_args={"sql": "select cpu_power_old from device_pue"},
        output="Error: unknown column 'cpu_power_old'",
    )

    assert state.stale_correction_applied is True
    # 验证 schema_table_columns 已被同步更新，剔除了失效列
    assert "cpu_power_old" not in state.schema_table_columns["device_pue"]
    assert "cpu_power" in state.schema_table_columns["device_pue"]
    assert state.schema_table_columns == state.corrected_table_columns
    assert state.schema_refresh_required is False

# ---------------------------------------------------------------- SQL 作用域与不猜表

def test_classify_stale_does_not_guess_table_when_multiple_tables_declare_same_column():
    """同名列在多张表声明且无 SQL 上下文时，不得按字母序猜归属表。"""
    schema_columns = {
        "device_pue": ["id", "status"],
        "asset_info": ["id", "status"],
    }
    col = classify_stale("status", table_keys=set(schema_columns), schema_columns=schema_columns)
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_classify_stale_does_not_guess_when_prefix_is_not_a_table_or_alias():
    """历史误报样本：SQL 引用了未 JOIN 的别名 a，报错 a.name 不得被挂到含 name 的任意表。"""
    schema_columns = {
        "ai_agent_access_logs": ["id", "username"],
        "ai_agent_roles": ["id", "name"],
    }
    col = classify_stale("a.name", table_keys=set(schema_columns), schema_columns=schema_columns)
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_classify_stale_resolves_sql_table_alias():
    """报错前缀是 SQL 表别名时，应按别名映射回物理表再判定。"""
    schema_columns = {
        "device_pue": ["id", "status"],
        "asset_info": ["id", "status"],
    }
    sql = "SELECT d.status FROM device_pue d WHERE d.status = 1"
    col = classify_stale(
        "d.status",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is True
    assert col.table_key == "device_pue"


def test_classify_stale_rejects_subquery_alias_prefix():
    """报错前缀是子查询别名（即使与基表同名），属于 SQL 作用域问题，不得判物理字段缺失。"""
    schema_columns = {"dim_proj": ["id", "prod_pdt_cd", "proj_name"]}
    sql = (
        "SELECT dim_proj.prod_pdt_cd FROM "
        "(SELECT id FROM dim_proj) dim_proj WHERE dim_proj.id = 1"
    )
    col = classify_stale(
        "dim_proj.prod_pdt_cd",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_classify_stale_rejects_table_prefix_not_referenced_in_sql():
    """前缀指向真实表但该表未在 SQL 引用（漏 JOIN/写错表），不得判定该表字段缺失。"""
    schema_columns = {
        "ai_agent_roles": ["id", "name"],
        "ai_agent_execution_history": ["id", "agent_id"],
    }
    sql = "SELECT h.agent_id FROM ai_agent_execution_history h"
    col = classify_stale(
        "ai_agent_roles.name",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_classify_stale_scopes_unqualified_column_to_sql_referenced_table():
    """无前缀报错列应按 SQL 实际引用表判断：引用表未声明则不挂到其它表。"""
    schema_columns = {
        "db_profile_tasks": ["id", "task_name"],
        "meta_db_connection_configs": ["id", "name"],
    }
    sql = "SELECT name FROM db_profile_tasks ORDER BY id"
    col = classify_stale(
        "name",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_classify_stale_unqualified_column_with_sql_matches_declared_referenced_table():
    """无前缀报错列且 SQL 实际引用表声明了该列时，正常判定为该表过时列。"""
    schema_columns = {
        "meta_db_connection_configs": ["id", "name"],
        "db_profile_tasks": ["id", "task_name"],
    }
    sql = "SELECT name FROM meta_db_connection_configs ORDER BY id"
    col = classify_stale(
        "name",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is True
    assert col.table_key == "meta_db_connection_configs"


def test_build_stale_correction_uses_sql_scope_to_avoid_misattribution(schema_state):
    """build_stale_correction 透传 SQL：SQL 引用的表未声明报错列时不再误挂到其它表。"""
    _, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "Unknown column 'region' in 'field list'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
        sql="SELECT owner FROM asset_info",
    )
    assert correction.usable is False


def test_classify_stale_conservative_when_sql_unparseable():
    """提供了 SQL 但解析失败时不得退回跨表/精确前缀猜表，保守不剔除。"""
    schema_columns = {"device_pue": ["id", "cpu_power_old"]}
    col = classify_stale(
        "device_pue.cpu_power_old",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql="SELECT FROM WHERE ???",
    )
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_build_stale_correction_conservative_when_sql_unparseable(schema_state):
    """build_stale_correction 同样在 SQL 解析失败时不剔除，避免误报。"""
    _, table_bindings, schema_columns = schema_state
    correction = build_stale_correction(
        "Unknown column 'cpu_power_old' in 'field list'",
        table_bindings=table_bindings,
        schema_table_columns=schema_columns,
        sql="SELECT FROM WHERE ???",
    )
    assert correction.usable is False


def test_classify_stale_rejects_unqualified_column_only_declared_by_cte_inner_table():
    """外层引用 CTE 输出时，不能因为 CTE 内层基表声明过该列就判物理列缺失。"""
    schema_columns = {"dim_proj": ["id", "prod_pdt_cd", "proj_name"]}
    sql = "WITH c AS (SELECT id FROM dim_proj) SELECT proj_name FROM c"
    col = classify_stale(
        "proj_name",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_classify_stale_rejects_unqualified_column_only_declared_by_subquery_inner_table():
    """子查询内部的基表不直接暴露给外层；内层声明过同名不代表外层报错列是物理缺失。"""
    schema_columns = {"dim_proj": ["id", "prod_pdt_cd", "proj_name"]}
    sql = "SELECT proj_name FROM (SELECT id FROM dim_proj) s"
    col = classify_stale(
        "proj_name",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is False
    assert col.table_key is None


def test_classify_stale_rejects_ambiguous_same_table_name_across_schemas():
    """同名物理表跨 schema 时 t.col 无法确定归属，不得按遍历顺序任取一张表。"""
    schema_columns = {
        "s1.t": ["id", "col"],
        "s2.t": ["id", "col"],
    }
    sql = "SELECT t.col FROM s1.t JOIN s2.t ON s1.t.id = s2.t.id"
    col = classify_stale(
        "t.col",
        table_keys=set(schema_columns),
        schema_columns=schema_columns,
        sql=sql,
    )
    assert col.safe_to_drop is False
    assert col.table_key is None


@pytest.mark.asyncio
async def test_apply_sql_tool_result_passes_physical_table_name_to_runtime_alert():
    """运行时反哺应传原始物理表名（保留大小写/schema），而不是归一化后的 table_key。"""
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.services.ai.runners.chatbi.tool_result_handlers import apply_sql_tool_result
    from app.services.metadata_drift_service import MetadataDriftService

    schema_output = "dataset: pue_metrics\ntable_name: Dim_Proj\ncolumns: id, cpu_power_old"
    table_bindings = extract_schema_table_bindings(schema_output)
    schema_columns = bindings_to_table_columns(table_bindings)
    state = DataRunState()
    state.schema_completed = True
    state.table_bindings = table_bindings
    state.schema_table_columns = dict(schema_columns)

    runner = MagicMock()
    runner._is_sql_repeat_gate_block.return_value = False
    runner._is_sql_static_gate_block.return_value = False
    runner._is_time_range_gate_block.return_value = False
    runner._is_sql_sandbox_gate_block.return_value = False
    runner._is_sql_plan_gate_block.return_value = False
    runner._is_failed_sql_repeat_gate_block.return_value = False
    runner._is_schema_gate_block.return_value = False
    runner._try_parse_json_output.return_value = {}
    runner._detect_empty_result.return_value = ""
    runner._is_diagnostic_sql.return_value = False
    runner._detect_sql_error.return_value = (True, "Error: unknown column 'cpu_power_old'")
    runner._is_sql_fatal_error.return_value = False
    runner._normalize_sql_text.return_value = "select cpu_power_old from dim_proj"
    runner._is_sql_schema_preflight_error.return_value = False
    runner._is_schema_reference_sql_error.return_value = True

    with patch.object(MetadataDriftService, "record_runtime_stale_alerts", new_callable=AsyncMock) as mock_record:
        apply_sql_tool_result(
            runner,
            state,
            tool_args={"sql": "select cpu_power_old from Dim_Proj"},
            output="Error: unknown column 'cpu_power_old'",
        )
        import asyncio

        await asyncio.gather(*getattr(state, "_drift_tasks", []), return_exceptions=True)

    mock_record.assert_awaited_once()
    kwargs = mock_record.call_args.kwargs
    assert kwargs["table_name"] == "Dim_Proj"
    assert kwargs["column_names"] == ["cpu_power_old"]


@pytest.mark.asyncio
async def test_apply_sql_tool_result_without_current_sql_skips_stale_correction():
    """本次未拿到 SQL 时不得复用上一轮失败 SQL 做作用域归因，直接走 schema 重查。"""
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.services.ai.runners.chatbi.tool_result_handlers import apply_sql_tool_result
    from app.services.metadata_drift_service import MetadataDriftService

    schema_output = "dataset: pue_metrics\ntable_name: device_pue\ncolumns: id, cpu_power_old, cpu_power"
    table_bindings = extract_schema_table_bindings(schema_output)
    schema_columns = bindings_to_table_columns(table_bindings)
    state = DataRunState()
    state.schema_completed = True
    state.table_bindings = table_bindings
    state.schema_table_columns = dict(schema_columns)
    state.last_failed_sql_text = "select cpu_power_old from device_pue"

    runner = MagicMock()
    runner._is_sql_repeat_gate_block.return_value = False
    runner._is_sql_static_gate_block.return_value = False
    runner._is_time_range_gate_block.return_value = False
    runner._is_sql_sandbox_gate_block.return_value = False
    runner._is_sql_plan_gate_block.return_value = False
    runner._is_failed_sql_repeat_gate_block.return_value = False
    runner._is_schema_gate_block.return_value = False
    runner._try_parse_json_output.return_value = {}
    runner._detect_empty_result.return_value = ""
    runner._is_diagnostic_sql.return_value = False
    runner._detect_sql_error.return_value = (True, "Error: unknown column 'cpu_power_old'")
    runner._is_sql_fatal_error.return_value = False
    runner._normalize_sql_text.return_value = ""
    runner._is_sql_schema_preflight_error.return_value = False
    runner._is_schema_reference_sql_error.return_value = True

    with patch.object(MetadataDriftService, "record_runtime_stale_alert", new_callable=AsyncMock) as mock_record:
        apply_sql_tool_result(
            runner,
            state,
            tool_args={},
            output="Error: unknown column 'cpu_power_old'",
        )

    assert state.stale_correction_applied is False
    assert state.corrected_schema_output == ""
    assert state.schema_refresh_required is True
    mock_record.assert_not_awaited()


@pytest.mark.asyncio
async def test_apply_sql_tool_result_groups_runtime_alerts_per_table():
    """同一张表的多个失效列应合并成一个运行时反哺任务，只回查一次物理库。"""
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.services.ai.runners.chatbi.tool_result_handlers import apply_sql_tool_result
    from app.services.metadata_drift_service import MetadataDriftService

    schema_output = "dataset: pue_metrics\ntable_name: device_pue\ncolumns: device_id, region, cpu_power_old"
    table_bindings = extract_schema_table_bindings(schema_output)
    schema_columns = bindings_to_table_columns(table_bindings)
    state = DataRunState()
    state.schema_completed = True
    state.table_bindings = table_bindings
    state.schema_table_columns = dict(schema_columns)

    runner = MagicMock()
    runner._is_sql_repeat_gate_block.return_value = False
    runner._is_sql_static_gate_block.return_value = False
    runner._is_time_range_gate_block.return_value = False
    runner._is_sql_sandbox_gate_block.return_value = False
    runner._is_sql_plan_gate_block.return_value = False
    runner._is_failed_sql_repeat_gate_block.return_value = False
    runner._is_schema_gate_block.return_value = False
    runner._try_parse_json_output.return_value = {}
    runner._detect_empty_result.return_value = ""
    runner._is_diagnostic_sql.return_value = False
    runner._detect_sql_error.return_value = (
        True,
        "Error: unknown column 'cpu_power_old'; unknown column 'region'",
    )
    runner._is_sql_fatal_error.return_value = False
    runner._normalize_sql_text.return_value = "select cpu_power_old, region from device_pue"
    runner._is_sql_schema_preflight_error.return_value = False
    runner._is_schema_reference_sql_error.return_value = True

    with patch.object(MetadataDriftService, "record_runtime_stale_alerts", new_callable=AsyncMock) as mock_record:
        apply_sql_tool_result(
            runner,
            state,
            tool_args={"sql": "select cpu_power_old, region from device_pue"},
            output="Error: unknown column 'cpu_power_old'; unknown column 'region'",
        )
        import asyncio

        drift_tasks = getattr(state, "_drift_tasks", [])
        assert len(drift_tasks) == 1
        await asyncio.gather(*drift_tasks, return_exceptions=True)

    mock_record.assert_awaited_once()
    kwargs = mock_record.call_args.kwargs
    assert kwargs["table_name"] == "device_pue"
    assert kwargs["column_names"] == ["cpu_power_old", "region"]
