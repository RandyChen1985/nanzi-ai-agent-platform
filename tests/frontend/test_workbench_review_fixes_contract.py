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


def test_embed_web_uses_sandbox_only_for_external_urls():
    embed = _read("components/workbench/WorkbenchEmbedWebWidget.vue")
    assert "allow-popups-to-escape-sandbox" not in embed
    assert "const iframeSandbox = computed" in embed
    assert "isPlatformShare.value" in embed
    assert '? undefined' in embed
    assert '"allow-scripts allow-same-origin allow-forms allow-popups"' in embed
    assert ':sandbox="iframeSandbox"' in embed
    assert 'v-if="failed && !editing && !fullscreenOpen"' in embed


def test_workbench_deep_review_round2_frontend_contracts():
    shared = _read("views/SharedFile.vue")
    assert "dirOpenedFromList" in shared
    assert "返回文件清单" in shared
    assert 'searchParams.delete(\'embed\')' in shared or 'searchParams.delete("embed")' in shared

    catalog = _read("constants/workbenchCatalog.ts")
    assert 'url: "/dashboard/personal?tab=data"' in catalog

    page = _read("views/PersonalWorkbench.vue")
    assert 'path: "/dashboard/personal", query: { tab: "data" }' in page
    assert "extractImportedFocusMinutes" in page
    assert "closeWorkbenchDialogs" in page
    assert ":layout-load-failed=\"layoutLoadFailed\"" in page

    drawer = _read("components/workbench/WorkbenchWidgetConfigDrawer.vue")
    assert "function normalizeBoundedInt(" in drawer
    assert "2048" in drawer

    fav_links = _read("utils/workbenchFavoriteLinks.ts")
    assert "parsed.username || parsed.password" in fav_links

    canvas = _read("components/workbench/WorkbenchCanvas.vue")
    assert "if (!resizeMoved.value)" in canvas
    assert "fixedHeightBodyClass" in canvas

    layout = _read("composables/useWorkbenchLayout.ts")
    assert "const epoch = layoutEpoch" in layout

    multi_kpi = _read("components/workbench/WorkbenchMultiKpiWidget.vue")
    assert "column_stats" in multi_kpi
    assert "snap.row_count ??" not in multi_kpi
    assert "去执行" in multi_kpi

    chart = _read("components/workbench/WorkbenchReportChartWidget.vue")
    assert "rawMax > 0 ? rawMax : 1" in chart

    feed = _read("components/workbench/WorkbenchFeed.vue")
    assert '"digest"' in feed

    tasks = _read("components/workbench/WorkbenchTaskRunnerWidget.vue")
    assert "mine_only: true" in tasks

    kb = _read("components/workbench/WorkbenchKbSearchWidget.vue")
    assert "include_missing: false" in kb

    conn = _read("components/workbench/WorkbenchConnectorHealthWidget.vue")
    assert "node.badge" in conn
    assert "refresh: 1" in conn or "params.refresh = 1" in conn

    memory = _read("components/workbench/WorkbenchMemoryPinWidget.vue")
    assert "function extractErrorMessage(" in memory

    notes = _read("components/workbench/WorkbenchNotesWidget.vue")
    assert "input.checked =" in notes

    inbox = _read("components/workbench/WorkbenchInboxWidget.vue")
    bell = _read("components/PortalNotificationBell.vue")
    assert "nanzi:portal-inbox-changed" in inbox
    assert "nanzi:portal-inbox-changed" in bell
    assert "/api/portal/inbox/unread-count" in inbox

    agents = _read("components/workbench/WorkbenchAgents.vue")
    assert "isPinned(agent.id) ? 'invisible'" in agents
    assert "@keydown.enter.stop" in agents

    ws_recent = _read("components/workbench/WorkbenchWorkspaceRecentWidget.vue")
    assert "copyToClipboard" in ws_recent
    assert "open_file=" in ws_recent

    res_grid = _read("components/workbench/WorkbenchResourceGrid.vue")
    assert "flex h-full min-h-0 flex-col" in res_grid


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


