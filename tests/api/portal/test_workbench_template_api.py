import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models.workbench_layout import PortalWorkbenchTemplate
from app.services.workbench_layout_service import (
    WorkbenchLayoutValidationError,
)
from app.services.workbench_template_service import (
    WorkbenchTemplateService,
    normalize_and_validate_template_widgets,
    serialize_template,
)


pytestmark = pytest.mark.no_infrastructure


class _FakeScalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _FakeResult:
    def __init__(self, *, rows=None, scalar=None):
        self._rows = list(rows or [])
        self._scalar = scalar

    def scalars(self):
        return _FakeScalars(self._rows)

    def scalar_one(self):
        if self._scalar is not None:
            return self._scalar
        if len(self._rows) != 1:
            raise RuntimeError("No row found")
        return self._rows[0]

    def scalar_one_or_none(self):
        return self._rows[0] if len(self._rows) == 1 else None


class _FakeTemplateSession:
    """内存版 Session：只覆盖模板服务用到的 SELECT / COUNT / ADD / DELETE。"""

    def __init__(self, rows=None, *, missing_table=False, duplicate_on_flush=False):
        self.rows = list(rows or [])
        self.missing_table = missing_table
        self.duplicate_on_flush = duplicate_on_flush
        self._duplicate_pending = False
        self._next_id = max([int(r.id) for r in self.rows] + [0]) + 1
        self.nested_calls = 0

    @asynccontextmanager
    async def begin_nested(self):
        self.nested_calls += 1
        yield

    async def execute(self, stmt):
        sql = str(stmt).lower()
        if "ai_agent_users" in sql:
            # 模板数量上限使用用户行 FOR UPDATE 串行化；这里不关心返回值。
            return _FakeResult(rows=[1])
        if self.missing_table:
            raise OperationalError(
                "SELECT", {}, Exception("Table 'portal_workbench_templates' doesn't exist")
            )
        params = stmt.compile().params
        user_id = params.get("user_id_1")
        rows = [r for r in self.rows if int(r.user_id) == int(user_id)]
        if "count(" in sql:
            return _FakeResult(scalar=len(rows))
        if "id_1" in params:
            rows = [r for r in rows if int(r.id) == int(params["id_1"])]
        if "order by portal_workbench_templates.updated_at desc" in sql:
            rows.sort(key=lambda r: (r.updated_at, int(r.id)), reverse=True)
        if "offset" in sql:
            if "limit -1" in sql:
                limit = None
                offset = params.get("param_1", 0)
            elif "limit" in sql:
                limit = params.get("param_1")
                offset = params.get("param_2", 0)
            else:
                limit = None
                offset = params.get("param_1", 0)
            rows = rows[offset : offset + limit] if isinstance(limit, int) else rows[offset:]
        else:
            limit = params.get("param_1")
            if isinstance(limit, int):
                rows = rows[:limit]
        return _FakeResult(rows=rows)

    def add(self, row):
        if self.duplicate_on_flush:
            self._duplicate_pending = True
            return
        if row.id is None:
            row.id = self._next_id
            self._next_id += 1
        self.rows.append(row)

    async def flush(self):
        if self.missing_table:
            raise OperationalError(
                "INSERT", {}, Exception("Table 'portal_workbench_templates' doesn't exist")
            )
        if self._duplicate_pending:
            self._duplicate_pending = False
            raise IntegrityError("INSERT", {}, Exception("Duplicate entry"))

    async def delete(self, row):
        self.rows = [r for r in self.rows if int(r.id) != int(row.id)]


def _widgets():
    return normalize_and_validate_template_widgets(
        [{"type": "notes", "title": "我的模板便签", "span": 4, "config": {}}]
    )


def _row(template_id, *, user_id=7, name="销售周报", when=None):
    now = when or datetime(2026, 12, 26, 12, 0, 0)
    return PortalWorkbenchTemplate(
        id=template_id,
        user_id=user_id,
        name=name,
        template_json={"widgets": _widgets()},
        schema_version=1,
        created_at=now,
        updated_at=now,
    )


