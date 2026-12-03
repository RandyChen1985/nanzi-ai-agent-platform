<template>
  <div class="flex flex-col gap-2.5">
    <div
      v-for="row in rows"
      :key="row.name"
      class="grid grid-cols-[minmax(0,1fr)_46px] items-center gap-2.5"
    >
      <div class="flex min-w-0 flex-col gap-1">
        <div class="flex items-baseline justify-between gap-2">
          <span
            class="truncate font-mono text-[12px] text-gray-700 dark:text-slate-200"
            :title="row.name"
          >{{ row.name }}</span>
          <span class="shrink-0 text-[12px] font-semibold text-gray-700 tabular-nums dark:text-slate-200">{{ row.count }}</span>
        </div>
        <div class="h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
          <div class="h-full rounded-full transition-all duration-300" :style="{ width: `${row.percent}%`, background: row.color }"></div>
        </div>
      </div>
      <div class="text-right text-[11px] text-gray-400 tabular-nums dark:text-slate-400">{{ row.percentText }}</div>
    </div>

    <div v-if="!rows.length" class="py-8 text-center text-[11.5px] text-gray-400 dark:text-slate-500">
      暂无调用数据
    </div>

    <slot name="footer"></slot>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'

/**
 * 工具/智能体调用排行。
 *
 * 条形长度按**占总量比例**计算，与右侧百分比同源；不要改成按最大值归一化，
 * 那样条最长的一项与 100% 对不上，读起来像两套数字。
 */
const props = withDefaults(
  defineProps<{
    items: Array<{ name: string; value: number }>
    /** 最多展示多少项，其余聚合成一行 */
    limit?: number
    /** 总量；缺省时用 items 求和 */
    total?: number
  }>(),
  { limit: 6 },
)

const PALETTE = [
  'linear-gradient(90deg,#1677ff,#4096ff)',
  'linear-gradient(90deg,#059669,#34d399)',
  'linear-gradient(90deg,#d97706,#fbbf24)',
  'linear-gradient(90deg,#dc2626,#f87171)',
  'linear-gradient(90deg,#7c3aed,#a78bfa)',
  'linear-gradient(90deg,#0891b2,#22d3ee)',
]
const REST_COLOR = '#94a3b8'

const totalCount = computed(
  () =>
    props.total ??
    props.items.reduce((sum, item) => sum + (Number(item.value) || 0), 0),
)

const rows = computed(() => {
  const out: Array<{
    name: string
    count: number
    percent: number
    percentText: string
    color: string
  }> = []

  if (!props.items?.length) return out

  const sorted = [...props.items].sort(
    (a, b) => (Number(b.value) || 0) - (Number(a.value) || 0),
  )

  const head = sorted.slice(0, props.limit)
  const rest = sorted.slice(props.limit)
  const restSum = rest.reduce((sum, item) => sum + (Number(item.value) || 0), 0)

  const push = (name: string, count: number, color: string) => {
    const percent = totalCount.value > 0 ? (count / totalCount.value) * 100 : 0
    out.push({
      name,
      count,
      percent: Math.max(percent, 0),
      percentText: `${percent.toFixed(1)}%`,
      color,
    })
  }

  head.forEach((item, index) => {
    push(item.name, Number(item.value) || 0, PALETTE[index % PALETTE.length]!)
  })

  if (rest.length) {
    // 聚合行的名字取前三个代表项，让用户知道「其余」里有什么
    const preview = rest.slice(0, 3).map((item) => item.name).join('、')
    push(`其余 ${rest.length} 项：${preview}`, restSum, REST_COLOR)
  }

  return out
})
</script>
