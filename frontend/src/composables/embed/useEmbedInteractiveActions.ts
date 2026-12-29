import { nextTick, type Ref } from "vue";
import { getAuthEpoch } from "@/utils/authSessionEvents";
import { handleFetchAuthExpiredResponse } from "@/utils/authRecovery";
import { applyAgentHandoffEvent } from "@/utils/agentHandoff";
import {
  appendAssistantBodyDelta,
  applyStreamTraceId,
  createBufferedStreamEventPump,
  dispatchAgentscopeStreamEvent,
  finalizeAllPendingStreamLogs,
  mergeStreamCitations,
  resumeExternalExecutionStream,
} from "@/utils/agentscopeSseHandlers";
import {
  buildBusinessConfirmationUserMessage,
  type BusinessConfirmationField,
} from "@/utils/businessConfirmation";
import { createSseLineParser } from "@/utils/chartRenderer";
import { applyChatBIInsightEvent } from "@/utils/chatbiInsight";
import { applyChatBIMetadataGuideEvent } from "@/utils/chatbiMetadataGuide";
import {
  createResumeSeqNormalizer,
  maxTimelineSeq,
  timelineHasPending,
} from "@/utils/processTimeline";
import { sanitizeStreamContent } from "@/utils/streamContentSanitize";
import { applyStreamErrorMessage } from "@/utils/streamErrorPresentation";
import {
  buildUserQuestionUserMessage,
  markUserQuestionTimelineResolved,
} from "@/utils/userQuestion";
import type { Message } from "@/types/embedChat";

export const parseFetchErrorMessage = async (response: Response): Promise<string> => {
  let errorMessage = response.statusText || `HTTP ${response.status}`;
  try {
    const errorText = await response.text();
    if (errorText) {
      try {
        const errorJson = JSON.parse(errorText);
        if (errorJson?.detail) {
          if (typeof errorJson.detail === "string") {
            errorMessage = errorJson.detail;
          } else if (Array.isArray(errorJson.detail)) {
            errorMessage = errorJson.detail
              .map((d: any) => d.msg || (typeof d === "string" ? d : JSON.stringify(d)))
              .join("; ");
          } else if (typeof errorJson.detail === "object" && errorJson.detail.message) {
            errorMessage = String(errorJson.detail.message);
          } else {
            errorMessage = JSON.stringify(errorJson.detail);
          }
        } else if (errorJson?.message) {
          errorMessage = String(errorJson.message);
        } else {
          errorMessage = errorText;
        }
      } catch {
        errorMessage = errorText;
      }
    }
  } catch {
    // ignore stream read error
  }
  return errorMessage;
};

/**
 * 业务 fetch 请求（completions / 权限确认 / 撤销授权）的 401：只有发起时仍属当前认证代次
 * 才广播失效。validateToken 的凭据试探、分享密码、外部密钥探针不走这个入口。
 */
export const broadcastFetchAuthExpired = (
  response: Response,
  requestEpoch: number,
  url: string
): boolean => handleFetchAuthExpiredResponse(response, requestEpoch, url);

export interface ActiveStreamDraftRef {
  conversationId: string;
  msg: Message;
  lastAppliedSeq?: number;
  resumeOwned?: boolean;
}

export interface UseEmbedInteractiveActionsOptions {
  messages: Ref<Message[]>;
  conversationId: Ref<string>;
  isProcessing: Ref<boolean>;
  showStalledPrompt: Ref<boolean>;
  subagentHandoffPending: Ref<boolean>;
  pendingPermissionLocking: Ref<boolean>;
  remoteRunBusy?: Ref<boolean>;
  recoveryLocking?: Ref<boolean>;
  sendLocked?: Ref<boolean | undefined>;
  userInput: Ref<string>;
  isMobile: Ref<boolean>;
  getExpandThoughts: () => boolean;
  getAuthHeaders: () => Record<string, string> | undefined;
  getStreamReplayLastSeq: () => number;
  getActiveStreamDraft: () => ActiveStreamDraftRef | null;
  setActiveStreamDraft: (draft: ActiveStreamDraftRef | null) => void;
  getStreamInFlight: () => boolean;
  setStreamInFlight: (value: boolean) => void;
  nextLiveWriterToken: () => number;
  getLiveWriterToken: () => number;
  getAbortController: () => AbortController | null;
  setAbortController: (controller: AbortController | null) => void;
  isEmbedUnmounted: () => boolean;
  addEmbedLogFromStream: (msg: Message, data: any) => void;
  handleBashEnvEvent: (data: any) => void;
  applyReusableResultStatusEvent: (msg: Message, data: any) => boolean;
  resetStallTimer: () => void;
  clearStallTimer: () => void;
  startThoughtTimer: (msg: Message) => void;
  clearThoughtTimer: () => void;
  startStalePendingTimer: (msg: Message) => void;
  clearStalePendingTimer: () => void;
  stopReplayForLiveStream: () => void;
  stopStreamLivenessWatch: () => void;
  cancelPendingHistorySync: () => void;
  clearRunStatusNudge: () => void;
  invalidateSavedReportRuns?: () => void;
  markRunStarted: () => void;
  markOutputCompleted: () => void;
  nudgeRunStatusConvergence: () => void;
  maybePersistStreamSnapshot: (force?: boolean) => void;
  scrollToBottom: (force?: boolean) => void;
  focusChatInput: () => void;
  sendMessage: () => Promise<void>;
  openKnowledgePortal: () => Promise<void> | void;
  dispatchResumeDirective: (msg: Message, directive: string) => Promise<void> | void;
}

