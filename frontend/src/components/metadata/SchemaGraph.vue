<script setup lang="ts">
import { computed, markRaw, nextTick, ref, watch } from 'vue'
import {
  VueFlow,
  useVueFlow,
  MarkerType,
  type Edge,
  type Node,
  type NodeMouseEvent,
  type EdgeMouseEvent,
  type NodeTypesObject,
  type EdgeTypesObject,
} from '@vue-flow/core'
import { Background } from '@vue-flow/background'
import { Controls } from '@vue-flow/controls'
import { MiniMap } from '@vue-flow/minimap'
import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'
import '@vue-flow/controls/dist/style.css'
import '@vue-flow/minimap/dist/style.css'
import type { Relationship, Table } from '../../api/metadata'
import { metadataApi } from '../../api/metadata'
import { formatRelationshipJoinTypeLabel } from '../../utils/relationshipJoinType'
import SchemaGraphTableNode from './SchemaGraphTableNode.vue'
import SchemaGraphRelationEdge from './SchemaGraphRelationEdge.vue'
import {
  buildFlowElements,
  layoutWithDagre,
  type SchemaGraphEdgeData,
  type SchemaGraphNodeData,
} from './schemaGraphModel'

const props = defineProps<{
  datasetId: number
  tables: Table[]
}>()

const emit = defineEmits<{
  (e: 'go-relationships', payload?: { relationshipId?: number }): void
}>()

const relationships = ref<Relationship[]>([])
const loading = ref(false)
const loadError = ref('')
const searchQuery = ref('')
const selected = ref<
  | { kind: 'node'; table: Table }
  | { kind: 'edge'; relationship: Relationship; data: SchemaGraphEdgeData }
  | null
>(null)

const nodes = ref<Node<SchemaGraphNodeData>[]>([])
const edges = ref<Edge<SchemaGraphEdgeData>[]>([])

const nodeTypes = { schemaTable: markRaw(SchemaGraphTableNode) } as unknown as NodeTypesObject
const edgeTypes = { schemaRelation: markRaw(SchemaGraphRelationEdge) } as unknown as EdgeTypesObject

const { fitView, setCenter, findNode } = useVueFlow({ id: 'metadata-schema-graph' })

const tableLookup = computed(() => {
  const map = new Map<number, Table>()
  for (const t of props.tables) {
    if (t.id != null) map.set(Number(t.id), t)
  }
  return map
})

const selectedNeighborIds = computed(() => {
  if (!selected.value) return null
  if (selected.value.kind === 'node' && selected.value.table.id != null) {
    const id = String(selected.value.table.id)
    const neighbors = new Set<string>([id])
    for (const edge of edges.value) {
      if (edge.source === id) neighbors.add(edge.target)
      if (edge.target === id) neighbors.add(edge.source)
    }
    return neighbors
  }
  if (selected.value.kind === 'edge') {
    return new Set([
      String(selected.value.relationship.source_table_id),
      String(selected.value.relationship.target_table_id),
    ])
  }
  return null
})

const displayNodes = computed(() =>
  nodes.value.map((node) => ({
    ...node,
    selected: selected.value?.kind === 'node' && String(selected.value.table.id) === node.id,
    data: {
      ...node.data!,
      dimmed: Boolean(selectedNeighborIds.value && !selectedNeighborIds.value.has(node.id)),
    },
  })),
)

const displayEdges = computed(() =>
  edges.value.map((edge) => ({
    ...edge,
    selected:
      selected.value?.kind === 'edge' &&
      String(selected.value.relationship.id ?? '') === String(edge.data?.relationship.id ?? edge.id),
    markerEnd: MarkerType.ArrowClosed,
  })),
)

function rebuildGraph(preserveSelection = true) {
  const previous =
    preserveSelection && selected.value?.kind === 'node' && selected.value.table.id != null
      ? String(selected.value.table.id)
      : null
  const built = buildFlowElements(props.tables, relationships.value)
  const laidOut = layoutWithDagre(built.nodes, built.edges)
  nodes.value = laidOut
  edges.value = built.edges.map((edge) => ({
    ...edge,
    markerEnd: MarkerType.ArrowClosed,
  }))

  if (previous && !laidOut.some((n) => n.id === previous)) {
    selected.value = null
  }

  nextTick(() => {
    fitView({ padding: 0.18, duration: 400 })
  })
}

