"""Compose / env 模板的基础设施安全默认值契约（纯文本、无 DB）。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "docker" / "docker-compose.yml"
AI_AGENT_COMPOSE = ROOT / "docker" / "docker-compose.ai-agent.yml"
STAGE_COMPOSE = ROOT / "docker" / "docker-compose.stage.yml"
DOCKERFILE = ROOT / "docker" / "Dockerfile"
INGRESS_EXAMPLE = ROOT / "k8s_deploy" / "ingress.example.yaml"
K8S_DEPLOYMENT = ROOT / "k8s_deploy" / "deployment.yaml"
K8S_CONFIGMAP = ROOT / "k8s_deploy" / "configmap.yaml"


def test_compose_api_service_env_defaults_to_production():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "API_SERVICE_ENV=${API_SERVICE_ENV:-production}" in text


def test_compose_redis_port_not_bound_to_all_interfaces():
    text = COMPOSE.read_text(encoding="utf-8")
    assert '"6379:6379"' not in text
    assert "127.0.0.1:6379:6379" in text


def test_compose_api_port_not_bound_to_all_interfaces():
    text = COMPOSE.read_text(encoding="utf-8")
    # 与《Mozi与智能审批中心部署说明》对齐：Mozi=8082，仅本机绑定
    assert '"8082:8082"' not in text
    assert "127.0.0.1:8082:8082" in text
    assert "8001" not in text


def test_ai_agent_compose_api_port_not_bound_to_all_interfaces():
    text = AI_AGENT_COMPOSE.read_text(encoding="utf-8")
    assert '"8082:8082"' not in text
    assert "127.0.0.1:8082:8082" in text
    assert "8001" not in text


def test_stage_compose_is_centos_friendly_and_binds_loopback_only():
    text = STAGE_COMPOSE.read_text(encoding="utf-8")
    assert STAGE_COMPOSE.is_file()
    # API 绑定可通过 API_HOST_BIND 覆盖；默认仍 127.0.0.1
    assert "${API_HOST_BIND:-127.0.0.1}:8082:8082" in text
    assert "8001" not in text
    assert "127.0.0.1:6379:6379" in text
    assert "127.0.0.1:3306:3306" in text
    assert "host.docker.internal:host-gateway" in text
    assert "MYSQL_HOST=${MYSQL_HOST:-mysql}" in text
    assert "REDIS_HOST=${REDIS_HOST:-redis}" in text
    assert "DATABASE_TYPE=${DATABASE_TYPE:-mysql}" in text
    assert "POSTGRES_HOST" not in text
    assert "POSTGRES_PORT" not in text
    assert "image: docker.m.daocloud.io/library/mysql:8.0" in text
    assert "image: docker.m.daocloud.io/redis/redis-stack:latest" in text
    assert "registry.aliyuncs.com/library/" not in text
    assert "USE_ORACLE_THICK_MODE=${USE_ORACLE_THICK_MODE:-0}" in text
    # 预发不得默认强制挂死不存在的 Oracle Instant Client 路径
    assert "/app/nanzi-aiagent/lib/instantclient_19_30" not in text
    assert "SSO_ACCESS_TOKEN=${SSO_ACCESS_TOKEN:-laplace}" not in text
    assert "--requirepass" in text
    assert "condition: service_healthy" in text


def test_dockerfile_exposes_mozi_port_8082():
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "EXPOSE 8082" in text
    assert "8001" not in text
    assert re.search(r"--port\s+8082\b", text) or "API_SERVICE_PORT" in text


def test_dockerfile_defaults_to_daocloud_base_images():
    """基础镜像默认 DaoCloud；勿用 registry.aliyuncs.com/library（会 insufficient_scope）。"""
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "ARG NODE_IMAGE=docker.m.daocloud.io/library/node:20-slim" in text
    assert "ARG PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.11-slim" in text
    assert "FROM ${NODE_IMAGE}" in text
    assert "FROM ${PYTHON_IMAGE}" in text
    assert "ARG NODE_IMAGE=registry.aliyuncs.com/library/" not in text
    assert "ARG PYTHON_IMAGE=registry.aliyuncs.com/library/" not in text


def test_dockerfile_defaults_to_huawei_pip_and_apt_mirrors():
    """与 Mozi backend Dockerfile 一致：pip/apt 默认华为云。"""
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "ARG PIP_INDEX=https://repo.huaweicloud.com/repository/pypi/simple/" in text
    assert "ARG PIP_HOST=repo.huaweicloud.com" in text
    assert "ARG APT_MIRROR=http://repo.huaweicloud.com" in text
    assert "ENV PIP_INDEX_URL=${PIP_INDEX}" in text
    assert "ENV PIP_TRUSTED_HOST=${PIP_HOST}" in text
    assert "${APT_MIRROR}/debian" in text
    assert "${APT_MIRROR}/debian-security" in text


def test_dockerfile_defaults_playwright_download_to_npmmirror():
    """Playwright Chromium 默认走 npmmirror，避免国内直连官方 CDN 极慢。"""
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert (
        "ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright"
        in text
    )
    assert "ENV PLAYWRIGHT_DOWNLOAD_HOST=${PLAYWRIGHT_DOWNLOAD_HOST}" in text
    assert "playwright install --with-deps chromium" in text


def test_k8s_platform_port_aligned_to_8082():
    deployment = K8S_DEPLOYMENT.read_text(encoding="utf-8")
    configmap = K8S_CONFIGMAP.read_text(encoding="utf-8")
    assert "containerPort: 8082" in deployment
    assert "8001" not in deployment
    assert 'API_SERVICE_PORT: "8082"' in configmap
    assert "8001" not in configmap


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


@pytest.mark.parametrize(
    "rel",
    ["env.example", "docker/env.example", "docker/.env.stage"],
)
def test_env_templates_warn_encryption_key_rotation(rel: str):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "ENCRYPTION_KEY" in text
    assert "轮换" in text


@pytest.mark.parametrize(
    "rel",
    ["env.example", "docker/env.example", "docker/.env.stage"],
)
def test_sso_access_token_not_prefilled_with_laplace(rel: str):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "SSO_ACCESS_TOKEN=laplace" not in text
    assert re.search(r"^SSO_ACCESS_TOKEN=\s*$", text, re.MULTILINE), rel


def test_docker_env_allowed_origins_not_wildcard_default():
    for rel in ("docker/env.example", "docker/.env.stage"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            assert 'ALLOWED_ORIGINS=["*"]' not in stripped, f"{rel} 不得默认可用通配符 CORS"


@pytest.mark.parametrize("rel", ["env.example", "docker/env.example"])
def test_env_templates_warn_cors_origin_convergence(rel: str):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "ALLOWED_ORIGINS" in text
    assert "生产" in text
    assert "收敛" in text or "域名" in text


def test_stage_env_file_targets_compose_service_names():
    """命名对齐 Mozi：docker/.env.stage + docker-compose.stage.yml。"""
    stage_env = ROOT / "docker" / ".env.stage"
    stage_compose = ROOT / "docker" / "docker-compose.stage.yml"
    text = stage_env.read_text(encoding="utf-8")
    compose = stage_compose.read_text(encoding="utf-8")
    assert stage_env.is_file()
    assert re.search(r"^DATABASE_TYPE=mysql\s*$", text, re.MULTILINE)
    assert re.search(r"^MYSQL_HOST=mysql\s*$", text, re.MULTILINE)
    assert re.search(r"^REDIS_HOST=redis\s*$", text, re.MULTILINE)
    assert re.search(r"^API_SERVICE_ENV=development\s*$", text, re.MULTILINE)
    assert re.search(r"^NODE_ID=stage-1\s*$", text, re.MULTILINE)
    assert re.search(r"^USE_ORACLE_THICK_MODE=0\s*$", text, re.MULTILINE)
    assert re.search(r"^API_SERVICE_PORT=8082\s*$", text, re.MULTILINE)
    assert re.search(r"^API_HOST_BIND=0\.0\.0\.0\s*$", text, re.MULTILINE)
    assert re.search(r"^APP_PUBLIC_URL=\s*$", text, re.MULTILINE)
    assert re.search(
        r"^HOST_DATA_DIR=/data/opt/nanzi-ai-agent/docker/data\s*$",
        text,
        re.MULTILINE,
    )
    assert "${API_HOST_BIND:-127.0.0.1}:8082:8082" in compose
    assert re.search(r"^MYSQL_DATA_DIR=\./mysql-data\s*$", text, re.MULTILINE)
    assert re.search(r"^REDIS_DATA_DIR=\./redis-data\s*$", text, re.MULTILINE)
    assert "POSTGRES_HOST" not in text
    assert "POSTGRES_PORT" not in text
    assert "POSTGRES_DB" not in text
    mysql_host = re.search(r"^MYSQL_HOST=(.+)\s*$", text, re.MULTILINE)
    assert mysql_host is not None and mysql_host.group(1).strip() == "mysql"
    assert "- .env.stage" in compose
    assert "POSTGRES_HOST" not in compose
    assert (ROOT / "docker" / "start-stage.sh").is_file()
    assert (ROOT / "docker" / "stop-stage.sh").is_file()
    assert not (ROOT / "docker" / "env.stage.example").exists()


def test_ha_compose_example_is_multi_api_shared_deps_and_all_enable_scheduler():
    """无 K8s 时用 Docker 多 API 验 Gate0/1：共享依赖、三 NODE_ID、全开调度。"""
    path = ROOT / "docker" / "docker-compose.ha.example.yml"
    text = path.read_text(encoding="utf-8")
    assert path.is_file()
    assert "ai-agent-a:" in text
    assert "ai-agent-b:" in text
    assert "ai-agent-c:" in text
    assert "ha-a" in text and "ha-b" in text and "ha-c" in text
    assert "TASK_SCHEDULER_ENABLED" in text
    assert "127.0.0.1:8082:8082" in text
    assert "127.0.0.1:8083:8082" in text
    assert "127.0.0.1:8084:8082" in text
    # 示例不得默认挂 docker.sock（HA 验收与沙箱正交，降低误开公网风险）
    assert "/var/run/docker.sock" not in text
    assert "host.docker.internal" in text


def test_ha_gate01_verify_script_supports_process_and_docker_modes():
    script = ROOT / "docker" / "verify-ha-gate01.sh"
    text = script.read_text(encoding="utf-8")
    assert script.is_file()
    assert "process3" in text
    assert "docker3" in text
    assert "lock:scheduler_leader" in text or "Standby" in text
    assert "8012" in text and "8014" in text
    assert "exactly 1 takeover" in text or "split-brain" in text
    assert "接管" in text or "Standby" in text


def test_ha_events_verify_script_is_three_worker_isolated_from_dev_redis():
    """三机事件冒烟：worker 全开、REDIS_DB=15 隔离、恰一次终态、对照 8002。"""
    script = ROOT / "docker" / "verify-ha-events.sh"
    text = script.read_text(encoding="utf-8")
    assert script.is_file()
    assert "EVENT_DISPATCH_WORKER" in text
    assert "REDIS_DB" in text and "15" in text
    assert "cluster-smoke" in text
    assert "8012" in text and "8014" in text
    assert "8002" in text
    assert "nanzi:events:dispatch" in text