"""OAuth2 登录端点测试（mock 身份服务 / Redis，不依赖新表迁移）。"""

import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from urllib.parse import parse_qs, urlsplit

from app.core.orm import get_db_session
from app.main import app
from app.services.auth_service import AuthService
from app.services.login_log_service import LoginLogService
from app.services.oauth2_config import OAUTH2_CONFIG_DEFAULTS, OAuth2Config

pytestmark = pytest.mark.no_infrastructure


class FakeRedis:
    def __init__(self):
        self.data = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)

    async def getdel(self, key):
        return self.data.pop(key, None)

    async def delete(self, *keys):
        removed = 0
        for key in keys:
            if self.data.pop(key, None) is not None:
                removed += 1
        return removed


async def _fake_db():
    yield SimpleNamespace(rollback=AsyncMock())


def _cfg():
    values = dict(OAUTH2_CONFIG_DEFAULTS)
    values.update(
        {
            "oauth2_enabled": "true",
            "oauth2_authorization_endpoint": "https://idp.example/authorize",
            "oauth2_token_endpoint": "https://idp.example/token",
            "oauth2_userinfo_endpoint": "https://idp.example/userinfo",
            "oauth2_client_id": "client-id",
            "oauth2_client_secret": "client-secret",
        }
    )
    return OAuth2Config.from_values(values)


