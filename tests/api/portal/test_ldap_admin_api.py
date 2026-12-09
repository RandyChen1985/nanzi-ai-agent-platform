"""测试连接 / 属性探测接口的权限与错误处理。

这两个接口能列出目录里的人、他们的邮箱和全部属性，必须限管理员。
"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_ldap_test_requires_admin(client: AsyncClient, valid_api_key: str):
    resp = await client.post(
        "/api/portal/auth/ldap/test", headers={"X-API-Key": valid_api_key}
    )
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_ldap_probe_requires_admin(client: AsyncClient, valid_api_key: str):
    resp = await client.post(
        "/api/portal/auth/ldap/probe-attributes", headers={"X-API-Key": valid_api_key}
    )
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_ldap_test_reports_steps_when_unconfigured(
    client: AsyncClient, admin_api_key: str, monkeypatch
):
    """未配置时不应 500，而要分步告诉管理员卡在哪一步。

    用桩固定成「全空配置」—— 开发库里一旦填了地址，这个用例就会变成
    「真的去连目录」而不是验证空配置的分步回报。
    """
    from app.services.ldap_config import LdapConfig

    async def fake_load():
        return LdapConfig(enabled=True)

    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)

    resp = await client.post(
        "/api/portal/auth/ldap/test", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["ok"] is False
    assert data["steps"] and data["steps"][0]["step"] == "parse_url"
    assert data["steps"][0]["ok"] is False
