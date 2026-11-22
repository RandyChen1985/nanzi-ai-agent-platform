"""应用中心门户 API：目录、运行门禁、通道② invoke、管理端上下架/停用/绑定。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from app.core.dependencies import get_current_user, require_admin
from app.models.app_catalog import APP_TYPES, LISTING_STATUSES
from app.services.app_center import (
    APP_CENTER_MANAGE_PERM,
    APP_CENTER_OPEN_PERM,
    AppCenterGateError,
    assert_app_callable_async,
    describe_app_for_user_async,
    enrich_user_app_permissions,
    get_app_record,
    get_app_record_from_db,
    get_invoke_outcome,
    invoke_app_channel2,
    list_app_records,
    list_published_app_records,
    open_permission_code,
    persist_bound_agent,
    persist_listing_status,
    persist_runtime_enabled,
    user_can_open_app,
)
from app.services.app_center.audit_service import AppCenterAuditService
from app.services.app_center.catalog import (
    create_app as catalog_create_app,
    ensure_runtime_overrides_loaded,
    persist_meta_fields,
)
from app.services.app_center.catalog_store import (
    list_executions_for_user,
    record_to_public_dict,
)
from app.services.app_center.external_ticket import AppCenterExternalTicketService
from app.services.app_center.status_badge import compute_status_badge

router = APIRouter()

_APP_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class AppGateRequest(BaseModel):
    require_agent_binding: bool = Field(
        default=False,
        description="为 True 时未绑定 Agent 则 409",
    )


class AppInvokeRequest(BaseModel):
    prompt: Optional[str] = Field(
        default=None,
        description="可选用户提示；空则使用应用默认只读分析提示",
    )
    agent_id: Optional[str] = Field(
        default=None,
        description=(
            "可选：指定调用的 Agent id。"
            "传入时优先使用；不传则回退到 App 注册的 bound_agent_id。"
            "适用于同一 App 内多个能力点（如「月度分析」和「异常检测」）调不同 Agent 的场景。"
            "门禁校验仍要求 bound_agent_id 存在（App 已完成能力绑定声明），与此字段无关。"
        ),
    )


class AppRuntimeRequest(BaseModel):
    runtime_enabled: bool = Field(description="False=运行停用，拒绝新执行")


class AppListingRequest(BaseModel):
    listing_status: str = Field(description="draft | published | unpublished")


class AppBindingRequest(BaseModel):
    bound_agent_id: Optional[str] = Field(
        default=None,
        description="通道② Agent id；空串/null 表示解绑",
    )


class AdminCreateAppRequest(BaseModel):
    app_id: str = Field(description="小写连字符标识，如 expense / inbox-digest")
    name: str
    path: str
    description: Optional[str] = None
    full_description: Optional[str] = None
    category: Optional[str] = None
    keywords: Optional[List[str]] = None
    capabilities: Optional[List[str]] = None
    icon: Optional[str] = None
    tone: Optional[str] = None
    publisher: Optional[str] = None
    permissions_hint: Optional[str] = None
    sort_order: int = 100
    bound_agent_id: Optional[str] = None
    app_type: str = Field(default="internal")
    external_url: Optional[str] = None
    bound_event_topics: Optional[List[str]] = None
    api_key_enabled: bool = False
    invoke_timeout_seconds: Optional[int] = None


class ExternalTokenRequest(BaseModel):
    ticket: str = Field(description="一次性外链 ticket")


class AppMetaPatchRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    full_description: Optional[str] = None
    category: Optional[str] = None
    icon: Optional[str] = None
    tone: Optional[str] = None
    publisher: Optional[str] = None
    permissions_hint: Optional[str] = None
    sort_order: Optional[int] = None
    path: Optional[str] = None
    external_url: Optional[str] = None
    app_type: Optional[str] = None


def _http_from_gate(err: AppCenterGateError) -> HTTPException:
    return HTTPException(
        status_code=err.http_status,
        detail={"code": err.code, "message": err.message},
    )


def _is_admin(user: Dict[str, Any]) -> bool:
    return str(user.get("role") or "").lower() == "admin"


def _current_user_id(user: Dict[str, Any]) -> Optional[int]:
    for key in ("user_id", "id"):
        raw = user.get(key)
        if raw is None or raw == "" or raw == 0:
            continue
        try:
            return int(raw)
        except (TypeError, ValueError):
            continue
    return None


def _execution_scope_user_id(user: Dict[str, Any]) -> Optional[int]:
    """非 admin 仅能看自己的执行记录；admin 返回 None 表示不筛用户。"""
    if _is_admin(user):
        return None
    return _current_user_id(user)


def _item_dict(record) -> Dict[str, Any]:
    data = record_to_public_dict(record)
    data["open_permission"] = open_permission_code(record.app_id)
    badge = compute_status_badge(record)
    if badge is not None:
        data["status_badge"] = badge
    return data


@router.get("/apps")
async def list_apps(user: Dict[str, Any] = Depends(get_current_user)):
    """用户目录：已上架，且按可开权限过滤（admin 全量；无 permissions 字段时不拦）。"""
    await ensure_runtime_overrides_loaded()
    enriched = await enrich_user_app_permissions(user)
    items = []
    for record in list_published_app_records():
        openable = user_can_open_app(enriched, record.app_id)
        if not openable:
            # Phase 1：目录过滤——不可开则不展示（直链仍受门禁）
            continue
        data = _item_dict(record)
        data["openable"] = True
        items.append(data)
    return {
        "items": items,
        "permission_codes": {
            "open": APP_CENTER_OPEN_PERM,
            "manage": APP_CENTER_MANAGE_PERM,
        },
    }


@router.get("/apps/{app_id}")
async def get_app(app_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    """单应用详情 + 当前用户是否可调用。"""
    try:
        return await describe_app_for_user_async(user, app_id)
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err


@router.post("/apps/{app_id}/gate")
async def gate_app(
    app_id: str,
    body: AppGateRequest = AppGateRequest(),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """接线最小集预检。"""
    try:
        record = await assert_app_callable_async(
            user,
            app_id,
            require_agent_binding=bool(body.require_agent_binding),
        )
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err
    return {
        "ok": True,
        "app_id": record.app_id,
        "name": record.name,
        "runtime_enabled": record.runtime_enabled,
        "bound_agent_id": record.bound_agent_id,
        "listing_status": record.listing_status,
    }


@router.get("/executions")
async def list_my_executions(
    limit: int = 50,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """当前用户跨 App 执行历史（不含 prompt）。"""
    uid = _current_user_id(user)
    if uid is None:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "需要登录"})
    items = await list_executions_for_user(
        user_id=uid,
        app_id=None,
        limit=limit,
        only_user_id=_execution_scope_user_id(user),
    )
    return {"items": items}


@router.get("/apps/{app_id}/executions")
async def list_app_executions(
    app_id: str,
    limit: int = 50,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """单 App 执行历史；默认仅本人，admin 可看全部。"""
    uid = _current_user_id(user)
    if uid is None:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "需要登录"})
    try:
        await assert_app_callable_async(user, app_id, require_agent_binding=False)
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err
    items = await list_executions_for_user(
        user_id=uid,
        app_id=app_id,
        limit=limit,
        only_user_id=_execution_scope_user_id(user),
    )
    return {"items": items}


@router.post("/apps/{app_id}/external-ticket")
async def create_external_ticket(
    app_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """外链 App：签发 60s 一次性 ticket 与 launch_url。"""
    await ensure_runtime_overrides_loaded()
    enriched = await enrich_user_app_permissions(user)
    record = await get_app_record_from_db(app_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    try:
        return await AppCenterExternalTicketService.create_launch_ticket(enriched or user, record)
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "redis_unavailable", "message": str(exc)},
        ) from exc


@router.post("/external-token")
async def exchange_external_token(body: ExternalTokenRequest):
    """外链系统：ticket 换短期 access_token（一次性核销 ticket）。"""
    try:
        return await AppCenterExternalTicketService.exchange_ticket(body.ticket)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_ticket", "message": str(exc)},
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "redis_unavailable", "message": str(exc)},
        ) from exc


@router.post("/apps/{app_id}/invoke")
async def invoke_app(
    app_id: str,
    body: AppInvokeRequest = AppInvokeRequest(),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """通道②方案 B：门禁后立即返回 pending + execution_id，后台跑 Agent。"""
    try:
        return await invoke_app_channel2(
            user,
            app_id,
            prompt=body.prompt,
            agent_id=body.agent_id,
        )
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err


@router.get("/apps/{app_id}/invoke/{execution_id}")
async def get_app_invoke_result(
    app_id: str,
    execution_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """查询异步 invoke 结果（outcome.state 对齐事件底座）。"""
    try:
        return await get_invoke_outcome(user, execution_id, app_id=app_id)
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err


@router.get("/admin/apps/{app_id}")
async def admin_get_app(app_id: str, _admin: Dict[str, Any] = Depends(require_admin)):
    """管理台：单 App 完整配置。"""
    await ensure_runtime_overrides_loaded()
    record = get_app_record(app_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    return _item_dict(record)


@router.post("/admin/apps", status_code=201)
async def admin_create_app(
    body: AdminCreateAppRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """管理台：新建 App（默认 draft + runtime_enabled）。"""
    app_id = (body.app_id or "").strip().lower()
    if not _APP_ID_RE.fullmatch(app_id):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_app_id",
                "message": "app_id 须为小写字母数字与连字符",
            },
        )
    app_type = (body.app_type or "internal").strip()
    if app_type not in APP_TYPES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_app_type",
                "message": f"app_type 须为 {', '.join(APP_TYPES)}",
            },
        )
    await ensure_runtime_overrides_loaded()
    try:
        record = await catalog_create_app(
            app_id=app_id,
            name=body.name,
            path=body.path,
            listing_status="draft",
            runtime_enabled=True,
            description=body.description,
            full_description=body.full_description,
            category=body.category,
            keywords=tuple(body.keywords) if body.keywords else None,
            capabilities=tuple(body.capabilities) if body.capabilities else None,
            icon=body.icon,
            tone=body.tone,
            publisher=body.publisher,
            permissions_hint=body.permissions_hint,
            sort_order=body.sort_order,
            bound_agent_id=body.bound_agent_id,
            app_type=app_type,
            external_url=body.external_url,
            bound_event_topics=tuple(body.bound_event_topics) if body.bound_event_topics else None,
            api_key_enabled=body.api_key_enabled,
            invoke_timeout_seconds=body.invoke_timeout_seconds,
        )
    except ValueError as exc:
        if str(exc) == "conflict":
            raise HTTPException(
                status_code=409,
                detail={"code": "app_id_conflict", "message": "app_id 已存在"},
            ) from exc
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_request", "message": str(exc)},
        ) from exc
    except IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "app_id_conflict", "message": "app_id 已存在"},
        ) from exc
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="create",
            user=admin,
            status_code=500,
            error_message=str(exc),
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": str(exc)},
        ) from exc
    await AppCenterAuditService.log(
        app_id=app_id,
        action="create",
        user=admin,
        detail={"name": record.name, "app_type": record.app_type, "path": record.path},
    )
    return _item_dict(record)


@router.patch("/apps/{app_id}/meta")
async def patch_app_meta(
    app_id: str,
    body: AppMetaPatchRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """管理台：修改展示/元数据字段（仅提交的字段）。"""
    await ensure_runtime_overrides_loaded()
    before = get_app_record(app_id)
    patches = body.model_dump(exclude_unset=True)
    if body.app_type is not None and str(body.app_type).strip() not in APP_TYPES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_app_type",
                "message": f"app_type 须为 {', '.join(APP_TYPES)}",
            },
        )
    try:
        record = await persist_meta_fields(app_id, patches=patches)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_request", "message": str(exc)},
        ) from exc
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="meta",
            user=admin,
            status_code=500,
            error_message=str(exc),
            detail=patches,
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": str(exc)},
        ) from exc
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    await AppCenterAuditService.log(
        app_id=app_id,
        action="meta",
        user=admin,
        detail={
            "before_name": None if before is None else before.name,
            "after_name": record.name,
            "fields": sorted(patches.keys()),
        },
    )
    return _item_dict(record)


@router.get("/admin/audit/{app_id}")
async def admin_list_audit_for_app(
    app_id: str,
    limit: int = 50,
    _admin: Dict[str, Any] = Depends(require_admin),
):
    """管理台：单 App 变更审计。"""
    items = await AppCenterAuditService.list_recent(app_id=app_id, limit=limit)
    return {"items": items}


@router.get("/admin/apps")
async def admin_list_apps(_admin: Dict[str, Any] = Depends(require_admin)):
    """管理台：全部登记 App（含草稿/下架）。"""
    await ensure_runtime_overrides_loaded()
    items = [_item_dict(record) for record in list_app_records()]
    return {
        "items": items,
        "permission_codes": {
            "open": APP_CENTER_OPEN_PERM,
            "manage": APP_CENTER_MANAGE_PERM,
        },
    }


@router.get("/admin/audit")
async def admin_list_audit(
    app_id: Optional[str] = None,
    limit: int = 50,
    _admin: Dict[str, Any] = Depends(require_admin),
):
    """管理台：近期上架/启停/绑定变更记录。"""
    items = await AppCenterAuditService.list_recent(app_id=app_id, limit=limit)
    return {"items": items}


@router.patch("/apps/{app_id}/runtime")
async def patch_app_runtime(
    app_id: str,
    body: AppRuntimeRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """运行停用/启用（写 ai_app_catalog，双写 system_configs）。"""
    await ensure_runtime_overrides_loaded()
    before = get_app_record(app_id)
    changed_by = str(admin.get("user_name") or admin.get("user_id") or "admin")
    try:
        record = await persist_runtime_enabled(
            app_id,
            body.runtime_enabled,
            changed_by=changed_by,
        )
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="runtime",
            user=admin,
            status_code=500,
            error_message=str(exc),
            detail={"runtime_enabled": body.runtime_enabled},
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": str(exc)},
        ) from exc
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    await AppCenterAuditService.log(
        app_id=app_id,
        action="runtime",
        user=admin,
        detail={
            "before": None if before is None else before.runtime_enabled,
            "after": record.runtime_enabled,
        },
    )
    return _item_dict(record)


@router.patch("/apps/{app_id}/listing")
async def patch_app_listing(
    app_id: str,
    body: AppListingRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """目录上架/下架/草稿（不影响运行停用）。"""
    status = (body.listing_status or "").strip()
    if status not in LISTING_STATUSES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_listing_status",
                "message": f"listing_status 须为 {', '.join(LISTING_STATUSES)}",
            },
        )
    await ensure_runtime_overrides_loaded()
    before = get_app_record(app_id)
    try:
        record = await persist_listing_status(app_id, status)
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="listing",
            user=admin,
            status_code=500,
            error_message=str(exc),
            detail={"listing_status": status},
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": str(exc)},
        ) from exc
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    await AppCenterAuditService.log(
        app_id=app_id,
        action="listing",
        user=admin,
        detail={
            "before": None if before is None else before.listing_status,
            "after": record.listing_status,
        },
    )
    return _item_dict(record)


@router.patch("/apps/{app_id}/binding")
async def patch_app_binding(
    app_id: str,
    body: AppBindingRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """绑定/解绑通道② Agent。"""
    await ensure_runtime_overrides_loaded()
    before = get_app_record(app_id)
    try:
        record = await persist_bound_agent(app_id, body.bound_agent_id)
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="binding",
            user=admin,
            status_code=500,
            error_message=str(exc),
            detail={"bound_agent_id": body.bound_agent_id},
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": str(exc)},
        ) from exc
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    await AppCenterAuditService.log(
        app_id=app_id,
        action="binding",
        user=admin,
        detail={
            "before": None if before is None else before.bound_agent_id,
            "after": record.bound_agent_id,
        },
    )
    return _item_dict(record)
