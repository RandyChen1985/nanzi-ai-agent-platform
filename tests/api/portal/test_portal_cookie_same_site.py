"""门户 Cookie 认证写接口须带合法 Origin 或 Referer。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, Response

pytestmark = pytest.mark.no_infrastructure


def _request_no_origin():
    return SimpleNamespace(headers={})


def _request_ok_origin():
    return SimpleNamespace(headers={"origin": "https://portal.example.com"})


@pytest.mark.asyncio
async def test_change_password_rejects_missing_same_site_headers():
    from app.api.portal.endpoints.auth import PasswordChangeRequest, change_password

    mock_db = AsyncMock()
    with patch(
        "app.core.same_site.portal_expected_netloc",
        return_value="portal.example.com",
    ):
        with pytest.raises(HTTPException) as exc_info:
            await change_password(
                http_request=_request_no_origin(),
                request=PasswordChangeRequest(password="NewPass123!"),
                user={"user_id": "1", "user_name": "alice"},
                db=mock_db,
            )
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_reset_my_api_key_rejects_missing_same_site_headers():
    from app.api.portal.endpoints.auth import ResetMyApiKeyRequest, reset_my_api_key

    mock_db = AsyncMock()
    response = Response()
    with patch(
        "app.core.same_site.portal_expected_netloc",
        return_value="portal.example.com",
    ):
        with pytest.raises(HTTPException) as exc_info:
            await reset_my_api_key(
                http_request=_request_no_origin(),
                request=ResetMyApiKeyRequest(password="Pass1234!"),
                response=response,
                user={"user_id": "1", "user_name": "alice"},
                db=mock_db,
            )
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_portal_same_site_wiring_on_sensitive_auth_handlers():
    """变更类门户接口必须显式做同源校验（不依赖路由组全局中间件）。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    source = (root / "app/api/portal/endpoints/auth.py").read_text(encoding="utf-8")

    for marker in (
        '@router.put("/password"',
        '@router.patch("/me/profile"',
        '@router.post("/2fa/enable"',
        '@router.post("/2fa/disable"',
        '@router.post("/api-key/reset"',
    ):
        start = source.find(marker)
        assert start != -1, marker
        window = source[start : start + 600]
        assert "require_portal_same_site" in window or "_assert_portal_same_site" in window