from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
NEW_TYPES = ("access_requests", "team_recent", "favorites")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_workbench_next_widget_types_are_wired_everywhere():
    types = _read("frontend/src/types/workbench.ts")
    catalog = _read("frontend/src/constants/workbenchCatalog.ts")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")
    drawer = _read("frontend/src/components/workbench/WorkbenchCatalogDrawer.vue")
    backend = _read("app/services/workbench_layout_service.py")
    modal = _read("frontend/src/components/workbench/WorkbenchNewViewModal.vue")

    for widget_type in NEW_TYPES:
        assert f'"{widget_type}"' in types
        assert f'type: "{widget_type}"' in catalog
        assert f'"{widget_type}"' in backend
        assert f"widget.type === '{widget_type}'" in canvas
        assert f"{widget_type}:" in drawer
        assert widget_type in modal

    assert 'type: "access_requests"' in catalog
    assert 'type: "team_recent"' in catalog
    assert 'type: "favorites"' in catalog
    assert "跳转到团队空间" in _read("frontend/src/components/workbench/WorkbenchTeamRecentWidget.vue")
    assert "加入快捷入口" in _read("frontend/src/components/workbench/WorkbenchFavoritesWidget.vue")


def test_access_requests_widget_uses_admin_gate_and_real_endpoints():
    widget = _read("frontend/src/components/workbench/WorkbenchAccessRequestsWidget.vue")

    assert "useUser" in widget and "isAdmin" in widget
    assert "useToast" in widget
    assert "/api/portal/access-requests/mine" in widget
    assert "/api/portal/access-requests/pending" in widget
    assert "/approve" in widget and "/reject" in widget and "/cancel" in widget
    assert "if (!isAdmin.value)" in widget
    assert "let pendingSeq = 0" in widget and "let mineSeq = 0" in widget
    assert "pendingItems.value = []" in widget and "pendingTotal.value = 0" in widget
    assert 'decision.value.action !== "withdraw"' in widget
    assert "待我审批" in widget and "我提交的" in widget
    assert "通过申请" in widget and "驳回原因" in widget and "撤回申请" in widget
    assert "已驳回，未填写审批意见" in widget


def test_team_recent_widget_calls_aggregate_endpoint_and_allows_navigation():
    widget = _read("frontend/src/components/workbench/WorkbenchTeamRecentWidget.vue")
    workspace = _read("frontend/src/views/WorkspaceManage.vue")

    assert "/api/v1/chat/fs/team-spaces/recent" in widget
    assert "days" in widget and "limit" in widget
    assert "space_id" in widget and "rel_path" in widget and "modified_at" in widget
    assert "truncated" in widget
    assert "params.space_id" in widget and "params.keyword" in widget
    assert "allTotal" in widget
    assert "buildTeamRecentFilePreviewPayload" in widget
    assert "LogFilePreviewModal" in widget and "useReadonlyFilePreview" in widget
    assert 'emit("navigate"' not in widget.split("function openItem", 1)[1].split("function openInWorkspace", 1)[0]
    assert "buildWorkbenchTeamFileUrl" in widget and "function openInWorkspace" in widget
    open_ws = widget.split("function openInWorkspace", 1)[1].split("function openTeamSpace", 1)[0]
    assert "buildWorkbenchTeamFileUrl" in open_ws and 'emit("navigate"' in open_ws
    assert '@click="openItem(item)"' in widget and '@click="openInWorkspace(item)"' in widget
    assert "requestWorkspaceServeTicket" in widget and "serveUrl" in widget
    assert "computeServeRenewalDelay" in widget and "serveExpiresAt" in widget
    assert "SERVE_RENEWAL_MAX_RETRIES" in widget and "SERVE_RENEWAL_MIN_REMAINING_MS" in widget
    assert "open_file" in workspace and "consumeInitialOpenFile" in workspace
    assert "if (route.name !== WORKSPACE_ROUTE_NAME) return" in workspace
    assert "route.query.open_file" in workspace
    assert "loadSeq += 1" in workspace
    assert "async function loadRecent(options: { forceRefresh?: boolean } = {})" in widget
    assert "if (options.forceRefresh) params.refresh = true" in widget
    assert '@click="loadRecent({ forceRefresh: true })"' in widget
    assert "void loadRecent({ forceRefresh: true })" in widget
    assert "/team-spaces/recent" in _read("app/api/v1/endpoints/fs_team.py")


