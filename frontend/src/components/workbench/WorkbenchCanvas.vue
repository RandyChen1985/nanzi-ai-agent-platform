<template>
  <div
    ref="gridEl"
    class="relative grid grid-cols-1 gap-4 md:grid-cols-12 md:grid-flow-dense md:auto-rows-[20px]"
    :class="editing ? 'rounded-2xl border border-dashed border-primary/30 bg-primary/[0.02] p-3' : ''"
  >
    <div
      v-for="(widget, index) in widgets"
      :key="widget.id"
      :ref="(el) => bindCardEl(widget.id, el)"
      :style="[cardGridStyle(widget), cardHeightStyle(widget)]"
      class="relative flex min-w-0 flex-col md:self-start"
      :class="[
        spanClass(widget.span),
        resizingId === widget.id ? 'z-20 transition-none' : 'transition-shadow',
        editing ? 'overflow-hidden rounded-xl ring-1 ring-gray-200 dark:ring-gray-700' : '',
        editing && dragOverId === widget.id ? 'ring-2 ring-primary ring-offset-2 dark:ring-offset-gray-950' : '',
        editing && draggingId === widget.id ? 'opacity-45' : '',
        editing && resizingId === widget.id ? 'ring-2 ring-primary' : '',
        editing && heightGuides && heightGuides.alignedIds.includes(widget.id) ? 'ring-2 ring-rose-400' : '',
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

        <label
          class="ml-auto inline-flex shrink-0 items-center gap-1 rounded-md bg-gray-200/70 px-1.5 py-0.5 text-[10.5px] font-semibold text-gray-500 dark:bg-gray-900 dark:text-gray-400"
          :title="
            WORKBENCH_SPAN_OPTIONS.find((opt) => opt.span === widget.span)?.fullLabel || '选择卡片宽度'
          "
        >
          <span>宽度</span>
          <span class="relative inline-flex items-center">
            <select
              class="cursor-pointer appearance-none rounded bg-white px-1.5 pr-4 text-[10.5px] font-semibold leading-4 text-primary shadow-2xs outline-none focus-visible:ring-2 focus-visible:ring-primary/60 dark:bg-gray-800"
              :value="widget.span"
              :aria-label="`调整「${widget.title || '卡片'}」的宽度`"
              @change="onSpanSelectChange($event, widget.id)"
            >
              <option v-for="opt in WORKBENCH_SPAN_OPTIONS" :key="opt.span" :value="opt.span">
                {{ opt.shortLabel }}
              </option>
            </select>
            <svg
              class="pointer-events-none absolute right-1 h-2.5 w-2.5 text-gray-400"
              viewBox="0 0 20 20"
              fill="currentColor"
              aria-hidden="true"
            >
              <path
                fill-rule="evenodd"
                d="M5.23 7.21a.75.75 0 011.06.02L10 11.168l3.71-3.938a.75.75 0 111.08 1.04l-4.25 4.5a.75.75 0 01-1.08 0l-4.25-4.5a.75.75 0 01.02-1.06z"
                clip-rule="evenodd"
              />
            </svg>
          </span>
        </label>

        <label
          class="inline-flex shrink-0 items-center gap-1 rounded-md bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-primary"
          title="输入高度后回车 / 失焦生效，按 36px 行轨吸附；留空恢复自动高度"
        >
          <span>高</span>
          <input
            type="number"
            :value="effectiveWidgetHeight(widget) ?? ''"
            :min="workbenchTrackHeight(WORKBENCH_TRACK_MIN_ROWS)"
            :max="workbenchTrackHeight(WORKBENCH_TRACK_MAX_ROWS)"
            step="36"
            placeholder="自动"
            :aria-label="`调整「${widget.title || '卡片'}」的卡片高度（px），留空恢复自动高度`"
            class="w-9 appearance-none rounded bg-transparent px-0 text-center font-semibold text-primary outline-none focus-visible:ring-2 focus-visible:ring-primary/50 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
            @change="onHeightInputChange($event, widget)"
            @keydown.enter.prevent="($event.target as HTMLInputElement).blur()"
          />
          <span>px</span>
        </label>
        <button
          v-if="effectiveWidgetHeight(widget) !== null"
          type="button"
          class="rounded p-0.5 text-primary hover:bg-primary/15"
          title="恢复自动适应高度"
          aria-label="恢复自动适应高度"
          @click="$emit('resize-height', widget.id, null)"
        >
          ×
        </button>

        <span
          v-if="widget.hide_header"
          class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-primary/20 bg-primary/5 px-1.5 py-0.5 text-[10px] font-semibold text-primary-dark dark:border-primary/30 dark:bg-primary/10 dark:text-primary-bright"
          title="卡片头部已隐藏，可在配置组件中恢复显示"
          data-testid="workbench-card-header-hidden-chip"
        >
          <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" />
            <circle cx="12" cy="12" r="3" />
            <path d="m3 3 18 18" />
          </svg>
          头部已隐藏
        </span>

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
          class="rounded p-1 hover:bg-gray-200/70 hover:text-primary dark:hover:bg-gray-700"
          title="复制卡片（配置一起复制）"
          :aria-label="`复制卡片「${widget.title || '未命名组件'}」`"
          @click="$emit('duplicate', widget.id)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <rect x="8" y="8" width="12" height="12" rx="2" />
            <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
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

      <!-- 组件主体分发（favorites 卡片按设计保留编辑态「加入快捷入口」可点击以支持撤销） -->
      <div
        class="min-w-0"
        :inert="editing && widget.type !== 'favorites'"
        :class="[
          effectiveWidgetHeight(widget) !== null ? 'min-h-0 flex-1' : 'flex-1',
          editing
            ? 'pointer-events-none [&>section]:rounded-none [&>section]:border-0 [&>section]:shadow-none'
            : '',
          effectiveWidgetHeight(widget) !== null
            ? fixedHeightBodyClass(widget.type)
            : '',
        ]"
        :style="autoHeightBodyStyle(widget)"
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
          :title="widget.title || '待处理与运行态'"
          :hide-header="widget.hide_header"
          @open-item="$emit('open-item', $event)"
          @view-all="$emit('open-tasks')"
        />

        <WorkbenchFeed
          v-else-if="widget.type === 'feed'"
          :items="feedItems"
          :title="widget.title || '最近活动'"
          :hide-header="widget.hide_header"
          @open-item="$emit('open-item', $event)"
          @view-all="$emit('feed-view-all', $event)"
        />

        <WorkbenchResourceGrid
          v-else-if="widget.type === 'resources'"
          :items="filteredResources(widget)"
          :title="widget.title || '我的资源'"
          :hide-header="widget.hide_header"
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
          :editing="editing"
          :layout-load-failed="layoutLoadFailed"
          @update-widget="(next, autoPersist) => $emit('update-widget', next, autoPersist)"
        />

        <WorkbenchFocusCountdownWidget
          v-else-if="widget.type === 'focus_countdown'"
          :widget="widget"
        />

        <WorkbenchAccessRequestsWidget
          v-else-if="widget.type === 'access_requests'"
          :widget="widget"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
        />

        <WorkbenchTeamRecentWidget
          v-else-if="widget.type === 'team_recent'"
          :widget="widget"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
        />

        <WorkbenchFavoritesWidget
          v-else-if="widget.type === 'favorites'"
          :widget="widget"
          :editing="editing"
          @navigate="(url, newTab) => $emit('navigate', url, newTab)"
          @import-favorites="(links) => $emit('import-favorites', links)"
        />
      </div>

      <!-- 编辑态底部拖拽调高把手 -->
      <div
        v-if="editing"
        data-resize-handle="true"
        data-testid="workbench-height-resize-handle"
        role="separator"
        tabindex="0"
        aria-orientation="horizontal"
        aria-label="上下拖拽调整卡片高度，聚焦后按上下方向键逐格调整，双击恢复自动高度"
        :aria-valuemin="WORKBENCH_TRACK_AUTO_MIN_ROWS"
        :aria-valuemax="WORKBENCH_TRACK_MAX_ROWS"
        :aria-valuenow="widgetTrackRowsForDisplay(widget)"
        :aria-valuetext="widgetHeightAriaText(widget)"
        title="按住上下拖拽调整卡片高度；聚焦后按 ↑ ↓ 逐格调整；双击恢复自动高度"
        class="group/resize relative flex h-3.5 cursor-ns-resize select-none items-center justify-center border-t border-dashed border-gray-200/80 bg-gray-50/90 transition-colors hover:bg-primary/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60 focus-visible:ring-offset-1 dark:border-gray-700/80 dark:bg-gray-800/80 dark:hover:bg-primary/20"
        :class="resizingId === widget.id ? 'bg-primary/15 dark:bg-primary/25' : ''"
        @pointerdown.stop.prevent="startHeightResize($event, widget)"
        @dblclick.stop.prevent="$emit('resize-height', widget.id, null)"
        @keydown="onHeightResizeKeydown($event, widget)"
        @blur="onHeightHandleBlur"
      >
        <span
          class="h-1 w-10 rounded-full bg-gray-300 transition-colors group-hover/resize:w-14 group-hover/resize:bg-primary dark:bg-gray-600"
          :class="resizingId === widget.id ? 'w-16 bg-primary' : ''"
        />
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

    <!-- 编辑态拖高对齐参考线：全宽行轨 + 底边对齐名牌 + 16px 间距标尺 + 实时高度 -->
    <div
      v-if="heightGuides"
      class="pointer-events-none absolute inset-0 z-30"
      data-testid="workbench-height-guides"
      aria-hidden="true"
    >
      <div
        v-for="(boundary, boundaryIndex) in heightGuides.trackBoundaries"
        :key="`height-track-${boundaryIndex}`"
        data-testid="workbench-height-guide-track"
        class="absolute inset-x-0 border-t border-dashed border-primary/20"
        :style="{ top: `${boundary}px` }"
      />
      <div
        data-testid="workbench-height-guide-align"
        class="absolute inset-x-0"
        :class="
          heightGuides.alignedIds.length
            ? 'border-t-2 border-dashed border-rose-500'
            : 'border-t border-dashed border-primary/70'
        "
        :style="{ top: `${heightGuides.bottom}px` }"
      >
        <span
          class="absolute bottom-1 right-1 inline-flex items-center rounded-full border px-2 py-0.5 text-[10.5px] font-semibold leading-4 shadow-sm"
          :class="
            heightGuides.alignedIds.length
              ? 'border-rose-200 bg-rose-50 text-rose-700'
              : 'border-blue-200 bg-blue-50 text-blue-700'
          "
        >
          {{ heightGuides.alignedLabel || heightGuides.onTrackLabel }}
        </span>
      </div>
      <div
        v-if="heightGuides.gapPx !== null"
        data-testid="workbench-height-gap-ruler"
        class="absolute w-0 border-l border-emerald-500"
        :style="{
          top: `${heightGuides.gapTop}px`,
          left: `${heightGuides.gapLeft}px`,
          height: `${heightGuides.gapPx}px`,
        }"
      >
        <span
          class="absolute left-2 top-1/2 -translate-y-1/2 whitespace-nowrap rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-bold leading-4 text-emerald-700 shadow-sm"
        >
          间距 {{ heightGuides.gapPx }}px
        </span>
      </div>
      <div
        data-testid="workbench-height-resize-bubble"
        class="absolute -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-md bg-slate-900 px-2 py-0.5 text-[10.5px] font-semibold leading-4 text-white shadow-lg"
        :style="{ top: `${heightGuides.bubbleTop}px`, left: `${heightGuides.bubbleLeft}px` }"
      >
        {{ heightGuides.bubbleText }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue"
import WorkbenchAttentionBundle from "@/components/workbench/WorkbenchAttentionBundle.vue"
import WorkbenchAccessRequestsWidget from "@/components/workbench/WorkbenchAccessRequestsWidget.vue"
import WorkbenchConnectorHealthWidget from "@/components/workbench/WorkbenchConnectorHealthWidget.vue"
import WorkbenchEmbedWebWidget from "@/components/workbench/WorkbenchEmbedWebWidget.vue"
import WorkbenchFeed from "@/components/workbench/WorkbenchFeed.vue"
import WorkbenchFavoritesWidget from "@/components/workbench/WorkbenchFavoritesWidget.vue"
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
import WorkbenchTeamRecentWidget from "@/components/workbench/WorkbenchTeamRecentWidget.vue"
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
  WorkbenchQuickLinkItem,
  WorkbenchReportMetricSnapshot,
  WorkbenchWidget,
  WorkbenchWidgetSpan,
  WorkbenchWidgetType,
} from "@/types/workbench"
import {
  computeWorkbenchHeightGuide,
  snapWorkbenchHeightToTrack,
  workbenchAutoTrackPadding,
  workbenchAutoTrackRows,
  workbenchTrackBoundaries,
  workbenchTrackHeight,
  workbenchTrackRows,
  WORKBENCH_TRACK_AUTO_MIN_ROWS,
  WORKBENCH_TRACK_MAX_ROWS,
  WORKBENCH_TRACK_MIN_ROWS,
  WORKBENCH_TRACK_STEP_PX,
} from "@/utils/workbenchHeightTrack"
import type { WorkbenchHeightGuideRect } from "@/utils/workbenchHeightTrack"
import { workbenchDragScrollSpeed } from "@/utils/workbenchDragScroll"

