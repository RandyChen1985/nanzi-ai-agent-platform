"""picc / 集成侧共用鉴权：只认 ``PICC_INTEGRATION_API_KEY``。"""

from __future__ import annotations

import hmac
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.orm import get_db_session
from app.services.auth_service import AuthService


async def require_picc_integration(
    request: Request,
    api_key_header: Optional[str] = Header(default=None, alias="X-API-Key"),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> int:
    """只认头里的集成 Key，解析出的用户即 producer_user_id。"""
    configured = (get_settings().PICC_INTEGRATION_API_KEY or "").strip()
    if not configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PICC 集成预审未配置",
        )

    api_key = (api_key_header or "").strip()
    if not api_key:
        if request.cookies.get("portal_session") or request.cookies.get("embed_session"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="须使用集成 API Key",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API Key",
        )

    user_info = await AuthService.verify_api_key(api_key, db)
    if not user_info:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API Key",
        )

    if not hmac.compare_digest(api_key, configured):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="须使用集成 API Key",
        )

    try:
        return int(user_info["user_id"])
    except (KeyError, TypeError, ValueError) as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid User ID",
        ) from err
