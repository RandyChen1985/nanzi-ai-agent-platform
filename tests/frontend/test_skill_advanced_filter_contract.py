"""契约：技能工作台的高级筛选与平台技能发布历史入口。

筛选逻辑本身在 `frontend/src/utils/skillFilters.ts` 用行为测试覆盖（见
test_skill_filters_behavior.py）；这里只钉住「视图真的接上了」——按钮位置、
面板可关闭、列表用的是筛选后的集合、平台技能的历史走管理员视角。
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"

pytestmark = pytest.mark.no_infrastructure


def _source() -> str:
    return VIEW.read_text(encoding="utf-8")


def test_filter_button_sits_right_after_the_search_box():
    """筛选按钮紧挨搜索框（用户明确要求的位置），且只给图标 + 条件数角标。"""
    source = _source()
    search_end = source.index('class="w-full rounded-lg border border-gray-300 bg-white py-2.5 pl-9 pr-10')
    filter_button = source.index('title="筛选"')
    sort_group = source.index("const toggleFilterPanel")
    assert search_end < filter_button

    # 按钮内只有图标与角标，没有「筛选」二字
    button_start = source.rindex("<button", 0, filter_button)
    button_end = source.index("</button>", filter_button)
    button_html = source[button_start:button_end]
    assert "筛选" not in button_html.replace('title="筛选"', "").replace('aria-label="筛选"', "")
    assert "activeFilterCount" in source
    assert sort_group > 0


def test_filter_panel_is_teleported_and_closable():
    """面板必须 Teleport 到 body：工具栏是 overflow-x-auto，留在里面会被裁掉。"""
    source = _source()
    assert "<Teleport to=\"body\">" in source
    panel = source[source.index('aria-label="筛选条件"'):]
    assert "advancedFilterGroups" in panel
    # 点遮罩关闭
    assert 'class="fixed inset-0 z-40" @click="filterPanelOpen = false"' in source


def test_advanced_filters_are_scoped_per_tab():
    """平台与个人的条件分开存，切 tab 不互相污染。"""
    source = _source()
    assert "platform: createAdvancedFilters()," in source
    assert "personal: createAdvancedFilters()," in source
    assert "advancedFilters.value[advancedFilterScope.value]" in source


def test_list_renders_the_filtered_collection():
    """三个视图（卡片 / 移动端列表 / 桌面表格）都必须用 displaySkills。"""
    source = _source()
    assert source.count('v-for="skill in displaySkills"') == 3
    assert 'v-for="skill in sortedSkills"' not in source


def test_chips_can_remove_one_condition_and_show_matches():
    source = _source()
    assert "activeFilterChips" in source
    assert "removeAdvancedFilter(chip.key)" in source
    assert "advancedFilterResult.matched" in source
    assert "清除全部" in source


def test_empty_state_distinguishes_filtered_to_nothing():
    source = _source()
    assert 'displaySkills.length === 0 && activeFilterCount > 0' in source
    assert "没有匹配的技能" in source
    assert "清除筛选" in source


def test_platform_skill_history_opens_admin_view():
    """平台技能按 publication_id 走管理员视角；个人技能仍按自己的 skill_id。"""
    source = _source()
    assert "canManagePlatformSkills && !!actionMenu.skill.publication_id" in source
    assert "openPublishedSkillHistory({" in source
    assert "publication_id: skill.publication_id," in source


def test_search_clear_button_replaces_native_cancel():
    source = _source()
    assert 'aria-label="清空搜索"' in source
    assert "::-webkit-search-cancel-button" in source
