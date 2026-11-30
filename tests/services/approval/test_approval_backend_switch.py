"""``SMART_APPROVAL_BACKEND``：默认 auto + weaver 网关 mock。"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.portal.endpoints import smart_approval as endpoints
from app.core.dependencies import require_api_key
from app.services.approval.domain import (
    approval_backend,
    get_approval_domain,
    reset_approval_domain_for_tests,
    set_smart_approval_service_for_tests,
)
from app.services.approval.domain.errors import WeaverUnavailableError
from app.services.approval.domain.service import SmartApprovalDomainService

pytestmark = pytest.mark.no_infrastructure

_BASE = "/api/portal/apps/approval"


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    reset_approval_domain_for_tests()
    yield
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    reset_approval_domain_for_tests()


def test_default_backend_is_auto():
    assert approval_backend() == "auto"
    inbox = get_approval_domain().list_inbox(role="decide")
    assert inbox["source"] == "fixture"


def test_invalid_backend_falls_back_to_auto(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "nope")
    assert approval_backend() == "auto"


def _pending_item(request_id: str):
    return SimpleNamespace(
        request_id=request_id,
        title="报销",
        category="pulsar",
        category_label="费用",
        applicant_name="王磊",
        applicant_id="u1",
        submitted_at=datetime(2026, 11, 25, 6, 20, tzinfo=timezone.utc),
        summary={},
        urgency="normal",
        external_url="https://oa.example/x",
    )


@pytest.mark.asyncio
async def test_weaver_inbox_via_mock_client(monkeypatch):
    """非出差 / 无 AI 结论不进三档；出差+结论卡才进 decide。"""
    from unittest.mock import patch

    travel = _pending_item("2107180")
    travel.title = "金山云出差申请"
    travel.category_label = "金山云出差申请"
    travel.summary = {"workflowId": "63", "workflow_name": "金山云出差申请"}

    client = AsyncMock()
    client.query_pending = AsyncMock(
        return_value=SimpleNamespace(
            items=[_pending_item("11842"), travel],
            total=2,
            system="oa_weaver",
            queried_at=datetime.now(timezone.utc),
        )
    )
    svc = SmartApprovalDomainService(
        client=client, oidc=SimpleNamespace(authorization="Bearer t")
    )
    fields = {
        "queue": "decide",
        "risk": "red",
        "conf": "high",
        "confidence": "high",
        "sug_text": "建议驳回",
        "ai_badge": "需你决策",
        "badge": "需你决策",
        "brief": "需拍板",
        "summary_text": "需拍板",
        "needs_human_ack": True,
    }
    with patch.object(svc, "_load_travel_card_fields", AsyncMock(return_value=fields)):
        with patch.object(svc, "_kick_travel_handoff", AsyncMock()):
            page = await svc.list_inbox({"user_name": "alice"}, role="decide")
    assert [i["case_id"] for i in page["items"]] == ["case_2107180"]
    assert page["items"][0]["badge"] == "需你决策"
    client.query_pending.assert_awaited_once()


@pytest.mark.asyncio
async def test_weaver_submit_via_mock_client():
    client = AsyncMock()
    client.approve = AsyncMock(
        return_value=SimpleNamespace(success=True, message="已同意", acted_at=None)
    )
    svc = SmartApprovalDomainService(
        client=client, oidc=SimpleNamespace(authorization="Bearer t")
    )
    out = await svc.submit_case(
        {"user_name": "alice"},
        "case_11842",
        action="approve",
        comment="ok",
    )
    assert out["ok"] is True
    client.approve.assert_awaited_once()


async def _fake_user():
    return {"user_id": 1, "user_name": "alice", "real_name": "艾丽"}


def _client() -> TestClient:
    app = FastAPI()
    app.dependency_overrides[require_api_key] = _fake_user
    app.include_router(endpoints.router, prefix=_BASE)
    return TestClient(app)


def test_http_auto_falls_back_to_stub(monkeypatch):
    """默认 auto：无 OIDC 且 weaver 不可用 → 回退 fixture。"""
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    monkeypatch.delenv("KSYUN_OA_PORTAL_OIDC_AUTH", raising=False)

    class Boom(SmartApprovalDomainService):
        async def list_inbox(self, *args, **kwargs):
            raise WeaverUnavailableError("缺少流程中心个人 OIDC")

    set_smart_approval_service_for_tests(Boom())
    resp = _client().get(f"{_BASE}/inbox?role=decide")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["source"] == "fixture"
    assert data["backend_fallback"] == "stub"
    assert resp.headers.get("x-backend-fallback") == "stub"


def test_http_auto_with_oidc_header_does_not_fallback(monkeypatch):
    """auto + Oidc-Authorization：Portal 失败不再静默 fixture（503）。"""
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    monkeypatch.delenv("KSYUN_OA_PORTAL_OIDC_AUTH", raising=False)

    class Boom(SmartApprovalDomainService):
        async def list_inbox(self, *args, **kwargs):
            raise WeaverUnavailableError("portal down")

    set_smart_approval_service_for_tests(Boom())
    resp = _client().get(
        f"{_BASE}/inbox?role=decide",
        headers={"Oidc-Authorization": "Bearer test-id-token"},
    )
    assert resp.status_code == 503
    assert resp.json()["data"]["code"] == "weaver_unavailable"


def test_http_weaver_inbox_returns_source_weaver(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")

    class Ok(SmartApprovalDomainService):
        async def list_inbox(self, *args, **kwargs):
            return {
                "items": [],
                "next_cursor": None,
                "total": 0,
                "role": "decide",
                "source": "weaver",
            }

        async def get_case(self, *args, **kwargs):
            return {"case_id": "case_1", "source": "weaver", "external": {"system": "weaver"}}

    set_smart_approval_service_for_tests(Ok())
    inbox = _client().get(f"{_BASE}/inbox")
    assert inbox.status_code == 200
    assert inbox.json()["data"]["source"] == "weaver"
    case = _client().get(f"{_BASE}/cases/case_1")
    assert case.status_code == 200
    assert case.json()["data"]["source"] == "weaver"


def test_http_stub_inbox(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "stub")
    resp = _client().get(f"{_BASE}/inbox?role=decide")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["source"] == "fixture"
    assert "backend_fallback" not in data


def test_http_weaver_inbox_routes_to_service(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")

    class Ok(SmartApprovalDomainService):
        async def list_inbox(self, *args, **kwargs):
            return {
                "items": [{"case_id": "case_99", "queue": "decide", "title": "t"}],
                "next_cursor": None,
                "total": 1,
                "role": "decide",
            }

    set_smart_approval_service_for_tests(Ok())
    resp = _client().get(f"{_BASE}/inbox?role=decide")
    assert resp.status_code == 200
    assert resp.json()["data"]["items"][0]["case_id"] == "case_99"


def test_http_weaver_submit_routes_to_service(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")

    class Ok(SmartApprovalDomainService):
        async def submit_case(self, *args, **kwargs):
            return {
                "ok": True,
                "external_status": "submitted",
                "message": "ok",
                "request_id": "99",
                "case_id": "case_99",
            }

    set_smart_approval_service_for_tests(Ok())
    resp = _client().post(
        f"{_BASE}/cases/case_99/submit",
        json={"action": "approve", "comment": "同意"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["ok"] is True


def test_http_weaver_missing_oidc_returns_503(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")

    class Boom(SmartApprovalDomainService):
        async def list_inbox(self, *args, **kwargs):
            raise WeaverUnavailableError("缺少流程中心个人 OIDC")

    set_smart_approval_service_for_tests(Boom())
    resp = _client().get(f"{_BASE}/inbox")
    assert resp.status_code == 503
    assert resp.json()["data"]["code"] == "weaver_unavailable"


def test_http_weaver_refresh_snapshot_calls_get_case(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")
    calls: list[str] = []

    class Ok(SmartApprovalDomainService):
        async def get_case(self, *args, **kwargs):
            calls.append("get_case")
            return {"case_id": "case_99", "source": "weaver"}

    set_smart_approval_service_for_tests(Ok())
    resp = _client().post(f"{_BASE}/cases/case_99/refresh-snapshot")
    assert resp.status_code == 200
    assert resp.json()["data"]["case_id"] == "case_99"
    # weaver refresh-snapshot = re-fetch via get_case（不 501）
    assert calls == ["get_case"]


def test_http_weaver_timeline_empty_not_501(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")
    resp = _client().get(f"{_BASE}/cases/case_not_in_fixture/timeline")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["items"] == []
    assert data["source"] == "weaver"
