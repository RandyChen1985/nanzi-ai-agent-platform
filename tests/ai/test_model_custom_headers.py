"""模型自定义请求头：校验、加密存储、上下文与凭据解析。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.ai import model_custom_headers as custom_headers


pytestmark = pytest.mark.no_infrastructure


def test_normalize_custom_headers_trims_values_and_drops_blank_rows():
    normalized = custom_headers.normalize_model_custom_headers(
        [
            {"name": " X-Tenant-Id ", "value": " {user.dept_code} "},
            {"name": "  ", "value": "", "credential_id": None},
            {"name": " X-Gateway-Token ", "credential_id": " cred-1 "},
        ]
    )

    assert normalized == [
        {
            "name": "X-Tenant-Id",
            "value": "{user.dept_code}",
            "credential_id": None,
        },
        {
            "name": "X-Gateway-Token",
            "value": "",
            "credential_id": "cred-1",
        },
    ]


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ([{"name": "X-Tenant", "value": "a"}, {"name": "x-tenant", "value": "b"}], "重复"),
        ([{"name": "Bad Header", "value": "a"}], "非法字符"),
        ([{"name": "Authorization", "value": "Bearer x"}], "Authorization"),
        ([{"name": "X-Test", "value": "a", "credential_id": "cred-1"}], "凭据"),
        ([{"name": "", "value": "orphan"}], "名称"),
        ([{"name": "X-Test", "value": "a\nb"}], "控制字符"),
    ],
)
def test_normalize_custom_headers_rejects_invalid_shapes(entries, message):
    with pytest.raises(ValueError, match=message):
        custom_headers.normalize_model_custom_headers(entries)


def test_custom_headers_are_encrypted_at_rest_and_round_trip():
    entries = [{"name": "X-Request-Source", "value": "nanzi-console"}]

    encrypted = custom_headers.encrypt_model_custom_headers(entries)

    assert encrypted and "nanzi-console" not in encrypted
    assert custom_headers.decrypt_model_custom_headers(encrypted) == [
        {"name": "X-Request-Source", "value": "nanzi-console", "credential_id": None}
    ]
    assert custom_headers.encrypt_model_custom_headers([]) is None
    assert custom_headers.decrypt_model_custom_headers(None) == []


@pytest.mark.asyncio
async def test_resolve_custom_headers_expands_context_and_injects_credential(monkeypatch):
    credentials = []
    monkeypatch.setattr(
        "app.services.ai.tools.user_placeholders.effective_user_variables",
        lambda user_info=None: {"dept_code": "data-platform"},
    )

    async def fake_resolve(credential_id, **kwargs):
        credentials.append((credential_id, kwargs))
        return "gateway-secret"

    monkeypatch.setattr(custom_headers, "resolve_model_credential_value", fake_resolve)

    resolved = await custom_headers.resolve_model_custom_headers(
        [
            {"name": "X-Tenant-Id", "value": "{user.dept_code}"},
            {"name": "X-Request-Source", "value": "nanzi-console"},
            {"name": "X-Gateway-Token", "credential_id": "cred-1"},
        ],
        target_url="https://api.example.com/v1",
        model_ref="gpt-5",
    )

    assert resolved == {
        "X-Tenant-Id": "data-platform",
        "X-Request-Source": "nanzi-console",
        "X-Gateway-Token": "gateway-secret",
    }
    assert len(credentials) == 1
    credential_id, kwargs = credentials[0]
    assert credential_id == "cred-1"
    assert kwargs["target_url"] == "https://api.example.com/v1"
    assert kwargs["model_ref"] == "gpt-5"
    assert kwargs["slot"] == "header:X-Gateway-Token"
    assert kwargs["expose_credential_name"] is False


@pytest.mark.asyncio
async def test_resolve_custom_headers_skips_context_header_without_user_value(monkeypatch):
    monkeypatch.setattr(
        "app.services.ai.tools.user_placeholders.effective_user_variables",
        lambda user_info=None: {},
    )
    headers = custom_headers.normalize_model_custom_headers(
        [{"name": "X-Tenant-Id", "value": "{user.dept_code}"}]
    )

    resolved = await custom_headers.resolve_model_custom_headers(
        headers,
        target_url="https://api.example.com/v1",
        model_ref="gpt-5",
    )

    assert resolved == {}


@pytest.mark.asyncio
async def test_resolve_custom_headers_fails_when_credential_cannot_resolve(monkeypatch):
    from app.services.ai.model_credential_resolver import ModelCredentialError

    monkeypatch.setattr(
        custom_headers,
        "resolve_model_credential_value",
        AsyncMock(side_effect=ModelCredentialError("凭据已停用")),
    )

    with pytest.raises(ModelCredentialError, match="凭据已停用"):
        await custom_headers.resolve_model_custom_headers(
            [{"name": "X-Gateway-Token", "credential_id": "cred-1"}],
            target_url="https://api.example.com/v1",
            model_ref="gpt-5",
        )


def test_resolve_custom_headers_call_contract_uses_slot_argument():
    """凭据解析需要把 Header 名带入使用流水，不能全记成 api_key。"""
    source = __import__("inspect").getsource(custom_headers.resolve_model_custom_headers)

    assert 'slot=f"header:{name}"' in source


def test_response_exposes_custom_headers_only_for_config_scope():
    from datetime import datetime

    from app.models.ai_model import AIModel
    from app.schemas.ai_model import AIModelResponse

    encrypted = custom_headers.encrypt_model_custom_headers(
        [{"name": "X-Tenant-Id", "value": "{user.dept_code}"}]
    )
    model = AIModel(
        id="model-1",
        name="GLM 4",
        model_id="glm-4",
        provider="zhipu",
        type="llm",
        api_protocol="chat_completions",
        api_key_credential_id=None,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        is_active=True,
        custom_headers=encrypted,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )

    detailed = AIModelResponse.from_orm_custom(model, include_custom_headers=True)
    assert detailed.custom_headers[0].name == "X-Tenant-Id"
    assert detailed.custom_headers[0].value == "{user.dept_code}"

    chat_list = AIModelResponse.from_orm_custom(model)
    assert chat_list.custom_headers == []


def test_response_marks_unreadable_custom_headers_without_dropping_silently():
    from datetime import datetime

    from app.models.ai_model import AIModel
    from app.schemas.ai_model import AIModelResponse

    model = AIModel(
        id="model-1",
        name="GLM 4",
        model_id="glm-4",
        provider="zhipu",
        type="llm",
        api_protocol="chat_completions",
        api_key_credential_id=None,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        is_active=True,
        custom_headers="modelheaders:v1:broken-ciphertext",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )

    detailed = AIModelResponse.from_orm_custom(model, include_custom_headers=True)

    assert detailed.custom_headers == []
    assert detailed.custom_headers_error
    assert "无法解密" in detailed.custom_headers_error
    assert AIModelResponse.from_orm_custom(model).custom_headers_error is None


def test_normalize_custom_headers_rejects_more_than_supported_row_limit():
    entries = [{"name": f"X-Header-{index}", "value": "v"} for index in range(51)]

    with pytest.raises(ValueError, match="最多 50"):
        custom_headers.normalize_model_custom_headers(entries)


def test_mysql_migration_uses_mediumtext_for_encrypted_header_payloads():
    from pathlib import Path

    sql = (
        Path(__file__).resolve().parents[2]
        / "db-prod/V243-add-model-custom-headers.sql"
    ).read_text(encoding="utf-8")

    assert "`custom_headers` MEDIUMTEXT" in sql


def test_test_request_schema_accepts_and_normalizes_custom_headers():
    from app.schemas.ai_model import AIModelTestRequest

    request = AIModelTestRequest(
        provider="openai",
        type="llm",
        model_id="gpt-5",
        custom_headers=[
            {"name": "X-Tenant-Id", "value": "{user.dept_code}"},
            {"name": "", "value": ""},
        ],
    )
    assert [(header.name, header.value) for header in request.custom_headers] == [
        ("X-Tenant-Id", "{user.dept_code}")
    ]
