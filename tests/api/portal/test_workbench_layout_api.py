from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models.workbench_layout import PortalWorkbenchLayout
from app.services.workbench_layout_service import (
    MAX_VIEWS,
    WorkbenchLayoutConflictError,
    WorkbenchLayoutService,
    WorkbenchLayoutStorageUnavailableError,
    WorkbenchLayoutValidationError,
    _is_lock_conflict_error,
    normalize_and_validate_layout,
    validate_safe_url,
)


pytestmark = pytest.mark.no_infrastructure


def test_normalize_layout_drops_legacy_personal_card_config():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v1",
                "name": "旧个人卡片",
                "widgets": [
                    {
                        "id": "w-notes",
                        "type": "notes",
                        "span": 4,
                        "config": {
                            "items": [
                                {"id": "old-todo", "text": "点击右上角旧演示待办", "done": False}
                            ],
                            "unknown": "drop",
                        },
                    },
                    {
                        "id": "w-focus",
                        "type": "focus_countdown",
                        "span": 4,
                        "config": {
                            "focus_minutes": 90,
                            "milestones": [
                                {
                                    "id": "old-ms",
                                    "title": "阶段评审节点",
                                    "target_date": "2027-01-01",
                                }
                            ],
                        },
                    },
                    {
                        "id": "w-md",
                        "type": "markdown_note",
                        "span": 4,
                        "config": {"content": "保留非个人卡片配置"},
                    },
                ],
            }
        ]
    )

    widgets = {w["id"]: w for w in normalized["views"][0]["widgets"]}
    assert widgets["w-notes"]["config"] == {}
    assert widgets["w-focus"]["config"] == {}
    assert widgets["w-md"]["config"] == {"content": "保留非个人卡片配置"}


class _FakeResult:
    def __init__(self, *, scalar=None, scalars_list=None):
        self._scalar = scalar
        self._scalars_list = list(scalars_list or [])

    def scalar_one_or_none(self):
        return self._scalar

    def scalar_one(self):
        if self._scalar is None:
            raise RuntimeError("No row found")
        return self._scalar

    def scalars(self):
        items = self._scalars_list

        class _Scalars:
            def all(self):
                return items

        return _Scalars()


class _FakeLayoutSession:
    """零驱动依赖的内存会话：模拟单用户 PortalWorkbenchLayout 的读写、保存点与删除。"""

    def __init__(self, *, missing_table: bool = False, conflict_once: bool = False):
        self.rows: dict[int, PortalWorkbenchLayout] = {}
        self.missing_table = missing_table
        self.conflict_once = conflict_once
        self._pending_row: PortalWorkbenchLayout | None = None
        self.nested_calls = 0
        self.for_update_selects = 0
        self._next_id = 1

    def _allocate_id(self) -> int:
        value = self._next_id
        self._next_id += 1
        return value

    @asynccontextmanager
    async def begin_nested(self):
        self.nested_calls += 1
        yield

    async def execute(self, stmt):
        if getattr(stmt, "_for_update_arg", None) is not None:
            self.for_update_selects += 1
        if self.missing_table:
            raise OperationalError(
                "SELECT",
                {},
                Exception("Table 'portal_workbench_layouts' doesn't exist"),
            )
        user_id = self._extract_user_id(stmt)
        row = self.rows.get(user_id)
        if row is not None and getattr(row, "id", None) is None:
            row.id = self._allocate_id()
        return _FakeResult(scalar=row)

    def add(self, row: PortalWorkbenchLayout):
        self._pending_row = row

    async def delete(self, row: PortalWorkbenchLayout):
        self.rows.pop(int(row.user_id), None)

    async def flush(self):
        if self._pending_row is not None:
            row = self._pending_row
            self._pending_row = None
            if getattr(row, "id", None) is None:
                row.id = self._allocate_id()
            if self.conflict_once:
                self.conflict_once = False
                # 模拟另一并发请求已先插入该用户记录
                self.rows[int(row.user_id)] = PortalWorkbenchLayout(
                    user_id=row.user_id,
                    active_view_id="default",
                    revision=1,
                    # 另一并发请求写入的也必须是结构合法的布局；真正的并发保存
                    # 不会把 views=[] 的损坏行写进库。
                    layout_json={
                        "views": [
                            {
                                "id": "default",
                                "name": "并发占位",
                                "preset": "classic",
                                "widgets": [],
                            }
                        ]
                    },
                    schema_version=1,
                )
                raise IntegrityError("INSERT", {}, Exception("Duplicate entry"))
            self.rows[int(row.user_id)] = row
        return None

    @staticmethod
    def _extract_user_id(stmt) -> int:
        compiled = stmt.compile()
        for value in compiled.params.values():
            if isinstance(value, int):
                return value
        return -1


def test_validate_safe_url_blocks_xss_and_protocol_relative():
    assert validate_safe_url("https://bi.example.com/dash") == "https://bi.example.com/dash"
    assert validate_safe_url("http://10.0.0.8:3000/d/abc") == "http://10.0.0.8:3000/d/abc"
    assert validate_safe_url("/s/abc123") == "/s/abc123"
    assert validate_safe_url("/dashboard/personal?tab=tasks", allow_internal_dashboard=True) == (
        "/dashboard/personal?tab=tasks"
    )

    for bad in (
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "//evil.com/phish",
        "file:///etc/passwd",
        "/api/portal/secret",
    ):
        with pytest.raises(WorkbenchLayoutValidationError):
            validate_safe_url(bad)


def test_validate_safe_url_rejects_dot_segments_and_backslashes():
    for bad in (
        "/s/../dashboard/workbench",
        "/share/../dashboard/users",
        "/s/css/../../dashboard/workbench",
        "/s/%2e%2e/dashboard/workbench",
        "/s/..\\dashboard/workbench",
        "/dashboard/../users",
    ):
        with pytest.raises(WorkbenchLayoutValidationError):
            validate_safe_url(bad, allow_internal_dashboard=True)


def test_validate_safe_url_keeps_query_and_allows_internal_dashboard():
    assert (
        validate_safe_url("/dashboard/personal?tab=tasks", allow_internal_dashboard=True)
        == "/dashboard/personal?tab=tasks"
    )
    assert validate_safe_url("/s/share-live-01?embed=1") == "/s/share-live-01?embed=1"
    # normpath 会把 /dashboard/ 归成 /dashboard，不能因此把旧布局里合法的带尾斜杠链接判死。
    assert validate_safe_url("/dashboard/", allow_internal_dashboard=True) == "/dashboard/"
    assert (
        validate_safe_url("/dashboard/?tab=x", allow_internal_dashboard=True)
        == "/dashboard/?tab=x"
    )
    # 只有站内相对路径才需要防浏览器 dot-segment 归一化；外部 URL 仍由浏览器按域名解析。
    assert (
        validate_safe_url("https://bi.example.com/reports/../admin")
        == "https://bi.example.com/reports/../admin"
    )
    assert (
        validate_safe_url("https://bi.example.com/search?q=C:\\Users")
        == "https://bi.example.com/search?q=C:\\Users"
    )


