"""出差 inbox：只看出差；无结论不进三档；有结论按卡分流并风险排序。"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.approval.domain.service import SmartApprovalDomainService

pytestmark = pytest.mark.no_infrastructure


def _travel_pending(request_id: str, *, title: str = "金山云出差申请"):
    return SimpleNamespace(
        request_id=request_id,
        title=f"{title}-{request_id}",
        category="pulsar",
        category_label="金山云出差申请",
        applicant_name="申请人",
        applicant_id="u1",
        submitted_at=datetime(2026, 11, 25, 6, 20, tzinfo=timezone.utc),
        summary={"workflowId": "63", "workflow_name": "金山云出差申请"},
        urgency="normal",
        external_url="https://oa.example/x",
    )


def _expense_pending(request_id: str):
    return SimpleNamespace(
        request_id=request_id,
        title="报销",
        category="pulsar",
        category_label="费用",
        applicant_name="王磊",
        applicant_id="u1",
        submitted_at=datetime(2026, 11, 25, 6, 20, tzinfo=timezone.utc),
        summary={"workflowId": "1"},
        urgency="normal",
        external_url="https://oa.example/x",
    )


@pytest.mark.asyncio
async def test_inbox_hides_non_travel_and_unreviewed_travel():
    client = AsyncMock()
    client.query_pending = AsyncMock(
        return_value=SimpleNamespace(
            items=[_expense_pending("9"), _travel_pending("2107180")],
            total=2,
            system="oa_weaver",
            queried_at=datetime.now(timezone.utc),
        )
    )
    svc = SmartApprovalDomainService(
        client=client, oidc=SimpleNamespace(authorization="Bearer t")
    )

    async def _no_card(_rid: str):
        return None

    with patch.object(svc, "_load_travel_card_fields", AsyncMock(side_effect=_no_card)):
        with patch.object(svc, "_kick_travel_handoff", AsyncMock()) as kick:
            page = await svc.list_inbox({"user_name": "alice"}, role="decide")
            assert page["items"] == []
            kick.assert_awaited()


@pytest.mark.asyncio
async def test_inbox_decide_sorted_by_risk_from_travel_cards():
    client = AsyncMock()
    client.query_pending = AsyncMock(
        return_value=SimpleNamespace(
            items=[
                _travel_pending("1"),
                _travel_pending("2"),
                _travel_pending("3"),
            ],
            total=3,
            system="oa_weaver",
            queried_at=datetime.now(timezone.utc),
        )
    )
    svc = SmartApprovalDomainService(
        client=client, oidc=SimpleNamespace(authorization="Bearer t")
    )

    cards = {
        "1": {
            "queue": "decide",
            "risk": "green",
            "conf": "high",
            "confidence": "high",
            "sug_text": "建议批准",
            "ai_badge": "需你决策",
            "badge": "需你决策",
            "brief": "绿单也要拍板的异常",
            "summary_text": "绿单也要拍板的异常",
            "needs_human_ack": True,
        },
        "2": {
            "queue": "decide",
            "risk": "red",
            "conf": "high",
            "confidence": "high",
            "sug_text": "建议驳回",
            "ai_badge": "需你决策",
            "badge": "需你决策",
            "brief": "高风险",
            "summary_text": "高风险",
            "needs_human_ack": True,
        },
        "3": {
            "queue": "confirm",
            "risk": "yellow",
            "conf": "mid",
            "confidence": "medium",
            "sug_text": "建议批准",
            "ai_badge": "待你确认",
            "badge": "待你确认",
            "brief": "软提示",
            "summary_text": "软提示",
            "needs_human_ack": True,
        },
    }

    async def _card(rid: str):
        return cards.get(rid)

    with patch.object(svc, "_load_travel_card_fields", AsyncMock(side_effect=_card)):
        with patch.object(svc, "_kick_travel_handoff", AsyncMock()):
            decide = await svc.list_inbox({"user_name": "alice"}, role="decide")
            assert [i["external"]["request_id"] for i in decide["items"]] == ["2", "1"]
            assert decide["items"][0]["badge"] == "需你决策"
            assert decide["items"][0]["risk"] == "red"
            assert decide["items"][0]["sug_text"] == "建议驳回"

            confirm = await svc.list_inbox({"user_name": "alice"}, role="confirm")
            assert [i["external"]["request_id"] for i in confirm["items"]] == ["3"]
            assert confirm["items"][0]["badge"] == "待你确认"
