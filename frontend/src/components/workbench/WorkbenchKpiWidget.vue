<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 px-3.5 pb-2 pt-3">
      <span
        class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md"
        :class="accentClasses.badgeBg"
        aria-hidden="true"
      >
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M3 3v18h18" />
          <path d="m19 9-5 5-4-4-3 3" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || snapshot?.title || "核心数据指标" }}
      </h2>
      <div class="flex shrink-0 items-center gap-0.5">
        <button
          v-if="reportId"
          type="button"
          class="rounded-md p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
          title="刷新指标"
          @click="$emit('refresh', reportId)"
        >
          <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
          </svg>
        </button>
        <button
          type="button"
          class="rounded-md p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
          title="配置数据指标"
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

    <div
      class="flex flex-1 flex-col justify-between gap-2.5 px-3.5 pb-3"
      :class="widget.hide_header ? 'pt-3' : ''"
    >
      <!-- 未绑定报表 -->
      <div
        v-if="!reportId"
        class="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 px-3 py-5 text-center dark:border-gray-700"
      >
        <p class="text-xs font-medium text-gray-600 dark:text-gray-300">尚未绑定固化报表</p>
        <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">选择数据门户中的固化报表与数值列</p>
        <button
          type="button"
          class="mt-2.5 rounded-lg bg-primary px-2.5 py-1 text-xs font-medium text-white hover:bg-primary-hover"
          @click="$emit('configure', widget)"
        >
          选择数据指标
        </button>
      </div>

      <!-- 加载骨架 -->
      <div v-else-if="loading && !snapshot" class="space-y-2 py-2">
        <div class="h-7 w-28 animate-pulse rounded bg-gray-100 dark:bg-gray-800" />
        <div class="h-10 w-full animate-pulse rounded bg-gray-100 dark:bg-gray-800" />
      </div>

      <!-- 异常 / 无权 / 未运行 -->
      <div
        v-else-if="snapshot && snapshot.status !== 'ok'"
        class="flex flex-1 flex-col justify-between rounded-lg bg-amber-50/70 p-2.5 text-xs text-amber-800 dark:bg-amber-950/30 dark:text-amber-300"
      >
        <p class="leading-relaxed">{{ snapshot.message || "暂时无法读取报表数据" }}</p>
        <div class="mt-2 flex items-center gap-2">
          <button
            v-if="snapshot.status === 'no_run'"
            type="button"
            class="rounded-md bg-amber-600 px-2 py-1 text-[11px] font-semibold text-white hover:bg-amber-700"
            @click="$emit('open-report', reportId)"
          >
            前往执行报表
          </button>
          <button
            type="button"
            class="rounded-md border border-amber-300 px-2 py-1 text-[11px] font-medium hover:bg-amber-100/60 dark:border-amber-700"
            @click="$emit('configure', widget)"
          >
            重新配置
          </button>
        </div>
      </div>

      <!-- 正常展示 -->
      <template v-else-if="snapshot && snapshot.status === 'ok'">
        <div>
          <div class="flex flex-wrap items-baseline gap-2">
            <span class="text-2xl font-bold tabular-nums tracking-tight text-gray-900 dark:text-gray-100">
              {{ formattedMainValue }}
            </span>
            <span v-if="unitText" class="text-xs font-medium text-gray-400 dark:text-gray-500">
              {{ unitText }}
            </span>
            <span
              v-if="deltaInfo"
              class="inline-flex items-center rounded-md px-1.5 py-0.5 text-[11px] font-semibold tabular-nums"
              :class="deltaInfo.up ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-400' : 'bg-red-50 text-red-700 dark:bg-red-950/50 dark:text-red-400'"
            >
              {{ deltaInfo.text }}
            </span>
          </div>
          <p class="mt-0.5 truncate text-[11px] text-gray-400 dark:text-gray-500">
            {{ snapshot.title || "固化报表" }} · {{ activeValueColumnLabel }}（{{ aggregationLabel }}）
            <span v-if="truncatedNotice" class="ml-1 text-[10.5px] text-amber-600 dark:text-amber-400">
              · {{ truncatedNotice }}
            </span>
          </p>
        </div>

        <!-- 目标达成进度条模式 -->
        <div v-if="displayStyle === 'progress' && progressPercent !== null" class="space-y-1">
          <div class="h-1.5 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
            <div
              class="h-full rounded-full transition-all duration-300"
              :style="{ width: `${Math.min(100, Math.max(0, progressPercent))}%`, backgroundColor: accentHex }"
            />
          </div>
          <div class="flex items-center justify-between text-[11px] text-gray-400 dark:text-gray-500">
            <span>达成率 <strong class="tabular-nums text-gray-700 dark:text-gray-200">{{ progressPercent.toFixed(1) }}%</strong></span>
            <span class="tabular-nums">目标 {{ formatCompactNumber(targetValue!) }}</span>
          </div>
        </div>

        <!-- 趋势折线图模式 -->
        <svg
          v-else-if="sparkPoints.length >= 2"
          class="h-10 w-full"
          viewBox="0 0 220 40"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <polyline
            :points="sparkPolyline"
            fill="none"
            :stroke="accentHex"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
          <circle
            v-if="lastSparkCoord"
            :cx="lastSparkCoord[0]"
            :cy="lastSparkCoord[1]"
            r="3"
            fill="#ffffff"
            :stroke="accentHex"
            stroke-width="2"
          />
        </svg>

        <div class="flex items-center justify-between gap-2 border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800 dark:text-gray-500">
          <span class="truncate">{{ updatedLabel }}</span>
          <div class="flex shrink-0 items-center gap-2">
            <button
              type="button"
              class="font-medium text-gray-500 hover:text-primary dark:text-gray-400"
              @click="$emit('open-report', reportId, snapshot.run_id)"
            >
              报表
            </button>
            <button
              type="button"
              class="font-medium text-primary hover:text-primary-dark"
              @click="askWithContext"
            >
              AI 追问 →
            </button>
          </div>
        </div>
      </template>

      <div
        v-else
        class="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 px-3 py-4 text-center dark:border-gray-700"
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
import type {
  WorkbenchReportColumnStats,
  WorkbenchReportMetricSnapshot,
  WorkbenchWidget,
} from "@/types/workbench"

