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
async def test_count_users_maps_directory_truncation_to_503(
    client: AsyncClient, admin_api_key: str, monkeypatch
):
    """目录服务端截断属于服务不可用（503），不是用户 filter 写错（400）。"""
    from app.services.ldap_config import LdapConfig
    from app.services.ldap_service import LdapError

    async def fake_load():
        return LdapConfig(
            enabled=True,
            server_url="ldaps://h:636",
            base_dn="DC=x,DC=cn",
            bind_dn="CN=s,DC=x,DC=cn",
            bind_password="p",
        )

    async def fake_count(_cfg, _filter, limit=5000):
        raise LdapError(
            "dir_truncated", "目录检索被服务端截断", detail="sizeLimitExceeded"
        )

    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)
    monkeypatch.setattr(
        "app.services.ldap_service.LdapService.count_by_filter", fake_count
    )

    resp = await client.post(
        "/api/portal/auth/ldap/count-users",
        json={"filter": "(objectClass=person)"},
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 503, resp.text
    assert "dir_truncated" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_count_users_accepts_login_placeholder(client: AsyncClient, admin_api_key: str):
    """带 {login} 的过滤器要能被接受：服务端自动剥掉定位子句后按范围数人头。

    向导生成的必然是 `(&(uid={login})(objectClass=...))` 形式，若这里直接拒绝，
    「试算可登录人数」按钮就永远失败。剥完没有剩余范围条件时才应报 400。
    """
    resp = await client.post(
        "/api/portal/auth/ldap/count-users",
        json={"filter": "(&(objectClass=inetOrgPerson)(uid={login}))"},
        headers={"X-API-Key": admin_api_key},
    )
    # 目录可达时 200；不可达时 503 —— 都不该是「因为含 {login} 而 400」
    assert resp.status_code in (200, 503)
    assert resp.status_code != 400

    # 剥完什么都不剩（只有登录条件）才拒绝
    only_login = await client.post(
        "/api/portal/auth/ldap/count-users",
        json={"filter": "(uid={login})"},
        headers={"X-API-Key": admin_api_key},
    )
    assert only_login.status_code == 400


# --------------------------------------------------------------------------- #
# 同步日志与状态摘要
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_sync_status_shape(client: AsyncClient, admin_api_key: str):
    """参数页摘要条要能回答：开没开、会不会自己跑、下次几点、上次结果。"""
    resp = await client.get(
        "/api/portal/management/ldap-sync-status", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    for key in ("state", "login_enabled", "sync_enabled", "schedule", "schedule_label", "next_run_at", "last"):
        assert key in data, f"缺少 {key}"
    assert data["state"] in ("disabled", "manual", "scheduled")
    # 周期为 off 时一定不给下次时间
    if data["schedule"] == "off":
        assert data["next_run_at"] is None


@pytest.mark.asyncio
async def test_sync_logs_rejects_unknown_source(client: AsyncClient, admin_api_key: str):
    resp = await client.get(
        "/api/portal/management/sync-logs?source=bogus", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_sync_logs_list_and_404(client: AsyncClient, admin_api_key: str):
    resp = await client.get(
        "/api/portal/management/sync-logs?source=ldap", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert isinstance(data["items"], list)
    assert isinstance(data["total"], int)

    missing = await client.get(
        "/api/portal/management/sync-logs/999999", headers={"X-API-Key": admin_api_key}
    )
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_sync_statuses_covers_both_sources(client: AsyncClient, admin_api_key: str):
    """菜单标志要一次拿到两侧状态，否则每个菜单项都得单独请求一次。"""
    resp = await client.get(
        "/api/portal/management/sync-statuses", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert set(data.keys()) >= {"ldap", "third_party"}
    for key in ("ldap", "third_party"):
        item = data[key]
        assert item["state"] in ("disabled", "manual", "scheduled")
        assert "schedule" in item and "schedule_label" in item
        # 非定时态不给下次时间（否则菜单会显示「关了还下次几点」）
        if item["state"] != "scheduled":
            assert item["next_run_at"] is None
