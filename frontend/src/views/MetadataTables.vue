<script setup lang="ts">
import { ExclamationTriangleIcon } from "@heroicons/vue/24/outline";
import { ref, onMounted, onUnmounted, computed, watch, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import axios from '../utils/axios'
import { metadataApi } from '../api/metadata'
import type { Dataset, Table, Metric, Relationship, RecommendColumnSemanticResult } from '../api/metadata'
import type { RagFlowConfigSummary } from '../api/ragflow'

import MetricList from '../components/metadata/MetricList.vue'
import RelationshipList from '../components/metadata/RelationshipList.vue'
import SmartImportWizard from '../components/metadata/SmartImportWizard.vue'
import SmartMetricModal from '../components/metadata/SmartMetricModal.vue'
import SchemaGraph from '../components/metadata/SchemaGraph.vue'
import ChangelogList from '../components/metadata/ChangelogList.vue'
import DatasetPermissionConsole from '../components/metadata/DatasetPermissionConsole.vue'
import RowPolicyConfigModal from '../components/metadata/RowPolicyConfigModal.vue'
import ConfirmModal from '../components/ConfirmModal.vue'
import MetadataDriftAlertsDrawer from '../components/metadata/MetadataDriftAlertsDrawer.vue'
import MetadataOutlineTree from '../components/metadata/MetadataOutlineTree.vue'
import type { OutlineSelection } from '../components/metadata/MetadataOutlineTree.vue'
import MetadataCommandPalette from '../components/metadata/MetadataCommandPalette.vue'
import { useUser } from '../composables/useUser'
import { useToast } from '../composables/useToast'
import { copyToClipboard } from '../utils/clipboard'
import { createSseLineParser } from '../utils/chartRenderer'
import { CircleStackIcon, KeyIcon, MagnifyingGlassIcon, SparklesIcon } from '@heroicons/vue/24/outline'

const { isAdmin: _isAdmin, hasPermission } = useUser()
const { showToast } = useToast()

const route = useRoute()
const datasetId = computed(() => Number(route.params.id))

const dataset = ref<Dataset | null>(null)
const tables = ref<Table[]>([])
const datasetMetrics = ref<Metric[]>([])
const datasetRelationships = ref<Relationship[]>([])
const loading = ref(false)
const togglingDatasetStatus = ref(false)

// Schema 巡检与漂移告警状态
const driftCount = ref<number>(0)
const showDriftDrawer = ref(false)

let datasetDriftSeq = 0

const fetchDatasetDriftCount = async () => {
  const id = datasetId.value
  if (!id) return
  const seq = ++datasetDriftSeq
  try {
    const summary = await metadataApi.getDriftSummary()
    if (seq !== datasetDriftSeq || id !== datasetId.value) return
    driftCount.value = summary.data?.datasets?.[id] || 0
  } catch (e) {
    console.error('Failed to fetch dataset drift count', e)
  }
}

const handleDriftResolved = () => {
  fetchDatasetDriftCount()
  fetchDatasetInfo()
}
const showImportModal = ref(false)
const showFullDescription = ref(false)
const showMetricModal = ref(false)
const metricModalInitialTables = ref<string[]>([])
const showYamlModal = ref(false)
const showEditModal = ref(false)
const showCreateTableModal = ref(false)
const yamlContent = ref('')
let yamlRequestSeq = 0

// AI 字段语义推荐
const showColumnAiModal = ref(false)
const columnAiLoading = ref(false)
const columnAiSaving = ref(false)
const columnAiDirectSave = ref(false)
const columnAiTargetCol = ref<any>(null)
const columnAiTargetTable = ref<any>(null)
const columnAiTargetTableName = ref('')
const columnAiTargetColName = ref('')
const columnAiResult = ref<RecommendColumnSemanticResult | null>(null)
const columnAiError = ref('')
const columnAiTerm = ref('')
const columnAiDesc = ref('')
const columnAiSynonymsInput = ref('')
let columnAiRequestSeq = 0
let columnAiAbortController: AbortController | null = null

const openColumnAiRecommendation = async (col: any, tableObj: any) => {
  const colName = String(col?.physical_name || '').trim()
  if (!colName) {
    showToast('请先输入物理字段名', 'warning')
    return
  }
  const dsId = dataset.value?.id || datasetId.value
  if (!dsId) return

  // 取消前序在途请求并递增序号，防止慢响应覆盖后续切换的目标字段
  columnAiAbortController?.abort()
  const controller = new AbortController()
  columnAiAbortController = controller
  const reqSeq = ++columnAiRequestSeq
  const tableName = String(tableObj?.physical_name || '')

  // 在编辑表/新建表弹窗内点开只回填表单；从单表/单字段详情直接点开则应用时持久化到后端
  columnAiDirectSave.value = !(showEditModal.value || showCreateTableModal.value)
  columnAiTargetCol.value = col
  columnAiTargetTable.value = tableObj
  columnAiTargetTableName.value = tableName
  columnAiTargetColName.value = colName
  showColumnAiModal.value = true
  columnAiLoading.value = true
  columnAiResult.value = null
  columnAiError.value = ''
  columnAiTerm.value = col.term || ''
  columnAiDesc.value = col.description || ''
  columnAiSynonymsInput.value = Array.isArray(col.synonyms) ? col.synonyms.join(', ') : ''

  try {
    const res = await metadataApi.recommendColumnSemantic(
      dsId,
      {
        table_name: tableName,
        column_name: colName,
        physical_type: col.type || null,
        current_term: col.term || null,
        current_description: col.description || null,
        with_samples: true,
      },
      { signal: controller.signal },
    )
    if (reqSeq !== columnAiRequestSeq) return
    const data = res.data
    columnAiResult.value = data
    if (data.physical_exists) {
      if (data.term) columnAiTerm.value = data.term
      if (data.description) columnAiDesc.value = data.description
      if (data.synonyms && data.synonyms.length > 0) {
        columnAiSynonymsInput.value = data.synonyms.join(', ')
      }
    }
  } catch (err: any) {
    if (reqSeq !== columnAiRequestSeq || controller.signal.aborted || err?.code === 'ERR_CANCELED') return
    const msg = err?.response?.data?.detail || '获取语义推荐失败'
    columnAiError.value = msg
    showToast(msg, 'error')
  } finally {
    if (reqSeq === columnAiRequestSeq) {
      columnAiLoading.value = false
      if (columnAiAbortController === controller) {
        columnAiAbortController = null
      }
    }
  }
}

const applyColumnAiRecommendation = async () => {
  if (!columnAiTargetCol.value || columnAiSaving.value || columnAiLoading.value) return
  const currentColName = String(columnAiTargetCol.value.physical_name || '').trim()
  const currentTableName = String(columnAiTargetTable.value?.physical_name || '')
  if (
    currentColName !== columnAiTargetColName.value ||
    currentTableName !== columnAiTargetTableName.value
  ) {
    showToast('目标字段已变化，请重新发起语义推荐', 'warning')
    return
  }

  const nextTerm = columnAiTerm.value.trim()
  const nextDesc = columnAiDesc.value.trim()
  const nextSynonyms = columnAiSynonymsInput.value
    .split(/[,，]/)
    .map((s) => s.trim())
    .filter(Boolean)

  if (columnAiDirectSave.value && columnAiTargetTable.value) {
    // 详情页直改：从当前 tables 取最新表（轮询/他人修改可能已替换旧对象），回写字段并持久化
    const dsId = dataset.value?.id || datasetId.value
    if (!dsId) return
    const latestTable = tables.value.find((t) => t.physical_name === columnAiTargetTableName.value)
    if (!latestTable) {
      showToast('目标表已变化，请重新发起语义推荐', 'warning')
      return
    }
    const tableClone: Table = JSON.parse(JSON.stringify(latestTable))
    const target = (tableClone.columns || []).find((c) => c.physical_name === currentColName)
    if (!target) {
      showToast('目标字段已变化，请重新发起语义推荐', 'warning')
      return
    }
    if (nextTerm) target.term = nextTerm
    target.description = nextDesc
    target.synonyms = nextSynonyms
    const saveSeq = columnAiRequestSeq
    columnAiSaving.value = true
    try {
      normalizeHierarchyOrder(tableClone)
      await metadataApi.saveTable(dsId, tableClone)
      if (saveSeq === columnAiRequestSeq) {
        closeColumnAiModal()
      }
      showToast(`已保存字段 [${target.physical_name}] 的 AI 语义推荐`, 'success')
      await fetchDatasetInfo()
    } catch (err: any) {
      showToast(err?.response?.data?.detail || '保存字段语义失败', 'error')
    } finally {
      columnAiSaving.value = false
    }
    return
  }

  if (nextTerm) {
    columnAiTargetCol.value.term = nextTerm
  }
  columnAiTargetCol.value.description = nextDesc
  columnAiTargetCol.value.synonyms = nextSynonyms
  const saveHint = showCreateTableModal.value ? '立即创建' : '保存修改'
  closeColumnAiModal()
  showToast(`已应用语义到字段 [${currentColName}]，请记得点击右下角「${saveHint}」以提交生效`, 'success')
}

const closeColumnAiModal = () => {
  columnAiRequestSeq += 1
  columnAiAbortController?.abort()
  columnAiAbortController = null
  showColumnAiModal.value = false
  columnAiLoading.value = false
  columnAiDirectSave.value = false
  columnAiTargetCol.value = null
  columnAiTargetTable.value = null
  columnAiTargetTableName.value = ''
  columnAiTargetColName.value = ''
  columnAiResult.value = null
  columnAiError.value = ''
}

const openSmartMetricModalForTable = (tableName: string) => {
  metricModalInitialTables.value = [tableName]
  showMetricModal.value = true
}

const openGlobalSmartMetricModal = () => {
  metricModalInitialTables.value = []
  showMetricModal.value = true
}

const newTable = ref<Table>({
  physical_name: '',
  term: '',
  description: '',
  columns: []
})
const editColumnFilter = ref('')
const createColumnFilter = ref('')
// 正在编辑的行会「钉住」：过滤词命中后把字段改成不再匹配，也不能把这一行从正在输入的列表里卸载。
const editFilterPinned = ref<Set<number>>(new Set())
const createFilterPinned = ref<Set<number>>(new Set())
const showEditOptimization = ref(false)
const showCreateOptimization = ref(false)
const tableSaving = ref(false)

const filteredEditColumns = computed(() => {
  const cols = editingTable.value?.columns || []
  const q = editColumnFilter.value.trim().toLowerCase()
  return cols
    .map((col, originalIndex) => ({ col, originalIndex }))
    .filter(({ col, originalIndex }) => {
      if (editFilterPinned.value.has(originalIndex)) return true
      if (!q) return true
      return [col.physical_name, col.term, col.description, col.type].some((v) =>
        String(v || '').toLowerCase().includes(q),
      )
    })
})

const filteredCreateColumns = computed(() => {
  const cols = newTable.value.columns || []
  const q = createColumnFilter.value.trim().toLowerCase()
  return cols
    .map((col, originalIndex) => ({ col, originalIndex }))
    .filter(({ col, originalIndex }) => {
      if (createFilterPinned.value.has(originalIndex)) return true
      if (!q) return true
      return [col.physical_name, col.term, col.description, col.type].some((v) =>
        String(v || '').toLowerCase().includes(q),
      )
    })
})

watch(editColumnFilter, () => {
  editFilterPinned.value = new Set()
})
watch(createColumnFilter, () => {
  createFilterPinned.value = new Set()
})

const pinEditColumnRow = (originalIndex: number) => {
  if (!editColumnFilter.value.trim()) return
  editFilterPinned.value.add(originalIndex)
}
const pinCreateColumnRow = (originalIndex: number) => {
  if (!createColumnFilter.value.trim()) return
  createFilterPinned.value.add(originalIndex)
}

const shiftPinnedIndexesAfterRemove = (pinned: Set<number>, removedIndex: number) => {
  const next = new Set<number>()
  pinned.forEach((index) => {
    if (index < removedIndex) next.add(index)
    else if (index > removedIndex) next.add(index - 1)
  })
  return next
}

const addCreateColumn = () => {
  createColumnFilter.value = ''
  newTable.value.columns.push({
    physical_name: '',
    term: '',
    type: 'String',
    description: '',
    dimension_role: 'none',
    hierarchy_group: '',
    hierarchy_order: undefined,
  })
}

const removeCreateColumn = (index: number) => {
  newTable.value.columns.splice(index, 1)
  createFilterPinned.value = shiftPinnedIndexesAfterRemove(createFilterPinned.value, index)
}

const editPartitionDraft = ref('')
const editIndexDraft = ref('')
const createPartitionDraft = ref('')
const createIndexDraft = ref('')

const parseOptimizationDraft = (raw: string): string[] =>
  raw.split(',').map((item) => item.trim()).filter(Boolean)

const openCreateTableModal = () => {
  newTable.value = {
    physical_name: '',
    term: '',
    description: '',
    columns: [
      { physical_name: 'id', term: '主键ID', type: 'Int64', description: '唯一标识', is_primary: true, dimension_role: 'none' }
    ]
  }
  createColumnFilter.value = ''
  createFilterPinned.value = new Set()
  createPartitionDraft.value = ''
  createIndexDraft.value = ''
  showCreateOptimization.value = false
  showCreateTableModal.value = true
}

const syncOptimizationDraft = (
  table: Table | null,
  key: 'partition_fields' | 'index_fields',
  draft: string,
) => {
  if (!table) return
  table[key] = parseOptimizationDraft(draft)
}

const optimizationFieldsText = (fields?: string[]) => (fields || []).join(', ')

// 「序号」输入框用了 v-model.number：用户把已填的数字删空时它给出的是空串而非数字，
// 而后端 hierarchy_order 是 Optional[int]，空串会直接 422 让整张表保存失败。
// 这里在提交前统一归一：空串 → null（清空即可取消层级序号）。
const normalizeHierarchyOrder = (table: Table | null) => {
  if (!table?.columns) return
  table.columns.forEach((col) => {
    if ((col.hierarchy_order as unknown) === '') {
      col.hierarchy_order = null
    }
  })
}

const handleCreateTable = async () => {
  if (tableSaving.value) return
  const physicalName = String(newTable.value.physical_name || '').trim()
  const term = String(newTable.value.term || '').trim()
  if (!physicalName || !term) {
    showToast('请填写表物理名和业务名', 'warning')
    return
  }
  newTable.value.physical_name = physicalName
  newTable.value.term = term
  newTable.value.partition_fields = parseOptimizationDraft(createPartitionDraft.value)
  newTable.value.index_fields = parseOptimizationDraft(createIndexDraft.value)
  tableSaving.value = true
  try {
    normalizeHierarchyOrder(newTable.value)
    await metadataApi.saveTable(datasetId.value, newTable.value)
    showCreateTableModal.value = false
    showToast(`已创建数据表 [${newTable.value.physical_name}]`, 'success')
    fetchDatasetInfo()
  } catch (e: any) {
    console.error('Create table failed', e)
    showToast(e?.response?.data?.detail || '创建数据表失败', 'error')
  } finally {
    tableSaving.value = false
  }
}

// Search and Filter
const searchQuery = ref('')
const expandedTables = ref<Record<string, boolean>>({})

const toggleTableExpand = (tableName: string) => {
  expandedTables.value[tableName] = !expandedTables.value[tableName]
}
const filteredTables = computed(() => {
  if (!searchQuery.value) return tables.value
  const q = searchQuery.value.toLowerCase()
  return tables.value.filter(t => 
    t.physical_name.toLowerCase().includes(q) || 
    (t.term && t.term.toLowerCase().includes(q)) ||
    (t.description && t.description.toLowerCase().includes(q))
  )
})

// Tabs / 左树深链兼容
// 支持从外部带 ?tab= 直接落到某个模块（数据集卡片的「权限管理」等靠它直达）
const VALID_TABS = ['dataset', 'tables', 'metrics', 'relationships', 'quality', 'visualization', 'changelog', 'permissions']

// 左树选中态：URL 明确带了 ?tab= 时落到对应模块，否则默认展示数据集概览
const resolveInitialOutline = (): OutlineSelection => {
  const tab = String(route.query.tab || '').trim()
  if (VALID_TABS.includes(tab)) {
    return { kind: tab as OutlineSelection['kind'] }
  }
  return { kind: 'dataset' }
}
const outlineSelection = ref<OutlineSelection>(resolveInitialOutline())
const outlineTreeRef = ref<InstanceType<typeof MetadataOutlineTree> | null>(null)
// 移动端默认收起目录树，避免详情被一棵近一屏高的树挡在下面；桌面端保持展开。
const isTreeCollapsed = ref(typeof window !== 'undefined' && window.innerWidth < 1024)
const mobileMediaQuery =
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(max-width: 1023px)')
    : null
const onMobileMediaChange = (e: MediaQueryListEvent) => {
  if (e.matches) isTreeCollapsed.value = true
}
const treeWidth = ref(276)
const showCmdPalette = ref(false)
const showAddTableMenu = ref(false)
const showHeaderActionMenu = ref(false)

const collapseTreeOnMobile = () => {
  if (typeof window !== 'undefined' && window.innerWidth < 1024) {
    isTreeCollapsed.value = true
  }
}

// 树内点击已由树自身维护展开态，不再走 syncExpandedForTable（避免清空树内过滤词）
const handleTreeSelect = (sel: OutlineSelection) => {
  outlineSelection.value = sel
  collapseTreeOnMobile()
}

const handleOutlineSelect = (sel: OutlineSelection) => {
  outlineSelection.value = sel
  if ((sel.kind === 'table' || sel.kind === 'field') && sel.table) {
    outlineTreeRef.value?.syncExpandedForTable(sel.table, sel.kind === 'field' ? sel.field : undefined)
  } else {
    outlineTreeRef.value?.clearTreeQuery?.()
  }
  collapseTreeOnMobile()
}

const toggleTreeCollapsed = () => {
  isTreeCollapsed.value = !isTreeCollapsed.value
  if (!isTreeCollapsed.value) {
    nextTick(() => outlineTreeRef.value?.scrollSelectedIntoView?.())
  }
}

const selectedTableObj = computed<Table | null>(() => {
  const name = outlineSelection.value.table
  if (!name) return null
  return tables.value.find((t) => t.physical_name === name) || null
})

const selectedFieldObj = computed(() => {
  if (outlineSelection.value.kind !== 'field' || !selectedTableObj.value) return null
  const colName = outlineSelection.value.field
  return (selectedTableObj.value.columns || []).find((c) => c.physical_name === colName) || null
})

const selectedMetricObj = computed<Metric | null>(() => {
  if (outlineSelection.value.kind !== 'metric') return null
  if (outlineSelection.value.metricId != null) {
    const byId = datasetMetrics.value.find((m) => m.id === outlineSelection.value.metricId)
    if (byId) return byId
  }
  if (outlineSelection.value.metricName) {
    return datasetMetrics.value.find((m) => m.name === outlineSelection.value.metricName) || null
  }
  return null
})

const selectedRelationshipObj = computed<Relationship | null>(() => {
  if (outlineSelection.value.kind !== 'relationship') return null
  return datasetRelationships.value.find((r) => r.id === outlineSelection.value.relationshipId) || null
})

const selectedTableRelationships = computed<Relationship[]>(() => {
  if (!selectedTableObj.value) return []
  const tName = selectedTableObj.value.physical_name
  const tId = selectedTableObj.value.id
  return datasetRelationships.value.filter(
    (r) =>
      r.source_table_name === tName ||
      r.target_table_name === tName ||
      (tId != null && (r.source_table_id === tId || r.target_table_id === tId)),
  )
})

const qualityTooltipText = computed(() => {
  const ds = dataset.value
  const b = ds?.quality_breakdown
  if (!b || !b.dimensions?.length) return '暂无质量评分，执行一次 Schema 巡检后生成'
  const lines: string[] = []
  if (b.degraded) {
    lines.push(`[WARN] ${b.degraded_reason || '本次巡检未完整比对，分数仅供参考'}`)
  }
  lines.push(`质量治理分 ${b.score}（${b.level_label}）`)
  lines.push(...b.dimensions.map((d) => `${d.label} ${d.score} 分（问题 ${d.problem_count} 处）`))
  return lines.join('\n')
})

const toggleDatasetStatus = async () => {
  const ds = dataset.value
  if (!ds || togglingDatasetStatus.value) return
  if (!hasEditPermission.value) return
  const prevStatus = ds.status
  const nextStatus = ds.status === 1 ? 0 : 1
  ds.status = nextStatus
  togglingDatasetStatus.value = true
  try {
    await metadataApi.updateDataset(ds.id, { status: nextStatus })
    showToast(nextStatus === 1 ? '数据集已启用' : '数据集已禁用', 'success')
  } catch (err: any) {
    ds.status = prevStatus
    showToast(err?.response?.data?.detail || '切换数据集状态失败', 'error')
  } finally {
    togglingDatasetStatus.value = false
  }
}

const dimensionRoleLabel = (role?: string | null) => {
  const map: Record<string, string> = { time: '时间', geo: '地理', category: '类目', identifier: '标识符' }
  return (role && map[role]) || '无'
}

const copyFieldPhysicalName = async (name: string) => {
  const ok = await copyToClipboard(name)
  showToast(ok ? `已复制字段名 ${name}` : '复制失败', ok ? 'success' : 'error')
}

const qualityToneClass = (score?: number | null) => {
  if (score === undefined || score === null) return 'text-gray-400'
  if (score >= 90) return 'text-emerald-600'
  if (score >= 75) return 'text-primary'
  if (score >= 60) return 'text-amber-600'
  return 'text-rose-600'
}

let cleanupTreeResize: (() => void) | null = null

const startTreeResize = (event: MouseEvent) => {
  event.preventDefault()
  cleanupTreeResize?.()
  const startX = event.clientX
  const startW = treeWidth.value
  const onMove = (e: MouseEvent) => {
    treeWidth.value = Math.max(220, Math.min(440, startW + (e.clientX - startX)))
  }
  const onUp = () => {
    document.removeEventListener('mousemove', onMove)
    document.removeEventListener('mouseup', onUp)
    cleanupTreeResize = null
  }
  cleanupTreeResize = onUp
  document.addEventListener('mousemove', onMove)
  document.addEventListener('mouseup', onUp)
}

const hasBlockingOverlay = () => {
  if (
    showEditModal.value ||
    showCreateTableModal.value ||
    showImportModal.value ||
    showMetricModal.value ||
    showYamlModal.value ||
    showDriftDrawer.value ||
    showRowPolicyModal.value ||
    showColumnAiModal.value ||
    showAiEnhanceModal.value ||
    showAiConfirmModal.value ||
    showFullDescription.value ||
    showBatchDeleteTableModal.value ||
    deleteTableId.value
  ) {
    return true
  }
  // 感知右侧子组件（指标/关系/权限控制台/变更日志 Diff 等）内部打开的弹窗/抽屉，
  // 防止按 ⌘K 穿透压在编辑表单上方并跳走销毁未保存内容；
  // 必须先排除 display:none / visibility:hidden，避免 v-show=false 的 fixed 隐藏弹窗误拦 ⌘K
  if (typeof document !== 'undefined') {
    const dialogs = document.querySelectorAll('[aria-modal="true"], [role="dialog"]')
    for (const el of dialogs) {
      if (!(el instanceof HTMLElement)) continue
      const style = getComputedStyle(el)
      if (style.display === 'none' || style.visibility === 'hidden') continue
      if (el.getClientRects().length > 0) {
        return true
      }
    }
  }
  return false
}

const openCommandPalette = () => {
  if (hasBlockingOverlay()) return
  if (syncLogOpen.value) closeSyncLog()
  showHeaderActionMenu.value = false
  showAddTableMenu.value = false
  showCmdPalette.value = true
}

const handleGlobalKeydown = (e: KeyboardEvent) => {
  if (e.defaultPrevented || e.isComposing || e.keyCode === 229 || e.repeat) return
  if (e.key === 'Escape') {
    // 命令面板自己处理 Esc 关闭，避免重复消费
    if (showCmdPalette.value) return
    // 手写 Teleport 弹窗按“最上层优先”逐层关闭；保存/删除确认中的弹窗保持禁止关闭
    if (showColumnAiModal.value) {
      e.preventDefault()
      if (!columnAiSaving.value) closeColumnAiModal()
      return
    }
    if (showYamlModal.value) {
      e.preventDefault()
      showYamlModal.value = false
      return
    }
    if (showFullDescription.value) {
      e.preventDefault()
      showFullDescription.value = false
      return
    }
    if (showAiEnhanceModal.value) {
      e.preventDefault()
      if (!savingAiEnhance.value) showAiEnhanceModal.value = false
      return
    }
    if (showBatchDeleteTableModal.value) {
      e.preventDefault()
      if (!batchDeletingTables.value) showBatchDeleteTableModal.value = false
      return
    }
    if (deleteTableId.value) {
      e.preventDefault()
      if (!deletingTable.value) deleteTableId.value = null
      return
    }
    if (showEditModal.value) {
      e.preventDefault()
      if (!tableSaving.value) showEditModal.value = false
      return
    }
    if (showCreateTableModal.value) {
      e.preventDefault()
      if (!tableSaving.value) showCreateTableModal.value = false
      return
    }
    if ((showHeaderActionMenu.value || showAddTableMenu.value) && !hasBlockingOverlay()) {
      e.preventDefault()
      showHeaderActionMenu.value = false
      showAddTableMenu.value = false
      return
    }
  }
  if ((e.metaKey || e.ctrlKey) && (e.key === 'k' || e.key === 'K')) {
    if (showCmdPalette.value) {
      e.preventDefault()
      showCmdPalette.value = false
      return
    }
    if (hasBlockingOverlay()) return
    e.preventDefault()
    openCommandPalette()
  }
}

// 权限管理下的子视图（按主体 / 按表 / 数据行策略），供「数据行策略」菜单直达
const PERM_VIEWS = ['subjects', 'tables', 'rows']
const initialPermView = computed(() => {
  const view = String(route.query.permView || '').trim()
  return PERM_VIEWS.includes(view) ? (view as 'subjects' | 'tables' | 'rows') : undefined
})

// 行级隔离策略弹窗：和元数据管理列表页的「数据行策略」菜单用的是同一个组件，
// 所以在详情页直接弹，不用跳回列表页再点菜单。
const showRowPolicyModal = ref(false)
const openRowPolicyModal = () => {
  if (!hasEditPermission.value || !dataset.value) return
  showRowPolicyModal.value = true
}
const handleRowPolicySaved = () => {
  showRowPolicyModal.value = false
  // enable_data_perm 变了要重拉详情，否则上面的「已启用校验」徽标还是旧状态；
  // 授权的行级策略摘要也在权限控制台里，一并刷新
  fetchDatasetInfo()
}
watch(
  () => route.query.tab,
  () => {
    const tab = String(route.query.tab || '').trim()
    if (VALID_TABS.includes(tab)) {
      outlineSelection.value = { kind: tab as OutlineSelection['kind'] }
    } else if (!tab) {
      outlineSelection.value = { kind: 'dataset' }
    }
  },
)

// 当删除或改名当前选中的表/字段/指标/关系时，自动回退到上层视图，防止右侧渲染空白
const reconcileOutlineSelection = () => {
  if (loading.value) return
  const sel = outlineSelection.value
  if (sel.kind === 'field') {
    if (!selectedTableObj.value) {
      outlineSelection.value = { kind: 'tables' }
    } else if (!selectedFieldObj.value) {
      outlineSelection.value = { kind: 'table', table: selectedTableObj.value.physical_name }
    }
  } else if (sel.kind === 'table' && !selectedTableObj.value) {
    outlineSelection.value = { kind: 'tables' }
  } else if (sel.kind === 'metric' && !selectedMetricObj.value) {
    outlineSelection.value = { kind: 'metrics' }
  } else if (sel.kind === 'relationship' && !selectedRelationshipObj.value) {
    outlineSelection.value = { kind: 'relationships' }
  }
}

watch([tables, datasetMetrics, datasetRelationships, loading], () => {
  reconcileOutlineSelection()
})

// Edit Mode
const editingTable = ref<Table | null>(null)
const deleteTableId = ref<string | null>(null)
const deletingTable = ref(false)

const datasetPermissions = ref<{ users: any[], roles: any[] }>({ users: [], roles: [] })

let datasetPermissionsSeq = 0

const fetchDatasetPermissions = async (options: { silent?: boolean } = {}) => {
  const silent = Boolean(options.silent)
  if (!hasEditPermission.value) {
    datasetPermissionsSeq += 1
    datasetPermissions.value = { users: [], roles: [] }
    return
  }
  const id = datasetId.value
  if (!id) return
  const seq = ++datasetPermissionsSeq
  if (!silent) datasetPermissions.value = { users: [], roles: [] }
  try {
    const res = await axios.get(`/api/portal/metadata/datasets/${id}/permissions`)
    if (seq !== datasetPermissionsSeq || id !== datasetId.value) return
    datasetPermissions.value = res.data?.data || { users: [], roles: [] }
  } catch (err) {
    console.error('获取数据集授权权限失败:', err)
  }
}

// 行级配置只读展示给权限控制台：数据本身来自数据集详情，不额外请求。
const rowFilterEnabled = computed(() => Boolean(dataset.value?.enable_data_perm))
const rowFilterConfig = computed<Record<string, any>>(() => {
  const cfg = dataset.value?.row_filter_config
  return cfg && typeof cfg === 'object' ? (cfg as Record<string, any>) : {}
})

const hasEditPermission = computed(() => _isAdmin.value || hasPermission('element:metadata:edit'))
// 后端 save_table / delete_table / batch-delete / recommend-column-semantic 均只校验 element:metadata:edit，
// 前端入口严格对齐同一权限码，避免仅有 edit_table / delete_table 的角色看到按钮后保存 403。
const canEditTable = computed(() => hasEditPermission.value)
const canDeleteTable = computed(() => hasEditPermission.value)

let datasetMetricsSeq = 0

const fetchDatasetMetricsAndRelationships = async () => {
  const id = datasetId.value
  if (!id) return
  const seq = ++datasetMetricsSeq
  try {
    const [mRes, rRes] = await Promise.all([
      metadataApi.getMetrics(id).catch(() => null),
      metadataApi.getRelationships(id).catch(() => null),
    ])
    if (seq !== datasetMetricsSeq || id !== datasetId.value) return
    if (mRes?.data && Array.isArray(mRes.data)) {
      datasetMetrics.value = mRes.data
      if (dataset.value) dataset.value.metric_count = mRes.data.length
    }
    if (rRes?.data && Array.isArray(rRes.data)) {
      const tableNameById = new Map<number, string>()
      for (const t of tables.value) {
        if (t.id != null) tableNameById.set(t.id, t.physical_name)
      }
      datasetRelationships.value = rRes.data.map((r) => ({
        ...r,
        source_table_name: r.source_table_name || tableNameById.get(r.source_table_id),
        target_table_name: r.target_table_name || tableNameById.get(r.target_table_id),
      }))
      if (dataset.value) dataset.value.relationship_count = rRes.data.length
    }
  } catch (err) {
    console.error('获取指标与关系概览失败:', err)
  }
}

let datasetInfoSeq = 0
let ragStatusPollDisposed = false

const fetchDatasetInfo = async (options: { silent?: boolean } = {}) => {
  const silent = Boolean(options.silent)
  const id = datasetId.value
  if (!id) return
  const seq = ++datasetInfoSeq
  if (!silent) loading.value = true
  try {
    const res = await metadataApi.getDataset(id)
    if (seq !== datasetInfoSeq || id !== datasetId.value) return
    if (ragStatusPollDisposed) return
    dataset.value = res.data
    tables.value = res.data.tables || []
    // 首屏进入或显式刷新时若数据集已处于同步中，自动拉起状态轮询（silent 轮询回调自身会续期，避免双重调度翻倍计数）
    if (!silent && !syncLogOpen.value && dataset.value?.rag_sync_status === 1 && !ragStatusPollTimer) {
      scheduleRagStatusRefresh()
    }

    // 同时异步获取数据集授权关系、指标与实体关系（供左树、⌘K 与单表关联展示）
    fetchDatasetPermissions(options)
    fetchDatasetMetricsAndRelationships()
  } catch (e) {
    console.error('Failed to fetch dataset', e)
  } finally {
    if (seq === datasetInfoSeq) loading.value = false
  }
}

// 关系增删后同步 tab 徽标数字，避免徽标停留在旧值
const handleRelationshipCountChange = (count: number) => {
  if (dataset.value) dataset.value.relationship_count = count
  fetchDatasetMetricsAndRelationships()
}

// 指标增删后同步 tab 徽标数字，避免徽标停留在旧值
const handleMetricCountChange = (count: number) => {
  if (dataset.value) dataset.value.metric_count = count
  fetchDatasetMetricsAndRelationships()
}

const handleSmartMetricsSaved = async () => {
  if (metricListRef.value && typeof metricListRef.value.fetchMetrics === 'function') {
    metricListRef.value.fetchMetrics()
  }
  await fetchDatasetMetricsAndRelationships()
}

watch(datasetId, (nextId, prevId) => {
  if (!nextId || nextId === prevId) return
  // 切换数据集时彻底清空旧数据集作用域状态、关闭所有业务弹窗/抽屉并中止在途请求与轮询，
  // 防止跨数据集误保存旧表或日志串台
  yamlRequestSeq += 1
  syncStartSeq += 1
  aiEnhanceSeq += 1
  closeColumnAiModal()
  syncingId.value = null
  syncLogTaskId.value = null
  enhancingDataset.value = false
  aiGeneratedDesc.value = ''
  aiGeneratedTags.value = []
  if (syncLogOpen.value) {
    syncLogOpen.value = false
    syncLogAbortController?.abort()
    syncLogAbortController = null
  }
  stopRagStatusPoll()
  showEditModal.value = false
  editingTable.value = null
  showCreateTableModal.value = false
  showImportModal.value = false
  showMetricModal.value = false
  showYamlModal.value = false
  showDriftDrawer.value = false
  showRowPolicyModal.value = false
  showCmdPalette.value = false
  showAiEnhanceModal.value = false
  showAiConfirmModal.value = false
  showFullDescription.value = false
  showBatchDeleteTableModal.value = false
  deleteTableId.value = null
  dataset.value = null
  tables.value = []
  driftCount.value = 0
  datasetPermissions.value = { users: [], roles: [] }
  expandedTables.value = {}
  outlineSelection.value = resolveInitialOutline()
  selectedTableNames.value = []
  searchQuery.value = ''
  datasetMetrics.value = []
  datasetRelationships.value = []
  fetchDatasetInfo()
  fetchDatasetDriftCount()
})

const openEditModal = (table: Table) => {
  // Deep copy to avoid modifying original list before save
  const copy: Table = JSON.parse(JSON.stringify(table))
  // 兼容旧数据缺少 dimension_role 默认值
  ;(copy.columns || []).forEach((col) => {
    if (!col.dimension_role) col.dimension_role = 'none'
  })
  editingTable.value = copy
  editColumnFilter.value = ''
  editFilterPinned.value = new Set()
  editPartitionDraft.value = optimizationFieldsText(copy.partition_fields)
  editIndexDraft.value = optimizationFieldsText(copy.index_fields)
  showEditOptimization.value = Boolean(
    (copy.partition_fields && copy.partition_fields.length > 0) ||
    (copy.index_fields && copy.index_fields.length > 0),
  )
  showEditModal.value = true
}

const handleUpdateTable = async () => {
  if (!editingTable.value || tableSaving.value) return
  editingTable.value.partition_fields = parseOptimizationDraft(editPartitionDraft.value)
  editingTable.value.index_fields = parseOptimizationDraft(editIndexDraft.value)
  tableSaving.value = true
  try {
    normalizeHierarchyOrder(editingTable.value)
    await metadataApi.saveTable(datasetId.value, editingTable.value)
    const savedName = editingTable.value.physical_name
    showEditModal.value = false
    editingTable.value = null
    showToast(`已保存数据表 [${savedName}] 的元数据定义`, 'success')
    fetchDatasetInfo() // Reload data
  } catch (e: any) {
    console.error('Update failed', e)
    showToast(e?.response?.data?.detail || '保存元数据定义失败', 'error')
  } finally {
    tableSaving.value = false
  }
}

const handleDeleteTable = (tableName: string) => {
  deleteTableId.value = tableName
}

const confirmDeleteTable = async () => {
  const name = deleteTableId.value
  if (!name || deletingTable.value) return
  deletingTable.value = true
  try {
    await metadataApi.deleteTable(datasetId.value, name)
    // 如果被删除的表在已选列表中，移除它
    selectedTableNames.value = selectedTableNames.value.filter(n => n !== name)
    fetchDatasetInfo()
    if (deleteTableId.value === name) deleteTableId.value = null
  } catch (e: any) {
    console.error('Delete table failed', e)
    showToast(e?.response?.data?.detail || '删除数据表失败', 'error')
    if (deleteTableId.value === name) deleteTableId.value = null
  } finally {
    deletingTable.value = false
  }
}

// 批量删除数据表状态与逻辑
const selectedTableNames = ref<string[]>([])
const showBatchDeleteTableModal = ref(false)
const batchDeletingTables = ref(false)

const isAllFilteredTablesSelected = computed(() => {
  if (filteredTables.value.length === 0) return false
  return filteredTables.value.every(t => selectedTableNames.value.includes(t.physical_name))
})

const isSomeFilteredTablesSelected = computed(() => {
  return filteredTables.value.some(t => selectedTableNames.value.includes(t.physical_name)) && !isAllFilteredTablesSelected.value
})

const toggleSelectAllFilteredTables = () => {
  if (isAllFilteredTablesSelected.value) {
    const filteredSet = new Set(filteredTables.value.map(t => t.physical_name))
    selectedTableNames.value = selectedTableNames.value.filter(name => !filteredSet.has(name))
  } else {
    const currentSet = new Set(selectedTableNames.value)
    filteredTables.value.forEach(t => currentSet.add(t.physical_name))
    selectedTableNames.value = Array.from(currentSet)
  }
}

const toggleSelectTable = (tableName: string) => {
  const idx = selectedTableNames.value.indexOf(tableName)
  if (idx > -1) {
    selectedTableNames.value.splice(idx, 1)
  } else {
    selectedTableNames.value.push(tableName)
  }
}

const handleBatchDeleteTables = () => {
  if (selectedTableNames.value.length === 0) return
  showBatchDeleteTableModal.value = true
}

const confirmBatchDeleteTables = async () => {
  if (selectedTableNames.value.length === 0) return
  batchDeletingTables.value = true
  try {
    await metadataApi.batchDeleteTables(datasetId.value, selectedTableNames.value)
    selectedTableNames.value = []
    showBatchDeleteTableModal.value = false
    await fetchDatasetInfo()
  } catch (e: any) {
    console.error('Batch delete tables failed', e)
    showToast(e?.response?.data?.detail || '批量删除数据表失败', 'error')
  } finally {
    batchDeletingTables.value = false
  }
}

const addColumn = () => {
  if (!editingTable.value) return
  editColumnFilter.value = ''
  editingTable.value.columns.push({
    physical_name: '',
    term: '',
    type: 'String',
    description: '',
    enums: [],
    synonyms: [],
    dimension_role: 'none',
    hierarchy_group: '',
    hierarchy_order: undefined
  })
}

const removeColumn = (index: number) => {
  if (!editingTable.value) return
  editingTable.value.columns.splice(index, 1)
  editFilterPinned.value = shiftPinnedIndexesAfterRemove(editFilterPinned.value, index)
}

const fetchYaml = async () => {
  const targetDatasetId = datasetId.value
  const requestSeq = ++yamlRequestSeq
  try {
    const res = await metadataApi.getDatasetYaml(targetDatasetId)
    if (requestSeq !== yamlRequestSeq || targetDatasetId !== datasetId.value) return
    yamlContent.value = res.data.data
    showYamlModal.value = true
  } catch (e) {
    console.error('Failed to fetch YAML', e)
  }
}

// saveTables and handleAnalyze are removed as they are handled by SmartImportWizard

const copyYaml = async (event: Event) => {
  const ok = await copyToClipboard(yamlContent.value)
  if (!ok) {
    console.error('Failed to copy')
    return
  }

  // Visual feedback
  const btn = event.currentTarget as HTMLElement
  const originalHtml = btn.innerHTML
  const originalClasses = Array.from(btn.classList)

  btn.innerHTML = `<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg> 已复制`
  btn.classList.add('bg-green-50', 'text-green-600', 'border-green-200')
  btn.classList.remove('bg-white', 'text-gray-700', 'border-gray-200')

  setTimeout(() => {
      btn.innerHTML = originalHtml
      btn.classList.add(...originalClasses)
      btn.classList.remove('bg-green-50', 'text-green-600', 'border-green-200')
  }, 2000)
}

const exportMarkdown = () => {
  const name = dataset.value?.name || 'dataset'
  const displayName = dataset.value?.display_name || name
  const dateStr = new Date().toISOString().slice(0, 10)
  const filename = `${name}_metadata_${dateStr}.md`
  
  const mdContent = `# ${displayName} 元数据定义\n\n` +
    `- **数据集英文标识**: \`${name}\`\n` +
    `- **数据集展示名称**: ${displayName}\n` +
    `- **关联数据源**: \`${dataset.value?.data_source || 'default'}\`\n` +
    `- **描述**: ${dataset.value?.description || '暂无描述'}\n` +
    `- **导出时间**: ${new Date().toLocaleString()}\n\n` +
    `## AI 元数据定义 (YAML)\n\n` +
    `\`\`\`yaml\n` +
    `${yamlContent.value || ''}\n` +
    `\`\`\`\n`

  const blob = new Blob([mdContent], { type: 'text/markdown;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.setAttribute('download', filename)
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

const getDatasetIcon = (_name: string) => CircleStackIcon

const syncingId = ref<number | null>(null)
const syncLogOpen = ref(false)
const syncLogTaskId = ref<string | null>(null)
const syncLogStatus = ref<'running' | 'completed' | 'failed' | 'disconnected'>('running')
const syncLogStage = ref('queued')
const syncLogProgress = ref<number | null>(0)
const syncLogElapsedMs = ref(0)
const syncLogMessage = ref('正在连接同步日志...')
const syncLogEntries = ref<Array<{ event: string; stage: string; message: string; progress?: number | null; elapsed_ms?: number; error_detail?: string }>>([])
let syncLogAbortController: AbortController | null = null
let syncStartSeq = 0
const ragflowConfig = ref<RagFlowConfigSummary | null>(null)
const isLocalMode = computed(() => ragflowConfig.value?.metadata_provider === 'local')

const fetchRagFlowConfig = async () => {
  try {
    const response = await axios.get('/api/portal/ragflow/config')
    ragflowConfig.value = response.data?.data || null
  } catch {
    ragflowConfig.value = null
  }
}

const closeSyncLog = () => {
  syncLogOpen.value = false
  syncLogAbortController?.abort()
  syncLogAbortController = null
}

let ragStatusPollTimer: ReturnType<typeof setTimeout> | null = null
let ragStatusPollAttempts = 0
const stopRagStatusPoll = () => {
  if (ragStatusPollTimer) {
    clearTimeout(ragStatusPollTimer)
    ragStatusPollTimer = null
  }
  ragStatusPollAttempts = 0
}
// 日志流被关闭/中断后后台同步仍会继续：低频轮询后端状态，避免本地 rag_sync_status 卡在 1
// 导致所有同步入口被 isRagSyncing 永久禁用；长同步降频继续检测，不设硬上限。
const scheduleRagStatusRefresh = () => {
  if (ragStatusPollDisposed) return
  if (ragStatusPollTimer) {
    clearTimeout(ragStatusPollTimer)
    ragStatusPollTimer = null
  }
  // 前 20 次按 3s 跟进；长同步降频到 15s 继续检测，不设硬上限，避免本地状态永久卡在「同步中」
  const delay = ragStatusPollAttempts < 20 ? 3000 : 15000
  ragStatusPollAttempts += 1
  ragStatusPollTimer = setTimeout(async () => {
    ragStatusPollTimer = null
    if (ragStatusPollDisposed) return
    await fetchDatasetInfo({ silent: true })
    if (ragStatusPollDisposed) return
    if (dataset.value?.rag_sync_status === 1) scheduleRagStatusRefresh()
    else ragStatusPollAttempts = 0
  }, delay)
}

const readSyncLog = async (taskId: string, requestDatasetId = datasetId.value) => {
  syncLogAbortController?.abort()
  const controller = new AbortController()
  syncLogAbortController = controller
  let terminalReceived = false
  try {
    // 凭据由同源 HttpOnly Cookie 自动携带（fetch 默认 same-origin）
    const headers: Record<string, string> = { Accept: 'text/event-stream' }

    const response = await fetch(`/api/portal/metadata/datasets/${requestDatasetId}/rag/sync/${taskId}/events`, {
      headers,
      credentials: 'include',
      signal: controller.signal,
    })
    if (!response.ok) throw new Error(`同步日志请求失败（${response.status}）`)
    if (!response.body) throw new Error('同步日志没有返回数据流')

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    const parser = createSseLineParser()
    const applyEvent = (dataStr: string) => {
      if (!dataStr || dataStr === '[DONE]') return
      const item = JSON.parse(dataStr)
      syncLogEntries.value.push(item)
      syncLogStage.value = item.stage || syncLogStage.value
      syncLogMessage.value = item.message || syncLogMessage.value
      syncLogProgress.value = item.progress ?? syncLogProgress.value
      syncLogElapsedMs.value = item.elapsed_ms ?? syncLogElapsedMs.value
      if (item.event === 'completed' || item.event === 'failed') {
        terminalReceived = true
        syncLogStatus.value = item.event
        if (item.event === 'completed') showToast('同步成功', 'success')
        else showToast(item.error_detail || '同步失败', 'error')
      }
    }
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      for (const dataStr of parser.feed(decoder.decode(value, { stream: true }))) applyEvent(dataStr)
      if (terminalReceived) break
    }
    for (const dataStr of parser.flush()) applyEvent(dataStr)
    if (!terminalReceived && !controller.signal.aborted) {
      syncLogStatus.value = 'disconnected'
      syncLogMessage.value = '同步日志连接已断开'
    }
    if (terminalReceived) {
      stopRagStatusPoll()
      await fetchDatasetInfo()
    }
  } catch (error: any) {
    if (controller.signal.aborted) return
    syncLogStatus.value = 'disconnected'
    syncLogMessage.value = error.message || '同步日志连接已断开'
  } finally {
    if (syncLogAbortController === controller) syncLogAbortController = null
    // 旧数据集被切换掉后，不能清掉新数据集刚开始同步的 syncingId
    if (requestDatasetId === datasetId.value) syncingId.value = null
    if (
      !terminalReceived &&
      requestDatasetId === datasetId.value &&
      dataset.value?.rag_sync_status === 1
    ) {
      scheduleRagStatusRefresh()
    }
  }
}

const isRagSyncing = (ds?: Dataset | null) => ds?.rag_sync_status === 1

const handleSyncNow = async () => {
  if (!dataset.value || syncingId.value) return
  if (dataset.value.status !== 1) {
    showToast('数据集已禁用，请先启用后再同步', 'warning')
    return
  }
  if (dataset.value.rag_sync_status === 1) {
    showToast('该数据集正在同步中，请勿重复操作', 'warning')
    return
  }

  const targetDatasetId = dataset.value.id
  const requestSeq = ++syncStartSeq
  syncingId.value = targetDatasetId
  syncLogTaskId.value = null
  try {
    const res: any = await metadataApi.syncToRag(targetDatasetId)
    // 请求期间切换了数据集：响应属于旧数据集，不能写回当前页面状态。
    if (requestSeq !== syncStartSeq || targetDatasetId !== datasetId.value) return
    if (res.data.code === 200) {
      const taskId = res.data.data?.task_id || null
      if (!taskId) {
        syncLogOpen.value = false
        await fetchDatasetInfo()
        throw new Error('同步接口未返回任务编号')
      }
      stopRagStatusPoll()
      dataset.value.rag_sync_status = 1
      syncLogTaskId.value = taskId
      syncLogStatus.value = 'running'
      syncLogStage.value = 'queued'
      syncLogProgress.value = 0
      syncLogElapsedMs.value = 0
      syncLogMessage.value = '同步任务已开始'
      syncLogEntries.value = []
      syncLogOpen.value = true
      await readSyncLog(taskId, targetDatasetId)
    } else {
      showToast(res.data.message || '同步请求失败', 'error')
    }
  } catch (e: any) {
    if (requestSeq !== syncStartSeq || targetDatasetId !== datasetId.value) return
    const errorMsg = e.response?.data?.message || e.message || '启动同步失败'
    showToast(errorMsg, 'error')
  } finally {
    if (requestSeq === syncStartSeq && !syncLogTaskId.value) syncingId.value = null
  }
}

onUnmounted(() => {
  ragStatusPollDisposed = true
  syncLogAbortController?.abort()
  columnAiAbortController?.abort()
  cleanupTreeResize?.()
  stopRagStatusPoll()
  mobileMediaQuery?.removeEventListener?.('change', onMobileMediaChange)
  document.removeEventListener('keydown', handleGlobalKeydown)
})

onMounted(async () => {
  document.addEventListener('keydown', handleGlobalKeydown)
  mobileMediaQuery?.addEventListener?.('change', onMobileMediaChange)
  await fetchRagFlowConfig()
  fetchDatasetInfo()
  fetchDatasetDriftCount()
})

// 头部卡片折叠状态（默认从 localStorage 读取，初始默认 false 即展开）
const isHeaderCollapsed = ref(localStorage.getItem('nanzi_dataset_header_collapsed') === 'true')
const toggleHeaderCollapse = () => {
  isHeaderCollapsed.value = !isHeaderCollapsed.value
  localStorage.setItem('nanzi_dataset_header_collapsed', String(isHeaderCollapsed.value))
}

// AI 补全描述相关状态
const enhancingDataset = ref(false)
let aiEnhanceSeq = 0
const showAiConfirmModal = ref(false)
const showAiEnhanceModal = ref(false)
const aiGeneratedDesc = ref('')
const aiGeneratedTags = ref<string[]>([])
const aiTagInput = ref('')
const savingAiEnhance = ref(false)

// 点击「AI 补全描述」先弹出确认框，避免误触发 AI 调用/覆盖已有描述
const openAiEnhanceConfirm = () => {
  showAiConfirmModal.value = true
}

const addAiTag = () => {
  const tag = aiTagInput.value.trim()
  if (tag && !aiGeneratedTags.value.includes(tag)) {
    aiGeneratedTags.value.push(tag)
  }
  aiTagInput.value = ''
}

const removeAiTag = (index: number) => {
  aiGeneratedTags.value.splice(index, 1)
}

const handleAiEnhance = async () => {
  showAiConfirmModal.value = false
  if (!dataset.value?.id || enhancingDataset.value) return
  const targetDatasetId = dataset.value.id
  const requestSeq = ++aiEnhanceSeq
  enhancingDataset.value = true
  try {
    const res: any = await metadataApi.enhanceDatasetMetadata(targetDatasetId)
    if (requestSeq !== aiEnhanceSeq || targetDatasetId !== datasetId.value) return
    if (res.data?.code === 200) {
      const data = res.data.data
      aiGeneratedDesc.value = data.description || ''
      aiGeneratedTags.value = Array.isArray(data.tags) ? [...data.tags] : []
      showAiEnhanceModal.value = true
    } else {
      showToast(res.data?.message || 'AI 辅助生成失败', 'error')
    }
  } catch (e: any) {
    if (requestSeq !== aiEnhanceSeq || targetDatasetId !== datasetId.value) return
    console.error('AI enhance failed', e)
    showToast(e.response?.data?.detail || 'AI 辅助生成失败', 'error')
  } finally {
    if (requestSeq === aiEnhanceSeq) enhancingDataset.value = false
  }
}

const saveAiEnhance = async () => {
  if (!dataset.value?.id) return
  savingAiEnhance.value = true
  try {
    await metadataApi.updateDataset(dataset.value.id, {
      description: aiGeneratedDesc.value,
      tags: aiGeneratedTags.value
    })
    showToast('AI 描述与标签已成功保存', 'success')
    showAiEnhanceModal.value = false
    await fetchDatasetInfo()
  } catch (e: any) {
    console.error('Save AI enhance failed', e)
    showToast(e.response?.data?.detail || '保存失败', 'error')
  } finally {
    savingAiEnhance.value = false
  }
}

const metricListRef = ref<any>(null)

const fetchMetrics = () => {
  if (metricListRef.value && typeof metricListRef.value.fetchMetrics === 'function') {
    metricListRef.value.fetchMetrics()
  }
}

defineExpose({ fetchMetrics })
</script>

<template>
  <div class="space-y-3" @click="showAddTableMenu = false; showHeaderActionMenu = false">
    <!-- Breadcrumbs + 快捷操作 -->
    <nav class="flex flex-wrap items-center justify-between gap-2 text-xs" aria-label="Breadcrumb">
      <ol class="flex min-w-0 flex-1 items-center gap-2">
        <li class="shrink-0">
          <router-link
            to="/dashboard/metadata"
            class="text-gray-400 hover:text-gray-600 transition-colors flex items-center gap-1"
            title="返回元数据管理"
            aria-label="返回元数据管理"
          >
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>
            <span class="max-sm:hidden">元数据管理</span>
          </router-link>
        </li>
        <li class="flex min-w-0 flex-1 items-center gap-2">
          <svg class="w-4 h-4 text-gray-300 shrink-0" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M7.293 14.707a1 1 0 010-1.414L10.586 10 7.293 6.707a1 1 0 011.414-1.414l4 4a1 1 0 010 1.414l-4 4a1 1 0 01-1.414 0z" clip-rule="evenodd"></path></svg>
          <span class="truncate text-gray-900 font-bold">{{ dataset?.display_name || '数据集详情' }}</span>
        </li>
      </ol>
      <div class="flex shrink-0 items-center gap-1.5 sm:gap-2">
        <button
          type="button"
          class="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-xs text-gray-600 hover:border-primary/40 hover:text-primary transition-colors shadow-2xs sm:px-2.5 sm:py-1"
          title="全局快捷搜索表、字段与模块 (⌘K / Ctrl+K)"
          @click="openCommandPalette"
        >
          <MagnifyingGlassIcon class="w-3.5 h-3.5" />
          <span>搜一搜</span>
          <kbd class="hidden rounded border border-gray-200 bg-gray-50 px-1 text-[10px] font-mono text-gray-400 sm:inline">⌘K</kbd>
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-xs text-gray-600 hover:bg-gray-50 transition-colors shadow-2xs sm:px-2.5 sm:py-1"
          @click="toggleTreeCollapsed"
        >
          <span class="max-sm:hidden">{{ isTreeCollapsed ? '展开目录树' : '收起目录树' }}</span>
          <span class="sm:hidden">{{ isTreeCollapsed ? '展开目录' : '收起目录' }}</span>
        </button>
      </div>
    </nav>

    <!-- RAG Pending Warning Banner -->
    <div 
      v-if="!isLocalMode && dataset?.rag_sync_status === 3" 
      class="bg-amber-50 border border-amber-200 rounded-xl px-4 py-2.5 flex items-center justify-between shadow-xs"
    >
      <div class="flex items-center gap-3">
        <div class="w-8 h-8 rounded-full bg-amber-100 flex items-center justify-center text-amber-600 border border-amber-200">
           <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
        </div>
        <div>
          <h4 class="text-sm font-bold text-amber-900">元数据有更新，待同步到 RAGFlow</h4>
          <p class="text-[11px] text-amber-700 font-medium">当前 Agent 检索可能仍然使用旧版元数据。建议立即同步以保持语义一致。</p>
        </div>
      </div>
      <button
        @click="hasPermission('element:metadata:sync') && dataset?.status === 1 && handleSyncNow()"
        :disabled="syncingId === dataset?.id || !hasPermission('element:metadata:sync') || dataset?.status !== 1 || isRagSyncing(dataset)"
        :title="!hasPermission('element:metadata:sync') ? '您没有同步到 RAGFlow 的权限' : (dataset?.status !== 1 ? '数据集已禁用，请先启用后再同步' : '立即同步到 RAGFlow')"
        class="px-4 py-1.5 rounded-lg text-xs font-bold shadow-md transition-all flex items-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
        :class="hasPermission('element:metadata:sync') && dataset?.status === 1
          ? 'bg-amber-600 hover:bg-amber-700 text-white shadow-amber-500/20'
          : 'bg-gray-200 text-gray-400 cursor-not-allowed shadow-none'"
      >
        <svg v-if="syncingId === dataset?.id" class="animate-spin h-3.5 w-3.5" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
        <span>{{ syncingId === dataset?.id ? '正在同步...' : '立即同步' }}</span>
      </button>
    </div>

    <!-- Header Card（去掉 overflow-hidden 避免「…」操作菜单被裁切；5 项低频/全局操作统一收进「…」释放单行空间） -->
    <div :class="['bg-white rounded-xl shadow-xs border border-gray-200 relative z-20 transition-all duration-300', isHeaderCollapsed ? 'px-4 py-2.5' : 'px-4 py-3 sm:px-5 sm:py-3.5']">
      <!-- 主标识行（折叠/展开共用；<lg 时标题独占一行、状态操作另起一行，避免窄屏标题被压扁重叠） -->
      <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-2.5 lg:gap-3">
        <div class="flex w-full min-w-0 items-center gap-3 lg:w-auto lg:flex-1">
          <div class="w-9 h-9 rounded-lg bg-gray-50 flex items-center justify-center shadow-inner border border-gray-100 shrink-0">
            <component :is="dataset?.name ? getDatasetIcon(dataset.name) : CircleStackIcon" class="w-6 h-6 text-primary" />
          </div>
          <div class="min-w-0 flex-1 lg:flex lg:flex-wrap lg:items-center lg:gap-2">
            <h1
              class="text-base sm:text-lg font-bold text-gray-900 leading-tight truncate max-w-full lg:max-w-[320px] xl:max-w-[520px]"
              :title="dataset?.display_name || ''"
            >
              {{ dataset?.display_name || '加载中...' }}
            </h1>
            <div class="mt-1 flex min-w-0 flex-wrap items-center gap-2 lg:mt-0">
              <span
                v-if="driftCount > 0"
                @click.stop="showDriftDrawer = true"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-50 text-amber-600 border border-amber-200 hover:bg-amber-100 cursor-pointer shadow-2xs shrink-0"
                title="存在待处理的 Schema 漂移异常，点击查看"
              >
                <svg class="w-3 h-3 text-amber-500 animate-pulse" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
                {{ driftCount }} 处异常
              </span>
              <span
                class="min-w-0 max-w-full truncate px-2 py-0.5 bg-gray-100 text-gray-500 text-xs font-mono rounded select-all"
                :title="dataset?.name ? `#${dataset.name}` : ''"
              >
                #{{ dataset?.name }}
              </span>
              <span v-if="dataset?.data_source" class="hidden sm:inline-flex items-center gap-1 bg-gray-50 px-2 py-0.5 rounded border border-gray-100 text-xs text-gray-500 font-mono shrink-0">
                <svg class="w-3 h-3 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 7v10c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V7c0-1.1-.9-2-2-2H6c-1.1 0-2 .9-2 2zm0 5h16"/></svg>
                {{ dataset?.data_source }}
              </span>
            </div>
          </div>
        </div>

        <!-- 右侧轻量状态 + 「…」更多操作菜单 + 展开/收起详情（<lg 独占一行） -->
        <div class="flex w-full shrink-0 flex-wrap items-center gap-2 lg:w-auto">
          <!-- 质量分徽章 -->
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-gray-50 px-2.5 h-9 text-xs font-semibold hover:border-primary/40 transition-colors cursor-pointer lg:h-8"
            :title="qualityTooltipText"
            @click="handleOutlineSelect({ kind: 'quality' })"
          >
            <span class="text-gray-500 font-medium">质量分</span>
            <b class="tabular-nums" :class="qualityToneClass(dataset?.quality_score)">{{ dataset?.quality_score ?? '—' }}</b>
            <ExclamationTriangleIcon v-if="dataset?.quality_breakdown?.degraded" class="h-3.5 w-3.5 text-amber-500" aria-hidden="true" />
          </button>

          <!-- 启用/禁用开关 -->
          <div
            v-if="dataset"
            class="flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 h-9 lg:h-8"
            :class="hasEditPermission ? 'cursor-pointer hover:bg-gray-50' : 'cursor-default opacity-80'"
            :title="hasEditPermission ? '点击切换数据集启用/禁用状态' : '无权切换状态'"
            @click="toggleDatasetStatus"
          >
            <div
              class="relative inline-flex h-4 w-7 items-center rounded-full transition-colors duration-200"
              :class="dataset.status === 1 ? 'bg-green-500' : 'bg-gray-300'"
            >
              <span
                class="inline-block h-3 w-3 transform rounded-full bg-white transition-transform duration-200 shadow"
                :class="dataset.status === 1 ? 'translate-x-3.5' : 'translate-x-0.5'"
              />
            </div>
            <span class="text-[11px] font-semibold whitespace-nowrap" :class="dataset.status === 1 ? 'text-green-600' : 'text-gray-400'">
              {{ dataset.status === 1 ? '已启用' : '已禁用' }}
            </span>
          </div>

          <!-- 更多操作菜单（收纳巡检与治理 / AI 补全描述 / AI YAML / 同步 RAGFlow / 导入 DDL） -->
          <div class="relative ml-auto lg:ml-0" @click.stop>
            <button
              type="button"
              class="relative w-9 h-9 rounded-lg border border-gray-200 bg-white text-gray-500 hover:text-gray-800 hover:bg-gray-50 transition-colors flex items-center justify-center shadow-2xs cursor-pointer lg:w-8 lg:h-8"
              title="更多操作（巡检治理、AI 补全、导出 YAML、同步与导入）"
              aria-label="更多数据集操作"
              @click="showHeaderActionMenu = !showHeaderActionMenu; showAddTableMenu = false"
            >
              <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20">
                <path d="M6 10a2 2 0 11-4 0 2 2 0 014 0zm6 0a2 2 0 11-4 0 2 2 0 014 0zm6 0a2 2 0 11-4 0 2 2 0 014 0z" />
              </svg>
              <span
                v-if="syncingId === dataset?.id"
                class="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-primary animate-pulse ring-2 ring-white"
              ></span>
              <span
                v-else-if="driftCount > 0"
                class="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-amber-500 ring-2 ring-white"
              ></span>
            </button>

            <div
              v-if="showHeaderActionMenu"
              class="absolute right-0 top-full z-30 mt-1.5 w-52 rounded-xl border border-gray-200 bg-white py-1.5 shadow-xl"
            >
              <button
                type="button"
                @click="showHeaderActionMenu = false; showDriftDrawer = true"
                class="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-xs font-medium text-gray-700 hover:bg-amber-50/70 hover:text-amber-700 transition-colors cursor-pointer"
                :title="dataset?.status === 1 ? 'Schema 巡检与差异治理' : 'Schema 巡检与差异治理 (数据集已禁用)'"
              >
                <svg class="w-4 h-4 text-amber-500 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12h4l3-6 4 12 3-6h4"/></svg>
                <span class="flex-1">巡检与治理</span>
                <span v-if="driftCount > 0" class="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-700 leading-none tabular-nums">
                  {{ driftCount }}
                </span>
              </button>

              <button
                v-if="hasPermission('element:metadata:edit')"
                type="button"
                :disabled="enhancingDataset"
                @click="showHeaderActionMenu = false; openAiEnhanceConfirm()"
                class="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-xs font-medium text-primary-dark hover:bg-primary/5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                title="基于现有表结构智能生成/润色数据集业务描述和标签"
              >
                <svg v-if="enhancingDataset" class="animate-spin h-4 w-4 text-primary shrink-0" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
                <SparklesIcon v-else class="w-4 h-4 text-primary shrink-0" />
                <span>{{ enhancingDataset ? 'AI 生成中...' : 'AI 补全描述' }}</span>
              </button>

              <button
                v-has-perm="'element:metadata:view_yaml'"
                type="button"
                @click="showHeaderActionMenu = false; fetchYaml()"
                class="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-xs font-medium text-gray-700 hover:bg-gray-50 transition-colors cursor-pointer"
              >
                <svg class="w-4 h-4 text-primary shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4"/></svg>
                <span>查看&导出 AI YAML</span>
              </button>

              <button
                v-if="!isLocalMode && hasPermission('element:metadata:sync')"
                type="button"
                :disabled="syncingId === dataset?.id || dataset?.status !== 1 || isRagSyncing(dataset)"
                :title="dataset?.status !== 1 ? '数据集已禁用，请先启用后再同步' : '同步元数据到 RAGFlow'"
                class="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-xs font-medium text-gray-700 hover:bg-gray-50 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
                @click="showHeaderActionMenu = false; handleSyncNow()"
              >
                <svg v-if="syncingId === dataset?.id" class="w-4 h-4 animate-spin text-primary shrink-0" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path></svg>
                <svg v-else class="w-4 h-4 text-gray-500 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16V4m0 0L3 8m4-4l4 4m6 0v12m0 0l4-4m-4 4l-4-4"/></svg>
                <span>{{ syncingId === dataset?.id ? '同步中…' : '同步到 RAGFlow' }}</span>
              </button>

              <template v-if="hasPermission('element:metadata:import')">
                <div class="my-1 border-t border-gray-100"></div>
                <button
                  type="button"
                  @click="showHeaderActionMenu = false; showImportModal = true"
                  class="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-xs font-semibold text-gray-900 hover:bg-gray-50 transition-colors cursor-pointer"
                >
                  <svg class="w-4 h-4 text-gray-700 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                  <span>导入 DDL 结构</span>
                </button>
              </template>
            </div>
          </div>

          <!-- 展开/收起详情 -->
          <button
            type="button"
            @click="toggleHeaderCollapse"
            class="text-gray-400 hover:text-gray-700 w-9 h-9 rounded-lg hover:bg-gray-100 transition-all flex items-center justify-center border border-gray-200 bg-white shadow-2xs shrink-0 cursor-pointer lg:w-8 lg:h-8"
            :title="isHeaderCollapsed ? '展开数据集详情' : '收起数据集详情'"
          >
            <svg
              class="w-4 h-4 transition-transform duration-300 transform"
              :class="isHeaderCollapsed ? '' : 'rotate-180'"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/>
            </svg>
          </button>
        </div>
      </div>

      <!-- 展开区：仅展示全宽简介 + 更新时间，无冗余按钮行 -->
      <div v-if="!isHeaderCollapsed" class="mt-3 pt-3 border-t border-gray-100 flex flex-col sm:flex-row sm:items-end justify-between gap-2.5">
        <p class="text-gray-600 text-xs leading-relaxed flex-1 min-w-0">
          {{ dataset?.description ? (dataset.description.length > 220 ? dataset.description.substring(0, 220) + '...' : dataset.description) : '暂无描述信息' }}
          <button
            v-if="dataset?.description && dataset.description.length > 220"
            type="button"
            @click.stop="showFullDescription = true"
            class="text-primary font-bold hover:underline ml-1 inline-flex items-center cursor-pointer"
          >
            [详情]
          </button>
        </p>
        <span v-if="dataset?.updated_at" class="inline-flex items-center gap-1 text-xs text-gray-400 font-mono whitespace-nowrap shrink-0">
          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
          Updated {{ new Date(dataset.updated_at).toLocaleString() }}
        </span>
      </div>
      <!-- 授权对象（角色 / 用户）不在这里重复展示：
           「权限管理」页签里有完整的三层视图，页签上的计数徽标也够做概览。 -->
    </div>

    <!-- 左树右详情工作区（方案 A） -->
    <div
      class="grid grid-cols-1 gap-3 items-start"
      :class="isTreeCollapsed ? 'lg:grid-cols-1' : 'lg:grid-cols-[var(--tree-w)_8px_minmax(0,1fr)] lg:gap-1.5'"
      :style="{ '--tree-w': `${treeWidth}px` }"
    >
      <!-- 左侧树形大纲 -->
      <MetadataOutlineTree
        :key="datasetId"
        v-show="!isTreeCollapsed"
        ref="outlineTreeRef"
        :dataset-name="dataset?.display_name || '数据集详情'"
        :tables="tables"
        :metrics="datasetMetrics"
        :relationships="datasetRelationships"
        :metric-count="dataset?.metric_count ?? datasetMetrics.length"
        :relationship-count="dataset?.relationship_count ?? datasetRelationships.length"
        :permission-count="datasetPermissions.users.length + datasetPermissions.roles.length"
        :drift-count="driftCount"
        :selection="outlineSelection"
        :can-edit-table="canEditTable"
        :can-delete-table="canDeleteTable"
        :can-edit="hasEditPermission"
        :loading="loading"
        @select="handleTreeSelect"
        @create-table="openCreateTableModal"
        @edit-table="openEditModal"
        @delete-table="handleDeleteTable"
        @smart-metric="(name) => name ? openSmartMetricModalForTable(name) : openGlobalSmartMetricModal()"
      />

      <!-- 拖拽调整左树宽度手柄 -->
      <div
        v-show="!isTreeCollapsed"
        class="hidden lg:flex w-2 self-stretch cursor-col-resize items-center justify-center group"
        title="左右拖拽调整目录树宽度"
        @mousedown="startTreeResize"
      >
        <div class="w-0.5 h-10 rounded-full bg-gray-200 group-hover:bg-primary transition-colors" />
      </div>

      <!-- 右侧动态详情面板 -->
      <div class="min-w-0 space-y-3">
        <!-- 视图 1：数据集概览 -->
        <div v-if="outlineSelection.kind === 'dataset'" class="bg-white rounded-xl border border-gray-200 shadow-xs overflow-hidden">
          <div class="px-4 py-3.5 border-b border-gray-100 flex flex-wrap items-start justify-between gap-3 sm:px-5 sm:py-4">
            <div class="min-w-0">
              <h2 class="text-base font-bold text-gray-900">数据集概览</h2>
              <p
                class="text-xs text-gray-500 mt-1 max-sm:line-clamp-2"
                :title="dataset?.description || ''"
              >
                {{ dataset?.description || '先看资产规模、质量健康度与待办，再从左侧深入表、指标或治理配置' }}
              </p>
            </div>
            <div class="flex w-full flex-wrap items-center gap-2 sm:w-auto">
              <button
                type="button"
                class="px-3 py-2 rounded-lg border border-gray-200 bg-white text-xs font-medium text-gray-700 hover:bg-gray-50 whitespace-nowrap max-sm:flex-1 sm:py-1.5"
                @click="handleOutlineSelect({ kind: 'tables' })"
              >
                管理全部数据表
              </button>
              <button
                v-if="hasPermission('element:metadata:import')"
                type="button"
                class="px-3 py-2 rounded-lg bg-primary hover:bg-primary-dark text-white text-xs font-semibold shadow-sm whitespace-nowrap max-sm:flex-1 sm:py-1.5"
                @click="showImportModal = true"
              >
                导入 DDL 结构
              </button>
            </div>
          </div>
          <div class="p-4 space-y-4 sm:p-5 sm:space-y-5">
            <!-- 核心 4 项 KPI -->
            <div class="grid grid-cols-2 xl:grid-cols-4 gap-2.5 sm:gap-3">
              <button
                type="button"
                class="text-left rounded-xl border border-gray-100 bg-gray-50/70 p-3 hover:border-primary/30 hover:bg-primary/5 transition-colors sm:p-3.5"
                @click="handleOutlineSelect({ kind: 'tables' })"
              >
                <div class="text-xs text-gray-500">数据表</div>
                <div class="text-xl sm:text-2xl font-bold text-gray-900 tabular-nums mt-1">{{ tables.length }}</div>
                <div class="text-[11px] text-gray-400 mt-0.5">点击管理全部数据表</div>
              </button>
              <button
                type="button"
                class="text-left rounded-xl border border-gray-100 bg-gray-50/70 p-3 hover:border-primary/30 hover:bg-primary/5 transition-colors sm:p-3.5"
                @click="handleOutlineSelect({ kind: 'metrics' })"
              >
                <div class="text-xs text-gray-500">业务指标</div>
                <div class="text-xl sm:text-2xl font-bold text-gray-900 tabular-nums mt-1">{{ dataset?.metric_count || 0 }}</div>
                <div class="text-[11px] text-gray-400 mt-0.5">数据集级计算口径</div>
              </button>
              <button
                type="button"
                class="text-left rounded-xl border border-gray-100 bg-gray-50/70 p-3 hover:border-primary/30 hover:bg-primary/5 transition-colors sm:p-3.5"
                @click="handleOutlineSelect({ kind: 'relationships' })"
              >
                <div class="text-xs text-gray-500">实体关系</div>
                <div class="text-xl sm:text-2xl font-bold text-gray-900 tabular-nums mt-1">{{ dataset?.relationship_count || 0 }}</div>
                <div class="text-[11px] text-gray-400 mt-0.5">主外键与跨库关联</div>
              </button>
              <button
                type="button"
                class="text-left rounded-xl border border-gray-100 bg-gray-50/70 p-3 hover:border-primary/30 hover:bg-primary/5 transition-colors sm:p-3.5"
                @click="handleOutlineSelect({ kind: 'quality' })"
              >
                <div class="text-xs text-gray-500">质量治理分</div>
                <div class="text-xl sm:text-2xl font-bold tabular-nums mt-1" :class="qualityToneClass(dataset?.quality_score)">
                  {{ dataset?.quality_score ?? '—' }}
                </div>
                <div class="text-[11px] text-gray-400 mt-0.5">
                  {{ dataset?.quality_breakdown?.level_label || '尚未巡检' }}
                </div>
              </button>
            </div>

            <!-- 4 维质量健康 -->
            <div>
              <div class="text-xs font-bold text-gray-700 mb-2.5 flex items-center gap-2">
                <span>治理健康</span>
                <span class="font-normal text-gray-400">4 维质量分（权重合计 100%）</span>
              </div>
              <div v-if="dataset?.quality_breakdown?.dimensions?.length" class="space-y-2.5">
                <div
                  v-for="dim in dataset.quality_breakdown.dimensions"
                  :key="dim.key"
                  class="flex items-center gap-2 text-xs sm:gap-3"
                  :title="dim.detail"
                >
                  <span class="w-24 shrink-0 text-gray-600 truncate sm:w-36">
                    {{ dim.label }} <span class="text-gray-400 text-[11px]">{{ dim.weight }}%</span>
                  </span>
                  <div class="min-w-8 flex-1 h-2 rounded-full bg-gray-100 overflow-hidden">
                    <div
                      class="h-full rounded-full transition-all"
                      :class="dim.score >= 90 ? 'bg-emerald-500' : dim.score >= 70 ? 'bg-amber-500' : 'bg-rose-500'"
                      :style="{ width: `${dim.score}%` }"
                    />
                  </div>
                  <span class="w-10 shrink-0 text-right font-bold text-gray-800 tabular-nums whitespace-nowrap sm:w-12">{{ dim.score }} 分</span>
                  <span class="w-16 shrink-0 text-right text-[11px] text-gray-400 tabular-nums whitespace-nowrap sm:w-20">问题 {{ dim.problem_count }}/{{ dim.total }}</span>
                </div>
                <div
                  v-if="dataset.quality_breakdown.degraded"
                  class="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800"
                >
                  ⚠ {{ dataset.quality_breakdown.degraded_reason || '本次巡检未完整比对，质量分仅供参考' }}
                </div>
              </div>
              <p v-else class="text-xs text-gray-400">
                尚未执行质量巡检。点击「巡检与治理」跑一次巡检即可结算 4 维质量分。
              </p>
            </div>

            <!-- 待办清单 -->
            <div>
              <div class="text-xs font-bold text-gray-700 mb-2">待办与状态</div>
              <ul class="space-y-2 text-xs text-gray-600">
                <li class="flex items-start gap-2">
                  <span class="mt-1 w-2 h-2 rounded-full shrink-0" :class="driftCount > 0 ? 'bg-amber-500' : 'bg-emerald-500'" />
                  <template v-if="driftCount > 0">
                    <span>存在 <b class="text-gray-900">{{ driftCount }}</b> 项 Schema 漂移待治理</span>
                    <button type="button" class="text-primary font-medium hover:underline" @click="showDriftDrawer = true">{{ hasEditPermission ? '去处置 →' : '查看详情 →' }}</button>
                  </template>
                  <span v-else>没有待处理的 Schema 漂移差异</span>
                </li>
                <li v-if="hasEditPermission" class="flex items-start gap-2">
                  <span class="mt-1 w-2 h-2 rounded-full shrink-0" :class="(datasetPermissions.users.length + datasetPermissions.roles.length) > 0 ? 'bg-emerald-500' : 'bg-rose-500'" />
                  <span v-if="(datasetPermissions.users.length + datasetPermissions.roles.length) > 0">
                    已授权 {{ datasetPermissions.roles.length }} 个角色、{{ datasetPermissions.users.length }} 个用户
                  </span>
                  <template v-else>
                    <span>尚未配置角色或用户授权</span>
                    <button type="button" class="text-primary font-medium hover:underline" @click="handleOutlineSelect({ kind: 'permissions' })">去配置 →</button>
                  </template>
                </li>
                <li v-if="dataset" class="flex items-start gap-2">
                  <template v-if="isLocalMode">
                    <span class="mt-1 w-2 h-2 rounded-full shrink-0 bg-emerald-500" />
                    <span>当前为本地 Redis 向量检索模式，无需外部 RAGFlow 同步</span>
                  </template>
                  <template v-else-if="dataset.rag_sync_status === -1">
                    <span class="mt-1 w-2 h-2 rounded-full shrink-0 bg-rose-500" />
                    <span>RAGFlow 上次同步失败</span>
                    <button
                      v-if="hasPermission('element:metadata:sync')"
                      type="button"
                      :disabled="syncingId === dataset.id || dataset.status !== 1 || isRagSyncing(dataset)"
                      :title="dataset.status !== 1 ? '数据集已禁用，请先启用后再同步' : '重试同步到 RAGFlow'"
                      class="text-primary font-medium hover:underline disabled:opacity-45 disabled:cursor-not-allowed disabled:no-underline"
                      @click="handleSyncNow()"
                    >
                      重试同步 →
                    </button>
                  </template>
                  <template v-else-if="dataset.rag_sync_status === 3">
                    <span class="mt-1 w-2 h-2 rounded-full shrink-0 bg-amber-500" />
                    <span>元数据已更新，RAG 知识库待同步</span>
                    <button
                      v-if="hasPermission('element:metadata:sync')"
                      type="button"
                      :disabled="syncingId === dataset.id || dataset.status !== 1 || isRagSyncing(dataset)"
                      :title="dataset.status !== 1 ? '数据集已禁用，请先启用后再同步' : '立即同步到 RAGFlow'"
                      class="text-primary font-medium hover:underline disabled:opacity-45 disabled:cursor-not-allowed disabled:no-underline"
                      @click="handleSyncNow()"
                    >
                      立即同步 →
                    </button>
                  </template>
                  <template v-else-if="dataset.rag_sync_status === 1">
                    <span class="mt-1 w-2 h-2 rounded-full shrink-0 bg-primary animate-pulse" />
                    <span>RAGFlow 正在后台同步中…</span>
                  </template>
                  <template v-else-if="dataset.rag_sync_status === 2">
                    <span class="mt-1 w-2 h-2 rounded-full shrink-0 bg-emerald-500" />
                    <span>RAGFlow 知识库已同步</span>
                  </template>
                  <template v-else>
                    <span class="mt-1 w-2 h-2 rounded-full shrink-0 bg-gray-300" />
                    <span>尚未同步到 RAGFlow 知识库</span>
                    <button
                      v-if="hasPermission('element:metadata:sync')"
                      type="button"
                      :disabled="syncingId === dataset.id || dataset.status !== 1 || isRagSyncing(dataset)"
                      :title="dataset.status !== 1 ? '数据集已禁用，请先启用后再同步' : '立即同步到 RAGFlow'"
                      class="text-primary font-medium hover:underline disabled:opacity-45 disabled:cursor-not-allowed disabled:no-underline"
                      @click="handleSyncNow()"
                    >
                      立即同步 →
                    </button>
                  </template>
                </li>
              </ul>
            </div>
          </div>
        </div>

        <!-- 视图 2：管理全部数据表（100% 保留现有表管理能力 + 下拉新建/导入） -->
        <div v-else-if="outlineSelection.kind === 'tables'" class="space-y-3">
          <div class="flex flex-wrap justify-between items-center gap-4 bg-white p-3 rounded-xl border border-gray-100 shadow-sm">
            <div class="flex items-center gap-3 flex-1 max-w-md">
              <label v-if="filteredTables.length > 0 && canDeleteTable" class="flex items-center gap-2 cursor-pointer select-none text-xs font-bold text-gray-600 hover:text-gray-900 shrink-0 ml-1">
                <input
                  type="checkbox"
                  :checked="isAllFilteredTablesSelected"
                  :indeterminate="isSomeFilteredTablesSelected"
                  @change="toggleSelectAllFilteredTables"
                  class="w-4 h-4 text-primary rounded border-gray-300 focus:ring-primary cursor-pointer"
                />
                <span>全选</span>
              </label>
              <div class="relative flex-1">
                <span class="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400">
                  <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/></svg>
                </span>
                <input
                  v-model="searchQuery"
                  type="search"
                  class="block w-full pl-10 pr-3 py-2 border border-gray-200 rounded-lg leading-5 bg-gray-50 placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary sm:text-sm transition-all focus:bg-white"
                  placeholder="搜索物理表名、业务名或描述..."
                >
              </div>
            </div>
            <div class="flex items-center gap-3">
              <div v-if="selectedTableNames.length > 0" class="flex items-center gap-2">
                <span class="text-xs bg-primary/5 text-primary-dark px-2.5 py-1 rounded-full font-bold border border-primary/10">
                  已选择 {{ selectedTableNames.length }} 张表
                </span>
                <button
                  v-if="canDeleteTable"
                  @click="handleBatchDeleteTables"
                  class="bg-red-50 hover:bg-red-100 text-red-600 border border-red-200 px-3 py-1.5 rounded-lg transition-all flex items-center gap-1.5 text-xs font-bold shadow-sm"
                >
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/></svg>
                  批量删除
                </button>
              </div>
              <div class="text-xs text-gray-400 font-medium hidden sm:block">
                共找到 {{ filteredTables.length }} 张表
              </div>
              <!-- 新建数据表下拉：手工新建表 / 追加模式智能导入 (DDL/文件) -->
              <div
                v-if="canEditTable || hasPermission('element:metadata:import')"
                class="relative"
                @click.stop
              >
                <div class="flex items-stretch overflow-hidden rounded-lg shadow-md h-9">
                  <button
                    v-if="canEditTable"
                    type="button"
                    @click="showAddTableMenu = false; openCreateTableModal()"
                    class="bg-primary hover:bg-primary-dark text-white px-3.5 flex items-center gap-1.5 text-sm font-bold transition-colors"
                  >
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    新建数据表
                  </button>
                  <button
                    v-else
                    type="button"
                    @click="showAddTableMenu = false; showImportModal = true"
                    class="bg-primary hover:bg-primary-dark text-white px-3.5 flex items-center gap-1.5 text-sm font-bold transition-colors"
                  >
                    导入 DDL
                  </button>
                  <button
                    v-if="canEditTable && hasPermission('element:metadata:import')"
                    type="button"
                    class="border-l border-white/20 bg-primary hover:bg-primary-dark text-white px-2 flex items-center justify-center transition-colors"
                    title="更多新增表方式"
                    @click="showHeaderActionMenu = false; showAddTableMenu = !showAddTableMenu"
                  >
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/></svg>
                  </button>
                </div>
                <div
                  v-if="showAddTableMenu"
                  class="absolute right-0 z-20 mt-1.5 w-48 rounded-xl border border-gray-200 bg-white py-1 shadow-lg"
                >
                  <button
                    v-if="canEditTable"
                    type="button"
                    class="flex w-full items-center gap-2 px-3 py-2 text-left text-xs font-medium text-gray-700 hover:bg-gray-50"
                    @click="showAddTableMenu = false; openCreateTableModal()"
                  >
                    <svg class="w-3.5 h-3.5 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    手工新建表
                  </button>
                  <button
                    v-if="hasPermission('element:metadata:import')"
                    type="button"
                    class="flex w-full items-center gap-2 px-3 py-2 text-left text-xs font-medium text-gray-700 hover:bg-gray-50"
                    @click="showAddTableMenu = false; showImportModal = true"
                  >
                    <svg class="w-3.5 h-3.5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                    智能导入 (DDL / 文件)
                  </button>
                </div>
              </div>
            </div>
          </div>

          <div v-if="loading" class="flex justify-center py-12">
            <div class="animate-spin rounded-full h-12 w-12 border-b-2 border-primary"></div>
          </div>

          <div v-else class="grid grid-cols-1 gap-4">
            <div v-if="filteredTables.length === 0" class="text-center py-20 bg-white rounded-xl border border-dashed border-gray-200">
              <MagnifyingGlassIcon class="w-10 h-10 mx-auto mb-3 text-gray-300" />
              <p class="text-gray-400 font-mono text-sm">未找到相关数据表。</p>
              <button v-if="searchQuery" @click="searchQuery = ''" class="mt-2 text-primary text-xs font-medium hover:underline">清除搜索</button>
              <button v-else-if="hasPermission('element:metadata:import')" @click="showImportModal = true" class="mt-4 text-primary text-sm font-medium hover:underline">立即导入</button>
            </div>

            <div v-for="table in filteredTables" :key="table.physical_name" :class="['bg-white rounded-xl border overflow-hidden hover:shadow-md transition-all group', selectedTableNames.includes(table.physical_name) ? 'border-primary/25 ring-2 ring-primary/10 shadow-sm' : 'border-gray-100']">
              <div class="p-5">
                <div class="flex justify-between items-start mb-3 gap-3">
                  <div class="flex items-start gap-3 flex-1 min-w-0">
                    <div v-if="canDeleteTable" class="pt-0.5 shrink-0" @click.stop>
                      <input
                        type="checkbox"
                        :checked="selectedTableNames.includes(table.physical_name)"
                        @change="toggleSelectTable(table.physical_name)"
                        class="w-4 h-4 text-primary rounded border-gray-300 focus:ring-primary cursor-pointer"
                      />
                    </div>
                    <div class="flex-1 min-w-0 cursor-pointer" @click="handleOutlineSelect({ kind: 'table', table: table.physical_name })">
                      <div class="flex items-center gap-2 flex-wrap">
                        <h3 class="font-bold text-gray-900 group-hover:text-primary transition-colors font-mono">{{ table.physical_name }}</h3>
                        <span class="text-[10px] font-bold text-gray-500 px-1.5 py-0.5 bg-gray-50 rounded border border-gray-100">{{ table.term || '未命名' }}</span>
                      </div>
                      <p class="text-xs text-gray-500 mt-2 leading-relaxed line-clamp-2">{{ table.description || '暂无描述' }}</p>
                    </div>
                  </div>
                  <div class="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      class="text-gray-400 hover:text-gray-600 p-1.5 rounded-md hover:bg-gray-50 transition-all"
                      :class="expandedTables[table.physical_name] ? 'rotate-90' : ''"
                      @click="toggleTableExpand(table.physical_name)"
                      title="展开字段画像"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7"/></svg>
                    </button>
                    <div class="flex items-center gap-1" v-if="canEditTable || canDeleteTable">
                      <button
                        v-if="canEditTable"
                        @click.stop="openEditModal(table)"
                        class="text-gray-400 hover:text-primary transition-colors p-1.5 hover:bg-gray-100 rounded-md"
                        title="编辑表结构"
                      >
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z"/></svg>
                      </button>
                      <button
                        v-if="canDeleteTable"
                        @click.stop="handleDeleteTable(table.physical_name)"
                        class="text-gray-400 hover:text-red-500 transition-colors p-1.5 hover:bg-gray-100 rounded-md"
                        title="删除表"
                      >
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/></svg>
                      </button>
                      <button
                        v-if="canEditTable"
                        @click.stop="openSmartMetricModalForTable(table.physical_name)"
                        class="text-gray-400 hover:text-primary transition-colors p-1.5 hover:bg-primary/5 rounded-md"
                        title="为此表智能发现推荐指标"
                      >
                        <SparklesIcon class="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                </div>

                <div v-if="!expandedTables[table.physical_name]" class="flex flex-wrap gap-1.5">
                  <div v-for="col in (table.columns || []).slice(0, 10)" :key="col.physical_name" class="flex items-center gap-1 px-2 py-0.5 bg-slate-50 border border-slate-100 rounded-md text-[10px] font-mono group/col">
                    <KeyIcon v-if="col.is_primary" class="w-3.5 h-3.5 text-amber-500" title="Primary Key" />
                    <span class="text-slate-600 font-bold">{{ col.physical_name }}</span>
                    <span class="text-slate-300">/</span>
                    <span class="text-primary">{{ col.term || '?' }}</span>
                  </div>
                  <div v-if="(table.columns || []).length > 10" class="px-2 py-0.5 bg-gray-50 border border-gray-100 rounded-md text-[10px] text-gray-400 font-medium">
                    +{{ (table.columns || []).length - 10 }} 更多字段
                  </div>
                  <button
                    v-if="(table.columns || []).length > 0"
                    type="button"
                    @click="toggleTableExpand(table.physical_name)"
                    class="px-2 py-0.5 text-[10px] text-primary hover:bg-primary/5 rounded-md border border-transparent hover:border-primary/10 transition-colors"
                  >
                    展开字段画像
                  </button>
                </div>
              </div>

              <div v-if="expandedTables[table.physical_name]" class="border-t border-gray-100 p-5 bg-gray-50/30">
                <div class="text-xs font-bold text-gray-400 uppercase tracking-wider mb-3">
                  字段画像定义 (Columns Profile)
                  <span class="text-gray-300 font-normal ml-1">· {{ (table.columns || []).length }} 个字段</span>
                </div>
                <div class="border border-gray-100 rounded-xl overflow-x-auto bg-white">
                  <table class="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr class="bg-gray-50 border-b border-gray-100 text-gray-400 font-bold uppercase">
                        <th class="px-4 py-2 border-r border-gray-100 w-[22%]">物理字段</th>
                        <th class="px-4 py-2 border-r border-gray-100 w-[12%]">类型</th>
                        <th class="px-4 py-2 border-r border-gray-100 w-[20%]">业务术语/中文名</th>
                        <th class="px-4 py-2">业务含义说明</th>
                      </tr>
                    </thead>
                    <tbody class="divide-y divide-gray-100 text-gray-700">
                      <tr
                        v-for="col in table.columns"
                        :key="col.physical_name"
                        class="hover:bg-primary/5 cursor-pointer"
                        @click="handleOutlineSelect({ kind: 'field', table: table.physical_name, field: col.physical_name })"
                      >
                        <td class="px-4 py-2 border-r border-gray-100 font-mono font-bold">
                          <KeyIcon v-if="col.is_primary" class="w-3.5 h-3.5 text-amber-500 mr-1 inline-block" title="Primary Key" />
                          {{ col.physical_name }}
                        </td>
                        <td class="px-4 py-2 border-r border-gray-100 text-gray-500">{{ col.type || '-' }}</td>
                        <td class="px-4 py-2 border-r border-gray-100 text-primary font-medium">{{ col.term || '-' }}</td>
                        <td class="px-4 py-2 text-gray-500 leading-normal">{{ col.description || '-' }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 视图 3：单表详情 -->
        <div v-else-if="outlineSelection.kind === 'table' && selectedTableObj" class="bg-white rounded-xl border border-gray-200 shadow-xs overflow-hidden">
          <div class="px-5 py-4 border-b border-gray-100">
            <div class="text-[11px] text-gray-400 mb-1.5">
              <button type="button" class="text-primary hover:underline" @click="handleOutlineSelect({ kind: 'tables' })">数据表</button>
              <span class="mx-1.5">/</span>
              <span class="font-mono text-gray-700 font-semibold">{{ selectedTableObj.physical_name }}</span>
            </div>
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-2 flex-wrap">
                  <h2 class="text-base font-bold text-gray-900 font-mono">{{ selectedTableObj.physical_name }}</h2>
                  <span class="px-2 py-0.5 rounded bg-gray-100 text-xs font-medium text-gray-600">{{ selectedTableObj.term || '未命名' }}</span>
                </div>
                <p class="text-xs text-gray-500 mt-1 leading-relaxed">{{ selectedTableObj.description || '暂无表描述' }}</p>
                <div class="mt-2 flex flex-wrap gap-3 text-[11px] text-gray-400">
                  <span v-if="selectedTableObj.partition_fields?.length">分区字段 <code class="font-mono bg-gray-50 px-1.5 py-0.5 rounded border border-gray-100 text-gray-600">{{ selectedTableObj.partition_fields.join(', ') }}</code></span>
                  <span v-if="selectedTableObj.index_fields?.length">索引字段 <code class="font-mono bg-gray-50 px-1.5 py-0.5 rounded border border-gray-100 text-gray-600">{{ selectedTableObj.index_fields.join(', ') }}</code></span>
                  <span>共 <b class="text-gray-700">{{ selectedTableObj.columns?.length || 0 }}</b> 个字段</span>
                  <span><b class="text-gray-700">{{ selectedTableRelationships.length }}</b> 条关联关系</span>
                </div>
              </div>
              <div class="flex items-center gap-2 shrink-0">
                <button
                  v-if="canEditTable"
                  type="button"
                  class="px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-medium text-gray-700 hover:bg-gray-50"
                  @click="openEditModal(selectedTableObj)"
                >
                  编辑表结构
                </button>
                <button
                  v-if="canEditTable"
                  type="button"
                  class="px-3 py-1.5 rounded-lg border border-primary/20 bg-primary/5 text-xs font-semibold text-primary hover:bg-primary/10 inline-flex items-center gap-1"
                  @click="openSmartMetricModalForTable(selectedTableObj.physical_name)"
                >
                  <SparklesIcon class="w-3.5 h-3.5" />
                  发现指标
                </button>
                <button
                  v-if="canDeleteTable"
                  type="button"
                  class="px-3 py-1.5 rounded-lg border border-rose-200 bg-white text-xs font-medium text-rose-600 hover:bg-rose-50"
                  @click="handleDeleteTable(selectedTableObj.physical_name)"
                >
                  删除表
                </button>
              </div>
            </div>
          </div>

          <div class="p-5">
            <div class="text-xs font-bold text-gray-700 mb-3">
              字段画像 <span class="font-normal text-gray-400 ml-1">点击任意字段行查看字段详情</span>
            </div>
            <div class="border border-gray-100 rounded-xl overflow-x-auto">
              <table class="w-full text-left border-collapse text-xs">
                <thead>
                  <tr class="bg-gray-50 border-b border-gray-100 text-gray-400 font-semibold">
                    <th class="px-3.5 py-2.5">物理字段</th>
                    <th class="px-3.5 py-2.5">类型</th>
                    <th class="px-3.5 py-2.5">业务术语</th>
                    <th class="px-3.5 py-2.5">业务含义</th>
                    <th class="px-3.5 py-2.5">维度角色</th>
                    <th v-if="canEditTable" class="px-3.5 py-2.5 w-16 text-right">AI</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-100 text-gray-700">
                  <tr
                    v-for="col in selectedTableObj.columns"
                    :key="col.physical_name"
                    class="hover:bg-primary/5 cursor-pointer transition-colors"
                    @click="handleOutlineSelect({ kind: 'field', table: selectedTableObj.physical_name, field: col.physical_name })"
                  >
                    <td class="px-3.5 py-2.5 font-mono font-semibold text-gray-900 whitespace-nowrap">
                      <KeyIcon v-if="col.is_primary" class="w-3.5 h-3.5 text-amber-500 mr-1 inline-block" title="主键" />
                      {{ col.physical_name }}
                    </td>
                    <td class="px-3.5 py-2.5 font-mono text-gray-500 whitespace-nowrap">{{ col.type || '-' }}</td>
                    <td class="px-3.5 py-2.5 text-primary font-medium">{{ col.term || '—' }}</td>
                    <td class="px-3.5 py-2.5 text-gray-600">{{ col.description || '—' }}</td>
                    <td class="px-3.5 py-2.5 whitespace-nowrap">
                      <span v-if="col.dimension_role && col.dimension_role !== 'none'" class="px-1.5 py-0.5 rounded bg-primary/5 text-primary text-[11px] font-medium">
                        {{ dimensionRoleLabel(col.dimension_role) }}
                      </span>
                      <span v-else class="text-gray-300">—</span>
                    </td>
                    <td v-if="canEditTable" class="px-3.5 py-2.5 text-right" @click.stop>
                      <button
                        type="button"
                        class="p-1 rounded text-gray-400 hover:text-primary hover:bg-primary/10 transition-colors"
                        title="AI 智能推荐语义"
                        @click="openColumnAiRecommendation(col, selectedTableObj)"
                      >
                        <SparklesIcon class="w-3.5 h-3.5" />
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <!-- 关联关系 -->
            <div v-if="selectedTableRelationships.length" class="mt-5">
              <div class="text-xs font-bold text-gray-700 mb-2">
                关联关系 <span class="font-normal text-gray-400 ml-1">{{ selectedTableRelationships.length }} 条</span>
              </div>
              <div class="space-y-2">
                <button
                  v-for="rel in selectedTableRelationships"
                  :key="rel.id"
                  type="button"
                  class="w-full flex flex-wrap items-center gap-2 rounded-lg border border-gray-100 bg-gray-50/70 px-3 py-2 text-left text-xs hover:border-primary/30 hover:bg-primary/5 transition-colors"
                  @click="handleOutlineSelect({ kind: 'relationship', relationshipId: rel.id })"
                >
                  <span class="font-mono font-semibold text-gray-900">{{ rel.source_table_name || `#${rel.source_table_id}` }}</span>
                  <span class="text-gray-400">→</span>
                  <span class="font-mono font-semibold text-gray-900">{{ rel.target_table_name || `#${rel.target_table_id}` }}</span>
                  <span class="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary">{{ rel.join_type }}</span>
                  <span class="font-mono text-[11px] text-gray-500">{{ rel.join_condition }}</span>
                  <span v-if="rel.description" class="text-gray-400 truncate">{{ rel.description }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- 视图 4：单字段详情 -->
        <div v-else-if="outlineSelection.kind === 'field' && selectedTableObj && selectedFieldObj" class="bg-white rounded-xl border border-gray-200 shadow-xs overflow-hidden">
          <div class="px-5 py-4 border-b border-gray-100">
            <div class="text-[11px] text-gray-400 mb-1.5">
              <button type="button" class="text-primary hover:underline" @click="handleOutlineSelect({ kind: 'tables' })">数据表</button>
              <span class="mx-1.5">/</span>
              <button type="button" class="font-mono text-primary hover:underline" @click="handleOutlineSelect({ kind: 'table', table: selectedTableObj.physical_name })">{{ selectedTableObj.physical_name }}</button>
              <span class="mx-1.5">/</span>
              <span class="font-mono text-gray-700 font-semibold">{{ selectedFieldObj.physical_name }}</span>
            </div>
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div class="flex items-center gap-2 flex-wrap">
                  <h2 class="text-base font-bold text-gray-900 font-mono">{{ selectedFieldObj.physical_name }}</h2>
                  <span class="px-2 py-0.5 rounded bg-gray-100 font-mono text-xs text-gray-600">{{ selectedFieldObj.type || 'unknown' }}</span>
                  <span v-if="selectedFieldObj.is_primary" class="px-1.5 py-0.5 rounded bg-amber-50 border border-amber-200 text-[11px] font-semibold text-amber-700">PK 主键</span>
                </div>
                <p class="text-xs text-gray-500 mt-1">{{ selectedFieldObj.description || '暂无业务含义说明' }}</p>
              </div>
              <div class="flex items-center gap-2">
                <button
                  v-if="canEditTable"
                  type="button"
                  class="px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-medium text-gray-700 hover:bg-gray-50"
                  @click="openEditModal(selectedTableObj)"
                >
                  编辑字段
                </button>
                <button
                  v-if="canEditTable"
                  type="button"
                  class="px-3 py-1.5 rounded-lg border border-primary/20 bg-primary/5 text-xs font-semibold text-primary hover:bg-primary/10 inline-flex items-center gap-1"
                  @click="openColumnAiRecommendation(selectedFieldObj, selectedTableObj)"
                >
                  <SparklesIcon class="w-3.5 h-3.5" />
                  AI 推荐语义
                </button>
                <button
                  type="button"
                  class="px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-medium text-gray-700 hover:bg-gray-50"
                  @click="copyFieldPhysicalName(selectedFieldObj.physical_name)"
                >
                  复制物理名
                </button>
              </div>
            </div>
          </div>
          <div class="p-5 space-y-4">
            <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">业务术语 term</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ selectedFieldObj.term || '未填写' }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">物理类型 type</div>
                <div class="text-xs font-mono font-semibold text-gray-900 mt-1">{{ selectedFieldObj.type || '—' }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">主键 is_primary</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ selectedFieldObj.is_primary ? '是' : '否' }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">维度角色 dimension_role</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ dimensionRoleLabel(selectedFieldObj.dimension_role) }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">层级组 hierarchy_group</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ selectedFieldObj.hierarchy_group || '—' }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">层级序号 hierarchy_order</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ selectedFieldObj.hierarchy_order ?? '—' }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3 col-span-2">
                <div class="text-[11px] text-gray-400">所属表</div>
                <div class="text-xs font-mono font-semibold text-gray-900 mt-1">{{ selectedTableObj.physical_name }}（{{ selectedTableObj.term || '未命名' }}）</div>
              </div>
            </div>
            <div v-if="selectedFieldObj.synonyms?.length" class="text-xs text-gray-600">
              <div class="font-bold text-gray-700 mb-1">同义词</div>
              <div class="flex flex-wrap gap-1.5">
                <span v-for="s in selectedFieldObj.synonyms" :key="s" class="px-2 py-0.5 rounded bg-gray-100 text-gray-700">{{ s }}</span>
              </div>
            </div>
          </div>
        </div>

        <!-- 视图 5：巡检与质量 -->
        <div v-else-if="outlineSelection.kind === 'quality'" class="bg-white rounded-xl border border-gray-200 shadow-xs overflow-hidden">
          <div class="px-5 py-4 border-b border-gray-100 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 class="text-base font-bold text-gray-900">巡检与质量</h2>
              <p class="text-xs text-gray-500 mt-0.5">4 维质量治理分由结构巡检结算写入；漂移差异含结构巡检与 AI 运行时物理报错反哺</p>
            </div>
            <div class="flex items-center gap-2">
              <div class="px-3 py-1 rounded-lg border border-gray-200 bg-gray-50 text-xs font-semibold">
                质量分 <b class="text-sm ml-1" :class="qualityToneClass(dataset?.quality_score)">{{ dataset?.quality_score ?? '—' }}</b>
              </div>
              <button
                type="button"
                class="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold shadow-sm"
                @click="showDriftDrawer = true"
              >
                打开巡检与治理抽屉{{ driftCount > 0 ? ` (${driftCount})` : '' }}
              </button>
            </div>
          </div>
          <div class="p-5 space-y-4">
            <div v-if="dataset?.quality_breakdown?.dimensions?.length" class="grid grid-cols-2 xl:grid-cols-4 gap-3">
              <div
                v-for="dim in dataset.quality_breakdown.dimensions"
                :key="dim.key"
                class="rounded-xl border border-gray-100 bg-gray-50/70 p-3.5"
                :title="dim.detail"
              >
                <div class="text-xs text-gray-500">{{ dim.label }} <span class="text-gray-400">({{ dim.weight }}%)</span></div>
                <div class="text-2xl font-bold text-gray-900 tabular-nums mt-1">{{ dim.score }}</div>
                <div class="text-[11px] text-gray-400 mt-0.5">问题 {{ dim.problem_count }} / {{ dim.total }}</div>
              </div>
            </div>
            <p v-else class="text-xs text-gray-400">暂无质量巡检分项，请点击右上角「打开巡检与治理抽屉」执行一次结构巡检。</p>
            <div
              v-if="dataset?.quality_breakdown?.degraded"
              class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800"
            >
              ⚠ {{ dataset.quality_breakdown.degraded_reason || '本次巡检未完整比对，分数仅供参考' }}
            </div>
          </div>
        </div>

        <!-- 视图 6a：单指标详情 -->
        <div v-else-if="outlineSelection.kind === 'metric' && selectedMetricObj" class="bg-white rounded-xl border border-gray-200 shadow-xs overflow-hidden">
          <div class="px-5 py-4 border-b border-gray-100">
            <div class="text-[11px] text-gray-400 mb-1.5">
              <button type="button" class="text-primary hover:underline" @click="handleOutlineSelect({ kind: 'metrics' })">业务指标</button>
              <span class="mx-1.5">/</span>
              <span class="text-gray-700 font-semibold">{{ selectedMetricObj.display_name || selectedMetricObj.name }}</span>
            </div>
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div class="flex items-center gap-2 flex-wrap">
                  <h2 class="text-base font-bold text-gray-900">{{ selectedMetricObj.display_name || selectedMetricObj.name }}</h2>
                  <span class="px-2 py-0.5 rounded bg-gray-100 font-mono text-xs text-gray-600">#{{ selectedMetricObj.name }}</span>
                </div>
                <p class="text-xs text-gray-500 mt-1">{{ selectedMetricObj.description || '暂无业务说明' }}</p>
              </div>
              <button
                type="button"
                class="px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-medium text-gray-700 hover:bg-gray-50"
                @click="handleOutlineSelect({ kind: 'metrics' })"
              >
                {{ hasEditPermission ? '在全部指标中管理 / 编辑 →' : '查看全部指标 →' }}
              </button>
            </div>
          </div>
          <div class="p-5 space-y-4">
            <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">指标标识 name</div>
                <div class="text-xs font-mono font-semibold text-gray-900 mt-1">{{ selectedMetricObj.name }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">显示名称 display_name</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ selectedMetricObj.display_name || '—' }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">单位 unit</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ selectedMetricObj.unit || '—' }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">标签 tags</div>
                <div class="text-xs font-semibold text-gray-900 mt-1 flex flex-wrap gap-1">
                  <span v-for="t in (selectedMetricObj.tags || [])" :key="t" class="px-1.5 py-0.5 rounded bg-gray-100 text-gray-700 text-[10.5px]">{{ t }}</span>
                  <span v-if="!selectedMetricObj.tags?.length" class="text-gray-400 font-normal">—</span>
                </div>
              </div>
            </div>
            <div>
              <div class="text-xs font-bold text-gray-700 mb-1.5">口径公式 calculation_logic</div>
              <pre class="rounded-xl border border-gray-100 bg-slate-50 px-3.5 py-2.5 text-xs font-mono text-gray-800 whitespace-pre-wrap">{{ selectedMetricObj.calculation_logic || '—' }}</pre>
            </div>
          </div>
        </div>

        <!-- 视图 6：业务指标（直接复用 MetricList） -->
        <div v-else-if="outlineSelection.kind === 'metrics'">
          <MetricList
            :dataset-id="datasetId"
            ref="metricListRef"
            @show-smart-discovery="openGlobalSmartMetricModal"
            @count-change="handleMetricCountChange"
          />
        </div>

        <!-- 视图 7a：单关系详情 -->
        <div v-else-if="outlineSelection.kind === 'relationship' && selectedRelationshipObj" class="bg-white rounded-xl border border-gray-200 shadow-xs overflow-hidden">
          <div class="px-5 py-4 border-b border-gray-100">
            <div class="text-[11px] text-gray-400 mb-1.5">
              <button type="button" class="text-primary hover:underline" @click="handleOutlineSelect({ kind: 'relationships' })">实体关系</button>
              <span class="mx-1.5">/</span>
              <span class="font-mono text-gray-700 font-semibold">{{ selectedRelationshipObj.source_table_name || `#${selectedRelationshipObj.source_table_id}` }} → {{ selectedRelationshipObj.target_table_name || `#${selectedRelationshipObj.target_table_id}` }}</span>
            </div>
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div class="flex items-center gap-2 flex-wrap">
                  <h2 class="text-base font-bold text-gray-900 font-mono">
                    {{ selectedRelationshipObj.source_table_name || `#${selectedRelationshipObj.source_table_id}` }} → {{ selectedRelationshipObj.target_table_name || `#${selectedRelationshipObj.target_table_id}` }}
                  </h2>
                  <span class="px-2 py-0.5 rounded bg-primary/10 text-xs font-semibold text-primary">{{ selectedRelationshipObj.join_type }}</span>
                </div>
                <p class="text-xs text-gray-500 mt-1">{{ selectedRelationshipObj.description || '暂无关系说明' }}</p>
              </div>
              <button
                type="button"
                class="px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-medium text-gray-700 hover:bg-gray-50"
                @click="handleOutlineSelect({ kind: 'relationships' })"
              >
                {{ hasEditPermission ? '在全部关系中管理 / 编辑 →' : '查看全部关系 →' }}
              </button>
            </div>
          </div>
          <div class="p-5 space-y-4">
            <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">源表</div>
                <div class="text-xs font-mono font-semibold text-gray-900 mt-1">{{ selectedRelationshipObj.source_table_name || `#${selectedRelationshipObj.source_table_id}` }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">目标表</div>
                <div class="text-xs font-mono font-semibold text-gray-900 mt-1">{{ selectedRelationshipObj.target_table_name || `#${selectedRelationshipObj.target_table_id}` }}</div>
              </div>
              <div class="rounded-xl border border-gray-100 bg-gray-50/70 p-3">
                <div class="text-[11px] text-gray-400">连接类型 join_type</div>
                <div class="text-xs font-semibold text-gray-900 mt-1">{{ selectedRelationshipObj.join_type || '—' }}</div>
              </div>
            </div>
            <div>
              <div class="text-xs font-bold text-gray-700 mb-1.5">JOIN 条件</div>
              <pre class="rounded-xl border border-gray-100 bg-slate-50 px-3.5 py-2.5 text-xs font-mono text-gray-800 whitespace-pre-wrap">{{ selectedRelationshipObj.join_condition || '—' }}</pre>
            </div>
          </div>
        </div>

        <!-- 视图 7：实体关系（直接复用 RelationshipList，含智能发现关系） -->
        <div v-else-if="outlineSelection.kind === 'relationships'">
          <RelationshipList
            :dataset-id="datasetId"
            :tables="tables"
            @count-change="handleRelationshipCountChange"
          />
        </div>

        <!-- 视图 8：可视化（直接复用 SchemaGraph） -->
        <div v-else-if="outlineSelection.kind === 'visualization'">
          <SchemaGraph :dataset-id="datasetId" :tables="tables" />
        </div>

        <!-- 视图 9：变更日志（直接复用 ChangelogList） -->
        <div v-else-if="outlineSelection.kind === 'changelog'">
          <ChangelogList :dataset-id="datasetId" />
        </div>

        <!-- 视图 10：权限管理（直接复用 DatasetPermissionConsole） -->
        <div v-else-if="outlineSelection.kind === 'permissions'" class="bg-white p-6 rounded-xl border border-gray-100 shadow-sm">
          <!-- 授权配置接口要 element:metadata:edit，没权限的人打开这个 tab 只会拿到 403，
               不如直接说明，别让页面显示一块红色的「加载失败」。 -->
          <div v-if="!hasEditPermission" class="text-sm text-gray-500">
            只有具备「元数据编辑」权限的管理员才能查看和调整该数据集的授权配置。
          </div>
          <DatasetPermissionConsole
            v-else
            :dataset-id="datasetId"
            :dataset-name="dataset?.name"
            :can-edit="hasEditPermission"
            :row-filter-enabled="rowFilterEnabled"
            :row-filter-config="rowFilterConfig"
            :initial-view="initialPermView"
            @changed="fetchDatasetPermissions"
            @edit-row-policy="openRowPolicyModal"
          />
        </div>

        <!-- 兜底态：防止对象删除或异步切换瞬间出现整块空白 -->
        <div v-else class="bg-white rounded-xl border border-gray-200 p-8 text-center text-xs text-gray-400">
          <p v-if="loading">正在加载数据集内容…</p>
          <template v-else>
            <p>当前所选对象不存在或已被移除。</p>
            <button
              type="button"
              class="mt-3 text-primary font-medium hover:underline"
              @click="handleOutlineSelect({ kind: 'dataset' })"
            >
              返回数据集概览
            </button>
          </template>
        </div>
      </div>
    </div>

    <!-- 全局 ⌘K 快捷搜索面板 -->
    <MetadataCommandPalette
      :show="showCmdPalette"
      :dataset-name="dataset?.display_name || ''"
      :tables="tables"
      :metrics="datasetMetrics"
      :relationships="datasetRelationships"
      @close="showCmdPalette = false"
      @jump="handleOutlineSelect"
    />

    <!-- 行级隔离策略弹窗 -->
    <RowPolicyConfigModal
      :show="showRowPolicyModal"
      :dataset="dataset"
      focus-row-policy
      @close="showRowPolicyModal = false"
      @saved="handleRowPolicySaved"
    />

    <!-- Edit Table Modal -->
    <Teleport to="body">
      <div v-if="showEditModal && editingTable" class="fixed inset-0 z-[100] flex items-center justify-center bg-slate-900/45 backdrop-blur-[2px] p-4" @click.self="!tableSaving && (showEditModal = false)">
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-5xl overflow-hidden flex flex-col max-h-[88vh] border border-gray-200/80">
          <!-- Header -->
          <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/70 shrink-0">
            <div class="flex items-center gap-3 min-w-0">
              <div class="w-9 h-9 rounded-xl bg-primary/10 flex items-center justify-center border border-primary/15 shrink-0">
                <svg class="w-5 h-5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z"/></svg>
              </div>
              <div class="min-w-0">
                <div class="flex items-center gap-2 flex-wrap">
                  <h2 class="text-base font-bold text-gray-900 leading-tight">编辑元数据定义</h2>
                  <span class="px-2 py-0.5 rounded-md bg-white border border-gray-200 text-xs font-mono text-gray-600 select-all truncate max-w-[340px]">{{ editingTable.physical_name }}</span>
                </div>
                <p class="text-[11px] text-gray-500 mt-0.5">维护表级业务语义、查询优化提示与各字段定义</p>
              </div>
            </div>
            <button type="button" @click="!tableSaving && (showEditModal = false)" class="w-8 h-8 rounded-lg text-gray-400 hover:text-gray-700 hover:bg-gray-200/60 transition-colors flex items-center justify-center shrink-0 cursor-pointer" aria-label="关闭弹窗">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>

          <!-- Content -->
          <div class="flex-1 overflow-y-auto px-6 py-5 space-y-5 bg-white">
            <!-- 表级基础信息卡片 -->
            <section class="rounded-xl border border-gray-200/80 bg-gray-50/50 p-4 space-y-3">
              <div class="grid grid-cols-1 md:grid-cols-12 gap-3.5 items-start">
                <div class="md:col-span-5 space-y-1">
                  <label class="block text-xs font-semibold text-gray-700">业务名称 <span class="text-gray-400 font-normal">(Term)</span></label>
                  <input
                    v-model="editingTable.term"
                    class="w-full h-9 bg-white border border-gray-200 rounded-lg px-3 text-xs text-gray-900 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                    placeholder="例如：用户订单表"
                  >
                </div>
                <div class="md:col-span-7 space-y-1">
                  <label class="block text-xs font-semibold text-gray-700">表描述 <span class="text-gray-400 font-normal">(Description)</span></label>
                  <textarea
                    v-model="editingTable.description"
                    rows="2"
                    class="w-full bg-white border border-gray-200 rounded-lg px-3 py-2 text-xs text-gray-800 leading-relaxed focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all resize-y min-h-[60px]"
                    placeholder="简要描述表的业务用途、数据粒度或更新频次..."
                  ></textarea>
                </div>
              </div>

              <!-- 可折叠：查询优化配置（分区字段 / 索引字段） -->
              <div class="pt-2 border-t border-gray-200/70">
                <button
                  type="button"
                  class="w-full flex items-center justify-between text-left text-xs text-gray-600 hover:text-gray-900 transition-colors cursor-pointer"
                  @click="showEditOptimization = !showEditOptimization"
                >
                  <span class="inline-flex items-center gap-1.5 font-medium">
                    <svg class="w-3.5 h-3.5 text-gray-400 transition-transform duration-200" :class="showEditOptimization ? 'rotate-90' : ''" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/></svg>
                    查询优化提示（分区字段 / 索引字段）
                    <span
                      v-if="(editingTable.partition_fields?.length || 0) + (editingTable.index_fields?.length || 0) > 0"
                      class="px-1.5 py-0.5 rounded-full text-[10px] font-semibold bg-primary/10 text-primary"
                    >
                      已配 {{ (editingTable.partition_fields?.length || 0) + (editingTable.index_fields?.length || 0) }} 个字段
                    </span>
                    <span v-else class="text-[11px] text-gray-400 font-normal">可选，帮助智能体优先裁剪分区与走索引</span>
                  </span>
                  <span class="text-[11px] text-gray-400">{{ showEditOptimization ? '收起' : '展开' }}</span>
                </button>

                <div v-if="showEditOptimization" class="mt-3 grid grid-cols-1 md:grid-cols-2 gap-3.5">
                  <div class="space-y-1">
                    <label class="block text-xs font-medium text-gray-700">分区字段</label>
                    <input
                      v-model="editPartitionDraft"
                      @blur="syncOptimizationDraft(editingTable, 'partition_fields', editPartitionDraft)"
                      class="w-full h-8 bg-white border border-gray-200 rounded-lg px-2.5 text-xs font-mono text-gray-800 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none"
                      placeholder="例如：event_date, tenant_id"
                    >
                    <p class="text-[11px] text-gray-400">涉及时间或范围查询时，智能体会优先使用这些字段裁剪分区。</p>
                  </div>
                  <div class="space-y-1">
                    <label class="block text-xs font-medium text-gray-700">索引字段</label>
                    <input
                      v-model="editIndexDraft"
                      @blur="syncOptimizationDraft(editingTable, 'index_fields', editIndexDraft)"
                      class="w-full h-8 bg-white border border-gray-200 rounded-lg px-2.5 text-xs font-mono text-gray-800 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none"
                      placeholder="例如：tenant_id, user_id"
                    >
                    <p class="text-[11px] text-gray-400">等值过滤、范围过滤和 JOIN 会优先参考这些字段。</p>
                  </div>
                </div>
              </div>
            </section>

            <!-- 字段定义区 -->
            <section class="space-y-3">
              <div class="flex flex-wrap items-center justify-between gap-2.5">
                <div class="flex items-center gap-2">
                  <span class="w-1.5 h-4 rounded-full bg-primary"></span>
                  <h3 class="text-sm font-bold text-gray-900">字段定义</h3>
                  <span class="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-gray-100 text-gray-600 tabular-nums">
                    {{ editColumnFilter.trim() ? `${filteredEditColumns.length} / ${editingTable.columns.length}` : editingTable.columns.length }}
                  </span>
                </div>
                <div class="flex items-center gap-2">
                  <div class="relative w-52 sm:w-64">
                    <svg class="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/></svg>
                    <input
                      v-model="editColumnFilter"
                      type="text"
                      class="w-full h-8 pl-8 pr-7 text-xs bg-white border border-gray-200 rounded-lg focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                      placeholder="过滤字段物理名 / 业务名 / 描述..."
                    >
                    <button
                      v-if="editColumnFilter"
                      type="button"
                      class="absolute right-2 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 text-xs cursor-pointer"
                      @click="editColumnFilter = ''"
                    >&times;</button>
                  </div>
                  <button
                    type="button"
                    @click="addColumn"
                    class="h-8 px-3 text-xs bg-primary/10 text-primary-dark rounded-lg border border-primary/20 hover:bg-primary/15 transition-colors inline-flex items-center gap-1 font-semibold whitespace-nowrap cursor-pointer"
                  >
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    添加字段
                  </button>
                </div>
              </div>

              <!-- 统一结构化字段表 -->
              <div class="rounded-xl border border-gray-200 bg-white overflow-hidden">
                <!-- 表头 -->
                <div class="hidden md:grid md:grid-cols-[32px_minmax(140px,1.25fr)_116px_minmax(130px,1.1fr)_minmax(190px,1.85fr)_68px] gap-2.5 items-center px-3.5 py-2.5 bg-gray-50/90 border-b border-gray-200 text-[11px] font-semibold text-gray-500">
                  <div class="text-center">#</div>
                  <div>物理字段名</div>
                  <div>数据类型</div>
                  <div>业务名称</div>
                  <div>字段描述</div>
                  <div class="text-right">操作</div>
                </div>

                <!-- 空态 -->
                <div v-if="filteredEditColumns.length === 0" class="py-10 text-center text-xs text-gray-400">
                  {{ editColumnFilter.trim() ? '没有匹配当前筛选条件的字段' : '暂无字段，点击右上角「添加字段」开始定义' }}
                </div>

                <!-- 字段行 -->
                <div v-else class="divide-y divide-gray-100">
                  <div
                    v-for="{ col, originalIndex } in filteredEditColumns"
                    :key="originalIndex"
                    class="px-3.5 py-2.5 hover:bg-slate-50/70 transition-colors space-y-2"
                    @focusin="pinEditColumnRow(originalIndex)"
                  >
                    <!-- 主编辑行：统一 h-8 圆角输入框与下拉框 -->
                    <div class="grid grid-cols-1 md:grid-cols-[32px_minmax(140px,1.25fr)_116px_minmax(130px,1.1fr)_minmax(190px,1.85fr)_68px] gap-2.5 items-center">
                      <div class="hidden md:flex items-center justify-center">
                        <span
                          v-if="col.is_primary"
                          class="px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 text-[10px] font-bold leading-none"
                          title="主键字段"
                        >PK</span>
                        <span v-else class="text-[11px] font-mono text-gray-400 tabular-nums">{{ originalIndex + 1 }}</span>
                      </div>
                      <div>
                        <input
                          v-model="col.physical_name"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md px-2.5 text-xs font-mono text-gray-900 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                          placeholder="物理字段名"
                        >
                      </div>
                      <div>
                        <select
                          v-model="col.type"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md pl-2 pr-6 text-xs text-gray-700 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all cursor-pointer"
                        >
                          <option v-if="col.type && !['String', 'Int64', 'Float64', 'DateTime', 'Boolean', 'JSON'].includes(col.type)" :value="col.type">{{ col.type }}</option>
                          <option value="String">String</option>
                          <option value="Int64">Int64</option>
                          <option value="Float64">Float64</option>
                          <option value="DateTime">DateTime</option>
                          <option value="Boolean">Boolean</option>
                          <option value="JSON">JSON</option>
                        </select>
                      </div>
                      <div>
                        <input
                          v-model="col.term"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md px-2.5 text-xs text-gray-900 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                          placeholder="字段业务名"
                        >
                      </div>
                      <div>
                        <input
                          v-model="col.description"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md px-2.5 text-xs text-gray-600 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                          placeholder="字段业务含义、枚举或口径说明..."
                        >
                      </div>
                      <div class="flex justify-end items-center gap-1">
                        <button
                          type="button"
                          :disabled="!col.physical_name || !col.physical_name.trim()"
                          @click="openColumnAiRecommendation(col, editingTable)"
                          class="w-7 h-7 inline-flex items-center justify-center text-primary hover:text-primary-dark hover:bg-primary/10 rounded-md transition-colors disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer"
                          :title="!col.physical_name || !col.physical_name.trim() ? '请先填写物理字段名' : 'AI 智能推荐语义（基于源表与数据采样）'"
                        >
                          <SparklesIcon class="w-4 h-4" />
                        </button>
                        <button
                          type="button"
                          @click="removeColumn(originalIndex)"
                          class="w-7 h-7 inline-flex items-center justify-center text-gray-400 hover:text-red-600 hover:bg-red-50 rounded-md transition-colors cursor-pointer"
                          title="删除此字段"
                        >
                          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/></svg>
                        </button>
                      </div>
                    </div>

                    <!-- 辅助属性行：维度角色、下钻层级组与同义词提示（显式 py-0 覆盖全局 base padding，防止选项文字被上下裁切） -->
                    <div class="md:pl-[42px] flex flex-wrap items-center gap-x-3 gap-y-1.5">
                      <label class="inline-flex items-center gap-1.5 text-[11px] text-gray-500">
                        <span>维度角色</span>
                        <select
                          v-model="col.dimension_role"
                          class="h-7 min-w-[86px] py-0 pl-2 pr-6 rounded-md border border-gray-200 bg-gray-50/80 text-xs leading-none text-gray-700 focus:border-primary focus:bg-white outline-none cursor-pointer"
                        >
                          <option value="none">无</option>
                          <option value="time">时间</option>
                          <option value="geo">地理</option>
                          <option value="category">类目</option>
                          <option value="identifier">标识符</option>
                        </select>
                      </label>
                      <label
                        v-if="col.dimension_role && col.dimension_role !== 'none'"
                        class="inline-flex items-center gap-1.5 text-[11px] text-gray-500"
                      >
                        <span>层级组</span>
                        <input
                          v-model="col.hierarchy_group"
                          maxlength="100"
                          class="h-7 w-44 py-0 px-2 rounded-md border border-gray-200 bg-white text-xs text-gray-700 focus:border-primary outline-none"
                          placeholder="同组下钻链，如 region"
                        >
                      </label>
                      <label
                        v-if="col.dimension_role && col.dimension_role !== 'none' && col.hierarchy_group"
                        class="inline-flex items-center gap-1.5 text-[11px] text-gray-500"
                      >
                        <span>序号</span>
                        <input
                          v-model.number="col.hierarchy_order"
                          type="number"
                          min="1"
                          class="h-7 w-16 py-0 px-2 rounded-md border border-gray-200 bg-white text-xs text-gray-700 focus:border-primary outline-none tabular-nums"
                          placeholder="1"
                        >
                      </label>
                      <span
                        v-if="col.synonyms && col.synonyms.length > 0"
                        class="text-[11px] text-gray-400 truncate max-w-[280px]"
                        :title="`同义词：${col.synonyms.join('、')}`"
                      >
                        同义词：{{ col.synonyms.join('、') }}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            </section>
          </div>

          <!-- Footer -->
          <div class="px-6 py-3.5 border-t border-gray-100 bg-gray-50/80 flex flex-wrap items-center justify-between gap-3 shrink-0">
            <p class="text-xs text-gray-400">
              共 <b class="text-gray-600 tabular-nums">{{ editingTable.columns.length }}</b> 个字段 · 点击行末 ✦ 可基于采样数据 AI 推荐字段语义
            </p>
            <div class="flex items-center gap-2.5">
              <button
                type="button"
                :disabled="tableSaving"
                @click="showEditModal = false"
                class="h-9 px-4 bg-white border border-gray-200 rounded-lg text-xs font-medium text-gray-700 hover:bg-gray-100 transition-colors disabled:opacity-50 cursor-pointer"
              >
                取消
              </button>
              <button
                type="button"
                :disabled="tableSaving"
                @click="handleUpdateTable"
                class="h-9 px-5 bg-primary hover:bg-primary-dark text-white rounded-lg text-xs font-semibold shadow-sm shadow-primary/25 transition-all inline-flex items-center gap-1.5 disabled:opacity-60 cursor-pointer"
              >
                <svg v-if="tableSaving" class="w-3.5 h-3.5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path></svg>
                <svg v-else class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
                {{ tableSaving ? '保存中...' : '保存修改' }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Create Table Modal -->
    <Teleport to="body">
      <div v-if="showCreateTableModal" class="fixed inset-0 z-[100] flex items-center justify-center bg-slate-900/45 backdrop-blur-[2px] p-4" @click.self="!tableSaving && (showCreateTableModal = false)">
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-5xl overflow-hidden flex flex-col max-h-[88vh] border border-gray-200/80 animate-fade-in-up">
          <!-- Header -->
          <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/70 shrink-0">
            <div class="flex items-center gap-3">
              <div class="w-9 h-9 rounded-xl bg-primary/10 flex items-center justify-center border border-primary/15 shrink-0">
                <svg class="w-5 h-5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
              </div>
              <div>
                <h2 class="text-base font-bold text-gray-900 leading-tight">手动创建新表</h2>
                <p class="text-[11px] text-gray-500 mt-0.5">手动定义物理表结构、业务语义与字段列表</p>
              </div>
            </div>
            <button type="button" @click="!tableSaving && (showCreateTableModal = false)" class="w-8 h-8 rounded-lg text-gray-400 hover:text-gray-700 hover:bg-gray-200/60 transition-colors flex items-center justify-center shrink-0 cursor-pointer" aria-label="关闭弹窗">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>

          <!-- Content -->
          <div class="flex-1 overflow-y-auto px-6 py-5 space-y-5 bg-white">
            <!-- 表级基础信息卡片 -->
            <section class="rounded-xl border border-gray-200/80 bg-gray-50/50 p-4 space-y-3">
              <div class="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                <div class="space-y-1">
                  <label class="block text-xs font-semibold text-gray-700">物理名称 <span class="text-gray-400 font-normal">(Physical Name)</span> <span class="text-rose-500">*</span></label>
                  <input
                    v-model="newTable.physical_name"
                    class="w-full h-9 bg-white border border-gray-200 rounded-lg px-3 text-xs font-mono text-gray-900 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                    placeholder="例如：t_orders"
                  >
                </div>
                <div class="space-y-1">
                  <label class="block text-xs font-semibold text-gray-700">业务名称 <span class="text-gray-400 font-normal">(Term)</span> <span class="text-rose-500">*</span></label>
                  <input
                    v-model="newTable.term"
                    class="w-full h-9 bg-white border border-gray-200 rounded-lg px-3 text-xs text-gray-900 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                    placeholder="例如：订单表"
                  >
                </div>
              </div>
              <div class="space-y-1">
                <label class="block text-xs font-semibold text-gray-700">表描述 <span class="text-gray-400 font-normal">(Description)</span></label>
                <textarea
                  v-model="newTable.description"
                  rows="2"
                  class="w-full bg-white border border-gray-200 rounded-lg px-3 py-2 text-xs text-gray-800 leading-relaxed focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all resize-y min-h-[56px]"
                  placeholder="简要描述该表的业务作用、数据粒度..."
                ></textarea>
              </div>

              <!-- 可折叠：查询优化配置 -->
              <div class="pt-2 border-t border-gray-200/70">
                <button
                  type="button"
                  class="w-full flex items-center justify-between text-left text-xs text-gray-600 hover:text-gray-900 transition-colors cursor-pointer"
                  @click="showCreateOptimization = !showCreateOptimization"
                >
                  <span class="inline-flex items-center gap-1.5 font-medium">
                    <svg class="w-3.5 h-3.5 text-gray-400 transition-transform duration-200" :class="showCreateOptimization ? 'rotate-90' : ''" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/></svg>
                    查询优化提示（分区字段 / 索引字段）
                    <span
                      v-if="(newTable.partition_fields?.length || 0) + (newTable.index_fields?.length || 0) > 0"
                      class="px-1.5 py-0.5 rounded-full text-[10px] font-semibold bg-primary/10 text-primary"
                    >
                      已配 {{ (newTable.partition_fields?.length || 0) + (newTable.index_fields?.length || 0) }} 个字段
                    </span>
                    <span v-else class="text-[11px] text-gray-400 font-normal">可选，多个字段用逗号分隔</span>
                  </span>
                  <span class="text-[11px] text-gray-400">{{ showCreateOptimization ? '收起' : '展开' }}</span>
                </button>

                <div v-if="showCreateOptimization" class="mt-3 grid grid-cols-1 md:grid-cols-2 gap-3.5">
                  <div class="space-y-1">
                    <label class="block text-xs font-medium text-gray-700">分区字段</label>
                    <input
                      v-model="createPartitionDraft"
                      @blur="syncOptimizationDraft(newTable, 'partition_fields', createPartitionDraft)"
                      class="w-full h-8 bg-white border border-gray-200 rounded-lg px-2.5 text-xs font-mono text-gray-800 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none"
                      placeholder="例如：event_date, tenant_id"
                    >
                    <p class="text-[11px] text-gray-400">多个字段用逗号分隔。</p>
                  </div>
                  <div class="space-y-1">
                    <label class="block text-xs font-medium text-gray-700">索引字段</label>
                    <input
                      v-model="createIndexDraft"
                      @blur="syncOptimizationDraft(newTable, 'index_fields', createIndexDraft)"
                      class="w-full h-8 bg-white border border-gray-200 rounded-lg px-2.5 text-xs font-mono text-gray-800 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none"
                      placeholder="例如：tenant_id, user_id"
                    >
                    <p class="text-[11px] text-gray-400">多个字段用逗号分隔。</p>
                  </div>
                </div>
              </div>
            </section>

            <!-- 字段定义区 -->
            <section class="space-y-3">
              <div class="flex flex-wrap items-center justify-between gap-2.5">
                <div class="flex items-center gap-2">
                  <span class="w-1.5 h-4 rounded-full bg-primary"></span>
                  <h3 class="text-sm font-bold text-gray-900">字段定义</h3>
                  <span class="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-gray-100 text-gray-600 tabular-nums">
                    {{ createColumnFilter.trim() ? `${filteredCreateColumns.length} / ${newTable.columns.length}` : newTable.columns.length }}
                  </span>
                </div>
                <div class="flex items-center gap-2">
                  <div v-if="newTable.columns.length > 5 || createColumnFilter.trim()" class="relative w-52 sm:w-64">
                    <svg class="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/></svg>
                    <input
                      v-model="createColumnFilter"
                      type="text"
                      class="w-full h-8 pl-8 pr-7 text-xs bg-white border border-gray-200 rounded-lg focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                      placeholder="过滤字段..."
                    >
                    <button
                      v-if="createColumnFilter"
                      type="button"
                      class="absolute right-2 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 text-xs cursor-pointer"
                      @click="createColumnFilter = ''"
                    >&times;</button>
                  </div>
                  <button
                    type="button"
                    @click="addCreateColumn"
                    class="h-8 px-3 text-xs bg-primary/10 text-primary-dark rounded-lg border border-primary/20 hover:bg-primary/15 transition-colors inline-flex items-center gap-1 font-semibold whitespace-nowrap cursor-pointer"
                  >
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    添加字段
                  </button>
                </div>
              </div>

              <!-- 统一结构化字段表 -->
              <div class="rounded-xl border border-gray-200 bg-white overflow-hidden">
                <div class="hidden md:grid md:grid-cols-[32px_minmax(140px,1.25fr)_116px_minmax(130px,1.1fr)_minmax(190px,1.85fr)_68px] gap-2.5 items-center px-3.5 py-2.5 bg-gray-50/90 border-b border-gray-200 text-[11px] font-semibold text-gray-500">
                  <div class="text-center">#</div>
                  <div>物理字段名</div>
                  <div>数据类型</div>
                  <div>业务名称</div>
                  <div>字段描述</div>
                  <div class="text-right">操作</div>
                </div>

                <div v-if="filteredCreateColumns.length === 0" class="py-10 text-center text-xs text-gray-400">
                  {{ createColumnFilter.trim() ? '没有匹配当前筛选条件的字段' : '暂无字段，点击右上角「添加字段」开始定义' }}
                </div>

                <div v-else class="divide-y divide-gray-100">
                  <div
                    v-for="{ col, originalIndex } in filteredCreateColumns"
                    :key="originalIndex"
                    class="px-3.5 py-2.5 hover:bg-slate-50/70 transition-colors space-y-2"
                    @focusin="pinCreateColumnRow(originalIndex)"
                  >
                    <div class="grid grid-cols-1 md:grid-cols-[32px_minmax(140px,1.25fr)_116px_minmax(130px,1.1fr)_minmax(190px,1.85fr)_68px] gap-2.5 items-center">
                      <div class="hidden md:flex items-center justify-center">
                        <span
                          v-if="col.is_primary"
                          class="px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 text-[10px] font-bold leading-none"
                          title="主键字段"
                        >PK</span>
                        <span v-else class="text-[11px] font-mono text-gray-400 tabular-nums">{{ originalIndex + 1 }}</span>
                      </div>
                      <div>
                        <input
                          v-model="col.physical_name"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md px-2.5 text-xs font-mono text-gray-900 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                          placeholder="物理字段名"
                        >
                      </div>
                      <div>
                        <select
                          v-model="col.type"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md pl-2 pr-6 text-xs text-gray-700 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all cursor-pointer"
                        >
                          <option v-if="col.type && !['String', 'Int64', 'Float64', 'DateTime', 'Boolean', 'JSON'].includes(col.type)" :value="col.type">{{ col.type }}</option>
                          <option value="String">String</option>
                          <option value="Int64">Int64</option>
                          <option value="Float64">Float64</option>
                          <option value="DateTime">DateTime</option>
                          <option value="Boolean">Boolean</option>
                          <option value="JSON">JSON</option>
                        </select>
                      </div>
                      <div>
                        <input
                          v-model="col.term"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md px-2.5 text-xs text-gray-900 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                          placeholder="业务名"
                        >
                      </div>
                      <div>
                        <input
                          v-model="col.description"
                          class="w-full h-8 py-0 bg-white border border-gray-200 rounded-md px-2.5 text-xs text-gray-600 focus:border-primary focus:ring-2 focus:ring-primary/15 outline-none transition-all"
                          placeholder="字段业务含义、枚举或口径说明..."
                        >
                      </div>
                      <div class="flex justify-end items-center gap-1">
                        <button
                          type="button"
                          :disabled="!col.physical_name || !col.physical_name.trim()"
                          @click="openColumnAiRecommendation(col, newTable)"
                          class="w-7 h-7 inline-flex items-center justify-center text-primary hover:text-primary-dark hover:bg-primary/10 rounded-md transition-colors disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer"
                          :title="!col.physical_name || !col.physical_name.trim() ? '请先填写物理字段名' : 'AI 智能推荐语义（基于源表与数据采样）'"
                        >
                          <SparklesIcon class="w-4 h-4" />
                        </button>
                        <button
                          type="button"
                          @click="removeCreateColumn(originalIndex)"
                          class="w-7 h-7 inline-flex items-center justify-center text-gray-400 hover:text-red-600 hover:bg-red-50 rounded-md transition-colors cursor-pointer"
                          title="删除此字段"
                        >
                          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/></svg>
                        </button>
                      </div>
                    </div>

                    <!-- 辅助属性行：维度角色与下钻层级组（显式 py-0 覆盖全局 base padding，防止选项文字被上下裁切） -->
                    <div class="md:pl-[42px] flex flex-wrap items-center gap-x-3 gap-y-1.5">
                      <label class="inline-flex items-center gap-1.5 text-[11px] text-gray-500">
                        <span>维度角色</span>
                        <select
                          v-model="col.dimension_role"
                          class="h-7 min-w-[86px] py-0 pl-2 pr-6 rounded-md border border-gray-200 bg-gray-50/80 text-xs leading-none text-gray-700 focus:border-primary focus:bg-white outline-none cursor-pointer"
                        >
                          <option value="none">无</option>
                          <option value="time">时间</option>
                          <option value="geo">地理</option>
                          <option value="category">类目</option>
                          <option value="identifier">标识符</option>
                        </select>
                      </label>
                      <label
                        v-if="col.dimension_role && col.dimension_role !== 'none'"
                        class="inline-flex items-center gap-1.5 text-[11px] text-gray-500"
                      >
                        <span>层级组</span>
                        <input
                          v-model="col.hierarchy_group"
                          maxlength="100"
                          class="h-7 w-44 py-0 px-2 rounded-md border border-gray-200 bg-white text-xs text-gray-700 focus:border-primary outline-none"
                          placeholder="同组下钻链，如 region"
                        >
                      </label>
                      <label
                        v-if="col.dimension_role && col.dimension_role !== 'none' && col.hierarchy_group"
                        class="inline-flex items-center gap-1.5 text-[11px] text-gray-500"
                      >
                        <span>序号</span>
                        <input
                          v-model.number="col.hierarchy_order"
                          type="number"
                          min="1"
                          class="h-7 w-16 py-0 px-2 rounded-md border border-gray-200 bg-white text-xs text-gray-700 focus:border-primary outline-none tabular-nums"
                          placeholder="1"
                        >
                      </label>
                    </div>
                  </div>
                </div>
              </div>
            </section>
          </div>

          <!-- Footer -->
          <div class="px-6 py-3.5 border-t border-gray-100 bg-gray-50/80 flex flex-wrap items-center justify-between gap-3 shrink-0">
            <p class="text-xs text-gray-400">
              共 <b class="text-gray-600 tabular-nums">{{ newTable.columns.length }}</b> 个字段 · 填写物理表名后也可点击 ✦ 辅助补全字段语义
            </p>
            <div class="flex items-center gap-2.5">
              <button
                type="button"
                :disabled="tableSaving"
                @click="showCreateTableModal = false"
                class="h-9 px-4 bg-white border border-gray-200 rounded-lg text-xs font-medium text-gray-700 hover:bg-gray-100 transition-colors disabled:opacity-50 cursor-pointer"
              >
                取消
              </button>
              <button
                type="button"
                :disabled="tableSaving"
                @click="handleCreateTable"
                class="h-9 px-5 bg-primary hover:bg-primary-dark text-white rounded-lg text-xs font-semibold shadow-sm shadow-primary/25 transition-all inline-flex items-center gap-1.5 disabled:opacity-60 cursor-pointer"
              >
                <svg v-if="tableSaving" class="w-3.5 h-3.5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path></svg>
                <svg v-else class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
                {{ tableSaving ? '创建中...' : '立即创建' }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Smart Import Wizard -->
    <SmartImportWizard 
      :show="showImportModal" 
      :dataset-id="datasetId"
      :dataset-display-name="dataset?.display_name"
      :dataset-physical-name="dataset?.name"
      :dataset-data-source="dataset?.data_source"
      :imported-table-names="tables.map((t) => t.physical_name)"
      @close="showImportModal = false"
      @saved="fetchDatasetInfo"
    />

    <SmartMetricModal
      :show="showMetricModal"
      :dataset-id="datasetId"
      :tables="tables"
      :initial-selected-tables="metricModalInitialTables"
      @close="showMetricModal = false"
      @saved="handleSmartMetricsSaved"
    />

    <!-- YAML Modal -->
    <Teleport to="body">
      <div v-if="showYamlModal" class="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" @click.self="showYamlModal = false">
        <div class="bg-white rounded-xl shadow-2xl w-full max-w-4xl overflow-hidden flex flex-col max-h-[85vh] border border-gray-100">
          <div class="p-6 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
            <div class="flex items-center gap-3">
               <div class="w-10 h-10 rounded-lg bg-primary/5 flex items-center justify-center border border-primary/10">
                  <svg class="w-6 h-6 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4"/></svg>
               </div>
               <div>
                 <h2 class="text-xl font-bold text-gray-900">AI 元数据预览 (YAML)</h2>
                 <p class="text-xs text-gray-400 font-medium">这是 Agent 在对话时实际获取到的语义上下文</p>
               </div>
            </div>
            <button @click="showYamlModal = false" class="text-gray-400 hover:text-gray-600 transition-colors">
              <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <div class="flex-1 overflow-auto bg-slate-900 p-0">
            <pre class="p-6 text-sm font-mono text-primary leading-relaxed">{{ yamlContent }}</pre>
          </div>
          <div class="p-4 border-t border-gray-100 bg-gray-50 flex justify-end gap-3">
             <button @click="exportMarkdown" class="px-4 py-2 bg-primary text-white rounded-lg text-sm font-bold hover:bg-primary-dark flex items-center gap-2 transition-all shadow-sm shadow-primary/30">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
                导出为 Markdown
             </button>
             <button @click="copyYaml" class="px-4 py-2 bg-white border border-gray-200 rounded-lg text-sm font-bold text-gray-700 hover:bg-gray-100 flex items-center gap-2 transition-all">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"/></svg>
                复制内容
             </button>
             <button @click="showYamlModal = false" class="px-4 py-2 bg-white border border-gray-200 rounded-lg text-sm font-bold text-gray-700 hover:bg-gray-100">关闭预览</button>
          </div>
        </div>
      </div>
    </Teleport>
    <!-- Batch Delete Tables Modal -->
    <Teleport to="body">
      <div v-if="showBatchDeleteTableModal" class="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" @click.self="!batchDeletingTables && (showBatchDeleteTableModal = false)">
         <div class="bg-white rounded-xl shadow-2xl w-full max-w-lg max-h-[calc(var(--app-height,100dvh)-2rem)] overflow-y-auto border border-gray-100 transform transition-all animate-fade-in-up">
            <div class="p-6 text-center">
               <div class="w-16 h-16 bg-red-50 rounded-full flex items-center justify-center mx-auto mb-4 border border-red-100">
                  <svg class="w-8 h-8 text-red-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
               </div>
               <h3 class="text-lg font-bold text-gray-900 mb-2">确认批量删除数据表?</h3>
               <p class="text-sm text-gray-500 mb-4">
                 您确定要删除已选中的 <b class="text-red-600 font-mono">{{ selectedTableNames.length }}</b> 张数据表吗？<br>此操作不可恢复，关联的字段与关系定义也将同步删除。
               </p>
               <div class="max-h-36 overflow-y-auto bg-gray-50 rounded-lg p-2.5 mb-6 text-left border border-gray-100">
                  <div v-for="name in selectedTableNames" :key="name" class="text-xs font-mono text-gray-600 py-0.5 truncate">
                     • {{ name }}
                  </div>
               </div>
               <div class="flex gap-3 justify-center">
                  <button @click="showBatchDeleteTableModal = false" :disabled="batchDeletingTables" class="px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50 bg-white">取消</button>
                  <button @click="confirmBatchDeleteTables" :disabled="batchDeletingTables" class="px-5 py-2 bg-red-600 hover:bg-red-700 text-white rounded-lg text-sm font-medium shadow-md transition-colors shadow-red-500/30 disabled:opacity-50 flex items-center gap-2">
                     <svg v-if="batchDeletingTables" class="animate-spin h-3.5 w-3.5" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
                     <span>{{ batchDeletingTables ? '正在删除...' : '确认批量删除' }}</span>
                  </button>
               </div>
            </div>
         </div>
      </div>
    </Teleport>
    <!-- Delete Modal -->
    <Teleport to="body">
      <div v-if="deleteTableId" class="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" @click.self="!deletingTable && (deleteTableId = null)">
         <div class="bg-white rounded-xl shadow-2xl w-full max-w-lg max-h-[calc(var(--app-height,100dvh)-2rem)] overflow-y-auto border border-gray-100 transform transition-all animate-fade-in-up">
            <div class="p-6 text-center">
               <div class="w-16 h-16 bg-red-50 rounded-full flex items-center justify-center mx-auto mb-4 border border-red-100">
                  <svg class="w-8 h-8 text-red-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
               </div>
               <h3 class="text-lg font-bold text-gray-900 mb-2">确认删除表结构?</h3>
               <p class="text-sm text-gray-500 mb-6">
                 您确定要删除表 <b>{{ deleteTableId }}</b> 吗？<br>此操作不可恢复。
               </p>
               <div class="flex gap-3 justify-center">
                  <button @click="!deletingTable && (deleteTableId = null)" :disabled="deletingTable" class="px-4 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50 bg-white disabled:opacity-50">取消</button>
                  <button @click="confirmDeleteTable" :disabled="deletingTable" class="px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-lg text-sm font-medium shadow-md transition-colors shadow-red-500/30 disabled:opacity-50">
                     {{ deletingTable ? '删除中...' : '确认删除' }}
                  </button>
               </div>
            </div>
         </div>
      </div>
    </Teleport>
    <!-- Dataset Description Modal -->
    <Teleport to="body">
      <div v-if="showFullDescription" class="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" @click.self="showFullDescription = false">
         <div class="bg-white rounded-2xl shadow-2xl w-full max-w-2xl overflow-hidden flex flex-col border border-gray-100 animate-fade-in-up">
            <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
               <h3 class="text-lg font-bold text-gray-900 flex items-center gap-2">
                  <svg class="w-5 h-5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
                  数据集描述详情
               </h3>
               <button @click="showFullDescription = false" class="p-2 hover:bg-white rounded-full transition-colors group">
                  <svg class="w-5 h-5 text-gray-400 group-hover:text-gray-600" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg>
               </button>
            </div>
            <div class="p-8 overflow-y-auto max-h-[60vh]">
               <div class="bg-primary/5 p-6 rounded-xl border border-primary/5">
                  <p class="text-gray-700 text-base leading-relaxed whitespace-pre-wrap select-text">{{ dataset?.description }}</p>
               </div>
            </div>
            <div class="px-6 py-4 bg-gray-50 border-t border-gray-100 flex justify-end">
               <button @click="showFullDescription = false" class="px-6 py-2 bg-slate-900 text-white rounded-lg hover:bg-black font-bold text-sm shadow-lg transition-all">
                  关闭
               </button>
            </div>
         </div>
      </div>
    </Teleport>

    <!-- AI Enhance Dataset Modal -->
    <Teleport to="body">
      <div v-if="showAiEnhanceModal" class="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" @click.self="!savingAiEnhance && (showAiEnhanceModal = false)">
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-2xl overflow-hidden flex flex-col border border-gray-100 animate-fade-in-up">
          <!-- Header -->
          <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gradient-to-r from-primary/5 to-primary/5">
            <h3 class="text-base font-bold text-gray-900 flex items-center gap-2">
              <span class="p-1.5 bg-primary/10 text-primary-dark rounded-lg">
                <SparklesIcon class="w-4 h-4" />
              </span>
              AI 智能生成数据集描述与标签
            </h3>
            <button @click="!savingAiEnhance && (showAiEnhanceModal = false)" :disabled="savingAiEnhance" class="p-1.5 hover:bg-white rounded-lg transition-colors text-gray-400 hover:text-gray-600 disabled:opacity-40 disabled:cursor-not-allowed">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg>
            </button>
          </div>

          <!-- Body -->
          <div class="p-6 space-y-4 max-h-[70vh] overflow-y-auto">
            <div class="bg-primary/5 p-3.5 rounded-xl border border-primary/10 text-xs text-primary-dark flex items-start gap-2 leading-relaxed">
              <svg class="w-4 h-4 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
              <span>已基于当前数据集所包含的数据表、字段画像及业务指标深度提炼生成。您可以在下方直接编辑微调，确认无误后点击保存。</span>
            </div>

            <div>
              <label class="block text-xs font-bold text-gray-700 mb-1.5">数据集业务描述</label>
              <textarea 
                v-model="aiGeneratedDesc" 
                rows="4" 
                class="w-full border border-gray-300 rounded-xl p-3 text-sm focus:outline-none focus:ring-2 focus:ring-primary focus:border-primary leading-relaxed transition-all"
                placeholder="请输入或微调数据集描述..."
              ></textarea>
            </div>

            <div>
              <label class="block text-xs font-bold text-gray-700 mb-1.5">业务标签 (Tags)</label>
              <div class="flex gap-2 mb-2">
                <input 
                  v-model="aiTagInput" 
                  @keyup.enter="addAiTag" 
                  type="text" 
                  class="flex-1 border border-gray-300 rounded-lg px-3 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-primary focus:border-primary" 
                  placeholder="输入标签并按回车添加..."
                >
                <button 
                  type="button" 
                  @click="addAiTag"
                  class="px-3 py-1.5 bg-gray-100 hover:bg-gray-200 text-gray-700 text-xs rounded-lg font-medium transition-colors"
                >
                  添加
                </button>
              </div>
              <div class="flex flex-wrap gap-1.5 min-h-[32px] p-2 bg-gray-50 rounded-xl border border-gray-100">
                <span 
                  v-for="(tag, i) in aiGeneratedTags" 
                  :key="i" 
                  class="px-2.5 py-1 bg-primary/5 text-primary-dark text-xs rounded-lg flex items-center gap-1.5 border border-primary/10 font-medium"
                >
                  # {{ tag }}
                  <button @click="removeAiTag(i)" class="text-primary hover:text-red-500 transition-colors font-bold">&times;</button>
                </span>
                <span v-if="aiGeneratedTags.length === 0" class="text-xs text-gray-400 py-0.5">暂无标签</span>
              </div>
            </div>
          </div>

          <!-- Footer -->
          <div class="px-6 py-4 bg-gray-50 border-t border-gray-100 flex justify-end gap-3">
            <button 
              @click="showAiEnhanceModal = false" 
              :disabled="savingAiEnhance"
              class="px-4 py-2 border border-gray-300 rounded-lg text-sm bg-white hover:bg-gray-50 text-gray-700 font-medium transition-colors"
            >
              取消
            </button>
            <button 
              @click="saveAiEnhance" 
              :disabled="savingAiEnhance"
              class="px-5 py-2 bg-primary hover:bg-primary-dark text-white rounded-lg text-sm font-bold shadow-md shadow-primary/30 transition-all flex items-center gap-2 disabled:opacity-50"
            >
              <svg v-if="savingAiEnhance" class="animate-spin h-4 w-4" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
              <span>{{ savingAiEnhance ? '正在保存...' : '应用并保存' }}</span>
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- AI 补全描述确认框（复用通用 ConfirmModal 组件） -->
    <ConfirmModal
      v-if="showAiConfirmModal"
      title="确认 AI 补全描述？"
      message="将基于当前数据集的数据表、字段与指标，智能生成并润色业务描述与标签。若当前已有描述或标签，可能会被 AI 生成结果覆盖。确认后开始生成？"
      confirm-text="开始生成"
      cancel-text="取消"
      type="primary"
      @confirm="handleAiEnhance"
      @cancel="showAiConfirmModal = false"
    />

    <!-- 当前元数据同步实时日志（Teleport 到 body，避免被外层 space-y-3 加上 margin-top 导致顶部露出缝隙；z-[55] 高于顶栏 z-[35] 但低于漂移抽屉 z-60 与业务弹窗 z-[100]） -->
    <Teleport to="body">
      <Transition name="sync-log-drawer">
        <aside
          v-if="syncLogOpen"
          class="fixed inset-y-0 right-0 z-[55] m-0 w-full max-w-md bg-white shadow-2xl border-l border-gray-200 flex flex-col"
          aria-label="元数据同步日志"
        >
          <div class="px-5 py-4 border-b border-gray-100 flex items-start justify-between">
            <div>
              <h3 class="text-base font-bold text-gray-900">同步日志</h3>
              <p class="mt-1 text-xs text-gray-500 truncate max-w-[280px]">{{ dataset?.display_name || dataset?.name }}</p>
            </div>
            <button class="text-gray-400 hover:text-gray-700 text-xl leading-none" aria-label="关闭同步日志" @click="closeSyncLog">&times;</button>
          </div>
          <div class="px-5 py-4 border-b border-gray-100 space-y-3">
            <div class="flex items-center justify-between text-xs">
              <span class="text-gray-500">状态</span>
              <span :class="syncLogStatus === 'completed' ? 'text-emerald-600' : syncLogStatus === 'failed' ? 'text-red-600' : syncLogStatus === 'disconnected' ? 'text-amber-600' : 'text-primary'" class="font-semibold">
                {{ syncLogStatus === 'completed' ? '已完成' : syncLogStatus === 'failed' ? '失败' : syncLogStatus === 'disconnected' ? '连接中断' : '同步中' }}
              </span>
            </div>
            <div class="flex items-center justify-between text-xs">
              <span class="text-gray-500">当前阶段</span>
              <span class="text-gray-800 font-medium">{{ syncLogStage }}</span>
            </div>
            <div class="h-2 rounded-full bg-gray-100 overflow-hidden">
              <div class="h-full bg-primary transition-all duration-300" :style="{ width: `${syncLogProgress ?? 0}%` }"></div>
            </div>
            <div class="flex justify-between text-[11px] text-gray-400">
              <span>{{ syncLogMessage }}</span>
              <span>{{ syncLogElapsedMs }} ms</span>
            </div>
          </div>
          <div class="flex-1 overflow-y-auto px-5 py-4 space-y-3">
            <div v-for="(entry, index) in syncLogEntries" :key="`${entry.stage}-${index}`" class="relative pl-4 border-l-2" :class="entry.event === 'failed' ? 'border-red-300' : entry.event === 'completed' ? 'border-emerald-300' : 'border-primary/20'">
              <div class="text-xs font-medium text-gray-800">{{ entry.message }}</div>
              <div class="mt-1 text-[11px] text-gray-400 flex justify-between gap-2">
                <span>{{ entry.stage }}</span><span>{{ entry.elapsed_ms ?? 0 }} ms</span>
              </div>
              <div v-if="entry.error_detail" class="mt-1 text-[11px] text-red-600 break-words">{{ entry.error_detail }}</div>
            </div>
            <p v-if="syncLogEntries.length === 0" class="text-xs text-gray-400">正在等待同步日志...</p>
          </div>
          <div class="px-5 py-3 border-t border-gray-100 text-[11px] text-gray-400">
            关闭窗口不会取消后台同步任务
          </div>
        </aside>
      </Transition>
    </Teleport>

    <!-- Schema 漂移异常待处理抽屉 -->
    <MetadataDriftAlertsDrawer
      :show="showDriftDrawer"
      :visible="showDriftDrawer"
      :dataset="dataset"
      @close="showDriftDrawer = false"
      @resolved="handleDriftResolved"
    />

    <!-- AI 字段语义推荐模态框 (Teleport 到 body 并设置最高 z-index，保证绝对置顶于编辑表弹窗之上) -->
    <Teleport to="body">
      <div
        v-if="showColumnAiModal"
        class="fixed inset-0 z-[100] flex items-center justify-center bg-black/60 backdrop-blur-xs p-4 animate-fade-in"
        style="z-index: 9999;"
        @click.self="!columnAiSaving && closeColumnAiModal()"
      >
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-xl overflow-hidden flex flex-col max-h-[90vh] border border-gray-100 animate-fade-in-up">
          <!-- Header -->
          <div class="p-5 border-b border-gray-200 flex justify-between items-center bg-gray-50/70">
            <div class="flex items-center gap-3">
              <div class="w-9 h-9 rounded-lg bg-primary/10 text-primary flex items-center justify-center">
                <SparklesIcon class="w-5 h-5" />
              </div>
              <div>
                <h3 class="text-base font-semibold text-gray-900 flex items-center gap-2">
                  AI 字段语义推荐
                  <span v-if="columnAiTargetCol?.physical_name" class="font-mono text-xs font-medium px-2 py-0.5 rounded bg-primary/10 text-primary border border-primary/20">
                    {{ columnAiTargetCol.physical_name }}
                  </span>
                </h3>
                <p class="text-xs text-gray-500">基于物理源表结构、原生注释与数据采样智能推断业务语义</p>
              </div>
            </div>
            <button
              type="button"
              :disabled="columnAiSaving"
              @click="closeColumnAiModal"
              class="text-gray-400 hover:text-gray-600 transition-colors p-1 rounded-lg hover:bg-gray-100 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>

          <!-- Content -->
          <div class="p-6 space-y-4 overflow-y-auto">
            <!-- 正在分析状态 -->
            <div v-if="columnAiLoading" class="py-12 text-center space-y-3">
              <div class="mx-auto h-8 w-8 rounded-full border-2 border-gray-200 border-t-primary animate-spin"></div>
              <div class="text-sm font-semibold text-gray-800">正在分析源表并采样数据...</div>
              <div class="text-xs text-gray-400 max-w-xs mx-auto leading-relaxed">
                正在直连数据源获取字段原生注释、提取前 3 条真实采样数据，并结合同表上下文推断业务语义
              </div>
            </div>

            <!-- 请求失败状态 -->
            <div v-else-if="columnAiError" class="py-4">
              <div class="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-sm flex items-start gap-3">
                <span class="text-xl shrink-0"><ExclamationTriangleIcon class="h-5 w-5" aria-hidden="true" /></span>
                <div class="space-y-1">
                  <div class="font-bold">获取 AI 语义推荐失败</div>
                  <div class="text-xs text-rose-700 leading-relaxed">{{ columnAiError }}</div>
                </div>
              </div>
            </div>

            <!-- 物理字段不存在或失败 -->
            <div v-else-if="columnAiResult && !columnAiResult.physical_exists" class="py-4 space-y-3">
              <div class="p-4 rounded-xl bg-amber-50 border border-amber-200 text-amber-800 text-sm flex items-start gap-3">
                <span class="text-xl shrink-0"><ExclamationTriangleIcon class="h-5 w-5" aria-hidden="true" /></span>
                <div class="space-y-1">
                  <div class="font-bold">源表中不存在此字段，无法推荐语义</div>
                  <div class="text-xs text-amber-700 leading-relaxed">
                    {{ columnAiResult.error_message || '物理数据库源表中未检测到该表或该字段。请核实物理表名与物理字段名拼写是否正确。' }}
                  </div>
                </div>
              </div>
              <div class="p-3.5 rounded-xl bg-gray-50 border border-gray-100 text-xs text-gray-500 space-y-1">
                <div>• 提示：AI 语义推荐需要直连真实物理数据源进行数据采样与注释读取。</div>
                <div>• 如果这是您计划后续在数据库中新增的字段，可直接在表单中手动输入业务名称与描述。</div>
              </div>
            </div>

            <!-- 分析成功且物理字段存在 -->
            <div v-else-if="columnAiResult && columnAiResult.physical_exists" class="space-y-4">
              <!-- 物理源定义与采样卡片 -->
              <div class="p-3.5 rounded-xl bg-slate-50 border border-slate-200 text-xs space-y-2">
                <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-slate-600">
                  <span>数据集: <strong class="text-slate-800">{{ columnAiResult.dataset_name || dataset?.name || '-' }}</strong></span>
                  <span>源表: <strong class="text-slate-800 font-mono">{{ columnAiResult.table_name }}</strong></span>
                  <span>物理类型: <strong class="text-slate-800 font-mono">{{ columnAiResult.physical_type || '-' }}</strong></span>
                </div>
                <div v-if="columnAiResult.comment" class="text-slate-600 flex items-start gap-1">
                  <span class="shrink-0">物理库注释:</span>
                  <span class="text-slate-800 font-medium">{{ columnAiResult.comment }}</span>
                </div>
                <div v-if="columnAiResult.sample_values && columnAiResult.sample_values.length > 0" class="text-slate-600">
                  <div class="flex items-center gap-1 mb-1">
                    <span>真实数据采样 (前 3 条):</span>
                    <span class="text-slate-400">（辅助理解业务口径）</span>
                  </div>
                  <div class="flex flex-wrap gap-1.5">
                    <span
                      v-for="(val, vIdx) in columnAiResult.sample_values.slice(0, 3)"
                      :key="vIdx"
                      class="px-2 py-0.5 rounded bg-white border border-slate-200 font-mono text-slate-700 text-[11px] shadow-2xs"
                    >
                      {{ String(val) }}
                    </span>
                  </div>
                </div>
                <div v-if="columnAiResult.sibling_terms && columnAiResult.sibling_terms.length > 0" class="text-slate-600">
                  <span>同表兄弟字段参考:</span>
                  <span class="text-slate-800 ml-1">{{ columnAiResult.sibling_terms.slice(0, 5).join('、') }}</span>
                </div>
              </div>

              <!-- 可编辑推荐结果表单 -->
              <div class="space-y-3">
                <div>
                  <label class="block text-xs font-bold text-gray-700 mb-1">
                    建议业务名称 (Term) <span class="text-rose-500">*</span>
                  </label>
                  <input
                    v-model="columnAiTerm"
                    type="text"
                    class="w-full bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
                    placeholder="例如：员工年龄"
                  />
                </div>
                <div>
                  <label class="block text-xs font-bold text-gray-700 mb-1">
                    建议业务描述 (Description) <span class="text-rose-500">*</span>
                  </label>
                  <textarea
                    v-model="columnAiDesc"
                    rows="3"
                    class="w-full bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none leading-relaxed"
                    placeholder="说明该字段存储什么、代表什么业务含义、口径..."
                  ></textarea>
                </div>
                <div>
                  <label class="block text-xs font-medium text-gray-600 mb-1">
                    同义词 / 别名（可选，便于检索，逗号分隔）
                  </label>
                  <input
                    v-model="columnAiSynonymsInput"
                    type="text"
                    class="w-full bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
                    placeholder="如：age, 周岁, 实际年龄"
                  />
                </div>
              </div>
            </div>
          </div>

          <!-- Footer -->
          <div class="p-4 border-t border-gray-100 bg-gray-50 flex items-center justify-between">
            <div class="text-xs text-gray-400">
              <span v-if="columnAiResult?.physical_exists && columnAiResult.llm_succeeded" class="text-emerald-600 font-medium">
                ✓ AI 语义分析完成，支持微调后回填
              </span>
            </div>
            <div class="flex items-center gap-2">
              <button
                type="button"
                :disabled="columnAiSaving"
                @click="closeColumnAiModal"
                class="px-4 py-2 bg-white border border-gray-200 rounded-xl text-xs font-medium text-gray-700 hover:bg-gray-100 transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
              >
                {{ columnAiResult && !columnAiResult.physical_exists ? '关闭' : '取消' }}
              </button>
              <button
                v-if="columnAiResult?.physical_exists"
                :disabled="!columnAiTerm.trim() || columnAiSaving"
                @click="applyColumnAiRecommendation"
                class="px-4 py-2 bg-primary hover:bg-primary-dark text-white rounded-xl text-xs font-bold shadow-md shadow-primary/30 transition-all flex items-center gap-1.5 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
              >
                <SparklesIcon class="w-3.5 h-3.5" />
                {{ columnAiSaving ? '保存中...' : (columnAiDirectSave ? '应用并保存' : '应用到表单') }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>

.animate-pulse-slow {
  animation: pulse-slow 4s cubic-bezier(0.4, 0, 0.6, 1) infinite;
}
@keyframes pulse-slow {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.85; }
}

.sync-log-drawer-enter-active,
.sync-log-drawer-leave-active {
  transition: transform 0.2s ease, opacity 0.2s ease;
}
.sync-log-drawer-enter-from,
.sync-log-drawer-leave-to {
  transform: translateX(100%);
  opacity: 0;
}
</style>
