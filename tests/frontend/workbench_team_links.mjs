import assert from 'node:assert/strict'
import {
  buildTeamRecentFilePreviewPayload,
  buildWorkbenchTeamFileUrl,
  findWorkbenchTeamFile,
  teamFileParentRef,
} from '../../frontend/src/utils/workbenchTeamLinks.ts'

const ref = 'team/sp-1/年度规划/复盘.md'
const payload = buildTeamRecentFilePreviewPayload({ name: '复盘.md', ref })
assert.equal(payload.type, 'code')
assert.equal(payload.title, '复盘.md')
assert.equal(payload.content, `/api/v1/chat/fs/preview?ref=${encodeURIComponent(ref)}`)
assert.equal(payload.downloadUrl, `/api/v1/chat/fs/download?ref=${encodeURIComponent(ref)}`)
assert.equal(payload.documentMeta?.filename, '复盘.md')

assert.equal(buildTeamRecentFilePreviewPayload({ name: '方案.docx', ref: 'team/sp-1/方案.docx' }).type, 'document')
assert.equal(buildTeamRecentFilePreviewPayload({ name: '截图.png', ref: 'team/sp-1/截图.png' }).type, 'image')
assert.equal(buildTeamRecentFilePreviewPayload({ name: '首页.html', ref: 'team/sp-1/首页.html' }).type, 'html')
assert.equal(buildTeamRecentFilePreviewPayload({ name: '归档.zip', ref: 'team/sp-1/归档.zip' }).type, '')

const ticket = {
  entryUrl: '/api/v1/chat/fs/serve/sig/1765596600/team/sp-1',
  expiresAt: 1765596600,
}
const htmlWithTicket = buildTeamRecentFilePreviewPayload(
  { name: '首页.html', ref: 'team/sp-1/首页.html' },
  ticket,
)
assert.equal(htmlWithTicket.serveUrl, ticket.entryUrl)
assert.equal(htmlWithTicket.serveExpiresAt, ticket.expiresAt)
assert.equal(htmlWithTicket.serveRef, 'team/sp-1/首页.html')
assert.equal(
  buildTeamRecentFilePreviewPayload({ name: '说明.md', ref: 'team/sp-1/说明.md' }, ticket).serveUrl,
  undefined,
)

const empty = buildTeamRecentFilePreviewPayload({ name: '文件.txt', ref: '' })
assert.equal(empty.content, '')
assert.equal(empty.downloadUrl, '')

assert.equal(teamFileParentRef('team/sp-1/年度规划/复盘.html'), 'team/sp-1/年度规划')
assert.equal(teamFileParentRef('team/sp-1/根文件.html'), 'team/sp-1')
assert.equal(
  buildWorkbenchTeamFileUrl('team/sp-1/年度规划/复盘.html'),
  '/dashboard/workspace?ref=team%2Fsp-1%2F%E5%B9%B4%E5%BA%A6%E8%A7%84%E5%88%92&open_file=team%2Fsp-1%2F%E5%B9%B4%E5%BA%A6%E8%A7%84%E5%88%92%2F%E5%A4%8D%E7%9B%98.html',
)
assert.equal(buildWorkbenchTeamFileUrl(''), '')

const folder = { name: '年度规划', ref: 'team/sp-1/年度规划', is_dir: true }
const file = { name: '复盘.html', ref: 'team/sp-1/年度规划/复盘.html', is_dir: false }
const noRefFile = { name: '仅路径.html', ref: null, is_dir: false }
assert.equal(findWorkbenchTeamFile([folder, file], file.ref), file)
assert.equal(findWorkbenchTeamFile([folder, noRefFile], 'team/sp-1/年度规划/仅路径.html'), noRefFile)
assert.equal(findWorkbenchTeamFile([folder], 'team/sp-1/年度规划/年度规划'), undefined)

console.log('ok workbench team preview link helpers')
