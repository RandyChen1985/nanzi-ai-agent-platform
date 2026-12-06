"""沙箱空闲快照的计算契约。

需求来源（用户截图）：聊天浮标只显示「运行时长 7 秒」和一句「空闲 30m 自动回收」，
看不出**已经空闲多久、还剩多久**；而同一件事在「我的沙箱」弹层与管理台里早就算出来了。

这里锁三件事：

1. 快照算法与回收器同源——``refcount > 0`` 时阈值乘
   ``DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER``，页面与回收点必须一致；
2. 拿不到 ``last_used`` 时降级成 ``None``（未受管 / 多副本），**不许编造 0**——
   「刚活动过」和「不知道」在界面上是两句不同的话；
3. ``last_used_at`` 用墙钟 ISO 字符串表达，不透出 ``time.monotonic()``。
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

from app.services.ai.runtime.agentscope import workspace as ws
from app.services.ai.runtime.agentscope.workspace import (
    compute_sandbox_idle_snapshot,
    sandbox_idle_multiplier,
)

pytestmark = pytest.mark.no_infrastructure


def test_multiplier_matches_referenced_constant():
    assert sandbox_idle_multiplier(0) == 1.0
    assert sandbox_idle_multiplier(1) == ws.DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER
    assert sandbox_idle_multiplier(3) == ws.DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER
    # 脏输入按「没有引用」处理，不能因为一个 None 把阈值放大一倍
    assert sandbox_idle_multiplier(None) == 1.0  # type: ignore[arg-type]
    assert sandbox_idle_multiplier("abc") == 1.0  # type: ignore[arg-type]


def test_snapshot_without_last_used_degrades_to_none():
    snap = compute_sandbox_idle_snapshot(last_used=None, refcount=0, idle_seconds=1800)

    # 三个「已经空闲 / 还剩 / 最后活动」都是未知，而不是 0
    assert snap["idle_seconds"] is None
    assert snap["idle_seconds_left"] is None
    assert snap["last_used_at"] is None
    # 阈值仍然要给：界面靠它说「阈值 30 分」，只是不能说剩多久
    assert snap["effective_idle_seconds"] == 1800
    assert snap["idle_multiplier"] == 1.0


def test_snapshot_applies_referenced_multiplier():
    now = 10_000.0
    snap = compute_sandbox_idle_snapshot(
        last_used=now - 600,  # 空闲 10 分钟
        refcount=1,           # 会话仍持有引用 → 阈值翻倍
        idle_seconds=1800,
        now=now,
    )

    multiplier = ws.DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER
    expected_deadline = int(1800 * multiplier)
    assert snap["idle_seconds"] == 600
    assert snap["effective_idle_seconds"] == expected_deadline
    assert snap["idle_seconds_left"] == expected_deadline - 600
    assert snap["idle_multiplier"] == multiplier
    assert snap["refcount"] == 1


def test_snapshot_reports_remaining_and_overdue():
    now = 20_000.0
    remaining = compute_sandbox_idle_snapshot(
        last_used=now - 1685, idle_seconds=1800, refcount=0, now=now
    )
    assert remaining["idle_seconds_left"] == 115

    overdue = compute_sandbox_idle_snapshot(
        last_used=now - 2400, idle_seconds=1800, refcount=0, now=now
    )
    # 超阈值时剩余夹到 0（前端显示「已超阈值，等待回收」），不能出现负数
    assert overdue["idle_seconds_left"] == 0
    assert overdue["idle_seconds"] == 2400


def test_snapshot_marks_busy_and_keeps_counters():
    """执行中的沙箱：idle 仍照实报，busy 单独一位——由界面决定怎么讲。"""
    now = 30_000.0
    snap = compute_sandbox_idle_snapshot(
        last_used=now - 5, idle_seconds=1800, refcount=1, busy=True, now=now
    )
    assert snap["busy"] is True
    assert snap["idle_seconds"] == 5
    assert snap["idle_seconds_left"] == int(1800 * ws.DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER) - 5


def test_last_used_at_is_wall_clock_iso():
    before = datetime.now(timezone.utc)
    snap = compute_sandbox_idle_snapshot(
        last_used=time.monotonic() - 120, idle_seconds=1800, refcount=0
    )
    assert isinstance(snap["last_used_at"], str)

    parsed = datetime.fromisoformat(snap["last_used_at"])
    assert parsed.tzinfo is not None
    # 反推出的墙钟时间应该落在「两分钟前」附近（允许 5 秒抖动）
    delta = (before - parsed).total_seconds()
    assert 115 <= delta <= 130


def test_snapshot_handles_zero_idle_seconds_config():
    """阈值配成 0 / 负数时不能让剩余时间变成负数或直接抛错。"""
    snap = compute_sandbox_idle_snapshot(last_used=time.monotonic() - 10, idle_seconds=0)
    assert snap["effective_idle_seconds"] == 0
    assert snap["idle_seconds_left"] == 0
