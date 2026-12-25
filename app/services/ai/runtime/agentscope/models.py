from __future__ import annotations

import asyncio
import copy
import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.services.ai.runtime.agentscope.request_timeout import (
    build_llm_request_timeout,
)
from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
    sanitize_tool_call_arguments,
    sanitize_response_input_items,
)
from app.services.ai.runtime.agentscope.tool_schema_sanitize import (
    sanitize_tool_schemas,
)


logger = logging.getLogger(__name__)


_CLOSING_ASYNC_HTTPX_CLIENT_CLASS: Any = None


def _build_async_http_client(**kwargs: Any) -> httpx.AsyncClient:
    """Create the explicit SDK http client without losing GC-time cleanup."""
    global _CLOSING_ASYNC_HTTPX_CLIENT_CLASS
    if _CLOSING_ASYNC_HTTPX_CLIENT_CLASS is None:
        try:
            from openai import DefaultAsyncHttpxClient as base_client
        except ImportError:  # pragma: no cover - 兼容较老 openai 版本
            base_client = httpx.AsyncClient  # type: ignore[assignment]

        class _ClosingAsyncHttpxClient(base_client):  # type: ignore[misc, valid-type]
            def __del__(self) -> None:
                # DefaultAsyncHttpxClient itself has no __del__; mirror OpenAI's
                # internal wrapper so an explicit http_client still gets closed
                # when the owning model/client is garbage-collected.
                try:
                    # __init__ 可能中途抛错，此时 _state 尚未建立，不能直接访问 is_closed。
                    if self.is_closed:
                        return
                    asyncio.get_running_loop().create_task(self.aclose())
                except Exception:
                    pass

        _CLOSING_ASYNC_HTTPX_CLIENT_CLASS = _ClosingAsyncHttpxClient

    return _CLOSING_ASYNC_HTTPX_CLIENT_CLASS(**kwargs)


#: ``agentscope`` 按需导入（见 ``create_openai_chat_model``），因此净化 formatter 的
#: 类也要延迟定义；但只定义一次，保证 ``type(model.formatter)`` 稳定（可断言、可 isinstance）。
_SANITIZING_FORMATTER_CLASS: Any = None


def _sanitizing_formatter_class() -> Any:
    global _SANITIZING_FORMATTER_CLASS
    if _SANITIZING_FORMATTER_CLASS is None:
        from agentscope.formatter import OpenAIChatFormatter

        class SanitizingOpenAIChatFormatter(OpenAIChatFormatter):
            """在交给上游之前收敛畸形的 tool_call arguments。"""

            async def format(self, msgs: Any, *args: Any, **kwargs: Any) -> Any:
                formatted = await super().format(msgs, *args, **kwargs)
                return sanitize_tool_call_arguments(formatted)

        _SANITIZING_FORMATTER_CLASS = SanitizingOpenAIChatFormatter
    return _SANITIZING_FORMATTER_CLASS


def sanitizing_formatter() -> Any:
    """构造带 tool_call arguments 净化的 OpenAI formatter。

    formatter 的 ``format()`` 产物**就是**请求 body，所以净化必须放在这一层：
    上游 vLLM 回放历史时会无保护地 ``json.loads`` 每条 assistant tool call 的
    ``arguments``，一处畸形就让整轮 400 且会话不可恢复（详见
    ``tool_call_arguments_sanitize`` 模块注释）。放在 formatter 里意味着所有入口
    （主模型 / fallback / 各 runner）自动生效，不依赖调用方记得清洗。
    """
    return _sanitizing_formatter_class()()


_SANITIZING_RESPONSE_FORMATTER_CLASS: Any = None


def _sanitizing_response_formatter_class() -> Any:
    global _SANITIZING_RESPONSE_FORMATTER_CLASS
    if _SANITIZING_RESPONSE_FORMATTER_CLASS is None:
        from agentscope.formatter import OpenAIResponseFormatter

        class SanitizingOpenAIResponseFormatter(OpenAIResponseFormatter):
            """在交给 Responses API 之前收敛畸形的 function_call arguments。"""

            async def format(self, msgs: Any, *args: Any, **kwargs: Any) -> Any:
                formatted = await super().format(msgs, *args, **kwargs)
                return sanitize_response_input_items(formatted)

        _SANITIZING_RESPONSE_FORMATTER_CLASS = SanitizingOpenAIResponseFormatter
    return _SANITIZING_RESPONSE_FORMATTER_CLASS


def sanitizing_response_formatter() -> Any:
    """构造 Responses 输入项带 function_call arguments 净化的 formatter。"""
    return _sanitizing_response_formatter_class()()



