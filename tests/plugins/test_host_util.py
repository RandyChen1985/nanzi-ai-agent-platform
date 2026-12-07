"""HostUtil 与 Java SDK 行为对齐。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_before_request_check_headers_strips_trailing_slash_and_sets_content_type():
    from app.plugins.ecology10.util.HostUtil import HostUtil

    headers: dict[str, str] = {}
    host = HostUtil.beforeRequestCheckHeaders(
        "https://api.example.com/", headers, "application/json"
    )
    assert host == "https://api.example.com"
    assert headers["Content-Type"] == "application/json"


def test_before_request_check_headers_none_host_returns_empty():
    from app.plugins.ecology10.util.HostUtil import HostUtil

    headers: dict[str, str] = {}
    assert HostUtil.beforeRequestCheckHeaders(None, headers, "text/plain") == ""
    assert headers["Content-Type"] == "text/plain"


def test_before_request_check_headers_none_headers_still_returns_host():
    """与 Java 一致：headers 为 null 时仍规范化 host（本地新建 map 不影响调用方引用）。"""
    from app.plugins.ecology10.util.HostUtil import HostUtil

    host = HostUtil.beforeRequestCheckHeaders(
        "https://api.example.com/", None, "application/x-www-form-urlencoded"
    )
    assert host == "https://api.example.com"
