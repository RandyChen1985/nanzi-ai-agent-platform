"""多实例 catalog 短 TTL 缓存（Redis）；写路径显式失效。"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

CACHE_KEY_PREFIX = "app_center:catalog:"
INVALIDATE_CHANNEL = "app_center:catalog:invalidate"
DEFAULT_TTL_SECONDS = 8


def _ttl() -> int:
    try:
        from app.core.config import settings

        raw = getattr(settings, "APP_CENTER_CATALOG_CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS)
        value = int(raw if raw is not None else DEFAULT_TTL_SECONDS)
        return value if value > 0 else DEFAULT_TTL_SECONDS
    except Exception:  # noqa: BLE001
        return DEFAULT_TTL_SECONDS


def _key(app_id: str) -> str:
    return f"{CACHE_KEY_PREFIX}{(app_id or '').strip()}"


async def get_cached_catalog_dict(app_id: str) -> Optional[Dict[str, Any]]:
    key = (app_id or "").strip()
    if not key:
        return None
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return None
        raw = await redis.get(_key(key))
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("app_center catalog cache get skip: %s", exc)
        return None


async def set_cached_catalog_dict(app_id: str, payload: Dict[str, Any]) -> None:
    key = (app_id or "").strip()
    if not key or not payload:
        return
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        await redis.set(
            _key(key),
            json.dumps(payload, ensure_ascii=False),
            ex=_ttl(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("app_center catalog cache set skip: %s", exc)


async def invalidate_catalog_cache(app_id: str) -> None:
    """删缓存键，并 Pub/Sub 通知其他实例（订阅方可再删；短 TTL 兜底）。"""
    key = (app_id or "").strip()
    if not key:
        return
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        await redis.delete(_key(key))
        try:
            await redis.publish(INVALIDATE_CHANNEL, key)
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        logger.debug("app_center catalog cache invalidate skip: %s", exc)
