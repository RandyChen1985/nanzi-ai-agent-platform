"""凭据引用的运行时边界：不可用不得悄悄退回系统默认 Key。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai import config as config_module
from app.services.ai.model_credential_resolver import ModelCredentialError

pytestmark = pytest.mark.no_infrastructure


def _registered():
    return SimpleNamespace(
        id="m-1",
        name="GLM 4",
        model_id="glm-4",
        provider="zhipu",
        type="llm",
        api_key=None,
        api_key_credential_id="sec-1",
        api_base_url="https://open.bigmodel.cn/api/paas/v4",
        context_size=None,
        max_output_tokens=None,
        temperature=None,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        reasoning_effort=None,
        supported_reasoning_efforts=None,
    )


@pytest.mark.asyncio
async def test_runtime_credential_error_blocks_system_default_key_fallback(monkeypatch):
    monkeypatch.setattr(
        config_module,
        "_lookup_registered_model",
        AsyncMock(return_value=_registered()),
    )
    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        config_module,
        "resolve_model_api_key",
        AsyncMock(side_effect=ModelCredentialError("凭据「GLM Key」已停用")),
    )

    info = await config_module.resolve_runtime_model_info(
        config=SimpleNamespace(model_name="GLM 4")
    )

    assert info.api_key is None
    assert "已停用" in (info.credential_error or "")
    assert "credential_error" not in info.public_dict()

    called = {}

    def fake_get_llm(**kwargs):
        called.update(kwargs)
        raise AssertionError("credential error should raise before creating an LLM")

    monkeypatch.setattr(config_module, "get_llm", fake_get_llm)

    with pytest.raises(ModelCredentialError) as error:
        await config_module.AgentConfigProvider.get_configured_llm(
            config=SimpleNamespace(model_name="GLM 4")
        )

    assert "引用的凭据不可用" in str(error.value)
    assert called == {}


@pytest.mark.asyncio
async def test_get_llm_async_uses_the_resolver_for_registered_credentials(monkeypatch):
    from app.core.llm import client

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
            api_key_credential_id="sec-1",
            api_base_url="https://model.example/v1",
            model_id="real-model-id",
        ),
    )
    seen = []

    async def fake_resolve(model, *, target_url=None, expose_credential_name=True):
        seen.append((getattr(model, "api_key_credential_id", None), target_url, expose_credential_name))
        return "sk-from-credential"

    monkeypatch.setattr(client, "resolve_model_api_key", fake_resolve)

    await client.get_llm_async(streaming=True)

    assert seen == [("sec-1", "https://model.example/v1", False)]
    assert captured["api_key"] == "sk-from-credential"


@pytest.mark.asyncio
async def test_get_llm_async_does_not_swallow_credential_errors(monkeypatch):
    from app.core.llm import client

    async def fake_config_get(_key):
        return None

    monkeypatch.setattr(client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(
        client,
        "_lookup_ai_model_record",
        lambda model: SimpleNamespace(
            api_key=None,
            api_key_credential_id="sec-1",
            api_base_url="https://model.example/v1",
            model_id="real-model-id",
        ),
    )

    async def fail(_model, **_kwargs):
        raise ModelCredentialError("凭据已停用")

    monkeypatch.setattr(client, "resolve_model_api_key", fail)

    with pytest.raises(ModelCredentialError):
        await client.get_llm_async(streaming=True)


@pytest.mark.asyncio
async def test_runtime_info_validates_against_actual_system_base_when_model_base_blank(monkeypatch):
    registered = _registered()
    registered.api_base_url = None
    monkeypatch.setattr(
        config_module,
        "_lookup_registered_model",
        AsyncMock(return_value=registered),
    )
    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_base_url": {"value": "https://gateway.example/v1"}}),
    )
    seen = []

    async def fake_resolve(model, *, target_url=None, expose_credential_name=True):
        seen.append(target_url)
        return "sk-credential"

    monkeypatch.setattr(config_module, "resolve_model_api_key", fake_resolve)

    info = await config_module.resolve_runtime_model_info(
        config=SimpleNamespace(model_name="GLM 4")
    )

    assert seen == ["https://gateway.example/v1"]
    assert info.base_url == "https://gateway.example/v1"
    assert info.api_key == "sk-credential"


@pytest.mark.asyncio
async def test_get_llm_async_validates_against_actual_system_base_when_model_base_blank(monkeypatch):
    from app.core.llm import client

    async def fake_config_get(key):
        return {
            "llm_model_name": "glm-4",
            "llm_base_url": "https://gateway.example/v1",
            "llm_api_key": "system-default-key",
        }.get(key)

    monkeypatch.setattr(client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(
        client,
        "_lookup_ai_model_record",
        lambda model: SimpleNamespace(
            api_key=None,
            api_key_credential_id="sec-1",
            api_base_url=None,
            provider="zhipu",
            model_id="glm-4",
        ),
    )
    captured = {}
    monkeypatch.setattr(
        client.LLMFactory,
        "get_chat_model",
        staticmethod(lambda **kwargs: captured.update(kwargs) or SimpleNamespace(model_name=kwargs["model"])),
    )
    seen = []

    async def fake_resolve(model, *, target_url=None, expose_credential_name=True):
        seen.append(target_url)
        return "sk-credential"

    monkeypatch.setattr(client, "resolve_model_api_key", fake_resolve)

    await client.get_llm_async(streaming=True)

    assert seen == ["https://gateway.example/v1"]
    assert captured["base_url"] == "https://gateway.example/v1"


def test_stt_issue_mentions_credential_failure_before_missing_key():
    from app.services.ai.stt_service import ResolvedSTTModel, stt_model_config_issue

    model = ResolvedSTTModel(
        id="m-stt",
        name="Qwen ASR",
        model_id="qwen3-asr",
        provider="openai",
        api_base_url="https://api.example/v1",
        api_key=None,
        credential_error="凭据「ASR Key」已停用，请到模型管理重新选择",
    )

    issue = stt_model_config_issue(model)

    assert issue is not None
    assert "凭据「ASR Key」已停用" in issue


@pytest.mark.asyncio
async def test_resolve_default_stt_model_records_credential_error(monkeypatch):
    from app.services.ai import stt_service

    row = SimpleNamespace(
        id="m-stt",
        name="qwen3-asr",
        model_id="qwen3-asr",
        provider="openai",
        api_base_url="https://api.example/v1",
        api_key=None,
        api_key_credential_id="sec-1",
    )
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [row]
    session.execute = AsyncMock(return_value=result)

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="qwen3-asr"),
    )

    async def fail(_model, *, session=None, **_kwargs):
        raise ModelCredentialError("凭据「ASR Key」已停用")

    monkeypatch.setattr(
        "app.services.ai.model_credential_resolver.resolve_model_api_key",
        fail,
    )

    resolved = await stt_service.resolve_default_stt_model(session=session)

    assert resolved is not None
    assert resolved.api_key is None
    assert "已停用" in (resolved.credential_error or "")
    assert stt_service.stt_model_config_issue(resolved) is not None
