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


@pytest.mark.asyncio
async def test_data_portal_home_and_saved_report_runs_always_filter_by_user_id(monkeypatch):
    from app.api.portal.endpoints import saved_reports
    from app.services.data_portal_home_service import DataPortalHomeService

    executed_sql = []

    class _FakeScalarSeq:
        def __init__(self, items):
            self._items = items

        def unique(self):
            return self

        def all(self):
            return list(self._items)

    class _FakeResult:
        def __init__(self, items=None, one=None):
            self._items = items or []
            self._one = one

        def scalars(self):
            return _FakeScalarSeq(self._items)

        def scalar_one_or_none(self):
            return self._one

    owned_report = SimpleNamespace(
        id="rpt-owned",
        title="自有报表",
        owner_user_id=7,
        owner_name="alice",
        status="active",
        shares=[],
        last_run_at=None,
        last_error=None,
    )
    responses = [
        _FakeResult([owned_report]),  # reports
        _FakeResult([]),  # prefs
        _FakeResult([]),  # runs
        _FakeResult([]),  # subscriptions
    ]

    class _RecordingDb:
        async def execute(self, stmt):
            executed_sql.append(str(stmt))
            return responses.pop(0)

    await DataPortalHomeService.build(
        _RecordingDb(), user_id=7, role_ids=[], include_conversations=False
    )
    run_sql = executed_sql[2]
    assert "portal_saved_report_runs.user_id" in run_sql

    # 即使当前用户是报表 owner，saved_reports 运行历史与详情端点也必须按 user_id 隔离
    monkeypatch.setattr(saved_reports, "_get_user_role_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        saved_reports,
        "_get_report_for_user",
        AsyncMock(return_value=owned_report),
    )

    api_sql = []

    class _ApiRecordingDb:
        async def execute(self, stmt):
            api_sql.append(str(stmt))
            return _FakeResult([], one=None)

    await saved_reports.list_saved_report_runs(
        report_id="rpt-owned",
        limit=20,
        offset=0,
        user_info={"user_id": 7},
        db=_ApiRecordingDb(),
    )
    assert "portal_saved_report_runs.user_id" in api_sql[0]

    with pytest.raises(saved_reports.HTTPException) as exc_info:
        await saved_reports.get_saved_report_run(
            report_id="rpt-owned",
            run_id=99,
            user_info={"user_id": 7},
            db=_ApiRecordingDb(),
        )
    assert exc_info.value.status_code == 404
    assert "portal_saved_report_runs.user_id" in api_sql[1]


@pytest.mark.asyncio
async def test_load_running_items_wraps_query_in_db_savepoint():
    from app.services.workbench_home_service import _load_running_items

    entered = []
    exited = []

    class _Nested:
        async def __aenter__(self):
            entered.append(True)
            return self

        async def __aexit__(self, exc_type, exc, tb):
            exited.append(exc_type is not None)
            return False

    class _BrokenDb:
        def begin_nested(self):
            return _Nested()

        async def execute(self, _stmt):
            raise RuntimeError("pg aborted")

    items, status = await _load_running_items(_BrokenDb(), 7)
    assert items == []
    assert status == "error"
    assert entered == [True]
    assert exited == [True]


@pytest.mark.parametrize(
    "bad_url",
    [
        "/s/.%09./dashboard",
        "/s/%252e%252e/dashboard",
        "/s/abc%00def",
        "https://@example.com/page",
        "https://:@example.com/page",
        "/s",
        "/s/",
        "/s/.",
        "/share",
        "/share/",
    ],
)
def test_validate_safe_url_blocks_encoded_controls_empty_userinfo_and_bare_share_prefix(bad_url):
    with pytest.raises(WorkbenchLayoutValidationError):
        validate_safe_url(bad_url, allow_internal_dashboard=False)