const props = defineProps<{
  widgets: WorkbenchWidget[]
  editing: boolean
  payload: WorkbenchHomePayload
  feedItems: WorkbenchItem[]
  personalResources: WorkbenchPersonalResource[]
  quietMode?: boolean
  reportMetrics: Record<string, WorkbenchReportMetricSnapshot>
  reportMetricsLoading?: boolean
  layoutLoadFailed?: boolean
}>()

const emit = defineEmits<{
  (e: "reorder", fromId: string, toId: string): void
  (e: "move", widgetId: string, delta: -1 | 1): void
  (e: "resize", widgetId: string, span: WorkbenchWidgetSpan): void
  (e: "resize-height", widgetId: string, heightPx: number | null): void
  (e: "remove", widgetId: string): void
  (e: "duplicate", widgetId: string): void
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
  (e: "import-favorites", links: WorkbenchQuickLinkItem[]): void
}>()

const GRID_ROW_STEP = WORKBENCH_TRACK_STEP_PX

// 三段式（header + body + footer）或多区块卡片：避免 *:last-child 误压 footer 或尾部子区块。
const MULTI_SECTION_WIDGET_TYPES = new Set<WorkbenchWidgetType>([
  "attention",
  "favorites",
  "team_recent",
  "access_requests",
  "quick_ask",
  "resources",
  "feed",
])