def test_validate_safe_url_turns_invalid_ipv6_into_validation_error():
    with pytest.raises(WorkbenchLayoutValidationError):
        validate_safe_url("https://[")


def test_normalize_layout_enforces_limits_and_span_whitelist():
    with pytest.raises(WorkbenchLayoutValidationError):
        normalize_and_validate_layout(views=[])

    with pytest.raises(WorkbenchLayoutValidationError):
        normalize_and_validate_layout(
            views=[{"id": f"v{i}", "name": f"视图{i}", "widgets": []} for i in range(MAX_VIEWS + 1)]
        )

    with pytest.raises(WorkbenchLayoutValidationError):
        normalize_and_validate_layout(
            views=[{"id": "v1", "name": "视图1", "widgets": [{"id": "w1", "type": "unknown", "span": 4}]}]
        )

    with pytest.raises(WorkbenchLayoutValidationError):
        normalize_and_validate_layout(
            views=[
                {
                    "id": "v1",
                    "name": "非法分享 ID",
                    "widgets": [
                        {
                            "id": "w1",
                            "type": "embed_web",
                            "span": 8,
                            "config": {"source_mode": "share", "share_id": "../dashboard/users"},
                        }
                    ],
                }
            ]
        )

    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v1",
                "name": "经营看板",
                "widgets": [
                    {
                        "id": "w1",
                        "type": "embed_web",
                        "title": "实时简报",
                        "span": 99,  # 非法 span 回落默认值 8
                        "config": {"source_mode": "url", "url": "/s/share-live-01", "height": "lg"},
                    },
                    {
                        "id": "w2",
                        "type": "notes",
                        "title": "待办",
                        "span": 4,
                        "config": {"items": [{"id": "t1", "text": "核对周报", "done": False}]},
                    },
                    {
                        "id": "w3",
                        "type": "kpi",
                        "title": "指标",
                        "span": 3,
                        "config": {"accent": "neon-pink", "aggregation": "median"},
                    },
                ],
            }
        ],
        active_view_id="not-exist",
    )

    assert normalized["active_view_id"] == "v1"
    assert normalized["views"][0]["widgets"][0]["span"] == 8
    assert normalized["views"][0]["widgets"][0]["config"]["url"] == "/s/share-live-01"
    # notes/focus 的个人数据已迁出布局配置，旧 items/milestones/focus_minutes 不再透出。
    assert normalized["views"][0]["widgets"][1]["config"] == {}
    assert normalized["views"][0]["widgets"][2]["config"]["accent"] == "blue"
    assert normalized["views"][0]["widgets"][2]["config"]["aggregation"] == "first"


def test_normalize_layout_makes_widget_ids_unique_and_keeps_them_bounded():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v1",
                "name": "去重",
                "widgets": [
                    {"id": "a", "type": "notes", "span": 4},
                    {"id": "a-3", "type": "notes", "span": 4},
                    {"id": "a", "type": "notes", "span": 4},
                    {"id": "x" * 64, "type": "notes", "span": 4, "config": {}},
                    {"id": "x" * 64, "type": "notes", "span": 4, "config": {}},
                ],
            }
        ]
    )
    ids = [widget["id"] for widget in normalized["views"][0]["widgets"]]
    assert len(ids) == len(set(ids))
    assert all(len(widget_id) <= 64 for widget_id in ids)


def test_normalize_layout_deduplicates_widget_ids_across_views():
    long_id = "x" * 64
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v1",
                "name": "视图一",
                "widgets": [
                    {"id": "shared-widget", "type": "notes", "span": 4},
                    {"id": "shared-widget-2", "type": "notes", "span": 4},
                    {"id": long_id, "type": "focus_countdown", "span": 4},
                ],
            },
            {
                "id": "v2",
                "name": "视图二",
                "widgets": [
                    {"id": "shared-widget", "type": "notes", "span": 4},
                    {"id": long_id, "type": "focus_countdown", "span": 4},
                ],
            },
        ]
    )

    v1_ids = [w["id"] for w in normalized["views"][0]["widgets"]]
    v2_ids = [w["id"] for w in normalized["views"][1]["widgets"]]
    all_ids = v1_ids + v2_ids
    assert len(all_ids) == len(set(all_ids))
    assert v1_ids[0] == "shared-widget"
    assert v2_ids[0] == "shared-widget-3"
    assert v2_ids[1] != long_id
    assert all(len(wid) <= 64 for wid in all_ids)


def test_normalize_layout_rejects_overlong_url_instead_of_silently_truncating():
    with pytest.raises(WorkbenchLayoutValidationError):
        normalize_and_validate_layout(
            views=[
                {
                    "id": "v1",
                    "name": "长链接",
                    "widgets": [
                        {
                            "id": "w1",
                            "type": "embed_web",
                            "span": 8,
                            "config": {"source_mode": "url", "url": "/s/" + "a" * 2050},
                        }
                    ],
                }
            ]
        )


def test_normalize_layout_rejects_oversized_total_payload():
    content = "汉" * 8000
    views = []
    for view_idx in range(8):
        widgets = [
            {
                "id": f"note-{widget_idx}",
                "type": "markdown_note",
                "span": 4,
                "config": {"content": content},
            }
            for widget_idx in range(24)
        ]
        views.append({"id": f"v{view_idx}", "name": f"视图{view_idx}", "widgets": widgets})

    with pytest.raises(WorkbenchLayoutValidationError, match="布局数据过大"):
        normalize_and_validate_layout(views=views)


def test_normalize_layout_sanitizes_bool_target_and_drops_legacy_personal_config():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v1",
                "name": "校验",
                "widgets": [
                    {"id": "k1", "type": "kpi", "span": 4, "config": {"target_value": True}},
                    {
                        "id": "f1",
                        "type": "focus_countdown",
                        "span": 4,
                        "config": {
                            "milestones": [
                                {"id": "m1", "title": "不存在", "target_date": "2026-02-31"},
                                {"id": "m2", "title": "有效", "target_date": "2026-02-28"},
                            ]
                        },
                    },
                    {
                        "id": "e1",
                        "type": "embed_web",
                        "span": 8,
                        "config": {"source_mode": "share", "share_kind": "evil", "content_mode": "evil"},
                    },
                ],
            }
        ]
    )

    widgets = normalized["views"][0]["widgets"]
    assert widgets[0]["config"]["target_value"] is None
    assert widgets[1]["config"] == {}
    assert widgets[2]["config"]["share_kind"] == ""
    assert widgets[2]["config"]["content_mode"] == ""


