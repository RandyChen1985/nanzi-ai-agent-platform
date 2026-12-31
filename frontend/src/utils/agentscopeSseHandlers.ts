import type { BusinessConfirmationState } from "./businessConfirmation";
import {
  markOtherBusinessConfirmationsStale,
  parseBusinessConfirmationEvent,
  shouldSuppressBusinessConfirmation,
} from "./businessConfirmation";
import {
  markOtherUserQuestionsStale,
  parseUserQuestionEvent,
  type UserQuestionState,
} from "./userQuestion";
import {
  applyTimelineLogProgress,
  appendTimelineNarrationDelta,
  appendProcessNarrationText,
  appendTimelineReasoningDelta,
  commitTimelineNarration,
  discardPendingTimelineNarration,
  finishTimelineReasoning,
  NON_LIVE_TIMER_CATEGORIES,
  normalizeProcessNarrationText,
  promoteTimelineNarration,
  settlePendingTimelineSteps,
  timelineHasPending,
  upsertTimelineLog,
  upsertTimelineTodo,
  type ProcessTimelineItem,
} from "./processTimeline";
import {
  normalizeSubagentTraceMeta,
  type SubagentTraceMeta,
} from "./subagentTrace";
import { getAuthEpoch } from "./authSessionEvents";
import { handleFetchAuthExpiredResponse } from "./authRecovery";

/**
 * AgentScope 运行时 SSE 事件处理（permission / external / observability）
 * EmbedChat 与 AgentDebug 共用。
 */

export interface PendingToolPermission {
  permission_request_id: string;
  reply_id?: string;
  id?: string;
  title: string;
  details: string;
  tool_call?: {
    id?: string;
    name?: string;
    args?: Record<string, unknown>;
  };
  status: "pending" | "approved" | "approved_session" | "rejected" | "expired" | "error";
  /**
   * 后端 `PENDING_CONFIRMATION_TTL_SECONDS` 对应的**绝对**秒级过期时间戳。
   *
   * ToolPermissionCard 靠它算倒计时并 emit("expire")。这两个字段此前没有从 SSE
   * 事件里抄过来，导致 `expiresAt` 恒为 0、`isExpired` 恒为 false——「10 分钟自动
   * 失效」在界面上完全不存在：后端快照早已被 TTL 销毁，卡片还显示「待确认」、
   * 按钮仍可点，点下去只会拿到一个「请求不存在」的错误。
   */
  expires_at?: number;
  expires_in_seconds?: number;
  isSubmitting?: boolean;
  expanded?: boolean;
  /** 后端判定该工具可以提供「本会话总是允许」选项。 */
  supports_session_grant?: boolean;
  /**
   * 这条确认在哪些审批模式下本来就不会弹（如普通 ASK 是 ["allow","unattended"]，
   * 删除保护 / 浏览器 guarded 只有 ["unattended"]）。生成中切换到其中任意一档后，
   * 前端据此自动确认已挂起的卡片；空数组表示不能自动放行（例如不可解析目标的删除）。
   */
  auto_confirm_modes?: string[];
  /** 用户已点过「撤销本会话授权」：卡片据此给一句明确回执。 */
  sessionGrantRevoked?: boolean;
  /**
   * 这条「本会话总是允许」写在了哪个作用域上。
   *
   * 子智能体授权落在 `父会话::sub::子代理`，撤销时必须用这个键——沿用主会话 ID
   * 会删除一个根本不存在的记录，界面却显示撤销成功，用户以为授权已经收回。
   */
  sessionGrantScope?: string;
  /** 用户主动「放弃本轮」：命令没有执行，卡片显示放弃回执而不是「已拒绝」。 */
  discarded?: boolean;
  /**
   * 这条确认来自子智能体：卡片要写清是哪个子代理在请求授权，
   * 因为授权对象是「父会话 + 该子代理」，用户得知道自己在放行谁。
   */
  subagent?: {
    display_name?: string;
    run_id?: string;
  };
  /** 确认后要发回父会话的续聊指令（子智能体场景）。 */
  resumeDirective?: string;
}

export interface PendingExternalExecution {
  external_execution_request_id: string;
  reply_id?: string;
  id?: string;
  title: string;
  details: string;
  tool_call?: {
    id?: string;
    name?: string;
    args?: Record<string, unknown>;
  };
  status: "pending" | "completed" | "error";
  isSubmitting?: boolean;
  outputDraft?: string;
  expanded?: boolean;
}

export interface ToolResultDataBlock {
  block_id?: string;
  media_type?: string;
  data?: unknown;
  url?: string | null;
}

export interface GroundingBlockedAction {
  id: string;
  label: string;
  style: "primary" | "secondary";
  kind: "grounding_retry" | "grounding_method" | "send_message" | "switch_agent" | "upload_file";
  payload?: Record<string, unknown>;
}

export interface GroundingBlockedPayload {
  title: string;
  message: string;
  details?: string;
  required_evidence_types: string[];
  retry_query: string;
  actions: GroundingBlockedAction[];
  fallback_content?: string;
}

export interface AgentStreamLog {
  id: string | number;
  title: string;
  details: string;
  // 与 ProcessTimelineStatus 对齐：流被用户中止时挂起行以 "interrupted" 落定
  // （见 finalizeAllPendingStreamLogs 的 settleStatus），少这一支会写不进去。
  status: "pending" | "success" | "error" | "warning" | "interrupted";
  error_reason?: string;
  isExpanded?: boolean;
  category?: string;
  tool_name?: string;
  /** 工具入参展示文本（Bash 即命令原文），与 details（输出）独立。 */
  tool_args?: string;
  file_metadata?: import("./processTimeline").FileToolMetadata;
  resolution_status?: "disabled" | "missing" | "filtered";
  execution_time_ms?: number | null;
  elapsed_time_ms?: number | null;
  started_at?: number | null;
  /**
   * 这条调用自己的生效超时（秒）。落定阈值与卡片上的 `/180s` 都读它，
   * 避免「分母 180、实际等 600」的两套口径。
   */
  timeout_seconds?: number | null;
  /** 远端 MCP 工具上报的进度快照（瞬态，不进入历史记录）。 */
  progress?: number | null;
  total?: number | null;
  progressMessage?: string | null;
  isRouter?: boolean;
  subagent?: SubagentTraceMeta;
}

import type { MessageImageUsage } from "./tokenFormat";

export interface AgentStreamMessage {
  trace_id?: string;
  agentMaxToolcallTimeoutSeconds?: number;
  content: string;
  reasoningContent?: string;
  citations?: unknown[];
  logs?: AgentStreamLog[];
  isThinking?: boolean;
  isThoughtExpanded?: boolean;
  isReasoningExpanded?: boolean;
  processNarration?: string;
  processNarrationPending?: string;
  isProcessNarrationExpanded?: boolean;
  processTimeline?: ProcessTimelineItem[];
  agentName?: string;
  agentDisplayName?: string;
  fallbackNotice?: string;
  turnType?: string;
  prompt_tokens?: number;
  completion_tokens?: number;
  /** 本条消息里图像工具的累计消耗；不进 total_tokens，见 MessageImageUsage 的说明 */
  image_usage?: MessageImageUsage;
  pendingPermission?: PendingToolPermission;
  pendingExternalExecution?: PendingExternalExecution;
  toolResultData?: Record<string, ToolResultDataBlock[]>;
  groundingBlocked?: GroundingBlockedPayload;
  businessConfirmation?: BusinessConfirmationState;
  userQuestion?: UserQuestionState;
}

