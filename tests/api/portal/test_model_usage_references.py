from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.portal.endpoints.models import (
    _build_agent_model_reference,
    _build_role_whitelist_reference,
    _build_user_whitelist_reference,
    _collect_model_reference_counts,
    _collect_model_references,
    _collect_model_whitelist_references,
    _delete_model_record,
    _should_include_agent_model_reference,
)


pytestmark = pytest.mark.no_infrastructure


class _Scalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _Scalars(self._rows)

    def all(self):
        return list(self._rows)


class _SequencedSession:
    """按 execute 调用顺序返回结果，并记录全部语句，供 SQL 断言。"""

    def __init__(self, results):
        self._results = list(results)
        self.statements = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        return self._results.pop(0)


def test_build_agent_model_reference_includes_navigation_and_status_metadata():
    version = SimpleNamespace(
        id="version-1",
        version_number=3,
        status="PUBLISHED",
    )
    agent = SimpleNamespace(
        id="agent-1",
        name="data-assistant",
        display_name="数据助手",
        is_enabled=True,
    )

    reference = _build_agent_model_reference(version, agent, ["主模型", "合成模型"])

    assert reference == {
        "kind": "agent_version",
        "key": "主模型,合成模型",
        "label": "智能体「数据助手」v3",
        "detail": "主模型、合成模型",
        "agent_id": "agent-1",
        "agent_name": "data-assistant",
        "version_id": "version-1",
        "version_number": 3,
        "version_status": "PUBLISHED",
        "agent_enabled": True,
    }


def test_archived_agent_versions_are_excluded_from_model_references():
    assert _should_include_agent_model_reference(SimpleNamespace(status="PUBLISHED")) is True
    assert _should_include_agent_model_reference(SimpleNamespace(status="DRAFT")) is True
    assert _should_include_agent_model_reference(SimpleNamespace(status="ARCHIVED")) is False


def test_build_agent_model_reference_normalizes_version_status_case():
    version = SimpleNamespace(id="version-1", version_number=1, status="published")
    agent = SimpleNamespace(
        id="agent-1", name="data-assistant", display_name="数据助手", is_enabled=True
    )

    reference = _build_agent_model_reference(version, agent, ["主模型"])

    assert reference["version_status"] == "PUBLISHED"


def test_build_role_whitelist_reference_includes_whitelist_metadata():
    role = SimpleNamespace(id=3, name="研发工程师", code="developer")

    reference = _build_role_whitelist_reference(
        role, member_count=12, whitelist_model_count=2
    )

    assert reference == {
        "kind": "role_whitelist",
        "key": "role:3",
        "label": "角色「研发工程师」",
        "detail": "白名单共 2 个模型 · 12 名成员",
        "role_id": "3",
        "role_name": "研发工程师",
        "role_code": "developer",
        "member_count": 12,
        "whitelist_model_count": 2,
    }


def test_build_user_whitelist_reference_uses_real_name_and_department():
    user = SimpleNamespace(id=7, user_name="zhangmin", real_name="张敏")

    assert _build_user_whitelist_reference(user, "数据平台部") == {
        "kind": "user_whitelist",
        "key": "user:7",
        "label": "用户「张敏」",
        "detail": "@zhangmin · 数据平台部",
        "user_id": "7",
        "username": "zhangmin",
        "display_name": "张敏",
        "dept_name": "数据平台部",
    }

    # 没有姓名时退回账号名；没有部门时不拼接多余分隔符
    fallback = _build_user_whitelist_reference(
        SimpleNamespace(id=8, user_name="liwei", real_name=None)
    )
    assert fallback["label"] == "用户「liwei」"
    assert fallback["detail"] == "@liwei"
    assert fallback["dept_name"] == ""


