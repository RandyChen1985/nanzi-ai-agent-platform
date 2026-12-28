/** 四档审批模式的共享类型与判定辅助。 */

export type ApprovalMode = 'ask' | 'allow' | 'deny' | 'unattended'

const VALID_APPROVAL_MODES: ReadonlySet<string> = new Set(['ask', 'allow', 'deny', 'unattended'])

export function isApprovalMode(value: unknown): value is ApprovalMode {
  return typeof value === 'string' && VALID_APPROVAL_MODES.has(value)
}

/**
 * 任务表单 / 任务配置回显的审批模式归一化：
 * - 合法值原样返回；
 * - 未填（空）→ 新建定时任务默认 unattended；
 * - 有值但非法（旧数据 / 拼写错误）→ fail-closed 回退 ask，不能升级成最松权限。
 */
export function normalizeTaskApprovalMode(raw: unknown): ApprovalMode {
  // 只有 null / undefined / 空字符串才是「未填」；数组等非字符串脏值
  // 不能被 String() 折成空串而落到最松的新默认，统一按非法值回退 ask。
  if (raw === null || raw === undefined) return 'unattended'
  if (typeof raw !== 'string') return 'ask'
  const value = raw.trim().toLowerCase()
  if (isApprovalMode(value)) return value
  if (value) return 'ask'
  return 'unattended'
}

/** 仅「从其他模式手动切到 unattended」需要二次确认；已在 unattended 时不重复弹。 */
export function needsUnattendedConfirmation(
  current: ApprovalMode | string,
  next: ApprovalMode | string,
): boolean {
  return next === 'unattended' && current !== 'unattended'
}