def test_validate_safe_url_allows_valid_share_and_dashboard_paths():
    assert validate_safe_url("/s/share-1", allow_internal_dashboard=False) == "/s/share-1"
    assert validate_safe_url("/share/share-2", allow_internal_dashboard=False) == "/share/share-2"
    assert validate_safe_url("/dashboard", allow_internal_dashboard=True) == "/dashboard"
    assert validate_safe_url("/dashboard/", allow_internal_dashboard=True) == "/dashboard/"


@pytest.mark.asyncio
async def test_nul_bytes_are_stripped_across_layout_template_and_personal_state():
    from app.services.workbench_layout_service import normalize_and_validate_layout
    from app.services.workbench_personal_state_service import (
        _legacy_milestone_fields,
        _legacy_todo_fields,
        _normalize_milestones,
        _normalize_todos,
        _validated_milestone_title,
        _validated_todo_text,
    )
    from app.services.workbench_template_service import WorkbenchTemplateService

    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v\x001",
                "name": "视图\x00名称",
                "widgets": [
                    {
                        "id": "w\x00-md",
                        "type": "markdown_note",
                        "title": "便签\x00标题",
                        "span": 4,
                        "config": {"content": "正文\x00含空字节"},
                    }
                ],
            }
        ]
    )
    view = normalized["views"][0]
    assert "\x00" not in view["id"]
    assert view["name"] == "视图名称"
    assert view["widgets"][0]["title"] == "便签标题"
    assert view["widgets"][0]["config"]["content"] == "正文含空字节"

    assert _validated_todo_text("待办\x00项") == "待办项"
    assert _validated_milestone_title("里程碑\x00A") == "里程碑A"
    assert _normalize_todos({"t1": '{"text":"a\\u0000b","done":false,"created_at":1}'})[0]["text"] == "ab"
    assert (
        _normalize_milestones(
            {"m1": '{"title":"m\\u00001","target_date":"2027-01-01","created_at":1}'}
        )[0]["title"]
        == "m1"
    )
    assert '"ab"' in _legacy_todo_fields({"items": [{"id": "t1", "text": "a\x00b"}]}, now_ms=1)[0][1]
    assert (
        '"m1"'
        in _legacy_milestone_fields(
            {"milestones": [{"id": "m1", "title": "m\x001", "target_date": "2027-01-01"}]},
            now_ms=1,
        )[0][1]
    )

    with pytest.raises(WorkbenchLayoutValidationError, match="模板名称不能为空"):
        await WorkbenchTemplateService.create_template(
            AsyncMock(), user_id=7, name="\x00   \x00", widgets=[]
        )


@pytest.mark.asyncio
async def test_personal_widget_guard_refreshes_db_or_409_when_stale_and_cache_missing(monkeypatch):
    from fastapi import HTTPException

    from app.api.portal.endpoints import workbench
    from app.services.workbench_layout_service import WorkbenchLayoutService
    from app.services.workbench_personal_state_service import _layout_version_key
    from tests.api.portal.test_workbench_personal_state_service import FakeRedis

    stale_layout = {
        "storage_ready": True,
        "_layout_state_version": (10, 1),
        "views": [{"widgets": [{"id": "w-old", "type": "notes"}]}],
    }
    fresh_layout = {
        "storage_ready": True,
        "_layout_state_version": (10, 2),
        "views": [{"widgets": [{"id": "w-new", "type": "notes"}]}],
    }

    # 场景 1：高水位已前进到 (10, 2) 但缓存已过期缺失，首次读到旧 DB 快照 -> 重读拿到最新 DB 快照 -> 404
    redis = FakeRedis()
    redis.values[_layout_version_key(7)] = "[10,2]"
    get_layout = AsyncMock(side_effect=[stale_layout, fresh_layout])
    monkeypatch.setattr(WorkbenchLayoutService, "get_layout", get_layout)

    with pytest.raises(HTTPException) as exc_404:
        await workbench._ensure_personal_widget_writable(
            object(), user_id=7, widget_id="w-old", redis=redis
        )
    assert exc_404.value.status_code == 404
    assert get_layout.await_count == 2

    # 场景 2：连续两次 DB 读取都落后于高水位且缓存仍为空 -> 409 Conflict（绝不误放行旧快照）
    redis_conflict = FakeRedis()
    redis_conflict.values[_layout_version_key(7)] = "[10,3]"
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(side_effect=[stale_layout, stale_layout]),
    )
    with pytest.raises(HTTPException) as exc_409:
        await workbench._ensure_personal_widget_writable(
            object(), user_id=7, widget_id="w-old", redis=redis_conflict
        )
    assert exc_409.value.status_code == 409

    # 场景 3：Redis 故障（unavailable）时不误报 409，降级使用 DB 快照
    class _BrokenRedis:
        def pipeline(self, transaction=True):
            raise RuntimeError("redis down")

    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=stale_layout),
    )
    widget_type = await workbench._ensure_personal_widget_writable(
        object(), user_id=7, widget_id="w-old", redis=_BrokenRedis()
    )
    assert widget_type == "notes"


