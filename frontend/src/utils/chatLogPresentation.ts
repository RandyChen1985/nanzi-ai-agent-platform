import type { ProcessTimelineItem } from '@/utils/processTimeline'

export type ChatLogStatusTone = 'success' | 'error' | 'cancelled' | 'pending' | 'running' | 'default'

export interface ChatLogStatusMeta {
  label: string
  tone: ChatLogStatusTone
  dotClass: string
  textClass: string
  pillClass: string
}

const STATUS_META_MAP: Record<string, ChatLogStatusMeta> = {
  success: {
    label: '成功',
    tone: 'success',
    dotClass: 'bg-emerald-500',
    textClass: 'text-emerald-700',
    pillClass: 'bg-emerald-50 text-emerald-700 border-emerald-200/80',
  },
  error: {
    label: '异常',
    tone: 'error',
    dotClass: 'bg-red-500',
    textClass: 'text-red-600',
    pillClass: 'bg-red-50 text-red-600 border-red-200/80',
  },
  cancelled: {
    label: '已取消',
    tone: 'cancelled',
    dotClass: 'bg-slate-400',
    textClass: 'text-slate-600',
    pillClass: 'bg-slate-100 text-slate-600 border-slate-200',
  },
  interrupted: {
    label: '已中断',
    tone: 'cancelled',
    dotClass: 'bg-slate-400',
    textClass: 'text-slate-600',
    pillClass: 'bg-slate-100 text-slate-600 border-slate-200',
  },
  awaiting_user: {
    label: '待回答',
    tone: 'pending',
    dotClass: 'bg-amber-500',
    textClass: 'text-amber-700',
    pillClass: 'bg-amber-50 text-amber-700 border-amber-200/80',
  },
  awaiting_permission: {
    label: '待审批',
    tone: 'pending',
    dotClass: 'bg-amber-500',
    textClass: 'text-amber-700',
    pillClass: 'bg-amber-50 text-amber-700 border-amber-200/80',
  },
  awaiting_external_execution: {
    label: '待外部执行',
    tone: 'pending',
    dotClass: 'bg-amber-500',
    textClass: 'text-amber-700',
    pillClass: 'bg-amber-50 text-amber-700 border-amber-200/80',
  },
  running: {
    label: '执行中',
    tone: 'running',
    dotClass: 'bg-primary',
    textClass: 'text-primary',
    pillClass: 'bg-primary/10 text-primary border-primary/20',
  },
  pending: {
    label: '排队中',
    tone: 'running',
    dotClass: 'bg-primary',
    textClass: 'text-primary',
    pillClass: 'bg-primary/10 text-primary border-primary/20',
  },
}

const DEFAULT_STATUS_META: ChatLogStatusMeta = {
  label: '未知',
  tone: 'default',
  dotClass: 'bg-gray-400',
  textClass: 'text-gray-600',
  pillClass: 'bg-gray-100 text-gray-600 border-gray-200',
}

/** 统一中文化状态展示，避免 cancelled 等原样以全大写英文混排在中文状态旁。 */
export function getChatLogStatusMeta(status?: string | null): ChatLogStatusMeta {
  const normalized = (status || '').trim().toLowerCase()
  if (!normalized) return DEFAULT_STATUS_META
  const matched = STATUS_META_MAP[normalized]
  if (matched) return matched
  return {
    ...DEFAULT_STATUS_META,
    label: status!.trim(),
  }
}

export interface ParsedChatLogQuery {
  isAutomation: boolean
  taskId: string | null
  /** 列表与详情标题使用的可读摘要（自动化任务会剥离全局执行规则前缀）。 */
  displayText: string
  /** 若为自动化任务，分离出系统规则头与通知补充，便于详情区按需折叠展示。 */
  systemPrefix: string
  rawText: string
}

const TASK_CENTER_RULE_PREFIX = '【🌐 TaskCenter 自动化全局执行规则】'
const TASK_INSTRUCTION_RE = /【📋\s*任务执行指令\s*-\s*ID:\s*(\d+)】(?:@[^\n]*)?\s*\n?([\s\S]*)/
const NOTIFICATION_SUPPLEMENT_MARKERS = [
  '\n\n【📢',
  '\n\n【📨',
  '\n\n【🔔',
  '\n\n【通知',
]

