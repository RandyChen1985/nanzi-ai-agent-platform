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
  type OutcomeQueryLog,
  type SourceMdDocument,
  type SourceMdPreviewResult,
} from '../api/eventIngress'
import { useConfirm } from '../composables/useConfirm'
import { useToast } from '../composables/useToast'
import EventCenterFlowGuideBanner from '../components/events/EventCenterFlowGuideBanner.vue'
import EventCenterOpsHelpDrawer from '../components/events/EventCenterOpsHelpDrawer.vue'
import { EVENT_SOURCE_MD_PRESETS } from '../utils/eventSourceMdTemplates'
import { formatInPlatformTimezone } from '@/utils/platformTimezone'
import { renderMarkdown } from '../utils/markdown'

type WorkTab = 'sources' | 'inbound'
type CreateMode = 'form' | 'markdown'

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()
const { confirm } = useConfirm()

const activeTab = ref<WorkTab>('sources')

const loadingSources = ref(false)
const sources = ref<EventSource[]>([])
const showCreate = ref(false)
const creating = ref(false)
const createMode = ref<CreateMode>('form')
const createMdText = ref('')
const createMdUseAi = ref(false)
const createMdBusy = ref(false)
const createMdPreview = ref<SourceMdPreviewResult | null>(null)
const createMdFileInput = ref<HTMLInputElement | null>(null)
const createMdPresetId = ref('starter')
const form = ref({
  source_key: '',
  name: '',
  description: '',
  verify_header: 'x-signature',
  enabled: true,
})

const createPreviewDoc = computed(() => createMdPreview.value?.document ?? null)
const createPreviewRoutes = computed(() => {
  const routes = createPreviewDoc.value?.routes
  return Array.isArray(routes) ? routes : []
})
const mdPresets = EVENT_SOURCE_MD_PRESETS

function portalErrorMessage(e: any, fallback: string) {
  const detail = e?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (typeof e?.message === 'string' && e.message.trim()) return e.message
  return fallback
}

function applyMdPreset(presetId: string) {
  const preset = mdPresets.find((p) => p.id === presetId) || mdPresets[0]
  if (!preset) return
  createMdPresetId.value = preset.id
  createMdText.value = preset.markdown
  createMdPreview.value = null
}

function resetCreateForm() {
  form.value = {
    source_key: '',
    name: '',
    description: '',
    verify_header: 'x-signature',
    enabled: true,
  }
  createMode.value = 'form'
  createMdUseAi.value = false
  createMdPreview.value = null
  createMdBusy.value = false
  applyMdPreset('starter')
}

function openCreate(mode: CreateMode = 'form') {
  resetCreateForm()
  createMode.value = mode
  if (mode === 'markdown') {
    applyMdPreset('starter')
  }
  showCreate.value = true
}

function closeCreate() {
  showCreate.value = false
  resetCreateForm()
}

const loadingEvents = ref(false)
const items = ref<InboundEvent[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const sourceKey = ref('')
const statusFilter = ref('')
const keyword = ref('')
const typeFilter = ref('')
const detail = ref<InboundEvent | null>(null)
const detailLoading = ref(false)

/** 详情页预审结果：解析 dispatch.output（两键卡）→ AI总结 Markdown 渲染；非 JSON 原文直接渲染。 */
const detailResult = computed(() => {
  const d = detail.value
  const raw = String((d?.dispatch as Record<string, unknown> | null)?.output || '').trim()
  if (!raw) return null
  try {
    const card = JSON.parse(raw)
    if (card && typeof card === 'object' && typeof card.AI总结 === 'string') {
      return { html: renderMarkdown(card.AI总结), source: (card.溯源 as Record<string, string>) || null, raw }
    }
  } catch {
    /* 非 JSON：按原文 Markdown 渲染 */
  }
  return { html: renderMarkdown(raw), source: null, raw }
})
const outcomeQueries = ref<OutcomeQueryLog[]>([])
const outcomeQueriesLoading = ref(false)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))
const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'queued', label: '排队中' },
  { value: 'dispatched', label: '已派发' },
  { value: 'failed', label: '失败' },
  { value: 'unmatched', label: '未匹配' },
  { value: 'received', label: '已接收' },
  { value: 'awaiting', label: '待介入' },
  { value: 'dispatching', label: '派发中' },
]

const STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  dispatched: '已派发',
  failed: '失败',
  unmatched: '未匹配',
  received: '已接收',
  awaiting: '待介入',
  dispatching: '派发中',
}

function statusLabel(status: string) {
  return STATUS_LABEL[status] || status || '—'
}

/** 派发结局区：有明确错误时不要再显示「待介入/等待」造成矛盾 */
function dispatchOutcomeStatusLabel(detail: { status?: string; dispatch?: Record<string, unknown> | null }) {
  const status = String(detail?.status || '')
  const dispatch = detail?.dispatch || null
  const agentStatus = String(dispatch?.agent_status || '')
  const err = String(dispatch?.error || '').trim()
  if (agentStatus === 'awaiting_permission' || /awaiting_permission/i.test(err)) {
    return '失败'
  }
  if (status === 'awaiting' && err) {
    return '待介入（已中止）'
  }
  return statusLabel(status)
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
  // 排队中只是等 worker 领取，重放没有意义；仅失败 / 待介入可补队重跑。
  return status === 'failed' || status === 'awaiting'
}

function syncTabFromRoute() {
  const tab = String(route.query.tab || '')
  activeTab.value = tab === 'inbound' ? 'inbound' : 'sources'
  if (activeTab.value === 'inbound') {
    sourceKey.value = String(route.query.source_key || '')
    statusFilter.value = String(route.query.status || '')
    keyword.value = String(route.query.q || '')
    typeFilter.value = String(route.query.type || '')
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
    closeCreate()
    await loadSources()
    void router.push(`/dashboard/event-sources/${created.id}`)
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '创建失败', 'error')
  } finally {
    creating.value = false
  }
}

async function onCreateMdFileChange(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    createMdText.value = await file.text()
    createMdPreview.value = null
  } catch {
    showToast('读取文件失败', 'error')
  }
}

