"""智能审批领域 HTTP：§6.3 补充路由 + timeline/manual（不连库）。"""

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
def _reset(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "stub")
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


def _data(resp):
    body = resp.json()
    return body.get("data", body)


@pytest.mark.asyncio
async def test_timeline_and_manual(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": "k"}
        tl = await client.get(f"{_BASE}/cases/case_bx_11842/timeline", headers=headers)
        assert tl.status_code == 200
        assert isinstance(_data(tl)["items"], list)

        manual = await client.post(
            f"{_BASE}/cases/case_bx_auto/manual",
            headers=headers,
            json={"reason": "转人工"},
        )
        assert manual.status_code == 200
        assert _data(manual)["ok"] is True


@pytest.mark.asyncio
async def test_posts_me_stub_returns_radius_and_today(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(f"{_BASE}/posts/me", headers={"X-API-Key": "k"})
    assert resp.status_code == 200
    data = _data(resp)
    assert data.get("post_key") == "finance_review"
    assert isinstance(data.get("radius"), dict)
    assert "max_amount" in data["radius"]
    today = data.get("today") or {}
    assert all(k in today for k in ("decide", "confirm", "auto", "done"))


@pytest.mark.asyncio
async def test_patch_posts_me_radius(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": "k"}
        patched = await client.patch(
            f"{_BASE}/posts/me/radius",
            headers=headers,
            json={"max_amount": 500, "auto_level": "L1", "enabled": True},
        )
        assert patched.status_code == 200
        pdata = _data(patched)
        assert pdata["radius"]["max_amount"] == 500
        assert pdata["radius"]["enabled"] is True

        me = await client.get(f"{_BASE}/posts/me", headers=headers)
        assert _data(me)["radius"]["max_amount"] == 500


@pytest.mark.asyncio
async def test_batch_adopt_and_manual(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": "k"}
        adopt = await client.post(
            f"{_BASE}/batch/adopt",
            headers=headers,
            json={"case_ids": ["case_bx_confirm"], "action": "approve"},
        )
        assert adopt.status_code == 200
        adata = _data(adopt)
        assert adata["succeeded"] == 1
        assert adata["results"][0]["ok"] is True

        manual = await client.post(
            f"{_BASE}/batch/manual",
            headers=headers,
            json={"case_ids": ["case_bx_auto"], "reason": "批量转人工"},
        )
        assert manual.status_code == 200
        assert _data(manual)["succeeded"] == 1
        assert _data(manual)["results"][0]["result"]["queue"] == "decide"


@pytest.mark.asyncio
async def test_batch_adopt_partial_failure(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/batch/adopt",
            headers={"X-API-Key": "k"},
            json={"case_ids": ["case_bx_confirm", "case_missing"]},
        )
    assert resp.status_code == 200
    data = _data(resp)
    assert data["succeeded"] == 1
    assert data["failed"] == 1
    assert data["ok"] is False


@pytest.mark.asyncio
async def test_preferences_recall_rule_suggestions(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": "k"}
        case_id = "case_bx_11842"

        pref = await client.post(
            f"{_BASE}/cases/{case_id}/preferences",
            headers=headers,
            json={"pref": "同类优先按发票采信"},
        )
        assert pref.status_code == 200
        assert _data(pref)["ok"] is True
        assert _data(pref)["preference_id"].startswith("pref_")

        recall = await client.post(
            f"{_BASE}/cases/{case_id}/recall",
            headers=headers,
            json={"note": "金额线误判", "scope": "same_type"},
        )
        assert recall.status_code == 200
        rdata = _data(recall)
        assert rdata["ok"] is True
        assert "recalled_case_ids" in rdata

        rules = await client.post(
            f"{_BASE}/cases/{case_id}/rule-suggestions",
            headers=headers,
            json={"suggestion": "金额线调至 500", "kind": "radius"},
        )
        assert rules.status_code == 200
        assert _data(rules)["suggestion_id"].startswith("rs_")
        assert _data(rules)["status"] == "pending_review"


@pytest.mark.asyncio
async def test_attachment_and_open_authorized(monkeypatch):
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": "k"}
        case_id = "case_bx_11842"

        att = await client.get(
            f"{_BASE}/cases/{case_id}/attachments/att_1",
            headers=headers,
        )
        assert att.status_code == 501
        adata = _data(att)
        assert adata["att_id"] == "att_1"
        assert adata.get("code") == "attachment_bytes_unavailable"
        assert adata.get("bytes_available") is False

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
        odata = _data(opened)
        assert isinstance(odata.get("url"), str) and odata["url"]
        assert "requestid=" in odata["url"] or odata["url"].startswith("http")


@pytest.mark.asyncio
async def test_trial_runs_accepts_pending_runs_with_event_id(monkeypatch):
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))

    class _Svc:
        async def start_trial_runs(self, user, **kwargs):
            _ = user
            _ = kwargs
            return {
                "runs": [
                    {
                        "run_id": "tr_0001",
                        "case_id": "case_2107180",
                        "request_id": "2107180",
                        "status": "pending",
                        "event_id": "evt-uuid-1",
                    }
                ],
                "count": 1,
                "request_ids": ["2107180"],
            }

    monkeypatch.setattr(
        smart_approval,
        "get_domain_service",
        lambda: _Svc(),
    )
    monkeypatch.setattr(smart_approval, "record_outcome_query", AsyncMock())
    monkeypatch.setattr(
        smart_approval,
        "_event_log_fields",
        AsyncMock(return_value=(None, None)),
    )
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"{_BASE}/trial-runs",
            headers={"X-API-Key": "k", "Oidc-Authorization": "Bearer x"},
            json={"request_ids": ["2107180"]},
        )
    assert resp.status_code == 202
    payload = _data(resp)
    assert payload["count"] == 1
    row = payload["runs"][0]
    assert row["event_id"] == "evt-uuid-1"
    assert row["status"] == "pending"


@pytest.mark.asyncio
async def test_approval_channels_write_the_same_outcome_log(monkeypatch):
    """预审启动、轮询、读已有结论都写入查结局日志；占位 evt_ 不记。"""
    monkeypatch.setenv("SMART_APPROVAL_BACKEND", "weaver")
    monkeypatch.setattr(smart_approval, "_optional_gate", AsyncMock(return_value=None))
    calls: list[dict] = []

    async def _record(_session, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(smart_approval, "record_outcome_query", _record)
    monkeypatch.setattr(
        smart_approval,
        "_event_log_fields",
        AsyncMock(return_value=("approval-travel-expense-review", "dispatched")),
    )

    event_id = "956a2497-9376-4c6d-9195-ae1bdd44f107"

    class _Svc:
        async def start_trial_runs(self, user, **kwargs):
            _ = user, kwargs
            return {
                "runs": [
                    {
                        "run_id": "tr_0005",
                        "status": "pending",
                        "event_id": event_id,
                    }
                ],
                "count": 1,
                "request_ids": ["-1332950"],
            }

        async def get_review_run(self, user, case_id, run_id):
            _ = user
            return {
                "run_id": run_id,
                "case_id": case_id,
                "status": "succeeded",
                "event_id": event_id,
                "review_content": {"decision": "red"},
            }

        async def get_latest_travel_review(self, user, case_id):
            _ = user
            return {
                "case_id": case_id,
                "status": "ready",
                "event_id": event_id,
                "review_content": {"decision": "red"},
            }

        async def start_review_run(self, user, case_id, **kwargs):
            _ = user, kwargs
            return {
                "run_id": "tr_skip",
                "case_id": case_id,
                "status": "pending",
                "event_id": "evt_not_yet",
            }

    monkeypatch.setattr(smart_approval, "get_domain_service", lambda: _Svc())
    app = _app()
    headers = {"X-API-Key": "k", "Oidc-Authorization": "Bearer x"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        started = await client.post(
            f"{_BASE}/trial-runs",
            headers=headers,
            json={"request_ids": ["-1332950"]},
        )
        polled = await client.get(
            f"{_BASE}/cases/case_x/review/runs/tr_0005",
            headers=headers,
        )
        latest = await client.get(
            f"{_BASE}/cases/case_x/review/latest",
            headers=headers,
        )
        skipped = await client.post(
            f"{_BASE}/cases/case_x/review/runs",
            headers=headers,
            json={"force": False},
        )
    assert started.status_code == 202
    assert polled.status_code == 200
    assert latest.status_code == 200
    assert skipped.status_code == 202
    assert [row["matched_rule"] for row in calls] == [
        "预审启动",
        "预审轮询",
        "读取已有结论",
    ]
    assert {row["event_id"] for row in calls} == {event_id}
    assert calls[0]["source_key"] == "approval-travel-expense-review"
    assert calls[0]["event_status"] == "dispatched"
    assert calls[0]["http_status"] == 200
