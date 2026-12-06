/**
 * 沙箱空闲计时的解析与文案。
 *
 * 为什么集中在这里：同一件事（「还剩多久回收」）在聊天输入框浮标、「我的沙箱」弹层、
 * 管理台实例列表三处都要说，而历史上三处各拼一套：浮标只有运行时长、弹层有剩余分钟、
 * 管理台有秒数。用户看到的三句话互相对不上，也无从判断「现在到底闲了多久」。
 *
 * 口径与后端 `compute_sandbox_idle_snapshot()` 一致：
 * - `effectiveIdleSeconds` 是**实际生效**阈值（配置 × 会话引用倍数），不是裸配置值；
 * - `busy` 为真时说明有执行在跑（心跳持续刷新），此时不显示倒计时；
 * - 拿不到计时（未受管 / 多副本）时返回 `known: false`，界面要降级而不是编造 0。
 */

export interface SandboxIdleSnapshot {
  /** 已经空闲多少秒；null = 不知道 */
  idleSeconds: number | null
  /** 距离回收还剩多少秒；null = 不知道 */
  idleSecondsLeft: number | null
  /** 实际生效阈值（已乘会话引用倍数）；null = 后端没给 */
  effectiveIdleSeconds: number | null
  /** 阈值倍数：会话持有引用时 > 1（默认 2） */
  idleMultiplier: number
  /** 会话引用数，用于解释「为什么阈值是 60 分」 */
  refcount: number
  /** 当前是否有执行在跑（心跳新鲜），此时不会被回收 */
  busy: boolean
  /** 最后活动时间（墙钟 ISO），仅用于展示「最近一次活动」 */
  lastUsedAt: string | null
  /** 后端是否给出了空闲计时 */
  known: boolean
}

const EMPTY: SandboxIdleSnapshot = {
  idleSeconds: null,
  idleSecondsLeft: null,
  effectiveIdleSeconds: null,
  idleMultiplier: 1,
  refcount: 0,
  busy: false,
  lastUsedAt: null,
  known: false,
}

const toNumberOrNull = (value: unknown): number | null => {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

/** 从状态/touch 响应里取出空闲快照；字段缺失按「未知」处理，不补零。 */
export function parseSandboxIdleSnapshot(raw: unknown): SandboxIdleSnapshot {
  if (!raw || typeof raw !== 'object') return { ...EMPTY }
  const data = raw as Record<string, unknown>
  const idleSeconds = toNumberOrNull(data.idle_seconds)
  const idleSecondsLeft = toNumberOrNull(data.idle_seconds_left)
  const effective = toNumberOrNull(data.effective_idle_seconds)
  const multiplier = toNumberOrNull(data.idle_multiplier)
  const refcount = toNumberOrNull(data.refcount)
  const lastUsedAt = typeof data.last_used_at === 'string' && data.last_used_at ? data.last_used_at : null
  return {
    idleSeconds: idleSeconds === null ? null : Math.max(0, Math.floor(idleSeconds)),
    idleSecondsLeft: idleSecondsLeft === null ? null : Math.max(0, Math.floor(idleSecondsLeft)),
    effectiveIdleSeconds: effective === null ? null : Math.max(0, Math.floor(effective)),
    idleMultiplier: multiplier && multiplier > 0 ? multiplier : 1,
    refcount: refcount && refcount > 0 ? Math.floor(refcount) : 0,
    busy: data.busy === true,
    lastUsedAt,
    known: idleSeconds !== null || idleSecondsLeft !== null,
  }
}

/** 「3 小时 12 分」「26 分 45 秒」「48 秒」——时长统一口径，秒数只在 1 分钟内出现。 */
export function formatSandboxDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return ''
  const total = Math.max(0, Math.floor(seconds))
  if (total < 60) return `${total} 秒`
  const minutes = Math.floor(total / 60)
  const restSeconds = total % 60
  if (minutes < 60) {
    return restSeconds ? `${minutes} 分 ${String(restSeconds).padStart(2, '0')} 秒` : `${minutes} 分`
  }
  const hours = Math.floor(minutes / 60)
  const restMinutes = minutes % 60
  return restMinutes ? `${hours} 小时 ${restMinutes} 分` : `${hours} 小时`
}

/** 右侧那句「还剩多久」：执行中优先说明不会回收；超阈值单独一句，不显示负时间。 */
export function formatSandboxIdleLeftText(
  idleSecondsLeft: number | null | undefined,
  busy = false,
): string {
  if (busy) return '执行中 · 结束前不会回收'
  if (idleSecondsLeft === null || idleSecondsLeft === undefined) return ''
  const left = Math.max(0, Math.floor(idleSecondsLeft))
  if (left <= 0) return '已超阈值，等待回收'
  return `剩余 ${formatSandboxDuration(left)}后回收`
}

/** 左侧那句「多久没动」：3 秒内说「刚刚」，避免「最后活动 0 秒前」这种读起来别扭的话。 */
export function formatSandboxLastUsedText(
  idleSeconds: number | null | undefined,
  busy = false,
): string {
  if (busy) return '执行中'
  if (idleSeconds === null || idleSeconds === undefined) return ''
  const idle = Math.max(0, Math.floor(idleSeconds))
  if (idle < 3) return '最后活动 刚刚'
  return `最后活动 ${formatSandboxDuration(idle)}前`
}

/** 阈值说明：会话持有引用时如实写出「×2」，否则用户会以为配置没生效。 */
export function formatSandboxThresholdText(
  effectiveIdleSeconds: number | null | undefined,
  idleMultiplier = 1,
): string {
  if (effectiveIdleSeconds === null || effectiveIdleSeconds === undefined) return ''
  const minutes = Math.round(effectiveIdleSeconds / 60)
  const base = `阈值 ${minutes} 分`
  return idleMultiplier > 1 ? `${base}（会话引用 ×${idleMultiplier}）` : base
}

/** 进度条占用比例：已空闲 / 实际阈值，夹在 0~1。 */
export function sandboxIdleRatio(
  idleSeconds: number | null | undefined,
  effectiveIdleSeconds: number | null | undefined,
): number {
  if (!effectiveIdleSeconds || effectiveIdleSeconds <= 0) return 0
  if (idleSeconds === null || idleSeconds === undefined) return 0
  return Math.min(1, Math.max(0, idleSeconds / effectiveIdleSeconds))
}

export type SandboxIdleTone = 'busy' | 'ok' | 'warn' | 'crit'

/** 色调：执行中单独一档；剩余 ≤1 分钟或占用 ≥85% 判红，≥60% 判琥珀。 */
export function sandboxIdleTone(args: {
  busy?: boolean
  ratio?: number
  idleSecondsLeft?: number | null
}): SandboxIdleTone {
  const { busy = false, ratio = 0, idleSecondsLeft = null } = args
  if (busy) return 'busy'
  if (typeof idleSecondsLeft === 'number' && idleSecondsLeft <= 60) return 'crit'
  if (ratio >= 0.85) return 'crit'
  if (ratio >= 0.6) return 'warn'
  return 'ok'
}
