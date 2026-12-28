import assert from "node:assert/strict"
import {
  resolveWorkbenchPersistBaselineMerge,
  resolveWorkbenchPersistResponseDisposition,
} from "../../frontend/src/utils/workbenchPersistLifecycle.ts"

// 最小模型：模拟布局 save 队列 + 服务端 revision 乐观锁。
// 响应处理必须与 useWorkbenchLayout.persistLayoutNow 的决策保持一致：
//   1) 先由 disposition 决定是否整体作废；
//   2) 未作废时合并成功响应的基线/revision；
//   3) 只有仍在页面上的响应才能同步模块级个人卡片 ID。
function createLayoutModel() {
  return {
    localRevision: 1,
    lastSavedBaselineSeq: 0,
    lifecycleAbandoned: false,
    sameOwner: true,
    scopeDisposed: false,
    modulePersonalIdsSyncs: 0,
  }
}

function applyPersistSuccess(model, requestSeq, serverRevision) {
  const disposition = resolveWorkbenchPersistResponseDisposition({
    lifecycleAbandoned: model.lifecycleAbandoned,
    sameOwner: model.sameOwner,
    scopeDisposed: model.scopeDisposed,
  })
  if (disposition === "abandon") return { disposition, acceptedBaseline: false }
  const baseline = resolveWorkbenchPersistBaselineMerge({
    validData: true,
    requestSeq,
    lastSavedBaselineSeq: model.lastSavedBaselineSeq,
    responseRevision: serverRevision,
    localRevision: model.localRevision,
  })
  if (baseline.acceptedBaseline) {
    model.lastSavedBaselineSeq = requestSeq
    if (disposition === "apply") model.modulePersonalIdsSyncs += 1
    if (model.localRevision !== baseline.revision) {
      model.localRevision = baseline.revision
    }
  }
  return { disposition, acceptedBaseline: baseline.acceptedBaseline }
}

function putLayout(server, revisionAtSend) {
  if (revisionAtSend !== server.revision) return { status: 409 }
  server.revision += 1
  return { status: 200, revision: server.revision }
}

// 在途 PUT + 卸载后排队最后一笔：
// P1 发出时 revision=1，服务端成功落库后 revision=2；
// P1 响应到达前组件卸载，onScopeDispose 排队 P2 并置 scopeDisposed=true。
const model = createLayoutModel()
const server = { revision: 1 }
const firstPut = putLayout(server, model.localRevision)
assert.equal(firstPut.status, 200)

model.scopeDisposed = true
const firstResponse = applyPersistSuccess(model, 1, firstPut.revision)
assert.equal(firstResponse.disposition, "finalize-after-dispose")
assert.equal(firstResponse.acceptedBaseline, true)
assert.equal(model.localRevision, 2) // 卸载后仍合并服务端确认的 revision
assert.equal(model.modulePersonalIdsSyncs, 0) // 但不能改写模块级个人卡片 ID

// 排队的 P2 真正发出时读取闭包内最新 revision，而不是 P1 入队时的旧 revision。
const queuedPut = putLayout(server, model.localRevision)
assert.equal(queuedPut.status, 200, "在途 PUT 的 revision 未合并时，排队的最后一笔会 409")
assert.equal(server.revision, 3)

// 回归负例：旧逻辑若在 scopeDisposed 时直接作废响应、不合并 revision，
// 排队的最后一笔必然用 revision=1 撞 409。
const staleRevision = 1
assert.equal(putLayout({ revision: 2 }, staleRevision).status, 409)

// 身份切换/owner 不一致仍然整份作废，不能合并旧账号响应。
assert.equal(
  resolveWorkbenchPersistResponseDisposition({
    lifecycleAbandoned: true,
    sameOwner: true,
    scopeDisposed: false,
  }),
  "abandon",
)
assert.equal(
  resolveWorkbenchPersistResponseDisposition({
    lifecycleAbandoned: false,
    sameOwner: false,
    scopeDisposed: false,
  }),
  "abandon",
)

console.log("ok workbench persist lifecycle")
