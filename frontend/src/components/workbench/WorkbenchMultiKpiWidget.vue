<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="3" width="7" height="7" rx="1" />
          <rect x="14" y="3" width="7" height="7" rx="1" />
          <rect x="14" y="14" width="7" height="7" rx="1" />
          <rect x="3" y="14" width="7" height="7" rx="1" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "核心经营指标总览" }}
      </h2>
      <div class="flex shrink-0 items-center gap-1">
        <button
          v-if="boundReportIds.length"
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
          title="刷新全部指标"
          @click="$emit('refresh-reports', boundReportIds)"
        >
          <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
          </svg>
        </button>
        <button
          type="button"
          class="rounded-md px-2 py-0.5 text-[11.5px] font-medium text-primary hover:bg-primary/5"
          @click="$emit('configure', widget)"
        >
          配置指标
        </button>
      </div>
    </div>

    <div class="flex-1 p-3.5">
      <div
        v-if="!metrics.length"
        class="flex flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 px-4 py-6 text-center dark:border-gray-700"
      >
        <p class="text-xs font-medium text-gray-600 dark:text-gray-300">尚未添加通栏指标项</p>
        <p class="mt-1 text-[11px] text-gray-400">支持将 2~5 张固化报表的核心指标并排展示在一张卡片中</p>
        <button
          type="button"
          class="mt-2.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-hover"
          @click="$emit('configure', widget)"
        >
          + 绑定固化报表指标
        </button>
      </div>

      <div v-else class="grid grid-cols-1 gap-3 sm:grid-cols-2" :class="gridColsClass">
        <div
          v-for="cell in resolvedCells"
          :key="cell.id"
          class="group flex flex-col justify-between rounded-xl border border-gray-100 bg-gray-50/70 p-3 transition-colors hover:border-primary/30 hover:bg-primary/[0.02] dark:border-gray-800 dark:bg-gray-800/40"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="truncate text-xs font-medium text-gray-500 dark:text-gray-400">
              {{ cell.displayLabel }}
            </span>
            <span
              v-if="cell.delta"
              class="shrink-0 rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold tabular-nums"
              :class="cell.delta.up ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-400' : 'bg-red-50 text-red-700 dark:bg-red-950/50 dark:text-red-400'"
            >
              {{ cell.delta.text }}
            </span>
          </div>

          <div class="mt-1.5 flex items-baseline gap-1">
            <span
              v-if="cell.status === 'ok'"
              class="text-xl font-bold tabular-nums tracking-tight text-gray-900 dark:text-gray-100"
            >
              {{ cell.displayValue }}
            </span>
            <span v-else-if="cell.status === 'loading'" class="inline-block h-6 w-20 animate-pulse rounded bg-gray-200 dark:bg-gray-700" />
            <span v-else class="text-xs font-medium text-amber-600 dark:text-amber-400">
              {{ cell.errorText }}
            </span>
            <span v-if="cell.status === 'ok' && cell.unit" class="text-[11px] text-gray-400">
              {{ cell.unit }}
            </span>
          </div>

          <div class="mt-2 flex items-center justify-between gap-2 text-[10.5px] text-gray-400 dark:text-gray-500">
            <span class="truncate">{{ cell.subText }}</span>
            <div v-if="cell.reportId && cell.status === 'ok'" class="flex shrink-0 items-center gap-2">
              <button
                type="button"
                class="hover:text-primary"
                @click="$emit('open-report', cell.reportId, cell.runId)"
              >
                报表
              </button>
              <button
                type="button"
                class="font-medium text-primary hover:underline"
                @click="askMetric(cell)"
              >
                追问
              </button>
            </div>
            <div
              v-else-if="cell.reportId && cell.status === 'error'"
              class="flex shrink-0 items-center gap-2"
            >
              <button
                v-if="cell.rawStatus === 'no_run'"
                type="button"
                class="font-medium text-amber-600 hover:underline dark:text-amber-400"
                @click="$emit('open-report', cell.reportId)"
              >
                去执行
              </button>
              <button
                type="button"
                class="font-medium text-primary hover:underline"
                @click="$emit('refresh-reports', [cell.reportId])"
              >
                刷新
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import type {
  WorkbenchMultiKpiItem,
  WorkbenchReportMetricSnapshot,
  WorkbenchWidget,
} from "@/types/workbench"

