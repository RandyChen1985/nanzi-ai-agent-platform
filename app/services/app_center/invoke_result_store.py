"""通道② invoke 结果短存（Redis + 进程内回退）。

GET 轮询读此存储；DB ``ai_app_executions`` 仍作历史列表权威行。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

RESULT_KEY_PREFIX = "app_center:invoke_result:"
DEFAULT_TTL_SECONDS = 3600

_MEMORY: Dict[str, Dict[str, Any]] = {}


def _ttl() -> int:
    try:
        from app.core.config import settings

        raw = getattr(settings, "APP_CENTER_INVOKE_RESULT_TTL_SECONDS", DEFAULT_TTL_SECONDS)
        value = int(raw if raw is not None else DEFAULT_TTL_SECONDS)
        return value if value > 0 else DEFAULT_TTL_SECONDS
    except Exception:  # noqa: BLE001
        return DEFAULT_TTL_SECONDS


def _key(execution_id: str) -> str:
    return f"{RESULT_KEY_PREFIX}{(execution_id or '').strip()}"


def clear_memory_for_tests() -> None:
    _MEMORY.clear()


async def put_invoke_result(execution_id: str, payload: Dict[str, Any]) -> None:
    eid = (execution_id or "").strip()
    if not eid:
        return
    body = dict(payload or {})
    body["execution_id"] = eid
    _MEMORY[eid] = body
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        await redis.set(_key(eid), json.dumps(body, ensure_ascii=False), ex=_ttl())
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center invoke result redis put failed: %s", exc)


async def get_invoke_result_payload(execution_id: str) -> Optional[Dict[str, Any]]:
    eid = (execution_id or "").strip()
    if not eid:
        return None
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if redis:
            raw = await redis.get(_key(eid))
            if raw:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")
                data = json.loads(raw)
                if isinstance(data, dict):
                    _MEMORY[eid] = data
                    return data
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center invoke result redis get failed: %s", exc)
    mem = _MEMORY.get(eid)
    return dict(mem) if mem else None
