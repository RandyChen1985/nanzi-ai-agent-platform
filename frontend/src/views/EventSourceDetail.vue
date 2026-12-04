<script setup lang="ts">
/**
 * 事件来源详情：接入 / 映射 / 路由 分标签；映射用可视化对照表。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeftIcon } from '@heroicons/vue/24/outline'
import { agentApi, type AIAgent } from '../api/agent'
import {
  DISPATCH_MODE_LABELS,
  buildIngestUrl,
  buildOutcomeUrl,
  eventIngressApi,
  type DispatchMode,
  type DryRunResult,
  type EventRoute,
  type EventSource,
  type IntegrationProbeResult,
  type IpPolicyRule,
  type SourceMdDocument,
  type SourceMdPreviewResult,
} from '../api/eventIngress'
import Modal from '../components/Modal.vue'
import { useConfirm } from '../composables/useConfirm'
import { useToast } from '../composables/useToast'
import { copyToClipboard } from '../utils/clipboard'
import EventCenterOpsHelpDrawer from '../components/events/EventCenterOpsHelpDrawer.vue'
import {
  buildIntegrationBashScript,
  buildIntegrationPythonScript,
} from '../utils/eventIntegrationScripts'
import {
  PLATFORM_MAPPING_FIELDS,
  buildSampleSkeletonFromDraft,
  draftToRows,
  emptyMappingRows,
  evaluateDryRun,
  extractMappingPaths,
  flattenSamplePaths,
  missingPathsInSample,
  rowsToDraft,
  type MappingTableRow,
} from '../utils/eventMappingTable'

type DetailTab = 'access' | 'mapping' | 'routes' | 'ip_policy'

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()
const { confirm } = useConfirm()

const sourceId = computed(() => String(route.params.id || ''))
const loading = ref(false)
const saving = ref(false)
const source = ref<EventSource | null>(null)
const agents = ref<AIAgent[]>([])
const routes = ref<EventRoute[]>([])

const verifyHeader = ref('x-signature')
const verifyPrefix = ref('')
const name = ref('')
const description = ref('')

const mappingText = ref('{\n  "external_id": "$.id",\n  "type_template": "event.default",\n  "summary": "$.message"\n}')
const mappingRows = ref<MappingTableRow[]>(emptyMappingRows())
const syncingFromRows = ref(false)
const showAdvancedJson = ref(false)
const showOutcomeHelp = ref(false)
const showOpsHelp = ref(false)
const opsHelpStartOnDocs = ref(false)
const probeLoading = ref(false)
const probeResult = ref<IntegrationProbeResult | null>(null)

function openOpsHelp(startOnDocs = false) {
  opsHelpStartOnDocs.value = startOnDocs
  showOpsHelp.value = true
}

function closeOpsHelp() {
  showOpsHelp.value = false
  opsHelpStartOnDocs.value = false
}

function handleOpsHelpAction(type: 'create' | 'create-template' | 'inbound' | 'open-source') {
  if (type === 'create' || type === 'create-template') {
    closeOpsHelp()
    router.push('/dashboard/event-sources')
    return
  }
  if (type === 'inbound') {
    closeOpsHelp()
    router.push({
      path: '/dashboard/event-sources',
      query: {
        tab: 'inbound',
        ...(source.value?.source_key ? { source_key: source.value.source_key } : {}),
      },
    })
    return
  }
  if (type === 'open-source') {
    closeOpsHelp()
    activeTab.value = 'mapping'
  }
}

const sampleBodyText = ref('{\n  "id": "demo-1",\n  "message": "hello"\n}')
const sampleHeadersText = ref('{}')
const userHint = ref('')
const dryRunBodyText = ref('{\n  "id": "demo-1",\n  "message": "hello"\n}')
const dryRunResult = ref<DryRunResult | null>(null)
const assistNotes = ref<string | null>(null)
const rotatedSecret = ref<string | null>(null)

const showRouteForm = ref(false)
const editingRouteId = ref<string | null>(null)
const routeForm = ref({
  type_pattern: '*',
  dispatch_mode: 'direct' as DispatchMode,
  target_agent_id: '',
  priority: 100,
  enabled: true,
  prompt_template: '',
})

/** 导出 / 导入 MD 面板 */
const showExportMd = ref(false)
const exportIncludeSecret = ref(false)
const exportReadable = ref(true)
const exportMarkdownText = ref('')
const exportBusy = ref(false)

const showImportMd = ref(false)
const importMarkdownText = ref('')
const importUseAi = ref(false)
const importKeepEnabled = ref(true)
const importBusy = ref(false)
const importPreview = ref<SourceMdPreviewResult | null>(null)
const importFileInput = ref<HTMLInputElement | null>(null)

const previewDoc = computed(() => importPreview.value?.document ?? null)
const previewVerifyHeader = computed(
  () => previewDoc.value?.verify?.header || previewDoc.value?.verify_header || '—',
)
const previewVerifyPrefix = computed(() => {
  const p = previewDoc.value?.verify?.prefix ?? previewDoc.value?.verify_prefix
  return p === undefined || p === null || p === '' ? '（无前缀）' : String(p)
})
const previewRoutes = computed(() => previewDoc.value?.routes || [])
const previewMappingKeys = computed(() => {
  const m = previewDoc.value?.mapping
  if (!m || typeof m !== 'object') return [] as string[]
  return Object.keys(m)
})

function resetRouteForm() {
  editingRouteId.value = null
  routeForm.value = {
    type_pattern: '*',
    dispatch_mode: 'direct',
    target_agent_id: agents.value[0]?.id || '',
    priority: 100,
    enabled: true,
    prompt_template: '',
  }
}

function openCreateRoute() {
  resetRouteForm()
  showRouteForm.value = true
}

function openEditRoute(row: EventRoute) {
  editingRouteId.value = row.id
  routeForm.value = {
    type_pattern: row.type_pattern || '*',
    dispatch_mode: (row.dispatch_mode === 'orchestrated' ? 'orchestrated' : 'direct') as DispatchMode,
    target_agent_id: row.target_agent_id || '',
    priority: Number(row.priority) || 100,
    enabled: !!row.enabled,
    prompt_template: row.prompt_template || '',
  }
  showRouteForm.value = true
}

function closeRouteForm() {
  showRouteForm.value = false
  editingRouteId.value = null
}

const TAB_QUERY_KEYS: DetailTab[] = ['access', 'mapping', 'routes', 'ip_policy']

const ipPolicyRules = ref<IpPolicyRule[]>([])
const ipPolicyFieldErrors = ref<Record<number, string>>({})

const activeTab = computed<DetailTab>({
  get() {
    const q = String(route.query.tab || 'access')
    return (TAB_QUERY_KEYS.includes(q as DetailTab) ? q : 'access') as DetailTab
  },
  set(tab: DetailTab) {
    router.replace({
      path: route.path,
      query: { ...route.query, tab },
    })
  },
})

const ingestUrl = computed(() =>
  source.value ? buildIngestUrl(source.value.source_key) : '',
)

const OUTCOME_EVENT_PLACEHOLDER = '<event_id>'
const outcomeQueryExample = computed(() => buildOutcomeUrl(OUTCOME_EVENT_PLACEHOLDER))

const sampleObject = computed<Record<string, any> | null>(() => {
  try {
    const obj = JSON.parse(sampleBodyText.value)
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) return obj
  } catch {
    /* ignore */
  }
  return null
})

const samplePaths = computed(() =>
  sampleObject.value ? flattenSamplePaths(sampleObject.value) : ([] as string[]),
)

const currentDraftObject = computed(() => {
  try {
    return rowsToDraft(mappingRows.value) as Record<string, unknown>
  } catch {
    return {} as Record<string, unknown>
  }
})

const missingSamplePaths = computed(() =>
  missingPathsInSample(currentDraftObject.value, sampleObject.value),
)

const dryRunVerdict = computed(() => evaluateDryRun(dryRunResult.value))

/** 发布门槛：最近一次试投必须通过（忽略心跳除外）。 */
const lastDryRunPassed = ref(false)

function pathChoices(...extra: string[]): string[] {
  // 下拉只给「样例里真实存在」的路径，避免把映射路径和无关 demo 字段混在一起误导。
  const set = new Set<string>(samplePaths.value)
  for (const p of extra) {
    const t = (p || '').trim()
    if (t && samplePaths.value.includes(t)) set.add(t)
  }
  return Array.from(set).sort()
}

function alignSampleToDraft(draft: Record<string, any> | null | undefined) {
  const paths = extractMappingPaths(draft)
  if (!paths.length) return
  const missing = missingPathsInSample(draft, sampleObject.value)
  if (!missing.length) return
  const skeleton = buildSampleSkeletonFromDraft(draft)
  sampleBodyText.value = JSON.stringify(skeleton, null, 2)
  dryRunBodyText.value = JSON.stringify(skeleton, null, 2)
}

