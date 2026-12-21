<script setup lang="ts">
/**
 * Skill 环境变量可视化绑定面板。
 *
 * 定位：
 * 让用户在 Skill 详情抽屉内像 MCP / API 工具一样可视化配置「环境变量 -> 凭据/字段」，
 * 零改脚本源码即可在 Bash 单命令作用域下自动注入并实时脱敏。
 *
 * 两层绑定模型：
 * - 平台技能：管理员可切换编辑「平台全局默认（仅系统级凭据）」与「我的个人覆盖」；
 *   普通员工在自己视角编辑「我的个人覆盖」，未覆盖的变量自动沿用管理员设置的全局默认。
 * - 个人技能：仅本人绑定。
 */
import { computed, onMounted, ref, watch } from 'vue'
import axios from '../../utils/axios'
import { useToast } from '../../composables/useToast'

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
  secret_id: string
  value_path: string
  is_global: boolean
  secret: SecretMeta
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
  secret_id: string
  value_path: string
  source_hint: string
  inherited_from_global?: boolean
  /** 若该行原本绑定的凭据后来被停用/过期/删除，保留服务端返回的元信息用于下拉回显与提示 */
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
/** 编辑层级：personal（我的个人覆盖）| global（平台全局默认，仅管理员可见） */
const editLayer = ref<'personal' | 'global'>('personal')
const rows = ref<EditableRow[]>([])
const dirty = ref(false)

let requestSeq = 0
let rowSeed = 0

const nextUid = () => `env-row-${++rowSeed}`

const ENV_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,119}$/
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
  // 个人层视角下，全局已有效托管的变量无需重复标成「未导入」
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
  let matched = tokens.length
    ? candidates.find((s) => {
        const hay = `${s.secret_key} ${s.name}`.toLowerCase()
        return tokens.some((tok) => hay.includes(tok))
      })
    : undefined
  if (!matched) return { secretId: '', fieldPath: '' }

  let fieldPath = ''
  if (matched.value_format === 'json' && matched.fields.length) {
    const lowerVar = varName.toLowerCase()
    const fieldHit = matched.fields.find((f) => lowerVar.endsWith(`_${f.toLowerCase()}`) || lowerVar === f.toLowerCase())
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

  rows.value = sourceList.map((item) => ({
    uid: nextUid(),
    var_name: item.var_name,
    secret_id: item.secret_id,
    value_path: item.value_path || '',
    source_hint: hintMap.get(item.var_name) || '已保存绑定',
    bound_secret_meta: item.secret ?? null,
  }))
  dirty.value = false
  applyPendingImportVar()
}

