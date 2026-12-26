<template>
  <div
    class="grid grid-cols-1 gap-4 md:grid-cols-12 md:grid-flow-dense md:auto-rows-[20px]"
    :class="editing ? 'rounded-2xl border border-dashed border-primary/30 bg-primary/[0.02] p-3' : ''"
  >
    <div
      v-for="(widget, index) in widgets"
      :key="widget.id"
      :ref="(el) => bindCardEl(widget.id, el)"
      :style="cardGridStyle(widget)"
      class="relative flex min-w-0 flex-col md:self-start"
      :class="[
        spanClass(widget.span),
        resizingId === widget.id ? 'z-20 transition-none' : 'transition-shadow',
        editing ? 'overflow-hidden rounded-xl ring-1 ring-gray-200 dark:ring-gray-700' : '',
        editing && dragOverId === widget.id ? 'ring-2 ring-primary ring-offset-2 dark:ring-offset-gray-950' : '',
        editing && draggingId === widget.id ? 'opacity-45' : '',
        editing && resizingId === widget.id ? 'ring-2 ring-primary' : '',
      ]"
      :draggable="editing && !resizingId"
      @dragstart="onDragStart($event, widget.id)"
      @dragover="onDragOver($event, widget.id)"
      @dragleave="onDragLeave($event, widget.id)"
      @drop="onDrop($event, widget.id)"
      @dragend="onDragEnd"
    >
      <!-- 编辑态控制条：拖拽排序 + 宽度切换 + 配置 + 移除 -->
      <div
        v-if="editing"
        class="flex flex-wrap items-center gap-1.5 rounded-t-xl border-b border-dashed border-gray-200 bg-gray-50 px-2.5 py-1.5 text-[11px] text-gray-500 dark:border-gray-700 dark:bg-gray-800/80 dark:text-gray-400"
      >
        <span class="inline-flex cursor-grab items-center gap-1 font-semibold text-gray-600 dark:text-gray-300" title="按住拖拽调整卡片顺序">
          <svg class="h-3.5 w-3.5 text-gray-400" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <circle cx="9" cy="6" r="1.5" />
            <circle cx="15" cy="6" r="1.5" />
            <circle cx="9" cy="12" r="1.5" />
            <circle cx="15" cy="12" r="1.5" />
            <circle cx="9" cy="18" r="1.5" />
            <circle cx="15" cy="18" r="1.5" />
          </svg>
          拖拽
        </span>

        <button
          type="button"
          class="rounded p-0.5 hover:bg-gray-200/70 disabled:opacity-30 dark:hover:bg-gray-700"
          :disabled="index === 0"
          title="前移"
          @click="$emit('move', widget.id, -1)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M15 18l-6-6 6-6" />
          </svg>
        </button>
        <button
          type="button"
          class="rounded p-0.5 hover:bg-gray-200/70 disabled:opacity-30 dark:hover:bg-gray-700"
          :disabled="index === widgets.length - 1"
          title="后移"
          @click="$emit('move', widget.id, 1)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M9 18l6-6-6-6" />
          </svg>
        </button>

        <div class="ml-auto inline-flex items-center gap-0.5 rounded-md bg-gray-200/70 p-0.5 dark:bg-gray-900">
          <button
            v-for="opt in WORKBENCH_SPAN_OPTIONS"
            :key="opt.span"
            type="button"
            class="rounded px-1.5 py-0.5 text-[10.5px] font-semibold transition-colors"
            :class="
              widget.span === opt.span
                ? 'bg-white text-primary shadow-2xs dark:bg-gray-800'
                : 'text-gray-500 hover:text-gray-800 dark:text-gray-400'
            "
            @click="$emit('resize', widget.id, opt.span)"
          >
            {{ opt.shortLabel }}
          </button>
        </div>

        <button
          v-if="widget.height_px"
          type="button"
          class="rounded-md bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-primary hover:bg-primary/20"
          title="点击恢复自动适应高度"
          @click="$emit('resize-height', widget.id, null)"
        >
          高 {{ widget.height_px }}px ×
        </button>

        <button
          type="button"
          class="rounded p-1 hover:bg-gray-200/70 hover:text-primary dark:hover:bg-gray-700"
          title="配置组件"
          @click="$emit('configure', widget)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="12" cy="12" r="3" />
            <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.604.852.997 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
          </svg>
        </button>

        <button
          type="button"
          class="rounded p-1 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/40"
          title="移除卡片"
          @click="$emit('remove', widget.id)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M18 6 6 18M6 6l12 12" />
          </svg>
        </button>
      </div>

      <!-- 组件主体分发 -->
      <div
        :ref="(el) => bindBodyEl(widget.id, el)"
        :style="cardBodyStyle(widget)"
        class="min-w-0"
        :class="[
          effectiveWidgetHeight(widget) !== null ? 'min-h-0 shrink-0' : 'flex-1',
          editing
            ? 'pointer-events-none [&>section]:rounded-none [&>section]:border-0 [&>section]:shadow-none'
            : '',
          effectiveWidgetHeight(widget) !== null
            ? widget.type === 'embed_web'
              ? 'overflow-hidden [&>section]:h-full'
              : 'overflow-y-auto [&>section]:h-full [&>section>*:last-child]:min-h-0 [&>section>*:last-child]:overflow-y-auto'
            : '',
        ]"
      >
        <WorkbenchKpiWidget
          v-if="widget.type === 'kpi'"
          :widget="widget"
          :snapshot="widget.config?.report_id ? reportMetrics[widget.config.report_id] : undefined"
          :loading="reportMetricsLoading"
          @configure="$emit('configure', $event)"
          @refresh="$emit('refresh-report', $event)"
          @open-report="(rid, runId) => $emit('open-report', rid, runId)"
          @ask="(prompt) => $emit('quick-ask', prompt)"
        />

        <WorkbenchReportChartWidget
          v-else-if="widget.type === 'report_chart'"
          :widget="widget"
          :snapshot="widget.config?.report_id ? reportMetrics[widget.config.report_id] : undefined"
          :loading="reportMetricsLoading"
          @configure="$emit('configure', $event)"
          @refresh="$emit('refresh-report', $event)"
          @open-report="(rid, runId) => $emit('open-report', rid, runId)"
        />

        <WorkbenchEmbedWebWidget
          v-else-if="widget.type === 'embed_web'"
          :widget="widget"
          :editing="editing"
          :custom-height-px="effectiveWidgetHeight(widget)"
          @configure="$emit('configure', $event)"
        />

        <WorkbenchQuickAskWidget
          v-else-if="widget.type === 'quick_ask'"
          :widget="widget"
          :agents="payload.favorite_agents"
          @open-agent="$emit('open-agent', $event)"
          @view-all="$emit('open-chat')"
          @ask="(prompt, agentId) => $emit('quick-ask', prompt, agentId)"
          @configure="$emit('configure', $event)"
        />

        <WorkbenchAttentionBundle
          v-else-if="widget.type === 'attention'"
          :payload="payload"
          :quiet-mode="quietMode"
          @open-item="$emit('open-item', $event)"
          @view-all="$emit('open-tasks')"
        />

        <WorkbenchFeed
          v-else-if="widget.type === 'feed'"
          :items="feedItems"
          @open-item="$emit('open-item', $event)"
          @view-all="$emit('feed-view-all', $event)"
        />

        <WorkbenchResourceGrid
          v-else-if="widget.type === 'resources'"
          :items="filteredResources(widget)"
          :title="widget.title || '我的资源'"
          @select="$emit('open-resource', $event)"
        />

        <WorkbenchQuickLinksWidget
          v-else-if="widget.type === 'quick_links'"
          :widget="widget"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
          @configure="$emit('configure', $event)"
        />

        <WorkbenchNotesWidget
          v-else-if="widget.type === 'notes'"
          :widget="widget"
          @update-widget="(next, autoPersist) => $emit('update-widget', next, autoPersist)"
        />

        <!-- 二期 12 款扩展组件 -->
        <WorkbenchMultiKpiWidget
          v-else-if="widget.type === 'multi_kpi'"
          :widget="widget"
          :report-metrics="reportMetrics"
          :loading="reportMetricsLoading"
          @configure="$emit('configure', $event)"
          @refresh-reports="(ids) => $emit('refresh-reports', ids)"
          @open-report="(rid, runId) => $emit('open-report', rid, runId)"
          @ask="(prompt) => $emit('quick-ask', prompt)"
        />

        <WorkbenchKbSearchWidget
          v-else-if="widget.type === 'kb_search'"
          :widget="widget"
          @configure="$emit('configure', $event)"
          @ask="(prompt) => $emit('quick-ask', prompt)"
        />

        <WorkbenchWorkspaceRecentWidget
          v-else-if="widget.type === 'workspace_recent'"
          :widget="widget"
          @pin-share="$emit('pin-share', $event)"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
        />

        <WorkbenchTaskRunnerWidget
          v-else-if="widget.type === 'task_runner'"
          :widget="widget"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
        />

        <WorkbenchTokenQuotaWidget
          v-else-if="widget.type === 'token_quota'"
          :widget="widget"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
        />

        <WorkbenchMetricAlertWidget
          v-else-if="widget.type === 'metric_alert'"
          :widget="widget"
          @ask="(prompt) => $emit('quick-ask', prompt)"
        />

        <WorkbenchScenarioLauncherWidget
          v-else-if="widget.type === 'scenario_launcher'"
          :widget="widget"
          @configure="$emit('configure', $event)"
          @ask="(prompt) => $emit('quick-ask', prompt)"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
        />

        <WorkbenchInboxWidget
          v-else-if="widget.type === 'inbox_feed'"
          :widget="widget"
        />

        <WorkbenchConnectorHealthWidget
          v-else-if="widget.type === 'connector_health'"
          :widget="widget"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
        />

        <WorkbenchMemoryPinWidget
          v-else-if="widget.type === 'memory_pin'"
          :widget="widget"
        />

        <WorkbenchMarkdownNoteWidget
          v-else-if="widget.type === 'markdown_note'"
          :widget="widget"
          @update-widget="(next, autoPersist) => $emit('update-widget', next, autoPersist)"
        />

        <WorkbenchFocusCountdownWidget
          v-else-if="widget.type === 'focus_countdown'"
          :widget="widget"
          @update-widget="(next, autoPersist) => $emit('update-widget', next, autoPersist)"
        />
      </div>

      <!-- 编辑态底部拖拽调高把手 -->
      <div
        v-if="editing"
        data-resize-handle="true"
        data-testid="workbench-height-resize-handle"
        role="separator"
        aria-orientation="horizontal"
        aria-label="上下拖拽调整卡片高度，双击恢复自动高度"
        title="按住上下拖拽调整卡片高度；双击恢复自动高度"
        class="group/resize relative flex h-3.5 cursor-ns-resize select-none items-center justify-center border-t border-dashed border-gray-200/80 bg-gray-50/90 transition-colors hover:bg-primary/10 dark:border-gray-700/80 dark:bg-gray-800/80 dark:hover:bg-primary/20"
        :class="resizingId === widget.id ? 'bg-primary/15 dark:bg-primary/25' : ''"
        @pointerdown.stop.prevent="startHeightResize($event, widget)"
        @dblclick.stop.prevent="$emit('resize-height', widget.id, null)"
      >
        <span
          class="h-1 w-10 rounded-full bg-gray-300 transition-colors group-hover/resize:w-14 group-hover/resize:bg-primary dark:bg-gray-600"
          :class="resizingId === widget.id ? 'w-16 bg-primary' : ''"
        />
        <span
          v-if="resizingId === widget.id && resizingHeight !== null"
          class="pointer-events-none absolute -top-7 rounded-md bg-gray-900 px-2 py-0.5 text-[10.5px] font-semibold tabular-nums text-white shadow-md dark:bg-primary"
        >
          {{ resizingHeight }} px
        </span>
      </div>
    </div>

    <!-- 编辑态末尾「+ 添加组件」快捷槽位 -->
    <button
      v-if="editing && widgets.length < WORKBENCH_MAX_WIDGETS_PER_VIEW"
      type="button"
      :style="isDesktop ? { gridRow: 'span 5 / span 5' } : undefined"
      class="flex min-h-[140px] flex-col items-center justify-center gap-1.5 rounded-xl border-2 border-dashed border-gray-300 bg-white/70 p-5 text-gray-500 transition-colors hover:border-primary hover:bg-primary/5 hover:text-primary md:col-span-6 xl:col-span-4 dark:border-gray-700 dark:bg-gray-900/40 dark:text-gray-400"
      @click="$emit('open-catalog')"
    >
      <span class="flex h-9 w-9 items-center justify-center rounded-xl bg-gray-100 text-lg font-medium dark:bg-gray-800">+</span>
      <span class="text-xs font-semibold">添加工作台组件</span>
      <span class="text-[11px] opacity-75">数据指标卡 · 分享网页 · 快捷入口 · 便签</span>
    </button>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref, watch } from "vue"
