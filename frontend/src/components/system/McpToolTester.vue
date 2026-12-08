<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import axios from '@/utils/axios'
import { copyToClipboard } from '@/utils/clipboard'
import { useToast } from '@/composables/useToast'
import { useUser } from '@/composables/useUser'
import { renderSafeMarkdownPreview } from '@/utils/safeMarkdown'
import {
  extractUserVariableKey,
  parseMcpContextParams,
  resolveCurrentUserVariableValues,
} from '@/utils/userVariables'
import hljs from 'highlight.js'
import {
  PlayIcon,
  XMarkIcon,
  BeakerIcon,
  DocumentDuplicateIcon,
  CheckIcon,
} from '@heroicons/vue/24/outline'

type ResultKind = 'json' | 'markdown' | 'text'
type McpAuthStatus = {
  user_assertion_sent: boolean
  header: string | null
  value_masked: string | null
  audience: string | null
  issuer: string | null
  key_id: string | null
}

const props = defineProps<{
  tool: any,
  isOpen: boolean
}>()

const emit = defineEmits(['close'])
const { showToast } = useToast()

const { userInfo, hasPermission, refreshUser } = useUser()
// 执行工具对应后端 element:mcp_management:execute，没权限时不给「运行测试」按钮
const canExecuteMcp = computed(() => hasPermission('element:mcp_management:execute'))

const loading = ref(false)
const result = ref<unknown>(null)
const error = ref<string | null>(null)
const args = ref<Record<string, any>>({})
const rawJsonArgs = ref<Record<string, string>>({})
const activeTab = ref<'input' | 'details' | 'curl'>('input')
const requestPayload = ref<{ arguments: Record<string, any> } | null>(null)
const requestCopied = ref(false)
const copied = ref(false)
const mcpAuth = ref<McpAuthStatus | null>(null)
const curlSnippet = ref<{ curl: string; notes: string[]; url: string } | null>(null)
const curlLoading = ref(false)
const curlError = ref<string | null>(null)
const curlCopied = ref(false)

const schema = computed(() => {
  try {
    return JSON.parse(props.tool.parameter_schema)
  } catch {
    return {}
  }
})

/** 声明为「来自凭据」的参数：模型看不到，测试台也不该让人填。 */
const credentialParams = computed<string[]>(() => {
  try {
    const parsed = JSON.parse((props.tool as any).credential_params || '[]')
    return Array.isArray(parsed) ? parsed.map(String) : []
  } catch {
    return []
  }
})

/** 声明为「上下文属性」自动注入的参数映射（参数名 -> {user.xxx}）。 */
const contextParams = computed<Record<string, string>>(() =>
  parseMcpContextParams((props.tool as any)?.context_params),
)

const contextParamEntries = computed(() => {
  const vars = resolveCurrentUserVariableValues(userInfo.value as Record<string, any> | null)
  return Object.entries(contextParams.value).map(([name, expr]) => {
    const key = extractUserVariableKey(expr)
    const val = key ? vars[key] : undefined
    const hasVal = val !== undefined && val !== null && String(val).trim() !== ''
    return {
      name,
      expr,
      hasVal,
      preview: hasVal ? (typeof val === 'object' ? JSON.stringify(val) : String(val)) : '',
    }
  })
})

const properties = computed(() => {
  const all = schema.value.properties || {}
  if (!credentialParams.value.length && !Object.keys(contextParams.value).length) return all
  // 这些参数的值由平台在调用时注入，人工填什么都会被覆盖——不如不给填
  const out: Record<string, any> = {}
  for (const [key, prop] of Object.entries(all)) {
    if (!credentialParams.value.includes(key) && !(key in contextParams.value)) out[key] = prop
  }
  return out
})
const requiredFields = computed(() => (schema.value.required || []).filter(
  (name: string) => !credentialParams.value.includes(name) && !(name in contextParams.value),
))

