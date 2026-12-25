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
  if (!customHeaderHasContextExpr(row.value)) return 'manual'
  // 只有“整段值就是一个或多个 {user.*} 占位符”才可安全随克隆复制。
  // 例如 sk-prod-secret-{user.id} 的占位符不能证明前缀不是静态令牌，必须按
  // manual 处理：克隆时清空值，避免旧密钥随新模型/新地址发给别的供应商。
  const residual = String(row.value || '').replace(USER_PLACEHOLDER_GLOBAL_RE, '').trim()
  return residual ? 'manual' : 'context'
}

const HEADER_NAME_RE = /^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/
const RESERVED_HEADER_NAMES = new Set([
  'authorization',
  'api-key',
  'content-length',
  'content-type',
  'host',
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'proxy-connection',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
])
export const MAX_MODEL_CUSTOM_HEADERS = 50
export const MAX_HEADER_NAME_LENGTH = 256
export const MAX_HEADER_VALUE_LENGTH = 8192

const USER_PLACEHOLDER_GLOBAL_RE = /\{user\.([A-Za-z_][A-Za-z0-9_]*)\}/g
const RESIDUAL_USER_PLACEHOLDER_RE = /\{\s*user\s*\./i
/**
 * 与后端 ``app/services/ai/user_extra_data.py:REDACTED_KEY_PARTS`` 及
 * ``frontend/src/utils/userVariables.ts:isSensitiveUserVariableKey`` 保持同一口径。
 * 保持纯模块零运行时相对导入，便于 Node 原生 ESM 直跑单元测试。
 */
const SENSITIVE_USER_KEY_PARTS = [
  'password',
  'passwd',
  'secret',
  'token',
  'api_key',
  'apikey',
  'authorization',
  'credential',
  'private_key',
]

function isSensitiveUserAttr(attr: string): boolean {
  const normalized = attr.toLowerCase().replace(/-/g, '_')
  return SENSITIVE_USER_KEY_PARTS.some((part) => normalized.includes(part))
}

function validateContextPlaceholders(label: string, value: string): string {
  if (!value.toLowerCase().includes('user')) return ''
  const residue = value.replace(USER_PLACEHOLDER_GLOBAL_RE, '')
  if (RESIDUAL_USER_PLACEHOLDER_RE.test(residue)) {
    return `${label}的上下文属性占位符写法不合法，只支持 {user.属性名}`
  }
  USER_PLACEHOLDER_GLOBAL_RE.lastIndex = 0
  let match: RegExpExecArray | null
  while ((match = USER_PLACEHOLDER_GLOBAL_RE.exec(value)) !== null) {
    const attr = match[1] || ''
    if (isSensitiveUserAttr(attr)) {
      return `${label}引用了受保护的敏感用户属性 {user.${attr}}，禁止作为上下文请求头发送`
    }
  }
  return ''
}

function rowIsBlank(row: ModelCustomHeaderRow): boolean {
  return !row.name.trim() && !row.value.trim() && !row.credential_id
}

/**
 * 轻量客户端校验，错误信息直接 toast；最终校验仍以服务端为准。
 */
export function validateCustomHeaderRows(rows: readonly ModelCustomHeaderRow[]): string {
  const seen = new Set<string>()
  let configured = 0
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index]
    if (!row) continue
    if (rowIsBlank(row)) continue
    configured += 1
    const name = row.name.trim()
    const label = `第 ${index + 1} 行`
    if (!name) return `${label}未填写请求头名称`
    if (name.length > MAX_HEADER_NAME_LENGTH) {
      return `${label}请求头名称不能超过 ${MAX_HEADER_NAME_LENGTH} 个字符`
    }
    if (!HEADER_NAME_RE.test(name)) return `${label}请求头名称包含非法字符`
    if (RESERVED_HEADER_NAMES.has(name.toLowerCase())) {
      return `${label}不能使用平台内置请求头「${name}」`
    }
    if (row.value.length > MAX_HEADER_VALUE_LENGTH) {
      return `${label}的值不能超过 ${MAX_HEADER_VALUE_LENGTH} 个字符`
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
    if (!row.credential_id) {
      const placeholderError = validateContextPlaceholders(label, row.value)
      if (placeholderError) return placeholderError
    }
  }
  if (configured > MAX_MODEL_CUSTOM_HEADERS) {
    return `自定义请求头最多 ${MAX_MODEL_CUSTOM_HEADERS} 条，请合并或删除多余项`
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
