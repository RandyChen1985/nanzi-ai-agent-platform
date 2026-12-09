"""LDAP 配置解析测试。

重点覆盖三类容易出错的地方：
  1. 缺键/坏值时的回落（不能让一条脏配置把登录整条堵死）
  2. 保护账号集合必须永远包含 admin（配置被清空也不能失守）
  3. 服务地址解析（ldap:// 与 ldaps:// 的默认端口不同）
"""

import pytest

from app.services.ldap_config import LdapConfig, load_ldap_config


@pytest.mark.asyncio
async def test_load_ldap_config_defaults_when_missing(monkeypatch):
    """库里的键全部读不到时，所有字段回落到默认值。

    用桩把 ConfigService 固定成「读不到」—— 不能依赖开发库里 ldap_* 的真实值，
    否则一旦有人启用 LDAP，这个用例就会变成断言「默认 True」而失败。
    """

    async def fake_many(defaults):
        return {k: None for k in defaults}

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get_many", staticmethod(fake_many)
    )

    cfg = await load_ldap_config()
    assert isinstance(cfg, LdapConfig)
    assert cfg.enabled is False
    assert cfg.timeout == 10
    # 登录不再建号，provision_mode / refresh_profile_on_login 两个键已删除
    assert not hasattr(cfg, "provision_mode")
    assert cfg.initial_status == "enabled"
    assert cfg.attr_map["user_name"] == "sAMAccountName"
    assert cfg.protected_users_set() >= {"admin"}


def test_ldap_config_missing_required_fields():
    """必填未配齐时 missing_required 列出字段名，用于前端藏 Tab。"""
    cfg = LdapConfig(enabled=True, server_url="", base_dn="", bind_dn="", bind_password="")
    assert set(cfg.missing_required()) == {
        "ldap_server_url", "ldap_base_dn", "ldap_bind_dn", "ldap_bind_password"
    }


def test_ldap_config_parse_server_ssl_and_plain():
    assert LdapConfig(server_url="ldaps://10.20.30.11:636").parse_server() == ("10.20.30.11", 636, True)
    assert LdapConfig(server_url="ldap://10.20.30.11").parse_server() == ("10.20.30.11", 389, False)
    # 不写协议时按 ldaps 处理（现场配置习惯）
    assert LdapConfig(server_url="10.20.30.11").parse_server() == ("10.20.30.11", 636, True)


def test_ldap_config_parse_server_invalid():
    with pytest.raises(ValueError):
        LdapConfig(server_url="").parse_server()
    with pytest.raises(ValueError):
        LdapConfig(server_url="http://10.20.30.11:636").parse_server()


def test_protected_users_is_admin_only():
    """保护账号只剩内置 admin —— 配置项已删除，不再支持追加。

    少一个能被误清空/误填的开关，就少一条失守路径。
    """
    cfg = LdapConfig(enabled=True)
    assert cfg.protected_users_set() == frozenset({"admin"})
    assert cfg.is_protected("admin") is True
    assert cfg.is_protected("ADMIN") is True     # 大小写归一
    assert cfg.is_protected("root") is False     # 追加能力已移除
    assert cfg.is_protected("someone") is False


@pytest.mark.asyncio
async def test_sync_enabled_is_read_from_config(monkeypatch):
    """`ldap_sync_enabled` 必须真的被读进来。

    曾经漏了两处：`_CONFIG_KEYS` 没列这个键、`LdapConfig(...)` 构造时没传值 ——
    于是 `cfg.sync_enabled` 恒等于 dataclass 默认 True，
    「关闭同步开关就移除定时任务」看起来做了，实际完全没生效。
    """
    from app.services.config_service import ConfigService

    async def fake_many(defaults):
        return {k: ("false" if k == "ldap_sync_enabled" else None) for k in defaults}

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get_many", staticmethod(fake_many)
    )
    cfg = await load_ldap_config()
    assert cfg.sync_enabled is False


@pytest.mark.asyncio
async def test_sync_enabled_defaults_false(monkeypatch):
    """键缺失时按「关闭」处理 —— 与迁移默认值一致，新装环境不发请求。"""

    async def fake_many(defaults):
        return {k: None for k in defaults}

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get_many", staticmethod(fake_many)
    )
    cfg = await load_ldap_config()
    assert cfg.sync_enabled is False


@pytest.mark.asyncio
async def test_new_environment_has_all_switches_off(monkeypatch):
    """新装环境三个开关默认全关，不会对目录发任何请求。"""

    async def fake_many(defaults):
        return {k: None for k in defaults}

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get_many", staticmethod(fake_many)
    )
    cfg = await load_ldap_config()
    assert cfg.enabled is False
    assert cfg.sync_enabled is False
    assert cfg.sync_schedule == "off"


@pytest.mark.asyncio
async def test_server_url_assembled_from_protocol_and_address(monkeypatch):
    """协议与地址分开存，读取时拼成完整 URL。

    部分现场的公网入口会拦截请求体里形如 `ldaps://…` 的字面量（LDAP 注入类规则），
    管理员在界面上根本保存不了连接地址。拆开后请求体不含该串，
    而 cfg.server_url 仍是完整 URL，其余代码无需感知。
    """

    stored = {"ldap_server_url": "ad.example.com:636", "ldap_server_protocol": "ldaps"}

    async def fake_many(defaults):
        return {k: stored.get(k) for k in defaults}

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get_many", staticmethod(fake_many)
    )
    cfg = await load_ldap_config()
    assert cfg.server_url == "ldaps://ad.example.com:636"
    host, port, use_ssl = cfg.parse_server()
    assert (host, port, use_ssl) == ("ad.example.com", 636, True)


@pytest.mark.asyncio
async def test_server_url_keeps_legacy_full_url(monkeypatch):
    """历史数据是完整 URL（老版本写的或运维直接改库）→ 原样使用。"""

    async def fake_many(defaults):
        return {k: {"ldap_server_url": "ldap://old.corp:389"}.get(k) for k in defaults}

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get_many", staticmethod(fake_many)
    )
    cfg = await load_ldap_config()
    assert cfg.server_url == "ldap://old.corp:389"
    assert cfg.parse_server() == ("old.corp", 389, False)