function applyPendingImportVar() {
  const target = (props.pendingImportVar || '').trim()
  if (!target) return
  const exists = rows.value.some((r) => r.var_name.trim() === target)
  if (!exists) {
    const rec = suggestSecretForVar(target)
    const hint = detectedVars.value.find((d) => d.var_name === target)
    rows.value.push({
      uid: nextUid(),
      var_name: target,
      secret_id: rec.secretId,
      value_path: rec.fieldPath,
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
      data.value = null
      rows.value = []
      detectedVars.value = []
      errorMsg.value = ''
      editLayer.value = 'personal'
      dirty.value = false
    }
    if (next) void loadAll()
  },
)

watch(
  () => props.pendingImportVar,
  (val) => {
    if (val && data.value) {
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
  if (editLayer.value === layer) return
  if (dirty.value) {
    showToast('当前层级有未保存的修改，请先点击保存或重置后再切换层级', 'warning')
    return
  }
  editLayer.value = layer
  hydrateRowsFromLayer()
}

function addEmptyRow() {
  rows.value.push({
    uid: nextUid(),
    var_name: '',
    secret_id: '',
    value_path: '',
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
      secret_id: rec.secretId,
      value_path: rec.fieldPath,
      source_hint: `${item.file}:${item.line}`,
    })
  }
  dirty.value = true
  showToast(`已导入 ${list.length} 个脚本环境变量`, 'success')
}

function overrideGlobalVar(globalItem: BindingRecord) {
  if (editLayer.value !== 'personal') {
    editLayer.value = 'personal'
    hydrateRowsFromLayer()
  }
  if (rows.value.some((r) => r.var_name === globalItem.var_name)) {
    showToast(`${globalItem.var_name} 已在你的个人覆盖列表中`, 'info')
    return
  }
  rows.value.push({
    uid: nextUid(),
    var_name: globalItem.var_name,
    secret_id: '',
    value_path: '',
    source_hint: '覆盖平台全局默认',
  })
  dirty.value = true
}

function removeRow(uid: string) {
  rows.value = rows.value.filter((r) => r.uid !== uid)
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

function validateRow(row: EditableRow): string {
  const name = row.var_name.trim()
  if (!name) return '请输入环境变量名'
  if (!ENV_NAME_RE.test(name)) return '仅允许字母/数字/下划线且不以数字开头'
  if (FORBIDDEN_VARS.has(name.toUpperCase())) return '禁止覆盖系统保留变量'
  if (!row.secret_id) return '未选凭据（保存时将忽略/解绑）'
  const sec = secretById.value[row.secret_id]
  if (!sec) {
    if (row.bound_secret_meta?.is_inactive) return '凭据已停用或已过期，请更换'
    if (row.bound_secret_meta?.status === 'unauthorized') return '凭据未获授权，请更换'
    return '所选凭据不可用'
  }
  if (!sec.script_allowed) return '未开启「脚本可用」场景'
  if (sec.value_format === 'json' && !row.value_path) return '请选择 JSON 字段'
  return ''
}

function isRowReady(row: EditableRow): boolean {
  return validateRow(row) === ''
}

async function handleSave() {
  if (!props.bindingsEndpoint || saving.value) return
  const seen = new Set<string>()
  const payloadItems: Array<{ var_name: string; secret_id: string; value_path: string }> = []

  for (const row of rows.value) {
    const name = row.var_name.trim()
    if (!name && !row.secret_id) continue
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
    if (!row.secret_id) {
      continue
    }
    const sec = secretById.value[row.secret_id]
    if (sec && sec.value_format === 'json' && !row.value_path) {
      showToast(`「${name}」绑定了结构化凭据，请选择要提取的 JSON 字段`, 'error')
      return
    }
    payloadItems.push({
      var_name: name,
      secret_id: row.secret_id,
      value_path: row.value_path || '',
    })
  }

  saving.value = true
  try {
    const res = await axios.put(props.bindingsEndpoint, {
      is_global: editLayer.value === 'global',
      items: payloadItems,
    })
    const nextData: SkillEnvBindingsResponse = res.data?.data ?? res.data
    data.value = nextData
    hydrateRowsFromLayer()
    const effCount = nextData.effective_bindings?.length ?? 0
    emit('saved', effCount)
    showToast(
      editLayer.value === 'global'
        ? '已保存平台全局默认环境变量绑定'
        : '已保存我的环境变量绑定，Bash 执行该技能脚本时将按作用域自动注入',
      'success',
    )
  } catch (err: any) {
    showToast(err?.response?.data?.detail || err?.message || '保存绑定失败', 'error')
  } finally {
    saving.value = false
  }
}

defineExpose({
  loadAll,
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
            单命令子进程作用域注入
          </span>
          <span
            v-if="data"
            class="rounded-full border border-gray-200 bg-gray-50 px-2 py-0.5 font-mono text-[10px] text-gray-500"
          >
            {{ data.consumer_id }}
          </span>
        </div>
        <p class="mt-0.5 text-[11px] text-gray-500">
          零改源码托管脚本里的 <code class="font-mono">os.environ</code> / <code class="font-mono">$VAR</code>：仅在 Bash 直接执行本技能脚本时临时注入，执行完即销毁并全程脱敏，不写入容器全局 env。
        </p>
      </div>

      <div class="flex shrink-0 items-center gap-2">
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
        <strong>运行时前置开关提醒：</strong>
        <template v-if="!data.policy.platform_allow_script">
          平台策略「允许脚本读取凭据」当前关闭，请管理员在「系统配置 → 凭证策略」中开启；
        </template>
        <template v-if="!data.policy.user_allow_script">
          你的个人偏好「允许脚本读取我的凭据」当前关闭，请在「个人凭据中心 → 注入策略」中开启后，运行时才会自动注入。
        </template>
      </div>

      <!-- 平台技能两层切换（仅管理员可切全局默认） -->
      <div
        v-if="data.scope === 'global'"
        class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-200 bg-white px-4 py-2.5"
      >
        <div class="text-xs text-gray-600">
          <template v-if="editLayer === 'global'">
            <strong class="text-gray-900">平台全局默认层：</strong>仅可绑定系统级凭据，全员使用该技能时默认沿用；员工仍可单独配置个人覆盖。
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
          ），可一键导入映射表后选择对应凭据。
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
              rows.some((r) => r.var_name === g.var_name && r.secret_id)
                ? 'border-gray-200 bg-gray-50 text-gray-400 line-through'
                : g.ready
                  ? 'border-emerald-200 bg-emerald-50/50 text-gray-700'
                  : 'border-amber-200 bg-amber-50/60 text-amber-800'
            "
          >
            <code class="font-mono font-bold">{{ g.var_name }}</code>
            <span class="text-[11px]">→ {{ g.secret.secret_key || g.secret.name }}{{ g.value_path ? `.${g.value_path}` : '' }}</span>
            <button
              v-if="!rows.some((r) => r.var_name === g.var_name)"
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
            点击上方「一键导入」或「+ 新增变量」，即可为该技能的脚本绑定凭据中心里的凭证或配置变量。
          </p>
        </div>

        <table v-else class="min-w-full divide-y divide-gray-200 text-left text-xs">
          <thead class="bg-gray-50 text-[11px] font-semibold text-gray-500">
            <tr>
              <th class="px-3 py-2.5">环境变量名</th>
              <th class="px-3 py-2.5">来源</th>
              <th class="px-3 py-2.5">绑定凭据（仅展示已授权）</th>
              <th class="px-3 py-2.5">结构化字段（JSON）</th>
              <th class="px-3 py-2.5">状态校验</th>
              <th class="px-3 py-2.5 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-gray-100">
            <tr v-for="row in rows" :key="row.uid" class="hover:bg-gray-50/50">
              <td class="px-3 py-2.5 align-middle">
                <input
                  v-model="row.var_name"
                  type="text"
                  placeholder="如 JIRA_API_TOKEN"
                  class="w-44 rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 font-mono text-xs text-gray-900 outline-none focus:border-primary"
                  @input="dirty = true"
                />
              </td>
              <td class="whitespace-nowrap px-3 py-2.5 align-middle">
                <span class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[10px] text-gray-600">
                  {{ row.source_hint }}
                </span>
                <span
                  v-if="editLayer === 'personal' && globalByVar[row.var_name]"
                  class="ml-1 rounded bg-purple-50 px-1.5 py-0.5 text-[10px] font-semibold text-purple-700"
                >
                  覆盖全局
                </span>
              </td>
              <td class="px-3 py-2.5 align-middle">
                <select
                  :value="row.secret_id"
                  class="w-60 rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 text-xs text-gray-800 outline-none focus:border-primary"
                  @change="onSecretChange(row, ($event.target as HTMLSelectElement).value)"
                >
                  <option value="">— 未绑定（保存时移除） —</option>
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
              </td>
              <td class="px-3 py-2.5 align-middle">
                <select
                  v-if="row.secret_id && secretById[row.secret_id]?.value_format === 'json'"
                  v-model="row.value_path"
                  class="w-40 rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 font-mono text-xs text-gray-800 outline-none focus:border-primary"
                  @change="dirty = true"
                >
                  <option value="">— 选择字段 —</option>
                  <option
                    v-for="fld in secretById[row.secret_id]?.fields || []"
                    :key="fld"
                    :value="fld"
                  >
                    .{{ fld }}
                  </option>
                </select>
                <span v-else class="text-[11px] text-gray-400">单值（整段注入）</span>
              </td>
              <td class="whitespace-nowrap px-3 py-2.5 align-middle">
                <span
                  v-if="isRowReady(row)"
                  class="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700"
                >
                  ✓ 可自动注入
                </span>
                <span
                  v-else
                  class="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700"
                >
                  {{ validateRow(row) }}
                </span>
              </td>
              <td class="whitespace-nowrap px-3 py-2.5 text-right align-middle">
                <button
                  type="button"
                  class="rounded px-2 py-1 text-[11px] font-semibold text-red-600 hover:bg-red-50"
                  @click="removeRow(row.uid)"
                >
                  移除
                </button>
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
  </div>
</template>
