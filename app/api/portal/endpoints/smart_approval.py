"""智能审批领域 API · ``/api/portal/apps/approval/*``。

后端开关 ``SMART_APPROVAL_BACKEND``（见 ``domain.factory``）：

- ``auto``（默认）：优先 weaver；无个人 OIDC 时 ``WeaverUnavailableError`` → stub
  （``source: fixture`` + ``backend_fallback: stub`` / 响应头 ``X-Backend-Fallback``）。
  **已配** ``Oidc-Authorization`` / ``KSYUN_OA_PORTAL_OIDC_AUTH`` 时不再回退 fixture（503）。
- ``weaver``：``SmartApprovalDomainService`` → 泛微；缺配置/OIDC → 503
- ``stub``：内存 fixture，picc 无需 OA 即可联调

不运行时调用 Mozi。SSO ticket 本期不做。
"""

from __future__ import annotations

import hmac
import os
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.models.event_ingress import EventRoute
from app.services.approval.internal_precheck import (
    InternalPrecheckError,
    create_or_replay,
    get_by_request_key,
    precheck_public_payload,
)
from app.services.auth_service import AuthService
from app.services.events.dispatch_queue import enqueue_event_dispatch
from app.services.events.dispatch_worker import select_primary_route
from app.services.events.outcome_query_log import record_outcome_query
from app.services.approval.domain.errors import (
    ApprovalDomainError as WeaverDomainError,
    WeaverUnavailableError,
)
from app.services.approval.domain.factory import (
    approval_backend,
    get_approval_domain,
    get_smart_approval_service,
)
from app.services.approval.domain.service import SmartApprovalDomainService
from app.services.approval.errors import ApprovalDomainError as StubDomainError

router = APIRouter()

_FALLBACK_HEADER = "X-Backend-Fallback"


def get_domain_service() -> SmartApprovalDomainService:
    """weaver 服务；可被 ``dependency_overrides`` / ``set_smart_approval_service_for_tests`` 替换。"""
    return get_smart_approval_service()


async def _optional_gate(user: Dict[str, Any]) -> None:
    """预留应用中心 gate；本期不强制。"""
    _ = user


def _operator(user: Dict[str, Any]) -> str:
    return str(user.get("real_name") or user.get("user_name") or user.get("user_id") or "user")


def _owner_user_id(user: Dict[str, Any]) -> Any:
    if not isinstance(user, dict):
        return None
    return user.get("user_id", user.get("id"))


def _outcome_event_ids(data: Any) -> list[str]:
    """从预审响应里收集真实入站事件 id。占位 ``evt_`` 还没有事件，不记。"""
    rows: list[Any] = []
    if isinstance(data, dict) and isinstance(data.get("runs"), list):
        rows.extend(data["runs"])
    elif isinstance(data, dict):
        rows.append(data)
    seen: set[str] = set()
    out: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        event_id = str(row.get("event_id") or "").strip()
        if not event_id or event_id.startswith("evt_") or event_id in seen:
            continue
        seen.add(event_id)
        out.append(event_id)
    return out


async def _event_log_fields(event_id: str) -> tuple[Optional[str], Optional[str]]:
    """读来源和当时事件状态；读不到不挡接口。"""
    try:
        from sqlalchemy import select

        from app.core.orm import AsyncSessionLocal
        from app.models.event_ingress import InboundEvent

        async with AsyncSessionLocal() as session:
            event = (
                await session.execute(
                    select(InboundEvent).where(InboundEvent.id == event_id)
                )
            ).scalar_one_or_none()
        if event is None:
            return None, None
        return (
            str(getattr(event, "source_key", "") or "") or None,
            str(getattr(event, "status", "") or "") or None,
        )
    except Exception:
        return None, None


async def audit_approval_outcome_reads(
    request: Request,
    data: Any,
    *,
    channel: str,
) -> None:
    """预审接口把事件结局交出去时，写入与密钥查结局同一本日志。"""
    event_ids = _outcome_event_ids(data)
    if not event_ids:
        return
    client_ip = AuthService.resolve_client_ip(request)
    user_agent = (request.headers.get("user-agent") or "")[:512]
    for event_id in event_ids:
        source_key, event_status = await _event_log_fields(event_id)
        await record_outcome_query(
            None,  # type: ignore[arg-type]
            event_id=event_id,
            source_key=source_key,
            http_status=200,
            matched_rule=channel,
            event_status=event_status,
            client_ip=client_ip,
            user_agent=user_agent,
        )