def test_log_preview_modal_uses_signed_directory_iframe_for_html():
    modal = _read("frontend/src/components/chat/LogFilePreviewModal.vue")
    utils = _read("frontend/src/utils/workspaceFilePreview.ts")

    assert "serveUrl?: string" in modal and "serveExpiresAt?: number" in modal
    assert "const isSafeHtmlServeUrl =" in modal
    safe_fn_start = modal.index("const isSafeHtmlServeUrl =")
    safe_fn_block = modal[safe_fn_start : safe_fn_start + 1200]
    assert "decodeURIComponent(pathPart)" in safe_fn_block
    assert "segment === '..'" in safe_fn_block
    assert "decoded.startsWith('/api/')" in safe_fn_block
    assert "new URL(url)" in safe_fn_block
    assert "Boolean(parsed.hostname)" in safe_fn_block
    assert "const htmlServeUrl = computed" in modal
    assert "if (kind === 'html' && htmlServeUrl.value)" in modal
    assert "void verifyServeHtml(seq)" in modal
    assert "const verifyServeHtml = async" in modal
    assert "const serveHtmlResourceKey" in modal
    assert "serveHtmlError" in modal and "previewLoadError" in modal
    assert "@click=\"loadContent\"" in modal
    assert 'v-if="htmlServeUrl && serveHtmlReady"' in modal
    assert '@error="handleServeHtmlFrameError"' in modal
    assert "const canOpenOriginal = computed" in modal
    assert 'v-if="canOpenOriginal"' in modal
    assert "if (htmlServeUrl.value) return htmlServeUrl.value" in modal
    assert ':src="htmlServeUrl"' in modal
    anchor = modal.index(':src="htmlServeUrl"')
    serve_iframe = modal[anchor : anchor + 500]
    assert 'sandbox="allow-scripts allow-forms allow-modals allow-popups"' in serve_iframe
    assert "allow-same-origin" not in serve_iframe
    assert ':srcdoc="isExternalHttpUrl ? undefined : textContent"' in modal

    ticket_fn = utils.split("export async function requestWorkspaceServeTicket", 1)[1]
    assert "path?: string" in ticket_fn
    assert "const ref = String(options.ref || '').trim()" in ticket_fn
    assert "const artifactId = String(options.artifactId || '').trim()" in ticket_fn
    assert "if (!path && !ref && !artifactId) return null" in ticket_fn
    assert "...(ref ? { ref } : {})" in ticket_fn
    assert "...(artifactId ? { artifact_id: artifactId } : {})" in ticket_fn


def test_favorites_widget_aggregates_report_and_knowledge_favorites():
    widget = _read("frontend/src/components/workbench/WorkbenchFavoritesWidget.vue")
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    canvas = _read("frontend/src/components/workbench/WorkbenchCanvas.vue")

    assert "/api/portal/saved-reports" in widget
    assert "/api/portal/ragflow/datasets" in widget
    assert "is_favorite" in widget and "is_favorited" in widget
    assert "/favorite" in widget
    assert "/prefs" in widget
    assert "item.update_time" in widget
    assert "reportFavorites.value.map" in widget
    assert "canImportFavorites" in widget
    assert "pointer-events-auto" in widget
    assert "knowledgeComplete" in widget
    assert "const seenIds = new Set<string>()" in widget
    assert "knowledgeComplete.value" in widget and "Math.max(0, knowledgeTotal.value - 1)" in widget
    assert 'emit("import-favorites"' in widget
    assert '@import-favorites="importFavoriteLinks"' in page
    assert "function importFavoriteLinks" in page
    assert "mergeFavoritesIntoQuickLinks" in page
    assert '@import-favorites="(links) => $emit(\'import-favorites\', links)"' in canvas
    assert "WORKBENCH_MAX_QUICK_LINKS" in page
    assert "本次收藏导入已回退" in page
    assert "保存被拦截，本次收藏导入已回退" in page
    assert "本次收藏导入未回退" in page
    assert "layoutLoadFailed.value" in page
    import_block = page.split("async function importFavoriteLinks(", 1)[1].split(
        "function navigateQuickLink(", 1
    )[0]
    assert "JSON.stringify(linksAfter) === previousQuickLinksJson" in import_block
    assert "const previousQuickLinksJson = JSON.stringify(existingLinks)" in import_block
    assert "const title = rolledBack" in import_block

    remove_knowledge = widget.split("async function removeKnowledge", 1)[1].split(
        "function importFavorites", 1
    )[0]
    assert "knowledgeSeq += 1" not in remove_knowledge
    assert "knowledgeLoading.value = false" not in remove_knowledge
    assert "if (knowledgeLoading.value) knowledgeRemovedDuringLoad.add(item.id)" in remove_knowledge

    remove_report = widget.split("async function removeReport", 1)[1].split(
        "async function removeKnowledge", 1
    )[0]
    assert "reportsSeq += 1" not in remove_report
    assert "reportsLoading.value = false" not in remove_report
    assert "if (reportsLoading.value) reportsRemovedDuringLoad.add(item.id)" in remove_report

    assert "let reportsRemovedDuringLoad = new Set<string>()" in widget
    assert "let knowledgeRemovedDuringLoad = new Set<string>()" in widget
    assert "knowledgeRemovedDuringLoad.has(knowledgeIdOf(item))" in widget
    assert "reportsRemovedDuringLoad.has(String(item?.id || \"\"))" in widget


def test_workbench_widget_config_drawer_supports_next_widget_configs():
    drawer = _read("frontend/src/components/workbench/WorkbenchWidgetConfigDrawer.vue")

    assert "draft.type === 'access_requests'" in drawer
    assert "draft.type === 'team_recent'" in drawer
    assert "draft.type === 'favorites'" in drawer
    assert "days" in drawer
    assert "最多展示条数" in drawer


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_favorite_quick_link_merge_behaviour_via_node():
    runner = Path(__file__).resolve().parent / "workbench_favorite_import.mjs"
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(runner)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench favorite import helpers" in result.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_team_file_preview_helpers_behaviour_via_node():
    runner = Path(__file__).resolve().parent / "workbench_team_links.mjs"
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(runner)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench team preview link helpers" in result.stdout
