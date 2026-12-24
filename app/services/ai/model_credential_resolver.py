"""模型 API Key 的「凭据引用」解析入口。

模型注册表新增可空列 ``ai_models.api_key_credential_id``：有这个值时就只从
凭据中心解析当前值，没有时才沿用旧的 ``ai_model.api_key`` 解密路径。

**解析失败必须抛错，不能回落手填的 api_key。** 否则一条被停用的凭据会把模型
悄悄切回一把旧 Key（或系统默认 Key），界面上还显示「引用凭据成功」——排查时
非常难发现。调用方（模型测试、模型发现、运行时）都应把 ``ModelCredentialError``
当作配置错误处理。

不按调用者再做一次 SecretGrant 检查：模型是平台级资源，保存模型凭据引用的是
有 ``element:system:config_save`` 权限的操作者；模型管理的选择器
（``GET /models/credential-options``）只列「系统共享 + 启用 model 场景」的可用
凭据。管理员把这样的凭据引用到模型上，就表示这个模型的所有调用都可以用这条
凭据。场景校验仍在这一层做（防绕过保存接口）。

异常沿用 ``app.utils.model_credentials.ModelCredentialError``：手填 Key 密文解
不开时会抛同一个类，调用方一个 ``except ModelCredentialError`` 就能同时兜住
「凭据不可用」与「手填 Key 解不开」，不会因为异常类不同漏成 500。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from app.services.secrets.policy import (
    DENY_DISABLED,
    DENY_EXPIRED,
    DENY_HOST,
    DENY_NOT_FOUND,
    DENY_SCENARIO,
    SCENE_MODEL,
    SCOPE_SYSTEM,
    TYPE_CREDENTIAL,
    _is_external_host,
    host_allowed,
    normalize_host,
)
from app.utils.model_credentials import ModelCredentialError, decrypt_model_api_key
from app.utils.model_providers import resolve_effective_base_url_for_model

logger = logging.getLogger(__name__)


def _as_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    """把 aware datetime 折成 naive UTC，和库里其它过期时间同一口径。"""

    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _secret_is_live(secret, now: Optional[datetime] = None) -> bool:
    """凭据是否仍在有效期；含轮换双写窗口（与凭据中心 ``is_live`` 同口径）。"""

    now = now or datetime.utcnow()
    expires_at = _as_naive_utc(getattr(secret, "expires_at", None))
    if expires_at is None or expires_at > now:
        return True
    previous_expires_at = _as_naive_utc(getattr(secret, "previous_expires_at", None))
    return previous_expires_at is not None and previous_expires_at > now


def _model_credential_issue_with_code(
    secret,
    *,
    target_url: Optional[str] = None,
    allow_external_host: bool = True,
    check_host: bool = False,
) -> tuple[Optional[str], str]:
    """返回 ``(可读原因, 审计结果码)``；可用时返回 ``(None, 'success')``。"""

    if secret is None:
        return "已删除或不存在", DENY_NOT_FOUND
    if str(getattr(secret, "owner_scope", "") or "") != SCOPE_SYSTEM:
        return "不是系统共享凭据，不能用于模型", DENY_SCENARIO
    if str(getattr(secret, "status", "") or "") != "active":
        return "已停用", DENY_DISABLED
    if not _secret_is_live(secret):
        return "已过期", DENY_EXPIRED
    if str(getattr(secret, "secret_type", "") or "") != TYPE_CREDENTIAL:
        return "不是凭据类型（模型只能用不可读的凭据）", DENY_SCENARIO
    value_format = str(getattr(secret, "value_format", "text") or "text")
    if value_format != "text":
        return "不是单值凭据（结构化凭据需先拆出单个字段）", DENY_SCENARIO
    if SCENE_MODEL not in (getattr(secret, "allowed_scenarios", None) or []):
        return "未启用「模型管理」场景", DENY_SCENARIO
    if check_host or target_url:
        target_host = normalize_host(target_url)
        if not target_host:
            return "未确定请求目标地址，无法校验凭据允许域名白名单", DENY_HOST
        if not allow_external_host and _is_external_host(target_host):
            return f"平台已禁止向外部域名 {target_host} 发送凭据", DENY_HOST
        allowed_hosts = list(getattr(secret, "allowed_hosts", None) or ())
        if not host_allowed(target_host, allowed_hosts):
            if not allowed_hosts:
                return (
                    f"目标域名 {target_host} 不在凭据允许域名白名单内"
                    "（当前仅允许平台内部地址，请在凭据中心配置允许域名）",
                    DENY_HOST,
                )
            return f"目标域名 {target_host} 不在凭据允许域名白名单内", DENY_HOST
    if not _pick_ciphertext(secret):
        return "没有可用的值", DENY_EXPIRED
    return None, "success"


def model_credential_issue(
    secret,
    *,
    target_url: Optional[str] = None,
    allow_external_host: bool = True,
    check_host: bool = False,
) -> Optional[str]:
    """返回凭据不可用于模型的原因；可用时返回 ``None``。

    只做判定，不解密值。传入 ``target_url`` 或 ``check_host=True`` 时同步按 ``allowed_hosts``
    与平台外部域名策略判定，防止把凭据明文带到未授权域名或空目标绕过校验。
    """

    issue, _ = _model_credential_issue_with_code(
        secret,
        target_url=target_url,
        allow_external_host=allow_external_host,
        check_host=check_host,
    )
    return issue


def describe_model_credential(
    secret,
    *,
    target_url: Optional[str] = None,
    allow_external_host: bool = True,
    check_host: bool = False,
) -> dict:
    """模型列表/详情响应里的凭据元信息（不含值，也不含掩码之外的任何内容）。"""

    name = getattr(secret, "name", None) if secret is not None else None
    issue = model_credential_issue(
        secret,
        target_url=target_url,
        allow_external_host=allow_external_host,
        check_host=check_host,
    )
    return {
        "name": name,
        "status": "active" if issue is None else "unavailable",
        "reason": issue,
    }


def _pick_ciphertext(secret, now: Optional[datetime] = None) -> Optional[str]:
    """选本轮要解密的密文：新值过期时退回仍在双写窗口里的旧值。

    与 ``SecretResolver._pick_ciphertext`` 同一顺序；显式处理「两条都过期」返回
    ``None``（那边最后会兜底返回 ``value_encrypted``，再被上层有效期判定拒绝）。
    """

    now = now or datetime.utcnow()
    expires_at = _as_naive_utc(getattr(secret, "expires_at", None))
    current = str(getattr(secret, "value_encrypted", "") or "")
    if current and (expires_at is None or expires_at > now):
        return current
    previous = str(getattr(secret, "previous_value_encrypted", "") or "")
    previous_expires_at = _as_naive_utc(getattr(secret, "previous_expires_at", None))
    if previous and (previous_expires_at is None or previous_expires_at > now):
        return previous
    return None


def _decrypt_ciphertext(ciphertext: str) -> str:
    """独立一层便于单测；真正用平台 Fernet 密钥解密。"""

    from app.utils.encryption import get_api_key_manager

    return get_api_key_manager().decrypt_api_key(ciphertext)


async def _read_allow_external_host() -> bool:
    """读取平台外部域名开关（secret_policy_allow_external_host），与 SecretResolver 同口径（异常 fail-closed）。"""

    try:
        from app.services.secrets.resolver import SecretResolver

        _, platform_external, _ = await SecretResolver._platform_flags()
        return bool(platform_external)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[ModelCredential] 读取平台外部域名策略失败，按最严格策略拒绝外部域名: %s", exc)
        return False


async def _record_model_credential_usage(
    secret,
    *,
    credential_id: str,
    target_url: Optional[str],
    model_ref: str,
    result: str,
    session=None,
    slot: str = "api_key",
) -> None:
    """尽力写一条模型凭据使用流水到 sys_secret_usage_logs，绝不阻断调用主链。"""

    # 离线单测传入的轻量 fake session 不触碰真实数据库
    if session is not None and not hasattr(session, "bind") and not hasattr(session, "begin_nested"):
        return
    try:
        from app.core.orm import AsyncSessionLocal
        from app.models.secret import SecretUsageLog

        async with AsyncSessionLocal() as log_session:
            log_session.add(
                SecretUsageLog(
                    id=str(uuid.uuid4()),
                    secret_id=str(getattr(secret, "id", None) or credential_id or "") or None,
                    secret_key_snapshot=getattr(secret, "secret_key", None) if secret is not None else None,
                    owner_scope=getattr(secret, "owner_scope", None) if secret is not None else SCOPE_SYSTEM,
                    scene=SCENE_MODEL,
                    consumer_type="model",
                    consumer_id=str(model_ref or "")[:160] or None,
                    slot=str(slot or "api_key")[:128],
                    target_host=normalize_host(target_url) or None,
                    result=result,
                )
            )
            await log_session.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[ModelCredential] 写使用流水跳过 credential=%s: %s", credential_id, exc)


async def _load_secret(credential_id: str, session=None):
    """取凭据行；未传 session 时开一个短连接（运行时/后台调用点用）。"""

    from app.models.secret import UserSecret

    if session is not None:
        return await session.get(UserSecret, credential_id)
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as own_session:
        return await own_session.get(UserSecret, credential_id)


async def get_system_llm_base_url() -> str:
    """读取系统级 LLM 底座地址（DB → env），供凭据目标地址判定共用。"""
    try:
        from app.services.config_service import ConfigService

        configured = str(await ConfigService.get("llm_base_url") or "").strip()
        if configured:
            return configured
    except Exception:
        pass
    try:
        from app.core.config import settings

        return str(getattr(settings, "LLM_BASE_URL", None) or "").strip()
    except Exception:
        return ""


async def get_embedding_legacy_fallback_base_url() -> str:
    """Embedding 非 strict 路径的全局 fallback：``embed_api_url → llm_base_url``。

    仅当 ``embed_source`` 为空（存量兼容模式）时生效；显式 registry/manual 不使用。
    与 EmbeddingClient._resolve_credentials + resolve_registry_connection 的顺序保持一致。
    """
    try:
        from app.services.config_service import ConfigService

        source = str(await ConfigService.get("embed_source") or "").strip().lower()
        if source:
            return ""
        fallback = str(await ConfigService.get("embed_api_url") or "").strip()
        if fallback:
            return fallback
        return str(await ConfigService.get("llm_base_url") or "").strip()
    except Exception:
        return ""


async def resolve_effective_model_base_url(model) -> str | None:
    """按模型类型解析实际会请求的 base URL。"""
    configured_url = str(getattr(model, "api_base_url", None) or "").strip()
    if configured_url:
        return configured_url
    system_base_url = await get_system_llm_base_url()
    embedding_fallback_url = await get_embedding_legacy_fallback_base_url()
    return resolve_effective_base_url_for_model(
        getattr(model, "type", None),
        getattr(model, "provider", None),
        configured_url,
        system_base_url,
        embedding_fallback_url=embedding_fallback_url,
    )


async def resolve_model_credential_value(
    credential_id: str,
    *,
    session=None,
    target_url: Optional[str] = None,
    allow_external_host: Optional[bool] = None,
    check_host: bool = True,
    model_ref: str = "",
    expose_credential_name: bool = True,
    slot: str = "api_key",
) -> str:
    """按凭据 id 解析模型可用的 API Key；不可用、缺少目标地址或目标域名不合规就抛 ``ModelCredentialError``。"""

    cid = str(credential_id or "").strip()
    if not cid:
        raise ModelCredentialError("未选择用于模型的凭据")

    secret = await _load_secret(cid, session)
    target_host = normalize_host(target_url)
    effective_allow_external = (
        await _read_allow_external_host()
        if ((check_host or target_url) and target_host and _is_external_host(target_host) and allow_external_host is None)
        else (True if allow_external_host is None else bool(allow_external_host))
    )
    issue, result_code = _model_credential_issue_with_code(
        secret,
        target_url=target_url,
        allow_external_host=effective_allow_external,
        check_host=check_host,
    )
    if issue:
        await _record_model_credential_usage(
            secret,
            credential_id=cid,
            target_url=target_url,
            model_ref=model_ref,
            result=result_code,
            session=session,
            slot=slot,
        )
        if expose_credential_name:
            name = str(getattr(secret, "name", "") or "").strip() if secret is not None else ""
            prefix = f"凭据「{name}」" if name else "所选凭据"
            raise ModelCredentialError(f"{prefix}{issue}，请到模型管理重新选择")
        raise ModelCredentialError(f"模型引用的系统凭据不可用（{issue}），请联系管理员在模型管理检查")

    now = datetime.utcnow()
    ciphertext = _pick_ciphertext(secret, now)
    if not ciphertext:
        await _record_model_credential_usage(
            secret,
            credential_id=cid,
            target_url=target_url,
            model_ref=model_ref,
            result=DENY_EXPIRED,
            session=session,
            slot=slot,
        )
        if expose_credential_name:
            name = str(getattr(secret, "name", "") or "").strip()
            raise ModelCredentialError(f"凭据「{name}」没有可用的值，请到凭据中心轮换后再试")
        raise ModelCredentialError("模型引用的系统凭据没有可用的值，请联系管理员在凭据中心轮换")

    name = str(getattr(secret, "name", "") or "").strip()
    try:
        plaintext = _decrypt_ciphertext(ciphertext)
    except Exception as exc:  # noqa: BLE001 - 明文可能因 ENCRYPTION_KEY 变更解不开
        logger.warning(
            "[ModelCredential] 解密失败 credential=%s name=%s: %s",
            cid,
            name,
            exc,
        )
        if expose_credential_name:
            raise ModelCredentialError(
                f"凭据「{name}」解密失败，请检查 ENCRYPTION_KEY 或重新录入凭据"
            ) from exc
        raise ModelCredentialError("模型引用的系统凭据解密失败，请联系管理员检查配置") from exc

    plaintext = str(plaintext or "").strip()
    if not plaintext:
        if expose_credential_name:
            raise ModelCredentialError(f"凭据「{name}」没有可用的值，请到凭据中心轮换后再试")
        raise ModelCredentialError("模型引用的系统凭据没有可用的值，请联系管理员在凭据中心轮换")

    await _record_model_credential_usage(
        secret,
        credential_id=cid,
        target_url=target_url,
        model_ref=model_ref,
        result="success",
        session=session,
        slot=slot,
    )
    return plaintext


async def resolve_model_api_key(
    model,
    *,
    session=None,
    target_url: Optional[str] = None,
    allow_external_host: Optional[bool] = None,
    expose_credential_name: bool = True,
) -> Optional[str]:
    """解析模型实际使用的 API Key。

    唯一优先级：有 ``api_key_credential_id`` 就只解析凭据（失败抛错，不回退到
    ``api_key``）；否则沿用旧的 ``decrypt_model_api_key(model.api_key)``。
    未显式传入 ``target_url`` 时自动按模型 provider 与 api_base_url 推导目标地址校验 ``allowed_hosts``。
    """

    credential_id = str(getattr(model, "api_key_credential_id", "") or "").strip()
    if credential_id:
        effective_url = str(target_url or "").strip()
        if not effective_url:
            effective_url = await resolve_effective_model_base_url(model) or ""
        model_ref = str(getattr(model, "model_id", None) or getattr(model, "id", None) or "")
        return await resolve_model_credential_value(
            credential_id,
            session=session,
            target_url=effective_url or None,
            allow_external_host=allow_external_host,
            check_host=True,
            model_ref=model_ref,
            expose_credential_name=expose_credential_name,
        )
    return decrypt_model_api_key(getattr(model, "api_key", None))
