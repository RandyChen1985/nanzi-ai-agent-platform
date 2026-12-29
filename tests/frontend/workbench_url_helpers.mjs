import assert from 'node:assert/strict'
import {
  hasRawAuthorityAtSign,
  hasUnsafeUrlPath,
  isInternalShareUrl,
  isValidShareId,
} from '../../frontend/src/utils/workbenchUrl.ts'

const origin = 'https://platform.example.com'

assert.equal(isInternalShareUrl('/s/abc', origin), true)
assert.equal(isInternalShareUrl('/share/abc?embed=1', origin), true)
assert.equal(isInternalShareUrl('https://platform.example.com/s/abc', origin), true)
assert.equal(isInternalShareUrl('/s/abc/50%25off.html', origin), true)
assert.equal(isInternalShareUrl('/s/', origin), false)
assert.equal(isInternalShareUrl('/share/', origin), false)
assert.equal(isInternalShareUrl('/s/.', origin), false)
assert.equal(isInternalShareUrl('/s/../dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/s/..\\dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/s/%2e%2e/dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/s/%252e%252e/dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/s/%25252e%25252e/dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('/share/a/../b', origin), false)
assert.equal(isInternalShareUrl('/dashboard/workbench', origin), false)
assert.equal(isInternalShareUrl('https://evil.example.com/s/abc', origin), false)

assert.equal(hasUnsafeUrlPath('/s/a/../b'), true)
assert.equal(hasUnsafeUrlPath('/s/a/%2e%2e/b'), true)
assert.equal(hasUnsafeUrlPath('/s/a/%252e%252e/b'), true)
assert.equal(hasUnsafeUrlPath('/s/a/50%25/%252e%252e/b'), true)
assert.equal(hasUnsafeUrlPath('/s/a/50%25/%2500'), true)
assert.equal(hasUnsafeUrlPath('/s/a/%zz'), true)
assert.equal(hasUnsafeUrlPath('/s/a\\b'), true)
assert.equal(hasUnsafeUrlPath('/s/abc/50%25off.html'), false)
assert.equal(hasUnsafeUrlPath('https://bi.example.com/report/100%25_done'), false)
assert.equal(hasUnsafeUrlPath('/s/a/b?next=../x'), false)
assert.equal(hasUnsafeUrlPath('/s/a/b#../x'), false)
assert.equal(hasUnsafeUrlPath('/s/a/b?q=C:\\Users'), false)
assert.equal(hasUnsafeUrlPath('/s/a/b#C:\\Users'), false)

assert.equal(hasRawAuthorityAtSign('https://@example.com/page'), true)
assert.equal(hasRawAuthorityAtSign('https://example.com/@user'), false)
assert.equal(isValidShareId('abc_123-XYZ'), true)
assert.equal(isValidShareId('..'), false)
assert.equal(isValidShareId('a/b'), false)

console.log('ok workbench url helpers')
