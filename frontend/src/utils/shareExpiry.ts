/**
 * 会话分享的纯函数：有效期换算、密码生成、状态推导、剩余时间文案。
 *
 * 抽成纯函数而不是写在组件里，是为了让 node 能直接跑行为测试——这几个换算前后端
 * 必须一致，错一天用户就会看到「弹窗写 7 天、列表显示 6 天后过期」。
 *
 * 保持零依赖（不引 Vue、不引 axios），便于 Node 直接执行。
 */

export type ExpiryPresetValue = '1h' | '24h' | '7d' | '30d' | 'permanent';

export interface ExpiryChoice {
  mode: 'preset' | 'custom' | 'permanent';
  preset?: ExpiryPresetValue;
  value?: number;
  unit?: 'hour' | 'day';
}

export interface ExpiryPreset {
  value: ExpiryPresetValue;
  label: string;
}

export type ShareStatus = 'active' | 'expired' | 'revoked';

export const EXPIRY_PRESETS: ExpiryPreset[] = [
  { value: '1h', label: '1 小时' },
  { value: '24h', label: '24 小时' },
  { value: '7d', label: '7 天' },
  { value: '30d', label: '30 天' },
  { value: 'permanent', label: '永久' },
];

const PRESET_MS: Record<Exclude<ExpiryPresetValue, 'permanent'>, number> = {
  '1h': 60 * 60 * 1000,
  '24h': 24 * 60 * 60 * 1000,
  '7d': 7 * 24 * 60 * 60 * 1000,
  '30d': 30 * 24 * 60 * 60 * 1000,
};

const HOUR_MS = 60 * 60 * 1000;
const DAY_MS = 24 * HOUR_MS;

/** 与服务端 `SHARE_SECRET_ALPHABET` 完全一致：去掉 0/O/1/l/I。 */
export const SHARE_SECRET_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789';
export const SHARE_SECRET_LENGTH = 8;

/**
 * 把弹窗里的有效期选择换算成绝对过期时间；`null` 表示永久有效。
 *
 * 自定义值非法（非数字、<= 0）时按「不过期」处理：宁可让分享活得久一点，
 * 也不要因为输入框空着就悄悄生成一个 1 毫秒后失效的链接。
 */
export function resolveExpiry(choice: ExpiryChoice, now: Date = new Date()): Date | null {
  if (choice.mode === 'permanent') return null;
  if (choice.mode === 'custom') {
    const value = Number(choice.value);
    if (!Number.isFinite(value) || value <= 0) return null;
    const unitMs = choice.unit === 'hour' ? HOUR_MS : DAY_MS;
    return new Date(now.getTime() + value * unitMs);
  }
  const preset = (choice.preset || '7d') as ExpiryPresetValue;
  if (preset === 'permanent') return null;
  const delta = PRESET_MS[preset];
  return delta ? new Date(now.getTime() + delta) : null;
}

/**
 * 续期后的到期时间：在当前到期时间与现在两者中较晚的那个上顺延。
 *
 * 生效中的链接保留剩余有效期（只加不减），已过期的链接从当下重新起算；选「永久」返回
 * `null`。原本永久/没有到期时间的链接不提供续期，同样返回 `null`，调用方应先拦住入口。
 */
export function resolveRenewedExpiry(
  currentExpiresAt: string | Date | null | undefined,
  choice: ExpiryChoice,
  now: Date = new Date(),
): Date | null {
  if (!currentExpiresAt) return null;
  const current =
    currentExpiresAt instanceof Date ? currentExpiresAt : new Date(currentExpiresAt);
  if (Number.isNaN(current.getTime())) return null;
  if (choice.mode === 'permanent') return null;
  const base = new Date(Math.max(now.getTime(), current.getTime()));
  return resolveExpiry(choice, base);
}

/**
 * 判断某个有效期预设按钮是否处于选中态。
 *
 * 「永久」不是普通预设：它用 `mode: 'permanent'` 表达，`preset` 字段保持旧值。
 * 早期实现只比较 `mode === 'preset' && preset === value`，于是点了「永久」后
 * 按钮不高亮、其它按钮也不高亮，用户以为没点上（底部提示其实已变成「永久有效」）。
 */
export function isExpiryPresetActive(choice: ExpiryChoice, value: ExpiryPresetValue): boolean {
  if (value === 'permanent') return choice.mode === 'permanent';
  if (choice.mode !== 'preset') return false;
  return (choice.preset || '7d') === value;
}

/** 给人看的有效期文案，如「7 天后失效」「永久有效」。 */
export function describeExpiry(choice: ExpiryChoice): string {
  if (choice.mode === 'permanent') return '永久有效';
  if (choice.mode === 'custom') {
    const value = Number(choice.value);
    return `${value} ${choice.unit === 'hour' ? '小时后' : '天后'}失效`;
  }
  const preset = EXPIRY_PRESETS.find((item) => item.value === (choice.preset || '7d'));
  if (!preset) return '7 天后失效';
  if (preset.value === 'permanent') return '永久有效';
  return `${preset.label}后失效`;
}

function secureRandomUnit(): number {
  const cryptoObj = typeof globalThis !== 'undefined' ? globalThis.crypto : undefined;
  if (cryptoObj && typeof cryptoObj.getRandomValues === 'function') {
    const buf = new Uint32Array(1);
    cryptoObj.getRandomValues(buf);
    return (buf[0] ?? 0) / 0x100000000;
  }
  return Math.random();
}

/**
 * 生成访问密码：字符集与服务端一致，去掉易混字符，避免用户抄写时把 0 当成 O。
 *
 * `random` 可注入，测试用它验证字符集与长度；生产默认优先走 `crypto.getRandomValues`。
 */
export function generateShareSecret(
  length: number = SHARE_SECRET_LENGTH,
  random?: () => number,
): string {
  const nextRand = random || secureRandomUnit;
  let out = '';
  for (let i = 0; i < length; i += 1) {
    const index =
      Math.floor(nextRand() * SHARE_SECRET_ALPHABET.length) % SHARE_SECRET_ALPHABET.length;
    out += SHARE_SECRET_ALPHABET[index];
  }
  return out;
}

/**
 * 由列表行推导展示状态：作废优先于过期——已作废的链接不该再说「已过期」，
 * 否则用户会以为是等一等就能恢复。
 */
export function deriveShareStatus(
  row: { status?: string | null; expires_at?: string | null },
  now: Date = new Date(),
): ShareStatus {
  if (String(row?.status || '') === 'revoked') return 'revoked';
  const expiresAt = row?.expires_at ? new Date(row.expires_at) : null;
  if (expiresAt && !Number.isNaN(expiresAt.getTime()) && expiresAt.getTime() <= now.getTime()) {
    return 'expired';
  }
  return 'active';
}

/** 剩余时间文案，如「2 天后过期」「5 小时后过期」「已过期」。 */
export function formatRemaining(
  expiresAt: string | null | undefined,
  now: Date = new Date(),
): string {
  if (!expiresAt) return '永久有效';
  const target = new Date(expiresAt);
  if (Number.isNaN(target.getTime())) return '永久有效';
  const diff = target.getTime() - now.getTime();
  if (diff <= 0) return '已过期';
  const minutes = Math.floor(diff / 60000);
  if (minutes < 60) return `${Math.max(1, minutes)} 分钟后过期`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时后过期`;
  return `${Math.floor(hours / 24)} 天后过期`;
}
