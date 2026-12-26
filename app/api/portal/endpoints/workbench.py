from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.portal.endpoints.saved_reports import _get_user_role_ids as get_user_role_ids
from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.schemas.response import StandardResponse
from app.services.workbench_home_service import WorkbenchHomeService
from app.services.workbench_layout_service import (
    MAX_REPORT_METRICS_BATCH,
    WorkbenchLayoutConflictError,
    WorkbenchLayoutService,
    WorkbenchLayoutStorageUnavailableError,
    WorkbenchLayoutValidationError,
)


router = APIRouter()


class WorkbenchLayoutSavePayload(BaseModel):
    active_view_id: Optional[str] = Field(default=None, max_length=64)
    views: List[Dict[str, Any]] = Field(default_factory=list)
    # 加载时拿到的 revision；旧客户端未传时默认 0，只能保存尚无修订记录的首次布局。
    revision: int = Field(default=0, ge=0)


class WorkbenchReportMetricsPayload(BaseModel):
    report_ids: List[str] = Field(default_factory=list, max_length=MAX_REPORT_METRICS_BATCH)


@router.get("/home", response_model=StandardResponse[Dict[str, Any]], summary="获取个人业务工作台")
async def get_workbench_home(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    role_ids = await get_user_role_ids(db, user_id)
    payload = await WorkbenchHomeService.build(
        db,
        user_id=user_id,
        role_ids=role_ids,
        user=user_info,
    )
    return StandardResponse(data=payload)


@router.get("/layout", response_model=StandardResponse[Dict[str, Any]], summary="获取工作台自定义布局")
async def get_workbench_layout(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    data = await WorkbenchLayoutService.get_layout(db, user_id=user_id)
    return StandardResponse(data=data)


@router.put("/layout", response_model=StandardResponse[Dict[str, Any]], summary="保存工作台自定义布局")
async def save_workbench_layout(
    payload: WorkbenchLayoutSavePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    try:
        data = await WorkbenchLayoutService.save_layout(
            db,
            user_id=user_id,
            views=payload.views,
            active_view_id=payload.active_view_id,
            expected_revision=payload.revision,
        )
    except WorkbenchLayoutValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except WorkbenchLayoutConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return StandardResponse(data=data)


@router.delete("/layout", response_model=StandardResponse[Dict[str, Any]], summary="重置工作台为默认布局")
async def reset_workbench_layout(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
    revision: int = Query(default=0, ge=0),
):
    user_id = int(user_info["user_id"])
    try:
        data = await WorkbenchLayoutService.reset_layout(
            db, user_id=user_id, expected_revision=revision
        )
    except WorkbenchLayoutConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return StandardResponse(data=data)


@router.post(
    "/widgets/report-metrics",
    response_model=StandardResponse[Dict[str, Any]],
    summary="批量获取工作台固化报表指标快照",
)
async def get_workbench_report_metrics(
    payload: WorkbenchReportMetricsPayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    role_ids = await get_user_role_ids(db, user_id)
    items = await WorkbenchLayoutService.fetch_report_metrics(
        db,
        user_id=user_id,
        role_ids=role_ids,
        report_ids=payload.report_ids,
    )
    return StandardResponse(data={"items": items})
