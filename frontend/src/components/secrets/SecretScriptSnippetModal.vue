<script setup lang="ts">
/**
 * 凭据脚本取用代码生成弹窗（个人凭据中心与系统凭据管理页共用）。
 *
 * 解决的问题：写 Skill 里的 `.py` / `.sh` 脚本时，需要手动查多条 `secret_key`、
 * 写 `nanzi-credential get` 样板代码、对结构化凭据拆 JSON 字段。现在勾选后一键生成
 * 可直接复制的代码，并在复制前自动提示「未开脚本可用 / 开关未开 / 已停用」等避坑项。
 *
 * 字段拉取口径：
 * - 个人页（`mode === 'user'`）走 `GET /api/portal/secrets/{id}/fields`；
 * - 管理页（`mode === 'admin'`）走 `GET /api/portal/secrets/admin/{id}/structure`
 *   （管理员未必被授权给每条系统凭据，走 `/fields` 会 404）。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import axios from '@/utils/axios'
import { copyToClipboard } from '@/utils/clipboard'
import {
  buildDefaultEntryConfigs,
  collectSnippetWarnings,
  extractFieldPathsFromResponse,
  generateScriptSnippet,
  isScriptAllowedForSecret,
  isSecretInactive,
  type BashJsonParser,
  type JsonUnpackMode,
  type PythonSnippetStyle,
  type ScriptSnippetLang,
  type ScriptSnippetSecret,
  type SecretSnippetEntryConfig,
} from '@/utils/secretScriptSnippet'

const props = withDefaults(
  defineProps<{
    show: boolean
    secrets: ScriptSnippetSecret[]
    initialLang?: ScriptSnippetLang
    /** 决定结构化凭据字段清单走个人接口还是管理员结构接口 */
    mode?: 'user' | 'admin'
    /** 平台策略是否开启脚本读取（未知传 null） */
    platformAllowScript?: boolean | null
    /** 个人偏好是否开启脚本读取（未知/管理页传 null） */
    userAllowScript?: boolean | null
  }>(),
  {
    initialLang: 'python',
    mode: 'user',
    platformAllowScript: null,
    userAllowScript: null,
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'remove', secretId: string): void
  (e: 'copied', lang: ScriptSnippetLang): void
}>()

const lang = ref<ScriptSnippetLang>('python')
const pythonStyle = ref<PythonSnippetStyle>('helper')
const pythonIncludeUsage = ref(true)
const bashJsonParser = ref<BashJsonParser>('python3')

const fieldsBySecretId = ref<Record<string, string[]>>({})
const fieldsLoading = ref<Record<string, boolean>>({})
const configs = ref<Record<string, SecretSnippetEntryConfig>>({})
const copiedHint = ref(false)
const copyError = ref('')
/** 记录本轮已尝试拉取过字段的结构化凭据 ID（含空对象与失败项），避免移除其它条目时重复刷请求 */
const fetchedFieldIds = new Set<string>()

let loadSeq = 0
let copyTimer: number | null = null

async function loadFieldsForStructured(list: ScriptSnippetSecret[], force = false) {
  const seq = ++loadSeq
  // 每轮开始先清掉旧 loading 态，防止上轮被抢占的条目永久卡在「读取字段中…」
  fieldsLoading.value = {}
  const structured = list.filter((item) => item.value_format === 'json')
  if (!structured.length) return

  await Promise.all(
    structured.map(async (item) => {
      if (!force && fetchedFieldIds.has(item.id)) {
        return
      }
      fieldsLoading.value = { ...fieldsLoading.value, [item.id]: true }
      try {
        const url =
          props.mode === 'admin'
            ? `/api/portal/secrets/admin/${encodeURIComponent(item.id)}/structure`
            : `/api/portal/secrets/${encodeURIComponent(item.id)}/fields`
        const res = await axios.get(url)
        if (seq !== loadSeq) return
        const paths = extractFieldPathsFromResponse(res.data?.data)
        fieldsBySecretId.value = { ...fieldsBySecretId.value, [item.id]: paths }
        // 成功拿到字段后才记「这一轮已拉过」；失败或已被新一轮作废的请求不能留下假缓存，
        // 否则下次触发 needsFetch 会跳过它，字段选择器永久空白。
        fetchedFieldIds.add(item.id)
        const existing = configs.value[item.id]
        if (existing && paths.length > 0 && existing.pickedFields.length === 0) {
          configs.value = {
            ...configs.value,
            [item.id]: {
              ...existing,
              unpackMode: 'fields',
              pickedFields: [...paths],
            },
          }
        }
      } catch {
        // 读不到字段清单时退回「整份 JSON」，不写入空数组锁死下次重试
        if (seq !== loadSeq) return
      } finally {
        if (seq === loadSeq) {
          fieldsLoading.value = { ...fieldsLoading.value, [item.id]: false }
        }
      }
    }),
  )
}

