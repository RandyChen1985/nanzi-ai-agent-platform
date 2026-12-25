<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, computed, nextTick, watch } from 'vue'
import { modelApi, type AIModel, type AIModelCreate, type AIModelOption, type AIModelReference, type AIModelUpdate, type ModelApiProtocol, type ModelDiagnosticStep, type ReasoningEffort } from '../../api/model'
import axios from '@/utils/axios'
import { useToast } from '../../composables/useToast'
import { useUser } from '../../composables/useUser'
import ConfirmModal from '../ConfirmModal.vue'
import ModelUsageDrawer from './ModelUsageDrawer.vue'
import ModelCustomHeadersEditor from './ModelCustomHeadersEditor.vue'
import CredentialPicker from '../secrets/CredentialPicker.vue'
import type { CredentialPickerItem } from '../../utils/credentialPicker'
import {
  isModelCredentialEligible,
  modelApiKeySourceLabel,
  modelApiKeySourceTitle,
  resolveApiKeySource,
  type ModelApiKeySource,
} from '../../utils/modelCredentialSource'
import { getTemperatureGuidance } from '../../utils/temperatureGuidance'
import { temperatureReference, type TemperatureReference } from '../../utils/temperatureReference'
import { copyToClipboard } from '../../utils/clipboard'
import {
  filterDiscoveredModels,
  formatThinkingSummary,
  getModelSystemRoleBadges,
  inferModelType,
  modelRoleBadgeClass,
  resolveModelActionMenuFocusIndex,
  resolveModelApiProtocolProbeVerdict,
  resolveModelApiProtocolSwitch,
  shouldAutoFillModelType,
  type ModelTypeGuess,
  type SystemDefaultModelNames,
} from '../../utils/modelRegistryHelpers'
import {
  PlayIcon,
  PencilSquareIcon,
  TrashIcon,
  DocumentDuplicateIcon,
  EllipsisHorizontalIcon,
  MagnifyingGlassIcon,
  XMarkIcon,
  EyeIcon,
  EyeSlashIcon,
  CubeIcon,
  PlusIcon,
  TableCellsIcon,
  Squares2X2Icon,
  KeyIcon,
  ShieldCheckIcon,
  ChevronDownIcon,
} from '@heroicons/vue/24/outline'
import {
  customHeaderRowsCount,
  customHeaderRowsFromModel,
  customHeaderSource,
  serializeCustomHeaderRows,
  validateCustomHeaderRows,
  type ModelCustomHeaderRow,
} from '../../utils/modelCustomHeaders'

const { showToast } = useToast()
const { hasPermission } = useUser()
const canSave = hasPermission('element:system:config_save')

const models = ref<AIModel[]>([])
const globalTemperature = ref(0)
const loadingModels = ref(false)
const modelSearchQuery = ref('')
const modelProviderFilter = ref('all')
const modelTypeFilter = ref('all')
const modelStatusFilter = ref('all')
const storedModelViewMode = (() => {
  try {
    return localStorage.getItem('model_registry_layout') === 'card' ? 'card' : 'table'
  } catch {
    return 'table'
  }
})()
const modelViewMode = ref<'table' | 'card'>(storedModelViewMode)
const setModelViewMode = (mode: 'table' | 'card') => {
  modelViewMode.value = mode
  try {
    localStorage.setItem('model_registry_layout', mode)
  } catch {}
}
const emit = defineEmits<{
  (e: 'models-changed'): void
}>()

const testingModelId = ref<string | null>(null)
const testingFormModel = ref(false)
// 用户是否在本弹窗里手动改过「模型类型」：改过则不再被推断结果覆盖
const typeTouched = ref(false)
const initialModelType = ref('llm')
const typeAutoFilled = ref(false)
const showModelModal = ref(false)
const modelModalEl = ref<HTMLElement | null>(null)
const isEditingModel = ref(false)
const showDeleteConfirm = ref(false)
const pendingDeleteModel = ref<AIModel | null>(null)
const showStatusConfirm = ref(false)
const pendingStatusModel = ref<AIModel | null>(null)
const pendingStatusValue = ref(false)
const pendingModelReferences = ref<AIModelReference[]>([])
const showModelUsage = ref(false)
const usageModel = ref<AIModel | null>(null)
const usageReferences = ref<AIModelReference[]>([])
const loadingModelUsage = ref(false)
const modelUsageError = ref('')
const showProviderMenu = ref(false)
const showModelPicker = ref(false)
/** 候选模型面板是否向上展开：避免在抽屉底部被裁切。 */
const modelPickerOpenUp = ref(false)
const modelPickerAnchorRef = ref<HTMLElement | null>(null)
const modelPickerMenuRef = ref<HTMLElement | null>(null)
/** 抽屉会话代次：开关或切换模型时递增，防止旧异步测试/发现/保存请求串台弹到新抽屉。 */
let modalSessionSeq = 0
/** 同抽屉内诊断操作代次（加载模型列表 / 测试连接共用）：后发操作自动作废先发慢请求的诊断展示。 */
let diagnosticOpSeq = 0
/** 各自独立的请求序号：确保两个操作重叠时，每个按钮的 loading 态都能在各自 finally 里准确释放。 */
let discoverReqSeq = 0
let testReqSeq = 0
let suppressModelTestInvalidation = false
const savingModel = ref(false)
const showAdvancedModelOptions = ref(false)
const showTemperatureGuide = ref(false)
const showApiKey = ref(false)
const customHeaderRows = ref<ModelCustomHeaderRow[]>([])
const customHeadersLoadError = ref('')
const customHeadersPayload = computed(() => serializeCustomHeaderRows(customHeaderRows.value))
const customHeadersCount = computed(() => customHeaderRowsCount(customHeaderRows.value))
const customHeadersError = computed(() => validateCustomHeaderRows(customHeaderRows.value))
const customHeadersSummary = computed(() => {
  if (customHeadersLoadError.value) return '已配置 · 读取失败'
  return customHeadersCount.value
    ? `已配 ${customHeadersCount.value} 项 · 调用时附加`
    : '可选 · 调用时附加'
})
type ModelSectionKey = 'supplier' | 'identity' | 'reasoning' | 'headers'
const collapsedModelSections = ref<Record<ModelSectionKey, boolean>>({
  supplier: false,
  identity: false,
  reasoning: false,
  headers: false,
})
const visibleModelSectionKeys = computed<ModelSectionKey[]>(() =>
  isNonChatModelType(modelForm.value.type)
    ? ['supplier', 'identity', 'headers']
    : ['supplier', 'identity', 'reasoning', 'headers'],
)
const allModelSectionsCollapsed = computed(() =>
  visibleModelSectionKeys.value.every((key) => collapsedModelSections.value[key]),
)
function toggleModelSection(section: ModelSectionKey) {
  collapsedModelSections.value[section] = !collapsedModelSections.value[section]
}
function toggleAllModelSections() {
  const nextCollapsed = !allModelSectionsCollapsed.value
  collapsedModelSections.value = {
    supplier: nextCollapsed,
    identity: nextCollapsed,
    reasoning: nextCollapsed,
    headers: nextCollapsed,
  }
}
function resetModelSections() {
  collapsedModelSections.value = {
    supplier: false,
    identity: false,
    reasoning: false,
    headers: false,
  }
}
function ensureCustomHeadersValid() {
  if (customHeadersLoadError.value) {
    showToast(customHeadersLoadError.value, 'warning')
    return false
  }
  if (!customHeadersError.value) return true
  showToast(customHeadersError.value, 'warning')
  return false
}
function resetUnreadableCustomHeaders() {
  customHeadersLoadError.value = ''
  customHeaderRows.value = []
}
/** API Key 来源二选一：手动输入 / 从凭据选择。默认手动（保持现状）。 */
const apiKeySource = ref<ModelApiKeySource>('manual')
/** 打开抽屉时的来源：用于提示「保存会解除原凭据引用」等切换影响。 */
const apiKeySourceBeforeEdit = ref<ModelApiKeySource>('manual')
/** 手动 Key 已保存的模型切到凭据时，保存前先确认再清空原 Key。 */
const showClearManualKeyConfirm = ref(false)
const discoveredModelQuery = ref('')
const loadingDiscoveredModels = ref(false)
const discoveredModels = ref<AIModelOption[]>([])
const systemDefaultModels = ref<SystemDefaultModelNames>({})
const modelPingStatus = ref<Record<string, { ok: boolean; ms?: number; message?: string; steps?: ModelDiagnosticStep[] }>>({})
const testedInCurrentEdit = ref(false)
// 复制来源模型名：复制会清空 api_key（安全考虑），界面必须告诉用户「密钥没带过来」，
// 否则用户会以为留空等于沿用原模型密钥，直接点「加载模型列表」拿到一个莫名其妙的 401。
const clonedFromModelName = ref('')
const apiKeyInputRef = ref<HTMLInputElement | null>(null)
// 只有复制场景或用户真的点了「加载模型列表」才做琥珀高亮：
// 新建表单一打开就报警会把正常填写流程变成错觉。
const apiKeyNeedsAttention = ref(false)
// 模型配置排障：后端回传的分步耗时 + 诊断原文都留在弹窗里，方便安装方复制给运维。
const modalError = ref('')
const diagnosticSteps = ref<ModelDiagnosticStep[]>([])
// 方案 B：诊断日志改为抽屉顶部悬浮通知（不占据滚动区文档流，避免整体下推）。
// 成功 4 秒后自动收起并留「最近结果」胶囊回看；失败常驻，需手动关闭。
const diagnosticToastVisible = ref(false)
const diagnosticToastExpanded = ref(false)
const diagnosticToastAutoDismiss = ref(false)
const diagnosticToastTitle = ref('')
const diagnosticToastSummary = ref('')
const recentDiagnostic = ref<{ ok: boolean; title: string; summary: string } | null>(null)
let diagnosticToastTimer: ReturnType<typeof setTimeout> | null = null

const providerErrorMessage = (e: any): string => {
    const detail = e?.response?.data?.detail || e?.response?.data?.message || e?.message
    return String(detail || '未知错误')
}

/** 失败的响应把步骤放在 data.steps，成功时步骤直接跟着业务数据回来。 */
const providerErrorSteps = (e: any): ModelDiagnosticStep[] => {
    const steps = e?.response?.data?.data?.steps
    return Array.isArray(steps) ? steps as ModelDiagnosticStep[] : []
}

const diagnosticTotalMs = (steps: ModelDiagnosticStep[]): number =>
    steps.reduce((sum, step) => sum + (Number(step.elapsed_ms) || 0), 0)

const recentDiagnosticTitle = computed(() => {
    const recent = recentDiagnostic.value
    if (!recent) return ''
    return `最近结果：${recent.title}${recent.summary ? ` · ${recent.summary}` : ''}`
})

const stopDiagnosticToastTimer = () => {
    if (diagnosticToastTimer) {
        clearTimeout(diagnosticToastTimer)
        diagnosticToastTimer = null
    }
}

const openDiagnosticToast = (options: {
    title: string
    ok: boolean
    autoDismiss: boolean
    summary?: string
    expanded?: boolean
}) => {
    stopDiagnosticToastTimer()
    diagnosticToastTitle.value = options.title
    diagnosticToastSummary.value = options.summary || ''
    diagnosticToastExpanded.value = options.expanded ?? !options.ok
    diagnosticToastVisible.value = true
    diagnosticToastAutoDismiss.value = options.autoDismiss && options.ok
    recentDiagnostic.value = {
        ok: options.ok,
        title: options.title,
        summary: options.summary || '',
    }
    if (diagnosticToastAutoDismiss.value) {
        diagnosticToastTimer = setTimeout(() => {
            diagnosticToastVisible.value = false
            diagnosticToastAutoDismiss.value = false
            diagnosticToastTimer = null
        }, 4000)
    }
}

const hideDiagnosticToast = () => {
    stopDiagnosticToastTimer()
    diagnosticToastVisible.value = false
    diagnosticToastAutoDismiss.value = false
}

const reopenRecentDiagnostic = () => {
    const recent = recentDiagnostic.value
    if (!recent) return
    stopDiagnosticToastTimer()
    diagnosticToastTitle.value = recent.title
    diagnosticToastSummary.value = recent.summary
    diagnosticToastExpanded.value = true
    diagnosticToastVisible.value = true
    diagnosticToastAutoDismiss.value = false
}

const toggleDiagnosticToast = () => {
    diagnosticToastExpanded.value = !diagnosticToastExpanded.value
    // 用户主动展开看步骤时停止自动收起，避免还没读完就消失。
    if (diagnosticToastExpanded.value) {
        stopDiagnosticToastTimer()
        diagnosticToastAutoDismiss.value = false
    }
}

const showModalError = (title: string, detail: string, steps: ModelDiagnosticStep[] = []) => {
    modalError.value = detail
    diagnosticSteps.value = steps
    openDiagnosticToast({
        title,
        ok: false,
        autoDismiss: false,
        summary: detail,
        expanded: true,
    })
}

const showDiagnosticSteps = (steps?: ModelDiagnosticStep[] | null) => {
    diagnosticSteps.value = Array.isArray(steps) ? steps : []
    modalError.value = ''
}

const diagnosticsText = (): string => {
    const lines = diagnosticSteps.value.map((step) => {
        const mark = step.status === 'ok' ? '✓' : '✗'
        const elapsed = step.elapsed_ms ?? 0
        const detail = step.detail ? ` — ${step.detail}` : ''
        return `${mark} ${step.name} [${elapsed}ms]${detail}`
    })
    if (modalError.value) {
        if (lines.length) lines.push('')
        lines.push('错误详情：', modalError.value)
    }
    return lines.join('\n')
}

const clearDiagnostics = () => {
    modalError.value = ''
    diagnosticSteps.value = []
    stopDiagnosticToastTimer()
    diagnosticToastVisible.value = false
    diagnosticToastExpanded.value = false
    diagnosticToastAutoDismiss.value = false
    diagnosticToastTitle.value = ''
    diagnosticToastSummary.value = ''
    recentDiagnostic.value = null
}

const copyModalError = async () => {
    const text = diagnosticsText()
    if (!text) return
    try {
        await navigator.clipboard.writeText(text)
        showToast('已复制过程与错误详情', 'success')
    } catch {
        showToast('复制失败，请手动选中文本复制', 'warning')
    }
}
const reasoningEffortOptions: Array<{ value: ReasoningEffort; label: string; description: string }> = [
  { value: 'none', label: '无（none）', description: '普通问答、摘要、改写' },
  { value: 'minimal', label: '极简（minimal）', description: '简单判断、轻量分析' },
  { value: 'low', label: '低（low）', description: '常规代码、一般分析' },
  { value: 'medium', label: '中（medium）', description: '多步骤分析、复杂问答' },
  { value: 'high', label: '高（high）', description: 'Debug、SQL、复杂分析、Agent' },
  { value: 'xhigh', label: '极高（xhigh）', description: '极难 Coding Agent、长任务' },
]
const defaultSupportedReasoningEfforts: ReasoningEffort[] = reasoningEffortOptions.map((option) => option.value)
type ModelForm = Partial<AIModelCreate> & Pick<Partial<AIModel>, 'id' | 'has_api_key' | 'api_key_credential_name' | 'api_key_credential_status' | 'api_key_credential_reason'>
const modelForm = ref<ModelForm>({
  name: '',
  model_id: '',
  provider: 'openai',
  type: 'llm',
  api_protocol: 'chat_completions',
  api_base_url: 'https://api.openai.com/v1',
  api_key: '',
  temperature: 0,
  is_active: true,
  thinking_enable: false,
  thinking_only: false,
  allow_disable_thinking: true,
  reasoning_effort: null,
  supported_reasoning_efforts: [...defaultSupportedReasoningEfforts],
})

const modelIdConflict = computed(() => {
    const modelId = String(modelForm.value.model_id || '').trim()
    if (!modelId) return false
    return models.value.some((model) => model.model_id === modelId && model.id !== modelForm.value.id)
})

const providerDefaultBaseUrls: Record<string, string> = {
    openai: 'https://api.openai.com/v1',
    deepseek: 'https://api.deepseek.com',
    kimi: 'https://api.moonshot.cn/v1',
    zhipu: 'https://open.bigmodel.cn/api/paas/v4',
    siliconflow: 'https://api.siliconflow.cn/v1',
    dashscope: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    volcengine: 'https://ark.cn-beijing.volces.com/api/v3',
    ollama: 'http://localhost:11434/v1',
}
const providerLabels: Record<string, string> = {
    openai: 'OpenAI',
    azure: 'Azure OpenAI',
    deepseek: 'DeepSeek',
    kimi: 'Kimi（月之暗面）',
    zhipu: '智谱 AI (GLM)',
    siliconflow: '硅基流动',
    dashscope: '阿里云百炼 (DashScope)',
    volcengine: '火山引擎 (Ark/豆包)',
    ollama: 'Ollama (Local)',
    other: '其他 OpenAI 兼容服务',
}
const providerCatalog = [
    { value: 'openai', label: 'OpenAI', icon: 'AI', color: '#111827' },
    { value: 'azure', label: 'Azure OpenAI', icon: 'AZ', color: '#2563eb' },
    { value: 'deepseek', label: 'DeepSeek', icon: 'DS', color: '#2563eb' },
    { value: 'kimi', label: 'Kimi（月之暗面）', icon: 'K', color: '#7c3aed' },
    { value: 'zhipu', label: '智谱 AI (GLM)', icon: 'GLM', color: '#0f766e' },
    { value: 'siliconflow', label: '硅基流动', icon: 'SF', color: '#ea580c' },
    { value: 'dashscope', label: '阿里云百炼', icon: 'Q', color: '#0891b2' },
    { value: 'volcengine', label: '火山引擎 (Ark/豆包)', icon: 'ARK', color: '#f95738' },
    { value: 'ollama', label: 'Ollama (Local)', icon: 'OL', color: '#374151' },
    { value: 'other', label: '其他 OpenAI 兼容服务', icon: 'API', color: '#64748b' },
]
const supportedProviders = new Set(Object.keys(providerDefaultBaseUrls).concat(['azure', 'other']))
const supportedTypes = new Set(['llm', 'embedding', 'multimodal', 'stt'])
const modelTypeOptions = [
    { value: 'llm', label: 'LLM', title: 'LLM (文本生成)' },
    { value: 'multimodal', label: '多模态', title: 'Multimodal (多模态)' },
    { value: 'embedding', label: 'Embedding', title: 'Embedding (向量)' },
    { value: 'stt', label: '语音识别', title: '语音识别 (STT · Speech-to-Text)' },
] as const
// Ollama 与可自定义地址的本地/无鉴权网关通常不需要 API Key；
// 加载模型列表仍由后端按实际返回（401/200）给出诊断，不在前端一刀切拦截。
const API_KEY_OPTIONAL_PROVIDERS = new Set(['ollama', 'other'])
const formatModelTypeLabel = (type?: string) => {
    if (type === 'llm') return 'LLM'
    if (type === 'multimodal') return '多模态'
    if (type === 'stt') return '语音识别'
    return 'Embedding'
}
/** 列表「来源 / 类型」下方新增的密钥来源徽标：手动输入 / 凭据 · 名称 / 凭据已失效。 */
const keySourceBadgeClass = (model: AIModel) => {
    if (model.api_key_credential_id) {
        return model.api_key_credential_status === 'active'
            ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
            : 'border-rose-200 bg-rose-50 text-rose-600'
    }
    return 'border-gray-200 bg-gray-50 text-gray-500'
}
const isNonChatModelType = (type?: string) => type === 'embedding' || type === 'stt'
// 输入上下文与输出上限共用同一组快捷值：两列按钮集合、档位、顺序完全一致，
// 视觉上左右对齐；最高覆盖到 1M（1048576）以适配长上下文模型。
const tokenSizePresets = [8192, 16384, 32768, 65536, 131072, 262144, 524288, 1048576]
const lastProvider = ref<string>('openai')
const selectedProvider = computed(() =>
    providerCatalog.find((item) => item.value === String(modelForm.value.provider)) || providerCatalog[0]!
)
const isCurrentTemperatureProvider = (reference: TemperatureReference) =>
    reference.providerKeys.includes(String(modelForm.value.provider))
const knownProviderValues = new Set(providerCatalog.map((provider) => provider.value))

const filteredModels = computed(() => {
    const keyword = modelSearchQuery.value.trim().toLowerCase()
    return models.value.filter((model) => {
        const providerLabel = providerLabels[model.provider] || model.provider
        const matchesKeyword = !keyword || [model.name, model.model_id, providerLabel]
            .some((value) => String(value || '').toLowerCase().includes(keyword))
        const providerKey = knownProviderValues.has(model.provider) ? model.provider : 'other'
        const matchesProvider = modelProviderFilter.value === 'all' || providerKey === modelProviderFilter.value
        const matchesType = modelTypeFilter.value === 'all' || model.type === modelTypeFilter.value
        const matchesStatus = modelStatusFilter.value === 'all'
            || (modelStatusFilter.value === 'active' && model.is_active)
            || (modelStatusFilter.value === 'inactive' && !model.is_active)
        return matchesKeyword && matchesProvider && matchesType && matchesStatus
    })
})

const modelTypeCounts = computed(() => ({
    all: models.value.length,
    llm: models.value.filter((m) => m.type === 'llm').length,
    multimodal: models.value.filter((m) => m.type === 'multimodal').length,
    embedding: models.value.filter((m) => m.type === 'embedding').length,
    stt: models.value.filter((m) => m.type === 'stt').length,
}))

const activeModelsCount = computed(() => models.value.filter((m) => m.is_active).length)
const failedPingCount = computed(() =>
    models.value.filter((m) => modelPingStatus.value[m.id] && !modelPingStatus.value[m.id]?.ok).length,
)

const existingModelIdSet = computed(() =>
    new Set(models.value.filter((m) => m.id !== modelForm.value.id).map((m) => m.model_id)),
)

const filteredDiscoveredModels = computed(() =>
    filterDiscoveredModels(discoveredModels.value, discoveredModelQuery.value),
)

const activeFilterChips = computed(() => {
    const chips: Array<{ key: string; label: string; clear: () => void }> = []
    if (modelTypeFilter.value !== 'all') {
        const typeMap: Record<string, string> = { llm: 'LLM', multimodal: '多模态', embedding: 'Embedding', stt: '语音识别' }
        chips.push({ key: 'type', label: `类型：${typeMap[modelTypeFilter.value] || modelTypeFilter.value}`, clear: () => { modelTypeFilter.value = 'all' } })
    }
    if (modelProviderFilter.value !== 'all') {
        chips.push({ key: 'provider', label: `供应商：${providerLabels[modelProviderFilter.value] || modelProviderFilter.value}`, clear: () => { modelProviderFilter.value = 'all' } })
    }
    if (modelStatusFilter.value !== 'all') {
        chips.push({ key: 'status', label: `状态：${modelStatusFilter.value === 'active' ? '启用' : '停用'}`, clear: () => { modelStatusFilter.value = 'all' } })
    }
    if (modelSearchQuery.value.trim()) {
        chips.push({ key: 'q', label: `关键词：${modelSearchQuery.value.trim()}`, clear: () => { modelSearchQuery.value = '' } })
    }
    return chips
})

const copyModelId = async (modelId: string) => {
    const ok = await copyToClipboard(modelId)
    showToast(ok ? `已复制模型 ID：${modelId}` : '复制失败，请手动复制', ok ? 'success' : 'warning')
}

const hasModelFilters = computed(() => Boolean(
    modelSearchQuery.value.trim()
    || modelProviderFilter.value !== 'all'
    || modelTypeFilter.value !== 'all'
    || modelStatusFilter.value !== 'all'
))

const clearModelFilters = () => {
    modelSearchQuery.value = ''
    modelProviderFilter.value = 'all'
    modelTypeFilter.value = 'all'
    modelStatusFilter.value = 'all'
}

const formatTokenSize = (value?: number | null) => {
    if (!value) return ''
    // 先判 M：1048576 同样是 1024 的整数倍，先走 K 分支会显示成 1024K
    if (value >= 1048576 && value % 1048576 === 0) return `${value / 1048576}M`
    if (value >= 1024 && value % 1024 === 0) return `${value / 1024}K`
    return String(value)
}

const normalizeThinkingConfiguration = (model: ModelForm): ModelForm => {
    const configuredEfforts = Array.isArray(model.supported_reasoning_efforts)
        ? model.supported_reasoning_efforts
        : defaultSupportedReasoningEfforts
    const supportedReasoningEfforts = reasoningEffortOptions
        .map((option) => option.value)
        .filter((effort) => configuredEfforts.includes(effort))
    const reasoningEffort = reasoningEffortOptions.some((option) => option.value === model.reasoning_effort)
        ? model.reasoning_effort
        : null
    return {
        ...model,
        api_protocol: model.api_protocol === 'responses' ? 'responses' : 'chat_completions',
        temperature: normalizeTemperature(model.temperature),
        thinking_enable: model.thinking_enable ?? false,
        thinking_only: model.thinking_only ?? false,
        allow_disable_thinking: model.allow_disable_thinking ?? true,
        reasoning_effort: reasoningEffort,
        supported_reasoning_efforts: supportedReasoningEfforts.length
            ? supportedReasoningEfforts
            : [...defaultSupportedReasoningEfforts],
    }
}

const normalizeTemperature = (value: unknown, fallback = globalTemperature.value): number => {
    if (value === null || value === undefined || value === '') return fallback
    const parsed = Number(value)
    if (!Number.isFinite(parsed)) return fallback
    return Math.min(2, Math.max(0, parsed))
}