def _is_forced_tool_choice(tool_choice: Any) -> bool:
    mode = getattr(tool_choice, "mode", None)
    if mode is None and isinstance(tool_choice, str):
        mode = tool_choice
    return tool_choice is not None and mode not in {"auto", "none"}


#: 上游「拒绝这个 tool_choice」的通用措辞。第三方 OpenAI 兼容网关不说
#: ``required``/``object``，常见文案是 ``Thinking mode does not support this
#: tool_choice``，只认前一组关键字会把这类 400 当成无关错误直接上抛。
_TOOL_CHOICE_REJECTION_MARKERS = (
    "required",
    "object",
    "does not support",
    "not support",
    "unsupported",
    "not allowed",
    "invalid",
    "rejected",
)


def _is_thinking_tool_choice_error(error: BaseException) -> bool:
    response = getattr(error, "response", None)
    status_code = getattr(response, "status_code", None)
    if status_code is not None and status_code != 400:
        return False

    body = getattr(error, "body", None)
    error_text = f"{error} {body or ''}".lower()
    return (
        "tool_choice" in error_text
        and any(
            marker in error_text
            for marker in ("thinking", "thirking", "reasoning")
        )
        and any(
            marker in error_text for marker in _TOOL_CHOICE_REJECTION_MARKERS
        )
    )


@dataclass(frozen=True)
class AgentScopeModelConfig:
    api_key: str | None
    base_url: str | None
    model: str
    temperature: float = 0.0
    streaming: bool = True
    max_retries: int = 3
    context_size: int | None = None
    max_output_tokens: int | None = None
    provider: str | None = None
    api_protocol: str = "chat_completions"
    thinking_enable: bool = False
    thinking_capable: bool = False
    reasoning_effort: str | None = None
    #: 注册模型声明支持的推理档位；None 表示调用方未提供，不能推断支持 ``none``。
    supported_reasoning_efforts: tuple[str, ...] | None = None
    #: HTTP read timeout（chunk 间隔）秒数；None 表示使用平台默认值。
    read_timeout: float | None = None
    #: 模型请求的附加 HTTP Header（已按当前用户/凭据解析）。用 tuple 保持
    #: frozen dataclass 可哈希，同时不改变配置对象的不可变语义。
    custom_headers: tuple[tuple[str, str], ...] = ()


_THINKING_TEMPERATURE_SAFE_PROVIDERS = frozenset(
    {
        "deepseek",
        "kimi",
        "zhipu",
        "dashscope",
        "siliconflow",
        "volcengine",
        "volces",
        "ollama",
    }
)


def _supports_none_reasoning_effort(config: AgentScopeModelConfig) -> bool:
    return any(
        str(effort or "").strip().lower() == "none"
        for effort in (config.supported_reasoning_efforts or ())
    )


def _response_reasoning_params(
    config: AgentScopeModelConfig,
) -> tuple[bool, str | None]:
    """Resolve ``(thinking_enable, reasoning_effort)`` sent to Responses API.

    When a thinking-capable model has thinking turned off for this request and
    declares ``"none"`` in ``supported_reasoning_efforts``, omit-reasoning
    would fall back to the model's default effort rather than disabling
    thinking (and rejects ``temperature`` with HTTP 400).  Send explicit
    ``effort="none"`` as the actual off switch instead.
    """
    if config.thinking_enable:
        return True, config.reasoning_effort
    if config.thinking_capable and _supports_none_reasoning_effort(config):
        return True, "none"
    return False, None


def _sampling_temperature(config: AgentScopeModelConfig) -> float | None:
    """Return the temperature safe to send for this model call.

    OpenAI-compatible reasoning models reject ``temperature`` unless reasoning
    is explicitly disabled (``reasoning.effort == "none"``).  Providers known to
    accept thinking temperature (Kimi/DeepSeek/GLM…), and ``effort=none``,
    keep the configured temperature.  ``reasoning_effort=None`` means "model
    default" — which may still reason — so it is not treated as disabled.
    """
    if _normalized_provider(config) in _THINKING_TEMPERATURE_SAFE_PROVIDERS:
        return config.temperature
    effort = str(config.reasoning_effort or "").strip().lower()
    if config.thinking_enable and effort != "none":
        return None
    if (
        not config.thinking_enable
        and config.thinking_capable
        and config.api_protocol == "responses"
        and not _supports_none_reasoning_effort(config)
    ):
        return None
    return config.temperature


