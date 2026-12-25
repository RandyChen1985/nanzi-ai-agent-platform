/**
 * Token 数量展示：大数用 K / M / B，小数以千分位显示。
 */

const COMPACT_THRESHOLD = 1_000_000

function trimDecimals(value: number, decimals = 2): string {
  const fixed = value.toFixed(decimals)
  // 只在真有小数位时去尾零：`decimals = 0` 拿到的是 "590" 这种纯整数，
  // 再按 `/\.?0+$/` 削一次就变成 "59"——590K 会显示成 59K（少一个数量级）。
  return fixed.includes('.') ? fixed.replace(/\.?0+$/, '') : fixed
}

export function normalizeTokenCount(value: number | null | undefined): number {
  if (value == null || Number.isNaN(value)) return 0
  return Math.max(0, Math.round(value))
}

/** 完整千分位，如 1,234,567 */
export function formatTokenFull(value: number | null | undefined): string {
  return normalizeTokenCount(value).toLocaleString('zh-CN')
}

/** 紧凑展示：≥10K 用 K（≥100K 取整）、≥1M 用 M、≥1B 用 B，否则千分位 */
export function formatTokenCompact(value: number | null | undefined): string {
  const num = normalizeTokenCount(value)
  if (num >= 1_000_000_000) {
    return `${trimDecimals(num / 1_000_000_000)}B`
  }
  if (num >= 1_000_000) {
    return `${trimDecimals(num / 1_000_000)}M`
  }
  if (num >= 10_000) {
    return `${trimDecimals(num / 1_000, num >= 100_000 ? 0 : 1)}K`
  }
  return formatTokenFull(num)
}

/** 图表坐标轴：与紧凑格式一致 */
export function formatTokenAxis(value: number | null | undefined): string {
  return formatTokenCompact(value)
}

/** 紧凑格式与完整数字不同时，可展示副标题 */
export function shouldShowTokenFullHint(value: number | null | undefined): boolean {
  const num = normalizeTokenCount(value)
  return num >= COMPACT_THRESHOLD
}

/** 输入框下方提示：约合 X M / X B */
export function formatTokenInputHint(value: number | null | undefined): string {
  const num = normalizeTokenCount(value)
  if (num <= 0) return ''
  if (num >= 1_000_000_000) {
    return `约合 ${trimDecimals(num / 1_000_000_000)}B Token（${formatTokenFull(num)}）`
  }
  if (num >= 1_000_000) {
    return `约合 ${trimDecimals(num / 1_000_000)}M Token（${formatTokenFull(num)}）`
  }
  if (num >= 10_000) {
    return `约合 ${trimDecimals(num / 1_000, num >= 100_000 ? 0 : 1)}K Token（${formatTokenFull(num)}）`
  }
  return `共 ${formatTokenFull(num)} Token`
}

/**
 * 消息底部用量展示，如 "12.4K tok"、"82.1K tok"、"520 tok"
 */
export function formatTokenUsageAmount(value: number | null | undefined): string {
  const num = normalizeTokenCount(value)
  if (num >= 1_000_000_000) {
    return `${trimDecimals(num / 1_000_000_000, 1)}B tok`
  }
  if (num >= 1_000_000) {
    return `${trimDecimals(num / 1_000_000, 1)}M tok`
  }
  if (num >= 1_000) {
    return `${trimDecimals(num / 1_000, 1)}K tok`
  }
  return `${num} tok`
}

/**
 * 一条消息里图像工具（generate_image / edit_image）的累计消耗。
 *
 * **刻意不并进 `total_tokens`**：那个数字全站按 LLM token 口径统计，月度配额也按它扣，
 * 把图片混进去会让「消息上显示的用量」和「配额实际消耗」变成两套算法。所以单独记一份，
 * 在 tooltip 与调用明细里说明。
 */
export interface MessageImageUsage {
  /** 调用次数（一次 n=2 算一次调用） */
  calls: number;
  /** 实际出图张数 */
  images: number;
  /** 请求张数：与 images 不等时说明有一张没出来 */
  requested: number;
  /** 上游折算的图片 token 合计；上游不返回 usage 时为 0 */
  tokens: number;
  /** 最近一次请求的尺寸 */
  size?: string;
}