function fixedHeightBodyClass(type: WorkbenchWidgetType): string {
  if (type === "embed_web") return "overflow-hidden [&>section]:h-full"
  if (MULTI_SECTION_WIDGET_TYPES.has(type)) {
    return "overflow-y-auto [&>section]:h-full"
  }
  return "overflow-y-auto [&>section]:h-full [&>section>*:last-child]:min-h-0 [&>section>*:last-child]:overflow-y-auto"
}

const draggingId = ref<string | null>(null)
const dragOverId = ref<string | null>(null)
const isDesktop = ref(typeof window !== "undefined" ? window.innerWidth >= 768 : true)
const gridEl = ref<HTMLElement | null>(null)

// 每张卡片通过 ResizeObserver 测量得到的真实自然总高（含编辑态头尾条）
const measuredHeights = reactive<Record<string, number>>({})
const cardEls = new Map<string, HTMLElement>()
const elToWidgetId = new WeakMap<Element, string>()
let resizeObserver: ResizeObserver | null = null
let mediaQuery: MediaQueryList | null = null

// 底部拖拽调高状态
const resizingId = ref<string | null>(null)
const resizingHeight = ref<number | null>(null)
const resizeMoved = ref(false)
let resizeStartY = 0
let resizeStartRows = 0
let resizePointerClientY = 0
let resizeScrollOffset = 0
let resizeScrollTarget: HTMLElement | null = null
let resizeScrollFrame: number | null = null
let resizePointerId: number | null = null
let resizeHandleEl: Element | null = null

