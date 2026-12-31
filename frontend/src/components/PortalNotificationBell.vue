<script lang="ts">
let portalNotificationBellInstanceSeq = 0;
</script>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRouter } from "vue-router";
import axios from "../utils/axios";
import { isAuthError, isAuthExpired, onAuthExpired, onAuthRestored } from "../utils/authSessionEvents";
import { createNotificationPollingController } from "../utils/authRecovery";
import CanvasMarkdownRenderer from "./embed/CanvasMarkdownRenderer.vue";
import {
  createSavedReportOpenRequest,
  publishSavedReportOpenRequest,
  type SavedReportOpenRequest,
} from "../utils/savedReportOpenProtocol";
import { copyToClipboard } from "../utils/clipboard";
import { OPEN_PORTAL_INBOX_EVENT } from "../constants/personalResources";
import { getCachedUiModeBlocked, resolveInitialUiMode, useUiMode } from "../composables/useUiMode";

const props = withDefaults(defineProps<{
  /** bell：Dashboard 顶栏下拉；modal：EmbedChat 内独立居中弹层（iframe 集成不依赖父页铃铛） */
  variant?: "bell" | "modal";
  /** 是否监听全局打开事件；Embed 内嵌实例应关闭，避免与 Dashboard 铃铛抢事件 */
  listenGlobalEvent?: boolean;
  /**
   * 下拉面板相对按钮的展开方向。
   * 顶栏用 down（默认）；用户模式的侧栏底部空间在下方被视口切掉，得改成向上展开。
   */
  panelPlacement?: "down" | "up";
}>(), {
  variant: "bell",
  listenGlobalEvent: undefined,
  panelPlacement: "down",
});

const emit = defineEmits<{
  (e: "open-saved-report", request: SavedReportOpenRequest): void;
}>();

const router = useRouter();
const {
  uiMode: activeUiMode,
  blockedModes: activeBlockedModes,
  ready: uiModeReady,
} = useUiMode();
const open = ref(false);
const shouldListenGlobalEvent = computed(() =>
  props.listenGlobalEvent ?? props.variant === "bell",
);
const isModalVariant = computed(() => props.variant === "modal");
const loading = ref(false);
const refreshing = ref(false);
const unreadCount = ref(0);
const notifications = ref<any[]>([]);
const deleteMode = ref<"single" | "read" | null>(null);
const deleteTarget = ref<any | null>(null);
const deleting = ref(false);
const deleteError = ref("");
const detailItem = ref<any | null>(null);
let unsubscribeAuthExpired: (() => void) | null = null;
let unsubscribeAuthRestored: (() => void) | null = null;

const isSavedReportNotification = (item: any) => {
  const meta = item?.metadata || {};
  return Boolean(meta.report_id) || item?.resource_type === "saved_report_run";
};

const notificationKindLabel = (item: any) => {
  if (isSavedReportNotification(item)) return "固化报表";
  if (item?.resource_type === "skill_share" || item?.category === "skill_share" || item?.category === "skill_share_result") return "技能分享";
  if (item?.resource_type === "mcp_share" || item?.category === "mcp_share" || item?.category === "mcp_share_result") return "MCP 分享";
  if (item?.resource_type === "workbench_view_share" || item?.category === "workbench_view_share" || item?.category === "workbench_view_share_result") return "视图分享";
  if (item?.resource_type === "agent_share") return "智能体分享";
  if (item?.category === "agent") return "智能体";
  if (item?.category === "saved_report") return "报表";
  if (item?.category === "task_center") return "任务中心";
  // 新分类（resource_access*）覆盖知识库与数据集两类资源；
  // 旧分类（knowledge_access*）保留，历史消息还在库里
  if (item?.category === "resource_access" || item?.category === "knowledge_access")
    return "资源申请";
  if (item?.category === "resource_access_result" || item?.category === "knowledge_access_result")
    return "申请结果";
  if (item?.category === "system_broadcast") return "公告";
  return "系统";
};

const isSkillShareNotification = (item: any) =>
  item?.resource_type === "skill_share" ||
  item?.category === "skill_share" ||
  item?.category === "skill_share_result";

const isMcpShareNotification = (item: any) =>
  item?.resource_type === "mcp_share" ||
  item?.category === "mcp_share" ||
  item?.category === "mcp_share_result";

const isWorkbenchViewShareNotification = (item: any) =>
  item?.resource_type === "workbench_view_share" ||
  item?.category === "workbench_view_share" ||
  item?.category === "workbench_view_share_result";

const isAgentShareNotification = (item: any) =>
  item?.resource_type === "agent_share";

