<template>
  <div class="space-y-3">
    <!-- 核心字段 -->
    <div>
      <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h4 class="text-[13px] font-semibold text-gray-800">字段映射对比</h4>
        <span class="text-[11px] text-gray-400">左侧为本平台字段，右侧选择目录属性</span>
      </div>

      <div class="overflow-hidden rounded-xl border border-gray-200">
        <div class="grid grid-cols-[minmax(0,1fr)_40px_minmax(0,1fr)] items-center gap-2 border-b border-gray-100 bg-gray-50 px-3 py-2">
          <div>
            <p class="text-[11.5px] font-semibold text-gray-700">本平台</p>
            <p class="text-[10.5px] text-gray-400">ai_agent_users · 平台用户表</p>
          </div>
          <div class="text-center text-[10.5px] text-gray-400">映射</div>
          <div>
            <p class="text-[11.5px] font-semibold text-gray-700">来源目录</p>
            <p class="text-[10.5px] text-gray-400">LDAP · AD</p>
          </div>
        </div>

        <div
          v-for="field in CORE_FIELDS"
          :key="field.path"
          class="grid grid-cols-[minmax(0,1fr)_40px_minmax(0,1fr)] items-center gap-2 border-b border-gray-50 px-3 py-2.5 last:border-b-0"
        >
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-1.5">
              <code class="rounded bg-primary/10 px-1.5 py-0.5 font-mono text-[11px] text-primary">{{ field.code }}</code>
              <span class="text-[12px] text-gray-700">{{ field.name }}</span>
              <span v-if="field.required" class="rounded bg-rose-50 px-1 py-0.5 text-[10px] font-semibold text-rose-600">必填</span>
            </div>
            <p class="mt-0.5 text-[10.5px] leading-relaxed text-gray-400">{{ field.hint }}</p>
          </div>
          <div class="text-center text-[10px] text-gray-300">→</div>
          <div class="min-w-0">
            <select
              :value="valueOf(field.path)"
              :disabled="disabled"
              class="w-full rounded-lg border border-gray-300 bg-white px-2 py-1 font-mono text-[11.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @change="setValue(field.path, ($event.target as HTMLSelectElement).value)"
            >
              <!-- 主键不允许「不映射」：空映射会让建号无从下手 -->
              <option v-if="!field.required" value="">— 不映射（留空）—</option>
              <option v-for="attr in attrOptions" :key="attr" :value="attr">
                {{ attr }}{{ sampleOf(attr) ? `　·　${sampleOf(attr)}` : '' }}
              </option>
            </select>
            <p class="mt-0.5 truncate text-[10.5px] text-emerald-600" :title="valueOf(field.path)">
              {{ valueOf(field.path) ? `AD · ${valueOf(field.path)}` : '未映射' }}
            </p>
          </div>
        </div>
      </div>
    </div>

    <!-- 读取目录属性 -->
    <div class="flex flex-wrap items-center gap-2">
      <button
        type="button"
        class="rounded-lg border border-primary/30 bg-white px-2.5 py-1 text-[11.5px] font-medium text-primary transition-colors hover:bg-primary/5 disabled:opacity-50"
        :disabled="probing || disabled"
        @click="probe"
      >
        {{ probing ? '读取中…' : '读取目录属性' }}
      </button>
      <span class="text-[11px] text-gray-400">
        用连接账号读一条样例用户，列出该目录真实存在的属性
        <template v-if="probedCount">（已读取 {{ probedCount }} 个）</template>
      </span>
      <span v-if="probeError" class="text-[11px] text-rose-600">{{ probeError }}</span>
    </div>

    <!-- 扩展字段：支持自由增删（与「同步第三方用户」一致） -->
    <div>
      <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 class="text-[13px] font-semibold text-gray-800">扩展字段映射</h4>
          <p class="text-[11px] text-gray-400">将目录属性聚合为 JSON，写入本平台 extra_data</p>
        </div>
        <button
          type="button"
          class="text-[11.5px] font-medium text-primary transition-colors hover:text-primary-dark disabled:opacity-50"
          :disabled="disabled"
          @click="addExtraRow"
        >
          + 添加映射
        </button>
      </div>

      <div class="overflow-hidden rounded-xl border border-dashed border-gray-300">
        <div class="grid grid-cols-[minmax(0,1fr)_40px_minmax(0,1fr)] items-center gap-2 border-b border-gray-100 bg-primary/5 px-3 py-2">
          <div>
            <p class="text-[11.5px] font-semibold text-gray-700">本平台</p>
            <p class="text-[10.5px] text-primary">extra_data · JSON 键名</p>
          </div>
          <div class="text-center text-[10.5px] text-gray-400">←</div>
          <div>
            <p class="text-[11.5px] font-semibold text-gray-700">来源目录</p>
            <p class="text-[10.5px] text-gray-400">LDAP · AD</p>
          </div>
        </div>

        <div
          v-if="extraRows.length === 0"
          class="px-3 py-6 text-center text-[11.5px] text-gray-400"
        >
          可选：添加目录属性映射，同步时写入用户扩展 JSON
        </div>

        <div
          v-for="(row, index) in extraRows"
          :key="row.uid"
          class="grid grid-cols-[minmax(0,1fr)_40px_minmax(0,1fr)_28px] items-start gap-2 border-b border-gray-50 px-3 py-2 last:border-b-0"
        >
          <div class="min-w-0">
            <input
              v-model="row.json_key"
              type="text"
              placeholder="JSON 键名，如 mobile"
              :disabled="disabled"
              class="w-full rounded-lg border border-gray-300 bg-white px-2 py-1 font-mono text-[11.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="emitExtra"
            />
            <p
              class="mt-0.5 truncate text-[10.5px]"
              :class="duplicateKeys.has((row.json_key || '').trim()) ? 'font-semibold text-rose-600' : 'text-gray-400'"
            >
              <template v-if="duplicateKeys.has((row.json_key || '').trim())">
                键名「{{ row.json_key }}」重复，只有最后一行会生效
              </template>
              <template v-else>写入 extra_data["{{ row.json_key || '...' }}"]</template>
            </p>
          </div>
          <div class="pt-1.5 text-center text-[10px] text-gray-300">←</div>
          <div class="min-w-0">
            <select
              :value="row.attr"
              :disabled="disabled"
              class="w-full rounded-lg border border-gray-300 bg-white px-2 py-1 font-mono text-[11.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @change="onExtraAttrChange(row, ($event.target as HTMLSelectElement).value)"
            >
              <option value="">— 不映射（留空）—</option>
              <option v-for="attr in attrOptions" :key="attr" :value="attr">
                {{ attr }}{{ sampleOf(attr) ? `　·　${sampleOf(attr)}` : '' }}
              </option>
            </select>
            <p class="mt-0.5 truncate text-[10.5px] text-emerald-600" :title="row.attr">
              {{ row.attr ? `AD · ${row.attr}` : '未映射' }}
            </p>
          </div>
          <button
            type="button"
            class="mt-1 rounded p-1 text-gray-300 transition-colors hover:bg-rose-50 hover:text-rose-500 disabled:opacity-40"
            :disabled="disabled"
            title="删除这一行映射"
            @click="removeExtraRow(index)"
          >
            ✕
          </button>
        </div>
      </div>

      <p class="mt-1.5 text-[11px] leading-relaxed text-gray-400">
        下拉里每项后面跟着样例用户的实际值 —— 一眼看出这个属性到底取到什么，不用保存后再登录验证。
        没点过「读取目录属性」时给的是常见 AD 属性清单，保证目录暂时连不上时也能配完。
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import axios from '../../utils/axios'

