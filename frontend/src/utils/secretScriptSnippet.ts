/**
 * 凭据脚本取用代码生成器（纯函数，可直接用 Node 跑行为测试）。
 *
 * 定位：在个人凭据中心与系统凭据管理页勾选一条或多条凭据后，一键生成可在平台
 * 会话沙箱（Bash / Skill 脚本）中直接复制运行的 Python / Bash 示例代码。
 *
 * 所有生成结果都只包含 `secret_key` 与非敏感字段名，绝不接触明文值。
 */

export type ScriptSnippetLang = 'python' | 'bash'
export type PythonSnippetStyle = 'helper' | 'compact'
export type BashJsonParser = 'python3' | 'jq'
export type JsonUnpackMode = 'fields' | 'dict'

export interface ScriptSnippetSecret {
  id: string
  name: string
  secret_key: string
  owner_scope?: 'user' | 'system'
  secret_type?: 'credential' | 'variable'
  value_format?: 'text' | 'json'
  value_template?: string | null
  status?: string
  expires_at?: string | null
  allowed_scenarios?: string[]
  grant_count?: number
}

export interface SecretSnippetEntryConfig {
  /** 单值时作为变量名，结构化按字段拆解时作为变量前缀 */
  varName: string
  /** 结构化凭据拆解方式：按勾选字段拆独立变量 / 保留整份对象 */
  unpackMode: JsonUnpackMode
  /** 结构化凭据下勾选要提取的字段路径（如 ['host', 'password']） */
  pickedFields: string[]
}

export interface ScriptSnippetPolicyContext {
  /** 平台策略是否允许脚本读取（未知/管理页不校验时传 null） */
  platformAllowScript?: boolean | null
  /** 个人偏好是否允许脚本读取（未知/管理页不校验时传 null） */
  userAllowScript?: boolean | null
}

export interface ScriptSnippetWarning {
  kind:
    | 'platform_policy_off'
    | 'user_pref_off'
    | 'missing_script_scene'
    | 'inactive'
    | 'duplicate_secret_key'
    | 'ungranted_system_secret'
  message: string
  keys?: string[]
}

export interface BuildSnippetOptions {
  lang: ScriptSnippetLang
  pythonStyle?: PythonSnippetStyle
  pythonIncludeUsage?: boolean
  bashJsonParser?: BashJsonParser
}

const SCRIPT_SCENES = new Set(['script_env', 'sandbox_script'])

/** Bash 只读变量与关键运行环境变量：禁止在生成的 Bash 代码中直接覆盖赋值。 */
const BASH_RESERVED_VARS = new Set([
  'PATH',
  'HOME',
  'IFS',
  'PWD',
  'OLDPWD',
  'SHELL',
  'USER',
  'LOGNAME',
  'UID',
  'EUID',
  'PPID',
  'BASHOPTS',
  'SHELLOPTS',
  'BASH_VERSION',
  'BASH_ENV',
  'ENV',
  'CDPATH',
  'GLOBIGNORE',
  'PROMPT_COMMAND',
  'BASH_XTRACEFD',
  'BASH_VERSINFO',
  'LD_PRELOAD',
  'LD_LIBRARY_PATH',
  'LD_AUDIT',
  'DYLD_INSERT_LIBRARIES',
  'DYLD_LIBRARY_PATH',
  'PYTHONPATH',
  'PYTHONHOME',
  'PYTHONSTARTUP',
  'PYTHONUSERBASE',
  'NODE_OPTIONS',
  'NODE_PATH',
  'NODE_EXTRA_CA_CERTS',
  'PERL5OPT',
  'PERL5LIB',
  'RUBYOPT',
  'RUBYLIB',
  'HTTP_PROXY',
  'HTTPS_PROXY',
  'ALL_PROXY',
  'NO_PROXY',
  'SSL_CERT_FILE',
  'REQUESTS_CA_BUNDLE',
  'CURL_CA_BUNDLE',
  'GCONV_PATH',
  'HOSTALIASES',
  'GIT_SSH_COMMAND',
  'VIRTUAL_ENV',
  'NANZI_TICKET_FILE',
  'NANZI_PLATFORM_URL',
  'NANZI_CREDENTIAL_STATUS',
])

/** 清洗单行注释文本：去除换行与控制字符，防止凭据名称/标识中的换行逃逸注释引发代码注入。 */
function safeSingleLineComment(raw: string): string {
  return String(raw || '')
    .replace(/[\r\n\u2028\u2029]+/g, ' ')
    .replace(/[\x00-\x1f\x7f]/g, '')
    .trim()
}