const fieldDefByKey = Object.fromEntries(
  PLATFORM_MAPPING_FIELDS.map((f) => [f.key, f]),
) as Record<string, (typeof PLATFORM_MAPPING_FIELDS)[number]>

function buildOutcomeCurlTemplate(): string {
  return `curl -s -H "Authorization: Bearer <密钥>" "${buildOutcomeUrl(OUTCOME_EVENT_PLACEHOLDER)}"`
}

function parseJsonObject(text: string, label: string): Record<string, any> {
  try {
    const value = JSON.parse(text)
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
      throw new Error(`${label} 须为 JSON 对象`)
    }
    return value
  } catch (e: any) {
    throw new Error(e?.message || `${label} JSON 无效`)
  }
}

function applyDraftToEditors(draft: Record<string, any> | null | undefined) {
  if (draft && typeof draft === 'object') {
    mappingText.value = JSON.stringify(draft, null, 2)
    mappingRows.value = draftToRows(draft)
    alignSampleToDraft(draft)
  } else {
    mappingRows.value = emptyMappingRows()
  }
  lastDryRunPassed.value = false
  dryRunResult.value = null
}
function syncTextFromRows() {
  syncingFromRows.value = true
  mappingText.value = JSON.stringify(rowsToDraft(mappingRows.value), null, 2)
  nextTick(() => {
    syncingFromRows.value = false
  })
}

function onRowChange() {
  syncTextFromRows()
  lastDryRunPassed.value = false
}
watch(mappingText, (text) => {
  if (syncingFromRows.value) return
  try {
    const draft = JSON.parse(text)
    if (draft && typeof draft === 'object' && !Array.isArray(draft)) {
      mappingRows.value = draftToRows(draft)
      lastDryRunPassed.value = false
    }
  } catch {
    /* 编辑中的非法 JSON 不回写对照表 */
  }
})

watch(sampleBodyText, (text) => {
  lastDryRunPassed.value = false
  // 试投 body 默认跟着样例走，避免两边不一致
  if (dryRunBodyText.value.trim() === '' || dryRunBodyText.value.includes('"demo-1"')) {
    dryRunBodyText.value = text
  }
})

async function loadSource() {
  loading.value = true
  try {
    const row = await eventIngressApi.getSource(sourceId.value)
    source.value = row
    name.value = row.name
    description.value = row.description || ''
    verifyHeader.value = row.verify_header || 'x-signature'
    verifyPrefix.value = row.verify_prefix || ''
    const draft = row.mapping_draft || row.mapping_spec
    applyDraftToEditors(draft || undefined)
    syncIpPolicyFromSource(row)
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载来源失败', 'error')
  } finally {
    loading.value = false
  }
}

async function loadRoutes() {
  if (!source.value) return
  try {
    const data = await eventIngressApi.listRoutes({ source_key: source.value.source_key })
    routes.value = data.items || []
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载路由失败', 'error')
  }
}

async function loadAgents() {
  try {
    const res = await agentApi.listAllowedAgents()
    agents.value = Array.isArray(res.data) ? res.data : []
    if (!routeForm.value.target_agent_id && agents.value[0]) {
      routeForm.value.target_agent_id = agents.value[0].id
    }
  } catch (e) {
    console.error(e)
  }
}

async function copyIngestUrl() {
  if (!ingestUrl.value) return
  const ok = await copyToClipboard(ingestUrl.value)
  showToast(ok ? '已复制入站地址' : '复制失败', ok ? 'success' : 'error')
}

async function copyOutcomeCurl() {
  const ok = await copyToClipboard(buildOutcomeCurlTemplate())
  showToast(ok ? '已复制查结局 curl 模板' : '复制失败', ok ? 'success' : 'error')
}

function integrationScriptOpts() {
  const origin = typeof window !== 'undefined' ? window.location.origin : 'https://example.com'
  return {
    origin,
    sourceKey: source.value?.source_key || '',
    verifyHeader: verifyHeader.value.trim() || 'x-signature',
    verifyPrefix: verifyPrefix.value,
    sampleBodyJson: sampleBodyText.value.trim() || undefined,
  }
}

async function copyIntegrationBashScript() {
  if (!source.value?.source_key) return
  const ok = await copyToClipboard(buildIntegrationBashScript(integrationScriptOpts()))
  showToast(ok ? '已复制对接 bash 脚本' : '复制失败', ok ? 'success' : 'error')
}

function downloadIntegrationBashScript() {
  if (!source.value?.source_key) return
  const text = buildIntegrationBashScript(integrationScriptOpts())
  const blob = new Blob([text], { type: 'text/x-sh;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `nanzi-event-${source.value.source_key}-probe.sh`
  a.click()
  URL.revokeObjectURL(url)
  showToast('已下载对接脚本', 'success')
}

async function copyIntegrationPythonScript() {
  if (!source.value?.source_key) return
  const ok = await copyToClipboard(buildIntegrationPythonScript(integrationScriptOpts()))
  showToast(ok ? '已复制对接 Python 脚本' : '复制失败', ok ? 'success' : 'error')
}

async function runIntegrationProbe() {
  if (!source.value) return
  probeLoading.value = true
  probeResult.value = null
  try {
    // 验通前按映射补齐样例缺字段，避免还停在通用 demo-1
    alignSampleToDraft(currentDraftObject.value)
    let body: Record<string, unknown> | undefined
    try {
      body = JSON.parse(sampleBodyText.value || '{}') as Record<string, unknown>
    } catch {
      body = undefined
    }
    probeResult.value = await eventIngressApi.integrationProbe(
      source.value.id,
      body ? { body } : {},
    )
    showToast(
      probeResult.value.ok ? '验通通过' : '验通未全部通过，请看步骤说明',
      probeResult.value.ok ? 'success' : 'error',
    )
  } catch (e: any) {
    showToast(portalErrorMessage(e, '一键验通失败'), 'error')
  } finally {
    probeLoading.value = false
  }
}

async function saveBasics() {
  if (!source.value) return
  saving.value = true
  try {
    source.value = await eventIngressApi.updateSource(source.value.id, {
      name: name.value.trim(),
      description: description.value.trim() || null,
      verify_header: verifyHeader.value.trim() || 'x-signature',
      verify_prefix: verifyPrefix.value.trim() || null,
    })
    showToast('已保存基本信息', 'success')
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '保存失败', 'error')
  } finally {
    saving.value = false
  }
}

async function rotateSecret() {
  if (!source.value) return
  if (
    !(await confirm({
      title: '轮换来源密钥',
      message: '轮换后旧密钥立即失效，确认继续？',
      danger: true,
      confirmText: '确认轮换',
    }))
  ) {
    return
  }
  try {
    const out = await eventIngressApi.rotateSecret(source.value.id)
    rotatedSecret.value = out.secret
    source.value = await eventIngressApi.getSource(source.value.id)
    showToast('密钥已轮换，请立即复制明文（只显示一次）', 'success')
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '轮换失败', 'error')
  }
}

async function copySecret() {
  if (!rotatedSecret.value) return
  const ok = await copyToClipboard(rotatedSecret.value)
  showToast(ok ? '已复制密钥' : '复制失败', ok ? 'success' : 'error')
}

function currentMappingDraft(): Record<string, any> {
  syncTextFromRows()
  return parseJsonObject(mappingText.value, '映射草稿')
}

async function saveDraft() {
  if (!source.value) return
  saving.value = true
  try {
    const mapping_draft = currentMappingDraft()
    source.value = await eventIngressApi.saveMappingDraft(source.value.id, mapping_draft)
    applyDraftToEditors(source.value.mapping_draft || mapping_draft)
    showToast('草稿已保存', 'success')
  } catch (e: any) {
    showToast(e?.message || e?.response?.data?.detail || '保存草稿失败', 'error')
  } finally {
    saving.value = false
  }
}

async function assistFromSample() {
  if (!source.value) return
  let sample_body: Record<string, any>
  try {
    sample_body = parseJsonObject(sampleBodyText.value, '样例 body')
  } catch (e: any) {
    showToast(e?.message || '样例 JSON 无效', 'error')
    return
  }
  saving.value = true
  assistNotes.value = null
  try {
    let sample_headers: Record<string, string> = {}
    if (sampleHeadersText.value.trim()) {
      const raw = parseJsonObject(sampleHeadersText.value, '样例 headers')
      sample_headers = Object.fromEntries(
        Object.entries(raw).map(([k, v]) => [k, String(v)]),
      )
    }
    const out = await eventIngressApi.assistMapping(source.value.id, {
      sample_body,
      sample_headers,
      user_hint: userHint.value.trim() || undefined,
    })
    applyDraftToEditors(out.mapping_draft)
    dryRunBodyText.value = JSON.stringify(sample_body, null, 2)
    source.value = out.source
    assistNotes.value = out.notes || null
    if (out.verify_header) {
      verifyHeader.value = out.verify_header
    }
    if (out.verify_prefix !== undefined && out.verify_prefix !== null) {
      verifyPrefix.value = out.verify_prefix
    } else if (out.source?.verify_prefix !== undefined) {
      verifyPrefix.value = out.source.verify_prefix || ''
    }
    showToast('AI 已填写映射，请核对对照表后试投', 'success')
  } catch (e: any) {
    showToast(e?.message || e?.response?.data?.detail || 'AI 填写失败', 'error')
  } finally {
    saving.value = false
  }
}

