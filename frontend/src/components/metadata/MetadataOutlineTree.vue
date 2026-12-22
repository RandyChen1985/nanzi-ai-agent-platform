<script setup lang="ts">
import { ref, computed, watch, nextTick } from 'vue'
import type { Table, Metric, Relationship } from '../../api/metadata'
import {
  CircleStackIcon,
  TableCellsIcon,
  ChartBarIcon,
  ShareIcon,
  ShieldCheckIcon,
  ClockIcon,
  SparklesIcon,
  PlusIcon,
  MagnifyingGlassIcon,
  KeyIcon,
  PencilSquareIcon,
  TrashIcon,
  PresentationChartLineIcon,
  HeartIcon,
} from '@heroicons/vue/24/outline'

export type OutlineSelectionKind =
  | 'dataset'
  | 'tables'
  | 'table'
  | 'field'
  | 'metrics'
  | 'metric'
  | 'relationships'
  | 'relationship'
  | 'permissions'
  | 'quality'
  | 'visualization'
  | 'changelog'

export interface OutlineSelection {
  kind: OutlineSelectionKind
  table?: string
  field?: string
  metricId?: number
  metricName?: string
  relationshipId?: number
}

const props = defineProps<{
  datasetName: string
  tables: Table[]
  metrics: Metric[]
  relationships: Relationship[]
  metricCount: number
  relationshipCount: number
  permissionCount: number
  driftCount: number
  selection: OutlineSelection
  canEditTable: boolean
  canDeleteTable: boolean
  canEdit: boolean
  loading?: boolean
}>()

const emit = defineEmits<{
  (e: 'select', sel: OutlineSelection): void
  (e: 'create-table'): void
  (e: 'edit-table', table: Table): void
  (e: 'delete-table', tableName: string): void
  (e: 'smart-metric', tableName?: string): void
}>()

const FIELD_TRUNCATE_LIMIT = 20
const LIST_TRUNCATE_LIMIT = 15
const treeQuery = ref('')
const openSections = ref<Record<string, boolean>>({
  tables: true,
  metrics: true,
  relationships: true,
  governance: true,
})
const expandedTable = ref<string>(props.tables[0]?.physical_name || '')
const userToggledTable = ref(false)
const searchExpandedOverrides = ref<Record<string, boolean>>({})
const expandedAllFields = ref<Record<string, boolean>>({})
const showAllMetrics = ref(false)
const showAllRels = ref(false)

watch(
  () => props.tables,
  (list) => {
    const first = list[0]
    if (!userToggledTable.value && !expandedTable.value && first) {
      expandedTable.value = first.physical_name
    }
  },
  { immediate: true },
)

watch(
  () => treeQuery.value,
  () => {
    searchExpandedOverrides.value = {}
  },
)

const q = computed(() => treeQuery.value.trim().toLowerCase())

type OutlineSectionKey = 'tables' | 'metrics' | 'relationships' | 'governance'
const toggleSection = (key: OutlineSectionKey) => {
  if (q.value) return
  openSections.value[key] = !openSections.value[key]
}

const hitText = (...vals: Array<string | null | undefined>) => {
  if (!q.value) return true
  return vals.some((v) => String(v || '').toLowerCase().includes(q.value))
}

const filteredTables = computed(() => {
  if (!q.value) return props.tables
  return props.tables.filter(
    (t) =>
      hitText(t.physical_name, t.term, t.description) ||
      (t.columns || []).some((c) => hitText(c.physical_name, c.term, c.description)),
  )
})

const filteredMetrics = computed(() => {
  if (!q.value) return props.metrics
  return props.metrics.filter((m) =>
    hitText(m.display_name, m.name, m.calculation_logic, m.description, (m.tags || []).join(' ')),
  )
})

const visibleMetrics = computed(() => {
  if (q.value || showAllMetrics.value || filteredMetrics.value.length <= LIST_TRUNCATE_LIMIT) {
    return filteredMetrics.value
  }
  return filteredMetrics.value.slice(0, LIST_TRUNCATE_LIMIT)
})

const formatRelLabel = (r: Relationship) => {
  const src = r.source_table_name || `#${r.source_table_id}`
  const dst = r.target_table_name || `#${r.target_table_id}`
  return `${src} → ${dst}`
}

