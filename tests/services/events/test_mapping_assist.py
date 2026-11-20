"""AI mapping assist (config-time): redact, parse, schema-validate; mock LLM."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.events.mapping_assist import (
    MappingAssistError,
    merge_mapping_with_current,
    parse_model_mapping_response,
    redact_samples_for_prompt,
    suggest_mapping,
    validate_mapping_dict,
)


def test_redact_samples_masks_authorization_and_tokenish_values():
    headers, body = redact_samples_for_prompt(
        {
            "Authorization": "Bearer super-secret-token-value-abcdef",
            "x-signature": "sha256=0123456789abcdef0123456789abcdef",
            "content-type": "application/json",
        },
        {
            "api_key": "nzi_live_abcdefghijklmnopqrstuvwxyz",
            "data": {"id": "42", "note": "ok"},
        },
    )
    assert "Bearer" not in json.dumps(headers) or "REDACTED" in json.dumps(headers)
    assert "super-secret" not in json.dumps(headers)
    assert "0123456789abcdef" not in json.dumps(headers)
    assert headers.get("content-type") == "application/json"
    assert "nzi_live" not in json.dumps(body) or body["api_key"] in (
        "******",
        "***REDACTED***",
    )
    assert body["data"]["id"] == "42"


def test_validate_mapping_discards_illegal_paths_and_unknown_keys():
    cleaned, discarded = validate_mapping_dict(
        {
            "external_id": "$.data.id",
            "type_template": "order.{$.data.kind}",
            "subject": "$.items[0].id",  # illegal: brackets
            "summary": "$.data..note",  # illegal: recursive
            "evil_script": "$.__proto__",
            "detail": "$.data.detail",
            "ping_when": {"path": "$.data.kind[*]", "equals": "ping", "extra": 1},
        }
    )
    assert cleaned["external_id"] == "$.data.id"
    assert cleaned["type_template"] == "order.{$.data.kind}"
    assert cleaned["detail"] == "$.data.detail"
    assert "subject" not in cleaned
    assert "summary" not in cleaned
    assert "ping_when" not in cleaned
    assert "evil_script" in discarded
    assert "subject" in discarded
    assert "summary" in discarded
    assert "ping_when" in discarded


def test_validate_mapping_requires_external_id_and_type_template():
    with pytest.raises(MappingAssistError, match="required"):
        validate_mapping_dict({"external_id": "$.items[*].id", "type_template": "x"})


def test_parse_model_mapping_response_accepts_fenced_json():
    payload = {
        "mapping": {
            "external_id": "$.data.id",
            "type_template": "order.{$.data.kind}",
            "subject": "$.data.id",
            "summary": "$.data.note",
            "ping_when": {"path": "$.data.kind", "equals": "ping"},
        },
        "verify_header": "X-Hub-Signature-256",
        "verify_prefix": "sha256=",
        "notes": "订单在 data 下",
    }
    draft = parse_model_mapping_response(f"```json\n{json.dumps(payload)}\n```")
    assert draft.mapping["external_id"] == "$.data.id"
    assert draft.verify_header == "X-Hub-Signature-256"
    assert draft.verify_prefix == "sha256="
    assert "订单" in (draft.notes or "")
    assert draft.to_mapping_dict()["type_template"] == "order.{$.data.kind}"
    assert "verify_header" not in draft.to_mapping_dict()


@pytest.mark.asyncio
async def test_suggest_mapping_mocks_llm_and_returns_validated_draft():
    model_json = json.dumps(
        {
            "mapping": {
                "external_id": "$.data.order.id",
                "type_template": "order.{$.data.kind}",
                "subject": "$.data.order.id",
                "summary": "$.data.note",
                "bogus": "drop-me",
                "link": "$.items[0].url",
            },
            "verify_header": "x-signature",
            "verify_prefix": "sha256=",
            "notes": "简化录入草案",
        }
    )
    mock_chat = MagicMock()
    mock_chat.generate_text = AsyncMock(return_value=model_json)

    with patch(
        "app.services.events.mapping_assist.get_llm_async",
        new_callable=AsyncMock,
    ) as mock_get_llm, patch(
        "app.services.events.mapping_assist.chat_client_from_handle",
        return_value=mock_chat,
    ):
        mock_get_llm.return_value = object()
        draft = await suggest_mapping(
            sample_headers={
                "Authorization": "Bearer abcdefghijklmnopqrstuvwxyz0123456789",
                "x-signature": "sha256=deadbeefdeadbeefdeadbeefdeadbeef",
            },
            sample_body={"data": {"kind": "paid", "order": {"id": "1"}, "note": "ok"}},
            user_hint="订单在 data.order",
        )

    assert draft.mapping["external_id"] == "$.data.order.id"
    assert "link" not in draft.mapping  # illegal path discarded
    assert "bogus" in draft.discarded_fields or "link" in draft.discarded_fields
    assert draft.verify_header == "x-signature"

    # Prompt must not contain full secrets.
    args, _kwargs = mock_chat.generate_text.call_args
    messages = args[0]
    system_text = messages[0].content[0].text
    user_text = messages[1].content[0].text
    assert "简化录入" in system_text or "简化管理员录入" in system_text
    assert "Bearer abcdefghijklmnopqrstuvwxyz0123456789" not in user_text
    assert "deadbeefdeadbeefdeadbeefdeadbeef" not in user_text
    assert "订单在 data.order" in user_text


def test_merge_mapping_keeps_current_when_ai_omits_field():
    merged, _discarded = merge_mapping_with_current(
        {
            "external_id": "$.id",
            "type_template": "oa.approved",
            "summary": "$.title",
        },
        {
            "external_id": "$.old_id",
            "type_template": "oa.old",
            "subject": "$.subject",
            "summary": "$.old_title",
        },
    )
    assert merged["external_id"] == "$.id"
    assert merged["type_template"] == "oa.approved"
    assert merged["summary"] == "$.title"
    assert merged["subject"] == "$.subject"


@pytest.mark.asyncio
async def test_suggest_mapping_includes_source_context_and_overlays_draft():
    model_json = json.dumps(
        {
            "mapping": {
                "external_id": "$.id",
                "type_template": "oa.approved",
                "summary": "$.title",
            },
            "notes": "保留 subject，更新 summary",
        }
    )
    mock_chat = MagicMock()
    mock_chat.generate_text = AsyncMock(return_value=model_json)

    with patch(
        "app.services.events.mapping_assist.get_llm_async",
        new_callable=AsyncMock,
    ) as mock_get_llm, patch(
        "app.services.events.mapping_assist.chat_client_from_handle",
        return_value=mock_chat,
    ):
        mock_get_llm.return_value = object()
        draft = await suggest_mapping(
            sample_body={"id": "1", "title": "差旅", "subject": "报销"},
            source_name="OA 审批",
            source_description="审批通过后通知智能体",
            verify_header="x-signature",
            current_mapping={
                "external_id": "$.legacy",
                "type_template": "oa.pending",
                "subject": "$.subject",
            },
        )

    assert draft.mapping["external_id"] == "$.id"
    assert draft.mapping["subject"] == "$.subject"
    assert draft.mapping["summary"] == "$.title"
    user_text = mock_chat.generate_text.call_args[0][0][1].content[0].text
    assert "OA 审批" in user_text
    assert "审批通过后通知智能体" in user_text
    assert "current_mapping" in user_text
    assert "$.legacy" in user_text
