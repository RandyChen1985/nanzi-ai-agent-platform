"""工作台视图分享 API 契约：路由、请求校验、事务提交与错误映射。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.portal.endpoints import workbench
from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.services import workbench_view_share_service as svc

pytestmark = pytest.mark.no_infrastructure

PREFIX = "/api/portal/workbench"
ROOT = Path(__file__).resolve().parents[3]


class FakeDb:
    def __init__(self):
        self.commit = AsyncMock()
        self.sync_session = SimpleNamespace(info={})


def _client(db: FakeDb | None = None) -> TestClient:
    app = FastAPI()
    app.dependency_overrides[require_api_key] = lambda: {
        "user_id": "7",
        "user_name": "zhouyan",
        "real_name": "周予安",
    }
    app.dependency_overrides[get_db_session] = lambda: db or FakeDb()
    app.include_router(workbench.router, prefix=PREFIX)
    return TestClient(app)


def _routes() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for route in workbench.router.routes:
        for method in getattr(route, "methods", set()) or set():
            found.add((method.upper(), route.path))
    return found


def test_view_share_routes_are_registered():
    routes = _routes()
    for method, path in (
        ("GET", "/view-shares/targets"),
        ("POST", "/view-shares/preview"),
        ("POST", "/view-shares"),
        ("GET", "/view-shares/received"),
        ("POST", "/view-shares/received/{share_id}/accept"),
        ("GET", "/view-shares/sent"),
        ("GET", "/view-shares/summary"),
    ):
        assert (method, path) in routes, f"缺少路由 {method} {path}"


def test_target_search_passes_query_to_service(monkeypatch):
    search = AsyncMock(return_value={"target_type": "user", "items": []})
    monkeypatch.setattr(workbench, "search_workbench_view_share_targets", search)
    response = _client().get(
        f"{PREFIX}/view-shares/targets",
        params={"target_type": "user", "keyword": "林", "limit": 10},
    )
    assert response.status_code == 200
    assert response.json()["data"]["target_type"] == "user"
    assert search.await_count == 1
    kwargs = search.await_args.kwargs
    assert kwargs["user_id"] == 7
    assert kwargs["target_type"] == "user"
    assert kwargs["keyword"] == "林"
    assert kwargs["limit"] == 10


def test_preview_accepts_three_target_scopes(monkeypatch):
    preview = AsyncMock(
        return_value={"recipient_count": 4, "max_recipients": 200, "allowed": True}
    )
    monkeypatch.setattr(workbench, "preview_workbench_view_share_targets", preview)
    response = _client().post(
        f"{PREFIX}/view-shares/preview",
        json={
            "user_ids": [2],
            "department_ids": [1],
            "role_ids": [3, 4],
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["recipient_count"] == 4
    assert preview.await_args.kwargs == {
        "user_id": 7,
        "user_ids": [2],
        "department_ids": [1],
        "role_ids": [3, 4],
    }


def test_create_share_validates_commits_and_returns_batch(monkeypatch):
    db = FakeDb()
    create = AsyncMock(
        return_value={
            "id": "share-1",
            "view_id": "view-1",
            "view_name": "客户续约作战板",
            "recipient_count": 4,
            "targets": [],
            "created_at": "2026-12-31T10:00:00",
        }
    )
    monkeypatch.setattr(workbench, "create_workbench_view_share", create)
    response = _client(db).post(
        f"{PREFIX}/view-shares",
        json={
            "view_id": "view-1",
            "user_ids": [2],
            "department_ids": [1],
            "role_ids": [3],
            "message": "一起跟进续约",
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["recipient_count"] == 4
    assert create.await_args.kwargs["user"]["user_id"] == "7"
    assert create.await_args.kwargs["view_id"] == "view-1"
    assert db.commit.await_count == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"user_ids": [2]},
        {"view_id": "v1", "message": "x" * 121},
        {"view_id": "v1", "message": "ok", "role_ids": "not-a-list"},
    ],
)
def test_create_share_rejects_invalid_payload_with_422(payload):
    response = _client().post(f"{PREFIX}/view-shares", json=payload)
    assert response.status_code == 422


def test_accept_share_commits_and_runs_deferred_personal_actions(monkeypatch):
    db = FakeDb()
    accept = AsyncMock(
        return_value={
            "share_id": "share-row-1",
            "saved_view_id": "shared-1",
            "saved_view_name": "客户续约作战板",
            "layout": {"views": [], "revision": 3},
        }
    )
    monkeypatch.setattr(workbench, "accept_workbench_view_share", accept)
    deferred = lambda: None
    monkeypatch.setattr(workbench, "pop_deferred_personal_actions", lambda _db: [deferred])
    run_deferred = AsyncMock()
    monkeypatch.setattr(workbench, "run_deferred_personal_actions_now", run_deferred)

    response = _client(db).post(
        f"{PREFIX}/view-shares/received/share-row-1/accept",
        json={"name": "客户续约作战板"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["saved_view_id"] == "shared-1"
    assert accept.await_args.kwargs["share_id"] == "share-row-1"
    assert accept.await_args.kwargs["name"] == "客户续约作战板"
    assert db.commit.await_count == 1
    run_deferred.assert_awaited_once_with([deferred])


@pytest.mark.parametrize(
    "error,status_code",
    [
        (svc.WorkbenchViewShareValidationError("bad"), 400),
        (svc.WorkbenchViewShareNotFoundError("gone"), 404),
        (svc.WorkbenchViewSharePermissionError("denied"), 403),
        (svc.WorkbenchViewShareConflictError("conflict"), 409),
        (svc.WorkbenchViewShareStorageUnavailableError("migration"), 503),
    ],
)
def test_share_domain_errors_map_to_http(monkeypatch, error, status_code):
    monkeypatch.setattr(
        workbench, "create_workbench_view_share", AsyncMock(side_effect=error)
    )
    response = _client().post(
        f"{PREFIX}/view-shares",
        json={"view_id": "view-1", "user_ids": [2]},
    )
    assert response.status_code == status_code


def test_missing_share_tables_map_to_503(monkeypatch):
    error = OperationalError(
        "SELECT ...",
        {},
        Exception("Table 'portal_workbench_view_shares' doesn't exist"),
    )
    monkeypatch.setattr(
        workbench, "list_workbench_view_share_received", AsyncMock(side_effect=error)
    )
    response = _client().get(f"{PREFIX}/view-shares/received")
    assert response.status_code == 503
    assert "迁移" in response.json()["detail"]


@pytest.mark.parametrize(
    "message",
    [
        "Unknown column 'responded_at' in 'field list'",
        'column portal_workbench_view_share_recipients.responded_at does not exist',
    ],
)
def test_missing_share_columns_map_to_schema_mismatch_503(monkeypatch, message):
    error = OperationalError("SELECT ...", {}, Exception(message))
    monkeypatch.setattr(
        workbench, "list_workbench_view_share_received", AsyncMock(side_effect=error)
    )
    response = _client().get(f"{PREFIX}/view-shares/received")
    assert response.status_code == 503
    assert "结构" in response.json()["detail"]
    assert "迁移" in response.json()["detail"]


def test_received_and_sent_endpoints_forward_filters(monkeypatch):
    received = AsyncMock(return_value={"items": [], "pending_count": 0})
    sent = AsyncMock(return_value={"items": [], "total": 0})
    monkeypatch.setattr(workbench, "list_workbench_view_share_received", received)
    monkeypatch.setattr(workbench, "list_workbench_view_share_sent", sent)
    client = _client()
    assert client.get(f"{PREFIX}/view-shares/received", params={"status": "PENDING"}).status_code == 200
    assert received.await_args.kwargs["status"] == "PENDING"
    assert client.get(f"{PREFIX}/view-shares/sent", params={"limit": 20, "offset": 3}).status_code == 200
    assert sent.await_args.kwargs["limit"] == 20
    assert sent.await_args.kwargs["offset"] == 3


def test_summary_endpoint_returns_counts(monkeypatch):
    summary = AsyncMock(return_value={"received_pending": 2, "sent_total": 5})
    monkeypatch.setattr(workbench, "get_workbench_view_share_summary", summary)
    response = _client().get(f"{PREFIX}/view-shares/summary")
    assert response.status_code == 200
    assert response.json()["data"] == {"received_pending": 2, "sent_total": 5}


def test_delete_user_cleans_workbench_view_shares_in_both_directions():
    source = (ROOT / "app/api/portal/endpoints/management.py").read_text(encoding="utf-8")
    body = source.split("async def delete_user(", 1)[1].split("\n@router.", 1)[0]
    assert "PortalWorkbenchViewShare" in body
    assert "PortalWorkbenchViewShareRecipient" in body
    assert "source_user_id == user_id" in body
    assert "target_user_id == user_id" in body
    assert body.index("PortalWorkbenchViewShare") < body.index("await db.delete(user)")
    share_cleanup = body.split("工作台视图分享：同样", 1)[1].split(
        "# 会话在线分享", 1
    )[0]
    assert "received_share_ids" in share_cleanup
    assert "sent_share_ids" in share_cleanup
    assert "PortalNotification" in share_cleanup
    assert 'PortalNotification.resource_type == "workbench_view_share"' in share_cleanup
    assert "PortalNotification.resource_id.in_" in share_cleanup
