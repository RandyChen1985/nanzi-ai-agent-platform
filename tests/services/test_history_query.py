"""会话历史查询构建：来源过滤与轮次级存在性语义。"""

import re
from datetime import datetime

import pytest
from sqlalchemy import select

from app.services.ai.history_query import (
    build_history_query,
    normalize_scope,
    scope_condition,
    turn_level_conversation_keys,
)

pytestmark = pytest.mark.no_infrastructure


def _compile(stmt) -> str:
    """编译为单行 SQL 文本，便于断言结构。"""
    raw = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    return " ".join(raw.split())


def _has_turn_filter_subquery(sql: str) -> bool:
    """判断 SQL 中是否出现轮次筛选子查询。

    两个坑：轮次子查询带 ``DISTINCT``（实际是 ``IN (SELECT DISTINCT ...``）；
    而分组查询的 ``JOIN (SELECT ...)`` 里也含有 ``IN (`` 子串。
    因此必须加词边界 ``\\b``，不能用 ``"IN (SELECT"`` 字面量。
    """
    return re.search(r"\bIN\s*\(\s*SELECT", sql, re.IGNORECASE) is not None


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("task", "task"),
        ("TASK", "task"),
        (" chat ", "chat"),
        ("all", "all"),
        (None, "all"),
        ("", "all"),
        ("bogus", "all"),
    ],
)
def test_normalize_scope_falls_back_to_all(raw, expected):
    assert normalize_scope(raw) == expected


def test_scope_condition_task_matches_prefix():
    assert "task_conv_%" in _compile(select(scope_condition("task")))


def test_scope_condition_chat_includes_null_and_excludes_task():
    compiled = _compile(select(scope_condition("chat")))
    assert "IS NULL" in compiled.upper()
    assert "NOT LIKE" in compiled.upper()
    assert "task_conv_%" in compiled
    assert "event_%" in compiled


def test_default_history_list_excludes_event_dispatch_but_keeps_tasks():
    """会话列表默认是「全部」：定时任务还在，事件派发不进列表。"""
    query, _ = build_history_query(user_id="7", group_by_conversation=True)
    compiled = _compile(query)
    assert "event_%" in compiled
    assert "NOT LIKE" in compiled.upper()
    assert "task_conv_%" not in compiled


def test_audit_history_keeps_event_dispatch_when_requested():
    query, _ = build_history_query(
        user_id="7", group_by_conversation=True, include_event_dispatch=True
    )
    assert "event_%" not in _compile(query)


def test_explicit_conversation_id_still_loads_event_dispatch():
    """点名打开某一条时不过滤，已经打开的事件会话仍能读出正文。"""
    query, _ = build_history_query(
        user_id="7", conversation_id="event_abc", group_by_conversation=True
    )
    compiled = _compile(query)
    assert "event_abc" in compiled
    assert "event_%" not in compiled


def test_scope_condition_all_returns_none():
    assert scope_condition("all") is None


def test_scope_condition_invalid_value_returns_none():
    assert scope_condition("nonsense") is None


def test_turn_level_keys_merge_keyword_and_status_into_one_subquery():
    stmt = turn_level_conversation_keys(user_id="7", keyword="巡检", status="failed")
    compiled = _compile(stmt)
    # 关键词与状态必须同处「轮次存在性」子查询：带 DISTINCT 的那个 SELECT 只应有一个。
    # （关键词还会再嵌一层「智能体名命中」的子查询，见 agent_name_matching_clause。）
    assert compiled.upper().count("SELECT DISTINCT") == 1
    assert "巡检" in compiled
    assert "failed" in compiled
    assert "user_id = '7'" in compiled


def test_grouped_keyword_uses_conversation_key_subquery():
    query, _ = build_history_query(
        user_id="7", keyword="巡检", group_by_conversation=True
    )
    assert _has_turn_filter_subquery(_compile(query))


def test_grouped_status_uses_conversation_key_subquery():
    query, _ = build_history_query(
        user_id="7", status="failed", group_by_conversation=True
    )
    assert _has_turn_filter_subquery(_compile(query))


def test_ungrouped_keyword_filters_current_row_only():
    query, _ = build_history_query(
        user_id="7", keyword="巡检", group_by_conversation=False
    )
    compiled = _compile(query)
    # 非分组模式不能套「会话内存在匹配轮次」的子查询（特征是 SELECT DISTINCT）；
    # 智能体名匹配用的是 agent_id IN (SELECT ...)，仍然只约束当前行。
    assert "SELECT DISTINCT" not in compiled.upper()
    assert "巡检" in compiled


