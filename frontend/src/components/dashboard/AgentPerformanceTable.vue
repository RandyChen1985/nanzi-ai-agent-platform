<template>
  <div>
    <!-- 桌面端：性能与 Token 合表，支持按调用量 / 耗时 / 成功率 / Token 排序 -->
    <div class="hidden overflow-x-auto md:block">
      <table class="w-full min-w-[540px] border-collapse">
        <thead>
          <tr class="border-b border-gray-100 dark:border-slate-800">
            <th class="pb-2.5 pr-3.5 text-left text-[11px] font-semibold text-gray-400 dark:text-slate-400">
              {{ nameHeader }}
            </th>
            <th class="pb-2.5 pr-3.5 text-right text-[11px] font-semibold text-gray-400 dark:text-slate-400">
              <button
                type="button"
                class="inline-flex items-center gap-1 whitespace-nowrap transition-colors hover:text-primary"
                :class="sortKey === 'calls' ? 'text-primary dark:text-primary-bright' : ''"
                @click="toggleSort('calls')"
              >
                <span>调用量</span>
                <span>{{ sortMark('calls') }}</span>
              </button>
            </th>
            <th class="pb-2.5 pr-3.5 text-right text-[11px] font-semibold text-gray-400 dark:text-slate-400">
              <button
                type="button"
                class="inline-flex items-center gap-1 whitespace-nowrap transition-colors hover:text-primary"
                :class="sortKey === 'avgLatency' ? 'text-primary dark:text-primary-bright' : ''"
                @click="toggleSort('avgLatency')"
              >
                <span>平均耗时</span>
                <span>{{ sortMark('avgLatency') }}</span>
              </button>
            </th>
            <th class="pb-2.5 pr-3.5 text-right text-[11px] font-semibold text-gray-400 dark:text-slate-400">
              <button
                type="button"
                class="inline-flex items-center gap-1 whitespace-nowrap transition-colors hover:text-primary"
                :class="sortKey === 'successRate' ? 'text-primary dark:text-primary-bright' : ''"
                @click="toggleSort('successRate')"
              >
                <span>成功率</span>
                <span>{{ sortMark('successRate') }}</span>
              </button>
            </th>
            <th class="pb-2.5 text-right text-[11px] font-semibold text-gray-400 dark:text-slate-400">
              <button
                type="button"
                class="inline-flex items-center gap-1 whitespace-nowrap transition-colors hover:text-primary"
                :class="sortKey === 'tokens' ? 'text-primary dark:text-primary-bright' : ''"
                @click="toggleSort('tokens')"
              >
                <span>Token 消耗</span>
                <span>{{ sortMark('tokens') }}</span>
              </button>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in sortedRows"
            :key="row.key"
            class="cursor-pointer border-b border-gray-50 transition-colors last:border-b-0 hover:bg-slate-50/80 dark:border-slate-800/80 dark:hover:bg-slate-800/50"
            @click="emit('select', row)"
          >
            <td class="py-2.5 pr-3.5">
              <div class="flex min-w-0 items-center gap-2.5">
                <span class="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-primary/10 text-xs font-bold text-primary dark:bg-primary/20 dark:text-primary-bright">
                  {{ row.initial }}
                </span>
                <div class="min-w-0">
                  <div class="truncate text-[12.5px] font-semibold text-gray-800 dark:text-slate-100" :title="row.name">
                    {{ row.name }}
                  </div>
                  <div v-if="row.version" class="truncate font-mono text-[10.5px] text-gray-400 dark:text-slate-400">
                    {{ row.version }}
                  </div>
                </div>
              </div>
            </td>
            <td class="py-2.5 pr-3.5 text-right text-[12.5px] font-semibold text-gray-800 tabular-nums dark:text-slate-100">
              {{ row.calls.toLocaleString() }}
            </td>
            <td
              class="py-2.5 pr-3.5 text-right text-[12.5px] tabular-nums"
              :class="row.avgLatency > 5000 ? 'font-semibold text-amber-700 dark:text-amber-300' : 'text-gray-500 dark:text-slate-400'"
            >
              {{ formatMs(row.avgLatency) }}
            </td>
            <td class="py-2.5 pr-3.5 text-right">
              <span
                class="inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums"
                :class="rateClass(row.successRate, row.calls)"
              >
                {{ row.calls > 0 ? `${row.successRate.toFixed(1)}%` : '—' }}
              </span>
            </td>
            <td class="py-2.5 text-right">
              <div
                class="flex items-center justify-end gap-2.5"
                :title="row.tokens > 0 ? `输入 ${formatTokenCompact(row.promptTokens)} / 输出 ${formatTokenCompact(row.completionTokens)}` : '无 Token 记录'"
              >
                <div class="h-1.5 w-24 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                  <div
                    class="h-full rounded-full bg-gradient-to-r from-primary/40 to-primary transition-all duration-300"
                    :style="{ width: `${row.tokenPercent}%` }"
                  ></div>
                </div>
                <span class="min-w-[48px] text-right text-[12px] font-semibold text-gray-800 tabular-nums dark:text-slate-100">
                  {{ row.tokens > 0 ? formatTokenCompact(row.tokens) : '0' }}
                </span>
              </div>
            </td>
          </tr>
          <tr v-if="!sortedRows.length">
            <td colspan="5" class="py-8 text-center text-xs text-gray-400 dark:text-slate-500">
              暂无智能体调用数据
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 移动端：紧凑卡片视图，避免横向滚动条 -->
    <div class="flex flex-col gap-2.5 md:hidden">
      <button
        v-for="row in sortedRows"
        :key="row.key"
        type="button"
        class="flex w-full flex-col gap-2 rounded-xl border border-gray-100 bg-slate-50/70 p-3 text-left transition-colors active:bg-slate-100 dark:border-slate-800 dark:bg-slate-800/40"
        @click="emit('select', row)"
      >
        <div class="flex items-center justify-between gap-2">
          <div class="min-w-0">
            <div class="truncate text-[13px] font-semibold text-gray-900 dark:text-slate-100">{{ row.name }}</div>
            <div v-if="row.version" class="truncate font-mono text-[10.5px] text-gray-400 dark:text-slate-400">{{ row.version }}</div>
          </div>
          <span
            class="inline-flex shrink-0 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums"
            :class="rateClass(row.successRate, row.calls)"
          >
            {{ row.calls > 0 ? `${row.successRate.toFixed(1)}%` : '—' }}
          </span>
        </div>
        <div class="grid grid-cols-3 gap-2 text-[11px] text-gray-400 tabular-nums dark:text-slate-400">
          <div>
            <div>调用量</div>
            <div class="mt-0.5 text-[13px] font-semibold text-gray-800 dark:text-slate-100">{{ row.calls.toLocaleString() }}</div>
          </div>
          <div>
            <div>平均耗时</div>
            <div class="mt-0.5 text-[13px] font-semibold text-gray-800 dark:text-slate-100">{{ formatMs(row.avgLatency) }}</div>
          </div>
          <div>
            <div>Token</div>
            <div class="mt-0.5 text-[13px] font-semibold text-gray-800 dark:text-slate-100">{{ row.tokens > 0 ? formatTokenCompact(row.tokens) : '0' }}</div>
          </div>
        </div>
      </button>
      <div v-if="!sortedRows.length" class="py-8 text-center text-xs text-gray-400 dark:text-slate-500">
        暂无智能体调用数据
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { formatTokenCompact } from '@/utils/tokenFormat'

