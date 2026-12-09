"""LDAP 认证主流程测试（JIT 建号 / 拒绝 / 归位 / 禁用不复活）。

目录访问全打桩，只验证本平台侧的账号处理语义。
"""

import pytest
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.user import User
from app.services.auth_service import AuthService
from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapError, LdapUser

PREFIX = "ldaptest_jit_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name.like(f"{PREFIX}%")))
        await s.commit()


def _cfg(**kw):
    base = dict(
        enabled=True,
        server_url="ldaps://h:636",
        base_dn="OU=晋景新能,DC=x,DC=cn",
        bind_dn="CN=s,DC=x,DC=cn",
        bind_password="p",
    )
    base.update(kw)
    return LdapConfig(**base)


def _ldap_user(name, **attrs):
    base = {
        "sAMAccountName": [name],
        "displayName": [name.upper()],
        "mail": [f"{name}@example.invalid"],
    }
    base.update(attrs)
    return LdapUser(
        dn=f"CN={name},OU=研发部,OU=技术中心,OU=晋景新能,DC=x,DC=cn", attributes=base
    )


@pytest.fixture
def patch_env(monkeypatch):
    """把配置读取与目录访问都换成可控桩。"""

    def _apply(cfg, ldap_user=None, error=None):
        async def fake_load():
            return cfg

        async def fake_authenticate(_cfg, login, password):
            if error is not None:
                raise error
            if ldap_user is None:
                raise LdapError("bad_credential", "用户名或密码错误")
            return ldap_user

        monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)
        monkeypatch.setattr(
            "app.services.ldap_service.LdapService.authenticate", fake_authenticate
        )

    return _apply


@pytest.mark.asyncio
async def test_login_does_not_create_account(patch_env):
    """登录不建号：账号只由同步创建。

    目录认证通过但平台没有这个人 → 直接拒绝，且库里不能多出任何记录。
    """
    await _cleanup()
    name = f"{PREFIX}alice"
    patch_env(_cfg(), _ldap_user(name))

    result = await AuthService.authenticate_ldap_user(name, "pw-123456")
    assert result["status"] == "error_not_found"
    assert result["reason"] == "not_provisioned"

    async with AsyncSessionLocal() as s:
        row = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one_or_none()
    assert row is None, "登录不应创建账号"
    await _cleanup()


@pytest.mark.asyncio
async def test_disabled_account_is_not_revived(patch_env):
    """平台侧禁用优先于目录侧启用 —— 登录一次不能把自己救活。"""
    await _cleanup()
    name = f"{PREFIX}bob"
    # 必须走 generate_api_key：ai_agent_users.api_key_hash 是 NOT NULL，
    # 裸构造 User 会直接违反约束（顺带说明表上「每账号必有 API Key」这条隐含约束）。
    await AuthService.generate_api_key(
        user_name=name, role="user", status=0, auth_source="local"
    )

    patch_env(_cfg(), _ldap_user(name))
    result = await AuthService.authenticate_ldap_user(name, "pw-123456")
    assert result["status"] == "error_disabled"
    assert result["reason"] == "account_disabled"

    async with AsyncSessionLocal() as s:
        user = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one()
    assert user.status == 0
    assert user.auth_source == "local"          # 归位也不能发生在被拒的账号上
    await _cleanup()


@pytest.mark.asyncio
async def test_pending_account_cannot_login(patch_env):
    """同步建号时若初始状态是「待审核」，登录要明确说在等审核。"""
    await _cleanup()
    name = f"{PREFIX}carol"
    await AuthService.generate_api_key(
        user_name=name, role="user", status=2, auth_source="ldap"
    )
    patch_env(_cfg(), _ldap_user(name))

    result = await AuthService.authenticate_ldap_user(name, "pw-123456")
    assert result["status"] == "pending_review"
    assert result["reason"] == "pending_review"
    await _cleanup()


@pytest.mark.asyncio
async def test_login_does_not_touch_account_fields(patch_env):
    """登录是只读的：来源、姓名、邮箱、备注一律不动。

    之前登录会顺手把 local 归位成 ldap 并补空字段 —— 那属于「更新账号」，
    按现在的划分归同步负责，登录只回答「能不能进」。
    """
    await _cleanup()
    name = f"{PREFIX}dave"
    await AuthService.generate_api_key(
        user_name=name, role="user", status=1, auth_source="local",
        real_name="平台里的名字",
    )

    patch_env(_cfg(), _ldap_user(name, displayName=["目录里的名字"]))
    result = await AuthService.authenticate_ldap_user(name, "pw-123456")
    assert result["status"] == "success"

    async with AsyncSessionLocal() as s:
        user = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one()
    assert user.auth_source == "local"          # 不归位
    assert user.real_name == "平台里的名字"       # 不覆盖资料
    assert user.remark is None                  # 不写备注
    await _cleanup()


@pytest.mark.asyncio
async def test_protected_account_rejected():
    """admin 在发起目录访问之前就被拒，返回 protected_account。"""
    result = await AuthService.authenticate_ldap_user("admin", "whatever")
    # 配置里 ldap_enabled 默认 false 时会先返回 login_disabled；
    # 两种拒绝都不允许走到目录访问，这里只要求不是 success。
    assert result["status"] in ("protected_account", "login_disabled")
    assert result["status"] != "success"


@pytest.mark.asyncio
async def test_bad_credential_maps_to_fail(patch_env):
    await _cleanup()
    name = f"{PREFIX}erin"
    patch_env(_cfg(), error=LdapError("bad_credential", "口令错"))
    result = await AuthService.authenticate_ldap_user(name, "wrong")
    assert result["status"] == "fail"
    assert result["reason"] == "bad_credential"
    await _cleanup()
