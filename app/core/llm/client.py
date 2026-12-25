import inspect
import logging
from dataclasses import dataclass
from typing import Optional, Any

from app.core.config import settings
from app.services.ai.runtime.agentscope.models import (
    AgentScopeModelConfig,
    _sampling_temperature,
    create_openai_chat_model,
    create_openai_response_model,
)
from app.services.ai.runtime.agentscope.request_timeout import (
    LLM_REQUEST_READ_TIMEOUT_KEY,
    parse_llm_request_read_timeout,
)
from app.services.ai.runtime.agentscope.stream_idle_guard import guard_model_stream_idle
from app.services.ai.model_credential_resolver import resolve_model_api_key
from app.core.context import get_execution_option
from app.services.ai.reasoning import UNSET, resolve_reasoning_settings
from app.services.ai.temperature import session_temperature_override
from app.schemas.ai_model import normalize_legacy_supported_reasoning_efforts

logger = logging.getLogger(__name__)


@dataclass
class AgentScopeLLMHandle:
    native_model: Any
    model_name: str
    temperature: float | None
    streaming: bool
    api_base_url: str | None = None
    tool_schemas: list[dict[str, Any]] | None = None
    # 业务来源标签（如 "chatbi.sql"），仅用于 Langfuse 排障与聚合，不参与模型调用。
    source: str | None = None

    @property
    def model(self) -> str:
        return self.model_name

    def bind_tools(self, tools: list[Any]) -> "AgentScopeLLMHandle":
        from app.services.ai.runtime.agentscope.chat import legacy_tools_to_openai_schemas

        return AgentScopeLLMHandle(
            native_model=self.native_model,
            model_name=self.model_name,
            temperature=self.temperature,
            streaming=self.streaming,
            api_base_url=self.api_base_url,
            tool_schemas=legacy_tools_to_openai_schemas(tools),
            source=self.source,
        )

    async def ainvoke(self, messages: Any):
        from app.services.ai.runtime.agentscope.chat import (
            chat_client_from_handle,
            compat_to_runtime_messages,
        )

        return await chat_client_from_handle(self).generate_message(
            compat_to_runtime_messages(messages),
            tools=self.tool_schemas,
        )

    async def astream(self, messages: Any):
        from app.services.ai.runtime.agentscope.chat import (
            chat_client_from_handle,
            compat_to_runtime_messages,
        )

        async for chunk in chat_client_from_handle(self).stream_messages(
            compat_to_runtime_messages(messages),
            tools=self.tool_schemas,
        ):
            yield chunk


class ConfigServiceProxy:
    @staticmethod
    async def get(key: str):
        from app.services.config_service import ConfigService

        return await ConfigService.get(key)


async def _lookup_ai_model_record(model: str):
    try:
        from app.services.ai.model_registry import lookup_registered_model

        return await lookup_registered_model(model)
    except Exception as exc:
        from app.services.ai.model_registry import ModelRegistryError

        if isinstance(exc, ModelRegistryError):
            raise
        logger.warning("Model registry lookup failed in get_llm_async: %s", exc)
        return None


def _parse_temperature(value: Any, default: float = 0.7) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


class LLMFactory:
    """
    Factory for creating AgentScope chat model handles.
    Centralizes LLM configuration and allows provider-compatible overrides.
    """

    @staticmethod
    def get_chat_model(
        streaming: bool = False,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        temperature: float | None = None,
        context_size: int | None = None,
        max_output_tokens: int | None = None,
        thinking_enable: bool = False,
        thinking_capable: bool = False,
        reasoning_effort: str | None = None,
        read_timeout: float | None = None,
        source: str | None = None,
        api_protocol: str | None = None,
        supported_reasoning_efforts: list[str] | tuple[str, ...] | None = None,
        custom_headers: dict[str, str] | None = None,
    ) -> AgentScopeLLMHandle:
        final_api_key = api_key or (settings.LLM_API_KEY if settings.LLM_API_KEY else None)
        final_base_url = base_url or (settings.LLM_BASE_URL if settings.LLM_BASE_URL else None)
        final_model = model or (settings.LLM_MODEL_NAME if settings.LLM_MODEL_NAME else "default-model")
        final_temp = (
            temperature
            if temperature is not None
            else (
                settings.LLM_TEMPERATURE
                if settings.LLM_TEMPERATURE is not None
                else 0.7
            )
        )

        masked_key = final_api_key[:8] + "***" if final_api_key else "None"
        logger.info(
            "Creating AgentScope OpenAI-compatible model: model=%s base_url=%s key=%s",
            final_model,
            final_base_url,
            masked_key,
        )

        protocol = "responses" if api_protocol == "responses" else "chat_completions"
        model_config = AgentScopeModelConfig(
            api_key=final_api_key,
            base_url=final_base_url,
            model=final_model,
            provider=provider,
            temperature=float(final_temp),
            streaming=streaming,
            context_size=context_size,
            max_output_tokens=max_output_tokens,
            thinking_enable=thinking_enable,
            thinking_capable=thinking_capable,
            reasoning_effort=reasoning_effort,
            read_timeout=read_timeout,
            api_protocol=protocol,
            supported_reasoning_efforts=(
                tuple(supported_reasoning_efforts)
                if supported_reasoning_efforts is not None
                else None
            ),
            custom_headers=(
                tuple((str(key), str(value)) for key, value in custom_headers.items())
                if custom_headers
                else ()
            ),
        )
        if protocol == "responses":
            native_model = create_openai_response_model(model_config)
        else:
            native_model = create_openai_chat_model(model_config)

        return AgentScopeLLMHandle(
            # 应用层兜底：httpx 的 read timeout 语义是「相邻两次数据到达的间隔」，
            # 网关心跳或中间层只要持续有字节到达就不再成立——真实故障里它一次都没
            # 触发过，会话被死死锁住十分钟。这里按 chunk 间隔自己兜一层。
            # 放在这里而不是 get_llm_async：同步的 get_llm 也走这个方法，
            # 而主助手链路正是从那条路进来的。
            native_model=guard_model_stream_idle(native_model, read_timeout),
            model_name=final_model,
            temperature=_sampling_temperature(model_config),
            streaming=streaming,
            api_base_url=final_base_url,
            source=source,
        )


