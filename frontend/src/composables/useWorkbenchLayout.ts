import { computed, ref } from "vue"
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
  const draftSnapshot = ref<WorkbenchView[] | null>(null)
  const draftActiveViewId = ref<string>("")

  // 固化报表指标快照缓存：report_id -> snapshot
  const reportMetrics = ref<Record<string, WorkbenchReportMetricSnapshot>>({})
  const reportMetricsLoading = ref(false)
  let persistSeq = 0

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
      const response = await axios.post("/api/portal/workbench/widgets/report-metrics", {
        report_ids: ids,
      })
      const items = response.data?.data?.items as Record<string, WorkbenchReportMetricSnapshot> | undefined
      if (items && typeof items === "object") {
        reportMetrics.value = { ...reportMetrics.value, ...items }
      }
    } catch {
      // 指标卡拉取失败不打断整个工作台，保留已有快照
    } finally {
      reportMetricsLoading.value = false
    }
  }

  const loadLayout = async () => {
    loading.value = true
    error.value = ""
    try {
      const response = await axios.get("/api/portal/workbench/layout")
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      if (data && Array.isArray(data.views) && data.views.length > 0) {
        layout.value = data
      }
      await loadReportMetrics()
    } catch {
      // 布局接口异常时退回默认视图，确保页面始终可用
      error.value = "自定义工作台布局加载失败，已使用默认布局。"
    } finally {
      loading.value = false
    }
  }

  const persistLayout = async (nextViews?: WorkbenchView[], nextActiveId?: string): Promise<boolean> => {
    const payloadViews = nextViews || layout.value.views
    const payloadActiveId = nextActiveId || layout.value.active_view_id
    const seq = ++persistSeq
    saving.value = true
    error.value = ""
    try {
      const response = await axios.put("/api/portal/workbench/layout", {
        active_view_id: payloadActiveId,
        views: payloadViews,
      })
      // 丢弃过期并发保存响应，防止快速连续勾选待办或切视图被旧结果回写覆盖
      if (seq !== persistSeq) return true
      const data = response.data?.data as WorkbenchLayoutPayload | undefined
      if (data && Array.isArray(data.views) && data.views.length > 0) {
        layout.value = data
      }
      await loadReportMetrics()
      return true
    } catch (err: any) {
      if (seq === persistSeq) {
        error.value = err?.response?.data?.detail || "保存工作台布局失败，请稍后重试。"
      }
      return false
    } finally {
      if (seq === persistSeq) {
        saving.value = false
      }
    }
  }

  const enterEditMode = () => {
    draftSnapshot.value = cloneViews(layout.value.views)
    draftActiveViewId.value = layout.value.active_view_id
    editing.value = true
    error.value = ""
  }

  const cancelEditMode = () => {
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
    const ok = await persistLayout()
    if (ok) {
      draftSnapshot.value = null
      draftActiveViewId.value = ""
      editing.value = false
    }
    return ok
  }

  const resetLayoutToDefault = async (): Promise<boolean> => {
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
      editing.value = false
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
    layout.value = { ...layout.value, active_view_id: viewId }
    await loadReportMetrics()
    if (!editing.value && layout.value.customized) {
      void persistLayout()
    }
  }

  const createView = (name: string, preset: WorkbenchPresetKey) => {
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
      void persistLayout()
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