function stripNotificationSupplement(text: string): string {
  let cutIndex = text.length
  for (const marker of NOTIFICATION_SUPPLEMENT_MARKERS) {
    const idx = text.indexOf(marker)
    if (idx !== -1 && idx < cutIndex) {
      cutIndex = idx
    }
  }
  return text.slice(0, cutIndex).trim()
}

/**
 * 解析聊天日志中的用户提问 / 自动化任务指令。
 *
 * TaskCenter 定时任务落库的 query 开头固定带 5 条「全局执行规则」样板文本，
 * 列表里若直接截断前 72 字，所有定时任务都会长得一模一样。
 * 这里提取出真正的任务指令正文与任务 ID，详情里保留完整原文可展开查看。
 */
/**
 * 附件上下文块的特征词。
 *
 * 聊天页把「上传的附件 / 选中的知识库 / 数据集 / 记忆」拼进用户提问（见
 * `useChatAttachments.appendAttachmentContext`），用 `\n\n---\n\n` 与用户正文隔开，
 * 展示时只渲染分隔符之前的部分。历史行里存的是**拼接后的全文**，聊天日志若直接
 * 显示，会把「其安全托管后的服务器绝对路径是：/app/data/upload/…」这种内部路径
 * 摆到审计页上——既读不懂，也是路径泄漏。
 */
const ATTACHMENT_CONTEXT_MARKERS = [
  '已挂载附件',
  '用户本轮已上传文件附件',
  '用户本轮已上传图片',
  '用户本轮已从服务器挂载图片',
  '用户本轮已挂载服务器本地',
  '用户本轮已选择知识库',
  '用户本轮已选择数据集',
  '用户本轮已调用生态技能工作流',
  '用户本轮挂载的技能「',
  '以下引用的是历史记忆',
  '其安全托管后的服务器绝对路径是',
]

const ATTACHMENT_CONTEXT_DIVIDER = '\n\n---\n\n'

/**
 * 剥掉用户提问尾部的「附件上下文块」，只留用户真正写下的正文。
 *
 * 按分隔符切段后逐段检查「紧接着分隔符的那一段」是否命中附件特征词：
 * - 避免用户自己写的 `---` 分隔线后跟普通文本被误裁；
 * - 用户自己写 `---` 且又挂载附件时，前面用户自写的 `---` 不会命中，只裁末尾附件块；
 * - 历史记忆正文里若自带 `---`，也能在真正的附件块起点一次性剥离干净。
 */
export function stripAttachmentContext(rawQuery?: string | null): string {
  const raw = rawQuery || ''
  if (!raw.includes(ATTACHMENT_CONTEXT_DIVIDER)) return raw
  const segments = raw.split(ATTACHMENT_CONTEXT_DIVIDER)
  for (let i = 1; i < segments.length; i++) {
    const seg = segments[i] || ''
    if (ATTACHMENT_CONTEXT_MARKERS.some((marker) => seg.includes(marker))) {
      return segments.slice(0, i).join(ATTACHMENT_CONTEXT_DIVIDER).trim()
    }
  }
  return raw
}

/** 日志页展示的附件卡片数据（从提问文本里解析，历史行没有结构化的 files 字段）。 */
export interface ParsedAttachmentHint {
  filename: string
  /** 服务器侧绝对路径；知识与数据集类附件为空串 */
  path: string
  kind: 'file' | 'image' | 'dir'
}

/**
 * 从提问文本里解析出用户附带的文件。
 *
 * 历史行只存拼接后的提问全文，没有结构化的 `files` 元数据（那是 Redis 消息里的字段，
 * 审计视图读不到别人的 Redis 历史），所以卡片只能从这段文本还原。
 * 文案模板来自 `useChatAttachments.appendAttachmentContext`，改动那边时这里要同步。
 */
