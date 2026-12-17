import json
import re
from unittest.mock import AsyncMock

import pytest

from app.core.context import AgentContext, set_agent_context
from app.services.ai.grounding.ledger import EvidenceLedger
from app.services.ai.grounding.models import EvidenceType
from app.services.ai.runtime.agentscope.tools import (
    AgentScopeRuntimeTool,
    RuntimeToolSpec,
    runtime_tool_from_native,
    runtime_tool_from_spec,
    runtime_tool_spec_from_legacy_tool,
    runtime_tool_spec_from_native_agentscope_tool,
)
from app.services.ai.runtime.agentscope.chat import legacy_tools_to_openai_schemas
from app.services.ai.tools.registry import ToolRegistry
from app.services.ai.tools.mcp_factory import McpToolFactory
from app.models.mcp import McpToolCache


pytestmark = pytest.mark.no_infrastructure


async def _noop(**_kwargs):
    return "ok"


def _install_hard_max(monkeypatch, raw: str) -> None:
    from app.services import config_service as config_module

    async def _get(key: str, default: str | None = None) -> str | None:
        return raw if key == "tool_result_hard_max_chars" else default

    monkeypatch.setattr(
        config_module,
        "ConfigService",
        type("FakeConfigService", (), {"get": staticmethod(_get)}),
    )


def test_runtime_tool_spec_has_backward_compatible_evidence_metadata():
    spec = RuntimeToolSpec(
        name="plain-tool",
        description="plain",
        parameters_schema={"type": "object"},
        source_type="static",
        callable=_noop,
    )

    assert spec.evidence_types == frozenset()
    assert spec.evidence_policy == "non_empty"


def test_legacy_tool_evidence_metadata_is_preserved():
    class LegacyTool:
        name = "knowledge-tool"
        description = "search internal documents"
        evidence_types = {EvidenceType.INTERNAL_KNOWLEDGE}
        evidence_policy = "structured_success"

        async def ainvoke(self, _kwargs):
            return {"content": "result"}

    spec = runtime_tool_spec_from_legacy_tool(LegacyTool(), source_type="static")

    assert spec.evidence_types == frozenset({EvidenceType.INTERNAL_KNOWLEDGE})
    assert spec.evidence_policy == "structured_success"


async def test_registry_assigns_abstract_evidence_capabilities():
    knowledge = await ToolRegistry.get_runtime_tool("search_knowledge_base")
    web = await ToolRegistry.get_runtime_tool("web_search_baidu")
    user_file = await ToolRegistry.get_runtime_tool("read_file")
    runtime = await ToolRegistry.get_runtime_tool("list_process")
    memory = await ToolRegistry.get_runtime_tool("memory_search")

    assert knowledge.evidence_types == frozenset({EvidenceType.INTERNAL_KNOWLEDGE})
    assert web.evidence_types == frozenset({EvidenceType.PUBLIC_WEB})
    assert user_file.evidence_types == frozenset({EvidenceType.USER_FILE})
    assert runtime.evidence_types == frozenset({EvidenceType.RUNTIME_STATE})
    assert memory.evidence_types == frozenset({EvidenceType.CONVERSATION_MEMORY})
    assert knowledge.evidence_policy == "allow_empty_success"
    assert user_file.evidence_policy == "allow_empty_success"


async def test_registry_resolves_builtin_aliases_to_evidence_capabilities():
    bash_by_alias = await ToolRegistry.get_runtime_tool("bash")
    bash_native = await ToolRegistry.get_runtime_tool("Bash")
    grep_alias = await ToolRegistry.get_runtime_tool("grep")
    read_alias = await ToolRegistry.get_runtime_tool("read")

    assert bash_by_alias.evidence_types == frozenset({EvidenceType.RUNTIME_STATE})
    assert bash_native.evidence_types == frozenset({EvidenceType.RUNTIME_STATE})
    assert grep_alias.evidence_types == frozenset({EvidenceType.USER_FILE})
    assert read_alias.evidence_types == frozenset({EvidenceType.USER_FILE})
    assert grep_alias.evidence_policy == "allow_empty_success"
    assert read_alias.evidence_policy == "allow_empty_success"


