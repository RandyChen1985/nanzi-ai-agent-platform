<template>
  <div
    class="metric-hero relative flex min-w-0 flex-col justify-between gap-2.5 overflow-hidden rounded-[14px] border border-[#dce8fc] bg-gradient-to-br from-[#f5f9ff] to-white px-4 py-3.5 pl-[18px] shadow-sm dark:border-blue-500/30 dark:from-[#132038] dark:to-[#111827]"
  >
    <!-- 顶行独占整宽：标题 + 状态胶囊绝不折行挤压 -->
    <div class="flex min-w-0 items-center justify-between gap-2">
      <span class="truncate whitespace-nowrap text-xs font-semibold text-gray-500 dark:text-slate-400">
        {{ label }}
      </span>
      <span
        class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold"
        :class="statusBadgeClass"
      >
        {{ statusLabel }}
      </span>
    </div>

    <!-- 中行主数值与统计：左右分列不换行 -->
    <div class="flex min-w-0 items-end justify-between gap-2.5">
      <div class="shrink-0 whitespace-nowrap text-[32px] font-bold leading-none tracking-tight text-gray-900 tabular-nums dark:text-slate-100 sm:text-[34px]">
        {{ value }}<span v-if="unit" class="ml-0.5 text-[15px] font-semibold tracking-normal text-gray-500 dark:text-slate-400">{{ unit }}</span>
      </div>
      <div class="shrink-0 whitespace-nowrap text-right text-[11.5px] leading-relaxed text-gray-400 dark:text-slate-400">
        <template v-if="total !== undefined">
          <strong class="font-semibold text-gray-700 tabular-nums dark:text-slate-200">{{ formattedSuccess }}</strong>
          <span> / </span>
          <strong class="font-semibold text-gray-700 tabular-nums dark:text-slate-200">{{ formattedTotal }}</strong>
          <span> 成功</span>
        </template>
        <div v-if="avgLatencyMs !== undefined">
          <span>接口均耗 </span>
          <strong class="font-semibold text-gray-700 tabular-nums dark:text-slate-200">{{ formattedAvgLatency }}ms</strong>
        </div>
        <div v-else-if="failed !== undefined">
          <span class="font-semibold tabular-nums" :class="failedToneClass">
            {{ formattedFailed }}
          </span>
          <span> 次失败</span>
        </div>
        <div v-if="note">{{ note }}</div>
      </div>
    </div>

    <!-- 底行健康进度条：提供双健康条（接口可用率 + 工具成功率），吸纳原重复的「核心指标」卡片 -->
    <div
      v-if="secondaryPercent !== undefined"
      class="grid grid-cols-2 gap-3 border-t border-dashed border-gray-200/80 pt-2 dark:border-slate-700/80"
    >
      <div class="flex min-w-0 flex-col gap-1">
        <div class="flex items-baseline justify-between gap-1.5 whitespace-nowrap text-[11px] text-gray-500 dark:text-slate-400">
          <span class="truncate">{{ primaryBarLabel }}</span>
          <b class="shrink-0 font-semibold text-gray-800 tabular-nums dark:text-slate-200">{{ clampedPercent.toFixed(2) }}%</b>
        </div>
        <div class="h-[5px] overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
          <span class="block h-full rounded-full transition-all duration-300" :class="barClass" :style="{ width: `${clampedPercent}%` }"></span>
        </div>
      </div>

      <div class="flex min-w-0 flex-col gap-1" :title="secondaryTitle">
        <div class="flex items-baseline justify-between gap-1.5 whitespace-nowrap text-[11px] text-gray-500 dark:text-slate-400">
          <span class="truncate">{{ secondaryBarLabel }}</span>
          <b class="shrink-0 font-semibold text-gray-800 tabular-nums dark:text-slate-200">{{ clampedSecondaryPercent.toFixed(1) }}%</b>
        </div>
        <div class="h-[5px] overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
          <span class="block h-full rounded-full transition-all duration-300" :class="secondaryBarClass" :style="{ width: `${clampedSecondaryPercent}%` }"></span>
        </div>
      </div>
    </div>
    <div v-else class="h-[5px] overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
      <span class="block h-full rounded-full transition-all duration-300" :class="barClass" :style="{ width: `${clampedPercent}%` }"></span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'