/**
 * 字段映射：平台字段 ← 目录属性。
 *
 * 只做「选属性」不做手填 —— 属性名拼错不会报错，只会一直取到空值，最难查。
 * 与「同步第三方用户」用的是同一套映射规则，只是数据源从数据库换成了目录服务。
 */
const props = defineProps<{
  modelValue: string
  disabled?: boolean
}>()
const emit = defineEmits<{ (e: 'update:modelValue', value: string): void }>()

const CORE_FIELDS = [
  { path: 'user_name', code: 'user_name', name: '用户名', required: true, hint: '映射主键：按登录名判断是新增还是更新；登录框输入的值也按这个属性检索' },
  { path: 'real_name', code: 'real_name', name: '真实姓名', required: false, hint: '本地已存在同名用户时更新；同步建号时用它作显示名' },
  { path: 'remark', code: 'remark', name: '备注', required: false, hint: '从 DN 解析出 OU 路径写入，如「LDAP Sync: 技术中心 / 研发部」' },
  { path: 'email', code: 'email', name: '邮箱', required: false, hint: '目录未提供或格式非法时保留用户现有邮箱' },
]

/**
 * 扩展字段是**自由增删**的（与「同步第三方用户」一致）：管理员想把 AD 的哪个属性
 * 塞进 extra_data 的哪个键，自己定了算。这里维护渲染用的行，写回时再聚合成 JSON。
 */
interface ExtraRow {
  /** 稳定 id：用 index 当 v-for key 时，删中间行/改已有键名会让 input 被原地 patch，光标跳到末尾 */
  uid: number
  json_key: string
  attr: string
}

let rowSeq = 0
const newRow = (json_key = '', attr = ''): ExtraRow => ({ uid: ++rowSeq, json_key, attr })

const extraRows = ref<ExtraRow[]>([])

/** 没读过目录时给一份常见 AD 属性，保证离线也能配完。 */
const BUILTIN_ATTRS = [
  'sAMAccountName', 'userPrincipalName', 'cn', 'displayName', 'name', 'mail',
  'telephoneNumber', 'mobile', 'title', 'department', 'employeeID',
  'distinguishedName', 'physicalDeliveryOfficeName', 'description', 'company',
  'objectGUID', 'whenCreated', 'lastLogonTimestamp',
]