def _chat_template_kwargs(config: AgentScopeModelConfig) -> dict[str, Any] | None:
    """Build legacy template controls for custom OpenAI-compatible gateways.

    Thinking-capable models that default to reasoning still need an explicit
    ``false`` so omitting the field does not leave thinking on.
    """
    if not config.thinking_enable and not config.thinking_capable:
        return None
    kwargs: dict[str, Any] = {
        "thinking": bool(config.thinking_enable),
        "enable_thinking": bool(config.thinking_enable),
    }
    if config.thinking_enable and config.reasoning_effort is not None:
        kwargs["reasoning_effort"] = config.reasoning_effort
    return kwargs


_THINKING_TYPE_PROVIDERS = frozenset({"kimi", "zhipu", "volcengine", "volces"})
_ENABLE_THINKING_PROVIDERS = frozenset({"dashscope", "siliconflow"})


def _normalized_provider(config: AgentScopeModelConfig) -> str:
    return str(config.provider or "").strip().lower()


def _is_deepseek_provider(config: AgentScopeModelConfig) -> bool:
    """DeepSeek 官方与兼容网关统一用 ``thinking.type`` 开关思考。

    这里刻意不看模型名：渠道上可以出现 ``deepseek-v4.1-flash`` 之类未登记
    名字，按名字白名单判断会让「关闭思考」整段不下发，上游继续按默认思考跑。
    """
    return _normalized_provider(config) == "deepseek"


def _thinking_protocol(config: AgentScopeModelConfig) -> str | None:
    """Resolve the request-body protocol without exposing it to users.

    The registry owns whether a model is thinking-capable. For known providers
    we only emit their documented extension when that capability is enabled;
    unknown/custom gateways retain the historical template compatibility path.
    """
    provider = _normalized_provider(config)
    if _is_deepseek_provider(config):
        return "thinking_type" if config.thinking_capable else None
    if provider in _THINKING_TYPE_PROVIDERS:
        return "thinking_type" if config.thinking_capable else None
    if provider in _ENABLE_THINKING_PROVIDERS:
        return "enable_thinking" if config.thinking_capable else None
    if provider == "ollama":
        return "ollama_think" if config.thinking_capable else None
    if provider in {"", "other"}:
        return "legacy"
    return None


def _request_extra_body(config: AgentScopeModelConfig) -> dict[str, Any] | None:
    protocol = _thinking_protocol(config)
    if protocol == "thinking_type":
        return {
            "thinking": {
                "type": "enabled" if config.thinking_enable else "disabled",
            },
        }
    if protocol == "enable_thinking":
        return {"enable_thinking": bool(config.thinking_enable)}
    if protocol == "ollama_think":
        return {"think": bool(config.thinking_enable)}
    if protocol == "legacy":
        template_kwargs = _chat_template_kwargs(config)
        if template_kwargs:
            return {"chat_template_kwargs": template_kwargs}
    return None


def _disabled_request_extra_body(
    protocol: str | None,
    legacy_chat_template_kwargs: dict[str, Any],
) -> dict[str, Any]:
    """Build the protocol-specific body used by a thinking-off retry."""
    if protocol == "thinking_type":
        return {"thinking": {"type": "disabled"}}
    if protocol == "enable_thinking":
        return {"enable_thinking": False}
    if protocol == "ollama_think":
        return {"think": False}
    if protocol == "legacy":
        return {"chat_template_kwargs": dict(legacy_chat_template_kwargs)}
    return {}


_MAX_FAILURE_DETAIL_CHARS = 1000


def _extract_failure_detail(
    exc: BaseException,
) -> tuple[Any, str | None, str | None]:
    """提取上游失败的可排查信息：HTTP 状态码 / 错误码 / 响应摘要。"""
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)

    code: str | None = None
    upstream: str | None = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            raw_code = error.get("code") or error.get("type")
            if raw_code:
                code = str(raw_code)
            message = error.get("message")
            if message:
                upstream = str(message)
        elif body.get("message"):
            upstream = str(body["message"])
        if upstream is None:
            try:
                upstream = json.dumps(body, ensure_ascii=False, default=str)
            except Exception:
                upstream = None

    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)

    if upstream is None:
        response = getattr(exc, "response", None)
        text = getattr(response, "text", None)
        if text:
            upstream = str(text)

    if upstream is None:
        upstream = str(exc) or None

    if upstream is not None:
        upstream = upstream[:_MAX_FAILURE_DETAIL_CHARS]

    return status, code, upstream


