/**
 * MCP「其他 Header」每一行的**状态机**（纯函数）。
 *
 * 为什么单独抽出来：这些判定决定了「保存时会不会删掉用户配置」这类事故，
 * 但以前它们内联在 5000 行的 `McpServerRegistry.vue` 里，只能靠源码文本断言
 * 覆盖——把 `v-else-if` 改回 `v-else`、把解绑后的 `changed` 去掉，测试都是绿的。
 * 抽成纯函数后可以用 node 直跑真实模块做行为断言（见
 * `tests/frontend/test_mcp_header_row_state_machine.py`）。
 *
 * 这里只做**决策**：返回"应该变成什么"，不碰 DOM、不发请求、不弹 toast。
 * 副作用仍留在组件里。
 */

export type HeaderSource = 'manual' | 'context' | 'cred'

/** 一行 Header 里参与判定的字段（与组件的 HeaderPair 结构兼容）。 */
export interface HeaderRowLike {
  key: string
  value: string
  /** 已保存行的回显：`********` 掩码，或含 `{user.xxx}` 的表达式 */
  maskedValue?: string
  existing?: boolean
  editing?: boolean
  changed?: boolean
  stashValue?: string
}

export interface HeaderDisplayPart {
  kind: 'text' | 'expr'
  text: string
}

const CONTEXT_EXPR_SOURCE = '\\{user\\.[A-Za-z_][A-Za-z0-9_]*\\}'

/** 值里出现的上下文属性表达式（按出现顺序）。 */
export const headerContextExprs = (raw: unknown): string[] => {
  if (typeof raw !== 'string') return []
  return raw.match(new RegExp(CONTEXT_EXPR_SOURCE, 'g')) || []
}

/** 值里是否带 `{user.xxx}`：用于高亮、以及和凭据绑定互斥的判定。 */
export const headerHasContextExpr = (raw: unknown): boolean =>
  headerContextExprs(raw).length > 0

/**
 * 整个值只由占位符组成（允许空白分隔）：重新选属性时应当整体替换而不是追加。
 *
 * 判「只由占位符组成」而不是「恰好一条」：早期插入是追加语义，已经留下
 * `{user.a}{user.b}` 这类值，收紧成「必须刚好一条」会让这些行永远修不回来。
 */
export const isPureHeaderContextValue = (raw: unknown): boolean => {
  const text = String(raw ?? '')
  if (!text.trim()) return false
  if (!headerContextExprs(text).length) return false
  return text.replace(new RegExp(CONTEXT_EXPR_SOURCE, 'g'), '').trim() === ''
}

/** 把回显值拆成「字面掩码段 / 表达式段」，让表达式以芯片形式可读。 */
export const headerDisplayParts = (masked: unknown): HeaderDisplayPart[] => {
  const text = typeof masked === 'string' ? masked : ''
  const parts: HeaderDisplayPart[] = []
  let cursor = 0
  for (const match of text.matchAll(new RegExp(CONTEXT_EXPR_SOURCE, 'g'))) {
    const start = match.index ?? 0
    if (start > cursor) parts.push({ kind: 'text', text: text.slice(cursor, start) })
    parts.push({ kind: 'expr', text: match[0] })
    cursor = start + match[0].length
  }
  if (cursor < text.length) parts.push({ kind: 'text', text: text.slice(cursor) })
  return parts
}

/**
 * 这一行的值来源。
 *
 * 顺序是刻意的：凭据绑定优先于表达式——绑了凭据时值由凭据中心在运行时给出，
 * 配置里残留的表达式不会生效，界面上也该显示成「凭据」而不是「上下文」。
 */
export const headerSourceOf = (row: HeaderRowLike, bound: boolean): HeaderSource => {
  if (bound) return 'cred'
  if (headerHasContextExpr(row.value) || headerHasContextExpr(row.maskedValue)) {
    return 'context'
  }
  return 'manual'
}

/** 「自己填」且确实有内容时才允许清空（没解锁的行用回显值判）。 */
export const headerValueFilled = (row: HeaderRowLike): boolean =>
  Boolean(String(row.value ?? '').trim()) ||
  (!row.editing && Boolean(String(row.maskedValue ?? '').trim()))

