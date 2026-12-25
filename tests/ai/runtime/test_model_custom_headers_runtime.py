from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.ai.runtime.agentscope.models import (
    AgentScopeModelConfig,
    create_openai_chat_model,
    create_openai_response_model,
)


pytestmark = pytest.mark.no_infrastructure


def test_chat_and_responses_clients_receive_custom_default_headers():
    config = AgentScopeModelConfig(
        api_key="sk-test",
        base_url="https://api.example.com/v1",
        model="m",
        streaming=False,
        custom_headers=(("X-Tenant-Id", "tenant-a"),),
    )

    chat = create_openai_chat_model(config)
    responses = create_openai_response_model(config)

    assert chat.client._custom_headers["X-Tenant-Id"] == "tenant-a"
    assert responses.client._custom_headers["X-Tenant-Id"] == "tenant-a"


def test_azure_chat_client_keeps_api_key_header_alongside_custom_headers():
    model = create_openai_chat_model(
        AgentScopeModelConfig(
            api_key="sk-azure",
            base_url="https://example.openai.azure.com/openai/deployments/m",
            model="m",
            streaming=False,
            provider="azure",
            custom_headers=(("X-Tenant-Id", "tenant-a"),),
        )
    )
    assert model.client._custom_headers["api-key"] == "sk-azure"
    assert model.client._custom_headers["X-Tenant-Id"] == "tenant-a"


@pytest.mark.asyncio
async def test_get_llm_async_resolves_stored_custom_headers(monkeypatch):
    from app.core.llm import client
    from app.services.ai.model_custom_headers import encrypt_model_custom_headers

    async def fake_config_get(key):
        return {
            "llm_model_name": "glm-4",
            "llm_api_key": "system-default-key",
            "llm_base_url": "https://system.example/v1",
            "llm_temperature": "0.2",
        }.get(key)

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
            api_key=None,
            api_key_credential_id=None,
            api_base_url="https://model.example/v1",
            provider="openai",
            model_id="real-model-id",
            custom_headers=encrypt_model_custom_headers(
                [
                    {"name": "X-Tenant-Id", "value": "tenant-a"},
                    {"name": "X-Request-Source", "value": "nanzi-console"},
                ]
            ),
        ),
    )
    monkeypatch.setattr(client, "resolve_model_api_key", AsyncMock(return_value="sk-test"))

    await client.get_llm_async(streaming=True)

    assert captured["custom_headers"] == {
        "X-Tenant-Id": "tenant-a",
        "X-Request-Source": "nanzi-console",
    }


@pytest.mark.asyncio
async def test_get_llm_async_does_not_restore_stored_headers_when_explicit_empty(monkeypatch):
    from app.core.llm import client

    async def fake_config_get(key):
        return {"llm_api_key": "system-default-key"}.get(key)

    captured = {}

    def fake_get_chat_model(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    monkeypatch.setattr(client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(client.LLMFactory, "get_chat_model", staticmethod(fake_get_chat_model))
    monkeypatch.setattr(client, "_lookup_ai_model_record", lambda model: None)

    await client.get_llm_async(streaming=True, custom_headers={})

    assert "custom_headers" not in captured


@pytest.mark.asyncio
async def test_model_connection_resolves_custom_headers_with_current_user_context(monkeypatch):
    from app.api.portal.endpoints.models import _test_model_connection
    from app.core.llm import client as llm_client
    from app.services.ai.runtime.agentscope import chat as chat_module

    async def fake_config_get(key):
        return {"llm_temperature": "0.35"}.get(key)

    captured = {}

    def fake_get_chat_model(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(model_name=kwargs["model"])

    class FakeChatClient:
        async def generate_text(self, messages):
            return "pong"

    monkeypatch.setattr(llm_client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(llm_client.LLMFactory, "get_chat_model", staticmethod(fake_get_chat_model))
    monkeypatch.setattr(llm_client, "_lookup_ai_model_record", lambda model: None)
    monkeypatch.setattr(chat_module, "chat_client_from_handle", lambda handle: FakeChatClient())

    result = await _test_model_connection(
        model_id="qwen-with-headers",
        model_type="llm",
        api_key="sk-test",
        api_base_url="https://llm.example.com/v1",
        custom_headers=[
            {"name": "X-Tenant-Id", "value": "{user.dept_code}"},
        ],
        user_info={"dept_code": "data-platform"},
    )

    assert result["status"] == "success"
    assert captured["custom_headers"] == {"X-Tenant-Id": "data-platform"}


@pytest.mark.asyncio
async def test_agent_config_provider_passes_registered_custom_headers(monkeypatch):
    from app.services.ai import config as config_module
    from app.services.ai.config import RuntimeModelInfo
    from app.services.ai.model_custom_headers import encrypt_model_custom_headers

    registered = SimpleNamespace(
        custom_headers=encrypt_model_custom_headers(
            [{"name": "X-Request-Source", "value": "nanzi-console"}]
        )
    )
    info = RuntimeModelInfo(
        configured_model="glm-4",
        effective_model_id="glm-4",
        source="agent_config",
        api_key="sk-test",
        base_url="https://api.example.com/v1",
        provider="openai",
        registered_model=registered,
    )
    monkeypatch.setattr(
        config_module, "resolve_runtime_model_info", AsyncMock(return_value=info)
    )
    monkeypatch.setattr(
        config_module.ConfigService, "get_all_from_db", AsyncMock(return_value={})
    )
    captured = {}

    def fake_get_llm(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(config_module, "get_llm", fake_get_llm)

    await config_module.AgentConfigProvider.get_configured_llm(config=None)

    assert captured["custom_headers"] == {"X-Request-Source": "nanzi-console"}