/** 测试连接与协议检测都要按当前表单里的思考配置测试，而不是按库里旧记录猜。 */
const modelThinkingTestPayload = () => ({
    thinking_enable: Boolean(modelForm.value.thinking_enable),
    thinking_only: Boolean(modelForm.value.thinking_only),
    allow_disable_thinking: modelForm.value.allow_disable_thinking !== false,
    reasoning_effort: modelForm.value.reasoning_effort ?? null,
    supported_reasoning_efforts: modelForm.value.supported_reasoning_efforts?.length
        ? [...modelForm.value.supported_reasoning_efforts]
        : [...defaultSupportedReasoningEfforts],
})

const fetchGlobalTemperature = async () => {
    try {
        const response = await axios.get('/api/portal/system/configs')
        const groups = response.data as Record<string, Array<{ key: string; value?: string | number | null }>>
        const allItems = Object.values(groups).flat()
        const byKey = new Map(allItems.map((config) => [config.key, config.value]))
        globalTemperature.value = normalizeTemperature(byKey.get('llm_temperature'), 0)
        systemDefaultModels.value = {
            llm: String(byKey.get('llm_model_name') || ''),
            multimodal: String(byKey.get('multimodal_model_name') || ''),
            embedding: String(byKey.get('embed_model_name') || ''),
            stt: String(byKey.get('stt_model_name') || ''),
        }
    } catch (error) {
        console.warn('Failed to fetch global model temperature', error)
    }
}

const isReasoningEffortSupported = (effort: ReasoningEffort) =>
    Boolean(modelForm.value.supported_reasoning_efforts?.includes(effort))

const handleReasoningEffortChange = (effort: ReasoningEffort, event: Event) => {
    const checked = (event.target as HTMLInputElement).checked
    const current = modelForm.value.supported_reasoning_efforts || []
    const next = checked
        ? [...new Set([...current, effort])]
        : current.filter((item) => item !== effort)
    if (!next.length) {
        showToast('至少保留一个支持的思考强度', 'warning')
        return
    }
    modelForm.value.supported_reasoning_efforts = reasoningEffortOptions
        .map((option) => option.value)
        .filter((item) => next.includes(item))
    if (
        modelForm.value.reasoning_effort !== null
        && !modelForm.value.supported_reasoning_efforts.includes(modelForm.value.reasoning_effort as ReasoningEffort)
    ) {
        modelForm.value.reasoning_effort = modelForm.value.supported_reasoning_efforts[0]
    }
    invalidateModelProtocolTestState()
}

const hasConfiguredThinking = computed(() => {
    const supported = modelForm.value.supported_reasoning_efforts || []
    const hasNonDefaultSupported = supported.length !== defaultSupportedReasoningEfforts.length
        || defaultSupportedReasoningEfforts.some((effort) => !supported.includes(effort))
    return Boolean(
        modelForm.value.thinking_enable
        || modelForm.value.thinking_only
        || modelForm.value.allow_disable_thinking === false
        || modelForm.value.reasoning_effort !== null
        || hasNonDefaultSupported
    )
})

const providerBaseUrlHint = computed(() => {
    const provider = String(modelForm.value.provider || '')
    if (provider === 'azure') return 'Azure 需要填写你的资源专属 Endpoint'
    if (provider === 'other') return '可填写代理或其他 OpenAI 兼容服务地址'
    return providerDefaultBaseUrls[provider]
        ? `已提供默认地址：${providerDefaultBaseUrls[provider]}，也可以手工覆盖`
        : '系统将根据供应商提供默认地址'
})

const canDiscoverModels = computed(() => {
    const provider = String(modelForm.value.provider || '')
    return Boolean(
        provider &&
        provider !== 'azure' &&
        String(modelForm.value.api_base_url || '').trim()
    )
})

/** 只有「编辑一个已保存且确实存了 Key 的模型」时，留空才真的等价于沿用原密钥。 */
const canReuseSavedApiKey = computed(() => Boolean(
    isEditingModel.value
    && modelForm.value.id
    && modelForm.value.has_api_key
    // 后端已禁止把旧静态 Key 随地址/供应商/类型变更带走：目标一变就视为需要重新填。
    && credentialStatusContextKey.value === currentCredentialTargetKey.value
))

const apiKeyCredentialId = computed(() => String(modelForm.value.api_key_credential_id || '').trim())

const currentCredentialTargetKey = computed(() => (
  `${String(modelForm.value.provider || '').trim().toLowerCase()}|${String(modelForm.value.type || '').trim().toLowerCase()}|${String(modelForm.value.api_base_url || '').trim().toLowerCase()}`
))
/** 后台回传的凭据状态是在保存时的目标地址上算出来的；地址改了就必须等新校验。 */
const credentialStatusContextKey = ref('')
const modelCredentialTargetParams = computed(() => ({
    provider: String(modelForm.value.provider || ''),
    api_base_url: String(modelForm.value.api_base_url || ''),
    model_type: String(modelForm.value.type || ''),
}))

const apiKeyCredentialInvalidReason = computed(() => {
    if (!apiKeyCredentialId.value) return ''
    if (credentialStatusContextKey.value !== currentCredentialTargetKey.value) return ''
    if (modelForm.value.api_key_credential_status === 'unavailable') {
        return String(modelForm.value.api_key_credential_reason || '').trim()
            || '所选凭据不可用，请重新选择，或改为手动输入'
    }
    return ''
})

const apiKeyCredentialNeedsRecheck = computed(() => (
    Boolean(apiKeyCredentialId.value)
    && credentialStatusContextKey.value !== currentCredentialTargetKey.value
))

/** 非管理员无该凭据的 SecretGrant 时，后端仅下发引用 id、隐藏名称与状态。 */
const apiKeyCredentialMetaHidden = computed(() => (
    Boolean(apiKeyCredentialId.value)
    && !modelForm.value.api_key_credential_status
    && !String(modelForm.value.api_key_credential_name || '').trim()
))

const apiKeyCredentialEmptyHint = computed(() => {
    const provider = String(modelForm.value.provider || '').trim().toLowerCase()
    const hasConfiguredOrPresetUrl = Boolean(
        String(modelForm.value.api_base_url || '').trim()
        || (provider && providerDefaultBaseUrls[provider])
    )
    if (!hasConfiguredOrPresetUrl) {
        return '请先填写 API Base URL（或确认系统已配置全局地址），候选凭据将按目标域名自动过滤。'
    }
    return '还没有可用于模型的系统共享凭据。请到「系统设置 › 凭据中心」新建并勾选「模型管理」场景。'
})

const apiKeyCredentialUsable = computed(() => (
    Boolean(apiKeyCredentialId.value) && !apiKeyCredentialInvalidReason.value
))

const apiKeyMissing = computed(() => (
    apiKeySource.value === 'credential'
        ? !apiKeyCredentialUsable.value
        : !String(modelForm.value.api_key || '').trim() && !canReuseSavedApiKey.value
))

const apiKeyCredentialPickerPlaceholder = computed(() => {
    if (!apiKeyCredentialId.value) return '选择一条系统共享凭据'
    if (apiKeyCredentialInvalidReason.value) return '当前凭据不可用，请重新选择'
    return '更换凭据'
})

const providerRequiresApiKey = computed(() => {
    const provider = String(modelForm.value.provider || '')
    return Boolean(provider) && !API_KEY_OPTIONAL_PROVIDERS.has(provider)
})

/**
 * 已保存模型从凭据来源切回「手动输入」。
 *
 * 此时数据库里仍留着 api_key_credential_id：测试/发现时不能再传 model_config_id，
 * 避免后端照旧解析那条凭据；对于需要 API Key 的供应商，还必须在保存/测试/发现前
 * 要求用户填写新的 Key（Ollama / Other 等免 Key 供应商允许留空解除凭据）。
 */
const switchedFromCredentialToManual = computed(() => (
    apiKeySource.value === 'manual'
    && apiKeySourceBeforeEdit.value === 'credential'
))

const apiKeyCredentialToManualWarning = computed(() => (
    isEditingModel.value && switchedFromCredentialToManual.value
))

const manualKeyRequiredAfterCredentialSwitch = computed(() => (
    isEditingModel.value
    && switchedFromCredentialToManual.value
    && providerRequiresApiKey.value
    && !String(modelForm.value.api_key || '').trim()
    && !canReuseSavedApiKey.value
))

// 运行时：LLM / 多模态回退 llm_api_key，Embedding 回退全局 Embedding/LLM Key，STT 不回退。
const modelTypeRuntimeUsesSystemDefaultKey = computed(() => {
    const type = String(modelForm.value.type || 'llm')
    return type !== 'stt'
})

// 测试连接：只有 LLM / 多模态会回退；Embedding 与 STT 的测试链路都不回退。
const modelTypeTestUsesSystemDefaultKey = computed(() => {
    const type = String(modelForm.value.type || 'llm')
    return type !== 'embedding' && type !== 'stt'
})

// 语音模型：不暴露协议选择，按供应商静默自动适配（与后端 stt_service.resolve_stt_protocol 同口径）。
// - dashscope（百炼 Qwen3-ASR）/ volcengine（方舟音频理解）→ Chat Completions + input_audio
// - Kimi / DeepSeek 不支持标准语音识别，提示并拦截测试/保存
// - 其余供应商 → OpenAI 标准 /audio/transcriptions
const STT_CHAT_COMPLETION_PROVIDERS = new Set(['dashscope', 'volcengine', 'volces'])
const STT_UNSUPPORTED_PROVIDERS = new Set(['kimi', 'deepseek'])
const sttAutoProtocol = computed<'transcriptions' | 'chat_input_audio' | 'unsupported'>(() => {
    const provider = String(modelForm.value.provider || '').trim().toLowerCase()
    if (STT_UNSUPPORTED_PROVIDERS.has(provider)) return 'unsupported'
    if (STT_CHAT_COMPLETION_PROVIDERS.has(provider)) return 'chat_input_audio'
    return 'transcriptions'
})
const sttProviderUnsupported = computed(() => sttAutoProtocol.value === 'unsupported')

/** 列表/卡片里展示的识别协议名（供老模型回显，不需要用户选择）。 */
const sttProtocolLabelFor = (provider?: string): string => {
    const key = String(provider || '').trim().toLowerCase()
    if (STT_UNSUPPORTED_PROVIDERS.has(key)) return '不支持语音'
    if (STT_CHAT_COMPLETION_PROVIDERS.has(key)) return 'Chat Completions'
    return '/audio/transcriptions'
}

const missingApiKeyHint = computed(() => {
    if (apiKeySource.value === 'credential') {
        if (!apiKeyCredentialId.value) return '请选择一条系统共享凭据；或者切回「手动输入」。'
        return `所选凭据不可用：${apiKeyCredentialInvalidReason.value || '请重新选择'}。请重新选择，或改为手动输入。`
    }
    if (!providerRequiresApiKey.value) {
        if (modelTypeRuntimeUsesSystemDefaultKey.value) {
            const type = String(modelForm.value.type || 'llm')
            return type === 'embedding'
                ? '尚未填写密钥。该供应商通常可留空；但 Embedding 运行时仍依赖全局 Embedding / LLM 密钥，缺失时会调用失败。'
                : '尚未填写密钥。该供应商通常可留空；但 LLM 调用仍依赖系统默认密钥，缺失时将无法创建模型实例。'
        }
        return '尚未填写密钥。该供应商可留空（本地/无鉴权网关可不用填写）。'
    }
    if (modelTypeRuntimeUsesSystemDefaultKey.value) {
        const type = String(modelForm.value.type || 'llm')
        return type === 'embedding'
            ? '尚未填写密钥。留空保存后，Embedding 运行时会回退到全局 Embedding / LLM 密钥，可能与该供应商不匹配。'
            : '尚未填写密钥。留空保存后，调用会退回系统默认密钥，通常与当前供应商不匹配。'
    }
    return '尚未填写密钥。该模型类型不会回退到系统默认密钥，请填写该供应商的密钥。'
})

const apiKeyHighlighted = computed(() => (
    apiKeyMissing.value && (Boolean(clonedFromModelName.value) || apiKeyNeedsAttention.value)
))

const apiKeyPlaceholder = computed(() => {
    if (canReuseSavedApiKey.value) return '已配置，留空则保留原密钥'
    if (clonedFromModelName.value) {
        return providerRequiresApiKey.value
            ? '复制不会带出密钥，请粘贴该供应商的 API Key'
            : '复制不会带出密钥，本地/无鉴权网关可留空'
    }
    return providerRequiresApiKey.value
        ? '粘贴该供应商的 API Key（必填）'
        : '粘贴该供应商的 API Key（本地/无鉴权网关可留空）'
})

const setApiKeySource = (source: ModelApiKeySource) => {
    if (apiKeySource.value === source) return
    apiKeySource.value = source
    apiKeyNeedsAttention.value = false
}

const onModelCredentialPicked = (item: CredentialPickerItem | null) => {
    if (item) {
        modelForm.value.api_key_credential_id = item.id
        modelForm.value.api_key_credential_name = item.name
        modelForm.value.api_key_credential_status = 'active'
        modelForm.value.api_key_credential_reason = null
    } else {
        modelForm.value.api_key_credential_id = null
        modelForm.value.api_key_credential_name = null
        modelForm.value.api_key_credential_status = null
        modelForm.value.api_key_credential_reason = null
    }
    if (item) credentialStatusContextKey.value = currentCredentialTargetKey.value
    apiKeyNeedsAttention.value = false
}

/** 凭据来源的同步前置检查：没选或已失效就不允许测试/发现/保存。 */
const ensureApiKeySourceReady = (): boolean => {
    if (apiKeySource.value !== 'credential') return true
    if (!apiKeyCredentialId.value) {
        apiKeyNeedsAttention.value = true
        showToast('请选择一条用于模型的凭据，或切回「手动输入」', 'warning')
        return false
    }
    if (!apiKeyCredentialUsable.value) {
        apiKeyNeedsAttention.value = true
        showToast(apiKeyCredentialInvalidReason.value || '所选凭据不可用，请重新选择', 'warning')
        return false
    }
    return true
}

const handleProviderChange = () => {
    const provider = String(modelForm.value.provider || '')
    const currentUrl = String(modelForm.value.api_base_url || '').trim()
    const previousDefault = providerDefaultBaseUrls[lastProvider.value]
    if (!currentUrl || (previousDefault && currentUrl === previousDefault)) {
        modelForm.value.api_base_url = providerDefaultBaseUrls[provider] || ''
    }
    lastProvider.value = provider
}

const fetchModels = async () => {
    loadingModels.value = true
    try {
        // 模型管理列表需要「关系」计数胶囊：一次性带回每个模型的引用总数
        const res = await modelApi.list(undefined, true, true)
        models.value = res.data
    } catch (e: any) {
        showToast('获取模型列表失败', 'error')
    } finally {
        loadingModels.value = false
    }
}

const loadModelReferences = async (model: AIModel) => {
    try {
        const response = await modelApi.references(model.id)
        pendingModelReferences.value = response.data
    } catch (e: any) {
        pendingModelReferences.value = []
        showToast('读取模型引用关系失败，将继续显示确认提示', 'warning')
    }
}

const openModelUsage = async (model: AIModel) => {
    usageModel.value = model
    usageReferences.value = []
    modelUsageError.value = ''
    showModelUsage.value = true
    loadingModelUsage.value = true
    try {
        const response = await modelApi.references(model.id)
        if (usageModel.value?.id === model.id) {
            usageReferences.value = response.data
        }
    } catch (e: any) {
        modelUsageError.value = e.response?.data?.detail || e.message || '读取模型使用关系失败'
    } finally {
        if (usageModel.value?.id === model.id) {
            loadingModelUsage.value = false
        }
    }
}

const closeModelUsage = () => {
    showModelUsage.value = false
    usageModel.value = null
    usageReferences.value = []
    modelUsageError.value = ''
}

const requestStatusChange = async (model: AIModel) => {
    pendingStatusModel.value = model
    pendingStatusValue.value = !model.is_active
    pendingModelReferences.value = []
    if (model.is_active) {
        await loadModelReferences(model)
    }
    showStatusConfirm.value = true
}

const referenceWarning = (action: string) => {
    if (!pendingModelReferences.value.length) return ''
    // 运行时配置引用与角色/用户白名单的影响不同：前者会导致运行时无法调用，
    // 后者只是从对应成员的聊天候选中消失，分开提示避免管理员误以为要清空白名单。
    const whitelistCount = pendingModelReferences.value.filter((reference) =>
        reference.kind === 'role_whitelist' || reference.kind === 'user_whitelist').length
    const configCount = pendingModelReferences.value.length - whitelistCount
    const parts: string[] = []
    if (configCount > 0) {
        parts.push(`${configCount} 个运行时配置引用此模型，${action}后运行时将无法调用`)
    }
    if (whitelistCount > 0) {
        parts.push(`${whitelistCount} 个角色/用户白名单包含此模型，${action}后将不再出现在对应成员的聊天候选中`)
    }
    return `\n\n注意：${parts.join('；')}。请先切换相关配置${whitelistCount > 0 ? '或调整角色/用户白名单' : ''}。`
}

const modelReferenceDetails = computed(() => pendingModelReferences.value.map((reference) =>
    `${reference.label}（${reference.detail}）`
))

const closeStatusConfirm = () => {
    showStatusConfirm.value = false
    pendingStatusModel.value = null
    pendingModelReferences.value = []
}

const confirmStatusChange = async () => {
    const model = pendingStatusModel.value
    if (!model) return
    try {
        await modelApi.update(model.id, { is_active: pendingStatusValue.value })
        showToast(pendingStatusValue.value ? '模型已启用' : '模型已禁用', 'success')
        closeStatusConfirm()
        emit('models-changed')
        await fetchModels()
    } catch (e: any) {
        showToast(`状态更新失败: ${e.response?.data?.message || e.response?.data?.detail || e.message}`, 'error')
    }
}

const discoverProviderModels = async () => {
    const provider = String(modelForm.value.provider || '')
    if (provider === 'azure') {
        showToast('Azure OpenAI 请手工填写部署名称', 'warning')
        return
    }
    // 这条接口不会回退到系统默认密钥；对需要 Key 的供应商，空 Key 会 401，
    // 先在表单里拦下来，比让用户读完一整段供应商返回的 "Invalid token" 再回到第一步要快。
    if (apiKeySource.value === 'credential') {
        if (!ensureApiKeySourceReady()) return
    } else if (manualKeyRequiredAfterCredentialSwitch.value) {
        showToast('已解除凭据引用，请填写新的 API Key 再加载模型列表', 'warning')
        apiKeyNeedsAttention.value = true
        apiKeyInputRef.value?.focus()
        return
    } else if (apiKeyMissing.value && providerRequiresApiKey.value) {
        showToast(
            clonedFromModelName.value
                ? '复制出来的配置没有密钥，请先填写原模型的 API Key 再加载模型列表'
                : '请先填写 API Key 再加载模型列表（留空不会使用系统默认密钥）',
            'warning',
        )
        apiKeyNeedsAttention.value = true
        apiKeyInputRef.value?.focus()
        return
    }
    if (!ensureCustomHeadersValid()) return
    const sessionSeq = modalSessionSeq
    const opSeq = ++diagnosticOpSeq
    const reqSeq = ++discoverReqSeq
    loadingDiscoveredModels.value = true
    showProviderMenu.value = false
    showModelPicker.value = false
    clearDiagnostics()
    try {
        const response = await modelApi.discover({
            provider,
            type: modelForm.value.type,
            api_base_url: modelForm.value.api_base_url,
            api_key: apiKeySource.value === 'manual' ? modelForm.value.api_key : undefined,
            api_key_credential_id: apiKeySource.value === 'credential' ? apiKeyCredentialId.value : undefined,
            model_config_id: switchedFromCredentialToManual.value ? undefined : modelForm.value.id,
            custom_headers: customHeadersPayload.value,
        })
        if (sessionSeq !== modalSessionSeq || reqSeq !== discoverReqSeq || !showModelModal.value) return
        discoveredModels.value = response.data.models || []
        discoveredModelQuery.value = ''
        if (opSeq === diagnosticOpSeq) {
            showDiagnosticSteps(response.data.steps)
            openDiagnosticToast({
                title: '加载模型列表成功',
                ok: true,
                autoDismiss: true,
                summary: `${discoveredModels.value.length} 个模型 · ${diagnosticTotalMs(diagnosticSteps.value)}ms`,
            })
        }
        showModelPicker.value = true
        await nextTick()
        if (sessionSeq !== modalSessionSeq || reqSeq !== discoverReqSeq || !showModelModal.value) return
        updateModelPickerPlacement()
        if (!discoveredModels.value.length) {
            showToast('供应商没有返回可用模型', 'warning')
        }
    } catch (e: any) {
        if (sessionSeq !== modalSessionSeq || reqSeq !== discoverReqSeq || !showModelModal.value) return
        if (opSeq === diagnosticOpSeq) {
            showModalError('加载模型列表失败', providerErrorMessage(e), providerErrorSteps(e))
        }
    } finally {
        if (sessionSeq === modalSessionSeq && reqSeq === discoverReqSeq) {
            loadingDiscoveredModels.value = false
        }
    }
}

const selectDiscoveredModel = (option: AIModelOption) => {
    if (modelForm.value.model_id !== option.model_id) {
        modelForm.value.model_id = option.model_id
        invalidateModelProtocolTestState()
    }
    if (!String(modelForm.value.name || '').trim()) {
        modelForm.value.name = option.name || option.model_id
    }
    // 按模型名推断后只对「不填就用不了」的类型（向量 / 语音）自动填；
    // 多模态与 LLM 常被直接当对话模型用，只标徽章不擅自改类型。
    const guess = inferModelType(option.model_id)
    if (shouldAutoFillModelType(guess) && !typeTouched.value) {
        if (modelForm.value.type !== guess.type) {
            modelForm.value.type = guess.type
            invalidateModelProtocolTestState()
        }
        typeAutoFilled.value = true
    } else if (!typeTouched.value && typeAutoFilled.value) {
        // 先误选 STT/Embedding 被自动切类型后，改选普通模型时自动恢复弹窗初始类型
        if (modelForm.value.type !== initialModelType.value) {
            modelForm.value.type = initialModelType.value
            invalidateModelProtocolTestState()
        }
        typeAutoFilled.value = false
    }
    discoveredModelQuery.value = ''
    showModelPicker.value = false
}

/** 类型 → 角色角标色板；与 `modelRoleBadgeClass()` 的 tone 取值一一对应。 */
const DISCOVERED_TYPE_TONE: Record<ModelTypeGuess, 'primary' | 'violet' | 'emerald' | 'cyan'> = {
    llm: 'primary',
    multimodal: 'violet',
    embedding: 'emerald',
    stt: 'cyan',
}

/**
 * 发现列表的视图模型：每行只推断一次，模板直接取用。
 *
 * 直接在模板里调函数会让每行渲染触发 3 次正则（label / tone / title 各一次），
 * 30+ 模型时是无谓重复。
 */
const discoveredModelOptions = computed(() =>
    filteredDiscoveredModels.value.map((option) => {
        const guess = inferModelType(option.model_id)
        return {
            ...option,
            typeLabel: formatModelTypeLabel(guess.type),
            typeTone: DISCOVERED_TYPE_TONE[guess.type],
            typeTitle: guess.matched
                ? `按模型名推断：${guess.reason}（可手动修改）`
                : '未命中推断规则，按默认 LLM 处理',
        }
    }),
)

const MODEL_PICKER_ESTIMATED_HEIGHT = 240
const MODEL_PICKER_GAP = 8

/** 找到锚点所在的滚动容器（模型抽屉的 overflow-y-auto 内容区）。 */
const findScrollContainer = (el: HTMLElement | null): HTMLElement | null => {
    let node = el?.parentElement || null
    while (node) {
        const overflowY = window.getComputedStyle(node).overflowY
        if (overflowY === 'auto' || overflowY === 'scroll') return node
        node = node.parentElement
    }
    return null
}

/**
 * 依据可用空间决定候选模型面板的展开方向：
 * 默认向下；下方放不下且上方空间更大时改为向上，避免被抽屉底部裁掉。
 */
const updateModelPickerPlacement = () => {
    if (!showModelPicker.value) return
    const anchor = modelPickerAnchorRef.value
    if (!anchor) return
    const rect = anchor.getBoundingClientRect()
    const container = findScrollContainer(anchor)
    const bounds = container
        ? container.getBoundingClientRect()
        : { top: 0, bottom: window.innerHeight }
    const spaceBelow = bounds.bottom - rect.bottom - MODEL_PICKER_GAP
    const spaceAbove = rect.top - bounds.top - MODEL_PICKER_GAP
    modelPickerOpenUp.value =
        spaceBelow < MODEL_PICKER_ESTIMATED_HEIGHT && spaceAbove > spaceBelow
}

const handleWindowResize = () => {
    closeModelActionMenu()
    if (!showModelPicker.value) return
    updateModelPickerPlacement()
}

const handleWindowScroll = (event: Event) => {
    closeModelActionMenu()
    if (!showModelPicker.value) return
    const target = event.target
    if (target instanceof Node && modelPickerMenuRef.value?.contains(target)) {
        return
    }
    updateModelPickerPlacement()
}

