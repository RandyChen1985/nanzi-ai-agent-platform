"""门户 Cookie 写与 MCP OAuth 确认：同源提交均要求 Origin 或 Referer（双缺拒绝）。"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.no_infrastructure


def _req(headers: dict | None = None):
    return SimpleNamespace(headers=headers or {})


def test_same_site_submission_portal_rejects_when_both_headers_missing():
    from app.core.same_site import same_site_submission

    assert same_site_submission(_req({}), "portal.example.com", require_origin_or_referer=True) is False


def test_same_site_submission_portal_rejects_null_origin():
    from app.core.same_site import same_site_submission

    assert (
        same_site_submission(
            _req({"origin": "null"}),
            "portal.example.com",
            require_origin_or_referer=True,
        )
        is False
    )


def test_same_site_submission_portal_rejects_cross_origin():
    from app.core.same_site import same_site_submission

    assert (
        same_site_submission(
            _req({"origin": "https://evil.example.com"}),
            "portal.example.com",
            require_origin_or_referer=True,
        )
        is False
    )


def test_same_site_submission_portal_accepts_matching_origin():
    from app.core.same_site import same_site_submission

    assert (
        same_site_submission(
            _req({"origin": "https://portal.example.com"}),
            "portal.example.com",
            require_origin_or_referer=True,
        )
        is True
    )


def test_same_site_submission_portal_accepts_matching_referer_only():
    from app.core.same_site import same_site_submission

    assert (
        same_site_submission(
            _req({"referer": "https://portal.example.com/dashboard/settings"}),
            "portal.example.com",
            require_origin_or_referer=True,
        )
        is True
    )


def test_same_site_submission_mcp_rejects_when_both_headers_missing():
    from app.core.same_site import same_site_submission

    assert same_site_submission(_req({}), "mcp.example.com", require_origin_or_referer=True) is False


def test_mcp_platform_same_site_requires_origin_or_referer(monkeypatch):
    from app.api import mcp_platform

    monkeypatch.setattr(mcp_platform, "_base_url", lambda: "https://mcp.example.com")
    assert mcp_platform._same_site_submission(_req({})) is False
    assert mcp_platform._same_site_submission(_req({"origin": "https://mcp.example.com"})) is True


@pytest.mark.asyncio
async def test_require_portal_same_site_raises_403():
    from app.core.same_site import require_portal_same_site

    request = _req({})
    with patch("app.core.same_site.portal_expected_netloc", return_value="portal.example.com"):
        with pytest.raises(HTTPException) as exc_info:
            await require_portal_same_site(request)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_require_portal_same_site_passes_with_origin():
    from app.core.same_site import require_portal_same_site

    request = _req({"origin": "https://portal.example.com"})
    with patch("app.core.same_site.portal_expected_netloc", return_value="portal.example.com"):
        await require_portal_same_site(request)  # type: ignore[arg-type]