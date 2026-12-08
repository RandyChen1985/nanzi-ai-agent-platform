"""Token 消耗趋势：每日交互人数（``users``）。

口径：与聊天日志「按用户」视图一致——
``COUNT(DISTINCT COALESCE(NULLIF(username, ''), user_id))``。
用户名缺失（NULL / 空串）的历史行按 ``user_id`` 归属，不会被算成一类「空用户」，
否则人数会被系统性高估。

数据隔离：该接口按**全表**统计（管理员视角），因此用例把种子数据放在 2020 年这类
历史日期上，让同一日的聚合只可能由本用例的行构成，才能精确断言人数。
"""

import uuid
from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.main import app
from app.models.audit import AgentExecutionHistory
from app.models.user import User
from app.services.auth_service import AuthService

pytestmark = pytest.mark.asyncio


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _row_for(payload: list, date_str: str) -> dict:
    for item in payload:
        if item["date"] == date_str:
            return item
    raise AssertionError(f"趋势结果里没有 {date_str}: {payload}")


class _TrendFixture:
    """一次用例内的账号与历史行，结束后统一清理。"""

    def __init__(self) -> None:
        self.user_names: list[str] = []
        self.trace_ids: list[str] = []

    async def create_user(self, db, prefix: str, role: str = "user") -> dict:
        uniq = uuid.uuid4().hex[:10]
        user_name = f"{prefix}_{uniq}"
        api_key = await AuthService.generate_api_key(user_name, role=role, db=db)
        result = await db.execute(select(User).where(User.user_name == user_name))
        user = result.scalar_one()
        self.user_names.append(user_name)
        return {
            "headers": {"X-API-Key": api_key},
            "user_id": str(user.id),
            "user_name": user_name,
        }

    async def seed_turn(self, db, *, user: dict, when: datetime, username=None) -> None:
        """插入一条历史行；``username`` 显式传空串可模拟「只有 user_id」的脏数据。"""
        trace_id = f"trace-{uuid.uuid4().hex[:16]}"
        db.add(
            AgentExecutionHistory(
                agent_id="agent-token-trends",
                trace_id=trace_id,
                conversation_id=f"conv-{uuid.uuid4().hex[:12]}",
                user_id=user["user_id"],
                username=user["user_name"] if username is None else username,
                query="问一句",
                summary="答一句",
                status="success",
                created_at=when,
            )
        )
        await db.commit()
        self.trace_ids.append(trace_id)

    async def cleanup(self) -> None:
        async with AsyncSessionLocal() as session:
            if self.trace_ids:
                await session.execute(
                    delete(AgentExecutionHistory).where(
                        AgentExecutionHistory.trace_id.in_(self.trace_ids)
                    )
                )
            for user_name in self.user_names:
                await session.execute(delete(User).where(User.user_name == user_name))
            await session.commit()


@pytest.fixture
async def trends():
    fixture = _TrendFixture()
    yield fixture
    await fixture.cleanup()


async def test_trends_report_daily_unique_users(db_session, trends):
    """同一天多轮只算一个人；不同人各算一个。"""
    admin = await trends.create_user(db_session, "tt_admin", role="admin")
    alice = await trends.create_user(db_session, "tt_alice")
    bob = await trends.create_user(db_session, "tt_bob")

    day_a = datetime(2020, 1, 1, 9, 0, 0)
    day_b = datetime(2020, 1, 2, 9, 0, 0)
    # day A：alice 两轮、bob 一轮
    await trends.seed_turn(db_session, user=alice, when=day_a)
    await trends.seed_turn(db_session, user=alice, when=day_a)
    await trends.seed_turn(db_session, user=bob, when=day_a)
    # day B：只有 alice
    await trends.seed_turn(db_session, user=alice, when=day_b)

    async with _client() as client:
        res = await client.get(
            "/api/portal/dashboard/token-stats/trends",
            params={"start_date": "2020-01-01", "end_date": "2020-01-02"},
            headers=admin["headers"],
        )
    assert res.status_code == 200, res.text
    payload = res.json()

    row_a = _row_for(payload, "2020-01-01")
    assert row_a["calls"] == 3, "同一天的三条历史行都要计入交互次数"
    assert row_a["users"] == 2, "alice + bob 共 2 人，alice 的两轮只算一次"

    row_b = _row_for(payload, "2020-01-02")
    assert row_b["calls"] == 1
    assert row_b["users"] == 1


async def test_trends_blank_username_falls_back_to_user_id(db_session, trends):
    """``username`` 为空的脏数据行按 ``user_id`` 归键，多条只算一人。

    注意这是**按 user_id 归键**，不是「归并到该用户的 username 键」：同一个人若同时
    存在正常行与空 username 行，会算成两个键（``user_key`` 的已知限制，聊天日志「按用户」
    视图同源）。这里只锁住「空 username 的多条不会各自算一个人」这半边。
    """
    admin = await trends.create_user(db_session, "tt_blank_admin", role="admin")
    carol = await trends.create_user(db_session, "tt_carol")

    day = datetime(2020, 4, 1, 9, 0, 0)
    await trends.seed_turn(db_session, user=carol, when=day, username="")
    await trends.seed_turn(db_session, user=carol, when=day, username="")

    async with _client() as client:
        res = await client.get(
            "/api/portal/dashboard/token-stats/trends",
            params={"start_date": "2020-04-01", "end_date": "2020-04-01"},
            headers=admin["headers"],
        )
    assert res.status_code == 200, res.text
    row = _row_for(res.json(), "2020-04-01")
    assert row["calls"] == 2
    assert row["users"] == 1


async def test_trends_users_is_one_for_non_admin(db_session, trends):
    """普通用户只统计自己：人数恒为 1，空 username 的行不属于他。"""
    plain = await trends.create_user(db_session, "tt_plain")

    when = datetime(2020, 2, 1, 9, 0, 0)
    await trends.seed_turn(db_session, user=plain, when=when)
    await trends.seed_turn(db_session, user=plain, when=when)
    await trends.seed_turn(db_session, user=plain, when=when, username="")

    async with _client() as client:
        res = await client.get(
            "/api/portal/dashboard/token-stats/trends",
            params={"start_date": "2020-02-01", "end_date": "2020-02-01"},
            headers=plain["headers"],
        )
    assert res.status_code == 200, res.text
    row = _row_for(res.json(), "2020-02-01")
    # 按 username 过滤，空 username 的那条不匹配
    assert row["calls"] == 2
    assert row["users"] == 1


async def test_trends_users_is_zero_on_idle_days(db_session, trends):
    """没有交互的日期要补 0 而不是缺字段：前端画线时不能出现 undefined 断点。"""
    admin = await trends.create_user(db_session, "tt_idle_admin", role="admin")

    async with _client() as client:
        res = await client.get(
            "/api/portal/dashboard/token-stats/trends",
            params={"start_date": "2020-03-01", "end_date": "2020-03-01"},
            headers=admin["headers"],
        )
    assert res.status_code == 200, res.text
    payload = res.json()
    assert len(payload) == 1
    assert payload[0]["date"] == "2020-03-01"
    assert payload[0]["calls"] == 0
    assert payload[0]["users"] == 0
