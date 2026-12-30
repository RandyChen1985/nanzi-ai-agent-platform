import { computed, nextTick, ref, watch, type Ref } from "vue";
import axios from "@/utils/axios";
import { isApiSuccess } from "@/utils/apiEnvelope";
import { isAuthError, isAuthExpired } from "@/utils/authSessionEvents";
import {
  coalesceReplayTextEvents,
  isDraftBoundToConversation,
  planStreamReplay,
  resetDraftForReplay,
  shouldResetDraftBeforeReplay,
} from "@/utils/conversationStreamReplay";
import {
  buildEmbedStreamSnapshot,
  isEmbedStreamSnapshotUsable,
  serializeEmbedStreamSnapshot,
  stripClientStreamErrorSuffix,
  type EmbedStreamSnapshot,
} from "@/utils/embedStreamSnapshot";
import {
  hydrateHistoryProcessTimeline,
  settlePendingTimelineSteps,
} from "@/utils/processTimeline";
import { planRecoveryCard, type RecoveryCardState } from "@/utils/recoveryCard";
import {
  isSuspendedHistoryStatus,
  planHistorySync,
  shouldKeepRecoverySync,
} from "@/utils/runRecoverySync";
import {
  RUN_STATUS_NUDGE_INTERVAL_MS,
  shouldContinueRunStatusNudge,
} from "@/utils/runStatusConvergence";
import { flushTimelineNarrationDelta } from "@/utils/agentscopeSseHandlers";
import type { ActiveStreamDraftRef } from "@/composables/embed/useEmbedInteractiveActions";
import type { ChatFile, Message } from "@/types/embedChat";

const STREAM_SNAPSHOT_WRITE_INTERVAL_MS = 1500;
const STREAM_REPLAY_POLL_INTERVAL_MS = 1000;
const RECOVERY_CARD_DONE_VISIBLE_MS = 3000;
const RECOVERY_UNKNOWN_MAX_CYCLES = 40;
const RUN_RECOVERY_SYNC_INTERVAL_MS = 3000;

export interface UseEmbedStreamRecoveryOptions {
  config: {
    token: string;
    expandThoughts: boolean;
  };
  messages: Ref<Message[]>;
  conversationId: Ref<string>;
  isProcessing: Ref<boolean>;
  getIsLoadingHistory: () => boolean;
  getShowHistorySidebar: () => boolean;
  clearStalledPrompt: () => void;
  pendingPermissionLocking: Ref<boolean>;
  streamReplayCursor: Ref<{ lastSeq: number; traceId: string }>;
  remoteRunActive: Ref<boolean>;
  remoteRunBusy: Ref<boolean>;
  statusUnknown: Ref<boolean>;
  getActiveStreamDraft: () => ActiveStreamDraftRef | null;
  setActiveStreamDraft: (draft: ActiveStreamDraftRef | null) => void;
  getStreamReplayTimer: () => ReturnType<typeof setTimeout> | null;
  setStreamReplayTimer: (timer: ReturnType<typeof setTimeout> | null) => void;
  getStreamReplayInFlight: () => boolean;
  setStreamReplayInFlight: (value: boolean) => void;
  getStreamReplayPrimed: () => boolean;
  setStreamReplayPrimed: (value: boolean) => void;
  getStreamReplayGeneration: () => number;
  bumpStreamReplayGeneration: () => void;
  getRecoverySyncedEventCount: () => number;
  addRecoverySyncedEventCount: (delta: number) => void;
  getStreamInFlight: () => boolean;
  isEmbedUnmounted: () => boolean;
  getConversationInitializationGeneration: () => number;
  clearThoughtTimer: () => void;
  getStopPendingReviveWatch: () => (() => void) | null;
  setStopPendingReviveWatch: (fn: (() => void) | null) => void;
  consumeSuppressRunTerminalSyncForConversationSwitch: () => boolean;
  isActiveRunsAuthReady: () => boolean;
  setCancelPendingHistorySync: (fn: () => void) => void;
  setResumeAuthDependentPollers: (fn: (() => void) | null) => void;
  streamSnapshotStorageKey: (cid: string) => string;
  clearStreamSnapshot: (cid: string) => void;
  embedAuthHeaders: () => Record<string, string> | undefined;
  getHasPermission: () => boolean;
  applyPermissionStreamEvent: (
    msg: Message,
    data: any,
    options?: { replay?: boolean },
  ) => void;
  scrollToBottom: (force?: boolean) => void;
  clearStallTimer: () => void;
  refreshCurrentRunStatus: () => Promise<any>;
  stopRemoteRunPolling: () => void;
  markOutputCompleted: () => void;
  fetchConversationHistory: (isLoadMore?: boolean) => Promise<"loaded" | "failed" | "superseded" | boolean | void>;
  fetchHistory: () => Promise<void> | void;
  startActiveRunsWatch: () => void;
  stopActiveRunsWatch: () => void;
  refreshChatModelAndAgentHealth: (force?: boolean) => void;
  /** 当前是否有固化报表在途：恢复器外部解锁与历史重试避让，不误杀正在运行的报表。 */
  isSavedReportRunning?: () => boolean;
  /** 外部释放输入锁时作废正在执行的固化报表，防止旧报表晚回清掉新发送的锁。 */
  invalidateSavedReportRuns?: () => void;
}