def _describe_request(request_kwargs: dict[str, Any]) -> str:
    """描述请求形状（不含消息正文与凭据），用于把失败定位到具体调用。"""
    messages = request_kwargs.get("messages") or []
    tools = request_kwargs.get("tools") or []
    tool_choice = request_kwargs.get("tool_choice")
    mode = getattr(tool_choice, "mode", None)
    if mode is None and isinstance(tool_choice, str):
        mode = tool_choice

    parts = [f"messages={len(messages)}", f"tools={len(tools)}"]
    if mode:
        parts.append(f"tool_choice={mode}")
    extra_body = request_kwargs.get("extra_body")
    if isinstance(extra_body, dict) and extra_body:
        parts.append("extra_body=" + ",".join(sorted(map(str, extra_body))))
    return " ".join(parts)


def _log_model_call_failure(
    model: Any,
    exc: BaseException,
    *,
    phase: str,
    request_kwargs: dict[str, Any] | None = None,
) -> None:
    """记录一次模型调用失败的上游详情。

    主模型失败后 AgentScope 会静默降级到 fallback，异常被丢弃，日志里只剩
    "exhausted all N attempt(s)"。这里在平台自己的调用边界补上留痕。

    只记录，绝不改变控制流：记录过程本身的任何异常都在此处兜住，最差退化成
    一条最小日志。
    """
    model_name = str(getattr(model, "model", None) or "unknown")
    try:
        base_url = str(
            getattr(getattr(model, "credential", None), "base_url", None)
            or "unknown"
        )
        status, code, upstream = _extract_failure_detail(exc)
        logger.warning(
            "[AgentScope] Model call failed: model=%s base_url=%s phase=%s "
            "status=%s error_type=%s error_code=%s request=%s upstream=%s",
            model_name,
            base_url,
            phase,
            status if status is not None else "-",
            type(exc).__name__,
            code or "-",
            _describe_request(request_kwargs or {}),
            upstream or "-",
        )
    except BaseException:
        try:
            logger.warning(
                "[AgentScope] Model call failed: model=%s phase=%s error_type=%s",
                model_name,
                phase,
                type(exc).__name__,
            )
        except BaseException:
            pass


async def _log_stream_failures(stream: Any, model: Any) -> Any:
    """透传流式响应，只在中途失败时补一条失败日志。"""
    try:
        async for item in stream:
            yield item
    except Exception as exc:
        _log_model_call_failure(model, exc, phase="stream")
        raise


def _wrap_stream_failures(result: Any, model: Any) -> Any:
    if not hasattr(result, "__aiter__"):
        return result
    return _log_stream_failures(result, model)


