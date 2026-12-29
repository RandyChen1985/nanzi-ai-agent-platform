import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional, Dict
from app.schemas.agent import ChatConfig
from app.core.llm.client import get_llm
from app.services.config_service import ConfigService
from app.schemas.ai_model import normalize_legacy_supported_reasoning_efforts
from app.services.ai.model_registry import ModelRegistryError, lookup_registered_model
from app.services.ai.model_credential_resolver import (
    ModelCredentialError,
    resolve_model_api_key,
)
from app.services.ai.reasoning import UNSET, resolve_reasoning_settings
from app.services.ai.temperature import resolve_effective_temperature
from app.services.ai.runtime.agentscope.request_timeout import (
    LLM_REQUEST_READ_TIMEOUT_KEY,
    parse_llm_request_read_timeout,
)
from app.core.context import get_execution_option

logger = logging.getLogger(__name__)

# 数据集目录的字符预算。超过后省略 Table Details 明细——它是目录里唯一随「表数量」
# 线性膨胀的部分；表术语列表仍保留，细节交给 get_dataset_schema 按需拉取。
_DATASET_MENU_DETAIL_BUDGET = 12000

# 目录提示词版本。目录在 Redis 里缓存 90 天，改动 header / 字段说明这类**文案**后，
# 旧缓存会让新文案整整 90 天不生效（改代码、重启都看不出来）。改文案时递增这里，
# 缓存 key 随之变化，下一次请求重新生成。
_DATASET_MENU_CACHE_VERSION = "v2"


@dataclass(frozen=True)
class RuntimeModelInfo:
    """Non-sensitive description of the model selected for the current phase."""

    configured_model: str
    effective_model_id: str
    source: str
    phase: str = "primary_agent"
    is_fallback: bool = False
    fallback_reason: Optional[str] = None
    resolution_status: str = "direct"
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    context_size: Optional[int] = None
    max_output_tokens: Optional[int] = None
    provider: Optional[str] = None
    api_protocol: str = "chat_completions"
    thinking_enable: bool = False
    thinking_capable: bool = False
    reasoning_effort: str | None = None
    thinking_only: bool = False
    allow_disable_thinking: bool = True
    supported_reasoning_efforts: tuple[str, ...] = ()
    # 模型引用的凭据不可用时的原因；非空时调用方不得退回系统默认 api_key。
    # 不进 public_dict（密钥来源错误只给调用方，不随可观测性数据外发）。
    credential_error: str | None = None
    # 内部字段：注册模型记录本身，供 get_configured_llm 按当前用户解析
    # custom_headers。禁止进入 public_dict / 观测载荷；repr 也不输出。
    registered_model: Any = field(default=None, repr=False, compare=False)
    # 内部字段：已在解析期校验并解密的自定义请求头（None 表示尚未解析，() 表示无自定义头）。
    # 禁止进入 public_dict / 观测载荷；repr 也不输出。
    resolved_custom_headers: Optional[tuple[tuple[str, str], ...]] = field(
        default=None, repr=False, compare=False
    )

    def public_dict(self) -> Dict[str, object]:
        payload: Dict[str, object] = {
            "configured_model": self.configured_model,
            "effective_model_id": self.effective_model_id,
            "source": self.source,
            "phase": self.phase,
            "is_fallback": self.is_fallback,
            "resolution_status": self.resolution_status,
        }
        has_extended_runtime_metadata = any(
            (
                self.context_size is not None,
                self.max_output_tokens is not None,
                self.provider is not None,
                self.thinking_enable,
                self.thinking_capable,
                self.reasoning_effort is not None,
                self.thinking_only,
                not self.allow_disable_thinking,
                bool(self.supported_reasoning_efforts),
            )
        )
        if has_extended_runtime_metadata:
            payload.update(
                {
                    "context_size": self.context_size,
                    "max_output_tokens": self.max_output_tokens,
                    "provider": self.provider,
                    "thinking_enable": self.thinking_enable,
                    "thinking_capable": self.thinking_capable,
                    "reasoning_effort": self.reasoning_effort,
                    "thinking_only": self.thinking_only,
                    "allow_disable_thinking": self.allow_disable_thinking,
                    "supported_reasoning_efforts": list(self.supported_reasoning_efforts),
                }
            )
        if self.api_protocol != "chat_completions":
            payload["api_protocol"] = self.api_protocol
        if self.fallback_reason:
            payload["fallback_reason"] = self.fallback_reason
        return payload


