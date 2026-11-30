<script setup lang="ts">
/**
 * 事件中心工作台（对齐技能页顶 Tab）：
 * - 事件来源：登记 / 启停 / 进配置
 * - 入站事件：筛选 / 详情 / 重放
 * 菜单入口仍为 /dashboard/event-sources；?tab=inbound 打开入站。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  eventIngressApi,
  type EventSource,
  type InboundEvent,
} from '../api/eventIngress'
import { useToast } from '../composables/useToast'
import EventCenterFlowGuideBanner from '../components/events/EventCenterFlowGuideBanner.vue'
import EventCenterOpsHelpDrawer from '../components/events/EventCenterOpsHelpDrawer.vue'
import EventIntegrationGuideExportModal from '../components/events/EventIntegrationGuideExportModal.vue'

type WorkTab = 'sources' | 'inbound'

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()

const activeTab = ref<WorkTab>('sources')

const loadingSources = ref(false)
const sources = ref<EventSource[]>([])
const showCreate = ref(false)
const creating = ref(false)
const form = ref({
  source_key: '',
  name: '',
  description: '',
  verify_header: 'x-signature',
  enabled: true,
})

const loadingEvents = ref(false)
const items = ref<InboundEvent[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const sourceKey = ref('')
const statusFilter = ref('')
const detail = ref<InboundEvent | null>(null)
const detailLoading = ref(false)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))
const enabledCount = computed(() => sources.value.filter((s) => s.enabled).length)

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'queued', label: '排队中' },
  { value: 'dispatched', label: '已派发' },
  { value: 'failed', label: '失败' },
  { value: 'unmatched', label: '未匹配' },
  { value: 'received', label: '已接收' },
  { value: 'awaiting', label: '等待中' },
  { value: 'dispatching', label: '派发中' },
]

const STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  dispatched: '已派发',
  failed: '失败',
  unmatched: '未匹配',
  received: '已接收',
  awaiting: '等待中',
  dispatching: '派发中',
}

function statusLabel(status: string) {
  return STATUS_LABEL[status] || status || '—'
}

function statusClass(status: string) {
  if (status === 'failed') return 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300'
  if (status === 'queued' || status === 'dispatching' || status === 'awaiting') {
    return 'bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200'
  }
  if (status === 'dispatched') return 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
  return 'bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300'
}

function canReplay(status: string) {
  return status === 'failed' || status === 'queued'
}

function syncTabFromRoute() {
  const tab = String(route.query.tab || '')
  activeTab.value = tab === 'inbound' ? 'inbound' : 'sources'
  if (activeTab.value === 'inbound') {
    sourceKey.value = String(route.query.source_key || '')
    statusFilter.value = String(route.query.status || '')
  }
}

function setTab(tab: WorkTab) {
  activeTab.value = tab
  const query: Record<string, string> = {}
  if (tab === 'inbound') {
    query.tab = 'inbound'
    if (sourceKey.value.trim()) query.source_key = sourceKey.value.trim()
    if (statusFilter.value) query.status = statusFilter.value
  }
  void router.replace({ path: '/dashboard/event-sources', query })
  if (tab === 'sources') void loadSources()
  else void loadEvents()
}

async function loadSources() {
  loadingSources.value = true
  try {
    const data = await eventIngressApi.listSources()
    sources.value = data.items || []
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载事件来源失败', 'error')
  } finally {
    loadingSources.value = false
  }
}

async function createSource() {
  const key = form.value.source_key.trim()
  const name = form.value.name.trim()
  if (!key || !name) {
    showToast('请填写来源标识与名称', 'error')
    return
  }
  creating.value = true
  try {
    const created = await eventIngressApi.createSource({
      source_key: key,
      name,
      description: form.value.description.trim() || undefined,
      verify_header: form.value.verify_header.trim() || 'x-signature',
      enabled: form.value.enabled,
    })
    showToast('已创建事件来源', 'success')
    showCreate.value = false
    form.value = {
      source_key: '',
      name: '',
      description: '',
      verify_header: 'x-signature',
      enabled: true,
    }
    await loadSources()
    void router.push(`/dashboard/event-sources/${created.id}`)
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '创建失败', 'error')
  } finally {
    creating.value = false
  }
}

async function toggleEnabled(row: EventSource) {
  try {
    await eventIngressApi.updateSource(row.id, { enabled: !row.enabled })
    showToast(row.enabled ? '已停用' : '已启用', 'success')
    await loadSources()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '更新失败', 'error')
  }
}

async function loadEvents() {
  loadingEvents.value = true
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
    loadingEvents.value = false
  }
}

function applyFilters() {
  page.value = 1
  void router.replace({
    path: '/dashboard/event-sources',
    query: {
      tab: 'inbound',
      ...(sourceKey.value.trim() ? { source_key: sourceKey.value.trim() } : {}),
      ...(statusFilter.value ? { status: statusFilter.value } : {}),
    },
  })
  void loadEvents()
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
    showToast('仅失败或排队中的事件可重放', 'error')
    return
  }
  try {
    const updated = await eventIngressApi.replayInboundEvent(row.id)
    showToast('已重新入队', 'success')
    if (detail.value?.id === row.id) detail.value = updated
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
  () => [route.query.tab, route.query.source_key, route.query.status],
  () => {
    const prev = activeTab.value
    syncTabFromRoute()
    if (activeTab.value === 'inbound' && (prev !== 'inbound' || route.query.source_key || route.query.status)) {
      void loadEvents()
    }
  },
)

const EVENT_FLOW_GUIDE_KEY = 'nanzi_event_flow_guide_dismissed'
const showEventFlowGuide = ref(localStorage.getItem(EVENT_FLOW_GUIDE_KEY) !== 'true')

const handleCloseEventFlowGuide = () => {
  showEventFlowGuide.value = false
}

const handleDismissEventFlowGuide = () => {
  showEventFlowGuide.value = false
  localStorage.setItem(EVENT_FLOW_GUIDE_KEY, 'true')
}

const restoreEventFlowGuide = () => {
  localStorage.removeItem(EVENT_FLOW_GUIDE_KEY)
  showEventFlowGuide.value = true
}

const handleEventBannerAction = (type: 'create' | 'inbound' | 'sources') => {
  if (type === 'create') {
    showCreate.value = true
    return
  }
  if (type === 'inbound') {
    setTab('inbound')
    return
  }
  setTab('sources')
}

const showOpsHelp = ref(false)
const guideExportOpen = ref(false)
const guideExportMode = ref<'generic' | 'source'>('generic')

function openGenericGuideExport() {
  guideExportMode.value = 'generic'
  guideExportOpen.value = true
}

function handleOpsHelpAction(
  type:
    | 'create'
    | 'mapping'
    | 'routes'
    | 'dry-run'
    | 'inbound'
    | 'export-generic'
    | 'export-source'
    | 'import-md',
) {
  if (type === 'create') {
    showOpsHelp.value = false
    showCreate.value = true
    return
  }
  if (type === 'inbound') {
    showOpsHelp.value = false
    setTab('inbound')
    return
  }
  if (type === 'export-generic') {
    openGenericGuideExport()
    return
  }
  if (type === 'mapping' || type === 'routes' || type === 'dry-run' || type === 'import-md' || type === 'export-source') {
    showToast('请先打开某一事件来源的配置页', 'info')
    return
  }
}

onMounted(() => {
  syncTabFromRoute()
  if (activeTab.value === 'inbound') void loadEvents()
  else void loadSources()
})
</script>

<template>
  <div class="flex min-h-0 flex-col gap-4">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div class="min-w-0">
        <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">事件中心</h1>
        <p class="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
          管理企业 Webhook 来源，查看入站与派发结果
        </p>
      </div>
      <div class="flex items-center gap-2">
        <button
          type="button"
          class="inline-flex items-center rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
          title="平台操作帮助"
          @click="showOpsHelp = true"
        >
          平台操作帮助
        </button>
        <button
          type="button"
          class="hidden items-center rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 sm:inline-flex dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
          title="导出给外部开发者的通用对接手册"
          @click="openGenericGuideExport"
        >
          导出对接手册
        </button>
        <button
          v-if="!showEventFlowGuide"
          type="button"
          class="hidden shrink-0 whitespace-nowrap text-xs font-medium text-gray-500 underline-offset-2 transition-colors hover:text-blue-600 hover:underline sm:inline"
          title="重新在页面顶部显示流程引导"
          @click="restoreEventFlowGuide"
        >
          显示指引
        </button>
        <button
          v-if="activeTab === 'sources'"
          type="button"
          class="inline-flex items-center rounded-lg bg-blue-600 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-700"
          @click="showCreate = true"
        >
          新建来源
        </button>
        <button
          v-else
          type="button"
          class="inline-flex items-center rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
          @click="loadEvents"
        >
          刷新
        </button>
      </div>
    </div>

    <!-- 事件中心 5 步接入指引（对齐任务调度台） -->
    <div v-if="showEventFlowGuide" class="flex-shrink-0">
      <EventCenterFlowGuideBanner
        @action="handleEventBannerAction"
        @close="handleCloseEventFlowGuide"
        @dismiss="handleDismissEventFlowGuide"
      />
    </div>

    <!-- 顶部分区 Tab（对齐任务调度台蓝色下划线） -->
    <div
      class="flex items-center overflow-x-auto border-b border-gray-200 [scrollbar-width:none] dark:border-gray-800 [&::-webkit-scrollbar]:hidden"
    >
      <button
        type="button"
        class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:gap-2 sm:px-4 sm:text-sm"
        :class="
          activeTab === 'sources'
            ? 'border-blue-600 text-blue-600'
            : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'
        "
        @click="setTab('sources')"
      >
        事件来源
        <span
          class="rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
          :class="
            activeTab === 'sources'
              ? 'bg-blue-100 text-blue-700 dark:bg-blue-900/50 dark:text-blue-300'
              : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'
          "
        >
          {{ sources.length || enabledCount || 0 }}
        </span>
      </button>
      <button
        type="button"
        class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:gap-2 sm:px-4 sm:text-sm"
        :class="
          activeTab === 'inbound'
            ? 'border-blue-600 text-blue-600'
            : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'
        "
        @click="setTab('inbound')"
      >
        入站事件
        <span
          v-if="activeTab === 'inbound' && total"
          class="rounded-full bg-blue-100 px-1.5 py-0.5 text-[10px] font-semibold text-blue-700 dark:bg-blue-900/50 dark:text-blue-300"
        >
          {{ total }}
        </span>
      </button>
    </div>

    <!-- 来源面板 -->
    <div v-if="activeTab === 'sources'" class="rounded-2xl border border-gray-200 bg-white shadow-sm dark:border-gray-800 dark:bg-gray-950/40">
      <div v-if="loadingSources" class="px-4 py-16 text-center text-sm text-gray-400">加载来源…</div>
      <div
        v-else-if="!sources.length"
        class="mx-4 my-6 rounded-xl border border-dashed border-gray-200 py-12 text-center dark:border-gray-700"
      >
        <p class="text-sm text-gray-500 dark:text-gray-400">还没有事件来源</p>
        <p class="mt-1 text-xs text-gray-400">登记 Webhook 来源后，即可配置映射与试投</p>
        <button
          type="button"
          class="mt-4 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
          @click="showCreate = true"
        >
          新建来源
        </button>
      </div>
      <div v-else class="overflow-x-auto">
        <table class="min-w-full divide-y divide-gray-100 dark:divide-gray-800">
          <thead>
            <tr class="text-left text-[11px] font-semibold uppercase tracking-wider text-gray-400">
              <th class="px-4 py-3">名称</th>
              <th class="px-4 py-3">来源标识</th>
              <th class="px-4 py-3">验签头</th>
              <th class="px-4 py-3">状态</th>
              <th class="px-4 py-3 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-gray-100 dark:divide-gray-800">
            <tr
              v-for="row in sources"
              :key="row.id"
              class="hover:bg-gray-50/80 dark:hover:bg-gray-900/50"
            >
              <td class="px-4 py-3 text-sm font-medium text-gray-900 dark:text-gray-100">
                <router-link
                  :to="`/dashboard/event-sources/${row.id}`"
                  class="text-blue-600 hover:text-blue-800 dark:text-blue-400"
                >
                  {{ row.name }}
                </router-link>
              </td>
              <td class="px-4 py-3 font-mono text-xs text-gray-600 dark:text-gray-300">{{ row.source_key }}</td>
              <td class="px-4 py-3 font-mono text-xs text-gray-500">{{ row.verify_header }}</td>
              <td class="px-4 py-3">
                <span
                  class="inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold"
                  :class="row.enabled ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300' : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'"
                >
                  {{ row.enabled ? '启用' : '停用' }}
                </span>
              </td>
              <td class="px-4 py-3 text-right text-sm">
                <button
                  type="button"
                  class="mr-3 text-blue-600 hover:text-blue-800 dark:text-blue-400"
                  @click="router.push(`/dashboard/event-sources/${row.id}`)"
                >
                  配置
                </button>
                <button
                  type="button"
                  class="text-gray-500 hover:text-gray-800 dark:hover:text-gray-200"
                  @click="toggleEnabled(row)"
                >
                  {{ row.enabled ? '停用' : '启用' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 入站面板 -->
    <div v-else class="space-y-3">
      <div class="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-800 dark:bg-gray-950/40">
        <div class="grid gap-3 sm:grid-cols-3">
          <div>
            <label class="mb-1 block text-xs font-medium text-gray-500">来源标识</label>
            <input
              v-model="sourceKey"
              type="search"
              placeholder="筛选来源"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 font-mono text-sm focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900"
              @keyup.enter="applyFilters"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-gray-500">状态</label>
            <select
              v-model="statusFilter"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900"
            >
              <option v-for="opt in STATUS_OPTIONS" :key="opt.value || 'all'" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </div>
          <div class="flex items-end gap-2">
            <button
              type="button"
              class="rounded-lg bg-blue-600 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-700"
              @click="applyFilters"
            >
              筛选
            </button>
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
              @click="loadEvents"
            >
              刷新
            </button>
          </div>
        </div>
      </div>

      <div class="overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm dark:border-gray-800 dark:bg-gray-950/40">
        <div v-if="loadingEvents" class="px-4 py-16 text-center text-sm text-gray-400">加载事件…</div>
        <div
          v-else-if="!items.length"
          class="mx-4 my-6 rounded-xl border border-dashed border-gray-200 py-12 text-center text-sm text-gray-500 dark:border-gray-700 dark:text-gray-400"
        >
          暂无入站事件
        </div>
        <template v-else>
          <div class="overflow-x-auto">
            <table class="min-w-full divide-y divide-gray-100 dark:divide-gray-800">
              <thead>
                <tr class="text-left text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                  <th class="px-4 py-3">时间</th>
                  <th class="px-4 py-3">来源</th>
                  <th class="px-4 py-3">类型</th>
                  <th class="px-4 py-3">外部编号</th>
                  <th class="px-4 py-3">状态</th>
                  <th class="px-4 py-3 text-right">操作</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-gray-100 dark:divide-gray-800">
                <tr v-for="row in items" :key="row.id" class="hover:bg-gray-50/80 dark:hover:bg-gray-900/50">
                  <td class="whitespace-nowrap px-4 py-3 text-sm text-gray-600 dark:text-gray-300">
                    {{ formatTime(row.created_at) }}
                  </td>
                  <td class="px-4 py-3 font-mono text-xs text-gray-700 dark:text-gray-200">{{ row.source_key }}</td>
                  <td class="px-4 py-3 text-sm text-gray-800 dark:text-gray-100">{{ row.type }}</td>
                  <td
                    class="max-w-[12rem] truncate px-4 py-3 font-mono text-xs text-gray-500"
                    :title="row.external_id"
                  >
                    {{ row.external_id }}
                  </td>
                  <td class="px-4 py-3">
                    <span
                      class="inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold"
                      :class="statusClass(row.status)"
                    >
                      {{ statusLabel(row.status) }}
                    </span>
                  </td>
                  <td class="whitespace-nowrap px-4 py-3 text-right text-sm">
                    <button
                      type="button"
                      class="mr-3 text-blue-600 hover:text-blue-800 dark:text-blue-400"
                      @click="openDetail(row)"
                    >
                      详情
                    </button>
                    <button
                      v-if="canReplay(row.status)"
                      type="button"
                      class="text-amber-700 hover:text-amber-900 dark:text-amber-400"
                      @click="replay(row)"
                    >
                      重放
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div
            class="flex items-center justify-between border-t border-gray-100 bg-gray-50/80 px-4 py-3 text-sm text-gray-600 dark:border-gray-800 dark:bg-gray-900/40 dark:text-gray-400"
          >
            <span>共 {{ total }} 条 · 第 {{ page }} / {{ totalPages }} 页</span>
            <div class="flex gap-2">
              <button
                type="button"
                class="rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-xs disabled:opacity-40 dark:border-gray-700 dark:bg-gray-900"
                :disabled="page <= 1"
                @click="page--; loadEvents()"
              >
                上一页
              </button>
              <button
                type="button"
                class="rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-xs disabled:opacity-40 dark:border-gray-700 dark:bg-gray-900"
                :disabled="page >= totalPages"
                @click="page++; loadEvents()"
              >
                下一页
              </button>
            </div>
          </div>
        </template>
      </div>
    </div>

    <!-- 新建来源 -->
    <div
      v-if="showCreate"
      class="fixed inset-0 z-40 flex items-center justify-center bg-gray-900/40 p-4"
      @click.self="showCreate = false"
    >
      <div class="w-full max-w-lg overflow-hidden rounded-2xl bg-white shadow-xl dark:bg-gray-950">
        <div class="border-b border-gray-100 px-5 py-4 dark:border-gray-800">
          <h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100">新建事件来源</h2>
          <p class="mt-0.5 text-xs text-gray-500">创建后在配置页完成映射与试投</p>
        </div>
        <div class="space-y-4 px-5 py-4">
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">来源标识</label>
            <input
              v-model="form.source_key"
              type="text"
              placeholder="如 erp-orders"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 font-mono text-sm focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900"
            />
            <p class="mt-1 text-xs text-gray-400">写入入站地址，创建后请勿轻易改名</p>
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">显示名称</label>
            <input
              v-model="form.name"
              type="text"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">说明</label>
            <textarea
              v-model="form.description"
              rows="2"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">验签头</label>
            <input
              v-model="form.verify_header"
              type="text"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 font-mono text-sm focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900"
            />
          </div>
          <label class="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-300">
            <input v-model="form.enabled" type="checkbox" class="rounded border-gray-300 text-blue-600" />
            创建后立即启用
          </label>
        </div>
        <div class="flex justify-end gap-2 border-t border-gray-100 bg-gray-50 px-5 py-3 dark:border-gray-800 dark:bg-gray-900/50">
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
            @click="showCreate = false"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-lg bg-blue-600 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            :disabled="creating"
            @click="createSource"
          >
            {{ creating ? '创建中…' : '创建' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 事件详情 -->
    <div
      v-if="detail || detailLoading"
      class="fixed inset-0 z-40 flex items-center justify-center bg-gray-900/40 p-4"
      @click.self="detail = null"
    >
      <div class="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl bg-white shadow-xl dark:bg-gray-950">
        <div class="flex items-center justify-between border-b border-gray-100 px-5 py-4 dark:border-gray-800">
          <div>
            <h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100">事件详情</h2>
            <p v-if="detail" class="mt-0.5 text-xs text-gray-500">{{ statusLabel(detail.status) }}</p>
          </div>
          <button type="button" class="rounded-lg px-2 py-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600" @click="detail = null">
            ✕
          </button>
        </div>
        <div v-if="detailLoading && !detail" class="p-8 text-center text-sm text-gray-500">加载中…</div>
        <div v-else-if="detail" class="space-y-3 px-5 py-4 text-sm">
          <div class="grid grid-cols-2 gap-3">
            <div>
              <span class="text-xs text-gray-500">编号</span>
              <div class="break-all font-mono text-xs">{{ detail.id }}</div>
            </div>
            <div>
              <span class="text-xs text-gray-500">状态</span>
              <div>
                <span class="inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="statusClass(detail.status)">
                  {{ statusLabel(detail.status) }}
                </span>
              </div>
            </div>
            <div>
              <span class="text-xs text-gray-500">来源</span>
              <div class="font-mono text-xs">{{ detail.source_key }}</div>
            </div>
            <div>
              <span class="text-xs text-gray-500">类型</span>
              <div>{{ detail.type }}</div>
            </div>
            <div>
              <span class="text-xs text-gray-500">外部编号</span>
              <div class="break-all font-mono text-xs">{{ detail.external_id }}</div>
            </div>
            <div>
              <span class="text-xs text-gray-500">时间</span>
              <div>{{ formatTime(detail.created_at) }}</div>
            </div>
          </div>
          <div>
            <div class="text-xs text-gray-500">摘要</div>
            <div class="mt-0.5">{{ detail.summary || '—' }}</div>
          </div>
          <div v-if="detail.dispatch" class="rounded-xl border border-gray-100 bg-gray-50 p-3 dark:border-gray-800 dark:bg-gray-900/50">
            <div class="mb-2 text-sm font-semibold text-gray-800 dark:text-gray-100">派发结局</div>
            <div class="grid grid-cols-2 gap-2 text-sm">
              <div>
                <span class="text-xs text-gray-500">状态</span>
                <div>{{ statusLabel(detail.status) }}</div>
              </div>
              <div>
                <span class="text-xs text-gray-500">运行编号</span>
                <div class="break-all font-mono text-xs">{{ detail.dispatch.run_id || '—' }}</div>
              </div>
              <div class="col-span-2">
                <span class="text-xs text-gray-500">结果摘要</span>
                <div class="whitespace-pre-wrap">{{ detail.dispatch.summary || '—' }}</div>
              </div>
              <div v-if="detail.dispatch.error" class="col-span-2">
                <span class="text-xs text-gray-500">错误</span>
                <div class="text-rose-700 dark:text-rose-300">{{ detail.dispatch.error }}</div>
              </div>
              <div>
                <span class="text-xs text-gray-500">尝试次数</span>
                <div>{{ detail.dispatch.attempts ?? '—' }}</div>
              </div>
              <div>
                <span class="text-xs text-gray-500">完成时间</span>
                <div>{{ formatTime(detail.dispatch.finished_at) }}</div>
              </div>
            </div>
          </div>
          <details>
            <summary class="cursor-pointer text-xs text-gray-500">技术明细</summary>
            <div class="mt-2 space-y-2">
              <div>
                <div class="text-xs text-gray-500">route_hits</div>
                <pre class="mt-1 max-h-32 overflow-auto rounded-lg bg-gray-50 p-2 font-mono text-xs dark:bg-gray-900">{{ JSON.stringify(detail.route_hits, null, 2) }}</pre>
              </div>
              <div v-if="detail.dispatch">
                <div class="text-xs text-gray-500">dispatch</div>
                <pre class="mt-1 max-h-32 overflow-auto rounded-lg bg-gray-50 p-2 font-mono text-xs dark:bg-gray-900">{{ JSON.stringify(detail.dispatch, null, 2) }}</pre>
              </div>
              <div>
                <div class="text-xs text-gray-500">原始预览</div>
                <pre class="mt-1 max-h-40 overflow-auto rounded-lg bg-gray-50 p-2 font-mono text-xs dark:bg-gray-900">{{ detail.raw_preview || '—' }}</pre>
              </div>
            </div>
          </details>
          <div class="flex justify-end gap-2 border-t border-gray-100 pt-3 dark:border-gray-800">
            <button
              v-if="canReplay(detail.status)"
              type="button"
              class="rounded-lg bg-amber-600 px-3 py-2 text-sm font-semibold text-white hover:bg-amber-700"
              @click="replay(detail)"
            >
              重放
            </button>
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-700 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
              @click="detail = null"
            >
              关闭
            </button>
          </div>
        </div>
      </div>
    </div>

    <EventCenterOpsHelpDrawer
      :open="showOpsHelp"
      @close="showOpsHelp = false"
      @action="handleOpsHelpAction"
    />
    <EventIntegrationGuideExportModal
      :open="guideExportOpen"
      :mode="guideExportMode"
      @close="guideExportOpen = false"
    />
  </div>
</template>
