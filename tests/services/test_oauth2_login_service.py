"""OAuth2 授权码登录的协议与安全边界单元测试。"""

import base64
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.services.oauth2_config import OAUTH2_CONFIG_DEFAULTS, OAuth2Config
from app.models.user import User
from app.services.auth_service import AuthService
from app.services.oauth2_login import (
    OAuth2AuthError,
    OAuth2Identity,
    OAuth2LoginService,
    build_authorization_url,
    build_oauth2_identity,
    consume_oauth2_pending_context,
    consume_oauth2_state,
    derive_username_candidate,
    exchange_code_for_token,
    extract_claim,
    fetch_userinfo,
    generate_pkce_pair,
    login_claim_is_email,
    provider_fingerprint,
    safe_next_path,
    save_oauth2_pending_context,
    save_oauth2_state,
)

pytestmark = pytest.mark.no_infrastructure


class FakeRedis:
    def __init__(self):
        self.data = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)

    async def delete(self, key):
        return 1 if self.data.pop(key, None) is not None else 0

    async def getdel(self, key):
        value = self.data.pop(key, None)
        return value


def _cfg(**overrides):
    values = dict(OAUTH2_CONFIG_DEFAULTS)
    values.update(
        {
            "oauth2_enabled": "true",
            "oauth2_authorization_endpoint": "https://idp.example/oauth/authorize",
            "oauth2_token_endpoint": "https://idp.example/oauth/token",
            "oauth2_userinfo_endpoint": "https://idp.example/oauth/userinfo",
            "oauth2_client_id": "client-id",
            "oauth2_client_secret": "client-secret",
        }
    )
    values.update(overrides)
    return OAuth2Config.from_values(values)


def test_pkce_pair_uses_s256_and_rfc7636_shape():
    verifier, challenge = generate_pkce_pair()

    assert 43 <= len(verifier) <= 128
    assert all(ch.isalnum() or ch in "-._~" for ch in verifier)
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    assert challenge == expected


def test_authorization_url_contains_required_parameters():
    url = build_authorization_url(
        _cfg(),
        state="state-123",
        code_challenge="challenge-123",
        redirect_uri="https://platform.example/api/portal/auth/oauth2/callback",
    )
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)

    assert parsed.scheme == "https" and parsed.netloc == "idp.example"
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["client-id"]
    assert query["state"] == ["state-123"]
    assert query["code_challenge"] == ["challenge-123"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["profile email"]
    assert "client_secret" not in query


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("/dashboard", "/dashboard"),
        ("/dashboard?tab=1", "/dashboard?tab=1"),
        ("", ""),
        ("//evil.example", ""),
        ("https://evil.example", ""),
        ("/\\evil.example", ""),
        ("/x\r\nLocation: https://evil.example", ""),
        ("javascript:alert(1)", ""),
    ],
)
def test_safe_next_path_only_allows_site_relative(raw, expected):
    assert safe_next_path(raw) == expected


@pytest.mark.asyncio
async def test_state_is_stored_once_and_consumed_once():
    redis = FakeRedis()
    state = "s" * 32
    await save_oauth2_state(redis, state, {"verifier": "v", "next": "/x"})

    first = await consume_oauth2_state(redis, state)
    second = await consume_oauth2_state(redis, state)

    assert first == {"verifier": "v", "next": "/x"}
    assert second is None


def test_claim_extraction_supports_dotted_paths_and_scalars():
    data = {"sub": "u-1", "profile": {"name": "张三", "age": 18}}
    assert extract_claim(data, "sub") == "u-1"
    assert extract_claim(data, "profile.name") == "张三"
    assert extract_claim(data, "profile.missing") == ""
    assert extract_claim(data, "profile") == ""
    assert extract_claim(data, "sub.deep") == ""


def test_provider_fingerprint_is_stable_and_idp_specific():
    first = provider_fingerprint("HTTPS://IdP.Example/oauth/authorize/")
    second = provider_fingerprint("https://idp.example:443/oauth/authorize")
    other = provider_fingerprint("https://idp.example/oauth/authorize2")

    assert len(first) == 32
    assert first == second
    assert first != other


