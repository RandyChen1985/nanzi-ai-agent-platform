import { computed, ref } from 'vue'

export type ActiveRunState = 'active' | 'stale'

export interface ActiveRunItem {
  conversation_id: string
  trace_id: string | null
  ttl_seconds: number | null
  state: ActiveRunState
}

export interface ActiveRunsSnapshot {
  ttlSeconds: number
  staleBeforeTtlSeconds: number
  items: ActiveRunItem[]
}

export type ActiveRunsFetcher = () => Promise<ActiveRunsSnapshot>

export interface ActiveRunsControllerOptions {
  /** 检测到 401 认证失效并主动停表时的回调（便于外层同步停掉其他轮询或通知宿主）。 */
  onAuthError?: (error: unknown) => void
}

/** 面板打开时的刷新间隔：用户正盯着列表，需要及时看到终止结果。 */
export const OPEN_POLL_INTERVAL_MS = 3000
/** 面板关闭时的低频刷新：只为更新顶部角标，能提示「还有会话在跑」即可。 */
export const IDLE_POLL_INTERVAL_MS = 15000

const isUnauthorizedError = (error: unknown): boolean => {
  if (!error || typeof error !== 'object') return false
  // 旧认证代次的迟到 401 已被响应拦截器标记为 stale：不能让它再次锁死刚恢复的轮询。
  if ((error as { __nanziAuthStale?: unknown }).__nanziAuthStale === true) return false
  const candidate = error as { status?: unknown; response?: { status?: unknown } }
  return Number(candidate.response?.status ?? candidate.status) === 401
}

/**
 * 「进行中的会话」列表控制器。
 *
 * 只负责取数与轮询节奏；页面可见性由调用方通过 start()/stop() 控制，
 * 这样模块本身不依赖 document，便于契约测试与复用。
 */
export function createActiveRunsController(
  fetchRuns: ActiveRunsFetcher,
  options?: ActiveRunsControllerOptions,
) {
  const items = ref<ActiveRunItem[]>([])
  const loading = ref(false)
  const failed = ref(false)
  const authExpired = ref(false)
  let timer: ReturnType<typeof setTimeout> | null = null
  let inflight = false
  /** 在飞请求期间有人调用 start()（例如重新鉴权成功）：本次请求结束后必须再补一次刷新。 */
  let rescheduleAfterInflight = false
  let open = false
  // 暂停标志：只清定时器挡不住 in-flight 请求 finally 里的 schedule()，
  // 否则会出现「页面已 hidden 却仍在每 15s 请求」。
  let stopped = false

  const intervalMs = () => (open ? OPEN_POLL_INTERVAL_MS : IDLE_POLL_INTERVAL_MS)

  const clearTimer = () => {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }

  /** 暂停轮询：必须置 stopped，光清定时器挡不住在飞请求的 finally。 */
  const stop = () => {
    stopped = true
    rescheduleAfterInflight = false
    clearTimer()
  }

  const schedule = () => {
    // 已暂停或认证已失效就不再排期：in-flight 请求完成时也会走到这里
    if (stopped || authExpired.value) return
    clearTimer()
    timer = setTimeout(() => {
      timer = null
      void refresh()
    }, intervalMs())
  }

  const refresh = async (): Promise<void> => {
    // 认证已失效时拒绝自动发起新请求，避免登录态过期后持续刷 401
    if (authExpired.value) return
    // 单飞去重：并发请求不会让列表更快，只会放大后端压力
    if (inflight) return
    inflight = true
    loading.value = true
    try {
      const snapshot = await fetchRuns()
      items.value = snapshot.items
      failed.value = false
    } catch (error) {
      // 关键：失败保留上一次数据。清零会让角标消失，用户就再也发现不了
      // 「锁还在、界面却没有停止入口」的会话——这正是本功能要兜住的场景。
      if (isUnauthorizedError(error)) {
        authExpired.value = true
        stop()
        failed.value = true
        console.warn('[ActiveRuns] 认证已失效（401），已停止进行中会话轮询')
        options?.onAuthError?.(error)
      } else {
        console.warn('[ActiveRuns] 刷新进行中会话失败，保留上次结果:', error)
        failed.value = true
      }
    } finally {
      inflight = false
      loading.value = false
      if (rescheduleAfterInflight) {
        rescheduleAfterInflight = false
        if (!stopped && !authExpired.value) {
          void refresh()
          return
        }
      }
      schedule()
    }
  }

  /** 恢复轮询并立即刷新一次（挂载、页面重新可见、面板重新打开）。 */
  const start = () => {
    if (authExpired.value) return
    stopped = false
    if (inflight) {
      // 旧凭据的请求可能马上返回 401；等它落地后立刻用新凭据补一次，避免永久停在无定时器状态。
      rescheduleAfterInflight = true
      return
    }
    void refresh()
  }

  /** 重新鉴权成功后清除 401 熔断锁，允许后续再次启动轮询。 */
  const clearAuthExpired = () => {
    authExpired.value = false
  }

  /** 外部收到全局 401 信号时直接熔断停表。 */
  const markAuthExpired = () => {
    authExpired.value = true
    stop()
  }

  /** 面板开合时切换轮询节奏；打开时立即刷新一次，不等下一个周期。 */
  const setOpen = (value: boolean) => {
    open = value
    if (authExpired.value) return
    if (value) {
      // 用户主动打开面板必然可见，顺带解除暂停
      stopped = false
      void refresh()
    } else {
      schedule()
    }
  }

  const reset = () => {
    stop()
    items.value = []
    failed.value = false
    authExpired.value = false
  }

  const count = computed(() => items.value.length)
  const staleCount = computed(() => items.value.filter((item) => item.state === 'stale').length)

  return {
    items,
    count,
    staleCount,
    loading,
    failed,
    authExpired,
    refresh,
    start,
    stop,
    setOpen,
    reset,
    clearAuthExpired,
    markAuthExpired,
  }
}
