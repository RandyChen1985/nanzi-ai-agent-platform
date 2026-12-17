"""平台数据源方言映射（纯函数、无重依赖，便于单测与复用）。"""

from typing import Optional


def to_sqlglot_dialect(dialect: str) -> str:
    """将平台/数据源方言名映射为 sqlglot 可识别的 read 方言。"""
    dialect_lower = str(dialect or "clickhouse").strip().lower()
    if dialect_lower in ("sqlserver", "mssql"):
        return "tsql"
    if dialect_lower in ("postgres", "postgresql", "pg"):
        return "postgres"
    if dialect_lower in ("dameng", "dm", "dm8") or dialect_lower.startswith("dm8_"):
        # 达梦兼容 Oracle 方言
        return "oracle"
    return dialect_lower or "clickhouse"


def dialect_from_data_source(data_source: Optional[str]) -> str:
    dialect = "clickhouse"
    ds_lower = data_source.lower() if data_source else ""
    if "mysql" in ds_lower or "doris" in ds_lower:
        dialect = "mysql"
    elif "oracle" in ds_lower:
        dialect = "oracle"
    elif "dameng" in ds_lower or ds_lower.startswith("dm_") or ds_lower in ("dm", "dm8") or ds_lower.startswith("dm8_"):
        # 达梦数据库兼容 Oracle 方言（ROWNUM / DUAL / DBMS_METADATA 等）
        dialect = "oracle"
    elif any(token in ds_lower for token in ("sqlserver", "mssql", "tsql")):
        dialect = "tsql"
    elif any(token in ds_lower for token in ("postgresql", "postgres", "pg")):
        dialect = "postgres"
    return dialect
