"""Contract: EmbedChat ExpertCascadeMenu command-palette categories and always-on global search."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPERT_MENU = ROOT / "frontend/src/components/embed/ExpertCascadeMenu.vue"
TASK_CENTER = ROOT / "frontend/src/views/TaskCenter.vue"


def test_expert_cascade_menu_dual_tabs_and_search_contract():
    content = EXPERT_MENU.read_text(encoding="utf-8")

    # 方案 B：统一分类胶囊状态（全部 / ★ 常用 / 系统 / 自定义 / 专家团）与常驻搜索
    assert "type FilterCategory = 'all' | 'starred' | 'team' | 'system' | 'custom'" in content
    assert "const activeCategory = ref<FilterCategory>('all')" in content
    assert "const expertSearchQuery = ref('')" in content

    # 列表与搜索：常驻搜索框（不再因为 <=5 条隐藏导致高度跳动）
    assert "displayedAgents" in content
    assert "shouldShowAutoRow" in content
    assert 'v-if="showSearchInput"' not in content
    assert 'v-model="expertSearchQuery"' in content
    assert 'placeholder="搜索专家名称、标识、领域或团成员..."' in content

    # 分类胶囊切换入口
    assert "@click.stop=\"switchCategory('all')\"" in content
    assert "@click.stop=\"switchCategory('team')\"" in content
    assert "@click.stop=\"switchCategory('system')\"" in content
    assert "@click.stop=\"switchCategory('custom')\"" in content
    # 胶囊展示顺序：全部 → 系统 → 自定义 → 专家团（★ 常用有星标时紧跟「全部」）
    category_positions = [
        content.index("switchCategory('all')"),
        content.index("switchCategory('system')"),
        content.index("switchCategory('custom')"),
        content.index("switchCategory('team')"),
    ]
    assert category_positions == sorted(category_positions)
    assert content.index("switchCategory('starred')") < content.index("switchCategory('system')")
    assert "全部" in content
    assert "专家团" in content
    assert "系统" in content
    assert "自定义" in content

    # 清空搜索与空状态兜底
    assert "clearSearch" in content
    assert "清空搜索条件" in content


def test_task_center_agent_dropdown_search_contract():
    content = TASK_CENTER.read_text(encoding="utf-8")

    assert "currentAgentTabTotalCount" in content
    assert "showAgentSearchInput" in content
    assert "currentAgentTabTotalCount.value > 5 || !!agentSearchQuery.value.trim()" in content
    assert 'v-if="showAgentSearchInput"' in content
    assert '@click.stop="switchAgentTab(\'system\')"' in content
    assert '@click.stop="switchAgentTab(\'custom\')"' in content
