from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.schemas.agent import ChatConfig
from app.services.ai.agent_model_health import (
    ModelRegistrySnapshot,
    evaluate_model_issue,
    resolve_healthy_default_model,
)
from app.services.ai.model_credential_resolver import ModelCredentialError
from app.services.ai.model_registry import ModelDisabledError, ModelNameAmbiguousError


pytestmark = pytest.mark.no_infrastructure


def _make_agent_config(model_name: str = "gpt-4o-mini") -> ChatConfig:
    return ChatConfig(
        agent_id="agent-1",
        agent_name="weekly_report",
        agent_display_name="研发周报助手",
        system_prompt="你是研发周报助手。",
        tools=[],
        model_name=model_name,
        temperature=0.3,
    )


def _registry_row(
    *,
    model_id: str,
    name: str,
    is_active: bool = True,
    api_key: str = "sk-test",
    api_base_url: str = "https://api.example.com/v1",
    provider: str = "openai",
    api_key_credential_id: str | None = None,
):
    return SimpleNamespace(
        model_id=model_id,
        name=name,
        is_active=is_active,
        api_key=api_key,
        api_base_url=api_base_url,
        provider=provider,
        api_protocol="chat_completions",
        context_size=128000,
        max_output_tokens=8192,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        reasoning_effort=None,
        supported_reasoning_efforts=None,
        api_key_credential_id=api_key_credential_id,
        custom_headers=None,
    )


def test_resolve_healthy_default_model_and_issue_with_fallback():
    rows = [
        _registry_row(model_id="deepseek-v3.2", name="DeepSeek-V3.2", is_active=True, api_key="sk-ok"),
        _registry_row(model_id="gpt-4o-mini", name="GPT-4o Mini", is_active=False, api_key="sk-old"),
    ]
    snapshot = ModelRegistrySnapshot.from_rows(rows)

    healthy = resolve_healthy_default_model(
        "deepseek-v3.2",
        registry=snapshot,
        has_global_api_key=False,
    )
    assert healthy is not None
    assert healthy.model_id == "deepseek-v3.2"
    assert healthy.display_name == "DeepSeek-V3.2"

    issue = evaluate_model_issue("gpt-4o-mini", registry=snapshot, has_global_api_key=False)
    assert issue is not None
    enriched = issue.with_fallback(healthy).to_dict()
    assert enriched["code"] == "disabled"
    assert enriched["fallback_available"] is True
    assert enriched["fallback_model_id"] == "deepseek-v3.2"
    assert enriched["fallback_model_name"] == "DeepSeek-V3.2"

    # 默认模型不可用时 fallback_available 为 False
    no_fallback = resolve_healthy_default_model(
        "gpt-4o-mini",
        registry=snapshot,
        has_global_api_key=False,
    )
    assert no_fallback is None
    blocked = issue.with_fallback(no_fallback).to_dict()
    assert blocked["fallback_available"] is False
    assert blocked["fallback_model_id"] is None


