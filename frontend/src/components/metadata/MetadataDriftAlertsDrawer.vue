<script setup lang="ts">
import {
  ArrowPathIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  CircleStackIcon,
  ExclamationTriangleIcon,
  InboxIcon,
  InformationCircleIcon,
  MagnifyingGlassIcon,
  XMarkIcon,
} from '@heroicons/vue/24/outline'
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import Modal from '@/components/Modal.vue'
import ConfirmModal from '@/components/ConfirmModal.vue'
import { useToast } from '@/composables/useToast'
import { useUser } from '@/composables/useUser'
import { metadataApi, type MetaDriftAlert, type AnalyzeColumnResult, type AnalyzeUpdateCommentResult } from '@/api/metadata'
import { createSseLineParser } from '@/utils/chartRenderer'

const props = defineProps<{
  show?: boolean
  visible?: boolean
  isGlobal?: boolean
  datasets?: any[]
  dataset?: any
  datasetId?: number
  datasetName?: string
  dataSource?: string
  datasetStatus?: number
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'resolved'): void
}>()

const { showToast } = useToast()
const { hasPermission } = useUser()
const canEdit = computed(() => hasPermission('element:metadata:edit'))

const isVisible = computed(() => props.show ?? props.visible ?? false)
const isGlobalMode = computed(() => Boolean(props.isGlobal || (!props.dataset && !props.datasetId)))

const targetDatasetId = computed(() => props.datasetId || props.dataset?.id || 0)
const targetDatasetName = computed(() => props.datasetName || props.dataset?.display_name || props.dataset?.name || '')
const targetDatasetStatus = computed(() => {
  if (typeof props.datasetStatus === 'number') return props.datasetStatus
  if (typeof props.dataset?.status === 'number') return props.dataset.status
  return 1
})
const isDatasetDisabled = computed(() => !isGlobalMode.value && targetDatasetStatus.value !== 1)
const targetDataSource = computed(() => props.dataSource || props.dataset?.data_source || '')

const loading = ref(false)
const fetchError = ref('')
const alerts = ref<MetaDriftAlert[]>([])
const activeTab = ref<'pending' | 'ignored' | 'all'>('pending')
const selectedAlertIds = ref<number[]>([])
const selectedDatasetFilter = ref<number | 'all'>('all')
const processingId = ref<number | null>(null)
const expandedSamples = ref<Record<number, boolean>>({})

const isBatchProcessing = ref(false)
const showRulePanel = ref(false)
const batchMenuOpen = ref(false)
const batchMenuRef = ref<HTMLElement | null>(null)

const handleBatchMenuOutsideClick = (event: MouseEvent) => {
  if (!batchMenuOpen.value) return
  const root = batchMenuRef.value
  if (!root || !root.contains(event.target as Node)) {
    batchMenuOpen.value = false
  }
}
const handleBatchMenuKeydown = (event: KeyboardEvent) => {
  if (event.key !== 'Escape' || !batchMenuOpen.value) return
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  batchMenuOpen.value = false
}
onMounted(() => {
  document.addEventListener('click', handleBatchMenuOutsideClick)
  // document 冒泡阶段早于 Modal 的 window 监听，消费 Esc + preventDefault() 防止收起批量菜单时误关底层抽屉
  document.addEventListener('keydown', handleBatchMenuKeydown)
})

// 仅「非删除类」差异允许忽略：物理新增字段 / 类型不匹配 / 备注缺失。
// 字段缺失与整表缺失（删除类）必须显式处理，不提供忽略入口。
const IGNORABLE_DRIFT_TYPES = new Set(['new_in_db', 'type_mismatch', 'missing_comment'])
const DRIFT_TYPE_SHORT_LABELS: Record<string, string> = {
  table_missing_in_db: '整表缺失',
  missing_in_db: '字段缺失',
  type_mismatch: '类型不匹配',
  new_in_db: '物理新增字段',
  missing_comment: '备注缺失',
}
const isIgnorableType = (driftType: string) => IGNORABLE_DRIFT_TYPES.has(driftType)
const isDeletionType = (driftType: string) => driftType === 'missing_in_db' || driftType === 'table_missing_in_db'
const driftTypeShortLabel = (driftType: string) => DRIFT_TYPE_SHORT_LABELS[driftType] || driftType
const DRIFT_BADGE_CLASS: Record<string, string> = {
  new_in_db: 'border-sky-200/70 bg-sky-50 text-sky-700 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-300',
  type_mismatch: 'border-amber-200/70 bg-amber-50 text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300',
  missing_comment: 'border-teal-200/70 bg-teal-50 text-teal-700 dark:border-teal-500/30 dark:bg-teal-500/10 dark:text-teal-300',
  missing_in_db: 'border-red-200/70 bg-red-50 text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300',
  table_missing_in_db: 'border-rose-200/80 bg-rose-50 text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300',
}
const driftBadgeClass = (driftType: string) =>
  DRIFT_BADGE_CLASS[driftType] || 'border-slate-200/70 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300'
const statusBadgeClass = (status: number) => {
  if (status === 0) return 'border-amber-200/70 bg-amber-50 text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300'
  if (status === 1) return 'border-emerald-200/70 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300'
  if (status === 3 || status === 4) return 'border-slate-200/80 bg-slate-50 text-slate-500 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-400'
  return 'border-slate-200/80 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300'
}
const statusLabel = (status: number) =>
  status === 0 ? '待处理' : status === 1 ? '已处置' : status === 2 ? '已忽略' : status === 3 ? '已失效' : status === 4 ? '已消失' : '未知'
const sourceLabel = (alert: MetaDriftAlert) => (alert.source === 'runtime' ? '运行时反哺' : '结构巡检')
const alertDatasetName = (alert: MetaDriftAlert) =>
  alert.dataset_name || targetDatasetName.value || `数据集 #${alert.dataset_id}`

type DriftTypeFilterKey = 'table_missing_in_db' | 'missing_in_db' | 'type_mismatch' | 'new_in_db' | 'missing_comment'
type DriftTypeFilter = 'all' | DriftTypeFilterKey
interface TypeFilterOptionDef {
  key: DriftTypeFilterKey
  label: string
  dotClass: string
  activeClass: string
}
const TYPE_FILTER_DEFS: TypeFilterOptionDef[] = [
  { key: 'new_in_db', label: '新增字段', dotClass: 'bg-sky-500', activeClass: 'bg-sky-50 font-semibold text-sky-700 ring-1 ring-inset ring-sky-200 dark:bg-sky-500/15 dark:text-sky-300 dark:ring-sky-500/30' },
  { key: 'type_mismatch', label: '类型不匹配', dotClass: 'bg-amber-500', activeClass: 'bg-amber-50 font-semibold text-amber-700 ring-1 ring-inset ring-amber-200 dark:bg-amber-500/15 dark:text-amber-300 dark:ring-amber-500/30' },
  { key: 'missing_comment', label: '备注缺失', dotClass: 'bg-teal-500', activeClass: 'bg-teal-50 font-semibold text-teal-700 ring-1 ring-inset ring-teal-200 dark:bg-teal-500/15 dark:text-teal-300 dark:ring-teal-500/30' },
  { key: 'missing_in_db', label: '字段缺失', dotClass: 'bg-red-500', activeClass: 'bg-red-50 font-semibold text-red-700 ring-1 ring-inset ring-red-200 dark:bg-red-500/15 dark:text-red-300 dark:ring-red-500/30' },
  { key: 'table_missing_in_db', label: '整表缺失', dotClass: 'bg-rose-500', activeClass: 'bg-rose-50 font-semibold text-rose-700 ring-1 ring-inset ring-rose-200 dark:bg-rose-500/15 dark:text-rose-300 dark:ring-rose-500/30' },
]
const alertTargetName = (alert: MetaDriftAlert) =>
  alert.drift_type === 'table_missing_in_db' ? alert.table_name : `${alert.table_name}.${alert.column_name}`
const formatAlertTime = (value?: string | null) => (value ? new Date(value).toLocaleString() : '未知')
const RESOLVED_NOTE_BY_DRIFT: Record<string, string> = {
  new_in_db: '已收录到元数据',
  type_mismatch: '已同步物理类型',
  missing_comment: '已补充备注',
  missing_in_db: '已从元数据下线',
  table_missing_in_db: '已从元数据下线',
}
const resolvedNote = (driftType: string) => RESOLVED_NOTE_BY_DRIFT[driftType] || '已处置'
const apiErrorText = (err: any, fallback: string) => {
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length > 0) {
    return detail.map((item: any) => item?.msg || String(item)).join('；')
  }
  return err?.response?.data?.message || err?.message || fallback
}

const isSelectableAlert = (alert: MetaDriftAlert) => {
  if (activeTab.value === 'pending') return alert.status === 0 && isIgnorableType(alert.drift_type)
  if (activeTab.value === 'ignored') return alert.status === 2
  return false
}

const datasetCount = computed(() => (props.datasets ? props.datasets.length : 0))
const scopeSummary = computed(() => {
  if (isGlobalMode.value) {
    return datasetCount.value > 0 ? `全量数据集巡检 · 共 ${datasetCount.value} 个数据集` : '全量数据集巡检'
  }
  return targetDataSource.value ? `数据源 ${targetDataSource.value}` : '单数据集巡检'
})
const ruleHintText = computed(() => {
  if (activeTab.value === 'ignored') return '已忽略的差异持续存在期间不再提示；差异消失后忽略自动失效，再次出现将重新提示。'
  if (activeTab.value === 'all') return '待处理、已忽略、已处置与自动失效/关闭的全部漂移记录。'
  return '新增字段、类型不匹配、备注缺失可忽略，差异持续存在期间不再提示；字段缺失 / 整表缺失必须处理。'
})

// --- 流式巡检控制台状态 ---
interface LogEntry {
  event: string
  stage: string
  message: string
  progress?: number
  error_detail?: string
  elapsed_ms?: number
}

const showInspectionConsole = ref(false)
const isInspecting = ref(false)
const inspectionStatus = ref<'idle' | 'running' | 'completed' | 'failed' | 'disconnected'>('idle')
const inspectionProgress = ref(0)
const inspectionStage = ref('')
const inspectionMessage = ref('')
const inspectionLogs = ref<LogEntry[]>([])
const inspectionElapsedSeconds = ref(0)
const inspectionLogRef = ref<HTMLElement | null>(null)

let inspectionAbortController: AbortController | null = null
let inspectionTimerInterval: ReturnType<typeof setInterval> | null = null

const startInspectionTimer = () => {
  inspectionElapsedSeconds.value = 0
  clearInterval(inspectionTimerInterval!)
  inspectionTimerInterval = setInterval(() => {
    if (inspectionStatus.value === 'running') {
      inspectionElapsedSeconds.value++
    }
  }, 1000)
}

const stopInspectionTimer = () => {
  if (inspectionTimerInterval) {
    clearInterval(inspectionTimerInterval)
    inspectionTimerInterval = null
  }
}