def test_workbench_review_round2_follow_up_fixes():
    # 1. loadSeq += 1 作废在途加载时同步重置 loading.value = false，避免永久骨架屏/转圈
    inbox = _read("components/workbench/WorkbenchInboxWidget.vue")
    assert inbox.count("loadSeq += 1\n    loading.value = false") == 2
    memory = _read("components/workbench/WorkbenchMemoryPinWidget.vue")
    assert "loadSeq += 1\n    loading.value = false" in memory

    # 2. 同页多张收件箱卡片与顶栏铃铛按 instanceId 互相联动且不自循环
    bell = _read("components/PortalNotificationBell.vue")
    assert "workbenchInboxInstanceSeq" in inbox
    assert "detail?.instanceId === instanceId" in inbox
    assert 'detail?.source === "workbench_inbox"' not in inbox
    assert "portalNotificationBellInstanceSeq" in bell
    assert "detail?.instanceId === instanceId" in bell
    assert 'detail?.source === "bell"' not in bell

    # 3. MarkdownNoteWidget 同步拒收防丢稿 & 回滚观测窗口定时清零
    md = _read("components/workbench/WorkbenchMarkdownNoteWidget.vue")
    assert "ROLLBACK_GUARD_WINDOW_MS" in md
    assert "function clearSubmittedTracking()" in md
    assert "void nextTick(() => {" in md
    assert "prevVal === lastSubmittedContent.value" in md
    assert "onBeforeUnmount(() => {" in md

    # 4. SharedFile 嵌入模式进入带 index.html 的子目录或点「打开目录首页」保留返回入口
    shared = _read("views/SharedFile.vue")
    assert 'openDirectorySite(dirEntryPath, true)' in shared
    assert 'v-if="isWorkbenchEmbed && dirMode === \'site\' && (dirOpenedFromList || Boolean(dirPath))"' in shared
    assert "const fromSubdirectory = Boolean(path)" in shared
    assert "@click=\"goDirectory('')\"" in shared

    # 5. 前端 URL 安全守卫对齐后端（3 轮循环解码、渲染层 @ 拦截、非空 share_id）
    url_util = _read("utils/workbenchUrl.ts")
    fav_links = _read("utils/workbenchFavoriteLinks.ts")
    embed = _read("components/workbench/WorkbenchEmbedWebWidget.vue")
    assert "export function decodePathUpToThreeTimes(" in url_util
    assert "export function hasRawAuthorityAtSign(" in url_util
    assert "export const SHARE_ID_RE =" in url_util
    assert "export function isValidShareId(" in url_util
    assert "function decodePercentSequencesLenient(" in url_util
    assert "function hasNonEmptyShareId(" in url_util
    assert "function decodePathUpToThreeTimes(" in fav_links
    assert "function decodePercentSequencesLenient(" in fav_links
    assert "function hasRawAuthorityAtSign(" in fav_links
    assert "function hasNonEmptyShareId(" in fav_links
    assert "hasRawAuthorityAtSign(trimmed)" in embed
    assert "isValidShareId(" in embed
    assert "hasInvalidShareId" in embed

    # 6. WorkbenchCanvas MULTI_SECTION_WIDGET_TYPES 补 attention，且透传 editing 给 markdown_note
    canvas = _read("components/workbench/WorkbenchCanvas.vue")
    multi_section_block = canvas[
        canvas.index("const MULTI_SECTION_WIDGET_TYPES"):canvas.index("function fixedHeightBodyClass")
    ]
    assert '"attention"' in multi_section_block
    md_block = canvas[
        canvas.index("<WorkbenchMarkdownNoteWidget"):canvas.index("<WorkbenchFocusCountdownWidget")
    ]
    assert ':editing="editing"' in md_block

    # 7. 数字解析正则补 ￥/€/£ + 拒绝下划线，以及 stats_truncated 200 行快照截断提示
    types = _read("types/workbench.ts")
    assert "snapshot_row_count?: number" in types
    assert "stats_truncated?: boolean" in types

    kpi = _read("components/workbench/WorkbenchKpiWidget.vue")
    multi_kpi = _read("components/workbench/WorkbenchMultiKpiWidget.vue")
    chart = _read("components/workbench/WorkbenchReportChartWidget.vue")
    for name, src in (("kpi", kpi), ("multi_kpi", multi_kpi), ("chart", chart)):
        assert "/[,¥￥$€£%]/g" in src, name
        assert 'cleaned.includes("_")' in src, name
    assert "snap.stats_truncated === true" in kpi
    assert "行快照" in kpi
    assert "snap.stats_truncated === true" in multi_kpi
    assert "行快照" in multi_kpi

    # 8. 配置抽屉与渲染层/后端对齐：复用 hasRawAuthorityAtSign，并对已有分享 share_id 做格式校验
    drawer = _read("components/workbench/WorkbenchWidgetConfigDrawer.vue")
    assert "hasRawAuthorityAtSign(rawUrl)" in drawer
    assert "isValidShareId(shareId)" in drawer
    assert "rawAuthority.includes" not in drawer

    # 9. AI 聊天生成/保存的文档（ai_artifacts）并入「最近活动 → 产出」，点击直接打开下载链接
    display = _read("utils/workbenchDisplay.ts")
    assert '"artifact"' in display
    assert 'type.includes("artifact")' in display
    assert 'action === "download_artifact"' in display
    feed = _read("components/workbench/WorkbenchFeed.vue")
    assert 'kind === "artifact"' in feed
    assert "artifact: [" in feed
    personal = _read("views/PersonalWorkbench.vue")
    assert "function openArtifactDownload(" in personal
    assert "function openArtifactPreview(" in personal
    assert "resolveGeneratedPreviewPlan(filename)" in personal
    assert 'item.action === "download_artifact"' in personal
    assert "openArtifactPreview(item)" in personal
    assert "<WorkbenchArtifactPreviewModal" in personal
    assert 'artifacts: "AI 产物"' in personal
    assert "resolveGeneratedFileHref(raw)" in personal
    assert "buildArtifactDownloadUrl(url)" in personal
    preview_modal = _read("components/workbench/WorkbenchArtifactPreviewModal.vue")
    assert "openGeneratedFileInCanvas(" in preview_modal
    assert "DocumentViewer" in preview_modal
    assert "buildArtifactDownloadUrl(" in preview_modal
    assert "resolveGeneratedFileHref(" in preview_modal
    # 带相对 css/js 的 HTML 产物：优先目录级签名票据 iframe src，失败回退 srcdoc
    assert "htmlServeUrl" in preview_modal
    assert ':src="htmlServeUrl || undefined"' in preview_modal
    assert ':srcdoc="htmlServeUrl ? undefined : String(previewData.content || \'\')"' in preview_modal
    assert "allow-scripts allow-forms allow-modals allow-popups" in preview_modal
    assert "allow-same-origin" not in preview_modal
    assert "scheduleServeRenewal" in preview_modal
    assert "requestWorkspaceServeTicket({ artifactId })" in preview_modal
    preview_loader = _read("utils/generatedFilePreview.ts")
    assert "extractArtifactId(url)" in preview_loader
    assert "requestWorkspaceServeTicket({ artifactId })" in preview_loader
    assert "serveUrl: serveTicket.entryUrl" in preview_loader
    canvas_composable = _read("composables/chat/useWorkspaceCanvas.ts")
    assert "artifactId?: string" in canvas_composable
    assert "scheduleServeRenewalFor(" in canvas_composable