export type AddStreamLogFn<T extends AgentStreamMessage = AgentStreamMessage> = (
  msg: T,
  data: Record<string, unknown>,
) => void;

/**
 * 主轮次 trace_id 形如 UUID；子智能体/嵌套委派用的是 `subagent_*` 这类非 UUID 串。
 * 只有这种形状差异能可靠区分「本轮编排」与「某一步委派」。
 */
const MAIN_TRACE_ID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function applyStreamTraceId<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, any>,
): boolean {
  // 顶层字段优先：嵌套事件把 trace_id 放在 data.data 里，它属于子智能体。
  const incoming = String(data?.trace_id || data?.data?.trace_id || "").trim();
  if (!incoming) return false;
  const current = String(msg.trace_id || "").trim();
  // 主轮次 trace 已经确定时，任何非 UUID 的「子代理 trace」都不能覆盖它：
  // 覆盖后产物归集、断线重放、取消都对不上真正的那一轮，整条链路的 trace 断言失效。
  if (MAIN_TRACE_ID_PATTERN.test(current) && !MAIN_TRACE_ID_PATTERN.test(incoming)) {
    return false;
  }
  msg.trace_id = incoming as T["trace_id"];
  return true;
}

export function mergeStreamCitations<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, any>,
): boolean {
  // Preserve the original page semantics: a citation event is always consumed
  // here (even when its payload is malformed), so it never falls through to the
  // downstream answer/content branch.
  if (data.type !== "citation") return false;
  if (!Array.isArray(data.data)) return true;

  const citations = [...(msg.citations || [])] as Array<Record<string, any>>;
  data.data.forEach((candidate: Record<string, any>) => {
    const exists = citations.some((current) =>
      current.chunk_id === candidate.chunk_id ||
      (current.content === candidate.content && current.doc_name === candidate.doc_name)
    );
    if (!exists) citations.push(candidate);
  });
  msg.citations = citations;
  return true;
}

export const formatPermissionStatus = (status: PendingToolPermission["status"]) => {
  const labels: Record<PendingToolPermission["status"], string> = {
    pending: "待确认",
    approved: "已允许",
    approved_session: "已允许（本会话）",
    rejected: "已拒绝",
    expired: "已过期",
    error: "错误",
  };
  return labels[status] || status;
};

export const formatExternalExecutionStatus = (status: PendingExternalExecution["status"]) => {
  const labels: Record<PendingExternalExecution["status"], string> = {
    pending: "待执行",
    completed: "已完成",
    error: "错误",
  };
  return labels[status] || status;
};

export function handlePermissionRequired<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
) {
  const requestId = String(data.permission_request_id || "");
  msg.pendingPermission = {
    permission_request_id: requestId,
    reply_id: data.reply_id as string | undefined,
    id: data.id as string | undefined,
    title: String(data.title || "工具调用确认"),
    details: String(data.details || ""),
    tool_call: data.tool_call as PendingToolPermission["tool_call"],
    status: "pending",
    expanded: true,
    supports_session_grant: Boolean(data.supports_session_grant),
    auto_confirm_modes: Array.isArray(data.auto_confirm_modes)
      ? (data.auto_confirm_modes as unknown[]).map((item) => String(item))
      : [],
    subagent: data.subagent as PendingToolPermission["subagent"],
    // 必须从事件里抄过来（后端 event_stream 已经在发）：漏抄就等于关掉了整块过期逻辑。
    expires_at: typeof data.expires_at === "number" ? data.expires_at : undefined,
    expires_in_seconds:
      typeof data.expires_in_seconds === "number" ? data.expires_in_seconds : undefined,
  };
  msg.isThinking = false;
  const subagentLabel = String(
    (data.subagent as { display_name?: string } | undefined)?.display_name || "",
  );
  addLog(msg, {
    id: `permission_${requestId}`,
    title: subagentLabel
      ? `[${subagentLabel}] ${String(data.title || "工具调用需要确认")}`
      : String(data.title || "工具调用需要确认"),
    details: String(data.details || ""),
    status: "pending",
    category: "permission",
  });
}

export function handleExternalExecutionRequired<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
) {
  const requestId = String(
    data.external_execution_request_id || data.permission_request_id || "",
  );
  msg.pendingExternalExecution = {
    external_execution_request_id: requestId,
    reply_id: data.reply_id as string | undefined,
    id: data.id as string | undefined,
    title: String(data.title || "外部工具执行"),
    details: String(data.details || ""),
    tool_call: data.tool_call as PendingExternalExecution["tool_call"],
    status: "pending",
    outputDraft: "",
    expanded: true,
  };
  msg.isThinking = false;
  addLog(msg, {
    id: `external_${requestId}`,
    title: String(data.title || "需要客户端执行工具"),
    details: String(data.details || ""),
    status: "pending",
    category: "external",
  });
}

export function handleToolResultData(msg: AgentStreamMessage, data: Record<string, unknown>) {
  const toolCallId = String(data.tool_call_id || "");
  if (!toolCallId) return;
  if (!msg.toolResultData) msg.toolResultData = {};
  const block: ToolResultDataBlock = {
    block_id: data.block_id as string | undefined,
    media_type: data.media_type as string | undefined,
    data: data.data,
    url: (data.url as string | null | undefined) ?? null,
  };
  const existing = msg.toolResultData[toolCallId] || [];
  msg.toolResultData[toolCallId] = [...existing, block];

  const logs = msg.logs || [];
  const toolLog = logs.find((log) => log.id === toolCallId);
  const preview = JSON.stringify(block.data ?? block.url ?? block.media_type ?? "", null, 2);
  const suffix = `\n\n[结构化数据 ${block.media_type || "block"}]\n${preview.slice(0, 1200)}`;
  if (toolLog) {
    toolLog.details = `${toolLog.details || ""}${suffix}`.trim();
    upsertTimelineLog(msg, {
      id: toolCallId,
      title: toolLog.title,
      details: toolLog.details,
      status: toolLog.status,
      category: toolLog.category,
      execution_time_ms: toolLog.execution_time_ms,
      started_at: toolLog.started_at,
    });
  }
}

/** 取最近一条仍为 pending 的同类步骤 log（ReAct 多轮 model call 按栈闭合） */
export function findLastPendingStreamLog(
  msg: AgentStreamMessage,
  category: string,
): AgentStreamLog | undefined {
  const logs = msg.logs || [];
  for (let i = logs.length - 1; i >= 0; i -= 1) {
    const log = logs[i];
    if (log?.status === "pending" && log.category === category) {
      return log;
    }
  }
  return undefined;
}