async def _lookup_registered_model(model: str):
    """Look up an active model alias without exposing its credentials."""
    try:
        return await lookup_registered_model(model)
    except Exception as exc:
        if isinstance(exc, ModelRegistryError):
            raise
        logger.warning("Failed to lookup runtime model registry: %s", exc)
        raise


async def _probe_custom_headers_credential_issue(
    raw_custom_headers: Any,
    *,
    target_url: Optional[str],
) -> Optional[str]:
    """无解密、不写审计流水的自定义请求头健康探测（供 RouteStep 预解析使用）。

    与 ``agent_model_health.load_model_registry`` 保持同源口径：
    校验密文结构与凭据可用性/域名白名单，但不触发凭据明文解密和流水写入。
    """
    from app.services.ai.model_custom_headers import (
        decrypt_model_custom_headers,
        normalize_model_custom_headers,
    )

    try:
        if isinstance(raw_custom_headers, str):
            entries = decrypt_model_custom_headers(raw_custom_headers)
        elif isinstance(raw_custom_headers, (list, tuple)):
            entries = normalize_model_custom_headers(raw_custom_headers)
        else:
            entries = []
    except ValueError as exc:
        return str(exc)

    header_cids = [
        (str(entry.get("name") or "").strip(), str(entry.get("credential_id") or "").strip())
        for entry in entries
        if isinstance(entry, dict) and str(entry.get("credential_id") or "").strip()
    ]
    if not header_cids:
        return None

    from sqlalchemy import select
    from app.core.orm import AsyncSessionLocal
    from app.models.secret import UserSecret
    from app.services.ai.model_credential_resolver import (
        _read_allow_external_host,
        model_credential_issue,
    )

    allow_external = await _read_allow_external_host()
    cids = {cid for _, cid in header_cids}
    async with AsyncSessionLocal() as session:
        secrets = (
            await session.execute(select(UserSecret).where(UserSecret.id.in_(cids)))
        ).scalars().all()
    by_id = {str(secret.id): secret for secret in secrets}
    for header_name, header_cid in header_cids:
        issue = model_credential_issue(
            by_id.get(header_cid),
            target_url=target_url,
            allow_external_host=allow_external,
            check_host=True,
        )
        if issue:
            label = f"自定义请求头「{header_name}」" if header_name else "自定义请求头"
            return f"{label}{issue}"
    return None


