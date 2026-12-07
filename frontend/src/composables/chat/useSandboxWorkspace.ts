import { ref, computed, watch, onUnmounted, type Ref } from "vue";
import axios from "axios";
import {
  parseSandboxIdleSnapshot,
  type SandboxIdleSnapshot,
} from "../../utils/sandboxIdle";

export type SandboxWorkspaceStatus = "idle" | "starting" | "stopping" | "running" | "error";

/** 沙箱策略只消费这三个字段。 */
type SandboxUsageSlice = {
  // 宿主的快照里这些字段可能是 null（后端未配置时回 null），按可空声明
  sandbox_policy?: string | null;
  sandbox_auto_warm?: boolean | null;
  sandbox_idle_minutes?: number | null;
};

/**
 * contextUsage 的只读视图。
 *
 * 宿主传的是完整的 token 用量快照（十几个字段），而 `Ref<T>` 的 value 可写、
 * 类型不协变，宽对象的 Ref 赋不进窄对象的 Ref。这里只用只读结构声明，
 * 天然按协变匹配——宿主不必为自己的 Ref 改类型。
 * 本文件对它是只读消费（仅 `.value?.xxx`），所以只读视图足够。
 */
type ContextUsageView = { readonly value: SandboxUsageSlice | null | undefined };

/**
 * 只读字符串视图（智能体 id / 版本 id 这类"宿主算好、这里只读"的值）。
 *
 * 与 ``ContextUsageView`` 同理：可写 ``Ref`` 的类型不协变，宽对象赋不进窄结构，
 * 用只读视图声明可以让宿主直接传 ``computed`` 而不必为这里改类型。
 */
type ReadonlyStringView = { readonly value: string | null | undefined };

export interface UseSandboxWorkspaceOptions {
  conversationId: Ref<string | null | undefined>;
  contextUsage: ContextUsageView;
  /**
   * 本会话将要使用的智能体（与发消息时请求体里的 ``agent_id`` 同源）。
   *
   * 沙箱身份 = 用户 + 技能集合令牌，而令牌由「这个智能体的技能白名单」算出。不传时后端
   * 只能反查「会话最近一次执行的智能体」（新会话还会回落到默认主智能体）——本轮若走的是
   * 另一个智能体，预热建的那台和实际要用的那台就不是同一台容器：预热白建、还白占资源到
   * 空闲回收。传上去只是"提示"，后端解析不到时会静默回落到原口径。
   */
  agentId?: ReadonlyStringView;
  /** 调试页可能跑未发布版本；与执行侧 ``version_id`` 同源，优先于 ``agentId``。 */
  agentVersionId?: ReadonlyStringView;
  /** 凭据渲染回调；门户认证已由同源 HttpOnly Cookie 承载，调用方可不再提供 */
  authHeaders?: () => Record<string, string> | undefined;
  isProcessing?: Ref<boolean>;
  remoteRunActive?: Ref<boolean>;
  /** 移动端空间有限：自动预热完成仍用 toast，不挂气泡（气泡会压住输入区） */
  preferToast?: Ref<boolean>;
  showToast: (msg: string, type?: "success" | "error" | "info" | "warning") => void;
}