import WorkbenchAttentionBundle from "@/components/workbench/WorkbenchAttentionBundle.vue"
import WorkbenchConnectorHealthWidget from "@/components/workbench/WorkbenchConnectorHealthWidget.vue"
import WorkbenchEmbedWebWidget from "@/components/workbench/WorkbenchEmbedWebWidget.vue"
import WorkbenchFeed from "@/components/workbench/WorkbenchFeed.vue"
import WorkbenchFocusCountdownWidget from "@/components/workbench/WorkbenchFocusCountdownWidget.vue"
import WorkbenchInboxWidget from "@/components/workbench/WorkbenchInboxWidget.vue"
import WorkbenchKbSearchWidget from "@/components/workbench/WorkbenchKbSearchWidget.vue"
import WorkbenchKpiWidget from "@/components/workbench/WorkbenchKpiWidget.vue"
import WorkbenchMarkdownNoteWidget from "@/components/workbench/WorkbenchMarkdownNoteWidget.vue"
import WorkbenchMemoryPinWidget from "@/components/workbench/WorkbenchMemoryPinWidget.vue"
import WorkbenchMetricAlertWidget from "@/components/workbench/WorkbenchMetricAlertWidget.vue"
import WorkbenchMultiKpiWidget from "@/components/workbench/WorkbenchMultiKpiWidget.vue"
import WorkbenchNotesWidget from "@/components/workbench/WorkbenchNotesWidget.vue"
import WorkbenchQuickAskWidget from "@/components/workbench/WorkbenchQuickAskWidget.vue"
import WorkbenchQuickLinksWidget from "@/components/workbench/WorkbenchQuickLinksWidget.vue"
import WorkbenchReportChartWidget from "@/components/workbench/WorkbenchReportChartWidget.vue"
import WorkbenchResourceGrid from "@/components/workbench/WorkbenchResourceGrid.vue"
import WorkbenchScenarioLauncherWidget from "@/components/workbench/WorkbenchScenarioLauncherWidget.vue"
import WorkbenchTaskRunnerWidget from "@/components/workbench/WorkbenchTaskRunnerWidget.vue"
import WorkbenchTokenQuotaWidget from "@/components/workbench/WorkbenchTokenQuotaWidget.vue"
import WorkbenchWorkspaceRecentWidget from "@/components/workbench/WorkbenchWorkspaceRecentWidget.vue"
import type { FileShareItem } from "@/api/fileShare"
import {
  WORKBENCH_MAX_WIDGETS_PER_VIEW,
  WORKBENCH_SPAN_OPTIONS,
} from "@/constants/workbenchCatalog"
import type {
  WorkbenchAgent,
  WorkbenchHomePayload,
  WorkbenchItem,
  WorkbenchPersonalResource,
  WorkbenchReportMetricSnapshot,
  WorkbenchWidget,
  WorkbenchWidgetSpan,
} from "@/types/workbench"

