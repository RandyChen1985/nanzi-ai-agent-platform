/**
 * 输入框「优化表达」的纯逻辑：可见性、可替换判定与响应归一化。
 *
 * 星星只在桌面端出现——用户确认移动端输入区空间太小，先不做。
 * 撤销只允许覆盖「仍然停在我们刚替换上去的那段文字」的输入框，
 * 不允许把用户新打的内容盖掉。
 */

/** 替换后多久内还可以撤销（毫秒）。 */
export const INPUT_POLISH_UNDO_MS = 8000;

/** 与后端 INPUT_POLISH_MAX_CHARS 保持一致：超过就不发请求。 */
export const INPUT_POLISH_MAX_CHARS = 2000;

export type InputPolishContextMessage = {
  role: "user" | "assistant";
  content: string;
};

export type InputPolishContextPayload = {
  recent_messages?: InputPolishContextMessage[];
  agent_name?: string;
  agent_description?: string;
  datasets?: string[];
  knowledge_bases?: string[];
  skills?: string[];
  attachments?: string[];
};

export type InputPolishContextInput = {
  messages?: Array<{ role?: unknown; content?: unknown; status?: unknown }> | null;
  agentName?: unknown;
  agentDescription?: unknown;
  datasets?: unknown[];
  knowledgeBases?: unknown[];
  skills?: unknown[];
  attachments?: unknown[];
  uploadedFiles?: Array<Record<string, any>> | null;
  /** 智能体已绑定数据集时忽略输入框/会话手选数据集，避免把被覆盖的数据集塞进改写上下文 */
  ignoreUnboundDatasets?: boolean;
};

export type BuiltInputPolishContext = {
  payload: InputPolishContextPayload | null;
  tags: string[];
  hasContext: boolean;
};

export type InputPolishSuggestion = {
  suggestion: string;
  changes: string[];
  questions: string[];
  variant: number;
  contextUsed?: boolean;
  contextSummary?: string[];
};

const MAX_HISTORY_MESSAGES = 6;
const MAX_HISTORY_ITEM_CHARS = 220;
const MAX_HISTORY_TOTAL_CHARS = 1000;
const MAX_AGENT_NAME_CHARS = 60;
const MAX_AGENT_DESC_CHARS = 160;
const MAX_RESOURCE_ITEMS = 6;
const MAX_RESOURCE_NAME_CHARS = 80;

function clipText(value: unknown, limit: number): string {
  const cleaned = String(value ?? "").replace(/\s+/g, " ").trim();
  if (!cleaned) return "";
  if (cleaned.length <= limit) return cleaned;
  return cleaned.slice(0, limit - 1).trimEnd() + "…";
}

function dedupeClipList(values: unknown[], maxItems: number, itemLimit: number): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const item of values) {
    const text = clipText(item, itemLimit);
    if (!text || seen.has(text)) continue;
    seen.add(text);
    out.push(text);
    if (out.length >= maxItems) break;
  }
  return out;
}

/**
 * 收集并裁剪优化表达所需的轻量上下文（近 3 轮对话 + 智能体定位 + 挂载资源名）。
 * 仅保留名称与短摘录，绝不发送完整系统提示词或文件内容；全部为空时返回 hasContext=false。
 */
