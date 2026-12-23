"""ChatBI SQL 相对时间范围门禁单测（保守放行版）。

覆盖两类核心契约：
1. 高置信度明确日期条件（标准 YYYY-MM-DD / YYYY-MM 字面量、常用常量日期函数、
   BETWEEN/IN/定长 LIKE、矛盾区间、时间戳/纯 DATE 边界、JOIN 同名列、未引用 CTE/EXISTS）
   精确拦截错误时间并放行正确时间；
2. 非确定模式（4 位数字业务编码、主体侧 DATE_FORMAT / DATE_TRUNC / LAST_DAY /
   DATE_ADD 位移函数、子查询主体、未知自定义函数、多层 CTE 投影变换/跨层拆分、
   含无约束分支的 UNION）一律按保守放行原则放行，绝不误杀。
"""

from datetime import date, datetime
from pathlib import Path

import pytest
import pytz

from app.services.ai.time_anchor import (
    has_explicit_absolute_time,
    resolve_relative_time_expectation,
    resolve_relative_time_expectations,
)
from app.services.ai.time_range_gate import (
    TIME_RANGE_GATE_PREFIX,
    build_time_range_gate_message,
    detect_time_range_mismatch,
    evaluate_time_range_gate,
    extract_sql_date_literals,
)

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TZ = pytz.timezone("Asia/Shanghai")
TZ_NAME = "Asia/Shanghai"
NOW = TZ.localize(datetime(2026, 6, 21, 10, 0, 0))
DEC_NOW = TZ.localize(datetime(2026, 12, 22, 10, 0, 0))


# ── 模块拆分边界与向后兼容契约 ────────────────────────────────────────────────


def test_time_anchor_is_decoupled_from_sqlglot_and_keeps_compat_exports():
    anchor_source = (ROOT / "app/services/ai/time_anchor.py").read_text(encoding="utf-8")
    assert "import sqlglot" not in anchor_source

    from app.services.ai import time_anchor

    assert time_anchor.TIME_RANGE_GATE_PREFIX == TIME_RANGE_GATE_PREFIX
    assert time_anchor.evaluate_time_range_gate is evaluate_time_range_gate
    assert time_anchor.detect_time_range_mismatch is detect_time_range_mismatch
    assert time_anchor.build_time_range_gate_message is build_time_range_gate_message


# ── 相对时间解析与门禁文案 ────────────────────────────────────────────────────


def test_resolve_last_month_expectation():
    exp = resolve_relative_time_expectation("帮我查上个月拜访记录", timezone=TZ_NAME, now=NOW)
    assert exp is not None
    assert exp.label == "上月"
    assert exp.start.isoformat() == "2026-05-01"
    assert exp.end.isoformat() == "2026-05-31"


