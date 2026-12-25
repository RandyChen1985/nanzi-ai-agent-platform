from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


pytestmark = pytest.mark.no_infrastructure


def test_llm_factory_selects_responses_factory_for_responses_protocol(monkeypatch):
    from app.core.llm.client import LLMFactory
    from app.services.ai.runtime.agentscope.models import AgentScopeModelConfig

    captured = {}

    def fake_create_response_model(config: AgentScopeModelConfig):
        captured["config"] = config
        return SimpleNamespace(model=config.model, stream=config.streaming)

    def fail_chat_factory(config):
        raise AssertionError("Responses 协议不应走 Chat Completions 工厂")

    monkeypatch.setattr(
        "app.core.llm.client.create_openai_response_model",
        fake_create_response_model,
    )
    monkeypatch.setattr("app.core.llm.client.create_openai_chat_model", fail_chat_factory)

    model = LLMFactory.get_chat_model(
        streaming=False,
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        model="gpt-5",
        temperature=0.2,
        api_protocol="responses",
    )

    assert captured["config"].api_protocol == "responses"
    assert model.native_model.model == "gpt-5"


def test_create_openai_response_model_uses_agentscope_parameters():
    from agentscope.model import OpenAIResponseModel

    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            provider="openai",
            temperature=0.25,
            streaming=False,
            context_size=262144,
            max_output_tokens=8192,
            thinking_enable=True,
            reasoning_effort="high",
        )
    )

    assert isinstance(model, OpenAIResponseModel)
    assert model.model == "gpt-5"
    assert model.stream is False
    assert model.context_size == 262144
    # OpenAI reasoning 模型在 effort 非 none 时拒收 temperature；思考开启时不能下发。
    assert model.parameters.temperature is None
    assert model.parameters.max_tokens == 8192
    assert model.parameters.thinking_enable is True
    assert model.parameters.reasoning_effort == "high"


def test_create_openai_response_model_keeps_temperature_when_thinking_disabled():
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            temperature=0.25,
            streaming=False,
            thinking_enable=False,
        )
    )

    assert model.parameters.temperature == 0.25


@pytest.mark.parametrize("creator_name", ["chat", "response"])
@pytest.mark.parametrize(
    ("provider", "reasoning_effort"),
    [
        ("openai", "none"),
        ("azure", "none"),
        ("deepseek", "high"),
        ("kimi", "high"),
        ("dashscope", "high"),
    ],
)
def test_reasoning_temperature_is_kept_for_none_effort_and_non_openai_providers(
    creator_name,
    provider,
    reasoning_effort,
):
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_chat_model,
        create_openai_response_model,
    )

    creator = (
        create_openai_chat_model
        if creator_name == "chat"
        else create_openai_response_model
    )
    model = creator(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://llm.example.com/v1",
            model="gpt-5",
            provider=provider,
            temperature=0.25,
            thinking_enable=True,
            thinking_capable=True,
            reasoning_effort=reasoning_effort,
        )
    )

    assert model.parameters.temperature == 0.25


@pytest.mark.parametrize("creator_name", ["chat", "response"])
@pytest.mark.parametrize(
    ("provider", "reasoning_effort"),
    [
        ("openai", None),
        ("azure", None),
        ("other", "high"),
        (None, "high"),
    ],
)
def test_auto_effort_and_unknown_provider_treat_thinking_as_possible_reasoning(
    creator_name,
    provider,
    reasoning_effort,
):
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_chat_model,
        create_openai_response_model,
    )

    creator = (
        create_openai_chat_model
        if creator_name == "chat"
        else create_openai_response_model
    )
    model = creator(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://llm.example.com/v1",
            model="gpt-5",
            provider=provider,
            temperature=0.25,
            thinking_enable=True,
            reasoning_effort=reasoning_effort,
        )
    )

    assert model.parameters.temperature is None