async def _build_registered_runtime_model_info(
    *,
    registered: Any,
    configured_model: str,
    source: str,
    phase: str,
    is_fallback: bool,
    fallback_reason: Optional[str],
    resolution_status: str,
    execution_options: Optional[Dict[str, object]],
    get_val: Any,
    probe_only: bool = False,
) -> RuntimeModelInfo:
    reasoning_overrides = {
        key: (
            (execution_options or {}).get(key)
            if key in (execution_options or {})
            else get_execution_option(key, UNSET)
        )
        for key in ("thinking_enable", "reasoning_effort")
    }
    credential_error: str | None = None
    from app.utils.model_providers import resolve_effective_llm_base_url

    system_base_url = str(get_val("llm_base_url", None) or "").strip()
    if not system_base_url:
        try:
            from app.core.config import settings

            system_base_url = str(getattr(settings, "LLM_BASE_URL", None) or "").strip()
        except Exception:
            system_base_url = ""
    effective_base_url = resolve_effective_llm_base_url(
        getattr(registered, "provider", None),
        getattr(registered, "api_base_url", None),
        system_base_url,
    )
    try:
        resolved_api_key = await resolve_model_api_key(
            registered,
            target_url=effective_base_url,
            expose_credential_name=False,
        )
    except ModelCredentialError as exc:
        # 凭据引用失败不能悄悄回退到手填 api_key / 系统默认密钥。把原因挂在
        # RuntimeModelInfo 上，由真正要创建 LLM 的 get_configured_llm 统一抛出。
        resolved_api_key = None
        credential_error = str(exc)
        logger.warning(
            "Model credential unavailable model=%s: %s",
            configured_model,
            credential_error,
        )
    effective_model_id = str(getattr(registered, "model_id", None) or configured_model)
    resolved_custom_headers: Optional[tuple[tuple[str, str], ...]] = None
    raw_custom_headers = getattr(registered, "custom_headers", None)
    if credential_error is None and raw_custom_headers:
        if probe_only:
            header_issue = await _probe_custom_headers_credential_issue(
                raw_custom_headers,
                target_url=effective_base_url,
            )
            if header_issue:
                credential_error = header_issue
                logger.warning(
                    "Model custom headers credential unavailable (probe) model=%s: %s",
                    configured_model,
                    credential_error,
                )
        else:
            from app.services.ai.model_custom_headers import resolve_model_custom_headers

            try:
                header_map = await resolve_model_custom_headers(
                    raw_custom_headers,
                    target_url=effective_base_url,
                    model_ref=effective_model_id,
                )
                resolved_custom_headers = tuple(
                    (str(key), str(value)) for key, value in (header_map or {}).items()
                )
            except (ModelCredentialError, ValueError) as exc:
                credential_error = str(exc)
                logger.warning(
                    "Model custom headers credential unavailable model=%s: %s",
                    configured_model,
                    credential_error,
                )
    elif credential_error is None and not probe_only:
        resolved_custom_headers = ()
    thinking_capable = bool(getattr(registered, "thinking_enable", False))
    reasoning_defaults = resolve_reasoning_settings(
        thinking_enable=thinking_capable,
        reasoning_effort=getattr(registered, "reasoning_effort", None),
        thinking_only=bool(getattr(registered, "thinking_only", False)),
        allow_disable_thinking=bool(getattr(registered, "allow_disable_thinking", True)),
        supported_reasoning_efforts=getattr(registered, "supported_reasoning_efforts", None),
        overrides=reasoning_overrides,
    )
    return RuntimeModelInfo(
        configured_model=configured_model,
        effective_model_id=effective_model_id,
        source=source,
        phase=phase,
        is_fallback=is_fallback,
        fallback_reason=fallback_reason,
        resolution_status=resolution_status,
        api_key=resolved_api_key,
        credential_error=credential_error,
        base_url=effective_base_url,
        context_size=getattr(registered, "context_size", None),
        max_output_tokens=getattr(registered, "max_output_tokens", None),
        provider=getattr(registered, "provider", None),
        api_protocol=str(
            getattr(registered, "api_protocol", None) or "chat_completions"
        ),
        thinking_enable=reasoning_defaults.thinking_enable,
        thinking_capable=thinking_capable,
        reasoning_effort=reasoning_defaults.reasoning_effort,
        thinking_only=bool(getattr(registered, "thinking_only", False)),
        allow_disable_thinking=bool(getattr(registered, "allow_disable_thinking", True)),
        supported_reasoning_efforts=tuple(
            normalize_legacy_supported_reasoning_efforts(
                getattr(registered, "supported_reasoning_efforts", None)
            )
        ),
        registered_model=registered,
        resolved_custom_headers=resolved_custom_headers,
    )


async def _try_fallback_to_system_default_model(
    *,
    configured_model: str,
    fallback_reason: str,
    phase: str,
    execution_options: Optional[Dict[str, object]],
    get_val: Any,
    probe_only: bool = False,
) -> Optional[RuntimeModelInfo]:
    """智能体绑定模型不可用时，尝试解析健康的系统默认 LLM 模型。

    仅在系统默认模型已配置、与失败主模型不同、且本身在注册表中存在、已启用、
    凭据与 API Key 均可用时返回回退结果；否则返回 None，由调用方按原失败处理。
    """
    default_model = str(get_val("llm_model_name", "") or "").strip()
    if not default_model:
        try:
            from app.core.config import settings

            default_model = str(getattr(settings, "LLM_MODEL_NAME", "") or "").strip()
        except Exception:
            default_model = ""
    if not default_model or default_model == configured_model:
        return None

    try:
        default_registered = await _lookup_registered_model(default_model)
    except Exception as exc:
        logger.warning(
            "System default model '%s' unavailable while falling back from '%s': %s",
            default_model,
            configured_model,
            exc,
        )
        return None

    if default_registered is None:
        return None

    fallback_info = await _build_registered_runtime_model_info(
        registered=default_registered,
        configured_model=configured_model,
        source="system_default",
        phase=phase,
        is_fallback=True,
        fallback_reason=fallback_reason,
        resolution_status="fallback_system_default",
        execution_options=execution_options,
        get_val=get_val,
        probe_only=probe_only,
    )
    if fallback_info.credential_error:
        return None

    global_api_key = str(get_val("llm_api_key", "") or "").strip()
    if not global_api_key:
        try:
            from app.core.config import settings

            global_api_key = str(getattr(settings, "LLM_API_KEY", "") or "").strip()
        except Exception:
            global_api_key = ""
    if not fallback_info.api_key and not global_api_key:
        return None

    logger.warning(
        "Agent configured model '%s' unavailable (%s); falling back to system default model '%s'",
        configured_model,
        fallback_reason,
        fallback_info.effective_model_id,
    )
    return fallback_info


