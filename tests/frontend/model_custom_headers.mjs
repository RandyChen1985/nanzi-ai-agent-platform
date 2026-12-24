import assert from 'node:assert/strict'
import {
  createCustomHeaderRow,
  customHeaderHasContextExpr,
  customHeaderRowsCount,
  customHeaderRowsFromModel,
  customHeaderSource,
  serializeCustomHeaderRows,
  validateCustomHeaderRows,
} from '../../frontend/src/utils/modelCustomHeaders.ts'

const rows = customHeaderRowsFromModel([
  { name: 'X-Tenant-Id', value: '{user.dept_code}' },
  { name: 'X-Request-Source', value: 'nanzi-console' },
  { name: 'X-Gateway-Token', credential_id: 'cred-1' },
])

assert.equal(customHeaderHasContextExpr('{user.email}'), true)
assert.equal(customHeaderHasContextExpr('{username}'), false)
assert.equal(customHeaderSource(rows[0]), 'context')
assert.equal(customHeaderSource(rows[1]), 'manual')
assert.equal(customHeaderSource(rows[2]), 'cred')
assert.equal(customHeaderRowsCount(rows), 3)
assert.equal(validateCustomHeaderRows(rows), '')

assert.deepEqual(serializeCustomHeaderRows([...rows, createCustomHeaderRow()]), [
  { name: 'X-Tenant-Id', value: '{user.dept_code}' },
  { name: 'X-Request-Source', value: 'nanzi-console' },
  { name: 'X-Gateway-Token', value: '', credential_id: 'cred-1' },
])

assert.match(
  validateCustomHeaderRows([
    createCustomHeaderRow({ name: 'X-Tenant', value: 'a' }),
    createCustomHeaderRow({ name: 'x-tenant', value: 'b' }),
  ]),
  /重复/,
)
assert.match(
  validateCustomHeaderRows([createCustomHeaderRow({ name: 'Authorization', value: 'x' })]),
  /内置/,
)
assert.match(
  validateCustomHeaderRows([
    createCustomHeaderRow({ name: 'X-Test', value: 'fixed', credential_id: 'cred-1' }),
  ]),
  /不能再填写固定值/,
)
assert.match(
  validateCustomHeaderRows([createCustomHeaderRow({ name: 'Bad Header', value: 'x' })]),
  /非法字符/,
)

const pendingCredential = createCustomHeaderRow({ name: 'X-Pending' })
pendingCredential.credentialPickerOpen = true
assert.equal(customHeaderSource(pendingCredential), 'cred')
assert.match(validateCustomHeaderRows([pendingCredential]), /尚未选择凭据/)

console.log('model custom headers helpers ok')
