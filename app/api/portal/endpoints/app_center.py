"""应用中心门户 API：目录、运行门禁、通道② invoke、管理端上下架/停用/绑定。"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.app_open_access import require_app_caller
from app.core.dependencies import get_current_user, require_admin
from app.core.orm import get_db_session
from app.core.rate_limit import RateLimitUnavailableError, hit_rate_limit
from app.services.auth_service import AuthService
from app.models.app_catalog import (
    APP_TYPES,
    LISTING_STATUSES,
    OPEN_MODES,
    VISIBILITY_MODES,
)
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
from app.services.app_center.open_security import (
    AppOpenSecurityError,
    build_open_security_status,
    issue_or_rotate_app_secret,
    save_open_security_settings,
)
from app.services.app_center.status_badge import compute_status_badge

router = APIRouter()
# 能力调用不在路由组上再套用户 API Key：由 require_app_caller 分流会话/机器；
# 未完成开放安全配置一律 open_security_required；机器调用凭 X-App-Id + X-App-Secret。
open_call_router = APIRouter()
# 外链换票：无 Cookie / API Key 也能调用（整棵 app-center 路由默认挂了 require_api_key）。
public_router = APIRouter()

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


class AppEventDryRunRequest(BaseModel):
    source_id: str = Field(description="事件来源 id")
    body: Dict[str, Any] = Field(default_factory=dict, description="原始事件 JSON")
    headers: Optional[Dict[str, str]] = Field(
        default=None,
        description="可选请求头（App 路径默认不验 HMAC）",
    )


class AppNotifyTestRequest(BaseModel):
    channel_type: str = Field(description="通道类型，如 email / dingtalk / feishu")
    config_data: Dict[str, Any] = Field(default_factory=dict)
    channel_id: Optional[str] = Field(default=None, description="指定群/通道 id")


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
    open_mode: Optional[str] = Field(default="route")
    visibility_mode: Optional[str] = Field(default="all")
    visibility_scope: Optional[str] = None
    sso_enabled: bool = True
    version_label: Optional[str] = None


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
    open_mode: Optional[str] = None
    visibility_mode: Optional[str] = None
    visibility_scope: Optional[str] = None
    sso_enabled: Optional[bool] = None
    version_label: Optional[str] = None


class AppReviewRequest(BaseModel):
    action: str = Field(description="approve | reject")


class OpenSecurityUpdateRequest(BaseModel):
    """只改能力包与 IP 白名单。明文凭证走轮换接口，不从这里写入。"""

    capability_packs: List[str]
    ip_allowlist: List[str]


class DeveloperPublishRequest(BaseModel):
    """开发者提交上架审核（写入 draft + external）。"""

    name: str
    external_url: str
    description: Optional[str] = None
    full_description: Optional[str] = None
    category: Optional[str] = None
    publisher: Optional[str] = None
    version_label: Optional[str] = None
    open_mode: str = Field(default="tab")
    visibility_mode: str = Field(default="all")
    visibility_scope: Optional[str] = None
    sso_enabled: bool = True
    app_id: Optional[str] = Field(
        default=None,
        description="可选；不传则由名称派生小写连字符 id",
    )


def _http_from_gate(err: AppCenterGateError) -> HTTPException:
    return HTTPException(
        status_code=err.http_status,
        detail={"code": err.code, "message": err.message},
    )


def _http_from_open_security(err: AppOpenSecurityError) -> HTTPException:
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


def _slugify_app_id(raw: str) -> str:
    text = (raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text[:48] if text else ""


def _validate_open_visibility(
    open_mode: Optional[str],
    visibility_mode: Optional[str],
) -> None:
    if open_mode is not None and str(open_mode).strip() not in OPEN_MODES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_open_mode",
                "message": f"open_mode 须为 {', '.join(OPEN_MODES)}",
            },
        )
    if visibility_mode is not None and str(visibility_mode).strip() not in VISIBILITY_MODES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_visibility_mode",
                "message": f"visibility_mode 须为 {', '.join(VISIBILITY_MODES)}",
            },
        )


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


@open_call_router.get("/apps/{app_id}")
async def get_app(
    app_id: str,
    user: Dict[str, Any] = Depends(require_app_caller("app_center.catalog_read")),
):
    """单应用详情 + 当前用户是否可调用。"""
    try:
        return await describe_app_for_user_async(user, app_id)
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err


@open_call_router.post("/apps/{app_id}/gate")
async def gate_app(
    app_id: str,
    body: AppGateRequest = AppGateRequest(),
    user: Dict[str, Any] = Depends(require_app_caller("app_center.gate")),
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


@open_call_router.post("/apps/{app_id}/external-ticket")
async def create_external_ticket(
    app_id: str,
    user: Dict[str, Any] = Depends(require_app_caller("app_center.external_ticket")),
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


# 公开换票/升会话：按客户端 IP 限流（防撞票与刷 bootstrap）。
_EXTERNAL_TOKEN_RATE_LIMIT = 30  # /分钟
_EXTERNAL_SESSION_RATE_LIMIT = 30


def _client_rate_key(request: Request, prefix: str) -> str:
    host = getattr(getattr(request, "client", None), "host", None) or "unknown"
    return f"{prefix}:{host}"


@public_router.post("/external-token")
async def exchange_external_token(request: Request, body: ExternalTokenRequest):
    """外链系统：ticket 换短期 access_token（一次性核销 ticket）。

    必须挂在免鉴权路由上：外链 App 尚未持有平台身份，只能凭一次性 ticket 换票。

    **安全**：返回的 ``act_`` **不能**直接调任意 Portal API；须立刻调用
    ``POST /external-session`` 升成 HttpOnly ``portal_session``，并吊销 ``act_``。
    """
    try:
        over_limit = await hit_rate_limit(
            _client_rate_key(request, "app_center:external_token"),
            _EXTERNAL_TOKEN_RATE_LIMIT,
            fail_closed=True,
        )
    except RateLimitUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "rate_limit_unavailable", "message": "访问保护暂不可用，请稍后再试"},
        ) from exc
    if over_limit:
        raise HTTPException(
            status_code=429,
            detail={"code": "rate_limited", "message": "换票过于频繁，请稍后再试"},
        )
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


@public_router.post("/external-session")
async def bootstrap_external_session(
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
    db: AsyncSession = Depends(get_db_session),
):
    """用 ``act_`` 一次性升成 HttpOnly ``portal_session``，并吊销 ``act_``。

    外链前端不得把 ``act_`` 当长期 Bearer 存 localStorage；正确路径是换票后立刻
    调本接口，之后只靠 Cookie 访问门户 API（与密码登录同一会话模型）。
    """
    try:
        over_limit = await hit_rate_limit(
            _client_rate_key(request, "app_center:external_session"),
            _EXTERNAL_SESSION_RATE_LIMIT,
            fail_closed=True,
        )
    except RateLimitUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "rate_limit_unavailable", "message": "访问保护暂不可用，请稍后再试"},
        ) from exc
    if over_limit:
        raise HTTPException(
            status_code=429,
            detail={"code": "rate_limited", "message": "会话升级过于频繁，请稍后再试"},
        )

    raw = (authorization or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    if not raw.startswith("act_"):
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_access_token", "message": "需要 Bearer act_ 访问令牌"},
        )

    user = await AuthService.verify_app_center_access_token(raw, db=db)
    if not user:
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_access_token", "message": "访问令牌无效或已过期"},
        )

    user_id = int(user["user_id"])
    api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
    if not api_key:
        raise HTTPException(
            status_code=500,
            detail={"code": "session_unavailable", "message": "无法建立门户会话"},
        )

    from app.api.portal.endpoints.auth import (
        PORTAL_SESSION_COOKIE_NAME,
        _issue_portal_session_cookie,
    )

    await _issue_portal_session_cookie(
        request, response, user_id, user, db, api_key
    )
    # 升会话后立刻吊销 act_，避免 XSS 可读 Bearer 继续滥用。
    await AppCenterExternalTicketService.revoke_access_token(raw)
    await AuthService.record_user_login(user_id, db=db)

    return {
        "status": "success",
        "user_id": user.get("user_id"),
        "user_name": user.get("user_name"),
        "real_name": user.get("real_name"),
        "app_id": user.get("app_center_app_id"),
        "session": PORTAL_SESSION_COOKIE_NAME,
    }


@open_call_router.post("/apps/{app_id}/invoke")
async def invoke_app(
    app_id: str,
    body: AppInvokeRequest = AppInvokeRequest(),
    user: Dict[str, Any] = Depends(require_app_caller("app_center.invoke")),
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


@open_call_router.get("/apps/{app_id}/invoke/{execution_id}")
async def get_app_invoke_result(
    app_id: str,
    execution_id: str,
    user: Dict[str, Any] = Depends(require_app_caller("app_center.invoke")),
):
    """查询异步 invoke 结果（outcome.state 对齐事件底座）。"""
    try:
        return await get_invoke_outcome(user, execution_id, app_id=app_id)
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err


@open_call_router.post("/apps/{app_id}/events/dry-run")
async def app_event_publish_dry_run(
    app_id: str,
    body: AppEventDryRunRequest,
    user: Dict[str, Any] = Depends(require_app_caller("event.publish")),
    db: AsyncSession = Depends(get_db_session),
):
    """须开通 ``event.publish``：事件映射试跑（不落库、不入队）。"""
    del user
    from app.services.app_center.open_capability_calls import run_event_publish_dry_run

    try:
        return await run_event_publish_dry_run(
            db,
            app_id=app_id,
            source_id=str(body.source_id or "").strip(),
            body=body.body or {},
            headers=body.headers,
        )
    except AppOpenSecurityError as err:
        raise _http_from_open_security(err) from err


@open_call_router.post("/apps/{app_id}/notify/test")
async def app_notify_test(
    app_id: str,
    body: AppNotifyTestRequest,
    user: Dict[str, Any] = Depends(require_app_caller("notify.test")),
    db: AsyncSession = Depends(get_db_session),
):
    """须开通 ``notify.test``：通知通道连通试投（需用户会话）。"""
    from app.services.app_center.open_capability_calls import run_notify_test

    try:
        return await run_notify_test(
            app_id=app_id,
            user=user,
            channel_type=str(body.channel_type or "").strip(),
            config_data=body.config_data or {},
            channel_id=body.channel_id,
            db=db,
        )
    except AppOpenSecurityError as err:
        raise _http_from_open_security(err) from err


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


@router.get("/admin/apps/{app_id}/open-security")
async def admin_get_open_security(
    app_id: str,
    _admin: Dict[str, Any] = Depends(require_admin),
):
    """管理台：能力包、凭证前缀、IP 白名单与机器侧是否已配齐。"""
    await ensure_runtime_overrides_loaded()
    record = get_app_record(app_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    return build_open_security_status(record)


@router.put("/admin/apps/{app_id}/open-security")
async def admin_put_open_security(
    app_id: str,
    body: OpenSecurityUpdateRequest,
    request: Request,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """保存能力包与 IP 白名单。请求体不接收明文凭证。"""
    try:
        record = await save_open_security_settings(
            app_id,
            capability_packs=body.capability_packs,
            ip_allowlist=body.ip_allowlist,
        )
    except AppOpenSecurityError as err:
        raise _http_from_open_security(err) from err
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="open_security",
            user=admin,
            status_code=500,
            error_message=str(exc),
            client_ip=AuthService.resolve_client_ip(request),
            detail={"op": "update"},
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": str(exc)},
        ) from exc
    await AppCenterAuditService.log(
        app_id=record.app_id,
        action="open_security",
        user=admin,
        client_ip=AuthService.resolve_client_ip(request),
        detail={
            "op": "update",
            "capability_packs": list(record.open_capability_packs or ()),
            "ip_allowlist": list(record.app_ip_allowlist or ()),
        },
    )
    return build_open_security_status(record)


@router.post("/admin/apps/{app_id}/open-security/secret/rotate")
async def admin_rotate_open_secret(
    app_id: str,
    request: Request,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """轮换 App Secret。明文只出现在这一次响应里。"""
    try:
        plain = await issue_or_rotate_app_secret(app_id)
    except AppOpenSecurityError as err:
        raise _http_from_open_security(err) from err
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="open_security",
            user=admin,
            status_code=500,
            error_message="secret_rotate_failed",
            client_ip=AuthService.resolve_client_ip(request),
            detail={"op": "rotate"},
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": "凭证签发失败"},
        ) from exc
    record = get_app_record(app_id)
    prefix = record.app_secret_prefix if record is not None else plain[:8]
    await AppCenterAuditService.log(
        app_id=app_id,
        action="open_security",
        user=admin,
        client_ip=AuthService.resolve_client_ip(request),
        detail={"op": "rotate", "app_secret_prefix": prefix},
    )
    return {"app_secret": plain}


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
    _validate_open_visibility(body.open_mode, body.visibility_mode)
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
            open_mode=(body.open_mode or "route").strip() or "route",
            visibility_mode=(body.visibility_mode or "all").strip() or "all",
            visibility_scope=body.visibility_scope,
            sso_enabled=bool(body.sso_enabled),
            version_label=body.version_label,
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
@router.patch("/admin/apps/{app_id}/meta")
async def patch_app_meta(
    app_id: str,
    body: AppMetaPatchRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """管理台：修改展示/元数据字段（仅提交的字段）。兼容旧路径与 /admin/*。"""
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
    _validate_open_visibility(
        patches.get("open_mode") if "open_mode" in patches else None,
        patches.get("visibility_mode") if "visibility_mode" in patches else None,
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


@router.get("/admin/stats")
async def admin_app_stats(_admin: Dict[str, Any] = Depends(require_admin)):
    """管理台概览：总数 / 已上架 / 待审核（draft）/ 已下架。"""
    await ensure_runtime_overrides_loaded()
    records = list(list_app_records())
    total = len(records)
    published = sum(1 for r in records if r.listing_status == "published")
    pending = sum(1 for r in records if r.listing_status == "draft")
    unpublished = sum(1 for r in records if r.listing_status == "unpublished")
    runtime_off = sum(1 for r in records if not r.runtime_enabled)
    return {
        "total": total,
        "published": published,
        "pending": pending,
        "unpublished": unpublished,
        "runtime_off": runtime_off,
    }


@router.post("/admin/apps/{app_id}/review")
async def admin_review_app(
    app_id: str,
    body: AppReviewRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """审核中心：通过→published；拒绝→unpublished。"""
    action = (body.action or "").strip().lower()
    if action not in ("approve", "reject"):
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_review_action", "message": "action 须为 approve 或 reject"},
        )
    target = "published" if action == "approve" else "unpublished"
    await ensure_runtime_overrides_loaded()
    before = get_app_record(app_id)
    try:
        record = await persist_listing_status(app_id, target)
    except Exception as exc:  # noqa: BLE001
        await AppCenterAuditService.log(
            app_id=app_id,
            action="review",
            user=admin,
            status_code=500,
            error_message=str(exc),
            detail={"action": action, "listing_status": target},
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
        action="review",
        user=admin,
        detail={
            "action": action,
            "before": None if before is None else before.listing_status,
            "after": record.listing_status,
        },
    )
    return _item_dict(record)


@router.post("/apps/publish", status_code=201)
async def developer_publish_app(
    body: DeveloperPublishRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """开发者入驻后提交外链应用上架审核（draft，待管理审核）。"""
    name = (body.name or "").strip()
    url = (body.external_url or "").strip()
    if not name:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_name", "message": "请填写应用名称"},
        )
    if not (url.startswith("http://") or url.startswith("https://")):
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_external_url", "message": "应用地址须以 http:// 或 https:// 开头"},
        )
    _validate_open_visibility(body.open_mode, body.visibility_mode)
    raw_id = (body.app_id or "").strip().lower() or _slugify_app_id(name)
    if not _APP_ID_RE.fullmatch(raw_id):
        # 纯中文等无法派生时，用时间戳后缀保证可提交
        raw_id = f"app-{int(time.time())}"
    if not _APP_ID_RE.fullmatch(raw_id):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_app_id",
                "message": "无法生成合法 app_id，请显式传入小写连字符标识",
            },
        )
    publisher = (body.publisher or "").strip() or str(
        user.get("real_name") or user.get("user_name") or "开发者"
    )
    path = f"/dashboard/apps/{raw_id}"
    await ensure_runtime_overrides_loaded()
    try:
        record = await catalog_create_app(
            app_id=raw_id,
            name=name,
            path=path,
            listing_status="draft",
            runtime_enabled=True,
            description=body.description,
            full_description=body.full_description or body.description,
            category=body.category,
            publisher=publisher,
            app_type="external",
            external_url=url,
            open_mode=(body.open_mode or "tab").strip() or "tab",
            visibility_mode=(body.visibility_mode or "all").strip() or "all",
            visibility_scope=body.visibility_scope,
            sso_enabled=bool(body.sso_enabled),
            version_label=body.version_label,
            icon="tools",
            tone="slate",
        )
    except ValueError as exc:
        if str(exc) == "conflict":
            raise HTTPException(
                status_code=409,
                detail={"code": "app_id_conflict", "message": "app_id 已存在，请更换名称或显式指定 app_id"},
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
            app_id=raw_id,
            action="publish_submit",
            user=user,
            status_code=500,
            error_message=str(exc),
        )
        raise HTTPException(
            status_code=500,
            detail={"code": "persist_failed", "message": str(exc)},
        ) from exc
    await AppCenterAuditService.log(
        app_id=raw_id,
        action="publish_submit",
        user=user,
        detail={
            "name": record.name,
            "external_url": record.external_url,
            "open_mode": record.open_mode,
            "visibility_mode": record.visibility_mode,
        },
    )
    return _item_dict(record)


@router.patch("/apps/{app_id}/runtime")
@router.patch("/admin/apps/{app_id}/runtime")
async def patch_app_runtime(
    app_id: str,
    body: AppRuntimeRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """运行停用/启用（写 ai_app_catalog，双写 system_configs）。兼容 /admin/*。"""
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
@router.patch("/admin/apps/{app_id}/listing")
async def patch_app_listing(
    app_id: str,
    body: AppListingRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """目录上架/下架/草稿（不影响运行停用）。兼容 /admin/*。"""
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
@router.patch("/admin/apps/{app_id}/binding")
async def patch_app_binding(
    app_id: str,
    body: AppBindingRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """绑定/解绑通道② Agent。兼容 /admin/*。"""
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