@pytest.mark.asyncio
async def test_attach_model_health_populates_local_and_skips_non_local(monkeypatch):
    from app.services.ai.agent_manager import AgentManagerService
    from app.services.ai import agent_model_health as mh
    from app.services.ai import default_model as dm

    snapshot = ModelRegistrySnapshot.from_rows(
        [
            _registry_row(model_id="deepseek-v3.2", name="DeepSeek-V3.2", is_active=True, api_key="sk-ok"),
            _registry_row(model_id="gpt-4o-mini", name="GPT-4o Mini", is_active=False, api_key="sk-old"),
        ]
    )
    monkeypatch.setattr(mh, "load_model_registry", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(mh, "load_global_llm_api_key", AsyncMock(return_value=False))
    monkeypatch.setattr(dm, "get_default_llm_model", AsyncMock(return_value="deepseek-v3.2"))

    local_bad = SimpleNamespace(id="a1", engine_type="LOCAL", is_enabled=True)
    local_ok = SimpleNamespace(id="a2", engine_type="LOCAL", is_enabled=True)
    openclaw = SimpleNamespace(id="a3", engine_type="OPENCLAW", is_enabled=True)
    disabled_agent = SimpleNamespace(id="a4", engine_type="LOCAL", is_enabled=False)

    published_map = {
        "a1": SimpleNamespace(model_name="gpt-4o-mini"),
        "a2": SimpleNamespace(model_name="deepseek-v3.2"),
        "a3": SimpleNamespace(model_name="bot-123"),
        "a4": SimpleNamespace(model_name="gpt-4o-mini"),
    }

    await AgentManagerService.attach_model_health(
        None,
        [local_bad, local_ok, openclaw, disabled_agent],
        published_by_agent=published_map,
    )

    assert local_bad.model_issue["code"] == "disabled"
    assert local_bad.model_issue["fallback_available"] is True
    assert local_bad.model_issue["fallback_model_id"] == "deepseek-v3.2"
    assert local_bad.model_issue["fallback_model_name"] == "DeepSeek-V3.2"
    assert local_ok.model_issue is None
    assert openclaw.model_issue is None
    assert disabled_agent.model_issue is None


@pytest.mark.asyncio
async def test_agent_config_disabled_model_falls_back_to_healthy_system_default(monkeypatch):
    from app.services.ai import config as config_module

    default_row = _registry_row(model_id="deepseek-v3.2", name="DeepSeek-V3.2", api_key="sk-default")

    async def fake_lookup(model: str):
        if model == "gpt-4o-mini":
            raise ModelDisabledError("gpt-4o-mini")
        if model == "deepseek-v3.2":
            return default_row
        return None

    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "deepseek-v3.2"}}),
    )
    monkeypatch.setattr(config_module, "_lookup_registered_model", fake_lookup)
    monkeypatch.setattr(
        config_module,
        "resolve_model_api_key",
        AsyncMock(return_value="sk-default"),
    )

    info = await config_module.resolve_runtime_model_info(config=_make_agent_config("gpt-4o-mini"))
    assert info.is_fallback is True
    assert info.configured_model == "gpt-4o-mini"
    assert info.effective_model_id == "deepseek-v3.2"
    assert info.source == "system_default"
    assert info.fallback_reason == "已禁用"
    assert info.resolution_status == "fallback_system_default"


@pytest.mark.asyncio
async def test_agent_config_unregistered_and_credential_error_fall_back(monkeypatch):
    from app.services.ai import config as config_module

    default_row = _registry_row(model_id="deepseek-v3.2", name="DeepSeek-V3.2", api_key="sk-default")
    bad_cred_row = _registry_row(
        model_id="claude-3.5",
        name="Claude 3.5",
        api_key="",
        api_key_credential_id="cred-expired",
    )

    async def fake_lookup(model: str):
        if model == "missing-model":
            return None
        if model == "claude-3.5":
            return bad_cred_row
        if model == "deepseek-v3.2":
            return default_row
        return None

    async def fake_resolve_key(record, **_kwargs):
        if getattr(record, "model_id", None) == "claude-3.5":
            raise ModelCredentialError("凭据已过期")
        return "sk-default"

    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "deepseek-v3.2"}}),
    )
    monkeypatch.setattr(config_module, "_lookup_registered_model", fake_lookup)
    monkeypatch.setattr(config_module, "resolve_model_api_key", fake_resolve_key)

    unreg = await config_module.resolve_runtime_model_info(config=_make_agent_config("missing-model"))
    assert unreg.is_fallback is True
    assert unreg.effective_model_id == "deepseek-v3.2"
    assert unreg.fallback_reason == "未在当前环境注册"

    cred = await config_module.resolve_runtime_model_info(config=_make_agent_config("claude-3.5"))
    assert cred.is_fallback is True
    assert cred.effective_model_id == "deepseek-v3.2"
    assert cred.fallback_reason == "引用的凭据不可用"


@pytest.mark.asyncio
async def test_explicit_request_or_runtime_override_still_raises_disabled(monkeypatch):
    from app.services.ai import config as config_module

    default_row = _registry_row(model_id="deepseek-v3.2", name="DeepSeek-V3.2", api_key="sk-default")

    async def fake_lookup(model: str):
        if model == "gpt-4o-mini":
            raise ModelDisabledError("gpt-4o-mini")
        if model == "deepseek-v3.2":
            return default_row
        return None

    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "deepseek-v3.2"}}),
    )
    monkeypatch.setattr(config_module, "_lookup_registered_model", fake_lookup)

    with pytest.raises(ModelDisabledError):
        await config_module.resolve_runtime_model_info(
            config=_make_agent_config("deepseek-v3.2"),
            execution_options={"model": "gpt-4o-mini"},
        )

    with pytest.raises(ModelDisabledError):
        await config_module.resolve_runtime_model_info(
            config=_make_agent_config("deepseek-v3.2"),
            model_override="gpt-4o-mini",
        )