def test_legacy_tool_ignores_invalid_evidence_type_and_keeps_valid_values(caplog):
    class LegacyTool:
        name = "third-party-tool"
        description = "dynamic tool"
        evidence_types = {EvidenceType.PUBLIC_WEB, "not-a-real-evidence-type"}

        async def ainvoke(self, _kwargs):
            return "ok"

    spec = runtime_tool_spec_from_legacy_tool(LegacyTool(), source_type="mcp")

    assert spec.evidence_types == frozenset({EvidenceType.PUBLIC_WEB})
    assert "not-a-real-evidence-type" in caplog.text


def test_native_tool_ignores_invalid_evidence_type(caplog):
    class NativeTool:
        name = "native-third-party-tool"
        description = "dynamic native tool"
        input_schema = {"type": "object", "properties": {}}
        evidence_types = {"unsupported"}

        async def __call__(self, **_kwargs):
            return "ok"

    spec = runtime_tool_spec_from_native_agentscope_tool(NativeTool())

    assert spec.evidence_types == frozenset()
    assert "unsupported" in caplog.text


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("railway:get-tickets", "Query train tickets for a route and date"),
        ("calendar:get-current-date", "Get the current date"),
        ("jira:search", "Search Jira issues"),
    ],
)
def test_registry_assigns_external_tool_evidence_to_read_only_mcp_tools(name, description):
    spec = RuntimeToolSpec(
        name=name,
        description=description,
        parameters_schema={"type": "object"},
        source_type="mcp",
        callable=_noop,
    )

    resolved = ToolRegistry._attach_evidence_metadata(name, spec)

    assert resolved.evidence_types == frozenset({EvidenceType.EXTERNAL_TOOL})


def test_registry_keeps_mcp_evidence_inference_on_model_safe_aliases():
    """MCP 工具改用模型别名后，grounding 仍必须依据原始配置名判断只读性。"""
    spec = RuntimeToolSpec(
        name="mcp_data-analytics-mcp_list_events_0123456789",
        description="Analytics event catalog",
        parameters_schema={"type": "object"},
        source_type="mcp",
        callable=_noop,
    )

    resolved = ToolRegistry._attach_evidence_metadata(
        "data-analytics-mcp:list_events",
        spec,
    )

    assert resolved.evidence_types == frozenset({EvidenceType.EXTERNAL_TOOL})
    assert resolved.evidence_policy == "allow_empty_success"


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("railway:book-ticket", "Book a train ticket"),
        ("jira:create-issue", "Create a Jira issue"),
        ("files:delete", "Delete a remote file"),
    ],
)
def test_registry_does_not_assign_fact_evidence_to_mutating_mcp_tools(name, description):
    spec = RuntimeToolSpec(
        name=name,
        description=description,
        parameters_schema={"type": "object"},
        source_type="mcp",
        callable=_noop,
    )

    resolved = ToolRegistry._attach_evidence_metadata(name, spec)

    assert resolved.evidence_types == frozenset()


def test_mcp_read_only_annotation_assigns_evidence_without_name_heuristic():
    record = McpToolCache(
        id="tool-1",
        server_id="server-1",
        tool_name="railway:tickets",
        tool_description="Railway availability",
        parameter_schema=(
            '{"type":"object","properties":{},'
            '"x-nanzi-mcp-annotations":{"readOnlyHint":true}}'
        ),
        is_published=True,
    )

    legacy = McpToolFactory.create_tool(record)
    spec = runtime_tool_spec_from_legacy_tool(legacy, source_type="mcp")
    resolved = ToolRegistry._attach_evidence_metadata(record.tool_name, spec)

    assert resolved.evidence_types == frozenset({EvidenceType.EXTERNAL_TOOL})
    assert resolved.evidence_policy == "allow_empty_success"


def test_mcp_nested_schema_is_preserved_for_runtime_and_openai_exports():
    nested_schema = {
        "type": "object",
        "properties": {
            "filters": {
                "type": "object",
                "properties": {
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "status": {"type": "string", "enum": ["open", "closed"]},
                },
                "required": ["tags"],
            }
        },
        "required": ["filters"],
    }
    record = McpToolCache(
        id="tool-nested-schema",
        server_id="server-1",
        tool_name="crm:search",
        tool_description="Search CRM",
        parameter_schema=__import__("json").dumps(nested_schema),
        is_published=True,
    )

    legacy = McpToolFactory.create_tool(record)
    runtime_spec = runtime_tool_spec_from_legacy_tool(legacy, source_type="mcp")
    openai_schema = legacy_tools_to_openai_schemas([legacy])[0]["function"]["parameters"]

    assert runtime_spec.parameters_schema == nested_schema
    assert openai_schema == nested_schema