const probed = ref<Record<string, string>>({})
const probing = ref(false)
const probeError = ref('')

const probedCount = computed(() => Object.keys(probed.value).length)
const attrOptions = computed(() =>
  [...new Set([...Object.keys(probed.value), ...BUILTIN_ATTRS])].sort((a, b) => a.localeCompare(b)),
)

function sampleOf(attr: string): string {
  const v = probed.value[attr]
  if (!v) return ''
  return String(v).length > 28 ? `${String(v).slice(0, 28)}…` : String(v)
}

function parse(raw: string): Record<string, any> {
  try {
    const data = JSON.parse(raw || '{}')
    return data && typeof data === 'object' && !Array.isArray(data) ? data : {}
  } catch {
    return {}
  }
}

function valueOf(path: string): string {
  const map = parse(props.modelValue)
  if (path.startsWith('extra_data.')) {
    return map.extra_data?.[path.slice('extra_data.'.length)] || ''
  }
  return map[path] || ''
}

function setValue(path: string, attr: string) {
  const map = parse(props.modelValue)
  if (path.startsWith('extra_data.')) {
    const key = path.slice('extra_data.'.length)
    const extra = { ...(map.extra_data || {}) }
    // 扩展字段：删掉键即「不映射」（后端对 extra_data 里的空值也会过滤）
    if (attr) extra[key] = attr
    else delete extra[key]
    map.extra_data = extra
  } else {
    // 核心字段：**保留空串**表示「显式不映射」。
    // 写成 delete 的话，后端解析时会当成「没配过」而回落到默认属性 ——
    // 管理员把「备注」关掉，同步反而继续写 LDAP Sync。
    map[path] = attr
  }
  emit('update:modelValue', JSON.stringify(map))
}

/** 重复的 JSON 键名：同样的 key 会后者覆盖前者，界面上却两行都在，保存后少一行。 */
const duplicateKeys = computed(() => {
  const seen = new Map<string, number>()
  for (const row of extraRows.value) {
    const key = (row.json_key || '').trim()
    if (!key) continue
    seen.set(key, (seen.get(key) || 0) + 1)
  }
  return new Set([...seen.entries()].filter(([, n]) => n > 1).map(([k]) => k))
})

/** 从当前 modelValue 里把 extra_data 读成行。 */
function loadExtraRows() {
  const extra = parse(props.modelValue).extra_data || {}
  extraRows.value = Object.entries(extra).map(([json_key, attr]) =>
    newRow(json_key, String(attr || '')),
  )
}

/**
 * 上一次由本组件发出的 modelValue。
 *
 * `watch(props.modelValue)` 会把行整个重建；如果 emit 出去的值又立刻触发它，
 * 「刚填了键名、还没选属性」的行（此时不会写进 JSON）就会被清空 ——
 * 表现为「点 + 添加映射，敲一个字母，整行消失」。
 */
let lastEmitted = ''

/** 把行聚合回 extra_data 并写回（空键名 / 未选属性的行不写入，但保留在界面上）。 */
function emitExtra() {
  const map = parse(props.modelValue)
  const extra: Record<string, string> = {}
  for (const row of extraRows.value) {
    const key = (row.json_key || '').trim()
    const attr = (row.attr || '').trim()
    if (key && attr) extra[key] = attr
  }
  if (Object.keys(extra).length) map.extra_data = extra
  else delete map.extra_data
  const next = JSON.stringify(map)
  lastEmitted = next
  emit('update:modelValue', next)
}

function addExtraRow() {
  extraRows.value.push(newRow())
}

function removeExtraRow(index: number) {
  extraRows.value.splice(index, 1)
  emitExtra()
}

/** 选了目录属性但键名还空着时，用属性名兜底（省一次手输）。 */
function onExtraAttrChange(row: ExtraRow, attr: string) {
  row.attr = attr
  if (!row.json_key.trim() && attr) row.json_key = attr
  emitExtra()
}

async function probe() {
  probing.value = true
  probeError.value = ''
  try {
    const res = await axios.post('/api/portal/auth/ldap/probe-attributes')
    probed.value = res.data?.data?.attributes || {}
    if (probedCount.value === 0) probeError.value = '该目录没有返回任何属性'
  } catch (e: any) {
    probeError.value =
      (typeof e?.response?.data?.detail === 'string' && e.response.data.detail) ||
      '读取目录属性失败，请检查连接配置'
  } finally {
    probing.value = false
  }
}

onMounted(() => {
  loadExtraRows()
  // 抽屉打开时静默读一次，让下拉直接带示例值（失败不影响手配）
  void probe()
})

// 父级回填配置（打开抽屉 / 保存后刷新）时，行要跟着重建
watch(
  () => props.modelValue,
  (next) => {
    // 自己发出的值不重建行：否则正在输入的那一行会被清掉
    if (next === lastEmitted) return
    loadExtraRows()
  },
)
</script>