def test_normalize_layout_supports_phase2_twelve_widgets_and_sanitizes_bounds():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v2",
                "name": "二期全景视图",
                "widgets": [
                    {
                        "id": "w-mk",
                        "type": "multi_kpi",
                        "span": 12,
                        "config": {
                            "metrics": [
                                {"id": f"m{i}", "label": f"指标{i}", "report_id": f"r{i}", "aggregation": "sum"}
                                for i in range(8)  # 超过上限 5，应截断为 5
                            ]
                        },
                    },
                    {"id": "w-kb", "type": "kb_search", "span": 6, "config": {"top_n": 99}},
                    {"id": "w-ws", "type": "workspace_recent", "span": 6, "config": {"tab": "invalid", "limit": 99}},
                    {"id": "w-tr", "type": "task_runner", "span": 6, "config": {"limit": 1}},
                    {"id": "w-tq", "type": "token_quota", "span": 6, "config": {}},
                    {"id": "w-ma", "type": "metric_alert", "span": 4, "config": {"limit": 5}},
                    {"id": "w-sl", "type": "scenario_launcher", "span": 4, "config": {"mode": "bad", "limit": 2}},
                    {"id": "w-ib", "type": "inbox_feed", "span": 4, "config": {"unread_only": True, "limit": 8}},
                    {"id": "w-ch", "type": "connector_health", "span": 4, "config": {}},
                    {"id": "w-mp", "type": "memory_pin", "span": 4, "config": {}},
                    {"id": "w-md", "type": "markdown_note", "span": 4, "config": {"content": "A" * 9000}},
                    {
                        "id": "w-fc",
                        "type": "focus_countdown",
                        "span": 4,
                        "config": {
                            "focus_minutes": 999,
                            "milestones": [
                                {"id": "ok1", "title": "发布日", "target_date": "2026-12-31"},
                                {"id": "bad1", "title": "非法日期", "target_date": "tomorrow"},
                            ],
                        },
                    },
                ],
            }
        ]
    )

    by_type = {w["type"]: w for w in normalized["views"][0]["widgets"]}
    assert len(by_type) == 12
    assert len(by_type["multi_kpi"]["config"]["metrics"]) == 5
    assert by_type["kb_search"]["config"]["top_n"] == 10
    assert by_type["workspace_recent"]["config"] == {"tab": "shares", "limit": 12}
    assert by_type["task_runner"]["config"]["limit"] == 3
    assert by_type["scenario_launcher"]["config"] == {"mode": "all", "limit": 4}
    assert len(by_type["markdown_note"]["config"]["content"]) == 8000
    assert by_type["focus_countdown"]["config"] == {}


def test_normalize_layout_sanitizes_widget_height_px():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v-h",
                "name": "高度测试",
                "widgets": [
                    {"id": "w1", "type": "embed_web", "span": 8, "height_px": 540, "config": {}},
                    {"id": "w2", "type": "kpi", "span": 4, "height_px": 40, "config": {}},
                    {"id": "w3", "type": "notes", "span": 4, "height_px": 2400, "config": {}},
                    {"id": "w4", "type": "token_quota", "span": 4, "height_px": None, "config": {}},
                    {"id": "w5", "type": "feed", "span": 6, "height_px": "invalid", "config": {}},
                    {"id": "w6", "type": "notes", "span": 4, "height_px": float("inf"), "config": {}},
                    {"id": "w7", "type": "notes", "span": 4, "height_px": float("nan"), "config": {}},
                ],
            }
        ]
    )
    by_id = {w["id"]: w for w in normalized["views"][0]["widgets"]}
    assert by_id["w1"]["height_px"] == 540
    assert by_id["w2"]["height_px"] == 160
    assert by_id["w3"]["height_px"] == 960
    assert "height_px" not in by_id["w4"]
    assert "height_px" not in by_id["w5"]
    assert "height_px" not in by_id["w6"]
    assert "height_px" not in by_id["w7"]


def test_normalize_layout_keeps_explicit_true_hide_header_only():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v-head",
                "name": "卡片头设置",
                "widgets": [
                    {"id": "w1", "type": "embed_web", "span": 8, "hide_header": True, "config": {}},
                    {"id": "w2", "type": "notes", "span": 4, "hide_header": True, "config": {}},
                    {"id": "w3", "type": "attention", "span": 8, "hide_header": True, "config": {}},
                    {"id": "w4", "type": "kpi", "span": 4, "hide_header": False, "config": {}},
                    {"id": "w5", "type": "kpi", "span": 4, "hide_header": "true", "config": {}},
                    {"id": "w6", "type": "kpi", "span": 4, "hide_header": 1, "config": {}},
                ],
            }
        ]
    )
    by_id = {w["id"]: w for w in normalized["views"][0]["widgets"]}
    assert by_id["w1"]["hide_header"] is True
    assert by_id["w2"]["hide_header"] is True
    assert by_id["w3"]["hide_header"] is True
    assert "hide_header" not in by_id["w4"]
    assert "hide_header" not in by_id["w5"]
    assert "hide_header" not in by_id["w6"]


@pytest.mark.asyncio
async def test_layout_crud_roundtrip_and_reset():
    db = _FakeLayoutSession()

    initial = await WorkbenchLayoutService.get_layout(db, user_id=7)
    assert initial["customized"] is False
    assert initial["storage_ready"] is True
    assert initial["revision"] == 0
    assert initial["active_view_id"] == "default"
    assert len(initial["views"]) == 1

    saved = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        active_view_id="bi",
        views=[
            {
                "id": "default",
                "name": "日常总览",
                "widgets": [{"id": "w-att", "type": "attention", "title": "待处理", "span": 8, "config": {}}],
            },
            {
                "id": "bi",
                "name": "经营看板",
                "widgets": [
                    {
                        "id": "w-kpi",
                        "type": "kpi",
                        "title": "本月签约",
                        "span": 3,
                        "hide_header": True,
                        "config": {"report_id": "rpt-1", "style": "progress", "target_value": 500},
                    },
                    {
                        "id": "w-web",
                        "type": "embed_web",
                        "title": "华东日报",
                        "span": 8,
                        "config": {"source_mode": "share", "share_id": "s-east", "height": "lg"},
                    },
                ],
            },
        ],
    )
    assert saved["customized"] is True
    assert saved["active_view_id"] == "bi"
    assert saved["revision"] == 1
    assert len(saved["views"]) == 2

    loaded = await WorkbenchLayoutService.get_layout(db, user_id=7)
    assert loaded["customized"] is True
    assert loaded["active_view_id"] == "bi"
    assert loaded["revision"] == 1
    assert loaded["views"][1]["widgets"][0]["config"]["target_value"] == 500.0
    assert loaded["views"][1]["widgets"][0]["hide_header"] is True

    reset = await WorkbenchLayoutService.reset_layout(
        db, user_id=7, expected_revision=loaded["revision"]
    )
    assert reset["customized"] is False
    assert reset["revision"] == 0
    assert reset["active_view_id"] == "default"


@pytest.mark.asyncio
async def test_layout_default_view_id_roundtrip_preserve_and_clear():
    db = _FakeLayoutSession()
    views = [
        {"id": "default", "name": "日常总览", "widgets": []},
        {"id": "bi", "name": "经营看板", "widgets": []},
    ]

    initial = await WorkbenchLayoutService.get_layout(db, user_id=7)
    assert initial["default_view_id"] is None

    saved = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        active_view_id="bi",
        default_view_id="default",
        views=views,
    )
    assert saved["default_view_id"] == "default"
    loaded = await WorkbenchLayoutService.get_layout(db, user_id=7)
    assert loaded["default_view_id"] == "default"
    assert loaded["active_view_id"] == "bi"

    # 老客户端不传 default_view_id 时，保留用户已固定的默认入口。
    preserved = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        active_view_id="default",
        views=views,
        expected_revision=saved["revision"],
    )
    assert preserved["default_view_id"] == "default"

    # 空字符串是显式“解除固定”，与字段省略/None 的“沿用旧值”区分。
    cleared = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        active_view_id="bi",
        default_view_id="",
        views=views,
        expected_revision=preserved["revision"],
    )
    assert cleared["default_view_id"] is None
    assert (await WorkbenchLayoutService.get_layout(db, user_id=7))["default_view_id"] is None


