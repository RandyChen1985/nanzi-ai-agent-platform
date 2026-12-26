import { onBeforeUnmount, onMounted, reactive } from "vue"
import axios from "@/utils/axios"
import { useUser } from "@/composables/useUser"
import type {
  WorkbenchFocusState,
  WorkbenchMilestoneItem,
  WorkbenchNoteItem,
  WorkbenchPersonalStatePayload,
} from "@/types/workbench"

const PERSONAL_STATE_URL = "/api/portal/workbench/personal-state"
const PERSONAL_ACTION_URL = "/api/portal/workbench/personal-state/actions"

type WorkbenchPersonalErrorArea = "" | "todo" | "focus" | "milestone"

function defaultFocus(): WorkbenchFocusState {
  return {
    duration_minutes: 25,
    remaining_seconds: 1500,
    running: false,
    finished: false,
    ends_at: null,
    updated_at: 0,
  }
}

function errorDetail(err: any, fallback: string): string {
  const detail = err?.response?.data?.detail
  if (typeof detail === "string" && detail.trim()) return detail
  if (Array.isArray(detail)) {
    const message = detail
      .map((item) => (typeof item?.msg === "string" ? item.msg : ""))
      .filter(Boolean)
      .join("；")
    if (message) return message
  }
  return fallback
}

function normalizePayload(raw: any): WorkbenchPersonalStatePayload {
  const focus = raw?.focus || {}
  const duration = Number(focus.duration_minutes)
  const remaining = Number(focus.remaining_seconds)
  return {
    todos: Array.isArray(raw?.todos) ? raw.todos : [],
    milestones: Array.isArray(raw?.milestones) ? raw.milestones : [],
    focus: {
      duration_minutes:
        Number.isFinite(duration) && duration >= 5 && duration <= 90 ? duration : 25,
      remaining_seconds: Number.isFinite(remaining) ? Math.max(0, remaining) : 0,
      running: Boolean(focus.running),
      finished: Boolean(focus.finished),
      ends_at: typeof focus.ends_at === "number" ? focus.ends_at : null,
      updated_at: typeof focus.updated_at === "number" ? focus.updated_at : undefined,
    },
    server_now_ms: Number.isFinite(Number(raw?.server_now_ms))
      ? Number(raw.server_now_ms)
      : Date.now(),
  }
}

export interface WorkbenchPersonalState {
  todos: WorkbenchNoteItem[]
  milestones: WorkbenchMilestoneItem[]
  focus: WorkbenchFocusState
  loading: boolean
  loaded: boolean
  pending: boolean
  error: string
  errorArea: WorkbenchPersonalErrorArea
  serverOffsetMs: number
  load: () => Promise<void>
  addTodo: (text: string) => Promise<boolean>
  toggleTodo: (id: string, done: boolean) => Promise<boolean>
  deleteTodo: (id: string) => Promise<boolean>
  addMilestone: (title: string, targetDate: string) => Promise<boolean>
  deleteMilestone: (id: string) => Promise<boolean>
  startFocus: () => Promise<boolean>
  pauseFocus: () => Promise<boolean>
  resetFocus: () => Promise<boolean>
  setFocusDuration: (minutes: number) => Promise<boolean>
}

/**
 * 单个「今日关键待办」「专注与里程碑」卡片的状态。
 *
 * 以 user_id（由后端登录态确定）+ widget_id 隔离；同一个 widget id 的缓存供
 * 组件重挂载复用，撤销恢复同 id 时能看到旧内存状态，再重新拉服务端快照。
 * 动作按顺序串行发出，服务端每次返回完整状态后覆盖本地；
 * 发起时冻结 payload（除 id 外的内容），避免前一个动作完成前输入又被改掉。
 */
