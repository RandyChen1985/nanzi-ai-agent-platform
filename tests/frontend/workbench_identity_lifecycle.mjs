import assert from "node:assert/strict"
import {
  normalizeWorkbenchUserId,
  resolveWorkbenchDraftWriteTarget,
  resolveWorkbenchIdentityAction,
  workbenchDraftStorageKey,
  workbenchUserIdFromStorageValue,
} from "../../frontend/src/utils/workbenchIdentityLifecycle.ts"

assert.equal(normalizeWorkbenchUserId(null), null)
assert.equal(normalizeWorkbenchUserId("  "), null)
assert.equal(normalizeWorkbenchUserId(" 42 "), "42")

assert.equal(workbenchUserIdFromStorageValue(null), null)
assert.equal(workbenchUserIdFromStorageValue('{"user_id":" 7 "}'), "7")
assert.equal(workbenchUserIdFromStorageValue('{"id":8}'), "8")
assert.equal(workbenchUserIdFromStorageValue("{bad json"), null)

// 草稿归属 A、当前已是 B 时，正常保存必须被阻止：既不能写 B key，也不能误删 B 草稿。
const ownerA = "account-a"
const currentB = "account-b"
const ownerAKey = workbenchDraftStorageKey(ownerA)
const currentBKey = workbenchDraftStorageKey(currentB)
assert.ok(ownerAKey && currentBKey && ownerAKey !== currentBKey)

const storage = new Map([[currentBKey, '{"draft":"B-existing"}']])
const blockedTarget = resolveWorkbenchDraftWriteTarget(ownerA, currentB)
assert.equal(blockedTarget.blocked, true)
assert.equal(blockedTarget.key, null)
if (!blockedTarget.blocked && blockedTarget.key) {
  storage.set(blockedTarget.key, '{"draft":"A-leaked"}')
}
assert.equal(storage.get(currentBKey), '{"draft":"B-existing"}')
assert.equal(storage.has(ownerAKey), false)

const sameAccountTarget = resolveWorkbenchDraftWriteTarget(ownerA, ownerA)
assert.deepEqual(sameAccountTarget, { key: ownerAKey, blocked: false })

// 显式换号前的最后一次 owner-only flush 只能写回 A 自己的 key，B 草稿保持不变。
const switchTarget = resolveWorkbenchDraftWriteTarget(ownerA, currentB, {
  preserveOwnerDraft: true,
})
assert.deepEqual(switchTarget, { key: ownerAKey, blocked: false })
if (switchTarget.key) storage.set(switchTarget.key, '{"draft":"A-final"}')
assert.equal(storage.get(ownerAKey), '{"draft":"A-final"}')
assert.equal(storage.get(currentBKey), '{"draft":"B-existing"}')

assert.equal(resolveWorkbenchIdentityAction("1", "1"), "none")
assert.equal(resolveWorkbenchIdentityAction(null, "1"), "none") // 首屏水合
assert.equal(resolveWorkbenchIdentityAction("1", null), "none") // 本页登走路由守卫
assert.equal(resolveWorkbenchIdentityAction("1", null, { external: true }), "login")
assert.equal(resolveWorkbenchIdentityAction(null, null, { external: true }), "login")
assert.equal(resolveWorkbenchIdentityAction("1", "2"), "reload")
assert.equal(resolveWorkbenchIdentityAction("1", "2", { external: true }), "reload")
assert.equal(resolveWorkbenchIdentityAction(null, "2", { external: true }), "reload")

console.log("ok workbench identity lifecycle")
