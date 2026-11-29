"""契约：我的任务（/dashboard/my-tasks）及任务调度台移动端方案 A 响应式优化。

对应原型：`prototypes/2026-11-30-my-tasks-mobile.html`（方案 A）。
锁定 5 项核心改造（桌面端零改动，同时守住既有 `task-filter-select` / 模板入口 / 执行记录契约）：
1. 顶部瘦身：移动端隐藏重复 h1，改用 1 行精简工具条（搜索 + 筛选抽屉 + 新建），Tab 采用短标签防止「执行记录」滑出屏外；
2. 任务卡片流防横溢与触控增强：`grid-cols-1 sm:grid-cols-[repeat(auto-fill,minmax(300px,1fr))]` 防止 320px 溢出，
   卡片 `⋯` 按钮放大并在移动端切为 `<Teleport to="body">` Bottom Sheet，底部操作栏移动端 3 格等宽；
3. 「执行记录」Tab 彻底移动端化：消灭 7 行竖排筛选与 960px 9 列宽表，改用 1 行搜索 + 筛选 Bottom Sheet + 执行记录卡片流；
4. 「执行历史」抽屉移动端精修：统计与筛选/折叠操作分两行展示、补返回按钮与 iOS 安全区留白；
5. 既有契约守卫：`task-filter-select` 保持精确 4 处（3 使用 + 1 定义），底边框 Tab 与保存栏结构不变。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TASK_CENTER = ROOT / "frontend/src/views/TaskCenter.vue"
MY_TASKS = ROOT / "frontend/src/views/MyTasks.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_my_tasks_mobile_compact_toolbar_and_tabs():
    src = _read(TASK_CENTER)
    my_tasks = _read(MY_TASKS)
    assert "px-4 py-3 sm:px-0 sm:py-0" in my_tasks
    # 外层移动端用 overflow-x-clip、桌面端恢复 overflow-x-visible（防桌面行内 ⋯ 弹层被裁剪）
    assert 'class="space-y-3 overflow-x-clip sm:space-y-5 md:overflow-x-visible"' in src
    # 移动端 1 行精简工具条 + 桌面端顶栏互斥
    assert "mobileTaskFilterSheetOpen" in src
    assert "mobileTabShortLabel(" in src
    assert 'class="hidden flex-col gap-3 md:flex lg:flex-row lg:items-center lg:justify-between"' in src


def test_my_tasks_mobile_cards_and_bottom_sheets():
    src = _read(TASK_CENTER)
    # 防止 320px~350px 极窄屏因 minmax(300px,1fr) 横向溢出
    assert "grid grid-cols-1 gap-3 sm:grid-cols-[repeat(auto-fill,minmax(300px,1fr))]" in src
    # 桌面浮层菜单仅 md 及以上显示；移动端走 Bottom Sheet
    assert "hidden md:block absolute right-0 top-full z-20 mt-1 w-36" in src
    assert "mobileActionTask" in src
    assert "const runMobileTaskAction =" in src
    assert "data-task-menu" in src
    # 移动端 3 格等宽底部触控按钮
    assert ":class=\"canManageTask(task) ? 'grid-cols-3' : 'grid-cols-1'\"" in src


def test_my_tasks_mobile_execution_history_cards_and_drawer():
    src = _read(TASK_CENTER)
    # 执行记录移动端 1 行搜索/筛选 + 卡片流；桌面端保留 9 列宽表
    assert "mobileHistoryFilterSheetOpen" in src
    assert "hasMobileHistoryFilter" in src
    assert "resetHistoryFilters" in src
    assert "applyMobileHistoryFilter" in src
    assert "let historyRequestSeq = 0" in src
    assert "if (seq !== historyRequestSeq) return" in src
    assert "suppressHistoryWatch" in src
    assert 'key="`m-hist-${item.id}`"' in src
    assert 'class="hidden overflow-x-auto md:block"' in src
    # 守住 task-filter-select 精确 4 处（3 处使用 + 1 处 CSS 定义）
    assert src.count("task-filter-select") == 4
    # 执行历史抽屉安全区与移动端返回按钮、统计/操作分行及正文防横向溢出
    assert "pt-[calc(0.875rem+env(safe-area-inset-top))]" in src
    assert "pb-[calc(1.75rem+env(safe-area-inset-bottom))]" in src
    assert "← 返回" in src
    assert "flex flex-col gap-2 border-b border-gray-100 bg-[#fcfcfd] px-3.5 py-2 md:flex-row md:flex-wrap md:items-center md:gap-x-2.5 md:gap-y-1 md:px-5" in src
    assert "relative min-w-0 max-w-full overflow-x-clip rounded-[10px]" in src
    assert "const historyCardAccent =" in src


def test_mobile_forms_split_on_md_breakpoint():
    """移动端形态统一按 md(768px) 切分，杜绝 640–767px 出现「大触控按钮 + 桌面小按钮」混搭。

    卡片 ⋯ 与三个 Bottom Sheet 都在 <768px 生效，若操作栏/弹窗底栏用的是 sm(640px)，
    断层带里就会出现右上角 32px 大 ⋯（点开抽屉）+ 底部一排 11px 桌面小按钮的撕裂形态。
    """
    src = _read(TASK_CENTER)
    assert "grid gap-1.5 border-t border-gray-100 pt-2.5 md:flex md:items-center md:pt-2" in src
    assert "sm:flex sm:items-center sm:pt-2" not in src
    assert "border-t border-gray-50 md:gap-0 md:space-x-3 md:pt-4" in src
    assert "md:rounded-md md:py-1 md:text-[11px]" in src
    # 一级 Tab 短标签同样按 768px 切换，避免断层带用回长标签把「执行记录」挤出去
    assert '<span class="md:hidden">{{ mobileTabShortLabel(tab.value) }}</span>' in src
    assert '<span class="hidden md:inline">{{ tab.label }}</span>' in src
    # 执行历史抽屉是全屏态（<768px）配 md 内边距
    assert "pt-[calc(0.875rem+env(safe-area-inset-top))] md:px-5 md:pt-4" in src


def test_desktop_visual_and_overflow_no_regression():
    """≥768px 的桌面端不能被移动端优化顺手改掉：圆角/透明边框/overflow 都要有 md 回退。"""
    src = _read(TASK_CENTER)
    # 编辑弹窗「取消」键桌面恢复方角无边框与 hover 色（HEAD 是 px-4 py-2 text-gray-400 hover:text-gray-600）
    assert "md:flex-none md:rounded-none md:border-0 md:py-2 md:text-gray-400 md:hover:text-gray-600" in src
    # 卡片 ⋯ 与暂停键用 border-0 而非 border-transparent，避免 1px 透明边框改变桌面盒尺寸
    assert "md:border-0 md:bg-transparent md:font-normal" in src
    assert "md:rounded-md md:border-0 md:bg-transparent md:py-1" in src
    # 抽屉时间轴移动端禁横滑，桌面恢复 HEAD 的横向滚动
    assert "pt-3.5 md:overflow-x-auto md:px-5" in src
    # 执行日志正文卡只在移动端裁横向溢出
    assert "px-3 py-2.5 md:overflow-x-visible" in src
    # 概览条「展开 ⌄」：移动端贴右、桌面回到紧跟计数（HEAD 行为）
    assert "sm:text-xs ml-auto md:ml-0" in src


def test_mobile_sheet_state_resets_across_breakpoint():
    """跨 768px 分界线要复位浮层状态，否则桌面上会「凭空」冒出展开态的行内 ⋯ 下拉。"""
    src = _read(TASK_CENTER)
    assert "if (window.innerWidth >= 768) {" in src
    assert "mobileTaskFilterSheetOpen.value = false" in src
    assert "mobileHistoryFilterSheetOpen.value = false" in src
    assert "taskMenuId.value = null" in src
