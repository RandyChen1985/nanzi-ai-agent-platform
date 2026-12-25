/**
 * 模型管理页（ModelRegistry.vue）展示与过滤辅助纯函数：
 * - 思考能力摘要胶囊文案
 * - 系统默认角色角标（默认对话 / 识图兜底 / 全局向量）
 * - 供应商模型发现列表实时搜索过滤
 * - 按模型名推断类型（发现列表的类型徽章 + 选中后自动填类型）
 */

export interface ModelThinkingLike {
  type?: string
  thinking_enable?: boolean | null
  thinking_only?: boolean | null
  reasoning_effort?: string | null
}

/** 平台支持的模型类型（与后端 `ModelType` 字面量、模型管理下拉保持一致）。 */
export type ModelTypeGuess = 'llm' | 'multimodal' | 'embedding' | 'stt'

/** 一次类型推断的结果；`matched` 为 false 表示未命中规则、走了 LLM 兜底。 */
export interface ModelTypeInference {
  type: ModelTypeGuess
  matched: boolean
  /** 面向界面的命中说明，直接可读（未命中时为兜底说明）。 */
  reason: string
}

/**
 * 按模型名推断类型。**顺序即优先级**，先命中先返回。
 *
 * 为什么只能推断：上游 `/v1/models` 标准字段只有 `id / object / created / owned_by`，
 * 没有类型；部分网关多给 `supported_endpoint_types`，但实测不可靠——yovole 上 30 个
 * 模型全是 `["openai"]`（连 `bge-m3`、`qwen3-asr-1.7b` 也是），evs 上 `bge-m3` 标了
 * `embeddings` 而 `Qwen3-Embedding-8B` 没标。所以只能按名字猜，允许误判：
 * 徽章只做提示，用户仍可在「模型类型」里改；未命中不自动填（避免把用户的选择改错）。
 */
export const MODEL_TYPE_RULES: ReadonlyArray<{
  type: Exclude<ModelTypeGuess, 'llm'>
  reason: string
  pattern: RegExp
}> = [
  {
    type: 'stt',
    reason: 'asr / whisper / sensevoice 等关键词',
    pattern: /whisper|(^|[-_/])asr([-_/]|$)|sensevoice|paraformer|transcrib|speech-to-text/i,
  },
  {
    type: 'embedding',
    reason: 'bge / embedding / e5 / gte / m3e 等关键词',
    pattern: /(^|[-_/])bge|embedding|(^|[-_/])e5([-_]|$)|(^|[-_/])gte([-_]|$)|m3e|jina-embed/i,
  },
  {
    type: 'multimodal',
    reason: '-vl / vision / omni / gpt-4o / gemini 等关键词',
    // vision / omni 必须带边界：裸子串会把 supervision-1、visionary-x、omniscient-7b
    // 这类名字误判成多模态，而这些多半是普通文本模型或工具库。
    pattern: /(^|[-_])vl([-_]|$)|(^|[-_/])vision([-_/]|$)|(^|[-_/])omni([-_/]|$)|llava|internvl|gpt-4o|gpt-4\.1|gemini|claude-3/i,
  },
]

/** 按模型名推断类型；未命中规则时兜底 LLM 且 `matched` 为 false。 */
export function inferModelType(modelId: string | null | undefined): ModelTypeInference {
  const name = String(modelId || '').trim()
  if (name) {
    for (const rule of MODEL_TYPE_RULES) {
      if (rule.pattern.test(name)) {
        return { type: rule.type, matched: true, reason: rule.reason }
      }
    }
  }
  return { type: 'llm', matched: false, reason: '未命中任何规则 → 兜底 LLM' }
}

/**
 * 允许「选中即自动改写模型类型」的类型：只有不填就根本用不起来的两种。
 *
 * 多模态刻意排除在外——`gpt-4o` / `claude-3` / `gemini` 这类模型在平台里常被直接当
 * 主对话模型用（`llm_model_name` 的候选本来就放行多模态），自动把它改成「多模态」
 * 会让「我只是想选个对话模型」的人莫名其妙；这类只标徽章提示，类型仍由用户决定。
 */
export const MODEL_TYPE_AUTO_FILL: ReadonlySet<ModelTypeGuess> = new Set<ModelTypeGuess>([
  'embedding',
  'stt',
])