/** 解包 Pydantic v2 / FastMCP 的 Optional 联合类型（anyOf / oneOf 剔除 null 分支） */
const unwrapSchemaProp = (prop: any): any => {
  if (!prop || typeof prop !== 'object') return prop
  if (prop.type || prop.properties || prop.items) return prop
  const variants = Array.isArray(prop.anyOf)
    ? prop.anyOf
    : Array.isArray(prop.oneOf)
      ? prop.oneOf
      : null
  if (!variants) return prop
  const nonNull = variants.find((item: any) => item && typeof item === 'object' && item.type !== 'null')
  return nonNull ? { ...prop, ...nonNull } : prop
}

const getScalarType = (prop: any): string => {
  const effective = unwrapSchemaProp(prop)
  if (!effective) return ''
  if (typeof effective.type === 'string') return effective.type
  if (Array.isArray(effective.type)) return effective.type.find((type: unknown) => type !== 'null') || ''
  return ''
}

const isComplexType = (prop: any): boolean => {
  const effective = unwrapSchemaProp(prop)
  if (!effective) return false
  const t = effective.type
  if (t === 'object' || t === 'array') return true
  if (Array.isArray(t) && (t.includes('object') || t.includes('array'))) return true
  if (!t && (effective.properties || effective.items)) return true
  return false
}

const getPlaceholder = (prop: any): string => {
  const effective = unwrapSchemaProp(prop)
  if (effective?.type === 'array' || effective?.items) {
    return 'JSON 数组格式，例如: ["item1", "item2"]'
  }
  if (effective?.type === 'object' || effective?.properties) {
    return 'JSON 对象格式，例如: {"key": "value"}'
  }
  return prop?.description || '请输入 JSON 内容'
}

let executeSeq = 0
let curlSeq = 0
const copyTimers: Partial<Record<'request' | 'result' | 'curl', number>> = {}

const clearCopyTimers = () => {
  for (const key of Object.keys(copyTimers) as Array<'request' | 'result' | 'curl'>) {
    const handle = copyTimers[key]
    if (handle !== undefined) {
      window.clearTimeout(handle)
      delete copyTimers[key]
    }
  }
}

const handleTesterKeydown = (event: KeyboardEvent) => {
  if (!props.isOpen || event.key !== 'Escape' || event.defaultPrevented) return
  event.preventDefault()
  event.stopPropagation()
  emit('close')
}

onMounted(() => document.addEventListener('keydown', handleTesterKeydown))
onUnmounted(() => {
  document.removeEventListener('keydown', handleTesterKeydown)
  clearCopyTimers()
})

watch([() => props.tool, () => props.isOpen], () => {
  if (props.isOpen) refreshUser()
  executeSeq += 1
  curlSeq += 1
  clearCopyTimers()
  const initialArgs: Record<string, any> = {}
  for (const [key, prop] of Object.entries(properties.value as Record<string, any>)) {
    if (getScalarType(prop) === 'boolean' && requiredFields.value.includes(key)) {
      initialArgs[key] = typeof prop?.default === 'boolean' ? prop.default : false
    }
  }
  args.value = initialArgs
  rawJsonArgs.value = {}
  loading.value = false
  curlLoading.value = false
  result.value = null
  error.value = null
  activeTab.value = 'input'
  requestPayload.value = null
  requestCopied.value = false
  copied.value = false
  mcpAuth.value = null
  curlSnippet.value = null
  curlError.value = null
  curlCopied.value = false
}, { immediate: true })

