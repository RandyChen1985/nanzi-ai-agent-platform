<script setup lang="ts">
/**
 * Skill 环境变量可视化绑定面板（四来源 + 多值凭据一键展开）。
 *
 * 支持与平台 MCP / API 工具同口径的 4 种值来源：
 * 1. 暂不绑定（由用户自配/留空）
 * 2. 固定凭据（支持单值凭据 & 多值结构化 JSON 凭据选字段，并支持一键把多值凭据展开为多个环境变量）
 * 3. 按身份规则匹配（复用 SecretLocatorEditor.vue，按用户邮箱/账号/部门等动态匹配并支持试算）
 * 4. 上下文属性（直接注入当前登录用户的 {user.email} / {user.user_name} / {user.dept_code} 等身份属性）
 *
 * 两层绑定模型：
 * - 平台技能：系统管理员可切换编辑「平台全局默认」与「我的个人覆盖」；
 *   普通员工编辑「我的个人覆盖」，未覆盖的变量自动沿用全局默认。
 * - 个人技能：仅本人绑定。
 */
import { computed, onMounted, ref, watch } from 'vue'
import axios from '../../utils/axios'
import { useToast } from '../../composables/useToast'
import {
  BUILTIN_USER_VARIABLES,
  extractUserVariableKey,
  isSensitiveUserVariableKey,
} from '../../utils/userVariables'
import { sanitizeVarIdentifier, suggestVarName } from '../../utils/secretScriptSnippet'
import SecretLocatorEditor, {
  ruleSummary,
  type LocatorRule,
} from '../secrets/SecretLocatorEditor.vue'

type BindingStrategy = 'unbound' | 'fixed' | 'rule' | 'context'

interface SecretMeta {
  exists: boolean
  secret_key: string
  name: string
  owner_scope: string
  value_format: 'text' | 'json' | string
  value_template?: string | null
  status: string
  is_inactive: boolean
  script_allowed: boolean
  fields: string[]
}

interface BindingRecord {
  id: string
  var_name: string
  slot: string
  strategy?: 'fixed' | 'rule' | 'context'
  secret_id: string
  value_path: string
  rule?: LocatorRule | null
  rule_summary?: string
  is_global: boolean
  secret: SecretMeta | null
  ready: boolean
  effective_source?: 'global' | 'personal'
  overrides_global?: boolean
}

interface AvailableSecret {
  id: string
  secret_key: string
  name: string
  owner_scope: 'user' | 'system'
  value_format: 'text' | 'json'
  value_template?: string | null
  fields: string[]
  script_allowed: boolean
  status: string
}

interface DetectedEnvVar {
  var_name: string
  file: string
  line: number
  sensitive: boolean
  bound: boolean
  ready: boolean
}

interface SkillEnvBindingsResponse {
  skill_id: string
  scope: 'global' | 'personal'
  consumer_id: string
  can_edit_global: boolean
  global_bindings: BindingRecord[]
  personal_bindings: BindingRecord[]
  effective_bindings: BindingRecord[]
  available_secrets: AvailableSecret[]
  policy: {
    platform_allow_script: boolean
    user_allow_script: boolean
  }
}

interface EditableRow {
  uid: string
  var_name: string
  strategy: BindingStrategy
  secret_id: string
  value_path: string
  rule: LocatorRule | null
  source_hint: string
  /** 若原本绑定的凭据后来被停用/过期/未授权，保留服务端元信息用于下拉回显与提示 */
  bound_secret_meta?: SecretMeta | null
}

const props = withDefaults(
  defineProps<{
    bindingsEndpoint: string
    auditEndpoint?: string
    skillName?: string
    skillId?: string
    scope?: 'global' | 'personal'
    /** 从「凭据规范体检」跳转带入的待绑定环境变量名 */
    pendingImportVar?: string
  }>(),
  {
    auditEndpoint: '',
    skillName: '',
    skillId: '',
    scope: 'global',
    pendingImportVar: '',
  },
)

const emit = defineEmits<{
  (e: 'loaded', effectiveCount: number): void
  (e: 'saved', effectiveCount: number): void
  (e: 'go-audit'): void
  (e: 'consume-import-var'): void
}>()

const { showToast } = useToast()

const loading = ref(false)
const saving = ref(false)
const errorMsg = ref('')
const data = ref<SkillEnvBindingsResponse | null>(null)
const detectedVars = ref<DetectedEnvVar[]>([])
/** 编辑层级：personal（我的个人覆盖）| global（平台全局默认，仅系统管理员可见） */
const editLayer = ref<'personal' | 'global'>('personal')
const rows = ref<EditableRow[]>([])
const dirty = ref(false)

/** 多值（结构化 JSON）凭据一键批量展开条 */
const showMultiExpandBar = ref(false)
const multiExpandSecretId = ref('')
const multiExpandPrefix = ref('')

/** 身份规则匹配编辑器弹窗状态 */
const locatorOpen = ref(false)
const locatorEditingUid = ref('')
const locatorInitialRule = ref<LocatorRule | null>(null)
const locatorTitle = ref('按身份规则匹配凭据')
const locatorSlot = ref('')

let requestSeq = 0
let saveSeq = 0
let rowSeed = 0

const nextUid = () => `env-row-${++rowSeed}`

const ENV_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,119}$/
const VALUE_PATH_RE = /^[A-Za-z_][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+)*$/
const USER_RULE_KEY_SOURCES = new Set([
  'user.email',
  'user.user_name',
  'user.real_name',
  'user.dept_code',
  'user.user_id',
])
const MAX_SKILL_ENV_BINDINGS = 30

function isValidValuePath(raw: string): boolean {
  const path = raw.trim()
  if (!path) return true
  return path.length <= 255 && VALUE_PATH_RE.test(path)
}

function isSkillRuleSupported(rule: LocatorRule | null | undefined): boolean {
  if (!rule || !rule.key_source) return false
  if (!USER_RULE_KEY_SOURCES.has(rule.key_source)) return false
  if (rule.on_miss === 'model' || rule.on_miss === 'fallback_fixed') return false
  return true
}
const FORBIDDEN_VARS = new Set([
  'PATH',
  'HOME',
  'USER',
  'LOGNAME',
  'SHELL',
  'PWD',
  'OLDPWD',
  'IFS',
  'ENV',
  'BASH_ENV',
  'CDPATH',
  'GLOBIGNORE',
  'PROMPT_COMMAND',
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
  'PERL5OPT',
  'RUBYOPT',
  'NANZI_PLATFORM_URL',
  'NANZI_TICKET_FILE',
  'NANZI_CREDENTIAL_STATUS',
])