const props = defineProps<{
  widget: WorkbenchWidget
  snapshot?: WorkbenchReportMetricSnapshot
  loading?: boolean
}>()

const emit = defineEmits<{
  (e: "configure", widget: WorkbenchWidget): void
  (e: "refresh", reportId: string): void
  (e: "open-report", reportId: string, runId?: number): void
  (e: "ask", prompt: string): void
}>()

const DEFAULT_ACCENT = { hex: "#1677ff", badgeBg: "bg-primary/10 text-primary" }
const ACCENT_MAP: Record<string, { hex: string; badgeBg: string }> = {
  blue: DEFAULT_ACCENT,
  emerald: { hex: "#059669", badgeBg: "bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400" },
  amber: { hex: "#d97706", badgeBg: "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400" },
  violet: { hex: "#7c3aed", badgeBg: "bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-400" },
}

const reportId = computed(() => props.widget.config?.report_id || "")
const accentClasses = computed(() => ACCENT_MAP[props.widget.config?.accent || "blue"] ?? DEFAULT_ACCENT)
const accentHex = computed(() => accentClasses.value.hex)
const displayStyle = computed(() => props.widget.config?.style || "spark")
const aggregation = computed(() => props.widget.config?.aggregation || "first")
const aggregationLabel = computed(() => {
  switch (aggregation.value) {
    case "last":
      return "末行"
    case "sum":
      return "合计"
    case "avg":
      return "均值"
    default:
      return "首行"
  }
})
const unitText = computed(() => props.widget.config?.unit || "")
const targetValue = computed(() => {
  const val = props.widget.config?.target_value
  return typeof val === "number" && Number.isFinite(val) && val > 0 ? val : null
})

