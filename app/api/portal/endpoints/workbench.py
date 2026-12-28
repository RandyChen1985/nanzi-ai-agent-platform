from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.portal.endpoints.saved_reports import _get_user_role_ids as get_user_role_ids
from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.core.redis import get_redis
from app.schemas.response import StandardResponse
from app.services.workbench_home_service import WorkbenchHomeService
from app.services.workbench_personal_state_service import (
    FOCUS_ACTION_KINDS,
    MILESTONE_ACTION_KINDS,
    TODO_ACTION_KINDS,
    WorkbenchPersonalStateAction,
    WorkbenchPersonalStateConflictError,
    WorkbenchPersonalStateValidationError,
    _validated_widget_id,
    apply_personal_action,
    get_personal_state,
)
from app.services.workbench_layout_service import (
    MAX_REPORT_METRICS_BATCH,
    WorkbenchLayoutConflictError,
    WorkbenchLayoutService,
    WorkbenchLayoutStorageUnavailableError,
    WorkbenchLayoutValidationError,
    normalize_and_validate_layout,
)
from app.services.workbench_template_service import WorkbenchTemplateService


router = APIRouter()

PERSONAL_WIDGET_TYPES = frozenset({"notes", "focus_countdown"})
ALLOWED_ACTION_KINDS_BY_WIDGET_TYPE: Dict[str, frozenset[str]] = {
    "notes": frozenset(TODO_ACTION_KINDS),
    "focus_countdown": frozenset(MILESTONE_ACTION_KINDS | FOCUS_ACTION_KINDS),
}


def _find_personal_widget_type(layout: Dict[str, Any], widget_id: str) -> Optional[str]:
    for view in layout.get("views") or []:
        if not isinstance(view, dict):
            continue
        for widget in view.get("widgets") or []:
            if (
                isinstance(widget, dict)
                and widget.get("id") == widget_id
                and widget.get("type") in PERSONAL_WIDGET_TYPES
            ):
                return str(widget.get("type"))
    return None


async def _ensure_personal_widget_writable(
    db: AsyncSession, *, user_id: int, widget_id: str
) -> str:
    """只允许读写当前用户已保存布局中的个人卡片状态，避免任意 widget_id 探测或扩张 Redis。"""
    try:
        layout = await WorkbenchLayoutService.get_layout(db, user_id=user_id)
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if layout.get("storage_ready") is False:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="工作台布局存储暂时不可用，请稍后重试",
        )
    widget_type = _find_personal_widget_type(layout, widget_id)
    if widget_type is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="工作台组件不存在或已被移除",
        )
    return widget_type


class WorkbenchLayoutSavePayload(BaseModel):
    active_view_id: Optional[str] = Field(default=None, max_length=64)
    default_view_id: Optional[str] = Field(default=None, max_length=64)
    views: List[Dict[str, Any]] = Field(default_factory=list)
    # 加载时拿到的 revision；旧客户端未传时默认 0，只能保存尚无修订记录的首次布局。
    revision: int = Field(default=0, ge=0)


class WorkbenchReportMetricsPayload(BaseModel):
    report_ids: List[str] = Field(default_factory=list, max_length=MAX_REPORT_METRICS_BATCH)


