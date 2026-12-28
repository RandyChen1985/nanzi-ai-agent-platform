"""OAuth2 登录配置的纯单元测试（不依赖数据库 / Redis）。"""

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.oauth2_config import (
    OAUTH2_CONFIG_DEFAULTS,
    OAuth2Config,
    build_oauth2_callback_url,
    decrypt_oauth2_secret,
    encrypt_oauth2_secret,
    oauth2_login_available,
    validate_oauth2_config_value,
)

pytestmark = pytest.mark.no_infrastructure


class _FakeManager:
    def encrypt_api_key(self, plaintext: str) -> str:
        return base64.urlsafe_b64encode(f"enc:{plaintext}".encode()).decode()

    def decrypt_api_key(self, encrypted: str) -> str:
        value = base64.urlsafe_b64decode(encrypted.encode()).decode()
        if not value.startswith("enc:"):
            raise ValueError("bad ciphertext")
        return value[4:]


def _values(**overrides):
    values = dict(OAUTH2_CONFIG_DEFAULTS)
    values.update({k: str(v) for k, v in overrides.items()})
    return values


def test_defaults_are_exactly_the_15_planned_keys():
    assert set(OAUTH2_CONFIG_DEFAULTS) == {
        "oauth2_enabled", "oauth2_authorization_endpoint", "oauth2_token_endpoint",
        "oauth2_userinfo_endpoint", "oauth2_client_id", "oauth2_client_secret",
        "oauth2_scopes", "oauth2_identity_claim", "oauth2_login_claim",
        "oauth2_name_claim", "oauth2_email_claim", "oauth2_email_verified_claim",
        "oauth2_auto_provision",
        "oauth2_default_business_roles", "oauth2_initial_status",
    }
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_enabled"] == "false"
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_scopes"] == "profile email"
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_identity_claim"] == "sub"
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_login_claim"] == "preferred_username"
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_auto_provision"] == "false"
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_email_verified_claim"] == ""
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_default_business_roles"] == "[]"
    assert OAUTH2_CONFIG_DEFAULTS["oauth2_initial_status"] == "enabled"


