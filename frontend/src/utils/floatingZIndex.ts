/**
 * Teleport 下拉浮层 z-index 计算工具。
 *
 * 背景：挂在 `<body>` 下的下拉菜单（`CredentialPicker`、`ModelSelect`、
 * `ScopeGateSelect`、`SearchableSelect`）如果写死 `zIndex: '10100'`，一旦被放进
 * 更高层级的弹窗（例如 `ScriptToolWizard` 的 `12000` / 绑定环境变量弹窗 `12500`），
 * 浮层会被弹窗本体与遮罩整体压在底层，表现为点击后仅见蓝框却看不到菜单。
 *
 * 做法：打开或重排浮层时，从触发器沿祖先链向上读取有效 `z-index`，取
 * `Math.max(DEFAULT_FLOATING_Z_INDEX, maxAncestor + DEFAULT_FLOATING_Z_OFFSET)`，
 * 并封顶在 `MAX_FLOATING_Z_INDEX`（严格低于 `ToastContainer` 的 `100000`）。
 * 这样既兼容既有 `60 ~ 10000` 弹窗（仍为 `10100`），也自动压过任意高层级弹窗。
 */

export const DEFAULT_FLOATING_Z_INDEX = 10100
export const DEFAULT_FLOATING_Z_OFFSET = 10
export const MAX_FLOATING_Z_INDEX = 99990

const MAX_ANCESTOR_DEPTH = 128

export interface ZIndexElementLike {
  parentElement?: ZIndexElementLike | null
  style?: { zIndex?: string | null }
}

export interface FloatingZIndexOptions {
  /** 最低保底层级；默认 10100，保持与历史浮层一致 */
  minZIndex?: number
  /** 高出最高祖先层级的偏移量；默认 10（如 12500 -> 12510，仍低于 ConfirmModal 的 13000） */
  offset?: number
  /** 最高封顶层级；默认 99990，确保不遮挡全局 Toast（100000） */
  maxZIndex?: number
  /** 自定义样式读取器（供单测注入；默认走 window.getComputedStyle + inline style 兜底） */
  getZIndex?: (el: ZIndexElementLike) => string | number | null | undefined
}

function parseZIndexValue(raw: string | number | null | undefined): number | null {
  if (typeof raw === 'number') {
    return Number.isFinite(raw) ? Math.trunc(raw) : null
  }
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim()
  if (!trimmed || trimmed === 'auto') return null
  // 只认合法数值字符串，避免 "10px" 之类非 z-index 值误入
  if (!/^-?\d+$/.test(trimmed)) return null
  const parsed = Number.parseInt(trimmed, 10)
  return Number.isFinite(parsed) ? parsed : null
}

function defaultGetZIndex(el: ZIndexElementLike): string | null {
  if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
    try {
      const computed = window.getComputedStyle(el as Element).zIndex
      if (computed && computed !== 'auto') return computed
    } catch {
      // 非真实 DOM 节点时回退到 inline style
    }
  }
  return el.style?.zIndex ?? null
}

/**
 * 计算 Teleport 到 `body` 的下拉浮层应使用的 `z-index`。
 */
export function resolveFloatingZIndex(
  triggerEl: ZIndexElementLike | null | undefined,
  options: FloatingZIndexOptions = {},
): number {
  const minZIndex = options.minZIndex ?? DEFAULT_FLOATING_Z_INDEX
  const offset = options.offset ?? DEFAULT_FLOATING_Z_OFFSET
  const maxZIndex = options.maxZIndex ?? MAX_FLOATING_Z_INDEX
  const readZIndex = options.getZIndex ?? defaultGetZIndex

  let maxAncestor = 0
  let current: ZIndexElementLike | null | undefined = triggerEl
  let depth = 0

  while (current && depth < MAX_ANCESTOR_DEPTH) {
    const parsed = parseZIndexValue(readZIndex(current))
    if (parsed !== null && parsed > maxAncestor) {
      maxAncestor = parsed
    }
    current = current.parentElement
    depth += 1
  }

  const candidate = Math.max(minZIndex, maxAncestor > 0 ? maxAncestor + offset : minZIndex)
  return Math.min(maxZIndex, candidate)
}
