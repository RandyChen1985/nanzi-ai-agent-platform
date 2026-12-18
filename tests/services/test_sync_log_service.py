"""同步日志服务：写入、查询、周期换算、清理。

重点钉住两条：
  1. 写入**绝不外抛** —— 同步已经跑完了，日志写不进去不能变成「同步失败」；
  2. 定时与手动必须能分开筛 —— 排查「定时是不是没跑」全靠这一列。
"""

import asyncio

import pytest
from sqlalchemy import text

from app.core.orm import AsyncSessionLocal
from app.models.sync_log import SYNC_SOURCE_LDAP, SYNC_SOURCE_THIRD_PARTY
from app.services.sync_log_service import SyncLogService

PREFIX = "sl_test_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(
            text("DELETE FROM ai_agent_sync_logs WHERE operator LIKE :p"), {"p": f"{PREFIX}%"}
        )
        await s.commit()


@pytest.mark.asyncio
async def test_record_and_list_roundtrip():
    await _cleanup()
    await SyncLogService.record(
        source=SYNC_SOURCE_LDAP,
        trigger="manual",
        mode="create",
        created=3,
        updated=5,
        skipped=9,
        failed=1,
        duration_ms=1234,
        operator=f"{PREFIX}admin",
        detail={"failures": [{"user_name": "u1", "reason": "email_taken", "detail": "占用"}]},
    )

    data = await SyncLogService.list_logs(source=SYNC_SOURCE_LDAP, limit=50)
    mine = [x for x in data["items"] if x["operator"] == f"{PREFIX}admin"]
    assert mine, "刚写的记录没查到"
    row = mine[0]
    assert (row["created"], row["updated"], row["skipped"], row["failed"]) == (3, 5, 9, 1)
    assert row["duration_ms"] == 1234
    assert row["trigger"] == "manual"
    assert row["mode"] == "create"
    # 列表不带明细（明细单独取，避免列表响应被撑爆）
    assert "detail" not in row
    # 但列表要告诉前端「这行有明细可展开」（warnings/truncated 也算）
    assert row["has_detail"] is True

    detail = await SyncLogService.get_detail(row["id"])
    assert detail is not None
    assert detail["detail"]["failures"][0]["reason"] == "email_taken"
    await _cleanup()


@pytest.mark.asyncio
async def test_list_reports_has_detail_false_without_detail():
    await _cleanup()
    await SyncLogService.record(
        source=SYNC_SOURCE_LDAP,
        trigger="manual",
        mode="both",
        created=0,
        operator=f"{PREFIX}nodetail",
        detail=None,
    )
    data = await SyncLogService.list_logs(source=SYNC_SOURCE_LDAP, limit=50)
    mine = [x for x in data["items"] if x["operator"] == f"{PREFIX}nodetail"]
    assert mine and mine[0]["has_detail"] is False
    await _cleanup()


@pytest.mark.asyncio
async def test_filter_by_trigger_and_failed():
    await _cleanup()
    await SyncLogService.record(
        source=SYNC_SOURCE_LDAP, trigger="schedule", mode="both", failed=0,
        operator=f"{PREFIX}sched_ok",
    )
    await SyncLogService.record(
        source=SYNC_SOURCE_LDAP, trigger="schedule", mode="both", failed=2,
        operator=f"{PREFIX}sched_bad",
    )

    only_failed = await SyncLogService.list_logs(
        source=SYNC_SOURCE_LDAP, only_failed=True, limit=50
    )
    ops = [x["operator"] for x in only_failed["items"]]
    assert f"{PREFIX}sched_bad" in ops
    assert f"{PREFIX}sched_ok" not in ops

    sched = await SyncLogService.list_logs(
        source=SYNC_SOURCE_LDAP, trigger="schedule", limit=50
    )
    assert all(x["trigger"] == "schedule" for x in sched["items"])
    await _cleanup()


@pytest.mark.asyncio
async def test_latest_returns_none_when_empty():
    """参数页摘要在没有记录时不能炸，要能表达「还没同步过」。"""
    async with AsyncSessionLocal() as s:
        await s.execute(text("DELETE FROM ai_agent_sync_logs WHERE source = 'third_party'"))
        await s.commit()
    assert await SyncLogService.latest(SYNC_SOURCE_THIRD_PARTY) is None


@pytest.mark.asyncio
async def test_record_never_raises_on_bad_input():
    """写日志失败不能影响同步 —— 这里用超长字段触发截断，确认不抛。"""
    await _cleanup()
    await SyncLogService.record(
        source=SYNC_SOURCE_LDAP,
        trigger="manual",
        mode="both",
        operator=PREFIX + "x" * 200,
        error_summary="y" * 2000,
    )
    # 能写进去（被截断到列宽）就说明没有外抛
    data = await SyncLogService.list_logs(source=SYNC_SOURCE_LDAP, limit=50)
    assert any(x["operator"].startswith(PREFIX) for x in data["items"])
    await _cleanup()


@pytest.mark.asyncio
async def test_purge_expired_removes_only_old_rows():
    await _cleanup()
    await SyncLogService.record(
        source=SYNC_SOURCE_LDAP, trigger="manual", mode="both", operator=f"{PREFIX}fresh"
    )
    # 手动插一条 200 天前的
    async with AsyncSessionLocal() as s:
        await s.execute(
            text(
                "INSERT INTO ai_agent_sync_logs "
                "(source, trigger_type, mode, created, updated, skipped_count, failed_count, "
                " duration_ms, operator, error_summary, created_at) "
                "VALUES (:src, 'manual', 'both', 0, 0, 0, 0, 0, :op, '', "
                " DATE_SUB(NOW(), INTERVAL 200 DAY))"
            ),
            {"src": SYNC_SOURCE_LDAP, "op": f"{PREFIX}stale"},
        )
        await s.commit()

    removed = await SyncLogService.purge_expired(90)
    assert removed >= 1

    data = await SyncLogService.list_logs(source=SYNC_SOURCE_LDAP, limit=50)
    ops = [x["operator"] for x in data["items"]]
    assert f"{PREFIX}stale" not in ops
    assert f"{PREFIX}fresh" in ops
    await _cleanup()


def test_schedule_label_and_next_run():
    assert SyncLogService.schedule_label("off") == "仅手动"
    assert SyncLogService.schedule_label("hourly") == "每小时"
    assert SyncLogService.schedule_label("daily") == "每天 02:00"
    assert SyncLogService.schedule_label("weekly") == "每周一 02:00"
    assert SyncLogService.schedule_label("") == "仅手动"

    # 关闭时不该给出下次时间（否则会出现「关了还显示下次几点」）
    assert SyncLogService.next_run_at("off") is None
    assert SyncLogService.next_run_at("") is None
    for key in ("hourly", "daily", "weekly"):
        assert SyncLogService.next_run_at(key), f"{key} 应能推算下次时间"
