from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]


def test_dashboard_mounts_persistent_notification_bell():
    dashboard = (ROOT / "frontend/src/views/Dashboard.vue").read_text(encoding="utf-8")
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")
    assert "PortalNotificationBell" in dashboard
    assert "/api/portal/inbox/unread-count" in bell
    assert "OPEN_PORTAL_INBOX_EVENT" in bell
    assert "openFromExternal" in bell
    assert "isModalVariant" in bell
    assert '"modal"' in bell
    assert "/api/portal/inbox/read-all" in bell
    assert "全部已读" in bell
    assert "关闭通知" in bell
    assert '@mouseleave="scheduleClose"' not in bell
    assert '@mouseenter="cancelScheduledClose"' not in bell
    assert "scheduleClose" not in bell
    assert "report_id" in bell and "resource_id" in bell


def test_manual_saved_report_runs_follow_notification_policy():
    scheduler = (ROOT / "app/services/ai/scheduler_service.py").read_text(encoding="utf-8")
    endpoint = (ROOT / "app/api/portal/endpoints/saved_reports.py").read_text(encoding="utf-8")
    assert 'trigger_label = "手动触发" if is_manual else "定时触发"' in scheduler
    # 成功通知仍由 notify_on_success 开关控制（无论手动/定时触发）；
    # 现与告警条件命中叠加判定：if subscription.notify_on_success and alert_evaluation.hit:
    assert "if subscription.notify_on_success" in scheduler
    assert "if not is_manual and subscription.notify_on_success" not in scheduler
    assert "_saved_report_subscription_wrapper(row.id, is_manual=True)" in endpoint


def test_notification_bell_uses_visibility_aware_polling_and_manual_refresh():
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")
    recovery = (ROOT / "frontend/src/utils/authRecovery.ts").read_text(encoding="utf-8")

    # 轮询周期由认证感知控制器统一维护；行为由 test_auth_recovery_behavior.py 验证。
    assert "createNotificationPollingController" in bell
    assert "60_000" in recovery
    assert "30_000" in recovery
    assert 'document.addEventListener("visibilitychange"' in bell
    assert 'window.addEventListener("focus"' in bell
    assert "document.hidden" in bell
    assert "refreshNotifications" in bell
    assert 'aria-label="刷新消息"' in bell
    assert "刷新中" in bell


def test_notification_bell_supports_single_delete_and_clear_read_with_confirmation():
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")

    for text in ("删除消息", "清空已读", "确认删除这条消息", "确认清空已读消息", "confirmDeleteNotifications"):
        assert text in bell
    assert 'axios.delete(`/api/portal/inbox/${deleteTarget.value.id}`)' in bell
    assert 'axios.delete("/api/portal/inbox/read")' in bell


def test_notification_header_uses_two_rows_on_narrow_panels():
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")

    assert "notification-header-main" in bell
    assert "notification-header-actions" in bell
    assert "whitespace-nowrap" in bell


def test_notification_panel_stays_in_viewport_on_mobile():
    """窄屏下铃铛偏左，绝对定位宽面板会裁切左侧；需 fixed + 左右边距。"""
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")

    assert "notification-panel fixed left-3 right-3" in bell
    assert "sm:absolute sm:left-auto sm:right-0" in bell
    assert "sm:w-[22rem]" in bell


def test_dashboard_header_and_chat_logs_toolbar_z_index_do_not_cover_notification_panel():
    """Dashboard 顶栏高于主内容区浮层(<=30)且低于全屏抽屉遮罩(z-40)，避免通知下拉被页面工具条/侧抽屉/把手遮挡。"""
    dashboard = (ROOT / "frontend/src/views/Dashboard.vue").read_text(encoding="utf-8")
    chat_logs = (ROOT / "frontend/src/views/ChatLogs.vue").read_text(encoding="utf-8")
    kb = (ROOT / "frontend/src/views/KnowledgeBaseManagement.vue").read_text(encoding="utf-8")
    chat = (ROOT / "frontend/src/views/Chat.vue").read_text(encoding="utf-8")

    assert (
        'class="relative bg-white shadow-sm h-12 flex justify-between items-center px-4 z-[35] border-b border-gray-200 flex-shrink-0"'
        in dashboard
    )
    assert (
        'class="chat-log-no-print relative z-[25] shrink-0 bg-white rounded-xl border border-gray-200/80 shadow-2xs"'
        in chat_logs
    )
    assert "chat-log-no-print relative z-30 shrink-0" not in chat_logs
    assert "fixed bottom-0 right-0 top-12 z-30 " in kb
    assert "fixed bottom-0 right-0 top-12 z-40 " not in kb
    assert "group fixed right-0 top-1/2 z-30 -mt-[22px]" in chat
    assert "group fixed right-0 top-1/2 z-40 -mt-[22px]" not in chat


