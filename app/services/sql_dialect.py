"""平台数据源方言映射（纯函数、无重依赖，便于单测与复用）。"""

from typing import Optional


_DATASOURCE_TYPE_PREFIX_DIALECT = {
    "dameng": "oracle",
    "dm8": "oracle",
    "oracle": "oracle",
    "mysql": "mysql",
    "doris": "mysql",
    "postgres": "postgres",
    "postgresql": "postgres",
    "pg": "postgres",
    "sqlserver": "tsql",
    "mssql": "tsql",
    "tsql": "tsql",
    "clickhouse": "clickhouse",
}


def to_sqlglot_dialect(dialect: str) -> str:
    """将平台/数据源方言名映射为 sqlglot 可识别的 read 方言。"""
    dialect_lower = str(dialect or "clickhouse").strip().lower()
    canonical = dialect_from_data_source(dialect_lower)
    if canonical != "clickhouse" or "clickhouse" in dialect_lower:
        return canonical
    # dialect_from_data_source 对未知名字默认返回 clickhouse；这里保留
    # starrocks/hive/spark/sqlite 等 sqlglot 原生支持的方言名。
    return dialect_lower or "clickhouse"


def dialect_from_data_source(data_source: Optional[str]) -> str:
    dialect = "clickhouse"
    ds_lower = data_source.strip().lower() if data_source else ""
    # 前端按 ``<db_type>_<name>`` 生成数据源名称；先看类型前缀可以区分
    # ``dameng_mysql_migrate`` 和 ``mysql_dameng_migrate``。名称是历史自
    # 定义值时再退回下面的子串兼容判断。``dm_`` 也常表示 Data Mart（集市层），
    # 不能作为高置信度类型前缀优先匹配，只放在显式方言关键词之后兜底。
    prefix = ds_lower.split("_", 1)[0]
    if prefix in _DATASOURCE_TYPE_PREFIX_DIALECT:
        return _DATASOURCE_TYPE_PREFIX_DIALECT[prefix]

    # 兼容无类型前缀或历史手工命名的数据源。
    if "mysql" in ds_lower or "doris" in ds_lower:
        dialect = "mysql"
    elif "oracle" in ds_lower:
        dialect = "oracle"
    elif "dameng" in ds_lower:
        dialect = "oracle"
    elif any(token in ds_lower for token in ("sqlserver", "mssql", "tsql")):
        dialect = "tsql"
    elif any(token in ds_lower for token in ("postgresql", "postgres", "pg")):
        dialect = "postgres"
    elif "clickhouse" in ds_lower:
        dialect = "clickhouse"
    elif ds_lower.startswith(("dm_", "dm8_")) or ds_lower in ("dm", "dm8"):
        dialect = "oracle"
    return dialect
