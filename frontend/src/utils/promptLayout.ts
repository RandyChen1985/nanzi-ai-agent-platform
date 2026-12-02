/**
 * 提示词缓存布局配置的前端归一（与后端 `resolve_prompt_layout_config` 严格同口径）。
 *
 * 为什么单独抽出来：
 * - 这套归一规则之前写在 `SystemConfig.vue` 的 `fetchConfigs` 里，只能靠「源码里有没有
 *   某个字符串」来测，真正的分支（legacy+20 / legacy+0 / 显式 enabled+0 / 空字符串）
 *   一条都没被验证过；
 * - 前后端口径一旦漂移，表现是「界面显示 0%（以为已回退），线上却 100% 在跑新布局」，
 *   这类不一致只有真跑函数才抓得住。
 *
 * 规则（与后端一致）：
 * - `legacy` 已整体下线：历史 `legacy`、空值与任何非法值一律归一成 `enabled` + `100%`，
 *   且不再保留原灰度比例——`legacy + 20` 这类残留若按原比例生效，等于在管理员不知情的
 *   情况下把新布局放到一部分会话上；
 * - 只有**显式** `enabled` 才尊重 `agent_prompt_cache_rollout_percent`，
 *   其中显式 `0%` 仍是紧急熔断刹车；
 * - `observe` 原样保留，灰度比例仅随快照记录。
 */

export const PROMPT_LAYOUT_MODE_KEY = 'agent_prompt_layout_mode'
export const PROMPT_LAYOUT_ROLLOUT_KEY = 'agent_prompt_cache_rollout_percent'
export const ALLOWED_PROMPT_LAYOUT_MODES = ['enabled', 'observe'] as const
export type PromptLayoutMode = (typeof ALLOWED_PROMPT_LAYOUT_MODES)[number]

export interface NormalizedPromptLayout {
  /** 归一后的模式值（只会是 enabled / observe） */
  mode: PromptLayoutMode
  /** 归一后的灰度比例（0-100 的十进制字符串） */
  rollout: string
  /**
   * 库里原本是已下线的 mode（legacy / 空 / 非法）。
   * 为 true 时保存流程只要涉及 mode 或 rollout 任一项，必须把另一项的归一值一并落库：
   * - 仅改 rollout（如拉 0% 刹车）时必须补推 mode=enabled，否则刷新后又弹回 100%；
   * - 仅改 mode（如切 observe 再切回 enabled）时必须补推 rollout=100，否则库里残留的
   *   旧 rollout=0 会被静默激活、全平台关闭新布局。
   */
  legacyNormalized: boolean
}

/** 布局模式单一事实源归一：仅认 enabled / observe，其余一律回落 enabled。 */
export function normalizeLayoutMode(raw: unknown): PromptLayoutMode {
  const mode = String(raw ?? '').trim().toLowerCase()
  if (mode === 'observe') return 'observe'
  return 'enabled'
}

/**
 * 与后端 `_normalize_prompt_cache_rollout_percent` 对齐（用于加载/展示路径）：
 * 只认 0-100 的十进制整数，其余（空串、小数、负数、越界、非数字）一律按 0。
 */
export function normalizeRolloutPercent(raw: unknown): string {
  const text = String(raw ?? '').trim()
  if (!/^\d+$/.test(text)) return '0'
  const value = Number(text)
  if (!Number.isFinite(value) || value < 0 || value > 100) return '0'
  return String(value)
}

/**
 * 保存前收敛灰度输入：绝不把清空输入框或输入小数/越界值静默改写成 `'0'` 关掉新布局。
 * - 合法整数：原样规范为 `0-100` 字符串（仅管理员明确输入 0 时返回 `'0'`）；
 * - 小数或越界有限数（如 `33.5`、`120`、`-5`）：四舍五入并 clamp 到 `[0, 100]`；
 * - 空串或非数字：回落到 `fallbackRaw`（加载时的原有效值，仍无效则回落 `'100'`）。
 */
export function normalizeRolloutPercentForSave(raw: unknown, fallbackRaw?: unknown): string {
  const text = String(raw ?? '').trim()
  if (text !== '') {
    const parsed = Number(text)
    if (Number.isFinite(parsed)) {
      return String(Math.min(100, Math.max(0, Math.round(parsed))))
    }
  }
  const fallbackText = String(fallbackRaw ?? '').trim()
  if (fallbackText !== '') {
    const fallbackNum = Number(fallbackText)
    if (Number.isFinite(fallbackNum)) {
      return String(Math.min(100, Math.max(0, Math.round(fallbackNum))))
    }
  }
  return '100'
}

/**
 * 老库 `legacy` 归一后保存时，计算需要成对补推的布局配置 key。
 * 只要本次待保存列表包含 mode 或 rollout 任意一项，就补齐缺失的另一项，防止
 * 「只写 mode 漏写归一后的 rollout=100」或「只写 rollout 漏写 mode=enabled」。
 */
export function collectLegacyLayoutSyncKeys(
  updateKeys: Iterable<string>,
  legacyNormalized: boolean,
): string[] {
  if (!legacyNormalized) return []
  const keys = new Set(updateKeys)
  const hasMode = keys.has(PROMPT_LAYOUT_MODE_KEY)
  const hasRollout = keys.has(PROMPT_LAYOUT_ROLLOUT_KEY)
  if (!hasMode && !hasRollout) return []
  const missing: string[] = []
  if (!hasMode) missing.push(PROMPT_LAYOUT_MODE_KEY)
  if (!hasRollout) missing.push(PROMPT_LAYOUT_ROLLOUT_KEY)
  return missing
}

export function normalizePromptLayoutConfig(
  modeRaw: unknown,
  rolloutRaw: unknown,
): NormalizedPromptLayout {
  const mode = String(modeRaw ?? '').trim().toLowerCase()
  if (mode === 'observe') {
    return { mode: 'observe', rollout: normalizeRolloutPercent(rolloutRaw), legacyNormalized: false }
  }
  if (mode === 'enabled') {
    return { mode: 'enabled', rollout: normalizeRolloutPercent(rolloutRaw), legacyNormalized: false }
  }
  // legacy / 空 / 非法：legacy 已下线，统一按全量启用。
  return { mode: 'enabled', rollout: '100', legacyNormalized: true }
}
