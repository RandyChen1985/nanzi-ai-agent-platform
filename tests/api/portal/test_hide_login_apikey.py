"""hide_login_apikey=true 时须整体禁用门户 API Key 登录（UI + 接口）。"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, Response

from app.api.portal.endpoints.auth import LoginRequest, login
from app.services.auth_service import AuthService

pytestmark = pytest.mark.no_infrastructure


def _mock_db():
    mock_db = AsyncMock()
    _session_result = MagicMock()
    _session_result.scalar_one_or_none.return_value = MagicMock()
    mock_db.execute = AsyncMock(return_value=_session_result)
    return mock_db


@pytest.mark.asyncio
async def test_api_key_login_rejected_when_hide_login_apikey_enabled():
    """配置开启后，POST /login 携带 api_key 须直接 403，不得验 Key / 发 Cookie。"""
    with (
        patch(
            "app.services.config_service.ConfigService.get",
            new_callable=AsyncMock,
            return_value="true",
        ) as cfg,
        patch.object(AuthService, "verify_api_key", new_callable=AsyncMock) as verify,
        patch(
            "app.api.portal.endpoints.auth._issue_portal_session_cookie",
            new_callable=AsyncMock,
        ) as issue_cookie,
    ):
        with pytest.raises(HTTPException) as exc:
            await login(
                http_request=MagicMock(),
                request=LoginRequest(api_key="AK_SHOULD_BLOCK"),
                response=Response(),
                db=_mock_db(),
            )

    assert exc.value.status_code == 403
    assert "API Key" in str(exc.value.detail)
    cfg.assert_awaited()
    verify.assert_not_awaited()
    issue_cookie.assert_not_awaited()


@pytest.mark.asyncio
async def test_api_key_login_allowed_when_hide_login_apikey_disabled():
    """配置关闭时仍可走 API Key 登录（验 Key 被调用）。"""
    user = {"user_id": "7", "user_name": "alice", "two_factor_enabled": False}
    perms_response = MagicMock()
    perms_response.permissions.model_dump.return_value = {"menus": [], "elements": []}

    with (
        patch(
            "app.services.config_service.ConfigService.get",
            new_callable=AsyncMock,
            return_value="false",
        ),
        patch.object(AuthService, "is_api_key_login_locked", new_callable=AsyncMock, return_value=False),
        patch.object(AuthService, "verify_api_key", new_callable=AsyncMock, return_value=user) as verify,
        patch.object(AuthService, "clear_api_key_login_failures", new_callable=AsyncMock),
        patch(
            "app.api.portal.endpoints.auth._issue_portal_session_cookie",
            new_callable=AsyncMock,
            return_value="sess",
        ),
        patch.object(AuthService, "record_user_login", new_callable=AsyncMock),
        patch("app.services.permission_service.PermissionService") as mock_perm_cls,
        patch(
            "app.api.portal.endpoints.auth._ui_mode_payload",
            new_callable=AsyncMock,
            return_value={},
        ),
        patch(
            "app.api.portal.endpoints.auth._user_requires_two_factor",
            new_callable=AsyncMock,
            return_value=False,
        ),
    ):
        mock_perm_cls.return_value.get_user_permissions = AsyncMock(return_value=perms_response)
        res = await login(
            http_request=MagicMock(),
            request=LoginRequest(api_key="AK_OK"),
            response=Response(),
            db=_mock_db(),
        )

    assert res["status"] == "success"
    verify.assert_awaited_once()