const selectableSecrets = computed<AvailableSecret[]>(() => {
  const list = data.value?.available_secrets ?? []
  if (editLayer.value === 'global') {
    return list.filter((s) => s.owner_scope === 'system')
  }
  return list
})

const multiValueSecrets = computed<AvailableSecret[]>(() => {
  return selectableSecrets.value.filter((s) => s.value_format === 'json' && s.fields.length > 0)
})

const secretById = computed<Record<string, AvailableSecret>>(() => {
  const map: Record<string, AvailableSecret> = {}
  for (const s of data.value?.available_secrets ?? []) {
    map[s.id] = s
  }
  return map
})

const globalByVar = computed<Record<string, BindingRecord>>(() => {
  const map: Record<string, BindingRecord> = {}
  for (const item of data.value?.global_bindings ?? []) {
    map[item.var_name] = item
  }
  return map
})

/** 扫描发现但尚未出现在当前编辑表里的环境变量 */
const unimportedDetectedVars = computed<DetectedEnvVar[]>(() => {
  const existing = new Set(rows.value.map((r) => r.var_name.trim()).filter(Boolean))
  if (editLayer.value === 'personal') {
    for (const g of data.value?.global_bindings ?? []) {
      if (g.ready) existing.add(g.var_name)
    }
  }
  return detectedVars.value.filter((d) => !existing.has(d.var_name))
})

function suggestSecretForVar(varName: string): { secretId: string; fieldPath: string } {
  const candidates = selectableSecrets.value
  if (!candidates.length) return { secretId: '', fieldPath: '' }

  const tokens = varName
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((t) => t.length >= 3 && !['api', 'key', 'token', 'secret', 'pass', 'password'].includes(t))
  const matched = tokens.length
    ? candidates.find((s) => {
        const hay = `${s.secret_key} ${s.name}`.toLowerCase()
        return tokens.some((tok) => hay.includes(tok))
      })
    : undefined
  if (!matched) return { secretId: '', fieldPath: '' }

  let fieldPath = ''
  if (matched.value_format === 'json' && matched.fields.length) {
    const lowerVar = varName.toLowerCase()
    const fieldHit = matched.fields.find(
      (f) => lowerVar.endsWith(`_${f.toLowerCase()}`) || lowerVar === f.toLowerCase(),
    )
    fieldPath = fieldHit ?? matched.fields[0] ?? ''
  }
  return { secretId: matched.id, fieldPath }
}

function hydrateRowsFromLayer() {
  const cur = data.value
  if (!cur) {
    rows.value = []
    dirty.value = false
    return
  }
  const sourceList =
    editLayer.value === 'global' ? cur.global_bindings : cur.personal_bindings
  const hintMap = new Map<string, string>()
  for (const d of detectedVars.value) {
    hintMap.set(d.var_name, `${d.file}:${d.line}`)
  }

  rows.value = sourceList.map((item) => {
    const strat: BindingStrategy =
      item.strategy === 'rule' || item.strategy === 'context' ? item.strategy : 'fixed'
    return {
      uid: nextUid(),
      var_name: item.var_name,
      strategy: strat,
      secret_id: item.secret_id || '',
      value_path: item.value_path || '',
      rule: item.rule ? { ...item.rule } : null,
      source_hint: hintMap.get(item.var_name) || '已保存绑定',
      bound_secret_meta: item.secret ?? null,
    }
  })
  dirty.value = false
  applyPendingImportVar()
}

function applyPendingImportVar() {
  const target = (props.pendingImportVar || '').trim()
  if (!target) return
  // 若目标变量已在平台全局默认绑定且当前停在个人层：
  // - 管理员直接切到「平台全局默认」层查看/编辑，不往个人覆盖层塞空白脏行；
  // - 普通用户若全局默认已就绪，保持个人层干净（可在上方全局默认卡片按需点「覆盖」），
  //   仅在未绑定或全局未就绪时预填一条个人覆盖行。
  if (editLayer.value === 'personal' && !rows.value.some((r) => r.var_name.trim() === target)) {
    const globalItem = globalByVar.value[target]
    if (globalItem) {
      if (data.value?.can_edit_global && !dirty.value) {
        editLayer.value = 'global'
        hydrateRowsFromLayer()
        return
      }
      if (globalItem.ready) {
        showToast(`环境变量「${target}」已由平台全局默认托管；如需个人覆盖请在上方全局默认栏点击「覆盖」`, 'info')
        emit('consume-import-var')
        return
      }
    }
  }
  const exists = rows.value.some((r) => r.var_name.trim() === target)
  if (!exists) {
    const rec = suggestSecretForVar(target)
    const hint = detectedVars.value.find((d) => d.var_name === target)
    rows.value.push({
      uid: nextUid(),
      var_name: target,
      strategy: 'fixed',
      secret_id: rec.secretId,
      value_path: rec.fieldPath,
      rule: null,
      source_hint: hint ? `${hint.file}:${hint.line}` : '来自凭据体检',
    })
    dirty.value = true
  }
  emit('consume-import-var')
}

async function loadAll() {
  if (!props.bindingsEndpoint) return
  const mySeq = ++requestSeq
  loading.value = true
  errorMsg.value = ''
  try {
    const bindingPromise = axios.get(props.bindingsEndpoint)
    const auditPromise = props.auditEndpoint
      ? axios.get(props.auditEndpoint).catch(() => null)
      : Promise.resolve(null)

    const [bindRes, auditRes] = await Promise.all([bindingPromise, auditPromise])
    if (mySeq !== requestSeq) return

    const payload: SkillEnvBindingsResponse = bindRes.data?.data ?? bindRes.data
    data.value = payload
    if (!payload.can_edit_global) {
      editLayer.value = 'personal'
    }
    const auditData = auditRes?.data?.data ?? auditRes?.data
    detectedVars.value = Array.isArray(auditData?.detected_env_vars)
      ? auditData.detected_env_vars
      : []

    hydrateRowsFromLayer()
    emit('loaded', payload.effective_bindings?.length ?? 0)
  } catch (err: any) {
    if (mySeq !== requestSeq) return
    data.value = null
    rows.value = []
    errorMsg.value = err?.response?.data?.detail || err?.message || '加载技能环境变量绑定失败'
  } finally {
    if (mySeq === requestSeq) {
      loading.value = false
    }
  }
}

