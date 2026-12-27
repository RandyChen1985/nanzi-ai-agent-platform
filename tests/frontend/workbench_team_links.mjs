import assert from 'node:assert/strict'
import { buildTeamRecentFilePreviewPayload } from '../../frontend/src/utils/workbenchTeamLinks.ts'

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

const empty = buildTeamRecentFilePreviewPayload({ name: '文件.txt', ref: '' })
assert.equal(empty.content, '')
assert.equal(empty.downloadUrl, '')

console.log('ok workbench team preview link helpers')
