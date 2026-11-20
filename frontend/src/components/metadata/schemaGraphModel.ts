import dagre from '@dagrejs/dagre'
import type { Edge, Node } from '@vue-flow/core'
import type { Column, Relationship, Table } from '../../api/metadata'
import { formatRelationshipJoinTypeLabel } from '../../utils/relationshipJoinType'

export type TableKind = 'fact' | 'dim' | 'other'

export interface SchemaGraphColor {
  color: string
  bg: string
  text: string
  label: string
}

export interface FieldSummaryRow {
  name: string
  role: 'pk' | 'fk'
  term?: string
}

export interface SchemaGraphNodeData extends Record<string, unknown> {
  table: Table
  title: string
  physicalName: string
  kind: TableKind
  color: SchemaGraphColor
  fields: FieldSummaryRow[]
  hiddenFieldCount: number
  dimmed?: boolean
}

export interface SchemaGraphEdgeData extends Record<string, unknown> {
  relationship: Relationship
  joinLabel: string
  joinCondition: string
  description?: string
  sourceColor: string
  targetColor: string
  sourceTitle: string
  targetTitle: string
}

const NODE_WIDTH = 260
const NODE_BASE_HEIGHT = 88
const FIELD_ROW_HEIGHT = 18
const MAX_VISIBLE_FIELDS = 6

export function colorForTable(physicalName: string): SchemaGraphColor {
  const name = (physicalName || '').toLowerCase()
  if (name.startsWith('fact_')) {
    // Keep Fact distinct with NanZi primary blue
    return { color: '#1677ff', bg: '#e8f3ff', text: '#0958d9', label: 'Fact' }
  }
  if (name.startsWith('dim_')) {
    // Slightly deeper teal so Dim stays readable next to emerald Table
    return { color: '#0f766e', bg: '#f0fdfa', text: '#115e59', label: 'Dim' }
  }
  // Align with「实体关系智能发现」emerald-600 accent (top stripe / handles)
  return { color: '#059669', bg: '#ecfdf5', text: '#047857', label: 'Table' }
}

export function kindForTable(physicalName: string): TableKind {
  const name = (physicalName || '').toLowerCase()
  if (name.startsWith('fact_')) return 'fact'
  if (name.startsWith('dim_')) return 'dim'
  return 'other'
}

function estimateNodeHeight(fieldCount: number): number {
  const visible = Math.min(fieldCount, MAX_VISIBLE_FIELDS)
  return NODE_BASE_HEIGHT + visible * FIELD_ROW_HEIGHT
}

/** Collect column names mentioned in a join condition that belong to this table. */
export function joinFieldsForTable(table: Table, relationships: Relationship[]): Set<string> {
  const names = new Set((table.columns || []).map((c) => c.physical_name.toLowerCase()))
  const aliases = [table.physical_name, table.term].filter(Boolean).map((s) => String(s).toLowerCase())
  const hits = new Set<string>()

  for (const rel of relationships) {
    if (rel.source_table_id !== table.id && rel.target_table_id !== table.id) continue
    const cond = String(rel.join_condition || '')
    // Match `table.col` or bare `col` tokens that exist on this table
    const dotted = cond.matchAll(/([A-Za-z_][\w]*)\.([A-Za-z_][\w]*)/g)
    for (const m of dotted) {
      const left = m[1]?.toLowerCase()
      const col = m[2]?.toLowerCase()
      if (!left || !col) continue
      if ((aliases.includes(left) || names.has(col)) && names.has(col)) {
        hits.add(col)
      }
    }
    for (const col of names) {
      const re = new RegExp(`(^|[^\\w.])${col}([^\\w]|$)`, 'i')
      if (re.test(cond)) hits.add(col)
    }
  }
  return hits
}

export function fieldSummariesForTable(
  table: Table,
  relationships: Relationship[],
): { fields: FieldSummaryRow[]; hiddenFieldCount: number } {
  const joinHits = joinFieldsForTable(table, relationships)
  const rows: FieldSummaryRow[] = []
  const seen = new Set<string>()

  for (const col of table.columns || []) {
    if (!col.is_primary) continue
    const key = col.physical_name.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    rows.push({ name: col.physical_name, role: 'pk', term: col.term })
  }

  for (const col of table.columns || []) {
    const key = col.physical_name.toLowerCase()
    if (seen.has(key) || !joinHits.has(key) || col.is_primary) continue
    seen.add(key)
    rows.push({ name: col.physical_name, role: 'fk', term: col.term })
  }

  // Fallback: common *_id columns when join parse finds nothing beyond PK
  if (rows.filter((r) => r.role === 'fk').length === 0) {
    for (const col of table.columns || []) {
      const key = col.physical_name.toLowerCase()
      if (seen.has(key) || col.is_primary) continue
      if (!/(^|_)id$|_id$|code$|_fk$/.test(key)) continue
      seen.add(key)
      rows.push({ name: col.physical_name, role: 'fk', term: col.term })
      if (rows.length >= MAX_VISIBLE_FIELDS) break
    }
  }

  const hiddenFieldCount = Math.max(0, rows.length - MAX_VISIBLE_FIELDS)
  return {
    fields: rows.slice(0, MAX_VISIBLE_FIELDS),
    hiddenFieldCount,
  }
}