def test_normalize_template_widgets_reuses_layout_whitelist():
    widgets = normalize_and_validate_template_widgets(
        [
            {"type": "kpi", "title": " 示例指标 ", "span": 5, "config": {}},
            {"type": "notes", "title": "随手记", "config": {}},
        ]
    )
    assert widgets[0]["title"] == "示例指标"
    assert widgets[0]["span"] == 3
    assert widgets[1]["id"] == "w-notes-2"
    with pytest.raises(WorkbenchLayoutValidationError):
        normalize_and_validate_template_widgets([{"type": "unknown_type", "title": "x"}])
    with pytest.raises(WorkbenchLayoutValidationError):
        normalize_and_validate_template_widgets("not-a-list")


def test_normalize_template_widgets_preserves_explicit_hide_header():
    widgets = normalize_and_validate_template_widgets(
        [
            {"type": "notes", "title": "隐藏标题栏的便签", "span": 4, "hide_header": True, "config": {}},
            {"type": "kpi", "title": "普通指标", "span": 4, "hide_header": False, "config": {}},
        ]
    )
    assert widgets[0]["hide_header"] is True
    assert "hide_header" not in widgets[1]


def test_corrupt_template_widgets_are_marked_instead_of_silently_looking_empty():
    row = _row(1)
    row.template_json = {
        "widgets": [
            {"type": "notes", "title": "保留的便签", "span": 4, "config": {}},
            {"type": "legacy_removed_widget", "title": "旧卡片", "span": 4, "config": {}},
        ]
    }

    data = serialize_template(row)

    assert data["invalid"] is True
    assert data["widgets"] == []

    empty = _row(2)
    empty.template_json = {"widgets": []}
    assert serialize_template(empty)["invalid"] is False


@pytest.mark.asyncio
async def test_list_templates_is_user_scoped_and_newest_first():
    old = datetime(2026, 12, 25, 10, 0, 0)
    session = _FakeTemplateSession(
        [
            _row(1, name="旧模板", when=old),
            _row(2, name="新模板", when=old + timedelta(hours=1)),
            _row(9, user_id=8, name="别人的模板", when=old),
        ]
    )

    data = await WorkbenchTemplateService.list_templates(session, user_id=7)

    assert data["storage_ready"] is True
    assert [item["name"] for item in data["items"]] == ["新模板", "旧模板"]
    assert data["items"][0]["widgets"][0]["type"] == "notes"


@pytest.mark.asyncio
async def test_list_templates_returns_empty_when_table_not_migrated():
    data = await WorkbenchTemplateService.list_templates(
        _FakeTemplateSession(missing_table=True), user_id=7
    )
    assert data == {"items": [], "storage_ready": False}


@pytest.mark.asyncio
async def test_create_template_saves_widgets_and_returns_id():
    session = _FakeTemplateSession()

    created = await WorkbenchTemplateService.create_template(
        session,
        user_id=7,
        name="  销售周报  ",
        widgets=[{"type": "notes", "title": "我的模板便签", "span": 4, "config": {}}],
    )

    assert created["name"] == "销售周报"
    assert created["widgets"][0]["type"] == "notes"
    assert session.rows[0].template_json["widgets"][0]["id"] == created["widgets"][0]["id"]


@pytest.mark.asyncio
async def test_create_template_rejects_blank_name():
    with pytest.raises(WorkbenchLayoutValidationError):
        await WorkbenchTemplateService.create_template(
            _FakeTemplateSession(), user_id=7, name="  ", widgets=[]
        )


@pytest.mark.asyncio
async def test_create_template_maps_duplicate_name_to_validation_error():
    session = _FakeTemplateSession(duplicate_on_flush=True)
    with pytest.raises(WorkbenchLayoutValidationError) as exc_info:
        await WorkbenchTemplateService.create_template(
            session, user_id=7, name="重复", widgets=[]
        )
    assert "同名" in str(exc_info.value)


@pytest.mark.asyncio
async def test_create_template_maps_missing_table_to_storage_unavailable():
    from app.services.workbench_layout_service import WorkbenchLayoutStorageUnavailableError

    with pytest.raises(WorkbenchLayoutStorageUnavailableError):
        await WorkbenchTemplateService.create_template(
            _FakeTemplateSession(missing_table=True), user_id=7, name="模板", widgets=[]
        )