const props = defineProps<{
  widgets: WorkbenchWidget[]
  editing: boolean
  payload: WorkbenchHomePayload
  feedItems: WorkbenchItem[]
  personalResources: WorkbenchPersonalResource[]
  quietMode?: boolean
  reportMetrics: Record<string, WorkbenchReportMetricSnapshot>
  reportMetricsLoading?: boolean
}>()

const emit = defineEmits<{
  (e: "reorder", fromId: string, toId: string): void
  (e: "move", widgetId: string, delta: -1 | 1): void
  (e: "resize", widgetId: string, span: WorkbenchWidgetSpan): void
  (e: "resize-height", widgetId: string, heightPx: number | null): void
  (e: "remove", widgetId: string): void
  (e: "configure", widget: WorkbenchWidget): void
  (e: "update-widget", next: WorkbenchWidget, autoPersist: boolean): void
  (e: "open-catalog"): void
  (e: "open-item", item: WorkbenchItem): void
  (e: "open-tasks"): void
  (e: "feed-view-all", filter: string): void
  (e: "open-resource", item: WorkbenchPersonalResource): void
  (e: "open-agent", agent: WorkbenchAgent): void
  (e: "open-chat"): void
  (e: "open-report", reportId: string, runId?: number): void
  (e: "refresh-report", reportId: string): void
  (e: "refresh-reports", reportIds: string[]): void
  (e: "pin-share", share: FileShareItem): void
  (e: "quick-ask", prompt: string, agentId?: string): void
  (e: "navigate", url: string, newTab: boolean): void
}>()

