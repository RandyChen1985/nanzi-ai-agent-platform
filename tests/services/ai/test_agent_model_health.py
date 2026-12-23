"""智能体模型健康检查的判定规则测试。

对应设计文档 ``docs/superpowers/specs/2026-10-22-agent-model-health-design.md``。

现场故障：智能体版本里存了一个目标环境并不存在的模型名，UI 上完全看不出来，
只有运行时才报 ``LLM API Key is missing``。这里锁定「哪些模型配置算异常」。
"""

from dataclasses import dataclass

import pytest

from app.services.ai.agent_model_health import (
    ModelRegistrySnapshot,
    evaluate_model_issue,
)


@dataclass
class _Row:
    """模拟 ai_models 行，只保留判定用到的字段。"""

    model_id: str
    name: str
    is_active: bool = True
    api_key: str | None = "sk-test"
    api_key_credential_id: str | None = None


def _snapshot(*rows: _Row) -> ModelRegistrySnapshot:
    return ModelRegistrySnapshot.from_rows(rows)


def test_missing_model_name_is_flagged():
    issue = evaluate_model_issue(None, registry=_snapshot(), has_global_api_key=True)

    assert issue is not None
    assert issue.code == "missing"


def test_blank_model_name_is_flagged():
    issue = evaluate_model_issue("   ", registry=_snapshot(), has_global_api_key=True)

    assert issue is not None
    assert issue.code == "missing"


def test_exact_model_id_match_passes():
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B"))

    assert evaluate_model_issue(
        "qwen3.6-35b", registry=registry, has_global_api_key=False
    ) is None


def test_display_name_alias_match_passes():
    registry = _snapshot(_Row(model_id="deepseek-chat", name="DeepSeek Default"))

    assert evaluate_model_issue(
        "DeepSeek Default", registry=registry, has_global_api_key=False
    ) is None


def test_disabled_model_is_flagged():
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B", is_active=False))

    issue = evaluate_model_issue(
        "qwen3.6-35b", registry=registry, has_global_api_key=True
    )

    assert issue is not None
    assert issue.code == "disabled"
    assert issue.model_name == "qwen3.6-35b"


def test_disabled_model_flagged_even_when_matched_by_name():
    registry = _snapshot(_Row(model_id="deepseek-chat", name="DeepSeek Default", is_active=False))

    issue = evaluate_model_issue(
        "DeepSeek Default", registry=registry, has_global_api_key=True
    )

    assert issue is not None
    assert issue.code == "disabled"


def test_unregistered_model_is_flagged():
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B"))

    issue = evaluate_model_issue(
        "DeepSeek-V3.2", registry=registry, has_global_api_key=True
    )

    assert issue is not None
    assert issue.code == "unregistered"
    assert "DeepSeek-V3.2" in issue.message


def test_ambiguous_display_name_is_flagged_as_unregistered():
    registry = _snapshot(
        _Row(model_id="model-a", name="同名模型"),
        _Row(model_id="model-b", name="同名模型"),
    )

    issue = evaluate_model_issue("同名模型", registry=registry, has_global_api_key=True)

    assert issue is not None
    assert issue.code == "unregistered"
    assert "多个" in issue.message


def test_model_without_key_and_without_global_key_is_flagged():
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B", api_key=None))

    issue = evaluate_model_issue(
        "qwen3.6-35b", registry=registry, has_global_api_key=False
    )

    assert issue is not None
    assert issue.code == "missing_api_key"


def test_model_without_key_but_global_key_present_passes():
    """模型自身没配 key 时仍可回落到全局 llm_api_key，不该误报。"""
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B", api_key="  "))

    assert evaluate_model_issue(
        "qwen3.6-35b", registry=registry, has_global_api_key=True
    ) is None


def test_model_with_key_passes():
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B", api_key="sk-real"))

    assert evaluate_model_issue(
        "qwen3.6-35b", registry=registry, has_global_api_key=False
    ) is None


def test_credential_reference_counts_as_configured_api_key():
    """凭据来源的模型没有 api_key 明文，不能因此被误报成「未配置 API Key」。"""

    registry = _snapshot(
        _Row(model_id="qwen3.6-35b", name="Qwen3.6 35B", api_key=None, api_key_credential_id="sec-1")
    )

    assert evaluate_model_issue(
        "qwen3.6-35b", registry=registry, has_global_api_key=False
    ) is None


