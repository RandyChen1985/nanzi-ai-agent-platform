import {
  isAuthError,
  isAuthEpochCurrent,
  isEmbeddedAuthContext,
  markAuthExpired,
  redirectToLoginOnce,
} from './authSessionEvents'
import { clearUserScopedStorage } from './sessionCleanup'

/**
 * 原始 fetch 的 401 统一处理：
 * - 只有请求发起时的认证代次仍是当前代次，才代表当前会话失效；
 * - 旧代次（重新登录前发出）的迟到 401 只作为普通失败返回，不广播、不清会话；
 * - 门户路径与 axios 拦截器保持一致（广播 + 清理 + 引导登录），嵌入路径只广播让宿主核验。
 */
export function handleFetchAuthExpiredResponse(
  response: { status?: number },
  requestAuthEpoch: number,
  url?: string,
): boolean {
  if (Number(response?.status) !== 401) return false
  if (!isAuthEpochCurrent(requestAuthEpoch)) return false
  const embedded = isEmbeddedAuthContext()
  markAuthExpired({ url, status: 401, embedded })
  if (!embedded) {
    clearUserScopedStorage()
    redirectToLoginOnce()
  }
  return true
}

export interface HostAuthRecoveryFrame {
  postMessage(message: unknown, targetOrigin: string): void
}

export interface HostAuthRecoveryDeps {
  isAuthExpired: () => boolean
  isLoginPage: () => boolean
  getFrame: () => HostAuthRecoveryFrame | null
  getFrameOrigin: () => string
  probeSession: () => Promise<void>
  redirectToLogin: () => void
}

/**
 * 门户宿主对 iframe AUTH_EXPIRED / INIT_FAILURE 的会话核验状态机。
 *
 * INIT_FAILURE（recoverIfValid=false）只核验宿主会话，绝不下发 AUTH_RECOVERED，
 * 否则 iframe 重鉴权仍失败时会与 AUTH_EXPIRED 形成往返循环。
 */
export function createHostAuthRecoveryController(deps: HostAuthRecoveryDeps) {
  let probeInFlight = false
  let recoveryPending = false

  const handle = async (options?: { recoverIfValid?: boolean }): Promise<void> => {
    if (options?.recoverIfValid !== false && !deps.isAuthExpired()) {
      recoveryPending = true
    }
    if (probeInFlight) return
    if (deps.isAuthExpired()) {
      recoveryPending = false
      if (!deps.isLoginPage()) deps.redirectToLogin()
      return
    }
    const frame = deps.getFrame()
    probeInFlight = true
    try {
      await deps.probeSession()
      if (recoveryPending) {
        recoveryPending = false
        if (frame && deps.getFrame() === frame) {
          frame.postMessage({ type: 'AUTH_RECOVERED' }, deps.getFrameOrigin())
        }
      }
    } catch (error) {
      const status = Number(
        (error as { response?: { status?: unknown } } | null)?.response?.status,
      )
      if (isAuthError(error) || status === 403) {
        recoveryPending = false
        if (!deps.isLoginPage()) deps.redirectToLogin()
      } else {
        recoveryPending = false
      }
    } finally {
      probeInFlight = false
    }
  }

  return { handle }
}

export interface EmbedAuthRecoveryDeps {
  isAuthExpired: () => boolean
  hasPermission: () => boolean
  reinitialize: () => Promise<"settled" | "superseded">
  reportInitFailure: () => void
}

/**
 * 嵌入页收到宿主 AUTH_RECOVERED 后的重鉴权状态机。
 * 仅当本页确实失效或失权时执行；失败只上报 INIT_FAILURE，由宿主决定是否重新核验，
 * 不在本页自动重试，避免与宿主探测形成循环。
 */
export function createEmbedAuthRecoveryController(deps: EmbedAuthRecoveryDeps) {
  let recoveryInFlight = false

  const recoverFromHost = async (): Promise<void> => {
    if (recoveryInFlight) return
    if (!deps.isAuthExpired() && deps.hasPermission()) return
    recoveryInFlight = true
    try {
      const result = await deps.reinitialize()
      // 被新一次认证/初始化接管时，旧 initChat 会在写入任何权限状态之前提前返回；
      // 此时不能拿仍为 false 的 hasPermission 误报 INIT_FAILURE，交给接管方收尾。
      if (result === "superseded") return
      if (!deps.hasPermission()) deps.reportInitFailure()
    } finally {
      recoveryInFlight = false
    }
  }

  return { recoverFromHost }
}