def test_multiple_relative_expectations_cover_each_mentioned_month():
    exps = resolve_relative_time_expectations("对比上个月和本月的销售额", timezone=TZ_NAME, now=DEC_NOW)
    assert [(e.label, e.start, e.end) for e in exps] == [
        ("上月", date(2026, 11, 1), date(2026, 11, 30)),
        ("本月", date(2026, 12, 1), date(2026, 12, 22)),
    ]
    assert detect_time_range_mismatch(
        "对比上个月和本月的销售额",
        "SELECT * FROM t WHERE dt >= '2026-11-01' AND dt < '2026-12-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""


def test_longest_relative_phrase_wins_for_day_after_after_tomorrow():
    exp = resolve_relative_time_expectation("查大后天排班", timezone=TZ_NAME, now=DEC_NOW)
    assert exp is not None
    assert exp.label == "大后天"
    assert exp.start == date(2026, 12, 25)


def test_has_explicit_absolute_time_and_skip_gate():
    assert has_explicit_absolute_time("查2025年5月数据")
    assert not has_explicit_absolute_time("查上个月数据")
    sql = (
        "SELECT * FROM t WHERE visit_date >= TO_DATE('2025-05-01', 'YYYY-MM-DD') "
        "AND visit_date < TO_DATE('2025-06-01', 'YYYY-MM-DD')"
    )
    assert detect_time_range_mismatch("查询2025年5月拜访记录", sql, timezone=TZ_NAME, now=NOW) == ""


def test_build_time_range_gate_message():
    msg = build_time_range_gate_message("上月应为 2026-05-01 至 2026-05-31")
    assert msg.startswith(TIME_RANGE_GATE_PREFIX)
    assert "2026-05-01" in msg


def test_extract_sql_date_literals_multiple_formats():
    sql = (
        "WHERE a >= TO_DATE('2026-05-01', 'YYYY-MM-DD') "
        "AND b < DATE '2026-06-01' AND c = '2026/05/15'"
    )
    date_set = {d.isoformat() for d in extract_sql_date_literals(sql)}
    assert {"2026-05-01", "2026-06-01", "2026-05-15"} <= date_set


# ── 高置信度明确日期条件校验 ──────────────────────────────────────────────────


def test_detect_mismatch_and_pass_for_standard_ranges():
    wrong_sql = (
        "SELECT * FROM t WHERE visit_date >= TO_DATE('2025-05-01', 'YYYY-MM-DD') "
        "AND visit_date < TO_DATE('2025-06-01', 'YYYY-MM-DD')"
    )
    reason = detect_time_range_mismatch("查询上个月拜访记录", wrong_sql, timezone=TZ_NAME, now=NOW)
    assert reason
    assert "上月" in reason and "2026-05-01" in reason and "2025" in reason

    ok_sql = (
        "SELECT * FROM t WHERE visit_date >= DATE '2026-05-01' "
        "AND visit_date < DATE '2026-06-01'"
    )
    assert detect_time_range_mismatch("查询上个月拜访记录", ok_sql, timezone=TZ_NAME, now=NOW) == ""

    last_year_sql = "SELECT * FROM t WHERE dt >= '2025-01-01' AND dt <= '2025-12-31'"
    assert detect_time_range_mismatch("统计去年销售额", last_year_sql, timezone=TZ_NAME, now=NOW) == ""


def test_half_open_upper_bound_and_or_union_of_wrong_ranges():
    res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt >= '2026-10-01' AND dt < '2026-12-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert res.blocked is True
    assert res.actual_intervals == ((date(2026, 10, 1), date(2026, 11, 30)),)

    assert detect_time_range_mismatch(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt < '2026-12-01' OR dt > '2026-12-23'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert detect_time_range_mismatch(
        "统计本月销售额",
        "SELECT * FROM t WHERE DATE(dt) < '2026-12-01' OR DATE(dt) > '2026-12-22'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )


def test_timestamp_and_pure_date_subject_boundaries():
    # 裸列 > 当天零点仍覆盖当天非零时刻，不误拦
    assert detect_time_range_mismatch(
        "统计今天销售额",
        "SELECT * FROM t WHERE dt > '2026-12-22 00:00:00'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""
    assert detect_time_range_mismatch(
        "统计今天销售额",
        "SELECT * FROM t WHERE dt > '2026-12-22'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""
    # 裸列 < 当天非零时刻仍包含当天前半天，不误拦
    assert detect_time_range_mismatch(
        "统计今天销售额",
        "SELECT * FROM t WHERE dt < '2026-12-22 18:00:00'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""
    # 纯 DATE 主体：> 当天、= 非零时刻、>= 非零时刻均不含当天，精准拦截
    for sql in (
        "SELECT * FROM t WHERE DATE(dt) > '2026-12-22'",
        "SELECT * FROM t WHERE CAST(dt AS DATE) > '2026-12-22 00:00:00'",
        "SELECT * FROM t WHERE DATE(dt) = '2026-12-22 12:00:00'",
        "SELECT * FROM t WHERE DATE(dt) >= '2026-12-22 12:00:00'",
        "SELECT * FROM t WHERE DATE(dt) IN ('2026-12-22 12:00:00')",
        "SELECT * FROM t WHERE DATE(dt) BETWEEN '2026-12-22 12:00:00' AND '2026-12-22 23:00:00'",
    ):
        res = evaluate_time_range_gate("今天的销售额", sql, timezone=TZ_NAME, now=DEC_NOW, dialect="mysql")
        assert res.blocked is True, sql


def test_between_in_like_and_contradictory_ranges():
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt BETWEEN '2025-12-01' AND '2025-12-31'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is True

    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt IN ('2025-12-01', '2025-12-15')",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is True

    # 定长补零前缀 LIKE
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt LIKE '2025-12%'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is True
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt LIKE '2026-12%'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is False
    # NOT LIKE 与未补零前缀不误判
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt NOT LIKE '2025-12%'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is False
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt LIKE '2026-1%'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is False

    # 矛盾/颠倒空区间必须拦截
    for sql in (
        "SELECT * FROM t WHERE dt >= '2026-12-20' AND dt <= '2026-12-10'",
        "SELECT * FROM t WHERE dt BETWEEN '2026-12-20' AND '2026-12-10'",
    ):
        res = evaluate_time_range_gate("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)
        assert res.blocked is True, sql
        assert res.actual_intervals == (), sql


def test_common_constant_date_functions_and_dialects():
    # CURRENT_DATE / NOW / DATE_SUB / T-SQL DATEADD 负偏移
    assert detect_time_range_mismatch(
        "查近7天订单",
        "SELECT * FROM orders WHERE dt >= DATE_SUB(CURRENT_DATE, INTERVAL 6 DAY)",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    ) == ""
    assert detect_time_range_mismatch(
        "查近7天订单",
        "SELECT * FROM orders WHERE dt >= DATEADD(day, -6, CURRENT_DATE)",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="tsql",
    ) == ""
    assert evaluate_time_range_gate(
        "查本月订单",
        "SELECT * FROM orders WHERE dt < DATE_TRUNC('month', CURRENT_DATE)",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="postgres",
    ).blocked is True

    # Oracle DATE / ClickHouse toDateTime / Postgres to_timestamp
    for dialect, sql in (
        ("oracle", "SELECT * FROM visits WHERE d >= DATE '2025-05-01' AND d < DATE '2025-06-01'"),
        (
            "clickhouse",
            "SELECT * FROM visits WHERE d >= toDateTime('2025-05-01 00:00:00') AND d < toDateTime('2025-06-01 00:00:00')",
        ),
        (
            "postgres",
            "SELECT * FROM visits WHERE d >= to_timestamp('2025-05-01', 'YYYY-MM-DD') AND d < to_timestamp('2025-06-01', 'YYYY-MM-DD')",
        ),
    ):
        res = evaluate_time_range_gate("查询上个月拜访记录", sql, timezone=TZ_NAME, now=NOW, dialect=dialect)
        assert res.blocked is True, dialect
        assert res.actual_intervals == ((date(2025, 5, 1), date(2025, 5, 31)),)


def test_scope_isolation_join_exists_unused_cte_and_boolean_edges():
    # 忽略注释与 SELECT 投影中的日期
    assert detect_time_range_mismatch(
        "统计本月销售额",
        "-- '2025-01-01'\nWITH months AS (SELECT DATE '2025-01-01' AS m) SELECT m FROM months",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""

    # JOIN 同名列按表名隔离，不互相求交成空集
    assert detect_time_range_mismatch(
        "统计本月销售额",
        "SELECT * FROM a JOIN b ON a.id = b.id "
        "WHERE a.dt >= '2026-12-01' AND b.dt < '2025-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""

    # 未引用 CTE 与 EXISTS 子查询不得掩盖外层错年
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "WITH unused AS (SELECT * FROM x WHERE dt = '2026-12-22') "
        "SELECT * FROM orders WHERE dt = '2025-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is True
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM orders WHERE dt = '2025-01-01' "
        "AND EXISTS (SELECT 1 FROM logs WHERE dt = '2026-12-22')",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is True

    # OR 1=0 / OR dt IS NULL 不扩成无界；但 PG 的 OR dt IS NOT NULL 必须放行
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt = '2025-01-01' OR 1 = 0 OR dt IS NULL",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ).blocked is True
    assert evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt = '2025-01-01' OR dt IS NOT NULL",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="postgres",
    ).blocked is False

    # 超长 OR 链不能触发 RecursionError
    long_or = " OR ".join(f"dt = '2025-01-{(i % 28) + 1:02d}'" for i in range(1500))
    res = evaluate_time_range_gate(
        "统计本月销售额",
        f"SELECT * FROM t WHERE {long_or}",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert res.blocked is True


def test_parse_failure_falls_back_to_legacy_literal_check():
    res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT FROM ??? WHERE dt = '2025-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert res.used_fallback is True
    assert res.blocked is True


# ── 保守放行边界（非确定模式一律不误杀）──────────────────────────────────────


def test_four_digit_string_codes_are_never_treated_as_years():
    """纯 4 位数字编码（门店号/部门码等）不得被当成年份，防误杀与漏放。"""
    for q, sql in (
        ("查询今天门店1001的库存", "SELECT * FROM store_daily_inventory WHERE store_code = '1001'"),
        ("查询今年部门2024的报销总额", "SELECT SUM(amt) FROM expense WHERE dept_code = '2024'"),
    ):
        res = evaluate_time_range_gate(q, sql, timezone=TZ_NAME, now=DEC_NOW, dialect="mysql")
        assert res.blocked is False, sql
        assert res.actual_intervals == ()

    wrong_year = evaluate_time_range_gate(
        "查询今年销售额",
        "SELECT * FROM t WHERE dept_code = '2026' AND dt BETWEEN '2025-01-01' AND '2025-12-31'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert wrong_year.blocked is True
    assert wrong_year.actual_intervals == ((date(2025, 1, 1), date(2025, 12, 31)),)


@pytest.mark.parametrize(
    "dialect,sql",
    [
        # 主体侧 DATE_FORMAT（同精度/跨精度/不规则格式/动态右侧）
        ("mysql", "SELECT * FROM t WHERE DATE_FORMAT(dt, '%Y-%m') < '2026-12-15'"),
        ("mysql", "SELECT * FROM t WHERE DATE_FORMAT(dt, '%Y-%m') = '2026-12' AND store_open_dt < '2024-01-01'"),
        ("mysql", "SELECT * FROM t WHERE DATE_FORMAT(dt, '%d/%m/%Y') > '2025-06-22'"),
        (None, "SELECT * FROM t WHERE DATE_FORMAT(dt, '%Y-%m') < '2026-12-15'"),
        # 主体侧位移 / 周期截断 / LAST_DAY
        ("mysql", "SELECT * FROM t WHERE DATE_ADD(dt, INTERVAL 1 DAY) = '2026-12-23'"),
        ("mysql", "SELECT * FROM t WHERE DATE_ADD(dt, INTERVAL 1 MONTH) = '2027-01-22'"),
        ("postgres", "SELECT * FROM t WHERE DATE_TRUNC('month', dt) = '2026-12-01'"),
        ("bigquery", "SELECT * FROM t WHERE DATE_TRUNC(dt, WEEK(MONDAY)) <= DATE '2026-12-21'"),
        ("mysql", "SELECT * FROM t WHERE LAST_DAY(dt) = '2026-12-31'"),
        # 子查询主体与未知自定义日期函数
        ("mysql", "SELECT * FROM t WHERE (SELECT MAX(d) FROM x) BETWEEN '2025-01-01' AND '2025-12-31'"),
        ("postgres", "SELECT * FROM t WHERE d >= custom_parse_dt('2025-05-01') AND d < custom_parse_dt('2025-06-01')"),
        # NOT 包裹日期条件与其它业务旧日期共存时保守放行
        ("mysql", "SELECT * FROM t WHERE store_open_date < '2024-01-01' AND NOT (order_date < '2026-12-01')"),
    ],
)
def test_nondeterministic_subject_expressions_fail_open_conservatively(dialect, sql):
    """非确定日期表达式一律保守放行，不因追求全覆盖而误杀业务 SQL。"""
    res = evaluate_time_range_gate(
        "查询今天的销售额",
        sql,
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect=dialect,
    )
    assert res.blocked is False, sql


def test_not_around_non_date_predicate_does_not_disable_date_gate():
    res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt = '2025-01-01' AND NOT (status = 'deleted')",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert res.blocked is True


def test_multilayer_cte_shift_and_union_with_unconstrained_branch_fail_open():
    # 多层 CTE 同比/位移与别名列不误杀
    cte_shift = evaluate_time_range_gate(
        "统计本月销售额",
        "WITH prev AS (SELECT DATE_ADD(dt, INTERVAL 1 YEAR) AS dt FROM orders WHERE dt = '2025-12-22') "
        "SELECT * FROM prev WHERE dt = '2026-12-22'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert cte_shift.blocked is False

    # UNION 含任意无约束分支（含聚合列、外层过滤其它列）一律保守放行
    union_with_agg = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM ("
        "SELECT dt, COUNT(*) FROM a WHERE dt = '2025-01-01' GROUP BY dt "
        "UNION ALL "
        "SELECT dt, COUNT(*) FROM b GROUP BY dt"
        ") u WHERE created_at >= '2025-01-01' AND created_at <= '2025-01-31'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert union_with_agg.blocked is False

    # UNION 所有活跃分支均明确错年（且死分支 1=0 被忽略）时仍精准拦截
    union_all_wrong = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT dt FROM a WHERE dt = '2025-01-01' "
        "UNION ALL "
        "SELECT dt FROM b WHERE 1 = 0",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert union_all_wrong.blocked is True