def test_saved_report_notification_uses_runtime_open_message_without_reinitializing_chat():
    chat = (ROOT / "frontend/src/views/Chat.vue").read_text(encoding="utf-8")
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    host_bridge = (ROOT / "frontend/src/composables/embed/useEmbedHostBridge.ts").read_text(encoding="utf-8")
    drawer = (ROOT / "frontend/src/components/chatbi/DatasetPortalDrawer.vue").read_text(encoding="utf-8")
    menu = (ROOT / "frontend/src/components/chatbi/DatasetCapabilityMenu.vue").read_text(encoding="utf-8")

    assert "widgetReady" in chat
    assert "SAVED_REPORT_OPEN_EVENT" in chat
    assert "createSavedReportOpenMessage" in chat
    assert "sendSavedReportOpenRequest" in chat
    assert "open_request_id" in chat
    assert "useEmbedHostBridge(" in embed
    assert 'case "OPEN_SAVED_REPORT":' in host_bridge
    open_case = host_bridge.split('case "OPEN_SAVED_REPORT":', 1)[1].split("break;", 1)[0]
    assert "initChat" not in open_case
    assert ':focus-saved-report-request="savedReportFocusRequest"' in embed
    assert ':focus-saved-report-request="focusSavedReportRequest"' in drawer
    assert "focusSavedReportRequest?:" in drawer
    assert "focusSavedReportRequest?:" in menu
    assert "props.focusSavedReportRequest?.request_id" in menu
    assert "focusSavedReportTarget" in menu
    assert 'localStorage.getItem("portal_focus_saved_report")' not in menu
    assert ':key="$route.fullPath"' not in chat


def test_mark_read_failure_does_not_block_saved_report_navigation():
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")

    assert "notificationTarget" in bell
    assert "catch (error)" in bell
    assert "console.warn" in bell
    assert "closeNotifications()" in bell
    assert "await router.push(notificationTarget)" in bell
    assert "publishSavedReportOpenRequest" in bell
    assert "createSavedReportOpenRequest" in bell
    assert "open_request_id" in bell


def test_ordinary_notification_opens_markdown_detail_while_saved_report_jumps():
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")

    assert "isSavedReportNotification" in bell
    assert "CanvasMarkdownRenderer" in bell
    assert "detailContent" in bell
    assert "detailItem" in bell
    assert "notification-detail-body" in bell
    assert '<CanvasMarkdownRenderer' in bell
    assert ":content=\"detailContent\"" in bell
    assert "⭐ 固化报表" in bell, "固化报表类通知要带星标，和普通站内消息区分"
    assert "openNotification" in bell
    assert "detailItem.value = item" in bell
    assert "if (!isSavedReportNotification(item)) {\n    closeNotifications();\n  }" in bell
    assert "未读" in bell
    assert "已读" in bell
    assert "applyLocal" in bell


def test_notification_detail_renders_mermaid_and_echarts_via_canvas_markdown():
    """站内消息详情复用画布富文本渲染，支持 mermaid / echarts 代码块。"""
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")
    renderer = (ROOT / "frontend/src/components/embed/CanvasMarkdownRenderer.vue").read_text(encoding="utf-8")

    assert "CanvasMarkdownRenderer" in bell
    assert "MermaidRenderer" in renderer
    assert "VChart" in renderer
    assert "chart|echarts|json" in renderer
    assert "mermaid" in renderer
    assert "graph|flowchart|sequenceDiagram" in renderer


def test_task_notification_routes_non_admin_and_user_mode_to_my_tasks():
    """用户模式或缺少 menu:task_center 的普通用户点任务通知不能跳 /dashboard/tasks 撞守卫。"""
    bell = (ROOT / "frontend/src/components/PortalNotificationBell.vue").read_text(encoding="utf-8")

    assert "resolveTaskCenterRoutePath" in bell
    assert "extractNumericTaskId" in bell
    assert '"/dashboard/my-tasks"' in bell
    assert '"/dashboard/tasks"' in bell
    assert "menu:task_center" in bell
    assert "resolveInitialUiMode" in bell
    assert "getCachedUiModeBlocked" in bell
    assert "useUiMode" in bell
