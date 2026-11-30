"""契约：智能体中心在手机上恒为卡片流。

背景（2026-11-30 盘点时发现的死锁）：

* `viewMode` 的初值读 `localStorage.agent_view_mode`，桌面点过「列表」就会一直是 `list`；
* 列表视图是 `min-w-[1100px]` 的表格（9 列，横滑 3 屏才碰到「操作」列）；
* 而视图切换按钮是 `v-if="!isMobile"` —— 手机上根本不渲染。

三者叠加的结果：在桌面切过列表之后，同一浏览器用手机打开智能体中心，就只能看一张
横滚表格，且**没有任何入口切回卡片**。修法是一层渲染兜底 `effectiveViewMode`，
只影响渲染、不改写 `viewMode`，因此桌面偏好不会被手机访问污染。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/AgentManagement.vue"


def _read() -> str:
    return VIEW.read_text(encoding="utf-8")


def test_mobile_is_forced_to_grid_view() -> None:
    """手机上 effectiveViewMode 必须是 grid，不能沿用 localStorage 里的 list。"""
    src = _read()
    assert "const effectiveViewMode = computed<'grid' | 'list'>" in src
    line = next(ln for ln in src.splitlines() if "const effectiveViewMode" in ln)
    assert "isMobile.value ? 'grid' : viewMode.value" in line, (
        "effectiveViewMode 没有在手机上强制 grid"
    )


def test_render_decisions_use_effective_view_mode() -> None:
    """列表/卡片的两个渲染判断都要走 effectiveViewMode，否则兜底不生效。"""
    src = _read()
    # 主容器 class 与 <template v-if> 各一处，必须都已切换
    assert src.count("effectiveViewMode === 'grid'") == 2
    # 渲染分支里不允许残留直接用 viewMode 的写法
    render = src[src.index("<div v-else :class=\"effectiveViewMode") :]
    render = render[: render.index("<!-- List View -->")]
    assert "viewMode === 'grid'" not in render


def test_desktop_preference_is_not_overwritten() -> None:
    """兜底只改渲染：手机上看卡片，但不得把用户的桌面偏好改写成 grid。"""
    src = _read()
    # toggleViewMode 仍原样写 viewMode + localStorage，没有被 isMobile 短路
    start = src.index("const toggleViewMode")
    setter = src[start : src.index("\n};", start) + 3]
    assert "viewMode.value = mode" in setter
    assert "localStorage.setItem('agent_view_mode', mode)" in setter
    assert "isMobile" not in setter, "切换视图时不应因 isMobile 改写用户偏好"


def test_view_toggle_button_stays_desktop_only() -> None:
    """切换按钮继续只在桌面出现——手机上既然恒为卡片，就不该再给切成表格的入口。"""
    src = _read()
    idx = src.index("viewMode === 'grid' ? 'border border-gray-200 bg-white text-primary shadow-sm'")
    before = src[:idx]
    nearest = before.rindex("v-if=")
    assert 'v-if="!isMobile"' in before[nearest : nearest + 60], (
        "视图切换按钮不再受 !isMobile 保护"
    )