export function findPendingAgentReplyLog(
  msg: AgentStreamMessage,
  replyId: string,
): AgentStreamLog | undefined {
  const targetId = `agent_reply_${replyId}`;
  return (msg.logs || []).find(
    (log) =>
      log.status === "pending" &&
      log.category === "agent" &&
      String(log.id) === targetId,
  );
}

/** 根据 started_at 或显式耗时推算步骤毫秒耗时 */
export function resolveStreamLogDurationMs(
  log: Partial<AgentStreamLog>,
  explicitMs?: number | null,
  now = Date.now(),
): number | undefined {
  if (explicitMs !== undefined && explicitMs !== null && explicitMs > 0) {
    return explicitMs;
  }
  if (
    log.execution_time_ms !== undefined &&
    log.execution_time_ms !== null &&
    log.execution_time_ms > 0
  ) {
    return log.execution_time_ms;
  }
  if (log.started_at) {
    return Math.max(1, now - log.started_at);
  }
  return undefined;
}

/** 新的同类步骤开始前，收尾仍挂起的旧步骤并冻结耗时 */
export function finalizePendingStreamLogs(
  msg: AgentStreamMessage,
  category: string,
  now = Date.now(),
) {
  for (const log of msg.logs || []) {
    if (log.status !== "pending" || log.category !== category) continue;
    log.status = "success";
    const durationMs = resolveStreamLogDurationMs(log, undefined, now);
    if (durationMs !== undefined) {
      log.execution_time_ms = durationMs;
    }
  }
}

/** 仅最后一条挂起步骤展示实时计时，避免历史 pending 泄漏导致秒表一直跑 */
export function isLiveThoughtStepTimer(
  log: AgentStreamLog,
  allLogs: AgentStreamLog[] | undefined,
): boolean {
  if (log.status !== "pending" || !log.started_at) return false;
  if (log.category && NON_LIVE_TIMER_CATEGORIES.has(log.category)) return false;
  const logs = allLogs || [];
  for (let i = logs.length - 1; i >= 0; i -= 1) {
    const item = logs[i];
    if (!item) continue;
    if (item.status !== "pending") continue;
    if (item.category && NON_LIVE_TIMER_CATEGORIES.has(item.category)) continue;
    return item === log;
  }
  return false;
}

/** 流结束时收尾所有挂起步骤（权限/外部执行除外） */
export function finalizeAllPendingStreamLogs(
  msg: AgentStreamMessage,
  now = Date.now(),
  settleStatus: "success" | "interrupted" | "error" = "success",
) {
  // 流异常结束/用户中止时，最后一小段旁白可能还停在合帧缓冲里；收尾前先落盘。
  flushTimelineNarrationDelta(msg);
  for (const log of msg.logs || []) {
    if (log.status !== "pending") continue;
    if (log.category && NON_LIVE_TIMER_CATEGORIES.has(log.category)) continue;
    log.status = settleStatus;
    const durationMs = resolveStreamLogDurationMs(log, undefined, now);
    if (durationMs !== undefined) {
      log.execution_time_ms = durationMs;
    }
  }
  // `msg.logs` 只是时间线的一个子集：深度思考、过程旁白以及「快照还原后 logs 为空」
  // 的消息，挂起节点只存在于 processTimeline。不在这里一并落定，停止生成/网络中断
  // 后呼吸灯（timelineHasPending 恒 true）与思考流式光标会永久闪烁。
  settlePendingTimelineSteps(msg.processTimeline, settleStatus);
  // 推理项还要补一个 execution_time_ms，否则冻结后显示 0ms。
  finishTimelineReasoning(msg);
}

const STALE_PENDING_CATEGORIES = new Set(["model", "agent", "tool", "sql", "knowledge", "default"]);

export const DEFAULT_AGENT_MAX_TOOLCALL_TIMEOUT_SECONDS = 180;

export function resolveAgentMaxToolcallTimeoutMs(
  msg: AgentStreamMessage,
  fallbackMs = DEFAULT_AGENT_MAX_TOOLCALL_TIMEOUT_SECONDS * 1000,
): number {
  const seconds = Number(msg.agentMaxToolcallTimeoutSeconds);
  return Number.isFinite(seconds) && seconds > 0 ? seconds * 1000 : fallbackMs;
}

/** 长时间无响应的挂起步骤标为失败，避免一直显示「进行中」 */
export function markStalePendingStreamLogs(
  msg: AgentStreamMessage,
  now = Date.now(),
  staleMs?: number,
): boolean {
  const effectiveStaleMs =
    staleMs !== undefined && Number.isFinite(staleMs) && staleMs > 0
      ? staleMs
      : resolveAgentMaxToolcallTimeoutMs(msg);
  let changed = false;
  const markStale = (log: AgentStreamLog) => {
    if (log.status !== "pending") return;
    if (log.category && NON_LIVE_TIMER_CATEGORIES.has(log.category)) return;
    if (log.category && !STALE_PENDING_CATEGORIES.has(log.category)) return;
    // 单条调用自己的超时优先：卡片上写的是 `/180s`，落定阈值就必须是 180s，
    // 不能因为本轮 run_config 的全局值更大就一直等（反之亦然）。
    const ownSeconds = Number(log.timeout_seconds);
    const logStaleMs =
      Number.isFinite(ownSeconds) && ownSeconds > 0
        ? ownSeconds * 1000
        : effectiveStaleMs;
    if (!log.started_at || now - log.started_at < logStaleMs) return;
    log.status = "error";
    const durationMs = resolveStreamLogDurationMs(log, undefined, now);
    if (durationMs !== undefined) {
      log.execution_time_ms = durationMs;
    }
    const staleSeconds = Math.max(1, Math.round(logStaleMs / 1000));
    const suffix = `（超过 ${staleSeconds} 秒无响应，可能模型或工具调用超时）`;
    log.details = log.details ? `${log.details}\n${suffix}` : suffix;
    changed = true;
  };
  for (const log of msg.logs || []) {
    markStale(log);
  }
  // 快照还原的消息 `logs` 是空的，挂起工具行只存在于 processTimeline：不同步标记，
  // 那些行会永远是「进行中」，500ms 秒表在组件存活期间一直空转。
  const walkTimeline = (list: ProcessTimelineItem[] | undefined) => {
    for (const item of list || []) {
      if (!item) continue;
      if (item.kind === "log") markStale(item as unknown as AgentStreamLog);
      walkTimeline((item as { children?: ProcessTimelineItem[] }).children);
    }
  };
  walkTimeline(msg.processTimeline);
  return changed;
}

