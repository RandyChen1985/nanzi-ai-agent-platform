"""应用开放安全调用入口。

未完成开放安全配置（无凭证且未勾选能力包）的 App：**一律拒绝** gate / invoke /
目录读 / 外链票等能力调用（不再保留旧门禁旁路）。

已配置后：

- 会话调用（门户登录或用户 API Key）：只验停用与能力包，不验出口 IP。
- 机器调用：请求头 ``X-App-Id`` + ``X-App-Secret``，再验凭证、停用、能力包与来源 IP。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import Header, HTTPException, Request, Response

from app.services.app_center.open_security import (
    AppOpenSecurityError,
    assert_machine_call_allowed,
    assert_session_capability_allowed,
    is_open_security_configured,
    load_stored_app_secret_hash,
    verify_app_secret,
)
from app.services.auth_service import AuthService

APP_ID_HEADER = "X-App-Id"
APP_SECRET_HEADER = "X-App-Secret"

__all__ = [
    "APP_ID_HEADER",
    "APP_SECRET_HEADER",
    "AppOpenSecurityError",
    "assert_app_open_call",
    "assert_machine_call_allowed",
    "assert_session_capability_allowed",
    "authenticate_portal_session",
    "is_open_security_configured",
    "require_app_caller",
]


def assert_app_open_call(
    *,
    machine: bool,
    runtime_enabled: bool,
    enabled_packs,
    operation: str,
    secret_hash_ok: bool = True,
    allowlist=None,
    client_ip: str = "",
) -> None:
    """按调用方类型分流。machine=False 时忽略 allowlist 与 client_ip。"""
    if machine:
        assert_machine_call_allowed(
            runtime_enabled=runtime_enabled,
            secret_hash_ok=secret_hash_ok,
            allowlist=allowlist,
            enabled_packs=enabled_packs,
            operation=operation,
            client_ip=client_ip,
        )
        return
    assert_session_capability_allowed(
        runtime_enabled=runtime_enabled,
        enabled_packs=enabled_packs,
        operation=operation,
    )


def _secret_header_present(value: Optional[str]) -> bool:
    return bool((value or "").strip())


def machine_caller(app_id: str) -> Dict[str, Any]:
    """机器调用主体。带上打开权限，让后续旧门禁不再向人的会话要登录。"""
    from app.services.app_center.catalog import APP_CENTER_OPEN_PERM, open_permission_code

    key = (app_id or "").strip()
    return {
        "user_id": -1,
        "user_name": f"app:{key}",
        "role": "app",
        "auth_mode": "app_secret",
        "app_id": key,
        "permissions": [APP_CENTER_OPEN_PERM, open_permission_code(key)],
    }


async def authenticate_portal_session(
    request: Request,
    response: Response,
    api_key_header: Optional[str],
    authorization: Optional[str],
) -> Dict[str, Any]:
    """会话路径：门户 Cookie / 用户 API Key。测试可替换本函数，避免连库。"""
    from app.core.dependencies import require_api_key
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        return await require_api_key(request, response, api_key_header, authorization, db)


async def _assert_machine_request(
    request: Request,
    *,
    app_id: str,
    operation: str,
    record: Any,
    x_app_id: Optional[str],
    x_app_secret: str,
) -> None:
    supplied_id = (x_app_id or "").strip()
    if not supplied_id or supplied_id != (app_id or "").strip():
        raise AppOpenSecurityError(
            "app_id_mismatch",
            "X-App-Id 与路径中的应用不一致",
            http_status=403,
        )
    stored_hash = await load_stored_app_secret_hash(app_id)
    secret_ok = verify_app_secret((x_app_secret or "").strip(), stored_hash)
    assert_machine_call_allowed(
        runtime_enabled=bool(record.runtime_enabled),
        secret_hash_ok=secret_ok,
        allowlist=record.app_ip_allowlist,
        enabled_packs=record.open_capability_packs,
        operation=operation,
        client_ip=AuthService.resolve_client_ip(request),
    )


def require_app_caller(operation: str):
    """能力调用必须先完成开放安全配置；未配置视为已停用该调用面。"""

    async def _require_app_caller(
        request: Request,
        response: Response,
        app_id: str,
        x_app_id: Optional[str] = Header(default=None, alias=APP_ID_HEADER),
        x_app_secret: Optional[str] = Header(default=None, alias=APP_SECRET_HEADER),
        api_key_header: Optional[str] = Header(default=None, alias="X-API-Key"),
        authorization: Optional[str] = Header(default=None, alias="Authorization"),
    ) -> Dict[str, Any]:
        from app.services.app_center.catalog import get_app_record_from_db

        record = await get_app_record_from_db(app_id)
        configured = record is not None and is_open_security_configured(
            has_secret=bool(record.has_app_secret),
            enabled_packs=record.open_capability_packs,
        )
        try:
            if _secret_header_present(x_app_secret):
                if not configured or record is None:
                    raise AppOpenSecurityError(
                        "open_security_required",
                        "应用未完成开放安全配置，能力调用已停用",
                        http_status=403,
                    )
                await _assert_machine_request(
                    request,
                    app_id=app_id,
                    operation=operation,
                    record=record,
                    x_app_id=x_app_id,
                    x_app_secret=x_app_secret or "",
                )
                return machine_caller(app_id)
            user = await authenticate_portal_session(
                request,
                response,
                api_key_header,
                authorization,
            )
            if record is None:
                # 交给下游 gate / 详情返回 unknown_app
                return user
            if not configured:
                raise AppOpenSecurityError(
                    "open_security_required",
                    "应用未完成开放安全配置，能力调用已停用",
                    http_status=403,
                )
            assert_session_capability_allowed(
                runtime_enabled=bool(record.runtime_enabled),
                enabled_packs=record.open_capability_packs,
                operation=operation,
            )
            return user
        except AppOpenSecurityError as err:
            raise HTTPException(
                status_code=err.http_status,
                detail={"code": err.code, "message": err.message},
            ) from err

    return _require_app_caller
