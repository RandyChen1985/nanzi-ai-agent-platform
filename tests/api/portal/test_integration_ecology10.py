"""Ecology10 集成访问门 HTTP（mock 鉴权与 runtime，不连库）。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.portal.deps_integration import require_picc_integration
from app.api.portal.endpoints import integration_ecology10
from app.core.orm import get_db_session
from app.services.ecology10_runtime import Ecology10AccessError

pytestmark = pytest.mark.no_infrastructure

_BASE = "/api/portal/integration/ecology10"


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(integration_ecology10.router, prefix=_BASE)

    async def _db():
        yield AsyncMock()

    app.dependency_overrides[get_db_session] = _db
    return app


@pytest.mark.asyncio
async def test_status_requires_integration_dep():
    app = _app()

    async def _deny():
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="须使用集成 API Key")

    app.dependency_overrides[require_picc_integration] = _deny
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(f"{_BASE}/status")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_status_ok_with_integration():
    app = _app()
    app.dependency_overrides[require_picc_integration] = lambda: 7

    with patch(
        "app.api.portal.endpoints.integration_ecology10.integration_status",
        AsyncMock(
            return_value={
                "plugin_key": "ecology10",
                "configured": True,
                "enabled": True,
                "token_ok": True,
                "token_message": "已取得访问令牌",
            }
        ),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"{_BASE}/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_ok"] is True
    assert "secret" not in body


@pytest.mark.asyncio
async def test_workflow_detail_maps_access_error():
    app = _app()
    app.dependency_overrides[require_picc_integration] = lambda: 7

    with patch(
        "app.api.portal.endpoints.integration_ecology10.fetch_business_detail_for_integration",
        AsyncMock(
            side_effect=Ecology10AccessError(
                "未指定操作人：请在插件管理配置 default_userid",
                status_code=400,
            )
        ),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"{_BASE}/workflows/REQ-1")
    assert resp.status_code == 400
    assert "default_userid" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_todos_ok_with_integration():
    app = _app()
    app.dependency_overrides[require_picc_integration] = lambda: 7

    with patch(
        "app.api.portal.endpoints.integration_ecology10.fetch_todos_for_integration",
        AsyncMock(
            return_value={
                "userid": "1001",
                "count": 1,
                "items": [{"requestId": "r1", "workflowId": "63", "requestName": "出差"}],
            }
        ),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"{_BASE}/todos")
    assert resp.status_code == 200
    body = resp.json()
    assert body["userid"] == "1001"
    assert body["items"][0]["requestId"] == "r1"
