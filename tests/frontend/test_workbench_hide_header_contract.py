from __future__ import annotations

import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
WORKBENCH = ROOT / "frontend/src/components/workbench"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


STANDARD_WIDGETS = [
    "WorkbenchAccessRequestsWidget.vue",
    "WorkbenchConnectorHealthWidget.vue",
    "WorkbenchEmbedWebWidget.vue",
    "WorkbenchFavoritesWidget.vue",
    "WorkbenchFocusCountdownWidget.vue",
    "WorkbenchInboxWidget.vue",
    "WorkbenchKbSearchWidget.vue",
    "WorkbenchKpiWidget.vue",
    "WorkbenchMarkdownNoteWidget.vue",
    "WorkbenchMemoryPinWidget.vue",
    "WorkbenchMetricAlertWidget.vue",
    "WorkbenchMultiKpiWidget.vue",
    "WorkbenchNotesWidget.vue",
    "WorkbenchQuickAskWidget.vue",
    "WorkbenchQuickLinksWidget.vue",
    "WorkbenchReportChartWidget.vue",
    "WorkbenchScenarioLauncherWidget.vue",
    "WorkbenchTaskRunnerWidget.vue",
    "WorkbenchTeamRecentWidget.vue",
    "WorkbenchTokenQuotaWidget.vue",
    "WorkbenchWorkspaceRecentWidget.vue",
]


def test_workbench_widget_hide_header_type_and_restore_validation():
    types = _read(ROOT / "frontend/src/types/workbench.ts")
    restore = _read(ROOT / "frontend/src/utils/workbenchLayoutRestore.ts")

    assert "hide_header?: boolean" in types
    assert 'typeof widget.hide_header !== "boolean"' in restore
    assert "组件头部显示设置无效" in restore


def test_workbench_settings_expose_hide_header_in_card_appearance_section():
    drawer = _read(WORKBENCH / "WorkbenchWidgetConfigDrawer.vue")

    assert "卡片外观" in drawer
    assert "隐藏卡片头部（标题栏）" in drawer
    assert "只影响当前卡片" in drawer
    assert "编辑态控制条不受影响" in drawer
    assert "隐藏卡片地址副条" in drawer
    assert 'import Switch from "@/components/Switch.vue"' in drawer
    assert ':model-value="draft.hide_header === true"' in drawer
    assert '@update:model-value="setHideHeader"' in drawer
    assert "copy.hide_header = copy.hide_header === true" not in drawer
    assert "if (copy.hide_header !== true) delete copy.hide_header" in drawer
    assert "function setHideHeader(enabled: boolean)" in drawer
    # 新设置必须位于通用标题/宽度区之后、嵌入专属设置之前。
    appearance_index = drawer.index("卡片外观")
    assert appearance_index < drawer.index("嵌入分享网页 / 外部链接", appearance_index)


def test_every_standard_widget_hides_its_own_header_wrapper():
    for name in STANDARD_WIDGETS:
        source = _read(WORKBENCH / name)
        lines = source.splitlines()
        guard_indexes = [i for i, line in enumerate(lines) if 'v-if="!widget.hide_header"' in line]
        assert len(guard_indexes) == 1, f"{name} 必须恰好有一个头部显隐条件"
        guard_index = guard_indexes[0]
        assert any("<h2" in line for line in lines[guard_index : guard_index + 15]), (
            f"{name} 的 hide_header 条件必须包住完整卡头"
        )


