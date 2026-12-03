"""查结局必须只读：不得 kick / reclaim（一次入站一次执行）。"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]


def test_get_event_outcome_is_read_only_no_kick():
    text = (ROOT / "app/api/v1/endpoints/event_ingest.py").read_text(encoding="utf-8")
    # 轮询路径禁止触发补队 / 回收
    assert "kick_travel_review_dispatch" not in text
    assert "kick_travel_expense_dispatch" not in text
    assert "reclaim_stale_travel_dispatch" not in text
    assert "查结局只读" in text or "只读" in text


def test_expense_kick_helper_still_exists_for_admin_paths():
    """管理端 / inbox 仍可显式 kick；只是不得挂在查结局上。"""
    from app.services.approval import travel_expense_events as tee

    assert callable(tee.kick_travel_expense_dispatch)
    assert tee.TRAVEL_EXPENSE_SOURCE_KEY == "approval-travel-expense-review"
    assert tee.TRAVEL_EXPENSE_EVENT_TYPE == "approval.travel_expense_review"