@pytest.mark.asyncio
async def test_collect_model_whitelist_references_returns_roles_and_users(monkeypatch):
    from app.services.permission_service import PermissionService

    async def _no_global_scope(self, agent_id):
        assert agent_id is None
        return ()

    monkeypatch.setattr(PermissionService, "_agent_scope_filters", _no_global_scope)
    session = _SequencedSession([
        # 1) model 白名单权限行（角色 3 + 用户 7）
        _Result([
            SimpleNamespace(role_id=3, user_id=None),
            SimpleNamespace(role_id=None, user_id=7),
        ]),
        # 2) 角色信息
        _Result([SimpleNamespace(id=3, name="研发工程师", code="developer")]),
        # 3) 角色成员数
        _Result([(3, 12)]),
        # 4) 该角色白名单勾选的模型（含重复行，需去重）
        _Result([
            (3, "qwen2.5-72b-instruct"),
            (3, "deepseek-v3"),
            (3, "qwen2.5-72b-instruct"),
        ]),
        # 5) 用户信息
        _Result([SimpleNamespace(id=7, user_name="zhangmin", real_name="张敏")]),
        # 6) 用户主部门名
        _Result([(7, "数据平台部")]),
    ])
    model = SimpleNamespace(model_id="qwen2.5-72b-instruct", name="通义千问 2.5 72B")

    references = await _collect_model_whitelist_references(session, model)

    assert references == [
        {
            "kind": "role_whitelist",
            "key": "role:3",
            "label": "角色「研发工程师」",
            "detail": "白名单共 2 个模型 · 12 名成员",
            "role_id": "3",
            "role_name": "研发工程师",
            "role_code": "developer",
            "member_count": 12,
            "whitelist_model_count": 2,
        },
        {
            "kind": "user_whitelist",
            "key": "user:7",
            "label": "用户「张敏」",
            "detail": "@zhangmin · 数据平台部",
            "user_id": "7",
            "username": "zhangmin",
            "display_name": "张敏",
            "dept_name": "数据平台部",
        },
    ]

    permission_sql = str(
        session.statements[0].compile(compile_kwargs={"literal_binds": True})
    )
    # 白名单只按 model_id 业务标识匹配，不能拿模型展示名去碰
    assert "resource_id = 'qwen2.5-72b-instruct'" in permission_sql
    assert "resource_type = 'model'" in permission_sql
    assert "通义千问" not in permission_sql


@pytest.mark.asyncio
async def test_collect_model_whitelist_references_skips_empty_model_id():
    session = _SequencedSession([])

    references = await _collect_model_whitelist_references(
        session, SimpleNamespace(model_id="", name="某模型")
    )

    assert references == []
    assert session.statements == []


@pytest.mark.asyncio
async def test_collect_model_references_appends_whitelist_references(monkeypatch):
    from app.api.portal.endpoints import models as models_module

    whitelist_reference = {
        "kind": "role_whitelist",
        "key": "role:3",
        "label": "角色「研发工程师」",
        "detail": "白名单共 2 个模型 · 12 名成员",
    }

    async def _fake_whitelist(db, model):
        return [whitelist_reference]

    monkeypatch.setattr(
        models_module, "_collect_model_whitelist_references", _fake_whitelist
    )
    session = _SequencedSession([_Result([]), _Result([])])
    model = SimpleNamespace(model_id="qwen2.5-72b-instruct", name="通义千问 2.5 72B")

    references = await _collect_model_references(session, model)

    assert references == [whitelist_reference]


@pytest.mark.asyncio
async def test_collect_model_reference_counts_matches_per_model_semantics(monkeypatch):
    from app.services.permission_service import PermissionService

    async def _no_global_scope(self, agent_id):
        assert agent_id is None
        return ()

    monkeypatch.setattr(PermissionService, "_agent_scope_filters", _no_global_scope)
    models = [
        SimpleNamespace(id="m1", model_id="qwen2.5-72b-instruct", name="通义千问 2.5 72B"),
        SimpleNamespace(id="m2", model_id="deepseek-v3", name="DeepSeek-V3"),
        SimpleNamespace(id="m3", model_id="qwen-max", name="通义千问 Max"),
    ]
    session = _SequencedSession([
        # 1) 系统配置：按 model_id 与展示名各命中一次 → m1 +2
        _Result([
            ("llm_model_name", "qwen2.5-72b-instruct"),
            ("embed_model_name", "通义千问 2.5 72B"),
        ]),
        # 2) 智能体版本：m1 主/合成同指只算 1 条；m2 +1；归档不计
        _Result([
            ("PUBLISHED", "qwen2.5-72b-instruct", "qwen2.5-72b-instruct"),
            ("DRAFT", "deepseek-v3", None),
            ("ARCHIVED", "qwen-max", None),
        ]),
        # 3) 白名单权限行：重复行去重；悬挂角色/用户不计；展示名不命中
        _Result([
            ("qwen2.5-72b-instruct", 3, None),
            ("qwen2.5-72b-instruct", 3, None),
            ("qwen2.5-72b-instruct", 99, None),
            ("deepseek-v3", None, 7),
            ("deepseek-v3", None, 88),
            ("通义千问 Max", 3, None),
        ]),
        # 4) 存在的角色 / 用户
        _Result([3]),
        _Result([7]),
    ])

    counts = await _collect_model_reference_counts(session, models)

    assert counts == {"m1": 4, "m2": 2, "m3": 0}
    whitelist_sql = str(
        session.statements[2].compile(compile_kwargs={"literal_binds": True})
    )
    assert "qwen2.5-72b-instruct" in whitelist_sql
    assert "通义千问 Max" not in whitelist_sql


