"""聊天日志「按用户」聚合视图：`/api/v1/chat/admin/user-summary`。

口径要点（每条都对应实现里的一处判定，改实现前先看这里的断言）：

  - 会话数按 ``COALESCE(conversation_id, trace_id)`` 去重，与「按会话」视图同一套定义，
    否则同一批数据在两个 tab 下的数字会对不上；
  - 异常数只统计 ``status == 'error'``（``cancelled`` / ``interrupted`` 属于「已取消」）；
  - 关键词在用户视图下只匹配用户名 / 真实姓名，不匹配消息正文（那个用途在「按会话」）；
  - 结束日期传纯日期（``YYYY-MM-DD``）时必须包含当天，否则「选到今天」反而漏掉今天。
"""

import uuid
from datetime import datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update

from app.core.orm import AsyncSessionLocal
from app.main import app
from app.models.audit import AgentExecutionHistory
from app.models.user import User
from app.services.auth_service import AuthService

pytestmark = pytest.mark.asyncio


class _UserSummaryFixture:
    """一次用例内的账号、历史行与清理登记。"""

    def __init__(self) -> None:
        self.users: list[str] = []
        self.trace_ids: list[str] = []

    async def create_user(
        self, db, prefix: str, role: str, real_name: str | None = None
    ) -> dict:
        uniq = uuid.uuid4().hex[:10]
        user_name = f"{prefix}_{uniq}"
        api_key = await AuthService.generate_api_key(user_name, role=role, db=db)
        result = await db.execute(select(User).where(User.user_name == user_name))
        user = result.scalar_one()
        if real_name:
            await db.execute(
                update(User).where(User.id == user.id).values(real_name=real_name)
            )
            await db.commit()
        self.users.append(user_name)
        return {
            "headers": {"X-API-Key": api_key},
            "user_id": str(user.id),
            "user_name": user_name,
            "real_name": real_name,
        }

    async def seed_turn(
        self,
        db,
        *,
        user: dict,
        query: str,
        conversation_id: str | None = None,
        status: str = "success",
        created_at: datetime | None = None,
    ) -> str:
        trace_id = f"trace-{uuid.uuid4().hex[:16]}"
        db.add(
            AgentExecutionHistory(
                agent_id="agent-user-summary",
                trace_id=trace_id,
                conversation_id=conversation_id or f"conv-{uuid.uuid4().hex[:12]}",
                user_id=user["user_id"],
                username=user["user_name"],
                query=query,
                summary="回答",
                status=status,
                created_at=created_at or datetime.now(),
            )
        )
        await db.commit()
        self.trace_ids.append(trace_id)
        return trace_id

    async def seed_legacy_turn(self, db, *, user: dict, query: str, conversation_id=None):
        """早期历史行：只有 `username`、没有 `user_id`（user_id 是后来才落库的）。"""
        trace_id = f"trace-{uuid.uuid4().hex[:16]}"
        db.add(
            AgentExecutionHistory(
                agent_id="agent-user-summary",
                trace_id=trace_id,
                conversation_id=conversation_id or f"conv-{uuid.uuid4().hex[:12]}",
                user_id=None,
                username=user["user_name"],
                query=query,
                summary="回答",
                status="success",
                created_at=datetime.now(),
            )
        )
        await db.commit()
        self.trace_ids.append(trace_id)
        return trace_id

    async def seed_username_blank_turn(self, db, *, user: dict, query: str, agent_id: str):
        """只有 `user_id`、`username` 为空串的历史行（脏数据形态）。

        `agent_id` 由调用方给一个唯一值，用来把这行从其它用例的数据里筛出来。
        """
        trace_id = f"trace-{uuid.uuid4().hex[:16]}"
        db.add(
            AgentExecutionHistory(
                agent_id=agent_id,
                trace_id=trace_id,
                conversation_id=f"conv-{uuid.uuid4().hex[:12]}",
                user_id=user["user_id"],
                username="",
                query=query,
                summary="回答",
                status="success",
                created_at=datetime.now(),
            )
        )
        await db.commit()
        self.trace_ids.append(trace_id)
        return trace_id

    async def cleanup(self) -> None:
        async with AsyncSessionLocal() as session:
            if self.trace_ids:
                await session.execute(
                    delete(AgentExecutionHistory).where(
                        AgentExecutionHistory.trace_id.in_(self.trace_ids)
                    )
                )
            for user_name in self.users:
                await session.execute(delete(User).where(User.user_name == user_name))
            await session.commit()