async def resolve_runtime_model_info(
    *,
    config: Optional[ChatConfig] = None,
    model_override: Optional[str] = None,
    execution_options: Optional[Dict[str, object]] = None,
    phase: str = "primary_agent",
    is_fallback: bool = False,
    probe_only: bool = False,
) -> RuntimeModelInfo:
    """Resolve the public, effective model identity using the LLM priority order."""
    llm_config = await ConfigService.get_all_from_db()

    def get_val(key: str, default: str) -> str:
        return llm_config.get(key, {}).get("value") or default

    explicit_request_model = (execution_options or {}).get("model")
    request_model = explicit_request_model or get_execution_option("model")
    if model_override:
        configured_model = str(model_override)
        source = "runtime_override"
    elif request_model:
        configured_model = str(request_model)
        source = "request_override"
    elif config and config.model_name:
        configured_model = str(config.model_name)
        source = "agent_config"
    else:
        configured_model = str(get_val("llm_model_name", "deepseek-chat"))
        source = "system_default"

    try:
        registered = await _lookup_registered_model(configured_model)
    except ModelRegistryError as exc:
        if source == "agent_config":
            from app.services.ai.model_registry import (
                ModelDisabledError,
                ModelNameAmbiguousError,
            )

            reason = (
                "已禁用"
                if isinstance(exc, ModelDisabledError)
                else "存在多个同名记录"
                if isinstance(exc, ModelNameAmbiguousError)
                else "不可用"
            )
            fallback_info = await _try_fallback_to_system_default_model(
                configured_model=configured_model,
                fallback_reason=reason,
                phase=phase,
                execution_options=execution_options,
                get_val=get_val,
                probe_only=probe_only,
            )
            if fallback_info is not None:
                return fallback_info
        raise
    except Exception:
        return RuntimeModelInfo(
            configured_model=configured_model,
            effective_model_id=configured_model,
            source=source,
            phase=phase,
            is_fallback=is_fallback,
            resolution_status="registry_unresolved",
        )

    if registered is not None:
        info = await _build_registered_runtime_model_info(
            registered=registered,
            configured_model=configured_model,
            source=source,
            phase=phase,
            is_fallback=is_fallback,
            fallback_reason=None,
            resolution_status="registry_resolved",
            execution_options=execution_options,
            get_val=get_val,
            probe_only=probe_only,
        )
        if info.credential_error and source == "agent_config":
            fallback_info = await _try_fallback_to_system_default_model(
                configured_model=configured_model,
                fallback_reason="引用的凭据不可用",
                phase=phase,
                execution_options=execution_options,
                get_val=get_val,
                probe_only=probe_only,
            )
            if fallback_info is not None:
                return fallback_info
        if not info.api_key and not info.credential_error and source == "agent_config":
            global_api_key = str(get_val("llm_api_key", "") or "").strip()
            if not global_api_key:
                try:
                    from app.core.config import settings

                    global_api_key = str(getattr(settings, "LLM_API_KEY", "") or "").strip()
                except Exception:
                    global_api_key = ""
            if not global_api_key:
                fallback_info = await _try_fallback_to_system_default_model(
                    configured_model=configured_model,
                    fallback_reason="未配置 API Key",
                    phase=phase,
                    execution_options=execution_options,
                    get_val=get_val,
                    probe_only=probe_only,
                )
                if fallback_info is not None:
                    return fallback_info
        return info

    if source == "agent_config":
        fallback_info = await _try_fallback_to_system_default_model(
            configured_model=configured_model,
            fallback_reason="未在当前环境注册",
            phase=phase,
            execution_options=execution_options,
            get_val=get_val,
            probe_only=probe_only,
        )
        if fallback_info is not None:
            return fallback_info

    return RuntimeModelInfo(
        configured_model=configured_model,
        effective_model_id=configured_model,
        source=source,
        phase=phase,
        is_fallback=is_fallback,
        resolution_status="direct",
    )