async function runCreateMdPreview() {
  const md = createMdText.value.trim()
  if (!md) {
    showToast('请先粘贴或选择 Markdown 文件', 'error')
    return
  }
  createMdBusy.value = true
  createMdPreview.value = null
  try {
    createMdPreview.value = await eventIngressApi.previewImport({
      markdown: md,
      use_ai: createMdUseAi.value,
    })
    showToast('已解析预览，请核对后创建', 'success')
  } catch (e: any) {
    showToast(portalErrorMessage(e, '预览失败'), 'error')
  } finally {
    createMdBusy.value = false
  }
}

async function runCreateMdApply() {
  if (!createMdPreview.value) {
    showToast('请先预览并核对配置', 'error')
    return
  }
  if (
    !(await confirm({
      title: '用配置模板创建来源',
      message:
        '确认创建？映射会进入草稿（不会自动发布），路由按文件内容写入。创建后可继续试投与发布。',
      confirmText: '确认创建',
    }))
  ) {
    return
  }
  createMdBusy.value = true
  try {
    const out = await eventIngressApi.applyImport({
      document: createMdPreview.value.document as SourceMdDocument,
      use_ai: false,
      keep_enabled: false,
    })
    const warnCount = (out.warnings || []).length
    showToast(
      warnCount
        ? `已创建（${warnCount} 条提示）。映射已入草稿，请试投后发布`
        : '已创建，映射已入草稿，请试投后发布',
      'success',
    )
    const sid = out.source?.id
    closeCreate()
    await loadSources()
    if (sid) void router.push(`/dashboard/event-sources/${sid}`)
  } catch (e: any) {
    showToast(portalErrorMessage(e, '创建失败'), 'error')
  } finally {
    createMdBusy.value = false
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
      q: keyword.value.trim() || undefined,
      type: typeFilter.value.trim() || undefined,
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
      ...(keyword.value.trim() ? { q: keyword.value.trim() } : {}),
      ...(typeFilter.value.trim() ? { type: typeFilter.value.trim() } : {}),
    },
  })
  void loadEvents()
}

function clearDetail() {
  detail.value = null
  outcomeQueries.value = []
}

function outcomeQueryResultLabel(log: OutcomeQueryLog): string {
  if (log.http_status === 200) return '成功'
  if (log.http_status === 404) return '事件不存在'
  if (log.http_status === 403) return 'IP 未允许'
  return `HTTP ${log.http_status}`
}

async function loadOutcomeQueries(eventId: string) {
  outcomeQueriesLoading.value = true
  outcomeQueries.value = []
  try {
    const data = await eventIngressApi.listOutcomeQueries(eventId, { page: 1, size: 50 })
    outcomeQueries.value = data.items || []
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载查结局记录失败', 'error')
  } finally {
    outcomeQueriesLoading.value = false
  }
}

async function openDetail(row: InboundEvent) {
  detailLoading.value = true
  detail.value = null
  outcomeQueries.value = []
  try {
    detail.value = await eventIngressApi.getInboundEvent(row.id)
    void loadOutcomeQueries(row.id)
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载详情失败', 'error')
  } finally {
    detailLoading.value = false
  }
}

async function replay(row: InboundEvent) {
  if (!canReplay(row.status)) {
    showToast('仅失败或待介入的事件可重放', 'error')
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

// —— 批量选择与批量操作（重放 / 触发 / 停止 / 删除） ——

const selectedIds = ref<Set<string>>(new Set())

function toggleRowSelect(id: string) {
  const next = new Set(selectedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selectedIds.value = next
}

const allVisibleSelected = computed(
  () => items.value.length > 0 && items.value.every((row) => selectedIds.value.has(row.id)),
)

function toggleSelectAll() {
  selectedIds.value = allVisibleSelected.value
    ? new Set()
    : new Set(items.value.map((row) => row.id))
}

function canStop(status: string) {
  return status === 'queued' || status === 'dispatching'
}

function canDelete(status: string) {
  return ['dispatched', 'failed', 'awaiting', 'unmatched', 'cancelled'].includes(status)
}

async function stopEvent(row: InboundEvent) {
  try {
    const updated = await eventIngressApi.stopInboundEvent(row.id)
    showToast('已停止', 'success')
    if (detail.value?.id === row.id) detail.value = updated
    await loadEvents()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '停止失败', 'error')
  }
}

async function retriggerEvent(row: InboundEvent) {
  try {
    await eventIngressApi.retriggerInboundEvent(row.id)
    showToast('已触发新一次运行', 'success')
    await loadEvents()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '触发失败', 'error')
  }
}

async function deleteEvent(row: InboundEvent) {
  if (
    !(await confirm({
      title: '删除事件',
      message: '确定删除该事件？删除后不可恢复。',
      confirmText: '删除',
    }))
  ) {
    return
  }
  try {
    await eventIngressApi.deleteInboundEvent(row.id)
    showToast('已删除', 'success')
    if (detail.value?.id === row.id) detail.value = null
    await loadEvents()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '删除失败', 'error')
  }
}

const BATCH_ACTION_META = {
  replay: { label: '批量重放', confirm: '' },
  're-trigger': { label: '批量触发', confirm: '' },
  stop: { label: '批量停止', confirm: '' },
  delete: { label: '批量删除', confirm: '确定删除选中的 {n} 条事件？删除后不可恢复。' },
} as const

async function batchAction(action: keyof typeof BATCH_ACTION_META) {
  const ids = Array.from(selectedIds.value)
  if (!ids.length) return
  const meta = BATCH_ACTION_META[action]
  if (
    meta.confirm &&
    !(await confirm({
      title: meta.label,
      message: meta.confirm.replace('{n}', String(ids.length)),
      confirmText: meta.label,
    }))
  ) {
    return
  }
  try {
    const result = await eventIngressApi.batchActionInboundEvents(action, ids)
    const ok = result.succeeded.length
    const bad = result.failed.length
    if (bad) {
      showToast(
        `${meta.label}：成功 ${ok} 条、失败 ${bad} 条（${result.failed[0]?.error || '见列表'}）`,
        'error',
      )
    } else {
      showToast(`${meta.label}：成功 ${ok} 条`, 'success')
    }
    selectedIds.value = new Set()
    await loadEvents()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || `${meta.label}失败`, 'error')
  }
}

