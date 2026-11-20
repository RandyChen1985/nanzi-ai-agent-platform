"""标准元数据 YAML 确定性导入：不经 LLM 映射为 ImportResult。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services.metadata_yaml_import import MetadataYamlImportService

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_TS = ROOT / "frontend/src/utils/metadataImportTemplates.ts"


def _extract_template_yaml() -> str:
    src = TEMPLATE_TS.read_text(encoding="utf-8")
    start = src.index("export const METADATA_IMPORT_TEMPLATE_YAML = `") + len(
        "export const METADATA_IMPORT_TEMPLATE_YAML = `"
    )
    end = src.index("`\n", start)
    return src[start:end]


def test_detects_import_template_yaml():
    content = _extract_template_yaml()
    assert MetadataYamlImportService.looks_like_structured_metadata_yaml(content)
    assert not MetadataYamlImportService.looks_like_structured_metadata_yaml(
        "CREATE TABLE demo (id INT);"
    )
    assert not MetadataYamlImportService.looks_like_structured_metadata_yaml(
        "请帮我分析这些表的业务含义"
    )


def test_parse_import_template_yaml_without_llm():
    content = _extract_template_yaml()
    result = MetadataYamlImportService.try_parse_to_import_result(content)
    assert result is not None
    assert result["_parse_mode"] == "yaml_deterministic"
    names = [t["physical_name"] for t in result["tables"]]
    assert names == ["demo_orders", "demo_users"]
    orders = result["tables"][0]
    assert orders["term"] == "演示订单表"
    assert orders["description"] == "存储演示业务的订单主数据"
    assert orders["synonyms"] == ["订单", "销售单"]
    assert "id" in orders["index_fields"]
    col_by_name = {c["physical_name"]: c for c in orders["columns"]}
    assert col_by_name["amount"]["type"] == "DECIMAL(18,2)"
    assert col_by_name["status"]["enums"] == [
        {"value": "pending", "label": "pending"},
        {"value": "paid", "label": "paid"},
        {"value": "closed", "label": "closed"},
    ]
    assert len(result["relationships"]) == 1
    rel = result["relationships"][0]
    assert rel["source_table"] == "demo_orders"
    assert rel["target_table"] == "demo_users"
    assert rel["type"] == "many_to_one"
    assert "user_id" in rel["condition"]
    # 模板 metrics: [] —— 不得臆造
    assert result["metrics"] == []


def test_parse_export_style_schema_chunks():
    content = """--- [Schema:1] type=table dataset=demo table=demo_orders ---
# 说明：dataset 仅为逻辑数据集 ID
table_name: demo_orders
table_desc: 演示订单表
dataset: demo
meta_name: 演示
description: 订单主数据
columns:
  - name: id
    type: BIGINT
    term: 订单主键
    desc: 主键
    pk: true
  - name: user_id
    type: BIGINT
    term: 用户
    desc: 下单用户
relationships:
  - target: demo_users
    direction: "->"
    type: many_to_one
    condition: demo_orders.user_id = demo_users.id

--- [Schema:2] type=table dataset=demo table=demo_users ---
table_name: demo_users
table_desc: 演示用户表
dataset: demo
description: 用户主数据
columns:
  - name: id
    type: BIGINT
    term: 用户主键
    desc: 主键
"""
    result = MetadataYamlImportService.try_parse_to_import_result(content)
    assert result is not None
    assert [t["physical_name"] for t in result["tables"]] == [
        "demo_orders",
        "demo_users",
    ]
    assert result["tables"][0]["term"] == "演示订单表"
    assert result["tables"][0]["columns"][0]["physical_name"] == "id"
    assert result["tables"][0]["columns"][0]["description"] == "主键"
    assert len(result["relationships"]) == 1
    assert result["relationships"][0]["source_table"] == "demo_orders"
    assert result["relationships"][0]["target_table"] == "demo_users"
    assert result["metrics"] == []


def test_parse_export_metrics_chunk_alongside_table():
    content = """--- [Schema:1] type=table dataset=demo table=orders ---
table_name: orders
table_desc: 订单
description: d
columns:
  - name: amount
    type: DECIMAL
    term: 金额
    desc: 金额

--- [Schema:2] type=metrics dataset=demo ---
dataset: demo
metrics_scope: 演示
metrics:
  - name: gmv
    display: 成交额
    desc: 订单金额合计
    unit: 元
    sql: SUM(amount)
"""
    result = MetadataYamlImportService.try_parse_to_import_result(content)
    assert result is not None
    assert len(result["tables"]) == 1
    assert len(result["metrics"]) == 1
    metric = result["metrics"][0]
    assert metric["name"] == "gmv"
    assert metric["display_name"] == "成交额"
    assert metric["calculation_logic"] == "SUM(amount)"
    assert metric["unit"] == "元"


def test_incomplete_or_non_yaml_returns_none():
    assert (
        MetadataYamlImportService.try_parse_to_import_result("not yaml at all")
        is None
    )
    # 看起来像 YAML 键但没有表
    assert (
        MetadataYamlImportService.try_parse_to_import_result("metrics: []\nrelationships: []\n")
        is None
    )
    assert (
        MetadataYamlImportService.try_parse_to_import_result(
            "CREATE TABLE t (id INT COMMENT 'x');"
        )
        is None
    )


def test_bom_and_fenced_export_yaml_parse():
    """UTF-8 BOM / markdown 围栏常见于下载或粘贴，不得静默失败后回退 AI。"""
    body = """--- [Schema:1] type=table dataset=demo table=demo_orders ---
