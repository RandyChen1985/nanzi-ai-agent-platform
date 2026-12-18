<script setup lang="ts">
import { CheckCircleIcon,
  MagnifyingGlassIcon,
  TrashIcon,
  ArrowPathIcon,
  CircleStackIcon,
  ArrowDownTrayIcon,
  PlusCircleIcon,
} from "@heroicons/vue/24/outline";
import { ref, computed, watch, nextTick, onUnmounted } from 'vue'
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

// 仅「非删除类」差异允许忽略：物理新增字段 / 类型不匹配 / 备注缺失。
// 字段缺失与整表缺失（删除类）必须显式处理，不提供忽略入口。
const IGNORABLE_DRIFT_TYPES = new Set(['new_in_db', 'type_mismatch', 'missing_comment'])
const DRIFT_TYPE_SHORT_LABELS: Record<string, string> = {
  table_missing_in_db: '物理表缺失',
  missing_in_db: '字段物理缺失',
  type_mismatch: '类型不匹配',
  new_in_db: '物理新增字段',
  missing_comment: '备注缺失',
}
const isIgnorableType = (driftType: string) => IGNORABLE_DRIFT_TYPES.has(driftType)
const isDeletionType = (driftType: string) => driftType === 'missing_in_db' || driftType === 'table_missing_in_db'
const driftTypeShortLabel = (driftType: string) => DRIFT_TYPE_SHORT_LABELS[driftType] || driftType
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

const selectedTypeFilter = ref<'all' | 'table_missing_in_db' | 'missing_in_db' | 'type_mismatch' | 'new_in_db' | 'missing_comment'>('all')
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

const pendingMissingCommentCount = computed(() => {
  return alerts.value.filter(a => a.status === 0 && a.drift_type === 'missing_comment').length
})

const typeCounts = computed(() => {
  return {
    missing_table: tabAlerts.value.filter(a => a.drift_type === 'table_missing_in_db').length,
    missing_column: tabAlerts.value.filter(a => a.drift_type === 'missing_in_db').length,
    type_mismatch: tabAlerts.value.filter(a => a.drift_type === 'type_mismatch').length,
    new_column: tabAlerts.value.filter(a => a.drift_type === 'new_in_db').length,
    missing_comment: tabAlerts.value.filter(a => a.drift_type === 'missing_comment').length,
  }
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
  searchKeyword.value = ''
  selectedAlertIds.value = []
}

const getFilterTypeName = (type: string) => {
  switch (type) {
    case 'table_missing_in_db': return '物理表缺失'
    case 'missing_in_db': return '字段物理缺失'
    case 'type_mismatch': return '物理类型不匹配'
    case 'new_in_db': return '物理新增字段'
    case 'missing_comment': return '字段备注缺失'
    default: return '全部'
  }
}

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

const openAddColumnPreview = async (alert: MetaDriftAlert) => {
  addColumnCurrent.value = { alert, analysis: null, analyzing: true, analysisError: '' }
  addColTerm.value = ''
  addColDescription.value = ''
  addColSynonymsInput.value = ''
  addColumnModal.value = true
  try {
    const res = await metadataApi.analyzeNewColumn(alert.id, true)
    const data = res.data
    addColumnCurrent.value.analysis = data
    addColTerm.value = data.term || ''
    addColDescription.value = data.description || ''
    addColSynonymsInput.value = (data.synonyms || []).join('，')
    addColumnCurrent.value.analyzing = false
  } catch (e: any) {
    addColumnCurrent.value.analyzing = false
    addColumnCurrent.value.analysisError = apiErrorText(e, 'AI 语义分析失败')
  }
}

const confirmAddColumn = async () => {
  const cur = addColumnCurrent.value
  if (!cur) return
  const alertId = cur.alert.id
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
    addColumnModal.value = false
    addColumnCurrent.value = null
    if (isVisible.value) await fetchAlerts()
    emit('resolved')
  } catch (e: any) {
    showToast(apiErrorText(e, '收录失败'), 'error')
  } finally {
    if (processingId.value === alertId) processingId.value = null
  }
}

const closeAddColumn = () => {
  addColumnModal.value = false
  addColumnCurrent.value = null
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

const openUpdateCommentPreview = async (alert: MetaDriftAlert) => {
  updateCommentCurrent.value = { alert, analysis: null, analyzing: true, analysisError: '' }
  updateCommentDesc.value = ''
  updateCommentSynonymsInput.value = ''
  updateCommentModal.value = true
  try {
    const res = await metadataApi.analyzeUpdateComment(alert.id, true)
    const data = res.data
    updateCommentCurrent.value.analysis = data
    updateCommentDesc.value = data.description || ''
    updateCommentSynonymsInput.value = (data.synonyms || []).join('，')
    updateCommentCurrent.value.analyzing = false
  } catch (e: any) {
    updateCommentCurrent.value.analyzing = false
    updateCommentCurrent.value.analysisError = apiErrorText(e, '备注补充分析失败')
  }
}

const confirmUpdateComment = async () => {
  const cur = updateCommentCurrent.value
  if (!cur) return
  const alertId = cur.alert.id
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
    updateCommentModal.value = false
    updateCommentCurrent.value = null
    if (isVisible.value) await fetchAlerts()
    emit('resolved')
  } catch (e: any) {
    showToast(apiErrorText(e, '补充备注失败'), 'error')
  } finally {
    if (processingId.value === alertId) processingId.value = null
  }
}

