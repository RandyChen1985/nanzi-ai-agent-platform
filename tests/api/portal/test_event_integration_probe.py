"""Portal API tests for event-source integration probe."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.dependencies import require_admin, get_db_session
from app.core.orm import get_db_session as orm_get_db_session
from app.services.events.integration_probe import IntegrationProbeResult, ProbeStep

pytestmark = pytest.mark.no_infrastructure

PREFIX = "/api/portal/event-sources"


def _mini_app(monkeypatch) -> FastAPI:
    from app.api.portal.endpoints import event_ingress as endpoints

    fake = IntegrationProbeResult(
        ok=True,
        event_id="evt-1",
        probe_external_id="nanzi-probe-abc",
        steps=[
            ProbeStep(id="prerequisites", ok=True, title="来源与映射", detail="ok"),
            ProbeStep(id="ip_policy", ok=True, title="IP 策略", detail="ok"),
            ProbeStep(id="ingest", ok=True, title="入站验签", detail="ok"),
            ProbeStep(id="routing", ok=True, title="路由命中", detail="ok"),
            ProbeStep(id="outcome", ok=True, title="查结局", detail="state=queued"),
        ],
    )

    async def fake_get_source(db, source_id):
        if source_id == "missing":
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="event source not found")
        return SimpleNamespace(id=source_id, source_key="partner-a")

    monkeypatch.setattr(endpoints, "_get_source_or_404", fake_get_source)
    monkeypatch.setattr(
        endpoints, "run_integration_probe", AsyncMock(return_value=fake)
    )
    monkeypatch.setattr(
        endpoints.AuthService,
        "resolve_client_ip",
        staticmethod(lambda request: "127.0.0.1"),
    )

    app = FastAPI()
    app.dependency_overrides[require_admin] = lambda: {
        "user_id": 1,
        "role": "admin",
        "user_name": "admin",
    }

    async def _db():
        yield AsyncMock()

    # endpoint Depends(get_db_session) from app.core.orm via event_ingress import
    app.dependency_overrides[orm_get_db_session] = _db
    app.dependency_overrides[get_db_session] = _db
    app.include_router(endpoints.router, prefix="/api/portal")
    return app


@pytest.mark.asyncio
async def test_integration_probe_returns_steps(monkeypatch):
    app = _mini_app(monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post(
            f"{PREFIX}/src-1/integration-probe",
            json={"body": {"id": "x"}},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["ok"] is True
    assert data["event_id"] == "evt-1"
    assert data["probe_external_id"].startswith("nanzi-probe-")
    assert [s["id"] for s in data["steps"]] == [
        "prerequisites",
        "ip_policy",
        "ingest",
        "routing",
        "outcome",
    ]


@pytest.mark.asyncio
async def test_integration_probe_unknown_source_404(monkeypatch):
    app = _mini_app(monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post(f"{PREFIX}/missing/integration-probe", json={})
    assert resp.status_code == 404
