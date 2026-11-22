"""应用中心 catalog 变更审计服务。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.app_center.audit_service import AppCenterAuditService

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_log_skips_empty_app_id():
    ok = await AppCenterAuditService.log(app_id="  ", action="listing", user={"user_id": 1})
    assert ok is False


@pytest.mark.asyncio
async def test_log_writes_row_and_commits():
    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.add = MagicMock()
    session.commit = AsyncMock()

    with patch(
        "app.services.app_center.audit_service.AsyncSessionLocal",
        return_value=session,
    ):
        ok = await AppCenterAuditService.log(
            app_id="expense",
            action="runtime",
            user={"user_id": 7, "user_name": "admin"},
            detail={"before": True, "after": False},
        )
    assert ok is True
    session.add.assert_called_once()
    row = session.add.call_args[0][0]
    assert row.app_id == "expense"
    assert row.action == "runtime"
    assert row.user_id == 7
    assert row.user_name == "admin"
    assert row.detail == {"before": True, "after": False}
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_log_failure_returns_false_without_raise():
    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.add = MagicMock()
    session.commit = AsyncMock(side_effect=RuntimeError("db down"))

    with patch(
        "app.services.app_center.audit_service.AsyncSessionLocal",
        return_value=session,
    ):
        ok = await AppCenterAuditService.log(
            app_id="expense",
            action="listing",
            user={"user_id": 1},
        )
    assert ok is False


@pytest.mark.asyncio
async def test_list_recent_maps_rows():
    created = MagicMock()
    created.isoformat = MagicMock(return_value="2026-11-20 12:00:00")
    row = MagicMock(
        id=9,
        app_id="expense",
        action="binding",
        user_id=3,
        user_name="ops",
        status_code=200,
        detail={"before": None, "after": "agent-1"},
        created_at=created,
    )
    result = MagicMock()
    result.scalars.return_value.all.return_value = [row]
    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.execute = AsyncMock(return_value=result)

    with patch(
        "app.services.app_center.audit_service.AsyncSessionLocal",
        return_value=session,
    ):
        items = await AppCenterAuditService.list_recent(app_id="expense", limit=10)
    assert len(items) == 1
    assert items[0]["id"] == 9
    assert items[0]["app_id"] == "expense"
    assert items[0]["action"] == "binding"
    assert items[0]["created_at"] == "2026-11-20 12:00:00"
