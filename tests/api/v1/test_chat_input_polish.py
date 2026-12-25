"""输入框「优化表达」接口契约：参数校验、限流、模型白名单与错误映射。"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


pytestmark = pytest.mark.no_infrastructure


def _user(user_id="7"):
    return {"user_id": user_id}


async def _noop_whitelist(**kwargs):
    return None


@pytest.mark.asyncio
async def test_input_polish_returns_suggestion(monkeypatch):
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service

    captured = {}

    async def fake_polish(text, *, variant=0, model_override=None):
        captured.update(text=text, variant=variant, model_override=model_override)
        return {
            "suggestion": "我想了解报销流程：需要准备哪些材料？",
            "changes": ["补了所需材料"],
            "questions": ["是差旅报销还是日常报销？"],
            "variant": variant,
        }

    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)
    monkeypatch.setattr(chat, "_enforce_chat_model_whitelist", _noop_whitelist)

    result = await chat.polish_chat_input(
        chat.InputPolishRequest(text="  那个报销怎么弄  ", model="gpt-x", variant=1),
        user_info=_user(),
        db=SimpleNamespace(),
    )

    assert result.data.suggestion == "我想了解报销流程：需要准备哪些材料？"
    assert result.data.changes == ["补了所需材料"]
    assert result.data.questions == ["是差旅报销还是日常报销？"]
    assert result.data.variant == 1
    assert captured == {"text": "那个报销怎么弄", "variant": 1, "model_override": "gpt-x"}


@pytest.mark.asyncio
async def test_input_polish_rejects_blank_text(monkeypatch):
    from app.api.v1.endpoints import chat

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="   "),
            user_info=_user(),
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_input_polish_rejects_overlong_text():
    from app.api.v1.endpoints import chat
    from app.services.ai.input_polish_service import INPUT_POLISH_MAX_CHARS

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="字" * (INPUT_POLISH_MAX_CHARS + 1)),
            user_info=_user(),
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_input_polish_rate_limited(monkeypatch):
    from app.api.v1.endpoints import chat

    async def fake_rate_limit(key, limit, *args, **kwargs):
        assert key == "chat:input-polish:7"
        assert limit == chat.CHAT_INPUT_POLISH_RATE_LIMIT_PER_MINUTE
        return True

    monkeypatch.setattr(chat, "hit_rate_limit", fake_rate_limit)

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="那个报销怎么弄"),
            user_info=_user(),
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 429


@pytest.mark.asyncio
async def test_input_polish_enforces_model_whitelist(monkeypatch):
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service

    captured = {}

    async def fake_whitelist(**kwargs):
        captured.update(kwargs)

    async def fake_polish(text, *, variant=0, model_override=None):
        return {
            "suggestion": "请说明你要问的问题。",
            "changes": [],
            "questions": [],
            "variant": variant,
        }

    monkeypatch.setattr(chat, "_enforce_chat_model_whitelist", fake_whitelist)
    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)

    await chat.polish_chat_input(
        chat.InputPolishRequest(text=" 那个报销怎么弄 ", model="gpt-x"),
        user_info=_user(),
        db=SimpleNamespace(),
    )

    assert captured["effective_execution_options"] == {"model": "gpt-x"}
    assert captured["chat_user_id"] == "7"


@pytest.mark.asyncio
async def test_input_polish_maps_timeout_to_504(monkeypatch):
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service

    async def fake_polish(text, *, variant=0, model_override=None):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="那个报销怎么弄"),
            user_info=_user(),
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 504


@pytest.mark.asyncio
async def test_input_polish_maps_unusable_model_output_to_502(monkeypatch):
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service

    async def fake_polish(text, *, variant=0, model_override=None):
        raise ValueError("bad output")

    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="那个报销怎么弄"),
            user_info=_user(),
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 502


@pytest.mark.asyncio
async def test_input_polish_hides_unexpected_error_detail(monkeypatch):
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service

    async def fake_polish(text, *, variant=0, model_override=None):
        raise RuntimeError("secret upstream endpoint http://internal.example")

    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="那个报销怎么弄"),
            user_info=_user(),
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 503
    assert "internal.example" not in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_input_polish_requires_identity():
    from app.api.v1.endpoints import chat

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="那个报销怎么弄"),
            user_info={},
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_input_polish_maps_model_credential_error_to_503_not_bad_output(monkeypatch):
    """ModelCredentialError 继承自 ValueError：不能被「模型输出不可用」的 502 吞掉。"""
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service
    from app.utils.model_credentials import ModelCredentialError

    async def fake_polish(text, *, variant=0, model_override=None):
        raise ModelCredentialError("凭据引用不可用")

    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="那个报销怎么弄"),
            user_info=_user(),
            db=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 503
    assert "模型凭据" in exc_info.value.detail
