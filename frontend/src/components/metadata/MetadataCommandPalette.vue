<script setup lang="ts">
import { ref, computed, watch, nextTick, onUnmounted } from 'vue'
import type { Table, Metric, Relationship } from '../../api/metadata'
import type { OutlineSelection } from './MetadataOutlineTree.vue'
import { MagnifyingGlassIcon } from '@heroicons/vue/24/outline'

const props = defineProps<{
  show: boolean
  datasetName: string
  tables: Table[]
  metrics: Metric[]
  relationships: Relationship[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'jump', sel: OutlineSelection): void
}>()

const query = ref('')
const activeIndex = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)
const listRef = ref<HTMLElement | null>(null)
const panelRef = ref<HTMLElement | null>(null)

const q = computed(() => query.value.trim().toLowerCase())

const tableHitsAll = computed(() => {
  if (!q.value) return []
  return props.tables.filter((t) =>
    [t.physical_name, t.term, t.description].some((v) => String(v || '').toLowerCase().includes(q.value)),
  )
})
const tableHits = computed(() => tableHitsAll.value.slice(0, 6))

interface FieldSearchRow {
  table: string
  field: string
  term?: string
  desc?: string
  values: string[]
}

// 预建小写搜索索引：每次按键只做 includes，避免宽表下反复 String().toLowerCase() 造成输入卡顿。
const fieldSearchIndex = computed<FieldSearchRow[]>(() => {
  const rows: FieldSearchRow[] = []
  for (const t of props.tables) {
    for (const c of t.columns || []) {
      rows.push({
        table: t.physical_name,
        field: c.physical_name,
        term: c.term,
        desc: c.description,
        values: [c.physical_name, c.term, c.description, `${t.physical_name}.${c.physical_name}`].map((v) =>
          String(v || '').toLowerCase(),
        ),
      })
    }
  }
  return rows
})

const fieldHitsAll = computed(() => {
  if (!q.value) return []
  const needle = q.value
  return fieldSearchIndex.value
    .filter((row) => row.values.some((v) => v.includes(needle)))
    .map(({ table, field, term, desc }) => ({ table, field, term, desc }))
})
const fieldHits = computed(() => fieldHitsAll.value.slice(0, 8))

const metricHitsAll = computed(() => {
  if (!q.value) return []
  return props.metrics.filter((m) =>
    [m.display_name, m.name, m.calculation_logic, m.description, (m.tags || []).join(' ')].some((v) =>
      String(v || '').toLowerCase().includes(q.value),
    ),
  )
})
const metricHits = computed(() => metricHitsAll.value.slice(0, 6))

const relHitsAll = computed(() => {
  if (!q.value) return []
  return props.relationships.filter((r) =>
    [r.source_table_name, r.target_table_name, r.join_condition, r.join_type, r.description].some((v) =>
      String(v || '').toLowerCase().includes(q.value),
    ),
  )
})
const relHits = computed(() => relHitsAll.value.slice(0, 6))

const moduleHits = computed(() => {
  const mods: Array<{ kind: OutlineSelection['kind']; title: string; sub: string; kw: string }> = [
    { kind: 'dataset', title: '数据集概览', sub: '健康度、规模统计与待办提醒', kw: '概览 健康 质量 待办' },
    { kind: 'tables', title: '管理全部数据表', sub: '搜索、新建、导入、批量删除数据表', kw: '数据表 全部 列表 批量' },
    { kind: 'metrics', title: '业务指标', sub: '口径公式、单位、标签与 AI 发现指标', kw: '指标 metric 公式 口径' },
    { kind: 'relationships', title: '实体关系', sub: '主外键关联、跨数据集关联与 AI 发现关系', kw: '关系 relationship join 关联' },
    { kind: 'permissions', title: '权限管理', sub: '四层权限矩阵、授权向导与权限模拟', kw: '权限 角色 用户 行级 字段' },
    { kind: 'quality', title: '巡检与质量', sub: '4 维质量分与 Schema 漂移治理', kw: '巡检 质量 漂移 治理' },
    { kind: 'visualization', title: '可视化 (ER 图谱)', sub: '实体关系力导向图', kw: '可视化 ER 图谱 拓扑' },
    { kind: 'changelog', title: '变更日志', sub: '审计历史与字段级 Diff', kw: '变更 日志 审计 历史 diff' },
  ]
  if (!q.value) return mods
  return mods.filter((m) => `${m.title} ${m.sub} ${m.kw}`.toLowerCase().includes(q.value))
})

