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
    sql = "SELECT * FROM t WHERE dt < '2026-12-01' OR dt > '2026-12-22'"
    assert detect_time_range_mismatch("统计本月销售额", sql, timezone=TZ_NAME, now=DEC_NOW)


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