interface WorkbenchHeightGuideState {
  trackBoundaries: number[]
  bottom: number
  alignedIds: string[]
  alignedLabel: string
  onTrackLabel: string
  gapPx: number | null
  gapTop: number
  gapLeft: number
  bubbleTop: number
  bubbleLeft: number
  bubbleText: string
}

const heightGuides = ref<WorkbenchHeightGuideState | null>(null)
let heightGuideRequest = 0
let keyboardHeightTimer: number | null = null

function ensureResizeObserver(): ResizeObserver | null {
  if (resizeObserver) return resizeObserver
  if (typeof ResizeObserver === "undefined") return null
  resizeObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const id = elToWidgetId.get(entry.target)
      if (!id) continue
      const h = Math.ceil((entry.target as HTMLElement).offsetHeight || entry.contentRect.height)
      // 拖拽中的手动预览高度不是新的自然高度：保留原值，取消拖拽时才能瞬间回到自动高度。
      if (resizingId.value === id && resizeMoved.value) continue
      const natural = stripAutoTrackPadding(id, h)
      if (natural > 0 && measuredHeights[id] !== natural) {
        measuredHeights[id] = natural
      }
    }
    // 窗口宽度变化会改变卡片/网格的 rect，拖拽期间要跟着重算参考线；
    // 跨过 768px 断点时由下面的 isDesktop watcher 另行清掉/恢复。
    if (resizingId.value) scheduleHeightGuideUpdate()
  })
  return resizeObserver
}

