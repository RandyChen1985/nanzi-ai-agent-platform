"""OA SSO getToken / 打开链（对齐 Mozi portal_sso，nanzi 精简版）。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.approval.weaver.sso import (
    PortalSsoError,
    build_oa_sso_document_url,
    host_from_url,
    login_id_from_user,
    parse_oa_sso_token,
    trusted_oa_hosts,
)


def test_trusted_hosts_default_and_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("KSYUN_OA_SSO_TRUSTED_HOSTS", raising=False)
    monkeypatch.delenv("KSYUN_OA_DETAIL_URL", raising=False)
    hosts = trusted_oa_hosts(environ={})
    assert "oa.ksyun.com" in hosts
    assert "oa-test.ksyun.com" in hosts

    hosts2 = trusted_oa_hosts(
        environ={
            "KSYUN_OA_SSO_TRUSTED_HOSTS": "oa.example.com",
            "KSYUN_OA_DETAIL_URL": "https://oa-custom.example/api/x",
        }
    )
    assert "oa.example.com" in hosts2
    assert "oa-custom.example" in hosts2


def test_host_from_url_rejects_untrusted():
    with pytest.raises(PortalSsoError):
        host_from_url("https://evil.example/foo", trusted={"oa.ksyun.com"})


def test_build_sso_document_url():
    token = "a" * 64
    url = build_oa_sso_document_url(
        host="oa.ksyun.com", sso_token=token, request_id="1911962"
    )
    assert url.startswith("https://oa.ksyun.com/workflow/request/ViewRequestForwardSPA.jsp?")
    assert "requestid=1911962" in url
    assert f"ssoToken={token}" in url


def test_parse_token_and_login_id():
    assert parse_oa_sso_token("b" * 64) == "b" * 64
    with pytest.raises(PortalSsoError):
        parse_oa_sso_token("not-a-token")
    assert login_id_from_user({"email": "a@ksyun.com"}) == "a@ksyun.com"
    with pytest.raises(PortalSsoError):
        login_id_from_user({"user_name": "alice"})