def test_create_openai_response_model_uses_azure_v1_endpoint():
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-azure-test",
            base_url="https://demo.openai.azure.com?api-version=2024-10-21",
            model="gpt-5-deployment",
            provider="azure",
            streaming=False,
        )
    )

    assert str(model.client.base_url).rstrip("/") == (
        "https://demo.openai.azure.com/openai/v1"
    )


@pytest.mark.parametrize(
    ("configured_url", "expected"),
    [
        (
            "https://gateway.example.com/openai-proxy/openai/deployments/gpt-5"
            "?api-version=2025-04-01-preview",
            "https://gateway.example.com/openai-proxy/openai/v1",
        ),
        (
            "https://gateway.example.com/team/a//b/openai/deployments/gpt-5",
            "https://gateway.example.com/team/a//b/openai/v1",
        ),
        (
            "https://demo.openai.azure.com/openai/v1/?api-version=2025-04-01-preview",
            "https://demo.openai.azure.com/openai/v1",
        ),
        (
            "https://demo.openai.azure.com/openai",
            "https://demo.openai.azure.com/openai/v1",
        ),
    ],
)
def test_azure_responses_base_url_preserves_custom_resource_path(
    configured_url,
    expected,
):
    from app.utils.model_providers import azure_openai_responses_base_url

    assert azure_openai_responses_base_url(configured_url) == expected


def test_response_model_sanitizes_chat_style_tools_for_responses_payload():
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            streaming=False,
        )
    )

    formatted_tools, formatted_choice = model._format_tools(
        [
            {
                "type": "function",
                "function": {
                    "name": "lookup_customer",
                    "description": "查询客户",
                    "parameters": {
                        "type": "object",
                        "properties": {"customer_id": {"type": "string"}},
                    },
                },
            }
        ],
        None,
    )

    assert formatted_choice is None
    assert formatted_tools[0]["type"] == "function"
    assert formatted_tools[0]["name"] == "lookup_customer"
    assert formatted_tools[0]["parameters"]["required"] == []


def test_sanitize_response_input_items_repairs_trailing_function_call_arguments():
    from app.services.ai.runtime.agentscope.tool_call_arguments_sanitize import (
        sanitize_response_input_items,
    )

    items = [
        {
            "type": "function_call",
            "call_id": "call_1",
            "name": "lookup_customer",
            "arguments": '{"customer_id":"c-1"} trailing-content',
        },
        {
            "type": "function_call_output",
            "call_id": "call_1",
            "output": "ok",
        },
    ]

    sanitized = sanitize_response_input_items(items)

    assert sanitized[0]["arguments"] == '{"customer_id":"c-1"}'
    assert sanitized[1] == items[1]


@pytest.mark.asyncio
async def test_get_llm_async_passes_registered_responses_protocol(monkeypatch):
    from app.core.llm import client

    async def fake_config_get(key, default=None):
        values = {
            "llm_model_name": "gpt-5",
            "llm_api_key": "system-key",
            "llm_base_url": "https://system.example/v1",
            "llm_temperature": "0.4",
        }
        value = values.get(key)
        return default if value is None else value

    captured = {}

    def fake_get_chat_model(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    monkeypatch.setattr(client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(client.LLMFactory, "get_chat_model", staticmethod(fake_get_chat_model))
    monkeypatch.setattr(
        client,
        "_lookup_ai_model_record",
        lambda model: SimpleNamespace(
            api_key="model-key",
            api_base_url="https://api.openai.com/v1",
            model_id="gpt-5",
            api_protocol="responses",
        ),
    )

    await client.get_llm_async(streaming=False)

    assert captured["api_protocol"] == "responses"


@pytest.mark.asyncio
async def test_resolve_runtime_model_info_carries_registered_protocol(monkeypatch):
    from app.services.ai import config as config_module

    registered = SimpleNamespace(
        name="GPT-5 主力模型",
        model_id="gpt-5",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
        context_size=None,
        max_output_tokens=None,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        reasoning_effort=None,
        supported_reasoning_efforts=None,
        api_protocol="responses",
    )
    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "gpt-5"}}),
    )
    monkeypatch.setattr(
        config_module,
        "_lookup_registered_model",
        AsyncMock(return_value=registered),
    )
    monkeypatch.setattr(
        config_module,
        "resolve_model_api_key",
        AsyncMock(return_value="sk-test"),
    )

    info = await config_module.resolve_runtime_model_info()

    assert info.api_protocol == "responses"


