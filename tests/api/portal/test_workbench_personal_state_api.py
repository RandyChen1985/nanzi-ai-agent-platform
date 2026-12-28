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
    monkeypatch.setattr(
        workbench, "_ensure_personal_widget_writable", AsyncMock(return_value="notes")
    )

    resp = await workbench.get_workbench_personal_state(
        widget_id="widget-a", user_info={"user_id": "7"}, db=object()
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
    monkeypatch.setattr(
        workbench, "_ensure_personal_widget_writable", AsyncMock(return_value="notes")
    )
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
    monkeypatch.setattr(
        workbench, "_ensure_personal_widget_writable", AsyncMock(return_value="notes")
    )
    with pytest.raises(HTTPException) as exc_info:
        await workbench.get_workbench_personal_state(
            widget_id="widget-a", user_info={"user_id": "7"}, db=object()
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
    guard = AsyncMock(return_value="focus_countdown")
    monkeypatch.setattr(workbench, "_ensure_personal_widget_writable", guard)
    fake_action = AsyncMock(return_value=service_state)
    monkeypatch.setattr(workbench, "apply_personal_action", fake_action)

    response = client.get(f"{path}?widget_id=widget-from-query")

    assert response.status_code == 200
    assert guard.await_args.kwargs["widget_id"] == "widget-from-query"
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
                    {"id": "focus-a", "type": "focus_countdown"},
                    {"id": "other", "type": "kpi"},
                ]
            }
        ],
    }
    get_layout = AsyncMock(return_value=layout)
    monkeypatch.setattr(WorkbenchLayoutService, "get_layout", get_layout)
    db = object()

    assert (
        await workbench._ensure_personal_widget_writable(
            db, user_id=7, widget_id="notes-a"
        )
        == "notes"
    )
    assert get_layout.await_args.kwargs == {
        "user_id": 7,
        "include_state_version": True,
    }
    assert (
        await workbench._ensure_personal_widget_writable(
            db, user_id=7, widget_id="focus-a"
        )
        == "focus_countdown"
    )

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


@pytest.mark.asyncio
async def test_personal_state_get_validates_widget_id_format_and_layout_membership(monkeypatch):
    from app.api.portal.endpoints import workbench
    from app.services.workbench_layout_service import WorkbenchLayoutService

    layout = {
        "storage_ready": True,
        "views": [{"widgets": [{"id": "w-notes-1", "type": "notes"}]}],
    }
    get_layout = AsyncMock(return_value=layout)
    monkeypatch.setattr(WorkbenchLayoutService, "get_layout", get_layout)
    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=FakeRedis()))

    # 非法字符先返回 400，且不触发 DB 布局查询
    with pytest.raises(HTTPException) as bad_exc:
        await workbench.get_workbench_personal_state(
            widget_id="bad:widget", user_info={"user_id": "7"}, db=object()
        )
    assert bad_exc.value.status_code == 400
    assert get_layout.await_count == 0

    # 不在当前用户布局中的合法 widget_id 返回 404
    with pytest.raises(HTTPException) as missing_exc:
        await workbench.get_workbench_personal_state(
            widget_id="w-not-in-layout", user_info={"user_id": "7"}, db=object()
        )
    assert missing_exc.value.status_code == 404


