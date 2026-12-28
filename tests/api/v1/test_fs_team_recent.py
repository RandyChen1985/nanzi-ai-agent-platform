from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _reset_team_recent_cache():
    from app.api.v1.endpoints import fs_team

    fs_team.clear_team_recent_cache()
    fs_team._TEAM_RECENT_SCAN_SEMAPHORES.clear()
    fs_team._TEAM_RECENT_INFLIGHT.clear()
    yield
    fs_team.clear_team_recent_cache()
    fs_team._TEAM_RECENT_SCAN_SEMAPHORES.clear()
    fs_team._TEAM_RECENT_INFLIGHT.clear()


@pytest.mark.asyncio
async def test_team_recent_endpoint_returns_accessible_spaces_and_scanned_items(monkeypatch):
    from app.api.v1.endpoints import fs_team

    spaces = [
        {
            "id": "sp-brand",
            "name": "品牌内容中心",
            "slug": "brand",
            "status": 1,
            "member_count": 12,
        }
    ]
    load_spaces = AsyncMock(return_value=spaces)
    list_spaces_spy = AsyncMock(side_effect=AssertionError("不应再调用重型 list_spaces"))
    captured = {}

    def fake_collect(scan_spaces, **kwargs):
        captured["spaces"] = scan_spaces
        captured["thread_name"] = threading.current_thread().name
        captured.update(kwargs)
        return (
            [
                {
                    "space_id": "sp-brand",
                    "space_name": "品牌内容中心",
                    "name": "年度节奏.html",
                    "ref": "team/sp-brand/年度节奏.html",
                    "rel_path": "年度节奏.html",
                    "modified_at": "2026-12-27T07:00:00+08:00",
                }
            ],
            {"sp-brand": 3},
            True,
            7,
        )

    monkeypatch.setattr(fs_team, "_load_recent_accessible_spaces", load_spaces)
    monkeypatch.setattr(fs_team, "list_spaces", list_spaces_spy)
    monkeypatch.setattr(fs_team, "collect_recent_team_files", fake_collect)

    db = AsyncMock()
    response = await fs_team.list_team_recent(
        limit=15,
        days=5,
        space_id="sp-brand",
        keyword="年度",
        user_info={"user_id": 7},
        db=db,
    )
    data = response.data

    load_spaces.assert_awaited_once()
    # 扫描前必须先释放只读 DB 事务连接
    db.rollback.assert_awaited_once()
    assert captured["thread_name"].startswith("team-recent")
    assert captured["limit"] == 15
    assert captured["days"] == 5
    assert captured["space_id"] == "sp-brand"
    assert captured["keyword"] == "年度"
    assert captured["user_info"] == {"user_id": 7}
    assert [space["id"] for space in captured["spaces"]] == ["sp-brand"]
    assert [space.id for space in data.spaces] == ["sp-brand"]
    assert data.spaces[0].recent_count == 3
    assert data.spaces[0].member_count == 12
    assert data.total == 7
    assert data.truncated is True
    assert data.days == 5
    assert data.items[0].name == "年度节奏.html"
    assert data.items[0].ref == "team/sp-brand/年度节奏.html"


@pytest.mark.asyncio
async def test_team_recent_uses_short_ttl_cache_and_invalidation(monkeypatch):
    from app.api.v1.endpoints import fs_team

    spaces = [
        {
            "id": "sp-brand",
            "name": "品牌内容中心",
            "slug": "brand",
            "status": 1,
            "member_count": 5,
        }
    ]
    monkeypatch.setattr(
        fs_team, "_load_recent_accessible_spaces", AsyncMock(return_value=spaces)
    )
    calls = {"count": 0}

    def fake_collect(scan_spaces, **kwargs):
        calls["count"] += 1
        return (
            [
                {
                    "space_id": "sp-brand",
                    "space_name": "品牌内容中心",
                    "name": f"v{calls['count']}.html",
                    "ref": f"team/sp-brand/v{calls['count']}.html",
                    "rel_path": f"v{calls['count']}.html",
                    "modified_at": "2026-12-27T07:00:00+08:00",
                }
            ],
            {"sp-brand": 1},
            False,
            1,
        )

    monkeypatch.setattr(fs_team, "collect_recent_team_files", fake_collect)

    user_info = {"user_id": 7, "role": "user", "fs_acl": {"spaces": {"sp-brand": {"owner": False, "prefixes": {"docs": "read"}}}}}
    first = await fs_team.list_team_recent(
        limit=20, days=7, space_id=None, keyword=None, user_info=user_info, db=AsyncMock()
    )
    second = await fs_team.list_team_recent(
        limit=20, days=7, space_id=None, keyword=None, user_info=user_info, db=AsyncMock()
    )
    assert calls["count"] == 1
    assert first.data.items[0].name == "v1.html"
    assert second.data.items[0].name == "v1.html"

    # 权限快照变化时 cache key 变化，重新扫描
    user_info_updated = {
        "user_id": 7,
        "role": "user",
        "fs_acl": {"spaces": {"sp-brand": {"owner": False, "prefixes": {"docs": "write"}}}},
    }
    third = await fs_team.list_team_recent(
        limit=20, days=7, space_id=None, keyword=None, user_info=user_info_updated, db=AsyncMock()
    )
    assert calls["count"] == 2
    assert third.data.items[0].name == "v2.html"

    # 手动清缓存后再次查询也会重新扫描
    fs_team.clear_team_recent_cache()
    fourth = await fs_team.list_team_recent(
        limit=20, days=7, space_id=None, keyword=None, user_info=user_info_updated, db=AsyncMock()
    )
    assert calls["count"] == 3
    assert fourth.data.items[0].name == "v3.html"