@pytest.mark.asyncio
async def test_get_configured_llm_passes_registered_responses_protocol(monkeypatch):
    from app.services.ai import config as config_module
    from app.services.ai.config import RuntimeModelInfo

    resolved = RuntimeModelInfo(
        configured_model="GPT-5 主力模型",
        effective_model_id="gpt-5",
        source="agent_config",
        resolution_status="registry_resolved",
        api_protocol="responses",
    )
    monkeypatch.setattr(
        config_module,
        "resolve_runtime_model_info",
        AsyncMock(return_value=resolved),
    )
    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(
            return_value={
                "llm_api_key": {"value": "system-key"},
                "llm_base_url": {"value": "https://system.example/v1"},
                "llm_temperature": {"value": "0.2"},
            }
        ),
    )
    captured = {}

    def fake_get_llm(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    monkeypatch.setattr(config_module, "get_llm", fake_get_llm)

    await config_module.AgentConfigProvider.get_configured_llm(
        config=SimpleNamespace(model_name="GPT-5 主力模型", temperature=0.2)
    )

    assert captured["api_protocol"] == "responses"


@pytest.mark.asyncio
async def test_model_connection_forwards_selected_protocol(monkeypatch):
    from app.api.portal.endpoints.models import _test_model_connection
    from app.services.ai.runtime.agentscope import chat as chat_module

    captured = {}

    async def fake_get_llm_async(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    class FakeChatClient:
        async def generate_text(self, messages):
            return "pong"

    monkeypatch.setattr("app.core.llm.client.get_llm_async", fake_get_llm_async)
    monkeypatch.setattr(chat_module, "chat_client_from_handle", lambda handle: FakeChatClient())

    result = await _test_model_connection(
        model_id="gpt-5",
        model_type="llm",
        api_key="sk-test",
        api_protocol="responses",
    )

    assert result["status"] == "success"
    assert captured["api_protocol"] == "responses"


@pytest.mark.asyncio
async def test_model_connection_returns_upstream_http_status_for_protocol_probe(monkeypatch):
    from app.api.portal.endpoints.models import _test_model_connection

    class UpstreamNotFound(Exception):
        status_code = 404

    async def fake_get_llm_async(**kwargs):
        raise UpstreamNotFound("not found")

    monkeypatch.setattr("app.core.llm.client.get_llm_async", fake_get_llm_async)

    result = await _test_model_connection(
        model_id="gpt-5",
        model_type="llm",
        api_key="sk-test",
        api_protocol="responses",
    )

    assert result["status"] == "error"
    assert result["http_status"] == 404


@pytest.mark.asyncio
async def test_test_config_forwards_selected_protocol(monkeypatch):
    from app.api.portal.endpoints import models as models_module
    from app.schemas.ai_model import AIModelTestRequest

    captured = {}

    async def fake_test_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success", "message": "连接成功", "steps": []}

    monkeypatch.setattr(models_module, "_test_model_connection", fake_test_connection)
    monkeypatch.setattr(
        models_module,
        "resolve_effective_base_url_after_model_save",
        lambda *args, **kwargs: "https://api.openai.com/v1",
    )
    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=None),
    )

    request = AIModelTestRequest(
        provider="openai",
        type="llm",
        model_id="gpt-5",
        api_key="sk-test",
        api_protocol="responses",
    )
    result = await models_module.test_model_config(
        request=request,
        db=object(),
        user={"role": "admin"},
    )

    assert result["status"] == "success"
    assert captured["api_protocol"] == "responses"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("thinking_only", "expected_thinking"),
    [(True, True), (False, False)],
)
async def test_test_config_forwards_resolved_thinking_configuration(
    monkeypatch,
    thinking_only,
    expected_thinking,
):
    from app.api.portal.endpoints import models as models_module
    from app.schemas.ai_model import AIModelTestRequest

    captured = {}

    async def fake_test_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success", "message": "连接成功", "steps": []}

    monkeypatch.setattr(models_module, "_test_model_connection", fake_test_connection)
    monkeypatch.setattr(
        models_module,
        "resolve_effective_base_url_after_model_save",
        lambda *args, **kwargs: "https://api.openai.com/v1",
    )
    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=None),
    )

    request = AIModelTestRequest(
        provider="openai",
        type="llm",
        model_id="gpt-5",
        api_key="sk-test",
        thinking_enable=True,
        thinking_only=thinking_only,
        allow_disable_thinking=True,
        reasoning_effort="high",
        supported_reasoning_efforts=["high", "low", "none"],
    )
    result = await models_module.test_model_config(
        request=request,
        db=object(),
        user={"role": "admin"},
    )

    assert result["status"] == "success"
    assert captured["thinking_capable"] is True
    assert captured["thinking_enable"] is expected_thinking
    assert captured["reasoning_effort"] == ("high" if expected_thinking else None)
    assert captured["supported_reasoning_efforts"] == ["none", "low", "high"]
    assert captured["explicit_thinking_config"] is True


