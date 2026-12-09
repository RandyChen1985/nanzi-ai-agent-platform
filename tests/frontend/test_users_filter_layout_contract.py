"""用户管理页顶部与列表工具栏分层布局（方案 A）。

背景：
旧版把页面级动作（更多 / 资源审批 / 创建用户）和列表级工具（搜索 / 筛选 / 刷新）
全部塞进同一个 Header，导致 6 个边框控件拥挤、切到「微信绑定」「登录日志」出现
双搜索框，且搜索框因 `order-1` 漏写 `sm:order-none` 错位到「创建用户」右侧。

方案 A 契约：
1. Page Header 只承载跨视图的页面级动作（资源审批胶囊 / 分组更多 / 创建用户），
   lg 以上与标题同一行，切换 Tab 顶栏稳定不跳动；
2. 用户列表的搜索 / 筛选 / 已选条件 Chips / 轻量刷新下沉至列表卡片顶栏，
   勾选行时原地切换为批量操作条；
3. 「更多」下拉按「同步与导入 / 全局策略」清晰分组；
4. 控件区允许横向 `flex-wrap`，窄屏不把页面撑宽。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
USERS = (ROOT / "frontend/src/views/Users.vue").read_text(encoding="utf-8")


def _header() -> str:
    """Header 片段：从 Header 注释到视图切换。"""
    assert "<!-- Header" in USERS, "用户页缺少 Header 注释标记"
    return USERS.split("<!-- Header", 1)[1].split("<!-- 视图切换", 1)[0]


def _list_block() -> str:
    """用户列表视图片段。"""
    assert "用户列表视图" in USERS
    return USERS.split("用户列表视图", 1)[1].split("移动端底部筛选抽屉", 1)[0]


def test_header_only_holds_page_level_actions():
    """顶栏只放页面级动作（资源审批 / 更多 / 创建用户），不混入列表搜索与筛选。"""
    header = _header()

    assert "用户管理" in header
    for action in ("资源审批", "更多", "创建用户"):
        assert action in header, f"Header 缺少页面级动作：{action}"

    # 列表级工具已下沉至各自视图工具栏，避免切 Tab 跳动与双搜索框
    for list_only in ('type="search"', "toggleFilterPanel", 'title="刷新列表"'):
        assert list_only not in header, f"列表级控件 {list_only} 不应滞留在顶栏 Header 中"

    assert "lg:flex-row" in header and "lg:justify-between" in header, (
        "Header 要在 lg 以上横排，标题与动作组同一行"
    )


def test_user_list_embeds_toolbar_with_chips_and_inline_batch_bar():
    """用户列表卡片顶栏内置搜索、筛选、已选条件 Chips 与刷新，并支持勾选原地切批量条。"""
    block = _list_block()

    for token in (
        'type="search"',
        "toggleFilterPanel",
        "activeFilterChips",
        "clearFilterChip",
        'title="刷新列表"',
        "selectedUserIds.length > 0",
        "clearSearchQuery",
    ):
        assert token in block, f"用户列表内嵌工具栏缺少：{token}"


def test_more_menu_is_grouped_into_sync_and_policy():
    """「更多」下拉菜单与移动端抽屉均按「同步与导入 / 全局策略」分组。"""
    assert USERS.count("同步与导入") >= 2
    assert USERS.count("全局策略") >= 2


def test_no_separate_filter_bar_returns():
    """旧的独立筛选条容器不得回归。"""
    assert "<!-- 筛选条" not in USERS


def test_controls_can_wrap_inside_header():
    """顶栏动作组自身允许横向折行：窄屏时在右侧区域内换行，而不是把页面撑宽。"""
    header = _header()
    assert "flex flex-wrap items-center gap-2 sm:gap-2.5" in header

