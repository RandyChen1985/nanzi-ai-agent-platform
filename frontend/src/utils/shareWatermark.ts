/**
 * 公开分享页防截屏水印纯函数（零依赖，Node 可直接跑行为测试）。
 *
 * 口径：当前查看时间（YYYY-MM-DD HH:mm） + 分享人账号名。
 * 使用内联矢量 SVG Data URL 砖墙交错平铺：
 * - 按中英文字符宽度动态估算旋转后的投影包围盒，确保任意长度用户名零裁切、零重叠；
 * - 使用标准 SVG `fill` + `fill-opacity`，跨 Chrome / Safari / 微信内置浏览器零兼容风险；
 * - 文本经过严格 XML 转义，分享人显示名含 `<` / `&` / `"` 时不会破坏 SVG 结构。
 */

const PAD = (value: number): string => String(value).padStart(2, '0')

/** 账号名展示上限：避免异常超长显示名撑大平铺单元。 */
export const WATERMARK_OWNER_MAX_LENGTH = 32

const ROTATE_DEG = 24
const ROTATE_RAD = (ROTATE_DEG * Math.PI) / 180
const COS_ROT = Math.cos(ROTATE_RAD)
const SIN_ROT = Math.sin(ROTATE_RAD)
const TEXT_LINE_HEIGHT = 18

export interface WatermarkSvgTile {
  dataUrl: string
  width: number
  height: number
}

/** 格式化查看时刻：`YYYY-MM-DD HH:mm`（本地时间，与 `shareTime.ts` 保持一致）。 */
export function formatWatermarkTimestamp(now: Date = new Date()): string {
  const date = now instanceof Date && !Number.isNaN(now.getTime()) ? now : new Date()
  return `${date.getFullYear()}-${PAD(date.getMonth() + 1)}-${PAD(date.getDate())} ${PAD(date.getHours())}:${PAD(date.getMinutes())}`
}

/** 拼装单条水印文案：`时间  账号名`；账号名为空时仅返回时间，不留多余分隔符。 */
export function buildWatermarkText(
  ownerDisplay?: string | null,
  now: Date = new Date(),
): string {
  const stamp = formatWatermarkTimestamp(now)
  const normalized = String(ownerDisplay || '').replace(/\s+/g, ' ').trim()
  if (!normalized) return stamp
  const owner =
    normalized.length > WATERMARK_OWNER_MAX_LENGTH
      ? `${normalized.slice(0, WATERMARK_OWNER_MAX_LENGTH)}…`
      : normalized
  return `${stamp}  ${owner}`
}

/** XML 字符转义，确保任意用户名都能安全嵌入 SVG `<text>` 节点。 */
export function escapeSvgText(text: string): string {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/** 保守估算 13px 字号下的单行文本像素宽度：ASCII 按 8px、非 ASCII（中文等）按 14px。 */
export function estimateWatermarkTextWidth(text: string): number {
  let width = 0
  for (const ch of String(text || '')) {
    const code = ch.codePointAt(0) ?? 0
    width += code <= 0x7f ? 8 : 14
  }
  return width
}

/**
 * 生成砖墙无缝交错平铺的 SVG 单元（返回 Data URL 与动态宽高）。
 *
 * 第 1 行文本居中于 `(width / 2, cellH / 2)`，左右至少留 32px、上下至少留 22px 净距；
 * 第 2 行在 `(0, cellH * 1.5)` 与 `(width, cellH * 1.5)` 跨左右边界精确拼接，
 * 无论短英文名还是 32 字中文名都保证零裁切、零重叠。
 */
export function buildWatermarkSvgTile(text: string): WatermarkSvgTile {
  const raw = String(text || '').trim()
  if (!raw) return { dataUrl: '', width: 0, height: 0 }

  const textWidth = estimateWatermarkTextWidth(raw)
  const projW = textWidth * COS_ROT + TEXT_LINE_HEIGHT * SIN_ROT
  const projH = textWidth * SIN_ROT + TEXT_LINE_HEIGHT * COS_ROT

  const cellW = Math.max(340, Math.ceil(projW + 84))
  const cellH = Math.max(180, Math.ceil(projH + 56))
  const width = cellW
  const height = cellH * 2

  const cx1 = Math.round(width / 2)
  const cy1 = Math.round(cellH / 2)
  const cy2 = Math.round(cellH * 1.5)
  const content = escapeSvgText(raw)

  const svg = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`,
    '<g fill="#0f172a" fill-opacity="0.04" font-family="-apple-system,BlinkMacSystemFont,PingFang SC,Microsoft YaHei,sans-serif" font-size="13" font-weight="500" text-anchor="middle" dominant-baseline="central">',
    `<text x="${cx1}" y="${cy1}" transform="rotate(-${ROTATE_DEG} ${cx1} ${cy1})">${content}</text>`,
    `<text x="0" y="${cy2}" transform="rotate(-${ROTATE_DEG} 0 ${cy2})">${content}</text>`,
    `<text x="${width}" y="${cy2}" transform="rotate(-${ROTATE_DEG} ${width} ${cy2})">${content}</text>`,
    '</g>',
    '</svg>',
  ].join('')

  return {
    dataUrl: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`,
    width,
    height,
  }
}

/** 仅取 SVG Data URL 的便捷封装。 */
export function buildWatermarkSvgDataUrl(text: string): string {
  return buildWatermarkSvgTile(text).dataUrl
}