const testModel = async (model: AIModel) => {
    testingModelId.value = model.id
    const startedAt = performance.now()
    try {
        const res = await modelApi.testConnection(model.id)
        const elapsedMs = Math.max(1, Math.round(performance.now() - startedAt))
        if (res.data.status === 'success') {
            modelPingStatus.value = { ...modelPingStatus.value, [model.id]: { ok: true, ms: elapsedMs } }
            showToast(`${model.name}: ${res.data.message}`, 'success')
        } else {
            const msg = String(res.data.message || '未知原因')
            modelPingStatus.value = {
                ...modelPingStatus.value,
                [model.id]: { ok: false, message: msg, steps: Array.isArray((res.data as any).steps) ? (res.data as any).steps : [] },
            }
            showToast({
                type: 'error',
                title: `${model.name}：连接失败`,
                description: msg,
                duration: 8000,
            })
        }
    } catch (e: any) {
        const msg = providerErrorMessage(e)
        modelPingStatus.value = {
            ...modelPingStatus.value,
            [model.id]: { ok: false, message: msg, steps: providerErrorSteps(e) },
        }
        showToast({
            type: 'error',
            title: `${model.name}：测试请求失败`,
            description: msg,
            duration: 8000,
        })
    } finally {
        testingModelId.value = null
    }
}

const openModelDiagnostic = (model: AIModel) => {
    const ping = modelPingStatus.value[model.id]
    openModelModal(model)
    if (ping && !ping.ok) {
        modalError.value = ping.message || '连接测试失败'
        diagnosticSteps.value = ping.steps || []
        openDiagnosticToast({
            title: `${model.name}：连接测试失败`,
            ok: false,
            autoDismiss: false,
            summary: modalError.value,
            expanded: true,
        })
    }
}

const normalizeOptionalInt = (val: any): number | null => {
    if (val === null || val === undefined || val === '' || (typeof val === 'number' && isNaN(val))) {
        return null
    }
    const parsed = parseInt(String(val), 10)
    return isNaN(parsed) || parsed <= 0 ? null : parsed
}

type ModelApiProtocolProbeStatus = 'queued' | 'pending' | 'ok' | 'error'
interface ModelApiProtocolProbeResult {
    status: ModelApiProtocolProbeStatus
    httpStatus: number | null
    elapsedMs: number | null
    message: string
}
type ModelApiProtocolProbeMap = Record<ModelApiProtocol, ModelApiProtocolProbeResult>

const modelApiProtocolOptions: Array<{
    value: ModelApiProtocol
    label: string
    endpoint: string
    isDefault?: boolean
}> = [
    {
        value: 'chat_completions',
        label: 'Chat Completions',
        endpoint: '/chat/completions',
        isDefault: true,
    },
    { value: 'responses', label: 'Responses', endpoint: '/responses' },
]

const modelApiProtocolProbe = ref<ModelApiProtocolProbeMap | null>(null)
const modelApiProtocolProbing = ref(false)
let modelApiProtocolProbeSeq = 0

const isChatProtocolModelType = (type?: string | null): boolean => (
    type === 'llm' || type === 'multimodal'
)
const modelSupportsApiProtocol = computed(() => (
    isChatProtocolModelType(modelForm.value.type)
))
const effectiveModelApiProtocol = computed<ModelApiProtocol>(() => (
    modelSupportsApiProtocol.value && modelForm.value.api_protocol === 'responses'
        ? 'responses'
        : 'chat_completions'
))

const formatModelApiProtocolLabel = (value: unknown): string => (
    value === 'responses' ? 'Responses' : 'Chat Completions'
)
const modelProtocolBadgeClass = (model: AIModel): string => (
    model.api_protocol === 'responses'
        ? 'border-blue-200 bg-blue-50 text-blue-700'
        : 'border-gray-200 bg-gray-50 text-gray-600'
)

const formatModelApiProtocolProbeElapsed = (elapsedMs: number | null): string => {
    if (elapsedMs === null) return ''
    if (elapsedMs >= 1000) return `${(elapsedMs / 1000).toFixed(2)} s`
    return `${Math.max(1, Math.round(elapsedMs))} ms`
}

const formatModelApiProtocolProbeStatusNote = (httpStatus: number | null): string => {
    if (httpStatus === 400) return '请求被拒'
    if (httpStatus === 401) return '鉴权拒绝'
    if (httpStatus === 403) return '无权访问'
    if (httpStatus === 404) return '接口不存在'
    if (httpStatus === 405) return '方法不允许'
    if (httpStatus === 429) return '请求过于频繁'
    if (httpStatus === 501) return '未实现'
    if (httpStatus !== null && httpStatus >= 500) return '服务端错误'
    return ''
}

const resetModelApiProtocolProbe = () => {
    modelApiProtocolProbeSeq += 1
    modelApiProtocolProbing.value = false
    modelApiProtocolProbe.value = null
}

const modelApiProtocolProbeContextKey = computed(() => JSON.stringify([
    String(modelForm.value.provider || ''),
    String(modelForm.value.type || ''),
    String(modelForm.value.model_id || '').trim(),
    String(modelForm.value.api_base_url || '').trim(),
    apiKeySource.value,
    apiKeySource.value === 'manual'
        ? String(modelForm.value.api_key || '')
        : apiKeyCredentialId.value,
    normalizeOptionalInt(modelForm.value.context_size),
    normalizeOptionalInt(modelForm.value.max_output_tokens),
    normalizeTemperature(modelForm.value.temperature),
    switchedFromCredentialToManual.value,
    modelThinkingTestPayload(),
    customHeadersPayload.value,
]))

watch(modelApiProtocolProbeContextKey, () => {
    if (modelApiProtocolProbe.value !== null || modelApiProtocolProbing.value) {
        resetModelApiProtocolProbe()
    }
    if (!suppressModelTestInvalidation) {
        invalidateModelProtocolTestState()
    }
})

const modelApiProtocolProbeRows = computed(() => {
    const results = modelApiProtocolProbe.value
    return modelApiProtocolOptions.map((option) => {
        const result = results?.[option.value] ?? null
        let dotText = ''
        let resultText = '未检测'
        if (result) {
            if (result.status === 'queued') {
                resultText = '等待中…'
            } else if (result.status === 'pending') {
                resultText = '请求中…'
            } else if (result.status === 'ok') {
                dotText = '✓'
                const elapsed = formatModelApiProtocolProbeElapsed(result.elapsedMs)
                resultText = `200${elapsed ? ` · ${elapsed}` : ''}`
            } else {
                dotText = '×'
                const statusCode = result.httpStatus !== null
                    ? String(result.httpStatus)
                    : '失败'
                const note = formatModelApiProtocolProbeStatusNote(result.httpStatus)
                const elapsed = formatModelApiProtocolProbeElapsed(result.elapsedMs)
                resultText = `${statusCode}${note ? ` · ${note}` : ''}${elapsed ? ` · ${elapsed}` : ''}`
            }
        }
        const errorSummary = result?.status === 'error'
            ? String(result.message || '').replace(/\s+/g, ' ').trim().slice(0, 400)
            : ''
        return { ...option, result, dotText, resultText, errorSummary }
    })
})

const modelApiProtocolProbeMeta = computed(() => {
    const result = modelApiProtocolProbe.value
    if (!result) return ''
    if (modelApiProtocolProbing.value) return '检测中…'
    const totalElapsed = (
        (result.chat_completions.elapsedMs ?? 0)
        + (result.responses.elapsedMs ?? 0)
    )
    return `本次检测 · 2 个协议 · 共 ${formatModelApiProtocolProbeElapsed(totalElapsed)}`
})

const modelApiProtocolProbeVerdict = computed(() => {
    const result = modelApiProtocolProbe.value
    if (!result) return null
    return resolveModelApiProtocolProbeVerdict(
        result,
        modelForm.value.api_protocol === 'responses' ? 'responses' : 'chat_completions',
        modelApiProtocolProbing.value,
    )
})

const savedEditTestContextSnapshot = ref('')
const latestEditTestOutcome = ref<{
    snapshot: string
    ping: { ok: true; ms: number } | { ok: false; message: string; steps: ModelDiagnosticStep[] }
} | null>(null)
const currentEditTestContextSnapshot = computed(() => JSON.stringify([
    modelApiProtocolProbeContextKey.value,
    effectiveModelApiProtocol.value,
]))

const modelDiscoverContextKey = computed(() => JSON.stringify([
    String(modelForm.value.provider || ''),
    String(modelForm.value.type || ''),
    String(modelForm.value.api_base_url || '').trim(),
    apiKeySource.value,
    apiKeySource.value === 'manual'
        ? String(modelForm.value.api_key || '')
        : apiKeyCredentialId.value,
    switchedFromCredentialToManual.value,
    customHeadersPayload.value,
]))

watch(modelDiscoverContextKey, () => {
    if (!suppressModelTestInvalidation && loadingDiscoveredModels.value) {
        discoverReqSeq += 1
        loadingDiscoveredModels.value = false
    }
})

/** 协议选择变了，之前那次测试/诊断针对的是旧协议，不能继续当作当前结论。 */
const invalidateModelProtocolTestState = () => {
    clearDiagnostics()
    testedInCurrentEdit.value = false
    latestEditTestOutcome.value = null
    diagnosticOpSeq += 1
    testReqSeq += 1
    testingFormModel.value = false
}

const handleModelTypeChange = () => {
    typeTouched.value = true
    invalidateModelProtocolTestState()
}

const detectModelApiProtocols = async () => {
    if (modelApiProtocolProbing.value || testingFormModel.value || savingModel.value) return
    const modelType = String(modelForm.value.type || '')
    if (isNonChatModelType(modelType)) return
    const modelId = String(modelForm.value.model_id || '').trim()
    if (!modelId) {
        showToast('请先填写模型 ID', 'warning')
        return
    }
    if (apiKeySource.value === 'credential') {
        if (!ensureApiKeySourceReady()) return
    } else if (manualKeyRequiredAfterCredentialSwitch.value) {
        showToast('已解除凭据引用，请填写新的 API Key 再检测', 'warning')
        return
    }
    if (!ensureCustomHeadersValid()) return

    const sessionSeq = modalSessionSeq
    const opSeq = ++modelApiProtocolProbeSeq
    modelApiProtocolProbing.value = true
    modelApiProtocolProbe.value = {
        chat_completions: { status: 'pending', httpStatus: null, elapsedMs: null, message: '' },
        responses: { status: 'queued', httpStatus: null, elapsedMs: null, message: '' },
    }

    const editingId = modelForm.value.id
    const protocols: ModelApiProtocol[] = ['chat_completions', 'responses']
    try {
        for (const protocol of protocols) {
            const currentBeforeRequest: ModelApiProtocolProbeMap | null = modelApiProtocolProbe.value
            if (currentBeforeRequest) {
                modelApiProtocolProbe.value = {
                    ...currentBeforeRequest,
                    [protocol]: {
                        status: 'pending',
                        httpStatus: null,
                        elapsedMs: null,
                        message: '',
                    },
                }
            }
            const startedAt = performance.now()
            let outcome: ModelApiProtocolProbeResult
            try {
                const response = await modelApi.testConfig({
                    provider: String(modelForm.value.provider || 'openai'),
                    type: modelType,
                    model_id: modelId,
                    api_base_url: modelForm.value.api_base_url,
                    api_key: apiKeySource.value === 'manual' ? modelForm.value.api_key : undefined,
                    api_key_credential_id: apiKeySource.value === 'credential' ? apiKeyCredentialId.value : undefined,
                    context_size: normalizeOptionalInt(modelForm.value.context_size),
                    max_output_tokens: normalizeOptionalInt(modelForm.value.max_output_tokens),
                    temperature: normalizeTemperature(modelForm.value.temperature),
                    model_config_id: switchedFromCredentialToManual.value ? undefined : editingId,
                    api_protocol: protocol,
                    custom_headers: customHeadersPayload.value,
                    ...modelThinkingTestPayload(),
                })
                const data = response.data
                outcome = {
                    status: data.status === 'success' ? 'ok' : 'error',
                    httpStatus: typeof data.http_status === 'number' ? data.http_status : null,
                    elapsedMs: Math.max(1, Math.round(performance.now() - startedAt)),
                    message: data.status === 'success' ? '' : String(data.message || ''),
                }
            } catch (e: any) {
                outcome = {
                    status: 'error',
                    // 这里只可能是平台 / 网关的请求错误，不能当作上游协议证据。
                    httpStatus: null,
                    elapsedMs: Math.max(1, Math.round(performance.now() - startedAt)),
                    message: providerErrorMessage(e),
                }
            }
            if (
                sessionSeq !== modalSessionSeq
                || opSeq !== modelApiProtocolProbeSeq
                || !showModelModal.value
            ) return
            const current: ModelApiProtocolProbeMap | null = modelApiProtocolProbe.value
            if (!current) return
            modelApiProtocolProbe.value = { ...current, [protocol]: outcome }
        }
    } finally {
        if (sessionSeq === modalSessionSeq && opSeq === modelApiProtocolProbeSeq) {
            modelApiProtocolProbing.value = false
        }
    }

    const result = modelApiProtocolProbe.value
    if (!result) return
    const switchTo = resolveModelApiProtocolSwitch(result)
    if (switchTo && modelForm.value.api_protocol !== switchTo) {
        modelForm.value.api_protocol = switchTo
        invalidateModelProtocolTestState()
    }
}

const testCurrentModel = async () => {
    if (modelApiProtocolProbing.value) return
    const modelId = String(modelForm.value.model_id || '').trim()
    const modelType = String(modelForm.value.type || '')
    const supportsProtocolAtRequest = modelType === 'llm' || modelType === 'multimodal'
    if (modelType === 'stt' && sttProviderUnsupported.value) {
        showToast('当前供应商不支持语音识别，请更换供应商后再测试', 'warning')
        return
    }
    if (!modelId) {
        showToast('请先填写模型 ID', 'warning')
        return
    }
    // 不阻断测试（同供应商确实可以复用系统默认密钥），但先说清这次用的是哪把 Key，
    // 否则 401 会被当成「Key 填错了」。
    if (apiKeySource.value === 'credential') {
        if (!ensureApiKeySourceReady()) return
    } else if (manualKeyRequiredAfterCredentialSwitch.value) {
        showToast('已解除凭据引用，请填写新的 API Key 再测试', 'warning')
        return
    } else if (apiKeyMissing.value) {
        showToast(
            !providerRequiresApiKey.value
                ? modelTypeTestUsesSystemDefaultKey.value
                    ? '未填写 API Key：该供应商通常可留空；若配置了系统默认密钥，本次测试会回退使用，否则会失败'
                    : '未填写 API Key：该供应商通常可留空，本次测试将不带鉴权头'
                : modelTypeTestUsesSystemDefaultKey.value
                    ? '未填写 API Key：本次测试会退回系统默认密钥，通常与当前供应商不匹配'
                    : '未填写 API Key：本次测试不会使用系统默认密钥，请填写后再测试',
            'warning',
        )
    }
    if (!ensureCustomHeadersValid()) return
    const protocolAtRequest: ModelApiProtocol = effectiveModelApiProtocol.value
    const sessionSeq = modalSessionSeq
    const opSeq = ++diagnosticOpSeq
    const reqSeq = ++testReqSeq
    testingFormModel.value = true
    clearDiagnostics()
    const startedAt = performance.now()
    const editingId = modelForm.value.id
    const testSnapshotAtRequest = currentEditTestContextSnapshot.value
    const isTestingSavedSnapshot =
        Boolean(editingId)
        && savedEditTestContextSnapshot.value !== ''
        && savedEditTestContextSnapshot.value === testSnapshotAtRequest
    try {
        const response = await modelApi.testConfig({
            provider: String(modelForm.value.provider || 'openai'),
            type: modelType,
            model_id: modelId,
            api_base_url: modelForm.value.api_base_url,
            api_key: apiKeySource.value === 'manual' ? modelForm.value.api_key : undefined,
            api_key_credential_id: apiKeySource.value === 'credential' ? apiKeyCredentialId.value : undefined,
            context_size: normalizeOptionalInt(modelForm.value.context_size),
            max_output_tokens: normalizeOptionalInt(modelForm.value.max_output_tokens),
            temperature: normalizeTemperature(modelForm.value.temperature),
            model_config_id: switchedFromCredentialToManual.value ? undefined : editingId,
            api_protocol: protocolAtRequest,
            custom_headers: customHeadersPayload.value,
            ...modelThinkingTestPayload(),
        })
        const elapsedMs = Math.max(1, Math.round(performance.now() - startedAt))
        const isCurrentOp =
            sessionSeq === modalSessionSeq && opSeq === diagnosticOpSeq && showModelModal.value
        if (!isCurrentOp) return
        if (response.data.status === 'success') {
            const pingEntry = { ok: true as const, ms: elapsedMs }
            latestEditTestOutcome.value = { snapshot: testSnapshotAtRequest, ping: pingEntry }
            if (editingId && isTestingSavedSnapshot) {
                modelPingStatus.value = { ...modelPingStatus.value, [editingId]: pingEntry }
            }
            showDiagnosticSteps(response.data.steps)
            const responseNote = response.data.response ? ` · ${response.data.response}` : ''
            const protocolNote = supportsProtocolAtRequest
                ? `${formatModelApiProtocolLabel(protocolAtRequest)} · `
                : ''
            openDiagnosticToast({
                title: '测试连接成功',
                ok: true,
                autoDismiss: true,
                summary: `${protocolNote}${diagnosticTotalMs(diagnosticSteps.value)}ms${responseNote}`,
            })
            testedInCurrentEdit.value = true
        } else {
            const msg = String(response.data.message || '未知原因')
            const pingEntry = { ok: false as const, message: msg, steps: response.data.steps || [] }
            latestEditTestOutcome.value = { snapshot: testSnapshotAtRequest, ping: pingEntry }
            if (editingId && isTestingSavedSnapshot) {
                modelPingStatus.value = { ...modelPingStatus.value, [editingId]: pingEntry }
            }
            testedInCurrentEdit.value = true
            showModalError('测试连接失败', msg, response.data.steps)
        }
    } catch (e: any) {
        if (sessionSeq !== modalSessionSeq || opSeq !== diagnosticOpSeq || !showModelModal.value) return
        const msg = providerErrorMessage(e)
        const steps = providerErrorSteps(e)
        const pingEntry = { ok: false as const, message: msg, steps }
        latestEditTestOutcome.value = { snapshot: testSnapshotAtRequest, ping: pingEntry }
        if (editingId && isTestingSavedSnapshot) {
            modelPingStatus.value = { ...modelPingStatus.value, [editingId]: pingEntry }
        }
        testedInCurrentEdit.value = true
        showModalError('测试连接失败', msg, steps)
    } finally {
        if (sessionSeq === modalSessionSeq && reqSeq === testReqSeq) {
            testingFormModel.value = false
        }
    }
}

const closeModelModal = () => {
    suppressModelTestInvalidation = false
    modalSessionSeq += 1
    diagnosticOpSeq += 1
    discoverReqSeq += 1
    testReqSeq += 1
    resetModelApiProtocolProbe()
    showModelModal.value = false
    showProviderMenu.value = false
    showModelPicker.value = false
    loadingDiscoveredModels.value = false
    testingFormModel.value = false
    savingModel.value = false
    showClearManualKeyConfirm.value = false
    stopDiagnosticToastTimer()
}

const openModelModal = (model?: AIModel, isClone = false) => {
    suppressModelTestInvalidation = true
    try {
        openModelModalInternal(model, isClone)
    } catch (error) {
        suppressModelTestInvalidation = false
        throw error
    }
}

const openModelModalInternal = (model?: AIModel, isClone = false) => {
    modalSessionSeq += 1
    diagnosticOpSeq += 1
    discoverReqSeq += 1
    testReqSeq += 1
    resetModelApiProtocolProbe()
    loadingDiscoveredModels.value = false
    testingFormModel.value = false
    savingModel.value = false
    showProviderMenu.value = false
    showModelPicker.value = false
    showAdvancedModelOptions.value = false
    showApiKey.value = false
    discoveredModelQuery.value = ''
    testedInCurrentEdit.value = false
    discoveredModels.value = []
    clearDiagnostics()
    typeTouched.value = false
    if (model) {
        if (isClone) {
            isEditingModel.value = false
            clonedFromModelName.value = model.name
            apiKeyNeedsAttention.value = false
            modelForm.value = normalizeThinkingConfiguration({
                ...model, 
                id: undefined, 
                name: `${model.name} (Copy)`,
                model_id: `${model.model_id}-copy`,
                api_key: '',
                // 复制出来的是一份新配置，原模型的密钥既没带过来也不该被当作「已配置」
                has_api_key: false,
            })
        } else {
            isEditingModel.value = true
            clonedFromModelName.value = ''
            apiKeyNeedsAttention.value = false
            modelForm.value = normalizeThinkingConfiguration({ ...model, api_key: '' })
        }
    } else {
        isEditingModel.value = false
        clonedFromModelName.value = ''
        apiKeyNeedsAttention.value = false
        modelForm.value = normalizeThinkingConfiguration({
            name: '',
            model_id: '',
            provider: 'openai',
            type: 'llm',
            api_base_url: providerDefaultBaseUrls.openai,
            api_key: '',
            temperature: globalTemperature.value,
            is_active: true,
        })
    }
    customHeaderRows.value = model ? customHeaderRowsFromModel(model.custom_headers) : []
    customHeadersLoadError.value = isClone ? '' : (model?.custom_headers_error || '')
    resetModelSections()
    lastProvider.value = String(modelForm.value.provider || 'openai')
    initialModelType.value = String(modelForm.value.type || 'llm')
    apiKeySource.value = resolveApiKeySource(modelForm.value)
    apiKeySourceBeforeEdit.value = apiKeySource.value
    credentialStatusContextKey.value = currentCredentialTargetKey.value
    savedEditTestContextSnapshot.value =
        isEditingModel.value ? currentEditTestContextSnapshot.value : ''
    latestEditTestOutcome.value = null
    showClearManualKeyConfirm.value = false
    typeAutoFilled.value = false
    showModelModal.value = true
    nextTick(() => {
        modelModalEl.value?.focus()
        suppressModelTestInvalidation = false
    })
}

const cloneModel = (model: AIModel) => {
    const keepsCredential = Boolean(String(model.api_key_credential_id || '').trim())
    openModelModal(model, true)
    // 固定请求头值可能是网关令牌，不能跟随“复制配置”带到新模型/新地址；
    // 凭据绑定行只含 credential_id、{user.*} 上下文表达式只含占位符（运行时解析），
    // 都可继续保留。
    customHeaderRows.value = customHeaderRows.value.map((row) => (
        customHeaderSource(row) !== 'manual'
            ? row
            : { ...row, value: '', stashValue: '' }
    ))
    if (keepsCredential) {
        if (model.api_key_credential_status === 'unavailable') {
            showToast({
                type: 'warning',
                title: '已复制配置，但原凭据已失效',
                description: `原模型「${model.name}」引用的凭据不可用（${model.api_key_credential_reason || '请到模型管理重新选择'}）。新模型会保留这条引用，请重新选择凭据，或改为手动输入后再保存。`,
                duration: 6000,
            })
            return
        }
        showToast({
            type: 'success',
            title: '已复制配置，凭据引用一并保留',
            description: `原模型引用的系统共享凭据「${model.api_key_credential_name || model.api_key_credential_id}」会继续被新模型引用；手填 API Key 与自定义请求头的固定值不会带过去。`,
            duration: 6000,
        })
        return
    }
    showToast({
        type: 'warning',
        title: '已复制配置，但 API Key 需要重新填写',
        description: '出于安全，原模型的密钥不会带到新模型；手填 API Key 与自定义请求头的固定值同样不会复制，请填入该供应商的密钥后再「测试连接」或「加载模型列表」。',
        duration: 6000,
    })
}