@pytest.mark.asyncio
async def test_layout_concurrent_first_save_returns_conflict_instead_of_overwriting():
    db = _FakeLayoutSession(conflict_once=True)

    with pytest.raises(WorkbenchLayoutConflictError):
        await WorkbenchLayoutService.save_layout(
            db,
            user_id=9,
            active_view_id="default",
            expected_revision=0,
            views=[
                {
                    "id": "default",
                    "name": "并发视图",
                    "widgets": [{"id": "w1", "type": "notes", "title": "备忘", "span": 4, "config": {}}],
                }
            ],
        )

    # 另一个并发首次保存已经落库，本请求的 revision=0 已过期，不能覆盖它。
    assert db.rows[9].layout_json["views"][0]["name"] == "并发占位"
    # MySQL REPEATABLE READ 下普通快照读看不到并发事务刚提交的行，
    # 重试必须走 for_update 的当前读。
    assert db.for_update_selects >= 1


@pytest.mark.asyncio
async def test_layout_stale_revision_cannot_overwrite_newer_view():
    db = _FakeLayoutSession()
    base_view = {"id": "default", "name": "日常总览", "widgets": []}
    new_view = {"id": "view-new", "name": "新建视图", "widgets": []}

    first = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        active_view_id="default",
        expected_revision=0,
        views=[base_view],
    )
    assert first["revision"] == 1

    # 标签页 B：新建视图并基于最新 revision 保存。
    second = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        active_view_id="view-new",
        expected_revision=first["revision"],
        views=[base_view, new_view],
    )
    assert second["revision"] == 2

    # 标签页 A：仍拿着 revision=1 的旧 views 数组保存，必须冲突而不是覆盖。
    with pytest.raises(WorkbenchLayoutConflictError):
        await WorkbenchLayoutService.save_layout(
            db,
            user_id=7,
            active_view_id="default",
            expected_revision=first["revision"],
            views=[base_view],
        )
    assert [v["name"] for v in db.rows[7].layout_json["views"]] == ["日常总览", "新建视图"]


@pytest.mark.asyncio
async def test_layout_reset_with_stale_revision_does_not_delete_newer_view():
    db = _FakeLayoutSession()
    base_view = {"id": "default", "name": "日常总览", "widgets": []}
    new_view = {"id": "view-new", "name": "新建视图", "widgets": []}

    first = await WorkbenchLayoutService.save_layout(
        db, user_id=7, views=[base_view], expected_revision=0
    )
    second = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        views=[base_view, new_view],
        active_view_id="view-new",
        expected_revision=first["revision"],
    )
    with pytest.raises(WorkbenchLayoutConflictError):
        await WorkbenchLayoutService.reset_layout(
            db, user_id=7, expected_revision=first["revision"]
        )
    assert [v["name"] for v in db.rows[7].layout_json["views"]] == ["日常总览", "新建视图"]

    reset = await WorkbenchLayoutService.reset_layout(
        db, user_id=7, expected_revision=second["revision"]
    )
    assert reset["revision"] == 0
    assert 7 not in db.rows


def test_layout_lock_conflict_errors_are_recognized():
    deadlock = OperationalError(
        "SELECT ... FOR UPDATE", {}, Exception(1213, "Deadlock found when trying to get lock")
    )
    assert _is_lock_conflict_error(deadlock)
    assert _is_lock_conflict_error(OperationalError("UPDATE", {}, Exception("lock wait timeout")))
    assert not _is_lock_conflict_error(Exception("unrelated error"))


@pytest.mark.asyncio
async def test_layout_save_maps_mysql_deadlock_to_conflict():
    class _DeadlockSession(_FakeLayoutSession):
        async def execute(self, stmt):
            raise OperationalError("SELECT", {}, Exception(1213, "Deadlock found when trying to get lock"))

    db = _DeadlockSession()
    with pytest.raises(WorkbenchLayoutConflictError):
        await WorkbenchLayoutService.save_layout(
            db,
            user_id=7,
            views=[{"id": "default", "name": "首页", "widgets": []}],
            expected_revision=0,
        )


@pytest.mark.asyncio
async def test_layout_gracefully_handles_missing_migration_table():
    db = _FakeLayoutSession(missing_table=True)

    fallback = await WorkbenchLayoutService.get_layout(db, user_id=7)
    assert fallback["customized"] is False
    assert fallback["storage_ready"] is False
    assert len(fallback["views"]) == 1
    assert db.nested_calls == 1

    with pytest.raises(WorkbenchLayoutStorageUnavailableError):
        await WorkbenchLayoutService.save_layout(
            db,
            user_id=7,
            active_view_id="default",
            views=fallback["views"],
        )

    reset = await WorkbenchLayoutService.reset_layout(db, user_id=7)
    assert reset["storage_ready"] is False
    assert db.nested_calls == 2


@pytest.mark.asyncio
async def test_layout_missing_default_view_column_is_not_reported_as_table_missing():
    from app.services.workbench_layout_service import (
        _is_layout_column_missing_error,
        _is_table_missing_error,
    )

    class _MissingColumnSession(_FakeLayoutSession):
        async def execute(self, stmt):
            raise OperationalError(
                "SELECT",
                {},
                Exception(
                    "Unknown column 'portal_workbench_layouts.default_view_id' in 'field list'"
                ),
            )

    error = OperationalError(
        "SELECT", {}, Exception("Unknown column 'portal_workbench_layouts.default_view_id'")
    )
    assert _is_layout_column_missing_error(error)
    assert not _is_table_missing_error(error)
    db = _MissingColumnSession()
    with pytest.raises(WorkbenchLayoutStorageUnavailableError):
        await WorkbenchLayoutService.get_layout(db, user_id=7)
    with pytest.raises(WorkbenchLayoutStorageUnavailableError):
        await WorkbenchLayoutService.save_layout(
            db, user_id=7, views=[{"id": "default", "name": "首页", "widgets": []}]
        )
    with pytest.raises(WorkbenchLayoutStorageUnavailableError):
        await WorkbenchLayoutService.reset_layout(db, user_id=7, expected_revision=0)


@pytest.mark.asyncio
async def test_layout_endpoint_explicit_null_default_view_id_clears_it(monkeypatch):
    from app.api.portal.endpoints import workbench

    seen = []

    async def _capture(*args, **kwargs):
        seen.append(kwargs.get("default_view_id"))
        return {"views": [{"id": "default", "name": "首页", "widgets": []}]}

    monkeypatch.setattr(workbench.WorkbenchLayoutService, "save_layout", _capture)
    views = [{"id": "default", "name": "首页", "widgets": []}]

    await workbench.save_workbench_layout(
        payload=workbench.WorkbenchLayoutSavePayload(views=views),
        user_info={"user_id": "7"},
        db=AsyncMock(),
    )
    await workbench.save_workbench_layout(
        payload=workbench.WorkbenchLayoutSavePayload(views=views, default_view_id=None),
        user_info={"user_id": "7"},
        db=AsyncMock(),
    )
    assert seen == [None, ""]


