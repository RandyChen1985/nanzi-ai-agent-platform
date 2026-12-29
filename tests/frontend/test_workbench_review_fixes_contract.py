"""自定义工作台（Workbench）前端深度 Review 修复契约测试。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
FE = ROOT / "frontend/src"


def _read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_personal_state_migrates_anonymous_keys_on_hydration():
    src = _read("composables/useWorkbenchPersonalState.ts")
    assert "function migrateAnonymousPersonalStates()" in src
    assert 'window.addEventListener("nanzi:user-info-updated", migrateAnonymousPersonalStates)' in src


def test_layout_hydration_409_rollback_and_metrics_concurrency():
    src = _read("composables/useWorkbenchLayout.ts")
    assert "if (!prev && next && !lifecycleAbandoned && layoutOwnerId === null)" in src
    assert "let activeReportMetricFetches = 0" in src
    assert "latestReportMetricSeqById" in src
    assert "if (!editing.value && !layoutLoadFailed.value && (layout.value.customized || hadPendingPersist))" in src


def test_dialog_focus_stack_prevents_confirm_modal_hijack():
    focus = _read("components/workbench/useWorkbenchDialogFocus.ts")
    confirm = _read("components/ConfirmModal.vue")
    assert "activeDialogTrapStack" in focus
    assert "export function pushExternalDialogTrap" in focus
    assert "export function popExternalDialogTrap" in focus
    assert "pushExternalDialogTrap(dialogTrapToken)" in confirm
    assert "popExternalDialogTrap(dialogTrapToken)" in confirm


def test_personal_workbench_guards_layout_load_failed_and_tab_shortcuts():
    src = _read("views/PersonalWorkbench.vue")
    assert "function guardLayoutEditableOrToast(): boolean" in src
    assert '@update-widget="handleCanvasUpdateWidget"' in src
    assert 'activeTab.value !== "workbench" || !editing.value || anyWorkbenchDialogOpen()' in src


def test_workbench_canvas_inert_feed_title_and_keyboard_height():
    canvas = _read("components/workbench/WorkbenchCanvas.vue")
    feed = _read("components/workbench/WorkbenchFeed.vue")
    assert ':inert="editing && widget.type !== \'favorites\'"' in canvas
    assert "resizePointerId !== null &&" in canvas
    assert ":title=\"widget.title || '最近活动'\"" in canvas
    assert "title?: string" in feed


def test_url_guard_blocks_control_chars_and_same_site_downgrade():
    url_util = _read("utils/workbenchUrl.ts")
    drawer = _read("components/workbench/WorkbenchWidgetConfigDrawer.vue")
    embed = _read("components/workbench/WorkbenchEmbedWebWidget.vue")
    assert "CONTROL_CHAR_RE" in url_util
    assert "export function isSameSiteNonShareUrl" in url_util
    assert "isSameSiteNonShareUrl" in drawer
    assert "parsed.username || parsed.password" in drawer
    assert "isSameSiteNonShareUrl" in embed
    assert "allow-popups-to-escape-sandbox" not in embed
    assert 'referrerpolicy="no-referrer"' in embed
    assert 'parsed.searchParams.set("embed", "1")' in embed
    assert "恢复预设高度" in drawer


def test_embed_web_allows_downloads_only_for_platform_share():
    embed = _read("components/workbench/WorkbenchEmbedWebWidget.vue")
    assert "allow-popups-to-escape-sandbox" not in embed
    assert "const iframeSandbox = computed(() =>" in embed
    assert "isPlatformShare.value" in embed
    assert '"allow-scripts allow-same-origin allow-forms allow-popups allow-downloads"' in embed
    assert '"allow-scripts allow-same-origin allow-forms allow-popups"' in embed
    assert ':sandbox="iframeSandbox"' in embed


def test_all_workbench_modals_guard_escape_during_ime_composition():
    for rel in (
        "components/workbench/WorkbenchWidgetConfigDrawer.vue",
        "components/workbench/WorkbenchNewViewModal.vue",
        "components/workbench/WorkbenchCatalogDrawer.vue",
        "components/workbench/WorkbenchViewManagerModal.vue",
        "components/workbench/WorkbenchPresetConfirmModal.vue",
        "components/workbench/WorkbenchResetBackupModal.vue",
    ):
        src = _read(rel)
        assert "event.isComposing || event.keyCode === 229" in src, rel


def test_favorites_agents_and_widget_resilience_fixes():
    fav = _read("components/workbench/WorkbenchFavoritesWidget.vue")
    assert "knowledgeAbortController" in fav
    assert "onBeforeUnmount" in fav
    assert "importButtonTitle" in fav

    agents = _read("components/workbench/WorkbenchAgents.vue")
    cleanup = _read("utils/sessionCleanup.ts")
    assert "sharedPinnedIds" in agents
    assert "workbench_pinned_agent_ids:" in cleanup

    metric = _read("components/workbench/WorkbenchMetricAlertWidget.vue")
    task = _read("components/workbench/WorkbenchTaskRunnerWidget.vue")
    assert "runningSubIds" in metric
    assert "runningIds" in task

    kb = _read("components/workbench/WorkbenchKbSearchWidget.vue")
    assert "lastSearchedQuery" in kb
    assert "displayedHits" in kb
    assert "datasetsError" in kb

    focus = _read("components/workbench/WorkbenchFocusCountdownWidget.vue")
    assert "rescheduleClockTimer" in focus
    assert 'return "日期无效"' in focus

    team = _read("components/workbench/WorkbenchTeamRecentWidget.vue")
    assert "loadSeq += 1" in team[team.index("onBeforeUnmount"):]