@pytest.fixture
async def summary():
    fixture = _UserSummaryFixture()
    yield fixture
    await fixture.cleanup()


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _row_for(payload: dict, user_name: str) -> dict | None:
    for item in payload["data"]["items"]:
        if item.get("username") == user_name:
            return item
    return None


async def test_user_summary_aggregates_sessions_turns_and_errors(db_session, summary):
    admin = await summary.create_user(db_session, "us_admin", "admin")
    owner = await summary.create_user(
        db_session, "us_owner", "user", real_name=f"陈晓龙{uuid.uuid4().hex[:4]}"
    )
    conversation_id = f"conv-{uuid.uuid4().hex[:12]}"
    # 同一会话两轮（其中一轮异常）+ 另一个会话一轮
    await summary.seed_turn(db_session, user=owner, conversation_id=conversation_id, query="第一问")
    await summary.seed_turn(
        db_session, user=owner, conversation_id=conversation_id, query="第二问", status="error"
    )
    await summary.seed_turn(db_session, user=owner, query="另一个会话")

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={"keyword": owner["user_name"]},
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        payload = res.json()
        row = _row_for(payload, owner["user_name"])
        assert row is not None, payload
        assert row["session_count"] == 2
        assert row["turn_count"] == 3
        assert row["error_count"] == 1
        assert row["real_name"] == owner["real_name"]
        assert row["user_key"]


async def test_user_summary_matches_keyword_by_real_name(db_session, summary):
    """按真实姓名也要能搜到人：审计页只记得「陈晓龙」，记不住登录名 demo2。"""
    admin = await summary.create_user(db_session, "us_admin2", "admin")
    real_name = f"陈晓龙{uuid.uuid4().hex[:6]}"
    owner = await summary.create_user(db_session, "us_owner2", "user", real_name=real_name)
    await summary.seed_turn(db_session, user=owner, query="问一句")

    async with _client() as client:
        hit = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={"keyword": real_name},
            headers=admin["headers"],
        )
        assert hit.status_code == 200, hit.text
        assert _row_for(hit.json(), owner["user_name"]) is not None

        miss = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={"keyword": f"不存在的人{uuid.uuid4().hex[:6]}"},
            headers=admin["headers"],
        )
        assert _row_for(miss.json(), owner["user_name"]) is None


async def test_user_summary_status_filter_only_counts_matching_turns(db_session, summary):
    """状态筛选把聚合收窄到匹配轮次，用户卡上的数字要跟着变。"""
    admin = await summary.create_user(db_session, "us_admin3", "admin")
    owner = await summary.create_user(db_session, "us_owner3", "user")
    await summary.seed_turn(db_session, user=owner, query="成功那轮")
    await summary.seed_turn(db_session, user=owner, query="失败那轮", status="error")

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={"keyword": owner["user_name"], "status": "error"},
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        row = _row_for(res.json(), owner["user_name"])
        assert row is not None
        assert row["turn_count"] == 1
        assert row["error_count"] == 1


async def test_user_summary_end_date_includes_same_day(db_session, summary):
    """结束日期是纯日期时必须包含当天：否则「选到今天」会漏掉今天写下的日志。"""
    admin = await summary.create_user(db_session, "us_admin4", "admin")
    owner = await summary.create_user(db_session, "us_owner4", "user")
    today = datetime.now()
    await summary.seed_turn(
        db_session,
        user=owner,
        query="今天下午的记录",
        created_at=today.replace(hour=15, minute=30, second=0, microsecond=0),
    )

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={
                "keyword": owner["user_name"],
                "end_date": today.date().isoformat(),
            },
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        row = _row_for(res.json(), owner["user_name"])
        assert row is not None, "结束日期为今天时应包含当天的记录"
        assert row["turn_count"] == 1


