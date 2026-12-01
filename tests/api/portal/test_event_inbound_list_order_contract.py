"""入站列表按最近活动（updated_at）倒序，便于同单再请求后浮到前面。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

_PORTAL = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "api"
    / "portal"
    / "endpoints"
    / "event_ingress.py"
)


def test_inbound_list_orders_by_updated_at_desc():
    src = _PORTAL.read_text(encoding="utf-8")
    assert "list_inbound_events" in src
    assert "InboundEvent.updated_at.desc()" in src
    # 不得再只按首次入站时间排，否则幂等复用看不出「刚动过」
    chunk_start = src.index("async def list_inbound_events")
    chunk = src[chunk_start : src.index("\nasync def ", chunk_start + 1)]
    assert "order_by(InboundEvent.updated_at.desc())" in chunk
    assert "order_by(InboundEvent.created_at.desc())" not in chunk
