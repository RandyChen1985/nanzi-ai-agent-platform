"""自定义工作台（Workbench）后端深度 Review 修复回归测试。"""

from __future__ import annotations

import os
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.workbench_conversation_service import conversation_items_from_rows
from app.services.workbench_home_service import (
    _count_month_tokens,
    _enrich_scenario_user,
    _load_scenarios,
    _load_tasks,
    _next_scheduled,
    _safe_load,
)
from app.services.workbench_layout_service import (
    WorkbenchLayoutValidationError,
    validate_safe_url,
)
from app.services.workbench_personal_state_service import (
    PERSONAL_LAYOUT_WIDGETS_CACHE_TTL_SECONDS,
    _layout_widgets_cache_key,
    invalidate_personal_widget_layout_cache,
)
from app.services.workbench_team_recent_service import _safe_space_root

pytestmark = pytest.mark.no_infrastructure


def test_personal_layout_cache_ttl_is_short_lived():
    assert PERSONAL_LAYOUT_WIDGETS_CACHE_TTL_SECONDS <= 600


@pytest.mark.asyncio
async def test_invalidate_personal_widget_layout_cache_deletes_key():
    deleted = []

    class _FakeRedis:
        async def delete(self, key):
            deleted.append(key)

    await invalidate_personal_widget_layout_cache(_FakeRedis(), 42)
    assert deleted == [_layout_widgets_cache_key(42)]
    assert deleted == ["agent:workbench:personal:layout-widgets:42"]


@pytest.mark.asyncio
async def test_safe_load_wraps_db_queries_in_savepoint():
    entered = []
    exited = []

    class _Nested:
        async def __aenter__(self):
            entered.append(True)
            return self

        async def __aexit__(self, exc_type, exc, tb):
            exited.append(exc_type is not None)
            return False

    class _FakeDb:
        def begin_nested(self):
            return _Nested()

    async def _boom():
        raise RuntimeError("pg syntax error")

    value, status = await _safe_load("broken", _boom, db=_FakeDb())
    assert value == []
    assert status == "error"
    assert entered == [True]
    assert exited == [True]


@pytest.mark.asyncio
async def test_safe_load_skips_savepoint_for_async_mock_db():
    value, status = await _safe_load("mocked", lambda: ["ok"], db=AsyncMock())
    assert value == ["ok"]
    assert status == "ok"


@pytest.mark.asyncio
async def test_enrich_scenario_user_queries_permission_service_and_keeps_sync_loader(monkeypatch):
    from app.services import permission_service

    class _FakePerm:
        def __init__(self, _db):
            pass

        async def get_user_menu_codes(self, user_id):
            assert user_id == 7
            return ["menu:ai_chat"]

    monkeypatch.setattr(permission_service, "PermissionService", _FakePerm)
    enriched = await _enrich_scenario_user(
        SimpleNamespace(), user_id=7, user={"user_id": "7", "role": "user"}
    )
    items = _load_scenarios(enriched)
    assert isinstance(items, list)
    assert len(items) > 0


@pytest.mark.asyncio
async def test_load_tasks_handles_null_timestamps_and_hides_paused_next_run():
    paused_row = SimpleNamespace(
        id=1,
        name="已暂停任务",
        status=0,
        config={},
        last_run_at=None,
        updated_at=None,
        created_at=None,
        last_run_id=None,
        next_run_at=datetime(2026, 1, 1, 8, 0, 0),
    )
    active_row = SimpleNamespace(
        id=2,
        name="运行中任务",
        status=1,
        config={},
        last_run_at=None,
        updated_at=datetime(2026, 12, 28, 10, 0, 0),
        created_at=None,
        last_run_id=None,
        next_run_at=datetime(2026, 12, 29, 9, 0, 0),
    )

    class _FakeDb:
        async def execute(self, _stmt):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [paused_row, active_row]))

    items = await _load_tasks(_FakeDb(), 10, {})
    assert items[0]["occurred_at"] == ""
    assert items[0]["next_run_at"] is None
    assert items[1]["next_run_at"] == "2026-12-29T09:00:00"
    nxt = _next_scheduled(items)
    assert nxt is not None and nxt["id"] == "task:2"


def test_next_scheduled_ignores_stopped_items():
    items = [
        {"id": "task:1", "status": "stopped", "next_run_at": "2026-01-01T00:00:00"},
        {"id": "task:2", "status": "scheduled", "next_run_at": "2026-12-30T00:00:00"},
    ]
    nxt = _next_scheduled(items)
    assert nxt is not None and nxt["id"] == "task:2"


@pytest.mark.asyncio
async def test_count_month_tokens_short_circuits_on_empty_username():
    db = SimpleNamespace(execute=AsyncMock())
    total = await _count_month_tokens(db, {"user_name": "   "}, datetime(2026, 12, 28))
    assert total == 0
    db.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://:80/test",
        "https://user:pass@example.com/page",
        "https://example.com:99999/page",
        "https://example.com:notaport/page",
    ],
)
def test_validate_safe_url_rejects_malformed_external_urls(bad_url):
    with pytest.raises(WorkbenchLayoutValidationError):
        validate_safe_url(bad_url)


def test_conversation_items_fallback_to_agent_display_name_snapshot():
    row = SimpleNamespace(
        id=99,
        conversation_id="conv-1",
        agent_id="deleted-agent",
        agent_display_name="已下架财务助手",
        agent_name="finance_bot",
        query="查看本月营收",
        created_at=datetime(2026, 12, 28, 9, 0, 0),
        status="success",
    )
    items = conversation_items_from_rows([row], identity_map={})
    assert len(items) == 1
    assert items[0]["subtitle"] == "已下架财务助手"


def test_safe_space_root_rejects_multi_segment_slug(tmp_path):
    space_dir = tmp_path / "teamA" / "sub"
    space_dir.mkdir(parents=True)
    assert _safe_space_root(str(tmp_path), "teamA") == os.path.abspath(str(tmp_path / "teamA"))
    assert _safe_space_root(str(tmp_path), "teamA/sub") is None
    assert _safe_space_root(str(tmp_path), "..") is None
    assert _safe_space_root(str(tmp_path), "teamA\\sub") is None


def test_report_metrics_and_template_delete_static_guards():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    layout_src = (root / "app/services/workbench_layout_service.py").read_text(encoding="utf-8")
    assert "restrict_user_id=None" not in layout_src
    assert "restrict_user_id=user_id" in layout_src

    endpoint_src = (root / "app/api/portal/endpoints/workbench.py").read_text(encoding="utf-8")
    assert "le=9223372036854775807" in endpoint_src
    assert "run_deferred_personal_actions_now" in endpoint_src
    delete_fn_src = endpoint_src.split("async def delete_workbench_template", 1)[1].split("@router.", 1)[0]
    assert "WorkbenchLayoutConflictError" in delete_fn_src
    assert "HTTP_409_CONFLICT" in delete_fn_src
