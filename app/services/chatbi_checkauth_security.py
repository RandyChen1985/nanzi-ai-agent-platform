"""ChatBI sql/checkauth 入口安全：鉴权、限流与反枚举。"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import Header, HTTPException, Request, Response, status

from app.core.config import get_settings
from app.core.dependencies import require_api_key
from app.core.rate_limit import RateLimitUnavailableError, hit_rate_limit
from app.services.auth_service import AuthService

logger = logging.getLogger(__name__)

CHECKAUTH_DENY_MESSAGE = "权限校验未通过"
CHECKAUTH_RATE_LIMIT_MESSAGE = "请求过于频繁，请稍后再试"
RATE_LIMIT_KEY_PREFIX = "chatbi:checkauth:"


def checkauth_require_auth_enabled() -> bool:
    return bool(get_settings().CHATBI_CHECKAUTH_REQUIRE_AUTH)


async def enforce_chatbi_checkauth_rate_limit(client_source: Optional[str]) -> None:
    """无 API Key 兼容模式：严格限流，Redis 不可用时 fail-closed。"""
    limit = int(get_settings().CHATBI_CHECKAUTH_RATE_LIMIT_PER_MINUTE or 0)
    if limit <= 0:
        return
    key = f"{RATE_LIMIT_KEY_PREFIX}{client_source or 'unknown'}"
    try:
        if await hit_rate_limit(key, limit, fail_closed=True):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=CHECKAUTH_RATE_LIMIT_MESSAGE,
            )
    except RateLimitUnavailableError as exc:
        logger.warning("ChatBI checkauth 限流后端不可用: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服务暂不可用，请稍后再试",
        ) from exc


def assert_checkauth_subject_allowed(caller: Optional[Dict[str, Any]], username: str) -> None:
    """要求鉴权时：非管理员只能校验自己的 username。"""
    if not checkauth_require_auth_enabled() or not caller:
        return
    if str(caller.get("role") or "").strip().lower() == "admin":
        return
    wanted = (username or "").strip()
    own = str(caller.get("user_name") or "").strip()
    if not wanted or wanted != own:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=CHECKAUTH_DENY_MESSAGE,
        )


def deny_checkauth_uniformly() -> None:
    """用户不存在、无权限或越权时统一响应，避免枚举账号。"""
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=CHECKAUTH_DENY_MESSAGE,
    )


async def chatbi_checkauth_gate(
    request: Request,
    response: Response,
    api_key_header: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> Optional[Dict[str, Any]]:
    if checkauth_require_auth_enabled():
        return await require_api_key(
            request,
            response,
            api_key_header=api_key_header,
            authorization=authorization,
        )
    client_source = AuthService.resolve_rate_limit_source(request)
    await enforce_chatbi_checkauth_rate_limit(client_source)
    return None