const scrollInspectionToBottom = () => {
  nextTick(() => {
    if (inspectionLogRef.value) {
      inspectionLogRef.value.scrollTop = inspectionLogRef.value.scrollHeight
    }
  })
}

const startInspection = async () => {
  if (!isGlobalMode.value && !targetDatasetId.value) return

  showInspectionConsole.value = true
  inspectionAbortController?.abort()
  const controller = new AbortController()
  inspectionAbortController = controller

  isInspecting.value = true
  inspectionStatus.value = 'running'
  inspectionProgress.value = 0
  inspectionStage.value = 'queued'
  inspectionMessage.value = isGlobalMode.value ? '正在启动全库批量巡检任务...' : '正在启动单数据集巡检任务...'
  inspectionLogs.value = []
  startInspectionTimer()

  try {
    let taskId = ''
    let streamUrl = ''

    if (isGlobalMode.value) {
      const res = await metadataApi.triggerAllDatasetsInspection()
      taskId = res.data.task_id
      streamUrl = `/api/portal/metadata/inspect/${taskId}/events`
    } else {
      const dId = targetDatasetId.value
      const res = await metadataApi.triggerInspection(dId)
      taskId = res.data.task_id
      streamUrl = `/api/portal/metadata/datasets/${dId}/inspect/${taskId}/events`
    }

    // 凭据由同源 HttpOnly Cookie 自动携带（fetch 默认 same-origin）
    const headers: Record<string, string> = { Accept: 'text/event-stream' }

    const response = await fetch(streamUrl, {
      headers,
      credentials: 'include',
      signal: controller.signal,
    })

    if (!response.ok) throw new Error(`巡检任务连接失败（${response.status}）`)
    if (!response.body) throw new Error('巡检服务未返回数据流')

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    const parser = createSseLineParser()
    let terminalReceived = false

    const applyEvent = (dataStr: string) => {
      if (!dataStr || dataStr === '[DONE]') return
      try {
        const item: LogEntry = JSON.parse(dataStr)
        inspectionLogs.value.push(item)
        if (item.stage) inspectionStage.value = item.stage
        if (item.message) inspectionMessage.value = item.message
        if (typeof item.progress === 'number') inspectionProgress.value = item.progress

        if (item.event === 'completed' || item.event === 'failed') {
          terminalReceived = true
          inspectionStatus.value = item.event
          isInspecting.value = false
          stopInspectionTimer()
          if (item.event === 'completed') {
            // 巡检完成后自动收起日志面板，让差异列表回到主视区；失败/中断保留日志便于排查
            showInspectionConsole.value = false
            showToast(isGlobalMode.value ? '全量巡检完成，已刷新全局差异大盘' : '物理巡检完成，已刷新最新差异列表', 'success')
            fetchAlerts()
            emit('resolved')
          }
        }
        scrollInspectionToBottom()
      } catch (e) {
        console.warn('Failed to parse SSE line', dataStr, e)
      }
    }

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      for (const dataStr of parser.feed(decoder.decode(value, { stream: true }))) {
        applyEvent(dataStr)
      }
      if (terminalReceived) break
    }
    for (const dataStr of parser.flush()) {
      applyEvent(dataStr)
    }

    if (!terminalReceived && !controller.signal.aborted) {
      inspectionStatus.value = 'disconnected'
      inspectionMessage.value = '巡检日志连接意外中断'
      isInspecting.value = false
      stopInspectionTimer()
    }
  } catch (err: any) {
    if (controller.signal.aborted) return
    inspectionStatus.value = 'failed'
    inspectionMessage.value = err.message || '巡检启动失败'
    isInspecting.value = false
    stopInspectionTimer()
    showToast(err.message || '巡检启动失败', 'error')
  }
}

const abortInspection = () => {
  inspectionAbortController?.abort()
  inspectionAbortController = null
  isInspecting.value = false
  inspectionStatus.value = 'failed'
  inspectionMessage.value = '已由管理员中止巡检'
  stopInspectionTimer()
}

onUnmounted(() => {
  document.removeEventListener('click', handleBatchMenuOutsideClick)
  document.removeEventListener('keydown', handleBatchMenuKeydown)
  inspectionAbortController?.abort()
  inspectionAbortController = null
  stopInspectionTimer()
})

// 确认弹窗状态配置
interface ConfirmState {
  title: string
  message: string
  confirmText: string
  cancelText?: string
  type: 'danger' | 'primary' | 'warning'
  loading: boolean
  action: () => Promise<void>
}

const confirmModal = ref<ConfirmState | null>(null)

const triggerConfirm = (config: {
  title: string
  message: string
  confirmText?: string
  cancelText?: string
  type?: 'danger' | 'primary' | 'warning'
  action: () => Promise<void>
}) => {
  confirmModal.value = {
    title: config.title,
    message: config.message,
    confirmText: config.confirmText || '确认',
    cancelText: config.cancelText || '取消',
    type: config.type || 'primary',
    loading: false,
    action: config.action,
  }
}

const handleConfirmModalConfirm = async () => {
  if (!confirmModal.value) return
  confirmModal.value.loading = true
  try {
    await confirmModal.value.action()
    confirmModal.value = null
  } catch (err: any) {
    showToast(apiErrorText(err, '操作失败'), 'error')
    if (confirmModal.value) {
      confirmModal.value.loading = false
    }
  }
}

const notifyBatchResult = (body: any, fallbackSuccess: string) => {
  const payload = body?.data || {}
  const message = body?.message || fallbackSuccess
  const processed = Number(payload?.processed_count ?? 0)
  const failed = Number(payload?.failed_count ?? 0)
  const skipped = Number(payload?.skipped_count ?? 0)
  if (failed > 0 && processed === 0) {
    showToast(message, 'error')
  } else if (failed > 0 || skipped > 0 || processed === 0) {
    showToast(message, 'warning')
  } else {
    showToast(message, 'success')
  }
}

const selectedTypeFilter = ref<DriftTypeFilter>('all')
const searchKeyword = ref<string>('')

const pendingCount = computed(() => alerts.value.filter(a => a.status === 0).length)
const ignoredCount = computed(() => alerts.value.filter(a => a.status === 2).length)
const totalAlertsCount = computed(() => alerts.value.length)
const tabAlerts = computed(() => {
  if (activeTab.value === 'pending') return alerts.value.filter(a => a.status === 0)
  if (activeTab.value === 'ignored') return alerts.value.filter(a => a.status === 2)
  return alerts.value
})

const pendingMissingTableCount = computed(() => {
  return alerts.value.filter(a => a.status === 0 && a.drift_type === 'table_missing_in_db').length
})

const pendingNewCount = computed(() => {
  return alerts.value.filter(a => a.status === 0 && a.drift_type === 'new_in_db').length
})

const pendingMissingCount = computed(() => {
  return alerts.value.filter(a => a.status === 0 && a.drift_type === 'missing_in_db').length
})

const pendingMismatchCount = computed(() => {
  return alerts.value.filter(a => a.status === 0 && a.drift_type === 'type_mismatch').length
})

const hasQuickBatchActions = computed(() =>
  (pendingNewCount.value > 0 && (selectedTypeFilter.value === 'all' || selectedTypeFilter.value === 'new_in_db')) ||
  (pendingMismatchCount.value > 0 && (selectedTypeFilter.value === 'all' || selectedTypeFilter.value === 'type_mismatch')) ||
  (pendingMissingCount.value > 0 && (selectedTypeFilter.value === 'all' || selectedTypeFilter.value === 'missing_in_db')) ||
  (pendingMissingTableCount.value > 0 && (selectedTypeFilter.value === 'all' || selectedTypeFilter.value === 'table_missing_in_db'))
)

const typeFilterOptions = computed(() =>
  TYPE_FILTER_DEFS.map(def => ({
    ...def,
    count: tabAlerts.value.filter(a => a.drift_type === def.key).length,
  })).filter(opt => opt.count > 0 || selectedTypeFilter.value === opt.key)
)

const toggleTypeFilter = (key: DriftTypeFilterKey) => {
  selectedTypeFilter.value = selectedTypeFilter.value === key ? 'all' : key
}

watch(hasQuickBatchActions, hasActions => {
  if (!hasActions) batchMenuOpen.value = false
})

const filteredAlerts = computed(() => {
  let list = tabAlerts.value
  if (selectedTypeFilter.value !== 'all') {
    list = list.filter(a => a.drift_type === selectedTypeFilter.value)
  }
  if (searchKeyword.value.trim()) {
    const kw = searchKeyword.value.trim().toLowerCase()
    list = list.filter(a => {
      const matchTable = (a.table_name || '').toLowerCase().includes(kw)
      const matchCol = (a.column_name || '').toLowerCase().includes(kw)
      const matchDs = (a.dataset_name || '').toLowerCase().includes(kw)
      return matchTable || matchCol || matchDs
    })
  }
  return list
})

const selectableAlerts = computed(() => filteredAlerts.value.filter(isSelectableAlert))
const selectedAlerts = computed(() => selectableAlerts.value.filter(a => selectedAlertIds.value.includes(a.id)))
const allSelectableSelected = computed(() =>
  selectableAlerts.value.length > 0 && selectedAlerts.value.length === selectableAlerts.value.length
)
const selectAllIndeterminate = computed(() =>
  selectedAlerts.value.length > 0 && selectedAlerts.value.length < selectableAlerts.value.length
)
const isAlertSelected = (id: number) => selectedAlertIds.value.includes(id)

const toggleSelectAlert = (id: number, event: Event) => {
  const checked = (event.target as HTMLInputElement).checked
  if (checked) {
    if (!selectedAlertIds.value.includes(id)) {
      selectedAlertIds.value = [...selectedAlertIds.value, id]
    }
  } else {
    selectedAlertIds.value = selectedAlertIds.value.filter(x => x !== id)
  }
}

const toggleSelectAll = (event: Event) => {
  const checked = (event.target as HTMLInputElement).checked
  selectedAlertIds.value = checked ? selectableAlerts.value.map(a => a.id) : []
}

const switchTab = (tab: 'pending' | 'ignored' | 'all') => {
  if (activeTab.value === tab) return
  activeTab.value = tab
  selectedTypeFilter.value = 'all'
  searchKeyword.value = ''
  selectedAlertIds.value = []
}

const resetFilters = () => {
  selectedTypeFilter.value = 'all'
  selectedDatasetFilter.value = 'all'
  searchKeyword.value = ''
  selectedAlertIds.value = []
}

const getFilterTypeName = (type: string) =>
  type === 'all' ? '全部' : DRIFT_TYPE_SHORT_LABELS[type] || type

