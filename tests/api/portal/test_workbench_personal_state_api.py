from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from tests.api.portal.test_workbench_personal_state_service import FakeRedis

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_personal_state_endpoint_get_and_action_roundtrip(monkeypatch):
    from app.api.portal.endpoints import workbench

    redis = FakeRedis()
    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=redis))

    resp = await workbench.get_workbench_personal_state(user_info={"user_id": "7"})
    assert resp.data["todos"] == []
    assert resp.data["milestones"] == []
    assert resp.data["focus"]["remaining_seconds"] == 1500
    assert isinstance(resp.data["server_now_ms"], int)

    resp = await workbench.apply_workbench_personal_state_action(
        payload=workbench.WorkbenchPersonalStateAction(
            kind="add_todo", id="todo-1", text="加个待办"
        ),
        user_info={"user_id": "7"},
    )
    assert resp.data["todos"][0]["text"] == "加个待办"


@pytest.mark.asyncio
async def test_personal_state_endpoint_maps_validation_error_to_400(monkeypatch):
    from app.api.portal.endpoints import workbench

    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=FakeRedis()))
    with pytest.raises(HTTPException) as exc_info:
        await workbench.apply_workbench_personal_state_action(
            payload=workbench.WorkbenchPersonalStateAction(
                kind="add_todo", id="todo-1", text="   "
            ),
            user_info={"user_id": "7"},
        )
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_personal_state_endpoint_returns_503_when_redis_unavailable(monkeypatch):
    from app.api.portal.endpoints import workbench

    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as exc_info:
        await workbench.get_workbench_personal_state(user_info={"user_id": "7"})
    assert exc_info.value.status_code == 503