def test_aggregate_widgets_and_child_headers_receive_hide_header():
    canvas = _read(WORKBENCH / "WorkbenchCanvas.vue")
    for component in ("WorkbenchAttentionBundle", "WorkbenchFeed", "WorkbenchResourceGrid"):
        found = re.search(rf"<{component}\b[^>]*>", canvas, re.S)
        assert found, f"Canvas 未挂载 {component}"
        assert ':hide-header="widget.hide_header"' in found.group(0), (
            f"{component} 必须接收当前卡片的 hide_header"
        )

    for name in (
        "WorkbenchAttentionBundle.vue",
        "WorkbenchFeed.vue",
        "WorkbenchResourceGrid.vue",
        "WorkbenchAttention.vue",
        "WorkbenchRunning.vue",
        "WorkbenchAgents.vue",
    ):
        source = _read(WORKBENCH / name)
        assert "hideHeader?: boolean" in source, f"{name} 缺少 hideHeader prop 类型"
        assert 'v-if="!hideHeader"' in source, f"{name} 卡头未绑定 hideHeader"

    bundle = _read(WORKBENCH / "WorkbenchAttentionBundle.vue")
    assert bundle.count(':hide-header="hideHeader"') == 2
    assert bundle.count('v-if="!hideHeader"') == 1

    quick_ask = _read(WORKBENCH / "WorkbenchQuickAskWidget.vue")
    agents = re.search(r"<WorkbenchAgents\b[^>]*>", quick_ask, re.S)
    assert agents and ':hide-header="widget.hide_header"' in agents.group(0)

    feed = _read(WORKBENCH / "WorkbenchFeed.vue")
    assert "WorkbenchSectionHeader" in feed
    assert feed.index('v-if="!hideHeader"') < feed.index("WorkbenchSectionHeader")


def test_hiding_header_keeps_edit_affordance_and_top_spacing():
    canvas = _read(WORKBENCH / "WorkbenchCanvas.vue")
    assert 'data-testid="workbench-card-header-hidden-chip"' in canvas
    assert "头部已隐藏" in canvas
    assert "v-if=\"widget.hide_header\"" in canvas

    kpi = _read(WORKBENCH / "WorkbenchKpiWidget.vue")
    assert ":class=\"widget.hide_header ? 'pt-3' : ''\"" in kpi
    for name in ("WorkbenchNotesWidget.vue", "WorkbenchQuickLinksWidget.vue"):
        assert ":class=\"widget.hide_header ? 'pt-3' : 'pt-1'\"" in _read(WORKBENCH / name)


def test_widgets_whose_header_holds_content_controls_keep_them_reachable():
    workspace = _read(WORKBENCH / "WorkbenchWorkspaceRecentWidget.vue")
    assert 'data-testid="workspace-content-tabs-fallback"' in workspace
    assert 'v-if="widget.hide_header"' in workspace
    assert "我的分享" in workspace and "工作区文件" in workspace

    markdown = _read(WORKBENCH / "WorkbenchMarkdownNoteWidget.vue")
    assert "if (hidden && isEditing.value) toggleEdit()" in markdown
    assert "点击「编辑」写下看板公告、项目说明或常用 Prompt 模板" in markdown
    assert "恢复头部后编辑" not in markdown
    assert 'data-testid="markdown-hidden-header-edit-button"' in markdown
    assert 'data-testid="markdown-hidden-header-save-button"' in markdown
    assert "sm:opacity-0" not in markdown
    assert "sm:group-hover/md:opacity-100" not in markdown
    assert 'v-if="widget.hide_header && !isEditing"' in markdown

    embed = _read(WORKBENCH / "WorkbenchEmbedWebWidget.vue")
    assert 'data-testid="embed-hidden-header-actions"' in embed
    assert 'data-testid="embed-hidden-header-floating-actions"' in embed
    floating = re.search(
        r'<div[^>]*data-testid="embed-hidden-header-floating-actions"[^>]*>', embed, re.S
    )
    assert floating, "嵌入组件缺少隐藏头浮标"
    floating_tag = floating.group(0)
    assert "opacity-10" in floating_tag
    assert "hover:opacity-100" in floating_tag
    assert "focus-within:opacity-100" in floating_tag

    agents = _read(WORKBENCH / "WorkbenchAgents.vue")
    assert "first:border-t-0" in agents

    multi_kpi = _read(WORKBENCH / "WorkbenchMultiKpiWidget.vue")
    assert 'props.widget.hide_header ? "请进入编辑模式配置" : "点击右上角配置"' in multi_kpi


def test_hidden_header_keeps_content_navigation_entries_in_body():
    report = _read(WORKBENCH / "WorkbenchReportChartWidget.vue")
    assert 'data-testid="report-chart-content-open-report"' in report
    assert 'v-if="widget.hide_header && reportId"' in report
    assert "详情 →" in report

    attention = _read(WORKBENCH / "WorkbenchAttention.vue")
    assert 'data-testid="attention-content-view-all"' in attention
    assert 'v-if="hideHeader && sortedItems.length"' in attention
    assert "全部任务 →" in attention

    agents = _read(WORKBENCH / "WorkbenchAgents.vue")
    assert 'data-testid="agents-content-view-all"' in agents
    assert 'v-if="hideHeader && sortedAgents.length"' in agents
    assert "全部助手 →" in agents


