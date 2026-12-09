<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-[100] flex items-center justify-center bg-black/45 p-4"
      @click.self="emit('close')"
    >
      <div class="flex max-h-[88vh] w-full max-w-[780px] flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <!-- 头 -->
        <header class="flex items-start gap-3 border-b border-gray-100 px-5 py-4">
          <div class="min-w-0 flex-1">
            <h3 class="text-[15px] font-bold text-gray-900">用户过滤器向导</h3>
            <p class="mt-1 text-[11px] text-gray-400">
              基于<strong>当前已保存的连接配置</strong>探测目录；改完连接信息请先保存再打开向导
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-lg px-2 py-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
            @click="emit('close')"
          >
            ✕
          </button>
        </header>

        <div class="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
          <!-- 探测失败提示 -->
          <div
            v-if="probeError"
            class="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[11.5px] leading-relaxed text-rose-700"
          >
            探测目录失败：{{ probeError }}<br />
            <span class="text-rose-500">连不上目录时仍然可以手写过滤器，或先在参数页配好连接信息。</span>
          </div>

          <!-- ① 账号类型 -->
          <section>
            <StepHead :idx="1" title="账号类型" note="已从目录识别，通常不需要改" />
            <div
              v-if="probedClasses.length"
              class="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-[11.5px] leading-relaxed text-emerald-800"
            >
              在 <code class="font-mono">{{ baseDn || '根 DN' }}</code> 下探测到
              <strong>{{ probedCount }}</strong> 个人员对象，objectClass 为
              <code class="mx-0.5 rounded bg-white px-1 font-mono text-[11px]">{{ probedClasses.join(' / ') }}</code>
            </div>
            <p v-else-if="!probing" class="text-[11.5px] text-gray-400">
              未能识别账号类型（目录不可达或没有人员对象），下面默认按 OpenLDAP 人员处理。
            </p>
            <div class="mt-2">
              <select v-model="accountType" class="w-full rounded-lg border border-gray-300 px-2 py-1.5 text-[12.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20">
                <option value="inetOrgPerson">OpenLDAP 人员（objectClass=inetOrgPerson）</option>
                <option value="ad">AD 用户（objectClass=user + objectCategory=person）</option>
                <option value="person">通用 person</option>
              </select>
              <p class="mt-1 text-[11px] leading-relaxed text-gray-400">
                AD 场景会自动额外加上 <code class="font-mono">(objectCategory=person)</code> —— 少了它，计算机账户会被当成用户
              </p>
            </div>
          </section>

          <!-- ② 登录名属性 -->
          <section>
            <StepHead :idx="2" title="登录名比对属性" note="与字段映射里的 user_name 保持一致" />
            <select v-model="loginAttr" class="w-full rounded-lg border border-gray-300 px-2 py-1.5 font-mono text-[12px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20">
              <option v-for="attr in attrOptions" :key="attr" :value="attr">
                {{ attrOptionLabel(attr) }}
              </option>
            </select>
            <p v-if="!attrExists(loginAttr)" class="mt-1 text-[11px] font-semibold text-rose-600">
              当前选的 {{ loginAttr }} 在本目录不存在，取不到任何登录名 ——
              从带样例值的属性里挑一个（本目录通常是 uid）
            </p>
            <p class="mt-1 text-[11px] leading-relaxed text-gray-400">
              登录框输入的值会按这个属性检索。<strong class="text-gray-600">应用时会同步写入字段映射的
              <code class="font-mono">user_name</code></strong> —— 两处必须指向同一个属性，否则
              「按 uid 找得到人、按 sAMAccountName 取不出登录名」，列表会是空的。<br />
              AD 通常是 <code class="font-mono">sAMAccountName</code>，OpenLDAP 通常是
              <code class="font-mono">uid</code>（本目录探测到的属性里能直接选）。
            </p>
          </section>

          <!-- ③ 附加条件 -->
          <section>
            <StepHead :idx="3" title="限定可登录的人" note="可选；不加就是整个子树" />

            <div v-for="(cond, i) in conds" :key="i" class="mb-2 grid grid-cols-[minmax(0,1.1fr)_minmax(0,.9fr)_minmax(0,1.3fr)_26px] items-center gap-2">
              <select
                :value="cond.attr"
                class="w-full rounded-lg border border-gray-300 px-2 py-1.5 text-[11.5px] outline-none focus:border-primary"
                @change="setAttr(i, ($event.target as HTMLSelectElement).value)"
              >
                <option v-for="attr in attrOptions" :key="attr" :value="attr">
                  {{ attrOptionLabel(attr) }}
                </option>
              </select>
              <select
                :value="cond.op"
                class="w-full rounded-lg border border-gray-300 px-2 py-1.5 text-[11.5px] outline-none focus:border-primary"
                @change="setOp(i, ($event.target as HTMLSelectElement).value)"
              >
                <option v-for="op in OPS" :key="op.key" :value="op.key">{{ op.label }}</option>
              </select>
              <div class="min-w-0">
                <template v-if="needsValue(cond)">
                  <select
                    :value="cond.value"
                    :disabled="loadingValues[cond.attr]"
                    class="w-full rounded-lg border border-gray-300 px-2 py-1.5 text-[11.5px] outline-none focus:border-primary disabled:bg-gray-100"
                    @change="setValue(i, ($event.target as HTMLSelectElement).value)"
                  >
                    <option value="">{{ loadingValues[cond.attr] ? '读取取值中…' : '— 选择取值 —' }}</option>
                    <option v-for="v in valuesOf(cond.attr)" :key="v.value" :value="v.value">
                      {{ v.value }}（{{ v.count }}）
                    </option>
                  </select>
                </template>
                <span v-else class="text-[11px] text-gray-400">（不需要取值）</span>
                <p class="mt-0.5 text-[10.5px] text-gray-400">
                  <template v-if="needsValue(cond)">
                    {{ valuesOf(cond.attr).length ? `目录里 ${valuesOf(cond.attr).length} 个取值` : '该属性在本目录没有取值' }}
                  </template>
                </p>
              </div>
              <button
                type="button"
                class="rounded p-1 text-gray-300 transition-colors hover:bg-rose-50 hover:text-rose-500"
                title="删除这条条件"
                @click="delCond(i)"
              >
                ✕
              </button>
            </div>

            <p v-if="conds.length === 0" class="rounded-lg border border-dashed border-gray-300 bg-gray-50 px-3 py-2.5 text-[11.5px] text-gray-400">
              还没有附加条件 —— 目录里所有人员对象都能登录
            </p>

            <button
              type="button"
              class="mt-1 rounded-lg border border-dashed border-gray-300 px-2.5 py-1 text-[11.5px] font-semibold text-primary transition-colors hover:border-primary hover:bg-primary/5"
              @click="addCond"
            >
              + 添加条件
            </button>

            <div class="mt-2.5 rounded-lg border-l-[3px] border-amber-400 bg-amber-50 px-3 py-2">
              <p class="text-[11px] leading-relaxed text-amber-800">
                <strong>想按「部门 / 组织」限定，通常不该写在这里</strong> ——
                把上方的「用户与组织根 DN」改到那个 OU 上更准确（检索范围由根 DN 决定）。
              </p>
            </div>
          </section>

          <!-- ④ 排除停用 -->
          <section v-if="accountType === 'ad'">
            <StepHead :idx="4" title="排除已停用账号" />
            <label class="flex items-center gap-2 text-[12px]">
              <input v-model="excludeDisabled" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              在过滤器里直接排除停用账号
            </label>
            <p class="mt-1 text-[11px] leading-relaxed text-gray-400">
              平台登录时本来就会读 <code class="font-mono">userAccountControl</code> 拦住停用账号，
              这里加与不加效果相同，只是让范围更干净。
            </p>
          </section>

          <!-- ⑤ 生成结果 -->
          <section>
            <StepHead :idx="accountType === 'ad' ? 5 : 4" title="生成的过滤器" />
            <div class="overflow-hidden rounded-xl border border-gray-200">
              <div class="flex items-center gap-2 border-b border-gray-100 bg-gray-50 px-3 py-1.5 text-[11px] font-semibold text-gray-600">
                实时预览
                <span class="ml-auto rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] text-emerald-700">
                  语法有效
                </span>
              </div>
              <pre class="max-h-32 overflow-auto bg-slate-900 px-3 py-2.5 font-mono text-[11.5px] leading-relaxed text-slate-100">{{ generated }}</pre>
              <div class="flex flex-wrap items-center gap-2 border-t border-gray-100 px-3 py-2">
                <button
                  type="button"
                  class="rounded-lg border border-gray-300 bg-white px-2.5 py-1 text-[11.5px] font-medium text-gray-700 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
                  :disabled="counting || !!probeError"
                  @click="tryCount"
                >
                  {{ counting ? '试算中…' : '试算可登录人数' }}
                </button>
                <span class="text-[11.5px]" :class="countTextClass">{{ countText }}</span>
                <span v-if="countError" class="text-[11px] text-rose-600">{{ countError }}</span>
              </div>
            </div>
          </section>
        </div>

        <!-- 底 -->
        <footer class="flex flex-wrap items-center gap-2 border-t border-gray-100 bg-gray-50 px-5 py-3">
          <p class="flex-1 text-[11px] text-gray-400">
            应用后会写回过滤器的「高级模式」输入框 —— 想微调随时切过去手改。
          </p>
          <button type="button" class="rounded-lg border border-gray-200 bg-white px-4 py-1.5 text-xs text-gray-700 hover:bg-gray-50" @click="emit('close')">
            取消
          </button>
          <button
            type="button"
            class="rounded-lg bg-primary px-4 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-primary-dark"
            @click="apply"
          >
            应用到过滤器
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, h, ref, watch } from 'vue'
import axios from '../../utils/axios'