watch(
  () => props.bindingsEndpoint,
  (next, prev) => {
    if (next !== prev) {
      saveSeq += 1
      saving.value = false
      data.value = null
      rows.value = []
      detectedVars.value = []
      errorMsg.value = ''
      editLayer.value = 'personal'
      dirty.value = false
      showMultiExpandBar.value = false
      multiExpandSecretId.value = ''
      multiExpandPrefix.value = ''
    }
    if (next) void loadAll()
  },
)

watch(
  () => props.pendingImportVar,
  (val) => {
    // 正在 loadAll() 刷新时不抢先消费 pendingImportVar，待响应落地后由 hydrateRowsFromLayer() 统一处理
    if (val && data.value && !loading.value) {
      applyPendingImportVar()
    }
  },
)

onMounted(() => {
  if (props.bindingsEndpoint) {
    void loadAll()
  }
})

function switchLayer(layer: 'personal' | 'global') {
  if (editLayer.value === layer || saving.value) return
  if (dirty.value) {
    showToast('当前层级有未保存的修改，请先点击保存或重置后再切换层级', 'warning')
    return
  }
  editLayer.value = layer
  showMultiExpandBar.value = false
  multiExpandSecretId.value = ''
  multiExpandPrefix.value = ''
  hydrateRowsFromLayer()
}

function addEmptyRow() {
  rows.value.push({
    uid: nextUid(),
    var_name: '',
    strategy: 'fixed',
    secret_id: '',
    value_path: '',
    rule: null,
    source_hint: '手动声明',
  })
  dirty.value = true
}

function importDetectedVars() {
  const list = unimportedDetectedVars.value
  if (!list.length) return
  for (const item of list) {
    const rec = suggestSecretForVar(item.var_name)
    rows.value.push({
      uid: nextUid(),
      var_name: item.var_name,
      strategy: 'fixed',
      secret_id: rec.secretId,
      value_path: rec.fieldPath,
      rule: null,
      source_hint: `${item.file}:${item.line}`,
    })
  }
  dirty.value = true
  showToast(`已导入 ${list.length} 个脚本环境变量`, 'success')
}

function openMultiExpandBar() {
  if (!multiValueSecrets.value.length) {
    showToast('当前没有可用的结构化（多值）凭据，请先在凭据中心创建 JSON/模板凭据', 'info')
    return
  }
  const stillValid = multiValueSecrets.value.some((s) => s.id === multiExpandSecretId.value)
  if (!stillValid) {
    const first = multiValueSecrets.value[0]
    if (first) {
      multiExpandSecretId.value = first.id
      multiExpandPrefix.value = suggestVarName(first)
    }
  }
  showMultiExpandBar.value = !showMultiExpandBar.value
}

function onMultiExpandSecretChange(secId: string) {
  multiExpandSecretId.value = secId
  const sec = multiValueSecrets.value.find((s) => s.id === secId)
  if (sec) {
    multiExpandPrefix.value = suggestVarName(sec)
  }
}

/** 一键将一条多值（结构化 JSON）凭据的全部字段铺成多个环境变量绑定 */
function applyMultiExpand() {
  const sec = multiValueSecrets.value.find((s) => s.id === multiExpandSecretId.value)
  if (!sec || !sec.fields.length) {
    showToast('请先选择一条当前层级可用的结构化凭据', 'error')
    return
  }
  const prefix = sanitizeVarIdentifier(multiExpandPrefix.value || suggestVarName(sec), 'SECRET').slice(0, 100)
  const batchUsedNames = new Set<string>()
  let added = 0
  let updated = 0
  for (const fld of sec.fields) {
    const fieldIdent = sanitizeVarIdentifier(fld, '')
    const baseRaw = fieldIdent ? `${prefix}_${fieldIdent}` : prefix
    let candidateName = baseRaw.slice(0, 120)
    // 同批多字段清洗后若撞名（如 auth.token 与 auth_token），自动加数字后缀防静默覆写
    if (batchUsedNames.has(candidateName)) {
      let suffix = 2
      while (true) {
        const tail = `_${suffix}`
        const nextName = `${baseRaw.slice(0, 120 - tail.length)}${tail}`
        if (!batchUsedNames.has(nextName)) {
          candidateName = nextName
          break
        }
        suffix += 1
      }
    }
    if (!ENV_NAME_RE.test(candidateName) || FORBIDDEN_VARS.has(candidateName.toUpperCase())) continue
    batchUsedNames.add(candidateName)

    const existing = rows.value.find((r) => r.var_name.trim() === candidateName)
    if (existing) {
      existing.strategy = 'fixed'
      existing.secret_id = sec.id
      existing.value_path = fld
      existing.rule = null
      existing.bound_secret_meta = null
      updated += 1
    } else {
      rows.value.push({
        uid: nextUid(),
        var_name: candidateName,
        strategy: 'fixed',
        secret_id: sec.id,
        value_path: fld,
        rule: null,
        source_hint: `多值展开 · ${sec.secret_key}`,
      })
      added += 1
    }
  }
  if (added + updated === 0) {
    showToast('未能展开可用环境变量（所有推导变量名均命中系统保留变量，请调整前缀）', 'warning')
    return
  }
  dirty.value = true
  showMultiExpandBar.value = false
  if (rows.value.length > MAX_SKILL_ENV_BINDINGS) {
    showToast(
      `已展开 ${added + updated} 个变量，但当前共 ${rows.value.length} 个超过上限 ${MAX_SKILL_ENV_BINDINGS}，请移除不需要的行后再保存`,
      'warning',
    )
    return
  }
  showToast(
    `已从「${sec.secret_key}」展开 ${added + updated} 个环境变量（新增 ${added}，更新 ${updated}），请点击保存生效`,
    'success',
  )
}

