<template>
  <div class="overflow-hidden rounded-2xl border border-[#e5e9f0] bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
    <div class="flex flex-wrap items-center justify-between gap-2.5 border-b border-gray-100 px-4 py-3 dark:border-slate-800 sm:px-5">
      <div class="flex min-w-0 items-center gap-2">
        <h3 class="truncate text-sm font-bold text-gray-900 dark:text-slate-100">实时态势趋势</h3>
        <span class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full bg-primary/10 px-2 py-0.5 text-[10.5px] font-semibold text-primary dark:bg-primary/20 dark:text-primary-bright">
          近 24h 实时窗口
        </span>
      </div>

      <div
        class="inline-flex shrink-0 items-center gap-0.5 rounded-lg bg-slate-100 p-0.5 dark:bg-slate-800"
        role="tablist"
        aria-label="趋势视角切换"
      >
        <button
          v-for="tab in TABS"
          :key="tab.key"
          type="button"
          role="tab"
          :aria-selected="activeTab === tab.key"
          class="whitespace-nowrap rounded-md px-2.5 py-1 text-[11.5px] font-semibold transition-all"
          :class="
            activeTab === tab.key
              ? 'bg-white text-primary shadow-xs dark:bg-slate-900 dark:text-primary-bright'
              : 'text-gray-500 hover:text-gray-800 dark:text-slate-400 dark:hover:text-slate-200'
          "
          @click="activeTab = tab.key"
        >
          {{ tab.label }}
        </button>
      </div>
    </div>

    <div class="p-4 sm:p-5">
      <!-- 顶部摘要指标条 -->
      <div class="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-gray-500 tabular-nums dark:text-slate-400">
        <span v-if="activeTab !== 'latency'" class="inline-flex items-center gap-1.5">
          <span class="h-2 w-2 rounded-full bg-primary"></span>
          <span>总请求峰值</span>
          <strong class="font-semibold text-gray-900 dark:text-slate-100">{{ peakRequests.toLocaleString() }} 次/h</strong>
        </span>
        <span v-if="activeTab === 'requests'" class="inline-flex items-center gap-1.5">
          <span class="h-2 w-2 rounded-full bg-emerald-500"></span>
          <span>成功请求量</span>
        </span>
        <span v-if="activeTab !== 'requests'" class="inline-flex items-center gap-1.5">
          <span class="h-2 w-2 rounded-full bg-amber-500"></span>
          <span>耗时峰值</span>
          <strong
            class="font-semibold"
            :class="peakLatency > threshold ? 'text-amber-700 dark:text-amber-300' : 'text-gray-900 dark:text-slate-100'"
          >{{ peakLatency.toLocaleString() }}ms</strong>
          <span v-if="overThresholdHours.length" class="text-amber-700 dark:text-amber-300">
            （超阈：{{ overThresholdHours.slice(0, 3).join('、') }}{{ overThresholdHours.length > 3 ? '…' : '' }}）
          </span>
        </span>
      </div>

      <!-- Tab 2：复用执行耗时面板，完整保留阈值线、超阈高亮区与峰值标注 -->
      <LatencyTrendPanel
        v-if="activeTab === 'latency'"
        :points="latencyPoints"
        :threshold="threshold"
        :line-color="latencyLineColor"
        height-class="h-[220px] sm:h-[244px]"
      />

      <!-- Tab 1 / Tab 3：请求量趋势 / 双轴对照 -->
      <div v-else class="relative h-[220px] w-full sm:h-[244px]">
        <v-chart
          v-if="hasRequestOrDualData"
          class="h-full w-full"
          :option="activeTab === 'requests' ? requestChartOption : dualChartOption"
          autoresize
        />
        <div v-else class="absolute inset-0 flex items-center justify-center text-xs text-gray-400 dark:text-slate-500">
          暂无趋势数据
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import VChart from 'vue-echarts'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { LineChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  MarkLineComponent,
} from 'echarts/components'
import LatencyTrendPanel from './LatencyTrendPanel.vue'

use([
  CanvasRenderer,
  LineChart,
  GridComponent,
  TooltipComponent,
  MarkLineComponent,
])

export type TrendViewTab = 'requests' | 'latency' | 'dual'

const TABS: Array<{ key: TrendViewTab; label: string }> = [
  { key: 'requests', label: '请求量' },
  { key: 'latency', label: '执行耗时' },
  { key: 'dual', label: '双轴对照' },
]

const props = withDefaults(
  defineProps<{
    trends: Array<{ hour: string; total_calls: number; success_calls: number }>
    latencyPoints: Array<{ hour: string; avg_ms: number }>
    threshold?: number
    latencyLineColor?: string
  }>(),
  {
    threshold: 5000,
    latencyLineColor: '#d97706',
  },
)

const activeTab = ref<TrendViewTab>('requests')

const peakRequests = computed(() =>
  (props.trends || []).reduce((max, item) => Math.max(max, Number(item?.total_calls || 0)), 0),
)