table_name: demo_orders
table_desc: 演示订单表
description: 订单主数据
columns:
  - name: id
    type: BIGINT
    term: 订单主键
    desc: 主键
"""
    bom = "\ufeff" + body
    fenced = "```yaml\n" + body + "\n```"
    bom_fenced = "\ufeff```yaml\n" + body + "\n```"

    for label, content in (
        ("bom", bom),
        ("fenced", fenced),
        ("bom_fenced", bom_fenced),
    ):
        assert MetadataYamlImportService.looks_like_structured_metadata_yaml(
            content
        ), label
        result = MetadataYamlImportService.try_parse_to_import_result(content)
        assert result is not None, label
        assert result["_parse_mode"] == "yaml_deterministic"
        assert result["tables"][0]["physical_name"] == "demo_orders"


def test_structured_yaml_with_create_table_comment_still_detects():
    content = """# note: never write CREATE TABLE in SQL here
tables:
  - physical_name: demo_orders
    term: 订单
    description: d
    columns:
      - physical_name: id
        term: ID
        type: INT
        description: pk
"""
    assert MetadataYamlImportService.looks_like_structured_metadata_yaml(content)
    result = MetadataYamlImportService.try_parse_to_import_result(content)
    assert result is not None
    assert result["tables"][0]["physical_name"] == "demo_orders"


@pytest.mark.asyncio
async def test_import_ddl_endpoint_uses_yaml_path_without_llm():
    from app.api.portal.endpoints import metadata as endpoint_module

    content = _extract_template_yaml()
    with patch.object(
        endpoint_module.MetadataGeneratorService,
        "generate_from_ddl",
        new_callable=AsyncMock,
    ) as mock_ai:
        result = await endpoint_module.import_ddl({"ddl": content})
    mock_ai.assert_not_awaited()
    assert result["code"] == 200
    assert result["data"]["_parse_mode"] == "yaml_deterministic"
    assert len(result["data"]["tables"]) == 2


@pytest.mark.asyncio
async def test_import_ddl_force_ai_bypasses_yaml_parser():
    from app.api.portal.endpoints import metadata as endpoint_module

    content = _extract_template_yaml()
    with patch.object(
        endpoint_module.MetadataGeneratorService,
        "generate_from_ddl",
        new_callable=AsyncMock,
        return_value={"tables": [{"physical_name": "from_ai"}], "metrics": [], "relationships": []},
    ) as mock_ai:
        result = await endpoint_module.import_ddl(
            {"ddl": content, "force_ai": True}
        )
    mock_ai.assert_awaited_once()
    assert result["data"]["tables"][0]["physical_name"] == "from_ai"


@pytest.mark.asyncio
async def test_import_ddl_non_yaml_falls_back_to_ai():
    from app.api.portal.endpoints import metadata as endpoint_module

    with patch.object(
        endpoint_module.MetadataGeneratorService,
        "generate_from_ddl",
        new_callable=AsyncMock,
        return_value={"tables": [{"physical_name": "t1"}], "metrics": [], "relationships": []},
    ) as mock_ai:
        result = await endpoint_module.import_ddl(
            {"ddl": "CREATE TABLE t1 (id INT);"}
        )
    mock_ai.assert_awaited_once()
    assert result["data"]["tables"][0]["physical_name"] == "t1"


@pytest.mark.asyncio
async def test_import_structured_yaml_without_tables_returns_400_not_ai():
    from fastapi import HTTPException

    from app.api.portal.endpoints import metadata as endpoint_module

    with patch.object(
        endpoint_module.MetadataGeneratorService,
        "generate_from_ddl",
        new_callable=AsyncMock,
    ) as mock_ai:
        with pytest.raises(HTTPException) as exc:
            await endpoint_module.import_ddl(
                {"ddl": "metrics: []\nrelationships: []\n"}
            )
    assert exc.value.status_code == 400
    assert "未解析出任何表" in str(exc.value.detail)
    mock_ai.assert_not_awaited()


@pytest.mark.asyncio
async def test_import_bom_export_yaml_skips_llm():
    from app.api.portal.endpoints import metadata as endpoint_module

    content = (
        "\ufeff--- [Schema:1] type=table dataset=demo table=t1 ---\n"
        "table_name: t1\n"
        "table_desc: T\n"
        "description: d\n"
        "columns:\n"
        "  - name: id\n"
        "    type: INT\n"
        "    term: ID\n"
        "    desc: pk\n"
    )
    with patch.object(
        endpoint_module.MetadataGeneratorService,
        "generate_from_ddl",
        new_callable=AsyncMock,
    ) as mock_ai:
        result = await endpoint_module.import_ddl({"ddl": content})
    mock_ai.assert_not_awaited()
    assert result["data"]["_parse_mode"] == "yaml_deterministic"
    assert result["data"]["tables"][0]["physical_name"] == "t1"