function overrideGlobalVar(globalItem: BindingRecord) {
  if (editLayer.value !== 'personal') {
    if (dirty.value) {
      showToast('请先保存或重置当前修改', 'warning')
      return
    }
    editLayer.value = 'personal'
    hydrateRowsFromLayer()
  }
  if (rows.value.some((r) => r.var_name.trim() === globalItem.var_name)) {
    showToast(`${globalItem.var_name} 已在你的个人覆盖列表中`, 'info')
    return
  }
  rows.value.push({
    uid: nextUid(),
    var_name: globalItem.var_name,
    strategy: 'fixed',
    secret_id: '',
    value_path: '',
    rule: null,
    source_hint: '覆盖平台全局默认',
  })
  dirty.value = true
}

function removeRow(uid: string) {
  rows.value = rows.value.filter((r) => r.uid !== uid)
  dirty.value = true
}

function onStrategyChange(row: EditableRow, next: BindingStrategy) {
  if (row.strategy === next) return
  row.strategy = next
  row.bound_secret_meta = null
  if (next === 'unbound') {
    row.secret_id = ''
    row.value_path = ''
    row.rule = null
  } else if (next === 'fixed') {
    row.rule = null
    row.value_path = ''
  } else if (next === 'rule') {
    row.secret_id = ''
    row.value_path = ''
  } else if (next === 'context') {
    row.secret_id = ''
    row.rule = null
    if (!extractUserVariableKey(row.value_path)) {
      row.value_path = BUILTIN_USER_VARIABLES[0]?.value || '{user.user_name}'
    }
  }
  dirty.value = true
}

function onSecretChange(row: EditableRow, secretId: string) {
  row.secret_id = secretId
  row.bound_secret_meta = null
  const sec = secretById.value[secretId]
  if (sec && sec.value_format === 'json' && sec.fields.length > 0) {
    if (!sec.fields.includes(row.value_path)) {
      const lowerVar = row.var_name.toLowerCase()
      const hit = sec.fields.find(
        (f) => lowerVar.endsWith(`_${f.toLowerCase()}`) || lowerVar === f.toLowerCase(),
      )
      row.value_path = hit ?? sec.fields[0] ?? ''
    }
  } else {
    row.value_path = ''
  }
  dirty.value = true
}

function onContextSelectChange(row: EditableRow, selected: string) {
  if (selected === '__custom__') {
    if (BUILTIN_USER_VARIABLES.some((u) => u.value === row.value_path)) {
      row.value_path = '{user.}'
      dirty.value = true
    }
    return
  }
  row.value_path = selected
  dirty.value = true
}

function openRuleEditor(row: EditableRow) {
  locatorEditingUid.value = row.uid
  locatorTitle.value = `环境变量 ${row.var_name || '（未命名）'} 的身份匹配规则`
  locatorSlot.value = `env:${row.var_name || ''}`
  locatorInitialRule.value = row.rule
    ? { ...row.rule, value_path: row.value_path || '' }
    : null
  locatorOpen.value = true
}

function handleLocatorSaved(savedRule: LocatorRule) {
  const row = rows.value.find((r) => r.uid === locatorEditingUid.value)
  if (row) {
    const { value_path, ...pureRule } = savedRule
    row.rule = pureRule
    row.value_path = String(value_path || '').trim()
    row.strategy = 'rule'
    dirty.value = true
  }
  locatorOpen.value = false
}

function describeGlobalBinding(g: BindingRecord): string {
  if (g.strategy === 'rule') {
    const sum = g.rule_summary || (g.rule ? ruleSummary(g.rule) : '按身份规则匹配')
    return g.value_path ? `规则：${sum}（.${g.value_path}）` : `规则：${sum}`
  }
  if (g.strategy === 'context') {
    return `上下文：${g.value_path}`
  }
  const key = g.secret?.secret_key || g.secret?.name || '凭据'
  return g.value_path ? `${key}.${g.value_path}` : key
}

function validateRow(row: EditableRow): string {
  const name = row.var_name.trim()
  if (!name) return '请输入环境变量名'
  if (!ENV_NAME_RE.test(name)) return '仅允许字母/数字/下划线且不以数字开头'
  if (FORBIDDEN_VARS.has(name.toUpperCase())) return '禁止覆盖系统保留变量'

  if (row.strategy === 'unbound') {
    return editLayer.value === 'personal' && globalByVar.value[name]
      ? '保存后沿用全局默认'
      : '暂不绑定（保存时移除）'
  }
  if (row.strategy === 'context') {
    const expr = row.value_path.trim()
    const attrKey = extractUserVariableKey(expr)
    if (!attrKey || expr.length > 255) return '请选择合法上下文属性'
    if (isSensitiveUserVariableKey(attrKey)) return '禁止将敏感属性作为上下文注入'
    return ''
  }
  if (row.strategy === 'rule') {
    if (!row.rule || !row.rule.key_source) return '请点击「配置规则」'
    if (!isSkillRuleSupported(row.rule)) return '规则含不支持选项，请重新编辑'
    if (!isValidValuePath(row.value_path)) return '取用字段路径格式不合法'
    return ''
  }

  // fixed
  if (!row.secret_id) {
    return editLayer.value === 'personal' && globalByVar.value[name]
      ? '未选凭据（保存后沿用全局默认）'
      : '未选凭据（保存时移除）'
  }
  const sec = secretById.value[row.secret_id]
  if (!sec) {
    if (row.bound_secret_meta?.is_inactive) return '凭据已停用或已过期，请更换'
    if (row.bound_secret_meta?.status === 'unauthorized') return '凭据未获授权，请更换'
    return '所选凭据不可用'
  }
  if (!sec.script_allowed) return '未开启「脚本可用」场景'
  if (sec.value_format === 'json') {
    if (!row.value_path) return '请选择 JSON 字段'
  }
  return ''
}

function isRowReady(row: EditableRow): boolean {
  return validateRow(row) === ''
}

/** 个人编辑表中是否存在对该全局变量的「实质覆盖」（不含未选凭据的空行与暂不绑定行） */
function hasEffectivePersonalOverride(varName: string): boolean {
  return rows.value.some((r) => {
    if (r.var_name.trim() !== varName) return false
    if (r.strategy === 'unbound') return false
    if (r.strategy === 'fixed') return Boolean(r.secret_id)
    if (r.strategy === 'rule') {
      return isSkillRuleSupported(r.rule) && isValidValuePath(r.value_path)
    }
    if (r.strategy === 'context') {
      const expr = r.value_path.trim()
      const k = extractUserVariableKey(expr)
      return Boolean(k && expr.length <= 255 && !isSensitiveUserVariableKey(k))
    }
    return false
  })
}

