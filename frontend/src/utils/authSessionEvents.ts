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
/** 跨标签页同步认证状态用的 localStorage 键（只存状态与代次，不含任何凭据）。 */
export const AUTH_STATE_STORAGE_KEY = 'nanzi.auth.session-state.v1'
/** 跳转登录的冷却窗口：beforeunload 阻止后，后续 401 仍能再次尝试引导登录。 */
export const LOGIN_REDIRECT_RETRY_MS = 5000

export interface AuthExpiredDetail {
  url?: string
  status?: number
  embedded?: boolean
}

let authExpiredFlag = false
/**
 * 认证代次：每次“已确认的新登录态”（resetAuthExpired）递增。
 *
 * 请求拦截器会把发起时的代次记到 config 上；响应拦截器发现 401 来自更早的代次时，
 * 只把错误标记为 stale 并继续 reject，绝不再清存储、跳登录或停轮询。这样旧会话里
 * 迟到的 401 不会污染刚刚建立的新会话。
 */
let authEpoch = 0
let lastLoginRedirectAt = 0
let crossTabListenerBound = false
let authSignalSequence = 0

type AuthStateSignalKind = 'expired' | 'restored'

interface AuthStateSignal {
  kind?: AuthStateSignalKind
  embedded?: boolean
}

function dispatchWindowEvent(event: Event): void {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return
  try {
    window.dispatchEvent(event)
  } catch {
    // 事件监听器抛错或测试环境缺少 dispatch 能力时，不得影响认证主流程。
  }
}

function getWindowStorage(): Storage | null {
  if (typeof window === 'undefined') return null
  try {
    return window.localStorage || null
  } catch {
    // 隐私模式 / 存储被禁用 / 测试环境未提供 localStorage。
    return null
  }
}

function broadcastAuthState(kind: AuthStateSignalKind): void {
  const storage = getWindowStorage()
  if (!storage) return
  // 嵌入页的会话按实例/票据独立：同源下可能同时存在多个宿主、多个有效凭据。
  // 仅用一个 embedded 布尔值跨标签广播，会让失效实例误停其它正常实例；
  // 嵌入页只保留同页事件广播，跨标签恢复由宿主页面确认会话后发 AUTH_RECOVERED 完成。
  if (isEmbeddedAuthContext()) return
  // 登录页的密码/二次验证失败也是 401，但它不证明其它标签页的会话已经失效，
  // 不能把这种失败广播成跨标签的“认证过期”；登录成功后的 restored 仍要广播。
  if (
    kind === 'expired' &&
    typeof window !== 'undefined' &&
    window.location?.pathname === '/login'
  ) {
    return
  }
  try {
    authSignalSequence += 1
    storage.setItem(
      AUTH_STATE_STORAGE_KEY,
      JSON.stringify({
        kind,
        // 嵌入上下文已在函数开头直接返回，不会写跨标签信号；保留该字段兼容旧的读取方，
        // 明确标记为门户会话（嵌入 iframe 也不会消费 portal 信号）。
        embedded: false,
        epoch: authEpoch,
        at: Date.now(),
        seq: authSignalSequence,
        nonce: Math.random().toString(36).slice(2),
      }),
    )
  } catch {
    // 存储写满或被禁用时，同标签页行为不受影响。
  }
}

function enterAuthExpired(detail: AuthExpiredDetail, broadcast: boolean): boolean {
  bindCrossTabAuthSync()
  const firstTransition = !authExpiredFlag
  authExpiredFlag = true
  if (firstTransition) {
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
      dispatchWindowEvent(new CustomEvent<AuthExpiredDetail>(AUTH_EXPIRED_EVENT, { detail }))
    }
    if (broadcast) broadcastAuthState('expired')
  }
  return firstTransition
}

function applyRemoteAuthRestored(): void {
  // 其他标签页重新登录成功：本页同步解除熔断，并推进代次让本页旧请求的迟到 401 失效。
  authEpoch += 1
  const wasExpired = authExpiredFlag
  authExpiredFlag = false
  lastLoginRedirectAt = 0
  if (wasExpired) dispatchWindowEvent(new Event(AUTH_RESTORED_EVENT))
}