export function parseAttachmentHints(rawQuery?: string | null): ParsedAttachmentHint[] {
  const raw = rawQuery || ''
  if (!raw) return []

  const patterns: Array<{ re: RegExp; kind: ParsedAttachmentHint['kind'] }> = [
    { re: /用户本轮已上传文件附件：(.+?)，其安全托管后的服务器绝对路径是：(.+?)。/g, kind: 'file' },
    { re: /用户本轮已(?:上传|从服务器挂载)图片：(.+?)，该图片已作为视觉多模态输入随消息一并发送（(?:托管|源)路径：(.+?)）/g, kind: 'image' },
    { re: /用户本轮已挂载服务器本地文件：(.+?)，其真实的绝对路径是：(.+?)。/g, kind: 'file' },
    { re: /用户本轮已挂载服务器本地目录：(.+?)，其真实的绝对路径是：(.+?)。/g, kind: 'dir' },
  ]

  const result: ParsedAttachmentHint[] = []
  const seen = new Set<string>()
  const push = (filename: string, path: string, kind: ParsedAttachmentHint['kind']) => {
    const name = filename.trim()
    if (!name) return
    const key = `${name}::${path.trim()}`
    if (seen.has(key)) return
    seen.add(key)
    result.push({ filename: name, path: path.trim(), kind })
  }

  for (const { re, kind } of patterns) {
    re.lastIndex = 0
    let match: RegExpExecArray | null
    while ((match = re.exec(raw)) !== null) {
      push(match[1] || '', match[2] || '', kind)
    }
  }

  // 正文里那行「📄 已挂载附件：<文件名>」没有路径：只有在上面没解析到同名文件时才补，
  // 避免同一个附件出现两张卡。
  const headerRe = /📄\s*已挂载附件：(.+)/g
  let headerMatch: RegExpExecArray | null
  while ((headerMatch = headerRe.exec(raw)) !== null) {
    const name = (headerMatch[1] || '').trim()
    if (!name) continue
    if (result.some((item) => item.filename === name)) continue
    push(name, '', 'file')
  }

  return result
}

export function parseChatLogQuery(rawQuery?: string | null): ParsedChatLogQuery {
  const rawText = stripAttachmentContext(rawQuery).trim()
  if (!rawText) {
    return {
      isAutomation: false,
      taskId: null,
      displayText: '(空提问)',
      systemPrefix: '',
      rawText: '',
    }
  }

  const hasGlobalRulePrefix = rawText.startsWith(TASK_CENTER_RULE_PREFIX)
  const instructionMatch = rawText.match(TASK_INSTRUCTION_RE)

  if (!hasGlobalRulePrefix && !instructionMatch) {
    return {
      isAutomation: false,
      taskId: null,
      displayText: rawText,
      systemPrefix: '',
      rawText,
    }
  }

  if (instructionMatch) {
    const taskId = instructionMatch[1] || null
    const body = stripNotificationSupplement(instructionMatch[2] || '')
    const matchIndex = instructionMatch.index ?? 0
    const systemPrefix = rawText.slice(0, matchIndex).trim()
    return {
      isAutomation: true,
      taskId,
      displayText: body || (taskId ? `定时任务 #${taskId}` : '定时自动化任务'),
      systemPrefix,
      rawText,
    }
  }

  // 仅有全局规则前缀（如极端截断或历史数据）时仍标为定时任务，去掉开头样板头
  const cleaned = rawText
    .replace(TASK_CENTER_RULE_PREFIX, '')
    .replace(/\s+/g, ' ')
    .trim()
  return {
    isAutomation: true,
    taskId: null,
    displayText: cleaned || '定时自动化任务',
    systemPrefix: TASK_CENTER_RULE_PREFIX,
    rawText,
  }
}

export function compactSingleLine(text: string, max = 72): string {
  const normalized = (text || '').replace(/\s+/g, ' ').trim()
  if (!normalized) return '(空提问)'
  return normalized.length > max ? `${normalized.slice(0, max)}…` : normalized
}

export interface TraceEventMeta {
  label: string
  badgeClass: string
}

