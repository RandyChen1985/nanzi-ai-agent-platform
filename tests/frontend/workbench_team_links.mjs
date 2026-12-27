import assert from 'node:assert/strict'
import {
  buildWorkbenchTeamFileUrl,
  findWorkbenchTeamFile,
  teamFileParentRef,
} from '../../frontend/src/utils/workbenchTeamLinks.ts'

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

console.log('ok workbench team link helpers')