/**
 * 自动高度卡片用正文底部的 padding 补到下一整条行轨（36n-16）。
 * ResizeObserver 量到的 offsetHeight 含这段 padding，这里减掉旧 padding 还原“内容自然高度”。
 */
function stripAutoTrackPadding(id: string, renderedHeight: number): number {
  const widget = props.widgets.find((item) => item.id === id)
  if (!widget || !isDesktop.value || effectiveWidgetHeight(widget) !== null) {
    return renderedHeight
  }
  const padding = workbenchAutoTrackPadding(measuredHeights[id] ?? 0)
  return Math.max(0, renderedHeight - padding)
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
      const natural = stripAutoTrackPadding(id, h)
      if (natural > 0) measuredHeights[id] = natural
    }
  } else if (prev) {
    obs?.unobserve(prev)
    cardEls.delete(id)
    delete measuredHeights[id]
  }
}

function effectiveWidgetHeight(widget: WorkbenchWidget): number | null {
  // 仅在指针拖拽过程中用 resizingHeight 实时预览；键盘逐格调高已立即 emit 真实高度，
  // 不覆写 props.widgets，以免 1.5s 预览期内撤销/恢复自动高度被旧预览值锁死。
  if (resizePointerId !== null && resizeMoved.value && resizingId.value === widget.id && resizingHeight.value !== null) {
    return resizingHeight.value
  }
  if (typeof widget.height_px === "number" && Number.isFinite(widget.height_px)) {
    // height_px 存的是卡片外框高度；旧数据（12px 步进时代）也顺手归到最近的 36px 行轨。
    return snapWorkbenchHeightToTrack(widget.height_px)
  }
  return null
}

function cardHeightStyle(widget: WorkbenchWidget): Record<string, string> | undefined {
  const h = effectiveWidgetHeight(widget)
  if (h === null) return undefined
  return { height: `${h}px` }
}

/** 自动高度卡片：正文底部补 0~35px，外框正好落到 36n-16 的行轨上，内容仍按自然高度撑开。 */
function autoHeightBodyStyle(widget: WorkbenchWidget): Record<string, string> | undefined {
  if (!isDesktop.value || effectiveWidgetHeight(widget) !== null) return undefined
  const padding = workbenchAutoTrackPadding(measuredHeights[widget.id] ?? 0)
  return padding > 0 ? { paddingBottom: `${padding}px` } : undefined
}