const props = defineProps<{
  widget: WorkbenchWidget
  reportMetrics: Record<string, WorkbenchReportMetricSnapshot>
  loading?: boolean
}>()

const emit = defineEmits<{
  (e: "configure", widget: WorkbenchWidget): void
  (e: "refresh-reports", reportIds: string[]): void
  (e: "open-report", reportId: string, runId?: number): void
  (e: "ask", prompt: string): void
}>()

const metrics = computed<WorkbenchMultiKpiItem[]>(() => props.widget.config?.metrics || [])
const boundReportIds = computed(() =>
  Array.from(new Set(metrics.value.map((m) => m.report_id).filter(Boolean))),
)

const gridColsClass = computed(() => {
  const n = metrics.value.length
  if (n <= 2) return "lg:grid-cols-2"
  if (n === 3) return "lg:grid-cols-3"
  if (n === 4) return "lg:grid-cols-4"
  return "lg:grid-cols-5"
})

function parseNum(val: unknown): number | null {
  if (typeof val === "number") return Number.isFinite(val) ? val : null
  if (typeof val === "string") {
    const cleaned = val.trim().replace(/[,¥￥$€£%]/g, "")
    if (!cleaned || cleaned.includes("_")) return null
    const parsed = Number(cleaned)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

function compact(n: number): string {
  const abs = Math.abs(n)
  if (abs >= 1e8) return `${(n / 1e8).toFixed(2)}亿`
  if (abs >= 1e4) return `${(n / 1e4).toFixed(2)}万`
  return Number.isInteger(n) ? n.toLocaleString("zh-CN") : n.toLocaleString("zh-CN", { maximumFractionDigits: 2 })
}

interface ResolvedCell {
  id: string
  reportId: string
  runId?: number
  displayLabel: string
  displayValue: string
  unit: string
  status: "ok" | "loading" | "error"
  rawStatus?: WorkbenchReportMetricSnapshot["status"]
  errorText: string
  subText: string
  delta: { up: boolean; text: string } | null
}

const resolvedCells = computed<ResolvedCell[]>(() =>
  metrics.value.map((item) => {
    const snap = item.report_id ? props.reportMetrics[item.report_id] : undefined
    const label = item.label || snap?.title || "未命名指标"
    if (!item.report_id) {
      return {
        id: item.id,
        reportId: "",
        displayLabel: label,
        displayValue: "--",
        unit: item.unit || "",
        status: "error",
        errorText: "未绑定报表",
        subText: props.widget.hide_header ? "请进入编辑模式配置" : "点击右上角配置",
        delta: null,
      }
    }
    if (!snap) {
      return {
        id: item.id,
        reportId: item.report_id,
        displayLabel: label,
        displayValue: "--",
        unit: item.unit || "",
        status: props.loading ? "loading" : "error",
        errorText: "待刷新快照",
        subText: "固化报表",
        delta: null,
      }
    }
    if (snap.status !== "ok") {
      return {
        id: item.id,
        reportId: item.report_id,
        displayLabel: label,
        displayValue: "--",
        unit: item.unit || "",
        status: "error",
        rawStatus: snap.status,
        errorText: snap.status === "no_run" ? "暂无执行记录" : snap.status === "forbidden" ? "无权限" : "不可用",
        subText: snap.title || "固化报表",
        delta: null,
      }
    }

    const cols = snap.columns || []
    const colKey =
      (item.value_column && cols.some((c) => c.key === item.value_column) ? item.value_column : "") ||
      cols.find((c) => c.numeric)?.key ||
      cols[0]?.key ||
      ""
    const rows = snap.rows || []
    const colStats = colKey ? snap.column_stats?.[colKey] : undefined
    const nums: number[] = []
    if (!colStats) {
      for (const row of rows) {
        const n = parseNum(row[colKey])
        if (n !== null) nums.push(n)
      }
    }
    const agg = item.aggregation || "first"
    let val: number | null = null
    if (colStats) {
      const picked =
        agg === "last"
          ? colStats.last
          : agg === "sum"
            ? colStats.sum
            : agg === "avg"
              ? colStats.avg
              : colStats.first
      val = typeof picked === "number" && Number.isFinite(picked) ? picked : null
    } else if (nums.length) {
      if (agg === "last") val = nums[nums.length - 1] ?? null
      else if (agg === "sum") val = nums.reduce((a, b) => a + b, 0)
      else if (agg === "avg") val = nums.reduce((a, b) => a + b, 0) / nums.length
      else val = nums[0] ?? null
    }

    let delta: { up: boolean; text: string } | null = null
    if (agg === "first" || agg === "last") {
      const deltaSeries =
        agg === "last"
          ? (Array.isArray(colStats?.tail_values) ? colStats.tail_values : nums)
          : (Array.isArray(colStats?.head_values) ? colStats.head_values : nums)
      if (deltaSeries.length >= 2) {
        const curr = agg === "last" ? deltaSeries[deltaSeries.length - 1] : deltaSeries[0]
        const prev = agg === "last" ? deltaSeries[deltaSeries.length - 2] : deltaSeries[1]
        if (curr !== undefined && prev !== undefined && prev !== 0) {
          const pct = ((curr - prev) / Math.abs(prev)) * 100
          if (Number.isFinite(pct)) {
            delta = {
              up: pct >= 0,
              text: `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% ${pct >= 0 ? "↑" : "↓"}`,
            }
          }
        }
      }
    }

    let displayValue = "--"
    if (val !== null) {
      displayValue = compact(val)
    } else if (colStats && agg === "last" && colStats.last_raw !== undefined) {
      displayValue = colStats.last_raw !== null ? String(colStats.last_raw) : "--"
    } else if (colStats && agg !== "last" && colStats.first_raw !== undefined) {
      displayValue = colStats.first_raw !== null ? String(colStats.first_raw) : "--"
    } else if (rows.length && colKey) {
      const rawIdx = agg === "last" ? rows.length - 1 : 0
      const raw = rows[rawIdx]?.[colKey]
      displayValue = raw !== undefined && raw !== null ? String(raw) : "--"
    }

    const baseSubText = snap.finished_at
      ? formatWorkbenchRelativeTime(snap.finished_at)
      : (snap.title || "固化报表")
    const isAggregateTruncatedSensitive = agg === "sum" || agg === "avg" || agg === "last"
    let truncatedSuffix = ""
    if (isAggregateTruncatedSensitive && snap.stats_truncated === true) {
      const snapshotRows = Number(snap.snapshot_row_count ?? rows.length)
      truncatedSuffix = snapshotRows > 0 ? ` · 仅基于前 ${snapshotRows} 行快照` : " · 仅基于部分快照"
    } else if (
      !colStats &&
      isAggregateTruncatedSensitive &&
      rows.length > 0 &&
      (Number(snap.row_count || 0) > rows.length || Boolean(snap.rows_truncated))
    ) {
      truncatedSuffix = ` · 仅基于前 ${rows.length} 行`
    }
    return {
      id: item.id,
      reportId: item.report_id,
      runId: snap.run_id,
      displayLabel: label,
      displayValue,
      unit: item.unit || "",
      status: "ok",
      rawStatus: snap.status,
      errorText: "",
      subText: `${baseSubText}${truncatedSuffix}`,
      delta,
    }
  }),
)

function askMetric(cell: ResolvedCell) {
  emit("ask", `请分析固化报表指标「${cell.displayLabel}」（当前值 ${cell.displayValue}${cell.unit}）的变化原因与业务建议`)
}
</script>
