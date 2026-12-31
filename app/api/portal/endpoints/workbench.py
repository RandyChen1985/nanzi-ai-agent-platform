import inspect
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError, ProgrammingError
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
    cache_personal_widget_layout_types,
    cache_personal_widget_layout_types_with_status,
    get_cached_personal_widget_layout_snapshot,
    get_personal_state,
    invalidate_personal_widget_layout_cache,
)
from app.services.workbench_layout_service import (
    MAX_REPORT_METRICS_BATCH,
    WorkbenchLayoutConflictError,
    WorkbenchLayoutService,
    WorkbenchLayoutStorageUnavailableError,
    WorkbenchLayoutValidationError,
    normalize_and_validate_layout,
    personal_widget_types_from_views,
    pop_deferred_personal_actions,
    run_deferred_personal_actions_now,
)
from app.services.workbench_template_service import WorkbenchTemplateService
from app.services.workbench_view_share_service import (
    WorkbenchViewShareConflictError,
    WorkbenchViewShareNotFoundError,
    WorkbenchViewSharePermissionError,
    WorkbenchViewShareStorageUnavailableError,
    WorkbenchViewShareValidationError,
    accept_view_share as accept_workbench_view_share,
    create_view_share as create_workbench_view_share,
    list_received_shares as list_workbench_view_share_received,
    list_sent_shares as list_workbench_view_share_sent,
    preview_share_targets as preview_workbench_view_share_targets,
    search_share_targets as search_workbench_view_share_targets,
    share_summary as get_workbench_view_share_summary,
)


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
    db: AsyncSession, *, user_id: int, widget_id: str, redis: Any = None
) -> str:
    """只允许读写当前用户已保存布局中的个人卡片状态，避免任意 widget_id 探测或扩张 Redis。"""
    if redis is not None:
        cached_snapshot = await get_cached_personal_widget_layout_snapshot(
            redis, user_id
        )
        if cached_snapshot is not None:
            cached_widget_type = cached_snapshot.widget_types.get(widget_id)
            if cached_widget_type is not None:
                return cached_widget_type
            # 缓存里没有该 id：可能是新保存的卡片（其他 worker 尚未刷新缓存），
            # 回源 DB 确认，避免误报 404；确认后再把最新映射写回缓存。
    async def _load_layout_from_db(*, refresh: bool = False) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {
            "user_id": user_id,
            "include_state_version": True,
        }
        if refresh:
            get_layout_fn = WorkbenchLayoutService.get_layout
            supports_refresh = True
            try:
                sig = inspect.signature(get_layout_fn)
            except (TypeError, ValueError):
                sig = None
            if sig is not None:
                params = sig.parameters
                has_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                )
                supports_refresh = has_var_kw or "refresh" in params
            if supports_refresh:
                kwargs["refresh"] = True
        try:
            # 携带内部布局版本：只用于回填缓存时的单调比较，不返回给前端。
            loaded = await WorkbenchLayoutService.get_layout(db, **kwargs)
        except WorkbenchLayoutStorageUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        if loaded.get("storage_ready") is False:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="工作台布局存储暂时不可用，请稍后重试",
            )
        return loaded

    layout = await _load_layout_from_db(refresh=False)
    widget_type = _find_personal_widget_type(layout, widget_id)
    state_version = layout.get("_layout_state_version")
    if redis is not None:
        if state_version is not None:
            write_status = await cache_personal_widget_layout_types_with_status(
                redis,
                user_id,
                personal_widget_types_from_views(layout.get("views") or []),
                version=state_version,
            )
            if write_status == "stale":
                # 读到的数据库快照已落后于高水位版本；先尝试直接读缓存中的最新完整快照。
                latest_snapshot = await get_cached_personal_widget_layout_snapshot(
                    redis, user_id
                )
                if latest_snapshot is not None:
                    widget_type = latest_snapshot.widget_types.get(widget_id)
                else:
                    # 高水位版本已前进但缓存缺失/已过期：绝不能沿用旧 DB 快照误放行已移除的卡片。
                    # 先回滚旧事务（关闭 MySQL InnoDB 旧 ReadView 并清空 SQLAlchemy Identity Map），
                    # 再强制回源读取最新 DB 快照做版本门控判定。
                    rollback = getattr(db, "rollback", None)
                    if callable(rollback):
                        rollback_result = rollback()
                        if inspect.isawaitable(rollback_result):
                            await rollback_result
                    refreshed_layout = await _load_layout_from_db(refresh=True)
                    widget_type = _find_personal_widget_type(refreshed_layout, widget_id)
                    refreshed_version = refreshed_layout.get("_layout_state_version")
                    if refreshed_version is not None:
                        retry_status = await cache_personal_widget_layout_types_with_status(
                            redis,
                            user_id,
                            personal_widget_types_from_views(
                                refreshed_layout.get("views") or []
                            ),
                            version=refreshed_version,
                        )
                        if retry_status != "written":
                            if retry_status == "stale":
                                retry_snapshot = await get_cached_personal_widget_layout_snapshot(
                                    redis, user_id
                                )
                                if retry_snapshot is not None:
                                    widget_type = retry_snapshot.widget_types.get(widget_id)
                                else:
                                    raise HTTPException(
                                        status_code=status.HTTP_409_CONFLICT,
                                        detail="工作台布局刚发生变更，请刷新后重试",
                                    )
                            else:
                                # 首次已确认落后于高水位，二次回填若遇 Redis 瞬断（unavailable）
                                # 不得穿透旧快照放行已删除卡片，统一报 503 要求稍后重试。
                                raise HTTPException(
                                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                    detail="工作台布局状态校验暂时不可用，请稍后重试",
                                )
                    elif refreshed_layout.get("customized") is False:
                        await invalidate_personal_widget_layout_cache(redis, user_id)
        elif layout.get("customized") is False:
            # 布局行已重置删除时清理可能残留的旧归属缓存，避免重置失败回写导致脏缓存长期生效。
            await invalidate_personal_widget_layout_cache(redis, user_id)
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


