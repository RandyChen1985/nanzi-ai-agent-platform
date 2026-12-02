<script setup lang="ts">
/**
 * 「我的 MCP」调用概览。
 *
 * 全平台审计只对管理员开放（里面混着别人的调用明细），但服务属主应该能看到
 * 自己的服务被调了多少次、成功率如何、哪个工具最热门。这个卡片只请求
 * `/mcp/outbound-summary/mine`，后端按 `user_id = 自己` 聚合，不含他人明细。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import axios from '@/utils/axios'

interface SummaryMetrics {
  total_calls: number
  success_calls: number
  failed_calls: number
  success_rate: number
  avg_latency_ms: number
}

interface SummaryServer {
  server_id: string
  server_name: string
  total_calls: number
  failed_calls: number
}

interface SummaryTool {
  tool_name: string
  total_calls: number
}

interface SummaryDaily {
  date: string
  total_calls: number
}

interface SummaryPayload {
  range: string
  summary: SummaryMetrics
  servers: SummaryServer[]
  tools: SummaryTool[]
  daily: SummaryDaily[]
}

const RANGES = [
  { value: '24h', label: '近 24 小时' },
  { value: '7d', label: '近 7 天' },
  { value: '30d', label: '近 30 天' },
]

const range = ref('7d')
const expanded = ref(false)
/** 整卡折叠：移动端这块能占掉半屏，收起来只留标题行和区间切换 */
const collapsed = ref(false)
/** 用户手动展开/收起过就停止跟随断点，否则转屏会把他刚展开的卡片又收回去 */
const collapsedTouched = ref(false)
const setCollapsed = (next: boolean) => {
  collapsedTouched.value = true
  collapsed.value = next
}
const toggleCollapsed = () => setCollapsed(!collapsed.value)
const loading = ref(false)
const data = ref<SummaryPayload | null>(null)

const summary = computed<SummaryMetrics | null>(() => data.value?.summary ?? null)
const hasCalls = computed(() => (summary.value?.total_calls || 0) > 0)
const maxDaily = computed(() =>
  Math.max(1, ...(data.value?.daily || []).map((item) => item.total_calls)),
)
const failedTone = computed(() =>
  (summary.value?.failed_calls || 0) > 0
    ? 'text-rose-600 dark:text-rose-400'
    : 'text-gray-800 dark:text-gray-100',
)

async function load() {
  loading.value = true
  try {
    const response = await axios.get('/api/portal/mcp/outbound-summary/mine', {
      params: { range: range.value },
    })
    data.value = response.data?.data || response.data || null
  } catch (error) {
    // 概览是附加信息，取不到不影响主列表使用，静默降级
    console.warn('[MCP] 加载调用概览失败', error)
    data.value = null
  } finally {
    loading.value = false
  }
}

const activeRangeLabel = computed(
  () => RANGES.find((item) => item.value === range.value)?.label || '近 7 天',
)

watch(range, load)

let phoneMediaQuery: MediaQueryList | null = null
const handlePhoneBreakpoint = (event: MediaQueryListEvent) => {
  // 只在用户没手动改过时跟随断点：手机横屏 / 桌面窄窗口拉到 768 以上都要自动回到展开态，
  // 否则窄屏会一直停在「单行摘要」（首屏吃满的问题没解决），宽屏又反过来卡在折叠态。
  if (collapsedTouched.value) return
  collapsed.value = event.matches
}

onMounted(() => {
  // 移动端默认收成 1 行摘要条，把首屏高度还给 MCP 服务列表；桌面端维持展开
  if (typeof window !== 'undefined' && window.matchMedia?.('(max-width: 767px)').matches) {
    collapsed.value = true
  }
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    phoneMediaQuery = window.matchMedia('(max-width: 767px)')
    phoneMediaQuery.addEventListener?.('change', handlePhoneBreakpoint)
  }
  void load()
})

onUnmounted(() => {
  phoneMediaQuery?.removeEventListener?.('change', handlePhoneBreakpoint)
})

defineExpose({ reload: load })
</script>

