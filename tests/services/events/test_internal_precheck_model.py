"""入站事件内部预审列 ORM 契约（不连库）。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_inbound_event_has_internal_precheck_columns():
    from app.models.event_ingress import InboundEvent

    table = InboundEvent.__table__
    for name in (
        "producer_user_id",
        "executor_user_id",
        "task_uuid",
        "request_key",
        "source_task_key",
        "request_payload_hash",
        "review_generation",
    ):
        assert name in table.c

    names = {c.name for c in table.constraints if c.name}
    assert "uk_inbound_event_producer_request" in names
    assert "uk_inbound_event_source_external" in names