class WorkbenchViewShareTargetScopePayload(BaseModel):
    user_ids: List[int] = Field(default_factory=list)
    department_ids: List[int] = Field(default_factory=list)
    role_ids: List[int] = Field(default_factory=list)


class WorkbenchViewShareCreatePayload(WorkbenchViewShareTargetScopePayload):
    view_id: str = Field(min_length=1, max_length=64)
    message: Optional[str] = Field(default=None, max_length=120)


class WorkbenchViewShareAcceptPayload(BaseModel):
    name: Optional[str] = Field(default=None, max_length=32)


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
        deferred_actions = pop_deferred_personal_actions(db)
        if hasattr(db, "commit"):
            await db.commit()
        if deferred_actions:
            await run_deferred_personal_actions_now(deferred_actions)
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
        deferred_actions = pop_deferred_personal_actions(db)
        if hasattr(db, "commit"):
            await db.commit()
        if deferred_actions:
            await run_deferred_personal_actions_now(deferred_actions)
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
    except WorkbenchLayoutConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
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
    template_id: int = Path(..., ge=1, le=9223372036854775807),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    user_id = int(user_info["user_id"])
    try:
        deleted = await WorkbenchTemplateService.delete_template(
            db, user_id=user_id, template_id=template_id
        )
    except WorkbenchLayoutConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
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


async def _try_get_personal_state_redis():
    """仅用于归属校验缓存：Redis 不可用时返回 None，由调用方回退 DB 后统一报 503。"""
    try:
        return await get_redis()
    except RedisError:
        return None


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
    redis = await _try_get_personal_state_redis()
    await _ensure_personal_widget_writable(
        db, user_id=user_id, widget_id=clean_widget_id, redis=redis
    )
    if redis is None:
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
    redis = await _try_get_personal_state_redis()
    widget_type = await _ensure_personal_widget_writable(
        db, user_id=user_id, widget_id=clean_widget_id, redis=redis
    )
    allowed_kinds = ALLOWED_ACTION_KINDS_BY_WIDGET_TYPE.get(widget_type, frozenset())
    if payload.kind not in allowed_kinds:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该工作台组件不支持此操作",
        )
    if redis is None:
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


# ==================== 工作台视图分享 ====================


def _is_view_share_column_missing_error(exc: Exception) -> bool:
    message = str(exc).lower()
    # MySQL 的缺列报错不会带表名（Unknown column 'xxx' in 'field list'），
    # 只能按 SQL 方言的固定措辞识别；PG 才带 column ... does not exist。
    return (
        "unknown column" in message
        or "no such column" in message
        or (
            "portal_workbench_view_share" in message
            and "column" in message
            and "does not exist" in message
        )
    )


def _is_view_share_table_missing_error(exc: Exception) -> bool:
    if _is_view_share_column_missing_error(exc):
        return False
    message = str(exc).lower()
    if "column" in message:
        return False
    return "portal_workbench_view_share" in message and any(
        marker in message
        for marker in ("doesn't exist", "does not exist", "no such table")
    )