let fetchAlertsSeq = 0
const fetchAlerts = async () => {
  const seq = ++fetchAlertsSeq
  loading.value = true
  fetchError.value = ''
  try {
    if (isGlobalMode.value) {
      const filterDs = selectedDatasetFilter.value === 'all' ? undefined : Number(selectedDatasetFilter.value)
      const res = await metadataApi.getAllDriftAlerts({
        dataset_id: filterDs,
      })
      if (seq !== fetchAlertsSeq || !isVisible.value) return
      alerts.value = res.data || []
    } else {
      const dId = targetDatasetId.value
      if (!dId) return
      const res = await metadataApi.getDatasetDriftAlerts(dId)
      if (seq !== fetchAlertsSeq || !isVisible.value) return
      alerts.value = res.data || []
    }
  } catch (err: any) {
    if (seq !== fetchAlertsSeq || !isVisible.value) return
    console.error('Failed to fetch drift alerts', err)
    alerts.value = []
    fetchError.value = apiErrorText(err, '读取 Schema 差异列表失败')
  } finally {
    if (seq === fetchAlertsSeq) {
      loading.value = false
    }
  }
}

let batchActionToken = 0
const beginBatchAction = () => {
  const token = ++batchActionToken
  isBatchProcessing.value = true
  return token
}
const endBatchAction = (token: number) => {
  if (token === batchActionToken) {
    isBatchProcessing.value = false
  }
}

const toggleSample = (id: number) => {
  expandedSamples.value[id] = !expandedSamples.value[id]
}

// --- AI 语义分析 + 可编辑收录预览 ---
interface AddColumnPreviewState {
  alert: MetaDriftAlert
  analysis: AnalyzeColumnResult | null
  analyzing: boolean
  analysisError: string
}

const addColumnModal = ref(false)
const addColumnCurrent = ref<AddColumnPreviewState | null>(null)
const addColTerm = ref('')
const addColDescription = ref('')
const addColSynonymsInput = ref('')
let addColumnPreviewSeq = 0

const openAddColumnPreview = async (alert: MetaDriftAlert) => {
  const seq = ++addColumnPreviewSeq
  addColumnCurrent.value = { alert, analysis: null, analyzing: true, analysisError: '' }
  addColTerm.value = ''
  addColDescription.value = ''
  addColSynonymsInput.value = ''
  addColumnModal.value = true
  try {
    const res = await metadataApi.analyzeNewColumn(alert.id, true)
    if (seq !== addColumnPreviewSeq || !addColumnCurrent.value || addColumnCurrent.value.alert.id !== alert.id) return
    const data = res.data
    addColumnCurrent.value.analysis = data
    addColTerm.value = data.term || ''
    addColDescription.value = data.description || ''
    addColSynonymsInput.value = (data.synonyms || []).join('，')
    addColumnCurrent.value.analyzing = false
  } catch (e: any) {
    if (seq !== addColumnPreviewSeq || !addColumnCurrent.value || addColumnCurrent.value.alert.id !== alert.id) return
    addColumnCurrent.value.analyzing = false
    addColumnCurrent.value.analysisError = apiErrorText(e, 'AI 语义分析失败')
  }
}

const resetAddColumnState = () => {
  addColumnPreviewSeq += 1
  addColumnModal.value = false
  addColumnCurrent.value = null
}

const confirmAddColumn = async () => {
  const cur = addColumnCurrent.value
  if (!cur) return
  const alertId = cur.alert.id
  if (processingId.value === alertId) return
  const seq = addColumnPreviewSeq
  processingId.value = alertId
  try {
    const synonyms = addColSynonymsInput.value
      .split(/[,，;；\s]+/)
      .map(s => s.trim())
      .filter(Boolean)
    const res = await metadataApi.resolveDriftAlert(cur.alert.id, 'add_column', {
      term: addColTerm.value.trim(),
      description: addColDescription.value.trim(),
      synonyms,
    })
    showToast(res.data?.message || '已收录新增字段', 'success')
    if (seq === addColumnPreviewSeq && addColumnCurrent.value?.alert.id === alertId) {
      resetAddColumnState()
    }
    if (isVisible.value) await fetchAlerts()
    emit('resolved')
  } catch (e: any) {
    showToast(apiErrorText(e, '收录失败'), 'error')
  } finally {
    if (processingId.value === alertId) processingId.value = null
  }
}

const closeAddColumn = () => {
  // 提交中禁止关闭，防止旧请求成功回调误关/覆盖后续打开的新弹窗
  if (addColumnCurrent.value && processingId.value === addColumnCurrent.value.alert.id) return
  resetAddColumnState()
}

// --- 备注缺失字段 AI 补充分析 + 可编辑预览 ---
interface UpdateCommentPreviewState {
  alert: MetaDriftAlert
  analysis: AnalyzeUpdateCommentResult | null
  analyzing: boolean
  analysisError: string
}

const updateCommentModal = ref(false)
const updateCommentCurrent = ref<UpdateCommentPreviewState | null>(null)
const updateCommentDesc = ref('')
const updateCommentSynonymsInput = ref('')
let updateCommentPreviewSeq = 0

const openUpdateCommentPreview = async (alert: MetaDriftAlert) => {
  const seq = ++updateCommentPreviewSeq
  updateCommentCurrent.value = { alert, analysis: null, analyzing: true, analysisError: '' }
  updateCommentDesc.value = ''
  updateCommentSynonymsInput.value = ''
  updateCommentModal.value = true
  try {
    const res = await metadataApi.analyzeUpdateComment(alert.id, true)
    if (seq !== updateCommentPreviewSeq || !updateCommentCurrent.value || updateCommentCurrent.value.alert.id !== alert.id) return
    const data = res.data
    updateCommentCurrent.value.analysis = data
    updateCommentDesc.value = data.description || ''
    updateCommentSynonymsInput.value = (data.synonyms || []).join('，')
    updateCommentCurrent.value.analyzing = false
  } catch (e: any) {
    if (seq !== updateCommentPreviewSeq || !updateCommentCurrent.value || updateCommentCurrent.value.alert.id !== alert.id) return
    updateCommentCurrent.value.analyzing = false
    updateCommentCurrent.value.analysisError = apiErrorText(e, '备注补充分析失败')
  }
}

const resetUpdateCommentState = () => {
  updateCommentPreviewSeq += 1
  updateCommentModal.value = false
  updateCommentCurrent.value = null
}

const confirmUpdateComment = async () => {
  const cur = updateCommentCurrent.value
  if (!cur) return
  const alertId = cur.alert.id
  if (processingId.value === alertId) return
  const seq = updateCommentPreviewSeq
  processingId.value = alertId
  try {
    const synonyms = updateCommentSynonymsInput.value
      .split(/[,，;；\s]+/)
      .map(s => s.trim())
      .filter(Boolean)
    const res = await metadataApi.resolveDriftAlert(cur.alert.id, 'update_comment', {
      description: updateCommentDesc.value.trim(),
      synonyms,
    })
    showToast(res.data?.message || '已补充字段备注', 'success')
    if (seq === updateCommentPreviewSeq && updateCommentCurrent.value?.alert.id === alertId) {
      resetUpdateCommentState()
    }
    if (isVisible.value) await fetchAlerts()
    emit('resolved')
  } catch (e: any) {
    showToast(apiErrorText(e, '补充备注失败'), 'error')
  } finally {
    if (processingId.value === alertId) processingId.value = null
  }
}

const closeUpdateComment = () => {
  if (updateCommentCurrent.value && processingId.value === updateCommentCurrent.value.alert.id) return
  resetUpdateCommentState()
}

const handleResolve = (alert: MetaDriftAlert, action: 'drop_column' | 'add_column' | 'sync_type' | 'drop_table' | 'ignore' | 'update_comment') => {
  if (!canEdit.value) {
    showToast('需具备数据集编辑权限方可执行处置操作', 'warning')
    return
  }

  // add_column 走「AI 语义分析 + 可编辑预览」流程
  if (action === 'add_column') {
    openAddColumnPreview(alert)
    return
  }

  // update_comment 走「备注补充分析 + 可编辑预览」流程
  if (action === 'update_comment') {
    openUpdateCommentPreview(alert)
    return
  }

  let title = '确认操作'
  let message = ''
  let confirmText = '确认'
  let type: 'danger' | 'primary' | 'warning' = 'primary'

  const datasetLabel = alert.dataset_name ? `【${alert.dataset_name}】` : ''

  if (action === 'drop_table') {
    title = '确认下线缺失表'
    message = `确认从元数据${datasetLabel}中彻底下线整张数据表【${alert.table_name}】？\n下线后，AI 编排和查询将不再检索与使用该表及其下属字段。`
    confirmText = '确认下线整表'
    type = 'danger'
  } else if (action === 'drop_column') {
    title = '确认下线字段'
    message = `确认从元数据${datasetLabel}中下线字段【${alert.table_name}.${alert.column_name}】？\n下线后，AI 编排和查询将不再使用该字段。`
    confirmText = '确认下线'
    type = 'danger'
  } else if (action === 'sync_type') {
    title = '确认同步物理类型'
    message = `确认将字段【${alert.table_name}.${alert.column_name}】的元数据声明类型，自动校准为物理库实际类型？\n${alert.error_sample || ''}`
    confirmText = '确认同步'
    type = 'primary'
  } else {
    const typeLabel = driftTypeShortLabel(alert.drift_type)
    title = `忽略${typeLabel}差异`
    message = `确认忽略【${alertTargetName(alert)}】的${typeLabel}差异？\n忽略后，差异持续存在期间巡检遇到同一差异不再提示，差异消失后忽略自动失效；可随时在「已忽略」中取消忽略。`
    confirmText = '确认忽略'
    type = 'warning'
  }

  triggerConfirm({
    title,
    message,
    confirmText,
    type,
    action: async () => {
      processingId.value = alert.id
      try {
        const res = await metadataApi.resolveDriftAlert(alert.id, action)
        showToast(res.data?.message || '操作成功', 'success')
        selectedAlertIds.value = selectedAlertIds.value.filter(id => id !== alert.id)
        if (isVisible.value) await fetchAlerts()
        emit('resolved')
      } finally {
        if (processingId.value === alert.id) processingId.value = null
      }
    }
  })
}

const handleUnignore = async (alert: MetaDriftAlert) => {
  if (!canEdit.value) {
    showToast('需具备数据集编辑权限方可执行处置操作', 'warning')
    return
  }
  processingId.value = alert.id
  try {
    const res = await metadataApi.unignoreDriftAlert(alert.id)
    showToast(res.data?.message || '已取消忽略，已恢复为待处理项', 'success')
    selectedAlertIds.value = selectedAlertIds.value.filter(id => id !== alert.id)
    if (isVisible.value) await fetchAlerts()
    emit('resolved')
  } catch (err: any) {
    showToast(apiErrorText(err, '取消忽略失败'), 'error')
  } finally {
    if (processingId.value === alert.id) processingId.value = null
  }
}