/**
 * 用户过滤器向导。
 *
 * 手写 LDAP filter 门槛太高（占位符、括号、AD 专有属性位都是坑）。这里改成
 * 「连上目录 → 探测真实属性与取值 → 勾选条件 → 自动生成」；
 * 手写输入仍保留在参数页，向导只是生成器，不锁死表达力。
 */
interface ValueItem {
  value: string
  count: number
}

interface Cond {
  attr: string
  op: string
  value: string
}

const props = defineProps<{
  visible: boolean
  /** 当前已保存的过滤器，用于反向还原条件 */
  current: string
  /** 字段映射里的 user_name 属性，作为「登录名比对属性」的默认值 */
  mappedLoginAttr?: string
}>()
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'apply', filter: string, loginAttr: string): void
}>()

const OPS = [
  { key: 'eq', label: '等于' },
  { key: 'ne', label: '不等于' },
  { key: 'contains', label: '包含' },
  { key: 'prefix', label: '开头是' },
  { key: 'exists', label: '存在（有值）' },
  { key: 'missing', label: '不存在（无值）' },
]

/** 探测到的属性池（探测失败时退回内置清单，保证向导可用） */
const BUILTIN_ATTRS = [
  'inetOrgPerson', 'organizationalPerson', 'person',
  'sAMAccountName', 'userPrincipalName', 'uid', 'cn', 'displayName', 'name', 'mail',
  'telephoneNumber', 'mobile', 'title', 'department', 'employeeID', 'company', 'ou',
  'memberOf', 'distinguishedName', 'description',
]