@pytest.mark.asyncio
async def test_load_recent_accessible_spaces_skips_owner_names_and_disabled_spaces(monkeypatch):
    from app.api.v1.endpoints import fs_team
    from app.services import fs_share_access

    enabled_row = SimpleNamespace(
        id="sp-enabled", name="启用空间", slug="enabled", status=1, owner_user_id=1
    )

    class _FakeResult:
        def scalars(self):
            return SimpleNamespace(all=lambda: [enabled_row])

    db = AsyncMock()
    db.execute = AsyncMock(return_value=_FakeResult())
    owner_names_spy = AsyncMock(side_effect=AssertionError("不应查询 owner_names"))
    member_counts_mock = AsyncMock(return_value={"sp-enabled": 6})

    monkeypatch.setattr(
        fs_share_access,
        "hydrate_acl_snapshot",
        AsyncMock(return_value={"spaces": {"sp-enabled": {"prefixes": {"": "read"}}}}),
    )
    monkeypatch.setattr(fs_team, "_owner_names", owner_names_spy)
    monkeypatch.setattr(fs_team, "_space_member_counts", member_counts_mock)

    result = await fs_team._load_recent_accessible_spaces(db, {"user_id": 7, "role": "user"})

    assert result == [
        {
            "id": "sp-enabled",
            "name": "启用空间",
            "slug": "enabled",
            "status": 1,
            "member_count": 6,
        }
    ]
    member_counts_mock.assert_awaited_once_with(db, [enabled_row])
    # SQL 仅筛选启用空间
    stmt_sql = str(db.execute.await_args.args[0]).lower()
    assert "ai_fs_share_spaces.status" in stmt_sql or "status" in stmt_sql


def test_team_recent_route_and_bounded_executor():
    from app.api.v1.endpoints import fs_team

    paths = {route.path for route in fs_team.router.routes}
    assert "/team-spaces/recent" in paths
    assert fs_team._TEAM_RECENT_EXECUTOR._max_workers == 4


