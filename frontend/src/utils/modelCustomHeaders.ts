import type { AIModelCustomHeader } from '@/api/model'

export type ModelCustomHeaderSource = 'manual' | 'context' | 'cred'

/** 模型抽屉里一行的可编辑状态；真正提交给后端时由 serializeCustomHeaderRows 收敛。 */
export interface ModelCustomHeaderRow {
  key: string
  name: string
  value: string
  credential_id: string
  /** 切到凭据前暂存的输入值，解绑/切回手动时还原。 */
  stashValue: string
  contextPickerOpen: boolean
  credentialPickerOpen: boolean
}

let headerRowSeq = 0

export function createCustomHeaderRow(
  input: Partial<AIModelCustomHeader> = {},
): ModelCustomHeaderRow {
  headerRowSeq += 1
  return {
    key: `model-header-${headerRowSeq}`,
    name: String(input.name || ''),
    value: String(input.value || ''),
    credential_id: String(input.credential_id || ''),
    stashValue: '',
    contextPickerOpen: false,
    credentialPickerOpen: false,
  }
}

export function customHeaderRowsFromModel(
  headers?: readonly AIModelCustomHeader[] | null,
): ModelCustomHeaderRow[] {
  return (headers || []).map((header) => createCustomHeaderRow(header))
}

export function customHeaderHasContextExpr(value: unknown): boolean {
  return /\{user\.[A-Za-z_][A-Za-z0-9_]*\}/.test(String(value || ''))
}

export function customHeaderSource(row: ModelCustomHeaderRow): ModelCustomHeaderSource {
  if (row.credential_id || row.credentialPickerOpen) return 'cred'
  return customHeaderHasContextExpr(row.value) ? 'context' : 'manual'
}

const HEADER_NAME_RE = /^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/
const RESERVED_HEADER_NAMES = new Set([
  'authorization',
  'api-key',
  'content-length',
  'transfer-encoding',
])

function rowIsBlank(row: ModelCustomHeaderRow): boolean {
  return !row.name.trim() && !row.value.trim() && !row.credential_id
}

/**
 * 轻量客户端校验，错误信息直接 toast；最终校验仍以服务端为准。
 */
export function validateCustomHeaderRows(rows: readonly ModelCustomHeaderRow[]): string {
  const seen = new Set<string>()
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index]
    if (!row) continue
    if (rowIsBlank(row)) continue
    const name = row.name.trim()
    const label = `第 ${index + 1} 行`
    if (!name) return `${label}未填写请求头名称`
    if (!HEADER_NAME_RE.test(name)) return `${label}请求头名称包含非法字符`
    if (RESERVED_HEADER_NAMES.has(name.toLowerCase())) {
      return `${label}不能使用平台内置请求头「${name}」`
    }
    if (row.credential_id && row.value.trim()) {
      return `${label}已绑定凭据，不能再填写固定值`
    }
    if (row.credentialPickerOpen && !row.credential_id) {
      return `${label}尚未选择凭据，请选择或切换回自己填`
    }
    const folded = name.toLowerCase()
    if (seen.has(folded)) return `自定义请求头名称重复：${name}`
    seen.add(folded)
    if (/[\r\n\0]/.test(row.value)) return `${label}的值包含非法控制字符`
  }
  return ''
}

export function serializeCustomHeaderRows(
  rows: readonly ModelCustomHeaderRow[],
): AIModelCustomHeader[] {
  return rows
    .filter((row) => !rowIsBlank(row))
    .map((row) => {
      const name = row.name.trim()
      if (row.credential_id || row.credentialPickerOpen) {
        return { name, value: '', credential_id: row.credential_id }
      }
      return { name, value: row.value }
    })
}

export function customHeaderRowsCount(rows: readonly ModelCustomHeaderRow[]): number {
  return rows.filter((row) => !rowIsBlank(row)).length
}