const saveModel = async (skipManualKeyConfirm = false) => {
    if (savingModel.value) return
    if (modelApiProtocolProbing.value) {
        showToast('协议检测中，请等待检测完成后再保存', 'warning')
        return
    }
    if (modelForm.value.type === 'stt' && sttProviderUnsupported.value) {
        showToast('当前供应商暂不支持语音识别，请更换供应商后再保存', 'warning')
        return
    }
    if (!modelForm.value.name || !modelForm.value.model_id) {
        showToast('请填写名称和模型ID', 'warning')
        return
    }
    if (modelIdConflict.value) {
        showToast('模型 ID 已存在，请更换后再保存', 'warning')
        return
    }
    if (!ensureCustomHeadersValid()) return
    if (apiKeySource.value === 'credential' && !ensureApiKeySourceReady()) return
    if (manualKeyRequiredAfterCredentialSwitch.value) {
        // 从凭据切回手动输入时不回显任何密钥：必须重新填写，避免「以为还在用凭据」。
        showToast('已解除凭据引用，请填写新的 API Key 再保存', 'warning')
        return
    }
    if (
        !skipManualKeyConfirm
        && apiKeySource.value === 'credential'
        && apiKeyCredentialUsable.value
        && isEditingModel.value
        && modelForm.value.has_api_key
    ) {
        // 原模型的手填 Key 还在库里。后端切到凭据来源时会自动清空它，
        // 但这是不可恢复的——保存前必须让用户明确确认一次。
        showClearManualKeyConfirm.value = true
        return
    }

    const sessionSeq = modalSessionSeq
    const editingId = isEditingModel.value ? modelForm.value.id : undefined
    const wasApiKeyMissing = apiKeyMissing.value
    const wasProviderRequiresApiKey = providerRequiresApiKey.value
    const wasRuntimeUsesSystemDefaultKey = modelTypeRuntimeUsesSystemDefaultKey.value
    const savedModelType = String(modelForm.value.type || 'llm')
    savingModel.value = true
    try {
        const payload: AIModelUpdate = {
            name: modelForm.value.name,
            model_id: modelForm.value.model_id,
            api_base_url: modelForm.value.api_base_url,
            api_protocol: effectiveModelApiProtocol.value,
            context_size: normalizeOptionalInt(modelForm.value.context_size),
            max_output_tokens: normalizeOptionalInt(modelForm.value.max_output_tokens),
            temperature: normalizeTemperature(modelForm.value.temperature),
            thinking_enable: modelForm.value.thinking_enable,
            thinking_only: modelForm.value.thinking_only,
            allow_disable_thinking: modelForm.value.allow_disable_thinking,
            reasoning_effort: modelForm.value.reasoning_effort,
            supported_reasoning_efforts: modelForm.value.supported_reasoning_efforts,
            custom_headers: customHeadersPayload.value,
            is_active: modelForm.value.is_active,
        }
        if (apiKeySource.value === 'credential') {
            payload.api_key_credential_id = apiKeyCredentialId.value
        } else {
            payload.api_key = modelForm.value.api_key
            // 切回手动输入时要显式解除凭据引用；只传 api_key 不清引用会让后端保留两份来源。
            payload.api_key_credential_id = null
        }
        // Legacy rows may contain provider/type values that are no longer
        // supported. Omit unchanged legacy values so a harmless name edit can
        // still be saved; selecting a supported value submits it normally.
        if (supportedProviders.has(String(modelForm.value.provider))) {
            payload.provider = modelForm.value.provider
        }
        if (supportedTypes.has(String(modelForm.value.type))) {
            payload.type = modelForm.value.type
        }
        // 目标已变时后端要求显式 `api_key: ""` 才能清掉旧静态 Key；免 Key
        // 供应商才主动清空。必填 Key 供应商保留字段省略，让后端按「目标已变、
        // 不能沿用旧 Key」继续拦停，避免忘记重填 Key 时静默把线上 Key 保存成空。
        if (payload.api_key === '' && (canReuseSavedApiKey.value || !editingId || providerRequiresApiKey.value)) {
            delete payload.api_key
        }

        if (editingId) {
            const commitSnapshot = currentEditTestContextSnapshot.value
            const matchedOutcome =
                latestEditTestOutcome.value && latestEditTestOutcome.value.snapshot === commitSnapshot
                    ? latestEditTestOutcome.value.ping
                    : null
            await modelApi.update(editingId, payload)
            // 修改保存后：若本次编辑内测过且配置未再变更，则同步回写本次测试结果；
            // 否则清除旧连通状态避免列表残留过时结果。
            if (matchedOutcome) {
                modelPingStatus.value = { ...modelPingStatus.value, [editingId]: matchedOutcome }
            } else if (editingId in modelPingStatus.value) {
                const nextPing = { ...modelPingStatus.value }
                delete nextPing[editingId]
                modelPingStatus.value = nextPing
            }
            showToast('更新成功', 'success')
        } else {
            await modelApi.create(payload as AIModelCreate)
            if (wasApiKeyMissing) {
                showToast(
                    !wasProviderRequiresApiKey
                        ? wasRuntimeUsesSystemDefaultKey
                            ? savedModelType === 'embedding'
                                ? '创建成功，但没有填写 API Key：该供应商通常可留空；若配置了全局 Embedding / LLM 密钥，调用会回退使用，否则会失败'
                                : '创建成功，但没有填写 API Key：该供应商通常可留空；若配置了系统默认密钥，调用会回退使用，否则会失败'
                            : '创建成功，但没有填写 API Key：该供应商通常可留空，本地/无鉴权网关不受影响'
                        : wasRuntimeUsesSystemDefaultKey
                            ? savedModelType === 'embedding'
                                ? '创建成功，但没有填写 API Key：Embedding 运行时会回退到全局 Embedding / LLM 密钥，可能与该供应商不匹配'
                                : '创建成功，但没有填写 API Key：调用时会退回系统默认密钥，可能与该供应商不匹配'
                            : '创建成功，但没有填写 API Key：该模型类型不会回退到系统默认密钥，调用时可能失败',
                    'warning',
                )
            } else {
                showToast('创建成功', 'success')
            }
        }
        if (sessionSeq === modalSessionSeq && showModelModal.value) {
            closeModelModal()
        }
        emit('models-changed')
        fetchModels()
    } catch (e: any) {
        const msg = providerErrorMessage(e)
        if (sessionSeq === modalSessionSeq && showModelModal.value) {
            showModalError('保存失败', msg)
        } else {
            showToast({ type: 'error', title: '保存失败', description: msg, duration: 6000 })
        }
    } finally {
        if (sessionSeq === modalSessionSeq) {
            savingModel.value = false
        }
    }
}

const deleteModel = async (model: AIModel) => {
    pendingDeleteModel.value = model
    await loadModelReferences(model)
    showDeleteConfirm.value = true
}

const cancelClearManualKeyConfirm = () => {
    showClearManualKeyConfirm.value = false
}

const confirmClearManualKeySave = () => {
    showClearManualKeyConfirm.value = false
    void saveModel(true)
}

const closeDeleteConfirm = () => {
    showDeleteConfirm.value = false
    pendingDeleteModel.value = null
    pendingModelReferences.value = []
}

const confirmDeleteModel = async () => {
    const model = pendingDeleteModel.value
    if (!model) return
    try {
        await modelApi.delete(model.id)
        if (model.id in modelPingStatus.value) {
            const nextPing = { ...modelPingStatus.value }
            delete nextPing[model.id]
            modelPingStatus.value = nextPing
        }
        showToast('已删除', 'success')
        closeDeleteConfirm()
        emit('models-changed')
        fetchModels()
    } catch(e: any) {
        showToast('删除失败', 'error')
    }
}

const modelActionMenu = ref<{
    model: AIModel
    style: Record<string, string>
} | null>(null)
const modelActionMenuEl = ref<HTMLElement | null>(null)
let modelActionMenuTrigger: HTMLElement | null = null
const modelActionMenuItems = (): HTMLElement[] => (
    Array.from(modelActionMenuEl.value?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])
)
const closeModelActionMenu = (restoreFocus = false) => {
    const trigger = modelActionMenuTrigger
    modelActionMenu.value = null
    modelActionMenuTrigger = null
    if (restoreFocus) trigger?.focus()
}
const handleModelActionMenuKeydown = (event: KeyboardEvent) => {
    if (event.key === 'Escape' || event.key === 'Tab') {
        event.preventDefault()
        event.stopPropagation()
        closeModelActionMenu(true)
        return
    }
    const items = modelActionMenuItems()
    const currentIndex = items.indexOf(document.activeElement as HTMLElement)
    const nextIndex = resolveModelActionMenuFocusIndex(event.key, currentIndex, items.length)
    if (nextIndex === null) return
    event.preventDefault()
    items[nextIndex]?.focus()
}
const toggleModelActionMenu = (event: MouseEvent, model: AIModel) => {
    if (modelActionMenu.value?.model.id === model.id) {
        closeModelActionMenu()
        return
    }
    const trigger = event.currentTarget
    if (!(trigger instanceof HTMLElement)) return
    const rect = trigger.getBoundingClientRect()
    const gap = 6
    const menuStyle: Record<string, string> = {
        right: `${Math.max(8, window.innerWidth - rect.right)}px`,
    }
    if (window.innerHeight - rect.bottom >= 144) {
        menuStyle.top = `${rect.bottom + gap}px`
    } else {
        menuStyle.bottom = `${window.innerHeight - rect.top + gap}px`
    }
    modelActionMenuTrigger = trigger
    modelActionMenu.value = { model, style: menuStyle }
    nextTick(() => {
        modelActionMenuItems()[0]?.focus()
    })
}
const runModelAction = (action: 'edit' | 'clone' | 'delete') => {
    const model = modelActionMenu.value?.model
    closeModelActionMenu()
    if (!model) return
    if (action === 'edit') openModelModal(model)
    else if (action === 'clone') cloneModel(model)
    else deleteModel(model)
}

const closeFloatingMenus = () => {
    showProviderMenu.value = false
    showModelPicker.value = false
    closeModelActionMenu()
}

// 移动端（<768px）筛选与行操作底部抽屉状态
const showMobileModelFilterSheet = ref(false)
const mobileActionModel = ref<AIModel | null>(null)
const activeModelFilterCount = computed(() =>
    (modelProviderFilter.value !== 'all' ? 1 : 0)
    + (modelTypeFilter.value !== 'all' ? 1 : 0)
    + (modelStatusFilter.value !== 'all' ? 1 : 0),
)
const runMobileModelAction = (action: 'edit' | 'clone' | 'delete') => {
    const target = mobileActionModel.value
    mobileActionModel.value = null
    if (!target) return
    if (action === 'edit') openModelModal(target)
    else if (action === 'clone') cloneModel(target)
    else deleteModel(target)
}

// Expose refresh to parent if needed
defineExpose({ refresh: fetchModels })

const handleRegistryKeydown = (e: KeyboardEvent) => {
  if (e.key !== 'Escape') return
  if (modelActionMenu.value) {
    e.stopImmediatePropagation()
    closeModelActionMenu(true)
    return
  }
  if (showTemperatureGuide.value) {
    e.stopImmediatePropagation()
    showTemperatureGuide.value = false
    return
  }
  if (showModelPicker.value || showProviderMenu.value) {
    e.stopImmediatePropagation()
    showModelPicker.value = false
    showProviderMenu.value = false
    return
  }
  if (showModelModal.value) {
    e.stopImmediatePropagation()
    closeModelModal()
  }
}

onMounted(() => {
  fetchModels()
  fetchGlobalTemperature()
  document.addEventListener('click', closeFloatingMenus)
  window.addEventListener('keydown', handleRegistryKeydown)
  window.addEventListener('resize', handleWindowResize)
  window.addEventListener('scroll', handleWindowScroll, true)
})

onBeforeUnmount(() => {
  suppressModelTestInvalidation = false
  resetModelApiProtocolProbe()
  document.removeEventListener('click', closeFloatingMenus)
  window.removeEventListener('keydown', handleRegistryKeydown)
  window.removeEventListener('resize', handleWindowResize)
  window.removeEventListener('scroll', handleWindowScroll, true)
  stopDiagnosticToastTimer()
})
</script>