const flatSelections = computed<OutlineSelection[]>(() => [
  ...tableHits.value.map((t): OutlineSelection => ({ kind: 'table', table: t.physical_name })),
  ...fieldHits.value.map((f): OutlineSelection => ({ kind: 'field', table: f.table, field: f.field })),
  ...metricHits.value.map((m): OutlineSelection => ({ kind: 'metric', metricId: m.id, metricName: m.name })),
  ...relHits.value.map((r): OutlineSelection => ({ kind: 'relationship', relationshipId: r.id })),
  ...moduleHits.value.map((m): OutlineSelection => ({ kind: m.kind })),
])

const fieldOffset = computed(() => tableHits.value.length)
const metricOffset = computed(() => fieldOffset.value + fieldHits.value.length)
const relOffset = computed(() => metricOffset.value + metricHits.value.length)
const moduleOffset = computed(() => relOffset.value + relHits.value.length)

watch(q, () => {
  activeIndex.value = 0
})

watch(flatSelections, (list) => {
  if (list.length === 0) {
    activeIndex.value = 0
  } else if (activeIndex.value >= list.length) {
    activeIndex.value = list.length - 1
  }
})

watch(activeIndex, async (idx) => {
  if (!props.show) return
  await nextTick()
  const el = listRef.value?.querySelector(`[data-palette-idx="${idx}"]`) as HTMLElement | null
  el?.scrollIntoView({ block: 'nearest' })
})

const jumpTo = (sel: OutlineSelection) => {
  emit('jump', sel)
  emit('close')
}

let paletteTrigger: HTMLElement | null = null
let lockedBodyOverflow: string | null = null
let lockedMainOverflow: string | null = null
let lockedMainEl: HTMLElement | null = null

const lockPageScroll = () => {
  if (typeof document === 'undefined') return
  const main = document.querySelector('main') as HTMLElement | null
  lockedBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  if (main) {
    lockedMainEl = main
    lockedMainOverflow = main.style.overflow
    main.style.overflow = 'hidden'
  }
}

const unlockPageScroll = () => {
  if (typeof document === 'undefined') return
  if (lockedBodyOverflow !== null) {
    document.body.style.overflow = lockedBodyOverflow
    lockedBodyOverflow = null
  }
  if (lockedMainEl && lockedMainOverflow !== null) {
    lockedMainEl.style.overflow = lockedMainOverflow
  }
  lockedMainEl = null
  lockedMainOverflow = null
}

const restoreTriggerFocus = () => {
  const target = paletteTrigger
  paletteTrigger = null
  if (target && target.isConnected) {
    try {
      target.focus({ preventScroll: true })
    } catch {
      target.focus()
    }
  }
}

const handleEscKeydown = (e: KeyboardEvent) => {
  if (!props.show) return
  if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return
  if (e.key === 'Escape') {
    e.preventDefault()
    emit('close')
    return
  }
  if (e.key === 'Tab') {
    const root = panelRef.value
    if (!root) return
    const focusables = Array.from(
      root.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    ).filter((el) => el.offsetParent !== null || el === document.activeElement)
    if (focusables.length === 0) {
      e.preventDefault()
      return
    }
    const first = focusables[0]
    const last = focusables[focusables.length - 1]
    if (!first || !last) return
    const active = document.activeElement
    if (e.shiftKey) {
      if (active === first || !root.contains(active)) {
        e.preventDefault()
        last.focus()
      }
    } else if (active === last || !root.contains(active)) {
      e.preventDefault()
      first.focus()
    }
    return
  }
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Enter') return
  // 仅输入框聚焦时接管方向键/Enter；焦点落在结果按钮上时交还原生 click，避免跳错项
  if (document.activeElement !== inputRef.value) return
  const total = flatSelections.value.length
  if (total === 0) return
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    activeIndex.value = (activeIndex.value + 1) % total
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    activeIndex.value = (activeIndex.value - 1 + total) % total
  } else if (e.key === 'Enter') {
    const target = flatSelections.value[activeIndex.value]
    if (target) {
      e.preventDefault()
      jumpTo(target)
    }
  }
}

watch(
  () => props.show,
  async (val) => {
    if (val) {
      paletteTrigger = (document.activeElement as HTMLElement | null) || null
      activeIndex.value = 0
      lockPageScroll()
      document.addEventListener('keydown', handleEscKeydown)
      await nextTick()
      inputRef.value?.focus()
      inputRef.value?.select()
    } else {
      document.removeEventListener('keydown', handleEscKeydown)
      query.value = ''
      activeIndex.value = 0
      unlockPageScroll()
      restoreTriggerFocus()
    }
  },
  { immediate: true },
)

