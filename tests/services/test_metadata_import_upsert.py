"""YAML / AI 确认保存：同数据集按 physical_name upsert，禁止重复插表。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.metadata import (
    MetaColumn,
    MetaDataset,
    MetaMetric,
    MetaRelationship,
    MetaTable,
)
from app.models.permission import ResourcePermission
from app.services.metadata_service import MetadataService


@pytest.fixture(autouse=True)
async def _cleanup_upsert_datasets(db_session: AsyncSession):
    yield
    await db_session.rollback()
    dataset_ids = list(
        (
            await db_session.execute(
                select(MetaDataset.id).where(MetaDataset.name.like("test_upsert_ds_%"))
            )
        ).scalars()
    )
    if dataset_ids:
        await db_session.execute(
            delete(ResourcePermission).where(
                ResourcePermission.resource_type == "metadata",
                ResourcePermission.resource_id.in_(
                    [str(dataset_id) for dataset_id in dataset_ids]
                ),
            )
        )
        await db_session.execute(
            delete(MetaDataset).where(MetaDataset.id.in_(dataset_ids))
        )
    await db_session.commit()


def _table_payload(
    physical_name: str,
    *,
    term: str,
    columns: list[dict],
) -> dict:
    return {
        "physical_name": physical_name,
        "term": term,
        "description": f"desc-{term}",
        "columns": columns,
    }


@pytest.mark.asyncio
async def test_reimport_same_yaml_keeps_table_count_and_updates_fields(
    db_session: AsyncSession,
):
    uid = uuid.uuid4().hex[:8]
    dataset = MetaDataset(name=f"test_upsert_ds_{uid}", display_name="Upsert DS")
    db_session.add(dataset)
    await db_session.flush()

    first = _table_payload(
        "demo_orders",
        term="订单表",
        columns=[
            {"physical_name": "id", "term": "主键", "type": "Int64"},
            {"physical_name": "amount", "term": "金额", "type": "Float64"},
        ],
    )
    second = _table_payload(
        "demo_users",
        term="用户表",
        columns=[{"physical_name": "id", "term": "用户ID", "type": "Int64"}],
    )

    t1 = await MetadataService.save_table_metadata(db_session, dataset.id, first)
    t2 = await MetadataService.save_table_metadata(db_session, dataset.id, second)
    assert t1.id and t2.id

    before_count = await db_session.scalar(
        select(func.count()).select_from(MetaTable).where(MetaTable.dataset_id == dataset.id)
    )
    assert before_count == 2

    # 同 physical_name 再导入：更新业务名 / 替换列集合，表数不变
    reimport_orders = _table_payload(
        "demo_orders",
        term="订单主表-已更新",
        columns=[
            {"physical_name": "id", "term": "订单主键", "type": "Int64"},
            {"physical_name": "status", "term": "状态", "type": "String"},
        ],
    )
    updated = await MetadataService.save_table_metadata(
        db_session, dataset.id, reimport_orders
    )
    assert updated.id == t1.id
    assert updated.term == "订单主表-已更新"

    after_count = await db_session.scalar(
        select(func.count()).select_from(MetaTable).where(MetaTable.dataset_id == dataset.id)
    )
    assert after_count == 2

    col_names = sorted(
        (
            await db_session.execute(
                select(MetaColumn.physical_name).where(MetaColumn.table_id == t1.id)
            )
        ).scalars()
    )
    assert col_names == ["id", "status"]


@pytest.mark.asyncio
async def test_reimport_case_variant_physical_name_does_not_duplicate(
    db_session: AsyncSession,
):
    uid = uuid.uuid4().hex[:8]
    dataset = MetaDataset(name=f"test_upsert_ds_{uid}", display_name="Upsert Case")
    db_session.add(dataset)
    await db_session.flush()

    first = await MetadataService.save_table_metadata(
        db_session,
        dataset.id,
        _table_payload(
            "Orders",
            term="订单",
            columns=[{"physical_name": "Id", "term": "ID", "type": "Int64"}],
        ),
    )
    second = await MetadataService.save_table_metadata(
        db_session,
        dataset.id,
        _table_payload(
            "orders",
            term="订单-小写",
            columns=[
                {"physical_name": "id", "term": "编号", "type": "Int64"},
                {"physical_name": "amount", "term": "金额", "type": "Float64"},
            ],
        ),
    )

    assert second.id == first.id
    assert second.physical_name == "orders"
    assert second.term == "订单-小写"

    count = await db_session.scalar(
        select(func.count()).select_from(MetaTable).where(MetaTable.dataset_id == dataset.id)
    )
    assert count == 1

    cols = list(
        (
            await db_session.execute(
                select(MetaColumn).where(MetaColumn.table_id == first.id)
            )
        ).scalars()
    )
    assert sorted(c.physical_name for c in cols) == ["amount", "id"]
    id_col = next(c for c in cols if c.physical_name.lower() == "id")
    assert id_col.term == "编号"


@pytest.mark.asyncio
async def test_reimport_metric_and_relationship_dedupe_by_natural_key(
    db_session: AsyncSession,
):
    uid = uuid.uuid4().hex[:8]
    dataset = MetaDataset(name=f"test_upsert_ds_{uid}", display_name="Upsert Rel")
    db_session.add(dataset)
    await db_session.flush()

    orders = await MetadataService.save_table_metadata(
        db_session,
        dataset.id,
        _table_payload(
            "orders",
            term="订单",
            columns=[{"physical_name": "user_id", "term": "用户", "type": "Int64"}],
        ),
    )
    users = await MetadataService.save_table_metadata(
        db_session,
        dataset.id,
        _table_payload(
            "users",
            term="用户",
            columns=[{"physical_name": "id", "term": "ID", "type": "Int64"}],
        ),
    )

    m1 = await MetadataService.create_metric(
        db_session,
        dataset.id,
        {
            "name": "order_count",
            "display_name": "订单数",
            "calculation_logic": "count(*)",
            "description": "v1",
        },
    )
    m2 = await MetadataService.create_metric(
        db_session,
        dataset.id,
        {
            "name": "ORDER_COUNT",
            "display_name": "订单总数",
            "calculation_logic": "count(1)",
            "description": "v2",
        },
    )
    assert m2.id == m1.id
    assert m2.display_name == "订单总数"
    metric_count = await db_session.scalar(
        select(func.count())
        .select_from(MetaMetric)
        .where(MetaMetric.dataset_id == dataset.id)
    )
    assert metric_count == 1

    r1 = await MetadataService.create_relationship(
        db_session,
        dataset.id,
        {
            "source_table_id": orders.id,
            "target_table_id": users.id,
            "join_condition": "orders.user_id = users.id",
            "join_type": "left",
            "description": "v1",
        },
    )
    r2 = await MetadataService.create_relationship(
        db_session,
        dataset.id,
        {
            "source_table_id": orders.id,
            "target_table_id": users.id,
            "join_condition": "ORDERS.USER_ID = USERS.ID",
            "join_type": "inner",
            "description": "v2",
        },
    )
    assert r2.id == r1.id
    assert r2.join_type == "inner"
    assert r2.description == "v2"

    rel_count = await db_session.scalar(
        select(func.count())
        .select_from(MetaRelationship)
        .where(
            MetaRelationship.source_table_id == orders.id,
            MetaRelationship.target_table_id == users.id,
        )
    )
    assert rel_count == 1