/** 这次推断是否应该顺手把「模型类型」填好（命中规则 + 该类型适合自动填）。 */
export function shouldAutoFillModelType(inference: ModelTypeInference): boolean {
  return inference.matched && MODEL_TYPE_AUTO_FILL.has(inference.type)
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

export type ModelApiProtocolId = 'chat_completions' | 'responses'
export type ModelApiProtocolProbeStatus = 'queued' | 'pending' | 'ok' | 'error'

export interface ModelApiProtocolProbeResultLike {
  status: ModelApiProtocolProbeStatus
  httpStatus: number | null
  elapsedMs: number | null
  message: string
}

export interface ModelApiProtocolProbeMapLike {
  chat_completions: ModelApiProtocolProbeResultLike
  responses: ModelApiProtocolProbeResultLike
}

export interface ModelApiProtocolProbeVerdict {
  tone: 'info' | 'ok' | 'warn'
  title: string
  detail: string
  switchTo: ModelApiProtocolId | null
}

/** 只有明确的「接口不存在 / 方法不允许 / 未实现」才能证明协议不被支持。 */
export function isDefinitiveProtocolUnsupportedStatus(httpStatus: number | null): boolean {
  return httpStatus === 404 || httpStatus === 405 || httpStatus === 501
}

/**
 * 检测完成后唯一允许自动切换协议的入口。
 *
 * 一边成功、另一边失败并不自动说明另一种协议不可用：429、超时、5xx、鉴权错误
 * 都可能是临时/配置问题。只有失败侧给出 404/405/501 这个确定信号时才能切换。
 */
export function resolveModelApiProtocolSwitch(
  probe: ModelApiProtocolProbeMapLike | null | undefined,
): ModelApiProtocolId | null {
  if (!probe) return null
  const chatOk = probe.chat_completions.status === 'ok'
  const responsesOk = probe.responses.status === 'ok'
  if (
    chatOk
    && !responsesOk
    && isDefinitiveProtocolUnsupportedStatus(probe.responses.httpStatus)
  ) {
    return 'chat_completions'
  }
  if (
    responsesOk
    && !chatOk
    && isDefinitiveProtocolUnsupportedStatus(probe.chat_completions.httpStatus)
  ) {
    return 'responses'
  }
  return null
}

/** 生成协议检测的结论文案与切换建议；组件只负责展示与按 switchTo 落选择。 */
export function resolveModelApiProtocolProbeVerdict(
  probe: ModelApiProtocolProbeMapLike,
  selectedProtocol: ModelApiProtocolId,
  probing: boolean,
): ModelApiProtocolProbeVerdict {
  if (probing) {
    return {
      tone: 'info',
      title: '正在确认可用协议…',
      detail: '先试 Chat Completions，再试 Responses；不会改动当前选择。',
      switchTo: null,
    }
  }

  const chat = probe.chat_completions
  const responses = probe.responses
  const chatOk = chat.status === 'ok'
  const responsesOk = responses.status === 'ok'
  const switchTo = resolveModelApiProtocolSwitch(probe)

  if (chatOk && responsesOk) {
    return {
      tone: 'ok',
      title: '两种协议都可用',
      detail: `保留当前选择：${selectedProtocol === 'responses' ? 'Responses' : 'Chat Completions'}。`,
      switchTo,
    }
  }
  if (chatOk) {
    if (!isDefinitiveProtocolUnsupportedStatus(responses.httpStatus)) {
      return {
        tone: 'warn',
        title: '无法判定，协议未更改',
        detail: 'Chat Completions 检测成功，但 Responses 未通过（限流、超时或服务端错误等不能说明协议不支持），未切换协议，请稍后重新检测。',
        switchTo,
      }
    }
    if (selectedProtocol !== 'chat_completions') {
      return {
        tone: 'warn',
        title: '当前选择与检测结果不一致',
        detail: '检测显示仅 Chat Completions 可用；当前仍选择 Responses，请改回或重新检测。',
        switchTo,
      }
    }
    return {
      tone: 'ok',
      title: '仅 Chat Completions 可用',
      detail: 'Responses 未通过，已采用 Chat Completions。',
      switchTo,
    }
  }
  if (responsesOk) {
    if (!isDefinitiveProtocolUnsupportedStatus(chat.httpStatus)) {
      return {
        tone: 'warn',
        title: '无法判定，协议未更改',
        detail: 'Responses 检测成功，但 Chat Completions 未通过（限流、超时或服务端错误等不能说明协议不支持），未切换协议，请稍后重新检测。',
        switchTo,
      }
    }
    if (selectedProtocol !== 'responses') {
      return {
        tone: 'warn',
        title: '当前选择与检测结果不一致',
        detail: '检测显示仅 Responses 可用；当前仍选择 Chat Completions，请切换或重新检测。',
        switchTo,
      }
    }
    return {
      tone: 'ok',
      title: '仅 Responses 可用',
      detail: 'Chat Completions 未通过，已为你切换到 Responses。',
      switchTo,
    }
  }
  if (
    isDefinitiveProtocolUnsupportedStatus(chat.httpStatus)
    && isDefinitiveProtocolUnsupportedStatus(responses.httpStatus)
  ) {
    return {
      tone: 'warn',
      title: '两种协议都未通过',
      detail: '请检查 API Base URL、模型 ID 或网关支持的接口。',
      switchTo,
    }
  }
  const bothAuthFailed = (
    (chat.httpStatus === 401 || chat.httpStatus === 403)
    && (responses.httpStatus === 401 || responses.httpStatus === 403)
  )
  if (bothAuthFailed) {
    return {
      tone: 'warn',
      title: '无法判定，协议未更改',
      detail: '两个请求都鉴权失败，鉴权问题不能说明协议不支持。请检查 API Key 后再检测。',
      switchTo,
    }
  }
  return {
    tone: 'warn',
    title: '无法判定，协议未更改',
    detail: '两个协议都没有成功，但错误不足以判断是否支持。请先修正配置后重试。',
    switchTo,
  }
}

/** 菜单方向键循环取下一项；返回 null 表示该按键不归菜单处理。 */
export function resolveModelActionMenuFocusIndex(
  key: string,
  currentIndex: number,
  count: number,
): number | null {
  if (count <= 0) return null
  const index = currentIndex >= 0 && currentIndex < count ? currentIndex : -1
  if (key === 'ArrowDown') return index < 0 ? 0 : (index + 1) % count
  if (key === 'ArrowUp') return index < 0 ? count - 1 : (index - 1 + count) % count
  if (key === 'Home') return 0
  if (key === 'End') return count - 1
  return null
}