const GRID_ROW_UNIT = 20
const GRID_ROW_GAP = 16
const GRID_ROW_STEP = GRID_ROW_UNIT + GRID_ROW_GAP // 36px per row track
const MIN_HEIGHT_PX = 160
const MAX_HEIGHT_PX = 960

const draggingId = ref<string | null>(null)
const dragOverId = ref<string | null>(null)
const isDesktop = ref(typeof window !== "undefined" ? window.innerWidth >= 768 : true)

// 每张卡片通过 ResizeObserver 测量得到的真实自然总高（含编辑态头尾条）
const measuredHeights = reactive<Record<string, number>>({})
const cardEls = new Map<string, HTMLElement>()
const bodyEls = new Map<string, HTMLElement>()
const elToWidgetId = new WeakMap<Element, string>()
let resizeObserver: ResizeObserver | null = null
let mediaQuery: MediaQueryList | null = null

// 底部拖拽调高状态
const resizingId = ref<string | null>(null)
const resizingHeight = ref<number | null>(null)
const resizeMoved = ref(false)
let resizeStartY = 0
let resizeStartHeight = 0
let resizeChromeExtra = 48
let resizePointerId: number | null = null
let resizeHandleEl: Element | null = null

function ensureResizeObserver(): ResizeObserver | null {
  if (resizeObserver) return resizeObserver
  if (typeof ResizeObserver === "undefined") return null
  resizeObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const id = elToWidgetId.get(entry.target)
      if (!id) continue
      const h = Math.ceil((entry.target as HTMLElement).offsetHeight || entry.contentRect.height)
      if (h > 0 && measuredHeights[id] !== h) {
        measuredHeights[id] = h
      }
    }
  })
  return resizeObserver
}