@pytest.mark.asyncio
async def test_test_config_partial_thinking_fields_do_not_force_explicit_override(monkeypatch):
    from app.api.portal.endpoints import models as models_module
    from app.schemas.ai_model import AIModelTestRequest

    captured = {}

    async def fake_test_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success", "message": "连接成功", "steps": []}

    monkeypatch.setattr(models_module, "_test_model_connection", fake_test_connection)
    monkeypatch.setattr(
        models_module,
        "resolve_effective_base_url_after_model_save",
        lambda *args, **kwargs: "https://api.openai.com/v1",
    )
    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=None),
    )

    request = AIModelTestRequest(
        provider="openai",
        type="llm",
        model_id="gpt-5",
        api_key="sk-test",
        reasoning_effort="high",
    )
    result = await models_module.test_model_config(
        request=request,
        db=object(),
        user={"role": "admin"},
    )

    assert result["status"] == "success"
    assert "explicit_thinking_config" not in captured
    assert "thinking_enable" not in captured
    assert "thinking_capable" not in captured


@pytest.mark.asyncio
async def test_response_model_retries_forced_tool_choice_with_reasoning_none():
    import httpx
    import openai
    from agentscope.message import Msg, TextBlock
    from agentscope.tool import ToolChoice

    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            provider="openai",
            streaming=False,
            thinking_enable=True,
            reasoning_effort="high",
            supported_reasoning_efforts=("none", "high"),
            max_retries=0,
        )
    )
    calls = []

    async def fake_create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            request = httpx.Request("POST", "https://api.openai.com/v1/responses")
            response = httpx.Response(400, request=request)
            raise openai.BadRequestError(
                "tool_choice is not supported with thinking",
                response=response,
                body={"error": {"message": "tool_choice is not supported with thinking"}},
            )
        return SimpleNamespace(status="completed", output=[], usage=None, id="resp_retry")

    model.client.responses.create = fake_create

    await model._call_api(
        model.model,
        messages=[Msg(name="user", role="user", content=[TextBlock(text="hi")])],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "lookup_customer",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        tool_choice=ToolChoice(mode="lookup_customer"),
    )

    assert len(calls) == 2
    assert calls[0]["reasoning"] == {"effort": "high"}
    assert calls[1]["tool_choice"] == "auto"
    # 省略 reasoning 只是让模型走默认 effort，不等于关闭思考；显式 none 才是真正降级。
    assert calls[1]["reasoning"] == {"effort": "none"}


