/**
 * 技能工作台的「高级筛选」纯逻辑。
 *
 * 平台技能和个人技能的筛选维度不同（平台看发布人 / 绑定 / 有无发布记录，个人看发布状态），
 * 这些判断如果内联在 `.vue` 里，边界（时间窗边界、没有发布记录、未发布状态）只能靠手点，
 * 所以抽成纯函数用 node 直接跑。
 */

export type FilterScope = 'platform' | 'personal'

/** 高级筛选状态：每个维度都是多选，空数组 = 不限制。 */
export interface AdvancedFilters {
  /** 平台技能：发布人姓名（含「已注销用户」） */
  publishers: string[]
  /** `on` / `off` */
  enabled: string[]
  /** 平台技能：`bound` / `unbound` */
  bound: string[]
  /** 平台技能：`has`（有发布谱系）/ `none`（手工拷进目录） */
  lineage: string[]
  /** 个人技能：`NONE` / `PENDING` / `PUBLISHED` / `REJECTED` / `WITHDRAWN` / `REVOKED` */
  status: string[]
  /** `7` / `30` / `older`（按天，互斥语义上是 OR） */
  recent: string[]
}

export const createAdvancedFilters = (): AdvancedFilters => ({
  publishers: [],
  enabled: [],
  bound: [],
  lineage: [],
  status: [],
  recent: [],
})

/** 参与筛选的最小字段集合：由视图层把后端 Skill 归一化成这个形状。 */
export interface FilterableSkill {
  id: string
  name: string
  enabled: boolean
  /** 毫秒时间戳（后端给的是秒，视图层负责转换） */
  modifiedAt: number
  /** 平台技能的发布人；`null` 表示没有发布记录（不是「已注销用户」） */
  publisherName: string | null
  bindingCount: number
  /** 个人技能的发布状态；`null` 表示从未提交 */
  publicationStatus: string | null
  /** 平台锁定态（无权限/已禁用且非管理员）：隐藏的时间/发布人/绑定/谱系不参与筛选命中 */
  locked?: boolean
}

const DAY_MS = 24 * 60 * 60 * 1000

export const PUBLICATION_STATUS_LABELS: Record<string, string> = {
  NONE: '未发布',
  PENDING: '审核中',
  PUBLISHED: '已发布',
  REJECTED: '已驳回',
  WITHDRAWN: '已撤销',
  REVOKED: '已下架',
}

const RECENT_LABELS: Record<string, string> = {
  7: '近 7 天更新',
  30: '近 30 天更新',
  older: '30 天前更新',
}

/** 单个技能是否命中当前筛选（各维度之间是 AND；同一维度内多值是 OR）。 */
export function matchesAdvancedFilters(
  skill: FilterableSkill,
  filters: AdvancedFilters,
  scope: FilterScope,
  now: number = Date.now(),
): boolean {
  if (filters.enabled.length && !filters.enabled.includes(skill.enabled ? 'on' : 'off')) {
    return false
  }

  if (filters.recent.length) {
    if (skill.locked) return false
    const age = now - skill.modifiedAt
    const matched =
      (filters.recent.includes('7') && age <= 7 * DAY_MS) ||
      (filters.recent.includes('30') && age <= 30 * DAY_MS) ||
      (filters.recent.includes('older') && age > 30 * DAY_MS)
    if (!matched) return false
  }

  if (scope === 'platform') {
    if (filters.publishers.length) {
      if (skill.locked || !skill.publisherName || !filters.publishers.includes(skill.publisherName)) return false
    }
    if (filters.bound.length) {
      if (skill.locked) return false
      const key = skill.bindingCount > 0 ? 'bound' : 'unbound'
      if (!filters.bound.includes(key)) return false
    }
    if (filters.lineage.length) {
      if (skill.locked) return false
      const key = skill.publisherName ? 'has' : 'none'
      if (!filters.lineage.includes(key)) return false
    }
  } else if (filters.status.length) {
    const key = skill.publicationStatus || 'NONE'
    if (!filters.status.includes(key)) return false
  }

  return true
}

/** 已选条件总数：筛选按钮右上角的角标用它。 */
export function countActiveFilters(filters: AdvancedFilters, scope: FilterScope): number {
  const shared = filters.enabled.length + filters.recent.length
  return scope === 'platform'
    ? shared + filters.publishers.length + filters.bound.length + filters.lineage.length
    : shared + filters.status.length
}

/** 已选条件的可读描述（chips 行）。`key` 形如 `group:value`，供移除时定位。 */
export function describeActiveFilters(
  filters: AdvancedFilters,
  scope: FilterScope,
): Array<{ key: string; label: string }> {
  const out: Array<{ key: string; label: string }> = []

  if (scope === 'platform') {
    filters.publishers.forEach((value) => out.push({ key: `publishers:${value}`, label: `发布人：${value}` }))
    filters.bound.forEach((value) =>
      out.push({ key: `bound:${value}`, label: value === 'bound' ? '已绑定' : '未绑定' }),
    )
    filters.lineage.forEach((value) =>
      out.push({ key: `lineage:${value}`, label: value === 'has' ? '有发布记录' : '无发布记录' }),
    )
  } else {
    filters.status.forEach((value) =>
      out.push({ key: `status:${value}`, label: PUBLICATION_STATUS_LABELS[value] || value }),
    )
  }

  filters.enabled.forEach((value) =>
    out.push({ key: `enabled:${value}`, label: value === 'on' ? '已启用' : '已禁用' }),
  )
  filters.recent.forEach((value) =>
    out.push({ key: `recent:${value}`, label: RECENT_LABELS[value] || value }),
  )

  return out
}

/**
 * 选项旁边的数量：应用「除本组外」的所有条件后，再按该选项过滤能剩几条。
 *
 * 这样点之前就知道会不会筛空；只把本组去掉，避免出现「所有选项都显示 0」。
 */
export function countForOption(
  skills: FilterableSkill[],
  filters: AdvancedFilters,
  scope: FilterScope,
  group: string,
  value: string,
  now: number = Date.now(),
): number {
  const probe: AdvancedFilters = { ...filters, [group]: [value] } as AdvancedFilters
  return skills.filter((skill) => matchesAdvancedFilters(skill, probe, scope, now)).length
}

/** 平台技能里出现过的发布人姓名（去重、排序），供发布人选项渲染。 */
export function availablePublisherNames(skills: FilterableSkill[]): string[] {
  const names = new Set<string>()
  for (const skill of skills) {
    if (skill.publisherName) names.add(skill.publisherName)
  }
  return [...names].sort((a, b) => a.localeCompare(b, 'zh-Hans-CN'))
}