/**
 * 图片消耗的补充说明，接在 `formatTokenUsageTooltip` 后面。
 *
 * 没有图片消耗时返回空串——绝大多数消息没有，不能平白多一行。
 */
export function formatImageUsageLine(
  usage?: MessageImageUsage | null,
): string {
  if (!usage || !usage.calls) return "";
  const parts = [
    usage.requested > usage.images
      ? `出图 ${usage.images}/${usage.requested} 张`
      : `出图 ${usage.images} 张`,
    `${usage.calls} 次调用`,
  ];
  if (usage.tokens > 0) parts.push(`${formatTokenFull(usage.tokens)} tok`);
  if (usage.size) parts.push(usage.size);
  return `图片：${parts.join(" · ")}`;
}

/**
 * 消息底部用量悬浮提示（包含详细的输入、输出明细及总用量）
 */
export function formatTokenUsageTooltip(
  promptTokens?: number | null,
  completionTokens?: number | null,
  totalTokens?: number | null,
  /**
   * 图片消耗的补充行（`formatImageUsageLine` 的返回值）。
   * 单独一行而不是并进总数：图片不计入 total_tokens，见 `MessageImageUsage` 的说明。
   */
  imageLine?: string,
): string {
  const inTok = normalizeTokenCount(promptTokens)
  const outTok = normalizeTokenCount(completionTokens)
  const total = normalizeTokenCount(totalTokens ?? (inTok + outTok))
  const lines = [
    `Token 用量：${formatTokenFull(total)} tok（输入: ${formatTokenFull(inTok)} / 输出: ${formatTokenFull(outTok)}）`,
  ]
  if (imageLine) lines.push(imageLine)
  lines.push("点击查看详细统计指标")
  return lines.join("\n")
}

export interface TokenIoRatio {
  /** 输入占比（0~100 数值，用于进度条宽度） */
  promptPercent: number;
  /** 输出占比（0~100 数值，用于进度条宽度） */
  completionPercent: number;
  /** 输入占比展示文案（保留两位小数，极小非零值兜底） */
  promptText: string;
  /** 输出占比展示文案（保留两位小数，极小非零值兜底） */
  completionText: string;
  /** 组合标签文案，如 "入 99.56% · 出 0.44%" */
  label: string;
}

/**
 * 计算输入 / 输出 Token 占比（保留两位小数，万分比定点计算保证和为 100.00%）。
 *
 * 当一侧大于 0 但占比极小、四舍五入后会被压成 0.00% 时（占比 ≤ 0.005%），
 * 兜底展示为 `<0.01%` 与 `>99.99%`，避免让用户误以为完全没有输入或输出。
 */
export function formatTokenIoRatio(
  promptTokens?: number | null,
  completionTokens?: number | null,
): TokenIoRatio {
  const prompt = normalizeTokenCount(promptTokens)
  const completion = normalizeTokenCount(completionTokens)
  const sum = prompt + completion

  if (sum <= 0) {
    return {
      promptPercent: 0,
      completionPercent: 0,
      promptText: "0.00%",
      completionText: "0.00%",
      label: "入 0.00% · 出 0.00%",
    }
  }

  if (completion === 0) {
    return {
      promptPercent: 100,
      completionPercent: 0,
      promptText: "100.00%",
      completionText: "0.00%",
      label: "入 100.00% · 出 0.00%",
    }
  }

  if (prompt === 0) {
    return {
      promptPercent: 0,
      completionPercent: 100,
      promptText: "0.00%",
      completionText: "100.00%",
      label: "入 0.00% · 出 100.00%",
    }
  }

  const promptPercent = Number(((prompt / sum) * 100).toFixed(4))
  const completionPercent = Number((100 - promptPercent).toFixed(4))

  const promptBp = Math.round((prompt / sum) * 10000)
  const completionBp = 10000 - promptBp

  let promptText: string
  let completionText: string
  if (promptBp === 10000) {
    promptText = ">99.99%"
    completionText = "<0.01%"
  } else if (completionBp === 10000) {
    promptText = "<0.01%"
    completionText = ">99.99%"
  } else {
    promptText = `${(promptBp / 100).toFixed(2)}%`
    completionText = `${(completionBp / 100).toFixed(2)}%`
  }

  return {
    promptPercent,
    completionPercent,
    promptText,
    completionText,
    label: `入 ${promptText} · 出 ${completionText}`,
  }
}

