<script setup lang="ts">
import { useRouter, useRoute } from "vue-router";
import { computed, ref, onMounted, onUnmounted, onErrorCaptured, watch, nextTick } from "vue";
import axios from "../utils/axios";
import { isAuthError, isAuthExpired, onAuthExpired, onAuthRestored } from "../utils/authSessionEvents";
import { createOnlineUsersPollingController } from "../utils/authRecovery";
import Toast from "../components/Toast.vue";
import { useBranding } from "../composables/useBranding";
import { useAppTheme } from "../composables/useAppTheme";
import { persistUserInfo, clearUserSession } from "../utils/userSession";
import { userInitialOf } from "../utils/userInitial";
import { resolvePasswordExpiryNotice, passwordExpiryToastType, type PasswordInfo } from "../utils/passwordExpiry";
import PortalNotificationBell from "../components/PortalNotificationBell.vue";
import ConfirmModal from "../components/ConfirmModal.vue";
import SidebarMenuLink from "../components/menu/SidebarMenuLink.vue";
import { useNavigation, type NavNode } from "../composables/useNavigation";
import UserModeSidebar from "../components/layout/UserModeSidebar.vue";
import AccountMenu from "../components/layout/AccountMenu.vue";
import { useUiMode } from "../composables/useUiMode";
import { collectUserModePaths } from "../constants/userModeMenu";
import {
  clearChunkRecoveryFallback,
  isDynamicImportChunkError,
  onChunkRecoveryFallback,
  recoverFromChunkError,
} from "../utils/chunkLoadRecovery";

