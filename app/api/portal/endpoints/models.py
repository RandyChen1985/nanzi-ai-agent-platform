import json
import logging
import time

from fastapi import APIRouter, Depends, HTTPException
from typing import Any, List, Dict, Optional
from urllib.parse import urlparse, urlsplit, urlunsplit
import httpx
from sqlalchemy import Boolean, Column, MetaData, String, Table, Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.dependencies import require_admin, get_current_user, require_permission
from app.core.orm import get_db_session
from app.models.ai_model import AIModel
from app.models.agent import AIAgent, AIAgentVersion
from app.models.secret import UserSecret
from app.schemas.ai_model import (
    AIModelCreate,
    AIModelDiscoverRequest,
    AIModelDiscoverResponse,
    AIModelOption,
    AIModelTestRequest,
    AIModelUpdate,
    AIModelResponse,
    ModelDiagnosticStep,
    normalize_supported_reasoning_efforts,
    normalize_legacy_reasoning_effort,
    normalize_legacy_supported_reasoning_efforts,
    validate_reasoning_configuration,
)
from app.utils.model_credentials import encrypt_model_api_key
from app.services.ai.model_credential_resolver import (
    ModelCredentialError,
    describe_model_credential,
    get_embedding_legacy_fallback_base_url,
    get_system_llm_base_url,
    model_credential_issue,
    resolve_model_api_key,
    resolve_model_credential_value,
)
from app.utils.model_providers import (
    azure_openai_request_config,
    default_model_api_base_url,
    resolve_model_api_base_url,
    resolve_effective_base_url_for_model,
    resolve_effective_base_url_after_model_save,
)
from app.utils.provider_diagnostics import (
    describe_http_failure,
    describe_invalid_response,
    describe_sdk_failure,
    describe_transport_failure,
    redact_secrets,
)
from app.services.ai.reasoning import resolve_reasoning_settings
from app.services.ai.model_custom_headers import (
    decrypt_model_custom_headers,
    encrypt_model_custom_headers,
    merge_headers_preserving_builtin,
    resolve_model_custom_headers,
)
import uuid

router = APIRouter()
logger = logging.getLogger(__name__)


def _elapsed_ms(started_at: float) -> int:
    return int((time.perf_counter() - started_at) * 1000)


def _model_probe_secret_values(api_key: Any = None, entries: Any = None) -> set[str]:
    """收集本次模型探测必须从错误输出中抹掉的实值。

    这里只用于模型连接测试/模型发现两条管理端诊断链路：静态 Header 的固定值也可能
    是网关令牌，不能因为它们不是凭据中心条目就原样进入步骤详情、HTTP 错误或日志。
    """

    values: set[str] = set()
    from app.services.secrets.redact import MIN_LENGTH as MIN_PROBE_SECRET_LENGTH

    def _add(raw: Any) -> None:
        value = str(raw or "").strip()
        # 与通用脱敏同一最短长度：否则 X-User-Id={user.id} -> "1" 被全量
        # replace 后会把 /v1/models、HTTP 401 等诊断文本替换成乱码。
        if len(value) >= MIN_PROBE_SECRET_LENGTH:
            values.add(value)

    _add(api_key)
    for entry in entries or []:
        raw_value = entry.get("value") if isinstance(entry, dict) else getattr(entry, "value", None)
        if raw_value is None and not isinstance(entry, dict):
            model_dump = getattr(entry, "model_dump", None)
            if callable(model_dump):
                try:
                    raw_value = dict(model_dump()).get("value")
                except Exception:  # noqa: BLE001
                    raw_value = None
        _add(raw_value)
    return values


def _redact_model_probe_text(text: Any, secret_values: Any = None) -> str:
    """对模型探测错误文本先做字面量脱敏，再套平台通用密钥/注入值脱敏。"""

    from app.services.secrets.redact import MIN_LENGTH as MIN_PROBE_SECRET_LENGTH

    sanitized = str(text or "")
    for secret in sorted(
        {
            str(value)
            for value in (secret_values or ())
            if len(str(value).strip()) >= MIN_PROBE_SECRET_LENGTH
        },
        key=len,
        reverse=True,
    ):
        sanitized = sanitized.replace(secret, "***")
    sanitized = redact_secrets(sanitized)
    try:
        from app.services.secrets.redact import redact_value

        sanitized = str(redact_value(sanitized, where="模型探测", log_hits=False))
    except Exception:  # noqa: BLE001 - 通用脱敏旁路失败不能掩盖原始诊断
        pass
    return sanitized


def _saved_static_key_target_matches(
    existing: Any,
    *,
    model_type: Any,
    provider: Any,
    target_url: Any,
    system_base_url: Any,
    embedding_fallback_url: Any,
) -> bool:
    """旧模型的静态 API Key 是否可沿用到本次探测目标。

    凭据引用有 allowed_hosts 校验，但存量手填 ``api_key`` 没有；只按
    ``model_config_id`` 复用到「换了目标地址」的表单会把旧模型的密钥发给任意新地址。
    这里按最终有效 Base URL 比较：只改 provider/type 标签但地址不变仍发同一主机，
    允许沿用；地址变了必须重新填写 Key 或选择凭据。
    """
    from app.utils.model_providers import resolve_effective_base_url_for_model

    # 安全边界是「密钥会被发到哪个 URL」：只改 provider/type 标签、目标 URL
    # 没变时仍发往同一主机；只有真实目标变了才必须重填。
    old_url = resolve_effective_base_url_for_model(
        getattr(existing, "type", None),
        getattr(existing, "provider", None),
        getattr(existing, "api_base_url", None),
        system_base_url,
        embedding_fallback_url=embedding_fallback_url,
    )
    norm_old = str(old_url or "").strip().rstrip("/")
    norm_new = str(target_url or "").strip().rstrip("/")
    return bool(norm_old) and norm_old == norm_new


def _log_reason(
    text: str,
    limit: int = 240,
    *,
    secret_values: Any = None,
) -> str:
    """Collapse a multi-line diagnostic into one log line without leaking secrets.

    标题通常只有「API Key 被拒绝」这类结论，把「供应商返回：」/「错误：」那一行
    并进来，日志与步骤时间线里才留有可检索的原文（例如 InvalidApiKey）；仍然保持
    单行、脱敏、限长。
    """

    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    summary = lines[0]
    for line in lines[1:]:
        if line.startswith(("供应商返回：", "错误：")):
            summary = f"{summary} {line}"
            break
    return _redact_model_probe_text(summary, secret_values)[:limit]


_MODEL_API_PROTOCOL_LABELS = {
    "chat_completions": "Chat Completions",
    "responses": "Responses",
}


def _model_api_protocol_label(value: str | None) -> str:
    return _MODEL_API_PROTOCOL_LABELS.get(
        str(value or "").strip(),
        _MODEL_API_PROTOCOL_LABELS["chat_completions"],
    )


def _exception_http_status(exc: BaseException) -> int | None:
    """Best-effort upstream HTTP status for protocol-probe error classification."""
    for candidate in (exc, getattr(exc, "response", None)):
        status = getattr(candidate, "status_code", None)
        if isinstance(status, int):
            return status
    cause = getattr(exc, "__cause__", None)
    if cause is not None and cause is not exc:
        return _exception_http_status(cause)
    return None


class _StepRecorder:
    """采集一次供应商调用的分步耗时，供前端渲染「测试过程」时间线。

    每个步骤的 ``elapsed_ms`` 是「从上一步到这里」的耗时，因此「请求供应商」
    那条就是真实网络耗时——安装方据此能判断慢在连接、鉴权还是解析。
    """

    def __init__(self, *, secret_values: Any = None) -> None:
        self._steps: list[dict] = []
        self._mark = time.perf_counter()
        # 传集合对象而非拷贝：解析后的凭据/上下文 Header 值可在构造后追加。
        self._secret_values = secret_values if secret_values is not None else set()

    def add(self, name: str, *, status: str = "ok", detail: str | None = None) -> None:
        now = time.perf_counter()
        self._steps.append(
            {
                "name": name,
                "status": status,
                "detail": (
                    _log_reason(detail, secret_values=self._secret_values)
                    if detail
                    else None
                ),
                "elapsed_ms": int((now - self._mark) * 1000),
            }
        )
        self._mark = now

    def snapshot(self) -> list[dict]:
        return list(self._steps)


def _serialize_reasoning_efforts(value: list[str]) -> str:
    return json.dumps(
        normalize_supported_reasoning_efforts(value),
        ensure_ascii=False,
        separators=(",", ":"),
    )


_API_KEY_OPTIONAL_PROVIDERS = frozenset({"ollama", "other"})

_CREDENTIAL_MASK = "••••••••••••"


def _is_admin_user(user: Optional[Dict]) -> bool:
    if not isinstance(user, dict):
        return False
    return str(user.get("role") or "").strip().lower() == "admin" or bool(user.get("is_admin"))


async def _visible_system_credential_ids(
    db: AsyncSession,
    user: Optional[Dict],
) -> set[str] | None:
    """返回非管理员可见的系统共享凭据 id；管理员返回 None 表示不受限。"""
    if user is None or _is_admin_user(user):
        return None
    from app.services.secrets.center import list_visible_secrets

    user_id = str(user.get("user_id") or user.get("id") or "").strip()
    dept_code = str(user.get("dept_code") or "").strip() or None
    visible = await list_visible_secrets(
        db,
        user_id=user_id,
        dept_code=dept_code,
        include_system=True,
        only_active=False,
    )
    return {
        str(getattr(row, "id", "") or "")
        for row in visible
        if str(getattr(row, "owner_scope", "") or "") == "system"
    }


async def _ensure_credential_visible_to_user(
    db: AsyncSession,
    credential_id: str,
    user: Optional[Dict],
) -> None:
    """非管理员仅能绑定/测试自己有可见授权（SecretGrant）的系统共享凭据。"""
    visible_ids = await _visible_system_credential_ids(db, user)
    if visible_ids is not None and credential_id not in visible_ids:
        raise HTTPException(
            status_code=403,
            detail="无权使用该系统共享凭据（请联系管理员在凭据中心授权）",
        )


