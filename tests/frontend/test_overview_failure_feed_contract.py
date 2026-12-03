"""概览「最近失败」与异常告警条的口径契约。

## 需求来源

用户截图反馈两点：

1. 「今天都没有使用过，这里还是今日失败」——错误卡挂着 3 条失败，时间写着
   15:52 / 11:22，但当天根本没调用过智能体；
2. 「最近失败后面的时间是不是可以「刚刚」「1 分钟前」表示方式」。

## 根因（已用本地库核对）

- `dashboard.py` 的 `recent_errors` 只按 `status == 'error'` 取全表最近 5 条，
  **完全没有 start_date/end_date 条件**：选「今日」也会列出上周的失败；
- 列表只渲染 `HH:mm`，于是上周 15:52 的失败读起来就是「今天 15:52」；
- 告警条的次数来自今日 `AccessLog` 的 4xx，工具名却来自上面那份全时段轨迹失败，
  拼出「今日 1 次调用失败，集中在 sub_agent_call 与 Bash」——1 次失败不可能
  集中在两个工具上，更何况当天根本没有工具失败。

## 断言方式

后端契约断言的是**条件真的写进了 SQL**（区间上下界、≥400 口径、只算 tool_call），
前端断言接线与文案，时间格式化本身由 `relative_time_probe.cjs` 真跑验证。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
OVERVIEW = ROOT / "frontend/src/views/Overview.vue"
STRIP = ROOT / "frontend/src/components/dashboard/DashboardAlertStrip.vue"
DASHBOARD = ROOT / "app/api/portal/endpoints/dashboard.py"
PROBE = ROOT / "tests/frontend/relative_time_probe.cjs"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _backend_section(start_marker: str, end_marker: str) -> str:
    source = _read(DASHBOARD)
    start = source.index(start_marker)
    return source[start : source.index(end_marker, start)]


# --------------------------------------------------------------------------- #
# 后端：两个读数都必须落在所选区间里
# --------------------------------------------------------------------------- #


def test_recent_errors_is_bounded_by_the_selected_range() -> None:
    """「最近失败」不带区间条件时，今日视图会显示上周的失败。

    这是「今天没用过还是今日失败」的直接原因，不能靠前端过滤补救：
    后端只回 5 条，前端再筛就会把区间内的失败也一起筛空。
    """
    body = _backend_section("# 4. Recent Errors", "# 4.1 区间内失败工具聚合")

    assert "AgentExecutionTrace.created_at >= range_start" in body
    assert "AgentExecutionTrace.created_at <= range_end" in body
    # 非管理员那条按 trace_id 关联的子查询也要带区间，否则仍会漏进别人的历史
    assert "AgentExecutionHistory.created_at >= range_start" in body
    assert "AgentExecutionHistory.created_at <= range_end" in body


def test_error_stats_counts_only_tool_calls_in_the_range() -> None:
    """告警条的「工具执行失败 N 次」必须与工具名同源。"""
    body = _backend_section("# 4.1 区间内失败工具聚合", "# 5. Agent Performance")

    assert "AgentExecutionTrace.event_type == 'tool_call'" in body
    assert "AgentExecutionTrace.status == 'error'" in body
    assert "AgentExecutionTrace.created_at >= range_start" in body
    assert "AgentExecutionTrace.created_at <= range_end" in body
    assert '"failed_calls"' in body
    assert '"tools"' in body
    assert _read(DASHBOARD).count('"error_stats": error_stats') == 1


def test_api_failure_count_uses_http_errors_not_the_success_gap() -> None:
    """顺带修掉的口径错：304/302 曾因 `total - success` 被算成失败。"""
    source = _read(DASHBOARD)

    assert 'func.sum(case((AccessLog.status_code >= 400, 1), else_=0)).label("errors")' in source
    # user-stats 必须真的把 errors 返回出去，前端才有得用
    user_stats = source[source.index("async def get_user_stats(") :]
    user_stats = user_stats[: user_stats.index('\n@router.get("/api-trends")')]
    assert '"errors": error_count' in user_stats
    assert '"api_failures": failure_endpoints' in user_stats


# --------------------------------------------------------------------------- #
# 前端：告警条两类失败分开说
# --------------------------------------------------------------------------- #


def test_alert_strip_separates_api_and_tool_failures() -> None:
    """次数和对象必须成对，不能出现「1 次失败集中在两个工具」这种句子。"""
    component = _read(STRIP)

    assert "次接口请求失败" in component
    assert "工具执行失败" in component
    assert "{{ count }}" not in component, "旧的混合口径应已删除"
    assert "{{ apiCount }}" in component
    assert "{{ toolCount }}" in component


def test_alert_strip_counts_and_subjects_come_from_the_same_window() -> None:
    page = _read(OVERVIEW)

    assert page.count(':api-count="apiFailed"') == 2  # 系统概览 + 我的概览
    assert page.count(':api-subjects="apiFailureSubjects"') == 2
    assert page.count(':tool-count="toolFailedCount"') == 2
    assert page.count(':tool-subjects="toolFailureSubjects"') == 2

    # 工具那段取区间内聚合，不能用「列表里那几条」反过来凑
    assert "error_stats?.failed_calls" in page
    assert "error_stats?.tools" in page
    # 接口那段取后端聚合的 endpoint，不再只说一个数字
    assert "api_failures" in page
    assert "api_calls?.errors" in page


def test_alert_strip_shows_when_either_kind_failed() -> None:
    """只有接口 4xx、或只有工具失败，都要提示；两者都没有才整条隐藏。"""
    page = _read(OVERVIEW)
    component = _read(STRIP)

    assert page.count('v-if="apiFailed > 0 || toolFailedCount > 0"') == 2
    assert "(apiCount > 0 || toolCount > 0)" in component


# --------------------------------------------------------------------------- #
# 前端：最近失败的绝对时间改成相对时间
# --------------------------------------------------------------------------- #


def test_failure_feed_uses_relative_time_with_exact_time_on_hover() -> None:
    page = _read(OVERVIEW)

    # 3 处：重构后「最近失败」在原两处（告警条展开区 / 首屏失败列表）之外，新增了
    # 「最近失败轨迹」卡片（点击直开 trace 抽屉），同样必须相对时间 + 悬停看精确时刻。
    # 数量锁死是为了防回潮——任何新增的失败读数都带上这两条，不许再退回裸 HH:mm。
    assert page.count("formatRelativeTime(err.time, nowTick)") == 3
    assert page.count(':title="formatClock(err.time)"') == 3
    assert "import { formatRelativeTime } from" in page


def test_relative_time_keeps_ticking_while_page_stays_open() -> None:
    """页面挂在首屏不动时「刚刚」不能永远停在刚刚。"""
    page = _read(OVERVIEW)

    assert "const nowTick = ref(Date.now())" in page
    assert "clearInterval(relativeTimeTimer)" in page


# --------------------------------------------------------------------------- #
# 真跑：相对时间文案
# --------------------------------------------------------------------------- #


def _probe() -> dict:
    node_modules = ROOT / "frontend/node_modules"
    if not node_modules.exists():
        pytest.skip("前端依赖未安装")
    proc = subprocess.run(
        ["node", str(PROBE)], cwd=str(ROOT), capture_output=True, text=True
    )
    assert proc.returncode == 0, f"探针执行失败：\n{proc.stderr}"
    return json.loads(proc.stdout)


def test_relative_time_boundaries_are_readable() -> None:
    out = _probe()

    assert out["just_now"] == "刚刚"
    assert out["fifty_nine_seconds"] == "刚刚"
    assert out["one_minute"] == "1 分钟前"
    assert out["five_minutes"] == "5 分钟前"
    assert out["three_hours"] == "3 小时前"


def test_relative_time_spells_out_older_days() -> None:
    """超过一天就不能再只说时分——那正是这次误读的来源。"""
    out = _probe()

    assert out["yesterday"] == "昨天 09:05"
    assert out["three_days_ago"] == "11-27 11:22"
    assert out["last_year"] == "2025-12-31 20:00"


def test_relative_time_handles_odd_input() -> None:
    out = _probe()

    # 后端 isoformat 是无时区的本地时间；老格式带空格也要能解析（Safari 会返回 Invalid Date）
    assert out["legacy_space_format"] == "2 分钟前"
    # 时钟漂移导致的「未来」不显示成负数
    assert out["future"] == "刚刚"
    assert out["empty"] == ""
    assert out["invalid"] == ""
    assert out["nullish"] == ""