export function handleModelCallEvent<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
) {
  const phase = String(data.phase || "");
  const replyId = String(data.reply_id || `model_${Date.now()}`);
  if (phase === "start") {
    finalizePendingStreamLogs(msg, "model");
    const seq = (msg.logs || []).filter((log) => log.category === "model").length;
    addLog(msg, {
      id: `model_call_${replyId}_${seq}`,
      title: `模型调用: ${data.model_name || "unknown"}`,
      details: "等待模型响应...",
      status: "pending",
      category: "model",
    });
    return;
  }
  if (phase === "end") {
    const inputTokens = Number(data.input_tokens || 0);
    const outputTokens = Number(data.output_tokens || 0);
    if (inputTokens > 0) msg.prompt_tokens = (msg.prompt_tokens || 0) + inputTokens;
    if (outputTokens > 0) msg.completion_tokens = (msg.completion_tokens || 0) + outputTokens;
    const duration = Number(data.duration_ms || 0);
    const pending = findLastPendingStreamLog(msg, "model");
    const modelName = String(data.model_name || "").trim();
    addLog(msg, {
      id: pending?.id ?? `model_call_${replyId}_orphan`,
      title: pending?.title || (modelName ? `模型调用: ${modelName}` : "模型调用完成"),
      details: `输入 ${inputTokens} / 输出 ${outputTokens} tokens，耗时 ${duration.toFixed(0)} ms`,
      status: "success",
      category: "model",
      execution_time_ms: duration,
    });
  }
}

export function handleModelFallbackEvent<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
): void {
  const primaryModel = String(data.primary_model || "unknown");
  const fallbackModel = String(data.fallback_model || "unknown");
  const reason = String(data.reason || "").trim();
  const reasonText = reason || "调用失败";
  const notice = String(
    data.content ||
      `> ⚠️ 主模型 \`${primaryModel}\` ${reasonText}，本次回答由 fallback 模型 \`${fallbackModel}\` 生成。\n\n`,
  );
  if (!notice || msg.fallbackNotice === notice.trim()) return;

  const normalizedNotice = notice.endsWith("\n\n") ? notice : `${notice}\n\n`;
  msg.fallbackNotice = notice.trim();
  if (!String(msg.content || "").startsWith(msg.fallbackNotice)) {
    msg.content = msg.content ? `${normalizedNotice}${msg.content}` : normalizedNotice;
  }
  addLog(msg, {
    id: `model_fallback_${fallbackModel}`,
    title: "⚠️ 已切换 fallback 模型",
    details: `主模型 ${primaryModel} ${reasonText}，当前回答由 fallback 模型 ${fallbackModel} 生成。`,
    status: "warning",
    category: "model",
  });
}

export function handleAgentReplyEvent<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
) {
  const phase = String(data.phase || "");
  const replyId = String(data.reply_id || `reply_${Date.now()}`);
  if (phase === "start") {
    finalizePendingStreamLogs(msg, "agent");
    addLog(msg, {
      id: `agent_reply_${replyId}`,
      title: "Agent 回复开始",
      details: data.agent_name ? `Agent: ${data.agent_name}` : "",
      status: "pending",
      category: "agent",
    });
    return;
  }
  const pending =
    findPendingAgentReplyLog(msg, replyId) ?? findLastPendingStreamLog(msg, "agent");
  const execution_time_ms = resolveStreamLogDurationMs(
    pending || {},
    Number(data.duration_ms || 0) || undefined,
  );
  addLog(msg, {
    id: pending?.id ?? `agent_reply_${replyId}`,
    title: "Agent 回复结束",
    details: pending?.details || "",
    status: "success",
    category: "agent",
    execution_time_ms,
  });
}

export function handleContextCompression<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
) {
  addLog(msg, {
    id: `context_compression_${Date.now()}`,
    title: String(data.title || "上下文已压缩"),
    details: String(data.details || ""),
    status: (data.status as AgentStreamLog["status"]) || "success",
    category: "context",
  });
}

export function handleContextUpdate<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
) {
  addLog(msg, {
    id: `context_update_${Date.now()}`,
    title: String(data.title || "Agent 状态已更新"),
    details: String(data.details || ""),
    status: (data.status as AgentStreamLog["status"]) || "success",
    category: "context",
  });
}

/**
 * F 项：链路 A（平台注入）的上下文摘录卡片。
 * 与 AgentScope 自带的 `context_compression`（`event_stream` 的 summary 观测噪声）彻底区分：
 * - 不同事件类型 `context_summarized` / `context_compression`；
 * - 不同 id 前缀 `context_summarized_` / `context_compression_`；
 * - 不同 category `context_summarized` / `context_compression`（前端 iconFor 为摘录卡渲染专属图标）；
 * - details 展示真正喂给 LLM 的摘录正文预览（`data.preview`），并标注来源与丢弃/保留条数。
 * 该卡片描述的是真实承载跨轮连续性的摘录，而非空卡观测。
 */
export function handleContextSummarized<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
) {
  // pre-route 的压缩是中间态：它只为让路由阶段拿到不超窗的上下文，窗口随后会被
  // resolved_model 阶段按目标模型的真实窗口重算（后者必然包含前者的窗口），因此
  // 它永远不会是最终状态。渲染它会让同一轮多出一张立刻被修正的卡，且与"压缩次数"
  // 对不上。记录仍在后端保留用于排障，这里只是不为它出卡。
  if (String(data.stage || "") === "pre_route") {
    return;
  }
  const origin = String(data.origin || "");
  const originLabel =
    origin === "llm" ? "（模型语义摘要）" : origin === "deterministic" ? "（规则拼装摘要）" : "";
  const dropped = data.dropped != null ? Number(data.dropped) : 0;
  const kept = data.kept != null ? Number(data.kept) : 0;
  const preview = String(data.preview || data.details || "");
  const tokenUsed = data.token_used != null ? Number(data.token_used) : 0;
  const tokenBudget = data.history_budget != null
    ? Number(data.history_budget)
    : data.token_budget != null
      ? Number(data.token_budget)
      : 0;
  const physicalWindow = data.physical_window != null ? Number(data.physical_window) : 0;
  const completionReserve = data.completion_reserve_tokens != null
    ? Number(data.completion_reserve_tokens)
    : 0;
  const requestInputBudget = data.request_input_budget != null
    ? Number(data.request_input_budget)
    : 0;
  const detailLines: string[] = [];
  if (preview) detailLines.push(preview);
  if (dropped > 0) {
    detailLines.push(`本次压缩丢弃 ${dropped} 条，保留 ${kept} 条${originLabel}。`);
  }
  if (tokenBudget > 0) {
    const pct = Math.min(100, Math.round((tokenUsed / tokenBudget) * 100));
    const windowLabel = physicalWindow > 0
      ? `，模型物理窗口 ${physicalWindow.toLocaleString()} token`
      : "";
    detailLines.push(`压缩前历史预算使用率约 ${pct}%（${tokenUsed.toLocaleString()} / ${tokenBudget.toLocaleString()} 历史预算 token${windowLabel}）。`);
  }
  if (completionReserve > 0) {
    const inputLabel = requestInputBudget > 0
      ? `，请求输入上限 ${requestInputBudget.toLocaleString()} token`
      : "";
    detailLines.push(`已为单次输出预留 ${completionReserve.toLocaleString()} token${inputLabel}。`);
  }
  addLog(msg, {
    id: `context_summarized_${Date.now()}`,
    title: String(data.title || "对话上下文已压缩（平台摘录）"),
    details: detailLines.join("\n"),
    status: (data.status as AgentStreamLog["status"]) || "success",
    category: "context_summarized",
  });
}

