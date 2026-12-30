import { computed, onMounted, onUnmounted, ref, watch, type Ref } from "vue";
import {
  evaluateHostMessageTrust,
  parseOrigin,
  resolveHostTargetOrigin,
} from "@/utils/embedHostTrust";
import {
  buildContextUpdatedAck,
  type ContextUpdateAckOutcome,
} from "@/utils/embedBusinessContext";
import type { ToastType } from "@/composables/useToast";

export interface SavedReportFocusRequest {
  report_id: string;
  run_id: string;
  request_id: string;
  detail_tab?: "info" | "runs" | "subscription";
  run_now?: boolean;
}

export interface UseEmbedHostBridgeOptions {
  config: {
    instanceId: string;
    theme: string;
  };
  inputAreaRef: Ref<HTMLElement | null>;
  conversationId: Ref<string>;
  windowWidth: Ref<number>;
  isMobile: Ref<boolean>;
  showHistorySidebar: Ref<boolean>;
  urlAgentAccessError: Ref<any>;
  injectedContext: Ref<Record<string, any>>;
  /** 预览态是挂载后才解析的普通变量，必须用 getter 读取实时值，不能按值快照。 */
  getIsPreviewSession: () => boolean;
  normalizeEmbedInstanceId: (value: unknown) => string;
  getHasPermission: () => boolean;
  hasUserComposerDraft: () => boolean;
  showToast: (message: string, type?: ToastType, duration?: number) => number;
  openPortalDrawer: () => Promise<void> | void;
  handlePortalQuickQuestion: (query: string, action: "send" | "fill") => Promise<void> | void;
  onInitConfig: (data: Record<string, any>) => Promise<void> | void;
  /** 返回生效/被忽略的字段路径时，组件会回发 `CONTEXT_UPDATED` 回执。 */
  onMergeBusinessContext: (rawContext: unknown) => ContextUpdateAckOutcome | void;
  onStopGeneration: () => void;
  onAuthRecovered: () => Promise<void> | void;
  onResetSession: (newToken?: string, ticket?: string) => Promise<void> | void;
  onQuickQuestion: (command: string) => void;
  onOpenAccount: () => void;
}