async def _model_credential_meta_map(
    db: AsyncSession, models: list[AIModel]
) -> dict[str, dict]:
    """批量取模型引用的凭据元信息（name/status/reason），按模型实际目标地址校验域名白名单，绝不返回明文。"""

    credential_ids = {
        str(model.api_key_credential_id)
        for model in models
        if getattr(model, "api_key_credential_id", None)
    }
    if not credential_ids:
        return {}
    rows = (
        await db.execute(select(UserSecret).where(UserSecret.id.in_(credential_ids)))
    ).scalars().all()
    by_id = {str(row.id): row for row in rows}
    from app.services.ai.model_credential_resolver import _read_allow_external_host

    allow_external = await _read_allow_external_host()
    system_base_url = await get_system_llm_base_url()
    embedding_fallback_url = await get_embedding_legacy_fallback_base_url()
    result: dict[str, dict] = {}
    for model in models:
        cid = str(getattr(model, "api_key_credential_id", None) or "").strip()
        if not cid:
            continue
        target_url = resolve_effective_base_url_for_model(
            getattr(model, "type", None),
            getattr(model, "provider", None),
            getattr(model, "api_base_url", None),
            system_base_url,
            embedding_fallback_url=embedding_fallback_url,
        )
        meta = describe_model_credential(
            by_id.get(cid),
            target_url=target_url or None,
            allow_external_host=allow_external,
            check_host=True,
        )
        # 兼容按 model.id（精确按模型 URL 校验）与按 credential_id（历史单测直接查 credential_id）
        result[str(getattr(model, "id", "") or cid)] = meta
        result.setdefault(cid, meta)
    return result


async def _credential_meta_for_model_response(
    db: AsyncSession,
    model: AIModel,
    user: Optional[Dict],
) -> tuple[Optional[dict], bool]:
    """写接口的凭据元信息边界：保留 id 供编辑链路，详情需 SecretGrant。"""
    credential_id = str(getattr(model, "api_key_credential_id", None) or "").strip()
    if not credential_id:
        return None, True
    visible_ids = await _visible_system_credential_ids(db, user)
    if visible_ids is not None and credential_id not in visible_ids:
        return None, True
    meta = await _model_credential_meta_map(db, [model])
    return (
        meta.get(str(getattr(model, "id", "") or "")) or meta.get(credential_id),
        True,
    )


async def _validate_model_credential_reference(
    db: AsyncSession,
    credential_id: str,
    *,
    target_url: Optional[str] = None,
    user: Optional[Dict] = None,
) -> UserSecret:
    """保存模型前校验所选凭据对当前操作者可见且可用于该模型目标地址；错误文案直接能展示。"""

    credential_id = str(credential_id or "").strip()
    await _ensure_credential_visible_to_user(db, credential_id, user)
    secret = await db.get(UserSecret, credential_id)
    if secret is None:
        raise HTTPException(status_code=400, detail="所选凭据不存在或已被删除")
    from app.services.ai.model_credential_resolver import _read_allow_external_host

    allow_external = await _read_allow_external_host()
    issue = model_credential_issue(
        secret,
        target_url=target_url or None,
        allow_external_host=allow_external,
        check_host=True,
    )
    if issue:
        raise HTTPException(status_code=400, detail=f"所选凭据不可用：{issue}")
    return secret


async def _validate_custom_header_credentials(
    db: AsyncSession,
    entries: Optional[list[dict]],
    *,
    target_url: Optional[str],
    user: Optional[Dict],
    existing_entries: Optional[list[dict]] = None,
    target_unchanged: bool = False,
) -> None:
    """校验自定义 Header 引用的凭据；改名但目标地址未变时放行既有引用。"""

    def _as_dict(entry):
        if isinstance(entry, dict):
            return entry
        model_dump = getattr(entry, "model_dump", None)
        if callable(model_dump):
            return model_dump()
        return {}

    existing_pairs = {
        (
            str(_as_dict(entry).get("name") or "").strip().casefold(),
            str(_as_dict(entry).get("credential_id") or "").strip(),
        )
        for entry in (existing_entries or [])
        if str(_as_dict(entry).get("credential_id") or "").strip()
        and str(_as_dict(entry).get("name") or "").strip()
    }
    for entry in entries or []:
        entry = _as_dict(entry)
        credential_id = str(entry.get("credential_id") or "").strip()
        if not credential_id:
            continue
        name = str(entry.get("name") or "").strip() or "未命名"
        # 仅「同名同引用」的既有 Header 才可免复检。只比 credential_id 会让
        # 拿到配置权限但看不到该凭据的人把旧槽位改名/复制，借同目标请求带出
        # 凭据中心解析的密钥。
        if target_unchanged and (name.casefold(), credential_id) in existing_pairs:
            continue
        try:
            await _validate_model_credential_reference(
                db,
                credential_id,
                target_url=target_url,
                user=user,
            )
        except HTTPException as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=f"自定义请求头「{name}」绑定的凭据不可用：{exc.detail}",
            ) from exc


def _read_model_custom_headers_safely(model: AIModel) -> list[dict]:
    """更新时读取待保留的旧 Header；损坏数据只留日志，允许提交新配置来修复。"""

    try:
        return decrypt_model_custom_headers(getattr(model, "custom_headers", None))
    except ValueError as exc:
        logger.warning(
            "读取模型 %s 的自定义请求头失败：%s",
            getattr(model, "id", None),
            exc,
        )
        return []


def _read_model_custom_headers_or_400(model: AIModel) -> list[dict]:
    """测试/探测的只读回退读取：密文损坏必须显式报错，不再当作空配置继续测。"""

    try:
        return decrypt_model_custom_headers(getattr(model, "custom_headers", None))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _credential_only_custom_headers(entries: Any) -> list[dict]:
    """目标地址变化且调用方没重传 headers 时，只保留不带静态值的凭据引用。

    固定值/上下文表达式的混合值都可能内嵌网关令牌；沿用它们会让旧密钥随新地址
    发给新的供应商。凭据引用仍需走各自的 allowed_hosts 校验，是唯一可跨目标保留
    的来源（目标变化时前面的校验已按新目标复检）。
    """
    retained: list[dict] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("credential_id") or "").strip():
            retained.append(entry)
    return retained


def _credential_name_of(secret: Optional[UserSecret]) -> Optional[str]:
    if secret is None:
        return None
    return str(getattr(secret, "name", "") or "") or None


def _key_source_detail(key_source: str, model_type: str = "llm", provider: str = "") -> str:
    """说明这次测试用的是哪把 Key，避免「留空却报 401」时用户不知道用了默认密钥。"""

    if key_source == "system_default":
        provider_key = str(provider or "").strip().lower()
        if provider_key in _API_KEY_OPTIONAL_PROVIDERS:
            if model_type in {"embedding", "stt"}:
                return "API Key 未配置（该供应商通常可留空，本次测试将不带鉴权头）"
            return "API Key 未配置（该供应商通常可留空；若配置了系统默认密钥，本次测试会回退使用，否则会失败）"

    # STT / Embedding 测试在 api_key 为空时直接不带鉴权头，不会读取 llm_api_key；
    # 这里不能沿用 LLM 的「将使用系统默认密钥」文案。
    if key_source == "system_default" and model_type in {"embedding", "stt"}:
        return "API Key 未配置；该模型类型的测试连接不会回退到系统默认密钥，请填写该供应商的密钥"
    return {
        "form": "API Key 来自本次表单",
        "saved": "API Key 来自已保存配置",
        "system_default": "API Key 未配置，将使用系统默认密钥（通常与当前供应商不匹配）",
    }.get(key_source, "API Key 未配置")


_SYSTEM_CONFIGS_TABLE = Table(
    "system_configs",
    MetaData(),
    Column("key", String(255)),
    Column("value", Text),
    Column("is_secret", Boolean),
)

# 系统默认模型配置键：引用关系与列表计数共用同一份，避免口径漂移。
_MODEL_CONFIG_KEYS = (
    "llm_model_name",
    "embed_model_name",
    "multimodal_model_name",
    "stt_model_name",
)


def _normalize_model_identifier(value) -> str:
    """模型标识归一化：去空白 + 大小写折叠。

    模型名 / model_id / 配置值在 MySQL 非 binary 排序规则下是大小写不敏感匹配，
    PostgreSQL 下则是精确匹配；Python 侧统一用折叠后的键查找，避免同一个库内
    列表计数与逐模型引用因大小写差异出现不一致。
    """

    return str(value or "").strip().casefold()


def _is_visible_agent_version_status(status) -> bool:
    """草稿与已发布计入引用；已归档仅作历史，不计入。"""

    return str(status or "DRAFT").upper() != "ARCHIVED"


async def _can_read_model_reference_counts(db: AsyncSession, user: Dict) -> bool:
    """列表引用计数与关系详情同权限口径：管理员或具备系统配置保存权限者可读。"""

    if str(user.get("role") or "") == "admin":
        return True
    raw_user_id = user.get("user_id") or user.get("id")
    try:
        user_id = int(raw_user_id)
    except (TypeError, ValueError):
        return False
    from app.services.permission_service import PermissionService

    return await PermissionService(db).check_permission(
        user_id, "element", "element:system:config_save"
    )


async def _ensure_model_id_available(
    db: AsyncSession,
    model_id: str,
    *,
    exclude_id: str | None = None,
) -> None:
    query = select(AIModel.id).where(AIModel.model_id == model_id)
    if exclude_id:
        query = query.where(AIModel.id != exclude_id)
    result = await db.execute(query)
    if result.first() is not None:
        raise HTTPException(status_code=409, detail=f"model_id 已存在：{model_id}")