def create_openai_chat_model(config: AgentScopeModelConfig):
    if not config.api_key:
        raise ValueError(f"LLM API Key is missing for model '{config.model}'")

    try:
        from agentscope.credential import OpenAICredential
        from agentscope.model import OpenAIChatModel
    except Exception as exc:
        raise RuntimeError(
            "AgentScope OpenAI chat model dependencies are not available"
        ) from exc

    thinking_protocol = _thinking_protocol(config)
    chat_template_kwargs = (
        _chat_template_kwargs(config)
        if thinking_protocol == "legacy"
        else None
    )
    request_extra_body = _request_extra_body(config)

    class PlatformOpenAIChatModel(OpenAIChatModel):
        """Keep native AgentScope parameters and inject request controls."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._chat_template_kwargs = dict(chat_template_kwargs or {})
            self._request_extra_body = copy.deepcopy(request_extra_body or {})
            self._thinking_protocol = thinking_protocol
            # formatter 的 format() 产物就是请求 body，默认换成带 arguments
            # 净化的版本；显式传入的 formatter 尊重调用方（例如别家协议）。
            if kwargs.get("formatter") is None:
                kwargs["formatter"] = sanitizing_formatter()
            super().__init__(*args, **kwargs)

        def _format_tools(self, tools: Any, tool_choice: Any) -> Any:
            """在 AgentScope 展平 ``$ref`` 之后、发请求之前净化工具 schema。

            上游启用 constrained decoding 时会整体编译 tools schema，任何非法约束
            （如 ``required`` 引用了未定义的属性）都会让整单请求 400——43 个工具里
            1 个坏 schema 就能废掉整轮对话。这里只做语义等价的修复并把问题点名到
            具体工具；不改工具集合，也不动其它关键字。
            """
            formatted_tools, formatted_tool_choice = super()._format_tools(
                tools,
                tool_choice,
            )
            return sanitize_tool_schemas(formatted_tools), formatted_tool_choice

        async def _call_api_once(self, *args: Any, **kwargs: Any) -> Any:
            request_kwargs = dict(kwargs)
            # 思考协议下上游拒收「强制调用某个工具」：本地已开启思考时，
            # 这里先把强制约束摘掉，避免整轮请求 400。
            if (
                self._thinking_protocol == "thinking_type"
                and self.parameters.thinking_enable
                and _is_forced_tool_choice(request_kwargs.get("tool_choice"))
            ):
                request_kwargs.pop("tool_choice", None)
            if self.parameters.temperature is None and "temperature" in request_kwargs:
                request_kwargs.pop("temperature", None)
            if self._request_extra_body:
                extra_body = dict(request_kwargs.get("extra_body") or {})
                for key, value in self._request_extra_body.items():
                    if key == "chat_template_kwargs":
                        extra_body.setdefault(key, copy.deepcopy(value))
                    else:
                        extra_body[key] = copy.deepcopy(value)
                request_kwargs["extra_body"] = extra_body
            return await super()._call_api(*args, **request_kwargs)

        async def _call_api(self, *args: Any, **kwargs: Any) -> Any:
            import openai

            try:
                result = await self._call_api_once(*args, **kwargs)
            except openai.BadRequestError as exc:
                tool_choice = kwargs.get("tool_choice")
                # 不绑定 ``parameters.thinking_enable``：本地配置与上游真实状态
                # 可能错位（例如注册表默认非思考、渠道却按思考运行），那种情况
                # 恰恰最需要这一次降级重试。
                if not (
                    _is_forced_tool_choice(tool_choice)
                    and _is_thinking_tool_choice_error(exc)
                ):
                    _log_model_call_failure(
                        self,
                        exc,
                        phase="request",
                        request_kwargs=kwargs,
                    )
                    raise

                logger.warning(
                    "[AgentScope] Provider rejected forced tool_choice in "
                    "thinking mode; retrying model=%s with thinking disabled "
                    "for this request",
                    self.model,
                )
                fallback = copy.copy(self)
                fallback.parameters = self.parameters.model_copy(
                    update={
                        "thinking_enable": False,
                        "reasoning_effort": None,
                    },
                )
                fallback._chat_template_kwargs = dict(self._chat_template_kwargs)
                fallback._chat_template_kwargs.update(
                    {
                        "thinking": False,
                        "enable_thinking": False,
                    },
                )
                fallback._chat_template_kwargs.pop("reasoning_effort", None)
                fallback._request_extra_body = _disabled_request_extra_body(
                    fallback._thinking_protocol,
                    fallback._chat_template_kwargs,
                )
                fallback_kwargs = dict(kwargs)
                fallback_extra_body = dict(fallback_kwargs.get("extra_body") or {})
                for key in ("thinking", "enable_thinking", "think"):
                    fallback_extra_body.pop(key, None)
                if fallback._thinking_protocol == "legacy":
                    fallback_chat_template_kwargs = dict(
                        fallback_extra_body.get("chat_template_kwargs") or {},
                    )
                    fallback_chat_template_kwargs.update(
                        fallback._chat_template_kwargs,
                    )
                    fallback_extra_body["chat_template_kwargs"] = (
                        fallback_chat_template_kwargs
                    )
                else:
                    fallback_extra_body.pop("chat_template_kwargs", None)
                    fallback_extra_body.update(
                        copy.deepcopy(fallback._request_extra_body),
                    )
                fallback_kwargs["extra_body"] = fallback_extra_body
                from agentscope.tool import ToolChoice

                fallback_kwargs["tool_choice"] = ToolChoice(mode="auto")
                try:
                    result = await fallback._call_api_once(*args, **fallback_kwargs)
                except Exception as retry_exc:
                    _log_model_call_failure(
                        self,
                        retry_exc,
                        phase="thinking-off-retry",
                        request_kwargs=fallback_kwargs,
                    )
                    raise
            except Exception as exc:
                _log_model_call_failure(
                    self,
                    exc,
                    phase="request",
                    request_kwargs=kwargs,
                )
                raise

            return _wrap_stream_failures(result, self)

    parameters = OpenAIChatModel.Parameters(
        temperature=_sampling_temperature(config),
        max_tokens=config.max_output_tokens,
        thinking_enable=config.thinking_enable,
        reasoning_effort=config.reasoning_effort,
    )
    # AgentScope 拥有重试预算，SDK 自身重试会与之相乘，因此关闭。
    # timeout 必须显式给全四项：httpx 的 Timeout 在「无默认值且未给全」时会抛
    # ValueError，而 SDK 默认的 600s read timeout 会让业务层重试来不及执行。
    # OpenAI SDK 默认跟随重定向。Azure 模式把凭据放在自定义 ``api-key`` 头里，
    # httpx 跨域重定向只会移除 Authorization，仍会把 api-key 发给白名单外域名。
    # 显式禁用重定向，让 3xx 直接暴露为配置/网络错误。
    request_timeout = build_llm_request_timeout(config.read_timeout)
    # 自定义 http_client 必须自己带 timeout；OpenAI client 的 timeout 属性
    # 不会写回外部传入的 http_client，实际请求使用的是后者。
    http_client_kwargs: dict[str, Any] = {"follow_redirects": False}
    if request_timeout is not None:
        http_client_kwargs["timeout"] = request_timeout
    # 自己补回 SDK 默认客户端的 GC 关闭钩子，避免生产路径每次创建模型
    # 都遗留一个未关闭的 httpx.AsyncClient。
    http_client = _build_async_http_client(**http_client_kwargs)
    client_kwargs: dict[str, Any] = {
        "max_retries": 0,
        "http_client": http_client,
    }
    if request_timeout is not None:
        client_kwargs["timeout"] = request_timeout
    if config.custom_headers:
        from app.services.ai.model_custom_headers import merge_headers_preserving_builtin

        sanitized_headers = merge_headers_preserving_builtin(
            dict(config.custom_headers),
            {},
        )
        if sanitized_headers:
            client_kwargs["default_headers"] = sanitized_headers

    model_kwargs = {
        "credential": OpenAICredential(
            api_key=config.api_key,
            base_url=config.base_url,
        ),
        "model": config.model,
        "stream": config.streaming,
        "parameters": parameters,
        "max_retries": config.max_retries,
        "client_kwargs": client_kwargs,
    }
    if _normalized_provider(config) == "azure":
        from app.utils.model_providers import azure_openai_request_config
        from app.services.ai.model_custom_headers import merge_headers_preserving_builtin

        azure_base_url, api_version = azure_openai_request_config(
            config.base_url,
            config.model,
        )
        model_kwargs["credential"] = OpenAICredential(
            api_key=config.api_key,
            base_url=azure_base_url,
        )
        azure_headers = merge_headers_preserving_builtin(
            dict(config.custom_headers) if config.custom_headers else None,
            {"api-key": config.api_key},
        )
        model_kwargs["client_kwargs"].update({
            "default_headers": azure_headers,
            "default_query": {"api-version": api_version},
        })
    if config.context_size is not None:
        model_kwargs["context_size"] = config.context_size

    return PlatformOpenAIChatModel(
        **model_kwargs,
    )


def create_openai_response_model(config: AgentScopeModelConfig):
    """创建 AgentScope 原生 OpenAI Responses 模型，并保留平台请求保护。

    Responses 只使用 OpenAI 标准参数（temperature / max_output_tokens /
    reasoning.effort）；Chat 渠道的私有 thinking extra_body（例如
    thinking.type、chat_template_kwargs）形态不兼容，不能安全透传。
    """
    if not config.api_key:
        raise ValueError(f"LLM API Key is missing for model '{config.model}'")

    try:
        from agentscope.credential import OpenAICredential
        from agentscope.model import OpenAIChatModel, OpenAIResponseModel
    except Exception as exc:
        raise RuntimeError(
            "AgentScope OpenAI Responses model dependencies are not available"
        ) from exc

    class PlatformOpenAIResponseModel(OpenAIResponseModel):
        """在原生 Responses API 上保留平台的工具 schema 与参数净化。"""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            if kwargs.get("formatter") is None:
                kwargs["formatter"] = sanitizing_response_formatter()
            super().__init__(*args, **kwargs)

        def _format_tools(self, tools: Any, tool_choice: Any) -> Any:
            # Responses 的顶层 tools 形如 {"type":"function","name":...}，
            # 平台净化器与 Chat 路径共用 Chat 形态输入，故这里做等价转回。
            if tools:
                tools = OpenAIChatModel._flatten_tool_schemas(tools)
            formatted_tools, formatted_tool_choice = super()._format_tools(
                tools,
                tool_choice,
            )
            if not formatted_tools:
                return formatted_tools, formatted_tool_choice
            chat_style_tools = [
                {
                    "type": "function",
                    "function": {
                        key: value
                        for key, value in tool.items()
                        if key != "type"
                    },
                }
                for tool in formatted_tools
            ]
            sanitized_tools = sanitize_tool_schemas(chat_style_tools)
            return (
                [
                    {"type": "function", **tool["function"]}
                    for tool in sanitized_tools
                ],
                formatted_tool_choice,
            )

        def _parse_completion_response(self, start_datetime: Any, response: Any) -> Any:
            """Reject HTTP-200 Responses objects that actually failed upstream.

            AgentScope's non-streaming parser reads ``response.output`` only.
            A Responses object with ``status="failed"`` and an empty output
            therefore becomes an empty successful ChatResponse, which makes
            the protocol probe report a broken protocol as available.
            """
            status = str(getattr(response, "status", "") or "").strip().lower()
            if status in {"failed", "cancelled"}:
                error = getattr(response, "error", None)
                if isinstance(error, dict):
                    detail = error.get("message") or error
                else:
                    detail = getattr(error, "message", None) or error or ""
                detail = str(detail).strip()[:400]
                message = f"Responses API 返回 status={status}"
                if detail:
                    message = f"{message}：{detail}"
                raise ValueError(message)
            if getattr(response, "output", None) is None:
                class _EmptyOutputResponseProxy:
                    output: list[Any] = []

                    def __getattr__(self, item: str) -> Any:
                        return getattr(response, item)

                response = _EmptyOutputResponseProxy()
            return super()._parse_completion_response(start_datetime, response)

        async def _parse_stream_response(
            self,
            start_datetime: Any,
            response: Any,
        ) -> Any:
            """Normalize ``response.cancelled`` and ``response.incomplete`` stream events.

            AgentScope's stream parser only surfaces ``response.failed``/``error``
            and only extracts ``usage`` + ``reasoning_item_id`` on
            ``response.completed``.  Wrap the stream so ``response.cancelled``
            raises consistently with the non-streaming path, and
            ``response.incomplete`` (e.g. ``max_output_tokens`` truncation)
            still records usage and reasoning metadata.
            """

            class _SafeResponseProxy:
                def __init__(self, inner: Any) -> None:
                    self._inner = inner

                @property
                def output(self) -> Any:
                    out = getattr(self._inner, "output", None)
                    return [] if out is None else out

                def __getattr__(self, item: str) -> Any:
                    return getattr(self._inner, item)

            class _NormalizedEventProxy:
                def __init__(self, inner: Any, event_type: str) -> None:
                    self._inner = inner
                    self.type = event_type

                @property
                def response(self) -> Any:
                    resp = getattr(self._inner, "response", None)
                    return _SafeResponseProxy(resp) if resp is not None else None

                def __getattr__(self, item: str) -> Any:
                    return getattr(self._inner, item)

            class _StreamProxy:
                def __init__(self, inner: Any) -> None:
                    self._inner = inner

                async def __aenter__(self) -> Any:
                    self._entered = await self._inner.__aenter__()
                    return self

                async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
                    return await self._inner.__aexit__(exc_type, exc, tb)

                def __getattr__(self, item: str) -> Any:
                    target = getattr(self, "_entered", self._inner)
                    return getattr(target, item)

                def __aiter__(self) -> Any:
                    return self._iter()

                async def _iter(self) -> Any:
                    stream_target = getattr(self, "_entered", self._inner)
                    async for event in stream_target:
                        event_type = getattr(event, "type", None)
                        if event_type == "response.cancelled":
                            resp = getattr(event, "response", None)
                            error = getattr(resp, "error", None)
                            if isinstance(error, dict):
                                detail = error.get("message") or error
                            else:
                                detail = getattr(error, "message", None) or error or ""
                            detail = str(detail).strip()[:400]
                            message = "Responses API 返回 status=cancelled"
                            if detail:
                                message = f"{message}：{detail}"
                            raise ValueError(message)
                        if event_type == "response.incomplete":
                            resp = getattr(event, "response", None)
                            if resp is None:
                                logger.warning(
                                    "[AgentScope] Responses stream incomplete without response payload model=%s",
                                    config.model,
                                )
                                continue
                            details = getattr(resp, "incomplete_details", None)
                            reason = (
                                details.get("reason")
                                if isinstance(details, dict)
                                else getattr(details, "reason", None)
                            )
                            logger.warning(
                                "[AgentScope] Responses stream ended incomplete model=%s reason=%s",
                                config.model,
                                reason or "unknown",
                            )
                            yield _NormalizedEventProxy(event, "response.completed")
                            continue
                        if event_type == "response.completed":
                            resp = getattr(event, "response", None)
                            if resp is None:
                                continue
                            if getattr(resp, "output", None) is None:
                                yield _NormalizedEventProxy(event, "response.completed")
                                continue
                        yield event

            async for chunk in super()._parse_stream_response(
                start_datetime,
                _StreamProxy(response),
            ):
                yield chunk

        async def _call_api_once(self, *args: Any, **kwargs: Any) -> Any:
            if self.parameters.temperature is None and "temperature" in kwargs:
                kwargs = dict(kwargs)
                kwargs.pop("temperature", None)
            return await super()._call_api(*args, **kwargs)

        async def _call_api(self, *args: Any, **kwargs: Any) -> Any:
            import openai

            try:
                result = await self._call_api_once(*args, **kwargs)
            except openai.BadRequestError as exc:
                tool_choice = kwargs.get("tool_choice")
                if not (
                    _is_forced_tool_choice(tool_choice)
                    and _is_thinking_tool_choice_error(exc)
                ):
                    _log_model_call_failure(
                        self,
                        exc,
                        phase="request",
                        request_kwargs=kwargs,
                    )
                    raise

                logger.warning(
                    "[AgentScope] Provider rejected forced tool_choice in "
                    "Responses reasoning mode; retrying model=%s with thinking "
                    "disabled for this request",
                    self.model,
                )
                fallback = copy.copy(self)
                if _supports_none_reasoning_effort(config):
                    # Omitting ``reasoning`` only falls back to the model's
                    # default effort, which is not "thinking disabled".
                    # Responses exposes ``effort="none"`` as the actual
                    # off switch; only send it when the model declares it.
                    fallback_parameters = {
                        "thinking_enable": True,
                        "reasoning_effort": "none",
                    }
                else:
                    fallback_parameters = {
                        "thinking_enable": False,
                        "reasoning_effort": None,
                    }
                fallback.parameters = self.parameters.model_copy(
                    update=fallback_parameters,
                )
                fallback_kwargs = dict(kwargs)
                from agentscope.tool import ToolChoice

                fallback_kwargs["tool_choice"] = ToolChoice(mode="auto")
                try:
                    result = await fallback._call_api_once(
                        *args,
                        **fallback_kwargs,
                    )
                except Exception as retry_exc:
                    _log_model_call_failure(
                        self,
                        retry_exc,
                        phase="thinking-off-retry",
                        request_kwargs=fallback_kwargs,
                    )
                    raise
            except Exception as exc:
                _log_model_call_failure(
                    self,
                    exc,
                    phase="request",
                    request_kwargs=kwargs,
                )
                raise

            return _wrap_stream_failures(result, self)

    resp_thinking_enable, resp_reasoning_effort = _response_reasoning_params(config)
    parameters = OpenAIResponseModel.Parameters(
        temperature=_sampling_temperature(config),
        max_tokens=config.max_output_tokens,
        thinking_enable=resp_thinking_enable,
        reasoning_effort=resp_reasoning_effort,
    )
    request_timeout = build_llm_request_timeout(config.read_timeout)
    http_client_kwargs: dict[str, Any] = {"follow_redirects": False}
    if request_timeout is not None:
        http_client_kwargs["timeout"] = request_timeout
    http_client = _build_async_http_client(**http_client_kwargs)
    client_kwargs: dict[str, Any] = {
        "max_retries": 0,
        "http_client": http_client,
    }
    if request_timeout is not None:
        client_kwargs["timeout"] = request_timeout
    if config.custom_headers:
        from app.services.ai.model_custom_headers import merge_headers_preserving_builtin

        sanitized_headers = merge_headers_preserving_builtin(
            dict(config.custom_headers),
            {},
        )
        if sanitized_headers:
            client_kwargs["default_headers"] = sanitized_headers

    credential_base_url = config.base_url
    if _normalized_provider(config) == "azure":
        from app.utils.model_providers import azure_openai_responses_base_url
        from app.services.ai.model_custom_headers import merge_headers_preserving_builtin

        credential_base_url = azure_openai_responses_base_url(config.base_url)
        azure_headers = merge_headers_preserving_builtin(
            dict(config.custom_headers) if config.custom_headers else None,
            {"api-key": config.api_key},
        )
        client_kwargs["default_headers"] = azure_headers

    model_kwargs: dict[str, Any] = {
        "credential": OpenAICredential(
            api_key=config.api_key,
            base_url=credential_base_url,
        ),
        "model": config.model,
        "stream": config.streaming,
        "parameters": parameters,
        "max_retries": config.max_retries,
        "client_kwargs": client_kwargs,
    }
    if config.context_size is not None:
        model_kwargs["context_size"] = config.context_size

    return PlatformOpenAIResponseModel(**model_kwargs)
