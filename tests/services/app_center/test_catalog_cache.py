"""catalog Redis 短 TTL 缓存：命中跳过读库、写路径失效。"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.services.app_center.catalog import AppRecord, get_app_record_from_db, reset_registry_for_tests

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _reset():
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


@pytest.mark.asyncio
async def test_get_app_record_uses_redis_cache(monkeypatch):
    """FORCE_MEMORY 关掉后：缓存命中则不打 DB。"""
    from app.services.app_center import catalog as catalog_mod

    catalog_mod._FORCE_MEMORY_ONLY = False
    monkeypatch.delenv("APP_CENTER_EXPENSE_AGENT_ID", raising=False)
    monkeypatch.delenv("APP_CENTER_BOUND_AGENT_EXPENSE", raising=False)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_EXPENSE_AGENT_ID",
        None,
        raising=False,
    )
    monkeypatch.setattr(
        "app.services.app_center.catalog._env_bound_agent_id",
        lambda _app_id: None,
    )
    cached = {
        "app_id": "expense",
        "name": "费用分析",
        "path": "/dashboard/apps/expense",
        "runtime_enabled": True,
        "bound_agent_id": "agt_cached",
        "listing_status": "published",
        "keywords": [],
        "capabilities": [],
        "bound_event_topics": [],
        "api_key_enabled": False,
        "invoke_timeout_seconds": 25,
        "sort_order": 20,
        "app_type": "internal",
    }
    fetch = AsyncMock(side_effect=AssertionError("should not hit DB"))
    monkeypatch.setattr(
        "app.services.app_center.catalog_cache.get_cached_catalog_dict",
        AsyncMock(return_value=cached),
    )
    monkeypatch.setattr(
        "app.services.app_center.catalog_store.fetch_row_by_app_id",
        fetch,
    )
    rec = await get_app_record_from_db("expense")
    assert rec is not None
    assert rec.bound_agent_id == "agt_cached"
    fetch.assert_not_awaited()
    catalog_mod._FORCE_MEMORY_ONLY = True


@pytest.mark.asyncio
async def test_invalidate_catalog_cache_deletes_and_publishes(monkeypatch):
    redis = AsyncMock()
    redis.delete = AsyncMock()
    redis.publish = AsyncMock()
    monkeypatch.setattr(
        "app.core.redis.get_redis",
        AsyncMock(return_value=redis),
    )
    from app.services.app_center.catalog_cache import (
        INVALIDATE_CHANNEL,
        invalidate_catalog_cache,
    )

    await invalidate_catalog_cache("expense")
    redis.delete.assert_awaited()
    redis.publish.assert_awaited_with(INVALIDATE_CHANNEL, "expense")