def test_build_identity_rejects_missing_subject_and_requires_verified_email():
    cfg = _cfg()
    with pytest.raises(OAuth2AuthError) as exc:
        build_oauth2_identity(cfg, {"preferred_username": "alice"})
    assert exc.value.reason == "oauth2_invalid_identity"

    identity = build_oauth2_identity(
        cfg,
        {
            "sub": "u-1",
            "preferred_username": "alice",
            "name": "Alice",
            "email": "Alice@Example.com",
            "email_verified": False,
        },
    )
    assert identity.subject == "u-1"
    assert identity.login == "alice"
    assert identity.email == ""
    assert identity.email_verified is False

    verified = build_oauth2_identity(
        cfg,
        {
            "sub": "u-1",
            "preferred_username": "alice",
            "email": "Alice@Example.com",
            "email_verified": True,
        },
    )
    assert verified.email == "alice@example.com"
    assert verified.email_verified is True


def test_identity_accepts_nested_claims():
    cfg = _cfg(
        oauth2_identity_claim="id.sub",
        oauth2_login_claim="account.username",
        oauth2_name_claim="account.display",
        oauth2_email_claim="contact.email",
        oauth2_email_verified_claim="contact.email_verified",
    )
    identity = build_oauth2_identity(
        cfg,
        {
            "id": {"sub": "s-1"},
            "account": {"username": "bob", "display": "Bob"},
            "contact": {"email": "bob@example.com", "email_verified": True},
        },
    )
    assert (identity.subject, identity.login, identity.name, identity.email) == (
        "s-1", "bob", "Bob", "bob@example.com",
    )


def test_email_verification_follows_the_configured_claim_path():
    top_level_only = build_oauth2_identity(
        _cfg(oauth2_email_claim="contact.email"),
        {
            "sub": "s-1",
            "preferred_username": "bob",
            "contact": {"email": "bob@example.com"},
            "email_verified": True,
        },
    )
    assert top_level_only.email == ""
    assert top_level_only.email_verified is False

    same_source = build_oauth2_identity(
        _cfg(
            oauth2_email_claim="contact.email",
            oauth2_email_verified_claim="contact.email_verified",
        ),
        {
            "sub": "s-1",
            "preferred_username": "bob",
            "contact": {"email": "bob@example.com", "email_verified": True},
            "email_verified": False,
        },
    )
    assert same_source.email == "bob@example.com"
    assert same_source.email_verified is True


def test_login_claim_email_uses_login_field_not_a_different_email_claim():
    identity = build_oauth2_identity(
        _cfg(
            oauth2_login_claim="mail",
            oauth2_email_claim="email",
            oauth2_email_verified_claim="mail_verified",
        ),
        {
            "sub": "s-1",
            "mail": "login@example.com",
            "email": "other@example.com",
            "mail_verified": True,
            "email_verified": False,
        },
    )
    assert identity.email == "login@example.com"
    assert identity.email_verified is True


def test_login_claim_email_detection():
    assert login_claim_is_email(_cfg(oauth2_login_claim="email")) is True
    assert login_claim_is_email(_cfg(oauth2_login_claim="mail")) is True
    assert login_claim_is_email(_cfg(oauth2_login_claim="mail")) is True
    assert login_claim_is_email(_cfg(oauth2_login_claim="preferred_username")) is False


def test_username_candidate_is_sanitized_and_truncated():
    candidate = derive_username_candidate("张三/Alice@example.com", "sub-1")
    assert candidate
    assert len(candidate) <= 50
    assert all(ch.isalnum() or ch in "._-" for ch in candidate)
    assert derive_username_candidate("", "sub-1") == "oauth2user"


