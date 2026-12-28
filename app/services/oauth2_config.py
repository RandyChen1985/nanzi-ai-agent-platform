"""OAuth2 登录配置的读取、校验与 Client Secret 加密。

配置键全部位于 ``system_configs.login`` 分组，迁移见 MySQL V249 / PostgreSQL V147。
这里集中默认值与校验规则，避免配置服务、登录端点、前端各自解释一份。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from app.utils.encryption import get_api_key_manager

logger = logging.getLogger(__name__)

OAUTH2_SECRET_PREFIX = "oauth2secret:v1:"
OAUTH2_SECRET_KEY = "oauth2_client_secret"

OAUTH2_CONFIG_DEFAULTS: Dict[str, str] = {
    "oauth2_enabled": "false",
    "oauth2_authorization_endpoint": "",
    "oauth2_token_endpoint": "",
    "oauth2_userinfo_endpoint": "",
    "oauth2_client_id": "",
    "oauth2_client_secret": "",
    "oauth2_scopes": "profile email",
    "oauth2_identity_claim": "sub",
    "oauth2_login_claim": "preferred_username",
    "oauth2_name_claim": "name",
    "oauth2_email_claim": "email",
    # 留空时按最终生效的邮箱字段自动推导（email → email_verified，
    # contact.email → contact.email_verified），避免顶层 email_verified 被
    # 误套到自定义邮箱字段上。
    "oauth2_email_verified_claim": "",
    "oauth2_auto_provision": "false",
    "oauth2_default_business_roles": "[]",
    "oauth2_initial_status": "enabled",
}

OAUTH2_BOOL_KEYS = frozenset({
    "oauth2_enabled",
    "oauth2_auto_provision",
})
OAUTH2_ENDPOINT_KEYS = frozenset({
    "oauth2_authorization_endpoint",
    "oauth2_token_endpoint",
    "oauth2_userinfo_endpoint",
})
OAUTH2_CLAIM_KEYS = frozenset({
    "oauth2_identity_claim",
    "oauth2_login_claim",
    "oauth2_name_claim",
    "oauth2_email_claim",
    "oauth2_email_verified_claim",
})
OAUTH2_INITIAL_STATUS_VALUES = frozenset({"enabled", "disabled"})
_CLAIM_PATH_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$")
_SCOPE_TOKEN_RE = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]+$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

#: 登录可用的最小必填集合。claims 与 scopes 有默认值，清空时由读取层回退到默认，
#: 但外部端点、Client ID、Client Secret 与身份映射键没有默认值可用。
OAUTH2_REQUIRED_KEYS = (
    "oauth2_authorization_endpoint",
    "oauth2_token_endpoint",
    "oauth2_userinfo_endpoint",
    "oauth2_client_id",
    "oauth2_client_secret",
    "oauth2_identity_claim",
    "oauth2_login_claim",
)

OAUTH2_CALLBACK_PATH = "/api/portal/auth/oauth2/callback"


class OAuth2ConfigError(ValueError):
    """OAuth2 配置错误（校验失败或密文不可解密）。"""


def _is_true(value: Any) -> bool:
    return str(value or "").strip().lower() == "true"


def _text(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    return text if text else default


def encrypt_oauth2_secret(value: Optional[str]) -> str:
    """把明文 Client Secret 加密成带版本前缀的存储值。

    已是版本化密文时原样返回，保证 ``set_config`` 重放不会二次加密。
    空值保持空串（表示未配置）。
    """
    normalized = str(value or "").strip()
    if not normalized or normalized.startswith(OAUTH2_SECRET_PREFIX):
        return normalized
    encrypted = get_api_key_manager().encrypt_api_key(normalized)
    return f"{OAUTH2_SECRET_PREFIX}{encrypted}"


def decrypt_oauth2_secret(stored_value: Optional[str]) -> str:
    """读取 Client Secret；兼容升级前手工写入的明文值。"""
    normalized = str(stored_value or "").strip()
    if not normalized:
        return ""
    if not normalized.startswith(OAUTH2_SECRET_PREFIX):
        # 兼容手工初始化/旧版本数据；新写入一律走 encrypt_oauth2_secret。
        return normalized
    try:
        return get_api_key_manager().decrypt_api_key(
            normalized[len(OAUTH2_SECRET_PREFIX):]
        )
    except Exception as exc:  # noqa: BLE001 - 统一转成配置错误，由调用方降级
        raise OAuth2ConfigError(
            "OAuth2 Client Secret 密文无法解密，请检查 ENCRYPTION_KEY 或重新录入"
        ) from exc


def prepare_oauth2_config_value(key: str, value: str) -> str:
    """ConfigService 写库/写审计/写缓存前调用的值归一化入口。"""
    if key == OAUTH2_SECRET_KEY:
        return encrypt_oauth2_secret(value)
    return value


def _validate_endpoint(key: str, value: str) -> None:
    if not value:
        return
    if len(value) > 2048 or any(ch.isspace() for ch in value):
        raise OAuth2ConfigError(f"{key} 必须是单个合法 URL")
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise OAuth2ConfigError(f"{key} 必须是合法 URL") from exc
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise OAuth2ConfigError(f"{key} 仅支持 http/https 地址")
    if parsed.username or parsed.password:
        raise OAuth2ConfigError(f"{key} 不能把账号密码写在 URL 里")
    if parsed.fragment:
        raise OAuth2ConfigError(f"{key} 不能包含 URL fragment")
    try:
        port = parsed.port
    except ValueError as exc:
        raise OAuth2ConfigError(f"{key} 端口必须是 0-65535 之间的整数") from exc
    if port is not None and not (1 <= port <= 65535):
        raise OAuth2ConfigError(f"{key} 端口必须是 0-65535 之间的整数")


def _validate_roles(value: str) -> None:
    raw = value.strip()
    if not raw:
        return
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise OAuth2ConfigError(
            "oauth2_default_business_roles 必须是角色 ID 的 JSON 数组"
        ) from exc
    if not isinstance(parsed, list):
        raise OAuth2ConfigError("oauth2_default_business_roles 必须是 JSON 数组")
    if len(parsed) > 100:
        raise OAuth2ConfigError("oauth2_default_business_roles 最多选择 100 个角色")
    seen = set()
    for role_id in parsed:
        # bool 是 int 的子类，必须显式排除
        if isinstance(role_id, bool) or not isinstance(role_id, int) or role_id <= 0:
            raise OAuth2ConfigError(
                "oauth2_default_business_roles 只能包含正整数角色 ID"
            )
        if role_id in seen:
            raise OAuth2ConfigError("oauth2_default_business_roles 不允许重复角色")
        seen.add(role_id)


def validate_oauth2_config_value(key: str, value: Any) -> None:
    """校验单个 OAuth2 配置值；非法值抛 ``OAuth2ConfigError``。"""
    if key not in OAUTH2_CONFIG_DEFAULTS:
        raise OAuth2ConfigError(f"未知的 OAuth2 配置项：{key}")

    text = str(value if value is not None else "")
    stripped = text.strip()

    if key in OAUTH2_BOOL_KEYS:
        if stripped.lower() not in ("true", "false"):
            raise OAuth2ConfigError(f"{key} 仅允许 true 或 false")
        return

    if key in OAUTH2_ENDPOINT_KEYS:
        _validate_endpoint(key, stripped)
        return

    if key == OAUTH2_SECRET_KEY:
        if len(stripped) > 4096:
            raise OAuth2ConfigError(f"{key} 长度不能超过 4096")
        if any(ch in stripped for ch in ("\r", "\n", "\x00")):
            raise OAuth2ConfigError(f"{key} 不能包含换行或空字符")
        return

    if key == "oauth2_scopes":
        if len(stripped) > 512:
            raise OAuth2ConfigError("oauth2_scopes 长度不能超过 512")
        # scope 只能以普通空格分隔；换行、制表符等控制字符既可能是误粘贴，
        # 也可能被下游当作额外 header 注入，直接拒绝。
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in stripped):
            raise OAuth2ConfigError("oauth2_scopes 只能包含空格分隔的 scope 名称")
        for token in stripped.split():
            if not _SCOPE_TOKEN_RE.match(token):
                raise OAuth2ConfigError("oauth2_scopes 只能包含空格分隔的 scope 名称")
        return

    if key in OAUTH2_CLAIM_KEYS:
        if stripped and (len(stripped) > 128 or not _CLAIM_PATH_RE.match(stripped)):
            raise OAuth2ConfigError(
                f"{key} 必须是点号分隔的字段路径（例如 preferred_username 或 profile.name）"
            )
        return

    if key == "oauth2_default_business_roles":
        _validate_roles(stripped)
        return

    if key == "oauth2_initial_status":
        if stripped not in OAUTH2_INITIAL_STATUS_VALUES:
            raise OAuth2ConfigError("oauth2_initial_status 仅允许 enabled 或 disabled")
        return

    if key == "oauth2_client_id":
        if len(stripped) > 255 or _CONTROL_RE.search(stripped):
            raise OAuth2ConfigError("oauth2_client_id 长度不能超过 255，且不能包含控制字符")
        return


@dataclass(frozen=True)
class OAuth2Config:
    enabled: bool
    authorization_endpoint: str
    token_endpoint: str
    userinfo_endpoint: str
    client_id: str
    client_secret: str
    scopes: str
    identity_claim: str
    login_claim: str
    name_claim: str
    email_claim: str
    email_verified_claim: str
    auto_provision: bool
    default_business_roles: tuple[int, ...]
    initial_status: str

    @classmethod
    def from_values(cls, values: Dict[str, Any]) -> "OAuth2Config":
        def raw(key: str) -> str:
            value = values.get(key)
            return OAUTH2_CONFIG_DEFAULTS[key] if value is None else str(value)

        def text(key: str) -> str:
            return _text(raw(key), OAUTH2_CONFIG_DEFAULTS[key])

        try:
            encrypted_secret = raw(OAUTH2_SECRET_KEY).strip()
            secret = decrypt_oauth2_secret(encrypted_secret)
        except OAuth2ConfigError:
            # 密文损坏时降级为「未配置」，让登录页隐藏入口而不是整页报错；
            # 管理员仍能在参数页重新录入 Secret。
            logger.warning(
                "OAuth2 Client Secret 无法解密，登录入口已降级为未配置；"
                "请检查 ENCRYPTION_KEY 或在系统配置重新录入"
            )
            secret = ""

        roles: List[int] = []
        try:
            parsed_roles = json.loads(raw("oauth2_default_business_roles") or "[]")
            if isinstance(parsed_roles, list):
                for role_id in parsed_roles:
                    if (
                        isinstance(role_id, int)
                        and not isinstance(role_id, bool)
                        and role_id > 0
                        and role_id not in roles
                    ):
                        roles.append(role_id)
        except (TypeError, ValueError):
            roles = []

        login_claim = text("oauth2_login_claim")
        email_claim = text("oauth2_email_claim")
        email_verified_claim = text("oauth2_email_verified_claim")
        if not email_verified_claim:
            login_is_email = (
                login_claim.lower() == email_claim.lower()
                or login_claim.lower().rsplit(".", 1)[-1] in ("email", "mail")
            )
            effective_email_claim = login_claim if login_is_email else email_claim
            email_verified_claim = f"{effective_email_claim}_verified"

        initial_status = _text(raw("oauth2_initial_status"), "enabled")
        if initial_status not in OAUTH2_INITIAL_STATUS_VALUES:
            initial_status = "enabled"

        return cls(
            enabled=_is_true(raw("oauth2_enabled")),
            authorization_endpoint=_text(raw("oauth2_authorization_endpoint")),
            token_endpoint=_text(raw("oauth2_token_endpoint")),
            userinfo_endpoint=_text(raw("oauth2_userinfo_endpoint")),
            client_id=_text(raw("oauth2_client_id")),
            client_secret=secret,
            scopes=text("oauth2_scopes"),
            identity_claim=text("oauth2_identity_claim"),
            login_claim=login_claim,
            name_claim=text("oauth2_name_claim"),
            email_claim=email_claim,
            email_verified_claim=email_verified_claim,
            auto_provision=_is_true(raw("oauth2_auto_provision")),
            default_business_roles=tuple(roles),
            initial_status=initial_status,
        )

    def missing_required(self) -> List[str]:
        values = {
            "oauth2_authorization_endpoint": self.authorization_endpoint,
            "oauth2_token_endpoint": self.token_endpoint,
            "oauth2_userinfo_endpoint": self.userinfo_endpoint,
            "oauth2_client_id": self.client_id,
            "oauth2_client_secret": self.client_secret,
            "oauth2_identity_claim": self.identity_claim,
            "oauth2_login_claim": self.login_claim,
        }
        return [key for key in OAUTH2_REQUIRED_KEYS if not str(values.get(key) or "").strip()]


async def load_oauth2_config() -> OAuth2Config:
    """按「系统配置 → 默认值」读取 OAuth2 配置。"""
    from app.services.config_service import ConfigService

    values = await ConfigService.get_many(OAUTH2_CONFIG_DEFAULTS)
    return OAuth2Config.from_values(values)


def oauth2_login_available(cfg: OAuth2Config, public_base_url: Optional[str]) -> bool:
    """登录入口可用 = 开关打开 + 必填齐全 + 平台有对外地址（回调地址可生成）。"""
    return bool(cfg.enabled and not cfg.missing_required() and str(public_base_url or "").strip())


def build_oauth2_callback_url(public_base_url: Optional[str]) -> str:
    """由平台对外地址生成回调地址；没有对外地址时返回空串。"""
    base = str(public_base_url or "").strip().rstrip("/")
    return f"{base}{OAUTH2_CALLBACK_PATH}" if base else ""


__all__ = [
    "OAUTH2_CALLBACK_PATH",
    "OAUTH2_CONFIG_DEFAULTS",
    "OAUTH2_REQUIRED_KEYS",
    "OAUTH2_SECRET_KEY",
    "OAUTH2_SECRET_PREFIX",
    "OAuth2Config",
    "OAuth2ConfigError",
    "build_oauth2_callback_url",
    "decrypt_oauth2_secret",
    "encrypt_oauth2_secret",
    "load_oauth2_config",
    "oauth2_login_available",
    "prepare_oauth2_config_value",
    "validate_oauth2_config_value",
]