class AgentConfigProvider:
    """
    Handles LLM instantiation and environment configuration for Agents.
    """
    
    @staticmethod
    async def get_configured_llm(
        streaming: bool = True, 
        config: Optional[ChatConfig] = None,
        model_override: Optional[str] = None,
        temp_override: Optional[float] = None,
        source: Optional[str] = None,
    ):
        """
        Instantiates an AgentScope LLM based on system config, agent-specific overrides, or runtime overrides.
        
        Priority:
        1. Runtime Override (model_override/temp_override from Tool Runtime Config)
        2. Execution Options (per-request overrides: chat turn or scheduled task)
        3. Agent Config (ChatConfig)
        4. System Defaults
        """
        # Fetch dynamic config from DB
        llm_config = await ConfigService.get_all_from_db()
        
        def get_val(key, default):
            return llm_config.get(key, {}).get("value") or default

        runtime_model_info = await resolve_runtime_model_info(
            config=config,
            model_override=model_override,
        )
        if getattr(runtime_model_info, "credential_error", None):
            raise ModelCredentialError(
                f"模型「{runtime_model_info.configured_model}」引用的凭据不可用："
                f"{runtime_model_info.credential_error}"
            )

        # Check Execution Options Context Overrides
        from app.core.context import get_execution_option

        # 1. Model Name Priority (centralized in resolve_runtime_model_info)
        model = runtime_model_info.effective_model_id

        # 2. Temperature Priority：与工具卡片/审计轨迹共用同一套解析口径。
        temperature = resolve_effective_temperature(
            tool_temperature=temp_override,
            session_temperature=get_execution_option("temperature"),
            config_temperature=getattr(config, "temperature", None) if config else None,
            global_temperature=get_val("llm_temperature", None),
        )

        api_key = get_val("llm_api_key", None)
        base_url = get_val("llm_base_url", None)

        # 3. Model registry credentials are kept out of the public metadata payload.
        if runtime_model_info.api_key:
            api_key = runtime_model_info.api_key
        if runtime_model_info.base_url:
            base_url = runtime_model_info.base_url

        llm_kwargs = {
            "streaming": streaming,
            "api_key": api_key,
            "base_url": base_url,
            "model": model,
            "temperature": temperature,
        }
        if runtime_model_info.provider is not None:
            llm_kwargs["provider"] = runtime_model_info.provider
        if runtime_model_info.context_size is not None:
            llm_kwargs["context_size"] = runtime_model_info.context_size
        if runtime_model_info.max_output_tokens is not None:
            llm_kwargs["max_output_tokens"] = runtime_model_info.max_output_tokens
        llm_kwargs["thinking_enable"] = runtime_model_info.thinking_enable
        llm_kwargs["thinking_capable"] = runtime_model_info.thinking_capable
        llm_kwargs["reasoning_effort"] = runtime_model_info.reasoning_effort
        supported_reasoning_efforts = getattr(
            runtime_model_info,
            "supported_reasoning_efforts",
            (),
        )
        if supported_reasoning_efforts:
            llm_kwargs["supported_reasoning_efforts"] = list(
                supported_reasoning_efforts
            )
        api_protocol = getattr(runtime_model_info, "api_protocol", None) or "chat_completions"
        if api_protocol != "chat_completions":
            llm_kwargs["api_protocol"] = api_protocol
        # 优先复用解析期已校验并解密好的 custom_headers，避免重复查库与重复解密；
        # 测试/旧调用方的轻量 runtime info 若未带该字段则退回现场解析。
        cached_headers = getattr(runtime_model_info, "resolved_custom_headers", None)
        if cached_headers is not None:
            if cached_headers:
                llm_kwargs["custom_headers"] = dict(cached_headers)
        elif getattr(runtime_model_info, "registered_model", None) is not None:
            from app.services.ai.model_custom_headers import resolve_model_custom_headers

            custom_headers = await resolve_model_custom_headers(
                getattr(runtime_model_info.registered_model, "custom_headers", None),
                target_url=base_url,
                model_ref=model,
            )
            if custom_headers:
                llm_kwargs["custom_headers"] = custom_headers
        # 复用上面已加载的 llm_config，避免每轮为超时单独再查一次配置。
        llm_kwargs["read_timeout"] = parse_llm_request_read_timeout(
            get_val(LLM_REQUEST_READ_TIMEOUT_KEY, None)
        )
        # 供 Langfuse 直调 span 标注来源；为 None 时不下传，保持原行为。
        if source is not None:
            llm_kwargs["source"] = source

        return get_llm(**llm_kwargs)

    @staticmethod
    async def get_synthesis_llm(
        streaming: bool = True, 
        config: Optional[ChatConfig] = None
    ):
        """
        Instantiates the LLM specifically for the Synthesis (final response) phase.
        
        Fallback Logic:
        1. Synthesis-specific config (synthesis_model_name)
        2. Primary Agent config (model_name)
        3. System Defaults
        """
        if config and config.synthesis_model_name:
            # Use synthesis-specific overrides; if synthesis model is unavailable, fall back to primary/default.
            try:
                return await AgentConfigProvider.get_configured_llm(
                    streaming=streaming,
                    config=config,
                    model_override=config.synthesis_model_name,
                    temp_override=config.synthesis_temperature
                )
            except (ModelRegistryError, ModelCredentialError, ValueError) as exc:
                logger.warning(
                    "Synthesis model '%s' unavailable (%s); falling back to primary/default model",
                    config.synthesis_model_name,
                    exc,
                )
        
        # Default fallback to primary model
        return await AgentConfigProvider.get_configured_llm(
            streaming=streaming,
            config=config
        )

    @staticmethod
    async def get_fallback_llm(
        streaming: bool = True,
        config: Optional[ChatConfig] = None,
        exclude_model: Optional[str] = None,
    ):
        """Fallback native model for AgentScope ModelConfig: system default only."""
        try:
            llm_config = await ConfigService.get_all_from_db()
        except Exception:
            llm_config = {}

        def get_val(key, default=None):
            return llm_config.get(key, {}).get("value") or default

        candidate = get_val("llm_model_name")
        if not candidate or (exclude_model and candidate == exclude_model):
            return None
        try:
            return await AgentConfigProvider.get_configured_llm(
                streaming=streaming,
                config=config,
                model_override=candidate,
            )
        except Exception:
            return None

    @staticmethod
    def _dataset_menu_header(count: int, *, include_table_details: bool = True) -> str:
        """目录开头的引导语。

        模型需要三件它自己推不出来的事：这是「按当前账号权限过滤后」的完整范围、
        越界（列出未出现的数据集/表）是违规的，以及**表名出现不等于这张表可查**。
        缺了第三句，目录会把数据集下的全部表平铺出来（``search_datasets`` 只按
        数据集级授权过滤），模型就照着全部表写 SQL，直到执行时被表级门禁拦下。

        降级时字段说明要跟着变，否则会告诉模型一个正文里并不存在的字段。
        """
        if count <= 0:
            return "【当前用户有权访问的数据集】\n"
        fields = (
            "字段含义：Dataset=数据集标识，Display Name=中文名称，Description=用途说明，"
            "Includes Tables=表术语"
        )
        if include_table_details:
            fields += "，Table Details=表描述"
        fields += "，Metrics=指标名。\n"
        detail_hint = "" if include_table_details else "表结构细节请调用 get_dataset_schema 获取。\n"
        return (
            f"【当前用户有权访问的数据集】共 {count} 个，已按当前账号的数据权限过滤，是本轮可查询的完整范围。\n"
            "只能使用这里列出的数据集：未列出的数据集一律视为无权访问，不要假设其存在，也不要编造表名或指标名。\n"
            "注意 Includes Tables / Table Details 列出的是数据集内的全部表，不代表每一张都对当前账号开放"
            "——表级、字段级授权收窄不体现在本目录里。用户问「我能查哪些表/字段」「我有没有某个数据集的权限」，"
            "或准备查询但不确定范围时，要调用 list_accessible_datasets（可带 keyword 或 dataset_id）查看 permission 摘要，"
            "并如实转述 tables.visible/total、columns、row、expires_at 与 note；"
            "不能因为表名出现在目录里就承诺可以查询。\n"
            f"{fields}{detail_hint}"
        )

    @staticmethod
    def _format_dataset_menu(
        datasets: list,
        *,
        include_table_details: bool = True,
        max_table_desc_len: Optional[int] = None,
        max_metrics_per_dataset: Optional[int] = None,
    ) -> str:
        """把授权数据集渲染成目录文本。

        - ``max_table_desc_len`` / ``max_metrics_per_dataset`` 用于第一级渐进裁剪：
          保留 ``Table Details`` 结构，但裁剪过长的单表描述和单数据集指标数；
        - ``include_table_details=False`` 用于极端体积超预算时兜底降级：省掉表描述明细，
          但保留表术语列表，模型仍能选中数据集、把表名当检索线索。
        """
        menu = AgentConfigProvider._dataset_menu_header(
            len(datasets), include_table_details=include_table_details
        )
        if not datasets:
            # 中文引导语与英文旧标记并存：Redis 里 90 天 TTL 内可能还有旧格式缓存，
            # menu_has_authorized_datasets 两种都要认。
            return menu + "  (No authorized datasets available)\n"

        for ds in datasets:
            name = getattr(ds, "name", "unknown")
            display_name = str(getattr(ds, "display_name", "") or "").strip()
            desc = getattr(ds, "description", "No description")
            tags = getattr(ds, "tags", [])

            tag_str = f" [{', '.join(tags)}]" if isinstance(tags, list) and tags else ""
            menu += f"- Dataset: {name}{tag_str}\n"
            if display_name and display_name != name:
                menu += f"  Display Name: {display_name}\n"
            menu += f"  Description: {desc}\n"

            active_tables = [
                tbl for tbl in (getattr(ds, "tables", None) or [])
                if getattr(tbl, "status", 1) != 0
            ]
            table_terms: list[str] = []
            for tbl in active_tables:
                term = str(getattr(tbl, "term", None) or getattr(tbl, "physical_name", "") or "").strip()
                if term:
                    table_terms.append(term)
            if table_terms:
                menu += f"  Includes Tables: {', '.join(table_terms)}\n"
                if include_table_details:
                    menu += "  Table Details:\n"
                    for tbl in active_tables:
                        term = str(
                            getattr(tbl, "term", None) or getattr(tbl, "physical_name", "") or ""
                        ).strip()
                        if not term:
                            continue
                        table_desc = re.sub(
                            r"\s+",
                            " ",
                            str(getattr(tbl, "description", "") or "").strip(),
                        )
                        if (
                            table_desc
                            and max_table_desc_len is not None
                            and max_table_desc_len > 0
                            and len(table_desc) > max_table_desc_len
                        ):
                            table_desc = table_desc[:max_table_desc_len] + "…"
                        if table_desc:
                            menu += f"    - {term}: {table_desc}\n"
                        else:
                            menu += f"    - {term}\n"

            metrics = [
                m for m in (getattr(ds, "metrics", None) or [])
                if getattr(m, "display_name", None) or getattr(m, "name", None)
            ]
            if metrics:
                metric_labels = [
                    str(getattr(m, "display_name", None) or getattr(m, "name", "")).strip()
                    for m in metrics
                ]
                metric_labels = [label for label in metric_labels if label]
                if metric_labels:
                    if (
                        max_metrics_per_dataset is not None
                        and max_metrics_per_dataset > 0
                        and len(metric_labels) > max_metrics_per_dataset
                    ):
                        total_metrics = len(metric_labels)
                        shown = ", ".join(metric_labels[:max_metrics_per_dataset])
                        menu += f"  Metrics: {shown} (共{total_metrics}项)\n"
                    else:
                        menu += f"  Metrics: {', '.join(metric_labels)}\n"

            menu += "\n"
        return menu

    @staticmethod
    async def _generate_dataset_menu_content(user_id: Optional[int] = None, is_admin: bool = False) -> str:
        """
        Internal method to generate the dataset menu string from DB, filtered by permissions and status.
        """
        try:
            from app.core.orm import AsyncSessionLocal
            from app.services.metadata_service import MetadataService

            async with AsyncSessionLocal() as session:
                # 使用 MetadataService.search_datasets 进行权限和状态过滤 (status=1 为启用)
                datasets = await MetadataService.search_datasets(
                    session,
                    query=None,
                    user_id=user_id,
                    is_admin=is_admin,
                    status=1 # 仅限启用状态
                )

            dataset_list = list(datasets or [])
            full_menu = AgentConfigProvider._format_dataset_menu(dataset_list)
            if len(full_menu) <= _DATASET_MENU_DETAIL_BUDGET:
                return full_menu

            trimmed_menu = AgentConfigProvider._format_dataset_menu(
                dataset_list,
                include_table_details=True,
                max_table_desc_len=60,
                max_metrics_per_dataset=15,
            )
            if len(trimmed_menu) <= _DATASET_MENU_DETAIL_BUDGET:
                logger.info(
                    "[dataset_menu] 目录 %s 字符超过预算 %s，已渐进截断单表描述与指标数"
                    "（压缩后 %s 字符，数据集 %s 个）",
                    len(full_menu),
                    _DATASET_MENU_DETAIL_BUDGET,
                    len(trimmed_menu),
                    len(dataset_list),
                )
                return trimmed_menu

            compact_menu = AgentConfigProvider._format_dataset_menu(
                dataset_list, include_table_details=False
            )
            logger.warning(
                "[dataset_menu] 目录 %s 字符超过预算 %s，已省略 Table Details 明细"
                "（压缩后 %s 字符，数据集 %s 个）",
                len(full_menu),
                _DATASET_MENU_DETAIL_BUDGET,
                len(compact_menu),
                len(dataset_list),
            )
            return compact_menu
        except Exception as e:
            logger.error(f"Failed to load dataset menu internally: {e}")
            return (
                AgentConfigProvider._dataset_menu_header(0)
                + "（目录加载失败：请勿假设任何数据集可用，必要时如实说明暂时无法确认可查范围。）"
            )

    @staticmethod
    async def get_dataset_menu(user_id: Optional[int] = None, is_admin: bool = False, force_refresh: bool = False) -> str:
        """
        Fetches authorized datasets to assist LLM reasoning. Cached via Redis per user.
        """
        from app.core.redis import get_redis
        redis = await get_redis()
        
        # 1. Try Cache (按用户隔离，admin 共享一个 key)
        # 键必须走 dataset_menu_cache_key：权限失效侧也用它，两处自己拼就会漂移
        cache_key = AgentConfigProvider.dataset_menu_cache_key(
            user_id=user_id, is_admin=is_admin
        )
        if not force_refresh:
            try:
                if redis:
                    cached_menu = await redis.get(cache_key)
                    if cached_menu:
                        return cached_menu
            except Exception as e:
                logger.warning(f"Redis error for dataset menu: {e}")

        # 2. Cache Miss: Fetch from DB
        content = await AgentConfigProvider._generate_dataset_menu_content(user_id, is_admin)

        # 3. Save to Cache (TTL: 90 days)
        try:
            if redis:
                await redis.set(cache_key, content, ex=90 * 24 * 60 * 60)
        except Exception as e:
            logger.warning(f"Redis set error: {e}")
        
        return content

    @staticmethod
    async def refresh_dataset_menu(*, warm_up: bool = True):
        """
        Force invalidate the dataset menu and portal navigation caches.
        Should be called when datasets/tables/metrics are modified.

        指标等逐条保存接口会被批量导入/推荐逐条循环调用（见 SmartMetricModal、
        SmartImportWizard），因此提供 ``warm_up=False`` 跳过门户导航预热：预热会
        对活跃用户逐个调用 LLM，逐条触发会把一次批量保存放大成 N 次全量预热。
        导航缓存本身仍会被清空，下一位用户打开门户时按需生成。
        """
        from app.core.redis import get_redis
        from app.services.dataset_navigation_service import DatasetNavigationService

        try:
            redis = await get_redis()
            if redis:
                async for key in redis.scan_iter(match="agent:dataset_menu:*", count=200):
                    await redis.delete(key)
                await redis.delete("agent:dataset_menu")
            await DatasetNavigationService.invalidate_all_navigation_caches()
            logger.info("Dataset menu and navigation caches invalidated.")
            if warm_up:
                # 异步启动后台预热任务，温和预热最近活跃用户的门户缓存
                import asyncio
                asyncio.create_task(DatasetNavigationService.warm_up_navigation_caches_background())
        except Exception as e:
            logger.error(f"Failed to refresh dataset menu cache: {e}")

    @staticmethod
    def dataset_menu_cache_key(user_id: Optional[int] = None, is_admin: bool = False) -> str:
        """数据集菜单缓存键的唯一构造入口。

        批量清权限缓存（``PermissionService._invalidate_user_caches_bulk``）需要**直接构造**
        这个键来做 pipeline 删除——不能再逐用户调 ``invalidate_dataset_menu_cache``，那条路
        每用户还要额外付一次全库 SCAN。键格式因此必须单点维护：这里改了，批量侧自动跟随，
        不会出现「单用户清了、批量没清」的静默不一致（表现为改完权限 1 小时内不生效）。
        """
        scope_key = "admin" if is_admin else user_id or "anon"
        return f"agent:dataset_menu:{_DATASET_MENU_CACHE_VERSION}:{scope_key}"

    @staticmethod
    async def invalidate_dataset_menu_cache(user_id: Optional[int] = None, is_admin: bool = False):
        """
        Invalidate dataset menu cache for a specific user.
        """
        from app.core.redis import get_redis
        try:
            redis = await get_redis()
            if redis:
                cache_key = AgentConfigProvider.dataset_menu_cache_key(
                    user_id=user_id, is_admin=is_admin
                )
                await redis.delete(cache_key)
                logger.info(f"Dataset menu cache invalidated for key: {cache_key}")
            from app.services.dataset_navigation_service import DatasetNavigationService
            await DatasetNavigationService.invalidate_navigation_cache_for_user(
                user_id=user_id,
                is_admin=is_admin,
            )
        except Exception as e:
            logger.warning(f"Failed to invalidate dataset menu cache for user {user_id}: {e}")