@pytest.mark.asyncio
async def test_response_model_retry_does_not_force_none_when_effort_is_unsupported():
    import httpx
    import openai
    from agentscope.message import Msg, TextBlock
    from agentscope.tool import ToolChoice

    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            provider="openai",
            streaming=False,
            thinking_enable=True,
            reasoning_effort="high",
            supported_reasoning_efforts=("low", "high"),
            max_retries=0,
        )
    )
    calls = []

    async def fake_create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            request = httpx.Request("POST", "https://api.openai.com/v1/responses")
            response = httpx.Response(400, request=request)
            raise openai.BadRequestError(
                "tool_choice is not supported with thinking",
                response=response,
                body={"error": {"message": "tool_choice is not supported with thinking"}},
            )
        return SimpleNamespace(status="completed", output=[], usage=None, id="resp_retry")

    model.client.responses.create = fake_create

    await model._call_api(
        model.model,
        messages=[Msg(name="user", role="user", content=[TextBlock(text="hi")])],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "lookup_customer",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        tool_choice=ToolChoice(mode="lookup_customer"),
    )

    assert len(calls) == 2
    assert calls[1]["tool_choice"] == "auto"
    assert "reasoning" not in calls[1]


def test_llm_factory_handle_reports_effective_sampling_temperature():
    from app.core.llm.client import LLMFactory

    handle = LLMFactory.get_chat_model(
        streaming=False,
        api_key="sk-test",
        base_url="https://api.openai.com/v1",
        model="gpt-5",
        provider="openai",
        temperature=0.7,
        thinking_enable=True,
        reasoning_effort="high",
    )

    assert handle.temperature is None
    assert handle.native_model.parameters.temperature is None