async function handleSave() {
  if (!props.bindingsEndpoint || saving.value || loading.value) return
  const seen = new Set<string>()
  const payloadItems: Array<{
    var_name: string
    strategy: BindingStrategy
    secret_id: string
    value_path: string
    rule: LocatorRule | null
  }> = []

  for (const row of rows.value) {
    const name = row.var_name.trim()
    if (!name && ((row.strategy === 'fixed' && !row.secret_id) || row.strategy === 'unbound')) {
      continue
    }
    if (!name) {
      showToast('存在未填写变量名的行，请补充或移除后再保存', 'error')
      return
    }
    if (!ENV_NAME_RE.test(name)) {
      showToast(`环境变量名「${name}」格式不合法`, 'error')
      return
    }
    if (FORBIDDEN_VARS.has(name.toUpperCase())) {
      showToast(`安全拦截：禁止绑定系统保留变量「${name}」`, 'error')
      return
    }
    if (seen.has(name)) {
      showToast(`环境变量「${name}」重复，请合并`, 'error')
      return
    }
    seen.add(name)

    if (row.strategy === 'unbound') {
      continue
    }
    if (row.strategy === 'context') {
      const expr = row.value_path.trim()
      const attrKey = extractUserVariableKey(expr)
      if (!attrKey || expr.length > 255) {
        showToast(`「${name}」选择了上下文属性，请填写合法占位符（如 {user.email}）`, 'error')
        return
      }
      if (isSensitiveUserVariableKey(attrKey)) {
        showToast(`「${name}」禁止注入敏感用户属性 ${expr}，请改用凭据中心托管`, 'error')
        return
      }
      payloadItems.push({
        var_name: name,
        strategy: 'context',
        secret_id: '',
        value_path: expr,
        rule: null,
      })
      continue
    }
    if (row.strategy === 'rule') {
      if (!row.rule || !row.rule.key_source) {
        showToast(`「${name}」选择了按身份规则匹配，请先点击「配置规则」`, 'error')
        return
      }
      if (!isSkillRuleSupported(row.rule)) {
        showToast(`「${name}」的身份匹配规则包含 Skill 不支持的选项，请点击「编辑规则」修正`, 'error')
        return
      }
      if (!isValidValuePath(row.value_path)) {
        showToast(`「${name}」的取用字段路径「${row.value_path.trim()}」格式不合法`, 'error')
        return
      }
      const { value_path: _drop, ...pureRule } = row.rule
      payloadItems.push({
        var_name: name,
        strategy: 'rule',
        secret_id: '',
        value_path: row.value_path.trim(),
        rule: pureRule,
      })
      continue
    }

    // fixed
    if (!row.secret_id) {
      continue
    }
    const sec = secretById.value[row.secret_id]
    if (!sec) {
      showToast(
        row.bound_secret_meta?.is_inactive
          ? `「${name}」指向的凭据已停用或已过期，请更换有效凭据后再保存`
          : `「${name}」指向的凭据不可用，请更换凭据或移除该行后再保存`,
        'error',
      )
      return
    }
    if (sec.value_format === 'json') {
      if (!row.value_path) {
        showToast(`「${name}」绑定了结构化凭据，请选择要提取的 JSON 字段`, 'error')
        return
      }
    }
    payloadItems.push({
      var_name: name,
      strategy: 'fixed',
      secret_id: row.secret_id,
      value_path: sec.value_format === 'json' ? (row.value_path || '') : '',
      rule: null,
    })
  }

  if (payloadItems.length > MAX_SKILL_ENV_BINDINGS) {
    showToast(`单个技能最多绑定 ${MAX_SKILL_ENV_BINDINGS} 个环境变量，当前有 ${payloadItems.length} 个，请移除多余行后再保存`, 'error')
    return
  }

  const targetEndpoint = props.bindingsEndpoint
  const targetLayer = editLayer.value
  const mySaveSeq = ++saveSeq
  const myLoadSeq = ++requestSeq
  saving.value = true
  try {
    const res = await axios.put(targetEndpoint, {
      is_global: targetLayer === 'global',
      items: payloadItems,
    })
    if (mySaveSeq !== saveSeq || props.bindingsEndpoint !== targetEndpoint) return
    if (myLoadSeq !== requestSeq) return
    const nextData: SkillEnvBindingsResponse = res.data?.data ?? res.data
    data.value = nextData
    hydrateRowsFromLayer()
    const effCount = nextData.effective_bindings?.length ?? 0
    emit('saved', effCount)
    showToast(
      targetLayer === 'global'
        ? '已保存平台全局默认环境变量绑定'
        : '已保存环境变量绑定，Bash 执行本技能脚本时将按作用域自动注入',
      'success',
    )
  } catch (err: any) {
    if (mySaveSeq !== saveSeq || props.bindingsEndpoint !== targetEndpoint) return
    showToast(err?.response?.data?.detail || err?.message || '保存绑定失败', 'error')
  } finally {
    if (mySaveSeq === saveSeq) {
      saving.value = false
    }
  }
}

defineExpose({
  loadAll,
  hasUnsavedChanges: () => dirty.value,
  isBusy: () => loading.value || saving.value,
})
</script>

