"""应用开放安全纯逻辑：凭证、能力包、IP 白名单、停用。

机器调用（App Secret）必须同时通过凭证、未停用、能力包与来源 IP。
浏览器会话只验未停用与能力包，不对人的出口 IP 做白名单。
空 IP 白名单拒绝一切机器调用；需要本机联调时显式写入 127.0.0.1 或 ::1。
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.services.app_center.capability_packs import pack_codes, resolve_pack_for_operation
from app.utils.encryption import get_api_key_manager

logger = logging.getLogger(__name__)

_SECRET_PREFIX_LEN = 8


@dataclass(frozen=True)
class AppOpenSecurityError(Exception):
    """开放安全校验失败。code 供 API 区分，默认 403。"""

    code: str
    message: str
    http_status: int = 403

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def normalize_ip_allowlist(raw: list[str] | None) -> list[str]:
    """整理 IP / CIDR：去空白、去重、压成规范写法。非法条目拒绝保存。"""
    seen: set[str] = set()
    normalized: list[str] = []
    for item in raw or []:
        text = (item or "").strip()
        if not text:
            continue
        canonical = _canonical_allow_entry(text)
        if canonical in seen:
            continue
        seen.add(canonical)
        normalized.append(canonical)
    return normalized


def ip_allowed(client_ip: str, allowlist: Iterable[str] | None) -> bool:
    """客户端 IP 命中精确地址或 CIDR 时放行。空名单一律拒绝。"""
    try:
        client = ipaddress.ip_address((client_ip or "").strip())
    except ValueError:
        return False
    matched = False
    for item in allowlist or []:
        text = (item or "").strip()
        if not text:
            continue
        try:
            if "/" in text:
                if client in ipaddress.ip_network(text, strict=False):
                    matched = True
                    break
            elif client == ipaddress.ip_address(text):
                matched = True
                break
        except ValueError:
            continue
    return matched


def assert_machine_call_allowed(
    *,
    runtime_enabled: bool,
    secret_hash_ok: bool,
    allowlist: Iterable[str] | None,
    enabled_packs: Iterable[str] | None,
    operation: str,
    client_ip: str,
) -> None:
    """App Secret 机器调用四元校验。失败抛 AppOpenSecurityError。"""
    if not secret_hash_ok:
        raise AppOpenSecurityError(
            "secret_invalid",
            "应用凭证无效或未配置",
            http_status=401,
        )
    _assert_runtime_and_pack(
        runtime_enabled=runtime_enabled,
        enabled_packs=enabled_packs,
        operation=operation,
    )
    entries = [str(item).strip() for item in (allowlist or []) if str(item or "").strip()]
    if not entries:
        raise AppOpenSecurityError(
            "ip_allowlist_empty",
            "未配置 IP 白名单，拒绝机器调用",
        )
    if not ip_allowed(client_ip, entries):
        raise AppOpenSecurityError(
            "ip_denied",
            "客户端 IP 不在白名单内",
        )


def assert_session_capability_allowed(
    *,
    runtime_enabled: bool,
    enabled_packs: Iterable[str] | None,
    operation: str,
) -> None:
    """浏览器会话调用：只验停用与能力包，不验 IP、不验 App Secret。"""
    _assert_runtime_and_pack(
        runtime_enabled=runtime_enabled,
        enabled_packs=enabled_packs,
        operation=operation,
    )


def is_open_security_configured(
    *,
    has_secret: bool,
    enabled_packs: Iterable[str] | None,
) -> bool:
    """管理员保存过凭证或至少勾选一个能力包，即视为已进入开放安全规则。"""
    if has_secret:
        return True
    return any(str(item or "").strip() for item in (enabled_packs or []))


def normalize_capability_packs(raw: list[str] | None) -> list[str]:
    """只接受 M1 能力包 code：去空白、去重，未知 code 拒绝保存。"""
    known = set(pack_codes())
    seen: set[str] = set()
    normalized: list[str] = []
    for item in raw or []:
        code = (item or "").strip()
        if not code or code in seen:
            continue
        if code not in known:
            raise AppOpenSecurityError(
                "invalid_capability_pack",
                f"未知能力包：{code}",
                http_status=400,
            )
        seen.add(code)
        normalized.append(code)
    return normalized


def build_open_security_status(record: Any) -> dict[str, Any]:
    """管理台开放安全视图。不含凭证哈希，也不回放明文。"""
    packs = [str(item).strip() for item in (getattr(record, "open_capability_packs", ()) or ()) if str(item or "").strip()]
    allowlist = [str(item).strip() for item in (getattr(record, "app_ip_allowlist", ()) or ()) if str(item or "").strip()]
    has_secret = bool(getattr(record, "has_app_secret", False))
    prefix = getattr(record, "app_secret_prefix", None)
    prefix_text = (str(prefix).strip() or None) if prefix else None
    return {
        "capability_packs": packs,
        "app_secret_prefix": prefix_text,
        "has_secret": has_secret,
        "ip_allowlist": allowlist,
        "runtime_enabled": bool(getattr(record, "runtime_enabled", False)),
        "security_complete": bool(has_secret and allowlist and packs),
    }


async def load_stored_app_secret_hash(app_id: str) -> str:
    """只读凭证哈希，供机器调用比对。内存测试登记表不含哈希，避免误连库。"""
    from app.services.app_center import catalog as catalog_mod

    if getattr(catalog_mod, "_FORCE_MEMORY_ONLY", False):
        return ""
    from app.services.app_center.catalog_store import fetch_row_by_app_id

    row = await fetch_row_by_app_id(app_id)
    if row is None:
        return ""
    return str(getattr(row, "app_secret_hash", None) or "").strip()


async def save_open_security_settings(
    app_id: str,
    *,
    capability_packs: list[str] | None,
    ip_allowlist: list[str] | None,
) -> Any:
    """保存能力包与 IP 白名单。不接收、不写入明文凭证。"""
    packs = normalize_capability_packs(list(capability_packs or []))
    allowlist = normalize_ip_allowlist(list(ip_allowlist or []))
    from app.services.app_center.catalog import persist_open_security_fields

    record = await persist_open_security_fields(
        app_id,
        open_capability_packs=packs,
        app_ip_allowlist=allowlist,
    )
    if record is None:
        raise AppOpenSecurityError("unknown_app", "应用不存在或未登记", http_status=404)
    return record


async def issue_or_rotate_app_secret(app_id: str) -> str:
    """签发或轮换 App Secret。明文只在本次返回；库内只留哈希与前 8 位前缀。

    再次调用会覆盖哈希，旧明文立即不可用。
    """
    key = (app_id or "").strip()
    if not key:
        raise AppOpenSecurityError("unknown_app", "应用不存在或未登记", http_status=404)
    plain, _encrypted, hashed = get_api_key_manager().generate_api_key()
    prefix = plain[:_SECRET_PREFIX_LEN]
    from app.services.app_center.catalog import persist_open_security_fields

    record = await persist_open_security_fields(
        key,
        app_secret_hash=hashed,
        app_secret_prefix=prefix,
    )
    if record is None:
        raise AppOpenSecurityError("unknown_app", "应用不存在或未登记", http_status=404)
    logger.info("app open secret rotated app_id=%s prefix=%s", key, prefix)
    return plain


def verify_app_secret(plain: str, secret_hash: str) -> bool:
    """用平台 API Key 哈希比对 App Secret。明文或哈希为空则不匹配。"""
    if not isinstance(plain, str) or not isinstance(secret_hash, str):
        return False
    if not plain or not secret_hash:
        return False
    computed = get_api_key_manager().hash_api_key(plain)
    if not isinstance(computed, str) or len(computed) != len(secret_hash):
        return False
    try:
        return hmac.compare_digest(computed, secret_hash)
    except (TypeError, ValueError):
        return False


def _assert_runtime_and_pack(
    *,
    runtime_enabled: bool,
    enabled_packs: Iterable[str] | None,
    operation: str,
) -> None:
    if not runtime_enabled:
        raise AppOpenSecurityError("runtime_disabled", "应用已停用")
    pack = resolve_pack_for_operation(operation)
    enabled = {str(item).strip() for item in (enabled_packs or []) if str(item or "").strip()}
    if pack is None or pack not in enabled:
        raise AppOpenSecurityError("capability_denied", "应用未开通该能力")


def _canonical_allow_entry(text: str) -> str:
    try:
        if "/" in text:
            return str(ipaddress.ip_network(text, strict=False))
        return str(ipaddress.ip_address(text))
    except ValueError as exc:
        raise AppOpenSecurityError(
            "invalid_ip",
            f"IP 白名单条目无效：{text}",
            http_status=400,
        ) from exc