export interface AgentPerformanceRow {
  agentId?: string
  name: string
  version?: string
  calls: number
  avgLatency: number
  successRate: number
  tokens?: number
  promptTokens?: number
  completionTokens?: number
}

type SortKey = 'calls' | 'avgLatency' | 'successRate' | 'tokens'

/**
 * 智能体效能与 Token 合并宽表：
 * 把原本左右拆开的「性能排行」和「Token 消耗分布」合成一张可排序宽表，
 * 既方便对照「耗时 vs 成本」，又在移动端自动降级为紧凑卡片列表。
 */
const props = withDefaults(
  defineProps<{
    rows: AgentPerformanceRow[]
    nameHeader?: string
  }>(),
  { rows: () => [], nameHeader: '智能体' },
)

const emit = defineEmits<{
  (e: 'select', row: AgentPerformanceRow): void
}>()

const sortKey = ref<SortKey>('calls')
const sortDir = ref<'desc' | 'asc'>('desc')

const toggleSort = (key: SortKey) => {
  if (sortKey.value === key) {
    sortDir.value = sortDir.value === 'desc' ? 'asc' : 'desc'
  } else {
    sortKey.value = key
    sortDir.value = 'desc'
  }
}

const sortMark = (key: SortKey) => {
  if (sortKey.value !== key) return '↕'
  return sortDir.value === 'desc' ? '↓' : '↑'
}

const maxTokens = computed(() =>
  Math.max(...(props.rows || []).map((row) => Number(row.tokens || 0)), 0),
)

const sortedRows = computed(() => {
  const list = (props.rows || []).map((row, idx) => {
    const tokens = Number(row.tokens || 0)
    return {
      ...row,
      key: `${row.agentId || row.name}-${row.version || idx}`,
      initial: Array.from(row.name || 'A')[0]?.toUpperCase() || 'A',
      calls: Number(row.calls || 0),
      avgLatency: Number(row.avgLatency || 0),
      successRate: Number(row.successRate || 0),
      tokens,
      promptTokens: Number(row.promptTokens || 0),
      completionTokens: Number(row.completionTokens || 0),
      tokenPercent: maxTokens.value > 0 ? Math.max((tokens / maxTokens.value) * 100, tokens > 0 ? 4 : 0) : 0,
    }
  })

  return list.sort((a, b) => {
    const diff = a[sortKey.value] - b[sortKey.value]
    return sortDir.value === 'desc' ? -diff : diff
  })
})

const formatMs = (ms: number) => `${Math.round(ms || 0).toLocaleString()}ms`

const rateClass = (rate: number, calls: number) => {
  if (!calls) return 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
  if (rate < 95) return 'bg-red-50 text-red-700 dark:bg-red-500/15 dark:text-red-300'
  if (rate < 99) return 'bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300'
  return 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
}
</script>