@pytest.mark.asyncio
async def test_delete_template_only_deletes_owner_row():
    session = _FakeTemplateSession([_row(1), _row(2, user_id=8)])

    assert await WorkbenchTemplateService.delete_template(
        session, user_id=7, template_id=2
    ) is False
    assert await WorkbenchTemplateService.delete_template(
        session, user_id=7, template_id=1
    ) is True
    assert [int(r.id) for r in session.rows] == [2]


@pytest.mark.asyncio
async def test_template_endpoint_maps_validation_to_400(monkeypatch):
    from app.api.portal.endpoints import workbench

    async def _raise_validation(*args, **kwargs):
        raise WorkbenchLayoutValidationError("模板名称不能为空")

    monkeypatch.setattr(
        workbench.WorkbenchTemplateService, "create_template", _raise_validation
    )
    payload = workbench.WorkbenchTemplateSavePayload(name="模板", widgets=[])
    with pytest.raises(HTTPException) as exc_info:
        await workbench.save_workbench_template(
            payload=payload, user_info={"user_id": "7"}, db=AsyncMock()
        )
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_template_endpoint_delete_missing_maps_404(monkeypatch):
    from app.api.portal.endpoints import workbench

    monkeypatch.setattr(
        workbench.WorkbenchTemplateService,
        "delete_template",
        AsyncMock(return_value=False),
    )
    with pytest.raises(HTTPException) as exc_info:
        await workbench.delete_workbench_template(
            template_id=99, user_info={"user_id": "7"}, db=AsyncMock()
        )
    assert exc_info.value.status_code == 404


def test_template_service_removed_dead_not_found_error_and_ignores_missing_column():
    from app.services import workbench_template_service as service

    assert not hasattr(service, "WorkbenchTemplateNotFoundError")
    assert service._is_template_table_missing_error(
        OperationalError("SELECT", {}, Exception("Table 'portal_workbench_templates' doesn't exist"))
    )
    assert service._is_template_table_missing_error(
        OperationalError("SELECT", {}, Exception('relation "portal_workbench_templates" does not exist'))
    )
    assert not service._is_template_table_missing_error(
        OperationalError(
            "SELECT",
            {},
            Exception("Unknown column 'portal_workbench_templates.extra' in 'field list'"),
        )
    )
    assert not service._is_template_table_missing_error(
        OperationalError(
            "SELECT",
            {},
            Exception('column "extra" of relation "portal_workbench_templates" does not exist'),
        )
    )


@pytest.mark.asyncio
async def test_create_template_enforces_per_user_limit_and_list_applies_limit():
    from app.services.workbench_template_service import MAX_TEMPLATES_PER_USER

    assert MAX_TEMPLATES_PER_USER == 50
    existing = [_row(i + 1, user_id=7, name=f"模板-{i + 1}") for i in range(MAX_TEMPLATES_PER_USER)]
    session = _FakeTemplateSession(existing)

    with pytest.raises(
        WorkbenchLayoutValidationError,
        match=f"最多保存 {MAX_TEMPLATES_PER_USER} 个自定义模板",
    ):
        await WorkbenchTemplateService.create_template(
            session, user_id=7, name="超限模板", widgets=[]
        )

    # 另一用户不受 7 号用户模板数量影响
    created_other = await WorkbenchTemplateService.create_template(
        session, user_id=8, name="八号模板", widgets=[]
    )
    assert created_other["name"] == "八号模板"

    # 数据库已有超过上限的历史数据时，列表仍要能看到全部，避免超限行永久隐藏、
    # 用户无法删除（新建流程已通过用户行锁保证不再产生超限行）。
    session.rows.append(_row(999, user_id=7, name="历史多出来的模板"))
    listed = await WorkbenchTemplateService.list_templates(session, user_id=7)
    assert len(listed["items"]) == MAX_TEMPLATES_PER_USER + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "orig_exc",
    [
        Exception(1062, "Duplicate entry '7-重复' for key 'uk_user_name'"),
        type("MySQLErrnoErr", (Exception,), {"errno": 1062})("mysql unique err"),
        type("PGUniqueErr", (Exception,), {"pgcode": "23505"})("unique violation"),
        type("PGSqlstateErr", (Exception,), {"sqlstate": "23505"})("sqlstate unique"),
        Exception("UNIQUE constraint failed: portal_workbench_templates.user_id, portal_workbench_templates.name"),
        Exception('(pymysql.err.IntegrityError) (1062, "key conflict")'),
        Exception("duplicate key error code (23505)"),
    ],
)
async def test_create_template_maps_only_unique_integrity_errors_to_duplicate_message(orig_exc):
    class _CustomIntegritySession(_FakeTemplateSession):
        async def flush(self):
            raise IntegrityError("INSERT", {}, orig_exc)

    with pytest.raises(WorkbenchLayoutValidationError, match="已有同名模板"):
        await WorkbenchTemplateService.create_template(
            _CustomIntegritySession(), user_id=7, name="重复", widgets=[]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("template_name", "sql_params", "orig_exc"),
    [
        (
            "外键错误",
            {},
            Exception(1452, "Cannot add or update a child row: a foreign key constraint fails"),
        ),
        (
            "报表1062",
            (1062, "报表1062"),
            Exception(
                1452,
                "Cannot add or update a child row: a foreign key constraint fails "
                "(params: user_id=1062, name='报表1062')",
            ),
        ),
        (
            "非空错误",
            {"user_id": 23505},
            type("PGNotNullErr", (Exception,), {"pgcode": "23502"})(
                'null value in column "template_json" violates not-null constraint '
                "DETAIL: Failing row contains (1, 23505, '非空错误')"
            ),
        ),
        (
            "外键23505",
            {"user_id": 23505},
            Exception(
                "insert or update on table portal_workbench_templates violates foreign key "
                "constraint fk_user DETAIL: Key (user_id)=(23505) is not present"
            ),
        ),
    ],
)
async def test_create_template_reraises_non_unique_integrity_error(
    template_name, sql_params, orig_exc
):
    class _FkIntegritySession(_FakeTemplateSession):
        async def flush(self):
            raise IntegrityError("INSERT", sql_params, orig_exc)

    with pytest.raises(IntegrityError):
        await WorkbenchTemplateService.create_template(
            _FkIntegritySession(), user_id=23505, name=template_name, widgets=[]
        )


