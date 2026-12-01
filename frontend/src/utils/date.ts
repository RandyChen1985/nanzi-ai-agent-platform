export const formatDate = (dateStr: string) => {
  if (!dateStr) return "-";
  const date = new Date(dateStr);
  const now = new Date();
  const diff = now.getTime() - date.getTime();

  // Less than 1 minute
  if (diff < 60000) {
    return "刚刚";
  }
  // Less than 1 hour
  if (diff < 3600000) {
    return `${Math.floor(diff / 60000)} 分钟前`;
  }
  // Less than 1 day
  if (diff < 86400000) {
    return `${Math.floor(diff / 3600000)} 小时前`;
  }
  // Less than 7 days
  if (diff < 604800000) {
    return `${Math.floor(diff / 86400000)} 天前`;
  }

  // Otherwise show date
  return date.toLocaleDateString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
};

/**
 * 「今天 19:47 / 昨天 19:47 / 11-09 19:47」。
 *
 * 后端返回的是带 `Z` 的 UTC ISO（见 `app/api/portal/endpoints/secrets.py::_iso`），
 * `new Date` 会正确转成本地时区。**不要**去掉时区标记后当本地时间解析——那是把
 * UTC 当成本地，在 UTC+8 下整整差 8 小时，19:47 用过的凭据会显示成「今天 11:47」。
 *
 * 兼容老的 `YYYY-MM-DD HH:MM:SS`（空格分隔）：这种字符串没有时区信息，
 * `new Date` 在 Safari 下还会直接返回 Invalid Date，所以先换成 `T`。
 */
export function shortTime(value: string | null | undefined): string {
  if (!value) return '从未'
  const date = new Date(value.includes('T') ? value : value.replace(' ', 'T'))
  if (Number.isNaN(date.getTime())) return '—'
  const now = new Date()
  const sameDay = date.toDateString() === now.toDateString()
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  if (sameDay) return `今天 ${hh}:${mm}`
  if (date.toDateString() === yesterday.toDateString()) return `昨天 ${hh}:${mm}`
  return `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${hh}:${mm}`
}

/**
 * 短列表用的相对时间：刚刚 / N 分钟前 / N 小时前 / 昨天 HH:mm / MM-DD HH:mm。
 *
 * 概览的「最近失败」原来只渲染 `HH:mm`。接口返回的是无时区的本地时间戳，
 * 于是一条上周的失败和刚刚发生的长得一模一样——用户看到「15:52」会以为今天
 * 下午又挂了一次。相对时间把「不是今天」写进文案本身；需要精确时刻时由调用方
 * 用 `title` 悬停展示。
 *
 * `now` 可注入：页面开着不动时「刚刚」会一直停在刚刚，调用方按定时器重算即可。
 */
export function formatRelativeTime(
  value: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!value) return ''
  // 兼容 `YYYY-MM-DD HH:MM:SS`（Safari 不认空格）与纯日期 `YYYY-MM-DD`（防按 UTC 00:00 解析偏移）
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(value.trim())
    ? `${value.trim()}T00:00:00`
    : (value.includes('T') ? value : value.replace(' ', 'T'))
  const date = new Date(normalized)
  if (Number.isNaN(date.getTime())) return ''

  const diff = now - date.getTime()
  const pad = (n: number) => String(n).padStart(2, '0')
  const clock = `${pad(date.getHours())}:${pad(date.getMinutes())}`

  // 未来时间（时钟漂移、服务端稍快）按「刚刚」处理，不显示「-3 分钟前」
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`

  const today = new Date(now)
  const yesterday = new Date(now)
  yesterday.setDate(today.getDate() - 1)
  if (date.toDateString() === yesterday.toDateString()) return `昨天 ${clock}`

  const monthDay = `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  if (date.getFullYear() === today.getFullYear()) return `${monthDay} ${clock}`
  return `${date.getFullYear()}-${monthDay} ${clock}`
}
