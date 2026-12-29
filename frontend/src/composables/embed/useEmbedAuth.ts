import { computed, onUnmounted, ref, watch, type Ref } from "vue";
import axios from "@/utils/axios";
import { isAuthExpired, markAuthExpired } from "@/utils/authSessionEvents";
import { createEmbedAuthRecoveryController } from "@/utils/authRecovery";
import { clearWorkspacePathExistsCache } from "@/utils/workspacePathExists";

/** 认证失败原因，决定「无访问权限」遮罩展示哪种提示。
 *
 * 原先该遮罩只有一句硬编码的「认证失败，请检查您的账号是否有权限访问！」，无论失败
 * 原因是什么都显示它。对最常见的 Ticket 一次性核销场景（用户只是按了 F5）这是**误导**：
 * ticket 已被 `GETDEL` 原子核销，用户去检查账号权限、改角色配置都**不可能解决**，
 * 真正该做的是回到宿主系统重新进入。这里按真实原因分派文案，每条都给出下一步动作。
 */
export type AuthFailureReason =
  | "invalid_ticket"
  | "origin_not_allowed"
  | "missing_token"
  | "invalid_token"
  | "no_session"
  | "validation_failed"
  | "";

export interface UseEmbedAuthOptions {
  config: {
    token: string;
  };
  initConfigReceived: Ref<boolean>;
  hostAllowedOrigins: Ref<string[]>;
  lastHostMessageOrigin: Ref<string>;
  lastSessionCookieIssued: Ref<boolean>;
  urlPinnedAgentKey: Ref<string>;
  currentUser: Ref<any>;
  accountInfo: Ref<any>;
  resolveCurrentHostOrigin: (explicitOrigin?: string) => string;
  postMessageToHost: (payload: any) => void;
  applyIntegrationAgentLock: (agentId: string) => void;
  applyInitConfigPayload: (data: Record<string, any>) => void;
  flushPendingHostPortalQuestion: () => Promise<void>;
  bumpConversationInitializationGeneration: () => void;
  cancelPendingUrlTokenInitialization: () => void;
  maybeStripUrlAfterSessionReady: () => void;
  persistEmbedSession: (token: string) => boolean;
  readEmbedSession: () => string;
  clearEmbedSession: () => void;
  identityKeyFromUserData: (data: any) => string;
  currentIdentityKey: () => string;
  reconcileIdentityChange?: () => void;
  haltBackgroundPollingForAuthExpired: (options?: { notifyHost?: boolean }) => void;
  initChat: (options?: { skipAuth?: boolean; forceNewSession?: boolean }) => Promise<
    "settled" | "superseded"
  >;
  isEmbedUnmounted: () => boolean;
}

