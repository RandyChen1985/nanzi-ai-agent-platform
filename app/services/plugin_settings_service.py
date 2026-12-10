"""插件配置读写、状态推导、运行时解析、探测。"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_settings import AIPluginSetting
from app.plugins.ecology10.call_log_context import skip_call_log
from app.plugins.runtime.registry import get_plugin_meta, list_plugin_metas
from app.utils.encryption import APIKeyManager

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = ("base_url", "app_key", "corpid")


@dataclass
class RuntimeConfig:
    plugin_key: str
    base_url: str
    app_key: str
    app_secret: str
    corpid: str
    source: str  # db | env
    # E10 默认操作人（数字 ID）；DB 列已存在，模型未定义，构造时用 getattr 取
    default_userid: str = ""


def _encrypt(secret: str) -> str:
    return APIKeyManager().encrypt_api_key(secret)


def _decrypt(cipher: str) -> str:
    return APIKeyManager().decrypt_api_key(cipher)


def secret_configured(row: AIPluginSetting | None) -> bool:
    return bool(row and (row.app_secret_encrypted or "").strip())


def is_db_configured(row: AIPluginSetting | None) -> bool:
    if row is None:
        return False
    if not all(str(getattr(row, f) or "").strip() for f in REQUIRED_FIELDS):
        return False
    return secret_configured(row)


def derive_status(row: AIPluginSetting | None) -> str:
    """未配置 | 已停用 | 已启用"""
    if not is_db_configured(row):
        return "未配置"
    if not row.enabled:
        return "已停用"
    return "已启用"


def env_fallback_available(plugin_key: str) -> bool:
    if plugin_key != "ecology10":
        return False
    return all(
        [
            (os.getenv("ECOLOGY10_BASE_URL") or os.getenv("WEAVER_OPENAPI_BASE_URL") or "").strip(),
            (os.getenv("ECOLOGY10_APP_KEY") or os.getenv("WEAVER_APP_KEY") or "").strip(),
            (os.getenv("ECOLOGY10_APP_SECRET") or os.getenv("WEAVER_APP_SECRET") or "").strip(),
            (os.getenv("ECOLOGY10_CORPID") or os.getenv("WEAVER_CORPID") or "").strip(),
        ]
    )


async def get_setting(db: AsyncSession, plugin_key: str) -> AIPluginSetting | None:
    return (
        await db.execute(
            select(AIPluginSetting).where(AIPluginSetting.plugin_key == plugin_key)
        )
    ).scalar_one_or_none()


def default_capabilities(plugin_key: str) -> list[dict[str, str]]:
    meta = get_plugin_meta(plugin_key)
    if meta is None:
        return []
    return [
        {
            "module": c.module,
            "name": c.name,
            "method": c.method,
            "path": c.path,
        }
        for c in meta.capabilities
    ]


def normalize_capabilities(raw: Any) -> list[dict[str, str]]:
    if raw is None:
        raise ValueError("能力清单不能为空对象，请传数组")
    if not isinstance(raw, list):
        raise ValueError("能力清单必须是数组")
    out: list[dict[str, str]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"第 {idx + 1} 条能力必须是对象")
        module = str(item.get("module") or "").strip()
        name = str(item.get("name") or "").strip()
        method = str(item.get("method") or "").strip().upper()
        path = str(item.get("path") or "").strip()
        if not module or not name or not method or not path:
            raise ValueError(f"第 {idx + 1} 条能力需填写模块、名称、方法、路径")
        if method not in {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"}:
            raise ValueError(f"第 {idx + 1} 条能力方法不支持：{method}")
        out.append(
            {"module": module, "name": name, "method": method, "path": path}
        )
    return out


def resolve_capabilities(
    plugin_key: str, row: AIPluginSetting | None
) -> tuple[list[dict[str, str]], bool]:
    """返回 (capabilities, customized)。customized=True 表示库内有定制清单。"""
    if row is not None and row.capabilities_json is not None:
        raw = row.capabilities_json
        if isinstance(raw, list):
            try:
                return normalize_capabilities(raw), True
            except ValueError:
                return default_capabilities(plugin_key), True
        return default_capabilities(plugin_key), True
    return default_capabilities(plugin_key), False


def default_open_permissions(plugin_key: str) -> list[dict[str, str]]:
    meta = get_plugin_meta(plugin_key)
    if meta is None:
        return []
    return [
        {
            "module": c.module,
            "name": c.name,
            "method": c.method,
            "path": c.path,
        }
        for c in meta.open_permissions
    ]


def resolve_open_permissions(
    plugin_key: str, row: AIPluginSetting | None
) -> tuple[list[dict[str, str]], bool]:
    """返回 (open_permissions, customized)。customized=True 表示库内有定制清单。"""
    if row is not None and row.open_permissions_json is not None:
        raw = row.open_permissions_json
        if isinstance(raw, list):
            try:
                return normalize_capabilities(raw), True
            except ValueError:
                return default_open_permissions(plugin_key), True
        return default_open_permissions(plugin_key), True
    return default_open_permissions(plugin_key), False


async def upsert_setting(
    db: AsyncSession,
    plugin_key: str,
    *,
    enabled: bool | None = None,
    base_url: str | None = None,
    app_key: str | None = None,
    corpid: str | None = None,
    app_secret: str | None = None,
    capabilities: list[dict[str, Any]] | None = None,
    reset_capabilities: bool = False,
    open_permissions: list[dict[str, Any]] | None = None,
    reset_open_permissions: bool = False,
    updated_by: str | None = None,
) -> AIPluginSetting:
    row = await get_setting(db, plugin_key)
    if row is None:
        row = AIPluginSetting(plugin_key=plugin_key, enabled=False)
        db.add(row)

    if enabled is not None:
        row.enabled = bool(enabled)
    if base_url is not None:
        row.base_url = (base_url or "").strip().rstrip("/") or None
    if app_key is not None:
        row.app_key = (app_key or "").strip() or None
    if corpid is not None:
        row.corpid = (corpid or "").strip() or None
    if app_secret is not None and str(app_secret).strip():
        row.app_secret_encrypted = _encrypt(str(app_secret).strip())
    if reset_capabilities:
        row.capabilities_json = None
    elif capabilities is not None:
        row.capabilities_json = normalize_capabilities(capabilities)
    if reset_open_permissions:
        row.open_permissions_json = None
    elif open_permissions is not None:
        row.open_permissions_json = normalize_capabilities(open_permissions)
    if updated_by is not None:
        row.updated_by = (updated_by or "")[:128] or None
    row.updated_at = datetime.utcnow()

    if row.enabled and not is_db_configured(row):
        raise ValueError("请先填齐基址、应用标识、公司 ID 和应用密钥，再启用插件")

    await db.commit()
    await db.refresh(row)
    return row


class PluginNotEnabledError(RuntimeError):
    """业务侧未启用/未配置插件。"""


async def require_runtime_config(
    db: AsyncSession, plugin_key: str = "ecology10"
) -> RuntimeConfig:
    cfg = await resolve_runtime_config(db, plugin_key)
    if cfg is None:
        raise PluginNotEnabledError(
            "请到「智能体开发平台 → 插件管理」启用并配置该插件后再调用"
        )
    return cfg


async def resolve_runtime_config(
    db: AsyncSession, plugin_key: str
) -> RuntimeConfig | None:
    row = await get_setting(db, plugin_key)
    if row is not None and row.enabled and is_db_configured(row):
        return RuntimeConfig(
            plugin_key=plugin_key,
            base_url=str(row.base_url).rstrip("/"),
            app_key=str(row.app_key),
            app_secret=_decrypt(str(row.app_secret_encrypted)),
            corpid=str(row.corpid),
            source="db",
            default_userid=str(getattr(row, "default_userid", "") or "").strip(),
        )
    if env_fallback_available(plugin_key):
        return RuntimeConfig(
            plugin_key=plugin_key,
            base_url=(
                os.getenv("ECOLOGY10_BASE_URL") or os.getenv("WEAVER_OPENAPI_BASE_URL") or ""
            )
            .strip()
            .rstrip("/"),
            app_key=(
                os.getenv("ECOLOGY10_APP_KEY") or os.getenv("WEAVER_APP_KEY") or ""
            ).strip(),
            app_secret=(
                os.getenv("ECOLOGY10_APP_SECRET") or os.getenv("WEAVER_APP_SECRET") or ""
            ).strip(),
            corpid=(
                os.getenv("ECOLOGY10_CORPID") or os.getenv("WEAVER_CORPID") or ""
            ).strip(),
            source="env",
            default_userid=(os.getenv("ECOLOGY10_DEFAULT_USERID") or "").strip(),
        )
    return None


def serialize_setting(
    plugin_key: str,
    row: AIPluginSetting | None,
    *,
    include_capabilities: bool = True,
) -> dict[str, Any]:
    meta = get_plugin_meta(plugin_key)
    status = derive_status(row)
    probe_failed = bool(row and row.last_probe_ok is False)
    env_hint = (not is_db_configured(row)) and env_fallback_available(plugin_key)
    payload: dict[str, Any] = {
        "key": plugin_key,
        "display_name": meta.display_name if meta else plugin_key,
        "summary": meta.summary if meta else "",
        "enabled": bool(row.enabled) if row else False,
        "base_url": row.base_url if row else None,
        "app_key": row.app_key if row else None,
        "corpid": row.corpid if row else None,
        "secret_configured": secret_configured(row),
        "status": status,
        "probe_failed": probe_failed,
        "env_fallback_hint": env_hint,
        "last_probe_at": row.last_probe_at.isoformat() if row and row.last_probe_at else None,
        "last_probe_ok": row.last_probe_ok if row else None,
        "last_probe_message": row.last_probe_message if row else None,
        "updated_by": row.updated_by if row else None,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }
    if include_capabilities:
        caps, customized = resolve_capabilities(plugin_key, row)
        payload["capabilities"] = caps
        payload["capabilities_customized"] = customized
        perms, perms_customized = resolve_open_permissions(plugin_key, row)
        payload["open_permissions"] = perms
        payload["open_permissions_customized"] = perms_customized
    return payload


async def list_plugins_for_portal(db: AsyncSession) -> list[dict[str, Any]]:
    import app.plugins.ecology10.plugin as eco  # noqa: F401 — ensure register

    eco.ensure_registered()
    items = []
    for meta in list_plugin_metas():
        row = await get_setting(db, meta.key)
        items.append(serialize_setting(meta.key, row, include_capabilities=False))
    return items


async def record_probe_result(
    db: AsyncSession,
    plugin_key: str,
    *,
    ok: bool,
    message: str,
) -> AIPluginSetting:
    row = await get_setting(db, plugin_key)
    if row is None:
        row = AIPluginSetting(plugin_key=plugin_key, enabled=False)
        db.add(row)
    row.last_probe_at = datetime.utcnow()
    row.last_probe_ok = bool(ok)
    row.last_probe_message = (message or "")[:512]
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return row


async def probe_plugin(db: AsyncSession, plugin_key: str) -> dict[str, Any]:
    if plugin_key != "ecology10":
        raise ValueError(f"暂不支持探测插件：{plugin_key}")

    row = await get_setting(db, plugin_key)
    if not is_db_configured(row):
        await record_probe_result(db, plugin_key, ok=False, message="请先保存完整配置")
        return {
            "ok": False,
            "message": "请先保存完整配置后再测试连接",
            "setting": serialize_setting(plugin_key, await get_setting(db, plugin_key)),
        }

    assert row is not None
    from app.plugins.ecology10.pojo.auth.params.AccessTokenParam import AccessTokenParam
    from app.plugins.ecology10.pojo.auth.params.CodeParam import CodeParam
    from app.plugins.ecology10.service.AuthService import AuthService

    host = str(row.base_url).rstrip("/")
    secret = _decrypt(str(row.app_secret_encrypted))
    try:
        with skip_call_log():
            code = await AuthService.getAuthCode(
                CodeParam(
                    corpId=str(row.corpid),
                    responseType="code",
                    state="plugin-probe",
                ),
                host,
            )
            auth_code = getattr(code, "code", None) or getattr(code, "msg", None)
            if not auth_code:
                # 有的环境 MessageResult 把 code 放在不同字段；尽量读常见属性
                data = code.model_dump() if hasattr(code, "model_dump") else {}
                auth_code = data.get("code") or data.get("data")
            if not auth_code:
                raise RuntimeError("换取授权码失败：返回中没有 code")
            token = await AuthService.getAuthAccessToken(
                AccessTokenParam(
                    appKey=str(row.app_key),
                    appSecret=secret,
                    grantType="authorization_code",
                    code=str(auth_code),
                ),
                host,
            )
            token_val = getattr(token, "accessToken", None) or getattr(
                token, "access_token", None
            ) or getattr(token, "acessToken", None)
            if not token_val:
                data = token.model_dump() if hasattr(token, "model_dump") else {}
                token_val = (
                    data.get("accessToken")
                    or data.get("access_token")
                    or data.get("acessToken")
                )
            if not token_val:
                err = getattr(token, "errmsg", None) or getattr(token, "msg", None)
                raise RuntimeError(
                    f"换取 access_token 失败：{err or '返回中没有令牌'}"
                )
        message = "连接成功，已取得访问令牌"
        row = await record_probe_result(db, plugin_key, ok=True, message=message)
        return {
            "ok": True,
            "message": message,
            "setting": serialize_setting(plugin_key, row),
        }
    except Exception as exc:  # noqa: BLE001 — 探测要给人话
        brief = str(exc).split("\n", 1)[0].strip()
        message = f"连接失败：{brief}"
        logger.info("plugin probe failed key=%s err=%s", plugin_key, exc)
        row = await record_probe_result(db, plugin_key, ok=False, message=message[:512])
        return {
            "ok": False,
            "message": message[:512],
            "setting": serialize_setting(plugin_key, row),
        }
