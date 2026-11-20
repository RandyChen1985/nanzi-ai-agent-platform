"""标准元数据 YAML 确定性导入：模板 / 平台导出 Schema → ImportResult，不经 LLM。"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import yaml

from app.services.metadata_generator import (
    ImportResult,
    MetricMetadata,
    RelationshipMetadata,
    TableMetadata,
)

logger = logging.getLogger(__name__)

_SCHEMA_HEADER_RE = re.compile(
    r"^---\s*\[Schema:\d+\][^\n]*---\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_LEADING_COMMENT_RE = re.compile(r"^(?:\s*#.*\n|\s*\n)+")
# 去掉注释后，正文是否像标准元数据 YAML
_STRUCTURED_HINT_RE = re.compile(
    r"(?m)^(?:---\s*\[Schema:|(?:tables|metrics|relationships|entities|table_name)\s*:)",
)
_FENCE_RE = re.compile(
    r"^\s*```(?:ya?ml|YML)?\s*\n([\s\S]*?)\n\s*```\s*$",
    re.IGNORECASE,
)
_CREATE_TABLE_RE = re.compile(r"(?im)^\s*CREATE\s+TABLE\b")


class MetadataYamlImportService:
    """将标准元数据 YAML 确定性映射为 ImportResult 预览结构。"""

    @staticmethod
    def normalize_yaml_input(content: str) -> str:
        """去掉 BOM / 围栏 / 杂散空白，避免「看起来像 YAML」却被 PyYAML 打回。"""
        text = str(content or "")
        if text.startswith("\ufeff"):
            text = text.lstrip("\ufeff")
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            return ""
        fenced = _FENCE_RE.match(text)
        if fenced:
            text = fenced.group(1).strip()
            if text.startswith("\ufeff"):
                text = text.lstrip("\ufeff")
        return text

    @staticmethod
    def looks_like_structured_metadata_yaml(content: str) -> bool:
        """检测是否为导入模板或平台导出 Schema YAML（非 DDL / 自由文本）。"""
        text = MetadataYamlImportService.normalize_yaml_input(content)
        if not text:
            return False
        # 纯 DDL 排除；若正文已有 Schema/tables 结构，即使某处出现 CREATE TABLE 仍按 YAML 处理
        has_structured_hint = bool(_STRUCTURED_HINT_RE.search(text))
        if _CREATE_TABLE_RE.search(text) and not has_structured_hint:
            return False
        stripped = _LEADING_COMMENT_RE.sub("", text).lstrip()
        if not stripped:
            return False
        if _STRUCTURED_HINT_RE.search(stripped) or has_structured_hint:
            return True
        return False

    @staticmethod
    def try_parse_to_import_result(content: str) -> Optional[Dict[str, Any]]:
        """解析成功返回与 generate_from_ddl 同形的 dict；否则 None。

        对已识别为标准元数据 YAML 的输入，解析异常会向上抛出，避免静默回退 LLM。
        未识别为标准 YAML 时返回 None，由调用方走 AI。
        """
        if not MetadataYamlImportService.looks_like_structured_metadata_yaml(content):
            return None
        text = MetadataYamlImportService.normalize_yaml_input(content)
        try:
            docs = MetadataYamlImportService._load_yaml_documents(text)
            if not docs:
                logger.info("[YAML 确定性导入] 识别为 YAML 但文档为空")
                return None
            tables: List[Dict[str, Any]] = []
            metrics: List[Dict[str, Any]] = []
            relationships: List[Dict[str, Any]] = []
            for doc in docs:
                if not isinstance(doc, dict):
                    continue
                t, m, r = MetadataYamlImportService._map_document(doc)
                tables.extend(t)
                metrics.extend(m)
                relationships.extend(r)

            tables = MetadataYamlImportService._dedupe_by_key(tables, "physical_name")
            metrics = MetadataYamlImportService._dedupe_by_key(metrics, "name")
            relationships = MetadataYamlImportService._dedupe_relationships(relationships)

            if not tables:
                logger.info(
                    "[YAML 确定性导入] 识别为 YAML 但未解析出任何表"
                )
                return None

            payload = ImportResult(
                tables=[TableMetadata.model_validate(t) for t in tables],
                metrics=[MetricMetadata.model_validate(m) for m in metrics],
                relationships=[
                    RelationshipMetadata.model_validate(r) for r in relationships
                ],
            ).model_dump()
            payload["_parse_mode"] = "yaml_deterministic"
            payload["_trace_id"] = "yaml-deterministic"
            logger.info(
                "[YAML 确定性导入] 解析成功 | tables=%s metrics=%s relationships=%s",
                len(payload["tables"]),
                len(payload["metrics"]),
                len(payload["relationships"]),
            )
            return payload
        except Exception as exc:
            logger.warning(
                "[YAML 确定性导入] 标准 YAML 解析失败（不回退 AI）: %s",
                exc,
                exc_info=True,
            )
            raise

    @staticmethod
    def _load_yaml_documents(content: str) -> List[Any]:
        text = MetadataYamlImportService.normalize_yaml_input(content)
        # 平台导出：多段 --- [Schema:N] ... ---
        if _SCHEMA_HEADER_RE.search(text) or re.search(
            r"(?m)^---\s*\[Schema:", text
        ):
            parts = re.split(
                r"(?m)(?=^---\s*\[Schema:)",
                text,
            )
            docs: List[Any] = []
            for part in parts:
                body = MetadataYamlImportService._strip_schema_header(part).strip()
                if not body:
                    continue
                loaded = yaml.safe_load(body)
                if loaded is not None:
                    docs.append(loaded)
            return docs

        # 普通多文档 YAML
        docs = list(yaml.safe_load_all(text))
        return [doc for doc in docs if doc is not None]

    @staticmethod
    def _strip_schema_header(chunk: str) -> str:
        text = str(chunk or "")
        # 去掉首行 --- [Schema:…] ---
        text = re.sub(
            r"(?im)^---\s*\[Schema:\d+\][^\n]*---\s*\n?",
            "",
            text,
            count=1,
        )
        # RAG note 注释行保留亦可被 yaml 忽略；去掉纯 # 说明行无妨
        return text

    @staticmethod
    def _map_document(
        doc: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
        tables: List[Dict[str, Any]] = []
        metrics: List[Dict[str, Any]] = []
        relationships: List[Dict[str, Any]] = []

        # 导入模板 / entities 列表
        raw_tables = doc.get("tables")
        if raw_tables is None and "entities" in doc:
            raw_tables = doc.get("entities")
        if isinstance(raw_tables, list):
            for item in raw_tables:
                if isinstance(item, dict):
                    mapped = MetadataYamlImportService._map_table(item)
                    if mapped:
                        tables.append(mapped)

        # 单表导出 chunk：顶层 table_name
        if not isinstance(raw_tables, list) and (
            "table_name" in doc or "physical_name" in doc
        ):
            mapped = MetadataYamlImportService._map_table(doc)
            if mapped:
                tables.append(mapped)
                # 导出 YAML 内嵌的表级 relationships
                for rel in MetadataYamlImportService._map_embedded_relationships(
                    mapped["physical_name"], doc.get("relationships")
                ):
                    relationships.append(rel)

        if isinstance(doc.get("relationships"), list) and isinstance(raw_tables, list):
            for rel in doc.get("relationships") or []:
                mapped_rel = MetadataYamlImportService._map_relationship(rel)
                if mapped_rel:
                    relationships.append(mapped_rel)

        if isinstance(doc.get("metrics"), list):
            # 指标块可能是 metrics_scope 导出，或模板顶层 metrics
            for metric in doc.get("metrics") or []:
                mapped_m = MetadataYamlImportService._map_metric(metric)
                if mapped_m:
                    metrics.append(mapped_m)

        return tables, metrics, relationships

    @staticmethod
    def _map_table(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        physical = (
            raw.get("physical_name")
            or raw.get("table_name")
            or raw.get("name")
        )
        if not physical or not str(physical).strip():
            return None
        physical_name = str(physical).strip()
        term = str(
            raw.get("term")
            or raw.get("table_desc")
            or raw.get("display_name")
            or physical_name
        ).strip()
        # 导出 YAML：table_desc=业务名，description=详述；勿把 table_desc 填进 description
        if raw.get("description") is not None:
            description = str(raw.get("description") or "").strip()
        else:
            description = ""

        synonyms = MetadataYamlImportService._as_str_list(raw.get("synonyms"))
        partition_fields = MetadataYamlImportService._as_str_list(
            raw.get("partition_fields")
        )
        index_fields = MetadataYamlImportService._as_str_list(raw.get("index_fields"))

        columns: List[Dict[str, Any]] = []
        for col in raw.get("columns") or []:
            if isinstance(col, dict):
                mapped_col = MetadataYamlImportService._map_column(col)
                if mapped_col:
                    columns.append(mapped_col)

        return {
            "physical_name": physical_name,
            "term": term or physical_name,
            "description": description,
            "synonyms": synonyms,
            "partition_fields": partition_fields,
            "index_fields": index_fields,
            "columns": columns,
        }

    @staticmethod
    def _map_column(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        physical = raw.get("physical_name") or raw.get("name")
        if not physical or not str(physical).strip():
            return None
        physical_name = str(physical).strip()
        term = str(raw.get("term") or physical_name).strip()
        col_type = str(raw.get("type") or "STRING").strip() or "STRING"
        description = str(
            raw.get("description") if raw.get("description") is not None else raw.get("desc") or ""
        ).strip()
        synonyms = MetadataYamlImportService._as_str_list(raw.get("synonyms"))
        enums = MetadataYamlImportService._normalize_enums(raw.get("enums"))
        return {
            "physical_name": physical_name,
            "term": term or physical_name,
            "type": col_type,
            "description": description,
            "enums": enums,
            "synonyms": synonyms,
        }

    @staticmethod
    def _map_metric(raw: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            return None
        name = raw.get("name")
        if not name or not str(name).strip():
            return None
        display = str(
            raw.get("display_name") or raw.get("display") or name
        ).strip()
        description = str(
            raw.get("description")
            if raw.get("description") is not None
            else raw.get("desc") or ""
        ).strip()
        logic = str(
            raw.get("calculation_logic")
            if raw.get("calculation_logic") is not None
            else raw.get("sql") or raw.get("calculation") or ""
        ).strip()
        unit = str(raw.get("unit") or "").strip()
        return {
            "name": str(name).strip(),
            "display_name": display,
            "description": description,
            "calculation_logic": logic,
            "unit": unit,
        }

    @staticmethod
    def _map_relationship(raw: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            return None
        source = raw.get("source_table") or raw.get("source")
        target = raw.get("target_table") or raw.get("target")
        if not source or not target:
            return None
        # 模板用 relation_type；ImportResult / AI 路径用 type
        rel_type = str(
            raw.get("type")
            or raw.get("relation_type")
            or "many_to_one"
        ).strip()
        condition = str(raw.get("condition") or raw.get("join_condition") or "").strip()
        description = str(raw.get("description") or "").strip()
        source_table = MetadataYamlImportService._table_ref_to_name(source)
        target_table = MetadataYamlImportService._table_ref_to_name(target)
        if not condition and raw.get("source") and raw.get("target"):
            # 离线脚本风格 source/target = table.column
            condition = f"{source} = {target}"
        if not source_table or not target_table:
            return None
        return {
            "source_table": source_table,
            "target_table": target_table,
            "type": rel_type,
            "condition": condition,
            "description": description,
        }

    @staticmethod
    def _table_ref_to_name(ref: Any) -> str:
        """物理表名，或 table.column / db.table.column → 表名。"""
        text = str(ref or "").strip()
        if not text:
            return ""
        if "." not in text:
            return text
        parts = text.split(".")
        # table.column → table；db.table.column → table
        if len(parts) >= 2:
            return parts[-2]
        return text

    @staticmethod
    def _map_embedded_relationships(
        current_table: str, raw_list: Any
    ) -> List[Dict[str, Any]]:
        """导出 Schema 中挂在表下的 relationships（target/direction/condition）。"""
        if not isinstance(raw_list, list):
            return []
        out: List[Dict[str, Any]] = []
        for rel in raw_list:
            if not isinstance(rel, dict):
                continue
            other = rel.get("target")
            if not other:
                continue
            direction = str(rel.get("direction") or "->").strip()
            if direction == "<-":
                source_table, target_table = str(other).strip(), current_table
            else:
                source_table, target_table = current_table, str(other).strip()
            out.append(
                {
                    "source_table": source_table,
                    "target_table": target_table,
                    "type": str(rel.get("type") or rel.get("relation_type") or "many_to_one"),
                    "condition": str(rel.get("condition") or "").strip(),
                    "description": str(rel.get("description") or "").strip(),
                }
            )
        return out

    @staticmethod
    def _normalize_enums(raw: Any) -> List[Dict[str, Any]]:
        if not raw:
            return []
        if not isinstance(raw, list):
            return []
        out: List[Dict[str, Any]] = []
        for item in raw:
            if isinstance(item, dict):
                out.append(item)
            else:
                out.append({"value": item, "label": str(item)})
        return out

    @staticmethod
    def _as_str_list(raw: Any) -> List[str]:
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(x).strip() for x in raw if str(x).strip()]
        return [str(raw).strip()] if str(raw).strip() else []

    @staticmethod
    def _dedupe_by_key(
        items: List[Dict[str, Any]], key: str
    ) -> List[Dict[str, Any]]:
        seen = set()
        out: List[Dict[str, Any]] = []
        for item in items:
            value = str(item.get(key) or "").strip().lower()
            if not value or value in seen:
                continue
            seen.add(value)
            out.append(item)
        return out

    @staticmethod
    def _dedupe_relationships(
        items: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        seen = set()
        out: List[Dict[str, Any]] = []
        for item in items:
            sig = (
                str(item.get("source_table") or "").strip().lower(),
                str(item.get("target_table") or "").strip().lower(),
                str(item.get("condition") or "").strip().lower(),
            )
            if sig in seen or not sig[0] or not sig[1]:
                continue
            seen.add(sig)
            out.append(item)
        return out
