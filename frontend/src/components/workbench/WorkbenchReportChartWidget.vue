<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="12" width="4" height="9" rx="1" />
          <rect x="10" y="7" width="4" height="14" rx="1" />
          <rect x="17" y="3" width="4" height="18" rx="1" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || snapshot?.title || "报表趋势概览" }}
      </h2>
      <span v-if="snapshot?.status === 'ok'" class="shrink-0 rounded-full bg-emerald-50 px-2 py-0.5 text-[10.5px] font-medium text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-400">
        固化报表
      </span>
      <div class="flex shrink-0 items-center gap-1">
        <button
          v-if="reportId"
          type="button"
          class="rounded-md px-1.5 py-0.5 text-[11.5px] font-medium text-primary hover:bg-primary/5"
          @click="$emit('open-report', reportId, snapshot?.run_id)"
        >
          详情 →
        </button>
        <button
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
          title="配置报表图表"
          @click="$emit('configure', widget)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="12" cy="12" r="1.5" />
            <circle cx="19" cy="12" r="1.5" />
            <circle cx="5" cy="12" r="1.5" />
          </svg>
        </button>
      </div>
    </div>

    <div class="flex flex-1 flex-col justify-between p-3.5">
      <div v-if="widget.hide_header && reportId" class="mb-2 flex justify-end">
        <button
          type="button"
          data-testid="report-chart-content-open-report"
          class="rounded-md px-1.5 py-0.5 text-[11.5px] font-medium text-primary hover:bg-primary/5"
          @click="$emit('open-report', reportId, snapshot?.run_id)"
        >
          详情 →
        </button>
      </div>
      <div
        v-if="!reportId"
        class="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 px-3 py-8 text-center dark:border-gray-700"
      >
        <p class="text-xs font-medium text-gray-600 dark:text-gray-300">尚未绑定固化报表</p>
        <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">选择一张固化报表，自动生成柱状图或紧凑数据表</p>
        <button
          type="button"
          class="mt-3 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-hover"
          @click="$emit('configure', widget)"
        >
          选择固化报表
        </button>
      </div>

      <div v-else-if="loading && !snapshot" class="h-36 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />

      <div
        v-else-if="snapshot && snapshot.status !== 'ok'"
        class="rounded-lg bg-amber-50/70 p-3 text-xs text-amber-800 dark:bg-amber-950/30 dark:text-amber-300"
      >
        <p>{{ snapshot.message }}</p>
        <button
          v-if="snapshot.status === 'no_run'"
          type="button"
          class="mt-2 rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-700"
          @click="$emit('open-report', reportId)"
        >
          前往数据门户运行
        </button>
      </div>

      <!-- 柱状对比图 -->
      <template v-else-if="snapshot && snapshot.status === 'ok'">
        <div v-if="chartMode === 'bar' && barItems.length" class="flex flex-1 flex-col justify-end">
          <div class="grid h-36 items-end gap-2 pt-5" :style="{ gridTemplateColumns: `repeat(${barItems.length}, minmax(0, 1fr))` }">
            <div v-for="(item, index) in barItems" :key="index" class="flex h-full flex-col items-center justify-end gap-1.5">
              <div class="relative flex w-full flex-1 items-end justify-center">
                <div
                  class="group relative w-full max-w-[34px] rounded-t-md bg-gradient-to-t transition-all hover:brightness-110"
                  :class="item.value < 0 ? 'from-rose-500 to-rose-400' : 'from-primary to-primary-hover'"
                  :style="{ height: `${Math.max(8, item.percent)}%` }"
                  :title="`${item.label}: ${item.displayValue}`"
                >
                  <span
                    v-if="showBarValueLabels"
                    class="absolute -top-4 left-1/2 -translate-x-1/2 whitespace-nowrap text-[10px] font-semibold tabular-nums text-gray-500 dark:text-gray-400"
                  >
                    {{ item.displayValue }}
                  </span>
                </div>
              </div>
              <span class="w-full truncate text-center text-[10.5px] text-gray-400 dark:text-gray-500" :title="item.label">
                {{ item.label }}
              </span>
            </div>
          </div>
        </div>

        <!-- 明细表模式（或无数值列时回退） -->
        <div
          v-else
          class="overflow-auto rounded-lg border border-gray-100 dark:border-gray-800"
          :class="widget.height_px ? 'min-h-0 flex-1' : 'max-h-48'"
        >
          <table class="w-full text-left text-xs">
            <thead class="bg-gray-50 text-[11px] text-gray-500 dark:bg-gray-800/70 dark:text-gray-400">
              <tr>
                <th v-for="col in visibleColumns" :key="col.key" class="px-2.5 py-1.5 font-semibold">
                  {{ col.label }}
                </th>
              </tr>
            </thead>
            <tbody class="divide-y divide-gray-100 dark:divide-gray-800">
              <tr v-for="(row, rIdx) in tableRows" :key="rIdx" class="hover:bg-gray-50/70 dark:hover:bg-gray-800/40">
                <td v-for="col in visibleColumns" :key="col.key" class="max-w-[140px] truncate px-2.5 py-1.5 tabular-nums text-gray-700 dark:text-gray-200">
                  {{ row[col.key] ?? "--" }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="mt-3 flex items-center justify-between border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800 dark:text-gray-500">
          <span>
            共 <strong class="tabular-nums text-gray-700 dark:text-gray-200">{{ snapshot.row_count ?? 0 }}</strong> 行
            <template v-if="snapshot.finished_at"> · {{ formatWorkbenchRelativeTime(snapshot.finished_at) }}</template>
          </span>
          <button
            type="button"
            class="font-medium text-primary hover:text-primary-dark"
            @click="$emit('refresh', reportId)"
          >
            刷新快照
          </button>
        </div>
      </template>

      <div
        v-else
        class="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 px-3 py-6 text-center dark:border-gray-700"
      >
        <p class="text-xs text-gray-500 dark:text-gray-400">暂时无法加载报表快照</p>
        <button
          type="button"
          class="mt-2 rounded-md border border-gray-200 px-2.5 py-1 text-[11px] font-medium text-primary hover:bg-primary/5 dark:border-gray-700"
          @click="$emit('refresh', reportId)"
        >
          重试加载
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import type { WorkbenchReportMetricSnapshot, WorkbenchWidget } from "@/types/workbench"

const props = defineProps<{
  widget: WorkbenchWidget
  snapshot?: WorkbenchReportMetricSnapshot
  loading?: boolean
}>()

defineEmits<{
  (e: "configure", widget: WorkbenchWidget): void
  (e: "refresh", reportId: string): void
  (e: "open-report", reportId: string, runId?: number): void
}>()

const reportId = computed(() => props.widget.config?.report_id || "")
const maxItems = computed(() => Math.max(3, Math.min(15, props.widget.config?.max_items || 7)))
const chartMode = computed(() => props.widget.config?.chart_type || "bar")

function parseNum(val: unknown): number | null {
  if (typeof val === "number") return Number.isFinite(val) ? val : null
  if (typeof val === "string") {
    const cleaned = val.trim().replace(/[,¥￥$€£%]/g, "")
    if (!cleaned || cleaned.includes("_")) return null
    const n = Number(cleaned)
    return Number.isFinite(n) ? n : null
  }
  return null
}

function compact(n: number): string {
  const abs = Math.abs(n)
  if (abs >= 1e8) return `${(n / 1e8).toFixed(1)}亿`
  if (abs >= 1e4) return `${(n / 1e4).toFixed(1)}万`
  if (Number.isInteger(n)) return String(n)
  if (abs > 0 && abs < 1) return Number(n.toFixed(4)).toString()
  return n.toFixed(1)
}

const valueCol = computed(() => {
  const cols = props.snapshot?.columns || []
  const configured = props.widget.config?.value_column
  if (configured && cols.some((c) => c.key === configured)) return configured
  return cols.find((c) => c.numeric)?.key || ""
})

const labelCol = computed(() => {
  const cols = props.snapshot?.columns || []
  const configured = props.widget.config?.label_column
  if (configured && cols.some((c) => c.key === configured)) return configured
  return cols.find((c) => !c.numeric)?.key || cols[0]?.key || ""
})

const barItems = computed(() => {
  const rows = (props.snapshot?.rows || []).slice(0, maxItems.value)
  if (!rows.length || !valueCol.value) return []
  const parsed = rows.map((row, idx) => {
    const val = parseNum(row[valueCol.value]) ?? 0
    const rawLabel = labelCol.value ? row[labelCol.value] : undefined
    const lbl =
      labelCol.value && rawLabel !== undefined && rawLabel !== null && String(rawLabel).trim() !== ""
        ? String(rawLabel).trim()
        : `#${idx + 1}`
    return { label: lbl, value: val, displayValue: compact(val) }
  })
  const rawMax = Math.max(...parsed.map((p) => Math.abs(p.value)))
  const maxVal = rawMax > 0 ? rawMax : 1
  return parsed.map((p) => ({
    ...p,
    percent: Math.round((Math.abs(p.value) / maxVal) * 100),
  }))
})

const showBarValueLabels = computed(() => barItems.value.length <= 8)

const visibleColumns = computed(() => (props.snapshot?.columns || []).slice(0, 4))
const tableRows = computed(() => (props.snapshot?.rows || []).slice(0, maxItems.value))
</script>
