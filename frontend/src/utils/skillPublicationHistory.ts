/**
 * 技能发布历史的纯函数：动作文案、筛选分桶、按自然日分组、顶部汇总、体积/SHA 格式化。
 *
 * 放在这里而不是组件内联，是为了能用 node 直接跑行为测试——「同一天多条事件谁先谁后」
 * 「跨年日期要不要带年份」「事件缺时间」「从未提交过的空谱系」这些边界靠 UI 手点太容易漏。
 * 与 `agentPublishHistory.ts` 的分组思路一致（那边是智能体的发布历史抽屉），
 * 但字段与动作集合不同，不强行合并：两边文案会各自演化。
 */

export type PublicationHistoryAction =
  | 'SUBMITTED'
  | 'APPROVED'
  | 'REJECTED'
  | 'WITHDRAWN'
  | 'REVOKED'

export interface PublicationHistoryEvent {
  action: PublicationHistoryAction | string
  version_number: number
  /** ISO 字符串；历史数据可能缺失 */
  at?: string | null
  actor_id?: number | null
  actor_name?: string
  actor_role?: string
  comment?: string | null
  /** 操作人记录不可信时的说明（如下架覆盖了审核人），正常事件为 null */
  note?: string | null
  file_count?: number
  total_size?: number
  content_sha256?: string | null
}

export interface PublicationHistoryLike {
  current_version?: number | null
  pending_version?: number | null
  events?: PublicationHistoryEvent[]
}

export interface HistoryDayGroup<T> {
  /** 本地自然日键：`2026-11-28`；缺失时间归到 `unknown` */
  key: string
  /** 该日零点的本地时间；`unknown` 组为 null */
  date: Date | null
  /** 今天 / 昨天 / 11月20日 / 2026年12月30日 / 时间未知 */
  label: string
  items: T[]
}

export const HISTORY_UNKNOWN_DAY_LABEL = '时间未知'

export interface HistoryActionMeta {
  label: string
  /** 时间线圆点里的符号，避免为一堆小图标各引一个组件 */
  dot: string
  /** 筛选 chip 的分桶 key */
  filter: 'submit' | 'approve' | 'reject' | 'withdraw' | 'revoke'
  /** 圆点色调，交给组件映射成 class */
  tone: 'primary' | 'green' | 'red' | 'amber' | 'gray'
}

export const HISTORY_ACTION_META: Record<string, HistoryActionMeta> = {
  SUBMITTED: { label: '提交审核', dot: '↑', filter: 'submit', tone: 'primary' },
  APPROVED: { label: '审核通过并发布', dot: '✓', filter: 'approve', tone: 'green' },
  REJECTED: { label: '审核驳回', dot: '✕', filter: 'reject', tone: 'red' },
  WITHDRAWN: { label: '撤销提交', dot: '↺', filter: 'withdraw', tone: 'gray' },
  REVOKED: { label: '下架已发布版本', dot: '↓', filter: 'revoke', tone: 'amber' },
}

/** 动作文案；后端将来新增状态时返回原值，绝不能渲染成空白。 */
export function historyActionLabel(action?: string | null): string {
  const key = String(action || '')
  return HISTORY_ACTION_META[key]?.label || key || '未知操作'
}

export function historyFilterOf(action?: string | null): string {
  const key = String(action || '')
  return HISTORY_ACTION_META[key]?.filter || 'other'
}

export function historyActionTone(action?: string | null): HistoryActionMeta['tone'] {
  const key = String(action || '')
  return HISTORY_ACTION_META[key]?.tone || 'gray'
}

