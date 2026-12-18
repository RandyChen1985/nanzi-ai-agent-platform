"""方案 B（命令面板式极速选择器，底部预览区已移除）前端行为契约。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MENU = (ROOT / "frontend/src/components/embed/ExpertCascadeMenu.vue").read_text(encoding="utf-8")
CHAT_INPUT = (ROOT / "frontend/src/components/embed/ChatInput.vue").read_text(encoding="utf-8")


def test_smart_delegation_row_stays_visible_across_categories():
    """智能委派作为顶层路由模式，无搜索词时不受当前分类胶囊限制。"""
    block = MENU.split("const shouldShowAutoRow = computed", 1)[1].split("const navigableIds", 1)[0]
    assert "activeCategory" not in block
    assert "if (!q) return true" in block


def test_global_search_searches_across_all_categories_and_highlights_safely():
    """搜索框跨全部分类匹配、无原生双清空键、使用纯分段高亮，且视觉高亮同步切向「全部」。"""
    assert "v-html" not in MENU
    assert 'type="search"' not in MENU
    assert 'inputmode="search"' in MENU
    assert "const highlightParts =" in MENU
    assert "const isGlobalSearchMode = computed(" in MENU
    assert "const highlightedCategory = computed<FilterCategory>(" in MENU
    assert "const pool = activeCategory.value === 'starred' ? starredAgents.value : allOrderedAgents.value" in MENU


def test_keyboard_navigation_guards_ime_external_inputs_and_menu_buttons():
    """键盘流防 Safari IME(229)、不抢外部输入区和内部工具按钮 Enter，且仅独立浮层自动聚焦。"""
    assert "window.addEventListener('keydown', handleKeydown)" in MENU
    assert "window.removeEventListener('keydown', handleKeydown)" in MENU
    assert "e.isComposing || e.keyCode === 229" in MENU
    assert "isEditableOutsideMenu(e.target)" in MENU
    assert "isInteractiveButtonInsideMenu(e.target)" in MENU
    assert "e.key === 'ArrowDown'" in MENU
    assert "e.key === 'ArrowUp'" in MENU
    assert "e.key === 'Enter'" in MENU
    assert "e.key === 'Escape'" in MENU
    assert "if (!props.fullWidth && !props.fillHeight) {" in MENU
    assert "searchInputRef.value?.focus()" in MENU


def test_list_rows_avoid_nested_buttons_and_persist_stars():
    """列表行用 role=menuitem 包裹独立星标 button（避免嵌套 button），星标持久化到 localStorage。"""
    assert 'role="menuitem"' in MENU
    assert '<span\n              role="button"' not in MENU
    assert "nanzi_expert_starred_ids" in MENU
    assert "window.localStorage.getItem(STARRED_STORAGE_KEY)" in MENU
    assert "window.localStorage.setItem(STARRED_STORAGE_KEY" in MENU
    assert "toggleStar" in MENU


def test_bottom_inspector_is_removed_for_a_lean_command_palette():
    """实机反馈后精简为纯命令面板：不再渲染底部预览区，仅为其服务的 computed 一并清理，
    按团成员名搜索依赖的 resolveTeamMemberNames 保留。"""
    assert 'data-testid="expert-inspector"' not in MENU
    assert "focusedInspectorDescription" not in MENU
    assert "focusedResourceChips" not in MENU
    assert "focusedTeamMemberSummary" not in MENU
    assert "focusedTeamMemberNames" not in MENU
    assert "const focusedAgent = computed" not in MENU
    assert "h-[6.5rem]" not in MENU
    # 搜索专家团子成员的能力保留
    assert "resolveTeamMemberNames" in MENU
    assert "team_member_ids" in MENU
    # 预览区移除后列表最小高度恢复 9rem，不再为预览区让位
    assert "min-h-[9rem] max-h-[min(42vh,19rem)]" in MENU


def test_chat_input_capsule_supports_one_click_reset_and_matches_popover_width():
    """已选专家态的底部胶囊提供一键退回智能委派的 × 按钮，且浮层定位宽度对齐 464px。"""
    assert 'aria-label="恢复智能委派"' in CHAT_INPUT
    assert 'title="恢复智能委派"' in CHAT_INPUT
    assert '@click.stop="selectAutoRouting"' in CHAT_INPUT
    assert "bg-teal-500/10 text-teal-700" in CHAT_INPUT
    assert "Math.min(464, window.innerWidth - gutter * 2)" in CHAT_INPUT
