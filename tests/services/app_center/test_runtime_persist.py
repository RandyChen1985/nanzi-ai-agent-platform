"""应用中心运行停用持久化（system_configs）。"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.services.app_center.catalog import (
    RUNTIME_CONFIG_KEY,
    get_app_record,
    persist_runtime_enabled,
    reset_registry_for_tests,
    set_runtime_enabled,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _restore_registry(monkeypatch):
    monkeypatch.delenv("APP_CENTER_EXPENSE_AGENT_ID", raising=False)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_EXPENSE_AGENT_ID",
        None,
        raising=False,
    )
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


@pytest.mark.asyncio
async def test_persist_runtime_enabled_writes_system_config():
    mock_set = AsyncMock()
    with patch(
        "app.services.config_service.ConfigService.set_config",
        new=mock_set,
    ), patch(
        "app.services.app_center.catalog_store.update_runtime_enabled",
        new=AsyncMock(
            side_effect=lambda app_id, enabled: set_runtime_enabled(app_id, enabled)
        ),
    ):
        record = await persist_runtime_enabled(
            "expense",
            False,
            changed_by="pytest",
        )
    assert record is not None
    assert record.runtime_enabled is False
    assert get_app_record("expense").runtime_enabled is False
    mock_set.assert_awaited_once()
    args, kwargs = mock_set.await_args
    assert args[0] == RUNTIME_CONFIG_KEY
    payload = json.loads(args[1])
    assert payload["expense"] is False
    assert kwargs.get("category") == "app_center"
    assert kwargs.get("changed_by") == "pytest"


@pytest.mark.asyncio
async def test_persist_unknown_app_returns_none():
    mock_set = AsyncMock()
    with patch(
        "app.services.config_service.ConfigService.set_config",
        new=mock_set,
    ):
        record = await persist_runtime_enabled("no-such", False)
    assert record is None
    mock_set.assert_not_awaited()


def test_set_runtime_enabled_unknown_returns_none():
    assert set_runtime_enabled("ghost", False) is None