@router.get("", response_model=List[AIModelResponse])
async def list_models(
    type: str = None,
    include_inactive: bool = False,
    scope: str = None,
    include_reference_counts: bool = False,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(get_current_user)
):
    """List all AI models

    scope=chat：聊天输入框专用，按当前用户的模型白名单收窄（未配置白名单 = 不限制）。
    不传 scope 的管理端调用保持全量，因此版本配置候选 / 系统配置页 / 模型管理页不受影响。
    include_reference_counts=true：额外计算每个模型的使用关系总数（列表计数胶囊）。
    与关系详情（`/{model_id}/references`）同权限口径：仅管理员或具备
    `element:system:config_save` 权限的用户生效，且 scope=chat 一律不返回计数；
    默认关闭，避免未用到计数的调用多跑聚合查询。
    """
    query = select(AIModel)
    if not include_inactive:
        query = query.where(AIModel.is_active == True)
    if type:
        query = query.where(AIModel.type == type)

    if scope == "chat" and str(user.get("role") or "") != "admin":
        from app.services.permission_service import PermissionService

        # 认证字典只有 user_id（没有 id）：取错字段会让白名单查询收到 None，
        # SQLAlchemy 把 `== None` 编译成 IS NULL，命中所有角色级与用户直配白名单行。
        allowed_model_ids = await PermissionService(db).get_chat_allowed_model_ids(
            user.get("user_id") or user.get("id")
        )
        if allowed_model_ids is not None:
            query = query.where(AIModel.model_id.in_(sorted(allowed_model_ids)))

    result = await db.execute(query)
    models = result.scalars().all()
    has_credential_refs = any(
        getattr(model, "api_key_credential_id", None) for model in models
    )
    can_read_admin_meta = (
        await _can_read_model_reference_counts(db, user)
        if scope != "chat" and (include_reference_counts or has_credential_refs)
        else False
    )
    # 自定义请求头可能含固定令牌或凭据引用，只回给有模型配置保存权限的管理端
    # 列表；scope=chat 的普通聊天候选绝不能带出这些内容。
    include_custom_headers = bool(
        scope != "chat"
        and bool(models)
        and await _can_read_model_reference_counts(db, user)
    )
    visible_credential_ids = (
        await _visible_system_credential_ids(db, user)
        if can_read_admin_meta and has_credential_refs
        else None
    )
    include_reference_counts = bool(include_reference_counts and can_read_admin_meta)
    reference_counts = (
        await _collect_model_reference_counts(db, models)
        if include_reference_counts
        else {}
    )
    credential_meta = (
        await _model_credential_meta_map(db, list(models))
        if can_read_admin_meta and has_credential_refs
        else {}
    )
    def _response_for(model):
        credential_id = str(getattr(model, "api_key_credential_id", None) or "")
        include_credential_id = bool(can_read_admin_meta and credential_id)
        credential_info_allowed = bool(
            include_credential_id
            and (visible_credential_ids is None or credential_id in visible_credential_ids)
        )
        meta = None
        if credential_info_allowed:
            meta = (
                credential_meta.get(str(model.id))
                or credential_meta.get(credential_id)
            )
        return AIModelResponse.from_orm_custom(
            model,
            reference_count=reference_counts.get(str(model.id)),
            credential_meta=meta,
            # 有配置管理权限时保留凭据 id，前端编辑时要靠它保持引用；
            # 但 name/status/reason 只发给有 SecretGrant 的用户。
            include_credential_info=include_credential_id,
            include_custom_headers=include_custom_headers,
        )

    return [_response_for(model) for model in models]


