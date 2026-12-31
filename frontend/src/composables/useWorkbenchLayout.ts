import { computed, onScopeDispose, ref, watch } from "vue"
import axios from "@/utils/axios"
import {
  WORKBENCH_PRESET_OPTIONS,
  WORKBENCH_MAX_VIEWS,
  WORKBENCH_MAX_WIDGETS_PER_VIEW,
  buildPresetWidgets,
  type WorkbenchPresetKey,
} from "@/constants/workbenchCatalog"
import {
  normalizeWorkbenchHeightViews,
  snapWorkbenchHeightToTrack,
} from "@/utils/workbenchHeightTrack"
import { useUser } from "@/composables/useUser"
import { setPersistedPersonalWidgetIds } from "@/composables/useWorkbenchPersonalState"
import { validateWorkbenchViewsForRestore } from "@/utils/workbenchLayoutRestore"
import {
  normalizeWorkbenchUserId,
  resolveWorkbenchDraftWriteTarget,
  workbenchDraftStorageKey,
} from "@/utils/workbenchIdentityLifecycle"
import {
  resolveWorkbenchPersistBaselineMerge,
  resolveWorkbenchPersistResponseDisposition,
} from "@/utils/workbenchPersistLifecycle"
import type {
  WorkbenchLayoutPayload,
  WorkbenchReportMetricSnapshot,
  WorkbenchView,
  WorkbenchWidget,
  WorkbenchWidgetSpan,
} from "@/types/workbench"

function cloneViews(views: WorkbenchView[]): WorkbenchView[] {
  return JSON.parse(JSON.stringify(views))
}

export function stripPersonalDraftConfig(views: WorkbenchView[]): WorkbenchView[] {
  return views.map((view) => ({
    ...view,
    widgets: view.widgets.map((widget) =>
      widget.type === "focus_countdown" || widget.type === "notes"
        ? { ...widget, config: {} }
        : widget,
    ),
  }))
}

function collectPersonalWidgetIds(views: WorkbenchView[]): string[] {
  const ids: string[] = []
  for (const view of views) {
    for (const widget of view.widgets) {
      if (widget.type === "notes" || widget.type === "focus_countdown") {
        ids.push(widget.id)
      }
    }
  }
  return ids
}

function withNormalizedHeightTracks(payload: WorkbenchLayoutPayload): WorkbenchLayoutPayload {
  const views = normalizeWorkbenchHeightViews(payload.views)
  return views === payload.views ? payload : { ...payload, views }
}

type PersistOutcome = "saved" | "superseded" | "failed" | "conflict"

interface WorkbenchEditSnapshot {
  views: WorkbenchView[]
  active_view_id: string
  default_view_id: string | null
}

interface WorkbenchLocalDraft extends WorkbenchEditSnapshot {
  version: number
  saved_at: number
  revision: number
}

const MAX_EDIT_HISTORY = 30
const LOCAL_DRAFT_VERSION = 1

function makeDefaultLayout(): WorkbenchLayoutPayload {
  return {
    customized: false,
    storage_ready: true,
    active_view_id: "default",
    default_view_id: null,
    schema_version: 1,
    revision: 0,
    views: [
      {
        id: "default",
        name: "日常总览",
        preset: "classic",
        widgets: buildPresetWidgets("classic"),
      },
    ],
  }
}

