"""API Key 登录须与密码登录对齐：失败计数 + Redis 不可用 fail-closed。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, Response

from app.api.portal.endpoints.auth import LoginRequest, login
from app.core.rate_limit import RateLimitUnavailableError
from app.services.auth_service import AuthService

pytestmark = pytest.mark.no_infrastructure


class _FakeRedis:
    def __init__(self):
        self.values: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key):
        return self.values.get(key)

    async def incr(self, key):
        value = int(self.values.get(key, b"0")) + 1
        self.values[key] = str(value).encode()
        return value

    async def expire(self, key, ttl):
        self.ttls[key] = ttl
        return True

    async def delete(self, key):
        self.values.pop(key, None)
        self.ttls.pop(key, None)
        return 1

    async def ttl(self, key):
        return self.ttls.get(key, -1)


def _mock_db():
    mock_db = AsyncMock()
    _session_result = MagicMock()
    _session_result.scalar_one_or_none.return_value = MagicMock()
    mock_db.execute = AsyncMock(return_value=_session_result)
    return mock_db


def _patch_redis(redis):
    return patch("app.services.auth_service.get_redis", AsyncMock(return_value=redis))


@pytest.mark.asyncio
async def test_invalid_api_key_records_failure_and_locks():
    redis = _FakeRedis()
    http_request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        headers={"x-forwarded-for": "203.0.113.10"},
    )

    with (
        _patch_redis(redis),
        patch(
            "app.services.config_service.ConfigService.get",
            new_callable=AsyncMock,
            return_value="false",
        ),
        patch.object(AuthService, "verify_api_key", new_callable=AsyncMock, return_value=None),
    ):
        for _ in range(AuthService.LOGIN_FAILURE_LIMIT):
            with pytest.raises(HTTPException) as exc:
                await login(
                    http_request=http_request,
                    request=LoginRequest(api_key="AK_BAD_KEY"),
                    response=Response(),
                    db=_mock_db(),
                )
            assert exc.value.status_code == 401

        with pytest.raises(HTTPException) as exc:
            await login(
                http_request=http_request,
                request=LoginRequest(api_key="AK_BAD_KEY"),
                response=Response(),
                db=_mock_db(),
            )
        assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_api_key_login_redis_unavailable_returns_503():
    with (
        _patch_redis(None),
        patch(
            "app.services.config_service.ConfigService.get",
            new_callable=AsyncMock,
            return_value="false",
        ),
        patch.object(AuthService, "verify_api_key", new_callable=AsyncMock, return_value=None),
    ):
        with pytest.raises(HTTPException) as exc:
            await login(
                http_request=MagicMock(),
                request=LoginRequest(api_key="AK_BAD"),
                response=Response(),
                db=_mock_db(),
            )
    assert exc.value.status_code == 503
    assert "登录保护" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_successful_api_key_login_clears_failure_counters():
    redis = _FakeRedis()
    user = {"user_id": "7", "user_name": "alice", "two_factor_enabled": False}
    http_request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.11"),
        headers={"x-forwarded-for": "203.0.113.11"},
    )
    fp = AuthService.api_key_login_fingerprint("AK_GOOD")
    fp_key = AuthService._api_key_login_failure_key(fp)  # noqa: SLF001

    with _patch_redis(redis):
        await AuthService.record_api_key_login_failure("AK_GOOD", "203.0.113.11")
        assert fp_key in redis.values

    perms_response = MagicMock()
    perms_response.permissions.model_dump.return_value = {"menus": [], "elements": []}

    with (
        _patch_redis(redis),
        patch(
            "app.services.config_service.ConfigService.get",
            new_callable=AsyncMock,
            return_value="false",
        ),
        patch.object(AuthService, "verify_api_key", new_callable=AsyncMock, return_value=user),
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
    ):
        mock_perm_cls.return_value.get_user_permissions = AsyncMock(
            return_value=perms_response
        )
        await login(
            http_request=http_request,
            request=LoginRequest(api_key="AK_GOOD"),
            response=Response(),
            db=_mock_db(),
        )

    assert fp_key not in redis.values


@pytest.mark.asyncio
async def test_record_api_key_login_failure_raises_when_redis_missing():
    with _patch_redis(None):
        with pytest.raises(RateLimitUnavailableError):
            await AuthService.record_api_key_login_failure("AK_X", None)


def test_login_endpoint_wires_api_key_login_guard():
    source = Path("app/api/portal/endpoints/auth.py").read_text(encoding="utf-8")
    assert "is_api_key_login_locked" in source
    assert "record_api_key_login_failure" in source
    assert "clear_api_key_login_failures" in source