const accountType = ref<'inetOrgPerson' | 'ad' | 'person'>('inetOrgPerson')
const loginAttr = ref('uid')
const excludeDisabled = ref(false)
const conds = ref<Cond[]>([])

const probedClasses = ref<string[]>([])
const probedCount = ref(0)
const probedAttrs = ref<string[]>([])
/** 探测到的属性样例值：下拉里跟在属性名后面，让人一眼看出这个属性取到什么 */
const probedSample = ref<Record<string, string>>({})
const baseDn = ref('')

const probing = ref(false)
const probeError = ref('')
const counting = ref(false)
/** 试算错误单独存：与探测错误混用会把「试算失败」显示成「探测目录失败」 */
const countError = ref('')
const countResult = ref<{ count: number; truncated?: boolean } | null>(null)

/** 按属性缓存的取值列表：同一次会话内切换条件不重复拉 */
const valueCache = ref<Record<string, ValueItem[]>>({})
const loadingValues = ref<Record<string, boolean>>({})

/**
 * 属性候选：**探测到的真实属性 + 内置兜底**。
 *
 * 兜底是为了「目录暂时连不上也能配完」，代价是下拉里会混进本目录不存在的属性
 * （如 OpenLDAP 上的 sAMAccountName）。所以排序把存在的放前面，
 * 并把不存在的显式标注出来 —— 让人一眼知道该选哪个。
 */
const attrOptions = computed(() => {
  const pool = new Set<string>([...probedAttrs.value, ...BUILTIN_ATTRS])
  pool.add(loginAttr.value)
  const hasProbe = probedAttrs.value.length > 0
  return [...pool].sort((a, b) => {
    if (hasProbe) {
      const ea = probedAttrs.value.includes(a) ? 0 : 1
      const eb = probedAttrs.value.includes(b) ? 0 : 1
      if (ea !== eb) return ea - eb
    }
    return a.localeCompare(b)
  })
})

const valuesOf = (attr: string): ValueItem[] => valueCache.value[attr] || []

/** 属性在本目录的样例值；探测过但该属性为空时返回空串 */
const sampleOf = (attr: string): string => probedSample.value[attr] || ''
/** 属性是否在本目录真实存在（探测结果里有它） */
const attrExists = (attr: string): boolean =>
  probedAttrs.value.length === 0 || probedAttrs.value.includes(attr)