export function useSandboxWorkspace(options: UseSandboxWorkspaceOptions) {
  const {
    conversationId,
    contextUsage,
    agentId,
    agentVersionId,
    authHeaders,
    isProcessing = ref(false),
    remoteRunActive = ref(false),
    preferToast,
    showToast,
  } = options;

  const sandboxWorkspaceStatus = ref<SandboxWorkspaceStatus>("idle");
  const sandboxWorkspaceStatusLoaded = ref(false);
  const sandboxWorkspaceError = ref("");
  const sandboxWorkspaceInstanceId = ref<string | null>(null);
  const sandboxWorkspaceStartedAt = ref<string | null>(null);
  const sandboxWorkspaceUptimeSeconds = ref<number | null>(null);
  /**
   * 空闲计时（「已空闲多久 / 还剩多久回收」）。
   *
   * 后端给的是**某一刻**的快照，而界面要逐秒递减才不误导，所以这里保存原始值 +
   * 抓取时刻，对外用 computed 按本地时钟推进；每次回源（刷新 / 轮询 / 续期）重新校准。
   */
  const sandboxIdleRaw = ref<SandboxIdleSnapshot | null>(null);
  const sandboxIdleCapturedAt = ref(0);
  const sandboxIdleClock = ref(Date.now());
  const sandboxTouching = ref(false);
  const showSandboxStopConfirm = ref(false);
  /** 手动刷新（GET /status）进行中：供刷新按钮转圈与防重复点击，与容器 starting/stopping 无关 */
  const sandboxWorkspaceRefreshing = ref(false);
  const showDockerTerminal = ref(false);
  const showK8sTerminal = ref(false);

  /** 抓取至今经过的秒数（执行中不推进：心跳在刷新，计时本就该停住） */
  const sandboxIdleElapsed = computed(() =>
    sandboxIdleRaw.value?.busy
      ? 0
      : Math.max(0, Math.floor((sandboxIdleClock.value - sandboxIdleCapturedAt.value) / 1000)),
  );

  const sandboxIdleSeconds = computed<number | null>(() => {
    const raw = sandboxIdleRaw.value?.idleSeconds;
    if (raw === null || raw === undefined) return null;
    return raw + sandboxIdleElapsed.value;
  });

  const sandboxIdleSecondsLeft = computed<number | null>(() => {
    const raw = sandboxIdleRaw.value?.idleSecondsLeft;
    if (raw === null || raw === undefined) return null;
    return Math.max(0, raw - sandboxIdleElapsed.value);
  });

  const sandboxEffectiveIdleSeconds = computed<number | null>(
    () => sandboxIdleRaw.value?.effectiveIdleSeconds ?? null,
  );
  const sandboxIdleMultiplier = computed<number>(() => sandboxIdleRaw.value?.idleMultiplier ?? 1);
  const sandboxIdleRefcount = computed<number>(() => sandboxIdleRaw.value?.refcount ?? 0);
  const sandboxBusy = computed<boolean>(() => sandboxIdleRaw.value?.busy === true);
  const sandboxIdleKnown = computed<boolean>(() => sandboxIdleRaw.value?.known === true);
  const sandboxLastUsedAt = computed<string | null>(() => sandboxIdleRaw.value?.lastUsedAt ?? null);

  /** 把一次状态/touch 响应里的空闲字段收进本地快照，并重置本地时钟基点。 */
  const applySandboxIdlePayload = (data: any) => {
    const snapshot = parseSandboxIdleSnapshot(data);
    // ensure / restart / stop 这些响应本来就不带空闲字段：直接返回，别把上一次的快照清掉
    // ——清零会让浮标在预热刚完成时闪回「只报阈值」的降级态。
    if (!snapshot.known) return;
    sandboxIdleRaw.value = snapshot;
    sandboxIdleCapturedAt.value = Date.now();
    sandboxIdleClock.value = sandboxIdleCapturedAt.value;
  };

  const effectiveSandboxPolicy = computed(() =>
    String(contextUsage.value?.sandbox_policy || "").trim().toLowerCase(),
  );

  const sandboxBackend = computed<"docker" | "k8s">(() =>
    effectiveSandboxPolicy.value === "k8s" ? "k8s" : "docker",
  );

  const isSandboxWorkspacePolicy = computed(() => {
    const policy = effectiveSandboxPolicy.value;
    return policy === "docker" || policy === "k8s";
  });

  const sandboxWorkspaceBaseEndpoint = computed(() =>
    sandboxBackend.value === "k8s"
      ? "/api/v1/sandbox/k8s/workspace"
      : "/api/v1/sandbox/docker/workspace",
  );

  const instanceIdFromData = (data: any): string | null =>
    sandboxBackend.value === "k8s"
      ? (data?.pod_name ?? null)
      : (data?.container_id ?? null);

  /**
   * ensure 请求里要带的「本会话智能体提示」。
   *
   * 服务端拿它按该智能体的技能白名单算技能集合令牌，预热出来的才是这一轮真正会用的那台
   * 沙箱。两个字段都可缺省：缺省时后端保持原有"会话最近一次执行历史 → 默认主智能体"的
   * 反查口径，行为与改造前完全一致（所以旧宿主/旧集成不必跟着改）。
   */
  const buildAgentHintPayload = (): Record<string, string> => {
    const payload: Record<string, string> = {};
    const agent = String(agentId?.value ?? "").trim();
    if (agent) payload.agent_id = agent;
    const version = String(agentVersionId?.value ?? "").trim();
    if (version) payload.version_id = version;
    return payload;
  };

  /** 自动预热的去重键：会话 + 后端 + 智能体口径。同会话切了智能体后仍需再预热一次。 */
  const autoWarmScopeKey = (): string =>
    [
      conversationId.value,
      sandboxBackend.value,
      String(agentId?.value ?? "").trim(),
      String(agentVersionId?.value ?? "").trim(),
    ].join("::");

  const mapSandboxStatus = (raw: string): SandboxWorkspaceStatus => {
    if (raw === "running") return "running";
    if (raw === "starting") return "starting";
    if (raw === "stopping") return "stopping";
    if (raw === "error") return "error";
    return "idle";
  };

  const resetSandboxWorkspaceState = () => {
    sandboxWorkspaceStatus.value = "idle";
    sandboxWorkspaceStatusLoaded.value = false;
    sandboxWorkspaceError.value = "";
    sandboxWorkspaceInstanceId.value = null;
    sandboxWorkspaceStartedAt.value = null;
    sandboxWorkspaceUptimeSeconds.value = null;
    sandboxIdleRaw.value = null;
    sandboxIdleCapturedAt.value = 0;
  };

  let sandboxStatusRefreshInFlight = false;
  //: 本地/内网接口常在几十毫秒内返回，转圈会一闪而过；给一个最短可见时长，让"点到了"这件事可见。
  const SANDBOX_REFRESH_MIN_SPIN_MS = 400;

  const refreshSandboxWorkspaceStatus = async (showFeedback = false) => {
    if (!isSandboxWorkspacePolicy.value || !conversationId.value) return;
    if (sandboxStatusRefreshInFlight) {
      // 防重入要保留，但不能静默：再点一次时给一句反馈，否则用户会以为"点了没反应"
      if (showFeedback) showToast("正在刷新沙箱状态，请稍候…", "info");
      return;
    }
    sandboxStatusRefreshInFlight = true;
    sandboxWorkspaceRefreshing.value = true;
    const requestedConversationId = conversationId.value;
    const spinStartedAt = Date.now();
    try {
      const response = await axios.get(
        `${sandboxWorkspaceBaseEndpoint.value}/status`,
        {
          params: { conversation_id: requestedConversationId },
          headers: authHeaders?.(),
        },
      );
      if (conversationId.value !== requestedConversationId) return;
      const data = response.data?.data ?? response.data;
      sandboxWorkspaceInstanceId.value = instanceIdFromData(data);
      sandboxWorkspaceStartedAt.value = data?.started_at || null;
      sandboxWorkspaceUptimeSeconds.value = typeof data?.uptime_seconds === "number" ? data.uptime_seconds : null;
      applySandboxIdlePayload(data);
      sandboxWorkspaceStatus.value = mapSandboxStatus(String(data?.status || "idle"));
      sandboxWorkspaceError.value = "";
      if (showFeedback) {
        if (sandboxWorkspaceStatus.value === "running") {
          const shortId = (sandboxWorkspaceInstanceId.value || "").slice(0, 12);
          showToast(shortId ? `沙箱运行中 (${shortId})` : "沙箱运行中", "success");
        } else if (sandboxWorkspaceStatus.value === "starting") {
          showToast("沙箱启动中，请稍候...", "info");
        } else {
          showToast("沙箱状态已刷新：尚未启动", "info");
        }
      }
    } catch (error: any) {
      if (conversationId.value !== requestedConversationId) return;
      const detail = error?.response?.data?.detail;
      sandboxWorkspaceError.value = typeof detail === "string"
        ? detail
        : String(detail?.message || error?.message || "沙箱状态查询失败");
      sandboxWorkspaceStatus.value = "error";
      sandboxWorkspaceStartedAt.value = null;
      sandboxWorkspaceUptimeSeconds.value = null;
      if (showFeedback) {
        showToast(sandboxWorkspaceError.value, "error");
      }
    } finally {
      if (conversationId.value === requestedConversationId) {
        sandboxWorkspaceStatusLoaded.value = true;
      }
      // 转圈至少可见 SANDBOX_REFRESH_MIN_SPIN_MS，否则接口太快时看不出刷新发生过；
      // 只对手动刷新生效——watch/polling 触发的内部刷新是流程的一环（后面还紧跟自动预热），
      // 不该为了动画被拖慢。
      if (showFeedback) {
        const elapsed = Date.now() - spinStartedAt;
        if (elapsed < SANDBOX_REFRESH_MIN_SPIN_MS) {
          await new Promise((resolve) =>
            setTimeout(resolve, SANDBOX_REFRESH_MIN_SPIN_MS - elapsed),
          );
        }
      }
      sandboxWorkspaceRefreshing.value = false;
      sandboxStatusRefreshInFlight = false;
    }
  };

  let isPollingRunning = false;

  const pollSandboxWorkspaceUntilRunning = async (
    cid: string,
    opts: {
      readyToast?: boolean;
      readyMessage?: string;
      onReady?: () => void;
      /** 单独控制超时提示：自动预热成功时不打扰，但卡住 60 秒仍然要让人知道 */
      timeoutToast?: boolean;
    } = {},
  ) => {
    if (isPollingRunning) return;
    isPollingRunning = true;
    const { readyToast = true, readyMessage = "沙箱已就绪", onReady, timeoutToast = readyToast } = opts;
    const MAX_ATTEMPTS = 30; // 60s
    try {
      for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        if (conversationId.value !== cid) return;
        try {
          const response = await axios.get(
            `${sandboxWorkspaceBaseEndpoint.value}/status`,
            { params: { conversation_id: cid }, headers: authHeaders?.() },
          );
          const data = response.data?.data ?? response.data;
          const mapped = mapSandboxStatus(String(data?.status || "idle"));
          sandboxWorkspaceStatus.value = mapped;
          sandboxWorkspaceInstanceId.value = instanceIdFromData(data);
          sandboxWorkspaceStartedAt.value = data?.started_at || null;
          sandboxWorkspaceUptimeSeconds.value = typeof data?.uptime_seconds === "number"
            ? data.uptime_seconds
            : null;
      applySandboxIdlePayload(data);
          if (mapped === "running") {
            if (readyToast) {
              showToast(readyMessage, "success");
            }
            onReady?.();
            return;
          }
          if (mapped === "error") {
            return;
          }
        } catch {
          // 单次查询失败不中断轮询
        }
      }
      if (conversationId.value === cid && sandboxWorkspaceStatus.value !== "running") {
        if (timeoutToast) {
          // 文案按后端区分：docker 场景说「Pod」会让用户以为去查错了对象
          showToast(
            sandboxBackend.value === "k8s"
              ? "Pod 仍在创建中（可能镜像拉取较慢），可稍后点「刷新」查看"
              : "容器仍在启动中（可能镜像拉取较慢），可稍后点「刷新」查看",
            "info",
          );
        }
      }
    } finally {
      isPollingRunning = false;
    }
  };

  let autoWarmedConversationKey = "";

  // 沙箱就绪的提示不用 toast（移动端除外），改为挂在输入框上下文用量浮标上的气泡：
  // 用户顺着尖角就知道去那里看沙箱状态。3 秒后自动收起，也能手动关。
  const sandboxWarmHintVisible = ref(false);
  const sandboxWarmHintTitle = ref("沙箱已预热就绪");
  const sandboxWarmHintSubtitle = ref("点这里查看运行状态");
  let sandboxWarmHintTimer: ReturnType<typeof setTimeout> | null = null;
  const dismissSandboxWarmHint = () => {
    if (sandboxWarmHintTimer) {
      clearTimeout(sandboxWarmHintTimer);
      sandboxWarmHintTimer = null;
    }
    sandboxWarmHintVisible.value = false;
  };
  const showSandboxWarmHint = (options?: {
    title?: string;
    subtitle?: string;
    /** 移动端 toast 文案；缺省用 title */
    toastMessage?: string;
  }) => {
    const title = options?.title || "沙箱已预热就绪";
    // 移动端空间有限：气泡会盖住输入区，退回顶部 toast
    if (preferToast?.value) {
      showToast(options?.toastMessage || title, "success");
      return;
    }
    dismissSandboxWarmHint();
    sandboxWarmHintTitle.value = title;
    sandboxWarmHintSubtitle.value = options?.subtitle || "点这里查看运行状态";
    sandboxWarmHintVisible.value = true;
    sandboxWarmHintTimer = setTimeout(dismissSandboxWarmHint, 3000);
  };

  const maybeAutoWarmSandbox = async () => {
    if (!isSandboxWorkspacePolicy.value || !conversationId.value) return;
    if (isProcessing.value || remoteRunActive.value) return;
    if (!sandboxWorkspaceStatusLoaded.value) return;
    if (contextUsage.value?.sandbox_auto_warm === false) return;
    const status = sandboxWorkspaceStatus.value;
    if (status === "running" || status === "starting" || status === "error") return;
    const key = autoWarmScopeKey();
    if (autoWarmedConversationKey === key) return;
    autoWarmedConversationKey = key;
    try {
      const response = await axios.post(
        `${sandboxWorkspaceBaseEndpoint.value}/ensure`,
        { conversation_id: conversationId.value, ...buildAgentHintPayload(), auto_warm: true },
        { headers: authHeaders?.() },
      );
      const data = response.data?.data ?? response.data;
      if (data?.auto_warm_disabled) {
        sandboxWorkspaceStatus.value = "idle";
        return;
      }
      const mapped = mapSandboxStatus(String(data?.status || "idle"));
      sandboxWorkspaceStatus.value = mapped;
      sandboxWorkspaceInstanceId.value = instanceIdFromData(data);
      sandboxWorkspaceStartedAt.value = data?.started_at || null;
      sandboxWorkspaceUptimeSeconds.value = typeof data?.uptime_seconds === "number"
        ? data.uptime_seconds
        : null;
      applySandboxIdlePayload(data);
      if (mapped === "running") {
        showSandboxWarmHint();
      } else {
        // 预热中不打扰：输入框里的沙箱状态本身就在显示「创建中」，再弹 toast 只是噪音
        void pollSandboxWorkspaceUntilRunning(String(conversationId.value), {
          readyToast: false,
          readyMessage: "沙箱环境已预热就绪",
          onReady: showSandboxWarmHint,
          timeoutToast: true,
        });
      }
    } catch {
      // 自动预热静默
    }
  };

  const ensureSandboxWorkspace = async () => {
    if (!isSandboxWorkspacePolicy.value || !conversationId.value) return;
    if (sandboxWorkspaceStatus.value === "starting") return;
    const requestedConversationId = conversationId.value;
    sandboxWorkspaceStatus.value = "starting";
    sandboxWorkspaceError.value = "";
    try {
      const response = await axios.post(
        `${sandboxWorkspaceBaseEndpoint.value}/ensure`,
        { conversation_id: requestedConversationId, ...buildAgentHintPayload() },
        { headers: authHeaders?.() },
      );
      if (conversationId.value !== requestedConversationId) return;
      const data = response.data?.data ?? response.data;
      const mapped = mapSandboxStatus(String(data?.status || "idle"));
      if (mapped === "error") {
        throw new Error("沙箱未返回运行中状态");
      }
      sandboxWorkspaceInstanceId.value = instanceIdFromData(data);
      sandboxWorkspaceStartedAt.value = data?.started_at || null;
      sandboxWorkspaceUptimeSeconds.value = typeof data?.uptime_seconds === "number" ? data.uptime_seconds : 0;
      applySandboxIdlePayload(data);
      sandboxWorkspaceStatus.value = mapped;
      showToast(mapped === "starting" ? "沙箱启动中..." : "沙箱已启动", mapped === "starting" ? "info" : "success");
      if (mapped !== "running") {
        void pollSandboxWorkspaceUntilRunning(requestedConversationId);
      }
    } catch (error: any) {
      if (conversationId.value !== requestedConversationId) return;
      const detail = error?.response?.data?.detail;
      sandboxWorkspaceError.value = typeof detail === "string"
        ? detail
        : String(detail?.message || error?.message || "沙箱启动失败");
      sandboxWorkspaceStatus.value = "error";
      showToast(sandboxWorkspaceError.value, "error");
    }
  };

  const openDockerTerminal = () => {
    if (sandboxWorkspaceStatus.value !== "running") {
      showToast("沙箱未在运行中，请先启动", "warning");
      return;
    }
    if (sandboxBackend.value === "k8s") {
      showK8sTerminal.value = true;
      return;
    }
    if (sandboxBackend.value === "docker") {
      showDockerTerminal.value = true;
      return;
    }
    showToast("当前沙箱不支持终端", "warning");
  };

  const stopSandboxWorkspace = async () => {
    if (!isSandboxWorkspacePolicy.value || !conversationId.value) return;
    if (sandboxWorkspaceStatus.value === "stopping" || sandboxWorkspaceStatus.value === "starting") return;
    const requestedConversationId = conversationId.value;
    sandboxWorkspaceStatus.value = "stopping";
    sandboxWorkspaceError.value = "";
    try {
      await axios.post(
        `${sandboxWorkspaceBaseEndpoint.value}/stop`,
        { conversation_id: requestedConversationId },
        { headers: authHeaders?.() },
      );
      if (conversationId.value !== requestedConversationId) return;
      sandboxWorkspaceStatus.value = "idle";
      sandboxWorkspaceInstanceId.value = null;
      sandboxWorkspaceStartedAt.value = null;
      sandboxWorkspaceUptimeSeconds.value = null;
      sandboxWorkspaceError.value = "";
      showToast(sandboxBackend.value === "k8s" ? "Kubernetes 沙箱 Pod 已停止" : "Docker 沙箱容器已关机停止", "info");
    } catch (error: any) {
      if (conversationId.value !== requestedConversationId) return;
      const detail = error?.response?.data?.detail;
      const msg = typeof detail === "string"
        ? detail
        : String(detail?.message || error?.message || "停止沙箱失败");
      sandboxWorkspaceStatus.value = "running";
      showToast(msg, "error");
    }
  };

  const handleStopSandboxWorkspaceRequest = () => {
    if (sandboxBackend.value === "k8s") {
      showSandboxStopConfirm.value = true;
    } else {
      void stopSandboxWorkspace();
    }
  };

  const confirmStopSandboxWorkspace = async () => {
    showSandboxStopConfirm.value = false;
    await stopSandboxWorkspace();
  };

  const restartSandboxWorkspace = async () => {
    if (!isSandboxWorkspacePolicy.value || !conversationId.value) return;
    if (sandboxWorkspaceStatus.value === "starting") return;
    const requestedConversationId = conversationId.value;
    sandboxWorkspaceStatus.value = "starting";
    sandboxWorkspaceError.value = "";
    try {
      const response = await axios.post(
        `${sandboxWorkspaceBaseEndpoint.value}/restart`,
        { conversation_id: requestedConversationId },
        { headers: authHeaders?.() },
      );
      if (conversationId.value !== requestedConversationId) return;
      const data = response.data?.data ?? response.data;
      const mapped = mapSandboxStatus(String(data?.status || "idle"));
      sandboxWorkspaceInstanceId.value = instanceIdFromData(data);
      sandboxWorkspaceStartedAt.value = data?.started_at || null;
      sandboxWorkspaceUptimeSeconds.value = typeof data?.uptime_seconds === "number" ? data.uptime_seconds : 0;
      applySandboxIdlePayload(data);
      sandboxWorkspaceStatus.value = mapped;
      const shortId = (sandboxWorkspaceInstanceId.value || "").slice(0, 12);
      const restartMsg = sandboxBackend.value === "k8s"
        ? (shortId ? `Kubernetes 沙箱 Pod 已重启 (${shortId})` : "Kubernetes 沙箱 Pod 已重启")
        : (shortId ? `Docker 沙箱已重启 (${shortId})` : "Docker 沙箱已重启");
      showToast(restartMsg, "success");
    } catch (error: any) {
      if (conversationId.value !== requestedConversationId) return;
      const detail = error?.response?.data?.detail;
      sandboxWorkspaceError.value = typeof detail === "string"
        ? detail
        : String(detail?.message || error?.message || "沙箱重启失败");
      sandboxWorkspaceStatus.value = "error";
      showToast(sandboxWorkspaceError.value, "error");
    }
  };

  watch(
    [conversationId, effectiveSandboxPolicy],
    async ([conversation, policy], previous) => {
      const previousConversation = String(previous?.[0] || "");
      const previousPolicy = String(previous?.[1] || "");
      if (
        !isSandboxWorkspacePolicy.value
        || !conversation
        || conversation !== previousConversation
        || policy !== previousPolicy
      ) {
        resetSandboxWorkspaceState();
        if (isSandboxWorkspacePolicy.value && conversation) {
          await refreshSandboxWorkspaceStatus();
          void maybeAutoWarmSandbox();
        }
      }
    },
    { immediate: true },
  );

  /**
   * 「保持活跃」：把空闲计时重置到现在。
   *
   * 只刷新 last_used，不建容器、不执行命令；后端有最小间隔（默认 60 秒），被限频时把
   * 后端给的等待秒数原样告诉用户——只说「操作失败」会让人以为按钮坏了。
   */
  const keepSandboxAlive = async () => {
    if (!isSandboxWorkspacePolicy.value || sandboxTouching.value) return;
    sandboxTouching.value = true;
    try {
      const response = await axios.post(
        `${sandboxWorkspaceBaseEndpoint.value}/touch`,
        {},
        { headers: authHeaders?.() },
      );
      const data = response.data?.data ?? response.data;
      applySandboxIdlePayload(data);
      if (data?.touched) {
        showToast("已保持活跃：空闲计时重新开始", "success");
      } else {
        showToast("当前没有运行中的沙箱，无需续期", "info");
      }
    } catch (error: any) {
      const detail = error?.response?.data?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : String(detail?.message || "保持活跃失败，请稍后再试");
      showToast(message, "error");
    } finally {
      sandboxTouching.value = false;
    }
  };

  // 空闲倒计时必须逐秒递减：面板开着 10 分钟而数字不动，比不显示更误导。
  // 用本地时钟推进而不是每秒请求一次——回源只发生在刷新 / 轮询 / 续期时。
  let sandboxIdleTicker: ReturnType<typeof setInterval> | null = null;
  if (typeof window !== "undefined") {
    sandboxIdleTicker = setInterval(() => {
      sandboxIdleClock.value = Date.now();
    }, 1000);
  }

  onUnmounted(() => {
    isPollingRunning = false;
    if (sandboxIdleTicker) {
      clearInterval(sandboxIdleTicker);
      sandboxIdleTicker = null;
    }
    if (sandboxWarmHintTimer) {
      clearTimeout(sandboxWarmHintTimer);
      sandboxWarmHintTimer = null;
    }
  });

  return {
    sandboxWorkspaceStatus,
    sandboxWorkspaceStatusLoaded,
    sandboxWorkspaceError,
    sandboxWorkspaceInstanceId,
    sandboxWorkspaceStartedAt,
    sandboxWorkspaceUptimeSeconds,
    sandboxIdleSeconds,
    sandboxIdleSecondsLeft,
    sandboxEffectiveIdleSeconds,
    sandboxIdleMultiplier,
    sandboxIdleRefcount,
    sandboxBusy,
    sandboxIdleKnown,
    sandboxLastUsedAt,
    sandboxTouching,
    keepSandboxAlive,
    effectiveSandboxPolicy,
    sandboxBackend,
    isSandboxWorkspacePolicy,
    sandboxWorkspaceBaseEndpoint,
    showSandboxStopConfirm,
    showDockerTerminal,
    showK8sTerminal,
    resetSandboxWorkspaceState,
    refreshSandboxWorkspaceStatus,
    sandboxWorkspaceRefreshing,
    pollSandboxWorkspaceUntilRunning,
    maybeAutoWarmSandbox,
    sandboxWarmHintVisible,
    sandboxWarmHintTitle,
    sandboxWarmHintSubtitle,
    showSandboxWarmHint,
    dismissSandboxWarmHint,
    ensureSandboxWorkspace,
    openDockerTerminal,
    handleStopSandboxWorkspaceRequest,
    confirmStopSandboxWorkspace,
    stopSandboxWorkspace,
    restartSandboxWorkspace,
  };
}