class WorkbenchTemplateSavePayload(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    widgets: List[Dict[str, Any]] = Field(default_factory=list)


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
    try:
        data = await WorkbenchLayoutService.get_layout(db, user_id=user_id)
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return StandardResponse(data=data)


@router.put("/layout", response_model=StandardResponse[Dict[str, Any]], summary="保存工作台自定义布局")
async def save_workbench_layout(
    payload: WorkbenchLayoutSavePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    # 区分“字段没传”(None => 服务端保留旧固定值) 与“显式传 null”(清空固定视图)。
    # 现有前端为了向后兼容发空字符串；这里让 REST 字段的 nullable 语义也成立。
    default_view_id = payload.default_view_id
    if "default_view_id" in payload.model_fields_set and payload.default_view_id is None:
        default_view_id = ""
    try:
        data = await WorkbenchLayoutService.save_layout(
            db,
            user_id=user_id,
            views=payload.views,
            active_view_id=payload.active_view_id,
            default_view_id=default_view_id,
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


@router.post(
    "/layout/validate",
    response_model=StandardResponse[Dict[str, Any]],
    summary="校验并清洗导入的工作台布局 JSON（不落库）",
)
async def validate_workbench_layout_payload(
    payload: WorkbenchLayoutSavePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    # 导入的备份文件可能来自手工编辑；必须复用服务端布局白名单归一化，不能只做
    # 前端浅层结构校验，否则畸形 config 会直接进入渲染树。
    del user_info
    try:
        normalized = normalize_and_validate_layout(
            views=payload.views,
            active_view_id=payload.active_view_id,
            default_view_id=payload.default_view_id,
        )
    except WorkbenchLayoutValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return StandardResponse(data=normalized)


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
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return StandardResponse(data=data)


@router.get(
    "/templates",
    response_model=StandardResponse[Dict[str, Any]],
    summary="获取我的工作台模板",
)
async def get_workbench_templates(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    data = await WorkbenchTemplateService.list_templates(db, user_id=user_id)
    return StandardResponse(data=data)


@router.post(
    "/templates",
    response_model=StandardResponse[Dict[str, Any]],
    summary="把当前视图保存为我的工作台模板",
)
async def save_workbench_template(
    payload: WorkbenchTemplateSavePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    try:
        data = await WorkbenchTemplateService.create_template(
            db,
            user_id=user_id,
            name=payload.name,
            widgets=payload.widgets,
        )
    except WorkbenchLayoutValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return StandardResponse(data=data)


@router.delete(
    "/templates/{template_id}",
    response_model=StandardResponse[Dict[str, Any]],
    summary="删除我的工作台模板",
)
async def delete_workbench_template(
    template_id: int,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    try:
        deleted = await WorkbenchTemplateService.delete_template(
            db, user_id=user_id, template_id=template_id
        )
    except WorkbenchLayoutStorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="模板不存在")
    return StandardResponse(data={"deleted": True, "id": template_id})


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


async def _get_personal_state_redis():
    try:
        redis = await get_redis()
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="工作台个人数据存储暂时不可用，请稍后重试",
        ) from exc
    if redis is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="工作台个人数据存储暂时不可用，请稍后重试",
        )
    return redis


@router.get(
    "/personal-state",
    response_model=StandardResponse[Dict[str, Any]],
    summary="获取工作台个人待办、里程碑与专注状态",
)
async def get_workbench_personal_state(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
    widget_id: str = Query(
        ...,
        min_length=1,
        max_length=64,
        description="工作台组件 ID（只传组件 ID，用户 ID 取自当前登录态）",
    ),
):
    user_id = int(user_info["user_id"])
    try:
        clean_widget_id = _validated_widget_id(widget_id)
    except WorkbenchPersonalStateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await _ensure_personal_widget_writable(db, user_id=user_id, widget_id=clean_widget_id)
    redis = await _get_personal_state_redis()
    try:
        data = await get_personal_state(
            redis, user_id=user_id, widget_id=clean_widget_id
        )
    except WorkbenchPersonalStateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="工作台个人数据存储暂时不可用，请稍后重试",
        ) from exc
    return StandardResponse(data=data)


@router.post(
    "/personal-state/actions",
    response_model=StandardResponse[Dict[str, Any]],
    summary="修改工作台个人待办、里程碑或专注状态",
)
async def apply_workbench_personal_state_action(
    payload: WorkbenchPersonalStateAction,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    try:
        clean_widget_id = _validated_widget_id(payload.widget_id)
    except WorkbenchPersonalStateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    widget_type = await _ensure_personal_widget_writable(
        db, user_id=user_id, widget_id=clean_widget_id
    )
    allowed_kinds = ALLOWED_ACTION_KINDS_BY_WIDGET_TYPE.get(widget_type, frozenset())
    if payload.kind not in allowed_kinds:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该工作台组件不支持此操作",
        )
    redis = await _get_personal_state_redis()
    try:
        data = await apply_personal_action(
            redis, user_id=user_id, action=payload
        )
    except WorkbenchPersonalStateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except WorkbenchPersonalStateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="工作台个人数据存储暂时不可用，请稍后重试",
        ) from exc
    return StandardResponse(data=data)
