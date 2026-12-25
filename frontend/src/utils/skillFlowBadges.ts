export type SkillFlowBadgeKind = "manual" | "enabled" | "candidate";
export type SkillFlowScope = "personal" | "global";

export interface SkillFlowBadge {
  key: string;
  label: string;
  description?: string;
  kind: SkillFlowBadgeKind;
  scope?: SkillFlowScope;
}

export interface SkillFlowSourceFile {
  type?: string;
  filename: string;
  scope?: string;
  skillMeta?: {
    id?: string;
    name?: string;
    description?: string;
    scope?: string;
  };
}

export interface SkillFlowSourceLog {
  id?: string | number;
  title?: string;
  details?: string;
  skill_scope?: string;
}

export function normalizeSkillScope(raw?: string | null): SkillFlowScope | undefined {
  const value = String(raw || "").trim().toLowerCase();
  if (!value) return undefined;
  if (value === "personal" || value === "private" || value === "user") return "personal";
  if (value === "global" || value === "public" || value === "platform") return "global";
  return undefined;
}

export function resolveSkillScopeFromFile(
  file?: { scope?: string | null; skillMeta?: { scope?: string | null } | null } | null,
): SkillFlowScope | undefined {
  if (!file) return undefined;
  return normalizeSkillScope(file.scope) ?? normalizeSkillScope(file.skillMeta?.scope);
}

export function skillScopeDisplayLabel(scope?: SkillFlowScope): string {
  if (scope === "personal") return "个人技能";
  if (scope === "global") return "平台技能";
  return "生态技能";
}

export function skillScopeShortTag(scope?: SkillFlowScope): string {
  if (scope === "personal") return "个人";
  if (scope === "global") return "平台";
  return "";
}

/**
 * 技能挂载/取消挂载的复合身份键：`scope:id`。
 *
 * 个人技能与平台技能可以同名甚至同 id（个人技能覆盖平台版的场景），只按 id 判重
 * 会把「已挂载个人版」误判成「平台版也已挂载」，移掉一个也可能误删另一个。
 * scope 缺失按平台技能处理（与列表接口缺省口径一致）。
 */
export function skillScopeIdentityKey(
  scope: string | null | undefined,
  skillId: string | null | undefined,
): string {
  return `${normalizeSkillScope(scope) ?? "global"}:${String(skillId ?? "").trim()}`;
}

// 界面与日志统一称「技能」。旧快照（process_timeline 随消息持久化，不会重写）里仍是
// 「已启用流程」/「已识别候选流程」，两套前缀都要认——否则历史消息的技能徽标会突然消失。
const ENABLED_FLOW_PREFIXES = ["已启用技能:", "已启用技能：", "已启用流程:", "已启用流程："];
const CANDIDATE_FLOW_PREFIXES = [
  "已识别候选技能:",
  "已识别候选技能：",
  "已识别候选流程:",
  "已识别候选流程：",
];
const LEGACY_CANDIDATE_PREFIXES = ["已扫描匹配技能:", "已扫描匹配技能：", "已匹配技能:", "已匹配技能："];
const ALL_SKILL_FLOW_PREFIXES = [
  ...ENABLED_FLOW_PREFIXES,
  ...CANDIDATE_FLOW_PREFIXES,
  ...LEGACY_CANDIDATE_PREFIXES,
];

const normalizeSkillLabel = (value: string): string => {
  return String(value || "").replace(" (技能)", "").trim();
};

const normalizedKey = (label: string): string => label.trim().toLowerCase();

const stripKnownPrefix = (title: string, prefixes: string[]): string | null => {
  const text = String(title || "").trim();
  const prefix = prefixes.find((item) => text.startsWith(item));
  if (!prefix) return null;
  return normalizeSkillLabel(text.slice(prefix.length));
};

const extractFlowNameFromDetails = (details?: string): string | null => {
  const match = String(details || "").match(
    /已识别候选(?:个人|平台)?(?:技能|流程)「([^」]+)」|已启用(?:个人|平台)?(?:技能|流程)「([^」]+)」/,
  );
  return normalizeSkillLabel(match?.[1] || match?.[2] || "");
};

const LOG_DETAILS_SCOPE_PREFIX_RE = /(?:匹配|候选|挂载|固定|上一轮)(个人|平台)技能「/;

const extractScopeFromLog = (log: SkillFlowSourceLog): SkillFlowScope | undefined => {
  const direct = normalizeSkillScope(log.skill_scope);
  if (direct) return direct;
  const details = String(log.details || "");
  // 优先认程序生成的结构化 scope=...，避免技能名自身含「个人技能/平台技能」时误判
  if (details.includes("scope=personal")) return "personal";
  if (details.includes("scope=global")) return "global";
  const prefixMatch = details.match(LOG_DETAILS_SCOPE_PREFIX_RE);
  if (prefixMatch) {
    return prefixMatch[1] === "个人" ? "personal" : "global";
  }
  return undefined;
};