export function buildInputPolishContext(
  input: InputPolishContextInput | null | undefined,
): BuiltInputPolishContext {
  if (!input) return { payload: null, tags: [], hasContext: false };

  const payload: InputPolishContextPayload = {};
  const tags: string[] = [];

  const rawMessages = Array.isArray(input.messages) ? input.messages : [];
  const validMessages: InputPolishContextMessage[] = [];
  for (const msg of rawMessages) {
    if (!msg || typeof msg !== "object") continue;
    const rawMsg = msg as Record<string, unknown>;
    if (rawMsg.isGreeting === true || rawMsg.errorDetail) continue;
    const rawRole = String(rawMsg.role ?? "").trim().toLowerCase();
    // 前端聊天消息列表里 AI 回复的 role 为 "agent"，后端协议为 "assistant"
    const role = rawRole === "agent" ? "assistant" : rawRole;
    if (role !== "user" && role !== "assistant") continue;
    const content = clipText(rawMsg.content, MAX_HISTORY_ITEM_CHARS);
    if (!content) continue;
    validMessages.push({ role: role as "user" | "assistant", content });
  }
  if (validMessages.length > 0) {
    const tail = validMessages.slice(-MAX_HISTORY_MESSAGES);
    const bounded: InputPolishContextMessage[] = [];
    let totalChars = 0;
    // 从最新往最旧扣减预算，再倒回时间正序，避免超预算时丢掉刚刚说的最新消息
    for (const msg of [...tail].reverse()) {
      if (totalChars + msg.content.length > MAX_HISTORY_TOTAL_CHARS) {
        const remaining = MAX_HISTORY_TOTAL_CHARS - totalChars;
        if (remaining >= 24) {
          bounded.push({ role: msg.role, content: clipText(msg.content, remaining) });
        }
        break;
      }
      bounded.push(msg);
      totalChars += msg.content.length;
    }
    bounded.reverse();
    if (bounded.length > 0) {
      payload.recent_messages = bounded;
      const turns = Math.max(1, Math.ceil(bounded.length / 2));
      tags.push(`近 ${turns} 轮对话`);
    }
  }

  const agentName = clipText(input.agentName, MAX_AGENT_NAME_CHARS);
  const agentDescription = clipText(input.agentDescription, MAX_AGENT_DESC_CHARS);
  if (agentName) payload.agent_name = agentName;
  if (agentDescription) payload.agent_description = agentDescription;

  const datasetNames: unknown[] = input.ignoreUnboundDatasets
    ? []
    : [...(Array.isArray(input.datasets) ? input.datasets : [])];
  const kbNames: unknown[] = [...(Array.isArray(input.knowledgeBases) ? input.knowledgeBases : [])];
  const skillNames: unknown[] = [...(Array.isArray(input.skills) ? input.skills : [])];
  const attachmentNames: unknown[] = [...(Array.isArray(input.attachments) ? input.attachments : [])];

  const files = Array.isArray(input.uploadedFiles) ? input.uploadedFiles : [];
  for (const file of files) {
    if (!file || typeof file !== "object") continue;
    const type = String(file.type ?? "").trim();
    if (type === "knowledge_settings") continue;
    if (type === "metadata_dataset") {
      if (!input.ignoreUnboundDatasets) datasetNames.push(file.filename || file.name);
    } else if (type === "knowledge_base") {
      kbNames.push(file.filename || file.name);
    } else if (type === "skill") {
      const rawSkillName = String(file.skillMeta?.name || file.filename || file.name || "").replace(/\s*\(技能\)$/, "");
      skillNames.push(rawSkillName);
    } else if (type !== "memory") {
      attachmentNames.push(file.filename || file.name);
    }
  }

  const datasets = dedupeClipList(datasetNames, MAX_RESOURCE_ITEMS, MAX_RESOURCE_NAME_CHARS);
  const knowledgeBases = dedupeClipList(kbNames, MAX_RESOURCE_ITEMS, MAX_RESOURCE_NAME_CHARS);
  const attachments = dedupeClipList(attachmentNames, MAX_RESOURCE_ITEMS, MAX_RESOURCE_NAME_CHARS);
  const skills = dedupeClipList(skillNames, MAX_RESOURCE_ITEMS, MAX_RESOURCE_NAME_CHARS);

  if (datasets.length > 0) {
    payload.datasets = datasets;
    tags.push(datasets.length === 1 ? `数据集：${datasets[0]}` : `数据集：${datasets[0]} 等 ${datasets.length} 项`);
  }
  if (knowledgeBases.length > 0) {
    payload.knowledge_bases = knowledgeBases;
    tags.push(
      knowledgeBases.length === 1
        ? `知识库：${knowledgeBases[0]}`
        : `知识库：${knowledgeBases[0]} 等 ${knowledgeBases.length} 项`,
    );
  }
  if (attachments.length > 0) {
    payload.attachments = attachments;
    tags.push(
      attachments.length === 1 ? `附件：${attachments[0]}` : `附件：${attachments[0]} 等 ${attachments.length} 项`,
    );
  }
  if (skills.length > 0) {
    payload.skills = skills;
    tags.push(skills.length === 1 ? `技能：${skills[0]}` : `技能：${skills[0]} 等 ${skills.length} 项`);
  }
  if (agentName && !tags.some((t) => t.startsWith("数据集：") || t.startsWith("附件："))) {
    tags.push(`智能体：${agentName}`);
  }

  const hasContext = Object.keys(payload).length > 0;
  if (hasContext && tags.length === 0) {
    tags.push("当前智能体");
  }
  return {
    payload: hasContext ? payload : null,
    tags,
    hasContext,
  };
}