const normalizeResultText = (value: unknown): string => {
  if (value == null) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

const tryPrettyJson = (text: string): string | null => {
  const trimmed = text.trim()
  if (!trimmed || (trimmed[0] !== '{' && trimmed[0] !== '[')) return null
  try {
    return JSON.stringify(JSON.parse(trimmed), null, 2)
  } catch {
    return null
  }
}

const looksLikeMarkdown = (text: string): boolean => {
  const sample = text.trim()
  if (!sample || sample.length < 8) return false
  return /^(#{1,6}\s|\s*[-*+]\s|\s*\d+\.\s)/m.test(sample)
    || /```[\s\S]*```/.test(sample)
    || /\*\*[^*\n]+\*\*/.test(sample)
    || /^\|.+\|$/m.test(sample)
    || /^>\s+/m.test(sample)
}

const formattedResult = computed(() => {
  const source = error.value != null ? error.value : result.value
  if (source == null || source === '') return null

  const rawText = normalizeResultText(source)
  const prettyJson = tryPrettyJson(rawText)
  if (prettyJson != null) {
    let highlighted = ''
    try {
      highlighted = hljs.highlight(prettyJson, { language: 'json', ignoreIllegals: true }).value
    } catch {
      highlighted = ''
    }
    return {
      kind: 'json' as ResultKind,
      copyText: prettyJson,
      displayText: prettyJson,
      html: highlighted,
      label: 'JSON',
    }
  }

  if (!error.value && looksLikeMarkdown(rawText)) {
    return {
      kind: 'markdown' as ResultKind,
      copyText: rawText,
      displayText: rawText,
      html: renderSafeMarkdownPreview(rawText),
      label: 'Markdown',
    }
  }

  return {
    kind: 'text' as ResultKind,
    copyText: rawText,
    displayText: rawText,
    html: '',
    label: 'Text',
  }
})

const formattedRequest = computed(() => {
  if (!requestPayload.value) return null
  return JSON.stringify(requestPayload.value, null, 2)
})

const handleCopyRequest = async () => {
  if (!formattedRequest.value) return
  const ok = await copyToClipboard(formattedRequest.value)
  if (!ok) {
    showToast('复制失败', 'error')
    return
  }
  requestCopied.value = true
  showToast('已复制到剪贴板', 'success')
  if (copyTimers.request !== undefined) window.clearTimeout(copyTimers.request)
  copyTimers.request = window.setTimeout(() => {
    requestCopied.value = false
    delete copyTimers.request
  }, 1500)
}

const handleCopyResult = async () => {
  const payload = formattedResult.value
  if (!payload?.copyText) return
  const ok = await copyToClipboard(payload.copyText)
  if (!ok) {
    showToast('复制失败', 'error')
    return
  }
  copied.value = true
  showToast('已复制到剪贴板', 'success')
  if (copyTimers.result !== undefined) window.clearTimeout(copyTimers.result)
  copyTimers.result = window.setTimeout(() => {
    copied.value = false
    delete copyTimers.result
  }, 1500)
}

/** 带上表单里已填的全部参数；复杂类型复用执行时填的 JSON（解析不了就跳过该参数）。 */
const curlArguments = computed(() => {
  const collected: Record<string, any> = {}
  for (const [key, prop] of Object.entries(properties.value as Record<string, any>)) {
    if (isComplexType(prop)) {
      const raw = (rawJsonArgs.value[key] ?? '').trim()
      if (!raw) continue
      try {
        collected[key] = JSON.parse(raw)
      } catch {
        // 与 executeTool 一致：非法 JSON 不参与请求，避免生成半成品 curl
      }
      continue
    }
    const value = args.value[key]
    if (value !== undefined && value !== '') {
      collected[key] = value
    } else if (getScalarType(prop) === 'boolean' && requiredFields.value.includes(key)) {
      collected[key] = false
    }
  }
  return collected
})

const loadCurlSnippet = async () => {
  const toolId = props.tool?.id
  if (!toolId) return
  const seq = ++curlSeq
  curlLoading.value = true
  curlError.value = null
  try {
    const res = await axios.get(`/api/portal/mcp/tools/${toolId}/curl`, {
      params: { arguments: JSON.stringify(curlArguments.value) }
    })
    if (seq !== curlSeq || props.tool?.id !== toolId) return
    curlSnippet.value = res.data
  } catch (e: any) {
    if (seq !== curlSeq || props.tool?.id !== toolId) return
    curlSnippet.value = null
    curlError.value = e.response?.data?.detail || e.message
  } finally {
    if (seq === curlSeq) curlLoading.value = false
  }
}

const handleCopyCurl = async () => {
  if (!curlSnippet.value?.curl) return
  const ok = await copyToClipboard(curlSnippet.value.curl)
  if (!ok) {
    showToast('复制失败', 'error')
    return
  }
  curlCopied.value = true
  showToast('已复制到剪贴板', 'success')
  if (copyTimers.curl !== undefined) window.clearTimeout(copyTimers.curl)
  copyTimers.curl = window.setTimeout(() => {
    curlCopied.value = false
    delete copyTimers.curl
  }, 1500)
}

// 每次切到 curl 都重新拉：参数可能刚改过，缓存住反而给出过期命令。
watch(activeTab, (tab) => {
  if (tab === 'curl') void loadCurlSnippet()
})

const executeTool = async () => {
  const toolId = props.tool?.id
  if (!toolId) return
  const seq = ++executeSeq
  loading.value = true
  result.value = null
  error.value = null

  // 整理参数，解析复杂类型的 JSON
  const finalArgs: Record<string, any> = {}
  for (const [key, prop] of Object.entries(properties.value as Record<string, any>)) {
    if (isComplexType(prop)) {
      const raw = (rawJsonArgs.value[key] ?? '').trim()
      if (raw) {
        try {
          finalArgs[key] = JSON.parse(raw)
        } catch (err: any) {
          showToast(`参数 ${key} 的 JSON 格式错误: ${err.message}`, 'error')
          loading.value = false
          return
        }
      } else if (requiredFields.value.includes(key)) {
        showToast(`必填参数 ${key} 不能为空`, 'error')
        loading.value = false
        return
      }
    } else if (args.value[key] !== undefined && args.value[key] !== '') {
      finalArgs[key] = args.value[key]
    } else if (getScalarType(prop) === 'boolean' && requiredFields.value.includes(key)) {
      // 未勾选的必填 boolean 默认即为 false，不能误判为空值拦截
      finalArgs[key] = false
    } else if (requiredFields.value.includes(key)) {
      showToast(`必填参数 ${key} 不能为空`, 'error')
      loading.value = false
      return
    }
  }

  requestPayload.value = {
    arguments: JSON.parse(JSON.stringify(finalArgs))
  }
  requestCopied.value = false
  copied.value = false
  mcpAuth.value = null

  try {
    const res = await axios.post(`/api/portal/mcp/tools/${toolId}/execute`, {
      arguments: finalArgs
    })
    if (seq !== executeSeq || props.tool?.id !== toolId) return

    mcpAuth.value = res.data.mcp_auth || null
    if (res.data.status === 'success') {
      result.value = res.data.result
    } else {
      error.value = res.data.message || '执行失败'
    }
  } catch (e: any) {
    if (seq !== executeSeq || props.tool?.id !== toolId) return
    error.value = e.response?.data?.detail || e.message
  } finally {
    if (seq === executeSeq) {
      loading.value = false
      activeTab.value = 'details'
    }
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[100] flex justify-end">
      <!-- Backdrop -->
      <div class="absolute inset-0 bg-gray-900/20 backdrop-blur-sm transition-opacity" @click="emit('close')"></div>

      <!-- Drawer -->
      <div class="relative flex h-full w-full max-w-md flex-col bg-white shadow-2xl animate-slide-in-right">
        <div class="flex items-center justify-between border-b border-gray-100 bg-gray-50/50 p-3.5 sm:p-4">
          <h3 class="flex items-center text-sm font-bold text-gray-800">
            <BeakerIcon class="mr-2 h-4 w-4 text-primary" />
            工具测试台
          </h3>
          <button @click="emit('close')" class="rounded-md p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-600">
            <XMarkIcon class="h-5 w-5" />
          </button>
        </div>

        <div class="border-b border-gray-100 px-4 py-3.5 sm:p-6">
          <h2 class="mb-1 break-all text-base font-bold text-gray-900 sm:text-lg">{{ tool.tool_name }}</h2>
          <p class="text-xs italic text-gray-500">{{ tool.tool_description || '暂无描述' }}</p>
        </div>

        <div class="border-b border-gray-100 px-4 pt-3 sm:px-6 sm:pt-4">
          <div class="flex gap-5 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden" role="tablist" aria-label="工具测试内容">
            <button
              type="button"
              role="tab"
              :aria-selected="activeTab === 'input'"
              class="shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-semibold transition-colors sm:pb-3"
              :class="activeTab === 'input' ? 'border-primary text-primary' : 'border-transparent text-gray-400 hover:text-gray-600'"
              @click="activeTab = 'input'"
            >参数输入</button>
            <button
              type="button"
              role="tab"
              :aria-selected="activeTab === 'details'"
              class="shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-semibold transition-colors sm:pb-3"
              :class="activeTab === 'details' ? 'border-primary text-primary' : 'border-transparent text-gray-400 hover:text-gray-600'"
              @click="activeTab = 'details'"
            >调用详情</button>
            <button
              type="button"
              role="tab"
              :aria-selected="activeTab === 'curl'"
              class="shrink-0 whitespace-nowrap border-b-2 pb-2.5 text-sm font-semibold transition-colors sm:pb-3"
              :class="activeTab === 'curl' ? 'border-primary text-primary' : 'border-transparent text-gray-400 hover:text-gray-600'"
              @click="activeTab = 'curl'"
            >curl 请求</button>
          </div>
        </div>

        <div class="custom-scrollbar flex-1 space-y-5 overflow-y-auto p-4 sm:space-y-6 sm:p-6">
          <!-- curl 片段 -->
          <div v-if="activeTab === 'curl'" class="space-y-4">
            <div class="flex items-center justify-between">
              <h4 class="text-xs font-bold uppercase tracking-wider text-gray-500">curl 请求</h4>
              <button
                type="button"
                class="text-[11px] font-medium text-primary hover:underline disabled:opacity-50"
                :disabled="curlLoading"
                @click="loadCurlSnippet"
              >{{ curlLoading ? '生成中…' : '按当前参数重新生成' }}</button>
            </div>

            <div v-if="curlError" class="rounded-lg border border-red-100 bg-red-50 px-3 py-2 text-xs text-red-600">
              {{ curlError }}
            </div>

            <div v-else-if="curlLoading && !curlSnippet" class="text-xs italic text-gray-400">
              正在生成…
            </div>

            <div v-else-if="curlSnippet" class="group/curl relative overflow-hidden rounded-lg border border-slate-800 bg-slate-900">
              <button
                type="button"
                class="absolute right-2 top-2 z-10 inline-flex items-center justify-center rounded-md border border-slate-700 bg-slate-800/90 p-1.5 text-slate-300 opacity-100 shadow-sm transition-all hover:bg-slate-700 hover:text-white focus:opacity-100 md:opacity-0 md:group-hover/curl:opacity-100"
                title="复制 curl"
                aria-label="复制 curl"
                @click="handleCopyCurl"
              >
              <CheckIcon v-if="curlCopied" class="w-3.5 h-3.5 text-emerald-400" />
              <DocumentDuplicateIcon v-else class="w-3.5 h-3.5" />
            </button>
            <pre class="p-3 pr-10 text-xs font-mono leading-relaxed whitespace-pre-wrap break-words max-h-[420px] overflow-y-auto custom-scrollbar m-0 text-slate-100">{{ curlSnippet.curl }}</pre>
          </div>

          <ul v-if="curlSnippet?.notes?.length" class="space-y-1.5">
            <li
              v-for="(note, index) in curlSnippet.notes"
              :key="index"
              class="flex gap-1.5 text-[11px] leading-5 text-gray-500"
            >
              <span class="text-gray-300">·</span>
              <span>{{ note }}</span>
            </li>
          </ul>
        </div>

        <!-- Input Form -->
        <div v-else-if="activeTab === 'input'" class="space-y-4">
          <h4 class="text-xs font-bold text-gray-500 uppercase tracking-wider">参数输入</h4>
          <div
            v-if="credentialParams.length"
            class="rounded-lg border border-primary/20 bg-primary/5 px-3 py-2 text-[11px] leading-relaxed text-primary-dark"
          >
            <b>{{ credentialParams.length }} 个参数由凭据提供</b>（{{ credentialParams.join('、') }}），
            这里不提供输入框——运行测试时由平台按当前用户注入。
          </div>
          <div
            v-if="contextParamEntries.length"
            class="rounded-lg border border-sky-200 bg-sky-50/70 px-3 py-2 text-[11px] leading-relaxed text-sky-900"
          >
            <div class="mb-1.5 font-semibold text-sky-800">
              {{ contextParamEntries.length }} 个参数由上下文属性自动注入（按当前登录用户取值）
            </div>
            <div class="space-y-1">
              <div
                v-for="item in contextParamEntries"
                :key="item.name"
                class="flex items-center justify-between gap-2 border-t border-sky-100 pt-1 first:border-t-0 first:pt-0"
              >
                <div class="min-w-0 truncate">
                  <code class="font-mono font-semibold text-sky-900">{{ item.name }}</code>
                  <code class="ml-1 rounded bg-white/80 px-1 py-0.5 font-mono text-[10px] text-sky-700">{{ item.expr }}</code>
                </div>
                <code
                  v-if="item.hasVal"
                  class="max-w-[160px] shrink-0 truncate rounded bg-white px-1.5 py-0.5 font-mono text-[10px] text-emerald-700"
                  :title="item.preview"
                >{{ item.preview }}</code>
                <span
                  v-else
                  class="shrink-0 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800"
                >当前用户为空（将拦截）</span>
              </div>
            </div>
          </div>
          <div v-if="Object.keys(properties).length === 0" class="text-xs text-gray-400 italic">
            {{ credentialParams.length || contextParamEntries.length ? '所有参数均由平台自动注入，无需手工填写' : '此工具无需参数' }}
          </div>
          <div v-else class="space-y-3">
            <div v-for="(prop, key) in properties" :key="key">
              <label class="block text-xs font-medium text-gray-700 mb-1">
                {{ key }} <span v-if="requiredFields.includes(key)" class="text-red-500">*</span>
              </label>
              <input
                v-if="getScalarType(prop) === 'string' || (!getScalarType(prop) && !isComplexType(prop))"
                v-model="args[key]"
                class="w-full px-3 py-2 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary focus:border-transparent outline-none transition-all"
                :placeholder="prop.description"
              />
              <input
                v-else-if="getScalarType(prop) === 'integer' || getScalarType(prop) === 'number'"
                type="number"
                v-model.number="args[key]"
                class="w-full px-3 py-2 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary focus:border-transparent outline-none"
                :placeholder="prop.description"
              />
              <label v-else-if="getScalarType(prop) === 'boolean'" class="flex items-center space-x-2 cursor-pointer">
                <input type="checkbox" v-model="args[key]" class="w-4 h-4 text-primary border-gray-300 rounded focus:ring-primary" />
                <span class="text-xs text-gray-500">{{ prop.description || '启用' }}</span>
              </label>
              <div v-else-if="isComplexType(prop)">
                <textarea
                  v-model="rawJsonArgs[key]"
                  rows="3"
                  class="w-full px-3 py-2 text-xs font-mono border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary focus:border-transparent outline-none transition-all"
                  :placeholder="getPlaceholder(prop)"
                ></textarea>
              </div>
              <p v-if="prop.description" class="text-[10px] text-gray-400 mt-1">{{ prop.description }}</p>
            </div>
          </div>
        </div>

        <!-- Call Details -->
        <div v-else-if="activeTab === 'details'" class="space-y-6">
          <div v-if="!requestPayload" class="rounded-lg border border-dashed border-gray-200 bg-gray-50 p-6 text-center text-xs text-gray-400">
            运行测试后查看本次调用详情
          </div>

          <!-- MCP 认证状态：只展示脱敏结果，不把可重放的 JWT 返回浏览器 -->
          <div v-if="mcpAuth" class="space-y-2 rounded-lg border border-primary/10 bg-primary/5 p-3">
          <div class="flex items-center justify-between gap-2">
            <h4 class="text-xs font-bold text-primary-dark">本次调用认证信息</h4>
            <span
              class="rounded px-1.5 py-0.5 text-[10px] font-semibold"
              :class="mcpAuth.user_assertion_sent ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-500'"
            >{{ mcpAuth.user_assertion_sent ? '用户身份已发送' : '未发送用户身份' }}</span>
          </div>
          <div v-if="mcpAuth.user_assertion_sent" class="space-y-1 text-[10px] leading-relaxed text-primary-dark">
            <div class="break-all rounded border border-primary/10 bg-white/80 px-2 py-1.5 font-mono">
              {{ mcpAuth.header || 'X-Nanzi-User-Assertion' }}: {{ mcpAuth.value_masked || '********' }}
            </div>
            <div class="grid grid-cols-1 gap-1 sm:grid-cols-3">
              <span><b>Audience：</b>{{ mcpAuth.audience || '-' }}</span>
              <span><b>Issuer：</b>{{ mcpAuth.issuer || '-' }}</span>
              <span><b>Key ID：</b>{{ mcpAuth.key_id || '-' }}</span>
            </div>
            <p class="text-primary-dark">完整签名值不会展示；业务 MCP 收到完整 Header 后自行验签。</p>
          </div>
          <p v-else class="text-[10px] leading-relaxed text-gray-500">当前 MCP 未开启用户身份传递，本次测试只使用原有认证 Header。</p>
          </div>

          <div v-if="formattedRequest" class="space-y-2">
            <h4 class="text-xs font-bold text-gray-500 uppercase tracking-wider">请求参数</h4>
            <div class="group/request relative rounded-lg border border-slate-800 bg-slate-900 overflow-hidden">
              <button
                type="button"
                class="absolute top-2 right-2 z-10 inline-flex items-center justify-center rounded-md border border-slate-700 bg-slate-800/90 p-1.5 text-slate-300 opacity-100 shadow-sm transition-all md:opacity-0 md:group-hover/request:opacity-100 focus:opacity-100 hover:bg-slate-700 hover:text-white"
                title="复制请求参数"
                aria-label="复制请求参数"
                @click="handleCopyRequest"
              >
                <CheckIcon v-if="requestCopied" class="w-3.5 h-3.5 text-emerald-400" />
                <DocumentDuplicateIcon v-else class="w-3.5 h-3.5" />
              </button>
              <pre class="p-3 pr-10 text-xs font-mono leading-relaxed whitespace-pre-wrap break-words max-h-[260px] overflow-y-auto custom-scrollbar m-0 text-slate-100">{{ formattedRequest }}</pre>
            </div>
          </div>

          <!-- Result Area -->
          <div v-if="formattedResult" class="space-y-2 animate-fade-in">

          <h4 class="text-xs font-bold text-gray-500 uppercase tracking-wider flex items-center gap-2">
            响应结果
            <span
              v-if="error"
              class="text-[10px] text-red-500 bg-red-50 px-1.5 py-0.5 rounded normal-case tracking-normal"
            >Failed</span>
            <span
              v-else
              class="text-[10px] text-green-600 bg-green-50 px-1.5 py-0.5 rounded normal-case tracking-normal"
            >Success</span>
            <span
              class="text-[10px] px-1.5 py-0.5 rounded normal-case tracking-normal font-semibold"
              :class="error
                ? 'bg-red-50 text-red-500'
                : formattedResult.kind === 'json'
                  ? 'bg-emerald-50 text-emerald-700'
                  : formattedResult.kind === 'markdown'
                    ? 'bg-primary/5 text-primary-dark'
                    : 'bg-slate-100 text-slate-600'"
            >{{ formattedResult.label }}</span>
          </h4>

          <div
            class="group/result relative rounded-lg border overflow-hidden"
            :class="error
              ? 'bg-red-50 border-red-100'
              : formattedResult.kind === 'markdown'
                ? 'bg-white border-gray-200'
                : 'bg-slate-900 border-slate-800'"
          >
            <button
              type="button"
              class="absolute top-2 right-2 z-10 inline-flex items-center justify-center rounded-md border p-1.5 opacity-100 shadow-sm transition-all md:opacity-0 md:group-hover/result:opacity-100 focus:opacity-100"
              :class="error || formattedResult.kind === 'markdown'
                ? 'bg-white/95 border-gray-200 text-gray-500 hover:text-primary hover:bg-gray-50'
                : 'bg-slate-800/90 border-slate-700 text-slate-300 hover:text-white hover:bg-slate-700'"
              title="复制结果"
              aria-label="复制结果"
              @click="handleCopyResult"
            >
              <CheckIcon v-if="copied" class="w-3.5 h-3.5 text-emerald-500" />
              <DocumentDuplicateIcon v-else class="w-3.5 h-3.5" />
            </button>

            <div
              v-if="!error && formattedResult.kind === 'json' && formattedResult.html"
              class="mcp-result-json p-3 pr-10 text-xs font-mono leading-relaxed whitespace-pre overflow-x-auto max-h-[360px] overflow-y-auto custom-scrollbar text-slate-100"
              v-html="formattedResult.html"
            />
            <div
              v-else-if="formattedResult.kind === 'markdown'"
              class="mcp-result-markdown p-3 pr-10 text-sm text-gray-800 leading-relaxed max-h-[360px] overflow-y-auto custom-scrollbar"
              v-html="formattedResult.html"
            />
            <pre
              v-else
              class="p-3 pr-10 text-xs font-mono whitespace-pre-wrap break-words max-h-[360px] overflow-y-auto custom-scrollbar m-0"
              :class="error ? 'text-red-700' : 'text-green-400'"
            >{{ formattedResult.displayText }}</pre>
          </div>
          </div>
        </div>
      </div>

      <div class="flex justify-end border-t border-gray-100 bg-gray-50 px-4 pt-3.5 pb-[max(1rem,env(safe-area-inset-bottom))] sm:p-4">
        <button
          v-if="canExecuteMcp"
          @click="executeTool"
          :disabled="loading"
          class="flex w-full items-center justify-center rounded-lg bg-primary px-4 py-2.5 text-sm font-bold text-white shadow-lg shadow-primary/20 transition-all hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-70 sm:py-2"
        >
          <svg v-if="loading" class="mr-2 h-4 w-4 animate-spin text-white" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
            <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
            <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
          </svg>
          <PlayIcon v-else class="mr-2 h-4 w-4" />
          运行测试
        </button>
      </div>
    </div>
  </div>
  </Teleport>
</template>

<style scoped>

.mcp-result-json :deep(.hljs-attr) { color: #7dd3fc; }
.mcp-result-json :deep(.hljs-string) { color: #86efac; }
.mcp-result-json :deep(.hljs-number) { color: #fcd34d; }
.mcp-result-json :deep(.hljs-literal) { color: #f9a8d4; }
.mcp-result-json :deep(.hljs-punctuation) { color: #cbd5e1; }

.mcp-result-markdown :deep(p) { margin: 0 0 0.65em; }
.mcp-result-markdown :deep(p:last-child) { margin-bottom: 0; }
.mcp-result-markdown :deep(ul),
.mcp-result-markdown :deep(ol) { margin: 0.4em 0 0.65em; padding-left: 1.25rem; }
.mcp-result-markdown :deep(li) { margin: 0.15em 0; }
.mcp-result-markdown :deep(code) {
  font-size: 0.75rem;
  background: #f3f4f6;
  border-radius: 0.25rem;
  padding: 0.1rem 0.3rem;
}
.mcp-result-markdown :deep(pre) {
  margin: 0.5em 0;
  padding: 0.75rem;
  border-radius: 0.5rem;
  background: #0f172a;
  color: #e2e8f0;
  overflow-x: auto;
}
.mcp-result-markdown :deep(pre code) {
  background: transparent;
  padding: 0;
  color: inherit;
}
.mcp-result-markdown :deep(a) { color: #2563eb; text-decoration: underline; }
.mcp-result-markdown :deep(h1),
.mcp-result-markdown :deep(h2),
.mcp-result-markdown :deep(h3),
.mcp-result-markdown :deep(h4) {
  font-weight: 700;
  margin: 0.75em 0 0.4em;
  line-height: 1.3;
}
.mcp-result-markdown :deep(blockquote) {
  margin: 0.5em 0;
  padding-left: 0.75rem;
  border-left: 3px solid #cbd5e1;
  color: #64748b;
}
.mcp-result-markdown :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 0.5em 0;
  font-size: 0.75rem;
}
.mcp-result-markdown :deep(th),
.mcp-result-markdown :deep(td) {
  border: 1px solid #e5e7eb;
  padding: 0.35rem 0.5rem;
  text-align: left;
}
.mcp-result-markdown :deep(th) { background: #f9fafb; font-weight: 600; }
</style>