def get_llm(streaming: bool = False, **kwargs) -> AgentScopeLLMHandle:
    return LLMFactory.get_chat_model(streaming=streaming, **kwargs)


async def get_llm_async(streaming: bool = False, **kwargs) -> Optional[AgentScopeLLMHandle]:
    """
    Asynchronously create an AgentScope LLM handle.

    Priority:
    1. kwargs overrides
    2. ai_models table lookup if model name matches
    3. system_configs / environment fallback
    """
    # 管理端连接测试已经解析了本次表单的 key / base_url / protocol。若继续按 model_id
    # 反查 ai_models，空 api_key 会回填原模型的密钥并发往本次填写的 URL，已停用模型
    # 也会被 registry 拒绝而无法测试。需要环境兜底时仍保留下面的系统默认配置回退。
    skip_registry_lookup = bool(kwargs.pop("skip_registry_lookup", False))
    ignore_session_reasoning_overrides = bool(
        kwargs.pop("ignore_session_reasoning_overrides", False)
    )
    # 内部链路（意图识别等）用这个开关声明「不要跟随用户的采样温度」。
    ignore_session_temperature = bool(
        kwargs.pop("ignore_session_temperature", False)
    )
    explicit_thinking_config = bool(
        kwargs.pop("explicit_thinking_config", False)
    )
    custom_headers_provided = "custom_headers" in kwargs
    custom_headers = kwargs.get("custom_headers")
    reasoning_effort_was_provided = "reasoning_effort" in kwargs
    db_model_name = await ConfigServiceProxy.get("llm_model_name")
    model = kwargs.get("model") or db_model_name or settings.LLM_MODEL_NAME or "default-model"

    api_key = kwargs.get("api_key")
    base_url = kwargs.get("base_url")
    context_size = kwargs.get("context_size")
    max_output_tokens = kwargs.get("max_output_tokens")
    provider = kwargs.get("provider")
    api_protocol = kwargs.get("api_protocol")
    thinking_enable = kwargs.get("thinking_enable")
    thinking_capable = kwargs.get("thinking_capable")
    reasoning_effort = kwargs.get("reasoning_effort")
    supported_reasoning_efforts = kwargs.get("supported_reasoning_efforts")

    ai_model = None
    if not skip_registry_lookup:
        lookup_result = _lookup_ai_model_record(model)
        ai_model = await lookup_result if inspect.isawaitable(lookup_result) else lookup_result
    if ai_model and api_protocol is None:
        api_protocol = getattr(ai_model, "api_protocol", None)
    if ai_model:
        base_url = base_url or getattr(ai_model, "api_base_url", None)
        provider = provider or getattr(ai_model, "provider", None)
        from app.utils.model_providers import resolve_effective_llm_base_url

        system_base_url = str(await ConfigServiceProxy.get("llm_base_url") or "").strip()
        if not system_base_url:
            system_base_url = str(getattr(settings, "LLM_BASE_URL", None) or "").strip()
        effective_target_url = resolve_effective_llm_base_url(
            provider,
            base_url,
            system_base_url,
        )
        if effective_target_url and not base_url:
            base_url = effective_target_url
        if not api_key:
            # 凭据引用失败会抛 ModelCredentialError —— 绝不能回退到系统默认 Key；
            # 先推导出最终实际请求地址（含 provider 默认地址或系统 llm_base_url 回退），
            # 确保白名单校验的目标域名与实际发起请求的域名完全一致。
            api_key = await resolve_model_api_key(
                ai_model,
                target_url=effective_target_url,
                expose_credential_name=False,
            )
        model = getattr(ai_model, "model_id", model)
        context_size = (
            context_size
            if context_size is not None
            else getattr(ai_model, "context_size", None)
        )
        max_output_tokens = (
            max_output_tokens
            if max_output_tokens is not None
            else getattr(ai_model, "max_output_tokens", None)
        )
        registered_thinking_enable = bool(getattr(ai_model, "thinking_enable", False))
        if thinking_capable is not None:
            registered_thinking_enable = bool(thinking_capable)
        thinking_capable = registered_thinking_enable
        registered_reasoning_effort = getattr(ai_model, "reasoning_effort", None)
        if supported_reasoning_efforts is None:
            supported_reasoning_efforts = getattr(
                ai_model,
                "supported_reasoning_efforts",
                None,
            )
        supported_reasoning_efforts = normalize_legacy_supported_reasoning_efforts(
            supported_reasoning_efforts
        )
        if explicit_thinking_config:
            # test-config already resolved the form's effective thinking state;
            # do not re-apply the registered model's defaults on top of it.
            thinking_enable = bool(thinking_enable)
        else:
            reasoning_settings = resolve_reasoning_settings(
                thinking_enable=registered_thinking_enable,
                reasoning_effort=registered_reasoning_effort,
                thinking_only=bool(getattr(ai_model, "thinking_only", False)),
                allow_disable_thinking=bool(getattr(ai_model, "allow_disable_thinking", True)),
                supported_reasoning_efforts=supported_reasoning_efforts,
                overrides={
                    "thinking_enable": (
                        thinking_enable
                        if thinking_enable is not None
                        else (
                            UNSET
                            if ignore_session_reasoning_overrides
                            else get_execution_option("thinking_enable", UNSET)
                        )
                    ),
                    "reasoning_effort": (
                        reasoning_effort
                        if reasoning_effort is not None
                        else (
                            UNSET
                            if ignore_session_reasoning_overrides
                            else get_execution_option("reasoning_effort", UNSET)
                        )
                    ),
                },
            )
            thinking_enable = reasoning_settings.thinking_enable
            reasoning_effort = reasoning_settings.reasoning_effort
            if reasoning_effort_was_provided and kwargs.get("reasoning_effort") is None:
                reasoning_effort = None
    elif supported_reasoning_efforts is not None:
        supported_reasoning_efforts = normalize_legacy_supported_reasoning_efforts(
            supported_reasoning_efforts
        )

    if not api_key:
        api_key = await ConfigServiceProxy.get("llm_api_key") or settings.LLM_API_KEY
    if not base_url:
        base_url = await ConfigServiceProxy.get("llm_base_url") or settings.LLM_BASE_URL

    if ai_model is not None and not custom_headers_provided:
        from app.services.ai.model_custom_headers import resolve_model_custom_headers

        custom_headers = await resolve_model_custom_headers(
            getattr(ai_model, "custom_headers", None),
            target_url=base_url,
            model_ref=model,
        )

    db_temp = await ConfigServiceProxy.get("llm_temperature")
    # 显式入参 > 会话级覆盖 > 系统全局：会话覆盖此前在这条通道上被完全忽略，
    # 导致同一个输入框温度开关在不同链路行为不一致。
    requested_temp = kwargs.get("temperature")
    if requested_temp is None and not ignore_session_temperature:
        requested_temp = session_temperature_override()
    if requested_temp is None:
        requested_temp = db_temp
    temperature = _parse_temperature(
        requested_temp,
        default=_parse_temperature(settings.LLM_TEMPERATURE, default=0.7),
    )

    if not api_key:
        logger.error("LLM API Key is missing for model '%s'. Cannot create LLM instance.", model)
        return None

    source = kwargs.get("source")
    read_timeout = kwargs.get("read_timeout")
    if read_timeout is None:
        read_timeout = parse_llm_request_read_timeout(
            await ConfigServiceProxy.get(LLM_REQUEST_READ_TIMEOUT_KEY)
        )

    factory_kwargs = {
        "streaming": streaming,
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "provider": provider,
        "temperature": temperature,
        "read_timeout": read_timeout,
    }
    if provider is None:
        factory_kwargs.pop("provider")
    if context_size is not None:
        factory_kwargs["context_size"] = context_size
    if max_output_tokens is not None:
        factory_kwargs["max_output_tokens"] = max_output_tokens
    if thinking_enable is not None:
        factory_kwargs["thinking_enable"] = thinking_enable
    if thinking_capable is not None:
        factory_kwargs["thinking_capable"] = thinking_capable
    if reasoning_effort is not None:
        factory_kwargs["reasoning_effort"] = reasoning_effort
    if supported_reasoning_efforts is not None:
        factory_kwargs["supported_reasoning_efforts"] = supported_reasoning_efforts
    if api_protocol and api_protocol != "chat_completions":
        factory_kwargs["api_protocol"] = api_protocol
    if source is not None:
        factory_kwargs["source"] = source
    if custom_headers:
        factory_kwargs["custom_headers"] = dict(custom_headers)

    return LLMFactory.get_chat_model(**factory_kwargs)