/**
 * 点值区解锁编辑。返回 `null` 表示这一行不该解锁。
 *
 * 已保存行的回显要么是掩码、要么是表达式：只有**纯表达式**能安全预填（表达式
 * 本身不是秘密），含 `********` 掩码段的一律留空重填，免得把星号当成真实值存回去。
 */
export const planHeaderUnlock = (
  row: HeaderRowLike,
  bound: boolean,
): { prefill: string | null } | null => {
  if (row.editing) return null
  if (headerSourceOf(row, bound) === 'cred') return null
  const masked = String(row.maskedValue || '')
  const pure = headerHasContextExpr(masked) && !masked.includes('********')
  if (String(row.value ?? '').trim()) return { prefill: null }
  return { prefill: pure ? masked : null }
}

export interface ContextInsertionPlan {
  value: string
  /** 插入后光标应落到的位置（从 0 开始） */
  caret: number
  /** 是否整体替换（而不是插到光标处） */
  replaced: boolean
}

/**
 * 选了一个属性之后，这一行的值应该变成什么。
 *
 * - 整值只由占位符组成 → **整体替换**。否则会拼成 `{user.a}{user.b}`：
 *   Header 只能承载一个身份，这既不是拼接也不是替换，是最难解释的那种值。
 * - 值里有固定文本（`nanzi:{user.id}`）→ 按光标插入，保留拼接能力。
 * - 拿不到光标（选择器打开时输入框可能已失焦）→ 追加到末尾。
 */
export const planContextInsertion = (
  value: unknown,
  expr: string,
  caret?: { start?: number | null; end?: number | null } | null,
): ContextInsertionPlan => {
  const current = String(value ?? '')
  if (!expr) return { value: current, caret: current.length, replaced: false }

  if (isPureHeaderContextValue(current)) {
    return { value: expr, caret: expr.length, replaced: true }
  }

  const start = typeof caret?.start === 'number' ? caret.start : current.length
  const end = typeof caret?.end === 'number' ? caret.end : start
  const next = current.slice(0, start) + expr + current.slice(end)
  return { value: next, caret: start + expr.length, replaced: false }
}

export interface HeaderUnbindPlan {
  value: string
  stashValue: string
  editing: boolean
  changed: boolean
  /** 是否真的把暂存值还原回来了 */
  restored: boolean
}

/**
 * 解绑凭据之后这一行变成什么样。
 *
 * **关键**：只有本次会话切过来源（stash 里有值）才还原并标 `changed`。
 * 存量绑定没有 stash——这时若标 `changed`，保存时「编辑态 + 空值」会被
 * `planMcpAuthHeaders` 当成删除意图写成 `patch: null`，把库里那条 Header
 * 静默删掉，而用户以为自己只是解绑了凭据。
 */
export const planHeaderUnbind = (row: HeaderRowLike): HeaderUnbindPlan => {
  const restored = String(row.stashValue || '').trim()
  if (!restored) {
    return {
      value: String(row.value ?? ''),
      stashValue: '',
      editing: false,
      changed: Boolean(row.changed),
      restored: false,
    }
  }
  return {
    value: String(row.stashValue || ''),
    stashValue: '',
    editing: true,
    changed: true,
    restored: true,
  }
}

export interface HeaderBindingStashPlan {
  value: string
  stashValue: string
  changed: boolean
  editing: boolean
}

/**
 * 绑凭据成功时把「自己填」的值挪进暂存。
 *
 * 不挪的话：配置里留着一条永远不会生效的表达式（运行期绑定优先），
 * 用户解绑后还得重新写一遍。
 */
export const planHeaderBindingStash = (row: HeaderRowLike): HeaderBindingStashPlan => {
  const current = String(row.value ?? '')
  if (!current.trim()) {
    return { value: current, stashValue: String(row.stashValue || ''), changed: Boolean(row.changed), editing: false }
  }
  return { value: '', stashValue: current, changed: true, editing: false }
}
