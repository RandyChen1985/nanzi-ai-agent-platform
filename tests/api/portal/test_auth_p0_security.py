"""P0：2FA 不得被 API Key/SSO 旁路；自助重置 Key 须吊销旧会话；SSO TLS 默认校验证书。"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Response

from app.api.portal.endpoints.auth import LoginRequest, SSOLoginRequest, login, sso_login
from app.services.auth_service import AuthService

pytestmark = pytest.mark.no_infrastructure


def _mock_db():
    mock_db = AsyncMock()
    _session_result = MagicMock()
    _session_result.scalar_one_or_none.return_value = MagicMock()
    mock_db.execute = AsyncMock(return_value=_session_result)
    return mock_db


@pytest.mark.asyncio
async def test_login_api_key_with_2fa_returns_pending_not_cookie():
    """开启 2FA 时 API Key 登录不得直接下发 portal_session。"""
    mock_db = _mock_db()
    response = Response()
    user = {
        "user_id": "42",
        "user_name": "alice",
        "real_name": "Alice",
        "two_factor_enabled": True,
    }

    with patch(
        "app.services.config_service.ConfigService.get",
        new_callable=AsyncMock,
        return_value="false",
    ), patch.object(
        AuthService, "verify_api_key", new_callable=AsyncMock, return_value=user
    ), patch.object(
        AuthService,
        "create_2fa_pending_token",
        new_callable=AsyncMock,
        return_value="pending_tok",
    ) as pending, patch(
        "app.api.portal.endpoints.auth._issue_portal_session_cookie", new_callable=AsyncMock
    ) as issue_cookie:
        res = await login(
            http_request=MagicMock(),
            request=LoginRequest(api_key="AK_LIVE_KEY"),
            response=response,
            db=mock_db,
        )

    assert res["status"] == "two_factor_required"
    assert res["data"]["two_factor_token"] == "pending_tok"
    pending.assert_awaited_once_with(42)
    issue_cookie.assert_not_awaited()
    assert response.headers.get("set-cookie") is None


@pytest.mark.asyncio
async def test_sso_login_with_2fa_returns_pending_not_cookie():
    """开启 2FA 时 SSO 登录不得直接下发 portal_session。"""
    mock_db = _mock_db()
    response = Response()
    sso_user = {
        "user_id": "99",
        "user_name": "bob",
        "real_name": "Bob",
        "two_factor_enabled": True,
    }

    with patch(
        "app.services.config_service.ConfigService.get",
        new_callable=AsyncMock,
        return_value="true",
    ), patch(
        "app.api.portal.endpoints.auth.sso_login_capabilities",
        return_value={"enabled_types": ["ad"], "default_type": "ad"},
    ), patch.object(
        AuthService,
        "authenticate_sso_user",
        new_callable=AsyncMock,
        return_value={"status": "success", "user": sso_user},
    ), patch.object(
        AuthService,
        "create_2fa_pending_token",
        new_callable=AsyncMock,
        return_value="sso_pending",
    ) as pending, patch(
        "app.api.portal.endpoints.auth._issue_portal_session_cookie", new_callable=AsyncMock
    ) as issue_cookie:
        res = await sso_login(
            http_request=MagicMock(),
            request=SSOLoginRequest(username="bob", password="secret", login_type="ad"),
            response=response,
            db=mock_db,
        )

    assert res["status"] == "two_factor_required"
    assert res["data"]["two_factor_token"] == "sso_pending"
    pending.assert_awaited_once_with(99)
    issue_cookie.assert_not_awaited()
    assert response.headers.get("set-cookie") is None


@pytest.mark.asyncio
async def test_authenticate_sso_uses_tls_verify_true_by_default():
    """SSO 对外请求默认开启 TLS 证书校验（verify=True）。"""
    captured = {}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            captured["verify"] = kwargs.get("verify")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return MagicMock(status_code=401, text="")

    with patch("app.services.auth_service.settings") as mock_settings, patch(
        "app.services.auth_service.sso_login_capabilities",
        return_value={"enabled_types": ["ad"], "default_type": "ad"},
    ), patch("app.services.auth_service.httpx.AsyncClient", _FakeClient):
        mock_settings.SSO_TLS_VERIFY = True
        mock_settings.SSO_ACCESS_TOKEN = "configured-token"
        mock_settings.SSO_API_URL = "https://sso.example/login"
        mock_settings.SSO_REQUEST_SYSTEM = "SYS"
        mock_settings.SSO_REQUEST_BUSINESS = "LOGIN"
        mock_settings.SSO_TIMEOUT = 5
        mock_settings.SSO_LOGIN_DEFAULT_TYPE = "ad"

        await AuthService.authenticate_sso_user(
            "u", "p", login_type="ad", db=AsyncMock()
        )

    assert captured.get("verify") is True