/** 星星入口的可见性：移动端（< 640px）与生成锁定态都不出现。 */
export function shouldShowInputPolishTrigger(mobile: boolean, locked: boolean): boolean {
  return !mobile && !locked;
}

export function canPolishInput(text: unknown, mobile = false, locked = false): boolean {
  if (!shouldShowInputPolishTrigger(mobile, locked)) return false;
  return String(text ?? "").trim().length > 0;
}

export function isInputPolishTooLong(text: unknown): boolean {
  return String(text ?? "").trim().length > INPUT_POLISH_MAX_CHARS;
}

/**
 * 撤销替换的唯一条件：此刻输入框里的内容，仍是我们替换上去的那段建议。
 * 用户又改了、清空了、或换了会话，都不能再覆盖。
 */
export function shouldRestoreInputPolish(
  before: unknown,
  after: unknown,
  current: unknown,
): boolean {
  const snapshot = String(before ?? "");
  const applied = String(after ?? "");
  if (!applied.trim()) return false;
  if (snapshot === applied) return false;
  return String(current ?? "") === applied;
}

function parseList(value: unknown, limit: number): string[] {
  if (!Array.isArray(value)) return [];
  const out: string[] = [];
  for (const item of value) {
    const text = String(item ?? "").trim();
    if (!text || out.includes(text)) continue;
    out.push(text);
    if (out.length >= limit) break;
  }
  return out;
}

/**
 * 把接口响应（`StandardResponse.data` 包裹的或裸 payload）归一化成前端结构。
 * 没有可用的建议正文时直接抛错，由调用方进入失败态。
 */
export function parseInputPolishResponse(raw: unknown): InputPolishSuggestion {
  let payload: unknown = raw;
  if (raw && typeof raw === "object" && "data" in (raw as Record<string, unknown>)) {
    const inner = (raw as Record<string, unknown>).data;
    if (inner && typeof inner === "object") payload = inner;
  }
  if (!payload || typeof payload !== "object") {
    throw new Error("模型没有返回可用的建议");
  }
  const record = payload as Record<string, unknown>;
  const suggestion = typeof record.suggestion === "string" ? record.suggestion.trim() : "";
  if (!suggestion) throw new Error("模型没有返回可用的建议");
  const variantRaw = Number(record.variant);
  return {
    suggestion,
    changes: parseList(record.changes, 3),
    questions: parseList(record.questions, 2),
    variant: Number.isFinite(variantRaw) && variantRaw >= 0 ? Math.floor(variantRaw) : 0,
    contextUsed: Boolean(record.context_used),
    contextSummary: parseList(record.context_summary, 4),
  };
}

/** 把 axios 错误翻译成一句用户能看懂的中文；后端已给的 detail 优先。 */
export function inputPolishErrorMessage(error: unknown): string {
  const e = (error || {}) as {
    code?: string;
    name?: string;
    request?: unknown;
    response?: { status?: number; data?: { detail?: unknown } };
  };
  const detail = e.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (e.code === "ECONNABORTED" || e.code === "ETIMEDOUT" || e.name === "TimeoutError") {
    return "模型响应超时，请稍后再试";
  }
  if (e.response?.status === 429) return "优化请求过于频繁，请稍后再试";
  if (!e.response && e.request) return "网络连接失败，请检查网络后重试";
  return "这次没整理好，可以再试一次";
}
