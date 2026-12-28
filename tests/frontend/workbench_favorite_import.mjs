import assert from 'node:assert/strict'
import {
  isSafeWorkbenchQuickLinkUrl,
  mergeFavoritesIntoQuickLinks,
} from '../../frontend/src/utils/workbenchFavoriteLinks.ts'

// 安全快捷链接 URL 校验
assert.equal(isSafeWorkbenchQuickLinkUrl('https://example.com/report?id=1'), true)
assert.equal(isSafeWorkbenchQuickLinkUrl('http://localhost:8080/a'), true)
assert.equal(isSafeWorkbenchQuickLinkUrl('/dashboard/chat?dataset_portal=1'), true)
assert.equal(isSafeWorkbenchQuickLinkUrl('/dashboard'), true)
assert.equal(isSafeWorkbenchQuickLinkUrl('/s/share123'), true)
assert.equal(isSafeWorkbenchQuickLinkUrl('/share/abc'), true)

for (const bad of [
  '',
  '   ',
  'javascript:alert(1)',
  'JAVASCRIPT:void(0)',
  'data:text/html,<script>alert(1)</script>',
  '//evil.com/phish',
  '/dashboard/../admin',
  '/s/%2e%2e/dashboard',
  '/%73/abc',
  '/%64ashboard/chat',
  '/share/%2e%2e/secret',
  '/dashboard/%00foo',
  '/dashboard/foo\\bar',
  'https://example.com/a\nb',
  '/admin/users',
  'ftp://example.com/file',
]) {
  assert.equal(isSafeWorkbenchQuickLinkUrl(bad), false, `expected unsafe URL rejected: ${bad}`)
}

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
  {
    id: 'fav-xss-1',
    name: '恶意脚本链接',
    url: 'javascript:alert(1)',
    icon: 'link',
    open_in_new_tab: false,
  },
  {
    id: 'fav-proto-rel',
    name: '协议相对跳转',
    url: '//evil.example.com/redirect',
    icon: 'link',
    open_in_new_tab: true,
  },
]

const merged = mergeFavoritesIntoQuickLinks(existing, incoming, 24)
assert.deepEqual(merged.links.map((item) => item.id), ['lk-1', 'fav-report-1', 'fav-kb-1'])
assert.equal(merged.addedCount, 2)
assert.equal(merged.duplicateCount, 1)
assert.equal(merged.overflowCount, 0)
assert.equal(existing.length, 1)
assert.equal(incoming.length, 5)

const capped = mergeFavoritesIntoQuickLinks(existing, incoming, 2)
assert.deepEqual(capped.links.map((item) => item.id), ['lk-1', 'fav-report-1'])
assert.equal(capped.addedCount, 1)
assert.equal(capped.overflowCount, 1)

const sameUrlInIncoming = mergeFavoritesIntoQuickLinks([], incoming, 24)
assert.equal(sameUrlInIncoming.addedCount, 2)
assert.equal(sameUrlInIncoming.duplicateCount, 1)

console.log('ok workbench favorite import helpers')