def test_workbench_modals_manage_focus_trap_scroll_and_restore():
    helper = _read(WORKBENCH / "useWorkbenchDialogFocus.ts")
    assert "export function useWorkbenchDialogFocus" in helper
    assert "document.addEventListener(\"keydown\", handleKeydown)" in helper
    assert 'event.key !== "Tab"' in helper
    assert "lockBodyScroll()" in helper and "unlockBodyScroll()" in helper
    assert "returnFocus" in helper and "target.isConnected" in helper

    for name in (
        "WorkbenchViewManagerModal.vue",
        "WorkbenchResetBackupModal.vue",
        "WorkbenchPresetConfirmModal.vue",
    ):
        source = _read(WORKBENCH / name)
        assert "useWorkbenchDialogFocus" in source, f"{name} 缺少弹窗焦点管理"
        assert 'ref="dialogRef"' in source, f"{name} 缺少弹窗容器 ref"
        assert 'tabindex="-1"' in source, f"{name} 弹窗容器不可被程序聚焦"
        assert "visible: () => props.visible" in source
        assert "dialog: dialogRef" in source

    access = _read(WORKBENCH / "WorkbenchAccessRequestsWidget.vue")
    assert "useWorkbenchDialogFocus" in access
    assert 'ref="decisionDialogRef"' in access and 'ref="decisionCancelRef"' in access
    assert 'tabindex="-1"' in access
    assert "visible: () => Boolean(decision.value)" in access
    assert 'decision.value?.action === "reject" ? rejectInput.value : decisionCancelRef.value' in access


def test_view_modals_default_can_create_view_to_true():
    for name in (
        "WorkbenchViewManagerModal.vue",
        "WorkbenchPresetConfirmModal.vue",
    ):
        source = _read(WORKBENCH / name)
        assert "withDefaults(" in source, f"{name} 必须显式声明 Boolean prop 默认值"
        assert "canCreateView?: boolean" in source
        assert "canCreateView: true" in source, f"{name} 的 canCreateView 缺省值必须为 true"


def test_top_bar_refresh_signal_propagates_to_self_fetching_widgets():
    types = _read(ROOT / "frontend/src/types/workbench.ts")
    page = _read(ROOT / "frontend/src/views/PersonalWorkbench.vue")

    assert "WORKBENCH_REFRESH_TOKEN_KEY" in types
    assert "provide(WORKBENCH_REFRESH_TOKEN_KEY" in page
    assert "workbenchRefreshToken.value += 1" in page

    for name in (
        "WorkbenchAccessRequestsWidget.vue",
        "WorkbenchFavoritesWidget.vue",
        "WorkbenchTeamRecentWidget.vue",
        "WorkbenchWorkspaceRecentWidget.vue",
        "WorkbenchMemoryPinWidget.vue",
        "WorkbenchInboxWidget.vue",
        "WorkbenchKbSearchWidget.vue",
        "WorkbenchConnectorHealthWidget.vue",
        "WorkbenchTokenQuotaWidget.vue",
        "WorkbenchMetricAlertWidget.vue",
        "WorkbenchTaskRunnerWidget.vue",
        "WorkbenchScenarioLauncherWidget.vue",
    ):
        source = _read(WORKBENCH / name)
        assert "inject(WORKBENCH_REFRESH_TOKEN_KEY" in source, f"{name} 必须订阅顶栏刷新信号"

    # 收件箱与个人记忆卡片必须防并发乱序，且收件箱失败时保留旧列表
    inbox = _read(WORKBENCH / "WorkbenchInboxWidget.vue")
    assert "let loadSeq = 0" in inbox
    assert "if (seq !== loadSeq) return" in inbox
    assert "onBeforeUnmount(() => {" in inbox
    assert "items.value = []" not in inbox.split("catch", 1)[1].split("finally", 1)[0]
    assert "errorMsg" in inbox

    memory = _read(WORKBENCH / "WorkbenchMemoryPinWidget.vue")
    assert "let loadSeq = 0" in memory
    assert "if (seq !== loadSeq) return" in memory
    assert "onBeforeUnmount(() => {" in memory
