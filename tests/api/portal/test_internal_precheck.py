"""内部预审 HTTP：集成 Key 鉴权与路由契约（不连库）。"""

from __future__ import annotations

import inspect
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.portal.endpoints import smart_approval
from app.core.config import get_settings
from app.core.orm import get_db_session
from app.services.approval.internal_precheck import InternalPrecheckError
from app.services.approval.domain import reset_approval_domain_for_tests
from app.services.auth_service import AuthService

pytestmark = pytest.mark.no_infrastructure

_BASE = "/api/portal/apps/approval"
_INTEGRATION_KEY = "picc-integration-key-for-tests"
_VALID_REQUEST_KEY = "c" * 64

_POST_BODY = {
    "capability_key": "travel_apply",
    "review_generation": 1,
    "owner_user_id": 42,
    "task_uuid": "550e8400-e29b-41d4-a716-446655440000",
    "request_key": _VALID_REQUEST_KEY,
    "source_ref": {
        "source_system": "picc",
        "request_id": "req-1",
        "source_task_key": "stk-abc",
        "workflow_id": 63,
    },
}


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "stub")
    monkeypatch.setenv("PICC_INTEGRATION_API_KEY", _INTEGRATION_KEY)
    get_settings.cache_clear()
    reset_approval_domain_for_tests()
    yield
    get_settings.cache_clear()
    reset_approval_domain_for_tests()


@pytest.fixture(autouse=True)
def _verify_api_key(monkeypatch):
    async def fake_verify(api_key: str, db=None):
        if api_key == _INTEGRATION_KEY:
            return {"user_id": "100", "status": "1", "user_name": "integration"}
        if api_key == "ordinary-user-key":
            return {"user_id": "7", "status": "1", "user_name": "user"}
        return None

    monkeypatch.setattr(AuthService, "verify_api_key", fake_verify)


class _FakeDb:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


async def _fake_db_session():
    yield _FakeDb()


def _app() -> FastAPI:
    app = FastAPI()
    app.dependency_overrides[get_db_session] = _fake_db_session
    app.include_router(smart_approval.router, prefix=_BASE)
    return app


def _data(resp):
    body = resp.json()
    return body.get("data", body)


def _fake_event(event_id: str | None = None) -> SimpleNamespace:
    eid = event_id or str(uuid.uuid4())
    return SimpleNamespace(
        id=eid,
        task_uuid=_POST_BODY["task_uuid"],
        executor_user_id=_POST_BODY["owner_user_id"],
        request_key=_VALID_REQUEST_KEY,
        review_generation=_POST_BODY["review_generation"],
        source_task_key="stk-abc",
        status="queued",
        updated_at=None,
        dispatch=None,
    )


@pytest.mark.asyncio
async def test_post_without_api_key_returns_401():
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(f"{_BASE}/internal/prechecks", json=_POST_BODY)
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_post_cookie_only_returns_403():
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/internal/prechecks",
            json=_POST_BODY,
            cookies={"portal_session": "sess_fake"},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_post_ordinary_api_key_returns_403():
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/internal/prechecks",
            json=_POST_BODY,
            headers={"X-API-Key": "ordinary-user-key"},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_post_integration_key_returns_uuid_run_id(monkeypatch):
    event_id = "f47ac10b-58cc-4372-a567-0e02b2c3d479"
    monkeypatch.setattr(
        smart_approval,
        "_create_internal_precheck",
        AsyncMock(return_value=_fake_event(event_id)),
    )
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/internal/prechecks",
            json=_POST_BODY,
            headers={"X-API-Key": _INTEGRATION_KEY},
        )
    assert resp.status_code == 200
    data = _data(resp)
    uuid.UUID(str(data["event_id"]))
    assert data["run_id"] == data["event_id"] == event_id
    assert data["error_code"] is None
    assert data["review_content"] is None


@pytest.mark.asyncio
async def test_post_payload_conflict_returns_409(monkeypatch):
    monkeypatch.setattr(
        smart_approval,
        "_create_internal_precheck",
        AsyncMock(
            side_effect=InternalPrecheckError(
                status_code=409,
                error_code="payload_conflict",
                message="同一把键的业务参数不一致",
            )
        ),
    )
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/internal/prechecks",
            json=_POST_BODY,
            headers={"X-API-Key": _INTEGRATION_KEY},
        )
    assert resp.status_code == 409
    payload = resp.json()
    assert payload["data"]["error_code"] == "payload_conflict"


@pytest.mark.asyncio
async def test_missing_integration_config_returns_503(monkeypatch):
    monkeypatch.setenv("PICC_INTEGRATION_API_KEY", "")
    get_settings.cache_clear()
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/internal/prechecks",
            json=_POST_BODY,
            headers={"X-API-Key": _INTEGRATION_KEY},
        )
    assert resp.status_code == 503


def test_internal_precheck_handlers_do_not_reference_oidc():
    chunks = (
        inspect.getsource(smart_approval.require_picc_integration),
        inspect.getsource(smart_approval._create_internal_precheck),
        inspect.getsource(smart_approval._get_internal_precheck),
        inspect.getsource(smart_approval.post_internal_precheck),
        inspect.getsource(smart_approval.get_internal_precheck),
    )
    merged = "\n".join(chunks)
    assert "KSYUN_OA_PORTAL_OIDC_AUTH" not in merged
    assert "Oidc-Authorization" not in merged