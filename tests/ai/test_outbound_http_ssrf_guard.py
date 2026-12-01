"""智能体 HTTP 出站 SSRF：validate_url、重定向逐跳校验与调用点契约。"""
from __future__ import annotations

import socket
from pathlib import Path
from typing import List
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services.ai.tools.outbound_http_guard import (
    AgentOutboundUrlBlocked,
    assert_agent_outbound_url,
    goto_public_page,
    send_outbound_http_request,
    validate_agent_outbound_url,
)

pytestmark = pytest.mark.no_infrastructure

_REPO_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_IP = "93.184.216.34"


def test_literal_private_ip_rejected():
    with pytest.raises(ValueError, match="内网|私网|restricted|禁止|不可用"):
        validate_agent_outbound_url("http://192.168.0.1/internal")


def test_literal_loopback_rejected():
    with pytest.raises(ValueError):
        validate_agent_outbound_url("http://127.0.0.1:8080/admin")


@patch("app.services.ai.tools.outbound_http_guard.resolve_host_addresses")
def test_dns_any_private_address_rejected(mock_resolve):
    mock_resolve.return_value = ["8.8.8.8", "10.0.0.1"]
    with pytest.raises(ValueError, match="内网|私网|解析|restricted|禁止"):
        validate_agent_outbound_url("https://dual-stack.example/path")


@patch("app.services.ai.tools.outbound_http_guard.resolve_host_addresses")
def test_dns_all_public_allowed(mock_resolve):
    mock_resolve.return_value = [PUBLIC_IP]
    assert validate_agent_outbound_url("https://safe.example/") == "https://safe.example/"


def _recording_transport(handler):
    requested: List[str] = []

    def _wrapped(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return handler(request)

    return httpx.MockTransport(_wrapped), requested


@patch("app.services.ai.tools.outbound_http_guard.resolve_host_addresses")
@pytest.mark.asyncio
async def test_redirect_to_internal_blocked_before_second_hop(mock_resolve):
    def _fake_resolve(host: str, port: int) -> list[str]:
        if host == "start.example":
            return [PUBLIC_IP]
        raise socket.gaierror("unexpected host")

    mock_resolve.side_effect = _fake_resolve

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302, headers={"location": "http://169.254.169.254/latest/meta-data/"}
        )

    transport, requested = _recording_transport(_handler)
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        with pytest.raises(ValueError):
            await send_outbound_http_request(client, "GET", "https://start.example/")

    assert requested == ["https://start.example/"]


@patch("app.services.ai.tools.outbound_http_guard.resolve_host_addresses")
@pytest.mark.asyncio
async def test_redirect_to_public_allowed(mock_resolve):
    calls: list[tuple[str, int]] = []

    def _fake_resolve(host: str, port: int) -> list[str]:
        calls.append((host, port))
        return [PUBLIC_IP]

    mock_resolve.side_effect = _fake_resolve

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "start.example":
            return httpx.Response(302, headers={"location": "https://final.example/page"})
        return httpx.Response(200, text="ok")

    transport, requested = _recording_transport(_handler)
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        response = await send_outbound_http_request(client, "GET", "https://start.example/")

    assert response.status_code == 200
    assert requested == ["https://start.example/", "https://final.example/page"]
    assert ("final.example", 443) in calls


def test_validate_url_delegates_to_guard():
    from app.services.ai.tools import system_tools

    source = Path(system_tools.__file__).read_text(encoding="utf-8")
    assert "outbound_http_guard" in source or "validate_agent_outbound_url" in source


def test_fetch_static_web_url_uses_outbound_guard_contract():
    path = _REPO_ROOT / "app/services/ai/tools/advanced_auxiliary_tools.py"
    source = path.read_text(encoding="utf-8")
    assert "send_outbound_http_request" in source or "outbound_http_guard" in source


def test_generic_api_validates_before_http_contract():
    path = _REPO_ROOT / "app/services/ai/tools/generic_api.py"
    source = path.read_text(encoding="utf-8")
    assert (
        "validate_agent_outbound_url" in source
        or "outbound_http_guard" in source
    )
    assert "follow_redirects=False" in source or "send_outbound_http_request" in source


def test_assert_agent_outbound_url_delegates():
    with pytest.raises(AgentOutboundUrlBlocked):
        assert_agent_outbound_url("http://10.0.0.1/x")


@patch("app.services.ai.tools.outbound_http_guard.resolve_host_addresses")
@pytest.mark.asyncio
async def test_goto_public_page_rejects_post_redirect_internal(mock_resolve):
    mock_resolve.return_value = [PUBLIC_IP]

    page = AsyncMock()
    page.url = "https://safe.example/entry"

    async def _goto(_url, **kwargs):
        page.url = "http://192.168.0.1/secret"

    page.goto = AsyncMock(side_effect=_goto)
    page.close = AsyncMock()
    page.route = AsyncMock()
    page.unroute = AsyncMock()

    with pytest.raises(AgentOutboundUrlBlocked):
        await goto_public_page(page, "https://safe.example/entry", wait_until="load")

    page.goto.assert_awaited_once()
    page.close.assert_awaited_once()


@patch("app.services.ai.tools.outbound_http_guard.resolve_host_addresses")
@pytest.mark.asyncio
async def test_goto_public_page_allows_public_final_url(mock_resolve):
    mock_resolve.return_value = [PUBLIC_IP]

    page = AsyncMock()
    page.url = "https://safe.example/done"
    page.goto = AsyncMock()
    page.close = AsyncMock()
    page.route = AsyncMock()
    page.unroute = AsyncMock()

    await goto_public_page(page, "https://safe.example/entry", timeout=5000)

    page.goto.assert_awaited_once_with(
        "https://safe.example/entry", timeout=5000
    )
    page.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_goto_public_page_blocks_before_goto():
    page = AsyncMock()
    page.goto = AsyncMock()

    with pytest.raises(AgentOutboundUrlBlocked):
        await goto_public_page(page, "http://127.0.0.1/admin")

    page.goto.assert_not_awaited()


def test_web_renderer_uses_playwright_outbound_guard_contract():
    path = _REPO_ROOT / "app/services/ai/tools/advanced_auxiliary_tools.py"
    source = path.read_text(encoding="utf-8")
    marker = "async def web_renderer_and_snapshot"
    start = source.index(marker)
    chunk = source[start : start + 2500]
    assert "goto_public_page" in chunk
    assert "validate_url" in chunk


def test_baidu_playwright_search_uses_goto_public_page_contract():
    path = _REPO_ROOT / "app/services/ai/tools/advanced_auxiliary_tools.py"
    source = path.read_text(encoding="utf-8")
    marker = "async def web_search_baidu_raw"
    start = source.index(marker)
    chunk = source[start : start + 1200]
    assert "goto_public_page" in chunk