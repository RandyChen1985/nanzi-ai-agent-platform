import { nextTick, ref, type Ref } from "vue";
import { getAuthEpoch } from "@/utils/authSessionEvents";
import { applyAgentHandoffEvent } from "@/utils/agentHandoff";
import {
  appendAssistantBodyDelta,
  applyStreamTraceId,
  dispatchAgentscopeStreamEvent,
  finalizeAllPendingStreamLogs,
  mergeStreamCitations,
  resolveStreamLogDurationMs,
  syncProcessTimelineLog,
} from "@/utils/agentscopeSseHandlers";
import { createSseLineParser } from "@/utils/chartRenderer";
import { applyChatBIInsightEvent } from "@/utils/chatbiInsight";
import { applyChatBIMetadataGuideEvent } from "@/utils/chatbiMetadataGuide";
import { createClientRequestId } from "@/utils/clientRequestId";
import { timelineHasPending } from "@/utils/processTimeline";
import { sanitizeStreamContent } from "@/utils/streamContentSanitize";
import { applyStreamErrorMessage } from "@/utils/streamErrorPresentation";
import { normalizeSubagentTraceMeta } from "@/utils/subagentTrace";
import type { StreamAbortReason } from "@/utils/streamLiveness";
import { bumpSkillFlowBadgeVersion } from "@/utils/embed/messageHelpers";
import {
  broadcastFetchAuthExpired,
  parseFetchErrorMessage,
  type ActiveStreamDraftRef,
} from "@/composables/embed/useEmbedInteractiveActions";
import type { ToastType } from "@/composables/useToast";
import type {
  ChatFile,
  ChatSendOverrides,
  ChatSendSnapshot,
  LogEntry,
  Message,
} from "@/types/embedChat";

/**
 * 判断 SSE 日志是否属于「沙箱工作区准备」进度。
 * prep 占位/最终行共用固定 id `workspace:sandbox`；Bash 触发以
 * `workspace:sandbox:<tool_call_id>` 独立 id 挂到对应 Bash 卡片下方。
 * 两类都要进同一套「拉起中/就绪/失败」toast 与状态刷新。
 */
export function isSandboxPrewarmLogId(logId: string): boolean {
  return logId === "workspace:sandbox" || logId.startsWith("workspace:sandbox:");
}

/**
 * 沙箱体检的预设任务。
 *
 * 写成自然语言任务而不是命令清单：让模型自己决定先看什么、怎么补采，
 * 报告才能反映真实状态；限定「保存成文件 + 告诉我路径」，方便用户直接打开。
 */
export const SANDBOX_HEALTH_REPORT_PROMPT = [
  "请对当前沙箱环境做一次「系统体检」并产出一份可交互的 HTML 报告，保存成文件后告诉我路径。",
  "",
  "采集范围（只采集，不做修复）：",
  "1. 资源配额：cgroup 的 cpu.max / memory.max / memory.current / pids.max，以及容器内 nproc、free 的对比——必须区分「宿主机看到的值」和「实际配额」；",
  "2. 实时负载：uptime、CPU 占用前几名进程、内存 Top、僵尸进程；",
  "3. 磁盘：df -h 全量、/workspace 配额与占用、可写层剩余空间；",
  "4. 工作区：/workspace 结构概览、已安装技能、.pylibs 是否存在；",
  "5. 平台依赖：python / node / uv 版本，以及 agentscope、mcp、httpx2、fastapi 等关键包能否 import（失败要写清报错）；",
  "6. 网络：DNS 解析、外网连通性、代理变量、内网 MCP 网关可达性；",
  "7. 运行时：MCP 网关进程是否存活、监听端口、容器时间与宿主机偏差；",
  "8. 硬件与内核：uname -a、发行版、CPU 架构。",
  "",
  "报告开头给一个「健康度总览」（正常 / 需关注 / 异常），每一项标注实测值和判定依据；采集失败的项目要明确写「无法获取」及原因，不要用推测值填充。",
].join("\n");

export interface UseEmbedSendMessageOptions {
  config: {
    token: string;
    agentId: string;
    overrideAgentId: string;
    routingMode: string;
    expertAgentId: string;
    enableMultiAgent: boolean;
    enableSqlPlan: boolean;
    enableGrounding: boolean;
    groundingBlockMode: string;
    approvalMode: string;
    expandThoughts: boolean;
  };
  messages: Ref<Message[]>;
  conversationId: Ref<string>;
  userInput: Ref<string>;
  isProcessing: Ref<boolean>;
  remoteRunBusy: Ref<boolean>;
  recoveryLocking: Ref<boolean>;
  pendingPermissionLocking: Ref<boolean>;
  sendLocked: Ref<boolean | undefined>;
  subagentHandoffPending: Ref<boolean>;
  embedDisposed: Ref<boolean>;
  reusedReusableResultId: Ref<string | null>;
  selectedReusableResultId: Ref<string | null>;
  forceDataQueryAgentOnce: Ref<boolean>;
  activeMetadataDatasetIds: Ref<string[]>;
  imageSizeOverride: Ref<string | null>;
  showCommandMenu: Ref<boolean>;
  autoScrollEnabled: Ref<boolean>;
  showNewMessageHint: Ref<boolean>;
  ignoreLtmThisTurn: Ref<boolean>;
  activeLtmPreference: Ref<any>;
  ltmAlertedInSession: Ref<boolean>;
  resourceScope: Ref<any>;
  injectedContext: Ref<Record<string, any>>;
  effectiveOverrideModel: Ref<string>;
  browserSessionId: Ref<string | null>;
  browserPanelVisible: Ref<boolean>;
  browserRefreshSignal: Ref<number>;
  hallucinationCheckEnabled: Ref<boolean>;
  knowledgeSimilarityThreshold: Ref<number | undefined>;
  knowledgeVectorWeight: Ref<number | undefined>;
  knowledgeMetadataTopK: Ref<number | undefined>;
  manualModelSwitchAllowed: Ref<boolean>;
  thinkingEnableOverride: Ref<boolean | null>;
  reasoningEffortOverride: Ref<any>;
  temperatureOverride: Ref<number | null | undefined>;
  showStalledPrompt: Ref<boolean>;
  streamReplayCursor: Ref<{ lastSeq: number; traceId: string }>;
  recoveryCardTerminalApplied: Ref<boolean>;
  chatInputRef: Ref<any>;
  runSendExclusive: <T>(task: () => Promise<T>) => Promise<T | undefined>;
  hasActivePendingPermission: () => boolean;
  nextHandoffGeneration: () => number;
  getHandoffGeneration: () => number;
  getAbortController?: () => AbortController | null;
  setAbortController: (controller: AbortController | null) => void;
  setStreamInFlight: (value: boolean) => void;
  nextLiveWriterToken: () => number;
  getLiveWriterToken: () => number;
  setStreamReplayPrimed: (value: boolean) => void;
  bumpStreamReplayGeneration: () => void;
  resetRecoverySyncedEventCount: () => void;
  setActiveStreamDraft: (draft: ActiveStreamDraftRef | null) => void;
  markStreamLastFrameAt: (ts: number) => void;
  getBrowserOpenGeneration: () => number;
  clearThoughtTimer: () => void;
  getStreamAbortReason: () => StreamAbortReason | null;
  isEmbedUnmounted: () => boolean;
  showToast: (message: string, type?: ToastType, duration?: number) => number;
  refreshSandboxWorkspaceStatus: () => Promise<void> | void;
  showSandboxWarmHint: (payload: {
    title: string;
    subtitle: string;
    toastMessage: string;
  }) => void;
  dropPendingQuickSend: () => void;
  clearRunStatusNudge: () => void;
  cancelPendingHistorySync: () => void;
  invalidateSavedReportRuns?: () => void;
  resolvePreferredDataQueryAgentId: () => string;
  ensureCanSend: () => Promise<string | null>;
  tryLocalChartOptionPatch: (userText: string) => boolean;
  appendAttachmentContext: (content: string, files: ChatFile[]) => string;
  generateNewConversation: () => void;
  handleSystemCommand: (content: string) => Promise<boolean>;
  resetStallTimer: () => void;
  clearStallTimer: () => void;
  startStalePendingTimer: (msg: Message) => void;
  clearStalePendingTimer: () => void;
  scrollToBottom: (force?: boolean) => void;
  startThoughtTimer: (msg: Message) => void;
  finishThoughtTimer: (msg: Message) => void;
  markRunStarted: () => void;
  markOutputCompleted: () => void;
  startStreamLivenessWatch: (hasPendingCard: () => boolean, ownerToken?: number) => void;
  stopStreamLivenessWatch: (expectedOwnerToken?: number) => void;
  clearStreamReplayTimer: () => void;
  resetRecoveryCard: () => void;
  refreshRecoveryCard: () => void;
  maybePersistStreamSnapshot: (force?: boolean) => void;
  handleBashEnvEvent: (data: any) => void;
  collectKnowledgeDatasetIds: () => string[];
  buildOutboundMessages: () => any[];
  clearLocalModelOverride: () => void;
  clearKnownEmptyConversation: (cid: string) => void;
  /** 该会话是否「本地已知为空」：新会话 / 后端确认尚无轮次。首条消息发出时库中必无历史。 */
  isKnownEmptyConversation: (cid: string) => boolean;
  refreshCurrentRunStatus: () => Promise<any>;
  attachBrowserSession: (
    sessionId: string,
    approvalMode?: string,
    generation?: number,
  ) => Promise<unknown> | unknown;
  settleRecoveredTimeline: () => void;
  postMessageToHost: (payload: any) => void;
  nudgeRunStatusConvergence: () => Promise<void> | void;
  refreshQuota: () => Promise<void> | void;
  loadReusableResultAvailability: () => Promise<void> | void;
  loadArtifactCounts: () => Promise<void> | void;
  refreshEmbedContextUsage: () => Promise<void> | void;
  refreshEmbedContextCompactions: (force?: boolean) => Promise<void> | void;
}