export function useEmbedStreamRecovery(options: UseEmbedStreamRecoveryOptions) {
  /** 停止续显轮询。游标是幂等依据，任何情况下都不在这里清空。 */
  const clearStreamReplayTimer = () => {
    const timer = options.getStreamReplayTimer();
    if (timer !== null) {
      clearTimeout(timer);
      options.setStreamReplayTimer(null);
    }
  };

  const persistStreamSnapshot = (
    cid: string,
    draft: Message,
    userMsg?: Message,
    cursor?: { lastSeq?: number },
    resumeOwned = false,
  ) => {
    if (!cid) return;
    const snapshot = buildEmbedStreamSnapshot({
      conversationId: cid,
      traceId: draft.trace_id,
      lastSeq: cursor?.lastSeq,
      user: userMsg ? { content: userMsg.content, timestamp: userMsg.timestamp } : null,
      // 标记同样要落盘：刷新后若丢掉它，首拉会按「只有挂起前事件」的日志重建，
      // 把恢复流刚写出的正文换回旧内容。
      resumeOwned,
      draft: {
        // 本端读流失败的错误只提示当前界面，不随快照还原（见 helper 注释）。
        content: stripClientStreamErrorSuffix(draft.content, draft.clientTransportErrorSuffix),
        reasoningContent: draft.reasoningContent,
        processTimeline: draft.processTimeline,
        agentName: draft.agentName,
        agentDisplayName: draft.agentDisplayName,
        agentType: draft.agentType,
        agentAvatarUrl: draft.agentAvatarUrl,
        // 交互态必须随快照落盘：事件日志被 LTRIM/TTL 截断时，刷新后待确认卡片
        // 就没有第二个来源了，后台任务会一直挂到确认超时。
        pendingPermission: draft.pendingPermission as unknown as Record<string, unknown> | undefined,
        pendingExternalExecution:
          draft.pendingExternalExecution as unknown as Record<string, unknown> | undefined,
        userQuestion: draft.userQuestion as unknown as Record<string, unknown> | undefined,
        businessConfirmation:
          draft.businessConfirmation as unknown as Record<string, unknown> | undefined,
      },
    });
    if (!snapshot) return;
    const key = options.streamSnapshotStorageKey(cid);
    if (!key) return;
    try {
      sessionStorage.setItem(key, serializeEmbedStreamSnapshot(snapshot));
    } catch {
      // 超配额或隐私模式：放弃本次快照，不影响对话本身。
    }
  };

  const readStreamSnapshot = (cid: string): EmbedStreamSnapshot | null => {
    try {
      const key = options.streamSnapshotStorageKey(cid);
      if (!key) return null;
      const raw = sessionStorage.getItem(key);
      if (!raw) return null;
      const parsed = JSON.parse(raw) as EmbedStreamSnapshot;
      if (!isEmbedStreamSnapshotUsable(parsed, cid)) {
        options.clearStreamSnapshot(cid);
        return null;
      }
      return parsed;
    } catch {
      return null;
    }
  };

  let lastStreamSnapshotAt = 0;

  /**
   * 本轮助手消息：终态收敛收尾要落定的那一条。
   *
   * `agentMsg` 是 sendMessageInternal 内的局部 ref，顶层收尾函数取不到它——直接引用会把
   * ReferenceError 拼进回答正文。这里只用顶层可解析的来源：在途草稿优先，否则取消息列表
   * 末尾的助手消息（两条终态收敛路径都会先清掉草稿，所以必须有兜底）。
   */
  const currentStreamAgentMessage = (): Message | null => {
    const activeDraft = options.getActiveStreamDraft();
    if (activeDraft?.msg) return activeDraft.msg;
    for (let index = options.messages.value.length - 1; index >= 0; index -= 1) {
      const candidate = options.messages.value[index];
      // index 从 length-1 递减，越界不可能；守卫只为让索引访问的类型成立
      if (!candidate) continue;
      // 首屏历史末尾是 system 分隔符（"以上是历史会话…"），不是本轮助手消息；
      // 收尾绝不能落到它身上。
      if (candidate.role === "system") continue;
      if (candidate.role === "user") return null;
      return candidate;
    }
    return null;
  };

  const currentStreamUserMessage = (): Message | undefined => {
    for (let index = options.messages.value.length - 1; index >= 0; index -= 1) {
      const candidate = options.messages.value[index];
      if (candidate?.role === "user") return candidate;
    }
    return undefined;
  };

  const maybePersistStreamSnapshot = (force = false) => {
    const active = options.getActiveStreamDraft();
    if (!active || !active.conversationId) return;
    const now = Date.now();
    if (!force && now - lastStreamSnapshotAt < STREAM_SNAPSHOT_WRITE_INTERVAL_MS) return;
    lastStreamSnapshotAt = now;
    persistStreamSnapshot(
      active.conversationId,
      active.msg,
      currentStreamUserMessage(),
      {
        // 落盘进度取「游标」与「草稿已应用进度」的较大者：游标可能因会话重置归零，而草稿
        // 的进度才是界面真实渲染到哪。取小了会让切回后重放旧事件、正文重复。
        lastSeq: Math.max(
          Number(options.streamReplayCursor.value.lastSeq || 0) || 0,
          Number(active.lastAppliedSeq || 0) || 0,
        ),
      },
      active.resumeOwned === true,
    );
  };

  /**
   * 实时写入方接管：立刻停掉事件续显轮询，并作废在途轮询的结果。
   *
   * 一段回复同一时刻只允许一个写入方：要么是客户端实时流（/completions、权限确认、
   * 外部执行恢复），要么是事件日志续显。SSE 帧不带事件序号，前端无法把游标推进到
   * 「实时流已经渲染到哪」，两路同写会把已渲染过的正文再叠一遍（逐条 delta 达不到
   * 32 字符去重阈值，思考内容则完全没有去重）。
   *
   * 刻意**不动**游标、草稿进度与快照：停下时游标与正文仍然一致；把游标归零反而会让
   * 下次首拉清掉实时流刚写出的正文再按日志重建——权限确认 / 外部执行恢复流不写事件
   * 日志，那等于把刚拿到的结果换回挂起前的旧内容（内容回退）。
   */
  const stopReplayForLiveStream = () => {
    clearStreamReplayTimer();
    // 代次**无条件**自增：让位也可能发生在「别人刚清掉定时器、而首个轮询仍在途」的
    // 窄窗里（恢复宽限期到期、切后台），此时只看 timer / primed 会漏掉那批在途结果。
    options.bumpStreamReplayGeneration();
  };

  /**
   * 首屏历史 + 快照都落地后的钩子（在 mountRunRecoveryLoop 内接入运行恢复器）。
   *
   * 恢复不能只在 run-status 为 active 时启动：任务可能在「首屏历史发出」与「run-status
   * 返回」之间跑完，此时没有任何状态翻转事件，必须由这里补一次有界的终态收敛。
   */
  let afterStreamSnapshotRestored: (() => void) | null = null;

  /** 快照里是否有可还原的助手草稿内容（正文 / 思考 / 时间线 / 待确认交互态）。 */
  const hasRestorableDraft = (draft: EmbedStreamSnapshot["draft"] | null | undefined): boolean => {
    if (!draft) return false;
    return Boolean(
      String(draft.content || "").trim()
        || String(draft.reasoningContent || "").trim()
        || (Array.isArray(draft.processTimeline) && draft.processTimeline.length > 0)
        || draft.pendingPermission
        || draft.pendingExternalExecution
        || draft.userQuestion
        || draft.businessConfirmation,
    );
  };

  /**
   * 让「被中断的恢复轮」重新可提交。
   *
   * 恢复流的第一帧就会把卡片改成「已批准 / 已完成」；若这一轮**还没落库**（trace 不在
   * 历史里），说明恢复轮被刷新 / 断网取消了，而后端挂起快照仍然留着（resume.py 改成
   * 「跑完才消费」）。不复活的话，用户刷新后只能看到一张已批准的卡片，没有任何重试
   * 入口——正文虽然保住了，这一轮却再也接不上。
   *
   * 用户主动拒绝（rejected）不复活：那是明确决定，不是被中断。
   */
  const reviveInterruptedResumeCards = (msg: Message) => {
    const permission = msg.pendingPermission;
    // approved_session 与 approved 同等对待：恢复轮被刷新/断网打断时，卡片不能停在
    // 「已允许（本会话）」而没有重试入口——会话授权已落盘，重试这一轮会自动放行。
    if (
      permission
      && (permission.status === "approved"
        || permission.status === "approved_session"
        || permission.status === "error")
    ) {
      permission.status = "pending";
      permission.isSubmitting = false;
    }
    const external = msg.pendingExternalExecution;
    if (external && (external.status === "completed" || external.status === "error")) {
      external.status = "pending";
      external.isSubmitting = false;
    }
  };

  // --- 恢复提示卡片 ---
  const recoveryCardDismissedForTurn = ref(false);
  /**
   * 本轮是否由本端用户主动「停止生成」。
   *
   * 停止只 abort 本地 SSE：草稿仍在（只有 [DONE] 分支才清）、后端锁也还没被 cancel
   * 释放——正好凑齐「后台在跑、前端断了」的恢复判据。没有这一位，界面会在停止后先弹
   * 「会话仍在后台处理中」，取消轮落库后再补「执行已完成，内容已补齐」。
   */
  const recoveryCardStoppedByUser = ref(false);
  const recoveryCardTerminalApplied = ref(false);
  // 本轮是否真的展示过恢复提示：没展示过就不该在收尾时补一句「内容已补齐」。
  const recoveryCardEngagedForTurn = ref(false);
  const recoveryCardState = ref<RecoveryCardState>({ phase: "hidden", message: "" });
  /**
   * 界面上是否还有一份「未收敛的在途草稿」。
   *
   * 这是恢复器的第二驱动力：run-status 查询失败、或任务恰好在本页挂载的窗口内结束时，
   * `remoteRunActive` 会一直是 false，但草稿还在、终态还没到——只靠 run-status 就等于
   * 没人收敛。该值由 `refreshRecoveryCard()` 在所有草稿/流状态变更点统一刷新。
   */
  const recoveryPending = ref(false);
  /**
   * 运行态长期无法确认时的兜底窗口。
   *
   * 不能让「查不到 run-status + 草稿一直在」永久锁住输入框：超过窗口后停止收敛并解锁，
   * 草稿与已输出内容保留在界面上，用户可自行刷新或重发。
   */
  const recoveryGraceExpired = ref(false);
  let recoveryUnknownCycles = 0;
  /** 等待 run 收敛后再判断是否被中断的恢复卡片；必须等落库同步，不能仅凭 active=false 复活。 */
  let pendingReviveTarget: Message | null = null;
  let pendingReviveArmed = false;
  let pendingReviveVerifyEpoch = 0;
  let stopPendingReviveHistoryWatch: (() => void) | null = null;
  let requestPendingReviveSync: ((verifyEpoch: number) => void) | null = null;
  const clearPendingReviveTarget = () => {
    stopPendingReviveHistoryWatch?.();
    stopPendingReviveHistoryWatch = null;
    pendingReviveVerifyEpoch += 1;
    pendingReviveTarget = null;
    pendingReviveArmed = false;
  };
  const settlePendingCardsOnTerminal = (
    msg: Message | null | undefined,
    serverStatus?: string | null,
  ) => {
    if (!msg || isSuspendedHistoryStatus(serverStatus)) return;
    const normalizedStatus = String(serverStatus || "").trim().toLowerCase();
    if (msg.pendingPermission) {
      msg.pendingPermission.isSubmitting = false;
      if (msg.pendingPermission.status === "pending") {
        msg.pendingPermission.status =
          normalizedStatus === "rejected" || normalizedStatus === "denied"
            ? "rejected"
            : normalizedStatus === "error" || normalizedStatus === "failed"
              ? "error"
              : "approved";
      }
    }
    if (msg.pendingExternalExecution) {
      msg.pendingExternalExecution.isSubmitting = false;
      if (msg.pendingExternalExecution.status === "pending") {
        msg.pendingExternalExecution.status =
          normalizedStatus === "error" || normalizedStatus === "failed"
            ? "error"
            : "completed";
      }
    }
  };
  const maybeRevivePendingInterruptedCard = () => {
    if (!pendingReviveTarget || !pendingReviveArmed) return;
    if (options.isEmbedUnmounted()) {
      options.getStopPendingReviveWatch()?.();
      options.setStopPendingReviveWatch(null);
      clearPendingReviveTarget();
      return;
    }
    if (options.remoteRunActive.value) return;
    if (options.statusUnknown.value && !recoveryGraceExpired.value) return;
    // 正常完成的恢复轮会在历史同步后清掉 activeStreamDraft；仍指向本消息才说明这轮
    // 没落库、确实被中断。不能只看 remoteRunActive=false（正常完成同样会变 false）。
    if (options.getActiveStreamDraft()?.msg !== pendingReviveTarget) {
      options.getStopPendingReviveWatch()?.();
      options.setStopPendingReviveWatch(null);
      clearPendingReviveTarget();
      return;
    }
    if (options.getIsLoadingHistory()) {
      // 首屏或切会话历史正在加载中：不能直接静默返回导致后续无人再次触发而死锁，
      // 挂一次性监听等历史落地后再复查。
      if (!stopPendingReviveHistoryWatch) {
        stopPendingReviveHistoryWatch = watch(
          () => options.getIsLoadingHistory(),
          (loading) => {
            if (loading) return;
            stopPendingReviveHistoryWatch?.();
            stopPendingReviveHistoryWatch = null;
            maybeRevivePendingInterruptedCard();
          },
        );
      }
      return;
    }
    const target = pendingReviveTarget;
    options.getStopPendingReviveWatch()?.();
    options.setStopPendingReviveWatch(null);
    clearPendingReviveTarget();
    reviveInterruptedResumeCards(target);
  };
  const armPendingRevive = (msg: Message) => {
    options.getStopPendingReviveWatch()?.();
    let stopWatch: (() => void) | null = null;
    const stopAndClear = () => {
      stopWatch?.();
      stopWatch = null;
      options.setStopPendingReviveWatch(null);
      clearPendingReviveTarget();
    };
    const enterArmedState = (unknownGraceExpired: boolean) => {
      if (pendingReviveTarget !== msg) return;
      stopWatch?.();
      stopWatch = null;
      // 故意保留 stopAndClear 在 stopPendingReviveWatch 上，确保后续停止生成/切会话/终态
      // 收敛随时都能取消挂起的核验与历史监听。
      pendingReviveArmed = true;
      const verifyEpoch = ++pendingReviveVerifyEpoch;
      if (unknownGraceExpired) {
        // 未知状态已到宽限上限，没有更多同步可等。
        maybeRevivePendingInterruptedCard();
        return;
      }
      requestPendingReviveSync?.(verifyEpoch);
    };
    pendingReviveTarget = msg;
    pendingReviveArmed = false;
    options.setStopPendingReviveWatch(stopAndClear);
    if (
      !options.remoteRunActive.value
      && (!options.statusUnknown.value || recoveryGraceExpired.value)
    ) {
      // 即使 run-status 当前已显示空闲，也不能直接复活卡片：必须先经服务端最新历史
      // 核验确认这一轮确实没有落库终态，防止正常结束的恢复轮被误复活。
      enterArmedState(options.statusUnknown.value && recoveryGraceExpired.value);
      return;
    }
    stopWatch = watch(
      [options.remoteRunActive, options.statusUnknown, recoveryGraceExpired],
      ([active, unknown, graceExpired]) => {
        if (active || (unknown && !graceExpired)) return;
        // 先只登记“已收敛”，不在这里直接复活：正常完成的恢复轮也会 active=false，
        // 必须等历史同步确认这一轮有没有落库。同步完成后会调用 maybeRevive...
        enterArmedState(Boolean(unknown && graceExpired));
      },
    );
  };
  /** 只有「可能仍在跑」时才锁输入：运行态已确认结束的草稿收敛不再阻塞用户。 */
  const recoveryLocking = computed(
    () => recoveryPending.value && (options.remoteRunActive.value || options.statusUnknown.value),
  );
  let recoveryCardDoneTimer: any = null;

  const clearRecoveryCardDoneTimer = () => {
    if (recoveryCardDoneTimer) {
      clearTimeout(recoveryCardDoneTimer);
      recoveryCardDoneTimer = null;
    }
  };

  /** 草稿时间线里最后一条「工具/步骤」标题，作为卡片上的执行阶段摘要。 */
  const recoveryStageLabel = () => {
    const timeline = options.getActiveStreamDraft()?.msg.processTimeline;
    if (!Array.isArray(timeline)) return "";
    for (let index = timeline.length - 1; index >= 0; index -= 1) {
      const item = timeline[index];
      if (item && item.kind === "log" && item.title) return String(item.title);
    }
    return "";
  };

  const refreshRecoveryCard = () => {
    const activeDraft = options.getActiveStreamDraft();
    const streaming = options.getStreamInFlight();
    // 草稿在途 = 还有未收敛的内容：它让恢复器在 run-status 未知/已结束但终态未到
    // 的时间窗里也继续收敛。流仍在读（streamInFlight）时由 SSE 自己推进，不算恢复态。
    recoveryPending.value =
      activeDraft !== null && !streaming && !options.isEmbedUnmounted() && !recoveryGraceExpired.value;
    const draftTimeline = activeDraft?.msg.processTimeline;
    const next = planRecoveryCard({
      runActive: options.remoteRunActive.value,
      hasDraft: activeDraft !== null,
      draftStepCount: Array.isArray(draftTimeline) ? draftTimeline.length : 0,
      syncedEventCount: options.getRecoverySyncedEventCount(),
      turnDismissed: recoveryCardDismissedForTurn.value,
      turnStoppedByUser: recoveryCardStoppedByUser.value,
      terminalApplied: recoveryCardTerminalApplied.value,
      streaming,
      engaged: recoveryCardEngagedForTurn.value,
      stageLabel: recoveryStageLabel(),
    });
    recoveryCardState.value = next;
    if (next.phase === "syncing") recoveryCardEngagedForTurn.value = true;
    if (next.phase === "done") {
      // 完成态短暂停留：让用户知道「刚才是后台补上的」，之后自动收起。
      if (recoveryCardDoneTimer === null) {
        recoveryCardDoneTimer = setTimeout(() => {
          recoveryCardDoneTimer = null;
          recoveryCardTerminalApplied.value = false;
          refreshRecoveryCard();
        }, RECOVERY_CARD_DONE_VISIBLE_MS);
      }
      return;
    }
    clearRecoveryCardDoneTimer();
  };

  const dismissRecoveryCard = () => {
    recoveryCardDismissedForTurn.value = true;
    refreshRecoveryCard();
  };

  /** 新一轮提问 / 会话重置：复位本轮关闭标记与完成态，让提示重新可用。 */
  const resetRecoveryCard = () => {
    clearRecoveryCardDoneTimer();
    recoveryCardDismissedForTurn.value = false;
    recoveryCardStoppedByUser.value = false;
    recoveryCardTerminalApplied.value = false;
    recoveryCardEngagedForTurn.value = false;
    recoveryGraceExpired.value = false;
    recoveryUnknownCycles = 0;
    refreshRecoveryCard();
  };

  /**
   * 后台一轮结束（含切走页面再回来后的恢复收敛）时的统一收尾。
   *
   * 恢复路径此前只置了「终态已对齐」标记，没有走流结束那套收尾，于是思考卡片里那一步
   * 仍是 pending：秒表继续走、转圈一直挂着，而此时恢复卡片已经
   * 消失、输入框也已解锁——界面自相矛盾。秒表由「最后一条 pending 项」驱动，所以这里
   * 必须把挂起项落定。
   */
  const settleRecoveredTimeline = () => {
    const msg = currentStreamAgentMessage();
    if (msg) {
      settlePendingTimelineSteps(msg.processTimeline);
      if (Array.isArray(msg.logs)) {
        msg.logs.forEach((log) => {
          if (
            log.status === "pending"
            && log.category !== "permission"
            && log.category !== "external"
          ) {
            log.status = "success";
          }
        });
      }
      msg.isThinking = false;
      // 该字段是 string（与 agentscopeSseHandlers 里清空时的 "" 一致），
      // 原先赋 false 会把它变成非字符串，下游按字符串处理时语义不确定
      msg.processNarrationPending = "";
    }
    options.clearThoughtTimer();
    options.clearStallTimer();
    options.clearStalledPrompt();
  };

  /**
   * 终态已写入界面后的统一收尾。
   *
   * 所有「本轮已收敛」的路径都必须走这里：落定挂起时间线、清掉在途草稿、清掉快照、
   * 停掉事件续显并刷新恢复卡片。否则会出现「恢复卡片消失、秒表还在走、输入框仍锁」
   * 这类互相矛盾的状态，或让下一次挂载把已经过期的草稿再还原出来。
   */
  const finishRecoveredTurn = () => {
    const settledTarget = currentStreamAgentMessage();
    settleRecoveredTimeline();
    if (settledTarget && !isSuspendedHistoryStatus(settledTarget.status)) {
      settlePendingCardsOnTerminal(settledTarget, settledTarget.status);
    }
    options.setActiveStreamDraft(null);
    // 这一轮已经收敛/落库：停止等待中的“待确认复活”，绝不能把正常完成的卡片再改回
    // pending。watcher 可能早已停止，stopAndClear 同时会清 pendingReviveTarget。
    options.getStopPendingReviveWatch()?.();
    options.setStopPendingReviveWatch(null);
    clearPendingReviveTarget();
    // 目标已收敛：在途轮询带的是收敛前的位置，回来时不能再写游标/草稿。
    options.bumpStreamReplayGeneration();
    recoveryGraceExpired.value = false;
    recoveryUnknownCycles = 0;
    // 本端仍在读流、运行固化报表或仍有待确认卡时不要提前解锁：可见性同步可能在流健康推进、
    // 报表执行中或等待审批期间跑到这里。
    if (!options.isSavedReportRunning?.()) {
      if (
        !options.getStreamInFlight()
        && options.isProcessing.value
        && !options.pendingPermissionLocking.value
      ) {
        options.invalidateSavedReportRuns?.();
        options.isProcessing.value = false;
      }
    }
    recoveryCardTerminalApplied.value = true;
    clearStreamReplayTimer();
    options.clearStreamSnapshot(options.conversationId.value);
    refreshRecoveryCard();
  };

  /**
   * 挂载后还原草稿：草稿自带 trace_id，落库终态到达时会被 `planHistorySync` 精确命中
   * 并覆盖，因此这里只需把它放回消息列表即可。
   *
   * 只还原了用户提问（首片正文还没到）时不再伪造一条空的助手气泡：交给运行恢复器
   * 从事件日志 / Redis 会话历史补出草稿，避免界面上出现永远空白的回答。
   */
  const restoreEmbedStreamSnapshot = async (expectedGeneration?: number) => {
    const cid = options.conversationId.value;
    if (!cid || options.isEmbedUnmounted()) return;
    let shouldKickRecovery = false;
    try {
      if (
        expectedGeneration !== undefined
        && expectedGeneration !== options.getConversationInitializationGeneration()
      ) {
        return;
      }
      // 无论有没有快照，首屏历史落定后都值得做一次有界收敛：
      // 任务可能在历史请求与 run-status 之间刚好跑完，此时没有任何状态翻转事件。
      shouldKickRecovery = true;
      const snapshot = readStreamSnapshot(cid);
      if (!snapshot) return;
      if (
        (expectedGeneration !== undefined
          && expectedGeneration !== options.getConversationInitializationGeneration())
        || options.conversationId.value !== cid
      ) {
        return;
      }

      const traceId = String(snapshot.traceId || "").trim();
      const existingAgent = traceId
        ? options.messages.value.find(
            (message) => message.role === "agent" && message.trace_id === traceId,
          )
        : undefined;
      if (existingAgent) {
        const existingSuspended = isSuspendedHistoryStatus(existingAgent.status);
        const snapshotHasResumableCard = Boolean(
          snapshot.draft?.pendingPermission
          || snapshot.draft?.pendingExternalExecution
          || snapshot.resumeOwned === true,
        );
        if (!existingSuspended || !snapshotHasResumableCard) {
          // 落库终态已经在界面上（或已无待恢复卡片/恢复流草稿），草稿没有价值。
          options.clearStreamSnapshot(cid);
          return;
        }
        // 挂起轮（awaiting_permission / awaiting_external_execution）会当场落库以防放弃后
        // 丢历史，刷新时首屏历史会先渲染出同 trace_id 的挂起消息（不含可点审批卡）。此时
        // 不能清掉快照，应原地把待确认卡片与恢复流增量挂回该条消息，既无重复气泡、又保留
        // 继续审批与断线恢复能力。
        existingAgent.isHistory = false;
        if (snapshot.draft?.pendingPermission && !existingAgent.pendingPermission) {
          existingAgent.pendingPermission =
            snapshot.draft.pendingPermission as unknown as Message["pendingPermission"];
        }
        if (snapshot.draft?.pendingExternalExecution && !existingAgent.pendingExternalExecution) {
          existingAgent.pendingExternalExecution =
            snapshot.draft.pendingExternalExecution as unknown as Message["pendingExternalExecution"];
        }
        if (snapshot.resumeOwned === true) {
          if (
            snapshot.draft?.content
            && snapshot.draft.content.length > String(existingAgent.content || "").length
          ) {
            existingAgent.content = snapshot.draft.content;
          }
          if (
            snapshot.draft?.reasoningContent
            && snapshot.draft.reasoningContent.length
              > String(existingAgent.reasoningContent || "").length
          ) {
            existingAgent.reasoningContent = snapshot.draft.reasoningContent;
          }
          if (
            Array.isArray(snapshot.draft?.processTimeline)
            && snapshot.draft.processTimeline.length > (existingAgent.processTimeline?.length || 0)
          ) {
            existingAgent.processTimeline =
              snapshot.draft.processTimeline as Message["processTimeline"];
          }
          options.setActiveStreamDraft({
            conversationId: cid,
            msg: existingAgent,
            lastAppliedSeq: Number(snapshot.lastSeq || 0) || 0,
            resumeOwned: true,
          });
          recoveryGraceExpired.value = false;
          refreshRecoveryCard();
          options.streamReplayCursor.value = {
            lastSeq: Number(snapshot.lastSeq || 0) || 0,
            traceId: String(snapshot.traceId || ""),
          };
          // 无论 run-status 当前是 active、unknown 还是 false，都必须先登记草稿再走
          // armPendingRevive，待服务端最新历史核验确认未落库后再决定是否复活卡片。
          if (options.statusUnknown.value) void options.refreshCurrentRunStatus();
          armPendingRevive(existingAgent);
        }
        await nextTick();
        if (options.isEmbedUnmounted()) return;
        options.scrollToBottom(true);
        return;
      }

      const restored: Message[] = [];
      const userContent = String(snapshot.user?.content || "");
      // 只跟最后一条用户消息比：同一会话里重复提问时，按全列表匹配会误判「提问已存在」，
      // 把快照里本轮的提问吞掉。
      const lastLocalUser = [...options.messages.value]
        .reverse()
        .find((message) => message.role === "user");
      const userAlreadyVisible = userContent
        ? String(lastLocalUser?.content || "") === userContent
        : true;
      if (userContent && !userAlreadyVisible) {
        restored.push({
          id: Date.now(),
          trace_id: snapshot.traceId,
          role: "user",
          content: userContent,
          logs: [],
          isThinking: false,
          feedback: null,
          timestamp: snapshot.user?.timestamp,
        });
      }
      let restoredAgent: Message | null = null;
      if (hasRestorableDraft(snapshot.draft)) {
        restoredAgent = {
          id: Date.now() + 1,
          trace_id: snapshot.traceId,
          role: "agent",
          content: snapshot.draft?.content || "",
          reasoningContent: snapshot.draft?.reasoningContent,
          processTimeline: snapshot.draft?.processTimeline as Message["processTimeline"],
          logs: [],
          isThinking: false,
          feedback: null,
          agentName: snapshot.draft?.agentName,
          agentDisplayName: snapshot.draft?.agentDisplayName,
          agentType: snapshot.draft?.agentType,
          agentAvatarUrl: snapshot.draft?.agentAvatarUrl,
          timestamp: snapshot.user?.timestamp,
          // 交互态是 upsert 终态：先还原，事件续显若还能拉到请求事件会再次覆盖为最新状态。
          pendingPermission:
            snapshot.draft?.pendingPermission as unknown as Message["pendingPermission"],
          pendingExternalExecution:
            snapshot.draft?.pendingExternalExecution as unknown as Message["pendingExternalExecution"],
          userQuestion: snapshot.draft?.userQuestion as unknown as Message["userQuestion"],
          businessConfirmation:
            snapshot.draft?.businessConfirmation as unknown as Message["businessConfirmation"],
        };
        restored.push(restoredAgent);
      }
      if (!restored.length) return;

      options.messages.value = [...options.messages.value, ...restored];

      if (restoredAgent) {
        // 登记续显目标：切回后事件要点进这条草稿，卸载前也要靠它强制落盘。
        options.setActiveStreamDraft({
          conversationId: cid,
          msg: restoredAgent,
          lastAppliedSeq: Number(snapshot.lastSeq || 0) || 0,
          // 恢复流写出的正文不进事件日志：刷新后仍要禁止按日志重建，否则首拉会把
          // 快照里的正文换回挂起前的旧内容。
          resumeOwned: snapshot.resumeOwned === true,
        });
        recoveryGraceExpired.value = false;
        // 草稿已还原：恢复卡片立即反映「已接管续显」。
        refreshRecoveryCard();
        // 游标随快照恢复：after_seq 从已渲染的进度续起，避免重复叠加正文。
        options.streamReplayCursor.value = {
          lastSeq: Number(snapshot.lastSeq || 0) || 0,
          traceId: String(snapshot.traceId || ""),
        };
        // 恢复流写出的草稿必须先登记 activeStreamDraft，再统一走 armPendingRevive：
        // 即使 run-status 当前为 false，也不得绕过服务端最新历史核验直接复活卡片。
        if (snapshot.resumeOwned === true && traceId) {
          if (options.statusUnknown.value) void options.refreshCurrentRunStatus();
          armPendingRevive(restoredAgent);
        }
        await nextTick();
        if (options.isEmbedUnmounted()) return;
        options.scrollToBottom(true);
      } else if (!userAlreadyVisible) {
        // 只还原了提问：先让用户看见本轮问题，助手草稿由恢复器补建。
        await nextTick();
        if (options.isEmbedUnmounted()) return;
        options.scrollToBottom();
      }
    } finally {
      const generationStillCurrent =
        expectedGeneration === undefined
        || expectedGeneration === options.getConversationInitializationGeneration();
      if (
        shouldKickRecovery
        && generationStillCurrent
        && !options.isEmbedUnmounted()
        && cid === options.conversationId.value
      ) {
        afterStreamSnapshotRestored?.();
      }
    }
  };

  /**
   * 切回页面 / 刷新后继续显示本轮正在产生的思考、工具时间线与正文。
   * 事件日志只做过程可视化：终态仍由 syncLatestSessionHistory 以落库历史为准，
   * 因此这里的 gap 只告警、不中断。
   */
  const pollConversationStreamEvents = async () => {
    const cid = options.conversationId.value;
    if (!cid || options.getStreamReplayInFlight()) return;
    // 草稿必须属于当前会话：切换会话瞬间的残留草稿（属于上一个会话）绝不能当续显目标，
    // 否则事件会写进已脱离消息列表的孤儿对象，而当前会话永远看不到进度。
    let activeDraft = options.getActiveStreamDraft();
    if (activeDraft && !isDraftBoundToConversation(activeDraft, cid)) {
      options.setActiveStreamDraft(null);
      activeDraft = null;
      options.setStreamReplayPrimed(false);
      // 草稿槽被清空后恢复器/输入锁判据要立刻跟上，避免残留的 recoveryPending 继续轮询。
      refreshRecoveryCard();
    }
    // 本轮正文由恢复流独占写出：高频增量帧实时下发时不带序号、无法精确推进 lastAppliedSeq，
    // 暂不启用事件续显以避免正文重复，等落库终态同步收敛。
    if (activeDraft?.resumeOwned) return;
    options.setStreamReplayInFlight(true);
    try {
      // 幂等防线的最后一道：以「草稿已应用到哪」与游标的较大者作为起点。
      // 游标会随快照恢复 / 会话重置归零，一旦它落后于草稿的真实进度，旧事件就会被
      // 再叠加一遍——表现为同一条回复里整段正文重复。
      const draftAppliedSeq = Math.max(0, Number(activeDraft?.lastAppliedSeq ?? 0) || 0);
      const afterSeq = Math.max(
        Number(options.streamReplayCursor.value.lastSeq || 0) || 0,
        draftAppliedSeq,
      );
      // 代次在发请求前取定：await 期间实时流可能已接管（或已换会话 / 开新一轮），那批结果
      // 属于作废前的进度，必须整批丢弃，否则会把旧事件写进已推进过的草稿。
      const replayGeneration = options.getStreamReplayGeneration();
      const response = await axios.get(
        `/api/v1/chat/conversation/${encodeURIComponent(cid)}/stream-events`,
        {
          params: { after_seq: afterSeq },
          headers: options.embedAuthHeaders(),
        },
      );
      // await 期间可能已经切走：这批结果属于上一个会话，直接丢弃，否则会把它的进度
      // 写进当前会话的草稿、或把游标推到一个不相干的序号上。
      if (options.isEmbedUnmounted() || options.conversationId.value !== cid) return;
      // 期间实时流已接管续显：同样整批丢弃（见 stopReplayForLiveStream）。
      if (replayGeneration !== options.getStreamReplayGeneration()) return;
      const data = (response.data?.data || {}) as Record<string, any>;
      const plan = planStreamReplay(data.events, {
        lastSeq: afterSeq,
        traceId: options.streamReplayCursor.value.traceId,
      });
      if (plan.gap) {
        console.warn("[EmbedChat] 事件日志出现断层，过程展示可能不完整，终态仍以历史为准");
      }
      const currentDraft = options.getActiveStreamDraft();
      const replayTarget = currentDraft?.msg ?? null;
      if (replayTarget) {
        const replayEvents = plan.events as Record<string, any>[];
        // 判定同样以「有效起点」为准：草稿进度领先于游标时不属于首次拉取，绝不能清空重建，
        // 否则会先清掉已有正文、再只补增量，内容反而丢失。
        const isFirstPoll = shouldResetDraftBeforeReplay(
          { lastSeq: afterSeq },
          {
            hasContent: Boolean(
              String(replayTarget.content || "").trim()
                || (Array.isArray(replayTarget.processTimeline)
                  && replayTarget.processTimeline.length > 0),
            ),
          },
          options.getStreamReplayPrimed(),
        );
        if (isFirstPoll && replayEvents.length > 0) {
          resetDraftForReplay(replayTarget);
          // 内容已清空：应用进度同步归位到本次起点，异常中断也不会跳过后续事件。
          if (currentDraft) currentDraft.lastAppliedSeq = afterSeq;
        }
        // 首拉在重建后应用全部存活事件；增量轮询只应用游标之后的增量。gap 只影响头部
        // 是否完整，不再决定是否重建（见上）。
        const shouldReplayEvents = !isFirstPoll || replayEvents.length > 0;
        if (shouldReplayEvents) {
          const batchedReplayEvents = coalesceReplayTextEvents(replayEvents);
          let replayedCount = 0;
          for (const event of batchedReplayEvents) {
            replayedCount += 1;
            if (replayedCount % 20 === 0) {
              await new Promise((resolve) => setTimeout(resolve, 0));
              if (
                options.isEmbedUnmounted()
                || options.conversationId.value !== cid
                || replayGeneration !== options.getStreamReplayGeneration()
                || options.getStreamInFlight()
              ) {
                return;
              }
            }
            options.applyPermissionStreamEvent(replayTarget, event, { replay: true });
          }
          flushTimelineNarrationDelta(replayTarget);
          options.addRecoverySyncedEventCount(replayEvents.length);
          if (replayEvents.length) {
            await nextTick();
            // await 期间可能已切会话/换写入方/被卸载：此时再写游标与草稿就是跨会话写脏。
            if (
              options.isEmbedUnmounted()
              || options.conversationId.value !== cid
              || replayGeneration !== options.getStreamReplayGeneration()
              || options.getStreamInFlight()
            ) {
              return;
            }
            options.scrollToBottom();
          }
        }
        options.setStreamReplayPrimed(true);
        options.streamReplayCursor.value = {
          lastSeq: plan.lastSeq,
          traceId: String(replayTarget.trace_id || ""),
        };
        // 草稿自身记下已应用到的 seq：即便游标将来归零，也不会重放旧事件。
        const latestDraft = options.getActiveStreamDraft();
        if (latestDraft) {
          latestDraft.lastAppliedSeq = Math.max(draftAppliedSeq, Number(plan.lastSeq || 0) || 0);
        }
        maybePersistStreamSnapshot(true);
        // 进度推进了：刷新恢复卡片上的阶段 / 步数 / 已同步事件数。
        refreshRecoveryCard();
      } else {
        options.streamReplayCursor.value = {
          ...options.streamReplayCursor.value,
          lastSeq: plan.lastSeq,
        };
      }
      // run_available=false 表示运行锁查询本身不可信（Redis/配置异常），不得据此永久
      // 停掉续显；只有「确认已结束」且草稿已经收敛时才停。终态同步成功后也会清定时器。
      if (
        data.run_active === false
        && data.run_available !== false
        && !options.getActiveStreamDraft()
      ) {
        // 本轮已结束且没有待收敛草稿：停止续显，转交历史终态同步。
        clearStreamReplayTimer();
      }
    } catch (error) {
      if (isAuthError(error) || isAuthExpired()) {
        clearStreamReplayTimer();
        return;
      }
      console.warn("[EmbedChat] 拉取会话流事件失败", error);
    } finally {
      options.setStreamReplayInFlight(false);
    }
  };

  /** 只在页面可见时轮询；hidden 时仅暂停，游标保留在原处。 */
  const scheduleStreamReplay = () => {
    if (options.isEmbedUnmounted()) return;
    // 一段回复只允许一个写入方：客户端实时流在途时正文/思考由它推进，续显不得抢写
    // （两路同写会让同一段正文出现两次）。这里再兜一层，防止调用方绕过恢复器的闸门；
    // 必须先于 clearStreamReplayTimer()，否则会误判为「没有续显活动」而不丢弃在途结果。
    if (options.getStreamInFlight()) {
      stopReplayForLiveStream();
      return;
    }
    clearStreamReplayTimer();
    if (document.visibilityState !== "visible" || !options.getHasPermission() || isAuthExpired()) {
      return;
    }
    // 本轮正文由恢复流独占写出：高频增量帧实时下发时不带序号、无法精确推进 lastAppliedSeq，
    // 暂不启用事件续显以避免正文重复，等落库终态同步收敛。
    if (options.getActiveStreamDraft()?.resumeOwned) return;
    // 续显接管意味着 SSE 已不再推进（切页面回来 / 流已结束）。提示交给恢复卡片：
    // 它装得下后台状态、执行阶段与同步进度，并且可以被用户手动关闭。
    refreshRecoveryCard();
    options.setStreamReplayTimer(
      setTimeout(async () => {
        await pollConversationStreamEvents();
        if (options.getStreamReplayTimer() !== null) scheduleStreamReplay();
      }, STREAM_REPLAY_POLL_INTERVAL_MS),
    );
  };

  let recoveryDraftInFlight = false;

  /**
   * 无草稿时补建恢复现场。
   *
   * 快照是「发送后最多 1.5s 才可能生成」的尽力而为兜底：首片正文/时间线到达之前刷新、
   * 隐私模式禁用存储、或 reload 分支误清，都会让恢复器手里没有草稿。此时续显不会启动，
   * 而 `/chat/history`（审计表）在落库前根本没有本轮——界面既看不到提问也看不到过程。
   * 这里从 Redis 会话历史（ContextStep 已提前写入本轮 user）取回提问，补一条助手占位，
   * 让事件续显有落点；终态到达后仍由 `planHistorySync` 覆盖。
   */
  const ensureRecoveryDraft = async () => {
    if (options.isEmbedUnmounted() || recoveryDraftInFlight || options.getActiveStreamDraft()) {
      return false;
    }
    const cid = options.conversationId.value;
    if (!cid || !options.getHasPermission()) return false;
    // 首屏/切会话历史尚未落地：此刻建草稿会被随后的历史整体替换掉。
    if (options.getIsLoadingHistory()) return false;
    // 客户端实时流在途：正文已有确定的写入方，补占位只会多出第二个气泡。
    if (options.getStreamInFlight()) return false;
    // 界面末尾已有一条「实时流刚渲染完、尚未落库」的完整助手消息：那是本轮自己的产物，
    // 此刻再补占位会在它下面多出第二个气泡（后续终态同步只 update 其中一条）。
    // 判断正文时要先剥掉本端传输错误后缀：只有一句「[错误: …]」不等于真实产出，
    // 否则该轮会既不补草稿、也拿不到续显，永久停在错误后缀上。
    const lastMeaningful = [...options.messages.value]
      .reverse()
      .find((message) => message.role !== "system");
    const lastMeaningfulBody = lastMeaningful
      ? stripClientStreamErrorSuffix(
          lastMeaningful.content,
          lastMeaningful.clientTransportErrorSuffix,
        )
      : "";
    if (
      lastMeaningful?.role === "agent"
      && lastMeaningful.isHistory !== true
      && String(lastMeaningfulBody || "").trim()
    ) {
      return false;
    }
    // 运行锁已确认释放：这一轮要么已落库（终态同步负责），要么已失败，不要伪造进行中。
    if (!options.remoteRunActive.value) return false;
    recoveryDraftInFlight = true;
    try {
      const response = await axios.get(`/api/v1/chat/conversation/${encodeURIComponent(cid)}`, {
        params: { limit: 3 },
        headers: options.embedAuthHeaders(),
      });
      if (
        options.isEmbedUnmounted()
        || options.conversationId.value !== cid
        || options.getActiveStreamDraft()
      ) {
        return false;
      }
      if (!options.remoteRunActive.value || !isApiSuccess(response.data)) return false;
      const history = Array.isArray(response.data?.data?.messages)
        ? (response.data.data.messages as Record<string, any>[])
        : [];
      const last = history.length ? history[history.length - 1] : null;
      if (!last || last.role !== "user" || !String(last.content || "").trim()) return false;

      const lastLocalUser = [...options.messages.value]
        .reverse()
        .find((message) => message.role === "user");
      if (!lastLocalUser || String(lastLocalUser.content || "") !== String(last.content || "")) {
        options.messages.value.push({
          id: Date.now(),
          role: "user",
          content: String(last.content || ""),
          files: Array.isArray(last.files) ? (last.files as ChatFile[]) : undefined,
          logs: [],
          isThinking: false,
          feedback: null,
          timestamp: last.timestamp,
        });
      }
      // 用 ref 包一层与正常发送路径保持一致：activeStreamDraft 持有的是响应式对象，
      // 续显写入才能驱动消息气泡更新。
      const placeholder = ref<Message>({
        id: Date.now() + 1,
        role: "agent",
        content: "",
        isThinking: true,
        thinkingText: "正在恢复输出…",
        logs: [],
        thoughtStartTime: Date.now(),
        thoughtDuration: "0.0",
        isThoughtExpanded: options.config.expandThoughts,
        timestamp: new Date().toISOString(),
      });
      options.messages.value.push(placeholder.value);
      options.setActiveStreamDraft({
        conversationId: cid,
        msg: placeholder.value,
        lastAppliedSeq: 0,
      });
      options.streamReplayCursor.value = { lastSeq: 0, traceId: "" };
      options.setStreamReplayPrimed(false);
      recoveryGraceExpired.value = false;
      recoveryUnknownCycles = 0;
      refreshRecoveryCard();
      await nextTick();
      options.scrollToBottom(true);
      scheduleStreamReplay();
      return true;
    } catch (error) {
      console.warn("[EmbedChat] 从会话历史补建恢复草稿失败", error);
      return false;
    } finally {
      recoveryDraftInFlight = false;
    }
  };

  watch([options.remoteRunActive, options.remoteRunBusy, options.isProcessing], refreshRecoveryCard);
  if (options.remoteRunActive.value) refreshRecoveryCard();

  /**
   * 流刚结束时加速 run-status 收敛。
   *
   * 正常情况下 SSE 的 `run_status` 终态事件会把 `remoteRunActive` 立即翻回 false；但切
   * 后台、代理缓冲或异常中断会让这一帧丢失，此后只能等 1.5s 轮询。这里在流结束后补做
   * 一次带退避的核验，把「界面已输出完、快捷按钮却点不动」的窗口压到最小。
   *
   * 刻意不清零 `remoteRunActive`：流被中断时后台 producer 可能仍在运行，直接放开会与
   * 服务端会话锁冲突。是否真的空闲，一律以后端 run-status 为准。
   */
  let runStatusNudgeTimer: ReturnType<typeof setTimeout> | null = null;
  const nudgeRunStatusConvergence = async (attempt = 0) => {
    if (runStatusNudgeTimer) {
      clearTimeout(runStatusNudgeTimer);
      runStatusNudgeTimer = null;
    }
    if (options.isEmbedUnmounted() || !options.conversationId.value) return;
    // 必须 await：否则下面读到的还是请求发出前的旧值（仍是 true），会无条件多排一次
    // 定时器，导致每轮正常结束的对话都白白多发一次 run-status 请求。
    await options.refreshCurrentRunStatus();
    if (options.isEmbedUnmounted() || !options.conversationId.value) return;
    // 网络已返回，此时读到的才是真实状态；已空闲或重试次数用尽就不再打扰后端。
    if (!shouldContinueRunStatusNudge(options.remoteRunActive.value, attempt)) return;
    runStatusNudgeTimer = setTimeout(() => {
      runStatusNudgeTimer = null;
      void nudgeRunStatusConvergence(attempt + 1);
    }, RUN_STATUS_NUDGE_INTERVAL_MS);
  };
  const clearRunStatusNudge = () => {
    if (runStatusNudgeTimer) {
      clearTimeout(runStatusNudgeTimer);
      runStatusNudgeTimer = null;
    }
  };

  /**
   * 在 `onMounted` 中启动运行恢复器、可见性同步与 pagehide/pageshow 兜底监听。
   * 返回清理句柄供 `onUnmounted` 统一注销。
   */
  let stopRemoteRunWatch: (() => void) | null = null;
  let stopRecoveryPendingWatch: (() => void) | null = null;
  const mountRunRecoveryLoop = () => {
    // 切回前台（切回 App 或多标签页）时自动探测并拉取最新会话历史，支持退避轮询直到后台持久化完成
    let visibilitySyncTimer: any = null;
    let visibilitySyncGeneration = 0;
    let activeReviveSync: { epoch: number; generation: number } | null = null;
    const clearVisibilitySyncTimer = (invalidateInFlight = false) => {
      if (invalidateInFlight) {
        visibilitySyncGeneration += 1;
        activeReviveSync = null;
      }
      if (visibilitySyncTimer) {
        clearTimeout(visibilitySyncTimer);
        visibilitySyncTimer = null;
      }
    };
    options.setCancelPendingHistorySync(() => clearVisibilitySyncTimer(true));

    type SyncLatestSessionHistoryOptions = {
      allowReviveAtEpoch?: number;
      hadSuccessfulFetch?: boolean;
    };
    const syncLatestSessionHistory = async (
      attempt = 1,
      maxAttempts = 15,
      syncOptions?: SyncLatestSessionHistoryOptions,
    ) => {
      // 请求可能在组件卸载后才返回：不要再写已销毁实例的消息/草稿/快照。
      if (options.isEmbedUnmounted()) return;
      if (!options.conversationId.value || !options.getHasPermission()) return;
      // 多尝试的可见性/终态同步若在 pendingReviveArmed 期间启动，自动继承当前核验代次，
      // 避免后续同步覆写定时器时把 allowReviveAtEpoch 冲掉导致中断卡片漏复活。
      if (
        syncOptions?.allowReviveAtEpoch === undefined
        && maxAttempts > 1
        && pendingReviveTarget
        && pendingReviveArmed
      ) {
        syncOptions = { allowReviveAtEpoch: pendingReviveVerifyEpoch };
      }
      if (syncOptions?.allowReviveAtEpoch !== undefined && maxAttempts < 5) {
        maxAttempts = 5;
      }
      const syncGeneration = visibilitySyncGeneration;
      if (syncOptions?.allowReviveAtEpoch !== undefined) {
        activeReviveSync = {
          epoch: syncOptions.allowReviveAtEpoch,
          generation: syncGeneration,
        };
      }
      // 本次同步服务于哪个会话：await 期间可能已经切走，那时任何写入（尤其是 reload 分支
      // 的 clearStreamSnapshot）都会打到新会话身上。
      const startedForConversation = options.conversationId.value;
      const conversationChanged = () => options.conversationId.value !== startedForConversation;

      const scheduleHistoryRetry = (
        nextAttempt = attempt + 1,
        nextOptions: SyncLatestSessionHistoryOptions | undefined = syncOptions,
      ) => {
        if (syncGeneration !== visibilitySyncGeneration) return;
        if (nextAttempt > maxAttempts || document.visibilityState !== "visible") return;
        clearVisibilitySyncTimer();
        visibilitySyncTimer = setTimeout(() => {
          if (syncGeneration !== visibilitySyncGeneration) return;
          void syncLatestSessionHistory(nextAttempt, maxAttempts, nextOptions);
        }, 1500);
      };

      // 首屏/切会话历史尚未落地：messages 可能为空，reload 会与首屏请求互相覆盖，
      // 甚至把尚未还原的快照提前删掉。等历史落地后下一轮再收敛；若已是末次 revive 核验，
      // 延后复查而不消耗最后一次核验机会。
      if (options.getIsLoadingHistory()) {
        if (attempt >= maxAttempts && syncOptions?.allowReviveAtEpoch !== undefined) {
          scheduleHistoryRetry(attempt, syncOptions);
        } else {
          scheduleHistoryRetry();
        }
        return;
      }

      let historyFetchSucceeded = false;
      try {
        const headers: any = {};
        if (options.config.token) {
          headers["Authorization"] = `Bearer ${options.config.token}`;
          headers["X-API-Key"] = options.config.token;
        }
        // 只需要最新一条：page_size=5 会让后端每次都把 5 条完整记录（含 summary /
        // reasoning / process_timeline / citations）及其 enrichment 一起返回，而恢复器
        // 每 3s 就要拉一次。page_size=1 直接把恢复期的载荷与后端开销压到最小。
        const res = await axios.get("/api/v1/chat/history", {
          params: { conversation_id: options.conversationId.value, page: 1, page_size: 1 },
          headers,
        });
        if (options.isEmbedUnmounted() || syncGeneration !== visibilitySyncGeneration) return;
        historyFetchSucceeded =
          isApiSuccess(res.data) && Array.isArray(res.data?.data?.items);
        if (historyFetchSucceeded && res.data.data.items.length > 0) {
          const latestServerItem = res.data.data.items[0];
          if (options.conversationId.value !== startedForConversation) return;
          // 合并决策交给纯函数：既要把后台落库的结果取回来，又不能产生重复气泡
          // 或把更早轮次的陈留记录贴到新提问下面。
          const action = planHistorySync(
            options.messages.value,
            {
              trace_id: latestServerItem?.trace_id,
              summary: latestServerItem?.summary,
              query: latestServerItem?.query,
              reasoning_content: latestServerItem?.reasoning_content,
              process_timeline: Array.isArray(latestServerItem?.process_timeline)
                ? latestServerItem.process_timeline
                : null,
              status: latestServerItem?.status,
              created_at: latestServerItem?.created_at,
            },
            { hasUnsettledDraft: options.getActiveStreamDraft() !== null },
          );
          if (action.kind === "reload") {
            if (options.conversationId.value !== startedForConversation) return;
            await options.fetchConversationHistory(false);
            if (
              options.isEmbedUnmounted()
              || conversationChanged()
              || syncGeneration !== visibilitySyncGeneration
              || options.getStreamInFlight()
            ) {
              return;
            }
            const latestVisible = latestServerItem?.trace_id
              ? options.messages.value.some(
                  (message) =>
                    message.role === "agent" && message.trace_id === latestServerItem.trace_id,
                )
              : options.messages.value.length > 0;
            if (!latestVisible) {
              scheduleHistoryRetry();
              return;
            }
            finishRecoveredTurn();
            clearVisibilitySyncTimer();
            await nextTick();
            if (options.isEmbedUnmounted()) return;
            options.scrollToBottom();
            return;
          }
          if (action.kind === "update" || action.kind === "fill") {
            const currentMsg = options.messages.value[action.index];
            if (currentMsg) {
              if (action.kind === "update") {
                currentMsg.trace_id = currentMsg.trace_id || latestServerItem.trace_id;
              }
              const serverSummary = String(latestServerItem.summary ?? "");
              if (serverSummary) currentMsg.content = serverSummary;
              currentMsg.reasoningContent =
                latestServerItem.reasoning_content ?? currentMsg.reasoningContent;
              if (
                Array.isArray(latestServerItem.process_timeline)
                && latestServerItem.process_timeline.length > 0
              ) {
                currentMsg.processTimeline = hydrateHistoryProcessTimeline(
                  latestServerItem.process_timeline,
                  latestServerItem.reasoning_content,
                );
              }
              currentMsg.citations = latestServerItem.citations ?? currentMsg.citations;
              if (latestServerItem.status) currentMsg.status = latestServerItem.status;
              settlePendingCardsOnTerminal(currentMsg, latestServerItem.status);
              currentMsg.isThinking = false;
              if (!currentMsg.agentName) {
                currentMsg.agentName = latestServerItem.agent_name ?? undefined;
                currentMsg.agentDisplayName =
                  latestServerItem.agent_display_name
                  || (String(latestServerItem.agent_name || "").startsWith("sys_")
                    ? "系统助手"
                    : undefined);
                currentMsg.agentType = latestServerItem.agent_type ?? undefined;
                currentMsg.agentAvatarUrl = latestServerItem.agent_avatar_url ?? undefined;
                currentMsg.prompt_tokens = latestServerItem.prompt_tokens ?? undefined;
                currentMsg.completion_tokens = latestServerItem.completion_tokens ?? undefined;
                currentMsg.total_tokens = latestServerItem.total_tokens ?? undefined;
              }
            }
          } else if (action.kind === "append") {
            const appendTraceId = String(latestServerItem.trace_id || "");
            if (
              appendTraceId
              && options.messages.value.some(
                (message) => message.role === "agent" && message.trace_id === appendTraceId,
              )
            ) {
              finishRecoveredTurn();
              clearVisibilitySyncTimer();
              return;
            }
            options.messages.value.push({
              id: Date.now(),
              trace_id: latestServerItem.trace_id,
              role: "agent",
              content: latestServerItem.summary,
              reasoningContent: latestServerItem.reasoning_content ?? undefined,
              processTimeline: hydrateHistoryProcessTimeline(
                latestServerItem.process_timeline,
                latestServerItem.reasoning_content,
              ),
              citations: latestServerItem.citations ?? undefined,
              logs: [],
              isThinking: false,
              feedback: null,
              status: latestServerItem.status ?? undefined,
              agentName: latestServerItem.agent_name ?? undefined,
              agentDisplayName:
                latestServerItem.agent_display_name
                || (String(latestServerItem.agent_name || "").startsWith("sys_")
                  ? "系统助手"
                  : undefined),
              agentType: latestServerItem.agent_type ?? undefined,
              agentAvatarUrl: latestServerItem.agent_avatar_url ?? undefined,
              prompt_tokens: latestServerItem.prompt_tokens ?? undefined,
              completion_tokens: latestServerItem.completion_tokens ?? undefined,
              total_tokens: latestServerItem.total_tokens ?? undefined,
              timestamp: latestServerItem.created_at,
            });
          }
          if (action.kind !== "ignore") {
            const lastLocalUserIndex = (() => {
              for (let index = options.messages.value.length - 1; index >= 0; index -= 1) {
                const item = options.messages.value[index];
                if (item?.role === "user") return index;
              }
              return -1;
            })();
            const actionIsForCurrentTurn =
              action.kind === "append"
              || (typeof action.index === "number" && action.index > lastLocalUserIndex);
            if (actionIsForCurrentTurn) {
              finishRecoveredTurn();
            }
            clearVisibilitySyncTimer();
            await nextTick();
            if (options.isEmbedUnmounted()) return;
            options.scrollToBottom();
            return;
          }
          if (conversationChanged()) return;
          const latestTrace = String(latestServerItem?.trace_id || "");
          let lastLocalUserIndex = -1;
          for (let index = options.messages.value.length - 1; index >= 0; index -= 1) {
            const item = options.messages.value[index];
            if (item?.role === "user") {
              lastLocalUserIndex = index;
              break;
            }
          }
          const lastLocalUser =
            lastLocalUserIndex >= 0 ? options.messages.value[lastLocalUserIndex] : null;
          const latestSyncedIndex = latestTrace
            ? options.messages.value.findIndex(
                (message) => message.role === "agent" && message.trace_id === latestTrace,
              )
            : -1;
          const isLatestTurn =
            latestSyncedIndex > lastLocalUserIndex
            && Boolean(latestServerItem?.query)
            && Boolean(lastLocalUser)
            && String(lastLocalUser?.content || "") === String(latestServerItem.query || "");
          if (
            latestSyncedIndex !== -1
            && isLatestTurn
            && !isSuspendedHistoryStatus(latestServerItem?.status)
          ) {
            if (options.getActiveStreamDraft()) {
              finishRecoveredTurn();
            } else {
              options.clearStreamSnapshot(options.conversationId.value);
            }
            clearVisibilitySyncTimer();
            return;
          }
        }
      } catch (err) {
        historyFetchSucceeded = false;
        if (isAuthError(err) || isAuthExpired()) {
          return;
        }
        console.warn("[LifeCycle] Failed to sync session on visibility change:", err);
      }
      if (syncGeneration !== visibilitySyncGeneration) return;

      const everFetchedSuccessfully =
        historyFetchSucceeded || Boolean(syncOptions?.hadSuccessfulFetch);
      if (attempt < maxAttempts) {
        const lastMsg = [...options.messages.value]
          .reverse()
          .find((message) => message.role !== "system");
        // 固化报表占位气泡不进入后台对话收敛判据，避免报表执行期间切回前台白跑 15 次 /chat/history。
        const recoveryLastMsg =
          options.isSavedReportRunning?.() || lastMsg?.isSavedReportResult ? undefined : lastMsg;
        const needsSync = shouldKeepRecoverySync({
          isProcessing: options.isProcessing.value && !options.isSavedReportRunning?.(),
          lastMessage: recoveryLastMsg,
          hasUnsettledDraft: options.getActiveStreamDraft() !== null,
        });
        if (needsSync) {
          if (document.visibilityState === "visible") {
            scheduleHistoryRetry(
              attempt + 1,
              syncOptions
                ? { ...syncOptions, hadSuccessfulFetch: everFetchedSuccessfully }
                : undefined,
            );
          } else if (activeReviveSync?.generation === syncGeneration) {
            activeReviveSync = null;
          }
          // 仍处于有界核验重试窗口内（或切到后台暂停核验）：不得提前把卡片复活。
          return;
        }
      } else if (maxAttempts > 1) {
        if (!options.isSavedReportRunning?.()) {
          if (options.isProcessing.value && !options.getStreamInFlight() && !hasPendingConfirmation()) {
            options.invalidateSavedReportRuns?.();
            options.isProcessing.value = false;
          }
          if (
            options.remoteRunActive.value
            && !options.getStreamInFlight()
            && !hasPendingConfirmation()
          ) {
            options.markOutputCompleted();
          }
        }
      }
      if (
        syncOptions?.allowReviveAtEpoch !== undefined
        && activeReviveSync?.generation === syncGeneration
      ) {
        activeReviveSync = null;
      }
      // 正常收敛分支通常已清掉 activeStreamDraft（finishRecoveredTurn）。只有与当前
      // armPendingRevive 同代次的核验全部走完、且本代至少成功查过一次服务端历史仍未给出
      // 本轮终态时，才把仍留在草稿上的卡片判为中断；全程失败或无关轮询绝不误复活。
      if (
        (historyFetchSucceeded || everFetchedSuccessfully)
        && syncOptions?.allowReviveAtEpoch !== undefined
        && syncOptions.allowReviveAtEpoch === pendingReviveVerifyEpoch
      ) {
        maybeRevivePendingInterruptedCard();
      }
    };

    requestPendingReviveSync = (verifyEpoch: number) => {
      clearVisibilitySyncTimer(true);
      void syncLatestSessionHistory(1, 5, { allowReviveAtEpoch: verifyEpoch });
    };
    // 挂载竞态兜底：若 restoreEmbedStreamSnapshot 在 mountRunRecoveryLoop 之前已 arm，
    // 立刻补发本次核验同步，无需依赖不可取消的延迟定时器。
    if (
      pendingReviveTarget
      && pendingReviveArmed
      && !options.remoteRunActive.value
      && !options.statusUnknown.value
    ) {
      requestPendingReviveSync(pendingReviveVerifyEpoch);
    }

    // --- 运行恢复器（run-status 驱动的会话续订）---
    let runRecoveryTimer: any = null;
    const clearRunRecoveryTimer = () => {
      if (runRecoveryTimer) {
        clearTimeout(runRecoveryTimer);
        runRecoveryTimer = null;
      }
    };
    const hasPendingConfirmation = () => {
      const lastMsg = [...options.messages.value]
        .reverse()
        .find((message) => message.role !== "system");
      return Boolean(
        lastMsg?.pendingPermission?.status === "pending"
          || lastMsg?.pendingExternalExecution?.status === "pending",
      );
    };
    const scheduleRunRecoverySync = () => {
      if (options.isEmbedUnmounted()) return;
      clearRunRecoveryTimer();
      if (!options.remoteRunActive.value && !recoveryPending.value) return;
      if (document.visibilityState !== "visible" || !options.getHasPermission() || isAuthExpired()) {
        return;
      }
      if (options.getStreamInFlight()) {
        runRecoveryTimer = setTimeout(scheduleRunRecoverySync, RUN_RECOVERY_SYNC_INTERVAL_MS);
        return;
      }
      if (options.statusUnknown.value) {
        void options.refreshCurrentRunStatus();
      }
      if (!options.getActiveStreamDraft()) {
        void ensureRecoveryDraft();
      }
      if (options.getActiveStreamDraft()) scheduleStreamReplay();
      if (!options.remoteRunActive.value) {
        recoveryUnknownCycles += 1;
        if (recoveryUnknownCycles > RECOVERY_UNKNOWN_MAX_CYCLES) {
          recoveryGraceExpired.value = true;
          clearStreamReplayTimer();
          refreshRecoveryCard();
          maybeRevivePendingInterruptedCard();
          return;
        }
      } else {
        recoveryUnknownCycles = 0;
      }
      runRecoveryTimer = setTimeout(async () => {
        runRecoveryTimer = null;
        await syncLatestSessionHistory(1, 1);
        if (options.remoteRunActive.value || recoveryPending.value) scheduleRunRecoverySync();
      }, RUN_RECOVERY_SYNC_INTERVAL_MS);
    };

    stopRemoteRunWatch = watch(options.remoteRunActive, (active) => {
      if (active) {
        recoveryUnknownCycles = 0;
        recoveryGraceExpired.value = false;
        scheduleRunRecoverySync();
        return;
      }
      if (!recoveryPending.value) clearRunRecoveryTimer();
      clearStreamReplayTimer();
      clearRunStatusNudge();
      options.setStreamReplayPrimed(false);
      if (!options.isSavedReportRunning?.()) {
        if (!options.getStreamInFlight() && options.isProcessing.value && !hasPendingConfirmation()) {
          options.invalidateSavedReportRuns?.();
          options.isProcessing.value = false;
        }
      }
      if (options.consumeSuppressRunTerminalSyncForConversationSwitch()) {
        return;
      }
      clearVisibilitySyncTimer(true);
      void syncLatestSessionHistory(1, 5);
      if (options.getShowHistorySidebar()) {
        void options.fetchHistory();
      }
    });
    stopRecoveryPendingWatch = watch(recoveryPending, (pending) => {
      if (pending) {
        scheduleRunRecoverySync();
      } else if (!options.remoteRunActive.value) {
        clearRunRecoveryTimer();
      }
    });
    afterStreamSnapshotRestored = () => {
      if (options.isEmbedUnmounted() || !options.conversationId.value) return;
      void options.refreshCurrentRunStatus();
      // 仅当本代 pendingRevive 的核验仍在当前 generation 活跃运行时跳过重复启动；
      // 若期间曾被 clearVisibilitySyncTimer(true) 作废，此处会照常补发核验。
      const reviveSyncAlreadyRunning =
        Boolean(pendingReviveTarget && pendingReviveArmed)
        && activeReviveSync?.epoch === pendingReviveVerifyEpoch
        && activeReviveSync.generation === visibilitySyncGeneration;
      if (!reviveSyncAlreadyRunning) {
        clearVisibilitySyncTimer(true);
        void syncLatestSessionHistory(1, 3);
      }
      if (recoveryPending.value) scheduleRunRecoverySync();
    };
    // 挂载竞态兜底：若 run-status 在本组件挂载前就已解析为 active，watch 不会再触发。
    if (options.remoteRunActive.value) scheduleRunRecoverySync();
    if (recoveryPending.value) scheduleRunRecoverySync();

    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        clearVisibilitySyncTimer(true);
        if (!options.isActiveRunsAuthReady() || !options.getHasPermission() || isAuthExpired()) {
          return;
        }
        void options.refreshCurrentRunStatus();
        void syncLatestSessionHistory(1, 15);
        scheduleRunRecoverySync();
        options.startActiveRunsWatch();
        options.refreshChatModelAndAgentHealth(false);
      } else {
        options.stopRemoteRunPolling();
        options.stopActiveRunsWatch();
        clearVisibilitySyncTimer(true);
        clearRunRecoveryTimer();
        clearStreamReplayTimer();
        maybePersistStreamSnapshot(true);
      }
    };

    document.addEventListener("visibilitychange", onVisibilityChange);

    const onPageHide = () => {
      maybePersistStreamSnapshot(true);
    };
    const onPageShow = (event: PageTransitionEvent) => {
      if (!event?.persisted) return;
      clearVisibilitySyncTimer(true);
      void options.refreshCurrentRunStatus();
      void syncLatestSessionHistory(1, 5);
      if (recoveryPending.value) scheduleRunRecoverySync();
    };
    window.addEventListener("pagehide", onPageHide);
    window.addEventListener("pageshow", onPageShow);

    options.setResumeAuthDependentPollers(() => {
      if (
        options.isEmbedUnmounted()
        || document.visibilityState !== "visible"
        || !options.getHasPermission()
        || isAuthExpired()
      ) {
        return;
      }
      clearVisibilitySyncTimer(true);
      void options.refreshCurrentRunStatus();
      void syncLatestSessionHistory(1, 15);
      scheduleRunRecoverySync();
    });

    return {
      onVisibilityChange,
      onPageHide,
      onPageShow,
      clearVisibilitySyncTimer,
      clearRunRecoveryTimer,
      clearStreamReplayTimer,
    };
  };

  const disposeRunRecovery = () => {
    stopRemoteRunWatch?.();
    stopRemoteRunWatch = null;
    stopRecoveryPendingWatch?.();
    stopRecoveryPendingWatch = null;
    afterStreamSnapshotRestored = null;
    requestPendingReviveSync = null;
    options.getStopPendingReviveWatch()?.();
    options.setStopPendingReviveWatch(null);
    clearPendingReviveTarget();
    recoveryPending.value = false;
  };

  return {
    clearStreamReplayTimer,
    persistStreamSnapshot,
    readStreamSnapshot,
    currentStreamAgentMessage,
    currentStreamUserMessage,
    maybePersistStreamSnapshot,
    stopReplayForLiveStream,
    hasRestorableDraft,
    reviveInterruptedResumeCards,
    restoreEmbedStreamSnapshot,
    pollConversationStreamEvents,
    scheduleStreamReplay,
    recoveryCardDismissedForTurn,
    recoveryCardStoppedByUser,
    recoveryCardTerminalApplied,
    recoveryCardEngagedForTurn,
    recoveryCardState,
    recoveryPending,
    recoveryGraceExpired,
    recoveryLocking,
    clearRecoveryCardDoneTimer,
    recoveryStageLabel,
    refreshRecoveryCard,
    dismissRecoveryCard,
    resetRecoveryCard,
    settleRecoveredTimeline,
    finishRecoveredTurn,
    ensureRecoveryDraft,
    nudgeRunStatusConvergence,
    clearRunStatusNudge,
    mountRunRecoveryLoop,
    disposeRunRecovery,
  };
}