def _ok(
    data: Any,
    *,
    status_code: int = 200,
    message: str = "ok",
    backend_fallback: Optional[str] = None,
) -> JSONResponse:
    payload = data
    headers: Dict[str, str] = {}
    if backend_fallback:
        headers[_FALLBACK_HEADER] = backend_fallback
        if isinstance(payload, dict):
            payload = dict(payload)
            payload.setdefault("source", "fixture")
            payload["backend_fallback"] = backend_fallback
    return JSONResponse(
        status_code=status_code,
        content={
            "code": status_code if status_code < 300 else 200,
            "data": payload,
            "message": message,
        },
        headers=headers or None,
    )


def _raise_stub(exc: StubDomainError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "code": exc.http_status,
            "data": {"code": exc.code, "message": exc.message},
            "message": exc.message,
        },
    )


def _raise_weaver(exc: WeaverDomainError) -> JSONResponse:
    """与 stub 错误同形：``{code, data:{code,message}, message}``，便于 picc 统一处理。"""
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "code": exc.http_status,
            "data": {"code": exc.code, "message": exc.message},
            "message": exc.message,
        },
    )


def _not_implemented(feature: str) -> None:
    raise HTTPException(
        status_code=501,
        detail={
            "code": "not_implemented",
            "message": f"{feature} 尚未实现",
            "feature": feature,
        },
    )


def _backend_mode() -> str:
    """``stub`` | ``weaver`` | ``auto``（见 ``approval_backend``）。"""
    return approval_backend()


def _force_stub() -> bool:
    return _backend_mode() == "stub"


def _force_weaver() -> bool:
    return _backend_mode() == "weaver"


def _allow_fixture_helpers() -> bool:
    """posts/me · adopt · runs · writebacks · sample：stub / auto 可用 fixture。"""
    return not _force_weaver()


def _uses_weaver_path() -> bool:
    """weaver 强制，或 auto 优先走领域服务（不可用可回退 stub）。"""
    return _backend_mode() in {"weaver", "auto"}


def _oidc_present(
    oidc_authorization: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
) -> bool:
    """请求头、用户字段或 ``KSYUN_OA_PORTAL_OIDC_AUTH`` 任一有值 → 视为已配个人 OIDC。"""
    if (oidc_authorization or "").strip():
        return True
    if str(os.environ.get("KSYUN_OA_PORTAL_OIDC_AUTH") or "").strip():
        return True
    if user:
        block = user.get("portal_oidc")
        if isinstance(block, dict) and str(
            block.get("authorization") or block.get("OidcAuthorization") or ""
        ).strip():
            return True
        if str(
            user.get("oidc_authorization") or user.get("OidcAuthorization") or ""
        ).strip():
            return True
    return False


async def _dispatch_core(
    *,
    weaver: Callable[[], Awaitable[Any]],
    stub: Callable[[], Any],
    status_code: int = 200,
    message: str = "ok",
    oidc_authorization: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
) -> Any:
    """stub → fixture；weaver → 仅 Portal；auto → Portal。

    auto 且已配个人 OIDC 时：**不再**静默回退 fixture（503），避免 OIDC 联调误看假待办。
    auto 且无 OIDC 时：仍回退 fixture（picc 无 OA 也能联调）。
    """
    mode = _backend_mode()
    if mode == "stub":
        try:
            return _ok(stub(), status_code=status_code, message=message)
        except StubDomainError as exc:
            return _raise_stub(exc)

    try:
        return _ok(await weaver(), status_code=status_code, message=message)
    except WeaverUnavailableError as exc:
        if mode == "weaver" or _oidc_present(oidc_authorization, user):
            return _raise_weaver(exc)
        # auto + 无 OIDC：回退 stub，保留 fixture source，并标记 backend_fallback
        try:
            return _ok(
                stub(),
                status_code=status_code,
                message=message,
                backend_fallback="stub",
            )
        except StubDomainError as stub_exc:
            return _raise_stub(stub_exc)
    except WeaverDomainError as exc:
        return _raise_weaver(exc)


# ---------------------------------------------------------------------------
# Bodies
# ---------------------------------------------------------------------------


class SubmitBody(BaseModel):
    action: str = Field(..., description="approve | reject | return")
    comment: str = ""
    idempotency_key: Optional[str] = None
    sys_code: str = ""
    workflow_name: str = ""
    business_key: str = ""
    mobile_wflow_url: str = ""
    reject_node_id: str = ""