@pytest.mark.asyncio
async def test_exchange_code_posts_form_and_rejects_redirect():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["form"] = parse_qs(request.content.decode())
        seen["follow_redirects"] = request.extensions.get("follow_redirects")
        return httpx.Response(200, json={"access_token": "token-1", "token_type": "Bearer"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        token = await exchange_code_for_token(
            _cfg(),
            code="code-1",
            redirect_uri="https://platform.example/api/portal/auth/oauth2/callback",
            code_verifier="verifier-1",
            client=client,
        )

    assert token == "token-1"
    assert seen["method"] == "POST"
    assert seen["form"]["grant_type"] == ["authorization_code"]
    assert seen["form"]["code"] == ["code-1"]
    assert seen["form"]["code_verifier"] == ["verifier-1"]
    assert seen["form"]["client_id"] == ["client-id"]
    assert seen["form"]["client_secret"] == ["client-secret"]
    assert seen["form"]["redirect_uri"] == [
        "https://platform.example/api/portal/auth/oauth2/callback"
    ]

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(redirect_handler), follow_redirects=False
    ) as client:
        with pytest.raises(OAuth2AuthError) as exc:
            await exchange_code_for_token(
                _cfg(), code="c", redirect_uri="https://p.example/cb",
                code_verifier="v", client=client,
            )
    assert exc.value.reason == "oauth2_token_exchange_failed"


@pytest.mark.asyncio
async def test_userinfo_uses_bearer_and_requires_json_object():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["accept"] = request.headers.get("accept")
        return httpx.Response(200, json={"sub": "u-1", "preferred_username": "alice"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    ) as client:
        data = await fetch_userinfo(_cfg(), "access-token", client=client)

    assert data["sub"] == "u-1"
    assert seen["auth"] == "Bearer access-token"
    assert seen["accept"] and "json" in seen["accept"].lower()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=["not", "object"])),
        follow_redirects=False,
    ) as client:
        with pytest.raises(OAuth2AuthError) as exc:
            await fetch_userinfo(_cfg(), "token", client=client)
    assert exc.value.reason == "oauth2_userinfo_failed"


@pytest.mark.asyncio
async def test_pending_context_round_trips_once():
    redis = FakeRedis()
    token = "t" * 32
    assert await save_oauth2_pending_context(
        redis, token, user_id=12, provider="p", subject="s"
    )

    first = await consume_oauth2_pending_context(redis, token)
    second = await consume_oauth2_pending_context(redis, token)

    assert first == {"user_id": "12", "provider": "p", "subject": "s"}
    assert second is None


@pytest.mark.asyncio
async def test_authenticate_defers_first_binding_until_after_2fa(monkeypatch):
    user = User(
        id=1,
        user_name="alice",
        role="user",
        status=1,
        two_factor_enabled=True,
        auth_source="local",
    )
    bind = AsyncMock()
    monkeypatch.setattr(OAuth2LoginService, "_find_binding", AsyncMock(return_value=None))
    monkeypatch.setattr(OAuth2LoginService, "_match_existing_user", AsyncMock(return_value=user))
    monkeypatch.setattr(OAuth2LoginService, "_bind_user", bind)

    data = await OAuth2LoginService.authenticate_identity(
        SimpleNamespace(),
        _cfg(),
        OAuth2Identity("sub-1", "alice", "Alice", "", False),
    )

    bind.assert_not_awaited()
    assert data["_oauth2_pending_binding"]["subject"] == "sub-1"
    assert data["_oauth2_pending_binding"]["provider"]


@pytest.mark.asyncio
async def test_finalize_pending_binding_reuses_existing_binding(monkeypatch):
    user = User(
        id=1,
        user_name="alice",
        role="user",
        status=1,
        two_factor_enabled=True,
        auth_source="local",
    )
    binding = SimpleNamespace(user_id=1, last_login_at=None)
    session = SimpleNamespace(get=AsyncMock(return_value=user), commit=AsyncMock())
    monkeypatch.setattr(
        OAuth2LoginService, "_find_binding", AsyncMock(return_value=binding)
    )

    result = await OAuth2LoginService.finalize_pending_binding(
        session, user_id=1, provider="p", subject="s"
    )

    assert result is user
    assert binding.last_login_at is not None
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_finalize_pending_binding_rejects_binding_owned_by_another_user(monkeypatch):
    user = User(
        id=1,
        user_name="alice",
        role="user",
        status=1,
        two_factor_enabled=True,
        auth_source="local",
    )
    session = SimpleNamespace(get=AsyncMock(return_value=user), commit=AsyncMock())
    monkeypatch.setattr(
        OAuth2LoginService,
        "_find_binding",
        AsyncMock(return_value=SimpleNamespace(user_id=2, last_login_at=None)),
    )

    with pytest.raises(OAuth2AuthError) as exc:
        await OAuth2LoginService.finalize_pending_binding(
            session, user_id=1, provider="p", subject="s"
        )

    assert exc.value.reason == "oauth2_account_conflict"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "user_name,role", [("admin", "user"), ("ADMIN", "admin")]
)
async def test_authenticate_rejects_protected_accounts_before_binding(
    monkeypatch, user_name, role
):
    user = User(
        id=1,
        user_name=user_name,
        role=role,
        status=1,
        two_factor_enabled=False,
        auth_source="local",
    )
    bind = AsyncMock()
    monkeypatch.setattr(OAuth2LoginService, "_find_binding", AsyncMock(return_value=None))
    monkeypatch.setattr(OAuth2LoginService, "_match_existing_user", AsyncMock(return_value=user))
    monkeypatch.setattr(OAuth2LoginService, "_bind_user", bind)

    with pytest.raises(OAuth2AuthError) as exc:
        await OAuth2LoginService.authenticate_identity(
            SimpleNamespace(), _cfg(), OAuth2Identity("sub-1", user_name, "", "", False)
        )

    assert exc.value.reason == "protected_account"
    bind.assert_not_awaited()