function syncConfigs(list: ScriptSnippetSecret[]) {
  const defaults = buildDefaultEntryConfigs(list, fieldsBySecretId.value)
  const next: Record<string, SecretSnippetEntryConfig> = {}
  for (const item of list) {
    const resolved = configs.value[item.id] ?? defaults[item.id]
    if (resolved) next[item.id] = resolved
  }
  configs.value = next
}

function onGlobalKeydown(event: KeyboardEvent) {
  if (!props.show || event.isComposing || event.keyCode === 229) return
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close')
  }
}

// 合并监听 show 与 secrets 列表变化：避免同一 tick 里「打开弹窗 + 切换已选列表」
// 触发两次并发网络请求（把第一批在途请求作废）。
watch(
  () => [props.show, props.secrets.map((s) => s.id).join(',')] as const,
  ([open], prev) => {
    const wasOpen = prev?.[0] ?? false
    if (!open) {
      if (wasOpen) {
        // 关闭时使在途请求失效并清空 loading、定时器，同时卸掉 Esc 监听
        loadSeq += 1
        fieldsLoading.value = {}
        copyError.value = ''
        copiedHint.value = false
        if (copyTimer !== null) {
          window.clearTimeout(copyTimer)
          copyTimer = null
        }
        window.removeEventListener('keydown', onGlobalKeydown)
      }
      return
    }
    if (props.secrets.length === 0) {
      emit('close')
      return
    }
    if (!wasOpen) {
      window.addEventListener('keydown', onGlobalKeydown)
      lang.value = props.initialLang || 'python'
      copiedHint.value = false
      copyError.value = ''
      // 每次重新打开都刷新结构化字段，避免凭据轮换后仍显示旧字段或上次失败被缓存
      fetchedFieldIds.clear()
      fieldsBySecretId.value = {}
      configs.value = buildDefaultEntryConfigs(props.secrets, {})
      void loadFieldsForStructured(props.secrets, true)
      return
    }
    // 弹窗打开状态下移除或调整了凭据：保留已有自定义配置，只为新出现的条目补拉字段
    syncConfigs(props.secrets)
    const needsFetch = props.secrets.some(
      (s) => s.value_format === 'json' && !fetchedFieldIds.has(s.id),
    )
    if (needsFetch) {
      void loadFieldsForStructured(props.secrets, false)
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  loadSeq += 1
  window.removeEventListener('keydown', onGlobalKeydown)
  if (copyTimer !== null) window.clearTimeout(copyTimer)
})

const warnings = computed(() =>
  collectSnippetWarnings(props.secrets, {
    platformAllowScript: props.platformAllowScript,
    userAllowScript: props.userAllowScript,
  }),
)

const hasStructured = computed(() => props.secrets.some((s) => s.value_format === 'json'))

const generatedCode = computed(() =>
  generateScriptSnippet(props.secrets, configs.value, {
    lang: lang.value,
    pythonStyle: pythonStyle.value,
    pythonIncludeUsage: pythonIncludeUsage.value,
    bashJsonParser: bashJsonParser.value,
  }),
)

const codeCaption = computed(() =>
  lang.value === 'python'
    ? 'fetch_credentials.py · Python 3 标准库（零第三方依赖）'
    : 'fetch_credentials.sh · Bash（set -euo pipefail 安全模式）',
)

function updateVarName(secretId: string, raw: string) {
  const cur = configs.value[secretId]
  if (!cur) return
  // 输入过程保留用户原样文本（允许清空重输、允许键入下划线），生成代码时再统一清洗兜底
  configs.value = {
    ...configs.value,
    [secretId]: {
      ...cur,
      varName: raw.slice(0, 64),
    },
  }
}

function updateUnpackMode(secretId: string, mode: JsonUnpackMode) {
  const cur = configs.value[secretId]
  if (!cur) return
  configs.value = {
    ...configs.value,
    [secretId]: {
      ...cur,
      unpackMode: mode,
    },
  }
}

function toggleField(secretId: string, fieldName: string, checked: boolean) {
  const cur = configs.value[secretId]
  if (!cur) return
  const nextFields = checked
    ? [...new Set([...cur.pickedFields, fieldName])]
    : cur.pickedFields.filter((f) => f !== fieldName)
  configs.value = {
    ...configs.value,
    [secretId]: {
      ...cur,
      pickedFields: nextFields,
    },
  }
}

async function copyCode() {
  if (!props.secrets.length) return
  copyError.value = ''
  const ok = await copyToClipboard(generatedCode.value)
  if (!ok) {
    copyError.value = '自动复制失败（当前环境剪贴板受限），请手动选中上方代码复制'
    return
  }
  copiedHint.value = true
  emit('copied', lang.value)
  if (copyTimer !== null) window.clearTimeout(copyTimer)
  copyTimer = window.setTimeout(() => {
    copiedHint.value = false
    copyTimer = null
  }, 2000)
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="show"
      class="fixed inset-0 z-[120] flex items-center justify-center bg-black/50 p-4 backdrop-blur-[1px]"
      @click.self="emit('close')"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="生成脚本获取凭据示例代码"
        class="flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl"
      >
        <!-- 头部 -->
        <div class="flex shrink-0 items-start justify-between gap-3 border-b border-gray-100 px-5 py-3.5">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="text-base font-semibold text-gray-900">生成脚本获取凭据代码</h3>
              <span class="rounded-md bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary-dark">
                已选 {{ secrets.length }} 条
              </span>
            </div>
            <p class="mt-0.5 text-xs text-gray-500">
              通过会话沙箱内的 <code class="rounded bg-gray-100 px-1 font-mono text-[11px]">nanzi-credential get</code> 动态取用，复制进脚本的源码不含任何明文密钥。
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-lg px-2 py-1 text-sm text-gray-400 hover:bg-gray-100 hover:text-gray-600"
            aria-label="关闭"
            @click="emit('close')"
          >
            ✕
          </button>
        </div>

        <!-- 主体：左配置 + 右代码 -->
        <div class="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto lg:grid-cols-[340px_minmax(0,1fr)] lg:overflow-hidden">
          <!-- 左栏：已选凭据清单、变量名、结构化字段多选 -->
          <div class="space-y-2.5 border-b border-gray-100 bg-gray-50/70 p-4 lg:overflow-y-auto lg:border-b-0 lg:border-r">
            <div class="flex items-center justify-between text-xs">
              <span class="font-semibold text-gray-700">已选凭据与变量名</span>
              <span class="text-[11px] text-gray-400">修改实时更新右侧</span>
            </div>

            <div
              v-for="item in secrets"
              :key="item.id"
              class="space-y-2 rounded-xl border bg-white p-3 shadow-xs"
              :class="
                isSecretInactive(item) || !isScriptAllowedForSecret(item)
                  ? 'border-amber-200 bg-amber-50/30'
                  : 'border-gray-200'
              "
            >
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="truncate text-xs font-semibold text-gray-900">{{ item.name }}</span>
                    <span
                      v-if="item.value_format === 'json'"
                      class="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium text-primary-dark"
                    >结构化</span>
                  </div>
                  <code class="mt-0.5 block truncate font-mono text-[11px] text-gray-500">{{ item.secret_key }}</code>
                </div>
                <button
                  v-if="secrets.length > 1"
                  type="button"
                  class="shrink-0 rounded px-1.5 py-0.5 text-[11px] text-gray-400 hover:bg-gray-100 hover:text-rose-600"
                  title="移出本次生成"
                  @click="emit('remove', item.id)"
                >
                  移除
                </button>
              </div>

              <p v-if="isSecretInactive(item)" class="text-[11px] text-rose-600">
                ⚠ 该凭据已停用或已过期，脚本运行会失败
              </p>
              <p v-else-if="!isScriptAllowedForSecret(item)" class="text-[11px] text-amber-700">
                ⚠ 尚未勾选「脚本可用」，请先编辑勾选后再运行
              </p>

              <!-- 变量名 / 前缀输入 -->
              <label class="flex items-center gap-2 text-[11px] text-gray-500">
                <span class="shrink-0">
                  {{ item.value_format === 'json' && configs[item.id]?.unpackMode === 'fields' ? '变量前缀' : '变量名' }}
                </span>
                <input
                  type="text"
                  :value="configs[item.id]?.varName || ''"
                  class="min-w-0 flex-1 rounded-md border border-gray-300 bg-white px-2 py-1 font-mono text-[11px] text-gray-800 focus:border-primary focus:outline-none"
                  @input="updateVarName(item.id, ($event.target as HTMLInputElement).value)"
                />
              </label>

              <!-- 结构化凭据：拆解模式 + 字段勾选 -->
              <div v-if="item.value_format === 'json'" class="space-y-1.5 border-t border-dashed border-gray-200 pt-2">
                <div class="flex items-center justify-between gap-2 text-[11px]">
                  <span class="text-gray-500">
                    <template v-if="fieldsLoading[item.id]">读取字段中…</template>
                    <template v-else-if="(fieldsBySecretId[item.id] || []).length">
                      拆解字段（{{ (configs[item.id]?.pickedFields || []).length }}/{{ (fieldsBySecretId[item.id] || []).length }}）
                    </template>
                    <template v-else>整份 JSON 读取</template>
                  </span>
                  <select
                    v-if="(fieldsBySecretId[item.id] || []).length"
                    :value="configs[item.id]?.unpackMode || 'fields'"
                    class="rounded border border-gray-300 bg-white px-1.5 py-0.5 text-[10.5px] text-gray-700 focus:border-primary focus:outline-none"
                    @change="updateUnpackMode(item.id, ($event.target as HTMLSelectElement).value as JsonUnpackMode)"
                  >
                    <option value="fields">按勾选字段拆变量</option>
                    <option value="dict">保留整份 JSON</option>
                  </select>
                </div>

                <div
                  v-if="configs[item.id]?.unpackMode === 'fields' && (fieldsBySecretId[item.id] || []).length"
                  class="flex flex-wrap gap-1"
                >
                  <label
                    v-for="field in fieldsBySecretId[item.id]"
                    :key="field"
                    class="inline-flex cursor-pointer select-none items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[10.5px] transition-colors"
                    :class="
                      (configs[item.id]?.pickedFields || []).includes(field)
                        ? 'border-primary/30 bg-primary/5 font-medium text-primary-dark'
                        : 'border-gray-200 bg-gray-50 text-gray-500'
                    "
                  >
                    <input
                      type="checkbox"
                      class="h-3 w-3 rounded border-gray-300 text-primary focus:ring-0"
                      :checked="(configs[item.id]?.pickedFields || []).includes(field)"
                      @change="toggleField(item.id, field, ($event.target as HTMLInputElement).checked)"
                    />
                    <span>{{ field }}</span>
                  </label>
                </div>
                <p
                  v-if="
                    configs[item.id]?.unpackMode === 'fields'
                    && (fieldsBySecretId[item.id] || []).length
                    && !(configs[item.id]?.pickedFields || []).length
                  "
                  class="text-[10.5px] text-amber-700"
                >
                  未勾选任何字段，右侧已自动回退为整份 JSON 读取
                </p>
              </div>
            </div>
          </div>

          <!-- 右栏：语言切换 + 避坑提示 + 代码预览 -->
          <div class="flex min-h-0 flex-col gap-3 p-4 lg:overflow-y-auto">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="inline-flex rounded-lg bg-gray-100 p-0.5" role="tablist" aria-label="脚本语言">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="lang === 'python'"
                  class="rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
                  :class="lang === 'python' ? 'bg-white text-primary-dark shadow-xs' : 'text-gray-600 hover:text-gray-900'"
                  @click="lang = 'python'"
                >
                  Python (.py)
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="lang === 'bash'"
                  class="rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
                  :class="lang === 'bash' ? 'bg-white text-primary-dark shadow-xs' : 'text-gray-600 hover:text-gray-900'"
                  @click="lang = 'bash'"
                >
                  Bash (.sh)
                </button>
              </div>

              <!-- Python 风格选项 -->
              <div v-if="lang === 'python'" class="flex flex-wrap items-center gap-3 text-xs text-gray-600">
                <label class="flex items-center gap-1.5">
                  <span class="text-[11px] text-gray-500">写法</span>
                  <select
                    v-model="pythonStyle"
                    class="rounded-md border border-gray-300 bg-white px-2 py-1 text-[11.5px] text-gray-700 focus:border-primary focus:outline-none"
                  >
                    <option value="helper">推荐封装（含报错与超时）</option>
                    <option value="compact">精简写法（短脚本直取）</option>
                  </select>
                </label>
                <label class="flex cursor-pointer items-center gap-1.5 text-[11.5px]">
                  <input v-model="pythonIncludeUsage" type="checkbox" class="h-3.5 w-3.5 rounded border-gray-300 text-primary" />
                  <span>附带使用示例</span>
                </label>
              </div>

              <!-- Bash JSON 解析选项 -->
              <div v-else-if="hasStructured" class="flex items-center gap-1.5 text-xs text-gray-600">
                <span class="text-[11px] text-gray-500">JSON 字段解析</span>
                <select
                  v-model="bashJsonParser"
                  class="rounded-md border border-gray-300 bg-white px-2 py-1 text-[11.5px] text-gray-700 focus:border-primary focus:outline-none"
                >
                  <option value="python3">python3 单行（沙箱内置，无需 jq）</option>
                  <option value="jq">jq -r（需环境已安装 jq）</option>
                </select>
              </div>
            </div>

            <!-- 风险提示 -->
            <div v-if="warnings.length" class="space-y-1.5">
              <div
                v-for="(w, idx) in warnings"
                :key="idx"
                class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-800"
              >
                ⚠ {{ w.message }}
              </div>
            </div>

            <!-- 代码框 -->
            <div class="flex min-h-[260px] flex-1 flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
              <div class="flex items-center justify-between gap-2 bg-slate-800/90 px-3.5 py-2 text-[11px] text-slate-400">
                <span class="truncate font-mono">{{ codeCaption }}</span>
                <button
                  type="button"
                  :disabled="!secrets.length"
                  class="shrink-0 rounded-md border border-slate-600 bg-slate-700/70 px-2.5 py-1 text-[11px] font-medium text-slate-100 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                  @click="copyCode"
                >
                  {{ copiedHint ? '已复制 ✓' : '复制代码' }}
                </button>
              </div>
              <pre class="m-0 flex-1 overflow-auto p-4 font-mono text-xs leading-relaxed text-slate-100"><code>{{ generatedCode }}</code></pre>
            </div>
          </div>
        </div>

        <!-- 底部 -->
        <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-gray-100 bg-gray-50 px-5 py-3">
          <p v-if="copyError" class="text-[11.5px] font-medium text-rose-600">
            {{ copyError }}
          </p>
          <p v-else class="text-[11px] text-gray-500">
            提示：依赖平台在会话沙箱 Bash 中自动准备的 <code class="font-mono">nanzi-credential</code> 与短效票据，不可脱离平台在本地运行。
          </p>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50"
              @click="emit('close')"
            >
              关闭
            </button>
            <button
              type="button"
              :disabled="!secrets.length"
              class="rounded-lg bg-primary px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-50"
              @click="copyCode"
            >
              {{ copiedHint ? '已复制 ✓' : '一键复制代码' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