export function handleBusinessConfirmation<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
  allMessages?: Array<{ role?: string; content?: string; businessConfirmation?: BusinessConfirmationState }>,
) {
  const parsed = parseBusinessConfirmationEvent(data);
  if (!parsed) return;
  if (shouldSuppressBusinessConfirmation(allMessages)) {
    addLog(msg, {
      id: `business_confirmation_suppressed_${parsed.confirmation_id}`,
      title: "已拦截业务确认卡",
      details: "用户刚取消确认，本轮禁止再次弹出确认卡。",
      status: "warning",
      category: "business_confirmation",
    });
    return;
  }
  if (allMessages) {
    markOtherBusinessConfirmationsStale(allMessages, parsed.confirmation_id);
  }
  msg.businessConfirmation = parsed;
  addLog(msg, {
    id: `business_confirmation_${parsed.confirmation_id}`,
    title: "业务数据确认",
    details: parsed.title,
    status: "pending",
    category: "business_confirmation",
  });
}

export function handleUserQuestion<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
  allMessages?: Array<{ role?: string; content?: string; userQuestion?: UserQuestionState }>,
) {
  const parsed = parseUserQuestionEvent(data);
  if (!parsed) return;
  if (allMessages) markOtherUserQuestionsStale(allMessages, parsed.question_id);
  msg.userQuestion = parsed;
  addLog(msg, {
    id: `user_question_${parsed.question_id}`,
    title: "需要用户回答",
    details: parsed.question,
    status: "pending",
    category: "user_question",
  });
}

export function collapseSecondaryFoldsOnBody<T extends AgentStreamMessage>(msg: T): void {
  msg.isProcessNarrationExpanded = false;
  msg.isReasoningExpanded = false;
  if (!timelineHasPending(msg.processTimeline)) {
    msg.isThoughtExpanded = false;
  }
}

export function assistantBodyHasStarted<T extends AgentStreamMessage>(msg: T): boolean {
  return Boolean(msg.content);
}

const DUPLICATE_BODY_GUARD_CHARS = 32;

function compactAssistantBody(text: string): string {
  return (text || "").replace(/\s+/g, "");
}

function visibleSuffixAfterWhitespacePrefix(prefix: string, text: string): string | null {
  let i = 0;
  let j = 0;
  const isWs = (ch: string) => /\s/.test(ch);
  while (i < prefix.length && j < text.length) {
    while (i < prefix.length && isWs(prefix.charAt(i))) i += 1;
    while (j < text.length && isWs(text.charAt(j))) j += 1;
    if (i >= prefix.length || j >= text.length) break;
    if (prefix.charAt(i) !== text.charAt(j)) return null;
    i += 1;
    j += 1;
  }
  while (i < prefix.length && isWs(prefix.charAt(i))) i += 1;
  if (i < prefix.length) return null;
  return text.slice(j);
}

function narrationSourceId(data: Record<string, unknown>): string | undefined {
  const name = String(data.agent_name || "").trim();
  return name || undefined;
}

export function isDuplicateAssistantBodyDelta(existing: string, piece: string): boolean {
  if (!existing || !piece) return false;
  const existingCompact = compactAssistantBody(existing);
  const pieceCompact = compactAssistantBody(piece);
  if (!existingCompact || !pieceCompact) return false;
  if (pieceCompact.length >= DUPLICATE_BODY_GUARD_CHARS && existingCompact.includes(pieceCompact)) {
    return true;
  }
  if (existingCompact.length >= DUPLICATE_BODY_GUARD_CHARS && pieceCompact.includes(existingCompact)) {
    return visibleSuffixAfterWhitespacePrefix(existing, piece) == null;
  }
  return false;
}

export function appendAssistantBodyDelta<T extends AgentStreamMessage>(msg: T, piece: string): void {
  if (!piece) return;
  // 正文开始意味着旁白候选要被丢弃；先落盘合帧缓冲，保证「先写时间线、再丢弃」的顺序，
  // 否则缓冲里残留的旁白会在后续 commit 时被重新插成一条与正文重复的条目。
  flushTimelineNarrationDelta(msg);
  const existing = msg.content || "";
  if (existing) {
    const extra = visibleSuffixAfterWhitespacePrefix(existing, piece);
    if (extra !== null) {
      if (!extra.trim()) return;
      piece = extra;
    } else if (isDuplicateAssistantBodyDelta(existing, piece)) {
      return;
    }
  }
  if (!existing) {
    discardPendingTimelineNarration(msg);
    msg.processNarrationPending = "";
    collapseSecondaryFoldsOnBody(msg);
  }
  msg.content = `${existing}${piece}`;
}

export function syncProcessTimelineLog<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  category?: string,
): void {
  const id = data.id as string | number | undefined;
  if (id === undefined || id === null) return;
  upsertTimelineLog(msg, {
    id,
    parent_id: data.parent_id as string | number | undefined,
    title: data.title === undefined ? undefined : String(data.title),
    details: data.details === undefined ? undefined : String(data.details),
    status: data.status as "pending" | "success" | "error" | "warning" | undefined,
    error_reason: data.error_reason === undefined ? undefined : String(data.error_reason),
    category: category || (data.category ? String(data.category) : undefined),
    tool_name: data.tool_name === undefined ? undefined : String(data.tool_name),
    tool_args: data.tool_args === undefined ? undefined : String(data.tool_args),
    tool_summary:
      data.tool_summary === undefined ? undefined : String(data.tool_summary),
    model: data.model === undefined ? undefined : String(data.model),
    // 不能只判 undefined：Number(null) === 0 会把「未设置」显示成「温度 0」。
    temperature:
      data.temperature === undefined || data.temperature === null
        ? undefined
        : Number(data.temperature),
    tool_result_state: data.tool_result_state === undefined ? undefined : String(data.tool_result_state),
    // 事件序号：后端 journal 分配的会话维度单调递增值，执行明细按它稳定排序
    // （见 processTimeline.orderTimelineBySeq）。缺失时排序层保持原序。
    _seq: typeof data._seq === "number" ? data._seq : undefined,
    // 这条调用真实的超时（工具级可能把 180s 收紧成 10s）。这里是一层显式字段映射：
    // 漏一个字段，后端下发了也进不了时间线条目，界面只能退回版本级快照。
    timeout_seconds:
      data.timeout_seconds === undefined || data.timeout_seconds === null
        ? undefined
        : Number(data.timeout_seconds),
    file_metadata: data.file_metadata as import("./processTimeline").FileToolMetadata | undefined,
    resolution_status: data.resolution_status as "disabled" | "missing" | "filtered" | undefined,
    execution_time_ms:
      data.execution_time_ms === undefined ? undefined : Number(data.execution_time_ms),
    started_at: data.started_at === undefined ? undefined : Number(data.started_at),
    subagent: normalizeSubagentTraceMeta(data.subagent),
    // 子代理思考走日志通道，靠这个标记决定用 Markdown 渲染而不是当工具输出。
    reasoning: data.reasoning === true ? true : undefined,
    // 展示层是否截断 + 截断前真实字符数：显式映射，漏了前端就只能靠「日志预览已截断」
    // 这句文案兜底，字符数永远不显示，「查看完整输出」也说不清原文多长。
    details_truncated: data.details_truncated === true ? true : undefined,
    details_full_chars:
      data.details_full_chars === undefined || data.details_full_chars === null
        ? undefined
        : Number(data.details_full_chars),
  });

  // 图像工具的计量单独累加到消息上：消息的「用量」只统计 LLM token，
  // 图片这次调用的张数与上游 token 不进 total_tokens，但 tooltip 要看得到。
  accumulateImageUsage(msg, data.image_usage);
}