def test_secret_is_encrypted_once_and_round_trips(monkeypatch):
    monkeypatch.setattr("app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager())

    stored = encrypt_oauth2_secret("  s3cret  ")

    assert stored.startswith("oauth2secret:v1:")
    assert "s3cret" not in stored
    assert encrypt_oauth2_secret(stored) == stored
    assert decrypt_oauth2_secret(stored) == "s3cret"


def test_empty_secret_stays_empty(monkeypatch):
    monkeypatch.setattr("app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager())
    assert encrypt_oauth2_secret("") == ""
    assert decrypt_oauth2_secret("") == ""


def test_undecryptable_secret_is_reported(monkeypatch):
    monkeypatch.setattr("app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager())
    with pytest.raises(ValueError):
        decrypt_oauth2_secret("oauth2secret:v1:bm90LWVuY3J5cHRlZA==")


@pytest.mark.parametrize(
    "key,value",
    [
        ("oauth2_enabled", "maybe"),
        ("oauth2_auto_provision", ""),
        ("oauth2_authorization_endpoint", "javascript:alert(1)"),
        ("oauth2_token_endpoint", "ftp://idp/token"),
        ("oauth2_userinfo_endpoint", "https://idp.example/userinfo#fragment"),
        ("oauth2_userinfo_endpoint", "https://user:pass@idp.example/userinfo"),
        ("oauth2_authorization_endpoint", "https://idp.example:bad/authorize"),
        ("oauth2_authorization_endpoint", "https://:443/authorize"),
        ("oauth2_authorization_endpoint", "https://idp.example/authorize\x00"),
        ("oauth2_token_endpoint", "https://idp.example:70000/token"),
        ("oauth2_initial_status", "pending"),
        ("oauth2_default_business_roles", "not-json"),
        ("oauth2_default_business_roles", '["1"]'),
        ("oauth2_default_business_roles", "[true]"),
        ("oauth2_default_business_roles", "[1, 1]"),
        ("oauth2_identity_claim", "sub;drop"),
        ("oauth2_login_claim", "a..b"),
        ("oauth2_scopes", "profile\nemail"),
    ],
)
def test_invalid_values_are_rejected(key, value):
    with pytest.raises(ValueError):
        validate_oauth2_config_value(key, value)


def test_unknown_oauth2_key_is_rejected():
    with pytest.raises(ValueError):
        validate_oauth2_config_value("oauth2_surprise", "x")


@pytest.mark.parametrize(
    "key,value",
    [
        ("oauth2_enabled", "true"),
        ("oauth2_scopes", "profile email"),
        ("oauth2_authorization_endpoint", "https://idp.example/oauth/authorize?tenant=x"),
        ("oauth2_default_business_roles", "[1, 2]"),
        ("oauth2_default_business_roles", "[]"),
        ("oauth2_initial_status", "disabled"),
        ("oauth2_email_verified_claim", "contact.email_verified"),
    ],
)
def test_valid_values_are_accepted(key, value):
    validate_oauth2_config_value(key, value)


def test_from_values_parses_roles_and_claims_fallback():
    cfg = OAuth2Config.from_values(
        _values(
            oauth2_enabled="true",
            oauth2_client_id="cid",
            oauth2_login_claim="",
            oauth2_default_business_roles="[2, 3]",
        )
    )

    assert cfg.enabled is True
    assert cfg.login_claim == "preferred_username"
    assert cfg.default_business_roles == (2, 3)


def test_email_verified_claim_is_derived_from_effective_email_field():
    default_cfg = OAuth2Config.from_values(_values())
    assert default_cfg.email_verified_claim == "email_verified"

    nested = OAuth2Config.from_values(
        _values(oauth2_email_claim="contact.email")
    )
    assert nested.email_verified_claim == "contact.email_verified"

    mail_login = OAuth2Config.from_values(
        _values(oauth2_login_claim="mail", oauth2_email_claim="email")
    )
    assert mail_login.email_verified_claim == "mail_verified"

    explicit = OAuth2Config.from_values(
        _values(
            oauth2_email_claim="contact.email",
            oauth2_email_verified_claim="flags.email_checked",
        )
    )
    assert explicit.email_verified_claim == "flags.email_checked"


def test_login_availability_requires_enabled_complete_and_callback(monkeypatch):
    monkeypatch.setattr("app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager())
    encrypted = encrypt_oauth2_secret("client-secret")
    complete = _values(
        oauth2_enabled="true",
        oauth2_authorization_endpoint="https://idp.example/authorize",
        oauth2_token_endpoint="https://idp.example/token",
        oauth2_userinfo_endpoint="https://idp.example/userinfo",
        oauth2_client_id="cid",
        oauth2_client_secret=encrypted,
    )
    cfg = OAuth2Config.from_values(complete)
    assert oauth2_login_available(cfg, "https://platform.example") is True
    assert oauth2_login_available(cfg, "") is False

    partial = OAuth2Config.from_values({**complete, "oauth2_token_endpoint": ""})
    assert oauth2_login_available(partial, "https://platform.example") is False

    disabled = OAuth2Config.from_values({**complete, "oauth2_enabled": "false"})
    assert oauth2_login_available(disabled, "https://platform.example") is False


def test_config_service_delegates_validation():
    from app.services.config_service import validate_config_update

    with pytest.raises(ValueError):
        validate_config_update("oauth2_initial_status", "pending")


def test_callback_url_uses_public_base_and_never_doubles_slash():
    assert build_oauth2_callback_url("https://platform.example/") == (
        "https://platform.example/api/portal/auth/oauth2/callback"
    )
    assert build_oauth2_callback_url("") == ""


def test_config_service_prepares_oauth2_values_in_both_write_paths():
    from pathlib import Path

    source = Path("app/services/config_service.py").read_text(encoding="utf-8")
    assert source.count("value = prepare_oauth2_config_value(key, value)") >= 2


class _FakeConfigSession:
    def __init__(self, row):
        self.row = row
        self.calls = []
        self.commit_calls = 0
        self.rollback_calls = 0

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="mysql"))

    async def execute(self, statement, params=None):
        self.calls.append((statement, params))
        if len(self.calls) == 1:
            return SimpleNamespace(fetchone=lambda: self.row)
        return SimpleNamespace(fetchone=lambda: None)

    async def commit(self):
        self.commit_calls += 1

    async def rollback(self):
        self.rollback_calls += 1

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_set_config_skips_exact_masked_oauth2_secret(monkeypatch):
    from app.services.config_service import ConfigService

    monkeypatch.setattr(
        "app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager()
    )
    stored = encrypt_oauth2_secret("legacy-secret")
    masked = ConfigService._mask_secret_for_display(stored)
    session = _FakeConfigSession((stored, True))

    result = await ConfigService.set_config(
        "oauth2_client_secret",
        masked,
        description="secret",
        category="login",
        is_secret=True,
        db=session,
    )

    assert result is False
    assert session.commit_calls == 0
    assert len(session.calls) == 1


@pytest.mark.asyncio
async def test_set_config_encrypts_legacy_secret_before_audit_and_write(monkeypatch):
    from app.services.config_service import ConfigService

    monkeypatch.setattr(
        "app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager()
    )
    monkeypatch.setattr("app.services.config_service.get_redis", AsyncMock(return_value=None))
    session = _FakeConfigSession(("legacy-secret", True))

    result = await ConfigService.set_config(
        "oauth2_client_secret",
        "new-secret",
        description="secret",
        category="login",
        is_secret=True,
        db=session,
    )

    assert result is True
    assert session.commit_calls == 1
    audit = [params for _stmt, params in session.calls if params and "old_value" in params][0]
    assert audit["old_value"].startswith("oauth2secret:v1:")
    assert "legacy-secret" not in audit["old_value"]
    assert decrypt_oauth2_secret(audit["old_value"]) == "legacy-secret"
    assert audit["new_value"].startswith("oauth2secret:v1:")


@pytest.mark.asyncio
async def test_update_config_value_skips_exact_masked_oauth2_secret(monkeypatch):
    from app.services import config_service

    stored = encrypt_oauth2_secret("legacy-secret")
    masked = config_service.ConfigService._mask_secret_for_display(stored)
    session = _FakeConfigSession((stored, True))

    class _Context:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(
        "app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager()
    )
    monkeypatch.setattr(config_service, "AsyncSessionLocal", lambda: _Context())

    result = await config_service.ConfigService.update_config_value(
        "oauth2_client_secret", masked
    )

    assert result is False
    assert session.commit_calls == 0


def test_empty_identity_and_login_claims_fallback_to_defaults_and_stay_available(monkeypatch):
    monkeypatch.setattr("app.services.oauth2_config.get_api_key_manager", lambda: _FakeManager())
    cfg = OAuth2Config.from_values(
        _values(
            oauth2_enabled="true",
            oauth2_authorization_endpoint="https://idp.example/authorize",
            oauth2_token_endpoint="https://idp.example/token",
            oauth2_userinfo_endpoint="https://idp.example/userinfo",
            oauth2_client_id="cid",
            oauth2_client_secret=encrypt_oauth2_secret("client-secret"),
            oauth2_identity_claim="",
            oauth2_login_claim="",
        )
    )
    assert cfg.identity_claim == "sub"
    assert cfg.login_claim == "preferred_username"
    assert cfg.missing_required() == []
    assert oauth2_login_available(cfg, "https://platform.example") is True


@pytest.mark.asyncio
async def test_update_config_value_fallback_passes_raw_long_secret_to_set_config(monkeypatch):
    from app.services import config_service

    session = _FakeConfigSession(None)

    class _Context:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return False

    seen = {}

    async def _fake_set_config(key, value, **kwargs):
        seen["key"] = key
        seen["value"] = value
        seen["is_secret"] = kwargs.get("is_secret")
        return True

    monkeypatch.setattr(config_service, "AsyncSessionLocal", lambda: _Context())
    monkeypatch.setattr(config_service.ConfigService, "set_config", _fake_set_config)

    long_secret = "s" * 3500
    result = await config_service.ConfigService.update_config_value(
        "oauth2_client_secret", long_secret
    )

    assert result is True
    assert seen["key"] == "oauth2_client_secret"
    assert seen["value"] == long_secret
    assert seen["is_secret"] is True


@pytest.mark.asyncio
async def test_bulk_update_distinguishes_masked_skip_from_plain_unchanged_with_stars(monkeypatch):
    from app.services import config_service

    async def _fake_update_status(key, value, **_kwargs):
        if key == "oauth2_client_secret":
            return "masked_skipped"
        return "unchanged"

    monkeypatch.setattr(
        config_service.ConfigService,
        "_update_config_value_with_status",
        _fake_update_status,
    )

    result = await config_service.ConfigService.bulk_update(
        [
            {"key": "oauth2_client_secret", "value": "oau****1234"},
            {"key": "custom_notice", "value": "hello****world"},
        ]
    )

    assert result["updated"] == []
    skipped_by_key = {item["key"]: item["reason"] for item in result["skipped"]}
    assert "脱敏后的原密钥" in skipped_by_key["oauth2_client_secret"]
    assert skipped_by_key["custom_notice"] == "值没有变化"
