"""Jira 客户端 TLS 校验：默认开启，可由 JIRA_VERIFY_SSL 覆盖。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

JIRA_TOOLS = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "app"
    / "services"
    / "ai"
    / "tools"
    / "jira_tools.py"
)


def test_jira_client_defaults_verify_ssl_true():
    text = JIRA_TOOLS.read_text(encoding="utf-8")
    assert "verify_ssl=False" not in text
    assert re.search(
        r"verify_ssl\s*=\s*_jira_verify_ssl\(\)|verify_ssl\s*=\s*.+\(\)",
        text,
    ), "须通过辅助函数/env 解析 verify_ssl，禁止硬编码 False"


def test_jira_verify_ssl_reads_environment():
    text = JIRA_TOOLS.read_text(encoding="utf-8")
    assert "JIRA_VERIFY_SSL" in text
    assert re.search(r"getenv\(\s*[\"']JIRA_VERIFY_SSL", text)