class ManualBody(BaseModel):
    reason: str = ""


class AdoptChange(BaseModel):
    field_key: str
    new_value: str
    source: str = "ocr_accepted"


class AdoptBody(BaseModel):
    mode: str = "adopt"
    action: str = "approve"
    comment: str = ""
    changes: List[AdoptChange] = Field(default_factory=list)
    uncs_acked: List[str] = Field(default_factory=list)
    idempotency_key: Optional[str] = None


class ReviewRunBody(BaseModel):
    force: bool = False


class TrialRunItem(BaseModel):
    """差旅报销等扩展试跑条目（兼容 camelCase）。"""

    request_id: Optional[str] = None
    requestId: Optional[str] = None
    flow_id: Optional[str] = None
    flowId: Optional[str] = None
    workflow_id: Optional[str] = None
    workflowId: Optional[str] = None
    agent_id: Optional[str] = None
    agentId: Optional[str] = None

    def as_mapping(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id or self.requestId,
            "requestId": self.requestId or self.request_id,
            "flow_id": self.flow_id or self.flowId,
            "flowId": self.flowId or self.flow_id,
            "workflow_id": self.workflow_id or self.workflowId,
            "workflowId": self.workflowId or self.workflow_id,
            "agent_id": self.agent_id or self.agentId,
            "agentId": self.agentId or self.agent_id,
        }


class TrialRunsBody(BaseModel):
    """picc / 事件中心试跑：request_ids（出差）或 items（报销带 flowId）。"""

    request_ids: List[str] = Field(default_factory=list)
    items: List[TrialRunItem] = Field(default_factory=list)
    force: bool = False


class WritebackBody(BaseModel):
    changes: List[Dict[str, Any]] = Field(default_factory=list)
    note: str = ""


class SampleBody(BaseModel):
    verdict: str = Field(..., description="ok | doubt | bad")
    note: str = ""
    recall_same_type: bool = False


class BatchBody(BaseModel):
    case_ids: List[str] = Field(default_factory=list)
    action: str = "approve"
    comment: str = ""
    reason: str = ""


class RadiusBody(BaseModel):
    max_amount: Optional[float] = None
    expense_types: Optional[List[str]] = None
    auto_level: Optional[str] = None
    conf_threshold: Optional[float] = None
    enabled: Optional[bool] = None


class PreferenceBody(BaseModel):
    pref: str = ""
    note: str = ""


class RecallBody(BaseModel):
    note: str = ""
    scope: str = "same_type"


class RuleSuggestionBody(BaseModel):
    suggestion: str = ""
    kind: str = "radius"
    note: str = ""


class InternalPrecheckCreateBody(BaseModel):
    capability_key: str
    review_generation: int
    owner_user_id: int
    task_uuid: str
    request_key: str
    source_ref: Optional[Dict[str, Any]] = None


def _raise_internal_precheck(exc: InternalPrecheckError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.status_code,
            "data": {"error_code": exc.error_code, "message": exc.message},
            "message": exc.message,
        },
    )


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


async def _default_load_user(session: AsyncSession, user_id: int):
    from app.models.user import User

    result = await session.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()


async def _default_load_primary_route_id(session: AsyncSession, source_key: str) -> Optional[str]:
    result = await session.execute(
        select(EventRoute).where(
            EventRoute.enabled.is_(True),
            or_(
                EventRoute.source_key == source_key,
                EventRoute.source_key.is_(None),
            ),
        )
    )
    routes = list(result.scalars().all())
    primary = select_primary_route(routes)
    return str(primary.id) if primary else None


async def _create_internal_precheck(
    session: AsyncSession,
    *,
    producer_user_id: int,
    body: Dict[str, Any],
) -> Any:
    async def load_user(uid: int):
        return await _default_load_user(session, uid)

    async def load_primary_route_id(source_key: str) -> Optional[str]:
        return await _default_load_primary_route_id(session, source_key)

    async def enqueue(event_id: str) -> None:
        await enqueue_event_dispatch(event_id)

    return await create_or_replay(
        session,
        producer_user_id=producer_user_id,
        body=body,
        load_user=load_user,
        load_primary_route_id=load_primary_route_id,
        enqueue=enqueue,
    )


