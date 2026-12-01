"""P0：SSO 凭据与 TLS 相关配置的默认值与生产告警。"""
import logging

import pytest

from app.core.config import Settings, _warn_sso_access_token_in_production

pytestmark = pytest.mark.no_infrastructure

_BASE = {
    "_env_file": None,
    "MYSQL_HOST": "localhost",
    "MYSQL_DB": "nanzi_ai_agent_platform",
    "MYSQL_USER": "root",
    "MYSQL_PASSWORD": "secret",
    "REDIS_HOST": "localhost",
    "ENCRYPTION_KEY": "KkJgK_d-1Jda9CAp7iGhRDzuXLYZfnid2siBeIC5lqw=",
}


def test_sso_access_token_defaults_to_empty_not_laplace():
    settings = Settings(**_BASE)
    assert settings.SSO_ACCESS_TOKEN == ""


def test_sso_tls_verify_defaults_true():
    settings = Settings(**_BASE)
    assert settings.SSO_TLS_VERIFY is True


def test_production_logs_when_sso_login_on_but_access_token_empty(caplog):
    caplog.set_level(logging.ERROR)
    settings = Settings(
        **_BASE,
        API_SERVICE_ENV="production",
        SSO_ACCESS_TOKEN="",
        SSO_LOGIN_AD="on",
    )
    _warn_sso_access_token_in_production(settings)
    assert any("SSO_ACCESS_TOKEN" in rec.message for rec in caplog.records)