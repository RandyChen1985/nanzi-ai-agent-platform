"""差旅报销 trial-runs items 分支（无基础设施）。"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.services.approval.domain.review_runner import ReviewRunStore, ReviewRunner
from app.services.approval.weaver.oidc import PortalOidcHeaders

pytestmark = pytest.mark.no_infrastructure


def _oidc() -> PortalOidcHeaders:
    return PortalOidcHeaders(authorization="t", authorization_mode="public")


@pytest.mark.asyncio
async def test_expense_trial_fails_when_flow_id_not_fee_control_string():
    """requestId 与 flowId 是不同字段；把 Portal requestId 塞进 flowId 须失败。"""
    runner = ReviewRunner(store=ReviewRunStore())
    out = await runner.start_expense_trial_runs(
        items=[
            {
                "request_id": "-1332950",
                "flow_id": "-1332950",
                "workflow_id": "-801",
                "agent_id": "sys-agent-travel-expense-review",
            }
        ],
        oidc=_oidc(),
        user_id=1,
    )
    assert out["count"] == 1
    run = out["runs"][0]
    assert run["status"] == "failed"
    assert run["event_id"] is None
    err = str(run.get("error") or "")
    assert "报销请求ID" in err or "KSCCL" in err


@pytest.mark.asyncio
async def test_expense_trial_ingests_uuid(monkeypatch):
    from app.services.approval import travel_expense_events as tee

    captured: dict[str, Any] = {}

    async def _fake_ingest(session, **kwargs):
        captured.update(kwargs)
        return "1d891df9-aaaa-bbbb-cccc-ddddeeee0001"

    class _Sess:
        async def __aenter__(self):
            return SimpleNamespace()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(tee, "ingest_travel_expense_event", _fake_ingest)
    monkeypatch.setattr(
        "app.core.orm.AsyncSessionLocal",
        lambda: _Sess(),
    )

    runner = ReviewRunner(store=ReviewRunStore())
    out = await runner.start_expense_trial_runs(
        items=[
            {
                "request_id": "-1332950",
                "flowId": "1333564294337576960",
                "workflowId": "-801",
                "agentId": "sys-agent-travel-expense-review",
            }
        ],
        oidc=_oidc(),
        user_id=42,
    )
    run = out["runs"][0]
    assert run["status"] == "pending"
    assert run["event_id"] == "1d891df9-aaaa-bbbb-cccc-ddddeeee0001"
    assert run["request_id"] == "-1332950"
    assert run.get("flow_id") == "1333564294337576960"
    assert captured["flow_id"] == "1333564294337576960"
    assert captured["request_id"] == "-1332950"
    # ingest 的 force/enqueue 开关已删：调用点不再传
    assert "force" not in captured
    assert "enqueue" not in captured


@pytest.mark.asyncio
async def test_domain_routes_items_to_expense(monkeypatch):
    from app.services.approval.domain.service import SmartApprovalDomainService

    calls: dict[str, Any] = {"expense": None, "travel": None}

    class _Runner:
        async def start_expense_trial_runs(self, **kwargs):
            calls["expense"] = kwargs
            return {
                "runs": [
                    {
                        "run_id": "tr_e",
                        "request_id": "-1332950",
                        "event_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                        "status": "pending",
                    }
                ],
                "count": 1,
                "request_ids": ["-1332950"],
            }

        async def start_trial_runs(self, **kwargs):
            calls["travel"] = kwargs
            return {"runs": [], "count": 0, "request_ids": []}

    svc = SmartApprovalDomainService.__new__(SmartApprovalDomainService)
    svc._get_oidc = lambda *a, **k: _oidc()  # type: ignore[method-assign]
    svc._get_review_runner = lambda: _Runner()  # type: ignore[method-assign]

    out = await svc.start_trial_runs(
        {"user_id": 1},
        request_ids=[],
        items=[
            {
                "request_id": "-1332950",
                "flow_id": "1333564294337576960",
                "agent_id": "sys-agent-travel-expense-review",
                "workflow_id": "-801",
            }
        ],
        user_id=1,
    )
    assert calls["expense"] is not None
    assert calls["travel"] is None
    assert out["runs"][0]["event_id"].count("-") == 4


def test_trial_runs_body_accepts_items():
    from app.api.portal.endpoints.smart_approval import TrialRunsBody

    body = TrialRunsBody.model_validate(
        {
            "items": [
                {
                    "requestId": "-1332950",
                    "flowId": "1333564294337576960",
                    "workflowId": "-801",
                    "agentId": "sys-agent-travel-expense-review",
                }
            ]
        }
    )
    m = body.items[0].as_mapping()
    assert m["flow_id"] == "1333564294337576960"
    assert m["request_id"] == "-1332950"


def test_expense_trial_item_routing_is_strict():
    from app.services.approval import travel_expense_events as tee

    assert tee.is_expense_trial_item(
        {
            "agent_id": "sys-agent-travel-expense-review",
            "flow_id": "1333564294337576960",
        }
    )
    assert tee.is_expense_trial_item({"workflow_id": "-801", "request_id": "-1"})
    # 仅有 flow_id 不算报销，避免出差 items 扩展字段时串线
    assert not tee.is_expense_trial_item(
        {"request_id": "2107180", "flow_id": "1333564294337576960"}
    )
    assert not tee.is_expense_trial_item(
        {"agent_id": "sys-agent-travel-review", "workflow_id": "63"}
    )