function cardGridStyle(widget: WorkbenchWidget): Record<string, string> | undefined {
  if (!isDesktop.value) return undefined
  const manualH = effectiveWidgetHeight(widget)
  const measured = measuredHeights[widget.id]
  const targetTotalH =
    manualH !== null
      ? manualH
      : measured && measured > 0
        ? measured
        : widget.type === "embed_web"
          ? 430
          : 200
  const rowSpan = workbenchAutoTrackRows(targetTotalH)
  return { gridRow: `span ${rowSpan} / span ${rowSpan}` }
}

function widgetTrackRowsForDisplay(widget: WorkbenchWidget): number {
  const manual = effectiveWidgetHeight(widget)
  if (manual !== null) return workbenchTrackRows(manual)
  return workbenchAutoTrackRows(measuredHeights[widget.id] ?? 0)
}

function widgetHeightAriaText(widget: WorkbenchWidget): string {
  const rows = widgetTrackRowsForDisplay(widget)
  return `${rows} 行 · ${workbenchTrackHeight(rows)}px`
}

/** 用当前真实 DOM 布局算拖拽反馈；位置全部换成相对网格左上角的坐标。 */
function updateHeightGuides() {
  const activeId = resizingId.value
  const container = gridEl.value
  if (!activeId || !container) {
    heightGuides.value = null
    return
  }
  // 行轨是 ≥768px 的 12 栏网格语言；手机端单列流不画这些线，避免拿错坐标误导。
  if (!isDesktop.value) {
    heightGuides.value = null
    return
  }

  const containerRect = container.getBoundingClientRect()
  const containerStyle = window.getComputedStyle(container)
  const paddingTop = Number.parseFloat(containerStyle.paddingTop) || 0
  const paddingBottom = Number.parseFloat(containerStyle.paddingBottom) || 0
  // absolute inset-0 的坐标原点是 padding box（border 内侧）；卡片 rect 是 border box，
  // 先扣掉 border 宽度，再把行轨从内容区顶部（paddingTop）开始画，否则编辑态会整体错位 1~13px。
  const originLeft = containerRect.left + container.clientLeft
  const originTop = containerRect.top + container.clientTop
  const rects: WorkbenchHeightGuideRect[] = []
  for (const widget of props.widgets) {
    const el = cardEls.get(widget.id)
    if (!el) continue
    const r = el.getBoundingClientRect()
    rects.push({
      id: widget.id,
      name: widget.title || widget.type,
      left: r.left - originLeft,
      right: r.right - originLeft,
      top: r.top - originTop,
      bottom: r.bottom - originTop,
    })
  }

  const active = rects.find((rect) => rect.id === activeId)
  if (!active) {
    heightGuides.value = null
    return
  }

  const guide = computeWorkbenchHeightGuide(active, rects)
  const activeHeight = active.bottom - active.top
  const rowCount = workbenchTrackRows(activeHeight)
  const isExactTrack = Math.abs(activeHeight - workbenchTrackHeight(rowCount)) <= 1.25
  heightGuides.value = {
    trackBoundaries: workbenchTrackBoundaries(
      container.clientHeight - paddingTop - paddingBottom,
    ).map((boundary) => boundary + paddingTop),
    bottom: active.bottom,
    alignedIds: guide.alignedIds,
    alignedLabel: guide.alignedLabel,
    onTrackLabel: isExactTrack ? `已对齐行轨 · ${rowCount} 行` : "拖动吸附到 36px 行轨",
    gapPx: guide.gapPx,
    gapTop: guide.gapTop,
    gapLeft: guide.gapLeft,
    bubbleTop: active.bottom - 6,
    bubbleLeft: (active.left + active.right) / 2,
    bubbleText: `高度 ${Math.round(activeHeight)}px · ${rowCount} 行`,
  }
}

function scheduleHeightGuideUpdate() {
  const requestId = ++heightGuideRequest
  void nextTick(() => {
    if (requestId !== heightGuideRequest || !resizingId.value) return
    updateHeightGuides()
  })
}

function clearHeightGuides() {
  heightGuideRequest += 1
  heightGuides.value = null
}

function clearKeyboardHeightTimer() {
  if (keyboardHeightTimer !== null) {
    window.clearTimeout(keyboardHeightTimer)
    keyboardHeightTimer = null
  }
}