def _view_share_http_exception(exc: Exception) -> Optional[HTTPException]:
    if isinstance(exc, WorkbenchViewShareNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, WorkbenchViewSharePermissionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, WorkbenchViewShareConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, WorkbenchViewShareValidationError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, WorkbenchViewShareStorageUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        )
    if isinstance(exc, (OperationalError, ProgrammingError)):
        if _is_view_share_column_missing_error(exc):
            return HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "工作台视图分享表结构与当前版本不匹配，"
                    "请按顺序执行数据库迁移脚本（V250 / V148）"
                ),
            )
        if _is_view_share_table_missing_error(exc):
            return HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="工作台视图分享表尚未初始化，请先执行数据库迁移脚本（V250 / V148）",
            )
    return None


def _raise_view_share_http_error(exc: Exception) -> None:
    mapped = _view_share_http_exception(exc)
    if mapped is not None:
        raise mapped from exc
    raise exc


@router.get(
    "/view-shares/targets",
    response_model=StandardResponse[Dict[str, Any]],
    summary="搜索工作台视图可分享的人、部门和角色",
)
async def search_workbench_share_targets_endpoint(
    target_type: str = Query(..., description="user / department / role"),
    keyword: str = Query(default="", max_length=50),
    limit: int = Query(default=30, ge=1, le=100),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        data = await search_workbench_view_share_targets(
            db,
            user_id=int(user_info["user_id"]),
            target_type=target_type,
            keyword=keyword,
            limit=limit,
        )
        return StandardResponse(data=data)
    except Exception as exc:
        _raise_view_share_http_error(exc)


@router.post(
    "/view-shares/preview",
    response_model=StandardResponse[Dict[str, Any]],
    summary="预览工作台视图分享的预计送达人数",
)
async def preview_workbench_share_audience_endpoint(
    payload: WorkbenchViewShareTargetScopePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        data = await preview_workbench_view_share_targets(
            db,
            user_id=int(user_info["user_id"]),
            user_ids=payload.user_ids,
            department_ids=payload.department_ids,
            role_ids=payload.role_ids,
        )
        return StandardResponse(data=data)
    except Exception as exc:
        _raise_view_share_http_error(exc)


@router.post(
    "/view-shares",
    response_model=StandardResponse[Dict[str, Any]],
    summary="把已保存的工作台视图分享给指定人、部门或角色",
)
async def create_workbench_view_share_endpoint(
    payload: WorkbenchViewShareCreatePayload,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        data = await create_workbench_view_share(
            db,
            user=user_info,
            view_id=payload.view_id,
            user_ids=payload.user_ids,
            department_ids=payload.department_ids,
            role_ids=payload.role_ids,
            message=payload.message,
        )
        if hasattr(db, "commit"):
            await db.commit()
        return StandardResponse(data=data)
    except Exception as exc:
        _raise_view_share_http_error(exc)


@router.get(
    "/view-shares/received",
    response_model=StandardResponse[Dict[str, Any]],
    summary="我收到的工作台视图分享",
)
async def list_received_workbench_view_shares_endpoint(
    status_filter: str = Query(default="all", alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        data = await list_workbench_view_share_received(
            db,
            user_id=int(user_info["user_id"]),
            status=status_filter,
            limit=limit,
            offset=offset,
        )
        return StandardResponse(data=data)
    except Exception as exc:
        _raise_view_share_http_error(exc)


@router.post(
    "/view-shares/received/{share_id}/accept",
    response_model=StandardResponse[Dict[str, Any]],
    summary="接受工作台视图分享并保存到我的视图",
)
async def accept_received_workbench_view_share_endpoint(
    share_id: str = Path(..., min_length=1, max_length=36),
    payload: Optional[WorkbenchViewShareAcceptPayload] = None,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        data = await accept_workbench_view_share(
            db,
            user=user_info,
            share_id=share_id,
            name=payload.name if payload else None,
        )
        deferred_actions = pop_deferred_personal_actions(db)
        if hasattr(db, "commit"):
            await db.commit()
        if deferred_actions:
            await run_deferred_personal_actions_now(deferred_actions)
        return StandardResponse(data=data)
    except Exception as exc:
        _raise_view_share_http_error(exc)


@router.get(
    "/view-shares/sent",
    response_model=StandardResponse[Dict[str, Any]],
    summary="我发出的工作台视图分享",
)
async def list_sent_workbench_view_shares_endpoint(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        data = await list_workbench_view_share_sent(
            db,
            user_id=int(user_info["user_id"]),
            limit=limit,
            offset=offset,
        )
        return StandardResponse(data=data)
    except Exception as exc:
        _raise_view_share_http_error(exc)


@router.get(
    "/view-shares/summary",
    response_model=StandardResponse[Dict[str, Any]],
    summary="工作台视图分享未读摘要",
)
async def get_workbench_view_share_counts_endpoint(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        data = await get_workbench_view_share_summary(
            db, user_id=int(user_info["user_id"])
        )
        return StandardResponse(data=data)
    except Exception as exc:
        _raise_view_share_http_error(exc)
