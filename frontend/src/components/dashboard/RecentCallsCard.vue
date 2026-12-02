<template>
  <div class="overflow-hidden rounded-2xl border border-[#e5e9f0] bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 px-4 py-3 dark:border-slate-800 sm:px-5">
      <div class="flex min-w-0 items-center gap-2">
        <h3 class="truncate text-sm font-bold text-gray-900 dark:text-slate-100">
          {{ title || '最近接口调用' }}
        </h3>
        <span class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full bg-primary/10 px-2 py-0.5 text-[10.5px] font-semibold text-primary dark:bg-primary/20 dark:text-primary-bright">
          实时最新
        </span>
      </div>

      <div
        class="inline-flex shrink-0 items-center gap-0.5 rounded-lg bg-slate-100 p-0.5 dark:bg-slate-800"
        role="tablist"
        aria-label="调用过滤"
      >
        <button
          type="button"
          class="whitespace-nowrap rounded-md px-2.5 py-1 text-[11px] font-semibold transition-all"
          :class="
            filterMode === 'all'
              ? 'bg-white text-primary shadow-xs dark:bg-slate-900 dark:text-primary-bright'
              : 'text-gray-500 hover:text-gray-800 dark:text-slate-400 dark:hover:text-slate-200'
          "
          @click="filterMode = 'all'"
        >
          全部
        </button>
        <button
          type="button"
          class="whitespace-nowrap rounded-md px-2.5 py-1 text-[11px] font-semibold transition-all"
          :class="
            filterMode === 'error'
              ? 'bg-white text-red-600 shadow-xs dark:bg-slate-900 dark:text-red-400'
              : 'text-gray-500 hover:text-gray-800 dark:text-slate-400 dark:hover:text-slate-200'
          "
          @click="filterMode = 'error'"
        >
          仅异常
        </button>
      </div>
    </div>

    <div class="px-4 py-2 sm:px-5">
      <div v-if="displayedCalls.length > 0" class="divide-y divide-gray-50 dark:divide-slate-800/80">
        <div
          v-for="call in displayedCalls"
          :key="call.id"
          class="flex items-center gap-2 py-2.5 text-xs"
        >
          <span
            class="inline-flex shrink-0 items-center rounded-md px-1.5 py-0.5 text-[11px] font-bold tabular-nums"
            :class="statusClass(call.status_code)"
          >
            {{ call.status_code }}
          </span>
          <span
            v-if="call.method"
            class="hidden shrink-0 items-center rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10.5px] font-semibold text-gray-600 dark:bg-slate-800 dark:text-slate-300 sm:inline-flex"
          >
            {{ call.method }}
          </span>
          <span
            class="min-w-0 flex-1 truncate font-mono text-[12px] text-gray-700 dark:text-slate-200"
            :title="call.endpoint"
          >
            {{ call.endpoint }}
          </span>
          <span
            v-if="call.process_time_ms !== undefined && call.process_time_ms !== null"
            class="shrink-0 whitespace-nowrap text-[11.5px] tabular-nums"
            :class="Number(call.process_time_ms) > 3000 ? 'font-semibold text-amber-700 dark:text-amber-300' : 'text-gray-500 dark:text-slate-400'"
          >
            {{ Math.round(Number(call.process_time_ms)).toLocaleString() }}ms
          </span>
          <span class="hidden shrink-0 whitespace-nowrap text-[11px] text-gray-400 tabular-nums dark:text-slate-400 sm:inline">
            {{ formatDate(call.created_at) }}
          </span>
        </div>
      </div>

      <div v-else class="py-10 text-center text-xs text-gray-400 dark:text-slate-500">
        <p>{{ filterMode === 'error' ? '最近记录中暂无异常调用' : '暂无调用记录' }}</p>
        <p v-if="mode === 'detailed' && filterMode === 'all'" class="mt-1 text-[11px] text-gray-400 dark:text-slate-500">
          开始使用 API 后，这里会显示最近的调用记录
        </p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { formatDate } from '../../utils/date'

const props = defineProps<{
  title?: string
  calls: Array<any>
  mode?: 'compact' | 'detailed'
}>()

const filterMode = ref<'all' | 'error'>('all')

const displayedCalls = computed(() => {
  const list = props.calls || []
  const filtered = filterMode.value === 'error'
    ? list.filter((item) => Number(item?.status_code || 0) >= 400)
    : list
  return props.mode === 'compact' ? filtered.slice(0, 6) : filtered.slice(0, 10)
})

const statusClass = (code: number) => {
  const status = Number(code || 0)
  if (status >= 400) return 'bg-red-50 text-red-700 dark:bg-red-500/15 dark:text-red-300'
  if (status >= 300) return 'bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300'
  return 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
}
</script>