function bindCardEl(id: string, el: unknown) {
  const obs = ensureResizeObserver()
  const prev = cardEls.get(id)
  if (el instanceof HTMLElement) {
    if (prev && prev !== el) {
      obs?.unobserve(prev)
    }
    if (prev !== el) {
      cardEls.set(id, el)
      elToWidgetId.set(el, id)
      obs?.observe(el)
      const h = Math.ceil(el.offsetHeight)
      if (h > 0) measuredHeights[id] = h
    }
  } else if (prev) {
    obs?.unobserve(prev)
    cardEls.delete(id)
    delete measuredHeights[id]
  }
}

function bindBodyEl(id: string, el: unknown) {
  if (el instanceof HTMLElement) {
    bodyEls.set(id, el)
  } else {
    bodyEls.delete(id)
  }
}

function effectiveWidgetHeight(widget: WorkbenchWidget): number | null {
  // 未超过拖拽阈值前不套用夹紧后的预览高度，避免单击/双击矮卡在 pointerdown 瞬间闪跳。
  if (resizeMoved.value && resizingId.value === widget.id && resizingHeight.value !== null) {
    return resizingHeight.value
  }
  if (typeof widget.height_px === "number" && Number.isFinite(widget.height_px)) {
    return Math.max(MIN_HEIGHT_PX, Math.min(MAX_HEIGHT_PX, Math.round(widget.height_px)))
  }
  return null
}

function cardBodyStyle(widget: WorkbenchWidget): Record<string, string> | undefined {
  const h = effectiveWidgetHeight(widget)
  if (h === null) return undefined
  return { height: `${h}px` }
}

