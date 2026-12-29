"""运行时反哺字段缺失告警的物理库核验与列名归一化单测。"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.metadata import MetaDataset
from app.services.metadata_drift_service import MetadataDriftService

pytestmark = pytest.mark.no_infrastructure


class _FakeSession:
    """最小的 AsyncSession 替身：只实现 async with / execute / commit。"""

    def __init__(self, execute_result=None):
        self.execute = AsyncMock(return_value=execute_result)
        self.commit = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def _dataset_result(dataset):
    result = MagicMock()
    result.scalars.return_value.first.return_value = dataset
    return result


def _patch_session(session):
    factory = MagicMock()
    factory.return_value = session
    return patch("app.core.orm.AsyncSessionLocal", factory)


def _adapter_with_columns(columns):
    adapter = AsyncMock()
    adapter.get_columns = AsyncMock(return_value=columns)
    return adapter


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_skips_when_physical_column_exists():
    """物理库仍存在该列时，运行时反哺不得落字段缺失告警（避免误报）。"""
    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    ))
    adapter = _adapter_with_columns([{"name": "PROD_PDT_CD", "type": "varchar"}])

    with _patch_session(session), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter

        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_name="dim_proj.prod_pdt_cd",
            error_sample="(1054, \"Unknown column 'dim_proj.prod_pdt_cd' in 'where clause'\")",
        )

    mock_record.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_skips_when_physical_columns_unavailable():
    """物理列读取失败/为空时无法确认字段缺失，宁可不报也不误报。"""
    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    ))
    adapter = _adapter_with_columns([])

    with _patch_session(session), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter

        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_name="dim_proj.prod_pdt_cd",
            error_sample="unknown column",
        )

    mock_record.assert_not_called()


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_skips_when_adapter_query_raises():
    """物理库查询抛异常时不得退化成无条件落告警。"""
    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    ))
    adapter = AsyncMock()
    adapter.get_columns = AsyncMock(side_effect=RuntimeError("connection refused"))

    with _patch_session(session), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter

        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_name="dim_proj.prod_pdt_cd",
            error_sample="unknown column",
        )

    mock_record.assert_not_called()


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_records_bare_column_when_confirmed_missing():
    """物理库确认该列确实不存在时才落告警，且列名归一化为裸列名。"""
    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    ))
    adapter = _adapter_with_columns([{"name": "id", "type": "bigint"}])

    with _patch_session(session), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter
        mock_record.return_value = MagicMock()

        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_name="dim_proj.prod_pdt_cd",
            error_sample="Unknown column 'dim_proj.prod_pdt_cd'",
        )

    mock_record.assert_awaited_once()
    kwargs = mock_record.call_args.kwargs
    assert kwargs["dataset_id"] == 7
    assert kwargs["table_name"] == "dim_proj"
    assert kwargs["column_name"] == "prod_pdt_cd"
    assert kwargs["drift_type"] == "missing_in_db"
    assert kwargs["source"] == "runtime"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_skips_when_dataset_has_no_data_source():
    """无法解析/无数据源时不能回查物理库，不记录告警。"""
    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="")
    ))

    with _patch_session(session), \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_name="prod_pdt_cd",
            error_sample="unknown column",
        )

    mock_record.assert_not_called()


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_skips_when_table_maps_to_multiple_datasets():
    """按表名反查数据集出现多个候选时不得任取一个，直接跳过避免错挂告警。"""
    result = MagicMock()
    result.scalars.return_value.all.return_value = [11, 12]
    session = _FakeSession(result)
    adapter = _adapter_with_columns([{"name": "id", "type": "bigint"}])

    with _patch_session(session), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter

        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="",
            table_name="dim_proj",
            column_name="prod_pdt_cd",
            error_sample="unknown column",
        )

    mock_record.assert_not_called()
    mock_get_adapter.assert_not_awaited()
    assert session.execute.await_count == 1


def test_bare_column_name_handles_qualified_and_quoted_names():
    """列名归一化：去掉表限定与引号，但引号内整体含点的列名不能被误截断。"""
    from app.services.metadata_drift_service import bare_column_name

    assert bare_column_name("dim_proj.prod_pdt_cd") == "prod_pdt_cd"
    assert bare_column_name("a.name") == "name"
    assert bare_column_name('"t"."col"') == "col"
    assert bare_column_name("[a].[name]") == "name"
    assert bare_column_name("`a.b`") == "a.b"
    assert bare_column_name('"a.b"') == "a.b"
    assert bare_column_name("prod_pdt_cd") == "prod_pdt_cd"


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_skips_when_physical_lookup_times_out(monkeypatch):
    """物理库回查超时不得阻塞后台任务或误落告警。"""
    import asyncio

    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    ))

    async def slow_get_columns(*args, **kwargs):
        await asyncio.sleep(1)
        return [{"name": "id"}]

    adapter = AsyncMock()
    adapter.get_columns = AsyncMock(side_effect=slow_get_columns)
    monkeypatch.setattr(
        "app.services.metadata_drift_service.RUNTIME_PHYSICAL_CHECK_TIMEOUT_SECONDS", 0.01
    )

    with _patch_session(session), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter

        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_name="dim_proj.prod_pdt_cd",
            error_sample="unknown column",
        )

    mock_record.assert_not_called()


@pytest.mark.asyncio
async def test_record_runtime_stale_alerts_queries_physical_once_for_multiple_columns():
    """同一表的多个候选列合并为一次物理库查询与一次会话写入。"""
    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    ))
    adapter = _adapter_with_columns([{"name": "id", "type": "bigint"}])

    with _patch_session(session), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter

        await MetadataDriftService.record_runtime_stale_alerts(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_names=["dim_proj.prod_pdt_cd", "other_col", "PROD_PDT_CD"],
            error_sample="unknown column",
        )

    adapter.get_columns.assert_awaited_once_with(table_name="dim_proj")
    recorded_columns = [c.kwargs["column_name"] for c in mock_record.call_args_list]
    assert recorded_columns == ["prod_pdt_cd", "other_col"]
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_resolve_runtime_dataset_by_dataset_id_stops_after_first_hit():
    """优先按 dataset_id 解析，命中后不再查 name/table，避免多查与歧义。"""
    mock_db = AsyncMock()
    result = MagicMock()
    dataset = MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    result.scalars.return_value.first.return_value = dataset
    mock_db.execute.return_value = result

    found = await MetadataDriftService._resolve_runtime_dataset(
        mock_db, dataset_id=7, dataset_name="tb_ds", table_name="dim_proj"
    )

    assert found is dataset
    assert mock_db.execute.await_count == 1


@pytest.mark.asyncio
async def test_resolve_runtime_dataset_by_table_name_single_candidate():
    """dataset_name 缺失时按表名反查唯一数据集，并取该数据集的 data_source。"""
    mock_db = AsyncMock()
    table_res = MagicMock()
    table_res.scalars.return_value.all.return_value = [11]
    ds_res = MagicMock()
    ds_res.scalars.return_value.first.return_value = MetaDataset(
        id=11, name="tb_ds", data_source="mysql_main"
    )
    mock_db.execute.side_effect = [table_res, ds_res]

    found = await MetadataDriftService._resolve_runtime_dataset(
        mock_db, dataset_id=None, dataset_name="", table_name="dim_proj"
    )

    assert found is not None and found.id == 11
    assert mock_db.execute.await_count == 2


@pytest.mark.asyncio
async def test_record_runtime_stale_alert_uses_two_sessions_for_confirmed_missing():
    """确认缺失路径：解析会话与告警写入会话分开，物理回查期间不持有数据库会话。"""
    session = _FakeSession(_dataset_result(
        MetaDataset(id=7, name="tb_ds", data_source="mysql_main")
    ))
    factory = MagicMock()
    factory.return_value = session
    adapter = _adapter_with_columns([{"name": "id", "type": "bigint"}])

    with patch("app.core.orm.AsyncSessionLocal", factory), \
         patch("app.services.data_adapter.factory.get_adapter", new_callable=AsyncMock) as mock_get_adapter, \
         patch.object(
             MetadataDriftService, "record_drift_alert_core", new_callable=AsyncMock
         ) as mock_record:
        mock_get_adapter.return_value = adapter

        await MetadataDriftService.record_runtime_stale_alert(
            dataset_name="tb_ds",
            table_name="dim_proj",
            column_name="prod_pdt_cd",
            error_sample="unknown column",
        )

    assert factory.call_count == 2
    mock_record.assert_awaited_once()
    session.commit.assert_awaited_once()
