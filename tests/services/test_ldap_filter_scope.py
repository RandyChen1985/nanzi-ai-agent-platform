"""范围过滤器与登录过滤器必须同源。

`ldap_user_filter` 决定「在根 DN 底下按什么条件找人」。它同时作用于：
  - 登录（`_build_user_filter`：范围 + 定位某个人）
  - 预览 / 计数 / 同步 / 属性探测（`_scope_filter`：只要范围）

历史上预览用的是硬编码 `(&(objectClass=user)(objectCategory=person))`，
完全无视配置 —— 管理员把过滤器改窄成「只要研发部」，预览仍显示全部 237 人，
而实际只有研发部能登录。预览是管理员验证过滤器的唯一手段，对不上等于没有。
"""

import pytest

from app.services.ldap_config import LdapConfig
from app.services.ldap_service import (
    DEFAULT_USER_SCOPE,
    _build_user_filter,
    _scope_filter,
)


def _cfg(user_filter: str) -> LdapConfig:
    cfg = LdapConfig(enabled=True)
    cfg.user_filter = user_filter
    return cfg


@pytest.mark.parametrize(
    "pattern,expected",
    [
        # 空 → 默认范围
        ("", DEFAULT_USER_SCOPE),
        # 只有定位条件 → 剥掉后为空，回退默认
        ("(sAMAccountName={login})", DEFAULT_USER_SCOPE),
        # 常见写法：剥掉 login 子句
        ("(&(objectClass=user)(sAMAccountName={login}))", "(&(objectClass=user))"),
        (
            "(&(objectClass=user)(objectCategory=person)(sAMAccountName={login}))",
            "(&(objectClass=user)(objectCategory=person))",
        ),
        # 带排除停用位：只剥最后一个子句，嵌套的 NOT 要保住
        (
            "(&(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2))(sAMAccountName={login}))",
            "(&(objectClass=user)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))",
        ),
        # 不含占位符 → 原样使用
        ("(&(objectClass=user)(objectCategory=person))", "(&(objectClass=user)(objectCategory=person))"),
        ("(&(objectClass=inetOrgPerson)(uid={login}))", "(&(objectClass=inetOrgPerson))"),
    ],
)
def test_scope_filter_strips_only_login_clause(pattern, expected):
    assert _scope_filter(_cfg(pattern)) == expected


def test_scope_filter_keeps_extra_conditions():
    """改窄的部门条件必须保留在范围里 —— 否则预览会显示范围外的人。"""
    scope = _scope_filter(_cfg("(&(objectClass=user)(department=研发部)(sAMAccountName={login}))"))
    assert "department=研发部" in scope
    assert "{login}" not in scope


def test_login_filter_still_contains_escaped_login():
    login_filter = _build_user_filter(_cfg("(&(objectClass=user)(sAMAccountName={login}))"), "chen*")
    assert "sAMAccountName=chen\\2a" in login_filter  # * 被转义
    assert "{login}" not in login_filter


def test_login_filter_appends_when_no_placeholder():
    """没写占位符时自动补一条，且不会拼出 (&(&(x))(y)) 这种双重嵌套。"""
    login_filter = _build_user_filter(_cfg("(&(objectClass=user))"), "chenx")
    assert login_filter == "(&(objectClass=user)(sAMAccountName=chenx))"


def test_login_filter_keeps_or_group_intact():
    """OR 组不能被展开成一堆 AND 子句。"""
    login_filter = _build_user_filter(
        _cfg("(|(objectClass=user)(objectClass=inetOrgPerson))"), "chenx"
    )
    assert login_filter.startswith("(&(|(objectClass=user)(objectClass=inetOrgPerson))")