async function fetchRelationships() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await metadataApi.getRelationships(props.datasetId)
    relationships.value = Array.isArray(res.data) ? res.data : []
    rebuildGraph(false)
    selected.value = null
  } catch (e: any) {
    console.error(e)
    loadError.value = e?.response?.data?.detail || e?.message || '加载关系失败'
    relationships.value = []
    rebuildGraph(false)
  } finally {
    loading.value = false
  }
}

function resetLayout() {
  rebuildGraph(true)
}

function onNodeClick(event: NodeMouseEvent) {
  const table = (event.node.data as SchemaGraphNodeData | undefined)?.table
  if (table) selected.value = { kind: 'node', table }
}

function onEdgeClick(event: EdgeMouseEvent) {
  const data = event.edge.data as SchemaGraphEdgeData | undefined
  if (data?.relationship) {
    selected.value = { kind: 'edge', relationship: data.relationship, data }
  }
}

function onPaneClick() {
  selected.value = null
}

function focusSearchHit() {
  const q = searchQuery.value.trim().toLowerCase()
  if (!q) return
  const hit = nodes.value.find((node) => {
    const d = node.data
    if (!d) return false
    return (
      d.physicalName.toLowerCase().includes(q) ||
      d.title.toLowerCase().includes(q) ||
      (d.table.description || '').toLowerCase().includes(q)
    )
  })
  if (!hit?.data?.table) return
  selected.value = { kind: 'node', table: hit.data.table }
  nextTick(() => {
    const graphNode = findNode(hit.id)
    if (graphNode) {
      const x = graphNode.position.x + (graphNode.dimensions?.width || 130) / 2
      const y = graphNode.position.y + (graphNode.dimensions?.height || 60) / 2
      setCenter(x, y, { zoom: 1.05, duration: 450 })
    } else {
      fitView({ nodes: [hit.id], padding: 0.35, duration: 450 })
    }
  })
}

function goEditRelationships() {
  const relationshipId =
    selected.value?.kind === 'edge' ? selected.value.relationship.id : undefined
  emit('go-relationships', { relationshipId })
}

const panelTitle = computed(() => {
  if (!selected.value) return ''
  if (selected.value.kind === 'node') {
    return selected.value.table.term || selected.value.table.physical_name
  }
  return `${selected.value.data.sourceTitle} → ${selected.value.data.targetTitle}`
})

watch(
  () => props.datasetId,
  () => {
    void fetchRelationships()
  },
  { immediate: true },
)

watch(
  () => props.tables,
  () => {
    if (!loading.value) rebuildGraph(true)
  },
  { deep: true },
)
</script>

