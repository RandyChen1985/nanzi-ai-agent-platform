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


# --------------------------------------------------------------------------- #
# 过滤器向导：取值聚合与人数试算
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_attribute_values_rejects_bad_attr_name(client: AsyncClient, admin_api_key: str):
    """属性名进 attributes 参数前要做格式校验。"""
    resp = await client.post(
        "/api/portal/auth/ldap/attribute-values",
        json={"attr": "mail)(objectClass=*", "limit": 10},
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code in (400, 503)


@pytest.mark.asyncio
async def test_count_users_rejects_unbalanced_filter(client: AsyncClient, admin_api_key: str):
    """括号不配对直接 400，别等到目录那边报错。"""
    resp = await client.post(
        "/api/portal/auth/ldap/count-users",
        json={"filter": "(objectClass=inetOrgPerson"},
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 400
    assert "括号" in str(resp.json().get("message") or resp.json().get("detail"))


@pytest.mark.asyncio
async def test_count_users_rejects_login_placeholder(client: AsyncClient, admin_api_key: str):
    """试算用的是「范围」，带 {login} 的过滤器是按单个人检索的，语义不对。"""
    resp = await client.post(
        "/api/portal/auth/ldap/count-users",
        json={"filter": "(&(objectClass=inetOrgPerson)(uid={login}))"},
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 400
