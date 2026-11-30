"""用户管理（方案 A）与角色管理（方案 B）移动端响应式布局契约测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
USERS_VUE = ROOT / "frontend/src/views/Users.vue"
ROLES_VUE = ROOT / "frontend/src/views/Roles.vue"


def test_users_mobile_plan_a_padding_bottom_sheets_and_card_actions():
    src = USERS_VUE.read_text(encoding="utf-8")

    # 移动端补呼吸感内边距、隐藏与系统顶栏重复的大标题
    assert 'class="space-y-4 sm:space-y-5 px-3 py-3 sm:p-0 relative"' in src
    assert 'class="hidden sm:block min-w-0"' in src

    # 筛选 / 顶部更多 / 行内更多：移动端筛选仅留图标防折行，桌面保留 Popover（hidden md:block / !isMobile），移动端走 Bottom Sheet 防左溢出
    assert '<span class="hidden sm:inline">筛选</span>' in src
    assert 'class="hidden md:block absolute right-0 z-30 mt-1.5 w-[min(20rem,calc(100vw-2rem))]' in src
    assert 'v-if="showFilterPanel && isMobile"' in src
    assert 'aria-label="移动端筛选用户"' in src
    assert 'v-if="showMoreMenu && isMobile"' in src
    assert 'v-if="openRowMenuUser && !isMobile"' in src
    assert 'v-if="openRowMenuUser && isMobile"' in src

    # 移动端列表顶部支持全选本页，卡片底部为等宽带字操作栏（编辑 / 密钥 / 更多）
    assert "全选本页 ({{ users.length }})" in src
    assert '@change="toggleSelectAllPage"' in src
    assert "flex divide-x divide-gray-100 border-t border-gray-100 bg-gray-50/50" in src
    assert "<span>编辑</span>" in src
    assert "<span>密钥</span>" in src
    assert "<span>更多</span>" in src

    # 微信绑定 Tab 移动端卡片化且仅展示脱敏字段；移动端用户卡片同步补齐微信徽标
    assert "<!-- 微信绑定移动端卡片视图 -->" in src
    assert "复制完整 OpenID" in src
    assert src.count('v-if="user.wechat_bound"') >= 2

    # Review 加固：防仅删权限账号在 admin 行打开空动作表 + 行菜单互斥关闭筛选面板
    assert "const hasRowMoreActionsFor = (user: any) =>" in src
    assert 'v-if="hasRowMoreActionsFor(user)"' in src
    toggle_row_menu = src.split("const toggleRowMenu = (", 1)[1].split("if (openRowMenuId.value === user.id)", 1)[0]
    assert "showFilterPanel.value = false" in toggle_row_menu


def test_roles_mobile_plan_b_padding_segmented_sort_and_labeled_pills():
    src = ROLES_VUE.read_text(encoding="utf-8")

    # 移动端补呼吸感内边距、隐藏与系统顶栏重复的大标题
    assert 'class="space-y-4 sm:space-y-5 px-3 py-3 sm:p-0"' in src
    assert 'class="hidden sm:block min-w-0"' in src

    # 拆除孤立排序白卡，改为轻统计条 + 分段排序胶囊（默认 / 用户数）
    assert "const resetSortToDefault = () => {" in src
    assert '@click="resetSortToDefault"' in src
    assert "共 <strong" in src
    assert "个角色" in src

    # 卡片成员入口带右箭头提示，底部保留左时间右带字轻胶囊操作并保持权限守卫
    assert "<span>{{ role.user_count }} 用户</span>" in src
    assert 'title="编辑角色"' in src
    assert 'title="分配权限"' in src
    assert 'title="分配用户"' in src
    assert 'title="删除角色"' in src