const extractLogBadge = (log: SkillFlowSourceLog): SkillFlowBadge | null => {
  const rawTitle = String(log.title || "").trim();
  // 多智能体并行 / 委派子智能体转发的日志会在标题前加 "[智能体名] "。
  // 先尝试剥掉这一层再判断技能前缀，否则这些路径读技能后前端认不出「已启用技能」。
  const withoutAgentPrefix = rawTitle.replace(/^(?:\[[^\]]+\]\s*)+/, "");
  const title = ALL_SKILL_FLOW_PREFIXES.some((prefix) => withoutAgentPrefix.startsWith(prefix))
    ? withoutAgentPrefix
    : rawTitle;
  const scope = extractScopeFromLog(log);
  const enabledName = stripKnownPrefix(title, ENABLED_FLOW_PREFIXES);
  if (enabledName) {
    return {
      key: `enabled:${scope || "any"}:${normalizedKey(enabledName)}`,
      label: enabledName,
      description: log.details,
      kind: "enabled",
      scope,
    };
  }

  const candidateName = stripKnownPrefix(title, [...CANDIDATE_FLOW_PREFIXES, ...LEGACY_CANDIDATE_PREFIXES])
    || extractFlowNameFromDetails(log.details);
  if (candidateName) {
    return {
      key: `candidate:${scope || "any"}:${normalizedKey(candidateName)}`,
      label: candidateName,
      description: log.details,
      kind: "candidate",
      scope,
    };
  }

  return null;
};

export function buildSkillFlowBadges(
  files: SkillFlowSourceFile[] = [],
  logs: SkillFlowSourceLog[] = [],
): SkillFlowBadge[] {
  const badges: SkillFlowBadge[] = [];

  const addBadge = (badge: SkillFlowBadge) => {
    const labelKey = normalizedKey(badge.label);
    if (!labelKey) return;

    // 同一名称：
    // - 两者均有明确 scope 且不同（如显式双挂个人版+平台版）→ 分别展示，不吞并；
    // - 相同 scope，或其中之一无 scope（兼容历史快照/旧日志）→ 合并并保留更完整的 scope。
    const existingIdx = badges.findIndex((existing) => {
      if (normalizedKey(existing.label) !== labelKey) return false;
      if (existing.scope && badge.scope && existing.scope !== badge.scope) return false;
      return true;
    });
    if (existingIdx >= 0) {
      // noUncheckedIndexedAccess 下 `badges[idx]` 是 `SkillFlowBadge | undefined`，
      // 直接 spread 会让 key 退化成可选而通不过类型检查。
      const existing = badges[existingIdx];
      if (existing && !existing.scope && badge.scope) {
        badges[existingIdx] = { ...existing, scope: badge.scope };
      }
      return;
    }
    badges.push(badge);
  };

  files
    .filter((file) => file.type === "skill")
    .forEach((file) => {
      const label = normalizeSkillLabel(file.filename || file.skillMeta?.name || "");
      if (!label) return;
      const scope = resolveSkillScopeFromFile(file);
      addBadge({
        key: `manual:${scope || "any"}:${file.skillMeta?.id || normalizedKey(label)}`,
        label,
        description: file.skillMeta?.description,
        kind: "manual",
        scope,
      });
    });

  const enabledBadges: SkillFlowBadge[] = [];
  const candidateBadges: SkillFlowBadge[] = [];
  for (const log of logs) {
    const badge = extractLogBadge(log);
    if (!badge) continue;
    if (badge.kind === "enabled") enabledBadges.push(badge);
    else if (badge.kind === "candidate") candidateBadges.push(badge);
  }
  enabledBadges.forEach(addBadge);
  candidateBadges.forEach(addBadge);

  return badges;
}

export function summarizeSkillFlowBadges(badges: SkillFlowBadge[]): string {
  const count = badges.length;
  if (count <= 0) return "";
  const kinds = new Set(badges.map((badge) => badge.kind));
  if (kinds.size === 1 && kinds.has("manual")) return `${count}个技能已加载`;
  if (kinds.size === 1 && kinds.has("enabled")) return `${count}个技能已启用`;
  if (kinds.size === 1 && kinds.has("candidate")) return `${count}个候选技能`;
  return `${count}个技能`;
}

export function skillFlowNoticeLabel(badges: SkillFlowBadge[]): string {
  const kinds = new Set(badges.map((badge) => badge.kind));
  if (kinds.size === 1 && kinds.has("manual")) return "本轮已加载生态技能：";
  if (kinds.size === 1 && kinds.has("enabled")) return "本轮已启用技能：";
  if (kinds.size === 1 && kinds.has("candidate")) return "本轮识别到候选技能：";
  return "本轮关联技能：";
}