const isTaskCenterNotification = (item: any) =>
  item?.category === "task_center" || item?.resource_type === "scheduled_task";

const resolveTaskCenterRoutePath = (): string => {
  try {
    const raw = localStorage.getItem("user_info");
    const info = raw ? JSON.parse(raw) : null;
    const isAdmin = info?.role === "admin";
    const menus: string[] = Array.isArray(info?.permissions?.menus) ? info.permissions.menus : [];
    const uiMode = uiModeReady.value ? activeUiMode.value : resolveInitialUiMode(info?.role);
    const proBlocked = uiModeReady.value
      ? activeBlockedModes.value.includes("pro")
      : getCachedUiModeBlocked().includes("pro");
    // 用户模式、禁用专业模式或无 menu:task_center 权限的账号走 /dashboard/my-tasks，
    // 避免跳 /dashboard/tasks 被路由守卫拦截弹回首页。
    if (uiMode === "user" || proBlocked) return "/dashboard/my-tasks";
    if (isAdmin || menus.includes("menu:task_center")) return "/dashboard/tasks";
  } catch {
    return "/dashboard/my-tasks";
  }
  return "/dashboard/my-tasks";
};

const extractNumericTaskId = (item: any): string | undefined => {
  const metaTaskId = item?.metadata?.task_id;
  if (metaTaskId !== undefined && metaTaskId !== null && /^\d+$/.test(String(metaTaskId).trim())) {
    return String(metaTaskId).trim();
  }
  // 成功推送的定时任务通知 resource_id 存的是 trace_id（UUID），告警通知才存数字 task_id，
  // 必须校验纯数字，避免把 trace_id 误当 task_id 塞进 URL。
  if (item?.resource_type === "scheduled_task" && item?.resource_id != null) {
    const raw = String(item.resource_id).trim();
    if (/^\d+$/.test(raw)) return raw;
  }
  return undefined;
};

const goToTaskCenter = async () => {
  const targetTaskId = extractNumericTaskId(detailItem.value);
  const path = resolveTaskCenterRoutePath();
  closeDetail();
  closeNotifications();
  const query = targetTaskId ? { task_id: targetTaskId } : undefined;
  await router.push(query ? { path, query } : { path }).catch(() => undefined);
};

const detailContent = computed(() => String(detailItem.value?.content || ""));

const detailCopied = ref(false);
const polling = createNotificationPollingController({
  isModal: () => isModalVariant.value,
  isOpen: () => open.value,
  isHidden: () => document.hidden,
  isAuthExpired,
  onUnreadTick: () => {
    fetchUnreadCount().catch(() => undefined);
  },
  onListTick: () => {
    refreshNotifications(true).catch(() => undefined);
  },
});
const stopAllPolling = polling.stopAll;
const startUnreadPolling = polling.startUnread;
const startListPolling = polling.startList;
const haltPollingForAuthExpired = polling.halt;
const resetPollingForAuthRestored = polling.reset;
const canPoll = polling.canPoll;

const closeNotifications = () => {
  open.value = false;
  // modal 变体只在打开时刷新，关闭后必须确保不残留任何未读轮询定时器
  polling.close();
};

const closeDetail = () => {
  detailItem.value = null;
  detailCopied.value = false;
};

const copyDetailContent = async () => {
  if (!detailItem.value?.content) return;
  const ok = await copyToClipboard(detailItem.value.content);
  if (!ok) {
    console.warn("Failed to copy notification content");
    return;
  }
  detailCopied.value = true;
  setTimeout(() => {
    detailCopied.value = false;
  }, 2000);
};

const fetchUnreadCount = async () => {
  if (!canPoll()) return;
  try {
    const res = await axios.get("/api/portal/inbox/unread-count");
    unreadCount.value = Number(res.data?.data?.count || 0);
  } catch (error) {
    if (isAuthError(error)) {
      haltPollingForAuthExpired();
      return;
    }
    throw error;
  }
};
const fetchNotifications = async (silent = false) => {
  if (!canPoll()) return;
  if (!silent) loading.value = true;
  try {
    const res = await axios.get("/api/portal/inbox", { params: { limit: 30 } });
    notifications.value = res.data?.data || [];
  } catch (error) {
    if (isAuthError(error)) {
      haltPollingForAuthExpired();
      return;
    }
    throw error;
  } finally { if (!silent) loading.value = false; }
};
const refreshNotifications = async (silent = false) => {
  if (refreshing.value || document.hidden || !canPoll()) return;
  refreshing.value = true;
  try {
    await Promise.all([fetchNotifications(silent), fetchUnreadCount()]);
  } finally {
    refreshing.value = false;
  }
};
const refreshWhenActive = () => {
  if (document.hidden || !canPoll()) return;
  if (isModalVariant.value && !open.value) return;
  if (open.value) refreshNotifications(true).catch(() => undefined);
  else fetchUnreadCount().catch(() => undefined);
  if (!isModalVariant.value) startUnreadPolling();
  startListPolling();
};
const handleVisibilityChange = () => {
  if (document.hidden) {
    stopAllPolling();
    return;
  }
  refreshWhenActive();
};
const toggle = async () => {
  open.value = !open.value;
  if (open.value) {
    await refreshNotifications();
    startListPolling();
  } else {
    closeNotifications();
  }
};
const openFromExternal = async () => {
  if (open.value) return;
  open.value = true;
  await refreshNotifications();
  startListPolling();
};
const PORTAL_INBOX_CHANGED_EVENT = "nanzi:portal-inbox-changed";
const instanceId = `bell_${++portalNotificationBellInstanceSeq}`;

