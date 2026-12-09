"""LDAP 整数型配置的值校验。

界面已经换成步进控件，但 `PATCH /api/config` 能被直接调用，而且管理员在输入框里
仍然可能手打「180kk」。这两个键的读取侧都是**静默回退**：

  - `ldap_timeout` → `ldap_config._as_int(raw, 10, 1, 60)`
  - `login_log_retention_days` → `LoginLogService.purge_expired` 夹到 1-3650

不拦住的话，库里会落一个永远不该出现的值，管理员看到「保存成功」、
实际按默认值在跑。
"""

import pytest

from app.services.config_service import validate_config_update


@pytest.mark.parametrize("value", ["1", "10", "60", " 30 "])
def test_ldap_timeout_accepts_in_range(value):
    validate_config_update("ldap_timeout", value)


@pytest.mark.parametrize("value", ["0", "61", "120", "-5"])
def test_ldap_timeout_rejects_out_of_range(value):
    with pytest.raises(ValueError):
        validate_config_update("ldap_timeout", value)


@pytest.mark.parametrize("value", ["abc", "10s", "180kk", "", " ", "1.5"])
def test_ldap_timeout_rejects_non_integer(value):
    with pytest.raises(ValueError):
        validate_config_update("ldap_timeout", value)


@pytest.mark.parametrize("value", ["30", "180", "3650", " 90 "])
def test_retention_days_accepts_in_range(value):
    validate_config_update("login_log_retention_days", value)


@pytest.mark.parametrize("value", ["0", "29", "3651"])
def test_retention_days_rejects_out_of_range(value):
    with pytest.raises(ValueError):
        validate_config_update("login_log_retention_days", value)


@pytest.mark.parametrize("value", ["180kk", "180 天", "abc", ""])
def test_retention_days_rejects_non_integer(value):
    """用户实际打出来的就是「180kk」—— 这类值必须当场拒绝，不能落库。"""
    with pytest.raises(ValueError):
        validate_config_update("login_log_retention_days", value)


# --------------------------------------------------------------------------- #
# 枚举与 JSON 结构
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("key,values", [
    ("ldap_initial_status", ["enabled", "pending"]),
    ("ldap_sync_schedule", ["off", "hourly", "daily", "weekly"]),
    ("ldap_sync_scope", ["both", "create_only", "refresh_only"]),
])
def test_enum_keys_accept_allowed(key, values):
    for value in values:
        validate_config_update(key, value)


@pytest.mark.parametrize("key,value", [
    ("ldap_initial_status", "pac"),
    ("ldap_sync_schedule", "every-5-minutes"),
    ("ldap_sync_scope", "everything"),
])
def test_enum_keys_reject_unknown(key, value):
    with pytest.raises(ValueError):
        validate_config_update(key, value)


def test_attr_map_requires_valid_json_with_user_name():
    """坏 JSON 会被 _parse_attr_map 静默回落成默认映射：界面说保存成功，
    实际整份映射被重置，全量同步后姓名邮箱全错。"""
    validate_config_update("ldap_attr_map", '{"user_name":"sAMAccountName"}')
    with pytest.raises(ValueError):
        validate_config_update("ldap_attr_map", "not-json")
    with pytest.raises(ValueError):
        validate_config_update("ldap_attr_map", '{"real_name":"displayName"}')  # 缺 user_name
    with pytest.raises(ValueError):
        validate_config_update("ldap_attr_map", "[]")


def test_business_roles_must_be_int_array():
    validate_config_update("ldap_default_business_roles", "[1,2,3]")
    validate_config_update("ldap_default_business_roles", "[]")
    with pytest.raises(ValueError):
        validate_config_update("ldap_default_business_roles", '{"a":1}')
    with pytest.raises(ValueError):
        validate_config_update("ldap_default_business_roles", '["role"]')


# --------------------------------------------------------------------------- #
# 用户过滤器
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("value", [
    "(&(objectClass=user)(sAMAccountName={login}))",
    "(&(objectClass=user)(objectCategory=person)(sAMAccountName={login}))",
    "(|(objectClass=user)(objectClass=inetOrgPerson))",
])
def test_user_filter_accepts_balanced(value):
    validate_config_update("ldap_user_filter", value)


@pytest.mark.parametrize("value", [
    "(&(objectClass=user)",           # 少右括号
    "(objectClass=user))",            # 多右括号
    "objectClass=user",               # 不以 ( 开头
    "",                               # 空
    "   ",                            # 全空白
])
def test_user_filter_rejects_malformed(value):
    """过滤器写错时登录只会报「服务暂时不可用」，管理员看到的是「全员登不进」——
    在写入这一步拦住，比事后查便宜得多。"""
    with pytest.raises(ValueError):
        validate_config_update("ldap_user_filter", value)