const closeUpdateComment = () => {
  updateCommentModal.value = false
  updateCommentCurrent.value = null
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
    message = `确认忽略【${alertTargetName(alert)}】的${typeLabel}差异？\n忽略后，下次巡检遇到同一差异不再提示，也不会生成待处理告警；可随时在「已忽略」中取消忽略。`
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
    message: `确认忽略所选的 ${items.length} 项差异？\n忽略后，下次巡检命中这些差异将不再提示，也不会生成待处理告警；可在「已忽略」中随时单条或批量取消忽略。`,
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
  if (!canEdit.value) {
    showToast('需具备数据集编辑权限方可执行批量处置操作', 'warning')
    return
  }

  const countByDrift: Record<string, number> = {
    table_missing_in_db: pendingMissingTableCount.value,
    new_in_db: pendingNewCount.value,
    type_mismatch: pendingMismatchCount.value,
    missing_comment: pendingMissingCommentCount.value,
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
})

watch(
  () => [isVisible.value, targetDatasetId.value, isGlobalMode.value] as const,
  (newVals, oldVals) => {
    const [visible, dsId, globalMode] = newVals
    const [, prevDsId, prevGlobalMode] = oldVals ?? [false, 0, false]
    const contextChanged = visible && (dsId !== prevDsId || globalMode !== prevGlobalMode)
    if (!visible || contextChanged) {
      batchActionToken += 1
      if (!visible) {
        loading.value = false
        fetchError.value = ''
      }
      activeTab.value = 'pending'
      selectedDatasetFilter.value = 'all'
      alerts.value = []
      processingId.value = null
      isBatchProcessing.value = false
      confirmModal.value = null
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
    :title="isGlobalMode ? '全局巡检与结构漂移治理' : `Schema 巡检与差异治理 - ${targetDatasetName}`"
    :size="isGlobalMode ? 'max-w-3xl' : 'max-w-2xl'"
    @close="emit('close')"
  >
    <div class="space-y-4">
      <!-- 物理巡检控制台卡片（支持展开流式日志；大盘模式与单库模式适配） -->
      <div class="p-3 bg-gradient-to-r from-slate-50 to-amber-50/40 dark:from-slate-800/80 dark:to-amber-950/20 rounded-xl border border-slate-200/80 dark:border-slate-700/80 space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="space-y-0.5">
            <div class="flex items-center gap-2">
              <span class="text-xs font-bold text-slate-800 dark:text-slate-200 flex items-center gap-1.5">
                <svg class="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12h4l3-6 4 12 3-6h4" /></svg>
                <span>{{ isGlobalMode ? '全量数据集批量巡检' : 'Schema 物理一致性巡检' }}</span>
              </span>
              <span
                v-if="!isGlobalMode"
                class="px-1.5 py-0.5 text-[10px] rounded font-semibold"
                :class="isDatasetDisabled ? 'bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300 border border-amber-200 dark:border-amber-800' : 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800'"
              >
                {{ isDatasetDisabled ? '数据集已禁用 (维护期)' : '数据集已启用' }}
              </span>
              <span
                v-else
                class="px-1.5 py-0.5 text-[10px] rounded font-semibold bg-primary/10 text-primary-dark dark:bg-primary-dark/40 dark:text-primary-hover border border-primary/20 dark:border-primary-dark"
              >
                全库统筹大盘
              </span>
              <span v-if="!isGlobalMode && targetDataSource" class="text-[10px] text-slate-400 font-mono">
                ({{ targetDataSource }})
              </span>
            </div>
            <p class="text-[11px] text-slate-500 dark:text-slate-400">
              <template v-if="isGlobalMode">
                一键发起全库所有物理数据源与元数据的 DDL 差异比对，统一汇聚全量结构漂移与运行时反哺差异。
              </template>
              <template v-else>
                {{ isDatasetDisabled ? '当前数据集处于维护隔离期（智能体不可调用），支持直接开展安全的物理结构探测与治理。' : '直连底层物理库实时比对 DDL，自动检出新增或已删除的字段。' }}
              </template>
            </p>
          </div>

          <div class="flex items-center gap-2">
            <!-- 查看/收起巡检终端 -->
            <button
              v-if="inspectionLogs.length > 0 || isInspecting"
              type="button"
              class="px-2.5 py-1 text-xs rounded-lg border border-slate-300 dark:border-slate-600 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 transition-colors cursor-pointer"
              @click="showInspectionConsole = !showInspectionConsole"
            >
              {{ showInspectionConsole ? '收起终端日志' : '查看实时日志' }}
            </button>

            <!-- 中止巡检 -->
            <button
              v-if="isInspecting"
              type="button"
              class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-rose-100 hover:bg-rose-200 text-rose-700 dark:bg-rose-900/50 dark:text-rose-300 transition-colors cursor-pointer"
              @click="abortInspection"
            >
              中止
            </button>

            <!-- 立即执行巡检按钮 -->
            <button
              v-else
              type="button"
              :title="isGlobalMode ? '对全库所有数据集逐一执行物理结构一致性巡检' : '直连物理数据库执行表结构完整巡检'"
              class="px-3 py-1.5 text-xs font-semibold rounded-lg bg-amber-600 hover:bg-amber-700 text-white shadow-2xs transition-colors flex items-center gap-1.5 cursor-pointer"
              @click="startInspection"
            >
              <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12h4l3-6 4 12 3-6h4" /></svg>
              <span>{{ isGlobalMode ? '一键全量巡检 (全库)' : '立即执行巡检' }}</span>
            </button>
          </div>
        </div>

        <!-- 嵌入式流式巡检控制台 -->
        <div v-if="showInspectionConsole" class="rounded-lg overflow-hidden border border-slate-800 bg-slate-950 text-slate-200 shadow-inner mt-2">
          <div class="px-3 py-1.5 bg-slate-900 border-b border-slate-800 flex items-center justify-between text-xs">
            <div class="flex items-center gap-2">
              <span class="w-2 h-2 rounded-full" :class="{
                'bg-amber-400 animate-pulse': inspectionStatus === 'running',
                'bg-emerald-400': inspectionStatus === 'completed',
                'bg-rose-400': inspectionStatus === 'failed' || inspectionStatus === 'disconnected',
                'bg-slate-500': inspectionStatus === 'idle'
              }"></span>
              <span class="font-mono text-[11px] font-medium text-slate-300">
                {{ isGlobalMode ? '全量巡检实时流' : '巡检实时流' }} ({{ inspectionElapsedSeconds }}s)
              </span>
              <span v-if="inspectionStage" class="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 font-mono">
                {{ inspectionStage }}
              </span>
            </div>
            <div class="flex items-center gap-2">
              <span class="font-mono text-[11px] text-slate-400">{{ inspectionProgress }}%</span>
              <button
                type="button"
                class="text-slate-400 hover:text-slate-200 text-xs px-1 cursor-pointer"
                @click="showInspectionConsole = false"
              >
                ✕
              </button>
            </div>
          </div>

          <!-- 进度条 -->
          <div class="h-0.5 w-full bg-slate-900">
            <div
              class="h-full transition-all duration-300"
              :class="inspectionStatus === 'failed' ? 'bg-rose-500' : 'bg-amber-500'"
              :style="{ width: `${inspectionProgress}%` }"
            ></div>
          </div>

          <!-- 日志输出视窗 -->
          <div ref="inspectionLogRef" class="p-2.5 max-h-48 overflow-y-auto font-mono text-[11px] space-y-1 custom-scrollbar leading-relaxed">
            <div v-if="inspectionLogs.length === 0" class="text-slate-500 italic">
              等待巡检任务输出...
            </div>
            <div
              v-for="(log, idx) in inspectionLogs"
              :key="idx"
              class="flex items-start gap-1.5"
              :class="{
                'text-rose-400': log.event === 'failed',
                'text-emerald-400': log.event === 'completed',
                'text-amber-300': log.stage === 'scanning' || log.stage === 'diff_analysis',
                'text-slate-300': !['failed', 'completed'].includes(log.event) && !['scanning', 'diff_analysis'].includes(log.stage)
              }"
            >
              <span class="text-slate-600 select-none">&gt;</span>
              <span class="flex-1 break-all">{{ log.message }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 切换 & 筛选器 -->
      <div class="flex flex-wrap items-center justify-between border-b border-slate-200 dark:border-slate-700 pb-2 gap-2">
        <div class="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-medium rounded-lg transition-colors"
            :class="activeTab === 'pending'
              ? 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200 font-semibold'
              : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800'"
            @click="switchTab('pending')"
          >
            待处理项 ({{ pendingCount }})
          </button>
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-medium rounded-lg transition-colors"
            :class="activeTab === 'ignored'
              ? 'bg-slate-200 text-slate-800 dark:bg-slate-700 dark:text-slate-100 font-semibold'
              : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800'"
            @click="switchTab('ignored')"
          >
            已忽略 ({{ ignoredCount }})
          </button>
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-medium rounded-lg transition-colors"
            :class="activeTab === 'all'
              ? 'bg-primary/10 text-primary-dark dark:bg-primary-dark/40 dark:text-primary-hover font-semibold'
              : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800'"
            @click="switchTab('all')"
          >
            全部历史 ({{ totalAlertsCount }})
          </button>

          <!-- 全局模式下：数据集筛选下拉框 -->
          <div v-if="isGlobalMode && props.datasets && props.datasets.length > 0" class="flex items-center gap-1.5 ml-2">
            <span class="text-xs text-slate-400">筛选库:</span>
            <select
              v-model="selectedDatasetFilter"
              class="text-xs py-1 px-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-amber-500"
            >
              <option value="all">全部数据集 ({{ props.datasets.length }} 个)</option>
              <option v-for="d in props.datasets" :key="d.id" :value="d.id">
                {{ d.display_name || d.name }}
              </option>
            </select>
          </div>
        </div>

        <div class="text-xs flex items-center gap-1.5">
          <span v-if="!canEdit" class="inline-flex items-center gap-1 bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300 px-2 py-0.5 rounded border border-amber-200 dark:border-amber-800 text-[11px]">
            仅浏览模式 (需编辑权限进行处置)
          </span>
          <span v-else class="text-slate-500 text-[11px]">
            系统检测建议 · 需管理员确认操作
          </span>
        </div>
      </div>

      <!-- 差异类型 Pills 过滤与即时搜索栏 -->
      <div
        v-if="tabAlerts.length > 0"
        class="flex flex-wrap items-center justify-between gap-2.5 p-2 bg-slate-50/80 dark:bg-slate-800/40 rounded-xl border border-slate-200/80 dark:border-slate-700/60 text-xs"
      >
        <!-- 左侧：分类 Pills 胶囊标签 -->
        <div class="flex items-center gap-1.5 flex-wrap">
          <button
            type="button"
            class="px-2.5 py-1 rounded-lg text-xs font-medium transition-all flex items-center gap-1 cursor-pointer border"
            :class="selectedTypeFilter === 'all'
              ? 'bg-slate-900 text-white border-slate-900 dark:bg-slate-100 dark:text-slate-900 dark:border-slate-100 shadow-2xs font-semibold'
              : 'bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-700/60'"
            @click="selectedTypeFilter = 'all'"
          >
            <span>全部</span>
            <span
              class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none"
              :class="selectedTypeFilter === 'all' ? 'bg-white/20 text-white dark:bg-slate-900/20 dark:text-slate-900' : 'bg-slate-100 dark:bg-slate-700 text-slate-500'"
            >
              {{ tabAlerts.length }}
            </span>
          </button>

          <button
            v-if="typeCounts.missing_table > 0 || selectedTypeFilter === 'table_missing_in_db'"
            type="button"
            class="px-2.5 py-1 rounded-lg text-xs font-medium transition-all flex items-center gap-1 cursor-pointer border"
            :class="selectedTypeFilter === 'table_missing_in_db'
              ? 'bg-rose-600 text-white border-rose-600 shadow-2xs font-semibold'
              : 'bg-rose-50/70 dark:bg-rose-950/30 text-rose-700 dark:text-rose-300 border-rose-200 dark:border-rose-800 hover:bg-rose-100/80'"
            @click="selectedTypeFilter = selectedTypeFilter === 'table_missing_in_db' ? 'all' : 'table_missing_in_db'"
          >
            <span>物理表缺失</span>
            <span class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none bg-rose-200/80 text-rose-800 dark:bg-rose-900 dark:text-rose-200">
              {{ typeCounts.missing_table }}
            </span>
          </button>

          <button
            v-if="typeCounts.missing_column > 0 || selectedTypeFilter === 'missing_in_db'"
            type="button"
            class="px-2.5 py-1 rounded-lg text-xs font-medium transition-all flex items-center gap-1 cursor-pointer border"
            :class="selectedTypeFilter === 'missing_in_db'
              ? 'bg-amber-600 text-white border-amber-600 shadow-2xs font-semibold'
              : 'bg-amber-50/70 dark:bg-amber-950/30 text-amber-800 dark:text-amber-200 border-amber-200 dark:border-amber-800 hover:bg-amber-100/80'"
            @click="selectedTypeFilter = selectedTypeFilter === 'missing_in_db' ? 'all' : 'missing_in_db'"
          >
            <span>字段缺失</span>
            <span class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none bg-amber-200/80 text-amber-800 dark:bg-amber-900 dark:text-amber-200">
              {{ typeCounts.missing_column }}
            </span>
          </button>

          <button
            v-if="typeCounts.type_mismatch > 0 || selectedTypeFilter === 'type_mismatch'"
            type="button"
            class="px-2.5 py-1 rounded-lg text-xs font-medium transition-all flex items-center gap-1 cursor-pointer border"
            :class="selectedTypeFilter === 'type_mismatch'
              ? 'bg-primary text-white border-primary shadow-2xs font-semibold'
              : 'bg-primary/5 dark:bg-primary-dark/30 text-primary-dark dark:text-primary-hover border-primary/20 dark:border-primary-dark hover:bg-primary/10'"
            @click="selectedTypeFilter = selectedTypeFilter === 'type_mismatch' ? 'all' : 'type_mismatch'"
          >
            <span>类型不匹配</span>
            <span class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none bg-primary/20 text-primary-dark dark:bg-primary-dark dark:text-primary-hover">
              {{ typeCounts.type_mismatch }}
            </span>
          </button>

          <button
            v-if="typeCounts.new_column > 0 || selectedTypeFilter === 'new_in_db'"
            type="button"
            class="px-2.5 py-1 rounded-lg text-xs font-medium transition-all flex items-center gap-1 cursor-pointer border"
            :class="selectedTypeFilter === 'new_in_db'
              ? 'bg-primary text-white border-primary shadow-2xs font-semibold'
              : 'bg-sky-50/70 dark:bg-primary-dark/30 text-primary-dark dark:text-sky-300 border-sky-200 dark:border-primary-dark hover:bg-sky-100/80'"
            @click="selectedTypeFilter = selectedTypeFilter === 'new_in_db' ? 'all' : 'new_in_db'"
          >
            <span>物理新增字段</span>
            <span class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none bg-sky-200/80 text-primary-dark dark:bg-primary-dark dark:text-sky-200">
              {{ typeCounts.new_column }}
            </span>
          </button>

          <button
            v-if="typeCounts.missing_comment > 0 || selectedTypeFilter === 'missing_comment'"
            type="button"
            class="px-2.5 py-1 rounded-lg text-xs font-medium transition-all flex items-center gap-1 cursor-pointer border"
            :class="selectedTypeFilter === 'missing_comment'
              ? 'bg-primary text-white border-primary shadow-2xs font-semibold'
              : 'bg-cyan-50/70 dark:bg-primary-dark/30 text-cyan-700 dark:text-cyan-300 dark:text-cyan-300 border-cyan-200 dark:border-primary-dark hover:bg-cyan-100/80'"
            @click="selectedTypeFilter = selectedTypeFilter === 'missing_comment' ? 'all' : 'missing_comment'"
          >
            <span>备注缺失</span>
            <span class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none bg-cyan-200/80 text-cyan-700 dark:text-cyan-300 dark:bg-primary-dark dark:text-cyan-200">
              {{ typeCounts.missing_comment }}
            </span>
          </button>
        </div>

        <!-- 右侧：即时搜索框 -->
        <div class="relative flex items-center">
          <input
            v-model="searchKeyword"
            type="search"
            placeholder="搜索表名、字段名、数据集名..."
            class="text-xs pl-7 pr-6 py-1 w-44 sm:w-56 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-1 focus:ring-amber-500 transition-all placeholder:text-slate-400"
          />
          <MagnifyingGlassIcon class="pointer-events-none absolute left-2 h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
          <button
            v-if="searchKeyword"
            type="button"
            class="absolute right-2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 text-xs cursor-pointer"
            @click="searchKeyword = ''"
          >
            ✕
          </button>
        </div>
      </div>

      <!-- 忽略规则说明条 -->
      <div
        v-if="activeTab === 'pending' && tabAlerts.length > 0"
        class="flex flex-wrap items-start justify-between gap-2 px-3 py-2 rounded-xl border border-sky-200/80 dark:border-primary-dark bg-sky-50/70 dark:bg-primary-dark/20 text-[12px] leading-relaxed text-slate-600 dark:text-slate-300"
      >
        <div class="flex items-start gap-2">
          <span class="shrink-0">ⓘ</span>
          <span>
            <b class="text-slate-800 dark:text-slate-100">忽略规则：</b>可忽略「物理新增字段、类型不匹配、备注缺失」，忽略后下次巡检不再提示；<b class="text-slate-800 dark:text-slate-100">删除类差异（字段缺失 / 整表缺失）必须处理，不可忽略</b>。
          </span>
        </div>
        <button
          v-if="ignoredCount > 0"
          type="button"
          class="text-primary-dark dark:text-primary-hover font-semibold hover:underline cursor-pointer shrink-0"
          @click="switchTab('ignored')"
        >
          查看已忽略 ({{ ignoredCount }}) →
        </button>
      </div>
      <div
        v-else-if="activeTab === 'ignored' && tabAlerts.length > 0"
        class="flex items-start gap-2 px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/50 text-[12px] leading-relaxed text-slate-600 dark:text-slate-300"
      >
        <span class="shrink-0">🔕</span>
        <span>
          <b class="text-slate-800 dark:text-slate-100">已忽略的差异：</b>后续巡检命中同一差异时不再提示，也不会生成待处理告警。可按类型筛选 / 搜索，随时单条或批量取消忽略。
        </span>
      </div>

      <!-- 批量快捷操作栏（待处理 Tab） -->
      <div
        v-if="activeTab === 'pending' && tabAlerts.length > 0 && (pendingMissingTableCount > 0 || pendingNewCount > 0 || pendingMissingCount > 0 || pendingMismatchCount > 0 || pendingMissingCommentCount > 0)"
        class="flex flex-wrap items-center justify-between gap-2 p-2.5 bg-slate-50 dark:bg-slate-800/60 rounded-xl border border-slate-200 dark:border-slate-700/80 text-xs"
      >
        <div class="flex flex-wrap items-center gap-2.5">
          <label
            class="inline-flex items-center gap-1.5 text-slate-600 dark:text-slate-300 font-medium select-none"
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
            <span>全选可忽略 ({{ selectableAlerts.length }})</span>
          </label>
          <span class="text-slate-400">已选 {{ selectedAlerts.length }} 项</span>
          <span v-if="selectableAlerts.length === 0" class="text-slate-400">当前视图没有可忽略的差异</span>
        </div>
        <div class="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            :disabled="!canEdit || isBatchProcessing || processingId !== null || selectedAlerts.length === 0"
            :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
            class="px-2.5 py-1 font-semibold rounded-lg bg-amber-600 hover:bg-amber-700 text-white shadow-2xs transition-colors flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer text-xs"
            @click="handleBatchIgnoreSelected"
          >
            批量忽略所选 ({{ selectedAlerts.length }})
          </button>
          <button
            v-if="pendingMissingTableCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'table_missing_in_db')"
            type="button"
            :disabled="!canEdit || processingId !== null || isBatchProcessing"
            :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
            class="px-2.5 py-1 font-semibold rounded-lg bg-rose-700 hover:bg-rose-800 text-white shadow-2xs transition-colors flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer text-xs"
            @click="handleBatchResolve('drop_table', 'table_missing_in_db')"
          >
            <ArrowDownTrayIcon class="h-3.5 w-3.5" aria-hidden="true" /> 一键下线全部缺失表 ({{ pendingMissingTableCount }})
          </button>
          <button
            v-if="pendingMismatchCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'type_mismatch')"
            type="button"
            :disabled="!canEdit || processingId !== null || isBatchProcessing"
            :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
            class="px-2.5 py-1 font-semibold rounded-lg bg-primary hover:bg-primary-dark text-white shadow-2xs transition-colors flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer text-xs"
            @click="handleBatchResolve('sync_type', 'type_mismatch')"
          >
            <ArrowPathIcon class="h-3.5 w-3.5" aria-hidden="true" /> 一键同步全部类型差异 ({{ pendingMismatchCount }})
          </button>
          <button
            v-if="pendingNewCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'new_in_db')"
            type="button"
            :disabled="!canEdit || processingId !== null || isBatchProcessing"
            :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
            class="px-2.5 py-1 font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white shadow-2xs transition-colors flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer text-xs"
            @click="handleBatchResolve('add_column', 'new_in_db')"
          >
            <PlusCircleIcon class="h-3.5 w-3.5" aria-hidden="true" /> 一键收录全部新增字段 ({{ pendingNewCount }})
          </button>
          <button
            v-if="pendingMissingCount > 0 && (selectedTypeFilter === 'all' || selectedTypeFilter === 'missing_in_db')"
            type="button"
            :disabled="!canEdit || processingId !== null || isBatchProcessing"
            :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
            class="px-2.5 py-1 font-semibold rounded-lg bg-rose-600 hover:bg-rose-700 text-white shadow-2xs transition-colors flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer text-xs"
            @click="handleBatchResolve('drop_column', 'missing_in_db')"
          >
            <TrashIcon class="h-3.5 w-3.5" aria-hidden="true" /> 一键下线全部缺失字段 ({{ pendingMissingCount }})
          </button>
        </div>
      </div>

      <!-- 批量取消忽略栏（已忽略 Tab） -->
      <div
        v-else-if="activeTab === 'ignored' && filteredAlerts.length > 0"
        class="flex flex-wrap items-center justify-between gap-2 p-2.5 bg-slate-50 dark:bg-slate-800/60 rounded-xl border border-slate-200 dark:border-slate-700/80 text-xs"
      >
        <div class="flex flex-wrap items-center gap-2.5">
          <label
            class="inline-flex items-center gap-1.5 text-slate-600 dark:text-slate-300 font-medium select-none"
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
            <span>全选 ({{ selectableAlerts.length }})</span>
          </label>
          <span class="text-slate-400">已选 {{ selectedAlerts.length }} 项</span>
        </div>
        <div class="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            :disabled="!canEdit || isBatchProcessing || processingId !== null || selectedAlerts.length === 0"
            :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
            class="px-2.5 py-1 font-semibold rounded-lg bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-600 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-700 shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer text-xs"
            @click="handleBatchUnignoreSelected"
          >
            取消忽略所选 ({{ selectedAlerts.length }})
          </button>
        </div>
      </div>

      <!-- 列表内容区 -->
      <div v-if="loading" class="py-12 text-center text-xs text-slate-400">
        正在读取 Schema 差异列表...
      </div>

      <div v-else-if="fetchError" class="py-12 text-center space-y-2">
        <div class="text-2xl">⚠️</div>
        <div class="text-sm font-medium text-rose-600 dark:text-rose-400">
          读取 Schema 差异列表失败
        </div>
        <div class="text-xs text-slate-400 max-w-sm mx-auto">{{ fetchError }}</div>
        <button
          type="button"
          class="mt-2 px-3 py-1 text-xs text-primary-dark dark:text-primary-hover hover:underline cursor-pointer"
          @click="fetchAlerts()"
        >
          重新加载
        </button>
      </div>

      <div v-else-if="tabAlerts.length === 0" class="py-12 text-center space-y-2">
        <div class="text-3xl">
          <span v-if="activeTab === 'ignored'">🔕</span>
          <span v-else-if="activeTab === 'all'">📭</span>
          <CheckCircleIcon v-else class="h-8 w-8" aria-hidden="true" />
        </div>
        <div class="text-sm font-medium text-slate-700 dark:text-slate-300">
          {{ activeTab === 'ignored' ? '当前没有已忽略的差异' : activeTab === 'all' ? '暂无 Schema 漂移告警记录' : '太棒了！当前没有待处理的 Schema 漂移告警' }}
        </div>
        <div class="text-xs text-slate-400 max-w-sm mx-auto">
          <template v-if="activeTab === 'ignored'">在「待处理项」中忽略可忽略的差异后，会出现在这里，可随时取消忽略。</template>
          <template v-else-if="activeTab === 'all'">巡检或运行时检出的漂移告警会记录在这里。</template>
          <template v-else>若底层表刚刚发生过 DDL 变更，您可以点击「{{ isGlobalMode ? '全量巡检' : '物理结构巡检' }}」进行主动探测。</template>
        </div>
      </div>

      <div v-else-if="filteredAlerts.length === 0" class="py-12 text-center space-y-2">
        <div class="text-2xl"><MagnifyingGlassIcon class="h-7 w-7" aria-hidden="true" /></div>
        <div class="text-sm font-medium text-slate-700 dark:text-slate-300">
          未找到符合当前筛选条件的差异项
        </div>
        <div class="text-xs text-slate-400 max-w-sm mx-auto">
          <template v-if="searchKeyword">当前分类【{{ getFilterTypeName(selectedTypeFilter) }}】下未匹配到包含「{{ searchKeyword }}」的表或字段。</template>
          <template v-else>当前分类【{{ getFilterTypeName(selectedTypeFilter) }}】下暂无差异项。</template>
        </div>
        <button
          type="button"
          class="mt-2 px-3 py-1 text-xs text-amber-600 dark:text-amber-400 hover:underline cursor-pointer"
          @click="resetFilters"
        >
          重置筛选条件
        </button>
      </div>

      <div v-else class="space-y-3 max-h-[55vh] overflow-y-auto pr-1 custom-scrollbar">
        <div
          v-for="alert in filteredAlerts"
          :key="alert.id"
          class="p-3.5 rounded-xl border transition-all"
          :class="{
            'bg-rose-50/70 dark:bg-rose-950/30 border-rose-300 dark:border-rose-800/80': alert.status === 0 && alert.drift_type === 'table_missing_in_db',
            'bg-amber-50/60 dark:bg-amber-950/20 border-amber-200 dark:border-amber-800/60': alert.status === 0 && alert.drift_type === 'missing_in_db',
            'bg-sky-50/60 dark:bg-primary-dark/20 border-sky-200 dark:border-sky-800/60': alert.status === 0 && alert.drift_type === 'new_in_db',
            'bg-primary/5 dark:bg-primary-dark/20 border-primary/20 dark:border-primary/30': alert.status === 0 && alert.drift_type === 'type_mismatch',
            'bg-cyan-50/60 dark:bg-primary-dark/20 border-cyan-200 dark:border-cyan-800/60': alert.status === 0 && alert.drift_type === 'missing_comment',
            'bg-slate-50 dark:bg-slate-800/40 border-slate-200 dark:border-slate-700': alert.status !== 0,
            'opacity-70': alert.status !== 0 && activeTab === 'all',
            'ring-2 ring-primary/30': isAlertSelected(alert.id),
          }"
        >
          <div class="flex items-start gap-2.5">
            <input
              v-if="isSelectableAlert(alert)"
              type="checkbox"
              class="mt-1 h-4 w-4 shrink-0 rounded border-slate-300 accent-primary cursor-pointer disabled:cursor-not-allowed"
              :checked="isAlertSelected(alert.id)"
              :disabled="!canEdit || isBatchProcessing || processingId !== null"
              :aria-label="`选择 ${alert.table_name}.${alert.column_name}`"
              @change="toggleSelectAlert(alert.id, $event)"
            />
            <div class="flex items-start justify-between gap-3 flex-1 min-w-0">
            <div class="space-y-1 flex-1">
              <div class="flex items-center gap-2 flex-wrap">
                <!-- 全局模式下展示所属数据集 -->
                <button
                  v-if="isGlobalMode"
                  type="button"
                  title="点击仅筛选该数据集"
                  class="px-2 py-0.5 text-[10px] font-semibold rounded-md bg-primary/5 hover:bg-primary/10 text-primary-dark dark:bg-primary-dark/40 dark:text-primary-hover border border-primary/20 dark:border-primary-dark transition-colors flex items-center gap-1 cursor-pointer"
                  @click="selectedDatasetFilter = alert.dataset_id"
                >
                  <CircleStackIcon class="h-3.5 w-3.5" aria-hidden="true" /> {{ alert.dataset_name || `数据集 #${alert.dataset_id}` }}
                </button>

                <span class="font-mono font-semibold text-sm text-slate-900 dark:text-slate-100">
                  <template v-if="alert.drift_type === 'table_missing_in_db'">
                    <span class="text-rose-600 dark:text-rose-400 underline decoration-rose-400/50 underline-offset-2">{{ alert.table_name }}</span>
                    <span class="text-xs text-rose-500 font-medium ml-1.5">[整表物理缺失]</span>
                  </template>
                  <template v-else>
                    {{ alert.table_name }}.<span class="text-amber-600 dark:text-amber-400 underline decoration-amber-400/50 underline-offset-2">{{ alert.column_name }}</span>
                  </template>
                </span>

                <span
                  v-if="alert.drift_type === 'table_missing_in_db'"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-rose-200/80 text-rose-800 dark:bg-rose-950/80 dark:text-rose-200 border border-rose-300 dark:border-rose-700"
                >
                  物理表已不存在
                </span>
                <span
                  v-else-if="alert.drift_type === 'missing_in_db'"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-rose-100 text-rose-700 dark:bg-rose-900/40 dark:text-rose-300 border border-rose-200 dark:border-rose-800"
                >
                  物理库已缺失
                </span>
                <span
                  v-else-if="alert.drift_type === 'new_in_db'"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-sky-100 text-primary-dark dark:bg-primary-dark/40 dark:text-sky-300 border border-sky-200 dark:border-primary-dark"
                >
                  物理库新增字段
                </span>
                <span
                  v-else-if="alert.drift_type === 'type_mismatch'"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-primary/10 text-primary-dark dark:bg-primary-dark/40 dark:text-primary-hover border border-primary/20 dark:border-primary-dark"
                >
                  物理类型不匹配
                </span>
                <span
                  v-else-if="alert.drift_type === 'missing_comment'"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-cyan-100 text-cyan-700 dark:text-cyan-300 dark:bg-primary-dark/40 dark:text-cyan-300 border border-cyan-200 dark:border-primary-dark"
                >
                  字段备注缺失
                </span>

                <span class="px-1.5 py-0.5 text-[10px] rounded bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                  {{ alert.source === 'runtime' ? '⚡ 运行时物理报错反哺' : '🔍 结构巡检发现' }}
                </span>

                <span
                  v-if="alert.status === 2"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-slate-200 text-slate-700 dark:bg-slate-700 dark:text-slate-200 border border-slate-300 dark:border-slate-600"
                >
                  已忽略
                </span>
                <span
                  v-else-if="alert.status === 1"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800"
                >
                  ✓ 已处置
                </span>
                <span
                  v-else-if="activeTab === 'all'"
                  class="px-2 py-0.5 text-[11px] font-semibold rounded bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200 border border-amber-200 dark:border-amber-800"
                >
                  待处理
                </span>

                <span
                  v-if="alert.hit_count > 1"
                  class="px-1.5 py-0.5 text-[10px] font-mono font-bold rounded bg-amber-200/80 text-amber-800 dark:bg-amber-900/80 dark:text-amber-200"
                >
                  累计 {{ alert.hit_count }} 次
                </span>
              </div>

              <div class="text-xs text-slate-500 dark:text-slate-400">
                检出时间: {{ alert.created_at ? new Date(alert.created_at).toLocaleString() : '未知' }}
                <template v-if="alert.status === 2">
                  · 已忽略于 {{ formatAlertTime(alert.ignored_at || alert.updated_at) }}<template v-if="alert.ignored_by">（{{ alert.ignored_by }}）</template>
                </template>
                <template v-if="alert.status === 1">
                  · {{ resolvedNote(alert.drift_type) }}
                </template>
              </div>

              <div v-if="activeTab === 'ignored' && alert.status === 2" class="pt-0.5">
                <span class="inline-flex items-center gap-1 text-[11px] text-slate-500 dark:text-slate-400 bg-slate-100 dark:bg-slate-800 border border-dashed border-slate-300 dark:border-slate-600 rounded-md px-2 py-1">
                  <template v-if="isIgnorableType(alert.drift_type)">
                    🔕 已忽略：后续巡检命中同一差异不再提示，也不会生成待处理告警
                  </template>
                  <template v-else-if="isDeletionType(alert.drift_type)">
                    🔒 删除类差异不支持忽略：取消忽略后将恢复为待处理，需下线处理
                  </template>
                  <template v-else>
                    该差异不支持忽略：取消忽略后将恢复为待处理
                  </template>
                </span>
              </div>

              <!-- 报错样例折叠 -->
              <div v-if="alert.error_sample" class="pt-1">
                <button
                  type="button"
                  class="text-[11px] text-slate-500 hover:text-slate-700 dark:hover:text-slate-300 underline flex items-center gap-1"
                  @click="toggleSample(alert.id)"
                >
                  <span>{{ expandedSamples[alert.id] ? '▾ 收起报错详情' : '▸ 查看物理报错详情' }}</span>
                </button>
                <div
                  v-if="expandedSamples[alert.id]"
                  class="mt-1 p-2 bg-slate-900 text-slate-200 font-mono text-[11px] rounded leading-relaxed break-all border border-slate-800"
                >
                  {{ alert.error_sample }}
                </div>
              </div>
            </div>

            <!-- 操作按钮 -->
            <div class="flex items-center gap-1.5 shrink-0 pt-0.5">
              <template v-if="alert.status === 0">
                <button
                  v-if="alert.drift_type === 'table_missing_in_db'"
                  type="button"
                  :disabled="!canEdit || processingId !== null || isBatchProcessing"
                  :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                  class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-rose-600 hover:bg-rose-700 text-white shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                  @click="handleResolve(alert, 'drop_table')"
                >
                  下线整表
                </button>
                <button
                  v-else-if="alert.drift_type === 'missing_in_db'"
                  type="button"
                  :disabled="!canEdit || processingId !== null || isBatchProcessing"
                  :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                  class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-rose-600 hover:bg-rose-700 text-white shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                  @click="handleResolve(alert, 'drop_column')"
                >
                  下线该字段
                </button>
                <button
                  v-else-if="alert.drift_type === 'new_in_db'"
                  type="button"
                  :disabled="!canEdit || processingId !== null || isBatchProcessing"
                  :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                  class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                  @click="handleResolve(alert, 'add_column')"
                >
                  添加到数据集
                </button>
                <button
                  v-else-if="alert.drift_type === 'type_mismatch'"
                  type="button"
                  :disabled="!canEdit || processingId !== null || isBatchProcessing"
                  :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                  class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-primary hover:bg-primary-dark text-white shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                  @click="handleResolve(alert, 'sync_type')"
                >
                  同步物理类型
                </button>
                <button
                  v-else-if="alert.drift_type === 'missing_comment'"
                  type="button"
                  :disabled="!canEdit || processingId !== null || isBatchProcessing"
                  :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                  class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-primary hover:bg-primary-dark text-white shadow-2xs transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                  @click="handleResolve(alert, 'update_comment')"
                >
                   补备注
                </button>
                <button
                  v-if="isIgnorableType(alert.drift_type)"
                  type="button"
                  :disabled="!canEdit || processingId !== null || isBatchProcessing"
                  :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                  class="px-2.5 py-1 text-xs font-medium rounded-lg bg-slate-100 hover:bg-slate-200 dark:bg-slate-700 dark:hover:bg-slate-600 text-slate-700 dark:text-slate-300 transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                  @click="handleResolve(alert, 'ignore')"
                >
                  忽略
                </button>
                <div
                  v-if="!isIgnorableType(alert.drift_type)"
                  class="flex flex-col items-end text-right text-[10px] leading-tight text-slate-400 dark:text-slate-500 shrink-0"
                >
                  <template v-if="isDeletionType(alert.drift_type)">
                    <span class="font-semibold">🔒 删除类差异</span>
                    <span>必须处理 · 不可忽略</span>
                  </template>
                  <span v-else>不可忽略</span>
                </div>
              </template>
              <template v-else-if="alert.status === 2 && activeTab === 'ignored'">
                <button
                  type="button"
                  :disabled="!canEdit || processingId !== null || isBatchProcessing"
                  :title="!canEdit ? '需具备数据集编辑权限方可操作' : undefined"
                  class="px-2.5 py-1 text-xs font-semibold rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-700 transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                  @click="handleUnignore(alert)"
                >
                  {{ processingId === alert.id ? '处理中...' : '取消忽略' }}
                </button>
              </template>
            </div>
          </div>
          </div>
        </div>
      </div>

      <!-- 底部关闭 -->
      <div class="flex justify-end pt-2">
        <button
          type="button"
          class="px-4 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 dark:text-slate-300 dark:bg-slate-800 dark:hover:bg-slate-700 rounded-lg transition-colors cursor-pointer"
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
    :title="`✏️ 补充字段备注 - ${updateCommentCurrent.alert.table_name}.${updateCommentCurrent.alert.column_name}`"
    :size="'max-w-xl'"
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