export function useEmbedAuth(options: UseEmbedAuthOptions) {
  /** ticket 兑换失败的具体原因，供失败界面区分文案。
   *
   * - `origin_not_allowed`：403，来源不被该票的 `allowed_origins` 允许。这是**可修复**的
   *   接入配置问题（调整白名单或换用受信来源重试），票据在后端已不再被消耗。
   * - `ticket_invalid`：400/网络异常，票不存在、已过期或已被使用，需要重新签发。
   *
   * 两者此前共用同一句「该凭证为一次性使用…」，把「域名白名单不匹配」误报成「票被用过了」，
   * 直接把排查方向带偏。
   */
  const ticketExchangeFailureReason = ref<"" | "origin_not_allowed" | "ticket_invalid">("");

  /** 把 ticket 兑换的失败原因映射为界面/宿主可区分的失败原因。
   *
   * 403（来源不匹配）与 400（票已失效）是完全不同的故障：前者改配置就能好，后者必须重签。
   */
  const resolveTicketFailureReason = (): AuthFailureReason =>
    ticketExchangeFailureReason.value === "origin_not_allowed"
      ? "origin_not_allowed"
      : "invalid_ticket";

  const EXPLICIT_AUTH_FAILURE_REASONS = new Set<AuthFailureReason>([
    "invalid_ticket",
    "origin_not_allowed",
    "missing_token",
    "invalid_token",
  ]);

  /**
   * 尚未通过服务端校验的显式候选 token（URL ?token= / INIT_CONFIG token / resetSession）。
   * 校验通过前只暂存此处，不提前写入 config.token，避免触发 watch(config.token) 在校验前
   * 并发发出业务请求返回 401 而广播 AUTH_EXPIRED。
   */
  const pendingExplicitToken = ref("");
  /** 显式 token 校验被拒后置真：即使 clearActiveCredentials() 清空了 config.token，也不得回落同源 Cookie。 */
  const explicitTokenRejected = ref(false);

  const isExplicitTicketFailureActive = () =>
    latestAuthIntentKey.startsWith("ticket:") && Boolean(ticketExchangeFailureReason.value);

  const isExplicitTokenFailureActive = () =>
    latestAuthIntentKey.startsWith("token:") && explicitTokenRejected.value;

  const isExplicitCredentialFailureActive = () =>
    isExplicitTicketFailureActive() || isExplicitTokenFailureActive();

  const hasExplicitPendingToken = () => Boolean(pendingExplicitToken.value.trim());

  const setPendingExplicitToken = (token: string) => {
    // 仅暂存待校验候选 token：校验完成前绝不提前清空已生效的 config.token / axios 头 /
    // sessionStorage，避免宿主重推 INIT_CONFIG({ token }) 时出现无凭据真空窗口导致 401。
    explicitTokenRejected.value = false;
    pendingExplicitToken.value = String(token || "").trim();
  };

  /**
   * 显式凭据（ticket / token）校验或兑换失败时清空上一位用户的凭据与身份现场，
   * 杜绝旧 token / sessionStorage / currentUser 残留并在后续恢复路径里复活。
   */
  const clearActiveCredentials = () => {
    pendingExplicitToken.value = "";
    options.config.token = "";
    delete axios.defaults.headers.common["Authorization"];
    delete axios.defaults.headers.common["X-API-Key"];
    options.clearEmbedSession();
    options.lastSessionCookieIssued.value = false;
    options.accountInfo.value = null;
    options.currentUser.value = null;
  };

  /** 显式 token 被拒（含空白 token 或校验失败）：置拒签标记并清理活跃凭据，禁止后续回落同源 Cookie。 */
  const markExplicitTokenRejected = () => {
    explicitTokenRejected.value = true;
    clearActiveCredentials();
  };

  // State
  const hasPermission = ref(true); // Default to true, strictly controlled by validateToken
  // 必须在同步 setup 作用域注册 watch，确保组件卸载时自动清理（放在 onMounted 内会泄漏）
  watch(hasPermission, (allowed) => {
    if (!allowed) {
      // 显式凭据明确被拒（invalid_ticket / origin_not_allowed / missing_token / invalid_token）
      // 或 strict 模式尚在等待宿主下发 INIT_CONFIG：此时只做本地停表，不得向宿主补发 AUTH_EXPIRED，
      // 否则同源门户宿主探活 Cookie 后会回发 AUTH_RECOVERED，把失败的显式凭据逆转放行（fail-open），
      // 或在尚未下发凭据时误报会话过期。
      if (
        isAwaitingHostInitConfig.value
        || EXPLICIT_AUTH_FAILURE_REASONS.has(authFailureReason.value)
        || isExplicitCredentialFailureActive()
      ) {
        options.haltBackgroundPollingForAuthExpired({ notifyHost: false });
        return;
      }
      // 运行时校验失败/会话过期：置全局失效态并通知宿主做门户侧核验，
      // 不能只在本地悄悄停表（否则宿主永远不知道该探测主会话并引导重新登录）。
      markAuthExpired({ status: 401, embedded: true });
      options.haltBackgroundPollingForAuthExpired({ notifyHost: true });
    }
  });

  const authFailureReason = ref<AuthFailureReason>("");

  /** 失败提示的展示映射；空原因回落到通用文案，避免未覆盖路径没有提示。 */
  const authFailureView = computed<{ title: string; message: string }>(() => {
    switch (authFailureReason.value) {
      case "invalid_ticket":
        return {
          title: "接入凭证已失效",
          message:
            "该凭证为一次性使用，页面刷新或重复打开后即失效。请返回原系统重新进入。",
        };
      case "origin_not_allowed":
        // 与「票已失效」彻底区分开：来源不匹配是**可修复**的接入配置问题，
        // 此前两者共用同一句文案，会把「域名白名单没配对」误导成「票被别人用过了」。
        return {
          title: "当前来源未被允许",
          message:
            "本次签发的凭证限定了可嵌入的宿主域名，当前页面来源不在白名单内。请联系原系统核对 allowed_origins 与访问地址是否一致（需包含协议与端口）。",
        };
      case "missing_token":
        return {
          title: "缺少访问凭证",
          message: "未收到访问凭证，请通过原系统提供的入口打开本页面。",
        };
      case "invalid_token":
        return {
          title: "访问凭证无效",
          message: "密钥无效或已过期，请联系管理员确认接入配置。",
        };
      case "no_session":
        return {
          title: "登录状态已失效",
          // 嵌入场景用户没有平台登录入口，不能只说「请重新登录」；给出刷新与回宿主的动作。
          // 跨站 iframe 中 Cookie 不发送时也会落到这里，回宿主重进才是有效路径。
          message: "当前会话已失效或无法在本页生效，请刷新重试；仍无法进入请联系原系统重新打开。",
        };
      case "validation_failed":
        return {
          title: "登录校验未通过",
          message: "当前会话校验失败，请刷新重试；仍无法进入请联系原系统重新打开。",
        };
      default:
        return {
          title: "无访问权限",
          message: "认证失败，请检查您的账号是否有权限访问！",
        };
    }
  });

  /** 调试台 strict_token 模式：仅校验 INIT_CONFIG 传入的 token，不走 localStorage / Cookie 兜底。 */
  const strictTokenValidation = ref(false);

  /** 宿主 INIT_CONFIG 触发的凭据核销/校验是否仍在途。
   *
   * 收到 INIT_CONFIG 时会立刻置 `initConfigReceived`（用于取消 URL/Cookie 的待发计时器），
   * 但**此刻凭据尚未落定**，而 `hasPermission` 还是初始化前那次必然失败的校验留下的 false。
   * 若等待态只依据 `initConfigReceived`，换票的网络往返期间就会闪出红色失效遮罩。
  */
  const hostInitInFlight = ref(false);
  /** 等待态只绑定最新一次 INIT_CONFIG：旧的慢请求不能拖住新请求的成功态。 */
  let hostInitRequestSeq = 0;

  /** 严格模式下，宿主尚未下发凭据（或凭据仍在核销中）的过渡态。
   *
   * 为什么需要单独一个状态：调试台用 `?strict_token=1` 载入 iframe 且**不带任何凭据**，
   * 组件会在 250ms 握手窗口后立即发起校验，而 strict 模式恰好禁掉了 Cookie 兜底，因此
   * 首次校验**必然失败**。若把"还没收到宿主凭据"直接渲染成红色的「登录状态已失效」，
   * 用户会在没做任何操作前就以为凭据已失效/被他人使用——这两件事语义完全不同，必须区分：
   * 「尚未下发 / 正在核销」（等待中，中性）vs「下发后被拒」（真失败，报错）。
   */
  const isAwaitingHostInitConfig = computed(
    () =>
      strictTokenValidation.value &&
      (!options.initConfigReceived.value || hostInitInFlight.value),
  );

  /** 等待凭据期间给**终端用户**看的说明。
   *
   * 措辞刻意避开「宿主」「INIT_CONFIG」「Ticket」「API Key」：这些是接入方术语，最终用户
   * 既不知道指的是什么，也不知道自己能做什么——"请在宿主页面完成初始化"连"宿主页面是
   * 哪个页面"都没说。背景骨架已经交代了"这里将是一个对话界面"，文案只需说清在等什么。
   *
   * 超过宽限期仍未收到凭据时，切换为可执行的引导：此时多半是宿主侧没登录、或接入配置
   * （域名白名单等）没配对，继续显示"稍等片刻"就是骗人——用户会一直干等下去。
   */
  const HOST_INIT_NOTICE_GRACE_MS = 10_000;
  const hostInitNoticeExpired = ref(false);
  const hostInitNotice = computed(() =>
    hostInitNoticeExpired.value
      ? {
          title: "暂未收到登录信息",
          message:
            "请回到原系统重新进入本页面。若反复出现，请联系管理员确认接入配置是否正确。",
        }
      : {
          title: "正在获取登录信息",
          message: "正在从原系统获取你的登录信息，稍等片刻即可开始对话。",
        },
  );

  let hostInitNoticeTimer: ReturnType<typeof setTimeout> | undefined;
  watch(
    isAwaitingHostInitConfig,
    (awaiting) => {
      if (hostInitNoticeTimer !== undefined) {
        clearTimeout(hostInitNoticeTimer);
        hostInitNoticeTimer = undefined;
      }
      if (!awaiting) {
        hostInitNoticeExpired.value = false;
        return;
      }
      hostInitNoticeExpired.value = false;
      hostInitNoticeTimer = setTimeout(() => {
        hostInitNoticeExpired.value = true;
      }, HOST_INIT_NOTICE_GRACE_MS);
    },
    { immediate: true },
  );
  onUnmounted(() => {
    if (hostInitNoticeTimer !== undefined) {
      clearTimeout(hostInitNoticeTimer);
      hostInitNoticeTimer = undefined;
    }
  });

  /** 仅在服务端校验通过后同步到内存，避免 URL 里陈旧的 ?token= 覆盖有效凭据。
   *
   * 凭据只保留在内存（config.token + axios 默认头）与同源 HttpOnly Cookie 中，**不再写入
   * 任何本地存储**：localStorage 里的副本任何一次 XSS 都能带走，且会长期驻留。
   * 这里顺带清理旧版本遗留的本地副本。
   */
  const syncValidatedCredentials = (apiKey: string) => {
    pendingExplicitToken.value = "";
    explicitTokenRejected.value = false;
    if (options.config.token !== apiKey) {
      clearWorkspacePathExistsCache();
    }
    options.config.token = apiKey;
    localStorage.removeItem("api_key");
    localStorage.removeItem("yovole_token");
    axios.defaults.headers.common["Authorization"] = `Bearer ${apiKey}`;
    axios.defaults.headers.common["X-API-Key"] = apiKey;
    // 同时持久化到本 tab 的 sessionStorage：刷新后内存已空，靠它（而不是靠可能不发送的
    // 跨站 Cookie）重建请求头，既能撑住 F5，也不会与其它 tab / 实例互相覆盖。
    options.persistEmbedSession(apiKey);
  };

  /**
   * 认证尝试序号（最后一次发起者胜）。
   *
   * 凭据校验/换票都是长 await：宿主连续下发 INIT_CONFIG、URL ticket 与宿主 ticket
   * 并发时，先发起的请求可能后返回。它必须能在写入 token/storage/currentUser 之前
   * 发现自己已被更新的认证尝试取代，否则旧身份会覆盖新身份（共享设备上就是串号）。
   */
  let authAttemptSeq = 0;
  let latestAuthIntentKey = "";
  const beginAuthAttempt = (intentKey?: string) => {
    authAttemptSeq += 1;
    // 初始化/校验 attempt 可以独立推进，但只有真正携带新凭据来源的调用才改写意图 key：
    // 否则一次普通 initChat 会把在途 ticket 的意图冲成 "initChat"，导致换票结果被丢弃。
    if (intentKey !== undefined) {
      latestAuthIntentKey = intentKey;
      pendingExplicitToken.value = "";
      ticketExchangeFailureReason.value = "";
      explicitTokenRejected.value = false;
    }
    return authAttemptSeq;
  };
  const isAuthAttemptCurrent = (attempt: number) => attempt === authAttemptSeq;

  /**
   * 凭据核销是一个独立阶段：换票与校验都必须先落定凭据，然后页面才适合开始初始化。
   * initChat 在启动前会等待这阶段结束；若等待期间凭据已经落定，就交给凭据发起方继续
   * 初始化（它会按 INIT_CONFIG 应用配置），本次 initChat 直接让位，避免抢在换票前
   * 用旧 token 校验或把新会话启动到一半。
   */
  let credentialResolution: {
    key: string;
    ownerAttempt: number;
    promise: Promise<boolean | null>;
  } | null = null;
  const beginCredentialResolution = (intentKey: string) => {
    let resolve!: (result: boolean | null) => void;
    const promise = new Promise<boolean | null>((r) => {
      resolve = r;
    });
    const entry = { key: intentKey, ownerAttempt: authAttemptSeq, promise };
    credentialResolution = entry;
    return (result: boolean | null) => {
      if (credentialResolution === entry) credentialResolution = null;
      resolve(result);
    };
  };
  const waitForPendingCredentialResolution = async (): Promise<boolean> => {
    const intentAtEntry = latestAuthIntentKey;
    let pending = credentialResolution;
    // 只等待“当前凭据意图”的核销：旧 ticket 被新 token/新 ticket 取代后，它的晚到
    // 不能再把新意图的初始化拖住。真正属于当前意图的核销完成，则交给发起方继续初始化。
    if (!pending || pending.key !== intentAtEntry) return true;
    while (pending && pending.key === latestAuthIntentKey) {
      const resolved = await pending.promise;
      if (latestAuthIntentKey !== intentAtEntry) return false;
      if (
        credentialResolution
        && credentialResolution.key === latestAuthIntentKey
        && credentialResolution !== pending
      ) {
        pending = credentialResolution;
        continue;
      }
      // 凭据阶段明确失败（false）：绝不允许等待中的 initChat 接棒再走 validateToken 回落 Cookie/旧会话。
      if (resolved === false) return false;
      // 凭据阶段结束了，但只有它自己的最新 ownerAttempt 仍是当前值时，才存在会继续往下
      // 初始化的 owner；若已被同意图的重复 INIT_CONFIG / 同值 token 重入取代，当前
      // initChat 必须接棒，否则两次初始化会互相让位、页面永久停摆。
      return pending.ownerAttempt !== authAttemptSeq;
    }
    return false;
  };
  /**
   * 无凭据 INIT_CONFIG 遇到在途 ticket 兑换时使用：等待当前 ticket 阶段给出真实结果。
   * wrapper 依据“凭据意图是否仍相同”记录结果，因此即使原 owner attempt 已被当前
   * 无凭据配置取代，成功/失败结论仍然有效，可避免 ticket 失败后回落到旧 Cookie 身份。
   */
  const awaitCurrentTicketResolution = async (): Promise<boolean | null> => {
    const intentAtEntry = latestAuthIntentKey;
    if (!intentAtEntry.startsWith("ticket:")) return null;
    let pending = credentialResolution;
    if (!pending || pending.key !== intentAtEntry) return null;
    while (pending && pending.key === latestAuthIntentKey) {
      // 当前调用方已接管本轮 ticket 意图的收尾权：同步更新 ownerAttempt，防止等待中的
      // 其他 initChat 误判 owner 已失效而抢先接棒跑 validateToken。
      pending.ownerAttempt = authAttemptSeq;
      const result = await pending.promise;
      if (latestAuthIntentKey !== intentAtEntry) return null;
      if (
        credentialResolution
        && credentialResolution.key === latestAuthIntentKey
        && credentialResolution !== pending
      ) {
        pending = credentialResolution;
        continue;
      }
      return result;
    }
    return null;
  };
  const getCredentialIntentKey = () => latestAuthIntentKey;
  const hasPendingCredentialResolution = () =>
    Boolean(credentialResolution && credentialResolution.key === latestAuthIntentKey);
  const consumedTicketIdentities = new Map<string, string>();

  const exchangeTicketAndApplyCore = async (ticket: string, hostOrigin?: string): Promise<boolean> => {
    const requestKey = `ticket:${ticket.trim()}`;
    ticketExchangeFailureReason.value = "";
    try {
      const resolvedOrigin = options.resolveCurrentHostOrigin(hostOrigin);
      const payload: { ticket: string; host_origin?: string } = { ticket: ticket.trim() };
      if (resolvedOrigin) {
        payload.host_origin = resolvedOrigin;
      }
      const res = await axios.post("/api/v1/embed/tickets/exchange", payload);
      // 同一张 ticket 的并发去重会共享本 Promise（key 仍相同），所以按「当前意图 key」
      // 判断而不是序号：同票的后来者需要这次兑换结果，换票/换 token 的后来者则必须丢弃它。
      if (latestAuthIntentKey && latestAuthIntentKey !== requestKey) return false;
      if (res.data && res.data.code === 200 && res.data.data?.session_token) {
        const sessionData = res.data.data;
        // 走统一入口：既设置内存中的 config.token 与 axios 默认头，也把会话令牌持久化到
        // 本 tab 的 sessionStorage——ticket 是一次性的，能撑住刷新的只有这个会话令牌。
        syncValidatedCredentials(sessionData.session_token);
        // 票据限定的宿主来源（后端已归一化）：用于校验后续 postMessage 的来源。
        if (Array.isArray(sessionData.allowed_origins)) {
          options.hostAllowedOrigins.value = sessionData.allowed_origins.map((item: unknown) =>
            String(item),
          );
        }
        if (sessionData.user_info) {
          const nextUser = { ...sessionData.user_info };
          const nextIdentity = options.identityKeyFromUserData(nextUser);
          const currentIdentity = options.currentIdentityKey();
          // 换票切用户时整对象替换 currentUser 并同步 accountInfo，避免残留上一位用户的
          // watermark / id 等字段或让欢迎语继续展示旧用户名。
          options.currentUser.value =
            nextIdentity && currentIdentity && nextIdentity === currentIdentity
              ? { ...options.currentUser.value, ...nextUser }
              : nextUser;
          options.accountInfo.value = { ...nextUser };
        }
        // 记录这次成功是哪个身份换来的：同一张票再次被宿主下发时，只有当前仍是这个
        // 身份才允许把「已兑换」当作成功，不能拿旧票掩盖一次新的身份切换。
        consumedTicketIdentities.set(requestKey, options.currentIdentityKey());
        if (sessionData.agent_id) {
          options.urlPinnedAgentKey.value = sessionData.agent_id;
          options.applyIntegrationAgentLock(sessionData.agent_id);
        }
        ticketExchangeFailureReason.value = "";
        explicitTokenRejected.value = false;
        options.lastSessionCookieIssued.value = true;
        return true;
      }
      // 2xx 但业务码非 200：按「票不可用」处理
      ticketExchangeFailureReason.value = "ticket_invalid";
      return false;
    } catch (err) {
      if (latestAuthIntentKey && latestAuthIntentKey !== requestKey) return false;
      // 403 = 来源不被 allowed_origins 允许；其余（400 等）= 票已失效/已被使用
      const status = (err as { response?: { status?: number } })?.response?.status;
      ticketExchangeFailureReason.value = status === 403 ? "origin_not_allowed" : "ticket_invalid";
      console.error("[EmbedTicket] Failed to exchange ticket:", err);
      return false;
    }
  };

  const exchangeTicketAndApply = async (ticket: string, hostOrigin?: string): Promise<boolean> => {
    const intentKey = `ticket:${ticket.trim()}`;
    const finishCredentialResolution = beginCredentialResolution(intentKey);
    let result: boolean | null = null;
    try {
      result = await exchangeTicketAndApplyCore(ticket, hostOrigin);
      return result;
    } finally {
      finishCredentialResolution(latestAuthIntentKey === intentKey ? result : null);
    }
  };

  /** 同一张 ticket 的并发/重复兑换去重。
   *
   * URL `?ticket=` 与宿主经 postMessage 下发的 ticket 可能**同时**到达（宿主通常会在收到
   * NANZI_WIDGET_READY 后回传 ticket），而 ticket 是一次性的（后端 GETDEL 原子核销），
   * 并发兑换必然有一方失败，失败方还会无条件上报 INIT_FAILURE，表现为随机弹「凭证已失效」。
   * 这里让同一 ticket 复用同一次兑换结果：飞行中共享 Promise，已成功的直接返回成功。
   */
  const inflightTicketExchanges = new Map<string, Promise<boolean>>();
  const consumedTicketValues = new Set<string>();
  const exchangeTicketOnce = (ticket: string, hostOrigin?: string): Promise<boolean> => {
    const key = (ticket || "").trim();
    if (!key) {
      ticketExchangeFailureReason.value = "ticket_invalid";
      return Promise.resolve(false);
    }
    const existing = inflightTicketExchanges.get(key);
    if (existing) {
      const ticketKey = `ticket:${key}`;
      ticketExchangeFailureReason.value = "";
      if (credentialResolution && credentialResolution.key === ticketKey) {
        credentialResolution.ownerAttempt = authAttemptSeq;
      } else {
        const finishRebound = beginCredentialResolution(ticketKey);
        void existing.then(
          (ok) => finishRebound(latestAuthIntentKey === ticketKey ? ok : null),
          () => finishRebound(latestAuthIntentKey === ticketKey ? false : null),
        );
      }
      return existing;
    }
    if (consumedTicketValues.has(key)) {
      const spentIdentity = consumedTicketIdentities.get(`ticket:${key}`);
      const currentIdentity = options.currentIdentityKey();
      if (!spentIdentity || spentIdentity !== currentIdentity) {
        ticketExchangeFailureReason.value = "ticket_invalid";
        return Promise.resolve(false);
      }
      if (!hasPermission.value || isAuthExpired() || !options.config.token?.trim()) {
        ticketExchangeFailureReason.value = "ticket_invalid";
        return Promise.resolve(false);
      }
      ticketExchangeFailureReason.value = "";
      return Promise.resolve(true);
    }

    const pending = exchangeTicketAndApply(key, hostOrigin)
      .then((ok) => {
        if (ok) consumedTicketValues.add(key);
        return ok;
      })
      .finally(() => {
        inflightTicketExchanges.delete(key);
      });
    inflightTicketExchanges.set(key, pending);
    return pending;
  };

  const postInitSuccess = () => {
    authFailureReason.value = "";
    options.postMessageToHost({
      type: "INIT_SUCCESS",
      user: {
        user_name: options.currentUser.value?.user_name || undefined,
        real_name: options.currentUser.value?.real_name || undefined,
        user_id: options.currentUser.value?.user_id || undefined,
        role: options.currentUser.value?.role || undefined,
      },
    });
  };

  const validateTokenCore = async (validateOptions?: {
    strict?: boolean;
    candidateToken?: string;
  }): Promise<boolean> => {
    // 显式 ticket/token 失败且未被新的有效凭据意图替代：严格 fail-closed，
    // 禁止任何后续 initChat / AUTH_RECOVERED / resetSession() 回落到旧 sessionStorage 或同源 Cookie。
    if (isExplicitCredentialFailureActive()) {
      return false;
    }
    const authAttempt = authAttemptSeq;
    const stillCurrentAuthAttempt = () => authAttempt === authAttemptSeq;
    const strict = validateOptions?.strict ?? strictTokenValidation.value;
    const explicitCandidate = String(
      validateOptions?.candidateToken
      ?? (latestAuthIntentKey.startsWith("token:") ? pendingExplicitToken.value : "")
      ?? "",
    ).trim();
    const attachUser = (data: Record<string, unknown>) => {
      options.accountInfo.value = data;
      options.currentUser.value = data;
    };

    // 后端在收到长期 API Key 时会换发短期 embed 会话令牌；有则优先使用，让真实 Key 用后即弃。
    let issuedSessionToken = "";

    const tryOnce = async (headers: Record<string, string>) => {
      // 候选凭据试探请求显式跳过全局 401 广播：旧的 sessionStorage 令牌被拒后还会回落到同源 Cookie，
      // 不应在试探阶段误触发 AUTH_EXPIRED。
      const response = await axios.get("/api/portal/auth/user_apikey", {
        headers: { ...headers, "X-Ignore-Auth-Redirect": "1" },
      });
      if (!stillCurrentAuthAttempt()) return false;
      if (response.status === 200 && response.data?.status === "success") {
        attachUser(response.data.data);
        issuedSessionToken = String(response.data.data?.session_token || "");
        // 只「记录」后端是否下发了 Cookie，不在这里清 URL：是否清除由调用方在会话令牌
        // 真正落地（sessionStorage）之后统一判定——session_cookie_issued 只说明服务端
        // 写了 Set-Cookie，跨站 iframe 里浏览器未必会存、更未必会回传。
        options.lastSessionCookieIssued.value = Boolean(response.data.data?.session_cookie_issued);
        return true;
      }
      return false;
    };

    const authHeaders = (token: string) => ({
      Authorization: `Bearer ${token}`,
      "X-API-Key": token,
    });

    /** 按同源 Cookie 的身份完成认证：清掉可能属于上一位用户的本地凭据与请求头。 */
    const attachCookieIdentity = (data: Record<string, unknown>) => {
      const prevUid = String(options.currentUser.value?.id ?? options.currentUser.value?.user_id ?? "");
      const nextUid = String(data?.id ?? data?.user_id ?? "");
      if (options.config.token || (prevUid && nextUid && prevUid !== nextUid)) {
        clearWorkspacePathExistsCache();
      }
      attachUser(data);
      localStorage.removeItem("api_key");
      localStorage.removeItem("yovole_token");
      delete axios.defaults.headers.common["Authorization"];
      delete axios.defaults.headers.common["X-API-Key"];
      options.config.token = "";
    };

    /**
     * 本 tab 存储的嵌入令牌「有效但属于别人」时，改用同源 Cookie 的身份。
     *
     * sessionStorage 里的令牌是上一位使用者留下的，而浏览器 Cookie 已经是新登录的用户
     * （同一台机器换人登录、或门户退出后换账号再打开嵌入页）。此时若继续用存储令牌，界面
     * 会显示新用户、数据却读写到旧用户名下——包括读出对方的会话。Cookie 才是当前权威身份，
     * 因此这里以 Cookie 为准并丢弃存储令牌。
     *
     * 返回 true 表示已按 Cookie 身份认证成功（调用方直接成功返回）。
     */
    const switchToCookieIdentityIfChanged = async (): Promise<boolean> => {
      const storedIdentity = options.currentIdentityKey();
      if (!storedIdentity) return false;
      try {
        const res = await fetch("/api/portal/auth/user_apikey", { credentials: "include" });
        if (!res.ok) return false;
        const body = await res.json();
        if (!stillCurrentAuthAttempt()) return false;
        if (body?.status !== "success" || !body.data) return false;
        const cookieIdentity = options.identityKeyFromUserData(body.data);
        if (!cookieIdentity || cookieIdentity === storedIdentity) return false;
        console.warn(
          "[Auth] Stored embed session belongs to another identity; using the session cookie identity instead.",
        );
        attachCookieIdentity(body.data);
        options.clearEmbedSession();
        options.lastSessionCookieIssued.value = false;
        console.log(
          "[Auth] Validation success via session cookie identity:",
          options.accountInfo.value?.user_name,
        );
        return true;
      } catch (e: any) {
        console.warn("[Auth] Cookie identity reconciliation failed:", e?.message || e);
        return false;
      }
    };

    if (strict) {
      const token = (explicitCandidate || options.config.token || "").trim();
      if (!token) return false;
      try {
        const ok = await tryOnce(authHeaders(token));
        if (!stillCurrentAuthAttempt()) return false;
        if (ok) {
          // 优先使用后端换发的短期会话令牌，真实 Key 用后即弃
          syncValidatedCredentials(issuedSessionToken || token);
          // 令牌已落到本 tab，刷新有据可依，可以清 URL 里的长期 Key 了
          options.maybeStripUrlAfterSessionReady();
          console.log("[Auth] Strict validation success:", options.accountInfo.value?.user_name);
          return true;
        }
      } catch (error: any) {
        const status = error.response?.status;
        console.warn("[Auth] Strict validation failed:", status || error.message);
      }
      if (stillCurrentAuthAttempt() && latestAuthIntentKey.startsWith("token:")) {
        explicitTokenRejected.value = true;
      }
      return false;
    }

    const candidates: string[] = [];
    const add = (t?: string | null) => {
      const s = t?.trim();
      if (s && !candidates.includes(s)) candidates.push(s);
    };
    // 显式凭据（URL ?token= / INIT_CONFIG）优先；其次才是本 tab 持久化的嵌入会话——
    // 刷新后前者为空、后者非空，正好接上，且不依赖在跨站 iframe 里可能不发送的 Cookie。
    // 先留存一份清理前的快照：下面若判定会话已失效会清掉它，但「是否回落 Cookie」得按
    // 本次是否真的带了嵌入凭据来定，不能被清理动作改写。
    const storedSessionCredential = options.readEmbedSession();
    const explicitToken = (explicitCandidate || options.config.token || "").trim();
    add(explicitToken);
    add(storedSessionCredential);

    console.log("[Auth] Starting validation, candidates:", candidates.length);

    let rejectedCredential = false;
    for (const key of candidates) {
      try {
        const ok = await tryOnce(authHeaders(key));
        if (!stillCurrentAuthAttempt()) return false;
        if (ok) {
          // 只有「本 tab 存储的令牌」（而非本次显式下发的 token）才允许被 Cookie 身份取代：
          // 它是上一位使用者留下的，而 Cookie 已经是新登录的用户。
          const usingStoredCredential = key === storedSessionCredential && key !== explicitToken;
          if (usingStoredCredential) {
            const switched = await switchToCookieIdentityIfChanged();
            if (!stillCurrentAuthAttempt()) return false;
            if (switched) return true;
          }
          // 优先使用后端换发的短期会话令牌，真实 Key 用后即弃
          syncValidatedCredentials(issuedSessionToken || key);
          // 令牌已落到本 tab，刷新有据可依，可以清 URL 里的长期 Key 了
          options.maybeStripUrlAfterSessionReady();
          console.log("[Auth] Validation success:", options.accountInfo.value?.user_name);
          return true;
        }
        // 显式凭据返回 HTTP 200 但业务体非 success 时同样必须立即阻断，不得落入下一个候选（旧存储令牌）。
        if (!ok && explicitToken && key === explicitToken) {
          if (latestAuthIntentKey.startsWith("token:")) explicitTokenRejected.value = true;
          return false;
        }
      } catch (error: any) {
        if (!stillCurrentAuthAttempt()) return false;
        const status = error.response?.status;
        if (status === 401 || status === 403) {
          // 显式凭据（URL ?token= / INIT_CONFIG 的 token）被拒：宿主已经明确指定了身份，
          // 绝不能再拿「本 tab 存储的令牌」顶上——那个令牌属于上一位使用者，顶上去等于
          // 宿主想切到 B、页面却静默地以 A 的身份继续跑（共享设备上就是串号）。
          if (key === explicitToken) {
            if (latestAuthIntentKey.startsWith("token:")) explicitTokenRejected.value = true;
            console.warn(
              "[Auth] Explicit credential rejected (" +
                status +
                "); not falling back to the stored session.",
            );
            return false;
          }
          console.warn("[Auth] Key candidate rejected (" + status + "), trying next...");
          rejectedCredential = true;
          continue;
        }
        if (key === explicitToken && latestAuthIntentKey.startsWith("token:")) {
          explicitTokenRejected.value = true;
        }
        console.warn("[Auth] Validation error (network/server):", error.message);
        return false;
      }
    }

    if (explicitToken && latestAuthIntentKey.startsWith("token:")) {
      explicitTokenRejected.value = true;
    }

    if (rejectedCredential) {
      // 本 tab 持久化的会话已被服务端拒绝（过期/被吊销）——清掉，避免每次刷新都白试一次
      options.clearEmbedSession();
      options.lastSessionCookieIssued.value = false;
    }

    // 显式提供了凭据（URL ?token= 或 INIT_CONFIG 的 token/api_key）时，凭据无效即失败，
    // 不再回落到同源 Cookie：否则宿主传了无效 token 却以浏览器里残留的 portal 会话「成功」
    // 进入，共享设备上会被上一位用户带着进门，代客场景下还会把身份静默换成门户登录用户。
    //
    // 只有「本 tab 存储的嵌入令牌」不同：它可能正是上一位使用者留下的、已被吊销，
    // 此时回落到当前 Cookie 身份才是正确行为（换人登录的主场景）；仅当浏览器里确实没有
    // 同源 Cookie 会话时才会失败。
    if (!options.config.token) {
      if (!explicitToken && !isExplicitCredentialFailureActive()) {
        // 仅携带 Cookie（httponly portal_session），且不走 axios 拦截器以免带上失效的 localStorage
        try {
          const res = await fetch("/api/portal/auth/user_apikey", { credentials: "include" });
          if (res.ok) {
            const body = await res.json();
            if (!stillCurrentAuthAttempt()) return false;
            if (body?.status === "success" && body.data) {
              attachCookieIdentity(body.data);
              console.log(
                "[Auth] Validation success via session cookie:",
                options.accountInfo.value?.user_name,
              );
              return true;
            }
          }
        } catch (e: any) {
          console.warn("[Auth] Cookie-only validation failed:", e.message);
        }
      }
    }

    return false;
  };

  /**
   * 凭据校验同样是一个独立阶段：换票/校验在途时到达的 initChat 不能抢先用旧凭据启动。
   * 包装层负责登记“凭据阶段进行中”，并让等待者知道凭据刚刚落定。
   */
  const validateToken = async (validateOptions?: {
    strict?: boolean;
    candidateToken?: string;
  }): Promise<boolean> => {
    const ownerAttempt = authAttemptSeq;
    const finishCredentialResolution = beginCredentialResolution(latestAuthIntentKey);
    let result: boolean | null = null;
    try {
      result = await validateTokenCore(validateOptions);
      return result;
    } finally {
      finishCredentialResolution(authAttemptSeq === ownerAttempt ? result : null);
    }
  };

  const applyHostInitConfig = async (data: Record<string, any>) => {
    const incomingTicket = String(data.ticket || "").trim();
    const rawTokenCandidate = data.token ?? data.api_key ?? data.apikey;
    const incomingTokenForIntent = String(rawTokenCandidate || "").trim();
    // 非空全空白字符串（如 "   "）视为宿主显式传入非法 token；保留 "" 兼容旧宿主无 token 约定。
    const hasBlankExplicitToken =
      typeof rawTokenCandidate === "string"
      && rawTokenCandidate.length > 0
      && !incomingTokenForIntent;
    const authAttempt = beginAuthAttempt(
      data.ticket
        ? `ticket:${incomingTicket}`
        : incomingTokenForIntent
          ? `token:${incomingTokenForIntent}`
          : hasBlankExplicitToken
            ? "token:"
            // 无凭据配置不建立新的凭据意图：它可能只是宿主对页面配置的重复推送，
            // 不能把在途 ticket/token 的意图覆盖成 cookie。
            : undefined,
    );
    options.bumpConversationInitializationGeneration();
    options.cancelPendingUrlTokenInitialization();
    const logData = { ...data };
    delete logData.user_info;
    delete logData.user;
    console.log(
      "Received INIT_CONFIG payload:",
      JSON.stringify({
        ...logData,
        ticket: logData.ticket ? "***" : undefined,
        token: logData.token ? "***" : "MISSING",
        api_key: logData.api_key ? "***" : "MISSING",
        apikey: logData.apikey ? "***" : "MISSING",
      }),
    );
    const strict = data.strict_token === true || strictTokenValidation.value;
    if (strict) {
      strictTokenValidation.value = true;
    }

    // 1. 优先使用临时 Ticket 换票
    if (data.ticket) {
      const ticketOk = await exchangeTicketOnce(
        incomingTicket,
        options.lastHostMessageOrigin.value,
      );
      if (options.isEmbedUnmounted() || !isAuthAttemptCurrent(authAttempt)) return;
      if (!ticketOk) {
        clearActiveCredentials();
        authFailureReason.value = resolveTicketFailureReason();
        hasPermission.value = false;
        options.postMessageToHost({ type: "INIT_FAILURE", reason: authFailureReason.value });
        return;
      }
      hasPermission.value = true;
      // 换票切身份时先完成身份变更清理，再注入本次 INIT_CONFIG（含 instance_id 同步存储桶）后清 URL
      options.reconcileIdentityChange?.();
      options.applyInitConfigPayload(data);
      // 会话令牌已随兑换落地到正确实例桶，URL 里的 ticket 已核销且不再需要，可安全清除
      options.maybeStripUrlAfterSessionReady();
      postInitSuccess();
      await options.initChat({ skipAuth: true });
      return;
    }

    // 2. 兼容传统的 API Key 模式
    // 无凭据 INIT_CONFIG 遇到在途显式 token 校验时，自动接棒继续校验该待定 token，
    // 防止在校验完成前提前发虚假 INIT_SUCCESS 或把显式 token 降级回落 Cookie。
    const incomingToken =
      incomingTokenForIntent
      || (!hasBlankExplicitToken && latestAuthIntentKey.startsWith("token:")
        ? pendingExplicitToken.value.trim()
        : "");
    if (!incomingToken) {
      const pendingTicketKey =
        credentialResolution
        && credentialResolution.key === latestAuthIntentKey
        && latestAuthIntentKey.startsWith("ticket:")
          ? latestAuthIntentKey
          : "";
      if (pendingTicketKey) {
        // 无凭据配置遇到在途 ticket：保留 ticket 的意图与结果，等它给出真实成功/失败。
        // 成功才继续初始化；失败直接上报，绝不能回落到旧 sessionStorage/Cookie 身份。
        const ticketOk = await awaitCurrentTicketResolution();
        if (options.isEmbedUnmounted() || !isAuthAttemptCurrent(authAttempt)) return;
        if (ticketOk === null) return;
        if (!ticketOk) {
          clearActiveCredentials();
          authFailureReason.value = resolveTicketFailureReason();
          hasPermission.value = false;
          options.postMessageToHost({ type: "INIT_FAILURE", reason: authFailureReason.value });
          return;
        }
        hasPermission.value = true;
        options.reconcileIdentityChange?.();
        options.applyInitConfigPayload(data);
        options.maybeStripUrlAfterSessionReady();
        postInitSuccess();
        await options.initChat({ skipAuth: true });
        return;
      }
      if (
        latestAuthIntentKey.startsWith("ticket:")
        && ticketExchangeFailureReason.value
      ) {
        // ticket 可能刚好在本次 INIT_CONFIG 到达前失败、凭据阶段已经注销。此时仍属于
        // 显式凭据失败，不能因为“没有在途解析”就回落到同源 Cookie 的旧登录身份。
        clearActiveCredentials();
        authFailureReason.value = resolveTicketFailureReason();
        hasPermission.value = false;
        options.postMessageToHost({ type: "INIT_FAILURE", reason: authFailureReason.value });
        return;
      }
      if (hasBlankExplicitToken || isExplicitTokenFailureActive()) {
        // 显式空白 token 或此前显式传入的 token 已被拒：即使 clearActiveCredentials() 清空了
        // config.token，后续无凭据 INIT_CONFIG 也必须保持 fail-closed，不得回落到同源 Cookie 身份。
        markExplicitTokenRejected();
        authFailureReason.value = "invalid_token";
        hasPermission.value = false;
        options.postMessageToHost({ type: "INIT_FAILURE", reason: "invalid_token" });
        return;
      }
      if (strict) {
        // 调试台的 strict_token 模式要求显式传入 token，不允许回落到 Cookie
        console.warn("INIT_CONFIG received in strict mode but no token/api_key/ticket found!");
        clearActiveCredentials();
        authFailureReason.value = "missing_token";
        hasPermission.value = false;
        options.postMessageToHost({ type: "INIT_FAILURE", reason: "missing_token" });
        return;
      }
      // 门户内嵌场景（Chat.vue 的同源 iframe）不再向子页下发凭据：会话凭据位于 HttpOnly
      // Cookie，JS 既读不到也无法经 postMessage 传递。这里照常下发初始化配置，认证交由
      // validateToken 的同源 Cookie 分支完成——否则子页会因 return 而永远停在骨架屏。
      console.log("[Auth] INIT_CONFIG without token; falling back to same-origin session cookie.");
      options.applyInitConfigPayload(data);
      postInitSuccess();
      await options.initChat();
      return;
    }

    // 校验通过前只暂存候选 token、不提前写入 config.token / axios 默认头，
    // 防止 watch(config.token) 在校验前并发发 401 误广播 AUTH_EXPIRED。
    setPendingExplicitToken(incomingToken);
    const isValid = await validateToken({ strict, candidateToken: incomingToken });
    if (options.isEmbedUnmounted() || !isAuthAttemptCurrent(authAttempt)) return;
    if (!isValid) {
      markExplicitTokenRejected();
      authFailureReason.value = "invalid_token";
      hasPermission.value = false;
      options.postMessageToHost({ type: "INIT_FAILURE", reason: "invalid_token" });
      return;
    }
    hasPermission.value = true;
    options.reconcileIdentityChange?.();
    options.applyInitConfigPayload(data);
    options.maybeStripUrlAfterSessionReady();
    postInitSuccess();
    await options.initChat({ skipAuth: true });
  };

  const handleInitConfig = async (data: Record<string, any>) => {
    // 立刻置位：用于取消 URL / Cookie 初始化的待发计时器，避免它们与本次 INIT_CONFIG 抢着认证。
    options.initConfigReceived.value = true;
    // 但**等待态不能随之关闭**：凭据此刻尚未核销/校验完成，而 hasPermission 仍是初始化前
    // 那次必然失败的校验留下的 false。若在此关闭等待态，换票的网络往返期间就会闪出一帧红色
    // 「登录状态已失效」——即"点发送 INIT_CONFIG 后瞬间闪红"的成因。
    const requestSeq = ++hostInitRequestSeq;
    hostInitInFlight.value = true;
    try {
      await applyHostInitConfig(data);
    } finally {
      // 只让最新一次 INIT_CONFIG 关闭等待态：旧请求再慢也不能把新请求已经成功的页面
      // 一直按在“正在获取登录信息”，也不能延后新请求排队门户提问的 flush。
      if (requestSeq === hostInitRequestSeq) {
        hostInitInFlight.value = false;
        // 门户提问必须等这一轮主初始化（会话已确定 + 首屏历史已落地）之后才发；
        // 失败路径上由 flush 内部的 hasPermission 判定丢弃，不会把问题打进未登录会话。
        if (!options.isEmbedUnmounted()) void options.flushPendingHostPortalQuestion();
      }
    }
  };

  /**
   * 宿主已确认门户主会话有效（AUTH_RECOVERED）后，iframe 重新走一次
   * validateToken / initChat：同源 Cookie 或新票据重新生效，并重建认证失效期间停掉的轮询。
   * 只在确实处于失效态（或 hasPermission=false）时响应，避免宿主误发时打断正常会话。
   */
  const embedAuthRecovery = createEmbedAuthRecoveryController({
    isAuthExpired,
    hasPermission: () => hasPermission.value,
    reinitialize: () => options.initChat(),
    reportInitFailure: () => {
      const failureReason = authFailureReason.value || "validation_failed";
      authFailureReason.value = failureReason;
      options.postMessageToHost({
        type: "INIT_FAILURE",
        reason: failureReason,
      });
    },
  });
  const recoverAuthFromHost = () => {
    // 显式凭据拒绝态（如失效票、来源越权、非法 token）或 strict 等待态禁止通过宿主无凭据
    // AUTH_RECOVERED 恢复，防止门户 Cookie 会话把显式凭据失败逆转成合法登录（fail-open）。
    if (
      isAwaitingHostInitConfig.value
      || EXPLICIT_AUTH_FAILURE_REASONS.has(authFailureReason.value)
      || isExplicitCredentialFailureActive()
    ) {
      return Promise.resolve();
    }
    return embedAuthRecovery.recoverFromHost();
  };

  return {
    beginAuthAttempt,
    isAuthAttemptCurrent,
    waitForPendingCredentialResolution,
    getCredentialIntentKey,
    hasPendingCredentialResolution,
    isExplicitTicketFailureActive,
    isExplicitTokenFailureActive,
    isExplicitCredentialFailureActive,
    hasExplicitPendingToken,
    setPendingExplicitToken,
    clearActiveCredentials,
    markExplicitTokenRejected,
    ticketExchangeFailureReason,
    resolveTicketFailureReason,
    hasPermission,
    authFailureReason,
    authFailureView,
    strictTokenValidation,
    hostInitInFlight,
    isAwaitingHostInitConfig,
    hostInitNoticeExpired,
    hostInitNotice,
    syncValidatedCredentials,
    exchangeTicketAndApply,
    exchangeTicketOnce,
    postInitSuccess,
    validateToken,
    applyHostInitConfig,
    handleInitConfig,
    recoverAuthFromHost,
  };
}
