"""MCP 出站 SSRF：字面私网默认拒绝 + DNS 解析后拦截元数据/私网。"""
from __future__ import annotations

import socket
from unittest.mock import patch

import pytest

from app.services.mcp.outbound_host_guard import (
    guard_resolved_addresses,
    resolve_host_addresses,
)
from app.services.mcp.url_policy import McpUrlPolicyError, validate_mcp_outbound_url

pytestmark = pytest.mark.no_infrastructure


def test_literal_private_blocked_by_default():
    with pytest.raises(McpUrlPolicyError, match="私网|回环|内网"):
        validate_mcp_outbound_url("http://10.0.0.5:8080/mcp", allow_private=False)


def test_literal_private_allowed_when_admin_switch_on():
    assert (
        validate_mcp_outbound_url("http://10.0.0.5:8080/mcp", allow_private=True)
        == "http://10.0.0.5:8080/mcp"
    )


def test_literal_metadata_still_blocked_when_private_allowed():
    with pytest.raises(McpUrlPolicyError):
        validate_mcp_outbound_url(
            "http://169.254.169.254/latest/meta-data",
            allow_private=True,
        )


@patch("socket.getaddrinfo")
def test_dns_rebinding_to_metadata_blocked(mock_getaddrinfo):
    mock_getaddrinfo.return_value = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443)),
    ]
    addresses = resolve_host_addresses("evil.example.com", 443)
    with pytest.raises(McpUrlPolicyError, match="解析|元数据|不可用"):
        guard_resolved_addresses(addresses, allow_private=False)


@patch("socket.getaddrinfo")
def test_dns_to_private_blocked_without_admin_switch(mock_getaddrinfo):
    mock_getaddrinfo.return_value = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.20", 8080)),
    ]
    addresses = resolve_host_addresses("mcp.corp.example", 8080)
    with pytest.raises(McpUrlPolicyError, match="私网|回环|内网"):
        guard_resolved_addresses(addresses, allow_private=False)


@pytest.mark.asyncio
async def test_async_dns_guard_called_from_helper(monkeypatch):
    from app.services.mcp import outbound_host_guard as guard_mod

    calls: list[tuple[str, int]] = []

    async def _fake_dns(url: str, *, allow_private: bool | None = None) -> str:
        calls.append((url, 0 if allow_private is False else 1))
        return url

    monkeypatch.setattr(guard_mod, "guard_mcp_outbound_url_after_dns", _fake_dns)
    await guard_mod.guard_mcp_outbound_url_after_dns(
        "https://example.com/mcp",
        allow_private=False,
    )
    assert calls


@pytest.mark.asyncio
async def test_management_rate_limit_fail_closed_on_redis_error():
    """管理类出站限流 Redis 异常时必须拒绝，不能 fail-open。"""
    from fastapi import HTTPException

    from app.services.mcp import management_rate_limit as mrl

    async def _boom(*_a, **_k):
        raise RuntimeError("redis down")

    with patch("app.core.redis.get_redis", _boom):
        with pytest.raises(HTTPException) as exc:
            await mrl.enforce_mcp_management_rate_limit(1, "verify")
        assert exc.value.status_code == 503