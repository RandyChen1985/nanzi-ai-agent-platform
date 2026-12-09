"""字段映射与 OU 解析测试。

映射是「配置对不对」最直观的验证点：选错属性不会报错，只会一直取到空值，
所以这里把取值、大小写归一、OU 解析、备注截断都钉死。
"""

from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapUser, map_user_fields, parse_ou_path


def _cfg(**kw):
    base = dict(
        enabled=True,
        server_url="ldaps://h:636",
        base_dn="OU=晋景新能,DC=evsgreenwise,DC=cn",
        bind_dn="CN=s,DC=x,DC=cn",
        bind_password="p",
    )
    base.update(kw)
    return LdapConfig(**base)


def test_map_core_fields_and_extra():
    cfg = _cfg()
    user = LdapUser(
        dn="CN=王敏,OU=研发部,OU=技术中心,OU=晋景新能,DC=evsgreenwise,DC=cn",
        attributes={
            "sAMAccountName": ["WangMin"],          # 大小写混合，必须归一为小写
            "displayName": ["王敏"],
            "mail": ["wangmin@evsgreenwise.cn"],
            "telephoneNumber": ["13800138000"],
            "title": ["高级研发工程师"],
            "department": ["研发部"],
            "employeeID": ["J001284"],
        },
    )
    data = map_user_fields(cfg, user)
    assert data["user_name"] == "wangmin"
    assert data["real_name"] == "王敏"
    assert data["email"] == "wangmin@evsgreenwise.cn"
    assert data["extra_data"]["mobile"] == "13800138000"
    assert data["extra_data"]["employee_id"] == "J001284"
    assert data["extra_data"]["title"] == "高级研发工程师"


def test_ou_path_parsed_in_reverse_and_root_removed():
    assert (
        parse_ou_path(
            "CN=王敏,OU=研发部,OU=技术中心,OU=晋景新能,DC=evsgreenwise,DC=cn",
            base_dn="OU=晋景新能,DC=evsgreenwise,DC=cn",
        )
        == "技术中心 / 研发部"
    )


def test_remark_uses_ldap_sync_prefix():
    cfg = _cfg()
    user = LdapUser(
        dn="CN=王敏,OU=研发部,OU=技术中心,OU=晋景新能,DC=evsgreenwise,DC=cn",
        attributes={"sAMAccountName": ["wangmin"]},
    )
    assert map_user_fields(cfg, user)["remark"] == "LDAP Sync: 技术中心 / 研发部"


def test_remark_truncated_to_255():
    cfg = _cfg()
    long_dn = "CN=x," + ",".join(f"OU=部门{i}" for i in range(60)) + ",DC=x"
    user = LdapUser(dn=long_dn, attributes={"sAMAccountName": ["x"]})
    assert len(map_user_fields(cfg, user)["remark"]) <= 255


def test_missing_attributes_fall_back_to_user_name():
    """目录没配显示名时，姓名回落成登录名，不能留空。"""
    cfg = _cfg()
    user = LdapUser(dn="CN=x,DC=x", attributes={"sAMAccountName": ["fallback"]})
    data = map_user_fields(cfg, user)
    assert data["real_name"] == "fallback"
    assert data["email"] is None
    assert data["extra_data"] == {}


def test_custom_remark_attribute_is_honored():
    """remark 改成 department 时，不再解析 DN。"""
    cfg = _cfg(
        attr_map={
            "user_name": "sAMAccountName",
            "real_name": "displayName",
            "remark": "department",
            "email": "mail",
            "extra_data": {},
        }
    )
    user = LdapUser(
        dn="CN=x,OU=A,OU=B,DC=x",
        attributes={"sAMAccountName": ["x"], "department": ["研发部"]},
    )
    assert map_user_fields(cfg, user)["remark"] == "LDAP Sync: 研发部"


def test_search_attrs_include_mapped_attributes():
    """检索要请求「映射里实际引用的属性」，否则配了也取不到值。

    现象：下拉里能选到 extensionAttribute1，探测也回显样例值，
    但检索只请求固定 12 个属性 → 取回来永远空 → 映射到 user_name 时登录恒失败。
    """
    from app.services.ldap_config import LdapConfig
    from app.services.ldap_service import _search_attrs

    cfg = LdapConfig(enabled=True)
    cfg.attr_map = {
        "user_name": "sAMAccountName",
        "real_name": "displayName",
        "email": "mail",
        "extra_data": {"custom": "extensionAttribute1", "office": "physicalDeliveryOfficeName"},
    }
    attrs = _search_attrs(cfg)
    assert "extensionAttribute1" in attrs
    assert "physicalDeliveryOfficeName" in attrs
    # 固定清单仍在（userAccountControl 用于停用判定）
    assert "userAccountControl" in attrs
    assert "sAMAccountName" in attrs


def test_search_attrs_no_duplicates():
    from app.services.ldap_config import LdapConfig
    from app.services.ldap_service import _search_attrs

    cfg = LdapConfig(enabled=True)
    cfg.attr_map = {"user_name": "sAMAccountName", "real_name": "sAMAccountName"}
    attrs = _search_attrs(cfg)
    assert len(attrs) == len(set(attrs))


def test_attr_map_blank_means_no_mapping():
    """显式写空串 = 不映射，不能回落到默认属性。

    界面上把「备注」选成「— 不映射 —」后，若解析层仍回落 distinguishedName，
    同步会一直覆盖成「LDAP Sync: 技术中心/研发部」，管理员以为关掉了。
    """
    from app.services.ldap_config import LdapConfig, _parse_attr_map
    from app.services.ldap_service import LdapUser, map_user_fields

    cfg = LdapConfig(enabled=True)
    cfg.base_dn = "OU=晋景新能,DC=x,DC=cn"
    user = LdapUser(
        dn="CN=陈,OU=研发部,OU=晋景新能,DC=x,DC=cn",
        attributes={"sAMAccountName": ["chenx"], "displayName": ["陈"], "mail": ["c@x.cn"]},
    )

    # ① 键缺失 → 用默认属性
    cfg.attr_map = _parse_attr_map('{"user_name":"sAMAccountName"}')
    assert map_user_fields(cfg, user)["remark"].startswith("LDAP Sync:")

    # ② 键存在但空串 → 不映射
    cfg.attr_map = _parse_attr_map('{"user_name":"sAMAccountName","remark":"","email":""}')
    mapped = map_user_fields(cfg, user)
    assert mapped["remark"] == ""
    assert not mapped["email"]

    # ③ 显式映射到别的属性
    cfg.attr_map = _parse_attr_map('{"user_name":"sAMAccountName","remark":"displayName"}')
    assert map_user_fields(cfg, user)["remark"] == "LDAP Sync: 陈"