async function runDryRun() {
  if (!source.value) return
  saving.value = true
  dryRunResult.value = null
  try {
    const mapping_draft = currentMappingDraft()
    await eventIngressApi.saveMappingDraft(source.value.id, mapping_draft)
    const body = parseJsonObject(dryRunBodyText.value, '试投 body')
    dryRunResult.value = await eventIngressApi.dryRun(source.value.id, {
      body,
      use_draft: true,
      persist: false,
      enqueue: false,
      verify: false,
    })
    source.value = await eventIngressApi.getSource(source.value.id)
    const verdict = evaluateDryRun(dryRunResult.value)
    lastDryRunPassed.value = verdict.ok
    if (verdict.ok) {
      showToast('试投通过：标准字段已解析出有效值', 'success')
    } else {
      showToast(`试投未通过：${verdict.reasons[0] || '请检查映射与样例'}`, 'error')
    }
  } catch (e: any) {
    lastDryRunPassed.value = false
    showToast(e?.message || e?.response?.data?.detail || '试投失败', 'error')
  } finally {
    saving.value = false
  }
}

async function publishDraft() {
  if (!source.value) return
  if (missingSamplePaths.value.length) {
    showToast(
      `样例缺少映射路径：${missingSamplePaths.value.join(', ')}。请先改样例或对照表，再试投通过后发布`,
      'error',
    )
    return
  }
  if (!lastDryRunPassed.value) {
    showToast('请先用当前样例「试投校验」并看到通过，再发布——这是保证结果正确的硬门槛', 'error')
    return
  }
  if (
    !(await confirm({
      title: '发布映射',
      message: '试投已通过。发布后运行时将使用当前草稿映射，确认发布？',
      confirmText: '确认发布',
    }))
  ) {
    return
  }
  saving.value = true
  try {
    const mapping_draft = currentMappingDraft()
    await eventIngressApi.saveMappingDraft(source.value.id, mapping_draft)
    source.value = await eventIngressApi.publishMapping(source.value.id)
    showToast('已发布映射', 'success')
  } catch (e: any) {
    showToast(e?.message || e?.response?.data?.detail || '发布失败', 'error')
  } finally {
    saving.value = false
  }
}

async function saveRoute() {
  if (!source.value) return
  if (!routeForm.value.target_agent_id) {
    showToast('请选择目标智能体', 'error')
    return
  }
  saving.value = true
  try {
    const payload = {
      type_pattern: routeForm.value.type_pattern.trim() || '*',
      dispatch_mode: routeForm.value.dispatch_mode,
      target_agent_id: routeForm.value.target_agent_id,
      priority: Number(routeForm.value.priority) || 100,
      enabled: routeForm.value.enabled,
      prompt_template: routeForm.value.prompt_template.trim() || null,
    }
    if (editingRouteId.value) {
      await eventIngressApi.updateRoute(editingRouteId.value, payload)
      showToast('路由已更新', 'success')
    } else {
      await eventIngressApi.createRoute({
        source_key: source.value.source_key,
        ...payload,
      })
      showToast('路由已创建', 'success')
    }
    closeRouteForm()
    await loadRoutes()
  } catch (e: any) {
    showToast(
      e?.response?.data?.detail || (editingRouteId.value ? '更新路由失败' : '创建路由失败'),
      'error',
    )
  } finally {
    saving.value = false
  }
}

async function toggleRoute(row: EventRoute) {
  try {
    await eventIngressApi.updateRoute(row.id, { enabled: !row.enabled })
    await loadRoutes()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '更新路由失败', 'error')
  }
}

async function deleteRoute(row: EventRoute) {
  if (
    !(await confirm({
      title: '删除路由',
      message: `确认删除路由「${row.type_pattern}」？删除后不可恢复。`,
      danger: true,
      confirmText: '确认删除',
    }))
  ) {
    return
  }
  saving.value = true
  try {
    await eventIngressApi.deleteRoute(row.id)
    if (editingRouteId.value === row.id) closeRouteForm()
    showToast('路由已删除', 'success')
    await loadRoutes()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '删除路由失败', 'error')
  } finally {
    saving.value = false
  }
}

const canExportMd = computed(() => {
  const s = source.value
  if (!s) return false
  return Boolean(s.mapping_spec || s.mapping_draft)
})

function syncIpPolicyFromSource(row: EventSource | null | undefined) {
  const raw = row?.ip_policy
  ipPolicyRules.value = Array.isArray(raw)
    ? raw.map((r) => ({ pattern: r.pattern, action: r.action === 'deny' ? 'deny' : 'allow' }))
    : []
  ipPolicyFieldErrors.value = {}
}

function validateIpPolicyPattern(pattern: string): string | null {
  const p = pattern.trim()
  if (!p) return '请填写 IP、CIDR 或通配 pattern'
  if (p === '0.0.0.0') return null
  if (p.includes('/')) {
    const cidrParts = p.split('/')
    if (cidrParts.length !== 2) return 'CIDR 格式须为 IPv4/掩码，如 10.20.0.0/16'
    const [ipPart, prefixPart] = cidrParts
    if (!prefixPart || !/^\d+$/.test(prefixPart)) return '掩码须为 0–32'
    const prefix = Number(prefixPart)
    if (prefix < 0 || prefix > 32) return '掩码须为 0–32'
    const octets = (ipPart || '').split('.')
    if (octets.length !== 4) return 'CIDR 格式须为 IPv4/掩码，如 10.20.0.0/16'
    for (const part of octets) {
      if (!/^\d+$/.test(part)) return 'IP 每段须为 0–255'
      const n = Number(part)
      if (n < 0 || n > 255) return 'IP 每段须为 0–255'
    }
    return null
  }
  const parts = p.split('.')
  if (parts.length !== 4) return '须为四段，如 10.20.0.0/16、10.10.*.* 或 1.2.3.4'
  let seenWildcard = false
  for (const part of parts) {
    if (part === '*') {
      seenWildcard = true
      continue
    }
    if (seenWildcard) return '通配符后不能再写具体数字'
    if (!/^\d+$/.test(part)) return '每段须为 0–255 或 *'
    const n = Number(part)
    if (n < 0 || n > 255) return '每段须为 0–255 或 *'
  }
  return null
}

function addIpPolicyRule() {
  ipPolicyRules.value.push({ pattern: '', action: 'allow' })
}

function removeIpPolicyRule(index: number) {
  ipPolicyRules.value.splice(index, 1)
  const next: Record<number, string> = {}
  for (const [k, v] of Object.entries(ipPolicyFieldErrors.value)) {
    const i = Number(k)
    if (i < index) next[i] = v
    else if (i > index) next[i - 1] = v
  }
  ipPolicyFieldErrors.value = next
}

function moveIpPolicyRule(index: number, delta: -1 | 1) {
  const target = index + delta
  if (target < 0 || target >= ipPolicyRules.value.length) return
  const copy = [...ipPolicyRules.value]
  const [row] = copy.splice(index, 1)
  if (!row) return
  copy.splice(target, 0, row)
  ipPolicyRules.value = copy
  ipPolicyFieldErrors.value = {}
}

function setAllowAllIpPolicy() {
  ipPolicyRules.value = [{ pattern: '0.0.0.0', action: 'allow' }]
  ipPolicyFieldErrors.value = {}
}

function validateIpPolicyForm(): boolean {
  const errors: Record<number, string> = {}
  ipPolicyRules.value.forEach((row, index) => {
    const msg = validateIpPolicyPattern(row.pattern)
    if (msg) errors[index] = msg
  })
  ipPolicyFieldErrors.value = errors
  return Object.keys(errors).length === 0
}

