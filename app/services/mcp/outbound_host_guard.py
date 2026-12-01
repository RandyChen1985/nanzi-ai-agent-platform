"""MCP 出站 DNS 守卫：解析后拒绝元数据 / 私网 / 回环（可配置放行内网）。"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from app.services.mcp.url_policy import (
    McpUrlPolicyError,
    _ip_is_blocked,
    _parse_literal_ip,
    validate_mcp_outbound_url,
)

if TYPE_CHECKING:
    pass


def mcp_outbound_allows_private_network() -> bool:
    from app.core.config import get_settings

    return bool(get_settings().MCP_OUTBOUND_ALLOW_PRIVATE_NETWORK)


def ip_is_blocked_for_mcp_outbound(
    ip: ipaddress._BaseAddress,
    *,
    allow_private: bool,
) -> bool:
    """元数据 / link-local 永远拒绝；私网与回环由管理员开关决定。"""
    if _ip_is_blocked(ip):
        return True
    if allow_private:
        return False
    if ip.is_loopback or ip.is_private or ip.is_reserved:
        return True
    return False


def resolve_host_addresses(host: str, port: int) -> list[str]:
    """同步解析全部 A/AAAA，调用方负责线程池。"""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = str(info[4][0])
        if address not in addresses:
            addresses.append(address)
    return addresses


def guard_resolved_addresses(
    addresses: list[str],
    *,
    allow_private: bool | None = None,
) -> None:
    if allow_private is None:
        allow_private = mcp_outbound_allows_private_network()
    if not addresses:
        raise McpUrlPolicyError("MCP 服务地址解析后没有任何可用 IP")
    blocked: list[str] = []
    for candidate in addresses:
        try:
            ip = ipaddress.ip_address(candidate)
        except ValueError as exc:
            raise McpUrlPolicyError(
                f"MCP 服务地址解析出无法识别的 IP：{candidate}"
            ) from exc
        if ip_is_blocked_for_mcp_outbound(ip, allow_private=allow_private):
            blocked.append(candidate)
    if blocked:
        detail = "、".join(blocked)
        if allow_private:
            raise McpUrlPolicyError(
                f"MCP 服务地址解析到云元数据或不可用地址（{detail}）"
            )
        raise McpUrlPolicyError(
            f"MCP 服务地址解析到内网 / 回环 / 元数据等不可用地址（{detail}）"
        )


async def guard_mcp_outbound_url_after_dns(
    value: str,
    *,
    allow_private: bool | None = None,
) -> str:
    """字面量校验 + 域名 DNS 全量解析后复检。"""
    if allow_private is None:
        allow_private = mcp_outbound_allows_private_network()
    raw = validate_mcp_outbound_url(value, allow_private=allow_private)
    parsed = urlsplit(raw)
    hostname = str(parsed.hostname or "").strip()
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme.lower() == "https" else 80
    if _parse_literal_ip(hostname) is not None:
        return raw
    loop = asyncio.get_running_loop()
    try:
        addresses = await loop.run_in_executor(
            None, resolve_host_addresses, hostname, port
        )
    except (socket.gaierror, OSError) as exc:
        raise McpUrlPolicyError(f"MCP 服务地址域名解析失败：{hostname}（{exc}）") from exc
    guard_resolved_addresses(addresses, allow_private=allow_private)
    return raw