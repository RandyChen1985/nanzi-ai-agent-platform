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

export type InputPolishSuggestion = {
  suggestion: string;
  changes: string[];
  questions: string[];
  variant: number;
};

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