/**
 * 概览页「主角健康卡」：
 *
 * 1. 顶行独占整宽放「标题 + 状态胶囊」，彻底避免窄屏/中屏下标题折行或胶囊被挤成竖排；
 * 2. 底行内置双健康条（接口可用率 + 工具成功率），把原来重复的「核心指标」卡片价值
 *    直接收拢进首屏决策单元；
 * 3. 完整支持浅色与暗色主题。
 */
const props = withDefaults(
  defineProps<{
    label: string
    value: string | number
    unit?: string
    /** 主百分比指标（0–100） */
    percent?: number
    total?: number
    success?: number
    failed?: number
    /** 接口平均响应耗时（ms） */
    avgLatencyMs?: number
    /** 低于该百分比时状态转关注；默认 99 */
    warnBelow?: number
    /** 补充说明 */
    note?: string
    /** 双健康条左条标签 */
    primaryBarLabel?: string
    /** 双健康条右条标签（如工具成功率） */
    secondaryBarLabel?: string
    /** 双健康条右条百分比（传值即启用双健康条） */
    secondaryPercent?: number
    /** 右条低于该百分比时转红告警；默认 95 */
    secondaryDangerBelow?: number
    /** 右条悬停提示（如工具总调用次数） */
    secondaryTitle?: string
  }>(),
  {
    warnBelow: 99,
    primaryBarLabel: '接口可用率',
    secondaryBarLabel: '工具成功率',
    secondaryDangerBelow: 95,
  },
)

const clamp = (n: number, min: number, max: number) => Math.min(max, Math.max(min, n))

const clampedPercent = computed(() => clamp(props.percent ?? 0, 0, 100))
const clampedSecondaryPercent = computed(() => clamp(props.secondaryPercent ?? 0, 0, 100))
const isWarn = computed(() => {
  // 无调用时不算告警，避免刚开服或零流量区间亮黄灯
  if (props.total !== undefined && props.total === 0) return false
  return (props.percent ?? 0) < props.warnBelow
})

const statusLabel = computed(() => {
  if (props.total !== undefined && props.total === 0) return '暂无请求'
  return isWarn.value ? '需要关注' : '运行健康'
})

const statusBadgeClass = computed(() => {
  if (props.total !== undefined && props.total === 0) {
    return 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
  }
  return isWarn.value
    ? 'bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300'
    : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
})

const barClass = computed(() =>
  isWarn.value
    ? 'bg-gradient-to-r from-amber-400 to-amber-500'
    : 'bg-gradient-to-r from-emerald-500 to-emerald-400',
)

const secondaryBarClass = computed(() =>
  clampedSecondaryPercent.value < props.secondaryDangerBelow
    ? 'bg-gradient-to-r from-red-500 to-rose-400'
    : 'bg-gradient-to-r from-primary to-blue-400',
)

const failedToneClass = computed(() =>
  (props.failed ?? 0) > 0
    ? 'text-amber-700 dark:text-amber-300'
    : 'text-gray-600 dark:text-slate-300',
)

const formattedTotal = computed(() => (props.total ?? 0).toLocaleString())
const formattedSuccess = computed(() => (props.success ?? 0).toLocaleString())
const formattedFailed = computed(() => (props.failed ?? 0).toLocaleString())
const formattedAvgLatency = computed(() => Math.round(props.avgLatencyMs ?? 0).toLocaleString())
</script>

<style scoped>
.metric-hero::before {
  content: "";
  position: absolute;
  left: 0;
  top: 13px;
  bottom: 13px;
  width: 3.5px;
  border-radius: 0 3px 3px 0;
  background: #1677ff;
}
</style>
