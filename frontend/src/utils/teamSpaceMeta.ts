/**
 * 团队空间树行的副标题文案：「谁 · 多久前建的」。
 *
 * 抽成纯函数而不是写在组件里，是因为这里最容易出「残句」：
 * `owner_user_name` 为空、`created_at` 为空、两者都为空，三种组合拼出来的字符串
 * 一旦不留神就会变成「· 创建」「 · 3 天前创建」这种残缺文案。纯函数才能被
 * `tests/frontend/team_space_meta_probe.cjs` 真跑着验证。
 *
 * 口径：
 * - 名字为空且 `owner_user_id > 0` → 账号已删除；
 * - 名字为空且 `owner_user_id` 为 0 → 未指派负责人（无主空间，含义不同，不能混成一句）；
 * - `created_at` 为空（老数据）→ 整段省略，不显示「时间未知」这种占位。
 */

export interface TeamSpaceMetaInput {
  owner_user_id?: number | null
  owner_user_name?: string | null
  created_at?: string | null
}

/** 副标题里的「谁」。 */
export function spaceOwnerLabel(space: TeamSpaceMetaInput): string {
  const name = (space.owner_user_name || '').trim()
  if (name) return name
  return space.owner_user_id ? '已删除账号' : '未指派负责人'
}

const MINUTE_MS = 60_000
const HOUR_MS = 3_600_000
const DAY_MS = 86_400_000

/** 解析后端时间：兼容 `YYYY-MM-DD HH:MM:SS`（Safari 不认空格）与 ISO。 */
function parseCreatedAt(value: string): Date | null {
  const raw = value.includes('T') ? value : value.replace(' ', 'T')
  const at = new Date(raw)
  return Number.isNaN(at.getTime()) ? null : at
}

/**
 * 创建时间的天粒度相对文案：刚刚 / X 分钟前 / X 小时前 / 昨天 / X 天前 / 11-28。
 *
 * 为什么不复用 `utils/date.ts` 的 `formatRelativeTime`：那个是为「最近一次失败」设计的，
 * 分钟级精度、超过两天就切成 `12-04 15:32`。团队空间的创建时间动辄几个月前，
 * 套上去会得到「2026-08-15 10:22创建」，比空间名还长；这里只要「多久以前」这一档精度。
 */
export function formatCreatedRelative(
  value: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!value) return ''
  const at = parseCreatedAt(value)
  if (!at) return ''
  const diff = now - at.getTime()
  if (!Number.isFinite(diff)) return ''
  // 时钟漂移 / 服务端稍快：按「刚刚」处理，不显示「-3 分钟前」
  if (diff < MINUTE_MS) return '刚刚'
  if (diff < HOUR_MS) return `${Math.max(1, Math.floor(diff / MINUTE_MS))} 分钟前`
  if (diff < DAY_MS) return `${Math.floor(diff / HOUR_MS)} 小时前`
  const days = Math.floor(diff / DAY_MS)
  if (days === 1) return '昨天'
  if (days < 30) return `${days} 天前`
  const pad = (n: number) => String(n).padStart(2, '0')
  const monthDay = `${pad(at.getMonth() + 1)}-${pad(at.getDate())}`
  // 跨年补上年份，否则「11-28」会被读成今年的事
  return at.getFullYear() === new Date(now).getFullYear() ? monthDay : `${at.getFullYear()}-${monthDay}`
}

/** 副标题里的「何时」，形如「3 天前创建」；没有创建时间时返回空串。 */
export function spaceCreatedRelative(
  space: TeamSpaceMetaInput,
  now: number = Date.now(),
): string {
  const relative = formatCreatedRelative(space.created_at, now)
  return relative ? `${relative}创建` : ''
}

/** 第二行的完整文案。两段都可能缺，缺哪段就少哪段，绝不补分隔符。 */
export function spaceMetaLine(
  space: TeamSpaceMetaInput,
  now: number = Date.now(),
): string {
  const owner = spaceOwnerLabel(space)
  const created = spaceCreatedRelative(space, now)
  return created ? `${owner} · ${created}` : owner
}

/**
 * 悬停提示：精确到分钟。
 *
 * 相对时间读得快，但排查「这个空间到底哪天建的」需要确切时刻；两者并存才不别扭。
 */
export function spaceMetaTitle(
  space: TeamSpaceMetaInput,
  now: number = Date.now(),
): string {
  const owner = spaceOwnerLabel(space)
  if (!space.created_at) return `负责人：${owner}`
  const at = parseCreatedAt(space.created_at)
  if (!at) return `负责人：${owner}`
  void now
  const pad = (n: number) => String(n).padStart(2, '0')
  const exact = `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())} ${pad(at.getHours())}:${pad(at.getMinutes())}`
  return `负责人：${owner} · ${exact} 创建`
}
