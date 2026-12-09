"""登录页 LDAP Tab 契约。

LDAP 是本次接入的主推入口：Tab 必须排第一、必须受「开关 + 配置齐全」双重约束，
并且提交要打到目录登录接口而不是本地登录接口 —— 这几条错一条都会让线上表现与设计不符。
"""

from pathlib import Path

import pytest

LOGIN_VUE = Path("frontend/src/views/Login.vue")


def _src() -> str:
    return LOGIN_VUE.read_text(encoding="utf-8")


def test_ldap_tab_registered_first():
    src = _src()
    assert "{ id: 'ldap', name: 'LDAP 登录' }" in src
    # LDAP 必须排在 sso 之前：它是本次接入的主推方式
    assert src.index("{ id: 'ldap'") < src.index("{ id: 'sso'")


def test_ldap_tab_gated_by_availability():
    src = _src()
    assert "ldapLoginAvailable" in src
    assert "ldap_login_available" in src
    # 过滤条件必须基于 availability，而不是只看 enabled
    assert "(t.id !== 'ldap' || ldapLoginAvailable.value)" in src


def test_ldap_submit_hits_ldap_endpoint():
    src = _src()
    assert "/api/portal/auth/ldap/login" in src


def test_ldap_form_reuses_shared_inputs():
    """LDAP 复用同一套账号/密码输入，避免三套表单漂移。"""
    src = _src()
    assert "|| activeTab === 'ldap'" in src


def test_ldap_hint_is_single_line():
    """LDAP Tab 只保留一行「用 AD 账号密码，由企业目录直接校验」。

    底部已有「还没有账号？申请账号」入口，再写一段「请联系管理员去同步开通」
    既重复又占两行。也确认不会退回旧的「认证通过后会自动为你开通」。
    """
    src = _src()
    assert "用 AD 的账号密码" in src
    assert "还没有平台账号" not in src
    assert "认证通过后会自动为你开通" not in src
