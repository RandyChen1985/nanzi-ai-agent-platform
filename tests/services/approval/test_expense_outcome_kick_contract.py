"""查结局必须只读；kick / 回收补队口已删，回收唯一归属 dispatch worker。"""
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


def test_kick_and_reclaim_entrypoints_are_removed():
    """补队唯一归属 dispatch_worker.reclaim_stale_queued；travel/expense 不留第二口。"""
    from app.services.approval import travel_events as te
    from app.services.approval import travel_expense_events as tee

    assert not hasattr(te, "kick_travel_review_dispatch")
    assert not hasattr(te, "reclaim_stale_travel_dispatch")
    assert not hasattr(tee, "kick_travel_expense_dispatch")
    assert not hasattr(tee, "process_travel_expense_event")
    assert all(
        not name.startswith(("kick_", "process_travel_expense"))
        for name in tee.__all__
    )

    # review_runner 不得再踢队列 / 回收，只读等待
    runner_src = (
        ROOT / "app/services/approval/domain/review_runner.py"
    ).read_text(encoding="utf-8")
    assert "kick_travel_review_dispatch" not in runner_src
    assert "reclaim_stale_travel_dispatch" not in runner_src

    # worker 侧定时兜底仍在（回收唯一归属）
    from app.services.events import dispatch_worker as dw

    assert callable(dw.reclaim_stale_queued)
