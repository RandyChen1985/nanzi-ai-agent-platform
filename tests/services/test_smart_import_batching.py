"""智能元数据导入：多表 YAML/DDL 自动切批 + 合并去重。"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.metadata_generator import MetadataGeneratorService

pytestmark = pytest.mark.no_infrastructure


def _table(name: str, term: str | None = None) -> Dict[str, Any]:
    return {
        "physical_name": name,
        "term": term or name,
        "description": f"{name} desc",
        "synonyms": [],
        "partition_fields": [],
        "index_fields": [],
        "columns": [
            {
                "physical_name": "id",
                "term": "主键",
                "type": "bigint",
                "description": "id",
                "enums": [],
                "synonyms": [],
            }
        ],
    }


def _yaml_for_tables(names: List[str]) -> str:
    lines = ["tables:"]
    for name in names:
        lines.append(f"  - physical_name: {name}")
        lines.append(f"    term: {name}")
        lines.append("    description: demo")
        lines.append("    columns:")
        lines.append("      - physical_name: id")
        lines.append("        term: 主键")
        lines.append("        type: bigint")
        lines.append("        description: id")
    lines.append("relationships: []")
    lines.append("metrics: []")
    return "\n".join(lines)


def _ddl_for_tables(names: List[str]) -> str:
    return "\n\n".join(
        f"CREATE TABLE {name} (\n  id BIGINT PRIMARY KEY\n);" for name in names
    )


def test_chunk_import_splits_yaml_tables_list_into_batches():
    names = [f"table_{index:02d}" for index in range(20)]
    content = _yaml_for_tables(names)
    batches = MetadataGeneratorService._chunk_import_content(
        content,
        max_tables_per_batch=8,
    )
    assert len(batches) == 3
    assert all("tables:" in batch for batch in batches)
    assert "table_00" in batches[0]
    assert "table_07" in batches[0]
    assert "table_08" in batches[1]
    assert "table_19" in batches[2]


def test_chunk_import_keeps_small_yaml_as_single_batch():
    content = _yaml_for_tables([f"table_{index}" for index in range(5)])
    batches = MetadataGeneratorService._chunk_import_content(
        content,
        max_tables_per_batch=8,
    )
    assert len(batches) == 1
    assert "table_0" in batches[0]
    assert "table_4" in batches[0]


def test_chunk_import_splits_many_create_table_statements():
    names = [f"t_{index}" for index in range(10)]
    batches = MetadataGeneratorService._chunk_import_content(
        _ddl_for_tables(names),
        max_tables_per_batch=4,
    )
    assert len(batches) == 3
    assert "CREATE TABLE t_0" in batches[0]
    assert "CREATE TABLE t_9" in batches[2]


@pytest.mark.asyncio
async def test_generate_from_ddl_batches_multi_table_yaml_and_merges():
    """20 张 YAML 表应按默认批次拆成多次 _invoke_json，并合并去重。"""
    names = [f"table_{index:02d}" for index in range(20)]
    content = _yaml_for_tables(names)
    progress_events: List[Dict[str, Any]] = []

    async def collect_progress(payload):
        progress_events.append(payload)

    batch_results = [
        {
            "tables": [_table("table_00"), _table("dup_shared", "共享")],
            "metrics": [],
            "relationships": [],
        },
        {
            "tables": [_table("table_08"), _table("dup_shared", "共享")],
            "metrics": [],
            "relationships": [
                {
                    "source_table": "table_08",
                    "target_table": "table_00",
                    "type": "many_to_one",
                    "condition": "table_08.id = table_00.id",
                    "description": "demo",
                }
            ],
        },
        {
            "tables": [_table("table_16")],
            "metrics": [],
            "relationships": [
                {
                    "source_table": "table_08",
                    "target_table": "table_00",
                    "type": "many_to_one",
                    "condition": "table_08.id = table_00.id",
                    "description": "demo",
                }
            ],
        },
    ]

    with patch(
        "app.services.metadata_generator.AgentManagerService.get_active_agent_config",
        new_callable=AsyncMock,
    ) as mock_agent, patch(
        "app.services.metadata_generator.AgentConfigProvider.get_configured_llm",
        new_callable=AsyncMock,
    ) as mock_get_llm, patch.object(
        MetadataGeneratorService, "_save_trace_log", new_callable=AsyncMock
    ), patch.object(
        MetadataGeneratorService, "_invoke_json", new_callable=AsyncMock
    ) as mock_invoke, patch(
        "app.services.sql_query_execution_service.dialect_from_data_source",
        return_value="clickhouse",
    ):
        mock_agent.return_value = None
        mock_get_llm.return_value = MagicMock()
        mock_invoke.side_effect = batch_results

        result = await MetadataGeneratorService.generate_from_ddl(
            content,
            progress_callback=collect_progress,
        )

    assert mock_invoke.await_count == 3
    table_names = [item["physical_name"] for item in result["tables"]]
    assert table_names.count("dup_shared") == 1
    assert "table_00" in table_names
    assert "table_08" in table_names
    assert "table_16" in table_names
    assert len(result["relationships"]) == 1
    assert result["_batch_count"] == 3
    assert (
        result["_debug"]["batch_concurrency"]
        == MetadataGeneratorService.IMPORT_BATCH_CONCURRENCY
    )
    assert any(
        event["phase"] == "batch_scanning" and event["unit_label"] == "表批次"
        for event in progress_events
    )
    assert progress_events[-1]["phase"] == "completed"
    assert progress_events[-1]["result_count"] == len(result["tables"])


@pytest.mark.asyncio
async def test_generate_from_ddl_keeps_success_when_one_batch_empty():
    """单批 tables 为空不应拖垮整次导入，只要其它批有结果。"""
    names = [f"table_{index:02d}" for index in range(16)]
    content = _yaml_for_tables(names)

    with patch(
        "app.services.metadata_generator.AgentManagerService.get_active_agent_config",
        new_callable=AsyncMock,
    ) as mock_agent, patch(
        "app.services.metadata_generator.AgentConfigProvider.get_configured_llm",
        new_callable=AsyncMock,
    ) as mock_get_llm, patch.object(
        MetadataGeneratorService, "_save_trace_log", new_callable=AsyncMock
    ), patch.object(
        MetadataGeneratorService, "_invoke_json", new_callable=AsyncMock
    ) as mock_invoke, patch(
        "app.services.sql_query_execution_service.dialect_from_data_source",
        return_value="clickhouse",
    ):
        mock_agent.return_value = None
        mock_get_llm.return_value = MagicMock()
        # AsyncMock 按调用次序消费 side_effect；一批成功一批空 tables。
        mock_invoke.side_effect = [
            {
                "tables": [_table("ok_a")],
                "metrics": [],
                "relationships": [],
            },
            ValueError("模型未返回任何表结构（tables 为空）。"),
        ]

        result = await MetadataGeneratorService.generate_from_ddl(content)

    assert mock_invoke.await_count == 2
    assert len(result["tables"]) >= 1
    assert result.get("_partial_success") is True
    assert result["_batch_count"] == 2


@pytest.mark.asyncio
async def test_generate_from_ddl_hard_fails_when_all_batches_empty():
    """全部批次空 tables 时仍硬失败。"""
    names = [f"table_{index:02d}" for index in range(16)]
    content = _yaml_for_tables(names)

    with patch(
        "app.services.metadata_generator.AgentManagerService.get_active_agent_config",
        new_callable=AsyncMock,
    ) as mock_agent, patch(
        "app.services.metadata_generator.AgentConfigProvider.get_configured_llm",
        new_callable=AsyncMock,
    ) as mock_get_llm, patch.object(
        MetadataGeneratorService, "_save_trace_log", new_callable=AsyncMock
    ), patch.object(
        MetadataGeneratorService, "_invoke_json", new_callable=AsyncMock
    ) as mock_invoke, patch(
        "app.services.sql_query_execution_service.dialect_from_data_source",
        return_value="clickhouse",
    ):
        mock_agent.return_value = None
        mock_get_llm.return_value = MagicMock()
        mock_invoke.side_effect = ValueError(
            "模型未返回任何表结构（tables 为空）。"
        )

        with pytest.raises(Exception) as exc_info:
            await MetadataGeneratorService.generate_from_ddl(content)

    assert "tables 为空" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_generate_from_ddl_single_batch_when_within_limit():
    content = _yaml_for_tables([f"table_{index}" for index in range(5)])

    with patch(
        "app.services.metadata_generator.AgentManagerService.get_active_agent_config",
        new_callable=AsyncMock,
    ) as mock_agent, patch(
        "app.services.metadata_generator.AgentConfigProvider.get_configured_llm",
        new_callable=AsyncMock,
    ) as mock_get_llm, patch.object(
        MetadataGeneratorService, "_save_trace_log", new_callable=AsyncMock
    ), patch.object(
        MetadataGeneratorService, "_invoke_json", new_callable=AsyncMock
    ) as mock_invoke, patch(
        "app.services.sql_query_execution_service.dialect_from_data_source",
        return_value="clickhouse",
    ):
        mock_agent.return_value = None
        mock_get_llm.return_value = MagicMock()
        mock_invoke.return_value = {
            "tables": [_table("table_0"), _table("table_4")],
            "metrics": [],
            "relationships": [],
        }

        result = await MetadataGeneratorService.generate_from_ddl(content)

    assert mock_invoke.await_count == 1
    assert result["_batch_count"] == 1
    assert len(result["tables"]) == 2


@pytest.mark.asyncio
async def test_generate_from_ddl_uses_bounded_concurrency():
    """多批时应有界并发调度 _invoke_json，而不是纯串行。"""
    names = [f"table_{index:02d}" for index in range(16)]
    content = _yaml_for_tables(names)
    in_flight = 0
    max_in_flight = 0
    lock = asyncio.Lock()

    async def slow_invoke(*_args, **_kwargs):
        nonlocal in_flight, max_in_flight
        async with lock:
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.05)
            return {
                "tables": [_table("t")],
                "metrics": [],
                "relationships": [],
            }
        finally:
            async with lock:
                in_flight -= 1

    with patch(
        "app.services.metadata_generator.AgentManagerService.get_active_agent_config",
        new_callable=AsyncMock,
    ) as mock_agent, patch(
        "app.services.metadata_generator.AgentConfigProvider.get_configured_llm",
        new_callable=AsyncMock,
    ) as mock_get_llm, patch.object(
        MetadataGeneratorService, "_save_trace_log", new_callable=AsyncMock
    ), patch.object(
        MetadataGeneratorService, "_invoke_json", new_callable=AsyncMock
    ) as mock_invoke, patch(
        "app.services.sql_query_execution_service.dialect_from_data_source",
        return_value="clickhouse",
    ):
        mock_agent.return_value = None
        mock_get_llm.return_value = MagicMock()
        mock_invoke.side_effect = slow_invoke

        result = await MetadataGeneratorService.generate_from_ddl(
            content,
            max_tables_per_batch=4,
            batch_concurrency=2,
        )

    assert mock_invoke.await_count == 4
    assert result["_batch_count"] == 4
    assert max_in_flight >= 2
    assert max_in_flight <= 2
