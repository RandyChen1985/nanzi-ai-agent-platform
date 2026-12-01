"""Echo MCP 入站安全：生产默认不挂载，显式开启时要求 Bearer。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import Settings

ROOT = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.no_infrastructure


def _settings(*, env: str, echo_enabled: bool = False, internal_bearer: str | None = None) -> Settings:
    return Settings(
        API_SERVICE_ENV=env,
        ECHO_MCP_ENABLED=echo_enabled,
        ECHO_MCP_INTERNAL_BEARER=internal_bearer,
    )


def test_echo_mcp_mounted_in_non_production_by_default():
    from app.services.mcp.echo_security import is_echo_mcp_mounted

    assert is_echo_mcp_mounted(_settings(env="dev")) is True
    assert is_echo_mcp_mounted(_settings(env="test")) is True


@pytest.mark.parametrize("env", ["production", "prod", "prd"])
def test_echo_mcp_not_mounted_in_production_by_default(env: str):
    from app.services.mcp.echo_security import is_echo_mcp_mounted

    assert is_echo_mcp_mounted(_settings(env=env, echo_enabled=False)) is False


@pytest.mark.parametrize("env", ["production", "prod"])
def test_echo_mcp_mounted_in_production_when_explicitly_enabled(env: str):
    from app.services.mcp.echo_security import is_echo_mcp_mounted

    assert is_echo_mcp_mounted(_settings(env=env, echo_enabled=True)) is True


def test_transport_auth_only_when_production_and_enabled():
    from app.services.mcp.echo_security import echo_mcp_requires_transport_auth

    assert echo_mcp_requires_transport_auth(_settings(env="dev")) is False
    assert echo_mcp_requires_transport_auth(_settings(env="dev", echo_enabled=True)) is False
    assert echo_mcp_requires_transport_auth(_settings(env="production")) is False
    assert (
        echo_mcp_requires_transport_auth(_settings(env="production", echo_enabled=True))
        is True
    )


def test_main_conditionally_mounts_echo_mcp():
    source = (ROOT / "app/main.py").read_text(encoding="utf-8")

    assert "is_echo_mcp_mounted" in source
    assert 'app.mount("/mcp/echo"' in source
    assert "if is_echo_mcp_mounted():" in source


def test_main_echo_lifespan_skipped_when_not_mounted():
    source = (ROOT / "app/main.py").read_text(encoding="utf-8")

    assert "echo_mcp_lifespan" in source
    assert "is_echo_mcp_mounted()" in source


def test_echo_server_wires_transport_auth_when_required():
    server_source = (ROOT / "app/services/mcp/echo_server.py").read_text(encoding="utf-8")
    security_source = (ROOT / "app/services/mcp/echo_security.py").read_text(encoding="utf-8")

    assert "echo_mcp_auth_settings" in server_source
    assert "echo_mcp_token_verifier" in server_source
    assert "EchoMcpTokenVerifier" in security_source
    assert "echo_mcp_requires_transport_auth" in security_source
    assert "AuthSettings" in security_source


@pytest.mark.asyncio
async def test_echo_token_verifier_rejects_empty_token():
    from app.services.mcp.echo_security import EchoMcpTokenVerifier

    verifier = EchoMcpTokenVerifier()
    assert await verifier.verify_token("") is None
    assert await verifier.verify_token("   ") is None


@pytest.mark.asyncio
async def test_echo_token_verifier_accepts_internal_bearer():
    from app.services.mcp.echo_security import EchoMcpTokenVerifier

    with patch(
        "app.services.mcp.echo_security.settings",
        _settings(env="production", echo_enabled=True, internal_bearer="ops-secret-1"),
    ):
        verifier = EchoMcpTokenVerifier()
        token = await verifier.verify_token("ops-secret-1")

    assert token is not None
    assert token.client_id == "echo-internal"
    assert token.scopes == []


@pytest.mark.asyncio
async def test_echo_token_verifier_accepts_platform_oauth_token():
    from mcp.server.auth.provider import AccessToken

    from app.services.mcp.echo_security import EchoMcpTokenVerifier

    platform_token = AccessToken(
        token="platform-access",
        client_id="mcp-client",
        scopes=["mcp:echo"],
        resource="https://example.com/mcp/platform",
    )
    verifier = EchoMcpTokenVerifier()
    with patch.object(
        verifier._platform_verifier,
        "verify_token",
        AsyncMock(return_value=platform_token),
    ):
        result = await verifier.verify_token("platform-access")

    assert result is platform_token


@pytest.mark.asyncio
async def test_echo_token_verifier_accepts_echo_fixed_token_from_database():
    from app.services.mcp.echo_security import EchoMcpTokenVerifier

    server = SimpleNamespace(
        enabled_status=1,
        sse_url="https://nanzi.example.com/mcp/echo/mcp",
        fixed_token_encrypted="enc:secret-token",
    )
    verifier = EchoMcpTokenVerifier()

    with patch(
        "app.services.mcp.echo_security._load_enabled_echo_servers",
        AsyncMock(return_value=[server]),
    ), patch(
        "app.services.mcp.echo_security.get_api_key_manager"
    ) as manager_factory:
        manager = manager_factory.return_value
        manager.decrypt_api_key.return_value = "echo-fixed-secret"
        result = await verifier.verify_token("echo-fixed-secret")

    assert result is not None
    assert result.client_id == "echo-fixed-token"
    assert result.subject == server.sse_url


@pytest.mark.asyncio
async def test_echo_token_verifier_rejects_unknown_token():
    from app.services.mcp.echo_security import EchoMcpTokenVerifier

    verifier = EchoMcpTokenVerifier()
    with patch.object(
        verifier._platform_verifier,
        "verify_token",
        AsyncMock(return_value=None),
    ), patch(
        "app.services.mcp.echo_security._load_enabled_echo_servers",
        AsyncMock(return_value=[]),
    ), patch(
        "app.services.mcp.echo_security.settings",
        _settings(env="production", echo_enabled=True, internal_bearer=None),
    ):
        assert await verifier.verify_token("not-a-real-token") is None