async def test_user_summary_excludes_turns_after_end_date(db_session, summary):
    """反向保护：截止日之前的窗口要真的收窄，不能因为补了 23:59 就把后一天也算进来。"""
    admin = await summary.create_user(db_session, "us_admin5", "admin")
    owner = await summary.create_user(db_session, "us_owner5", "user")
    yesterday_afternoon = (datetime.now() - timedelta(days=1)).replace(
        hour=15, minute=0, second=0, microsecond=0
    )
    await summary.seed_turn(
        db_session, user=owner, query="昨天下午", created_at=yesterday_afternoon
    )

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={
                "keyword": owner["user_name"],
                # 截止到「前天」，昨天下午的记录不该出现
                "end_date": (datetime.now() - timedelta(days=2)).date().isoformat(),
            },
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        assert _row_for(res.json(), owner["user_name"]) is None


async def test_user_summary_rejects_non_admin(db_session, summary):
    viewer = await summary.create_user(db_session, "us_plain", "user")

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary", headers=viewer["headers"]
        )
        assert res.status_code == 403


async def test_user_summary_requires_authentication():
    async with _client() as client:
        res = await client.get("/api/v1/chat/admin/user-summary")
        assert res.status_code == 401


async def test_admin_history_returns_user_real_name(db_session, summary):
    """历史列表要带上真实姓名，审计页才能把 `demo2` 显示成 `demo2 · 陈晓龙`。"""
    admin = await summary.create_user(db_session, "us_admin6", "admin")
    real_name = f"陈晓龙{uuid.uuid4().hex[:6]}"
    owner = await summary.create_user(db_session, "us_owner6", "user", real_name=real_name)
    await summary.seed_turn(db_session, user=owner, query="查这个会话")

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/history",
            params={"username": owner["user_name"]},
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        items = res.json()["data"]["items"]
        assert items and items[0]["username"] == owner["user_name"]
        assert items[0]["user_real_name"] == real_name


async def test_user_summary_merges_new_and_legacy_rows_of_same_user(db_session, summary):
    """同一账号的「新行（有 user_id）」与「早期行（只有 username）」必须合并成一组。

    回归自一次真实走查：分组键以 user_id 优先时，同一个 `demo2` 会变成两行
    （`demo2` 与 `1`），审计页看到「同一个人两行、数字各算一半」。
    """
    admin = await summary.create_user(db_session, "us_admin7", "admin")
    owner = await summary.create_user(db_session, "us_owner7", "user")
    await summary.seed_turn(db_session, user=owner, query="新行（有 user_id）")
    await summary.seed_legacy_turn(db_session, user=owner, query="早期行（只有 username）")

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={"keyword": owner["user_name"]},
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        payload = res.json()["data"]
        rows = [item for item in payload["items"] if item.get("username") == owner["user_name"]]
        assert len(rows) == 1, payload
        assert rows[0]["turn_count"] == 2
        assert rows[0]["session_count"] == 2


async def test_user_summary_username_blank_row_gets_account_fallback(db_session, summary):
    """`username` 为空串、只有 `user_id` 的历史行：仍要显示成真实账号，且能按 user_key 展开。"""
    admin = await summary.create_user(db_session, "us_admin8", "admin")
    real_name = f"陈晓龙{uuid.uuid4().hex[:6]}"
    owner = await summary.create_user(db_session, "us_owner8", "user", real_name=real_name)
    agent_id = f"agent-blank-{uuid.uuid4().hex[:8]}"
    await summary.seed_username_blank_turn(
        db_session, user=owner, query="只有 user_id 的行", agent_id=agent_id
    )

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={"agent_id": agent_id},
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        rows = res.json()["data"]["items"]
        assert rows, res.text
        row = rows[0]
        # 分组键落在 user_id 上，但展示信息必须由账号表补出来
        assert row["user_key"] == owner["user_id"]
        assert row["username"] == owner["user_name"]
        assert row["real_name"] == real_name

        expanded = await client.get(
            "/api/v1/chat/admin/history",
            params={"user_key": row["user_key"]},
            headers=admin["headers"],
        )
        assert expanded.status_code == 200, expanded.text
        assert [item["query"] for item in expanded.json()["data"]["items"]] == ["只有 user_id 的行"]


