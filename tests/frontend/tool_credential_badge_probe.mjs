import assert from 'node:assert/strict'

import { pendingCredentialHeaders } from '../../frontend/src/utils/toolBundle.ts'

const headers = {
  'PRIVATE-TOKEN': '${CREDENTIAL:private-token}',
  'X-Other': '${CREDENTIAL:other}',
  'X-Trace': 'static',
}

assert.deepEqual(pendingCredentialHeaders(headers), ['PRIVATE-TOKEN', 'X-Other'])
assert.deepEqual(
  pendingCredentialHeaders(headers, ['PRIVATE-TOKEN']),
  ['X-Other'],
  '已有有效绑定的 Header 不算「待补凭据」',
)
assert.deepEqual(
  pendingCredentialHeaders(headers, ['PRIVATE-TOKEN', 'X-Other']),
  [],
  '所有占位 Header 都有绑定时徽标应消失',
)

assert.deepEqual(
  pendingCredentialHeaders({
    Authorization: 'Bearer ${CREDENTIAL:authorization}',
    'X-Secret-Field': '${secret:mail.smtp.password}',
  }),
  ['Authorization', 'X-Secret-Field'],
  '带认证前缀或 ${secret:...} 字段引用的未绑定 Header 也要算待补凭据',
)

console.log('API 工具凭据徽标探针通过')
