import assert from 'node:assert/strict'
import { computed, ref } from '../../frontend/node_modules/vue/index.mjs'
import { useWorkbenchCatalogCounts } from '../../frontend/src/composables/useWorkbenchCatalogCounts.ts'

let seq = 0
function widget(type) {
  return { id: `w-${++seq}`, type, title: '示例', span: 4, config: {} }
}

function updateView(views, viewId, updateWidgets) {
  return views.map((view) =>
    view.id === viewId ? { ...view, widgets: updateWidgets(view.widgets) } : view,
  )
}

const views = ref([
  { id: 'a', name: '视图 A', widgets: [widget('kpi'), widget('kpi'), widget('notes')] },
  { id: 'b', name: '视图 B', widgets: [widget('embed_web')] },
])
const activeViewId = ref('a')
const activeView = computed(() => views.value.find((view) => view.id === activeViewId.value))
const counts = useWorkbenchCatalogCounts(activeView)

assert.deepEqual(counts.value, { kpi: 2, notes: 1 })

// 切换视图：只显示新当前视图的计数。
activeViewId.value = 'b'
assert.deepEqual(counts.value, { embed_web: 1 })

// 修改非当前视图不能污染当前计数。
const beforeInactiveEdit = views.value
const afterInactiveEdit = updateView(beforeInactiveEdit, 'a', (widgets) => [
  ...widgets,
  widget('notes'),
])
views.value = afterInactiveEdit
assert.deepEqual(counts.value, { embed_web: 1 })

// 编辑态添加：计数即时 +1。
const beforeAdd = views.value
const afterAdd = updateView(beforeAdd, 'b', (widgets) => [...widgets, widget('kpi')])
views.value = afterAdd
assert.deepEqual(counts.value, { embed_web: 1, kpi: 1 })

// 编辑态复制同类型组件：计数即时 +1；撤销/重做回到对应快照。
const afterDuplicate = updateView(afterAdd, 'b', (widgets) => [...widgets, widget('kpi')])
views.value = afterDuplicate
assert.deepEqual(counts.value, { embed_web: 1, kpi: 2 })
views.value = afterAdd
assert.deepEqual(counts.value, { embed_web: 1, kpi: 1 })
views.value = afterDuplicate
assert.deepEqual(counts.value, { embed_web: 1, kpi: 2 })

// 删除组件：计数即时 -1，删到 0 后该类型消失。
views.value = updateView(views.value, 'b', (widgets) =>
  widgets.filter((widget) => widget.type !== 'embed_web'),
)
assert.deepEqual(counts.value, { kpi: 2 })
views.value = updateView(views.value, 'b', () => [])
assert.deepEqual(counts.value, {})

// 切回原视图，能看到期间在该视图本地布局上的增删结果。
activeViewId.value = 'a'
assert.deepEqual(counts.value, { kpi: 2, notes: 2 })
views.value = beforeInactiveEdit
assert.deepEqual(counts.value, { kpi: 2, notes: 1 })

console.log('ok workbench catalog reactive counts')