async function saveIpPolicy() {
  if (!source.value) return
  if (!validateIpPolicyForm()) {
    showToast('请修正标红的 pattern 后再保存', 'error')
    return
  }
  const payload: IpPolicyRule[] | null = ipPolicyRules.value.length
    ? ipPolicyRules.value.map((r) => ({
        pattern: r.pattern.trim(),
        action: r.action,
      }))
    : null
  if (!payload) {
    if (
      !(await confirm({
        title: '清空 IP 策略',
        message: '删光后入站和查结局都会被拒绝。确认保存？',
        danger: true,
        confirmText: '确认保存',
      }))
    ) {
      return
    }
  }
  saving.value = true
  try {
    source.value = await eventIngressApi.updateSource(source.value.id, {
      ip_policy: payload,
    })
    syncIpPolicyFromSource(source.value)
    showToast('已保存 IP 策略', 'success')
  } catch (e: any) {
    showToast(portalErrorMessage(e, '保存 IP 策略失败'), 'error')
  } finally {
    saving.value = false
  }
}

function portalErrorMessage(e: any, fallback: string): string {
  const raw = e?.response?.data
  if (typeof raw === 'string') {
    try {
      const parsed = JSON.parse(raw)
      return String(parsed?.message || parsed?.detail || raw)
    } catch {
      return raw || fallback
    }
  }
  if (raw && typeof raw === 'object') {
    return String(raw.message || raw.detail || fallback)
  }
  return e?.message || fallback
}

function openExportMd() {
  exportIncludeSecret.value = false
  exportReadable.value = true
  exportMarkdownText.value = ''
  showExportMd.value = true
}

function closeExportMd() {
  showExportMd.value = false
  exportMarkdownText.value = ''
  exportBusy.value = false
}

function exportFileName(): string {
  const key = source.value?.source_key || 'source'
  return `event-source-${key}.md`
}

function downloadMarkdown(text: string, filename: string) {
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

async function runExportMd() {
  if (!source.value) return
  if (!canExportMd.value) {
    showToast('请先到「映射」页保存映射草稿或发布映射，再导出', 'error')
    return
  }
  if (exportIncludeSecret.value) {
    const ok = await confirm({
      title: '导出含明文密钥',
      message: '将导出含明文密钥的配置文件。仅限本机使用，切勿提交到 Git 或发给他人。确认继续？',
      danger: true,
      confirmText: '确认导出',
    })
    if (!ok) return
  }
  exportBusy.value = true
  try {
    exportMarkdownText.value = await eventIngressApi.exportMarkdown(source.value.id, {
      include_secret: exportIncludeSecret.value,
      readable: exportReadable.value,
    })
    showToast('已生成 Markdown', 'success')
  } catch (e: any) {
    showToast(portalErrorMessage(e, '导出失败'), 'error')
  } finally {
    exportBusy.value = false
  }
}

async function copyExportedMd() {
  if (!exportMarkdownText.value) return
  const ok = await copyToClipboard(exportMarkdownText.value)
  showToast(ok ? '已复制 Markdown' : '复制失败', ok ? 'success' : 'error')
}

function downloadExportedMd() {
  if (!exportMarkdownText.value) return
  downloadMarkdown(exportMarkdownText.value, exportFileName())
  showToast('已开始下载', 'success')
}

function openImportMd() {
  importMarkdownText.value = ''
  importUseAi.value = false
  importKeepEnabled.value = true
  importPreview.value = null
  showImportMd.value = true
}

function closeImportMd() {
  showImportMd.value = false
  importMarkdownText.value = ''
  importPreview.value = null
  importBusy.value = false
}

function pickImportFile() {
  importFileInput.value?.click()
}

async function onImportFileChange(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    importMarkdownText.value = await file.text()
    importPreview.value = null
  } catch {
    showToast('读取文件失败', 'error')
  }
}

async function runImportPreview() {
  const md = importMarkdownText.value.trim()
  if (!md) {
    showToast('请先粘贴或选择 Markdown 文件', 'error')
    return
  }
  importBusy.value = true
  importPreview.value = null
  try {
    importPreview.value = await eventIngressApi.previewImport({
      markdown: md,
      use_ai: importUseAi.value,
    })
    showToast('已解析预览，请核对后确认应用', 'success')
  } catch (e: any) {
    showToast(portalErrorMessage(e, '预览失败'), 'error')
  } finally {
    importBusy.value = false
  }
}

async function runImportApply() {
  if (!importPreview.value) {
    showToast('请先预览并核对配置', 'error')
    return
  }
  if (
    !(await confirm({
      title: '确认应用 Markdown 配置',
      message:
        '确认写入？映射会进入草稿（不会自动发布），路由按文件内容更新或新建；文件未列出的既有路由不会删除。',
      confirmText: '确认应用',
    }))
  ) {
    return
  }
  importBusy.value = true
  try {
    // 以预览结构化结果为准，避免脏文稿在 apply 时再走一遍 LLM/解析失败。
    const out = await eventIngressApi.applyImport({
      document: importPreview.value.document as SourceMdDocument,
      use_ai: false,
      keep_enabled: importKeepEnabled.value,
    })
    const warnCount = (out.warnings || []).length
    showToast(
      warnCount
        ? `已写入（${warnCount} 条提示）。映射已入草稿，请试投后发布`
        : '映射已入草稿，请试投后发布',
      'success',
    )
    closeImportMd()
    await loadSource()
    await loadRoutes()
  } catch (e: any) {
    showToast(portalErrorMessage(e, '应用失败'), 'error')
  } finally {
    importBusy.value = false
  }
}

function agentLabel(id: string) {
  const a = agents.value.find((x) => x.id === id)
  return a ? a.display_name || a.name : id
}

function dispatchLabel(mode: string) {
  if (mode === 'direct' || mode === 'orchestrated') {
    return DISPATCH_MODE_LABELS[mode]
  }
  return mode
}

watch([exportIncludeSecret, exportReadable], () => {
  // 选项变更后旧正文可能与开关不一致（尤其含密钥），强制重新生成。
  exportMarkdownText.value = ''
})

watch(sourceId, async () => {
  rotatedSecret.value = null
  dryRunResult.value = null
  assistNotes.value = null
  await loadSource()
  await loadRoutes()
})

onMounted(async () => {
  await Promise.all([loadSource(), loadAgents()])
  await loadRoutes()
})
</script>