export function historyActionDot(action?: string | null): string {
  const key = String(action || '')
  return HISTORY_ACTION_META[key]?.dot || '·'
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'] as const
const pad2 = (value: number) => String(value).padStart(2, '0')

/** 本地自然日键，刻意不用 toISOString：UTC 会把「凌晨/深夜」的条目挪到相邻一天。 */
export function historyDayKey(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

/** 解析时间；无法解析（含空值）返回 null，由调用方归到「时间未知」组。 */
export function parseHistoryTime(value?: string | null): Date | null {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

const isSameLocalDay = (a: Date, b: Date): boolean =>
  a.getFullYear() === b.getFullYear() &&
  a.getMonth() === b.getMonth() &&
  a.getDate() === b.getDate()

/**
 * 日期标签：今天 / 昨天 / 同年 `11月20日` / 跨年 `2026年12月30日`。
 * 跨年必须带年份，否则「12月30日」会被读成今年。
 */
export function formatHistoryDayLabel(date: Date, now: Date = new Date()): string {
  const yesterday = new Date(now)
  yesterday.setDate(yesterday.getDate() - 1)
  if (isSameLocalDay(date, now)) return '今天'
  if (isSameLocalDay(date, yesterday)) return '昨天'
  const day = `${date.getMonth() + 1}月${date.getDate()}日`
  return date.getFullYear() === now.getFullYear() ? day : `${date.getFullYear()}年${day}`
}

export function formatHistoryWeekday(date: Date): string {
  return WEEKDAYS[date.getDay()] || ''
}

/**
 * 按自然日倒序分组。
 *
 * 内部先按时间倒序排一遍（而不是信任调用方顺序）：后端虽然已经倒序，但前端做筛选、
 * 追加乐观插入的条目后顺序会被打乱，分组一旦按错误顺序建出来，时间线就读反了。
 * 缺时间的事件排在最后，归到「时间未知」组——丢掉它们会让历史看起来少了一段。
 */
export function groupHistoryByDay<T extends { at?: string | null }>(
  events: T[],
  now: Date = new Date(),
): HistoryDayGroup<T>[] {
  const timed = events
    .map((event) => ({ event, time: parseHistoryTime(event.at) }))
    .filter((entry): entry is { event: T; time: Date } => entry.time !== null)
    .sort((a, b) => b.time.getTime() - a.time.getTime())
    .map((entry) => entry.event)
  const untimed = events.filter((event) => parseHistoryTime(event.at) === null)

  const groups: HistoryDayGroup<T>[] = []

  for (const event of timed) {
    const date = parseHistoryTime(event.at) as Date
    const key = historyDayKey(date)
    let group = groups.find((item) => item.key === key)
    if (!group) {
      group = { key, date, label: formatHistoryDayLabel(date, now), items: [] }
      groups.push(group)
    }
    group.items.push(event)
  }

  if (untimed.length) {
    groups.push({
      key: 'unknown',
      date: null,
      label: HISTORY_UNKNOWN_DAY_LABEL,
      items: untimed,
    })
  }

  return groups
}

export interface HistorySummary {
  online: string
  pending: string
  submits: number
  last: string
}

/** 顶部四个汇总位：线上版本、待审版本、累计提交次数、最近结论。 */
export function summarizeHistory(history: PublicationHistoryLike): HistorySummary {
  const events = Array.isArray(history.events) ? history.events : []
  const submits = events.filter((event) => event.action === 'SUBMITTED').length

  let latest: PublicationHistoryEvent | null = null
  let latestTime = Number.NEGATIVE_INFINITY
  for (const event of events) {
    const date = parseHistoryTime(event.at)
    const time = date ? date.getTime() : Number.NEGATIVE_INFINITY
    if (!latest || time > latestTime) {
      latest = event
      latestTime = time
    }
  }

  return {
    online: history.current_version ? `v${history.current_version}` : '无',
    pending: history.pending_version ? `v${history.pending_version}` : '无',
    submits,
    last: latest ? historyActionLabel(latest.action) : '—',
  }
}

/** 0 / 缺失 → `—`；其余按 B / KB / MB 保留一位小数。 */
export function formatFileSize(bytes?: number | null): string {
  const value = Number(bytes || 0)
  if (!Number.isFinite(value) || value <= 0) return '—'
  if (value < 1024) return `${Math.round(value)} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

/** 只展示前 7 位：完整 SHA 在抽屉里没人核对，短码足够区分版本。 */
export function shortSha(sha?: string | null): string {
  const value = String(sha || '')
  return value ? value.slice(0, 7) : ''
}
