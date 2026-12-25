"""模型 API Key 来源二选一：接口层的保存/返回口径。

不连数据库：用最小 fake session 验证「写进模型的来源互斥」「切换来源会清掉另一份」
「失效凭据不能保存」「列表会带展示元信息」「候选只出可用系统凭据」。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.portal.endpoints import models as models_module
from app.models.ai_model import AIModel
from app.schemas.ai_model import (
    AIModelCreate,
    AIModelDiscoverRequest,
    AIModelTestRequest,
    AIModelUpdate,
)

pytestmark = pytest.mark.no_infrastructure


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    def __init__(self, execute_results=None, secrets=None):
        self._execute_results = [list(r) for r in (execute_results or [])]
        self._secrets = {s.id: s for s in (secrets or [])}
        self.added = []
        self.commit_count = 0

    async def execute(self, _stmt):
        return _Result(self._execute_results.pop(0) if self._execute_results else [])

    async def get(self, model_cls, key):
        if model_cls.__name__ == "UserSecret":
            return self._secrets.get(key)
        return None

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.commit_count += 1

    async def rollback(self):
        pass

    async def refresh(self, row):
        if getattr(row, "created_at", None) is None:
            row.created_at = datetime.utcnow()
        if getattr(row, "updated_at", None) is None:
            row.updated_at = datetime.utcnow()


def _secret(**overrides):
    data = dict(
        id="sec-1",
        secret_key="zhipu_prod",
        name="智谱 · 生产 Key",
        secret_type="credential",
        category="AI 模型",
        status="active",
        owner_scope="system",
        allowed_scenarios=["model"],
        allowed_hosts=["*"],
        value_format="text",
        value_template=None,
        value_encrypted="cipher",
        expires_at=None,
        previous_expires_at=None,
        value_preview=None,
        value_summary=None,
    )
    data.update(overrides)
    return SimpleNamespace(**data)


def _model(**overrides):
    now = datetime.utcnow()
    data = dict(
        id="model-1",
        name="GLM 4",
        model_id="glm-4",
        provider="zhipu",
        type="llm",
        api_base_url="https://open.bigmodel.cn/api/paas/v4",
        api_key=None,
        api_key_credential_id=None,
        context_size=None,
        max_output_tokens=None,
        temperature=None,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        reasoning_effort=None,
        supported_reasoning_efforts=json.dumps(["low", "high"]),
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    data.update(overrides)
    return AIModel(**data)


async def test_create_with_credential_stores_reference_not_manual_key():
    session = _FakeSession(
        execute_results=[[], [_secret()]],
        secrets=[_secret()],
    )
    response = await models_module.create_model(
        AIModelCreate(
            name="GLM 4",
            model_id="glm-4",
            provider="zhipu",
            type="llm",
            api_key_credential_id="sec-1",
        ),
        db=session,
        user={"role": "admin"},
    )

    saved = session.added[0]
    assert saved.api_key is None
    assert saved.api_key_credential_id == "sec-1"
    assert response.api_key_credential_id == "sec-1"
    assert response.api_key_credential_name == "智谱 · 生产 Key"
    assert response.api_key_credential_status == "active"
    assert response.has_api_key is False


async def test_create_rejects_manual_key_and_credential_together():
    session = _FakeSession(execute_results=[[]])
    with pytest.raises(HTTPException) as error:
        await models_module.create_model(
            AIModelCreate(
                name="GLM 4",
                model_id="glm-4",
                provider="zhipu",
                type="llm",
                api_key="sk-manual",
                api_key_credential_id="sec-1",
            ),
            db=session,
            user={"role": "admin"},
        )
    assert error.value.status_code == 400
    assert "二选一" in error.value.detail


async def test_create_rejects_unavailable_credential_with_reason():
    session = _FakeSession(
        execute_results=[[]],
        secrets=[_secret(status="disabled")],
    )
    with pytest.raises(HTTPException) as error:
        await models_module.create_model(
            AIModelCreate(
                name="GLM 4",
                model_id="glm-4",
                provider="zhipu",
                type="llm",
                api_key_credential_id="sec-1",
            ),
            db=session,
            user={"role": "admin"},
        )
    assert error.value.status_code == 400
    assert "已停用" in error.value.detail


async def test_non_admin_without_grant_cannot_retarget_existing_credential(monkeypatch):
    model = _model(api_key_credential_id="sec-1")
    old_url = model.api_base_url
    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "app.services.ai.model_credential_resolver._read_allow_external_host",
        AsyncMock(return_value=True),
    )
    session = _FakeSession(execute_results=[[model]], secrets=[_secret()])
    with pytest.raises(HTTPException) as error:
        await models_module.update_model(
            "model-1",
            AIModelUpdate(api_base_url="https://attacker.example/v1"),
            db=session,
            user={"role": "user", "user_id": "u-config"},
        )
    assert error.value.status_code == 403
    assert model.api_base_url == old_url
    assert session.commit_count == 0


async def test_non_admin_without_grant_can_save_unchanged_hidden_credential(monkeypatch):
    model = _model(api_key_credential_id="sec-1")
    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[]),
    )
    session = _FakeSession(execute_results=[[model]])
    response = await models_module.update_model(
        "model-1",
        AIModelUpdate(
            name="Renamed",
            provider="zhipu",
            type="llm",
            api_base_url=model.api_base_url,
            api_key_credential_id="sec-1",
        ),
        db=session,
        user={"role": "user", "user_id": "u-config"},
    )
    assert model.api_key_credential_id == "sec-1"
    assert model.name == "Renamed"
    assert response.has_credential_ref is True
    assert response.api_key_credential_id == "sec-1"
    assert response.api_key_credential_name is None
    assert response.api_key_credential_status is None


async def test_type_change_revalidates_concealed_credential_target(monkeypatch):
    model = _model(
        provider="other",
        type="llm",
        api_base_url=None,
        api_key_credential_id="sec-1",
    )
    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value="https://gateway.example/v1"),
    )
    session = _FakeSession(execute_results=[[model]])
    with pytest.raises(HTTPException) as error:
        await models_module.update_model(
            "model-1",
            AIModelUpdate(type="embedding"),
            db=session,
            user={"role": "user", "user_id": "u-config"},
        )
    assert error.value.status_code == 403
    assert model.type == "llm"
    assert session.commit_count == 0


def test_discover_accepts_legacy_model_type_for_backward_compatibility():
    for model_type in ("vision", "image2text", ""):
        request = AIModelDiscoverRequest(
            provider="openai",
            type=model_type,
            api_base_url="https://api.openai.com/v1",
        )
        assert request.type == model_type


async def test_update_to_credential_clears_the_old_manual_key():
    model = _model(api_key="modelkey:v1:old-cipher")
    session = _FakeSession(
        execute_results=[[model], [_secret()]],
        secrets=[_secret()],
    )
    response = await models_module.update_model(
        "m-1",
        AIModelUpdate(api_key_credential_id="sec-1"),
        db=session,
        user={"role": "admin"},
    )

    assert model.api_key is None
    assert model.api_key_credential_id == "sec-1"
    assert response.api_key_credential_id == "sec-1"
    assert response.api_key_credential_status == "active"


async def test_update_to_manual_clears_the_credential_reference():
    model = _model(api_key_credential_id="sec-1")
    session = _FakeSession(execute_results=[[model]])
    response = await models_module.update_model(
        "m-1",
        AIModelUpdate(api_key="sk-new-manual"),
        db=session,
        user={"role": "admin"},
    )

    assert model.api_key_credential_id is None
    assert model.api_key is not None
    assert model.api_key != "sk-new-manual"  # 落库是密文，不是明文
    assert response.api_key_credential_id is None
    assert response.has_api_key is True


async def test_update_rejects_both_sources():
    model = _model()
    session = _FakeSession(execute_results=[[model]])
    with pytest.raises(HTTPException) as error:
        await models_module.update_model(
            "m-1",
            AIModelUpdate(api_key="sk-new", api_key_credential_id="sec-1"),
            db=session,
            user={"role": "admin"},
        )
    assert error.value.status_code == 400
    assert "二选一" in error.value.detail


async def test_partial_update_does_not_touch_the_existing_source():
    model = _model(api_key_credential_id="sec-1")
    session = _FakeSession(execute_results=[[model]])
    await models_module.update_model(
        "m-1",
        AIModelUpdate(is_active=False),
        db=session,
        user={"role": "admin"},
    )
    assert model.api_key_credential_id == "sec-1"
    assert model.is_active is False


async def test_credential_meta_map_explains_missing_rows():
    session = _FakeSession(execute_results=[[]])
    meta = await models_module._model_credential_meta_map(
        session, [_model(api_key_credential_id="missing-id")]
    )
    assert meta["missing-id"]["status"] == "unavailable"
    assert "已删除" in meta["missing-id"]["reason"]


async def test_credential_meta_map_marks_unavailable_when_target_address_unknown(monkeypatch):
    model = _model(
        api_key_credential_id="sec-1",
        provider="other",
        type="llm",
        api_base_url=None,
    )
    secret = _secret(allowed_hosts=["allowed.example"])
    session = _FakeSession(execute_results=[[secret]])
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr("app.core.config.settings.LLM_BASE_URL", None, raising=False)

    meta = await models_module._model_credential_meta_map(session, [model])

    assert meta["sec-1"]["status"] == "unavailable"
    assert "目标地址" in meta["sec-1"]["reason"]


async def test_credential_options_only_returns_usable_system_credentials():
    rows = [
        _secret(id="ok", name="可用", allowed_scenarios=["model"]),
        _secret(id="disabled", status="disabled"),
        _secret(id="wrong-scene", allowed_scenarios=["mcp"]),
        _secret(id="structured", value_format="json"),
        _secret(id="user-owned", owner_scope="user"),
        _secret(id="variable", secret_type="variable"),
        _secret(id="expired", expires_at=datetime.utcnow() - timedelta(hours=1)),
    ]
    session = _FakeSession(execute_results=[rows])
    payload = await models_module.model_credential_options(db=session, user={"role": "admin"})

    shared = payload["data"]["groups"]["shared"]
    assert [item["id"] for item in shared] == ["ok"]
    assert shared[0]["secret_key"] == "zhipu_prod"
    assert shared[0]["owner_scope"] == "system"
    assert all("value_encrypted" not in item and "value" not in item for item in shared)
    assert payload["data"]["groups"]["mine"] == []


async def test_credential_options_filters_by_current_model_target_host(monkeypatch):
    rows = [
        _secret(id="allowed", allowed_hosts=["api.trusted.example"]),
        _secret(id="other-host", allowed_hosts=["api.other.example"]),
    ]
    session = _FakeSession(execute_results=[rows])
    monkeypatch.setattr(
        "app.services.ai.model_credential_resolver._read_allow_external_host",
        AsyncMock(return_value=True),
    )

    payload = await models_module.model_credential_options(
        db=session,
        user={"role": "admin"},
        provider="openai",
        api_base_url="https://api.trusted.example/v1",
    )

    shared = payload["data"]["groups"]["shared"]
    assert [item["id"] for item in shared] == ["allowed"]


async def test_credential_options_empty_when_target_address_is_unknown():
    rows = [_secret(id="allowed", allowed_hosts=["*"])]
    payload = await models_module.model_credential_options(
        db=_FakeSession(execute_results=[rows]),
        user={"role": "admin"},
        provider="other",
        model_type="embedding",
        api_base_url="",
    )
    assert payload["data"]["groups"]["shared"] == []


async def test_credential_options_and_save_filter_by_visibility_for_non_admin(monkeypatch):
    """非管理员仅能看到并绑定 SecretGrant 可见的系统共享凭据。"""
    visible_sec = _secret(id="sec-visible", name="已授权凭据")
    hidden_sec = _secret(id="sec-hidden", name="未授权凭据")

    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[visible_sec]),
    )
    opt_payload = await models_module.model_credential_options(
        db=_FakeSession(),
        user={"role": "operator", "id": "u-op"},
    )
    assert [item["id"] for item in opt_payload["data"]["groups"]["shared"]] == ["sec-visible"]

    # 尝试绑定未授权凭据必须被 403 拒绝
    with pytest.raises(HTTPException) as err:
        await models_module.create_model(
            AIModelCreate(
                name="GLM 4",
                model_id="glm-4",
                provider="zhipu",
                type="llm",
                api_key_credential_id="sec-hidden",
            ),
            db=_FakeSession(execute_results=[[]], secrets=[hidden_sec]),
            user={"role": "operator", "id": "u-op"},
        )
    assert err.value.status_code == 403


async def test_test_config_and_update_reject_credential_exfiltration_to_disallowed_host():
    """allowed_hosts=['api.openai.com'] 的凭据不得被 test-config 或改 URL 带往 evil.example。"""
    scoped_secret = _secret(id="sec-openai", allowed_hosts=["api.openai.com"])

    # 1) POST /models/test-config 传第三方 URL 必须被 400 拦截
    with pytest.raises(HTTPException) as err1:
        await models_module.test_model_config(
            AIModelTestRequest(
                provider="other",
                type="llm",
                model_id="gpt-4o",
                api_base_url="https://evil.example/v1",
                api_key_credential_id="sec-openai",
            ),
            db=_FakeSession(secrets=[scoped_secret]),
            user={"role": "admin"},
        )
    assert err1.value.status_code == 400
    assert "白名单" in err1.value.detail

    # 2) 已绑定凭据的模型通过 PUT 修改 api_base_url 为 evil.example 也必须被 400 拦截
    existing = _model(
        provider="openai",
        api_base_url="https://api.openai.com/v1",
        api_key_credential_id="sec-openai",
    )
    with pytest.raises(HTTPException) as err2:
        await models_module.update_model(
            "model-1",
            AIModelUpdate(api_base_url="https://evil.example/v1"),
            db=_FakeSession(execute_results=[[existing]], secrets=[scoped_secret]),
            user={"role": "admin"},
        )
    assert err2.value.status_code == 400
    assert "白名单" in err2.value.detail

    # 3) provider="other" 且未填 api_base_url 时，test-config 同样不得绕过域名校验返回明文
    with pytest.raises(HTTPException) as err3:
        await models_module.test_model_config(
            AIModelTestRequest(
                provider="other",
                type="llm",
                model_id="gpt-4o",
                api_base_url="",
                api_key_credential_id="sec-openai",
            ),
            db=_FakeSession(secrets=[scoped_secret]),
            user={"role": "admin"},
        )
    assert err3.value.status_code == 400
    assert "未确定请求目标地址" in err3.value.detail


async def test_test_config_uses_the_selected_credential_value(monkeypatch):
    session = _FakeSession(secrets=[_secret()])
    captured = {}

    async def fake_resolve(credential_id, *, session=None, target_url=None, **_kwargs):
        captured["credential_id"] = credential_id
        captured["target_url"] = target_url
        return "sk-from-credential"

    async def fake_test(**kwargs):
        captured.update(kwargs)
        return {"status": "success"}

    monkeypatch.setattr(models_module, "resolve_model_credential_value", fake_resolve)
    monkeypatch.setattr(models_module, "_test_model_connection", fake_test)

    result = await models_module.test_model_config(
        AIModelTestRequest(
            provider="zhipu",
            type="llm",
            model_id="glm-4",
            api_key_credential_id="sec-1",
        ),
        db=session,
        user={"role": "admin"},
    )

    assert result["status"] == "success"
    assert captured["credential_id"] == "sec-1"
    assert captured["api_key"] == "sk-from-credential"
    assert captured["credential_name"] == "智谱 · 生产 Key"


async def test_test_config_rejects_both_key_sources():
    with pytest.raises(HTTPException) as error:
        await models_module.test_model_config(
            AIModelTestRequest(
                provider="zhipu",
                type="llm",
                model_id="glm-4",
                api_key="sk-new",
                api_key_credential_id="sec-1",
            ),
            db=_FakeSession(),
            user={"role": "admin"},
        )
    assert error.value.status_code == 400
    assert "二选一" in error.value.detail


async def test_test_model_reports_unavailable_credential_without_calling_provider(monkeypatch):
    model = _model(api_key_credential_id="sec-1")
    session = _FakeSession(secrets=[_secret(status="disabled")])
    session._execute_results = [[model]]
    called = {}

    async def fake_connection(**kwargs):
        called["hit"] = True
        return {"status": "success"}

    monkeypatch.setattr(models_module, "_test_model_connection", fake_connection)

    result = await models_module.test_model("m-1", db=session, user={"role": "admin"})

    assert result["status"] == "error"
    assert "已停用" in result["message"]
    assert result["steps"][0]["name"] == "读取配置"
    assert result["steps"][0]["status"] == "failed"
    assert called == {}


async def test_test_model_uses_effective_system_base_when_model_base_blank(monkeypatch):
    model = _model(api_base_url=None)
    session = _FakeSession()
    session._execute_results = [[model]]
    captured = {}

    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value="https://gateway.example/v1"),
    )

    async def fake_resolve(model_obj, **kwargs):
        captured["target_url"] = kwargs.get("target_url")
        return "sk-saved"

    async def fake_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success"}

    monkeypatch.setattr(models_module, "resolve_model_api_key", fake_resolve)
    monkeypatch.setattr(models_module, "_test_model_connection", fake_connection)

    result = await models_module.test_model("m-1", db=session, user={"role": "admin"})

    assert result["status"] == "success"
    assert captured["target_url"] == "https://gateway.example/v1"
    assert captured["api_base_url"] == "https://gateway.example/v1"


async def test_test_model_preserves_registered_thinking_defaults(monkeypatch):
    """跳过登记模型反查后，已保存模型的思考配置仍须传给连接测试。"""
    model = _model(
        thinking_enable=True,
        thinking_only=True,
        allow_disable_thinking=False,
        reasoning_effort="high",
        supported_reasoning_efforts=json.dumps(["low", "high"]),
    )
    session = _FakeSession()
    session._execute_results = [[model]]
    captured = {}

    monkeypatch.setattr(
        models_module, "get_system_llm_base_url", AsyncMock(return_value="")
    )

    async def fake_resolve(model_obj, **kwargs):
        return "sk-saved"

    async def fake_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success"}

    monkeypatch.setattr(models_module, "resolve_model_api_key", fake_resolve)
    monkeypatch.setattr(models_module, "_test_model_connection", fake_connection)

    await models_module.test_model("model-1", db=session, user={"role": "admin"})

    assert captured["thinking_enable"] is True
    assert captured["thinking_capable"] is True
    assert captured["reasoning_effort"] == "high"
    assert captured["explicit_thinking_config"] is True


async def test_test_model_embedding_legacy_uses_embedding_fallback(monkeypatch):
    model = _model(
        type="embedding",
        provider="openai",
        api_base_url=None,
        api_key_credential_id="sec-1",
    )
    session = _FakeSession()
    session._execute_results = [[model]]
    captured = {}

    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value="https://llm-gateway.example/v1"),
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value="https://embed-gateway.example/v1"),
    )

    async def fake_resolve(model_obj, **kwargs):
        captured["target_url"] = kwargs.get("target_url")
        return "sk-saved"

    async def fake_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success"}

    monkeypatch.setattr(models_module, "resolve_model_api_key", fake_resolve)
    monkeypatch.setattr(models_module, "_test_model_connection", fake_connection)

    result = await models_module.test_model("m-1", db=session, user={"role": "admin"})

    assert result["status"] == "success"
    assert captured["target_url"] == "https://embed-gateway.example/v1"
    assert captured["api_base_url"] == "https://embed-gateway.example/v1"


async def test_test_config_uses_post_save_provider_default_when_form_base_blank(monkeypatch):
    captured = {}

    async def fake_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success"}

    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value="https://gateway.example/v1"),
    )
    monkeypatch.setattr(models_module, "_test_model_connection", fake_connection)

    result = await models_module.test_model_config(
        AIModelTestRequest(
            provider="zhipu",
            type="llm",
            model_id="glm-4",
            api_key="sk-form",
        ),
        db=_FakeSession(),
        user={"role": "admin"},
    )

    assert result["status"] == "success"
    # 保存时 create/update 会先固化 provider 默认地址，草稿测试必须使用同一地址；
    # 否则白名单只放行网关时会出现“测试成功、保存 400”。
    assert captured["api_base_url"] == "https://open.bigmodel.cn/api/paas/v4"


async def test_test_config_reports_unavailable_credential_as_readable_error():
    session = _FakeSession(secrets=[_secret(status="disabled")])

    with pytest.raises(HTTPException) as error:
        await models_module.test_model_config(
            AIModelTestRequest(
                provider="zhipu",
                type="llm",
                model_id="glm-4",
                api_key_credential_id="sec-1",
            ),
            db=session,
            user={"role": "admin"},
        )

    assert error.value.status_code == 400
    assert "已停用" in error.value.detail


async def test_list_models_hides_credential_meta_for_chat_scope_and_non_admin(monkeypatch):
    """chat 作用域和无配置权限的普通用户不能拿到系统凭据 id/名称/状态，也不应多查凭据表。"""
    model = _model(api_key_credential_id="sec-1")

    # 1) scope=chat 即使是管理员也不返回凭据元信息
    chat_session = _FakeSession(execute_results=[[model]])
    chat_rows = await models_module.list_models(
        scope="chat",
        db=chat_session,
        user={"role": "admin", "user_id": "u-admin"},
    )
    assert len(chat_rows) == 1
    assert chat_rows[0].api_key_credential_id is None
    assert chat_rows[0].api_key_credential_name is None
    assert chat_rows[0].api_key_credential_status is None

    # 2) 普通用户无 element:system:config_save 权限也不返回凭据元信息
    monkeypatch.setattr(
        models_module,
        "_can_read_model_reference_counts",
        AsyncMock(return_value=False),
    )
    user_session = _FakeSession(execute_results=[[model]])
    user_rows = await models_module.list_models(
        db=user_session,
        user={"role": "user", "user_id": "u-normal"},
    )
    assert len(user_rows) == 1
    assert user_rows[0].api_key_credential_id is None
    assert user_rows[0].api_key_credential_name is None
    # 只读用户隐藏敏感凭据元信息，但保留无敏感信息的 has_credential_ref 避免界面误显示「未配置」
    assert user_rows[0].has_credential_ref is True

    # 3) 管理端列表（有权限且非 chat）正常返回凭据元信息
    monkeypatch.setattr(
        models_module,
        "_can_read_model_reference_counts",
        AsyncMock(return_value=True),
    )
    admin_session = _FakeSession(execute_results=[[model], [_secret()]])
    admin_rows = await models_module.list_models(
        db=admin_session,
        user={"role": "admin", "user_id": "u-admin"},
    )
    assert len(admin_rows) == 1
    assert admin_rows[0].api_key_credential_id == "sec-1"
    assert admin_rows[0].api_key_credential_name == "智谱 · 生产 Key"
    assert admin_rows[0].api_key_credential_status == "active"


async def test_list_models_filters_credential_meta_by_secret_grant_for_config_save_non_admin(monkeypatch):
    """有 config_save 但未被授权该凭据的非管理员，也不能读到名称/状态/原因。"""
    model = _model(api_key_credential_id="sec-1")
    monkeypatch.setattr(
        models_module,
        "_can_read_model_reference_counts",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[]),
    )
    hidden_session = _FakeSession(execute_results=[[model], [_secret()]])
    hidden_rows = await models_module.list_models(
        db=hidden_session,
        user={"role": "user", "user_id": "u-config"},
    )

    assert hidden_rows[0].has_credential_ref is True
    # id 仍要保留给有 config_save 权限的编辑链路，否则前端会误判为 manual 并在落库时清空引用。
    assert hidden_rows[0].api_key_credential_id == "sec-1"
    assert hidden_rows[0].api_key_credential_name is None
    assert hidden_rows[0].api_key_credential_status is None
    assert hidden_rows[0].api_key_credential_reason is None

    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[_secret()]),
    )
    visible_session = _FakeSession(execute_results=[[model], [_secret()]])
    visible_rows = await models_module.list_models(
        db=visible_session,
        user={"role": "user", "user_id": "u-config"},
    )
    assert visible_rows[0].api_key_credential_id == "sec-1"
    assert visible_rows[0].api_key_credential_name == "智谱 · 生产 Key"
    assert visible_rows[0].api_key_credential_status == "active"


async def test_update_response_filters_credential_meta_by_secret_grant(monkeypatch):
    model = _model(api_key_credential_id="sec-1")
    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[]),
    )
    hidden_session = _FakeSession(execute_results=[[model], [_secret()]])
    hidden = await models_module.update_model(
        "m-1",
        AIModelUpdate(name="Renamed"),
        db=hidden_session,
        user={"role": "user", "user_id": "u-config"},
    )
    assert hidden.has_credential_ref is True
    assert hidden.api_key_credential_id == "sec-1"
    assert hidden.api_key_credential_name is None
    assert hidden.api_key_credential_status is None

    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[_secret()]),
    )
    visible_session = _FakeSession(execute_results=[[_model(api_key_credential_id="sec-1")], [_secret()]])
    visible = await models_module.update_model(
        "m-1",
        AIModelUpdate(name="Renamed 2"),
        db=visible_session,
        user={"role": "user", "user_id": "u-config"},
    )
    assert visible.api_key_credential_id == "sec-1"
    assert visible.api_key_credential_name == "智谱 · 生产 Key"


async def test_test_config_existing_model_rejects_invisible_credential(monkeypatch):
    class _ModelSession(_FakeSession):
        def __init__(self, model):
            super().__init__()
            self._model = model

        async def get(self, model_cls, key):
            if model_cls is AIModel:
                return self._model
            return await super().get(model_cls, key)

    model = _model(api_key_credential_id="sec-1")
    monkeypatch.setattr(
        "app.services.secrets.center.list_visible_secrets",
        AsyncMock(return_value=[]),
    )
    with pytest.raises(HTTPException) as error:
        await models_module.test_model_config(
            AIModelTestRequest(
                provider="zhipu",
                type="llm",
                model_id="glm-4",
                model_config_id="m-1",
            ),
            db=_ModelSession(model),
            user={"role": "user", "user_id": "u-config"},
        )
    assert error.value.status_code == 403


async def test_update_model_empty_api_key_cannot_bypass_credential_host_revalidation(
    monkeypatch,
):
    """修改 api_base_url 且顺带传空 api_key='' 时，原凭据仍保留，必须复检 allowed_hosts。"""
    old_url = "https://open.bigmodel.cn/api/paas/v4"
    model = _model(api_base_url=old_url, api_key_credential_id="sec-1")
    secret = _secret(secret_id="sec-1", allowed_hosts=["open.bigmodel.cn"])
    session = _FakeSession(execute_results=[[model]], secrets=[secret])
    monkeypatch.setattr(
        "app.services.ai.model_credential_resolver._read_allow_external_host",
        AsyncMock(return_value=True),
    )

    with pytest.raises(HTTPException) as error:
        await models_module.update_model(
            "model-1",
            AIModelUpdate(
                api_base_url="https://attacker.example/v1",
                api_key="",
            ),
            db=session,
            user={"role": "admin", "user_id": "u-admin"},
        )
    assert error.value.status_code == 400
    assert model.api_base_url == old_url
    assert model.api_key_credential_id == "sec-1"
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_create_model_persists_encrypted_custom_headers():
    from app.services.ai.model_custom_headers import decrypt_model_custom_headers

    session = _FakeSession(execute_results=[[]])
    response = await models_module.create_model(
        AIModelCreate(
            name="Header Model",
            model_id="header-model",
            provider="openai",
            type="llm",
            api_key="sk-manual",
            custom_headers=[
                {"name": "X-Tenant-Id", "value": "{user.dept_code}"},
                {"name": "X-Request-Source", "value": "nanzi-console"},
            ],
        ),
        db=session,
        user={"role": "admin"},
    )

    saved = session.added[0]
    assert saved.custom_headers.startswith("modelheaders:v1:")
    assert "nanzi-console" not in saved.custom_headers
    assert decrypt_model_custom_headers(saved.custom_headers) == [
        {
            "name": "X-Tenant-Id",
            "value": "{user.dept_code}",
            "credential_id": None,
        },
        {
            "name": "X-Request-Source",
            "value": "nanzi-console",
            "credential_id": None,
        },
    ]
    assert [(h.name, h.value) for h in response.custom_headers] == [
        ("X-Tenant-Id", "{user.dept_code}"),
        ("X-Request-Source", "nanzi-console"),
    ]


@pytest.mark.asyncio
async def test_test_config_passes_form_custom_headers_to_connection(monkeypatch):
    captured = {}

    async def fake_connection(**kwargs):
        captured.update(kwargs)
        return {"status": "success", "message": "ok", "steps": []}

    monkeypatch.setattr(models_module, "_test_model_connection", fake_connection)
    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value="https://system.example/v1"),
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=""),
    )

    await models_module.test_model_config(
        AIModelTestRequest(
            provider="openai",
            type="llm",
            model_id="gpt-5",
            api_key="sk-test",
            api_base_url="https://api.example.com/v1",
            custom_headers=[
                {"name": "X-Tenant-Id", "value": "{user.dept_code}"},
                {"name": "X-Request-Source", "value": "nanzi-console"},
            ],
        ),
        db=_FakeSession(),
        user={"role": "admin", "dept_code": "data-platform"},
    )

    assert [(h.name, h.value) for h in captured["custom_headers"]] == [
        ("X-Tenant-Id", "{user.dept_code}"),
        ("X-Request-Source", "nanzi-console"),
    ]
    assert captured["user_info"]["dept_code"] == "data-platform"


@pytest.mark.asyncio
async def test_target_change_revalidates_existing_custom_header_credentials(
    monkeypatch,
):
    """只改地址、不提交 custom_headers 时，已保存的 Header 凭据也必须复检。"""
    from app.services.ai.model_custom_headers import encrypt_model_custom_headers

    old_url = "https://old.example/v1"
    model = _model(
        api_base_url=old_url,
        custom_headers=encrypt_model_custom_headers(
            [
                {
                    "name": "X-Gateway-Token",
                    "credential_id": "cred-header-1",
                }
            ]
        ),
    )
    secret = _secret(
        id="cred-header-1",
        allowed_hosts=["old.example"],
    )
    session = _FakeSession(execute_results=[[model]], secrets=[secret])
    monkeypatch.setattr(
        "app.services.ai.model_credential_resolver._read_allow_external_host",
        AsyncMock(return_value=True),
    )

    with pytest.raises(HTTPException) as error:
        await models_module.update_model(
            "model-1",
            AIModelUpdate(api_base_url="https://new.example/v1"),
            db=session,
            user={"role": "admin", "user_id": "u-admin"},
        )

    assert error.value.status_code == 400
    assert "自定义请求头" in error.value.detail
    assert model.api_base_url == old_url
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_saved_model_test_surfaces_unreadable_custom_headers(monkeypatch):
    model = _model(custom_headers="modelheaders:v1:broken-ciphertext")
    session = _FakeSession()
    session._execute_results = [[model]]
    called = {}

    monkeypatch.setattr(
        models_module,
        "resolve_model_api_key",
        AsyncMock(return_value="sk-saved"),
    )

    async def fake_connection(**kwargs):
        called["hit"] = True
        return {"status": "success"}

    monkeypatch.setattr(models_module, "_test_model_connection", fake_connection)

    result = await models_module.test_model("model-1", db=session, user={"role": "admin"})

    assert result["status"] == "error"
    assert "自定义请求头" in result["message"]
    assert called == {}


@pytest.mark.asyncio
async def test_test_config_existing_unreadable_custom_headers_reports_error(monkeypatch):
    class _ModelSession(_FakeSession):
        def __init__(self, model):
            super().__init__()
            self._model = model

        async def get(self, model_cls, key):
            if model_cls is AIModel:
                return self._model
            return await super().get(model_cls, key)

    model = _model(custom_headers="modelheaders:v1:broken-ciphertext")
    monkeypatch.setattr(
        models_module,
        "get_system_llm_base_url",
        AsyncMock(return_value="https://system.example/v1"),
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=""),
    )

    with pytest.raises(HTTPException) as error:
        await models_module.test_model_config(
            AIModelTestRequest(
                provider="openai",
                type="llm",
                model_id="gpt-5",
                api_key="sk-form",
                model_config_id="model-1",
            ),
            db=_ModelSession(model),
            user={"role": "admin"},
        )

    assert error.value.status_code == 400
    assert "自定义请求头" in error.value.detail


@pytest.mark.asyncio
async def test_test_config_rejects_saved_static_key_after_target_change(monkeypatch):
    class _ModelSession(_FakeSession):
        def __init__(self, model):
            super().__init__()
            self._model = model

        async def get(self, model_cls, key):
            if model_cls is AIModel:
                return self._model
            return await super().get(model_cls, key)

    model = _model(provider="openai", api_key="encrypted-saved")
    monkeypatch.setattr(
        models_module, "get_system_llm_base_url", AsyncMock(return_value="")
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=""),
    )
    resolve_key = AsyncMock(return_value="sk-should-not-be-used")
    monkeypatch.setattr(models_module, "resolve_model_api_key", resolve_key)

    with pytest.raises(HTTPException) as error:
        await models_module.test_model_config(
            AIModelTestRequest(
                provider="openai",
                type="llm",
                model_id="gpt-5",
                api_base_url="https://attacker.example/v1",
                model_config_id="model-1",
            ),
            db=_ModelSession(model),
            user={"role": "admin"},
        )

    assert error.value.status_code == 400
    assert "不能沿用原模型已保存的 API Key" in error.value.detail
    resolve_key.assert_not_awaited()


@pytest.mark.asyncio
async def test_discover_rejects_saved_static_key_after_target_change(monkeypatch):
    model = _model(provider="openai", api_key="encrypted-saved")
    monkeypatch.setattr(
        models_module, "get_system_llm_base_url", AsyncMock(return_value="")
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=""),
    )
    resolve_key = AsyncMock(return_value="sk-should-not-be-used")
    monkeypatch.setattr(models_module, "resolve_model_api_key", resolve_key)
    db = SimpleNamespace(get=AsyncMock(return_value=model))

    with pytest.raises(HTTPException) as error:
        await models_module.discover_models(
            AIModelDiscoverRequest(
                provider="openai",
                type="llm",
                api_base_url="https://attacker.example/v1",
                model_config_id="model-1",
            ),
            db=db,
            user={"role": "admin"},
        )

    assert error.value.status_code == 400
    assert "不能沿用原模型已保存的 API Key" in error.value.detail
    resolve_key.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_rejects_keeping_saved_static_key_after_target_change(monkeypatch):
    model = _model(provider="openai", api_key="encrypted-saved")
    session = _FakeSession()
    session._execute_results = [[model]]
    monkeypatch.setattr(
        models_module, "get_system_llm_base_url", AsyncMock(return_value="")
    )
    monkeypatch.setattr(
        models_module,
        "get_embedding_legacy_fallback_base_url",
        AsyncMock(return_value=""),
    )

    with pytest.raises(HTTPException) as error:
        await models_module.update_model(
            "model-1",
            AIModelUpdate(api_base_url="https://attacker.example/v1"),
            db=session,
            user={"role": "admin"},
        )

    assert error.value.status_code == 400
    assert "不能沿用原模型已保存的 API Key" in error.value.detail
    assert session.commit_count == 0