def test_unavailable_credential_is_flagged_with_its_reason():
    registry = ModelRegistrySnapshot.from_rows(
        [
            _Row(
                model_id="qwen3.6-35b",
                name="Qwen3.6 35B",
                api_key=None,
                api_key_credential_id="sec-1",
            )
        ],
        credential_issues={"sec-1": "已停用"},
    )

    issue = evaluate_model_issue(
        "qwen3.6-35b", registry=registry, has_global_api_key=True
    )

    assert issue is not None
    assert issue.code == "credential_unavailable"
    assert "已停用" in issue.message


@pytest.mark.asyncio
async def test_load_model_registry_checks_credential_against_effective_base_url(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.services.ai import agent_model_health as mh
    from app.services.ai import model_credential_resolver as resolver

    model_row = SimpleNamespace(
        model_id="glm-4",
        name="GLM 4",
        is_active=True,
        api_key=None,
        api_key_credential_id="sec-1",
        api_base_url=None,
        provider="zhipu",
    )
    secret = SimpleNamespace(id="sec-1")
    model_result = MagicMock()
    model_result.scalars.return_value.all.return_value = [model_row]
    secret_result = MagicMock()
    secret_result.scalars.return_value.all.return_value = [secret]
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[model_result, secret_result])
    seen = []

    def fake_issue(secret_arg, *, target_url=None, allow_external_host=True, **kwargs):
        seen.append((secret_arg.id, target_url, allow_external_host))
        return "目标域名不在白名单"

    monkeypatch.setattr(resolver, "model_credential_issue", fake_issue)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr("app.core.config.settings.LLM_BASE_URL", None, raising=False)

    registry = await mh.load_model_registry(session)
    issue = evaluate_model_issue("glm-4", registry=registry, has_global_api_key=True)

    assert seen == [("sec-1", "https://open.bigmodel.cn/api/paas/v4", True)]
    assert issue is not None
    assert issue.code == "credential_unavailable"
    assert "白名单" in issue.message


@pytest.mark.asyncio
async def test_load_model_registry_keeps_per_model_credential_host_issue(monkeypatch):
    """同一凭据被多个模型复用时，健康状态必须按每个模型的目标地址分别计算。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.services.ai import agent_model_health as mh
    from app.services.ai import model_credential_resolver as resolver

    def _row(model_id: str, url: str):
        return SimpleNamespace(
            model_id=model_id,
            name=model_id,
            is_active=True,
            api_key=None,
            api_key_credential_id="sec-1",
            api_base_url=url,
            provider="openai",
            type="llm",
        )

    rows = [
        _row("allowed-model", "https://allowed.example/v1"),
        _row("blocked-model", "https://blocked.example/v1"),
    ]
    secret = SimpleNamespace(id="sec-1")
    model_result = MagicMock()
    model_result.scalars.return_value.all.return_value = rows
    secret_result = MagicMock()
    secret_result.scalars.return_value.all.return_value = [secret]
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[model_result, secret_result])

    def fake_issue(secret_arg, *, target_url=None, allow_external_host=True, **kwargs):
        return None if "allowed.example" in str(target_url) else "目标域名不在白名单"

    monkeypatch.setattr(resolver, "model_credential_issue", fake_issue)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr("app.core.config.settings.LLM_BASE_URL", None, raising=False)

    registry = await mh.load_model_registry(session)

    assert evaluate_model_issue("allowed-model", registry=registry, has_global_api_key=True) is None
    blocked_issue = evaluate_model_issue(
        "blocked-model", registry=registry, has_global_api_key=True
    )
    assert blocked_issue is not None
    assert blocked_issue.code == "credential_unavailable"
    assert "白名单" in blocked_issue.message


@pytest.mark.asyncio
async def test_load_model_registry_checks_host_when_target_url_is_unknown(monkeypatch):
    """无有效地址时不能跳过 check_host，否则健康状态与运行时拒绝不一致。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.services.ai import agent_model_health as mh
    from app.services.ai import model_credential_resolver as resolver

    model_row = SimpleNamespace(
        model_id="no-target",
        name="no-target",
        is_active=True,
        api_key=None,
        api_key_credential_id="sec-1",
        api_base_url=None,
        provider="other",
        type="llm",
    )
    secret = SimpleNamespace(id="sec-1")
    model_result = MagicMock()
    model_result.scalars.return_value.all.return_value = [model_row]
    secret_result = MagicMock()
    secret_result.scalars.return_value.all.return_value = [secret]
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[model_result, secret_result])
    seen_check_host = []

    def fake_issue(
        secret_arg,
        *,
        target_url=None,
        allow_external_host=True,
        check_host=False,
    ):
        seen_check_host.append(check_host)
        if check_host and not target_url:
            return "未确定请求目标地址，无法校验凭据允许域名白名单"
        return None

    monkeypatch.setattr(resolver, "model_credential_issue", fake_issue)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr("app.core.config.settings.LLM_BASE_URL", None, raising=False)

    registry = await mh.load_model_registry(session)
    issue = evaluate_model_issue("no-target", registry=registry, has_global_api_key=True)

    assert seen_check_host == [True]
    assert issue is not None
    assert issue.code == "credential_unavailable"
    assert "目标地址" in issue.message


