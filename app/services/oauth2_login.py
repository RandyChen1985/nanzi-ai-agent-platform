"""OAuth2 授权码（Authorization Code + PKCE）登录协议与账号策略。"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.oauth2_binding import OAuth2Binding
from app.models.permission import Role
from app.models.user import (
    AUTH_SOURCE_OAUTH2,
    USER_STATUS_DISABLED,
    USER_STATUS_ENABLED,
    USER_STATUS_PENDING_REVIEW,
    User,
)
from app.services.auth_service import AuthService
from app.services.ldap_config import BUILTIN_PROTECTED_USERS
from app.services.oauth2_config import OAuth2Config

logger = logging.getLogger(__name__)

OAUTH2_STATE_KEY_PREFIX = "auth:oauth2:state:"
OAUTH2_STATE_TTL_SECONDS = 600
OAUTH2_STATE_COOKIE_NAME = "oauth2_state"
OAUTH2_STATE_COOKIE_PATH = "/api/portal/auth/oauth2"
OAUTH2_2FA_COOKIE_NAME = "oauth2_2fa_pending"
OAUTH2_2FA_COOKIE_PATH = "/api/portal/auth"
OAUTH2_PENDING_CONTEXT_PREFIX = "auth:oauth2:2fa_context:"
OAUTH2_PENDING_CONTEXT_TTL_SECONDS = 300
OAUTH2_HTTP_TIMEOUT_SECONDS = 10.0

_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
_USERNAME_ALLOWED_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_USERNAME_MAX_LENGTH = 50


@dataclass(frozen=True)
class OAuth2Identity:
    subject: str
    login: str
    name: str
    email: str
    email_verified: bool


class OAuth2AuthError(Exception):
    """登录流程中可预期、可映射为登录页错误码的失败。"""

    def __init__(
        self,
        reason: str,
        message: str = "",
        *,
        user_name: str = "",
        user_id: Optional[int] = None,
    ) -> None:
        super().__init__(message or reason)
        self.reason = reason
        self.message = message or reason
        self.user_name = user_name
        self.user_id = user_id


def _safe_state(state: str) -> bool:
    return isinstance(state, str) and bool(_STATE_RE.match(state))


def _decode_redis_value(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return "" if value is None else str(value)


async def save_oauth2_state(
    redis: Any,
    state: str,
    payload: Dict[str, Any],
    *,
    ttl: int = OAUTH2_STATE_TTL_SECONDS,
) -> bool:
    """保存一次性 state 载荷（PKCE verifier / next / redirect_uri）。"""
    if redis is None or not _safe_state(state):
        return False
    value = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    await redis.set(f"{OAUTH2_STATE_KEY_PREFIX}{state}", value, ex=ttl)
    return True


async def consume_oauth2_state(redis: Any, state: str) -> Optional[Dict[str, Any]]:
    """原子读取并删除 state；无效、过期或已消费均返回 None。"""
    if redis is None or not _safe_state(state):
        return None
    key = f"{OAUTH2_STATE_KEY_PREFIX}{state}"
    if hasattr(redis, "getdel"):
        raw = await redis.getdel(key)
    else:  # pragma: no cover - Redis Stack 支持 GETDEL，这里只做老客户端兜底
        raw = await redis.get(key)
        if raw is not None:
            await redis.delete(key)
    if raw is None:
        return None
    try:
        payload = json.loads(_decode_redis_value(raw))
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


async def save_oauth2_pending_context(
    redis: Any,
    token: str,
    *,
    user_id: int,
    provider: str = "",
    subject: str = "",
    ttl: int = OAUTH2_PENDING_CONTEXT_TTL_SECONDS,
) -> bool:
    """保存 OAuth2 2FA 成功后才执行的绑定上下文，与 2FA 票据同生命周期。

    即使当前用户已有绑定，也写一个只含 user_id 的上下文 —— 这样 2FA 成功后
    能区分「已绑定、无需处理」与「上下文丢失、不能再悄悄跳过绑定」。
    """
    if redis is None or not token or not user_id:
        return False
    payload: Dict[str, Any] = {"user_id": str(int(user_id))}
    if provider and subject:
        payload["provider"] = str(provider)
        payload["subject"] = str(subject)
    try:
        await redis.set(
            f"{OAUTH2_PENDING_CONTEXT_PREFIX}{token}",
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            ex=ttl,
        )
    except Exception:  # noqa: BLE001 - 由调用方转成可见的登录失败
        logger.warning("OAuth2 2FA 待绑定上下文写入失败", exc_info=True)
        return False
    return True


async def consume_oauth2_pending_context(
    redis: Any, token: str
) -> Optional[Dict[str, Any]]:
    """一次性读取 OAuth2 2FA 上下文；缺失、过期或格式错误返回 None。"""
    if redis is None or not token:
        return None
    key = f"{OAUTH2_PENDING_CONTEXT_PREFIX}{token}"
    if hasattr(redis, "getdel"):
        raw = await redis.getdel(key)
    else:  # pragma: no cover - Redis Stack 支持 GETDEL
        raw = await redis.get(key)
        if raw is not None:
            await redis.delete(key)
    if raw is None:
        return None
    try:
        payload = json.loads(_decode_redis_value(raw))
        if not isinstance(payload, dict) or not payload.get("user_id"):
            return None
        int(payload["user_id"])
    except (TypeError, ValueError):
        return None
    return payload


def generate_pkce_pair() -> tuple[str, str]:
    """生成 RFC 7636 PKCE 的 verifier 与 S256 challenge。"""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorization_url(
    cfg: OAuth2Config,
    *,
    state: str,
    code_challenge: str,
    redirect_uri: str,
) -> str:
    """构造授权端点 URL。固定使用 Authorization Code + PKCE S256。"""
    endpoint = str(cfg.authorization_endpoint or "").strip()
    try:
        parsed = urlsplit(endpoint)
    except ValueError as exc:
        raise OAuth2AuthError("oauth2_not_configured") from exc
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise OAuth2AuthError("oauth2_not_configured")

    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if cfg.scopes:
        params["scope"] = cfg.scopes
    query = parsed.query
    encoded = urlencode(params)
    combined_query = f"{query}&{encoded}" if query else encoded
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, combined_query, ""))


def safe_next_path(raw: Any) -> str:
    """仅接受站内相对路径，阻断开放重定向与协议相对 URL。"""
    if not isinstance(raw, str) or not raw:
        return ""
    if not raw.startswith("/") or raw.startswith("//"):
        return ""
    if "\\" in raw or _CONTROL_RE.search(raw):
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme or parsed.netloc:
        return ""
    return raw


def extract_claim(data: Any, path: str) -> str:
    """按点号路径从 UserInfo JSON 中提取标量值；缺失/对象/数组返回空串。"""
    if not isinstance(data, dict) or not path:
        return ""
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return ""
        current = current[part]
    if current is None or isinstance(current, (dict, list, bool)):
        return ""
    return str(current).strip()


def _extract_raw_claim(data: Any, path: str) -> Any:
    """按点号路径提取原始值（保留布尔），用于验证标志这类非字符串声明。"""
    if not isinstance(data, dict) or not path:
        return None
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def provider_fingerprint(authorization_endpoint: str) -> str:
    """授权端点规范化后的 SHA-256 前 32 位，作为绑定表的 provider。"""
    endpoint = str(authorization_endpoint or "").strip()
    parsed = urlsplit(endpoint)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("OAuth2 授权端点不是 http/https URL")
    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower()
    if ":" in host:  # IPv6
        host = f"[{host}]"
    port = parsed.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = parsed.path.rstrip("/") or "/"
    # query 是授权端点的一部分（多租户/多实例常见），必须参与指纹；fragment 不参与。
    canonical = urlunsplit((scheme, host, path, parsed.query, ""))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _email_verified(raw: Any) -> bool:
    if raw is True:
        return True
    return isinstance(raw, str) and raw.strip().lower() == "true"


def is_protected_account(user: User) -> bool:
    """OAuth2 不允许自动落到内置保护账号或系统管理员。"""
    user_name = str(getattr(user, "user_name", "") or "").strip().lower()
    role = str(getattr(user, "role", "") or "").strip().lower()
    return user_name in BUILTIN_PROTECTED_USERS or role == "admin"


def build_oauth2_identity(cfg: OAuth2Config, userinfo: Any) -> OAuth2Identity:
    """从 UserInfo 构造登录身份，并在此处强制「未验证邮箱不进入身份」。"""
    subject = extract_claim(userinfo, cfg.identity_claim)
    if not subject or len(subject) > 255 or _CONTROL_RE.search(subject):
        raise OAuth2AuthError("oauth2_invalid_identity")

    login = extract_claim(userinfo, cfg.login_claim)
    if _CONTROL_RE.search(login):
        login = _CONTROL_RE.sub("", login)
    login = login[:512]

    name = extract_claim(userinfo, cfg.name_claim)
    if _CONTROL_RE.search(name):
        name = _CONTROL_RE.sub("", name)
    name = name[:255]

    verified = _email_verified(_extract_raw_claim(userinfo, cfg.email_verified_claim))
    email = ""
    if verified and isinstance(userinfo, dict):
        # login_claim 指向邮箱时，登录字段本身就是首选邮箱。不能再用另一个
        # email_claim 的值去匹配，否则 mail/email 别名配置下会「有登录邮箱但匹配不到」。
        email_claim = cfg.login_claim if login_claim_is_email(cfg) else cfg.email_claim
        raw_email = extract_claim(userinfo, email_claim)
        try:
            email = AuthService.normalize_email(raw_email, strict=False) or ""
        except Exception:  # noqa: BLE001 - 畸形邮箱按未提供处理
            email = ""
    identity = OAuth2Identity(
        subject=subject,
        login=login,
        name=name or login or email or subject,
        email=email,
        # 只有「声明已验证且归一化后确有邮箱」才算可用邮箱
        email_verified=bool(email),
    )
    return identity


def login_claim_is_email(cfg: OAuth2Config) -> bool:
    path = str(cfg.login_claim or "").strip().lower()
    if not path:
        return False
    return (
        path == str(cfg.email_claim or "").strip().lower()
        or path.rsplit(".", 1)[-1] in ("email", "mail")
    )


def derive_username_candidate(login: str, subject: str) -> str:
    """从登录名派生平台账号名（仅 ASCII 安全字符，最长 50）。"""
    raw = str(login or "").strip()
    if "@" in raw:
        raw = raw.split("@", 1)[0]
    cleaned = _USERNAME_ALLOWED_RE.sub("", raw)
    cleaned = cleaned.lstrip("._-")
    if not cleaned:
        cleaned = "oauth2user"
    return cleaned[:_USERNAME_MAX_LENGTH]


def _username_with_suffix(base: str, provider: str, subject: str, attempt: int) -> str:
    if attempt == 0:
        return base[:_USERNAME_MAX_LENGTH]
    digest = hashlib.sha256(f"{provider}:{subject}".encode("utf-8")).hexdigest()
    if attempt <= 4:
        suffix = digest[(attempt - 1) * 8: attempt * 8]
    else:
        suffix = hashlib.sha256(f"{digest}:{attempt}".encode("utf-8")).hexdigest()[:8]
    head = base[: max(1, _USERNAME_MAX_LENGTH - len(suffix) - 1)]
    return f"{head}_{suffix}"[:_USERNAME_MAX_LENGTH]


async def _http_request(
    client: Optional[httpx.AsyncClient],
    method: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    """复用注入的测试客户端；生产调用使用不跟随重定向的短超时客户端。"""
    if client is not None:
        return await client.request(method, url, **kwargs)
    async with httpx.AsyncClient(
        timeout=OAUTH2_HTTP_TIMEOUT_SECONDS,
        follow_redirects=False,
        headers={"Accept": "application/json"},
    ) as owned:
        return await owned.request(method, url, **kwargs)


def _ensure_safe_endpoint(url: str) -> None:
    try:
        parsed = urlsplit(str(url or "").strip())
    except ValueError as exc:
        raise OAuth2AuthError("oauth2_not_configured") from exc
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise OAuth2AuthError("oauth2_not_configured")


async def exchange_code_for_token(
    cfg: OAuth2Config,
    *,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    client: Optional[httpx.AsyncClient] = None,
) -> str:
    """服务端用授权码换 access token；不跟随重定向、不记录响应正文。"""
    _ensure_safe_endpoint(cfg.token_endpoint)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": cfg.client_id,
        "client_secret": cfg.client_secret,
        "code_verifier": code_verifier,
    }
    try:
        response = await _http_request(
            client, "POST", cfg.token_endpoint, data=data
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("OAuth2 token exchange request failed: %s", type(exc).__name__)
        raise OAuth2AuthError("oauth2_token_exchange_failed") from exc

    if not (200 <= response.status_code < 300):
        logger.warning("OAuth2 token exchange failed: status=%s", response.status_code)
        raise OAuth2AuthError("oauth2_token_exchange_failed")
    try:
        payload = response.json()
    except ValueError as exc:
        logger.warning("OAuth2 token endpoint returned non-JSON")
        raise OAuth2AuthError("oauth2_token_exchange_failed") from exc
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token.strip() or any(ch in token for ch in "\r\n"):
        logger.warning("OAuth2 token endpoint returned no usable access_token")
        raise OAuth2AuthError("oauth2_token_exchange_failed")
    return token.strip()


async def fetch_userinfo(
    cfg: OAuth2Config,
    access_token: str,
    *,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """读取 UserInfo JSON；3xx 视为失败，避免 token 被带到重定向目标。"""
    _ensure_safe_endpoint(cfg.userinfo_endpoint)
    try:
        response = await _http_request(
            client,
            "GET",
            cfg.userinfo_endpoint,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("OAuth2 userinfo request failed: %s", type(exc).__name__)
        raise OAuth2AuthError("oauth2_userinfo_failed") from exc

    if not (200 <= response.status_code < 300):
        logger.warning("OAuth2 userinfo failed: status=%s", response.status_code)
        raise OAuth2AuthError("oauth2_userinfo_failed")
    try:
        payload = response.json()
    except ValueError as exc:
        logger.warning("OAuth2 userinfo returned non-JSON")
        raise OAuth2AuthError("oauth2_userinfo_failed") from exc
    if not isinstance(payload, dict):
        logger.warning("OAuth2 userinfo returned non-object JSON")
        raise OAuth2AuthError("oauth2_userinfo_failed")
    return payload


class OAuth2LoginService:
    """把外部身份落到平台账号：绑定优先、已开通账号匹配、可选自动建号。"""

    @staticmethod
    def _user_data(user: User) -> Dict[str, Any]:
        data = AuthService._user_model_to_data(user)
        data["two_factor_enabled"] = bool(user.two_factor_enabled)
        return data

    @staticmethod
    def _raise_for_status(user: User) -> None:
        if user.status == USER_STATUS_PENDING_REVIEW:
            raise OAuth2AuthError(
                "pending_review", user_name=user.user_name, user_id=user.id
            )
        if user.status != USER_STATUS_ENABLED:
            raise OAuth2AuthError(
                "account_disabled", user_name=user.user_name, user_id=user.id
            )

    @staticmethod
    def _raise_for_protected(user: User) -> None:
        if is_protected_account(user):
            raise OAuth2AuthError(
                "protected_account", user_name=user.user_name, user_id=user.id
            )

    @staticmethod
    async def _find_binding(
        session: AsyncSession, provider: str, subject: str
    ) -> Optional[OAuth2Binding]:
        result = await session.execute(
            select(OAuth2Binding).where(
                OAuth2Binding.provider == provider,
                OAuth2Binding.subject == subject,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def _find_user_by_username(
        session: AsyncSession, value: str
    ) -> Optional[User]:
        if not value:
            return None
        result = await session.execute(
            select(User).where(func.lower(User.user_name) == value.strip().lower())
        )
        candidates = list(result.scalars().all())
        if len(candidates) <= 1:
            return candidates[0] if candidates else None
        # PostgreSQL 的用户名唯一约束区分大小写，历史数据可能同时存在 Alice / alice。
        # 精确匹配优先；仍无法唯一确定时显式报数据冲突，不能把 MultipleResultsFound 当 500。
        exact = [candidate for candidate in candidates if candidate.user_name == value.strip()]
        if len(exact) == 1:
            return exact[0]
        raise OAuth2AuthError("oauth2_account_conflict", user_name=value.strip())

    @staticmethod
    async def _find_user_by_email(
        session: AsyncSession, value: str
    ) -> Optional[User]:
        normalized = AuthService.normalize_email(value, strict=False)
        if not normalized:
            return None
        result = await session.execute(
            select(User).where(func.lower(User.email) == normalized)
        )
        candidates = list(result.scalars().all())
        if len(candidates) <= 1:
            return candidates[0] if candidates else None
        exact = [candidate for candidate in candidates if (candidate.email or "").lower() == normalized]
        if len(exact) == 1:
            return exact[0]
        raise OAuth2AuthError("oauth2_account_conflict", user_name=normalized)

    @staticmethod
    async def _match_existing_user(
        session: AsyncSession, cfg: OAuth2Config, identity: OAuth2Identity
    ) -> Optional[User]:
        """按既定顺序匹配：登录字段 → 已验证邮箱兜底。

        `login_claim` 指向邮箱时只走已验证邮箱，不拿该值去撞 user_name。
        """
        if login_claim_is_email(cfg):
            if identity.email_verified and identity.email:
                return await OAuth2LoginService._find_user_by_email(
                    session, identity.email
                )
            return None

        user = await OAuth2LoginService._find_user_by_username(session, identity.login)
        if user is not None:
            return user
        if identity.email_verified and identity.email:
            return await OAuth2LoginService._find_user_by_email(session, identity.email)
        return None

    @staticmethod
    async def _existing_business_role_ids(
        session: AsyncSession, role_ids: tuple[int, ...]
    ) -> list[int]:
        if not role_ids:
            return []
        result = await session.execute(
            select(Role.id, Role.code).where(Role.id.in_(list(role_ids)))
        )
        found = {
            int(row[0]): str(row[1] or "").strip().lower()
            for row in result.fetchall()
        }
        # code=admin 的业务角色会被权限聚合当作系统管理员；自动建号用户
        # 的系统身份固定 user，不能通过默认业务角色绕过这条边界。
        return [
            role_id
            for role_id in role_ids
            if role_id in found and found[role_id] != "admin"
        ]

    @staticmethod
    async def _pick_username(
        session: AsyncSession,
        *,
        cfg: OAuth2Config,
        identity: OAuth2Identity,
        provider: str,
        force_suffix: bool = False,
    ) -> str:
        base = derive_username_candidate(identity.login or identity.email, identity.subject)
        start = 1 if force_suffix else 0
        for attempt in range(start, start + 8):
            candidate = _username_with_suffix(base, provider, identity.subject, attempt)
            if candidate.strip().lower() in BUILTIN_PROTECTED_USERS:
                continue
            if not await AuthService.is_user_name_taken(candidate, db=session):
                return candidate
        raise OAuth2AuthError(
            "oauth2_provision_failed",
            user_name=identity.login or identity.email or identity.subject,
        )

    @staticmethod
    async def _bind_user(
        session: AsyncSession,
        *,
        provider: str,
        subject: str,
        user: User,
    ) -> User:
        """为用户写入绑定；唯一键冲突时改用并发请求胜出的绑定。"""
        now = datetime.now()
        binding = OAuth2Binding(
            user_id=user.id,
            provider=provider,
            subject=subject,
            last_login_at=now,
        )
        session.add(binding)
        try:
            await session.commit()
            return user
        except IntegrityError:
            await session.rollback()
            winner = await OAuth2LoginService._find_binding(session, provider, subject)
            if winner is None:
                raise OAuth2AuthError("oauth2_provision_failed")
            bound_user = await session.get(User, winner.user_id)
            if bound_user is None:
                raise OAuth2AuthError("oauth2_provision_failed")
            OAuth2LoginService._raise_for_protected(bound_user)
            OAuth2LoginService._raise_for_status(bound_user)
            winner.last_login_at = now
            try:
                await session.commit()
            except Exception:  # noqa: BLE001 - 登录时间写失败不影响本次登录
                await session.rollback()
                logger.warning("OAuth2 更新绑定登录时间失败", exc_info=True)
            return bound_user

    @staticmethod
    async def _provision_user(
        session: AsyncSession,
        *,
        cfg: OAuth2Config,
        identity: OAuth2Identity,
        provider: str,
    ) -> User:
        assigned_status = (
            USER_STATUS_ENABLED
            if cfg.initial_status == "enabled"
            else USER_STATUS_DISABLED
        )
        role_ids = await OAuth2LoginService._existing_business_role_ids(
            session, cfg.default_business_roles
        )

        email: Optional[str] = None
        if identity.email_verified and identity.email:
            if not await AuthService.is_user_email_taken(identity.email, db=session):
                email = identity.email

        username = await OAuth2LoginService._pick_username(
            session, cfg=cfg, identity=identity, provider=provider
        )
        real_name = (identity.name or identity.login or identity.subject)[:50]
        try:
            await AuthService.generate_api_key(
                user_name=username,
                role="user",  # 系统身份固定普通用户，权限只由业务角色兑现
                real_name=real_name,
                status=assigned_status,
                email=email,
                db=session,
                business_role_ids=role_ids or None,
                auth_source=AUTH_SOURCE_OAUTH2,
                commit=False,
            )
        except IntegrityError:
            # 极窄的并发窗口（同名/同邮箱在查询后被抢占）：换带随机后缀的账号名、
            # 放弃邮箱再试一次。邮箱只是可选资料，不能成为首登失败的原因。
            await session.rollback()
            username = await OAuth2LoginService._pick_username(
                session, cfg=cfg, identity=identity, provider=provider, force_suffix=True
            )
            email = None
            try:
                await AuthService.generate_api_key(
                    user_name=username,
                    role="user",
                    real_name=real_name,
                    status=assigned_status,
                    email=None,
                    db=session,
                    business_role_ids=role_ids or None,
                    auth_source=AUTH_SOURCE_OAUTH2,
                    commit=False,
                )
            except IntegrityError as exc:
                await session.rollback()
                raise OAuth2AuthError(
                    "oauth2_provision_failed",
                    user_name=identity.login or identity.email or identity.subject,
                ) from exc

        result = await session.execute(select(User).where(User.user_name == username))
        user = result.scalar_one_or_none()
        if user is None:
            raise OAuth2AuthError(
                "oauth2_provision_failed",
                user_name=identity.login or identity.email or identity.subject,
            )
        return user

    @staticmethod
    async def authenticate_identity(
        session: AsyncSession,
        cfg: OAuth2Config,
        identity: OAuth2Identity,
    ) -> Dict[str, Any]:
        try:
            provider = provider_fingerprint(cfg.authorization_endpoint)
        except ValueError as exc:
            raise OAuth2AuthError("oauth2_not_configured") from exc

        # 1. 已有绑定最优先：绑定的是同一个 IdP + subject，不随用户名/邮箱变化漂移。
        binding = await OAuth2LoginService._find_binding(session, provider, identity.subject)
        if binding is not None:
            user = await session.get(User, binding.user_id)
            if user is not None:
                OAuth2LoginService._raise_for_protected(user)
                OAuth2LoginService._raise_for_status(user)
                binding.last_login_at = datetime.now()
                try:
                    await session.commit()
                except Exception:  # noqa: BLE001
                    await session.rollback()
                    logger.warning("OAuth2 更新绑定登录时间失败", exc_info=True)
                return OAuth2LoginService._user_data(user)
            # 外键级联通常已清掉失效绑定；这里兜底处理被手工破坏的数据。
            await session.delete(binding)
            await session.commit()

        # 2. 首次登录：只按配置的字段匹配已开通账号。
        user = await OAuth2LoginService._match_existing_user(session, cfg, identity)
        if user is not None:
            OAuth2LoginService._raise_for_protected(user)
            OAuth2LoginService._raise_for_status(user)
            if user.two_factor_enabled:
                # 首次绑定延后到平台 2FA 成功之后再提交，避免「2FA 拦住本次登录
                # 但绑定已经落库」留下可持续的身份链接。
                data = OAuth2LoginService._user_data(user)
                data["_oauth2_pending_binding"] = {
                    "provider": provider,
                    "subject": identity.subject,
                }
                return data
            user = await OAuth2LoginService._bind_user(
                session, provider=provider, subject=identity.subject, user=user
            )
            return OAuth2LoginService._user_data(user)

        # 3. 未开通：默认拒绝；只有显式开启自动建号才创建账号。
        if login_claim_is_email(cfg) and not identity.email_verified:
            raise OAuth2AuthError(
                "oauth2_email_not_verified",
                user_name=identity.login or identity.subject,
            )
        if not cfg.auto_provision:
            raise OAuth2AuthError(
                "not_provisioned",
                user_name=identity.login or identity.email or identity.subject,
            )

        user = await OAuth2LoginService._provision_user(
            session, cfg=cfg, identity=identity, provider=provider
        )
        # 建号与绑定在同一事务提交：自动建号初始状态即使为 disabled，
        # 绑定也应落库，管理员启用后同一身份可以直接进入账号恢复流程。
        user = await OAuth2LoginService._bind_user(
            session,
            provider=provider,
            subject=identity.subject,
            user=user,
        )
        OAuth2LoginService._raise_for_protected(user)
        OAuth2LoginService._raise_for_status(user)
        return OAuth2LoginService._user_data(user)

    @staticmethod
    async def finalize_pending_binding(
        session: AsyncSession,
        *,
        user_id: int,
        provider: str,
        subject: str,
    ) -> User:
        """平台 2FA 成功后提交 OAuth2 首次绑定。"""
        user = await session.get(User, user_id)
        if user is None:
            raise OAuth2AuthError("oauth2_provision_failed")
        OAuth2LoginService._raise_for_protected(user)
        OAuth2LoginService._raise_for_status(user)

        existing = await OAuth2LoginService._find_binding(session, provider, subject)
        if existing is not None:
            if existing.user_id != user_id:
                raise OAuth2AuthError("oauth2_account_conflict", user_name=user.user_name)
            existing.last_login_at = datetime.now()
            try:
                await session.commit()
            except Exception:  # noqa: BLE001 - 登录时间写失败不影响本次登录
                await session.rollback()
                logger.warning("OAuth2 更新绑定登录时间失败", exc_info=True)
            return user

        bound_user = await OAuth2LoginService._bind_user(
            session, provider=provider, subject=subject, user=user
        )
        if bound_user.id != user_id:
            raise OAuth2AuthError("oauth2_account_conflict", user_name=user.user_name)
        return bound_user

    @staticmethod
    async def complete_login(
        session: AsyncSession,
        cfg: OAuth2Config,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> Dict[str, Any]:
        access_token = await exchange_code_for_token(
            cfg,
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )
        userinfo = await fetch_userinfo(cfg, access_token)
        identity = build_oauth2_identity(cfg, userinfo)
        return await OAuth2LoginService.authenticate_identity(session, cfg, identity)


__all__ = [
    "OAUTH2_2FA_COOKIE_NAME",
    "OAUTH2_2FA_COOKIE_PATH",
    "OAUTH2_PENDING_CONTEXT_PREFIX",
    "OAUTH2_PENDING_CONTEXT_TTL_SECONDS",
    "OAUTH2_STATE_COOKIE_NAME",
    "OAUTH2_STATE_COOKIE_PATH",
    "OAUTH2_STATE_TTL_SECONDS",
    "OAuth2AuthError",
    "OAuth2Identity",
    "OAuth2LoginService",
    "build_authorization_url",
    "build_oauth2_identity",
    "consume_oauth2_pending_context",
    "consume_oauth2_state",
    "derive_username_candidate",
    "exchange_code_for_token",
    "extract_claim",
    "fetch_userinfo",
    "generate_pkce_pair",
    "is_protected_account",
    "login_claim_is_email",
    "provider_fingerprint",
    "safe_next_path",
    "save_oauth2_state",
    "save_oauth2_pending_context",
]
