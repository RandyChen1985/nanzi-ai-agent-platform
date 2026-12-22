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
from datetime import datetime, timezone
from typing import Optional

from app.services.secrets.policy import SCENE_MODEL, SCOPE_SYSTEM, TYPE_CREDENTIAL
from app.utils.model_credentials import ModelCredentialError, decrypt_model_api_key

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


def model_credential_issue(secret) -> Optional[str]:
    """返回凭据不可用于模型的原因；可用时返回 ``None``。

    只做判定，不解密值。所有文案都直接进模型编辑页/测试失败的「读取配置」步骤。
    """

    if secret is None:
        return "已删除或不存在"
    if str(getattr(secret, "owner_scope", "") or "") != SCOPE_SYSTEM:
        return "不是系统共享凭据，不能用于模型"
    if str(getattr(secret, "status", "") or "") != "active":
        return "已停用"
    if not _secret_is_live(secret):
        return "已过期"
    if str(getattr(secret, "secret_type", "") or "") != TYPE_CREDENTIAL:
        return "不是凭据类型（模型只能用不可读的凭据）"
    value_format = str(getattr(secret, "value_format", "text") or "text")
    if value_format != "text":
        return "不是单值凭据（结构化凭据需先拆出单个字段）"
    if SCENE_MODEL not in (getattr(secret, "allowed_scenarios", None) or []):
        return "未启用「模型管理」场景"
    if not _pick_ciphertext(secret):
        return "没有可用的值"
    return None


def describe_model_credential(secret) -> dict:
    """模型列表/详情响应里的凭据元信息（不含值，也不含掩码之外的任何内容）。"""

    name = getattr(secret, "name", None) if secret is not None else None
    issue = model_credential_issue(secret)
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


async def _load_secret(credential_id: str, session=None):
    """取凭据行；未传 session 时开一个短连接（运行时/后台调用点用）。"""

    from app.models.secret import UserSecret

    if session is not None:
        return await session.get(UserSecret, credential_id)
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as own_session:
        return await own_session.get(UserSecret, credential_id)


async def resolve_model_credential_value(
    credential_id: str,
    *,
    session=None,
) -> str:
    """按凭据 id 解析模型可用的 API Key；不可用就抛 ``ModelCredentialError``。"""

    cid = str(credential_id or "").strip()
    if not cid:
        raise ModelCredentialError("未选择用于模型的凭据")

    secret = await _load_secret(cid, session)
    issue = model_credential_issue(secret)
    if issue:
        name = str(getattr(secret, "name", "") or "").strip() if secret is not None else ""
        prefix = f"凭据「{name}」" if name else "所选凭据"
        raise ModelCredentialError(f"{prefix}{issue}，请到模型管理重新选择")

    now = datetime.utcnow()
    ciphertext = _pick_ciphertext(secret, now)
    if not ciphertext:
        name = str(getattr(secret, "name", "") or "").strip()
        raise ModelCredentialError(f"凭据「{name}」没有可用的值，请到凭据中心轮换后再试")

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
        raise ModelCredentialError(
            f"凭据「{name}」解密失败，请检查 ENCRYPTION_KEY 或重新录入凭据"
        ) from exc

    plaintext = str(plaintext or "").strip()
    if not plaintext:
        raise ModelCredentialError(f"凭据「{name}」没有可用的值，请到凭据中心轮换后再试")
    return plaintext


async def resolve_model_api_key(model, *, session=None) -> Optional[str]:
    """解析模型实际使用的 API Key。

    唯一优先级：有 ``api_key_credential_id`` 就只解析凭据（失败抛错，不回退到
    ``api_key``）；否则沿用旧的 ``decrypt_model_api_key(model.api_key)``。
    """

    credential_id = str(getattr(model, "api_key_credential_id", "") or "").strip()
    if credential_id:
        return await resolve_model_credential_value(credential_id, session=session)
    return decrypt_model_api_key(getattr(model, "api_key", None))
