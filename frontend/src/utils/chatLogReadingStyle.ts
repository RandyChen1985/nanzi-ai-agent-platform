/**
 * 聊天日志阅读与打印排版预设（仅服务于 `ChatLogs.vue`，不影响 AI 聊天页）。
 *
 * 刻意保持零运行时依赖，便于 Node 行为测试直接转译校验偏好读写与非法值回落。
 */

export type ChatLogReadingStyleId =
  | 'default'
  | 'editorial'
  | 'magazine'
  | 'notion'
  | 'executive'
  | 'warm'
  | 'violet'
  | 'tech'
  | 'official'
  | 'sage'

export type ChatLogReadingSize = 'compact' | 'normal' | 'comfort'

export interface ChatLogReadingPrefs {
  styleId: ChatLogReadingStyleId
  size: ChatLogReadingSize
  hideMeta: boolean
  /** 隐藏每轮顶部的「第 N 轮 · 时间」分隔带（屏幕阅读与打印同步生效） */
  hideTurnDivider: boolean
  /** 隐藏多轮会话中当前聚焦轮次的淡蓝高亮外框与底色 */
  hideTurnHighlight: boolean
}

export interface ChatLogReadingThumbPalette {
  bg: string
  q: string
  a: string
  aBorder: string
  h: string
  line: string
  tbl: string
  accent: string
  topBar?: string
  flatQ?: boolean
  qDark?: boolean
}

export interface ChatLogReadingStyleOption {
  id: ChatLogReadingStyleId
  name: string
  tag: string
  desc: string
  swatch: string
  thumb: ChatLogReadingThumbPalette
}

export const CHAT_LOG_READING_PREFS_KEY = 'nanzi_chat_logs_reading_prefs'

export const DEFAULT_CHAT_LOG_READING_PREFS: ChatLogReadingPrefs = {
  styleId: 'default',
  size: 'normal',
  hideMeta: false,
  hideTurnDivider: false,
  hideTurnHighlight: false,
}

export const CHAT_LOG_READING_STYLES: readonly ChatLogReadingStyleOption[] = [
  {
    id: 'default',
    name: '默认清雅',
    tag: '标准',
    desc: '经典蓝白对话气泡，清爽现代，适合日常排障审阅',
    swatch: '#1677ff',
    thumb: {
      bg: '#ffffff',
      q: '#1677ff',
      a: '#ffffff',
      aBorder: '#e5e7eb',
      h: '#0f172a',
      line: '#cbd5e1',
      tbl: '#f1f5f9',
      accent: '#1677ff',
    },
  },
  {
    id: 'editorial',
    name: '公文纪要',
    tag: '衬线',
    desc: '温润米纸与宋体三线表，去气泡框，适合正式归档打印',
    swatch: '#9f1239',
    thumb: {
      bg: '#fbf9f4',
      q: '#9f1239',
      a: '#fbf9f4',
      aBorder: '#e6dfd3',
      h: '#1c1917',
      line: '#d6cfc2',
      tbl: '#efeae0',
      accent: '#9f1239',
      flatQ: true,
    },
  },
  {
    id: 'magazine',
    name: '杂志专刊',
    tag: '翠墨',
    desc: '黛青卷首线与柔和斑马表，层次高级，适合对外汇报',
    swatch: '#0f766e',
    thumb: {
      bg: '#ffffff',
      q: '#ccfbf1',
      a: '#ffffff',
      aBorder: '#cde4df',
      h: '#134e4a',
      line: '#99f6e4',
      tbl: '#134e4a',
      accent: '#0f766e',
      topBar: '#0f766e',
    },
  },
  {
    id: 'notion',
    name: '极简文档',
    tag: '省墨',
    desc: '扁平 Q&A 技术文档流，无多余装饰，长文阅读与打印最干净',
    swatch: '#111827',
    thumb: {
      bg: '#ffffff',
      q: '#f3f4f6',
      a: '#ffffff',
      aBorder: 'transparent',
      h: '#111827',
      line: '#d1d5db',
      tbl: '#f3f4f6',
      accent: '#111827',
      flatQ: true,
    },
  },
  {
    id: 'executive',
    name: '商务报告',
    tag: '简报',
    desc: '深海藏青主题与渐变眉条，高对比表头，适合管理层周报',
    swatch: '#1e3a8a',
    thumb: {
      bg: '#ffffff',
      q: '#1e3a8a',
      a: '#ffffff',
      aBorder: '#cbd5e1',
      h: '#1e3a8a',
      line: '#bfdbfe',
      tbl: '#1e3a8a',
      accent: '#1e3a8a',
      topBar: '#1e3a8a',
    },
  },
  {
    id: 'warm',
    name: '暖纸护眼',
    tag: '书卷',
    desc: '低对比暖羊皮纸与琥珀棕点缀，深度阅读长对话不刺眼',
    swatch: '#b45309',
    thumb: {
      bg: '#f7f2e8',
      q: '#b45309',
      a: '#fcf9f2',
      aBorder: '#e3d8c3',
      h: '#451a03',
      line: '#d6c7ad',
      tbl: '#efe5d2',
      accent: '#b45309',
    },
  },
  {
    id: 'violet',
    name: '紫韵书笺',
    tag: '雅紫',
    desc: '淡薰衣草纸面与柔紫渐变顶线，优雅精致，适合产品与创意方案',
    swatch: '#6d28d9',
    thumb: {
      bg: '#ffffff',
      q: '#7c3aed',
      a: '#fefdff',
      aBorder: '#ddd6fe',
      h: '#4c1d95',
      line: '#c4b5fd',
      tbl: '#ede9fe',
      accent: '#6d28d9',
      topBar: 'linear-gradient(90deg, #7c3aed, #ec4899)',
    },
  },
  {
    id: 'tech',
    name: '极客终端',
    tag: '工程',
    desc: '冷灰蓝底与碳黑等宽提问条、深色表头，适合研发排障与代码评审',
    swatch: '#0284c7',
    thumb: {
      bg: '#f8fafc',
      q: '#0f172a',
      qDark: true,
      a: '#ffffff',
      aBorder: '#cbd5e1',
      h: '#0f172a',
      line: '#94a3b8',
      tbl: '#0f172a',
      accent: '#38bdf8',
      flatQ: true,
    },
  },
  {
    id: 'official',
    name: '红头纪要',
    tag: '政企',
    desc: '经典双红眉线、仿宋正文字体与全框格表格，适合正式汇报与纸质归档',
    swatch: '#b91c1c',
    thumb: {
      bg: '#ffffff',
      q: '#fef2f2',
      a: '#ffffff',
      aBorder: '#d1d5db',
      h: '#111827',
      line: '#9ca3af',
      tbl: '#f3f4f6',
      accent: '#b91c1c',
      topBar: '#b91c1c',
      flatQ: true,
    },
  },
  {
    id: 'sage',
    name: '松林雅集',
    tag: '雾绿',
    desc: '低饱和雾绿纸面配森绿点缀，比暖纸更清新，久读长对话柔和舒适',
    swatch: '#3f6212',
    thumb: {
      bg: '#f7faf5',
      q: '#3f6212',
      a: '#ffffff',
      aBorder: '#d6e2d2',
      h: '#1a2e05',
      line: '#b7cbb2',
      tbl: '#e8f0e4',
      accent: '#3f6212',
    },
  },
] as const