<template>
  <div class="skill-env-bindings-panel flex flex-col gap-3 text-gray-800">
    <!-- 顶部说明与操作栏 -->
    <div class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-200 bg-white px-4 py-3 shadow-2xs">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-sm font-bold text-gray-900">环境变量可视化绑定</span>
          <span class="rounded-full border border-primary/20 bg-primary/5 px-2 py-0.5 text-[10px] font-bold text-primary">
            支持固定凭据 · 多值展开 · 身份规则 · 上下文属性
          </span>
          <span
            v-if="data"
            class="rounded-full border border-gray-200 bg-gray-50 px-2 py-0.5 font-mono text-[10px] text-gray-500"
          >
            {{ data.consumer_id }}
          </span>
        </div>
        <p class="mt-0.5 text-[11px] text-gray-500">
          零改源码托管脚本里的 <code class="font-mono">os.environ</code> / <code class="font-mono">$VAR</code>：仅在 Bash 直接执行本技能脚本时临时注入，执行完即销毁并全程脱敏。
        </p>
      </div>

      <div class="flex shrink-0 flex-wrap items-center gap-2">
        <button
          type="button"
          class="rounded-lg border border-primary/25 bg-primary/5 px-2.5 py-1.5 text-xs font-semibold text-primary hover:bg-primary/10"
          @click="openMultiExpandBar"
        >
          🧩 一键展开多值凭据
        </button>
        <button
          type="button"
          class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-gray-700 hover:bg-gray-50"
          @click="addEmptyRow"
        >
          + 新增变量
        </button>
        <button
          type="button"
          class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-gray-600 hover:bg-gray-50"
          @click="emit('go-audit')"
        >
          查看凭据体检
        </button>
      </div>
    </div>

    <!-- 多值（结构化 JSON）凭据一键批量展开面板 -->
    <div
      v-if="showMultiExpandBar && data"
      class="flex flex-wrap items-end gap-3 rounded-xl border border-primary/25 bg-primary/[0.03] px-4 py-3 text-xs"
    >
      <label class="flex flex-col gap-1">
        <span class="font-semibold text-gray-700">选择多值（结构化 JSON）凭据</span>
        <select
          :value="multiExpandSecretId"
          class="h-8 w-64 rounded-lg border border-gray-300 bg-white px-2.5 py-0 text-xs outline-none focus:border-primary"
          @change="onMultiExpandSecretChange(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="sec in multiValueSecrets" :key="sec.id" :value="sec.id">
            {{ sec.owner_scope === 'system' ? '[系统]' : '[个人]' }} {{ sec.secret_key }}（{{ sec.fields.length }} 字段）
          </option>
        </select>
      </label>
      <label class="flex flex-col gap-1">
        <span class="font-semibold text-gray-700">环境变量前缀（生成 <code class="font-mono">前缀_字段名</code>）</span>
        <input
          v-model="multiExpandPrefix"
          type="text"
          placeholder="如 SMTP"
          class="h-8 w-40 rounded-lg border border-gray-300 bg-white px-2.5 py-0 font-mono text-xs outline-none focus:border-primary"
        />
      </label>
      <div class="flex items-center gap-2">
        <button
          type="button"
          class="h-8 rounded-lg bg-primary px-3 text-xs font-bold text-white hover:bg-primary-dark"
          @click="applyMultiExpand"
        >
          一键批量映射字段
        </button>
        <button
          type="button"
          class="h-8 rounded-lg border border-gray-200 bg-white px-2.5 text-xs text-gray-600 hover:bg-gray-50"
          @click="showMultiExpandBar = false"
        >
          取消
        </button>
      </div>
    </div>

    <!-- 加载态 / 错误态 -->
    <div
      v-if="loading && !data"
      class="flex flex-col items-center justify-center rounded-xl border border-gray-200 bg-white py-12"
    >
      <div class="h-7 w-7 animate-spin rounded-full border-3 border-primary border-t-transparent" />
      <p class="mt-2.5 text-xs text-gray-500">正在加载环境变量绑定与可见凭据…</p>
    </div>

    <div
      v-else-if="errorMsg"
      class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50/70 px-4 py-3 text-xs text-red-700"
    >
      <span>{{ errorMsg }}</span>
      <button
        type="button"
        class="rounded-lg border border-red-200 bg-white px-2.5 py-1 font-semibold text-red-700 hover:bg-red-50"
        @click="loadAll"
      >
        重试
      </button>
    </div>

    <template v-else-if="data">
      <!-- 脚本总开关前置避坑提醒 -->
      <div
        v-if="!data.policy.platform_allow_script || !data.policy.user_allow_script"
        class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs leading-relaxed text-amber-800"
      >
        <strong>运行时前置开关提醒（仅影响凭据类来源，上下文属性不受限）：</strong>
        <template v-if="!data.policy.platform_allow_script">
          平台策略「允许脚本读取凭据」当前关闭，请管理员在「系统配置 → 凭证策略」中开启；
        </template>
        <template v-if="!data.policy.user_allow_script">
          你的个人偏好「允许脚本读取我的凭据」当前关闭，请在「个人凭据中心 → 注入策略」中开启后，运行时才会自动注入凭据。
        </template>
      </div>

      <!-- 平台技能两层切换（仅系统管理员可切全局默认） -->
      <div
        v-if="data.scope === 'global'"
        class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-200 bg-white px-4 py-2.5"
      >
        <div class="text-xs text-gray-600">
          <template v-if="editLayer === 'global'">
            <strong class="text-gray-900">平台全局默认层：</strong>固定凭据仅限系统级凭据，也可配「按身份规则匹配」或「上下文属性」让全员自动命中各人凭据/身份。
          </template>
          <template v-else>
            <strong class="text-gray-900">我的个人覆盖层：</strong>仅对你生效且优先于平台全局默认；未单独覆盖的变量将自动沿用全局默认。
          </template>
        </div>
        <div
          v-if="data.can_edit_global"
          class="inline-flex shrink-0 rounded-lg bg-gray-100 p-0.5 text-xs"
        >
          <button
            type="button"
            class="rounded-md px-3 py-1 font-bold transition-all"
            :class="editLayer === 'personal' ? 'bg-white text-primary shadow-2xs' : 'text-gray-500'"
            @click="switchLayer('personal')"
          >
            我的个人覆盖（{{ data.personal_bindings.length }}）
          </button>
          <button
            type="button"
            class="rounded-md px-3 py-1 font-bold transition-all"
            :class="editLayer === 'global' ? 'bg-white text-primary shadow-2xs' : 'text-gray-500'"
            @click="switchLayer('global')"
          >
            平台全局默认（{{ data.global_bindings.length }}）
          </button>
        </div>
      </div>

      <!-- 与「凭据规范体检」联动的一键导入横幅 -->
      <div
        v-if="unimportedDetectedVars.length"
        class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-sky-200 bg-sky-50/80 px-4 py-2.5 text-xs text-sky-900"
      >
        <div class="min-w-0 flex-1 leading-relaxed">
          <strong>自动发现脚本环境变量：</strong>
          检测到 {{ unimportedDetectedVars.length }} 个未绑定的环境变量（
          <span
            v-for="(v, i) in unimportedDetectedVars.slice(0, 6)"
            :key="v.var_name"
          >
            <code class="rounded bg-white/80 px-1 py-0.5 font-mono text-[11px]">{{ v.var_name }}</code><span v-if="i < Math.min(unimportedDetectedVars.length, 6) - 1">、</span>
          </span>
          <span v-if="unimportedDetectedVars.length > 6"> 等</span>
          ），可一键导入映射表后选择对应值来源。
        </div>
        <button
          type="button"
          class="shrink-0 rounded-lg bg-primary px-3 py-1.5 text-[11px] font-bold text-white hover:bg-primary-dark"
          @click="importDetectedVars"
        >
          一键导入 ({{ unimportedDetectedVars.length }})
        </button>
      </div>

      <!-- 个人视角下：若平台技能已有全局默认绑定，展示清晰只读参考区 + 「单独覆盖」入口 -->
      <div
        v-if="data.scope === 'global' && editLayer === 'personal' && data.global_bindings.length"
        class="rounded-xl border border-gray-200 bg-white p-3.5"
      >
        <div class="mb-2 flex items-center justify-between">
          <span class="text-xs font-bold text-gray-800">平台全局默认绑定（未覆盖时自动沿用）</span>
          <span class="text-[11px] text-gray-400">共 {{ data.global_bindings.length }} 项</span>
        </div>
        <div class="flex flex-wrap gap-2">
          <div
            v-for="g in data.global_bindings"
            :key="g.id"
            class="flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs"
            :class="
              hasEffectivePersonalOverride(g.var_name)
                ? 'border-gray-200 bg-gray-50 text-gray-400 line-through'
                : g.ready
                  ? 'border-emerald-200 bg-emerald-50/50 text-gray-700'
                  : 'border-amber-200 bg-amber-50/60 text-amber-800'
            "
          >
            <code class="font-mono font-bold">{{ g.var_name }}</code>
            <span class="text-[11px]">→ {{ describeGlobalBinding(g) }}</span>
            <button
              v-if="!rows.some((r) => r.var_name.trim() === g.var_name)"
              type="button"
              class="rounded border border-gray-200 bg-white px-1.5 py-0.5 text-[10px] font-semibold text-primary hover:bg-primary/5"
              @click="overrideGlobalVar(g)"
            >
              用我的覆盖
            </button>
          </div>
        </div>
      </div>

      <!-- 可编辑环境变量映射表 -->
      <div class="overflow-x-auto rounded-xl border border-gray-200 bg-white">
        <div
          v-if="!rows.length"
          class="px-5 py-10 text-center"
        >
          <p class="text-sm font-semibold text-gray-700">
            {{ editLayer === 'global' ? '尚未配置平台全局默认环境变量' : '尚未配置环境变量绑定' }}
          </p>
          <p class="mt-1 text-xs text-gray-500">
            点击上方「一键导入」「🧩 一键展开多值凭据」或「+ 新增变量」，支持固定凭据、按身份规则匹配与上下文属性。
          </p>
        </div>

        <table v-else class="min-w-full divide-y divide-gray-200 text-left text-xs">
          <thead class="bg-gray-50 text-[11px] font-semibold text-gray-500">
            <tr>
              <th class="px-3 py-2.5">环境变量名</th>
              <th class="px-3 py-2.5">值来源</th>
              <th class="px-3 py-2.5">绑定配置（凭据 / 规则 / 上下文属性）</th>
              <th class="px-3 py-2.5">状态校验</th>
              <th class="px-3 py-2.5 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-gray-100">
            <tr v-for="row in rows" :key="row.uid" class="hover:bg-gray-50/50">
              <!-- 环境变量名与来源标签 -->
              <td class="px-3 py-3 align-top">
                <input
                  v-model="row.var_name"
                  type="text"
                  placeholder="如 JIRA_API_TOKEN"
                  class="h-8 w-44 rounded-lg border border-gray-300 bg-white px-2.5 py-0 font-mono text-xs text-gray-900 outline-none focus:border-primary"
                  @input="dirty = true"
                />
                <div class="mt-1.5 flex flex-wrap items-center gap-1">
                  <span class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[10px] text-gray-500">
                    {{ row.source_hint }}
                  </span>
                  <span
                    v-if="editLayer === 'personal' && globalByVar[row.var_name.trim()]"
                    class="rounded bg-purple-50 px-1.5 py-0.5 text-[10px] font-semibold text-purple-700"
                  >
                    覆盖全局
                  </span>
                </div>
              </td>

              <!-- 四选一值来源 -->
              <td class="whitespace-nowrap px-3 py-3 align-top">
                <select
                  :value="row.strategy"
                  class="h-8 w-44 rounded-lg border border-gray-300 bg-white px-2.5 py-0 text-xs font-medium text-gray-800 outline-none focus:border-primary"
                  @change="onStrategyChange(row, ($event.target as HTMLSelectElement).value as BindingStrategy)"
                >
                  <option value="unbound">暂不绑定（由用户自配/留空）</option>
                  <option value="fixed">固定凭据</option>
                  <option value="rule">按身份规则匹配</option>
                  <option value="context">上下文属性</option>
                </select>
              </td>

              <!-- 按值来源动态渲染配置区 -->
              <td class="px-3 py-3 align-top">
                <!-- 1) 暂不绑定 -->
                <div v-if="row.strategy === 'unbound'" class="flex min-h-8 items-center text-[11px] text-gray-400">
                  {{
                    editLayer === 'personal' && globalByVar[row.var_name.trim()]
                      ? '保存后移除个人覆盖，运行时沿用平台全局默认'
                      : '不自动注入，由脚本默认值或个人层覆盖提供'
                  }}
                </div>

                <!-- 2) 固定凭据（单值 + 结构化 JSON 字段二级下拉） -->
                <div v-else-if="row.strategy === 'fixed'" class="flex min-h-8 flex-wrap items-center gap-2">
                  <select
                    :value="row.secret_id"
                    class="h-8 w-56 rounded-lg border border-gray-300 bg-white px-2.5 py-0 text-xs text-gray-800 outline-none focus:border-primary"
                    @change="onSecretChange(row, ($event.target as HTMLSelectElement).value)"
                  >
                    <option value="">— 选择凭据 —</option>
                    <option
                      v-if="row.secret_id && !selectableSecrets.some((s) => s.id === row.secret_id)"
                      :value="row.secret_id"
                    >
                      ⚠️ {{ row.bound_secret_meta?.secret_key || row.bound_secret_meta?.name || row.secret_id }}（已停用/已过期）
                    </option>
                    <option
                      v-for="sec in selectableSecrets"
                      :key="sec.id"
                      :value="sec.id"
                    >
                      {{ sec.owner_scope === 'system' ? '[系统]' : '[个人]' }} {{ sec.secret_key }} · {{ sec.name }}{{ sec.script_allowed ? '' : '（未开脚本可用）' }}
                    </option>
                  </select>
                  <select
                    v-if="row.secret_id && secretById[row.secret_id]?.value_format === 'json'"
                    v-model="row.value_path"
                    class="h-8 w-36 rounded-lg border border-gray-300 bg-white px-2 py-0 font-mono text-xs text-gray-800 outline-none focus:border-primary"
                    @change="dirty = true"
                  >
                    <option value="">— 选择字段 —</option>
                    <option
                      v-if="
                        row.value_path &&
                        !(secretById[row.secret_id]?.fields || []).includes(row.value_path)
                      "
                      :value="row.value_path"
                    >
                      .{{ row.value_path }}
                    </option>
                    <option
                      v-for="fld in secretById[row.secret_id]?.fields || []"
                      :key="fld"
                      :value="fld"
                    >
                      .{{ fld }}
                    </option>
                  </select>
                </div>

                <!-- 3) 按身份规则匹配 -->
                <div v-else-if="row.strategy === 'rule'" class="flex min-h-8 flex-wrap items-center gap-2">
                  <span
                    v-if="row.rule"
                    class="inline-flex h-7 max-w-[260px] items-center truncate rounded-lg border border-purple-200 bg-purple-50 px-2.5 text-[11px] font-medium text-purple-800"
                    :title="ruleSummary(row.rule) + (row.value_path ? ` · 取字段 .${row.value_path}` : '')"
                  >
                    {{ ruleSummary(row.rule) }}<template v-if="row.value_path"> · .{{ row.value_path }}</template>
                  </span>
                  <span v-else class="text-[11px] text-amber-600">尚未配置匹配规则</span>
                  <button
                    type="button"
                    class="h-7 shrink-0 rounded-lg border border-primary/30 bg-primary/5 px-2.5 text-[11px] font-semibold text-primary hover:bg-primary/10"
                    @click="openRuleEditor(row)"
                  >
                    {{ row.rule ? '编辑规则' : '配置规则' }}
                  </button>
                </div>

                <!-- 4) 上下文属性 -->
                <div v-else-if="row.strategy === 'context'" class="flex min-h-8 flex-wrap items-center gap-2">
                  <select
                    :value="BUILTIN_USER_VARIABLES.some((u) => u.value === row.value_path) ? row.value_path : '__custom__'"
                    class="h-8 w-44 rounded-lg border border-gray-300 bg-white px-2.5 py-0 text-xs text-gray-800 outline-none focus:border-primary"
                    @change="onContextSelectChange(row, ($event.target as HTMLSelectElement).value)"
                  >
                    <option v-for="u in BUILTIN_USER_VARIABLES" :key="u.value" :value="u.value">
                      {{ u.label }}（{{ u.value }}）
                    </option>
                    <option value="__custom__">自定义扩展属性…</option>
                  </select>
                  <input
                    v-model="row.value_path"
                    type="text"
                    placeholder="{user.email}"
                    class="h-8 w-40 rounded-lg border border-gray-300 bg-white px-2.5 py-0 font-mono text-xs text-gray-800 outline-none focus:border-primary"
                    @input="dirty = true"
                  />
                </div>
              </td>

              <!-- 状态校验 -->
              <td class="whitespace-nowrap px-3 py-3 align-top">
                <div class="flex h-8 items-center">
                  <span
                    v-if="isRowReady(row)"
                    class="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700"
                  >
                    {{
                      row.strategy === 'context'
                        ? '✓ 上下文注入'
                        : row.strategy === 'rule'
                          ? '✓ 规则匹配就绪'
                          : '✓ 可自动注入'
                    }}
                  </span>
                  <span
                    v-else
                    class="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700"
                  >
                    {{ validateRow(row) }}
                  </span>
                </div>
              </td>

              <td class="whitespace-nowrap px-3 py-3 text-right align-top">
                <div class="flex h-8 items-center justify-end">
                  <button
                    type="button"
                    class="rounded px-2 py-1 text-[11px] font-semibold text-red-600 hover:bg-red-50"
                    @click="removeRow(row.uid)"
                  >
                    移除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 底部保存条 -->
      <div class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-200 bg-white px-4 py-3">
        <div class="text-[11px] text-gray-500">
          安全说明：仅对单条直接执行本技能脚本的 Bash 命令临时注入，遇到 <code class="font-mono">&amp;&amp; env</code> 等探测命令将由安全门禁拦截并记审计。
        </div>
        <div class="flex shrink-0 items-center gap-2">
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50"
            :disabled="!dirty || saving"
            @click="hydrateRowsFromLayer"
          >
            重置修改
          </button>
          <button
            type="button"
            class="rounded-lg bg-primary px-4 py-1.5 text-xs font-bold text-white shadow-2xs hover:bg-primary-dark disabled:opacity-50"
            :disabled="saving"
            @click="handleSave"
          >
            {{ saving ? '保存中…' : (editLayer === 'global' ? '保存全局默认绑定' : '保存环境变量绑定') }}
          </button>
        </div>
      </div>
    </template>

    <!-- 复用平台共享的凭据定位规则编辑器（含实时试算）；z-index 高于技能详情抽屉 z-[9950] -->
    <SecretLocatorEditor
      v-model:open="locatorOpen"
      :rule="locatorInitialRule"
      :title="locatorTitle"
      :slot="locatorSlot"
      :arg-options="[]"
      consumer-type="skill"
      :show-value-path="true"
      :show-value-template="true"
      :allow-model-choice="false"
      :allow-fallback-fixed="false"
      :z-index="9992"
      @save="handleLocatorSaved"
    />
  </div>
</template>
