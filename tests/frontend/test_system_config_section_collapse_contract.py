"""系统配置 › 参数配置 › 分区折叠契约。

原型里的分区头是可折叠的；系统配置页要提供同样的 +/− 开关：
- 折叠只隐藏当前分区的正文，不影响分组导航和页头工具栏；
- 折叠状态按「分组 + 分区」隔离，不同分组里同名分区不会互相影响；
- 初始展开，不把刚切进来的设置藏起来；
- 快速跳转、搜索结果、可视化说明定位到折叠分区里的参数时，必须自动展开再滚动。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"


def _read() -> str:
    return SYSTEM_CONFIG.read_text(encoding="utf-8")


def _section_loop_block(source: str) -> str:
    start = source.index('v-for="cfgSection in activeSectionsToRender"')
    end = source.index("<!-- 测试：走和工具完全相同的请求路径", start)
    return source[start:end]


def test_section_collapse_state_exists_and_defaults_expanded():
    source = _read()
    assert "const collapsedConfigSections = ref<Set<string>>(new Set())" in source
    assert "const configSectionCollapseKey" in source
    assert "const isConfigSectionCollapsed" in source
    assert "const toggleConfigSectionCollapsed" in source

    key_fn = source.split("const configSectionCollapseKey", 1)[1].split("\n", 1)[0]
    assert "${category}::${sectionId}" in key_fn, "折叠状态必须按分组 + 分区做键"


def test_section_header_has_accessible_collapse_toggle():
    block = _section_loop_block(_read())
    assert "config-section-head" in block, "分区标题行必须标记为折叠时保留的头部"
    assert "{ 'config-section-collapsed': isConfigSectionCollapsed(String(category), cfgSection.id) }" in block
    assert "data-config-section-toggle" in block
    assert ':aria-expanded="!isConfigSectionCollapsed(String(category), cfgSection.id)"' in block
    assert ":title=\"isConfigSectionCollapsed(String(category), cfgSection.id) ? '展开分区' : '折叠分区'\"" in block

    # 必须是原生 button 才能用键盘 Enter / Space 切换；标题行里还可能有 Embedding 的分段按钮。
    before = block[: block.index("data-config-section-toggle")]
    opening = before.rsplit("<", 1)[1]
    assert opening.startswith("button"), "折叠开关必须是原生 button"
    assert "aria-expanded" in block


def test_entire_section_header_is_click_target_and_inner_buttons_do_not_toggle():
    """用户要求直接点分组标题栏即可折叠，+/- 只是视觉提示，不是唯一入口。"""
    block = _section_loop_block(_read())
    header_start = block.index('class="config-section-head')
    header_tag = block[block.rfind("<div", 0, header_start):block.index(">", header_start) + 1]
    assert '@click="toggleConfigSectionCollapsed(String(category), cfgSection.id)"' in header_tag
    assert "cursor-pointer" in header_tag

    # Embedding 来源分段器是标题行内仅有的业务按钮；点它不能顺带折叠分区。
    embed_tabs = block.split('role="tablist"', 1)[1].split("</div>", 1)[0]
    assert embed_tabs.count('@click.stop="switchEmbedSource(') == 2
    tablist_at = block.index('role="tablist"')
    tablist_tag = block[block.rfind("<div", 0, tablist_at):block.index(">", tablist_at) + 1]
    assert "@click.stop" in tablist_tag, "分段器容器内的空白点击也不能冒泡到标题栏折叠"

    # 可访问的 +/- 按钮自己也要 stopPropagation，否则会「按钮一次 + 标题栏冒泡一次」= 切两次。
    toggle_at = block.index("data-config-section-toggle")
    toggle_tag = block[block.rfind("<button", 0, toggle_at):block.index(">", toggle_at) + 1]
    assert '@click.stop="toggleConfigSectionCollapsed(String(category), cfgSection.id)"' in toggle_tag


def test_collapsed_section_hides_body_but_keeps_header():
    source = _read()
    assert "<style scoped>" in source
    assert ".config-section-collapsed > :not(.config-section-head)" in source
    assert "display: none" in source


def test_quick_jump_expands_the_target_section_before_scrolling():
    source = _read()
    block = source.split("const scrollToConfigSection", 1)[1].split(
        "const configQuickFilterElsewhere", 1
    )[0]
    assert "setConfigSectionCollapsed(realizedActiveCategory.value, sectionId, false)" in block
    assert "nextTick" in block
    assert "scrollIntoView" in block


def test_search_and_locate_expand_the_section_containing_the_result():
    source = _read()
    block = source.split("const selectConfigSearchResult", 1)[1].split(
        "const focusConfigSearch", 1
    )[0]
    assert "expandConfigSectionForConfigKey(result.category, result.item.key)" in block
    assert "const expandConfigSectionForConfigKey" in source


def test_system_tour_expands_a_collapsed_section_for_config_steps():
    """重播 / 自动引导里的 config-* 步骤也要先展开承载参数的分区。"""
    source = _read()
    block = source.split("const handleSysTourEnter", 1)[1].split(
        "const handleSysTourMissing", 1
    )[0]
    assert "const configKeyFromSysTourSelector" in source
    assert "expandConfigSectionForConfigKey" in block

    # 隐藏元素的 querySelector 仍会命中；只等节点存在会把引导锚点打在左上角。
    wait_block = source.split("const waitForSysTourAnchor", 1)[1].split(
        "const finishSystemTour", 1
    )[0]
    assert "getClientRects().length > 0" in wait_block
