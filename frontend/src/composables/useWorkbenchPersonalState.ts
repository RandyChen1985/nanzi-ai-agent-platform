import { reactive } from "vue"
import axios from "@/utils/axios"
import type {
  WorkbenchFocusState,
  WorkbenchMilestoneItem,
  WorkbenchNoteItem,
  WorkbenchPersonalStatePayload,
} from "@/types/workbench"

const PERSONAL_STATE_URL = "/api/portal/workbench/personal-state"
const PERSONAL_ACTION_URL = "/api/portal/workbench/personal-state/actions"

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
  pending: boolean
  error: string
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
 * 「今日关键待办」「专注与里程碑」的账号级 Redis 状态。
 *
 * 动作按顺序串行发出，服务端每次返回完整状态后覆盖本地；
 * 发起时冻结 payload（除 id 外的内容），避免前一个动作完成前输入又被改掉。
 */
export function useWorkbenchPersonalState(): WorkbenchPersonalState {
  let actionQueue: Promise<void> = Promise.resolve()
  let pendingCount = 0
  let loadSeq = 0

  function applyPayload(raw: any) {
    const next = normalizePayload(raw)
    state.todos = next.todos
    state.milestones = next.milestones
    state.focus = next.focus
    state.serverOffsetMs = next.server_now_ms - Date.now()
  }

  async function load(): Promise<void> {
    const seq = ++loadSeq
    state.loading = true
    state.error = ""
    try {
      const response = await axios.get(PERSONAL_STATE_URL)
      if (seq !== loadSeq) return
      applyPayload(response.data?.data)
    } catch (err: any) {
      if (seq !== loadSeq) return
      state.error = errorDetail(err, "工作台个人数据加载失败，请稍后重试")
    } finally {
      if (seq === loadSeq) state.loading = false
    }
  }

  function enqueueAction(action: Record<string, unknown>, fallback: string): Promise<boolean> {
    pendingCount += 1
    state.pending = true
    const task = actionQueue.then(async () => {
      try {
        const response = await axios.post(PERSONAL_ACTION_URL, action)
        applyPayload(response.data?.data)
        state.error = ""
        return true
      } catch (err: any) {
        state.error = errorDetail(err, fallback)
        return false
      } finally {
        pendingCount -= 1
        state.pending = pendingCount > 0
      }
    })
    actionQueue = task.then(() => undefined)
    return task
  }

  const state = reactive<WorkbenchPersonalState>({
    todos: [],
    milestones: [],
    focus: defaultFocus(),
    loading: false,
    pending: false,
    error: "",
    serverOffsetMs: 0,
    load,
    addTodo: (text) => enqueueAction({ kind: "add_todo", text }, "添加待办失败"),
    toggleTodo: (id, done) =>
      enqueueAction({ kind: "toggle_todo", id, done }, "更新待办失败"),
    deleteTodo: (id) => enqueueAction({ kind: "delete_todo", id }, "删除待办失败"),
    addMilestone: (title, targetDate) =>
      enqueueAction(
        { kind: "add_milestone", title, target_date: targetDate },
        "添加里程碑失败",
      ),
    deleteMilestone: (id) =>
      enqueueAction({ kind: "delete_milestone", id }, "删除里程碑失败"),
    startFocus: () => enqueueAction({ kind: "focus_start" }, "开始专注失败"),
    pauseFocus: () => enqueueAction({ kind: "focus_pause" }, "暂停专注失败"),
    resetFocus: () => enqueueAction({ kind: "focus_reset" }, "重置专注失败"),
    setFocusDuration: (minutes) =>
      enqueueAction({ kind: "focus_set_duration", minutes }, "修改专注时长失败"),
  })

  return state
}