@pytest.mark.asyncio
async def test_paused_failed_task_does_not_raise_attention_alert():
    paused_failed = SimpleNamespace(
        id=1,
        name="已暂停但上次失败",
        status=0,
        config={"task_metrics": {"last_status": "failed", "health_status": "error"}},
        last_run_at=datetime(2026, 12, 28, 9, 0, 0),
        updated_at=datetime(2026, 12, 28, 9, 5, 0),
        created_at=datetime(2026, 12, 20, 9, 0, 0),
        last_run_id="run-1",
        next_run_at=datetime(2026, 12, 29, 9, 0, 0),
    )
    active_failed = SimpleNamespace(
        id=2,
        name="启用中且失败",
        status=1,
        config={"task_metrics": {"last_status": "failed"}},
        last_run_at=datetime(2026, 12, 28, 9, 0, 0),
        updated_at=datetime(2026, 12, 28, 9, 5, 0),
        created_at=datetime(2026, 12, 20, 9, 0, 0),
        last_run_id="run-2",
        next_run_at=datetime(2026, 12, 29, 9, 0, 0),
    )

    class _FakeDb:
        async def execute(self, _stmt):
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: [paused_failed, active_failed])
            )

    items = await _load_tasks(_FakeDb(), 10, {})
    assert items[0]["status"] == "stopped"
    assert items[0]["needs_attention"] is False
    assert items[0]["severity"] == "info"
    assert items[0]["action"] == "open_task"
    assert items[0]["next_run_at"] is None

    assert items[1]["status"] == "failed"
    assert items[1]["needs_attention"] is True
    assert items[1]["severity"] == "critical"
    assert items[1]["action"] == "open_task_log"


def test_normalize_notifications_keeps_trace_id_and_backfills_task_id():
    from app.services.workbench_home_service import normalize_notifications

    items = normalize_notifications(
        [
            SimpleNamespace(
                id=101,
                title="定时任务执行失败",
                notification_type="task_failed",
                resource_type="scheduled_task",
                resource_id=88,
                level="error",
                is_read=False,
                read_at=None,
                created_at=datetime(2026, 12, 28, 12, 0, 0),
                payload={"trace_id": "trace-abc-123"},
            )
        ]
    )
    assert len(items) == 1
    assert items[0]["target"] == {"trace_id": "trace-abc-123", "task_id": "88"}