async def test_self_scoped_history_ignores_user_key(db_session, summary):
    """越权防线：`user_key` 只对审计端点生效，常规端点传了也必须继续只看自己。"""
    owner = await summary.create_user(db_session, "us_owner9", "user")
    viewer = await summary.create_user(db_session, "us_viewer9", "user")
    await summary.seed_turn(db_session, user=owner, query="别人的会话")

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/history",
            params={"user_key": owner["user_name"]},
            headers=viewer["headers"],
        )
        assert res.status_code == 200, res.text
        assert res.json()["data"]["items"] == []


async def test_drilldown_by_user_key_ignores_other_users_shared_conversation(db_session, summary):
    """共享 conversation_id 的会话：按 user_key 下钻时，别人的命中轮次不能算进来。

    回归自代码审查：`turn_level_conversation_keys()` 早期没拿到 `user_key`，
    子查询退化成「任意用户命中状态即算会话命中」，于是这个人自己没有异常轮、
    却被列出「有异常的会话」，页面头部数字比用户卡多。
    """
    admin = await summary.create_user(db_session, "us_admin10", "admin")
    owner = await summary.create_user(db_session, "us_owner10", "user")
    other = await summary.create_user(db_session, "us_other10", "user")
    shared_cid = f"conv-{uuid.uuid4().hex[:12]}"
    await summary.seed_turn(
        db_session, user=owner, conversation_id=shared_cid, query="owner 的成功轮"
    )
    await summary.seed_turn(
        db_session, user=other, conversation_id=shared_cid, query="other 的异常轮", status="error"
    )

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/history",
            params={
                "user_key": owner["user_name"],
                "group_by_conversation": True,
                "status": "error",
            },
            headers=admin["headers"],
        )
        assert res.status_code == 200, res.text
        # owner 自己在共享会话里没有异常轮 → 不该列出任何会话
        assert res.json()["data"]["items"] == [], res.text


async def test_user_summary_rejects_invalid_date(db_session, summary):
    admin = await summary.create_user(db_session, "us_admin11", "admin")

    async with _client() as client:
        res = await client.get(
            "/api/v1/chat/admin/user-summary",
            params={"start_date": "not-a-date"},
            headers=admin["headers"],
        )
        assert res.status_code == 400


async def test_parse_history_date_range_normalizes_timezone_to_naive():
    """带 Z / 时区偏移的日期参数必须转为 naive，避免 PG 下与 naive DateTime 比较 500。"""
    from app.api.v1.endpoints.chat import _parse_history_date_range

    start_dt, end_dt = _parse_history_date_range(
        "2026-12-07T00:00:00Z", "2026-12-07T12:30:00+08:00"
    )
    assert start_dt is not None and start_dt.tzinfo is None
    assert end_dt is not None and end_dt.tzinfo is None


async def test_parse_positive_int_ids_ignores_unicode_digits_and_overflow():
    """Unicode 上标数字（`²`）与超 BIGINT 脏数据不能触发 ValueError / DB 越界 500。"""
    from app.api.v1.endpoints.chat import _parse_positive_int_ids

    assert _parse_positive_int_ids(
        ["42", " 7 ", "²", "①", "0", "-1", "99999999999999999999999999", "abc", None]
    ) == [7, 42]


async def test_user_summary_sort_by_name_treats_blank_real_name_as_missing():
    """`sort=name` 必须用 NULLIF(real_name, '') 回落 user_key，避免空串姓名全部挤到最前。"""
    from app.services.ai.history_query import build_user_summary_query

    rows_query, _ = build_user_summary_query(sort="name")
    compiled = str(rows_query.compile()).lower()
    assert "nullif(" in compiled and "real_name" in compiled