/** 下拉项文案：属性名 + 样例值（与「字段映射」那边同一套呈现） */
const attrOptionLabel = (attr: string): string => {
  const sampleText = sampleOf(attr)
  if (sampleText) return `${attr}　·　${sampleText}`
  if (!attrExists(attr)) return `${attr}（本目录无此属性）`
  return attr
}
const needsValue = (cond: Cond) => !['exists', 'missing'].includes(cond.op)

const escapeValue = (v: string) => String(v || '').replace(/([\\*()\u0000])/g, '\\$1')

function opFragment(cond: Cond): string {
  const attr = cond.attr
  const val = cond.value
  switch (cond.op) {
    case 'ne':
      return `(!(${attr}=${escapeValue(val)}))`
    case 'contains':
      return `(${attr}=*${escapeValue(val)}*)`
    case 'prefix':
      return `(${attr}=${escapeValue(val)}*)`
    case 'exists':
      return `(${attr}=*)`
    case 'missing':
      return `(!(${attr}=*))`
    default:
      return `(${attr}=${escapeValue(val)})`
  }
}

const generated = computed(() => {
  const parts: string[] = [`(${loginAttr.value}={login})`]
  if (accountType.value === 'ad') {
    parts.push('(objectClass=user)', '(objectCategory=person)')
    if (excludeDisabled.value) parts.push('(!(userAccountControl:1.2.840.113556.1.4.803:=2))')
  } else {
    parts.push(`(objectClass=${accountType.value})`)
  }
  for (const cond of conds.value) {
    if (needsValue(cond) && !cond.value) continue
    parts.push(opFragment(cond))
  }
  return parts.length === 1 ? parts[0]! : `(&${parts.join('')})`
})

const countText = computed(() => {
  if (counting.value) return '试算中…'
  if (!countResult.value) return '尚未试算'
  const n = countResult.value.count
  return countResult.value.truncated ? `至少 ${n} 人（已达扫描上限）` : `当前条件下 ${n} 人能登录`
})
const countTextClass = computed(() =>
  countResult.value ? 'font-semibold text-emerald-600' : 'text-gray-400',
)

function addCond() {
  conds.value.push({ attr: 'mail', op: 'exists', value: '' })
}
function delCond(i: number) {
  conds.value.splice(i, 1)
  countResult.value = null
}
function setAttr(i: number, attr: string) {
  const cond = conds.value[i]
  if (!cond) return
  cond.attr = attr
  cond.value = ''
  countResult.value = null
  void ensureValues(attr)
}
function setOp(i: number, op: string) {
  const cond = conds.value[i]
  if (!cond) return
  cond.op = op
  countResult.value = null
  if (needsValue(cond)) void ensureValues(cond.attr)
}
function setValue(i: number, value: string) {
  const cond = conds.value[i]
  if (!cond) return
  cond.value = value
  countResult.value = null
}

async function ensureValues(attr: string) {
  if (!attr || valueCache.value[attr] || loadingValues.value[attr]) return
  loadingValues.value[attr] = true
  try {
    const res = await axios.post('/api/portal/auth/ldap/attribute-values', { attr, limit: 200 })
    valueCache.value[attr] = res.data?.data?.values || []
  } catch {
    valueCache.value[attr] = []
  } finally {
    loadingValues.value[attr] = false
  }
}

async function probeDirectory() {
  probing.value = true
  probeError.value = ''
  try {
    const res = await axios.post('/api/portal/auth/ldap/probe-attributes')
    const data = res.data?.data || {}
    const attrs: Record<string, any> = data.attributes || {}
    probedAttrs.value = Object.keys(attrs)
    const sample: Record<string, string> = {}
    for (const [name, value] of Object.entries(attrs)) {
      const text = Array.isArray(value) ? String(value[0] ?? '') : String(value ?? '')
      if (text) sample[name] = text.length > 24 ? `${text.slice(0, 24)}…` : text
    }
    probedSample.value = sample
    baseDn.value = data.base_dn || ''
    const oc = attrs['objectClass']
    const list = Array.isArray(oc) ? oc : oc ? [oc] : []
    const personLike = list
      .map(String)
      .filter((c) => /person|user|account/i.test(c))
    probedClasses.value = personLike.length ? [list[list.length - 1] || personLike[0]] : []
    probedCount.value = Number(data.user_count || 0)
  } catch (e: any) {
    probeError.value =
      (typeof e?.response?.data?.detail === 'string' && e.response.data.detail) ||
      '无法连接目录，请检查连接配置'
  } finally {
    probing.value = false
  }
}

