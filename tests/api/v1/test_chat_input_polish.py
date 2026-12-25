"""输入框「优化表达」接口契约：参数校验、限流、模型白名单与错误映射。"""

import asyncio

import pytest
from fastapi import HTTPException


pytestmark = pytest.mark.no_infrastructure


def _user(user_id="7"):
    return {"user_id": user_id}


async def _noop_whitelist(**kwargs):
    return None


class _FakeDb:
    """最小 DB 会话替身：记录 commit，用于断言慢模型调用前连接已归还。"""

    def __init__(self):
        self.events: list[str] = []

    async def commit(self):
        self.events.append("commit")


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
        db=_FakeDb(),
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
            db=_FakeDb(),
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
            db=_FakeDb(),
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
            db=_FakeDb(),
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
        db=_FakeDb(),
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
            db=_FakeDb(),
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
            db=_FakeDb(),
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
            db=_FakeDb(),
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
            db=_FakeDb(),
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
            db=_FakeDb(),
        )

    assert exc_info.value.status_code == 503
    assert "模型凭据" in exc_info.value.detail


@pytest.mark.asyncio
async def test_input_polish_releases_db_connection_before_slow_model_call(monkeypatch):
    """白名单校验后必须先结束事务、归还连接，不能把 DB 连接拖进最长 25 秒的模型调用。"""
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service

    db = _FakeDb()
    seen = {}

    async def fake_whitelist(**kwargs):
        seen["whitelist_db"] = kwargs["db"]

    async def fake_polish(text, *, variant=0, model_override=None):
        seen["events_at_model_call"] = list(db.events)
        return {
            "suggestion": "请说明你要办理哪种报销。",
            "changes": [],
            "questions": [],
            "variant": variant,
        }

    monkeypatch.setattr(chat, "_enforce_chat_model_whitelist", fake_whitelist)
    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)

    await chat.polish_chat_input(
        chat.InputPolishRequest(text="那个报销怎么弄", model="gpt-x"),
        user_info=_user(),
        db=db,
    )

    assert seen["whitelist_db"] is db
    assert seen["events_at_model_call"] == ["commit"]
    assert db.events == ["commit"]


def test_input_polish_db_dependency_shares_function_scope_with_auth():
    """必须与 require_api_key 的 db 同 scope，FastAPI 才会复用同一个 session。

    scope 不同会开出两个独立 session：这里 commit 的只是自己那份，鉴权依赖的
    那个仍会在 25 秒模型调用期间占着连接。
    """
    import inspect

    from app.api.v1.endpoints import chat
    from app.core.dependencies import require_api_key

    endpoint_db = inspect.signature(chat.polish_chat_input).parameters["db"].default
    auth_db = inspect.signature(require_api_key).parameters["db"].default
    assert getattr(endpoint_db, "scope", None) == "function"
    assert getattr(auth_db, "scope", None) == "function"


@pytest.mark.asyncio
async def test_input_polish_passes_context_and_returns_summary(monkeypatch):
    """前端传入轻量上下文时，接口透传 use_context/context 并回传 context_used/context_summary。"""
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service

    captured = {}

    async def fake_polish(text, *, variant=0, model_override=None, use_context=True, context=None):
        captured.update(
            text=text,
            variant=variant,
            model_override=model_override,
            use_context=use_context,
            context=context,
        )
        return {
            "suggestion": "基于上轮 2026 Q3 华东销售数据，按部门统计销售额与环比。",
            "changes": ["结合上轮对话补全口径"],
            "questions": [],
            "variant": variant,
            "context_used": True,
            "context_summary": ["近 1 轮对话", "数据集：华东销售看板"],
        }

    monkeypatch.setattr(input_polish_service, "polish_input_text", fake_polish)
    monkeypatch.setattr(chat, "_enforce_chat_model_whitelist", _noop_whitelist)

    result = await chat.polish_chat_input(
        chat.InputPolishRequest(
            text="按部门看看",
            use_context=True,
            context=chat.InputPolishContext(
                recent_messages=[
                    chat.InputPolishContextMessage(role="user", content="查2026 Q3华东销售额")
                ],
                datasets=["华东销售看板"],
            ),
        ),
        user_info=_user(),
        db=_FakeDb(),
    )

    assert captured["use_context"] is True
    assert captured["context"]["datasets"] == ["华东销售看板"]
    assert result.data.context_used is True
    assert result.data.context_summary == ["近 1 轮对话", "数据集：华东销售看板"]


@pytest.mark.asyncio
async def test_input_polish_checks_monthly_quota_before_calling_model(monkeypatch):
    from app.api.v1.endpoints import chat
    from app.services.ai import input_polish_service
    from app.services import quota_service

    captured = {}

    class _QuotaExceeded:
        def __init__(self, db):
            self.db = db

        async def check_before_call(self, user_info):
            captured["quota_user"] = user_info
            return "本月 Token 额度已用尽"

    async def _fake_polish(*args, **kwargs):
        raise AssertionError("额度用尽时不应调用优化模型")

    monkeypatch.setattr(quota_service, "QuotaService", _QuotaExceeded)
    monkeypatch.setattr(chat, "_enforce_chat_model_whitelist", _noop_whitelist)
    monkeypatch.setattr(input_polish_service, "polish_input_text", _fake_polish)

    with pytest.raises(HTTPException) as exc_info:
        await chat.polish_chat_input(
            chat.InputPolishRequest(text="那个报销怎么弄"),
            user_info={"user_id": "7", "user_name": "alice"},
            db=_FakeDb(),
        )

    assert exc_info.value.status_code == 429
    assert "额度已用尽" in str(exc_info.value.detail)
    assert captured["quota_user"]["user_name"] == "alice"


@pytest.mark.asyncio
async def test_input_polish_forwards_agent_scope_to_model_whitelist(monkeypatch):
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
        chat.InputPolishRequest(
            text="那个报销怎么弄",
            model="agent-default-model",
            agent_id="agent-1",
            version_id="version-1",
        ),
        user_info=_user(),
        db=_FakeDb(),
    )

    assert captured["agent_id"] == "agent-1"
    assert captured["version_id"] == "version-1"
