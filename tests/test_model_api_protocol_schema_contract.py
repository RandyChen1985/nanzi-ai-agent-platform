from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas.ai_model import (
    AIModelCreate,
    AIModelResponse,
    AIModelTestRequest,
    AIModelUpdate,
)


pytestmark = pytest.mark.no_infrastructure


def model_payload(**overrides):
    payload = {
        "name": "GPT-5 主力模型",
        "model_id": "gpt-5",
        "provider": "openai",
        "type": "llm",
    }
    payload.update(overrides)
    return payload


def test_model_create_defaults_to_chat_completions():
    model = AIModelCreate(**model_payload())

    assert model.api_protocol == "chat_completions"


def test_model_create_accepts_responses_and_rejects_unknown_protocol():
    model = AIModelCreate(**model_payload(api_protocol="responses"))
    assert model.api_protocol == "responses"

    with pytest.raises(ValidationError):
        AIModelCreate(**model_payload(api_protocol="responses_api"))


def test_model_update_protocol_is_optional():
    update = AIModelUpdate()

    assert update.api_protocol is None
    assert AIModelUpdate(api_protocol="responses").api_protocol == "responses"


def test_model_test_request_carries_selected_protocol():
    default_request = AIModelTestRequest(
        provider="openai",
        type="llm",
        model_id="gpt-5",
    )
    assert default_request.api_protocol == "chat_completions"

    responses_request = AIModelTestRequest(
        provider="openai",
        type="llm",
        model_id="gpt-5",
        api_protocol="responses",
    )
    assert responses_request.api_protocol == "responses"


def test_model_response_legacy_row_without_protocol_defaults_to_chat_completions():
    now = datetime.now(timezone.utc)
    response = AIModelResponse.from_orm_custom(
        SimpleNamespace(
            id="legacy-model-id",
            name="Legacy model",
            model_id="legacy-model",
            provider="openai",
            type="llm",
            api_base_url=None,
            context_size=None,
            max_output_tokens=None,
            thinking_enable=False,
            thinking_only=False,
            allow_disable_thinking=True,
            reasoning_effort=None,
            supported_reasoning_efforts=None,
            is_active=True,
            created_at=now,
            updated_at=now,
            api_key=None,
        )
    )

    assert response.api_protocol == "chat_completions"


def test_both_database_migrations_add_protocol_with_chat_default():
    root = Path(__file__).resolve().parents[1]
    mysql = (root / "db-prod/V242-add-model-api-protocol.sql").read_text(
        encoding="utf-8"
    )
    postgres = (root / "db-prod-pg/V140-add-model-api-protocol.sql").read_text(
        encoding="utf-8"
    )

    for migration in (mysql, postgres):
        assert "api_protocol" in migration
        assert "chat_completions" in migration
        assert "DEFAULT 'chat_completions'" in migration
    assert "ADD COLUMN `api_protocol`" in mysql
    assert 'ADD COLUMN IF NOT EXISTS "api_protocol"' in postgres
