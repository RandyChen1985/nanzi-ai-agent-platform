"""智能体绑定数据集「强隔离边界」专项测试。

覆盖核心原则：智能体一旦通过 ``get_dataset_schema.metadata_dataset_ids`` 绑定数据集，
即构成强隔离边界（对普通用户与管理员均生效）：
1. SQL 核心执行终极硬门禁（``execute_sql_query_core``）；
2. 查询后自动维度补全（``DimensionEnrichmentService``）单绑定短路、多绑定仅限集合内；
3. 联邦子查询门禁与补拉 Schema 均服从绑定优先；
4. 经验库 Few-shot 与 ``search_qa_examples`` 按绑定数据集隔离（Local / RAGFlow / 空集 fail-closed）；
5. 关键词规划目录裁剪（绑定覆盖手选 + fail-closed）与 ``tool_gate_wrapper``；
6. 资源摘要（``build_accessible_resource_catalog``）与 ``list_accessible_datasets`` 强隔离口径。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.context import AgentContext, set_agent_context


class _ScalarResult:
    def __init__(self, values):
        self._values = list(values)

    def scalars(self):
        return self

    def all(self):
        return list(self._values)

    def scalar_one_or_none(self):
        return self._values[0] if self._values else None


class _RowsResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)


# ---------------------------------------------------------------------------
# 1. 范围真相源 & execute_sql_query_core 终极硬门禁
# ---------------------------------------------------------------------------


def test_resolve_bound_dataset_scope_ids_ignores_user_mounted() -> None:
    from app.services.ai.metadata_dataset_scope import resolve_bound_dataset_scope_ids

    ctx_unbounded = AgentContext(
        agent_id="a1",
        agent_name="chatbi",
        user_id=1,
        metadata_dataset_ids=["1", "2"],
        bound_metadata_dataset_ids=[],
    )
    ctx_bounded = AgentContext(
        agent_id="a1",
        agent_name="chatbi",
        user_id=1,
        metadata_dataset_ids=["1"],
        bound_metadata_dataset_ids=["10", "bad", "10", "20"],
    )

    set_agent_context(ctx_unbounded)
    try:
        assert resolve_bound_dataset_scope_ids() == []
    finally:
        set_agent_context(None)

    set_agent_context(ctx_bounded)
    try:
        assert resolve_bound_dataset_scope_ids() == ["10", "20"]
    finally:
        set_agent_context(None)


@pytest.mark.asyncio
async def test_execute_sql_query_core_blocks_unbound_dataset_even_for_admin(monkeypatch) -> None:
    """终极硬门禁：管理员在已绑定智能体内也不得查询范围外数据集。"""
    from app.services.metadata_service import MetadataService
    from app.services.sql_query_execution_service import execute_sql_query_core

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=True,
        bound_metadata_dataset_ids=["10"],
    )

    ds_other = SimpleNamespace(
        id=20,
        name="other_ds",
        display_name="其他数据集",
        enable_data_perm=False,
        row_filter_config=None,
    )
    monkeypatch.setattr(
        MetadataService,
        "get_dataset_by_name",
        AsyncMock(return_value=ds_other),
    )

    session = AsyncMock()
    session.execute = AsyncMock(
        side_effect=[
            _ScalarResult([10]),
            _RowsResult([(10, "bound_ds", "已绑定数据集")]),
        ]
    )

    set_agent_context(ctx)
    try:
        result = await execute_sql_query_core(
            session,
            sql="SELECT 1",
            data_source="mysql_oa",
            dataset_name="other_ds",
            user_id=1,
            is_admin=True,
            agent_context=ctx,
            dry_run=True,
        )
    finally:
        set_agent_context(None)

    assert "[Permission Denied]" in result
    assert "已绑定数据集" in result
    assert "other_ds" in result


@pytest.mark.asyncio
async def test_execute_sql_query_core_fail_closed_when_bound_dataset_missing(monkeypatch) -> None:
    """智能体绑定的数据集已被删除时，fail-closed 拒绝执行。"""
    from app.services.metadata_service import MetadataService
    from app.services.sql_query_execution_service import execute_sql_query_core

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=True,
        bound_metadata_dataset_ids=["999"],
    )
    ds_any = SimpleNamespace(
        id=20,
        name="any_ds",
        display_name="任意数据集",
        enable_data_perm=False,
        row_filter_config=None,
    )
    monkeypatch.setattr(MetadataService, "get_dataset_by_name", AsyncMock(return_value=ds_any))

    session = AsyncMock()
    session.execute = AsyncMock(return_value=_ScalarResult([]))

    set_agent_context(ctx)
    try:
        result = await execute_sql_query_core(
            session,
            sql="SELECT 1",
            data_source="mysql_oa",
            dataset_name="any_ds",
            user_id=1,
            is_admin=True,
            agent_context=ctx,
            dry_run=True,
        )
    finally:
        set_agent_context(None)

    assert "[Permission Denied]" in result
    assert "已不存在或不可用" in result


# ---------------------------------------------------------------------------
# 2. DimensionEnrichmentService 维度自动补全受强隔离边界约束
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dimension_enrichment_skips_cross_dataset_when_single_bound(monkeypatch) -> None:
    """单数据集绑定时，维度补全直接短路跳过，不扫描或查询任何其他数据集。"""
    from app.services.ai.dimension_enrichment_service import DimensionEnrichmentService

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=True,
        bound_metadata_dataset_ids=["10"],
    )
    source_ds = SimpleNamespace(id=10, name="sales_ds", status=1)

    session = AsyncMock()
    # 1) resolve_bound_dataset_id_set -> [10]
    # 2) _load_relation_candidates -> source_ds (id=10) -> 短路，不再查 MetaRelationship
    # 3) _load_inferred_candidates -> len(allowed_dataset_ids) <= 1 -> 直接返回 []，不再查 MetaDataset
    session.execute = AsyncMock(
        side_effect=[
            _ScalarResult([10]),
            _ScalarResult([source_ds]),
        ]
    )

    query_spy = AsyncMock(return_value={})
    monkeypatch.setattr(DimensionEnrichmentService, "_query_dimension_values", query_spy)

    payload = {
        "columns": [{"name": "user_id"}, {"name": "amount"}],
        "items": [[101, 500]],
    }
    res = await DimensionEnrichmentService.enrich_sql_result(
        session,
        result_payload=payload,
        source_dataset_name="sales_ds",
        user_id=1,
        is_admin=True,
        agent_context=ctx,
    )

    assert res.applied is False
    assert query_spy.await_count == 0
    # 仅执行了 2 次 DB 查询（绑定解析 + 源数据集），未触碰全库维表
    assert session.execute.await_count == 2


@pytest.mark.asyncio
async def test_dimension_enrichment_multi_bound_filters_out_unbound_relations(monkeypatch) -> None:
    """多数据集绑定 {10, 20} 时，只允许关系补全 20，过滤掉未绑定的 30。"""
    from app.services.ai.dimension_enrichment_service import DimensionEnrichmentService

    source_ds = SimpleNamespace(id=10, name="sales_ds", status=1)
    source_tbl = SimpleNamespace(physical_name="orders", dataset_id=10, status=1, columns=[])

    target_ds_allowed = SimpleNamespace(id=20, name="hr_ds", data_source="mysql_hr", status=1)
    target_tbl_allowed = SimpleNamespace(
        physical_name="employees",
        dataset_id=20,
        status=1,
        dataset=target_ds_allowed,
        columns=[
            SimpleNamespace(physical_name="user_id", term="用户ID", description=""),
            SimpleNamespace(physical_name="real_name", term="姓名", description=""),
        ],
    )
    target_ds_unbound = SimpleNamespace(id=30, name="secret_ds", data_source="mysql_sec", status=1)
    target_tbl_unbound = SimpleNamespace(
        physical_name="secret_depts",
        dataset_id=30,
        status=1,
        dataset=target_ds_unbound,
        columns=[
            SimpleNamespace(physical_name="dept_id", term="部门ID", description=""),
            SimpleNamespace(physical_name="dept_name", term="部门名", description=""),
        ],
    )

    rel_allowed = SimpleNamespace(
        source_table=source_tbl,
        target_table=target_tbl_allowed,
        join_condition="orders.user_id = employees.user_id",
    )
    rel_unbound = SimpleNamespace(
        source_table=source_tbl,
        target_table=target_tbl_unbound,
        join_condition="orders.dept_id = secret_depts.dept_id",
    )

    session = AsyncMock()
    session.execute = AsyncMock(
        side_effect=[
            _ScalarResult([source_ds]),
            _ScalarResult([rel_allowed, rel_unbound]),
        ]
    )

    with patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="mysql_default")):
        candidates = await DimensionEnrichmentService._load_relation_candidates(
            session,
            source_dataset_name="sales_ds",
            user_id=1,
            is_admin=True,
            allowed_dataset_ids={10, 20},
        )

    assert len(candidates) == 1
    assert candidates[0].target_dataset_name == "hr_ds"


# ---------------------------------------------------------------------------
# 3. 联邦子查询门禁 & 联邦补拉 Schema 均服从强绑定优先
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_federated_subquery_gate_blocks_unbound_dataset() -> None:
    from app.services.ai.executors.federated_subquery_gates import (
        validate_federated_subquery_before_execute,
    )

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=True,
        bound_metadata_dataset_ids=["10"],
    )
    session = AsyncMock()
    session.execute = AsyncMock(return_value=_ScalarResult([10]))

    runner = SimpleNamespace(execution_options={})
    unbound_ds = SimpleNamespace(id=20, name="other_ds", data_source="mysql_other")

    set_agent_context(ctx)
    try:
        err = await validate_federated_subquery_before_execute(
            runner,
            session=session,
            sub_sql="SELECT * FROM other_tbl LIMIT 10",
            dataset=unbound_ds,
            schema_output="",
            sql_query_binding=None,
            user_question="查其他数据",
        )
    finally:
        set_agent_context(None)

    assert err is not None
    assert "[Permission Denied]" in err
    assert "other_ds" in err


@pytest.mark.asyncio
async def test_federated_repair_schema_refresh_uses_bound_scope_over_mounted(monkeypatch) -> None:
    """联邦 SQL 修复补拉 Schema 时，即使手选了 20，也必须传智能体绑定的 10。"""
    from app.services.ai.executors.federated_executor import FederatedQueryExecutor

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=False,
        metadata_dataset_ids=["20"],
        bound_metadata_dataset_ids=["10"],
    )
    captured: dict = {}

    async def _fake_fetch(session, **kwargs):
        captured.update(kwargs)
        return "--- [Schema:1] ---\ndataset: bound_ds\ntable_name: orders"

    monkeypatch.setattr(
        "app.services.chatbi_dataset_schema_service.fetch_dataset_schema_core",
        _fake_fetch,
    )

    executor = FederatedQueryExecutor(
        agent_runner=SimpleNamespace(
            user_info={"user_id": 1, "is_admin": False},
            trace_buffer=[],
            config=SimpleNamespace(agent_name="bound_bi"),
        ),
        schema_output="",
        datasets=["bound_ds"],
    )
    set_agent_context(ctx)
    try:
        await executor._refresh_schema_snippet_for_repair(
            AsyncMock(),
            failed_sql="SELECT bad_col FROM orders",
            dataset_name="bound_ds",
            error_text="Unknown column 'bad_col'",
            data_source="mysql_oa",
            base_snippet="",
            user_id=1,
            is_admin=False,
        )
    finally:
        set_agent_context(None)

    assert captured.get("authorized_dataset_ids") == ["10"]


# ---------------------------------------------------------------------------
# 4. 经验库 Few-shot 与 search_qa_examples 按绑定数据集隔离
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_example_service_search_examples_local_passes_dataset_ids(monkeypatch) -> None:
    from app.services.chatbi_example_service import ExampleService
    from app.services.ai.example_index_service import ExampleIndexService
    from app.services.ai.embedding_client import EmbeddingClient

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(side_effect=lambda key, default=None: {
            "chatbi_sample_top_k": "5",
            "metadata_provider": "local",
            "chatbi_sample_similarity_threshold": "0.4",
        }.get(key, default)),
    )
    monkeypatch.setattr(EmbeddingClient, "embed_text", AsyncMock(return_value=[0.1, 0.2]))
    knn_mock = AsyncMock(
        return_value=[
            {"id": 1, "question": "q1", "sql": "SELECT 1 FROM orders", "similarity": 0.9}
        ]
    )
    monkeypatch.setattr(ExampleIndexService, "search_knn", knn_mock)

    res = await ExampleService.search_examples("销售额", dataset_ids=[10, 20])

    assert len(res) == 1
    assert knn_mock.await_args.kwargs["authorized_dataset_ids"] == [10, 20]


@pytest.mark.asyncio
async def test_example_service_ragflow_filters_out_unbound_and_unknown_examples(monkeypatch) -> None:
    from app.services.chatbi_example_service import ExampleService

    examples = [
        {"id": 1, "dataset_id": 10, "dataset_name": "bound_ds", "sql": "SELECT 1"},
        {"id": 2, "dataset_name": "已绑定数据集", "sql": "SELECT 2"},
        {"id": 3, "dataset_id": 20, "dataset_name": "other_ds", "sql": "SELECT 3"},
        {"id": 4, "dataset_name": "", "sql": "SELECT 4"},
    ]
    fake_session = AsyncMock()
    fake_session.execute = AsyncMock(return_value=_RowsResult([(10, "bound_ds", "已绑定数据集")]))

    class _FakeSessionCtx:
        async def __aenter__(self):
            return fake_session

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr("app.services.chatbi_example_service.AsyncSessionLocal", lambda: _FakeSessionCtx())

    kept = await ExampleService._filter_examples_by_dataset_ids(examples, [10])
    assert [item["id"] for item in kept] == [1, 2]


@pytest.mark.asyncio
async def test_few_shot_and_example_tool_propagate_bound_dataset_ids(monkeypatch) -> None:
    from app.services.ai.runners.chatbi.few_shot import inject_few_shot_examples
    from app.services.ai.tools.example_search_tool import search_qa_examples
    from app.services.chatbi_example_service import ExampleService

    captured_calls: list[dict] = []

    async def _fake_search(*args, **kwargs):
        captured_calls.append(dict(kwargs))
        return []

    monkeypatch.setattr(ExampleService, "search_examples", _fake_search)

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        bound_metadata_dataset_ids=["10", "20"],
    )
    runner = SimpleNamespace(
        config=SimpleNamespace(agent_name="bound_bi", model_name="m1", temperature=0.1),
        user_info={"user_id": 1, "is_admin": False},
        trace_buffer=[],
        trace_id="t1",
        _increment_step=lambda: 1,
        _runtime_user_id=lambda: 1,
    )

    set_agent_context(ctx)
    try:
        await inject_few_shot_examples(
            runner,
            "sys",
            user_question="查销售额",
            runtime_messages=[],
        )
        await search_qa_examples.func(query="查销售额")
    finally:
        set_agent_context(None)

    assert len(captured_calls) == 2
    assert captured_calls[0]["dataset_ids"] == [10, 20]
    assert captured_calls[1]["dataset_ids"] == [10, 20]


# ---------------------------------------------------------------------------
# 5. 关键词规划目录裁剪（绑定覆盖手选 + fail-closed）与 tool_gate_wrapper
# ---------------------------------------------------------------------------


def test_collect_session_scope_tokens_bound_overrides_execution_options() -> None:
    from app.services.ai.runners.chatbi.schema_prefetch import _collect_session_scope_tokens

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        metadata_dataset_ids=["20"],
        bound_metadata_dataset_ids=["10"],
    )
    exec_opts = {
        "resource_scope": {"datasets": [{"id": "20", "name": "other_ds"}]},
        "metadata_dataset_scope": {"session": [{"id": "30", "name": "session_ds"}]},
    }
    set_agent_context(ctx)
    try:
        tokens = _collect_session_scope_tokens(exec_opts)
    finally:
        set_agent_context(None)

    assert tokens == {"10"}


def test_apply_session_resource_scope_fail_closed_for_bound() -> None:
    from app.services.ai.runners.chatbi.schema_prefetch import apply_session_resource_scope

    menu = (
        "【当前用户有权访问的数据集】共 2 个\n"
        "- Dataset: sales_ds\n"
        "  Display Name: 销售\n"
        "- Dataset: hr_ds\n"
        "  Display Name: 人事\n"
    )
    # 强绑定未命中任何目录时必须 fail-closed 清空，绝不泄露其他数据集
    assert apply_session_resource_scope(menu, tokens={"999"}, fail_closed=True) == ""
    # 普通手选挂载保持既有 fail-open
    assert "sales_ds" in apply_session_resource_scope(menu, tokens={"999"}, fail_closed=False)


@pytest.mark.asyncio
async def test_plan_schema_search_keywords_filters_menu_with_expanded_bound_ids(monkeypatch) -> None:
    """plan_schema_search_keywords 必须先将绑定 ID 解析为名称再裁剪目录，不泄露其他数据集。"""
    from app.services.ai.config import AgentConfigProvider
    from app.services.ai.runners.chatbi import schema_prefetch as module

    full_menu = (
        "【当前用户有权访问的数据集】共 2 个\n"
        "- Dataset: sales_ds\n"
        "  Display Name: 销售数据\n"
        "- Dataset: secret_hr_ds\n"
        "  Display Name: 人事薪酬\n"
    )
    captured_prompt: dict[str, str] = {}

    monkeypatch.setattr(AgentConfigProvider, "get_dataset_menu", AsyncMock(return_value=full_menu))
    monkeypatch.setattr(
        module,
        "expand_scope_tokens_with_names",
        AsyncMock(return_value={"10", "sales_ds"}),
    )

    def _capture_prompt(**kwargs):
        captured_prompt["available_datasets"] = str(kwargs.get("available_datasets") or "")
        return "prompt"

    monkeypatch.setattr(module, "build_semantic_intent_prompt", _capture_prompt)
    fake_llm = SimpleNamespace(
        native_model=None,
        model_name="m1",
        ainvoke=AsyncMock(return_value=SimpleNamespace(content='{"keywords": "销售额"}')),
    )
    monkeypatch.setattr(AgentConfigProvider, "get_configured_llm", AsyncMock(return_value=fake_llm))
    monkeypatch.setattr(module, "try_generate_semantic_intent_structured", AsyncMock(return_value=(None, None)))

    runner = SimpleNamespace(
        config=SimpleNamespace(user_id=1, is_admin=True, model_name="m1"),
        execution_options={"resource_scope": {"datasets": [{"id": "20", "name": "secret_hr_ds"}]}},
        _semantic_intent=None,
        record_llm_token_usage=lambda **kwargs: None,
    )
    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=True,
        bound_metadata_dataset_ids=["10"],
    )
    set_agent_context(ctx)
    try:
        await module.plan_schema_search_keywords(
            runner,
            user_question="查销售额",
            standalone_query="查销售额",
            examples=[],
            runtime_messages=[],
        )
    finally:
        set_agent_context(None)

    assert "sales_ds" in captured_prompt["available_datasets"]
    assert "secret_hr_ds" not in captured_prompt["available_datasets"]


def test_react_stream_federated_upgrade_checks_mounted_scope_before_raising() -> None:
    """静态回归守卫：react_stream 在抛出 UpgradeToFederatedQuery 前必须核验绑定/挂载范围。"""
    from pathlib import Path

    source = Path("app/services/ai/runners/chatbi/react_stream.py").read_text(encoding="utf-8")
    assert "resolve_mounted_dataset_id_set" in source
    assert "if len(datasets) > 1 and upgrade_allowed:" in source


@pytest.mark.asyncio
async def test_tool_gate_wrapper_prefers_bound_metadata_dataset_ids() -> None:
    from app.services.ai.runners.chatbi.run_state import DataRunState
    from app.services.ai.runners.chatbi.tool_gate_wrapper import wrap_tools_with_schema_gate
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    captured: dict = {}

    async def _fake_schema(**kwargs):
        captured.update(kwargs)
        return "ok"

    spec = RuntimeToolSpec(
        name="get_dataset_schema",
        description="schema",
        parameters_schema={"type": "object", "properties": {}},
        source_type="static",
        callable=_fake_schema,
        permission_scope="read",
    )
    runner = SimpleNamespace(
        execution_options={"resource_scope": {"datasets": [{"id": "20", "name": "other_ds"}]}}
    )
    state = DataRunState(requires_fresh_data=True)
    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        metadata_dataset_ids=["20"],
        bound_metadata_dataset_ids=["10"],
    )

    set_agent_context(ctx)
    try:
        wrapped = wrap_tools_with_schema_gate(runner, [spec], state)
        await wrapped[0].callable(keywords="销售")
    finally:
        set_agent_context(None)

    assert captured["metadata_dataset_ids"] == ["10"]


# ---------------------------------------------------------------------------
# 6. 资源摘要 & list_accessible_datasets 强隔离口径
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_build_accessible_resource_catalog_respects_bound_dataset_ids(monkeypatch) -> None:
    from app.services.ai.accessible_resource_catalog import build_accessible_resource_catalog
    from app.services.ai.knowledge_catalog import AuthorizedKnowledgeCatalog
    from app.services.metadata_service import MetadataService

    ds1 = SimpleNamespace(id=10, name="bound_ds", display_name="已绑定", description="ok")
    ds2 = SimpleNamespace(id=20, name="other_ds", display_name="未绑定", description="secret")

    class _FakeSessionCtx:
        async def __aenter__(self):
            return AsyncMock()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr("app.services.ai.accessible_resource_catalog.AsyncSessionLocal", lambda: _FakeSessionCtx())
    monkeypatch.setattr(MetadataService, "list_accessible_dataset_options", AsyncMock(return_value=[ds1, ds2]))

    text = await build_accessible_resource_catalog(
        user_id=1,
        user_name="u1",
        is_admin=True,
        knowledge_catalog=AuthorizedKnowledgeCatalog(items=[], status="ok", content_writable_ids=frozenset()),
        bound_dataset_ids=["10"],
    )

    assert "已绑定" in text
    assert "未绑定" not in text
    assert "other_ds" not in text


@pytest.mark.asyncio
async def test_list_accessible_datasets_enforces_bound_hard_isolation(monkeypatch) -> None:
    """智能体强绑定场景：只列绑定内数据集，查询范围外 ID 不探测且明确拒绝。"""
    from app.services.ai.tools import resource_catalog_tools as module
    from app.services.metadata_service import MetadataService

    entries = [
        {"id": 10, "name": "bound_ds", "display_name": "已绑定", "description": "d1", "status": 1},
        {"id": 20, "name": "other_ds", "display_name": "未绑定", "description": "d2", "status": 1},
    ]

    class _FakeSessionCtx:
        async def __aenter__(self):
            return AsyncMock()

        async def __aexit__(self, *args):
            return False

    describe_spy = AsyncMock(return_value="no_grant")
    monkeypatch.setattr(module, "AsyncSessionLocal", lambda: _FakeSessionCtx())
    monkeypatch.setattr(MetadataService, "list_accessible_dataset_entries", AsyncMock(return_value=entries))
    monkeypatch.setattr(MetadataService, "accessible_dataset_ids", AsyncMock(return_value={10, 20, 999}))
    monkeypatch.setattr(module, "_describe_missing_dataset", describe_spy)

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=False,
        bound_metadata_dataset_ids=["10"],
    )
    set_agent_context(ctx)
    try:
        # 1) 全量列表只出现绑定内的 id=10，绝不出现 id=20 或范围外失效授权 id=999
        payload = json.loads(await module.list_accessible_datasets.func())
        assert [item["id"] for item in payload["items"]] == [10]
        assert "已绑定数据集范围" in payload["note"]
        assert "999" not in payload["note"]
        assert "other_ds" not in json.dumps(payload, ensure_ascii=False)

        # 2) 定向查范围外的 dataset_id=20：不调 _describe_missing_dataset，直接提示不在绑定范围内
        payload_oob = json.loads(await module.list_accessible_datasets.func(dataset_id=20))
        assert payload_oob["items"] == []
        assert "不在当前智能体绑定的数据集范围内" in payload_oob["note"]
        assert describe_spy.await_count == 0
    finally:
        set_agent_context(None)


# ---------------------------------------------------------------------------
# 7. Review 补修回归：Schema 核心强绑定覆盖 + 跨数据集补全传参 + 不可重试 + 误杀防护 + 文案
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_dataset_schema_core_bound_overrides_passed_ids_and_enriches_within_scope(monkeypatch) -> None:
    """直接调 fetch_dataset_schema_core 时，智能体绑定必须覆盖入参，且跨数据集补全只拿生效绑定 ID。"""
    from app.services import chatbi_dataset_schema_service as module
    from app.services.metadata_service import MetadataService
    from app.services.ai.embedding_client import EmbeddingClient
    from app.services.ai.metadata_index_service import MetadataIndexService

    ds10 = SimpleNamespace(id=10, name="bound_ds", display_name="已绑定", rag_dataset_id="")
    ds20 = SimpleNamespace(id=20, name="other_ds", display_name="未绑定", rag_dataset_id="")

    monkeypatch.setattr("app.services.config_service.ConfigService.get", AsyncMock(side_effect=lambda k, default=None: {
        "metadata_provider": "local",
        "ragflow_similarity_threshold": "0.2",
        "ragflow_metadata_top_k": "5",
    }.get(k, default)))
    monkeypatch.setattr(MetadataService, "search_datasets", AsyncMock(return_value=[ds10, ds20]))
    monkeypatch.setattr(EmbeddingClient, "embed_text", AsyncMock(return_value=[0.1, 0.2]))
    knn_spy = AsyncMock(
        return_value=[
            {
                "metadata_dataset_id": "10",
                "content": "dataset: bound_ds\ntable_name: orders\ncolumns: []",
                "similarity": 0.9,
                "doc_name": "orders.yaml",
            }
        ]
    )
    monkeypatch.setattr(MetadataIndexService, "search_knn", knn_spy)

    enrich_captured: dict = {}

    async def _fake_enrich(session, schema_text, **kwargs):
        enrich_captured.update(kwargs)
        return schema_text

    monkeypatch.setattr(module, "_enrich_with_cross_dataset_schema", _fake_enrich)

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        is_admin=True,
        bound_metadata_dataset_ids=["10"],
    )
    set_agent_context(ctx)
    try:
        # 即使调用方显式传了 authorized_dataset_ids=["20"]，也必须被智能体绑定 ["10"] 覆盖
        result = await module.fetch_dataset_schema_core(
            AsyncMock(),
            keywords="订单",
            user_id=1,
            is_admin=True,
            authorized_dataset_ids=["20"],
        )
    finally:
        set_agent_context(None)

    assert "bound_ds" in result
    assert knn_spy.await_args.kwargs["authorized_dataset_ids"] == [10]
    assert enrich_captured["authorized_dataset_ids"] == ["10"]


def test_federated_mounted_scope_error_is_non_retryable() -> None:
    """联邦子查询的范围拒绝文案必须带 [Permission Denied]，确保立即终止而非触发 SQL repair 重试。"""
    from pathlib import Path
    from app.services.ai.federated_sql_repair import is_non_retryable_permission_error

    source = Path("app/services/ai/executors/federated_executor.py").read_text(encoding="utf-8")
    assert "[Permission Denied] 本次会话已限定数据集范围" in source
    assert is_non_retryable_permission_error(
        "[Permission Denied] 本次会话已限定数据集范围，禁止在联邦子查询中访问数据集: 'other_ds'"
    )


@pytest.mark.asyncio
async def test_tool_gate_wrapper_does_not_reject_bound_sql_with_numeric_only_fallback() -> None:
    """非查数轮 schema_output 为空且手选挂载与绑定不同源时，allowed_dataset_names 不应退化成纯数字 ID 误杀合法 SQL。"""
    from app.services.ai.runners.chatbi.run_state import DataRunState
    from app.services.ai.runners.chatbi.tool_gate_wrapper import wrap_tools_with_schema_gate
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    captured: dict = {}

    async def _fake_preflight(*_args, **kwargs):
        captured.update(kwargs)
        return ""

    async def _fake_sql(**kwargs):
        return "ok"

    spec = RuntimeToolSpec(
        name="execute_sql_query",
        description="sql",
        parameters_schema={"type": "object", "properties": {}},
        source_type="static",
        callable=_fake_sql,
        permission_scope="read",
    )
    runner = SimpleNamespace(
        execution_options={"resource_scope": {"datasets": [{"id": "20", "name": "other_ds"}]}},
        _resolve_sql_schema_preflight_error=_fake_preflight,
    )
    state = DataRunState(requires_fresh_data=False)
    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        bound_metadata_dataset_ids=["10"],
    )
    set_agent_context(ctx)
    try:
        wrapped = wrap_tools_with_schema_gate(runner, [spec], state)
        res = await wrapped[0].callable(sql="SELECT 1", data_source="mysql", dataset_name="bound_ds")
    finally:
        set_agent_context(None)

    assert res == "ok"
    assert captured["allowed_dataset_names"] is None


def test_single_bound_cross_dataset_error_and_hint_do_not_suggest_federated() -> None:
    """单数据集绑定下，跨数据集报错与修复提示不再引导模型走联邦查询或外部维度补全。"""
    from app.services.ai.chatbi_sql_query_binding import _cross_dataset_scope_error
    from app.services.ai.runners.chatbi.sql_gates import is_cross_dataset_scope_sql_error
    from app.services.ai.runners.chatbi.sql_repair_hints import cross_dataset_scope_repair_hint

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        bound_metadata_dataset_ids=["10"],
    )
    set_agent_context(ctx)
    try:
        err = _cross_dataset_scope_error("other_tbl", "bound_ds")
        hint = cross_dataset_scope_repair_hint(err)
    finally:
        set_agent_context(None)

    assert is_cross_dataset_scope_sql_error(err)
    assert "严禁跨数据集查询" in err
    assert "联邦查询流程" not in err
    assert "不支持跨数据集联邦查询" in hint
    assert "等待后端 relation/维表维度补全" not in hint


# ---------------------------------------------------------------------------
# 8. 第二轮 Review 补修：停用数据集过滤 + 跨轮缓存结果复用隔离
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_bound_dataset_id_set_filters_enabled_status_only() -> None:
    """resolve_bound_dataset_id_set 必须带 MetaDataset.status == 1，防止停用数据集仍可被 SQL 查询。"""
    from app.services.ai.metadata_dataset_scope import resolve_bound_dataset_id_set

    ctx = AgentContext(
        agent_id="a1",
        agent_name="bound_bi",
        user_id=1,
        bound_metadata_dataset_ids=["10"],
    )
    session = AsyncMock()
    session.execute = AsyncMock(return_value=_ScalarResult([]))

    set_agent_context(ctx)
    try:
        ids = await resolve_bound_dataset_id_set(session)
    finally:
        set_agent_context(None)

    assert ids == set()
    stmt_sql = str(session.execute.await_args.args[0])
    assert "status" in stmt_sql


@pytest.mark.asyncio
async def test_load_last_data_result_blocks_cross_dataset_cached_result_under_bound_agent(monkeypatch) -> None:
    """同会话中上一轮来自其他数据集的缓存结果，切到绑定数据集智能体时不得被复用。"""
    from app.services.ai.memory_service import memory_service
    from app.services.ai.runners.chatbi import followup_data as module

    cached_other = {
        "result_id": "r_other",
        "result_type": "data",
        "dataset_name": "other_ds",
        "rows": {"columns": [{"name": "c"}], "items": [[1]]},
        "result_status": "success_non_empty",
    }
    cached_bound = {
        "result_id": "r_bound",
        "result_type": "data",
        "dataset_name": "bound_ds",
        "rows": {"columns": [{"name": "c"}], "items": [[2]]},
        "result_status": "success_non_empty",
    }

    monkeypatch.setattr(module, "_resolve_bound_dataset_allowed_names", AsyncMock(return_value={"bound_ds"}))
    monkeypatch.setattr(memory_service, "get_reusable_result", AsyncMock(return_value=cached_other))
    monkeypatch.setattr(
        memory_service,
        "get_reusable_result_stack",
        AsyncMock(return_value=[cached_bound, cached_other]),
    )
    monkeypatch.setattr(memory_service, "get_last_data_result", AsyncMock(return_value=cached_other))

    runner = SimpleNamespace(conversation_id="conv-1", _current_user_id=lambda: 1)

    # 1) 默认加载：跳过 latest 的 other_ds，命中栈内合规的 bound_ds
    loaded = await module.load_last_data_result(runner)
    assert loaded is not None
    assert loaded["dataset_name"] == "bound_ds"

    # 2) 显式指定 preferred_result_id 为范围外结果时必须返回 None
    loaded_oob = await module.load_last_data_result(runner, preferred_result_id="r_other")
    assert loaded_oob is None