export function shortJoinLabel(raw: string | null | undefined): string {
  const full = formatRelationshipJoinTypeLabel(raw)
  if (full.startsWith('Left')) return 'LEFT 1:N'
  if (full.startsWith('Inner')) return 'INNER'
  if (full.startsWith('One')) return '1:1'
  return full
}

export function buildFlowElements(
  tables: Table[],
  relationships: Relationship[],
): { nodes: Node<SchemaGraphNodeData>[]; edges: Edge<SchemaGraphEdgeData>[] } {
  const tableById = new Map(tables.filter((t) => t.id != null).map((t) => [Number(t.id), t]))

  const nodes: Node<SchemaGraphNodeData>[] = tables
    .filter((t) => t.id != null)
    .map((table) => {
      const color = colorForTable(table.physical_name)
      const { fields, hiddenFieldCount } = fieldSummariesForTable(table, relationships)
      return {
        id: String(table.id),
        type: 'schemaTable',
        position: { x: 0, y: 0 },
        data: {
          table,
          title: table.term || table.physical_name,
          physicalName: table.physical_name,
          kind: kindForTable(table.physical_name),
          color,
          fields,
          hiddenFieldCount,
        },
        style: {
          width: `${NODE_WIDTH}px`,
        },
      }
    })

  const nodeIds = new Set(nodes.map((n) => n.id))
  const edges: Edge<SchemaGraphEdgeData>[] = []

  for (const rel of relationships) {
    const source = String(rel.source_table_id)
    const target = String(rel.target_table_id)
    if (!nodeIds.has(source) || !nodeIds.has(target)) continue
    const sourceTable = tableById.get(rel.source_table_id)
    const targetTable = tableById.get(rel.target_table_id)
    if (!sourceTable || !targetTable) continue
    const sourceColor = colorForTable(sourceTable.physical_name).color
    const targetColor = colorForTable(targetTable.physical_name).color
    edges.push({
      id: `rel-${rel.id ?? `${source}-${target}-${rel.join_condition}`}`,
      type: 'schemaRelation',
      source,
      target,
      markerEnd: 'arrowclosed',
      data: {
        relationship: rel,
        joinLabel: shortJoinLabel(rel.join_type),
        joinCondition: rel.join_condition || '',
        description: rel.description,
        sourceColor,
        targetColor,
        sourceTitle: sourceTable.term || sourceTable.physical_name,
        targetTitle: targetTable.term || targetTable.physical_name,
      },
    })
  }

  return { nodes, edges }
}

export function layoutWithDagre(
  nodes: Node<SchemaGraphNodeData>[],
  edges: Edge<SchemaGraphEdgeData>[],
): Node<SchemaGraphNodeData>[] {
  if (nodes.length === 0) return nodes

  const g = new dagre.graphlib.Graph()
  g.setDefaultEdgeLabel(() => ({}))
  g.setGraph({
    rankdir: 'LR',
    nodesep: 48,
    ranksep: 88,
    marginx: 24,
    marginy: 24,
  })

  for (const node of nodes) {
    const fieldCount = (node.data?.fields?.length || 0) + (node.data?.hiddenFieldCount ? 1 : 0)
    g.setNode(node.id, { width: NODE_WIDTH, height: estimateNodeHeight(fieldCount) })
  }
  for (const edge of edges) {
    g.setEdge(edge.source, edge.target)
  }

  dagre.layout(g)

  return nodes.map((node) => {
    const pos = g.node(node.id)
    const fieldCount = (node.data?.fields?.length || 0) + (node.data?.hiddenFieldCount ? 1 : 0)
    const height = estimateNodeHeight(fieldCount)
    return {
      ...node,
      position: {
        x: (pos?.x || 0) - NODE_WIDTH / 2,
        y: (pos?.y || 0) - height / 2,
      },
    }
  })
}

export type { Column }