@pytest.mark.parametrize(
    "code",
    ["missing", "unregistered", "disabled", "missing_api_key", "credential_unavailable"],
)
def test_every_issue_code_has_a_message(code):
    """告警文案必须能直接展示给用户，不能是空串。"""
    from app.services.ai.agent_model_health import MODEL_ISSUE_LABELS

    assert MODEL_ISSUE_LABELS[code].strip()


@pytest.mark.asyncio
async def test_default_model_issue_is_none_when_configured_and_usable(monkeypatch):
    from unittest.mock import AsyncMock, patch

    from app.core.config import settings
    from app.services.ai import agent_model_health as mh

    monkeypatch.setattr(settings, "LLM_MODEL_NAME", None, raising=False)
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B"))
    with patch(
        "app.services.config_service.ConfigService.get",
        new_callable=AsyncMock,
        return_value="qwen3.6-35b",
    ), patch.object(mh, "load_model_registry", AsyncMock(return_value=registry)), patch.object(
        mh, "load_global_llm_api_key", AsyncMock(return_value=True)
    ):
        assert await mh.load_default_model_issue(None) is None


@pytest.mark.asyncio
async def test_default_model_issue_flags_unconfigured_system_default(monkeypatch):
    from unittest.mock import AsyncMock, patch

    from app.core.config import settings
    from app.services.ai import agent_model_health as mh

    monkeypatch.setattr(settings, "LLM_MODEL_NAME", None, raising=False)
    with patch(
        "app.services.config_service.ConfigService.get",
        new_callable=AsyncMock,
        return_value=None,
    ), patch.object(mh, "load_model_registry", AsyncMock(return_value=_snapshot())), patch.object(
        mh, "load_global_llm_api_key", AsyncMock(return_value=False)
    ):
        issue = await mh.load_default_model_issue(None)

    assert issue is not None
    assert issue.code == "missing"


@pytest.mark.asyncio
async def test_default_model_issue_flags_unregistered_system_default(monkeypatch):
    """系统配置写了一个模型表里没有的模型名——正是现场那种情况。"""
    from unittest.mock import AsyncMock, patch

    from app.core.config import settings
    from app.services.ai import agent_model_health as mh

    monkeypatch.setattr(settings, "LLM_MODEL_NAME", None, raising=False)
    registry = _snapshot(_Row(model_id="qwen3.6-35b", name="Qwen3.6 35B"))
    with patch(
        "app.services.config_service.ConfigService.get",
        new_callable=AsyncMock,
        return_value="DeepSeek-V3.2",
    ), patch.object(mh, "load_model_registry", AsyncMock(return_value=registry)), patch.object(
        mh, "load_global_llm_api_key", AsyncMock(return_value=True)
    ):
        issue = await mh.load_default_model_issue(None)

    assert issue is not None
    assert issue.code == "unregistered"
    assert issue.model_name == "DeepSeek-V3.2"