/**
 * 累加一次图像工具调用的消耗。
 *
 * 一条消息里可能生好几次图（多轮工具调用），所以是累加而不是覆盖。
 * 上游不返回 usage 时 tokens 保持 0，但张数照样要记——「生成了几张」本身就是成本线索。
 */
export function accumulateImageUsage<T extends AgentStreamMessage>(
  msg: T,
  raw: unknown,
): void {
  const usage = raw as
    | {
        requested_count?: number;
        succeeded_count?: number;
        size?: string;
        upstream_tokens?: { total_tokens?: number } | null;
      }
    | null
    | undefined;
  if (!usage || typeof usage !== "object") return;

  const succeeded = Number(usage.succeeded_count ?? 0);
  const requested = Number(usage.requested_count ?? succeeded);
  const prev = msg.image_usage ?? {
    calls: 0,
    images: 0,
    requested: 0,
    tokens: 0,
  };
  msg.image_usage = {
    calls: prev.calls + 1,
    images: prev.images + succeeded,
    requested: prev.requested + requested,
    tokens: prev.tokens + Number(usage.upstream_tokens?.total_tokens ?? 0),
    size: usage.size || prev.size,
  };
}

/**
 * 更新工具卡上的进度快照。
 *
 * 进度是瞬态装饰：只更新已经存在的卡片，事件乱序（进度先于 tool start 抵达）
 * 时直接丢弃——凭空建卡会留下没有标题、没有结果的幽灵步骤。
 */
export function syncProcessTimelineToolProgress<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
): void {
  const id = data.id as string | number | undefined;
  if (id === undefined || id === null) return;

  const progress = typeof data.progress === "number" ? data.progress : null;
  const total = typeof data.total === "number" ? data.total : null;
  const progressMessage =
    data.message === undefined || data.message === null ? null : String(data.message);

  const hitTimeline = applyTimelineLogProgress(
    msg,
    id,
    progress,
    total,
    progressMessage,
  );
  if (hitTimeline) return;

  // 旧会话/降级路径可能只有 msg.logs 没有 processTimeline，兜底同步一份。
  const log = (msg.logs || []).find((entry) => String(entry.id) === String(id));
  if (!log) return;
  log.progress = progress;
  log.total = total;
  log.progressMessage = progressMessage;
}

export function syncProcessTimelineTodo<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
): void {
  upsertTimelineTodo(msg, {
    todos: data.todos,
    title: data.title,
    settled: data.settled,
    settledStatus: data.settledStatus,
  });
}

/**
 * 旁白 delta 的合帧缓冲。
 *
 * 只有**委派**会走这条路径：主助手要等子代理，近 30 秒里以纯文本增量持续输出等待话术
 * （实测单轮 321 条），而直连时模型直接产正文，走的是 answer_delta，process_narration 为 0 条。
 * 每条 delta 原先都要「累加 pending 文本 + 遍历时间线定位节点 + 赋值触发响应式」两遍，
 * 合帧后按 100ms 聚合，321 次降到一个量级更小的常数次，且合并后的文本更长、
 * 一次性规范化反而更省。
 *
 * 用 WeakMap 挂在 msg 上而不是给它加字段：后者本身就是一次响应式写入。
 */
const narrationDeltaBuffer = new WeakMap<
  object,
  { at: number; buf: string; sourceId?: string; timer?: ReturnType<typeof setTimeout> | null }
>();

/** 把缓冲中的旁白增量刷进时间线（切阶段 / 提交 / 提升 / 尾帧定时器到期时都要先刷）。 */
export function flushTimelineNarrationDelta<T extends AgentStreamMessage>(msg: T): void {
  const state = narrationDeltaBuffer.get(msg);
  if (!state) return;
  if (state.timer != null) {
    clearTimeout(state.timer);
    state.timer = null;
  }
  if (!state.buf) return;
  const { buf, sourceId } = state;
  state.buf = "";
  state.at = Date.now();
  msg.processNarrationPending = appendProcessNarrationText(msg.processNarrationPending || "", buf);
  appendTimelineNarrationDelta(msg, buf, sourceId);
  if (!msg.content) msg.isProcessNarrationExpanded = true;
}

export function applyProcessNarrationEvent<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
): boolean {
  const eventType = String(data.type || "");
  const piece = String(data.content || "");
  const sourceId = narrationSourceId(data);
  if (eventType === "process_narration") {
    if (piece) {
      const state = narrationDeltaBuffer.get(msg) || { at: 0, buf: "", sourceId, timer: null };
      // 并行代理切换发言权时必须先把上一段落盘：缓冲只保存一个 sourceId，
      // 合并后整段文本会被挂到最后说话那个 agent 的节点上。
      if (state.buf && state.sourceId !== sourceId) {
        flushTimelineNarrationDelta(msg);
      }
      state.buf += piece;
      state.sourceId = sourceId;
      narrationDeltaBuffer.set(msg, state);
      if (Date.now() - state.at >= 100) {
        flushTimelineNarrationDelta(msg);
      } else if (state.timer == null) {
        const delay = Math.max(16, 100 - (Date.now() - state.at));
        state.timer = setTimeout(() => {
          state.timer = null;
          flushTimelineNarrationDelta(msg);
        }, delay);
        (state.timer as any)?.unref?.();
      }
    }
    return true;
  }
  if (eventType === "process_narration_commit") {
    flushTimelineNarrationDelta(msg);
    if (piece) {
      const normalizedPiece = normalizeProcessNarrationText(piece, true);
      const previous = normalizeProcessNarrationText(msg.processNarration || "", true);
      const gap = previous && !previous.endsWith("\n") ? "\n\n" : "";
      msg.processNarration = `${previous}${gap}${normalizedPiece}`;
      commitTimelineNarration(msg, normalizedPiece, sourceId);
    }
    msg.processNarrationPending = "";
    if (!msg.content) msg.isProcessNarrationExpanded = true;
    return true;
  }
  if (eventType === "process_narration_promote") {
    flushTimelineNarrationDelta(msg);
    if (piece) appendAssistantBodyDelta(msg, piece);
    promoteTimelineNarration(msg, piece, sourceId);
    msg.processNarrationPending = "";
    collapseSecondaryFoldsOnBody(msg);
    msg.isThinking = false;
    return true;
  }
  if (eventType === "retraction") {
    const replacement = String(data.content ?? "");
    msg.content =
      msg.fallbackNotice && !replacement.startsWith(msg.fallbackNotice)
        ? replacement
          ? `${msg.fallbackNotice}\n\n${replacement}`
          : msg.fallbackNotice
        : replacement;
    if (data.final === false) {
      msg.isThinking = true;
      msg.isProcessNarrationExpanded = true;
      msg.isThoughtExpanded = true;
    } else {
      msg.isThinking = false;
    }
    return true;
  }
  return false;
}

