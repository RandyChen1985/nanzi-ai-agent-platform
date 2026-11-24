"""Phase 2：执行历史列表 + 外链 ticket 闭环（无基础设施）。"""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.app_execution import AppExecution
from app.services.app_center.catalog import AppRecord, reset_registry_for_tests
from app.services.app_center.catalog_store import list_executions_for_user
from app.services.app_center.external_ticket import (
    TICKET_TTL_SECONDS,
    AppCenterExternalTicketService,
    append_ticket_query,
    assert_external_app_launchable,
)
from app.services.app_center.runtime import AppCenterGateError

pytestmark = pytest.mark.no_infrastructure


class FakeRedis:
    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.expires: dict[str, int] = {}

    async def set(self, key, value, ex=None):
        self.strings[key] = value if isinstance(value, str) else value.decode()
        if ex is not None:
            self.expires[key] = int(ex)
        return True

    async def get(self, key):
        return self.strings.get(key)

    async def getdel(self, key):
        return self.strings.pop(key, None)

    async def delete(self, *keys):
        n = 0
        for key in keys:
            if key in self.strings:
                del self.strings[key]
                n += 1
        return n


def _user(**extra):
    base = {"user_id": 7, "permissions": ["element:app_center:open"]}
    base.update(extra)
    return base


def _external_record(**kwargs):
    base = dict(
        app_id="crm",
        name="CRM",
        path="/external/crm",
        runtime_enabled=True,
        listing_status="published",
        app_type="external",
        external_url="https://crm.example.com/entry",
    )
    base.update(kwargs)
    return AppRecord(**base)


@pytest.fixture(autouse=True)
def _restore():
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


def test_append_ticket_query_merges_existing():
    url = append_ticket_query("https://crm.example.com/app?foo=1", "apt_test")
    assert "ticket=apt_test" in url
    assert "foo=1" in url


def test_assert_external_rejects_non_external():
    rec = _external_record(app_type="internal", external_url=None)
    with pytest.raises(AppCenterGateError) as ei:
        assert_external_app_launchable(_user(), rec)
    assert ei.value.code == "not_external"


@pytest.mark.asyncio
async def test_external_ticket_roundtrip(monkeypatch):
    redis = FakeRedis()

    async def _redis():
        return redis

    monkeypatch.setattr("app.core.redis.get_redis", _redis)
    rec = _external_record()
    created = await AppCenterExternalTicketService.create_launch_ticket(_user(), rec)
    assert created["ticket"].startswith("apt_")
    assert created["expires_in"] == TICKET_TTL_SECONDS
    assert "ticket=" in created["launch_url"]
    ticket_key = f"app_center:ticket:{created['ticket']}"
    assert ticket_key in redis.strings

    exchanged = await AppCenterExternalTicketService.exchange_ticket(created["ticket"])
    assert exchanged["user_id"] == 7
    assert exchanged["app_id"] == "crm"
    assert exchanged["access_token"].startswith("act_")
    assert ticket_key not in redis.strings
    access_key = f"app_center:access:{exchanged['access_token']}"
    assert access_key in redis.strings

    with pytest.raises(ValueError, match="already used"):
        await AppCenterExternalTicketService.exchange_ticket(created["ticket"])

    resolved = await AppCenterExternalTicketService.resolve_access_token(
        exchanged["access_token"]
    )
    assert resolved is not None
    assert resolved["user_id"] == 7
    assert resolved["app_id"] == "crm"
    assert await AppCenterExternalTicketService.resolve_access_token("act_missing") is None
    assert await AppCenterExternalTicketService.revoke_access_token(exchanged["access_token"])
    assert (
        await AppCenterExternalTicketService.resolve_access_token(exchanged["access_token"])
        is None
    )


@pytest.mark.asyncio
async def test_execution_list_filters_by_user():
    now = datetime(2026, 11, 22, 12, 0, 0)
    rows = [
        AppExecution(
            execution_id="tr-a",
            app_id="expense",
            agent_id="agt-1",
            user_id=7,
            status="success",
            created_at=now,
            finished_at=now,
        ),
        AppExecution(
            execution_id="tr-b",
            app_id="expense",
            agent_id="agt-1",
            user_id=9,
            status="success",
            created_at=now,
            finished_at=now,
        ),
    ]
    result = MagicMock()
    result.scalars.return_value.all.return_value = [rows[0]]
    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.execute = AsyncMock(return_value=result)

    with patch("app.core.orm.AsyncSessionLocal", return_value=session):
        items = await list_executions_for_user(
            user_id=7,
            app_id="expense",
            limit=10,
            only_user_id=7,
        )
    assert len(items) == 1
    assert items[0]["execution_id"] == "tr-a"
    assert "prompt_hash" not in items[0]
    assert items[0]["agent_id"] == "agt-1"