function cardGridStyle(widget: WorkbenchWidget): Record<string, string> | undefined {
  if (!isDesktop.value) return undefined
  const manualH = effectiveWidgetHeight(widget)
  const measured = measuredHeights[widget.id]
  const resizingNow = resizeMoved.value && resizingId.value === widget.id
  const chromeExtra = props.editing
    ? resizingNow
      ? resizeChromeExtra
      : 48
    : 0
  const targetTotalH =
    resizingNow && manualH !== null
      ? manualH + chromeExtra
      : measured && measured > 0
        ? measured
        : manualH !== null
          ? manualH + chromeExtra
          : widget.type === "embed_web"
            ? 430
            : 200
  const rowSpan = Math.max(4, Math.ceil((targetTotalH + GRID_ROW_GAP) / GRID_ROW_STEP))
  return { gridRow: `span ${rowSpan} / span ${rowSpan}` }
}

function snapHeightToGrid(rawPx: number): number {
  const clamped = Math.max(MIN_HEIGHT_PX, Math.min(MAX_HEIGHT_PX, Math.round(rawPx)))
  // 吸附到 12px 步进，既保持细粒度手感又让相邻卡片更容易齐平
  return Math.max(MIN_HEIGHT_PX, Math.min(MAX_HEIGHT_PX, Math.round(clamped / 12) * 12))
}

function onResizePointerMove(event: PointerEvent) {
  if (!resizingId.value) return
  if (resizePointerId !== null && event.pointerId !== resizePointerId) return
  const deltaY = event.clientY - resizeStartY
  if (!resizeMoved.value && Math.abs(deltaY) < 4) return
  if (!resizeMoved.value) {
    resizeMoved.value = true
    document.body.style.cursor = "ns-resize"
    document.body.style.userSelect = "none"
  }
  const next = Math.max(MIN_HEIGHT_PX, Math.min(MAX_HEIGHT_PX, Math.round(resizeStartHeight + deltaY)))
  resizingHeight.value = next
}

function stopHeightResize(commit: boolean) {
  const targetId = resizingId.value
  const finalRaw = resizingHeight.value
  const didMove = resizeMoved.value
  window.removeEventListener("pointermove", onResizePointerMove)
  window.removeEventListener("pointerup", onResizePointerUp)
  window.removeEventListener("pointercancel", onResizePointerCancel)
  window.removeEventListener("blur", onResizeWindowBlur)
  if (resizePointerId !== null && resizeHandleEl) {
    try {
      if (resizeHandleEl.hasPointerCapture(resizePointerId)) {
        resizeHandleEl.releasePointerCapture(resizePointerId)
      }
    } catch {
      // 元素已卸载或浏览器不支持 pointer capture 时无需处理
    }
  }
  resizePointerId = null
  resizeHandleEl = null
  document.body.style.cursor = ""
  document.body.style.userSelect = ""
  resizingId.value = null
  resizingHeight.value = null
  resizeMoved.value = false
  // 仅真正拖动 >= 4px 才提交，防止单击或双击底边把手恢复自动高度时误锁像素值
  if (commit && didMove && targetId && finalRaw !== null) {
    emit("resize-height", targetId, snapHeightToGrid(finalRaw))
  }
}

function onResizePointerUp(event: PointerEvent) {
  if (resizePointerId !== null && event.pointerId !== resizePointerId) return
  stopHeightResize(true)
}

function onResizePointerCancel(event: PointerEvent) {
  if (resizePointerId !== null && event.pointerId !== resizePointerId) return
  stopHeightResize(false)
}

function onResizeWindowBlur() {
  stopHeightResize(false)
}