const filteredRelationships = computed(() => {
  if (!q.value) return props.relationships
  return props.relationships.filter((r) =>
    hitText(r.source_table_name, r.target_table_name, r.join_condition, r.join_type, r.description),
  )
})

const visibleRelationships = computed(() => {
  if (q.value || showAllRels.value || filteredRelationships.value.length <= LIST_TRUNCATE_LIMIT) {
    return filteredRelationships.value
  }
  return filteredRelationships.value.slice(0, LIST_TRUNCATE_LIMIT)
})

const getVisibleColumns = (table: Table) => {
  const cols = table.columns || []
  if (q.value) {
    const matched = cols.filter((c) => hitText(c.physical_name, c.term, c.description))
    // 若用户主动展开了命中表名的表，或字段直接命中，均展示匹配字段（表名命中且无字段命中时展示前 20 个字段）
    if (matched.length > 0) return matched
    return cols.slice(0, FIELD_TRUNCATE_LIMIT)
  }
  if (expandedAllFields.value[table.physical_name] || cols.length <= FIELD_TRUNCATE_LIMIT) {
    return cols
  }
  return cols.slice(0, FIELD_TRUNCATE_LIMIT)
}

const isTableExpanded = (table: Table) => {
  if (q.value) {
    if (table.physical_name in searchExpandedOverrides.value) {
      return searchExpandedOverrides.value[table.physical_name]
    }
    const colHits = (table.columns || []).some((c) => hitText(c.physical_name, c.term, c.description))
    return colHits && !hitText(table.physical_name, table.term)
  }
  return expandedTable.value === table.physical_name
}

const toggleTableNode = (tableName: string) => {
  if (q.value) {
    const t = props.tables.find((x) => x.physical_name === tableName)
    const cur = t ? isTableExpanded(t) : false
    searchExpandedOverrides.value[tableName] = !cur
    return
  }
  userToggledTable.value = true
  expandedTable.value = expandedTable.value === tableName ? '' : tableName
}

const selectTableNode = (table: Table) => {
  userToggledTable.value = true
  expandedTable.value = table.physical_name
  emit('select', { kind: 'table', table: table.physical_name })
}

const selectFieldNode = (tableName: string, fieldName: string) => {
  expandedTable.value = tableName
  emit('select', { kind: 'field', table: tableName, field: fieldName })
}

const govItems = computed(() => {
  const items: Array<{ kind: OutlineSelectionKind; label: string; kw: string; count?: number }> = [
    { kind: 'permissions', label: '权限管理', kw: '权限 角色 用户 行级 字段', count: props.canEdit ? props.permissionCount : undefined },
    { kind: 'quality', label: '巡检与质量', kw: '巡检 质量 漂移 治理 健康度', count: props.driftCount || undefined },
    { kind: 'visualization', label: '可视化 (ER 图谱)', kw: '可视化 ER 图谱 拓扑', count: undefined },
    { kind: 'changelog', label: '变更日志', kw: '变更 日志 审计 历史 diff', count: undefined },
  ]
  return items.filter((item) => hitText(item.label, item.kw))
})

const isSelected = (kind: OutlineSelectionKind, key?: string | number, field?: string) => {
  if (props.selection.kind !== kind) return false
  if (kind === 'table') return props.selection.table === key
  if (kind === 'field') return props.selection.table === key && props.selection.field === field
  if (kind === 'metric') return props.selection.metricName === key || props.selection.metricId === key
  if (kind === 'relationship') return props.selection.relationshipId === key
  return true
}

const isMetricSelected = (metric: Metric) => {
  if (props.selection.kind !== 'metric') return false
  if (props.selection.metricId != null && metric.id != null) {
    return props.selection.metricId === metric.id
  }
  return Boolean(props.selection.metricName) && props.selection.metricName === metric.name
}

const clearTreeQuery = () => {
  if (treeQuery.value.trim()) {
    treeQuery.value = ''
    searchExpandedOverrides.value = {}
  }
}

