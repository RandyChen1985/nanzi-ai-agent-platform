import { computed, onScopeDispose, ref } from "vue"
import axios from "@/utils/axios"
import {
  WORKBENCH_MAX_VIEWS,
  WORKBENCH_MAX_WIDGETS_PER_VIEW,
  buildPresetWidgets,
  type WorkbenchPresetKey,
} from "@/constants/workbenchCatalog"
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

type PersistOutcome = "saved" | "superseded" | "failed"

function makeDefaultLayout(): WorkbenchLayoutPayload {
  return {
    customized: false,
    storage_ready: true,
    active_view_id: "default",
    schema_version: 1,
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
  const layout = ref<WorkbenchLayoutPayload>(makeDefaultLayout())
  const loading = ref(false)
  const saving = ref(false)
  const error = ref("")
  const editing = ref(false)
  const layoutLoadFailed = ref(false)
  const draftSnapshot = ref<WorkbenchView[] | null>(null)
  const draftActiveViewId = ref<string>("")
  const lastSavedLayout = ref<{ views: WorkbenchView[]; active_view_id: string } | null>(null)

  // 固化报表指标快照缓存：report_id -> snapshot
  const reportMetrics = ref<Record<string, WorkbenchReportMetricSnapshot>>({})
  const reportMetricsLoading = ref(false)
  let persistSeq = 0
  let loadSeq = 0
  let lastSavedBaselineSeq = 0
  let persistTimer: ReturnType<typeof setTimeout> | null = null
  const AUTOSAVE_DEBOUNCE_MS = 350
  const REPORT_METRICS_BATCH_SIZE = 20

  function cancelScheduledPersist() {
    if (persistTimer !== null) {
      clearTimeout(persistTimer)
      persistTimer = null
    }
  }

  function schedulePersistLayout() {
    cancelScheduledPersist()
    persistTimer = setTimeout(() => {
      persistTimer = null
      void persistLayout()
    }, AUTOSAVE_DEBOUNCE_MS)
  }

  function hasPendingPersist(): boolean {
    return persistTimer !== null
  }

  async function flushPendingPersist(): Promise<PersistOutcome> {
    if (persistTimer === null) return "saved"
    cancelScheduledPersist()
    return await persistLayout()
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
    loading.value = false
    saving.value = false
  }

  function captureSavedLayout(
    source: Pick<WorkbenchLayoutPayload, "views" | "active_view_id"> = layout.value,
  ) {
    lastSavedLayout.value = {
      views: cloneViews(source.views),
      active_view_id: source.active_view_id,
    }
  }

  function layoutFingerprint(views: WorkbenchView[], activeViewId: string): string {
    return JSON.stringify({ views, active: activeViewId })
  }

  function rollbackUnsavedLayout(payloadViews: WorkbenchView[], payloadActiveId: string) {
    const saved = lastSavedLayout.value
    if (!saved || editing.value) return
    // 只有当前本地状态仍等于失败请求提交的那一份才回滚，避免盖掉用户更新一次的修改。
    const current = JSON.stringify({ views: layout.value.views, active: layout.value.active_view_id })
    const sent = JSON.stringify({ views: payloadViews, active: payloadActiveId })
    if (current !== sent) return
    layout.value = {
      ...layout.value,
      views: cloneViews(saved.views),
      active_view_id: saved.active_view_id,
    }
  }

  onScopeDispose(() => {
    // 路由离开的异步守卫会先 flush；这里兜底其它卸载路径（如父组件卸载），
    // 不把最后 350ms 的自动保存留在已被清理的定时器里。
    if (persistTimer !== null) {
      cancelScheduledPersist()
      void persistLayout()
    }
  })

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

  const loadReportMetrics = async (explicitIds?: string[]) => {
    const ids = explicitIds && explicitIds.length ? explicitIds : collectActiveReportIds()
    if (!ids.length) return
    reportMetricsLoading.value = true
    try {
      // 单视图最多 24 张卡、multi_kpi 每人可带 5 份报表，合法布局的报表数可能
      // 超过 20。按 20 个分片请求，单片失败不影响其它片。
      for (let start = 0; start < ids.length; start += REPORT_METRICS_BATCH_SIZE) {
        const chunk = ids.slice(start, start + REPORT_METRICS_BATCH_SIZE)
        try {
          const response = await axios.post("/api/portal/workbench/widgets/report-metrics", {
            report_ids: chunk,
          })
          const items = response.data?.data?.items as Record<string, WorkbenchReportMetricSnapshot> | undefined
          if (items && typeof items === "object") {
            reportMetrics.value = { ...reportMetrics.value, ...items }
          }
        } catch {
          // 单片失败保留已有快照，继续拉取其它片
        }
      }
    } finally {
      reportMetricsLoading.value = false
    }
  }

  const loadLayout = async () => {
    invalidatePendingLayoutResponses()
    const seq = loadSeq
    loading.value = true
    error.value = ""
    try {
      const response = await axios.get("/api/portal/workbench/layout")
      if (seq !== loadSeq) return
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      if (data && Array.isArray(data.views) && data.views.length > 0) {
        layout.value = data
        if (data.layout_invalid) {
          layoutLoadFailed.value = true
          error.value = "工作台布局数据异常，已使用默认布局；为防止覆盖原配置，保存已暂停。可重试或恢复默认。"
        } else {
          layoutLoadFailed.value = false
          captureSavedLayout()
          lastSavedBaselineSeq = persistSeq
        }
      } else {
        layoutLoadFailed.value = true
        error.value = "工作台布局接口返回了无效数据，已使用默认布局。"
      }
      await loadReportMetrics()
    } catch {
      if (seq !== loadSeq) return
      // 布局接口异常时退回默认视图，确保页面始终可用
      layoutLoadFailed.value = true
      error.value = "自定义工作台布局加载失败，已使用默认布局。"
    } finally {
      if (seq === loadSeq) loading.value = false
    }
  }

  const persistLayout = async (
    nextViews?: WorkbenchView[],
    nextActiveId?: string,
  ): Promise<PersistOutcome> => {
    if (layoutLoadFailed.value) {
      error.value = "工作台布局尚未成功加载，已阻止保存以保护原配置。请先重试或恢复默认布局。"
      return "failed"
    }
    cancelScheduledPersist()
    const payloadViews = nextViews || layout.value.views
    const payloadActiveId = nextActiveId || layout.value.active_view_id
    const payloadFingerprint = layoutFingerprint(payloadViews, payloadActiveId)
    const seq = ++persistSeq
    saving.value = true
    error.value = ""
    try {
      const response = await axios.put("/api/portal/workbench/layout", {
        active_view_id: payloadActiveId,
        views: payloadViews,
      })
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      const validData = Boolean(data && Array.isArray(data.views) && data.views.length > 0)
      // 成功响应确认了服务端当前状态，即使响应已经被更新的请求取代，
      // 也应作为后续失败回滚的基线；但它不能回写已经继续变化的本地草稿。
      if (validData && seq >= lastSavedBaselineSeq) {
        lastSavedBaselineSeq = seq
        captureSavedLayout(data!)
      }
      // 丢弃过期并发保存响应；也要防止“防抖等待期间本地又有新改动”时旧响应覆盖新改动。
      if (seq !== persistSeq) return "superseded"
      if (layoutFingerprint(layout.value.views, layout.value.active_view_id) !== payloadFingerprint) {
        return "superseded"
      }
      if (validData) {
        layout.value = data!
      }
      await loadReportMetrics()
      return "saved"
    } catch (err: any) {
      if (
        seq === persistSeq &&
        layoutFingerprint(layout.value.views, layout.value.active_view_id) === payloadFingerprint
      ) {
        error.value = err?.response?.data?.detail || "保存工作台布局失败，请稍后重试。"
        rollbackUnsavedLayout(payloadViews, payloadActiveId)
        return "failed"
      }
      return "superseded"
    } finally {
      if (seq === persistSeq) {
        saving.value = false
      }
    }
  }

  const enterEditMode = () => {
    if (loading.value || layoutLoadFailed.value) return
    if (persistTimer !== null) {
      // 先发出待保存的版本，再进入编辑；响应因随后的 invalidate 被标为 superseded，
      // 不会盖掉编辑草稿。350ms 内点击“自定义”不会丢刚才的改动。
      void flushPendingPersist()
    }
    invalidatePendingLayoutResponses()
    draftSnapshot.value = cloneViews(layout.value.views)
    draftActiveViewId.value = layout.value.active_view_id
    editing.value = true
    error.value = ""
  }

  const cancelEditMode = () => {
    invalidatePendingLayoutResponses()
    if (draftSnapshot.value) {
      layout.value = {
        ...layout.value,
        views: draftSnapshot.value,
        active_view_id: draftActiveViewId.value || layout.value.active_view_id,
      }
    }
    draftSnapshot.value = null
    draftActiveViewId.value = ""
    editing.value = false
    error.value = ""
  }

  const saveEditMode = async (): Promise<boolean> => {
    const outcome = await persistLayout()
    if (outcome === "saved") {
      draftSnapshot.value = null
      draftActiveViewId.value = ""
      editing.value = false
      return true
    }
    return false
  }

  const resetLayoutToDefault = async (): Promise<boolean> => {
    invalidatePendingLayoutResponses()
    saving.value = true
    error.value = ""
    try {
      const response = await axios.delete("/api/portal/workbench/layout")
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      if (data && Array.isArray(data.views) && data.views.length > 0) {
        layout.value = data
      } else {
        layout.value = makeDefaultLayout()
      }
      draftSnapshot.value = null
      draftActiveViewId.value = ""
      editing.value = false
      layoutLoadFailed.value = false
      captureSavedLayout()
      lastSavedBaselineSeq = persistSeq
      await loadReportMetrics()
      return true
    } catch (err: any) {
      error.value = err?.response?.data?.detail || "恢复默认布局失败，请稍后重试。"
      return false
    } finally {
      saving.value = false
    }
  }

  const switchView = async (viewId: string) => {
    if (layout.value.active_view_id === viewId) return
    if (!layout.value.views.some((v) => v.id === viewId)) return
    const hadPendingPersist = persistTimer !== null
    cancelScheduledPersist()
    layout.value = { ...layout.value, active_view_id: viewId }
    // 有待落库的防抖修改或已自定义时立即持久化（persistLayout 内部会刷新报表指标），
    // 避免等待 loadReportMetrics 期间再次切换视图或进编辑态丢失待办/配置修改。
    if (!editing.value && (layout.value.customized || hadPendingPersist)) {
      void persistLayout()
      return
    }
    await loadReportMetrics()
  }

  const createView = (name: string, preset: WorkbenchPresetKey) => {
    if (loading.value || layoutLoadFailed.value) return
    if (layout.value.views.length >= WORKBENCH_MAX_VIEWS) {
      error.value = `最多允许创建 ${WORKBENCH_MAX_VIEWS} 个工作台视图`
      return
    }
    const trimmed = name.trim() || `自定义视图 ${layout.value.views.length + 1}`
    const id = `view-${Date.now().toString(36)}`
    const nextView: WorkbenchView = {
      id,
      name: trimmed.slice(0, 32),
      preset,
      widgets: buildPresetWidgets(preset),
    }
    if (!editing.value) enterEditMode()
    layout.value = {
      ...layout.value,
      active_view_id: id,
      views: [...layout.value.views, nextView],
    }
  }

  const renameActiveView = (name: string) => {
    const trimmed = name.trim().slice(0, 32)
    if (!trimmed) return
    const targetId = activeView.value.id
    layout.value = {
      ...layout.value,
      views: layout.value.views.map((v) => (v.id === targetId ? { ...v, name: trimmed } : v)),
    }
  }

  const deleteActiveView = () => {
    if (layout.value.views.length <= 1) return
    const targetId = activeView.value.id
    const remaining = layout.value.views.filter((v) => v.id !== targetId)
    const nextActive = remaining[0]
    if (!nextActive) return
    layout.value = {
      ...layout.value,
      active_view_id: nextActive.id,
      views: remaining,
    }
  }

  const applyPresetToActiveView = (preset: WorkbenchPresetKey) => {
    const targetId = activeView.value.id
    layout.value = {
      ...layout.value,
      views: layout.value.views.map((v) =>
        v.id === targetId ? { ...v, preset, widgets: buildPresetWidgets(preset) } : v,
      ),
    }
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
    updateActiveWidgets((list) => [...list, widget])
    const reportIds = collectWidgetReportIds(widget)
    if (reportIds.length) {
      void loadReportMetrics(reportIds)
    }
  }

  const updateWidget = (widget: WorkbenchWidget, autoPersist = false) => {
    updateActiveWidgets((list) => list.map((w) => (w.id === widget.id ? widget : w)))
    const reportIds = collectWidgetReportIds(widget)
    if (reportIds.length) {
      void loadReportMetrics(reportIds)
    }
    if (autoPersist && !editing.value) {
      schedulePersistLayout()
    }
  }

  const removeWidget = (widgetId: string) => {
    updateActiveWidgets((list) => list.filter((w) => w.id !== widgetId))
  }

  const setWidgetSpan = (widgetId: string, span: WorkbenchWidgetSpan) => {
    updateActiveWidgets((list) =>
      list.map((w) => (w.id === widgetId ? { ...w, span } : w)),
    )
  }

  const setWidgetHeight = (widgetId: string, heightPx: number | null) => {
    updateActiveWidgets((list) =>
      list.map((w) => {
        if (w.id !== widgetId) return w
        if (heightPx === null || !Number.isFinite(heightPx)) {
          const next = { ...w }
          delete next.height_px
          return next
        }
        const clamped = Math.max(160, Math.min(960, Math.round(heightPx)))
        return { ...w, height_px: clamped }
      }),
    )
  }

  const reorderWidgets = (fromId: string, toId: string) => {
    if (fromId === toId) return
    updateActiveWidgets((list) => {
      const fromIndex = list.findIndex((w) => w.id === fromId)
      const toIndex = list.findIndex((w) => w.id === toId)
      if (fromIndex < 0 || toIndex < 0) return list
      const [moved] = list.splice(fromIndex, 1)
      if (!moved) return list
      list.splice(toIndex, 0, moved)
      return list
    })
  }

  const moveWidget = (widgetId: string, delta: -1 | 1) => {
    updateActiveWidgets((list) => {
      const idx = list.findIndex((w) => w.id === widgetId)
      const next = idx + delta
      if (idx < 0 || next < 0 || next >= list.length) return list
      const [moved] = list.splice(idx, 1)
      if (!moved) return list
      list.splice(next, 0, moved)
      return list
    })
  }

  return {
    layout,
    views,
    activeView,
    loading,
    saving,
    error,
    editing,
    reportMetrics,
    reportMetricsLoading,
    layoutLoadFailed,
    hasPendingPersist,
    flushPendingPersist,
    loadLayout,
    loadReportMetrics,
    persistLayout,
    enterEditMode,
    cancelEditMode,
    saveEditMode,
    resetLayoutToDefault,
    switchView,
    createView,
    renameActiveView,
    deleteActiveView,
    applyPresetToActiveView,
    addWidget,
    updateWidget,
    removeWidget,
    setWidgetSpan,
    setWidgetHeight,
    reorderWidgets,
    moveWidget,
  }
}
