"""Compose / env 模板的基础设施安全默认值契约（纯文本、无 DB）。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "docker" / "docker-compose.yml"


def test_compose_api_service_env_defaults_to_production():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "API_SERVICE_ENV=${API_SERVICE_ENV:-production}" in text


def test_compose_redis_port_not_bound_to_all_interfaces():
    text = COMPOSE.read_text(encoding="utf-8")
    assert '"6379:6379"' not in text
    assert "127.0.0.1:6379:6379" in text


def test_compose_api_port_not_bound_to_all_interfaces():
    text = COMPOSE.read_text(encoding="utf-8")
    assert '"8001:8001"' not in text
    assert "127.0.0.1:8001:8001" in text


@pytest.mark.parametrize("rel", ["env.example", "docker/env.example"])
def test_env_templates_warn_encryption_key_rotation(rel: str):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "ENCRYPTION_KEY" in text
    assert "生产" in text and "轮换" in text


@pytest.mark.parametrize("rel", ["env.example", "docker/env.example"])
def test_sso_access_token_not_prefilled_with_laplace(rel: str):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "SSO_ACCESS_TOKEN=laplace" not in text
    assert re.search(r"^SSO_ACCESS_TOKEN=\s*$", text, re.MULTILINE), rel