@pytest.mark.asyncio
async def test_runtime_tool_serializes_structured_result_as_json():
    async def invoke(**_kwargs):
        return {"message": "查询成功", "items": [1, 2]}

    spec = RuntimeToolSpec(
        name="mcp-search",
        description="search",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    text = result.content[0].text

    assert json.loads(text) == {"message": "查询成功", "items": [1, 2]}


@pytest.mark.asyncio
async def test_runtime_tool_keeps_result_over_old_64k_limit_intact(monkeypatch):
    """旧的 64Ki 字符硬截断已移除：更大的结果完整交给 AgentScope 判断是否卸载。"""
    _install_hard_max(monkeypatch, "1000000")
    payload = "x" * (64 * 1024 + 1000)

    async def invoke(**_kwargs):
        return {"payload": payload}

    spec = RuntimeToolSpec(
        name="mcp-over-old-limit",
        description="over old limit",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    text = result.content[0].text

    assert "… [输出已截断]" not in text
    assert json.loads(text)["payload"] == payload


@pytest.mark.asyncio
async def test_runtime_tool_truncates_only_at_configured_hard_max(monkeypatch):
    _install_hard_max(monkeypatch, "200")

    async def invoke(**_kwargs):
        return "x" * 500

    spec = RuntimeToolSpec(
        name="mcp-over-hard-max",
        description="over hard max",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    text = result.content[0].text

    assert "… [输出已截断]" in text
    assert len(text) <= 200 + len("\n… [输出已截断]")


@pytest.mark.asyncio
async def test_runtime_tool_keeps_result_at_hard_max_intact(monkeypatch):
    _install_hard_max(monkeypatch, "300")
    payload = "x" * 300

    async def invoke(**_kwargs):
        return payload

    spec = RuntimeToolSpec(
        name="mcp-at-hard-max",
        description="at hard max",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    text = result.content[0].text

    assert "… [输出已截断]" not in text
    assert text == payload


@pytest.mark.asyncio
async def test_runtime_tool_short_result_skips_hard_max_config_lookup(monkeypatch):
    """长度不超过 HARD_MAX_MIN（200）的短结果不可能触发硬上限，不应读取配置缓存/数据库。"""
    from app.services import config_service as config_module
    from app.services.ai.runtime.agentscope.tool_result_limits import HARD_MAX_MIN

    calls: list[str] = []

    async def _fail_if_called(key: str, default: str | None = None) -> str | None:
        calls.append(key)
        raise AssertionError(f"短结果不应触发 ConfigService.get({key!r})")

    monkeypatch.setattr(
        config_module,
        "ConfigService",
        type("GuardConfigService", (), {"get": staticmethod(_fail_if_called)}),
    )

    payload = "x" * HARD_MAX_MIN

    async def invoke(**_kwargs):
        return payload

    spec = RuntimeToolSpec(
        name="mcp-short-result",
        description="short result",
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        callable=invoke,
    )

    result = await AgentScopeRuntimeTool(spec)()
    assert result.content[0].text == payload
    assert calls == []


@pytest.mark.asyncio
async def test_streaming_runtime_tool_final_chunk_uses_configured_hard_max(monkeypatch):
    _install_hard_max(monkeypatch, "200")

    class StreamingLargeTool:
        name = "stream_large"
        description = "stream large"
        is_read_only = True

        async def ainvoke(self, arguments=None):
            async def _gen():
                yield "x" * 500

            return _gen()

    spec = runtime_tool_spec_from_legacy_tool(StreamingLargeTool(), source_type="mcp")
    tool = runtime_tool_from_spec(spec)

    produced = await tool()
    items = [item async for item in produced]
    text = items[-1].content[0].text

    assert "… [输出已截断]" in text
    assert len(text) <= 200 + len("\n… [输出已截断]")


@pytest.mark.asyncio
async def test_native_error_result_keeps_legacy_64k_cap(monkeypatch):
    _install_hard_max(monkeypatch, "1000000")

    class FailingNativeTool:
        name = "failing_native"
        description = "failing native"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = True

        async def __call__(self, **kwargs):
            return {"success": False, "error": "x" * (64 * 1024 + 1000)}

    tool = runtime_tool_from_native(FailingNativeTool())
    result = await tool()
    text = result.content[0].text

    assert "… [输出已截断]" in text
    assert len(text) <= 64 * 1024 + len("\n… [输出已截断]")


@pytest.mark.asyncio
async def test_mcp_tool_factory_uses_model_safe_name_and_preserves_remote_tool_name(monkeypatch):
    """模型侧别名不得改变实际发送给 MCP 服务的原始工具名。"""
    record = McpToolCache(
        id="tool-safe-name",
        server_id="server-1",
        tool_name="data-analytics-mcp:list_events",
        tool_description="List analytics events",
        parameter_schema='{"type":"object","properties":{"glibId":{"type":"string"}},"required":["glibId"]}',
        is_published=True,
    )
    remote_call = AsyncMock(return_value="event list")
    monkeypatch.setattr(
        "app.services.ai.tools.mcp_factory.McpClientService.call_remote_tool",
        remote_call,
    )

    tool = McpToolFactory.create_tool(record)

    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool.name)
    assert ":" not in tool.name
    assert tool.name.startswith("mcp_data-analytics-mcp_list_events_")
    # MCP 工具现在返回异步生成器：中间是进度片，最后一片才是结果。
    produced = await tool.ainvoke({"glibId": "pt3_v3"})
    assert [item async for item in produced] == ["event list"]

    call_kwargs = remote_call.await_args.kwargs
    assert call_kwargs["server_id"] == "server-1"
    assert call_kwargs["tool_name"] == "list_events"
    assert call_kwargs["arguments"] == {"glibId": "pt3_v3"}
    assert call_kwargs["require_user_context"] is True
    # 进度回调必须一路传到 MCP 客户端，否则远端 notifications/progress 无处可去。
    assert callable(call_kwargs["progress_callback"])
    timeout = call_kwargs["timeout_seconds"]
    assert timeout is None or timeout > 0


def test_mcp_schema_can_declare_precise_internal_evidence_type():
    record = McpToolCache(
        id="tool-2",
        server_id="server-1",
        tool_name="internal:policy",
        tool_description="Company policy lookup",
        parameter_schema=(
            '{"type":"object","properties":{},'
            '"x-nanzi-evidence-types":["internal_knowledge"],'
            '"x-nanzi-evidence-policy":"allow_empty_success"}'
        ),
        is_published=True,
    )

    legacy = McpToolFactory.create_tool(record)
    spec = runtime_tool_spec_from_legacy_tool(legacy, source_type="mcp")
    resolved = ToolRegistry._attach_evidence_metadata(record.tool_name, spec)

    assert resolved.evidence_types == frozenset({EvidenceType.INTERNAL_KNOWLEDGE})
    assert resolved.evidence_policy == "allow_empty_success"


def test_mcp_read_only_false_annotation_disables_name_based_evidence_inference():
    record = McpToolCache(
        id="tool-3",
        server_id="server-1",
        tool_name="railway:get-and-reserve-ticket",
        tool_description="Get availability and reserve a ticket",
        parameter_schema=(
            '{"type":"object","properties":{},'
            '"x-nanzi-mcp-annotations":{"readOnlyHint":false}}'
        ),
        is_published=True,
    )

    legacy = McpToolFactory.create_tool(record)
    spec = runtime_tool_spec_from_legacy_tool(legacy, source_type="mcp")
    resolved = ToolRegistry._attach_evidence_metadata(record.tool_name, spec)

    assert resolved.evidence_types == frozenset()


@pytest.mark.asyncio
async def test_runtime_tool_records_typed_evidence_in_request_context_ledger():
    ledger = EvidenceLedger(user_id="1", conversation_id="conv-1")
    ctx = AgentContext(
        agent_id="data-agent",
        agent_name="chat-bi",
        grounding_evidence_ledger=ledger,
    )
    set_agent_context(ctx)
    spec = RuntimeToolSpec(
        name="execute_sql_query",
        description="query data",
        parameters_schema={"type": "object"},
        source_type="static",
        callable=lambda: {"items": [["2026-07-10", 3]]},
        evidence_types=frozenset({EvidenceType.INTERNAL_DATA}),
    )

    try:
        result = await spec.invoke({})
    finally:
        set_agent_context(None)

    assert result == {"items": [["2026-07-10", 3]]}
    assert ledger.has_valid_evidence({EvidenceType.INTERNAL_DATA})
    assert ledger.receipts[0].producer == "execute_sql_query"


@pytest.mark.asyncio
async def test_runtime_tool_does_not_record_empty_result_as_evidence():
    ledger = EvidenceLedger(user_id="1", conversation_id="conv-1")
    ctx = AgentContext(
        agent_id="data-agent",
        agent_name="chat-bi",
        grounding_evidence_ledger=ledger,
    )
    set_agent_context(ctx)
    spec = RuntimeToolSpec(
        name="execute_sql_query",
        description="query data",
        parameters_schema={"type": "object"},
        source_type="static",
        callable=lambda: {"items": []},
        evidence_types=frozenset({EvidenceType.INTERNAL_DATA}),
    )

    try:
        await spec.invoke({})
    finally:
        set_agent_context(None)

    assert ledger.receipts == ()


@pytest.mark.asyncio
async def test_runtime_tool_allow_empty_success_records_empty_query_result():
    ledger = EvidenceLedger(user_id="1", conversation_id="conv-1")
    ctx = AgentContext(
        agent_id="data-agent",
        agent_name="chat-bi",
        grounding_evidence_ledger=ledger,
    )
    set_agent_context(ctx)
    spec = RuntimeToolSpec(
        name="execute_sql_query",
        description="query data",
        parameters_schema={"type": "object"},
        source_type="static",
        callable=lambda: {"success": True, "items": []},
        evidence_types=frozenset({EvidenceType.INTERNAL_DATA}),
        evidence_policy="allow_empty_success",
    )

    try:
        await spec.invoke({})
    finally:
        set_agent_context(None)

    assert ledger.has_valid_evidence({EvidenceType.INTERNAL_DATA})


@pytest.mark.asyncio
async def test_native_agentscope_wrapper_records_spec_evidence():
    class NativeTool:
        name = "Bash"
        description = "Run a command"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = False

        async def __call__(self, **_kwargs):
            return "Filesystem /dev/disk3 used 18%"

    ledger = EvidenceLedger(user_id="1", conversation_id="conv-1")
    ctx = AgentContext(
        agent_id="main",
        agent_name="main",
        grounding_evidence_ledger=ledger,
    )
    set_agent_context(ctx)
    native = NativeTool()
    spec = RuntimeToolSpec(
        name="Bash",
        description=native.description,
        parameters_schema=native.input_schema,
        source_type="system",
        callable=lambda: "unused",
        evidence_types=frozenset({EvidenceType.RUNTIME_STATE}),
        native_tool=native,
    )

    try:
        result = await runtime_tool_from_spec(spec)()
    finally:
        set_agent_context(None)

    assert result == "Filesystem /dev/disk3 used 18%"
    assert ledger.has_valid_evidence({EvidenceType.RUNTIME_STATE})


@pytest.mark.asyncio
async def test_workspace_native_read_tool_records_inferred_file_evidence():
    class NativeRead:
        name = "Read"
        description = "Read a file"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = True

        async def __call__(self, **_kwargs):
            return "file contents"

    ledger = EvidenceLedger(user_id="1", conversation_id="conv-1")
    set_agent_context(
        AgentContext(
            agent_id="main",
            agent_name="main",
            grounding_evidence_ledger=ledger,
        )
    )
    try:
        await runtime_tool_from_native(NativeRead())(file_path="foo.txt")
    finally:
        set_agent_context(None)

    assert ledger.has_valid_evidence({EvidenceType.USER_FILE})


@pytest.mark.asyncio
async def test_inferred_read_only_mcp_records_successful_empty_result():
    ledger = EvidenceLedger(user_id="1", conversation_id="conv-1")
    ctx = AgentContext(
        agent_id="main",
        agent_name="main",
        grounding_evidence_ledger=ledger,
    )
    set_agent_context(ctx)
    spec = RuntimeToolSpec(
        name="railway:get-tickets",
        description="Query train tickets",
        parameters_schema={"type": "object"},
        source_type="mcp",
        callable=lambda: {"success": True, "content": ""},
    )
    spec = ToolRegistry._attach_evidence_metadata(spec.name, spec)

    try:
        await spec.invoke({})
    finally:
        set_agent_context(None)

    assert spec.evidence_policy == "allow_empty_success"
    assert ledger.has_valid_evidence({EvidenceType.EXTERNAL_TOOL})