<template>
  <section
    class="rounded-xl border border-gray-100 bg-white px-3 py-2 shadow-sm dark:border-gray-800 dark:bg-gray-900 md:px-4 md:py-3"
  >
    <div class="flex flex-wrap items-center gap-x-2.5 gap-y-2 md:gap-x-4">
      <span class="text-xs font-semibold text-gray-700 dark:text-gray-200">
        <span :class="collapsed ? 'hidden md:inline' : ''">调用概览</span>
        <span v-if="collapsed" class="md:hidden">{{ activeRangeLabel }}</span>
      </span>

      <div
        class="items-center gap-1 rounded-lg bg-gray-100 p-0.5 dark:bg-gray-800"
        :class="collapsed ? 'hidden md:flex' : 'flex'"
      >
        <button
          v-for="item in RANGES"
          :key="item.value"
          type="button"
          class="rounded-md px-2 py-0.5 text-[11px] transition-colors"
          :class="range === item.value
            ? 'bg-white font-medium text-emerald-700 shadow-sm dark:bg-gray-700 dark:text-emerald-300'
            : 'text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'"
          @click="range = item.value"
        >
          {{ item.label }}
        </button>
      </div>

      <!-- 收起后只留这一句：整块收起来却连一个数字都不给，等于把信息全藏了 -->
      <span
        v-if="collapsed"
        class="min-w-0 cursor-pointer truncate text-[11px] text-gray-500 dark:text-gray-400"
        @click="setCollapsed(false)"
      >
        调用
        <strong class="ml-0.5 tabular-nums text-gray-800 dark:text-gray-100">{{ summary?.total_calls ?? 0 }}</strong>
        次 · 成功率
        <strong class="ml-0.5 tabular-nums text-emerald-600 dark:text-emerald-400">{{ summary?.success_rate != null ? `${summary.success_rate}%` : '—' }}</strong>
        <template v-if="(summary?.failed_calls || 0) > 0">
          · 失败
          <strong class="ml-0.5 tabular-nums text-rose-600 dark:text-rose-400">{{ summary?.failed_calls }}</strong>
        </template>
      </span>

      <div
        v-if="!collapsed"
        class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-gray-500 dark:text-gray-400"
      >
        <span>
          调用
          <strong class="ml-0.5 text-sm font-bold tabular-nums text-gray-800 dark:text-gray-100">
            {{ summary?.total_calls ?? 0 }}
          </strong>
          次
        </span>
        <span>
          成功率
          <strong class="ml-0.5 text-sm font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
            {{ summary?.success_rate != null ? `${summary.success_rate}%` : '—' }}
          </strong>
        </span>
        <span>
          失败
          <strong class="ml-0.5 text-sm font-bold tabular-nums" :class="failedTone">
            {{ summary?.failed_calls ?? 0 }}
          </strong>
          次
        </span>
        <span>
          平均耗时
          <strong class="ml-0.5 text-sm font-bold tabular-nums text-gray-800 dark:text-gray-100">
            {{ summary?.avg_latency_ms ?? 0 }}
          </strong>
          ms
        </span>
      </div>

      <button
        v-if="hasCalls && !collapsed"
        type="button"
        class="flex items-center gap-1 text-[11px] text-gray-400 transition-colors hover:text-emerald-600 dark:text-gray-500 dark:hover:text-emerald-400"
        @click="expanded = !expanded"
      >
        {{ expanded ? '收起' : '明细' }}
        <svg
          class="h-3 w-3 transition-transform"
          :class="expanded ? 'rotate-180' : ''"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      <!-- 整卡折叠：与「明细」区分开，一个收整块、一个展开明细 -->
      <button
        type="button"
        class="ml-auto flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-gray-400 transition-colors hover:bg-gray-50 hover:text-gray-700 dark:text-gray-500 dark:hover:bg-white/5 dark:hover:text-gray-200"
        :aria-expanded="!collapsed"
        :title="collapsed ? '展开调用概览' : '收起调用概览'"
        @click="toggleCollapsed"
      >
        <span class="hidden sm:inline">{{ collapsed ? '展开' : '收起' }}</span>
        <svg
          class="h-3.5 w-3.5 transition-transform"
          :class="collapsed ? 'rotate-180' : ''"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 15l7-7 7 7" />
        </svg>
      </button>
    </div>

    <p v-if="!hasCalls && !loading && !collapsed" class="mt-1.5 text-[11px] text-gray-400 dark:text-gray-500">
      这段时间内还没有调用记录。挂载到智能体后，这里的调用量、成功率和热门工具会自动统计。
    </p>

    <div v-if="expanded && hasCalls && !collapsed" class="mt-3 grid gap-3 border-t border-gray-100 pt-3 dark:border-gray-800 md:grid-cols-3">
      <div class="min-w-0">
        <p class="mb-1.5 text-[11px] font-medium text-gray-500 dark:text-gray-400">调用最多的服务</p>
        <ul class="space-y-1">
          <li
            v-for="item in data?.servers || []"
            :key="item.server_id"
            class="flex items-center justify-between gap-2 text-[11px] text-gray-600 dark:text-gray-300"
          >
            <span class="truncate font-mono">{{ item.server_name }}</span>
            <span class="shrink-0 tabular-nums">
              {{ item.total_calls }}
              <span v-if="item.failed_calls" class="text-rose-500">/ 失败 {{ item.failed_calls }}</span>
            </span>
          </li>
        </ul>
      </div>

      <div class="min-w-0">
        <p class="mb-1.5 text-[11px] font-medium text-gray-500 dark:text-gray-400">热门工具</p>
        <ul class="space-y-1">
          <li
            v-for="item in data?.tools || []"
            :key="item.tool_name"
            class="flex items-center justify-between gap-2 text-[11px] text-gray-600 dark:text-gray-300"
          >
            <span class="truncate font-mono">{{ item.tool_name }}</span>
            <span class="shrink-0 tabular-nums">{{ item.total_calls }}</span>
          </li>
        </ul>
      </div>

      <div class="min-w-0">
        <p class="mb-1.5 text-[11px] font-medium text-gray-500 dark:text-gray-400">每日调用量</p>
        <div class="flex h-16 items-end gap-1">
          <div
            v-for="item in data?.daily || []"
            :key="item.date"
            class="flex-1 rounded-t bg-emerald-200 transition-colors hover:bg-emerald-400 dark:bg-emerald-900/60 dark:hover:bg-emerald-600"
            :style="{ height: `${Math.max(6, (item.total_calls / maxDaily) * 100)}%` }"
            :title="`${item.date}：${item.total_calls} 次`"
          ></div>
        </div>
      </div>
    </div>
  </section>
</template>