@pytest.mark.asyncio
async def test_team_recent_refresh_bypasses_cache_and_updates_cached_entry(monkeypatch):
    from app.api.v1.endpoints import fs_team

    spaces = [
        {
            "id": "sp-brand",
            "name": "品牌内容中心",
            "slug": "brand",
            "status": 1,
            "member_count": 5,
        }
    ]
    monkeypatch.setattr(
        fs_team, "_load_recent_accessible_spaces", AsyncMock(return_value=spaces)
    )
    calls = {"count": 0}
    clock = {"now": 100.0}
    monkeypatch.setattr(fs_team.time, "monotonic", lambda: clock["now"])

    def fake_collect(scan_spaces, **kwargs):
        calls["count"] += 1
        return (
            [
                {
                    "space_id": "sp-brand",
                    "space_name": "品牌内容中心",
                    "name": f"v{calls['count']}.html",
                    "ref": f"team/sp-brand/v{calls['count']}.html",
                    "rel_path": f"v{calls['count']}.html",
                    "modified_at": "2026-12-27T07:00:00+08:00",
                }
            ],
            {"sp-brand": calls["count"]},
            False,
            calls["count"],
        )

    monkeypatch.setattr(fs_team, "collect_recent_team_files", fake_collect)
    user_info = {
        "user_id": 7,
        "role": "user",
        "fs_acl": {"spaces": {"sp-brand": {"owner": False, "prefixes": {"": "read"}}}},
    }

    # 1. 首次写入缓存（expires_at = 115.0）
    first = await fs_team.list_team_recent(
        limit=20, days=7, space_id=None, keyword=None, user_info=user_info, db=AsyncMock()
    )
    assert calls["count"] == 1
    assert first.data.items[0].name == "v1.html"

    # 2. 10 秒后未过期：refresh=False 命中缓存
    clock["now"] = 110.0
    cached = await fs_team.list_team_recent(
        limit=20,
        days=7,
        space_id=None,
        keyword=None,
        refresh=False,
        user_info=user_info,
        db=AsyncMock(),
    )
    assert calls["count"] == 1
    assert cached.data.items[0].name == "v1.html"

    # 3. 10 秒后 refresh=True：强制重扫，并把缓存过期时间刷新到 110 + 15 = 125.0
    refreshed = await fs_team.list_team_recent(
        limit=20,
        days=7,
        space_id=None,
        keyword=None,
        refresh=True,
        user_info=user_info,
        db=AsyncMock(),
    )
    assert calls["count"] == 2
    assert refreshed.data.items[0].name == "v2.html"
    assert refreshed.data.total == 2

    # 4. 20 秒时（原 TTL=115 已过，新 TTL=125 未过）：不传 refresh 命中刷新后的 v2.html
    clock["now"] = 120.0
    after_refresh = await fs_team.list_team_recent(
        limit=20, days=7, space_id=None, keyword=None, user_info=user_info, db=AsyncMock()
    )
    assert calls["count"] == 2
    assert after_refresh.data.items[0].name == "v2.html"