export function useWorkbenchLayout() {
  const userInfo = useUser().userInfo
  const currentUserId = computed(() =>
    normalizeWorkbenchUserId(userInfo.value?.user_id ?? userInfo.value?.id),
  )
  const layout = ref<WorkbenchLayoutPayload>(makeDefaultLayout())
  const loading = ref(false)
  const saving = ref(false)
  const error = ref("")
  const editing = ref(false)
  const enteringEdit = ref(false)
  const layoutLoadFailed = ref(false)
  const draftSnapshot = ref<WorkbenchView[] | null>(null)
  const draftActiveViewId = ref<string>("")
  const draftDefaultViewId = ref<string | null>(null)
  const lastSavedLayout = ref<{
    views: WorkbenchView[]
    active_view_id: string
    default_view_id: string | null
    revision: number
  } | null>(null)
  const undoStack = ref<WorkbenchEditSnapshot[]>([])
  const redoStack = ref<WorkbenchEditSnapshot[]>([])
  const localDraft = ref<WorkbenchLocalDraft | null>(null)
  const localDraftSavedAt = ref<number | null>(null)
  const localDraftSaveFailed = ref(false)
  const restoringDraft = ref(false)
  const canUndo = computed(() => editing.value && undoStack.value.length > 0)
  const canRedo = computed(() => editing.value && redoStack.value.length > 0)
  const hasRecoverableDraft = computed(() => Boolean(localDraft.value))
  const localDraftStale = computed(
    () => Boolean(localDraft.value) && localDraft.value?.revision !== layout.value.revision,
  )

  // 固化报表指标快照缓存：report_id -> snapshot
  const reportMetrics = ref<Record<string, WorkbenchReportMetricSnapshot>>({})
  const reportMetricsLoading = ref(false)
  let layoutOwnerId: string | null = currentUserId.value
  let draftOwnerId: string | null = null
  let lifecycleAbandoned = false
  let scopeDisposed = false
  let persistSeq = 0
  let loadSeq = 0
  let lastSavedBaselineSeq = 0
  // 保存串行队列 + 布局代际：串行保证同一页面的 PUT 不会乱序覆盖，
  // 代际让 load/reset/cancel 能作废尚未发出的排队保存。
  let layoutEpoch = 0
  let persistChain: Promise<unknown> = Promise.resolve()
  const pendingPersistTasks = ref(0)
  let lastPersistOutcome: PersistOutcome = "saved"
  const persistTimer = ref<ReturnType<typeof setTimeout> | null>(null)
  const AUTOSAVE_DEBOUNCE_MS = 350
  const REPORT_METRICS_BATCH_SIZE = 20

  function hasCurrentLayoutIdentity(): boolean {
    const current = currentUserId.value
    return Boolean(current && layoutOwnerId && current === layoutOwnerId)
  }

  function identityMismatchMessage(): string {
    return "登录身份已发生变化，已阻止旧账号的工作台数据写入当前账号。请重新登录或刷新页面。"
  }

  function cancelScheduledPersist() {
    if (persistTimer.value !== null) {
      clearTimeout(persistTimer.value)
      persistTimer.value = null
    }
  }

  function schedulePersistLayout() {
    cancelScheduledPersist()
    persistTimer.value = setTimeout(() => {
      persistTimer.value = null
      void persistLayout()
    }, AUTOSAVE_DEBOUNCE_MS)
  }

  function hasPendingPersist(): boolean {
    return persistTimer.value !== null || pendingPersistTasks.value > 0
  }

  async function flushPendingPersist(): Promise<PersistOutcome> {
    return (await drainPendingPersists()) ? "saved" : "failed"
  }

  /**
   * 编辑态入口/取消、恢复默认与重新加载都会替换整份本地布局。
   * 递增 persistSeq 让仍在途的旧保存响应失效，并把 saving 复位，避免旧请求
   * 返回后把用户正在编辑的草稿或刚恢复的默认布局覆盖掉。
   */
  function invalidatePendingLayoutResponses() {
    cancelScheduledPersist()
    persistSeq += 1
    loadSeq += 1
    layoutEpoch += 1
    loading.value = false
    saving.value = false
  }

  function captureSavedLayout(
    source: Pick<
      WorkbenchLayoutPayload,
      "views" | "active_view_id" | "default_view_id" | "revision"
    > = layout.value,
  ) {
    lastSavedLayout.value = {
      views: cloneViews(source.views),
      active_view_id: source.active_view_id,
      default_view_id: source.default_view_id ?? null,
      revision: source.revision,
    }
  }

  function layoutFingerprint(
    views: WorkbenchView[],
    activeViewId: string,
    defaultViewId: string | null = null,
  ): string {
    return JSON.stringify({ views, active: activeViewId, default: defaultViewId ?? null })
  }

  function rollbackUnsavedLayout(
    payloadViews: WorkbenchView[],
    payloadActiveId: string,
    payloadDefaultViewId: string | null = null,
    options: { force?: boolean } = {},
  ) {
    const saved = lastSavedLayout.value
    if (!saved || editing.value) return
    if (!options.force) {
      // 只有当前本地状态仍等于失败请求提交的那一份才回滚，避免盖掉用户更新一次的修改。
      const current = layoutFingerprint(
        layout.value.views,
        layout.value.active_view_id,
        layout.value.default_view_id ?? null,
      )
      const sent = layoutFingerprint(payloadViews, payloadActiveId, payloadDefaultViewId ?? null)
      if (current !== sent) return
    }
    layout.value = {
      ...layout.value,
      views: cloneViews(saved.views),
      active_view_id: saved.active_view_id,
      default_view_id: saved.default_view_id,
      revision: saved.revision,
    }
  }

  function currentEditSnapshot(): WorkbenchEditSnapshot {
    return {
      views: cloneViews(layout.value.views),
      active_view_id: layout.value.active_view_id,
      default_view_id: layout.value.default_view_id ?? null,
    }
  }

  function editSnapshotFingerprint(snapshot: WorkbenchEditSnapshot): string {
    return JSON.stringify(snapshot)
  }

  function widgetContentFingerprint(widgets: WorkbenchWidget[]): string {
    return JSON.stringify(
      widgets.map((widget) => {
        const copy: Record<string, unknown> = { ...widget }
        delete copy.id
        return copy
      }),
    )
  }

  let lastUndoGroup = ""
  let lastUndoGroupAt = 0

  /**
   * 编辑态快照历史。groupKey 用于把连续的同类操作（例如逐字输入视图名）
   * 合并成一步撤销；其它操作每次都是独立的一步。
   */
  function recordEditChange(before: WorkbenchEditSnapshot, groupKey?: string): boolean {
    if (editSnapshotFingerprint(before) === editSnapshotFingerprint(currentEditSnapshot())) {
      return false
    }
    const now = Date.now()
    if (groupKey && groupKey === lastUndoGroup && now - lastUndoGroupAt < 1000) {
      lastUndoGroupAt = now
      redoStack.value = []
      return true
    }
    undoStack.value.push(before)
    if (undoStack.value.length > MAX_EDIT_HISTORY) undoStack.value.shift()
    redoStack.value = []
    lastUndoGroup = groupKey || ""
    lastUndoGroupAt = now
    return true
  }

  function editUndoably(mutate: () => void, groupKey?: string): boolean {
    if (!editing.value) {
      mutate()
      return false
    }
    const before = currentEditSnapshot()
    mutate()
    return recordEditChange(before, groupKey)
  }

  function clearEditHistory(): void {
    undoStack.value = []
    redoStack.value = []
    lastUndoGroup = ""
    lastUndoGroupAt = 0
  }

  function applyEditSnapshot(snapshot: WorkbenchEditSnapshot): void {
    layout.value = {
      ...layout.value,
      views: cloneViews(snapshot.views),
      active_view_id: snapshot.active_view_id,
      default_view_id: snapshot.default_view_id,
    }
    void loadReportMetrics()
  }

  function undo(): void {
    if (!canUndo.value) return
    redoStack.value.push(currentEditSnapshot())
    const previous = undoStack.value.pop()
    if (!previous) return
    lastUndoGroup = ""
    applyEditSnapshot(previous)
  }

  function redo(): void {
    if (!canRedo.value) return
    undoStack.value.push(currentEditSnapshot())
    const next = redoStack.value.pop()
    if (!next) return
    lastUndoGroup = ""
    applyEditSnapshot(next)
  }

  function localDraftStorageKey(ownerId: string | null = draftOwnerId): string | null {
    return workbenchDraftStorageKey(ownerId)
  }

  function readLocalDraft(): void {
    const ownerId = currentUserId.value
    const key = localDraftStorageKey(ownerId)
    draftOwnerId = null
    if (!key) {
      localDraft.value = null
      localDraftSavedAt.value = null
      return
    }
    try {
      const raw = localStorage.getItem(key)
      if (!raw) {
        localDraft.value = null
        localDraftSavedAt.value = null
        return
      }
      const parsed = JSON.parse(raw) as Partial<WorkbenchLocalDraft> | null
      if (
        !parsed ||
        parsed.version !== LOCAL_DRAFT_VERSION ||
        !Array.isArray(parsed.views) ||
        parsed.views.length === 0 ||
        typeof parsed.active_view_id !== "string"
      ) {
        localStorage.removeItem(key)
        localDraft.value = null
        localDraftSavedAt.value = null
        return
      }
      const validationError = validateWorkbenchViewsForRestore(parsed.views)
      if (validationError) {
        localStorage.removeItem(key)
        localDraft.value = null
        localDraftSavedAt.value = null
        return
      }
      draftOwnerId = ownerId
      localDraft.value = parsed as WorkbenchLocalDraft
      localDraftSavedAt.value = Number(parsed.saved_at) || Date.now()
      localDraftSaveFailed.value = false
    } catch {
      localDraft.value = null
      localDraftSavedAt.value = null
    }
  }

  function clearStoredLocalDraft(ownerId: string | null = draftOwnerId): void {
    const key = localDraftStorageKey(ownerId)
    if (key) {
      try {
        localStorage.removeItem(key)
      } catch {
        /* 隐私模式 / 存储被禁用时忽略；不影响正常编辑 */
      }
    }
    localDraft.value = null
    localDraftSavedAt.value = null
    localDraftSaveFailed.value = false
  }

  function isEditingDirtyFromBaseline(): boolean {
    if (!editing.value || !draftSnapshot.value) return false
    if (
      layoutFingerprint(
        layout.value.views,
        layout.value.active_view_id,
        layout.value.default_view_id ?? null,
      ) !==
      layoutFingerprint(draftSnapshot.value, draftActiveViewId.value, draftDefaultViewId.value)
    ) {
      return true
    }
    return (layout.value.default_view_id ?? null) !== (draftDefaultViewId.value ?? null)
  }

  function saveLocalDraftNow(): boolean {
    if (!editing.value || !draftSnapshot.value) return true
    // 先验证草稿归属，再做清理/写入：身份变化后不能碰新账号的任何 key。
    const target = resolveWorkbenchDraftWriteTarget(draftOwnerId, currentUserId.value)
    if (!target.key) {
      if (!target.blocked) {
        localDraftSaveFailed.value = true
        localDraftSavedAt.value = null
      }
      return false
    }
    if (!isEditingDirtyFromBaseline()) {
      clearStoredLocalDraft(draftOwnerId)
      return true
    }
    const payload: WorkbenchLocalDraft = {
      version: LOCAL_DRAFT_VERSION,
      saved_at: Date.now(),
      revision: layout.value.revision,
      ...currentEditSnapshot(),
    }
    const key = target.key
    try {
      localStorage.setItem(key, JSON.stringify(payload))
      localDraftSavedAt.value = payload.saved_at
      localDraftSaveFailed.value = false
      return true
    } catch {
      localDraftSaveFailed.value = true
      localDraftSavedAt.value = null
      return false
    }
  }

  let localDraftTimer: ReturnType<typeof setTimeout> | null = null

  function scheduleLocalDraftSave(): void {
    if (!editing.value) return
    if (localDraftTimer !== null) clearTimeout(localDraftTimer)
    localDraftTimer = setTimeout(() => {
      localDraftTimer = null
      saveLocalDraftNow()
    }, 150)
  }

  function flushLocalDraft(): boolean {
    if (localDraftTimer !== null) {
      clearTimeout(localDraftTimer)
      localDraftTimer = null
    }
    return saveLocalDraftNow()
  }

  /**
   * 换号前把旧账号尚未落盘的最后一次编辑写回旧账号自己的 key。
   * 仅在“切换到另一个账号”时调用；登出路径不能走这里，否则会把已经清理的
   * 草稿重新写回本机。
   */
  function flushLocalDraftForIdentitySwitch(): boolean {
    if (localDraftTimer !== null) {
      clearTimeout(localDraftTimer)
      localDraftTimer = null
    }
    if (!editing.value || !draftSnapshot.value) return true
    if (!isEditingDirtyFromBaseline()) return true
    const target = resolveWorkbenchDraftWriteTarget(draftOwnerId, currentUserId.value, {
      preserveOwnerDraft: true,
    })
    if (!target.key) return false
    const payload: WorkbenchLocalDraft = {
      version: LOCAL_DRAFT_VERSION,
      saved_at: Date.now(),
      revision: layout.value.revision,
      ...currentEditSnapshot(),
    }
    const key = target.key
    try {
      localStorage.setItem(key, JSON.stringify(payload))
      localDraftSavedAt.value = payload.saved_at
      localDraftSaveFailed.value = false
      return true
    } catch {
      localDraftSaveFailed.value = true
      localDraftSavedAt.value = null
      return false
    }
  }

  function discardLocalDraft(): void {
    if (localDraftTimer !== null) {
      clearTimeout(localDraftTimer)
      localDraftTimer = null
    }
    clearStoredLocalDraft(draftOwnerId)
    draftOwnerId = null
  }

  watch(
    () => [
      layout.value.views,
      layout.value.active_view_id,
      layout.value.default_view_id,
      layout.value.revision,
    ],
    () => {
      if (editing.value) scheduleLocalDraftSave()
    },
  )

  watch(currentUserId, (next, prev) => {
    if (!prev && next && !editing.value) {
      readLocalDraft()
    }
    // 首屏 userInfo 尚未水合时，即使 loadLayout 失败或返回 layout_invalid（lastSavedLayout 为 null），
    // 水合完成后也应立即绑定当前身份，避免「恢复默认」被误判为跨账号写入而阻断。
    if (!prev && next && !lifecycleAbandoned && layoutOwnerId === null) {
      layoutOwnerId = next
    }
  })

  readLocalDraft()

  onScopeDispose(() => {
    if (localDraftTimer !== null) {
      clearTimeout(localDraftTimer)
      localDraftTimer = null
      saveLocalDraftNow()
    }
    // 路由离开的异步守卫会先 flush；这里兜底其它卸载路径（如父组件卸载），
    // 不把最后 350ms 的自动保存留在已被清理的定时器里。
    if (persistTimer.value !== null) {
      cancelScheduledPersist()
      if (userInfo.value && !layoutLoadFailed.value) {
        if (hasCurrentLayoutIdentity()) void persistLayout()
      }
    }
    // 组件卸载后仍可能收到布局 GET/PUT 回包；这些回包只能更新已销毁的闭包，
    // 尤其不能再改写模块级的个人卡片 ID 集合。保留上面刚发起的最后一次自动保存，
    // 但立即让所有在途请求在响应阶段失效。
    scopeDisposed = true
    loadSeq += 1
    persistSeq += 1
    loading.value = false
    saving.value = false
  })

  /**
   * 身份切换时由页面在确认离开旧身份前调用：取消可取消的定时器，作废所有在途
   * 布局请求，并封锁后续保存。旧账号草稿如需保留，调用方必须先执行 owner-only flush。
   */
  function invalidateForIdentityChange(): void {
    lifecycleAbandoned = true
    if (localDraftTimer !== null) {
      clearTimeout(localDraftTimer)
      localDraftTimer = null
    }
    cancelScheduledPersist()
    persistSeq += 1
    loadSeq += 1
    layoutEpoch += 1
    loading.value = false
    saving.value = false
    draftOwnerId = null
    localDraft.value = null
    localDraftSavedAt.value = null
    localDraftSaveFailed.value = false
    draftSnapshot.value = null
    draftActiveViewId.value = ""
    draftDefaultViewId.value = null
    clearEditHistory()
    editing.value = false
    layoutOwnerId = null
  }

  const views = computed(() => layout.value.views)
  const fallbackView: WorkbenchView = {
    id: "default",
    name: "日常总览",
    preset: "classic",
    widgets: [],
  }
  const activeView = computed<WorkbenchView>(() => {
    const found = layout.value.views.find((v) => v.id === layout.value.active_view_id)
    return found ?? layout.value.views[0] ?? fallbackView
  })

  const collectActiveReportIds = (): string[] => {
    const ids = new Set<string>()
    for (const widget of activeView.value?.widgets || []) {
      if ((widget.type === "kpi" || widget.type === "report_chart") && widget.config?.report_id) {
        ids.add(String(widget.config.report_id))
      } else if (widget.type === "multi_kpi" && Array.isArray(widget.config?.metrics)) {
        for (const metric of widget.config.metrics) {
          if (metric.report_id) ids.add(String(metric.report_id))
        }
      }
    }
    return Array.from(ids)
  }

  let activeReportMetricFetches = 0
  let reportMetricSeq = 0
  const latestReportMetricSeqById = new Map<string, number>()

  const loadReportMetrics = async (explicitIds?: string[]) => {
    if (scopeDisposed || lifecycleAbandoned) return
    const ids = explicitIds && explicitIds.length ? explicitIds : collectActiveReportIds()
    if (!ids.length) return
    const seq = ++reportMetricSeq
    for (const id of ids) {
      latestReportMetricSeqById.set(id, seq)
    }
    activeReportMetricFetches += 1
    reportMetricsLoading.value = true
    try {
      // 单视图最多 24 张卡、multi_kpi 每人可带 5 份报表，合法布局的报表数可能
      // 超过 20。按 20 个分片请求，单片失败不影响其它片。
      for (let start = 0; start < ids.length; start += REPORT_METRICS_BATCH_SIZE) {
        if (scopeDisposed || lifecycleAbandoned) return
        const chunk = ids.slice(start, start + REPORT_METRICS_BATCH_SIZE)
        try {
          const response = await axios.post("/api/portal/workbench/widgets/report-metrics", {
            report_ids: chunk,
          })
          if (scopeDisposed || lifecycleAbandoned) return
          const items = response.data?.data?.items as Record<string, WorkbenchReportMetricSnapshot> | undefined
          if (items && typeof items === "object") {
            const fresh: Record<string, WorkbenchReportMetricSnapshot> = {}
            for (const [rid, snapshot] of Object.entries(items)) {
              if ((latestReportMetricSeqById.get(rid) ?? 0) <= seq) {
                fresh[rid] = snapshot
              }
            }
            if (Object.keys(fresh).length) {
              reportMetrics.value = { ...reportMetrics.value, ...fresh }
            }
          }
        } catch {
          // 单片失败保留已有快照，继续拉取其它片
        }
      }
    } finally {
      activeReportMetricFetches = Math.max(0, activeReportMetricFetches - 1)
      if (!scopeDisposed) {
        reportMetricsLoading.value = activeReportMetricFetches > 0
      }
    }
  }

  const loadLayout = async () => {
    if (lifecycleAbandoned) return
    invalidatePendingLayoutResponses()
    const seq = loadSeq
    const requestIdentity = currentUserId.value
    loading.value = true
    error.value = ""
    try {
      const response = await axios.get("/api/portal/workbench/layout")
      if (scopeDisposed || lifecycleAbandoned) return
      if (seq !== loadSeq) return
      // 请求发出时已有身份，但回来时身份已变：这份数据属于旧账号，不能进入当前页。
      // requestIdentity 为 null 只表示首屏 userInfo 尚未水合，允许按同一 Cookie 接收后定归属。
      if (requestIdentity !== null && currentUserId.value !== requestIdentity) return
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      if (data && Array.isArray(data.views) && data.views.length > 0) {
        const loaded = withNormalizedHeightTracks(data)
        // 用户固定的默认入口打开时优先于上次停留的视图；未固定时沿用 active_view_id。
        if (
          !data.layout_invalid &&
          data.default_view_id &&
          loaded.views.some((view) => view.id === data.default_view_id)
        ) {
          loaded.active_view_id = data.default_view_id
        }
        layout.value = loaded
        layoutOwnerId = currentUserId.value
        clearEditHistory()
        if (data.layout_invalid) {
          layoutLoadFailed.value = true
          error.value = "工作台布局数据异常，已使用默认布局；为防止覆盖原配置，保存已暂停。可重试或恢复默认。"
        } else {
          layoutLoadFailed.value = false
          captureSavedLayout()
          lastSavedBaselineSeq = persistSeq
          setPersistedPersonalWidgetIds(collectPersonalWidgetIds(loaded.views))
        }
      } else {
        layoutLoadFailed.value = true
        error.value = "工作台布局接口返回了无效数据，已使用默认布局。"
      }
      if (!scopeDisposed && !lifecycleAbandoned) await loadReportMetrics()
    } catch {
      if (scopeDisposed || lifecycleAbandoned) return
      if (seq !== loadSeq) return
      if (requestIdentity !== null && currentUserId.value !== requestIdentity) return
      // 布局接口异常时退回默认视图，确保页面始终可用
      layoutLoadFailed.value = true
      error.value = "自定义工作台布局加载失败，已使用默认布局。"
    } finally {
      if (seq === loadSeq && !scopeDisposed) loading.value = false
    }
  }

  /**
   * 接受视图分享后，服务端已经返回完整的接收人布局。这里直接采用该布局，
   * 避免再发一次 GET 造成闪烁；只有当前账号、非编辑且没有待保存修改时才允许接管。
   */
  const applyServerLayout = (payload: WorkbenchLayoutPayload): boolean => {
    if (scopeDisposed || lifecycleAbandoned) return false
    if (editing.value || hasPendingPersist() || enteringEdit.value || saving.value) return false
    if (loading.value) return false
    if (hasRecoverableDraft.value) return false
    if (!hasCurrentLayoutIdentity()) return false
    if (payload.layout_invalid || payload.storage_ready === false) return false
    if (!Array.isArray(payload.views) || payload.views.length === 0) return false

    invalidatePendingLayoutResponses()
    const loaded = withNormalizedHeightTracks(payload)
    layout.value = loaded
    layoutOwnerId = currentUserId.value
    clearEditHistory()
    layoutLoadFailed.value = false
    error.value = ""
    captureSavedLayout()
    lastSavedBaselineSeq = persistSeq
    setPersistedPersonalWidgetIds(collectPersonalWidgetIds(loaded.views))
    void loadReportMetrics()
    return true
  }

  /**
   * 接受分享后若服务端返回的布局无法直接接管，重新读取一次最新布局。
   * 不能在响应返回时绕过 applyServerLayout 的本地状态门禁：用户可能在等待
   * 期间进入编辑、产生待保存修改或出现本机草稿，此时宁可保持现状并提示，
   * 也不能用一份刚拉到的布局覆盖本地操作。
   */
  const reloadLayoutSafely = async (preferredActiveViewId?: string): Promise<boolean> => {
    if (scopeDisposed || lifecycleAbandoned) return false
    if (editing.value || hasPendingPersist() || enteringEdit.value || saving.value) return false
    if (loading.value || hasRecoverableDraft.value) return false
    if (!hasCurrentLayoutIdentity()) return false
    try {
      const response = await axios.get("/api/portal/workbench/layout")
      if (scopeDisposed || lifecycleAbandoned) return false
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      if (
        !data ||
        data.layout_invalid ||
        !Array.isArray(data.views) ||
        data.views.length === 0
      ) {
        return false
      }
      let activeViewId = data.active_view_id
      if (
        data.default_view_id &&
        data.views.some((view) => view.id === data.default_view_id)
      ) {
        activeViewId = data.default_view_id
      }
      if (
        preferredActiveViewId &&
        data.views.some((view) => view.id === preferredActiveViewId)
      ) {
        activeViewId = preferredActiveViewId
      }
      const candidate: WorkbenchLayoutPayload = {
        ...data,
        active_view_id: activeViewId,
      }
      return applyServerLayout(candidate)
    } catch {
      return false
    }
  }

  async function persistLayoutNow(
    payloadViews: WorkbenchView[],
    payloadActiveId: string,
    payloadDefaultViewId?: string | null,
  ): Promise<PersistOutcome> {
    if (lifecycleAbandoned) return "superseded"
    if (!hasCurrentLayoutIdentity()) {
      error.value = identityMismatchMessage()
      layoutLoadFailed.value = true
      return "failed"
    }
    if (layoutLoadFailed.value) {
      error.value = "工作台布局尚未成功加载，已阻止保存以保护原配置。请先重试或恢复默认布局。"
      return "failed"
    }
    cancelScheduledPersist()
    const payloadFingerprint = layoutFingerprint(
      payloadViews,
      payloadActiveId,
      payloadDefaultViewId ?? null,
    )
    const seq = ++persistSeq
    saving.value = true
    error.value = ""
    try {
      const response = await axios.put("/api/portal/workbench/layout", {
        active_view_id: payloadActiveId,
        // 空字符串表示“取消固定的默认视图”；null/省略在服务端表示沿用历史值。
        default_view_id: payloadDefaultViewId ?? "",
        views: stripPersonalDraftConfig(payloadViews),
        revision: layout.value.revision,
      })
      const disposition = resolveWorkbenchPersistResponseDisposition({
        lifecycleAbandoned,
        sameOwner: currentUserId.value === layoutOwnerId,
        scopeDisposed,
      })
      if (disposition === "abandon") return "superseded"
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      const validData = Boolean(data && Array.isArray(data.views) && data.views.length > 0)
      let acceptedBaseline = false
      // 成功响应确认了服务端当前状态，即使响应已经被更新的请求取代，
      // 也应作为后续失败回滚的基线；但它不能回写已经继续变化的本地草稿。
      const baseline = resolveWorkbenchPersistBaselineMerge({
        validData,
        requestSeq: seq,
        lastSavedBaselineSeq,
        responseRevision: data?.revision,
        localRevision: layout.value.revision,
      })
      if (baseline.acceptedBaseline) {
        lastSavedBaselineSeq = seq
        captureSavedLayout(data!)
        // 卸载后的响应只允许合并闭包内的基线/revision，供排队中的最后一笔保存使用；
        // 模块级个人卡片 ID 属于当前页面/身份，绝不能再被已销毁的旧页面改写。
        if (disposition === "apply") {
          setPersistedPersonalWidgetIds(collectPersonalWidgetIds(data!.views))
        }
        acceptedBaseline = true
      }
      // 服务端确认的新修订号必须立即并入本地基线：即使这次响应因为保存期间
      // 本地仍有改动而不回写 views，下一次保存也不能继续拿旧 revision 去撞 409。
      if (acceptedBaseline && layout.value.revision !== baseline.revision) {
        layout.value = { ...layout.value, revision: baseline.revision }
      }
      // 组件卸载后不再回写已销毁页面的 UI 状态；但上面的 revision 合并必须保留，
      // 否则 onScopeDispose 排队的最后一笔 PUT 会拿旧 revision 去撞 409。
      if (disposition === "finalize-after-dispose") return "superseded"
      // 丢弃过期并发保存响应；也要防止“防抖等待期间本地又有新改动”时旧响应覆盖新改动。
      if (seq !== persistSeq) return "superseded"
      if (
        layoutFingerprint(
          layout.value.views,
          layout.value.active_view_id,
          layout.value.default_view_id ?? null,
        ) !== payloadFingerprint
      ) {
        // 服务端已经把“点保存时的那一版”落库。之后再点取消必须回到这一版，
        // 不能恢复成进入编辑前更旧的 draftSnapshot；否则下一次自动保存会把它覆盖掉。
        if (editing.value) {
          draftSnapshot.value = cloneViews(validData ? data!.views : payloadViews)
          draftActiveViewId.value = validData ? data!.active_view_id : payloadActiveId
          draftDefaultViewId.value = validData
            ? (data!.default_view_id ?? null)
            : (payloadDefaultViewId ?? null)
        }
        if (pendingPersistTasks.value <= 1) {
          if (editing.value) {
            error.value = "保存期间布局又有改动，已保留你的最新修改；请再次点击「保存布局」。"
          } else if (persistTimer.value === null && !layoutLoadFailed.value) {
            schedulePersistLayout()
          }
        }
        return "superseded"
      }
      if (validData) {
        layout.value = withNormalizedHeightTracks(data!)
      }
      // 保存已经落库，不要在返回 saved 前再等待一轮指标网络请求：
      // 那段 await 期间用户仍可继续编辑，而 saveEditMode 随后会清掉草稿与撤销历史，
      // 把没有被保存的新改动伪装成“已保存”。指标刷新失败不影响本次保存结果。
      void loadReportMetrics()
      return "saved"
    } catch (err: any) {
      if (err?.response?.status === 409) {
        if (seq === persistSeq) {
          error.value =
            err?.response?.data?.detail ||
            "工作台布局已被其他窗口或设备更新，请刷新页面获取最新布局后再试。"
          if (!editing.value) {
            // 非编辑态遇到 409 并准备作废全部后续排队任务时，必须无条件回滚到最近一次
            // 服务端确认的基线，否则被作废的乐观修改会永久残留在界面上。
            rollbackUnsavedLayout(payloadViews, payloadActiveId, payloadDefaultViewId ?? null, {
              force: true,
            })
            // 不能在这里直接 loadLayout：GET 在途期间用户可能又改了布局、排了新的保存，
            // 无条件用回包整份替换会把新修改静默作废。改为暂停自动保存并交给用户点重试。
            layoutLoadFailed.value = true
            invalidatePendingLayoutResponses()
            error.value =
              "工作台布局已被其他窗口或设备更新，本地版本已过期。请点击「重试加载布局」获取最新布局后再操作。"
          }
        }
        return "conflict"
      }
      if (
        seq === persistSeq &&
        layoutFingerprint(
          layout.value.views,
          layout.value.active_view_id,
          layout.value.default_view_id ?? null,
        ) === payloadFingerprint
      ) {
        error.value = err?.response?.data?.detail || "保存工作台布局失败，请稍后重试。"
        // 后面还有排队保存时不能回滚：下一笔用的是入队时的新快照，回滚会把它们的输入
        // 改成旧布局，接着“保存成功”反而把旧布局固化下来。
        if (pendingPersistTasks.value <= 1) {
          rollbackUnsavedLayout(payloadViews, payloadActiveId, payloadDefaultViewId ?? null)
          if (!editing.value) {
            // 最终失败后不能假装还是已加载状态：像加载失败一样暂停保存/编辑，
            // 让用户用「重试加载布局」拿到服务端基线后再继续，同时保留这条错误提示。
            layoutLoadFailed.value = true
            error.value = `${error.value} 请点击「重试加载布局」重新载入最新配置后再试。`
          }
        }
        return "failed"
      }
      return "superseded"
    } finally {
      if (seq === persistSeq) {
        saving.value = false
      }
    }
  }

  /**
   * 同一页面的保存请求串行执行：上一笔 PUT 落库后下一笔才发出。
   * 每次调用仍各自返回结果；排在 load/reset/取消之后才轮到的排队请求
   * 会因 layoutEpoch 已变而作废，不会把旧快照在重置后重新写回去。
   */
  function persistLayout(
    nextViews?: WorkbenchView[],
    nextActiveId?: string,
  ): Promise<PersistOutcome> {
    if (lifecycleAbandoned) return Promise.resolve("superseded")
    // 入队时就冻结这一笔要保存的内容。否则前一笔记失败回滚后，排在后面的任务
    // 才去读 layout.value，会把回滚后的旧布局当成自己的输入再“成功”保存一次。
    // revision 仍在真正发出时取最新值，这样连续排队保存不会自相矛盾打 409。
    const payloadViews = cloneViews(nextViews ?? layout.value.views)
    const payloadActiveId = nextActiveId ?? layout.value.active_view_id
    const payloadDefaultViewId = layout.value.default_view_id ?? null
    const requestEpoch = layoutEpoch
    pendingPersistTasks.value += 1
    const run = (): Promise<PersistOutcome> =>
      requestEpoch === layoutEpoch
        ? persistLayoutNow(payloadViews, payloadActiveId, payloadDefaultViewId)
        : Promise.resolve("superseded")
    const result = persistChain.then(run, run)
    const settled = result.then(
      (outcome) => {
        lastPersistOutcome = outcome
        pendingPersistTasks.value -= 1
      },
      () => {
        lastPersistOutcome = "failed"
        pendingPersistTasks.value -= 1
      },
    )
    persistChain = settled.then(
      () => undefined,
      () => undefined,
    )
    return result
  }

  async function drainPendingPersists(): Promise<boolean> {
    if (!hasPendingPersist()) return true
    while (persistTimer.value !== null || pendingPersistTasks.value > 0) {
      if (persistTimer.value !== null) {
        cancelScheduledPersist()
        await persistLayout()
      } else {
        await persistChain
      }
    }
    // 最后一笔若失败/冲突/过期，就不能继续把回滚后的旧布局当成“干净状态”进入编辑，
    // 更不能紧接着 error.value = "" 把失败提示擦掉。
    return lastPersistOutcome === "saved"
  }

  let editEnterPromise: Promise<void> | null = null
  const enterEditMode = (): Promise<void> => {
    if (loading.value || layoutLoadFailed.value || editing.value) return Promise.resolve()
    if (lifecycleAbandoned || !hasCurrentLayoutIdentity()) {
      error.value = identityMismatchMessage()
      return Promise.resolve()
    }
    if (editEnterPromise) return editEnterPromise
    editEnterPromise = (async () => {
      enteringEdit.value = true
      try {
        // 先进编辑前，把已经排队的保存全部落完（含界面上还在 350ms 防抖里的那一笔）。
        // 以前用 epoch 直接作废排队项，导致“界面有修改、实际从未发 PUT、刷新就丢”。
        const drained = await drainPendingPersists()
        if (!drained) return
        if (editing.value || loading.value || layoutLoadFailed.value) return
        if (lifecycleAbandoned || !hasCurrentLayoutIdentity()) {
          error.value = identityMismatchMessage()
          return
        }
        invalidatePendingLayoutResponses()
        draftOwnerId = currentUserId.value
        draftSnapshot.value = cloneViews(layout.value.views)
        draftActiveViewId.value = layout.value.active_view_id
        draftDefaultViewId.value = layout.value.default_view_id ?? null
        clearEditHistory()
        editing.value = true
      } finally {
        enteringEdit.value = false
        editEnterPromise = null
      }
    })()
    return editEnterPromise
  }

  const cancelEditMode = () => {
    invalidatePendingLayoutResponses()
    if (draftSnapshot.value) {
      layout.value = {
        ...layout.value,
        views: draftSnapshot.value,
        active_view_id: draftActiveViewId.value || layout.value.active_view_id,
        default_view_id: draftDefaultViewId.value,
      }
    }
    draftSnapshot.value = null
    draftActiveViewId.value = ""
    draftDefaultViewId.value = null
    clearEditHistory()
    discardLocalDraft()
    editing.value = false
    error.value = ""
  }

  const saveEditMode = async (): Promise<boolean> => {
    const outcome = await persistLayout()
    if (outcome === "saved") {
      if (scopeDisposed || lifecycleAbandoned || !hasCurrentLayoutIdentity()) return false
      // 兜底剥离内存中可能残留的个人卡片草稿字段（如 _draft_focus_minutes）
      layout.value = {
        ...layout.value,
        views: stripPersonalDraftConfig(layout.value.views),
      }
      setPersistedPersonalWidgetIds(collectPersonalWidgetIds(layout.value.views))
      draftSnapshot.value = null
      draftActiveViewId.value = ""
      draftDefaultViewId.value = null
      clearEditHistory()
      discardLocalDraft()
      editing.value = false
      return true
    }
    return false
  }

  const restoreLocalDraft = async (): Promise<boolean> => {
    const storedDraft = localDraft.value
    if (!storedDraft || restoringDraft.value) return false
    restoringDraft.value = true
    try {
      await enterEditMode()
      // await 期间用户可能已经点了「丢弃草稿」或再次恢复：认领的草稿已不在时不要应用它。
      if (!editing.value || localDraft.value !== storedDraft) return false
      const baseline = currentEditSnapshot()
      const validViewIds = new Set(storedDraft.views.map((view) => view.id))
      layout.value = {
        ...layout.value,
        views: cloneViews(storedDraft.views),
        active_view_id: validViewIds.has(storedDraft.active_view_id)
          ? storedDraft.active_view_id
          : storedDraft.views[0]?.id || layout.value.active_view_id,
        default_view_id:
          storedDraft.default_view_id && validViewIds.has(storedDraft.default_view_id)
            ? storedDraft.default_view_id
            : null,
      }
      localDraft.value = null
      undoStack.value = [baseline]
      redoStack.value = []
      void loadReportMetrics()
      return true
    } finally {
      restoringDraft.value = false
    }
  }

  const resetLayoutToDefault = async (): Promise<boolean> => {
    if (lifecycleAbandoned || !hasCurrentLayoutIdentity()) {
      error.value = identityMismatchMessage()
      return false
    }
    invalidatePendingLayoutResponses()
    const epoch = layoutEpoch
    saving.value = true
    error.value = ""
    try {
      const response = await axios.delete("/api/portal/workbench/layout", {
        params: { revision: layout.value.revision },
      })
      if (
        scopeDisposed ||
        lifecycleAbandoned ||
        !hasCurrentLayoutIdentity() ||
        epoch !== layoutEpoch
      ) {
        return false
      }
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      if (data && Array.isArray(data.views) && data.views.length > 0) {
        layout.value = withNormalizedHeightTracks(data)
      } else {
        layout.value = makeDefaultLayout()
      }
      draftSnapshot.value = null
      draftActiveViewId.value = ""
      draftDefaultViewId.value = null
      clearEditHistory()
      discardLocalDraft()
      editing.value = false
      layoutLoadFailed.value = false
      captureSavedLayout()
      lastSavedBaselineSeq = persistSeq
      setPersistedPersonalWidgetIds(collectPersonalWidgetIds(layout.value.views))
      if (!scopeDisposed && !lifecycleAbandoned && epoch === layoutEpoch) await loadReportMetrics()
      return true
    } catch (err: any) {
      if (scopeDisposed || lifecycleAbandoned || epoch !== layoutEpoch) return false
      error.value = err?.response?.data?.detail || "恢复默认布局失败，请稍后重试。"
      return false
    } finally {
      if (!scopeDisposed && epoch === layoutEpoch) {
        saving.value = false
      }
    }
  }

  const switchView = async (viewId: string) => {
    if (layout.value.active_view_id === viewId) return
    if (!layout.value.views.some((v) => v.id === viewId)) return
    const hadPendingPersist = persistTimer.value !== null
    cancelScheduledPersist()
    if (editing.value) {
      // 编辑态里 active_view_id 也会随「保存布局」提交进整份快照，所以切换视图
      // 必须和查改一起进撤销历史；否则撤销/重做会把旧快照的 active 带回来，
      // 形成“撤销顺手切了视图”的隐藏状态变化。
      editUndoably(() => {
        layout.value = { ...layout.value, active_view_id: viewId }
      })
      await loadReportMetrics()
      return
    }
    layout.value = { ...layout.value, active_view_id: viewId }
    // 处于布局加载失败/暂停态时仅本地切换视图并拉取指标，不再反复触发保存覆盖错误提示。
    if (!editing.value && !layoutLoadFailed.value && (layout.value.customized || hadPendingPersist)) {
      void persistLayout().then((outcome) => {
        if (outcome !== "saved") void loadReportMetrics()
      })
      return
    }
    await loadReportMetrics()
  }

  function uniqueViewName(base: string): string {
    const clean = (base.trim() || "自定义视图").slice(0, 32)
    const existing = new Set(layout.value.views.map((v) => v.name.trim().toLowerCase()))
    if (!existing.has(clean.toLowerCase())) return clean
    for (let i = 2; i <= 99; i += 1) {
      const suffix = ` ${i}`
      const candidate = `${clean.slice(0, Math.max(1, 32 - suffix.length))}${suffix}`.trimEnd()
      if (!existing.has(candidate.toLowerCase())) return candidate
    }
    return `${clean.slice(0, 27)} ${Date.now().toString().slice(-4)}`
  }

  let copiedWidgetSeq = 0
  function copiedWidgetId(sourceId: string): string {
    copiedWidgetSeq += 1
    return `${sourceId.slice(0, 44)}-copy-${Date.now().toString(36)}-${copiedWidgetSeq}`.slice(0, 64)
  }

  let newViewSeq = 0
  function nextViewId(): string {
    newViewSeq += 1
    return `view-${Date.now().toString(36)}-${newViewSeq}`
  }

  function copiedWidgets(source: WorkbenchWidget[]): WorkbenchWidget[] {
    return (JSON.parse(JSON.stringify(source)) as WorkbenchWidget[]).map((widget, index) => ({
      ...widget,
      id: copiedWidgetId(widget.id || `w-${index}`),
    }))
  }

  const createView = async (
    name: string,
    preset: WorkbenchPresetKey,
    widgetsOverride?: WorkbenchWidget[],
  ): Promise<void> => {
    if (loading.value || layoutLoadFailed.value) return
    if (!editing.value) {
      await enterEditMode()
    }
    if (!editing.value) return
    if (layout.value.views.length >= WORKBENCH_MAX_VIEWS) {
      error.value = `最多允许创建 ${WORKBENCH_MAX_VIEWS} 个工作台视图`
      return
    }
    const trimmed = name.trim() || `自定义视图 ${layout.value.views.length + 1}`
    const id = nextViewId()
    const nextView: WorkbenchView = {
      id,
      name: trimmed.slice(0, 32),
      preset: widgetsOverride !== undefined ? "custom" : preset,
      widgets:
        widgetsOverride !== undefined
          ? copiedWidgets(widgetsOverride)
          : buildPresetWidgets(preset),
    }
    editUndoably(() => {
      layout.value = {
        ...layout.value,
        active_view_id: id,
        views: [...layout.value.views, nextView],
      }
    })
    void loadReportMetrics()
  }

  const renameView = (viewId: string, name: string) => {
    const trimmed = name.trim().slice(0, 32)
    if (!trimmed) return
    const target = layout.value.views.find((view) => view.id === viewId)
    if (!target || target.name === trimmed) return
    editUndoably(
      () => {
        layout.value = {
          ...layout.value,
          views: layout.value.views.map((view) =>
            view.id === viewId ? { ...view, name: trimmed } : view,
          ),
        }
      },
      `rename-view:${viewId}`,
    )
  }

  const renameActiveView = (name: string) => {
    renameView(activeView.value.id, name)
  }

  const deleteView = (viewId: string): boolean => {
    if (layout.value.views.length <= 1) return false
    const index = layout.value.views.findIndex((view) => view.id === viewId)
    if (index < 0) return false
    const remaining = layout.value.views.filter((view) => view.id !== viewId)
    const nextActive =
      layout.value.active_view_id === viewId
        ? remaining[Math.min(index, remaining.length - 1)]?.id
        : layout.value.active_view_id
    if (!nextActive) return false
    editUndoably(() => {
      layout.value = {
        ...layout.value,
        active_view_id: nextActive,
        default_view_id:
          layout.value.default_view_id === viewId ? null : layout.value.default_view_id,
        views: remaining,
      }
    })
    if (layout.value.active_view_id === nextActive) void loadReportMetrics()
    return true
  }

  const deleteActiveView = () => {
    deleteView(activeView.value.id)
  }

  const duplicateView = (viewId: string) => {
    if (!editing.value) return
    if (layout.value.views.length >= WORKBENCH_MAX_VIEWS) {
      error.value = `最多允许创建 ${WORKBENCH_MAX_VIEWS} 个工作台视图`
      return
    }
    const source = layout.value.views.find((view) => view.id === viewId)
    if (!source) return
    const copy: WorkbenchView = {
      id: nextViewId(),
      name: uniqueViewName(`${source.name} 副本`),
      preset: source.preset,
      widgets: copiedWidgets(source.widgets),
    }
    editUndoably(() => {
      const index = layout.value.views.findIndex((view) => view.id === viewId)
      const next = [...layout.value.views]
      next.splice(index >= 0 ? index + 1 : next.length, 0, copy)
      layout.value = { ...layout.value, views: next, active_view_id: copy.id }
    })
    void loadReportMetrics()
  }

  const moveViewOrder = (viewId: string, delta: -1 | 1): boolean => {
    if (!editing.value) return false
    const index = layout.value.views.findIndex((view) => view.id === viewId)
    const target = index + delta
    if (index < 0 || target < 0 || target >= layout.value.views.length) return false
    editUndoably(() => {
      const next = [...layout.value.views]
      const current = next[index]
      const other = next[target]
      if (!current || !other) return
      next[index] = other
      next[target] = current
      layout.value = { ...layout.value, views: next }
    })
    return true
  }

  const setDefaultView = (viewId: string | null) => {
    if (viewId !== null && !layout.value.views.some((view) => view.id === viewId)) return
    if ((layout.value.default_view_id ?? null) === viewId) return
    editUndoably(() => {
      layout.value = { ...layout.value, default_view_id: viewId }
    })
  }

  const applyPresetToActiveView = (preset: WorkbenchPresetKey) => {
    const currentView = activeView.value
    const targetId = currentView.id
    const nextWidgets = buildPresetWidgets(preset)
    if (
      currentView.preset === preset &&
      widgetContentFingerprint(currentView.widgets) === widgetContentFingerprint(nextWidgets)
    ) {
      return
    }
    editUndoably(() => {
      layout.value = {
        ...layout.value,
        views: layout.value.views.map((v) =>
          v.id === targetId ? { ...v, preset, widgets: nextWidgets } : v,
        ),
      }
    })
    void loadReportMetrics()
  }

  const updateActiveWidgets = (updater: (list: WorkbenchWidget[]) => WorkbenchWidget[]) => {
    const targetId = activeView.value.id
    layout.value = {
      ...layout.value,
      views: layout.value.views.map((v) =>
        v.id === targetId ? { ...v, widgets: updater([...v.widgets]) } : v,
      ),
    }
  }

  const collectWidgetReportIds = (widget: WorkbenchWidget): string[] => {
    const ids: string[] = []
    if (widget.config?.report_id) ids.push(String(widget.config.report_id))
    if (widget.type === "multi_kpi" && Array.isArray(widget.config?.metrics)) {
      for (const m of widget.config.metrics) {
        if (m.report_id) ids.push(String(m.report_id))
      }
    }
    return ids
  }

  const addWidget = (widget: WorkbenchWidget) => {
    if ((activeView.value?.widgets.length || 0) >= WORKBENCH_MAX_WIDGETS_PER_VIEW) {
      error.value = `单个视图最多包含 ${WORKBENCH_MAX_WIDGETS_PER_VIEW} 个组件`
      return
    }
    editUndoably(() => updateActiveWidgets((list) => [...list, widget]))
    const reportIds = collectWidgetReportIds(widget)
    if (reportIds.length) {
      void loadReportMetrics(reportIds)
    }
  }

  const updateWidget = (widget: WorkbenchWidget, autoPersist = false) => {
    editUndoably(() =>
      updateActiveWidgets((list) => list.map((w) => (w.id === widget.id ? widget : w))),
    )
    const reportIds = collectWidgetReportIds(widget)
    if (reportIds.length) {
      void loadReportMetrics(reportIds)
    }
    if (autoPersist && !editing.value) {
      schedulePersistLayout()
    }
  }

  const duplicateWidget = (widgetId: string) => {
    if (!editing.value) return
    const view = activeView.value
    if (view.widgets.length >= WORKBENCH_MAX_WIDGETS_PER_VIEW) {
      error.value = `单个视图最多包含 ${WORKBENCH_MAX_WIDGETS_PER_VIEW} 个组件`
      return
    }
    const index = view.widgets.findIndex((widget) => widget.id === widgetId)
    const source = view.widgets[index]
    if (!source) return
    const copy: WorkbenchWidget = JSON.parse(JSON.stringify(source)) as WorkbenchWidget
    copy.id = copiedWidgetId(source.id)
    copy.title = `${source.title || "组件"} 副本`.slice(0, 60)
    editUndoably(() =>
      updateActiveWidgets((list) => {
        const at = list.findIndex((widget) => widget.id === widgetId)
        if (at < 0) return list
        const next = [...list]
        next.splice(at + 1, 0, copy)
        return next
      }),
    )
    const reportIds = collectWidgetReportIds(copy)
    if (reportIds.length) void loadReportMetrics(reportIds)
  }

  const removeWidget = (widgetId: string) => {
    editUndoably(() => updateActiveWidgets((list) => list.filter((w) => w.id !== widgetId)))
  }

  const setWidgetSpan = (widgetId: string, span: WorkbenchWidgetSpan) => {
    editUndoably(() =>
      updateActiveWidgets((list) => list.map((w) => (w.id === widgetId ? { ...w, span } : w))),
    )
  }

  const setWidgetHeight = (widgetId: string, heightPx: number | null) => {
    editUndoably(() =>
      updateActiveWidgets((list) =>
        list.map((w) => {
          if (w.id !== widgetId) return w
          if (heightPx === null || !Number.isFinite(heightPx)) {
            const next = { ...w }
            delete next.height_px
            return next
          }
          return { ...w, height_px: snapWorkbenchHeightToTrack(heightPx) }
        }),
      ),
    )
  }

  const reorderWidgets = (fromId: string, toId: string) => {
    if (fromId === toId) return
    editUndoably(() =>
      updateActiveWidgets((list) => {
        const fromIndex = list.findIndex((w) => w.id === fromId)
        const toIndex = list.findIndex((w) => w.id === toId)
        if (fromIndex < 0 || toIndex < 0) return list
        const [moved] = list.splice(fromIndex, 1)
        if (!moved) return list
        list.splice(toIndex, 0, moved)
        return list
      }),
    )
  }

  const moveWidget = (widgetId: string, delta: -1 | 1) => {
    editUndoably(() =>
      updateActiveWidgets((list) => {
        const idx = list.findIndex((w) => w.id === widgetId)
        const next = idx + delta
        if (idx < 0 || next < 0 || next >= list.length) return list
        const [moved] = list.splice(idx, 1)
        if (!moved) return list
        list.splice(next, 0, moved)
        return list
      }),
    )
  }

  const resetActiveViewToDefault = () => {
    if (!editing.value) return
    const targetId = activeView.value.id
    const currentPreset = activeView.value.preset
    const knownPreset = WORKBENCH_PRESET_OPTIONS.some((opt) => opt.key === currentPreset)
      ? (currentPreset as WorkbenchPresetKey)
      : "blank"
    const nextWidgets = buildPresetWidgets(knownPreset)
    if (
      activeView.value.preset === knownPreset &&
      widgetContentFingerprint(activeView.value.widgets) === widgetContentFingerprint(nextWidgets)
    ) {
      return
    }
    editUndoably(() => {
      layout.value = {
        ...layout.value,
        views: layout.value.views.map((view) =>
          view.id === targetId
              ? { ...view, preset: knownPreset, widgets: nextWidgets }
            : view,
        ),
      }
    })
    void loadReportMetrics()
  }

  const resetAllViewsToDefault = () => {
    if (!editing.value) return
    const fresh = makeDefaultLayout()
    editUndoably(() => {
      layout.value = {
        ...layout.value,
        views: cloneViews(fresh.views),
        active_view_id: fresh.active_view_id,
        default_view_id: null,
      }
    })
    void loadReportMetrics()
  }

  const importLayoutDraft = (
    views: WorkbenchView[],
    activeViewId?: string | null,
    defaultViewId?: string | null,
  ): boolean => {
    if (!editing.value || !Array.isArray(views) || views.length === 0) return false
    const normalizedViews = normalizeWorkbenchHeightViews(cloneViews(views))
    if (!normalizedViews.length) return false
    const ids = new Set(normalizedViews.map((view) => view.id))
    const active = activeViewId && ids.has(activeViewId)
      ? activeViewId
      : ids.has(layout.value.active_view_id)
        ? layout.value.active_view_id
        : normalizedViews[0]!.id
    const resolvedDefault = defaultViewId && ids.has(defaultViewId) ? defaultViewId : null
    editUndoably(() => {
      layout.value = {
        ...layout.value,
        views: normalizedViews,
        active_view_id: active,
        default_view_id: resolvedDefault,
      }
    })
    void loadReportMetrics()
    return true
  }

  return {
    layout,
    views,
    activeView,
    loading,
    saving,
    error,
    editing,
    enteringEdit,
    reportMetrics,
    reportMetricsLoading,
    layoutLoadFailed,
    hasPendingPersist,
    flushPendingPersist,
    loadLayout,
    applyServerLayout,
    reloadLayoutSafely,
    loadReportMetrics,
    persistLayout,
    enterEditMode,
    restoreLocalDraft,
    cancelEditMode,
    saveEditMode,
    resetLayoutToDefault,
    switchView,
    createView,
    renameView,
    renameActiveView,
    deleteView,
    deleteActiveView,
    duplicateView,
    moveViewOrder,
    setDefaultView,
    applyPresetToActiveView,
    addWidget,
    updateWidget,
    duplicateWidget,
    removeWidget,
    setWidgetSpan,
    setWidgetHeight,
    reorderWidgets,
    moveWidget,
    resetActiveViewToDefault,
    resetAllViewsToDefault,
    importLayoutDraft,
    undo,
    redo,
    canUndo,
    canRedo,
    hasRecoverableDraft,
    localDraftStale,
    localDraftSavedAt,
    localDraftSaveFailed,
    restoringDraft,
    flushLocalDraft,
    flushLocalDraftForIdentitySwitch,
    invalidateForIdentityChange,
    discardLocalDraft,
  }
}