function createWorkbenchPersonalState(widgetId: string): WorkbenchPersonalState {
  let actionQueue: Promise<void> = Promise.resolve()
  let pendingCount = 0
  let loadSeq = 0
  let actionEpoch = 0
  const pendingAddIds = new Map<string, string>()

  function applyPayload(raw: any) {
    const next = normalizePayload(raw)
    state.todos = next.todos
    state.milestones = next.milestones
    state.focus = next.focus
    state.serverOffsetMs = next.server_now_ms - Date.now()
    state.loaded = true
    // 响应丢失的 add 可能已在服务端落地，随后一次成功 GET 会把它带回来。
    // 此时清掉待复用 id，避免用户下一次“再加一条同样的”被当成幂等重试吞掉。
    const existingIds = new Set([
      ...state.todos.map((item) => item.id),
      ...state.milestones.map((item) => item.id),
    ])
    for (const [key, id] of pendingAddIds) {
      if (existingIds.has(id)) pendingAddIds.delete(key)
    }
  }

  function newPersonalId(prefix: string): string {
    const random =
      typeof globalThis.crypto?.randomUUID === "function"
        ? globalThis.crypto.randomUUID()
        : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`
    return `${prefix}-${random}`.slice(0, 64)
  }

  async function load(): Promise<void> {
    const seq = ++loadSeq
    state.loading = true
    state.error = ""
    state.errorArea = ""
    let epoch = actionEpoch
    try {
      // 先等正在执行的动作落地，再读最新快照；否则动作响应之后回来的旧 GET
      // 会把刚成功的操作覆盖回去。
      if (pendingCount > 0) await actionQueue
      if (seq !== loadSeq) return
      epoch = actionEpoch
      const response = await axios.get(PERSONAL_STATE_URL, {
        params: { widget_id: widgetId },
      })
      if (seq !== loadSeq || epoch !== actionEpoch) return
      applyPayload(response.data?.data)
      state.error = ""
      state.errorArea = ""
    } catch (err: any) {
      if (seq !== loadSeq || epoch !== actionEpoch) return
      state.error = errorDetail(err, "工作台个人数据加载失败，请稍后重试")
      state.errorArea = ""
    } finally {
      if (seq === loadSeq) state.loading = false
    }
  }

  function enqueueAction(
    action: Record<string, unknown>,
    fallback: string,
    area: WorkbenchPersonalErrorArea,
  ): Promise<boolean> {
    if (!state.loaded) {
      state.error = "工作台个人数据尚未加载，请先重试加载"
      state.errorArea = area
      return Promise.resolve(false)
    }
    // 只要求已成功加载过基线；刷新中的 GET 会被 actionEpoch 的变化作废，不能
    // 因为后台刷新就拒绝用户刚提交的动作。UI 按钮仍用 loading 做禁用反馈；
    // 配置抽屉里改专注时长的入口不依赖按钮 disabled。
    actionEpoch += 1
    pendingCount += 1
    state.pending = true
    const task = actionQueue.then(async () => {
      try {
        const response = await axios.post(PERSONAL_ACTION_URL, {
          ...action,
          widget_id: widgetId,
        })
        applyPayload(response.data?.data)
        state.error = ""
        state.errorArea = ""
        return true
      } catch (err: any) {
        state.error = errorDetail(err, fallback)
        state.errorArea = area
        return false
      } finally {
        pendingCount -= 1
        state.pending = pendingCount > 0
      }
    })
    actionQueue = task.then(
      () => undefined,
      () => undefined,
    )
    return task
  }

  function enqueueAdd(
    mapPrefix: "todo" | "ms",
    key: string,
    buildAction: (id: string) => Record<string, unknown>,
    fallback: string,
    area: WorkbenchPersonalErrorArea,
  ): Promise<boolean> {
    const mapKey = `${mapPrefix}:${key}`
    let id = pendingAddIds.get(mapKey)
    if (!id) {
      id = newPersonalId(mapPrefix)
      pendingAddIds.set(mapKey, id)
    }
    return enqueueAction(buildAction(id), fallback, area).then((ok) => {
      if (ok) pendingAddIds.delete(mapKey)
      return ok
    })
  }

  const state = reactive<WorkbenchPersonalState>({
    todos: [],
    milestones: [],
    focus: defaultFocus(),
    loading: false,
    loaded: false,
    pending: false,
    error: "",
    errorArea: "",
    serverOffsetMs: 0,
    load,
    addTodo: (text) =>
      enqueueAdd(
        "todo",
        text.trim(),
        (id) => ({ kind: "add_todo", id, text }),
        "添加待办失败",
        "todo",
      ),
    toggleTodo: (id, done) =>
      enqueueAction({ kind: "toggle_todo", id, done }, "更新待办失败", "todo"),
    deleteTodo: (id) => enqueueAction({ kind: "delete_todo", id }, "删除待办失败", "todo"),
    addMilestone: (title, targetDate) =>
      enqueueAdd(
        "ms",
        `${title}\u0000${targetDate}`,
        (id) => ({ kind: "add_milestone", id, title, target_date: targetDate }),
        "添加里程碑失败",
        "milestone",
      ),
    deleteMilestone: (id) =>
      enqueueAction({ kind: "delete_milestone", id }, "删除里程碑失败", "milestone"),
    startFocus: () => enqueueAction({ kind: "focus_start" }, "开始专注失败", "focus"),
    pauseFocus: () => enqueueAction({ kind: "focus_pause" }, "暂停专注失败", "focus"),
    resetFocus: () => enqueueAction({ kind: "focus_reset" }, "重置专注失败", "focus"),
    setFocusDuration: (minutes) =>
      enqueueAction(
        { kind: "focus_set_duration", minutes },
        "修改专注时长失败",
        "focus",
      ),
  })

  return state
}

const personalStates = new Map<string, WorkbenchPersonalState>()

function personalStateCacheKey(widgetId: string): string {
  const userInfo = useUser().userInfo.value
  const rawUserId = userInfo?.user_id ?? userInfo?.id
  const userId = rawUserId === null || rawUserId === undefined ? "" : String(rawUserId)
  return `${userId}:${widgetId}`
}

/**
 * 读取已经由卡片挂载建立的状态；不会创建状态或发起请求，供页面配置抽屉
 * 在当前 widget 的 state 上读取专注时长/下发 setFocusDuration。
 */
export function getWorkbenchPersonalState(
  widgetId: string,
): WorkbenchPersonalState | undefined {
  return personalStates.get(personalStateCacheKey(widgetId))
}

function getOrCreatePersonalState(widgetId: string): WorkbenchPersonalState {
  const key = personalStateCacheKey(widgetId)
  let state = personalStates.get(key)
  if (!state) {
    state = createWorkbenchPersonalState(widgetId)
    personalStates.set(key, state)
  }
  return state
}

/**
 * 在卡片组件 setup 中调用：按 widget.id 建立/复用独立 state，并在组件挂载后
 * 首次拉取、监听可见性变化刷新；卸载时只移除自己的监听，保留内存缓存。
 */
export function useWorkbenchPersonalState(widgetId: string): WorkbenchPersonalState {
  const state = getOrCreatePersonalState(widgetId)
  const handleVisibilityChange = () => {
    if (document.visibilityState === "visible") void state.load()
  }
  const handleWindowFocus = () => {
    void state.load()
  }

  onMounted(() => {
    document.addEventListener("visibilitychange", handleVisibilityChange)
    window.addEventListener("focus", handleWindowFocus)
    void state.load()
  })
  onBeforeUnmount(() => {
    document.removeEventListener("visibilitychange", handleVisibilityChange)
    window.removeEventListener("focus", handleWindowFocus)
  })

  return state
}
