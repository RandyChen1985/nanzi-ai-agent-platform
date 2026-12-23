"""ChatBI SQL 相对时间范围门禁（保守放行版）。

职责与边界（请勿破坏此边界）：
- 仅用于拦住大模型最常见的「相对时间幻觉」（例如用户问「本月/今年/今天」，
  SQL 却写成去年或明显不交的日期区间）。
- **保守放行原则（零误杀优先）**：
  - 只校验明确、无歧义的日期条件：裸列或纯日期类型转换（``DATE(col)`` /
    ``CAST(col AS DATE/TIMESTAMP)`` / ``TO_DATE`` / ``STR_TO_DATE``）与标准
    ``YYYY-MM-DD`` / ``YYYY-MM`` 字面量、常用常量日期函数（``CURRENT_DATE`` /
    ``NOW()`` / ``DATE_ADD`` / ``DATE_SUB`` / ``INTERVAL`` / 常量 ``DATE_TRUNC``）、
    以及定长补零前缀 ``LIKE 'YYYY-MM%'`` 的比较。
  - 遇到非确定模式——例如主体侧 ``DATE_FORMAT`` 跨精度、主体侧 ``DATE_ADD`` /
    ``DATE_SUB`` / ``DATE_TRUNC`` / ``LAST_DAY`` 位移或周期函数、纯 4 位数字编码、
    多层 CTE 投影改名/偏移、``UNION`` 含无约束分支或未命名聚合、``NOT`` 取反、
    子查询主体——一律视为「无法确定 → 保守放行」，不再堆砌跨方言符号反推。
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import sqlglot
from sqlglot import exp as sg_exp

from app.services.ai.time_anchor import (
    RelativeTimeExpectation,
    _coalesce_timezone,
    _resolve_now,
    resolve_relative_time_expectations,
)
from app.services.sql_dialect import to_sqlglot_dialect

TIME_RANGE_GATE_PREFIX = "[TIME_RANGE_GATE]"

DateInterval = tuple[date | None, date | None]
DateIntervalSet = tuple[DateInterval, ...]
_ANY_DATE: DateIntervalSet = ((None, None),)

_SQL_DATE_LITERAL_PATTERNS = (
    re.compile(r"DATE\s+'(\d{4})-(\d{2})-(\d{2})'", re.IGNORECASE),
    re.compile(r"TO_DATE\s*\(\s*'(\d{4})-(\d{2})-(\d{2})'", re.IGNORECASE),
    re.compile(r"TO_DATE\s*\(\s*'(\d{4})/(\d{2})/(\d{2})'", re.IGNORECASE),
    re.compile(r"'(\d{4})-(\d{2})-(\d{2})'"),
    re.compile(r"'(\d{4})/(\d{2})/(\d{2})'"),
)

_SQL_COMPARISON_OP: dict[type[sg_exp.Expression], str] = {
    sg_exp.EQ: "eq",
    sg_exp.GT: "gt",
    sg_exp.GTE: "gte",
    sg_exp.LT: "lt",
    sg_exp.LTE: "lte",
}

_SQL_COMPARISON_REVERSED: dict[str, str] = {
    "eq": "eq",
    "gt": "lt",
    "gte": "lte",
    "lt": "gt",
    "lte": "gte",
}

_SIMPLE_DATE_WRAPPERS = (
    sg_exp.TsOrDsToDate,
    sg_exp.TsOrDsToTimestamp,
    sg_exp.Date,
    sg_exp.DateStrToDate,
    sg_exp.StrToDate,
    sg_exp.StrToTime,
    sg_exp.Timestamp,
    sg_exp.TimeStrToTime,
)


@dataclass(frozen=True)
class TimeRangeGateResult:
    """一次时间范围门禁的结构化结果。"""

    blocked: bool = False
    reason: str = ""
    expectations: tuple[RelativeTimeExpectation, ...] = ()
    actual_intervals: DateIntervalSet = ()
    evidence: tuple[str, ...] = ()
    used_fallback: bool = False


@dataclass(frozen=True)
class _SqlDateValue:
    """SQL 日期常量求值结果。"""

    day: date
    end_day: date | None = None
    has_time_part: bool = False
    has_nonzero_time: bool = False

    @property
    def hi_day(self) -> date:
        return self.end_day or self.day


def extract_sql_date_literals(sql: str) -> list[date]:
    """从 SQL 文本中提取标准 YYYY-MM-DD / YYYY/MM/DD 字面量（用于解析失败降级）。"""
    text = str(sql or "")
    if not text.strip():
        return []

    dates: list[date] = []
    seen: set[date] = set()
    for pattern in _SQL_DATE_LITERAL_PATTERNS:
        for match in pattern.finditer(text):
            try:
                parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                continue
            if parsed not in seen:
                seen.add(parsed)
                dates.append(parsed)
    return dates


# ── 日期区间集合运算 ──────────────────────────────────────────────────────────


def _max_lower_bound(a: date | None, b: date | None) -> date | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


def _min_upper_bound(a: date | None, b: date | None) -> date | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _normalize_intervals(intervals: Iterable[DateInterval]) -> DateIntervalSet:
    valid = [
        (lo, hi)
        for lo, hi in intervals
        if lo is None or hi is None or lo <= hi
    ]
    if not valid:
        return ()
    valid.sort(key=lambda item: (item[0] is not None, item[0] or date.min))
    merged: list[DateInterval] = [valid[0]]
    for lo, hi in valid[1:]:
        prev_lo, prev_hi = merged[-1]
        if prev_hi is None:
            continue
        if lo is None or lo <= prev_hi or (lo - prev_hi).days <= 1:
            merged[-1] = (prev_lo, None if hi is None else max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return tuple(merged)


def _intersect_interval_sets(a: DateIntervalSet, b: DateIntervalSet) -> DateIntervalSet:
    results: list[DateInterval] = []
    for a_lo, a_hi in a:
        for b_lo, b_hi in b:
            lo = _max_lower_bound(a_lo, b_lo)
            hi = _min_upper_bound(a_hi, b_hi)
            if lo is None or hi is None or lo <= hi:
                results.append((lo, hi))
    return _normalize_intervals(results)


def _union_interval_sets(a: DateIntervalSet, b: DateIntervalSet) -> DateIntervalSet:
    return _normalize_intervals((*a, *b))


def _shift_sql_day(day: date, days: int) -> date | None:
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return None


def _add_sql_months(day: date, months: int) -> date | None:
    total = day.year * 12 + (day.month - 1) + months
    year, month_idx = divmod(total, 12)
    month = month_idx + 1
    if not (1 <= year <= 9999):
        return None
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _shift_sql_date(day: date, amount: int, unit: str) -> date | None:
    if unit in {"DAY", "DAYS", "DD", "D"}:
        return _shift_sql_day(day, amount)
    if unit in {"WEEK", "WEEKS", "WK", "W"}:
        return _shift_sql_day(day, amount * 7)
    if unit in {"MONTH", "MONTHS", "MON", "MM"}:
        return _add_sql_months(day, amount)
    if unit in {"QUARTER", "QUARTERS", "Q"}:
        return _add_sql_months(day, amount * 3)
    if unit in {"YEAR", "YEARS", "YYYY", "YY"}:
        return _add_sql_months(day, amount * 12)
    return None


# ── 右侧常量日期表达式求值 ────────────────────────────────────────────────────


def _parse_sql_date_literal(raw: str) -> _SqlDateValue | None:
    """仅解析标准 YYYY-MM-DD[ HH:MM:SS] 或 YYYY-MM，绝不把纯 4 位编码当日期。"""
    text = str(raw or "").strip()
    match = re.match(
        r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T].*)?$",
        text,
    )
    if match:
        try:
            day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
        time_match = re.search(
            r"[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?",
            text,
        )
        has_time_part = bool(time_match)
        has_nonzero_time = bool(time_match) and any(
            int(part or 0) for part in time_match.groups()
        )
        return _SqlDateValue(
            day=day,
            has_time_part=has_time_part,
            has_nonzero_time=has_nonzero_time,
        )
    month_match = re.match(r"^(\d{4})[-/](\d{1,2})$", text)
    if month_match:
        year = int(month_match.group(1))
        month = int(month_match.group(2))
        if 1 <= month <= 12 and 1 <= year <= 9999:
            start = date(year, month, 1)
            end = date(year, month, calendar.monthrange(year, month)[1])
            return _SqlDateValue(day=start, end_day=end)
    return None


def _eval_sql_date_amount(node: sg_exp.Expression | None) -> int | None:
    if node is None:
        return None
    if isinstance(node, sg_exp.Paren):
        return _eval_sql_date_amount(node.this)
    if isinstance(node, sg_exp.Neg):
        inner = _eval_sql_date_amount(node.this)
        return -inner if inner is not None else None
    if isinstance(node, sg_exp.Literal):
        try:
            return int(str(node.this).strip())
        except (TypeError, ValueError):
            return None
    return None


def _eval_sql_date_unit(node: sg_exp.Expression | None) -> str | None:
    if node is None:
        return None
    text = str(getattr(node, "name", "") or node.sql()).strip("'\"").upper()
    return text or None


def _is_date_or_time_cast(node: sg_exp.Cast) -> tuple[bool, bool]:
    """返回 ``(is_date_or_time, is_pure_date)``。"""
    to = node.args.get("to")
    target = (
        str(to.sql()).upper()
        if to is not None and hasattr(to, "sql")
        else str(to or "").upper()
    )
    has_date = "DATE" in target
    has_time = "TIME" in target
    return (has_date or has_time), (has_date and not has_time)


def _eval_sql_date_expr(
    node: sg_exp.Expression | None,
    now_date: date,
) -> _SqlDateValue | None:
    """对高置信度常量日期表达式求值；含列引用或复杂/未知表达式时返回 None。"""
    if node is None:
        return None
    if isinstance(node, sg_exp.Paren):
        return _eval_sql_date_expr(node.this, now_date)
    if isinstance(node, sg_exp.Literal):
        return _parse_sql_date_literal(node.this) if node.is_string else None
    if isinstance(node, sg_exp.Cast):
        is_dt, is_pure_date = _is_date_or_time_cast(node)
        if not is_dt:
            return None
        value = _eval_sql_date_expr(node.this, now_date)
        if value is None:
            return None
        if is_pure_date:
            return _SqlDateValue(day=value.day, end_day=value.end_day)
        return _SqlDateValue(
            day=value.day,
            end_day=value.end_day,
            has_time_part=True,
            has_nonzero_time=value.has_nonzero_time,
        )
    if isinstance(node, sg_exp.CurrentDate):
        return _SqlDateValue(day=now_date)
    if isinstance(node, sg_exp.CurrentTimestamp):
        return _SqlDateValue(day=now_date, has_time_part=True, has_nonzero_time=True)
    if isinstance(node, (sg_exp.DateAdd, sg_exp.DateSub)):
        base = _eval_sql_date_expr(node.this, now_date)
        amount_node = node.expression
        unit_node = node.args.get("unit")
        if isinstance(amount_node, sg_exp.Interval):
            unit_node = amount_node.args.get("unit") or unit_node
            amount_node = amount_node.this
        amount = _eval_sql_date_amount(amount_node)
        unit = _eval_sql_date_unit(unit_node)
        if base is None or amount is None or unit is None:
            return None
        sign = 1 if isinstance(node, sg_exp.DateAdd) else -1
        shifted = _shift_sql_date(base.day, sign * amount, unit)
        if shifted is None:
            return None
        return _SqlDateValue(
            day=shifted,
            has_time_part=base.has_time_part,
            has_nonzero_time=base.has_nonzero_time,
        )
    if isinstance(node, (sg_exp.Add, sg_exp.Sub)) and isinstance(
        node.expression, sg_exp.Interval
    ):
        base = _eval_sql_date_expr(node.this, now_date)
        interval = node.expression
        amount = _eval_sql_date_amount(interval.this)
        unit = _eval_sql_date_unit(interval.args.get("unit"))
        if base is None or amount is None or unit is None:
            return None
        sign = 1 if isinstance(node, sg_exp.Add) else -1
        shifted = _shift_sql_date(base.day, sign * amount, unit)
        if shifted is None:
            return None
        return _SqlDateValue(
            day=shifted,
            has_time_part=base.has_time_part,
            has_nonzero_time=base.has_nonzero_time,
        )
    if isinstance(node, (sg_exp.DateTrunc, sg_exp.TimestampTrunc)):
        base = _eval_sql_date_expr(node.this, now_date)
        unit = _eval_sql_date_unit(node.args.get("unit"))
        if base is None or unit is None:
            return None
        if unit in {"MONTH", "MONTHS", "MON", "MM"}:
            return _SqlDateValue(
                day=base.day.replace(day=1), has_time_part=base.has_time_part
            )
        if unit in {"YEAR", "YEARS", "YYYY", "YY"}:
            return _SqlDateValue(
                day=base.day.replace(month=1, day=1), has_time_part=base.has_time_part
            )
        if unit in {"DAY", "DAYS", "DD", "D"}:
            return _SqlDateValue(day=base.day, has_time_part=base.has_time_part)
        return None
    if isinstance(node, (sg_exp.TsOrDsToDate, sg_exp.Date, sg_exp.DateStrToDate)):
        value = _eval_sql_date_expr(node.this, now_date)
        return _SqlDateValue(day=value.day, end_day=value.end_day) if value else None
    if isinstance(node, sg_exp.StrToDate):
        return _eval_sql_date_expr(node.this, now_date)
    if isinstance(
        node,
        (sg_exp.StrToTime, sg_exp.Timestamp, sg_exp.TimeStrToTime, sg_exp.TsOrDsToTimestamp),
    ):
        value = _eval_sql_date_expr(node.this, now_date)
        if value is None:
            return None
        return _SqlDateValue(
            day=value.day,
            end_day=value.end_day,
            has_time_part=True,
            has_nonzero_time=value.has_nonzero_time,
        )
    if isinstance(node, sg_exp.Anonymous):
        name = str(node.name or "").upper().replace("_", "")
        args = list(node.expressions or [])
        if name in {"NOW", "SYSDATE", "GETDATE"}:
            return _SqlDateValue(day=now_date, has_time_part=True, has_nonzero_time=True)
        if name in {"CURDATE", "CURRENTDATE", "TODAY"}:
            return _SqlDateValue(day=now_date)
        if name in {"TODATE", "DATE"} and args:
            value = _eval_sql_date_expr(args[0], now_date)
            return _SqlDateValue(day=value.day, end_day=value.end_day) if value else None
        if name in {"TODATETIME", "TODATETIME64", "TOTIMESTAMP", "TIMESTAMP"} and args:
            value = _eval_sql_date_expr(args[0], now_date)
            if value is None:
                return None
            return _SqlDateValue(
                day=value.day,
                end_day=value.end_day,
                has_time_part=True,
                has_nonzero_time=value.has_nonzero_time,
            )
        if name == "STRTODATE" and args:
            return _eval_sql_date_expr(args[0], now_date)
    return None


# ── 主体解析与原子约束提取（保守放行边界）──────────────────────────────────────


def _format_arg_has_time(fmt_node: sg_exp.Expression | None) -> bool:
    if isinstance(fmt_node, sg_exp.Literal) and fmt_node.is_string:
        fmt = str(fmt_node.this or "")
        return any(
            token in fmt
            for token in ("%H", "%h", "%I", "%k", "%l", "%i", "%s", "%S", "%T", "%r", "HH", "MI", "SS")
        )
    return False


def _extract_simple_column_subject(
    expr: sg_exp.Expression,
) -> tuple[sg_exp.Column, bool] | None:
    """只接受裸列或纯日期/时间类型转换包装的裸列，返回 ``(column, is_pure_date)``。

    主体侧凡是含位移（DATE_ADD/DATE_SUB）、截断（DATE_TRUNC/LAST_DAY）、
    格式化（DATE_FORMAT）、算术/聚合/子查询等表达式，一律返回 None（保守放行）。
    """
    node = expr
    is_pure_date = False
    while True:
        while isinstance(node, sg_exp.Paren) and node.this is not None:
            node = node.this
        if isinstance(node, sg_exp.Column):
            return node, is_pure_date
        if isinstance(node, (sg_exp.TsOrDsToDate, sg_exp.Date, sg_exp.DateStrToDate)):
            is_pure_date = True
            node = node.this
            continue
        if isinstance(node, sg_exp.StrToDate):
            if not _format_arg_has_time(node.args.get("format")):
                is_pure_date = True
            node = node.this
            continue
        if isinstance(node, _SIMPLE_DATE_WRAPPERS):
            node = node.this
            continue
        if isinstance(node, sg_exp.Cast) and node.this is not None:
            is_dt, pure = _is_date_or_time_cast(node)
            if not is_dt:
                return None
            if pure:
                is_pure_date = True
            node = node.this
            continue
        if isinstance(node, sg_exp.Anonymous):
            name = str(node.name or "").upper().replace("_", "")
            args = list(node.expressions or [])
            if name in {"DATE", "TODATE"} and args:
                is_pure_date = True
                node = args[0]
                continue
            if name == "STRTODATE" and args:
                if not _format_arg_has_time(args[1] if len(args) >= 2 else None):
                    is_pure_date = True
                node = args[0]
                continue
            if name in {"TODATETIME", "TODATETIME64", "TOTIMESTAMP", "TIMESTAMP"} and args:
                node = args[0]
                continue
        return None


def _date_interval_for_operator(
    op: str,
    value: _SqlDateValue,
    *,
    subject_is_pure_date: bool = False,
) -> DateIntervalSet | None:
    lo_day = value.day
    hi_day = value.hi_day
    if op == "eq":
        if subject_is_pure_date and value.has_nonzero_time:
            return ()
        return ((lo_day, hi_day),)
    if op == "gte":
        if subject_is_pure_date and value.has_nonzero_time:
            next_day = _shift_sql_day(lo_day, 1)
            return ((next_day, None),) if next_day is not None else ()
        return ((lo_day, None),)
    if op == "lte":
        return ((None, hi_day),)
    if op == "gt":
        if not subject_is_pure_date:
            # 裸列可能是 DATETIME/TIMESTAMP，> '2026-12-23' 或 > '2026-12-23 00:00:00' 仍包含当天非零时刻。
            return ((hi_day, None),)
        next_day = _shift_sql_day(hi_day, 1)
        return ((next_day, None),) if next_day is not None else ()
    if op == "lt":
        if value.has_nonzero_time:
            return ((None, lo_day),)
        prev_day = _shift_sql_day(lo_day, -1)
        return ((None, prev_day),) if prev_day is not None else ()
    return None


def _collect_ambiguous_columns(expr: sg_exp.Expression) -> set[str]:
    """找出同一谓词作用域内被多个不同表别名限定的同名列，跳过子查询子树防污染。"""
    col_tables: dict[str, set[str]] = {}
    stack: list[sg_exp.Expression] = [expr]
    while stack:
        cur = stack.pop()
        if isinstance(cur, (sg_exp.Subquery, sg_exp.Select, sg_exp.Exists)):
            continue
        if isinstance(cur, sg_exp.Column):
            name = str(cur.name or "").lower()
            table = str(cur.table or "").lower()
            if name and table:
                col_tables.setdefault(name, set()).add(table)
            continue
        for child in cur.iter_expressions():
            if isinstance(child, sg_exp.Expression):
                stack.append(child)
    return {name for name, tables in col_tables.items() if len(tables) > 1}


def _column_subject_key(col: sg_exp.Column, ambiguous: set[str]) -> str:
    name = str(col.name or "").strip().lower()
    table = str(col.table or "").strip().lower()
    if table and name in ambiguous:
        return f"{table}.{name}"
    return name


def _atom_date_constraint(
    node: sg_exp.Expression,
    now_date: date,
    ambiguous: set[str],
    unhandled_flag: list[bool],
) -> tuple[str, DateIntervalSet] | None:
    if isinstance(node, sg_exp.Between):
        low = _eval_sql_date_expr(node.args.get("low"), now_date)
        high = _eval_sql_date_expr(node.args.get("high"), now_date)
        if low is None or high is None:
            return None
        extracted = _extract_simple_column_subject(node.this)
        if extracted is None:
            unhandled_flag[0] = True
            return None
        col, is_pure = extracted
        if low.day > high.hi_day:
            intervals: DateIntervalSet = ()
        else:
            lower = _date_interval_for_operator("gte", low, subject_is_pure_date=is_pure)
            upper = _date_interval_for_operator("lte", high, subject_is_pure_date=is_pure)
            if lower is None or upper is None:
                return None
            intervals = _intersect_interval_sets(lower, upper)
        return _column_subject_key(col, ambiguous), intervals

    if isinstance(node, sg_exp.In):
        expressions = list(node.expressions or [])
        if not expressions:
            return None
        parsed = [_eval_sql_date_expr(expr, now_date) for expr in expressions]
        if any(val is None for val in parsed):
            return None
        extracted = _extract_simple_column_subject(node.this)
        if extracted is None:
            unhandled_flag[0] = True
            return None
        col, is_pure = extracted
        parts: list[DateInterval] = []
        for val in parsed:
            if val is None:
                continue
            eq = _date_interval_for_operator("eq", val, subject_is_pure_date=is_pure)
            if eq is None:
                return None
            parts.extend(eq)
        return _column_subject_key(col, ambiguous), _normalize_intervals(parts)

    if isinstance(node, (sg_exp.Like, sg_exp.ILike)):
        if node.args.get("negate"):
            return None
        pattern_node = node.expression
        if isinstance(pattern_node, sg_exp.Literal) and pattern_node.is_string:
            raw = str(pattern_node.this or "").strip()
            if raw.endswith("%") and "%" not in raw[:-1] and "_" not in raw:
                prefix = raw[:-1]
                if re.match(r"^\d{4}[-/]\d{2}[-/]?$", prefix) or re.match(
                    r"^\d{4}[-/]\d{2}[-/]\d{2}(?:[ T].*)?$", prefix
                ):
                    parsed_prefix = _parse_sql_date_literal(prefix.rstrip("-/"))
                    if parsed_prefix is not None:
                        extracted = _extract_simple_column_subject(node.this)
                        if extracted is None:
                            unhandled_flag[0] = True
                            return None
                        col, _ = extracted
                        return (
                            _column_subject_key(col, ambiguous),
                            ((parsed_prefix.day, parsed_prefix.hi_day),),
                        )
        return None

    op = _SQL_COMPARISON_OP.get(type(node))
    if op is None:
        return None
    left_val = _eval_sql_date_expr(node.this, now_date)
    right_val = _eval_sql_date_expr(node.expression, now_date)
    if (left_val is None) == (right_val is None):
        return None
    if right_val is not None:
        subject, value = node.this, right_val
    else:
        subject, value = node.expression, left_val
        op = _SQL_COMPARISON_REVERSED[op]
    if value is None:
        return None
    extracted = _extract_simple_column_subject(subject)
    if extracted is None:
        # 比较对象是明确日期常量，但主体是 DATE_FORMAT/DATE_TRUNC/DATE_ADD/子查询等非确定表达式：
        # 标记为未处理日期条件，触发保守放行，防止被同查询里的其它日期列误杀。
        unhandled_flag[0] = True
        return None
    col, is_pure = extracted
    intervals = _date_interval_for_operator(op, value, subject_is_pure_date=is_pure)
    if intervals is None:
        return None
    return _column_subject_key(col, ambiguous), intervals


# ── 布尔表达式与查询作用域求值 ────────────────────────────────────────────────


def _flatten_binary_chain(
    node: sg_exp.Expression,
    binary_type: type[sg_exp.Expression],
) -> list[sg_exp.Expression]:
    """迭代摊平长 AND/OR 链，避免深层左倾 AST 触发 RecursionError。"""
    items: list[sg_exp.Expression] = []
    stack: list[sg_exp.Expression] = [node]
    while stack:
        cur = stack.pop()
        while isinstance(cur, sg_exp.Paren) and cur.this is not None:
            cur = cur.this
        if isinstance(cur, binary_type):
            if cur.expression is not None:
                stack.append(cur.expression)
            if cur.this is not None:
                stack.append(cur.this)
        else:
            items.append(cur)
    return items


def _eval_static_scalar(node: sg_exp.Expression | None) -> int | float | str | bool | None:
    if node is None:
        return None
    if isinstance(node, sg_exp.Paren):
        return _eval_static_scalar(node.this)
    if isinstance(node, sg_exp.Boolean):
        return bool(node.this)
    if isinstance(node, sg_exp.Neg):
        inner = _eval_static_scalar(node.this)
        return -inner if isinstance(inner, (int, float)) and not isinstance(inner, bool) else None
    if isinstance(node, sg_exp.Literal):
        if node.is_string:
            return str(node.this)
        raw = str(node.this).strip()
        try:
            return float(raw) if "." in raw else int(raw)
        except ValueError:
            return None
    return None


def _eval_static_bool(node: sg_exp.Expression | None) -> bool | None:
    if node is None:
        return None
    while isinstance(node, sg_exp.Paren) and node.this is not None:
        node = node.this
    if isinstance(node, sg_exp.Boolean):
        return bool(node.this)
    if isinstance(node, sg_exp.And):
        vals = [_eval_static_bool(b) for b in _flatten_binary_chain(node, sg_exp.And)]
        if False in vals:
            return False
        return True if all(v is True for v in vals) else None
    if isinstance(node, sg_exp.Or):
        vals = [_eval_static_bool(b) for b in _flatten_binary_chain(node, sg_exp.Or)]
        if True in vals:
            return True
        return False if all(v is False for v in vals) else None
    if isinstance(node, (sg_exp.EQ, sg_exp.NEQ)):
        left = _eval_static_scalar(node.this)
        right = _eval_static_scalar(node.expression)
        if left is None or right is None or type(left) is not type(right):
            return None
        return (left == right) if isinstance(node, sg_exp.EQ) else (left != right)
    return None


def _is_null_only_branch(node: sg_exp.Expression | None) -> bool:
    if node is None:
        return False
    while isinstance(node, sg_exp.Paren) and node.this is not None:
        node = node.this
    if isinstance(node, sg_exp.Is) and isinstance(node.expression, sg_exp.Null):
        # PostgreSQL 的 IS NOT NULL 在 sqlglot 中表示为 negate=True，绝不能丢弃。
        return not bool(node.args.get("negate"))
    if isinstance(node, sg_exp.And):
        return any(_is_null_only_branch(b) for b in _flatten_binary_chain(node, sg_exp.And))
    return False


def _eval_constraint_expression(
    node: sg_exp.Expression | None,
    now_date: date,
    ambiguous: set[str],
    unhandled_flag: list[bool],
) -> dict[str, DateIntervalSet]:
    if node is None:
        return {}
    while isinstance(node, sg_exp.Paren) and node.this is not None:
        node = node.this
    if isinstance(node, sg_exp.Not):
        probe_flag = [False]
        if (
            _eval_constraint_expression(node.this, now_date, ambiguous, probe_flag)
            or probe_flag[0]
        ):
            # NOT 内含日期条件属于非确定模式，触发保守放行，防止被同查询中其它列的旧日期误杀；
            # 若 NOT 内不含日期条件（如 NOT (status = 'deleted')），则不影响正常日期校验。
            unhandled_flag[0] = True
        return {}
    if isinstance(node, sg_exp.And):
        merged: dict[str, DateIntervalSet] = {}
        for branch in _flatten_binary_chain(node, sg_exp.And):
            part = _eval_constraint_expression(branch, now_date, ambiguous, unhandled_flag)
            for key, intervals in part.items():
                merged[key] = (
                    _intersect_interval_sets(merged[key], intervals)
                    if key in merged
                    else intervals
                )
        return merged
    if isinstance(node, sg_exp.Or):
        merged: dict[str, DateIntervalSet] | None = None
        for branch in _flatten_binary_chain(node, sg_exp.Or):
            if _eval_static_bool(branch) is False:
                continue
            part = _eval_constraint_expression(branch, now_date, ambiguous, unhandled_flag)
            if not part and _is_null_only_branch(branch):
                continue
            if merged is None:
                merged = dict(part)
                continue
            all_keys = set(merged) | set(part)
            next_merged: dict[str, DateIntervalSet] = {}
            for key in all_keys:
                if key in merged and key in part:
                    next_merged[key] = _union_interval_sets(merged[key], part[key])
                else:
                    next_merged[key] = _ANY_DATE
            merged = next_merged
        return merged or {}
    atom = _atom_date_constraint(node, now_date, ambiguous, unhandled_flag)
    if atom is None:
        return {}
    key, intervals = atom
    return {key: intervals}


def _collect_active_selects(
    root: sg_exp.Expression,
) -> tuple[list[sg_exp.Select], list[sg_exp.Union]]:
    """收集主查询链路上实际生效的 SELECT（跳过未引用 CTE、EXISTS 与标量子查询）。"""
    active: list[sg_exp.Select] = []
    unions: list[sg_exp.Union] = []
    visited: set[int] = set()

    def _visit(query: sg_exp.Expression | None, visible_ctes: dict[str, sg_exp.Expression]) -> None:
        if query is None:
            return
        while isinstance(query, (sg_exp.Subquery, sg_exp.Paren)) and query.this is not None:
            query = query.this
        qid = id(query)
        if qid in visited:
            return
        visited.add(qid)

        local_ctes = dict(visible_ctes)
        with_clause = query.args.get("with_") if isinstance(query, sg_exp.Expression) else None
        if isinstance(with_clause, sg_exp.With):
            for cte in with_clause.expressions or ():
                if isinstance(cte, sg_exp.CTE):
                    alias = str(cte.alias or "").strip().lower()
                    if alias and cte.this is not None:
                        local_ctes[alias] = cte.this

        if isinstance(query, (sg_exp.Union, sg_exp.Intersect, sg_exp.Except)):
            if isinstance(query, sg_exp.Union):
                unions.append(query)
            _visit(query.this, local_ctes)
            _visit(query.expression, local_ctes)
            return

        if not isinstance(query, sg_exp.Select):
            return
        active.append(query)

        sources: list[sg_exp.Expression] = []
        from_clause = query.args.get("from_")
        if isinstance(from_clause, sg_exp.From) and from_clause.this is not None:
            sources.append(from_clause.this)
        for join in query.args.get("joins") or ():
            if isinstance(join, sg_exp.Join) and join.this is not None:
                sources.append(join.this)
        for lateral in query.args.get("laterals") or ():
            if isinstance(lateral, sg_exp.Lateral) and lateral.this is not None:
                sources.append(lateral.this)

        for src in sources:
            if isinstance(src, sg_exp.Subquery) and src.this is not None:
                _visit(src.this, local_ctes)
            elif isinstance(src, sg_exp.Table) and not str(src.db or "").strip():
                target = local_ctes.get(str(src.name or "").strip().lower())
                if target is not None:
                    _visit(target, local_ctes)

    _visit(root, {})
    return active, unions


def _union_leaf_selects(node: sg_exp.Expression | None) -> list[sg_exp.Select]:
    cur = node
    while isinstance(cur, (sg_exp.Subquery, sg_exp.Paren)) and cur.this is not None:
        cur = cur.this
    if isinstance(cur, sg_exp.Select):
        return [cur]
    if isinstance(cur, (sg_exp.Union, sg_exp.Intersect, sg_exp.Except)):
        return _union_leaf_selects(cur.this) + _union_leaf_selects(cur.expression)
    return []


def _select_where_is_statically_false(select_node: sg_exp.Select) -> bool:
    where = select_node.args.get("where")
    return bool(where is not None and _eval_static_bool(where.this) is False)


def _extract_sql_predicate_date_evidence(
    sql: str,
    *,
    now_date: date,
    dialect: str | None = None,
) -> tuple[DateIntervalSet, tuple[str, ...], bool] | None:
    """从主查询 WHERE/HAVING 提取高置信度日期区间；解析失败返回 None。

    返回 ``(intervals, evidence, has_date_constraints)``。
    若遇到非确定日期谓词或无约束 UNION 分支，直接返回 ``((), ..., False)`` 保守放行。
    """
    text = str(sql or "").strip()
    if not text:
        return (), (), False
    read = to_sqlglot_dialect(dialect) if dialect else None
    try:
        root = sqlglot.parse_one(text, read=read)
    except Exception:
        return None

    active_selects, unions = _collect_active_selects(root)
    if not active_selects:
        return (), (), False

    select_constraints: dict[int, dict[str, DateIntervalSet]] = {}
    evidence: list[str] = []
    unhandled_flag = [False]

    for select_node in active_selects:
        combined: dict[str, DateIntervalSet] = {}
        for clause in (select_node.args.get("where"), select_node.args.get("having")):
            if clause is None or clause.this is None:
                continue
            ambiguous = _collect_ambiguous_columns(clause.this)
            part = _eval_constraint_expression(
                clause.this, now_date, ambiguous, unhandled_flag
            )
            if not part:
                continue
            for key, values in part.items():
                combined[key] = (
                    _intersect_interval_sets(combined[key], values)
                    if key in combined
                    else values
                )
            snippet = clause.sql(dialect=read)
            if snippet:
                evidence.append(snippet)
        if combined:
            select_constraints[id(select_node)] = combined

    if unhandled_flag[0]:
        # SQL 中存在非确定日期表达式（如 DATE_FORMAT / DATE_TRUNC / DATE_ADD(col, ...) /
        # LAST_DAY / 子查询主体）：按保守放行原则视为无法确定，直接放行不拦截。
        return (), tuple(dict.fromkeys(evidence)), False

    if not select_constraints:
        return (), (), False

    # UNION 语义是分支并集：只要存在任意非静态恒假分支无日期约束，即视为无法确定 → 保守放行，
    # 避免误判外层过滤无关列或含聚合列的 UNION 查询。
    for union_node in unions:
        branches = [
            b
            for b in _union_leaf_selects(union_node)
            if not _select_where_is_statically_false(b)
        ]
        if any(not select_constraints.get(id(b)) for b in branches):
            return (), tuple(dict.fromkeys(evidence)), False

    intervals: list[DateInterval] = []
    for constraints in select_constraints.values():
        # 同一 SELECT 内部合取条件若某列日期区间为空（如 dt >= '2026-12-20' AND dt <= '2026-12-10'），
        # 该 SELECT 恒返回 0 行，不贡献有效日期区间。
        if any(not values for values in constraints.values()):
            continue
        intervals.extend(iv for values in constraints.values() for iv in values)

    return _normalize_intervals(intervals), tuple(dict.fromkeys(evidence)), True


# ── 门禁入口与文案格式化 ──────────────────────────────────────────────────────


def _format_date_interval(interval: DateInterval) -> str:
    lo, hi = interval
    if lo is None and hi is None:
        return "任意日期"
    if lo is None:
        return f"≤ {hi.isoformat()}"
    if hi is None:
        return f"≥ {lo.isoformat()}"
    if lo == hi:
        return lo.isoformat()
    return f"{lo.isoformat()} 至 {hi.isoformat()}"


def _build_time_range_mismatch_reason(
    expectations: tuple[RelativeTimeExpectation, ...],
    actual_intervals: DateIntervalSet,
    evidence: tuple[str, ...],
) -> str:
    expected_text = "；".join(
        f"「{exp.label}」{exp.start.isoformat()} 至 {exp.end.isoformat()}"
        for exp in expectations
    )
    actual_text = (
        "、".join(_format_date_interval(iv) for iv in actual_intervals)
        if actual_intervals
        else "空区间（日期条件互相矛盾）"
    )
    reason = (
        f"用户问题含相对时间 {expected_text}；按当前时间锚点，SQL 中日期过滤条件"
        f"本应落在上述区间之一，但由 SQL 日期条件推导出的区间为 {actual_text}，与之无交集。"
    )
    if evidence:
        reason += "\nSQL 时间条件：" + "；".join(
            snippet.replace("\n", " ")[:240] for snippet in evidence[:3]
        )
    return reason


def _any_expected_intersects(
    expectations: tuple[RelativeTimeExpectation, ...],
    actual_intervals: DateIntervalSet,
) -> bool:
    return any(
        bool(_intersect_interval_sets(actual_intervals, ((exp.start, exp.end),)))
        for exp in expectations
    )


def evaluate_time_range_gate(
    user_question: str,
    sql: str,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
    dialect: str | None = None,
) -> TimeRangeGateResult:
    """按用户相对时间校验 SQL 日期过滤条件，返回结构化结果。

    ``blocked=False`` 表示通过或保守放行；只有解析到期望区间与高置信度 SQL 日期条件且
    完全无交集时才拦截。sqlglot 解析失败时降级到全文标准日期字面量 min/max 校验。
    """
    tz_name = _coalesce_timezone(timezone)
    expectations = tuple(
        resolve_relative_time_expectations(
            user_question,
            timezone=tz_name,
            now=now,
        )
    )
    if not expectations:
        return TimeRangeGateResult()

    now_date = _resolve_now(tz_name, now).date()
    try:
        parsed = _extract_sql_predicate_date_evidence(
            sql, now_date=now_date, dialect=dialect
        )
    except RecursionError:
        parsed = None

    if parsed is None:
        sql_dates = extract_sql_date_literals(sql)
        if not sql_dates:
            return TimeRangeGateResult(expectations=expectations, used_fallback=True)
        actual_intervals = _normalize_intervals([(min(sql_dates), max(sql_dates))])
        if _any_expected_intersects(expectations, actual_intervals):
            return TimeRangeGateResult(
                expectations=expectations,
                actual_intervals=actual_intervals,
                used_fallback=True,
            )
        return TimeRangeGateResult(
            blocked=True,
            reason=_build_time_range_mismatch_reason(expectations, actual_intervals, ()),
            expectations=expectations,
            actual_intervals=actual_intervals,
            used_fallback=True,
        )

    actual_intervals, evidence, has_date_constraints = parsed
    if not has_date_constraints:
        return TimeRangeGateResult(expectations=expectations)
    if actual_intervals and _any_expected_intersects(expectations, actual_intervals):
        return TimeRangeGateResult(
            expectations=expectations,
            actual_intervals=actual_intervals,
            evidence=evidence,
        )
    return TimeRangeGateResult(
        blocked=True,
        reason=_build_time_range_mismatch_reason(expectations, actual_intervals, evidence),
        expectations=expectations,
        actual_intervals=actual_intervals,
        evidence=evidence,
    )


def detect_time_range_mismatch(
    user_question: str,
    sql: str,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
    dialect: str | None = None,
) -> str:
    """检测 SQL 时间过滤是否与用户相对时间 + 当前时间锚点不一致。

    返回非空字符串表示应拦截并进入 repair；空字符串表示通过或保守放行。
    """
    return evaluate_time_range_gate(
        user_question,
        sql,
        timezone=timezone,
        now=now,
        dialect=dialect,
    ).reason


def build_time_range_gate_message(reason: str) -> str:
    """构造统一的相对时间范围拦截消息（单源/联邦共用）。"""
    text = str(reason or "").strip()
    return (
        f"{TIME_RANGE_GATE_PREFIX} SQL 时间范围与用户相对时间不一致，已阻止执行：{text}\n"
        "请严格按【当前时间锚点】重写 WHERE 中的日期起止条件后再执行查询。"
    )