const syncExpandedForTable = (tableName?: string, fieldName?: string) => {
  if (tableName) {
    clearTreeQuery()
    openSections.value.tables = true
    userToggledTable.value = true
    expandedTable.value = tableName
    if (fieldName) {
      const targetTable = props.tables.find((t) => t.physical_name === tableName)
      const colIdx = (targetTable?.columns || []).findIndex((c) => c.physical_name === fieldName)
      if (colIdx >= FIELD_TRUNCATE_LIMIT) {
        expandedAllFields.value[tableName] = true
      }
    }
  }
}

const scrollRef = ref<HTMLElement | null>(null)

const scrollSelectedIntoView = async () => {
  await nextTick()
  const el = scrollRef.value?.querySelector<HTMLElement>('[data-outline-selected="true"]')
  el?.scrollIntoView({ block: 'nearest' })
}

// 选中项变化后自动展开对应分区并滚入树内可视区，避免长树/折叠分区中看不到高亮节点。
watch(
  () => [
    props.selection.kind,
    props.selection.table,
    props.selection.field,
    props.selection.metricId,
    props.selection.metricName,
    props.selection.relationshipId,
  ],
  () => {
    const kind = props.selection.kind
    if (kind === 'tables' || kind === 'table' || kind === 'field') {
      openSections.value.tables = true
    } else if (kind === 'metrics' || kind === 'metric') {
      openSections.value.metrics = true
      if (kind === 'metric') {
        const selectedIndex = props.metrics.findIndex((m) => isMetricSelected(m))
        if (selectedIndex >= LIST_TRUNCATE_LIMIT) showAllMetrics.value = true
      }
    } else if (kind === 'relationships' || kind === 'relationship') {
      openSections.value.relationships = true
      if (kind === 'relationship') {
        const selectedIndex = props.relationships.findIndex((r) => r.id === props.selection.relationshipId)
        if (selectedIndex >= LIST_TRUNCATE_LIMIT) showAllRels.value = true
      }
    } else if (kind === 'permissions' || kind === 'quality' || kind === 'visualization' || kind === 'changelog') {
      openSections.value.governance = true
    }
    void scrollSelectedIntoView()
  },
  { immediate: true },
)

defineExpose({ syncExpandedForTable, clearTreeQuery, scrollSelectedIntoView })
</script>