function handleAuthStorageEvent(event: StorageEvent): void {
  // 嵌入上下文不消费任何跨标签认证信号：别的嵌入实例可能使用完全不同的票据。
  if (isEmbeddedAuthContext()) return
  if (!event || event.key !== AUTH_STATE_STORAGE_KEY || !event.newValue) return
  let signal: AuthStateSignal | null = null
  try {
    signal = JSON.parse(event.newValue) as AuthStateSignal
  } catch {
    return
  }
  if (!signal || typeof signal !== 'object') return
  if (Boolean(signal.embedded) !== isEmbeddedAuthContext()) return
  if (signal.kind === 'restored') applyRemoteAuthRestored()
  else if (signal.kind === 'expired') enterAuthExpired({ status: 401 }, false)
}

function bindCrossTabAuthSync(): void {
  if (crossTabListenerBound) return
  if (typeof window === 'undefined' || typeof window.addEventListener !== 'function') return
  crossTabListenerBound = true
  window.addEventListener('storage', handleAuthStorageEvent as EventListener)
}

bindCrossTabAuthSync()

/** 当前认证代次，供 fetch 等不经过 axios 拦截器的业务请求做同样的旧请求检查。 */
export function getAuthEpoch(): number {
  return authEpoch
}

/** 某个请求发起时的代次是否仍属于当前登录态。 */
export function isAuthEpochCurrent(epoch: number): boolean {
  return epoch === authEpoch
}

/** 在 axios 请求 config 上记录发起时的认证代次。 */
export function stampAuthEpoch<T extends object>(config: T): T {
  try {
    ;(config as T & { __nanziAuthEpoch?: number }).__nanziAuthEpoch = authEpoch
  } catch {
    // 冻结或代理 config 无法写入时，响应侧按“无标记 = 当前请求”兜底。
  }
  return config
}

/** 401 是否来自已过期（旧会话）的请求。未标记的 config 视为当前请求。 */
export function isStaleAuthRequest(config: unknown): boolean {
  if (!config || typeof config !== 'object') return false
  const stamped = (config as { __nanziAuthEpoch?: unknown }).__nanziAuthEpoch
  return (
    typeof stamped === 'number' && Number.isFinite(stamped) && stamped < authEpoch
  )
}

/** 给旧代次的 401 错误打标记，让页面内各轮询的本地 401 分支也能识别并忽略它。 */
export function markStaleAuthError(error: unknown): void {
  if (!error || typeof error !== 'object') return
  try {
    ;(error as { __nanziAuthStale?: boolean }).__nanziAuthStale = true
  } catch {
    // 错误对象不可写时忽略；全局拦截器仍会跳过失效处理。
  }
}

/** 该错误是否是旧认证代次迟到的 401（只应被调用方按普通失败处理）。 */
export function isStaleAuthError(error: unknown): boolean {
  return Boolean(
    error &&
      typeof error === 'object' &&
      (error as { __nanziAuthStale?: unknown }).__nanziAuthStale === true,
  )
}

/** 判断 HTTP 状态码是否为认证失效（401）。 */
export function isAuthErrorStatus(status: unknown): boolean {
  return Number(status) === 401
}

/** 识别 axios / fetch 抛出的认证失效错误（401）。 */
export function isAuthError(error: unknown): boolean {
  // 旧认证代次的迟到 401 不能被当成当前会话失效，否则重新登录后会被再次停表/跳登录。
  if (isStaleAuthError(error)) return false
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
  return enterAuthExpired(detail, true)
}

/** 重新鉴权成功（如嵌入页换票成功）后复位失效标志，允许轮询恢复。 */
export function resetAuthExpired(): void {
  bindCrossTabAuthSync()
  authEpoch += 1
  const wasExpired = authExpiredFlag
  authExpiredFlag = false
  lastLoginRedirectAt = 0
  if (wasExpired) dispatchWindowEvent(new Event(AUTH_RESTORED_EVENT))
  // 其他标签页可能还停着轮询；即使本页没有处于失效态，也要通知它们恢复并推进代次。
  broadcastAuthState('restored')
}

/** 订阅全局认证失效事件，返回取消订阅函数。 */
export function onAuthExpired(listener: (detail?: AuthExpiredDetail) => void): () => void {
  bindCrossTabAuthSync()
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
  bindCrossTabAuthSync()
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
  bindCrossTabAuthSync()
  if (typeof window === 'undefined') return
  if (window.location.pathname === '/login') return
  const now = Date.now()
  if (
    lastLoginRedirectAt > 0 &&
    now >= lastLoginRedirectAt &&
    now - lastLoginRedirectAt < LOGIN_REDIRECT_RETRY_MS
  ) {
    return
  }
  // beforeunload 可能拦住这一次跳转；冷却窗口后允许后续 401 再次尝试，避免页面永久静默失效。
  lastLoginRedirectAt = now
  window.location.href = '/login'
}
