"""LDAP 同步接口测试。

权限边界 + 配置校验。真实目录访问由服务层测试覆盖，这里只验 HTTP 契约。
"""

import pytest
from sqlalchemy import select

from app.core.orm import AsyncSessionLocal
from app.models.permission import Role


async def _real_role_ids(limit: int = 2) -> list[int]:
    """从库里取两个真实角色 ID。

    不存在的角色 ID 现在会被 PUT 直接 400 拒绝（防建号时撞外键），
    所以测试不能再用写死的 1/2。
    """
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(select(Role.id).limit(limit))).scalars().all()
    return list(rows)
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_ldap_users_requires_admin(client: AsyncClient, valid_api_key: str):
    resp = await client.get(
        "/api/portal/management/ldap-users", headers={"X-API-Key": valid_api_key}
    )
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_ldap_users_403_when_disabled(
    client: AsyncClient, admin_api_key: str, monkeypatch
):
    """LDAP 关闭时不允许调目录列表 —— 否则前端点了只会拿到 500。

    用 monkeypatch 固定 enabled=False，不依赖开发库里 ldap_enabled 的真实值
    （启用 LDAP 的环境下这个用例不该变成「真的去连目录」）。
    """
    from app.services.ldap_config import LdapConfig

    async def fake_load():
        return LdapConfig(enabled=False)

    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)

    resp = await client.get(
        "/api/portal/management/ldap-users", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_ldap_sync_requires_admin(client: AsyncClient, valid_api_key: str):
    resp = await client.post(
        "/api/portal/management/ldap-sync",
        json={"mode": "create", "user_names": []},
        headers={"X-API-Key": valid_api_key},
    )
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_sync_config_roundtrip(client: AsyncClient, admin_api_key: str):
    resp = await client.get(
        "/api/portal/management/ldap-sync-config", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "schedule" in data and "scope" in data

    # 写回默认值，顺带验证 PUT 通路
    put = await client.put(
        "/api/portal/management/ldap-sync-config",
        json={"schedule": "off", "scope": "both"},
        headers={"X-API-Key": admin_api_key},
    )
    assert put.status_code == 200
    assert put.json()["data"]["schedule"] == "off"


@pytest.mark.asyncio
async def test_sync_config_rejects_invalid_values(client: AsyncClient, admin_api_key: str):
    bad_schedule = await client.put(
        "/api/portal/management/ldap-sync-config",
        json={"schedule": "every-5-minutes", "scope": "both"},
        headers={"X-API-Key": admin_api_key},
    )
    assert bad_schedule.status_code == 400

    bad_scope = await client.put(
        "/api/portal/management/ldap-sync-config",
        json={"schedule": "off", "scope": "everything"},
        headers={"X-API-Key": admin_api_key},
    )
    assert bad_scope.status_code == 400


@pytest.mark.asyncio
async def test_retag_legacy_403_when_disabled(
    client: AsyncClient, admin_api_key: str, monkeypatch
):
    """LDAP 关闭时归位接口直接 403（没有可读目录，不能静默成功）。"""
    from app.services.ldap_config import LdapConfig

    async def fake_load():
        return LdapConfig(enabled=False)

    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)

    resp = await client.post(
        "/api/portal/management/ldap-sync/retag-legacy",
        json={},
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_manual_sync_rejects_empty_selection(client: AsyncClient, admin_api_key: str):
    """空名单必须 400。

    否则 `user_names or None` 会被 sync 解释成「该侧全量」——
    管理员点一下「同步」但没勾任何人，等于把目录里所有人建进平台。
    """
    resp = await client.post(
        "/api/portal/management/ldap-sync",
        json={"mode": "create", "user_names": []},
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 400
    assert "勾选" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_save_sync_config_persists_policy_fields(
    client: AsyncClient, admin_api_key: str
):
    """同步抽屉保存的六项都要落库 —— 包括同步开关与建号策略。"""
    from sqlalchemy import text

    from app.core.orm import AsyncSessionLocal

    REAL_ROLE_IDS = await _real_role_ids()
    if len(REAL_ROLE_IDS) < 2:
        pytest.skip("库里没有足够的业务角色可供测试")

    resp = await client.put(
        "/api/portal/management/ldap-sync-config",
        json={
            "enabled": True,
            "schedule": "weekly",
            "scope": "create_only",
            "initial_status": "pending",
            # 用真实存在的角色 ID：不存在的 ID 现在会被 400 拒绝（防建号时撞外键）
            "default_business_roles": REAL_ROLE_IDS,
            "attr_map": {"user_name": "sAMAccountName", "email": "mail"},
        },
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["initial_status"] == "pending"
    assert data["default_business_roles"] == REAL_ROLE_IDS

    async with AsyncSessionLocal() as s:
        rows = dict(
            (
                await s.execute(
                    text(
                        "SELECT `key`, value FROM system_configs WHERE `key` IN "
                        "('ldap_sync_enabled','ldap_sync_schedule','ldap_initial_status','ldap_default_business_roles')"
                    )
                )
            ).fetchall()
        )
    assert rows["ldap_sync_enabled"] == "true"
    assert rows["ldap_sync_schedule"] == "weekly"
    assert rows["ldap_initial_status"] == "pending"
    import json as _json

    assert _json.loads(rows["ldap_default_business_roles"]) == REAL_ROLE_IDS

    # 复位，避免影响其它用例
    await client.put(
        "/api/portal/management/ldap-sync-config",
        json={"enabled": True, "schedule": "off", "scope": "both",
              "initial_status": "enabled", "default_business_roles": []},
        headers={"X-API-Key": admin_api_key},
    )


@pytest.mark.asyncio
async def test_save_sync_config_rejects_bad_initial_status(
    client: AsyncClient, admin_api_key: str
):
    """初始状态写错会让待审核形同虚设（非 pending 一律按启用建号）。"""
    resp = await client.put(
        "/api/portal/management/ldap-sync-config",
        json={"enabled": True, "schedule": "off", "scope": "both",
              "initial_status": "pendingx", "default_business_roles": []},
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_ldap_users_reports_unmappable_count(client: AsyncClient, admin_api_key: str):
    """预览要把「检索到但映射不出登录名」的对象数报出来。

    否则会出现「参数页说 16 个对象、预览说 0 人」的打架，而管理员看不出
    是字段映射的 user_name 指向了本目录不存在的属性。
    """
    resp = await client.get(
        "/api/portal/management/ldap-users", headers={"X-API-Key": admin_api_key}
    )
    # 目录不可达时是 503，可达时结构里必须有这三个字段
    if resp.status_code == 200:
        data = resp.json()["data"]
        for key in ("unmappable", "scanned", "search_attr"):
            assert key in data, f"缺少 {key}"
        assert data["scanned"] >= data["total"]


def _patch_directory(monkeypatch, *, truncated: bool):
    from app.services.ldap_config import LdapConfig
    from app.services.ldap_service import LdapUser

    async def fake_load():
        return LdapConfig(
            enabled=True,
            server_url="ldaps://h:636",
            base_dn="DC=x,DC=cn",
            bind_dn="CN=s,DC=x,DC=cn",
            bind_password="p",
        )

    async def fake_list(_cfg, limit=5000):
        users = [
            LdapUser(
                dn=f"CN=api{i},DC=x,DC=cn",
                attributes={"sAMAccountName": [f"ldaptest_api_bulk_{i}"]},
            )
            for i in range(3)
        ]
        return users, truncated

    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)
    monkeypatch.setattr("app.services.ldap_service.LdapService.list_users", fake_list)


@pytest.mark.asyncio
async def test_ldap_users_reports_directory_truncation(
    client: AsyncClient, admin_api_key: str, monkeypatch
):
    """目录预览要达到单次拉取上限时必须显式回报 truncated。

    否则目录超过 5000 人时预览只显示前 5000 人，管理员看不出列表被截断，
    还会以为「目录里就这么多人」。
    """
    _patch_directory(monkeypatch, truncated=True)

    resp = await client.get(
        "/api/portal/management/ldap-users", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["truncated"] is True
    assert data["directory_limit"] == 5000


@pytest.mark.asyncio
async def test_ldap_users_not_truncated_when_directory_complete(
    client: AsyncClient, admin_api_key: str, monkeypatch
):
    """目录返回完整（无下一页）时不能误报 truncated。"""
    _patch_directory(monkeypatch, truncated=False)

    resp = await client.get(
        "/api/portal/management/ldap-users", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["truncated"] is False


@pytest.mark.asyncio
async def test_manual_sync_records_operator(client: AsyncClient, admin_api_key: str):
    """手动同步要能真的跑起来，并把操作人写进日志。

    这里曾经 NameError：操作人取自 `admin`，但真正的同步体在独立函数
    `_run_ldap_sync(body)` 里，那里不在依赖注入链上、没有 `admin`。
    表现为界面上弹「name 'admin' is not defined」，手动同步完全不可用。
    接口测试必须**真的调一次**才会发现，只校验参数是抓不到的。
    """
    from sqlalchemy import text

    from app.core.orm import AsyncSessionLocal

    resp = await client.post(
        "/api/portal/management/ldap-sync",
        json={"mode": "create", "user_names": ["no_such_user_for_operator_test"]},
        headers={"X-API-Key": admin_api_key},
    )
    # 目录不可达 → 503；可达到 → 200。都说明代码跑到了业务分支，
    # 而不是在参数拼装阶段就抛 NameError（那会是 500）。
    assert resp.status_code in (200, 503), resp.text
    assert resp.status_code != 500

    async with AsyncSessionLocal() as s:
        row = (
            await s.execute(
                text(
                    "SELECT operator FROM ai_agent_sync_logs "
                    "WHERE source='ldap' ORDER BY id DESC LIMIT 1"
                )
            )
        ).first()
        await s.execute(text("DELETE FROM ai_agent_sync_logs WHERE source='ldap'"))
        await s.commit()
    if resp.status_code == 200 and row is not None:
        # 记的是当前登录管理员，不是空串、更不是 "admin" 占位
        assert row[0] and row[0] != "system"