@router.get("/credential-options")
async def model_credential_options(
    provider: Optional[str] = None,
    api_base_url: Optional[str] = None,
    model_type: Optional[str] = None,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """模型管理「从凭据选择」的候选：当前操作者可见且可用于模型的系统共享凭据。

    管理员可见全部系统共享凭据；非管理员按 SecretGrant 可见范围过滤，
    防止拥有 config_save 的非管理员枚举未授权系统凭据。只返回展示元信息，永远不含值。
    """

    if _is_admin_user(user):
        rows = (
            await db.execute(
                select(UserSecret)
                .where(UserSecret.owner_scope == "system")
                .order_by(UserSecret.secret_key, UserSecret.id)
            )
        ).scalars().all()
    else:
        from app.services.secrets.center import list_visible_secrets

        user_id = str(user.get("user_id") or user.get("id") or "").strip()
        dept_code = str(user.get("dept_code") or "").strip() or None
        visible_rows = await list_visible_secrets(
            db,
            user_id=user_id,
            dept_code=dept_code,
            include_system=True,
            only_active=True,
        )
        rows = [
            row
            for row in visible_rows
            if str(getattr(row, "owner_scope", "") or "") == "system"
        ]
    target_url: str | None = None
    target_required = provider is not None or str(api_base_url or "").strip()
    if provider is not None or str(api_base_url or "").strip():
        configured_url = str(api_base_url or "").strip()
        if configured_url:
            target_url = configured_url
        else:
            target_url = resolve_effective_base_url_after_model_save(
                model_type,
                provider,
                None,
                await get_system_llm_base_url(),
                embedding_fallback_url=await get_embedding_legacy_fallback_base_url(),
            )
    if target_required and not target_url:
        # 保存时 _validate_model_credential_reference(..., check_host=True) 会以
        # “未确定请求目标地址”拒绝；这里不能退化成不做 host 校验而返回全部候选。
        rows = []
    allow_external_host = True
    if target_url:
        from app.services.ai.model_credential_resolver import _read_allow_external_host

        allow_external_host = await _read_allow_external_host()
    shared: list[dict] = []
    for row in rows:
        issue = (
            model_credential_issue(
                row,
                target_url=target_url,
                allow_external_host=allow_external_host,
            )
            if target_url
            else model_credential_issue(row)
        )
        if issue is not None:
            continue
        shared.append(
            {
                "id": row.id,
                "secret_key": row.secret_key,
                "name": row.name,
                "secret_type": row.secret_type,
                "category": row.category,
                "status": row.status,
                "owner_scope": row.owner_scope,
                "allowed_scenarios": list(row.allowed_scenarios or []),
                "value_masked": _CREDENTIAL_MASK,
                "value_format": row.value_format or "text",
                "value_template": row.value_template or "",
            }
        )
    return {
        "code": 0,
        "data": {
            "groups": {"mine": [], "shared": shared},
            "counts": {"mine": 0, "shared": len(shared)},
            "scenes": ["model"],
        },
    }


@router.post("/discover", response_model=AIModelDiscoverResponse)
async def discover_models(
    request: AIModelDiscoverRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """Discover model IDs through a provider's OpenAI-compatible /models API."""
    if request.provider == "azure":
        raise HTTPException(
            status_code=400,
            detail="Azure OpenAI 不支持通用模型列表发现，请手工填写部署名称（model_id）。",
        )

    api_key = (request.api_key or "").strip()
    credential_id = str(request.api_key_credential_id or "").strip()
    if api_key and credential_id:
        raise HTTPException(status_code=400, detail="API Key 与凭据引用只能二选一")
    system_base_url = await get_system_llm_base_url()
    embedding_fallback_url = await get_embedding_legacy_fallback_base_url()
    base_url = resolve_effective_base_url_after_model_save(
        request.type,
        request.provider,
        request.api_base_url,
        system_base_url,
        embedding_fallback_url=embedding_fallback_url,
    )
    credential_name = ""
    if not api_key and credential_id:
        await _ensure_credential_visible_to_user(db, credential_id, user)
        try:
            api_key = await resolve_model_credential_value(
                credential_id,
                session=db,
                target_url=base_url or None,
                model_ref=f"discover:{request.provider}",
            )
        except ModelCredentialError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        credential_name = _credential_name_of(await db.get(UserSecret, credential_id)) or ""
    elif not api_key and request.model_config_id:
        existing = await db.get(AIModel, request.model_config_id)
        if existing:
            if getattr(existing, "api_key_credential_id", None):
                await _ensure_credential_visible_to_user(
                    db, str(existing.api_key_credential_id), user
                )
            elif getattr(existing, "api_key", None) and not _saved_static_key_target_matches(
                existing,
                model_type=request.type,
                provider=request.provider,
                target_url=base_url,
                system_base_url=system_base_url,
                embedding_fallback_url=embedding_fallback_url,
            ):
                raise HTTPException(
                    status_code=400,
                    detail="目标地址已变更，不能沿用原模型已保存的 API Key；请重新填写 API Key 或选择凭据",
                )
            try:
                api_key = await resolve_model_api_key(
                    existing,
                    session=db,
                    target_url=base_url or None,
                ) or ""
            except ModelCredentialError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if getattr(existing, "api_key_credential_id", None):
                credential_name = _credential_name_of(
                    await db.get(UserSecret, str(existing.api_key_credential_id))
                ) or ""

    custom_header_entries = request.custom_headers
    if custom_header_entries is None and request.model_config_id:
        existing_for_headers = await db.get(AIModel, request.model_config_id)
        if existing_for_headers is not None:
            custom_header_entries = _read_model_custom_headers_or_400(existing_for_headers)
            if not _saved_static_key_target_matches(
                existing_for_headers,
                model_type=request.type,
                provider=request.provider,
                target_url=base_url,
                system_base_url=system_base_url,
                embedding_fallback_url=embedding_fallback_url,
            ):
                custom_header_entries = _credential_only_custom_headers(
                    custom_header_entries
                )
    if custom_header_entries is None:
        custom_header_entries = []
    await _validate_custom_header_credentials(
        db,
        custom_header_entries,
        target_url=base_url,
        user=user,
    )

    probe_secret_values = _model_probe_secret_values(api_key, custom_header_entries)
    recorder = _StepRecorder(secret_values=probe_secret_values)
    recorder.add(
        "读取配置",
        detail=(
            f"provider={request.provider}，"
            + (
                (f"API Key 已配置（凭据「{credential_name}」）" if credential_name else "API Key 已配置")
                if api_key
                # 这条链路只认表单里的 Key 或这个模型已保存的 Key，
                # 不会回退到系统默认密钥；不写清楚，用户会把 401 误读成「Key 填错了」。
                else "API Key 未配置（留空不会使用系统默认密钥）"
            )
        ),
    )

    if not base_url:
        raise HTTPException(status_code=400, detail="请填写 API Base URL")

    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="API Base URL 必须是有效的 HTTP/HTTPS 地址")

    builtin_headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    resolved_custom_headers: dict[str, str] = {}
    if custom_header_entries:
        try:
            resolved_custom_headers = await resolve_model_custom_headers(
                custom_header_entries,
                target_url=base_url,
                model_ref=f"discover:{request.provider}",
                session=db,
                user_info=user,
                expose_credential_name=True,
            )
            probe_secret_values.update(
                str(value).strip()
                for value in (resolved_custom_headers or {}).values()
                if str(value).strip()
            )
        except (ModelCredentialError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail=_redact_model_probe_text(str(exc), probe_secret_values),
            ) from exc
        recorder.add(
            "解析自定义请求头",
            detail=f"{len(resolved_custom_headers)} 项",
        )
    headers = merge_headers_preserving_builtin(resolved_custom_headers, builtin_headers)
    request_url = f"{base_url.rstrip('/')}/models"
    request_params = None
    if request.provider == "dashscope":
        # DashScope's OpenAI-compatible chat endpoint does not expose the
        # standard /v1/models route. Its official model catalog is served by
        # the deployments API on the same regional host.
        request_url = f"{parsed.scheme}://{parsed.netloc}/api/v1/deployments/models"
        request_params = {"page_no": 1, "page_size": 100, "version": "v1.0", "model_source": "base"}

    recorder.add("解析请求地址", detail=request_url)
    logger.info(
        "[model.discover] start provider=%s url=%s key=%s",
        request.provider,
        redact_secrets(request_url),
        "已配置" if api_key else "未配置",
    )
    started_at = time.perf_counter()

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            if request_params:
                response = await client.get(request_url, headers=headers, params=request_params)
            else:
                response = await client.get(request_url, headers=headers)
            recorder.add("请求供应商", detail=f"HTTP {response.status_code}")

            if response.status_code >= 400:
                detail_text = _redact_model_probe_text(
                    describe_http_failure(
                        method="GET",
                        request_url=request_url,
                        status_code=response.status_code,
                        body=response.text,
                        provider=request.provider,
                        has_api_key=bool(api_key),
                    ),
                    probe_secret_values,
                )
                recorder.add(
                    "供应商响应",
                    status="failed",
                    detail=_log_reason(detail_text, secret_values=probe_secret_values),
                )
                logger.warning(
                    "[model.discover] failed provider=%s url=%s status=%s elapsed_ms=%s reason=%s",
                    request.provider,
                    redact_secrets(request_url),
                    response.status_code,
                    _elapsed_ms(started_at),
                    _log_reason(detail_text, secret_values=probe_secret_values),
                )
                raise HTTPException(
                    status_code=502,
                    detail={"message": detail_text, "steps": recorder.snapshot()},
                )

            try:
                payload = response.json()
            except ValueError as exc:
                invalid_detail = _redact_model_probe_text(
                    describe_invalid_response(
                        method="GET",
                        request_url=request_url,
                        body=response.text,
                        content_type=response.headers.get("content-type"),
                    ),
                    probe_secret_values,
                )
                recorder.add(
                    "解析返回内容",
                    status="failed",
                    detail="返回内容不是合法 JSON",
                )
                logger.error(
                    "[model.discover] failed provider=%s url=%s status=%s elapsed_ms=%s reason=%s",
                    request.provider,
                    redact_secrets(request_url),
                    response.status_code,
                    _elapsed_ms(started_at),
                    _log_reason(invalid_detail, secret_values=probe_secret_values),
                )
                raise HTTPException(
                    status_code=502,
                    detail={"message": invalid_detail, "steps": recorder.snapshot()},
                ) from exc
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        transport_detail = _redact_model_probe_text(
            describe_transport_failure(
                method="GET",
                request_url=request_url,
                exc=exc,
            ),
            probe_secret_values,
        )
        recorder.add(
            "请求供应商",
            status="failed",
            detail=f"{type(exc).__name__}: {exc}".rstrip(": "),
        )
        logger.error(
            "[model.discover] failed provider=%s url=%s elapsed_ms=%s reason=%s",
            request.provider,
            redact_secrets(request_url),
            _elapsed_ms(started_at),
            _log_reason(
                _redact_model_probe_text(
                    f"{type(exc).__name__}: {exc}", probe_secret_values
                ),
                secret_values=probe_secret_values,
            ),
        )
        raise HTTPException(
            status_code=502,
            detail={"message": transport_detail, "steps": recorder.snapshot()},
        ) from exc

    if request.provider == "dashscope" and isinstance(payload, dict):
        raw_models = payload.get("output", {}).get("models", [])
    else:
        raw_models = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(raw_models, list):
        recorder.add("解析返回内容", status="failed", detail="模型列表格式无法识别")
        raise HTTPException(
            status_code=502,
            detail={
                "message": "供应商返回的模型列表格式无法识别",
                "steps": recorder.snapshot(),
            },
        )

    options: list[AIModelOption] = []
    for item in raw_models:
        if isinstance(item, str):
            model_id = item.strip()
            model_name = model_id
        elif isinstance(item, dict):
            model_id = str(item.get("id") or item.get("model") or item.get("model_name") or "").strip()
            model_name = str(item.get("name") or model_id).strip()
        else:
            continue
        if model_id:
            options.append(AIModelOption(model_id=model_id, name=model_name or model_id))

    recorder.add("解析返回内容", detail=f"{len(options)} 个模型")
    logger.info(
        "[model.discover] ok provider=%s url=%s models=%s elapsed_ms=%s",
        request.provider,
        redact_secrets(request_url),
        len(options),
        _elapsed_ms(started_at),
    )
    return {"models": options, "steps": recorder.snapshot()}

def _validate_stt_provider_supported(model_type: str | None, provider: str | None) -> None:
    """拒绝为不支持语音识别的供应商创建或启用 STT 模型配置。"""
    if str(model_type or "").strip().lower() != "stt":
        return
    from app.services.ai.stt_service import resolve_stt_protocol

    if resolve_stt_protocol(provider) == "unsupported":
        raise HTTPException(
            status_code=400,
            detail=(
                f"供应商 {provider or '未指定'} 当前暂不支持语音识别（STT / ASR），"
                "请更换为 OpenAI / Azure / 智谱 / 硅基流动 / 阿里云百炼 / 火山引擎"
            ),
        )


@router.post("", response_model=AIModelResponse)
async def create_model(
    model_in: AIModelCreate,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """Create a new AI model"""
    _validate_stt_provider_supported(model_in.type, model_in.provider)
    await _ensure_model_id_available(db, model_in.model_id)
    data = model_in.model_dump()
    data["api_base_url"] = resolve_model_api_base_url(
        data.get("provider"), data.get("api_base_url")
    )
    api_key = str(data.pop("api_key", None) or "").strip()
    credential_id = str(data.pop("api_key_credential_id", None) or "").strip()
    if api_key and credential_id:
        raise HTTPException(status_code=400, detail="API Key 与凭据引用只能二选一")
    effective_target_url = resolve_effective_base_url_for_model(
        data.get("type"),
        data.get("provider"),
        data.get("api_base_url"),
        await get_system_llm_base_url(),
        embedding_fallback_url=await get_embedding_legacy_fallback_base_url(),
    )
    if credential_id:
        await _validate_model_credential_reference(
            db,
            credential_id,
            target_url=effective_target_url,
            user=user,
        )
        data["api_key_credential_id"] = credential_id
        data["api_key"] = None
    else:
        data["api_key_credential_id"] = None
        data["api_key"] = encrypt_model_api_key(api_key)
    await _validate_custom_header_credentials(
        db,
        data.get("custom_headers"),
        target_url=effective_target_url,
        user=user,
    )
    data["custom_headers"] = encrypt_model_custom_headers(data.get("custom_headers"))
    data["supported_reasoning_efforts"] = _serialize_reasoning_efforts(
        data["supported_reasoning_efforts"]
    )

    new_model = AIModel(
        id=str(uuid.uuid4()),
        **data,
    )
    db.add(new_model)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "model_id" in str(exc).lower() or "uq_ai_models_model_id" in str(exc).lower():
            raise HTTPException(status_code=409, detail=f"model_id 已存在：{model_in.model_id}") from exc
        raise
    await db.refresh(new_model)
    credential_meta, include_credential_info = await _credential_meta_for_model_response(
        db, new_model, user
    )
    return AIModelResponse.from_orm_custom(
        new_model,
        credential_meta=credential_meta,
        include_credential_info=include_credential_info,
        include_custom_headers=True,
    )

@router.put("/{model_id}", response_model=AIModelResponse)
async def update_model(
    model_id: str,
    model_in: AIModelUpdate,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """Update an AI model"""
    result = await db.execute(select(AIModel).where(AIModel.id == model_id))
    model = result.scalars().first()
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    
    update_data = model_in.model_dump(exclude_unset=True)
    if "supported_reasoning_efforts" in update_data and update_data["supported_reasoning_efforts"] is None:
        raise HTTPException(status_code=422, detail="supported_reasoning_efforts cannot be null")
    if "api_protocol" in update_data and update_data["api_protocol"] is None:
        raise HTTPException(status_code=422, detail="api_protocol cannot be null")
    if "reasoning_effort" in update_data or "supported_reasoning_efforts" in update_data:
        current_supported = normalize_legacy_supported_reasoning_efforts(
            model.supported_reasoning_efforts
        )
        effective_reasoning_effort = normalize_legacy_reasoning_effort(update_data.get(
            "reasoning_effort",
            model.reasoning_effort,
        ))
        effective_supported = update_data.get(
            "supported_reasoning_efforts",
            current_supported,
        )
        normalized_supported = validate_reasoning_configuration(
            effective_reasoning_effort,
            effective_supported,
        )
        if "supported_reasoning_efforts" in update_data:
            update_data["supported_reasoning_efforts"] = _serialize_reasoning_efforts(
                normalized_supported
            )
    if "provider" in update_data or "type" in update_data or update_data.get("is_active") is True:
        effective_type = update_data.get("type", model.type)
        effective_provider = update_data.get("provider", model.provider)
        _validate_stt_provider_supported(effective_type, effective_provider)
    if "model_id" in update_data:
        await _ensure_model_id_available(db, update_data["model_id"], exclude_id=model_id)
    if "provider" in update_data:
        # Preserve an existing custom gateway. If the current URL is a known
        # provider preset, switch it along with the provider.
        if "api_base_url" in update_data:
            update_data["api_base_url"] = resolve_model_api_base_url(
                update_data["provider"], update_data["api_base_url"]
            )
        else:
            current_url = (model.api_base_url or "").strip()
            current_default = default_model_api_base_url(model.provider)
            if not current_url or current_url == current_default:
                update_data["api_base_url"] = default_model_api_base_url(
                    update_data["provider"]
                )
    elif "api_base_url" in update_data:
        update_data["api_base_url"] = resolve_model_api_base_url(
            model.provider, update_data["api_base_url"]
        )
    # API Key 来源二选一：非空凭据 id 与非空 api_key 不能同时提交；
    # 一旦切换到某个来源，就清掉另一份来源（「保存时只生效当前来源」）。
    credential_provided = "api_key_credential_id" in update_data
    api_key_provided = "api_key" in update_data
    incoming_credential_id = (
        str(update_data.get("api_key_credential_id") or "").strip()
        if credential_provided
        else ""
    )
    incoming_api_key = (
        str(update_data.get("api_key") or "").strip() if api_key_provided else ""
    )
    if incoming_credential_id and incoming_api_key:
        raise HTTPException(status_code=400, detail="API Key 与凭据引用只能二选一")
    system_base_url = await get_system_llm_base_url()
    embedding_fallback_url = await get_embedding_legacy_fallback_base_url()
    effective_target_url = resolve_effective_base_url_for_model(
        update_data.get("type", model.type),
        update_data.get("provider", model.provider),
        update_data.get("api_base_url", model.api_base_url),
        system_base_url,
        embedding_fallback_url=embedding_fallback_url,
    )
    previous_target_url = resolve_effective_base_url_for_model(
        model.type,
        model.provider,
        model.api_base_url,
        system_base_url,
        embedding_fallback_url=embedding_fallback_url,
    )
    target_unchanged = (
        str(previous_target_url or "").strip().rstrip("/")
        == str(effective_target_url or "").strip().rstrip("/")
    )

    # 存量手填 api_key 不受凭据中心的 allowed_hosts 约束。改真实目标地址时
    # 若客户端省略 api_key（旧表单的「留空保留」语义），不能把旧密钥继续保留并
    # 发往新地址；必须提供新 Key、改选凭据，或显式传 api_key="" 清掉旧值。
    if (
        getattr(model, "api_key", None)
        and not str(getattr(model, "api_key_credential_id", None) or "").strip()
        and not target_unchanged
        and not incoming_api_key
        and not incoming_credential_id
        and not api_key_provided
    ):
        raise HTTPException(
            status_code=400,
            detail="目标地址已变更，不能沿用原模型已保存的 API Key；请重新填写 API Key 或选择凭据",
        )
    if "custom_headers" in update_data:
        previous_custom_headers = _read_model_custom_headers_safely(model)
        await _validate_custom_header_credentials(
            db,
            update_data.get("custom_headers"),
            target_url=effective_target_url,
            user=user,
            existing_entries=previous_custom_headers,
            target_unchanged=target_unchanged,
        )
        update_data["custom_headers"] = encrypt_model_custom_headers(
            update_data.get("custom_headers")
        )
    if incoming_credential_id:
        same_existing_credential = (
            incoming_credential_id
            == str(getattr(model, "api_key_credential_id", None) or "").strip()
        )
        # 仅改名/改模型参数时保留原引用需要放行；改地址/供应商/类型则必须重新校验。
        if not (same_existing_credential and target_unchanged):
            await _validate_model_credential_reference(
                db,
                incoming_credential_id,
                target_url=effective_target_url,
                user=user,
            )
        update_data["api_key_credential_id"] = incoming_credential_id
        # 切到凭据引用后，模型里原手填的 api_key 必须清掉，避免两份密钥并存。
        update_data["api_key"] = None
    elif incoming_api_key:
        update_data["api_key"] = encrypt_model_api_key(incoming_api_key)
        update_data["api_key_credential_id"] = None
    elif credential_provided:
        # 显式传空值 = 解除凭据引用；若同时传了空 api_key，也会把旧值清空。
        update_data["api_key_credential_id"] = None
        if api_key_provided:
            update_data["api_key"] = encrypt_model_api_key(incoming_api_key)
    elif api_key_provided:
        update_data["api_key"] = encrypt_model_api_key(incoming_api_key)

    # 独立校验：若本次更新后仍保留原模型已绑定的凭据（未被新凭据、新 api_key 或显式空
    # credential_id 替换），且目标地址/供应商/类型发生变化，必须按新目标地址复检域名白名单
    # 与操作者授权——防止同时传空串 api_key="" 走上面分支绕过校验。
    keeps_existing_credential = bool(
        getattr(model, "api_key_credential_id", None)
        and not incoming_credential_id
        and not incoming_api_key
        and not credential_provided
    )
    if (
        keeps_existing_credential
        and any(field in update_data for field in ("api_base_url", "provider", "type"))
        and not target_unchanged
    ):
        await _validate_model_credential_reference(
            db,
            str(model.api_key_credential_id),
            target_url=effective_target_url,
            user=user,
        )

    # 同源兜底：请求没有重传 custom_headers 时，Header 中已有的凭据引用仍被保留，
    # 改地址 / 供应商 / 类型后也要按新目标复检，不能只在提交完整 Header 时校验。
    if "custom_headers" not in update_data and not target_unchanged:
        existing_headers = _read_model_custom_headers_safely(model)
        await _validate_custom_header_credentials(
            db,
            existing_headers,
            target_url=effective_target_url,
            user=user,
        )
        # 改目标且没重传 headers：不保留可能含静态令牌的固定值/上下文值，只留经
        # 新目标校验过的凭据引用。显式传 [] 仍是清空全部，不受此兜底影响。
        update_data["custom_headers"] = encrypt_model_custom_headers(
            _credential_only_custom_headers(existing_headers)
        )

    for field, value in update_data.items():
        setattr(model, field, value)
        
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "model_id" in str(exc).lower() or "uq_ai_models_model_id" in str(exc).lower():
            raise HTTPException(status_code=409, detail=f"model_id 已存在：{model_in.model_id}") from exc
        raise
    await db.refresh(model)
    credential_meta, include_credential_info = await _credential_meta_for_model_response(
        db, model, user
    )
    return AIModelResponse.from_orm_custom(
        model,
        credential_meta=credential_meta,
        include_credential_info=include_credential_info,
        include_custom_headers=True,
    )


def _build_agent_model_reference(version: AIAgentVersion, agent: AIAgent, slots: list[str]) -> dict:
    """Build a stable, navigable model-usage record for an agent version."""

    return {
        "kind": "agent_version",
        "key": ",".join(slots),
        "label": f"智能体「{agent.display_name or agent.name}」v{version.version_number}",
        "detail": "、".join(slots),
        "agent_id": str(agent.id),
        "agent_name": str(agent.name),
        "version_id": str(version.id),
        "version_number": version.version_number,
        "version_status": str(version.status or "DRAFT").upper(),
        "agent_enabled": bool(agent.is_enabled),
    }


def _should_include_agent_model_reference(version: AIAgentVersion) -> bool:
    """Keep draft and published references; archived versions are historical only."""

    return _is_visible_agent_version_status(version.status)


def _build_role_whitelist_reference(
    role,
    *,
    member_count: int,
    whitelist_model_count: int,
) -> dict:
    """Build a stable model-usage record for a role chat-model whitelist."""

    return {
        "kind": "role_whitelist",
        "key": f"role:{role.id}",
        "label": f"角色「{role.name}」",
        "detail": f"白名单共 {whitelist_model_count} 个模型 · {member_count} 名成员",
        "role_id": str(role.id),
        "role_name": str(role.name or ""),
        "role_code": str(role.code or ""),
        "member_count": int(member_count),
        "whitelist_model_count": int(whitelist_model_count),
    }


def _build_user_whitelist_reference(user, dept_name: str = "") -> dict:
    """Build a stable model-usage record for a user-direct chat-model whitelist."""

    display_name = str(user.real_name or "").strip() or str(user.user_name or "").strip()
    detail_parts = [f"@{user.user_name}"]
    if dept_name:
        detail_parts.append(dept_name)
    return {
        "kind": "user_whitelist",
        "key": f"user:{user.id}",
        "label": f"用户「{display_name}」",
        "detail": " · ".join(detail_parts),
        "user_id": str(user.id),
        "username": str(user.user_name or ""),
        "display_name": display_name,
        "dept_name": str(dept_name or ""),
    }


async def _collect_model_whitelist_references(db: AsyncSession, model: AIModel) -> list[dict]:
    """Return role/user chat-model whitelist rows that include this model.

    模型默认全局可用；一旦角色或用户在「可用模型」里勾选白名单，就限定了
    成员/本人聊天时可手动切换的模型范围。这类引用只按 ``model_id`` 匹配
    （与 ``scope=chat`` 过滤、聊天模型覆盖校验同一口径），并且只认全局作用域
    （智能体级行不生效，与 ``PermissionService.get_chat_allowed_model_ids`` 一致）。
    """

    model_identifier = str(model.model_id or "").strip()
    if not model_identifier:
        return []

    from app.models.department import Department, UserDepartment
    from app.models.permission import ResourcePermission, Role, UserRoleRelation
    from app.models.user import User
    from app.services.permission_service import PermissionService

    # 与权限读取共用同一份作用域判定：未迁移（无 agent_id 列）时不过滤，
    # 已迁移时只取 agent_id IS NULL 的全局行，避免把智能体级限制误算进全局白名单。
    global_scope = await PermissionService(db)._agent_scope_filters(None)
    permission_rows = (
        await db.execute(
            select(ResourcePermission).where(
                ResourcePermission.enabled == True,  # noqa: E712
                ResourcePermission.resource_type == "model",
                ResourcePermission.resource_id == model_identifier,
                *global_scope,
            )
        )
    ).scalars().all()
    role_ids = sorted({row.role_id for row in permission_rows if row.role_id is not None})
    user_ids = sorted({row.user_id for row in permission_rows if row.user_id is not None})
    references: list[dict] = []

    if role_ids:
        roles = (
            await db.execute(select(Role).where(Role.id.in_(role_ids)).order_by(Role.id))
        ).scalars().all()
        member_rows = (
            await db.execute(
                select(
                    UserRoleRelation.role_id,
                    func.count(func.distinct(UserRoleRelation.user_id)),
                )
                .where(UserRoleRelation.role_id.in_(role_ids))
                .group_by(UserRoleRelation.role_id)
            )
        ).all()
        member_counts = {row[0]: int(row[1] or 0) for row in member_rows}
        # 顺带统计该角色白名单一共勾了几个模型，帮助管理员判断「限定」的宽严。
        whitelist_rows = (
            await db.execute(
                select(ResourcePermission.role_id, ResourcePermission.resource_id).where(
                    ResourcePermission.enabled == True,  # noqa: E712
                    ResourcePermission.resource_type == "model",
                    ResourcePermission.role_id.in_(role_ids),
                    *global_scope,
                )
            )
        ).all()
        role_models: dict[int, set[str]] = {}
        for role_id, resource_id in whitelist_rows:
            role_models.setdefault(role_id, set()).add(str(resource_id))
        for role in roles:
            references.append(_build_role_whitelist_reference(
                role,
                member_count=member_counts.get(role.id, 0),
                whitelist_model_count=len(role_models.get(role.id, set())),
            ))

    if user_ids:
        users = (
            await db.execute(select(User).where(User.id.in_(user_ids)).order_by(User.id))
        ).scalars().all()
        # 主部门排第一，只取每个用户的第一条作为展示标签（与其他「人看的位置」一致）。
        # 部门表是后续迁移加入的：读不到时降级为不显示部门，不能让关系接口整体失败。
        dept_rows = []
        try:
            dept_rows = (
                await db.execute(
                    select(UserDepartment.user_id, Department.name)
                    .select_from(UserDepartment)
                    .join(Department, Department.id == UserDepartment.dept_id)
                    .where(UserDepartment.user_id.in_(user_ids))
                    .order_by(UserDepartment.is_primary.desc(), Department.path.asc())
                )
            ).all()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[model.references] read user primary departments failed, degrade to empty: %s",
                exc,
            )
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
        primary_dept_names: dict = {}
        for user_id, dept_name in dept_rows:
            primary_dept_names.setdefault(user_id, str(dept_name))
        for user in users:
            references.append(
                _build_user_whitelist_reference(user, primary_dept_names.get(user.id, ""))
            )

    return references


async def _collect_model_reference_counts(
    db: AsyncSession, models: list[AIModel]
) -> dict[str, int]:
    """Batch-compute the total usage-reference count for each model.

    与 ``_collect_model_references`` 同口径：系统默认配置（4 个模型键）+
    未归档的智能体版本（主模型 / 合成模型）+ 角色白名单 + 用户直配。
    供模型列表的「关系」计数胶囊使用，避免按模型逐个发起引用查询。
    """

    counts: dict[str, int] = {str(model.id): 0 for model in models}
    if not models:
        return counts

    # 系统配置 / 智能体版本同时匹配 model_id 与展示名（与逐模型口径一致）；
    # 白名单只按 model_id 匹配（与 scope=chat 过滤、聊天模型覆盖校验一致）。
    # Python 侧查表统一用归一化键（大小写折叠），SQL 侧仍用原始值，保证 MySQL
    # 非 binary 排序规则与 PostgreSQL 精确匹配下「计数与抽屉」同一口径。
    raw_identifiers: set[str] = set()
    identifier_to_model_ids: dict[str, set[str]] = {}
    raw_model_ids: set[str] = set()
    model_id_to_model_ids: dict[str, set[str]] = {}
    for model in models:
        model_key = str(model.id)
        model_identifier = str(model.model_id or "").strip()
        model_name = str(model.name or "").strip()
        for identifier in {model_identifier, model_name}:
            if identifier:
                raw_identifiers.add(identifier)
                identifier_to_model_ids.setdefault(
                    _normalize_model_identifier(identifier), set()
                ).add(model_key)
        if model_identifier:
            raw_model_ids.add(model_identifier)
            model_id_to_model_ids.setdefault(
                _normalize_model_identifier(model_identifier), set()
            ).add(model_key)
    if not raw_identifiers:
        return counts

    config_rows = (
        await db.execute(
            select(_SYSTEM_CONFIGS_TABLE.c.key, _SYSTEM_CONFIGS_TABLE.c.value).where(
                _SYSTEM_CONFIGS_TABLE.c.key.in_(list(_MODEL_CONFIG_KEYS)),
                _SYSTEM_CONFIGS_TABLE.c.value.in_(raw_identifiers),
            )
        )
    ).all()
    for _key, value in config_rows:
        for model_key in identifier_to_model_ids.get(
            _normalize_model_identifier(value), ()
        ):
            counts[model_key] += 1

    version_rows = (
        await db.execute(
            select(
                AIAgentVersion.status,
                AIAgentVersion.model_name,
                AIAgentVersion.synthesis_model_name,
            )
            .join(AIAgent, AIAgent.id == AIAgentVersion.agent_id)
            .where(
                (AIAgentVersion.model_name.in_(raw_identifiers))
                | (AIAgentVersion.synthesis_model_name.in_(raw_identifiers))
            )
        )
    ).all()
    for status, model_name, synthesis_model_name in version_rows:
        if not _is_visible_agent_version_status(status):
            continue
        matched: set[str] = set()
        for slot_name in (model_name, synthesis_model_name):
            matched.update(
                identifier_to_model_ids.get(_normalize_model_identifier(slot_name), ())
            )
        # 同一版本主模型与合成模型指向同一模型时也只算 1 条（与逐模型 slots 合并一致）。
        for model_key in matched:
            counts[model_key] += 1

    if raw_model_ids:
        from app.models.permission import ResourcePermission, Role
        from app.models.user import User
        from app.services.permission_service import PermissionService

        global_scope = await PermissionService(db)._agent_scope_filters(None)
        whitelist_rows = (
            await db.execute(
                select(
                    ResourcePermission.resource_id,
                    ResourcePermission.role_id,
                    ResourcePermission.user_id,
                ).where(
                    ResourcePermission.enabled == True,  # noqa: E712
                    ResourcePermission.resource_type == "model",
                    ResourcePermission.resource_id.in_(raw_model_ids),
                    *global_scope,
                )
            )
        ).all()
        if whitelist_rows:
            role_ids = {int(row[1]) for row in whitelist_rows if row[1] is not None}
            user_ids = {int(row[2]) for row in whitelist_rows if row[2] is not None}
            # 与逐模型口径一致：指向已删除角色/用户的悬挂行不计入（逐模型口径联表查不到）。
            existing_roles = (
                set(
                    (
                        await db.execute(select(Role.id).where(Role.id.in_(sorted(role_ids))))
                    ).scalars().all()
                )
                if role_ids
                else set()
            )
            existing_users = (
                set(
                    (
                        await db.execute(select(User.id).where(User.id.in_(sorted(user_ids))))
                    ).scalars().all()
                )
                if user_ids
                else set()
            )
            subjects_by_resource: dict[str, set[tuple[str, int]]] = {}
            for resource_id, role_id, user_id in whitelist_rows:
                bucket = subjects_by_resource.setdefault(str(resource_id), set())
                if role_id is not None and int(role_id) in existing_roles:
                    bucket.add(("role", int(role_id)))
                if user_id is not None and int(user_id) in existing_users:
                    bucket.add(("user", int(user_id)))
            for resource_id, subjects in subjects_by_resource.items():
                for model_key in model_id_to_model_ids.get(
                    _normalize_model_identifier(resource_id), ()
                ):
                    counts[model_key] += len(subjects)

    return counts


async def _collect_model_references(db: AsyncSession, model: AIModel) -> list[dict]:
    """Return runtime configuration rows that still point at this model."""

    identifiers = {str(model.model_id).strip()}
    if model.name:
        identifiers.add(str(model.name).strip())
    normalized_identifiers = {
        _normalize_model_identifier(identifier)
        for identifier in identifiers
        if identifier
    }
    references: list[dict[str, str]] = []

    config_result = await db.execute(
        select(_SYSTEM_CONFIGS_TABLE.c.key, _SYSTEM_CONFIGS_TABLE.c.value).where(
            _SYSTEM_CONFIGS_TABLE.c.key.in_(list(_MODEL_CONFIG_KEYS)),
            _SYSTEM_CONFIGS_TABLE.c.value.in_(identifiers),
        )
    )
    config_labels = {
        "llm_model_name": "系统默认 LLM 模型",
        "embed_model_name": "系统默认 Embedding 模型",
        "multimodal_model_name": "系统默认多模态模型",
        "stt_model_name": "系统默认语音模型",
    }
    for key, value in config_result.all():
        references.append({
            "kind": "system_config",
            "key": str(key),
            "label": config_labels.get(str(key), str(key)),
            "detail": str(value),
            "config_key": str(key),
        })

    version_result = await db.execute(
        select(AIAgentVersion, AIAgent)
        .join(AIAgent, AIAgent.id == AIAgentVersion.agent_id)
        .where(
            (AIAgentVersion.model_name.in_(identifiers))
            | (AIAgentVersion.synthesis_model_name.in_(identifiers))
        )
    )
    for version, agent in version_result.all():
        if not _should_include_agent_model_reference(version):
            continue
        slots = []
        if _normalize_model_identifier(version.model_name) in normalized_identifiers:
            slots.append("主模型")
        if _normalize_model_identifier(version.synthesis_model_name) in normalized_identifiers:
            slots.append("合成模型")
        if not slots:
            # SQL 的 IN 在 MySQL 大小写不敏感排序规则下可能命中，但两个槽位都
            # 对不上（例如只有 collation 差异）；不产出空槽位引用，与列表计数同口径。
            continue
        references.append(_build_agent_model_reference(version, agent, slots))
    references.extend(await _collect_model_whitelist_references(db, model))
    return references


@router.get("/{model_id}/references")
async def model_references(
    model_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """List system and agent configurations affected by disabling this model."""

    result = await db.execute(select(AIModel).where(AIModel.id == model_id))
    model = result.scalars().first()
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    return await _collect_model_references(db, model)


async def _delete_model_record(db: AsyncSession, model: AIModel) -> None:
    """Permanently remove a model registry row."""

    await db.delete(model)
    await db.commit()


@router.delete("/{model_id}")
async def delete_model(
    model_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """Permanently delete an AI model registry row."""
    result = await db.execute(select(AIModel).where(AIModel.id == model_id))
    model = result.scalars().first()
    if not model:
        raise HTTPException(status_code=404, detail="Model not found")
    
    await _delete_model_record(db, model)
    return {"status": "success", "message": "Model deleted"}

@router.post("/{model_id}/test")
async def test_model(
    model_id: str,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """Test model connectivity and credentials"""
    result = await db.execute(select(AIModel).where(AIModel.id == model_id))
    model_obj = result.scalars().first()
    if not model_obj:
        raise HTTPException(status_code=404, detail="Model not found")

    if getattr(model_obj, "api_key_credential_id", None):
        await _ensure_credential_visible_to_user(
            db, str(model_obj.api_key_credential_id), user
        )
    try:
        saved_custom_headers = decrypt_model_custom_headers(
            getattr(model_obj, "custom_headers", None)
        )
    except ValueError as exc:
        recorder = _StepRecorder()
        recorder.add("读取配置", status="failed", detail=str(exc))
        return {"status": "error", "message": str(exc), "steps": recorder.snapshot()}
    for entry in saved_custom_headers:
        credential_id = str(entry.get("credential_id") or "").strip()
        if credential_id:
            await _ensure_credential_visible_to_user(db, credential_id, user)
    credential_name = None
    if getattr(model_obj, "api_key_credential_id", None):
        credential_name = _credential_name_of(
            await db.get(UserSecret, str(model_obj.api_key_credential_id))
        )
    effective_base_url = resolve_effective_base_url_for_model(
        getattr(model_obj, "type", None),
        getattr(model_obj, "provider", None),
        getattr(model_obj, "api_base_url", None),
        await get_system_llm_base_url(),
        embedding_fallback_url=await get_embedding_legacy_fallback_base_url(),
    )
    try:
        saved_key = await resolve_model_api_key(
            model_obj,
            session=db,
            target_url=effective_base_url,
        )
    except ModelCredentialError as exc:
        recorder = _StepRecorder()
        recorder.add("读取配置", status="failed", detail=str(exc))
        return {"status": "error", "message": str(exc), "steps": recorder.snapshot()}
    # 测试链路现在跳过按 model_id 反查 ai_models（防止把登记密钥带到新地址），
    # 因此不会再从登记行补思考配置；这里显式按运行时同一套解析口径带上。
    resolved_thinking = resolve_reasoning_settings(
        thinking_enable=bool(getattr(model_obj, "thinking_enable", False)),
        reasoning_effort=getattr(model_obj, "reasoning_effort", None),
        thinking_only=bool(getattr(model_obj, "thinking_only", False)),
        allow_disable_thinking=bool(
            getattr(model_obj, "allow_disable_thinking", True)
        ),
        supported_reasoning_efforts=getattr(
            model_obj, "supported_reasoning_efforts", None
        ),
    )
    return await _test_model_connection(
        model_id=model_obj.model_id,
        model_type=model_obj.type,
        provider=model_obj.provider,
        api_key=saved_key,
        api_base_url=effective_base_url,
        context_size=model_obj.context_size,
        max_output_tokens=model_obj.max_output_tokens,
        temperature=model_obj.temperature,
        key_source="saved" if saved_key else "system_default",
        credential_name=credential_name,
        api_protocol=getattr(model_obj, "api_protocol", None) or "chat_completions",
        custom_headers=saved_custom_headers,
        user_info=user,
        thinking_enable=resolved_thinking.thinking_enable,
        thinking_capable=bool(getattr(model_obj, "thinking_enable", False)),
        reasoning_effort=resolved_thinking.reasoning_effort,
        supported_reasoning_efforts=getattr(
            model_obj, "supported_reasoning_efforts", None
        ),
        explicit_thinking_config=True,
    )


async def _test_model_connection(
    *,
    model_id: str,
    model_type: str,
    provider: str | None = None,
    api_key: str | None = None,
    api_base_url: str | None = None,
    context_size: int | None = None,
    max_output_tokens: int | None = None,
    temperature: float | None = None,
    thinking_enable: bool | None = None,
    thinking_capable: bool | None = None,
    reasoning_effort: str | None = None,
    supported_reasoning_efforts: list[str] | None = None,
    explicit_thinking_config: bool = False,
    key_source: str = "",
    credential_name: str | None = None,
    api_protocol: str | None = None,
    custom_headers: Optional[List[Dict]] = None,
    user_info: Optional[Dict] = None,
):
    probe_secret_values = _model_probe_secret_values(api_key, custom_headers)
    recorder = _StepRecorder(secret_values=probe_secret_values)
    if credential_name:
        key_detail = f"API Key 来自凭据「{credential_name}」"
    elif key_source:
        key_detail = _key_source_detail(key_source, model_type, provider or "")
    else:
        key_detail = "API Key 已配置" if api_key else "API Key 未配置"
    protocol_detail = (
        f"协议={_model_api_protocol_label(api_protocol)}，"
        if model_type in {"llm", "multimodal"}
        else ""
    )
    recorder.add(
        "读取配置",
        detail=(
            f"provider={provider or '默认'}，model={model_id}，"
            f"{protocol_detail}{key_detail}"
        ),
    )
    logger.info(
        "[model.test] start model=%s type=%s protocol=%s provider=%s base_url=%s key=%s",
        model_id,
        model_type,
        api_protocol or "chat_completions",
        provider,
        redact_secrets((api_base_url or "").strip()) or "（默认）",
        "已配置" if api_key else "未配置",
    )
    started_at = time.perf_counter()
    try:
        resolved_custom_headers: Optional[dict[str, str]] = None
        if custom_headers is not None:
            resolved_custom_headers = await resolve_model_custom_headers(
                custom_headers,
                target_url=api_base_url,
                model_ref=f"test:{model_id}",
                user_info=user_info,
                expose_credential_name=True,
            )
            probe_secret_values.update(
                str(value).strip()
                for value in (resolved_custom_headers or {}).values()
                if str(value).strip()
            )
            if resolved_custom_headers:
                recorder.add(
                    "解析自定义请求头",
                    detail=f"{len(resolved_custom_headers)} 项",
                )
        if model_type == "embedding":
            recorder.add(
                "准备 Embedding 请求",
                detail=redact_secrets((api_base_url or "").strip()) or "使用供应商默认地址",
            )
            result = await _test_embedding_connection(
                provider=provider,
                model_id=model_id,
                api_key=api_key,
                api_base_url=api_base_url,
                custom_headers=resolved_custom_headers or {},
            )
            recorder.add("收到响应", detail=str(result.get("response") or ""))
            logger.info(
                "[model.test] ok model=%s type=embedding elapsed_ms=%s",
                model_id,
                _elapsed_ms(started_at),
            )
            return {**result, "steps": recorder.snapshot()}

        if model_type == "stt":
            from app.services.ai.stt_service import (
                STT_PROTOCOL_CHAT_INPUT_AUDIO,
                build_stt_target,
                test_stt_connection,
            )

            target = build_stt_target(
                provider=provider,
                model_id=model_id,
                api_base_url=api_base_url,
            )
            protocol_label = (
                "Chat Completions + input_audio"
                if target.protocol == STT_PROTOCOL_CHAT_INPUT_AUDIO
                else "OpenAI /audio/transcriptions"
            )
            recorder.add(
                "准备语音转文字探测请求",
                detail=f"协议={protocol_label}，地址={redact_secrets(target.url)}",
            )
            result = await test_stt_connection(
                provider=provider,
                model_id=model_id,
                api_key=api_key,
                api_base_url=api_base_url,
                custom_headers=resolved_custom_headers or {},
            )
            recorder.add("收到响应", detail=str(result.get("response") or ""))
            logger.info(
                "[model.test] ok model=%s type=stt elapsed_ms=%s",
                model_id,
                _elapsed_ms(started_at),
            )
            return {**result, "steps": recorder.snapshot()}

        from app.core.llm.client import get_llm_async
        from app.services.ai.runtime.agentscope.chat import chat_client_from_handle
        from app.services.ai.runtime.agentscope.messages import RuntimeContentBlock, RuntimeMessage

        llm_kwargs = dict(
            model=model_id,
            api_key=api_key,
            base_url=api_base_url,
            provider=provider,
            context_size=context_size,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            source="model.test",
            api_protocol=api_protocol or "chat_completions",
            # 管理端连接测试已解析好本次表单的 Key/URL/协议；若再按 model_id 反查
            # ai_models 表，空 api_key 会拿回原模型的密钥发往本次自定义 URL，
            # 已停用模型也会因 registry 拒绝而无法测试。
            skip_registry_lookup=True,
        )
        if thinking_enable is not None:
            llm_kwargs["thinking_enable"] = thinking_enable
        if thinking_capable is not None:
            llm_kwargs["thinking_capable"] = thinking_capable
        if reasoning_effort is not None or explicit_thinking_config:
            llm_kwargs["reasoning_effort"] = reasoning_effort
        if supported_reasoning_efforts is not None:
            llm_kwargs["supported_reasoning_efforts"] = supported_reasoning_efforts
        if explicit_thinking_config:
            llm_kwargs["explicit_thinking_config"] = True
        if custom_headers is not None:
            # 显式空映射也必须下传：编辑时清空全部 Header，不能回落到已保存配置。
            llm_kwargs["custom_headers"] = resolved_custom_headers or {}
        llm = await get_llm_async(**llm_kwargs)
        recorder.add(
            "创建 LLM 客户端",
            detail=redact_secrets((api_base_url or "").strip()) or "使用供应商默认地址",
        )

        if not llm:
            recorder.add("创建 LLM 客户端", status="failed", detail="无法创建 LLM 实例")
            logger.error("[model.test] failed model=%s reason=无法创建 LLM 实例", model_id)
            return {
                "status": "error",
                "message": "无法创建 LLM 实例，请检查配置。",
                "steps": recorder.snapshot(),
            }

        # Simple ping-style check
        import asyncio
        chat_client = chat_client_from_handle(llm)
        response = await asyncio.wait_for(
            chat_client.generate_text(
                [
                    RuntimeMessage(
                        role="user",
                        content=[RuntimeContentBlock(type="text", text="say 'pong'")],
                    )
                ]
            ),
            timeout=15.0,
        )
        response_text = str(response or "").strip()
        if not response_text:
            recorder.add("收到响应", status="failed", detail="响应内容为空")
            logger.warning(
                "[model.test] failed model=%s type=%s elapsed_ms=%s reason=空响应",
                model_id,
                model_type,
                _elapsed_ms(started_at),
            )
            return {
                "status": "error",
                "message": "模型返回了空内容，连接测试未通过",
                "steps": recorder.snapshot(),
            }
        masked_response_text = _redact_model_probe_text(
            response_text, probe_secret_values
        )
        recorder.add("收到响应", detail=_log_reason(masked_response_text, 60))

        logger.info(
            "[model.test] ok model=%s type=%s elapsed_ms=%s",
            model_id,
            model_type,
            _elapsed_ms(started_at),
        )
        return {
            "status": "success", 
            "message": "连接成功", 
            "response": masked_response_text[:100],
            "steps": recorder.snapshot(),
        }
    except ValueError as e:
        # 配置类错误（Base URL 缺失、供应商返回格式不符）本身已是可读中文，
        # 直接透出比套一层「调用失败」更有用。
        masked_error = _redact_model_probe_text(str(e), probe_secret_values)
        recorder.add("执行请求", status="failed", detail=masked_error)
        logger.warning(
            "[model.test] failed model=%s elapsed_ms=%s reason=%s",
            model_id,
            _elapsed_ms(started_at),
            _log_reason(masked_error),
        )
        return {
            "status": "error",
            "message": masked_error,
            "http_status": _exception_http_status(e),
            "steps": recorder.snapshot(),
        }
    except Exception as e:
        masked_error = _redact_model_probe_text(
            str(e) or "异常消息为空", probe_secret_values
        )
        recorder.add(f"{type(e).__name__}", status="failed", detail=masked_error)
        logger.error(
            "[model.test] failed model=%s type=%s elapsed_ms=%s reason=%s",
            model_id,
            type(e).__name__,
            _elapsed_ms(started_at),
            _log_reason(masked_error) or "（异常消息为空）",
        )
        return {
            "status": "error",
            "message": _redact_model_probe_text(
                describe_sdk_failure(e), probe_secret_values
            ),
            "http_status": _exception_http_status(e),
            "steps": recorder.snapshot(),
        }


def _embedding_request_url(
    *,
    provider: str | None,
    model_id: str,
    api_base_url: str | None,
) -> tuple[str, dict[str, str]]:
    normalized_provider = str(provider or "").strip().lower()
    if normalized_provider == "azure":
        chat_url, api_version = azure_openai_request_config(api_base_url, model_id)
        return f"{chat_url.rstrip('/')}/embeddings", {
            "api-key": "__azure__",
            "x-api-version": api_version,
        }

    base_url = (api_base_url or "").strip().rstrip("/")
    if not base_url:
        raise ValueError("请填写 API Base URL")
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("API Base URL 必须是有效的 HTTP/HTTPS 地址")

    from app.utils.model_providers import normalize_embedding_endpoint

    return normalize_embedding_endpoint(base_url), {}


async def _test_embedding_connection(
    *,
    provider: str | None,
    model_id: str,
    api_key: str | None,
    api_base_url: str | None,
    custom_headers: Optional[dict[str, str]] = None,
):
    request_url, special_headers = _embedding_request_url(
        provider=provider,
        model_id=model_id,
        api_base_url=api_base_url,
    )
    builtin_headers: dict[str, str] = {}
    if special_headers.get("api-key") == "__azure__":
        builtin_headers["api-key"] = api_key or ""
        api_version = special_headers["x-api-version"]
        separator = "&" if "?" in request_url else "?"
        request_url = f"{request_url}{separator}api-version={api_version}"
    elif api_key:
        builtin_headers["Authorization"] = f"Bearer {api_key}"
    headers = merge_headers_preserving_builtin(custom_headers, builtin_headers)

    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        response = await client.post(
            request_url,
            headers=headers,
            json={"model": model_id, "input": "ping"},
        )
        response.raise_for_status()
        payload = response.json()

    data = payload.get("data") if isinstance(payload, dict) else None
    embedding = data[0].get("embedding") if isinstance(data, list) and data else None
    if not isinstance(embedding, list) or not embedding:
        raise ValueError("供应商未返回有效 embedding")
    return {
        "status": "success",
        "message": "连接成功",
        "response": f"Embedding 维度: {len(embedding)}",
    }


@router.post("/test-config")
async def test_model_config(
    request: AIModelTestRequest,
    db: AsyncSession = Depends(get_db_session),
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """Test a model configuration from the add/edit form without saving it."""
    api_key = (request.api_key or "").strip() or None
    credential_id = str(request.api_key_credential_id or "").strip()
    if api_key and credential_id:
        raise HTTPException(status_code=400, detail="API Key 与凭据引用只能二选一")
    system_base_url = await get_system_llm_base_url()
    embedding_fallback_url = await get_embedding_legacy_fallback_base_url()
    resolved_base_url = resolve_effective_base_url_after_model_save(
        request.type,
        request.provider,
        request.api_base_url,
        system_base_url,
        embedding_fallback_url=embedding_fallback_url,
    )
    key_source = "form" if api_key else ""
    credential_name = None
    if not api_key and credential_id:
        await _ensure_credential_visible_to_user(db, credential_id, user)
        try:
            api_key = await resolve_model_credential_value(
                credential_id,
                session=db,
                target_url=resolved_base_url or None,
                model_ref=f"test-config:{request.model_id}",
            )
        except ModelCredentialError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        key_source = "credential"
        credential_name = _credential_name_of(await db.get(UserSecret, credential_id))
    elif not api_key and request.model_config_id:
        existing = await db.get(AIModel, request.model_config_id)
        if existing:
            if getattr(existing, "api_key_credential_id", None):
                await _ensure_credential_visible_to_user(
                    db, str(existing.api_key_credential_id), user
                )
            elif getattr(existing, "api_key", None) and not _saved_static_key_target_matches(
                existing,
                model_type=request.type,
                provider=request.provider,
                target_url=resolved_base_url,
                system_base_url=system_base_url,
                embedding_fallback_url=embedding_fallback_url,
            ):
                raise HTTPException(
                    status_code=400,
                    detail="目标地址已变更，不能沿用原模型已保存的 API Key；请重新填写 API Key 或选择凭据",
                )
            try:
                api_key = await resolve_model_api_key(
                    existing,
                    session=db,
                    target_url=resolved_base_url or None,
                ) or None
            except ModelCredentialError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if api_key:
                key_source = "saved"
            if getattr(existing, "api_key_credential_id", None):
                credential_name = _credential_name_of(
                    await db.get(UserSecret, str(existing.api_key_credential_id))
                )
    if not api_key:
        key_source = "system_default"

    custom_header_entries = request.custom_headers
    if custom_header_entries is None and request.model_config_id:
        existing_for_headers = await db.get(AIModel, request.model_config_id)
        if existing_for_headers is not None:
            custom_header_entries = _read_model_custom_headers_or_400(existing_for_headers)
            if not _saved_static_key_target_matches(
                existing_for_headers,
                model_type=request.type,
                provider=request.provider,
                target_url=resolved_base_url,
                system_base_url=system_base_url,
                embedding_fallback_url=embedding_fallback_url,
            ):
                custom_header_entries = _credential_only_custom_headers(
                    custom_header_entries
                )
    if custom_header_entries is None:
        custom_header_entries = []
    await _validate_custom_header_credentials(
        db,
        custom_header_entries,
        target_url=resolved_base_url,
        user=user,
    )

    test_thinking_kwargs = {}
    thinking_field_names = (
        "thinking_enable",
        "thinking_only",
        "allow_disable_thinking",
        "reasoning_effort",
        "supported_reasoning_efforts",
    )
    has_complete_thinking_config = (
        all(name in request.model_fields_set for name in thinking_field_names)
        and request.thinking_enable is not None
        and request.thinking_only is not None
        and request.allow_disable_thinking is not None
        and request.supported_reasoning_efforts is not None
    )
    if has_complete_thinking_config:
        resolved_thinking = resolve_reasoning_settings(
            thinking_enable=bool(request.thinking_enable),
            reasoning_effort=request.reasoning_effort,
            thinking_only=bool(request.thinking_only),
            allow_disable_thinking=(
                True
                if request.allow_disable_thinking is None
                else bool(request.allow_disable_thinking)
            ),
            supported_reasoning_efforts=request.supported_reasoning_efforts,
        )
        test_thinking_kwargs = {
            "thinking_enable": resolved_thinking.thinking_enable,
            "thinking_capable": bool(request.thinking_enable),
            "reasoning_effort": resolved_thinking.reasoning_effort,
            "supported_reasoning_efforts": request.supported_reasoning_efforts,
            "explicit_thinking_config": True,
        }

    return await _test_model_connection(
        model_id=request.model_id,
        model_type=request.type,
        provider=request.provider,
        api_key=api_key,
        api_base_url=resolved_base_url,
        context_size=request.context_size,
        max_output_tokens=request.max_output_tokens,
        temperature=request.temperature,
        key_source=key_source,
        credential_name=credential_name,
        api_protocol=request.api_protocol,
        custom_headers=custom_header_entries,
        user_info=user,
        **test_thinking_kwargs,
    )
