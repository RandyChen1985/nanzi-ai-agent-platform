/**
 * 公开会话分享页阅读与打印排版偏好（复用聊天日志同源的 10 套样式预设）。
 *
 * 刻意保持零运行时依赖与纯本地 UI 存储（隐私模式/第三方 iframe 下 localStorage
 * 被拦截时静默降级），绝不涉及任何鉴权或访问令牌。
 */
import {
  CHAT_LOG_READING_STYLES,
  getChatLogReadingStyle,
  type ChatLogReadingSize,
  type ChatLogReadingStyleId,
  type ChatLogReadingStyleOption,
} from './chatLogReadingStyle'

export {
  CHAT_LOG_READING_STYLES as SHARE_READING_STYLES,
  getChatLogReadingStyle as getShareReadingStyle,
  type ChatLogReadingSize as ShareReadingSize,
  type ChatLogReadingStyleId as ShareReadingStyleId,
  type ChatLogReadingStyleOption as ShareReadingStyleOption,
}

export interface ShareReadingPrefs {
  styleId: ChatLogReadingStyleId
  size: ChatLogReadingSize
  /** 隐藏每轮左上角编号与时间栏（屏幕阅读与打印同步生效） */
  hideTurnNo: boolean
  /** 隐藏提问与 AI 圆形头像，切换为更纯净的文档流 */
  hideAvatars: boolean
  /** 隐藏底部只读快照说明条 */
  hideFooter: boolean
}

export const SHARE_READING_PREFS_KEY = 'nanzi_share_conversation_reading_prefs'

export const DEFAULT_SHARE_READING_PREFS: ShareReadingPrefs = {
  styleId: 'default',
  size: 'normal',
  hideTurnNo: false,
  hideAvatars: false,
  hideFooter: false,
}

const VALID_STYLE_IDS = new Set<string>(CHAT_LOG_READING_STYLES.map((item) => item.id))
const VALID_SIZES = new Set<string>(['compact', 'normal', 'comfort'])

export function normalizeShareReadingPrefs(raw: unknown): ShareReadingPrefs {
  if (!raw || typeof raw !== 'object') {
    return { ...DEFAULT_SHARE_READING_PREFS }
  }
  const obj = raw as Record<string, unknown>
  const styleId = VALID_STYLE_IDS.has(String(obj.styleId || ''))
    ? (String(obj.styleId) as ChatLogReadingStyleId)
    : DEFAULT_SHARE_READING_PREFS.styleId
  const size = VALID_SIZES.has(String(obj.size || ''))
    ? (String(obj.size) as ChatLogReadingSize)
    : DEFAULT_SHARE_READING_PREFS.size
  return {
    styleId,
    size,
    hideTurnNo: Boolean(obj.hideTurnNo),
    hideAvatars: Boolean(obj.hideAvatars),
    hideFooter: Boolean(obj.hideFooter),
  }
}

export function readShareReadingPrefs(storage?: Storage | null): ShareReadingPrefs {
  const target = storage === undefined
    ? (typeof localStorage === 'undefined' ? null : localStorage)
    : storage
  if (!target) return { ...DEFAULT_SHARE_READING_PREFS }
  try {
    const raw = target.getItem(SHARE_READING_PREFS_KEY)
    if (!raw) return { ...DEFAULT_SHARE_READING_PREFS }
    return normalizeShareReadingPrefs(JSON.parse(raw))
  } catch {
    return { ...DEFAULT_SHARE_READING_PREFS }
  }
}

export function saveShareReadingPrefs(prefs: ShareReadingPrefs, storage?: Storage | null): void {
  const target = storage === undefined
    ? (typeof localStorage === 'undefined' ? null : localStorage)
    : storage
  if (!target) return
  try {
    target.setItem(
      SHARE_READING_PREFS_KEY,
      JSON.stringify(normalizeShareReadingPrefs(prefs)),
    )
  } catch {
    // 隐私模式或第三方 iframe 禁止写 storage 时静默忽略
  }
}

/** 从 URL query（如 `?style=editorial`）解析合法样式 ID，非法或缺失返回 null。 */
export function resolveStyleIdFromQuery(value: unknown): ChatLogReadingStyleId | null {
  const raw = Array.isArray(value) ? value[0] : value
  const candidate = String(raw || '').trim()
  if (!candidate || !VALID_STYLE_IDS.has(candidate)) return null
  return candidate as ChatLogReadingStyleId
}

/**
 * 构造带当前排版样式的分享链接：
 * - `default` 时移除 `style` 参数保持链接整洁；
 * - 显式只增删 `style`，绝不写入任何访问令牌参数。
 */
export function buildStyledShareUrl(currentHref: string, styleId: ChatLogReadingStyleId): string {
  try {
    const parsed = new URL(currentHref)
    if (styleId === 'default') {
      parsed.searchParams.delete('style')
    } else {
      parsed.searchParams.set('style', styleId)
    }
    return parsed.toString()
  } catch {
    return currentHref
  }
}

export interface SharedMarkdownExportTurn {
  index: number
  question: string
  answer: string
  stamp?: string
}

export interface SharedMarkdownExportPayload {
  title: string
  ownerDisplay?: string
  agentName?: string
  conversationAtText?: string
  turns: SharedMarkdownExportTurn[]
}

/** 将公开分享快照整理为可直接粘贴到飞书文档 / Notion 或保存为 .md 的 Markdown 文档。 */
export function buildSharedConversationMarkdown(payload: SharedMarkdownExportPayload): string {
  const title = String(payload.title || '').trim() || '会话分享'
  const lines: string[] = [`# ${title}`, '']
  const metaParts: string[] = []
  if (payload.ownerDisplay?.trim()) metaParts.push(`分享人：${payload.ownerDisplay.trim()}`)
  if (payload.agentName?.trim()) metaParts.push(`智能体：${payload.agentName.trim()}`)
  if (payload.conversationAtText?.trim()) metaParts.push(`对话时间：${payload.conversationAtText.trim()}`)
  metaParts.push(`轮次：${payload.turns.length} 轮问答`)
  lines.push(`> ${metaParts.join(' · ')}`, '')

  for (const turn of payload.turns) {
    const stampSuffix = turn.stamp?.trim() ? ` · ${turn.stamp.trim()}` : ''
    lines.push(`## 第 ${turn.index} 轮${stampSuffix}`, '')
    if (turn.question?.trim()) {
      lines.push('### 提问', '', turn.question.trim(), '')
    }
    lines.push('### 回答', '', turn.answer?.trim() || '_（这一轮没有回答正文）_', '')
  }

  return `${lines.join('\n').trimEnd()}\n`
}

export function buildSharedMarkdownFilename(title: string): string {
  const safe = String(title || '')
    .trim()
    .replace(/[\\/:*?"<>|\r\n]+/g, '-')
    .replace(/\s+/g, ' ')
    .slice(0, 60)
    .trim()
  return `${safe || '会话分享'}.md`
}