def test_keyword_also_matches_agent_name():
    """搜「周报助手」要能命中该智能体跑过的会话，而不只是提问正文。"""
    query, _ = build_history_query(
        user_id="7", keyword="周报助手", group_by_conversation=True
    )
    compiled = _compile(query)
    assert "ai_agents.name LIKE '%周报助手%'" in compiled
    assert "ai_agents.display_name LIKE '%周报助手%'" in compiled
    assert "agent_id IN (SELECT" in compiled

    ungrouped, _ = build_history_query(
        user_id="7", keyword="周报助手", group_by_conversation=False
    )
    assert "ai_agents.display_name LIKE '%周报助手%'" in _compile(ungrouped)


def test_grouped_query_without_turn_filters_has_no_subquery_filter():
    query, _ = build_history_query(user_id="7", group_by_conversation=True)
    assert not _has_turn_filter_subquery(_compile(query))


def test_time_range_filters_representative_row():
    query, _ = build_history_query(
        user_id="7",
        start_dt=datetime(2026, 9, 1),
        group_by_conversation=True,
    )
    assert "created_at >=" in _compile(query)


def test_count_query_is_built_before_pagination():
    query, count = build_history_query(user_id="7", page=3, page_size=20)
    assert "LIMIT" in _compile(query).upper()
    assert "LIMIT" not in _compile(count).upper()


def test_scope_filter_is_applied_in_grouped_mode():
    query, _ = build_history_query(
        user_id="7", scope="task", group_by_conversation=True
    )
    assert "task_conv_%" in _compile(query)


def test_username_scope_used_when_user_id_absent():
    query, _ = build_history_query(username="alice", group_by_conversation=False)
    assert "username = 'alice'" in _compile(query)


def _compile_postgres(stmt) -> str:
    """按 PostgreSQL 方言编译（参数保留为占位符，不内联字面量）。

    这里**不能**用 ``literal_binds=True``：内联后两个 ``''`` 都变成 ``''``，看不出
    「同一表达式被编译成两个不同绑定参数」——而那正是 PG 报 GroupingError 的原因。
    真实请求走 psycopg 的 pyformat（``%(name)s``），所以保留占位符才等价线上。
    """
    from sqlalchemy.dialects import postgresql

    raw = str(stmt.compile(dialect=postgresql.dialect()))
    return " ".join(raw.split())


def test_user_summary_group_by_reuses_the_select_expression_on_postgres():
    """``user_key()`` 只能构造一次：SELECT 与 GROUP BY 各构造一次会让 PG 报 GroupingError。

    线上报错：``column "ai_agent_execution_history.username" must appear in the
    GROUP BY clause or be used in an aggregate function``。

    原因不在列选择，而在**绑定参数**：``user_key()`` 内部的 ``NULLIF(username, '')``
    带一个字面量，每次调用都会生成新的绑定参数。于是
    ``SELECT coalesce(nullif(username, %(nullif_1)s), user_id)`` 与
    ``GROUP BY coalesce(nullif(username, %(nullif_2)s), user_id)`` 在 PostgreSQL
    眼里是两个不同表达式（PG 按表达式结构严格匹配 GROUP BY），即便两个参数的值
    都是空串。MySQL 的 GROUP BY 判定宽松，所以这条路径只在 PG 上炸。
    """
    from app.services.ai.history_query import build_user_summary_query

    rows_query, _count_query = build_user_summary_query()
    sql = _compile_postgres(rows_query)

    # 同一表达式里所有 NULLIF 的占位参数必须是同一个名字
    nullif_params = re.findall(r"nullif\(\w+\.username, %\((\w+)\)s\)", sql)
    assert nullif_params, f"未找到 user_key 表达式，SQL 可能已变形: {sql[:300]}"
    assert len(set(nullif_params)) == 1, (
        "SELECT 与 GROUP BY 用了不同的占位参数，PG 会报 GroupingError: "
        f"{nullif_params}"
    )

    # 并且这个参数必须同时出现在 GROUP BY 子句里
    group_by_sql = re.split(r"\bgroup by\b", sql, maxsplit=1, flags=re.IGNORECASE)[-1]
    assert f"%({nullif_params[0]})s" in group_by_sql, (
        f"GROUP BY 未复用 SELECT 的表达式: {group_by_sql[:200]}"
    )
