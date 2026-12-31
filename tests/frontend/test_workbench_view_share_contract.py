"""工作台视图分享前端契约：API 路径、纯函数与后续组件/页面接入。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend" / "src"


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_share_api_module_targets_all_backend_endpoints():
    source = _read("frontend/src/api/workbenchViewShare.ts")
    for fragment in (
        "/api/portal/workbench/view-shares/targets",
        "/api/portal/workbench/view-shares/preview",
        '"/api/portal/workbench/view-shares"',
        "/api/portal/workbench/view-shares/received",
        "/view-shares/received/${shareId}/accept",
        "/api/portal/workbench/view-shares/sent",
        "/api/portal/workbench/view-shares/summary",
        "export async function fetchWorkbenchShareTargets",
        "export async function previewWorkbenchShareTargets",
        "export async function createWorkbenchViewShare",
        "export async function fetchReceivedWorkbenchShares",
        "export async function fetchSentWorkbenchShares",
        "export async function acceptWorkbenchViewShare",
        "export async function fetchWorkbenchViewShareSummary",
    ):
        assert fragment in source, f"API 模块缺少: {fragment}"
    received_fn = source.split("export async function fetchReceivedWorkbenchShares", 1)[1].split(
        "export async function acceptWorkbenchViewShare", 1
    )[0]
    assert "total: Number(data.total || 0)" in received_fn, "收到列表必须返回全量计数供分页角标使用"


def test_share_api_types_cover_received_snapshot_and_layout_result():
    source = _read("frontend/src/api/workbenchViewShare.ts")
    for fragment in (
        "export type WorkbenchShareTargetType",
        '"user" | "department" | "role"',
        "export interface WorkbenchShareReceivedItem",
        "view: WorkbenchView",
        "saved_view_id: string | null",
        "export interface WorkbenchShareSentItem",
        "recipient_count: number",
        "saved_count: number",
        "pending_count: number",
        "export interface WorkbenchShareAcceptResult",
        "layout: WorkbenchLayoutPayload",
    ):
        assert fragment in source, f"类型契约缺少: {fragment}"


def test_share_utils_keep_same_name_rule_as_backend():
    source = _read("frontend/src/utils/workbenchViewShare.ts")
    assert "export function uniqueSharedViewName" in source
    assert "const base = clean || \"分享的视图\"" in source
    assert "const suffix = ` ${index}`" in source
    assert "candidate.toLowerCase()" in source or "candidate.toLocaleLowerCase()" in source
    assert "export function workbenchShareTargetTypeLabel" in source
    assert "export function workbenchShareStatusLabel" in source
    backend = _read("app/services/workbench_view_share_service.py")
    assert 'suffix_text = f" {suffix}"' in backend
    assert 'raw else "分享的视图"' in backend


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_share_helpers_behaviour_via_node():
    runner = Path(__file__).resolve().parent / "workbench_view_share_helpers.mjs"
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(runner)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench view share helpers" in result.stdout


def test_layout_composable_exposes_guarded_server_layout_adoption():
    source = _read("frontend/src/composables/useWorkbenchLayout.ts")
    assert "const applyServerLayout = (payload: WorkbenchLayoutPayload): boolean => {" in source
    assert "if (editing.value || hasPendingPersist() || enteringEdit.value || saving.value) return false" in source
    assert "if (hasRecoverableDraft.value) return false" in source
    assert "if (!hasCurrentLayoutIdentity()) return false" in source
    assert "const loaded = withNormalizedHeightTracks(payload)" in source
    assert "invalidatePendingLayoutResponses()" in source
    assert "layoutLoadFailed.value = false" in source
    assert "captureSavedLayout()" in source
    assert "void loadReportMetrics()" in source
    assert "applyServerLayout," in source


def test_accept_fallback_reloads_through_guarded_adoption_not_raw_load_layout():
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    assert "const reloadLayoutSafely = async" in layout
    assert "return applyServerLayout(candidate)" in layout
    assert "reloadLayoutSafely," in layout
    handler = page.split("async function handleViewShareAccepted", 1)[1].split(
        "async function handleOpenSharedView", 1
    )[0]
    assert "await loadLayout()" not in handler, (
        "接受后的兜底刷新不能绕过编辑/待保存/草稿保护直接覆盖当前布局"
    )
    assert "reloadLayoutSafely(result.saved_view_id)" in handler


def test_share_guards_track_pending_persist_reactively():
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    assert "const persistTimer = ref<ReturnType<typeof setTimeout> | null>(null)" in layout
    assert "const pendingPersistTasks = ref(0)" in layout
    assert (
        "return persistTimer.value !== null || pendingPersistTasks.value > 0" in layout
    )
    assert "hasPendingPersist()" in page


def test_share_dialog_renders_three_target_types_and_uses_server_preview():
    source = _read("frontend/src/components/workbench/WorkbenchViewShareDialog.vue")
    for fragment in (
        'data-testid="workbench-view-share-dialog"',
        "useWorkbenchDialogFocus",
        "fetchWorkbenchShareTargets",
        "previewWorkbenchShareTargets",
        "createWorkbenchViewShare",
        "指定人",
        "部门",
        "角色",
        "已选择",
        "预计送达",
        "部门包含下级部门",
        'maxlength="120"',
        'data-testid="workbench-share-send-button"',
        "仅分享视图布局",
        "requestSeq",
        "@click.self=\"!sending && emit('close')\"",
    ):
        assert fragment in source, f"分享弹窗缺少: {fragment}"
    search_body = source.split("function scheduleSearch()", 1)[1].split(
        "function selectTab", 1
    )[0]
    assert "requestSeq += 1" in search_body, "输入新关键词后必须立即作废尚未返回的旧搜索"


def test_share_center_handles_received_sent_save_and_open():
    source = _read(
        "frontend/src/components/workbench/WorkbenchViewShareCenterModal.vue"
    )
    for fragment in (
        'data-testid="workbench-view-share-center-modal"',
        "useWorkbenchDialogFocus",
        "fetchReceivedWorkbenchShares",
        "fetchSentWorkbenchShares",
        "acceptWorkbenchViewShare",
        "WorkbenchViewShareSaveDialog",
        "saveDisabledReason",
        "收到的分享",
        "我发出的",
        "保存到我的视图",
        "打开我的视图",
        "等待接受",
        "进行中",
        "全部已处理",
        "pending_count",
        "saved_count",
        "retry",
        "loadReceived",
        "loadSent",
        "loadMoreReceived",
        "loadMoreSent",
        "receivedHasMore",
        "sentHasMore",
        "加载更多",
    ):
        assert fragment in source, f"分享中心缺少: {fragment}"


def test_share_center_and_share_dialog_use_the_same_fixed_dialog_size():
    center = _read(
        "frontend/src/components/workbench/WorkbenchViewShareCenterModal.vue"
    )
    dialog = _read("frontend/src/components/workbench/WorkbenchViewShareDialog.vue")
    fixed_size = "flex h-[min(90vh,760px)] w-full max-w-5xl flex-col overflow-hidden"
    assert fixed_size in center, "分享中心必须和分享视图使用同一套固定宽高"
    assert fixed_size in dialog, "分享视图必须保持相同固定宽高，避免两个弹窗大小不一致"
    assert "max-w-4xl" not in center, "分享中心宽度应与分享视图统一为 max-w-5xl"
    assert "max-h-[calc(100vh-24px)]" not in center, (
        "仅限制最大高度会让分享中心随 Tab 内容高度跳动，必须改为固定高度"
    )


def test_save_dialog_names_copy_and_explains_copy_and_permissions():
    source = _read(
        "frontend/src/components/workbench/WorkbenchViewShareSaveDialog.vue"
    )
    for fragment in (
        'data-testid="workbench-view-share-save-dialog"',
        "useWorkbenchDialogFocus",
        "uniqueSharedViewName",
        'maxlength="32"',
        "独立副本",
        "数据按你的权限加载",
        "已有同名视图",
        "保存到我的视图",
        "useWorkbenchDialogFocus",
    ):
        assert fragment in source, f"保存弹窗缺少: {fragment}"


def test_save_dialog_ignores_enter_while_ime_is_composing():
    source = _read(
        "frontend/src/components/workbench/WorkbenchViewShareSaveDialog.vue"
    )
    assert "function handleNameEnter(event: KeyboardEvent)" in source
    assert "if (event.isComposing) return" in source
    assert '@keydown.enter="handleNameEnter"' in source


def test_page_wires_header_entries_center_accept_and_notification_query():
    page = _read("frontend/src/views/PersonalWorkbench.vue")
    for fragment in (
        "WorkbenchViewShareDialog",
        "WorkbenchViewShareCenterModal",
        "fetchWorkbenchViewShareSummary",
        "applyServerLayout",
        'data-testid="workbench-view-share-button"',
        'data-testid="workbench-view-share-center-button"',
        "viewShareDialogOpen",
        "viewShareCenterOpen",
        "viewShareCenterTab",
        "saveSharedViewDisabledReason",
        "route.query.workbench_share",
        "handleViewShareAccepted",
        "handleViewShareSent",
        "loadViewShareSummary",
        "分享中心",
        "分享视图",
    ):
        assert fragment in page, f"工作台页面缺少: {fragment}"
    share_reason = page.split("const shareViewDisabledReason = computed", 1)[1].split(
        "const saveSharedViewDisabledReason", 1
    )[0]
    save_reason = page.split("const saveSharedViewDisabledReason = computed", 1)[1].split(
        "const pendingDeleteViewName", 1
    )[0]
    assert "views.value.length >= WORKBENCH_MAX_VIEWS" not in share_reason, (
        "分享已有视图不占用分享人的视图名额，满 8 个视图不应禁用分享入口"
    )
    assert "hasRecoverableDraft" not in share_reason, (
        "分享发送的是服务端已保存快照，不应因仅接收保存会冲突的本机草稿而禁止分享"
    )
    assert "hasRecoverableDraft" in save_reason
    assert "views.value.length >= WORKBENCH_MAX_VIEWS" in save_reason
    share_button = page.split('data-testid="workbench-view-share-button"', 1)[1].split(
        "</button>", 1
    )[0]
    assert 'shareViewDisabledReason' in share_button


def test_share_components_share_mini_preview_and_target_glyph():
    preview = _read("frontend/src/components/workbench/WorkbenchViewMiniPreview.vue")
    glyph = _read("frontend/src/components/workbench/WorkbenchShareTargetGlyph.vue")
    assert "grid-cols-12" in preview
    assert "gridColumn" in preview
    assert "view.widgets" in preview
    assert "department" in glyph and "role" in glyph and "user" in glyph


def test_notification_bell_routes_workbench_view_share_to_workbench_center():
    source = _read("frontend/src/components/PortalNotificationBell.vue")
    assert "workbench_view_share" in source
    assert "workbench_view_share_result" in source
    assert "视图分享" in source
    assert "isWorkbenchViewShareNotification" in source
    assert "workbench_share" in source
    assert 'path: "/dashboard/workbench"' in source
    notification_body = source.split("const openNotification =", 1)[1].split(
        "const markAllRead", 1
    )[0]
    assert 'meta.target_tab === "sent" ? "sent" : "received"' in notification_body