@pytest.mark.asyncio
async def test_layout_invalid_data_marks_unrecoverable_and_blocks_silent_overwrite():
    db = _FakeLayoutSession()
    db.rows[7] = PortalWorkbenchLayout(
        user_id=7,
        active_view_id="broken",
        revision=1,
        layout_json={
            "views": [
                {
                    "id": "broken",
                    "name": "旧布局",
                    "widgets": [{"id": "w1", "type": "已下线组件", "span": 4}],
                }
            ]
        },
        schema_version=1,
    )

    fallback = await WorkbenchLayoutService.get_layout(db, user_id=7)

    assert fallback["customized"] is False
    assert fallback["layout_invalid"] is True
    assert fallback["views"][0]["id"] == "default"

    with pytest.raises(WorkbenchLayoutValidationError, match="恢复默认"):
        await WorkbenchLayoutService.save_layout(
            db,
            user_id=7,
            active_view_id="default",
            views=fallback["views"],
        )


@pytest.mark.parametrize("layout_json", [[], "oops", {}, {"views": "bad"}])
@pytest.mark.asyncio
async def test_layout_invalid_structure_is_marked_instead_of_falling_back_silently(layout_json):
    db = _FakeLayoutSession()
    db.rows[7] = PortalWorkbenchLayout(
        user_id=7,
        active_view_id="default",
        revision=1,
        layout_json=layout_json,
        schema_version=1,
    )

    fallback = await WorkbenchLayoutService.get_layout(db, user_id=7)

    assert fallback["customized"] is False
    assert fallback["layout_invalid"] is True


def test_report_metrics_payload_allows_more_than_twenty_ids():
    from app.api.portal.endpoints import workbench

    payload = workbench.WorkbenchReportMetricsPayload(
        report_ids=[f"rpt-{idx}" for idx in range(120)]
    )
    assert len(payload.report_ids) == 120


@pytest.mark.asyncio
async def test_fetch_report_metrics_enforces_permissions_and_extracts_snapshot():
    reports = [
        SimpleNamespace(
            id="rpt-own",
            title="销售月报",
            data_source="mysql_bi",
            owner_user_id=1,
            visibility="private",
            status="active",
            shares=[],
        ),
        SimpleNamespace(
            id="rpt-private-other",
            title="他人私密报表",
            data_source="mysql_bi",
            owner_user_id=2,
            visibility="private",
            status="active",
            shares=[],
        ),
        SimpleNamespace(
            id="rpt-public-other",
            title="他人公开标记报表",
            data_source="mysql_bi",
            owner_user_id=2,
            visibility="public",
            status="active",
            shares=[],
        ),
        SimpleNamespace(
            id="rpt-shared-no-run",
            title="共享报表未运行",
            data_source="mysql_bi",
            owner_user_id=2,
            visibility="shared",
            status="active",
            shares=[SimpleNamespace(target_type="role", target_id=9)],
        ),
    ]
    own_run = SimpleNamespace(
        id=101,
        report_id="rpt-own",
        user_id=1,
        data_source="mysql_bi",
        dataset_name="sales_ds",
        row_count=2,
        started_at=datetime(2026, 12, 26, 9, 0, 0),
        finished_at=datetime(2026, 12, 26, 9, 0, 2),
        result_snapshot={
            "columns": ["day", "amount"],
            "column_labels": {"day": "日期", "amount": "签约额"},
            "rows": [
                {"day": "周一", "amount": 120},
                {"day": "周二", "amount": 180},
            ],
        },
    )

    # 顺序：1) 批量查 PortalSavedReport；2) 批量查自有报表最新 run；3) 批量查共享报表本人最新 run -> []
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _FakeResult(scalars_list=reports),
            _FakeResult(scalars_list=[own_run]),
            _FakeResult(scalars_list=[]),
        ]
    )

    metrics = await WorkbenchLayoutService.fetch_report_metrics(
        db,
        user_id=1,
        role_ids=[9],
        report_ids=[
            "rpt-own",
            "rpt-private-other",
            "rpt-public-other",
            "rpt-shared-no-run",
            "rpt-missing",
        ],
    )

    assert metrics["rpt-own"]["status"] == "ok"
    assert metrics["rpt-own"]["row_count"] == 2
    assert metrics["rpt-own"]["columns"] == [
        {"key": "day", "label": "日期", "numeric": False},
        {"key": "amount", "label": "签约额", "numeric": True},
    ]
    assert len(metrics["rpt-own"]["rows"]) == 2
    assert metrics["rpt-private-other"]["status"] == "forbidden"
    assert metrics["rpt-public-other"]["status"] == "forbidden"
    assert metrics["rpt-shared-no-run"]["status"] == "no_run"
    assert metrics["rpt-missing"]["status"] == "not_found"
    assert db.execute.await_count == 3

    # 验证对共享报表的批量 run 查询确实带上了 user_id 条件与窗口函数，避免串读与 N+1
    shared_run_sql = str(db.execute.await_args_list[2].args[0])
    assert "portal_saved_report_runs.user_id" in shared_run_sql
    assert "row_number()" in shared_run_sql.lower()


@pytest.mark.asyncio
async def test_workbench_layout_endpoint_maps_validation_error_to_400():
    from app.api.portal.endpoints import workbench

    payload = workbench.WorkbenchLayoutSavePayload(
        active_view_id="default",
        views=[
            {
                "id": "default",
                "name": "首页",
                "widgets": [
                    {
                        "id": "w1",
                        "type": "embed_web",
                        "title": "恶意链接",
                        "span": 8,
                        "config": {"source_mode": "url", "url": "javascript:alert(1)"},
                    }
                ],
            }
        ],
    )

    with pytest.raises(HTTPException) as exc_info:
        await workbench.save_workbench_layout(
            payload=payload,
            user_info={"user_id": "7"},
            db=AsyncMock(),
        )
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_workbench_layout_endpoint_maps_conflict_to_409(monkeypatch):
    from app.api.portal.endpoints import workbench

    async def _raise_conflict(*args, **kwargs):
        raise WorkbenchLayoutConflictError("布局已被其他请求更新")

    monkeypatch.setattr(workbench.WorkbenchLayoutService, "save_layout", _raise_conflict)
    payload = workbench.WorkbenchLayoutSavePayload(
        active_view_id="default",
        revision=3,
        views=[{"id": "default", "name": "首页", "widgets": []}],
    )

    with pytest.raises(HTTPException) as exc_info:
        await workbench.save_workbench_layout(
            payload=payload,
            user_info={"user_id": "7"},
            db=AsyncMock(),
        )
    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_workbench_layout_endpoint_maps_reset_conflict_to_409(monkeypatch):
    from app.api.portal.endpoints import workbench

    async def _raise_conflict(*args, **kwargs):
        raise WorkbenchLayoutConflictError("布局已被其他请求更新")

    monkeypatch.setattr(workbench.WorkbenchLayoutService, "reset_layout", _raise_conflict)

    with pytest.raises(HTTPException) as exc_info:
        await workbench.reset_workbench_layout(
            user_info={"user_id": "7"},
            db=AsyncMock(),
            revision=3,
        )
    assert exc_info.value.status_code == 409