def test_team_recent_selected_space_is_not_starved_by_many_large_other_spaces(
    tmp_path, monkeypatch
):
    from app.services import workbench_team_recent_service as svc

    now = 1_800_000_000.0
    spaces = []
    for idx in range(10):
        slug = f"other_{idx}"
        (tmp_path / slug).mkdir()
        for f_idx in range(20):
            path = tmp_path / slug / f"f_{f_idx}.md"
            path.write_text("x", encoding="utf-8")
            os.utime(path, (now - f_idx, now - f_idx))
        spaces.append({"id": f"sp-other-{idx}", "name": f"其他空间{idx}", "slug": slug})

    (tmp_path / "target").mkdir()
    for f_idx in range(30):
        path = tmp_path / "target" / f"t_{f_idx}.md"
        path.write_text("x", encoding="utf-8")
        os.utime(path, (now - f_idx, now - f_idx))
    spaces.append({"id": "sp-target", "name": "目标空间", "slug": "target"})

    monkeypatch.setattr(svc, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(svc, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(svc, "team_path_permission", lambda *_args: "read")

    items, counts, truncated, matched_total = svc.collect_recent_team_files(
        spaces,
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=50,
        space_id="sp-target",
        max_nodes=40,
    )
    assert len(items) == 30
    assert matched_total == 30
    assert counts["sp-target"] == 30
    assert truncated is False


@pytest.mark.asyncio
async def test_fetch_report_metrics_computes_full_column_stats_when_rows_truncated():
    from app.services.workbench_layout_service import WorkbenchLayoutService

    report = SimpleNamespace(
        id="rpt-big",
        title="超30行报表",
        data_source="mysql_bi",
        owner_user_id=7,
        status="active",
        shares=[],
    )
    raw_rows = [
        {
            "day": f"D{i + 1}",
            "amount": f"¥{i + 1},000" if i % 2 == 0 else float(i + 1) * 1000,
            "flag": True,
        }
        for i in range(45)
    ]
    run = SimpleNamespace(
        id=501,
        report_id="rpt-big",
        user_id=7,
        data_source="mysql_bi",
        dataset_name="sales",
        row_count=45,
        started_at=datetime(2026, 12, 28, 8, 0, 0),
        finished_at=datetime(2026, 12, 28, 8, 0, 3),
        result_snapshot={
            "columns": ["day", "amount", "flag"],
            "column_labels": {"day": "日期", "amount": "金额", "flag": "标记"},
            "rows": raw_rows,
        },
    )

    class _FakeRes:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return SimpleNamespace(all=lambda: self._rows)

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_FakeRes([report]), _FakeRes([run])])

    result = await WorkbenchLayoutService.fetch_report_metrics(
        db, user_id=7, role_ids=[], report_ids=["rpt-big"]
    )
    snap = result["rpt-big"]
    assert snap["status"] == "ok"
    assert snap["row_count"] == 45
    assert len(snap["rows"]) == 30
    assert snap["rows_truncated"] is True

    amount_stats = snap["column_stats"]["amount"]
    assert amount_stats["count"] == 45
    assert amount_stats["first"] == 1000.0
    assert amount_stats["last"] == 45000.0
    assert amount_stats["sum"] == sum((i + 1) * 1000.0 for i in range(45))
    assert amount_stats["avg"] == pytest.approx(amount_stats["sum"] / 45)
    assert amount_stats["first_raw"] == "¥1,000"
    assert amount_stats["last_raw"] == "¥45,000"
    assert amount_stats["head_values"] == [(i + 1) * 1000.0 for i in range(12)]
    assert amount_stats["tail_values"] == [(i + 1) * 1000.0 for i in range(33, 45)]

    # bool 值不被解析为数值
    flag_stats = snap["column_stats"]["flag"]
    assert flag_stats["count"] == 0
    assert flag_stats["sum"] is None
    assert flag_stats["head_values"] == []


@pytest.mark.asyncio
async def test_list_tasks_mine_only_and_bool_int_bounds_and_scenario_menu_alignment(monkeypatch):
    from app.api.v1.endpoints import tasks as tasks_api
    from app.services.workbench_layout_service import _safe_bounded_int
    from app.services.workbench_personal_state_service import _legacy_bounded_int

    captured = []

    async def _fake_list_tasks(db, user_id, is_admin):
        captured.append((user_id, is_admin))
        return []

    monkeypatch.setattr(tasks_api.TaskCenterService, "list_tasks", _fake_list_tasks)
    await tasks_api.list_tasks(
        mine_only=True,
        user_info={"user_id": 1, "role": "admin"},
        db=AsyncMock(),
    )
    await tasks_api.list_tasks(
        mine_only=False,
        user_info={"user_id": 1, "role": "admin"},
        db=AsyncMock(),
    )
    assert captured == [(1, False), (1, True)]

    assert _safe_bounded_int(True, 7, 3, 15) == 7
    assert _safe_bounded_int(False, 7, 3, 15) == 7
    assert _legacy_bounded_int(True, 25, 5, 90) == 25
    assert _legacy_bounded_int(False, 25, 5, 90) == 25

    assert _load_scenarios({"role": "user", "permissions": {"menus": ["menu:agent_management"]}}) == []
    assert len(_load_scenarios({"role": "user", "permissions": {"menus": ["menu:ai_chat"]}})) > 0
    assert len(_load_scenarios({"role": "admin"})) > 0