function formatTime(value?: string | null) {
  if (!value) return '—'
  const raw = String(value).trim()
  if (!raw) return '—'
  // 事件中心 created_at / updated_at 由 datetime.utcnow() 写入（naive UTC）。
  // 无 Z/偏移时若按浏览器本地墙钟解析，东八区会少 8 小时。
  const hasOffset = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(raw)
  const normalized = hasOffset
    ? raw
    : `${raw.includes('T') ? raw : raw.replace(' ', 'T')}Z`
  return formatInPlatformTimezone(normalized, { second: '2-digit' }) || raw
}

/** 派发耗时：优先用 duration_ms，否则用起止时间差。 */
function formatDispatchDuration(dispatch?: {
  duration_ms?: number | null
  started_at?: string | null
  finished_at?: string | null
} | null) {
  if (!dispatch) return '—'
  let ms =
    typeof dispatch.duration_ms === 'number' && Number.isFinite(dispatch.duration_ms)
      ? Math.max(0, dispatch.duration_ms)
      : null
  if (ms == null && dispatch.started_at && dispatch.finished_at) {
    const start = Date.parse(String(dispatch.started_at))
    const end = Date.parse(String(dispatch.finished_at))
    if (Number.isFinite(start) && Number.isFinite(end) && end >= start) {
      ms = end - start
    }
  }
  if (ms == null) return '—'
  if (ms < 1000) return `${ms} 毫秒`
  const sec = ms / 1000
  if (sec < 60) return `${sec < 10 ? sec.toFixed(1) : Math.round(sec)} 秒`
  const m = Math.floor(sec / 60)
  const s = Math.round(sec % 60)
  return `${m} 分 ${s} 秒`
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
    openCreate('form')
    return
  }
  if (type === 'inbound') {
    setTab('inbound')
    return
  }
  setTab('sources')
}

const showOpsHelp = ref(false)

function handleOpsHelpAction(type: 'create' | 'create-template' | 'inbound' | 'open-source') {
  if (type === 'create') {
    showOpsHelp.value = false
    openCreate('form')
    return
  }
  if (type === 'create-template') {
    showOpsHelp.value = false
    openCreate('markdown')
    return
  }
  if (type === 'inbound') {
    showOpsHelp.value = false
    setTab('inbound')
    return
  }
  if (type === 'open-source') {
    showOpsHelp.value = false
    setTab('sources')
    return
  }
}

onMounted(() => {
  syncTabFromRoute()
  // 直达 ?tab=inbound 也要拉来源，顶 Tab「事件来源」徽标才不是 0
  void loadSources()
  if (activeTab.value === 'inbound') void loadEvents()
})
</script>