export function useEmbedSendMessage(options: UseEmbedSendMessageOptions) {
  const addEmbedLogFromStream = (msg: Message, data: any) => {
    if (!msg.logs) msg.logs = [];
    const logId = data.id || Date.now() + Math.random();
    const existingIdx = msg.logs.findIndex((l) => l.id === logId);
    const title = data.title || "";
    let category: LogEntry["category"] = data.category || "default";
    if (category === "default") {
      if (title.includes("路由")) category = "router";
      else if (title.includes("SQL") || title.includes("sql") || title.includes("数据")) category = "sql";
      else if (title.includes("知识") || title.includes("检索") || title.includes("引用") || title.includes("来源") || title.includes("分析")) category = "knowledge";
      else if (title.includes("工具") || title.includes("调用")) category = "tool";
      else if (title.includes("意图") || title.includes("轮次分类")) category = "intent";
      else if (title.includes("模型")) category = "model";
      else if (title.includes("权限") || title.includes("permission") || title.includes("确认")) category = "permission";
    }
    if (data.turn_type && category === "intent") {
      msg.turnType = data.turn_type;
      if (msg.isThinking && !timelineHasPending(msg.processTimeline)) {
        msg.isThoughtExpanded = options.config.expandThoughts;
      }
    }
    if (existingIdx > -1) {
      const currentLog = msg.logs[existingIdx];
      if (!currentLog) return;
      const nextStatus = (data.status as LogEntry["status"]) || currentLog.status || "success";
      // router_log 是路由结果摘要，携带的 execution_time_ms 是外层目标配置解析总耗时；
      // 路由阶段已经记录过 route:target_selection 时，不能用这个总耗时覆盖子阶段耗时。
      const preserveRouteSelectionDuration =
        logId === "route:target_selection"
        && category === "router"
        && currentLog.execution_time_ms !== undefined
        && currentLog.execution_time_ms !== null;
      const preserveRouteSelectionTitle =
        logId === "route:target_selection"
        && category === "router"
        && Boolean(currentLog.title);
      const execution_time_ms =
        (preserveRouteSelectionDuration ? currentLog.execution_time_ms : data.execution_time_ms) ??
        (nextStatus !== "pending"
          ? resolveStreamLogDurationMs(currentLog, data.execution_time_ms)
          : currentLog.execution_time_ms);
      msg.logs[existingIdx] = {
        ...currentLog,
        parent_id: data.parent_id ?? currentLog.parent_id,
        title: preserveRouteSelectionTitle ? currentLog.title : (data.title || currentLog.title),
        details: data.details ?? currentLog.details,
        status: nextStatus,
        error_reason: data.error_reason ?? currentLog.error_reason,
        category: category !== "default" ? category : currentLog.category,
        execution_time_ms: execution_time_ms ?? currentLog.execution_time_ms,
        elapsed_time_ms: data.elapsed_time_ms ?? currentLog.elapsed_time_ms,
        started_at: currentLog.started_at ?? (data.status === "pending" ? Date.now() : data.started_at),
        subagent: data.subagent !== undefined
          ? normalizeSubagentTraceMeta(data.subagent)
          : currentLog.subagent,
        tool_name: data.tool_name ?? currentLog.tool_name,
        tool_args: data.tool_args ?? currentLog.tool_args,
        tool_summary: data.tool_summary ?? currentLog.tool_summary,
        model: data.model ?? currentLog.model,
        temperature: data.temperature ?? currentLog.temperature,
        tool_result_state: data.tool_result_state ?? currentLog.tool_result_state,
        // 降级路径（buildLegacyProcessTimeline 读 msg.logs）也要拿到这条调用的真实超时，
        // 少了它只剩版本级快照，工具级收紧在界面上就看不出来。
        timeout_seconds:
          (data.timeout_seconds as number | undefined) ?? currentLog.timeout_seconds,
        file_metadata: data.file_metadata ?? currentLog.file_metadata,
        resolution_status: data.resolution_status ?? currentLog.resolution_status,
        rowFilterApplied: data.row_filter_applied === true || currentLog.rowFilterApplied,
        // 展示层截断标记：降级路径（buildLegacyProcessTimeline 读 msg.logs）也要有，
        // 否则刷新前有、刷新后没有，同一张卡片两副面孔。
        details_truncated: data.details_truncated === true || currentLog.details_truncated,
        details_full_chars:
          (data.details_full_chars as number | undefined) ?? currentLog.details_full_chars,
      };
      syncProcessTimelineLog(msg, {
        ...data,
        id: logId,
        category: category !== "default" ? category : currentLog.category,
        execution_time_ms: execution_time_ms ?? currentLog.execution_time_ms,
        started_at: currentLog.started_at ?? data.started_at,
      });
      bumpSkillFlowBadgeVersion(msg);
      if (isSandboxPrewarmLogId(logId) && currentLog.status !== "pending" && nextStatus === "pending") {
        options.showToast("正在拉起沙箱运行环境…", "info");
        void options.refreshSandboxWorkspaceStatus();
      } else if (isSandboxPrewarmLogId(logId) && currentLog.status === "pending" && nextStatus === "success") {
        // 桌面端改成指向输入框浮标的气泡；移动端由 showSandboxWarmHint 内部回退 toast
        options.showSandboxWarmHint({
          title: "沙箱已就绪",
          subtitle: "正在执行命令，点这里查看运行状态",
          toastMessage: "沙箱环境已就绪，正在执行命令…",
        });
        void options.refreshSandboxWorkspaceStatus();
      } else if (isSandboxPrewarmLogId(logId) && currentLog.status === "pending" && nextStatus === "error") {
        options.showToast(data.error_reason || "沙箱环境启动失败", "error");
        void options.refreshSandboxWorkspaceStatus();
      }
      return;
    }
    msg.logs.push({
      id: logId,
      parent_id: data.parent_id,
      title: data.title || "Log Info",
      details: data.details || "",
      status: (data.status as any) || "success",
      error_reason: data.error_reason,
      isExpanded: false,
      category,
      execution_time_ms: data.execution_time_ms ?? null,
      elapsed_time_ms: data.elapsed_time_ms ?? null,
      started_at: data.status === "pending" ? Date.now() : (data.started_at ?? null),
      subagent: normalizeSubagentTraceMeta(data.subagent),
      tool_name: data.tool_name,
      tool_args: data.tool_args,
      tool_summary: data.tool_summary,
      model: data.model,
      temperature: data.temperature,
      tool_result_state: data.tool_result_state,
      // 首次推入就是「调用工具」的 pending 态，分母只有这里有；漏写就退回版本级快照
      timeout_seconds:
        (data.timeout_seconds as number | undefined) ?? null,
      file_metadata: data.file_metadata,
      resolution_status: data.resolution_status,
      rowFilterApplied: data.row_filter_applied === true,
      details_truncated: data.details_truncated === true,
      details_full_chars: data.details_full_chars as number | undefined,
    });
    syncProcessTimelineLog(msg, { ...data, id: logId, category }, category);
    bumpSkillFlowBadgeVersion(msg);
    if (isSandboxPrewarmLogId(logId) && data.status === "pending") {
      options.showToast("正在拉起沙箱运行环境…", "info");
      void options.refreshSandboxWorkspaceStatus();
    }
  };

  const applyReusableResultStatusEvent = (msg: Message, data: any): boolean => {
    if (data?.type !== "reusable_result_status") return false;
    // 复用本轮结束时可能还会保存一个新的结果；不能让 saved 覆盖 reused，
    // 否则顶部“引用提示”会在回答完成后消失。
    if (data.status === "saved" && msg.reusableResultStatus?.status === "reused") return true;
    msg.reusableResultStatus = {
      status: String(data.status || "fallback"),
      resultId: data.result_id ? String(data.result_id) : null,
      originName: data.origin_name ? String(data.origin_name) : null,
    };
    if (data.status === "reused") {
      options.reusedReusableResultId.value = data.result_id ? String(data.result_id) : null;
    }
    return true;
  };

  const captureSendSnapshot = (overrides: ChatSendOverrides = {}): ChatSendSnapshot => ({
    content: String(overrides.content ?? options.userInput.value).trim(),
    files: overrides.files
      ? overrides.files.map((file) => ({ ...file }))
      : (
          options.chatInputRef.value?.uploadedFiles
            ? (Array.from(options.chatInputRef.value.uploadedFiles) as ChatFile[])
            : []
        ).map((file) => ({ ...file })),
    clientRequestId: overrides.clientRequestId || createClientRequestId(),
    groundingAction: overrides.groundingAction ? { ...overrides.groundingAction } : undefined,
    reusableResultId:
      overrides.reusableResultId !== undefined
        ? overrides.reusableResultId || undefined
        : options.selectedReusableResultId.value || undefined,
    quickContext: overrides.quickContext ? { ...overrides.quickContext } : undefined,
  });

  const sendMessageInternal = async (snapshot: ChatSendSnapshot) => {
    const { content, files } = snapshot;
    if (
      (!content && files.length === 0)
      || options.isProcessing.value
      || options.remoteRunBusy.value
      || options.recoveryLocking.value
      || options.pendingPermissionLocking.value
    ) {
      return;
    }

    // 发送前的配额校验、系统指令处理都是 await：期间可能切了会话/换了身份/卸载。
    // 一旦发起时的会话已不是当前会话，任何后续 push 或 POST 都必须放弃，否则正文会写进
    // 另一个会话（POST 时读的是实时 conversationId）。生成新会话后会更新此快照。
    let turnConversationId = options.conversationId.value;
    const isTurnSuperseded = () =>
      options.isEmbedUnmounted() || options.conversationId.value !== turnConversationId;

    // 一旦有真正的发送落地，排队的快捷提问即视为已被用户后续操作取代，避免重复发送。
    // 若这次落地并非那次排队补发本身（补发会先自行取走队列），则连同它 arm 的
    // 「强制走查数」意图一起撤销，避免劫持用户的手动提问。
    options.dropPendingQuickSend();
    options.clearRunStatusNudge();
    options.cancelPendingHistorySync();

    // 尽早消费「强制查数智能体」标记，避免中途 return 后泄漏到下一轮普通提问
    const forcedDataAgentIdForTurn = options.forceDataQueryAgentOnce.value
      ? options.resolvePreferredDataQueryAgentId()
      : "";
    options.forceDataQueryAgentOnce.value = false;
    const turnMetadataDatasetIds = [...options.activeMetadataDatasetIds.value];
    // 尽早快照本轮出图尺寸：后面清空 userInput + await nextTick 会触发 ChatInput 重置参数，
    // 若拖到组装请求体时再读 imageSizeOverride.value，已经被清回 null/默认值。
    const turnImageSize = options.imageSizeOverride.value || undefined;

    const quotaBlock = await options.ensureCanSend();
    if (isTurnSuperseded()) return;
    if (quotaBlock) {
      options.showToast(quotaBlock, "error");
      return;
    }

    if (files.length === 0 && options.tryLocalChartOptionPatch(content)) {
      options.userInput.value = "";
      options.chatInputRef.value?.discardClearUndo?.();
      options.showCommandMenu.value = false;
      nextTick(() => options.scrollToBottom(true));
      return;
    }

    const messageContent =
      files.length > 0 ? options.appendAttachmentContext(content, files) : content;

    // 全局兜底：确保一定存在会话 ID
    if (!options.conversationId.value) {
      options.generateNewConversation();
    }
    turnConversationId = options.conversationId.value;
    if (!turnConversationId) return;

    const systemCommandHandled = await options.handleSystemCommand(content);
    if (isTurnSuperseded()) return;
    if (systemCommandHandled) {
      options.userInput.value = "";
      options.chatInputRef.value?.discardClearUndo?.();
      options.showCommandMenu.value = false;
      return;
    }
    options.userInput.value = "";
    // 已经发送出去的内容不该还能「撤销回输入框」，否则很容易二次发送
    options.chatInputRef.value?.discardClearUndo?.();
    options.showCommandMenu.value = false;

    // 1. User Message（content 含 --- 分隔的隐式系统指令，气泡内分区展示）
    // 新会话的首条消息：此刻 DB 里还没有这条会话（历史在 FinalizeStep 才落库）。
    // 先把 id 与首条提问报给宿主，用户模式侧栏据此补一条占位——不能依赖挂件自己的
    // 历史侧栏是否打开（用户模式下它默认关闭，挂件内的历史列表根本不会加载）。
    const pendingConversationId = options.isKnownEmptyConversation(turnConversationId)
      ? turnConversationId
      : "";
    options.messages.value.push({
      id: Date.now(),
      role: "user",
      content: messageContent,
      files: files.length > 0 ? files : undefined,
      timestamp: new Date().toISOString(),
    });
    if (pendingConversationId) {
      options.postMessageToHost({
        type: "CONVERSATION_PENDING",
        conversation_id: pendingConversationId,
        title: messageContent,
      });
    }
    if (options.chatInputRef.value) {
      options.chatInputRef.value.uploadedFiles = [];
    }
    options.invalidateSavedReportRuns?.();
    options.isProcessing.value = true;
    options.resetStallTimer();
    // 2. Agent Placeholder
    const agentMsg = ref<Message>({
      id: Date.now() + 1,
      role: "agent",
      content: "",
      isThinking: true,
      thinkingText: "正在连接服务…",
      logs: [],
      thoughtStartTime: Date.now(),
      thoughtDuration: "0.0",
      isThoughtExpanded: options.config.expandThoughts,
      isCitationsExpanded: false,
      timestamp: new Date().toISOString(),
    });
    options.messages.value.push(agentMsg.value);
    options.startStalePendingTimer(agentMsg.value);
    // 新一轮发送：恢复自动跟随（避免上一轮「向上滚动」导致本轮仍不跟底）
    options.autoScrollEnabled.value = true;
    options.showNewMessageHint.value = false;
    await nextTick();
    if (isTurnSuperseded()) return;
    options.scrollToBottom(true);
    requestAnimationFrame(() => options.scrollToBottom(true));
    const ltmIgnoredVal = options.ignoreLtmThisTurn.value;
    options.ignoreLtmThisTurn.value = false;
    options.activeLtmPreference.value = null;

    // Start thought timer
    options.startThoughtTimer(agentMsg.value);
    // 3. API Call
    // SSE 可能因切后台/网络变化提前结束；在状态接口确认释放前继续阻止新一轮发送。
    // 用 markRunStarted 而非裸置位：必须同时复位上一轮的「输出已完成」，
    // 否则上一轮的完成态会继续压制本轮恢复（切走再切回时恢复器不启动）。
    options.markRunStarted();
    const controller = new AbortController();
    options.setAbortController(controller);
    options.setStreamInFlight(true);
    // 新一轮是新的写入方：令牌自增后，仍在收尾的旧恢复流就不能再复位本轮的锁态；
    // 同时保存本轮令牌，既用于绑定本轮看门狗归属（防止旧主流 finally 误杀新流看门狗），
    // 也用于确认流接管后门控本轮 finally 的锁态复位。
    const streamToken = options.nextLiveWriterToken();
    options.startStreamLivenessWatch(
      () =>
        agentMsg.value.pendingPermission?.status === "pending"
        || agentMsg.value.pendingExternalExecution?.status === "pending",
      streamToken,
    );
    // 新一轮开始：续显游标整体归零。后端在 producer 启动时会清空上一轮日志并让 _seq
    // 从 1 重新计数，所以这里必须同步归零——保留 lastSeq 会让本轮事件全部落在
    // after_seq 之内而被丢弃；保留 traceId 则会把上一轮的残留事件放行进来。
    options.streamReplayCursor.value = { lastSeq: 0, traceId: "" };
    options.setStreamReplayPrimed(false);
    // 上一轮可能还排着续显定时器 / 在途轮询：必须在这里断掉并作废代次，否则它会按旧游标
    // 把上一轮的事件写进本轮草稿（本轮 traceId 已清空，trace 过滤也拦不住）。
    options.clearStreamReplayTimer();
    options.bumpStreamReplayGeneration();
    options.resetRecoverySyncedEventCount();
    // 本次流的会话归属：收尾副作用（落定时间线、置完成态、写全局锁态）只对「仍是当前
    // 会话」生效。切走之后在别的会话里收尾，会把那个会话正在 pending 的步骤落定、并用
    // 本轮的权限态去写全局 isProcessing——界面与服务端真相相反。
    const streamConversationId = options.conversationId.value;
    // 登记在途草稿：供节流写入与卸载前强制落盘使用（重建后据此还原已输出的思考）。
    options.setActiveStreamDraft({
      conversationId: options.conversationId.value,
      msg: agentMsg.value,
      lastAppliedSeq: 0,
    });
    // 新一轮提问：复位上一轮的关闭标记与完成态，恢复提示重新可用。
    options.resetRecoveryCard();
    // 立刻落盘一次（即使此时还没有任何可见输出）：快照会记下本轮提问，覆盖
    // 「发出后到首片正文/时间线到达之前刷新」这段最容易丢提问的窗口。
    options.maybePersistStreamSnapshot(true);
    // 首片思考立即显示，后续高频思考增量按 ~80ms 合并刷入时间线，降低 DOM 与 Markdown 重渲染压力。
    const REASONING_FLUSH_INTERVAL_MS = 80;
    let pendingReasoningBuffer = "";
    let reasoningFlushTimer: ReturnType<typeof setTimeout> | null = null;

    const flushReasoningBuffer = () => {
      if (reasoningFlushTimer !== null) {
        clearTimeout(reasoningFlushTimer);
        reasoningFlushTimer = null;
      }
      if (pendingReasoningBuffer) {
        const batchedReasoning = pendingReasoningBuffer;
        pendingReasoningBuffer = "";
        dispatchAgentscopeStreamEvent(
          agentMsg.value,
          { type: "reasoning_content", content: batchedReasoning },
          addEmbedLogFromStream,
          options.messages.value,
          options.handleBashEnvEvent,
        );
        options.scrollToBottom();
        options.maybePersistStreamSnapshot();
      }
    };

    const queueReasoningDelta = (piece: string) => {
      if (!piece) return;
      if (!agentMsg.value.reasoningContent && !pendingReasoningBuffer) {
        dispatchAgentscopeStreamEvent(
          agentMsg.value,
          { type: "reasoning_content", content: piece },
          addEmbedLogFromStream,
          options.messages.value,
          options.handleBashEnvEvent,
        );
        options.scrollToBottom();
        options.maybePersistStreamSnapshot();
        return;
      }
      pendingReasoningBuffer += piece;
      if (reasoningFlushTimer === null) {
        reasoningFlushTimer = setTimeout(flushReasoningBuffer, REASONING_FLUSH_INTERVAL_MS);
      }
    };

    const handleBufferedReasoningEvent = (data: Record<string, any>): boolean => {
      if (data.type !== "reasoning_content") return false;
      const piece = String(data.content || "");
      if (piece) {
        queueReasoningDelta(piece);
      }
      return true;
    };

    // 首片正文立即显示，后续正文按帧合并更新。
    let pendingContentBuffer = "";
    let contentRafId: number | null = null;

    const flushContentBuffer = () => {
      let flushed = false;
      if (pendingContentBuffer) {
        appendAssistantBodyDelta(agentMsg.value, pendingContentBuffer);
        pendingContentBuffer = "";
        options.scrollToBottom();
        flushed = true;
      }
      if (contentRafId !== null) {
        cancelAnimationFrame(contentRafId);
        contentRafId = null;
      }
      // 仅在真正刷出正文或非思考类事件显式落盘时触发快照，避免高频空缓冲误触发序列化。
      if (flushed) options.maybePersistStreamSnapshot();
    };

    const queueContentDelta = (piece: string) => {
      if (!piece) return;
      // 首片正文立即显示。
      if (!agentMsg.value.content && !pendingContentBuffer) {
        appendAssistantBodyDelta(agentMsg.value, piece);
        options.scrollToBottom();
        options.maybePersistStreamSnapshot();
        return;
      }
      pendingContentBuffer += piece;
      if (contentRafId === null) {
        contentRafId = requestAnimationFrame(flushContentBuffer);
      }
    };

    // 正文在公共 dispatcher 之前消费，避免 answer_delta 绕过缓冲。
    // 撤回使缓冲失效；其他事件先刷出正文，保持 SSE 顺序。
    const handleBufferedBodyEvent = (data: Record<string, any>): boolean => {
      if (data.type === "retraction") {
        flushReasoningBuffer();
        pendingContentBuffer = "";
        if (contentRafId !== null) {
          cancelAnimationFrame(contentRafId);
          contentRafId = null;
        }
        return false;
      }
      if (data.type === "answer" || data.type === "answer_delta") {
        flushReasoningBuffer();
        const piece =
          data.type === "answer_delta"
            ? String(data.content || "")
            : sanitizeStreamContent(String(data.content || ""));
        if (piece) {
          queueContentDelta(piece);
          agentMsg.value.isThinking = false;
        }
        return true;
      }
      if (data.type) {
        if (data.type !== "reasoning_content") flushReasoningBuffer();
        // 思考阶段也要落快照：正文还没开始就刷新页面时，已经流出的思考内容不该整段丢失。
        // maybePersistStreamSnapshot 自带写入间隔节流，高频 reasoning 帧的代价只是一次时间比较。
        options.maybePersistStreamSnapshot();
      }
      if (data.type) flushContentBuffer();
      return false;
    };

    try {
      const mountedKnowledgeDatasetIds = options.resourceScope.value.knowledge_bases
        .map((item: any) => String(item.id || "").trim())
        .filter(Boolean);
      const knowledgeDatasetIds =
        mountedKnowledgeDatasetIds.length > 0
          ? mountedKnowledgeDatasetIds
          : options.collectKnowledgeDatasetIds();
      const body: Record<string, unknown> = {
        messages: options.buildOutboundMessages(),
        stream: true,
        agent_id:
          forcedDataAgentIdForTurn
          || (options.config.routingMode === "expert" && options.config.expertAgentId
            ? options.config.expertAgentId
            : options.config.overrideAgentId || options.config.agentId),
        enable_multi_agent: options.config.enableMultiAgent,
        conversation_id: options.conversationId.value,
        execution_options: {
          injected_context: options.injectedContext.value,
          // 智能体版本禁止手动切换模型时不接受模型覆盖，避免绕过版本配置
          model: options.effectiveOverrideModel.value || undefined,
          enable_sql_plan: options.config.enableSqlPlan,
          grounding_enabled: options.config.enableGrounding,
          grounding_block_mode: options.config.groundingBlockMode,
          browser_session_id: options.browserSessionId.value || undefined,
          ignore_ltm: ltmIgnoredVal,
          hallucination_check: options.hallucinationCheckEnabled.value || undefined,
          knowledge_ragflow_similarity_threshold: options.knowledgeSimilarityThreshold.value,
          knowledge_ragflow_vector_weight: options.knowledgeVectorWeight.value,
          knowledge_ragflow_metadata_top_k: options.knowledgeMetadataTopK.value,
          resource_scope: options.resourceScope.value,
          // 出图尺寸：只有用户在这次「图像参数」里点了具体分辨率才下发。
          image_size: turnImageSize,
        },
        permission_options: {
          approval_mode: options.config.approvalMode || "ask",
        },
      };
      // 模型切换入口被版本配置禁用时，思考 / 推理强度 / 温度覆盖同样不下发：
      // 它们都来自模型切换面板，禁用后残留的覆盖值会与版本配置的模型不匹配。
      if (options.manualModelSwitchAllowed.value && options.thinkingEnableOverride.value !== null) {
        (body.execution_options as Record<string, unknown>).thinking_enable =
          options.thinkingEnableOverride.value;
      }
      if (
        options.manualModelSwitchAllowed.value
        && options.reasoningEffortOverride.value !== null
      ) {
        (body.execution_options as Record<string, unknown>).reasoning_effort =
          options.reasoningEffortOverride.value;
      }
      if (
        options.manualModelSwitchAllowed.value
        && options.temperatureOverride.value !== null
        && options.temperatureOverride.value !== undefined
      ) {
        (body.execution_options as Record<string, unknown>).temperature =
          options.temperatureOverride.value;
      }
      if (knowledgeDatasetIds.length > 0) {
        body.knowledge_dataset_ids = knowledgeDatasetIds;
      }
      if (turnMetadataDatasetIds.length > 0) {
        body.metadata_dataset_ids = turnMetadataDatasetIds;
      }
      if (snapshot.groundingAction) body.grounding_action = snapshot.groundingAction;
      if (snapshot.reusableResultId) body.reusable_result_id = snapshot.reusableResultId;
      if (snapshot.quickContext) body.quick_context = { ...snapshot.quickContext };
      body.client_request_id = snapshot.clientRequestId;
      // 结果选择是一次性的：请求体已经捕获后立即消费，避免下一轮普通提问误带旧 ID。
      if (snapshot.reusableResultId) options.selectedReusableResultId.value = null;
      const headers: any = {
        "Content-Type": "application/json",
      };
      if (options.config.token) {
        headers["Authorization"] = `Bearer ${options.config.token}`;
        headers["X-API-Key"] = options.config.token;
      }
      options.clearKnownEmptyConversation(streamConversationId);
      const requestAuthEpoch = getAuthEpoch();
      const response = await fetch("/api/v1/chat/completions", {
        method: "POST",
        headers,
        body: JSON.stringify(body),
        signal: controller.signal,
        credentials: "include",
      });
      broadcastFetchAuthExpired(response, requestAuthEpoch, "/api/v1/chat/completions");
      if (!response.ok) {
        const errorMessage = await parseFetchErrorMessage(response);
        // 403 有多种来源（会话归属、智能体权限…），只认后端那条「模型越权」文案：
        // 此时除既有错误提示外，清掉本机覆盖回落到智能体默认模型，避免每次都撞同一堵墙。
        if (
          response.status === 403
          && options.effectiveOverrideModel.value
          && errorMessage.includes("可用范围")
        ) {
          options.clearLocalModelOverride();
        }
        throw new Error(errorMessage);
      }
      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      if (!reader) throw new Error("No body");

      const sseLineParser = createSseLineParser();

      let isChatStreamDone = false;
      let receivedDuplicateRequest = false;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        // 每收到一帧（含 keepalive）就续命：正常长任务不会被空闲判据误杀。
        options.markStreamLastFrameAt(Date.now());

        const dataLines = sseLineParser.feed(decoder.decode(value, { stream: true }));

        // 单帧可能一口气带回几十上百条事件：委派场景里子代理的事件先进 main_ctx.event_queue，
        // 再由主 runner 快速消费，浏览器一次 read 就可能拿到一大段。同步逐条处理会连续占用
        // 主线程（期间点击、滚动全部无响应），表现为「一委派就卡、直连却没事」。
        // 每处理 20 条让出一个宏任务，把渲染与输入插进来。
        let frameProcessed = 0;
        for (const dataStr of dataLines) {
          frameProcessed += 1;
          if (frameProcessed % 20 === 0) {
            await new Promise((resolve) => setTimeout(resolve, 0));
            if (controller.signal.aborted) {
              // 让异常走统一的 AbortError 收尾：落定时间线、写 [用户终止]、finally 核验锁态。
              const abortError = new Error("The operation was aborted.");
              abortError.name = "AbortError";
              throw abortError;
            }
            // 让出主线程期间可能已卸载或已被恢复流接管：不能再消费剩余帧写旧草稿。
            if (options.isEmbedUnmounted() || options.getLiveWriterToken() !== streamToken) {
              return;
            }
          }
          if (dataStr === "[DONE]") {
            isChatStreamDone = true;
            break;
          }

          // Any SSE data frame means the stream is alive. Keep the fallback
          // prompt hidden while logs, narration, tool events, or answer deltas
          // continue to arrive; it should only appear during a true quiet gap.
          options.resetStallTimer();

          try {
            const data = JSON.parse(dataStr);
            if (data?.type === "keepalive") {
              // 后端静默期心跳帧：仅用于续命 Stall 计时与连接保活，无业务负载。
              continue;
            }
            applyStreamTraceId(agentMsg.value, data);
            if (handleBufferedBodyEvent(data)) {
              // 已进入正文缓冲。
            } else if (handleBufferedReasoningEvent(data)) {
              // 已进入思考缓冲。
            } else if (data.type === "duplicate_request") {
              receivedDuplicateRequest = true;
              flushReasoningBuffer();
              flushContentBuffer();
              agentMsg.value.isThinking = false;
              (agentMsg.value as any).status = "duplicate_request";
              agentMsg.value.content = String(
                data.content || "相同发送请求已提交，请等待原任务完成。\n",
              );
              options.markRunStarted();
              void options.refreshCurrentRunStatus();
            } else if (data.type === "run_status") {
              flushReasoningBuffer();
              flushContentBuffer();
              agentMsg.value.isThinking = false;
              options.clearStallTimer();
              options.showStalledPrompt.value = false;
              options.markOutputCompleted();
              if (data.status === "success") {
                (agentMsg.value as any).status = "success";
              } else if (data.status === "error" || data.status === "failed") {
                (agentMsg.value as any).status = "error";
              }
            } else if (data.type === "browser_session") {
              const targetSessionId = String(data.session_id || "").trim();
              if (targetSessionId) {
                const openingGeneration = options.getBrowserOpenGeneration();
                void options.attachBrowserSession(
                  targetSessionId,
                  data.approval_mode,
                  openingGeneration,
                );
              }
            } else if (data.type === "browser_refresh") {
              const targetSessionId = String(data.session_id || "").trim();
              if (targetSessionId) {
                if (
                  !options.browserPanelVisible.value
                  || options.browserSessionId.value !== targetSessionId
                ) {
                  // 兜底自动唤醒：若收到浏览器操作信号但面板未开或会话未附着，自动唤起并附着面板
                  void options.attachBrowserSession(
                    targetSessionId,
                    undefined,
                    options.getBrowserOpenGeneration(),
                  );
                }
                if (targetSessionId === String(options.browserSessionId.value || "")) {
                  options.browserRefreshSignal.value += 1;
                }
              }
            } else if (applyReusableResultStatusEvent(agentMsg.value, data)) {
              // 结果保存/复用状态只更新消息元数据，不改变回答正文。
            } else if (data.type === "log") {
              if (agentMsg.value.isThinking && data.title) {
                agentMsg.value.thinkingText = `正在${data.title}...`;
              }
              addEmbedLogFromStream(agentMsg.value, data);
            } else if (mergeStreamCitations(agentMsg.value, data)) {
              // Citations are merged and de-duplicated by the shared stream normalizer.
            } else if (data.type === "router_log") {
              const agentName = data.selected_agent || "Unknown";
              const conf = data.confidence !== undefined ? `(置信度: ${data.confidence})` : "";
              const routerId = data.id || "route:target_selection";
              const routerDetails = `已完成目标专家匹配。\n目标专家: ${agentName} ${conf}`.trim();
              addEmbedLogFromStream(agentMsg.value, {
                id: routerId,
                title: "目标专家匹配完成",
                details: routerDetails,
                status: "success",
                isRouter: true,
                category: "router",
                parent_id: data.parent_id || "route:target_config",
                execution_time_ms: data.execution_time_ms ?? null,
              });
            } else if (
              applyChatBIInsightEvent(agentMsg.value, data)
              || applyChatBIMetadataGuideEvent(agentMsg.value, data)
              || applyAgentHandoffEvent(agentMsg.value, data)
            ) {
              // Additive ChatBI evidence event; answer content stays unchanged.
            } else if (
              dispatchAgentscopeStreamEvent(
                agentMsg.value,
                data,
                addEmbedLogFromStream,
                options.messages.value,
                options.handleBashEnvEvent,
              )
            ) {
              if (data.type === "permission_required") {
                options.clearThoughtTimer();
              }
              // 需要用户操作的卡片（审批/外部执行/主动提问/业务确认）到达时必须立刻把
              // 流快照写进 storage，不能等 1.5s 节流窗口：卡片往往紧跟在一串高密度
              // reasoning 帧之后，而 pagehide 是同步事件、只能读已落盘的快照。晚一步
              // 落盘，用户在这半秒内刷新/关页，回来就只剩一段没有卡片的思考过程——
              // 那一轮既不会继续也不会结束，输入框还被锁着。
              if (
                data.type === "permission_required"
                || data.type === "external_execution_required"
                || data.type === "user_question"
                || data.type === "business_confirmation"
              ) {
                options.maybePersistStreamSnapshot(true);
              }
            } else if (data.type === "meta") {
              if (data.agent_name) {
                agentMsg.value.agentName = data.agent_name;
                if (data.agent_type) agentMsg.value.agentType = data.agent_type;
                if (data.agent_display_name) {
                  agentMsg.value.agentDisplayName = data.agent_display_name;
                }
              }
              if (data.turn_type) {
                agentMsg.value.turnType = data.turn_type;
                if (data.thought_expanded_default === true) {
                  agentMsg.value.isThoughtExpanded = true;
                } else if (typeof data.thought_expanded_default !== "boolean") {
                  agentMsg.value.isThoughtExpanded = options.config.expandThoughts;
                }
              }
              if (data.prompt_tokens !== undefined) {
                agentMsg.value.prompt_tokens = data.prompt_tokens;
              }
              if (data.completion_tokens !== undefined) {
                agentMsg.value.completion_tokens = data.completion_tokens;
              }
              if (data.has_data_output) {
                agentMsg.value.hasDataOutput = true;
              }
              if (data.permission_notice) {
                agentMsg.value.permissionNotice = data.permission_notice;
              }
              if (data.metadata_scope_notice) {
                agentMsg.value.metadataScopeNotice = data.metadata_scope_notice;
              }
              if (data.ltm_applied && data.ltm_data) {
                if (!options.ltmAlertedInSession.value) {
                  options.activeLtmPreference.value = data.ltm_data;
                  options.ltmAlertedInSession.value = true;
                }
              }
            } else if (data.type === "error" || data.status === "error") {
              // 错误块可能只带 status:"error" + content；必须先于 content 分支，
              // 否则错误文案会被当成正常回答增量渲染，且永远不进入错误态。
              flushReasoningBuffer();
              flushContentBuffer();
              agentMsg.value.isThinking = false;
              (agentMsg.value as any).status = "error";
              applyStreamErrorMessage(agentMsg.value, data);
            } else if (data.type === "answer" || data.type === "answer_delta" || data.content) {
              const piece = sanitizeStreamContent(String(data.content || ""));
              if (piece) {
                if (
                  agentMsg.value.isThoughtExpanded
                  && !agentMsg.value.content
                  && !pendingContentBuffer
                  && !timelineHasPending(agentMsg.value.processTimeline)
                ) {
                  agentMsg.value.isThoughtExpanded = false;
                }
                queueContentDelta(piece);
                options.resetStallTimer();
                if (agentMsg.value.isThinking) {
                  agentMsg.value.isThinking = false;
                }
              }
            } else if (data.status === "generating") {
              if (agentMsg.value.content || pendingContentBuffer) {
                agentMsg.value.isThinking = false;
              }
            }
            if (
              !pendingContentBuffer
              && !pendingReasoningBuffer
              && data.type !== "model_call"
              && data.type !== "run_config"
            ) {
              options.scrollToBottom();
            }
          } catch (e) {
            console.error("Failed to parse SSE event:", dataStr, e);
          }
        }
        if (isChatStreamDone) {
          try {
            await reader.cancel();
          } catch {
            // ignore
          }
          break;
        }
      }
      for (const dataStr of sseLineParser.flush()) {
        if (dataStr === "[DONE]") continue;
        options.resetStallTimer();
        try {
          const data = JSON.parse(dataStr);
          applyStreamTraceId(agentMsg.value, data);
          if (handleBufferedBodyEvent(data)) continue;
          if (handleBufferedReasoningEvent(data)) continue;
          if (applyReusableResultStatusEvent(agentMsg.value, data)) continue;
          if (data.type === "log") addEmbedLogFromStream(agentMsg.value, data);
          else if (mergeStreamCitations(agentMsg.value, data)) continue;
          else if (
            dispatchAgentscopeStreamEvent(
              agentMsg.value,
              data,
              addEmbedLogFromStream,
              options.messages.value,
              options.handleBashEnvEvent,
            )
          ) {
            continue;
          } else if (data.content) {
            queueContentDelta(sanitizeStreamContent(String(data.content)));
          }
        } catch (e) {
          console.error("Failed to parse final SSE event:", dataStr, e);
        }
      }
      flushReasoningBuffer();
      flushContentBuffer();
      // 流已正常读完（收到 [DONE]）：本轮草稿不再是「在途」，清掉引用。
      // 否则在「SSE 已结束、run-status 尚未翻回 false」的时间窗里，运行恢复器会把它
      // 误判为断线在途——既误弹恢复提示，又白拉一次事件日志。
      // 收尾副作用限定在本轮自己的会话：切走后草稿槽已被换绑，此刻再落定时间线会落到
      // 当前会话的消息上（`currentStreamAgentMessage` 的兜底是「列表最后一条」）。
      // 收到 duplicate_request 仅代表本次并发请求被拒，原有后台任务仍在运行，不可提前清草稿与续显计时器。
      if (
        !receivedDuplicateRequest
        && options.getLiveWriterToken() === streamToken
        && !options.isEmbedUnmounted()
      ) {
        // 流结束了但卡片还在等人操作（审批/外部执行/提问/业务确认）：先按会话归属把
        // 快照写进 storage，再清内存引用——落盘函数读的就是 activeStreamDraft，清完就
        // 写不出来了。漏这一步，pagehide 时无草稿可写，刷新后卡片凭空消失，而后端那
        // 一边其实正挂着等确认，两边状态永久错开。
        // 只认「四类交互卡」这一个信号，不看时间线里有没有 pending 节点：收尾阶段
        // 个别工具日志/todo 仍可能停在 pending（由 finalizeAllPendingStreamLogs 落定），
        // 那不是「等人操作」，拿它当条件会让正常跑完的轮次也留下一份快照，恢复器随后
        // 把它误判成断线在途——正是这段代码原本要避免的事。
        if (
          options.conversationId.value === streamConversationId
          && (
            agentMsg.value.pendingPermission
            || agentMsg.value.pendingExternalExecution
            || agentMsg.value.userQuestion
            || agentMsg.value.businessConfirmation
          )
        ) {
          options.maybePersistStreamSnapshot(true);
        }
        if (options.conversationId.value === streamConversationId) {
          options.setActiveStreamDraft(null);
          // 本轮的输出已经完整落到界面，恢复卡片转入完成态。
          options.recoveryCardTerminalApplied.value = true;
          options.settleRecoveredTimeline();
          options.clearStreamReplayTimer();
        }
      }
    } catch (e: any) {
      const ownsLiveWriterInCatch = options.getLiveWriterToken() === streamToken;
      if (!ownsLiveWriterInCatch) {
        // 已被恢复流或新会话接管：只静默清理本流缓冲定时器，不得冲刷旧内容或把新流刚创建的
        // pending 工具节点误标成 interrupted。
        if (reasoningFlushTimer !== null) {
          clearTimeout(reasoningFlushTimer);
          reasoningFlushTimer = null;
        }
        pendingReasoningBuffer = "";
        if (contentRafId !== null) {
          cancelAnimationFrame(contentRafId);
          contentRafId = null;
        }
        pendingContentBuffer = "";
      } else {
        flushReasoningBuffer();
        flushContentBuffer();
        if (e.name === "AbortError") {
          // 中断同样要落定时间线：只写正文标记不动节点的话，思考卡片与呼吸灯会一直
          // 停在「进行中」，直到用户刷新。
          finalizeAllPendingStreamLogs(agentMsg.value, Date.now(), "interrupted");
          const abortReason = options.getStreamAbortReason();
          if (abortReason) {
            // 看门狗中止不是用户操作：不写「[用户终止]」，交给 finally 的 run-status 核验
            // 与历史收敛把界面补齐（卡住时正文往往已在后端落库）。
            console.warn(`[Stream] aborted by liveness watchdog (${abortReason})`);
          } else if (options.getLiveWriterToken() === streamToken && !options.isEmbedUnmounted()) {
            agentMsg.value.content += "\n[用户终止]";
          }
        } else if (document.visibilityState === "hidden") {
          console.log(
            "[Stream] Client disconnected in background; awaiting background producer sync on resume.",
          );
        } else if (!options.isEmbedUnmounted()) {
          // 本端传输层错误：不是服务端那轮的终态。记下后缀供快照过滤，避免刷新后先闪出一条
          // 过时错误、再被落库内容覆盖（用户实测现象）。
          const transportErrorSuffix = `\n[错误: ${e.message}]`;
          agentMsg.value.content += transportErrorSuffix;
          agentMsg.value.clientTransportErrorSuffix = transportErrorSuffix;
        }
      }
    } finally {
      if (options.getAbortController?.() === controller) {
        options.setAbortController(null);
      }
      // 看门狗属于本条主流资源，按本轮 streamToken 归属停止：
      // - 若主流被恢复流接管且未起新看门狗，令牌匹配会立即停表，避免 15s 后误杀恢复流；
      // - 若跨会话快切快发已起新主流看门狗，令牌不匹配会放行，避免误杀新会话看门狗。
      options.stopStreamLivenessWatch(streamToken);
      const ownsLiveWriter = options.getLiveWriterToken() === streamToken;
      if (ownsLiveWriter) {
        options.setStreamInFlight(false);
      }
      // SSE 已收流结束，此时才谈得上完成态：放在 streamInFlight 归零之后刷新，
      // 否则「本端仍在收流」的判据会把完成提示压掉。
      if (ownsLiveWriter) {
        options.refreshRecoveryCard();
      }
      // 组件已卸载时不再执行收尾副作用：否则 abort 后的 refreshCurrentRunStatus 会在
      // 已销毁的实例上重启会话轮询与网络请求。结果由下次挂载时的运行恢复器取回。
      if (!options.isEmbedUnmounted()) {
        if (ownsLiveWriter) {
          flushReasoningBuffer();
          flushContentBuffer();
        } else {
          if (reasoningFlushTimer !== null) {
            clearTimeout(reasoningFlushTimer);
            reasoningFlushTimer = null;
          }
          pendingReasoningBuffer = "";
          if (contentRafId !== null) {
            cancelAnimationFrame(contentRafId);
            contentRafId = null;
          }
          pendingContentBuffer = "";
        }
        // 锁态是全局的：只有本轮仍是当前会话且仍是当前写入方时才用本轮的权限态覆盖它。
        // 切走或已被确认恢复流接管后若照写，会把新流的锁态直接冲掉。
        if (options.conversationId.value === streamConversationId) {
          if (ownsLiveWriter) {
            options.isProcessing.value =
              agentMsg.value.pendingPermission?.status === "pending"
              || agentMsg.value.pendingExternalExecution?.status === "pending";
          }
        }
        // 流刚结束：立刻核验一次后端真相，并短时重试，把「后端已收尾、前端锁尚未收敛」
        // 的窗口从最长 1.5s 压到近乎瞬时（不能直接清锁：流被中断时后端可能仍在跑）。
        if (ownsLiveWriter) {
          void options.nudgeRunStatusConvergence();
          agentMsg.value.isThinking = false;
          options.clearStallTimer();
          options.clearStalePendingTimer();
          options.showStalledPrompt.value = false;
          options.finishThoughtTimer(agentMsg.value);
          // Final cleanup: stop any remaining log spinners
          finalizeAllPendingStreamLogs(
            agentMsg.value,
            Date.now(),
            (agentMsg.value as any).status === "error" ? "error" : "success",
          );
        }
        if (ownsLiveWriter && options.conversationId.value === streamConversationId) {
          // 本轮结束：把当前会话再报一次给宿主。新建会话的 URL 早在首条消息之前就有了，
          // 宿主侧栏要靠这条消息（而不只是 URL 变化）把刚落库的任务刷进列表。
          options.postMessageToHost({
            type: "CONVERSATION_ACTIVE",
            conversation_id: options.conversationId.value,
          });
          void options.refreshQuota();
          void options.loadReusableResultAvailability(); // 刷新会话可复用结果入口
          void options.loadArtifactCounts(); // 刷新产物数量，新生成的产物即时显示角标与按钮
          void options.refreshEmbedContextUsage();
          void options.refreshEmbedContextCompactions(true);
          options.scrollToBottom();
        }
      } else {
        if (reasoningFlushTimer !== null) {
          clearTimeout(reasoningFlushTimer);
          reasoningFlushTimer = null;
        }
        pendingReasoningBuffer = "";
        if (contentRafId !== null) {
          cancelAnimationFrame(contentRafId);
          contentRafId = null;
        }
        pendingContentBuffer = "";
      }
    }
  };

  const sendPreparedMessage = async (prepare: () => Promise<ChatSendSnapshot | null>) =>
    options.runSendExclusive(async () => {
      if (
        options.isProcessing.value
        || options.remoteRunBusy.value
        || options.recoveryLocking.value
        || options.pendingPermissionLocking.value
      ) {
        return;
      }
      const snapshot = await prepare();
      if (!snapshot) return;
      return sendMessageInternal(snapshot);
    });

  const sendMessage = async (overrides: ChatSendOverrides = {}) =>
    options.runSendExclusive(async () => {
      if (
        options.isProcessing.value
        || options.remoteRunBusy.value
        || options.recoveryLocking.value
        || options.pendingPermissionLocking.value
      ) {
        return;
      }
      return sendMessageInternal(captureSendSnapshot(overrides));
    });

  /** 沙箱体检入口：把预设任务直接发进当前会话。 */
  const sendSandboxHealthReport = () => {
    if (options.isProcessing.value || options.remoteRunBusy.value) return;
    void sendMessage({ content: SANDBOX_HEALTH_REPORT_PROMPT });
  };

  /**
   * 把子智能体的续聊指令发回父会话。
   *
   * 不能直接 `void sendMessage(...)`：确认流收尾时父专家那一轮可能还在输出
   * （`isProcessing` / `remoteRunBusy` 仍为 true），`sendMessage` 会静默 return，
   * 而指令此刻已经被清空——用户点了允许，子智能体却再也没被叫醒。
   * 这里短暂轮询等运行态释放；始终等不到就把「再做一步」说给用户，别静默丢。
   */
  const dispatchResumeDirective = async (msg: Message, directive: string) => {
    const originConversationId = String(options.conversationId.value || "");
    const handoffGen = options.nextHandoffGeneration();
    options.subagentHandoffPending.value = true;
    try {
      for (let attempt = 0; attempt < 20; attempt += 1) {
        // 用户可能在这几秒里点击停止、切走会话或关掉页面：指令属于原会话那一段，
        // 停止后或发到别处都会反向发问。代次失配即立即作废。
        if (options.embedDisposed.value || options.getHandoffGeneration() !== handoffGen) return;
        if (String(options.conversationId.value || "") !== originConversationId) return;
        // 轮询自身不能被 `subagentHandoffPending` 挡住，只看外部运行态与真正的待确认卡。
        const busy =
          options.isProcessing.value
          || options.remoteRunBusy.value
          || options.recoveryLocking.value
          || options.hasActivePendingPermission()
          || options.sendLocked.value;
        if (!busy) {
          if (options.embedDisposed.value || options.getHandoffGeneration() !== handoffGen) return;
          if (String(options.conversationId.value || "") !== originConversationId) return;
          // 同步释放交接锁并立即进入 sendMessage（runSendExclusive 同步立起 sendLocked），
          // Vue 同一微任务批内无解锁空窗。
          options.subagentHandoffPending.value = false;
          await sendMessage({ content: directive });
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 300));
      }
      if (options.embedDisposed.value || options.getHandoffGeneration() !== handoffGen) return;
      msg.content +=
        "\n\n[授权已记录，但本轮仍在运行，没能自动唤回子智能体。请稍等片刻后发送「继续」，子智能体会接着跑完。]";
    } finally {
      if (options.getHandoffGeneration() === handoffGen) {
        options.subagentHandoffPending.value = false;
      }
    }
  };

  return {
    addEmbedLogFromStream,
    applyReusableResultStatusEvent,
    captureSendSnapshot,
    sendPreparedMessage,
    sendMessage,
    sendMessageInternal,
    sendSandboxHealthReport,
    dispatchResumeDirective,
  };
}
