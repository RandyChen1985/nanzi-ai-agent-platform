/**
 * 用户模式侧栏运行态的生命周期接线。
 *
 * 抽成可注入环境的运行时后，鉴权失效/恢复、页面隐藏、窗口聚焦和卸载清理
 * 都能用假 document/window 在 Node 里真跑验证，而不是只断言源码里出现了监听器。
 */
import {
  createActiveRunsController,
  type ActiveRunsFetcher,
} from "../composables/chat/useActiveRuns"
import { isAuthExpired, onAuthExpired, onAuthRestored } from "./authSessionEvents"

export interface UserModeActiveRunsRuntimeEnvironment {
  visibilityState: () => DocumentVisibilityState
  addVisibilityListener: (listener: () => void) => void
  removeVisibilityListener: (listener: () => void) => void
  addFocusListener: (listener: () => void) => void
  removeFocusListener: (listener: () => void) => void
  isAuthExpired: () => boolean
  onAuthExpired: (listener: () => void) => () => void
  onAuthRestored: (listener: () => void) => () => void
}

const createDefaultEnvironment = (): UserModeActiveRunsRuntimeEnvironment => ({
  visibilityState: () => document.visibilityState,
  addVisibilityListener: (listener) =>
    document.addEventListener("visibilitychange", listener),
  removeVisibilityListener: (listener) =>
    document.removeEventListener("visibilitychange", listener),
  addFocusListener: (listener) => window.addEventListener("focus", listener),
  removeFocusListener: (listener) => window.removeEventListener("focus", listener),
  isAuthExpired,
  onAuthExpired: (listener) => onAuthExpired(() => listener()),
  onAuthRestored: (listener) => onAuthRestored(() => listener()),
})

export function createUserModeActiveRunsRuntime(
  fetchRuns: ActiveRunsFetcher,
  env: UserModeActiveRunsRuntimeEnvironment = createDefaultEnvironment(),
) {
  const {
    items,
    refresh,
    start,
    stop,
    clearAuthExpired,
    markAuthExpired,
  } = createActiveRunsController(fetchRuns)
  let installed = false
  let unsubscribeAuthExpired: (() => void) | null = null
  let unsubscribeAuthRestored: (() => void) | null = null
  let trailingRefreshTimer: ReturnType<typeof setTimeout> | null = null

  const clearTrailingRefresh = () => {
    if (trailingRefreshTimer !== null) clearTimeout(trailingRefreshTimer)
    trailingRefreshTimer = null
  }

  const startWhenActive = () => {
    if (env.visibilityState() !== "visible" || env.isAuthExpired()) return
    start()
  }

  const handleAuthExpired = () => {
    if (!installed) return
    clearTrailingRefresh()
    markAuthExpired()
  }

  const handleAuthRestored = () => {
    if (!installed) return
    clearTrailingRefresh()
    clearAuthExpired()
    if (env.visibilityState() === "visible" && !env.isAuthExpired()) start()
  }

  const handleVisibilityChange = () => {
    if (!installed) return
    if (env.visibilityState() === "hidden") {
      clearTrailingRefresh()
      stop()
      return
    }
    if (!env.isAuthExpired()) {
      start()
    }
  }

  const refreshWhenActive = () => {
    if (!installed) return
    if (env.visibilityState() !== "visible" || env.isAuthExpired()) return
    void refresh()
  }

  /**
   * 会话轮次结束事件可能早于后端运行锁释放；与 EmbedChat 保持同样的延迟补刷，
   * 避免立即请求读到旧 active 后要再等 15 秒。重复事件合并为一次。
   */
  const scheduleRefreshWhenActive = (delayMs = 500) => {
    if (!installed) return
    clearTrailingRefresh()
    if (env.visibilityState() !== "visible" || env.isAuthExpired()) return
    trailingRefreshTimer = setTimeout(() => {
      trailingRefreshTimer = null
      if (!installed) return
      // 走 start() 而不是 refresh()：若此时已有轮询在途，控制器会记下
      // rescheduleAfterInflight，等旧响应落地后再补一次，避免本次结束事件被单飞吞掉。
      startWhenActive()
    }, Math.max(0, delayMs))
  }

  const install = () => {
    if (installed) return
    installed = true
    env.addVisibilityListener(handleVisibilityChange)
    env.addFocusListener(refreshWhenActive)
    unsubscribeAuthExpired = env.onAuthExpired(handleAuthExpired)
    unsubscribeAuthRestored = env.onAuthRestored(handleAuthRestored)
    startWhenActive()
  }

  const uninstall = () => {
    if (!installed) return
    installed = false
    env.removeVisibilityListener(handleVisibilityChange)
    env.removeFocusListener(refreshWhenActive)
    unsubscribeAuthExpired?.()
    unsubscribeAuthExpired = null
    unsubscribeAuthRestored?.()
    unsubscribeAuthRestored = null
    clearTrailingRefresh()
    stop()
  }

  return {
    items,
    refreshWhenActive,
    scheduleRefreshWhenActive,
    install,
    uninstall,
  }
}
