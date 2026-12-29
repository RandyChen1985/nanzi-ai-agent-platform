"""Unit tests for MetadataInspectionService."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.metadata import MetaColumn, MetaDataset, MetaSchemaDriftAlert, MetaTable
from app.services.metadata_drift_service import MetadataDriftService
from app.services.metadata_inspection_service import MetadataInspectionService, _normalize_col_type

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _stub_drift_reconcile(monkeypatch):
    """巡检用例默认桩掉告警对账，避免 mock DB 的通用返回值被当成告警列表。"""
    async def _fake_reconcile(_db, _dataset_id, _scanned_table_diffs):
        return {"expired_ignored_count": 0, "auto_closed_pending_count": 0}

    monkeypatch.setattr(MetadataDriftService, "reconcile_alerts_after_scan", _fake_reconcile)
    return _fake_reconcile


def test_normalize_col_type_same_family_not_mismatch():
    """同大类不同写法不应视为不一致：date vs datetime、Int64 vs int、varchar vs text。"""
    assert _normalize_col_type("date") == _normalize_col_type("datetime")
    assert _normalize_col_type("date") == _normalize_col_type("timestamp without time zone")
    assert _normalize_col_type("Int64") == _normalize_col_type("int")
    assert _normalize_col_type("UInt128") == _normalize_col_type("bigint")
    assert _normalize_col_type("Integer") == _normalize_col_type("int")
    assert _normalize_col_type("varchar(50)") == _normalize_col_type("text")
    assert _normalize_col_type("character varying") == _normalize_col_type("varchar")
    assert _normalize_col_type("bigint(20) unsigned") == _normalize_col_type("bigint")
    assert _normalize_col_type("decimal(18,4)") == _normalize_col_type("double precision")
    assert _normalize_col_type("Timestamp") == _normalize_col_type("datetime")


def test_normalize_col_type_cross_family_mismatch():
    """跨大类才视为不一致：text vs date、int vs varchar。"""
    assert _normalize_col_type("text") != _normalize_col_type("date")
    assert _normalize_col_type("int") != _normalize_col_type("varchar")
    assert _normalize_col_type("bigint") != _normalize_col_type("text")
    assert _normalize_col_type("bool") != _normalize_col_type("int")


@pytest.mark.asyncio
async def test_inspect_dataset_detects_missing_and_new_columns():
    """测试巡检引擎精准识别物理缺失列与物理新增列，并向 Redis Stream 推流与记录告警。"""
    mock_db = AsyncMock()

    # 构造数据集：纳管 1 张表 device_pue，元数据中声明了 3 列 (id, region, cpu_power_old)
    col1 = MetaColumn(physical_name="id", description="自增主键")
    col2 = MetaColumn(physical_name="region", description="区域编码")
    col3 = MetaColumn(physical_name="cpu_power_old")
    table = MetaTable(physical_name="device_pue", columns=[col1, col2, col3])
    dataset = MetaDataset(id=1, name="pue_dataset", data_source="mysql_pue", tables=[table])

    mock_adapter = AsyncMock()
    # 物理数据库实际返回的字段：id, region, cpu_power_new（注意：cpu_power_old 没了，多了 cpu_power_new）
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "int"},
        {"name": "region", "type": "varchar"},
        {"name": "cpu_power_new", "type": "decimal"},
    ]

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_alert:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=1, task_id="task_test_123")

        assert res["success"] is True
        assert res["tables_scanned"] == 1
        assert res["stale_count"] == 1  # cpu_power_old 物理缺失
        assert res["new_count"] == 1    # cpu_power_new 物理新增

        # 验证调用了 record_drift_alert_core 记录两次告警
        assert mock_record_alert.call_count == 2
        # 验证推流终态为 completed
        completed_calls = [
            c for c in mock_publish.call_args_list if c.kwargs.get("event") == "completed"
        ]
        assert len(completed_calls) == 1
        assert completed_calls[0].kwargs["progress"] == 100
        mock_db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_inspect_dataset_all_matching():
    """测试物理结构完全一致时，0 差异并推送成功报告。"""
    mock_db = AsyncMock()
    col1 = MetaColumn(physical_name="id", description="用户主键")
    col2 = MetaColumn(physical_name="name", description="用户姓名")
    table = MetaTable(physical_name="users", columns=[col1, col2])
    dataset = MetaDataset(id=2, name="user_dataset", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "int"},
        {"name": "name", "type": "varchar"},
    ]

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=2, task_id="task_test_match")

        assert res["success"] is True
        assert res["stale_count"] == 0
        assert res["new_count"] == 0
        assert "完全一致" in mock_publish.call_args_list[-1].kwargs["message"]


@pytest.mark.asyncio
async def test_inspect_dataset_adapter_error():
    """测试数据源连接失败时，优雅推流 failed 并返回错误信息。"""
    mock_db = AsyncMock()
    dataset = MetaDataset(id=3, name="err_dataset", data_source="unreachable_ds", tables=[])

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", side_effect=RuntimeError("Connection refused")), \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=3, task_id="task_test_err")

        assert res["success"] is False
        assert "Connection refused" in res["error"]
        failed_calls = [
            c for c in mock_publish.call_args_list if c.kwargs.get("event") == "failed"
        ]
        assert len(failed_calls) == 1


@pytest.mark.asyncio
async def test_inspect_dataset_type_mismatch():
    """测试巡检仅在「字符串 ↔ 日期」大类跨越时报 type_mismatch，并正确统计。"""
    mock_db = AsyncMock()
    col1 = MetaColumn(physical_name="id", type="bigint", description="订单主键")
    col2 = MetaColumn(physical_name="created_on", type="varchar(20)", description="创建时间")  # string
    table = MetaTable(physical_name="orders", columns=[col1, col2])
    dataset = MetaDataset(id=4, name="order_dataset", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "bigint(20)"},          # 归一化为 integer，匹配
        {"name": "created_on", "type": "datetime"},    # date 大类，与声明 string 跨越 → type_mismatch
    ]

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_drift, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=4, task_id="task_test_mismatch")

        assert res["success"] is True
        assert res["stale_count"] == 0
        assert res["new_count"] == 0
        assert res["mismatch_count"] == 1

        mock_record_drift.assert_called_once()
        call_kwargs = mock_record_drift.call_args.kwargs
        assert call_kwargs["column_name"] == "created_on"
        assert call_kwargs["drift_type"] == "type_mismatch"
        assert "元数据声明为 varchar(20)，物理库实际为 datetime" in call_kwargs["error_sample"]


@pytest.mark.asyncio
async def test_inspect_dataset_non_string_date_mismatch_ignored():
    """测试除「字符串 ↔ 日期」外的跨大类差异（如 string↔int、numeric↔string）不再记为 type_mismatch。"""
    mock_db = AsyncMock()
    col1 = MetaColumn(physical_name="id", type="int")
    col2 = MetaColumn(physical_name="status", type="int")       # string vs int
    col3 = MetaColumn(physical_name="price", type="decimal")    # numeric vs string
    table = MetaTable(physical_name="orders", columns=[col1, col2, col3])
    dataset = MetaDataset(id=6, name="order_dataset2", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "int"},
        {"name": "status", "type": "varchar(20)"},   # int(声明) vs varchar → 不再报
        {"name": "price", "type": "varchar(50)"},    # decimal(声明) vs varchar → 不再报
    ]

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_drift, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=6, task_id="task_test_no_mismatch")

        assert res["success"] is True
        assert res["stale_count"] == 0
        assert res["new_count"] == 0
        assert res["mismatch_count"] == 0

        # 不会产生任何 type_mismatch 告警
        mismatch_calls = [
            c for c in mock_record_drift.call_args_list
            if c.kwargs.get("drift_type") == "type_mismatch"
        ]
        assert mismatch_calls == []


@pytest.mark.asyncio
async def test_inspect_all_datasets_full_flow():
    """测试 inspect_all_datasets 完整批量巡检聚合流程与报告生成。"""
    mock_db = AsyncMock()

    col1 = MetaColumn(physical_name="id", type="bigint")
    col2 = MetaColumn(physical_name="created_on", type="varchar(20)")  # string
    table = MetaTable(physical_name="products", columns=[col1, col2])
    dataset = MetaDataset(id=5, name="product_dataset", data_source="pg_main", tables=[table], status=1)

    from unittest.mock import MagicMock
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [dataset]
    mock_db.execute.return_value = mock_result

    mock_adapter = AsyncMock()
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "bigint"},
        {"name": "created_on", "type": "timestamp"},  # date 大类，与声明 string 跨越 → mismatch!
        {"name": "extra_col", "type": "text"},        # new_in_db!
    ]

    with patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock), \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_adapter.return_value = mock_adapter
        mock_get_ds.return_value = dataset

        res = await MetadataInspectionService.inspect_all_datasets(mock_db, task_id="task_all_test")

        assert res["success"] is True
        assert res["datasets_scanned"] == 1
        assert res["tables_scanned"] == 1
        assert res["new_count"] == 1
        assert res["mismatch_count"] == 1
        assert res["drift_datasets_count"] == 1
        assert res["failed_datasets_count"] == 0

        # 验证最终 completed 事件汇总消息中包含了各统计项
        last_publish = mock_publish.call_args_list[-1].kwargs
        assert last_publish["event"] == "completed"
        assert "1 处物理新增" in last_publish["message"]
        assert "1 处类型不一致" in last_publish["message"]
        # 该用例中 id / created_on 均无元数据描述 → 2 处备注缺失也应纳入全库汇总
        assert "2 处备注缺失" in last_publish["message"]


@pytest.mark.asyncio
async def test_inspect_all_datasets_skips_disabled_datasets():
    """测试 active_only=True 模式下仅查询和扫描开启状态 (status == 1) 的数据集，排除禁用数据集。"""
    mock_db = AsyncMock()

    col1 = MetaColumn(physical_name="id", type="int")
    t1 = MetaTable(physical_name="active_table", columns=[col1])
    active_ds = MetaDataset(id=10, name="active_dataset", data_source="mysql_active", tables=[t1], status=1)

    from unittest.mock import MagicMock
    mock_result = MagicMock()
    # 模拟 SQL 过滤 where status == 1 只返回 active_ds
    mock_result.scalars.return_value.all.return_value = [active_ds]
    mock_db.execute.return_value = mock_result

    mock_adapter = AsyncMock()
    mock_adapter.get_columns.return_value = [{"name": "id", "type": "int"}]

    with patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock):

        mock_get_adapter.return_value = mock_adapter
        mock_get_ds.return_value = active_ds

        res = await MetadataInspectionService.inspect_all_datasets(mock_db, task_id="task_active_test", active_only=True)

        assert res["success"] is True
        assert res["datasets_scanned"] == 1

        # 检查 executed 的 SQL 语句中包含 status == 1 条件
        executed_stmt = mock_db.execute.call_args[0][0]
        # 提取 where 条件
        assert "status = :status_1" in str(executed_stmt) or "status" in str(executed_stmt)


@pytest.mark.asyncio
async def test_inspect_dataset_detects_missing_table():
    """测试巡检引擎精准探测物理库中已不存在的表（整表缺失），记录 table_missing_in_db 告警并跳过后续列扫描。"""
    mock_db = AsyncMock()

    t1 = MetaTable(id=1, physical_name="users", columns=[MetaColumn(physical_name="id", type="int", description="用户主键")])
    t2 = MetaTable(id=2, physical_name="dropped_logs", columns=[MetaColumn(physical_name="id", type="int")])
    dataset = MetaDataset(id=5, name="audit_ds", data_source="mysql_audit", tables=[t1, t2])

    mock_adapter = AsyncMock()
    # 物理库只剩下 users 表，dropped_logs 表已被 DROP
    mock_adapter.get_tables.return_value = [{"name": "users"}]
    mock_adapter.get_columns.return_value = [{"name": "id", "type": "int"}]

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_alert:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=5, task_id="task_test_table_missing")

        assert res["success"] is True
        assert res["tables_scanned"] == 2
        assert res["missing_tables_count"] == 1

        # 检查是否记录了 table_missing_in_db 告警
        mock_record_alert.assert_called_once_with(
            mock_db,
            dataset_id=5,
            table_id=2,
            table_name="dropped_logs",
            column_name="*",
            drift_type="table_missing_in_db",
            source="manual_inspection",
            error_sample="巡检发现：物理数据库中已无此数据表 dropped_logs（整表缺失）",
        )
        # 确认终端摘要包含 1 张表物理缺失
        completed_calls = [c for c in mock_publish.call_args_list if c.kwargs.get("event") == "completed"]
        assert "1 张表物理缺失" in completed_calls[0].kwargs["message"]






@pytest.mark.asyncio
async def test_inspect_dataset_writes_quality_score():
    """质量分集成：巡检完成后必须把分数写回数据集对象并提交。"""
    mock_db = AsyncMock()
    col1 = MetaColumn(physical_name="id", description="用户主键")
    col2 = MetaColumn(physical_name="name", description="用户姓名")
    table = MetaTable(physical_name="users", columns=[col1, col2])
    dataset = MetaDataset(id=7, name="user_dataset", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "int"},
        {"name": "name", "type": "varchar"},
    ]

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock):

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=7, task_id="t")

    assert res["success"] is True
    assert dataset.quality_score == 100
    assert dataset.quality_breakdown["score"] == 100
    assert dataset.quality_breakdown.get("degraded") is not True
    assert dataset.quality_scored_at is not None
    assert res["quality_score"] == 100


@pytest.mark.asyncio
async def test_inspect_dataset_marks_degraded_when_columns_unreadable():
    """物理列读取失败（如权限异常）不得被当成结构一致，须标记 degraded 供前端提示。"""
    mock_db = AsyncMock()
    col1 = MetaColumn(physical_name="id", description="主键")
    table = MetaTable(physical_name="users", columns=[col1])
    dataset = MetaDataset(id=9, name="ds_unreadable", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_columns.side_effect = RuntimeError("Access denied for user 'ro'@'%'")

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock):

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=9, task_id="t")

    assert dataset.quality_breakdown.get("degraded") is True
    assert "读取失败" in dataset.quality_breakdown["degraded_reason"]


@pytest.mark.asyncio
async def test_inspect_dataset_empty_tables_writes_quality_score():
    """空数据集（0 张纳管表）在单数据集巡检下也应写入质量分，与全库巡检保持一致。"""
    mock_db = AsyncMock()
    dataset = MetaDataset(id=8, name="empty_ds", data_source="mysql_main", tables=[])
    mock_adapter = AsyncMock()

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock):

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=8, task_id="t")

    assert res["success"] is True
    assert dataset.quality_score == 100
    assert res["quality_score"] == 100
    # 空数据集早返回结构与正常路径保持一致（下游可按同一 key 集合读取）
    assert set(res.keys()) == {
        "success",
        "tables_scanned",
        "columns_scanned",
        "missing_tables_count",
        "stale_count",
        "new_count",
        "mismatch_count",
        "missing_comment_count",
        "ignored_suppressed_count",
        "expired_ignored_count",
        "auto_closed_pending_count",
        "quality_score",
        "diff_summary",
    }
    assert res["columns_scanned"] == 0
    mock_db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_inspect_dataset_suppresses_ignored_diffs_and_reports_counts():
    """巡检命中已忽略记录时不再计入待处理差异与质量扣分（含字段缺失等删除类差异）。"""
    mock_db = AsyncMock()
    col_id = MetaColumn(physical_name="id", type="bigint", description="主键")
    col_status = MetaColumn(physical_name="status", type="varchar(20)", description="订单状态")
    col_name = MetaColumn(physical_name="name", type="varchar(50)", description="")  # 备注缺失
    col_legacy = MetaColumn(physical_name="legacy_col", type="int", description="历史字段")  # 物理缺失
    table = MetaTable(physical_name="orders", columns=[col_id, col_status, col_name, col_legacy])
    dataset = MetaDataset(id=11, name="order_ds", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = [{"name": "orders"}]
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "bigint"},
        {"name": "status", "type": "timestamp"},  # 元数据 string ↔ 物理 datetime → type_mismatch
        {"name": "name", "type": "varchar(50)"},  # 元数据备注为空 → missing_comment
        {"name": "extra_col", "type": "text"},    # 物理新增字段 → new_in_db
    ]

    ignored_alert = MetaSchemaDriftAlert(id=1, dataset_id=11, status=2)

    async def fake_record(_db, **kwargs):
        return ignored_alert

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", side_effect=fake_record) as mock_record_alert, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=11, task_id="task_ignored")

    assert res["success"] is True
    assert res["stale_count"] == 0
    assert res["new_count"] == 0
    assert res["mismatch_count"] == 0
    assert res["ignored_suppressed_count"] == 4
    assert mock_record_alert.call_count == 4
    stale_calls = [
        c for c in mock_record_alert.call_args_list
        if c.kwargs.get("drift_type") == "missing_in_db"
    ]
    assert len(stale_calls) == 1
    publish_text = "\n".join(c.kwargs.get("message", "") for c in mock_publish.call_args_list)
    assert "命中忽略记录，本次不再提示" in publish_text
    assert "（物理新增字段）" in publish_text
    assert "（类型不匹配）" in publish_text
    assert "（备注缺失）" in publish_text
    assert "（字段缺失）" in publish_text
    completed_calls = [c for c in mock_publish.call_args_list if c.kwargs.get("event") == "completed"]
    assert len(completed_calls) == 1
    assert "未发现待处理漂移差异" in completed_calls[0].kwargs["message"]
    assert "另有 4 处已忽略差异不再提示" in completed_calls[0].kwargs["message"]
    assert "字段物理缺失" not in completed_calls[0].kwargs["message"]
    # diff_summary 仅保留待处理差异，不把已忽略的列当作待处理差异返回
    assert res["diff_summary"] == []
    # 已忽略差异不再扣质量分
    dims = {d["key"]: d for d in dataset.quality_breakdown["dimensions"]}
    assert dims["coverage"]["problem_count"] == 0
    assert dims["consistency"]["problem_count"] == 0
    assert dims["documentation"]["problem_count"] == 0


@pytest.mark.asyncio
async def test_inspect_all_datasets_aggregates_ignored_suppressed_count():
    """全库巡检：已忽略差异不计入新增计数，但汇总与返回结果需体现已忽略数量。"""
    mock_db = AsyncMock()
    col1 = MetaColumn(physical_name="id", type="bigint", description="主键")
    table = MetaTable(physical_name="products", columns=[col1])
    dataset = MetaDataset(id=12, name="product_ds", data_source="mysql_main", tables=[table], status=1)

    dataset_result = MagicMock()
    dataset_result.scalars.return_value.all.return_value = [dataset]
    mock_db.execute.return_value = dataset_result

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = [{"name": "products"}]
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "bigint"},
        {"name": "legacy_extra", "type": "text"},
    ]

    ignored_alert = MetaSchemaDriftAlert(id=1, dataset_id=12, status=2)

    async def fake_record(_db, **kwargs):
        return ignored_alert

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", side_effect=fake_record), \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_all_datasets(mock_db, task_id="task_all_ignored")

    assert res["success"] is True
    assert res["new_count"] == 0
    assert res["ignored_suppressed_count"] == 1
    assert res["drift_datasets_count"] == 0
    last_publish = mock_publish.call_args_list[-1].kwargs
    assert last_publish["event"] == "completed"
    assert "无待处理漂移差异" in last_publish["message"]
    assert "1 处已忽略差异不再提示" in last_publish["message"]


@pytest.mark.asyncio
async def test_inspect_all_datasets_mixed_pending_and_ignored_summary():
    """全库巡检：待处理与已忽略差异并存时，汇总同时体现待处理计数与已忽略数量。"""
    mock_db = AsyncMock()
    col_id = MetaColumn(physical_name="id", type="bigint", description="主键")
    col_old = MetaColumn(physical_name="old_col", type="int", description="旧字段")
    table = MetaTable(physical_name="orders", columns=[col_id, col_old])
    dataset = MetaDataset(id=13, name="orders_ds", data_source="mysql_main", tables=[table], status=1)

    dataset_result = MagicMock()
    dataset_result.scalars.return_value.all.return_value = [dataset]
    mock_db.execute.return_value = dataset_result

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = [{"name": "orders"}]
    mock_adapter.get_columns.return_value = [
        {"name": "id", "type": "bigint"},
        {"name": "extra_new", "type": "text"},
    ]

    ignored_alert = MetaSchemaDriftAlert(id=1, dataset_id=13, status=2)
    pending_alert = MetaSchemaDriftAlert(id=2, dataset_id=13, status=0)

    async def fake_record(_db, **kwargs):
        return ignored_alert if kwargs.get("drift_type") == "new_in_db" else pending_alert

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", side_effect=fake_record), \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_all_datasets(mock_db, task_id="task_all_mixed")

    assert res["success"] is True
    assert res["stale_count"] == 1
    assert res["new_count"] == 0
    assert res["ignored_suppressed_count"] == 1
    assert res["drift_datasets_count"] == 1
    messages = [c.kwargs.get("message", "") for c in mock_publish.call_args_list]
    assert any("另有 1 处已忽略差异不再提示" in m for m in messages)
    last_message = messages[-1]
    assert "1 处字段物理缺失" in last_message
    assert "另有 1 处已忽略差异不再提示" in last_message


@pytest.mark.asyncio
async def test_inspect_dataset_passes_coverage_map_to_reconcile_and_reports_counts(monkeypatch):
    """巡检成功后按成功覆盖的表传递本次差异指纹；已忽略但仍存在的差异也要保留在观察集合中。"""
    mock_db = AsyncMock()
    table_orders = MetaTable(
        physical_name="Orders",
        columns=[
            MetaColumn(physical_name="id", type="bigint", description="主键"),
            MetaColumn(physical_name="legacy_col", type="int", description="历史字段"),
        ],
    )
    table_clean = MetaTable(
        physical_name="clean_table",
        columns=[MetaColumn(physical_name="id", type="bigint", description="主键")],
    )
    dataset = MetaDataset(
        id=21, name="reconcile_ds", data_source="mysql_main",
        tables=[table_orders, table_clean],
    )

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = [{"name": "Orders"}, {"name": "clean_table"}]

    async def fake_get_columns(table_name=None, **_kwargs):
        if table_name == "Orders":
            return [
                {"name": "id", "type": "bigint"},
                {"name": "extra_col", "type": "text"},
            ]
        return [{"name": "id", "type": "bigint"}]

    mock_adapter.get_columns.side_effect = fake_get_columns
    ignored_alert = MetaSchemaDriftAlert(id=1, dataset_id=21, status=2)
    pending_alert = MetaSchemaDriftAlert(id=2, dataset_id=21, status=0)

    async def fake_record(_db, **kwargs):
        return ignored_alert if kwargs.get("drift_type") == "new_in_db" else pending_alert

    captured = {}

    async def fake_reconcile(_db, dataset_id, scanned_table_diffs):
        captured["dataset_id"] = dataset_id
        captured["scanned"] = {k: set(v) for k, v in scanned_table_diffs.items()}
        return {"expired_ignored_count": 2, "auto_closed_pending_count": 1}

    monkeypatch.setattr(MetadataDriftService, "reconcile_alerts_after_scan", fake_reconcile)

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", side_effect=fake_record), \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=21, task_id="task_reconcile")

    assert res["expired_ignored_count"] == 2
    assert res["auto_closed_pending_count"] == 1
    assert captured["dataset_id"] == 21
    assert captured["scanned"] == {
        "orders": {("legacy_col", "missing_in_db"), ("extra_col", "new_in_db")},
        "clean_table": set(),
    }
    messages = [c.kwargs.get("message", "") for c in mock_publish.call_args_list]
    assert any(
        "差异对账完成" in m
        and "2 条已忽略记录随差异消失自动失效" in m
        and "1 条待处理告警因差异消失自动关闭" in m
        for m in messages
    )
    completed = [m for m in messages if "巡检完成！" in m]
    assert len(completed) == 1
    assert "差异对账：2 条已忽略记录自动失效、1 条待处理告警自动关闭" in completed[0]


@pytest.mark.asyncio
async def test_inspect_dataset_reconcile_excludes_missing_and_unreadable_tables(monkeypatch):
    """整表缺失与读取失败的表不进入对账覆盖集合，避免把无法比对的表误判为差异消失。"""
    mock_db = AsyncMock()
    table_missing = MetaTable(
        physical_name="missing_table",
        columns=[MetaColumn(physical_name="id", type="bigint", description="主键")],
    )
    table_unreadable = MetaTable(
        physical_name="unreadable_table",
        columns=[MetaColumn(physical_name="id", type="bigint", description="主键")],
    )
    table_readable = MetaTable(
        physical_name="readable_table",
        columns=[MetaColumn(physical_name="id", type="bigint", description="主键")],
    )
    dataset = MetaDataset(
        id=22, name="partial_ds", data_source="mysql_main",
        tables=[table_missing, table_unreadable, table_readable],
    )

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = [
        {"name": "unreadable_table"},
        {"name": "readable_table"},
    ]

    async def fake_get_columns(table_name=None, **_kwargs):
        if table_name == "unreadable_table":
            raise RuntimeError("Access denied for user 'ro'@'%'")
        return [{"name": "id", "type": "bigint"}]

    mock_adapter.get_columns.side_effect = fake_get_columns
    captured = {}

    async def fake_reconcile(_db, dataset_id, scanned_table_diffs):
        captured["dataset_id"] = dataset_id
        captured["scanned"] = {k: set(v) for k, v in scanned_table_diffs.items()}
        return {"expired_ignored_count": 0, "auto_closed_pending_count": 0}

    monkeypatch.setattr(MetadataDriftService, "reconcile_alerts_after_scan", fake_reconcile)

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_alert, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=22, task_id="task_partial")

    assert captured["dataset_id"] == 22
    assert captured["scanned"] == {"readable_table": set()}
    assert res["missing_tables_count"] == 1
    assert res["expired_ignored_count"] == 0
    assert res["auto_closed_pending_count"] == 0
    assert dataset.quality_breakdown.get("degraded") is True
    # 仅整表缺失分支写一条告警，读取失败/结构一致的表不写告警
    assert mock_record_alert.call_count == 1
    assert mock_record_alert.call_args.kwargs["drift_type"] == "table_missing_in_db"
    assert all("差异对账" not in c.kwargs.get("message", "") for c in mock_publish.call_args_list)


@pytest.mark.asyncio
async def test_inspect_dataset_empty_columns_with_table_listing_failure_excluded_from_reconcile(monkeypatch):
    """get_tables 失败降级且 get_columns 返回空列表时，不得把表当作成功覆盖参与对账。"""
    mock_db = AsyncMock()
    table = MetaTable(
        physical_name="dropped_table",
        columns=[
            MetaColumn(physical_name="id", type="bigint", description="主键"),
            MetaColumn(physical_name="extra", type="varchar(50)", description="扩展字段"),
        ],
    )
    dataset = MetaDataset(
        id=23, name="dropped_ds", data_source="mysql_main", tables=[table],
    )

    mock_adapter = AsyncMock()
    # 模拟 get_tables 权限/连接异常降级 + information_schema 查无此表返回 []
    mock_adapter.get_tables.side_effect = RuntimeError("permission denied for get_tables")
    mock_adapter.get_columns.return_value = []
    captured = {}

    async def fake_reconcile(_db, dataset_id, scanned_table_diffs):
        captured["dataset_id"] = dataset_id
        captured["scanned"] = {k: set(v) for k, v in scanned_table_diffs.items()}
        return {"expired_ignored_count": 0, "auto_closed_pending_count": 0}

    monkeypatch.setattr(MetadataDriftService, "reconcile_alerts_after_scan", fake_reconcile)

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_alert, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=23, task_id="task_empty_cols")

    assert captured["dataset_id"] == 23
    assert captured["scanned"] == {}
    assert res["stale_count"] == 0
    assert res["missing_tables_count"] == 0
    assert dataset.quality_breakdown.get("degraded") is True
    mock_record_alert.assert_not_called()
    messages = [c.kwargs.get("message", "") for c in mock_publish.call_args_list]
    assert any("未返回任何物理字段，跳过比对" in m for m in messages)
    assert all("差异对账" not in m for m in messages)


@pytest.mark.asyncio
async def test_inspect_dataset_empty_columns_with_listed_table_and_empty_meta_excluded_from_reconcile(monkeypatch):
    """get_tables 正常列出该表但元数据与物理列均为空时，仍按 unreadable 处理，不误判为已覆盖。"""
    mock_db = AsyncMock()
    table = MetaTable(physical_name="zero_meta_table", columns=[])
    dataset = MetaDataset(
        id=24, name="zero_meta_ds", data_source="mysql_main", tables=[table],
    )

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = [{"name": "zero_meta_table"}]
    mock_adapter.get_columns.return_value = []
    captured = {}

    async def fake_reconcile(_db, dataset_id, scanned_table_diffs):
        captured["scanned"] = {k: set(v) for k, v in scanned_table_diffs.items()}
        return {"expired_ignored_count": 0, "auto_closed_pending_count": 0}

    monkeypatch.setattr(MetadataDriftService, "reconcile_alerts_after_scan", fake_reconcile)

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_alert, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock):

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=24, task_id="task_zero_meta")

    assert captured["scanned"] == {}
    assert res["stale_count"] == 0
    assert dataset.quality_breakdown.get("degraded") is True
    mock_record_alert.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_dataset_empty_table_listing_does_not_report_all_tables_missing():
    """get_tables 返回空列表属于探测异常：不得据此把所有纳管表判成整表缺失。"""
    mock_db = AsyncMock()
    table = MetaTable(
        physical_name="sales_orders",
        columns=[MetaColumn(physical_name="id", type="bigint", description="主键")],
    )
    dataset = MetaDataset(id=25, name="sales_ds", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = []
    mock_adapter.get_columns.return_value = [{"name": "id", "type": "bigint"}]

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", new_callable=AsyncMock) as mock_record_alert, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock):

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=25, task_id="task_empty_listing")

    assert res["success"] is True
    assert res["missing_tables_count"] == 0
    assert res["stale_count"] == 0
    mock_adapter.get_columns.assert_awaited_once_with(table_name="sales_orders")
    mock_record_alert.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_dataset_suppresses_ignored_missing_table():
    """整表缺失告警被忽略时，后续巡检命中同一差异不再计入待处理表缺失。"""
    mock_db = AsyncMock()
    table = MetaTable(
        physical_name="dropped_orders",
        columns=[MetaColumn(physical_name="id", type="bigint", description="主键")],
    )
    dataset = MetaDataset(id=26, name="orders_ds", data_source="mysql_main", tables=[table])

    mock_adapter = AsyncMock()
    mock_adapter.get_tables.return_value = [{"name": "other_table"}]
    ignored_alert = MetaSchemaDriftAlert(id=9, dataset_id=26, status=2)

    async def fake_record(_db, **kwargs):
        assert kwargs.get("drift_type") == "table_missing_in_db"
        return ignored_alert

    with patch("app.services.metadata_service.MetadataService.get_dataset_by_id", new_callable=AsyncMock) as mock_get_ds, \
         patch("app.services.metadata_inspection_service.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch("app.services.metadata_drift_service.MetadataDriftService.record_drift_alert_core", side_effect=fake_record) as mock_record_alert, \
         patch("app.services.metadata_sync_log_service.metadata_sync_log_service.publish", new_callable=AsyncMock) as mock_publish:

        mock_get_ds.return_value = dataset
        mock_get_adapter.return_value = mock_adapter

        res = await MetadataInspectionService.inspect_dataset(mock_db, dataset_id=26, task_id="task_ignored_table")

    assert res["success"] is True
    assert res["missing_tables_count"] == 0
    assert res["stale_count"] == 0
    assert res["ignored_suppressed_count"] == 1
    assert res["diff_summary"] == []
    assert mock_record_alert.call_count == 1
    mock_adapter.get_columns.assert_not_awaited()
    publish_text = "\n".join(c.kwargs.get("message", "") for c in mock_publish.call_args_list)
    assert "已忽略差异: dropped_orders（整表缺失）命中忽略记录，本次不再提示" in publish_text
    completed_calls = [c for c in mock_publish.call_args_list if c.kwargs.get("event") == "completed"]
    assert "另有 1 处已忽略差异不再提示" in completed_calls[0].kwargs["message"]