@pytest.mark.asyncio
async def test_agent_config_disabled_raises_when_default_model_also_unavailable(monkeypatch):
    from app.services.ai import config as config_module

    async def fake_lookup(model: str):
        raise ModelDisabledError(model)

    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "deepseek-v3.2"}}),
    )
    monkeypatch.setattr(config_module, "_lookup_registered_model", fake_lookup)

    with pytest.raises(ModelDisabledError):
        await config_module.resolve_runtime_model_info(config=_make_agent_config("gpt-4o-mini"))


@pytest.mark.asyncio
async def test_execution_step_emits_model_fallback_notice_for_config_fallback():
    from app.services.ai.config import RuntimeModelInfo
    from app.services.ai.pipeline.context import PipelineContext
    from app.services.ai.pipeline.steps.execution_step import ExecutionStep

    class DummyExecutor:
        async def execute(self, _messages):
            yield {"type": "answer_delta", "content": "这是回退后的正文。"}

    class DummyAgentService:
        async def _dispatch_executor(self, **_kwargs):
            return DummyExecutor()

    agent_cfg = _make_agent_config("gpt-4o-mini")
    ctx = PipelineContext(
        user_query="总结本周进展",
        messages=[],
        agent_config=agent_cfg,
        shared_state={
            "agent_config": agent_cfg,
            "runtime_model_info": RuntimeModelInfo(
                configured_model="gpt-4o-mini",
                effective_model_id="deepseek-v3.2",
                source="system_default",
                is_fallback=True,
                fallback_reason="已禁用",
                resolution_status="fallback_system_default",
            ),
        },
    )

    step = ExecutionStep(DummyAgentService())
    chunks = [chunk async for chunk in step.run(ctx)]

    fallback_events = [c for c in chunks if isinstance(c, dict) and c.get("type") == "model_fallback"]
    assert len(fallback_events) == 1
    assert fallback_events[0]["primary_model"] == "gpt-4o-mini"
    assert fallback_events[0]["fallback_model"] == "deepseek-v3.2"
    assert fallback_events[0]["reason"] == "已禁用"
    assert "主模型 `gpt-4o-mini` 已禁用" in fallback_events[0]["content"]
    assert "fallback 模型 `deepseek-v3.2`" in fallback_events[0]["content"]
    assert "主模型 `gpt-4o-mini` 已禁用" in ctx.full_response_content
    assert "这是回退后的正文。" in ctx.full_response_content


@pytest.mark.asyncio
async def test_custom_headers_credential_failure_falls_back_and_rejects_broken_default(monkeypatch):
    from app.services.ai import config as config_module
    from app.services.ai import model_custom_headers as headers_module

    bad_header_primary = _registry_row(
        model_id="gateway-primary",
        name="Gateway Primary",
        api_key="sk-primary",
    )
    bad_header_primary.custom_headers = "enc:bad-primary"

    healthy_default = _registry_row(
        model_id="deepseek-v3.2",
        name="DeepSeek-V3.2",
        api_key="sk-default",
    )
    healthy_default.custom_headers = "enc:ok-default"

    broken_default = _registry_row(
        model_id="broken-default",
        name="Broken Default",
        api_key="sk-default",
    )
    broken_default.custom_headers = "enc:bad-default"

    async def fake_resolve_headers(raw, **_kwargs):
        if raw == "enc:bad-primary":
            raise ModelCredentialError("自定义请求头凭据已停用")
        if raw == "enc:bad-default":
            raise ValueError("自定义请求头密文损坏")
        return {"X-Gateway": "ok"}

    monkeypatch.setattr(headers_module, "resolve_model_custom_headers", fake_resolve_headers)
    monkeypatch.setattr(
        config_module,
        "resolve_model_api_key",
        AsyncMock(return_value="sk-ok"),
    )

    # 场景 1：主模型 custom_headers 凭据失效，系统默认模型健康 -> 自动回退并缓存解密后的 headers
    async def fake_lookup_ok(model: str):
        return bad_header_primary if model == "gateway-primary" else healthy_default

    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "deepseek-v3.2"}}),
    )
    monkeypatch.setattr(config_module, "_lookup_registered_model", fake_lookup_ok)

    info = await config_module.resolve_runtime_model_info(
        config=_make_agent_config("gateway-primary")
    )
    assert info.is_fallback is True
    assert info.effective_model_id == "deepseek-v3.2"
    assert info.fallback_reason == "引用的凭据不可用"
    assert info.resolved_custom_headers == (("X-Gateway", "ok"),)

    # 场景 2：系统默认模型 custom_headers 同样损坏 -> 不回退到坏默认模型，保留主模型 credential_error
    async def fake_lookup_broken(model: str):
        return bad_header_primary if model == "gateway-primary" else broken_default

    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "broken-default"}}),
    )
    monkeypatch.setattr(config_module, "_lookup_registered_model", fake_lookup_broken)

    failed_info = await config_module.resolve_runtime_model_info(
        config=_make_agent_config("gateway-primary")
    )
    assert failed_info.is_fallback is False
    assert failed_info.effective_model_id == "gateway-primary"
    assert "自定义请求头凭据已停用" in str(failed_info.credential_error)


