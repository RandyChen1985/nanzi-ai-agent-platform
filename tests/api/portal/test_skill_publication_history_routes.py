"""发布历史只读端点的路由契约。

两个入口：

* ``GET /api/portal/skills/personal/{skill_id}/publication-history``
  作者看自己的技能，沿用个人技能模块的「登录即可、只能操作自己的」口径。
* ``GET /api/portal/skills/publication-history?publication_id=...``
  管理员按已发布记录（``publication_id``）查看任意作者的谱系，沿用
  ``element:skills:admin``。

只读接口，不写库、不改状态机；这里锁住的是「路径、权限依赖、错误码映射」三件事。
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from app.api.portal.endpoints import personal_skills, skills
from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.services.skill_publication_service import PublicationNotFoundError

pytestmark = pytest.mark.no_infrastructure


async def _fake_user():
    return {"user_id": 7, "user_name": "tester", "role": "user"}


async def _fake_admin():
    return {"user_id": 1, "user_name": "admin", "role": "admin"}


async def _fake_db_session():
    yield SimpleNamespace()


def _route_paths(app: FastAPI) -> set[str]:
    def walk(routes, prefix=""):
        for route in routes:
            path = getattr(route, "path", None)
            if path is not None:
                yield prefix + path
                continue
            inner = getattr(route, "original_router", None)
            if inner is not None:
                ctx = getattr(route, "include_context", None)
                yield from walk(inner.routes, prefix + getattr(ctx, "prefix", ""))

    return set(walk(app.routes))


def _build_app() -> FastAPI:
    portal = APIRouter()
    portal.include_router(personal_skills.router, prefix="/skills/personal")
    portal.include_router(skills.router, prefix="/skills")
    app = FastAPI()
    app.dependency_overrides[require_api_key] = _fake_user
    app.include_router(portal, prefix="/api/portal")
    return app


def _build_admin_app() -> FastAPI:
    app = _build_app()
    app.dependency_overrides[skills.skill_platform_admin] = _fake_admin
    app.dependency_overrides[skills.skill_publication_reviewer] = _fake_admin
    app.dependency_overrides[get_db_session] = _fake_db_session
    return app


def test_author_history_route_exists():
    routes = _route_paths(_build_app())
    assert "/api/portal/skills/personal/{skill_id}/publication-history" in routes


def test_admin_history_route_exists():
    routes = _route_paths(_build_app())
    assert "/api/portal/skills/publication-history" in routes


def test_admin_history_is_registered_before_dynamic_skill_route():
    """``/publication-history`` 必须排在 ``/{skill_id}`` 之前，否则会被当成技能 ID 吞掉。"""
    paths = [route.path for route in skills.router.routes if getattr(route, "path", None)]
    assert paths.index("/publication-history") < paths.index("/{skill_id}")


def test_author_history_returns_service_payload(monkeypatch):
    expected = {
        "publication_id": "publication-1",
        "skill_id": "data-report-helper",
        "events": [{"action": "SUBMITTED", "version_number": 4}],
    }
    monkeypatch.setattr(
        personal_skills,
        "get_publication_history",
        AsyncMock(return_value=expected),
    )
    client = TestClient(_build_app())
    response = client.get("/api/portal/skills/personal/data-report-helper/publication-history")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["data"] == expected


def test_author_history_scopes_query_to_current_user(monkeypatch):
    """作者入口固定带当前 user_id，参数里不允许出现别人的 ID。"""
    fake = AsyncMock(return_value={"publication_id": "p", "events": []})
    monkeypatch.setattr(personal_skills, "get_publication_history", fake)

    client = TestClient(_build_app())
    client.get("/api/portal/skills/personal/data-report-helper/publication-history")

    assert fake.await_args.kwargs["user_id"] == 7
    assert fake.await_args.kwargs["skill_id"] == "data-report-helper"


def test_author_history_maps_missing_lineage_to_404(monkeypatch):
    monkeypatch.setattr(
        personal_skills,
        "get_publication_history",
        AsyncMock(side_effect=PublicationNotFoundError("publication not found")),
    )
    client = TestClient(_build_app())
    response = client.get("/api/portal/skills/personal/ghost/publication-history")

    assert response.status_code == 404


def test_admin_history_reuses_skill_admin_permission_dependency():
    route = next(
        route for route in skills.router.routes if route.path == "/publication-history"
    )
    calls = [getattr(item, "call", None) for item in route.dependant.dependencies]
    assert skills.skill_publication_reviewer in calls
    assert skills.skill_publication_reviewer is skills.skill_platform_admin


def test_admin_history_requires_publication_id(monkeypatch):
    monkeypatch.setattr(
        skills,
        "get_publication_history",
        AsyncMock(return_value={"publication_id": "p", "events": []}),
    )
    client = TestClient(_build_admin_app())
    response = client.get("/api/portal/skills/publication-history")

    assert response.status_code == 422


def test_admin_history_returns_payload_for_publication(monkeypatch):
    expected = {"publication_id": "publication-1", "events": [{"action": "REVOKED"}]}
    fake = AsyncMock(return_value=expected)
    monkeypatch.setattr(skills, "get_publication_history", fake)

    client = TestClient(_build_admin_app())
    response = client.get(
        "/api/portal/skills/publication-history",
        params={"publication_id": "publication-1"},
    )

    assert response.status_code == 200
    assert response.json()["data"] == expected
    assert fake.await_args.kwargs["publication_id"] == "publication-1"


def test_admin_history_maps_missing_lineage_to_404(monkeypatch):
    monkeypatch.setattr(
        skills,
        "get_publication_history",
        AsyncMock(side_effect=PublicationNotFoundError("publication not found")),
    )
    client = TestClient(_build_admin_app())
    response = client.get(
        "/api/portal/skills/publication-history",
        params={"publication_id": "ghost"},
    )

    assert response.status_code == 404


def test_publication_history_is_a_reserved_skill_id():
    """字面路由占用的 ID 不能再用来建技能，否则详情/编辑会撞车。"""
    from fastapi import HTTPException

    assert "publication-history" in skills._RESERVED_SKILL_IDS
    with pytest.raises(HTTPException) as exc:
        skills.validate_secure_skill_path("publication-history")
    assert exc.value.status_code == 400


def test_publications_include_revoked_switches_to_lineage_list(monkeypatch):
    """「已发布」列表默认行为不变；带 include_revoked 才换成「曾经发布过」的谱系列表。"""
    online = [{"publication_id": "p-online", "publication_status": "PUBLISHED"}]
    lineages = [
        {"publication_id": "p-online", "publication_status": "PUBLISHED"},
        {"publication_id": "p-revoked", "publication_status": "REVOKED"},
    ]
    monkeypatch.setattr(
        skills, "list_published_publications", AsyncMock(return_value=online)
    )
    monkeypatch.setattr(
        skills, "list_publication_lineages", AsyncMock(return_value=lineages)
    )

    client = TestClient(_build_admin_app())
    default_response = client.get("/api/portal/skills/publications")
    assert default_response.json()["data"]["items"] == online

    extended = client.get(
        "/api/portal/skills/publications", params={"include_revoked": "true"}
    )
    assert extended.json()["data"]["items"] == lineages
