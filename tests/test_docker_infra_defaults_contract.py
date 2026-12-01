"""Compose / env 模板的基础设施安全默认值契约（纯文本、无 DB）。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "docker" / "docker-compose.yml"
AI_AGENT_COMPOSE = ROOT / "docker" / "docker-compose.ai-agent.yml"
INGRESS_EXAMPLE = ROOT / "k8s_deploy" / "ingress.example.yaml"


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


def test_ai_agent_compose_api_port_not_bound_to_all_interfaces():
    text = AI_AGENT_COMPOSE.read_text(encoding="utf-8")
    assert '"8001:8001"' not in text
    assert "127.0.0.1:8001:8001" in text


def test_ai_agent_compose_sso_token_has_no_weak_laplace_default():
    text = AI_AGENT_COMPOSE.read_text(encoding="utf-8")
    assert "SSO_ACCESS_TOKEN=${SSO_ACCESS_TOKEN:-laplace}" not in text
    assert "SSO_ACCESS_TOKEN=${SSO_ACCESS_TOKEN:-}" in text


def test_ingress_example_enables_internal_deny_snippet():
    text = INGRESS_EXAMPLE.read_text(encoding="utf-8")
    assert re.search(
        r"^\s*nginx\.ingress\.kubernetes\.io/server-snippet:\s*\|",
        text,
        re.MULTILINE,
    ), "server-snippet 须为示例默认启用（非注释）"
    assert re.search(
        r"^\s*location \^~ /internal/ \{",
        text,
        re.MULTILINE,
    ), "须含未注释的 location ^~ /internal/"
    assert re.search(r"^\s*deny all;", text, re.MULTILINE)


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


def test_docker_env_allowed_origins_not_wildcard_default():
    text = (ROOT / "docker/env.example").read_text(encoding="utf-8")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert 'ALLOWED_ORIGINS=["*"]' not in stripped, "docker 模板不得默认可用通配符 CORS"


@pytest.mark.parametrize("rel", ["env.example", "docker/env.example"])
def test_env_templates_warn_cors_origin_convergence(rel: str):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "ALLOWED_ORIGINS" in text
    assert "生产" in text
    assert "收敛" in text or "域名" in text