const peakLatency = computed(() =>
  (props.latencyPoints || []).reduce((max, item) => Math.max(max, Number(item?.avg_ms || 0)), 0),
)

const overThresholdHours = computed(() =>
  (props.latencyPoints || [])
    .filter((item) => Number(item?.avg_ms || 0) > props.threshold)
    .map((item) => item.hour),
)

const hasRequestOrDualData = computed(() => {
  if (activeTab.value === 'requests') return (props.trends?.length ?? 0) > 0
  return (props.trends?.length ?? 0) > 0 || (props.latencyPoints?.length ?? 0) > 0
})

const requestChartOption = computed(() => {
  const list = props.trends || []
  const hours = list.map((item) => item.hour)

  return {
    animationDuration: 350,
    grid: { left: 6, right: 12, top: 14, bottom: 22, containLabel: true },
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(255,255,255,.96)',
      borderColor: '#e5e9f0',
      borderWidth: 1,
      textStyle: { fontSize: 11.5, color: '#334155' },
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: hours,
      axisLine: { lineStyle: { color: '#e5e9f0' } },
      axisTick: { show: false },
      axisLabel: {
        fontSize: 10,
        color: '#94a3b8',
        interval: Math.max(Math.floor(hours.length / 6) - 1, 0),
      },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      splitLine: { lineStyle: { type: 'dashed', color: '#edf2f7' } },
      axisLabel: { fontSize: 10, color: '#94a3b8' },
    },
    series: [
      {
        name: '总请求量',
        type: 'line',
        smooth: true,
        showSymbol: false,
        data: list.map((item) => Number(item.total_calls || 0)),
        lineStyle: { width: 2.2, color: '#1677ff' },
        itemStyle: { color: '#1677ff' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(22, 119, 255, 0.20)' },
              { offset: 1, color: 'rgba(22, 119, 255, 0.0)' },
            ],
          },
        },
      },
      {
        name: '成功请求量',
        type: 'line',
        smooth: true,
        showSymbol: false,
        data: list.map((item) => Number(item.success_calls || 0)),
        lineStyle: { width: 1.8, type: 'dashed', color: '#059669' },
        itemStyle: { color: '#059669' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(5, 150, 105, 0.12)' },
              { offset: 1, color: 'rgba(5, 150, 105, 0.0)' },
            ],
          },
        },
      },
    ],
  }
})

const dualChartOption = computed(() => {
  const reqList = props.trends || []
  const latList = props.latencyPoints || []
  const baseHours = reqList.length ? reqList.map((i) => i.hour) : latList.map((i) => i.hour)
  const latByHour = new Map(latList.map((item) => [item.hour, Number(item.avg_ms || 0)]))
  const reqByHour = new Map(reqList.map((item) => [item.hour, Number(item.total_calls || 0)]))

  return {
    animationDuration: 350,
    grid: { left: 6, right: 8, top: 16, bottom: 22, containLabel: true },
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(255,255,255,.96)',
      borderColor: '#e5e9f0',
      borderWidth: 1,
      textStyle: { fontSize: 11.5, color: '#334155' },
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: baseHours,
      axisLine: { lineStyle: { color: '#e5e9f0' } },
      axisTick: { show: false },
      axisLabel: {
        fontSize: 10,
        color: '#94a3b8',
        interval: Math.max(Math.floor(baseHours.length / 6) - 1, 0),
      },
    },
    yAxis: [
      {
        type: 'value',
        name: '请求',
        minInterval: 1,
        nameTextStyle: { fontSize: 10, color: '#94a3b8' },
        splitLine: { lineStyle: { type: 'dashed', color: '#edf2f7' } },
        axisLabel: { fontSize: 10, color: '#94a3b8' },
      },
      {
        type: 'value',
        name: '耗时',
        nameTextStyle: { fontSize: 10, color: '#94a3b8' },
        splitLine: { show: false },
        axisLabel: {
          fontSize: 10,
          color: '#94a3b8',
          formatter: (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(1)}s` : `${v}`),
        },
      },
    ],
    series: [
      {
        name: '总请求量',
        type: 'line',
        yAxisIndex: 0,
        smooth: true,
        showSymbol: false,
        data: baseHours.map((h) => reqByHour.get(h) ?? 0),
        lineStyle: { width: 2.2, color: '#1677ff' },
        itemStyle: { color: '#1677ff' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(22, 119, 255, 0.16)' },
              { offset: 1, color: 'rgba(22, 119, 255, 0.0)' },
            ],
          },
        },
      },
      {
        name: '平均耗时 (ms)',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        showSymbol: false,
        data: baseHours.map((h) => latByHour.get(h) ?? 0),
        lineStyle: { width: 2, type: 'dashed', color: props.latencyLineColor },
        itemStyle: { color: props.latencyLineColor },
        markLine: {
          silent: true,
          symbol: 'none',
          label: { show: false },
          lineStyle: { color: '#fca5a5', type: 'dashed', width: 1 },
          data: [{ yAxis: props.threshold }],
        },
      },
    ],
  }
})
</script>
