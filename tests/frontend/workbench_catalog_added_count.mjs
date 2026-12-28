import assert from 'node:assert/strict'
import { countWorkbenchWidgetsByType } from '../../frontend/src/utils/workbenchCatalogCounts.ts'

assert.deepEqual(countWorkbenchWidgetsByType([]), {})

const widgets = [
  { id: 'kpi-1', type: 'kpi', title: 'A', span: 3, config: { report_id: 'r1' } },
  { id: 'kpi-2', type: 'kpi', title: 'B', span: 4, config: { report_id: 'r2' } },
  { id: 'notes-1', type: 'notes', title: 'C', span: 4, config: {} },
  { id: 'embed-1', type: 'embed_web', title: 'D', span: 8, config: {} },
]
const before = JSON.stringify(widgets)

assert.deepEqual(countWorkbenchWidgetsByType(widgets), {
  kpi: 2,
  notes: 1,
  embed_web: 1,
})
assert.equal(JSON.stringify(widgets), before)
assert.deepEqual(countWorkbenchWidgetsByType([{ type: 'future_widget' }]), {
  future_widget: 1,
})

console.log('ok workbench catalog added count helpers')
