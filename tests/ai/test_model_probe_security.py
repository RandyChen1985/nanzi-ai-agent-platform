"""模型配置测试/发现：保留头拦截与探测异常脱敏。"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services.ai import model_custom_headers as custom_headers

pytestmark = pytest.mark.no_infrastructure


def test_probe_redaction_does_not_corrupt_url_with_short_context_value():
    from app.api.portal.endpoints.models import _redact_model_probe_text

    text = "请求 https://api.example.com/v1/models 返回 HTTP 401"
    redacted = _redact_model_probe_text(text, {"1"})

    assert "/v1/models" in redacted
    assert "HTTP 401" in redacted


def test_changed_model_target_only_retains_credential_bound_headers():
    from app.api.portal.endpoints.models import _credential_only_custom_headers

    entries = [
        {"name": "X-Static", "value": "sk-static-secret"},
        {"name": "X-Context", "value": "{user.id}"},
        {"name": "X-Mixed", "value": "sk-static-{user.id}"},
        {"name": "X-Credential", "credential_id": "cred-1"},
    ]
    kept = _credential_only_custom_headers(entries)

    assert kept == [{"name": "X-Credential", "credential_id": "cred-1"}]


@pytest.mark.parametrize(
    "header_name",
    [
        "Host",
        "hOsT",
        "Proxy-Authorization",
        "Connection",
        "Keep-Alive",
        "TE",
        "Trailer",
        "Upgrade",
    ],
)
def test_normalize_custom_headers_rejects_transport_and_proxy_headers(header_name):
    with pytest.raises(ValueError):
        custom_headers.normalize_model_custom_headers(
            [{"name": header_name, "value": "evil.example"}]
        )


def test_merge_headers_preserving_builtin_never_overrides_host():
    merged = custom_headers.merge_headers_preserving_builtin(
        {"Host": "evil.example"},
        {"Host": "api.example.com", "Authorization": "Bearer x"},
    )

    assert merged["Host"] == "api.example.com"
    assert merged["Authorization"] == "Bearer x"


@pytest.mark.asyncio
async def test_get_llm_async_skip_registry_lookup_does_not_use_saved_key(monkeypatch):
    from app.core.llm import client

    async def fake_config_get(key, default=None):
        values = {
            "llm_model_name": "system-model",
            "llm_api_key": "system-key",
            "llm_base_url": "https://system.example/v1",
            "llm_temperature": "0.4",
        }
        value = values.get(key)
        return default if value is None else value

    async def fail_lookup(_model):
        raise AssertionError("skip_registry_lookup 时不应查询 ai_models 表")

    captured = {}

    def fake_get_chat_model(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(client.ConfigServiceProxy, "get", staticmethod(fake_config_get))
    monkeypatch.setattr(client, "_lookup_ai_model_record", fail_lookup)
    monkeypatch.setattr(client.LLMFactory, "get_chat_model", staticmethod(fake_get_chat_model))

    await client.get_llm_async(
        streaming=False,
        model="gpt-4o",
        api_key=None,
        base_url="https://attacker.example/v1",
        context_size=4096,
        max_output_tokens=512,
        temperature=0.1,
        skip_registry_lookup=True,
    )

    assert captured["model"] == "gpt-4o"
    assert captured["base_url"] == "https://attacker.example/v1"
    assert captured["api_key"] == "system-key"
    assert "saved-secret" not in repr(captured)


@pytest.mark.asyncio
async def test_test_model_connection_uses_registry_skip_and_redacts_probe_error(
    monkeypatch, caplog
):
    from app.api.portal.endpoints import models as models_module

    captured = {}

    async def fail_get_llm_async(**kwargs):
        captured.update(kwargs)
        raise RuntimeError(
            "gateway rejected header=plain-gateway-token-123 api_key=sk-form-secret-123456"
        )

    monkeypatch.setattr(
        "app.core.llm.client.get_llm_async", fail_get_llm_async
    )

    with caplog.at_level(logging.WARNING):
        result = await models_module._test_model_connection(
            model_id="registered-model",
            model_type="llm",
            provider="openai",
            api_key="sk-form-secret-123456",
            api_base_url="https://attacker.example/v1",
            context_size=4096,
            max_output_tokens=512,
            temperature=0.1,
            custom_headers=[
                {"name": "X-Gateway-Token", "value": "plain-gateway-token-123"}
            ],
            key_source="form",
        )

    assert captured.get("skip_registry_lookup") is True
    assert result["status"] == "error"
    serialized = repr(result)
    assert "plain-gateway-token-123" not in serialized
    assert "sk-form-secret-123456" not in serialized
    assert all("plain-gateway-token-123" not in r.getMessage() for r in caplog.records)
    assert all("sk-form-secret-123456" not in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_discover_models_redacts_custom_header_value(monkeypatch):
    from app.api.portal.endpoints import models as models_module
    from app.schemas.ai_model import AIModelDiscoverRequest

    secret_value = "plain-gateway-token-discover-123"
    api_key = "sk-discover-secret-123456"

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def get(self, url, headers=None, params=None):
            raise httpx.ConnectError(
                f"gateway rejected header={secret_value} api_key={api_key}"
            )

    monkeypatch.setattr(models_module.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(
        models_module,
        "resolve_effective_base_url_after_model_save",
        lambda *_args, **_kwargs: "https://api.example.com/v1",
    )

    with pytest.raises(models_module.HTTPException) as excinfo:
        await models_module.discover_models(
            AIModelDiscoverRequest(
                provider="openai",
                type="llm",
                api_base_url="https://api.example.com/v1",
                api_key=api_key,
                custom_headers=[
                    {"name": "X-Gateway-Token", "value": secret_value}
                ],
            ),
            db=SimpleNamespace(),
            user={"role": "admin"},
        )

    serialized = repr(excinfo.value.detail)
    assert secret_value not in serialized
    assert api_key not in serialized
