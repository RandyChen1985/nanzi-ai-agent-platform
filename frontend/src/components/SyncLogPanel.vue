<template>
  <div class="space-y-3">
    <!-- 筛选 -->
    <div class="flex flex-wrap items-center gap-2">
      <select v-model="filters.trigger" class="rounded-lg border border-gray-300 px-2 py-1 text-[11.5px] outline-none focus:border-primary" @change="reload">
        <option value="">全部触发方式</option>
        <option value="schedule">定时</option>
        <option value="manual">手动</option>
      </select>
      <select v-model="filters.onlyFailed" class="rounded-lg border border-gray-300 px-2 py-1 text-[11.5px] outline-none focus:border-primary" @change="reload">
        <option value="">全部结果</option>
        <option value="1">只看有失败</option>
      </select>
      <select v-model="filters.days" class="rounded-lg border border-gray-300 px-2 py-1 text-[11.5px] outline-none focus:border-primary" @change="reload">
        <option value="">全部时间</option>
        <option value="1">今天</option>
        <option value="7">近 7 天</option>
        <option value="30">近 30 天</option>
      </select>
      <button
        type="button"
        class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-[11.5px] text-gray-600 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="loading"
        @click="reload"
      >
        {{ loading ? '加载中…' : '刷新' }}
      </button>
      <span class="ml-auto text-[11px] text-gray-400">
        保留 {{ retentionDays }} 天<template v-if="total > 0"> · 共 {{ total }} 条</template>
      </span>
    </div>

    <!-- 错误 -->
    <div v-if="error" class="rounded-lg border-l-[3px] border-rose-400 bg-rose-50 px-3 py-2 text-[11.5px] text-rose-700">
      {{ error }}
    </div>

    <!-- 空状态 -->
    <div v-else-if="!loading && items.length === 0" class="rounded-xl border border-dashed border-gray-300 px-4 py-8 text-center">
      <p class="text-[13px] text-gray-500">还没有同步记录</p>
      <p class="mt-1 text-[11.5px] text-gray-400">
        第一次同步之后，每次的结果都会记在这里（含定时任务自动跑的）。
      </p>
    </div>

    <!-- 列表 -->
    <div v-else class="overflow-hidden rounded-xl border border-gray-200">
      <!-- 桌面端表格 -->
      <table class="hidden w-full border-collapse text-[11.5px] sm:table">
        <thead>
          <tr class="bg-gray-50">
            <th class="px-2.5 py-1.5 text-left text-[10.5px] font-semibold text-gray-500">时间</th>
            <th class="w-14 px-2.5 py-1.5 text-left text-[10.5px] font-semibold text-gray-500">触发</th>
            <th class="w-20 px-2.5 py-1.5 text-left text-[10.5px] font-semibold text-gray-500">模式</th>
            <th class="px-2.5 py-1.5 text-left text-[10.5px] font-semibold text-gray-500">结果</th>
            <th class="w-14 px-2.5 py-1.5 text-left text-[10.5px] font-semibold text-gray-500">耗时</th>
            <th class="w-16 px-2.5 py-1.5 text-left text-[10.5px] font-semibold text-gray-500">操作人</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in items" :key="row.id">
            <tr
              class="border-t border-gray-100 transition-colors hover:bg-gray-50/70"
              :class="hasDetail(row) ? 'cursor-pointer' : ''"
              @click="hasDetail(row) && toggle(row)"
            >
              <td class="whitespace-nowrap px-2.5 py-2 font-mono text-gray-500">{{ row.created_at }}</td>
              <td class="px-2.5 py-2">
                <span
                  class="inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold"
                  :class="row.trigger === 'schedule'
                    ? 'border-violet-200 bg-violet-50 text-violet-700'
                    : 'border-teal-200 bg-teal-50 text-teal-700'"
                >{{ row.trigger === 'schedule' ? '定时' : '手动' }}</span>
              </td>
              <td class="px-2.5 py-2 text-gray-600">{{ modeLabel(row.mode) }}</td>
              <td class="px-2.5 py-2">
                <span v-if="row.error_summary" class="font-semibold text-rose-600">失败 · {{ shortError(row.error_summary) }}</span>
                <span v-else class="flex flex-wrap gap-x-2">
                  <span v-if="row.created" class="text-emerald-600">新建 <b>{{ row.created }}</b></span>
                  <span v-if="row.updated" class="text-primary">更新 <b>{{ row.updated }}</b></span>
                  <span v-if="row.skipped" class="text-gray-400">跳过 <b>{{ row.skipped }}</b></span>
                  <span v-if="row.failed" class="text-rose-600">失败 <b>{{ row.failed }}</b></span>
                  <span v-if="!row.created && !row.updated && !row.skipped && !row.failed" class="text-gray-400">无变化</span>
                </span>
                <span v-if="hasDetail(row)" class="ml-1 text-[10px] text-gray-400">{{ detailOpen[row.id] ? '收起' : '展开' }}</span>
              </td>
              <td class="whitespace-nowrap px-2.5 py-2 font-mono text-gray-400">{{ formatMs(row.duration_ms) }}</td>
              <td class="px-2.5 py-2 text-gray-500">{{ row.operator || '—' }}</td>
            </tr>
            <tr v-if="detailOpen[row.id]" :key="`d-${row.id}`" class="border-t border-gray-100 bg-gray-50/60">
              <td colspan="6" class="px-3 py-2">
                <SyncLogDetail :log-id="row.id" />
              </td>
            </tr>
          </template>
        </tbody>
      </table>

      <!-- 移动端卡片 -->
      <div class="divide-y divide-gray-100 sm:hidden">
        <template v-for="row in items" :key="`m-${row.id}`">
          <div class="px-3 py-2.5" :class="hasDetail(row) ? 'cursor-pointer' : ''" @click="hasDetail(row) && toggle(row)">
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <div class="font-mono text-[11px] text-gray-500">{{ row.created_at }}</div>
                <div class="mt-0.5 flex flex-wrap items-center gap-1.5">
                  <span
                    class="rounded border px-1.5 py-0.5 text-[10px] font-semibold"
                    :class="row.trigger === 'schedule'
                      ? 'border-violet-200 bg-violet-50 text-violet-700'
                      : 'border-teal-200 bg-teal-50 text-teal-700'"
                  >{{ row.trigger === 'schedule' ? '定时' : '手动' }}</span>
                  <span class="text-[10.5px] text-gray-500">{{ modeLabel(row.mode) }}</span>
                </div>
              </div>
              <div class="shrink-0 text-right">
                <div v-if="row.error_summary" class="text-[11px] font-semibold text-rose-600">失败</div>
                <div v-else class="text-[11px] text-gray-600">
                  <span v-if="row.created" class="text-emerald-600">+{{ row.created }}</span>
                  <span v-if="row.updated" class="ml-1 text-primary">~{{ row.updated }}</span>
                  <span v-if="row.failed" class="ml-1 text-rose-600">✗{{ row.failed }}</span>
                  <span v-if="!row.created && !row.updated && !row.failed" class="text-gray-400">无变化</span>
                </div>
                <div class="mt-0.5 font-mono text-[10px] text-gray-400">{{ formatMs(row.duration_ms) }}</div>
              </div>
            </div>
          </div>
          <div v-if="detailOpen[row.id]" :key="`md-${row.id}`" class="bg-gray-50/60 px-3 py-2">
            <SyncLogDetail :log-id="row.id" />
          </div>
        </template>
      </div>
    </div>

    <!-- 加载更多 -->
    <div v-if="items.length < total" class="text-center">
      <button
        type="button"
        class="rounded-lg border border-gray-200 bg-white px-3 py-1 text-[11.5px] text-gray-600 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="loading"
        @click="loadMore"
      >
        {{ loading ? '加载中…' : `加载更多（还有 ${total - items.length} 条）` }}
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import axios from '../utils/axios'
import SyncLogDetail from './SyncLogDetail.vue'