/** 把任意字符串清洗为合法的大写脚本标识符（字母/数字/下划线，不以数字开头）。 */
export function sanitizeVarIdentifier(raw: string, fallback = 'SECRET'): string {
  const cleaned = String(raw || '')
    .replace(/[^a-zA-Z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .replace(/^(\d)/, '_$1')
    .toUpperCase()
  return cleaned || fallback
}

/** 根据凭据标识与模板推导简短可读的默认变量名 / 前缀。 */
export function suggestVarName(secret: Pick<ScriptSnippetSecret, 'secret_key' | 'value_format' | 'value_template'>): string {
  const key = String(secret.secret_key || '').trim()
  if (secret.value_format === 'json' && secret.value_template) {
    const tpl = sanitizeVarIdentifier(secret.value_template, '')
    if (tpl) return tpl
  }
  const segments = key.split(/[.-]+/).filter(Boolean)
  if (segments.length >= 2) {
    return sanitizeVarIdentifier(`${segments[0]}_${segments[segments.length - 1]}`)
  }
  return sanitizeVarIdentifier(key)
}

/**
 * 为多条已选凭据推导互不冲突的默认变量名。
 *
 * 比如同时勾了两条 `smtp` 模板凭据（`mail.corp.smtp` 与 `mail.chenxl.smtp`），
 * 默认都推成 `SMTP` 会生成覆盖彼此的变量；冲突时自动退回完整 key（`MAIL_CORP_SMTP`），
 * 仍冲突再加序号后缀。
 */
export function buildDefaultEntryConfigs(
  secrets: ScriptSnippetSecret[],
  fieldsBySecretId: Record<string, string[]> = {},
): Record<string, SecretSnippetEntryConfig> {
  const result: Record<string, SecretSnippetEntryConfig> = {}
  const initialNames = secrets.map((s) => suggestVarName(s))
  const nameCounts = new Map<string, number>()
  for (const name of initialNames) {
    nameCounts.set(name, (nameCounts.get(name) || 0) + 1)
  }

  const used = new Set<string>()
  secrets.forEach((sec, index) => {
    let candidate = initialNames[index] ?? suggestVarName(sec)
    if ((nameCounts.get(candidate) || 0) > 1) {
      candidate = sanitizeVarIdentifier(sec.secret_key)
    }
    if (used.has(candidate)) {
      let suffix = 2
      while (used.has(`${candidate}_${suffix}`)) suffix += 1
      candidate = `${candidate}_${suffix}`
    }
    used.add(candidate)

    const fields = fieldsBySecretId[sec.id] || []
    result[sec.id] = {
      varName: candidate,
      unpackMode: sec.value_format === 'json' && fields.length > 0 ? 'fields' : 'dict',
      pickedFields: [...fields],
    }
  })

  return result
}

/**
 * 统一从 `/secrets/{id}/fields` 或 `/secrets/admin/{id}/structure` 的响应里提取字段路径列表。
 *
 * 个人页接口带 `fields: [{ name }]`，管理页接口只有 `skeleton: { ... }`；
 * 统一收口在这里，组件无需关心两套响应差异。
 */
export function extractFieldPathsFromResponse(data: any): string[] {
  if (!data || typeof data !== 'object') return []
  if (Array.isArray(data.fields) && data.fields.length > 0) {
    // 后端 describe_value_fields 会把父对象/数组容器节点（kind: object/array）与叶子
    // 节点一起返回；代码生成默认优先拆叶子字段，避免同时生成 `AUTH` 和 `AUTH_TOKEN`
    // 的重复提取。若全部都是容器节点则原样保留。
    const leaves = data.fields.filter(
      (item: any) => typeof item === 'string' || (item?.kind !== 'object' && item?.kind !== 'array'),
    )
    const source = leaves.length > 0 ? leaves : data.fields
    const names: string[] = []
    for (const item of source) {
      const name = typeof item === 'string' ? item : String(item?.name || '').trim()
      if (name && !names.includes(name)) names.push(name)
    }
    return names
  }
  const skeleton = data.skeleton
  if (!skeleton || typeof skeleton !== 'object' || Array.isArray(skeleton)) return []
  const out: string[] = []
  const walk = (node: any, prefix: string) => {
    if (Array.isArray(node)) {
      if (!node.length) {
        if (prefix) out.push(prefix)
        return
      }
      node.forEach((entry, idx) => {
        const path = prefix ? `${prefix}.${idx}` : String(idx)
        if (entry && typeof entry === 'object') walk(entry, path)
        else out.push(path)
      })
      return
    }
    if (node && typeof node === 'object') {
      const entries = Object.entries(node)
      if (!entries.length) {
        if (prefix) out.push(prefix)
        return
      }
      for (const [k, v] of entries) {
        const path = prefix ? `${prefix}.${k}` : k
        if (v && typeof v === 'object') {
          walk(v, path)
        } else {
          out.push(path)
        }
      }
      return
    }
    if (prefix) out.push(prefix)
  }
  walk(skeleton, '')
  return out
}

export function isScriptAllowedForSecret(secret: Pick<ScriptSnippetSecret, 'allowed_scenarios'>): boolean {
  const list = secret.allowed_scenarios || []
  return list.some((scene) => SCRIPT_SCENES.has(scene))
}

export function isSecretInactive(secret: Pick<ScriptSnippetSecret, 'status' | 'expires_at'>, now = new Date()): boolean {
  if (secret.status && secret.status !== 'active') return true
  if (secret.expires_at) {
    const ts = new Date(secret.expires_at).getTime()
    if (!Number.isNaN(ts) && ts < now.getTime()) return true
  }
  return false
}

/** 在复制代码前检查明显会跑不通的前置条件，给用户明确避坑提示。 */
export function collectSnippetWarnings(
  secrets: ScriptSnippetSecret[],
  policy: ScriptSnippetPolicyContext = {},
  now = new Date(),
): ScriptSnippetWarning[] {
  const warnings: ScriptSnippetWarning[] = []
  if (policy.platformAllowScript === false) {
    warnings.push({
      kind: 'platform_policy_off',
      message: '平台策略「允许脚本读取凭据」当前关闭，复制后运行会被拒绝，需管理员先在「系统配置 → 凭证策略」开启。',
    })
  }
  if (policy.userAllowScript === false) {
    warnings.push({
      kind: 'user_pref_off',
      message: '你的个人偏好「允许脚本读取我的凭据」当前关闭，请先在上方「注入策略」中开启后再运行脚本。',
    })
  }
  const inactiveKeys = secrets.filter((s) => isSecretInactive(s, now)).map((s) => s.secret_key)
  if (inactiveKeys.length) {
    warnings.push({
      kind: 'inactive',
      keys: inactiveKeys,
      message: `以下凭据已停用或已过期，运行时无法取用：${inactiveKeys.join('、')}`,
    })
  }
  const missingSceneKeys = secrets
    .filter((s) => !isSecretInactive(s, now) && !isScriptAllowedForSecret(s))
    .map((s) => s.secret_key)
  if (missingSceneKeys.length) {
    warnings.push({
      kind: 'missing_script_scene',
      keys: missingSceneKeys,
      message: `以下凭据尚未勾选「脚本可用」场景，运行时会被拒绝：${missingSceneKeys.join('、')}（请先编辑对应凭据勾选）。`,
    })
  }
  const keyCounts = new Map<string, number>()
  for (const s of secrets) {
    const k = String(s.secret_key || '').trim()
    if (k) keyCounts.set(k, (keyCounts.get(k) || 0) + 1)
  }
  const dupKeys = [...keyCounts.entries()].filter(([, cnt]) => cnt > 1).map(([k]) => k)
  if (dupKeys.length) {
    warnings.push({
      kind: 'duplicate_secret_key',
      keys: dupKeys,
      message: `已选列表存在同名标识（${dupKeys.join('、')}）：nanzi-credential get 按标识取用且个人凭据优先覆盖同名系统共享凭据，重复标识会取到同一份值。`,
    })
  }
  const ungrantedSysKeys = secrets
    .filter(
      (s) =>
        s.owner_scope === 'system' &&
        typeof s.grant_count === 'number' &&
        s.grant_count === 0 &&
        !isSecretInactive(s, now),
    )
    .map((s) => s.secret_key)
  if (ungrantedSysKeys.length) {
    warnings.push({
      kind: 'ungranted_system_secret',
      keys: ungrantedSysKeys,
      message: `以下系统凭据尚未授权给任何用户或部门，运行时会被拒绝：${ungrantedSysKeys.join('、')}（请先配置授权范围）。`,
    })
  }
  return warnings
}

/** Python 字符串字面量转义（双引号）。 */
function pyStr(value: string): string {
  return JSON.stringify(String(value))
}

/** Bash 单引号字面量安全转义。 */
function shQuote(value: string): string {
  return `'${String(value).replace(/'/g, "'\\''")}'`
}

const ARRAY_INDEX_RE = /^(0|[1-9]\d*)$/

/** Python 按点分路径安全读取嵌套字典/列表的表达式，如 `cfg["servers"][0]["host"]`。 */
function pyPathExpr(rootVar: string, path: string): string {
  const parts = String(path || '')
    .split('.')
    .filter(Boolean)
  if (!parts.length) return rootVar
  return rootVar + parts.map((p) => (ARRAY_INDEX_RE.test(p) ? `[${p}]` : `[${pyStr(p)}]`)).join('')
}

/** jq 按点分路径安全读取表达式，如 `.["servers"] | .[0] | .["host"]`。 */
function jqPathExpr(path: string): string {
  const parts = String(path || '')
    .split('.')
    .filter(Boolean)
  if (!parts.length) return '.'
  return parts.map((p) => (ARRAY_INDEX_RE.test(p) ? `.[${p}]` : `.[${JSON.stringify(p)}]`)).join(' | ')
}

function allocUniqueVar(preferred: string, used: Set<string>, avoidBashReserved = false): string {
  let base = sanitizeVarIdentifier(preferred)
  if (avoidBashReserved && BASH_RESERVED_VARS.has(base)) {
    base = `${base}_VAL`
  }
  if (!used.has(base)) {
    used.add(base)
    return base
  }
  let idx = 2
  while (used.has(`${base}_${idx}`)) idx += 1
  const next = `${base}_${idx}`
  used.add(next)
  return next
}

export function generatePythonSnippet(
  secrets: ScriptSnippetSecret[],
  configs: Record<string, SecretSnippetEntryConfig>,
  options: Pick<BuildSnippetOptions, 'pythonStyle' | 'pythonIncludeUsage'> = {},
): string {
  if (!secrets.length) return '# 请先选择至少一条凭据'

  const style = options.pythonStyle || 'helper'
  const includeUsage = options.pythonIncludeUsage !== false
  const hasJson = secrets.some((s) => s.value_format === 'json')

  const lines: string[] = [
    '# 仅在平台会话沙箱（Bash / Skill）中有效：通过 nanzi-credential 动态取凭据，源码不含明文',
  ]
  if (hasJson) lines.push('import json')
  lines.push('import subprocess')
  lines.push('')

  if (style === 'helper') {
    lines.push('def get_secret(key: str) -> str:')
    lines.push('    """从平台凭据中心按标识读取一条凭据（失败时 stderr 为中文原因）。"""')
    lines.push('    res = subprocess.run(')
    lines.push('        ["nanzi-credential", "get", key],')
    lines.push('        capture_output=True, text=True, timeout=30,')
    lines.push('    )')
    lines.push('    if res.returncode != 0:')
    lines.push('        raise RuntimeError(res.stderr.strip() or f"取凭据失败：{key}")')
    lines.push('    return res.stdout.rstrip("\\r\\n")')
    if (hasJson) {
      lines.push('')
      lines.push('def get_secret_json(key: str) -> dict:')
      lines.push('    return json.loads(get_secret(key))')
    }
    lines.push('')
  }

  const usedVars = new Set<string>()
  const usedRawVars = new Set<string>()
  const loadedVars: string[] = []

  for (const sec of secrets) {
    const cfg = configs[sec.id] || {
      varName: suggestVarName(sec),
      unpackMode: 'dict' as const,
      pickedFields: [],
    }
    const baseVar = sanitizeVarIdentifier(cfg.varName || suggestVarName(sec))
    lines.push(`# ${safeSingleLineComment(sec.name)}（${safeSingleLineComment(sec.secret_key)}）`)

    if (sec.value_format === 'json') {
      const fetchExpr =
        style === 'helper'
          ? `get_secret_json(${pyStr(sec.secret_key)})`
          : `json.loads(subprocess.check_output(["nanzi-credential", "get", ${pyStr(sec.secret_key)}], text=True, timeout=30))`

      if (cfg.unpackMode === 'fields' && cfg.pickedFields.length > 0) {
        const rawBase = `_${baseVar.toLowerCase()}_cfg`
        let rawVar = rawBase
        let rawIdx = 2
        while (usedRawVars.has(rawVar)) {
          rawVar = `${rawBase}_${rawIdx}`
          rawIdx += 1
        }
        usedRawVars.add(rawVar)
        lines.push(`${rawVar} = ${fetchExpr}`)
        for (const field of cfg.pickedFields) {
          const targetVar = allocUniqueVar(`${baseVar}_${field}`, usedVars)
          lines.push(`${targetVar} = ${pyPathExpr(rawVar, field)}`)
          loadedVars.push(targetVar)
        }
      } else {
        const targetVar = allocUniqueVar(baseVar, usedVars)
        lines.push(`${targetVar} = ${fetchExpr}`)
        loadedVars.push(targetVar)
      }
    } else {
      const targetVar = allocUniqueVar(baseVar, usedVars)
      const fetchExpr =
        style === 'helper'
          ? `get_secret(${pyStr(sec.secret_key)})`
          : `subprocess.check_output(["nanzi-credential", "get", ${pyStr(sec.secret_key)}], text=True, timeout=30).rstrip("\\r\\n")`
      lines.push(`${targetVar} = ${fetchExpr}`)
      loadedVars.push(targetVar)
    }
    lines.push('')
  }

  if (includeUsage) {
    lines.push('# ── 使用示例（切勿直接 print 敏感凭据值） ──')
    lines.push(`print("已加载 ${loadedVars.length} 项凭据变量：", ${JSON.stringify(loadedVars)})`)
  }

  return lines.join('\n').trim()
}

export function generateBashSnippet(
  secrets: ScriptSnippetSecret[],
  configs: Record<string, SecretSnippetEntryConfig>,
  options: Pick<BuildSnippetOptions, 'bashJsonParser'> = {},
): string {
  if (!secrets.length) return '# 请先选择至少一条凭据'

  const parser = options.bashJsonParser || 'python3'
  const lines: string[] = [
    '#!/usr/bin/env bash',
    '# 仅在平台会话沙箱（Bash / Skill）中有效：通过 nanzi-credential 动态取凭据，源码不含明文',
    'set -euo pipefail',
    '',
  ]

  const usedVars = new Set<string>()
  const loadedVars: string[] = []

  for (const sec of secrets) {
    const cfg = configs[sec.id] || {
      varName: suggestVarName(sec),
      unpackMode: 'dict' as const,
      pickedFields: [],
    }
    const baseVar = sanitizeVarIdentifier(cfg.varName || suggestVarName(sec))
    lines.push(`# ${safeSingleLineComment(sec.name)}（${safeSingleLineComment(sec.secret_key)}）`)

    if (sec.value_format === 'json') {
      const rawVar = allocUniqueVar(`${baseVar}_JSON`, usedVars, true)
      lines.push(`${rawVar}=$(nanzi-credential get ${shQuote(sec.secret_key)})`)
      if (cfg.unpackMode === 'fields' && cfg.pickedFields.length > 0) {
        for (const field of cfg.pickedFields) {
          const targetVar = allocUniqueVar(`${baseVar}_${field}`, usedVars, true)
          if (parser === 'jq') {
            const jqFilter = `(${jqPathExpr(field)}) | if . == null then empty else . end`
            lines.push(`${targetVar}=$(jq -rc ${shQuote(jqFilter)} <<< "$${rawVar}")`)
          } else {
            const pyBody = `import json,sys; d=json.loads(sys.stdin.read()); v=${pyPathExpr('d', field)}; print("" if v is None else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list, bool)) else v)`
            lines.push(`${targetVar}=$(python3 -c ${shQuote(pyBody)} <<< "$${rawVar}")`)
          }
          loadedVars.push(targetVar)
        }
      } else {
        loadedVars.push(rawVar)
      }
    } else {
      const targetVar = allocUniqueVar(baseVar, usedVars, true)
      lines.push(`${targetVar}=$(nanzi-credential get ${shQuote(sec.secret_key)})`)
      loadedVars.push(targetVar)
    }
    lines.push('')
  }

  lines.push('# ── 使用示例（切勿直接 echo 敏感凭据值） ──')
  lines.push(`echo "已加载 ${loadedVars.length} 项凭据变量：${loadedVars.join(', ')}"`)

  return lines.join('\n').trim()
}

export function generateScriptSnippet(
  secrets: ScriptSnippetSecret[],
  configs: Record<string, SecretSnippetEntryConfig>,
  options: BuildSnippetOptions,
): string {
  if (options.lang === 'bash') {
    return generateBashSnippet(secrets, configs, options)
  }
  return generatePythonSnippet(secrets, configs, options)
}
