<template>
  <div
    class="grid grid-cols-1 gap-4 md:grid-cols-12"
    :class="editing ? 'rounded-2xl border border-dashed border-primary/30 bg-primary/[0.02] p-3' : ''"
  >
    <div
      v-for="(widget, index) in widgets"
      :key="widget.id"
      class="flex min-w-0 flex-col transition-all"
      :class="[
        spanClass(widget.span),
        editing ? 'overflow-hidden rounded-xl ring-1 ring-gray-200 dark:ring-gray-700' : '',
        editing && dragOverId === widget.id ? 'ring-2 ring-primary ring-offset-2 dark:ring-offset-gray-950' : '',
        editing && draggingId === widget.id ? 'opacity-45' : '',
      ]"
      :draggable="editing"
      @dragstart="onDragStart($event, widget.id)"
      @dragover="onDragOver($event, widget.id)"
      @dragleave="onDragLeave(widget.id)"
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
        class="min-w-0 flex-1"
        :class="editing ? '[&>section]:rounded-t-none [&>section]:border-0 [&>section]:shadow-none' : ''"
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
      </div>
    </div>

    <!-- 编辑态末尾「+ 添加组件」快捷槽位 -->
    <button
      v-if="editing && widgets.length < WORKBENCH_MAX_WIDGETS_PER_VIEW"
      type="button"
      class="flex min-h-[140px] flex-col items-center justify-center gap-1.5 rounded-xl border-2 border-dashed border-gray-300 bg-white/70 p-5 text-gray-500 transition-colors hover:border-primary hover:bg-primary/5 hover:text-primary md:col-span-4 dark:border-gray-700 dark:bg-gray-900/40 dark:text-gray-400"
      @click="$emit('open-catalog')"
    >
      <span class="flex h-9 w-9 items-center justify-center rounded-xl bg-gray-100 text-lg font-medium dark:bg-gray-800">+</span>
      <span class="text-xs font-semibold">添加工作台组件</span>
      <span class="text-[11px] opacity-75">数据指标卡 · 分享网页 · 快捷入口 · 便签</span>
    </button>
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue"
import WorkbenchAttentionBundle from "@/components/workbench/WorkbenchAttentionBundle.vue"
import WorkbenchEmbedWebWidget from "@/components/workbench/WorkbenchEmbedWebWidget.vue"
import WorkbenchFeed from "@/components/workbench/WorkbenchFeed.vue"
import WorkbenchKpiWidget from "@/components/workbench/WorkbenchKpiWidget.vue"
import WorkbenchNotesWidget from "@/components/workbench/WorkbenchNotesWidget.vue"
import WorkbenchQuickAskWidget from "@/components/workbench/WorkbenchQuickAskWidget.vue"
import WorkbenchQuickLinksWidget from "@/components/workbench/WorkbenchQuickLinksWidget.vue"
import WorkbenchReportChartWidget from "@/components/workbench/WorkbenchReportChartWidget.vue"
import WorkbenchResourceGrid from "@/components/workbench/WorkbenchResourceGrid.vue"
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
  (e: "quick-ask", prompt: string, agentId?: string): void
  (e: "navigate", url: string, newTab: boolean): void
}>()

const draggingId = ref<string | null>(null)
const dragOverId = ref<string | null>(null)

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
  if (!props.editing) return
  // 在卡片内输入框/按钮上点击或拖选文本时，不触发卡片拖拽，避免吞掉输入与选字
  const target = event.target instanceof Element ? event.target : null
  if (target?.closest("input, textarea, select, button, a, [contenteditable]")) {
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

function onDragLeave(targetId: string) {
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