@pytest.mark.asyncio
async def test_authenticate_allows_system_admin_with_non_protected_username(monkeypatch):
    """普通系统管理员（role=admin）不应因身份字段被 OAuth2 保护判定拦下。"""
    user = User(
        id=2,
        user_name="xlchen",
        role="admin",
        status=1,
        two_factor_enabled=False,
        auth_source="local",
    )
    bind = AsyncMock(return_value=user)
    monkeypatch.setattr(OAuth2LoginService, "_find_binding", AsyncMock(return_value=None))
    monkeypatch.setattr(OAuth2LoginService, "_match_existing_user", AsyncMock(return_value=user))
    monkeypatch.setattr(OAuth2LoginService, "_bind_user", bind)

    data = await OAuth2LoginService.authenticate_identity(
        SimpleNamespace(), _cfg(), OAuth2Identity("sub-1", "xlchen", "", "", False)
    )

    bind.assert_awaited_once()
    assert data["user_name"] == "xlchen"
    assert data["role"] == "admin"


@pytest.mark.asyncio
async def test_authenticate_rejects_protected_account_on_existing_binding(monkeypatch):
    user = User(
        id=1,
        user_name="admin",
        role="admin",
        status=1,
        two_factor_enabled=False,
        auth_source="local",
    )
    session = SimpleNamespace(get=AsyncMock(return_value=user), commit=AsyncMock())
    monkeypatch.setattr(
        OAuth2LoginService,
        "_find_binding",
        AsyncMock(return_value=SimpleNamespace(user_id=1)),
    )

    with pytest.raises(OAuth2AuthError) as exc:
        await OAuth2LoginService.authenticate_identity(
            session, _cfg(), OAuth2Identity("sub-1", "admin", "", "", False)
        )

    assert exc.value.reason == "protected_account"
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_auto_provision_binds_disabled_user_in_same_flow(monkeypatch):
    user = User(
        id=7,
        user_name="alice",
        role="user",
        status=0,
        two_factor_enabled=False,
        auth_source="oauth2",
    )
    bind = AsyncMock(return_value=user)
    monkeypatch.setattr(OAuth2LoginService, "_find_binding", AsyncMock(return_value=None))
    monkeypatch.setattr(OAuth2LoginService, "_match_existing_user", AsyncMock(return_value=None))
    monkeypatch.setattr(OAuth2LoginService, "_provision_user", AsyncMock(return_value=user))
    monkeypatch.setattr(OAuth2LoginService, "_bind_user", bind)

    with pytest.raises(OAuth2AuthError) as exc:
        await OAuth2LoginService.authenticate_identity(
            SimpleNamespace(),
            _cfg(oauth2_auto_provision="true"),
            OAuth2Identity("sub-1", "alice", "Alice", "", False),
        )

    assert exc.value.reason == "account_disabled"
    bind.assert_awaited_once()