export function useEmbedHostBridge(options: UseEmbedHostBridgeOptions) {
  // 允许向当前挂件发 postMessage 的宿主来源白名单；未配置时退回同源或告警 `ORIGIN_UNVERIFIED`。
  const hostAllowedOrigins = ref<string[]>([]);
  const hostOriginUnverifiedWarned = ref(false);
  const lastHostMessageOrigin = ref("");

  /** 当前页面自身的 origin（同源 iframe 场景的信任依据）。 */
  const selfOrigin = (): string => {
    try {
      return window.location.origin;
    } catch {
      return "";
    }
  };

  /** 解析当前挂件的真实宿主来源，用于 Ticket 兑换时进行白名单防盗链校验。 */
  const resolveCurrentHostOrigin = (explicitOrigin?: string): string => {
    const explicit = parseOrigin(explicitOrigin || "");
    if (explicit) return explicit;
    if (lastHostMessageOrigin.value) {
      const fromMsg = parseOrigin(lastHostMessageOrigin.value);
      if (fromMsg) return fromMsg;
    }
    if (typeof document !== "undefined" && document.referrer) {
      const fromReferrer = parseOrigin(document.referrer);
      if (fromReferrer) return fromReferrer;
    }
    if (typeof window !== "undefined" && window.location?.origin) {
      return parseOrigin(window.location.origin);
    }
    return "";
  };

  const postMessageToHost = (payload: any) => {
    if (options.config.instanceId) {
      payload.instance_id = options.config.instanceId;
    }
    window.parent?.postMessage(
      {
        source: "nanzi-agent-embed",
        ...payload,
      },
      resolveHostTargetOrigin({
        allowedOrigins: hostAllowedOrigins.value,
        referrer: document.referrer,
      }),
    );
  };

  /**
   * 判断这条消息是否来自可信宿主。
   *
   * 判定逻辑在 `@/utils/embedHostTrust`（纯函数，有 Node 行为测试）：这里只负责把
   * `event.source` 的比较结果与当前白名单喂进去，并在「未校验」时告警一次。
   */
  const isTrustedHostMessage = (event: MessageEvent): boolean => {
    const parent = window.parent;
    // `event.source` 是 WindowProxy，跨域也可直接比较同一性。
    //
    // 除了 `parent`，也接受 `top`：宿主把自己的页面再套一层 iframe（门户 → CRM 页 →
    // 挂件）时，有些实现会用顶层窗口直接给深层 iframe 发消息，此时 source 是 top。
    // 这不降低安全性——origin 校验仍然照常进行，只是不把「谁发的」限制得过窄。
    const fromParentWindow =
      !parent ||
      !event.source ||
      event.source === parent ||
      event.source === window ||
      event.source === window.top;

    const verdict = evaluateHostMessageTrust({
      origin: event.origin || "",
      fromParentWindow,
      selfOrigin: selfOrigin(),
      allowedOrigins: hostAllowedOrigins.value,
    });
    if (!verdict.trusted) return false;

    if (verdict.unverified && !hostOriginUnverifiedWarned.value) {
      hostOriginUnverifiedWarned.value = true;
      console.warn(
        "[Embed] 宿主未配置 allowed_origins，postMessage 来源未校验。请在签发 Ticket 时传入该参数。",
      );
      postMessageToHost({ type: "ORIGIN_UNVERIFIED", origin: event.origin });
    }
    return true;
  };

  /**
   * 上报「输入区在挂件视口里占掉的高度」，宿主据此给输入区让位。
   *
   * 为什么必须有这条上报：宿主 `Chat.vue` 的移动端左缘手势热区是**叠在 iframe 之上**的
   * 一层透明 div（`left:0; width:64px; top:48px`，触摸只有落在父页元素上整条手势序列才
   * 留得住，见该文件的详细取舍）。它把输入框左下的「+」号整块盖住了——+ 号实测占
   * 25–57px，正好落在 0–64px 里，于是点击被宿主吞掉、挂件里的 button 根本收不到 click，
   * 表现为「移动端点加号没反应」（同一个洞也盖住了 + 菜单左起那一段和输入框左端）。
   *
   * 为什么用实测值而不是写死常量：附件 chip、图像参数标签、多行输入、软键盘弹出都会
   * 改变这块的高度，写死一个数必然在某个状态下重新压到控件上。
   * 用 `innerHeight - rect.top` 而不是 `offsetHeight`：需要让开的是「从输入区顶边到视口
   * 底边」的整段，容器自身的 padding/margin 与键盘引起的视口收缩都算在里面。
   */
  let composerHeightObserver: ResizeObserver | null = null;
  let composerHeightFrame = 0;
  let reportedComposerHeight = -1;

  const reportComposerHeight = () => {
    if (composerHeightFrame) return;
    composerHeightFrame = requestAnimationFrame(() => {
      composerHeightFrame = 0;
      // 只有被宿主 iframe 嵌入时才需要上报（直开 /embed/chat 没有宿主热区可让位）；
      // 直开时 parent === self，发出去只会绕回自己的 message 监听器，白跑一遍校验。
      if (window.parent === window) return;
      const el = options.inputAreaRef.value;
      if (!el) return;
      // 零尺寸守卫：元素不在布局里（首帧、`display:none` 祖先、bFCache 恢复）时
      // getBoundingClientRect 全零，会让 top=0 → 上报「整个视口都是输入区」，
      // 宿主把热区压成一条窄缝。宁可不报，等下一次 ResizeObserver 回调纠正。
      const areaRect = el.getBoundingClientRect();
      if (!areaRect.height) return;
      // 输入区自身顶边，再取所有「向上弹出的输入区浮层」（加号菜单等，带
      // `data-composer-overlay`）的顶边里更靠上的那个：浮层同样会被宿主热区压住左缘。
      let top = areaRect.top;
      document.querySelectorAll<HTMLElement>("[data-composer-overlay]").forEach((overlay) => {
        const rect = overlay.getBoundingClientRect();
        if (rect.height > 0) top = Math.min(top, rect.top);
      });
      const height = Math.round(window.innerHeight - top);
      if (!Number.isFinite(height) || height <= 0) return;
      // 同值不重报：流式生成时输入区每秒可能量几十次，没必要刷宿主
      if (height === reportedComposerHeight) return;
      reportedComposerHeight = height;
      postMessageToHost({ type: "COMPOSER_HEIGHT", height });
    });
  };

  /**
   * 输入区浮层（加号菜单）开合：`absolute` 浮层不改变输入区尺寸，ResizeObserver 收不到，
   * 靠 ChatInput 播报的这条事件补测一次。展开动画是 `scale-95 → scale-100`，动画中间量到
   * 的顶边偏低，所以等动画结束再补一帧。
   */
  let composerOverlayRetryTimer: ReturnType<typeof setTimeout> | null = null;
  const handleComposerOverlayChanged = () => {
    reportComposerHeight();
    if (composerOverlayRetryTimer) clearTimeout(composerOverlayRetryTimer);
    composerOverlayRetryTimer = setTimeout(() => {
      composerOverlayRetryTimer = null;
      reportComposerHeight();
    }, 220);
  };

  watch(options.inputAreaRef, (el, prev) => {
    if (prev) composerHeightObserver?.unobserve(prev);
    composerHeightObserver?.disconnect();
    composerHeightObserver = null;
    if (!el) {
      // 输入区消失（鉴权失败、权限被收回、切走视图）：必须显式报 0，告诉宿主
      // 「这里没有输入区，不需要让位」。不报的话宿主的 composerHeight 会一直停在
      // 上一次的值，左缘手势永久少掉那一截可用高度。
      if (window.parent !== window && reportedComposerHeight !== 0) {
        reportedComposerHeight = 0;
        postMessageToHost({ type: "COMPOSER_HEIGHT", height: 0 });
      }
      return;
    }
    composerHeightObserver = new ResizeObserver(reportComposerHeight);
    composerHeightObserver.observe(el);
    reportComposerHeight();
  });

  onMounted(() => {
    // 转屏 / 软键盘弹出会让视口高度变化，但输入区自身尺寸不一定变 → 单独补一次测量
    window.addEventListener("resize", reportComposerHeight);
    window.addEventListener("orientationchange", reportComposerHeight);
    window.addEventListener("nanzi:composer-overlay-changed", handleComposerOverlayChanged);
  });

  onUnmounted(() => {
    window.removeEventListener("resize", reportComposerHeight);
    window.removeEventListener("orientationchange", reportComposerHeight);
    window.removeEventListener("nanzi:composer-overlay-changed", handleComposerOverlayChanged);
    composerHeightObserver?.disconnect();
    composerHeightObserver = null;
    if (composerHeightFrame) {
      cancelAnimationFrame(composerHeightFrame);
      composerHeightFrame = 0;
    }
    if (composerOverlayRetryTimer) {
      clearTimeout(composerOverlayRetryTimer);
      composerOverlayRetryTimer = null;
    }
  });

  /**
   * 移动端「双击挂件标题栏 → 开/关平台顶栏」。
   *
   * 判定口径与原来的宿主实现一致（300ms 窗口 + 10px 落点容差），并排除按钮自身：
   * 连点「退出」两下不能被当成「双击标题栏」。
   */
  const HEADER_DOUBLE_TAP_WINDOW = 300;
  const HEADER_DOUBLE_TAP_SLOP = 10;
  /** 与宿主热区的断点一致（`lg:hidden` = <1024px），否则 640–1023px 的窄窗会丢掉这个入口 */
  const isHostGestureWidth = computed(() => options.windowWidth.value < 1024);
  /**
   * 桌面端左缘极简历史微把手显隐条件：
   * - 移动端（<640px）或历史侧栏已展开时不显示；
   * - 被嵌入在 iframe 内且处于宿主左缘手势热区断点（<1024px，见 Chat.vue `lg:hidden`）时也不显示：
   *   父页 0–64px 透明热区会挡住 hover 展开，此时用户直接点右上角显式历史按钮或按 ⌘H。
   */
  const showHistoryEdgeHandle = computed(() => {
    // 鉴权失败 / 智能体不可访问时，整块会话被 z-50 错误遮罩盖住；微把手若还留在 DOM 里，
    // 键盘 Tab 会落到一个被遮罩挡住的隐形按钮上（用户看到的是「焦点凭空消失」）。
    if (!options.getHasPermission() || options.urlAgentAccessError.value) return false;
    if (options.isMobile.value || options.showHistorySidebar.value) return false;
    const isEmbeddedInIframe = typeof window !== "undefined" && window.parent !== window;
    if (isEmbeddedInIframe && isHostGestureWidth.value) return false;
    return true;
  });

  let headerLastTapAt = 0;
  let headerLastTapX = 0;
  let headerLastTapY = 0;

  const handleHeaderTap = (event: MouseEvent) => {
    // 未被嵌入（直开 /embed/chat）时没有平台顶栏可切，不必上报
    if (!isHostGestureWidth.value || window.parent === window) return;
    const target = event.target as HTMLElement | null;
    // `[data-header-popover]`：header 里挂的浮层（进行中会话）本身在 header 的 DOM 内，
    // 浮层里的标题/分组文字不是按钮，双击它们不该被当成「双击标题栏」。
    if (
      target?.closest(
        "button, a, input, textarea, select, [role='button'], [data-header-popover]",
      )
    ) {
      return;
    }
    const now = Date.now();
    const nearLast =
      Math.abs(event.clientX - headerLastTapX) <= HEADER_DOUBLE_TAP_SLOP &&
      Math.abs(event.clientY - headerLastTapY) <= HEADER_DOUBLE_TAP_SLOP;
    if (now - headerLastTapAt <= HEADER_DOUBLE_TAP_WINDOW && nearLast) {
      // 消费掉这次配对，避免三连击被判定成「两次双击」
      headerLastTapAt = 0;
      postMessageToHost({ type: "TOGGLE_TOPBAR" });
      return;
    }
    headerLastTapAt = now;
    headerLastTapX = event.clientX;
    headerLastTapY = event.clientY;
  };

  /**
   * 会话建立 / 切换时把会话 ID 同步给宿主。
   *
   * 用户模式把「任务」做成主入口：侧栏需要知道「当前停在哪条会话」才能高亮，也需要
   * 在新建会话后把新任务插进列表。挂件里的 conversationId 变化但宿主 URL 不会自动
   * 更新，所以这里主动上报一次；宿主只在 URL 里还没有这个 ID 时写回，避免回环。
   */
  watch(
    options.conversationId,
    (id) => {
      const target = String(id || "").trim();
      if (!target) return;
      postMessageToHost({ type: "CONVERSATION_ACTIVE", conversation_id: target });
    },
    { immediate: true },
  );

  const savedReportFocusRequest = ref<SavedReportFocusRequest | null>(null);
  let savedReportFocusSequence = 0;
  const openSavedReportFromHost = (target: any) => {
    if (!target?.report_id) return;
    const requestId = String(
      target.request_id || `embed-report-${Date.now().toString(36)}-${++savedReportFocusSequence}`,
    );
    if (savedReportFocusRequest.value?.request_id === requestId) return;
    savedReportFocusRequest.value = {
      report_id: String(target.report_id),
      run_id: String(target.run_id || ""),
      request_id: requestId,
      ...(target.detail_tab ? { detail_tab: target.detail_tab } : {}),
      ...(target.run_now ? { run_now: true } : {}),
    };
    setTimeout(() => void options.openPortalDrawer(), 0);
  };

  /**
   * 宿主经 `INIT_CONFIG` 下发的门户快捷提问——**排队到主初始化完成后才发**。
   *
   * 旧实现用 `setTimeout(..., 0)` 把它排进宏任务，误以为这样能「等 initChat 先跑」：
   * `setTimeout 0` 只让出一个宏任务，提问实际会插进 `initChat()` 的 `validateToken()`
   * 网络往返里。随后 `initChat` 的首屏历史加载对空会话执行 `messages.value = []`
   * （见 `fetchConversationHistory` 首屏分支），刚上屏的提问气泡就会被整体清掉——
   * 只能靠流式快照恢复兜底，快照尚未写入时表现为「点了没反应」。
   */
  let pendingHostPortalQuestion: {
    query: string;
    action: "send" | "fill";
    requestId: string;
  } | null = null;
  /** 已消费的宿主门户提问请求号：宿主重推 `INIT_CONFIG`（agent 切换、重试握手）时不重复发送。 */
  const handledHostPortalRequestIds = new Set<string>();
  /**
   * `initChat` 首屏历史落地信号，供门户提问排队项等待。
   * 为 `null` 表示本轮初始化没有历史请求（无会话 / 提前返回），排队项可直接发。
   */
  let initialHistorySettled: Promise<void> | null = null;
  const setInitialHistorySettled = (promise: Promise<void> | null) => {
    initialHistorySettled = promise;
  };
  /** 排队项等待首屏历史的上限：历史接口慢或挂住时不能让提问永远发不出去。 */
  const HOST_PORTAL_QUESTION_HISTORY_WAIT_MS = 5000;

  /** 把宿主下发的门户提问收进队列；重复请求号直接丢弃。 */
  const queueHostPortalQuestion = (payload: Record<string, any> | null | undefined) => {
    const query = String(payload?.query || "").trim();
    if (!query) return;
    const requestId =
      String(payload?.request_id || "").trim() ||
      // 宿主未给请求号时退回「问题内容」做幂等键：同一次握手重推同一问题不应发两次
      `host-portal-${query}`;
    if (handledHostPortalRequestIds.has(requestId)) return;
    pendingHostPortalQuestion = {
      query,
      action: payload?.action === "fill" ? "fill" : "send",
      requestId,
    };
  };

  /** 先到先得地等首屏历史落地，超时则放行（宁可早发，也不能吞掉用户的点击）。 */
  const waitInitialHistorySettled = async () => {
    const settled = initialHistorySettled;
    if (!settled) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    try {
      await Promise.race([
        settled.catch(() => undefined),
        new Promise<void>((resolve) => {
          timer = setTimeout(resolve, HOST_PORTAL_QUESTION_HISTORY_WAIT_MS);
        }),
      ]);
    } finally {
      if (timer) clearTimeout(timer);
    }
  };

  /** 主初始化结束后消费排队项。认证失败的握手一律丢弃，不把问题打进未登录会话。 */
  const flushPendingHostPortalQuestion = async () => {
    const pending = pendingHostPortalQuestion;
    pendingHostPortalQuestion = null;
    if (!pending) return;
    if (!options.getHasPermission()) return;
    handledHostPortalRequestIds.add(pending.requestId);
    // 幂等集合只服务于单次页面生命周期，正常只会有一两个元素；留一个上限防止异常膨胀。
    if (handledHostPortalRequestIds.size > 50) handledHostPortalRequestIds.clear();
    // 「填入」只写输入框：用户若已开始打字，不能把草稿顶掉。
    if (pending.action === "fill" && options.hasUserComposerDraft()) {
      options.showToast("输入框已有内容，门户问题未填入", "info");
      return;
    }
    try {
      await waitInitialHistorySettled();
      await options.handlePortalQuickQuestion(pending.query, pending.action);
    } catch (error) {
      console.warn("[Init] Deferred host portal question failed", error);
    }
  };

  // 同源宿主（仅平台聊天页主 iframe）的移动端顶边锚点需要与 iframe 顶部底色一致：
  // 1. 仅在父页处于 `/dashboard/chat` 且非预览态时写入，避免 WidgetDebugger 等预览 iframe 污染主界面；
  // 2. 随 `config.theme` 响应式同步（含默认浅色兜底）并在卸载时清理，避免切入浅色个人中心残留黑条。
  const canSyncParentChatTopBg = (): boolean => {
    if (options.getIsPreviewSession()) return false;
    try {
      if (!window.parent || window.parent === window) return false;
      const parentPath = String(window.parent.location?.pathname || "");
      return parentPath.startsWith("/dashboard/chat");
    } catch {
      return false;
    }
  };
  const syncParentChatTopBg = (theme: string) => {
    if (!canSyncParentChatTopBg()) return;
    try {
      window.parent.document.documentElement.style.setProperty(
        "--chat-iframe-top-bg",
        theme === "dark" ? "#111827" : "#ffffff",
      );
    } catch {
      // 跨域宿主不允许访问 parent document；此时宿主没有平台锚点，忽略即可。
    }
  };
  const resetParentChatTopBg = () => {
    if (!canSyncParentChatTopBg()) return;
    try {
      window.parent.document.documentElement.style.removeProperty("--chat-iframe-top-bg");
    } catch {
      // 忽略跨域访问异常
    }
  };

  const applyTheme = (theme: string, styleVars?: Record<string, string>) => {
    const root = document.documentElement;
    // 状态与 class 必须同源：宿主 postMessage（SET_THEME）和服务端配置都会直接调
    // 这里、绕过 setTheme。不同步 config.theme 的话，设置面板的选中态会和页面实际
    // 渲染的主题脱钩——显示「深色」高亮、页面却按浅色渲染。
    options.config.theme = theme;
    if (theme === "dark") {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
    if (styleVars) {
      Object.entries(styleVars).forEach(([key, value]) => {
        root.style.setProperty(key, value);
      });
    }
    syncParentChatTopBg(theme);
  };

  // 「状态 → class」的声明式兜底。
  // applyTheme 是命令式入口，而它历史上有多条调用路径（宿主 postMessage、服务端配置、
  // URL query）；只要有一条路径只改了状态、或 class 被别处覆盖，页面就会停在「深色状态
  // + 浅色底」的错位画面——Tailwind 的 dark: 变体是 `:is(.dark *)` **后代**选择器，根
  // 容器自己的深色背景恰恰依赖 <html> 上有 .dark 祖先，没有它就只有子元素变浅、底色仍白，
  // 也就是用户看到的「一片白雾、内容隐约可见」。这里把映射钉成单向：config.theme 是唯一
  // 事实源，<html>.dark 永远跟随，任何路径改了状态都会重新对齐。
  watch(
    () => options.config.theme,
    (theme) => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      syncParentChatTopBg(theme);
    },
    { immediate: true },
  );
  onUnmounted(() => {
    resetParentChatTopBg();
  });

  /**
   * 合并宿主下发的业务上下文并回执。无论成功、payload 非法还是合并异常都必须回发
   * `CONTEXT_UPDATED`：宿主（尤其组件调试台）否则只能靠猜，用户会以为按钮没生效。
   */
  const applyHostBusinessContext = (
    via: "UPDATE_CONTEXT" | "SYNC_STATE",
    rawContext: unknown,
  ) => {
    if (!rawContext || typeof rawContext !== "object" || Array.isArray(rawContext)) {
      postMessageToHost(buildContextUpdatedAck(via, null, "invalid_payload"));
      return;
    }
    try {
      const result = options.onMergeBusinessContext(rawContext);
      postMessageToHost(buildContextUpdatedAck(via, result || null));
    } catch (error) {
      console.warn("[Embed] 合并宿主业务上下文失败:", error);
      postMessageToHost(buildContextUpdatedAck(via, null, "merge_failed"));
    }
  };

  const handlePostMessage = (event: MessageEvent) => {
    // 来源校验必须早于任何字段读取：这条消息可能带着 token / ticket / business_context。
    if (!isTrustedHostMessage(event)) {
      console.warn("[Embed] 已忽略不可信来源的 postMessage:", event.origin);
      return;
    }
    if (event.origin) {
      lastHostMessageOrigin.value = event.origin;
    }
    const data = event.data;
    if (!data || typeof data !== "object") return;
    const messageInstanceId = options.normalizeEmbedInstanceId(data.instance_id);
    if (
      messageInstanceId &&
      options.config.instanceId &&
      messageInstanceId !== options.config.instanceId
    ) {
      return; // Ignore messages for other instances
    }
    switch (data.type) {
      case "INIT_CONFIG":
        void options.onInitConfig(data);
        break;
      case "OPEN_SAVED_REPORT":
        openSavedReportFromHost(data.open_saved_report);
        break;
      case "SYNC_STATE":
        // Host syncing page state (e.g. current URL, selected item)
        applyHostBusinessContext("SYNC_STATE", data.payload);
        break;
      case "UPDATE_CONTEXT":
        applyHostBusinessContext("UPDATE_CONTEXT", data.payload || data.context);
        break;
      case "SET_THEME":
        applyTheme(data.theme, data.styleVars);
        break;
      case "STOP_GENERATION":
        options.onStopGeneration();
        postMessageToHost({ type: "GENERATION_STOPPED" });
        break;
      case "AUTH_RECOVERED":
        void options.onAuthRecovered();
        break;
      case "CLEAR_SESSION":
        void options.onResetSession();
        break;
      case "RESET_SESSION":
        void options.onResetSession(data.new_token || data.token, data.ticket);
        break;
      case "SEND_COMMAND":
        if (data.command) {
          options.onQuickQuestion(data.command);
        }
        break;
      case "OPEN_ACCOUNT":
        // 宿主（网页面板移动端右侧把手）要求切到「我的账号」。与「更多 → 我的账号」
        // 走同一跳转：/embed/personal 与本页同 layout、同为 public，iframe 内 SPA 切换即可，
        // 不需要重新加载挂件。
        options.onOpenAccount();
        break;
    }
  };

  return {
    hostAllowedOrigins,
    hostOriginUnverifiedWarned,
    lastHostMessageOrigin,
    selfOrigin,
    resolveCurrentHostOrigin,
    isTrustedHostMessage,
    postMessageToHost,
    reportComposerHeight,
    handleComposerOverlayChanged,
    isHostGestureWidth,
    showHistoryEdgeHandle,
    handleHeaderTap,
    savedReportFocusRequest,
    openSavedReportFromHost,
    setInitialHistorySettled,
    queueHostPortalQuestion,
    waitInitialHistorySettled,
    flushPendingHostPortalQuestion,
    applyTheme,
    canSyncParentChatTopBg,
    syncParentChatTopBg,
    resetParentChatTopBg,
    handlePostMessage,
  };
}