<template>
  <div class="sg-shell">
    <div class="sg-toolbar">
      <div class="sg-toolbar-left">
        <button type="button" class="sg-btn" :disabled="loading" @click="fitView({ padding: 0.18, duration: 400 })">
          适应画布
        </button>
        <button type="button" class="sg-btn" :disabled="loading" @click="resetLayout">
          重置布局
        </button>
        <div class="sg-search">
          <input
            v-model="searchQuery"
            type="search"
            placeholder="搜索表名 / 术语"
            @keydown.enter.prevent="focusSearchHit"
          />
          <button type="button" class="sg-btn sg-btn-primary" @click="focusSearchHit">定位</button>
        </div>
      </div>
      <div class="sg-legend">
        <span><i class="dot fact" /> Fact</span>
        <span><i class="dot dim" /> Dim</span>
        <span><i class="dot other" /> Table</span>
        <span class="sg-count">表 {{ tables.length }} · 关系 {{ relationships.length }}</span>
      </div>
    </div>

    <div class="sg-body">
      <div class="sg-canvas">
        <div v-if="loading" class="sg-overlay">
          <div class="sg-spinner" />
          <span>正在加载关系图…</span>
        </div>
        <div v-else-if="loadError" class="sg-overlay sg-error">{{ loadError }}</div>
        <div v-else-if="tables.length === 0" class="sg-overlay">暂无数据表可可视化</div>

        <VueFlow
          id="metadata-schema-graph"
          :nodes="displayNodes"
          :edges="displayEdges"
          :node-types="nodeTypes"
          :edge-types="edgeTypes"
          :nodes-connectable="false"
          :elements-selectable="true"
          :min-zoom="0.2"
          :max-zoom="2"
          fit-view-on-init
          class="sg-flow"
          @node-click="onNodeClick"
          @edge-click="onEdgeClick"
          @pane-click="onPaneClick"
        >
          <Background pattern-color="#cbd5e1" :gap="22" />
          <Controls position="bottom-left" />
          <MiniMap pannable zoomable position="bottom-right" />
        </VueFlow>
      </div>

      <aside class="sg-panel" :class="{ 'is-open': !!selected }">
        <template v-if="selected">
          <div class="sg-panel-head">
            <div>
              <div class="sg-panel-kicker" :class="{ 'is-relation': selected.kind === 'edge' }">
                {{ selected.kind === 'node' ? '数据表' : '实体关系' }}
              </div>
              <h3>{{ panelTitle }}</h3>
            </div>
            <button type="button" class="sg-icon-btn" aria-label="关闭" @click="selected = null">×</button>
          </div>

          <div v-if="selected.kind === 'node'" class="sg-panel-body">
            <dl>
              <div>
                <dt>物理表名</dt>
                <dd><code>{{ selected.table.physical_name }}</code></dd>
              </div>
              <div>
                <dt>业务术语</dt>
                <dd>{{ selected.table.term || '—' }}</dd>
              </div>
              <div>
                <dt>说明</dt>
                <dd>{{ selected.table.description || '—' }}</dd>
              </div>
            </dl>
            <div class="sg-panel-section">
              <div class="sg-panel-section-title">字段摘要</div>
              <ul class="sg-field-list">
                <li v-for="col in selected.table.columns.slice(0, 12)" :key="col.physical_name">
                  <span class="sg-badge" :class="col.is_primary ? 'pk' : ''">
                    {{ col.is_primary ? 'PK' : 'COL' }}
                  </span>
                  <code>{{ col.physical_name }}</code>
                  <span class="muted">{{ col.term || col.type || '' }}</span>
                </li>
              </ul>
              <div v-if="selected.table.columns.length > 12" class="muted">
                另有 {{ selected.table.columns.length - 12 }} 个字段…
              </div>
            </div>
          </div>

          <div v-else class="sg-panel-body">
            <dl>
              <div>
                <dt>Join 类型</dt>
                <dd>{{ formatRelationshipJoinTypeLabel(selected.relationship.join_type) }}</dd>
              </div>
              <div>
                <dt>连接条件</dt>
                <dd><code>{{ selected.relationship.join_condition || '—' }}</code></dd>
              </div>
              <div>
                <dt>说明</dt>
                <dd>{{ selected.relationship.description || '—' }}</dd>
              </div>
              <div>
                <dt>源表</dt>
                <dd>
                  {{ selected.data.sourceTitle }}
                  <span class="muted">({{ tableLookup.get(selected.relationship.source_table_id)?.physical_name || selected.relationship.source_table_id }})</span>
                </dd>
              </div>
              <div>
                <dt>目标表</dt>
                <dd>
                  {{ selected.data.targetTitle }}
                  <span class="muted">({{ tableLookup.get(selected.relationship.target_table_id)?.physical_name || selected.relationship.target_table_id }})</span>
                </dd>
              </div>
            </dl>
          </div>

          <div class="sg-panel-foot">
            <button type="button" class="sg-btn sg-btn-primary" @click="goEditRelationships">
              去实体关系编辑
            </button>
          </div>
        </template>
        <div v-else class="sg-panel-empty">
          <p>点击表节点或关系边，查看详情。</p>
          <p class="muted">图上只读；维护关系请到「实体关系」Tab。</p>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.sg-shell {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 640px;
}

.sg-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
}

