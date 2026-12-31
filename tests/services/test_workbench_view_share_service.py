"""工作台视图分享服务：快照、去重、同名与接收布局的纯逻辑测试。

这些测试不依赖数据库，先把最容易回归的边界钉住：个人卡片配置不能随视图泄露、
同一批目标要按人去重并排除分享人、同名视图自动加后缀、接收视图追加时不能挤掉
已有视图或复用组件 ID。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.orm import Base
from app.models.department import Department, UserDepartment
from app.models.permission import Role, UserRoleRelation
from app.models.user import User
from app.models.workbench_view_share import (
    PortalWorkbenchViewShare,
    PortalWorkbenchViewShareRecipient,
)
from app.services.workbench_layout_service import (
    MAX_VIEWS,
    WorkbenchLayoutConflictError,
    WorkbenchLayoutService,
    normalize_and_validate_layout,
)
from app.services.portal_notification_service import PortalNotificationService
from app.services.workbench_view_share_service import (
    WorkbenchViewShareConflictError,
    WorkbenchViewShareNotFoundError,
    WorkbenchViewSharePermissionError,
    WorkbenchViewShareValidationError,
    accept_view_share,
    build_accepted_layout,
    build_share_view_snapshot,
    create_view_share,
    list_received_shares,
    list_sent_shares,
    merge_recipient_ids,
    normalize_target_ids,
    preview_share_targets,
    resolve_share_recipients,
    search_share_targets,
    share_summary,
    unique_shared_view_name,
)

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _views(count: int = 1):
    return [
        {
            "id": f"v-{index}",
            "name": f"视图 {index}",
            "preset": "custom",
            "widgets": [
                {
                    "id": f"w-{index}",
                    "type": "markdown_note",
                    "span": 12,
                    "title": f"笔记 {index}",
                    "config": {"content": f"内容 {index}"},
                }
            ],
        }
        for index in range(1, count + 1)
    ]


def _current_layout(count: int = 1, *, default_view_id: str | None = None):
    normalized = normalize_and_validate_layout(
        views=_views(count),
        active_view_id="v-1",
        default_view_id=default_view_id,
    )
    return {**normalized, "revision": 3}


def test_normalize_target_ids_deduplicates_and_preserves_order():
    assert normalize_target_ids([3, "3", 1, 2]) == [3, 1, 2]
    assert normalize_target_ids([]) == []


@pytest.mark.parametrize("value", [0, -1, "abc", True, None])
def test_normalize_target_ids_rejects_invalid_values(value):
    with pytest.raises(WorkbenchViewShareValidationError):
        normalize_target_ids([value])


def test_merge_recipient_ids_is_union_and_excludes_source_user():
    merged = merge_recipient_ids(
        [1, 2],
        [2, 3],
        [3, 4],
        source_user_id=2,
    )
    assert merged == [1, 3, 4]


def test_share_queries_avoid_cross_collation_user_department_join():
    source = (ROOT / "app/services/workbench_view_share_service.py").read_text(
        encoding="utf-8"
    )
    assert "Department.code == User.dept_code" not in source, (
        "users.dept_code 与 departments.code 在 MySQL 可能使用不同排序规则，"
        "不能用列对列字符串关联；应在应用层按 code 映射部门名"
    )
    assert "_department_name_by_code" in source


def test_share_snapshot_reuses_layout_validation_and_strips_personal_data():
    source_view = {
        "id": "v-renewal",
        "name": "客户续约作战板",
        "preset": "mixed",
        "widgets": [
            {
                "id": "w-notes",
                "type": "notes",
                "span": 4,
                "title": "我的待办",
                "config": {"items": [{"id": "todo-1", "text": "不能随分享带走"}]},
            },
            {
                "id": "w-markdown",
                "type": "markdown_note",
                "span": 8,
                "title": "续约说明",
                "config": {"content": "可分享的说明", "unknown": "drop-me"},
            },
        ],
    }

    snapshot = build_share_view_snapshot(source_view)

    widgets = {widget["id"]: widget for widget in snapshot["widgets"]}
    assert snapshot["name"] == "客户续约作战板"
    assert snapshot["preset"] == "mixed"
    assert widgets["w-notes"]["config"] == {}
    assert widgets["w-markdown"]["config"] == {"content": "可分享的说明"}


def test_share_snapshot_rejects_unknown_widget_type():
    with pytest.raises(ValueError):
        build_share_view_snapshot(
            {
                "id": "v-bad",
                "name": "异常视图",
                "widgets": [{"id": "w-bad", "type": "not-allowed"}],
            }
        )


def test_unique_shared_view_name_follows_existing_workbench_convention():
    assert unique_shared_view_name("我的日常", ["我的日常"]) == "我的日常 2"
    assert unique_shared_view_name("我的日常", ["我的日常", "我的日常 2"]) == "我的日常 3"
    assert unique_shared_view_name("abc", ["ABC"]) == "abc 2"


def test_unique_shared_view_name_handles_empty_long_and_case():
    assert unique_shared_view_name("", []) == "分享的视图"
    long_name = "非" * 40
    first = long_name[:32]
    result = unique_shared_view_name(long_name, [first])
    assert len(result) <= 32
    assert result.endswith(" 2")
    assert result != first
    # 与现有前端命名规则使用同一套 Unicode 小写判定；不能把德语 ß 折叠成 ss 后误判同名。
    assert unique_shared_view_name("Straße", ["STRASSE"]) == "Straße"


def test_build_accepted_layout_appends_unique_view_and_keeps_default():
    current = _current_layout(2, default_view_id="v-2")
    snapshot = build_share_view_snapshot(
        {
            "id": "v-1",
            "name": "视图 1",
            "preset": "custom",
            "widgets": [
                {
                    "id": "w-1",
                    "type": "markdown_note",
                    "span": 12,
                    "title": "分享来的笔记",
                    "config": {"content": "分享内容"},
                }
            ],
        }
    )

    result = build_accepted_layout(
        current_layout=current,
        snapshot_view=snapshot,
        requested_name="视图 1",
    )

    assert result["saved_view_name"] == "视图 1 2"
    assert result["saved_view_id"] not in {"v-1", "v-2"}
    assert result["active_view_id"] == result["saved_view_id"]
    assert result["default_view_id"] == "v-2"
    assert len(result["views"]) == 3
    added = next(view for view in result["views"] if view["id"] == result["saved_view_id"])
    assert added["name"] == "视图 1 2"
    widget_ids = [
        widget["id"]
        for view in result["views"]
        for widget in view["widgets"]
    ]
    assert len(widget_ids) == len(set(widget_ids)) == 3
    assert "w-1" in widget_ids
    assert "w-2" in widget_ids


def test_build_accepted_layout_uses_share_name_when_request_is_blank():
    current = _current_layout(1)
    snapshot = build_share_view_snapshot(
        {
            "id": "v-shared",
            "name": "客户续约作战板",
            "widgets": [
                {
                    "id": "w-shared",
                    "type": "markdown_note",
                    "span": 12,
                    "config": {"content": "内容"},
                }
            ],
        }
    )
    result = build_accepted_layout(
        current_layout=current,
        snapshot_view=snapshot,
        requested_name="   ",
    )
    assert result["saved_view_name"] == "客户续约作战板"


def test_build_accepted_layout_reassigns_widget_ids_for_fresh_personal_state():
    current = _current_layout(1)
    snapshot = build_share_view_snapshot(
        {
            "id": "v-shared",
            "name": "共享视图",
            "widgets": [
                {
                    "id": "notes-original",
                    "type": "notes",
                    "span": 4,
                    "title": "待办",
                    "config": {"items": [{"id": "old", "text": "不能带走"}]},
                },
                {
                    "id": "focus-original",
                    "type": "focus_countdown",
                    "span": 4,
                    "title": "专注",
                    "config": {"focus_minutes": 25},
                },
            ],
        }
    )
    result = build_accepted_layout(
        current_layout=current,
        snapshot_view=snapshot,
        requested_name=None,
    )
    added = next(
        view for view in result["views"] if view["id"] == result["saved_view_id"]
    )
    widget_ids = [widget["id"] for widget in added["widgets"]]
    assert len(widget_ids) == len(set(widget_ids)) == 2
    assert set(widget_ids).isdisjoint({"notes-original", "focus-original"})


def test_build_accepted_layout_rejects_when_view_limit_is_reached():
    current = _current_layout(MAX_VIEWS)
    snapshot = build_share_view_snapshot(
        {
            "id": "v-other",
            "name": "新的视图",
            "widgets": [],
        }
    )
    with pytest.raises(WorkbenchViewShareConflictError):
        build_accepted_layout(
            current_layout=current,
            snapshot_view=snapshot,
            requested_name=None,
        )


# ---------------------------------------------------------------------------
# 数据库编排：用同步 SQLite 会话适配出异步接口，只验证分享服务自身逻辑。
# 布局读写由既有 WorkbenchLayoutService 负责，测试里用 mock 替代。
# ---------------------------------------------------------------------------


class AsyncSessionAdapter:
    """把同步 SQLite Session 包成分享服务需要的最小异步会话接口。"""

    def __init__(self, session):
        self.session = session

    async def execute(self, statement, *args, **kwargs):
        return self.session.execute(statement, *args, **kwargs)

    def add(self, instance):
        self.session.add(instance)

    async def flush(self):
        self.session.flush()

    async def commit(self):
        self.session.commit()

    async def rollback(self):
        self.session.rollback()


@pytest.fixture
def share_db():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            Role.__table__,
            UserRoleRelation.__table__,
            Department.__table__,
            UserDepartment.__table__,
            PortalWorkbenchViewShare.__table__,
            PortalWorkbenchViewShareRecipient.__table__,
        ],
    )
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    session = SessionLocal()
    session.add_all(
        [
            User(id=1, user_name="zhouyan", real_name="周予安", dept_code="cs", status=1),
            User(id=2, user_name="linxia", real_name="林夏", dept_code="cs", status=1),
            User(id=3, user_name="zhouming", real_name="周明", dept_code="cs", status=1),
            User(id=4, user_name="guqing", real_name="顾清", dept_code="di", status=1),
            User(id=5, user_name="hechuan", real_name="何川", dept_code="cs", status=1),
            User(id=6, user_name="disabled", real_name="停用同事", dept_code="cs", status=0),
            User(id=7, user_name="suwan", real_name="苏晚", dept_code="pd", status=1),
            Department(id=1, code="cs", name="客户成功部", path="/1/", status=1, sort_order=1),
            Department(id=2, code="cs_team", name="客户成功小组", path="/1/2/", status=1, sort_order=1),
            Department(id=3, code="di", name="数据智能部", path="/3/", status=1, sort_order=2),
            Department(id=4, code="old", name="已停用部门", path="/4/", status=0, sort_order=3),
            UserDepartment(id=1, user_id=1, dept_id=1, is_primary=1),
            UserDepartment(id=2, user_id=2, dept_id=1, is_primary=1),
            UserDepartment(id=3, user_id=3, dept_id=2, is_primary=1),
            UserDepartment(id=4, user_id=5, dept_id=1, is_primary=1),
            UserDepartment(id=5, user_id=5, dept_id=2, is_primary=0),
            UserDepartment(id=6, user_id=6, dept_id=1, is_primary=1),
            UserDepartment(id=7, user_id=4, dept_id=3, is_primary=1),
            Role(id=1, code="csm", name="客户成功经理", description="负责续约与客户健康"),
            Role(id=2, code="pm", name="项目管理员", description="维护重点项目"),
            UserRoleRelation(id=1, user_id=1, role_id=1),
            UserRoleRelation(id=2, user_id=2, role_id=1),
            UserRoleRelation(id=3, user_id=3, role_id=1),
            UserRoleRelation(id=4, user_id=4, role_id=2),
            UserRoleRelation(id=5, user_id=5, role_id=1),
            UserRoleRelation(id=6, user_id=5, role_id=2),
            UserRoleRelation(id=7, user_id=6, role_id=1),
        ]
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _source_layout():
    normalized = normalize_and_validate_layout(
        views=[
            {
                "id": "v-source",
                "name": "客户续约作战板",
                "preset": "mixed",
                "widgets": [
                    {
                        "id": "w-notes",
                        "type": "notes",
                        "span": 4,
                        "title": "我的待办",
                        "config": {"items": [{"id": "todo-1", "text": "不能带走"}]},
                    },
                    {
                        "id": "w-md",
                        "type": "markdown_note",
                        "span": 8,
                        "title": "续约说明",
                        "config": {"content": "可分享内容"},
                    },
                ],
            }
        ],
        active_view_id="v-source",
    )
    return {
        **normalized,
        "customized": True,
        "storage_ready": True,
        "revision": 3,
        "updated_at": None,
    }


def _receiver_layout(*, count: int = 1, name: str = "我的日常", invalid: bool = False):
    if invalid:
        return {
            "views": _views(count),
            "active_view_id": "v-1",
            "default_view_id": None,
            "schema_version": 1,
            "customized": False,
            "storage_ready": True,
            "layout_invalid": True,
            "revision": 2,
        }
    views = _views(count)
    views[0]["name"] = name
    normalized = normalize_and_validate_layout(
        views=views,
        active_view_id="v-1",
    )
    return {
        **normalized,
        "customized": True,
        "storage_ready": True,
        "revision": 2,
        "updated_at": None,
    }


def _fake_saved_layout(
    *,
    user_id=None,
    views,
    active_view_id,
    expected_revision,
    default_view_id=None,
    **_kwargs,
):
    normalized = normalize_and_validate_layout(
        views=views,
        active_view_id=active_view_id,
        default_view_id=default_view_id,
    )
    return {
        **normalized,
        "customized": True,
        "storage_ready": True,
        "revision": expected_revision + 1,
        "updated_at": None,
    }


@pytest.mark.asyncio
async def test_search_targets_supports_people_departments_and_roles(share_db):
    db = AsyncSessionAdapter(share_db)

    users = await search_share_targets(
        db, user_id=1, target_type="user", keyword="林", limit=30
    )
    assert [item["name"] for item in users["items"]] == ["林夏"]
    assert users["items"][0]["department"] == "客户成功部"

    departments = await search_share_targets(
        db, user_id=1, target_type="department", keyword="客户成功", limit=30
    )
    counts = {item["name"]: item["member_count"] for item in departments["items"]}
    # 部门按子树计算；u6 停用、u1 是分享人，均不计入。
    assert counts["客户成功部"] == 3
    assert counts["客户成功小组"] == 2

    roles = await search_share_targets(
        db, user_id=1, target_type="role", keyword="客户成功", limit=30
    )
    assert roles["items"][0]["name"] == "客户成功经理"
    assert roles["items"][0]["member_count"] == 3


@pytest.mark.asyncio
async def test_resolve_share_recipients_unions_scope_and_excludes_self(share_db):
    db = AsyncSessionAdapter(share_db)
    scope = await resolve_share_recipients(
        db,
        source_user_id=1,
        user_ids=[4],
        department_ids=[1],
        role_ids=[1, 2],
    )
    assert scope.recipient_ids == [2, 3, 4, 5]
    by_type = {target["type"]: target for target in scope.targets}
    assert by_type["user"]["name"] == "顾清"
    assert by_type["department"]["name"] == "客户成功部"
    assert by_type["department"]["member_count"] == 3

    with pytest.raises(WorkbenchViewShareValidationError, match="不能分享给自己"):
        await resolve_share_recipients(
            db, source_user_id=1, user_ids=[1], department_ids=[], role_ids=[]
        )
    with pytest.raises(WorkbenchViewShareValidationError, match="停用"):
        await resolve_share_recipients(
            db, source_user_id=1, user_ids=[6], department_ids=[], role_ids=[]
        )
    with pytest.raises(WorkbenchViewShareValidationError, match="部门"):
        await resolve_share_recipients(
            db, source_user_id=1, user_ids=[], department_ids=[4], role_ids=[]
        )


@pytest.mark.asyncio
async def test_preview_share_targets_reports_deduplicated_count(share_db):
    db = AsyncSessionAdapter(share_db)
    result = await preview_share_targets(
        db,
        user_id=1,
        user_ids=[4],
        department_ids=[1],
        role_ids=[1, 2],
    )
    assert result["recipient_count"] == 4
    assert result["max_recipients"] == 200
    assert result["allowed"] is True


@pytest.mark.asyncio
async def test_share_target_limit_is_fifty_per_type(share_db):
    db = AsyncSessionAdapter(share_db)
    with pytest.raises(WorkbenchViewShareValidationError, match="每类接收对象最多"):
        await resolve_share_recipients(
            db,
            source_user_id=1,
            user_ids=list(range(2, 53)),
            department_ids=[],
            role_ids=[],
        )


@pytest.mark.asyncio
async def test_preview_and_send_enforce_two_hundred_recipient_cap(share_db):
    departments = [
        Department(
            id=100 + index,
            code=f"bulk_{index}",
            name=f"批量部门 {index}",
            path=f"/{100 + index}/",
            status=1,
            sort_order=index,
        )
        for index in range(5)
    ]
    users = [
        User(
            id=1000 + index,
            user_name=f"bulk_{index}",
            real_name=f"批量同事 {index}",
            dept_code=f"bulk_{index % 5}",
            status=1,
        )
        for index in range(200)
    ]
    memberships = [
        UserDepartment(
            id=1000 + index,
            user_id=1000 + index,
            dept_id=100 + (index % 5),
            is_primary=1,
        )
        for index in range(200)
    ]
    share_db.add_all([*departments, *users, *memberships])
    share_db.commit()
    db = AsyncSessionAdapter(share_db)
    selected_departments = [100, 101, 102, 103, 104]

    allowed = await preview_share_targets(
        db,
        user_id=1,
        user_ids=[],
        department_ids=selected_departments,
        role_ids=[],
    )
    assert allowed["recipient_count"] == 200
    assert allowed["allowed"] is True

    share_db.add_all(
        [
            User(
                id=1200,
                user_name="bulk_extra",
                real_name="批量同事 200",
                dept_code="bulk_0",
                status=1,
            ),
            UserDepartment(id=1200, user_id=1200, dept_id=100, is_primary=1),
        ]
    )
    share_db.commit()

    over = await preview_share_targets(
        db,
        user_id=1,
        user_ids=[],
        department_ids=selected_departments,
        role_ids=[],
    )
    assert over["recipient_count"] == 201
    assert over["allowed"] is False
    with pytest.raises(WorkbenchViewShareValidationError, match="单次最多分享给 200 人"):
        await create_view_share(
            db,
            user={"user_id": 1},
            view_id="v-source",
            department_ids=selected_departments,
        )


@pytest.mark.asyncio
async def test_department_subtree_keeps_enabled_accounts_under_disabled_department(
    share_db,
):
    """需求只排除停用账号；部门停用不应静默吞掉下级部门里的启用同事。"""
    share_db.add_all(
        [
            Department(
                id=5,
                code="cs_old_team",
                name="已停用小组",
                path="/1/5/",
                status=0,
                sort_order=2,
            ),
            User(
                id=8,
                user_name="submember",
                real_name="子部门同事",
                dept_code="cs_old_team",
                status=1,
            ),
            UserDepartment(id=8, user_id=8, dept_id=5, is_primary=1),
        ]
    )
    share_db.commit()
    db = AsyncSessionAdapter(share_db)

    departments = await search_share_targets(
        db, user_id=1, target_type="department", keyword="客户成功", limit=30
    )
    counts = {item["name"]: item["member_count"] for item in departments["items"]}
    assert counts["客户成功部"] == 4

    scope = await resolve_share_recipients(
        db,
        source_user_id=1,
        user_ids=[],
        department_ids=[1],
        role_ids=[],
    )
    assert 8 in scope.recipient_ids
    assert scope.targets[0]["member_count"] == 4


@pytest.mark.asyncio
async def test_create_share_saves_batch_snapshot_and_notifies_each_recipient(
    share_db, monkeypatch
):
    db = AsyncSessionAdapter(share_db)
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_source_layout()),
    )
    notify = AsyncMock(return_value=object())
    monkeypatch.setattr(PortalNotificationService, "create", notify)

    result = await create_view_share(
        db,
        user={"user_id": 1, "user_name": "zhouyan", "real_name": "周予安"},
        view_id="v-source",
        user_ids=[4],
        department_ids=[1],
        role_ids=[1],
        message="  下周启动 Q1 续约，这版把风险队列和跟进节奏放到了一起。  ",
    )

    assert result["recipient_count"] == 4
    assert result["view_name"] == "客户续约作战板"
    batches = share_db.scalars(select(PortalWorkbenchViewShare)).all()
    assert len(batches) == 1
    batch = batches[0]
    assert batch.source_view_id == "v-source"
    assert batch.message == "下周启动 Q1 续约，这版把风险队列和跟进节奏放到了一起。"
    assert len(batch.targets_json) == 3
    notes = next(w for w in batch.snapshot_json["widgets"] if w["id"] == "w-notes")
    assert notes["config"] == {}

    recipients = share_db.scalars(
        select(PortalWorkbenchViewShareRecipient).where(
            PortalWorkbenchViewShareRecipient.share_id == result["id"]
        )
    ).all()
    assert {row.target_user_id for row in recipients} == {2, 3, 4, 5}
    assert all(row.status == "PENDING" for row in recipients)
    assert notify.await_count == 4
    first_notify = notify.await_args_list[0].kwargs
    assert first_notify["category"] == "workbench_view_share"
    assert first_notify["resource_type"] == "workbench_view_share"
    assert first_notify["metadata"]["target_tab"] == "received"


@pytest.mark.asyncio
async def test_create_share_rejects_missing_source_view_and_long_message(
    share_db, monkeypatch
):
    db = AsyncSessionAdapter(share_db)
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_source_layout()),
    )
    monkeypatch.setattr(PortalNotificationService, "create", AsyncMock())

    with pytest.raises(WorkbenchViewShareNotFoundError):
        await create_view_share(
            db,
            user={"user_id": 1},
            view_id="v-missing",
            user_ids=[2],
            department_ids=[],
            role_ids=[],
            message=None,
        )
    with pytest.raises(WorkbenchViewShareValidationError, match="附言"):
        await create_view_share(
            db,
            user={"user_id": 1},
            view_id="v-source",
            user_ids=[2],
            department_ids=[],
            role_ids=[],
            message="x" * 121,
        )


@pytest.mark.asyncio
async def test_sent_received_lists_and_summary_share_the_same_snapshot(
    share_db, monkeypatch
):
    db = AsyncSessionAdapter(share_db)
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_source_layout()),
    )
    monkeypatch.setattr(PortalNotificationService, "create", AsyncMock())
    created = await create_view_share(
        db,
        user={"user_id": 1},
        view_id="v-source",
        user_ids=[4],
        department_ids=[1],
        role_ids=[1],
        message="一起跟进续约",
    )

    sent = await list_sent_shares(db, user_id=1)
    assert sent["total"] == 1
    sent_item = sent["items"][0]
    assert sent_item["id"] == created["id"]
    assert sent_item["recipient_count"] == 4
    assert sent_item["saved_count"] == 0
    assert sent_item["pending_count"] == 4
    assert {target["type"] for target in sent_item["targets"]} == {
        "user",
        "department",
        "role",
    }

    received = await list_received_shares(db, user_id=2, status="all")
    assert received["pending_count"] == 1
    assert received["total"] == 1
    item = received["items"][0]
    assert item["status"] == "PENDING"
    assert item["source_real_name"] == "周予安"
    assert item["source_department"] == "客户成功部"
    assert item["view"]["name"] == "客户续约作战板"
    assert item["message"] == "一起跟进续约"
    assert "targets" not in item

    summary = await share_summary(db, user_id=2)
    assert summary["received_pending"] == 1
    assert (await share_summary(db, user_id=1))["sent_total"] == 1


@pytest.mark.asyncio
async def test_accept_share_appends_named_view_and_notifies_sender(
    share_db, monkeypatch
):
    db = AsyncSessionAdapter(share_db)
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_source_layout()),
    )
    monkeypatch.setattr(PortalNotificationService, "create", AsyncMock())
    await create_view_share(
        db,
        user={"user_id": 1, "real_name": "周予安"},
        view_id="v-source",
        user_ids=[],
        department_ids=[1],
        role_ids=[],
        message="这份视图适合直接跟进续约",
    )
    recipient = share_db.scalars(
        select(PortalWorkbenchViewShareRecipient).where(
            PortalWorkbenchViewShareRecipient.target_user_id == 2
        )
    ).one()
    receiver_layout = _receiver_layout(name="我的日常")
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=receiver_layout),
    )
    save_layout = AsyncMock(
        side_effect=lambda _db, **kwargs: _fake_saved_layout(**kwargs)
    )
    monkeypatch.setattr(WorkbenchLayoutService, "save_layout", save_layout)
    notify = AsyncMock(return_value=object())
    monkeypatch.setattr(PortalNotificationService, "create", notify)

    result = await accept_view_share(
        db,
        user={"user_id": 2, "real_name": "林夏"},
        share_id=recipient.id,
        name="我的日常",
    )

    assert result["saved_view_name"] == "我的日常 2"
    assert result["saved_view_id"] == result["layout"]["active_view_id"]
    assert len(result["layout"]["views"]) == 2
    assert result["layout"]["revision"] == 3
    assert save_layout.await_count == 1
    save_kwargs = save_layout.await_args.kwargs
    assert save_kwargs["expected_revision"] == 2
    assert save_kwargs["active_view_id"] == result["saved_view_id"]
    assert save_kwargs["user_id"] == 2
    moved = next(
        view for view in result["layout"]["views"]
        if view["id"] == result["saved_view_id"]
    )
    assert moved["name"] == "我的日常 2"
    assert any(widget["type"] == "notes" for widget in moved["widgets"])
    assert all(widget["config"] == {} for widget in moved["widgets"] if widget["type"] == "notes")
    assert {widget["id"] for widget in moved["widgets"]}.isdisjoint(
        {"w-notes", "w-md"}
    )

    share_db.refresh(recipient)
    assert recipient.status == "ACCEPTED"
    assert recipient.accepted_view_id == result["saved_view_id"]
    assert recipient.responded_at is not None
    assert notify.await_count == 1
    notification = notify.await_args.kwargs
    assert notification["category"] == "workbench_view_share_result"
    assert notification["metadata"]["target_tab"] == "sent"
    assert notification["user_id"] == 1
    summary = await share_summary(db, user_id=2)
    assert summary["received_pending"] == 0
    pending_filter = await list_received_shares(db, user_id=2, status="PENDING")
    assert pending_filter["items"] == []
    assert pending_filter["pending_count"] == 0
    assert pending_filter["total"] == 0
    accepted_filter = await list_received_shares(db, user_id=2, status="ACCEPTED")
    assert accepted_filter["total"] == 1


@pytest.mark.asyncio
async def test_accept_share_guards_ownership_status_and_view_limit(
    share_db, monkeypatch
):
    db = AsyncSessionAdapter(share_db)
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_source_layout()),
    )
    monkeypatch.setattr(PortalNotificationService, "create", AsyncMock())
    await create_view_share(
        db,
        user={"user_id": 1},
        view_id="v-source",
        user_ids=[],
        department_ids=[1],
        role_ids=[],
        message=None,
    )
    recipient = share_db.scalars(
        select(PortalWorkbenchViewShareRecipient).where(
            PortalWorkbenchViewShareRecipient.target_user_id == 2
        )
    ).one()
    with pytest.raises(WorkbenchViewSharePermissionError):
        await accept_view_share(
            db,
            user={"user_id": 3},
            share_id=recipient.id,
            name=None,
        )
    with pytest.raises(WorkbenchViewShareNotFoundError):
        await accept_view_share(db, user={"user_id": 2}, share_id="missing", name=None)

    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_receiver_layout(count=MAX_VIEWS)),
    )
    save_layout = AsyncMock()
    monkeypatch.setattr(WorkbenchLayoutService, "save_layout", save_layout)
    with pytest.raises(WorkbenchViewShareConflictError):
        await accept_view_share(
            db,
            user={"user_id": 2},
            share_id=recipient.id,
            name=None,
        )
    assert save_layout.await_count == 0
    share_db.refresh(recipient)
    assert recipient.status == "PENDING"


@pytest.mark.asyncio
async def test_accept_share_maps_layout_conflict_and_rejects_corrupt_layout(
    share_db, monkeypatch
):
    db = AsyncSessionAdapter(share_db)
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_source_layout()),
    )
    monkeypatch.setattr(PortalNotificationService, "create", AsyncMock())
    await create_view_share(
        db,
        user={"user_id": 1},
        view_id="v-source",
        user_ids=[2],
        department_ids=[],
        role_ids=[],
        message=None,
    )
    recipient = share_db.scalars(
        select(PortalWorkbenchViewShareRecipient).where(
            PortalWorkbenchViewShareRecipient.target_user_id == 2
        )
    ).one()

    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_receiver_layout(invalid=True)),
    )
    with pytest.raises(WorkbenchViewShareConflictError):
        await accept_view_share(
            db, user={"user_id": 2}, share_id=recipient.id, name=None
        )

    monkeypatch.setattr(
        WorkbenchLayoutService,
        "get_layout",
        AsyncMock(return_value=_receiver_layout()),
    )
    monkeypatch.setattr(
        WorkbenchLayoutService,
        "save_layout",
        AsyncMock(side_effect=WorkbenchLayoutConflictError("revision conflict")),
    )
    with pytest.raises(WorkbenchViewShareConflictError):
        await accept_view_share(
            db, user={"user_id": 2}, share_id=recipient.id, name=None
        )
