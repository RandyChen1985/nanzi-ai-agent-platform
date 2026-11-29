/**
 * 文件分享落地页的预览数据整形（纯函数，零依赖，node 可直接跑）。
 *
 * 为什么要把 CSV 解析单独抽出来：原来的实现是在 computed 里对整段文本逐字符扫一遍、
 * 再把每一行都渲染成 `<tr>`。`/text` 接口允许到 MB 级，12,000 行 × 8 列就是近十万个
 * DOM 节点——打开就白屏。这里改成「只解析前 N 行 + 数一下还剩多少行」，把「看一眼」
 * 和「拿浏览器当 Excel」分开。
 */

/** 预览里最多渲染的数据行数（不含表头）。再多就该去下载原文件。 */
export const PREVIEW_MAX_ROWS = 300

export interface CsvPreviewResult {
  /** 表头 + 前 maxRows 行（第一行仍是原始首行，由调用方决定当不当表头）。 */
  rows: string[][]
  /** 总行数近似值：引号内的换行也会被计入，因此只用于「共约 N 行」的提示。 */
  totalRows: number
  truncated: boolean
}

/**
 * 解析 CSV/TSV 预览：支持双引号包裹、`""` 转义与字段内换行。
 *
 * `maxRows` 之后不再收集行（避免大数组），只继续数换行得到近似总行数。
 */
export function parseCsvPreview(
  text: string | null | undefined,
  delimiter = ',',
  maxRows: number = PREVIEW_MAX_ROWS,
): CsvPreviewResult {
  const source = String(text || '')
  const limit = Math.max(1, Math.floor(maxRows))
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  let stoppedAt = -1

  for (let index = 0; index < source.length; index += 1) {
    const ch = source.charAt(index)
    if (quoted) {
      if (ch === '"') {
        if (source.charAt(index + 1) === '"') {
          cell += '"'
          index += 1
        } else {
          quoted = false
        }
      } else {
        cell += ch
      }
      continue
    }
    if (ch === '"') {
      quoted = true
      continue
    }
    if (ch === delimiter) {
      row.push(cell)
      cell = ''
      continue
    }
    if (ch === '\n') {
      row.push(cell)
      rows.push(row)
      row = []
      cell = ''
      if (rows.length >= limit) {
        stoppedAt = index + 1
        break
      }
      continue
    }
    if (ch !== '\r') {
      cell += ch
    }
  }

  if (stoppedAt < 0) {
    // 走完了全部文本：没有截断，行数就是准的
    if (cell || row.length) {
      row.push(cell)
      rows.push(row)
    }
    return { rows, totalRows: rows.length, truncated: false }
  }

  if (stoppedAt >= source.length) {
    // 恰好在上限处把全文读完：没有剩余内容，不该报「已截断」
    return { rows, totalRows: rows.length, truncated: false }
  }

  // 只数换行，不再建数组；最后一行没有换行结尾时补一行
  let remaining = 0
  for (let index = stoppedAt; index < source.length; index += 1) {
    if (source.charAt(index) === '\n') remaining += 1
  }
  if (source.length > stoppedAt && source[source.length - 1] !== '\n') remaining += 1
  return { rows, totalRows: rows.length + remaining, truncated: true }
}

/** 文本预览的字号档位（百分比），供工具栏三档切换用。 */
export const TEXT_SCALES = [0.9, 1, 1.12] as const

/** 把档位下标夹到合法范围内：localStorage 里可能存着旧版本的值。 */
export function clampTextScale(index: unknown): number {
  const value = Number(index)
  if (!Number.isFinite(value)) return 1
  return Math.min(TEXT_SCALES.length - 1, Math.max(0, Math.round(value)))
}