@pytest.mark.asyncio
async def test_load_global_llm_api_key_falls_back_to_env_setting(monkeypatch):
    from app.services.ai import agent_model_health as mh

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=""),
    )
    monkeypatch.setattr("app.core.config.settings.LLM_API_KEY", "sk-env-fallback", raising=False)
    assert await mh.load_global_llm_api_key() is True

    monkeypatch.setattr("app.core.config.settings.LLM_API_KEY", "", raising=False)
    assert await mh.load_global_llm_api_key() is False


@pytest.mark.asyncio
async def test_execution_step_empty_response_fallback_still_runs_after_model_fallback_notice():
    from app.services.ai.config import RuntimeModelInfo
    from app.services.ai.pipeline.context import PipelineContext
    from app.services.ai.pipeline.steps.execution_step import ExecutionStep

    class EmptyExecutor:
        async def execute(self, _messages):
            if False:
                yield {}

    class DummyAgentService:
        async def _dispatch_executor(self, **_kwargs):
            return EmptyExecutor()

        async def _maybe_empty_response_fallback(self):
            return "抱歉，本次未生成有效回复，请重试。"

    agent_cfg = _make_agent_config("gpt-4o-mini")
    ctx = PipelineContext(
        user_query="总结本周进展",
        messages=[],
        agent_config=agent_cfg,
        shared_state={
            "agent_config": agent_cfg,
            "runtime_model_info": RuntimeModelInfo(
                configured_model="gpt-4o-mini",
                effective_model_id="deepseek-v3.2",
                source="system_default",
                is_fallback=True,
                fallback_reason="已禁用",
                resolution_status="fallback_system_default",
            ),
        },
    )

    step = ExecutionStep(DummyAgentService())
    chunks = [chunk async for chunk in step.run(ctx)]

    fallback_events = [c for c in chunks if isinstance(c, dict) and c.get("type") == "model_fallback"]
    assert len(fallback_events) == 1
    assert any(
        isinstance(c, dict) and c.get("content") == "抱歉，本次未生成有效回复，请重试。"
        for c in chunks
    )
    assert "主模型 `gpt-4o-mini` 已禁用" in ctx.full_response_content
    assert "抱歉，本次未生成有效回复，请重试。" in ctx.full_response_content


@pytest.mark.asyncio
async def test_probe_only_checks_custom_headers_without_decrypting_or_auditing(monkeypatch):
    from app.services.ai import config as config_module
    from app.services.ai import model_custom_headers as headers_module

    primary_row = _registry_row(model_id="gateway-primary", name="Gateway", api_key="sk-p")
    primary_row.custom_headers = "enc:primary"
    default_row = _registry_row(model_id="deepseek-v3.2", name="DeepSeek-V3.2", api_key="sk-d")
    default_row.custom_headers = "enc:default"

    decrypt_called = []

    async def forbid_resolve_headers(*_args, **_kwargs):
        decrypt_called.append(True)
        raise AssertionError("probe_only=True 不得调用 resolve_model_custom_headers 解密写流水")

    async def fake_probe(raw, **_kwargs):
        if raw == "enc:primary":
            return "自定义请求头「X-Token」关联凭据已停用"
        return None

    async def fake_lookup(model: str):
        return primary_row if model == "gateway-primary" else default_row

    monkeypatch.setattr(headers_module, "resolve_model_custom_headers", forbid_resolve_headers)
    monkeypatch.setattr(config_module, "_probe_custom_headers_credential_issue", fake_probe)
    monkeypatch.setattr(
        config_module.ConfigService,
        "get_all_from_db",
        AsyncMock(return_value={"llm_model_name": {"value": "deepseek-v3.2"}}),
    )
    monkeypatch.setattr(config_module, "_lookup_registered_model", fake_lookup)
    monkeypatch.setattr(config_module, "resolve_model_api_key", AsyncMock(return_value="sk-ok"))

    info = await config_module.resolve_runtime_model_info(
        config=_make_agent_config("gateway-primary"),
        probe_only=True,
    )
    assert decrypt_called == []
    assert info.is_fallback is True
    assert info.effective_model_id == "deepseek-v3.2"
    assert info.fallback_reason == "引用的凭据不可用"
    assert info.resolved_custom_headers is None