@pytest.mark.asyncio
async def test_model_connection_forwards_thinking_configuration(monkeypatch):
    from app.api.portal.endpoints.models import _test_model_connection
    from app.services.ai.runtime.agentscope import chat as chat_module

    captured = {}

    async def fake_get_llm_async(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    class FakeChatClient:
        async def generate_text(self, messages):
            return "pong"

    monkeypatch.setattr("app.core.llm.client.get_llm_async", fake_get_llm_async)
    monkeypatch.setattr(
        chat_module,
        "chat_client_from_handle",
        lambda handle: FakeChatClient(),
    )

    result = await _test_model_connection(
        model_id="gpt-5",
        model_type="llm",
        api_key="sk-test",
        api_protocol="responses",
        thinking_enable=True,
        thinking_capable=True,
        reasoning_effort="high",
        supported_reasoning_efforts=["none", "high"],
        explicit_thinking_config=True,
    )

    assert result["status"] == "success"
    assert captured["thinking_enable"] is True
    assert captured["thinking_capable"] is True
    assert captured["reasoning_effort"] == "high"
    assert captured["supported_reasoning_efforts"] == ["none", "high"]
    assert captured["explicit_thinking_config"] is True


@pytest.mark.asyncio
async def test_get_llm_async_explicit_reasoning_effort_none_clears_registered_default(monkeypatch):
    from app.core.llm import client

    async def fake_config_get(key, default=None):
        values = {
            "llm_model_name": "gpt-5",
            "llm_api_key": "system-key",
            "llm_base_url": "https://system.example/v1",
            "llm_temperature": "0.4",
        }
        value = values.get(key)
        return default if value is None else value

    captured = {}

    def fake_get_chat_model(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    monkeypatch.setattr(client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(client.LLMFactory, "get_chat_model", staticmethod(fake_get_chat_model))
    monkeypatch.setattr(
        client,
        "_lookup_ai_model_record",
        lambda model: SimpleNamespace(
            api_key="model-key",
            api_base_url="https://api.openai.com/v1",
            provider="openai",
            model_id="gpt-5",
            context_size=None,
            max_output_tokens=None,
            thinking_enable=True,
            thinking_only=True,
            allow_disable_thinking=True,
            reasoning_effort="high",
            supported_reasoning_efforts=["low", "high"],
            api_protocol="chat_completions",
        ),
    )

    await client.get_llm_async(streaming=False, reasoning_effort=None)

    assert captured.get("reasoning_effort") is None
    assert captured["thinking_enable"] is True


@pytest.mark.asyncio
async def test_get_llm_async_explicit_thinking_config_skips_registered_defaults(monkeypatch):
    from app.core.llm import client

    async def fake_config_get(key, default=None):
        values = {
            "llm_model_name": "gpt-5",
            "llm_api_key": "system-key",
            "llm_base_url": "https://system.example/v1",
            "llm_temperature": "0.4",
        }
        value = values.get(key)
        return default if value is None else value

    captured = {}

    def fake_get_chat_model(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    monkeypatch.setattr(client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(client.LLMFactory, "get_chat_model", staticmethod(fake_get_chat_model))
    monkeypatch.setattr(
        client,
        "_lookup_ai_model_record",
        lambda model: SimpleNamespace(
            api_key="model-key",
            api_base_url="https://api.openai.com/v1",
            provider="openai",
            model_id="gpt-5",
            context_size=None,
            max_output_tokens=None,
            thinking_enable=True,
            thinking_only=True,
            allow_disable_thinking=False,
            reasoning_effort="high",
            supported_reasoning_efforts=["low", "high"],
            api_protocol="chat_completions",
        ),
    )

    await client.get_llm_async(
        streaming=False,
        explicit_thinking_config=True,
        thinking_enable=False,
        thinking_capable=True,
        reasoning_effort=None,
        supported_reasoning_efforts=["none", "high"],
    )

    assert captured["thinking_enable"] is False
    assert captured["thinking_capable"] is True
    assert captured.get("reasoning_effort") is None


@pytest.mark.asyncio
async def test_response_model_rejects_failed_response_status():
    from agentscope.message import Msg, TextBlock

    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            streaming=False,
        )
    )

    async def fake_create(**kwargs):
        return SimpleNamespace(
            status="failed",
            output=[],
            usage=None,
            error=SimpleNamespace(message="upstream generation failed"),
            id="resp_failed",
        )

    model.client.responses.create = fake_create

    with pytest.raises(ValueError, match="failed"):
        await model._call_api(
            model.model,
            messages=[Msg(name="user", role="user", content=[TextBlock(text="hi")])],
        )


@pytest.mark.asyncio
async def test_model_connection_rejects_empty_response(monkeypatch):
    from app.api.portal.endpoints.models import _test_model_connection
    from app.services.ai.runtime.agentscope import chat as chat_module

    async def fake_get_llm_async(**kwargs):
        return SimpleNamespace(model_name=kwargs["model"])

    class FakeChatClient:
        async def generate_text(self, messages):
            return ""

    monkeypatch.setattr("app.core.llm.client.get_llm_async", fake_get_llm_async)
    monkeypatch.setattr(
        chat_module,
        "chat_client_from_handle",
        lambda handle: FakeChatClient(),
    )

    result = await _test_model_connection(
        model_id="gpt-5",
        model_type="llm",
        api_key="sk-test",
        api_protocol="responses",
    )

    assert result["status"] == "error"
    assert "空内容" in result["message"]


def test_create_openai_response_model_sends_none_effort_when_thinking_disabled_on_none_capable_model():
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5.2",
            provider="openai",
            api_protocol="responses",
            temperature=0.6,
            thinking_enable=False,
            thinking_capable=True,
            reasoning_effort=None,
            supported_reasoning_efforts=("none", "low", "medium", "high"),
            streaming=False,
        )
    )

    assert model.parameters.thinking_enable is True
    assert model.parameters.reasoning_effort == "none"
    assert model.parameters.temperature == 0.6


def test_create_openai_response_model_suppresses_temperature_when_thinking_capable_without_none():
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="o4-mini",
            provider="openai",
            api_protocol="responses",
            temperature=0.6,
            thinking_enable=False,
            thinking_capable=True,
            reasoning_effort=None,
            supported_reasoning_efforts=("low", "medium", "high"),
            streaming=False,
        )
    )

    assert model.parameters.thinking_enable is False
    assert model.parameters.reasoning_effort is None
    assert model.parameters.temperature is None


