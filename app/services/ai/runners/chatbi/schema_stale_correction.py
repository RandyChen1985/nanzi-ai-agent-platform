"""ChatBI schema-stale correction driven by database query errors (方案 A).

背景：底层表 DDL 变更后，get_dataset_schema 返回的 Schema（缓存/RAG 索引）可能已过时，
SQL 执行后数据库会报 ``unknown column xxx`` / ``column xxx does not exist`` 等错误。
数据库报错是物理真相。本模块据此把「报错字段」与「当前 Schema 已声明的列」做对照：

* 报错字段**确实在当前 Schema 中**，且表归属可确定（表名限定或 SQL 外层查询引用/别名能
  唯一映射；别名与同名表冲突、仅 CTE/子查询内层基表命中均属不可确定）→ 判断为「真实过时列」：
  把它从当轮可见 Schema 中剔除，构造纠正后的 Schema，让模型绕开失效列重写 SQL（database wins）。
* 报错字段**不在当前 Schema 中**，或前缀是 CTE/子查询别名、未在 SQL 引用、多表同名列/
  别名歧义无法确定归属、提供了 SQL 但解析失败 → 判断为「模型编造/别名/作用域问题」：
  **绝不剔除**（Schema 里本就没有可删的东西，也绝不是物理字段缺失），走既有 schema 重查 /
  invalid-identifier 纠错路径，防止诱导编造、错删真实字段与跨表误报。

本模块只做「内存态当轮视图」的纠正，不持久化、不污染源 Schema / RAG（那是长期根治方案的事）。
刻意保持纯函数，便于单测。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.services.ai.runners.chatbi.sql_gates import (
    extract_invalid_sql_identifiers,
    is_schema_reference_sql_error,
    normalize_sql_identifier,
)

logger = logging.getLogger(__name__)

# 表内全部失效列都被剔除后，视为该表已无可用查询列。
_TABLE_EXHAUSTED_MARKER = "# [stale: DDL 已变更，该表已无剩余可用列]"


@dataclass
class StaleColumn:
    """一个被数据库报错点名的字段是否应作为「过时列」剔除。"""

    field_name: str
    table_key: str | None
    safe_to_drop: bool
    reason: str = ""


@dataclass
class StaleCorrection:
    """当轮 Schema 纠正结果。"""

    stale_columns: list[StaleColumn] = field(default_factory=list)
    corrected_schema_output: str = ""
    # 剔除后各表剩余可用列（normalized table_key -> [column_name]）
    remaining_table_columns: dict[str, list[str]] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return any(c.safe_to_drop for c in self.stale_columns)


@dataclass
class SqlTableScope:
    """从 SQL 解析出的表引用作用域，用于把报错列精准归因到物理表。

    - ``references``：**外层查询可直接访问**的物理表引用（有 schema 时保留 ``schema.table``）。
      CTE / 子查询内部的基表不计入（它们不直接暴露给外层查询，外层引用的是派生结果集）。
    - ``named``：可用于限定的名字（表别名 / 表名 / schema.table）→ 候选物理表引用集合；
      多候选表示别名或同名表存在歧义，归因时必须拒绝。
    - ``derived_aliases``：CTE 与子查询别名（派生结果集，不是物理表）。
    - ``nested_references``：仅出现在 CTE / 子查询内部的物理表引用（仅供诊断，不参与归因）。
    """

    references: set[str] = field(default_factory=set)
    named: dict[str, set[str]] = field(default_factory=dict)
    derived_aliases: set[str] = field(default_factory=set)
    nested_references: set[str] = field(default_factory=set)


def _parse_sql_expression(sql: str) -> Any | None:
    """尝试按常见方言解析 SQL；任何失败都返回 None，由调用方降级为保守模式。"""
    text = str(sql or "").strip()
    if not text:
        return None
    try:
        import sqlglot
    except Exception:
        return None
    for dialect in (None, "mysql", "postgres", "oracle", "tsql", "clickhouse"):
        try:
            if dialect:
                return sqlglot.parse_one(text, read=dialect)
            return sqlglot.parse_one(text)
        except Exception:
            continue
    return None


def extract_sql_table_scope(sql: str) -> SqlTableScope | None:
    """解析 SQL 得到表引用、别名映射与派生表别名；解析失败返回 None。"""
    expression = _parse_sql_expression(sql)
    if expression is None:
        return None
    try:
        from sqlglot import exp
    except Exception:
        return None

    scope = SqlTableScope()
    for cte in expression.find_all(exp.CTE):
        alias = str(cte.alias_or_name or "").strip().lower()
        if alias:
            scope.derived_aliases.add(alias)
    for subquery in expression.find_all(exp.Subquery):
        alias = str(subquery.alias or "").strip().lower()
        if alias:
            scope.derived_aliases.add(alias)

    for table in expression.find_all(exp.Table):
        name = str(table.name or "").strip().lower()
        if not name:
            continue
        db = str(table.db or "").strip().lower()
        # CTE / 子查询派生结果集的引用不是物理表（含同名遮蔽场景）
        if not db and name in scope.derived_aliases:
            continue
        reference = f"{db}.{name}" if db else name
        # CTE / 子查询内部的基表不直接暴露给外层查询作用域
        if table.find_ancestor(exp.CTE, exp.Subquery) is not None:
            scope.nested_references.add(reference)
            continue
        scope.references.add(reference)
        table_alias = str(table.alias or "").strip().lower()
        if table_alias:
            scope.named.setdefault(table_alias, set()).add(reference)
        scope.named.setdefault(name, set()).add(reference)
        if db:
            scope.named.setdefault(reference, set()).add(reference)
    return scope


def _table_key_matches_reference(table_key: str, reference: str) -> bool:
    """表 key 与 SQL 表引用是否指向同一张物理表。

    SQL 显式写了 schema 时必须完整匹配；SQL 只写裸表名时允许按裸表名匹配
    （多 schema 同名表的歧义由调用方按「不唯一则不猜」处理）。
    """
    norm_key = normalize_sql_identifier(table_key)
    norm_ref = normalize_sql_identifier(reference)
    if not norm_key or not norm_ref:
        return False
    if "." in norm_ref:
        return norm_key == norm_ref
    return norm_key.split(".")[-1] == norm_ref


def _match_table_key_by_name(name: str, table_keys: list[str]) -> str | None:
    """按表名精确匹配；同名候选多于一个时返回 None（不猜表）。"""
    norm_name = normalize_sql_identifier(name)
    if not norm_name:
        return None
    exact = [
        tk for tk in table_keys
        if normalize_sql_identifier(tk) == norm_name
    ]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    if "." in norm_name:
        return None
    bare_matches = [
        tk for tk in table_keys
        if normalize_sql_identifier(tk).split(".")[-1] == norm_name
    ]
    if len(bare_matches) == 1:
        return bare_matches[0]
    return None


def _candidate_identifiers(message: str) -> list[str]:
    """从错误文本提取候选字段名（复用现有解析）。"""
    return list(dict.fromkeys(extract_invalid_sql_identifiers(message)))


def _classify_stale_with_scope(
    candidate: str,
    *,
    table_keys: set[str] | list[str],
    schema_columns: dict[str, list[str]],
    scope: SqlTableScope | None,
    sql_provided: bool,
) -> StaleColumn:
    """在已解析的 SQL 作用域下判定候选字段是否可剔除（内部实现）。"""
    norm = normalize_sql_identifier(candidate)
    prefix = ""
    if "." in norm:
        parts = norm.split(".")
        bare_name = parts[-1]
        prefix = parts[-2]
    else:
        bare_name = norm

    if not bare_name:
        return StaleColumn(candidate, None, False, "无有效列名")

    # 提供了 SQL 却解析失败：不能退回「按表名/唯一表猜归属」，一律保守不剔除。
    if sql_provided and scope is None:
        return StaleColumn(
            candidate, None, False,
            "SQL 解析失败，无法确认表归属，不判定物理列缺失",
        )

    sorted_keys = sorted(table_keys)
    matched_table_key: str | None = None

    if prefix:
        # 1. 前缀是 CTE / 子查询别名：属于派生结果集作用域，不是物理表列缺失
        if scope is not None and prefix in scope.derived_aliases:
            return StaleColumn(
                candidate, None, False,
                "报错前缀为 CTE/子查询别名，属于 SQL 作用域问题，不判定物理列缺失",
            )

        # 2. 带 SQL 时，前缀必须能在 SQL 里解析到真实表（表名或表别名）；否则不猜表
        if scope is not None:
            references = scope.named.get(prefix) or set()
            if not references:
                return StaleColumn(
                    candidate, None, False,
                    "报错前缀未在 SQL 表引用/别名中出现，属于 SQL 写法问题，不判定物理列缺失",
                )
            scoped_matches = [
                tk for tk in sorted_keys
                if any(_table_key_matches_reference(tk, ref) for ref in references)
            ]
            if len(scoped_matches) != 1:
                return StaleColumn(
                    candidate, None, False,
                    "SQL 表引用无法唯一匹配到已声明物理表，不猜表",
                )
            matched_table_key = scoped_matches[0]
        else:
            # 3. 无 SQL 上下文时只接受前缀与已声明表名精确匹配
            matched_table_key = _match_table_key_by_name(prefix, sorted_keys)
            if matched_table_key is None:
                return StaleColumn(
                    candidate, None, False,
                    "报错前缀未匹配到已声明物理表，不猜表",
                )

        cols = schema_columns.get(matched_table_key, [])
        if not any(normalize_sql_identifier(c) == bare_name for c in cols):
            return StaleColumn(
                candidate, matched_table_key, False,
                "前缀指向的表未声明该列，判定为编造/未知列，不剔除",
            )
    else:
        # 无表限定：必须在 SQL 引用的表（若有 SQL 上下文）或全部已声明表中唯一命中
        declared_keys = [
            tk for tk in sorted_keys
            if any(normalize_sql_identifier(c) == bare_name for c in schema_columns.get(tk, []))
        ]
        if scope is not None:
            declared_keys = [
                tk for tk in declared_keys
                if any(_table_key_matches_reference(tk, ref) for ref in scope.references)
            ]
        if not declared_keys:
            return StaleColumn(candidate, None, False, "schema 未声明，判定为编造/未知列，不剔除")
        if len(declared_keys) > 1:
            return StaleColumn(
                candidate, None, False,
                "多张表均声明该列且无法确定归属，不猜表",
            )
        matched_table_key = declared_keys[0]

    if matched_table_key is None:
        return StaleColumn(candidate, None, False, "无法确定归属表，不猜表")

    # 命中已声明列 → 数据库却报不存在 → 真实过时列，允许剔除。
    return StaleColumn(candidate, matched_table_key, True, "schema 已声明但数据源报不存在，判定过时")


def classify_stale(
    candidate: str,
    *,
    table_keys: set[str] | list[str],
    schema_columns: dict[str, list[str]],
    sql: str = "",
) -> StaleColumn:
    """判断单个候选字段是否应作为「过时列」剔除。

    剔除的唯一合法条件：该列名在当前 Schema 的某张表**已声明**（normalized 命中），
    且表归属可确定。这样能严格区分「真实过时列」（可删）与「模型编造/别名」（绝不删）。

    表归属必须可确定：支持带表名限定（如 ``table.col`` 或 ``schema.table.col``）
    或传入 SQL 上下文（解析表引用与别名）。无法确定归属、或提供了 SQL 但解析失败时
    一律不剔除、不猜表，避免把 SQL 作用域问题误判为物理字段缺失
    （例如漏 JOIN、子查询别名、同名列）。
    """
    sql_provided = bool(str(sql or "").strip())
    scope = extract_sql_table_scope(sql) if sql_provided else None
    return _classify_stale_with_scope(
        candidate,
        table_keys=table_keys,
        schema_columns=schema_columns,
        scope=scope,
        sql_provided=sql_provided,
    )


def build_stale_correction(
    message: str,
    *,
    table_bindings: dict[str, Any] | None = None,
    schema_table_columns: dict[str, list[str]] | None = None,
    sql: str = "",
) -> StaleCorrection:
    """从 SQL 执行错误构造当轮 Schema 纠正结果。

    参数与 ``tool_result_handlers`` 中 state 的字段一一对应：
    - ``table_bindings``      -> ``state.table_bindings``
    - ``schema_table_columns``-> ``state.schema_table_columns``
    - ``sql``                 -> 报错 SQL（用于解析表引用/别名，避免跨表猜归属）
    任意一个为空时退化为无纠正（不误伤）。
    """
    schema_columns = dict(schema_table_columns or {})
    table_bindings = dict(table_bindings or {})
    if not schema_columns or not table_bindings:
        return StaleCorrection()

    table_keys = set(schema_columns.keys())
    candidates = _candidate_identifiers(str(message or ""))
    sql_provided = bool(str(sql or "").strip())
    scope = extract_sql_table_scope(sql) if sql_provided else None

    stale_list: list[StaleColumn] = []
    for cand in candidates:
        stale_list.append(
            _classify_stale_with_scope(
                cand,
                table_keys=table_keys,
                schema_columns=schema_columns,
                scope=scope,
                sql_provided=sql_provided,
            )
        )
    droppable = [s for s in stale_list if s.safe_to_drop]
    if not droppable:
        return StaleCorrection(stale_columns=stale_list)

    # 统计每张表需要剔除的失效列集合（支持单表多失效列）
    dropped_by_table: dict[str, set[str]] = {}
    for s in droppable:
        if s.table_key:
            dropped_by_table.setdefault(s.table_key, set()).add(
                normalize_sql_identifier(s.field_name)
            )

    # 构造纠正后的当轮可见 Schema 文本：剔除全部失效列。
    corrected = _drop_columns_from_schema_output(
        dropped_by_table,
        schema_table_columns=schema_columns,
        table_bindings=table_bindings,
    )
    remaining = _remaining_table_columns(dropped_by_table, schema_columns)
    return StaleCorrection(
        stale_columns=stale_list,
        corrected_schema_output=corrected,
        remaining_table_columns=remaining,
    )


def _drop_columns_from_schema_output(
    dropped_by_table: dict[str, set[str]],
    *,
    schema_table_columns: dict[str, list[str]],
    table_bindings: dict[str, Any],
) -> str:
    """基于现有 table_bindings / schema_table_columns 重建一份剔除失效列的 Schema YAML。

    支持每张表剔除多个失效列（传入 dropped_by_table 映射表到规范化字段名集合）。
    """
    lines: list[str] = []
    for table_key, binding in table_bindings.items():
        cols = schema_table_columns.get(table_key, [])
        if not cols:
            continue
        drop_set = dropped_by_table.get(table_key, set())
        remain = [
            c
            for c in cols
            if normalize_sql_identifier(c) not in drop_set
        ]
        dataset_name = str(getattr(binding, "dataset_name", "") or "")
        physical = str(getattr(binding, "physical_name", "") or table_key)
        if dataset_name:
            lines.append(f"dataset: {dataset_name}")
        lines.append(f"table_name: {physical}")
        if not remain:
            lines.append(_TABLE_EXHAUSTED_MARKER)
        else:
            lines.append("columns: " + ", ".join(remain))
        lines.append("")
    return "\n".join(lines).strip()


def _remaining_table_columns(
    dropped_by_table: dict[str, set[str]],
    schema_columns: dict[str, list[str]],
) -> dict[str, list[str]]:
    """剔除失效列后，各表剩余可用列（供 prompt / final guard 用）。"""
    remaining: dict[str, list[str]] = {}
    for table_key, cols in schema_columns.items():
        dropped = dropped_by_table.get(table_key, set())
        keep = [c for c in cols if normalize_sql_identifier(c) not in dropped]
        if keep:
            remaining[table_key] = keep
    return remaining


def build_stale_repair_hint(correction: StaleCorrection) -> str:
    """生成给模型的强约束修复提示：已剔除的失效列 + 各表剩余可用列。"""
    if not correction.usable:
        return ""
    dropped = [
        f"{s.field_name}（表 {s.table_key}）" for s in correction.stale_columns if s.safe_to_drop
    ]
    remaining_lines: list[str] = []
    for table_key, cols in correction.remaining_table_columns.items():
        remaining_lines.append(f"- {table_key}: {', '.join(cols)}")

    text = (
        "【以数据库为准，剔除过时字段】数据库实际执行后明确指出以下列已不存在，"
        f"平台已从当前 Schema 中剔除：{', '.join(dropped)}。\n"
        "请在重写 SQL 时彻底移除这些字段（SELECT/JOIN/WHERE/GROUP BY/ORDER BY/别名均不得再引用），"
        "只使用下列数据库确认仍然存在的物理列：\n"
        + ("\n".join(remaining_lines) if remaining_lines else "（相关表已无可查询列，请更换查询对象）")
        + "\n禁止凭空编造新列名；若确无可用列，应如实说明无法查询。"
    )
    return text


def is_stale_driver_error(message: str) -> bool:
    """是否属于「字段/列不存在」类错误（方案 A 的驱动条件）。"""
    return is_schema_reference_sql_error(message)