export interface NotificationPollingDeps {
  isModal: () => boolean
  isOpen: () => boolean
  isHidden: () => boolean
  isAuthExpired: () => boolean
  onUnreadTick: () => void
  onListTick: () => void
  unreadIntervalMs?: number
  listIntervalMs?: number
  setIntervalFn?: typeof setInterval
  clearIntervalFn?: typeof clearInterval
}

/**
 * 站内通知铃铛的认证感知轮询：
 * - halt 立即清掉 unread/list 两个定时器，恢复前任何回调都不再取数；
 * - modal 变体永不启动常驻 unread 轮询；恢复时只在弹层已打开时重建 list 轮询。
 */
export function createNotificationPollingController(deps: NotificationPollingDeps) {
  let unreadTimer: ReturnType<typeof setInterval> | null = null
  let listTimer: ReturnType<typeof setInterval> | null = null
  let authStopped = false
  const setIntervalFn = deps.setIntervalFn ?? setInterval
  const clearIntervalFn = deps.clearIntervalFn ?? clearInterval
  const unreadIntervalMs = deps.unreadIntervalMs ?? 60_000
  const listIntervalMs = deps.listIntervalMs ?? 30_000

  const stopUnread = () => {
    if (unreadTimer !== null) clearIntervalFn(unreadTimer)
    unreadTimer = null
  }
  const stopList = () => {
    if (listTimer !== null) clearIntervalFn(listTimer)
    listTimer = null
  }
  const stopAll = () => {
    stopUnread()
    stopList()
  }
  const canPoll = () => !authStopped && !deps.isAuthExpired()

  const startUnread = () => {
    stopUnread()
    if (deps.isModal() || deps.isHidden() || !canPoll()) return
    unreadTimer = setIntervalFn(() => {
      if (!canPoll()) {
        stopAll()
        return
      }
      if (!deps.isHidden() && !deps.isOpen()) deps.onUnreadTick()
    }, unreadIntervalMs)
  }
  const startList = () => {
    stopList()
    if (!deps.isOpen() || deps.isHidden() || !canPoll()) return
    listTimer = setIntervalFn(() => {
      if (!canPoll()) {
        stopAll()
        return
      }
      if (deps.isOpen() && !deps.isHidden()) deps.onListTick()
    }, listIntervalMs)
  }
  const halt = () => {
    authStopped = true
    stopAll()
  }
  const reset = () => {
    authStopped = false
    stopAll()
    if (deps.isHidden() || deps.isAuthExpired()) return
    startUnread()
    if (deps.isOpen()) startList()
  }
  const close = () => {
    stopList()
    if (deps.isModal()) stopUnread()
  }

  return { startUnread, startList, stopUnread, stopList, stopAll, halt, reset, close, canPoll }
}

export interface OnlineUsersPollingDeps {
  isAuthExpired: () => boolean
  isHidden: () => boolean
  isAdmin: () => boolean
  onTick: () => void
  intervalMs?: number
  setIntervalFn?: typeof setInterval
  clearIntervalFn?: typeof clearInterval
}

/** Dashboard 管理员在线人数轮询：失效即停，恢复仅在仍为管理员时重建。 */
export function createOnlineUsersPollingController(deps: OnlineUsersPollingDeps) {
  let timer: ReturnType<typeof setInterval> | null = null
  const setIntervalFn = deps.setIntervalFn ?? setInterval
  const clearIntervalFn = deps.clearIntervalFn ?? clearInterval
  const intervalMs = deps.intervalMs ?? 60_000

  const stop = () => {
    if (timer !== null) clearIntervalFn(timer)
    timer = null
  }
  const start = () => {
    stop()
    if (deps.isAuthExpired() || !deps.isAdmin()) return false
    timer = setIntervalFn(() => {
      if (deps.isAuthExpired()) {
        stop()
        return
      }
      if (deps.isHidden()) return
      deps.onTick()
    }, intervalMs)
    return true
  }
  const resume = () => {
    if (deps.isAuthExpired() || !deps.isAdmin()) return false
    if (timer !== null) return true
    return start()
  }

  return { start, stop, resume }
}