def test_team_recent_http_route_supports_refresh_query_param(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import fs_team
    from app.core.dependencies import require_api_key
    from app.core.orm import get_db_session

    spaces = [
        {
            "id": "sp-brand",
            "name": "品牌内容中心",
            "slug": "brand",
            "status": 1,
            "member_count": 3,
        }
    ]
    monkeypatch.setattr(
        fs_team, "_load_recent_accessible_spaces", AsyncMock(return_value=spaces)
    )
    calls = {"count": 0}

    def fake_collect(scan_spaces, **kwargs):
        calls["count"] += 1
        return (
            [
                {
                    "space_id": "sp-brand",
                    "space_name": "品牌内容中心",
                    "name": f"doc-{calls['count']}.md",
                    "ref": f"team/sp-brand/doc-{calls['count']}.md",
                    "rel_path": f"doc-{calls['count']}.md",
                    "modified_at": "2026-12-27T07:00:00+08:00",
                }
            ],
            {"sp-brand": 1},
            False,
            1,
        )

    monkeypatch.setattr(fs_team, "collect_recent_team_files", fake_collect)

    app = FastAPI()
    app.dependency_overrides[fs_team.hydrate_fs_acl] = lambda: None
    app.dependency_overrides[require_api_key] = lambda: {"user_id": 7, "role": "user"}
    app.dependency_overrides[get_db_session] = lambda: AsyncMock()
    app.include_router(fs_team.router, prefix="/api/v1/chat/fs")

    client = TestClient(app)
    r1 = client.get("/api/v1/chat/fs/team-spaces/recent")
    r2 = client.get("/api/v1/chat/fs/team-spaces/recent")
    r3 = client.get("/api/v1/chat/fs/team-spaces/recent?refresh=true")
    r4 = client.get("/api/v1/chat/fs/team-spaces/recent")

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 200
    assert r4.status_code == 200
    assert r1.json()["data"]["items"][0]["name"] == "doc-1.md"
    assert r2.json()["data"]["items"][0]["name"] == "doc-1.md"
    assert r3.json()["data"]["items"][0]["name"] == "doc-2.md"
    assert r4.json()["data"]["items"][0]["name"] == "doc-2.md"
    assert calls["count"] == 2


def test_team_recent_rate_limit_and_refresh_cooldown(monkeypatch):
    from fastapi import HTTPException

    from app.api.v1.endpoints import fs_team

    clock = {"now": 100.0}
    monkeypatch.setattr(fs_team.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(fs_team, "_TEAM_RECENT_RATE_LIMIT_PER_USER", 2)
    monkeypatch.setattr(fs_team, "_TEAM_RECENT_REFRESH_RATE_LIMIT_PER_USER", 5)

    fs_team._enforce_team_recent_rate_limit(701, refresh=False)
    fs_team._enforce_team_recent_rate_limit(701, refresh=False)
    with pytest.raises(HTTPException) as exc_info:
        fs_team._enforce_team_recent_rate_limit(701, refresh=False)
    assert exc_info.value.status_code == 429

    # refresh 有独立冷却；冷却内直接 429，冷却后允许。
    fs_team._enforce_team_recent_rate_limit(702, refresh=True)
    with pytest.raises(HTTPException) as cooldown:
        fs_team._enforce_team_recent_rate_limit(702, refresh=True)
    assert cooldown.value.status_code == 429
    assert "刷新" in str(cooldown.value.detail)
    clock["now"] += 1.1
    fs_team._enforce_team_recent_rate_limit(702, refresh=True)


@pytest.mark.asyncio
async def test_team_recent_single_flight_coalesces_same_scan(monkeypatch):
    from app.api.v1.endpoints import fs_team

    spaces = [
        {
            "id": "sp-brand",
            "name": "品牌内容中心",
            "slug": "brand",
            "status": 1,
            "member_count": 5,
        }
    ]
    monkeypatch.setattr(
        fs_team, "_load_recent_accessible_spaces", AsyncMock(return_value=spaces)
    )
    calls = {"count": 0}

    def fake_collect(scan_spaces, **kwargs):
        calls["count"] += 1
        import time as _time

        _time.sleep(0.1)
        return (
            [
                {
                    "space_id": "sp-brand",
                    "space_name": "品牌内容中心",
                    "name": "v.html",
                    "ref": "team/sp-brand/v.html",
                    "rel_path": "v.html",
                    "modified_at": "2026-12-27T07:00:00+08:00",
                }
            ],
            {"sp-brand": 1},
            False,
            1,
        )

    monkeypatch.setattr(fs_team, "collect_recent_team_files", fake_collect)
    user_info = {
        "user_id": 703,
        "role": "user",
        "fs_acl": {"spaces": {"sp-brand": {"owner": False, "prefixes": {"": "read"}}}},
    }

    results = await asyncio.gather(
        fs_team.list_team_recent(
            limit=20,
            days=7,
            space_id=None,
            keyword=None,
            user_info=user_info,
            db=AsyncMock(),
        ),
        fs_team.list_team_recent(
            limit=20,
            days=7,
            space_id=None,
            keyword=None,
            user_info=user_info,
            db=AsyncMock(),
        ),
    )

    assert calls["count"] == 1
    assert all(result.data.items[0].name == "v.html" for result in results)


@pytest.mark.asyncio
async def test_team_recent_returns_503_when_scan_slots_are_saturated(monkeypatch):
    from fastapi import HTTPException

    from app.api.v1.endpoints import fs_team

    monkeypatch.setattr(fs_team, "_TEAM_RECENT_MAX_CONCURRENT_SCANS", 1)
    monkeypatch.setattr(fs_team, "_TEAM_RECENT_SCAN_WAIT_TIMEOUT_SECONDS", 0.01)

    def fake_collect(scan_spaces, **kwargs):
        import time as _time

        _time.sleep(0.1)
        return ([], {}, False, 0)

    monkeypatch.setattr(fs_team, "collect_recent_team_files", fake_collect)

    async def run_one():
        return await fs_team._run_team_recent_scan(
            [],
            user_info={"user_id": 704},
            days=7,
            limit=20,
            space_id=None,
            keyword=None,
        )

    results = await asyncio.gather(run_one(), run_one(), return_exceptions=True)
    errors = [result for result in results if isinstance(result, BaseException)]
    assert [error.status_code for error in errors if isinstance(error, HTTPException)] == [503]


def test_team_recent_cache_limits_entries_per_user(monkeypatch):
    from app.api.v1.endpoints import fs_team

    monkeypatch.setattr(fs_team, "_TEAM_RECENT_MAX_CACHE_ENTRIES_PER_USER", 2)
    fs_team.clear_team_recent_cache()
    response = fs_team.TeamRecentResponse()
    for index in range(3):
        fs_team._set_cached_team_recent((801, "variant", index), response)

    assert len(fs_team._TEAM_RECENT_CACHE) == 2
    assert (801, "variant", 0) not in fs_team._TEAM_RECENT_CACHE
    assert (801, "variant", 1) in fs_team._TEAM_RECENT_CACHE
    assert (801, "variant", 2) in fs_team._TEAM_RECENT_CACHE
