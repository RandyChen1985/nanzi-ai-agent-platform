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
        if self.missing_table:
            raise OperationalError(
                "SELECT", {}, Exception("Table 'portal_workbench_templates' doesn't exist")
            )
        sql = str(stmt).lower()
        params = stmt.compile().params
        user_id = params.get("user_id_1")
        rows = [r for r in self.rows if int(r.user_id) == int(user_id)]
        if "count(" in sql:
            return _FakeResult(scalar=len(rows))
        if "id_1" in params:
            rows = [r for r in rows if int(r.id) == int(params["id_1"])]
        if "order by portal_workbench_templates.updated_at desc" in sql:
            rows.sort(key=lambda r: (r.updated_at, int(r.id)), reverse=True)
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
