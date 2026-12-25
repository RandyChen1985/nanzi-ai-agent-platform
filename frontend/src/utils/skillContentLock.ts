/**
 * 技能工作台：公共技能的内容锁罩判定。
 *
 * 只有平台技能（非 personal）会被权限/启用状态挡住；普通用户遇到
 * `forbidden: true` 或 `enabled: false`（口径复用 isSkillEnabled）时，
 * 卡片与列表都改为不可查看的锁罩。个人技能是用户自己的资产，不受影响；
 * 平台技能管理员（element:skills:admin）仍要能进入详情与管理，不能被锁罩误伤。
 *
 * 展示文案与判定放在同一处，卡片、列表和点击守卫才不会各说各话。
 */

import { isSkillEnabled } from './skillEnabled'

export type SkillContentLockReason = 'forbidden' | 'disabled' | 'both'

export interface SkillContentLockLike {
  scope?: string | null
  forbidden?: boolean | null
  enabled?: unknown
}

export interface SkillContentLockInfo {
  code: SkillContentLockReason
  badge: string
  reason: string
  hint: string
  need: string
}

const LOCK_COPY: Record<SkillContentLockReason, Omit<SkillContentLockInfo, 'code'>> = {
  forbidden: {
    badge: '无权限',
    reason: '当前账号未获该技能的使用权限。',
    hint: '如需使用，请联系管理员解除限制。',
    need: '需管理员解除限制',
  },
  disabled: {
    badge: '已禁用',
    reason: '该技能已被管理员禁用，暂时无法查看。',
    hint: '管理员重新启用后可恢复查看。',
    need: '需管理员重新启用',
  },
  both: {
    badge: '无权限 · 已禁用',
    reason: '当前账号未获该技能的使用权限，且该技能已被管理员禁用。',
    hint: '如需使用，请联系管理员解除限制并重新启用。',
    need: '需解除限制并重新启用',
  },
}

/**
 * 返回套在平台技能上的锁罩说明；可正常查看时返回 null。
 *
 * `forbidden` 只认严格布尔 true（与 `skillForbidden.ts` 同一口径），
 * 不用真值判断，避免旧接口的 `"false"` 把可用技能误锁。
 */
export function getSkillContentLockInfo(
  skill?: SkillContentLockLike | null,
  canManagePlatformSkills = false,
): SkillContentLockInfo | null {
  if (!skill || canManagePlatformSkills) return null
  if (skill.scope === 'personal') return null

  const forbidden = skill.forbidden === true
  const disabled = !isSkillEnabled(skill.enabled)
  if (!forbidden && !disabled) return null

  const code: SkillContentLockReason =
    forbidden && disabled ? 'both' : forbidden ? 'forbidden' : 'disabled'
  return { code, ...LOCK_COPY[code] }
}

export function isSkillContentLocked(
  skill?: SkillContentLockLike | null,
  canManagePlatformSkills = false,
): boolean {
  return getSkillContentLockInfo(skill, canManagePlatformSkills) !== null
}
