"""P1：Redis 不可用时本进程技能/权限缓存仍必须失效；并发查库旧值不能回写。

覆盖三处：
1. ``bump_skill_access_cache_version`` 在 Redis 不可用/``incr`` 抛错时也要清本地三份缓存；
2. ``PermissionService.purge_all_permission_cache`` 不能因为拿不到 Redis 就提前 return，
   跳过进程内的禁用技能/管理员/技能发现缓存；
3. ``policy`` 并发查库：查库期间缓存被清过，旧结果不得回写覆盖新值（epoch 守卫）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.ai.skills import policy

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _clean_policy_cache():
    policy.clear_forbidden_skill_cache()
    yield
    policy.clear_forbidden_skill_cache()


class _BrokenRedis:
    async def incr(self, *_args, **_kwargs):
        raise RuntimeError("redis down")


@pytest.mark.asyncio
async def test_bump_clears_local_cache_when_redis_incr_fails():
    policy.remember_forbidden_skill_ids(7, {"secret"})
    assert policy.get_cached_forbidden_skill_ids(7) == frozenset({"secret"})

    await policy.bump_skill_access_cache_version(redis=_BrokenRedis())

    assert policy.get_cached_forbidden_skill_ids(7) is None


@pytest.mark.asyncio
async def test_bump_clears_local_cache_when_redis_client_missing(monkeypatch):
    policy.remember_forbidden_skill_ids(7, {"secret"})
    monkeypatch.setattr("app.core.redis.redis_client", None)

    await policy.bump_skill_access_cache_version()

    assert policy.get_cached_forbidden_skill_ids(7) is None


@pytest.mark.asyncio
async def test_purge_clears_local_cache_when_redis_unavailable():
    from app.services.permission_service import PermissionService

    policy.remember_forbidden_skill_ids(7, {"secret"})
    with patch(
        "app.services.permission_service.get_redis", AsyncMock(return_value=None)
    ):
        deleted = await PermissionService.purge_all_permission_cache()

    assert deleted == 0
    assert policy.get_cached_forbidden_skill_ids(7) is None


@pytest.mark.asyncio
async def test_purge_clears_local_cache_when_redis_raises():
    from app.services.permission_service import PermissionService

    policy.remember_forbidden_skill_ids(7, {"secret"})
    with patch(
        "app.services.permission_service.get_redis",
        AsyncMock(side_effect=RuntimeError("redis down")),
    ):
        deleted = await PermissionService.purge_all_permission_cache()

    assert deleted == 0
    assert policy.get_cached_forbidden_skill_ids(7) is None


@pytest.mark.asyncio
async def test_get_redis_failure_returns_none_instead_of_raising():
    from app.services.permission_service import PermissionService

    service = PermissionService(AsyncMock())
    with patch(
        "app.services.permission_service.get_redis",
        AsyncMock(side_effect=RuntimeError("redis down")),
    ):
        assert await service._get_redis() is None


@pytest.mark.asyncio
async def test_purge_deletes_redis_keys_before_bumping_skill_cache_version(monkeypatch):
    """否则其它 Worker 对齐新版本后仍会读到尚未删完的旧 v7 权限并回填缓存。"""
    from app.services.permission_service import PermissionService

    order: list[str] = []

    class _Redis:
        def scan_iter(self, match=None, count=None):
            async def _gen():
                if "permissions" in str(match):
                    yield "sys:auth:permissions:v7:user:7:agent:-"

            return _gen()

        async def delete(self, _key):
            order.append("delete")
            return 1

    async def _bump(*_args, **_kwargs):
        order.append("bump")

    monkeypatch.setattr(
        "app.services.permission_service.get_redis",
        AsyncMock(return_value=_Redis()),
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.bump_skill_access_cache_version", _bump
    )

    await PermissionService.purge_all_permission_cache()

    assert order
    assert order[-1] == "bump"
    assert "delete" in order


@pytest.mark.asyncio
async def test_stale_concurrent_query_does_not_overwrite_refreshed_cache(monkeypatch):
    """查库 await 期间权限变更清了缓存并写入新值 → 旧查询结果不得回写。"""
    started = asyncio.Event()
    release = asyncio.Event()

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    class _FakePermissionService:
        def __init__(self, _session):
            pass

        async def get_user_permissions(self, _uid, _agent_id=None):
            started.set()
            await release.wait()
            return SimpleNamespace(
                roles=set(),
                permissions=SimpleNamespace(forbidden_skills=["stale"]),
            )

    monkeypatch.setattr("app.core.orm.AsyncSessionLocal", lambda: _Session())
    monkeypatch.setattr(
        "app.services.permission_service.PermissionService", _FakePermissionService
    )

    task = asyncio.create_task(policy._load_forbidden_skill_ids(7, None))
    await asyncio.wait_for(started.wait(), timeout=2)
    # 模拟另一个请求在旧查询 await 期间完成了权限变更与缓存刷新
    policy.clear_forbidden_skill_cache()
    policy.remember_forbidden_skill_ids(7, {"fresh"})
    release.set()

    forbidden, resolved = await asyncio.wait_for(task, timeout=2)

    assert resolved is True
    assert forbidden == {"stale"}  # 当次返回值就是这次查询得到的集合
    assert policy.get_cached_forbidden_skill_ids(7) == frozenset({"fresh"})


@pytest.mark.asyncio
async def test_stable_uses_current_resolution_even_when_epoch_drops_cache_write(monkeypatch):
    """成功查询因并发清缓存被 epoch 守卫丢弃回写时，stable 不能误判失败沿用旧值。"""
    started = asyncio.Event()
    release = asyncio.Event()

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *args):
            return False

    class _FakePermissionService:
        def __init__(self, _session):
            pass

        async def get_user_permissions(self, _uid, _agent_id=None):
            started.set()
            await release.wait()
            return SimpleNamespace(
                roles=set(),
                permissions=SimpleNamespace(forbidden_skills=["new"]),
            )

    monkeypatch.setattr("app.core.orm.AsyncSessionLocal", lambda: _Session())
    monkeypatch.setattr(
        "app.services.permission_service.PermissionService", _FakePermissionService
    )
    policy.clear_forbidden_skill_cache()
    policy.remember_forbidden_skill_ids(7, {"old"})

    task = asyncio.create_task(policy.get_forbidden_skill_ids_stable(7))
    await asyncio.wait_for(started.wait(), timeout=2)
    # 并发权限变更：清缓存后写入另一个新值；本次查询的成功结果因 epoch 已变而不回写。
    policy.clear_forbidden_skill_cache()
    policy.remember_forbidden_skill_ids(7, {"fresh"})
    release.set()

    result = await asyncio.wait_for(task, timeout=2)

    assert result == {"new"}, "stable 本次真实查询成功，应使用当次结果，而不是旧缓存/旧值"
    assert policy.get_cached_forbidden_skill_ids(7) == frozenset({"fresh"})
    policy.clear_forbidden_skill_cache()