@pytest.mark.asyncio
async def test_personal_state_actions_enforce_widget_type_and_map_conflict_to_409(monkeypatch):
    from app.api.portal.endpoints import workbench
    from app.services.workbench_personal_state_service import (
        WorkbenchPersonalStateConflictError,
    )

    monkeypatch.setattr(workbench, "get_redis", AsyncMock(return_value=FakeRedis()))

    # notes 组件不能执行专注/里程碑动作
    monkeypatch.setattr(
        workbench, "_ensure_personal_widget_writable", AsyncMock(return_value="notes")
    )
    for bad_kind, extra in (
        ("focus_start", {}),
        ("add_milestone", {"title": "节点", "target_date": "2027-01-01"}),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await workbench.apply_workbench_personal_state_action(
                payload=workbench.WorkbenchPersonalStateAction(
                    kind=bad_kind, widget_id="w-notes-1", **extra
                ),
                user_info={"user_id": "7"},
                db=object(),
            )
        assert exc_info.value.status_code == 400

    # focus_countdown 组件不能执行 todo 动作
    monkeypatch.setattr(
        workbench,
        "_ensure_personal_widget_writable",
        AsyncMock(return_value="focus_countdown"),
    )
    with pytest.raises(HTTPException) as exc_info:
        await workbench.apply_workbench_personal_state_action(
            payload=workbench.WorkbenchPersonalStateAction(
                kind="add_todo", widget_id="w-focus-1", text="不应允许"
            ),
            user_info={"user_id": "7"},
            db=object(),
        )
    assert exc_info.value.status_code == 400

    # WatchError 重试耗尽 -> 409 Conflict
    monkeypatch.setattr(
        workbench,
        "apply_personal_action",
        AsyncMock(side_effect=WorkbenchPersonalStateConflictError("专注计时正被并发更新")),
    )
    with pytest.raises(HTTPException) as conflict_exc:
        await workbench.apply_workbench_personal_state_action(
            payload=workbench.WorkbenchPersonalStateAction(
                kind="focus_start", widget_id="w-focus-1"
            ),
            user_info={"user_id": "7"},
            db=object(),
        )
    assert conflict_exc.value.status_code == 409


@pytest.mark.asyncio
async def test_layout_save_endpoint_rejects_invalid_personal_widget_id_before_persist():
    from app.api.portal.endpoints import workbench

    payload = workbench.WorkbenchLayoutSavePayload(
        active_view_id="default",
        views=[
            {
                "id": "default",
                "name": "首页",
                "widgets": [{"id": "bad:notes", "type": "notes", "span": 4}],
            }
        ],
    )
    with pytest.raises(HTTPException) as exc_info:
        await workbench.save_workbench_layout(
            payload=payload, user_info={"user_id": "7"}, db=AsyncMock()
        )
    assert exc_info.value.status_code == 400
    assert "个人卡片组件 ID 格式无效" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_personal_state_widget_type_cache_avoids_per_card_layout_db_read(monkeypatch):
    from app.api.portal.endpoints import workbench
    from app.services.workbench_layout_service import WorkbenchLayoutService
    from app.services.workbench_personal_state_service import (
        cache_personal_widget_layout_types,
        get_cached_personal_widget_layout_types,
    )

    redis = FakeRedis()
    await cache_personal_widget_layout_types(
        redis,
        7,
        {"w-notes": "notes", "w-focus": "focus_countdown"},
        version=(10, 1),
    )
    get_layout = AsyncMock(side_effect=AssertionError("缓存命中时不应读整份布局"))
    monkeypatch.setattr(WorkbenchLayoutService, "get_layout", get_layout)

    widget_type = await workbench._ensure_personal_widget_writable(
        object(), user_id=7, widget_id="w-focus", redis=redis
    )
    assert widget_type == "focus_countdown"
    assert get_layout.await_count == 0

    # 缓存里缺少新 widget 时必须回源 DB 确认，并回填最新映射（处理其他 worker
    # 尚未感知新布局的短暂不一致）。
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(
            return_value={
                "storage_ready": True,
                "_layout_state_version": (10, 2),
                "views": [
                    {
                        "widgets": [
                            {"id": "w-focus", "type": "focus_countdown"},
                            {"id": "w-new-notes", "type": "notes"},
                        ]
                    }
                ],
            }
        ),
    )
    widget_type = await workbench._ensure_personal_widget_writable(
        object(), user_id=7, widget_id="w-new-notes", redis=redis
    )
    assert widget_type == "notes"
    assert await get_cached_personal_widget_layout_types(redis, 7) == {
        "w-focus": "focus_countdown",
        "w-new-notes": "notes",
    }


@pytest.mark.asyncio
async def test_stale_db_snapshot_cannot_reauthorize_removed_widget(monkeypatch):
    from app.api.portal.endpoints import workbench
    from app.services.workbench_layout_service import WorkbenchLayoutService
    from app.services.workbench_personal_state_service import (
        cache_personal_widget_layout_types,
        get_cached_personal_widget_layout_types,
    )

    redis = FakeRedis()
    # 较新的保存已移除 w-old，并把版本推进到 (10, 2)。
    await cache_personal_widget_layout_types(
        redis,
        7,
        {"w-focus": "focus_countdown"},
        version=(10, 2),
    )
    # 同时一个更早的读取拿着旧版本 DB 快照回填；它晚于较新保存到达。
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(
            return_value={
                "storage_ready": True,
                "_layout_state_version": (10, 1),
                "views": [
                    {
                        "widgets": [
                            {"id": "w-focus", "type": "focus_countdown"},
                            {"id": "w-old", "type": "notes"},
                        ]
                    }
                ],
            }
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        await workbench._ensure_personal_widget_writable(
            object(), user_id=7, widget_id="w-old", redis=redis
        )
    assert exc_info.value.status_code == 404
    assert await get_cached_personal_widget_layout_types(redis, 7) == {
        "w-focus": "focus_countdown"
    }
