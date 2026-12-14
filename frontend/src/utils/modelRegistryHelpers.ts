/**
 * 模型管理页（ModelRegistry.vue）展示与过滤辅助纯函数：
 * - 思考能力摘要胶囊文案
 * - 系统默认角色角标（默认对话 / 识图兜底 / 全局向量）
 * - 供应商模型发现列表实时搜索过滤
 */

export interface ModelThinkingLike {
  type?: string
  thinking_enable?: boolean | null
  thinking_only?: boolean | null
  reasoning_effort?: string | null
}

const EFFORT_SHORT_LABEL: Record<string, string> = {
  none: '无',
  minimal: '极低',
  low: '低',
  medium: '中',
  high: '高',
  xhigh: '极高',
}

/** 列表行展示的思考能力短文案；Embedding / STT 或未启用思考时返回空串。 */
export function formatThinkingSummary(model: ModelThinkingLike): string {
  if (model.type === 'embedding' || model.type === 'stt' || !model.thinking_enable) return ''
  if (model.thinking_only) return '思考·强制'
  const effort = String(model.reasoning_effort || '').trim().toLowerCase()
  if (effort && EFFORT_SHORT_LABEL[effort]) {
    return `思考·${EFFORT_SHORT_LABEL[effort]}`
  }
  return '思考·可切换'
}

export interface SystemDefaultModelNames {
  llm?: string
  multimodal?: string
  embedding?: string
  stt?: string
}

export interface ModelRoleBadge {
  text: string
  tone: 'primary' | 'violet' | 'emerald' | 'cyan'
}

/** 角标配色：`ModelRoleBadge.tone` 到色板的唯一映射，三处列表渲染共用。
 *
 * 之前三处模板各自硬写 `bg-primary/10 text-primary-dark`，`tone` 字段没有任何消费者，
 * 于是「识图兜底」「全局向量」「默认语音」全都显示成默认对话的蓝色——加了新角色也看不出来。
 */
export function modelRoleBadgeClass(tone: ModelRoleBadge['tone'] | undefined): string {
  if (tone === 'violet') return 'bg-violet-50 text-violet-700'
  if (tone === 'emerald') return 'bg-emerald-50 text-emerald-700'
  if (tone === 'cyan') return 'bg-cyan-50 text-cyan-700'
  return 'bg-primary/10 text-primary-dark'
}

/** 根据系统配置里的默认模型名，返回当前模型承担的系统角色角标。 */
export function getModelSystemRoleBadges(
  model: { name?: string; model_id?: string; type?: string },
  defaults: SystemDefaultModelNames,
): ModelRoleBadge[] {
  const badges: ModelRoleBadge[] = []
  const candidates = new Set(
    [model.name, model.model_id]
      .map((v) => String(v || '').trim().toLowerCase())
      .filter(Boolean),
  )
  if (!candidates.size) return badges

  const match = (target?: string) => {
    const t = String(target || '').trim().toLowerCase()
    return Boolean(t && candidates.has(t))
  }

  if (model.type !== 'embedding' && model.type !== 'stt' && match(defaults.llm)) {
    badges.push({ text: '默认对话', tone: 'primary' })
  }
  if (model.type === 'multimodal' && match(defaults.multimodal)) {
    badges.push({ text: '识图兜底', tone: 'violet' })
  }
  if (model.type === 'embedding' && match(defaults.embedding)) {
    badges.push({ text: '全局向量', tone: 'emerald' })
  }
  if (model.type === 'stt' && match(defaults.stt)) {
    badges.push({ text: '默认语音', tone: 'cyan' })
  }
  return badges
}

/** 对供应商返回的发现模型列表按名称或 model_id 实时过滤。 */
export function filterDiscoveredModels<T extends { name?: string; model_id: string }>(
  items: T[],
  query: string,
): T[] {
  const q = query.trim().toLowerCase()
  if (!q) return items
  return items.filter(
    (item) =>
      item.model_id.toLowerCase().includes(q)
      || String(item.name || '').toLowerCase().includes(q),
  )
}
