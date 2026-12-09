"""账号来源与密码通道的关系。

同一个账号可以有两条登录通道，互不干扰：
  - 本地账号 Tab → 校验平台的 password_hash
  - LDAP Tab → 去目录校验域密码
`auth_source` 只记录「账号从哪来」，**不限制**任何登录方式。

（早期设计曾要求「目录账号禁止本地密码登录」，2026-12-08 按业务口径改为并存：
 目录停用不再自动封死本地通道，需要无效账号时由同步或管理员一并禁用。）
"""

import pytest
from sqlalchemy import delete

from app.core.orm import AsyncSessionLocal
from app.models.user import User
from app.services.auth_service import AuthService

PREFIX = "ldaptest_guard_"


async def _mk(name, *, auth_source, password, role="user", status=1):
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name == name))
        await s.commit()
    # 走 generate_api_key 以满足 api_key_hash 非空约束
    await AuthService.generate_api_key(
        user_name=name, role=role, status=status, auth_source=auth_source,
        password=password,
    )


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name.like(f"{PREFIX}%")))
        await s.commit()


@pytest.mark.asyncio
async def test_ldap_account_can_still_use_local_password():
    """目录来源的账号，只要设了本地密码，就能走本地账号 Tab 登录。"""
    name = f"{PREFIX}ldapuser"
    await _mk(name, auth_source="ldap", password="pw-123456")

    result = await AuthService.verify_user_password(name, "pw-123456")
    assert result["status"] == "success"
    await _cleanup()


@pytest.mark.asyncio
async def test_local_account_still_works():
    name = f"{PREFIX}localuser"
    await _mk(name, auth_source="local", password="pw-123456")

    result = await AuthService.verify_user_password(name, "pw-123456")
    assert result["status"] == "success"
    await _cleanup()


@pytest.mark.asyncio
async def test_ldap_account_without_local_password_gets_hint():
    """纯 LDAP 账号（本地只存账号、无密码）走本地 Tab 时，提示去设密码。"""
    name = f"{PREFIX}nopwd"
    await _mk(name, auth_source="ldap", password=None)

    result = await AuthService.verify_user_password(name, "anything")
    assert result["status"] == "error_no_password"
    await _cleanup()


@pytest.mark.asyncio
async def test_disabled_account_rejected_before_password_check():
    name = f"{PREFIX}disabled"
    await _mk(name, auth_source="ldap", password="pw-123456", status=0)

    result = await AuthService.verify_user_password(name, "pw-123456")
    assert result["status"] == "fail"
    assert result["message"] == "账户已被禁用"
    await _cleanup()


def test_protected_accounts_come_from_config_object():
    """保护账号的判定入口是 LdapConfig.is_protected（内置 admin，不可配置）。

    `auth_service._is_protected_user` 是历史遗留的死函数，已删除 ——
    生产逻辑一直走这边。
    """
    from app.services.ldap_config import LdapConfig

    cfg = LdapConfig(enabled=True)
    assert cfg.is_protected("admin") is True
    assert cfg.is_protected("ADMIN") is True
    assert cfg.is_protected("root") is False
