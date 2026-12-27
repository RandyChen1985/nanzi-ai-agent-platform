import assert from 'node:assert/strict'
import { mergeFavoritesIntoQuickLinks } from '../../frontend/src/utils/workbenchFavoriteLinks.ts'

const existing = [
  {
    id: 'lk-1',
    name: '我的数据门户',
    url: '/dashboard/chat?dataset_portal=1',
    icon: 'chart',
    open_in_new_tab: false,
  },
]
const incoming = [
  {
    id: 'fav-report-1',
    name: 'Q4 经营复盘',
    subtitle: '来自我的收藏 · 报表',
    url: '/dashboard/chat?dataset_portal=1&report_id=r1',
    icon: 'chart',
    open_in_new_tab: false,
  },
  {
    id: 'fav-kb-1',
    name: '企业销售 SOP',
    subtitle: '来自我的收藏 · 知识库',
    url: '/dashboard/resource-square/knowledge/k1',
    icon: 'book',
    open_in_new_tab: false,
  },
  {
    id: 'fav-report-2',
    name: '重复的报表短路',
    url: '/dashboard/chat?dataset_portal=1&report_id=r1',
    icon: 'chart',
    open_in_new_tab: false,
  },
]

const merged = mergeFavoritesIntoQuickLinks(existing, incoming, 24)
assert.deepEqual(merged.links.map((item) => item.id), ['lk-1', 'fav-report-1', 'fav-kb-1'])
assert.equal(merged.addedCount, 2)
assert.equal(merged.duplicateCount, 1)
assert.equal(merged.overflowCount, 0)
assert.equal(existing.length, 1)
assert.equal(incoming.length, 3)

const capped = mergeFavoritesIntoQuickLinks(existing, incoming, 2)
assert.deepEqual(capped.links.map((item) => item.id), ['lk-1', 'fav-report-1'])
assert.equal(capped.addedCount, 1)
assert.equal(capped.overflowCount, 1)

const sameUrlInIncoming = mergeFavoritesIntoQuickLinks([], incoming, 24)
assert.equal(sameUrlInIncoming.addedCount, 2)
assert.equal(sameUrlInIncoming.duplicateCount, 1)

console.log('ok workbench favorite import helpers')
