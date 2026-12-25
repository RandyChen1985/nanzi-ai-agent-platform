"""模型自定义请求头的校验、密文存储与运行时解析。

模型表单里的「自定义请求头」可以有三类值来源：

* 自己填：固定字符串；
* 上下文：``{user.dept_code}`` 这类占位符，运行时按当前用户展开；
* 凭据：只保存凭据中心里系统共享凭据的 id，运行时通过模型场景解析。

固定值也可能夹带网关令牌，所以整个列表与 MCP ``auth_headers`` 一样以 Fernet
密文保存。列表只存入 ``AIModel.custom_headers``，不新增 SecretBinding：模型本身
就是平台级配置，凭据选择器与 API Key 一样只允许「系统共享 + 模型管理场景」。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.services.ai.model_credential_resolver import resolve_model_credential_value
from app.utils.encryption import get_api_key_manager

logger = logging.getLogger(__name__)

MODEL_CUSTOM_HEADERS_PREFIX = "modelheaders:v1:"

_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
# ``Authorization`` 与 Azure 的 ``api-key`` 由模型 API Key / 凭据自动生成，
# ``Content-Type`` 由各协议（JSON / STT multipart）自行决定；
# 同名自定义头会让鉴权来源不可判定或破坏 multipart 边界，保存时直接拦下。
_RESERVED_HEADER_NAMES = frozenset(
    {
        "authorization",
        "api-key",
        "content-length",
        "content-type",
        # 连接/代理级（hop-by-hop）头与 Host 不能由模型配置写入：
        # httpx 会用它们决定连接复用、代理鉴权与目标虚拟主机；允许自定义
        # 会绕过凭据的 allowed_hosts 校验（把密钥转发到别的 Host）。
        "host",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
MAX_MODEL_CUSTOM_HEADERS = 50


def _entry_to_dict(entry: Any) -> dict[str, Any]:
    if isinstance(entry, Mapping):
        return dict(entry)
    model_dump = getattr(entry, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, Mapping):
            return dict(dumped)
    raise ValueError("自定义请求头必须是由 name / value / credential_id 组成的对象")


def normalize_model_custom_headers(
    value: Any,
    *,
    drop_reserved: bool = False,
) -> list[dict[str, Any]]:
    """校验并归一化自定义请求头列表。

    全空行会被忽略（表单新增后没来得及填的空行不应阻止保存）。有名称的行即使值
    为空也会保留——HTTP 允许空值 Header，是否发送由配置者决定。名称重复、名称非法、
    与内置鉴权头冲突、带控制字符或同时填凭据与固定值一律报错；``drop_reserved=True``
    仅用于读取既有落库记录时的容错，跳过已落库的保留头而不阻断其余合法项。
    """

    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError("custom_headers 必须是数组")

    normalized: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for raw_entry in value:
        if raw_entry is None:
            continue
        entry = _entry_to_dict(raw_entry)
        name = str(entry.get("name") or "").strip()
        raw_value = entry.get("value")
        header_value = "" if raw_value is None else str(raw_value).strip()
        credential_id = str(entry.get("credential_id") or "").strip() or None

        if not name and not header_value and not credential_id:
            continue
        if not name:
            raise ValueError("自定义请求头名称不能为空")
        if not _HEADER_NAME_RE.match(name):
            raise ValueError(f"自定义请求头名称包含非法字符: {name}")
        if name.casefold() in _RESERVED_HEADER_NAMES:
            if drop_reserved:
                logger.warning(
                    "读取已保存模型自定义请求头时跳过平台保留头「%s」",
                    name,
                )
                continue
            raise ValueError(
                f"自定义请求头「{name}」与平台内置协议/鉴权头冲突，请更换名称"
            )
        if credential_id and header_value:
            raise ValueError(
                f"自定义请求头「{name}」已绑定凭据，不能再填写固定值"
            )
        duplicate_key = name.casefold()
        if duplicate_key in seen_names:
            raise ValueError(f"自定义请求头名称重复: {name}")
        seen_names.add(duplicate_key)

        # 复用 MCP 写入口径：校验名称字符、控制字符与 {user.xxx} 占位符写法。
        from app.services.mcp.mcp_auth_policy import validate_mcp_header_pair

        try:
            validate_mcp_header_pair(name, header_value)
        except ValueError as exc:
            message = str(exc).replace("MCP Header", "自定义请求头").replace(
                "MCP header", "自定义请求头"
            )
            raise ValueError(message) from exc

        normalized.append(
            {
                "name": name,
                "value": header_value,
                "credential_id": credential_id,
            }
        )
    if len(normalized) > MAX_MODEL_CUSTOM_HEADERS:
        raise ValueError(
            f"自定义请求头最多 {MAX_MODEL_CUSTOM_HEADERS} 条，请合并或删除多余项"
        )
    return normalized


def encrypt_model_custom_headers(value: Any) -> str | None:
    """把已校验的请求头列表加密为版本化字符串；空列表用 NULL 表示。"""

    normalized = normalize_model_custom_headers(value)
    if not normalized:
        return None
    payload = json.dumps(
        normalized,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    encrypted = get_api_key_manager().encrypt_api_key(payload)
    return f"{MODEL_CUSTOM_HEADERS_PREFIX}{encrypted}"


def decrypt_model_custom_headers(raw: Any) -> list[dict[str, Any]]:
    """解析数据库/接口里的请求头配置；兼容空值与早期明文 JSON。"""

    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, tuple)):
        return normalize_model_custom_headers(raw, drop_reserved=True)
    if not isinstance(raw, str):
        raise ValueError("模型自定义请求头数据格式不正确")

    stored = raw.strip()
    if not stored:
        return []
    if stored.startswith(MODEL_CUSTOM_HEADERS_PREFIX):
        ciphertext = stored[len(MODEL_CUSTOM_HEADERS_PREFIX):]
        try:
            stored = get_api_key_manager().decrypt_api_key(ciphertext)
        except Exception as exc:  # noqa: BLE001 - 保留可读报错，不把异常类型暴露给 API
            raise ValueError(
                "模型自定义请求头密文无法解密，请检查 ENCRYPTION_KEY 或重新保存配置"
            ) from exc
    try:
        parsed = json.loads(stored)
    except (TypeError, ValueError) as exc:
        raise ValueError("模型自定义请求头不是合法的 JSON 数组") from exc
    return normalize_model_custom_headers(parsed, drop_reserved=True)


async def resolve_model_custom_headers(
    entries: Any,
    *,
    target_url: str | None,
    model_ref: str = "",
    session: Any = None,
    user_info: Mapping[str, Any] | None = None,
    expose_credential_name: bool = False,
) -> dict[str, str]:
    """把请求头配置解析为本次真正要发送的 ``{name: value}``。

    上下文占位符与 MCP 同口径：取不到值的 Header 跳过并留告警，不发送占位符原文；
    凭据解析失败则抛 ``ModelCredentialError``，避免悄悄少发一个必填网关令牌。
    ``expose_credential_name`` 仅模型管理端测试表单显式开启；运行时默认隐藏凭据名称。
    """

    if isinstance(entries, str):
        normalized = decrypt_model_custom_headers(entries)
    elif entries is not None and isinstance(entries, Sequence) and not isinstance(entries, (bytes, bytearray)):
        normalized = normalize_model_custom_headers(entries)
    elif entries is None:
        normalized = []
    else:
        # 正常运行时它是 TEXT/None；兼容旧测试里用 MagicMock 代替模型对象的情况。
        logger.warning("模型自定义请求头数据格式不正确，已忽略")
        normalized = []
    if not normalized:
        return {}

    from app.services.mcp.mcp_auth_policy import (
        apply_header_context_params,
        encode_header_value,
        header_value_is_sendable,
    )

    context_values: dict[str, str] = {}
    credential_values: dict[str, str] = {}
    credential_secret_candidates: list[str] = []
    for entry in normalized:
        name = entry["name"]
        credential_id = entry.get("credential_id")
        if credential_id:
            plaintext = await resolve_model_credential_value(
                str(credential_id),
                session=session,
                target_url=target_url,
                model_ref=model_ref,
                slot=f"header:{name}",
                expose_credential_name=expose_credential_name,
            )
            if any(char in plaintext for char in ("\r", "\n", "\x00")):
                raise ValueError(
                    f"自定义请求头「{name}」的凭据值包含非法控制字符"
                )
            encoded = (
                plaintext
                if header_value_is_sendable(plaintext)
                else encode_header_value(plaintext)
            )
            credential_values[name] = encoded
            credential_secret_candidates.append(plaintext)
            if encoded != plaintext:
                credential_secret_candidates.append(encoded)
        else:
            context_values[name] = entry.get("value") or ""

    # 上下文只用于「自己填/上下文」的行；先展开后合并凭据值，避免凭据内容里的
    # 花括号被当作用户占位符二次解释。
    resolved = apply_header_context_params(
        context_values,
        user_info=user_info,
        server_name=f"model:{model_ref}" if model_ref else "model",
        allow_context_fallback=True,
    )
    resolved.update(credential_values)
    # 只对凭据中心解出的真实密文注册脱敏；普通静态路由头（如 X-Env: production、
    # X-Tenant: enterprise、HTTP-Referer）若无差别注入全请求脱敏器，会把同请求的工具
    # 输出与审计正文误打码成 ***。
    if credential_secret_candidates:
        try:
            from app.services.secrets.redact import register_injected

            for secret_val in credential_secret_candidates:
                register_injected(secret_val)
        except Exception:  # noqa: BLE001 - 脱敏注册是旁路，不阻断主链
            pass
    return resolved


def merge_headers_preserving_builtin(
    custom_headers: Mapping[str, str] | None,
    builtin_headers: Mapping[str, str],
    *,
    blocked_names: frozenset[str] = _RESERVED_HEADER_NAMES,
) -> dict[str, str]:
    """合并自定义请求头与平台内置头：过滤保留头并以大小写不敏感方式让内置头兜底生效。"""
    merged: dict[str, str] = {}
    builtin_keys_lower = {k.casefold() for k in builtin_headers}
    blocked_lower = {k.casefold() for k in blocked_names}
    if custom_headers:
        for key, value in custom_headers.items():
            key_str = str(key)
            lowered = key_str.casefold()
            if lowered in blocked_lower or lowered in builtin_keys_lower:
                continue
            merged[key_str] = str(value)
    for key, value in builtin_headers.items():
        merged[str(key)] = str(value)
    return merged


def extract_model_custom_header_credential_ids(raw: Any) -> set[str]:
    """提取模型自定义请求头里引用的所有凭据 id；损坏密文返回空集合不抛错。"""
    try:
        entries = decrypt_model_custom_headers(raw)
    except ValueError:
        return set()
    return {
        str(entry.get("credential_id") or "").strip()
        for entry in entries
        if str(entry.get("credential_id") or "").strip()
    }


def model_custom_headers_configured(raw: Any) -> bool:
    """列表等只读视图用：不暴露内容，只说明是否配置过。"""
    try:
        return bool(decrypt_model_custom_headers(raw))
    except ValueError:
        # 密文损坏也代表「库里配置过」，不能让界面误以为空白而让用户覆盖掉。
        return bool(str(raw or "").strip() not in {"", "[]", "null", "None"})