const handleBatchIgnoreSelected = () => {
  if (!canEdit.value) {
    showToast('需具备数据集编辑权限方可执行批量处置操作', 'warning')
    return
  }
  const items = selectedAlerts.value
  if (items.length === 0) return
  triggerConfirm({
    title: '批量忽略差异',
    message: `确认忽略所选的 ${items.length} 项差异？\n忽略后，差异持续存在期间巡检命中这些差异将不再提示，差异消失后忽略自动失效；可在「已忽略」中随时单条或批量取消忽略。`,
    confirmText: `批量忽略 (${items.length})`,
    type: 'warning',
    action: async () => {
      const token = beginBatchAction()
      try {
        const alertIds = items.map(a => a.id)
        if (isGlobalMode.value) {
          const res = await metadataApi.batchResolveAllDriftAlerts({
            action: 'ignore',
            alert_ids: alertIds,
          })
          notifyBatchResult(res.data, '批量忽略成功')
        } else {
          const res = await metadataApi.batchResolveDriftAlerts(targetDatasetId.value, {
            action: 'ignore',
            alert_ids: alertIds,
          })
          notifyBatchResult(res.data, '批量忽略成功')
        }
        selectedAlertIds.value = []
        if (isVisible.value) await fetchAlerts()
        emit('resolved')
      } finally {
        endBatchAction(token)
      }
    }
  })
}

const handleBatchUnignoreSelected = () => {
  if (!canEdit.value) {
    showToast('需具备数据集编辑权限方可执行批量处置操作', 'warning')
    return
  }
  const items = selectedAlerts.value
  if (items.length === 0) return
  triggerConfirm({
    title: '批量取消忽略',
    message: `确认取消忽略所选的 ${items.length} 项差异？\n取消后将恢复为待处理项，重新计入待处理数量；后续巡检也会正常提示。`,
    confirmText: `取消忽略 (${items.length})`,
    type: 'primary',
    action: async () => {
      const token = beginBatchAction()
      try {
        const res = await metadataApi.batchUnignoreDriftAlerts({ alert_ids: items.map(a => a.id) })
        notifyBatchResult(res.data, '已取消忽略，已恢复为待处理')
        selectedAlertIds.value = []
        if (isVisible.value) await fetchAlerts()
        emit('resolved')
      } finally {
        endBatchAction(token)
      }
    }
  })
}

const handleBatchResolve = (action: 'drop_column' | 'add_column' | 'sync_type' | 'drop_table', driftType: string) => {
  batchMenuOpen.value = false
  if (!canEdit.value) {
    showToast('需具备数据集编辑权限方可执行批量处置操作', 'warning')
    return
  }

  const countByDrift: Record<string, number> = {
    table_missing_in_db: pendingMissingTableCount.value,
    new_in_db: pendingNewCount.value,
    type_mismatch: pendingMismatchCount.value,
    missing_in_db: pendingMissingCount.value,
  }
  const count = countByDrift[driftType] ?? 0
  if (count === 0) return

  let title = '批量操作'
  let message = ''
  let confirmText = '确认批量操作'
  let type: 'danger' | 'primary' | 'warning' = 'primary'

  if (action === 'drop_table') {
    title = '批量下线缺失表'
    message = `确认将当前视图中全部 ${count} 张物理库已不存在的数据表，一键从元数据中彻底下线？`
    confirmText = `一键下线整表 (${count})`
    type = 'danger'
  } else if (action === 'add_column') {
    title = '批量收录新增字段'
    message = `确认将当前视图中全部 ${count} 个物理新增字段一键录入到元数据中？系统将优先采用物理库已有注释；无注释字段将自动并发调用 AI 智能推断中文业务名与描述，一步到位补齐资产。`
    confirmText = `一键智能收录 (${count})`
    type = 'primary'
  } else if (action === 'drop_column') {
    title = '批量下线缺失字段'
    message = `确认将当前视图中全部 ${count} 个物理库已缺失的字段一键从元数据中下线？`
    confirmText = `一键下线 (${count})`
    type = 'danger'
  } else if (action === 'sync_type') {
    title = '批量同步物理类型'
    message = `确认将当前视图中全部 ${count} 个类型不一致的元数据字段，一键校准为物理库实际类型？`
    confirmText = `一键同步 (${count})`
    type = 'primary'
  }

  triggerConfirm({
    title,
    message,
    confirmText,
    type,
    action: async () => {
      const token = beginBatchAction()
      try {
        if (isGlobalMode.value) {
          const alertIds = alerts.value
            .filter(a => a.status === 0 && a.drift_type === driftType)
            .map(a => a.id)
          const res = await metadataApi.batchResolveAllDriftAlerts({
            action,
            drift_type: driftType,
            alert_ids: alertIds.length > 0 ? alertIds : undefined,
            auto_ai: true,
          })
          notifyBatchResult(res.data, '批量操作成功')
        } else {
          const res = await metadataApi.batchResolveDriftAlerts(targetDatasetId.value, {
            action,
            drift_type: driftType,
            auto_ai: true,
          })
          notifyBatchResult(res.data, '批量操作成功')
        }
        if (isVisible.value) await fetchAlerts()
        emit('resolved')
      } finally {
        endBatchAction(token)
      }
    }
  })
}

watch(
  () => [isVisible.value, targetDatasetId.value, selectedDatasetFilter.value, isGlobalMode.value],
  ([showVal]) => {
    if (showVal) {
      fetchAlerts()
    }
  },
  { immediate: true }
)

watch([activeTab, selectedTypeFilter, searchKeyword, selectedDatasetFilter], () => {
  selectedAlertIds.value = []
  batchMenuOpen.value = false
})

watch(
  () => [isVisible.value, targetDatasetId.value, isGlobalMode.value] as const,
  (newVals, oldVals) => {
    const [visible, dsId, globalMode] = newVals
    const [, prevDsId, prevGlobalMode] = oldVals ?? [false, 0, false]
    // 不限 visible：关抽屉后切数据集再重开，也必须中止旧巡检 SSE 并清空控制台防串台
    const contextChanged = dsId !== prevDsId || globalMode !== prevGlobalMode
    if (!visible || contextChanged) {
      batchActionToken += 1
      if (contextChanged) {
        // 切换目标数据集或单库/全局模式时中止旧巡检 SSE 并清空控制台，防止跨数据集串显日志与误刷新
        inspectionAbortController?.abort()
        inspectionAbortController = null
        stopInspectionTimer()
        isInspecting.value = false
        showInspectionConsole.value = false
        inspectionStatus.value = 'idle'
        inspectionProgress.value = 0
        inspectionStage.value = ''
        inspectionMessage.value = ''
        inspectionLogs.value = []
      }
      if (!visible) {
        loading.value = false
        fetchError.value = ''
      }
      showRulePanel.value = false
      batchMenuOpen.value = false
      activeTab.value = 'pending'
      selectedDatasetFilter.value = 'all'
      alerts.value = []
      processingId.value = null
      isBatchProcessing.value = false
      confirmModal.value = null
      resetAddColumnState()
      resetUpdateCommentState()
    }
    selectedAlertIds.value = []
    selectedTypeFilter.value = 'all'
    searchKeyword.value = ''
    expandedSamples.value = {}
  }
)
</script>

