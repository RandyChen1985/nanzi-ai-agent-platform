<script setup lang="ts">
/**
 * 入站事件列表：筛选、详情、失败/排队重放。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { eventIngressApi, type InboundEvent } from '../api/eventIngress'
import { useToast } from '../composables/useToast'

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()

const loading = ref(false)
const items = ref<InboundEvent[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const sourceKey = ref(String(route.query.source_key || ''))
const statusFilter = ref(String(route.query.status || ''))
const detail = ref<InboundEvent | null>(null)
const detailLoading = ref(false)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'queued', label: 'queued' },
  { value: 'dispatched', label: 'dispatched' },
  { value: 'failed', label: 'failed' },
  { value: 'unmatched', label: 'unmatched' },
  { value: 'received', label: 'received' },
]

function canReplay(status: string) {
  return status === 'failed' || status === 'queued'
}

async function loadEvents() {
  loading.value = true
  try {
    const data = await eventIngressApi.listInboundEvents({
      source_key: sourceKey.value.trim() || undefined,
      status: statusFilter.value || undefined,
      page: page.value,
      size: size.value,
    })
    items.value = data.items || []
    total.value = data.total || 0
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载入站事件失败', 'error')
  } finally {
    loading.value = false
  }
}

function applyFilters() {
  page.value = 1
  router.replace({
    path: '/dashboard/inbound-events',
    query: {
      ...(sourceKey.value.trim() ? { source_key: sourceKey.value.trim() } : {}),
      ...(statusFilter.value ? { status: statusFilter.value } : {}),
    },
  })
  loadEvents()
}

async function openDetail(row: InboundEvent) {
  detailLoading.value = true
  detail.value = null
  try {
    detail.value = await eventIngressApi.getInboundEvent(row.id)
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载详情失败', 'error')
  } finally {
    detailLoading.value = false
  }
}

async function replay(row: InboundEvent) {
  if (!canReplay(row.status)) {
    showToast('仅 failed / queued 可重放', 'error')
    return
  }
  try {
    const updated = await eventIngressApi.replayInboundEvent(row.id)
    showToast('已重新入队', 'success')
    if (detail.value?.id === row.id) {
      detail.value = updated
    }
    await loadEvents()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '重放失败', 'error')
  }
}

function formatTime(value?: string | null) {
  if (!value) return '—'
  try {
    return new Date(value).toLocaleString()
  } catch {
    return value
  }
}

watch(
  () => [route.query.source_key, route.query.status],
  () => {
    sourceKey.value = String(route.query.source_key || '')
    statusFilter.value = String(route.query.status || '')
  },
)

onMounted(loadEvents)
</script>

<template>
  <div class="space-y-5">
    <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <h1 class="text-2xl font-semibold text-gray-900">入站事件</h1>
        <p class="mt-1 text-sm text-gray-500">查看验签入库后的事件与派发状态；失败或排队中的可手动重放。</p>
      </div>
      <router-link
        to="/dashboard/event-sources"
        class="inline-flex items-center rounded-md border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
      >
        事件来源
      </router-link>
    </div>

    <div class="rounded-lg border border-gray-200 bg-white p-4 shadow-sm">
      <div class="grid gap-3 sm:grid-cols-3">
        <div>
          <label class="mb-1 block text-sm font-medium text-gray-700">来源标识</label>
          <input
            v-model="sourceKey"
            type="search"
            placeholder="source_key"
            class="w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-sm"
            @keyup.enter="applyFilters"
          />
        </div>
        <div>
          <label class="mb-1 block text-sm font-medium text-gray-700">状态</label>
          <select
            v-model="statusFilter"
            class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
          >
            <option v-for="opt in STATUS_OPTIONS" :key="opt.value || 'all'" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
        </div>
        <div class="flex items-end gap-2">
          <button
            type="button"
            class="rounded-md bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700"
            @click="applyFilters"
          >
            筛选
          </button>
          <button
            type="button"
            class="rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-700 hover:bg-gray-50"
            @click="loadEvents"
          >
            刷新
          </button>
        </div>
      </div>
    </div>

    <div class="overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm">
      <table class="min-w-full divide-y divide-gray-200">
        <thead class="bg-gray-50">
          <tr>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">时间</th>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">来源</th>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">类型</th>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">external_id</th>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">状态</th>
            <th class="px-4 py-3 text-right text-xs font-semibold uppercase tracking-wider text-gray-500">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-gray-200">
          <tr v-if="loading">
            <td colspan="6" class="px-4 py-10 text-center text-sm text-gray-500">加载中…</td>
          </tr>
          <tr v-else-if="!items.length">
            <td colspan="6" class="px-4 py-10 text-center text-sm text-gray-500">暂无入站事件</td>
          </tr>
          <tr v-for="row in items" :key="row.id" class="hover:bg-gray-50">
            <td class="px-4 py-3 whitespace-nowrap text-sm text-gray-600">{{ formatTime(row.created_at) }}</td>
            <td class="px-4 py-3 font-mono text-sm text-gray-800">{{ row.source_key }}</td>
            <td class="px-4 py-3 text-sm text-gray-800">{{ row.type }}</td>
            <td class="px-4 py-3 max-w-[12rem] truncate font-mono text-xs text-gray-600" :title="row.external_id">
              {{ row.external_id }}
            </td>
            <td class="px-4 py-3 text-sm">
              <span
                class="inline-flex rounded-full px-2 py-0.5 text-xs font-medium"
                :class="{
                  'bg-red-100 text-red-800': row.status === 'failed',
                  'bg-amber-100 text-amber-800': row.status === 'queued',
                  'bg-green-100 text-green-800': row.status === 'dispatched',
                  'bg-gray-100 text-gray-700': !['failed', 'queued', 'dispatched'].includes(row.status),
                }"
              >
                {{ row.status }}
              </span>
            </td>
            <td class="px-4 py-3 whitespace-nowrap text-right text-sm">
              <button type="button" class="mr-3 text-blue-600 hover:text-blue-800" @click="openDetail(row)">
                详情
              </button>
              <button
                v-if="canReplay(row.status)"
                type="button"
                class="text-amber-700 hover:text-amber-900"
                @click="replay(row)"
              >
                重放
              </button>
            </td>
          </tr>
        </tbody>
      </table>
      <div class="flex items-center justify-between border-t border-gray-200 bg-gray-50 px-4 py-3 text-sm text-gray-600">
        <span>共 {{ total }} 条 · 第 {{ page }} / {{ totalPages }} 页</span>
        <div class="flex gap-2">
          <button
            type="button"
            class="rounded border border-gray-300 bg-white px-2 py-1 disabled:opacity-40"
            :disabled="page <= 1"
            @click="page--; loadEvents()"
          >
            上一页
          </button>
          <button
            type="button"
            class="rounded border border-gray-300 bg-white px-2 py-1 disabled:opacity-40"
            :disabled="page >= totalPages"
            @click="page++; loadEvents()"
          >
            下一页
          </button>
        </div>
      </div>
    </div>

    <div
      v-if="detail || detailLoading"
      class="fixed inset-0 z-40 flex items-center justify-center bg-gray-900/40 p-4"
      @click.self="detail = null"
    >
      <div class="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-lg bg-white shadow-xl">
        <div class="flex items-center justify-between border-b border-gray-200 px-5 py-4">
          <h2 class="text-lg font-medium text-gray-900">事件详情</h2>
          <button type="button" class="text-gray-400 hover:text-gray-600" @click="detail = null">✕</button>
        </div>
        <div v-if="detailLoading && !detail" class="p-8 text-center text-sm text-gray-500">加载中…</div>
        <div v-else-if="detail" class="space-y-3 px-5 py-4 text-sm">
          <div class="grid grid-cols-2 gap-3">
            <div><span class="text-gray-500">ID</span><div class="break-all font-mono text-xs">{{ detail.id }}</div></div>
            <div><span class="text-gray-500">状态</span><div>{{ detail.status }}</div></div>
            <div><span class="text-gray-500">来源</span><div class="font-mono">{{ detail.source_key }}</div></div>
            <div><span class="text-gray-500">类型</span><div>{{ detail.type }}</div></div>
            <div><span class="text-gray-500">external_id</span><div class="break-all font-mono text-xs">{{ detail.external_id }}</div></div>
            <div><span class="text-gray-500">时间</span><div>{{ formatTime(detail.created_at) }}</div></div>
          </div>
          <div>
            <div class="text-gray-500">摘要</div>
            <div>{{ detail.summary || '—' }}</div>
          </div>
          <div v-if="detail.dispatch" class="rounded-md border border-gray-200 bg-gray-50 p-3">
            <div class="mb-2 text-sm font-medium text-gray-800">派发结局</div>
            <div class="grid grid-cols-2 gap-2 text-sm">
              <div><span class="text-gray-500">状态</span><div>{{ detail.status }}</div></div>
              <div><span class="text-gray-500">run</span><div class="break-all font-mono text-xs">{{ detail.dispatch.run_id || '—' }}</div></div>
              <div class="col-span-2"><span class="text-gray-500">summary</span><div class="whitespace-pre-wrap">{{ detail.dispatch.summary || '—' }}</div></div>
              <div v-if="detail.dispatch.error" class="col-span-2">
                <span class="text-gray-500">error</span>
                <div class="text-red-700">{{ detail.dispatch.error }}</div>
              </div>
              <div><span class="text-gray-500">attempts</span><div>{{ detail.dispatch.attempts ?? '—' }}</div></div>
              <div><span class="text-gray-500">finished_at</span><div>{{ formatTime(detail.dispatch.finished_at) }}</div></div>
            </div>
          </div>
          <div>
            <div class="text-gray-500">route_hits</div>
            <pre class="mt-1 max-h-32 overflow-auto rounded bg-gray-50 p-2 font-mono text-xs">{{ JSON.stringify(detail.route_hits, null, 2) }}</pre>
          </div>
          <details v-if="detail.dispatch">
            <summary class="cursor-pointer text-gray-500">dispatch（原始 JSON）</summary>
            <pre class="mt-1 max-h-32 overflow-auto rounded bg-gray-50 p-2 font-mono text-xs">{{ JSON.stringify(detail.dispatch, null, 2) }}</pre>
          </details>
          <div>
            <div class="text-gray-500">raw_preview</div>
            <pre class="mt-1 max-h-40 overflow-auto rounded bg-gray-50 p-2 font-mono text-xs">{{ detail.raw_preview || '—' }}</pre>
          </div>
          <div class="flex justify-end gap-2 border-t border-gray-100 pt-3">
            <button
              v-if="canReplay(detail.status)"
              type="button"
              class="rounded-md bg-amber-600 px-3 py-2 text-sm font-medium text-white hover:bg-amber-700"
              @click="replay(detail)"
            >
              重放
            </button>
            <button
              type="button"
              class="rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-700"
              @click="detail = null"
            >
              关闭
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