/** 键盘逐格调高后的余温预览：清掉状态与参考线，不改已 emit 的最终高度。 */
function cancelKeyboardHeightPreview() {
  if (resizePointerId !== null) return
  clearKeyboardHeightTimer()
  if (!resizingId.value) return
  resizingId.value = null
  resizingHeight.value = null
  resizeMoved.value = false
  clearHeightGuides()
}

function onHeightHandleBlur() {
  if (resizePointerId === null) cancelKeyboardHeightPreview()
}

function onHeightResizeKeydown(event: KeyboardEvent, widget: WorkbenchWidget) {
  if (!props.editing) return
  if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return
  if (resizePointerId !== null) return
  event.preventDefault()

  const cardEl = cardEls.get(widget.id)
  const currentHeight =
    effectiveWidgetHeight(widget) ??
    (cardEl ? Math.ceil(cardEl.getBoundingClientRect().height) : 0)
  const delta = event.key === "ArrowDown" ? 1 : -1
  const nextRows = Math.max(
    WORKBENCH_TRACK_MIN_ROWS,
    Math.min(WORKBENCH_TRACK_MAX_ROWS, workbenchTrackRows(currentHeight) + delta),
  )
  const nextHeight = workbenchTrackHeight(nextRows)

  clearKeyboardHeightTimer()
  resizingId.value = widget.id
  resizeMoved.value = true
  resizingHeight.value = nextHeight
  emit("resize-height", widget.id, nextHeight)
  scheduleHeightGuideUpdate()
  keyboardHeightTimer = window.setTimeout(() => {
    keyboardHeightTimer = null
    if (resizePointerId === null && resizingId.value === widget.id) {
      resizingId.value = null
      resizingHeight.value = null
      resizeMoved.value = false
      clearHeightGuides()
    }
  }, 1500)
}

function onHeightInputChange(event: Event, widget: WorkbenchWidget) {
  const target = event.target
  if (!(target instanceof HTMLInputElement)) return
  const rawText = target.value.trim()
  if (!rawText) {
    if (effectiveWidgetHeight(widget) !== null) emit("resize-height", widget.id, null)
    return
  }
  const raw = Number(rawText)
  if (!Number.isFinite(raw)) {
    const current = effectiveWidgetHeight(widget)
    target.value = current === null ? "" : String(current)
    return
  }
  const snapped = snapWorkbenchHeightToTrack(raw)
  target.value = String(snapped)
  if (snapped !== effectiveWidgetHeight(widget)) {
    emit("resize-height", widget.id, snapped)
  }
}

function findWorkbenchScrollContainer(from: Element | null): HTMLElement | null {
  let node = from?.parentElement ?? null
  while (node && node !== document.body && node !== document.documentElement) {
    if (/(auto|scroll|overlay)/.test(window.getComputedStyle(node).overflowY)) return node
    node = node.parentElement
  }
  const root = document.scrollingElement
  return root instanceof HTMLElement ? root : null
}

function dragScrollViewportBounds(target: HTMLElement): { top: number; bottom: number } {
  if (target === document.scrollingElement) return { top: 0, bottom: window.innerHeight }
  const rect = target.getBoundingClientRect()
  return { top: rect.top, bottom: rect.bottom }
}

function runResizeAutoScroll() {
  resizeScrollFrame = null
  if (!resizingId.value || resizePointerId === null) return
  if (!resizeMoved.value) {
    resizeScrollFrame = window.requestAnimationFrame(runResizeAutoScroll)
    return
  }
  const target = resizeScrollTarget
  if (target) {
    const bounds = dragScrollViewportBounds(target)
    const speed = workbenchDragScrollSpeed(resizePointerClientY, bounds.top, bounds.bottom)
    if (speed !== 0) {
      const before = target.scrollTop
      target.scrollTop = before + speed
      const moved = target.scrollTop - before
      if (moved !== 0) {
        // 滚动让内容在指针下移动了 moved px，等效于继续向下/上拖了这么多。
        resizeScrollOffset += moved
        applyHeightResizeFromPointer()
      }
    }
  }
  if (resizingId.value) resizeScrollFrame = window.requestAnimationFrame(runResizeAutoScroll)
}