@pytest.mark.asyncio
async def test_collect_model_reference_counts_case_insensitive_lookup_matches_references(
    monkeypatch,
):
    """MySQL 非 binary 排序规则下 SQL 会大小写不敏感命中，Python 查表必须同口径。"""
    from app.services.permission_service import PermissionService

    async def _no_global_scope(self, agent_id):
        assert agent_id is None
        return ()

    monkeypatch.setattr(PermissionService, "_agent_scope_filters", _no_global_scope)
    model = SimpleNamespace(id="m1", model_id="gpt-4o", name="GPT-4o 展示名")

    count_session = _SequencedSession([
        _Result([("llm_model_name", "GPT-4O")]),
        _Result([("PUBLISHED", "GPT-4O", None)]),
        _Result([("GPT-4O", 3, None), ("GPT-4O", None, 7)]),
        _Result([3]),
        _Result([7]),
    ])
    counts = await _collect_model_reference_counts(count_session, [model])

    version = SimpleNamespace(
        id="v1",
        version_number=1,
        status="PUBLISHED",
        model_name="GPT-4O",
        synthesis_model_name=None,
    )
    agent = SimpleNamespace(id="a1", name="assistant", display_name="助手", is_enabled=True)
    ref_session = _SequencedSession([
        _Result([("llm_model_name", "GPT-4O")]),
        _Result([(version, agent)]),
        _Result([
            SimpleNamespace(role_id=3, user_id=None),
            SimpleNamespace(role_id=None, user_id=7),
        ]),
        _Result([SimpleNamespace(id=3, name="研发工程师", code="developer")]),
        _Result([(3, 5)]),
        _Result([(3, "GPT-4O")]),
        _Result([SimpleNamespace(id=7, user_name="zhangmin", real_name="张敏")]),
        _Result([(7, "数据平台部")]),
    ])
    references = await _collect_model_references(ref_session, model)

    assert counts["m1"] == len(references) == 4
    assert references[0]["detail"] == "GPT-4O"
    assert references[1]["detail"] == "主模型"


@pytest.mark.asyncio
async def test_reference_and_count_queries_join_agents_and_apply_global_scope(monkeypatch):
    from sqlalchemy import text

    from app.services.permission_service import PermissionService

    async def _global_scope(self, agent_id):
        assert agent_id is None
        return (text("agent_id IS NULL"),)

    monkeypatch.setattr(PermissionService, "_agent_scope_filters", _global_scope)
    model = SimpleNamespace(id="m1", model_id="qwen-max", name="通义千问 Max")

    count_session = _SequencedSession([_Result([]), _Result([]), _Result([])])
    await _collect_model_reference_counts(count_session, [model])
    version_sql = str(
        count_session.statements[1].compile(compile_kwargs={"literal_binds": True})
    )
    count_whitelist_sql = str(
        count_session.statements[2].compile(compile_kwargs={"literal_binds": True})
    )
    # 计数版本查询必须与逐模型引用一样 join ai_agents，悬挂版本不能多算
    assert "join" in version_sql.lower() and "ai_agents" in version_sql
    assert "agent_id IS NULL" in count_whitelist_sql

    ref_session = _SequencedSession([_Result([]), _Result([]), _Result([])])
    await _collect_model_references(ref_session, model)
    ref_whitelist_sql = str(
        ref_session.statements[2].compile(compile_kwargs={"literal_binds": True})
    )
    assert "agent_id IS NULL" in ref_whitelist_sql


@pytest.mark.asyncio
async def test_collect_model_reference_counts_handles_empty_models():
    session = _SequencedSession([])

    assert await _collect_model_reference_counts(session, []) == {}
    assert session.statements == []