/** 主聊天流与 resume 流共用的 AgentScope 扩展事件分发 */
export function dispatchAgentscopeStreamEvent<T extends AgentStreamMessage>(
  msg: T,
  data: Record<string, unknown>,
  addLog: AddStreamLogFn<T>,
  allMessages?: Array<{
    role?: string;
    content?: string;
    businessConfirmation?: BusinessConfirmationState;
    userQuestion?: UserQuestionState;
  }>,
  onBashEnv?: (env: "host" | "docker" | "e2b" | "ssh" | "k8s") => void,
): boolean {
  const eventType = String(data.type || "");
  // 旁白合帧最多延迟 100ms；任何非旁白事件都可能往时间线里插新节点（工具、正文、思考），
  // 必须先落盘，否则旁白会被排到这些节点之后，顺序与真实发生顺序相反。
  if (eventType && eventType !== "process_narration") flushTimelineNarrationDelta(msg);
  switch (data.type) {
    case "run_config": {
      const seconds = Number(data.agent_max_toolcall_timeout);
      if (Number.isFinite(seconds) && seconds > 0) {
        msg.agentMaxToolcallTimeoutSeconds = seconds;
      }
      return true;
    }
    case "permission_required":
      handlePermissionRequired(msg, data, addLog);
      return true;
    case "external_execution_required":
      handleExternalExecutionRequired(msg, data, addLog);
      return true;
    case "business_confirmation":
      handleBusinessConfirmation(msg, data, addLog, allMessages);
      return true;
    case "user_question":
      handleUserQuestion(msg, data, addLog, allMessages);
      return true;
    case "external_execution_result":
      if (msg.pendingExternalExecution) {
        msg.pendingExternalExecution.status = data.status === "error" ? "error" : "completed";
        msg.pendingExternalExecution.expanded = false;
      }
      addLog(msg, {
        id: `external_result_${data.external_execution_request_id || Date.now()}`,
        title: data.status === "error" ? "外部执行失败" : "外部执行结果已提交",
        details: String(data.external_execution_request_id || ""),
        status: data.status === "error" ? "error" : "success",
        category: "external",
      });
      return true;
    case "permission_result": {
      const sessionGrant = data.session_grant as
        | { granted?: boolean; tool_name?: string; conversation_id?: string }
        | undefined;
      if (msg.pendingPermission) {
        if (data.status === "rejected") {
          msg.pendingPermission.status = "rejected";
        } else if (sessionGrant?.granted) {
          msg.pendingPermission.status = "approved_session";
        } else {
          msg.pendingPermission.status = "approved";
        }
        if (sessionGrant?.conversation_id) {
          // 撤销入口据此回到真正写入授权的作用域（子智能体是 `父会话::sub::子代理`）。
          msg.pendingPermission.sessionGrantScope = String(sessionGrant.conversation_id);
        }
        msg.pendingPermission.expanded = false;
        // 回执一到就解除卡片的提交态：后续还要跑完整个 Agent 轮次，流可能持续
        // 几十秒，若等到 finally 才复位，卡片会一直显示「正在提交确认…」。
        // 这里只影响卡片的视觉态，输入框仍由 isProcessing / pendingPermissionLocking 锁定。
        msg.pendingPermission.isSubmitting = false;
      }
      addLog(msg, {
        id: `permission_${data.permission_request_id}`,
        title:
          data.status === "rejected"
            ? "已拒绝工具调用"
            : sessionGrant?.granted
              ? "已允许工具调用（本会话）"
              : "已允许工具调用",
        details: `确认请求: ${data.permission_request_id}`,
        status: "success",
        category: "permission",
      });
      return true;
    }
    case "tool_progress":
      syncProcessTimelineToolProgress(msg, data);
      return true;
    case "tool_result_data":
      handleToolResultData(msg, data);
      return true;
    case "model_call":
      handleModelCallEvent(msg, data, addLog);
      return true;
    case "model_fallback":
      handleModelFallbackEvent(msg, data, addLog);
      return true;
    case "agent_reply":
      handleAgentReplyEvent(msg, data, addLog);
      return true;
    case "context_compression":
      handleContextCompression(msg, data, addLog);
      return true;
    case "context_summarized":
      handleContextSummarized(msg, data, addLog);
      return true;
    case "context_update":
      handleContextUpdate(msg, data, addLog);
      return true;
    case "history_persist_failed":
      // 后端重试后仍未写入 ai_agent_execution_history：run_status 早已按
      // persisting=true 发出，这里补一条可见告警，避免用户刷新后才发现本轮消失。
      addLog(msg, {
        id: `history_persist_failed_${data.trace_id || Date.now()}`,
        title: "本轮记录未保存",
        details: String(
          data.message || "服务端历史写入失败，刷新后可能看不到这条记录。",
        ),
        status: "warning",
        category: "system",
      });
      return true;
    case "grounding_blocked":
      msg.groundingBlocked = {
        title: String(data.title || "暂时无法验证事实"),
        message: String(data.message || "本次回答缺少可验证的事实来源。"),
        details: data.details ? String(data.details) : undefined,
        required_evidence_types: Array.isArray(data.required_evidence_types)
          ? data.required_evidence_types.map(String)
          : [],
        retry_query: String(data.retry_query || ""),
        actions: Array.isArray(data.actions)
          ? (data.actions as GroundingBlockedAction[])
          : [],
        fallback_content: data.fallback_content
          ? String(data.fallback_content)
          : undefined,
      };
      msg.isThinking = false;
      return true;
    case "thinking":
      if (data.phase === "start") msg.isThinking = true;
      if (data.phase === "end") {
        msg.isThinking = false;
        finishTimelineReasoning(msg);
      }
      if (data.status === "continuing" && !assistantBodyHasStarted(msg)) msg.isThinking = true;
      return true;
    case "todo_update":
      syncProcessTimelineTodo(msg, data);
      return true;
    case "reasoning_content": {
      const reasoningDelta = String(data.content || "");
      if (reasoningDelta) {
        msg.reasoningContent = `${msg.reasoningContent || ""}${reasoningDelta}`;
        appendTimelineReasoningDelta(msg, reasoningDelta);
        if (!assistantBodyHasStarted(msg)) msg.isReasoningExpanded = true;
      }
      return true;
    }
    case "answer_delta": {
      const piece = String(data.content || "");
      if (piece) {
        appendAssistantBodyDelta(msg, piece);
        msg.isThinking = false;
      }
      return true;
    }
    case "process_narration":
    case "process_narration_commit":
    case "process_narration_promote":
    case "retraction":
      return applyProcessNarrationEvent(msg, data);
    case "bash_env":
      if (onBashEnv) {
        const envVal = data.env;
        if (envVal === "docker" || envVal === "host" || envVal === "e2b" || envVal === "ssh" || envVal === "k8s") {
          onBashEnv(envVal);
        }
      }
      return true;
    default:
      return false;
  }
}

