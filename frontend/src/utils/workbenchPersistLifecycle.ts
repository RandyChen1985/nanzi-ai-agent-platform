/**
 * 工作台布局持久化的响应处理纯函数。
 *
 * 抽离出来是为了能用 Node 行为测试复现「在途 PUT + 组件卸载后排队最后一笔保存」：
 * 卸载后响应不能再回写页面状态，但必须允许把服务端已确认的 revision/基线合并进
 * 闭包，否则上一笔 PUT 确认的新 revision 被丢弃，排队中的最后一笔仍拿旧 revision
 * 去保存，必然撞 409 而丢掉最后一次自动保存。
 */

export type WorkbenchPersistResponseDisposition =
  | "abandon"
  | "finalize-after-dispose"
  | "apply"

export interface WorkbenchPersistResponseGuard {
  lifecycleAbandoned: boolean
  sameOwner: boolean
  scopeDisposed: boolean
}

/**
 * - abandon：身份已切换或布局 owner 不一致，整份响应丢弃；
 * - finalize-after-dispose：组件已卸载但身份未变，只允许把服务端确认的
 *   revision/基线合并进闭包，供排队保存继续使用，不能回写 UI 或模块级缓存；
 * - apply：正常回写。
 */
export function resolveWorkbenchPersistResponseDisposition(
  guard: WorkbenchPersistResponseGuard,
): WorkbenchPersistResponseDisposition {
  if (guard.lifecycleAbandoned || !guard.sameOwner) return "abandon"
  if (guard.scopeDisposed) return "finalize-after-dispose"
  return "apply"
}

export interface WorkbenchPersistBaselineCandidate {
  validData: boolean
  requestSeq: number
  lastSavedBaselineSeq: number
  responseRevision: number | null | undefined
  localRevision: number
}

export interface WorkbenchPersistBaselineMerge {
  acceptedBaseline: boolean
  revision: number
}

/**
 * 成功响应确认的服务端基线是否可以合并。响应比已确认基线旧时不覆盖基线；
 * 有效响应则返回服务端 revision，即使页面已经卸载也要让后续排队请求用上它。
 */
export function resolveWorkbenchPersistBaselineMerge(
  candidate: WorkbenchPersistBaselineCandidate,
): WorkbenchPersistBaselineMerge {
  if (!candidate.validData || candidate.requestSeq < candidate.lastSavedBaselineSeq) {
    return { acceptedBaseline: false, revision: candidate.localRevision }
  }
  const responseRevision =
    typeof candidate.responseRevision === "number"
      ? candidate.responseRevision
      : candidate.localRevision
  return { acceptedBaseline: true, revision: responseRevision }
}
