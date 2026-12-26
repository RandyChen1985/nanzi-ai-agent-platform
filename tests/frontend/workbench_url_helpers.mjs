import assert from 'node:assert/strict'
import { hasUnsafeUrlPath, isInternalShareUrl } from '../../frontend/src/utils/workbenchUrl.ts'

const origin = 'https://platform.example.com'

assert.equal(isInternalShareUrl('/s/abc', origin), true)
assert.equal(isInternalShareUrl('/share/abc?embed=1', origin), true)
assert.equal(isInternalShareUrl('https://platform.example.com/s/abc', origin), true)
assert.equal(isInternalShareUrl('/s/../dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/s/..\\dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/s/%2e%2e/dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/share/a/../b', origin), false)
assert.equal(isInternalShareUrl('/dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('https://evil.example.com/s/abc', origin), false)

assert.equal(hasUnsafeUrlPath('/s/a/../b'), true)
assert.equal(hasUnsafeUrlPath('/s/a/%2e%2e/b'), true)
assert.equal(hasUnsafeUrlPath('/s/a\\b'), true)
assert.equal(hasUnsafeUrlPath('/s/a/b?next=../x'), false)
assert.equal(hasUnsafeUrlPath('/s/a/b#../x'), false)
assert.equal(hasUnsafeUrlPath('/s/a/b?q=C:\\Users'), false)
assert.equal(hasUnsafeUrlPath('/s/a/b#C:\\Users'), false)

console.log('ok workbench url helpers')