export async function resumeExternalExecutionStream(options: {
  requestId: string;
  toolCall?: PendingExternalExecution["tool_call"];
  output: string;
  headers?: Record<string, string>;
  credentials?: RequestCredentials;
  signal?: AbortSignal;
  onEvent: (data: Record<string, unknown>) => void;
}): Promise<void> {
  const toolCallId = options.toolCall?.id || `call_${Date.now()}`;
  const toolName = options.toolCall?.name || "external_tool";
  const requestUrl = `/api/v1/chat/external-executions/${options.requestId}/resume`;
  const requestAuthEpoch = getAuthEpoch();
  const response = await fetch(requestUrl, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    credentials: options.credentials,
    signal: options.signal,
    body: JSON.stringify({
      results: [
        {
          id: toolCallId,
          name: toolName,
          output: options.output,
          state: "success",
        },
      ],
    }),
  });
  handleFetchAuthExpiredResponse(response, requestAuthEpoch, requestUrl);
  if (!response.ok) {
    throw new Error(`外部执行恢复失败: HTTP ${response.status}`);
  }
  if (!response.body) {
    throw new Error("外部执行恢复流为空");
  }
  const { createSseLineParser } = await import("@/utils/chartRenderer");
  const parser = createSseLineParser();
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    // createSseLineParser.feed/flush 已剥离 `data: ` 前缀并 trim，
    // 返回的是纯 JSON payload 数组，无需（也不应）再做 data: 前缀二次过滤。
    const lines = parser.feed(decoder.decode(value, { stream: true }));
    let processed = 0;
    for (const payload of lines) {
      processed += 1;
      if (processed % 20 === 0) {
        await new Promise((resolve) => setTimeout(resolve, 0));
      }
      if (payload === "[DONE]") return;
      try {
        options.onEvent(JSON.parse(payload));
      } catch {
        // ignore malformed chunks
      }
    }
  }
  for (const payload of parser.flush()) {
    if (payload === "[DONE]") continue;
    try {
      options.onEvent(JSON.parse(payload));
    } catch {
      // ignore
    }
  }
}

export interface BufferedStreamEventPump {
  push: (data: Record<string, any>) => void;
  flush: () => void;
  cancel: () => void;
}

/**
 * 为权限确认/外部执行恢复流提供的通用合帧缓冲器：
 * - 首片思考/正文立即呈现，后续 `reasoning_content` 按 80ms 合并、`answer_delta` 按动画帧合并；
 * - 遇到 `retraction` 取消挂起的正文缓冲，遇到其余事件先按顺序冲刷再分发，保证时序不乱；
 * - 兼容无 `requestAnimationFrame` 的测试环境（回退 16ms `setTimeout`）。
 */
export function createBufferedStreamEventPump(
  dispatch: (data: Record<string, any>) => void,
  options: {
    reasoningIntervalMs?: number;
    hasReasoning?: () => boolean;
    hasContent?: () => boolean;
    onFlush?: () => void;
  } = {},
): BufferedStreamEventPump {
  const reasoningIntervalMs = options.reasoningIntervalMs ?? 80;
  let reasoningBuf = "";
  let reasoningMeta: Record<string, any> | null = null;
  let reasoningTimer: ReturnType<typeof setTimeout> | null = null;

  let answerBuf = "";
  let answerMeta: Record<string, any> | null = null;
  let answerFrameId: number | null = null;
  let answerFallbackTimer: ReturnType<typeof setTimeout> | null = null;

  const scheduleFrame = (fn: () => void) => {
    if (typeof requestAnimationFrame === "function") {
      answerFrameId = requestAnimationFrame(fn);
    } else {
      answerFallbackTimer = setTimeout(fn, 16);
    }
  };

  const cancelFrame = () => {
    if (answerFrameId !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(answerFrameId);
      answerFrameId = null;
    }
    if (answerFallbackTimer !== null) {
      clearTimeout(answerFallbackTimer);
      answerFallbackTimer = null;
    }
  };

  const flushReasoning = () => {
    if (reasoningTimer !== null) {
      clearTimeout(reasoningTimer);
      reasoningTimer = null;
    }
    if (!reasoningBuf) return;
    const content = reasoningBuf;
    const meta = reasoningMeta || {};
    reasoningBuf = "";
    reasoningMeta = null;
    dispatch({ ...meta, type: "reasoning_content", content });
    options.onFlush?.();
  };

  const flushAnswer = () => {
    cancelFrame();
    if (!answerBuf) return;
    const content = answerBuf;
    const meta = answerMeta || {};
    answerBuf = "";
    answerMeta = null;
    dispatch({ ...meta, type: "answer_delta", content });
    options.onFlush?.();
  };

  const flush = () => {
    flushReasoning();
    flushAnswer();
  };

  const cancel = () => {
    if (reasoningTimer !== null) {
      clearTimeout(reasoningTimer);
      reasoningTimer = null;
    }
    reasoningBuf = "";
    reasoningMeta = null;
    cancelFrame();
    answerBuf = "";
    answerMeta = null;
  };

  const push = (data: Record<string, any>) => {
    if (!data || typeof data !== "object") return;
    const type = String(data.type || "");
    if (type === "keepalive") {
      dispatch(data);
      return;
    }
    if (type === "retraction") {
      flushReasoning();
      cancelFrame();
      answerBuf = "";
      answerMeta = null;
      dispatch(data);
      return;
    }
    if (type === "reasoning_content") {
      const piece = String(data.content || "");
      if (!piece) return;
      if (!options.hasReasoning?.() && !reasoningBuf) {
        dispatch(data);
        options.onFlush?.();
        return;
      }
      reasoningBuf += piece;
      reasoningMeta = data;
      if (reasoningTimer === null) {
        reasoningTimer = setTimeout(flushReasoning, reasoningIntervalMs);
      }
      return;
    }
    if (type === "answer_delta") {
      flushReasoning();
      const piece = String(data.content || "");
      if (!piece) return;
      if (!options.hasContent?.() && !answerBuf) {
        dispatch(data);
        options.onFlush?.();
        return;
      }
      answerBuf += piece;
      answerMeta = data;
      if (answerFrameId === null && answerFallbackTimer === null) {
        scheduleFrame(flushAnswer);
      }
      return;
    }
    flush();
    dispatch(data);
  };

  return { push, flush, cancel };
}
