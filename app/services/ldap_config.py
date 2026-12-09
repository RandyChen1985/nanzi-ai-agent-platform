"""LDAP 配置的读取与解析。

所有 ldap_* 配置都是 category='login' 的单值键（只支持单套目录）。
这里集中做「DB 字符串 → 结构化对象」的转换，避免各调用点各自解析出不同语义。

为什么不把解析散落在各调用点：`ldap_attr_map` 是 JSON、`ldap_default_business_roles`
是 JSON 数组、`ldap_timeout` 要夹到区间内、`ldap_tls_verify` 有 on/true/1 多种写法。
解析规则只写一遍，测试只覆盖一处。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from app.services.config_service import ConfigService

logger = logging.getLogger(__name__)

#: 内置硬保护的账号。不随配置变化 —— 配置被误清空也不能失守。
#:
#: 为什么必须硬编码：AD 里只要有人叫 admin，他拿域密码登录时就会命中平台的
#: 内置超管账号（同名 + status=1 → 直接放行），等于凭空拿到最高权限。
BUILTIN_PROTECTED_USERS = frozenset({"admin"})

#: 平台用户表里可映射的核心字段（与「同步第三方用户」的 field_map 同构）
CORE_FIELDS = ("user_name", "real_name", "remark", "email")

DEFAULT_ATTR_MAP: Dict[str, Any] = {
    "user_name": "sAMAccountName",
    "real_name": "displayName",
    "remark": "distinguishedName",
    "email": "mail",
    "extra_data": {
        "mobile": "telephoneNumber",
        "title": "title",
        "department": "department",
        "employee_id": "employeeID",
    },
}

#: 默认过滤器必须带 objectCategory=person。
#:
#: AD 里「计算机账户」的 objectClass 也含 user，只写 (objectClass=user) 会把机器账户
#: 一并当成用户同步进来。这个默认值同时决定了「预览/同步的范围」——
#: 剥掉 {login} 子句后正好剩下 (&(objectClass=user)(objectCategory=person))。
DEFAULT_USER_FILTER = "(&(objectClass=user)(objectCategory=person)(sAMAccountName={login}))"


def _as_bool(raw: Optional[str], default: bool) -> bool:
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in ("true", "1", "yes", "on")


def _as_int(raw: Optional[str], default: int, lo: int, hi: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


@dataclass
class LdapConfig:
    enabled: bool = False
    server_url: str = ""
    base_dn: str = ""
    bind_dn: str = ""
    bind_password: str = ""
    tls_verify: bool = False
    timeout: int = 10
    user_filter: str = DEFAULT_USER_FILTER
    attr_map: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_ATTR_MAP))
    #: 同步建号的初始状态（enabled / pending）
    initial_status: str = "enabled"
    default_business_roles: List[int] = field(default_factory=list)
    #: 只允许目录中「启用」的账号登录。
    #: 这是**固定行为**，不再提供开关 —— 让 AD 里停用的人还能登进来不合理。
    only_enabled_accounts: bool = True
    sync_schedule: str = "off"
    sync_scope: str = "both"
    #: 同步总开关。与 enabled（登录开关）分开：关同步但保留登录是常见运维动作。
    #: 实际是否跑定时任务 = enabled and sync_enabled。
    #: 默认关闭：与 ldap_enabled / schedule 保持一致 —— 新装环境三个开关全关，
    #: 不会对目录发任何请求。要跑同步必须由管理员显式打开。
    sync_enabled: bool = False

    # ---------------- 派生 ----------------

    def parse_server(self) -> Tuple[str, int, bool]:
        """返回 (host, port, use_ssl)。地址非法时抛 ValueError。"""
        raw = (self.server_url or "").strip()
        if not raw:
            raise ValueError("ldap_server_url 未配置")
        parsed = urlparse(raw if "//" in raw else f"//{raw}")
        scheme = (parsed.scheme or "ldaps").lower()
        if scheme not in ("ldap", "ldaps"):
            raise ValueError(f"ldap_server_url 协议不支持: {scheme!r}")
        host = parsed.hostname
        if not host:
            raise ValueError(f"ldap_server_url 解析不出主机: {raw!r}")
        use_ssl = scheme == "ldaps"
        port = parsed.port or (636 if use_ssl else 389)
        return host, int(port), use_ssl

    def missing_required(self) -> List[str]:
        """缺失的必填项键名。前端据此决定是否渲染登录 Tab。"""
        missing: List[str] = []
        if not (self.server_url or "").strip():
            missing.append("ldap_server_url")
        if not (self.base_dn or "").strip():
            missing.append("ldap_base_dn")
        if not (self.bind_dn or "").strip():
            missing.append("ldap_bind_dn")
        if not (self.bind_password or "").strip():
            missing.append("ldap_bind_password")
        return missing

    def protected_users_set(self) -> frozenset:
        """保护账号集合 —— 只剩代码内置的 admin，不再读配置。

        配置追加早已移除：多一个能被误清空/误填的开关，就多一条失守路径。
        """
        return BUILTIN_PROTECTED_USERS

    def is_protected(self, user_name: str) -> bool:
        return (user_name or "").strip().lower() in self.protected_users_set()

    def mapped_attrs(self) -> List[str]:
        """attr_map 里实际引用到的目录属性名（核心字段 + extra_data）。

        检索请求必须把它们一并带上：下拉里能选到、但检索不请求的属性，
        取回来永远是空值且不报错 —— 映射到 user_name 会让登录恒失败，
        映射到 real_name 会静默回落成登录名。这是最难查的一类配置故障。
        """
        attrs: List[str] = []
        for key, value in (self.attr_map or {}).items():
            if key == "extra_data":
                continue
            if isinstance(value, str) and value.strip():
                attrs.append(value.strip())
        for value in (self.extra_field_map() or {}).values():
            if isinstance(value, str) and value.strip():
                attrs.append(value.strip())
        return attrs

    def extra_field_map(self) -> Dict[str, str]:
        raw = self.attr_map.get("extra_data") or {}
        if not isinstance(raw, dict):
            return {}
        return {k: v for k, v in raw.items() if v}

    def search_attr(self) -> str:
        return (self.attr_map.get("user_name") or "sAMAccountName").strip()


def _parse_attr_map(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return dict(DEFAULT_ATTR_MAP)
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("ldap_attr_map 不是合法 JSON，回落默认映射: %r", (raw or "")[:120])
        return dict(DEFAULT_ATTR_MAP)
    if not isinstance(data, dict):
        return dict(DEFAULT_ATTR_MAP)

    merged: Dict[str, Any] = dict(DEFAULT_ATTR_MAP)
    for key in CORE_FIELDS:
        # 用 `key in data` 而不是 `data.get(key)`：显式写成空串表示
        # 「这一项不映射」，不能因为空串是假值就回落到默认属性 ——
        # 否则管理员在界面上关掉「备注」，同步照样在写 LDAP Sync。
        if key in data:
            merged[key] = data[key]
    extra = data.get("extra_data")
    if isinstance(extra, dict):
        merged["extra_data"] = {k: v for k, v in extra.items() if v}
    return merged


def _parse_role_ids(raw: Optional[str]) -> List[int]:
    try:
        data = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out: List[int] = []
    for item in data:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


#: 连接协议默认值。AD 场景基本都走 ldaps，默认成这个更安全（避免明文传域密码）。
DEFAULT_SERVER_PROTOCOL = "ldaps"

_CONFIG_KEYS = (
    "ldap_enabled", "ldap_server_url", "ldap_server_protocol", "ldap_base_dn", "ldap_bind_dn",
    "ldap_bind_password", "ldap_tls_verify", "ldap_timeout", "ldap_user_filter",
    "ldap_attr_map", "ldap_initial_status", "ldap_default_business_roles",
    "ldap_sync_schedule", "ldap_sync_scope", "ldap_sync_enabled",
)


async def load_ldap_config() -> LdapConfig:
    """从 ConfigService 读取并结构化。任一键缺失都回落默认值，不抛异常。"""
    # 一次 get_many：原先循环 14 次单键 get，每次都是一次 Redis GET；
    # 而 LDAP 的默认值几乎全是空串，`get()` 对空串不缓存 → 未配置状态下
    # 每次调用都要打 14 次 DB。公开接口 /auth/config/public 每次加载都吃这个成本。
    fetched = await ConfigService.get_many({key: None for key in _CONFIG_KEYS})
    raw: Dict[str, str] = {k: v for k, v in fetched.items() if v is not None}

    # 协议与地址分开存：值里只放 `主机:端口`，协议单独一个键。
    #
    # 原因：部分现场在公网入口挂了安全设备，会拦截请求体里形如 `ldaps://…` 的字面量
    # （LDAP 注入/协议封装类规则），导致管理员在界面上**根本保存不了**连接地址。
    # 拆开后请求体里不出现 `ldaps://`，而库里读出来的 server_url 仍是完整 URL，
    # 其余代码无需感知这个变化。
    #
    # 兼容历史数据：值里已经带 `://` 的（老版本写的、或运维直接改库的）原样使用。
    address = (raw.get("ldap_server_url") or "").strip()
    if address and "://" not in address:
        protocol = (raw.get("ldap_server_protocol") or DEFAULT_SERVER_PROTOCOL).strip().lower()
        if protocol not in ("ldap", "ldaps"):
            protocol = DEFAULT_SERVER_PROTOCOL
        raw["ldap_server_url"] = f"{protocol}://{address}"

    return LdapConfig(
        enabled=_as_bool(raw.get("ldap_enabled"), False),
        server_url=(raw.get("ldap_server_url") or "").strip(),
        base_dn=(raw.get("ldap_base_dn") or "").strip(),
        bind_dn=(raw.get("ldap_bind_dn") or "").strip(),
        bind_password=raw.get("ldap_bind_password") or "",
        tls_verify=_as_bool(raw.get("ldap_tls_verify"), False),
        timeout=_as_int(raw.get("ldap_timeout"), 10, 1, 60),
        user_filter=(raw.get("ldap_user_filter") or "").strip() or DEFAULT_USER_FILTER,
        attr_map=_parse_attr_map(raw.get("ldap_attr_map")),
        # 登录不再建号，此键已废弃；仍读出只为兼容，取值一律归一成 reject
        initial_status=(raw.get("ldap_initial_status") or "enabled").strip().lower(),
        default_business_roles=_parse_role_ids(raw.get("ldap_default_business_roles")),
        sync_schedule=(raw.get("ldap_sync_schedule") or "off").strip().lower(),
        sync_scope=(raw.get("ldap_sync_scope") or "both").strip().lower(),
        # 漏了这一行会让 sync_enabled 恒为 dataclass 默认 True ——
        # 表现为「抽屉里关了同步开关，定时任务照跑、手动同步照做」。
        sync_enabled=_as_bool(raw.get("ldap_sync_enabled"), False),
    )
