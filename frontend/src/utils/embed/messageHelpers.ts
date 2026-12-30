import type { ChatFile, LogEntry, Message } from "@/types/embedChat";
import {
  buildSkillFlowBadges,
  summarizeSkillFlowBadges,
  type SkillFlowBadge,
} from "@/utils/skillFlowBadges";
import { stripInternalContextBlocks } from "@/utils/streamContentSanitize";
import {
  formatImageUsageLine,
  formatTokenUsageAmount,
  formatTokenUsageTooltip,
} from "@/utils/tokenFormat";
import { splitUserQuestionBody, type UserQuestionBodyParts } from "@/utils/userQuestion";

export const checkRole = (msg: Message, role: string): boolean => {
  return msg.role === role;
};

export const formatTimeLabel = (isoStr: string): string => {
  try {
    const date = new Date(isoStr);
    const now = new Date();
    const diff = now.getTime() - date.getTime();
    const oneDay = 24 * 60 * 60 * 1000;
    const hours = String(date.getHours()).padStart(2, "0");
    const minutes = String(date.getMinutes()).padStart(2, "0");
    if (diff < oneDay && date.getDate() === now.getDate()) {
      return `${hours}:${minutes}`;
    }
    const yesterday = new Date(now.getTime() - oneDay);
    if (date.getDate() === yesterday.getDate() && date.getMonth() === yesterday.getMonth()) {
      return `昨天 ${hours}:${minutes}`;
    }
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${month}-${day} ${hours}:${minutes}`;
  } catch {
    return "";
  }
};

const streamBodyCache = new WeakMap<object, { content: string; role: string; result: string }>();

export function visibleStreamBody(msg: Message): string {
  const content = msg.content || "";
  const cached = streamBodyCache.get(msg);
  if (cached && cached.content === content && cached.role === msg.role) {
    return cached.result;
  }
  const result = msg.role === "agent" ? stripInternalContextBlocks(content) : content;
  streamBodyCache.set(msg, { content, role: msg.role, result });
  return result;
}

/**
 * 提问轮补全正文的拆分结果缓存。
 *
 * 模板要按它决定「渲染两个小节还是普通正文」，一次渲染会取值多次；正文可能上千字，
 * 每帧重跑前缀/后缀比较没有必要，按「正文 + 提问卡字段」做 key 缓存一份。
 */
const questionBodyCache = new WeakMap<
  object,
  { key: string; parts: UserQuestionBodyParts | null }
>();

/**
 * 这条消息的正文是不是「提问轮补全模板」的产物；是则给出进度与问句两段。
 *
 * 拆分口径见 `splitUserQuestionBody`：内容取提问卡的结构化字段，正文只用来确认身份。
 * 认不出时返回 null，正文照常走 markdown 渲染 —— 宁可重复，不能把正常回答误拆。
 */
export function questionBodyParts(msg: Message): UserQuestionBodyParts | null {
  const content = visibleStreamBody(msg);
  const key = `${content}\u0000${msg.userQuestion?.question_id || ""}\u0000${msg.userQuestion?.context || ""}`;
  const cached = questionBodyCache.get(msg);
  if (cached && cached.key === key) return cached.parts;
  const parts = splitUserQuestionBody(content, msg.userQuestion);
  questionBodyCache.set(msg, { key, parts });
  return parts;
}

export function toggleUserQuestionBodyBlock(msg: Message, which: "progress" | "pending"): void {
  if (which === "pending") {
    msg.userQuestionPendingCollapsed = msg.userQuestionPendingCollapsed !== true;
  } else {
    msg.userQuestionProgressCollapsed = msg.userQuestionProgressCollapsed !== true;
  }
}

const skillFlowBadgeLogVersion = new WeakMap<object, number>();

export function bumpSkillFlowBadgeVersion(msg: Message): void {
  skillFlowBadgeLogVersion.set(msg, (skillFlowBadgeLogVersion.get(msg) ?? 0) + 1);
}

const skillFlowBadgeCache = new WeakMap<
  object,
  {
    allMessagesRef: Message[];
    allLen: number;
    msgIdx: number;
    prevUserIdx: number;
    rawUserFiles: ChatFile[] | undefined;
    filesLen: number;
    logsRef: LogEntry[] | undefined;
    logsLen: number;
    lastLog: any;
    lastLogTitle?: string;
    lastLogDetails?: string;
    logVersion: number;
    result: SkillFlowBadge[];
    summary: string;
  }
>();

function computeSkillFlowBadgeEntry(msg: Message, allMessages: Message[]) {
  const logs = msg.logs || [];
  const lastLog = logs[logs.length - 1];
  const logVersion = skillFlowBadgeLogVersion.get(msg) ?? 0;
  const cached = skillFlowBadgeCache.get(msg);
  const canReusePositionedUserFiles =
    cached &&
    cached.allMessagesRef === allMessages &&
    cached.allLen === allMessages.length &&
    allMessages[cached.msgIdx]?.id === msg.id;

  if (canReusePositionedUserFiles) {
    const rawUserFiles =
      cached.prevUserIdx >= 0 ? allMessages[cached.prevUserIdx]?.files : undefined;
    const filesLen = rawUserFiles?.length || 0;
    const filesUnchanged = rawUserFiles === cached.rawUserFiles && filesLen === cached.filesLen;
    if (
      filesUnchanged &&
      cached.logsRef === logs &&
      cached.logsLen === logs.length &&
      cached.lastLog === lastLog &&
      cached.lastLogTitle === lastLog?.title &&
      cached.lastLogDetails === lastLog?.details &&
      cached.logVersion === logVersion
    ) {
      return cached;
    }
    if (filesUnchanged) {
      const result = buildSkillFlowBadges(rawUserFiles || [], logs);
      const summary = result.length > 0 ? summarizeSkillFlowBadges(result) : "";
      cached.logsRef = logs;
      cached.logsLen = logs.length;
      cached.lastLog = lastLog;
      cached.lastLogTitle = lastLog?.title;
      cached.lastLogDetails = lastLog?.details;
      cached.logVersion = logVersion;
      cached.result = result;
      cached.summary = summary;
      return cached;
    }
  }

  const idx = allMessages.findIndex((m) => m.id === msg.id);
  if (idx <= 0) return null;
  let prevUserIdx = -1;
  let rawUserFiles: ChatFile[] | undefined;
  for (let i = idx - 1; i >= 0; i--) {
    const prev = allMessages[i];
    if (!prev) continue;
    if (prev.role === "user") {
      prevUserIdx = i;
      rawUserFiles = prev.files;
      break;
    }
  }
  const files = rawUserFiles || [];
  const result = buildSkillFlowBadges(files, logs);
  const summary = result.length > 0 ? summarizeSkillFlowBadges(result) : "";
  const entry = {
    allMessagesRef: allMessages,
    allLen: allMessages.length,
    msgIdx: idx,
    prevUserIdx,
    rawUserFiles,
    filesLen: files.length,
    logsRef: logs,
    logsLen: logs.length,
    lastLog,
    lastLogTitle: lastLog?.title,
    lastLogDetails: lastLog?.details,
    logVersion,
    result,
    summary,
  };
  skillFlowBadgeCache.set(msg, entry);
  return entry;
}

const EMPTY_SKILL_FLOW_BADGES: SkillFlowBadge[] = [];

export function getSkillFlowBadgesForMessage(msg: Message, allMessages: Message[]): SkillFlowBadge[] {
  if (msg.role !== "agent") return EMPTY_SKILL_FLOW_BADGES;
  return computeSkillFlowBadgeEntry(msg, allMessages)?.result ?? EMPTY_SKILL_FLOW_BADGES;
}

export function getSkillFlowSummaryForMessage(msg: Message, allMessages: Message[]): string {
  if (msg.role !== "agent") return "";
  return computeSkillFlowBadgeEntry(msg, allMessages)?.summary ?? "";
}

const messageTimeMetaCache = new WeakMap<
  object,
  { timestamp: string; timeMs: number; labelText: string }
>();
const TIME_LABEL_NODE_CACHE_MAX = 500;
const timeLabelNodeCache = new Map<string, Message>();

export function resolveMessageTimeMeta(msg: Message): { timeMs: number; labelText: string } | null {
  const ts = msg.timestamp;
  if (!ts) return null;
  const cached = messageTimeMetaCache.get(msg);
  if (cached && cached.timestamp === ts) {
    return cached;
  }
  const timeMs = new Date(ts).getTime();
  const labelText = formatTimeLabel(ts);
  const next = { timestamp: ts, timeMs, labelText };
  messageTimeMetaCache.set(msg, next);
  return next;
}

export function getCachedTimeLabelNode(timeMs: number, labelText: string): Message {
  const key = `${timeMs}:${labelText}`;
  let node = timeLabelNodeCache.get(key);
  if (!node) {
    if (timeLabelNodeCache.size >= TIME_LABEL_NODE_CACHE_MAX) {
      timeLabelNodeCache.clear();
    }
    node = {
      id: -timeMs,
      role: "system",
      content: labelText,
      isTimeLabel: true,
    };
    timeLabelNodeCache.set(key, node);
  }
  return node;
}

export const formatBubbleTime = (isoStr: string): string => {
  if (!isoStr) return "";
  try {
    const date = new Date(isoStr);
    const now = new Date();
    const diff = now.getTime() - date.getTime();
    const oneDay = 24 * 60 * 60 * 1000;
    const hours = String(date.getHours()).padStart(2, "0");
    const minutes = String(date.getMinutes()).padStart(2, "0");
    // Today
    if (diff < oneDay && date.getDate() === now.getDate()) {
      return `${hours}:${minutes}`;
    }
    // Yesterday
    const yesterday = new Date(now.getTime() - oneDay);
    if (date.getDate() === yesterday.getDate() && date.getMonth() === yesterday.getMonth()) {
      return `昨天 ${hours}:${minutes}`;
    }
    // Older
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${month}-${day} ${hours}:${minutes}`;
  } catch {
    return "";
  }
};

export const getMessageTokenAmount = (msg: any): string => {
  const total = msg?.total_tokens ?? ((msg?.prompt_tokens || 0) + (msg?.completion_tokens || 0));
  return formatTokenUsageAmount(total);
};

export const getMessageTokenTooltip = (msg: any): string => {
  // 图片消耗由 formatTokenUsageTooltip 单独一行带出：它不计入 total_tokens
  // （那个数驱动月度配额），但用户得知道这条消息还花了图片钱。
  return formatTokenUsageTooltip(
    msg?.prompt_tokens,
    msg?.completion_tokens,
    msg?.total_tokens,
    formatImageUsageLine(msg?.image_usage)
  );
};