@pytest.mark.asyncio
async def test_create_template_rejects_invalid_personal_widget_id():
    session = _FakeTemplateSession()
    for widget_type in ("notes", "focus_countdown"):
        with pytest.raises(
            WorkbenchLayoutValidationError,
            match="个人卡片组件 ID 格式无效，仅支持字母、数字、下划线和连字符",
        ):
            await WorkbenchTemplateService.create_template(
                session,
                user_id=7,
                name="含非法个人卡片ID",
                widgets=[{"id": "bad:id", "type": widget_type, "span": 4}],
            )


class _LockedTemplateSession(_FakeTemplateSession):
    """共享模板行的并发会话：用户行 FOR UPDATE 被真实 asyncio.Lock 模拟。"""

    def __init__(self, shared_rows, lock):
        super().__init__()
        self.rows = shared_rows
        self._lock = lock
        self._held = False
        self._next_id = max([int(r.id) for r in shared_rows] + [0]) + 1

    async def execute(self, stmt):
        if "ai_agent_users" in str(stmt).lower() and not self._held:
            await self._lock.acquire()
            self._held = True
        return await super().execute(stmt)

    async def commit(self):
        if self._held:
            self._held = False
            self._lock.release()

    async def rollback(self):
        if self._held:
            self._held = False
            self._lock.release()


@pytest.mark.asyncio
async def test_create_template_limit_is_atomic_under_concurrent_requests():
    from app.services.workbench_template_service import MAX_TEMPLATES_PER_USER

    shared_rows = [
        _row(index + 1, user_id=7, name=f"已有模板-{index + 1}")
        for index in range(MAX_TEMPLATES_PER_USER - 1)
    ]
    lock = asyncio.Lock()

    async def worker(name):
        session = _LockedTemplateSession(shared_rows, lock)
        try:
            await WorkbenchTemplateService.create_template(
                session,
                user_id=7,
                name=name,
                widgets=[],
            )
            await session.commit()
            return "created"
        except WorkbenchLayoutValidationError:
            await session.rollback()
            return "limit"

    results = await asyncio.gather(
        worker("并发模板-A"),
        worker("并发模板-B"),
        worker("并发模板-C"),
    )

    assert results.count("created") == 1
    assert results.count("limit") == 2
    assert len(shared_rows) == MAX_TEMPLATES_PER_USER
