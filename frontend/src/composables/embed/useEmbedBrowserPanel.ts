import { nextTick, onUnmounted, ref, watch, type Ref } from "vue";
import axios from "@/utils/axios";
import { isAuthError, isAuthExpired } from "@/utils/authSessionEvents";
import { isBrowserOpenableUrl } from "@/utils/messageBrowserLinks";
import type { ToastType } from "@/composables/useToast";

export type BrowserApprovalMode = "guarded" | "autopilot";

const BROWSER_IDLE_REFRESH_INTERVAL_MS = 60_000;
const BROWSER_OPEN_CONFLICT_MAX_RETRIES = 2;
const BROWSER_OPEN_CONFLICT_RETRY_DELAY_MS = 3000;

export interface UseEmbedBrowserPanelOptions {
  config: {
    token: string;
  };
  userInput: Ref<string>;
  chatInputRef: Ref<any>;
  getConversationId: () => string;
  getHasPermission: () => boolean;
  getAccountInfo: () => any;
  getCurrentUser: () => any;
  embedAuthHeaders: () => Record<string, string> | undefined;
  showToast: (message: string, type?: ToastType, duration?: number) => number;
}

export function useEmbedBrowserPanel(options: UseEmbedBrowserPanelOptions) {
  const browserPanelVisible = ref(false);
  const browserSessionId = ref<string | null>(null);
  /**
   * 浏览器会话空闲快照（与沙箱那套同名字段，复用 utils/sandboxIdle 的文案）。
   *
   * 面板只负责展示：倒计时由面板按「快照 + 抓取时刻」本地推进，这里负责在打开、
   * 续期、以及面板可见期间定时回源校准。
   */
  const browserIdleSnapshot = ref<Record<string, unknown> | null>(null);
  const browserIdleCapturedAt = ref(0);
  let browserIdleRefreshTimer: ReturnType<typeof setInterval> | null = null;
  let browserOpenConflictTimer: ReturnType<typeof setTimeout> | null = null;

  const browserViewerToken = ref<string | null>(null);
  const browserApprovalMode = ref<BrowserApprovalMode>("autopilot");
  const browserPinned = ref(true);
  const browserPanelOpening = ref(false);
  const browserEnvironmentError = ref<string | null>(null);
  const browserRefreshSignal = ref(0);
  const webPreviewVisible = ref(false);
  const webPreviewUrl = ref<string | null>(null);
  let browserOpenGeneration = 0;
  let browserAttachSeq = 0;
  let browserOpenConflictRetries = 0;
  let attachingBrowserSession: {
    id: number;
    sessionId: string;
    generation: number | undefined;
    promise: Promise<boolean>;
  } | null = null;

  /** 异步动作返回时确认仍指向同一个浏览器会话；换身份会清空 sessionId，新会话 id 也不同。 */
  const isBrowserSessionCurrent = (sessionId: string) => browserSessionId.value === sessionId;

  const clearBrowserOpenConflictTimer = () => {
    if (browserOpenConflictTimer !== null) {
      clearTimeout(browserOpenConflictTimer);
      browserOpenConflictTimer = null;
    }
  };

  const hasValidAuthCredentials = (): boolean => {
    return Boolean(
      options.config.token
      || options.getHasPermission()
      || options.getAccountInfo()
      || options.getCurrentUser(),
    );
  };

  const applyBrowserIdleSnapshot = (data: unknown) => {
    if (!data || typeof data !== "object") return;
    const payload = data as Record<string, unknown>;
    const known =
      typeof payload.idle_seconds === "number" || typeof payload.idle_seconds_left === "number";
    browserIdleSnapshot.value = known ? payload : null;
    browserIdleCapturedAt.value = Date.now();
  };

  const stopBrowserIdleRefresh = () => {
    if (browserIdleRefreshTimer) {
      clearInterval(browserIdleRefreshTimer);
      browserIdleRefreshTimer = null;
    }
  };

  const refreshBrowserIdle = async () => {
    const sessionId = browserSessionId.value;
    if (!sessionId || document.hidden || isAuthExpired() || !hasValidAuthCredentials()) return;
    try {
      const response = await axios.get(
        `/api/v1/chat/browser/sessions/${encodeURIComponent(sessionId)}`,
        { headers: options.embedAuthHeaders() },
      );
      if (browserSessionId.value !== sessionId || !browserPanelVisible.value) return;
      applyBrowserIdleSnapshot(response.data);
    } catch (error: any) {
      if (isAuthError(error)) {
        stopBrowserIdleRefresh();
        return;
      }
      // 空闲计时拿不到不影响使用：面板退回「已连接，可人工接管」并可点重试。
      // 但仍要留痕——此处一度静默，导致「有时有倒计时、有时没有」没法定位。
      console.debug?.('[browser] 空闲计时拉取失败', error?.response?.status ?? error);
    }
  };

  /** 「保持活跃」：只刷新服务端空闲计时，不执行任何页面动作 */
  const keepBrowserActive = async () => {
    const sessionId = browserSessionId.value;
    if (!sessionId) return;
    try {
      const response = await axios.post(
        `/api/v1/chat/browser/sessions/${encodeURIComponent(sessionId)}/touch`,
        {},
        { headers: options.embedAuthHeaders() },
      );
      if (!isBrowserSessionCurrent(sessionId)) return;
      if (!browserPanelVisible.value) return;
      applyBrowserIdleSnapshot(response.data);
      options.showToast("已保持活跃：空闲计时重新开始", "success");
    } catch (error: any) {
      if (!isBrowserSessionCurrent(sessionId)) return;
      if (!browserPanelVisible.value) return;
      const detail = error?.response?.data?.detail;
      options.showToast(
        typeof detail === "string" ? detail : String(detail?.message || "保持活跃失败，请稍后再试"),
        "error",
      );
    }
  };

  /**
   * 启动/重建浏览器空闲计时轮询。认证恢复时需要独立调用：watch 只盯 visible 与 sessionId，
   * 这两个值在令牌过期前后不变，不主动重建就会一直停在 401 时被停掉的状态。
   */
  const startBrowserIdleRefresh = () => {
    stopBrowserIdleRefresh();
    if (!browserPanelVisible.value || !browserSessionId.value) return;
    if (document.hidden || isAuthExpired()) return;
    void refreshBrowserIdle();
    browserIdleRefreshTimer = setInterval(() => {
      if (isAuthExpired()) {
        stopBrowserIdleRefresh();
        return;
      }
      if (document.hidden) return;
      void refreshBrowserIdle();
    }, BROWSER_IDLE_REFRESH_INTERVAL_MS);
  };

  /**
   * 面板可见期间每 60 秒回源校准一次空闲快照。
   *
   * 为什么需要：倒计时靠本地时钟推进，用户挂着面板半小时会和真实值漂移；而「会话到底被
   * 回收了没有」也只有回源才知道（清理是服务端 60 秒一轮的巡检）。
   */
  // 同时盯 visible 与 sessionId：AI 调 browser_open 自动弹面板时，面板先可见、会话 id 后到，
  // 只盯 visible 会漏掉这一路（用户表现为「有时有倒计时、有时没有」）。
  watch(
    () => [browserPanelVisible.value, browserSessionId.value] as const,
    ([visible, sessionId]) => {
      stopBrowserIdleRefresh();
      if (!visible || !sessionId) {
        browserIdleSnapshot.value = null;
        return;
      }
      startBrowserIdleRefresh();
    },
  );

  onUnmounted(() => {
    stopBrowserIdleRefresh();
    clearBrowserOpenConflictTimer();
    browserOpenGeneration += 1;
  });

  const attachBrowserSession = async (
    sessionId: string,
    approvalMode?: string,
    openingGeneration?: number,
  ): Promise<boolean> => {
    if (!sessionId) return false;
    // 同会话幂等守卫：browser_open 提前推流 + 工具返回兜底推送会连续到达两次 browser_session，
    // 已附着且面板可见时直接复用当前 WebSocket 连接，不再重申 viewer-token 造成闪断重连。
    if (
      browserSessionId.value === sessionId &&
      browserViewerToken.value &&
      browserPanelVisible.value
    ) {
      if (approvalMode === "guarded" || approvalMode === "autopilot") {
        browserApprovalMode.value = approvalMode;
      }
      browserPinned.value = true;
      return true;
    }
    if (
      attachingBrowserSession &&
      attachingBrowserSession.sessionId === sessionId &&
      attachingBrowserSession.generation === openingGeneration
    ) {
      return attachingBrowserSession.promise;
    }
    if (!hasValidAuthCredentials()) {
      options.showToast("浏览器需要有效的登录凭证", "warning");
      return false;
    }
    const attachId = ++browserAttachSeq;
    const runAttach = (async (): Promise<boolean> => {
      try {
        const tokenResponse = await axios.post(
          `/api/v1/chat/browser/sessions/${encodeURIComponent(sessionId)}/viewer-token`,
          {},
          { headers: options.embedAuthHeaders() },
        );
        if (openingGeneration !== undefined && openingGeneration !== browserOpenGeneration) {
          return false;
        }
        browserSessionId.value = sessionId;
        browserViewerToken.value = tokenResponse.data.token;
        browserApprovalMode.value = approvalMode === "guarded" ? "guarded" : "autopilot";
        browserPinned.value = true;
        browserPanelVisible.value = true;
        void refreshBrowserIdle();
        return true;
      } catch (error: any) {
        if (openingGeneration !== undefined && openingGeneration !== browserOpenGeneration) {
          return false;
        }
        const detail = String(error?.response?.data?.detail || "");
        // 只有后端显式标记"环境未就绪"（或详情里明确是 Playwright/Chromium 缺失）才展示安装引导：
        // 普通 503（启动失败、人工接管冲突等）必须按真实原因提示，不能一律甩安装步骤
        const isEnvironmentFailure =
          String(error?.response?.headers?.["x-browser-error"] || "") === "environment_not_ready" ||
          /playwright|chromium|install-deps|运行环境未就绪/i.test(detail);
        if (isEnvironmentFailure) {
          browserEnvironmentError.value =
            detail || "服务端浏览器环境未就绪，请检查 Playwright/Chromium 安装状态";
          browserPanelVisible.value = true;
        } else {
          options.showToast(detail || "连接服务端浏览器失败", "error");
        }
        return false;
      } finally {
        if (attachingBrowserSession?.id === attachId) {
          attachingBrowserSession = null;
        }
      }
    })();
    attachingBrowserSession = {
      id: attachId,
      sessionId,
      generation: openingGeneration,
      promise: runAttach,
    };
    return runAttach;
  };

  const openBrowserPanel = async () => {
    if (browserPanelOpening.value) return;
    if (browserSessionId.value && browserViewerToken.value) {
      browserPanelVisible.value = true;
      void refreshBrowserIdle();
      return;
    }
    if (!hasValidAuthCredentials()) {
      options.showToast("浏览器需要有效的登录凭证", "warning");
      return;
    }
    clearBrowserOpenConflictTimer();
    const generation = ++browserOpenGeneration;
    browserPanelOpening.value = true;
    browserPanelVisible.value = true;
    browserEnvironmentError.value = null;
    try {
      const cid = options.getConversationId();
      const sessionResponse = await axios.post(
        "/api/v1/chat/browser/sessions/open",
        { url: "https://www.baidu.com/", conversation_id: cid || undefined },
        { headers: options.embedAuthHeaders() },
      );
      if (generation !== browserOpenGeneration) return;
      const session = sessionResponse.data;
      browserEnvironmentError.value = null;
      browserOpenConflictRetries = 0;
      const attached = await attachBrowserSession(session.id, session.approval_mode, generation);
      if (!attached && generation === browserOpenGeneration) browserPanelVisible.value = false;
    } catch (error: any) {
      if (generation !== browserOpenGeneration) return;
      const detail = String(error?.response?.data?.detail || "");
      const status = Number(error?.response?.status || 0);
      // 409 = AI 正在解算验证码、其他操作短暂让行（唯一来源，见后端注释）。它属于
      // 「几秒后自愈」的忙碌冲突，且此时面板没打开、用户也没有可点的释放按钮，
      // 所以自动等几秒重开；超过重试上限才按普通失败提示。
      if (status === 409 && browserOpenConflictRetries < BROWSER_OPEN_CONFLICT_MAX_RETRIES) {
        browserOpenConflictRetries += 1;
        browserPanelOpening.value = false;
        options.showToast(
          detail || `AI 正在识别验证码，${BROWSER_OPEN_CONFLICT_RETRY_DELAY_MS / 1000} 秒后自动重试…`,
          "warning",
        );
        browserOpenConflictTimer = setTimeout(() => {
          browserOpenConflictTimer = null;
          if (generation !== browserOpenGeneration) return;
          void openBrowserPanel();
        }, BROWSER_OPEN_CONFLICT_RETRY_DELAY_MS);
        return;
      }
      // 重试用尽：清零计数，保证用户下次手动打开仍有完整的自动重试机会
      browserOpenConflictRetries = 0;
      // 只有后端显式标记"环境未就绪"（或详情里明确是 Playwright/Chromium 缺失）才展示安装引导：
      // 普通 503（启动失败、人工接管冲突等）必须按真实原因提示，不能一律甩安装步骤
      const isEnvironmentFailure =
        String(error?.response?.headers?.["x-browser-error"] || "") === "environment_not_ready" ||
        /playwright|chromium|install-deps|运行环境未就绪/i.test(detail);
      if (isEnvironmentFailure) {
        browserEnvironmentError.value =
          detail || "服务端浏览器环境未就绪，请检查 Playwright/Chromium 安装状态";
        browserPanelVisible.value = true;
      } else {
        browserPanelVisible.value = false;
        options.showToast(detail || "打开服务端浏览器失败", "error");
      }
    } finally {
      if (generation === browserOpenGeneration) browserPanelOpening.value = false;
    }
  };

  const handleOpenWebPreviewUrl = (url: string) => {
    if (!isBrowserOpenableUrl(url)) return;
    browserPanelVisible.value = false;
    webPreviewUrl.value = url;
    webPreviewVisible.value = true;
  };

  const closeWebPreviewPanel = () => {
    webPreviewVisible.value = false;
    webPreviewUrl.value = null;
  };

  const handleBrowserCropAskAi = async ({
    image,
    question,
  }: {
    image: string;
    question: string;
  }) => {
    options.userInput.value = question;
    if (image && options.chatInputRef.value?.addBase64Image) {
      await options.chatInputRef.value.addBase64Image(image, `browser_crop_${Date.now()}.png`);
    }
    options.showToast("已自动将截图附加至提问框并填入问题，可直接发送", "success");
    nextTick(() => {
      options.chatInputRef.value?.focus?.();
    });
  };

  const closeBrowserPanel = () => {
    clearBrowserOpenConflictTimer();
    browserOpenConflictRetries = 0;
    browserOpenGeneration += 1;
    browserPanelOpening.value = false;
    browserPanelVisible.value = false;
  };

  const closeBrowserSession = async (destroyProfile: boolean = false) => {
    const sessionId = browserSessionId.value;
    if (!sessionId || typeof window === "undefined") return;
    clearBrowserOpenConflictTimer();
    browserOpenConflictRetries = 0;
    browserOpenGeneration += 1;
    browserPanelOpening.value = false;
    try {
      await axios.delete(
        `/api/v1/chat/browser/sessions/${encodeURIComponent(sessionId)}?destroy_profile=${destroyProfile ? "true" : "false"}`,
        { headers: options.embedAuthHeaders() },
      );
      if (!isBrowserSessionCurrent(sessionId)) return;
      browserPanelVisible.value = false;
      browserSessionId.value = null;
      browserViewerToken.value = null;
      browserIdleSnapshot.value = null;
      browserIdleCapturedAt.value = 0;
      if (destroyProfile) {
        options.showToast("浏览器会话已结束，重置登录与本地缓存成功", "success");
      } else {
        options.showToast("浏览器会话已结束，Profile 和 Cookie 已保留", "success");
      }
    } catch (error: any) {
      if (!isBrowserSessionCurrent(sessionId)) return;
      options.showToast(error?.response?.data?.detail || "结束浏览器会话失败", "error");
    }
  };

  const toggleBrowserPanel = () => {
    if (browserPanelVisible.value) {
      closeBrowserPanel();
    } else {
      void openBrowserPanel();
    }
  };

  const updateBrowserApprovalMode = async (mode: BrowserApprovalMode) => {
    const sessionId = browserSessionId.value;
    if (!sessionId) return;
    const previous = browserApprovalMode.value;
    browserApprovalMode.value = mode;
    try {
      await axios.put(
        `/api/v1/chat/browser/sessions/${encodeURIComponent(sessionId)}/policy`,
        { approval_mode: mode },
        { headers: options.embedAuthHeaders() },
      );
    } catch (error: any) {
      if (!isBrowserSessionCurrent(sessionId)) return;
      browserApprovalMode.value = previous;
      options.showToast(error?.response?.data?.detail || "切换浏览器动作模式失败", "error");
    }
  };

  const getBrowserOpenGeneration = () => browserOpenGeneration;

  /** 换身份时彻底断开上一位用户的浏览器/网页预览现场，避免继续展示对方画面或转发输入。 */
  const resetBrowserPanelForIdentityChange = () => {
    clearBrowserOpenConflictTimer();
    stopBrowserIdleRefresh();
    browserOpenGeneration += 1;
    browserOpenConflictRetries = 0;
    browserPanelVisible.value = false;
    browserPanelOpening.value = false;
    browserSessionId.value = null;
    browserViewerToken.value = null;
    browserIdleSnapshot.value = null;
    browserIdleCapturedAt.value = 0;
    browserEnvironmentError.value = null;
    webPreviewVisible.value = false;
    webPreviewUrl.value = null;
  };

  return {
    browserPanelVisible,
    browserSessionId,
    browserIdleSnapshot,
    browserIdleCapturedAt,
    browserViewerToken,
    browserApprovalMode,
    browserPinned,
    browserPanelOpening,
    browserEnvironmentError,
    browserRefreshSignal,
    webPreviewVisible,
    webPreviewUrl,
    applyBrowserIdleSnapshot,
    stopBrowserIdleRefresh,
    startBrowserIdleRefresh,
    refreshBrowserIdle,
    keepBrowserActive,
    hasValidAuthCredentials,
    attachBrowserSession,
    openBrowserPanel,
    handleOpenWebPreviewUrl,
    closeWebPreviewPanel,
    handleBrowserCropAskAi,
    closeBrowserPanel,
    closeBrowserSession,
    toggleBrowserPanel,
    updateBrowserApprovalMode,
    getBrowserOpenGeneration,
    resetBrowserPanelForIdentityChange,
  };
}
