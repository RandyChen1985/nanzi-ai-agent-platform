"""智能审批领域内存 stub 单测（不依赖 DB / 泛微）。"""

from __future__ import annotations

import pytest

from app.services.approval.domain import (
    INBOX_ROLES,
    ApprovalDomainService,
    get_approval_domain,
    reset_approval_domain_for_tests,
)
from app.services.approval.errors import (
    CASE_NOT_FOUND,
    UNCS_UNCONFIRMED,
    WEAVER_SUBMIT_CONFLICT,
    ApprovalDomainError,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _reset_domain():
    reset_approval_domain_for_tests()
    yield
    reset_approval_domain_for_tests()


def test_inbox_roles_cover_v2_queues():
    assert INBOX_ROLES == frozenset({"decide", "confirm", "auto", "done"})


def test_list_inbox_filters_by_role():
    svc = get_approval_domain()
    decide = svc.list_inbox(role="decide")
    confirm = svc.list_inbox(role="confirm")
    assert all(item["queue"] == "decide" for item in decide["items"])
    assert all(item["queue"] == "confirm" for item in confirm["items"])
    assert decide["items"]
    assert confirm["items"]


def test_case_not_found():
    with pytest.raises(ApprovalDomainError) as ei:
        get_approval_domain().get_case("case_missing")
    assert ei.value.code == CASE_NOT_FOUND
    assert ei.value.http_status == 404


def test_review_run_returns_pending_then_pollable():
    svc = get_approval_domain()
    started = svc.start_review_run("case_bx_11842")
    assert started["status"] == "pending"
    assert started["run_id"].startswith("rr_")
    polled = svc.get_review_run("case_bx_11842", started["run_id"])
    assert polled["status"] == "pending"
    advanced = svc.advance_review_run(started["run_id"])
    assert advanced["status"] == "succeeded"
    assert advanced["review_content"]["sug_action"] == "approve"


def test_writeback_pending_shape():
    svc = get_approval_domain()
    started = svc.start_writeback(
        "case_bx_11842",
        changes=[{"field_key": "amount", "new_value": "3250.00", "source": "ocr_accepted"}],
    )
    assert started == {"writeback_id": "wb_01", "status": "pending"}
    polled = svc.get_writeback("case_bx_11842", "wb_01")
    assert polled["status"] == "pending"


def test_adopt_blocks_on_unconfirmed_uncs():
    with pytest.raises(ApprovalDomainError) as ei:
        get_approval_domain().adopt("case_bx_uncs", action="approve")
    assert ei.value.code == UNCS_UNCONFIRMED
    assert ei.value.http_status == 409


def test_adopt_succeeds_when_uncs_acked():
    result = get_approval_domain().adopt(
        "case_bx_uncs",
        action="approve",
        uncs_acked=["u1", "u2"],
        idempotency_key="case_bx_uncs:node:user:adopt:v1",
    )
    assert result["ok"] is True
    assert result["submit"]["ok"] is True


def test_submit_idempotent_replay_and_conflict():
    svc = get_approval_domain()
    key = "case_bx_conflict:node:user:submit:v1"
    replay = svc.submit("case_bx_conflict", action="approve", idempotency_key=key)
    assert replay["ok"] is True
    with pytest.raises(ApprovalDomainError) as ei:
        svc.submit(
            "case_bx_conflict",
            action="approve",
            idempotency_key="case_bx_conflict:node:user:submit:other",
        )
    assert ei.value.code == WEAVER_SUBMIT_CONFLICT


def test_sample_returns_pending():
    started = get_approval_domain().sample(
        "case_bx_auto",
        verdict="bad",
        note="金额线误判",
        recall_same_type=True,
    )
    assert started["status"] == "pending"
    assert started["verdict"] == "bad"
    assert started["sample_id"].startswith("sp_")


def test_fresh_service_instance_is_isolated():
    a = ApprovalDomainService()
    b = ApprovalDomainService()
    a.start_review_run("case_bx_11842")
    assert a.list_inbox(role="confirm")["items"]
    # 独立实例互不影响 run 表
    with pytest.raises(ApprovalDomainError):
        b.get_review_run("case_bx_11842", "rr_01")


def test_update_radius_and_open_authorized():
    svc = get_approval_domain()
    updated = svc.update_radius(max_amount=800)
    assert updated["radius"]["max_amount"] == 800
    assert svc.get_post_me()["radius"]["max_amount"] == 800
    opened = svc.open_authorized("case_bx_11842")
    assert "url" in opened and opened["url"]


def test_batch_and_governance_helpers():
    svc = get_approval_domain()
    batch = svc.batch_manual(["case_bx_auto"], reason="抽查回退")
    assert batch["succeeded"] == 1
    pref = svc.set_preferences("case_bx_11842", pref="按发票采信")
    assert pref["preference_id"].startswith("pref_")
    recall = svc.recall("case_bx_11842", note="误判")
    assert recall["ok"] is True
    rules = svc.rule_suggestions("case_bx_11842", suggestion="调高金额线")
    assert rules["status"] == "pending_review"
    att = svc.get_attachment("case_bx_11842", "att_1")
    assert att["bytes_available"] is False