function parseNumeric(val: unknown): number | null {
  if (val === null || val === undefined || typeof val === "boolean") return null
  if (typeof val === "number") return Number.isFinite(val) ? val : null
  if (typeof val === "string") {
    const cleaned = val.trim().replace(/[,¥￥$€£%]/g, "")
    if (!cleaned || cleaned.includes("_")) return null
    const parsed = Number(cleaned)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

function formatCompactNumber(num: number): string {
  const abs = Math.abs(num)
  if (abs >= 1e8) return `${(num / 1e8).toFixed(2)}亿`
  if (abs >= 1e4) return `${(num / 1e4).toFixed(2)}万`
  if (Number.isInteger(num)) return num.toLocaleString("zh-CN")
  return num.toLocaleString("zh-CN", { maximumFractionDigits: 2 })
}

const activeValueColumn = computed(() => {
  const configured = props.widget.config?.value_column
  const cols = props.snapshot?.columns || []
  if (configured && cols.some((c) => c.key === configured)) return configured
  const firstNumeric = cols.find((c) => c.numeric)
  return firstNumeric?.key || cols[0]?.key || ""
})

const activeValueColumnLabel = computed(() => {
  const key = activeValueColumn.value
  const col = (props.snapshot?.columns || []).find((c) => c.key === key)
  return col?.label || key || "汇总值"
})

const activeColumnStats = computed<WorkbenchReportColumnStats | null>(() => {
  const key = activeValueColumn.value
  if (!key) return null
  return props.snapshot?.column_stats?.[key] ?? null
})

const truncatedNotice = computed<string>(() => {
  if (aggregation.value !== "sum" && aggregation.value !== "avg" && aggregation.value !== "last") {
    return ""
  }
  const snap = props.snapshot
  if (!snap) return ""
  const loadedRows = snap.rows?.length ?? 0
  if (snap.stats_truncated === true) {
    const snapshotRows = Number(snap.snapshot_row_count ?? loadedRows)
    return snapshotRows > 0 ? `仅基于前 ${snapshotRows} 行快照` : "仅基于部分快照"
  }
  if (activeColumnStats.value) return ""
  const rowCount = Number(snap.row_count ?? 0)
  if (loadedRows > 0 && (rowCount > loadedRows || snap.rows_truncated)) {
    return `仅基于前 ${loadedRows} 行`
  }
  return ""
})

const numericSeries = computed<number[]>(() => {
  const rows = props.snapshot?.rows || []
  const key = activeValueColumn.value
  if (!key || !rows.length) return []
  const nums: number[] = []
  for (const row of rows) {
    const n = parseNumeric(row[key])
    if (n !== null) nums.push(n)
  }
  return nums
})

const mainNumericValue = computed<number | null>(() => {
  const stats = activeColumnStats.value
  if (stats) {
    const picked =
      aggregation.value === "last"
        ? stats.last
        : aggregation.value === "sum"
          ? stats.sum
          : aggregation.value === "avg"
            ? stats.avg
            : stats.first
    return typeof picked === "number" && Number.isFinite(picked) ? picked : null
  }
  const nums = numericSeries.value
  if (!nums.length) return null
  if (aggregation.value === "last") return nums[nums.length - 1] ?? null
  if (aggregation.value === "sum") return nums.reduce((acc, v) => acc + v, 0)
  if (aggregation.value === "avg") return nums.reduce((acc, v) => acc + v, 0) / nums.length
  return nums[0] ?? null
})

const formattedMainValue = computed(() => {
  if (mainNumericValue.value !== null) return formatCompactNumber(mainNumericValue.value)
  const stats = activeColumnStats.value
  if (stats) {
    const raw = aggregation.value === "last" ? stats.last_raw : stats.first_raw
    if (raw !== undefined) {
      return raw !== null ? String(raw) : "--"
    }
  }
  const rows = props.snapshot?.rows || []
  const key = activeValueColumn.value
  if (rows.length && key) {
    const idx = aggregation.value === "last" ? rows.length - 1 : 0
    const raw = rows[idx]?.[key]
    return raw !== undefined && raw !== null ? String(raw) : "--"
  }
  return String(props.snapshot?.row_count ?? "--")
})

const deltaInfo = computed(() => {
  if (aggregation.value === "sum" || aggregation.value === "avg") return null
  const stats = activeColumnStats.value
  const nums =
    aggregation.value === "last"
      ? (Array.isArray(stats?.tail_values) ? stats.tail_values : numericSeries.value)
      : (Array.isArray(stats?.head_values) ? stats.head_values : numericSeries.value)
  if (nums.length < 2) return null
  // 首行模式（常见于 ORDER BY dt DESC）：nums[0] 为最新，nums[1] 为上一期；
  // 末行模式（常见于 ORDER BY dt ASC）：nums[n-1] 为最新，nums[n-2] 为上一期。
  const curr = aggregation.value === "last" ? nums[nums.length - 1] : nums[0]
  const prev = aggregation.value === "last" ? nums[nums.length - 2] : nums[1]
  if (prev === undefined || curr === undefined || !prev) return null
  const pct = ((curr - prev) / Math.abs(prev)) * 100
  if (!Number.isFinite(pct)) return null
  const sign = pct >= 0 ? "+" : ""
  return {
    up: pct >= 0,
    text: `${sign}${pct.toFixed(1)}% ${pct >= 0 ? "↑" : "↓"}`,
  }
})

const progressPercent = computed(() => {
  if (targetValue.value === null || mainNumericValue.value === null) return null
  return (mainNumericValue.value / targetValue.value) * 100
})

const sparkPoints = computed(() => {
  const stats = activeColumnStats.value
  if (aggregation.value === "first") {
    const nums = Array.isArray(stats?.head_values) ? stats.head_values : numericSeries.value
    // 倒序报表取前 12 条再反转，使折线从左到右体现由旧到新走势
    return [...nums.slice(0, 12)].reverse()
  }
  const nums = Array.isArray(stats?.tail_values) ? stats.tail_values : numericSeries.value
  return nums.slice(-12)
})

const sparkCoords = computed<[number, number][]>(() => {
  const pts = sparkPoints.value
  if (pts.length < 2) return []
  const max = Math.max(...pts)
  const min = Math.min(...pts)
  const range = max - min || 1
  const W = 220
  const H = 40
  const pad = 4
  return pts.map((v, i) => [
    Number((pad + (i / (pts.length - 1)) * (W - pad * 2)).toFixed(1)),
    Number((H - pad - ((v - min) / range) * (H - pad * 2 - 4)).toFixed(1)),
  ])
})

const sparkPolyline = computed(() => sparkCoords.value.map(([x, y]) => `${x},${y}`).join(" "))
const lastSparkCoord = computed(() => sparkCoords.value[sparkCoords.value.length - 1] || null)

const updatedLabel = computed(() => {
  if (!props.snapshot?.finished_at) return `共 ${props.snapshot?.row_count ?? 0} 行`
  return `更新于 ${formatWorkbenchRelativeTime(props.snapshot.finished_at)}`
})

function askWithContext() {
  const title = props.widget.title || props.snapshot?.title || "固化报表"
  const val = formattedMainValue.value
  emit("ask", `请帮我分析固化报表「${title}」中「${activeValueColumnLabel.value}」（当前最新值 ${val}${unitText.value}）的变化原因和关注点`)
}
</script>
