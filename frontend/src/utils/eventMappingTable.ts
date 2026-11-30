/**
 * 企业事件映射对照表：平台固定字段 ↔ 样例路径 / 常量。
 * 与后端 MappingSpec 键集合保持一致。
 */

export type MappingValueMode = 'path' | 'constant' | 'unset'

export type PlatformFieldKey =
  | 'external_id'
  | 'type_template'
  | 'subject'
  | 'summary'
  | 'detail'
  | 'link'
  | 'ping_when'

export interface PlatformFieldDef {
  key: PlatformFieldKey
  label: string
  required: boolean
  /** path = JSON 路径；template = 可含常量与 {$.path}；ping = path+equals */
  kind: 'path' | 'template' | 'ping'
  hint: string
}

export const PLATFORM_MAPPING_FIELDS: PlatformFieldDef[] = [
  {
    key: 'external_id',
    label: '业务唯一号',
    required: true,
    kind: 'path',
    hint: '幂等键，通常对应对方单据 id',
  },
  {
    key: 'type_template',
    label: '事件类型',
    required: true,
    kind: 'template',
    hint: '常量如 oa.approved，或拼接 order.{$.status}',
  },
  {
    key: 'subject',
    label: '主题',
    required: false,
    kind: 'path',
    hint: '可选',
  },
  {
    key: 'summary',
    label: '摘要',
    required: false,
    kind: 'path',
    hint: '可选，派发时常用',
  },
  {
    key: 'detail',
    label: '详情',
    required: false,
    kind: 'path',
    hint: '可选',
  },
  {
    key: 'link',
    label: '跳转链接',
    required: false,
    kind: 'path',
    hint: '可选',
  },
  {
    key: 'ping_when',
    label: '心跳忽略',
    required: false,
    kind: 'ping',
    hint: '满足条件时不落库（如 status=ping）',
  },
]