<template>
  <Modal
    :show="isVisible"
    drawer
    title="结构漂移治理"
    :size="isGlobalMode ? 'max-w-3xl' : 'max-w-2xl'"
    @close="emit('close')"
  >
    <template #header-extra>
      <button
        v-if="inspectionLogs.length > 0 || isInspecting || showInspectionConsole || inspectionStatus !== 'idle'"
        type="button"
        class="inline-flex h-7 items-center gap-1 rounded-md border border-slate-300 bg-white px-2 text-xs text-slate-600 transition-colors hover:bg-slate-50 cursor-pointer dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
        :title="showInspectionConsole ? '收起巡检日志' : '查看巡检日志'"
        :aria-label="showInspectionConsole ? '收起巡检日志' : '查看巡检日志'"
        @click="showInspectionConsole = !showInspectionConsole"
      >
        <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" d="M5 7l5 5-5 5" />
          <path stroke-linecap="round" d="M12 17h7" />
        </svg>
        <span class="hidden sm:inline">{{ showInspectionConsole ? '收起日志' : '巡检日志' }}</span>
      </button>
      <button
        v-if="isInspecting"
        type="button"
        class="inline-flex h-7 items-center rounded-md border border-rose-200 bg-white px-2.5 text-xs font-medium text-rose-700 transition-colors hover:bg-rose-50 cursor-pointer dark:border-rose-900/60 dark:bg-transparent dark:text-rose-300 dark:hover:bg-rose-950/40"
        @click="abortInspection"
      >
        中止
      </button>
      <button
        v-else-if="canEdit"
        type="button"
        :title="isGlobalMode ? '对全库所有数据集逐一执行物理结构一致性巡检' : '直连物理数据库执行表结构完整巡检'"
        class="inline-flex h-7 items-center gap-1 rounded-md bg-primary px-2.5 text-xs font-medium text-white transition-colors hover:bg-primary-dark cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
        @click="startInspection"
      >
        <ArrowPathIcon class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        重新巡检
      </button>
    </template>

    <div class="space-y-3">
      <!-- 巡检范围摘要 + 只读提示 -->
      <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
        <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
          <template v-if="isGlobalMode">
            <span class="inline-flex items-center rounded border border-primary/20 bg-primary/5 px-1.5 py-0.5 text-[11px] leading-none text-primary-dark dark:border-primary-dark dark:bg-primary-dark/30 dark:text-primary-hover">全局</span>
            <span>{{ scopeSummary }}</span>
          </template>
          <template v-else>
            <span class="truncate font-medium text-slate-700 dark:text-slate-200">{{ targetDatasetName || '未命名数据集' }}</span>
            <span v-if="targetDataSource" class="font-mono text-[11px] text-slate-400 dark:text-slate-500">{{ targetDataSource }}</span>
            <span
              class="inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] leading-none"
              :class="isDatasetDisabled
                ? 'border-amber-200/70 bg-amber-50 text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300'
                : 'border-emerald-200/70 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300'"
              :title="isDatasetDisabled ? '数据集处于维护隔离期（智能体不可调用），仍可开展物理巡检与治理' : '数据集已启用'"
            >
              {{ isDatasetDisabled ? '维护期' : '已启用' }}
            </span>
          </template>
        </div>
        <span
          v-if="!canEdit"
          class="inline-flex items-center rounded border border-amber-200/70 bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300"
        >
          仅浏览模式 · 需编辑权限方可处置
        </span>
      </div>

      <!-- 巡检实时日志面板 -->
      <div v-if="showInspectionConsole" class="overflow-hidden rounded-lg bg-[#0f141c] text-slate-200">
        <div class="flex items-center justify-between gap-2 border-b border-slate-700/50 px-3 py-2 text-[11.5px]">
          <div class="flex min-w-0 items-center gap-2 text-slate-400">
            <span
              class="h-1.5 w-1.5 shrink-0 rounded-full"
              :class="{
                'bg-amber-400 animate-pulse': inspectionStatus === 'running',
                'bg-emerald-400': inspectionStatus === 'completed',
                'bg-rose-400': inspectionStatus === 'failed' || inspectionStatus === 'disconnected',
                'bg-slate-500': inspectionStatus === 'idle'
              }"
            ></span>
            <span class="truncate font-medium text-slate-300">
              {{ isGlobalMode ? '全量巡检日志' : '巡检日志' }}
              <span class="font-mono text-[11px] font-normal text-slate-500">({{ inspectionElapsedSeconds }}s)</span>
            </span>
            <span v-if="inspectionStage" class="rounded bg-slate-700/40 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">{{ inspectionStage }}</span>
            <span class="font-mono text-[11px] text-slate-500">{{ inspectionProgress }}%</span>
          </div>
          <button type="button" class="shrink-0 text-[11.5px] text-slate-400 transition-colors hover:text-slate-200 cursor-pointer" @click="showInspectionConsole = false">收起</button>
        </div>
        <div class="h-px w-full bg-slate-700/40">
          <div
            class="h-full transition-all duration-300"
            :class="inspectionStatus === 'failed' ? 'bg-rose-500/80' : 'bg-primary/80'"
            :style="{ width: `${inspectionProgress}%` }"
          ></div>
        </div>
        <div ref="inspectionLogRef" class="custom-scrollbar max-h-48 space-y-1 overflow-y-auto p-3 font-mono text-[11px] leading-relaxed">
          <div v-if="inspectionLogs.length === 0" class="italic text-slate-500">{{ inspectionMessage || '等待巡检任务输出...' }}</div>
          <div
            v-for="(log, idx) in inspectionLogs"
            :key="idx"
            class="flex items-start gap-1.5"
            :class="{
              'text-rose-300': log.event === 'failed',
              'text-emerald-300': log.event === 'completed',
              'text-amber-200/90': log.stage === 'scanning' || log.stage === 'diff_analysis',
              'text-slate-300': !['failed', 'completed'].includes(log.event) && !['scanning', 'diff_analysis'].includes(log.stage)
            }"
          >
            <span class="select-none text-slate-600">&gt;</span>
            <span class="flex-1 break-all">{{ log.message }}</span>
          </div>
        </div>
      </div>

      <!-- 主 Tab（独占一行） + 下方独立筛选/搜索条（适配右侧抽屉宽度，避免挤压截断） -->
      <div class="space-y-2.5">
        <div class="flex items-center gap-5 border-b border-slate-200 dark:border-slate-700/80">
          <button
            type="button"
            class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-0 py-2 text-[13px] transition-colors cursor-pointer"
            :class="activeTab === 'pending'
              ? 'border-primary font-semibold text-slate-900 dark:text-slate-100'
              : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200'"
            @click="switchTab('pending')"
          >
            待处理
            <span class="text-[11.5px] font-normal tabular-nums" :class="activeTab === 'pending' ? 'text-primary-dark dark:text-primary-hover' : 'text-slate-400'">{{ pendingCount }}</span>
          </button>
          <button
            type="button"
            class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-0 py-2 text-[13px] transition-colors cursor-pointer"
            :class="activeTab === 'ignored'
              ? 'border-primary font-semibold text-slate-900 dark:text-slate-100'
              : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200'"
            @click="switchTab('ignored')"
          >
            已忽略
            <span class="text-[11.5px] font-normal tabular-nums" :class="activeTab === 'ignored' ? 'text-primary-dark dark:text-primary-hover' : 'text-slate-400'">{{ ignoredCount }}</span>
          </button>
          <button
            type="button"
            class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-0 py-2 text-[13px] transition-colors cursor-pointer"
            :class="activeTab === 'all'
              ? 'border-primary font-semibold text-slate-900 dark:text-slate-100'
              : 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200'"
            @click="switchTab('all')"
          >
            全部历史
            <span class="text-[11.5px] font-normal tabular-nums" :class="activeTab === 'all' ? 'text-primary-dark dark:text-primary-hover' : 'text-slate-400'">{{ totalAlertsCount }}</span>
          </button>
        </div>
        <div class="flex min-w-0 flex-wrap items-center gap-2.5 pb-2">
          <div class="relative flex min-w-[200px] flex-1 items-center">
            <MagnifyingGlassIcon class="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
            <input
              v-model="searchKeyword"
              type="search"
              placeholder="搜索表名、字段名、数据集"
              class="h-[32px] w-full rounded-md border border-slate-200 bg-white pl-7 pr-7 text-xs text-slate-700 outline-none transition-colors placeholder:text-slate-400 focus:border-slate-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:focus:border-slate-500"
            />
            <button
              v-if="searchKeyword"
              type="button"
              class="absolute right-2 text-slate-400 transition-colors hover:text-slate-600 cursor-pointer dark:hover:text-slate-200"
              aria-label="清空搜索"
              @click="searchKeyword = ''"
            >
              <XMarkIcon class="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
          <div
            v-if="isGlobalMode && props.datasets && props.datasets.length > 0"
            class="relative inline-flex shrink-0 items-center"
          >
            <select
              v-model="selectedDatasetFilter"
              aria-label="筛选数据集"
              class="h-[32px] w-[180px] appearance-none truncate rounded-md border border-slate-200 bg-white pl-2.5 pr-8 text-xs text-slate-600 outline-none transition-colors focus:border-slate-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:focus:border-slate-500"
            >
              <option value="all">全部数据集 ({{ props.datasets.length }})</option>
              <option v-for="d in props.datasets" :key="d.id" :value="d.id">
                {{ d.display_name || d.name }}
              </option>
            </select>
            <ChevronDownIcon
              class="pointer-events-none absolute right-2.5 h-3.5 w-3.5 text-slate-400"
              aria-hidden="true"
            />
          </div>
        </div>
      </div>

      <!-- 类型筛选 + 忽略规则提示 -->
      <template v-if="tabAlerts.length > 0">
        <div class="inline-flex flex-wrap items-center gap-0.5 self-start rounded-lg bg-slate-100 p-0.5 dark:bg-slate-800/80">
          <button
            type="button"
            class="inline-flex h-[26px] items-center gap-1.5 rounded-[5px] px-2.5 text-xs transition-colors cursor-pointer"
            :class="selectedTypeFilter === 'all'
              ? 'bg-white font-semibold text-slate-900 shadow-2xs dark:bg-slate-700 dark:text-slate-50'
              : 'font-medium text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200'"
            @click="selectedTypeFilter = 'all'"
          >
            全部
            <span class="text-[11px] font-normal tabular-nums opacity-70">{{ tabAlerts.length }}</span>
          </button>
          <button
            v-for="opt in typeFilterOptions"
            :key="opt.key"
            type="button"
            class="inline-flex h-[26px] items-center gap-1.5 rounded-[5px] px-2.5 text-xs transition-colors cursor-pointer"
            :class="selectedTypeFilter === opt.key
              ? opt.activeClass
              : 'font-medium text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200'"
            @click="toggleTypeFilter(opt.key)"
          >
            <span class="h-[5px] w-[5px] shrink-0 rounded-full" :class="opt.dotClass"></span>
            {{ opt.label }}
            <span class="text-[11px] font-normal tabular-nums opacity-70">{{ opt.count }}</span>
          </button>
        </div>

        <div class="flex items-start justify-between gap-3 text-[11.5px] leading-relaxed text-slate-500 dark:text-slate-400">
          <div class="flex min-w-0 items-start gap-1.5">
            <InformationCircleIcon class="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary dark:text-primary-hover" aria-hidden="true" />
            <span>{{ ruleHintText }}</span>
          </div>
          <button
            type="button"
            class="inline-flex shrink-0 items-center gap-0.5 text-[11.5px] text-slate-600 transition-colors hover:text-primary cursor-pointer dark:text-slate-300 dark:hover:text-primary-hover"
            :aria-expanded="showRulePanel"
            @click="showRulePanel = !showRulePanel"
          >
            {{ showRulePanel ? '收起规则' : '忽略规则' }}
            <ChevronDownIcon class="h-3 w-3 transition-transform" :class="showRulePanel ? 'rotate-180' : ''" aria-hidden="true" />
          </button>
        </div>

        <div v-if="showRulePanel" class="rounded-lg border border-slate-200/70 bg-slate-50 px-3 py-2.5 text-xs leading-relaxed text-slate-600 dark:border-slate-700/70 dark:bg-slate-800/50 dark:text-slate-300">
          <template v-if="activeTab === 'ignored'">
            <p><span class="font-semibold text-slate-800 dark:text-slate-100">已忽略记录</span>按「数据集 + 表 + 字段 + 差异类型」生效：差异持续存在期间后续巡检命中同一差异时不再提示，也不计入待处理数量；巡检确认差异消失后记录自动失效（转为「已失效」，保留在全部历史）。</p>
            <p class="mt-1">取消忽略后恢复为待处理项；待处理告警若在后续巡检中确认差异已消失，会自动关闭（转为「已消失」）。历史遗留的删除类忽略记录不会抑制巡检。</p>
          </template>
          <template v-else-if="activeTab === 'all'">
            <p>全部历史包含<span class="font-semibold text-slate-800 dark:text-slate-100">待处理、已忽略、已处置、已失效与已消失</span>五种状态的记录；非待处理项不再出现在待处理列表中。</p>
            <p class="mt-1">「已失效」表示原已忽略的差异经巡检确认已消失；「已消失」表示待处理告警经巡检确认差异已消失后自动关闭。两者均为终态，仅保留历史追溯。</p>
          </template>
          <template v-else>
            <p><span class="font-semibold text-slate-800 dark:text-slate-100">忽略规则：</span>可忽略「物理新增字段、类型不匹配、备注缺失」，忽略后差异持续存在期间不再提示；<span class="font-semibold text-slate-800 dark:text-slate-100">删除类差异（字段缺失 / 整表缺失）必须处理，不可忽略</span>。</p>
            <p class="mt-1">历史遗留的删除类忽略记录不会抑制巡检；已忽略记录可在「已忽略」中随时取消忽略；差异消失后，忽略记录与待处理告警会在成功巡检时自动收口。</p>
          </template>
        </div>
      </template>

      <!-- 批量快捷操作栏（待处理 Tab） -->
      <div
        v-if="activeTab === 'pending' && tabAlerts.length > 0"
        class="relative flex flex-wrap items-center gap-x-2.5 gap-y-2 border-t border-slate-200/70 py-2.5 text-xs dark:border-slate-700/60"
      >
        <label
          class="inline-flex items-center gap-1.5 font-medium text-slate-600 select-none dark:text-slate-300"
          :class="selectableAlerts.length === 0 || !canEdit || isBatchProcessing || processingId !== null ? 'opacity-60 cursor-default' : 'cursor-pointer'"
        >
          <input
            type="checkbox"
            class="h-3.5 w-3.5 rounded border-slate-300 accent-primary"
            :checked="allSelectableSelected"
            :indeterminate.prop="selectAllIndeterminate"
            :disabled="selectableAlerts.length === 0 || !canEdit || isBatchProcessing || processingId !== null"
            @change="toggleSelectAll"
          />
          <span>全选可忽略 <span class="font-normal tabular-nums text-slate-400 dark:text-slate-500">{{ selectableAlerts.length }}</span></span>
        </label>
        <span class="text-[11.5px] text-slate-400 dark:text-slate-500">{{ selectedAlerts.length > 0 ? `已选 ${selectedAlerts.length} 项` : '未选择' }}</span>
        <span v-if="selectableAlerts.length === 0" class="text-[11.5px] text-slate-400 dark:text-slate-500">当前视图没有可忽略的差异</span>
        <span class="flex-1"></span>
        <button
          type="button"
          :disabled="!canEdit || isBatchProcessing || processingId !== null || selectedAlerts.length === 0"
          :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
          class="inline-flex items-center justify-center rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-700 transition-colors hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-300 dark:hover:bg-amber-950/50"
          @click="handleBatchIgnoreSelected"
        >
          忽略所选<span v-if="selectedAlerts.length"> ({{ selectedAlerts.length }})</span>
        </button>
        <div
          v-if="hasQuickBatchActions"
          ref="batchMenuRef"
        >
          <button
            type="button"
            class="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900 cursor-pointer dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100"
            aria-haspopup="menu"
            :aria-expanded="batchMenuOpen"
            @click="batchMenuOpen = !batchMenuOpen"
          >
            批量处理
            <ChevronDownIcon class="h-3 w-3 transition-transform" :class="batchMenuOpen ? 'rotate-180' : ''" aria-hidden="true" />
          </button>
          <div
            v-if="batchMenuOpen"
            role="menu"
            class="absolute left-0 right-0 top-full z-30 mt-1.5 rounded-lg border border-slate-200 bg-white p-1 shadow-lg dark:border-slate-700 dark:bg-slate-800 sm:left-auto sm:right-0 sm:w-60"
          >
            <button
              v-if="pendingNewCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'new_in_db')"
              type="button"
              role="menuitem"
              :disabled="!canEdit || processingId !== null || isBatchProcessing"
              class="flex w-full items-center justify-between gap-4 rounded-[5px] px-2 py-1.5 text-left text-xs text-slate-600 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:text-slate-300 dark:hover:bg-slate-700/60"
              @click="handleBatchResolve('add_column', 'new_in_db')"
            >
              <span>一键收录全部新增字段</span>
              <span class="text-[11px] tabular-nums text-slate-400 dark:text-slate-500">{{ pendingNewCount }}</span>
            </button>
            <button
              v-if="pendingMismatchCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'type_mismatch')"
              type="button"
              role="menuitem"
              :disabled="!canEdit || processingId !== null || isBatchProcessing"
              class="flex w-full items-center justify-between gap-4 rounded-[5px] px-2 py-1.5 text-left text-xs text-slate-600 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:text-slate-300 dark:hover:bg-slate-700/60"
              @click="handleBatchResolve('sync_type', 'type_mismatch')"
            >
              <span>一键同步全部类型差异</span>
              <span class="text-[11px] tabular-nums text-slate-400 dark:text-slate-500">{{ pendingMismatchCount }}</span>
            </button>
            <button
              v-if="pendingMissingCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'missing_in_db')"
              type="button"
              role="menuitem"
              :disabled="!canEdit || processingId !== null || isBatchProcessing"
              class="flex w-full items-center justify-between gap-4 rounded-[5px] px-2 py-1.5 text-left text-xs text-rose-600 transition-colors hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:text-rose-300 dark:hover:bg-rose-950/30"
              @click="handleBatchResolve('drop_column', 'missing_in_db')"
            >
              <span>一键下线全部缺失字段</span>
              <span class="text-[11px] tabular-nums opacity-70">{{ pendingMissingCount }}</span>
            </button>
            <button
              v-if="pendingMissingTableCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'table_missing_in_db')"
              type="button"
              role="menuitem"
              :disabled="!canEdit || processingId !== null || isBatchProcessing"
              class="flex w-full items-center justify-between gap-4 rounded-[5px] px-2 py-1.5 text-left text-xs text-rose-600 transition-colors hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:text-rose-300 dark:hover:bg-rose-950/30"
              @click="handleBatchResolve('drop_table', 'table_missing_in_db')"
            >
              <span>一键下线全部缺失表</span>
              <span class="text-[11px] tabular-nums opacity-70">{{ pendingMissingTableCount }}</span>
            </button>
          </div>
        </div>
      </div>

      <!-- 批量取消忽略栏（已忽略 Tab） -->
      <div
        v-else-if="activeTab === 'ignored' && filteredAlerts.length > 0"
        class="flex flex-wrap items-center gap-x-2.5 gap-y-2 border-t border-slate-200/70 py-2.5 text-xs dark:border-slate-700/60"
      >
        <label
          class="inline-flex items-center gap-1.5 font-medium text-slate-600 select-none dark:text-slate-300"
          :class="selectableAlerts.length === 0 || !canEdit || isBatchProcessing || processingId !== null ? 'opacity-60 cursor-default' : 'cursor-pointer'"
        >
          <input
            type="checkbox"
            class="h-3.5 w-3.5 rounded border-slate-300 accent-primary"
            :checked="allSelectableSelected"
            :indeterminate.prop="selectAllIndeterminate"
            :disabled="selectableAlerts.length === 0 || !canEdit || isBatchProcessing || processingId !== null"
            @change="toggleSelectAll"
          />
          <span>全选 <span class="font-normal tabular-nums text-slate-400 dark:text-slate-500">{{ selectableAlerts.length }}</span></span>
        </label>
        <span class="text-[11.5px] text-slate-400 dark:text-slate-500">{{ selectedAlerts.length > 0 ? `已选 ${selectedAlerts.length} 项` : '未选择' }}</span>
        <span class="flex-1"></span>
        <button
          type="button"
          :disabled="!canEdit || isBatchProcessing || processingId !== null || selectedAlerts.length === 0"
          :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
          class="inline-flex items-center justify-center rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
          @click="handleBatchUnignoreSelected"
        >
          取消忽略所选<span v-if="selectedAlerts.length"> ({{ selectedAlerts.length }})</span>
        </button>
      </div>

      <!-- 列表内容区 -->
      <div v-if="loading" class="border-t border-slate-200/70 py-12 text-center text-xs text-slate-400 dark:border-slate-700/60">
        正在读取 Schema 差异列表...
      </div>

      <div v-else-if="fetchError" class="flex flex-col items-center gap-2 border-t border-slate-200/70 py-12 text-center dark:border-slate-700/60">
        <ExclamationTriangleIcon class="h-6 w-6 text-rose-500 dark:text-rose-400" aria-hidden="true" />
        <div class="text-[13px] font-medium text-rose-600 dark:text-rose-400">
          读取 Schema 差异列表失败
        </div>
        <div class="mx-auto max-w-sm text-xs leading-relaxed text-slate-400">{{ fetchError }}</div>
        <button
          type="button"
          class="text-xs font-medium text-primary transition-colors hover:text-primary-dark hover:underline cursor-pointer dark:text-primary-hover"
          @click="fetchAlerts()"
        >
          重新加载
        </button>
      </div>

      <div v-else-if="tabAlerts.length === 0" class="flex flex-col items-center gap-1.5 border-t border-slate-200/70 py-12 text-center dark:border-slate-700/60">
        <InboxIcon v-if="activeTab === 'ignored' || activeTab === 'all'" class="mb-0.5 h-6 w-6 text-slate-300 dark:text-slate-600" aria-hidden="true" />
        <CheckCircleIcon v-else class="mb-0.5 h-6 w-6 text-slate-300 dark:text-slate-600" aria-hidden="true" />
        <div class="text-[13px] font-medium text-slate-600 dark:text-slate-300">
          {{ activeTab === 'ignored' ? '当前没有已忽略的差异' : activeTab === 'all' ? '暂无 Schema 漂移告警记录' : '当前没有待处理的漂移差异' }}
        </div>
        <div class="mx-auto max-w-sm text-xs leading-relaxed text-slate-400 dark:text-slate-500">
          <template v-if="activeTab === 'ignored'">在「待处理」中忽略可接受的差异后，会出现在这里，可随时取消忽略。</template>
          <template v-else-if="activeTab === 'all'">巡检或运行时检出的漂移告警会记录在这里。</template>
          <template v-else>若底层表刚刚发生过 DDL 变更，可点击右上角「重新巡检」主动探测。</template>
        </div>
      </div>

      <div v-else-if="filteredAlerts.length === 0" class="flex flex-col items-center gap-1.5 border-t border-slate-200/70 py-12 text-center dark:border-slate-700/60">
        <MagnifyingGlassIcon class="mb-0.5 h-6 w-6 text-slate-300 dark:text-slate-600" aria-hidden="true" />
        <div class="text-[13px] font-medium text-slate-600 dark:text-slate-300">
          没有匹配当前筛选条件的差异
        </div>
        <div class="mx-auto max-w-sm text-xs leading-relaxed text-slate-400 dark:text-slate-500">
          <template v-if="searchKeyword">当前分类【{{ getFilterTypeName(selectedTypeFilter) }}】下未匹配到包含「{{ searchKeyword }}」的表或字段。</template>
          <template v-else>当前分类【{{ getFilterTypeName(selectedTypeFilter) }}】下暂无差异项。</template>
        </div>
        <button
          type="button"
          class="text-xs font-medium text-primary transition-colors hover:text-primary-dark hover:underline cursor-pointer dark:text-primary-hover"
          @click="resetFilters"
        >
          重置筛选条件
        </button>
      </div>

      <div v-else>
        <div
          v-for="alert in filteredAlerts"
          :key="alert.id"
          class="grid grid-cols-[18px_minmax(0,1fr)] items-start gap-x-3 gap-y-1 border-t border-slate-200/70 py-3 transition-colors dark:border-slate-700/60 sm:grid-cols-[18px_minmax(0,1fr)_auto] sm:gap-y-0"
          :class="{
            'bg-sky-50/60 shadow-[inset_2px_0_0_0_#1677ff] dark:bg-primary-dark/10': isAlertSelected(alert.id),
            'hover:bg-slate-50/70 dark:hover:bg-slate-800/30': !isAlertSelected(alert.id)
          }"
        >
          <div class="pt-0.5">
            <input
              v-if="isSelectableAlert(alert)"
              type="checkbox"
              class="h-3.5 w-3.5 rounded border-slate-300 accent-primary cursor-pointer disabled:cursor-not-allowed"
              :checked="isAlertSelected(alert.id)"
              :disabled="!canEdit || isBatchProcessing || processingId !== null"
              :aria-label="`选择 ${alert.table_name}.${alert.column_name}`"
              @change="toggleSelectAlert(alert.id, $event)"
            />
          </div>

          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span class="break-words font-mono text-[12.5px] leading-snug">
                <template v-if="alert.drift_type === 'table_missing_in_db'">
                  <span class="text-slate-500 dark:text-slate-400">{{ alert.table_name }}</span>
                  <span class="ml-1.5 font-sans text-[11px] font-normal text-slate-400 dark:text-slate-500">整表</span>
                </template>
                <template v-else>
                  <span class="text-slate-500 dark:text-slate-400">{{ alert.table_name }}</span><span class="text-slate-400 dark:text-slate-600">.</span><span class="font-semibold text-slate-900 dark:text-slate-100">{{ alert.column_name }}</span>
                </template>
              </span>
              <span
                class="inline-flex items-center gap-1 whitespace-nowrap rounded-[5px] border px-1.5 py-1 text-[11px] leading-none"
                :class="driftBadgeClass(alert.drift_type)"
              >
                <span class="h-[5px] w-[5px] shrink-0 rounded-full bg-current"></span>
                {{ driftTypeShortLabel(alert.drift_type) }}
              </span>
              <span
                v-if="activeTab === 'all'"
                class="inline-flex items-center whitespace-nowrap rounded border px-1.5 py-0.5 text-[10.5px] leading-none"
                :class="statusBadgeClass(alert.status)"
              >
                {{ statusLabel(alert.status) }}
              </span>
            </div>

            <div class="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[11.5px] leading-relaxed text-slate-500 dark:text-slate-400">
              <button
                v-if="isGlobalMode"
                type="button"
                title="点击仅筛选该数据集"
                class="inline-flex items-center gap-1 rounded border border-slate-200/80 bg-slate-50 px-1.5 py-px text-[11px] leading-relaxed text-slate-600 transition-colors hover:border-slate-300 hover:text-slate-900 cursor-pointer dark:border-slate-700 dark:bg-slate-800/80 dark:text-slate-300 dark:hover:border-slate-600 dark:hover:text-slate-100"
                @click="selectedDatasetFilter = alert.dataset_id"
              >
                <CircleStackIcon class="h-3 w-3 shrink-0 text-slate-400" aria-hidden="true" />
                {{ alertDatasetName(alert) }}
              </button>
              <span
                v-else
                class="inline-flex items-center gap-1 rounded border border-slate-200/80 bg-slate-50 px-1.5 py-px text-[11px] leading-relaxed text-slate-600 dark:border-slate-700 dark:bg-slate-800/80 dark:text-slate-300"
              >
                <CircleStackIcon class="h-3 w-3 shrink-0 text-slate-400" aria-hidden="true" />
                {{ alertDatasetName(alert) }}
              </span>
              <span class="text-slate-300 dark:text-slate-600">·</span>
              <span>{{ sourceLabel(alert) }}</span>
              <span class="text-slate-300 dark:text-slate-600">·</span>
              <span>检出 {{ formatAlertTime(alert.created_at) }}</span>
              <template v-if="alert.status === 2 || alert.status === 3">
                <span class="text-slate-300 dark:text-slate-600">·</span>
                <span>已忽略于 {{ formatAlertTime(alert.ignored_at || alert.updated_at) }}<template v-if="alert.ignored_by">（{{ alert.ignored_by }}）</template></span>
              </template>
              <template v-if="alert.status === 3">
                <span class="text-slate-300 dark:text-slate-600">·</span>
                <span>于 {{ formatAlertTime(alert.updated_at) }} 自动失效（差异已消失）</span>
              </template>
              <template v-else-if="alert.status === 4">
                <span class="text-slate-300 dark:text-slate-600">·</span>
                <span>于 {{ formatAlertTime(alert.updated_at) }} 自动关闭（巡检确认差异已消失）</span>
              </template>
              <template v-else-if="alert.status === 1">
                <span class="text-slate-300 dark:text-slate-600">·</span>
                <span>{{ resolvedNote(alert.drift_type) }}</span>
              </template>
              <template v-if="alert.hit_count > 1">
                <span class="text-slate-300 dark:text-slate-600">·</span>
                <span>累计 {{ alert.hit_count }} 次</span>
              </template>
            </div>

            <div
              v-if="alert.status === 2 && isDeletionType(alert.drift_type)"
              class="mt-1 text-[11.5px] leading-relaxed text-amber-700/80 dark:text-amber-400/80"
            >
              历史忽略记录：删除类差异不再受忽略保护，下次巡检仍会提示处理
            </div>

            <div v-if="alert.error_sample" class="mt-1.5">
              <button
                type="button"
                class="inline-flex items-center gap-1 text-[11.5px] text-slate-500 transition-colors hover:text-primary cursor-pointer dark:text-slate-400 dark:hover:text-primary-hover"
                :aria-expanded="!!expandedSamples[alert.id]"
                @click="toggleSample(alert.id)"
              >
                <ChevronRightIcon class="h-3 w-3 transition-transform" :class="expandedSamples[alert.id] ? 'rotate-90' : ''" aria-hidden="true" />
                {{ expandedSamples[alert.id] ? '收起物理报错' : '物理报错详情' }}
              </button>
              <pre
                v-if="expandedSamples[alert.id]"
                class="mt-1.5 whitespace-pre-wrap break-words rounded-md border border-slate-200/70 bg-slate-50 px-2.5 py-2 font-mono text-[11.5px] leading-relaxed text-slate-600 dark:border-slate-700/70 dark:bg-slate-900/60 dark:text-slate-300"
              >{{ alert.error_sample }}</pre>
            </div>
          </div>

          <div class="col-start-2 flex flex-wrap items-center justify-start gap-1.5 pt-0.5 sm:col-start-3 sm:row-start-1 sm:justify-end">
            <template v-if="alert.status === 0">
              <button
                v-if="alert.drift_type === 'table_missing_in_db'"
                type="button"
                :disabled="!canEdit || processingId !== null || isBatchProcessing"
                :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                class="inline-flex items-center justify-center whitespace-nowrap rounded-md border border-rose-200 bg-white px-2.5 py-1 text-xs font-medium text-rose-700 transition-colors hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:border-rose-900/60 dark:bg-transparent dark:text-rose-300 dark:hover:bg-rose-950/40"
                @click="handleResolve(alert, 'drop_table')"
              >
                下线整表
              </button>
              <button
                v-else-if="alert.drift_type === 'missing_in_db'"
                type="button"
                :disabled="!canEdit || processingId !== null || isBatchProcessing"
                :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                class="inline-flex items-center justify-center whitespace-nowrap rounded-md border border-rose-200 bg-white px-2.5 py-1 text-xs font-medium text-rose-700 transition-colors hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:border-rose-900/60 dark:bg-transparent dark:text-rose-300 dark:hover:bg-rose-950/40"
                @click="handleResolve(alert, 'drop_column')"
              >
                下线字段
              </button>
              <button
                v-else-if="alert.drift_type === 'new_in_db'"
                type="button"
                :disabled="!canEdit || processingId !== null || isBatchProcessing"
                :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                class="inline-flex items-center justify-center whitespace-nowrap rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer"
                @click="handleResolve(alert, 'add_column')"
              >
                添加到数据集
              </button>
              <button
                v-else-if="alert.drift_type === 'type_mismatch'"
                type="button"
                :disabled="!canEdit || processingId !== null || isBatchProcessing"
                :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                class="inline-flex items-center justify-center whitespace-nowrap rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer"
                @click="handleResolve(alert, 'sync_type')"
              >
                同步类型
              </button>
              <button
                v-else-if="alert.drift_type === 'missing_comment'"
                type="button"
                :disabled="!canEdit || processingId !== null || isBatchProcessing"
                :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                class="inline-flex items-center justify-center whitespace-nowrap rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer"
                @click="handleResolve(alert, 'update_comment')"
              >
                补备注
              </button>
              <button
                v-if="isIgnorableType(alert.drift_type)"
                type="button"
                :disabled="!canEdit || processingId !== null || isBatchProcessing"
                :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                class="inline-flex items-center justify-center whitespace-nowrap rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-700 transition-colors hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-300 dark:hover:bg-amber-950/50"
                @click="handleResolve(alert, 'ignore')"
              >
                忽略
              </button>
              <template v-if="!isIgnorableType(alert.drift_type)">
                <span
                  v-if="isDeletionType(alert.drift_type)"
                  class="ml-0.5 whitespace-nowrap text-[11px] text-rose-600/70 dark:text-rose-400/70"
                >
                  必须处理 · 不可忽略
                </span>
                <span v-else class="ml-0.5 whitespace-nowrap text-[11px] text-slate-400 dark:text-slate-500">
                  不可忽略
                </span>
              </template>
            </template>
            <template v-else-if="alert.status === 2 && activeTab === 'ignored'">
              <button
                type="button"
                :disabled="!canEdit || processingId !== null || isBatchProcessing"
                :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                class="inline-flex items-center justify-center whitespace-nowrap rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                @click="handleUnignore(alert)"
              >
                {{ processingId === alert.id ? '处理中...' : '取消忽略' }}
              </button>
            </template>
          </div>
        </div>
      </div>

      <!-- 底部汇总与关闭 -->
      <div class="flex items-center justify-between gap-3 border-t border-slate-200/70 pt-3 text-[11.5px] text-slate-500 dark:border-slate-700/60 dark:text-slate-400">
        <span v-if="!loading && !fetchError">
          共 {{ filteredAlerts.length }} 条<template v-if="activeTab === 'pending' && tabAlerts.length > 0"> · {{ selectableAlerts.length }} 条可忽略</template>
        </span>
        <span v-else></span>
        <button
          type="button"
          class="inline-flex h-7 items-center rounded-md border border-slate-300 bg-white px-2.5 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-50 cursor-pointer dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
          @click="emit('close')"
        >
          关闭
        </button>
      </div>
    </div>
  </Modal>

  <!-- 新增字段 AI 语义分析 + 可编辑收录预览弹窗 -->
  <Modal
    v-if="addColumnCurrent"
    :show="addColumnModal"
    :title="`收录新增字段 - ${addColumnCurrent.alert.table_name}.${addColumnCurrent.alert.column_name}`"
    :size="'max-w-xl'"
    :z-index="80"
    close-on-esc
    @close="closeAddColumn"
  >
    <div class="space-y-4">
      <!-- 分析中 -->
      <div v-if="addColumnCurrent.analyzing" class="py-8 text-center space-y-2">
        <div class="mx-auto h-7 w-7 rounded-full border-2 border-gray-200 border-t-primary animate-spin"></div>
        <div class="text-sm font-medium text-slate-700 dark:text-slate-300">正在调用大模型分析字段语义...</div>
        <div class="text-xs text-slate-400">依据同表字段术语、字段类型及样例值推断中文业务含义</div>
      </div>

      <!-- 分析失败降级 -->
      <div v-else-if="!addColumnCurrent.analysis" class="space-y-3">
        <div class="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-sm text-amber-700 dark:text-amber-300">
          AI 语义分析不可用，仍可按默认方式收录该字段。<div class="text-xs mt-1 opacity-80">{{ addColumnCurrent.analysisError }}</div>
        </div>
        <p class="text-xs text-slate-500 dark:text-slate-400">
          默认将优先使用物理库字段注释作为中文术语；无注释时以英文物理名暂代，可稍后在数据集编辑中手动补充。
        </p>
      </div>

      <!-- 分析成功：可编辑表单 -->
      <div v-else class="space-y-3">
        <!-- 物理定义摘要 -->
        <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 text-xs space-y-1">
          <div class="flex flex-wrap gap-x-4 gap-y-1 text-slate-600 dark:text-slate-400">
            <span>数据集: <span class="text-slate-800 dark:text-slate-200 font-medium">{{ addColumnCurrent.analysis.dataset_name || '-' }}</span></span>
            <span>物理类型: <span class="text-slate-800 dark:text-slate-200 font-mono">{{ addColumnCurrent.analysis.physical_type || '-' }}</span></span>
            <span>物理注释: <span class="text-slate-800 dark:text-slate-200">{{ addColumnCurrent.analysis.comment || '-' }}</span></span>
          </div>
          <div v-if="addColumnCurrent.analysis.sample_values && addColumnCurrent.analysis.sample_values.length > 0" class="text-slate-600 dark:text-slate-400">
            样例值: <span class="text-slate-800 dark:text-slate-200 font-mono break-all">{{ addColumnCurrent.analysis.sample_values.slice(0, 3).join('，') }}</span>
            <span class="text-slate-400">（共展示 3 条，仅辅助语义判断）</span>
          </div>
          <div v-if="addColumnCurrent.analysis.sibling_terms && addColumnCurrent.analysis.sibling_terms.length > 0" class="text-slate-600 dark:text-slate-400">
            同表字段术语参考: <span class="text-slate-800 dark:text-slate-200">{{ addColumnCurrent.analysis.sibling_terms.join('、') }}</span>
          </div>
        </div>

        <!-- 业务术语 -->
        <fieldset>
          <legend class="text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">中文业务术语 <span class="text-rose-500">*</span></legend>
          <input
            v-model="addColTerm"
            type="text"
            placeholder="如：用户手机号、订单状态"
            class="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-emerald-500 placeholder:text-slate-400"
          />
        </fieldset>

        <!-- 业务描述 -->
        <fieldset>
          <legend class="text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">业务描述</legend>
          <textarea
            v-model="addColDescription"
            rows="2"
            placeholder="说明该字段存储什么、代表什么业务含义"
            class="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-emerald-500 placeholder:text-slate-400"
          ></textarea>
        </fieldset>

        <!-- 同义词 -->
        <fieldset>
          <legend class="text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">同义词（增强检索，用逗号/分号分隔）</legend>
          <input
            v-model="addColSynonymsInput"
            type="text"
            placeholder="如：mobile, phone, 手机号"
            class="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-emerald-500 placeholder:text-slate-400"
          />
        </fieldset>

        <p class="text-[11px] leading-relaxed text-slate-400">
          收录后该字段将立即向 AI 语义检索与查询开放。你可以在下方确认或修改 AI 建议的中文术语后点击「确认收录」。
        </p>
      </div>
    </div>

    <template #footer>
      <div class="flex items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <span v-if="!addColumnCurrent.analysis || !addColumnCurrent.analysis.llm_succeeded" class="text-[11px] text-amber-600 dark:text-amber-400">
            未获取 AI 建议，将以默认方式收录
          </span>
          <span v-else class="text-[11px] text-emerald-600 dark:text-emerald-400">✓ 已获取 AI 建议</span>
        </div>
        <div class="flex items-center gap-2">
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors cursor-pointer"
            @click="closeAddColumn"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="processingId === addColumnCurrent.alert.id"
            class="px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            @click="confirmAddColumn"
          >
            {{ processingId === addColumnCurrent.alert.id ? '收录中...' : '确认收录' }}
          </button>
        </div>
      </div>
    </template>
  </Modal>

  <!-- 字段备注缺失 AI 补充分析 + 可编辑预览弹窗 -->
  <Modal
    v-if="updateCommentCurrent"
    :show="updateCommentModal"
    :title="`补充字段备注 - ${updateCommentCurrent.alert.table_name}.${updateCommentCurrent.alert.column_name}`"
    :size="'max-w-xl'"
    :z-index="80"
    close-on-esc
    @close="closeUpdateComment"
  >
    <div class="space-y-4">
      <!-- 分析中 -->
      <div v-if="updateCommentCurrent.analyzing" class="py-8 text-center space-y-2">
        <div class="mx-auto h-7 w-7 rounded-full border-2 border-gray-200 border-t-primary animate-spin"></div>
        <div class="text-sm font-medium text-slate-700 dark:text-slate-300">正在分析字段备注...</div>
        <div class="text-xs text-slate-400">优先采用物理库已有备注，否则由大模型依据业务术语与样例值推断</div>
      </div>

      <!-- 分析失败/无有效建议 -->
      <div v-else-if="!updateCommentCurrent.analysis || (updateCommentCurrent.analysis.from_source === 'none' && !updateCommentCurrent.analysis.description)" class="space-y-3">
        <div class="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-sm text-amber-700 dark:text-amber-300">
          物理库无有效备注且 AI 无法推断，请手动填写该字段的业务描述。<div class="text-xs mt-1 opacity-80">{{ updateCommentCurrent.analysisError }}</div>
        </div>
        <fieldset>
          <legend class="text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">业务描述 <span class="text-rose-500">*</span></legend>
          <textarea
            v-model="updateCommentDesc"
            rows="3"
            placeholder="请输入该字段的中文业务描述"
            class="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-primary placeholder:text-slate-400"
          ></textarea>
        </fieldset>
      </div>

      <!-- 分析成功：可编辑表单 -->
      <div v-else class="space-y-3">
        <!-- 物理定义 + 来源摘要 -->
        <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 text-xs space-y-1">
          <div class="flex flex-wrap gap-x-4 gap-y-1 text-slate-600 dark:text-slate-400">
            <span>数据集: <span class="text-slate-800 dark:text-slate-200 font-medium">{{ updateCommentCurrent.analysis.dataset_name || '-' }}</span></span>
            <span>物理类型: <span class="text-slate-800 dark:text-slate-200 font-mono">{{ updateCommentCurrent.analysis.physical_type || '-' }}</span></span>
            <span>现有业务术语: <span class="text-slate-800 dark:text-slate-200 font-medium">{{ updateCommentCurrent.analysis.current_term || '-' }}</span></span>
          </div>
          <div class="text-slate-600 dark:text-slate-400">
            备注来源:
            <span
              class="ml-1 px-1.5 py-0.5 rounded text-[10px] font-semibold"
              :class="updateCommentCurrent.analysis.from_source === 'physical'
                ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300'
                : updateCommentCurrent.analysis.from_source === 'ai'
                  ? 'bg-sky-100 text-primary-dark dark:bg-primary-dark/40 dark:text-sky-300'
                  : 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300'"
            >
              {{ updateCommentCurrent.analysis.from_source === 'physical' ? '物理库已有注释' : updateCommentCurrent.analysis.from_source === 'ai' ? 'AI 语义推断' : '手动填写' }}
            </span>
            <div v-if="updateCommentCurrent.analysis.from_source === 'physical' && updateCommentCurrent.analysis.comment" class="mt-1 text-slate-600 dark:text-slate-400">
              物理库注释: <span class="text-slate-800 dark:text-slate-200">{{ updateCommentCurrent.analysis.comment }}</span>
            </div>
          </div>
          <div v-if="updateCommentCurrent.analysis.sample_values && updateCommentCurrent.analysis.sample_values.length > 0" class="text-slate-600 dark:text-slate-400">
            样例值: <span class="text-slate-800 dark:text-slate-200 font-mono break-all">{{ updateCommentCurrent.analysis.sample_values.slice(0, 3).join('，') }}</span>
            <span class="text-slate-400">（共展示 3 条，仅辅助语义判断）</span>
          </div>
          <div v-if="updateCommentCurrent.analysis.sibling_terms && updateCommentCurrent.analysis.sibling_terms.length > 0" class="text-slate-600 dark:text-slate-400">
            同表字段术语参考: <span class="text-slate-800 dark:text-slate-200">{{ updateCommentCurrent.analysis.sibling_terms.join('、') }}</span>
          </div>
        </div>

        <!-- 业务描述 -->
        <fieldset>
          <legend class="text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">中文业务描述 <span class="text-rose-500">*</span></legend>
          <textarea
            v-model="updateCommentDesc"
            rows="3"
            placeholder="说明该字段存储什么、代表什么业务含义"
            class="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-primary placeholder:text-slate-400"
          ></textarea>
        </fieldset>

        <!-- 同义词 -->
        <fieldset>
          <legend class="text-xs font-medium text-slate-600 dark:text-slate-400 mb-1.5">同义词（可选，增强检索，用逗号/分号分隔）</legend>
          <input
            v-model="updateCommentSynonymsInput"
            type="text"
            placeholder="如：mobile, phone, 手机号"
            class="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-primary placeholder:text-slate-400"
          />
        </fieldset>

        <p class="text-[11px] leading-relaxed text-slate-400">
          补充后该字段的描述将向 AI 语义检索与查询开放。你可以在下方确认或修改后点击「确认补录」。
        </p>
      </div>
    </div>

    <template #footer>
      <div class="flex items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <span v-if="updateCommentCurrent.analysis && updateCommentCurrent.analysis.from_source === 'physical'" class="text-[11px] text-emerald-600 dark:text-emerald-400">
            ✓ 采用物理库现有注释
          </span>
          <span v-else-if="updateCommentCurrent.analysis && updateCommentCurrent.analysis.llm_succeeded" class="text-[11px] text-primary dark:text-primary">
            ✓ 已获取 AI 建议
          </span>
          <span v-else class="text-[11px] text-amber-600 dark:text-amber-400">
            无 AI/物理注释建议，将沿用你填写的内容
          </span>
        </div>
        <div class="flex items-center gap-2">
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors cursor-pointer"
            @click="closeUpdateComment"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="processingId === updateCommentCurrent.alert.id || !updateCommentDesc.trim()"
            class="px-3 py-1.5 text-xs font-semibold rounded-lg bg-primary hover:bg-primary-dark text-white shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            @click="confirmUpdateComment"
          >
            {{ processingId === updateCommentCurrent.alert.id ? '补录中...' : '确认补录' }}
          </button>
        </div>
      </div>
    </template>
  </Modal>

  <!-- 平台统一风格确认弹窗（替代原生 confirm） -->
  <ConfirmModal
    v-if="confirmModal"
    :title="confirmModal.title"
    :message="confirmModal.message"
    :confirm-text="confirmModal.confirmText"
    :cancel-text="confirmModal.cancelText"
    :type="confirmModal.type"
    :loading="confirmModal.loading"
    @confirm="handleConfirmModalConfirm"
    @cancel="confirmModal = null"
  />
</template>
