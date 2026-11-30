"""智能审批补充路由：radius / batch / preferences / recall / attachments（stub）。"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.portal.endpoints import smart_approval
from app.core.dependencies import require_api_key
from app.services.approval.domain import reset_approval_domain_for_tests

pytestmark = pytest.mark.no_infrastructure

_BASE = "/api/portal/apps/approval"


@pytest.fixture(autouse=True)
def _reset():
    reset_approval_domain_for_tests()
    yield
    reset_approval_domain_for_tests()


def _app() -> FastAPI:
    app = FastAPI()

    async def _auth():
        return {"user_id": 7, "role": "user", "user_name": "approver", "real_name": "审批员"}

    app.dependency_overrides[require_api_key] = _auth
    app.include_router(smart_approval.router, prefix=_BASE)
    return app


@pytest.mark.asyncio
async def test_patch_posts_me_radius(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.patch(
            f"{_BASE}/posts/me/radius",
            headers={"X-API-Key": "k"},
            json={"max_amount": 500, "enabled": True},
        )
    assert resp.status_code == 200
    data = resp.json().get("data", resp.json())
    assert data["ok"] is True
    assert data["radius"]["max_amount"] == 500
    assert data["radius"]["enabled"] is True
    assert data["source"] == "fixture"


@pytest.mark.asyncio
async def test_batch_adopt_and_manual(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    app = _app()
    headers = {"X-API-Key": "k"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        adopt = await client.post(
            f"{_BASE}/batch/adopt",
            headers=headers,
            json={"case_ids": ["case_bx_confirm"], "action": "approve", "comment": "批量"},
        )
        assert adopt.status_code == 200
        adata = adopt.json().get("data", adopt.json())
        assert adata["succeeded"] == 1
        assert adata["failed"] == 0
        assert adata["results"][0]["ok"] is True

        manual = await client.post(
            f"{_BASE}/batch/manual",
            headers=headers,
            json={"case_ids": ["case_bx_auto"], "reason": "批量转人工"},
        )
        assert manual.status_code == 200
        mdata = manual.json().get("data", manual.json())
        assert mdata["succeeded"] == 1
        assert mdata["results"][0]["ok"] is True
        assert mdata["results"][0]["result"]["queue"] == "decide"


@pytest.mark.asyncio
async def test_batch_adopt_partial_failure(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/batch/adopt",
            headers={"X-API-Key": "k"},
            json={"case_ids": ["case_bx_confirm", "case_missing"]},
        )
    assert resp.status_code == 200
    data = resp.json().get("data", resp.json())
    assert data["succeeded"] == 1
    assert data["failed"] == 1
    assert data["ok"] is False


@pytest.mark.asyncio
async def test_preferences_recall_rule_suggestions(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    app = _app()
    headers = {"X-API-Key": "k"}
    case_id = "case_bx_11842"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        pref = await client.post(
            f"{_BASE}/cases/{case_id}/preferences",
            headers=headers,
            json={"pref": "优先看发票", "note": ""},
        )
        assert pref.status_code == 200
        pdata = pref.json().get("data", pref.json())
        assert pdata["ok"] is True
        assert pdata["pref"] == "优先看发票"
        assert pdata["preference_id"].startswith("pref_")

        recall = await client.post(
            f"{_BASE}/cases/{case_id}/recall",
            headers=headers,
            json={"note": "抽查发现异常", "scope": "same_type"},
        )
        assert recall.status_code == 200
        rdata = recall.json().get("data", recall.json())
        assert rdata["ok"] is True
        assert rdata["recall_id"].startswith("rc_")
        assert isinstance(rdata["recalled_case_ids"], list)

        rules = await client.post(
            f"{_BASE}/cases/{case_id}/rule-suggestions",
            headers=headers,
            json={"suggestion": "提高市内交通自动阈值", "kind": "radius"},
        )
        assert rules.status_code == 200
        sdata = rules.json().get("data", rules.json())
        assert sdata["ok"] is True
        assert sdata["suggestion_id"].startswith("rs_")
        assert sdata["status"] == "pending_review"


@pytest.mark.asyncio
async def test_attachment_and_open_authorized(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    monkeypatch.delenv("SMART_APPROVAL_BACKEND", raising=False)
    app = _app()
    headers = {"X-API-Key": "k"}
    case_id = "case_bx_11842"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        att = await client.get(
            f"{_BASE}/cases/{case_id}/attachments/att_1",
            headers=headers,
        )
        # stub 仅有元数据，无字节流时 HTTP 501，data 仍带 fixture 元数据
        assert att.status_code == 501
        adata = att.json().get("data", att.json())
        assert adata["att_id"] == "att_1"
        assert adata["name"] == "发票.pdf"
        assert adata["bytes_available"] is False
        assert adata["source"] == "fixture"

        missing = await client.get(
            f"{_BASE}/cases/{case_id}/attachments/att_missing",
            headers=headers,
        )
        assert missing.status_code == 404

        opened = await client.get(
            f"{_BASE}/cases/{case_id}/open-authorized",
            headers=headers,
        )
        assert opened.status_code == 200
        odata = opened.json().get("data", opened.json())
        assert odata["case_id"] == case_id
        assert "url" in odata and "requestid=" in odata["url"]
        assert odata["source"] == "fixture"
