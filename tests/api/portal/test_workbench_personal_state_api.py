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
    monkeypatch.setattr(workbench, "_ensure_personal_widget_writable", AsyncMock())

    resp = await workbench.get_workbench_personal_state(
        widget_id="widget-a", user_info={"user_id": "7"}
    )
    assert resp.data["todos"] == []
    assert resp.data["milestones"] == []
    assert resp.data["focus"]["remaining_seconds"] == 1500
    assert isinstance(resp.data["server_now_ms"], int)

    resp = await workbench.apply_workbench_personal_state_action(
        payload=workbench.WorkbenchPersonalStateAction(
            kind="add_todo", widget_id="widget-a", id="todo-1", text="加个待办"
        ),
        user_info={"user_id": "7"},
        db=object(),
    )
    assert resp.data["todos"][0]["text"] == "加个待办"


@pytest.mark.asyncio
async def test_personal_state_endpoint_maps_validation_error_to_400(monkeypatch):
    from app.api.portal.endpoints import workbench

    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=FakeRedis()))
    monkeypatch.setattr(workbench, "_ensure_personal_widget_writable", AsyncMock())
    with pytest.raises(HTTPException) as exc_info:
        await workbench.apply_workbench_personal_state_action(
            payload=workbench.WorkbenchPersonalStateAction(
                kind="add_todo", widget_id="widget-a", id="todo-1", text="   "
            ),
            user_info={"user_id": "7"},
            db=object(),
        )
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_personal_state_endpoint_returns_503_when_redis_unavailable(monkeypatch):
    from app.api.portal.endpoints import workbench

    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as exc_info:
        await workbench.get_workbench_personal_state(
            widget_id="widget-a", user_info={"user_id": "7"}
        )
    assert exc_info.value.status_code == 503


def test_personal_state_routes_require_widget_id_and_pass_it_through(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.portal.endpoints import workbench
    from app.core.dependencies import require_api_key
    from app.core.orm import get_db_session

    app = FastAPI()
    app.dependency_overrides[require_api_key] = lambda: {"user_id": "7"}
    app.dependency_overrides[get_db_session] = lambda: object()
    app.include_router(workbench.router, prefix="/api/portal/workbench")
    client = TestClient(app)
    path = "/api/portal/workbench/personal-state"

    assert client.get(path).status_code in (400, 422)
    assert client.get(f"{path}?widget_id=").status_code in (400, 422)
    assert (
        client.post(
            f"{path}/actions",
            json={"kind": "focus_start"},
        ).status_code
        in (400, 422)
    )

    service_state = {"todos": [], "milestones": [], "focus": {}, "server_now_ms": 1}
    fake_get = AsyncMock(return_value=service_state)
    monkeypatch.setattr(workbench, "get_personal_state", fake_get)
    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=FakeRedis()))
    guard = AsyncMock()
    monkeypatch.setattr(workbench, "_ensure_personal_widget_writable", guard)
    fake_action = AsyncMock(return_value=service_state)
    monkeypatch.setattr(workbench, "apply_personal_action", fake_action)

    response = client.get(f"{path}?widget_id=widget-from-query")

    assert response.status_code == 200
    assert fake_get.await_args.kwargs["widget_id"] == "widget-from-query"

    response = client.post(
        f"{path}/actions",
        json={"kind": "focus_start", "widget_id": "widget-from-body"},
    )

    assert response.status_code == 200
    assert guard.await_args.kwargs["widget_id"] == "widget-from-body"
    assert fake_action.await_args.kwargs["action"].widget_id == "widget-from-body"


@pytest.mark.asyncio
async def test_personal_action_requires_widget_in_the_current_users_layout(monkeypatch):
    from app.api.portal.endpoints import workbench
    from app.services.workbench_layout_service import WorkbenchLayoutService

    layout = {
        "storage_ready": True,
        "views": [
            {
                "widgets": [
                    {"id": "notes-a", "type": "notes"},
                    {"id": "other", "type": "kpi"},
                ]
            }
        ],
    }
    get_layout = AsyncMock(return_value=layout)
    monkeypatch.setattr(WorkbenchLayoutService, "get_layout", get_layout)
    db = object()

    await workbench._ensure_personal_widget_writable(
        db, user_id=7, widget_id="notes-a"
    )
    assert get_layout.await_args.kwargs == {"user_id": 7}

    for forbidden_widget_id in ("missing", "other"):
        with pytest.raises(HTTPException) as exc_info:
            await workbench._ensure_personal_widget_writable(
                db, user_id=7, widget_id=forbidden_widget_id
            )
        assert exc_info.value.status_code == 404

    get_layout.return_value = {"storage_ready": False, "views": []}
    with pytest.raises(HTTPException) as exc_info:
        await workbench._ensure_personal_widget_writable(
            db, user_id=7, widget_id="notes-a"
        )
    assert exc_info.value.status_code == 503