onUnmounted(() => {
  document.removeEventListener('keydown', handleEscKeydown)
  unlockPageScroll()
  restoreTriggerFocus()
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="show"
      class="fixed inset-0 z-[120] flex items-start justify-center bg-slate-900/45 backdrop-blur-[1px] px-4 pt-20 pb-8"
      @mousedown.self="emit('close')"
    >
      <div
        ref="panelRef"
        role="dialog"
        aria-modal="true"
        aria-label="数据集快捷搜索"
        class="w-full max-w-xl rounded-2xl border border-gray-200 bg-white shadow-2xl overflow-hidden"
        @click.stop
      >
        <div class="flex items-center gap-2.5 border-b border-gray-100 px-4 py-3">
          <MagnifyingGlassIcon class="w-4 h-4 text-gray-400 shrink-0" />
          <input
            ref="inputRef"
            v-model="query"
            type="text"
            :placeholder="`在「${datasetName || '当前数据集'}」中搜索表、字段、指标、关系或模块...`"
            class="flex-1 bg-transparent text-sm text-gray-900 placeholder-gray-400 focus:outline-none"
          />
          <kbd class="rounded border border-gray-200 bg-gray-50 px-1.5 py-0.5 text-[10px] font-mono text-gray-400">ESC</kbd>
        </div>

        <div ref="listRef" class="max-h-[420px] overflow-y-auto divide-y divide-gray-100">
          <!-- 数据表命中 -->
          <div v-if="tableHits.length" class="py-1.5">
            <div class="px-4 py-1 text-[10.5px] font-bold uppercase tracking-wider text-gray-400">
              数据表 ({{ tableHitsAll.length > tableHits.length ? `共 ${tableHitsAll.length}，展示前 ${tableHits.length}` : tableHitsAll.length }})
            </div>
            <button
              v-for="(t, idx) in tableHits"
              :key="t.physical_name"
              :data-palette-idx="idx"
              type="button"
              class="w-full flex items-center gap-3 px-4 py-2 text-left transition-colors"
              :class="activeIndex === idx ? 'bg-primary/10' : 'hover:bg-primary/5'"
              @focus="activeIndex = idx"
              @mouseenter="activeIndex = idx"
              @click="jumpTo({ kind: 'table', table: t.physical_name })"
            >
              <span class="rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-semibold text-gray-600 shrink-0">表</span>
              <div class="min-w-0 flex-1">
                <div class="font-mono text-xs font-semibold text-gray-900 truncate">{{ t.physical_name }}</div>
                <div class="text-[11px] text-gray-500 truncate">{{ t.term || '未命名' }} · {{ t.description || '暂无描述' }}</div>
              </div>
              <span class="text-[11px] text-primary shrink-0">查看 →</span>
            </button>
          </div>

          <!-- 字段命中 -->
          <div v-if="fieldHits.length" class="py-1.5">
            <div class="px-4 py-1 text-[10.5px] font-bold uppercase tracking-wider text-gray-400">
              字段 ({{ fieldHitsAll.length > fieldHits.length ? `共 ${fieldHitsAll.length}，展示前 ${fieldHits.length}` : fieldHitsAll.length }})
            </div>
            <button
              v-for="(f, idx) in fieldHits"
              :key="`${f.table}.${f.field}`"
              :data-palette-idx="fieldOffset + idx"
              type="button"
              class="w-full flex items-center gap-3 px-4 py-2 text-left transition-colors"
              :class="activeIndex === fieldOffset + idx ? 'bg-primary/10' : 'hover:bg-primary/5'"
              @focus="activeIndex = fieldOffset + idx"
              @mouseenter="activeIndex = fieldOffset + idx"
              @click="jumpTo({ kind: 'field', table: f.table, field: f.field })"
            >
              <span class="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary shrink-0">字段</span>
              <div class="min-w-0 flex-1">
                <div class="font-mono text-xs font-semibold text-gray-900 truncate">{{ f.table }}.{{ f.field }}</div>
                <div class="text-[11px] text-gray-500 truncate">{{ f.term || '未填写术语' }} · {{ f.desc || '暂无含义说明' }}</div>
              </div>
              <span class="text-[11px] text-primary shrink-0">查看 →</span>
            </button>
          </div>

          <!-- 业务指标命中 -->
          <div v-if="metricHits.length" class="py-1.5">
            <div class="px-4 py-1 text-[10.5px] font-bold uppercase tracking-wider text-gray-400">
              业务指标 ({{ metricHitsAll.length > metricHits.length ? `共 ${metricHitsAll.length}，展示前 ${metricHits.length}` : metricHitsAll.length }})
            </div>
            <button
              v-for="(m, idx) in metricHits"
              :key="m.id ?? m.name"
              :data-palette-idx="metricOffset + idx"
              type="button"
              class="w-full flex items-center gap-3 px-4 py-2 text-left transition-colors"
              :class="activeIndex === metricOffset + idx ? 'bg-primary/10' : 'hover:bg-primary/5'"
              @focus="activeIndex = metricOffset + idx"
              @mouseenter="activeIndex = metricOffset + idx"
              @click="jumpTo({ kind: 'metric', metricId: m.id, metricName: m.name })"
            >
              <span class="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700 shrink-0">指标</span>
              <div class="min-w-0 flex-1">
                <div class="text-xs font-semibold text-gray-900 truncate">{{ m.display_name || m.name }} <span class="font-mono font-normal text-gray-400">#{{ m.name }}</span></div>
                <div class="font-mono text-[11px] text-gray-500 truncate">{{ m.calculation_logic || m.description || '暂无公式' }}</div>
              </div>
              <span class="text-[11px] text-primary shrink-0">查看 →</span>
            </button>
          </div>

          <!-- 实体关系命中 -->
          <div v-if="relHits.length" class="py-1.5">
            <div class="px-4 py-1 text-[10.5px] font-bold uppercase tracking-wider text-gray-400">
              实体关系 ({{ relHitsAll.length > relHits.length ? `共 ${relHitsAll.length}，展示前 ${relHits.length}` : relHitsAll.length }})
            </div>
            <button
              v-for="(r, idx) in relHits"
              :key="r.id"
              :data-palette-idx="relOffset + idx"
              type="button"
              class="w-full flex items-center gap-3 px-4 py-2 text-left transition-colors"
              :class="activeIndex === relOffset + idx ? 'bg-primary/10' : 'hover:bg-primary/5'"
              @focus="activeIndex = relOffset + idx"
              @mouseenter="activeIndex = relOffset + idx"
              @click="jumpTo({ kind: 'relationship', relationshipId: r.id })"
            >
              <span class="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700 shrink-0">关系</span>
              <div class="min-w-0 flex-1">
                <div class="font-mono text-xs font-semibold text-gray-900 truncate">{{ r.source_table_name || `#${r.source_table_id}` }} → {{ r.target_table_name || `#${r.target_table_id}` }}</div>
                <div class="text-[11px] text-gray-500 truncate">{{ r.join_type }} · {{ r.join_condition || r.description || '—' }}</div>
              </div>
              <span class="text-[11px] text-primary shrink-0">查看 →</span>
            </button>
          </div>

          <!-- 模块直达 -->
          <div v-if="moduleHits.length" class="py-1.5">
            <div class="px-4 py-1 text-[10.5px] font-bold uppercase tracking-wider text-gray-400">
              {{ q ? `功能模块 (${moduleHits.length})` : '快速跳转' }}
            </div>
            <button
              v-for="(m, idx) in moduleHits"
              :key="m.kind"
              :data-palette-idx="moduleOffset + idx"
              type="button"
              class="w-full flex items-center gap-3 px-4 py-2 text-left transition-colors"
              :class="activeIndex === moduleOffset + idx ? 'bg-primary/10' : 'hover:bg-primary/5'"
              @focus="activeIndex = moduleOffset + idx"
              @mouseenter="activeIndex = moduleOffset + idx"
              @click="jumpTo({ kind: m.kind })"
            >
              <span class="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 shrink-0">模块</span>
              <div class="min-w-0 flex-1">
                <div class="text-xs font-semibold text-gray-900">{{ m.title }}</div>
                <div class="text-[11px] text-gray-500 truncate">{{ m.sub }}</div>
              </div>
              <span class="text-[11px] text-primary shrink-0">跳转 →</span>
            </button>
          </div>

          <div
            v-if="q && !tableHits.length && !fieldHits.length && !metricHits.length && !relHits.length && !moduleHits.length"
            class="px-4 py-8 text-center text-xs text-gray-400"
          >
            没有找到与「{{ query }}」匹配的表、字段、指标、关系或功能模块
          </div>
        </div>

        <div class="border-t border-gray-100 bg-gray-50 px-4 py-2 text-[11px] text-gray-400 flex items-center justify-between gap-2">
          <span>↑↓ 选择 · Enter 跳转 · ⌘K / Ctrl+K 呼出</span>
          <span>{{ tables.length }} 表 · {{ metrics.length }} 指标 · {{ relationships.length }} 关系</span>
        </div>
      </div>
    </div>
  </Teleport>
</template>
