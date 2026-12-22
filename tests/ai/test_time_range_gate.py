from datetime import date, datetime

import pytest
import pytz

from app.services.ai.time_anchor import (
    detect_time_range_mismatch,
    evaluate_time_range_gate,
    extract_sql_date_literals,
    has_explicit_absolute_time,
    resolve_relative_time_expectation,
    resolve_relative_time_expectations,
)

pytestmark = pytest.mark.no_infrastructure

TZ = pytz.timezone("Asia/Shanghai")
TZ_NAME = "Asia/Shanghai"
NOW = TZ.localize(datetime(2026, 6, 21, 10, 0, 0))
DEC_NOW = TZ.localize(datetime(2026, 12, 22, 10, 0, 0))


def test_resolve_last_month_expectation():
    exp = resolve_relative_time_expectation("帮我查上个月拜访记录", timezone=TZ_NAME, now=NOW)
    assert exp is not None
    assert exp.label == "上月"
    assert exp.start.isoformat() == "2026-05-01"
    assert exp.end.isoformat() == "2026-05-31"


def test_detect_mismatch_last_month_wrong_year():
    sql = (
        "SELECT * FROM t WHERE visit_date >= TO_DATE('2025-05-01', 'YYYY-MM-DD') "
        "AND visit_date < TO_DATE('2025-06-01', 'YYYY-MM-DD')"
    )
    reason = detect_time_range_mismatch("查询上个月拜访记录", sql, timezone=TZ_NAME, now=NOW)
    assert reason
    assert "上月" in reason
    assert "2026-05-01" in reason
    assert "2025" in reason


def test_detect_pass_correct_last_month():
    sql = (
        "SELECT * FROM t WHERE visit_date >= DATE '2026-05-01' "
        "AND visit_date < DATE '2026-06-01'"
    )
    assert detect_time_range_mismatch("查询上个月拜访记录", sql, timezone=TZ_NAME, now=NOW) == ""


def test_skip_when_user_gives_explicit_absolute_time():
    sql = (
        "SELECT * FROM t WHERE visit_date >= TO_DATE('2025-05-01', 'YYYY-MM-DD') "
        "AND visit_date < TO_DATE('2025-06-01', 'YYYY-MM-DD')"
    )
    assert detect_time_range_mismatch("查询2025年5月拜访记录", sql, timezone=TZ_NAME, now=NOW) == ""


def test_last_year_allows_previous_calendar_year():
    sql = (
        "SELECT * FROM t WHERE dt >= '2025-01-01' AND dt <= '2025-12-31'"
    )
    assert detect_time_range_mismatch("统计去年销售额", sql, timezone=TZ_NAME, now=NOW) == ""


def test_extract_sql_date_literals_multiple_formats():
    sql = (
        "WHERE a >= TO_DATE('2026-05-01', 'YYYY-MM-DD') "
        "AND b < DATE '2026-06-01' AND c = '2026/05/15'"
    )
    dates = extract_sql_date_literals(sql)
    date_set = {d.isoformat() for d in dates}
    assert "2026-05-01" in date_set
    assert "2026-06-01" in date_set
    assert "2026-05-15" in date_set


def test_has_explicit_absolute_time():
    assert has_explicit_absolute_time("查2025年5月数据")
    assert not has_explicit_absolute_time("查上个月数据")


def test_build_time_range_gate_message():
    from app.services.ai.time_anchor import TIME_RANGE_GATE_PREFIX, build_time_range_gate_message

    msg = build_time_range_gate_message("上月应为 2026-05-01 至 2026-05-31")
    assert msg.startswith(TIME_RANGE_GATE_PREFIX)
    assert "2026-05-01" in msg