/**
 * 同步日志列表。LDAP 与第三方同步共用，靠 `source` 区分。
 *
 * 两个抽屉的日志 tab 都挂它 —— 这样筛选条件、列、展开行为永远一致，
 * 不会出现「LDAP 那边能按失败筛、第三方不能」这种漂移。
 */
interface SyncLogRow {
  id: number
  source: string
  trigger: string
  mode: string
  created: number
  updated: number
  skipped: number
  failed: number
  duration_ms: number
  operator: string
  error_summary: string
  /** 后端按 detail_json 是否存在给出：warnings/truncated 也要能展开 */
  has_detail?: boolean
  created_at: string | null
}

const props = withDefaults(
  defineProps<{ source: 'ldap' | 'third_party'; retentionDays?: number; pageSize?: number }>(),
  { retentionDays: 90, pageSize: 20 },
)

const items = ref<SyncLogRow[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref('')
const filters = reactive({ trigger: '', onlyFailed: '', days: '' })
/** 展开状态按 id 记，翻页/刷新后自然复位 */
const detailOpen = reactive<Record<number, boolean>>({})

const MODE_LABELS: Record<string, string> = {
  both: '新建+更新',
  create: '仅新建',
  refresh: '仅更新资料',
}
const modeLabel = (m: string) => MODE_LABELS[m] || m || '—'

const formatMs = (ms: number) => {
  if (!ms) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`
}

/** 整体失败时 error_summary 可能很长，列表里只留冒号前那一段 */
const shortError = (text: string) => (text || '').split(/[：:]/)[0] || text

/** 有失败明细、整体失败，或 detail 里有 warnings / 截断标记才可展开 */
const hasDetail = (row: SyncLogRow) =>
  !!row.error_summary || row.failed > 0 || row.skipped > 0 || !!row.has_detail

function toggle(row: SyncLogRow) {
  detailOpen[row.id] = !detailOpen[row.id]
}

async function fetchPage(offset: number) {
  loading.value = true
  error.value = ''
  try {
    const params: Record<string, string | number> = {
      source: props.source,
      limit: props.pageSize,
      offset,
    }
    if (filters.trigger) params.trigger = filters.trigger
    if (filters.onlyFailed) params.only_failed = 'true'
    if (filters.days) params.days = filters.days
    const res = await axios.get('/api/portal/management/sync-logs', { params })
    const data = res.data?.data || {}
    const rows: SyncLogRow[] = Array.isArray(data.items) ? data.items : []
    total.value = Number(data.total || 0)
    items.value = offset === 0 ? rows : [...items.value, ...rows]
  } catch (e: any) {
    error.value =
      (typeof e?.response?.data?.detail === 'string' && e.response.data.detail) ||
      (typeof e?.response?.data?.message === 'string' && e.response.data.message) ||
      '加载同步日志失败'
  } finally {
    loading.value = false
  }
}

function reload() {
  Object.keys(detailOpen).forEach((k) => delete detailOpen[Number(k)])
  void fetchPage(0)
}

function loadMore() {
  void fetchPage(items.value.length)
}

onMounted(() => void fetchPage(0))

defineExpose({ reload })
</script>