<template>
  <div class="registry-scroll h-full min-h-0 overflow-y-auto overflow-x-hidden pb-6 p-1">
      <div class="overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
         <div class="border-b border-gray-100 bg-gradient-to-b from-slate-50/50 to-white p-3 md:px-5 md:py-3.5">
            <!-- 移动端（<768px）1 行紧凑工具条：3 个筛选下拉收进 Bottom Sheet，避免 6 行竖排吃掉半屏 -->
            <div class="flex md:hidden items-center gap-1.5">
                <input
                    v-model="modelSearchQuery"
                    type="search"
                    placeholder="搜索模型名称或 ID..."
                    class="min-w-0 flex-1 rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs shadow-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                />
                <button
                    type="button"
                    class="inline-flex shrink-0 items-center gap-1 rounded-lg border px-2.5 py-2 text-xs font-medium shadow-sm transition-colors"
                    :class="activeModelFilterCount ? 'border-primary/40 bg-primary/5 text-primary' : 'border-gray-300 bg-white text-gray-700'"
                    @click="showMobileModelFilterSheet = true"
                >
                    筛选
                    <span
                        v-if="activeModelFilterCount"
                        class="inline-flex min-w-[16px] h-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-bold text-white"
                    >{{ activeModelFilterCount }}</span>
                </button>
                <button
                    v-if="canSave"
                    type="button"
                    @click="openModelModal()"
                    class="shrink-0 px-2.5 py-2 bg-primary text-white text-xs font-medium rounded-lg hover:bg-primary-dark transition-colors"
                >
                    + 添加
                </button>
            </div>

            <!-- 桌面端（md 及以上）方案 C：极简下划线类型 Tab + 32px 等高工具条 -->
            <div class="hidden md:flex md:flex-col md:gap-2.5">
                <!-- 第 1 行：标题 + 干净下划线类型 Tab + 视图切换 + 唯一主按钮 -->
                <div class="flex flex-wrap items-center justify-between gap-3 border-b border-gray-100 pb-2.5">
                    <div class="flex flex-wrap items-center gap-5">
                        <h3 class="text-[15px] font-semibold text-gray-900">AI 模型注册表</h3>
                        <div class="inline-flex items-center gap-4" role="tablist" aria-label="按模型类型筛选">
                            <button
                                v-for="tab in [
                                  { value: 'all', label: '全部', count: modelTypeCounts.all },
                                  { value: 'llm', label: 'LLM', count: modelTypeCounts.llm },
                                  { value: 'multimodal', label: '多模态', count: modelTypeCounts.multimodal },
                                  { value: 'embedding', label: 'Embedding', count: modelTypeCounts.embedding },
                                  { value: 'stt', label: '语音识别', count: modelTypeCounts.stt },
                                ]"
                                :key="`type-seg-${tab.value}`"
                                type="button"
                                role="tab"
                                :aria-selected="modelTypeFilter === tab.value"
                                class="relative inline-flex h-8 items-center gap-1.5 px-0.5 text-[13px] transition-colors cursor-pointer"
                                :class="modelTypeFilter === tab.value
                                  ? 'font-semibold text-gray-900 after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:rounded-full after:bg-primary'
                                  : 'text-gray-500 hover:text-gray-800'"
                                @click="modelTypeFilter = tab.value"
                            >
                                <span>{{ tab.label }}</span>
                                <span
                                    class="text-[11px] tabular-nums"
                                    :class="modelTypeFilter === tab.value ? 'text-primary font-semibold' : 'text-gray-400'"
                                >{{ tab.count }}</span>
                            </button>
                        </div>
                    </div>
                    <div class="flex items-center gap-2">
                        <div class="inline-flex items-center rounded-md border border-gray-200 bg-white p-0.5" role="group" aria-label="切换列表视图">
                            <button
                                type="button"
                                class="inline-flex h-7 w-7 items-center justify-center rounded transition-colors cursor-pointer"
                                :class="modelViewMode === 'table' ? 'bg-gray-100 text-gray-900' : 'text-gray-400 hover:text-gray-700'"
                                title="表格视图"
                                :aria-pressed="modelViewMode === 'table'"
                                @click="setModelViewMode('table')"
                            >
                                <TableCellsIcon class="h-4 w-4" />
                            </button>
                            <button
                                type="button"
                                class="inline-flex h-7 w-7 items-center justify-center rounded transition-colors cursor-pointer"
                                :class="modelViewMode === 'card' ? 'bg-gray-100 text-gray-900' : 'text-gray-400 hover:text-gray-700'"
                                title="卡片视图"
                                :aria-pressed="modelViewMode === 'card'"
                                @click="setModelViewMode('card')"
                            >
                                <Squares2X2Icon class="h-4 w-4" />
                            </button>
                        </div>
                        <button
                            v-if="canSave"
                            type="button"
                            @click="openModelModal()"
                            data-tour="model-add"
                            class="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-white shadow-sm transition-colors hover:bg-primary-dark cursor-pointer"
                        >
                            <PlusIcon class="h-3.5 w-3.5" />
                            <span>添加模型</span>
                        </button>
                    </div>
                </div>

                <!-- 第 2 行：32px 等高搜索 + 供应商 + 状态 + 精简统计 -->
                <div class="flex flex-wrap items-center gap-2">
                    <div class="relative w-60">
                        <MagnifyingGlassIcon class="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
                        <input
                            v-model="modelSearchQuery"
                            type="search"
                            placeholder="搜索模型名称、ID…"
                            class="h-8 w-full rounded-md border border-gray-200 bg-white pl-8 pr-2.5 text-xs text-gray-800 outline-none transition-colors focus:border-gray-400"
                        />
                    </div>
                    <select
                        v-model="modelProviderFilter"
                        class="h-8 rounded-md border border-gray-200 bg-white px-2.5 text-xs text-gray-600 outline-none transition-colors focus:border-gray-400"
                        title="按供应商筛选"
                    >
                        <option value="all">全部供应商</option>
                        <option v-for="provider in providerCatalog" :key="provider.value" :value="provider.value">{{ provider.label }}</option>
                    </select>
                    <select
                        v-model="modelStatusFilter"
                        class="h-8 rounded-md border border-gray-200 bg-white px-2.5 text-xs text-gray-600 outline-none transition-colors focus:border-gray-400"
                        title="按状态筛选"
                    >
                        <option value="all">全部状态</option>
                        <option value="active">仅已启用</option>
                        <option value="inactive">仅已停用</option>
                    </select>
                    <div class="ml-auto flex items-center gap-3.5 text-xs text-gray-500">
                        <span class="inline-flex items-center gap-1.5">
                            <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                            已启用 <b class="font-medium text-gray-800 tabular-nums">{{ activeModelsCount }}</b> / {{ models.length }}
                        </span>
                        <span v-if="failedPingCount > 0" class="inline-flex items-center gap-1.5 text-red-600">
                            <span class="h-1.5 w-1.5 rounded-full bg-red-500"></span>
                            连通异常 <b class="font-medium tabular-nums">{{ failedPingCount }}</b>
                        </span>
                    </div>
                </div>

                <!-- 已选筛选条件 Chips（克制浅灰） -->
                <div v-if="activeFilterChips.length" class="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span
                        v-for="chip in activeFilterChips"
                        :key="`chip-${chip.key}`"
                        class="inline-flex items-center gap-1 rounded border border-gray-200 bg-gray-50 px-2 py-0.5 font-medium text-gray-700"
                    >
                        <span>{{ chip.label }}</span>
                        <button
                            type="button"
                            class="text-gray-400 transition-colors hover:text-gray-700 cursor-pointer"
                            :aria-label="`移除筛选 ${chip.label}`"
                            @click="chip.clear()"
                        >
                            <XMarkIcon class="h-3 w-3" />
                        </button>
                    </span>
                    <button
                        type="button"
                        class="ml-1 text-xs text-gray-400 transition-colors hover:text-gray-700 cursor-pointer"
                        @click="clearModelFilters"
                    >清空全部</button>
                </div>
            </div>
         </div>
         
         <div v-if="loadingModels && models.length === 0" class="p-8 text-center text-gray-400">加载中...</div>
         <div v-else class="relative">
         <div
            v-if="loadingModels"
            class="pointer-events-none absolute inset-0 z-10 bg-white/45"
            aria-busy="true"
            aria-label="正在刷新模型列表"
         ></div>

         <!-- 移动端（<768px）模型卡片流：告别 1080px 宽表与粘性遮挡列 -->
         <div class="md:hidden p-2.5 space-y-2.5 bg-gray-50/50">
            <div v-if="filteredModels.length === 0" class="py-10 text-center text-gray-400 text-xs">
                {{ hasModelFilters ? '暂无匹配模型' : '暂无模型配置' }}
            </div>
            <div
                v-for="m in filteredModels"
                :key="`mobile-model-${m.id}`"
                class="rounded-xl border border-gray-200/80 overflow-hidden shadow-[0_1px_2px_rgba(15,23,42,0.03)]"
                :class="m.is_active ? 'bg-white' : 'bg-gray-50/70'"
            >
                <div class="p-3.5">
                    <div class="flex items-start justify-between gap-2.5">
                        <div class="min-w-0 flex-1">
                            <div class="flex flex-wrap items-center gap-1.5">
                                <span
                                    class="text-sm font-semibold break-all leading-snug"
                                    :class="m.is_active ? 'text-gray-900' : 'text-gray-500'"
                                >{{ m.name }}</span>
                                <span
                                    v-for="badge in getModelSystemRoleBadges(m, systemDefaultModels)"
                                    :key="`m-${m.id}-role-${badge.text}`"
                                    class="rounded px-1.5 py-0.5 text-[10px] font-medium leading-none" :class="modelRoleBadgeClass(badge.tone)"
                                >{{ badge.text }}</span>
                            </div>
                            <div class="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-gray-500">
                                <span>{{ providerLabels[m.provider] || m.provider }}</span>
                                <span class="text-gray-300">·</span>
                                <span>{{ formatModelTypeLabel(m.type) }}</span>
                                <template v-if="(m.name || '').trim() !== (m.model_id || '').trim()">
                                    <span class="text-gray-300">·</span>
                                    <span class="font-mono text-gray-400 break-all">{{ m.model_id }}</span>
                                </template>
                            </div>
                            <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                                <span
                                    v-if="isChatProtocolModelType(m.type)"
                                    class="inline-flex items-center whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px] font-medium leading-tight"
                                    :class="modelProtocolBadgeClass(m)"
                                >
                                    协议 {{ formatModelApiProtocolLabel(m.api_protocol) }}
                                </span>
                                <span
                                    class="inline-flex max-w-full items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium leading-tight"
                                    :class="keySourceBadgeClass(m)"
                                    :title="modelApiKeySourceTitle(m)"
                                >
                                    <KeyIcon class="h-3 w-3 shrink-0" />
                                    <span class="truncate">{{ modelApiKeySourceLabel(m) }}</span>
                                </span>
                            </div>
                        </div>
                        <button
                            v-if="canSave"
                            type="button"
                            role="switch"
                            :aria-checked="m.is_active"
                            :title="m.is_active ? '禁用模型' : '启用模型'"
                            class="inline-flex shrink-0 items-center"
                            @click="requestStatusChange(m)"
                        >
                            <span class="status-switch" :class="m.is_active ? 'status-switch-on' : 'status-switch-off'">
                                <span class="status-switch-knob"></span>
                            </span>
                        </button>
                        <span v-else class="shrink-0 text-[11px] font-medium" :class="m.is_active ? 'text-gray-700' : 'text-gray-400'">
                            {{ m.is_active ? '启用' : '停用' }}
                        </span>
                    </div>
                    <div
                        class="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-1.5 rounded-lg px-2.5 py-2 text-[11px]"
                        :class="m.is_active ? 'bg-slate-50/90' : 'bg-gray-100/70'"
                    >
                        <div class="min-w-0">
                            <span class="block text-[10px] text-gray-400">默认温度</span>
                            <span class="mt-0.5 block font-medium tabular-nums text-gray-700">
                                {{ isNonChatModelType(m.type) ? '—' : normalizeTemperature(m.temperature).toFixed(2) }}
                            </span>
                        </div>
                        <div class="min-w-0">
                            <span class="block text-[10px] text-gray-400">思考能力</span>
                            <span class="mt-0.5 block truncate font-medium text-gray-700">
                                {{ isNonChatModelType(m.type) ? '—' : (formatThinkingSummary(m) || '标准推理') }}
                            </span>
                        </div>
                        <div class="min-w-0">
                            <span class="block text-[10px] text-gray-400">{{ m.type === 'stt' ? '识别协议' : (m.type === 'embedding' ? '上下文长度' : '上下文 / 输出') }}</span>
                            <span class="mt-0.5 block truncate font-medium tabular-nums text-gray-700">
                                <template v-if="m.type === 'stt'">{{ sttProtocolLabelFor(m.provider) }}</template>
                                <template v-else-if="m.type === 'embedding'">{{ m.context_size ? formatTokenSize(m.context_size) : '—' }}</template>
                                <template v-else>{{ m.context_size ? formatTokenSize(m.context_size) : '默认' }} / {{ m.max_output_tokens ? formatTokenSize(m.max_output_tokens) : '默认' }}</template>
                            </span>
                        </div>
                        <div class="min-w-0">
                            <span class="block text-[10px] text-gray-400">最近连通</span>
                            <span
                                v-if="modelPingStatus[m.id]?.ok"
                                class="mt-0.5 inline-flex items-center gap-1 font-medium tabular-nums text-gray-700"
                            >
                                <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                                {{ modelPingStatus[m.id]?.ms }}ms
                            </span>
                            <button
                                v-else-if="modelPingStatus[m.id] && !modelPingStatus[m.id]?.ok"
                                type="button"
                                class="mt-0.5 inline-flex items-center gap-1 font-medium text-red-600"
                                @click="openModelDiagnostic(m)"
                            >
                                <span class="h-1.5 w-1.5 rounded-full bg-red-500"></span>
                                失败 · 诊断
                            </button>
                            <span v-else class="mt-0.5 block text-gray-400">未测试</span>
                        </div>
                    </div>
                </div>
                <div v-if="canSave" class="grid grid-cols-3 divide-x divide-gray-100 border-t border-gray-100 bg-white text-xs font-medium">
                    <button
                        type="button"
                        :disabled="testingModelId === m.id"
                        class="flex items-center justify-center gap-1 py-2 text-gray-600 hover:bg-gray-50 hover:text-gray-900 disabled:opacity-50"
                        @click="testModel(m)"
                    >
                        <PlayIcon class="h-3.5 w-3.5 text-gray-400" />
                        <span>{{ testingModelId === m.id ? '测试中' : '测试' }}</span>
                    </button>
                    <button
                        type="button"
                        class="flex items-center justify-center gap-1 py-2 text-gray-600 hover:bg-gray-50 hover:text-gray-900"
                        @click="openModelUsage(m)"
                    >
                        <span>关系</span>
                        <span
                            v-if="typeof m.reference_count === 'number'"
                            class="inline-flex min-w-[1.1rem] items-center justify-center rounded-full px-1 text-[10px] font-semibold leading-4"
                            :class="m.reference_count > 0 ? 'bg-primary/5 text-primary-dark' : 'bg-gray-100 text-gray-400'"
                        >{{ m.reference_count }}</span>
                    </button>
                    <button
                        type="button"
                        class="flex items-center justify-center gap-1 py-2 text-gray-500 hover:bg-gray-50 hover:text-gray-900"
                        @click="mobileActionModel = m"
                    >
                        <span>更多</span>
                    </button>
                </div>
            </div>
         </div>

         <div class="hidden md:block overflow-x-auto">
         <!-- 桌面端卡片网格视图（方案 C：温润单色分层卡片，零花花绿绿彩色药丸） -->
         <div v-if="modelViewMode === 'card'" class="bg-slate-50/60 p-4">
            <div v-if="filteredModels.length === 0" class="py-12 text-center text-sm text-gray-400">
                {{ hasModelFilters ? '暂无匹配模型' : '暂无模型配置' }}
            </div>
            <div v-else class="grid grid-cols-1 gap-3.5 lg:grid-cols-2 xl:grid-cols-3">
                <div
                    v-for="(m, modelIndex) in filteredModels"
                    :key="`desktop-card-${m.id}`"
                    class="group flex flex-col rounded-xl border border-gray-200/80 shadow-[0_1px_2px_rgba(15,23,42,0.03)] transition-all hover:border-gray-300 hover:shadow-[0_4px_12px_rgba(15,23,42,0.05)]"
                    :class="m.is_active ? 'bg-white' : 'bg-gray-50/70'"
                >
                    <div class="flex-1 p-4">
                        <div class="flex items-start justify-between gap-3">
                            <div class="min-w-0 flex-1">
                                <div class="flex flex-wrap items-center gap-1.5">
                                    <span
                                        class="text-[14.5px] font-semibold tracking-tight break-all"
                                        :class="m.is_active ? 'text-gray-900' : 'text-gray-500'"
                                    >{{ m.name }}</span>
                                    <span
                                        v-for="badge in getModelSystemRoleBadges(m, systemDefaultModels)"
                                        :key="`card-${m.id}-role-${badge.text}`"
                                        class="rounded px-1.5 py-0.5 text-[10.5px] font-medium leading-none" :class="modelRoleBadgeClass(badge.tone)"
                                    >{{ badge.text }}</span>
                                    <button
                                        type="button"
                                        class="inline-flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded text-gray-400 opacity-0 transition-all hover:bg-gray-100 hover:text-gray-700 focus:opacity-100 group-hover:opacity-100 cursor-pointer"
                                        title="复制 Model ID"
                                        @click="copyModelId(m.model_id)"
                                    >
                                        <DocumentDuplicateIcon class="h-3.5 w-3.5" />
                                    </button>
                                </div>
                                <div class="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-gray-500">
                                    <span>{{ providerLabels[m.provider] || m.provider }}</span>
                                    <span class="text-gray-300">·</span>
                                    <span>{{ formatModelTypeLabel(m.type) }}</span>
                                    <template v-if="(m.name || '').trim() !== (m.model_id || '').trim()">
                                        <span class="text-gray-300">·</span>
                                        <span class="max-w-[180px] truncate font-mono text-[11px] text-gray-400" :title="m.model_id">{{ m.model_id }}</span>
                                    </template>
                                </div>
                                <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                                    <span
                                        v-if="isChatProtocolModelType(m.type)"
                                        class="inline-flex items-center whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px] font-medium leading-tight"
                                        :class="modelProtocolBadgeClass(m)"
                                    >
                                        协议 {{ formatModelApiProtocolLabel(m.api_protocol) }}
                                    </span>
                                    <span
                                        class="inline-flex max-w-full items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium leading-tight"
                                        :class="keySourceBadgeClass(m)"
                                        :title="modelApiKeySourceTitle(m)"
                                    >
                                        <KeyIcon class="h-3 w-3 shrink-0" />
                                        <span class="truncate">{{ modelApiKeySourceLabel(m) }}</span>
                                    </span>
                                </div>
                            </div>
                            <button
                                v-if="canSave"
                                type="button"
                                role="switch"
                                :aria-checked="m.is_active"
                                :title="m.is_active ? '点击停用' : '点击启用'"
                                class="mt-0.5 inline-flex shrink-0 items-center cursor-pointer"
                                @click="requestStatusChange(m)"
                            >
                                <span class="status-switch" :class="m.is_active ? 'status-switch-on' : 'status-switch-off'">
                                    <span class="status-switch-knob"></span>
                                </span>
                            </button>
                            <span v-else class="shrink-0 text-xs font-medium" :class="m.is_active ? 'text-gray-700' : 'text-gray-400'">
                                {{ m.is_active ? '启用' : '停用' }}
                            </span>
                        </div>

                        <!-- 温润单色 2×2 规格分区块（替代杂乱的彩色小胶囊） -->
                        <div
                            class="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 rounded-lg px-3 py-2.5 text-xs"
                            :class="m.is_active ? 'bg-slate-50/90' : 'bg-gray-100/70'"
                        >
                            <div class="min-w-0">
                                <span class="block text-[11px] text-gray-400">默认温度</span>
                                <span class="mt-0.5 block font-medium tabular-nums text-gray-700">
                                    {{ isNonChatModelType(m.type) ? '—' : normalizeTemperature(m.temperature).toFixed(2) }}
                                </span>
                            </div>
                            <div class="min-w-0">
                                <span class="block text-[11px] text-gray-400">思考能力</span>
                                <span class="mt-0.5 block truncate font-medium text-gray-700">
                                    {{ isNonChatModelType(m.type) ? '—' : (formatThinkingSummary(m) || '标准推理') }}
                                </span>
                            </div>
                            <div class="min-w-0">
                                <span class="block text-[11px] text-gray-400">{{ m.type === 'stt' ? '识别协议' : (m.type === 'embedding' ? '上下文长度' : '上下文 / 输出') }}</span>
                                <span class="mt-0.5 block truncate font-medium tabular-nums text-gray-700">
                                    <template v-if="m.type === 'stt'">{{ sttProtocolLabelFor(m.provider) }}</template>
                                    <template v-else-if="m.type === 'embedding'">{{ m.context_size ? formatTokenSize(m.context_size) : '—' }}</template>
                                    <template v-else>{{ m.context_size ? formatTokenSize(m.context_size) : '默认' }} / {{ m.max_output_tokens ? formatTokenSize(m.max_output_tokens) : '默认' }}</template>
                                </span>
                            </div>
                            <div class="min-w-0">
                                <span class="block text-[11px] text-gray-400">最近连通</span>
                                <span
                                    v-if="modelPingStatus[m.id]?.ok"
                                    class="mt-0.5 inline-flex items-center gap-1 font-medium tabular-nums text-gray-700"
                                >
                                    <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                                    {{ modelPingStatus[m.id]?.ms }}ms
                                </span>
                                <button
                                    v-else-if="modelPingStatus[m.id] && !modelPingStatus[m.id]?.ok"
                                    type="button"
                                    class="mt-0.5 inline-flex items-center gap-1 font-medium text-red-600 hover:underline cursor-pointer"
                                    @click="openModelDiagnostic(m)"
                                >
                                    <span class="h-1.5 w-1.5 rounded-full bg-red-500"></span>
                                    失败 · 诊断
                                </button>
                                <span v-else class="mt-0.5 block text-gray-400">未测试</span>
                            </div>
                        </div>
                    </div>

                    <!-- 底部克制操作栏：默认中性灰，悬停显色 -->
                    <div
                        v-if="canSave"
                        class="flex items-center justify-between gap-2 rounded-b-xl border-t border-gray-100 px-3.5 py-2 text-xs text-gray-500"
                        :data-tour="modelIndex === 0 ? 'model-row-actions' : undefined"
                    >
                        <button
                            type="button"
                            :disabled="testingModelId === m.id"
                            class="inline-flex min-w-[84px] items-center justify-center gap-1 rounded px-2 py-1 text-xs font-medium text-gray-600 transition-colors hover:bg-gray-100 hover:text-gray-900 disabled:opacity-50 cursor-pointer"
                            @click="testModel(m)"
                        >
                            <svg v-if="testingModelId === m.id" class="h-3.5 w-3.5 animate-spin text-primary" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                            </svg>
                            <PlayIcon v-else class="h-3.5 w-3.5 text-gray-400" />
                            <span>{{ testingModelId === m.id ? '测试中' : '测试连接' }}</span>
                        </button>
                        <div class="flex items-center gap-0.5">
                            <button
                                type="button"
                                class="inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-900 cursor-pointer"
                                @click="openModelUsage(m)"
                            >
                                <span>关系</span>
                                <span
                                    v-if="typeof m.reference_count === 'number'"
                                    class="inline-flex min-w-[1.1rem] items-center justify-center rounded-full px-1 text-[10px] font-semibold leading-4"
                                    :class="m.reference_count > 0 ? 'bg-primary/5 text-primary-dark' : 'bg-gray-100 text-gray-400'"
                                >{{ m.reference_count }}</span>
                            </button>
                            <button
                                type="button"
                                title="更多操作"
                                aria-haspopup="menu"
                                aria-controls="model-action-menu"
                                :aria-expanded="modelActionMenu?.model.id === m.id"
                                class="rounded p-1.5 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-800 cursor-pointer"
                                @click.stop="toggleModelActionMenu($event, m)"
                            >
                                <EllipsisHorizontalIcon class="h-4 w-4" />
                                <span class="sr-only">更多操作</span>
                            </button>
                        </div>
                    </div>
                </div>
            </div>
         </div>
         <table v-else class="w-full divide-y divide-gray-100">
            <thead class="bg-slate-50/70">
                <tr>
                    <th class="px-5 py-2.5 text-left text-xs font-medium text-gray-400">模型</th>
                    <th class="px-4 py-2.5 text-left text-xs font-medium text-gray-400 whitespace-nowrap">来源 / 类型</th>
                    <th class="px-4 py-2.5 text-left text-xs font-medium text-gray-400 whitespace-nowrap">规格</th>
                    <th class="w-[120px] min-w-[120px] px-4 py-2.5 text-left text-xs font-medium text-gray-400 whitespace-nowrap">最近连通</th>
                    <th class="w-[104px] min-w-[104px] px-4 py-2.5 text-left text-xs font-medium text-gray-400 whitespace-nowrap">状态</th>
                    <th class="min-w-[248px] px-5 py-2.5 text-right text-xs font-medium text-gray-400 whitespace-nowrap">操作</th>
                </tr>
            </thead>
            <tbody class="bg-white divide-y divide-gray-100">
                <tr v-for="(m, modelIndex) in filteredModels" :key="m.id" class="group transition-colors hover:bg-slate-50/60">
                    <td class="px-5 py-3 min-w-[220px]">
                        <div class="flex flex-col gap-0.5">
                            <div class="flex flex-wrap items-center gap-1.5">
                                <span
                                    class="text-[13.5px] font-semibold"
                                    :class="m.is_active ? 'text-gray-900' : 'text-gray-500'"
                                >{{ m.name }}</span>
                                <span
                                    v-for="badge in getModelSystemRoleBadges(m, systemDefaultModels)"
                                    :key="`${m.id}-role-${badge.text}`"
                                    class="rounded px-1.5 py-0.5 text-[10px] font-medium leading-none" :class="modelRoleBadgeClass(badge.tone)"
                                >{{ badge.text }}</span>
                                <button
                                    type="button"
                                    class="inline-flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded text-gray-400 opacity-0 transition-all hover:bg-gray-100 hover:text-gray-700 focus:opacity-100 group-hover:opacity-100 cursor-pointer"
                                    title="复制 Model ID"
                                    @click="copyModelId(m.model_id)"
                                >
                                    <DocumentDuplicateIcon class="h-3.5 w-3.5" />
                                </button>
                            </div>
                            <span
                                v-if="(m.name || '').trim() !== (m.model_id || '').trim()"
                                class="max-w-[320px] truncate font-mono text-[11.5px] text-gray-400"
                                :title="m.model_id"
                            >{{ m.model_id }}</span>
                        </div>
                    </td>
                    <td class="px-4 py-3 whitespace-nowrap text-xs text-gray-600">
                        <span class="inline-flex items-center gap-1.5">
                            <CubeIcon v-if="m.type === 'embedding'" class="h-3.5 w-3.5 text-gray-400" />
                            <span>{{ providerLabels[m.provider] || m.provider }}</span>
                            <span class="text-gray-300">·</span>
                            <span class="text-gray-500">{{ formatModelTypeLabel(m.type) }}</span>
                        </span>
                        <div class="mt-1 flex flex-wrap items-center gap-1.5">
                            <span
                                v-if="isChatProtocolModelType(m.type)"
                                class="inline-flex items-center whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px] font-medium leading-tight"
                                :class="modelProtocolBadgeClass(m)"
                            >
                                协议 {{ formatModelApiProtocolLabel(m.api_protocol) }}
                            </span>
                            <span
                                class="inline-flex max-w-[230px] items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium leading-tight"
                                :class="keySourceBadgeClass(m)"
                                :title="modelApiKeySourceTitle(m)"
                            >
                                <KeyIcon class="h-3 w-3 shrink-0" />
                                <span class="truncate">{{ modelApiKeySourceLabel(m) }}</span>
                            </span>
                        </div>
                    </td>
                    <td class="px-4 py-3 text-xs text-gray-500 tabular-nums">
                        <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                            <span v-if="!isNonChatModelType(m.type)">温度 <b class="font-medium text-gray-700">{{ normalizeTemperature(m.temperature).toFixed(2) }}</b></span>
                            <span v-if="m.type !== 'stt' && m.context_size">{{ m.type === 'embedding' ? '上下文' : '输入' }} <b class="font-medium text-gray-700">{{ formatTokenSize(m.context_size) }}</b></span>
                            <span v-if="m.type !== 'stt' && m.max_output_tokens">输出 <b class="font-medium text-gray-700">{{ formatTokenSize(m.max_output_tokens) }}</b></span>
                            <span v-if="formatThinkingSummary(m)" class="font-medium text-gray-700">{{ formatThinkingSummary(m) }}</span>
                            <span v-if="m.type === 'stt'" class="text-gray-400">语音转文字</span>
                            <span v-if="m.type === 'embedding' && !m.context_size && !m.max_output_tokens" class="text-gray-400">默认规格</span>
                        </div>
                    </td>
                    <td class="w-[120px] min-w-[120px] px-4 py-3 whitespace-nowrap text-xs">
                        <span
                            v-if="modelPingStatus[m.id]?.ok"
                            class="inline-flex items-center gap-1.5 font-medium tabular-nums text-gray-700"
                        >
                            <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                            {{ modelPingStatus[m.id]?.ms }}ms
                        </span>
                        <button
                            v-else-if="modelPingStatus[m.id] && !modelPingStatus[m.id]?.ok"
                            type="button"
                            class="inline-flex items-center gap-1.5 font-medium text-red-600 hover:underline cursor-pointer"
                            title="点击打开编辑抽屉查看分步诊断详情"
                            @click="openModelDiagnostic(m)"
                        >
                            <span class="h-1.5 w-1.5 rounded-full bg-red-500"></span>
                            失败 · 诊断
                        </button>
                        <span v-else class="text-gray-400">未测试</span>
                    </td>
                    <td class="w-[104px] min-w-[104px] px-4 py-3 whitespace-nowrap">
                        <button
                            v-if="canSave"
                            type="button"
                            role="switch"
                            :aria-checked="m.is_active"
                            :title="m.is_active ? '禁用模型' : '启用模型'"
                            class="inline-flex items-center gap-2 cursor-pointer"
                            @click="requestStatusChange(m)"
                        >
                            <span class="status-switch" :class="m.is_active ? 'status-switch-on' : 'status-switch-off'">
                                <span class="status-switch-knob"></span>
                            </span>
                            <span class="text-xs font-medium" :class="m.is_active ? 'text-gray-700' : 'text-gray-400'">{{ m.is_active ? '启用' : '停用' }}</span>
                        </button>
                        <span v-else class="text-xs font-medium" :class="m.is_active ? 'text-gray-700' : 'text-gray-400'">{{ m.is_active ? '启用' : '停用' }}</span>
                    </td>
                    <td class="px-5 py-3 whitespace-nowrap text-right text-xs font-medium">
                        <div v-if="canSave" class="flex items-center justify-end gap-0.5" :data-tour="modelIndex === 0 ? 'model-row-actions' : undefined">
                            <button
                                type="button"
                                @click="testModel(m)"
                                :disabled="testingModelId === m.id"
                                title="测试连接"
                                class="inline-flex w-[72px] shrink-0 items-center justify-center gap-1 whitespace-nowrap rounded px-2 py-1 text-xs font-medium text-gray-600 transition-colors hover:bg-gray-100 hover:text-gray-900 disabled:opacity-50 cursor-pointer"
                            >
                                <svg v-if="testingModelId === m.id" class="animate-spin h-3.5 w-3.5 text-primary" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                                </svg>
                                <PlayIcon v-else class="h-3.5 w-3.5 text-gray-400" />
                                <span>{{ testingModelId === m.id ? '测试中' : '测试' }}</span>
                            </button>
                            <button
                                type="button"
                                class="inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-900 cursor-pointer"
                                title="查看模型使用关系"
                                @click="openModelUsage(m)"
                            >
                                <span>关系</span>
                                <span
                                    v-if="typeof m.reference_count === 'number'"
                                    class="inline-flex min-w-[1.1rem] items-center justify-center rounded-full px-1 text-[10px] font-semibold leading-4"
                                    :class="m.reference_count > 0 ? 'bg-primary/5 text-primary-dark' : 'bg-gray-100 text-gray-400'"
                                >{{ m.reference_count }}</span>
                            </button>
                            <button
                                type="button"
                                @click.stop="toggleModelActionMenu($event, m)"
                                title="更多操作"
                                aria-haspopup="menu"
                                aria-controls="model-action-menu"
                                :aria-expanded="modelActionMenu?.model.id === m.id"
                                class="p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-800 rounded transition-colors cursor-pointer"
                            >
                                <EllipsisHorizontalIcon class="h-4 w-4" />
                                <span class="sr-only">更多操作</span>
                            </button>
                        </div>
                        <span v-else class="text-gray-400 italic text-xs">仅限管理</span>
                     </td>
                </tr>
                <tr v-if="filteredModels.length === 0">
                    <td colspan="6" class="px-6 py-10 text-center text-gray-400 text-sm">{{ hasModelFilters ? '暂无匹配模型' : '暂无模型配置' }}</td>
                </tr>
            </tbody>
         </table>
         </div>
         </div>
      </div>

      <!-- 移动端模型筛选 Bottom Sheet -->
      <Teleport to="body">
        <div
            v-if="showMobileModelFilterSheet"
            class="fixed inset-0 z-[110] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
            @click.self="showMobileModelFilterSheet = false"
        >
            <div class="w-full max-h-[80dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl space-y-4">
                <div class="mx-auto h-1 w-9 rounded-full bg-gray-300"></div>
                <div class="flex items-center justify-between">
                    <h4 class="text-sm font-bold text-gray-900">筛选模型</h4>
                    <button type="button" class="rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600" @click="showMobileModelFilterSheet = false">关闭</button>
                </div>
                <div class="space-y-3">
                    <div>
                        <label class="block text-xs font-semibold text-gray-500 mb-1.5">供应商</label>
                        <select v-model="modelProviderFilter" class="w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm outline-none focus:border-primary">
                            <option value="all">供应商：全部</option>
                            <option v-for="provider in providerCatalog" :key="`sheet-${provider.value}`" :value="provider.value">{{ provider.label }}</option>
                        </select>
                    </div>
                    <div>
                        <label class="block text-xs font-semibold text-gray-500 mb-1.5">类型</label>
                        <div class="flex flex-wrap gap-1.5">
                            <button
                                v-for="opt in [{ value: 'all', label: '全部' }, { value: 'llm', label: 'LLM' }, { value: 'embedding', label: 'Embedding' }, { value: 'multimodal', label: 'Multimodal' }, { value: 'stt', label: '语音识别' }]"
                                :key="`mtype-${opt.value}`"
                                type="button"
                                class="rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                                :class="modelTypeFilter === opt.value ? 'border-primary bg-primary/10 text-primary' : 'border-gray-200 bg-white text-gray-600'"
                                @click="modelTypeFilter = opt.value"
                            >{{ opt.label }}</button>
                        </div>
                    </div>
                    <div>
                        <label class="block text-xs font-semibold text-gray-500 mb-1.5">状态</label>
                        <div class="flex flex-wrap gap-1.5">
                            <button
                                v-for="opt in [{ value: 'all', label: '全部' }, { value: 'active', label: '启用' }, { value: 'inactive', label: '停用' }]"
                                :key="`mstat-${opt.value}`"
                                type="button"
                                class="rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                                :class="modelStatusFilter === opt.value ? 'border-primary bg-primary/10 text-primary' : 'border-gray-200 bg-white text-gray-600'"
                                @click="modelStatusFilter = opt.value"
                            >{{ opt.label }}</button>
                        </div>
                    </div>
                </div>
                <div class="grid grid-cols-2 gap-2 pt-2 border-t border-gray-100">
                    <button type="button" class="rounded-lg border border-gray-300 py-2 text-xs font-semibold text-gray-700" @click="clearModelFilters(); showMobileModelFilterSheet = false">重置筛选</button>
                    <button type="button" class="rounded-lg bg-primary py-2 text-xs font-semibold text-white" @click="showMobileModelFilterSheet = false">应用筛选</button>
                </div>
            </div>
        </div>
      </Teleport>

      <!-- 移动端模型行操作 Bottom Sheet -->
      <Teleport to="body">
        <div
            v-if="mobileActionModel"
            class="fixed inset-0 z-[110] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
            @click.self="mobileActionModel = null"
        >
            <div class="w-full rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl">
                <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300"></div>
                <div class="flex items-center justify-between pb-2.5 border-b border-gray-100">
                    <span class="text-sm font-bold text-gray-900 truncate pr-2">{{ mobileActionModel.name }}</span>
                    <button type="button" class="shrink-0 rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600" @click="mobileActionModel = null">关闭</button>
                </div>
                <div class="divide-y divide-gray-100">
                    <button
                        type="button"
                        class="flex w-full items-center gap-2.5 py-3 text-left text-sm font-medium text-gray-700"
                        @click="runMobileModelAction('edit')"
                    >
                        <PencilSquareIcon class="h-4 w-4 text-gray-500" />
                        <span>编辑模型</span>
                    </button>
                    <button
                        type="button"
                        class="flex w-full items-center gap-2.5 py-3 text-left text-sm font-medium text-gray-700"
                        @click="runMobileModelAction('clone')"
                    >
                        <DocumentDuplicateIcon class="h-4 w-4 text-gray-500" />
                        <span>复制模型</span>
                    </button>
                    <button
                        type="button"
                        class="flex w-full items-center gap-2.5 py-3 text-left text-sm font-medium text-red-600"
                        @click="runMobileModelAction('delete')"
                    >
                        <TrashIcon class="h-4 w-4 text-red-500" />
                        <span>删除模型</span>
                    </button>
                </div>
            </div>
        </div>
      </Teleport>

      <!-- 桌面端模型行更多操作浮层 -->
      <Teleport to="body">
        <div
          v-if="modelActionMenu"
          class="fixed inset-0 z-[60]"
          aria-hidden="true"
          @click="closeModelActionMenu()"
        ></div>
        <div
          v-if="modelActionMenu"
          ref="modelActionMenuEl"
          id="model-action-menu"
          role="menu"
          aria-label="模型操作"
          class="fixed z-[61] w-[148px] rounded-[9px] border border-slate-200 bg-white p-1 shadow-[0_12px_28px_rgba(15,23,42,0.14)]"
          :style="modelActionMenu.style"
          @keydown="handleModelActionMenuKeydown"
          @click.stop
        >
          <button
            type="button"
            role="menuitem"
            class="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs font-medium text-gray-600 transition-colors hover:bg-slate-50 hover:text-gray-900"
            @click="runModelAction('edit')"
          >
            <PencilSquareIcon class="h-3.5 w-3.5 text-gray-400" />
            <span>编辑模型</span>
          </button>
          <button
            type="button"
            role="menuitem"
            class="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs font-medium text-gray-600 transition-colors hover:bg-slate-50 hover:text-gray-900"
            @click="runModelAction('clone')"
          >
            <DocumentDuplicateIcon class="h-3.5 w-3.5 text-gray-400" />
            <span>复制模型</span>
          </button>
          <button
            type="button"
            role="menuitem"
            class="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs font-medium text-red-600 transition-colors hover:bg-red-50"
            @click="runModelAction('delete')"
          >
            <TrashIcon class="h-3.5 w-3.5 text-red-500" />
            <span>删除模型</span>
          </button>
        </div>
      </Teleport>

      <!-- Model Drawer（方案 A 极简线性紧凑风：白底通栏分区 + 统一 34px 精密控件 + 顶/底栏吸顶吸底） -->
      <Teleport to="body">
        <div
            v-if="showModelModal"
            class="fixed inset-0 z-[100] flex justify-end bg-slate-900/35 backdrop-blur-[1px]"
            @click="showProviderMenu = false; showModelPicker = false"
            @click.self="closeModelModal"
        >
            <aside
                ref="modelModalEl"
                tabindex="-1"
                class="relative flex h-full w-full max-w-[584px] flex-col bg-white text-left shadow-2xl"
                role="dialog"
                aria-modal="true"
                :aria-label="isEditingModel ? '编辑模型' : '添加新模型'"
                @click.stop="showProviderMenu = false; showModelPicker = false"
            >
                <header class="flex shrink-0 items-center justify-between gap-3 border-b border-gray-200 bg-white px-5 py-3.5">
                    <div class="min-w-0">
                        <div class="flex items-center gap-2">
                            <h3 class="text-[15px] font-semibold tracking-[-0.01em] text-slate-900">{{ isEditingModel ? '编辑模型' : '添加新模型' }}</h3>
                            <span
                                class="rounded px-1.5 py-0.5 text-[11px] font-medium leading-none"
                                :class="clonedFromModelName ? 'bg-amber-50 text-amber-700' : (isEditingModel ? 'bg-primary/10 text-primary' : 'bg-slate-100 text-slate-600')"
                            >{{ clonedFromModelName ? '复制创建' : (isEditingModel ? '编辑中' : '新建') }}</span>
                        </div>
                        <p class="mt-0.5 truncate text-xs text-slate-500">
                            {{ isEditingModel && modelForm.model_id ? `当前标识：${modelForm.model_id}` : '按「供应商与鉴权 → 模型标识 → 推理与高级设置」依次配置' }}
                        </p>
                    </div>
                    <div class="flex shrink-0 items-center gap-2">
                        <!-- 最近一次诊断结果：通知收起后保留在顶栏，不遮挡下方表单 -->
                        <button
                            v-if="!diagnosticToastVisible && recentDiagnostic"
                            type="button"
                            class="model-diagnostic-pill"
                            :title="recentDiagnosticTitle"
                            @click.stop="reopenRecentDiagnostic"
                        >
                            <span class="inline-block h-1.5 w-1.5 shrink-0 rounded-full" :class="recentDiagnostic.ok ? 'bg-emerald-500' : 'bg-red-500'" />
                            <span class="truncate">最近结果：{{ recentDiagnostic.title }}</span>
                        </button>
                        <button
                            type="button"
                            class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
                            aria-label="关闭抽屉"
                            @click="closeModelModal"
                        >
                            <XMarkIcon class="h-4 w-4" />
                        </button>
                    </div>
                </header>

                <div class="min-h-0 flex-1 overflow-y-auto px-[22px] py-[18px] custom-scrollbar">
                <div class="mb-2 flex items-center justify-end">
                    <button
                        type="button"
                        class="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] font-medium text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
                        :aria-label="allModelSectionsCollapsed ? '展开全部模型配置分区' : '折叠全部模型配置分区'"
                        @click="toggleAllModelSections"
                    >
                        <ChevronDownIcon class="h-3 w-3 transition-transform" :class="{ 'rotate-180': allModelSectionsCollapsed }" />
                        {{ allModelSectionsCollapsed ? '展开全部' : '折叠全部' }}
                    </button>
                </div>
                <!-- 复制模型时密钥按安全要求不会带出，必须在表单最上方说明，
                     否则用户会以为「留空 = 沿用原模型密钥」。 -->
                <div
                    v-if="clonedFromModelName"
                    role="note"
                    class="mb-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-800"
                >
                    <template v-if="apiKeySource === 'credential' && apiKeyCredentialId">
                        <p class="font-semibold">这是一份复制出来的配置：凭据引用会一并保留</p>
                        <p class="mt-0.5">
                            原模型「{{ clonedFromModelName }}」引用的是系统共享凭据「{{ modelForm.api_key_credential_name || '已选凭据' }}」，
                            新模型会继续引用它；手填 API Key 仍不会带出。需要时可在下方重新选择，或改为手动输入。
                        </p>
                    </template>
                    <template v-else>
                        <p class="font-semibold">这是一份复制出来的配置：API Key 不会被复制</p>
                        <p class="mt-0.5">
                            出于安全，原模型「{{ clonedFromModelName }}」的密钥不会带到新模型里。
                            请重新填写该供应商的 API Key，否则「加载模型列表」与「测试连接」都会被供应商以 401 拒绝。
                        </p>
                    </template>
                </div>

                <!-- 分区 1：供应商与鉴权 -->
                <section class="model-drawer-section">
                    <div class="model-section-head">
                        <button
                            type="button"
                            class="model-section-title model-section-toggle"
                            :aria-expanded="!collapsedModelSections.supplier"
                            @click="toggleModelSection('supplier')"
                        >
                            <span class="model-section-idx">1</span>
                            <span>供应商与鉴权</span>
                            <ChevronDownIcon class="model-section-chevron" :class="{ 'is-collapsed': collapsedModelSections.supplier }" />
                        </button>
                        <span class="text-[11.5px] text-slate-400">配置 API 接入地址与密钥</span>
                    </div>

                    <div v-show="!collapsedModelSections.supplier" class="space-y-3">
                        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            <div class="min-w-0">
                                <div class="model-field-head">
                                    <label class="model-field-label">提供商 <span class="text-rose-500">*</span></label>
                                </div>
                                <div class="relative">
                                    <button type="button" class="provider-select-trigger model-form-control" @click.stop="showProviderMenu = !showProviderMenu; showModelPicker = false">
                                        <span class="flex min-w-0 items-center gap-2">
                                            <span class="provider-icon" :style="{ backgroundColor: selectedProvider.color }">{{ selectedProvider.icon }}</span>
                                            <span class="truncate font-medium text-slate-900">{{ selectedProvider.label }}</span>
                                        </span>
                                        <svg class="h-3.5 w-3.5 shrink-0 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" /></svg>
                                    </button>
                                    <div v-if="showProviderMenu" class="provider-menu" @click.stop>
                                        <button
                                            v-for="provider in providerCatalog"
                                            :key="provider.value"
                                            type="button"
                                            class="provider-menu-item"
                                            :class="String(modelForm.provider) === provider.value ? 'provider-menu-item-active' : ''"
                                            @click="modelForm.provider = provider.value; handleProviderChange(); showProviderMenu = false"
                                        >
                                            <span class="provider-icon" :style="{ backgroundColor: provider.color }">{{ provider.icon }}</span>
                                            <span class="min-w-0 flex-1 text-left">
                                                <span class="block truncate text-[12.5px] font-medium">{{ provider.label }}</span>
                                                <span class="block truncate text-[11px] text-slate-400">{{ providerDefaultBaseUrls[provider.value] || '需要手工填写接口地址' }}</span>
                                            </span>
                                            <svg v-if="String(modelForm.provider) === provider.value" class="ml-auto h-3.5 w-3.5 shrink-0 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M5 13l4 4L19 7" /></svg>
                                        </button>
                                    </div>
                                </div>
                            </div>
                            <div class="min-w-0">
                                <div class="model-field-head">
                                    <label class="model-field-label">API Base URL</label>
                                    <span class="shrink-0 text-[11px] text-slate-400" :title="providerBaseUrlHint">
                                        {{
                                            providerDefaultBaseUrls[String(modelForm.provider || '')]
                                                ? (!String(modelForm.api_base_url || '').trim()
                                                    ? '未填写'
                                                    : (String(modelForm.api_base_url || '').trim() === providerDefaultBaseUrls[String(modelForm.provider || '')] ? '已填默认地址' : '已自定义'))
                                                : '需手工填写'
                                        }}
                                    </span>
                                </div>
                                <input v-model="modelForm.api_base_url" class="model-form-control model-form-control-mono font-mono" :placeholder="providerDefaultBaseUrls[String(modelForm.provider || '')] || providerBaseUrlHint" />
                                <p v-if="!providerDefaultBaseUrls[String(modelForm.provider || '')]" class="model-field-hint">{{ providerBaseUrlHint }}</p>
                            </div>
                        </div>

                        <div>
                            <div class="model-field-head flex-wrap">
                                <div class="flex min-w-0 items-center gap-1.5">
                                    <label class="model-field-label shrink-0">API Key</label>
                                    <span class="hidden truncate text-[11px] text-slate-400 sm:inline">二选一 · 仅当前来源生效</span>
                                </div>
                                <div class="model-seg-inline" role="tablist" aria-label="API Key 来源">
                                    <button
                                        type="button"
                                        role="tab"
                                        :aria-selected="apiKeySource === 'manual'"
                                        class="model-seg-inline-btn"
                                        :class="apiKeySource === 'manual' ? 'model-seg-inline-btn-active' : ''"
                                        @click="setApiKeySource('manual')"
                                    >
                                        <PencilSquareIcon class="h-3 w-3" /> 手动输入
                                    </button>
                                    <button
                                        type="button"
                                        role="tab"
                                        :aria-selected="apiKeySource === 'credential'"
                                        class="model-seg-inline-btn"
                                        :class="apiKeySource === 'credential' ? 'model-seg-inline-btn-active' : ''"
                                        @click="setApiKeySource('credential')"
                                    >
                                        <KeyIcon class="h-3 w-3" /> 从凭据选择
                                    </button>
                                </div>
                            </div>

                            <div v-if="apiKeySource === 'manual'">
                                <div v-if="apiKeyCredentialToManualWarning" class="mb-2 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11.5px] leading-relaxed text-amber-800" role="note">
                                    <span class="font-semibold">保存后会解除当前凭据引用。</span>
                                    此模型当前引用凭据「{{ modelForm.api_key_credential_name || '已选凭据' }}」。{{ providerRequiresApiKey ? '改用手动输入并保存前，需要填写新的 API Key。' : '改用手动输入并保存后将解除此凭据引用。' }}
                                </div>
                                <div class="relative">
                                    <input
                                        ref="apiKeyInputRef"
                                        v-model="modelForm.api_key"
                                        :type="showApiKey ? 'text' : 'password'"
                                        class="model-form-control model-form-control-mono model-form-control-has-suffix font-mono"
                                        :class="{ 'model-form-control-attention': apiKeyHighlighted }"
                                        :placeholder="apiKeyPlaceholder"
                                        autocomplete="new-password"
                                        @input="apiKeyNeedsAttention = false"
                                    />
                                    <button
                                        type="button"
                                        class="absolute right-1.5 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-600 cursor-pointer"
                                        :title="showApiKey ? '隐藏密钥' : '显示密钥'"
                                        @click="showApiKey = !showApiKey"
                                    >
                                        <EyeSlashIcon v-if="showApiKey" class="h-3.5 w-3.5" />
                                        <EyeIcon v-else class="h-3.5 w-3.5" />
                                    </button>
                                </div>
                            </div>

                            <div v-else class="space-y-2">
                                <div v-if="isEditingModel && modelForm.has_api_key" class="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11.5px] leading-relaxed text-amber-800" role="note">
                                    <span class="font-semibold">保存后会清空原手填密钥。</span>
                                    此模型目前保存着手动输入的 API Key；改选凭据并保存后，原手填密钥会被清除（不可恢复），之后由所选凭据提供。
                                </div>
                                <div v-if="apiKeyCredentialInvalidReason" class="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-2 text-[11.5px] leading-relaxed text-rose-700" role="alert">
                                    <p class="font-semibold">所选凭据不可用：{{ apiKeyCredentialInvalidReason }}</p>
                                    <p class="mt-0.5">模型调用时会因取不到密钥而失败。请重新选择一条可用凭据，或改为手动输入。</p>
                                    <button type="button" class="mt-1 font-semibold underline underline-offset-2 cursor-pointer" @click="setApiKeySource('manual')">改为手动输入</button>
                                </div>
                                <div class="model-drawer-cred-picker" :class="{ 'model-drawer-cred-picker-attention': apiKeyHighlighted }">
                                    <CredentialPicker
                                        v-model="modelForm.api_key_credential_id"
                                        scene="model"
                                        picker-endpoint="/api/portal/models/credential-options"
                                        :picker-params="modelCredentialTargetParams"
                                        :item-filter="isModelCredentialEligible"
                                        :placeholder="apiKeyCredentialPickerPlaceholder"
                                        :empty-hint="apiKeyCredentialEmptyHint"
                                        :disabled="savingModel"
                                        @picked="onModelCredentialPicked"
                                    />
                                </div>
                                <div v-if="apiKeyCredentialNeedsRecheck" class="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11.5px] leading-relaxed text-amber-800" role="note">
                                    <p class="font-semibold">模型地址已修改，需要按新目标地址重新校验凭据域名。</p>
                                    <p class="mt-0.5">保存或测试连接时会重新校验；若当前凭据不允许该域名，请重新选择凭据或修改地址。</p>
                                </div>
                                <div v-else-if="apiKeyCredentialMetaHidden && !apiKeyCredentialInvalidReason" class="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-[11.5px] leading-relaxed text-slate-700" role="note">
                                    <p class="font-semibold">已绑定系统共享凭据（详情受授权范围保护）</p>
                                    <p class="mt-0.5">当前账号暂无该凭据的查看/使用授权，修改模型名称等普通参数时会保留原有引用；如需测试连接或改用新地址，请联系管理员授权或重新选择凭据。</p>
                                </div>
                                <div v-if="apiKeyCredentialId && !apiKeyCredentialInvalidReason && !apiKeyCredentialNeedsRecheck && !apiKeyCredentialMetaHidden" class="rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-2 text-[11.5px] leading-relaxed text-emerald-800">
                                    <p class="flex items-center gap-1.5 font-semibold"><ShieldCheckIcon class="h-3.5 w-3.5 text-emerald-600" /> 引用，不复制密钥</p>
                                    <p class="mt-0.5">保存后模型只记录这条凭据的引用，不保存明文；凭据轮换或更新时自动生效，模型无需再改。</p>
                                    <p class="mt-0.5 text-[11px] text-emerald-700">系统共享 · 全平台可用 · 场景：模型管理</p>
                                </div>
                            </div>

                            <p v-if="apiKeyHighlighted" class="model-field-hint model-field-hint-warn">
                                {{ missingApiKeyHint }}
                            </p>
                        </div>
                    </div>
                </section>

                <!-- 分区 2：模型标识与类型 -->
                <section class="model-drawer-section">
                    <div class="model-section-head">
                        <button
                            type="button"
                            class="model-section-title model-section-toggle"
                            :aria-expanded="!collapsedModelSections.identity"
                            @click="toggleModelSection('identity')"
                        >
                            <span class="model-section-idx">2</span>
                            <span>模型标识与类型</span>
                            <ChevronDownIcon class="model-section-chevron" :class="{ 'is-collapsed': collapsedModelSections.identity }" />
                        </button>
                        <span class="text-[11.5px] text-slate-400">Model ID 全局唯一，支持一键拉取</span>
                    </div>

                    <div v-show="!collapsedModelSections.identity" class="space-y-3">
                        <div>
                            <div class="model-field-head">
                                <label class="model-field-label">模型 ID (API) <span class="text-rose-500">*</span></label>
                                <span class="text-[11px] text-slate-400">云服务商定义的实际标识符</span>
                            </div>
                            <div class="relative">
                                <div class="model-id-combo" :class="{ 'model-form-control-invalid': modelIdConflict }">
                                    <input
                                        ref="modelPickerAnchorRef"
                                        v-model="modelForm.model_id"
                                        class="model-id-combo-input font-mono"
                                        placeholder="例如: gpt-4o"
                                        @change="invalidateModelProtocolTestState"
                                    />
                                    <button
                                        type="button"
                                        class="discover-model-button"
                                        :class="{ 'discover-model-button-disabled': !canDiscoverModels }"
                                        :disabled="loadingDiscoveredModels || !canDiscoverModels"
                                        :title="canDiscoverModels ? (apiKeySource === 'credential' ? (apiKeyCredentialId ? (apiKeyCredentialInvalidReason ? '凭据已失效，请重新选择凭据后再加载模型列表' : '加载当前供应商模型列表') : '请先选择凭据再加载模型列表') : apiKeyMissing && providerRequiresApiKey ? (clonedFromModelName ? '复制不会带出密钥，填入原模型的 API Key 后即可加载' : '需要先填写 API Key：加载模型列表不会使用系统默认密钥') : '加载当前供应商模型列表') : (String(modelForm.provider) === 'azure' ? 'Azure OpenAI 请手工填写部署名称' : '请先填写 API Base URL')"
                                        @click.stop="discoverProviderModels"
                                    >
                                        <svg v-if="loadingDiscoveredModels" class="h-3.5 w-3.5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z"/></svg>
                                        <svg v-else class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 7h16M4 12h16M4 17h12" /></svg>
                                        <span>{{ loadingDiscoveredModels ? '加载中' : '加载模型列表' }}</span>
                                    </button>
                                </div>
                                <div v-if="showModelPicker" ref="modelPickerMenuRef" class="model-picker-menu" :class="{ 'model-picker-menu-up': modelPickerOpenUp }" @click.stop>
                                    <div class="sticky top-0 z-10 flex items-center gap-2 border-b border-gray-100 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-500">
                                        <MagnifyingGlassIcon class="h-3.5 w-3.5 shrink-0 text-slate-400" />
                                        <input
                                            v-model="discoveredModelQuery"
                                            type="search"
                                            placeholder="按名称或 ID 过滤供应商模型…"
                                            class="h-[26px] min-w-0 flex-1 rounded border border-gray-200 bg-white px-2 py-0 text-xs text-slate-700 outline-none focus:border-primary"
                                        />
                                        <span class="shrink-0 text-[11px] tabular-nums text-slate-400">{{ discoveredModelOptions.length }}/{{ discoveredModels.length }}</span>
                                        <button type="button" class="model-picker-close" aria-label="关闭模型列表" title="关闭" @click.stop="showModelPicker = false">×</button>
                                    </div>
                                    <template v-if="discoveredModelOptions.length">
                                        <button v-for="option in discoveredModelOptions" :key="option.model_id" type="button" class="model-picker-item" @click="selectDiscoveredModel(option)">
                                            <span class="min-w-0 flex-1 text-left">
                                                <span class="block truncate text-[12.5px] font-medium text-slate-800">{{ option.name }}</span>
                                                <span class="block truncate font-mono text-[11px] text-slate-500">{{ option.model_id }}</span>
                                            </span>
                                            <span
                                                class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium leading-none"
                                                :class="modelRoleBadgeClass(option.typeTone)"
                                                :title="option.typeTitle"
                                            >{{ option.typeLabel }}</span>
                                            <span
                                                v-if="existingModelIdSet.has(option.model_id)"
                                                class="shrink-0 rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700"
                                            >已存在</span>
                                        </button>
                                    </template>
                                    <div v-else class="px-3 py-5 text-center text-xs text-slate-400">未找到匹配的候选模型</div>
                                </div>
                            </div>
                            <p v-if="modelIdConflict" class="model-field-hint model-field-hint-error" aria-live="polite">该 model_id 已存在，模型 ID 必须全局唯一</p>
                        </div>

                        <div>
                            <div class="model-field-head">
                                <label class="model-field-label">模型名称 <span class="text-rose-500">*</span></label>
                                <span class="text-[11px] text-slate-400">用于系统界面展示，不影响实际 API 调用</span>
                            </div>
                            <input v-model="modelForm.name" class="model-form-control" placeholder="例如: GPT-4o 生产版" />
                        </div>

                        <div>
                            <div class="model-field-head">
                                <label class="model-field-label">模型类型</label>
                                <span class="text-[11px] text-slate-400">按类型自动匹配对应参数项</span>
                            </div>
                            <div class="model-type-seg" role="radiogroup" aria-label="模型类型">
                                <label
                                    v-for="opt in modelTypeOptions"
                                    :key="opt.value"
                                    class="model-type-pill"
                                    :class="modelForm.type === opt.value ? 'model-type-pill-active' : ''"
                                    :title="opt.title"
                                >
                                    <input
                                        v-model="modelForm.type"
                                        type="radio"
                                        name="model-registry-type"
                                        class="sr-only"
                                        :value="opt.value"
                                        @change="handleModelTypeChange"
                                    />
                                    <svg v-if="opt.value === 'llm'" class="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="1.9" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M7.5 8.25h9m-9 3H12m-9.75 1.51c0 1.6 1.123 2.994 2.707 3.227 1.129.166 2.27.293 3.423.379.35.026.67.21.865.501L12 21l2.755-4.133a1.14 1.14 0 01.865-.501 48.172 48.172 0 003.423-.379c1.584-.233 2.707-1.626 2.707-3.228V6.741c0-1.602-1.123-2.995-2.707-3.228A48.394 48.394 0 0012 3c-2.392 0-4.744.175-7.043.513C3.373 3.746 2.25 5.14 2.25 6.741v6.018z" /></svg>
                                    <svg v-else-if="opt.value === 'multimodal'" class="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="1.9" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M2.25 15.75l5.159-5.159a2.25 2.25 0 013.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 013.182 0l2.909 2.909M3.75 21h16.5A2.25 2.25 0 0022.5 18.75V5.25A2.25 2.25 0 0020.25 3H3.75A2.25 2.25 0 001.5 5.25v13.5A2.25 2.25 0 003.75 21z" /></svg>
                                    <svg v-else-if="opt.value === 'embedding'" class="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="1.9" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M21 7.5l-9-5.25L3 7.5m18 0l-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" /></svg>
                                    <svg v-else class="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="1.9" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M12 18.75a6 6 0 006-6v-1.5m-6 7.5a6 6 0 01-6-6v-1.5m6 7.5v3.75m-3.75 0h7.5M12 15.75a3 3 0 01-3-3V4.5a3 3 0 116 0v8.25a3 3 0 01-3 3z" /></svg>
                                    <span>{{ opt.label }}</span>
                                </label>
                            </div>
                        </div>

                        <div
                            v-if="modelSupportsApiProtocol"
                            class="model-api-protocol-block"
                            data-testid="model-api-protocol-field"
                        >
                            <div class="model-field-head">
                                <label class="model-field-label">接口协议</label>
                                <button
                                    type="button"
                                    class="model-api-protocol-detect"
                                    :disabled="modelApiProtocolProbing || testingFormModel || savingModel"
                                    aria-describedby="model-api-protocol-note"
                                    :title="modelApiProtocolProbing ? '正在检测两种协议' : '各探测一次最小请求（失败可能重试），检测两种协议是否可用'"
                                    @click="detectModelApiProtocols"
                                >
                                    <svg
                                        class="h-3 w-3 shrink-0"
                                        :class="{ 'animate-spin': modelApiProtocolProbing }"
                                        viewBox="0 0 24 24"
                                        fill="none"
                                        stroke="currentColor"
                                        stroke-width="1.9"
                                        stroke-linecap="round"
                                    >
                                        <circle cx="10.7" cy="10.7" r="6.4" />
                                        <path d="M15.5 15.5L21 21" />
                                    </svg>
                                    <span>{{ modelApiProtocolProbing ? '检测中…' : modelApiProtocolProbe ? '重新检测' : '检测协议' }}</span>
                                </button>
                            </div>

                            <div class="model-api-protocol-seg" role="radiogroup" aria-label="接口协议">
                                <label
                                    v-for="option in modelApiProtocolOptions"
                                    :key="option.value"
                                    class="model-api-protocol-pill"
                                    :class="modelForm.api_protocol === option.value ? 'model-api-protocol-pill-active' : ''"
                                >
                                    <input
                                        v-model="modelForm.api_protocol"
                                        type="radio"
                                        name="model-registry-api-protocol"
                                        class="sr-only"
                                        :value="option.value"
                                        @change="invalidateModelProtocolTestState"
                                    />
                                    <span>{{ option.label }}</span>
                                    <code>{{ option.endpoint }}</code>
                                    <span v-if="option.isDefault" class="model-api-protocol-default">默认</span>
                                </label>
                            </div>

                            <p v-if="!modelApiProtocolProbe" class="model-api-protocol-empty">
                                还没有检测过。不确定是否支持 Responses？点「检测协议」各试一次最小请求。
                            </p>
                            <div v-else class="model-api-protocol-probe" aria-live="polite">
                                <div class="model-api-protocol-probe-head">
                                    <span class="model-api-protocol-probe-title">协议检测</span>
                                    <span class="model-api-protocol-probe-meta">{{ modelApiProtocolProbeMeta }}</span>
                                </div>
                                <template
                                    v-for="row in modelApiProtocolProbeRows"
                                    :key="row.value"
                                >
                                    <div class="model-api-protocol-probe-row">
                                    <span
                                        class="model-api-protocol-probe-dot"
                                        :class="{
                                            'is-ok': row.result?.status === 'ok',
                                            'is-bad': row.result?.status === 'error',
                                            'is-pending': row.result?.status === 'pending',
                                        }"
                                        aria-hidden="true"
                                    >{{ row.dotText }}</span>
                                    <span class="model-api-protocol-probe-name">{{ row.label }}</span>
                                    <code class="model-api-protocol-probe-endpoint">POST {{ row.endpoint }}</code>
                                    <span
                                        class="model-api-protocol-probe-result"
                                        :class="{
                                            'is-ok': row.result?.status === 'ok',
                                            'is-bad': row.result?.status === 'error',
                                        }"
                                    >{{ row.resultText }}</span>
                                    </div>
                                    <p
                                        v-if="row.errorSummary"
                                        class="model-api-protocol-probe-error"
                                        :title="row.result?.message || ''"
                                    >
                                        {{ row.errorSummary }}
                                    </p>
                                </template>
                                <div
                                    v-if="modelApiProtocolProbeVerdict"
                                    class="model-api-protocol-verdict"
                                    :class="{
                                        'is-ok': modelApiProtocolProbeVerdict.tone === 'ok',
                                        'is-warn': modelApiProtocolProbeVerdict.tone === 'warn',
                                        'is-info': modelApiProtocolProbeVerdict.tone === 'info',
                                    }"
                                >
                                    <strong>{{ modelApiProtocolProbeVerdict.title }}</strong>
                                    <span>{{ modelApiProtocolProbeVerdict.detail }}</span>
                                </div>
                            </div>

                            <p id="model-api-protocol-note" class="model-field-hint model-api-protocol-note">
                                默认 Chat Completions；Responses 只有部分模型与网关支持。检测会为每种协议发送一次最小请求（失败可能自动重试），可能产生少量调用费用，结果只对当前地址、模型和凭据有效。
                                <b>「测试连接」始终按当前选择的协议请求。</b>
                            </p>
                        </div>

                        <div
                            v-if="modelForm.type === 'stt'"
                            class="rounded-lg border px-3 py-2 text-[11.5px] leading-relaxed"
                            :class="sttProviderUnsupported ? 'border-red-200 bg-red-50 text-red-700' : 'border-cyan-200/80 bg-cyan-50/70 text-cyan-800'"
                            aria-live="polite"
                        >
                            <template v-if="sttProviderUnsupported">
                                当前供应商暂不支持语音识别（STT / ASR），请更换为 OpenAI / Azure / 智谱 / 硅基流动 / 阿里云百炼 / 火山引擎。
                            </template>
                            <template v-else-if="sttAutoProtocol === 'chat_input_audio'">
                                已自动适配该供应商的语音识别协议（Chat Completions + <code class="font-mono">input_audio</code>），无需手动选择；测试连接与转写会自动按此协议调用。保存后可在「系统设置 › AI 能力 › 智能体 › 默认模型」设为默认语音模型。
                            </template>
                            <template v-else>
                                语音识别模型通过 OpenAI 兼容 <code class="font-mono">/audio/transcriptions</code> 接口调用，无需配置温度、上下文窗口与思考参数。保存后可在「系统设置 › AI 能力 › 智能体 › 默认模型」设为默认语音模型。
                            </template>
                        </div>
                    </div>
                </section>

                <!-- 分区 3：温度与高级设置 -->
                <section v-if="!isNonChatModelType(modelForm.type)" class="model-drawer-section">
                    <div class="model-section-head">
                        <button
                            type="button"
                            class="model-section-title model-section-toggle"
                            :aria-expanded="!collapsedModelSections.reasoning"
                            @click="toggleModelSection('reasoning')"
                        >
                            <span class="model-section-idx">3</span>
                            <span>推理温度、思考能力与上下文</span>
                            <ChevronDownIcon class="model-section-chevron" :class="{ 'is-collapsed': collapsedModelSections.reasoning }" />
                        </button>
                        <span class="text-[11.5px] text-slate-400">按模型单独微调默认行为</span>
                    </div>

                    <div v-show="!collapsedModelSections.reasoning" class="space-y-3">
                        <section class="rounded-lg border border-slate-200/80 bg-slate-50/90 px-3 py-2.5">
                            <div class="flex items-center justify-between gap-3">
                                <div class="flex items-center gap-1.5">
                                    <label class="text-xs font-medium text-slate-700">模型温度</label>
                                    <span class="rounded-md bg-blue-50 px-1.5 py-0.5 font-mono text-xs font-semibold tabular-nums text-primary">{{ normalizeTemperature(modelForm.temperature).toFixed(2) }}</span>
                                    <button
                                        type="button"
                                        class="inline-flex h-4 w-4 items-center justify-center rounded-full border border-primary/30 text-[10px] font-bold leading-none text-primary transition-colors hover:bg-primary hover:text-white cursor-pointer"
                                        aria-label="查看温度参考"
                                        title="查看各家模型温度参考"
                                        @click="showTemperatureGuide = true"
                                    >?</button>
                                </div>
                                <span class="shrink-0 text-[11px] text-slate-400">默认跟随全局 · 0～2</span>
                            </div>
                            <div class="mt-2 flex items-center gap-2.5">
                                <span class="text-[11px] tabular-nums text-slate-400">0</span>
                                <input
                                    v-model.number="modelForm.temperature"
                                    type="range"
                                    min="0"
                                    max="2"
                                    step="0.05"
                                    class="h-1.5 flex-1 cursor-pointer appearance-none rounded-lg bg-slate-200 accent-primary"
                                />
                                <span class="text-[11px] tabular-nums text-slate-400">2</span>
                            </div>
                            <p class="mt-1.5 text-[11.5px] leading-4 text-slate-500">
                                当前 {{ normalizeTemperature(modelForm.temperature).toFixed(2) }}：{{ getTemperatureGuidance(modelForm.temperature) }}
                            </p>
                            <p v-if="normalizeTemperature(modelForm.temperature) > 1" class="mt-1.5 text-[11.5px] leading-4 text-amber-600">
                                温度大于 1，请确认官方模型文档是否支持该范围；部分模型可能不支持或忽略该参数。
                            </p>
                        </section>

                        <div>
                            <button type="button" class="advanced-options-toggle" :class="{ 'advanced-options-toggle-open': showAdvancedModelOptions }" :aria-expanded="showAdvancedModelOptions" @click="showAdvancedModelOptions = !showAdvancedModelOptions">
                                <span class="flex items-center gap-1.5">
                                    <svg class="h-3.5 w-3.5 text-slate-400 transition-transform" :class="showAdvancedModelOptions ? 'rotate-90 text-primary' : ''" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M9 5l7 7-7 7" /></svg>
                                    <span>高级设置</span>
                                    <span class="text-[11px] font-normal text-slate-400">思考能力与上下文窗口</span>
                                </span>
                                <span
                                    class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                                    :class="modelForm.context_size || modelForm.max_output_tokens || hasConfiguredThinking ? 'bg-primary/10 text-primary' : 'text-slate-400'"
                                >{{ modelForm.context_size || modelForm.max_output_tokens || hasConfiguredThinking ? '已配置' : '可选' }}</span>
                            </button>
                            <div
                                class="advanced-options-panel"
                                :class="{ 'advanced-options-panel-open': showAdvancedModelOptions }"
                                :inert="!showAdvancedModelOptions"
                                :aria-hidden="!showAdvancedModelOptions"
                            >
                                <div class="advanced-options-panel-inner">
                                    <div class="advanced-options-box">
                                        <section class="thinking-mode-section">
                                            <div class="advanced-section-heading">
                                                <div>
                                                    <h4 class="advanced-section-title">思考能力与默认设置</h4>
                                                    <p class="advanced-section-description">配置该模型是否支持思考控制，以及新会话的默认行为。</p>
                                                </div>
                                                <label class="thinking-mode-capsule thinking-mode-capsule-primary" :class="{ 'thinking-mode-capsule-on': modelForm.thinking_enable }">
                                                    <input v-model="modelForm.thinking_enable" type="checkbox" class="sr-only" @change="invalidateModelProtocolTestState" />
                                                    <span class="thinking-mode-capsule-label">支持思考模式</span>
                                                    <span class="thinking-mode-capsule-track">
                                                        <span class="thinking-mode-capsule-thumb"></span>
                                                    </span>
                                                    <span class="thinking-mode-capsule-state">{{ modelForm.thinking_enable ? '开启' : '关闭' }}</span>
                                                </label>
                                            </div>
                                            <div class="thinking-provider-tip" role="note">
                                                <span class="thinking-provider-tip-label">配置建议</span>
                                                <span>开启“支持思考模式”后，平台会向供应商显式传递思考开关。若供应商默认开启思考，请保持此项开启，再关闭“新会话默认开启思考”。</span>
                                            </div>
                                            <div v-if="modelForm.thinking_enable" class="mt-2.5">
                                                <div class="thinking-options-grid">
                                                    <div class="thinking-option-card">
                                                        <span class="min-w-0">
                                                            <span class="block text-xs font-medium text-slate-800">{{ modelForm.thinking_only ? '新会话默认开启思考' : '新会话默认关闭思考' }}</span>
                                                            <span class="mt-0.5 block text-[11px] leading-snug text-slate-500">{{ modelForm.thinking_only ? '新会话会默认进入思考模式；用户是否可以关闭，由右侧设置决定。' : '新会话会默认使用非思考模式；需要时，用户仍可在会话中手动开启。' }}</span>
                                                        </span>
                                                        <label class="thinking-mode-capsule" :class="{ 'thinking-mode-capsule-on': modelForm.thinking_only }">
                                                            <input v-model="modelForm.thinking_only" type="checkbox" class="sr-only" @change="invalidateModelProtocolTestState" />
                                                            <span class="thinking-mode-capsule-track">
                                                                <span class="thinking-mode-capsule-thumb"></span>
                                                            </span>
                                                            <span class="sr-only">{{ modelForm.thinking_only ? '开启' : '关闭' }}</span>
                                                        </label>
                                                    </div>
                                                    <div class="thinking-option-card">
                                                        <span class="min-w-0">
                                                            <span class="block text-xs font-medium text-slate-800">{{ modelForm.allow_disable_thinking ? '允许用户关闭思考' : '禁止用户关闭思考' }}</span>
                                                            <span class="mt-0.5 block text-[11px] leading-snug text-slate-500">{{ modelForm.allow_disable_thinking ? '用户可以在当前会话中关闭思考；默认开启时仍可手动切换。' : '开启后，用户无法在本次会话中再关闭思考；默认关闭时仍可按需开启。' }}</span>
                                                        </span>
                                                        <label class="thinking-mode-capsule" :class="{ 'thinking-mode-capsule-on': modelForm.allow_disable_thinking }">
                                                            <input v-model="modelForm.allow_disable_thinking" type="checkbox" class="sr-only" @change="invalidateModelProtocolTestState" />
                                                            <span class="thinking-mode-capsule-track">
                                                                <span class="thinking-mode-capsule-thumb"></span>
                                                            </span>
                                                            <span class="sr-only">{{ modelForm.allow_disable_thinking ? '开启' : '关闭' }}</span>
                                                        </label>
                                                    </div>
                                                </div>
                                                <div class="default-reasoning-effort-row">
                                                    <div class="default-reasoning-effort-field">
                                                        <div class="model-field-head">
                                                            <label class="model-field-label">默认思考强度</label>
                                                        </div>
                                                        <select v-model="modelForm.reasoning_effort" class="model-form-control default-reasoning-effort-select" @change="invalidateModelProtocolTestState">
                                                            <option :value="null">自动（使用请求层默认值）</option>
                                                            <option v-for="option in reasoningEffortOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
                                                        </select>
                                                        <p class="model-field-hint">选择“自动”仅表示不指定思考强度，不代表关闭思考。</p>
                                                    </div>
                                                </div>
                                                <div class="supported-reasoning-section">
                                                    <div class="model-field-head">
                                                        <span class="model-field-label">支持的思考强度</span>
                                                        <span class="text-[11px] text-slate-400">至少保留一项</span>
                                                    </div>
                                                    <div class="thinking-effort-options">
                                                        <label v-for="option in reasoningEffortOptions" :key="option.value" class="thinking-effort-option" :class="{ 'thinking-effort-option-selected': isReasoningEffortSupported(option.value) }">
                                                            <input
                                                                type="checkbox"
                                                                class="mt-0.5 h-3.5 w-3.5 shrink-0 rounded border-gray-300 accent-primary focus:ring-primary"
                                                                :checked="isReasoningEffortSupported(option.value)"
                                                                @change="handleReasoningEffortChange(option.value, $event)"
                                                            />
                                                            <span class="thinking-effort-label">
                                                                <span class="text-xs font-medium leading-tight text-slate-800">{{ option.label }}</span>
                                                                <span class="thinking-effort-description">{{ option.description }}</span>
                                                            </span>
                                                        </label>
                                                    </div>
                                                    <p class="model-field-hint">至少保留一个强度；默认值为自动时不要求勾选自动。</p>
                                                </div>
                                            </div>
                                        </section>
                                        <section class="advanced-context-section">
                                            <div class="advanced-section-heading">
                                                <div>
                                                    <h4 class="advanced-section-title">上下文与输出</h4>
                                                    <p class="advanced-section-description">配置上下文窗口和单次请求的输出上限，留空使用供应商默认值。</p>
                                                </div>
                                            </div>
                                            <div class="mt-2.5 grid grid-cols-1 gap-3 sm:grid-cols-2">
                                                <div>
                                                    <div class="model-field-head">
                                                        <label class="model-field-label">输入上下文（可选）</label>
                                                        <span class="text-[11px] text-slate-400">Tokens</span>
                                                    </div>
                                                    <input v-model.number="modelForm.context_size" type="number" min="1" step="1" class="model-form-control model-form-control-mono font-mono" placeholder="使用供应商默认值" />
                                                    <div class="token-preset-row">
                                                        <button v-for="size in tokenSizePresets" :key="size" type="button" class="token-preset-button" :class="modelForm.context_size === size ? 'token-preset-button-active' : ''" @click="modelForm.context_size = size">{{ formatTokenSize(size) }}</button>
                                                    </div>
                                                    <p class="model-field-hint">用于上下文压缩；留空使用运行时默认值</p>
                                                </div>
                                                <div>
                                                    <div class="model-field-head">
                                                        <label class="model-field-label">输出上限（可选）</label>
                                                        <span class="text-[11px] text-slate-400">Tokens</span>
                                                    </div>
                                                    <input v-model.number="modelForm.max_output_tokens" type="number" min="1" step="1" class="model-form-control model-form-control-mono font-mono" placeholder="使用供应商默认值" />
                                                    <div class="token-preset-row">
                                                        <button v-for="size in tokenSizePresets" :key="size" type="button" class="token-preset-button" :class="modelForm.max_output_tokens === size ? 'token-preset-button-active' : ''" @click="modelForm.max_output_tokens = size">{{ formatTokenSize(size) }}</button>
                                                    </div>
                                                    <p class="model-field-hint">发送为 API 的最大输出 token；留空使用供应商默认值</p>
                                                </div>
                                            </div>
                                        </section>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>
                </section>

                <!-- 分区 4：自定义请求头 -->
                <section class="model-drawer-section model-drawer-section-last">
                    <div class="model-section-head">
                        <button
                            type="button"
                            class="model-section-title model-section-toggle"
                            :aria-expanded="!collapsedModelSections.headers"
                            @click="toggleModelSection('headers')"
                        >
                            <span class="model-section-idx">{{ isNonChatModelType(modelForm.type) ? 3 : 4 }}</span>
                            <span>自定义请求头</span>
                            <ChevronDownIcon class="model-section-chevron" :class="{ 'is-collapsed': collapsedModelSections.headers }" />
                        </button>
                        <span class="text-[11.5px] text-slate-400">
                            {{ customHeadersSummary }}
                        </span>
                    </div>

                    <div v-show="!collapsedModelSections.headers" class="space-y-2.5">
                        <p class="text-[11.5px] leading-relaxed text-slate-500">
                            可选。配置后，测试连接、协议检测和正式模型调用都会把这些 Header 与 API Key 鉴权头一起发送。值可以固定填写，也可以引用
                            <code class="rounded bg-sky-50 px-1 py-0.5 font-mono text-[10.5px] text-sky-700">{user.属性}</code>
                            或来自凭据中心。
                        </p>
                        <div
                            v-if="customHeadersLoadError"
                            class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-[11px] leading-relaxed text-amber-800"
                            role="alert"
                        >
                            <p>{{ customHeadersLoadError }}</p>
                            <p class="mt-1">
                                原请求头配置仍保存在数据库中；请先修复 ENCRYPTION_KEY 并重新打开，或明确重置后重新填写，避免保存时被清空。
                            </p>
                            <button
                                type="button"
                                class="mt-2 h-7 rounded-md border border-amber-300 bg-white px-2.5 text-[11px] font-medium text-amber-800 transition-colors hover:bg-amber-100 cursor-pointer"
                                @click="resetUnreadableCustomHeaders"
                            >
                                重置自定义请求头
                            </button>
                        </div>
                        <template v-else>
                            <ModelCustomHeadersEditor
                                v-model="customHeaderRows"
                                :credential-params="modelCredentialTargetParams"
                                :credential-empty-hint="apiKeyCredentialEmptyHint"
                            />
                            <p v-if="customHeadersError" class="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] leading-relaxed text-amber-800" role="alert">
                                {{ customHeadersError }}
                            </p>
                        </template>
                    </div>
                </section>
                </div>

                <!-- 方案 B：顶部悬浮诊断通知（绝对定位覆盖在抽屉最上方，不占据滚动区文档流） -->
                <div
                    v-if="diagnosticToastVisible"
                    class="model-diagnostic-toast"
                    :class="{ 'model-diagnostic-toast-error': modalError }"
                    role="status"
                    aria-live="polite"
                    @click.stop
                >
                    <div class="px-3 py-2.5">
                        <div class="flex items-center gap-2.5">
                            <span class="inline-block h-2 w-2 shrink-0 rounded-full" :class="modalError ? 'bg-red-500' : 'bg-emerald-500'" />
                            <span class="min-w-0 flex-1">
                                <span class="block text-xs font-semibold text-gray-800">{{ diagnosticToastTitle || (modalError ? '操作失败' : '测试过程') }}</span>
                                <span
                                    v-if="diagnosticToastSummary"
                                    class="block truncate text-[11px] text-gray-400"
                                    :title="diagnosticToastSummary"
                                >{{ diagnosticToastSummary }}</span>
                            </span>
                            <button
                                v-if="diagnosticSteps.length || modalError"
                                type="button"
                                class="shrink-0 text-xs font-medium text-primary hover:underline cursor-pointer"
                                @click="toggleDiagnosticToast"
                            >{{ diagnosticToastExpanded ? '收起过程' : '查看过程' }}</button>
                            <button
                                v-if="diagnosticSteps.length || modalError"
                                type="button"
                                class="shrink-0 text-xs font-medium hover:underline cursor-pointer"
                                :class="modalError ? 'text-red-700' : 'text-emerald-700'"
                                @click="copyModalError"
                            >复制</button>
                            <button
                                type="button"
                                class="shrink-0 text-base leading-none hover:text-red-600 cursor-pointer"
                                :class="modalError ? 'text-red-400' : 'text-gray-400'"
                                aria-label="关闭过程详情"
                                @click="hideDiagnosticToast"
                            >×</button>
                        </div>
                        <div
                            v-if="diagnosticToastExpanded && (diagnosticSteps.length || modalError)"
                            class="mt-2 max-h-[45vh] overflow-y-auto border-t border-dashed border-gray-200 pt-2 custom-scrollbar"
                        >
                            <ol v-if="diagnosticSteps.length" class="space-y-1">
                                <li v-for="(step, index) in diagnosticSteps" :key="`${index}-${step.name}`" class="flex items-start gap-2 text-[11px] leading-relaxed">
                                    <span class="w-3 shrink-0 font-mono" :class="step.status === 'ok' ? 'text-emerald-600' : 'text-red-600'">{{ step.status === 'ok' ? '✓' : '✗' }}</span>
                                    <span class="shrink-0 font-medium text-gray-700">{{ step.name }}</span>
                                    <span class="min-w-0 flex-1 break-all text-gray-500">{{ step.detail }}</span>
                                    <span class="shrink-0 font-mono text-gray-400">{{ step.elapsed_ms ?? 0 }}ms</span>
                                </li>
                            </ol>
                            <pre v-if="modalError" class="mt-2 whitespace-pre-wrap break-all font-mono text-[11px] leading-relaxed text-red-800">{{ modalError }}</pre>
                        </div>
                    </div>
                    <div v-if="diagnosticToastAutoDismiss && !modalError" class="model-diagnostic-progress"></div>
                </div>

                <footer class="flex shrink-0 flex-wrap items-center gap-2 border-t border-gray-200 bg-white px-5 py-3">
                    <label for="is_active" class="relative mr-auto inline-flex cursor-pointer select-none items-center gap-2">
                        <input id="is_active" type="checkbox" v-model="modelForm.is_active" class="sr-only" />
                        <span class="model-form-switch" :class="modelForm.is_active ? 'model-form-switch-on' : ''">
                            <span class="model-form-switch-thumb"></span>
                        </span>
                        <span class="text-xs font-medium text-slate-700">启用此模型</span>
                    </label>
                    <button type="button" @click="closeModelModal" class="h-8 rounded-[7px] border border-[#d5dce5] bg-white px-3.5 text-[12.5px] font-medium text-slate-700 transition-colors hover:border-[#aeb9c9] hover:bg-slate-50 cursor-pointer">取消</button>
                    <button type="button" @click="testCurrentModel" :disabled="testingFormModel || modelApiProtocolProbing || (modelForm.type === 'stt' && sttProviderUnsupported) || !String(modelForm.model_id || '').trim()" :title="modelForm.type === 'stt' && sttProviderUnsupported ? '当前供应商不支持语音识别，请更换供应商' : ''" class="inline-flex h-8 min-w-[88px] items-center justify-center gap-1.5 rounded-[7px] border border-primary/30 bg-primary/5 px-3.5 text-[12.5px] font-medium text-primary transition-colors hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer">
                        <svg v-if="testingFormModel" class="h-3.5 w-3.5 animate-spin" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z"></path></svg>
                        {{ testingFormModel ? '测试中' : '测试连接' }}
                    </button>
                    <button type="button" @click="saveModel()" :disabled="savingModel || modelApiProtocolProbing || modelIdConflict || (modelForm.type === 'stt' && sttProviderUnsupported)" :title="modelForm.type === 'stt' && sttProviderUnsupported ? '当前供应商不支持语音识别，请更换供应商' : ''" class="h-8 rounded-[7px] border border-transparent bg-primary px-4 text-[12.5px] font-semibold text-white transition-colors hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer">{{ savingModel ? '保存中...' : '保存' }}</button>
                </footer>
            </aside>
        </div>
      </Teleport>

      <Teleport to="body">
      <div
        v-if="showTemperatureGuide"
        class="fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-sm"
        role="dialog"
        aria-modal="true"
        aria-labelledby="temperature-guide-title"
        @click="showTemperatureGuide = false"
      >
        <div class="max-h-[90vh] w-full max-w-4xl overflow-y-auto rounded-2xl bg-white p-5 text-left shadow-2xl sm:p-6" @click.stop>
          <div class="flex items-start justify-between gap-4">
            <div>
              <h3 id="temperature-guide-title" class="text-lg font-bold text-slate-900">模型温度参考</h3>
              <p class="mt-1 text-xs leading-5 text-slate-500">
                温度越低，回答通常越稳定确定；温度越高，表达通常越多样。以下是官方文档中的范围、示例或限制，不是所有模型通用的固定标准。
              </p>
            </div>
            <button
              type="button"
              class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xl leading-none text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              aria-label="关闭温度参考"
              title="关闭"
              @click="showTemperatureGuide = false"
            >×</button>
          </div>

          <div class="mt-4 overflow-hidden rounded-xl border border-slate-200">
            <div class="overflow-x-auto">
              <table class="min-w-[760px] w-full divide-y divide-slate-200 text-xs">
                <thead class="bg-slate-50 text-left text-slate-500">
                  <tr>
                    <th class="px-3 py-2.5 font-semibold">供应商</th>
                    <th class="px-3 py-2.5 font-semibold">官方范围 / 限制</th>
                    <th class="px-3 py-2.5 font-semibold">官方示例 / 参考</th>
                    <th class="px-3 py-2.5 font-semibold">适合场景</th>
                    <th class="px-3 py-2.5 font-semibold">文档</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-slate-100 text-slate-600">
                  <tr
                    v-for="reference in temperatureReference"
                    :key="reference.provider"
                    :class="isCurrentTemperatureProvider(reference) ? 'bg-primary/5' : 'bg-white'"
                  >
                    <td class="px-3 py-3 align-top font-semibold text-slate-800">
                      <span class="inline-flex items-center gap-1.5">
                        {{ reference.provider }}
                        <span v-if="isCurrentTemperatureProvider(reference)" class="rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium text-primary-dark">当前</span>
                      </span>
                    </td>
                    <td class="px-3 py-3 align-top leading-5">{{ reference.range }}</td>
                    <td class="px-3 py-3 align-top leading-5">{{ reference.recommendation }}</td>
                    <td class="px-3 py-3 align-top leading-5">{{ reference.scenarios }}</td>
                    <td class="px-3 py-3 align-top">
                      <a :href="reference.officialUrl" target="_blank" rel="noopener noreferrer" class="font-medium text-primary hover:text-primary-dark hover:underline">官方文档</a>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <p class="mt-3 text-[11px] leading-5 text-amber-700">
            提醒：同一家供应商的不同模型也可能有不同限制；特别是温度大于 1，或接近供应商范围上限时，请以具体模型官方文档为准。
          </p>
        </div>
      </div>
      </Teleport>

      <ConfirmModal
        v-if="showStatusConfirm && pendingStatusModel"
        :title="pendingStatusValue ? '启用模型' : '禁用模型'"
        :message="pendingStatusValue ? `确定启用模型「${pendingStatusModel.name}」吗？启用后它会重新出现在模型选择列表中。` : `确定禁用模型「${pendingStatusModel.name}」吗？禁用后新请求将不能选择它。${referenceWarning('禁用')}`"
        :details="!pendingStatusValue ? modelReferenceDetails : []"
        details-label="受影响配置"
        :confirm-text="pendingStatusValue ? '确认启用' : '确认禁用'"
        cancel-text="取消"
        :type="pendingStatusValue ? 'primary' : 'danger'"
        @confirm="confirmStatusChange"
        @cancel="closeStatusConfirm"
      />

      <ConfirmModal
        v-if="showDeleteConfirm && pendingDeleteModel"
        title="删除模型"
        :message="`确定要删除模型「${pendingDeleteModel.name}」吗？删除后将无法恢复。${referenceWarning('删除')}`"
        :details="modelReferenceDetails"
        details-label="受影响配置"
        confirm-text="删除"
        cancel-text="取消"
        type="danger"
        @confirm="confirmDeleteModel"
        @cancel="closeDeleteConfirm"
      />

      <ConfirmModal
        v-if="showClearManualKeyConfirm"
        title="清空原 API Key 并改用凭据？"
        :message="`模型「${modelForm.name}」目前保存了一份手动输入的 API Key。保存后会清空这份原手填 Key（不可恢复），并改为引用凭据「${modelForm.api_key_credential_name || '已选凭据'}」的当前值。凭据本身和其他模型的引用不受影响。`"
        :details="['清空该模型原手填 API Key（不可恢复）', '之后由所选凭据的当前值提供 API Key', '凭据本身不会被删除或修改']"
        details-label="保存后"
        confirm-text="清空原 Key 并保存"
        cancel-text="取消"
        type="danger"
        @confirm="confirmClearManualKeySave"
        @cancel="cancelClearManualKeyConfirm"
      />

      <ModelUsageDrawer
        :open="showModelUsage"
        :model="usageModel"
        :references="usageReferences"
        :loading="loadingModelUsage"
        :error="modelUsageError"
        @close="closeModelUsage"
      />
  </div>
