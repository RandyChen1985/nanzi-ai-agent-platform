"""四队列分流：Agent 先接手；无 AI 态不进需你决策；出差结论卡映射。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.approval.domain.queueing import (
    BADGE_BY_QUEUE,
    is_travel_pending,
    map_pending_to_queue,
    map_travel_card_to_queue,
    risk_sort_key,
    travel_card_list_fields,
)

pytestmark = pytest.mark.no_infrastructure


def test_no_ai_state_does_not_enter_decide():
    item = SimpleNamespace(summary={})
    assert map_pending_to_queue(item) is None


def test_explicit_queue_still_honored():
    item = SimpleNamespace(summary={"queue": "confirm"})
    assert map_pending_to_queue(item) == "confirm"


def test_done_portal_module():
    item = SimpleNamespace(summary={})
    assert map_pending_to_queue(item, portal_module=8) == "done"


def test_travel_card_red_or_reject_goes_decide():
    assert map_travel_card_to_queue({"risk": "red", "confidence": "high", "decision": "pass"}) == "decide"
    assert (
        map_travel_card_to_queue(
            {"risk": "yellow", "confidence": "medium", "decision": "challenge"}
        )
        == "decide"
    )
    assert (
        map_travel_card_to_queue(
            {"risk": "yellow", "confidence": "high", "decision": "reject_suggest"}
        )
        == "decide"
    )


def test_travel_card_pass_green_high_goes_auto_l2():
    assert (
        map_travel_card_to_queue(
            {"risk": "green", "confidence": "high", "decision": "pass", "reasons": []}
        )
        == "auto"
    )


def test_travel_card_yellow_or_soft_warn_goes_confirm():
    assert (
        map_travel_card_to_queue(
            {
                "risk": "yellow",
                "confidence": "medium",
                "decision": "pass",
                "reasons": [{"code": "soft_warnings"}],
            }
        )
        == "confirm"
    )


def test_travel_card_hard_fail_checks_go_decide_even_if_pass_decision_missing():
    assert (
        map_travel_card_to_queue(
            {
                "risk": "yellow",
                "decision": "challenge",
                "checks": [
                    {"id": "prior_reject", "result": "fail"},
                    {"id": "attachment_hint", "result": "warn"},
                ],
            }
        )
        == "decide"
    )


def test_is_travel_pending_by_workflow_id_or_name():
    assert is_travel_pending(
        SimpleNamespace(summary={"workflowId": "63"}, title="x", category_label="")
    )
    assert is_travel_pending(
        SimpleNamespace(
            summary={"workflow_name": "金山云出差申请"},
            title="",
            category_label="",
        )
    )
    assert not is_travel_pending(
        SimpleNamespace(summary={"workflowId": "1"}, title="报销", category_label="费用")
    )


def test_badge_copy_matches_prototype():
    assert BADGE_BY_QUEUE["decide"] == "需你决策"
    assert BADGE_BY_QUEUE["confirm"] == "待你确认"
    assert BADGE_BY_QUEUE["auto"] == "AI 已自动处理"


def test_risk_sort_red_before_green():
    assert risk_sort_key("red") < risk_sort_key("yellow") < risk_sort_key("green")


def test_travel_card_list_fields_exposes_ai_boundary_for_picc():
    fields = travel_card_list_fields(
        {
            "decision": "challenge",
            "suggested_action": "reject",
            "risk": "yellow",
            "confidence": "high",
            "headline": "历史退回未回应",
            "suggested_comment": "请补充说明",
            "checks": [
                {
                    "id": "prior_reject",
                    "title": "历史退回/驳回",
                    "result": "fail",
                    "engine": "rule",
                    "note": "有退回记录",
                },
                {
                    "id": "attachment_hint",
                    "result": "skip",
                    "engine": "rule",
                },
            ],
        }
    )
    assert fields["queue"] == "decide"
    assert fields["checks_summary"].startswith("1 fail")
    assert isinstance(fields["ai"], dict)
    boundary = fields["ai"]["boundary"]
    assert len(boundary) == 1
    assert boundary[0]["item"] == "历史退回/驳回"
    assert boundary[0]["result"] == "未通过"
    assert "判定:rule" in boundary[0]["detail"]