def test_validate_safe_url_rejects_del_control_char():
    with pytest.raises(WorkbenchLayoutValidationError):
        validate_safe_url("/s/abc\x7fdef", allow_internal_dashboard=False)


@pytest.mark.asyncio
async def test_workbench_layout_read_and_reset_map_storage_unavailable_to_503(monkeypatch):
    from app.api.portal.endpoints import workbench

    async def _raise_storage(*args, **kwargs):
        raise WorkbenchLayoutStorageUnavailableError("工作台布局表结构待迁移")

    monkeypatch.setattr(workbench.WorkbenchLayoutService, "get_layout", _raise_storage)
    with pytest.raises(HTTPException) as read_exc:
        await workbench.get_workbench_layout(user_info={"user_id": "7"}, db=AsyncMock())
    assert read_exc.value.status_code == 503

    monkeypatch.setattr(workbench.WorkbenchLayoutService, "reset_layout", _raise_storage)
    with pytest.raises(HTTPException) as reset_exc:
        await workbench.reset_workbench_layout(
            user_info={"user_id": "7"}, db=AsyncMock(), revision=1
        )
    assert reset_exc.value.status_code == 503


@pytest.mark.asyncio
async def test_validate_layout_endpoint_sanitizes_imported_widget_config():
    from app.api.portal.endpoints import workbench

    payload = workbench.WorkbenchLayoutSavePayload(
        active_view_id="default",
        views=[
            {
                "id": "default",
                "name": "导入视图",
                "widgets": [
                    {
                        "id": "w-bad-config",
                        "type": "multi_kpi",
                        "title": "指标总览",
                        "span": 12,
                        "config": {"metrics": "not-an-array"},
                    }
                ],
            }
        ],
    )
    response = await workbench.validate_workbench_layout_payload(
        payload=payload, user_info={"user_id": "7"}
    )
    assert response.data["views"][0]["widgets"][0]["config"]["metrics"] == []


def test_next_workbench_widget_types_are_allowed_and_config_is_bounded():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "default",
                "name": "下一批组件",
                "widgets": [
                    {
                        "id": "w-approval",
                        "type": "access_requests",
                        "title": "访问申请与审批",
                        "config": {"limit": 999, "role": "admin"},
                    },
                    {
                        "id": "w-team-recent",
                        "type": "team_recent",
                        "title": "团队空间最近更新",
                        "config": {"limit": 0, "days": 999},
                    },
                    {
                        "id": "w-favorites",
                        "type": "favorites",
                        "title": "我的收藏",
                        "config": {"limit": "not-a-number", "source": "all"},
                    },
                ],
            }
        ]
    )

    widgets = {widget["id"]: widget for widget in normalized["views"][0]["widgets"]}
    assert widgets["w-approval"]["span"] == 8
    assert widgets["w-approval"]["config"] == {"limit": 20}
    assert widgets["w-team-recent"]["span"] == 8
    assert widgets["w-team-recent"]["config"] == {"limit": 3, "days": 30}
    assert widgets["w-favorites"]["span"] == 4
    assert widgets["w-favorites"]["config"] == {"limit": 6}


def test_next_workbench_widget_config_survives_non_finite_numbers():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "default",
                "name": "非有限数",
                "widgets": [
                    {
                        "id": "w-approval",
                        "type": "access_requests",
                        "title": "访问申请与审批",
                        "config": {"limit": float("inf")},
                    },
                    {
                        "id": "w-team-recent",
                        "type": "team_recent",
                        "title": "团队空间最近更新",
                        "config": {"limit": float("nan"), "days": float("inf")},
                    },
                    {
                        "id": "w-favorites",
                        "type": "favorites",
                        "title": "我的收藏",
                        "config": {"limit": float("-inf")},
                    },
                ],
            }
        ]
    )

    widgets = {widget["id"]: widget for widget in normalized["views"][0]["widgets"]}
    assert widgets["w-approval"]["config"] == {"limit": 5}
    assert widgets["w-team-recent"]["config"] == {"limit": 8, "days": 7}
    assert widgets["w-favorites"]["config"] == {"limit": 6}


@pytest.mark.asyncio
async def test_layout_save_and_reset_sync_personal_widget_redis_ttls(monkeypatch):
    from app.services import workbench_layout_service as layout_service
    from app.services import workbench_personal_state_service as personal
    from tests.api.portal.test_workbench_personal_state_service import FakeRedis

    redis = FakeRedis()
    monkeypatch.setattr(layout_service, "get_redis", AsyncMock(return_value=redis))

    def _seed(*widget_ids: str) -> None:
        for widget_id in widget_ids:
            redis.hashes[personal._todos_key(7, widget_id)] = {
                "seed": '{"text":"种子","done":false,"created_at":1}'
            }
            redis.hashes[personal._milestones_key(7, widget_id)] = {}
            redis.values[personal._focus_key(7, widget_id)] = "{}"

    def _ttl(widget_id: str) -> int:
        return redis.ttls[personal._todos_key(7, widget_id)]

    _seed("w-notes-1", "w-focus-1")

    db = _FakeLayoutSession()
    # 1. 首次保存包含 notes 与 focus_countdown：恢复长 TTL
    first = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        expected_revision=0,
        views=[
            {
                "id": "default",
                "name": "首页",
                "widgets": [
                    {"id": "w-notes-1", "type": "notes", "span": 4},
                    {"id": "w-focus-1", "type": "focus_countdown", "span": 4},
                ],
            }
        ],
    )
    assert _ttl("w-notes-1") == personal.PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert _ttl("w-focus-1") == personal.PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert await personal.get_cached_personal_widget_layout_types(redis, 7) == {
        "w-notes-1": "notes",
        "w-focus-1": "focus_countdown",
    }

    # 2. 移除 w-notes-1，新增 w-notes-2：w-notes-1 设 7 天过期，w-notes-2 恢复长 TTL
    _seed("w-notes-2")
    second = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        expected_revision=first["revision"],
        views=[
            {
                "id": "default",
                "name": "首页",
                "widgets": [
                    {"id": "w-focus-1", "type": "focus_countdown", "span": 4},
                    {"id": "w-notes-2", "type": "notes", "span": 4},
                ],
            }
        ],
    )
    assert _ttl("w-notes-1") == personal.PERSONAL_STATE_EXPIRE_TTL_SECONDS
    # 当前布局内所有个人卡片都要续期，不只是新增的 w-notes-2。
    assert _ttl("w-focus-1") == personal.PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert _ttl("w-notes-2") == personal.PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert await personal.get_cached_personal_widget_layout_types(redis, 7) == {
        "w-focus-1": "focus_countdown",
        "w-notes-2": "notes",
    }

    # 3. 撤销/导入恢复 w-notes-1：重新出现于新布局，恢复长 TTL
    third = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        expected_revision=second["revision"],
        views=[
            {
                "id": "default",
                "name": "首页",
                "widgets": [
                    {"id": "w-focus-1", "type": "focus_countdown", "span": 4},
                    {"id": "w-notes-2", "type": "notes", "span": 4},
                    {"id": "w-notes-1", "type": "notes", "span": 4},
                ],
            }
        ],
    )
    assert _ttl("w-notes-1") == personal.PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert _ttl("w-focus-1") == personal.PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert _ttl("w-notes-2") == personal.PERSONAL_STATE_ACTIVE_TTL_SECONDS
    assert await personal.get_cached_personal_widget_layout_types(redis, 7) == {
        "w-focus-1": "focus_countdown",
        "w-notes-2": "notes",
        "w-notes-1": "notes",
    }

    # 4. 重置布局：旧布局中所有个人卡片设置 7 天过期
    await WorkbenchLayoutService.reset_layout(
        db, user_id=7, expected_revision=third["revision"]
    )
    for widget_id in ("w-focus-1", "w-notes-2", "w-notes-1"):
        assert _ttl(widget_id) == personal.PERSONAL_STATE_EXPIRE_TTL_SECONDS
    assert await personal.get_cached_personal_widget_layout_types(redis, 7) == {}