<template>
  <div class="flex min-h-0 flex-col gap-5">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div class="min-w-0">
        <h1 class="text-xl font-semibold tracking-tight text-[#1d1d1f] dark:text-gray-100 sm:text-2xl">
          事件中心
        </h1>
        <p class="mt-1 text-sm text-[#86868b] dark:text-gray-400">
          管理企业 Webhook 来源，查看入站与派发结果
        </p>
      </div>
      <div class="flex items-center gap-2">
        <button
          type="button"
          class="inline-flex items-center rounded-xl border border-black/10 bg-white px-3.5 py-2 text-sm font-medium text-[#1d1d1f] shadow-none transition-colors hover:bg-black/[0.03] dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
          @click="showOpsHelp = true"
        >
          帮助
        </button>
        <button
          v-if="!showEventFlowGuide"
          type="button"
          class="hidden shrink-0 whitespace-nowrap text-xs font-medium text-[#86868b] underline-offset-2 transition-colors hover:text-primary hover:underline sm:inline"
          title="重新在页面顶部显示流程引导"
          @click="restoreEventFlowGuide"
        >
          显示指引
        </button>
        <button
          v-if="activeTab === 'sources'"
          type="button"
          class="inline-flex items-center rounded-xl bg-primary px-3.5 py-2 text-sm font-medium text-white shadow-none transition-colors hover:bg-primary-dark"
          @click="openCreate('form')"
        >
          新建来源
        </button>
        <button
          v-else
          type="button"
          class="inline-flex items-center rounded-xl border border-black/10 bg-white px-3.5 py-2 text-sm font-medium text-[#1d1d1f] shadow-none transition-colors hover:bg-black/[0.03] dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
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
      class="flex items-center overflow-x-auto border-b border-black/5 [scrollbar-width:none] dark:border-gray-800 [&::-webkit-scrollbar]:hidden"
      role="tablist"
    >
      <button
        type="button"
        role="tab"
        class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:gap-2 sm:px-4 sm:text-sm"
        :class="
          activeTab === 'sources'
            ? 'border-blue-600 text-blue-600'
            : 'border-transparent text-[#86868b] hover:text-[#1d1d1f] dark:text-gray-400 dark:hover:text-gray-200'
        "
        @click="setTab('sources')"
      >
        事件来源
        <span
          class="rounded-full px-1.5 py-0.5 text-[10px] font-semibold tabular-nums"
          :class="
            activeTab === 'sources'
              ? 'bg-primary/10 text-primary'
              : 'bg-black/[0.04] text-[#86868b] dark:bg-gray-800 dark:text-gray-400'
          "
        >
          {{ sources.length }}
        </span>
      </button>
      <button
        type="button"
        role="tab"
        class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:gap-2 sm:px-4 sm:text-sm"
        :class="
          activeTab === 'inbound'
            ? 'border-blue-600 text-blue-600'
            : 'border-transparent text-[#86868b] hover:text-[#1d1d1f] dark:text-gray-400 dark:hover:text-gray-200'
        "
        @click="setTab('inbound')"
      >
        入站事件
        <span
          v-if="activeTab === 'inbound' && total"
          class="rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-primary"
        >
          {{ total }}
        </span>
      </button>
    </div>

    <!-- 来源面板 -->
    <div
      v-if="activeTab === 'sources'"
      class="overflow-hidden rounded-2xl border border-black/5 bg-white shadow-none dark:border-gray-800 dark:bg-gray-950/40"
    >
      <div v-if="loadingSources" class="px-4 py-16 text-center text-sm text-[#86868b]">加载来源…</div>
      <div
        v-else-if="!sources.length"
        class="mx-4 my-6 rounded-2xl border border-dashed border-black/10 py-12 text-center dark:border-gray-700"
      >
        <p class="text-sm font-medium text-[#1d1d1f] dark:text-gray-100">还没有事件来源</p>
        <p class="mt-1 text-xs text-[#86868b]">先新建一个来源，再配映射、试投，并把对接说明发给对方</p>
        <div class="mt-4 flex flex-col items-center gap-2">
          <button
            type="button"
            class="rounded-xl bg-primary px-3.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-primary-dark"
            @click="openCreate('form')"
          >
            新建来源
          </button>
          <button
            type="button"
            class="text-xs font-medium text-primary underline-offset-2 hover:underline"
            @click="openCreate('markdown')"
          >
            从配置模板开始
          </button>
        </div>
      </div>
      <div v-else class="overflow-x-auto">
        <table class="min-w-full divide-y divide-black/5 dark:divide-gray-800">
          <thead class="bg-[#f5f5f7]/80 dark:bg-gray-900/40">
            <tr class="text-left text-xs font-medium text-[#86868b]">
              <th class="px-4 py-2.5 font-medium">名称</th>
              <th class="px-4 py-2.5 font-medium">来源标识</th>
              <th class="px-4 py-2.5 font-medium">验签头</th>
              <th class="px-4 py-2.5 font-medium">状态</th>
              <th class="px-4 py-2.5 text-right font-medium">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-black/5 dark:divide-gray-800">
            <tr
              v-for="row in sources"
              :key="row.id"
              class="transition-colors hover:bg-black/[0.02] dark:hover:bg-gray-900/50"
            >
              <td class="px-4 py-3 text-sm font-medium text-[#1d1d1f] dark:text-gray-100">
                <router-link
                  :to="`/dashboard/event-sources/${row.id}`"
                  class="text-primary hover:opacity-80 dark:text-primary-bright"
                >
                  {{ row.name }}
                </router-link>
              </td>
              <td class="px-4 py-3 font-mono text-xs text-[#86868b] dark:text-gray-300">{{ row.source_key }}</td>
              <td class="px-4 py-3 font-mono text-xs text-[#86868b]">{{ row.verify_header }}</td>
              <td class="px-4 py-3">
                <span
                  class="inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium"
                  :class="
                    row.enabled
                      ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
                      : 'bg-black/[0.04] text-[#86868b] dark:bg-gray-800 dark:text-gray-400'
                  "
                >
                  {{ row.enabled ? '启用' : '停用' }}
                </span>
              </td>
              <td class="px-4 py-3 text-right text-sm">
                <button
                  type="button"
                  class="mr-3 font-medium text-primary hover:opacity-80 dark:text-primary-bright"
                  @click="router.push(`/dashboard/event-sources/${row.id}`)"
                >
                  配置
                </button>
                <button
                  type="button"
                  class="text-[#86868b] hover:text-[#1d1d1f] dark:hover:text-gray-200"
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
      <div class="rounded-2xl border border-black/5 bg-white p-4 shadow-none dark:border-gray-800 dark:bg-gray-950/40">
        <div class="grid gap-3 sm:grid-cols-3">
          <div>
            <label class="mb-1 block text-xs font-medium text-[#86868b]">关键字</label>
            <input
              v-model="keyword"
              type="search"
              placeholder="外部编号 / 单号 / 摘要"
              class="w-full rounded-xl border border-black/10 bg-white px-3 py-2 font-mono text-sm text-[#1d1d1f] shadow-none outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/20 dark:border-gray-700 dark:bg-gray-900"
              @keyup.enter="applyFilters"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-[#86868b]">来源标识</label>
            <input
              v-model="sourceKey"
              type="search"
              placeholder="筛选来源"
              class="w-full rounded-xl border border-black/10 bg-white px-3 py-2 font-mono text-sm text-[#1d1d1f] shadow-none outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/20 dark:border-gray-700 dark:bg-gray-900"
              @keyup.enter="applyFilters"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-[#86868b]">事件类型</label>
            <input
              v-model="typeFilter"
              type="search"
              placeholder="如：费用报销审核"
              class="w-full rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] shadow-none outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/20 dark:border-gray-700 dark:bg-gray-900"
              @keyup.enter="applyFilters"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-[#86868b]">状态</label>
            <select
              v-model="statusFilter"
              class="event-inbound-filter-select w-full rounded-xl border border-black/10 bg-white text-sm text-[#1d1d1f] shadow-none outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/20 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
            >
              <option v-for="opt in STATUS_OPTIONS" :key="opt.value || 'all'" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
          </div>
          <div class="flex items-end gap-2">
            <button
              type="button"
              class="rounded-xl bg-primary px-3.5 py-2 text-sm font-medium text-white shadow-none transition-colors hover:bg-primary-dark"
              @click="applyFilters"
            >
              筛选
            </button>
            <button
              type="button"
              class="rounded-xl border border-black/10 bg-white px-3.5 py-2 text-sm font-medium text-[#1d1d1f] shadow-none transition-colors hover:bg-black/[0.03] dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
              @click="loadEvents"
            >
              刷新
            </button>
          </div>
        </div>
      </div>

      <div class="overflow-hidden rounded-2xl border border-black/5 bg-white shadow-none dark:border-gray-800 dark:bg-gray-950/40">
        <div v-if="loadingEvents" class="px-4 py-16 text-center text-sm text-[#86868b]">加载事件…</div>
        <div
          v-else-if="!items.length"
          class="mx-4 my-6 rounded-2xl border border-dashed border-black/10 py-12 text-center text-sm text-[#86868b] dark:border-gray-700 dark:text-gray-400"
        >
          暂无入站事件
        </div>
        <template v-else>
          <div
            v-if="selectedIds.size"
            class="flex flex-wrap items-center gap-2 border-b border-black/5 bg-primary/[0.03] px-4 py-2.5 text-sm dark:border-gray-800 dark:bg-primary/10"
          >
            <span class="font-medium text-[#1d1d1f] dark:text-gray-100">
              已选 {{ selectedIds.size }} 条
            </span>
            <button
              type="button"
              class="rounded-lg border border-black/10 bg-white px-2.5 py-1 text-xs font-medium text-[#1d1d1f] transition-colors hover:bg-black/[0.03] dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
              @click="batchAction('replay')"
            >
              批量重放
            </button>
            <button
              type="button"
              class="rounded-lg border border-black/10 bg-white px-2.5 py-1 text-xs font-medium text-primary transition-colors hover:bg-black/[0.03] dark:border-gray-700 dark:bg-gray-900 dark:text-primary-bright"
              @click="batchAction('re-trigger')"
            >
              批量触发
            </button>
            <button
              type="button"
              class="rounded-lg border border-black/10 bg-white px-2.5 py-1 text-xs font-medium text-rose-600 transition-colors hover:bg-rose-50 dark:border-gray-700 dark:bg-gray-900 dark:text-rose-400"
              @click="batchAction('stop')"
            >
              批量停止
            </button>
            <button
              type="button"
              class="rounded-lg border border-black/10 bg-white px-2.5 py-1 text-xs font-medium text-rose-600 transition-colors hover:bg-rose-50 dark:border-gray-700 dark:bg-gray-900 dark:text-rose-400"
              @click="batchAction('delete')"
            >
              批量删除
            </button>
            <button
              type="button"
              class="ml-auto text-xs font-medium text-[#86868b] hover:text-[#1d1d1f] dark:text-gray-400 dark:hover:text-gray-200"
              @click="selectedIds = new Set()"
            >
              取消选择
            </button>
          </div>
          <div class="overflow-x-auto">
            <table class="min-w-full divide-y divide-black/5 dark:divide-gray-800">
              <thead class="bg-[#f5f5f7]/80 dark:bg-gray-900/40">
                <tr class="text-left text-xs font-medium text-[#86868b]">
                  <th class="w-10 px-4 py-2.5 font-medium">
                    <input
                      type="checkbox"
                      class="rounded border-black/20 text-primary"
                      :checked="allVisibleSelected"
                      @change="toggleSelectAll"
                    />
                  </th>
                  <th class="px-4 py-2.5 font-medium">时间</th>
                  <th class="px-4 py-2.5 font-medium">来源</th>
                  <th class="px-4 py-2.5 font-medium">类型</th>
                  <th class="px-4 py-2.5 font-medium">外部编号</th>
                  <th class="px-4 py-2.5 font-medium">状态</th>
                  <th class="px-4 py-2.5 font-medium">耗时</th>
                  <th class="px-4 py-2.5 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-black/5 dark:divide-gray-800">
                <tr
                  v-for="row in items"
                  :key="row.id"
                  class="transition-colors hover:bg-black/[0.02] dark:hover:bg-gray-900/50"
                >
                  <td class="px-4 py-3">
                    <input
                      type="checkbox"
                      class="rounded border-black/20 text-primary"
                      :checked="selectedIds.has(row.id)"
                      @change="toggleRowSelect(row.id)"
                    />
                  </td>
                  <td class="whitespace-nowrap px-4 py-3 text-sm text-[#1d1d1f] dark:text-gray-300">
                    {{ formatTime(row.created_at) }}
                  </td>
                  <td class="px-4 py-3 font-mono text-xs text-[#86868b] dark:text-gray-200">{{ row.source_key }}</td>
                  <td class="px-4 py-3 text-sm text-[#1d1d1f] dark:text-gray-100">{{ row.type }}</td>
                  <td
                    class="max-w-[12rem] truncate px-4 py-3 font-mono text-xs text-[#86868b]"
                    :title="row.external_id"
                  >
                    {{ row.external_id }}
                  </td>
                  <td class="px-4 py-3">
                    <span
                      class="inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium"
                      :class="statusClass(row.status)"
                    >
                      {{ statusLabel(row.status) }}
                    </span>
                    <p
                      v-if="(row.outcome_query_count ?? 0) > 0"
                      class="mt-0.5 text-[11px] text-[#86868b] dark:text-gray-400"
                    >
                      已查结局 {{ row.outcome_query_count }} 次
                    </p>
                  </td>
                  <td class="whitespace-nowrap px-4 py-3 text-sm text-[#1d1d1f] dark:text-gray-300">
                    {{ formatDispatchDuration(row.dispatch) }}
                    <p
                      v-if="row.dispatch?.finished_at"
                      class="mt-0.5 text-[11px] text-[#86868b] dark:text-gray-400"
                    >
                      结束 {{ formatTime(row.dispatch.finished_at) }}
                    </p>
                  </td>
                  <td class="whitespace-nowrap px-4 py-3 text-right text-sm">
                    <button
                      type="button"
                      class="mr-3 font-medium text-primary hover:opacity-80 dark:text-primary-bright"
                      @click="openDetail(row)"
                    >
                      详情
                    </button>
                    <button
                      v-if="canStop(row.status)"
                      type="button"
                      class="mr-3 font-medium text-rose-600 hover:text-rose-800 dark:text-rose-400"
                      @click="stopEvent(row)"
                    >
                      停止
                    </button>
                    <button
                      v-if="canReplay(row.status)"
                      type="button"
                      class="mr-3 font-medium text-amber-700 hover:text-amber-900 dark:text-amber-400"
                      @click="replay(row)"
                    >
                      重放
                    </button>
                    <button
                      type="button"
                      class="mr-3 font-medium text-primary hover:opacity-80 dark:text-primary-bright"
                      @click="retriggerEvent(row)"
                    >
                      触发
                    </button>
                    <button
                      v-if="canDelete(row.status)"
                      type="button"
                      class="font-medium text-rose-600 hover:text-rose-800 dark:text-rose-400"
                      @click="deleteEvent(row)"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div
            class="flex items-center justify-between border-t border-black/5 bg-black/[0.02] px-4 py-3 text-sm text-[#86868b] dark:border-gray-800 dark:bg-gray-900/40 dark:text-gray-400"
          >
            <span>共 {{ total }} 条 · 第 {{ page }} / {{ totalPages }} 页</span>
            <div class="flex gap-2">
              <button
                type="button"
                class="rounded-xl border border-black/5 bg-white px-2.5 py-1 text-xs font-medium shadow-none transition-colors hover:bg-black/[0.03] disabled:opacity-40 dark:border-gray-700 dark:bg-gray-900"
                :disabled="page <= 1"
                @click="page--; loadEvents()"
              >
                上一页
              </button>
              <button
                type="button"
                class="rounded-xl border border-black/5 bg-white px-2.5 py-1 text-xs font-medium shadow-none transition-colors hover:bg-black/[0.03] disabled:opacity-40 dark:border-gray-700 dark:bg-gray-900"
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

    <!-- 新建来源：表单 / Markdown -->
    <div
      v-if="showCreate"
      class="fixed inset-0 z-40 flex items-center justify-center bg-black/25 p-4 backdrop-blur-[2px]"
      @click.self="closeCreate"
    >
      <div
        class="flex max-h-[92vh] w-full flex-col overflow-hidden rounded-2xl border border-black/5 bg-white shadow-lg dark:border-gray-800 dark:bg-gray-950"
        :class="createMode === 'markdown' ? 'max-w-2xl' : 'max-w-lg'"
      >
        <div class="border-b border-black/5 px-5 py-4 dark:border-gray-800">
          <h2 class="text-lg font-semibold tracking-tight text-[#1d1d1f] dark:text-gray-100">新建事件来源</h2>
          <p class="mt-0.5 text-xs text-[#86868b]">
            {{
              createMode === 'markdown'
                ? '改模板里的占位符，预览通过后再创建；映射会进草稿'
                : '手填基本信息，创建后再到详情页配映射与试投'
            }}
          </p>
          <div class="mt-3 flex gap-1 rounded-xl bg-black/[0.04] p-1 dark:bg-gray-900">
            <button
              type="button"
              class="flex-1 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors"
              :class="
                createMode === 'form'
                  ? 'bg-white text-[#1d1d1f] shadow-none dark:bg-gray-800 dark:text-gray-100'
                  : 'text-[#86868b] hover:text-[#1d1d1f] dark:text-gray-400'
              "
              @click="createMode = 'form'; createMdPreview = null"
            >
              手填基本信息
            </button>
            <button
              type="button"
              class="flex-1 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors"
              :class="
                createMode === 'markdown'
                  ? 'bg-white text-[#1d1d1f] shadow-none dark:bg-gray-800 dark:text-gray-100'
                  : 'text-[#86868b] hover:text-[#1d1d1f] dark:text-gray-400'
              "
              @click="createMode = 'markdown'; applyMdPreset(createMdPresetId || 'starter')"
            >
              用配置模板
            </button>
          </div>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div v-if="createMode === 'form'" class="space-y-4">
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f] dark:text-gray-300">来源标识</label>
              <input
                v-model="form.source_key"
                type="text"
                placeholder="如 erp-orders"
                class="w-full rounded-xl border border-black/10 px-3 py-2 font-mono text-sm focus:border-primary/40 focus:outline-none focus:ring-2 focus:ring-primary/15 dark:border-gray-700 dark:bg-gray-900"
              />
              <p class="mt-1 text-xs text-[#86868b]">写入入站地址，创建后请勿轻易改名</p>
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f] dark:text-gray-300">显示名称</label>
              <input
                v-model="form.name"
                type="text"
                class="w-full rounded-xl border border-black/10 px-3 py-2 text-sm focus:border-primary/40 focus:outline-none focus:ring-2 focus:ring-primary/15 dark:border-gray-700 dark:bg-gray-900"
              />
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f] dark:text-gray-300">说明</label>
              <textarea
                v-model="form.description"
                rows="2"
                class="w-full rounded-xl border border-black/10 px-3 py-2 text-sm focus:border-primary/40 focus:outline-none focus:ring-2 focus:ring-primary/15 dark:border-gray-700 dark:bg-gray-900"
              />
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f] dark:text-gray-300">验签头</label>
              <input
                v-model="form.verify_header"
                type="text"
                class="w-full rounded-xl border border-black/10 px-3 py-2 font-mono text-sm focus:border-primary/40 focus:outline-none focus:ring-2 focus:ring-primary/15 dark:border-gray-700 dark:bg-gray-900"
              />
            </div>
            <label class="flex items-center gap-2 text-sm text-[#1d1d1f] dark:text-gray-300">
              <input v-model="form.enabled" type="checkbox" class="rounded border-black/20 text-primary" />
              创建后立即启用
            </label>
          </div>

          <div v-else class="space-y-4">
            <input
              ref="createMdFileInput"
              type="file"
              accept=".md,text/markdown,text/plain"
              class="hidden"
              @change="onCreateMdFileChange"
            />
            <div>
              <p class="mb-1.5 text-xs font-medium text-[#86868b]">选一个起点（点一下整份替换）</p>
              <div class="flex flex-wrap gap-2">
                <button
                  v-for="preset in mdPresets"
                  :key="preset.id"
                  type="button"
                  class="rounded-full border px-3 py-1 text-xs font-medium transition-colors"
                  :class="
                    createMdPresetId === preset.id
                      ? 'border-primary/30 bg-primary/10 text-primary dark:border-primary/40 dark:bg-primary/20 dark:text-primary-bright'
                      : 'border-black/10 bg-white text-[#86868b] hover:border-black/15 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-300'
                  "
                  :title="preset.description"
                  @click="applyMdPreset(preset.id)"
                >
                  {{ preset.label }}
                </button>
                <button
                  type="button"
                  class="rounded-full border border-dashed border-black/15 px-3 py-1 text-xs text-[#86868b] hover:border-black/25 dark:border-gray-600"
                  @click="createMdFileInput?.click()"
                >
                  从文件载入…
                </button>
              </div>
            </div>
            <textarea
              v-model="createMdText"
              rows="12"
              placeholder="配置 Markdown…"
              class="w-full rounded-xl border border-black/10 px-3 py-2 font-mono text-xs text-[#1d1d1f] dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
              @input="createMdPreview = null"
            />
            <label class="inline-flex items-center gap-2 text-sm text-[#1d1d1f] dark:text-gray-300">
              <input v-model="createMdUseAi" type="checkbox" class="rounded border-black/20 text-primary" />
              用 AI 整理半成品文稿（仅当你贴的是草稿时勾选）
            </label>

            <div
              v-if="createMdPreview"
              class="space-y-3 rounded-2xl border border-black/5 bg-black/[0.02] p-3 dark:border-gray-700 dark:bg-gray-900/60"
            >
              <h3 class="text-sm font-semibold tracking-tight text-[#1d1d1f] dark:text-gray-100">预览将创建的内容</h3>
              <dl class="grid gap-2 text-sm sm:grid-cols-2">
                <div>
                  <dt class="text-xs text-gray-500">来源标识</dt>
                  <dd class="font-mono text-gray-900 dark:text-gray-100">
                    {{ createPreviewDoc?.source_key || '—' }}
                  </dd>
                </div>
                <div>
                  <dt class="text-xs text-gray-500">显示名称</dt>
                  <dd class="text-gray-900 dark:text-gray-100">{{ createPreviewDoc?.name || '—' }}</dd>
                </div>
                <div>
                  <dt class="text-xs text-gray-500">启用</dt>
                  <dd class="text-gray-900 dark:text-gray-100">
                    {{ createPreviewDoc?.enabled ? '是' : '否' }}
                  </dd>
                </div>
                <div>
                  <dt class="text-xs text-gray-500">路由</dt>
                  <dd class="text-gray-900 dark:text-gray-100">{{ createPreviewRoutes.length }} 条</dd>
                </div>
              </dl>
              <div v-if="(createMdPreview.warnings || []).length">
                <p class="mb-1 text-xs font-medium text-amber-800 dark:text-amber-200">提示</p>
                <ul class="list-inside list-disc space-y-0.5 text-sm text-amber-900 dark:text-amber-100">
                  <li v-for="(w, i) in createMdPreview.warnings" :key="i">{{ w }}</li>
                </ul>
              </div>
            </div>
          </div>
        </div>

        <div class="flex flex-wrap justify-end gap-2 border-t border-black/5 bg-black/[0.02] px-5 py-3 dark:border-gray-800 dark:bg-gray-900/50">
          <button
            type="button"
            class="rounded-xl border border-black/5 bg-white px-3.5 py-2 text-sm font-medium text-[#1d1d1f] shadow-none transition-colors hover:bg-black/[0.03] dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
            @click="closeCreate"
          >
            取消
          </button>
          <template v-if="createMode === 'form'">
            <button
              type="button"
              class="rounded-xl bg-primary px-3.5 py-2 text-sm font-medium text-white shadow-none transition-opacity hover:opacity-90 disabled:opacity-50"
              :disabled="creating"
              @click="createSource"
            >
              {{ creating ? '创建中…' : '创建' }}
            </button>
          </template>
          <template v-else>
            <button
              type="button"
              class="rounded-xl border border-black/10 bg-white px-3.5 py-2 text-sm font-medium text-[#1d1d1f] shadow-none transition-colors hover:bg-black/[0.03] disabled:opacity-50 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-200"
              :disabled="createMdBusy || !createMdText.trim()"
              @click="runCreateMdPreview"
            >
              {{ createMdBusy && !createMdPreview ? '解析中…' : '预览' }}
            </button>
            <button
              type="button"
              class="rounded-xl bg-primary px-3.5 py-2 text-sm font-medium text-white shadow-none transition-opacity hover:opacity-90 disabled:opacity-50"
              :disabled="createMdBusy || !createMdPreview"
              @click="runCreateMdApply"
            >
              {{ createMdBusy && createMdPreview ? '创建中…' : '确认创建' }}
            </button>
          </template>
        </div>
      </div>
    </div>

    <!-- 事件详情 -->
    <div
      v-if="detail || detailLoading"
      class="fixed inset-0 z-40 flex items-center justify-center bg-black/25 p-4 backdrop-blur-[2px]"
      @click.self="clearDetail()"
    >
      <div class="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-black/5 bg-white shadow-lg dark:border-gray-800 dark:bg-gray-950">
        <div class="flex items-center justify-between border-b border-black/5 px-5 py-4 dark:border-gray-800">
          <div>
            <h2 class="text-lg font-semibold tracking-tight text-[#1d1d1f] dark:text-gray-100">事件详情</h2>
            <p v-if="detail" class="mt-0.5 text-xs text-[#86868b]">{{ statusLabel(detail.status) }}</p>
          </div>
          <button type="button" class="rounded-xl px-2 py-1 text-[#86868b] transition-colors hover:bg-black/[0.04] hover:text-[#1d1d1f]" @click="clearDetail()">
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
              <span class="text-xs text-gray-500">最后更新</span>
              <div>{{ formatTime(detail.updated_at || detail.created_at) }}</div>
            </div>
            <div>
              <span class="text-xs text-gray-500">首次入站</span>
              <div>{{ formatTime(detail.created_at) }}</div>
            </div>
          </div>
          <div>
            <div class="text-xs text-gray-500">摘要</div>
            <div class="mt-0.5">{{ detail.summary || '—' }}</div>
          </div>
          <div v-if="detail.dispatch" class="rounded-2xl border border-black/5 bg-black/[0.02] p-3 dark:border-gray-800 dark:bg-gray-900/50">
            <div class="mb-2 text-sm font-semibold tracking-tight text-[#1d1d1f] dark:text-gray-100">派发结局</div>
            <div class="grid grid-cols-2 gap-2 text-sm">
              <div>
                <span class="text-xs text-gray-500">状态</span>
                <div>{{ dispatchOutcomeStatusLabel(detail) }}</div>
              </div>
              <div>
                <span class="text-xs text-gray-500">运行编号</span>
                <div class="break-all font-mono text-xs">{{ detail.dispatch.run_id || '—' }}</div>
              </div>
              <div class="col-span-2">
                <span class="text-xs text-gray-500">结果</span>
                <div class="whitespace-pre-wrap">{{ detail.dispatch.output || detail.dispatch.summary || '—' }}</div>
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
                <span class="text-xs text-gray-500">耗时</span>
                <div>{{ formatDispatchDuration(detail.dispatch) }}</div>
              </div>
              <div>
                <span class="text-xs text-gray-500">开始时间</span>
                <div>{{ formatTime(detail.dispatch.started_at) }}</div>
              </div>
              <div>
                <span class="text-xs text-gray-500">结束时间</span>
                <div>{{ formatTime(detail.dispatch.finished_at) }}</div>
              </div>
            </div>
          </div>
          <div class="rounded-2xl border border-black/5 bg-black/[0.02] p-3 dark:border-gray-800 dark:bg-gray-900/50">
            <div class="mb-2 text-sm font-semibold tracking-tight text-[#1d1d1f] dark:text-gray-100">查结局记录</div>
            <p
              v-if="outcomeQueriesLoading"
              class="text-sm text-gray-500 dark:text-gray-400"
            >
              加载中…
            </p>
            <p
              v-else-if="(detail.outcome_query_count ?? 0) === 0 && outcomeQueries.length === 0"
              class="text-sm text-gray-500 dark:text-gray-400"
            >
              对方还没有用密钥轮询过这条事件的结局。
            </p>
            <div v-else class="overflow-x-auto">
              <table class="min-w-full text-left text-xs">
                <thead class="text-gray-500">
                  <tr>
                    <th class="pb-1 pr-3 font-medium">时间</th>
                    <th class="pb-1 pr-3 font-medium">结果</th>
                    <th class="pb-1 pr-3 font-medium">当时事件状态</th>
                    <th class="pb-1 pr-3 font-medium">来源 IP</th>
                    <th class="pb-1 font-medium">命中规则</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-black/5 dark:divide-gray-700/80">
                  <tr v-for="log in outcomeQueries" :key="log.id" class="text-gray-800 dark:text-gray-100">
                    <td class="whitespace-nowrap py-1.5 pr-3 text-gray-600 dark:text-gray-300">
                      {{ formatTime(log.created_at) }}
                    </td>
                    <td class="py-1.5 pr-3">{{ outcomeQueryResultLabel(log) }}</td>
                    <td class="py-1.5 pr-3">{{ log.event_status ? statusLabel(log.event_status) : '—' }}</td>
                    <td class="py-1.5 pr-3 font-mono">{{ log.client_ip || '—' }}</td>
                    <td class="py-1.5 font-mono text-gray-600 dark:text-gray-300">{{ log.matched_rule || '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
          <div v-if="detailResult" class="rounded-xl border border-black/5 bg-white p-3 dark:border-gray-800 dark:bg-gray-900/40">
            <div class="text-xs text-gray-500">预审结果</div>
            <div
              class="mt-1 max-w-none text-sm leading-relaxed text-[#1d1d1f] dark:text-gray-100"
              v-html="detailResult.html"
            ></div>
            <div v-if="detailResult.source" class="mt-2 text-[11px] text-[#86868b] dark:text-gray-400">
              溯源：{{ detailResult.source['单据编号'] || '—' }} · 流程 {{ detailResult.source['流程数字ID'] || '—' }}
              · 工作流 {{ detailResult.source['工作流ID'] || '—' }}
            </div>
            <details class="mt-2">
              <summary class="cursor-pointer text-xs text-gray-500">结果 JSON</summary>
              <pre class="mt-1 max-h-48 overflow-auto rounded-lg bg-gray-50 p-2 font-mono text-xs dark:bg-gray-900">{{ detailResult.raw }}</pre>
            </details>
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
          <div class="flex justify-end gap-2 border-t border-black/5 pt-3 dark:border-gray-800">
            <button
              v-if="canStop(detail.status)"
              type="button"
              class="rounded-xl bg-rose-600 px-3.5 py-2 text-sm font-medium text-white shadow-none transition-opacity hover:opacity-90"
              @click="stopEvent(detail)"
            >
              停止
            </button>
            <button
              v-if="canReplay(detail.status)"
              type="button"
              class="rounded-xl bg-amber-600 px-3.5 py-2 text-sm font-medium text-white shadow-none transition-opacity hover:opacity-90"
              @click="replay(detail)"
            >
              重放
            </button>
            <button
              type="button"
              class="rounded-xl border border-black/5 bg-white px-3.5 py-2 text-sm font-medium text-primary shadow-none dark:border-gray-700 dark:bg-gray-900 dark:text-primary-bright"
              @click="retriggerEvent(detail)"
            >
              触发
            </button>
            <button
              v-if="canDelete(detail.status)"
              type="button"
              class="rounded-xl border border-rose-200 bg-white px-3.5 py-2 text-sm font-medium text-rose-600 shadow-none dark:border-rose-900 dark:bg-gray-900 dark:text-rose-400"
              @click="deleteEvent(detail)"
            >
              删除
            </button>
            <button
              type="button"
              class="rounded-xl border border-black/5 bg-white px-3.5 py-2 text-sm font-medium text-[#1d1d1f] shadow-none dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
              @click="clearDetail()"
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
  </div>
</template>

<style scoped>
/*
 * 入站筛选「状态」原生 select：与左侧「来源标识」输入框同高（py-2 + text-sm ≈ 38px）。
 * 关掉 UA 箭头与默认内边距，避免比 input 矮一截。
 */
.event-inbound-filter-select {
  appearance: none;
  -webkit-appearance: none;
  height: 38px;
  padding: 0 2rem 0 0.75rem;
  line-height: 1.25rem;
  cursor: pointer;
  background-image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' fill='none' viewBox='0 0 24 24' stroke='%236b7280' stroke-width='2'><path stroke-linecap='round' stroke-linejoin='round' d='M6 9l6 6 6-6'/></svg>");
  background-repeat: no-repeat;
  background-position: right 0.625rem center;
  background-size: 0.875rem;
}
</style>
