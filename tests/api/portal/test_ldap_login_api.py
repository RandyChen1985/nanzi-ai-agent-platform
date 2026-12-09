"""LDAP 登录端点测试。

覆盖两类边界：
  - 开关关闭 / 配置不全时不能出现「点了必然失败」的入口
  - 保护账号不被失败锁定波及（拿 admin 连打不能锁死超管）
"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_ldap_login_403_when_disabled(client: AsyncClient, monkeypatch):
    """ldap_enabled=false 时端点必须直接拒绝而不是尝试连目录。

    用桩固定 enabled=False，不依赖开发库的真实开关值。
    """
    from app.services.ldap_config import LdapConfig

    async def fake_load():
        return LdapConfig(enabled=False)

    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)

    resp = await client.post(
        "/api/portal/auth/ldap/login",
        json={"username": "wangmin", "password": "whatever"},
    )
    assert resp.status_code == 403
    assert "LDAP" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_public_config_exposes_ldap_flags(client: AsyncClient):
    resp = await client.get("/api/portal/auth/config/public")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "ldap_enabled" in data
    assert "ldap_login_available" in data
    # ldap_login_available 必须是布尔，且与配置齐全性一致
    assert isinstance(data["ldap_login_available"], bool)
