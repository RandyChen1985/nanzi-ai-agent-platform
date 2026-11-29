// 用 node 真跑分享页目录折叠的默认形态推导：断点写错一次，移动端就会默认展开、
// 把 720px 的正文挤到 400px，而这类错误在单测之外几乎发现不了。
import assert from 'node:assert/strict'

import {
  TOC_HIDDEN_MAX_WIDTH,
  TOC_MODE_STORAGE_KEY,
  TOC_RAIL_MAX_WIDTH,
  isTocMode,
  readTocMode,
  resolveDefaultTocMode,
  writeTocMode,
} from '../../frontend/src/utils/shareReaderToc.ts'

/** 假 storage：可以模拟隐私模式下 setItem / getItem 直接抛错的行为。 */
function makeStorage(initial = null, { throwOnGet = false, throwOnSet = false } = {}) {
  const map = new Map(initial === null ? [] : [[TOC_MODE_STORAGE_KEY, initial]])
  return {
    getItem(key) {
      if (throwOnGet) throw new Error('storage blocked')
      return map.has(key) ? map.get(key) : null
    },
    setItem(key, value) {
      if (throwOnSet) throw new Error('storage blocked')
      map.set(key, String(value))
    },
    removeItem(key) {
      map.delete(key)
    },
    get length() {
      return map.size
    },
    key(index) {
      return [...map.keys()][index] ?? null
    },
    clear() {
      map.clear()
    },
  }
}

// ---- 断点：宽屏展开、中屏图标条、窄屏收起（边界是「低于才降档」） ----
assert.equal(TOC_RAIL_MAX_WIDTH, 1080)
assert.equal(TOC_HIDDEN_MAX_WIDTH, 820)
assert.equal(resolveDefaultTocMode(1440), 'expand')
assert.equal(resolveDefaultTocMode(TOC_RAIL_MAX_WIDTH), 'expand')
assert.equal(resolveDefaultTocMode(TOC_RAIL_MAX_WIDTH - 1), 'rail')
assert.equal(resolveDefaultTocMode(TOC_HIDDEN_MAX_WIDTH), 'rail')
assert.equal(resolveDefaultTocMode(TOC_HIDDEN_MAX_WIDTH - 1), 'hidden')
assert.equal(resolveDefaultTocMode(375), 'hidden')

// ---- 偏好优先于宽度：用户在手机上收起了目录，换到桌面不该被强行展开 ----
assert.equal(resolveDefaultTocMode(1440, 'hidden'), 'hidden')
assert.equal(resolveDefaultTocMode(375, 'expand'), 'expand')
assert.equal(resolveDefaultTocMode(1000, 'rail'), 'rail')
assert.equal(resolveDefaultTocMode(1440, 'float'), 'float')

// ---- 脏数据 / 缺失 / 非法宽度一律回落成按宽度推导 ----
assert.equal(resolveDefaultTocMode(1440, 'collapsed'), 'expand')
assert.equal(resolveDefaultTocMode(1440, ''), 'expand')
assert.equal(resolveDefaultTocMode(1440, null), 'expand')
assert.equal(resolveDefaultTocMode(Number.NaN), 'expand')
assert.equal(resolveDefaultTocMode(0), 'expand')

// ---- 合法值判定 ----
assert.equal(isTocMode('expand'), true)
assert.equal(isTocMode('rail'), true)
assert.equal(isTocMode('hidden'), true)
assert.equal(isTocMode('float'), true)
assert.equal(isTocMode('EXPAND'), false)
assert.equal(isTocMode(null), false)
assert.equal(isTocMode(1), false)

// ---- 存储读写 ----
const storage = makeStorage()
assert.equal(readTocMode(storage), null, '空存储应返回 null 而不是默认值')
writeTocMode('rail', storage)
assert.equal(readTocMode(storage), 'rail')
writeTocMode('hidden', storage)
assert.equal(readTocMode(storage), 'hidden')

assert.equal(readTocMode(makeStorage('nonsense')), null, '非法值不能被当成偏好')
assert.equal(readTocMode(makeStorage('expand')), 'expand')

// 隐私模式：读写抛错都不能把页面带崩，也不能把偏好当成写成功
const blocked = makeStorage('rail', { throwOnGet: true, throwOnSet: true })
assert.equal(readTocMode(blocked), null)
assert.doesNotThrow(() => writeTocMode('expand', blocked))
assert.equal(readTocMode(blocked), null)

assert.equal(readTocMode(null), null)
assert.doesNotThrow(() => writeTocMode('expand', null))

console.log('分享页目录折叠测试全部通过')
