"""标准 OAuth2 授权码（Authorization Code + PKCE）登录端点。

路由挂在 ``/api/portal/auth/oauth2``：
- ``GET /login``：生成 state/PKCE 并跳转授权端点；
- ``GET /callback``：校验 state、服务端换 token、读取 UserInfo、落地账号；
- ``GET /2fa-context``：OAuth2 已通过但平台开启 2FA 时，返回待验证用户名。
- ``POST /2fa/cancel``：取消 OAuth2 2FA，失效票据与待绑定上下文并删除 cookie。

所有失败都以 ``/login?oauth2_error=<reason>`` 返回，只有原因码进入日志，
不记录 access token、Client Secret 或 UserInfo 原文。
"""

from __future__ import annotations

import hmac
import logging
import secrets
from typing import Dict, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.portal.endpoints.auth import (
    _client_ip,
    _issue_portal_session_cookie,
    _user_agent,
)
from app.core.dependencies import is_secure_request as _is_secure_request
from app.core.orm import get_db_session
from app.core.redis import get_redis
from app.services.app_public_url_service import get_app_public_url
from app.services.auth_service import AuthService
from app.services.login_log_service import LoginLogService
from app.services.oauth2_config import (
    build_oauth2_callback_url,
    load_oauth2_config,
    oauth2_login_available,
)
from app.services.oauth2_login import (
    OAUTH2_2FA_COOKIE_NAME,
    OAUTH2_2FA_COOKIE_PATH,
    OAUTH2_PENDING_CONTEXT_PREFIX,
    OAUTH2_STATE_COOKIE_NAME,
    OAUTH2_STATE_COOKIE_PATH,
    OAUTH2_STATE_TTL_SECONDS,
    OAuth2AuthError,
    OAuth2LoginService,
    build_authorization_url,
    consume_oauth2_state,
    generate_pkce_pair,
    safe_next_path,
    save_oauth2_pending_context,
    save_oauth2_state,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_LOGIN_PATH = "/login"
_FALLBACK_USER_NAME = "(oauth2)"


def _clear_state_cookie(request: Request, response: RedirectResponse) -> None:
    response.delete_cookie(
        OAUTH2_STATE_COOKIE_NAME,
        path=OAUTH2_STATE_COOKIE_PATH,
        secure=_is_secure_request(request),
        httponly=True,
        samesite="lax",
    )


def _clear_two_factor_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(
        OAUTH2_2FA_COOKIE_NAME,
        path=OAUTH2_2FA_COOKIE_PATH,
        secure=_is_secure_request(request),
        httponly=True,
        samesite="lax",
    )


def _login_redirect(params: Dict[str, str], request: Request, *, clear_state: bool) -> RedirectResponse:
    query = urlencode({key: value for key, value in params.items() if value})
    response = RedirectResponse(f"{_LOGIN_PATH}?{query}" if query else _LOGIN_PATH, status_code=302)
    if clear_state:
        _clear_state_cookie(request, response)
    return response


def _error_redirect(
    reason: str,
    request: Request,
    *,
    next_path: str = "",
    clear_state: bool = True,
) -> RedirectResponse:
    params = {"oauth2_error": reason}
    if next_path:
        params["next"] = next_path
    return _login_redirect(params, request, clear_state=clear_state)


async def _record_failure(
    request: Request,
    reason: str,
    *,
    user_name: str = "",
    user_id: Optional[int] = None,
) -> None:
    await LoginLogService.record(
        user_name=(user_name or _FALLBACK_USER_NAME)[:64],
        user_id=user_id,
        auth_method="oauth2",
        success=False,
        reason=reason,
        client_ip=_client_ip(request),
        user_agent=_user_agent(request),
    )


@router.get("/login", summary="发起 OAuth2 登录")
async def oauth2_login(request: Request):
    next_path = safe_next_path(request.query_params.get("next"))
    try:
        cfg = await load_oauth2_config()
        public_base = await get_app_public_url()
        if not oauth2_login_available(cfg, public_base):
            return _error_redirect("oauth2_not_configured", request, next_path=next_path)

        callback_url = build_oauth2_callback_url(public_base)
        state = secrets.token_urlsafe(32)
        verifier, challenge = generate_pkce_pair()
        redis = await get_redis()
        saved = redis is not None and await save_oauth2_state(
            redis,
            state,
            {"verifier": verifier, "next": next_path, "redirect_uri": callback_url},
        )
        if not saved:
            logger.warning("OAuth2 state 存储失败（Redis 不可用）")
            return _error_redirect(
                "oauth2_temporarily_unavailable", request, next_path=next_path, clear_state=False
            )

        authorize_url = build_authorization_url(
            cfg,
            state=state,
            code_challenge=challenge,
            redirect_uri=callback_url,
        )
    except OAuth2AuthError as exc:
        return _error_redirect(exc.reason, request, next_path=next_path)
    except Exception:  # noqa: BLE001 - 公开入口不能把内部错误页甩给用户
        logger.exception("发起 OAuth2 登录失败")
        return _error_redirect(
            "oauth2_temporarily_unavailable", request, next_path=next_path, clear_state=False
        )

    response = RedirectResponse(authorize_url, status_code=302)
    # 新一轮 OAuth2 登录开始后，上一轮遗留的 2FA 待验证上下文与 Redis 票据立即作废。
    stale_two_factor_token = request.cookies.get(OAUTH2_2FA_COOKIE_NAME) or ""
    if stale_two_factor_token and len(stale_two_factor_token) <= 512 and redis is not None:
        try:
            await redis.delete(
                f"{OAUTH2_PENDING_CONTEXT_PREFIX}{stale_two_factor_token}",
                f"auth:2fa_pending:{stale_two_factor_token}",
            )
        except Exception:  # noqa: BLE001 - 清理旧票据失败不能阻断新一轮登录
            logger.warning("发起新一轮 OAuth2 登录时清理旧 2FA Redis 票据失败", exc_info=True)
    _clear_two_factor_cookie(request, response)
    response.set_cookie(
        OAUTH2_STATE_COOKIE_NAME,
        state,
        max_age=OAUTH2_STATE_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_secure_request(request),
        path=OAUTH2_STATE_COOKIE_PATH,
    )
    return response


@router.get("/callback", summary="OAuth2 授权回调")
async def oauth2_callback(
    request: Request,
    db: AsyncSession = Depends(get_db_session),
):
    params = request.query_params
    query_state = params.get("state") or ""
    cookie_state = request.cookies.get(OAUTH2_STATE_COOKIE_NAME) or ""

    # state 必须是本次浏览器发起的：query 与 HttpOnly Cookie 绑定后再消费。
    if (
        not query_state
        or not cookie_state
        or len(query_state) > 128
        or len(cookie_state) > 128
        or not hmac.compare_digest(query_state.encode("utf-8"), cookie_state.encode("utf-8"))
    ):
        await _record_failure(request, "oauth2_invalid_state")
        return _error_redirect("oauth2_invalid_state", request)

    redis = await get_redis()
    if redis is None:
        await _record_failure(request, "oauth2_temporarily_unavailable")
        return _error_redirect("oauth2_temporarily_unavailable", request)

    state_payload = await consume_oauth2_state(redis, query_state)
    if state_payload is None:
        await _record_failure(request, "oauth2_invalid_state")
        return _error_redirect("oauth2_invalid_state", request)

    next_path = safe_next_path(state_payload.get("next"))
    provider_error = params.get("error")
    if provider_error:
        reason = "oauth2_cancelled" if provider_error == "access_denied" else "oauth2_provider_error"
        await _record_failure(request, reason)
        return _error_redirect(reason, request, next_path=next_path)

    code = params.get("code") or ""
    if not code:
        await _record_failure(request, "oauth2_invalid_request")
        return _error_redirect("oauth2_invalid_request", request, next_path=next_path)

    verifier = state_payload.get("verifier")
    redirect_uri = state_payload.get("redirect_uri")
    if not isinstance(verifier, str) or not verifier or not isinstance(redirect_uri, str) or not redirect_uri:
        await _record_failure(request, "oauth2_invalid_state")
        return _error_redirect("oauth2_invalid_state", request, next_path=next_path)

    try:
        cfg = await load_oauth2_config()
        public_base = await get_app_public_url()
        expected_callback = build_oauth2_callback_url(public_base)
        if (
            not oauth2_login_available(cfg, public_base)
            or not expected_callback
            or redirect_uri != expected_callback
        ):
            await _record_failure(request, "oauth2_not_configured")
            return _error_redirect("oauth2_not_configured", request, next_path=next_path)

        user = await OAuth2LoginService.complete_login(
            db,
            cfg,
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=verifier,
        )
    except OAuth2AuthError as exc:
        await db.rollback()
        await _record_failure(
            request,
            exc.reason,
            user_name=exc.user_name,
            user_id=exc.user_id,
        )
        return _error_redirect(exc.reason, request, next_path=next_path)
    except Exception:  # noqa: BLE001 - 任何内部异常都按登录失败处理并留日志
        logger.exception("OAuth2 回调处理失败")
        await db.rollback()
        await _record_failure(request, "oauth2_temporarily_unavailable")
        return _error_redirect(
            "oauth2_temporarily_unavailable", request, next_path=next_path
        )

    user_id = int(user["user_id"])
    user_name = str(user.get("user_name") or "")
    pending_binding = user.pop("_oauth2_pending_binding", None) or {}

    try:
        if user.get("two_factor_enabled"):
            token = await AuthService.create_2fa_pending_token(user_id)
            redis = await get_redis()
            saved_context = await save_oauth2_pending_context(
                redis,
                token,
                user_id=user_id,
                provider=str(pending_binding.get("provider") or ""),
                subject=str(pending_binding.get("subject") or ""),
            )
            if not saved_context:
                if redis is not None:
                    await redis.delete(f"auth:2fa_pending:{token}")
                await _record_failure(
                    request,
                    "oauth2_temporarily_unavailable",
                    user_name=user_name,
                    user_id=user_id,
                )
                return _error_redirect(
                    "oauth2_temporarily_unavailable", request, next_path=next_path
                )

            response = _login_redirect(
                {"oauth2_2fa": "1", "next": next_path}, request, clear_state=True
            )
            response.set_cookie(
                OAUTH2_2FA_COOKIE_NAME,
                token,
                max_age=300,
                httponly=True,
                samesite="lax",
                secure=_is_secure_request(request),
                path=OAUTH2_2FA_COOKIE_PATH,
            )
            await LoginLogService.record(
                user_name=user_name[:64],
                user_id=user_id,
                auth_method="oauth2",
                success=True,
                client_ip=_client_ip(request),
                user_agent=_user_agent(request),
            )
            return response

        api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
        if not api_key:
            await _record_failure(
                request,
                "oauth2_temporarily_unavailable",
                user_name=user_name,
                user_id=user_id,
            )
            return _error_redirect(
                "oauth2_temporarily_unavailable", request, next_path=next_path
            )

        response = _login_redirect(
            {"oauth2": "1", "next": next_path}, request, clear_state=True
        )
        await _issue_portal_session_cookie(
            request, response, user_id, user, db, api_key
        )
        await AuthService.record_user_login(user_id, db=db)
        _clear_two_factor_cookie(request, response)
        await LoginLogService.record(
            user_name=user_name[:64],
            user_id=user_id,
            auth_method="oauth2",
            success=True,
            client_ip=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return response
    except Exception:  # noqa: BLE001 - 会话签发/上下文写入失败都回到登录错误页
        logger.exception("OAuth2 登录完成阶段失败")
        await db.rollback()
        await _record_failure(
            request,
            "oauth2_temporarily_unavailable",
            user_name=user_name,
            user_id=user_id,
        )
        return _error_redirect(
            "oauth2_temporarily_unavailable", request, next_path=next_path
        )


@router.get("/2fa-context", summary="读取 OAuth2 待两步验证账号")
async def oauth2_two_factor_context(
    request: Request,
    db: AsyncSession = Depends(get_db_session),
):
    token = request.cookies.get(OAUTH2_2FA_COOKIE_NAME) or ""
    username = (
        await AuthService.peek_2fa_pending_username(token, db=db) if token else ""
    )
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="两步验证已失效，请重新登录",
        )
    return {"status": "success", "data": {"user_name": username}}


@router.post("/2fa/cancel", summary="取消 OAuth2 两步验证")
async def oauth2_two_factor_cancel(request: Request, response: Response):
    """取消时同时失效 2FA 票据与待绑定上下文，避免刷新页面又进入 2FA。"""
    token = request.cookies.get(OAUTH2_2FA_COOKIE_NAME) or ""
    if token and len(token) <= 512:
        try:
            redis = await get_redis()
            if redis is not None:
                await redis.delete(
                    f"{OAUTH2_PENDING_CONTEXT_PREFIX}{token}",
                    f"auth:2fa_pending:{token}",
                )
        except Exception:  # noqa: BLE001 - 清理失败也要让浏览器删掉 Cookie 并返回登录页
            logger.warning("OAuth2 2FA 取消清理 Redis 失败", exc_info=True)
    _clear_two_factor_cookie(request, response)
    return {"status": "success"}