@pytest.mark.asyncio
async def test_layout_save_ignores_redis_error_during_ttl_sync(monkeypatch):
    from app.services import workbench_layout_service as layout_service

    monkeypatch.setattr(
        layout_service,
        "get_redis",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )
    db = _FakeLayoutSession()
    saved = await WorkbenchLayoutService.save_layout(
        db,
        user_id=7,
        expected_revision=0,
        views=[
            {
                "id": "default",
                "name": "首页",
                "widgets": [{"id": "w-notes-1", "type": "notes", "span": 4}],
            }
        ],
    )
    assert saved["customized"] is True
    assert saved["revision"] == 1


@pytest.mark.asyncio
async def test_layout_state_version_stays_monotonic_across_reset_and_recreate(monkeypatch):
    from app.services import workbench_layout_service as layout_service
    from app.services import workbench_personal_state_service as personal
    from tests.api.portal.test_workbench_personal_state_service import FakeRedis

    redis = FakeRedis()
    monkeypatch.setattr(layout_service, "get_redis", AsyncMock(return_value=redis))
    db = _FakeLayoutSession()
    views = [
        {
            "id": "default",
            "name": "首页",
            "widgets": [{"id": "w-notes-1", "type": "notes", "span": 4}],
        }
    ]

    first = await WorkbenchLayoutService.save_layout(
        db, user_id=7, expected_revision=0, views=views
    )
    first_snapshot = await personal.get_cached_personal_widget_layout_snapshot(
        redis, 7
    )
    assert first_snapshot is not None
    first_version = first_snapshot.version
    assert first_snapshot.widget_types == {"w-notes-1": "notes"}
    assert first_version[1] == first["revision"]

    await WorkbenchLayoutService.reset_layout(
        db, user_id=7, expected_revision=first["revision"]
    )
    reset_snapshot = await personal.get_cached_personal_widget_layout_snapshot(
        redis, 7
    )
    assert reset_snapshot is not None
    assert reset_snapshot.version > first_version
    assert reset_snapshot.widget_types == {}

    # 重置删除行后再次首次保存：新行 id 必须让版本继续单调，不能被旧墓碑挡住。
    second = await WorkbenchLayoutService.save_layout(
        db, user_id=7, expected_revision=0, views=views
    )
    assert second["revision"] == 1
    second_snapshot = await personal.get_cached_personal_widget_layout_snapshot(
        redis, 7
    )
    assert second_snapshot is not None
    assert second_snapshot.version > reset_snapshot.version
    assert second_snapshot.widget_types == {"w-notes-1": "notes"}


def test_normalize_layout_rejects_invalid_personal_widget_ids_and_aligns_with_personal_state():
    from app.services.workbench_layout_service import (
        PERSONAL_WIDGET_ID_RE,
        build_default_views,
    )
    from app.services.workbench_personal_state_service import WIDGET_ID_RE

    assert PERSONAL_WIDGET_ID_RE is WIDGET_ID_RE
    for view in build_default_views():
        for widget in view["widgets"]:
            assert WIDGET_ID_RE.match(widget["id"])

    for widget_type in ("notes", "focus_countdown"):
        for bad_id in ("bad:id", "bad*id", "has space", "中文id", "../escape", "x" * 65):
            with pytest.raises(
                WorkbenchLayoutValidationError,
                match="个人卡片组件 ID 格式无效，仅支持字母、数字、下划线和连字符",
            ):
                normalize_and_validate_layout(
                    views=[
                        {
                            "id": "v1",
                            "name": "非法个人卡片 ID",
                            "widgets": [{"id": bad_id, "type": widget_type, "span": 4}],
                        }
                    ]
                )

    # 未传或空串时自动生成合法 ID；非个人卡片仍兼容自定义 ID
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v1",
                "name": "默认补齐",
                "widgets": [
                    {"type": "notes", "span": 4},
                    {"id": "   ", "type": "focus_countdown", "span": 4},
                    {"id": "w_notes-ok_1", "type": "notes", "span": 4},
                    {"id": "kpi:legacy", "type": "kpi", "span": 3},
                ],
            }
        ]
    )
    ids = [w["id"] for w in normalized["views"][0]["widgets"]]
    assert ids[:3] == ["w-notes-1", "w-focus_countdown-2", "w_notes-ok_1"]
    assert all(WIDGET_ID_RE.match(wid) for wid in ids[:3])
    assert ids[3] == "kpi:legacy"


@pytest.mark.asyncio
async def test_get_layout_gracefully_falls_back_when_stored_personal_widget_id_is_invalid():
    db = _FakeLayoutSession()
    db.rows[7] = PortalWorkbenchLayout(
        user_id=7,
        active_view_id="legacy",
        revision=2,
        layout_json={
            "views": [
                {
                    "id": "legacy",
                    "name": "历史损坏布局",
                    "widgets": [{"id": "bad:widget", "type": "notes", "span": 4}],
                }
            ]
        },
        schema_version=1,
    )

    fallback = await WorkbenchLayoutService.get_layout(db, user_id=7)
    assert fallback["customized"] is False
    assert fallback["storage_ready"] is True
    assert fallback["layout_invalid"] is True
    assert fallback["revision"] == 2
    assert fallback["views"][0]["id"] == "default"