export interface MappingTableRow {
  key: PlatformFieldKey
  mode: MappingValueMode
  path: string
  constant: string
  pingPath: string
  pingEquals: string
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

/** 展平样例 JSON 为可选点路径（含 $. 前缀）。跳过数组下标路径。 */
export function flattenSamplePaths(
  sample: unknown,
  prefix = '$',
  out: string[] = [],
): string[] {
  if (!isPlainObject(sample)) {
    if (prefix !== '$') out.push(prefix)
    return out
  }
  const keys = Object.keys(sample)
  if (!keys.length && prefix !== '$') {
    out.push(prefix)
    return out
  }
  for (const key of keys) {
    if (!/^[\w]+$/.test(key)) continue
    const next = prefix === '$' ? `$.${key}` : `${prefix}.${key}`
    const child = sample[key]
    if (isPlainObject(child)) {
      flattenSamplePaths(child, next, out)
    } else if (!Array.isArray(child)) {
      out.push(next)
    }
  }
  return Array.from(new Set(out)).sort()
}

export function emptyMappingRows(): MappingTableRow[] {
  return PLATFORM_MAPPING_FIELDS.map((f) => ({
    key: f.key,
    mode: 'unset' as MappingValueMode,
    path: '',
    constant: '',
    pingPath: '',
    pingEquals: '',
  }))
}

export function draftToRows(draft: Record<string, unknown> | null | undefined): MappingTableRow[] {
  const rows = emptyMappingRows()
  if (!draft || typeof draft !== 'object') return rows

  for (const row of rows) {
    const raw = draft[row.key]
    if (raw == null || raw === '') {
      row.mode = 'unset'
      continue
    }
    if (row.key === 'ping_when') {
      if (isPlainObject(raw) && typeof raw.path === 'string') {
        row.mode = 'path'
        row.pingPath = String(raw.path)
        row.pingEquals =
          raw.equals === undefined || raw.equals === null ? '' : String(raw.equals)
      }
      continue
    }
    if (row.key === 'type_template') {
      const text = String(raw)
      // 含 {path} 或纯字面量都进 constant 编辑框；若整段像路径则当 path
      if (/^\$?\.?[\w]+(?:\.[\w]+)*$/.test(text) && !text.includes('{')) {
        row.mode = 'path'
        row.path = text.startsWith('$') ? text : `$.${text}`
      } else {
        row.mode = 'constant'
        row.constant = text
      }
      continue
    }
    const text = String(raw)
    row.mode = 'path'
    row.path = text.startsWith('$') || text.startsWith('{') ? text : text.includes('.') ? `$.${text}` : `$.${text}`
  }
  return rows
}

export function rowsToDraft(rows: MappingTableRow[]): Record<string, unknown> {
  const draft: Record<string, unknown> = {}
  for (const row of rows) {
    if (row.mode === 'unset') continue
    if (row.key === 'ping_when') {
      const path = row.pingPath.trim()
      if (!path) continue
      let equals: unknown = row.pingEquals
      const trimmed = row.pingEquals.trim()
      if (trimmed === 'true') equals = true
      else if (trimmed === 'false') equals = false
      else if (trimmed !== '' && !Number.isNaN(Number(trimmed)) && /^-?\d+(\.\d+)?$/.test(trimmed)) {
        equals = Number(trimmed)
      } else {
        equals = row.pingEquals
      }
      draft.ping_when = { path, equals }
      continue
    }
    if (row.mode === 'constant') {
      const v = row.constant.trim()
      if (v) draft[row.key] = v
      continue
    }
    const path = row.path.trim()
    if (path) draft[row.key] = path
  }
  return draft
}

const _TEMPLATE_PATH_RE = /\{(\$?[\w.]+)\}/g

export function normalizeMappingPath(path: string): string {
  const cleaned = (path || '').trim()
  if (!cleaned) return ''
  if (cleaned === '$' || cleaned === '$.') return '$'
  if (cleaned.startsWith('$.')) return cleaned
  if (cleaned.startsWith('$')) return `$.${cleaned.slice(1).replace(/^\./, '')}`
  return `$.${cleaned}`
}

/** 从映射草稿抽出所有引用到的样例路径（含 type_template 占位符）。 */
export function extractMappingPaths(draft: Record<string, unknown> | null | undefined): string[] {
  if (!draft || typeof draft !== 'object') return []
  const out = new Set<string>()

  const addPath = (raw: unknown) => {
    if (typeof raw !== 'string') return
    const text = raw.trim()
    if (!text) return
    let found = false
    for (const m of text.matchAll(_TEMPLATE_PATH_RE)) {
      const captured = m[1]
      if (!captured) continue
      out.add(normalizeMappingPath(captured))
      found = true
    }
    if (!found && !text.includes('{')) {
      // 纯路径字段；常量 type 不含点路径时不收录
      if (/^\$?\.?[\w]+(?:\.[\w]+)*$/.test(text) && (text.includes('.') || text.startsWith('$'))) {
        out.add(normalizeMappingPath(text))
      }
    }
  }

  for (const [key, value] of Object.entries(draft)) {
    if (key === 'ping_when' && isPlainObject(value)) {
      addPath(value.path)
      continue
    }
    addPath(value)
  }
  return Array.from(out).sort()
}

function setPathValue(root: Record<string, unknown>, path: string, value: unknown) {
  const segs = normalizeMappingPath(path)
    .replace(/^\$\.?/, '')
    .split('.')
    .filter(Boolean)
  if (!segs.length) return
  let cur: Record<string, unknown> = root
  for (let i = 0; i < segs.length - 1; i++) {
    const seg = segs[i]
    if (!seg) continue
    const next = cur[seg]
    if (!isPlainObject(next)) {
      cur[seg] = {}
    }
    cur = cur[seg] as Record<string, unknown>
  }
  const last = segs[segs.length - 1]
  if (!last) return
  cur[last] = value
}

function pathResolves(sample: unknown, path: string): boolean {
  const segs = normalizeMappingPath(path)
    .replace(/^\$\.?/, '')
    .split('.')
    .filter(Boolean)
  let cur: unknown = sample
  for (const seg of segs) {
    if (!isPlainObject(cur) || !(seg in cur)) return false
    cur = cur[seg]
  }
  return cur !== undefined && cur !== null && cur !== ''
}

/** 按映射路径生成可编辑样例骨架（示例值，便于试投）。 */
export function buildSampleSkeletonFromDraft(
  draft: Record<string, unknown> | null | undefined,
): Record<string, unknown> {
  const root: Record<string, unknown> = {}
  for (const path of extractMappingPaths(draft)) {
    const leaf = path.split('.').pop() || 'value'
    const hint =
      leaf.includes('id') || leaf.endsWith('_id')
        ? 'DEMO-001'
        : leaf === 'action' || leaf === 'status' || leaf === 'kind'
          ? 'intake'
          : leaf === 'title' || leaf === 'summary' || leaf === 'subject'
            ? '示例标题'
            : `示例_${leaf}`
    setPathValue(root, path, hint)
  }
  return root
}

/** 映射引用了样例里不存在（或为空）的路径。 */
export function missingPathsInSample(
  draft: Record<string, unknown> | null | undefined,
  sample: unknown,
): string[] {
  if (!isPlainObject(sample)) {
    return extractMappingPaths(draft)
  }
  return extractMappingPaths(draft).filter((p) => !pathResolves(sample, p))
}

export interface DryRunVerdict {
  ok: boolean
  reasons: string[]
}

/** 试投是否达到可发布门槛：非忽略时必须有非空 external_id 与完整 type。 */
export function evaluateDryRun(result: {
  ignored?: boolean
  events?: Array<{ external_id?: string | null; type?: string | null }>
} | null | undefined): DryRunVerdict {
  if (!result) {
    return { ok: false, reasons: ['尚未试投'] }
  }
  if (result.ignored) {
    return {
      ok: true,
      reasons: ['样例命中心跳忽略（ping），无标准事件——若这是预期则可通过'],
    }
  }
  const ev = result.events?.[0]
  if (!ev) {
    return { ok: false, reasons: ['试投未产生标准事件'] }
  }
  const reasons: string[] = []
  if (!ev.external_id || !String(ev.external_id).trim()) {
    reasons.push('业务唯一号 external_id 为空——路径未解析到值')
  }
  const typeText = (ev.type || '').trim()
  if (!typeText) {
    reasons.push('事件类型 type 为空')
  } else if (/\{\$?[\w.]+\}/.test(typeText) || /\.\s*$/.test(typeText) || typeText.endsWith('.')) {
    reasons.push(`事件类型未拼完整（当前「${typeText}」）——模板里的路径可能缺失`)
  }
  return { ok: reasons.length === 0, reasons }
}