@pytest.mark.asyncio
async def test_list_models_attaches_reference_counts_only_when_requested(monkeypatch):
    from datetime import datetime

    from app.api.portal.endpoints import models as models_module

    fake_model = SimpleNamespace(
        id="id-1",
        model_id="qwen2.5-72b-instruct",
        name="通义千问 2.5 72B",
        type="llm",
        provider="dashscope",
        is_active=True,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )
    counted: list[int] = []

    async def _fake_counts(db, models):
        counted.append(len(models))
        return {"id-1": 7}

    monkeypatch.setattr(models_module, "_collect_model_reference_counts", _fake_counts)

    responses = await models_module.list_models(
        type=None,
        include_inactive=False,
        scope=None,
        include_reference_counts=True,
        db=_SequencedSession([_Result([fake_model])]),
        user={"id": 1, "role": "admin"},
    )
    assert responses[0].reference_count == 7
    assert counted == [1]

    responses_without_counts = await models_module.list_models(
        type=None,
        include_inactive=False,
        scope=None,
        include_reference_counts=False,
        db=_SequencedSession([_Result([fake_model])]),
        user={"id": 1, "role": "admin"},
    )
    assert responses_without_counts[0].reference_count is None
    assert counted == [1]


def _fake_model_for_response():
    from datetime import datetime

    return SimpleNamespace(
        id="id-1",
        model_id="qwen2.5-72b-instruct",
        name="通义千问 2.5 72B",
        type="llm",
        provider="dashscope",
        is_active=True,
        thinking_enable=False,
        thinking_only=False,
        allow_disable_thinking=True,
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )


@pytest.mark.asyncio
async def test_list_models_hides_reference_counts_without_permission(monkeypatch):
    from app.api.portal.endpoints import models as models_module
    from app.services.permission_service import PermissionService

    checked: list[tuple] = []

    async def _deny(self, user_id, resource_type, resource_id):
        checked.append((user_id, resource_type, resource_id))
        return False

    async def _explode(db, models):
        raise AssertionError("无权限时不应计算引用计数")

    monkeypatch.setattr(PermissionService, "check_permission", _deny)
    monkeypatch.setattr(models_module, "_collect_model_reference_counts", _explode)

    responses = await models_module.list_models(
        type=None,
        include_inactive=False,
        scope=None,
        include_reference_counts=True,
        db=_SequencedSession([_Result([_fake_model_for_response()])]),
        user={"user_id": "7", "role": "user"},
    )

    assert responses[0].reference_count is None
    assert checked == [(7, "element", "element:system:config_save")]


@pytest.mark.asyncio
async def test_list_models_returns_reference_counts_for_permitted_user(monkeypatch):
    from app.api.portal.endpoints import models as models_module
    from app.services.permission_service import PermissionService

    async def _allow(self, user_id, resource_type, resource_id):
        return True

    async def _fake_counts(db, models):
        return {"id-1": 7}

    monkeypatch.setattr(PermissionService, "check_permission", _allow)
    monkeypatch.setattr(models_module, "_collect_model_reference_counts", _fake_counts)

    responses = await models_module.list_models(
        type=None,
        include_inactive=False,
        scope=None,
        include_reference_counts=True,
        db=_SequencedSession([_Result([_fake_model_for_response()])]),
        user={"user_id": "7", "role": "user"},
    )

    assert responses[0].reference_count == 7


@pytest.mark.asyncio
async def test_list_models_skips_reference_counts_for_chat_scope(monkeypatch):
    from app.api.portal.endpoints import models as models_module

    async def _explode(db, models):
        raise AssertionError("scope=chat 不应计算引用计数")

    monkeypatch.setattr(models_module, "_collect_model_reference_counts", _explode)

    responses = await models_module.list_models(
        type=None,
        include_inactive=False,
        scope="chat",
        include_reference_counts=True,
        db=_SequencedSession([_Result([_fake_model_for_response()])]),
        user={"user_id": "1", "role": "admin"},
    )

    assert responses[0].reference_count is None


@pytest.mark.asyncio
async def test_delete_model_record_physically_removes_model():
    db = SimpleNamespace(delete=AsyncMock(), commit=AsyncMock())
    model = SimpleNamespace(id="model-1")

    await _delete_model_record(db, model)

    db.delete.assert_awaited_once_with(model)
    db.commit.assert_awaited_once_with()
