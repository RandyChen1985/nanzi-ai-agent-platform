"""picc 集成访问门 · Ecology10（代持凭证，不暴露 E10 secret/token）。"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.portal.deps_integration import require_picc_integration
from app.core.orm import get_db_session
from app.services.ecology10_runtime import (
    Ecology10AccessError,
    fetch_business_detail_for_integration,
    fetch_todos_for_integration,
    integration_status,
)

router = APIRouter()


def _raise_access(exc: Ecology10AccessError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/status", summary="Ecology10 集成访问门状态")
async def get_ecology10_status(
    _producer_user_id: int = Depends(require_picc_integration),
    db: AsyncSession = Depends(get_db_session, scope="function"),
    probe_token: bool = Query(
        True,
        description="是否尝试换取 accessToken 以验证连通",
    ),
) -> dict[str, Any]:
    return await integration_status(db, probe_token=probe_token)


@router.get(
    "/workflows/{request_id}",
    summary="拉取组装后的流程业务详情",
)
async def get_ecology10_workflow_detail(
    request_id: str,
    userid: Optional[str] = Query(
        None,
        description="可选，覆盖插件默认 default_userid",
    ),
    _producer_user_id: int = Depends(require_picc_integration),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    try:
        return await fetch_business_detail_for_integration(
            db,
            request_id,
            userid=userid,
        )
    except Ecology10AccessError as exc:
        _raise_access(exc)
        raise  # pragma: no cover


@router.get("/todos", summary="拉取默认操作人的 Ecology10 待办列表")
async def get_ecology10_todos(
    userid: Optional[str] = Query(
        None,
        description="可选，覆盖插件默认 default_userid",
    ),
    page_size: int = Query(100, ge=1, le=200),
    max_pages: int = Query(50, ge=1, le=200),
    _producer_user_id: int = Depends(require_picc_integration),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> dict[str, Any]:
    try:
        return await fetch_todos_for_integration(
            db,
            userid=userid,
            page_size=page_size,
            max_pages=max_pages,
        )
    except Ecology10AccessError as exc:
        _raise_access(exc)
        raise  # pragma: no cover