@pytest.mark.asyncio
async def test_analyze_saved_report_always_filters_runs_by_current_user(monkeypatch):
    from app.api.portal.endpoints import saved_reports
    from app.services import saved_report_analysis_service

    owned_report = SimpleNamespace(
        id="rpt-rls",
        title="按区域隔离报表",
        description="",
        original_query="查销售额",
        sql_content="SELECT 1",
        data_source="mysql_bi",
        dataset_id=None,
        owner_user_id=7,
        owner_name="alice",
        status="active",
        shares=[],
        column_meta=None,
        last_run_at=None,
        last_error=None,
    )
    fake_item = SimpleNamespace(
        id="rpt-rls",
        title="按区域隔离报表",
        original_query="查销售额",
        sql_content="SELECT 1",
        dataset_id=None,
    )

    monkeypatch.setattr(saved_reports, "_get_user_role_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(saved_reports, "_get_report_for_user", AsyncMock(return_value=owned_report))
    monkeypatch.setattr(saved_reports, "_report_row_to_item", lambda *_a, **_kw: fake_item)
    analyze_mock = AsyncMock(side_effect=AssertionError("越权路径不应执行分析"))
    monkeypatch.setattr(
        saved_report_analysis_service,
        "analyze_saved_report_result",
        analyze_mock,
    )

    executed_sql = []

    class _FakeResult:
        def scalar_one_or_none(self):
            return None

    class _RecordingDb:
        async def execute(self, stmt):
            executed_sql.append(str(stmt))
            return _FakeResult()

        async def flush(self):
            raise AssertionError("越权路径不应 flush 写回 analysis_snapshot")

    # 场景 1：显式指定他人 run_id -> SQL 必须包含 user_id 条件，未命中返回 404
    with pytest.raises(saved_reports.HTTPException) as exc_404:
        await saved_reports.analyze_saved_report(
            report_id="rpt-rls",
            body=saved_reports.AnalyzeReportRequest(run_id=888),
            conversation_id=None,
            user_info={"user_id": 7},
            db=_RecordingDb(),
        )
    assert exc_404.value.status_code == 404
    assert "portal_saved_report_runs.user_id" in executed_sql[0]

    # 场景 2：未传 run_id 回退查最新成功运行 -> SQL 必须包含 user_id 条件，未命中返回 400
    with pytest.raises(saved_reports.HTTPException) as exc_400:
        await saved_reports.analyze_saved_report(
            report_id="rpt-rls",
            body=saved_reports.AnalyzeReportRequest(),
            conversation_id=None,
            user_info={"user_id": 7},
            db=_RecordingDb(),
        )
    assert exc_400.value.status_code == 400
    assert "portal_saved_report_runs.user_id" in executed_sql[1]
    assert analyze_mock.await_count == 0


@pytest.mark.asyncio
async def test_personal_widget_guard_rolls_back_refreshes_and_blocks_retry_unavailable(
    monkeypatch,
):
    from fastapi import HTTPException

    from app.api.portal.endpoints import workbench
    from app.services.workbench_layout_service import WorkbenchLayoutService
    from app.services.workbench_personal_state_service import _layout_version_key
    from tests.api.portal.test_workbench_personal_state_service import FakeRedis

    # 1) 验证 get_layout(refresh=True) 附加 populate_existing=True，refresh=False 不附加
    captured_stmts = []

    class _Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class _StmtRecordingDb:
        def begin_nested(self):
            return _Nested()

        async def execute(self, stmt):
            captured_stmts.append(stmt)
            return SimpleNamespace(scalar_one_or_none=lambda: None)

    await WorkbenchLayoutService.get_layout(_StmtRecordingDb(), user_id=7, refresh=False)
    await WorkbenchLayoutService.get_layout(_StmtRecordingDb(), user_id=7, refresh=True)
    assert captured_stmts[0].get_execution_options().get("populate_existing") is not True
    assert captured_stmts[1].get_execution_options().get("populate_existing") is True

    stale_layout = {
        "storage_ready": True,
        "_layout_state_version": (10, 1),
        "views": [{"widgets": [{"id": "w-old", "type": "notes"}]}],
    }
    fresh_layout = {
        "storage_ready": True,
        "_layout_state_version": (10, 2),
        "views": [{"widgets": [{"id": "w-new", "type": "notes"}]}],
    }

    # 2) stale 且缓存缺失 -> 先 await db.rollback() 再以 refresh=True 二次回源 DB
    events = []

    class _RollbackDb:
        async def rollback(self):
            events.append("rollback")

    async def _recording_get_layout(db, *, user_id, include_state_version=False, refresh=False):
        events.append(("get_layout", refresh))
        return fresh_layout if refresh else stale_layout

    redis = FakeRedis()
    redis.values[_layout_version_key(7)] = "[10,2]"
    monkeypatch.setattr(WorkbenchLayoutService, "get_layout", _recording_get_layout)

    with pytest.raises(HTTPException) as exc_404:
        await workbench._ensure_personal_widget_writable(
            _RollbackDb(), user_id=7, widget_id="w-old", redis=redis
        )
    assert exc_404.value.status_code == 404
    assert events == [("get_layout", False), "rollback", ("get_layout", True)]

    # 3) 兼容单测中只接收 2 个原关键字参数的 get_layout mock（不传 refresh 不报 TypeError）
    legacy_calls = []

    async def _legacy_sig_get_layout(db, *, user_id, include_state_version=False):
        legacy_calls.append((user_id, include_state_version))
        return stale_layout if len(legacy_calls) == 1 else fresh_layout

    redis_legacy = FakeRedis()
    redis_legacy.values[_layout_version_key(7)] = "[10,2]"
    monkeypatch.setattr(WorkbenchLayoutService, "get_layout", _legacy_sig_get_layout)

    with pytest.raises(HTTPException) as exc_legacy_404:
        await workbench._ensure_personal_widget_writable(
            object(), user_id=7, widget_id="w-old", redis=redis_legacy
        )
    assert exc_legacy_404.value.status_code == 404
    assert legacy_calls == [(7, True), (7, True)]

    # 4) 首次写缓存 stale，二次回填时 Redis 瞬断（unavailable）-> 必须报 503，不得放行旧快照
    cache_statuses = iter(["stale", "unavailable"])

    async def _fake_cache_with_status(*_args, **_kwargs):
        return next(cache_statuses)

    monkeypatch.setattr(
        workbench, "cache_personal_widget_layout_types_with_status", _fake_cache_with_status
    )
    monkeypatch.setattr(
        workbench,
        "get_cached_personal_widget_layout_snapshot",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(side_effect=[stale_layout, stale_layout]),
    )

    with pytest.raises(HTTPException) as exc_503:
        await workbench._ensure_personal_widget_writable(
            _RollbackDb(), user_id=7, widget_id="w-old", redis=object()
        )
    assert exc_503.value.status_code == 503


@pytest.mark.asyncio
async def test_to_number_column_stats_edge_cases_and_stats_truncated():
    import json
    from decimal import Decimal

    from app.services.workbench_layout_service import (
        WorkbenchLayoutService,
        _compute_column_stats,
        _to_number,
    )

    # PEP 515 下划线字符串不得被误解析为数字
    assert _to_number("2026_01") is None
    assert _to_number("10_01") is None
    assert _to_number("1_000") is None
    assert _to_number("¥1,000.5") == 1000.5
    assert _to_number(Decimal("12.5")) == 12.5

    # 非 dict 行元素防御 + first_raw / last_raw JSON 安全清洗
    mixed_rows = [
        None,
        "not-a-dict",
        {"code": "2026_01", "val": float("nan"), "dec": Decimal("NaN")},
        {"code": "10_01", "val": 100, "dec": Decimal("25.5")},
        123,
        {"code": "2026_02", "val": float("inf"), "dec": Decimal("Infinity")},
    ]
    stats = _compute_column_stats(mixed_rows, ["code", "val", "dec"])
    assert stats["code"]["count"] == 0
    assert stats["code"]["first"] is None
    assert stats["code"]["first_raw"] == "2026_01"
    assert stats["code"]["last_raw"] == "2026_02"
    assert stats["val"]["count"] == 1
    assert stats["val"]["sum"] == 100.0
    assert stats["val"]["first_raw"] is None
    assert stats["val"]["last_raw"] is None
    assert stats["dec"]["count"] == 1
    assert stats["dec"]["first_raw"] is None
    assert stats["dec"]["last_raw"] is None
    # 有限 Decimal 在 first_raw / last_raw 中转为 float 且可严格 JSON 序列化
    finite_stats = _compute_column_stats(
        [{"dec": Decimal("12.25")}, {"dec": Decimal("30.5")}], ["dec"]
    )
    assert finite_stats["dec"]["first_raw"] == 12.25
    assert finite_stats["dec"]["last_raw"] == 30.5
    json.dumps(stats, allow_nan=False)
    json.dumps(finite_stats, allow_nan=False)

    # fetch_report_metrics 在真实总行数 > 200 行快照上限时返回 snapshot_row_count 与 stats_truncated=True
    report = SimpleNamespace(
        id="rpt-cap",
        title="超200行报表",
        data_source="mysql_bi",
        owner_user_id=7,
        status="active",
        shares=[],
    )
    run_truncated = SimpleNamespace(
        id=601,
        report_id="rpt-cap",
        user_id=7,
        data_source="mysql_bi",
        dataset_name="sales",
        row_count=350,
        started_at=datetime(2026, 12, 28, 8, 0, 0),
        finished_at=datetime(2026, 12, 28, 8, 0, 3),
        result_snapshot={
            "columns": ["amount"],
            "rows": [{"amount": i + 1} for i in range(200)],
        },
    )

    class _FakeRes:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return SimpleNamespace(all=lambda: self._rows)

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_FakeRes([report]), _FakeRes([run_truncated])])
    result = await WorkbenchLayoutService.fetch_report_metrics(
        db, user_id=7, role_ids=[], report_ids=["rpt-cap"]
    )
    snap = result["rpt-cap"]
    assert snap["row_count"] == 350
    assert snap["snapshot_row_count"] == 200
    assert snap["rows_truncated"] is True
    assert snap["stats_truncated"] is True


@pytest.mark.asyncio
async def test_list_tasks_mine_only_returns_empty_when_user_id_missing(monkeypatch):
    from app.api.v1.endpoints import tasks as tasks_api

    service_mock = AsyncMock(side_effect=AssertionError("user_id 缺失且 mine_only=True 时不应查库"))
    monkeypatch.setattr(tasks_api.TaskCenterService, "list_tasks", service_mock)

    resp = await tasks_api.list_tasks(
        mine_only=True,
        user_info={"role": "admin"},
        db=AsyncMock(),
    )
    assert resp.data == []
    assert service_mock.await_count == 0


def test_decimal_signaling_nan_is_safely_ignored():
    from decimal import Decimal
    from app.services.workbench_layout_service import _sanitize_raw_stat_value, _to_number

    assert _to_number(Decimal("sNaN")) is None
    assert _sanitize_raw_stat_value(Decimal("sNaN")) is None