</template>

<style scoped>
.registry-scroll {
  scrollbar-gutter: stable;
  scrollbar-width: thin;
  scrollbar-color: rgba(156, 163, 175, 0.3) transparent;
}

.registry-scroll::-webkit-scrollbar {
  width: 6px;
}
.registry-scroll::-webkit-scrollbar-track {
  background: transparent;
}
.registry-scroll::-webkit-scrollbar-thumb {
  background-color: rgba(156, 163, 175, 0.3);
  border-radius: 3px;
}
.registry-scroll::-webkit-scrollbar-thumb:hover {
  background-color: rgba(156, 163, 175, 0.5);
}

.model-cell {
  min-height: 4.25rem;
}

/* 方案 A：抽屉通栏分区 + 统一 34px / 13px 精密控件体系 */
.model-drawer-section {
  padding-bottom: 1.125rem;
  margin-bottom: 1.125rem;
  border-bottom: 1px solid rgb(241 245 249);
}

.model-drawer-section-last {
  padding-bottom: 0.25rem;
  margin-bottom: 0;
  border-bottom: 0;
}

.model-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.75rem;
}

.model-section-title {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 0.8125rem;
  font-weight: 600;
  color: rgb(15 23 42);
}

.model-section-toggle {
  border: 0;
  background: transparent;
  padding: 0;
  text-align: left;
  cursor: pointer;
}