def test_ignores_projection_comment_and_cte_dates():
    sql = (
        "-- '2026-01-01' 仅作口径注释\n"
        "WITH months AS (SELECT DATE '2026-01-01' AS month_start) "
        "SELECT month_start, * FROM months CROSS JOIN t WHERE t.status = 'ok'"
    )
    assert detect_time_range_mismatch("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW) == ""


def test_half_open_upper_bound_excludes_current_month():
    sql = "SELECT * FROM t WHERE dt >= '2026-10-01' AND dt < '2026-12-01'"
    result = evaluate_time_range_gate("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)
    assert result.blocked is True
    assert result.actual_intervals == ((datetime(2026, 10, 1).date(), datetime(2026, 11, 30).date()),)


def test_or_union_of_non_overlapping_ranges_does_not_cover_current_month():
    # 右界从 12-23 起与本月（12-01..12-22）无交集；同时验证 DATE(dt) > '2026-12-22' 严格次日语义
    sql = "SELECT * FROM t WHERE dt < '2026-12-01' OR dt > '2026-12-23'"
    assert detect_time_range_mismatch("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)
    date_wrapped_sql = "SELECT * FROM t WHERE DATE(dt) < '2026-12-01' OR DATE(dt) > '2026-12-22'"
    assert detect_time_range_mismatch("统计本月销售额", date_wrapped_sql, timezone=TZ_NAME, now=DEC_NOW)


def test_recognizes_timestamp_date_literals():
    sql = (
        "SELECT * FROM t WHERE dt >= '2026-01-01 00:00:00' "
        "AND dt < '2026-02-01 00:00:00'"
    )
    assert detect_time_range_mismatch("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)


def test_timestamp_boundary_keeps_partial_day_possible():
    assert detect_time_range_mismatch(
        "今天的销售额",
        "SELECT * FROM t WHERE dt > '2026-12-22 08:00:00'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""
    assert detect_time_range_mismatch(
        "今天的销售额",
        "SELECT * FROM t WHERE dt < '2026-12-22 12:00:00'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""
    result = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE dt >= '2026-12-22 00:00:00' "
        "AND dt < '2026-12-22 23:59:59'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert result.blocked is False
    assert result.actual_intervals == ((date(2026, 12, 22), date(2026, 12, 22)),)


def test_tsql_dateadd_negative_offset_is_preserved():
    sql = "SELECT * FROM t WHERE dt >= DATEADD(day, -30, GETDATE())"
    result = evaluate_time_range_gate(
        "近30天销售额",
        sql,
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="tsql",
    )
    assert result.blocked is False
    assert result.actual_intervals == ((date(2026, 11, 22), None),)


def test_subject_key_normalizes_aliases_and_date_wrappers():
    assert detect_time_range_mismatch(
        "统计上月销售额",
        "SELECT * FROM t WHERE DATE(created_at) >= '2026-12-01' "
        "AND created_at < '2027-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert detect_time_range_mismatch(
        "统计上月销售额",
        "SELECT * FROM t WHERE t.dt >= '2026-12-01' AND dt < '2027-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )


def test_common_date_functions_use_anchor():
    assert detect_time_range_mismatch(
        "统计上月销售额",
        "SELECT * FROM t WHERE dt >= DATE_TRUNC('month', CURRENT_DATE)",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="duckdb",
    )
    assert detect_time_range_mismatch(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt >= toDate('2026-01-01') "
        "AND dt < toDate('2026-02-01')",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="clickhouse",
    )
    assert detect_time_range_mismatch(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt >= CURRENT_DATE - INTERVAL '330' DAY "
        "AND dt < CURRENT_DATE - INTERVAL '300' DAY",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="postgres",
    )


def test_between_and_in_date_predicates_are_used():
    assert detect_time_range_mismatch(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt BETWEEN '2026-01-01' AND '2026-02-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert detect_time_range_mismatch(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt IN ('2026-12-01', '2026-12-02')",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""


def test_evaluates_date_sub_with_anchor():
    sql = (
        "SELECT * FROM t WHERE dt >= DATE_SUB(CURRENT_DATE, INTERVAL 330 DAY) "
        "AND dt < DATE_SUB(CURRENT_DATE, INTERVAL 300 DAY)"
    )
    result = evaluate_time_range_gate("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)
    assert result.blocked is True
    assert "2026-01-26" in result.reason


def test_multiple_relative_expectations_cover_each_mentioned_month():
    exps = resolve_relative_time_expectations("对比本月和上月销售额", timezone=TZ_NAME, now=DEC_NOW)
    assert [(exp.label, exp.start.isoformat()) for exp in exps] == [
        ("本月", "2026-12-01"),
        ("上月", "2026-11-01"),
    ]
    assert "2026-12-01" in resolve_relative_time_expectation(
        "对比本月和上月销售额", timezone=TZ_NAME, now=DEC_NOW
    ).start.isoformat()
    assert detect_time_range_mismatch(
        "对比本月和上月销售额",
        "SELECT * FROM t WHERE dt >= '2026-12-01' AND dt <= '2026-12-22'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""
    assert detect_time_range_mismatch(
        "对比本月和上月销售额",
        "SELECT * FROM t WHERE dt >= '2026-11-01' AND dt <= '2026-11-30'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    ) == ""


def test_longest_relative_phrase_wins_for_day_after_after_tomorrow():
    exp = resolve_relative_time_expectation("大后天销售额", timezone=TZ_NAME, now=NOW)
    assert exp is not None
    assert exp.label == "大后天"
    assert exp.start.isoformat() == "2026-06-24"
    assert exp.end.isoformat() == "2026-06-24"


def test_parse_failure_falls_back_to_legacy_literal_check():
    sql = "SELECT * FROM t WHERE dt >= '2026-01-01' AND"
    result = evaluate_time_range_gate("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)
    assert result.blocked is True
    assert result.used_fallback is True


def test_gate_result_reports_expected_actual_and_evidence():
    sql = "SELECT * FROM t WHERE dt >= '2026-01-01' AND dt < '2026-02-01'"
    result = evaluate_time_range_gate("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)
    assert result.blocked is True
    assert result.used_fallback is False
    assert result.actual_intervals == ((datetime(2026, 1, 1).date(), datetime(2026, 1, 31).date()),)
    assert "2026-12-01" in result.reason
    assert "2026-12-22" in result.reason
    assert "2026-01-01" in result.reason
    assert "2026-01-31" in result.reason
    assert any("2026-01-01" in snippet for snippet in result.evidence)


def test_gt_midnight_timestamp_still_covers_same_day():
    """`> YYYY-MM-DD 00:00:00` 覆盖当天 00:00:01~23:59:59，不能误收缩到次日。"""
    result = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE dt > '2026-12-22 00:00:00'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert result.blocked is False
    assert result.actual_intervals == ((date(2026, 12, 22), None),)

    bounded = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE dt > '2026-12-22 00:00:00' AND dt <= '2026-12-22 23:59:59'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert bounded.blocked is False
    assert bounded.actual_intervals == ((date(2026, 12, 22), date(2026, 12, 22)),)


def test_contradictory_or_reversed_date_range_is_blocked():
    """起止日期写反或互斥 AND 推导为空区间时，不能当作无日期条件放行。"""
    reversed_between = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt BETWEEN '2026-12-31' AND '2026-12-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert reversed_between.blocked is True
    assert reversed_between.actual_intervals == ()
    assert "空区间" in reversed_between.reason

    contradictory = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt >= '2026-12-25' AND dt <= '2026-12-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert contradictory.blocked is True
    assert contradictory.actual_intervals == ()

    # 合取中任意一列恒假时整条 SELECT 恒假，不能因另一列命中期望区间而放行
    and_with_valid_other_col = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE dt BETWEEN '2026-12-31' AND '2026-12-01' AND created_at = '2026-12-22'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert and_with_valid_other_col.blocked is True
    assert and_with_valid_other_col.actual_intervals == ()

    # OR 分支仍允许另一分支有效区间覆盖期望区间
    or_with_valid = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE (dt BETWEEN '2026-12-31' AND '2026-12-01') OR dt = '2026-12-22'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert or_with_valid.blocked is False


def test_join_same_column_names_do_not_collide_across_tables():
    """多表 JOIN 同名日期列保持各自表限定符，既不漏拦双错年份也不误拦老用户本月订单。"""
    both_wrong = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM a JOIN b ON a.id = b.id WHERE a.dt = '2025-01-01' AND b.dt = '2025-02-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert both_wrong.blocked is True

    old_user_this_month_order = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM u JOIN o ON u.id = o.uid "
        "WHERE u.created_at <= '2025-12-31' AND o.created_at >= '2026-12-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert old_user_this_month_order.blocked is False


def test_year_month_and_like_predicates_prevent_false_positive_with_business_date():
    """DATE_FORMAT / YYYY-MM / LIKE 前缀识别为整月区间，不因其它业务日期列误拦。"""
    sql = (
        "SELECT * FROM orders o JOIN stores s ON o.sid = s.id "
        "WHERE DATE_FORMAT(o.order_date, '%Y-%m') = '2026-12' AND s.open_date < '2024-01-01'"
    )
    assert detect_time_range_mismatch("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW, dialect="mysql") == ""

    wrong_month = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM orders WHERE DATE_FORMAT(order_date, '%Y-%m') = '2026-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert wrong_month.blocked is True
    assert wrong_month.actual_intervals == ((date(2026, 1, 1), date(2026, 1, 31)),)

    like_pass = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM orders WHERE dt LIKE '2026-12%'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert like_pass.blocked is False
    assert like_pass.actual_intervals == ((date(2026, 12, 1), date(2026, 12, 31)),)


def test_not_like_and_ambiguous_unpadded_like_prefixes_are_not_misread():
    """NOT LIKE / NOT ILIKE 及未补零歧义前缀（2026-1%、2026-12-2%）不能误拦。"""
    for sql in (
        "SELECT * FROM t WHERE dt NOT LIKE '2026-01%'",
        "SELECT * FROM t WHERE dt NOT ILIKE '2026-01%'",
        "SELECT * FROM t WHERE dt LIKE '2026-1%'",
        "SELECT * FROM t WHERE dt LIKE '2026-12-2%'",
    ):
        res = evaluate_time_range_gate(
            "今天的销售额",
            sql,
            timezone=TZ_NAME,
            now=DEC_NOW,
            dialect="mysql",
        )
        assert res.blocked is False, sql
        assert res.actual_intervals == (), sql


def test_nested_single_source_subquery_intersects_date_bounds():
    """单源嵌套子查询拆在内外两层的上下界按交集收窄，不并成任意日期。"""
    result = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM (SELECT * FROM t WHERE dt >= '2025-01-01') s WHERE dt < '2026-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
    )
    assert result.blocked is True
    assert result.actual_intervals == ((date(2025, 1, 1), date(2025, 12, 31)),)


def test_oracle_date_literal_and_dialect_timestamp_wrappers_are_blocked():
    """Oracle/达梦 DATE '...'、ClickHouse toDateTime、Postgres to_timestamp 及未知日期包装函数不能漏拦。"""
    oracle_res = evaluate_time_range_gate(
        "查询上个月拜访记录",
        "SELECT * FROM visits WHERE d >= DATE '2025-05-01' AND d < DATE '2025-06-01'",
        timezone=TZ_NAME,
        now=NOW,
        dialect="oracle",
    )
    assert oracle_res.blocked is True
    assert oracle_res.used_fallback is False
    assert oracle_res.actual_intervals == ((date(2025, 5, 1), date(2025, 5, 31)),)

    ch_res = evaluate_time_range_gate(
        "查询上个月拜访记录",
        "SELECT * FROM visits WHERE d >= toDateTime('2025-05-01 00:00:00') AND d < toDateTime('2025-06-01 00:00:00')",
        timezone=TZ_NAME,
        now=NOW,
        dialect="clickhouse",
    )
    assert ch_res.blocked is True
    assert ch_res.actual_intervals == ((date(2025, 5, 1), date(2025, 5, 31)),)

    pg_res = evaluate_time_range_gate(
        "查询上个月拜访记录",
        "SELECT * FROM visits WHERE d >= to_timestamp('2025-05-01', 'YYYY-MM-DD') AND d < to_timestamp('2025-06-01', 'YYYY-MM-DD')",
        timezone=TZ_NAME,
        now=NOW,
        dialect="postgres",
    )
    assert pg_res.blocked is True
    assert pg_res.actual_intervals == ((date(2025, 5, 1), date(2025, 5, 31)),)

    unknown_wrapper_res = evaluate_time_range_gate(
        "查询上个月拜访记录",
        "SELECT * FROM visits WHERE d >= custom_parse_dt('2025-05-01') AND d < custom_parse_dt('2025-06-01')",
        timezone=TZ_NAME,
        now=NOW,
        dialect="postgres",
    )
    assert unknown_wrapper_res.blocked is True
    assert unknown_wrapper_res.used_fallback is True


def test_gt_bare_date_current_date_and_date_trunc_do_not_false_block_today():
    """未知列类型下 created_at > 裸日期 / CURRENT_DATE / DATE_TRUNC('day', CURRENT_TIMESTAMP) 保守包含当天。"""
    for sql in (
        "SELECT SUM(amt) FROM orders WHERE created_at > '2026-12-22'",
        "SELECT SUM(amt) FROM orders WHERE created_at > CURRENT_DATE",
        "SELECT SUM(amt) FROM orders WHERE created_at > DATE_TRUNC('day', CURRENT_TIMESTAMP)",
    ):
        res = evaluate_time_range_gate(
            "今天的销售额",
            sql,
            timezone=TZ_NAME,
            now=DEC_NOW,
            dialect="postgres",
        )
        assert res.blocked is False, sql
        assert res.actual_intervals == ((date(2026, 12, 22), None),), sql


def test_unused_cte_and_exists_subquery_do_not_mask_outer_wrong_dates():
    """未被引用的 CTE 与 EXISTS 存在性子查询中的日期条件不得掩盖主查询的错误过滤。"""
    unused_cte = evaluate_time_range_gate(
        "统计本月销售额",
        "WITH ignored AS (SELECT 1 FROM x WHERE d = '2026-12-01') "
        "SELECT * FROM t WHERE dt BETWEEN '2025-01-01' AND '2025-01-31'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert unused_cte.blocked is True
    assert unused_cte.actual_intervals == ((date(2025, 1, 1), date(2025, 1, 31)),)

    exists_sql = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt BETWEEN '2025-01-01' AND '2025-01-31' "
        "AND EXISTS (SELECT 1 FROM x WHERE d BETWEEN '2026-12-01' AND '2026-12-31')",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert exists_sql.blocked is True
    assert exists_sql.actual_intervals == ((date(2025, 1, 1), date(2025, 1, 31)),)

    # 真正被引用的链式 CTE 仍应正常生效
    used_cte = evaluate_time_range_gate(
        "统计本月销售额",
        "WITH a AS (SELECT * FROM t WHERE dt BETWEEN '2026-12-01' AND '2026-12-22'), "
        "b AS (SELECT * FROM a) SELECT * FROM b",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert used_cte.blocked is False


def test_or_false_constant_and_is_null_do_not_widen_wrong_date_to_unbounded():
    """OR 1=0 / OR FALSE / OR dt IS NULL 不得把已知错误日期放宽成任意日期。"""
    for sql in (
        "SELECT * FROM t WHERE dt = '2025-01-01' OR 1=0",
        "SELECT * FROM t WHERE dt = '2025-01-01' OR FALSE",
        "SELECT * FROM t WHERE dt = '2025-01-01' OR dt IS NULL",
        "SELECT * FROM t WHERE dt = '2025-01-01' OR (dt IS NULL AND status = 1)",
    ):
        res = evaluate_time_range_gate(
            "统计本月销售额",
            sql,
            timezone=TZ_NAME,
            now=DEC_NOW,
            dialect="mysql",
        )
        assert res.blocked is True, sql
        assert res.actual_intervals == ((date(2025, 1, 1), date(2025, 1, 1)),), sql

    # IS NOT NULL 覆盖非空行，仍应保守放行
    not_null_res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt = '2025-01-01' OR dt IS NOT NULL",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert not_null_res.blocked is False

    # 跨类型比较（如 MySQL 1='1'）不得被 Python 严格类型比较误折叠成恒假
    mixed_type_res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt = '2025-01-01' OR 1 = '1'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert mixed_type_res.blocked is False


def test_fallback_preserves_operator_direction_skips_subqueries_and_coexists_with_ast():
    """未知日期包装兜底必须保留比较方向、不扫子查询、且与同 WHERE 中已解析约束共存。"""
    # #1: ClickHouse 未知包装函数单边下界 >= 2025-01-01 包含本月，不得压缩成单天误拦
    lower_bound_res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE parseDateTimeBestEffort(created_at) >= parseDateTimeBestEffort('2025-01-01')",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="clickhouse",
    )
    assert lower_bound_res.blocked is False
    assert lower_bound_res.used_fallback is True
    assert lower_bound_res.actual_intervals == ((date(2025, 1, 1), None),)

    # #2: 比较或 IN 右侧是子查询时不得扫描子查询内部的日期字面量
    for sql in (
        "SELECT * FROM t WHERE d >= (SELECT MIN(d) FROM x WHERE d='2025-01-01')",
        "SELECT * FROM t WHERE id IN (SELECT id FROM x WHERE day='2025-01-01')",
    ):
        res = evaluate_time_range_gate(
            "统计本月销售额",
            sql,
            timezone=TZ_NAME,
            now=DEC_NOW,
            dialect="mysql",
        )
        assert res.blocked is False, sql
        assert res.actual_intervals == (), sql

    # #7: 同一 WHERE 中已解析列与未知包装函数列并存时，两列证据均生效
    coexist_res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t WHERE dt BETWEEN '2025-01-01' AND '2025-01-31' "
        "AND custom_parse_dt(ts) = custom_parse_dt('2026-12-01')",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="postgres",
    )
    assert coexist_res.blocked is False
    assert coexist_res.used_fallback is True


def test_lateral_and_single_source_cte_intersection_are_enforced():
    """LATERAL 派生表日期条件不丢失，且单源引用 CTE 与外层 WHERE 同名列按交集收窄。"""
    lateral_res = evaluate_time_range_gate(
        "统计本月销售额",
        "SELECT * FROM t, LATERAL (SELECT * FROM x WHERE d BETWEEN '2025-01-01' AND '2025-01-31') s "
        "WHERE t.status = 'ok'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="postgres",
    )
    assert lateral_res.blocked is True
    assert lateral_res.actual_intervals == ((date(2025, 1, 1), date(2025, 1, 31)),)

    cte_intersect_res = evaluate_time_range_gate(
        "统计本月销售额",
        "WITH c AS (SELECT * FROM x WHERE d >= '2025-01-01') "
        "SELECT * FROM c WHERE d < '2026-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="postgres",
    )
    assert cte_intersect_res.blocked is True
    assert cte_intersect_res.actual_intervals == ((date(2025, 1, 1), date(2025, 12, 31)),)


def test_pure_date_subject_gt_timestamp_and_str_to_date_advance_to_next_day():
    """DATE(dt) > timestamp / CURRENT_TIMESTAMP 与纯日期 STR_TO_DATE 均不含当天，应拦截。"""
    for sql in (
        "SELECT * FROM t WHERE DATE(dt) > '2026-12-22 00:00:00'",
        "SELECT * FROM t WHERE DATE(dt) > CURRENT_TIMESTAMP",
        "SELECT * FROM t WHERE STR_TO_DATE(dt, '%Y-%m-%d') > '2026-12-22'",
    ):
        res = evaluate_time_range_gate(
            "今天的销售额",
            sql,
            timezone=TZ_NAME,
            now=DEC_NOW,
            dialect="mysql",
        )
        assert res.blocked is True, sql
        assert res.actual_intervals == ((date(2026, 12, 23), None),), sql

    # 带时间格式的 STR_TO_DATE 不是纯 DATE，仍按 timestamp 保守放行
    dt_str_to_date = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE STR_TO_DATE(dt, '%Y-%m-%d %H:%i:%s') > '2026-12-22'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert dt_str_to_date.blocked is False


def test_cte_reused_by_union_and_projected_date_transform_do_not_false_block():
    """CTE 被 UNION 无条件分支复用时不得丢区间；CTE 投影变换同名列时不得误求交为空。"""
    union_cte = evaluate_time_range_gate(
        "统计本月销售额",
        "WITH c AS (SELECT * FROM t WHERE d >= '2025-01-01') "
        "SELECT * FROM c UNION ALL SELECT * FROM c WHERE d < '2026-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="postgres",
    )
    assert union_cte.blocked is False
    assert union_cte.actual_intervals == ((date(2025, 1, 1), None),)

    jan_now = TZ.localize(datetime(2026, 1, 1, 10, 0, 0))
    # 1) 单层 CTE 投影变换 + 外层过滤
    # 2) 多级 CTE 中间层无 WHERE 的投影变换（累计传递）
    # 3) CTE 列名列表 WITH c(dt)
    # 4) 派生表列名列表 (...) AS x(dt)
    # 5) 投影变换后无外层过滤，不把原列 WHERE 当输出日期证据
    for dialect, sql in (
        (
            "mysql",
            "WITH c AS (SELECT DATE_ADD(dt, INTERVAL 1 DAY) AS dt FROM t WHERE dt <= '2025-12-31') "
            "SELECT * FROM c WHERE dt >= '2026-01-01'",
        ),
        (
            "mysql",
            "WITH c1 AS (SELECT * FROM t WHERE dt <= '2025-12-31'), "
            "c2 AS (SELECT DATE_ADD(dt, INTERVAL 1 DAY) AS dt FROM c1) "
            "SELECT * FROM c2 WHERE dt >= '2026-01-01'",
        ),
        (
            "mysql",
            "WITH c(dt) AS (SELECT DATE_ADD(dt, INTERVAL 1 DAY) FROM t WHERE dt <= '2025-12-31') "
            "SELECT * FROM c WHERE dt >= '2026-01-01'",
        ),
        (
            "postgres",
            "SELECT * FROM (SELECT dt + INTERVAL '1 day' FROM t WHERE dt <= '2025-12-31') AS x(dt) "
            "WHERE dt >= '2026-01-01'",
        ),
        (
            "mysql",
            "WITH c AS (SELECT DATE_ADD(dt, INTERVAL 1 DAY) AS dt FROM t WHERE dt <= '2025-12-31') "
            "SELECT * FROM c",
        ),
    ):
        res = evaluate_time_range_gate(
            "统计本月销售额",
            sql,
            timezone=TZ_NAME,
            now=jan_now,
            dialect=dialect,
        )
        assert res.blocked is False, sql

    # 6) 投影变换后外层本身是错年，不得把上游原列并成无界掩盖错年
    wrong_year_after_transform = evaluate_time_range_gate(
        "统计本月销售额",
        "WITH c AS (SELECT DATE_ADD(dt, INTERVAL 1 DAY) AS dt FROM t WHERE dt >= '2025-01-01') "
        "SELECT * FROM c WHERE dt < '2026-01-01'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert wrong_year_after_transform.blocked is True
    assert wrong_year_after_transform.actual_intervals == ((None, date(2025, 12, 31)),)


def test_cte_column_rename_aggregation_formatting_and_star_preserve_upstream_date_gate():
    """纯列改名、聚合（MAX/COUNT）、格式化（DATE_FORMAT/DATE_TRUNC）及 SELECT * + 列名表的 CTE 必须继续拦截错误日期。"""
    for dialect, sql in (
        ("mysql", "WITH c AS (SELECT dt AS order_date FROM t WHERE dt = '2025-01-01') SELECT * FROM c"),
        ("mysql", "WITH c AS (SELECT dt AS order_date FROM t WHERE dt >= '2025-01-01') SELECT * FROM c WHERE order_date < '2026-01-01'"),
        ("mysql", "WITH c AS (SELECT DATE_FORMAT(dt, '%Y-%m') AS month FROM t WHERE dt = '2025-01-01') SELECT * FROM c"),
        ("mysql", "WITH c AS (SELECT MAX(dt) AS max_dt FROM t WHERE dt BETWEEN '2025-01-01' AND '2025-01-31') SELECT * FROM c"),
        ("mysql", "WITH c AS (SELECT COUNT(dt) AS n FROM t WHERE dt = '2025-01-01') SELECT * FROM c"),
        ("postgres", "WITH c AS (SELECT DATE_TRUNC('month', dt) AS month FROM t WHERE dt = '2025-01-01') SELECT * FROM c"),
        ("mysql", "WITH c(dt) AS (SELECT * FROM t WHERE dt = '2025-01-01') SELECT * FROM c"),
    ):
        res = evaluate_time_range_gate(
            "统计本月销售额",
            sql,
            timezone=TZ_NAME,
            now=DEC_NOW,
            dialect=dialect,
        )
        assert res.blocked is True, sql


def test_exists_subquery_column_does_not_pollute_outer_ambiguous_columns():
    """EXISTS 子查询中的同名表限定列不得污染外层歧义列判定，避免外层 AND 被拆散成并集。"""
    sql = (
        "SELECT * FROM t WHERE t.dt >= '2025-01-01' AND dt < '2026-01-01' "
        "AND EXISTS (SELECT 1 FROM x WHERE x.dt = '2025-01-01')"
    )
    res = evaluate_time_range_gate(
        "统计本月销售额",
        sql,
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert res.blocked is True
    assert res.actual_intervals == ((date(2025, 1, 1), date(2025, 12, 31)),)


def test_long_boolean_or_chain_does_not_raise_recursion_error():
    """超长 OR 布尔链（如 1200 个分支）改迭代求值，不得抛出 RecursionError。"""
    sql = "SELECT * FROM t WHERE " + " OR ".join(["d = '2025-01-01'"] * 1200)
    res = evaluate_time_range_gate(
        "统计本月销售额",
        sql,
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert res.blocked is True
    assert res.actual_intervals == ((date(2025, 1, 1), date(2025, 1, 1)),)


def test_pure_date_subject_gte_and_eq_nonzero_timestamp_exclude_same_day():
    """纯 DATE 主体（00:00:00）遇 >= / = 当天非零时刻均不含当天。"""
    gte_res = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE DATE(dt) >= '2026-12-22 12:00:00'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert gte_res.blocked is True
    assert gte_res.actual_intervals == ((date(2026, 12, 23), None),)

    eq_res = evaluate_time_range_gate(
        "今天的销售额",
        "SELECT * FROM t WHERE DATE(dt) = '2026-12-22 12:00:00'",
        timezone=TZ_NAME,
        now=DEC_NOW,
        dialect="mysql",
    )
    assert eq_res.blocked is True
    assert eq_res.actual_intervals == ()


def test_non_date_functions_and_subquery_subjects_do_not_trigger_false_block():
    """非日期返回函数（YEAR/EXTRACT/VARCHAR Cast/REGEXP_REPLACE）及子查询主体 BETWEEN/IN/LIKE 不得误拦。"""
    for sql in (
        "SELECT * FROM t WHERE YEAR(dt) = YEAR('2025-01-01')",
        "SELECT * FROM t WHERE year_col <= YEAR('2025-01-01')",
        "SELECT * FROM t WHERE y = EXTRACT(YEAR FROM '2025-01-01')",
        "SELECT * FROM t WHERE s = CAST('2025-01-01' AS VARCHAR)",
        "SELECT * FROM t WHERE s = REGEXP_REPLACE('2025-01-01', '-', '')",
        "SELECT * FROM t WHERE (SELECT MAX(d) FROM x) BETWEEN '2025-01-01' AND '2025-12-31'",
        "SELECT * FROM t WHERE (SELECT MAX(d) FROM x) IN ('2025-01-01')",
        "SELECT * FROM t WHERE (SELECT MAX(d) FROM x) LIKE '2025-01%'",
    ):
        res = evaluate_time_range_gate(
            "统计本月销售额",
            sql,
            timezone=TZ_NAME,
            now=DEC_NOW,
            dialect="mysql",
        )
        assert res.blocked is False, sql
        assert res.actual_intervals == (), sql