export function useEmbedInteractiveActions(options: UseEmbedInteractiveActionsOptions) {
  const applyPermissionStreamEvent = (
    msg: Message,
    data: any,
    eventOptions?: { replay?: boolean }
  ) => {
    // 历史重放（切回后的事件续显）只做过程展示，不触发「本轮结束」的交互收尾：事件日志
    // 里含 run_status 终态帧（后端先发该帧、之后才落库），若重放也调 markOutputCompleted
    // 就会在恢复器启动后 1 秒内把它自断，界面永久停在草稿。
    const replay = eventOptions?.replay === true;
    if (data?.type === "keepalive") {
      if (!replay) options.resetStallTimer();
      return;
    }
    applyStreamTraceId(msg, data);
    if (data.agent_name && !msg.agentName) msg.agentName = data.agent_name;
    if (data.agent_display_name && !msg.agentDisplayName) {
      msg.agentDisplayName = data.agent_display_name;
    }

    if (options.applyReusableResultStatusEvent(msg, data)) return;

    if (data?.type === "subagent_permission_handoff") {
      // 子智能体的授权已落到「父会话 + 该子代理」作用域，后端把续聊指令一并送回来。
      // 收在这里、等流收尾再发：直接在这里发会被 isProcessing / 提交态锁挡住。
      if (msg.pendingPermission) {
        if (
          data.subagent &&
          typeof data.subagent === "object" &&
          !msg.pendingPermission.subagent?.display_name
        ) {
          // 只在还没有展示名时补：续聊回执里的 agent_name 是标识名，
          // 覆盖上去会让卡片徽章从「资产导出」跳成英文 ID。
          msg.pendingPermission.subagent = data.subagent;
        }
        if (typeof data.directive === "string" && data.directive.trim()) {
          msg.pendingPermission.resumeDirective = data.directive;
        }
      }
      return;
    }

    if (data?.type === "run_status") {
      // 恢复流（权限确认 / 外部执行）在末尾发射 run_status 作为终态，其 status 为
      // success / rejected / error 等真实执行结果。按终态映射状态，避免把“用户拒绝”
      // 或“执行失败”错误显示为已完成（拒绝/失败必须保留其自身语义）。
      if (msg.pendingPermission) {
        msg.pendingPermission.status =
          data.status === "awaiting_permission"
            ? "pending"
            : data.status === "rejected" || data.status === "denied"
              ? "rejected"
              : data.status === "error" || data.status === "failed"
                ? "error"
                : // 「本会话总是允许」的标记要留住：终态把它抹成 approved 会让撤销入口消失。
                  msg.pendingPermission.status === "approved_session"
                  ? "approved_session"
                  : "approved";
        if (data.status === "awaiting_permission") msg.pendingPermission.expanded = true;
      }
      if (msg.pendingExternalExecution) {
        // 恢复流末尾的 run_status 也可能表示「再次挂起」（awaiting_external_execution）：
        // 一律写 completed 会把第二张卡提前判成已完成——提交区消失、刷新也找不回，而后端
        // 还会一直挂到 TTL 到期。挂起态必须回到 pending。
        msg.pendingExternalExecution.status =
          data.status === "error" || data.status === "failed"
            ? "error"
            : data.status === "awaiting_external_execution"
              ? "pending"
              : "completed";
      }
      msg.isThinking = false;
      if (!replay) {
        options.clearStallTimer();
        options.showStalledPrompt.value = false;
        options.markOutputCompleted();
      }
      if (data.status === "success") {
        (msg as any).status = "success";
      } else if (data.status === "error" || data.status === "failed") {
        // 恢复流末尾的 run_status 也可能直接报错（后端执行失败但流正常结束）：
        // 不记错误态，收尾会把挂起工具行按默认 success 落定。
        (msg as any).status = "error";
      }
      return;
    }

    if (
      applyChatBIInsightEvent(msg, data) ||
      applyChatBIMetadataGuideEvent(msg, data) ||
      applyAgentHandoffEvent(msg, data)
    ) {
      return;
    }

    if (
      dispatchAgentscopeStreamEvent(
        msg,
        data,
        options.addEmbedLogFromStream,
        options.messages.value,
        options.handleBashEnvEvent
      )
    ) {
      if (data.type === "error") {
        // 终态帧：记下错误态，收尾时据此把仍挂起的工具行按失败落定（否则会被
        // finalizeAllPendingStreamLogs 默认标成 success）。
        (msg as any).status = "error";
        if (msg.pendingPermission) msg.pendingPermission.status = "error";
        if (msg.pendingExternalExecution) msg.pendingExternalExecution.status = "error";
        msg.isThinking = false;
        applyStreamErrorMessage(msg, data);
      } else if (
        data.content &&
        data.type !== "reasoning_content" &&
        data.type !== "process_narration" &&
        data.type !== "process_narration_commit" &&
        data.type !== "process_narration_promote" &&
        data.type !== "answer_delta" &&
        data.type !== "retraction"
      ) {
        const piece = sanitizeStreamContent(String(data.content || ""));
        if (piece) {
          // 正文开始输出时收起思考面板，让位给答案。「思考过程」开关只管生成中
          // 要不要摊开看进度，回答落地后一律折叠，所以这里不再让位给该设置。
          if (msg.isThoughtExpanded && !msg.content && !timelineHasPending(msg.processTimeline)) {
            msg.isThoughtExpanded = false;
          }
          appendAssistantBodyDelta(msg, piece);
          if (msg.isThinking) msg.isThinking = false;
          options.resetStallTimer();
        }
      }
      return;
    }

    if (data.type === "log") {
      options.addEmbedLogFromStream(msg, data);
    } else if (mergeStreamCitations(msg, data)) {
      // Citations are merged and de-duplicated by the shared stream normalizer.
    } else if (data.type === "router_log") {
      const agentName = data.selected_agent || "Unknown";
      const conf = data.confidence !== undefined ? `(置信度: ${data.confidence})` : "";
      const routerId = data.id || "route:target_selection";
      options.addEmbedLogFromStream(msg, {
        id: routerId,
        title: "目标专家匹配完成",
        details: `已完成目标专家匹配。\n目标专家: ${agentName} ${conf}`.trim(),
        status: "success",
        isRouter: true,
        category: "router",
        parent_id: data.parent_id || "route:target_config",
        execution_time_ms: data.execution_time_ms ?? null,
      });
    } else if (data.type === "meta") {
      if (data.agent_name) msg.agentName = data.agent_name;
      if (data.agent_type) msg.agentType = data.agent_type;
      if (data.agent_display_name) msg.agentDisplayName = data.agent_display_name;
      if (data.turn_type) msg.turnType = data.turn_type;
      if (data.prompt_tokens !== undefined) msg.prompt_tokens = data.prompt_tokens;
      if (data.completion_tokens !== undefined) msg.completion_tokens = data.completion_tokens;
      if (data.has_data_output) msg.hasDataOutput = true;
      if (data.permission_notice) {
        msg.permissionNotice = data.permission_notice;
        if (Array.isArray(data.permission_notice?.omitted_columns)) {
          msg.omittedColumns = data.permission_notice.omitted_columns;
        }
      }
      if (data.metadata_scope_notice) msg.metadataScopeNotice = data.metadata_scope_notice;
    } else if (data.type === "error") {
      (msg as any).status = "error";
      if (msg.pendingPermission) msg.pendingPermission.status = "error";
      msg.isThinking = false;
      applyStreamErrorMessage(msg, data);
    } else if (data.content) {
      const piece = sanitizeStreamContent(String(data.content || ""));
      if (piece) {
        if (msg.isThoughtExpanded && !msg.content && !timelineHasPending(msg.processTimeline)) {
          msg.isThoughtExpanded = false;
        }
        appendAssistantBodyDelta(msg, piece);
        if (msg.isThinking) msg.isThinking = false;
        options.resetStallTimer();
      }
    }
  };

  const bindResumeDraft = (msg: Message) => {
    const activeDraft = options.getActiveStreamDraft();
    if (activeDraft?.msg === msg) {
      activeDraft.resumeOwned = true;
    } else {
      options.setActiveStreamDraft({
        conversationId: options.conversationId.value,
        msg,
        lastAppliedSeq: Number(options.getStreamReplayLastSeq() || 0) || 0,
        resumeOwned: true,
      });
    }
  };

  const submitPendingExternalExecution = async (msg: Message) => {
    const pending = msg.pendingExternalExecution;
    if (!pending || pending.status !== "pending" || pending.isSubmitting) return;
    pending.isSubmitting = true;
    // 这段恢复流直接独占写这条消息（高频增量帧实时下发时不带序号，暂不与事件续显混写）：
    // 既要停掉可能还在跑的续显（两路同写会重复正文），也要让恢复器在它运行期间认
    // 「流在途」，不去补占位 / 拉续显。
    options.stopReplayForLiveStream();
    // 取消上一轮残留的历史同步轮询与 run-status 助推，停止可能仍在跑的主流看门狗，
    // 并同步声明后端恢复运行锁已开始。
    options.stopStreamLivenessWatch();
    options.cancelPendingHistorySync();
    options.clearRunStatusNudge();
    options.markRunStarted();
    bindResumeDraft(msg);
    options.invalidateSavedReportRuns?.();
    options.setStreamInFlight(true);
    options.isProcessing.value = true;
    // 同权限确认恢复流：长工具在这个流里跑时，必须有「超时落定」的兜底。
    options.startStalePendingTimer(msg);
    // 先自增写入方令牌再 abort 旧控制器：主流在被接管中止时据此识别「已交权」，
    // 不得再把本轮刚置上的 streamInFlight / isProcessing 覆盖回 false。
    const resumeToken = options.nextLiveWriterToken();
    // 恢复流绑定当前会话 AbortController（支持主动停止、切会话与卸载取消），同时保留 liveWriterToken 防并发串台。
    const resumeAbort = new AbortController();
    options.getAbortController()?.abort();
    options.setAbortController(resumeAbort);
    msg.isThinking = true;
    options.startThoughtTimer(msg);
    msg.isThoughtExpanded = options.getExpandThoughts();
    msg.thinkingText = "正在提交外部执行结果...";
    options.resetStallTimer();

    const normalizeResumeSeq = createResumeSeqNormalizer(maxTimelineSeq(msg.processTimeline));
    const resumeEventPump = createBufferedStreamEventPump(
      (data) => {
        if (options.getLiveWriterToken() !== resumeToken || options.isEmbedUnmounted()) return;
        applyPermissionStreamEvent(msg, normalizeResumeSeq(data));
        if (
          data.type !== "keepalive" &&
          data.type !== "reasoning_content" &&
          data.type !== "answer_delta"
        ) {
          options.maybePersistStreamSnapshot();
        }
        if (data.type !== "model_call" && data.type !== "run_config" && data.type !== "keepalive") {
          options.scrollToBottom();
        }
      },
      {
        hasReasoning: () => Boolean(msg.reasoningContent),
        hasContent: () => Boolean(msg.content),
        onFlush: () => {
          if (options.getLiveWriterToken() !== resumeToken || options.isEmbedUnmounted()) return;
          options.scrollToBottom();
          options.maybePersistStreamSnapshot();
        },
      }
    );

    let streamAborted = false;
    try {
      await resumeExternalExecutionStream({
        requestId: pending.external_execution_request_id,
        toolCall: pending.tool_call,
        output: pending.outputDraft || "(empty external result)",
        headers: options.getAuthHeaders() || {},
        credentials: "include",
        signal: resumeAbort.signal,
        onEvent: (data) => {
          resumeEventPump.push(data);
        },
      });
    } catch (error: any) {
      if (error?.name === "AbortError" || resumeAbort.signal.aborted) {
        streamAborted = true;
      }
      if (options.getLiveWriterToken() !== resumeToken) {
        // 已被切会话或新写入方接管：静默丢弃事件泵，不得写脏旧消息或改卡片状态。
        resumeEventPump.cancel();
      } else {
        // 先把合帧缓冲刷进消息，再追加失败提示：否则残留的正文/思考会排在提示之后，顺序错乱
        resumeEventPump.flush();
        if (error?.name === "AbortError") {
          // 主动取消不是成功：挂起节点按 interrupted 落定，否则状态会被 finally 里的
          // 默认 success 收尾盖成「已完成」。
          finalizeAllPendingStreamLogs(msg, Date.now(), "interrupted");
          if (!options.isEmbedUnmounted()) {
            msg.content += "\n[已取消提交外部执行结果]";
          }
        } else {
          pending.status = "error";
          msg.content += `\n[外部执行恢复失败: ${error.message || "Unknown error"}]`;
        }
      }
    } finally {
      if (options.getAbortController() === resumeAbort) {
        options.setAbortController(null);
      }
      pending.isSubmitting = false;
      const aborted = streamAborted || resumeAbort.signal.aborted;
      // 刻意**不**在这里 finishRecoveredTurn：恢复流没有后台 producer，客户端读流中断时
      // 后端可能既不落库也不写审计，提前清快照会让这一轮在刷新后永久消失。收尾统一交给
      // 落库终态同步（syncLatestSessionHistory → planHistorySync → finishRecoveredTurn）。
      if (options.getLiveWriterToken() === resumeToken) {
        if (!options.isEmbedUnmounted()) {
          resumeEventPump.flush();
        } else {
          resumeEventPump.cancel();
        }
        options.setStreamInFlight(false);
        // 主动中止时不再把 isProcessing 翻回 true（避免流已停但气泡重新显出流式光标）；
        // 若卡片仍为 pending，输入框锁定由 pendingPermissionLocking 承担。
        options.isProcessing.value = Boolean(
          !aborted && (
            msg.pendingExternalExecution?.status === "pending" ||
              msg.pendingPermission?.status === "pending"
          )
        );
        if (!options.isEmbedUnmounted()) {
          options.nudgeRunStatusConvergence();
        }
        msg.isThinking = false;
        options.clearStallTimer();
        options.clearStalePendingTimer();
        options.showStalledPrompt.value = false;
        options.clearThoughtTimer();
        // 统一走主流同一收尾入口：排除 permission/external，并同步落定 processTimeline
        // 里的旁白与推理节点（只遍历 msg.logs 会漏掉它们，呼吸灯与光标就此常亮）。
        finalizeAllPendingStreamLogs(
          msg,
          Date.now(),
          (msg as any).status === "error" ? "error" : "success"
        );
        options.scrollToBottom();
        nextTick(() => {
          if (!options.isMobile.value) options.focusChatInput();
        });
      } else {
        resumeEventPump.cancel();
      }
    }
  };

  const submitBusinessConfirmation = async (
    msg: Message,
    payload: { confirmed: boolean; fields: BusinessConfirmationField[] }
  ) => {
    const card = msg.businessConfirmation;
    if (
      !card
      || card.status !== "pending"
      || options.isProcessing.value
      || options.remoteRunBusy?.value
      || options.recoveryLocking?.value
      || options.pendingPermissionLocking.value
      || options.sendLocked?.value
    ) {
      return;
    }
    const content = buildBusinessConfirmationUserMessage(
      payload.confirmed,
      card.confirmation_id,
      payload.fields
    );
    card.fields = payload.fields.map((field) => ({ ...field }));
    card.status = "submitted";
    card.decision = payload.confirmed ? "confirmed" : "cancelled";
    options.userInput.value = content;
    await options.sendMessage();
  };

  /** 提问卡选项附带的页面动作（如「我自己指定」→ 直接打开知识库门户）。
   *  只负责唤起入口，不碰选中与回执：回执仍由卡片正常提交，
   *  否则后端 pending_scope_gate 快照清不掉。
   *  未知动作一律忽略，以后加新点子只改这里。
   */
  function handleUserQuestionOptionAction(action: string) {
    if (action === "open_dataset_picker") {
      // 必须走统一入口，不能只置 showKnowledgePortal：入口里还负责关掉另一个抽屉，
      // 并 await fetchDatasets() 拉数据。只翻开关会得到一个"0 个知识库"的空面板，
      // 用户得手动点刷新才有内容——看起来像没权限，其实是根本没发请求。
      void options.openKnowledgePortal();
    }
  }

  const submitUserQuestion = async (
    msg: Message,
    payload: { selectedOptionIds: string[]; customInput: string; cancelled: boolean }
  ) => {
    const card = msg.userQuestion;
    if (
      !card
      || card.status !== "pending"
      || options.isProcessing.value
      || options.remoteRunBusy?.value
      || options.recoveryLocking?.value
      || options.pendingPermissionLocking.value
      || options.sendLocked?.value
    ) {
      return;
    }
    const content = buildUserQuestionUserMessage(
      card.question_id,
      payload.selectedOptionIds,
      payload.customInput,
      payload.cancelled,
      card.question,
      card.options
    );
    card.selected_option_ids = [...payload.selectedOptionIds];
    card.custom_input = payload.customInput;
    card.status = payload.cancelled ? "cancelled" : "submitted";
    // 同步收尾时间线步骤，否则提交后该步骤仍显示「进行中」呼吸灯
    markUserQuestionTimelineResolved(msg.processTimeline, card.question_id);
    options.userInput.value = content;
    await options.sendMessage();
  };

  const confirmPendingPermission = async (
    msg: Message,
    confirmed: boolean,
    scope: "once" | "session" = "once"
  ) => {
    const pending = msg.pendingPermission;
    if (!pending || pending.status !== "pending" || pending.isSubmitting) return;
    pending.isSubmitting = true;
    // 与外部执行恢复同理：这段恢复流独占写这条消息（暂不与事件续显混写）。先让续显让位，
    // 再把自己标记为「流在途」，恢复器在此期间不会补占位或启动续显。
    options.stopReplayForLiveStream();
    // 取消上一轮残留的历史同步轮询与 run-status 助推（挂起态历史不代表终态，旧轮询可能
    // 走到重试耗尽兜底），停止可能仍在跑的主流看门狗，并同步声明后端恢复运行锁已开始。
    options.stopStreamLivenessWatch();
    options.cancelPendingHistorySync();
    options.clearRunStatusNudge();
    options.markRunStarted();
    bindResumeDraft(msg);
    options.invalidateSavedReportRuns?.();
    options.setStreamInFlight(true);
    options.isProcessing.value = true;
    // 恢复流同样要挂「挂起项无响应」看门狗：它此前只在 sendMessageInternal 启动，
    // 于是「工具审批通过后继续跑」的长工具没有任何前端兜底——180s 上限过后卡片
    // 仍显示「仍在处理中」，秒表一路涨到 producer 硬超时（默认 600s）。
    options.startStalePendingTimer(msg);
    // 先自增写入方令牌再 abort 旧控制器：若主流尚未完全收尾，旧流在 catch/finally 中
    // 通过 liveWriterToken 识别已被接管，避免把本轮的 streamInFlight / isProcessing 覆盖回 false。
    const resumeToken = options.nextLiveWriterToken();
    // 恢复流绑定当前会话 AbortController（支持主动停止、切会话与卸载取消），同时保留 liveWriterToken 防并发串台。
    const resumeAbort = new AbortController();
    options.getAbortController()?.abort();
    options.setAbortController(resumeAbort);
    if (confirmed) {
      msg.isThinking = true;
      options.startThoughtTimer(msg);
      msg.isThoughtExpanded = options.getExpandThoughts();
      msg.thinkingText = "正在继续执行...";
      options.resetStallTimer();
    }

    const normalizeResumeSeq = createResumeSeqNormalizer(maxTimelineSeq(msg.processTimeline));
    const permissionEventPump = createBufferedStreamEventPump(
      (data) => {
        if (options.getLiveWriterToken() !== resumeToken || options.isEmbedUnmounted()) return;
        applyPermissionStreamEvent(msg, normalizeResumeSeq(data));
        if (
          data.type !== "keepalive" &&
          data.type !== "reasoning_content" &&
          data.type !== "answer_delta"
        ) {
          options.maybePersistStreamSnapshot();
        }
        if (data.type !== "model_call" && data.type !== "run_config" && data.type !== "keepalive") {
          options.scrollToBottom();
        }
      },
      {
        hasReasoning: () => Boolean(msg.reasoningContent),
        hasContent: () => Boolean(msg.content),
        onFlush: () => {
          if (options.getLiveWriterToken() !== resumeToken || options.isEmbedUnmounted()) return;
          options.scrollToBottom();
          options.maybePersistStreamSnapshot();
        },
      }
    );

    let streamAborted = false;
    try {
      const requestAuthEpoch = getAuthEpoch();
      const response = await fetch(
        `/api/v1/chat/permissions/${pending.permission_request_id}/confirm`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(options.getAuthHeaders() || {}),
          },
          body: JSON.stringify({ confirmed, scope }),
          signal: resumeAbort.signal,
          credentials: "include",
        }
      );
      broadcastFetchAuthExpired(
        response,
        requestAuthEpoch,
        `/api/v1/chat/permissions/${pending.permission_request_id}/confirm`
      );
      if (!response.ok) throw new Error(await parseFetchErrorMessage(response));
      const reader = response.body?.getReader();
      if (!reader) throw new Error("No body");
      const decoder = new TextDecoder();
      const parser = createSseLineParser();
      let isPermissionStreamDone = false;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        const dataLines = parser.feed(decoder.decode(value, { stream: true }));
        let permissionFrameProcessed = 0;
        for (const dataStr of dataLines) {
          permissionFrameProcessed += 1;
          // 同主发送流：批量事件时让出主线程，避免连续占用。
          if (permissionFrameProcessed % 20 === 0) {
            await new Promise((resolve) => setTimeout(resolve, 0));
            if (resumeAbort.signal.aborted) {
              const abortError = new Error("The operation was aborted.");
              abortError.name = "AbortError";
              throw abortError;
            }
            if (options.isEmbedUnmounted() || options.getLiveWriterToken() !== resumeToken) {
              return;
            }
          }
          if (dataStr === "[DONE]") {
            isPermissionStreamDone = true;
            break;
          }
          try {
            permissionEventPump.push(JSON.parse(dataStr));
          } catch (parseErr) {
            console.warn("Failed to parse permission SSE event:", dataStr, parseErr);
          }
        }
        if (isPermissionStreamDone) {
          try {
            await reader.cancel();
          } catch {
            // ignore
          }
          break;
        }
      }
      for (const dataStr of parser.flush()) {
        if (dataStr === "[DONE]") continue;
        try {
          permissionEventPump.push(JSON.parse(dataStr));
        } catch (parseErr) {
          console.warn("Failed to parse final permission SSE event:", dataStr, parseErr);
        }
      }
    } catch (error: any) {
      if (error?.name === "AbortError" || resumeAbort.signal.aborted) {
        streamAborted = true;
      }
      if (options.getLiveWriterToken() !== resumeToken) {
        // 已被切会话或新写入方接管：静默取消事件泵，不得写脏旧消息。
        permissionEventPump.cancel();
      } else {
        // 同外部执行恢复：先落盘缓冲，再写失败提示，避免「半段正文 + 提示 + 剩下那截正文」
        permissionEventPump.flush();
        if (error?.name === "AbortError") {
          finalizeAllPendingStreamLogs(msg, Date.now(), "interrupted");
          if (!options.isEmbedUnmounted()) {
            msg.content += "\n[已终止工具确认流]";
          }
        } else {
          pending.status = "error";
          msg.content += `\n[工具确认失败: ${error.message || "Unknown error"}]`;
        }
      }
    } finally {
      if (options.getAbortController() === resumeAbort) {
        options.setAbortController(null);
      }
      pending.isSubmitting = false;
      const aborted = streamAborted || resumeAbort.signal.aborted;
      if (aborted) {
        // 用户已主动停止生成或流被中止：清空子智能体续聊指令，禁止在 finally 里自动重启任务。
        pending.resumeDirective = undefined;
      }
      // 与外部执行恢复同理：不在这里 finishRecoveredTurn，收尾交给落库终态同步。
      if (options.getLiveWriterToken() === resumeToken) {
        if (!options.isEmbedUnmounted()) {
          permissionEventPump.flush();
        } else {
          permissionEventPump.cancel();
        }
        const resumeDirective = aborted ? undefined : pending.resumeDirective;
        const hasSubagentHandoff = Boolean(resumeDirective && !pending.discarded);
        // 子智能体授权交接：在清空本流锁态前先立起交接锁，确保到 dispatchResumeDirective
        // 真正接棒发起续聊之间输入框零空窗、绝不提前释放或弹回焦点。
        if (hasSubagentHandoff) {
          options.subagentHandoffPending.value = true;
        }
        options.setStreamInFlight(false);
        // 主动中止时不再把 isProcessing 翻回 true（输入框仍由 pendingPermissionLocking 锁定）。
        options.isProcessing.value = Boolean(
          !aborted && (
            msg.pendingPermission?.status === "pending" ||
              msg.pendingExternalExecution?.status === "pending"
          )
        );
        msg.isThinking = false;
        options.clearStallTimer();
        options.clearStalePendingTimer();
        options.showStalledPrompt.value = false;
        options.clearThoughtTimer();
        // 同上：此前这里只排除了 permission，漏掉 external 会把仍在等待外部执行的
        // 挂起行误标成 success；也没有处理 processTimeline。统一交给同一入口。
        finalizeAllPendingStreamLogs(
          msg,
          Date.now(),
          (msg as any).status === "error" ? "error" : "success"
        );
        options.scrollToBottom();
        // 子智能体的权限确认：授权已在后端落库，这里把续聊指令发回父会话，父专家才会
        // 用 sub_agent_call(resume=True) 让子智能体接着跑完。指令发完即清空——不清空的话
        // 任何一次重渲染都会再发一遍，等于无限续聊。
        if (resumeDirective && !pending.discarded) {
          pending.resumeDirective = undefined;
          void options.dispatchResumeDirective(msg, resumeDirective);
        } else {
          if (!options.isEmbedUnmounted()) {
            options.nudgeRunStatusConvergence();
          }
          nextTick(() => {
            if (!options.isMobile.value) options.focusChatInput();
          });
        }
      } else {
        // 已被恢复流接管：本流不能再写消息，但必须取消泵里尚未触发的定时器/帧回调，
        // 否则残留回调会在新写入方接管后继续 dispatch 旧流的事件。
        permissionEventPump.cancel();
      }
    }
  };

  /** 撤销「本会话总是允许」：撤销后该工具在会话内重新逐次确认。 */
  const revokeSessionPermission = async (msg: Message) => {
    const pending = msg.pendingPermission;
    // 子智能体的授权写在 `父会话::sub::子代理` 上，后端已在回执里带回该作用域。
    // 沿用主会话 ID 会删一条不存在的记录，界面显示撤销成功而授权其实还在。
    const conversation = String(
      pending?.sessionGrantScope || options.conversationId.value || ""
    ).trim();
    const toolName = String(pending?.tool_call?.name || "").trim();
    if (!pending || !toolName) return;
    if (!conversation) {
      msg.content += "\n[撤销会话授权失败: 当前会话尚未建立，无法定位授权记录]";
      return;
    }
    try {
      const requestAuthEpoch = getAuthEpoch();
      const response = await fetch(
        `/api/v1/chat/permissions/grants/${encodeURIComponent(conversation)}/${encodeURIComponent(toolName)}`,
        {
          method: "DELETE",
          headers: { ...(options.getAuthHeaders() || {}) },
          credentials: "include",
        }
      );
      broadcastFetchAuthExpired(
        response,
        requestAuthEpoch,
        `/api/v1/chat/permissions/grants/${encodeURIComponent(conversation)}/${encodeURIComponent(toolName)}`
      );
      if (!response.ok) throw new Error(await parseFetchErrorMessage(response));
      const payload = await response.json().catch(() => null);
      // 服务端没删到记录（已过期 / 键不匹配）时不能假装成功：卡片若翻成「已允许」，
      // 撤销入口又会消失，用户会以为撤销成功而授权其实还在。
      if (!payload?.data?.revoked) {
        throw new Error("服务端没有这条授权记录，可能已过期，请刷新后重试");
      }
      pending.status = "approved";
      pending.sessionGrantRevoked = true;
    } catch (error: any) {
      msg.content += `\n[撤销会话授权失败: ${error.message || "Unknown error"}]`;
    }
  };

  /**
   * 挂起确认卡片落到终态（放弃 / 过期）后的本地收尾。
   *
   * 这两条路径都**不发起恢复流**，所以事后没有任何东西会把锁态复位：唯一的解锁
   * watcher 挂在 `remoteRunActive` 上（见下方 watch），而它此刻早已是 false，
   * 再也不会触发。漏了这一步，`isProcessing` 会永久停在 true，`sendMessage` 一进来
   * 就被拦，用户只能刷新页面才能继续对话。
   */
  const settlePendingConfirmationLocally = (
    msg: Message,
    logStatus: "interrupted" | "error"
  ) => {
    const permissionRequestId = msg.pendingPermission?.permission_request_id || "";
    const permissionLogId = permissionRequestId ? `permission_${permissionRequestId}` : "";
    // 时间线里的挂起行同步收敛，否则卡片左侧的呼吸灯会一直亮着。
    for (const item of msg.processTimeline || []) {
      if (item.kind !== "log") continue;
      const isPermissionLog =
        item.category === "permission" ||
        (permissionLogId !== "" && String(item.id) === permissionLogId);
      if (isPermissionLog && item.status === "pending") item.status = logStatus;
    }
    for (const log of msg.logs || []) {
      if (log.id === permissionLogId && log.status === "pending") log.status = logStatus;
    }
    // 用与 sendMessage 同源的锁态重算，避免这边解了、那边还锁着。
    if (!options.getStreamInFlight()) {
      options.isProcessing.value = options.pendingPermissionLocking.value;
    }
  };

  /**
   * 「放弃本轮」：不执行这条命令，也不写任何会话授权。
   *
   * 纯粹的前端收尾——挂起快照留在服务端等 TTL 自然过期（不发请求就不会执行），
   * 卡片翻成终态、锁态随之解除，用户可以接着发别的指令。
   */
  const expirePendingPermission = (msg: Message) => {
    const pending = msg.pendingPermission;
    if (!pending || pending.status !== "pending") return;
    // 只用本地状态收尾：服务端快照本来就已过期，不再发请求。
    pending.status = "expired";
    pending.isSubmitting = false;
    settlePendingConfirmationLocally(msg, "error");
  };

  const discardPendingPermission = (msg: Message) => {
    const pending = msg.pendingPermission;
    if (!pending || pending.status !== "pending") return;
    pending.discarded = true;
    pending.status = "rejected";
    pending.isSubmitting = false;
    pending.expanded = false;
    settlePendingConfirmationLocally(msg, "interrupted");
  };

  return {
    applyPermissionStreamEvent,
    submitPendingExternalExecution,
    submitBusinessConfirmation,
    handleUserQuestionOptionAction,
    submitUserQuestion,
    confirmPendingPermission,
    revokeSessionPermission,
    settlePendingConfirmationLocally,
    expirePendingPermission,
    discardPendingPermission,
  };
}