.model-section-toggle:hover {
  color: rgb(22 119 255);
}

.model-section-chevron {
  width: 0.8125rem;
  height: 0.8125rem;
  color: rgb(148 163 184);
  transition: transform 150ms ease;
}

.model-section-chevron.is-collapsed {
  transform: rotate(-90deg);
}

.model-section-idx {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.125rem;
  height: 1.125rem;
  border-radius: 0.3125rem;
  background: rgb(239 246 255);
  color: rgb(22 119 255);
  font-size: 0.6875rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.model-field-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  min-height: 1.25rem;
  margin-bottom: 0.3125rem;
}

.model-field-label {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  font-size: 0.75rem;
  font-weight: 500;
  color: rgb(51 65 85);
}

.model-field-hint {
  margin-top: 0.3125rem;
  font-size: 0.71875rem;
  line-height: 1.45;
  color: rgb(100 116 139);
}

.model-field-hint-warn {
  color: rgb(217 119 6);
}

.model-field-hint-error {
  color: rgb(220 38 38);
}

.model-seg-inline {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  border-radius: 6px;
  background: rgb(241 245 249);
  padding: 2px;
  flex-shrink: 0;
}

.model-seg-inline-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  height: 22px;
  border-radius: 4.5px;
  padding: 0 0.5rem;
  font-size: 0.71875rem;
  color: rgb(100 116 139);
  cursor: pointer;
  transition: color 140ms, background-color 140ms, box-shadow 140ms;
}