async function tryCount() {
  counting.value = true
  countResult.value = null
  countError.value = ''
  try {
    const res = await axios.post('/api/portal/auth/ldap/count-users', { filter: generated.value })
    countResult.value = res.data?.data || null
  } catch (e: any) {
    countError.value =
      (typeof e?.response?.data?.detail === 'string' && e.response.data.detail) ||
      '试算失败'
  } finally {
    counting.value = false
  }
}

function apply() {
  // 连同「登录名比对属性」一起带出去：过滤器里的 {login} 条件与字段映射的
  // user_name 必须指向同一个目录属性，否则会出现「过滤器用 uid 找得到人、
  // 映射用 sAMAccountName 取不出登录名」这种一头通一头不通的状态。
  emit('apply', generated.value, loginAttr.value)
}

/**
 * 反向解析已有过滤器，尽量还原成条件。
 *
 * 只认 `(&...)` 平铺形式；嵌套 OR、NOT 组等解不出来的直接放弃（向导里从空白开始），
 * 用户在高级模式里手改 —— 不猜比猜错好。
 */
function parseExisting(raw: string) {
  const text = (raw || '').trim()
  if (!text) return
  const inner = text.startsWith('(&') && text.endsWith(')') ? text.slice(2, -1) : text

  // 顶层切分：按括号配对切成 (xxx) 片段
  const parts: string[] = []
  let depth = 0
  let start = -1
  for (let i = 0; i < inner.length; i += 1) {
    const ch = inner[i]
    if (ch === '(') {
      if (depth === 0) start = i
      depth += 1
    } else if (ch === ')') {
      depth -= 1
      if (depth === 0 && start >= 0) {
        parts.push(inner.slice(start, i + 1))
        start = -1
      }
    }
  }
  if (parts.length === 0) return

  const restored: Cond[] = []
  for (const part of parts) {
    if (part.startsWith('(!')) return // 含否定组，放弃反向解析
    const m = /^\(([A-Za-z][\w-]*)=(.+)\)$/.exec(part)
    if (!m) continue
    const [, attr, value] = m
    if (!attr || value === undefined) continue

    // LDAP 属性名大小写不敏感：`objectclass` 与 `objectClass` 是同一个。
    // 之前按精确大小写比较，小写那条会被当成普通附加条件 → 生成的过滤器里
    // 出现两条 objectClass（一条自动加的、一条还原出来的）。
    const lower = attr.toLowerCase()
    if (value === '{login}') {
      loginAttr.value = attr
      continue
    }
    if (lower === 'objectclass') {
      const oc = value.toLowerCase()
      if (oc === 'user') accountType.value = 'ad'
      else if (oc === 'inetorgperson') accountType.value = 'inetOrgPerson'
      else if (oc === 'person') accountType.value = 'person'
      continue
    }
    if (lower === 'objectcategory') continue
    if (lower === 'useraccountcontrol') {
      excludeDisabled.value = true
      continue
    }
    if (value === '*') {
      restored.push({ attr, op: 'exists', value: '' })
      continue
    }
    const contains = /^\*(.+)\*$/.exec(value)
    if (contains?.[1]) {
      restored.push({ attr, op: 'contains', value: contains[1] })
      continue
    }
    const prefix = /^(.+)\*$/.exec(value)
    if (prefix?.[1]) {
      restored.push({ attr, op: 'prefix', value: prefix[1] })
      continue
    }
    restored.push({ attr, op: 'eq', value })
  }
  if (restored.length) conds.value = restored
}

watch(
  () => props.visible,
  (open) => {
    if (!open) return
    conds.value = []
    countResult.value = null
    probeError.value = ''
    countError.value = ''
    loginAttr.value = props.mappedLoginAttr || 'uid'
    parseExisting(props.current)
    void probeDirectory()
    for (const cond of conds.value) {
      if (needsValue(cond)) void ensureValues(cond.attr)
    }
  },
)

/** 步骤小标题（模板里用，避免重复 class） */
const StepHead = (props2: any) =>
  h('div', { class: 'mb-2 flex flex-wrap items-center gap-2' }, [
    h(
      'span',
      {
        class:
          'inline-flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full bg-primary text-[10.5px] font-bold text-white',
      },
      String(props2.idx),
    ),
    h('span', { class: 'text-[12.5px] font-bold text-gray-800' }, props2.title || ''),
    props2.note ? h('span', { class: 'text-[11px] text-gray-400' }, props2.note) : null,
  ])
</script>
