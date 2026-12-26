"""契约：知识库管理移动端首屏瘦身（方案 B：头部三块合一 + 统计条）。

对应原型：`prototypes/2026-12-06-knowledge-mobile-compact.html`（方案 B）。
需求来源是用户手机截图：红框里的三块头部（Hero 标题卡 60px、当前知识库切换条 52px、
概览头 96px）占掉首屏三成多，承载的却是同一份 `overviewStats` 和同一组动作：

- 「知识库管理」出现两次（Dashboard 顶栏 + Hero 大标题）；
- 「知识库概览」出现两次（切换条 + 概览卡 h2）；
- 库数 / 文档数出现两次（概览头 meta + KPI 四卡）；
- 「新建」出现两次（Hero 的 + 与概览头按钮）。

这组断言锁住「删重复层」的结论，防止有人把哪一块又加回来：

1. 手机端（已连接工作台）Hero 与概览头整块不渲染，只留一条工具条；
   连接中 / 断连由连接空态承担（见 `test_knowledge_connection_empty_state_contract.py`）；
2. KPI 四卡默认收成一行数字条，点开才铺成 2×2（展开状态可记忆）；
3. 「需要关注」在手机上压成一行提到列表之上，桌面端右栏那张卡照旧；
4. 低频动作（同步 / 全平台审计 / 帮助 / 显示指引）收进工具条的「更多」面板；
5. 768px 以上一律保持原样（桌面端零回归）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
KB_PAGE = ROOT / "frontend/src/views/KnowledgeBaseManagement.vue"


def _source() -> str:
    return KB_PAGE.read_text(encoding="utf-8")


def _block(start_marker: str, end_marker: str, source: str | None = None) -> str:
    src = source if source is not None else _source()
    start = src.index(start_marker)
    return src[start : src.index(end_marker, start)]


def test_phone_hero_and_overview_head_are_not_rendered():
    """两块头部在手机上整块不渲染——不是压缩，是不画。"""
    src = _source()

    # Hero：手机端不渲染，靠 v-if 关掉；折叠态不再需要 max-md 横排特例
    hero = _block("<!-- Header Section -->", "<!-- 知识库 5 步全流程指引横幅 -->", src)
    assert 'v-if="!isPhone"' in hero
    assert "max-md:flex-row" not in hero

    # 概览头（标题 + 统计行 + 新建/同步按钮）：手机端同样不渲染
    overview = _block("Case 3: 概览（默认态）", "<!-- 一个库都没有：先引导建库，别摆一排 0 -->", src)
    assert 'v-if="!isPhone"' in overview
    assert "知识库概览</h2>" in overview
    # 「从 RAGFlow 同步」留在桌面概览头里（手机上搬到工具条「更多」面板）
    assert "从 RAGFlow 同步" in overview


def test_phone_toolbar_carries_title_switch_and_actions():
    """一条工具条承担原来三块的职责：当前视图 + 切换 / 刷新 / 更多 / 新建。"""
    src = _source()
    bar = _block('class="relative flex items-center gap-2 rounded-2xl border', "<!-- 面板外任意位置收起 -->", src)

    # 切换入口（左半区）
    assert 'aria-label="切换知识库"' in bar
    assert '{{ mobileNavLabel }}' in bar
    assert '{{ mobileNavSub }}' in bar
    assert '@click="navCollapsed = false"' in bar

    # 三个动作（右半区）：刷新带引擎状态小点、更多、新建
    assert 'aria-label="刷新知识库列表"' in bar
    assert 'aria-label="更多知识库操作"' in bar
    assert 'aria-label="新建知识库"' in bar
    assert "engineStatusAriaLabel" in bar
    # 新建只此一处：概览头那份已在手机端随整块一起消失
    assert bar.count("openCreate") == 1


def test_phone_toolbar_more_panel_collects_low_frequency_actions():
    """同步 / 审计 / 帮助 / 显示指引收进「更多」，不再各占一格。"""
    src = _source()
    panel = _block("<!-- 面板外任意位置收起 -->", "<!-- Main Workspace Layout -->", src)

    assert "从 RAGFlow 同步" in panel
    assert "全平台审计" in panel
    assert "知识库设计规范" in panel
    assert "显示流程指引" in panel
    # 面板要有遮挡层：点外面能收起，且不能点穿到下面的列表
    assert 'class="fixed inset-0 z-30"' in panel
    assert '@click="mobileToolbarMenuOpen = false"' in panel
    # 低频动作都要有权限门禁，不能谁都看见
    assert 'v-if="canEdit"' in panel
    assert 'v-if="isAdmin"' in panel


def test_stats_collapse_into_one_row_on_phone():
    """四张 KPI 卡默认收成一行数字条，点开才铺成 2×2。"""
    src = _source()

    # 数字条：四段 + 展开态记忆 + 无障碍状态（取「数字条 + 待办条」这一整段）
    strip = _block("手机端：四张 KPI 卡收成一行数字条", "openFirstOf(overviewTodoSummary.list)", src)
    assert ":aria-label=\"mobileStatsOpen ? '收起数据概览' : '展开数据概览'\"" in strip
    assert 'v-if="isPhone"' in strip
    assert ':aria-expanded="mobileStatsOpen ? \'true\' : \'false\'"' in strip
    assert '@click="toggleMobileStats"' in strip
    for label in ("知识库", "文档", "切片", "引用"):
        assert f">{label}</span>" in strip

    # 四卡只在桌面或手机上展开时渲染
    assert 'v-if="!isPhone || mobileStatsOpen"' in src
    assert "grid grid-cols-2 xl:grid-cols-4 gap-3" in src

    # 展开状态要落盘：手机上手动展开过的用户，下次进来不该又被收起
    assert "const MOBILE_STATS_OPEN_KEY = 'nanzi_knowledge_mobile_stats_open'" in src
    assert "localStorage.setItem(MOBILE_STATS_OPEN_KEY, mobileStatsOpen.value ? '1' : '0')" in src
    # 没存过值落在收起态（与 hero 折叠同一套判据：等于 '1' 才算展开）
    assert "ref(localStorage.getItem(MOBILE_STATS_OPEN_KEY) === '1')" in src


def test_todo_summary_moves_above_list_on_phone_only():
    """「需要关注」是首屏唯一要动手的信息：手机压成一行提前，桌面右栏那张卡保留。"""
    src = _source()

    # 计算属性：三类互斥取值，失联优先
    summary = _block("const overviewTodoSummary = computed(", "/** 空态文案随 tab 变化", src)
    assert "missing.length" in summary
    assert "empty.length" in summary
    assert "unreferenced.length" in summary

    # 手机端一行提示，放在数字条之后、列表之前
    assert ':class="overviewTodoSummary.danger ? ' in src
    assert '@click="openFirstOf(overviewTodoSummary.list)"' in src

    # 桌面端右栏那张卡照旧（手机上不重复渲染第二份）
    assert 'v-if="!isPhone" class="rounded-xl border border-gray-200 p-3.5"' in src


def test_phone_page_gutter_is_tighter():
    """页面纵向间距在手机上收到 12px：剩下的两件事（工具条 / 主卡）之间不该隔 24px。"""
    src = _source()
    assert '<div class="space-y-3 md:space-y-6">' in src


def test_phone_toolbar_subtitle_counts_docs_in_overview():
    """概览态副行补上文档数——概览头那行「N 个知识库 · M 篇文档」在手机上不再渲染。"""
    src = _source()
    sub = _block("const mobileNavSub = computed(", "const recordDatasetVisit", src)
    assert "overviewStats.value.total" in sub
    assert "overviewStats.value.totalDocs" in sub
    assert "listScope.value === null" in sub


def test_desktop_layout_is_untouched():
    """768px 起全部保持原样：Hero、概览头、四卡、右栏卡片都还在。"""
    src = _source()

    # Hero 与概览头只是被 isPhone 关掉，模板本体（含 lg 断点）一字未改
    assert "lg:flex-row lg:items-center lg:gap-4" in src
    assert '<h2 class="text-lg font-bold text-gray-900">知识库概览</h2>' in src
    assert "当前可见范围 <strong class=\"text-gray-700\">{{ overviewStats.total }}</strong> 个知识库" in src
    # 桌面端的新建 / 同步按钮仍在概览头
    assert 'class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary/90 transition-all"' in src
    # 工具条本身带 md:hidden，桌面端不会多出一条
    assert 'bg-white p-1.5 shadow-sm md:hidden' in src