function startHeightResize(event: PointerEvent, widget: WorkbenchWidget) {
  if (!props.editing) return
  if (event.button !== 0) return
  if (resizingId.value) return
  const cardEl = cardEls.get(widget.id)
  const bodyEl = bodyEls.get(widget.id)
  const bodyHeight = bodyEl ? Math.ceil(bodyEl.getBoundingClientRect().height) : 260
  const cardHeight = cardEl ? Math.ceil(cardEl.getBoundingClientRect().height) : bodyHeight + 48
  resizeChromeExtra = Math.max(32, cardHeight - bodyHeight)
  const initialHeight = effectiveWidgetHeight(widget) ?? bodyHeight
  resizingId.value = widget.id
  resizingHeight.value = Math.max(MIN_HEIGHT_PX, Math.min(MAX_HEIGHT_PX, initialHeight))
  resizeStartY = event.clientY
  resizeStartHeight = resizingHeight.value
  resizeMoved.value = false
  resizePointerId = event.pointerId
  resizeHandleEl = event.currentTarget instanceof Element ? event.currentTarget : null
  if (resizeHandleEl) {
    try {
      resizeHandleEl.setPointerCapture(event.pointerId)
    } catch {
      // 不支持 capture 时继续用 window 级监听兜底
    }
  }
  window.addEventListener("pointermove", onResizePointerMove)
  window.addEventListener("pointerup", onResizePointerUp)
  window.addEventListener("pointercancel", onResizePointerCancel)
  window.addEventListener("blur", onResizeWindowBlur)
}

watch(
  () => props.editing,
  (editing) => {
    if (!editing && resizingId.value) {
      stopHeightResize(false)
    }
  },
)

function handleMediaChange(event: MediaQueryListEvent) {
  isDesktop.value = event.matches
}

onMounted(() => {
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    mediaQuery = window.matchMedia("(min-width: 768px)")
    isDesktop.value = mediaQuery.matches
    mediaQuery.addEventListener("change", handleMediaChange)
  }
})

onBeforeUnmount(() => {
  stopHeightResize(false)
  resizeObserver?.disconnect()
  resizeObserver = null
  cardEls.clear()
  bodyEls.clear()
  if (mediaQuery) {
    mediaQuery.removeEventListener("change", handleMediaChange)
    mediaQuery = null
  }
})

function spanClass(span: WorkbenchWidgetSpan): string {
  switch (span) {
    case 3:
      return "md:col-span-6 xl:col-span-3"
    case 4:
      return "md:col-span-6 xl:col-span-4"
    case 6:
      return "md:col-span-6 xl:col-span-6"
    case 8:
      return "md:col-span-12 xl:col-span-8"
    case 12:
      return "md:col-span-12 xl:col-span-12"
    default:
      return "md:col-span-6 xl:col-span-4"
  }
}

function filteredResources(widget: WorkbenchWidget): WorkbenchPersonalResource[] {
  const keys = widget.config?.visible_keys
  if (!keys || !keys.length) return props.personalResources
  return props.personalResources.filter((item) => keys.includes(item.key))
}

function onDragStart(event: DragEvent, id: string) {
  if (!props.editing || resizingId.value) {
    event.preventDefault()
    return
  }
  // 在卡片内输入框/按钮/调高把手上点击或拖选文本时，不触发卡片拖拽，避免吞掉输入与调高操作
  const target = event.target instanceof Element ? event.target : null
  if (target?.closest("input, textarea, select, button, a, [contenteditable], [data-resize-handle]")) {
    event.preventDefault()
    return
  }
  draggingId.value = id
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "move"
    event.dataTransfer.setData("text/plain", id)
  }
}

function onDragOver(event: DragEvent, targetId: string) {
  if (!props.editing || !draggingId.value || draggingId.value === targetId) return
  event.preventDefault()
  dragOverId.value = targetId
}

function onDragLeave(event: DragEvent, targetId: string) {
  // dragleave 在进入子元素时也会冒泡；只有离开整个卡片才清除高亮，避免闪烁。
  const nextTarget = event.relatedTarget
  if (
    nextTarget instanceof Node &&
    event.currentTarget instanceof Node &&
    event.currentTarget.contains(nextTarget)
  ) {
    return
  }
  if (dragOverId.value === targetId) dragOverId.value = null
}

function onDrop(event: DragEvent, targetId: string) {
  if (!props.editing) return
  event.preventDefault()
  const fromId = draggingId.value
  dragOverId.value = null
  draggingId.value = null
  if (fromId && fromId !== targetId) {
    emit("reorder", fromId, targetId)
  }
}

function onDragEnd() {
  draggingId.value = null
  dragOverId.value = null
}
</script>