const router = useRouter();
const route = useRoute();
const { branding, loadBranding, applyDocumentTitle, resolveRepoUrl } = useBranding();
const { theme, toggleTheme, setTheme } = useAppTheme();
const repoUrl = computed(() => (branding.value.hide_version_link ? "" : resolveRepoUrl()));
const LEFT_SIDEBAR_COLLAPSED_KEY = "embed_left_sidebar_collapsed";
const isDesktopSidebar = () => window.matchMedia("(min-width: 1024px)").matches;
const readLeftSidebarCollapsedCache = () => {
  try {
    return localStorage.getItem(LEFT_SIDEBAR_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
};
// 账号偏好加载前先用本机缓存占位，避免刷新时先展开再收起。
const isCollapsed = ref(isDesktopSidebar() && readLeftSidebarCollapsedCache());
const showMobileSidebar = ref(false);
// 移动端抽屉打开时锁定背景滚动，避免背景跟随滑动
watch(showMobileSidebar, (open) => {
  document.body.style.overflow = open ? "hidden" : "";
});
const dashboardContentRef = ref<HTMLElement | null>(null);
// 断点用 matchMedia 跟踪：只在跨越 1024px 时更新一次，
// 避免拖动窗口时每个 resize 事件都触发侧边栏（20+ 菜单项）重渲染
const desktopMediaQuery = window.matchMedia("(min-width: 1024px)");
const isMobile = ref(!desktopMediaQuery.matches);
/** chat 页（/dashboard/chat）整页只有一个 iframe，挂件自带标题栏与「更多」菜单；
 *  移动端再叠一条平台顶栏就是两条 header 抢同一块屏幕，所以这里默认收起。 */
const isChatRoute = computed(() => route.name === "AIChat");
/** chat 页移动端顶栏是否被唤出：默认 false，只留顶部一条把手可点开 */
const chatChromeOpen = ref(false);
/**
 * 左缘右滑的跟手进度：`-1` 表示"当前没有在拖"，此时侧栏位置完全由
 * `showMobileSidebar` 的 translate-x class 决定；
 * `0~1` 表示正在拖，用内联 transform 覆盖 class，做到"拉多少露多少"。
 * 松手后立刻回到 -1，交给 class 的 300ms 过渡做吸附动画。
 */
const navSwipeProgress = ref(-1);
const sidebarSwipeStyle = computed(() => {
  if (!isMobile.value || navSwipeProgress.value < 0) return undefined;
  const progress = Math.min(1, Math.max(0, navSwipeProgress.value));
  return { transform: `translateX(${(progress - 1) * 100}%)`, transition: "none" };
});
/** 拖动中也要让遮罩跟着变暗，否则侧栏滑出来了背景还是亮的 */
const navScrimStyle = computed(() => {
  if (!isMobile.value || navSwipeProgress.value < 0) return undefined;
  return { opacity: String(Math.min(1, Math.max(0, navSwipeProgress.value))), transition: "none" };
});

/* ── 移动端左缘右滑开侧栏：非 chat 页面共用 ─────────────────────────────────
 * 为什么这里和 Chat.vue 各有一份判定，而不是抽成一个 composable：
 * chat 页整页是 iframe，触摸一落进去就归 iframe 的文档处理，父页收不到，所以那边
 * 必须在 iframe 之上**叠两条透明热区**；而其它页面没有 iframe，触摸本来就在父页，
 * 直接在根容器上监听即可，不必再盖热区、也不会挡内容。两处的差异是触发方式，
 * 判定参数（左缘宽度 / 主轴锁定 / 吸附比例）保持一致，手感才对得上。
 * 桌面端双重隔离：只监听 touch 事件（鼠标拖动不产生），外面还有 isMobile 守卫。
 */
const EDGE_SWIPE_ZONE = 64;     // 左缘起手宽度，与 Chat.vue 的 0–64px 对齐
const EDGE_SWIPE_SLOP = 10;     // 主轴判定死区，避免手指抖动
const EDGE_SWIPE_RATIO = 0.35;  // 拖过侧栏宽度 35% 即吸附展开
const EDGE_SWIPE_WIDTH = 256;   // 侧栏 mobile 宽度 w-64

let edgeStartX = 0;
let edgeStartY = 0;
let edgeActive = false;
let edgeAxisLocked = false;
/**
 * 跟手进度按帧播报：ProMotion / 120Hz 屏上一个 touchmove 序列的触发频率会高于 60Hz，
 * 不去重就会每帧更新两次响应式状态。Chat.vue 那边同一套参数也是这么做的。
 * `edgePendingProgress` 保存最新值，松手判定读它而不是读 `navSwipeProgress`——
 * 后者可能还停在上一帧。
 */
let edgeFrame = 0;
let edgePendingProgress = 0;

const emitEdgeProgress = (progress: number) => {
  edgePendingProgress = progress;
  if (edgeFrame) return;
  edgeFrame = requestAnimationFrame(() => {
    edgeFrame = 0;
    navSwipeProgress.value = edgePendingProgress;
  });
};

/**
 * chat 页交给 Chat.vue 处理（否则热区里的触摸冒泡上来会重复触发）；
 * 侧栏已经打开时也不接管，那时收起靠点遮罩。
 */
const edgeSwipeEnabled = computed(
  () => isMobile.value && !isChatRoute.value && !showMobileSidebar.value,
);

const finishEdgeSwipe = (open: boolean) => {
  edgeActive = false;
  edgeAxisLocked = false;
  // 必须先掐掉排队的帧：否则它会把刚复位的 -1 又顶成拖动中的值，
  // 透明遮罩就会一直挂在页面上（Chat.vue 那边踩过同样的坑）。
  if (edgeFrame) {
    cancelAnimationFrame(edgeFrame);
    edgeFrame = 0;
  }
  edgePendingProgress = 0;
  navSwipeProgress.value = -1;
  showMobileSidebar.value = open;
};

/**
 * 页面上已有浮层盖住时不要接管左缘手势。
 *
 * 不是所有浮层都 Teleport 到 body：知识库的左导航 Sheet 就是页面内的
 * `fixed inset-0 z-[100]` 遮罩（`KnowledgeBaseManagement.vue`），触摸会一路冒泡到本组件。
 * 不挡住的话，用户在抽屉上向左滑会同时把平台侧栏打开——而侧栏 z-50 被抽屉压住看不见，
 * 等抽屉关掉之后侧栏才突然冒出来。
 * 判定依据：命中元素或祖先里有 `position: fixed`（浮层遮罩 / 抽屉面板都满足；
 * 顶栏、内容区都是 relative，不会误判）。
 */
const isCoveredByOverlay = (target: EventTarget | null): boolean => {
  let node = (target instanceof Element ? target : (target as Node | null)?.parentElement) as HTMLElement | null;
  while (node && node !== document.body) {
    if (window.getComputedStyle(node).position === "fixed") return true;
    node = node.parentElement;
  }
  return false;
};

/** 触摸链路内是否存在已经向右滚出的横向滚动容器：用户右滑归位时不应被抢成打开侧栏 */
const isInsideHorizontalScroller = (target: EventTarget | null): boolean => {
  let node = (target instanceof Element ? target : (target as Node | null)?.parentElement) as HTMLElement | null;
  while (node && node !== document.body) {
    if (node.scrollLeft > 0 && node.scrollWidth > node.clientWidth) {
      const overflowX = window.getComputedStyle(node).overflowX;
      if (overflowX === "auto" || overflowX === "scroll") return true;
    }
    node = node.parentElement;
  }
  return false;
};

const onEdgeSwipeStart = (event: TouchEvent) => {
  if (!edgeSwipeEnabled.value) return;
  const touch = event.touches[0];
  if (event.touches.length !== 1 || !touch) return;
  // 只接管左缘起手：页面内部的横滑区域（时间轴、分页）不该被抢
  if (touch.clientX > EDGE_SWIPE_ZONE) return;
  // 有浮层盖着就别接管，见 isCoveredByOverlay 的注释
  if (isCoveredByOverlay(event.target)) return;
  // 横向滚动容器尚未滚回最左端时，右滑先还给容器本身
  if (isInsideHorizontalScroller(event.target)) return;
  edgeStartX = touch.clientX;
  edgeStartY = touch.clientY;
  edgeAxisLocked = false;
  edgeActive = true;
};

const onEdgeSwipeMove = (event: TouchEvent) => {
  if (!edgeActive) return;
  const touch = event.touches[0];
  if (event.touches.length !== 1 || !touch) return;
  const dx = touch.clientX - edgeStartX;
  const dy = touch.clientY - edgeStartY;
  const absDx = Math.abs(dx);
  const absDy = Math.abs(dy);

  if (!edgeAxisLocked) {
    // 死区内先不表态，早期斜抖不能直接判死
    if (absDx < EDGE_SWIPE_SLOP && absDy < EDGE_SWIPE_SLOP) return;
    if (absDy > absDx) {
      // 明确是纵向 → 让给内容滚动，并把跟手进度归零（否则会留下一层透明遮罩）
      finishEdgeSwipe(false);
      return;
    }
    edgeAxisLocked = true;
  }

  if (dx <= 0) {
    emitEdgeProgress(0);
    return;
  }
  // 水平方向已锁定：阻止浏览器把这次滑动当成滚动
  if (event.cancelable) event.preventDefault();
  emitEdgeProgress(Math.min(1, dx / EDGE_SWIPE_WIDTH));
};

const onEdgeSwipeEnd = () => {
  if (!edgeActive) return;
  // 主轴没锁定过 = 只是在左缘点了一下，不改侧栏状态
  if (!edgeAxisLocked) {
    edgeActive = false;
    return;
  }
  // 读 pending 而不是 navSwipeProgress：后者可能还停在上一帧
  finishEdgeSwipe(edgePendingProgress >= EDGE_SWIPE_RATIO);
};

/**
 * 接 Chat.vue 的手势播报（它持有 iframe，手工放热区）。
 * 三个事件：
 *   nanzi-mobile-nav-swipe  { progress }  拖动中逐帧，驱动跟手
 *   nanzi-mobile-nav-end    { open }      松手吸附
 *   nanzi-mobile-topbar-toggle           双击标题栏中间段，开/关顶栏
 */
const handleNavSwipe = (event: Event) => {
  // 桌面端不接受跟手：热区用 lg:hidden 只挂在移动端，这条守卫是防止有人把热区
  // 挪到桌面后，侧栏被内联 transform 锁死。
  if (!isMobile.value) return;
  const progress = Number((event as CustomEvent<{ progress?: number }>).detail?.progress);
  navSwipeProgress.value = Number.isFinite(progress) ? progress : 0;
};
const handleNavEnd = (event: Event) => {
  // 收尾无论如何都要复位：`-1` 是"没有在拖"，遮罩条件与内联 transform 都靠它解除。
  // 不能在这里提前 return，否则进度卡住 = 透明遮罩永久盖住页面。
  const open = Boolean((event as CustomEvent<{ open?: boolean }>).detail?.open);
  navSwipeProgress.value = -1;
  if (isMobile.value) showMobileSidebar.value = open;
};
/** 双击标题栏中间段 = toggle：同一个动作既能开也能关，不需要第二套「收起手势」 */
const handleTopbarToggle = () => {
  chatChromeOpen.value = !chatChromeOpen.value;
};

/**
 * 顶栏唤出后，在顶栏本身上滑也能收起。
 * 只判定 touchend 的纵向位移、不 preventDefault，所以点 ☰ / 通知 / 主题这些按钮不受影响。
 */
let headerTouchStartY = 0;
let headerSwipeArmed = false;
const onHeaderTouchStart = (event: TouchEvent) => {
  const target = event.target instanceof Element ? event.target : (event.target as Node | null)?.parentElement;
  const headerEl = event.currentTarget as HTMLElement | null;
  const touch = event.touches[0];
  // 铃铛通知面板直接渲染在 header 子树内：在通知列表里向上滑翻页不能把整个顶栏连带通知一起关掉
  if (!touch || target?.closest(".notification-panel")) {
    headerSwipeArmed = false;
    return;
  }
  if (headerEl && touch.clientY > headerEl.getBoundingClientRect().bottom + 4) {
    headerSwipeArmed = false;
    return;
  }
  headerTouchStartY = touch.clientY;
  headerSwipeArmed = true;
};
const onHeaderTouchEnd = (event: TouchEvent) => {
  if (!headerSwipeArmed) return;
  headerSwipeArmed = false;
  if (!isMobile.value || !isChatRoute.value) return;
  const dy = (event.changedTouches[0]?.clientY ?? headerTouchStartY) - headerTouchStartY;
  if (dy <= -24) chatChromeOpen.value = false;
};
const showDashboardHeader = computed(
  () => !isMobile.value || !isChatRoute.value || chatChromeOpen.value,
);
/**
 * iOS 顶边锚点在没有平台顶栏时（聊天页默认态）是 iframe 的可见顶部区域，
 * 颜色必须跟随 iframe 当前主题；有平台顶栏时跟随顶栏白色。
 */
const mobileTopEdgeAnchorStyle = computed(() => ({
  backgroundColor:
    !isChatRoute.value || showDashboardHeader.value
      ? "#ffffff"
      : "var(--chat-iframe-top-bg, #ffffff)",
}));
watch(isChatRoute, (inChat) => {
  if (!inChat && typeof document !== "undefined") {
    document.documentElement.style.removeProperty("--chat-iframe-top-bg");
  }
});
const displayVersion = computed(() => {
  const raw = (import.meta.env.VITE_APP_VERSION || "").trim();
  if (!raw || raw.toLowerCase() === "dev build" || raw.toLowerCase() === "dev" || raw.toLowerCase() === "development") {
    return "dev";
  }
  return raw.startsWith("v") || raw.startsWith("V") ? raw : `v${raw}`;
});
const dashboardContentSpacing = computed(() => {
  if (route.name === "AIChat") return "p-0";
  // 个人中心：两边都不再叠加外层水平边距。内容自身的内边距由 PersonalCenter 内部按 Tab
  // 分组设置（普通 Tab 有 px-4 sm:px-6，data/skills/mcp/tasks 全宽无内边距），这里再加
  // 一层只会白吃掉内容宽度——移动端 393px 视口下尤其明显，也与 /embed/personal 口径一致。
  if (route.name === "PersonalCenter") return "p-0";
  // 外链内嵌：内容是要铺满的第三方应用，四周留白会把对方的界面挤成"卡片里的网页"，
  // 也会在窄屏下白吃掉两侧宽度（对方站点常有最小宽度要求）。
  if (route.name === "ExternalMenu") return "p-0";
  if (route.name === "PersonalWorkbench") return "p-0 sm:px-4 sm:pt-2.5 sm:pb-4 md:px-6 md:pt-3 md:pb-6 lg:px-8 lg:pt-3.5 lg:pb-6";
  return "p-0 sm:px-4 sm:pt-2.5 sm:pb-4 md:px-6 md:pt-3 md:pb-6 lg:px-8 lg:pt-3.5 lg:pb-6";
});

const showLogoutDialog = ref(false);
const showOnlineUsersDialog = ref(false);
/** 退出请求进行中：禁用确认按钮，避免连点重复提交 */
const loggingOut = ref(false);
const onlineUserCount = ref(0);

/** 在线用户条目（/api/portal/dashboard/online-users 返回） */
interface OnlineUser {
  user_id: number;
  user_name: string;
  real_name?: string;
  role?: string;
  last_active?: string | number;
}

const onlineUsers = ref<OnlineUser[]>([]);
const onlineUsersLoading = ref(false);
const onlineUsersError = ref(false);

// Toast State
const toast = ref({
  show: false,
  message: "",
  type: "info" as "success" | "error" | "warning" | "info",
  key: 0,
});

const showToast = (
  message: string,
  type: "success" | "error" | "warning" | "info" = "info"
) => {
  toast.value = {
    show: true,
    message,
    type,
    key: toast.value.key + 1,
  };
};

const closeToast = () => {
  toast.value.show = false;
};

const userInfo = ref({
  id: 0,
  user_name: "",
  real_name: "",
  role: "",
  permissions: {},
  created_at: "",
  remark: "",
  // 自定义头像短路径（/auth/me 下发）；为空表示未上传，回退姓名首字。
  avatar_url: "" as string | null,
});

/** 左下角头像简称：中文取后两字、英文取前两字母（规则见 utils/userInitial） */
const sidebarInitial = computed(() =>
  userInitialOf(userInfo.value?.real_name || userInfo.value?.user_name, "US")
);
/**
 * 两个字比单字宽：桌面端 28px 方块里 12px 汉字会贴边，收一档到 11px；
 * 单字保持原字号，视觉重量与旧版一致。
 */
const sidebarInitialClass = computed(() => {
  const twoChars = Array.from(sidebarInitial.value).length > 1;
  if (isMobile.value) return twoChars ? "h-8 w-8 text-xs" : "h-8 w-8 text-sm";
  return twoChars ? "h-7 w-7 text-[11px]" : "h-7 w-7 text-xs";
});
// 落地页已可在「菜单管理」里配置（is_landing），点 Logo 就该回那里；
// 菜单数据还没到位时退回原有口径，避免首屏跳到一个空路由。
const homeRoute = computed(() => {
  // 用户模式的「首页」就是新建任务页：点 logo 回到可以立刻开聊的地方，
  // 而不是绕回工作台再找入口。
  if (isUserMode.value) return "/dashboard/chat";
  return landingPath.value || (userInfo.value.role === 'admin' ? '/dashboard' : '/dashboard/workbench');
});

// 刷新时的会话校验策略：服务重启窗口期（超时/5xx/断网）保留本地会话并退避重试，
// 只有确认是认证类失败（401/403）才清理凭据并回到登录页。
const AUTH_CHECK_RETRY_DELAYS = [1500, 3000];
let authCheckRetryTimer: ReturnType<typeof setTimeout> | null = null;
let authCheckRetryCount = 0;

/** 仅认证类失败才代表登录态失效；网络抖动、上游 5xx、超时都不是登出理由。 */
const isAuthFailure = (error: any) => {
  const status = error?.response?.status;
  // 401 必须走统一的 stale 判定：重新登录后旧会话迟到的 401 不能把新会话清掉再跳登录。
  if (status === 401) return isAuthError(error);
  return status === 403;
};

/** 请求序号：并发触发时丢弃过期响应，避免旧数据覆盖新数据 */
let userInfoSeq = 0;

const fetchUserInfo = async () => {
  const seq = ++userInfoSeq;
  try {
    // 登录态一律以后端 /auth/me 的响应为准：门户会话凭据已收敛为 HttpOnly Cookie，
    // 前端不再（也无法）通过读取 localStorage 判断是否登录。

    // First try to get from localStorage
    const cachedUserInfo = localStorage.getItem("user_info");
    if (cachedUserInfo) {
      try {
        // 缓存里的 password_info 保留：/auth/me 失败时靠它兜底，别让快到期的人
        // 因为一次接口抖动就完全看不到提醒（闪烁由下面的 passwordNoticeReady 门控解决）
        userInfo.value = JSON.parse(cachedUserInfo);
      } catch {
        localStorage.removeItem("user_info");
      }
    }

    // Refresh user info from server
    // 无需手动添加 header，拦截器会自动添加
    const response = await axios.get("/api/portal/auth/me");
    if (seq !== userInfoSeq) return; // 已被更新的请求取代，丢弃本次响应
    if (response.data && response.data.status === "success") {
      authCheckRetryCount = 0;
      if (authCheckRetryTimer) {
        clearTimeout(authCheckRetryTimer);
        authCheckRetryTimer = null;
      }
      userInfo.value = response.data.data;
      // /auth/me 是当前会话仍被后端认可的明确证据：允许在此解除 401 熔断并推进认证代次。
      persistUserInfo(response.data.data, { authVerified: true });
      // 触发登录后密码到期检测（方式 1: 轻量 Toast 提醒）
      triggerLoginPasswordNoticeToast(response.data.data);
      // 检查当前会话是否临时关闭过 Banner
      const uid = response.data.data.id || response.data.data.user_id || 'current';
      if (sessionStorage.getItem(`dismiss_pwd_banner_${uid}`)) {
        isPasswordExpireBannerDismissed.value = true;
      } else {
        isPasswordExpireBannerDismissed.value = false;
      }
    }
  } catch (e) {
    if (seq !== userInfoSeq) return; // 过期请求的失败不应影响当前状态
    console.error("Auth check failed", e);
    if (isAuthFailure(e)) {
      // 拦截器已处理跳转，这里彻底清理本地与 Cookie 凭据。
      // 清理入口统一在 `clearUserSession`（含导航快照、MCP 令牌、sessionStorage），
      // 不再在这里补 removeItem——补一处漏一处正是上一个版本的遗留问题。
      clearUserSession();
      router.push("/login");
      return;
    }
    // 服务重启/网络抖动/上游 5xx：保留本地会话，退避重试，避免被误踢到登录页
    console.warn("[Auth] 会话校验遇到非认证类失败，保留本地会话并重试");
    scheduleAuthCheckRetry();
  }
};

const scheduleAuthCheckRetry = () => {
  if (authCheckRetryCount >= AUTH_CHECK_RETRY_DELAYS.length) {
    return;
  }
  const delay = AUTH_CHECK_RETRY_DELAYS[authCheckRetryCount];
  authCheckRetryCount += 1;
  if (authCheckRetryTimer) {
    clearTimeout(authCheckRetryTimer);
  }
  authCheckRetryTimer = setTimeout(() => {
    authCheckRetryTimer = null;
    void fetchUserInfo();
  }, delay);
};

onUnmounted(() => {
  if (authCheckRetryTimer) {
    clearTimeout(authCheckRetryTimer);
    authCheckRetryTimer = null;
  }
});

// 密码到期提醒状态管理 (方式 1: 登录即时 Toast + 方式 2: 全局常驻 Top Banner)
const isPasswordExpireBannerDismissed = ref(false);

const passwordExpireNoticeData = computed(() =>
  resolvePasswordExpiryNotice((userInfo.value as any)?.password_info as PasswordInfo | undefined),
);

const showPasswordExpireBanner = computed(() => {
  if (!passwordExpireNoticeData.value) return false;
  // 已过期（逾期）状态下，横幅强制一直显示，不允许被关闭隐藏
  if (passwordExpireNoticeData.value.isExpired) return true;
  if (isPasswordExpireBannerDismissed.value) return false;
  return true;
});

const passwordExpireBannerStyle = computed(() => {
  const data = passwordExpireNoticeData.value;
  if (!data) return {} as any;

  switch (data.level) {
    case 'expired':
      return {
        wrapper: 'bg-red-50 dark:bg-red-950/40 border-red-200 dark:border-red-900/60 text-red-800 dark:text-red-200',
        btn: 'bg-red-600 hover:bg-red-700 text-white',
        iconType: 'error',
      };
    case 'urgent':
      return {
        wrapper: 'bg-rose-50 dark:bg-rose-950/40 border-rose-200 dark:border-rose-900/60 text-rose-900 dark:text-rose-200',
        btn: 'bg-rose-600 hover:bg-rose-700 text-white',
        iconType: 'warning',
      };
    case 'warning':
      return {
        wrapper: 'bg-amber-50 dark:bg-amber-950/40 border-amber-200 dark:border-amber-900/60 text-amber-900 dark:text-amber-200',
        btn: 'bg-amber-600 hover:bg-amber-700 text-white',
        iconType: 'warning',
      };
    case 'notice':
    default:
      return {
        wrapper: 'bg-yellow-50 dark:bg-yellow-950/40 border-yellow-200 dark:border-yellow-900/60 text-yellow-900 dark:text-yellow-200',
        btn: 'bg-yellow-600 hover:bg-yellow-700 text-white',
        iconType: 'info',
      };
  }
});

const dismissPasswordExpireBanner = () => {
  if (passwordExpireNoticeData.value?.isExpired) return;
  isPasswordExpireBannerDismissed.value = true;
  const uid = (userInfo.value as any)?.id || (userInfo.value as any)?.user_id || 'current';
  sessionStorage.setItem(`dismiss_pwd_banner_${uid}`, '1');
};

const goToChangePassword = () => {
  router.push({
    path: '/dashboard/personal',
    query: { tab: 'info', subtab: 'security' }
  });
};

/** 登录后一次性密码到期提醒（同一会话、同一等级只提示一次） */
const triggerLoginPasswordNoticeToast = (info: any) => {
  const notice = resolvePasswordExpiryNotice(info?.password_info as PasswordInfo | undefined);
  if (!notice) return;

  const uid = info?.id || info?.user_id || 'current';
  const sessionToastKey = `pwd_toast_notified_${uid}_${notice.isExpired ? 'expired' : notice.daysUntil}`;
  if (sessionStorage.getItem(sessionToastKey)) return;
  sessionStorage.setItem(sessionToastKey, '1');

  showToast(notice.toastMessage, passwordExpiryToastType(notice));
};

const handleUserInfoUpdated = async () => {
  isPasswordExpireBannerDismissed.value = false;
  await fetchUserInfo();
};

onMounted(async () => {
  loadBranding(true);
  window.addEventListener('user-info-updated', handleUserInfoUpdated);
  await fetchUserInfo();
  // 左侧主导航折叠状态只存本机：初始值已由 isCollapsed 的初始化表达式从缓存取好。
  // 在线人数仅管理员可见，普通用户不请求、不展示
  if (userInfo.value.role === "admin") {
    await fetchOnlineUsers();
    startOnlineUsersRefresh();
  }
});

/** 请求序号：轮询与手动刷新并发时，只采用最新一次结果 */
let onlineUsersSeq = 0;

const fetchOnlineUsers = async () => {
  if (isAuthExpired()) {
    stopOnlineUsersRefresh();
    return;
  }
  const seq = ++onlineUsersSeq;
  onlineUsersLoading.value = true;
  onlineUsersError.value = false;
  try {
    const response = await axios.get("/api/portal/dashboard/online-users");
    if (seq !== onlineUsersSeq) return;
    if (response.data) {
      onlineUserCount.value = response.data.count;
      onlineUsers.value = response.data.users || [];
    }
  } catch (e) {
    if (isAuthError(e)) {
      stopOnlineUsersRefresh();
      return;
    }
    if (seq !== onlineUsersSeq) return;
    console.error("Failed to fetch online users", e);
    onlineUsersError.value = true;
  } finally {
    if (seq === onlineUsersSeq) onlineUsersLoading.value = false;
  }
};

/** 在线人数轮询间隔 */
const ONLINE_USERS_REFRESH_INTERVAL_MS = 60_000;

const onlineUsersPolling = createOnlineUsersPollingController({
  intervalMs: ONLINE_USERS_REFRESH_INTERVAL_MS,
  isAuthExpired,
  isHidden: () => document.visibilityState === "hidden",
  isAdmin: () => userInfo.value?.role === "admin",
  onTick: () => {
    void fetchOnlineUsers();
  },
});
const startOnlineUsersRefresh = () => {
  onlineUsersPolling.start();
};
const stopOnlineUsersRefresh = () => {
  onlineUsersPolling.stop();
};

const openOnlineUsers = () => {
  if (userInfo.value.role === "admin") {
    fetchOnlineUsers(); // Refresh
    showOnlineUsersDialog.value = true;
  }
};

const formatActiveRelativeTime = (lastActive: string | number | undefined | null) => {
  if (!lastActive) return "刚刚活跃";
  const ts = typeof lastActive === "string" ? Number(lastActive) : lastActive;
  if (!ts || isNaN(ts)) return "刚刚活跃";
  const timeMs = ts < 1e11 ? ts * 1000 : ts;
  const diff = Date.now() - timeMs;
  if (diff < 0 || diff < 60_000) {
    return "刚刚活跃";
  }
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 60) {
    return `${minutes} 分钟前`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours} 小时前`;
  }
  return `${Math.floor(hours / 24)} 天前`;
};

const formatExactActiveTime = (lastActive: string | number | undefined | null) => {
  if (!lastActive) return "";
  const ts = typeof lastActive === "string" ? Number(lastActive) : lastActive;
  if (!ts || isNaN(ts)) return "";
  const timeMs = ts < 1e11 ? ts * 1000 : ts;
  const d = new Date(timeMs);
  return `最后活跃: ${d.toLocaleString("zh-CN", { hour12: false })}`;
};

const logout = () => {
  showLogoutDialog.value = true;
};

const confirmLogout = async () => {
  if (loggingOut.value) return;
  loggingOut.value = true;
  try {
    await axios.post("/api/portal/auth/logout");
  } catch (e) {
    // 服务端会话未能吊销时不要静默假装成功：HttpOnly 门户会话 Cookie 仍在，
    // 此时跳转登录页会让用户误以为已安全退出，因此保留弹窗并允许重试。
    console.error("Logout API failed", e);
    loggingOut.value = false;
    showToast("退出失败：服务端会话未能注销，请重试", "error");
    return;
  }
  // 服务端已吊销会话，统一清理本地凭据（clearUserSession 含历史遗留键）
  clearUserSession();
  stopOnlineUsersRefresh();
  showLogoutDialog.value = false;
  loggingOut.value = false;
  router.push("/login");
};

const cancelLogout = () => {
  showLogoutDialog.value = false;
};

/* ---------------- 账户菜单（专业模式 / 用户模式共用同一份） ---------------- */
const accountMenuOpen = ref(false);
const toggleAccountMenu = () => {
  accountMenuOpen.value = !accountMenuOpen.value;
};
const closeAccountMenu = () => {
  accountMenuOpen.value = false;
};

const handleAccountNavigate = (path: string) => {
  closeAccountMenu();
  router.push(path);
};

const handleAccountSetTheme = (value: "light" | "dark") => {
  setTheme(value);
};

const handleAccountSwitchMode = (mode: "user" | "pro") => {
  closeAccountMenu();
  void handleUserModeSwitchMode(mode);
};

const handleAccountLogout = () => {
  closeAccountMenu();
  logout();
};

const routeRenderError = ref<string | null>(null);
const routeChunkError = ref(false);
const retryingRouteView = ref(false);

const retryRouteView = async () => {
  retryingRouteView.value = true;
  routeRenderError.value = null;
  routeChunkError.value = false;
  clearChunkRecoveryFallback();
  await nextTick();
  retryingRouteView.value = false;
};

const reloadBrowserPage = () => {
  clearChunkRecoveryFallback();
  window.location.reload();
};

onErrorCaptured((err, _instance, info) => {
  if (isDynamicImportChunkError(err)) {
    if (recoverFromChunkError(route.fullPath)) {
      return false;
    }
    routeChunkError.value = true;
    routeRenderError.value = "系统刚刚发布新版本，当前页面资源已更新，请刷新浏览器后继续操作。";
    return false;
  }
  const infoText = String(info || "").toLowerCase();
  const isFatalLifecycle =
    !infoText
    || infoText.includes("setup")
    || infoText.includes("render")
    || infoText.includes("async")
    || infoText.includes("mount");
  if (isFatalLifecycle) {
    console.error("[Dashboard] 路由视图渲染失败:", info, err);
    routeChunkError.value = false;
    routeRenderError.value =
      err instanceof Error && err.message
        ? err.message
        : "页面加载时遇到意外异常，请重试或刷新浏览器。";
    return false;
  }
});

// 换页就收掉弹层与旧路由错误态：菜单里的每一项都会跳转，留着会盖在新页面上
watch(() => route.fullPath, () => {
  if (accountMenuOpen.value) accountMenuOpen.value = false;
  routeRenderError.value = null;
  routeChunkError.value = false;
  clearChunkRecoveryFallback();
});

const handleEscape = (e: KeyboardEvent) => {
  if (e.key !== "Escape") return;
  if (showLogoutDialog.value) {
    cancelLogout();
  } else if (showOnlineUsersDialog.value) {
    showOnlineUsersDialog.value = false;
  } else if (showMobileSidebar.value) {
    // 移动端抽屉此前无法用 Esc 关闭
    showMobileSidebar.value = false;
  }
};

let stopChunkFallbackListener: (() => void) | null = null;
let unsubscribeAuthExpired: (() => void) | null = null;
let unsubscribeAuthRestored: (() => void) | null = null;

const resumeOnlineUsersRefreshAfterAuth = () => {
  onlineUsersPolling.resume();
};

onMounted(() => {
  document.addEventListener("keydown", handleEscape);
  unsubscribeAuthExpired = onAuthExpired(stopOnlineUsersRefresh);
  // 多标签页重新登录/本页 /auth/me 校验成功后，在线人数轮询也要重新接上。
  unsubscribeAuthRestored = onAuthRestored(resumeOnlineUsersRefreshAfterAuth);
  stopChunkFallbackListener = onChunkRecoveryFallback(({ message }) => {
    routeChunkError.value = true;
    routeRenderError.value = message;
  });
});

onUnmounted(() => {
  document.removeEventListener("keydown", handleEscape);
  window.removeEventListener("user-info-updated", handleUserInfoUpdated);
  unsubscribeAuthExpired?.();
  unsubscribeAuthExpired = null;
  unsubscribeAuthRestored?.();
  unsubscribeAuthRestored = null;
  stopOnlineUsersRefresh();
  stopChunkFallbackListener?.();
  stopChunkFallbackListener = null;
});

// 监听路由变化，移动端下自动收起侧边栏
watch(() => route.path, async () => {
  // 路由切换时立刻掐掉在途手势与排队 rAF，避免下一帧把遮罩顶回半开状态
  finishEdgeSwipe(false);
  await nextTick();
  if (dashboardContentRef.value) {
    dashboardContentRef.value.scrollTop = 0;
  }
  if (isMobile.value) {
    showMobileSidebar.value = false;
  }
  // 换页后顶栏回到收起态：chat 页进来应当是沉浸式全屏，不要沿用上一次的唤出状态
  chatChromeOpen.value = false;
});

const breadcrumbs = computed(() => {
  const matched = route.matched;
  return matched
    .map((m) => {
      const title = m.meta?.title;
      if (typeof title === "string") return title;
      return typeof m.name === "string" ? m.name : undefined;
    })
    .filter((item): item is string => Boolean(item));
});

watch(
  () => [route.path, breadcrumbs.value[breadcrumbs.value.length - 1], branding.value.product_name],
  () => {
    applyDocumentTitle(breadcrumbs.value[breadcrumbs.value.length - 1] || undefined);
  },
  { immediate: true },
);

watch(isCollapsed, (collapsed) => {
  // 移动端抽屉是临时态，不覆盖桌面端的本机偏好。只存本机，不与账号偏好同步。
  if (!isDesktopSidebar()) return;
  try {
    localStorage.setItem(LEFT_SIDEBAR_COLLAPSED_KEY, collapsed ? "1" : "0");
  } catch {
    // localStorage 不可用时仅本次生效
  }
});

const toggleSidebar = () => {
  if (isMobile.value) {
    showMobileSidebar.value = !showMobileSidebar.value;
  } else {
    isCollapsed.value = !isCollapsed.value;
  }
};

/** 跨越断点时同步移动端标记；切回桌面态顺带收起抽屉 */
const handleBreakpointChange = (event: MediaQueryListEvent) => {
  isMobile.value = !event.matches;
  finishEdgeSwipe(false);
  if (!isMobile.value) {
    showMobileSidebar.value = false;
  }
  // 断点来回切时不要停留在「唤出态」：移动端 chat 页默认仍是沉浸式
  chatChromeOpen.value = false;
  navSwipeProgress.value = -1;
};

onMounted(() => {
  // 手势播报来自 Chat.vue（iframe 持有方），见 handleNavSwipe 的注释
  window.addEventListener('nanzi-mobile-nav-swipe', handleNavSwipe);
  window.addEventListener('nanzi-mobile-nav-end', handleNavEnd);
  window.addEventListener('nanzi-mobile-topbar-toggle', handleTopbarToggle);
  desktopMediaQuery.addEventListener?.('change', handleBreakpointChange);
});

onUnmounted(() => {
  finishEdgeSwipe(false);
  window.removeEventListener('nanzi-mobile-nav-swipe', handleNavSwipe);
  window.removeEventListener('nanzi-mobile-nav-end', handleNavEnd);
  window.removeEventListener('nanzi-mobile-topbar-toggle', handleTopbarToggle);
  desktopMediaQuery.removeEventListener?.('change', handleBreakpointChange);
  // 兜底恢复，避免组件卸载后残留 body 滚动锁
  document.body.style.overflow = "";
});

// ---------------- 侧栏菜单：数据来自后端，已按当前用户权限过滤 ----------------
// 改造前这里是一份写死的菜单常量 + 本地权限过滤；现在菜单全部入库，
// 由 GET /api/portal/menus/nav 下发，前端只负责渲染，不再持有"全部菜单"的概念。
const {
  groups: navGroups,
  isReady: navReady,
  isStale: navStale,
  error: navError,
  landingPath,
  ensureNavigation,
} = useNavigation();

const collapsedMenuGroups = ref<Record<string, boolean>>({});

/** 移动端隐藏 `desktop_only` 菜单（与改造前一致），并丢掉因此变空的分组 */
const visibleNavNodes = computed(() => {
  const strip = (node: NavNode): NavNode => ({
    ...node,
    children: (node.children || [])
      .filter((child) => !(child.desktop_only && isMobile.value))
      .map(strip),
  });
  return navGroups.value
    .filter((node) => !(node.desktop_only && isMobile.value))
    .map(strip)
    .filter((node) => node.node_type !== 'group' || (node.children || []).length > 0);
});

const isNodeActive = (node: NavNode) => {
  if (node.node_type === 'external') {
    return node.open_mode === 'embed' && route.path === `/dashboard/external/${node.code}`;
  }
  if (node.path && route.path === node.path) return true;
  return (node.active_route_names || []).includes(String(route.name || ''));
};

const isGroupActive = (group: NavNode) => (group.children || []).some(isNodeActive);

const isGroupCollapsed = (group: NavNode) => {
  // 当前所在分组永远展开，避免"选中项被自己折叠起来"
  if (isGroupActive(group)) return false;
  return Boolean(collapsedMenuGroups.value[group.code]);
};

const toggleMenuGroup = (group: NavNode) => {
  if (isCollapsed.value) return;
  collapsedMenuGroups.value[group.code] = !collapsedMenuGroups.value[group.code];
};

const retryNavigation = () => {
  void ensureNavigation(true);
};

// ---------------- 界面模式：用户模式 / 专业模式 ----------------
// 偏好存 Redis（账号级），这里只负责渲染分支与切换。
const { isUserMode, setUiMode, ensureUiMode, allowedModes, blockedBy } = useUiMode();
/** 用户模式「新建任务」时自增，用来强制重挂载聊天页（换掉 key 即丢掉当前 iframe 会话） */
const pageReloadToken = ref(0);

/** 侧栏宽度：用户模式固定 252（菜单文案更长），专业模式维持原有折叠宽度 */
const sidebarWidthClass = computed(() => {
  if (isMobile.value) {
    return showMobileSidebar.value ? "translate-x-0 w-64" : "-translate-x-full w-64";
  }
  // 用户模式：展开 252（菜单文案更长），收起 68（只剩图标）
  if (isUserMode.value) return isCollapsed.value ? "w-[68px]" : "w-[252px]";
  return isCollapsed.value ? "w-20" : "w-[208px]";
});

const userModeMenus = computed<string[]>(() => {
  const perms = (userInfo.value as any)?.permissions;
  return Array.isArray(perms?.menus) ? perms.menus : [];
});

const closeMobileSidebarIfNeeded = () => {
  if (isMobile.value) showMobileSidebar.value = false;
};

const handleUserModeNavigate = (path: string) => {
  closeMobileSidebarIfNeeded();
  router.push(path);
};

/**
 * 用户模式「新建任务」。
 *
 * 已经在聊天页时不能再 push 同一个地址——路由不变、组件不重挂载，看起来像「点了没反应」。
 * 这里清掉会话参数并换一个渲染 key，让 Chat.vue 重新初始化，等价于挂件里的「新会话」。
 */
const handleUserModeNewChat = () => {
  closeMobileSidebarIfNeeded();
  // `new=1` 会透传到挂件的 iframe URL：只换 key 重挂载是不够的——挂件仍会按会话指针
  // 续接上一次对话，用户点完看到的还是老内容。带上 new 才能开一条真正的空白会话。
  if (route.name === "AIChat") {
    const nextQuery: Record<string, any> = { ...route.query, new: "1" };
    delete nextQuery.conversation_id;
    delete nextQuery.agent_id;
    // 顺序不能反：先重挂载再改地址栏，新挂载的聊天页读到的仍是上一条会话的
    // conversation_id，挂件会把「新建任务」当成「打开历史会话」续接回去。
    void router.replace({ path: "/dashboard/chat", query: nextQuery }).then(() => {
      pageReloadToken.value += 1;
    });
    return;
  }
  router.push({ path: "/dashboard/chat", query: { new: "1" } });
};

const handleUserModeOpenConversation = (item: { conversation_id?: string | null }) => {
  closeMobileSidebarIfNeeded();
  if (!item?.conversation_id) return;
  router.push({ path: "/dashboard/chat", query: { conversation_id: String(item.conversation_id) } });
};

/**
 * 切到用户模式后，如果当前页面不在用户模式菜单里（多半是从专业模式的
 * 「用户管理 / 系统配置」这类页面切过来的），回落到新建任务页。
 * 否则用户会停在一个侧栏里根本没有入口的页面上，不知道该往哪走。
 */
watch(isUserMode, (userMode) => {
  if (!userMode) return;
  const paths = collectUserModePaths();
  const stillReachable = paths.some((path) =>
    path === "/dashboard"
      ? route.path === "/dashboard"
      : route.path === path || route.path.startsWith(`${path}/`),
  );
  if (!stillReachable) router.replace("/dashboard/chat");
});

const handleUserModeToggleTheme = () => {
  toggleTheme();
};

const handleUserModeLogout = () => {
  logout();
};

const handleUserModeSwitchMode = async (mode: "user" | "pro") => {
  const ok = await setUiMode(mode);
  showToast(
    ok ? (mode === "pro" ? "已切换到专业模式" : "已切换到用户模式") : "切换失败，请稍后重试",
    ok ? "success" : "error",
  );
  if (!ok) return;
  // 切完直接落到该模式的主入口：用户模式 → 任务页；专业模式 → 落地页（管理员概览 / 普通用户工作台）
  router.push(mode === "user" ? "/dashboard/chat" : homeRoute.value);
};

onMounted(() => {
  void ensureNavigation();
  void ensureUiMode();
});
</script>

<template>
  <!-- h-screen 只是兜底：真实高度走 --app-height（visualViewport 实测，见
       composables/useAppViewportHeight.ts）。移动端地址栏伸缩、软键盘弹出时
       100vh 不变，会把底部输入框压住一截。 -->
  <div
    class="h-screen bg-gray-50 flex overflow-hidden relative"
    :style="{ height: 'var(--app-height, 100dvh)' }"
    @touchstart.passive="onEdgeSwipeStart"
    @touchmove="onEdgeSwipeMove"
    @touchend="onEdgeSwipeEnd"
    @touchcancel="onEdgeSwipeEnd"
  >
    <!--
      iOS 26 Safari / 主屏 PWA 顶部渐进模糊抑制锚点（仅移动端）：
      iOS 26（Liquid Glass）在顶层文档 top:0 缺少铺满宽度的实底 position:fixed 容器时
      （尤其是聊天页默认收起平台顶栏、首屏直接铺全屏 iframe 时），会自动在视口顶边叠加
      约 25–30px 的系统渐进模糊（Scroll Edge Effect），直接糊住标题栏第一行；左滑拉出
      fixed 实底侧栏后模糊才消失。
      在宿主文档顶边放置 ≥12px（或 safe-area-inset-top）的实底 fixed 锚点（禁加
      backdrop-filter、pointer-events-none、z-30 低于抽屉遮罩 z-40 与侧栏 z-50），
      有平台顶栏时用白色，聊天页顶栏收起时跟随 iframe 主题底色（由 EmbedChat 上报），
      并让主内容列同步让出同等顶部内边距，首帧即可触发 WebKit 清晰硬边且不削切文字，
      桌面端完全不渲染。
    -->
    <div
      v-if="isMobile"
      data-testid="mobile-top-edge-anchor"
      aria-hidden="true"
      class="pointer-events-none fixed inset-x-0 top-0 z-30 h-[max(12px,env(safe-area-inset-top))] bg-white"
      :style="mobileTopEdgeAnchorStyle"
    ></div>

    <!-- Mobile Overlay -->
    <div 
      v-if="isMobile && (showMobileSidebar || navSwipeProgress >= 0)" 
      class="fixed inset-0 bg-black/50 z-40 transition-opacity backdrop-blur-sm"
      :style="navScrimStyle"
      @click="finishEdgeSwipe(false)"
    ></div>

    <!-- Sidebar -->
    <aside
      aria-label="主导航"
      class="bg-sidebar text-white flex flex-col z-50 transition-all duration-300 ease-in-out flex-shrink-0 border-r"
      :class="[
        theme === 'light' 
          ? '!bg-white !text-gray-700 !border-gray-200/80' 
          : 'border-white/[0.06]',
        isMobile ? 'fixed inset-y-0 left-0 h-full' : 'relative',
        sidebarWidthClass
      ]"
      :style="sidebarSwipeStyle"
    >
      <!-- 用户模式：独立侧栏（菜单写死，不读 /menus/nav） -->
      <UserModeSidebar
        v-if="isUserMode"
        :light-theme="theme === 'light'"
        :mobile="isMobile"
        :collapsed="isCollapsed && !isMobile"
        :user-id="String(userInfo.id || '')"
        :user-name="userInfo.user_name"
        :real-name="userInfo.real_name || userInfo.user_name"
        :avatar-url="userInfo.avatar_url || ''"
        :role="String(userInfo.role || '')"
        :menus="userModeMenus"
        :active-conversation-id="String(route.query.conversation_id || '')"
        @navigate="handleUserModeNavigate"
        @new-chat="handleUserModeNewChat"
        @open-conversation="handleUserModeOpenConversation"
        @open-account-menu="toggleAccountMenu"
        @switch-mode="handleUserModeSwitchMode"
        @toggle-theme="handleUserModeToggleTheme"
        @logout="handleUserModeLogout"
        @toggle-collapse="toggleSidebar"
        @toast="(message: string, type?: 'success' | 'warning' | 'error') => showToast(message, type || 'warning')"
      />

      <template v-else>
      <!-- Brand Header -->
      <div
        class="h-12 flex items-center border-b transition-colors overflow-hidden whitespace-nowrap"
        :class="[
          isCollapsed ? 'justify-center px-0' : 'px-3',
          theme === 'light' ? 'bg-white border-gray-200/80' : 'bg-sidebar border-white/[0.06]',
        ]"
      >
        <router-link
          :to="homeRoute"
          class="flex items-center flex-1 min-w-0 group/brand outline-none focus:outline-none focus:ring-0 focus-visible:outline-none focus-visible:ring-0 select-none py-0.5"
          :class="isCollapsed ? 'justify-center w-full px-0' : 'px-0.5'"
          :title="`返回首页 - ${branding.product_name}`"
        >
          <img
            :src="branding.icon_url"
            class="w-7 h-7 flex-shrink-0 rounded-lg object-cover ring-1 ring-white/10 dark:ring-white/10 shadow-xs transition-transform duration-200 group-hover/brand:scale-105"
            alt="Logo"
          />
          <transition name="fade">
            <div v-if="!isCollapsed" class="ml-2.5 flex items-center flex-1 min-w-0">
              <span
                class="text-sm font-semibold leading-tight truncate tracking-tight antialiased transition-colors"
                :class="theme === 'light' ? 'text-gray-900 group-hover/brand:text-primary' : 'text-white group-hover/brand:text-blue-300'"
                :title="branding.product_name"
              >{{ branding.product_name }}</span>
            </div>
          </transition>
        </router-link>
      </div>

      <!-- Navigation (Scrollable internally) -->
      <nav
        class="flex-1 py-3 px-2 space-y-3 overflow-y-auto overflow-x-hidden custom-scrollbar"
        @click="isMobile ? showMobileSidebar = false : null"
      >
        <!-- 首次加载失败且本机无快照：必须给出可重试的错误态，不能渲染空侧栏 -->
        <div
          v-if="!navReady && navError"
          class="mx-1 rounded-lg border px-2.5 py-3 text-xs"
          :class="theme === 'light' ? 'border-red-200 bg-red-50 text-red-700' : 'border-red-400/30 bg-red-500/10 text-red-300'"
        >
          <p class="font-semibold">菜单加载失败</p>
          <p class="mt-1 leading-snug opacity-80">请检查网络后重试，持续失败请联系管理员。</p>
          <button
            type="button"
            class="mt-2 rounded-md px-2 py-1 text-[11px] font-bold"
            :class="theme === 'light' ? 'bg-red-600 text-white' : 'bg-white/15 text-white'"
            @click.stop="retryNavigation"
          >重试</button>
        </div>

        <div v-else-if="!navReady" class="space-y-2 px-1" aria-hidden="true">
          <div
            v-for="index in 8"
            :key="index"
            class="h-8 animate-pulse rounded-lg"
            :class="theme === 'light' ? 'bg-gray-100' : 'bg-white/[0.06]'"
          ></div>
        </div>

        <template v-else>
          <div v-for="node in visibleNavNodes" :key="node.code" class="space-y-1">
            <!-- 分组：标题可折叠；收起侧栏时退化为分隔线 -->
            <template v-if="node.node_type === 'group'">
              <button
                v-if="!isCollapsed"
                type="button"
                class="flex items-center justify-between gap-1.5 text-left tracking-wider select-none transition-colors group/header"
                :class="[
                  isMobile
                    ? 'w-[calc(100%-1rem)] mx-2 px-2.5 py-2.5 text-xs font-semibold'
                    : 'w-[calc(100%-1rem)] mx-2 px-2 py-1.5 text-[11px] font-medium',
                  theme === 'light' ? 'text-gray-400 hover:text-gray-700' : 'text-slate-400 hover:text-slate-200',
                ]"
                :aria-expanded="!isGroupCollapsed(node)"
                :aria-controls="`menu-group-${node.code}`"
                @click.stop="toggleMenuGroup(node)"
              >
                <span class="truncate">{{ node.label }}</span>
                <svg
                  class="w-3.5 h-3.5 flex-shrink-0 opacity-60 group-hover/header:opacity-100 transition-all duration-200"
                  :class="isGroupCollapsed(node) ? '-rotate-90' : 'rotate-0'"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
              <div
                v-else
                class="h-px mx-3 my-2"
                :class="theme === 'light' ? 'bg-gray-200/80' : 'bg-white/[0.06]'"
              ></div>

              <transition name="menu-group">
                <div :id="`menu-group-${node.code}`" v-show="!isGroupCollapsed(node)" class="space-y-1">
                  <SidebarMenuLink
                    v-for="item in node.children"
                    :key="item.code"
                    :node="item"
                    :collapsed="isCollapsed"
                    :mobile="isMobile"
                    :active="isNodeActive(item)"
                    :light-theme="theme === 'light'"
                  />
                </div>
              </transition>
            </template>

            <!-- 顶层页面（如「概览」）：不属于任何分组 -->
            <SidebarMenuLink
              v-else
              :node="node"
              :collapsed="isCollapsed"
              :mobile="isMobile"
              :active="isNodeActive(node)"
              :light-theme="theme === 'light'"
            />
          </div>
        </template>

        <!-- 有快照但刷新失败：继续用旧菜单，同时提示可能不是最新 -->
        <p
          v-if="navReady && navStale"
          class="mx-2 rounded-md px-2 py-1 text-[10px] leading-snug"
          :class="theme === 'light' ? 'bg-amber-50 text-amber-700' : 'bg-amber-500/10 text-amber-300'"
        >菜单数据可能不是最新，点击右上角刷新重试</p>
      </nav>

      <!-- User Profile (Clickable Card) -->
      <div
        class="border-t transition-colors"
        :class="[
          isMobile ? 'p-2.5' : 'p-2',
          theme === 'light' ? 'border-gray-200/80 bg-white' : 'border-white/[0.06] bg-sidebar',
        ]"
      >
        <button
          data-account-trigger
          aria-haspopup="menu"
          :aria-expanded="accountMenuOpen"
          @click="toggleAccountMenu"
          class="w-full flex items-center overflow-hidden whitespace-nowrap transition-all rounded-lg text-left focus:outline-none focus:ring-2 focus:ring-primary/40 group/user"
          :class="[
            isCollapsed ? 'justify-center p-1.5' : (isMobile ? 'p-2.5' : 'p-2'),
            theme === 'light' ? 'hover:bg-gray-100/80' : 'hover:bg-white/[0.06]',
          ]"
          title="账户与界面模式"
        >
          <!-- 已上传自定义头像时优先渲染图片（圆形、object-cover）；否则维持姓名首字 -->
          <img
            v-if="userInfo.avatar_url"
            :src="userInfo.avatar_url"
            alt="我的头像"
            class="flex-shrink-0 rounded-full object-cover ring-1 ring-black/5"
            :class="sidebarInitialClass"
          />
          <div
            v-else
            class="rounded-lg flex flex-shrink-0 items-center justify-center font-bold uppercase leading-none tracking-tight transition-colors"
            :class="[
              sidebarInitialClass,
              theme === 'light'
                ? 'bg-primary/5 !text-blue-600 border border-primary/20 shadow-xs'
                : 'bg-slate-800 !text-slate-200 border border-white/10 shadow-sm'
            ]"
          >
            {{ sidebarInitial }}
          </div>
          <transition name="fade">
            <div v-if="!isCollapsed" class="flex-1 min-w-0" :class="isMobile ? 'ml-3' : 'ml-2.5'">
              <p 
                class="font-medium truncate leading-tight" 
                :class="[
                  isMobile ? 'text-[15px]' : 'text-sm',
                  theme === 'light' ? 'text-gray-900' : 'text-slate-200'
                ]"
              >
                {{ userInfo.user_name || "Loading..." }}
              </p>
              <p 
                class="truncate mt-0.5 leading-none" 
                :class="[
                  isMobile ? 'text-xs' : 'text-[11px]',
                  theme === 'light' ? 'text-gray-400' : 'text-slate-400'
                ]"
              >
                {{ userInfo.role === "admin" ? "管理员" : "普通用户" }}
              </p>
            </div>
          </transition>
          <transition name="fade">
            <svg
              v-if="!isCollapsed"
              class="opacity-40 group-hover/user:opacity-80 transition-opacity ml-1 flex-shrink-0"
              :class="[
                isMobile ? 'h-4 w-4' : 'h-3.5 w-3.5',
                theme === 'light' ? 'text-gray-400' : 'text-slate-400'
              ]"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
            </svg>
          </transition>
        </button>
      </div>
      </template>

      <!-- 账户菜单：两种模式共用同一个弹层，内容一致，只有当前模式的高亮不同 -->
      <AccountMenu
        :visible="accountMenuOpen"
        :light-theme="theme === 'light'"
        :theme="theme"
        :mode="isUserMode ? 'user' : 'pro'"
        :user-name="userInfo.user_name"
        :real-name="userInfo.real_name || userInfo.user_name"
        :avatar-url="userInfo.avatar_url || ''"
        :role="String(userInfo.role || '')"
        :allowed-modes="allowedModes"
        :blocked-by="blockedBy"
        :version="displayVersion"
        :repo-url="repoUrl"
        :mobile="isMobile"
        @close="closeAccountMenu"
        @navigate="handleAccountNavigate"
        @switch-mode="handleAccountSwitchMode"
        @set-theme="handleAccountSetTheme"
        @logout="handleAccountLogout"
      />
    </aside>

    <!-- Main Content Area -->
    <div
      class="flex-1 flex flex-col overflow-hidden min-w-0"
      :class="isMobile ? 'pt-[max(12px,env(safe-area-inset-top))]' : ''"
    >
      <!-- Top Header -->
      <header
        v-if="showDashboardHeader && (!isUserMode || isMobile)"
        class="relative bg-white shadow-sm h-12 flex justify-between items-center px-4 z-[35] border-b border-gray-200 flex-shrink-0"
        @touchstart.passive="onHeaderTouchStart"
        @touchend="onHeaderTouchEnd"
      >
        <div class="flex items-center">
          <!-- Sidebar Toggle Button：用户模式是固定 252 宽、没有折叠态，按钮隐藏 -->
          <button
            v-if="!isUserMode || isMobile"
            type="button"
            :aria-label="isCollapsed ? '展开侧边栏' : '收起侧边栏'"
            :aria-expanded="!isCollapsed"
            @click="toggleSidebar"
            class="-ml-1 mr-3 text-gray-500 hover:text-gray-700 hover:bg-gray-100 dark:hover:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-primary rounded-lg p-1.5 transition-colors"
            title="切换侧边栏"
          >
            <svg
              class="h-5 w-5"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                v-if="!isCollapsed"
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M4 6h16M4 12h16M4 18h7"
              />
              <path
                v-else
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M4 6h16M4 12h16M4 18h16"
              />
            </svg>
          </button>

          <!-- Breadcrumbs -->
          <nav class="hidden md:flex" aria-label="Breadcrumb">
            <ol class="flex items-center space-x-2">
              <li>
                <router-link 
                  :to="homeRoute"
                  class="text-gray-400 hover:text-primary transition-colors"
                >
                  <svg
                    class="flex-shrink-0 h-5 w-5"
                    fill="currentColor"
                    viewBox="0 0 20 20"
                  >
                    <path
                      d="M10.707 2.293a1 1 0 00-1.414 0l-7 7a1 1 0 001.414 1.414L4 10.414V17a1 1 0 001 1h2a1 1 0 001-1v-2a1 1 0 011-1h2a1 1 0 011 1v2a1 1 0 001 1h2a1 1 0 001-1v-6.586l.293.293a1 1 0 001.414-1.414l-7-7z"
                    />
                  </svg>
                </router-link>
              </li>
              <li
                v-for="(crumb, index) in breadcrumbs"
                :key="index"
                class="flex items-center"
              >
                <svg
                  class="flex-shrink-0 h-5 w-5 text-gray-300"
                  fill="currentColor"
                  viewBox="0 0 20 20"
                >
                  <path
                    fill-rule="evenodd"
                    d="M7.293 14.707a1 1 0 010-1.414L10.586 10 7.293 6.707a1 1 0 011.414-1.414l4 4a1 1 0 010 1.414l-4 4a1 1 0 01-1.414 0z"
                    clip-rule="evenodd"
                  />
                </svg>
                <span
                  class="ml-2 text-sm font-medium text-gray-500 hover:text-gray-700 capitalize"
                  :aria-current="index === breadcrumbs.length - 1 ? 'page' : undefined"
                  >{{ crumb }}</span
                >
              </li>
            </ol>
          </nav>

          <!-- Mobile Title -->
          <div v-if="isMobile" class="flex-1 min-w-0 flex items-center">
             <router-link :to="homeRoute" class="p-1 mr-1 text-gray-400 hover:text-primary transition-colors">
                <svg class="w-5 h-5" fill="currentColor" viewBox="0 0 20 20">
                    <path d="M10.707 2.293a1 1 0 00-1.414 0l-7 7a1 1 0 001.414 1.414L4 10.414V17a1 1 0 001 1h2a1 1 0 001-1v-2a1 1 0 011-1h2a1 1 0 011 1v2a1 1 0 001 1h2a1 1 0 001-1v-6.586l.293.293a1 1 0 001.414-1.414l-7-7z" />
                </svg>
             </router-link>
            <h1 class="text-sm font-bold text-gray-900 dark:text-gray-100 truncate">
                {{ breadcrumbs[breadcrumbs.length - 1] || branding.product_name }}
             </h1>
          </div>
        </div>

        <div v-if="!isUserMode" class="flex items-center space-x-2 sm:space-x-4 flex-shrink-0 flex-nowrap">
          <!-- Online Users Widget：仅管理员可见 -->
          <template v-if="userInfo.role === 'admin'">
            <button
              type="button"
              aria-label="查看在线用户列表"
              class="online-users-widget flex items-center px-2 sm:px-2.5 py-0.5 bg-green-50 border border-green-100/50 rounded-full transition-all shadow-sm flex-shrink-0 whitespace-nowrap cursor-pointer hover:bg-green-100/80 active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-green-400"
              title="点击查看在线用户列表"
              @click="openOnlineUsers"
            >
              <span class="relative flex h-2 w-2 mr-1 sm:mr-1.5 flex-shrink-0" aria-hidden="true">
                <span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-green-400 opacity-75"></span>
                <span class="relative inline-flex rounded-full h-2 w-2 bg-green-500"></span>
              </span>
              <span class="text-[10px] sm:text-xs font-bold text-green-700 tracking-tight tabular-nums">
                {{ onlineUserCount }} <span class="font-medium opacity-80 ml-0.5">在线</span>
              </span>
            </button>
            <div class="online-users-divider h-4 w-px bg-gray-200 mx-1 sm:mx-2 flex-shrink-0" aria-hidden="true"></div>
          </template>
          <PortalNotificationBell />
          <button
            type="button"
            aria-label="切换界面主题"
            :title="theme === 'light' ? '当前亮色，切换到暗色' : '当前暗色，切换到亮色'"
            class="relative p-1.5 rounded-lg text-gray-500 hover:bg-gray-100 transition-colors focus:outline-none focus:ring-2 focus:ring-primary"
            :class="theme === 'light' ? 'text-amber-500' : 'text-gray-500'"
            @click="toggleTheme"
          >
            <svg v-if="theme === 'light'" class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="12" cy="12" r="4" stroke-width="2" />
              <path stroke-linecap="round" stroke-width="2" d="M12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3l1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3l1.42-1.42" />
            </svg>
            <svg v-else class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21.752 15.002A9.718 9.718 0 0112.582 21 9.75 9.75 0 0112 1.25c.906 0 1.79.124 2.632.355A7.501 7.501 0 0021.752 15.002z" />
            </svg>
          </button>
          <button
            type="button"
            aria-label="退出登录"
            @click="logout"
            class="flex items-center px-2 sm:px-2.5 py-1 text-xs font-medium text-red-600 bg-red-50 hover:bg-red-100 rounded-lg transition-all duration-200 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-red-500 group flex-shrink-0 whitespace-nowrap"
          >
            <svg
              class="h-4 w-4 mr-1 sm:mr-1.5 transition-transform group-hover:translate-x-0.5"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"
              />
            </svg>
            <span class="hidden xs:inline">退出</span>
          </button>
        </div>

        <!--
          chat 页移动端：顶栏唤出态的显式收起入口。
          **必须放在 `v-if="!isUserMode"` 那一组外面**：用户模式下右侧整组（在线/通知/
          主题/退出）都不渲染，按钮若留在里面，用户模式滑出顶栏后就彻底没有关闭方式了
          （2026-11-30 实机截图反馈）。ml-auto 保证右侧整组不存在时它自己贴右。
        -->
        <button
          v-if="isMobile && isChatRoute"
          type="button"
          aria-label="收起顶栏"
          title="收起顶栏（也可在顶栏上向上滑动）"
          class="ml-auto mr-1 p-1.5 rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 focus:outline-none focus:ring-2 focus:ring-primary dark:hover:bg-gray-800"
          @click="chatChromeOpen = false"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 14l8-8 8 8" />
          </svg>
        </button>
      </header>

      <!--
        chat 页移动端顶栏收起态不再留可见把手（原先那条 10px 白条 + 4×32 灰条已移除）：
        入口由 Chat.vue 叠在 iframe 上的**左缘**透明热区（右滑开导航侧栏）与挂件内部的
        双击标题栏（判定在 EmbedChat，postMessage 回来后再广播 `nanzi-mobile-topbar-toggle`）
        承担——标题栏那层宿主热区已移除，它会连挂件标题栏的「退出」「进行中会话」一起吃掉。
        收起态这里不再占任何高度。
      -->

      <!-- 全局密码到期/即将到期常驻横幅 (Top Banner) -->
      <transition
        enter-active-class="transition-all duration-300 ease-out"
        enter-from-class="opacity-0 -translate-y-2 max-h-0"
        enter-to-class="opacity-100 translate-y-0 max-h-16"
        leave-active-class="transition-all duration-200 ease-in"
        leave-from-class="opacity-100 translate-y-0 max-h-16"
        leave-to-class="opacity-0 -translate-y-2 max-h-0"
      >
        <div
          v-if="showPasswordExpireBanner && passwordExpireNoticeData"
          class="flex-shrink-0 px-4 py-2 sm:py-2.5 text-xs sm:text-sm font-medium border-b flex items-center justify-between gap-3 shadow-xs z-20 overflow-hidden"
          :class="passwordExpireBannerStyle.wrapper"
        >
          <div class="flex items-center gap-2.5 min-w-0">
            <!-- 警示图标 -->
            <svg v-if="passwordExpireBannerStyle.iconType === 'error'" class="w-4 h-4 shrink-0 text-red-600 dark:text-red-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
            </svg>
            <svg v-else-if="passwordExpireBannerStyle.iconType === 'warning'" class="w-4 h-4 shrink-0 text-amber-600 dark:text-amber-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
            </svg>
            <svg v-else class="w-4 h-4 shrink-0 text-yellow-600 dark:text-yellow-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            <span class="truncate leading-tight">
              {{ passwordExpireNoticeData.message }}
            </span>
          </div>

          <div class="flex items-center gap-2 shrink-0">
            <button
              type="button"
              @click="goToChangePassword"
              class="px-2.5 py-1 rounded-md text-xs font-semibold shadow-xs transition-colors cursor-pointer"
              :class="passwordExpireBannerStyle.btn"
            >
              立即修改
            </button>
            <button
              v-if="!passwordExpireNoticeData.isExpired"
              type="button"
              @click="dismissPasswordExpireBanner"
              class="p-1 rounded-md hover:bg-black/5 dark:hover:bg-white/10 transition-colors opacity-70 hover:opacity-100 cursor-pointer"
              title="暂时忽略"
            >
              <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        </div>
      </transition>

      <!-- Main Scrollable Content -->
      <main 
        ref="dashboardContentRef"
        class="flex-1 overflow-y-auto overflow-x-hidden min-w-0 w-full max-w-full bg-gray-100 custom-scrollbar"
        :class="dashboardContentSpacing"
      >
        <router-view v-slot="{ Component }">
          <div
            v-if="routeRenderError"
            class="flex items-center justify-center min-h-[24rem] p-6"
            role="alert"
          >
            <div class="max-w-md w-full rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-6 text-center shadow-sm">
              <h3 class="text-base font-semibold text-gray-900 dark:text-gray-100">
                {{ routeChunkError ? "页面资源已更新" : "页面加载异常" }}
              </h3>
              <p class="mt-2 text-sm text-gray-500 dark:text-gray-400 break-words">
                {{ routeRenderError }}
              </p>
              <div class="mt-5 flex items-center justify-center gap-3">
                <button
                  v-if="!routeChunkError"
                  type="button"
                  @click="retryRouteView"
                  class="px-4 py-2 rounded-lg text-sm font-medium bg-gray-100 hover:bg-gray-200 text-gray-800 dark:bg-gray-700 dark:hover:bg-gray-600 dark:text-gray-100 transition-colors"
                >
                  重试当前页
                </button>
                <button
                  type="button"
                  @click="reloadBrowserPage"
                  class="px-4 py-2 rounded-lg text-sm font-medium bg-primary text-white hover:opacity-90 transition-opacity"
                >
                  刷新页面
                </button>
              </div>
            </div>
          </div>
          <transition v-else-if="!retryingRouteView" name="page">
            <Suspense>
              <template #default>
                <!-- pageReloadToken：用户模式点「新建任务」时 +1，强制重挂载聊天页拿到干净会话 -->
                <component :is="Component" :key="$route.path + '#' + pageReloadToken" />
              </template>
              <template #fallback>
                <div class="flex items-center justify-center h-64">
                  <div class="text-center">
                    <div
                      class="animate-spin rounded-full h-12 w-12 border-b-2 border-primary mx-auto mb-4"
                    ></div>
                    <p class="text-gray-500 text-sm">加载中...</p>
                  </div>
                </div>
              </template>
            </Suspense>
          </transition>
        </router-view>
      </main>
    </div>

    <!-- Global Toast Notification -->
    <teleport to="body">
      <Toast
        v-if="toast.show"
        :key="toast.key"
        :message="toast.message"
        :type="toast.type"
        @close="closeToast"
      />
    </teleport>

    <!-- Logout Confirmation Dialog：复用 ConfirmModal（自带 Teleport、焦点管理、Esc/Enter 与 loading 态） -->
    <ConfirmModal
      v-if="showLogoutDialog"
      title="确认退出"
      message="您确定要退出登录吗？"
      confirm-text="退出登录"
      type="danger"
      :loading="loggingOut"
      @confirm="confirmLogout"
      @cancel="cancelLogout"
    />

    <!-- Online Users Dialog -->
    <teleport to="body">
      <transition name="dialog">
        <div
          v-if="showOnlineUsersDialog"
          class="fixed inset-0 z-[60] flex items-center justify-center bg-black/40 backdrop-blur-sm p-4"
          @click.self="showOnlineUsersDialog = false"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="online-users-dialog-title"
            class="bg-white dark:bg-gray-800 rounded-2xl shadow-2xl max-w-md w-full overflow-hidden flex flex-col border border-gray-200 dark:border-gray-700 animate-slide-up"
          >
            <!-- Header -->
            <div class="px-5 py-3.5 border-b border-gray-100 dark:border-gray-700 flex justify-between items-center bg-gray-50/70 dark:bg-gray-800/60">
              <div class="flex items-center gap-2">
                <div class="w-2 h-2 rounded-full bg-emerald-500" aria-hidden="true"></div>
                <h3 id="online-users-dialog-title" class="text-sm font-semibold text-gray-900 dark:text-gray-100">在线用户列表</h3>
              </div>
              <button
                type="button"
                aria-label="关闭在线用户列表"
                @click="showOnlineUsersDialog = false"
                class="rounded text-gray-400 hover:text-gray-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-gray-300 dark:hover:text-gray-200"
              >
                <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg>
              </button>
            </div>

            <!-- List -->
            <div class="flex-1 overflow-y-auto max-h-[60vh] p-4 custom-scrollbar">
              <div v-if="onlineUsersLoading" class="text-center py-10 text-gray-400 text-xs font-medium">
                正在加载在线用户…
              </div>
              <div v-else-if="onlineUsersError" class="text-center py-10">
                <p class="text-xs font-medium text-red-500">在线用户加载失败</p>
                <button
                  type="button"
                  class="mt-3 rounded-lg border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-gray-300 dark:border-gray-600 dark:text-gray-300 dark:hover:bg-gray-700"
                  @click="fetchOnlineUsers"
                >
                  重试
                </button>
              </div>
              <div v-else-if="onlineUsers.length === 0" class="text-center py-10 text-gray-400 text-xs font-medium">
                暂无在线用户信息
              </div>
              <div v-else class="space-y-2.5">
                <div v-for="user in onlineUsers" :key="user.user_id || user.user_name" class="flex items-center p-3 rounded-xl bg-gray-50/70 dark:bg-gray-900/50 border border-gray-100 dark:border-gray-800 transition-colors hover:border-gray-200">
                  <div class="w-9 h-9 rounded-full bg-primary/10 text-primary flex items-center justify-center font-semibold uppercase text-xs flex-shrink-0 leading-none">
                    {{ userInitialOf(user.real_name || user.user_name) }}
                  </div>
                  <div class="ml-3 flex-1 min-w-0">
                    <div class="flex items-center gap-2">
                      <span class="font-semibold text-sm text-gray-900 dark:text-gray-100 truncate">{{ user.real_name || user.user_name }}</span>
                      <span class="px-1.5 py-0.5 rounded text-[10px] font-medium border" :class="user.role === 'admin' ? 'bg-primary/10 text-primary border-primary/20' : 'bg-gray-100 text-gray-600 border-gray-200'">
                        {{ user.role === 'admin' ? '管理员' : '普通用户' }}
                      </span>
                    </div>
                    <div class="text-[11px] text-gray-400 font-mono mt-0.5 truncate">@{{ user.user_name }}</div>
                  </div>
                  <div class="flex flex-col items-end flex-shrink-0 text-right">
                    <div class="text-[11px] text-emerald-600 font-medium flex items-center gap-1">
                      <span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
                      在线
                    </div>
                    <span
                      class="text-[11px] text-gray-400 dark:text-gray-500 font-mono mt-0.5 tabular-nums"
                      :title="formatExactActiveTime(user.last_active)"
                    >
                      {{ formatActiveRelativeTime(user.last_active) }}
                    </span>
                  </div>
                </div>
              </div>
            </div>

            <!-- Footer -->
            <div class="px-5 py-3 bg-gray-50 dark:bg-gray-800/50 border-t border-gray-100 dark:border-gray-700 flex justify-between items-center text-xs text-gray-500">
              <span class="tabular-nums">共 {{ onlineUsers.length }} 位在线用户</span>
              <span class="text-[11px] text-gray-400">实时更新</span>
            </div>
          </div>
        </div>
      </transition>
    </teleport>

    <!-- Permissions Modal Removed -->
  </div>
</template>

<style scoped>
/* Page Transition - Optimized for stability */
.page-enter-active {
  transition: opacity 0.2s ease-out, transform 0.2s ease-out;
}

.page-leave-active {
  transition: opacity 0.15s ease-in, transform 0.15s ease-in;
}

.page-enter-from {
  opacity: 0;
  transform: translateY(4px);
}

.page-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

/* Sidebar Text Fade */
.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.15s ease;
}

.fade-enter-from,
.fade-leave-to {
  opacity: 0;
  width: 0; /* Helps collapse/expand smoothness for text */
}

.menu-group-enter-active,
.menu-group-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}

.menu-group-enter-from,
.menu-group-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

/* Dialog Animation */
.dialog-enter-active,
.dialog-leave-active {
  transition: opacity 0.3s ease;
}

.dialog-enter-from,
.dialog-leave-to {
  opacity: 0;
}

.dialog-enter-active > div,
.dialog-leave-active > div {
  transition: transform 0.3s ease, opacity 0.3s ease;
}

.dialog-enter-from > div,
.dialog-leave-to > div {
  transform: scale(0.9);
  opacity: 0;
}
</style>
