"""Ecology10 picc 访问门契约（读源码，无基础设施）。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]


def test_integration_ecology10_routes_and_auth():
    src = (
        ROOT / "app/api/portal/endpoints/integration_ecology10.py"
    ).read_text(encoding="utf-8")
    assert "require_picc_integration" in src
    assert '/status"' in src or "/status" in src
    assert "/workflows/{request_id}" in src
    assert "probe_token" in src
    assert "fetch_business_detail_for_integration" in src
    assert "fetch_todos_for_integration" in src
    assert "/todos" in src

    api = (ROOT / "app/api/portal/api.py").read_text(encoding="utf-8")
    assert "integration_ecology10.router" in api
    assert 'prefix="/integration/ecology10"' in api
    # 集成路由不挂 require_api_key，只认集成 Key
    block = api.split("integration_ecology10.router")[1].split("portal_router.include_router")[0]
    assert "require_api_key" not in block


def test_deps_integration_rejects_session_cookies():
    src = (ROOT / "app/api/portal/deps_integration.py").read_text(encoding="utf-8")
    assert "PICC_INTEGRATION_API_KEY" in src
    assert "portal_session" in src
    assert "须使用集成 API Key" in src


def test_default_userid_migration_and_model():
    pg = (ROOT / "db-prod-pg/V163-plugin-default-userid.sql").read_text(
        encoding="utf-8"
    )
    mysql = (ROOT / "db-prod/V263-plugin-default-userid.sql").read_text(
        encoding="utf-8"
    )
    assert "default_userid" in pg
    assert "default_userid" in mysql
    model = (ROOT / "app/models/plugin_settings.py").read_text(encoding="utf-8")
    assert "default_userid" in model