def test_create_openai_response_model_azure_injects_api_key_and_strips_full_target_uri():
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="azure-secret-key",
            base_url="https://my-res.openai.azure.com/openai/v1/responses?api-version=2025-03-01-preview",
            model="gpt-5-deploy",
            provider="Azure",
            api_protocol="responses",
            custom_headers=(("X-Trace", "1"),),
            streaming=False,
        )
    )

    assert str(model.client.base_url).rstrip("/") == "https://my-res.openai.azure.com/openai/v1"
    headers = {k.lower(): v for k, v in model.client.default_headers.items()}
    assert headers["api-key"] == "azure-secret-key"
    assert headers["x-trace"] == "1"


@pytest.mark.asyncio
async def test_responses_stream_handles_cancelled_and_incomplete_events():
    from datetime import datetime
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            provider="openai",
            api_protocol="responses",
            streaming=True,
        )
    )

    class _FakeAsyncStream:
        def __init__(self, events):
            self._events = events
            self.response = SimpleNamespace(request=None)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def __aiter__(self):
            async def _gen():
                for ev in self._events:
                    yield ev

            return _gen()

    cancelled_stream = _FakeAsyncStream(
        [
            SimpleNamespace(
                type="response.cancelled",
                response=SimpleNamespace(error=SimpleNamespace(message="cancelled by gateway")),
            )
        ]
    )
    with pytest.raises(ValueError, match="status=cancelled"):
        async for _ in model._parse_stream_response(datetime.now(), cancelled_stream):
            pass

    incomplete_stream = _FakeAsyncStream(
        [
            SimpleNamespace(
                type="response.output_text.delta",
                item_id="msg_1",
                content_index=0,
                delta="partial",
            ),
            SimpleNamespace(
                type="response.incomplete",
                response=SimpleNamespace(
                    usage=SimpleNamespace(
                        input_tokens=12,
                        output_tokens=34,
                        input_tokens_details=None,
                    ),
                    output=[],
                ),
            ),
        ]
    )
    chunks = [
        chunk async for chunk in model._parse_stream_response(datetime.now(), incomplete_stream)
    ]
    assert any(chunk.usage and chunk.usage.output_tokens == 34 for chunk in chunks)


@pytest.mark.asyncio
async def test_reasoning_models_drop_runtime_temperature_override_in_call_api():
    from agentscope.message import Msg, TextBlock
    from app.services.ai.runtime.agentscope.models import (
        AgentScopeModelConfig,
        create_openai_response_model,
    )

    model = create_openai_response_model(
        AgentScopeModelConfig(
            api_key="sk-test",
            base_url="https://api.openai.com/v1",
            model="gpt-5",
            provider="openai",
            api_protocol="responses",
            temperature=0.5,
            thinking_enable=True,
            reasoning_effort="high",
            streaming=False,
        )
    )
    assert model.parameters.temperature is None

    captured_kwargs = {}

    async def fake_create(**kwargs):
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            status="completed",
            output=[
                SimpleNamespace(
                    type="message",
                    content=[SimpleNamespace(type="output_text", text="ok")],
                )
            ],
            usage=None,
            id="resp_ok",
        )

    model.client.responses.create = fake_create
    await model._call_api(
        model.model,
        messages=[Msg(name="user", role="user", content=[TextBlock(text="hi")])],
        temperature=0.1,
    )
    assert "temperature" not in captured_kwargs
