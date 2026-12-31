"""接口：生成中切换审批模式（只允许放宽）。"""

from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.main import app
from app.services.ai.runtime.agentscope.runtime_approval_mode import (
    runtime_approval_modes,
)


pytestmark = pytest.mark.no_infrastructure

URL = "/api/v1/chat/conversations/conv-1/approval-mode"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    async def _no_redis():
        return None

    async def _override_db():
        yield None

    monkeypatch.setattr("app.core.redis.get_redis", _no_redis)
    runtime_approval_modes.clear_all()
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[require_api_key] = lambda: {
        "user_id": 7,
        "user_name": "tester",
        "role": "user",
    }
    yield
    app.dependency_overrides.clear()
    runtime_approval_modes.clear_all()


async def _post(payload, *, owned: bool = True):
    with patch(
        "app.api.v1.endpoints.chat._conversation_belongs_to_user",
        new=AsyncMock(return_value=owned),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.post(URL, json=payload)


@pytest.mark.asyncio
async def test_rejects_invalid_target_mode():
    res = await _post({"approval_mode": "bogus", "from_approval_mode": "ask"})

    assert res.status_code == 400
    assert await runtime_approval_modes.get("7", "conv-1") is None


@pytest.mark.asyncio
async def test_rejects_tightening_switch():
    res = await _post({"approval_mode": "ask", "from_approval_mode": "allow"})

    assert res.status_code == 400
    assert "更宽松" in res.json()["detail"]
    assert await runtime_approval_modes.get("7", "conv-1") is None


@pytest.mark.asyncio
async def test_rejects_same_mode_switch():
    res = await _post({"approval_mode": "allow", "from_approval_mode": "allow"})

    assert res.status_code == 400
    assert await runtime_approval_modes.get("7", "conv-1") is None


@pytest.mark.asyncio
async def test_rejects_when_current_mode_is_unknown():
    res = await _post({"approval_mode": "allow"})

    assert res.status_code == 400
    assert "当前审批模式" in res.json()["detail"]
    assert await runtime_approval_modes.get("7", "conv-1") is None


@pytest.mark.asyncio
async def test_widening_switch_writes_runtime_override():
    res = await _post({"approval_mode": "allow", "from_approval_mode": "ask"})

    assert res.status_code == 200
    data = res.json()["data"]
    assert data["approval_mode"] == "allow"
    assert data["conversation_id"] == "conv-1"
    assert await runtime_approval_modes.get("7", "conv-1") == "allow"


@pytest.mark.asyncio
async def test_widening_to_unattended_is_allowed():
    res = await _post({"approval_mode": "unattended", "from_approval_mode": "ask"})

    assert res.status_code == 200
    assert await runtime_approval_modes.get("7", "conv-1") == "unattended"


@pytest.mark.asyncio
async def test_uses_stored_override_when_from_mode_is_missing():
    await runtime_approval_modes.set("7", "conv-1", "allow")

    res = await _post({"approval_mode": "unattended"})

    assert res.status_code == 200
    assert await runtime_approval_modes.get("7", "conv-1") == "unattended"
    # 收严仍被拒绝：存储里的既有覆盖也不允许放宽比它更严格的值
    res = await _post({"approval_mode": "allow"})
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_rejects_foreign_conversation():
    res = await _post(
        {"approval_mode": "allow", "from_approval_mode": "ask"}, owned=False
    )

    assert res.status_code == 404
    assert await runtime_approval_modes.get("7", "conv-1") is None


@pytest.mark.asyncio
async def test_clear_conversation_runtime_state_clears_runtime_override():
    from app.api.v1.endpoints.chat import _clear_conversation_runtime_state

    await runtime_approval_modes.set("7", "conv-1", "allow")

    with patch(
        "app.services.ai.runtime.agentscope.state_store.agent_state_store.delete",
        new_callable=AsyncMock,
    ):
        await _clear_conversation_runtime_state("7", "conv-1")

    assert await runtime_approval_modes.get("7", "conv-1") is None


@pytest.mark.asyncio
async def test_retry_with_target_already_stored_is_idempotent():
    """网络重试：存储里已经是目标模式且没有更严的已知基准，返回成功而不是 400。"""
    await runtime_approval_modes.set("7", "conv-1", "allow")

    res = await _post({"approval_mode": "allow", "from_approval_mode": "ask"})

    assert res.status_code == 200
    assert res.json()["data"]["approval_mode"] == "allow"
    assert await runtime_approval_modes.get("7", "conv-1") == "allow"


@pytest.mark.asyncio
async def test_stale_client_cannot_tighten_existing_override():
    """别的标签页已把模式放宽到 unattended，旧页面仍以为当前是 ask：不能再“放宽”到 allow。"""
    await runtime_approval_modes.set("7", "conv-1", "unattended")

    res = await _post({"approval_mode": "allow", "from_approval_mode": "ask"})

    assert res.status_code == 400
    assert await runtime_approval_modes.get("7", "conv-1") == "unattended"


@pytest.mark.asyncio
async def test_rejects_tightening_against_turn_base_even_when_client_is_stale():
    """本轮真实固化值是 unattended（刷新后前端只记得 ask），切 allow 属于收严。"""
    await runtime_approval_modes.begin_turn("7", "conv-1", "unattended")

    res = await _post({"approval_mode": "allow", "from_approval_mode": "ask"})

    assert res.status_code == 400
    assert await runtime_approval_modes.get("7", "conv-1") is None


@pytest.mark.asyncio
async def test_returns_effective_mode_when_storage_is_already_wider():
    """并发下存储已是更高档时，返回真正生效的模式，前端据此展示与自动确认。"""
    await runtime_approval_modes.begin_turn("7", "conv-1", "ask")
    await runtime_approval_modes.set_if_widening(
        "7", "conv-1", "unattended", from_mode="ask"
    )

    res = await _post({"approval_mode": "unattended", "from_approval_mode": "ask"})

    assert res.status_code == 200
    body = res.json()["data"]
    assert body["approval_mode"] == "unattended"
    assert body["applied"] is False