<template>
  <aside class="bg-white rounded-xl border border-gray-200 p-2.5 flex flex-col max-h-[60vh] lg:sticky lg:top-4 lg:max-h-[calc(100vh-140px)] overflow-hidden">
    <!-- 树内过滤 -->
    <div class="relative mb-2 shrink-0">
      <MagnifyingGlassIcon class="w-3.5 h-3.5 text-gray-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
      <input
        v-model="treeQuery"
        type="text"
        placeholder="过滤表、字段、指标、关系、治理..."
        class="w-full rounded-lg border border-gray-200 bg-gray-50 pl-8 pr-6 py-2 text-xs text-gray-800 placeholder-gray-400 focus:bg-white focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30 transition-all lg:py-1.5"
      />
      <button
        v-if="treeQuery"
        type="button"
        aria-label="清空过滤词"
        class="absolute right-2 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 text-xs"
        @click="treeQuery = ''"
      >
        ✕
      </button>
    </div>

    <div ref="scrollRef" class="flex-1 overflow-y-auto pr-0.5 space-y-1 text-xs select-none">
      <!-- 数据集根节点（概览） -->
      <button
        type="button"
        class="w-full flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-left transition-colors"
        :class="isSelected('dataset') ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-700 hover:bg-gray-50'"
        :data-outline-selected="isSelected('dataset') ? 'true' : undefined"
        :aria-current="isSelected('dataset') ? 'true' : undefined"
        @click="emit('select', { kind: 'dataset' })"
      >
        <CircleStackIcon class="w-3.5 h-3.5 shrink-0" :class="isSelected('dataset') ? 'text-primary' : 'text-gray-400'" />
        <span class="truncate">{{ datasetName || '数据集概览' }}</span>
        <span class="ml-auto text-[10px] text-gray-400 shrink-0">概览</span>
      </button>

      <!-- 分区 1：数据表（空表也常驻） -->
      <div v-if="!q || filteredTables.length > 0" class="pt-1">
        <div class="flex items-center gap-1.5 px-1.5 py-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 lg:py-1">
          <button
            type="button"
            class="flex min-w-0 flex-1 items-center gap-1 text-left hover:text-gray-600 transition-colors cursor-pointer"
            :aria-expanded="(q || openSections.tables) ? 'true' : 'false'"
            :disabled="Boolean(q)"
            @click="toggleSection('tables')"
          >
            <svg
              class="w-3 h-3 transition-transform shrink-0"
              :class="(q || openSections.tables) ? 'rotate-90' : ''"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
            </svg>
            <span>数据表</span>
            <span class="ml-auto text-[10px] font-semibold tabular-nums">{{ tables.length }}</span>
          </button>
          <button
            v-if="canEditTable"
            type="button"
            class="p-1 rounded hover:bg-primary/10 hover:text-primary transition-colors lg:p-0.5"
            title="新建数据表"
            @click.stop="emit('create-table')"
          >
            <PlusIcon class="w-3.5 h-3.5" />
          </button>
        </div>

        <div v-if="q || openSections.tables" class="ml-2 pl-1.5 border-l border-gray-100 space-y-0.5 mt-0.5">
          <button
            type="button"
            class="w-full flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-left transition-colors"
            :class="isSelected('tables') ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-600 hover:bg-gray-50'"
            :data-outline-selected="isSelected('tables') ? 'true' : undefined"
            :aria-current="isSelected('tables') ? 'true' : undefined"
            @click="emit('select', { kind: 'tables' })"
          >
            <TableCellsIcon class="w-3.5 h-3.5 shrink-0" :class="isSelected('tables') ? 'text-primary' : 'text-gray-400'" />
            <span class="truncate">管理全部数据表</span>
          </button>

          <div v-if="filteredTables.length === 0" class="px-2 py-1.5 text-[11px] text-gray-400">
            {{ loading ? '加载中...' : (tables.length === 0 ? '暂无数据表，点击 ＋ 或导入 DDL' : '无匹配数据表') }}
          </div>

          <div v-for="table in filteredTables" :key="table.physical_name">
            <div
              class="group relative flex items-center gap-1 px-1.5 py-1.5 rounded-lg transition-colors lg:py-1"
              :class="isSelected('table', table.physical_name) ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-700 hover:bg-gray-50'"
            >
              <button
                type="button"
                class="w-5 h-5 flex items-center justify-center rounded hover:bg-gray-200/70 text-gray-400 shrink-0 lg:w-4 lg:h-4"
                :aria-label="isTableExpanded(table) ? '收起字段列表' : '展开字段列表'"
                :aria-expanded="isTableExpanded(table) ? 'true' : 'false'"
                @click.stop="toggleTableNode(table.physical_name)"
              >
                <svg
                  class="w-3 h-3 transition-transform"
                  :class="isTableExpanded(table) ? 'rotate-90' : ''"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
                </svg>
              </button>
              <button
                type="button"
                class="flex flex-1 items-center gap-1 min-w-0 text-left cursor-pointer"
                :class="(canEditTable || canDeleteTable) ? 'lg:pr-[56px]' : ''"
                :data-outline-selected="isSelected('table', table.physical_name) ? 'true' : undefined"
                :aria-current="isSelected('table', table.physical_name) ? 'true' : undefined"
                @click="selectTableNode(table)"
              >
                <span class="font-mono text-[11.5px] truncate">{{ table.physical_name }}</span>
                <span v-if="table.term" class="text-[10.5px] text-gray-400 truncate max-w-[4.5rem]">{{ table.term }}</span>
                <span
                  class="ml-auto text-[10px] text-gray-400 tabular-nums shrink-0"
                  :class="(canEditTable || canDeleteTable) ? 'group-hover:hidden group-focus-within:hidden max-lg:hidden' : ''"
                >
                  {{ table.columns?.length || 0 }}
                </span>
              </button>
              <span
                v-if="canEditTable || canDeleteTable"
                class="ml-auto inline-flex items-center gap-0.5 shrink-0 lg:absolute lg:right-1.5 lg:top-1/2 lg:z-10 lg:-translate-y-1/2 lg:bg-inherit lg:opacity-0 lg:pointer-events-none lg:group-hover:pointer-events-auto lg:group-hover:opacity-100 lg:group-focus-within:pointer-events-auto lg:group-focus-within:opacity-100"
                @click.stop
              >
                <button
                  v-if="canEditTable"
                  type="button"
                  class="p-1 rounded text-gray-400 hover:text-primary hover:bg-white lg:p-0.5"
                  title="编辑表结构"
                  @click="emit('edit-table', table)"
                >
                  <PencilSquareIcon class="w-3 h-3" />
                </button>
                <button
                  v-if="canEditTable"
                  type="button"
                  class="p-1 rounded text-gray-400 hover:text-primary hover:bg-white lg:p-0.5"
                  title="为此表智能发现指标"
                  @click="emit('smart-metric', table.physical_name)"
                >
                  <SparklesIcon class="w-3 h-3" />
                </button>
                <button
                  v-if="canDeleteTable"
                  type="button"
                  class="p-1 rounded text-gray-400 hover:text-red-500 hover:bg-white lg:p-0.5"
                  title="删除表"
                  @click="emit('delete-table', table.physical_name)"
                >
                  <TrashIcon class="w-3 h-3" />
                </button>
              </span>
            </div>

            <!-- 字段子节点 -->
            <div v-if="isTableExpanded(table)" class="ml-3.5 pl-1.5 border-l border-gray-100 space-y-0.5 my-0.5">
              <button
                v-for="col in getVisibleColumns(table)"
                :key="col.physical_name"
                type="button"
                class="w-full flex items-center gap-1.5 px-1.5 py-1 rounded-md text-left transition-colors"
                :class="isSelected('field', table.physical_name, col.physical_name) ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-600 hover:bg-gray-50'"
                :data-outline-selected="isSelected('field', table.physical_name, col.physical_name) ? 'true' : undefined"
                :aria-current="isSelected('field', table.physical_name, col.physical_name) ? 'true' : undefined"
                @click="selectFieldNode(table.physical_name, col.physical_name)"
              >
                <KeyIcon v-if="col.is_primary" class="w-3 h-3 text-amber-500 shrink-0" title="主键" />
                <span v-else class="w-1.5 h-1.5 rounded-full bg-gray-300 shrink-0 ml-0.5 mr-0.5" />
                <span class="font-mono text-[11px] truncate">{{ col.physical_name }}</span>
                <span v-if="col.term" class="text-[10px] text-gray-400 truncate ml-auto max-w-[5rem]">{{ col.term }}</span>
              </button>
              <button
                v-if="!q && !expandedAllFields[table.physical_name] && (table.columns?.length || 0) > FIELD_TRUNCATE_LIMIT"
                type="button"
                class="w-full text-left px-2 py-1 text-[10.5px] text-primary hover:bg-primary/5 rounded-md transition-colors"
                @click="expandedAllFields[table.physical_name] = true"
              >
                … 展开其余 {{ table.columns.length - FIELD_TRUNCATE_LIMIT }} 个字段
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- 分区 2：业务指标（常驻，支持展开单指标节点） -->
      <div v-if="!q || filteredMetrics.length > 0" class="pt-1.5">
        <div class="flex items-center gap-1.5 px-1.5 py-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 lg:py-1">
          <button
            type="button"
            class="flex min-w-0 flex-1 items-center gap-1 text-left hover:text-gray-600 transition-colors cursor-pointer"
            :aria-expanded="(q || openSections.metrics) ? 'true' : 'false'"
            :disabled="Boolean(q)"
            @click="toggleSection('metrics')"
          >
            <svg
              class="w-3 h-3 transition-transform shrink-0"
              :class="(q || openSections.metrics) ? 'rotate-90' : ''"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
            </svg>
            <span>业务指标</span>
            <span class="ml-auto text-[10px] font-semibold tabular-nums">{{ metricCount }}</span>
          </button>
          <button
            v-if="canEdit"
            type="button"
            class="p-1 rounded hover:bg-primary/10 hover:text-primary transition-colors lg:p-0.5"
            title="智能发现指标"
            @click.stop="emit('smart-metric')"
          >
            <SparklesIcon class="w-3.5 h-3.5" />
          </button>
          <button
            v-if="canEdit"
            type="button"
            class="p-1 rounded hover:bg-primary/10 hover:text-primary transition-colors lg:p-0.5"
            title="管理/新建指标"
            @click.stop="emit('select', { kind: 'metrics' })"
          >
            <PlusIcon class="w-3.5 h-3.5" />
          </button>
        </div>

        <div v-if="q || openSections.metrics" class="ml-2 pl-1.5 border-l border-gray-100 space-y-0.5 mt-0.5">
          <button
            type="button"
            class="w-full flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-left transition-colors"
            :class="isSelected('metrics') ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-600 hover:bg-gray-50'"
            :data-outline-selected="isSelected('metrics') ? 'true' : undefined"
            :aria-current="isSelected('metrics') ? 'true' : undefined"
            @click="emit('select', { kind: 'metrics' })"
          >
            <ChartBarIcon class="w-3.5 h-3.5 shrink-0" :class="isSelected('metrics') ? 'text-primary' : 'text-gray-400'" />
            <span class="truncate">全部指标</span>
          </button>
          <div v-if="filteredMetrics.length === 0" class="px-2 py-1 text-[11px] text-gray-400">
            {{ loading ? '加载中...' : (metrics.length === 0 ? '暂无指标，点右上角 ✦ 智能发现或 ＋ 新建' : '无匹配指标') }}
          </div>
          <button
            v-for="m in visibleMetrics"
            :key="m.id ?? m.name"
            type="button"
            class="w-full flex items-center gap-1.5 px-2 py-1 rounded-md text-left transition-colors"
            :class="isMetricSelected(m) ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-600 hover:bg-gray-50'"
            :data-outline-selected="isMetricSelected(m) ? 'true' : undefined"
            :aria-current="isMetricSelected(m) ? 'true' : undefined"
            @click="emit('select', { kind: 'metric', metricId: m.id, metricName: m.name })"
          >
            <span class="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0" />
            <span class="truncate">{{ m.display_name || m.name }}</span>
            <span class="ml-auto font-mono text-[10px] text-gray-400 truncate max-w-[4.5rem]">{{ m.name }}</span>
          </button>
          <button
            v-if="!q && !showAllMetrics && filteredMetrics.length > LIST_TRUNCATE_LIMIT"
            type="button"
            class="w-full text-left px-2 py-1 text-[10.5px] text-primary hover:bg-primary/5 rounded-md transition-colors"
            @click="showAllMetrics = true"
          >
            … 展开其余 {{ filteredMetrics.length - LIST_TRUNCATE_LIMIT }} 个指标
          </button>
        </div>
      </div>

      <!-- 分区 3：实体关系（常驻，支持展开单关系节点） -->
      <div v-if="!q || filteredRelationships.length > 0" class="pt-1.5">
        <div class="flex items-center gap-1.5 px-1.5 py-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 lg:py-1">
          <button
            type="button"
            class="flex min-w-0 flex-1 items-center gap-1 text-left hover:text-gray-600 transition-colors cursor-pointer"
            :aria-expanded="(q || openSections.relationships) ? 'true' : 'false'"
            :disabled="Boolean(q)"
            @click="toggleSection('relationships')"
          >
            <svg
              class="w-3 h-3 transition-transform shrink-0"
              :class="(q || openSections.relationships) ? 'rotate-90' : ''"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
            </svg>
            <span>实体关系</span>
            <span class="ml-auto text-[10px] font-semibold tabular-nums">{{ relationshipCount }}</span>
          </button>
          <button
            v-if="canEdit"
            type="button"
            class="p-1 rounded hover:bg-primary/10 hover:text-primary transition-colors lg:p-0.5"
            title="管理/发现/新建实体关系"
            @click.stop="emit('select', { kind: 'relationships' })"
          >
            <PlusIcon class="w-3.5 h-3.5" />
          </button>
        </div>

        <div v-if="q || openSections.relationships" class="ml-2 pl-1.5 border-l border-gray-100 space-y-0.5 mt-0.5">
          <button
            type="button"
            class="w-full flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-left transition-colors"
            :class="isSelected('relationships') ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-600 hover:bg-gray-50'"
            :data-outline-selected="isSelected('relationships') ? 'true' : undefined"
            :aria-current="isSelected('relationships') ? 'true' : undefined"
            @click="emit('select', { kind: 'relationships' })"
          >
            <ShareIcon class="w-3.5 h-3.5 shrink-0" :class="isSelected('relationships') ? 'text-primary' : 'text-gray-400'" />
            <span class="truncate">全部关系</span>
          </button>
          <div v-if="filteredRelationships.length === 0" class="px-2 py-1 text-[11px] text-gray-400">
            {{ loading ? '加载中...' : (relationships.length === 0 ? '暂无关系，进「全部关系」智能发现或新建' : '无匹配关系') }}
          </div>
          <button
            v-for="r in visibleRelationships"
            :key="r.id"
            type="button"
            class="w-full flex items-center gap-1.5 px-2 py-1 rounded-md text-left transition-colors"
            :class="isSelected('relationship', r.id) ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-600 hover:bg-gray-50'"
            :data-outline-selected="isSelected('relationship', r.id) ? 'true' : undefined"
            :aria-current="isSelected('relationship', r.id) ? 'true' : undefined"
            @click="emit('select', { kind: 'relationship', relationshipId: r.id })"
          >
            <span class="w-1.5 h-1.5 rounded-full bg-primary/60 shrink-0" />
            <span class="font-mono text-[11px] truncate">{{ formatRelLabel(r) }}</span>
          </button>
          <button
            v-if="!q && !showAllRels && filteredRelationships.length > LIST_TRUNCATE_LIMIT"
            type="button"
            class="w-full text-left px-2 py-1 text-[10.5px] text-primary hover:bg-primary/5 rounded-md transition-colors"
            @click="showAllRels = true"
          >
            … 展开其余 {{ filteredRelationships.length - LIST_TRUNCATE_LIMIT }} 条关系
          </button>
        </div>
      </div>

      <!-- 分区 4：治理与协作（支持搜索命中） -->
      <div v-if="govItems.length" class="pt-1.5">
        <button
          type="button"
          class="flex w-full items-center gap-1.5 px-1.5 py-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 hover:text-gray-600 cursor-pointer lg:py-1"
          :aria-expanded="(q || openSections.governance) ? 'true' : 'false'"
          :disabled="Boolean(q)"
          @click="toggleSection('governance')"
        >
          <svg
            class="w-3 h-3 transition-transform shrink-0"
            :class="(q || openSections.governance) ? 'rotate-90' : ''"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
          </svg>
          <span>治理与协作</span>
        </button>

        <div v-if="q || openSections.governance" class="ml-2 pl-1.5 border-l border-gray-100 space-y-0.5 mt-0.5">
          <button
            v-for="item in govItems"
            :key="item.kind"
            type="button"
            class="w-full flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-left transition-colors"
            :class="isSelected(item.kind) ? 'bg-primary/10 text-primary font-semibold' : 'text-gray-600 hover:bg-gray-50'"
            :data-outline-selected="isSelected(item.kind) ? 'true' : undefined"
            :aria-current="isSelected(item.kind) ? 'true' : undefined"
            @click="emit('select', { kind: item.kind })"
          >
            <ShieldCheckIcon v-if="item.kind === 'permissions'" class="w-3.5 h-3.5 shrink-0" :class="isSelected(item.kind) ? 'text-primary' : 'text-gray-400'" />
            <HeartIcon v-else-if="item.kind === 'quality'" class="w-3.5 h-3.5 shrink-0" :class="isSelected(item.kind) ? 'text-primary' : 'text-amber-500'" />
            <PresentationChartLineIcon v-else-if="item.kind === 'visualization'" class="w-3.5 h-3.5 shrink-0" :class="isSelected(item.kind) ? 'text-primary' : 'text-gray-400'" />
            <ClockIcon v-else class="w-3.5 h-3.5 shrink-0" :class="isSelected(item.kind) ? 'text-primary' : 'text-gray-400'" />
            <span class="truncate">{{ item.label }}</span>
            <span
              v-if="item.count !== undefined"
              class="ml-auto px-1.5 py-0.5 rounded-full text-[10px] font-semibold tabular-nums"
              :class="item.kind === 'quality' && item.count > 0 ? 'bg-amber-100 text-amber-700' : (isSelected(item.kind) ? 'bg-primary/15 text-primary' : 'bg-gray-100 text-gray-500')"
            >
              {{ item.count }}
            </span>
          </button>
        </div>
      </div>
    </div>
  </aside>
</template>