const notifyPortalInboxChanged = () => {
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent(PORTAL_INBOX_CHANGED_EVENT, {
      detail: { source: "bell", instanceId },
    }),
  );
};

const handleExternalInboxChanged = (event: Event) => {
  const detail = (event as CustomEvent<{ source?: string; instanceId?: string }>).detail;
  if (detail?.instanceId === instanceId) return;
  if (!canPoll()) return;
  if (open.value) {
    refreshNotifications(true).catch(() => undefined);
  } else if (!isModalVariant.value) {
    fetchUnreadCount().catch(() => undefined);
  }
};

const markItemRead = async (item: any) => {
  if (item.read_at) return;
  const readAt = new Date().toISOString();
  // 先本地标记，保证列表/角标即时反馈；接口失败再回滚
  const applyLocal = (value: string | null) => {
    item.read_at = value;
    const idx = notifications.value.findIndex((n) => n.id === item.id);
    if (idx >= 0) {
      notifications.value[idx] = { ...notifications.value[idx], read_at: value };
    }
    if (detailItem.value?.id === item.id) {
      detailItem.value = { ...detailItem.value, read_at: value };
    }
  };
  applyLocal(readAt);
  unreadCount.value = Math.max(0, unreadCount.value - 1);
  try {
    await axios.post(`/api/portal/inbox/${item.id}/read`);
    notifyPortalInboxChanged();
  } catch (error) {
    console.warn("Failed to mark portal notification as read", error);
    applyLocal(null);
    unreadCount.value += 1;
  }
};
const openNotification = async (item: any) => {
  const meta = item.metadata || {};
  const reportId = meta.report_id || (item.category === "saved_report" || item.resource_type === "saved_report" ? item.resource_id : null);
  const savedReportOpenRequest = isSavedReportNotification(item) && reportId
    ? createSavedReportOpenRequest({ report_id: reportId, run_id: item.resource_id || "" })
    : null;
  const notificationTarget = savedReportOpenRequest
    ? {
        path: "/dashboard/chat",
        query: {
          dataset_portal: "1",
          report_id: savedReportOpenRequest.report_id,
          run_id: savedReportOpenRequest.run_id,
          open_request_id: savedReportOpenRequest.request_id,
        },
      }
    : null;

  await markItemRead(item);

  // 资源访问申请：把审批人/申请人直接送到能动手的地方，别停在一条读完了也做不了事的消息上
  if (item?.category === "resource_access" || item?.category === "knowledge_access") {
    closeNotifications();
    closeDetail();
    await router
      .push({ path: "/dashboard/users", query: { review: "1", request: String(meta.request_id || "") } })
      .catch(() => undefined);
    return;
  }
  if (
    item?.category === "resource_access_result" ||
    item?.category === "knowledge_access_result"
  ) {
    closeNotifications();
    closeDetail();
    await router
      .push({ path: "/dashboard/personal", query: { tab: "permissions", subtab: "requests" } })
      .catch(() => undefined);
    return;
  }

  // 技能分享：直接落到「我的技能」的对应二级页，而不是弹一个只能看不能操作的详情
  if (isSkillShareNotification(item)) {
    const targetTab = meta.target_tab === "sent" ? "sent" : "received";
    closeNotifications();
    closeDetail();
    await router
      .push({ path: "/dashboard/personal", query: { tab: "skills", skills_tab: targetTab } })
      .catch(() => undefined);
    return;
  }

  // 智能体分享：落到智能体中心的「分享给我 / 我分享的」视图。
  // 之前只发标题正文，接收方点了不知道去哪儿，等于没通知。
  if (isAgentShareNotification(item)) {
    const targetTab = meta.open_tab === "sent" ? "sent" : "received";
    closeNotifications();
    closeDetail();
    await router
      .push({ path: "/dashboard/agent-management", query: { agents_tab: targetTab } })
      .catch(() => undefined);
    return;
  }

  // MCP 分享：同样落到「我的 MCP」的对应二级页
  if (isMcpShareNotification(item)) {
    const targetTab = meta.target_tab === "sent" ? "sent" : "received";
    closeNotifications();
    closeDetail();
    await router
      .push({ path: "/dashboard/personal", query: { tab: "mcp", mcp_tab: targetTab } })
      .catch(() => undefined);
    return;
  }

  // 工作台视图分享：打开工作台的分享中心，并按通知落点切到收到/我发出的。
  if (isWorkbenchViewShareNotification(item)) {
    const targetTab = meta.target_tab === "sent" ? "sent" : "received";
    closeNotifications();
    closeDetail();
    await router
      .push({ path: "/dashboard/workbench", query: { workbench_share: targetTab } })
      .catch(() => undefined);
    return;
  }

  if (notificationTarget && savedReportOpenRequest) {
    closeNotifications();
    closeDetail();
    if (isModalVariant.value) {
      // Embed 内不跳转父路由，交给宿主打开固化报表
      emit("open-saved-report", savedReportOpenRequest);
      publishSavedReportOpenRequest(savedReportOpenRequest);
      return;
    }
    await router.push(notificationTarget);
    publishSavedReportOpenRequest(savedReportOpenRequest);
    return;
  }

  // 智能体/系统站内消息：打开详情弹窗并自动关闭列表；固化报表消息保持原样
  if (!isSavedReportNotification(item)) {
    closeNotifications();
  }
  detailItem.value = item;
};
const markAllRead = async () => {
  await axios.post("/api/portal/inbox/read-all");
  notifications.value.forEach(item => { if (!item.read_at) item.read_at = new Date().toISOString(); });
  unreadCount.value = 0;
  notifyPortalInboxChanged();
};
const hasReadNotifications = computed(() => notifications.value.some(item => !!item.read_at));
const requestDeleteNotification = (item: any) => {
  deleteMode.value = "single";
  deleteTarget.value = item;
  deleteError.value = "";
};
const requestClearRead = () => {
  if (!hasReadNotifications.value) return;
  deleteMode.value = "read";
  deleteTarget.value = null;
  deleteError.value = "";
};
const closeDeleteConfirm = () => {
  if (deleting.value) return;
  deleteMode.value = null;
  deleteTarget.value = null;
  deleteError.value = "";
};
const confirmDeleteNotifications = async () => {
  if (deleting.value || !deleteMode.value) return;
  deleting.value = true;
  deleteError.value = "";
  try {
    if (deleteMode.value === "read") {
      await axios.delete("/api/portal/inbox/read");
      notifications.value = notifications.value.filter(item => !item.read_at);
      if (detailItem.value?.read_at) closeDetail();
    } else if (deleteTarget.value) {
      await axios.delete(`/api/portal/inbox/${deleteTarget.value.id}`);
      if (!deleteTarget.value.read_at) unreadCount.value = Math.max(0, unreadCount.value - 1);
      notifications.value = notifications.value.filter(item => item.id !== deleteTarget.value.id);
      if (detailItem.value?.id === deleteTarget.value.id) closeDetail();
    }
    notifyPortalInboxChanged();
    closeDeleteConfirm();
  } catch (error: any) {
    deleteError.value = error.response?.data?.detail || "删除消息失败，请稍后重试";
  } finally {
    deleting.value = false;
    if (!deleteError.value) closeDeleteConfirm();
  }
};
const formatDate = (value: string) => value ? new Date(value).toLocaleString("zh-CN") : "";
const previewText = (content: string) =>
  String(content || "")
    .replace(/[#>*`_\-|]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();

onMounted(() => {
  unsubscribeAuthExpired = onAuthExpired(haltPollingForAuthExpired);
  unsubscribeAuthRestored = onAuthRestored(resetPollingForAuthRestored);
  // modal 变体仅在打开时拉取，避免 Embed 欢迎页无意义轮询
  if (!isModalVariant.value && canPoll()) {
    fetchUnreadCount().catch(() => undefined);
    startUnreadPolling();
  }
  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("focus", refreshWhenActive);
  if (shouldListenGlobalEvent.value) {
    window.addEventListener(OPEN_PORTAL_INBOX_EVENT, openFromExternal as EventListener);
  }
  window.addEventListener(PORTAL_INBOX_CHANGED_EVENT, handleExternalInboxChanged);
});
onUnmounted(() => {
  unsubscribeAuthExpired?.();
  unsubscribeAuthExpired = null;
  unsubscribeAuthRestored?.();
  unsubscribeAuthRestored = null;
  stopAllPolling();
  document.removeEventListener("visibilitychange", handleVisibilityChange);
  window.removeEventListener("focus", refreshWhenActive);
  window.removeEventListener(OPEN_PORTAL_INBOX_EVENT, openFromExternal as EventListener);
  window.removeEventListener(PORTAL_INBOX_CHANGED_EVENT, handleExternalInboxChanged);
});

defineExpose({ open: openFromExternal, toggle });
</script>

<template>
  <div :class="[isModalVariant ? 'contents' : 'relative', open && !isModalVariant ? 'z-50' : '']">
    <button
      v-if="!isModalVariant"
      type="button"
      class="relative p-1.5 rounded-lg text-gray-500 hover:bg-gray-100"
      title="站内通知"
      @click="toggle"
    >
      <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 17h5l-1.4-1.4A2 2 0 0118 14.2V11a6 6 0 10-12 0v3.2c0 .5-.2 1-.6 1.4L4 17h5m6 0a3 3 0 01-6 0" /></svg>
      <span v-if="unreadCount" class="absolute -right-1 -top-1 min-w-4 h-4 px-1 rounded-full bg-red-500 text-white text-[9px] font-bold leading-4 text-center">{{ unreadCount > 99 ? '99+' : unreadCount }}</span>
    </button>

    <!-- Dashboard 铃铛：下拉面板 -->
    <div
      v-if="open && !isModalVariant"
      class="notification-panel fixed left-3 right-3 z-50 max-h-[min(28rem,calc(100dvh-5rem))] overflow-hidden rounded-2xl border border-gray-100 bg-white shadow-2xl sm:absolute sm:left-auto sm:right-0 sm:w-[22rem] sm:max-w-[min(22rem,calc(100vw-1.5rem))]"
      :class="panelPlacement === 'up'
        ? 'bottom-[4.25rem] top-auto sm:top-auto sm:bottom-full sm:left-0 sm:right-auto sm:mb-2'
        : 'top-[3.25rem] sm:top-auto sm:mt-2'"
    >
      <div class="border-b border-gray-100">
        <div class="notification-header-main flex items-start justify-between gap-3 px-4 pb-2 pt-3">
          <div class="min-w-0"><h3 class="text-sm font-bold text-gray-800">站内通知</h3><p class="mt-0.5 truncate text-[10px] text-gray-400">报表运行与系统消息</p></div>
          <button type="button" class="shrink-0 rounded-full p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-600" title="关闭通知" aria-label="关闭通知" @click="closeNotifications"><svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg></button>
        </div>
        <div class="notification-header-actions flex items-center gap-1.5 px-3 pb-3 whitespace-nowrap">
          <button type="button" class="inline-flex items-center gap-1 rounded-lg bg-gray-50 px-2.5 py-1.5 text-[11px] font-bold text-gray-500 hover:bg-gray-100 disabled:opacity-50" :disabled="refreshing" title="刷新消息" aria-label="刷新消息" @click="refreshNotifications()"><svg class="h-3.5 w-3.5" :class="refreshing ? 'animate-spin' : ''" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.6m14.8 2A8 8 0 004.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 014.6 13m14.8 2H15" /></svg><span>{{ refreshing ? '刷新中' : '刷新' }}</span></button>
          <button class="rounded-lg bg-primary/5 px-2.5 py-1.5 text-[11px] font-bold text-primary hover:bg-primary/10" @click="markAllRead">全部已读</button>
          <button type="button" class="rounded-lg px-2.5 py-1.5 text-[11px] font-bold text-red-500 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-40" :disabled="!hasReadNotifications" @click="requestClearRead">清空已读</button>
        </div>
      </div>
      <div class="max-h-[28rem] overflow-y-auto">
        <p v-if="loading" class="py-10 text-center text-xs text-gray-400">正在加载...</p>
        <p v-else-if="!notifications.length" class="py-10 text-center text-xs text-gray-400">暂无通知</p>
        <div v-for="item in notifications" v-else :key="item.id" class="group flex border-b border-gray-50 hover:bg-gray-50" :class="!item.read_at ? 'bg-primary/5' : 'bg-white'">
          <button class="min-w-0 flex-1 px-4 py-3 text-left" @click="openNotification(item)">
            <div class="flex gap-2">
              <span
                class="mt-1.5 w-2 h-2 rounded-full shrink-0"
                :class="!item.read_at ? 'bg-primary' : 'bg-gray-200'"
                :title="item.read_at ? '已读' : '未读'"
              ></span>
              <div class="min-w-0">
                <div class="flex items-center gap-1.5 min-w-0">
                  <span
                    class="shrink-0 rounded-full px-1.5 py-0.5 text-[9px] font-bold"
                    :class="isSavedReportNotification(item) ? 'bg-amber-50 text-amber-700 border border-amber-100' : 'bg-slate-100 text-slate-600 border border-slate-200'"
                  >{{ isSavedReportNotification(item) ? '⭐ 固化报表' : notificationKindLabel(item) }}</span>
                  <span
                    v-if="!item.read_at"
                    class="shrink-0 rounded-full bg-primary/10 px-1.5 py-0.5 text-[9px] font-bold text-primary"
                  >未读</span>
                  <p class="truncate text-xs" :class="!item.read_at ? 'font-bold text-gray-800' : 'font-medium text-gray-500'">{{ item.title }}</p>
                </div>
                <p class="text-[11px] mt-1 line-clamp-2" :class="!item.read_at ? 'text-gray-600' : 'text-gray-400'">{{ previewText(item.content) }}</p>
                <p class="text-[10px] text-gray-400 mt-1">{{ formatDate(item.created_at) }}</p>
              </div>
            </div>
          </button>
          <button type="button" class="mr-2 self-center rounded-lg p-2 text-gray-300 opacity-70 transition-all hover:bg-red-50 hover:text-red-500 focus:opacity-100 sm:opacity-0 sm:group-hover:opacity-100" title="删除消息" aria-label="删除消息" @click.stop="requestDeleteNotification(item)"><svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 7h12m-10 0 1 13h6l1-13m-6 0V4h4v3"/></svg></button>
        </div>
      </div>
    </div>

    <!-- EmbedChat 独立弹层：不依赖父页 Dashboard 铃铛 -->
    <teleport to="body">
      <div
        v-if="open && isModalVariant"
        class="fixed inset-0 z-[260] flex items-center justify-center bg-black/30 p-4 backdrop-blur-sm"
        @click.self="closeNotifications"
      >
        <div class="notification-panel flex max-h-[min(36rem,85vh)] w-full max-w-md flex-col overflow-hidden rounded-2xl border border-gray-200/80 bg-white shadow-2xl dark:border-gray-700 dark:bg-gray-800">
          <div class="border-b border-gray-100 dark:border-gray-700">
            <div class="notification-header-main flex items-start justify-between gap-3 px-4 pb-2 pt-3">
              <div class="min-w-0">
                <h3 class="text-sm font-bold text-gray-800 dark:text-gray-100">站内消息</h3>
                <p class="mt-0.5 truncate text-[10px] text-gray-400">报表运行与系统消息</p>
              </div>
              <button type="button" class="shrink-0 rounded-full p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-700" title="关闭通知" aria-label="关闭通知" @click="closeNotifications">
                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg>
              </button>
            </div>
            <div class="notification-header-actions flex items-center gap-1.5 px-3 pb-3 whitespace-nowrap">
              <button type="button" class="inline-flex items-center gap-1 rounded-lg bg-gray-50 px-2.5 py-1.5 text-[11px] font-bold text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:bg-gray-700/50 dark:text-gray-300" :disabled="refreshing" title="刷新消息" aria-label="刷新消息" @click="refreshNotifications()">
                <svg class="h-3.5 w-3.5" :class="refreshing ? 'animate-spin' : ''" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.6m14.8 2A8 8 0 004.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 014.6 13m14.8 2H15" /></svg>
                <span>{{ refreshing ? '刷新中' : '刷新' }}</span>
              </button>
              <button class="rounded-lg bg-primary/5 px-2.5 py-1.5 text-[11px] font-bold text-primary hover:bg-primary/10 dark:bg-primary-dark/30 dark:text-primary-hover" @click="markAllRead">全部已读</button>
              <button type="button" class="rounded-lg px-2.5 py-1.5 text-[11px] font-bold text-red-500 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-40" :disabled="!hasReadNotifications" @click="requestClearRead">清空已读</button>
            </div>
          </div>
          <div class="min-h-0 flex-1 overflow-y-auto">
            <p v-if="loading" class="py-10 text-center text-xs text-gray-400">正在加载...</p>
            <p v-else-if="!notifications.length" class="py-10 text-center text-xs text-gray-400">暂无通知</p>
            <div v-for="item in notifications" v-else :key="item.id" class="group flex border-b border-gray-50 hover:bg-gray-50 dark:border-gray-700/60 dark:hover:bg-gray-700/40" :class="!item.read_at ? 'bg-primary/5 dark:bg-primary-dark/20' : 'bg-white dark:bg-transparent'">
              <button class="min-w-0 flex-1 px-4 py-3 text-left" @click="openNotification(item)">
                <div class="flex gap-2">
                  <span
                    class="mt-1.5 h-2 w-2 shrink-0 rounded-full"
                    :class="!item.read_at ? 'bg-primary' : 'bg-gray-200'"
                    :title="item.read_at ? '已读' : '未读'"
                  ></span>
                  <div class="min-w-0">
                    <div class="flex min-w-0 items-center gap-1.5">
                      <span
                        class="shrink-0 rounded-full px-1.5 py-0.5 text-[9px] font-bold"
                        :class="isSavedReportNotification(item) ? 'border border-amber-100 bg-amber-50 text-amber-700' : 'border border-slate-200 bg-slate-100 text-slate-600'"
                      >{{ isSavedReportNotification(item) ? '⭐ 固化报表' : notificationKindLabel(item) }}</span>
                      <span
                        v-if="!item.read_at"
                        class="shrink-0 rounded-full bg-primary/10 px-1.5 py-0.5 text-[9px] font-bold text-primary"
                      >未读</span>
                      <p class="truncate text-xs" :class="!item.read_at ? 'font-bold text-gray-800 dark:text-gray-100' : 'font-medium text-gray-500'">{{ item.title }}</p>
                    </div>
                    <p class="mt-1 line-clamp-2 text-[11px]" :class="!item.read_at ? 'text-gray-600 dark:text-gray-300' : 'text-gray-400'">{{ previewText(item.content) }}</p>
                    <p class="mt-1 text-[10px] text-gray-400">{{ formatDate(item.created_at) }}</p>
                  </div>
                </div>
              </button>
              <button type="button" class="mr-2 self-center rounded-lg p-2 text-gray-300 opacity-70 transition-all hover:bg-red-50 hover:text-red-500 focus:opacity-100 sm:opacity-0 sm:group-hover:opacity-100" title="删除消息" aria-label="删除消息" @click.stop="requestDeleteNotification(item)">
                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 7h12m-10 0 1 13h6l1-13m-6 0V4h4v3"/></svg>
              </button>
            </div>
          </div>
        </div>
      </div>
    </teleport>

    <teleport to="body">
      <div
        v-if="detailItem"
        class="fixed inset-0 z-[270] flex items-center justify-center bg-black/35 p-4 backdrop-blur-[1px]"
        @click.self="closeDetail"
      >
        <div class="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
          <div class="flex items-start justify-between gap-3 border-b border-gray-100 px-5 py-4">
            <div class="min-w-0">
              <div class="mb-1.5 flex flex-wrap items-center gap-2">
                <span class="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-bold text-slate-600">{{ notificationKindLabel(detailItem) }}</span>
                <span
                  class="rounded-full px-2 py-0.5 text-[10px] font-bold"
                  :class="detailItem.level === 'error' ? 'bg-red-50 text-red-600' : detailItem.level === 'success' ? 'bg-emerald-50 text-emerald-700' : detailItem.level === 'warning' ? 'bg-amber-50 text-amber-700' : 'bg-primary/5 text-primary'"
                >{{ detailItem.level || 'info' }}</span>
              </div>
              <h3 class="text-base font-bold text-gray-800">{{ detailItem.title }}</h3>
              <p class="mt-1 text-[11px] text-gray-400">{{ formatDate(detailItem.created_at) }}</p>
              <!-- 管理员群发的公告：标出发件人，避免和系统自动消息混为一谈 -->
              <p
                v-if="detailItem.metadata?.source === 'admin_broadcast'"
                class="mt-1 text-[11px] font-bold text-gray-500"
              >
                发件人：{{ detailItem.metadata.sender_real_name || detailItem.metadata.sender_user_name || '管理员' }}
              </p>
            </div>
            <div class="flex items-center gap-1.5 shrink-0">
              <button type="button" class="shrink-0 rounded-full p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-600" title="关闭详情" aria-label="关闭详情" @click="closeDetail">
                <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg>
              </button>
            </div>
          </div>
          <div class="notification-detail-body group relative flex-1 overflow-y-auto px-5 py-4">
            <button
              type="button"
              class="absolute top-3 right-5 z-20 flex h-7 w-7 items-center justify-center rounded-lg border border-gray-200 bg-white/90 shadow-sm backdrop-blur-sm transition-all duration-200 opacity-0 group-hover:opacity-100 hover:scale-105 active:scale-95"
              :class="detailCopied ? 'border-emerald-300 bg-emerald-50 text-emerald-600 opacity-100' : 'text-gray-400 hover:border-primary/25 hover:bg-white hover:text-primary'"
              :title="detailCopied ? '已复制到剪贴板' : '复制内容'"
              aria-label="复制消息内容"
              @click="copyDetailContent"
            >
              <svg v-if="detailCopied" class="h-4 w-4 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
              </svg>
              <svg v-else class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" />
              </svg>
            </button>
            <CanvasMarkdownRenderer
              class="notification-detail-markdown text-sm text-gray-700 leading-relaxed"
              :content="detailContent"
            />
          </div>
          <div class="flex justify-end gap-2 border-t border-gray-100 px-5 py-3">
            <button
              v-if="isTaskCenterNotification(detailItem) && !isModalVariant"
              type="button"
              class="rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white hover:bg-primary-dark"
              @click="goToTaskCenter"
            >前往任务中心</button>
            <button type="button" class="rounded-lg border px-3 py-2 text-xs font-bold text-gray-600" @click="closeDetail">关闭</button>
          </div>
        </div>
      </div>
    </teleport>

    <teleport to="body"><div v-if="deleteMode" class="fixed inset-0 z-[280] flex items-center justify-center bg-black/35 p-4 backdrop-blur-[1px]" @click.self="closeDeleteConfirm">
      <div class="w-full max-w-lg rounded-2xl bg-white p-5 shadow-2xl">
        <h3 class="text-sm font-bold text-gray-800">{{ deleteMode === 'read' ? '确认清空已读消息？' : '确认删除这条消息？' }}</h3>
        <p class="mt-2 text-xs leading-relaxed text-gray-500">{{ deleteMode === 'read' ? '所有已读站内消息将被永久删除，未读消息不受影响。' : '只会删除这条站内消息，不会删除关联报表和运行历史。' }}</p>
        <p v-if="deleteTarget" class="mt-2 truncate rounded-lg bg-gray-50 px-3 py-2 text-xs font-bold text-gray-700">{{ deleteTarget.title }}</p>
        <p v-if="deleteError" class="mt-2 text-xs text-red-500">{{ deleteError }}</p>
        <div class="mt-5 flex justify-end gap-2"><button type="button" class="rounded-lg border px-3 py-2 text-xs font-bold text-gray-600 disabled:opacity-50" :disabled="deleting" @click="closeDeleteConfirm">取消</button><button type="button" class="rounded-lg bg-red-600 px-3 py-2 text-xs font-bold text-white disabled:opacity-60" :disabled="deleting" @click="confirmDeleteNotifications">{{ deleting ? '删除中...' : deleteMode === 'read' ? '确认清空' : '确认删除' }}</button></div>
      </div>
    </div></teleport>
  </div>
</template>

<style scoped>
.notification-detail-body :deep(.markdown-body),
.notification-detail-body :deep(.canvas-markdown-renderer) {
  overflow-wrap: break-word;
}
.notification-detail-body :deep(.canvas-markdown-chart) {
  min-height: 280px;
}
.notification-detail-body :deep(.canvas-markdown-chart .echarts),
.notification-detail-body :deep(.canvas-markdown-chart > div) {
  height: 280px !important;
  min-height: 280px;
}
.notification-detail-body :deep(h1),
.notification-detail-body :deep(h2),
.notification-detail-body :deep(h3) {
  font-weight: 800;
  margin: 0.85em 0 0.4em;
  color: #1f2937;
}
.notification-detail-body :deep(h1) { font-size: 1.15rem; }
.notification-detail-body :deep(h2) { font-size: 1.05rem; }
.notification-detail-body :deep(h3) { font-size: 0.95rem; }
.notification-detail-body :deep(p) { margin: 0.45em 0; }
.notification-detail-body :deep(ul),
.notification-detail-body :deep(ol) { padding-left: 1.25em; margin: 0.5em 0; }
.notification-detail-body :deep(li) { margin: 0.25em 0; }
.notification-detail-body :deep(blockquote) {
  margin: 0.6em 0;
  padding: 0.4em 0.75em;
  border-left: 3px solid #93c5fd;
  background: #f8fafc;
  color: #475569;
}
.notification-detail-body :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 0.75em 0;
  font-size: 12px;
}
.notification-detail-body :deep(th),
.notification-detail-body :deep(td) {
  border: 1px solid #e5e7eb;
  padding: 6px 8px;
  text-align: left;
}
.notification-detail-body :deep(th) {
  background: #f8fafc;
  font-weight: 800;
}
.notification-detail-body :deep(pre) {
  overflow-x: auto;
  border-radius: 10px;
  padding: 10px 12px;
  background: #0f172a;
  color: #e2e8f0;
  font-size: 12px;
}
.notification-detail-body :deep(code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
</style>