def test_non_finite_numbers_are_normalized_for_span_and_old_widget_configs():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v1",
                "name": "非有限数兼容",
                "widgets": [
                    {
                        "id": "w-chart",
                        "type": "report_chart",
                        "span": float("inf"),
                        "config": {"max_items": float("inf")},
                    },
                    {
                        "id": "w-kb",
                        "type": "kb_search",
                        "span": 6,
                        "config": {"top_n": float("-inf")},
                    },
                    {
                        "id": "w-recent",
                        "type": "workspace_recent",
                        "span": 6,
                        "config": {"limit": float("inf")},
                    },
                    {
                        "id": "w-runner",
                        "type": "task_runner",
                        "span": 6,
                        "config": {"limit": float("nan")},
                    },
                    {
                        "id": "w-scenario",
                        "type": "scenario_launcher",
                        "span": 6,
                        "config": {"limit": float("inf")},
                    },
                    {
                        "id": "w-inbox",
                        "type": "inbox_feed",
                        "span": 6,
                        "config": {"limit": float("inf")},
                    },
                    {
                        "id": "w-kpi-huge",
                        "type": "kpi",
                        "span": 3,
                        "config": {"target_value": 10**400},
                    },
                ],
            }
        ]
    )
    widgets = {w["id"]: w for w in normalized["views"][0]["widgets"]}
    assert widgets["w-chart"]["span"] == 6
    assert widgets["w-chart"]["config"]["max_items"] == 7
    assert widgets["w-kb"]["config"]["top_n"] == 4
    assert widgets["w-recent"]["config"]["limit"] == 5
    assert widgets["w-runner"]["config"]["limit"] == 5
    assert widgets["w-scenario"]["config"]["limit"] == 6
    assert widgets["w-inbox"]["config"]["limit"] == 6
    assert widgets["w-kpi-huge"]["config"]["target_value"] is None

    from app.services.workbench_layout_service import _to_number

    assert _to_number(10**400) is None
    assert _to_number(Decimal("1e10000")) is None
    assert _to_number("1e10000") is None


def test_pg_lock_timeout_and_deadlock_sqlstate_are_mapped_to_conflict():
    class _PgLockTimeout(Exception):
        sqlstate = "55P03"

    class _PgDeadlock(Exception):
        sqlstate = "40P01"

    timeout = OperationalError(
        "SELECT", {}, _PgLockTimeout("canceling statement due to lock timeout")
    )
    deadlock = OperationalError("SELECT", {}, _PgDeadlock("deadlock detected"))
    assert _is_lock_conflict_error(timeout) is True
    assert _is_lock_conflict_error(deadlock) is True
    # 仅靠消息也必须能识别 PostgreSQL lock_timeout 的常见文案。
    assert _is_lock_conflict_error(
        OperationalError("SELECT", {}, Exception("canceling statement due to lock timeout"))
    ) is True


@pytest.mark.asyncio
async def test_get_layout_migrates_legacy_personal_config_and_refreshes_ttls(monkeypatch):
    from app.services import workbench_layout_service as layout_service
    from app.services.workbench_personal_state_service import (
        _todos_key,
        get_personal_state,
    )
    from tests.api.portal.test_workbench_personal_state_service import FakeRedis

    redis = FakeRedis()
    monkeypatch.setattr(
        layout_service, "get_redis", AsyncMock(return_value=redis)
    )
    db = _FakeLayoutSession()
    db.rows[77] = PortalWorkbenchLayout(
        user_id=77,
        active_view_id="v1",
        revision=2,
        layout_json={
            "views": [
                {
                    "id": "v1",
                    "name": "旧个人卡片",
                    "widgets": [
                        {
                            "id": "w-notes-legacy",
                            "type": "notes",
                            "span": 4,
                            "config": {
                                "items": [
                                    {
                                        "id": "old-todo",
                                        "text": "旧版待办",
                                        "done": False,
                                    }
                                ]
                            },
                        },
                        {
                            "id": "w-focus-legacy",
                            "type": "focus_countdown",
                            "span": 4,
                            "config": {
                                "focus_minutes": 40,
                                "milestones": [
                                    {
                                        "id": "old-ms",
                                        "title": "旧版里程碑",
                                        "target_date": "2027-01-01",
                                    }
                                ],
                            },
                        },
                    ],
                }
            ]
        },
        schema_version=1,
    )

    layout = await WorkbenchLayoutService.get_layout(db, user_id=77)
    assert layout["views"][0]["widgets"][0]["config"] == {}
    assert layout["views"][0]["widgets"][1]["config"] == {}

    todos = await get_personal_state(
        redis, user_id=77, widget_id="w-notes-legacy", now_ms=1_000
    )
    focus = await get_personal_state(
        redis, user_id=77, widget_id="w-focus-legacy", now_ms=1_000
    )
    assert [item["text"] for item in todos["todos"]] == ["旧版待办"]
    assert focus["focus"]["duration_minutes"] == 40
    assert [item["title"] for item in focus["milestones"]] == ["旧版里程碑"]
    assert redis.ttls[_todos_key(77, "w-notes-legacy")] > 0

    # 模拟旧 key 失去 TTL：仅读取布局也必须给当前布局内所有个人卡片续期。
    redis.ttls.pop(_todos_key(77, "w-notes-legacy"), None)
    layout_service._PERSONAL_TTL_REFRESH_LAST.pop(77, None)
    await WorkbenchLayoutService.get_layout(db, user_id=77)
    assert redis.ttls[_todos_key(77, "w-notes-legacy")] > 0


@pytest.mark.asyncio
async def test_save_layout_migrates_legacy_personal_config_before_overwrite(monkeypatch):
    from app.services import workbench_layout_service as layout_service
    from app.services.workbench_personal_state_service import (
        _layout_widgets_cache_key,
        get_cached_personal_widget_layout_types,
        get_personal_state,
    )
    from tests.api.portal.test_workbench_personal_state_service import FakeRedis

    redis = FakeRedis()
    monkeypatch.setattr(
        layout_service, "get_redis", AsyncMock(return_value=redis)
    )
    db = _FakeLayoutSession()
    saved = await WorkbenchLayoutService.save_layout(
        db,
        user_id=78,
        expected_revision=0,
        views=[
            {
                "id": "v1",
                "name": "导入旧布局",
                "widgets": [
                    {
                        "id": "w-notes-save",
                        "type": "notes",
                        "span": 4,
                        "config": {
                            "items": [
                                {"id": "old-todo", "text": "保存前旧待办", "done": False}
                            ]
                        },
                    }
                ],
            }
        ],
    )
    assert saved["views"][0]["widgets"][0]["config"] == {}
    state = await get_personal_state(
        redis, user_id=78, widget_id="w-notes-save", now_ms=1_000
    )
    assert [item["text"] for item in state["todos"]] == ["保存前旧待办"]
    assert await get_cached_personal_widget_layout_types(redis, 78) == {
        "w-notes-save": "notes"
    }
    assert _layout_widgets_cache_key(78) in redis.values


@pytest.mark.asyncio
async def test_deferred_personal_action_runs_only_after_real_db_commit():
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app.services.workbench_layout_service import _defer_personal_action

    engine = create_engine("sqlite://")
    session_factory = sessionmaker(engine)

    committed = session_factory()
    called: list[str] = []
    await _defer_personal_action(
        SimpleNamespace(sync_session=committed), lambda: called.append("commit")
    )
    committed.execute(text("select 1"))
    assert called == []
    committed.commit()
    assert called == ["commit"]
    committed.close()

    rolled_back = session_factory()
    called.clear()
    await _defer_personal_action(
        SimpleNamespace(sync_session=rolled_back), lambda: called.append("commit")
    )
    rolled_back.execute(text("select 1"))
    rolled_back.rollback()
    assert called == []
    rolled_back.close()
    engine.dispose()