export function getTraceEventMeta(eventType?: string | null): TraceEventMeta {
  switch (eventType) {
    case 'thought':
      return {
        label: '思考',
        badgeClass: 'bg-primary/10 text-primary border-primary/20',
      }
    case 'tool_call':
      return {
        label: '工具调用',
        badgeClass: 'bg-amber-50 text-amber-700 border-amber-200/80',
      }
    case 'tool_result':
      return {
        label: '工具返回',
        badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200/80',
      }
    case 'final_answer':
      return {
        label: '最终回复',
        badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200/80',
      }
    case 'error':
      return {
        label: '执行异常',
        badgeClass: 'bg-red-50 text-red-600 border-red-200/80',
      }
    default:
      return {
        label: eventType || '步骤',
        badgeClass: 'bg-gray-100 text-gray-600 border-gray-200',
      }
  }
}

export function formatDurationMs(ms?: number | null): string {
  if (ms == null || Number.isNaN(Number(ms))) return '-'
  const rounded = Math.round(Number(ms))
  if (rounded >= 10000) {
    // 先按整数换算到 0.1s 再格式化：直接写 (12450/1000).toFixed(1) 会因 12.45 的
    // 二进制表示略小于 12.45 而得到 "12.4"，与「12.45s 应显示 12.5s」的直觉不符。
    return `${(Math.round(rounded / 100) / 10).toFixed(1)}s`
  }
  return `${rounded}ms`
}

/** 从步骤字段提取一行可读摘要，用于折叠态轨迹卡片头部快速扫视。 */
export function summarizeTraceStep(step: {
  tool_name?: string | null
  error_message?: string | null
  tool_input?: unknown
  tool_output?: unknown
  event_type?: string | null
}): string {
  if (step.error_message) {
    return compactSingleLine(step.error_message, 84)
  }

  const pickText = (payload: unknown): string => {
    if (payload == null) return ''
    if (typeof payload === 'string') {
      const trimmed = payload.trim()
      if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
        try {
          return pickText(JSON.parse(trimmed))
        } catch {
          return trimmed
        }
      }
      return trimmed
    }
    if (typeof payload === 'object') {
      const obj = payload as Record<string, unknown>
      for (const key of ['thought', 'content', 'summary', 'answer', 'query', 'path', 'command', 'sql', 'url', 'message']) {
        const val = obj[key]
        if (typeof val === 'string' && val.trim()) {
          return val.trim()
        }
      }
      const keys = Object.keys(obj)
      if (keys.length) {
        return `{ ${keys.slice(0, 4).join(', ')}${keys.length > 4 ? ', …' : ''} }`
      }
    }
    return String(payload)
  }

  const text = pickText(step.tool_input) || pickText(step.tool_output)
  if (text) return compactSingleLine(text, 84)
  return step.tool_name ? `调用 ${step.tool_name}` : (step.event_type || '执行步骤')
}

/** 统计单轮 process_timeline 中实际发生的工具/步骤数（零额外请求）。 */
export function countTurnToolSteps(timeline?: ProcessTimelineItem[] | null): number {
  if (!Array.isArray(timeline) || timeline.length === 0) return 0
  let count = 0
  for (const item of timeline) {
    if (item.kind === 'log') {
      count += 1
    } else if (item.kind === 'text' && Array.isArray(item.children)) {
      count += item.children.length
    }
  }
  return count
}

/**
 * 聊天日志里的用户展示名：`用户名 · 真实姓名`。
 *
 * 两个都要：用户名是核对登录名 / 定位账号的唯一键，真实姓名才是「认人」的部分。
 * 只显示真实姓名时，同名、改名或外部同步的账号无法定位；只显示用户名时，审计页
 * 面对一屏 `demo2`、`zhangwei` 基本认不出是谁。
 *
 * 真实姓名缺失（账号没填）时只回落到用户名，不补「未知」之类的占位——那会让
 * 「没填姓名」看起来像一条数据错误；整行连用户名都没有时才是「匿名」。
 */
export function formatChatLogUserName(
  username?: string | null,
  realName?: string | null,
): string {
  const name = (username || '').trim()
  const real = (realName || '').trim()
  if (!name) return real || '匿名'
  if (!real || real === name) return name
  return `${name} · ${real}`
}