.sg-toolbar-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.sg-search {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sg-search input {
  width: 200px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 12px;
  outline: none;
}

.sg-search input:focus {
  border-color: #059669;
  box-shadow: 0 0 0 3px rgba(5, 150, 105, 0.15);
}

.sg-btn {
  border: 1px solid #e5e7eb;
  background: #fff;
  color: #374151;
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.sg-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.sg-btn-primary {
  background: #059669;
  border-color: #059669;
  color: #fff;
}

.sg-btn-primary:hover:not(:disabled) {
  background: #047857;
  border-color: #047857;
}

.sg-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  font-size: 11px;
  color: #6b7280;
}

.sg-legend .dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 999px;
  margin-right: 4px;
}

.sg-legend .dot.fact { background: #1677ff; }
.sg-legend .dot.dim { background: #0f766e; }
.sg-legend .dot.other { background: #059669; }

.sg-count {
  color: #9ca3af;
}

.sg-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 10px;
  min-height: 580px;
}

.sg-canvas {
  position: relative;
  min-height: 580px;
  border-radius: 14px;
  border: 1px solid #e5e7eb;
  background: #f8fafc;
  overflow: hidden;
}

.sg-flow {
  width: 100%;
  height: 100%;
  min-height: 580px;
}

.sg-overlay {
  position: absolute;
  inset: 0;
  z-index: 5;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  background: rgba(248, 250, 252, 0.82);
  color: #6b7280;
  font-size: 13px;
}

.sg-overlay.sg-error {
  color: #b91c1c;
  padding: 24px;
  text-align: center;
}

.sg-spinner {
  width: 28px;
  height: 28px;
  border-radius: 999px;
  border: 2px solid #a7f3d0;
  border-top-color: #059669;
  animation: sg-spin 0.8s linear infinite;
}

@keyframes sg-spin {
  to { transform: rotate(360deg); }
}

.sg-panel {
  border: 1px solid #e5e7eb;
  border-radius: 14px;
  background: #fff;
  min-height: 580px;
  display: flex;
  flex-direction: column;
}

.sg-panel-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 14px 10px;
  border-bottom: 1px solid #f3f4f6;
}

.sg-panel-kicker {
  font-size: 11px;
  font-weight: 700;
  color: #059669;
  margin-bottom: 4px;
}

.sg-panel-kicker.is-relation {
  color: #9333ea;
}

.sg-panel-head h3 {
  margin: 0;
  font-size: 14px;
  color: #111827;
  line-height: 1.35;
  word-break: break-word;
}

.sg-icon-btn {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 8px;
  background: #f3f4f6;
  color: #6b7280;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.sg-panel-body {
  flex: 1;
  overflow: auto;
  padding: 12px 14px;
}

.sg-panel-body dl {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sg-panel-body dt {
  font-size: 11px;
  color: #9ca3af;
  margin-bottom: 2px;
}

.sg-panel-body dd {
  margin: 0;
  font-size: 12px;
  color: #1f2937;
  word-break: break-word;
}

.sg-panel-section {
  margin-top: 14px;
}

.sg-panel-section-title {
  font-size: 11px;
  font-weight: 700;
  color: #6b7280;
  margin-bottom: 8px;
}

.sg-field-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sg-field-list li {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 11px;
}

.sg-badge {
  flex-shrink: 0;
  font-size: 9px;
  font-weight: 800;
  padding: 1px 5px;
  border-radius: 4px;
  background: #f3f4f6;
  color: #6b7280;
}

.sg-badge.pk {
  background: #fef3c7;
  color: #92400e;
}

.sg-panel-foot {
  padding: 12px 14px;
  border-top: 1px solid #f3f4f6;
}

.sg-panel-empty {
  padding: 24px 16px;
  color: #6b7280;
  font-size: 13px;
  line-height: 1.6;
}

.muted {
  color: #9ca3af;
}

code {
  font-size: 11px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
  border-radius: 4px;
  padding: 1px 4px;
}

@media (max-width: 1100px) {
  .sg-body {
    grid-template-columns: 1fr;
  }

  .sg-panel {
    min-height: 0;
  }
}
</style>
