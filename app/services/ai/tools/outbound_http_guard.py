"""智能体 HTTP 出站 SSRF 守卫：字面量 + 全量 DNS 解析 + 逐跳重定向复检。"""
from __future__ import annotations

import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlsplit

import httpx

from app.services.mcp.outbound_host_guard import resolve_host_addresses
from app.services.mcp.url_policy import (
    _BLOCKED_HOSTNAMES,
    _LOOPBACK_HOSTNAMES,
    _ip_is_blocked,
    _parse_literal_ip,
)

logger = logging.getLogger(__name__)

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_REDIRECT_STATUS = frozenset({301, 302, 303, 307, 308})
_BENCHMARK_NETWORK = ipaddress.ip_network("198.18.0.0/15")
DEFAULT_MAX_REDIRECTS = 10


class AgentOutboundUrlBlocked(ValueError):
    """智能体出站 URL 被 SSRF 策略拒绝。"""


def _agent_ip_blocked(ip: ipaddress._BaseAddress) -> bool:
    """元数据 / link-local / 组播永远拒绝；私网与回环默认拒绝（198.18/15 放行）。"""
    if _ip_is_blocked(ip):
        return True
    if ip in _BENCHMARK_NETWORK:
        return False
    if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved:
        return True
    return False


def _guard_resolved_addresses(addresses: list[str]) -> None:
    if not addresses:
        raise AgentOutboundUrlBlocked("域名解析后没有任何可用 IP")
    blocked: list[str] = []
    for candidate in addresses:
        try:
            ip = ipaddress.ip_address(candidate)
        except ValueError as exc:
            raise AgentOutboundUrlBlocked(
                f"域名解析出无法识别的 IP：{candidate}"
            ) from exc
        if _agent_ip_blocked(ip):
            blocked.append(candidate)
    if blocked:
        detail = "、".join(blocked)
        raise AgentOutboundUrlBlocked(
            f"禁止访问内部、私网或元数据地址（{detail}）"
        )


def validate_agent_outbound_url(url: str) -> str:
    """校验出站 URL；通过时返回原串，失败抛 ``AgentOutboundUrlBlocked``。"""
    raw = str(url or "").strip()
    if not raw:
        raise AgentOutboundUrlBlocked("URL 不能为空")

    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise AgentOutboundUrlBlocked("只支持 http:// 或 https:// 地址")
    hostname = str(parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise AgentOutboundUrlBlocked("URL 缺少主机名")
    if parsed.username or parsed.password:
        raise AgentOutboundUrlBlocked("URL 不允许内嵌账号密码")

    if hostname in _BLOCKED_HOSTNAMES or hostname in _LOOPBACK_HOSTNAMES:
        raise AgentOutboundUrlBlocked("禁止访问内网、回环或云元数据主机名")

    literal = _parse_literal_ip(hostname)
    if literal is not None:
        if _agent_ip_blocked(literal):
            raise AgentOutboundUrlBlocked(
                f"Access to internal/private IP {literal} ({hostname}) is restricted."
            )
        return raw

    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else 80
    try:
        addresses = resolve_host_addresses(hostname, port)
    except (socket.gaierror, OSError) as exc:
        raise AgentOutboundUrlBlocked(f"Could not resolve hostname: {hostname}") from exc

    _guard_resolved_addresses(addresses)
    return raw


def validate_url(url: str) -> bool:
    """兼容既有工具入口：安全时返回 True。"""
    validate_agent_outbound_url(url)
    return True


def assert_agent_outbound_url(url: str) -> str:
    """Playwright / 调用方断言式校验；失败抛 ``AgentOutboundUrlBlocked``。"""
    return validate_agent_outbound_url(url)


async def goto_public_page(page, url: str, **kwargs) -> None:
    """Playwright ``page.goto``：首跳与落点 URL 均过 SSRF 守卫，并拦截子资源私网请求。"""
    validated = assert_agent_outbound_url(url)

    async def _guard_route(route) -> None:
        try:
            assert_agent_outbound_url(route.request.url)
        except AgentOutboundUrlBlocked:
            await route.abort()
            return
        await route.continue_()

    await page.route("**/*", _guard_route)
    try:
        await page.goto(validated, **kwargs)
        try:
            assert_agent_outbound_url(page.url)
        except AgentOutboundUrlBlocked:
            await page.close()
            raise
    finally:
        try:
            await page.unroute("**/*", _guard_route)
        except Exception:
            logger.debug("Playwright unroute failed after guarded goto", exc_info=True)


async def send_outbound_http_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    **kwargs,
) -> httpx.Response:
    """``follow_redirects=False`` 发请求，逐跳对 Location 再校验 SSRF。"""
    current = validate_agent_outbound_url(url)
    method_upper = method.upper()
    pending_kwargs = dict(kwargs)

    for _ in range(max_redirects + 1):
        response = await client.request(
            method_upper,
            current,
            follow_redirects=False,
            **pending_kwargs,
        )
        if response.status_code not in _REDIRECT_STATUS:
            return response

        location = response.headers.get("location")
        if not location:
            return response

        next_url = urljoin(str(response.url), location)
        validate_agent_outbound_url(next_url)

        # 301/302/303 按常见语义降为 GET；307/308 保留方法与 body
        if response.status_code in {301, 302, 303}:
            method_upper = "GET"
            pending_kwargs.pop("json", None)
            pending_kwargs.pop("content", None)
            pending_kwargs.pop("data", None)
        current = next_url

    raise AgentOutboundUrlBlocked("重定向次数过多")