async def _get_internal_precheck(
    session: AsyncSession,
    *,
    producer_user_id: int,
    request_key: str,
) -> Any:
    return await get_by_request_key(
        session,
        producer_user_id=producer_user_id,
        request_key=request_key,
    )


@router.post("/internal/prechecks", summary="内部预审：创建或重放")
async def post_internal_precheck(
    body: InternalPrecheckCreateBody,
    producer_user_id: int = Depends(require_picc_integration),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    try:
        event = await _create_internal_precheck(
            db,
            producer_user_id=producer_user_id,
            body=body.model_dump(),
        )
        await db.commit()
    except InternalPrecheckError as exc:
        await db.rollback()
        return _raise_internal_precheck(exc)
    payload = precheck_public_payload(event, review_content=None)
    return _ok(payload)


@router.get("/internal/prechecks/{request_key}", summary="内部预审：按 request_key 查询")
async def get_internal_precheck(
    request_key: str,
    producer_user_id: int = Depends(require_picc_integration),
    db: AsyncSession = Depends(get_db_session, scope="function"),
) -> Any:
    try:
        event = await _get_internal_precheck(
            db,
            producer_user_id=producer_user_id,
            request_key=request_key,
        )
    except InternalPrecheckError as exc:
        return _raise_internal_precheck(exc)
    return _ok(precheck_public_payload(event))


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------


@router.get("/inbox", summary="四队列待办")
async def inbox(
    role: str = Query("decide"),
    q: Optional[str] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    return await _dispatch_core(
        weaver=lambda: service.list_inbox(
            user,
            role=role,  # type: ignore[arg-type]
            q=q,
            cursor=cursor,
            limit=limit,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
        ),
        stub=lambda: get_approval_domain().list_inbox(
            role=role, q=q or "", cursor=cursor, limit=limit
        ),
        oidc_authorization=oidc_authorization,
        user=user,
    )


@router.get("/stats", summary="队列统计条")
async def stats(
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    return await _dispatch_core(
        weaver=lambda: service.get_stats(
            user,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
        ),
        stub=lambda: get_approval_domain().get_stats(),
        oidc_authorization=oidc_authorization,
        user=user,
    )


@router.get("/posts/me", summary="岗位运行卡")
async def posts_me(
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("posts.me")
    return _ok(
        get_approval_domain().get_post_me(
            user_id=user.get("user_id"),
            user_name=str(user.get("user_name") or ""),
        )
    )


@router.patch("/posts/me/radius", summary="调自动半径")
async def patch_posts_me_radius(
    body: RadiusBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("posts.me.radius")
    try:
        return _ok(
            get_approval_domain().update_radius(
                max_amount=body.max_amount,
                expense_types=body.expense_types,
                auto_level=body.auto_level,
                conf_threshold=body.conf_threshold,
                enabled=body.enabled,
            )
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.get("/cases/{case_id}", summary="案卷聚合")
async def get_case(
    case_id: str,
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    return await _dispatch_core(
        weaver=lambda: service.get_case(
            user,
            case_id,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
        ),
        stub=lambda: get_approval_domain().get_case(case_id),
        oidc_authorization=oidc_authorization,
        user=user,
    )


@router.post("/cases/{case_id}/refresh-snapshot", summary="刷新读单快照")
async def refresh_snapshot(
    case_id: str,
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    # weaver/auto：service.refresh_snapshot → get_case → fetch_detail（不 501）
    return await _dispatch_core(
        weaver=lambda: service.refresh_snapshot(
            user,
            case_id,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
        ),
        stub=lambda: get_approval_domain().refresh_snapshot(case_id),
        oidc_authorization=oidc_authorization,
        user=user,
    )


@router.post("/cases/{case_id}/submit", summary="审批流转提交")
async def submit_case(
    case_id: str,
    body: SubmitBody,
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    return await _dispatch_core(
        weaver=lambda: service.submit_case(
            user,
            case_id,
            action=body.action,
            comment=body.comment,
            idempotency_key=body.idempotency_key,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
            sys_code=body.sys_code,
            workflow_name=body.workflow_name,
            business_key=body.business_key,
            mobile_wflow_url=body.mobile_wflow_url,
            reject_node_id=body.reject_node_id,
        ),
        stub=lambda: get_approval_domain().submit(
            case_id,
            action=body.action,
            comment=body.comment,
            idempotency_key=body.idempotency_key,
            operator=_operator(user),
        ),
        oidc_authorization=oidc_authorization,
        user=user,
    )


@router.get("/cases/{case_id}/timeline", summary="案卷时间线")
async def timeline(
    case_id: str,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    # weaver：空列表（不 501、不静默 fixture）；stub/auto 有 fixture 则返回
    if _force_weaver():
        return _ok({"case_id": case_id, "items": [], "source": "weaver"})
    try:
        return _ok(get_approval_domain().get_timeline(case_id))
    except StubDomainError as exc:
        if _force_stub():
            return _raise_stub(exc)
        return _ok({"case_id": case_id, "items": [], "source": "weaver"})


@router.post("/cases/{case_id}/manual", summary="转人工")
async def manual_case(
    case_id: str,
    body: ManualBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    try:
        return _ok(
            get_approval_domain().manual(
                case_id, reason=body.reason, operator=_operator(user)
            )
        )
    except StubDomainError as exc:
        if _force_stub():
            return _raise_stub(exc)
        return _ok(
            {
                "ok": True,
                "case_id": case_id,
                "status": "manual",
                "reason": body.reason,
                "source": "weaver",
            }
        )


@router.post("/cases/{case_id}/adopt", summary="一键采纳")
async def adopt_case(
    case_id: str,
    body: AdoptBody,
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    changes = [c.model_dump() for c in body.changes]

    def _stub_adopt() -> Any:
        return get_approval_domain().adopt(
            case_id,
            mode=body.mode,
            action=body.action,
            comment=body.comment,
            changes=changes,
            uncs_acked=list(body.uncs_acked),
            idempotency_key=body.idempotency_key,
            operator=_operator(user),
        )

    if _force_stub():
        try:
            return _ok(_stub_adopt())
        except StubDomainError as exc:
            return _raise_stub(exc)

    try:
        return _ok(
            await service.adopt_case(
                user,
                case_id,
                mode=body.mode,
                action=body.action,
                comment=body.comment,
                changes=changes,
                uncs_acked=list(body.uncs_acked),
                idempotency_key=body.idempotency_key,
                oidc_authorization=oidc_authorization,
                oidc_authorization_mode=oidc_authorization_mode,
            )
        )
    except WeaverUnavailableError as exc:
        if _force_weaver():
            return _raise_weaver(exc)
        try:
            return _ok(_stub_adopt(), backend_fallback="stub")
        except StubDomainError as stub_exc:
            return _raise_stub(stub_exc)
    except WeaverDomainError as exc:
        return _raise_weaver(exc)


@router.get("/cases/{case_id}/review/latest", summary="读取已有差旅预审结论")
async def review_latest(
    case_id: str,
    request: Request,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    """只读：有结论则返回 ``review_content``（含 checks）；无则 ``status=missing``。

    不触发 Agent、不读 OA。供 picc 打开案卷灌检查清单。
    """
    await _optional_gate(user)
    if _force_stub() or not _uses_weaver_path():
        return _ok(
            {
                "case_id": case_id,
                "status": "missing",
                "review_content": None,
            }
        )
    try:
        data = await get_domain_service().get_latest_travel_review(user, case_id)
        await audit_approval_outcome_reads(request, data, channel="读取已有结论")
        return _ok(data)
    except WeaverDomainError as exc:
        return _raise_weaver(exc)


@router.post("/cases/{case_id}/review/runs", summary="启动预审")
async def review_runs(
    case_id: str,
    body: ReviewRunBody,
    request: Request,
    user: Dict[str, Any] = Depends(require_api_key),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    if _force_stub() or not _uses_weaver_path():
        try:
            return _ok(
                get_approval_domain().start_review_run(case_id, force=body.force),
                status_code=202,
                message="accepted",
            )
        except StubDomainError as exc:
            return _raise_stub(exc)

    # weaver / auto：差旅预审真链路（读单 → 结论卡）
    try:
        data = await get_domain_service().start_review_run(
            user,
            case_id,
            force=body.force,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
            user_id=_owner_user_id(user),
        )
        await audit_approval_outcome_reads(request, data, channel="预审启动")
        return _ok(data, status_code=202, message="accepted")
    except WeaverUnavailableError as exc:
        if _force_weaver() or _oidc_present(oidc_authorization, user):
            return _raise_weaver(exc)
        try:
            return _ok(
                get_approval_domain().start_review_run(case_id, force=body.force),
                status_code=202,
                message="accepted",
                backend_fallback="stub",
            )
        except StubDomainError as stub_exc:
            return _raise_stub(stub_exc)
    except WeaverDomainError as exc:
        return _raise_weaver(exc)


@router.get("/cases/{case_id}/review/runs/{run_id}", summary="轮询预审")
async def get_review_run(
    case_id: str,
    run_id: str,
    request: Request,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    # 真 run 以 tr_ 前缀；否则走 stub fixture
    if str(run_id).startswith("tr_") and _uses_weaver_path() and not _force_stub():
        try:
            data = await get_domain_service().get_review_run(user, case_id, run_id)
            await audit_approval_outcome_reads(request, data, channel="预审轮询")
            return _ok(data)
        except WeaverDomainError as exc:
            return _raise_weaver(exc)

    if not _allow_fixture_helpers() and not str(run_id).startswith("tr_"):
        _not_implemented("review.runs.get")
    try:
        domain = get_approval_domain()
        rec = domain.get_review_run(case_id, run_id)
        if str(rec.get("status") or "") == "pending" and hasattr(domain, "advance_review_run"):
            rec = domain.advance_review_run(run_id)
        await audit_approval_outcome_reads(request, rec, channel="预审轮询")
        return _ok(rec)
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.post("/trial-runs", summary="试跑：按 requestId / items 批量启动预审")
async def trial_runs(
    body: TrialRunsBody,
    request: Request,
    user: Dict[str, Any] = Depends(require_api_key),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    """picc 试跑入口：出差传 request_ids；报销传 items（含 flowId + agent_id）。"""
    await _optional_gate(user)
    ids = [str(x).strip() for x in (body.request_ids or []) if str(x).strip()]
    item_maps = [it.as_mapping() for it in (body.items or [])]
    if not ids and not item_maps:
        raise HTTPException(status_code=400, detail="request_ids 或 items 不能都为空")
    if _force_stub():
        _not_implemented("trial.runs")
    try:
        data = await get_domain_service().start_trial_runs(
            user,
            request_ids=ids,
            items=item_maps or None,
            force=body.force,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
            user_id=_owner_user_id(user),
        )
        await audit_approval_outcome_reads(request, data, channel="预审启动")
        return _ok(data, status_code=202, message="accepted")
    except WeaverUnavailableError as exc:
        return _raise_weaver(exc)
    except WeaverDomainError as exc:
        return _raise_weaver(exc)


@router.post("/cases/{case_id}/approve/runs", summary="启动审批建议")
async def approve_runs(
    case_id: str,
    body: ReviewRunBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("approve.runs")
    try:
        return _ok(
            get_approval_domain().start_approve_run(case_id, force=body.force),
            status_code=202,
            message="accepted",
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.get("/cases/{case_id}/approve/runs/{run_id}", summary="轮询审批建议")
async def get_approve_run(
    case_id: str,
    run_id: str,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("approve.runs.get")
    try:
        domain = get_approval_domain()
        rec = domain.get_approve_run(case_id, run_id)
        if str(rec.get("status") or "") == "pending" and hasattr(domain, "advance_approve_run"):
            rec = domain.advance_approve_run(run_id)
        return _ok(rec)
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.post("/cases/{case_id}/writebacks", summary="确认写入")
async def writebacks(
    case_id: str,
    body: WritebackBody,
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)

    def _stub_wb() -> Any:
        return get_approval_domain().start_writeback(
            case_id, changes=body.changes, note=body.note
        )

    if _force_stub():
        try:
            return _ok(_stub_wb(), status_code=202, message="accepted")
        except StubDomainError as exc:
            return _raise_stub(exc)

    try:
        started = await service.enqueue_writeback(
            user,
            case_id,
            changes=body.changes,
            note=body.note,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
        )
        return _ok(started, status_code=202, message="accepted")
    except WeaverUnavailableError as exc:
        if _force_weaver():
            return _raise_weaver(exc)
        try:
            return _ok(_stub_wb(), status_code=202, message="accepted", backend_fallback="stub")
        except StubDomainError as stub_exc:
            return _raise_stub(stub_exc)
    except WeaverDomainError as exc:
        return _raise_weaver(exc)


@router.get("/cases/{case_id}/writebacks/{writeback_id}", summary="轮询写入")
async def get_writeback(
    case_id: str,
    writeback_id: str,
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
) -> Any:
    await _optional_gate(user)

    def _stub_get() -> Any:
        return get_approval_domain().get_writeback(case_id, writeback_id)

    if _force_stub():
        try:
            return _ok(_stub_get())
        except StubDomainError as exc:
            return _raise_stub(exc)

    try:
        return _ok(service.get_writeback(case_id, writeback_id))
    except WeaverUnavailableError as exc:
        if _force_weaver():
            return _raise_weaver(exc)
        try:
            return _ok(_stub_get(), backend_fallback="stub")
        except StubDomainError as stub_exc:
            return _raise_stub(stub_exc)
    except WeaverDomainError as exc:
        return _raise_weaver(exc)


@router.post("/cases/{case_id}/sample", summary="抽查")
async def sample_case(
    case_id: str,
    body: SampleBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("sample")
    try:
        return _ok(
            get_approval_domain().sample(
                case_id,
                verdict=body.verdict,
                note=body.note,
                recall_same_type=body.recall_same_type,
            ),
            status_code=202,
            message="accepted",
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.post("/batch/adopt", summary="批量采纳")
async def batch_adopt(
    body: BatchBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("batch.adopt")
    try:
        return _ok(
            get_approval_domain().batch_adopt(
                list(body.case_ids),
                action=body.action,
                comment=body.comment,
                operator=_operator(user),
            )
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.post("/batch/manual", summary="批量转人工")
async def batch_manual(
    body: BatchBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("batch.manual")
    try:
        return _ok(
            get_approval_domain().batch_manual(
                list(body.case_ids),
                reason=body.reason or body.comment,
                operator=_operator(user),
            )
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.post("/cases/{case_id}/preferences", summary="显式偏好反馈")
async def case_preferences(
    case_id: str,
    body: PreferenceBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("preferences")
    try:
        return _ok(
            get_approval_domain().set_preferences(
                case_id,
                pref=body.pref,
                note=body.note,
                operator=_operator(user),
            )
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.post("/cases/{case_id}/recall", summary="召回同类")
async def case_recall(
    case_id: str,
    body: RecallBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("recall")
    try:
        return _ok(
            get_approval_domain().recall(
                case_id,
                note=body.note,
                scope=body.scope,
                operator=_operator(user),
            )
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.post("/cases/{case_id}/rule-suggestions", summary="规则/阈值建议")
async def case_rule_suggestions(
    case_id: str,
    body: RuleSuggestionBody,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("rule_suggestions")
    try:
        return _ok(
            get_approval_domain().rule_suggestions(
                case_id,
                suggestion=body.suggestion,
                kind=body.kind,
                note=body.note,
                operator=_operator(user),
            )
        )
    except StubDomainError as exc:
        return _raise_stub(exc)


@router.get("/cases/{case_id}/attachments/{att_id}", summary="附件代理")
async def case_attachment(
    case_id: str,
    att_id: str,
    user: Dict[str, Any] = Depends(require_api_key),
) -> Any:
    await _optional_gate(user)
    if not _allow_fixture_helpers():
        _not_implemented("attachments")
    try:
        meta = get_approval_domain().get_attachment(case_id, att_id)
    except StubDomainError as exc:
        return _raise_stub(exc)
    if not meta.get("bytes_available"):
        return JSONResponse(
            status_code=501,
            content={
                "code": 501,
                "data": meta,
                "message": meta.get("message") or "附件字节流尚未代理",
            },
        )
    return _ok(meta)


@router.get("/cases/{case_id}/open-authorized", summary="在泛微打开（已鉴权 URL）")
async def case_open_authorized(
    case_id: str,
    user: Dict[str, Any] = Depends(require_api_key),
    service: SmartApprovalDomainService = Depends(get_domain_service),
    oidc_authorization: Optional[str] = Header(None, alias="Oidc-Authorization"),
    oidc_authorization_mode: Optional[str] = Header(None, alias="Oidc-Authorization-Mode"),
) -> Any:
    await _optional_gate(user)
    # stub：fixture 占位 URL；weaver/auto：详情里的真实 open_in_weaver_url（禁止 example.invalid）
    if _force_stub():
        try:
            return _ok(get_approval_domain().open_authorized(case_id))
        except StubDomainError as exc:
            return _raise_stub(exc)
    return await _dispatch_core(
        weaver=lambda: service.open_authorized(
            user,
            case_id,
            oidc_authorization=oidc_authorization,
            oidc_authorization_mode=oidc_authorization_mode,
        ),
        stub=lambda: get_approval_domain().open_authorized(case_id),
        oidc_authorization=oidc_authorization,
        user=user,
    )