@pytest.mark.asyncio
async def test_authorization_redirect_and_callback_issue_session(monkeypatch):
    module = importlib.import_module("app.api.portal.endpoints.oauth2_auth")
    redis = FakeRedis()
    user = {
        "user_id": "12",
        "user_name": "alice",
        "real_name": "Alice",
        "role": "user",
        "email": "alice@example.com",
        "two_factor_enabled": False,
    }
    complete = AsyncMock(return_value=user)
    issue_cookie = AsyncMock(return_value="sess_abc")
    record_user_login = AsyncMock()
    log_record = AsyncMock()

    app.dependency_overrides[get_db_session] = _fake_db
    monkeypatch.setattr(module, "load_oauth2_config", AsyncMock(return_value=_cfg()))
    monkeypatch.setattr(module, "get_app_public_url", AsyncMock(return_value="https://platform.example/"))
    monkeypatch.setattr(module, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(module.OAuth2LoginService, "complete_login", complete)
    monkeypatch.setattr(module, "_issue_portal_session_cookie", issue_cookie)
    monkeypatch.setattr(AuthService, "get_decrypted_api_key", AsyncMock(return_value="api-key"))
    monkeypatch.setattr(AuthService, "record_user_login", record_user_login)
    monkeypatch.setattr(LoginLogService, "record", log_record)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
            login = await c.get(
                "/api/portal/auth/oauth2/login",
                params={"next": "/dashboard"},
                follow_redirects=False,
            )
            assert login.status_code == 302
            location = urlsplit(login.headers["location"])
            query = parse_qs(location.query)
            assert location.netloc == "idp.example"
            assert query["code_challenge_method"] == ["S256"]
            assert query["redirect_uri"] == [
                "https://platform.example/api/portal/auth/oauth2/callback"
            ]
            state = query["state"][0]
            assert c.cookies.get("oauth2_state") == state
            callback = await c.get(
                "/api/portal/auth/oauth2/callback",
                params={"code": "code-1", "state": state},
                cookies={"oauth2_2fa_pending": "stale-token"},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    assert callback.status_code == 302
    target = urlsplit(callback.headers["location"])
    assert target.path == "/login"
    assert parse_qs(target.query) == {"oauth2": ["1"], "next": ["/dashboard"]}
    assert "oauth2_state" not in c.cookies
    assert any(
        header.startswith("oauth2_2fa_pending=")
        for header in callback.headers.get_list("set-cookie")
    )
    complete.assert_awaited_once()
    kwargs = complete.await_args.kwargs
    assert kwargs["code"] == "code-1"
    assert kwargs["code_verifier"]
    assert kwargs["redirect_uri"].endswith("/api/portal/auth/oauth2/callback")
    issue_cookie.assert_awaited_once()
    record_user_login.assert_awaited_once()
    assert log_record.await_args.kwargs["auth_method"] == "oauth2"
    assert log_record.await_args.kwargs["success"] is True


@pytest.mark.asyncio
async def test_callback_2fa_sets_pending_cookie_and_context_is_read_only(monkeypatch):
    module = importlib.import_module("app.api.portal.endpoints.oauth2_auth")
    redis = FakeRedis()
    user = {
        "user_id": "12",
        "user_name": "alice",
        "role": "user",
        "two_factor_enabled": True,
    }
    app.dependency_overrides[get_db_session] = _fake_db
    monkeypatch.setattr(module, "load_oauth2_config", AsyncMock(return_value=_cfg()))
    monkeypatch.setattr(module, "get_app_public_url", AsyncMock(return_value="https://platform.example"))
    monkeypatch.setattr(module, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(module.OAuth2LoginService, "complete_login", AsyncMock(return_value=user))
    monkeypatch.setattr(module, "_issue_portal_session_cookie", AsyncMock())
    monkeypatch.setattr(module.AuthService, "create_2fa_pending_token", AsyncMock(return_value="pending-token"))
    monkeypatch.setattr(module.AuthService, "peek_2fa_pending_username", AsyncMock(return_value="alice"))
    monkeypatch.setattr(module, "LoginLogService", type("L", (), {"record": AsyncMock()}))
    monkeypatch.setattr("app.api.portal.endpoints.auth.LoginLogService.record", AsyncMock())

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
            login = await c.get(
                "/api/portal/auth/oauth2/login", params={"next": "/inbox"}, follow_redirects=False
            )
            state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
            callback = await c.get(
                "/api/portal/auth/oauth2/callback",
                params={"code": "c", "state": state},
                follow_redirects=False,
            )
            assert callback.status_code == 302
            target = urlsplit(callback.headers["location"])
            assert parse_qs(target.query) == {"oauth2_2fa": ["1"], "next": ["/inbox"]}
            assert c.cookies.get("oauth2_2fa_pending") == "pending-token"
            assert "oauth2_state" not in c.cookies
            assert "auth:oauth2:2fa_context:pending-token" in redis.data

            context = await c.get("/api/portal/auth/oauth2/2fa-context")
            assert context.status_code == 200
            assert context.json()["data"]["user_name"] == "alice"
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        monkeypatch.setattr(module.OAuth2LoginService, "complete_login", AsyncMock(return_value=user))


@pytest.mark.asyncio
async def test_two_factor_login_accepts_empty_token_and_reads_pending_cookie(monkeypatch):
    module = importlib.import_module("app.api.portal.endpoints.oauth2_auth")
    redis = FakeRedis()
    seen_tokens = []
    verify = AsyncMock(side_effect=lambda token, code, db=None: seen_tokens.append(token) or None)
    peek = AsyncMock(return_value="alice")
    app.dependency_overrides[get_db_session] = _fake_db
    monkeypatch.setattr(module, "load_oauth2_config", AsyncMock(return_value=_cfg()))
    monkeypatch.setattr(module, "get_app_public_url", AsyncMock(return_value="https://platform.example"))
    monkeypatch.setattr(module, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(module.OAuth2LoginService, "complete_login", AsyncMock(return_value={
        "user_id": "12", "user_name": "alice", "role": "user", "two_factor_enabled": True,
    }))
    monkeypatch.setattr(module, "_issue_portal_session_cookie", AsyncMock())
    monkeypatch.setattr(module.AuthService, "create_2fa_pending_token", AsyncMock(return_value="pending-token"))
    monkeypatch.setattr(AuthService, "verify_and_consume_2fa_pending_token", verify)
    monkeypatch.setattr(AuthService, "peek_2fa_pending_username", peek)
    monkeypatch.setattr("app.api.portal.endpoints.auth.LoginLogService.record", AsyncMock())

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
            login = await c.get("/api/portal/auth/oauth2/login", follow_redirects=False)
            state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
            await c.get(
                "/api/portal/auth/oauth2/callback",
                params={"code": "c", "state": state},
                follow_redirects=False,
            )
            response = await c.post(
                "/api/portal/auth/login/2fa",
                json={"two_factor_token": "", "code": "123456"},
            )
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    assert response.status_code == 401
    assert seen_tokens == ["pending-token"]
    assert peek.await_args.args[0] == "pending-token"


@pytest.mark.asyncio
async def test_public_config_exposes_oauth2_availability(monkeypatch):
    from app.services.config_service import ConfigService
    from app.services.password_reset_service import PasswordResetService
    from app.services import platform_timezone

    ldap_cfg = SimpleNamespace(enabled=False, missing_required=lambda: [])
    app.dependency_overrides[get_db_session] = _fake_db
    monkeypatch.setattr(ConfigService, "get", AsyncMock(side_effect=lambda key, default=None: default))
    monkeypatch.setattr(platform_timezone, "get_platform_timezone", AsyncMock(return_value="Asia/Shanghai"))
    monkeypatch.setattr(PasswordResetService, "availability", AsyncMock(return_value=None))
    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", AsyncMock(return_value=ldap_cfg))
    monkeypatch.setattr("app.services.oauth2_config.load_oauth2_config", AsyncMock(return_value=_cfg()))
    monkeypatch.setattr(
        "app.services.app_public_url_service.get_app_public_url",
        AsyncMock(return_value="https://platform.example"),
    )

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
            response = await c.get("/api/portal/auth/config/public")
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["oauth2_enabled"] is True
    assert data["oauth2_login_available"] is True


def test_public_config_code_declares_both_oauth2_fields():
    source = (Path(__file__).resolve().parents[3] / "app/api/portal/endpoints/auth.py").read_text(
        encoding="utf-8"
    )
    assert '"oauth2_enabled": oauth2_enabled_flag' in source
    assert '"oauth2_login_available": oauth2_available' in source


@pytest.mark.asyncio
async def test_oauth2_meta_uses_backend_public_base_and_reports_availability(monkeypatch):
    from app.api.portal.endpoints import system as system_module

    monkeypatch.setattr(
        "app.services.oauth2_config.load_oauth2_config", AsyncMock(return_value=_cfg())
    )
    monkeypatch.setattr(
        "app.services.app_public_url_service.get_app_public_url",
        AsyncMock(return_value="https://platform.example/"),
    )
    result = await system_module.get_oauth2_config_meta(user={"user_name": "admin"})
    assert result["data"]["callback_url"] == (
        "https://platform.example/api/portal/auth/oauth2/callback"
    )
    assert result["data"]["login_available"] is True

    monkeypatch.setattr(
        "app.services.app_public_url_service.get_app_public_url", AsyncMock(return_value="")
    )
    result = await system_module.get_oauth2_config_meta(user={"user_name": "admin"})
    assert result["data"]["callback_url"] == ""
    assert result["data"]["login_available"] is False


@pytest.mark.asyncio
async def test_callback_session_issuance_error_redirects_instead_of_500(monkeypatch):
    module = importlib.import_module("app.api.portal.endpoints.oauth2_auth")
    redis = FakeRedis()
    user = {
        "user_id": "12",
        "user_name": "alice",
        "role": "user",
        "two_factor_enabled": False,
    }
    log_record = AsyncMock()
    app.dependency_overrides[get_db_session] = _fake_db
    monkeypatch.setattr(module, "load_oauth2_config", AsyncMock(return_value=_cfg()))
    monkeypatch.setattr(
        module, "get_app_public_url", AsyncMock(return_value="https://platform.example/")
    )
    monkeypatch.setattr(module, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(
        module.OAuth2LoginService, "complete_login", AsyncMock(return_value=user)
    )
    monkeypatch.setattr(
        AuthService,
        "get_decrypted_api_key",
        AsyncMock(side_effect=RuntimeError("decrypt failed")),
    )
    monkeypatch.setattr(LoginLogService, "record", log_record)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as c:
            login = await c.get(
                "/api/portal/auth/oauth2/login", follow_redirects=False
            )
            state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
            callback = await c.get(
                "/api/portal/auth/oauth2/callback",
                params={"code": "c", "state": state},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    assert callback.status_code == 302
    target = urlsplit(callback.headers["location"])
    assert target.path == "/login"
    assert parse_qs(target.query)["oauth2_error"] == ["oauth2_temporarily_unavailable"]
    assert log_record.await_args.kwargs["success"] is False


@pytest.mark.asyncio
async def test_oauth2_2fa_cancel_clears_cookie_and_redis(monkeypatch):
    module = importlib.import_module("app.api.portal.endpoints.oauth2_auth")
    redis = FakeRedis()
    redis.data["auth:oauth2:2fa_context:pending-token"] = "{}"
    redis.data["auth:2fa_pending:pending-token"] = "{}"
    monkeypatch.setattr(module, "get_redis", AsyncMock(return_value=redis))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        response = await c.post(
            "/api/portal/auth/oauth2/2fa/cancel",
            cookies={"oauth2_2fa_pending": "pending-token"},
        )

    assert response.status_code == 200
    assert "auth:oauth2:2fa_context:pending-token" not in redis.data
    assert "auth:2fa_pending:pending-token" not in redis.data
    assert any(
        header.startswith("oauth2_2fa_pending=")
        for header in response.headers.get_list("set-cookie")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "user_name,user_role", [("alice", "user"), ("xlchen", "admin")]
)
async def test_two_factor_success_finalizes_deferred_oauth2_binding(
    monkeypatch, user_name, user_role
):
    auth_module = importlib.import_module("app.api.portal.endpoints.auth")
    from app.services.permission_service import PermissionService

    redis = FakeRedis()
    user = {
        "user_id": "12",
        "user_name": user_name,
        "role": user_role,
        "two_factor_enabled": True,
    }
    consume = AsyncMock(
        return_value={"user_id": "12", "provider": "provider-1", "subject": "subject-1"}
    )
    finalize = AsyncMock()
    monkeypatch.setattr(auth_module, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(
        AuthService,
        "verify_and_consume_2fa_pending_token",
        AsyncMock(return_value=user),
    )
    monkeypatch.setattr(
        "app.services.oauth2_login.consume_oauth2_pending_context", consume
    )
    monkeypatch.setattr(
        "app.services.oauth2_login.OAuth2LoginService.finalize_pending_binding", finalize
    )
    monkeypatch.setattr(
        AuthService, "get_decrypted_api_key", AsyncMock(return_value="api-key")
    )
    monkeypatch.setattr(AuthService, "record_user_login", AsyncMock())
    monkeypatch.setattr(auth_module, "_issue_portal_session_cookie", AsyncMock())
    monkeypatch.setattr(auth_module.LoginLogService, "record", AsyncMock())
    monkeypatch.setattr(
        PermissionService,
        "get_user_permissions",
        AsyncMock(
            return_value=SimpleNamespace(
                roles=[], permissions=SimpleNamespace(model_dump=lambda: {})
            )
        ),
    )
    app.dependency_overrides[get_db_session] = _fake_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as c:
            response = await c.post(
                "/api/portal/auth/login/2fa",
                json={"two_factor_token": "", "code": "123456"},
                cookies={"oauth2_2fa_pending": "pending-token"},
            )
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    assert response.status_code == 200
    assert consume.await_args.args[1] == "pending-token"
    finalize.assert_awaited_once()
    kwargs = finalize.await_args.kwargs
    assert kwargs == {
        "user_id": 12,
        "provider": "provider-1",
        "subject": "subject-1",
    }
    assert any(
        header.startswith("oauth2_2fa_pending=")
        for header in response.headers.get_list("set-cookie")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case,user_name,user_role,context_value,finalize_error,expected_status,expected_reason",
    [
        ("missing_context", "alice", "user", None, None, 401, "oauth2_invalid_state"),
        ("protected_admin", "admin", "user", {"user_id": "12"}, None, 403, "protected_account"),
        (
            "binding_conflict",
            "alice",
            "user",
            {"user_id": "12", "provider": "p", "subject": "s"},
            "oauth2_account_conflict",
            409,
            "oauth2_account_conflict",
        ),
    ],
)
async def test_two_factor_oauth2_failures_clear_cookie_and_record_audit(
    monkeypatch, case, user_name, user_role, context_value, finalize_error,
    expected_status, expected_reason,
):
    from app.services.oauth2_login import OAuth2AuthError

    auth_module = importlib.import_module("app.api.portal.endpoints.auth")
    redis = FakeRedis()
    user = {
        "user_id": "12",
        "user_name": user_name,
        "role": user_role,
        "two_factor_enabled": True,
    }
    log_record = AsyncMock()
    monkeypatch.setattr(auth_module, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(
        AuthService,
        "verify_and_consume_2fa_pending_token",
        AsyncMock(return_value=user),
    )
    monkeypatch.setattr(
        "app.services.oauth2_login.consume_oauth2_pending_context",
        AsyncMock(return_value=context_value),
    )
    if finalize_error:
        monkeypatch.setattr(
            "app.services.oauth2_login.OAuth2LoginService.finalize_pending_binding",
            AsyncMock(side_effect=OAuth2AuthError(finalize_error)),
        )
    monkeypatch.setattr(auth_module.LoginLogService, "record", log_record)
    app.dependency_overrides[get_db_session] = _fake_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as c:
            response = await c.post(
                "/api/portal/auth/login/2fa",
                json={"two_factor_token": "", "code": "123456"},
                cookies={"oauth2_2fa_pending": "pending-token"},
            )
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    assert response.status_code == expected_status, case
    assert any(
        header.startswith("oauth2_2fa_pending=")
        for header in response.headers.get_list("set-cookie")
    )
    log_record.assert_awaited_once()
    assert log_record.await_args.kwargs["success"] is False
    assert log_record.await_args.kwargs["reason"] == expected_reason


@pytest.mark.asyncio
async def test_oauth2_login_clears_stale_2fa_redis_keys(monkeypatch):
    module = importlib.import_module("app.api.portal.endpoints.oauth2_auth")
    redis = FakeRedis()
    redis.data["auth:oauth2:2fa_context:stale-token"] = '{"user_id":"12"}'
    redis.data["auth:2fa_pending:stale-token"] = "12"
    monkeypatch.setattr(module, "load_oauth2_config", AsyncMock(return_value=_cfg()))
    monkeypatch.setattr(
        module, "get_app_public_url", AsyncMock(return_value="https://platform.example")
    )
    monkeypatch.setattr(module, "get_redis", AsyncMock(return_value=redis))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        response = await c.get(
            "/api/portal/auth/oauth2/login",
            cookies={"oauth2_2fa_pending": "stale-token"},
            follow_redirects=False,
        )

    assert response.status_code == 302
    assert "auth:oauth2:2fa_context:stale-token" not in redis.data
    assert "auth:2fa_pending:stale-token" not in redis.data


@pytest.mark.asyncio
async def test_two_factor_body_token_cannot_bypass_oauth2_guards(monkeypatch):
    auth_module = importlib.import_module("app.api.portal.endpoints.auth")
    redis = FakeRedis()
    user = {
        "user_id": "12",
        "user_name": "admin",
        "role": "admin",
        "two_factor_enabled": True,
    }
    log_record = AsyncMock()
    monkeypatch.setattr(auth_module, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(
        AuthService,
        "verify_and_consume_2fa_pending_token",
        AsyncMock(return_value=user),
    )
    monkeypatch.setattr(
        "app.services.oauth2_login.consume_oauth2_pending_context",
        AsyncMock(return_value={"user_id": "12", "provider": "p", "subject": "s"}),
    )
    monkeypatch.setattr(auth_module.LoginLogService, "record", log_record)
    app.dependency_overrides[get_db_session] = _fake_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as c:
            response = await c.post(
                "/api/portal/auth/login/2fa",
                json={"two_factor_token": "oauth2-token-in-body", "code": "123456"},
            )
    finally:
        app.dependency_overrides.pop(get_db_session, None)

    assert response.status_code == 403
    log_record.assert_awaited_once()
    assert log_record.await_args.kwargs["reason"] == "protected_account"