.model-seg-inline-btn:hover {
  color: rgb(15 23 42);
}

.model-seg-inline-btn-active {
  background: white;
  color: rgb(22 119 255);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.model-drawer-cred-picker :deep(button[role="combobox"]) {
  height: 34px;
  padding: 0 0.625rem;
  border-radius: 7px;
  border-color: #d5dce5;
  font-size: 0.8125rem;
}

.model-drawer-cred-picker :deep(button[role="combobox"]:hover) {
  border-color: #aeb9c9;
}

.model-drawer-cred-picker :deep(button[role="combobox"]:focus) {
  border-color: rgb(22 119 255);
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.14);
}

.model-drawer-cred-picker-attention :deep(button[role="combobox"]) {
  border-color: rgb(245 158 11);
  background: #fffdf5;
}

.model-drawer-cred-picker-attention :deep(button[role="combobox"]:hover),
.model-drawer-cred-picker-attention :deep(button[role="combobox"]:focus) {
  border-color: rgb(217 119 6);
  box-shadow: 0 0 0 2.5px rgba(245, 158, 11, 0.18);
}

.advanced-options-panel {
  display: grid;
  grid-template-rows: 0fr;
  transition: grid-template-rows 180ms ease;
}

.advanced-options-panel-open {
  grid-template-rows: 1fr;
}

.advanced-options-panel-inner {
  min-height: 0;
  overflow: hidden;
}

.advanced-options-box {
  margin-top: 0.625rem;
  border: 1px solid #e8edf4;
  border-radius: 8px;
  background: #fafbfd;
  padding: 0.75rem;
}

.provider-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 1.25rem;
  height: 1.25rem;
  border-radius: 0.3125rem;
  color: white;
  font-size: 0.5625rem;
  font-weight: 700;
  letter-spacing: -0.04em;
}

.model-form-control {
  display: block;
  width: 100%;
  height: 34px;
  border: 1px solid #d5dce5;
  border-radius: 7px;
  background: white;
  padding: 0 0.625rem;
  font-size: 0.8125rem;
  line-height: 1.25;
  color: rgb(15 23 42);
  outline: none;
  transition: border-color 140ms, background-color 140ms, box-shadow 140ms;
}

.model-form-control-mono {
  font-size: 0.78125rem;
}

.model-form-control-has-suffix {
  padding-right: 2.125rem;
}

.model-form-control::placeholder {
  color: rgb(148 163 184);
  font-size: 0.78125rem;
}

.model-form-control:hover {
  border-color: #aeb9c9;
}

.model-form-control:focus {
  border-color: rgb(22 119 255);
  background: white;
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.14);
}

select.model-form-control {
  appearance: none;
  padding-right: 1.75rem;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' fill='none' stroke='%2364748b' stroke-width='2' viewBox='0 0 24 24'%3E%3Cpath stroke-linecap='round' stroke-linejoin='round' d='M19 9l-7 7-7-7'/%3E%3C/svg%3E");
  background-repeat: no-repeat;
  background-position: right 0.55rem center;
  cursor: pointer;
}

/* 缺 Key 时只做琥珀色提示，不用错误红：还没提交，不该先报警。 */
.model-form-control-attention {
  border-color: rgb(245 158 11);
  background: #fffdf5;
}

.model-form-control-attention:hover {
  border-color: rgb(217 119 6);
}

.model-form-control-attention:focus {
  border-color: rgb(217 119 6);
  box-shadow: 0 0 0 2.5px rgba(245, 158, 11, 0.18);
}

.model-id-combo {
  display: flex;
  align-items: stretch;
  width: 100%;
  height: 34px;
  border: 1px solid #d5dce5;
  border-radius: 7px;
  background: white;
  overflow: hidden;
  transition: border-color 140ms, box-shadow 140ms;
}

.model-id-combo:hover {
  border-color: #aeb9c9;
}

.model-id-combo:focus-within {
  border-color: rgb(22 119 255);
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.14);
}

/* 放在 .model-id-combo 之后，并覆盖 hover/focus-within，确保冲突红框不被默认边框压掉 */
.model-form-control-invalid,
.model-form-control-invalid:hover,
.model-form-control-invalid:focus,
.model-form-control-invalid:focus-within {
  border-color: rgb(239 68 68);
  box-shadow: 0 0 0 2.5px rgba(239, 68, 68, 0.15);
}

.model-id-combo-input {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: 0;
  background: transparent;
  padding: 0 0.625rem;
  font-size: 0.78125rem;
  line-height: 1.25;
  color: rgb(15 23 42);
  outline: none;
}

.model-id-combo-input::placeholder {
  color: rgb(148 163 184);
  font-size: 0.78125rem;
}

.model-type-seg {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.375rem;
}

.model-type-pill {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.3rem;
  height: 34px;
  padding: 0 0.5rem;
  border: 1px solid #d5dce5;
  border-radius: 7px;
  background: white;
  color: rgb(51 65 85);
  font-size: 0.75rem;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 140ms, background-color 140ms, color 140ms, box-shadow 140ms;
}

.model-type-pill:hover {
  border-color: #aeb9c9;
  background: rgb(248 250 252);
}

.model-type-pill-active {
  border-color: rgb(22 119 255);
  background: rgb(239 246 255);
  color: rgb(9 88 217);
  font-weight: 600;
  box-shadow: 0 0 0 1px rgba(22, 119, 255, 0.12);
}

.model-type-pill:focus-within {
  border-color: rgb(22 119 255);
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.18);
}

.model-api-protocol-block {
  margin-top: 0.75rem;
}

.model-api-protocol-detect {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 22px;
  padding: 0 7px;
  border: 0;
  border-radius: 5px;
  background: rgb(239 246 255);
  color: rgb(22 119 255);
  font-size: 11.5px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 140ms, color 140ms;
}

.model-api-protocol-detect:hover {
  background: rgb(229 240 255);
  color: rgb(9 88 217);
}

.model-api-protocol-detect:disabled {
  cursor: default;
  opacity: 0.66;
}

.model-api-protocol-seg {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.model-api-protocol-pill {
  position: relative;
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  height: 34px;
  padding: 0 8px;
  border: 1px solid #d5dce5;
  border-radius: 7px;
  background: white;
  color: rgb(51 65 85);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 140ms, background-color 140ms, color 140ms, box-shadow 140ms;
}

.model-api-protocol-pill:hover {
  border-color: #aeb9c9;
  background: rgb(248 250 252);
}

.model-api-protocol-pill-active {
  border-color: rgb(22 119 255);
  color: rgb(9 88 217);
  background: rgb(239 246 255);
  font-weight: 600;
  box-shadow: 0 0 0 1px rgba(22, 119, 255, 0.12);
}

.model-api-protocol-pill:focus-within {
  border-color: rgb(22 119 255);
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.18);
}

.model-api-protocol-pill code {
  overflow: hidden;
  color: rgb(138 160 184);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  font-weight: 400;
  text-overflow: ellipsis;
}

.model-api-protocol-pill-active code {
  color: rgb(75 119 169);
}

.model-api-protocol-default {
  margin-left: auto;
  color: rgb(148 163 184);
  font-size: 10px;
  font-weight: 400;
}

.model-api-protocol-pill-active .model-api-protocol-default {
  color: rgb(107 147 193);
}

.model-api-protocol-empty {
  margin-top: 7px;
  color: rgb(148 163 184);
  font-size: 11.5px;
  line-height: 1.45;
}

.model-api-protocol-note {
  margin-top: 7px;
}

.model-api-protocol-note b {
  color: rgb(71 85 105);
  font-weight: 500;
}

.model-api-protocol-probe {
  margin-top: 8px;
  padding: 10px 12px;
  border: 1px solid rgb(232 237 244);
  border-radius: 8px;
  background: rgb(250 251 253);
}

.model-api-protocol-probe-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.model-api-protocol-probe-title {
  color: rgb(100 116 139);
  font-size: 11.5px;
  font-weight: 500;
}

.model-api-protocol-probe-meta {
  color: rgb(148 163 184);
  font-size: 10.5px;
  font-variant-numeric: tabular-nums;
}

.model-api-protocol-probe-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 29px;
  padding: 4px 0;
}

.model-api-protocol-probe-row + .model-api-protocol-probe-row,
.model-api-protocol-probe-error + .model-api-protocol-probe-row {
  border-top: 1px dashed rgb(232 237 244);
}

.model-api-protocol-probe-error {
  display: -webkit-box;
  margin: -2px 0 3px 23px;
  overflow: hidden;
  color: rgb(180 83 9);
  font-size: 10.5px;
  line-height: 1.45;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.model-api-protocol-probe-dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 15px;
  height: 15px;
  border-radius: 50%;
  color: white;
  background: rgb(203 213 225);
  font-size: 10px;
  font-weight: 800;
  line-height: 1;
}

.model-api-protocol-probe-dot.is-ok {
  background: rgb(16 185 129);
}

.model-api-protocol-probe-dot.is-bad {
  background: rgb(239 68 68);
}

.model-api-protocol-probe-dot.is-pending {
  border: 1.5px solid rgb(203 213 225);
  border-top-color: rgb(22 119 255);
  background: transparent;
  animation: model-api-protocol-spin 0.8s linear infinite;
}

.model-api-protocol-probe-name {
  color: rgb(51 65 85);
  font-size: 11.5px;
  font-weight: 600;
}

.model-api-protocol-probe-endpoint {
  color: rgb(148 163 184);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
}

.model-api-protocol-probe-result {
  margin-left: auto;
  flex: none;
  color: rgb(148 163 184);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.model-api-protocol-probe-result.is-ok {
  color: rgb(4 120 87);
}

.model-api-protocol-probe-result.is-bad {
  color: rgb(220 38 38);
}

.model-api-protocol-verdict {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 2px 6px;
  margin-top: 6px;
  padding: 7px 9px;
  border: 1px solid rgb(191 219 254);
  border-radius: 6px;
  background: rgb(239 246 255);
  color: rgb(30 64 175);
  font-size: 11.5px;
  line-height: 1.45;
}

.model-api-protocol-verdict strong {
  font-size: 11.5px;
  font-weight: 600;
}

.model-api-protocol-verdict.is-ok {
  border-color: rgb(167 243 208);
  color: rgb(6 95 70);
  background: rgb(236 253 245);
}

.model-api-protocol-verdict.is-warn {
  border-color: rgb(253 230 138);
  color: rgb(146 64 14);
  background: rgb(255 251 235);
}

.model-api-protocol-verdict.is-warn strong {
  color: rgb(120 53 15);
}

@keyframes model-api-protocol-spin {
  to {
    transform: rotate(360deg);
  }
}

.provider-select-trigger {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  cursor: pointer;
}

.provider-menu,
.model-picker-menu {
  position: absolute;
  z-index: 60;
  overflow: hidden;
  border: 1px solid rgb(226 232 240);
  border-radius: 9px;
  background: white;
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.14);
}

.provider-menu {
  left: 0;
  right: 0;
  top: calc(100% + 4px);
  max-height: 16rem;
  overflow-y: auto;
  padding: 0.25rem;
}

.provider-menu-item,
.model-picker-item {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 0.5rem;
  border-radius: 6px;
  padding: 0.4rem 0.5rem;
  text-align: left;
  cursor: pointer;
  transition: background-color 140ms;
}

.advanced-options-toggle {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  border: 1px solid #e8edf4;
  border-radius: 7px;
  background: rgb(248 250 252);
  padding: 0.5rem 0.625rem;
  color: rgb(51 65 85);
  font-size: 0.78125rem;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
  transition: border-color 140ms, color 140ms, background-color 140ms;
}

.advanced-options-toggle:hover,
.advanced-options-toggle-open {
  border-color: rgb(203 213 225);
  color: rgb(15 23 42);
}

.token-preset-row {
  /* 固定 4 列栅格：输入上下文与输出上限两列档位完全一致，逐行对齐；
     8 档分两行，窄弹窗（max-w-xl）下也不会挤压换行。 */
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.25rem;
  margin-top: 0.35rem;
}

.token-preset-button {
  height: 22px;
  border: 1px solid transparent;
  border-radius: 5px;
  background: rgb(238 242 246);
  padding: 0 0.2rem;
  color: rgb(71 85 105);
  font-size: 0.6875rem;
  font-variant-numeric: tabular-nums;
  line-height: 1.4;
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: pointer;
  transition: background-color 120ms, border-color 120ms, color 120ms;
}

.token-preset-button:hover {
  background: rgb(226 232 240);
  color: rgb(15 23 42);
}

.token-preset-button-active {
  border-color: rgb(22 119 255);
  background: white;
  color: rgb(22 119 255);
  font-weight: 600;
}

.thinking-mode-section {
  padding-bottom: 0.875rem;
}

.advanced-context-section {
  border-top: 1px solid #e6ebf2;
  padding-top: 0.875rem;
}

.advanced-section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}

.advanced-section-title {
  color: rgb(15 23 42);
  font-size: 0.78125rem;
  font-weight: 600;
}

.advanced-section-description {
  margin-top: 0.125rem;
  color: rgb(100 116 139);
  font-size: 0.71875rem;
}

.thinking-mode-capsule {
  position: relative;
  display: inline-flex;
  cursor: pointer;
  align-items: center;
  gap: 0.375rem;
  user-select: none;
}

.thinking-mode-capsule-primary {
  flex-shrink: 0;
  white-space: nowrap;
}

.thinking-mode-capsule-label {
  font-size: 0.75rem;
  font-weight: 500;
  color: rgb(51 65 85);
  white-space: nowrap;
}

.thinking-mode-capsule-state {
  font-size: 0.71875rem;
  font-weight: 500;
  color: rgb(100 116 139);
  white-space: nowrap;
}

.thinking-mode-capsule-on .thinking-mode-capsule-state {
  color: rgb(22 163 74);
}

.thinking-mode-capsule-track {
  position: relative;
  display: inline-flex;
  align-items: center;
  width: 32px;
  height: 18px;
  border-radius: 9999px;
  background: rgb(203 213 225);
  padding: 2px;
  flex-shrink: 0;
  transition: background-color 150ms;
}

.thinking-mode-capsule-thumb {
  width: 14px;
  height: 14px;
  border-radius: 9999px;
  background: white;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.22);
  transition: transform 150ms;
}

.thinking-mode-capsule-on .thinking-mode-capsule-track {
  background: rgb(22 163 74);
}

.thinking-mode-capsule-on .thinking-mode-capsule-thumb {
  transform: translateX(14px);
}

.thinking-mode-capsule input:focus-visible ~ .thinking-mode-capsule-track {
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.28);
}

.model-form-switch {
  display: inline-flex;
  align-items: center;
  width: 32px;
  height: 18px;
  border-radius: 9999px;
  background: rgb(203 213 225);
  padding: 2px;
  transition: background-color 150ms, box-shadow 150ms;
}

input:focus-visible + .model-form-switch {
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.28);
}

.model-form-switch-on {
  background: rgb(22 119 255);
}

.model-form-switch-thumb {
  width: 14px;
  height: 14px;
  border-radius: 9999px;
  background: white;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.22);
  transition: transform 150ms;
}

.model-form-switch-on .model-form-switch-thumb {
  transform: translateX(14px);
}

.thinking-provider-tip {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  margin-top: 0.625rem;
  border: 1px solid rgb(191 219 254);
  border-radius: 7px;
  background: rgb(239 246 255);
  padding: 0.5rem 0.625rem;
  color: rgb(30 64 175);
  font-size: 0.71875rem;
  line-height: 1.45;
}

.thinking-provider-tip-label {
  flex-shrink: 0;
  border-radius: 9999px;
  background: rgb(219 234 254);
  padding: 0.1rem 0.4rem;
  color: rgb(30 64 175);
  font-size: 0.65625rem;
  font-weight: 700;
  line-height: 1.3;
  white-space: nowrap;
}

.thinking-options-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.5rem;
}

.default-reasoning-effort-row,
.supported-reasoning-section {
  border-top: 1px solid #e6ebf2;
  margin-top: 0.75rem;
  padding-top: 0.75rem;
}

.default-reasoning-effort-field {
  max-width: 18rem;
}

.default-reasoning-effort-select {
  width: 100%;
}

.thinking-option-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.5rem;
  border: 1px solid #e5eaf1;
  border-radius: 7px;
  background: white;
  padding: 0.55rem 0.65rem;
}

.thinking-option-card .thinking-mode-capsule {
  flex-shrink: 0;
  margin-top: 1px;
}

.thinking-effort-options {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.4rem;
  margin-top: 0.4rem;
}

.thinking-effort-option {
  display: flex;
  align-items: flex-start;
  gap: 0.4rem;
  min-width: 0;
  border: 1px solid rgb(226 232 240);
  border-radius: 7px;
  background: white;
  padding: 0.45rem 0.5rem;
  color: rgb(51 65 85);
  font-size: 0.75rem;
  cursor: pointer;
  transition: border-color 140ms, background-color 140ms;
}

.thinking-effort-option:hover {
  border-color: rgb(147 197 253);
}

.thinking-effort-option-selected {
  border-color: rgb(96 165 250);
  background: rgb(239 246 255);
}

.thinking-effort-label {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 0.1rem;
}

.thinking-effort-description {
  color: rgb(100 116 139);
  font-size: 0.65625rem;
  line-height: 1.3;
}

@media (max-width: 640px) {
  .thinking-provider-tip {
    flex-direction: column;
    gap: 0.35rem;
  }

  .model-type-seg {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .model-api-protocol-seg {
    grid-template-columns: 1fr;
  }

  .thinking-options-grid,
  .thinking-effort-options {
    grid-template-columns: 1fr;
  }
}

.provider-menu-item:hover,
.model-picker-item:hover {
  background: rgb(239 246 255);
}

.provider-menu-item-active {
  background: rgb(239 246 255);
  color: rgb(29 78 216);
}

.model-picker-menu {
  left: 0;
  right: 0;
  top: calc(100% + 4px);
  max-height: 14rem;
  overflow-y: auto;
}

/* 下方空间不足时向上展开，避免候选列表被抽屉底部裁切 */
.model-picker-menu-up {
  top: auto;
  bottom: calc(100% + 4px);
  box-shadow: 0 -12px 28px rgba(15, 23, 42, 0.14);
}

/* 诊断通知：贴近抽屉最上方悬浮，不占据滚动区文档流，避免推挤下方表单 */
.model-diagnostic-toast {
  position: absolute;
  top: 0.75rem;
  left: 50%;
  transform: translateX(-50%);
  z-index: 80;
  width: min(28rem, calc(100% - 1.5rem));
  overflow: hidden;
  border: 1px solid rgb(226 232 240);
  border-radius: 10px;
  background: white;
  box-shadow: 0 14px 34px rgba(15, 23, 42, 0.18);
}

.model-diagnostic-toast-error {
  border-color: rgb(254 202 202);
}

.model-diagnostic-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  min-width: 0;
  max-width: min(14rem, 42vw);
  padding: 0.25rem 0.6rem;
  border: 1px solid rgb(226 232 240);
  border-radius: 9999px;
  background: rgb(248 250 252);
  color: rgb(71 85 105);
  font-size: 0.7rem;
  line-height: 1.4;
  cursor: pointer;
  transition: border-color 150ms, color 150ms, background-color 150ms;
}

.model-diagnostic-pill:hover {
  border-color: rgba(22, 119, 255, 0.35);
  background: white;
  color: rgb(9 88 217);
}

.model-diagnostic-progress {
  height: 2px;
  background: rgb(16 185 129);
  transform-origin: left center;
  animation: model-diagnostic-countdown 4s linear forwards;
}

@keyframes model-diagnostic-countdown {
  from { transform: scaleX(1); }
  to { transform: scaleX(0); }
}

.model-picker-item {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  border-radius: 0;
  padding: 0.45rem 0.7rem;
}

.model-picker-close {
  display: inline-flex;
  width: 1.375rem;
  height: 1.375rem;
  align-items: center;
  justify-content: center;
  border-radius: 9999px;
  color: rgb(100 116 139);
  font-size: 1.125rem;
  line-height: 1;
  cursor: pointer;
}

.model-picker-close:hover {
  background: rgb(241 245 249);
  color: rgb(30 41 59);
}

.discover-model-button {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  gap: 0.3rem;
  border-left: 1px solid #e6ebf2;
  background: rgb(248 250 252);
  padding: 0 0.7rem;
  color: rgb(22 119 255);
  font-size: 0.75rem;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 140ms, color 140ms;
}

.discover-model-button:hover:not(:disabled) {
  background: rgb(239 246 255);
  color: rgb(9 88 217);
}

.discover-model-button:disabled {
  cursor: not-allowed;
  opacity: 0.48;
  color: rgb(148 163 184);
}

.status-switch {
  display: inline-flex;
  width: 1.95rem;
  height: 1.1rem;
  align-items: center;
  border-radius: 9999px;
  padding: 0.125rem;
  transition: background-color 150ms;
}

.status-switch-on {
  justify-content: flex-end;
  background: rgb(22 119 255);
}

.status-switch-off {
  justify-content: flex-start;
  background: rgb(209 213 219);
}

.status-switch-knob {
  display: block;
  width: 0.85rem;
  height: 0.85rem;
  border-radius: 9999px;
  background: white;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.2);
}
</style>