<template>
  <div class="space-y-5">
    <div>
      <button
        type="button"
        class="mb-2 inline-flex items-center gap-1.5 text-sm font-medium text-[#86868b] transition-colors duration-150 hover:text-[#1d1d1f]"
        @click="router.push('/dashboard/event-sources')"
      >
        <ArrowLeftIcon class="h-4 w-4" />
        返回来源列表
      </button>
      <div class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 class="text-2xl font-semibold tracking-tight text-[#1d1d1f]">
            {{ source?.name || '事件来源详情' }}
          </h1>
          <p v-if="source" class="mt-1">
            <span class="rounded-lg border border-black/5 bg-black/[0.03] px-2 py-0.5 font-mono text-xs text-[#86868b]">{{
              source.source_key
            }}</span>
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            class="inline-flex items-center rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
            @click="openOpsHelp(false)"
          >
            帮助
          </button>
          <button
            type="button"
            class="inline-flex items-center rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03] disabled:opacity-50"
            :disabled="!source"
            @click="openExportMd"
          >
            导出配置 Markdown
          </button>
          <button
            type="button"
            class="inline-flex items-center rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03] disabled:opacity-50"
            :disabled="!source"
            @click="openImportMd"
          >
            导入配置 Markdown
          </button>
          <router-link
            :to="{ path: '/dashboard/inbound-events', query: source ? { source_key: source.source_key } : {} }"
            class="inline-flex items-center rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
          >
            本源入站事件
          </router-link>
        </div>
      </div>
    </div>

    <div v-if="loading && !source" class="rounded-2xl border border-black/5 bg-white p-8 text-center text-sm text-[#86868b] shadow-xs">
      加载中…
    </div>

    <template v-else-if="source">
      <div class="-mx-1 flex items-center gap-2 px-1">
        <div class="min-w-0 flex-1 overflow-x-auto" style="-webkit-overflow-scrolling: touch;">
          <div class="inline-flex min-w-full gap-0.5 rounded-xl bg-black/[0.04] p-1 sm:min-w-0">
            <button
              type="button"
              class="inline-flex shrink-0 items-center whitespace-nowrap rounded-lg px-3 py-2 text-xs font-medium transition-colors duration-150 sm:px-4 sm:text-sm"
              :class="activeTab === 'access' ? 'bg-primary/10 text-primary' : 'text-[#86868b] hover:text-[#1d1d1f]'"
              @click="activeTab = 'access'"
            >
              接入
            </button>
            <button
              type="button"
              class="inline-flex shrink-0 items-center whitespace-nowrap rounded-lg px-3 py-2 text-xs font-medium transition-colors duration-150 sm:px-4 sm:text-sm"
              :class="activeTab === 'mapping' ? 'bg-primary/10 text-primary' : 'text-[#86868b] hover:text-[#1d1d1f]'"
              @click="activeTab = 'mapping'"
            >
              映射
            </button>
            <button
              type="button"
              class="inline-flex shrink-0 items-center whitespace-nowrap rounded-lg px-3 py-2 text-xs font-medium transition-colors duration-150 sm:px-4 sm:text-sm"
              :class="activeTab === 'routes' ? 'bg-primary/10 text-primary' : 'text-[#86868b] hover:text-[#1d1d1f]'"
              @click="activeTab = 'routes'"
            >
              路由
            </button>
            <button
              type="button"
              class="inline-flex shrink-0 items-center whitespace-nowrap rounded-lg px-3 py-2 text-xs font-medium transition-colors duration-150 sm:px-4 sm:text-sm"
              :class="activeTab === 'ip_policy' ? 'bg-primary/10 text-primary' : 'text-[#86868b] hover:text-[#1d1d1f]'"
              @click="activeTab = 'ip_policy'"
            >
              IP 策略
            </button>
          </div>
        </div>
      </div>

      <!-- 接入 -->
      <section v-if="activeTab === 'access'" class="space-y-4 rounded-2xl border border-black/5 bg-white p-5 shadow-xs">
        <div>
          <h2 class="text-base font-semibold tracking-tight text-[#1d1d1f]">对接地址</h2>
          <label class="mb-1 mt-3 block text-sm font-medium text-[#1d1d1f]">入站地址（Webhook URL）</label>
          <div class="flex flex-col gap-2 sm:flex-row">
            <input
              :value="ingestUrl"
              readonly
              class="w-full rounded-xl border border-black/10 bg-black/[0.02] px-3 py-2 font-mono text-xs text-[#1d1d1f]"
            />
            <button
              type="button"
              class="shrink-0 rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
              @click="copyIngestUrl"
            >
              复制
            </button>
          </div>
          <p class="mt-2 text-xs text-[#86868b]">
            查结局用同一来源密钥
            <code class="font-mono">Authorization: Bearer &lt;密钥&gt;</code>
            轮询；平台不提供主动回调。
          </p>
          <div class="mt-3 rounded-2xl border border-black/5 bg-black/[0.02] px-4 py-3">
            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                class="rounded-xl bg-primary px-3 py-1.5 text-xs font-medium text-white transition-colors duration-150 hover:bg-primary-hover disabled:opacity-60"
                :disabled="probeLoading || !source || source.enabled === false"
                :title="source && source.enabled === false ? '来源已停用，请先启用' : undefined"
                @click="runIntegrationProbe"
              >
                {{ probeLoading ? '验通中…' : '一键验通' }}
              </button>
              <button
                type="button"
                class="rounded-xl border border-black/10 bg-white px-3 py-1.5 text-xs text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
                @click="copyIntegrationBashScript"
              >
                复制对接脚本
              </button>
              <button
                type="button"
                class="rounded-xl border border-black/10 bg-white px-3 py-1.5 text-xs text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
                @click="downloadIntegrationBashScript"
              >
                下载 .sh
              </button>
              <button
                type="button"
                class="rounded-xl border border-black/10 bg-white px-3 py-1.5 text-xs text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
                @click="copyIntegrationPythonScript"
              >
                复制 Python 脚本
              </button>
            </div>
            <p class="mt-2 text-xs text-[#86868b]">
              一键验通走平台侧签名/IP/路由/查结局；门户 IP 可能与对接方出口不同，对方请用脚本在本机再跑一遍（
              <code class="font-mono">SECRET=…</code>
              ）。
            </p>
            <ul v-if="probeResult" class="mt-2 space-y-1.5">
              <li
                v-for="step in probeResult.steps"
                :key="step.id"
                class="rounded border px-2 py-1.5 text-xs"
                :class="
                  step.skipped
                    ? 'border-black/5 bg-white text-[#86868b]'
                    : step.ok
                      ? 'border-emerald-200 bg-emerald-50 text-emerald-900'
                      : 'border-rose-200 bg-rose-50 text-rose-900'
                "
              >
                <span class="font-semibold">{{ step.title }}</span>
                <span class="ml-1">{{ step.skipped ? '（跳过）' : step.ok ? '通过' : '未通过' }}</span>
                <p class="mt-0.5 opacity-90">{{ step.detail }}</p>
              </li>
            </ul>
          </div>
          <div class="mt-2 flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="rounded-xl border border-primary/20 bg-primary/10 px-3 py-1.5 text-xs font-medium text-primary transition-colors duration-150 hover:bg-primary/15"
              @click="openOpsHelp(true)"
            >
              查看对接说明
            </button>
            <button
              type="button"
              class="rounded-xl border border-black/10 bg-white px-3 py-1.5 text-xs text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
              @click="copyOutcomeCurl"
            >
              复制查结局 curl
            </button>
            <button
              type="button"
              class="text-xs text-primary transition-colors duration-150 hover:underline"
              @click="showOutcomeHelp = !showOutcomeHelp"
            >
              {{ showOutcomeHelp ? '收起说明' : '查看说明' }}
            </button>
          </div>
          <ul
            v-if="showOutcomeHelp"
            class="mt-2 list-inside list-disc space-y-1 rounded-xl border border-black/5 bg-black/[0.02] px-3 py-2 text-xs text-[#1d1d1f]"
          >
            <li>入站应答中的 <code class="font-mono">event</code> 即平台事件编号。</li>
            <li>
              查询：<code class="font-mono">GET /api/v1/events/{'{event}'}</code>
            </li>
            <li>示例：<code class="font-mono">GET {{ outcomeQueryExample }}</code></li>
            <li>完整步骤、字段说明与 curl：点「查看对接说明」或顶栏「帮助」。</li>
          </ul>
        </div>

        <div class="border-t border-black/5 pt-4">
          <h2 class="text-base font-semibold tracking-tight text-[#1d1d1f]">基本信息</h2>
          <div class="mt-3 grid gap-4 sm:grid-cols-2">
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">显示名称</label>
              <input
                v-model="name"
                type="text"
                class="w-full rounded-xl border border-black/10 px-3 py-2 text-sm text-[#1d1d1f]"
              />
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">验签头</label>
              <input
                v-model="verifyHeader"
                type="text"
                class="w-full rounded-xl border border-black/10 px-3 py-2 font-mono text-sm text-[#1d1d1f]"
              />
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">验签前缀</label>
              <input
                v-model="verifyPrefix"
                type="text"
                placeholder="空=无前缀；如 sha256="
                class="w-full rounded-xl border border-black/10 px-3 py-2 font-mono text-sm text-[#1d1d1f]"
              />
            </div>
          </div>
          <div class="mt-3">
            <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">说明</label>
            <textarea
              v-model="description"
              rows="2"
              placeholder="业务语境，AI 填写映射时会参考"
              class="w-full rounded-xl border border-black/10 px-3 py-2 text-sm text-[#1d1d1f]"
            />
          </div>
          <button
            type="button"
            class="mt-3 rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover disabled:opacity-50"
            :disabled="saving"
            @click="saveBasics"
          >
            保存基本信息
          </button>
        </div>

        <div class="border-t border-black/5 pt-4">
          <h2 class="text-base font-semibold tracking-tight text-[#1d1d1f]">来源密钥</h2>
          <p class="mt-1 text-xs text-[#86868b]">入站 HMAC 与查结局 Bearer 使用同一把密钥。</p>
          <div class="mt-3 flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="rounded-xl border border-amber-300/80 bg-amber-50 px-3 py-2 text-sm text-amber-800 transition-colors duration-150 hover:bg-amber-100"
              @click="rotateSecret"
            >
              轮换密钥
            </button>
            <span v-if="source.secret_ref" class="text-xs text-[#86868b]">已配置密钥（不回显明文）</span>
            <span v-else class="text-xs text-amber-700">尚未配置密钥，请先轮换生成</span>
          </div>
          <div
            v-if="rotatedSecret"
            class="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900"
          >
            <div class="font-medium">新密钥（只显示一次）</div>
            <div class="mt-1 break-all font-mono text-xs">{{ rotatedSecret }}</div>
            <button
              type="button"
              class="mt-2 text-sm text-primary transition-colors duration-150 hover:underline"
              @click="copySecret"
            >
              复制密钥
            </button>
          </div>
        </div>
      </section>

      <!-- 映射 -->
      <section v-else-if="activeTab === 'mapping'" class="space-y-4">
        <div class="rounded-2xl border border-black/5 bg-white p-5 shadow-xs">
          <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h2 class="text-base font-semibold tracking-tight text-[#1d1d1f]">字段映射</h2>
              <p class="mt-1 text-sm text-[#86868b]">
                对方 JSON 先映射成平台标准字段，再按路由派发到智能体。运行时只认「已发布」映射。
              </p>
            </div>
            <p class="text-xs text-[#86868b]">
              已发布：{{ source.mapping_spec ? '是' : '否' }}
              · 草稿：{{ source.mapping_draft ? '有' : '无' }}
            </p>
          </div>

          <div class="mt-4 rounded-xl border border-black/5 bg-black/[0.02] px-3 py-3">
            <div class="text-xs font-medium text-[#1d1d1f]">平台标准字段（固定）</div>
            <ul class="mt-2 grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
              <li
                v-for="f in PLATFORM_MAPPING_FIELDS"
                :key="f.key"
                class="text-xs text-[#1d1d1f]"
              >
                <span class="font-medium text-[#1d1d1f]">{{ f.label }}</span>
                <code class="ml-1 font-mono text-[11px] text-[#86868b]">{{ f.key }}</code>
                <span v-if="f.required" class="ml-1 text-amber-700">必填</span>
              </li>
            </ul>
          </div>

          <div class="mt-4 grid gap-4 lg:grid-cols-2">
            <div class="space-y-3">
              <div>
                <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">对方样例 body（JSON）</label>
                <textarea
                  v-model="sampleBodyText"
                  rows="8"
                  class="w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-xs"
                  placeholder='例如 {"id":"apv-1","status":"approved","title":"差旅报销"}'
                />
              </div>
              <div>
                <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">样例 headers（可选）</label>
                <textarea
                  v-model="sampleHeadersText"
                  rows="2"
                  class="w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-xs"
                />
              </div>
              <div>
                <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">一句话说明（可选）</label>
                <input
                  v-model="userHint"
                  type="text"
                  placeholder="如：审批通过，id 在根上，title 当摘要"
                  class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                />
              </div>
              <button
                type="button"
                class="w-full rounded-xl bg-[#1d1d1f] px-3 py-2.5 text-sm font-medium text-white transition-colors duration-150 hover:bg-black disabled:opacity-50"
                :disabled="saving || !samplePaths.length"
                @click="assistFromSample"
              >
                AI 填写对照表
              </button>
              <p v-if="!samplePaths.length" class="text-xs text-amber-700">
                请先粘贴合法的样例 JSON，才能识别对方字段。
              </p>
              <p
                v-if="assistNotes"
                class="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900"
              >
                AI 说明：{{ assistNotes }}
              </p>
            </div>

            <div class="space-y-3">
              <div
                v-if="missingSamplePaths.length"
                class="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900"
              >
                当前样例解析不到这些映射路径：
                <code class="font-mono">{{ missingSamplePaths.join(', ') }}</code>
                。请改左侧样例，或点「按映射生成样例骨架」后再试投——否则结果不可信。
                <button
                  type="button"
                  class="ml-2 text-primary transition-colors duration-150 hover:underline"
                  @click="alignSampleToDraft(currentDraftObject)"
                >
                  按映射生成样例骨架
                </button>
              </div>

              <div class="overflow-hidden rounded-xl border border-black/5">
                <table class="min-w-full divide-y divide-black/5 text-sm">
                  <thead class="bg-black/[0.02]">
                    <tr>
                      <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">平台字段</th>
                      <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">对方样例取值</th>
                    </tr>
                  </thead>
                  <tbody class="divide-y divide-black/5 bg-white">
                    <tr v-for="row in mappingRows" :key="row.key">
                      <td class="px-3 py-2 align-top">
                        <div class="font-medium text-[#1d1d1f]">
                          {{ fieldDefByKey[row.key]?.label }}
                          <span v-if="fieldDefByKey[row.key]?.required" class="text-amber-700">*</span>
                        </div>
                        <div class="font-mono text-[11px] text-[#86868b]">{{ row.key }}</div>
                      </td>
                      <td class="px-3 py-2">
                        <template v-if="row.key === 'ping_when'">
                          <div class="flex flex-col gap-1.5">
                            <select
                              v-model="row.pingPath"
                              class="w-full rounded-md border border-gray-300 px-2 py-1.5 font-mono text-xs"
                              @change="row.mode = row.pingPath ? 'path' : 'unset'; onRowChange()"
                            >
                              <option value="">不映射</option>
                              <option v-for="p in pathChoices(row.pingPath)" :key="p" :value="p">{{ p }}</option>
                            </select>
                            <input
                              v-if="row.pingPath && !pathChoices(row.pingPath).includes(row.pingPath)"
                              v-model="row.pingPath"
                              type="text"
                              class="w-full rounded-md border border-amber-300 px-2 py-1.5 font-mono text-xs"
                              @change="onRowChange()"
                            />
                            <input
                              v-model="row.pingEquals"
                              type="text"
                              placeholder="等于（如 ping）"
                              class="w-full rounded-md border border-gray-300 px-2 py-1.5 text-xs"
                              @change="onRowChange()"
                            />
                          </div>
                        </template>
                        <template v-else-if="row.key === 'type_template'">
                          <div class="flex flex-col gap-1.5">
                            <select
                              :value="row.mode"
                              class="w-full rounded-md border border-gray-300 px-2 py-1.5 text-xs"
                              @change="row.mode = ($event.target as HTMLSelectElement).value as any; onRowChange()"
                            >
                              <option value="unset">不映射</option>
                              <option value="path">对方字段路径</option>
                              <option value="constant">常量 / 模板</option>
                            </select>
                            <select
                              v-if="row.mode === 'path'"
                              v-model="row.path"
                              class="w-full rounded-md border border-gray-300 px-2 py-1.5 font-mono text-xs"
                              @change="onRowChange()"
                            >
                              <option disabled value="">选择路径</option>
                              <option v-for="p in pathChoices(row.path)" :key="p" :value="p">{{ p }}</option>
                            </select>
                            <input
                              v-else-if="row.mode === 'constant'"
                              v-model="row.constant"
                              type="text"
                              placeholder="如 oa.approved 或 order.{$.status}"
                              class="w-full rounded-md border border-gray-300 px-2 py-1.5 font-mono text-xs"
                              @change="onRowChange()"
                            />
                          </div>
                        </template>
                        <template v-else>
                          <select
                            v-model="row.path"
                            class="w-full rounded-md border border-gray-300 px-2 py-1.5 font-mono text-xs"
                            @change="row.mode = row.path ? 'path' : 'unset'; onRowChange()"
                          >
                            <option value="">不映射</option>
                            <option v-for="p in pathChoices(row.path)" :key="p" :value="p">{{ p }}</option>
                          </select>
                          <input
                            v-if="row.path && !pathChoices(row.path).includes(row.path)"
                            v-model="row.path"
                            type="text"
                            class="mt-1 w-full rounded-md border border-amber-300 px-2 py-1.5 font-mono text-xs"
                            @change="onRowChange()"
                          />
                          <p
                            v-if="row.path && !pathChoices(row.path).includes(row.path)"
                            class="mt-1 text-[11px] text-amber-700"
                          >
                            该路径不在当前样例中
                          </p>
                        </template>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div class="flex flex-wrap gap-2">
                <button
                  type="button"
                  class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03] disabled:opacity-50"
                  :disabled="saving"
                  @click="saveDraft"
                >
                  保存草稿
                </button>
                <button
                  type="button"
                  class="rounded-xl border border-primary/20 bg-primary/10 px-3 py-2 text-sm text-primary transition-colors duration-150 hover:bg-primary/15 disabled:opacity-50"
                  :disabled="saving || missingSamplePaths.length > 0"
                  @click="runDryRun"
                >
                  试投校验
                </button>
                <button
                  type="button"
                  class="rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover disabled:opacity-50"
                  :disabled="saving || !lastDryRunPassed"
                  :title="lastDryRunPassed ? '试投已通过，可以发布' : '需先试投通过'"
                  @click="publishDraft"
                >
                  发布
                </button>
                <span v-if="lastDryRunPassed" class="self-center text-xs text-emerald-700">试投已通过，可发布</span>
                <span v-else class="self-center text-xs text-[#86868b]">发布前必须试投通过</span>
              </div>

              <div>
                <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">试投 body（应与左侧样例一致）</label>
                <textarea
                  v-model="dryRunBodyText"
                  rows="4"
                  class="w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-xs"
                  @input="lastDryRunPassed = false"
                />
              </div>
              <div
                v-if="dryRunResult"
                class="rounded-md border p-3 text-xs"
                :class="dryRunVerdict.ok ? 'border-emerald-200 bg-emerald-50 text-emerald-950' : 'border-red-200 bg-red-50 text-red-950'"
              >
                <div class="text-sm font-medium">
                  {{ dryRunVerdict.ok ? '试投通过' : '试投未通过' }}
                </div>
                <ul v-if="dryRunVerdict.reasons.length" class="mt-1 list-inside list-disc">
                  <li v-for="(r, i) in dryRunVerdict.reasons" :key="i">{{ r }}</li>
                </ul>
                <pre class="mt-2 max-h-48 overflow-auto whitespace-pre-wrap font-mono opacity-90">{{ JSON.stringify(dryRunResult, null, 2) }}</pre>
              </div>

              <div>
                <button
                  type="button"
                  class="text-xs text-primary transition-colors duration-150 hover:underline"
                  @click="showAdvancedJson = !showAdvancedJson"
                >
                  {{ showAdvancedJson ? '收起高级：原始映射 JSON' : '高级：原始映射 JSON' }}
                </button>
                <textarea
                  v-if="showAdvancedJson"
                  v-model="mappingText"
                  rows="12"
                  class="mt-2 w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-xs"
                />
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- IP 策略 -->
      <section
        v-else-if="activeTab === 'ip_policy'"
        class="space-y-4 rounded-2xl border border-black/5 bg-white p-5 shadow-xs"
      >
        <div>
          <h2 class="text-base font-semibold tracking-tight text-[#1d1d1f]">IP 策略</h2>
          <p class="mt-1 text-sm text-[#86868b]">
            自上而下，先匹配先生效；扫完没命中则拒绝。入站与查结局共用。
          </p>
        </div>

        <div
          v-if="!ipPolicyRules.length"
          class="rounded-md border border-amber-200 bg-amber-50 px-4 py-6 text-center"
        >
          <p class="text-sm text-amber-950">未配置 IP，入站和查结局都会被拒绝。</p>
          <div class="mt-4 flex flex-wrap items-center justify-center gap-2">
            <button
              type="button"
              class="rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover"
              @click="addIpPolicyRule"
            >
              添加规则
            </button>
            <button
              type="button"
              class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
              @click="setAllowAllIpPolicy"
            >
              放行全部（0.0.0.0 允许）
            </button>
          </div>
        </div>

        <template v-else>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
              @click="addIpPolicyRule"
            >
              添加规则
            </button>
            <button
              type="button"
              class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
              @click="setAllowAllIpPolicy"
            >
              放行全部（0.0.0.0 允许）
            </button>
          </div>

          <div class="overflow-hidden rounded-xl border border-black/5">
            <table class="min-w-full divide-y divide-black/5 text-sm">
              <thead class="bg-black/[0.02]">
                <tr>
                  <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">顺序</th>
                  <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">IP / 通配</th>
                  <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">动作</th>
                  <th class="px-3 py-2 text-right text-xs font-semibold text-[#86868b]">操作</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-gray-100 bg-white">
                <tr v-for="(rule, index) in ipPolicyRules" :key="index">
                  <td class="px-3 py-2 text-gray-600">{{ index + 1 }}</td>
                  <td class="px-3 py-2">
                    <input
                      v-model="rule.pattern"
                      type="text"
                      placeholder="如 10.20.0.0/16、10.10.*.* 或 1.2.3.4"
                      class="w-full min-w-[10rem] rounded-md border px-2 py-1.5 font-mono text-xs"
                      :class="
                        ipPolicyFieldErrors[index]
                          ? 'border-red-400 bg-red-50'
                          : 'border-gray-300'
                      "
                      @input="delete ipPolicyFieldErrors[index]"
                    />
                    <p v-if="ipPolicyFieldErrors[index]" class="mt-1 text-xs text-red-700">
                      {{ ipPolicyFieldErrors[index] }}
                    </p>
                  </td>
                  <td class="px-3 py-2">
                    <select
                      v-model="rule.action"
                      class="rounded-md border border-gray-300 px-2 py-1.5 text-sm"
                    >
                      <option value="allow">允许</option>
                      <option value="deny">拒绝</option>
                    </select>
                  </td>
                  <td class="px-3 py-2 text-right whitespace-nowrap">
                    <button
                      type="button"
                      class="mr-2 text-xs text-gray-600 hover:text-gray-900 disabled:opacity-40"
                      :disabled="index === 0"
                      @click="moveIpPolicyRule(index, -1)"
                    >
                      上移
                    </button>
                    <button
                      type="button"
                      class="mr-2 text-xs text-gray-600 hover:text-gray-900 disabled:opacity-40"
                      :disabled="index >= ipPolicyRules.length - 1"
                      @click="moveIpPolicyRule(index, 1)"
                    >
                      下移
                    </button>
                    <button
                      type="button"
                      class="text-xs text-red-600 hover:text-red-800"
                      @click="removeIpPolicyRule(index)"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>

        <div class="flex flex-wrap items-center gap-2 border-t border-black/5 pt-4">
          <button
            type="button"
            class="rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover disabled:opacity-50"
            :disabled="saving"
            @click="saveIpPolicy"
          >
            保存 IP 策略
          </button>
          <p class="text-xs text-[#86868b]">
            支持单 IP、CIDR（如 <code class="font-mono">10.20.0.0/16</code>）、<code class="font-mono">10.10.*.*</code>、<code class="font-mono">0.0.0.0</code>
            放行全部 IPv4。
          </p>
        </div>
      </section>

      <!-- 路由 -->
      <section v-else-if="activeTab === 'routes'" class="rounded-2xl border border-black/5 bg-white p-5 shadow-xs">
        <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 class="text-base font-semibold tracking-tight text-[#1d1d1f]">派发路由</h2>
            <p class="mt-1 text-sm text-[#86868b]">
              默认「指定智能体执行」；「编排协作（可委派）」仅用于不确定、沟通类场景。
            </p>
          </div>
          <button
            type="button"
            class="rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover"
            @click="showRouteForm && !editingRouteId ? closeRouteForm() : openCreateRoute()"
          >
            {{ showRouteForm && !editingRouteId ? '收起' : '新增路由' }}
          </button>
        </div>

        <div v-if="showRouteForm" class="mt-4 space-y-3 rounded-2xl border border-black/5 bg-black/[0.02] p-4">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-sm font-semibold text-[#1d1d1f]">
              {{ editingRouteId ? '编辑路由' : '新增路由' }}
            </h3>
            <button type="button" class="text-xs text-[#86868b] transition-colors duration-150 hover:text-[#1d1d1f]" @click="closeRouteForm">
              取消
            </button>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">事件类型模式</label>
              <input
                v-model="routeForm.type_pattern"
                type="text"
                placeholder="order.* 或 *"
                class="w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-sm"
              />
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">优先级</label>
              <input
                v-model.number="routeForm.priority"
                type="number"
                class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">派发模式</label>
              <select
                v-model="routeForm.dispatch_mode"
                class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
              >
                <option value="direct">指定智能体执行</option>
                <option value="orchestrated">编排协作（可委派）</option>
              </select>
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">目标智能体</label>
              <select
                v-model="routeForm.target_agent_id"
                class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
              >
                <option disabled value="">请选择</option>
                <option v-for="a in agents" :key="a.id" :value="a.id">
                  {{ a.display_name || a.name }}
                </option>
              </select>
            </div>
            <div class="sm:col-span-2">
              <label class="inline-flex items-center gap-2 text-sm text-gray-700">
                <input v-model="routeForm.enabled" type="checkbox" class="rounded border-gray-300" />
                启用此路由
              </label>
            </div>
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-[#1d1d1f]">提示词模板（可选）</label>
            <textarea
              v-model="routeForm.prompt_template"
              rows="3"
              placeholder="可用 {type}/{subject}/{summary}/{detail}/{external_id}/{link}"
              class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
            />
          </div>
          <button
            type="button"
            class="rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover disabled:opacity-50"
            :disabled="saving"
            @click="saveRoute"
          >
            {{ editingRouteId ? '保存修改' : '创建路由' }}
          </button>
        </div>

        <div class="mt-4 overflow-hidden rounded-xl border border-black/5">
          <table class="min-w-full divide-y divide-black/5">
            <thead class="bg-black/[0.02]">
              <tr>
                <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">类型模式</th>
                <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">派发模式</th>
                <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">目标</th>
                <th class="px-3 py-2 text-left text-xs font-semibold text-[#86868b]">优先级</th>
                <th class="px-3 py-2 text-right text-xs font-semibold text-[#86868b]">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-black/5 bg-white">
              <tr v-if="!routes.length">
                <td colspan="5" class="px-3 py-6 text-center text-sm text-[#86868b]">暂无路由</td>
              </tr>
              <tr v-for="r in routes" :key="r.id">
                <td class="px-3 py-2 font-mono text-sm text-gray-800">{{ r.type_pattern }}</td>
                <td class="px-3 py-2 text-sm text-gray-700">{{ dispatchLabel(r.dispatch_mode) }}</td>
                <td class="px-3 py-2 text-sm text-gray-700">{{ agentLabel(r.target_agent_id) }}</td>
                <td class="px-3 py-2 text-sm text-gray-600">{{ r.priority }}</td>
                <td class="px-3 py-2 text-right text-sm">
                  <span
                    class="mr-2 inline-flex rounded-full px-2 py-0.5 text-xs"
                    :class="r.enabled ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-600'"
                  >
                    {{ r.enabled ? '启用' : '停用' }}
                  </span>
                  <button
                    type="button"
                    class="mr-2 text-primary transition-colors duration-150 hover:text-primary-hover"
                    @click="openEditRoute(r)"
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    class="mr-2 text-gray-600 hover:text-gray-900"
                    @click="toggleRoute(r)"
                  >
                    {{ r.enabled ? '停用' : '启用' }}
                  </button>
                  <button
                    type="button"
                    class="text-red-600 hover:text-red-800 disabled:opacity-50"
                    :disabled="saving"
                    @click="deleteRoute(r)"
                  >
                    删除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- 导出配置 Markdown -->
    <Modal :show="showExportMd" title="导出配置 Markdown" size="max-w-2xl" @close="closeExportMd">
      <div class="space-y-4">
        <p class="text-sm text-[#86868b]">
          将当前来源的验签、映射与路由导出为一份「配置 Markdown」，便于备份或迁移。默认不含明文密钥。这与「对接说明」不同：对接说明只讲对方怎么推事件、怎么查结果。
        </p>
        <p
          v-if="!canExportMd"
          class="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
        >
          此来源还没有映射草稿或已发布映射。请先到「映射」页保存后再导出。
        </p>
        <label class="flex items-start gap-2 text-sm text-gray-800">
          <input
            v-model="exportReadable"
            type="checkbox"
            class="mt-0.5 rounded border-gray-300"
          />
          <span>附带可读说明正文（方便评审，不含密钥）</span>
        </label>
        <div
          class="rounded-md border px-3 py-2.5 transition-colors duration-150"
          :class="
            exportIncludeSecret
              ? 'border-amber-300 bg-amber-50'
              : 'border-gray-200 bg-gray-50'
          "
        >
          <label class="flex items-start gap-2 text-sm text-gray-800">
            <input
              v-model="exportIncludeSecret"
              type="checkbox"
              class="mt-0.5 rounded border-gray-300"
            />
            <span>
              包含明文密钥（仅本机，勿提交 Git）
              <span class="mt-1 block text-xs font-medium text-amber-800">
                勾选后文件含可直接冒充本源的密钥。仅限本机调试，切勿提交仓库、贴到聊天或邮件。
              </span>
            </span>
          </label>
        </div>
        <div v-if="exportMarkdownText" class="space-y-2">
          <label class="block text-sm font-medium text-[#1d1d1f]">预览</label>
          <pre
            class="max-h-64 overflow-auto rounded-md border border-gray-200 bg-slate-50 p-3 font-mono text-xs text-slate-800 whitespace-pre-wrap break-words"
          >{{ exportMarkdownText }}</pre>
        </div>
      </div>
      <template #footer>
        <div class="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
            @click="closeExportMd"
          >
            关闭
          </button>
          <button
            type="button"
            class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03] disabled:opacity-50"
            :disabled="!exportMarkdownText"
            @click="copyExportedMd"
          >
            复制
          </button>
          <button
            type="button"
            class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03] disabled:opacity-50"
            :disabled="!exportMarkdownText"
            @click="downloadExportedMd"
          >
            下载
          </button>
          <button
            type="button"
            class="rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover disabled:opacity-50"
            :disabled="exportBusy || !source || !canExportMd"
            @click="runExportMd"
          >
            {{ exportBusy ? '生成中…' : exportMarkdownText ? '重新生成' : '生成 Markdown' }}
          </button>
        </div>
      </template>
    </Modal>

    <!-- 导入配置 Markdown -->
    <Modal :show="showImportMd" title="导入配置 Markdown" size="max-w-2xl" @close="closeImportMd">
      <div class="space-y-4">
        <p class="text-sm text-[#86868b]">
          粘贴或选择「配置 Markdown」后先预览，确认无误再写入。映射只会进入草稿，需你试投通过后再发布。
        </p>
        <input
          ref="importFileInput"
          type="file"
          accept=".md,text/markdown,text/plain"
          class="hidden"
          @change="onImportFileChange"
        />
        <div class="flex flex-wrap gap-2">
          <button
            type="button"
            class="rounded-xl border border-black/10 bg-white px-3 py-1.5 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
            @click="pickImportFile"
          >
            选择文件
          </button>
        </div>
        <textarea
          v-model="importMarkdownText"
          rows="10"
          placeholder="在此粘贴 event-source-….md 全文…"
          class="w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-xs text-gray-800"
          @input="importPreview = null"
        />
        <div class="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
          <label class="inline-flex items-center gap-2 text-sm text-gray-700">
            <input v-model="importUseAi" type="checkbox" class="rounded border-gray-300" />
            用 AI 整理半成品文稿（仅当你贴的是草稿时勾选）
          </label>
          <label class="inline-flex items-center gap-2 text-sm text-gray-700">
            <input v-model="importKeepEnabled" type="checkbox" class="rounded border-gray-300" />
            保持当前启用状态（不跟文件里的启用开关）
          </label>
        </div>

        <div
          v-if="importPreview"
          class="space-y-3 rounded-md border border-gray-200 bg-gray-50 p-3 transition-opacity duration-200"
        >
          <h3 class="text-sm font-semibold text-gray-900">预览将写入的内容</h3>
          <dl class="grid gap-2 text-sm sm:grid-cols-2">
            <div>
              <dt class="text-xs text-gray-500">来源标识</dt>
              <dd class="font-mono text-gray-900">{{ previewDoc?.source_key || '—' }}</dd>
            </div>
            <div>
              <dt class="text-xs text-gray-500">显示名称</dt>
              <dd class="text-gray-900">{{ previewDoc?.name || '—' }}</dd>
            </div>
            <div>
              <dt class="text-xs text-gray-500">启用（文件内）</dt>
              <dd class="text-gray-900">{{ previewDoc?.enabled ? '是' : '否' }}</dd>
            </div>
            <div>
              <dt class="text-xs text-gray-500">验签请求头</dt>
              <dd class="font-mono text-gray-900">{{ previewVerifyHeader }}</dd>
            </div>
            <div>
              <dt class="text-xs text-gray-500">签名前缀</dt>
              <dd class="font-mono text-gray-900">{{ previewVerifyPrefix }}</dd>
            </div>
            <div>
              <dt class="text-xs text-gray-500">映射字段</dt>
              <dd class="text-gray-900">
                {{ previewMappingKeys.length ? previewMappingKeys.join('、') : '—' }}
              </dd>
            </div>
          </dl>
          <div>
            <p class="mb-1 text-xs font-medium text-gray-500">路由（{{ previewRoutes.length }}）</p>
            <ul v-if="previewRoutes.length" class="space-y-1 text-sm text-gray-800">
              <li
                v-for="(r, idx) in previewRoutes"
                :key="`${r.type_pattern}-${r.target_agent_id}-${idx}`"
                class="rounded border border-gray-200 bg-white px-2 py-1.5 font-mono text-xs"
              >
                {{ r.type_pattern }} → {{ agentLabel(r.target_agent_id) }}
                <span class="text-gray-500">
                  · {{ dispatchLabel(String(r.dispatch_mode || 'direct')) }}
                  · 优先级 {{ r.priority ?? 100 }}
                  · {{ r.enabled === false ? '停用' : '启用' }}
                </span>
              </li>
            </ul>
            <p v-else class="text-sm text-gray-500">文件未声明路由</p>
          </div>
          <div v-if="(importPreview.warnings || []).length">
            <p class="mb-1 text-xs font-medium text-amber-800">提示</p>
            <ul class="list-inside list-disc space-y-0.5 text-sm text-amber-900">
              <li v-for="(w, i) in importPreview.warnings" :key="i">{{ w }}</li>
            </ul>
          </div>
        </div>
      </div>
      <template #footer>
        <div class="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03]"
            @click="closeImportMd"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#1d1d1f] transition-colors duration-150 hover:bg-black/[0.03] disabled:opacity-50"
            :disabled="importBusy || !importMarkdownText.trim()"
            @click="runImportPreview"
          >
            {{ importBusy && !importPreview ? '解析中…' : '预览' }}
          </button>
          <button
            type="button"
            class="rounded-xl bg-primary px-3 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-primary-hover disabled:opacity-50"
            :disabled="importBusy || !importPreview"
            @click="runImportApply"
          >
            {{ importBusy && importPreview ? '写入中…' : '确认应用' }}
          </button>
        </div>
      </template>
    </Modal>

    <EventCenterOpsHelpDrawer
      :open="showOpsHelp"
      :source-id="source?.id"
      :source-key="source?.source_key"
      :source-name="source?.name"
      :verify-header="verifyHeader || source?.verify_header"
      :verify-prefix="verifyPrefix || source?.verify_prefix"
      :start-on-docs="opsHelpStartOnDocs"
      @close="closeOpsHelp"
      @action="handleOpsHelpAction"
    />
  </div>
</template>
