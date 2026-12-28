/**
 * 前端认证失效（401）统一状态与事件广播（零依赖）。
 *
 * 为什么单独抽成零依赖模块：
 * - `utils/axios.ts` 与 `main.ts` 的 401 响应拦截器需要广播认证失效信号，但不能反向
 *   依赖组件或 store，否则容易形成循环依赖；
 * - 嵌入页（`/embed/`）抑制了 401 跳转登录页，门户页也可能因 `beforeunload` 离开确认框
 *   暂时阻断跳转；仅靠 `window.location.href = '/login'` 无法阻止页面上存活的轮询定时器
 *   持续刷出大量 401。统一广播 `nanzi:auth-expired` 后，所有后台轮询可在首个 401 到达时
 *   立即停表。
 */

export const AUTH_EXPIRED_EVENT = 'nanzi:auth-expired'
export const AUTH_RESTORED_EVENT = 'nanzi:auth-restored'

export interface AuthExpiredDetail {
  url?: string
  status?: number
  embedded?: boolean
}

let authExpiredFlag = false
let loginRedirectScheduled = false

/** 判断 HTTP 状态码是否为认证失效（401）。 */
export function isAuthErrorStatus(status: unknown): boolean {
  return Number(status) === 401
}

/** 识别 axios / fetch 抛出的认证失效错误（401）。 */
export function isAuthError(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false
  const candidate = error as {
    status?: unknown
    response?: { status?: unknown }
  }
  return isAuthErrorStatus(candidate.response?.status ?? candidate.status)
}

/** 读取指定请求头（兼容 AxiosHeaders.get 与普通对象，忽略大小写）。 */
function readHeaderCaseInsensitive(
  headers: Record<string, unknown> | undefined,
  targetName: string,
): unknown {
  if (!headers || typeof headers !== 'object') return undefined
  const maybeGetter = (headers as { get?: (name: string) => unknown }).get
  if (typeof maybeGetter === 'function') {
    const value = maybeGetter.call(headers, targetName)
    if (value !== undefined && value !== null) return value
  }
  const lowerTarget = targetName.toLowerCase()
  for (const [key, value] of Object.entries(headers)) {
    if (key.toLowerCase() === lowerTarget) return value
  }
  return undefined
}

/**
 * 判断当前 401 是否属于明确跳过全局认证失效处理的探针/免跳转请求。
 *
 * - 显式携带 `X-Ignore-Auth-Redirect` 的请求（如路径探测、公开分享、外部密钥测试）
 * - `/mcp/` 独立探针（排除 `/portal/` 下的门户接口）
 */
export function shouldIgnoreAuthInvalidation(config?: {
  url?: string
  headers?: Record<string, unknown>
}): boolean {
  const url = String(config?.url || '')
  if (url.startsWith('/mcp/') && !url.includes('/portal/')) return true
  if (readHeaderCaseInsensitive(config?.headers, 'X-Ignore-Auth-Redirect')) return true
  return false
}

/** 当前是否处于嵌入路径（`/embed/*` 或 `EmbedChat`），401 时不强跳门户登录页。 */
export function isEmbeddedAuthContext(): boolean {
  if (typeof window === 'undefined') return false
  const pathname = window.location?.pathname || ''
  return pathname.startsWith('/embed/') || pathname.includes('EmbedChat')
}

/** 当前页面是否已确认认证失效。 */
export function isAuthExpired(): boolean {
  return authExpiredFlag
}

/**
 * 标记当前页面认证已失效并广播事件，通知所有后台轮询立即停表。
 * 返回值表示本次是否为「首次进入失效态」。
 */
export function markAuthExpired(detail: AuthExpiredDetail = {}): boolean {
  const firstTransition = !authExpiredFlag
  authExpiredFlag = true
  if (
    firstTransition &&
    typeof window !== 'undefined' &&
    typeof window.dispatchEvent === 'function'
  ) {
    window.dispatchEvent(new CustomEvent<AuthExpiredDetail>(AUTH_EXPIRED_EVENT, { detail }))
  }
  return firstTransition
}

/** 重新鉴权成功（如嵌入页换票成功）后复位失效标志，允许轮询恢复。 */
export function resetAuthExpired(): void {
  const wasExpired = authExpiredFlag
  authExpiredFlag = false
  loginRedirectScheduled = false
  if (
    wasExpired &&
    typeof window !== 'undefined' &&
    typeof window.dispatchEvent === 'function'
  ) {
    window.dispatchEvent(new Event(AUTH_RESTORED_EVENT))
  }
}

/** 订阅全局认证失效事件，返回取消订阅函数。 */
export function onAuthExpired(listener: (detail?: AuthExpiredDetail) => void): () => void {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') {
    return () => undefined
  }
  const handler = (event: Event) => {
    const customEvent = event as CustomEvent<AuthExpiredDetail | undefined>
    listener(customEvent.detail)
  }
  window.addEventListener(AUTH_EXPIRED_EVENT, handler)
  return () => {
    window.removeEventListener(AUTH_EXPIRED_EVENT, handler)
  }
}

/** 订阅认证恢复事件（例如嵌入页重新换票通过），返回取消订阅函数。 */
export function onAuthRestored(listener: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') {
    return () => undefined
  }
  window.addEventListener(AUTH_RESTORED_EVENT, listener)
  return () => {
    window.removeEventListener(AUTH_RESTORED_EVENT, listener)
  }
}

/** 门户页跳转登录（防并发 401 重复重定向）。 */
export function redirectToLoginOnce(): void {
  if (typeof window === 'undefined') return
  if (window.location.pathname === '/login') return
  if (loginRedirectScheduled) return
  loginRedirectScheduled = true
  window.location.href = '/login'
}