@pytest.mark.asyncio
async def test_auto_provision_does_not_start_for_unverified_email_login(monkeypatch):
    provision = AsyncMock()
    monkeypatch.setattr(OAuth2LoginService, "_find_binding", AsyncMock(return_value=None))
    monkeypatch.setattr(OAuth2LoginService, "_match_existing_user", AsyncMock(return_value=None))
    monkeypatch.setattr(OAuth2LoginService, "_provision_user", provision)

    with pytest.raises(OAuth2AuthError) as exc:
        await OAuth2LoginService.authenticate_identity(
            SimpleNamespace(),
            _cfg(oauth2_auto_provision="true", oauth2_login_claim="email"),
            OAuth2Identity("sub-1", "alice@example.com", "", "", False),
        )

    assert exc.value.reason == "oauth2_email_not_verified"
    provision.assert_not_awaited()


@pytest.mark.asyncio
async def test_find_user_by_username_uses_exact_case_or_reports_conflict():
    alice = User(id=1, user_name="Alice")
    lower = User(id=2, user_name="alice")

    class _Result:
        def __init__(self, values):
            self.values = values

        def scalars(self):
            return self

        def all(self):
            return self.values

    class _Session:
        def __init__(self, values):
            self.values = values

        async def execute(self, _stmt):
            return _Result(self.values)

    assert await OAuth2LoginService._find_user_by_username(
        _Session([alice, lower]), "Alice"
    ) is alice
    with pytest.raises(OAuth2AuthError) as exc:
        await OAuth2LoginService._find_user_by_username(_Session([alice, lower]), "ALICE")
    assert exc.value.reason == "oauth2_account_conflict"


@pytest.mark.asyncio
async def test_find_user_by_email_reports_conflict_on_multiple_matches():
    first = User(id=1, user_name="a1", email="Alice@example.com")
    second = User(id=2, user_name="a2", email="alice@example.com")

    class _Result:
        def __init__(self, values):
            self.values = values

        def scalars(self):
            return self

        def all(self):
            return self.values

    class _Session:
        def __init__(self, values):
            self.values = values

        async def execute(self, _stmt):
            return _Result(self.values)

    with pytest.raises(OAuth2AuthError) as exc:
        await OAuth2LoginService._find_user_by_email(
            _Session([first, second]), "alice@example.com"
        )
    assert exc.value.reason == "oauth2_account_conflict"


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://:443/authorize",
        "https://user:pass@idp.example/authorize",
        "https://idp.example/authorize#frag",
        "https://idp.example/authorize\x00",
    ],
)
def test_runtime_endpoint_guards_match_config_validation(bad_url):
    from app.services.oauth2_login import _ensure_safe_endpoint, build_authorization_url

    with pytest.raises(OAuth2AuthError) as exc:
        _ensure_safe_endpoint(bad_url)
    assert exc.value.reason == "oauth2_not_configured"

    with pytest.raises(OAuth2AuthError) as exc2:
        build_authorization_url(
            _cfg(oauth2_authorization_endpoint=bad_url),
            state="state-value-1234567890",
            code_challenge="challenge",
            redirect_uri="https://platform.example/api/portal/auth/oauth2/callback",
        )
    assert exc2.value.reason == "oauth2_not_configured"


@pytest.mark.asyncio
async def test_default_business_roles_exclude_admin_role_code():
    class _Result:
        def fetchall(self):
            return [(1, "admin"), (2, "member"), (3, "ADMIN")]

    class _Session:
        async def execute(self, _stmt):
            return _Result()

    assert await OAuth2LoginService._existing_business_role_ids(
        _Session(), (1, 2, 3, 99)
    ) == [2]


@pytest.mark.asyncio
async def test_generate_api_key_commit_false_flushes_without_committing():
    class _Session:
        def __init__(self):
            self.flush_calls = 0
            self.commit_calls = 0
            self.added = []

        def add(self, value):
            self.added.append(value)

        def add_all(self, values):
            self.added.extend(values)

        async def flush(self):
            self.flush_calls += 1

        async def commit(self):
            self.commit_calls += 1

        async def rollback(self):
            pass

        async def close(self):
            pass

    session = _Session()
    await AuthService.generate_api_key(
        "unit_oauth2_no_commit", db=session, commit=False
    )

    assert session.flush_calls == 1
    assert session.commit_calls == 0