function applyHeightResizeFromPointer() {
  if (!resizingId.value) return
  const deltaY = resizePointerClientY - resizeStartY + resizeScrollOffset
  if (!resizeMoved.value && Math.abs(deltaY) < 4) return
  if (!resizeMoved.value) {
    resizeMoved.value = true
    document.body.style.cursor = "ns-resize"
    document.body.style.userSelect = "none"
  }
  const nextRows = Math.max(
    WORKBENCH_TRACK_MIN_ROWS,
    Math.min(
      WORKBENCH_TRACK_MAX_ROWS,
      resizeStartRows + Math.round(deltaY / GRID_ROW_STEP),
    ),
  )
  const next = workbenchTrackHeight(nextRows)
  if (resizingHeight.value !== next) {
    resizingHeight.value = next
  }
  // 即使高度没跨过下一行轨，首次超过阈值时 DOM 也可能刚从自动高切到吸附高，必须重算参考线。
  scheduleHeightGuideUpdate()
}

function onResizePointerMove(event: PointerEvent) {
  if (!resizingId.value) return
  if (resizePointerId !== null && event.pointerId !== resizePointerId) return
  resizePointerClientY = event.clientY
  applyHeightResizeFromPointer()
}

function stopHeightResize(commit: boolean) {
  const targetId = resizingId.value
  const finalRaw = resizingHeight.value
  const didMove = resizeMoved.value
  clearKeyboardHeightTimer()
  if (resizeScrollFrame !== null) {
    window.cancelAnimationFrame(resizeScrollFrame)
    resizeScrollFrame = null
  }
  resizeScrollTarget = null
  resizeScrollOffset = 0
  resizePointerClientY = 0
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
  clearHeightGuides()
  // 仅真正拖动 >= 4px 才提交，防止单击或双击底边把手恢复自动高度时误锁像素值
  if (commit && didMove && targetId && finalRaw !== null) {
    emit("resize-height", targetId, snapWorkbenchHeightToTrack(finalRaw))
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
  if (resizePointerId === null) cancelKeyboardHeightPreview()
  if (resizingId.value) return
  const cardEl = cardEls.get(widget.id)
  const initialHeight =
    effectiveWidgetHeight(widget) ??
    (cardEl ? Math.ceil(cardEl.getBoundingClientRect().height) : 260)
  resizingId.value = widget.id
  resizeStartRows = workbenchTrackRows(initialHeight)
  resizingHeight.value = workbenchTrackHeight(resizeStartRows)
  resizeStartY = event.clientY
  resizePointerClientY = event.clientY
  resizeScrollOffset = 0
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
  resizeScrollTarget = findWorkbenchScrollContainer(resizeHandleEl)
  resizeScrollFrame = window.requestAnimationFrame(runResizeAutoScroll)
  scheduleHeightGuideUpdate()
}

watch(
  () => props.editing,
  (editing) => {
    if (!editing && resizingId.value) {
      stopHeightResize(false)
    }
  },
)

watch(
  () => props.widgets,
  (widgets) => {
    // 键盘调高 1.5s 预览期内若执行撤销、恢复自动高度或移除卡片，立即清掉残留参考线与气泡。
    if (resizePointerId !== null || !resizingId.value) return
    const target = widgets.find((item) => item.id === resizingId.value)
    const currentSnapped =
      target && typeof target.height_px === "number" && Number.isFinite(target.height_px)
        ? snapWorkbenchHeightToTrack(target.height_px)
        : null
    if (!target || currentSnapped !== resizingHeight.value) {
      cancelKeyboardHeightPreview()
    }
  },
  { deep: true },
)

watch(isDesktop, (desktop) => {
  if (!resizingId.value) return
  if (desktop) {
    scheduleHeightGuideUpdate()
  } else {
    clearHeightGuides()
  }
})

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

function onSpanSelectChange(event: Event, widgetId: string) {
  const target = event.target
  if (!(target instanceof HTMLSelectElement)) return
  const selected = WORKBENCH_SPAN_OPTIONS.find((opt) => opt.span === Number(target.value))
  if (!selected) return
  emit("resize", widgetId, selected.span)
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