const VALID_STYLE_IDS = new Set<string>(CHAT_LOG_READING_STYLES.map((item) => item.id))
const VALID_SIZES = new Set<string>(['compact', 'normal', 'comfort'])

export function getChatLogReadingStyle(id?: string | null): ChatLogReadingStyleOption {
  const hit = CHAT_LOG_READING_STYLES.find((item) => item.id === id)
  return hit ?? CHAT_LOG_READING_STYLES[0]!
}

export function normalizeChatLogReadingPrefs(raw: unknown): ChatLogReadingPrefs {
  if (!raw || typeof raw !== 'object') {
    return { ...DEFAULT_CHAT_LOG_READING_PREFS }
  }
  const obj = raw as Record<string, unknown>
  const styleId = VALID_STYLE_IDS.has(String(obj.styleId || ''))
    ? (String(obj.styleId) as ChatLogReadingStyleId)
    : DEFAULT_CHAT_LOG_READING_PREFS.styleId
  const size = VALID_SIZES.has(String(obj.size || ''))
    ? (String(obj.size) as ChatLogReadingSize)
    : DEFAULT_CHAT_LOG_READING_PREFS.size
  return {
    styleId,
    size,
    hideMeta: Boolean(obj.hideMeta),
    hideTurnDivider: Boolean(obj.hideTurnDivider),
    hideTurnHighlight: Boolean(obj.hideTurnHighlight),
  }
}

export function readChatLogReadingPrefs(): ChatLogReadingPrefs {
  if (typeof localStorage === 'undefined') {
    return { ...DEFAULT_CHAT_LOG_READING_PREFS }
  }
  try {
    const raw = localStorage.getItem(CHAT_LOG_READING_PREFS_KEY)
    if (!raw) return { ...DEFAULT_CHAT_LOG_READING_PREFS }
    return normalizeChatLogReadingPrefs(JSON.parse(raw))
  } catch {
    return { ...DEFAULT_CHAT_LOG_READING_PREFS }
  }
}

export function saveChatLogReadingPrefs(prefs: ChatLogReadingPrefs): void {
  if (typeof localStorage === 'undefined') return
  try {
    localStorage.setItem(
      CHAT_LOG_READING_PREFS_KEY,
      JSON.stringify(normalizeChatLogReadingPrefs(prefs)),
    )
  } catch {
    // 隐私模式或配额受限时静默忽略，不影响当次切换
  }
}
