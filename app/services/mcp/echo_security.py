"""Echo MCP 入站安全：生产默认不挂载，显式开启时要求 Bearer。"""

from __future__ import annotations

import hmac
import logging
from typing import Any

from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from sqlalchemy import select

from app.core.config import Settings, settings
from app.models.mcp import McpServer
from app.services.mcp.platform_oauth import PlatformMcpTokenVerifier
from app.utils.encryption import get_api_key_manager

logger = logging.getLogger(__name__)

ECHO_MCP_PATH_PREFIX = "/mcp/echo/"
_BEARER_TOKEN_MAX_LEN = 512


def is_echo_mcp_mounted(settings_obj: Settings | None = None) -> bool:
    """非生产默认可挂载；生产须 ``ECHO_MCP_ENABLED=true``。"""
    cfg = settings_obj or settings
    if not cfg.is_production:
        return True
    return bool(cfg.ECHO_MCP_ENABLED)


def echo_mcp_requires_transport_auth(settings_obj: Settings | None = None) -> bool:
    """仅在生产且显式开启 Echo 时，在 MCP 传输层要求 Bearer。"""
    cfg = settings_obj or settings
    return cfg.is_production and bool(cfg.ECHO_MCP_ENABLED)


def _echo_base_url() -> str:
    value = (
        str(settings.APP_PUBLIC_URL or "").strip()
        or "http://localhost:8082"
    ).rstrip("/")
    return value or "http://localhost:8082"


def echo_mcp_resource_url() -> str:
    return f"{_echo_base_url()}{ECHO_MCP_PATH_PREFIX}mcp"


def echo_mcp_auth_settings(settings_obj: Settings | None = None) -> AuthSettings | None:
    if not echo_mcp_requires_transport_auth(settings_obj):
        return None
    base = _echo_base_url()
    return AuthSettings(
        issuer_url=base,
        resource_server_url=echo_mcp_resource_url(),
        required_scopes=[],
        validate_token_resource=False,
    )


async def _load_enabled_echo_servers() -> list[McpServer]:
    from app.core.orm import AsyncSessionLocal

    pattern = f"%{ECHO_MCP_PATH_PREFIX}%"
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(McpServer).where(
                    McpServer.enabled_status == 1,
                    McpServer.sse_url.like(pattern),
                )
            )
        ).scalars().all()
    return list(rows)


def _token_matches_echo_fixed_token(server: Any, token: str) -> bool:
    encrypted = getattr(server, "fixed_token_encrypted", None)
    if not encrypted:
        return False
    try:
        decrypted = get_api_key_manager().decrypt_api_key(encrypted)
    except Exception:  # noqa: BLE001 - 单条损坏配置不阻断其它实例
        logger.warning("[EchoMCP] 无法解密 Echo 固定 Token（server_id=%s）", getattr(server, "id", "?"))
        return False
    return hmac.compare_digest(token, str(decrypted or ""))


class EchoMcpTokenVerifier:
    """Echo MCP 传输层 Bearer：Platform OAuth、Echo 固定 Token 或内部密钥。"""

    def __init__(self) -> None:
        self._platform_verifier = PlatformMcpTokenVerifier()

    async def verify_token(self, token: str) -> AccessToken | None:
        normalized = str(token or "").strip()
        if not normalized or len(normalized) > _BEARER_TOKEN_MAX_LEN:
            return None

        platform_token = await self._platform_verifier.verify_token(normalized)
        if platform_token is not None:
            return platform_token

        internal = str(settings.ECHO_MCP_INTERNAL_BEARER or "").strip()
        if internal and hmac.compare_digest(normalized, internal):
            return AccessToken(
                token=normalized,
                client_id="echo-internal",
                scopes=[],
                resource=echo_mcp_resource_url(),
            )

        for server in await _load_enabled_echo_servers():
            if _token_matches_echo_fixed_token(server, normalized):
                return AccessToken(
                    token=normalized,
                    client_id="echo-fixed-token",
                    scopes=[],
                    resource=echo_mcp_resource_url(),
                    subject=str(getattr(server, "sse_url", "") or ""),
                )
        return None


def echo_mcp_token_verifier() -> EchoMcpTokenVerifier | None:
    if not echo_mcp_requires_transport_auth():
        return None
    return EchoMcpTokenVerifier()


__all__ = [
    "EchoMcpTokenVerifier",
    "echo_mcp_auth_settings",
    "echo_mcp_requires_transport_auth",
    "echo_mcp_resource_url",
    "echo_mcp_token_verifier",
    "is_echo_mcp_mounted",
]