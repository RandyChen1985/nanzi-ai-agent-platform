"""指标 CRUD 必须失效 dataset_menu（及数据门户导航）缓存。

目录里的 ``Metrics:`` 行直接读 meta_metrics，缓存按用户存 90 天、与 Session 无关；
指标改动若只同步向量索引而不清目录缓存，新 Session 也会看到旧指标名。
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.metadata_service import MetadataService

pytestmark = pytest.mark.no_infrastructure


def _events_db(events, execute_result):
    return SimpleNamespace(
        execute=AsyncMock(return_value=execute_result),
        add=MagicMock(),
        commit=AsyncMock(side_effect=lambda: events.append("commit")),
        refresh=AsyncMock(),
    )


def _result(value):
    return SimpleNamespace(scalar_one_or_none=lambda: value)


@pytest.fixture
def refresh_events(monkeypatch):
    """打桩刷新/向量同步等基础设施，只记录 commit 与刷新调用的先后顺序。"""
    events = []

    async def fake_refresh(*, warm_up: bool = True):
        # 指标保存会被推荐/导入逐条循环调用，必须跳过门户 LLM 预热
        assert warm_up is False
        events.append("refresh_dataset_menu")

    monkeypatch.setattr(
        "app.services.ai.config.AgentConfigProvider.refresh_dataset_menu",
        fake_refresh,
    )
    monkeypatch.setattr(
        MetadataService, "_mark_dataset_as_modified", AsyncMock()
    )
    monkeypatch.setattr(
        "app.services.metadata_service.ChangelogService.log_change", AsyncMock()
    )
    monkeypatch.setattr(
        "app.services.ai.metadata_index_service.MetadataIndexService.sync_local_redis_vector",
        AsyncMock(),
    )
    return events


@pytest.mark.asyncio
async def test_create_metric_refreshes_dataset_menu(refresh_events):
    events = refresh_events
    db = _events_db(events, _result(None))

    created = await MetadataService.create_metric(
        db,
        dataset_id=1,
        data={"name": "gmv", "display_name": "成交额", "tags": ["核心"]},
    )

    assert created.name == "gmv"
    # 必须先落库，再清缓存，否则重建目录可能读到旧数据
    assert events == ["commit", "refresh_dataset_menu"]


@pytest.mark.asyncio
async def test_create_metric_upsert_refreshes_dataset_menu(refresh_events):
    events = refresh_events
    existing = SimpleNamespace(
        display_name="旧指标",
        description="旧描述",
        calculation_logic="count()",
        unit="个",
        tags=[],
        updated_at=None,
    )
    db = _events_db(events, _result(existing))

    updated = await MetadataService.create_metric(
        db,
        dataset_id=1,
        data={"name": "existing_metric", "display_name": "新指标"},
    )

    assert updated is existing
    assert events == ["commit", "refresh_dataset_menu"]


@pytest.mark.asyncio
async def test_update_metric_refreshes_dataset_menu(refresh_events):
    events = refresh_events
    old_metric = SimpleNamespace(
        name="gmv",
        display_name="成交额",
        description="",
        calculation_logic="sum(amount)",
        unit="元",
        tags=[],
    )
    updated_metric = SimpleNamespace(
        name="gmv",
        display_name="GMV",
        description="",
        calculation_logic="sum(amount)",
        unit="元",
        tags=[],
    )
    db = _events_db(events, None)
    db.execute = AsyncMock(
        side_effect=[
            _result(1),
            SimpleNamespace(),
            _result(old_metric),
            _result(updated_metric),
        ]
    )

    result = await MetadataService.update_metric(
        db, metric_id=10, data={"display_name": "GMV"}
    )

    assert result is updated_metric
    assert events == ["commit", "refresh_dataset_menu"]


@pytest.mark.asyncio
async def test_delete_metric_refreshes_dataset_menu(refresh_events):
    events = refresh_events
    old_metric = SimpleNamespace(
        name="gmv",
        display_name="成交额",
        description="",
        calculation_logic="sum(amount)",
        unit="元",
        tags=[],
    )
    db = _events_db(events, None)
    db.execute = AsyncMock(
        side_effect=[
            _result(old_metric),
            _result(1),
            SimpleNamespace(),
        ]
    )

    await MetadataService.delete_metric(db, metric_id=10)

    assert events == ["commit", "refresh_dataset_menu"]


@pytest.mark.asyncio
async def test_batch_delete_metrics_refreshes_dataset_menu_once(refresh_events):
    events = refresh_events
    old_metrics = [
        SimpleNamespace(
            dataset_id=1,
            name="gmv",
            display_name="成交额",
            description="",
            calculation_logic="sum(amount)",
            unit="元",
            tags=[],
        ),
        SimpleNamespace(
            dataset_id=2,
            name="uv",
            display_name="访问人数",
            description="",
            calculation_logic="count(distinct user_id)",
            unit="人",
            tags=[],
        ),
    ]
    old_metrics_result = SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: old_metrics)
    )
    db = _events_db(events, None)
    db.execute = AsyncMock(side_effect=[old_metrics_result, SimpleNamespace()])

    count = await MetadataService.batch_delete_metrics(
        db, metric_ids=[10, 11]
    )

    assert count == 2
    # 涉及多个数据集也只清一次全量缓存
    assert events == ["commit", "refresh_dataset_menu"]


@pytest.mark.asyncio
async def test_noop_metric_mutations_skip_dataset_menu_refresh(refresh_events):
    """目标指标不存在（无实际数据变更）时，不应误触发全量目录与导航缓存失效。"""
    events = refresh_events

    # 1. update_metric 目标不存在
    db_update = _events_db(events, None)
    db_update.execute = AsyncMock(
        side_effect=[_result(None), SimpleNamespace(), _result(None), _result(None)]
    )
    assert await MetadataService.update_metric(db_update, metric_id=999, data={"display_name": "X"}) is None
    assert events == ["commit"]
    events.clear()

    # 2. delete_metric 目标不存在
    db_delete = _events_db(events, None)
    db_delete.execute = AsyncMock(side_effect=[_result(None), _result(None), SimpleNamespace()])
    await MetadataService.delete_metric(db_delete, metric_id=999)
    assert events == ["commit"]
    events.clear()

    # 3. batch_delete_metrics 命中 0 条
    empty_result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
    db_batch = _events_db(events, None)
    db_batch.execute = AsyncMock(side_effect=[empty_result, SimpleNamespace()])
    assert await MetadataService.batch_delete_metrics(db_batch, metric_ids=[999]) == 0
    assert events == ["commit"]
