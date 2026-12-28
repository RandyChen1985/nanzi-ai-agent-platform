<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed, nextTick, watch } from 'vue'
import axios from '@/utils/axios'
import { getTemperatureGuidance, temperatureScaleGuidance } from '../utils/temperatureGuidance'
import { isMultimodalModelType } from '../utils/modelSelect'
import {
  EMBED_DIMENSION_PRESETS,
  EMBED_MANUAL_ONLY_KEYS,
  EMBED_SOURCE_CONFIG_KEY,
  describeEmbedModelAuth,
  isLegacyImplicitEmbedSource,
  matchRegisteredEmbedModel,
  normalizeStoredEmbedSource,
  resolveInitialEmbedSource,
  shouldPersistEmbedSourceOnSave,
  type EmbedConfigSource,
} from '../utils/embedConfigSource'
import {
  PROMPT_LAYOUT_MODE_KEY,
  PROMPT_LAYOUT_ROLLOUT_KEY,
  collectLegacyLayoutSyncKeys,
  normalizeLayoutMode,
  normalizePromptLayoutConfig,
  normalizeRolloutPercentForSave,
} from '../utils/promptLayout'
import { DEFAULT_ICON_URL as DEFAULT_BRANDING_ICON } from '@/constants/branding'
import {
  CONFIG_DOMAINS,
  CONFIG_GATE_REASON,
  CONFIG_HIDDEN_KEYS,
  CONFIG_IMPACT_LABEL,
  CONFIG_ITEM_META,
  CONFIG_SECTIONS,
  configGateWanted,
  configItemTitle,
  type ConfigGate,
  type ConfigSectionDef,
} from '@/constants/configSchema'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import LdapDiagnosticsDrawer from '../components/LdapDiagnosticsDrawer.vue'
import LoginOptionsPanel from '../components/system/LoginOptionsPanel.vue'
import ConfigChangesDrawer from '../components/system/ConfigChangesDrawer.vue'
import ContextManagementGuideModal from '../components/system/ContextManagementGuideModal.vue'
import ConfigCommandPalette, { type CommandPaletteItem } from '../components/system/ConfigCommandPalette.vue'
import { CONTEXT_GUIDE_PARAM_KEYS } from '@/constants/contextManagementGuide'
import {
  buildNonDefaultSummaryMarkdown,
  getBooleanFlagLabels,
  getCategoryStatusBadge,
} from '../utils/configUxHelpers'
import {
  buildGateSummary,
  sectionsToRender,
  type GateSummaryRow,
} from '../utils/configGateSummary'
import { useUser } from '../composables/useUser'
import { modelApi, type AIModel } from '../api/model'
import ModelRegistry from '../components/system/ModelRegistry.vue'
import BrandingAppleTouchIcon from '../components/system/BrandingAppleTouchIcon.vue'
import BrandingLivePreview, { type BrandingPreviewField } from '../components/system/BrandingLivePreview.vue'
import {
  DEFAULT_APPLE_TOUCH_PARAMS,
  buildAppleTouchIconBlob,
  type AppleTouchIconParams,
} from '@/utils/appleTouchIcon'
import ToolRegistry from '../components/system/ToolRegistry.vue'
import ChatTour from '../components/embed/ChatTour.vue'
import { SYSTEM_CONFIG_TOUR_STEPS } from '../components/system/systemConfigTourSteps'
import { useSystemConfigTour } from '../composables/system/useSystemConfigTour'
import InstanceNodesPanel from '../components/system/InstanceNodesPanel.vue'
import SystemBroadcastPanel from '../components/system/SystemBroadcastPanel.vue'
import EmailBroadcastPanel from '../components/system/EmailBroadcastPanel.vue'
import LangfuseConfig from '../components/system/LangfuseConfig.vue'
import AdminSecretCenter from './AdminSecretCenter.vue'
import RagFlowResourceSelector from '../components/RagFlowResourceSelector.vue'
import ConfirmModal from '../components/ConfirmModal.vue'
import TaskProgressDrawer from '../components/common/TaskProgressDrawer.vue'
import ModelSelect from '../components/common/ModelSelect.vue'
import RedisKeyCleanupModal from '../components/system/RedisKeyCleanupModal.vue'
import SandboxInstancesModal, {
  type SandboxAdminBackend,
  type SandboxAdminSummary,
} from '../components/system/SandboxInstancesModal.vue'
import Switch from '../components/Switch.vue'
import { copyToClipboard } from '../utils/clipboard'
import { useRouter, useRoute } from 'vue-router'
import {
  CircleStackIcon,
  CheckCircleIcon,
  XCircleIcon,
  XMarkIcon,
  CommandLineIcon,
  MagnifyingGlassIcon,
  Cog6ToothIcon,
  EyeIcon,
  EyeSlashIcon,
  CpuChipIcon,
  AdjustmentsHorizontalIcon,
  ShieldCheckIcon,
  SparklesIcon,
  WrenchScrewdriverIcon,
  TrashIcon,
  ServerStackIcon,
  ComputerDesktopIcon,
  CubeIcon,
  CloudIcon,
  ServerIcon,
  PlayIcon,
  ArrowPathIcon,
  PaintBrushIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  BoltIcon,
  InformationCircleIcon,
  ExclamationTriangleIcon,
  DocumentDuplicateIcon,
  ChartBarSquareIcon,
  EnvelopeIcon,
  MegaphoneIcon,
  PhotoIcon,
  KeyIcon
} from '@heroicons/vue/24/outline'

const router = useRouter()
const route = useRoute()
const { hasPermission, userInfo } = useUser()
const canSave = hasPermission('element:system:config_save')

const activeTab = ref<'diagnostics' | 'configs' | 'models' | 'tools' | 'logs' | 'branding' | 'langfuse' | 'secrets'>('configs')
const diagSubTab = ref<'console' | 'redis'>('console')
// 系统运维内部的二级左栏：诊断（原有内容）/ 实例（多节点心跳）/ 站内信群发 / 邮件群发（仅 admin）
const diagSection = ref<'diag' | 'instances' | 'broadcast' | 'email_broadcast'>('diag')
// 站内信群发是广播动作，入口与后端接口都只对管理员开放
const isAdmin = computed(() => userInfo.value?.role === 'admin')
const instanceSummary = ref<{ online: number; total: number }>({ online: 0, total: 0 })

function onInstanceSummary(value: { online: number; total: number }) {
  instanceSummary.value = value
}
// 「Redis 向量搜索」的检测详情默认收起，避免顶部操作区占用过多高度
const vectorHealthExpanded = ref(false)
// 对外访问地址的使用场景说明较长，默认折叠成一行摘要，点「查看说明」再展开
const appPublicUrlHelpOpen = ref(false)
// 顶部诊断概览整体折叠状态（默认折叠，并记忆用户偏好）
const storedDiagCollapsed = localStorage.getItem('system_diag_overview_collapsed')
const diagnosticsOverviewCollapsed = ref(storedDiagCollapsed === null ? true : storedDiagCollapsed === 'true')
const toggleDiagnosticsOverview = () => {
  diagnosticsOverviewCollapsed.value = !diagnosticsOverviewCollapsed.value
  try {
    localStorage.setItem('system_diag_overview_collapsed', String(diagnosticsOverviewCollapsed.value))
  } catch {}
}

// --- Diagnostics Logic ---
const logs = ref<string[]>([])
const loading = ref<{ [key: string]: boolean }> ({
  redis: false,
  redis_scan: false,
  redis_vector: false,
  rebuild_vector: false
})
const results = ref<{ [key: string]: 'success' | 'failed' | null }> ({
  redis: null,
  redis_vector: null
})

type VectorHealthCheck = {
  name: string
  passed: boolean
  message: string
}

type VectorHealth = {
  ok: boolean
  message: string
  hints?: string[]
  redis_host?: string
  redis_port?: number
  redis_db?: number
  checks?: VectorHealthCheck[]
}

const redisVectorHealth = ref<VectorHealth | null>(null)

const { showToast } = useToast()
const { confirm } = useConfirm()

/**
 * 测试 LDAP 连接。
 *
 * 读的是**已保存**的配置（后端从 ConfigService 取），所以改完要保存再测 ——
 * 与「发送测试邮件」同一套心智，避免「测通了但保存的是另一份配置」。
 */
const ldapDrawerOpen = ref(false)
const ldapDrawerMode = ref<'test' | 'preview'>('test')
/** 面板里的「测试连接 / 预览用户」都开同一个抽屉，只是初始动作不同。 */
const openLdapDiagnostics = (mode: 'test' | 'preview' = 'test') => {
  ldapDrawerMode.value = mode
  ldapDrawerOpen.value = true
}
// 头部快捷入口保留一个极简的「直连测试」，抽屉负责完整诊断

// ---------------------------------------------------------------------------
// LDAP 分组专用控件
//
// 这些项如果落回默认文本框，用户手打 "reject" 拼成 "rjct" 不会报错——
// 后端 `provision_mode != 'jit'` 就按拒绝走，改完以为生效了其实是另一种行为。
// 所以枚举一律下拉、映射一律「平台字段 ← 目录属性」成对选择。
// ---------------------------------------------------------------------------

const showRedisCleanupModal = ref(false)
const showRebuildConfirm = ref(false)
// 本地向量重构：后台任务实时进度抽屉
const rebuildTaskOpen = ref(false)
const rebuildTaskId = ref('')
const rebuildTaskStreamUrl = computed(() =>
  rebuildTaskId.value ? `/api/portal/system/redis/rebuild-vectors/${rebuildTaskId.value}/events` : '',
)
const showUserSyncDetail = ref(false)

const appendLog = (msg: string) => {
  const timestamp = new Date().toLocaleTimeString()
  logs.value.push(`[${timestamp}] ${msg}`)
}

const testConnection = async (component: string) => {
  diagSubTab.value = 'console'
  loading.value[component] = true
  results.value[component] = null
  appendLog(`>>> 开始测试 ${component} 连接...`)

  try {
    const response = await axios.post(`/api/portal/system/test-connection/${component}`)
    const data = response.data

    // Append server logs
    if (data.logs && Array.isArray(data.logs)) {
      data.logs.forEach((log: string) => appendLog(log))
    }

    if (data.status === 'success') {
      results.value[component] = 'success'
      showToast(`${component} 连接成功`, 'success')
      appendLog(`>>> [OK] ${component} 测试通过`)
    } else if (data.status === 'skipped') {
      results.value[component] = null
      showToast(`${component} 已跳过`, 'info')
      appendLog(`>>> [WARN] ${component} 测试跳过: ${data.message}`)
    } else {
      results.value[component] = 'failed'
      showToast(`${component} 连接失败`, 'error')
      appendLog(`>>> [FAIL] ${component} 测试失败: ${data.message}`)
    }
  } catch (error: any) {
    results.value[component] = 'failed'
    const msg = error.response?.data?.detail || error.message
    showToast(`测试请求失败: ${msg}`, 'error')
    appendLog(`>>> [FAIL] 请求异常: ${msg}`)
  } finally {
    loading.value[component] = false
  }
}

const scanRedisKeys = async () => {
  diagSubTab.value = 'console'
  loading.value['redis_scan'] = true
  appendLog('>>> 开始扫描 Redis Keys...')
  try {
     const response = await axios.post('/api/portal/system/redis/keys')
     const { count, keys } = response.data
     appendLog(`>>> Redis Keys 总数: ${count}`)
     appendLog('>>> ----------------------------')
     if (keys.length === 0) {
         appendLog('>>> (无数据)')
     } else {
         keys.forEach((k: string, i: number) => {
             appendLog(`${i+1}. ${k}`)
         })
     }
     appendLog('>>> ----------------------------')
     appendLog('>>> [OK] 扫描完成')
     showToast('扫描成功', 'success')
  } catch (e: any) {
    const msg = e.response?.data?.detail || e.message
    appendLog(`>>> [FAIL] 扫描失败: ${msg}`)
    showToast('扫描失败', 'error')
  } finally {
    loading.value['redis_scan'] = false
  }
}

const testRedisVectorSearch = async (force = true) => {
  diagSubTab.value = 'console'
  loading.value.redis_vector = true
  results.value.redis_vector = null
  appendLog('>>> 开始检测 Redis 向量搜索能力...')

  try {
    const response = await axios.get('/api/portal/memory/redis-vector-test', {
      params: force ? { force: true } : {},
    })
    const data = response.data?.data as VectorHealth
    redisVectorHealth.value = data
    results.value.redis_vector = data?.ok ? 'success' : 'failed'

    appendLog(`>>> ${data?.ok ? '[OK]' : '[FAIL]'} ${data?.message || 'Redis 向量搜索检测完成'}`)
    if (data?.redis_host) {
      appendLog(`>>> 连接: ${data.redis_host}:${data.redis_port ?? '-'} / db ${data.redis_db ?? '-'}`)
    }
    if (data?.checks?.length) {
      data.checks.forEach((check) => {
        appendLog(`>>> ${check.passed ? '[OK]' : '[FAIL]'} ${check.name}: ${check.message}`)
      })
    }

    showToast(data?.ok ? 'Redis 向量搜索可用' : 'Redis 向量搜索不可用', data?.ok ? 'success' : 'error')
  } catch (e: any) {
    const detail = e.response?.data?.detail
    const data =
      typeof detail === 'object' && detail !== null
        ? (detail as VectorHealth)
        : {
            ok: false,
            message: detail || e.message || 'Redis 向量搜索检测失败',
            hints: ['请确认使用 Redis 8+（内置向量检索）或 Redis Stack / RediSearch 模块已启用，并检查 Redis 连接配置。'],
            checks: [],
          }
    redisVectorHealth.value = data
    results.value.redis_vector = 'failed'
    appendLog(`>>> [FAIL] ${data.message}`)
    showToast('Redis 向量搜索检测失败', 'error')
  } finally {
    loading.value.redis_vector = false
  }
}

const openClearConfirm = () => {
  showRedisCleanupModal.value = true
}

const handleRedisKeysDeleted = async (payload: { deletedCount: number; message: string }) => {
  appendLog(`>>> [OK] ${payload.message}`)
  showToast(`已删除 ${payload.deletedCount} 个 Key`, 'success')
  if (diagSubTab.value === 'redis') {
    await fetchRedisKeys()
  }
}

const openRebuildConfirm = () => {
  showRebuildConfirm.value = true
}

const executeRebuildVectors = async () => {
  loading.value['rebuild_vector'] = true
  showRebuildConfirm.value = false
  appendLog('>>> 正在启动本地向量索引与数据重构任务...')

  try {
     const response = await axios.post('/api/portal/system/redis/rebuild-vectors')
     const { task_id: taskId, message, logs: serverLogs } = response.data
     if (serverLogs && Array.isArray(serverLogs)) {
       serverLogs.forEach((logStr: string) => {
         appendLog(`>>> ${logStr}`)
       })
     }
     appendLog(`>>> [OK] ${message || '重构任务已启动'}`)
     if (taskId) {
       // 后台任务已启动：打开实时进度抽屉，由 SSE 推送进度与日志
       rebuildTaskId.value = taskId
       rebuildTaskOpen.value = true
       showToast('本地向量重构任务已启动', 'success')
     } else {
       // 兼容旧后端：同步返回结果，直接刷新检测
       showToast(message || '本地向量数据重构成功，后台同步中', 'success')
       testRedisVectorSearch(true)
     }
  } catch (e: any) {
    if (e.response?.status === 409) {
      showToast(e.response?.data?.detail || '已有重构任务正在运行，请稍后再试', 'warning')
    } else {
      const msg = e.response?.data?.detail || e.message
      appendLog(`>>> [FAIL] 重构失败: ${msg}`)
      showToast('重构失败', 'error')
    }
  } finally {
    loading.value['rebuild_vector'] = false
  }
}

const handleRebuildTaskFinished = async (payload: { ok: boolean; message: string }) => {
  if (payload.ok) {
    appendLog(`>>> [OK] ${payload.message || '本地向量重构完成'}`)
    showToast(payload.message || '本地向量重构完成', 'success')
  } else {
    appendLog(`>>> [FAIL] 本地向量重构失败: ${payload.message || '未知错误'}`)
    showToast(payload.message || '本地向量重构失败', 'error')
  }
  // 收到终态后照旧重新检测 Redis 向量搜索能力
  await testRedisVectorSearch(true)
}

const clearLogs = () => {
  logs.value = []
}

// --- Docker 沙箱预构建 ---
const dockerPrebuilt = ref(false)
const dockerPrebuildChecking = ref(false)
const dockerPrebuilding = ref(false)
const dockerPrebuildReused = ref(false)
const dockerPrebuildTag = ref('')
const dockerPrebuildMessage = ref('')
const dockerPrebuildHelpUrl = ref('https://github.com/RandyChen1985/nanzi-ai-agent-platform/blob/main/FAQ.md')
type DockerPrebuildLogLevel = 'info' | 'error'
type DockerPrebuildLogEntry = { level: DockerPrebuildLogLevel; message: string }
const dockerPrebuildLogs = ref<DockerPrebuildLogEntry[]>([])
const dockerPrebuildStage = ref('idle')
const dockerPrebuildError = ref('')
const dockerPrebuildLogsCopied = ref(false)
const dockerPrebuildElapsedSeconds = ref(0)
const dockerPrebuildLogsExpanded = ref(true)
const dockerPrebuildLogContainer = ref<HTMLElement | null>(null)
const dockerPrebuildShouldAutoScroll = ref(true)
let dockerPrebuildTimer: number | null = null
const sandboxConnectionTesting = ref<'e2b' | 'ssh' | null>(null)

const dockerPrebuildLogsText = computed(() =>
  dockerPrebuildLogs.value.map((entry) => entry.message).join('\n'),
)
const dockerPrebuildStageLabel = computed(() => {
  const labels: Record<string, string> = {
    idle: '等待开始',
    environment: '检查 Docker 环境',
    prepare: '准备构建上下文',
    cache: '检查镜像缓存',
    build: '构建 Docker 镜像',
    finalize: '保存构建状态',
    completed: '构建完成',
  }
  return labels[dockerPrebuildStage.value] || dockerPrebuildStage.value
})
const appendDockerPrebuildLog = (message: string, level: DockerPrebuildLogLevel = 'info') => {
  const normalized = message.trimEnd()
  if (!normalized) return
  dockerPrebuildLogs.value.push({ level, message: normalized })
  void nextTick(() => {
    const container = dockerPrebuildLogContainer.value
    if (dockerPrebuildLogsExpanded.value && dockerPrebuildShouldAutoScroll.value && container) {
      container.scrollTop = container.scrollHeight
    }
  })
}
const scrollDockerPrebuildLogsToBottom = () => {
  void nextTick(() => {
    const container = dockerPrebuildLogContainer.value
    if (container) container.scrollTop = container.scrollHeight
  })
}
const handleDockerPrebuildLogScroll = (event: Event) => {
  const container = event.currentTarget as HTMLElement
  dockerPrebuildShouldAutoScroll.value =
    container.scrollHeight - container.scrollTop - container.clientHeight <= 24
}
const toggleDockerPrebuildLogs = () => {
  dockerPrebuildLogsExpanded.value = !dockerPrebuildLogsExpanded.value
  if (dockerPrebuildLogsExpanded.value) {
    dockerPrebuildShouldAutoScroll.value = true
    scrollDockerPrebuildLogsToBottom()
  }
}
const stopDockerPrebuildTimer = () => {
  if (dockerPrebuildTimer !== null) {
    window.clearInterval(dockerPrebuildTimer)
    dockerPrebuildTimer = null
  }
}
const startDockerPrebuildTimer = () => {
  stopDockerPrebuildTimer()
  const startedAt = Date.now()
  dockerPrebuildElapsedSeconds.value = 0
  dockerPrebuildTimer = window.setInterval(() => {
    dockerPrebuildElapsedSeconds.value = Math.floor((Date.now() - startedAt) / 1000)
  }, 1000)
}
const copyDockerPrebuildLogs = async () => {
  if (!dockerPrebuildLogsText.value) return
  try {
    if (!navigator.clipboard) throw new Error('当前浏览器不支持剪贴板')
    await navigator.clipboard.writeText(dockerPrebuildLogsText.value)
    dockerPrebuildLogsCopied.value = true
    showToast('构建日志已复制', 'success')
    window.setTimeout(() => { dockerPrebuildLogsCopied.value = false }, 1600)
  } catch (error: any) {
    showToast(`复制构建日志失败: ${error.message}`, 'error')
  }
}

const targetSandboxPolicy = () =>
  configGroups.value?.sandbox?.find(x => x.key === 'sandbox_policy')?.value ?? 'local'

const sandboxManageBackend = computed<SandboxAdminBackend | null>(() => {
  const p = targetSandboxPolicy()
  return p === 'docker' || p === 'k8s' ? p : null
})

const sandboxOrphanReconcileEnabled = computed(() => {
  const raw = configGroups.value?.sandbox?.find(x => x.key === 'sandbox_orphan_reconcile')?.value
  if (raw === undefined || raw === null || raw === '') return true
  return ['true', '1', 'yes', 'on'].includes(String(raw).trim().toLowerCase())
})

const sandboxInstancesModalOpen = ref(false)
const sandboxInstancesSummaryLoading = ref(false)
const sandboxInstancesSummary = ref<{
  backend: SandboxAdminBackend | null
  available: boolean
  scopeLabel: string
  summary: SandboxAdminSummary
}>({
  backend: null,
  available: false,
  scopeLabel: '',
  summary: { all: 0, managed: 0, orphan: 0, zombie: 0 },
})
let sandboxSummarySeq = 0

const fetchSandboxInstancesSummary = async () => {
  // 与其它沙箱管理动作同权：无 element:system:config_save 时直接短路，避免静默 403
  if (!canSave) return
  const backend = sandboxManageBackend.value
  if (!backend) return
  const seq = ++sandboxSummarySeq
  sandboxInstancesSummaryLoading.value = true
  try {
    const res = await axios.get('/api/v1/admin/sandbox/instances', {
      params: { backend, include_stats: false },
    })
    if (seq !== sandboxSummarySeq) return
    const data = res.data?.data ?? res.data
    sandboxInstancesSummary.value = {
      backend,
      available: Boolean(data?.available),
      scopeLabel: data?.scope_label || '',
      summary: data?.summary ?? { all: 0, managed: 0, orphan: 0, zombie: 0 },
    }
  } catch {
    if (seq !== sandboxSummarySeq) return
    sandboxInstancesSummary.value = {
      backend,
      available: false,
      scopeLabel: '',
      summary: { all: 0, managed: 0, orphan: 0, zombie: 0 },
    }
  } finally {
    if (seq === sandboxSummarySeq) {
      sandboxInstancesSummaryLoading.value = false
    }
  }
}

const openSandboxInstancesModal = () => {
  if (!canSave || !sandboxManageBackend.value) return
  sandboxInstancesModalOpen.value = true
}

const handleSandboxSummaryChange = (payload: {
  backend: SandboxAdminBackend
  summary: SandboxAdminSummary
  available: boolean
  scopeLabel: string
}) => {
  sandboxInstancesSummary.value = {
    backend: payload.backend,
    available: payload.available,
    scopeLabel: payload.scopeLabel,
    summary: payload.summary,
  }
}

/** 平台后端进程运行环境：docker=部署在容器内，host=运行在宿主机（由后端动态探测注入） */
const runtimeEnv = computed(() =>
  configGroups.value?.sandbox?.find(x => x.key === 'sandbox_runtime_env')?.value ?? 'host',
)

/** 平台后端是否运行在 Kubernetes Pod 内（由后端动态探测注入，仅 in-cluster 部署为 true）。
 * 非 K8s 部署（宿主机 / 普通 Docker）时 k8s 沙箱策略无 in-cluster 凭证可用，故禁用该选项。 */
const inK8sEnv = computed(() =>
  configGroups.value?.sandbox?.find(x => x.key === 'sandbox_runtime_in_k8s')?.value === 'true',
)

/** 当前环境能否连接 Docker daemon（由后端动态探测注入）：配了 DOCKER_HOST 或存在 /var/run/docker.sock 即可用。
 * 宿主机/普通 Docker 默认可用；K8s Pod 未挂 socket 且未配 DOCKER_HOST 时不可用，故禁用 docker 选项。 */
const dockerAvailable = computed(() =>
  configGroups.value?.sandbox?.find(x => x.key === 'sandbox_docker_available')?.value === 'true',
)

/** local 策略实际执行位置的动态描述（随平台部署环境变化） */
const sandboxLocalExecDesc = computed(() =>
  runtimeEnv.value === 'docker'
    ? '平台后端所在 Docker 容器内直接执行'
    : '宿主机扩展进程内直接执行（当前默认）',
)

/** sandbox_policy 短描述：local 部分随运行环境动态渲染 */
const sandboxPolicyShortDesc = computed(() =>
  `安全沙箱执行策略。local 表示${sandboxLocalExecDesc.value}；docker 表示在自动构建的 Docker 容器内执行${runtimeEnv.value === 'docker' ? '（通过宿主机 Docker Socket 隔离）' : ''}；k8s 表示在 Kubernetes 集群内动态拉起独立 Pod 执行（云原生生产部署推荐）；e2b 表示在 E2B 云端沙箱内执行；ssh 表示在 SSH 远程主机上执行。`,
)

/** sandbox_policy 详细说明：local 部分随运行环境动态渲染（用于说明弹窗） */
const sandboxPolicyTip = computed(() => `安全沙箱执行策略：
* local（默认）：Bash / 文件工具在${sandboxLocalExecDesc.value}，性能最好，但代码运行在${runtimeEnv.value === 'docker' ? '平台容器内部' : '宿主机上'}。
* docker：在 Docker 容器内执行${runtimeEnv.value === 'docker' ? '（平台通过挂载的宿主机 Docker Socket 动态创建与管理沙箱容器）' : ''}。首次使用或基础镜像变更时，系统会自动构建并启动容器；每个用户的容器工作区固定挂载到该用户自己的平台工作区目录。
* k8s：在 Kubernetes 集群内动态拉起独立 Pod 执行，适用于云原生生产部署。可通过 ServiceAccount 自动管理 Pod 与存储卷，支持 subPath 共享挂载与独立专属 PVC 两种模式。
* e2b：在 E2B 云端沙箱内执行。需在下方填写 API Key 或配置 E2B_API_KEY 环境变量。
* ssh：在 SSH 远程主机上执行。平台所在主机通过 ssh 连接下方指定的远程主机，把远程目录作为沙箱工作区；支持密码（依赖 sshpass）与私钥两种认证。
注意：不同策略有各自的配置项，仅在切换到对应策略时生效。`)

/** sandbox_policy 自定义双行下拉选项：名称 + 备注说明 */
const sandboxPolicyOptions = computed(() => [
  {
    value: 'local',
    shortLabel: 'local',
    label: runtimeEnv.value === 'docker' ? 'local（平台后端容器内）' : 'local（宿主机）',
    disabled: false,
    desc: runtimeEnv.value === 'docker'
      ? '在平台后端所在 Docker 容器内直接执行（默认）'
      : '在宿主机扩展进程内直接执行（默认，性能最好）',
  },
  {
    value: 'docker',
    shortLabel: 'Docker',
    label: 'docker（Docker 容器）',
    disabled: !dockerAvailable.value,
    desc: dockerAvailable.value
      ? (runtimeEnv.value === 'docker'
          ? '通过宿主机 Docker Socket 动态创建沙箱容器执行，工作区按用户隔离'
          : '在自动构建的 Docker 容器内执行，工作区按用户隔离')
      : '当前环境无法连接 Docker daemon（未检测到 DOCKER_HOST / docker.sock）',
  },
  {
    value: 'k8s',
    shortLabel: 'K8s Pod',
    label: 'k8s（Kubernetes 原生 Pod）',
    disabled: !inK8sEnv.value,
    desc: inK8sEnv.value
      ? '在 Kubernetes 集群内动态拉起独立 Pod 执行，适用于云原生生产环境'
      : '仅当平台后端本身运行在 K8s Pod 内才可用（当前环境非 K8s in-cluster）',
  },
  {
    value: 'e2b',
    shortLabel: 'E2B 云端',
    label: 'e2b（E2B 云端）',
    disabled: false,
    desc: '在 E2B 云端沙箱内执行，需配置 API Key 或 E2B_API_KEY',
  },
  {
    value: 'ssh',
    shortLabel: 'SSH 远程',
    label: 'ssh（SSH 远程主机）',
    disabled: false,
    desc: '通过 SSH 连接远程主机执行，支持密码与私钥两种认证',
  },
])
const sandboxPolicyIcons = {
  local: ComputerDesktopIcon,
  docker: CubeIcon,
  k8s: ServerStackIcon,
  e2b: CloudIcon,
  ssh: ServerIcon,
} as const
const getSandboxPolicyIcon = (value: string) =>
  sandboxPolicyIcons[value as keyof typeof sandboxPolicyIcons] ?? ComputerDesktopIcon
const selectSandboxPolicy = (item: ConfigItem, value: string) => {
  if (isConfigItemDisabled(String('sandbox'), item)) return
  if (item.value === value) return
  item.value = value
  refreshDockerPrebuildStatus(true)
}

const DEFAULT_DOCKER_BASE_IMAGE = 'python:3.11-slim'

/** docker 基础镜像候选清单：官方标准镜像（作为 Dockerfile FROM 的 python 基座，烤入 agentscope MCP gateway）；
 * 另含「自定义…」手动输入（可填入私有仓库或镜像加速地址）。 */
const dockerBaseImagePresets: { label: string; value: string }[] = [
  { label: 'python:3.11-slim（官方标准，默认）', value: 'python:3.11-slim' },
  { label: 'python:3.11（官方完整版）', value: 'python:3.11' },
]
const dockerBaseImageOpen = ref(false)
const dockerBaseImageShowCustom = ref(false)

const isCustomDockerBaseImage = computed(() => {
  const cur = (configGroups.value?.sandbox?.find(x => x.key === 'sandbox_docker_base_image')?.value ?? '').trim()
  if (dockerBaseImageShowCustom.value) return true
  if (!cur) return false
  return !dockerBaseImagePresets.some(p => p.value === cur)
})

/** 当前值是否命中所选预设，用于展示按钮文案 */
const currentDockerBaseImageLabel = computed(() => {
  const cur = (configGroups.value?.sandbox?.find(x => x.key === 'sandbox_docker_base_image')?.value ?? '').trim()
  if (isCustomDockerBaseImage.value) {
    return cur ? `自定义镜像：${cur}` : '自定义镜像地址…'
  }
  const matched = dockerBaseImagePresets.find(p => p.value === cur)
  return matched ? matched.label : (cur ? `自定义镜像：${cur}` : (dockerBaseImagePresets[0]?.label || 'python:3.11-slim'))
})
/** 当前选中的 docker 基础镜像地址 */
const getTargetDockerBaseImage = () => {
  const cur = configGroups.value?.sandbox?.find(x => x.key === 'sandbox_docker_base_image')?.value
  return (cur || '').trim()
}

/** 点击预设后写入 item.value 并关闭面板，同时实时更新该镜像对应的预构建状态 */
const selectDockerBaseImage = (item: ConfigItem, preset: string) => {
  if (preset === '_custom') {
    dockerBaseImageShowCustom.value = true
    dockerBaseImageOpen.value = false
    return
  }
  item.value = preset
  dockerBaseImageShowCustom.value = false
  dockerBaseImageOpen.value = false
  refreshDockerPrebuildStatus(true, preset)
}
/** 拉起/收起下拉时联动重置 */
const toggleDockerBaseImage = (item: ConfigItem) => {
  if (isConfigItemDisabled(String('sandbox'), item)) return
  dockerBaseImageOpen.value = !dockerBaseImageOpen.value
}

/** k8s 策略沙箱容器基础镜像候选清单：内置官方标准镜像 + 「自定义…」手动输入（可填私有仓库或镜像加速地址）。
 * k8s 策略直接用现成镜像启动 Pod（无需 Dockerfile 预构建），因此只提供下拉选择与自定义输入。 */
const k8sImagePresets: { label: string; value: string }[] = [
  { label: 'python:3.11-slim（官方精简版，默认）', value: 'python:3.11-slim' },
  { label: 'python:3.11-slim-bookworm（官方精简 Debian12）', value: 'python:3.11-slim-bookworm' },
  { label: 'python:3.11-slim-bullseye（官方精简 Debian11）', value: 'python:3.11-slim-bullseye' },
  { label: 'python:3.11（官方完整版）', value: 'python:3.11' },
  { label: 'python:3.12-slim（官方精简，实验版）', value: 'python:3.12-slim' },
]
const k8sImageOpen = ref(false)
const k8sImageShowCustom = ref(false)
/** “构建镜像”引导弹窗：平台无法直接列节点镜像，这里给出构建/导入/查看指引 */
const showK8sImageGuide = ref(false)
const k8sImageGuideTab = ref<"standard" | "k3s">("standard")

const isCustomK8sImage = computed(() => {
  const cur = (configGroups.value?.sandbox?.find(x => x.key === 'sandbox_k8s_image')?.value ?? '').trim()
  if (k8sImageShowCustom.value) return true
  if (!cur) return false
  return !k8sImagePresets.some(p => p.value === cur)
})

/** 当前值是否命中所选预设，用于展示下拉按钮文案 */
const currentK8sImageLabel = computed(() => {
  const cur = (configGroups.value?.sandbox?.find(x => x.key === 'sandbox_k8s_image')?.value ?? '').trim()
  if (isCustomK8sImage.value) {
    return cur ? `自定义镜像：${cur}` : '自定义镜像地址…'
  }
  const matched = k8sImagePresets.find(p => p.value === cur)
  return matched ? matched.label : (cur ? `自定义镜像：${cur}` : (k8sImagePresets[0]?.label || 'python:3.11-slim'))
})

/** 点击预设后写入 item.value 并关闭面板 */
const selectK8sImage = (item: ConfigItem, preset: string) => {
  if (preset === '_custom') {
    k8sImageShowCustom.value = true
    k8sImageOpen.value = false
    return
  }
  item.value = preset
  k8sImageShowCustom.value = false
  k8sImageOpen.value = false
}
/** 拉起/收起下拉时联动重置 */
const toggleK8sImage = (item: ConfigItem) => {
  if (isConfigItemDisabled(String('sandbox'), item)) return
  k8sImageOpen.value = !k8sImageOpen.value
}

const applyDockerPrebuildStatus = (data: any) => {
  // 状态查询返回 prebuilt，预构建接口返回 reused / built；统一归一为页面状态。
  dockerPrebuilt.value = !!(data?.prebuilt || data?.reused || data?.built)
  dockerPrebuildMessage.value = data?.message || ''
  dockerPrebuildTag.value = data?.tag || data?.required_image_tag || ''
  if (data?.help_url) {
    dockerPrebuildHelpUrl.value = data.help_url
  }
}

const refreshDockerPrebuildStatus = async (silent = false, baseImageOverride?: string) => {
  // 无 element:system:config_save 时后端会 403，这里直接跳过，避免输入框自动触发的静默请求
  if (!canSave) return
  if (targetSandboxPolicy() !== 'docker') return
  if (!silent) dockerPrebuildChecking.value = true
  try {
    const baseImage = (baseImageOverride ?? getTargetDockerBaseImage()) || DEFAULT_DOCKER_BASE_IMAGE
    const res = await axios.get('/api/v1/admin/sandbox/docker/prebuild-status', {
      params: baseImage ? { base_image: baseImage } : {}
    })
    const data = res.data?.data ?? res.data
    applyDockerPrebuildStatus(data)
    dockerPrebuildChecking.value = false
    if (!silent && data?.docker_available === false) {
      showToast(data?.message || '当前环境不支持自动构建', 'warning')
    }
  } catch (e: any) {
    dockerPrebuilt.value = false
    dockerPrebuildChecking.value = false
    if (!silent) {
      const msg = e.response?.data?.detail || e.message
      showToast(`预构建状态查询失败: ${msg}`, 'error')
    }
  }
}

type DockerPrebuildStreamEvent = {
  event: string
  data: Record<string, any>
}

const parseDockerPrebuildSseBlock = (block: string): DockerPrebuildStreamEvent | null => {
  let event = 'message'
  const dataLines: string[] = []
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
  }
  if (dataLines.length === 0) return null
  const payload = dataLines.join('\n')
  try {
    const data = JSON.parse(payload)
    return {
      event,
      data: data && typeof data === 'object' ? data : { message: String(data) },
    }
  } catch {
    return { event, data: { message: payload } }
  }
}

const handleDockerPrebuildStreamEvent = (streamEvent: DockerPrebuildStreamEvent) => {
  const data = streamEvent.data || {}
  if (streamEvent.event === 'phase') {
    dockerPrebuildStage.value = String(data.stage || dockerPrebuildStage.value)
    if (data.message) appendDockerPrebuildLog(String(data.message))
    return
  }
  if (streamEvent.event === 'log') {
    appendDockerPrebuildLog(String(data.message || ''), data.level === 'error' ? 'error' : 'info')
    return
  }
  if (streamEvent.event === 'result') {
    dockerPrebuildReused.value = !!data.reused
    applyDockerPrebuildStatus(data)
    if (data.docker_available === false) {
      dockerPrebuildError.value = String(data.message || '当前环境不支持自动构建')
      appendDockerPrebuildLog(dockerPrebuildError.value, 'error')
    }
    return
  }
  if (streamEvent.event === 'error') {
    dockerPrebuildError.value = String(data.message || 'Docker 镜像预构建失败')
    appendDockerPrebuildLog(dockerPrebuildError.value, 'error')
  }
}

const executeDockerPrebuild = async () => {
  // 入口已按 canSave 隐藏，这里再守一道，避免无权限时白跑构建流程
  if (!canSave) return
  dockerPrebuilding.value = true
  startDockerPrebuildTimer()
  dockerPrebuildReused.value = false
  dockerPrebuildTag.value = ''
  dockerPrebuildLogs.value = []
  dockerPrebuildLogsExpanded.value = true
  dockerPrebuildShouldAutoScroll.value = true
  dockerPrebuildStage.value = 'environment'
  dockerPrebuildError.value = ''
  dockerPrebuildLogsCopied.value = false
  let receivedDoneEvent = false
  try {
    const baseImage = getTargetDockerBaseImage() || DEFAULT_DOCKER_BASE_IMAGE
    const params = new URLSearchParams()
    if (baseImage) params.set('base_image', baseImage)
    // 凭据由同源 HttpOnly Cookie 自动携带（fetch 默认 same-origin）
    const headers: Record<string, string> = { Accept: 'text/event-stream' }
    const response = await fetch(
      `/api/v1/admin/sandbox/docker/prebuild/stream?${params.toString()}`,
      {
        method: 'POST',
        headers,
        credentials: 'include',
      },
    )
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.detail || body.message || `请求失败（${response.status}）`)
    }
    const reader = response.body?.getReader()
    if (!reader) throw new Error('浏览器不支持实时构建日志流')

    const decoder = new TextDecoder()
    let buffer = ''
    while (true) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done })
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() || ''
      for (const block of blocks) {
        const streamEvent = parseDockerPrebuildSseBlock(block)
        if (!streamEvent) continue
        handleDockerPrebuildStreamEvent(streamEvent)
        if (streamEvent.event === 'done') receivedDoneEvent = true
      }
      if (receivedDoneEvent || done) break
    }
    if (buffer.trim()) {
      const streamEvent = parseDockerPrebuildSseBlock(buffer)
      if (streamEvent) {
        handleDockerPrebuildStreamEvent(streamEvent)
        if (streamEvent.event === 'done') receivedDoneEvent = true
      }
    }
    if (!receivedDoneEvent) throw new Error('构建日志流意外中断')
    if (dockerPrebuildError.value) {
      showToast(`Docker 镜像预构建失败: ${dockerPrebuildError.value}`, 'error')
      return
    }
    showToast(
      dockerPrebuildReused.value ? '已复用既有镜像缓存，无需重新构建' : 'Docker 沙箱镜像预构建完成',
      'success',
    )
  } catch (e: any) {
    const msg = e.response?.data?.detail || e.message
    dockerPrebuildError.value = msg
    appendDockerPrebuildLog(msg, 'error')
    showToast(`Docker 镜像预构建失败: ${msg}`, 'error')
  } finally {
    stopDockerPrebuildTimer()
    dockerPrebuilding.value = false
  }
}

// --- Model Data for Param Configs ---
const models = ref<AIModel[]>([])
let modelsFetchSeq = 0
const embeddingModelsLoaded = ref(false)
const embeddingModelsLoading = ref(false)
const embeddingModelsLoadError = ref('')
const fetchModelsForConfigs = async () => {
    const seq = ++modelsFetchSeq
    embeddingModelsLoading.value = true
    try {
        const res = await modelApi.list()
        if (seq !== modelsFetchSeq) return
        models.value = res.data
        embeddingModelsLoaded.value = true
        embeddingModelsLoadError.value = ''
        syncEmbedSourceFromLoaded()
    } catch (e: any) {
        if (seq !== modelsFetchSeq) return
        embeddingModelsLoaded.value = false
        embeddingModelsLoadError.value = e?.response?.data?.detail || e?.message || '请稍后重试'
        console.error('Failed to fetch models for config dropdown')
    } finally {
        if (seq === modelsFetchSeq) embeddingModelsLoading.value = false
    }
}

watch(activeTab, (tab) => {
    if (tab === 'configs') {
        void fetchModelsForConfigs()
    }
})

// --- Config Logic ---
interface ConfigItem {
  key: string
  value: string
  description: string
  is_secret: boolean
}

const configGroups = ref<{ [category: string]: ConfigItem[] }>({})
const collapsedConfigGroups = ref<Set<string>>(new Set())
/**
 * 参数配置页内的分区级折叠（上下文预算 / 历史压缩 / 技能目录 / 工具结果配额…）。
 * 键带 category 前缀：不同分组里存在同名分区（如「总开关」「检索参数」），不能串状态。
 * 默认全部展开，不把刚切进来的设置藏起来；切换分组保留手动折叠状态，不写 localStorage。
 */
const collapsedConfigSections = ref<Set<string>>(new Set())
const configSectionCollapseKey = (category: string, sectionId: string) => `${category}::${sectionId}`
const isConfigSectionCollapsed = (category: string, sectionId: string): boolean =>
  collapsedConfigSections.value.has(configSectionCollapseKey(category, sectionId))
const setConfigSectionCollapsed = (category: string, sectionId: string, collapsed: boolean) => {
  const key = configSectionCollapseKey(category, sectionId)
  if (collapsed === collapsedConfigSections.value.has(key)) return
  const next = new Set(collapsedConfigSections.value)
  if (collapsed) next.add(key)
  else next.delete(key)
  collapsedConfigSections.value = next
}
const toggleConfigSectionCollapsed = (category: string, sectionId: string) => {
  setConfigSectionCollapsed(category, sectionId, !isConfigSectionCollapsed(category, sectionId))
}
/**
 * 搜索 / 可视化说明定位到参数前，展开它所在的分区；否则节点是 display:none，
 * scrollIntoView 找不到可滚动目标。动态行兜底把「未归类参数」也覆盖到。
 */
const expandConfigSectionForConfigKey = (category: string, key: string) => {
  const dynamicSection = configSectionsFor(category).find((section) =>
    section.items.some((item) => item.key === key),
  )
  if (dynamicSection) {
    setConfigSectionCollapsed(category, dynamicSection.id, false)
    return
  }
  const schemaSection = (CONFIG_SECTIONS[category] || []).find((section) =>
    section.items.includes(key),
  )
  if (schemaSection) {
    setConfigSectionCollapsed(category, schemaSection.id, false)
    return
  }
  // embed_source 是分区头部的分段器，不是独立行；搜索选中时定位到 Embedding 向量分区。
  if (key === EMBED_SOURCE_CONFIG_KEY || EMBED_MANUAL_ONLY_KEYS.has(key)) {
    setConfigSectionCollapsed(category, 'Embedding 向量', false)
  }
}
const sandboxSshAuthType = computed(() => {
  const configured = configGroups.value?.sandbox?.find(item => item.key === 'sandbox_ssh_auth_type')?.value
  return configured === 'key' || configured === 'private_key' ? 'key' : 'password'
})
const sandboxSshHasSshpass = computed(() => {
  return configGroups.value?.sandbox?.find(item => item.key === 'sandbox_ssh_has_sshpass')?.value === 'true'
})
const sandboxSshHasSshCli = computed(() => {
  return configGroups.value?.sandbox?.find(item => item.key === 'sandbox_ssh_has_ssh_cli')?.value === 'true'
})
const orderedCategories = computed(() => {
  if (!configGroups.value) return []
  // 'security' 与 'image' 显式列在末尾：不写进 order 的会落到 localeCompare 兜底分支，
  // 顺序就取决于分组名字母序 —— 「图像」必须固定在最末（其他参数之后）。
  // 'login' 紧跟 'general'：它管的是「谁能进来」，排在能力类分组（上下文/智能体/知识库）
  // 之前更符合「先开门再配功能」的阅读顺序；同时它不在兜底分支里，位置不会随名字漂移。
  const order = ['general', 'login', 'agent_context', 'agent', 'metadata', 'data_api', 'knowledge', 'sandbox', 'other', 'email', 'security', 'image']
  const keys = Object.keys(configGroups.value)
  return keys.sort((a, b) => {
    const idxA = order.indexOf(a)
    const idxB = order.indexOf(b)
    if (idxA !== -1 && idxB !== -1) return idxA - idxB
    if (idxA !== -1) return -1
    if (idxB !== -1) return 1
    return a.localeCompare(b)
  })
})
// 单面板右侧已去掉折叠按钮，内容始终展开；collapsedConfigGroups + selectConfigCategory 的自动展开逻辑保留作防御

// 参数配置左侧 Tab 栏：当前聚焦的配置分组
const activeConfigCategory = ref<string>('')
const realizedActiveCategory = computed(() => {
  const cats = orderedCategories.value
  if (!cats.length) return ''
  if (cats.includes(activeConfigCategory.value)) return activeConfigCategory.value
  // 下标访问是 `string | undefined`；模板拿它当索引用（configGroups[category]），
  // 缺省成空串表示「没有可展示的分组」
  return cats[0] ?? ''
})

watch(
  [activeTab, realizedActiveCategory, sandboxManageBackend],
  ([tab, cat, backend]) => {
    if (tab === 'configs' && cat === 'sandbox' && backend && canSave) {
      fetchSandboxInstancesSummary()
    } else if (!backend) {
      ++sandboxSummarySeq
      sandboxInstancesSummaryLoading.value = false
    }
  },
  { immediate: true },
)
/**
 * 把当前分组卡片滚到它所在滚动容器的顶部。
 *
 * 切换分组只替换卡片内容，容器 scrollTop 不变——从长分组切到另一个分组时，
 * 看到的是新分组的中间部分，卡片头部被滚出视口，于是「点了标签却没跳到那组开头」。
 *
 * 容器不写死：桌面端左右两栏各自 `overflow-y-auto`，卡片在右栏里滚动；
 * 移动端左栏是横向选择条，只有最外层面板滚动。这里从卡片向上找第一个真正能滚的祖先。
 *
 * 容器顶部还有一条 `sticky top-0` 工具条（未保存提示 / 保存按钮）会盖住卡片头部，
 * 所以要减去它的实际高度——该高度会随「已修改 N 项」徽章出现而变高，因此动态测量而非写死。
 */
const scrollConfigGroupToTop = () => {
  const card = document.querySelector<HTMLElement>('[data-config-group-card]')
  if (!card) return

  let container: HTMLElement | null = card.parentElement
  while (container && container !== document.body) {
    const { overflowY } = window.getComputedStyle(container)
    if (/(auto|scroll)/.test(overflowY) && container.scrollHeight > container.clientHeight) break
    container = container.parentElement
  }
  if (!container || container === document.body) return  // 内容没超出，无需滚动

  const toolbar = document.querySelector<HTMLElement>('[data-config-toolbar]')
  const stickyOffset = toolbar?.offsetHeight ?? 0
  const top =
    card.getBoundingClientRect().top -
    container.getBoundingClientRect().top +
    container.scrollTop
  container.scrollTo({ top: Math.max(top - stickyOffset - 8, 0), behavior: 'smooth' })
}

const selectConfigCategory = (cat: string, scrollToTop = true) => {
  activeConfigCategory.value = cat
  if (configQuickFilter.value !== 'all') {
    configQuickFilter.value = 'all'
  }
  // 聚焦即展开该组，避免切换后看到空收起卡片
  const next = new Set(collapsedConfigGroups.value)
  next.delete(cat)
  collapsedConfigGroups.value = next
  if (!scrollToTop) return
  // 等新分组渲染完成后再测量位置
  nextTick(() => requestAnimationFrame(scrollConfigGroupToTop))
}
const changedConfigCountFor = (cat: string) => {
  if (!originalConfigs.value) return 0
  return effectiveItemsFor(cat).filter(it => it.value !== originalConfigs.value[it.key]).length
}



const isConfigItemModified = (key: string) => {
  if (!originalConfigs.value || !(key in originalConfigs.value)) return false
  const group = Object.values(configGroups.value).flat().find(i => i.key === key)
  return group ? group.value !== originalConfigs.value[key] : false
}

const getGroupSubtitle = (cat: string) => {
  const map: Record<string, string> = {
    'general': '平台基础行为与展示',
    'agent_context': '上下文预算、历史压缩、技能目录与工具结果配额',
    'agent': '大模型、工具与执行行为',
    'metadata': '元数据、向量与 RAG 检索',
    'data_api': '智能报表 (ChatBI) 数据服务',
    'knowledge': '知识库连接与检索',
    'sandbox': 'Docker / K8s 沙箱执行环境',
    'other': '其余系统参数',
    'email': '配置平台统一的邮件发送服务（SMTP），用于审核结果通知等系统邮件',
    'image': '文生图模型接入：地址、密钥、分辨率白名单与出图行为',
  }
  return map[cat] || '系统参数集合'
}

// ── 参数页呈现层（中文标题 / 分区 / 门控占位 / 非默认值 / 审阅抽屉）───────────
//
// 只做「怎么展示」，不碰读取与保存：
// - 显隐仍由 getVisibleItems() 决定；这里只把「被它挡掉的键」捞出来给占位条用；
// - 分区顺序来自 configSchema.ts，页面按分区渲染，未登记的键落进「未归类参数」。

/** 参数的中文标题；schema 里没登记的键退回键名，保证新参数也有标题 */
const configTitleOf = (item: ConfigItem) => configItemTitle(item.key)

/** 参数的展示元数据（默认值 / 影响面 / 门控） */
const configMetaOf = (item: ConfigItem) => CONFIG_ITEM_META[item.key]

/**
 * 这个参数的 `0/1` 该读成「开/关」吗？
 *
 * 只有布尔白名单（0/1 存法的那几个开关）与图像总开关是开关语义；
 * 其余 0/1 是枚举或数值——`image_max_images_per_call` 默认 `1` 是「最多 1 张」，
 * 一律翻成「开启」会把列表和审阅抽屉的口径搞成两套。
 */
const isZeroOneBoolean = (item: ConfigItem) => isBooleanFlag(item) || item.key === 'image_generation_enabled'

/** 默认值的可读文案：布尔说「开启/关闭」，密钥与空值不提示 */
const configDefaultLabel = (item: ConfigItem) => {
  const def = configMetaOf(item)?.default
  if (def === undefined || def === '') return ''
  if (item.is_secret) return ''
  const raw = String(def)
  if (raw === 'true' || raw === 'false') return raw === 'true' ? '开启' : '关闭'
  if ((raw === '1' || raw === '0') && isZeroOneBoolean(item)) return raw === '1' ? '开启' : '关闭'
  if (item.key === 'tool_result_hard_max_chars' && /^\d+$/.test(raw)) {
    const num = Number(raw)
    if (num >= 1000 && num % 1000 === 0) return `${num / 1000}k`
  }
  if (item.key === 'agentscope_tool_result_limit' && /^\d+$/.test(raw)) {
    const num = Number(raw)
    if (num >= 1024 && num % 1024 === 0) return `${num / 1024}k`
  }
  // 长串（白名单、JSON）不铺在行里，交给 title 展示
  return raw.length > 32 ? raw.slice(0, 30) + '…' : raw
}

/** 当前值是否偏离出厂默认值（密钥类不参与，脱敏值永远和默认值不等） */
const isConfigItemNonDefault = (item: ConfigItem) => {
  const def = configMetaOf(item)?.default
  if (def === undefined || def === '' || item.is_secret) return false
  const current = String(item.value ?? '').trim()
  const wanted = String(def).trim()
  if (current === wanted) return false
  // 数值型默认值按数值比：库里 `60.0`、界面填 `60` 是同一个值，不该标成「非默认」
  const a = Number(current)
  const b = Number(wanted)
  if (current !== '' && wanted !== '' && Number.isFinite(a) && Number.isFinite(b)) return a !== b
  return true
}

/** 影响面标签（目前只有「改后需重建向量」这一种能自证） */
const configImpactLabelOf = (item: ConfigItem) => {
  const impact = configMetaOf(item)?.impact
  return impact ? CONFIG_IMPACT_LABEL[impact] : ''
}

/** 行内展开的详细说明：优先用既有的长文说明，没有就不显示「了解更多」 */
const configHelpTextOf = (item: ConfigItem) => {
  const tip = getCategoryTip(item.key)
  if (tip) return tip
  // 没有长文时，用数据库描述兜底（短说明已在行内，重复的不再展开）
  const desc = String(item.description || '').trim()
  const short = configShortDescriptions[item.key] || ''
  return desc && desc !== short ? desc : ''
}

/**
 * 仍然保留「?」弹窗的键：这些键的弹窗里有**行内说明装不下**的专属内容，
 * 去掉入口等于把功能删了（SSH 私钥的命令助手、图像两种协议的格式对照、
 * 默认模型与元数据来源的模式对比）。其余键的说明全部改走行内「了解更多」。
 */
const CONFIG_HELP_MODAL_KEYS = new Set([
  'llm_model_name',
  'metadata_provider',
  'sandbox_ssh_private_key',
  'image_api_format',
  'image_api_format_edit',
])

const expandedConfigKeys = ref<Set<string>>(new Set())
const toggleConfigHelp = (item: ConfigItem) => {
  const next = new Set(expandedConfigKeys.value)
  if (next.has(item.key)) next.delete(item.key)
  else next.add(item.key)
  expandedConfigKeys.value = next
}

/** 复制参数键：排障/查库时最常要的那一串 */
const copyConfigKey = async (key: string) => {
  try {
    await navigator.clipboard.writeText(key)
    showToast(`已复制参数键 ${key}`, 'success')
  } catch {
    showToast('复制失败，请手动选择参数键', 'warning')
  }
}

/** 快速筛选：全部 / 未保存 / 非默认值（在当前分组内过滤） */
type ConfigQuickFilter = 'all' | 'dirty' | 'nd'
const configQuickFilter = ref<ConfigQuickFilter>('all')

const configQuickFilterCount = (mode: ConfigQuickFilter, cat?: string) => {
  // 必须和「实际渲染的行」及「跨分组聚合视图」同一口径：
  // 按有效归属取值并排除 CONFIG_HIDDEN_KEYS（及 login 抽屉专属键），避免左栏数字与右侧列表条数不一致。
  const items = cat
    ? effectiveItemsFor(cat).filter((it) => !CONFIG_HIDDEN_KEYS.has(it.key))
    : (() => {
        const seen = new Set<string>()
        const list: ConfigItem[] = []
        for (const c of configNavFlatCats.value) {
          for (const it of effectiveItemsFor(c)) {
            if (seen.has(it.key) || CONFIG_HIDDEN_KEYS.has(it.key)) continue
            if (c === 'login' && !LOGIN_PARAM_PAGE_KEYS.has(it.key)) continue
            seen.add(it.key)
            list.push(it)
          }
        }
        return list
      })()
  if (mode === 'dirty') return items.filter((it) => isConfigItemModified(it.key)).length
  if (mode === 'nd') return items.filter((it) => isConfigItemNonDefault(it)).length
  return items.length
}

/** 左栏筛选 chips 的三档（计数口径：全站汇总，点击「未保存 / 非默认」切换为跨分组聚合视图） */
const configQuickFilterChips = computed(() => [
  { mode: 'all' as ConfigQuickFilter, label: '分组', count: null as number | null,
    title: '按分组查看参数' },
  { mode: 'dirty' as ConfigQuickFilter, label: '未保存',
    count: configQuickFilterCount('dirty'),
    title: '跨分组汇总本次改过、还没保存的参数' },
  { mode: 'nd' as ConfigQuickFilter, label: '非默认',
    count: configQuickFilterCount('nd'),
    title: '跨分组汇总与出厂默认值不同的参数（排障时先看这些）' },
])

/** 跨分组聚合视图数据：点击「未保存 / 非默认」时按分组列出全站所有命中项 */
const configAggregateGroups = computed(() => {
  if (configQuickFilter.value === 'all') return []
  const mode = configQuickFilter.value
  return configNavFlatCats.value
    .map((cat) => {
      const items = effectiveItemsFor(cat).filter((it) => {
        if (CONFIG_HIDDEN_KEYS.has(it.key)) return false
        return mode === 'dirty' ? isConfigItemModified(it.key) : isConfigItemNonDefault(it)
      })
      return {
        cat,
        label: getCategoryLabel(cat),
        subtitle: getGroupSubtitle(cat),
        items,
      }
    })
    .filter((group) => group.items.length > 0)
})

/** 左栏模块状态胶囊（邮件/知识库/图像启用态、沙箱/元数据运行模式） */
const getConfigCategoryBadge = (cat: string) =>
  getCategoryStatusBadge(cat, (key) => String(configIndex.value.byKey.get(key)?.value ?? ''))

/** 复制全站非默认参数排障摘要 */
const copyNonDefaultSummary = async () => {
  const entries = configNavFlatCats.value.flatMap((cat) =>
    effectiveItemsFor(cat)
      .filter((it) => !CONFIG_HIDDEN_KEYS.has(it.key) && isConfigItemNonDefault(it))
      .map((it) => ({
        categoryLabel: getCategoryLabel(cat),
        title: configTitleOf(it),
        key: it.key,
        currentValue: configValueText(it),
        defaultValue: configDefaultLabel(it) || String(configMetaOf(it)?.default ?? ''),
        isSecret: Boolean(it.is_secret),
      })),
  )
  const markdown = buildNonDefaultSummaryMarkdown(entries)
  const ok = await copyToClipboard(markdown)
  if (ok) {
    showToast(`已复制 ${entries.length} 项非默认参数摘要，可直接粘贴用于排障`, 'success')
  } else {
    showToast('复制失败，请检查浏览器剪贴板权限', 'warning')
  }
}

/** 顶部「快速跳转」锚点：只展示当前生效（有可见参数）的分区，避免把未生效的折叠分区列出来 */
const activeAnchorSections = computed(() =>
  activeSectionsToRender.value.filter((sec) => sec.items.length > 0),
)

/** 分区快捷锚点：平滑滚动到对应分区卡片 */
const scrollToConfigSection = (sectionId: string) => {
  // 折叠态下正文是 display:none；先展开再滚动，否则「快速跳转」看起来没反应。
  setConfigSectionCollapsed(realizedActiveCategory.value, sectionId, false)
  nextTick(() => {
    const el = document.getElementById(`config-section-${sectionId}`)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

/** 当前筛选在「别的分组」里的命中数：本组为空时告诉用户东西在哪儿 */
const configQuickFilterElsewhere = computed(() => {
  if (configQuickFilter.value === 'all') return []
  const current = realizedActiveCategory.value
  return orderedCategories.value
    .map(String)
    .filter((cat) => cat !== current)
    .map((cat) => ({ cat, label: getCategoryLabel(cat), count: configQuickFilterCount(configQuickFilter.value, cat) }))
    .filter((row) => row.count > 0)
})

const matchesConfigQuickFilter = (item: ConfigItem) => {
  if (configQuickFilter.value === 'all') return true
  return configQuickFilter.value === 'dirty'
    ? isConfigItemModified(item.key)
    : isConfigItemNonDefault(item)
}

interface ConfigSectionRow {
  id: string
  title: string
  sub?: string
  hint?: string
  items: ConfigItem[]
  /** 被门控挡掉的项：渲染成占位条而不是消失 */
  hiddenItems: ConfigItem[]
  /** 门控原因（谁在拦），用于占位条文案 */
  gateKey: string
  gateTitle: string
  gateValueText: string
  /** 一键切到可用状态时要写的值（空表示该门控不支持一键切换） */
  gateWanted: string
}

/**
 * 把某个分组拆成「分区 → 行」。
 *
 * 行仍然来自 `getVisibleItems()`（显隐规则一处不搬），这里只负责：
 * 1. 按 schema 的分区顺序把行摆进分区（不改任何显隐判定）；
 * 2. 把被挡掉的键按门控归拢，交给占位条说明「为什么没有」；
 * 3. 未登记的键（新参数 / 手工加库）落到「未归类参数」，不至于消失。
 */
const configSectionsFor = (cat: string): ConfigSectionRow[] => {
  const all = configGroups.value[cat] || []
  if (!all.length) return []
  // login 整组由 LoginOptionsPanel 渲染，分区逻辑不介入
  if (cat === 'login') return []
  // 用全局索引取项：schema 声明在本组、但库里落在别的分组的键也要能渲染出来
  const byKey = configIndex.value.byKey
  const consumed = new Set<string>()
  const rows: ConfigSectionRow[] = []

  const buildRow = (def: ConfigSectionDef): ConfigSectionRow | null => {
    const items: ConfigItem[] = []
    const hiddenItems: ConfigItem[] = []
    for (const key of def.items) {
      const item = byKey.get(key)
      if (!item) continue
      consumed.add(key)
      // 故意不渲染的键（内部状态、编辑入口在别处的）：既不算行，也不算「被门控」
      if (CONFIG_HIDDEN_KEYS.has(key)) continue
      if (!matchesConfigQuickFilter(item)) continue
      // 显隐一律按「该键在库里所属分组」的规则求值：
      // 库里归到别的分组（如 user_registration_enabled 还在 general）时也走它自己那组的可见性，
      // 不能因为跨组就默认可见——否则别的分组里被开关隐藏的键会被搬过来显示。
      const ownerCat = configIndex.value.dbCatOf.get(key) || cat
      const ownerVisible = visibleKeysByCat.value.get(ownerCat)
      if (!ownerVisible || ownerVisible.has(key)) items.push(item)
      else hiddenItems.push(item)
    }
    if (!items.length && !hiddenItems.length) return null
    // 为什么被挡：先看「分区自己的门控」（知识库/邮件/图像总开关、沙箱策略…），
    // 分区门控满足时再看「单项门控」（SSH 密码 vs 私钥、水印样式…）。
    // 只看单项门控会让整块被总开关挡掉的分区说不出原因、也拿不到一键开启按钮。
    const reasonGate = configGateSatisfied(def.gate)
      ? (hiddenItems.map((it) => configMetaOf(it)?.gate).find(Boolean) as ConfigGate | undefined)
      : def.gate
    const wanted = configGateWanted(reasonGate)
    const gateKey = wanted[0]?.key || ''
    const gateSource = gateKey ? byKey.get(gateKey) : undefined
    return {
      id: def.id,
      title: def.title,
      sub: def.sub,
      hint: def.hint,
      items,
      hiddenItems,
      gateKey,
      gateTitle: gateKey ? configItemTitle(gateKey) : '',
      gateValueText: gateSource ? configValueText(gateSource) : '',
      gateWanted: wanted[0]?.value || '',
    }
  }

  for (const def of (CONFIG_SECTIONS[cat] || [])) {
    const row = buildRow(def)
    if (row) rows.push(row)
  }
  // schema 里没登记的键：照常渲染，别让新参数静默消失
  const rest = all.filter((it) => !consumed.has(it.key)
    && !CONFIG_HIDDEN_KEYS.has(it.key)
    && displayCatOf(it.key) === cat
    && matchesConfigQuickFilter(it))
  if (rest.length) {
    rows.push({
      id: 'unclassified',
      title: '未归类参数',
      sub: '这些参数还没归到具体分区，仍可正常修改与保存',
      items: rest.filter((it) => visibleKeysByCat.value.get(cat)?.has(it.key) ?? true),
      hiddenItems: rest.filter((it) => !(visibleKeysByCat.value.get(cat)?.has(it.key) ?? true)),
      gateKey: '',
      gateTitle: '',
      gateValueText: '',
      gateWanted: '',
    })
  }
  return rows
}

/**
 * 参数键的「跨分组索引」。
 *
 * 为什么需要：分组归属有两份来源——库里的 `category` 字段，和 configSchema.ts 的声明。
 * 两者会不一致：例如 `user_registration_enabled`（V162 建在 general）、
 * `miniprogram_enabled`（V171 建在 other）本该由 V232 改到 login，但环境里可能没改到，
 * 结果它们既不在登录面板里（面板整块退化成「缺少 N 项配置」），又掉进别的分组的「未归类」。
 *
 * 呈现层以 **schema 声明的分组为准**，库里归类只作兜底：这样即使迁移没跑完，参数也会出现在
 * 它该在的那一组里；保存、撤销、未保存计数都还是同一份 ConfigItem，不受影响。
 */
const configIndex = computed(() => {
  const byKey = new Map<string, ConfigItem>()
  const dbCatOf = new Map<string, string>()
  for (const cat in configGroups.value) {
    for (const item of (configGroups.value[cat] || [])) {
      byKey.set(item.key, item)
      dbCatOf.set(item.key, cat)
    }
  }
  return { byKey, dbCatOf }
})

/** 参数键 → schema 声明的分组 */
const declaredCatOfKey = computed(() => {
  const map = new Map<string, string>()
  for (const cat in CONFIG_SECTIONS) {
    for (const section of (CONFIG_SECTIONS[cat] || [])) {
      for (const key of section.items) map.set(key, cat)
    }
  }
  return map
})

/**
 * 参数最终展示在哪个分组：schema 优先，但有两种情况必须回落到库里的分组。
 *
 * 1) 声明的分组在后端返回里根本不存在（典型：迁移没跑完，压根没有 login 分类）——
 *    这时如果还按 schema 摘过去，它会「归位到一个不存在的组」，最终哪儿都不渲染；
 * 2) 声明进 login 的键必须是登录面板**真正渲染**的键（LOGIN_PARAM_PAGE_KEYS）——
 *    面板是手写的，多摘一个进去等于把该键从原来的组里摘掉又没人渲染。
 */
const displayCatOf = (key: string) => {
  const declared = declaredCatOfKey.value.get(key)
  const dbCat = configIndex.value.dbCatOf.get(key) || ''
  if (!declared) return dbCat
  if (!configGroups.value[declared]) return dbCat
  if (declared === 'login' && !LOGIN_PARAM_PAGE_KEYS.has(key)) return dbCat
  return declared
}

/** 某个分组「实际会渲染」的全部参数（含从别的分组归位过来的、未登记的新键） */
const effectiveItemsFor = (cat: string): ConfigItem[] => {
  if (cat === 'login') return loginConfigItems.value
  const seen = new Set<string>()
  const out: ConfigItem[] = []
  for (const item of (configGroups.value[cat] || [])) {
    if (displayCatOf(item.key) !== cat) continue
    out.push(item)
    seen.add(item.key)
  }
  for (const section of (CONFIG_SECTIONS[cat] || [])) {
    for (const key of section.items) {
      if (seen.has(key)) continue
      const item = configIndex.value.byKey.get(key)
      if (item) {
        out.push(item)
        seen.add(key)
      }
    }
  }
  return out
}

/** 登录面板用的参数：schema 声明的登录键（可能散落在库里其它分组）+ 库里归到 login 的其它键 */
const loginConfigItems = computed<ConfigItem[]>(() => {
  const seen = new Set<string>()
  const out: ConfigItem[] = []
  for (const section of (CONFIG_SECTIONS['login'] || [])) {
    for (const key of section.items) {
      const item = configIndex.value.byKey.get(key)
      if (item) {
        out.push(item)
        seen.add(key)
      }
    }
  }
  for (const item of (configGroups.value['login'] || [])) {
    if (!seen.has(item.key)) {
      out.push(item)
      seen.add(item.key)
    }
  }
  // 面板 REQUIRED_ITEM_KEYS 里可能还有 schema 没登记、库里也不在 login 组的键
  // （典型：迁移落后时 ldap_server_protocol 仍留在 general）——按白名单从全局索引借用一次，
  // 否则面板会显示「登录选项缺少 1 项配置」，而那个键安静地躺在别的分组的「未归类」里。
  for (const key of LOGIN_PARAM_PAGE_KEYS) {
    if (seen.has(key)) continue
    const item = configIndex.value.byKey.get(key)
    if (item) {
      out.push(item)
      seen.add(key)
    }
  }
  return out
})

/** 每个分组按既有规则（getVisibleItems）算出的可见键集合；跨组渲染时用它求值 */
const visibleKeysByCat = computed(() => {
  const map = new Map<string, Set<string>>()
  for (const cat in configGroups.value) {
    // login 由手写面板渲染；默认 forRender=true 会清空，命令面板于是把所有登录项
    // 误判成「当前未生效」。命令面板需要的是可见键集合，按搜索口径取完整列表。
    map.set(
      cat,
      new Set(
        getVisibleItems(configGroups.value[cat] || [], cat, cat !== 'login')
          .map((it) => it.key),
      ),
    )
  }
  return map
})

/**
 * 「整组被同一个开关挡住」的汇总。
 *
 * 不加这层的话，新装环境（沙箱=宿主机、知识库/邮件/图像默认关闭）打开参数页会看到
 * 5~6 个黄框、几十个参数名和好几个语义互斥的「开启并配置」按钮。
 * 这里把它们收成一行：说清「谁在拦、拦了多少项、分别是哪几个分区」。
 * 只在**整组一个可编辑项都没有**、且被挡的分区共用同一个门控参数时才启用；
 * 门控期望值一致时给一个按钮，不一致（如 sandbox_policy 的 4 种策略）就不给按钮——
 * 让用户去上方的策略选择器里选，避免一键写出个用不了的策略。
 */
/** 汇总条上的「开启并配置」：只传门控三要素，避免模板里拼半个 ConfigSectionRow */
const enableSummaryGate = () => {
  const summary = activeGateSummary.value
  if (!summary || !summary.wanted) return
  enableConfigGate({ gateKey: summary.gateKey, gateTitle: summary.gateTitle, gateWanted: summary.wanted })
}

/**
 * 有汇总条时只渲染「有可编辑项」的分区——装门控开关那一张必须留下，否则用户没法把它打开。
 * （之前这里返回 []，汇总条会把总开关一起藏掉，这是评审指出的第二个坑。）
 */
const activeSectionsToRender = computed(() => {
  const summary = activeGateSummary.value
  if (!summary) return activeConfigSections.value
  const keepIds = new Set(sectionsToRender(gateSummaryRows.value, summary).map((row) => row.id))
  return activeConfigSections.value.filter((row) => keepIds.has(row.id))
})

/** 当前分组的分区行：模板只算一次（空态判断与渲染共用同一份结果） */
const activeConfigSections = computed(() => configSectionsFor(realizedActiveCategory.value))

/** 交给纯函数判定的最小行形状（判定逻辑在 utils/configGateSummary.ts，有 node 行为测试） */
const gateSummaryRows = computed<GateSummaryRow[]>(() =>
  activeConfigSections.value.map((row) => ({
    id: row.id,
    title: row.title,
    gateKey: row.gateKey,
    gateTitle: row.gateTitle,
    gateValueText: row.gateValueText,
    gateWanted: row.gateWanted,
    reason: configGateReasonOf(row),
    visibleItemCount: row.items.length,
    itemKeys: row.items.map((item) => item.key),
    hiddenCount: row.hiddenItems.length,
  })))

/**
 * 整组被同一个开关挡住时收成一行汇总。
 *
 * 判定写在 utils/configGateSummary.ts：只有抽成纯函数才能真跑一遍。
 * 上一版把条件写在组件里，`rows.some(items>0) → null` 与「每个受门控的组都有一张可见的
 * 总开关分区」互相排斥，汇总条实际永远不会出现，而只断言字符串存在的测试全绿。
 */
const activeGateSummary = computed(() => buildGateSummary(gateSummaryRows.value))

/** 按参数键取当前 ConfigItem（门控求值要读别的参数的当前值） */
const configItemByKey = (key: string) =>
  Object.values(configGroups.value).flat().find((it) => it.key === key)

/** 门控是否已满足：`[键, 期望值]` 或 `[键1, 值1, 键2, 值2]`，数组表示其中之一即可 */
function configGateSatisfied(gate?: ConfigGate) {
  if (!gate) return true
  const raw = gate as unknown as Array<string | string[]>
  for (let i = 0; i + 1 < raw.length; i += 2) {
    const key = raw[i] as string
    const want = raw[i + 1]
    const current = String(configItemByKey(key)?.value ?? '')
    const ok = Array.isArray(want) ? want.includes(current) : current === String(want)
    if (!ok) return false
  }
  return true
}

/** 沙箱策略的短名（与执行策略下拉的选项同义，只用于「当前 X」这类只读文案） */
const SANDBOX_POLICY_SHORT_LABEL: Record<string, string> = {
  local: '宿主机本地工作区',
  docker: 'Docker 容器',
  k8s: 'Kubernetes Pod',
  e2b: 'E2B 云端',
  ssh: 'SSH 远程主机',
}

/** 门控值与聚合摘要的可读文案（仅真布尔键才把 0/1 译为开启/关闭，避免把数字 1 张/0 天误译） */
function configValueText(item: ConfigItem) {
  const raw = String(item.value ?? '')
  if (item.is_secret) return raw ? '已填写' : '未填写'
  if (item.key === 'sandbox_policy' && SANDBOX_POLICY_SHORT_LABEL[raw]) return SANDBOX_POLICY_SHORT_LABEL[raw]
  if (raw === 'true' || raw === 'false') return raw === 'true' ? '开启' : '关闭'
  if ((raw === '1' || raw === '0') && isZeroOneBoolean(item)) return raw === '1' ? '开启' : '关闭'
  return raw || '未填写'
}

/** 占位条上的「一键开启 / 切换」：把门控参数写到可用值，仍归保存流程管 */
/**
 * 门控目标值在当前环境是否**不可用**（返回原因，可用时空串）。
 *
 * 主要是 sandbox_policy：下拉里 docker / k8s 会按探测结果禁用（没有 daemon / 非 in-cluster），
 * 后端 `validate_config_update()` 并不校验它，`resolve_effective_sandbox_policy()` 也只做小写归一，
 * 所以前端这一层是唯一防线——不拦的话「一键开启」能写出一个环境根本跑不起来的策略。
 */
const configGateBlockedReason = (gateKey: string, gateValue: string) => {
  if (gateKey !== 'sandbox_policy') return ''
  const option = sandboxPolicyOptions.value.find((opt) => opt.value === gateValue)
  if (!option) return ''
  return option.disabled ? (option.desc || '当前环境不支持该策略') : ''
}

const enableConfigGate = (section: Pick<ConfigSectionRow, 'gateKey' | 'gateTitle' | 'gateWanted'>) => {
  if (!section.gateKey || !section.gateWanted) return
  const item = Object.values(configGroups.value).flat().find((it) => it.key === section.gateKey)
  if (!item) return
  const blocked = configGateBlockedReason(section.gateKey, section.gateWanted)
  if (blocked) {
    showToast(`不能切到该状态：${blocked}`, 'warning')
    return
  }
  // 门控值就是库里的字面量（true/false、0/1、remote、enabled…），直接写，不经过布尔转换，
  // 免得多写一层映射把 0/1 与 true/false 两套语义搞混。
  item.value = section.gateWanted
  showToast(`已把「${section.gateTitle}」切到可用状态，保存后生效`, 'success')
}

/** 门控原因文案（占位条标题） */
const configGateReasonOf = (section: ConfigSectionRow) => {
  const reason = CONFIG_GATE_REASON[section.gateKey]
  if (reason) return reason
  return section.gateTitle
    ? `「${section.gateTitle}」当前不满足条件`
    : '这批参数依赖其它设置，当前条件下不生效'
}

/** 左栏领域分层：12 个分组 → 4 个领域 */
const configNavDomains = computed(() => {
  const known = new Set(CONFIG_DOMAINS.flatMap((d) => d.cats))
  const extra = orderedCategories.value.filter((cat) => !known.has(String(cat))).map(String)
  const domains = CONFIG_DOMAINS.map((domain) => ({
    name: domain.name,
    cats: domain.cats.filter((cat) => orderedCategories.value.includes(cat)),
  })).filter((domain) => domain.cats.length)
  if (extra.length) domains.push({ name: '未归类', cats: extra })
  return domains
})

/** 摊平后的分组顺序（领域 → 分组）：桌面左栏与移动端胶囊共用同一顺序 */
const configNavFlatCats = computed(() => configNavDomains.value.flatMap((domain) => domain.cats))

// 参数全局搜索
const configSearchQuery = ref('')
//: login 分组里**参数页面板真正渲染**的键。
//:
//: 其余 6 个（attr_map / sync_schedule / sync_scope / sync_enabled /
//: initial_status / default_business_roles）的编辑入口在「同步 LDAP 用户」抽屉里，
//: 参数页没有对应锚点 —— 让它们出现在搜索结果里只会「点了没反应」。
//: 只在 `ldap_enabled=true` 时才渲染的键（连接信息整块随总开关显隐）。
//:
//: 它们在白名单里，但总开关关闭时页面上并不存在 —— 搜索要跟着一起排除，
//: 否则命中后点进去只切到分组、滚不到具体行。
const LDAP_CONDITIONAL_KEYS = new Set([
  'ldap_server_url', 'ldap_server_protocol', 'ldap_base_dn', 'ldap_bind_dn',
  'ldap_bind_password', 'ldap_tls_verify', 'ldap_timeout', 'ldap_user_filter',
])

//: OAuth2 登录的配置项在总开关关闭时整块收起；自动建号的默认角色/初始状态
//: 还要再受 auto_provision 控制。搜索与命令面板要跟随同样的可见性。
const OAUTH2_CONDITIONAL_KEYS = new Set([
  'oauth2_authorization_endpoint', 'oauth2_token_endpoint', 'oauth2_userinfo_endpoint',
  'oauth2_client_id', 'oauth2_client_secret', 'oauth2_scopes',
  'oauth2_identity_claim', 'oauth2_login_claim', 'oauth2_name_claim',
  'oauth2_email_claim', 'oauth2_email_verified_claim', 'oauth2_auto_provision',
  'oauth2_default_business_roles', 'oauth2_initial_status',
])
const OAUTH2_AUTO_PROVISION_KEYS = new Set([
  'oauth2_default_business_roles', 'oauth2_initial_status',
])

const LOGIN_PARAM_PAGE_KEYS = new Set([
  'hide_login_apikey', 'yovole_sso_enabled', 'ldap_enabled',
  'ldap_server_url', 'ldap_server_protocol', 'ldap_base_dn', 'ldap_bind_dn',
  'ldap_bind_password', 'ldap_tls_verify', 'ldap_timeout', 'ldap_user_filter',
  'oauth2_enabled', 'oauth2_authorization_endpoint', 'oauth2_token_endpoint',
  'oauth2_userinfo_endpoint', 'oauth2_client_id', 'oauth2_client_secret',
  'oauth2_scopes', 'oauth2_identity_claim', 'oauth2_login_claim',
  'oauth2_name_claim', 'oauth2_email_claim', 'oauth2_email_verified_claim',
  'oauth2_auto_provision',
  'oauth2_default_business_roles', 'oauth2_initial_status',
  'miniprogram_enabled', 'user_registration_enabled', 'password_expire_days',
  'login_log_retention_days',
])

/** login 分组里 LDAP 总开关的当前值（搜索过滤用，与面板内的 v-if 同源）。 */
const ldapLoginOnInConfig = computed(() => {
  const item = configIndex.value.byKey.get('ldap_enabled')
  return (item?.value || '').trim() === 'true'
})

const oauth2LoginOnInConfig = computed(() => {
  const item = configIndex.value.byKey.get('oauth2_enabled')
  return (item?.value || '').trim() === 'true'
})

const oauth2AutoProvisionOnInConfig = computed(() => {
  const item = configIndex.value.byKey.get('oauth2_auto_provision')
  return (item?.value || '').trim() === 'true'
})

/**
 * OAuth2 回调地址由后端按「系统配置 app_public_url → 环境变量 APP_PUBLIC_URL → 空」
 * 计算后返回，前端不再用浏览器当前域名猜测，避免与真实 redirect_uri 不一致。
 */
const oauth2Meta = ref<{
  callback_url: string
  public_base_url: string
  login_available: boolean
} | null>(null)
const oauth2CallbackUrl = computed(() => oauth2Meta.value?.callback_url || '')
const oauth2LoginAvailableInMeta = computed<boolean | null>(() =>
  oauth2Meta.value ? Boolean(oauth2Meta.value.login_available) : null,
)

const fetchOAuth2Meta = async () => {
  try {
    const res = await axios.get('/api/portal/system/configs/oauth2/meta')
    oauth2Meta.value = res.data?.data || null
  } catch {
    // 取不到真实对外地址时宁可显示空态，也不能给管理员一个错误的回调地址。
    oauth2Meta.value = null
  }
}

const handleOAuth2TestLogin = async () => {
  if (hasUnsavedConfigChanges.value) {
    showToast('请先保存当前配置，再使用 OAuth2 测试登录', 'warning')
    return
  }
  if (!oauth2CallbackUrl.value) {
    showToast('请先配置并保存平台对外访问地址，生成 OAuth2 回调地址', 'warning')
    return
  }
  if (oauth2Meta.value && !oauth2Meta.value.login_available) {
    showToast('已保存的 OAuth2 配置在服务端不可用（例如 Client Secret 无法解密），请重新录入密钥并保存', 'warning')
    return
  }
  const confirmed = await confirm({
    title: '测试 OAuth2 登录',
    message: '将使用已保存的 OAuth2 配置发起授权，成功后当前浏览器登录账号会切换为 OAuth2 账号。是否继续？',
    confirmText: '继续测试',
    cancelText: '取消',
  })
  if (!confirmed) return
  window.location.assign('/api/portal/auth/oauth2/login')
}

const totalConfigCountFor = (cat: string) => {
  // login 分组由 LoginOptionsPanel 渲染，通用循环拿不到列表 ——
  // 直接返回分组键数会显示 20，而页面上只有 14 项（抽屉里那 6 项不在这里）。
  if (cat === 'login') return LOGIN_PARAM_PAGE_KEYS.size
  // 口径是「实际归属本组的参数」：库里归类落后于迁移时（某键还在 general 但应属 login），
  // 两个分组都不能重复计数
  return effectiveItemsFor(cat).length
}
const configSearchResults = computed(() => {
  const q = configSearchQuery.value.trim().toLowerCase()
  if (!q) return []
  const results: Array<{ item: ConfigItem; category: string }> = []
  for (const [cat, items] of Object.entries(configGroups.value)) {
    // 必须复用 getVisibleItems：它承载「按开关隐藏从属项」等可见性规则。
    // 直接遍历 items 会搜到界面上并不存在的参数（如邮件服务关闭时的 SMTP 明细、
    // knowledge/sandbox 的隐藏项），点进去还因目标元素不存在而静默滚动失败。
    for (const item of getVisibleItems(items, cat, false)) {
      // login 分组：只搜参数页渲染得出的键，抽屉里的配置不在本页
      if (cat === 'login' && !LOGIN_PARAM_PAGE_KEYS.has(item.key)) continue
      // LDAP 总开关关闭时「连接信息」整块被 v-if 收起，这些键此刻在页面上不存在
      if (cat === 'login' && !ldapLoginOnInConfig.value && LDAP_CONDITIONAL_KEYS.has(item.key)) continue
      // OAuth2 总开关 / 自动建号分块收起时，同理排除不可见的子项
      if (cat === 'login' && !oauth2LoginOnInConfig.value && OAUTH2_CONDITIONAL_KEYS.has(item.key)) continue
      if (cat === 'login' && !oauth2AutoProvisionOnInConfig.value && OAUTH2_AUTO_PROVISION_KEYS.has(item.key)) continue
      const match =
        item.key.toLowerCase().includes(q) ||
        configTitleOf(item).toLowerCase().includes(q) ||
        (item.description || '').toLowerCase().includes(q) ||
        (configShortDescriptions[item.key] || '').toLowerCase().includes(q)
      // 分组按「实际归属」回填：库里归类落后时，搜索结果也要跳到它真正渲染的那一组
      if (match) results.push({ item, category: displayCatOf(item.key) || cat })
    }
  }
  return results
})

// 搜索交互状态 & ⌘K 全局命令面板
const configSearchOpen = ref(false)
const cmdPaletteOpen = ref(false)
const configSearchInputRef = ref<HTMLInputElement | null>(null)
const highlightedConfigKey = ref('')

/** ⌘K 全局命令面板条目：包含中文标题 + 被门控折叠的参数 */
const commandPaletteItems = computed<CommandPaletteItem[]>(() => {
  const out: CommandPaletteItem[] = []
  const seen = new Set<string>()
  for (const cat of configNavFlatCats.value) {
    const catLabel = getCategoryLabel(cat)
    for (const item of effectiveItemsFor(cat)) {
      if (seen.has(item.key) || CONFIG_HIDDEN_KEYS.has(item.key)) continue
      if (cat === 'login' && !LOGIN_PARAM_PAGE_KEYS.has(item.key)) continue

      const ownerCat = configIndex.value.dbCatOf.get(item.key) || cat
      const ownerVisible = visibleKeysByCat.value.get(ownerCat)
      const isLoginHidden = cat === 'login' && (
        (!ldapLoginOnInConfig.value && LDAP_CONDITIONAL_KEYS.has(item.key))
        || (!oauth2LoginOnInConfig.value && OAUTH2_CONDITIONAL_KEYS.has(item.key))
        || (!oauth2AutoProvisionOnInConfig.value && OAUTH2_AUTO_PROVISION_KEYS.has(item.key))
      )
      // 设计要求 OAuth2 子项在门控关闭时从命令面板排除，不能保留「一键解锁
      // OAuth2 + 自动建号」的入口；普通页面内的门控占位逻辑不受影响。
      if (isLoginHidden) continue
      seen.add(item.key)
      const isVisible = !ownerVisible || ownerVisible.has(item.key)

      let gatedHint = ''
      let gatedActions: Array<{ key: string; title: string; value: string }> = []
      if (!isVisible) {
        const metaGate = configMetaOf(item)?.gate
        const secDef = (CONFIG_SECTIONS[cat] || []).find((s) => s.items.includes(item.key))
        const activeGate = (secDef?.gate && !configGateSatisfied(secDef.gate)) ? secDef.gate : metaGate
        const wanted = configGateWanted(activeGate)
        gatedActions = wanted
          .filter((pair) => String(configIndex.value.byKey.get(pair.key)?.value ?? '') !== pair.value)
          .map((pair) => ({
            key: pair.key,
            title: configItemTitle(pair.key),
            value: pair.value,
          }))
        gatedHint = gatedActions.length
          ? `需先开启「${gatedActions.map((a) => a.title).join(' + ')}」`
          : '当前未生效'
      }

      out.push({
        key: item.key,
        title: configTitleOf(item),
        description: item.key === 'sandbox_policy'
          ? sandboxPolicyShortDesc.value
          : (configShortDescriptions[item.key] || item.description || ''),
        category: cat,
        categoryLabel: catLabel,
        gatedHint,
        gatedActions: gatedActions.length ? gatedActions : undefined,
        isModified: isConfigItemModified(item.key),
        isNonDefault: isConfigItemNonDefault(item),
      })
    }
  }
  return out
})

const locateConfigKey = (key: string, category?: string) => {
  const targetCat = category || displayCatOf(key) || realizedActiveCategory.value
  const item = configIndex.value.byKey.get(key)
  if (!item) return
  reviewDrawerOpen.value = false
  selectConfigSearchResult({ item, category: targetCat })
}

const handleCommandPaletteSelect = (entry: CommandPaletteItem) => {
  cmdPaletteOpen.value = false
  if (entry.gatedActions?.length) {
    if (!canSave) {
      selectConfigCategory(entry.category)
      showToast(`「${entry.title}」当前被门控隐藏，只读权限无法开启前置开关`, 'info')
      return
    }
    for (const act of entry.gatedActions) {
      const blocked = configGateBlockedReason(act.key, act.value)
      if (blocked) {
        selectConfigCategory(entry.category)
        showToast(`无法自动开启：${blocked}`, 'warning')
        return
      }
    }
    for (const act of entry.gatedActions) {
      enableConfigGate({
        gateKey: act.key,
        gateTitle: act.title,
        gateWanted: act.value,
      })
    }
  }
  locateConfigKey(entry.key, entry.category)
}

const selectConfigSearchResult = (result: { item: ConfigItem; category: string }) => {
  configSearchQuery.value = ''
  configSearchOpen.value = false
  // 搜索是「跨分组定位」，不该被当前分组的快速筛选挡住：否则点了结果既滚不到行、也高亮不到
  configQuickFilter.value = 'all'
  // 搜索场景由下面的 scrollIntoView 精确落到目标参数，跳过「滚到分组顶部」
  selectConfigCategory(result.category, false)
  expandConfigSectionForConfigKey(result.category, result.item.key)
  // 等切换到目标分组（含刚解锁的门控行）并完成 DOM 渲染后，再滚动定位并短暂高亮
  nextTick(() => {
    requestAnimationFrame(() => {
      let el = document.getElementById(`config-item-${result.item.key}`)
      if (
        !el
        && embedSource.value === 'registry'
        && (result.item.key === EMBED_SOURCE_CONFIG_KEY || EMBED_MANUAL_ONLY_KEYS.has(result.item.key))
      ) {
        el = document.getElementById('config-item-embed_model_name')
      }
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' })
        const highlightKey = el.id === 'config-item-embed_model_name' ? 'embed_model_name' : result.item.key
        highlightedConfigKey.value = highlightKey
        window.setTimeout(() => {
          if (highlightedConfigKey.value === highlightKey) {
            highlightedConfigKey.value = ''
          }
        }, 2200)
      } else {
        showToast(`已切到「${getCategoryLabel(result.category)}」，该参数当前被前置开关折叠`, 'info')
      }
    })
  })
}

const focusConfigSearch = () => {
  if (typeof window !== 'undefined' && window.innerWidth >= 768) {
    cmdPaletteOpen.value = !cmdPaletteOpen.value
    return
  }
  configSearchInputRef.value?.focus()
}

/**
 * 失焦后延迟收起搜索结果。
 *
 * 不能在模板里直接写 `@blur="setTimeout(...)"`：Vue 模板表达式的作用域是组件实例
 * 代理，而 `setTimeout` 不在模板白名单（白名单只有 Math/JSON/Date/console 这类），
 * 会被编译成 `_ctx.setTimeout` → 失焦瞬间抛 TypeError，搜索结果反而关不掉。
 */
const closeConfigSearchLater = () => {
  window.setTimeout(() => { configSearchOpen.value = false }, 150)
}

// 恢复单个参数为原值
const resetSingleConfigItem = (key: string) => {
  if (!originalConfigs.value || !(key in originalConfigs.value)) return
  const group = Object.values(configGroups.value).flat().find(i => i.key === key)
  if (group) {
    group.value = originalConfigs.value[key] ?? ''
    if (key === EMBED_SOURCE_CONFIG_KEY || EMBED_MANUAL_ONLY_KEYS.has(key)) {
      // 仅撤销 embed_source 本身才算撤销“已确认来源”；撤销连接字段时必须保留
      // 用户刚才的来源确认，否则 legacy 守卫会把保存误判成尚未确认来源。
      if (key === EMBED_SOURCE_CONFIG_KEY) embedSourceTouched.value = false
      globalEmbedTestResult.value = null
      syncEmbedSourceFromLoaded()
    }
    showToast(`已恢复参数 ${key} 为原值`, 'info')
  }
}

const metadataProvider = computed(() => {
  if (!configGroups.value) return 'local'
  for (const list of Object.values(configGroups.value)) {
    const item = list.find(x => x.key === 'metadata_provider')
    if (item) return item.value
  }
  return 'local'
})

const sqlExecutionMode = computed(() => {
  for (const list of Object.values(configGroups.value)) {
    const item = list.find(x => x.key === 'sql_execution_mode')
    if (item) return item.value.trim().toLowerCase() === 'local' ? 'local' : 'remote'
  }
  return 'remote'
})

const isKnowledgeFeatureEnabled = computed(() => {
  const list = configGroups.value.knowledge
  if (!list) return true
  const item = list.find(x => x.key === 'knowledge_base_enabled')
  return (item?.value ?? 'true') === 'true'
})

const isConfigItemDisabled = (_category: string, item: ConfigItem) => {
  if (item.key === 'third_party_user_sync_config') return true
  return !canSave
}
// 大模型请求读取超时（秒）：范围与后端 app/services/ai/runtime/agentscope/request_timeout.py
// 的校验保持一致，滑块直接受 min/max 约束，不给用户填出非法值的机会。
const LLM_READ_TIMEOUT_MIN = 30
const LLM_READ_TIMEOUT_MAX = 300
const LLM_READ_TIMEOUT_STEP = 10
const LLM_READ_TIMEOUT_DEFAULT = 180
/** 归一化到可选范围：非法值回退默认，越界值收敛到边界。 */
const getLlmReadTimeoutValue = (item: ConfigItem) => {
  // 数字输入框清空后是 ''，而 Number('') === 0 会被误判成合法值，需先挡掉空串
  const raw = String(item.value ?? '').trim()
  if (!raw) return LLM_READ_TIMEOUT_DEFAULT
  const value = Number(raw)
  if (!Number.isFinite(value)) return LLM_READ_TIMEOUT_DEFAULT
  return Math.min(LLM_READ_TIMEOUT_MAX, Math.max(LLM_READ_TIMEOUT_MIN, Math.round(value)))
}
const handleLlmReadTimeoutInput = (item: ConfigItem, event: Event) => {
  if (isConfigItemDisabled('agent', item)) return
  const value = Number((event.target as HTMLInputElement).value)
  const normalized = Number.isFinite(value)
    ? Math.min(LLM_READ_TIMEOUT_MAX, Math.max(LLM_READ_TIMEOUT_MIN, Math.round(value)))
    : LLM_READ_TIMEOUT_DEFAULT
  item.value = String(normalized)
}
/** 数值框失焦时归一化：手输可能为空或越界，统一收敛回合法区间。 */
const normalizeLlmReadTimeoutInput = (item: ConfigItem) => {
  if (isConfigItemDisabled('agent', item)) return
  item.value = String(getLlmReadTimeoutValue(item))
}
const getAgentToolcallTimeoutValue = (item: ConfigItem) => {
  const value = Number(item.value)
  if (Number.isInteger(value) && value >= 1 && value <= 3600) return value
  return 120
}
const getAgentToolLoopGlobalLimitValue = (item: ConfigItem) => {
  const value = Number(item.value)
  if (Number.isInteger(value) && value >= 1 && value <= 3600) return value
  return 50
}
const adjustAgentToolLoopGlobalLimit = (item: ConfigItem, delta: number) => {
  if (isConfigItemDisabled('agent', item)) return
  const current = getAgentToolLoopGlobalLimitValue(item)
  item.value = String(Math.min(3600, Math.max(1, current + delta)))
}
const handleAgentToolLoopGlobalLimitKeydown = (event: KeyboardEvent) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return
  if (['Backspace', 'Delete', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'Tab', 'Enter', 'Escape'].includes(event.key)) return
  if (!/^\d$/.test(event.key)) event.preventDefault()
}
const handleAgentToolLoopGlobalLimitInput = (item: ConfigItem, event: Event) => {
  if (isConfigItemDisabled('agent', item)) return
  const target = event.target as HTMLInputElement
  const digits = target.value.replace(/\D/g, '')
  item.value = digits
  target.value = digits
}
const normalizeAgentToolLoopGlobalLimitInput = (item: ConfigItem) => {
  const digits = String(item.value ?? '').replace(/\D/g, '')
  const value = Number(digits)
  item.value = Number.isFinite(value) && Number.isInteger(value) && value >= 1
    ? String(Math.min(3600, value))
    : '50'
}
// 委派上限（delegation_max_batch_calls / delegation_max_calls_per_agent）：
// 与工具超时/循环上限同样用 −/+ 步进控件，范围与后端校验保持一致。
// 后端仍是最终裁判（保存时 validate_config_update 会再校验一次）。
const DELEGATION_LIMIT_RANGES: Record<string, { min: number; max: number; fallback: number; unit: string }> = {
  delegation_max_batch_calls: { min: 1, max: 20, fallback: 4, unit: '个' },
  delegation_max_calls_per_agent: { min: 1, max: 10, fallback: 2, unit: '次' },
}
const DELEGATION_LIMIT_LABELS: Record<string, string> = {
  delegation_max_batch_calls: '批量委派任务上限',
  delegation_max_calls_per_agent: '同一子智能体调用次数上限',
}
const getDelegationLimitRange = (item: ConfigItem) =>
  DELEGATION_LIMIT_RANGES[item.key] ?? { min: 1, max: 20, fallback: 4, unit: '个' }
const getDelegationLimitMin = (item: ConfigItem) => getDelegationLimitRange(item).min
const getDelegationLimitMax = (item: ConfigItem) => getDelegationLimitRange(item).max
const getDelegationLimitValue = (item: ConfigItem) => {
  const { min, max, fallback } = getDelegationLimitRange(item)
  const value = Number(item.value)
  if (Number.isInteger(value) && value >= min && value <= max) return value
  return fallback
}
const adjustDelegationLimit = (item: ConfigItem, delta: number) => {
  if (isConfigItemDisabled('agent', item)) return
  const { min, max } = getDelegationLimitRange(item)
  item.value = String(Math.min(max, Math.max(min, getDelegationLimitValue(item) + delta)))
}
const handleDelegationLimitKeydown = (event: KeyboardEvent) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return
  if (['Backspace', 'Delete', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'Tab', 'Enter', 'Escape'].includes(event.key)) return
  if (!/^\d$/.test(event.key)) event.preventDefault()
}
const handleDelegationLimitInput = (item: ConfigItem, event: Event) => {
  if (isConfigItemDisabled('agent', item)) return
  const target = event.target as HTMLInputElement
  const digits = target.value.replace(/\D/g, '')
  item.value = digits
  target.value = digits
}
const normalizeDelegationLimitInput = (item: ConfigItem) => {
  const { min, max, fallback } = getDelegationLimitRange(item)
  const digits = String(item.value ?? '').replace(/\D/g, '')
  const value = Number(digits)
  item.value = Number.isFinite(value) && Number.isInteger(value) && value >= min
    ? String(Math.min(max, value))
    : String(fallback)
}
const adjustAgentToolcallTimeout = (item: ConfigItem, delta: number) => {
  if (isConfigItemDisabled('agent', item)) return
  const current = getAgentToolcallTimeoutValue(item)
  item.value = String(Math.min(3600, Math.max(1, current + delta)))
}
const handleAgentToolcallTimeoutKeydown = (event: KeyboardEvent) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return
  if (['Backspace', 'Delete', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'Tab', 'Enter', 'Escape'].includes(event.key)) return
  if (!/^\d$/.test(event.key)) event.preventDefault()
}
const handleAgentToolcallTimeoutInput = (item: ConfigItem, event: Event) => {
  if (isConfigItemDisabled('agent', item)) return
  const target = event.target as HTMLInputElement
  const digits = target.value.replace(/\D/g, '')
  item.value = digits
  target.value = digits
}
const normalizeAgentToolcallTimeoutInput = (item: ConfigItem) => {
  const digits = String(item.value ?? '').replace(/\D/g, '')
  const value = Number(digits)
  item.value = Number.isFinite(value) && Number.isInteger(value) && value >= 1
    ? String(Math.min(3600, value))
    : '120'
}
// producer 硬超时看门狗。与工具超时的唯一区别是下界：0 是合法值，表示关闭看门狗
// （后端 validate_producer_hard_timeout 接受 0 或 60-86400）。注意「清空输入框」不等于
// 「填 0」——空值一律回落默认值，否则用户误删一下就静默关掉了兜底。
// 上限与工具级/版本级超时同口径：工具级允许配到 86400，看门狗若只到 3600，那些长预算
// 就永远跑不完（整轮先被取消），配置等于白配。
const PRODUCER_HARD_TIMEOUT_MIN = 0
const PRODUCER_HARD_TIMEOUT_MAX = 86400
const PRODUCER_HARD_TIMEOUT_DEFAULT = 600
const getProducerHardTimeoutValue = (item: ConfigItem) => {
  const raw = String(item.value ?? '').trim()
  if (raw === '') return PRODUCER_HARD_TIMEOUT_DEFAULT
  const value = Number(raw)
  if (Number.isInteger(value) && value >= PRODUCER_HARD_TIMEOUT_MIN && value <= PRODUCER_HARD_TIMEOUT_MAX) return value
  return PRODUCER_HARD_TIMEOUT_DEFAULT
}
const adjustProducerHardTimeout = (item: ConfigItem, delta: number) => {
  if (isConfigItemDisabled('agent', item)) return
  const current = getProducerHardTimeoutValue(item)
  item.value = String(Math.min(PRODUCER_HARD_TIMEOUT_MAX, Math.max(PRODUCER_HARD_TIMEOUT_MIN, current + delta)))
}
const handleProducerHardTimeoutKeydown = (event: KeyboardEvent) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return
  if (['Backspace', 'Delete', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'Tab', 'Enter', 'Escape'].includes(event.key)) return
  if (!/^\d$/.test(event.key)) event.preventDefault()
}
const handleProducerHardTimeoutInput = (item: ConfigItem, event: Event) => {
  if (isConfigItemDisabled('agent', item)) return
  const target = event.target as HTMLInputElement
  const digits = target.value.replace(/\D/g, '')
  item.value = digits
  target.value = digits
}
const normalizeProducerHardTimeoutInput = (item: ConfigItem) => {
  const digits = String(item.value ?? '').replace(/\D/g, '')
  if (digits === '') {
    item.value = String(PRODUCER_HARD_TIMEOUT_DEFAULT)
    return
  }
  const value = Number(digits)
  item.value = Number.isInteger(value) && value >= PRODUCER_HARD_TIMEOUT_MIN
    ? String(Math.min(PRODUCER_HARD_TIMEOUT_MAX, value))
    : String(PRODUCER_HARD_TIMEOUT_DEFAULT)
}
const parseJson = (val: string) => {
  try {
    return JSON.parse(val)
  } catch (e) {
    return null
  }
}
const originalConfigs = ref<{ [key: string]: string }>({})
const configLoading = ref(false)
const saving = ref(false)
// 记录加载时是否把老库遗留的 agent_prompt_layout_mode='legacy' 归一成了 'enabled'：
// 若管理员随后修改灰度比例（如拉到 0% 紧急刹车）并保存，必须把 mode='enabled' 一并落库，
// 否则库里仍残留 legacy + 0%，刷新后又会被无迁移兼容逻辑自动抬回 100%。
const legacyLayoutNormalizedOnLoad = ref(false)
const brandingSaving = ref(false)
const brandingIconUploading = ref(false)
const showSecrets = ref<{ [key: string]: boolean }>({})

const brandingConfig = ref({
  enabled: false,
  apple_touch_icon_url: null as string | null,
  apple_touch_icon_params: { ...DEFAULT_APPLE_TOUCH_PARAMS } as AppleTouchIconParams,
  product_name: 'NanZi AI Agent',
  login_subtitle: 'Your Intelligent Agent Platform',
  icon_url: '/favicon.svg',
  hide_login_sso: false,
  hide_version_link: false,
  contact_markdown: '',
  copyright_text: '',
  default_agent_name: 'NanZi · AI',
})
const brandingIconInput = ref<HTMLInputElement | null>(null)
const brandingIconResetting = ref(false)
const brandingShowCustomIconUrl = ref(false)
const brandingThumbLoadFailed = ref(false)
const brandingPreviewField = ref<BrandingPreviewField | null>(null)
const brandingPreviewSeq = ref(0)
const brandingPreviewForceSwitch = ref(false)

watch(
  () => brandingConfig.value.icon_url,
  () => {
    brandingThumbLoadFailed.value = false
  },
)

const brandingThumbSrc = computed(() => {
  if (brandingThumbLoadFailed.value) return DEFAULT_BRANDING_ICON
  return (brandingConfig.value.icon_url || '').trim() || DEFAULT_BRANDING_ICON
})

const onBrandingThumbError = () => {
  if (brandingThumbSrc.value !== DEFAULT_BRANDING_ICON) {
    brandingThumbLoadFailed.value = true
  }
}

const focusBrandingPreview = (field: BrandingPreviewField, forceSwitch = false) => {
  if (!brandingConfig.value.enabled && !forceSwitch) return
  brandingPreviewField.value = field
  brandingPreviewForceSwitch.value = forceSwitch
  brandingPreviewSeq.value += 1
}

const pickBrandingTrackedFields = (cfg: typeof brandingConfig.value) => ({
  enabled: !!cfg.enabled,
  product_name: cfg.product_name || '',
  login_subtitle: cfg.login_subtitle || '',
  icon_url: cfg.icon_url || '',
  hide_login_sso: !!cfg.hide_login_sso,
  hide_version_link: !!cfg.hide_version_link,
  contact_markdown: cfg.contact_markdown || '',
  copyright_text: cfg.copyright_text || '',
  default_agent_name: cfg.default_agent_name || '',
})

const brandingSavedSnapshot = ref(pickBrandingTrackedFields(brandingConfig.value))

const brandingDirtyCount = computed(() => {
  const curr = pickBrandingTrackedFields(brandingConfig.value)
  const saved = brandingSavedSnapshot.value
  return (Object.keys(curr) as Array<keyof typeof curr>).filter((k) => curr[k] !== saved[k]).length
})

const discardBrandingChanges = () => {
  const saved = brandingSavedSnapshot.value
  brandingConfig.value = {
    ...brandingConfig.value,
    ...saved,
  }
}

const fetchBrandingConfig = async () => {
  try {
    const res = await axios.get('/api/portal/system/branding')
    const data = res.data || {}
    brandingConfig.value = {
      enabled: !!data.enabled,
      apple_touch_icon_url: data.apple_touch_icon_url ?? null,
      apple_touch_icon_params: { ...DEFAULT_APPLE_TOUCH_PARAMS, ...(data.apple_touch_icon_params || {}) },
      product_name: data.product_name || 'NanZi AI Agent',
      login_subtitle: data.login_subtitle || 'Your Intelligent Agent Platform',
      icon_url: data.icon_url || '/favicon.svg',
      hide_login_sso: !!data.hide_login_sso,
      hide_version_link: !!data.hide_version_link,
      contact_markdown: data.contact_markdown || '',
      copyright_text: data.copyright_text || '',
      default_agent_name: data.default_agent_name || 'NanZi · AI',
    }
    brandingSavedSnapshot.value = pickBrandingTrackedFields(brandingConfig.value)
  } catch {
    showToast('品牌配置加载失败', 'error')
  }
}

const saveBrandingConfig = async () => {
  brandingSaving.value = true
  try {
    await axios.put('/api/portal/system/branding', { ...brandingConfig.value })
    brandingSavedSnapshot.value = pickBrandingTrackedFields(brandingConfig.value)
    const { loadBranding } = await import('@/composables/useBranding')
    await loadBranding(true)
    showToast('品牌配置已保存', 'success')
  } catch (e: any) {
    showToast(e.response?.data?.detail || '保存失败', 'error')
  } finally {
    brandingSaving.value = false
  }
}

const showCropper = ref(false)
const cropperImageSrc = ref('')
const cropperZoom = ref(1)
const cropperOffset = ref({ x: 0, y: 0 })
const cropperImageFile = ref<File | null>(null)
const cropperImageType = ref('')
const cropperInitWidth = ref(0)
const cropperInitHeight = ref(0)

const cropperImageStyle = computed(() => {
  return {
    width: `${cropperInitWidth.value}px`,
    height: `${cropperInitHeight.value}px`,
    transform: `translate(${cropperOffset.value.x}px, ${cropperOffset.value.y}px) scale(${cropperZoom.value})`,
    transformOrigin: 'center center',
  }
})

const isDraggingCropper = ref(false)
const cropperDragStart = ref({ x: 0, y: 0 })

const onCropperMouseDown = (e: MouseEvent) => {
  isDraggingCropper.value = true
  cropperDragStart.value = { x: e.clientX - cropperOffset.value.x, y: e.clientY - cropperOffset.value.y }
}

const onCropperMouseMove = (e: MouseEvent) => {
  if (!isDraggingCropper.value) return
  cropperOffset.value = {
    x: e.clientX - cropperDragStart.value.x,
    y: e.clientY - cropperDragStart.value.y
  }
}

const onCropperMouseUp = () => {
  isDraggingCropper.value = false
}

const onCropperTouchStart = (e: TouchEvent) => {
  if (e.touches.length !== 1) return
  const touch = e.touches[0]
  if (!touch) return
  isDraggingCropper.value = true
  cropperDragStart.value = {
    x: touch.clientX - cropperOffset.value.x,
    y: touch.clientY - cropperOffset.value.y
  }
}

const onCropperTouchMove = (e: TouchEvent) => {
  if (!isDraggingCropper.value || e.touches.length !== 1) return
  const touch = e.touches[0]
  if (!touch) return
  cropperOffset.value = {
    x: touch.clientX - cropperDragStart.value.x,
    y: touch.clientY - cropperDragStart.value.y
  }
}

const triggerBrandingIconUpload = () => {
  brandingIconInput.value?.click()
}

const uploadBrandingIconDirectly = async (fileOrBlob: File | Blob, filename = 'icon.png') => {
  brandingIconUploading.value = true
  try {
    const uploadFile = fileOrBlob instanceof File ? fileOrBlob : new File([fileOrBlob], filename, { type: fileOrBlob.type })
    const form = new FormData()
    form.append('file', uploadFile)
    // 桌面图标（Apple touch icon）另存一份：iOS 只抓 /apple-touch-icon.png，
    // 且必须是满版不透明的 180×180，不能直接复用带透明底的 favicon。
    // 合成参数沿用品牌配置里持久化的那组（管理员在「iPhone 桌面图标」里调过的）。
    const touchParams = brandingConfig.value.apple_touch_icon_params
    const appleTouchBlob = await buildAppleTouchIconBlob(uploadFile, touchParams)
    if (appleTouchBlob) {
      form.append('apple_touch_icon', new File([appleTouchBlob], 'apple-touch-icon.png', { type: 'image/png' }))
      form.append('apple_touch_scale', String(touchParams.scale))
      form.append('apple_touch_background', touchParams.background)
      form.append('apple_touch_color1', touchParams.color1)
      form.append('apple_touch_color2', touchParams.color2)
      form.append('apple_touch_gradient', String(touchParams.gradient))
    }
    const res = await axios.post('/api/portal/system/branding/icon', form)
    brandingConfig.value.icon_url = res.data.icon_url
    // 注意：POST /branding/icon 仅保存图标文件并返回 URL，不会把 icon_url 写库；
    // 需保留 brandingSavedSnapshot.icon_url 为旧值，让吸底保存栏提示用户点「保存品牌配置」落库。
    focusBrandingPreview('logo')
    if (res.data.apple_touch_icon_url !== undefined) {
      brandingConfig.value.apple_touch_icon_url = res.data.apple_touch_icon_url ?? null
    }
    if (res.data.apple_touch_icon_params) {
      brandingConfig.value.apple_touch_icon_params = res.data.apple_touch_icon_params
    }
    if (appleTouchBlob) {
      showToast('图标上传成功（iPhone 桌面图标需重新添加到主屏幕才会更新）', 'success')
    } else {
      showToast('图标上传成功，但桌面图标合成失败，iPhone 桌面将沿用默认图标', 'warning')
    }
  } catch (err: any) {
    showToast(err.response?.data?.detail || '上传失败', 'error')
  } finally {
    brandingIconUploading.value = false
  }
}

const isCustomBrandingIcon = computed(() => {
  const url = (brandingConfig.value.icon_url || '').trim()
  return !!url && !url.startsWith(DEFAULT_BRANDING_ICON)
})

const showResetIconConfirm = ref(false)

const resetBrandingIcon = () => {
  showResetIconConfirm.value = true
}

const executeResetBrandingIcon = async () => {
  showResetIconConfirm.value = false
  brandingIconResetting.value = true
  try {
    const res = await axios.post('/api/portal/system/branding/icon/reset')
    brandingConfig.value.icon_url = res.data?.icon_url || DEFAULT_BRANDING_ICON
    brandingSavedSnapshot.value.icon_url = brandingConfig.value.icon_url
    focusBrandingPreview('logo')
    brandingConfig.value.apple_touch_icon_url = res.data?.apple_touch_icon_url ?? null
    if (res.data?.apple_touch_icon_params) {
      brandingConfig.value.apple_touch_icon_params = res.data.apple_touch_icon_params
    }
    const { loadBranding } = await import('@/composables/useBranding')
    await loadBranding(true)
    showToast('已还原为默认图标', 'success')
  } catch (err: any) {
    showToast(err.response?.data?.detail || '还原失败', 'error')
  } finally {
    brandingIconResetting.value = false
  }
}

const onAppleTouchIconSaved = (payload: {
  apple_touch_icon_url: string | null
  apple_touch_icon_params: AppleTouchIconParams
}) => {
  brandingConfig.value.apple_touch_icon_url = payload.apple_touch_icon_url
  brandingConfig.value.apple_touch_icon_params = {
    ...DEFAULT_APPLE_TOUCH_PARAMS,
    ...payload.apple_touch_icon_params,
  }
}

const onBrandingIconSelected = (e: Event) => {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return

  // 如果是 SVG，不需要裁剪，直接上传
  if (file.type === 'image/svg+xml') {
    uploadBrandingIconDirectly(file)
    return
  }

  // 验证是否是支持的图片类型
  const supported = ['image/png', 'image/jpeg', 'image/jpg', 'image/webp']
  if (!supported.includes(file.type)) {
    showToast('仅支持 PNG、JPEG、WebP、SVG 图片', 'error')
    return
  }

  cropperImageFile.value = file
  cropperImageType.value = file.type

  // 读取为 DataURL
  const reader = new FileReader()
  reader.onload = (event) => {
    cropperImageSrc.value = event.target?.result as string
    
    // 获取图片的自然宽高以计算自适应大小
    const img = new Image()
    img.src = cropperImageSrc.value
    img.onload = () => {
      const cropSize = 240
      const ratio = Math.max(cropSize / img.naturalWidth, cropSize / img.naturalHeight)
      cropperInitWidth.value = img.naturalWidth * ratio
      cropperInitHeight.value = img.naturalHeight * ratio
      
      cropperZoom.value = 1
      cropperOffset.value = { x: 0, y: 0 }
      showCropper.value = true
    }
  }
  reader.readAsDataURL(file)
}

const handleCropperConfirm = () => {
  const img = new Image()
  img.src = cropperImageSrc.value
  img.onload = () => {
    const canvas = document.createElement('canvas')
    canvas.width = 256
    canvas.height = 256
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const cropSize = 240
    const scaleFactor = 256 / cropSize

    // 如果是 jpeg，填充白色底；如果是 png/webp，保持透明
    if (cropperImageType.value === 'image/jpeg' || cropperImageType.value === 'image/jpg') {
      ctx.fillStyle = '#ffffff'
      ctx.fillRect(0, 0, 256, 256)
    }

    const initW = cropperInitWidth.value
    const initH = cropperInitHeight.value
    const drawW = initW * cropperZoom.value
    const drawH = initH * cropperZoom.value

    const x = (cropSize - initW) / 2 + cropperOffset.value.x
    const y = (cropSize - initH) / 2 + cropperOffset.value.y

    const drawX = x - (drawW - initW) / 2
    const drawY = y - (drawH - initH) / 2

    ctx.drawImage(
      img,
      drawX * scaleFactor,
      drawY * scaleFactor,
      drawW * scaleFactor,
      drawH * scaleFactor
    )

    canvas.toBlob((blob) => {
      if (blob) {
        const ext = cropperImageType.value === 'image/webp' ? 'webp' : 'png'
        uploadBrandingIconDirectly(blob, `icon.${ext}`)
      }
      showCropper.value = false
    }, cropperImageType.value, 0.9)
  }
}

const fetchConfigs = async () => {
  configLoading.value = true
  try {
    const res = await axios.get('/api/portal/system/configs')
    configGroups.value = res.data
    originalConfigs.value = {}
    legacyLayoutNormalizedOnLoad.value = false
    for (const cat in res.data) {
        const groupItems: ConfigItem[] = res.data[cat] || []
        // 归一规则集中在 utils/promptLayout.ts（与后端 resolve_prompt_layout_config 同口径，
        // 由 prompt_layout_probe.cjs 真跑验证）：legacy 已下线，历史 legacy/空/非法值一律
        // 按 enabled + 100% 展示；只有显式 enabled 才保留灰度（含 0% 紧急刹车）。
        const rawModeItem = groupItems.find((x: ConfigItem) => x.key === PROMPT_LAYOUT_MODE_KEY)
        const rawRolloutItem = groupItems.find((x: ConfigItem) => x.key === PROMPT_LAYOUT_ROLLOUT_KEY)
        const normalizedLayout = rawModeItem
          ? normalizePromptLayoutConfig(rawModeItem.value, rawRolloutItem?.value)
          : null
        if (normalizedLayout?.legacyNormalized) {
          // 库里仍是已下线的 mode：保存时必须把 mode 一起落库，否则「拉 0% 刹车」会被下一次归一顶回 100%
          legacyLayoutNormalizedOnLoad.value = true
        }
        groupItems.forEach((item: ConfigItem) => {
            if (item.key === PROMPT_LAYOUT_MODE_KEY && normalizedLayout) {
              item.value = normalizedLayout.mode
            }
            if (item.key === PROMPT_LAYOUT_ROLLOUT_KEY && normalizedLayout) {
              item.value = normalizedLayout.rollout
            }
            if (item.key === 'agent_max_toolcall_timeout') {
              item.value = String(getAgentToolcallTimeoutValue(item))
            }
            if (item.key === 'agent_tool_loop_global_limit') {
              item.value = String(getAgentToolLoopGlobalLimitValue(item))
            }
            if (item.key === 'llm_request_read_timeout') {
              item.value = String(getLlmReadTimeoutValue(item))
            }
            if (item.key === 'agent_chat_producer_hard_timeout_seconds') {
              item.value = String(getProducerHardTimeoutValue(item))
            }
            if (DELEGATION_LIMIT_RANGES[item.key]) {
              // 库里可能是空值/历史非法值：显示前先收敛到合法范围，避免 −/+ 按钮从 NaN 起步
              item.value = String(getDelegationLimitValue(item))
            }
            originalConfigs.value[item.key] = item.value
            if (item.key === 'third_party_user_sync_config' && !item.description) {
              item.description = '第三方用户同步配置（数据源、表、字段映射、定时周期）'
            }
            if (item.key === 'sandbox_idle_time') {
              // 库里的描述只说「超过该时长自动关闭」，没提被会话引用时阈值会放宽，导致管理员在
              // 沙箱实例面板看到「60 分钟后空闲回收」而配置写 15，误以为配置没生效。这里补上口径。
              item.description = `${item.description || ''} 注意：仍被会话持有引用（进程受管）的沙箱，空闲阈值按 2 倍放宽（如设 30 分钟则实际约 60 分钟回收），引用释放后回到该值；沙箱实例面板会标出当前生效的倍数。`.trim()
            }
        })
    }
    // 兼容未执行 embed_source 迁移 SQL 的老环境：内存补一条隐藏配置项，
    // 让「来源切换」天然融入未保存检测、审阅抽屉、保存与放弃修改链路。
    if (!Object.values(configGroups.value).flat().some((it) => it.key === EMBED_SOURCE_CONFIG_KEY)) {
      const agentList = configGroups.value.agent || (configGroups.value.agent = [])
      agentList.push({
        key: EMBED_SOURCE_CONFIG_KEY,
        value: '',
        description: '全局 Embedding 配置来源（registry=模型管理，manual=手动填写）',
        is_secret: false,
      })
      originalConfigs.value[EMBED_SOURCE_CONFIG_KEY] = ''
    }
    embedSourceTouched.value = false
    globalEmbedTestResult.value = null
    syncEmbedSourceFromLoaded()
  } catch (e: any) {
    showToast('获取系统配置失败', 'error')
  } finally {
    configLoading.value = false
  }
}

/**
 * 尺寸写法归一。
 *
 * 后端把尺寸归一成「宽x高」再跟白名单比字符串，而白名单本身是按原样存的。
 * 管理员若把某一档写成 1024*1024 / 1024X1024，工具侧归一后是 1024x1024，
 * 两边就永远对不上，表现为「白名单里有这个尺寸，却报不在允许范围内」。
 */
const normalizeImageSizeText = (text: string) =>
  text
    .split(',')
    .map((x) => x.trim().replace(/[*×X]/g, 'x'))
    .filter(Boolean)
    .join(',')

const normalizeImageSizeItems = () => {
  for (const item of configGroups.value['image'] || []) {
    if (item.key === 'image_allowed_sizes' || item.key === 'image_default_size') {
      item.value = normalizeImageSizeText(String(item.value || ''))
    }
  }
}

/**
 * 保存前收敛布局配置：
 * - 灰度输入框被清空或输入非数字时回落到保存前原值（而非静默写成 0% 关掉新布局），
 *   小数/越界则四舍五入并 clamp 到 0–100；
 * - 布局模式复用 utils/promptLayout.ts 单一事实源归一。
 */
const normalizePromptLayoutItems = () => {
  for (const cat in configGroups.value) {
    const items = configGroups.value[cat]
    if (!items) continue
    items.forEach((item: ConfigItem) => {
      if (item.key === PROMPT_LAYOUT_ROLLOUT_KEY) {
        item.value = normalizeRolloutPercentForSave(item.value, originalConfigs.value[item.key])
      }
      if (item.key === PROMPT_LAYOUT_MODE_KEY) {
        item.value = normalizeLayoutMode(item.value)
      }
    })
  }
}

const saveConfigs = async () => {
  saving.value = true
  try {
    normalizeImageSizeItems()
    normalizePromptLayoutItems()
    const changedConfigKeys = Object.values(configGroups.value)
      .flat()
      .filter((item) => item.value !== originalConfigs.value[item.key])
      .map((item) => item.key)
    const hasEmbedSourceRelatedChange = changedConfigKeys.some(
      (key) => key === EMBED_SOURCE_CONFIG_KEY || EMBED_MANUAL_ONLY_KEYS.has(key),
    ) || embedSourceTouched.value
    if (hasEmbedSourceRelatedChange) {
      if (legacyEmbedConnectionEdited.value) {
        showToast('当前 Embedding 是存量兼容配置。请先点击「从模型管理选择」或「手动填写」确认来源，再保存连接参数', 'warning')
        saving.value = false
        return
      }
      if (embedSource.value === 'registry' && embeddingModelsLoadError.value) {
        showToast('Embedding 模型列表加载失败，无法确认所选模型。请先重试加载模型列表', 'warning')
        saving.value = false
        return
      }
      if (embedSource.value === 'registry') {
        const model = selectedEmbedModel.value
        if (!model) {
          showToast('请先在模型管理中选择一个 Embedding 模型，或切换为「手动填写」', 'warning')
          saving.value = false
          return
        }
        const auth = describeEmbedModelAuth(model, { strict: true })
        if (auth.blocked) {
          showToast(`所选模型「${model.name}」鉴权不可用（${auth.label}），请先到模型管理补充或改用手动填写`, 'warning')
          saving.value = false
          return
        }
        // 兜底同步：确认切入严格 registry（含存量空 embed_model_name 按 bge-m3 推导命中的场景）
        // 保存时必须把所选模型的 model_id / api_base_url 落库并清空旧手填密钥，避免运行时报未选择模型。
        if (
          shouldPersistEmbedSourceOnSave({
            storedSource: originalConfigs.value[EMBED_SOURCE_CONFIG_KEY],
            embedSourceTouched: embedSourceTouched.value,
            changedKeys: changedConfigKeys,
          })
          || normalizeStoredEmbedSource(findConfigItemByKey(EMBED_SOURCE_CONFIG_KEY)?.value) === 'registry'
        ) {
          applyEmbedRegistryModelToConfig(model)
        }
      }
      // 仅当用户显式切换了来源或修改了连接三要素（URL/Key/模型名）时，才把原本为空的
      // embed_source 固化落库；仅改 embed_dimensions 不动 embed_source，避免破坏存量环境
      // 对 llm_base_url/llm_api_key 的回退语义。
      const sourceItem = findConfigItemByKey(EMBED_SOURCE_CONFIG_KEY)
      if (
        sourceItem
        && shouldPersistEmbedSourceOnSave({
          storedSource: originalConfigs.value[EMBED_SOURCE_CONFIG_KEY],
          embedSourceTouched: embedSourceTouched.value,
          changedKeys: changedConfigKeys,
        })
      ) {
        sourceItem.value = embedSource.value
      }
    }
    const updates: ConfigItem[] = []
    for (const cat in configGroups.value) {
      const items = configGroups.value[cat]
      if (items) {
          items.forEach(item => {
              if (item.value !== originalConfigs.value[item.key]) {
                  updates.push(item)
              }
          })
      }
    }
    if (updates.length === 0) {
        showToast('没有检测到配置变更', 'info')
        saving.value = false
        return
    }
    const autoSyncedLayoutKeys: string[] = []
    const missingLegacySyncKeys = collectLegacyLayoutSyncKeys(
      updates.map((x) => x.key),
      legacyLayoutNormalizedOnLoad.value,
    )
    if (missingLegacySyncKeys.length > 0) {
      // 跨分组找，不要硬编码 'agent'：老库 legacy+0 归一成 enabled+100% 后，无论管理员
      // 只改 rollout（如拉 0% 紧急刹车）还是只改 mode（如切 observe），都必须成对补推
      // 另一项归一值落库，防止残留旧值在下次刷新或切换时静默关掉新布局。
      const allItems = Object.values(configGroups.value).flat()
      for (const syncKey of missingLegacySyncKeys) {
        const targetItem = allItems.find((x: ConfigItem) => x.key === syncKey)
        if (targetItem) {
          updates.push(targetItem)
          autoSyncedLayoutKeys.push(syncKey)
        }
      }
    }
    const { data } = await axios.put('/api/portal/system/configs', { updates })
    // 后端会跳过一部分更新（典型是密钥框里回显的脱敏串原样提交回来——写进去会把
    // 真实密钥覆盖成 "abc****wxyz"，所以服务层保留了旧值）。只报「成功」的话，
    // 管理员以为密钥换掉了，之后所有调用都 401，却找不到原因。
    const skipped: { key: string; reason: string }[] = Array.isArray(data?.skipped)
      ? data.skipped
      : []
    const reallySaved = Array.isArray(data?.updated)
      ? data.updated.length
      : Math.max(0, updates.length - skipped.length)
    const legacyLayoutPairKeys = new Set([PROMPT_LAYOUT_MODE_KEY, PROMPT_LAYOUT_ROLLOUT_KEY])
    const onlyLegacyPairSkipped =
      autoSyncedLayoutKeys.length > 0 &&
      skipped.length > 0 &&
      skipped.every((x) => legacyLayoutPairKeys.has(x.key))
    if (skipped.length && !onlyLegacyPairSkipped) {
      const names = skipped.map((x) => x.key).join('、')
      showToast(
        `已更新 ${reallySaved} 项；${names} 未改动（${skipped[0]?.reason || '值没有变化'}）`,
        'warning'
      )
    } else if (onlyLegacyPairSkipped) {
      // 老库 legacy 归一成对落库时，其中一项可能恰好与库里原值相同（如 legacy+20 显式保存 20%
      // 或 legacy+100 切换模式补推 100%），后端按无变化跳过属于预期，避免弹出误导性警告。
      showToast(
        `已保存提示词布局配置（已同步落库 ${autoSyncedLayoutKeys.join('、')}，当前策略与灰度比例已生效）`,
        'success'
      )
    } else if (autoSyncedLayoutKeys.length > 0) {
      // 自动补推了成对布局配置，后端 updated 会多一项：说明白是哪一项，避免「只改 1 项却提示 2 项」
      showToast(
        `成功更新 ${reallySaved} 项配置（已同步写入 ${autoSyncedLayoutKeys.join('、')}）`,
        'success'
      )
    } else {
      showToast(`成功更新 ${reallySaved} 项配置`, 'success')
    }
    await fetchConfigs()
    await fetchOAuth2Meta()
  } catch (e: any) {
     showToast(`保存失败: ${e.response?.data?.detail || e.message}`, 'error')
  } finally {
    saving.value = false
  }
}

// 检测未保存的配置修改
const changedConfigsList = computed(() => {
  const list: { key: string; label?: string; oldValue: any; newValue: any }[] = []
  for (const cat in configGroups.value) {
    const items = configGroups.value[cat]
    if (items) {
      items.forEach(item => {
        if (originalConfigs.value && item.value !== originalConfigs.value[item.key]) {
          list.push({
            key: item.key,
            label: item.description || item.key,
            oldValue: originalConfigs.value[item.key],
            newValue: item.value
          })
        }
      })
    }
  }
  return list
})

const hasUnsavedConfigChanges = computed(() => changedConfigsList.value.length > 0)
const unsavedConfigCount = computed(() => changedConfigsList.value.length)

// ── 审阅改动抽屉 ────────────────────────────────────────────────────────────
//
// 保存前把改动摊开：原值 → 新值 + 影响面。不改保存时序：⌘S / 吸底条「保存变更」仍然是
// 直接保存（后台脚本与肌肉记忆都依赖它），审阅是「保存前想看一眼」时的可选入口。
const reviewDrawerOpen = ref(false)
const contextGuideModalOpen = ref(false)

/** 上下文管理可视化说明所需的当前表单态（纯只读透传，不触发任何网络请求） */
const contextGuideValues = computed<Record<string, string | undefined>>(() => {
  const out: Record<string, string | undefined> = {}
  for (const key of CONTEXT_GUIDE_PARAM_KEYS) {
    const item = configIndex.value.byKey.get(key)
    if (item !== undefined) out[key] = item.value
  }
  return out
})

const contextGuideOriginalValues = computed<Record<string, string | undefined>>(() => {
  const out: Record<string, string | undefined> = {}
  for (const key of CONTEXT_GUIDE_PARAM_KEYS) {
    if (originalConfigs.value && key in originalConfigs.value) {
      out[key] = originalConfigs.value[key]
    }
  }
  return out
})

const contextGuideLoadedKeys = computed<string[]>(() =>
  CONTEXT_GUIDE_PARAM_KEYS.filter((key) => configIndex.value.byKey.has(key)),
)

const handleLocateContextGuideKey = (key: string) => {
  contextGuideModalOpen.value = false
  const item = configIndex.value.byKey.get(key)
  if (!item) {
    showToast(`参数「${configItemTitle(key)}」在当前环境尚未加载，请先确认已执行对应数据库迁移`, 'info')
    return
  }
  locateConfigKey(key, 'agent_context')
}

/** 把某个键的当前/原值渲染成人话（布尔说开关、密钥只说是否填写） */
const configValueLabel = (item: ConfigItem, value: unknown) => {
  const raw = String(value ?? '')
  if (item.key === EMBED_SOURCE_CONFIG_KEY) {
    if (raw === 'registry') return '从模型管理选择'
    if (raw === 'manual') return '手动填写'
    return '自动兼容（未指定）'
  }
  if (item.is_secret) return raw ? '（已保存，不回显明文）' : '（空）'
  if (raw === 'true' || raw === 'false') return raw === 'true' ? '开启' : '关闭'
  // 0/1 语义在参数页里既可能是开关也可能是枚举，只有真布尔键才按开/关读
  if ((raw === '1' || raw === '0') && isZeroOneBoolean(item)) return raw === '1' ? '开启' : '关闭'

  if (raw === '') return '（空）'
  return raw
}

interface ConfigReviewRowModel {
  key: string
  title: string
  before: string
  after: string
  impact?: string
}

interface ConfigReviewGroupModel {
  title: string
  rows: ConfigReviewRowModel[]
}

const configReviewGroups = computed<ConfigReviewGroupModel[]>(() => {
  const groups: ConfigReviewGroupModel[] = []
  const byCat = new Map<string, ConfigReviewGroupModel>()
  for (const cat in configGroups.value) {
    for (const item of (configGroups.value[cat] || [])) {
      if (!originalConfigs.value || item.value === originalConfigs.value[item.key]) continue
      // 按「实际归属」分组：否则改一个归位到登录选项的键，抽屉里却把它列在常规设置下
      const displayCat = displayCatOf(item.key) || cat
      let bucket = byCat.get(displayCat)
      if (!bucket) {
        bucket = { title: getCategoryLabel(displayCat), rows: [] }
        byCat.set(displayCat, bucket)
        groups.push(bucket)
      }
      const impact = configImpactLabelOf(item)
      bucket.rows.push({
        key: item.key,
        title: configTitleOf(item),
        before: configValueLabel(item, originalConfigs.value[item.key]),
        after: configValueLabel(item, item.value),
        ...(impact ? { impact } : {}),
      })
    }
  }
  return groups
})

/** 抽屉里逐项撤销：复用单项回原值，撤销完还留在抽屉里继续看 */
const revertConfigFromReview = (key: string) => {
  const item = Object.values(configGroups.value).flat().find((it) => it.key === key)
  if (!item) return
  resetSingleConfigItem(key)
  if (!changedConfigsList.value.length) reviewDrawerOpen.value = false
}

const openConfigReview = () => {
  if (!hasUnsavedConfigChanges.value) {
    showToast('没有检测到配置变更', 'info')
    return
  }
  reviewDrawerOpen.value = true
}

// 改动被清空（保存成功 / 全部撤销 / ⌘S）时收起抽屉：留着只会显示「没有未保存的改动」
watch(hasUnsavedConfigChanges, (hasChanges) => {
  if (!hasChanges) reviewDrawerOpen.value = false
})

/** 抽屉里的「确认保存」：走原来的保存链路；保存失败（还有未保存项）时留在抽屉里 */
const saveConfigsFromReview = async () => {
  await saveConfigs()
  if (!hasUnsavedConfigChanges.value) reviewDrawerOpen.value = false
}


const resetUnsavedConfigs = () => {
  for (const cat in configGroups.value) {
    const items = configGroups.value[cat]
    if (items) {
      items.forEach(item => {
        if (originalConfigs.value && item.key in originalConfigs.value) {
          item.value = originalConfigs.value[item.key] ?? ''
        }
      })
    }
  }
  embedSourceTouched.value = false
  globalEmbedTestResult.value = null
  syncEmbedSourceFromLoaded()
  showToast('已放弃未保存的配置修改', 'info')
}

const handleGlobalKeydown = (e: KeyboardEvent) => {
  // 只读「上下文管理可视化说明」弹层打开期间，不让底层 ⌘S / ⌘K / / 穿透触发保存或搜索
  if (contextGuideModalOpen.value) return
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
    if (activeTab.value === 'configs' && canSave) {
      e.preventDefault()
      saveConfigs()
    }
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    if (activeTab.value === 'configs') {
      e.preventDefault()
      focusConfigSearch()
    }
  }
  // 参数搜索聚焦：输入框内 / 或独立按键 '/'（在非输入控件时触发）
  if (e.key === '/' && activeTab.value === 'configs') {
    const tag = (e.target as HTMLElement | null)?.tagName
    if (tag !== 'INPUT' && tag !== 'TEXTAREA' && tag !== 'SELECT') {
      e.preventDefault()
      focusConfigSearch()
    }
  }
}

const toggleSecret = (key: string) => {
  showSecrets.value[key] = !showSecrets.value[key]
}

// --- 邮件群发的发送节奏（两个整数参数）---
// 通用文本框会让人填出「300jlj」「2k」这类值：后端校验会拦下来，但报错在保存时
// 才出现，且管理员看不出哪里不对。这两个键在界面上只收整数，范围与后端
// config_service.validate_config_update 同口径（0-60000 毫秒 / 0-5 次）。
//
// 用显式表而不是 `key === interval ? ... : retries` 的三元：早先那个 else 兜底
// 会把**任何**其他 key 都当成 retries（0-5），哪天有人把第三个键加进模板的
// 分支里，毫秒参数就会被悄悄卡成 0-5。做成表之后，表里没有的 key 一律不按
// 整数渲染（模板直接判 `broadcastNumberSpec(item.key)`）。
interface BroadcastNumberSpec {
  min: number
  max: number
  fallback: string
  unit: string
  hint: string
}

const BROADCAST_NUMBER_SPECS: Record<string, BroadcastNumberSpec> = {
  email_broadcast_interval_ms: { min: 0, max: 60000, fallback: '300', unit: '毫秒', hint: '0 表示不等待' },
  email_broadcast_max_retries: { min: 0, max: 5, fallback: '2', unit: '次', hint: '0 表示不重试' },
}

const broadcastNumberSpec = (key: string): BroadcastNumberSpec | null =>
  BROADCAST_NUMBER_SPECS[key] ?? null

const onBroadcastNumberInput = (item: { value: string }, event: Event) => {
  const target = event.target as HTMLInputElement
  const raw = target.value.replace(/\D/g, '')
  item.value = raw
  // 同时回写 target.value：只过滤数据层的话，输入框里会留着「300jlj」，
  // 保存时提交的却是 300 —— 看到的和发出去的不是同一个值
  target.value = raw
}

const onBroadcastNumberBlur = (item: { value: string }, key: string) => {
  const spec = broadcastNumberSpec(key)
  if (!spec) return
  const parsed = parseInt(item.value, 10)
  if (!item.value || !Number.isFinite(parsed)) {
    // 空值**不写**默认值：那会把「点进输入框再点走」变成一次静默改配置
    // （未保存离场会被算进「有未保存变更」）。还原成保存时的原值，没有原值才用默认值。
    item.value = originalConfigs.value[key] ?? spec.fallback
    return
  }
  item.value = String(Math.min(spec.max, Math.max(spec.min, parsed)))
}

// --- 邮件服务测试发送 ---
// 前端只持有脱敏后的 SMTP 密码，无法用「尚未保存的值」发信；
// 后端始终读取已保存的全局邮件配置，因此界面提示用户先保存再测试。
const emailTestSending = ref(false)
const showEmailTestModal = ref(false)
const emailTestTo = ref('')
const emailTestError = ref('')
const emailTestInputRef = ref<HTMLInputElement | null>(null)

// 邮件服务关着的时候，「发送测试邮件」必然失败（后端会直接拒绝），
// 让按钮可点只会换来一条 400 和一次困惑，所以据开关置灰。
//
// 这里可以禁用、而个人中心那个「测试连通性」只提示不禁用，是因为判定依据不同：
// 本页的 email_service_enabled 开关就在同一屏、值确定可读；个人中心是从接口间接
// 判断全局配置，读不到可能只是「没权限」，据它置灰会把本来可用的服务一起锁死。
// 开关值在本文件里统一是字符串 'true' / 'false'（见开关的 @click 赋值）。
const emailServiceEnabled = computed(() => {
  const item = (configGroups.value.email || []).find(x => x.key === 'email_service_enabled')
  return (item?.value ?? 'false') === 'true'
})

// 「发送测试邮件」的置灰必须按**已保存**的开关判断：后端测试接口只读库里的已保存
// 配置（只接受收件人），所以拿内存里的未保存值判断会出现两种错配——
// ① 刚把开关拨到「开」还没保存，按钮就变可点，点下去必然拿到 ok:false「未启用」；
// ② 已保存为启用、再把开关拨回「关」（未保存），按钮被错误置灰。
// 可见性仍用上面的内存值：SMTP 明细必须随开关即时收起/展开。
const emailServiceEnabledSaved = computed(() => {
  const saved = originalConfigs.value['email_service_enabled']
  if (saved === undefined) return emailServiceEnabled.value
  return String(saved).trim() === 'true'
})

// 与后端 AuthService 同口径的宽松校验：只挡明显笔误，不做过度限制
const EMAIL_TEST_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

const openEmailTestModal = () => {
  // 双保险：按钮已置灰，但禁用状态不该是唯一防线。
  // 用「已保存」的开关判断——后端只按库里已保存的配置发信。
  if (!emailServiceEnabledSaved.value) return
  // 有的话预填管理员自己的邮箱：测试发送绝大多数时候就是发给自己；
  // 拿不到就留空，此时后端会发给发件人地址自测（与旧行为一致）。
  emailTestTo.value = String(userInfo.value?.email || '').trim()
  emailTestError.value = ''
  showEmailTestModal.value = true
  nextTick(() => emailTestInputRef.value?.focus())
}

const closeEmailTestModal = () => {
  if (emailTestSending.value) return   // 发送中不允许关闭，避免请求回来时状态已经没了
  showEmailTestModal.value = false
}

const submitEmailTest = async () => {
  const to = emailTestTo.value.trim()
  // 留空是允许的（后端回落到发件人地址）；填了就必须像邮箱，先在前端拦掉笔误，
  // 不然要等一次往返才看到一个格式错误。
  if (to && !EMAIL_TEST_RE.test(to)) {
    emailTestError.value = '邮箱格式不正确'
    return
  }
  emailTestError.value = ''
  emailTestSending.value = true
  try {
    const { data } = await axios.post('/api/portal/system/configs/email/test', { to })
    showToast(data.message, data.ok ? 'success' : 'error')
    // 成功才关窗；失败保持打开，地址可以就地改完重试
    if (data.ok) showEmailTestModal.value = false
  } catch (e: any) {
    showToast(`测试失败: ${e.response?.data?.detail || e.message}`, 'error')
  } finally {
    emailTestSending.value = false
  }
}

// ── 图像生成分组：模型列表弹窗与分辨率选择 ────────────────────────────────
//
// 「从列表选择」由后端代理 GET {API 地址}/models：密钥只该留在后端，浏览器
// 直连第三方网关还会被跨域拦下。允许未保存的地址/密钥直接试，省掉
// 「先存一遍再回来看列表」这一轮。
const showImageModelModal = ref(false)
const imageModelLoading = ref(false)
const imageModelError = ref('')
/**
 * 「连上了，但网关没返回任何模型」单独一支状态。
 *
 * 塞进 imageModelError 会被渲染成红色的「列表拉取失败 · 常见原因：密钥无效」——
 * 明明 200 连上了，却把人往排查密钥的方向带。这不是错误，只是这家网关不给列表。
 */
const imageModelEmptyHint = ref('')
const imageModelList = ref<string[]>([])
const imageModelSearch = ref('')
const imageModelFilter = ref<'all' | 'image' | 'other'>('all')
const imageModelSelected = ref('')
const imageModelEndpoint = ref('')

/**
 * 按 id 猜用途：`/models` 只回 id，没有类型字段，只能靠命名习惯分。
 *
 * 这份名单现在**决定能不能点选**（非图像模型置灰），所以宁可多认：漏认一个真的出图模型，
 * 用户就只能手填；多认一个文本模型，代价只是它出现在列表里但点了也出不了图（下面那句
 * 「地形/命名认不出就手填」的引导兜着）。
 */
const IMAGE_MODEL_ID_RE =
  /image|flux|diffusion|dall-?e|imagen|kolors|seedream|cogview|wanx|wan2|midjourney|mj[-_]|pixart|playground|ideogram|recraft|nano-?banana|t2i|text2image|janus|sd[-_]?[0-9x]/i
const isImageModelId = (id: string) => IMAGE_MODEL_ID_RE.test(id)

const imageModelCandidates = computed(() => {
  const q = imageModelSearch.value.trim().toLowerCase()
  return imageModelList.value
    .filter((id) => {
      if (imageModelFilter.value === 'image') return isImageModelId(id)
      if (imageModelFilter.value === 'other') return !isImageModelId(id)
      return true
    })
    .filter((id) => (q ? id.toLowerCase().includes(q) : true))
    .slice()
    .sort((a, b) => {
      // 图像模型排前面：这个弹窗就是为了选它。
      const ai = isImageModelId(a) ? 0 : 1
      const bi = isImageModelId(b) ? 0 : 1
      return ai === bi ? a.localeCompare(b) : ai - bi
    })
})

const imageModelCounts = computed(() => {
  const total = imageModelList.value.length
  const image = imageModelList.value.filter(isImageModelId).length
  return { total, image, other: total - image }
})

const setImageModelFilter = (key: string) => {
  imageModelFilter.value = key === 'image' || key === 'other' ? key : 'all'
}

// ── 图像分组：测试生成（真跑一次，不落库） ──────────────────────────────
//
// 管理员填完地址密钥最想知道的是「到底通不通」，这个答案只有真跑一次才有。
// 测试走的是和工具完全相同的请求路径（后端 preview_image_generation 复用
// request_image_once），所以「测通了」≈「对话里能用」，不会出现测通但调不通。
const IMAGE_TEST_DEFAULT_PROMPT = '一只戴圆框眼镜、正在敲键盘的橘猫，扁平插画风格，纯色背景'
const imageTestPrompt = ref(IMAGE_TEST_DEFAULT_PROMPT)
const imageTestLoading = ref(false)
const imageTestError = ref('')
const imageTestResult = ref<{
  image: string
  mime_type: string
  width: number | null
  height: number | null
  size: string
  model: string
  bytes: number
  elapsed_ms: number
  /** 实际生效的协议：改协议没保存就测试时，这里显示的才是真跑的那一套。 */
  api_format?: string
} | null>(null)

/** 总开关当前是否打开（读输入值，不是已保存值），决定测试面板显不显示。 */
const imageGroupEnabled = computed(() => {
  const item = (configGroups.value['image'] || []).find(
    (x) => x.key === 'image_generation_enabled'
  )
  return (item?.value ?? '0') === '1'
})

const imageGroupValueOf = (key: string) =>
  String((configGroups.value['image'] || []).find((x) => x.key === key)?.value ?? '').trim()

const formatBytes = (bytes: number) => {
  if (!bytes) return '-'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

// ── 图像分组：测试改图（内置样图，验证模型能不能吃图输入） ──────────────
//
// 「测试生成」通过 ≠ 能改图。只支持文生图的模型（例如只有 openai 端点的 kolors）
// 在配置上完全合法，文生图测起来也正常，但改图会全 500。这个差别只有真发一张图
// 过去才看得出来，所以单独一个按钮，用内置样图 + 固定指令。
const imageEditTestLoading = ref(false)
const imageEditTestError = ref('')
const imageEditTestResult = ref<{
  image: string
  mime_type: string
  width: number | null
  height: number | null
  size: string
  model: string
  bytes: number
  elapsed_ms: number
  instruction: string
  /** 实际生效的改图协议：三档都可能，由 image_api_format_edit 决定。 */
  api_format?: string
  /** 模型来源：follow=跟随生图模型，custom=单独指定。 */
  model_source?: 'follow' | 'custom'
} | null>(null)

/** 测试面板当前看的是哪一页：生图 / 改图。两个结果块互斥展示，避免误读成同一张图。 */
const imageTestTab = ref<'gen' | 'edit'>('gen')

/** 白名单字符串 → 数组，供测试接口覆盖用（后端会再归一一次尺寸写法）。 */
const imageAllowedSizesForTest = (): string[] =>
  imageGroupValueOf('image_allowed_sizes')
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean)

/**
 * 把后端/网络错误转成一句人话。
 *
 * 422 的 detail 是数组（FastAPI 校验错误），直接塞进模板会渲染成 [object Object]；
 * 超时和 401 也不该只显示 axios 原文——它们各自有明确的下一步动作。
 */
const describeImageError = (e: any, fallback = '测试失败'): string => {
  const detail = e?.response?.data?.detail
  if (Array.isArray(detail)) {
    const text = detail
      .map((d: any) => (d && typeof d === 'object' ? d.msg : String(d)))
      .filter(Boolean)
      .join('；')
    if (text) return text
  }
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  const message = String(e?.message || '')
  if (e?.code === 'ECONNABORTED' || /timeout/i.test(message)) {
    return '请求超时：网关没在限定时间内返回。可以先把「单次超时」调大再试。'
  }
  const status = e?.response?.status
  if (status === 401 || status === 403) {
    return '登录状态已失效或没有配置权限，请重新登录后再试。'
  }
  return message || fallback
}

const runImageEditTest = async () => {
  // 两个测试各自要真调一次付费接口，并发跑既浪费钱又让结果对不上号
  // （两个面板同时闪结果，用户分不清哪个是哪个）。同一时间只允许一个在跑。
  if (imageTestLoading.value || imageEditTestLoading.value) return
  imageEditTestLoading.value = true
  imageEditTestError.value = ''
  imageEditTestResult.value = null
  try {
    const { data } = await axios.post(
      '/api/portal/system/configs/image-generation/test-edit',
      {
        base_url: imageGroupValueOf('image_api_base_url') || null,
        // 改图模型原样传（空串 = 界面上点了「跟随生图」但还没保存）。不能把空串转成
        // null：那等于「这一项没动」，后端会用库里旧的自定义改图模型去测，界面却显示跟随。
        model: imageGroupValueOf('image_model_edit'),
        // 跟随态要回退到「界面上当前的生图模型」，而不是库里的——否则改完生图模型
        // 没保存就点测试，测的还是旧模型。
        fallback_model: imageGroupValueOf('image_model') || null,
        // 改图协议取它自己那一项：生图的格式管不到改图，这是两个独立配置
        api_format: imageGroupValueOf('image_api_format_edit') || null,
        api_key: isConfigItemModified('image_api_key')
          ? imageGroupValueOf('image_api_key') || null
          : null,
        // 开关与超时也传：否则「打开开关还没保存就点测试」测的是库里关着的那套，
        // 直接报「请先打开开关」，而界面上开关明明是开的。
        enabled: imageGroupEnabled.value,
        timeout_seconds: Number(imageGroupValueOf('image_timeout_seconds')) || null,
      }
    )
    if (data?.ok) {
      imageEditTestResult.value = data
    } else {
      imageEditTestError.value = data?.message || '测试失败'
    }
  } catch (e: any) {
    imageEditTestError.value = describeImageError(e)
  } finally {
    imageEditTestLoading.value = false
  }
}

const runImageTest = async () => {
  const prompt = imageTestPrompt.value.trim()
  if (!prompt) {
    imageTestError.value = '请先填写要生成的画面描述'
    return
  }
  // 与改图测试互斥：两次真实调用并发，钱花了还分不清哪个结果对应哪次点击。
  if (imageTestLoading.value || imageEditTestLoading.value) return
  imageTestLoading.value = true
  imageTestError.value = ''
  imageTestResult.value = null
  try {
    const { data } = await axios.post(
      '/api/portal/system/configs/image-generation/test',
      {
        prompt,
        // 用当前输入值（可能是没保存的新配置）
        size: imageGroupValueOf('image_default_size') || null,
        base_url: imageGroupValueOf('image_api_base_url') || null,
        model: imageGroupValueOf('image_model') || null,
        // 协议同样取当前输入值：改了格式还没保存就点测试，测的必须是新协议
        api_format: imageGroupValueOf('image_api_format') || null,
        // 密钥只在确实改过时才传：没改时后端会回落库里的真实值，
        // 而前端手里只有脱敏串（abc****wxyz），传过去只会 401。
        api_key: isConfigItemModified('image_api_key')
          ? imageGroupValueOf('image_api_key') || null
          : null,
        // 开关/白名单/前缀/超时同样取输入值：这四项决定了后端会不会拒绝、拒绝在哪一步，
        // 用库里旧值测出来的结论和界面上看到的不一致。
        enabled: imageGroupEnabled.value,
        allowed_sizes: imageAllowedSizesForTest(),
        prompt_prefix: imageGroupValueOf('image_prompt_prefix'),
        timeout_seconds: Number(imageGroupValueOf('image_timeout_seconds')) || null,
      }
    )
    if (data?.ok) {
      imageTestResult.value = data
    } else {
      imageTestError.value = data?.message || '测试失败'
    }
  } catch (e: any) {
    imageTestError.value = describeImageError(e)
  } finally {
    imageTestLoading.value = false
  }
}

/**
 * 密钥框聚焦即全选。
 *
 * 框里回显的是脱敏值（abc****wxyz）。用户想换密钥时若光标落在末尾直接打字，
 * 会拼成「abc****wxyz新密钥」这种既不是旧值也不是新值的串，保存下去看着成功、
 * 实际 401。全选之后直接输入就是替换。
 */
const focusSecretInput = (key: string, event: FocusEvent) => {
  if (key !== 'image_api_key') return
  const input = event.target as HTMLInputElement | null
  input?.select()
}

/** 中文/日文输入法组字时按回车是在确认候选词，不该顺手发一次付费请求。 */
const onImageTestEnter = (event: KeyboardEvent) => {
  if (event.isComposing) return
  void runImageTest()
}

/** 模型弹窗这次要写回哪个配置项：生图模型或改图模型。 */
const imageModelTargetKey = ref<'image_model' | 'image_model_edit'>('image_model')

const imageModelField = (key: string = imageModelTargetKey.value) =>
  (configGroups.value['image'] || []).find((x) => x.key === key)

/** 改图模型的占位文案：把当前跟随的生图模型写出来，比一句「留空即跟随」有用。 */
const imageEditModelPlaceholder = computed(() => {
  const gen = imageGroupValueOf('image_model')
  return gen ? `留空即跟随生图模型：${gen}` : '留空即跟随生图模型'
})

const openImageModelModal = (targetKey: 'image_model' | 'image_model_edit' = 'image_model') => {
  imageModelTargetKey.value = targetKey
  imageModelSelected.value = imageModelField(targetKey)?.value?.trim() || ''
  imageModelSearch.value = ''
  imageModelFilter.value = 'all'
  showImageModelModal.value = true
  void loadImageModels()
}

/** 清空改图模型 = 跟随生图模型（后端 resolve_edit_model 按同一语义回退）。 */
const followGenerationModel = (item: ConfigItem) => {
  item.value = ''
}

const closeImageModelModal = () => {
  showImageModelModal.value = false
}

const loadImageModels = async () => {
  imageModelLoading.value = true
  imageModelError.value = ''
  imageModelEmptyHint.value = ''
  imageModelList.value = []
  try {
    const group = configGroups.value['image'] || []
    const pick = (key: string) => (group.find((x) => x.key === key)?.value || '').trim()
    const { data } = await axios.post('/api/portal/system/configs/image-models', {
      base_url: pick('image_api_base_url') || null,
      // 改过密钥就用输入框里的新值：原来这里硬编码 null，等于「新密钥必须先保存
      // 才能验证」，而没验证过就保存一个坏密钥，模型列表页面对的就是 401。
      // 后端认得出脱敏串（含 ****）并回落到库里的真实密钥，不用前端判断。
      api_key: isConfigItemModified('image_api_key')
        ? pick('image_api_key') || null
        : null,
    })
    if (data?.ok) {
      imageModelList.value = Array.isArray(data.models) ? data.models : []
      imageModelEndpoint.value = data.endpoint || ''
      if (!imageModelList.value.length) {
        imageModelEmptyHint.value = '接口连上了（HTTP 200），但这个地址没有返回任何模型。可直接手填模型 id。'
      }
    } else {
      imageModelError.value = data?.message || '拉取模型列表失败'
    }
  } catch (e: any) {
    imageModelError.value = e.response?.data?.detail || e.message || '网络错误'
  } finally {
    imageModelLoading.value = false
  }
}

const applyImageModel = () => {
  const target = imageModelSelected.value.trim()
  if (!target) return
  const field = imageModelField()
  if (field) field.value = target
  showImageModelModal.value = false
  // 列表里非图像模型已经点不了，能走到这里的只有两条路：手填，或打开弹窗前就是旧值。
  // 两者都只提示不拦截——手填本来就是「名字认不出的出图模型」的唯一出路。
  if (!isImageModelId(target)) {
    // 改图模型要用「测试改图」验证，指向「测试生成」等于让人排错排到另一条链路上。
    const probe = imageModelTargetKey.value === 'image_model_edit' ? '测试改图' : '测试生成'
    showToast(`已填入「${target}」：它的名字不像图像模型，请用「${probe}」确认能出图`, 'warning')
  }
}

/** 分辨率白名单的候选：配置里已有的 + 常用尺寸，合成可点选的胶囊。 */
// ── 图像分组：接口格式下拉 ──────────────────────────────────
//
/** 协议选项的统一形状：两个下拉（生图 / 改图）共用同一套渲染逻辑。 */
type ImageFormatOption = {
  value: string
  title: string
  badge?: string
  path: string
  note: string
}

// 两种协议是网关对不同上游暴露的不同入口，同一个模型未必都支持，所以必须让管理员
// 显式声明。选项同时给出「格式名 + 请求路径 + 行为差异」——只写名字判断不出来。
const IMAGE_FORMAT_OPTIONS: ImageFormatOption[] = [
  {
    value: 'openai_images',
    title: '原生 OpenAI 图像格式',
    badge: '推荐',
    path: 'POST {API 地址}/images/generations',
    note: '生图专用接口：size 真实生效并回显 · 支持 n 一次出多张 · 参数写错会明确报错',
  },
  {
    value: 'openai_chat',
    title: 'OpenAI 聊天格式',
    badge: '',
    path: 'POST {API 地址}/chat/completions',
    note: '兼容性最广、模型 id 宽松匹配 · 一次只能一张 · 尺寸格式不对会被静默忽略',
  },
]

/**
 * 改图协议的三档选项。
 *
 * 与生图协议分开维护：改图是「把图交给上游」的方式，生图是「从零画一条 prompt」，
 * 两者可用的端点集合并不相同（改图还要额外考虑能不能接收图片输入）。三档都按各自
 * 接口规范实现，界面只描述「打哪条端点、怎么传图」，不替管理员判断网关支不支持——
 * 那是「测试改图」用真实调用回答的问题。
 */
const IMAGE_EDIT_FORMAT_OPTIONS: ImageFormatOption[] = [
  {
    value: 'openai_chat',
    title: 'OpenAI 聊天格式（图片塞 messages）',
    badge: '默认',
    path: 'POST {API 地址}/chat/completions',
    note: '图片转 base64 放进 messages[].content[].image_url · 兼容性最广、一次出一张',
  },
  {
    value: 'openai_images_edits',
    title: 'OpenAI 原生图像格式（multipart 上传）',
    badge: '',
    path: 'POST {API 地址}/images/edits',
    note: 'image 以文件上传 + prompt + model + n + size，按 OpenAI 官方编辑端点规范编码',
  },
  {
    value: 'qwen_images_edits',
    title: '通义千问格式（input.messages）',
    badge: '',
    path: 'POST {API 地址}/images/edits',
    note: 'JSON {model, input:{messages:[{role,content:[{image},{text}]}]}, parameters}，面向百炼 qwen-image 编辑模型',
  },
]

/**
 * 图像分组的分区标题：按配置键标记「这一段管什么」。
 *
 * 只是给界面读的，不影响排序（排序仍是 order 数组的事）。放在这里而不是模板里，
 * 是因为同一个标题要在「标题行 + 徽标 + 说明」三处读同一个对象。
 */
const IMAGE_SECTION_OF: Record<string, { title: string; caps: string; note: string }> = {
  image_api_base_url: {
    title: '连接',
    caps: '生图 / 改图共用',
    note: '地址、密钥、超时改一次两边同时生效',
  },
  image_api_format: {
    title: '生图',
    caps: 'generate_image',
    note: '从零画一张',
  },
  image_api_format_edit: {
    title: '改图',
    caps: 'edit_image',
    note: '在原图上改，需要能吃图输入的模型',
  },
}

/**
 * 字段级「管哪件事」徽标：生图 / 改图 / 共用。
 *
 * 分区标题说明的是「这一段」，徽标说明的是「这一项」——两者一起看，才不用逐条读描述
 * 就能判断「改这个会不会影响另一边」。
 */
const IMAGE_SCOPE_BADGE: Record<string, { text: string; cls: string }> = {
  image_api_base_url: { text: '共用', cls: 'bg-gray-100 text-gray-600' },
  image_api_key: { text: '共用', cls: 'bg-gray-100 text-gray-600' },
  image_timeout_seconds: { text: '共用', cls: 'bg-gray-100 text-gray-600' },
  image_api_format: { text: '生图', cls: 'bg-primary/10 text-primary' },
  image_model: { text: '生图', cls: 'bg-primary/10 text-primary' },
  image_default_size: { text: '生图', cls: 'bg-primary/10 text-primary' },
  image_allowed_sizes: { text: '生图', cls: 'bg-primary/10 text-primary' },
  image_max_images_per_call: { text: '生图', cls: 'bg-primary/10 text-primary' },
  image_prompt_prefix: { text: '生图', cls: 'bg-primary/10 text-primary' },
  image_api_format_edit: { text: '改图', cls: 'bg-teal-50 text-teal-700' },
  image_model_edit: { text: '改图', cls: 'bg-teal-50 text-teal-700' },
}

const imageScopeBadgeOf = (key: string, category: string) =>
  category === 'image' ? IMAGE_SCOPE_BADGE[key] || null : null

/** 取某项所属分区的标题（非图像分组返回 null，不插入任何标题）。 */
const imageSectionOf = (key: string, category: string) =>
  category === 'image' ? IMAGE_SECTION_OF[key] || null : null

/** 当前打开的下拉是哪一项（键名）。两个格式下拉共用一份状态，避免互相串开。 */
const imageFormatOpenKey = ref<string | null>(null)

/** 某个配置项该用哪套协议选项。 */
const imageFormatOptionsOf = (item: ConfigItem): ImageFormatOption[] =>
  item.key === 'image_api_format_edit' ? IMAGE_EDIT_FORMAT_OPTIONS : IMAGE_FORMAT_OPTIONS

/** 兜底项：两套选项数组都不为空，但类型层面 ``options[0]`` 可能是 undefined。 */
const FALLBACK_FORMAT_OPTION: ImageFormatOption = {
  value: '',
  title: '未设置',
  path: '',
  note: '',
}

/** 某个配置项当前选中的协议（坏值/空值回落第一项，与后端归一后的行为一致）。 */
const imageFormatCurrentOf = (item: ConfigItem): ImageFormatOption => {
  const options = imageFormatOptionsOf(item)
  const value = String(item?.value ?? '').trim()
  return options.find((o) => o.value === value) || options[0] || FALLBACK_FORMAT_OPTION
}

/**
 * 协议值 → 一句能直接读的说明。
 *
 * 测试结果里两种写法都得给：`openai_chat` 能跟配置项对上号，中文名 + 路径说明这次
 * 请求实际打到了哪个端点。少了路径，排查「图为什么和上次不一样」时还得回头翻设置页。
 */
const imageFormatLabel = (value?: string | null): string => {
  const raw = String(value || '').trim()
  if (!raw) return '未设置'
  const option =
    IMAGE_FORMAT_OPTIONS.find((o) => o.value === raw) ||
    IMAGE_EDIT_FORMAT_OPTIONS.find((o) => o.value === raw)
  if (!option) return raw
  return `${option.title}（${option.path.replace(/^POST\s+/, '')}）· ${option.value}`
}

const selectImageFormat = (item: ConfigItem, value: string) => {
  item.value = value
  imageFormatOpenKey.value = null
}

/**
 * 「？」弹层里的格式对照：把每一档的端点、传参与行为差异摊开。
 *
 * 行内只说「点『？』看差异」，详细内容放这里——格式选错的表现往往是 404、参数被静默
 * 忽略或模型不认，光看名字判断不出来，必须在同一个地方摆齐路径与传参方式。
 */
const imageFormatDetailOf = (key: string): ImageFormatOption[] => {
  if (key === 'image_api_format') return IMAGE_FORMAT_OPTIONS
  if (key === 'image_api_format_edit') return IMAGE_EDIT_FORMAT_OPTIONS
  return []
}

// 512x512 是最小的一档（图标 / 预览图够用），放在最前保持「由小到大」的阅读顺序。
// 它默认不勾选：能不能真出 512 取决于上游模型（gpt-image-1 最小只到 1024），
// 预设里有它是为了让管理员自己按模型能力决定，而不是被写死成不可用。
const IMAGE_SIZE_PRESETS = [
  '512x512',
  '1024x1024',
  '1328x1328',
  '1664x928',
  '928x1664',
  '1328x1008',
  '768x1344',
  '1344x768'
]

const imageSizeList = (item: ConfigItem) =>
  (item.value || '')
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean)

const imageSizeOptions = (item: ConfigItem) => {
  const current = imageSizeList(item)
  const merged = [...IMAGE_SIZE_PRESETS]
  current.forEach((size) => {
    if (!merged.includes(size)) merged.push(size)
  })
  return merged
}

/** 常见画幅比例；尺寸是模型侧的原生分辨率（如 1664x928），和 16:9 不完全相等。 */
const STANDARD_RATIOS: Array<{ label: string; value: number }> = [
  { label: '1:1', value: 1 },
  { label: '4:3', value: 4 / 3 },
  { label: '3:2', value: 3 / 2 },
  { label: '16:9', value: 16 / 9 },
  { label: '3:4', value: 3 / 4 },
  { label: '2:3', value: 2 / 3 },
  { label: '9:16', value: 9 / 16 }
]

const ratioLabelOf = (size: string) => {
  const m = /^(\d+)x(\d+)$/.exec(size.trim())
  if (!m) return ''
  const w = Number(m[1])
  const h = Number(m[2])
  if (!w || !h) return ''
  const ratio = w / h
  // 优先贴到标准画幅上：1664x928 硬化简是 52:29，管理员看不懂，但它就是 16:9。
  const nearest = STANDARD_RATIOS.reduce((best, cur) =>
    Math.abs(cur.value - ratio) < Math.abs(best.value - ratio) ? cur : best
  )
  if (Math.abs(nearest.value - ratio) / nearest.value <= 0.05) return nearest.label
  const gcd = (a: number, b: number): number => (b ? gcd(b, a % b) : a)
  const g = gcd(w, h)
  return `${w / g}:${h / g}`
}

const toggleImageSize = (item: ConfigItem, size: string) => {
  const current = imageSizeList(item)
  const next = current.includes(size)
    ? current.filter((x) => x !== size)
    : [...current, size]
  // 最后一项不许取消：空白名单在后端等于「不限尺寸」，反而比只留一项更宽松。
  // 用户想「换成另一档」时，先取消再勾的中间态若被顺手保存，平台就对任意尺寸放行了。
  if (next.length === 0) {
    showToast('至少要保留一个可出图尺寸。要换成别的规格，请先勾上新的再取消这个。', 'warning')
    return
  }
  item.value = next.join(',')
  syncImageDefaultSize()
}

/**
 * 把默认分辨率拉回白名单内。
 *
 * 后端的硬约束是「默认值必须属于白名单」，不在其中会被静默改成白名单第一个——
 * 那种「我明明选了 1024x1024，存完变成 1328x1328」的错位最难查。所以在勾选白名单
 * 的当下就改，让变化发生在用户眼皮底下。
 */
const syncImageDefaultSize = () => {
  const allowedItem = (configGroups.value['image'] || []).find((x) => x.key === 'image_allowed_sizes')
  const defaultItem = (configGroups.value['image'] || []).find((x) => x.key === 'image_default_size')
  const allowed = allowedItem ? imageSizeList(allowedItem) : []
  if (!defaultItem || allowed.length === 0) return
  if (!allowed.includes(String(defaultItem.value || '').trim())) {
    // allowed 在这里已非空（上面 return 过），取首项只是让索引访问的类型成立
    const first = allowed[0]
    if (first) defaultItem.value = first
  }
}

/** 当前默认值是否在白名单内。不在时要当场提醒，而不是等保存后被悄悄纠正。 */
const imageDefaultSizeInAllowed = (defaultItem: ConfigItem) => {
  const allowedItem = (configGroups.value['image'] || []).find((x) => x.key === 'image_allowed_sizes')
  const allowed = allowedItem ? imageSizeList(allowedItem) : []
  if (allowed.length === 0) return true
  return allowed.includes(String(defaultItem.value || '').trim())
}

/** 默认分辨率的可选项：就是白名单本身；白名单为空（还没勾）时退回预设全量。 */
const imageDefaultSizeOptions = (defaultItem: ConfigItem) => {
  const allowedItem = (configGroups.value['image'] || []).find((x) => x.key === 'image_allowed_sizes')
  const allowed = allowedItem ? imageSizeList(allowedItem) : []
  const options = allowed.length ? [...allowed] : [...IMAGE_SIZE_PRESETS]
  const current = String(defaultItem.value || '').trim()
  // 存量值可能不在白名单里（历史配置/手工改库）：仍要列出来，否则下拉显示空白，
  // 用户会以为「没设置」而随手又选一个，真实值就丢了。
  if (current && !options.includes(current)) options.unshift(current)
  return options
}

const getCategoryLabel = (cat: string, short = true) => {
  const map: Record<string, { short: string; full: string }> = {
    'agent_context': { short: '上下文管理', full: '上下文管理 (Context Management)' },
    'data_api':      { short: '智能报表',   full: '智能报表 (ChatBI)' },
    'metadata':      { short: '元数据 & RAG', full: '元数据与 RAG 设置 (Metadata & RAG)' },
    'knowledge':     { short: '知识库',      full: '知识库设置 (Knowledge Base)' },
    'agent':         { short: '智能体',      full: '智能体设置 (AI Agent)' },
    'general':       { short: '常规设置',    full: '常规设置 (General Settings)' },
    'sandbox':       { short: '安全沙箱',    full: '安全沙箱 (Sandbox)' },
    'other':         { short: '其他参数',    full: '其他参数 (Other Parameters)' },
    'email':         { short: '邮件服务',    full: '邮件服务 (Mail Service)' },
    // 这个分组里只有 secret_policy_*：既然全是凭据注入的闸门，就叫它凭证策略
    'security':      { short: '凭证策略',    full: '凭证策略 (Credential Policy)' },
    'image':         { short: '图像生成',    full: '图像生成 (Image Generation)' },
    // 登录入口与账号密码策略：本地账号 / API Key / SSO / LDAP / 注册 / 密码周期 / 登录日志
    'login':         { short: '登录选项',    full: '登录选项 (Sign-in Options)' },
  }
  const entry = map[cat]
  if (!entry) return cat.toUpperCase()
  return short ? entry.short : entry.full
}

/**
 * 分组图标只负责「形状识别」，不再按分组分配色相。
 *
 * 早期实现给 8 个分组各配了一种颜色（violet / sky / amber / emerald / blue / orange…），
 * 在 220px 宽的窄侧栏里排成一道彩虹，既不承载任何语义，也和界面的主色蓝 + 中性灰语言冲突；
 * 计数徽章又统一用实心 amber，在蓝色选中态旁边格外跳。
 *
 * 现在：图标容器一律中性（未选中白底灰图标，选中态主色反白，悬浮转主色），
 * 颜色只用来表达状态——主蓝 = 当前位置，浅琥珀 = 有未保存改动。
 */
const CATEGORY_ICONS: Record<string, any> = {
  'general':       AdjustmentsHorizontalIcon,
  'agent':         CpuChipIcon,
  'agent_context': ArrowPathIcon,
  'metadata':      SparklesIcon,
  'data_api':      CircleStackIcon,
  'knowledge':     ServerStackIcon,
  'sandbox':       CommandLineIcon,
  'other':         WrenchScrewdriverIcon,
  'email':         EnvelopeIcon,
  'security':      ShieldCheckIcon,
  'image':         PhotoIcon,
  'login':         KeyIcon,
}

const getCategoryIcon = (cat: string) => CATEGORY_ICONS[cat] || CATEGORY_ICONS['general']

/**
 * 0/1 语义的开关型参数。这些值存的是 '0'/'1' 字符串（种子 SQL 里就是 '0'/'1'），
 * 让用户在输入框里手打 0 和 1 有两个问题：看不出当前是开还是关，而且打成 '01'、
 * 'true'、空串都能提交，最后是解析层去兜。这里显式列出，渲染成开关。
 */
const BOOLEAN_FLAG_KEYS = new Set([
  'secret_policy_allow_external_host',
  'secret_policy_allow_script_env',
  // 图像生成总开关：关闭时 generate_image 不会下发给任何智能体
  // （后端 ToolRegistry.CONFIG_GATED_TOOLS 同一份语义）。
  'image_generation_enabled',
])

const isBooleanFlag = (item: ConfigItem) => BOOLEAN_FLAG_KEYS.has(item.key)

const isFlagOn = (item: ConfigItem) => (item.value ?? '').trim() === '1'

const toggleFlag = (item: ConfigItem) => {
  item.value = isFlagOn(item) ? '0' : '1'
}

/**
 * 单次注入上限：只允许 1-50 的整数。
 *
 * 它原来是一个普通文本框，中文也能打进去、存库也不报错，读取侧再退回默认值——
 * 「改了但没生效」是最难查的一类问题。这里换成加减器，输入框也限成 number，
 * 失焦时纠正到合法区间。后端 `validate_config_update` 是硬闸门，前端只负责别
 * 让人先输错再吃一个 400。
 */
/**
 * 数值型参数的步进控件规格：纯数字字段用文本框输入，能把「-1」「abc」「999」这种
 * 值原样存进库，读取侧再悄悄回退成默认值——「改了但没生效」最难查。
 *
 * 这里按 key 登记范围/步长/单位，模板只按规格渲染，不再一个字段写一套控件。
 */
interface StepperSpec {
  low: number
  high: number
  step: number
  unit: string
}

const NUMERIC_STEPPER_SPECS: Record<string, StepperSpec> = {
  secret_policy_max_inject_per_call: { low: 1, high: 50, step: 1, unit: '条' },
  // 与后端 MAX_IMAGES_HARD_LIMIT 一致：单次最多 4 张
  image_max_images_per_call: { low: 1, high: 4, step: 1, unit: '张' },
  // 实测 1024 约 4-5 秒、横版大图 6-7 秒，10 秒起步、600 秒封顶够覆盖排队
  image_timeout_seconds: { low: 10, high: 600, step: 10, unit: '秒' },
  // 与后端 ldap_config._as_int(raw, 10, 1, 60) 同一区间
  ldap_timeout: { low: 1, high: 60, step: 1, unit: '秒' },
  // 与后端 LoginLogService.purge_expired 的 max(1, min(3650, n)) 同一区间；
  // 手打「180kk」存进库后会被解析层悄悄回退成 180，管理员以为改了其实没改
  login_log_retention_days: { low: 30, high: 3650, step: 30, unit: '天' }
}

const stepperSpecOf = (item: ConfigItem): StepperSpec | null =>
  NUMERIC_STEPPER_SPECS[item.key] ?? null

const isNumericStepper = (item: ConfigItem) => stepperSpecOf(item) !== null

const _stepperNumber = (item: ConfigItem, spec: StepperSpec) => {
  const raw = Number(String(item.value ?? '').trim())
  return Number.isFinite(raw) ? raw : spec.low
}

/** 按键期挡掉非数字（放行删除/方向/退格等控制键）。 */
const blockNonDigit = (event: KeyboardEvent) => {
  const key = event.key
  if (key.length === 1 && !/[0-9]/.test(key)) event.preventDefault()
}

/** 输入期兜底过滤：中文输入法、粘贴、拖拽等路径绕不过这里。 */
const filterStepperInput = (item: ConfigItem, event: Event) => {
  const el = event.target as HTMLInputElement
  const digits = el.value.replace(/[^0-9]/g, '')
  if (el.value !== digits) {
    el.value = digits
    item.value = digits
  }
}

const clampLimit = (item: ConfigItem) => {
  const spec = stepperSpecOf(item)
  if (!spec) return
  const next = Math.round(_stepperNumber(item, spec))
  item.value = String(Math.min(spec.high, Math.max(spec.low, next)))
}

const nudgeLimit = (item: ConfigItem, delta: number) => {
  const spec = stepperSpecOf(item)
  if (!spec) return
  const next = _stepperNumber(item, spec) + delta * spec.step
  item.value = String(Math.min(spec.high, Math.max(spec.low, Math.round(next))))
}

const canNudge = (item: ConfigItem, delta: number) => {
  const spec = stepperSpecOf(item)
  if (!spec) return false
  const base = _stepperNumber(item, spec)
  return delta > 0 ? base < spec.high : base > spec.low
}

const isLongText = (item: ConfigItem) => {
  if (item.key === 'sandbox_docker_base_image') return false
  if (item.key.toLowerCase().includes('prompt')) return true
  if (item.value && (item.value.length > 60 || item.value.includes('\n'))) return true
  return false
}

const showRagSelector = ref(false)
const workingConfigItem = ref<ConfigItem | null>(null)
const datasetSelectorUrl = ref('')
const datasetSelectorKey = ref('')
const showModelExplanation = ref(false)
const showMetadataExplanation = ref(false)
const activeExplanationItem = ref<ConfigItem | null>(null)

const showExplanation = (item: ConfigItem) => {
  if (item.key === 'llm_model_name') {
    showModelExplanation.value = true
  } else if (item.key === 'metadata_provider') {
    showMetadataExplanation.value = true
  } else {
    activeExplanationItem.value = item
  }
}

/**
 * 参数长文说明的静态表。
 *
 * 提到 setup 作用域常量：以前它写在 getCategoryTip() 函数体里，只在「点问号开弹窗」时调用一次，
 * 重建成本可以忽略；现在行内「了解更多」在每次渲染时按行询问（每行还问两次），
 * 若仍每次重建这 68 条长文本，切分组会明显卡顿。
 */
const CONFIG_TIPS: Record<string, string> = {
    'agent_prompt_layout_mode': `【提示词缓存优化核心原理】
OpenAI、DeepSeek、Claude 等大模型具备 KV 提示词缓存（Prompt Cache）能力：当发给模型的 System Prompt 从第一个 Token 开始有足够长（通常需 >1024 Tokens）且完全一致的公共前缀时，命中的 Token 计费可降低 50%~90%，且首字响应延迟（TTFT）大幅缩短。

【两种模式详细解析与排布举例】

1⃣ enabled（启用稳定前缀优化模式，默认推荐）：
* 排布举例：
  ┌─ 稳定前缀层（命中缓存金矿，~15K Tokens 保持绝对一致）
  │   ├── 平台固定规则与格式规范
  │   └── 智能体发布版本 System Prompt
  └─ 动态后缀层（后置追加，变化不打断头部缓存）
      ├── 动态时间锚点与运行时能力清单
      ├── 用户画像与个性化记忆
      └── 本轮执行路由快照与委派通讯录
* 效果举例：
  - 第 1 轮问答：模型加载并建立稳定前缀缓存；
  - 第 2 轮及后续追问：由于前面 15K 内容完全一致，模型瞬间命中缓存！响应大幅提速，Token 计费显著减免。
* 灰度配合：配合下方的 rollout_percent 滑块按会话哈希百分比灰度放量（默认 100% 全量生效；如需紧急回退可拉至 0%）。

2⃣ observe（仅观测基线模式）：
* 排布举例：保持传统顺序发送，业务逻辑 0 变动。
* 核心作用：打通并记录大模型供应商真实返回的 cached_tokens / cache_read 命中字段，在调用明细弹框与后台日志中呈现真实命中数据，作为优化前后的对照组。
* 说明：历史环境中曾保存为 legacy 的配置会自动按 enabled（100%）生效，无需手工迁移。`,
    'agent_prompt_cache_rollout_percent': `【大白话通俗解释】
把这个百分比想象成一个「流量阀门」：
上面的模式是「总开关（要选为 enabled 才能开阀）」，这个百分比就是「控制放行多少水流（0% ~ 100%）」。
它是用来控制「到底让线上多少比例的对话窗口，去体验新的提示词缓存优化」。

【为什么不一下子全开？有什么好处？】
在线上生产环境中，直接对所有用户改动提示词可能有不可预知的兼容风险。
通过这个百分比，您可以像大厂做“灰度发布”一样：先放 10%~20% 的对话去试水，确认模型回答完全正常、速度确实加快了，再放心地把滑块拉满到 100%。

【不同数值具体举例（大白话）】

 设为 0%（虽然开了总关，但滴水不放）：
* 举例：线上即使有 100 个用户在聊天，所有人的对话全都走老逻辑，新优化 0 生效。
* 作用：即开即关的安全刹车（紧急情况下秒级熔断）。

 设为 20%（小范围灰度试水，做效果对比）：
* 举例：线上有 100 个对话窗口，系统会随机分流 20 个对话开启缓存新布局，其余 80 个对话依然走老逻辑。
* 作用：您可以打开「调用明细指标」对比这两部分对话的耗时和命中率，验证新布局的加速效果。

 设为 50%（半量放行）：
* 举例：一半对话走新布局，一半走老逻辑，进一步扩大观察范围。

 设为 100%（全量开启，推荐稳定后使用）：
* 举例：所有用户的全部对话窗口，100% 全量享受「稳定层前置」带来的极速响应和 Token 费用大减免。

【特别安心机制：同一会话绝不来回跳变】
系统是根据每个对话窗口的唯一 ID 进行锁定的。比如用户张三开了一个窗口正在聊天，如果他的这个窗口命中了 20% 的新优化，那么无论他聊 5 轮还是 10 轮，这个窗口里的所有问答都会稳定走新优化，绝不会第 1 句走新、第 2 句突然跳回老逻辑。`,
    'llm_temperature': '大模型温度系数，范围为 0.0 至 1.0。趋近于 0.0 表示回答更加确定、严谨和精准（适合数据查询与逻辑推理）；趋近于 1.0 表示回答更具创造力、发散性和随机性。',
    'llm_request_read_timeout': `【这个超时到底在管什么】
它限制的是「相邻两次收到数据之间的最大间隔」，而**不是**整个请求的总耗时。

举例：模型正在流式输出答案，只要 token 持续在到达，哪怕整段回答生成了 5 分钟也不会触发；但如果服务端建立连接后彻底静默（实例僵死、网关卡住），超过这个秒数就会中断并触发重试。

【为什么默认 180 秒】
改造前用的是 SDK 默认的 600 秒：单次等待 600 秒已等于后端「请求看门狗」的上限，导致模型重试根本没有机会执行，用户只能干等到超时。
默认 180 秒可保证「重试 2 次共 360 秒」落在 600 秒看门狗预算内，让重试真正生效，同时把卡死等待时间缩短到原来的三分之一。

【什么情况需要调大】
若接入的网关会「缓冲整个响应后再一次性下发」，静默间隔可能等于完整生成时长，此时需要适当调大（上限 300 秒，再大则重试来不及执行）。
若模型在思考阶段不输出任何中间内容（部分推理模型），也需要相应调大。`,
    'multimodal_model_name': '会话当前模型不支持识图时，用该默认多模态模型解析本轮图片为文字，再交给原模型继续回答。留空则直接提示用户当前模型不支持图片理解。',
    'stt_model_name': 'AI 聊天输入框语音转文字（STT）使用的默认语音识别模型（自动适配供应商协议：/audio/transcriptions 或 Chat Completions + input_audio）。留空或所选模型被停用时，聊天输入框将自动隐藏麦克风按钮。',
    'agent_max_toolcall_timeout': '单次 Agent 工具调用的全局超时时间（秒），默认 180 秒，范围 1-3600；版本级配置优先于全局配置。',
    'agent_tool_loop_global_limit': '单次对话所有工具调用的总次数上限，默认 50 次，范围 1-3600，用于防止工具循环空转。任务清单（todo_write）这类只记录进展、不向外取数的记账工具不占这个额度。',
    'agent_max_context_turns': '智能体能够保留的最大历史上下文轮数。设置合理的值能防止发送给大模型的消息体过长，从而节约 Token 并加速模型响应。',
    'external_sql_api_url': '用于远程安全沙箱中执行生成 SQL 查询的 API 服务网关地址。直连物理执行模式（local）下此配置项将被忽略。',
    'external_sql_api_key': '用于调用远程安全 SQL 执行服务的身份验证 Token，请确保保密。',
    'external_sql_data_source': `远程 SQL 服务使用的默认数据源 ID。

如果 AI 调用工具时传入了实际的 data_source，会优先使用 AI 传入的 data_source；只有工具没有传入数据源时，才使用这里配置的默认值。请填写远程 NanZi 数据服务平台中已配置的数据源标识，例如 default_clickhouse、mysql_oa。`,
    'schema_api_timeout_seconds': '平台抓取或读取数据库 Schema 结构信息时的超时时间，通常设为 10 秒即可。',
    'metadata_provider': '定义系统通过何种途径获取数据库表和字段的描述信息。local 表示直接读取本地手工填写的元数据字典，ragflow 表示通过语义检索自动从知识库获取描述。',
    'ragflow_api_url': '对接的 RAGFlow 语义检索平台后端 API 服务地址。',
    'ragflow_api_key': '用于与 RAGFlow 进行安全 API 调用的身份验证令牌（API Key）。',
    'ragflow_dataset_ids': '与当前数据平台关联绑定的 RAGFlow 知识库 ID（可多选），用于通过语义搜索表/字段的匹配描述。',
    'ragflow_similarity_threshold': `【相似度阈值 (ragflow_similarity_threshold)】
这个参数是一个过滤器（门槛），用来决定什么样的表/字段元数据片段“足够相关”，可以被送给大模型。

在 RAGFlow（或者大多数先进的 RAG 检索系统）中，混合检索（Hybrid Search）通常结合了全文检索（Sparse Retrieval，如 BM25）和向量检索（Dense Retrieval，如 Vector Embeddings）。这个参数就是用来控制如何筛选这两种检索结果的核心阈值。

* 原理：系统计算出元数据和用户提问的相似度分数（如余弦相似度）后，只有分数大于或等于该阈值的片段才会被保留，低于该分数的全部被丢弃。
* 取值范围：0.0 到 1.0 之间。
* 通俗解释：
  - 0.0：没有任何门槛。系统会把检索出的相关表结构描述全部喂给大模型，不管它们是否相关。（容易引入大量不相关干扰信息，导致大模型混淆或胡说八道）。
  - 0.9：门槛极高。只有和问题中表述极其相似、几乎一模一样的元数据描述才能通过。（极易导致大模型找不到任何参考表结构，回答“无法获取相关信息”）。

 调优建议：
* 一般推荐设置在 0.4 到 0.6 之间作为起步（平台默认建议 0.40）。
* 如果发现大模型经常瞎编不存在的表或字段名，说明阈值太低了混入了杂音，需要调高。
* 如果发现大模型经常明明有对应的表，却回答“找不到相关表结构”，说明门槛太高了，需要调低。`,
    'ragflow_vector_weight': `【向量权重 (ragflow_vector_weight)】
该参数决定了在进行元数据混合检索时，向量语义检索结果所占的分数权重。

在 RAGFlow（或者大多数先进的 RAG 检索系统）中，混合检索（Hybrid Search）通常结合了全文检索（Sparse Retrieval，如 BM25）和向量检索（Dense Retrieval，如 Vector Embeddings）。这个参数就是用来平衡这两种检索结果的核心权重。

* 原理：混合检索的最终得分通常是通过公式计算的：
  最终得分 = (向量检索得分 * vector_weight) + (全文检索得分 * (1 - vector_weight))
* 取值范围：0.0 到 1.0 之间。
* 通俗解释：
  - 1.0：只看语义相关度（向量检索），完全忽略关键词的完全匹配。
  - 0.0：只看关键词匹配（全文检索），完全忽略同义词或相近语义的理解。
  - 0.70 / 0.85（默认值）：代表系统更倾向于语义理解，但同时保留 15%~30% 的权重给精确的关键词/表名匹配。

 调优建议：
* 如果你的数据集多为行业术语、字母缩写、特定型号、人名或股票代码等需要精准字面匹配的场景，调低该值（如 0.3 ~ 0.4）。
* 如果用户提问多为口语化日常表达、长句描述，或包含大量同义词（如“查找”与“搜索”），调高该值（如 0.7 ~ 0.85）。`,
    'ragflow_metadata_top_k': '检索数据库表/字段描述时，最大召回的候选文档数量。值越大，召回的内容越多，但会增加 Token 消耗。',
    'sql_execution_mode': `当前支持两种执行模式：

remote（推荐用于独立部署）：平台不直接连接业务数据库，而是把 SQL、数据源 ID 和 API Key 发送给远程 NanZi 数据服务平台执行。请先部署开源项目并配置数据源，再填写下方远程服务地址、API Key 和数据源 ID，最后点击“测试连接”。

local（适用于同一平台可直连数据库）：平台使用本地已配置的数据源连接池直接执行 SQL，不调用远程 SQL 服务。请确保数据库连接已在本平台的数据源管理中配置完成；remote 专用的 URL、API Key 和数据源 ID 在此模式下不会生效。

切换模式并保存后，新的 SQL 查询才会按对应路径执行。`,
    'hide_login_apikey': '登录页是否提供 API Key（访问凭证）登录选项卡。',
    'password_expire_days': '用户密码修改的有效间隔天数（天）。个人中心将根据此间隔展示距上次修改已过天数与剩余有效天数，只能输入纯数字，默认 30 天。',
    'platform_timezone': '平台业务时区（IANA）。用于定时任务、当前时间锚点与前端时间展示。默认 Asia/Shanghai。修改后会刷新缓存并尝试重载调度器。外部数据库服务器时区不受此项控制。',
    'agentscope_inject_runtime_state': '向 Agent 上下文注入运行时状态（当前时间、任务态、上下文占用等）。时区跟随「平台业务时区」。关闭后不注入 hint，不影响工具权限与 HITL。',
    'agentscope_inject_time_interval_hours': '时间字段重复注入的最小间隔（小时）。仅在开启运行时状态注入时生效。默认 0.5（约 30 分钟）。',
    'chatbi_sample_knowledge_base': 'ChatBI 经验库在 RAGFlow 中自动创建和同步对应的知识库 ID（由系统自动校验与测试连接生成，不可手动修改）。',
    'chatbi_sample_similarity_threshold': `【匹配相似度阈值 (chatbi_sample_similarity_threshold)】
这个参数是一个过滤器（门槛），用来决定什么样的历史查数案例（Few-shot）“足够相似”，可以用来参考。

在 RAGFlow（或者大多数先进的 RAG 检索系统）中，混合检索（Hybrid Search）通常结合了全文检索（Sparse Retrieval，如 BM25）和向量检索（Dense Retrieval，如 Vector Embeddings）。这个参数就是用来控制如何筛选这两种检索结果的核心阈值。

* 原理：计算当前提问与历史案例的相似度后，只有相似度大于或等于该阈值的案例才会被作为 Prompt 参考样本提供给大模型。
* 取值范围：0.0 到 1.0 之间。
* 通俗解释：
  - 0.0：无任何过滤。无论是否相关，最相似的几个案例都会全部作为 Few-shot 喂给大模型。（可能误导大模型套用错误模板，引入大量噪音导致大模型胡说八道）。
  - 0.9：门槛极高。只有和历史案例极其吻合的提问才能匹配上，参考难度极大。（容易导致大模型找不到任何参考案例）。

 调优建议：
* 一般推荐设置在 0.5 到 0.7 之间作为起步（平台默认建议 0.65，在本地模式下建议 0.40）。
* 若大模型经常乱套用历史案例的 SQL 模板，说明阈值太低了混入了杂音，需要调高。
* 若明明有相似案例大模型却无法参考，说明门槛太高了，需要调低。`,
    'chatbi_sample_vector_similarity_weight': `【案例向量权重 (chatbi_sample_vector_similarity_weight)】
此权重用于控制匹配 ChatBI 案例时，向量语义相似度分数的占比权重。

在 RAGFlow（或者大多数先进的 RAG 检索系统）中，混合检索（Hybrid Search）通常结合了全文检索（Sparse Retrieval，如 BM25）和向量检索（Dense Retrieval，如 Vector Embeddings）。这个参数就是用来平衡这两种检索结果的核心权重。

* 原理：混合检索的最终得分通常是通过公式计算的：
  最终得分 = (向量检索得分 * vector_weight) + (全文检索得分 * (1 - vector_weight))
* 取值范围：0.0 到 1.0 之间。
* 通俗解释：
  - 1.0：只以语义相似度进行案例搜索（向量检索），完全忽略关键词的精确字面匹配。
  - 0.0：只以字面关键词匹配进行案例搜索（全文检索），完全忽略同义词或相近语义的理解。
  - 0.85（默认值）：更倾向于语义匹配，保证在追问或同义表达时仍能稳定匹配到相应的查数案例（保留 15% 权重给关键词精确匹配）。

 调优建议：
* 如果案例中包含大量行业术语、人名、股票代码或特定型号等需要精准字面匹配的词，调低该值（如 0.3 ~ 0.5）。
* 如果用户提问多为日常用语、描述性问题或包含大量同义词，调高该值（如 0.7 ~ 0.85）。`,
    'embedchat_watermark_enabled': '开启后，将在嵌入式对话界面（EmbedChat）背景中平铺渲染防止信息截屏泄露的安全审计水印。',
    'embedchat_watermark_style': '水印的文字样式方案。可以选择【用户名 + 时间戳】或【自定义文字 + 时间戳】（两者均会自动附加当前时间戳）。',
    'embedchat_watermark_text': '当水印样式为【自定义文字 + 时间戳】时，在对话背景中平铺显示的自定义文本，末尾会自动追加时间戳。',
    'yovole_sso_enabled': '控制是否启用 Yovole SSO 统一登录。关闭后，登录页面的 SSO 登录将隐藏，且用户管理中的 SSO 同步按钮也将隐藏。',
    'embed_api_url': '全局 Embedding 服务的 API 接口网关地址。可从上方「从模型管理加载」快捷填入；在本地模式（metadata_provider = local）下用于本地元数据与经验案例向量计算，记忆摘要向量也使用此配置。',
    'embed_api_key': '用于调用全局 Embedding 服务的身份验证 Key。从模型管理加载时无法自动填入（脱敏）；若所选模型已在模型管理配置密钥，此处可留空由运行时解析。',
    'embed_model_name': '全局 Embedding 服务的模型名称。可从「从模型管理加载」填入 model_id（例如 bge-m3）。',
    'embed_dimensions': '全局 Embedding 模型输出的特征向量维度（例如 1024 或 1536）。需与 Redis HNSW 索引维度一致；变更后请重建本地向量与记忆索引。',
    'knowledge_ragflow_api_url': '对接的 RAGFlow 语义检索平台后端 API 服务地址，用于常规智能体的知识库问答检索。',
    'knowledge_ragflow_api_key': '用于与 RAGFlow 知识库服务进行安全 API 调用的身份验证令牌（API Key）。',
    'knowledge_ragflow_dataset_ids': '当前系统关联绑定的默认知识库 ID（可多选），用于为智能体问答检索背景文档和常识参考。',
    'knowledge_quota_max_datasets_per_user': `【每人可建知识库上限 (knowledge_quota_max_datasets_per_user)】
防止一个人无限建库把平台撑成一堆空壳。默认 50。

* 只统计「自己拥有」的库：被授权进来的库不占他的额度，否则共享越多越建不了库。
* 填 0（或负数）表示不限。
* 代码里留有同值兜底：这一项即使从配置表里被删掉，也不会变成"无上限"。`,

    'knowledge_quota_max_documents_per_dataset': `【单库文档上限 (knowledge_quota_max_documents_per_dataset)】
防止单个库被传成垃圾场——只进不出、不解析、不整理，检索时全是噪音。默认 2000。

* 只拦「新上传」：已有文档不会被删，改小上限也不会影响存量。
* 填 0（或负数）表示不限。
* 文档数是从 RAGFlow 实时数的；数不出来时放行上传而不是拦住——配额是防滥用，不该成为可用性的前提。`,
    'knowledge_ragflow_similarity_threshold': `【相似度阈值 (knowledge_ragflow_similarity_threshold)】
这个参数是一个过滤器（门槛），用来决定什么样的知识库文档片段“足够相关”，可以被送给大模型。

在 RAGFlow（或者大多数先进的 RAG 检索系统）中，混合检索（Hybrid Search）通常结合了全文检索（Sparse Retrieval，如 BM25）和向量检索（Dense Retrieval，如 Vector Embeddings）。这个参数就是用来控制如何筛选这两种检索结果的核心阈值。

* 原理：系统计算出文档和用户问题的相似度分数（如余弦相似度）后，只有分数大于或等于该阈值的文档片段才会被保留，低于该分数的全部被丢弃。
* 取值范围：0.0 到 1.0 之间。
* 通俗解释：
  - 0.0：没有任何门槛。系统会把检索出的所有文档段落全部喂给大模型，不管它们是否真的相关。（容易引入大量噪音，导致大模型胡说八道）。
  - 0.9：门槛极高。只有和提问几乎一模一样的文档段落才能通过。（极易导致大模型找不到任何参考资料，回答“不知道”）。

 调优建议：
* 一般推荐设置在 0.2 到 0.4 之间作为起步（平台默认建议 0.20）。
* 如果发现大模型经常瞎编无关事实，说明阈值太低了混入了杂音，需要调高。
* 如果发现大模型经常明明有对应的知识，却回答“知识库中没有相关信息”，说明门槛太高了，需要调低。`,
    'knowledge_ragflow_vector_weight': `【向量权重 (knowledge_ragflow_vector_weight)】
该参数决定了在进行知识库混合检索时，向量语义检索结果所占的分数权重。

在 RAGFlow（或者大多数先进的 RAG 检索系统）中，混合检索（Hybrid Search）通常结合了全文检索（Sparse Retrieval，如 BM25）和向量检索（Dense Retrieval，如 Vector Embeddings）。这个参数就是用来平衡这两种检索结果的核心权重。

* 原理：混合检索的最终得分通常是通过公式计算的：
  最终得分 = (向量检索得分 * vector_weight) + (全文检索得分 * (1 - vector_weight))
* 取值范围：0.0 到 1.0 之间。
* 通俗解释：
  - 1.0：只看语义相关度（向量检索），完全忽略关键词的精确字面匹配。
  - 0.0：只看关键词匹配（全文检索），完全忽略同义词或相近语义的理解。
  - 0.30（默认值）：代表知识库检索更倾向于全文关键词匹配（占 70% 权重），对精准度要求较高。

 调优建议：
* 如果知识库多为技术文档、规格手册或包含大量专业代号，调低该值（如 0.2 ~ 0.3）。
* 如果问题比较多样化、偏口语表述，调高该值（如 0.6 ~ 0.7）以强化语义召回。`,
    'knowledge_ragflow_metadata_top_k': '知识库问答检索时，最大召回匹配的候选文档片段数。值越大参考条数越多，但会消耗更多的模型 Token。',
    'knowledge_base_enabled': '总开关：关闭后隐藏下方 RAGFlow 配置项，并禁用知识库管理、检索测试及智能体的 search_knowledge_base 工具。',
    'knowledge_scope_gate_enabled': `【检索范围确认 (knowledge_scope_gate_enabled)】
当用户可检索的知识库较多、且本轮没有显式指定库时，先让用户确认检索范围，避免在几十上百个库中做无差别联合检索。

* 填 true 开启，false 关闭。
* 关闭后回到「全量检索」的旧行为，且优先级最高：即使某个智能体选了「强制开启」也会一并关闭，可以直接用来止血。
* 智能体侧在「智能体配置」里单独选择「跟随全局 / 强制开启 / 关闭 / 仅用绑定库」（仅知识库类型智能体可见）；「强制开启」只在本开关开启时生效，含义是「该智能体不跟随后续灰度」。`,
    'knowledge_scope_gate_threshold': `【触发阈值 (knowledge_scope_gate_threshold)】
实际参与检索的知识库数量超过该值时才弹范围确认卡，默认 5。

* 口径是「合并智能体绑定后真正会参与检索的库数」，不是「用户可访问的库总数」。
* 智能体已绑定少量库时通常不会触发，避免无意义打扰。`,
    'knowledge_scope_gate_ranked_limit': `【推荐库数量 (knowledge_scope_gate_ranked_limit)】
范围确认卡里「在 N 个最相关库中检索」这一项的库数量，默认 3。

* 按问题与知识库名称、描述的匹配度自动挑选。
* 数值越大越可能包含相关库，但也越接近全量检索的效果。`,
    'third_party_user_sync_config': '配置从外部数据源定时同步用户信息到本平台的参数。包含启用状态、连接源、表名、字段对应关系和同步周期。此配置已在【用户管理】页面统一维护，在此处仅提供只读展示。',
    'agent_context_max_tokens': '发送给 LLM 的上下文 Token 预算上限（默认 65536 即 64k）。当历史会话上下文超过此预算时，系统优先触发早期对话压缩摘录或截断，避免超出大模型的上下文窗口限制。',
    'agent_max_context_messages': '发送给 LLM 的最大历史消息条目数（Token 预算优先，此处作为绝对兜底上限，默认 60 条）。',
    'agent_context_compaction_enabled': '上下文超预算时，是否把早期历史对话压缩为摘录注入上下文，保留关键信息而非直接丢弃。',
    'agent_context_compaction_max_chars': `【这个参数管什么】
对话变长以后，模型不可能把全部历史都带上。系统会把较早的消息压缩成一条「摘录」（纯文本拼接，不额外调用模型、不花额外 token），最近的对话则原样保留。这个参数决定那条摘录正文最多占多少字符，默认 4000。

【为什么不是想设多小就多小】
* 单条消息的配额 = 总量 ÷ 8：总量 4000 → 每条约 500 字符；总量 1200 → 每条只有 150 字符。
* 一条工具结论常见 300~800 字符，150 的配额会把结论切在半句上。实测「登记 3 项扣款…B、C 我确认一下再给你」只剩前半段，后半句连同待办线索一起消失，模型下一轮就像没听说过。
* 摘录是**替换**被丢弃的原始消息，不是叠加，所以 4000 字符相对它换掉的历史仍然是净节省。

【调大调小分别会怎样】
* 4000 ~ 6000（推荐）：跨轮追问更容易被记住，模型少重复调工具。4000 字符约占 128K 上下文的 3%。
* 600 ~ 1200：省地方，但早期信息丢得快，长对话容易出现「你刚才说的那个」答不上来。
* 超过 8000 意义不大：单条配额已超过大多数工具结论的长度，继续加只会让摘录本身挤占当前对话空间，本末倒置。

【和相邻参数的关系】
* 「一轮问答的合计上限」决定压缩**发生前**能带多少工具结果；这一项决定压缩**发生后**还能记住多少。前者提到 32000 而这一项留在 1200，就会出现「近期很详细、早期只剩半句」的断层。
* 这一项只在真的触发上下文压缩时才生效；短对话、没超预算的会话完全不受影响，调它不会改变当下的对话内容。

【什么时候需要动它】
* 用户反馈「聊久了就忘了前面说过什么」「同一个问题反复问」→ 调大。
* 上下文成本偏高、希望每次少带历史 → 可以调小，但优先保留上面几项「工具结果上限」，因为工具结论比闲聊更容易被切坏。
* 改了以后**下一轮对话即生效**，不需要重启服务。`,
    'tool_log_display_max_chars': `【工具输出展示上限】
会话「执行过程」面板里，单个工具的输出最多显示多少字符，默认 4000。

* 只影响页面展示，**不影响模型看到的内容**——模型上下文由下面三项控制。
* 超出部分不会丢：工具卡片会出现「查看完整输出」，可查看完整结果（审计层另存 64KB）。
* 调小（如 1000）：执行过程更清爽，但查询类结果要频繁点开抽屉才能看全。
* 调大（如 8000）：长输出一次看全，代价是执行过程面板更长（卡片内部滚动）。`,

    'tool_run_text_plain_max_chars': `【单个工具结果带入下一轮对话的上限】
一个问题结束后，本轮每个工具的结果会被编进上下文，供**下一轮追问**时模型参考。这里控制单条最多保留多少字符，默认 8000。

* 只影响「下一轮还能看到多少上一轮的数据」；同一轮内的多步工具推理始终是完整结果。
* 调小：上下文更省，但模型容易「忘了上一轮查到什么」，表现为重复调工具或答「没有数据」。
* 调大：追问更准，代价是每轮输入 token 增加（中文约 1 字符≈1 token）。
* 单条超限或合计超限时，上下文里都会标注「输出已截断」/「另有 N 条未保留」，模型至少知道自己漏了。`,

    'tool_run_text_catalog_max_chars': `【清单类结果的单条上限】
技能列表、数据集列表、知识库列表这类「清单型」工具返回，单独放宽到默认 8000。

* 为什么单独一项：清单被截断时模型的错误不是「看不全」，而是理直气壮地说「没有这个东西」——它是靠「列表里有没有它」判断对象是否存在的。
* 这类结果按**条目**裁剪而不是按字符硬切，裁剪后仍带 total/returned/truncated，并注明「需要未展示的条目请用 keyword 收窄」。
* 非清单型工具走上面那一项（单个工具结果上限）。`,

    'tool_run_text_total_max_chars': `【一轮问答的合计上限】
一轮里可能调用多个工具，所有结果合计最多带多少字符进下一轮，默认 32000。

* 超限时**整条**丢弃靠后的结果（不会把某条 JSON 拦腰截断），并在上下文里写明「另有 N 条工具结果因上下文长度未保留」。
* 这不是「预留额度」：实际占用等于本轮工具结果的真实大小——纯聊天轮是 0，一两个小工具通常是 1K ~ 6K 字符，只有多个大结果撞在一起才会贴近上限。
* 调得很大（如 32000）会更早触发历史压缩；压缩后摘录的单条只有「压缩摘录上限 ÷ 8」字符，需要同步调大上面那一项。`,

    'agentscope_tool_result_limit': `【AgentScope 单条工具结果 token 上限】
单条工具结果进入模型上下文时，最多内联保留多少 token，默认 64k（65536）。

* 本项是 AgentScope 框架层的**单条工具结果**阈值，不是整段对话的上下文总上限；多个工具结果各自判断，整段上下文还受模型窗口、平台上下文预算与压缩策略约束。
* 未超过本项：这条工具结果完整进入上下文。
* 超过本项：保留前段，把尾部交给 offloader 写入工作区文件（需要当前会话有可用 workspace），上下文只留文件路径，模型需要时再读取。
* 与下方「平台侧工具结果字符兜底上限」的关系（实际执行顺序）：
  1. 工具结果先经平台字符兜底：超过该字符上限的部分直接截断、不写文件；
  2. 未超过字符兜底的内容，再按本项 token 上限判断是否卸载写文件。
* 本项调小（如 16k）：更早卸载、上下文更省，但模型可能更频繁读文件；调大（如 128k）：更多内容直接进上下文，token 成本与窗口压力更大。
* 有效范围 1k ~ 1000k token（精确正整数 1000 ~ 1000000），只填正整数。`,

    'tool_result_hard_max_chars': `【平台侧工具结果字符兜底上限】
单个工具结果进入模型上下文前，平台最多保留多少字符，默认 1000k（100 万）。

* 本项只控制**平台这一层的字符兜底**：工具结果转成文本后，若长度超过这里填的字符数，平台直接保留开头并标「输出已截断」，尾部丢弃，**不会写文件**。
* 在这之后，AgentScope 还会按 **token** 再判断一次：单条工具结果超过上方配置的 token 上限（默认 65536 token）时，保留前段并把尾部写入工作区文件，上下文里给出文件路径，模型可以再读取。
* 两道闸门相互独立、按顺序生效：
  - 本项：平台字符兜底，先截断，默认 1000k；
  - AgentScope：token 上限，默认 65536 token，可在上方「AgentScope 单条工具结果 token 上限」调整，**不由本项控制**（两者单位也不同）。
* 本项只适用于平台包装的工具（MCP / API / 脚本 / 内置）；AgentScope 原生工具（如 Read / Grep / Bash）不经过这道字符兜底。
* 默认设置下，达到 AgentScope token 阈值但不超过本项字符上限的超长结果，会由 AgentScope 保留前段并写文件保存尾部；超过本项字符上限的部分，平台先截掉且不写文件。
* 调小（如 100k）：更容易触发平台截断、尾部丢失；一般不建议低于默认值。
* 调大：可容纳更大的工具返回，但异常大结果在框架处理前占用的内存/状态也更大（事件流也会携带全文）。
* 有效范围 200 ~ 10000k（精确正整数 200 ~ 10000000），只填正整数。`,

    'agent_context_llm_summary_enabled': '是否用当前会话模型对超长历史做语义摘要（LLM 智能摘要）；若模型摘要失败或超时，系统将自动降级为确定性首末尾摘录，保证对话稳定性。',

    'skill_catalog_max_chars': `【技能目录总字符预算】
每轮 system prompt 的 [Available Skills Catalog] 的整个文本上限，默认 4000 字符（含标题、条目与末尾提示）。

* 预算裁剪顺序固定：先保每条技能的「名称 + skill_id」，再用剩余预算回填 description；不会留下半截条目。
* 调小：更省 system prompt，但目录可能提前变成「仅名称」，或提示模型用 list_available_skills(keyword=...) 搜索。
* 调大：一次能看到更多技能细节，但会占用上下文预算并增加首轮 token。
* 有效范围 800 ~ 20000；只填正整数。`,

    'skill_catalog_desc_chars': `【单条描述上限】
目录里每条技能 description 最多保留多少字符，默认 100（范围 20 ~ 500）。

* 超过后按字符截断并在末尾加省略号，上限包含省略号本身；不影响技能名称和 skill_id。
* 调小：目录更紧凑；调大：模型仅凭目录更容易判断是否该读这份技能，但会占用下面的总字符预算。
* 只截目录里的展示描述，不改 SKILL.md 全文；模型调用 read_skill_instruction 后仍读完整内容。`,

    'skill_catalog_max_entries': `【最多列出条数】
本轮技能目录最多展示多少条技能，默认 50（范围 1 ~ 200）。

* 超出的技能会显示「另有 N 个未列出」，并提示模型用 list_available_skills(keyword=...) 搜索；未列出不等于不存在。
* 实际可列条数还受「技能目录总字符预算」约束；两个上限谁先到谁生效。
* 调小：目录更短、更省 token；调大：更多技能能直接看到，但通常在总字符预算下会先压缩单条描述。`,

    'sandbox_policy': `安全沙箱执行策略：
* local（默认）：Bash / 文件工具在宿主机扩展进程内直接执行，性能最好，但代码运行在宿主机上。
* docker：在 Docker 容器内执行。首次使用或基础镜像变更时，系统会自动构建并启动容器；每个用户的容器工作区固定挂载到该用户自己的平台工作区目录。
* k8s：在 Kubernetes 原生 Pod 内执行，适用于云原生分布式生产环境，支持共享 PVC 与独立动态卷隔离。
* e2b：在 E2B 云端沙箱内执行。需在下方填写 API Key 或配置 E2B_API_KEY 环境变量。
* ssh：在 SSH 远程主机上执行。平台所在主机通过 ssh 连接下方指定的远程主机，把远程目录作为沙箱工作区；支持密码（依赖 sshpass）与私钥两种认证。
注意：不同策略有各自的配置项，仅在切换到对应策略时生效。`,
    'sandbox_k8s_existing_pvc': `【参数作用】
用于决定 Kubernetes 沙箱 Pod 的 /workspace 是「共享平台数据卷中的用户工作区（推荐，与 Docker 沙箱一致）」还是「为每个工作区动态申请全新独立临时卷（相互隔离，但沙箱内看不到用户工作区）」。

【可以为空吗？】
可以为空，且**留空是推荐用法**。

【留空（默认处理）时的行为】
* 模式：自动探测共享模式。
* 行为：平台自动读取自身 Pod 的存储配置，探测出自身数据目录（/app/data）背后的 PVC，并共享该卷中的用户工作区，因此**无需手工填写任何 PVC 名称**，也兼容自定义 PVC 名的部署。
* 探测失败时（例如平台未运行在 Kubernetes 中、数据目录不是 PVC）：安全回退为动态独立临时卷，并在日志与「校验 K8s 集群与 RBAC 权限」结果中给出提醒。

【想强制使用独立临时卷（强隔离）？】
* 填写 none（也支持 disabled/off/false/-）：平台为每个工作区动态申请独立 PVC，会话结束按 sandbox_k8s_delete_pvc_on_close 回收；此模式下沙箱内 /workspace 看不到用户工作区。

【要显式指定某个共享 PVC？】
* 格式要求：填写 Kubernetes 集群目标命名空间（默认与平台同命名空间 nanzi-ai-agent）中【已存在的 PVC 资源名称】。
* 填写示例：nanzi-ai-agent-data（平台主 PVC）或 my-shared-pvc。
* [WARN] 注意：仅填写标准的 K8s 资源名（纯字母、数字、短横线），不要写成路径（例如不要加 / 或 /app/data）。
* [WARN] 注意：PVC 是命名空间级资源，沙箱命名空间必须与平台同命名空间才能引用该 PVC；否则沙箱 Pod 会因找不到 PVC 而长期 Pending。

【最终会生成和挂载什么路径？】
1. 沙箱容器内路径：固定挂载为沙箱 Pod 内部的 /workspace。
2. 底层 PVC 物理子路径：平台通过 Kubernetes 原生 subPath 机制，自动将卷内的相对路径 agent_workspaces/{sandbox_user_key} 映射挂入沙箱，使沙箱内 /workspace 即为该用户完整工作区（与 Docker 沙箱一致）。
3. 安全隔离防越权：沙箱只能读写该用户自己的专属子目录，绝不会访问整块共享 PVC 的根目录或其他用户的数据；若为未认证/匿名用户，平台会前置拦截禁止挂载共享卷。
4. 公共文档只读共享：若平台配置了公共知识库文档，底层卷内的 docs 目录会自动以只读模式（readOnly: true）挂载至沙箱内的 /workspace/public/docs。`,
    'sandbox_k8s_storage_class': `【参数作用】
指定动态创建独立专属 PVC 时所使用的 Kubernetes 存储类（StorageClass）。

【生效前提】
[WARN] 仅在沙箱回退为「动态独立卷」模式时生效：即上方 sandbox_k8s_existing_pvc 填了 none（强制独立临时卷），或留空但平台数据卷自动探测失败。若已共享平台/已有 PVC，则此配置项会被自动忽略。

【可以为空吗？】
可以为空（默认留空）。

【留空（默认处理）时的行为】
平台在向 Kubernetes API 发起创建 PVC 请求时，不指定 storageClassName；Kubernetes 集群会自动选用集群管理员标记为 (default) 的默认 StorageClass 进行存储动态供给。

【不留空时，填什么格式？】
* 格式要求：填写集群中已存在的 StorageClass 名称。可在 K8s 运维终端通过 kubectl get sc 命令查询。
* 填写示例：
  - 本地轻量集群：local-path、nfs-client、openebs-hostpath
  - AWS EKS：gp3、gp2
  - 阿里云 ACK：alicloud-disk-topology、alicloud-disk-ssd
  - 腾讯云 TKE：cbs
* 适用场景：集群中没有配置默认 StorageClass，或者希望沙箱使用特定高性能 SSD 磁盘池时填写。`,
    'sandbox_ssh_private_key': `【SSH 私钥认证核心原理】
平台作为 SSH 客户端，通过密钥（ssh -i 临时受限文件）免密登录目标 Linux 服务器，在远端沙箱工作区（默认 /workspace）下执行 Agent 的各类 Bash、代码运行及排障工具。

【步骤一：在本地或运维终端生成免密私钥对（推荐 Ed25519）】
[WARN] 核心要求：沙箱连接由后台自动化批处理非交互运行，私钥必须为【无密码保护（No Passphrase）】！
在终端执行以下命令生成专属密钥对（-N "" 即代表无密码）：
ssh-keygen -t ed25519 -N "" -f ~/.ssh/nanzi_sandbox_key

执行后将在 ~/.ssh 目录下生成两个文件：
1. nanzi_sandbox_key（私钥，需保密，配置到本平台）
2. nanzi_sandbox_key.pub（公钥，需信任，追加到远端主机）

【步骤二：配置远程目标主机（信任公钥）】
将公钥追加到目标服务器对应用户的 ~/.ssh/authorized_keys 中（一行命令完成）：
cat ~/.ssh/nanzi_sandbox_key.pub | ssh -p <端口> <用户名>@<主机IP> "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"

【步骤三：将私钥内容配置到本平台】
1. 在本地终端查看私钥全文（必须包含 BEGIN 和 END 首尾标记）：
   cat ~/.ssh/nanzi_sandbox_key
2. 将输出的完整文本（形如 -----BEGIN OPENSSH PRIVATE KEY----- ... -----END OPENSSH PRIVATE KEY-----）复制并粘贴到下方的输入框中；
3. 点击输入框右上角的【规范换行】按钮，平台会自动展开转义字符并规整换行；
4. 点击该分组底部的【测试连接】按钮验证连通性。

【常见错误与排障提示】
1. Load key invalid format：
   - 常见原因 A：误把公钥（以 ssh-ed25519 或 ssh-rsa 开头）当作私钥粘贴；
   - 常见原因 B：私钥设置了 Passphrase（密码保护），请重新生成无密码的私钥；
   - 常见原因 C：复制时丢失了末尾换行符或缺少首尾 BEGIN/END 标识。
2. Permission denied (publickey)：
   - 检查远端主机对应用户的 ~/.ssh 权限是否为 700，authorized_keys 权限是否为 600；
   - 检查远端 /etc/ssh/sshd_config 中的 PubkeyAuthentication 是否设置为 yes。`,
    'agent_max_iterations': `【这个上限管什么】
智能体一轮里最多「思考 → 调用工具 → 再思考」多少次，到顶就强制收尾、把已有结果交给用户。

* 调小：能防死循环烧 Token，但多步任务会被中途截断（表现是「答到一半就停了」）。
* 调大：给复杂任务留余量，代价是模型可能绕圈、白花 Token。

经验区间 10-20：默认值足够跑常规多工具任务，只在确有多步长任务时才往上调。`,
    'data_api_timeout_seconds': `【为什么不是越大越好】
平台调用「数据查数接口」等待 SQL 结果的上限。

* 慢查询、大表聚合、跨库联表容易超过默认值；
* 但接口前面通常还有网关 / 反向代理，它们往往先超时——平台还在等、网关已经断了，
  用户看到的是「查数失败」，而日志里两处超时时间对不上。

调大时请把网关侧超时一起放大。`,
    'intent_recognition_prompt': `【改动会影响所有会话】
意图识别阶段的系统提示词：模型据此判断「用户想干什么」，再决定路由到哪个智能体。

* 改完请用几条典型问法验证路由结果，尤其是相近意图的两三个智能体；
* 这里只描述「怎么判断意图」，各智能体的能力边界写在它们自己的提示词里。`,
    'router_system_prompt': `【候选变了就要同步】
智能路由器的系统提示词（泛化语义匹配版）：描述各个候选智能体分别适合什么场景。

* 新增或下线智能体后要同步更新，否则新智能体可能永远选不中；
* 描述要写「用户会怎么问」，而不是照抄智能体名称。`,
    'audit_log_retention_days': `【保留期与磁盘的取舍】
系统审计日志与智能体步骤 Trace 的保留天数，超期分区会被整月清理。

* Trace 体积随时间线性增长，保留期越长占用的库越大；
* 除合规要求外，只保留排障需要的时间窗即可。`,
    'chatbi_sample_top_k': `【条数 × 注入成本】
ChatBI 优质案例检索返回的条数：越多参考越充分，但注入 Prompt 的 Token 也越多。

* 案例质量比数量重要：先保证沉淀的案例正确，再考虑调大；
* 调大后留意首字延迟与单轮成本的变化。`,
}

const getCategoryTip = (key: string) => {
  // sandbox_policy 的说明随运行环境（宿主机 / 容器内）变化，不能进静态表
  if (key === 'sandbox_policy') return sandboxPolicyTip.value
  return CONFIG_TIPS[key] || ''
}

const sshPrivateKeySetupCommand = computed(() => {
  const host = findConfigItemByKey('sandbox_ssh_host')?.value || '103.79.25.80'
  const port = findConfigItemByKey('sandbox_ssh_port')?.value || '22'
  const user = findConfigItemByKey('sandbox_ssh_user')?.value || 'root'
  return `cat ~/.ssh/nanzi_sandbox_key.pub | ssh -p ${port} ${user}@${host} "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"`
})

const copySshSetupCommand = async () => {
  try {
    await copyToClipboard(sshPrivateKeySetupCommand.value)
    showToast('已复制远程公钥配置命令到剪贴板', 'success')
  } catch {
    showToast('复制失败，请手动选中复制', 'error')
  }
}

const copySshKeygenCommand = async () => {
  try {
    await copyToClipboard('ssh-keygen -t ed25519 -N "" -f ~/.ssh/nanzi_sandbox_key')
    showToast('已复制密钥生成命令到剪贴板', 'success')
  } catch {
    showToast('复制失败，请手动选中复制', 'error')
  }
}

const openDatasetSelector = (item: ConfigItem) => {
    workingConfigItem.value = item

    // 根据 item.key 查找对应的 api_url 和 api_key
    let urlKey = 'knowledge_ragflow_api_url'
    let tokenKey = 'knowledge_ragflow_api_key'
    if (item.key === 'ragflow_dataset_ids') {
        urlKey = 'ragflow_api_url'
        tokenKey = 'ragflow_api_key'
    }

    let currentUrl = ''
    let currentKey = ''
    for (const list of Object.values(configGroups.value)) {
        const uItem = list.find(x => x.key === urlKey)
        if (uItem) currentUrl = uItem.value || ''
        const kItem = list.find(x => x.key === tokenKey)
        if (kItem) currentKey = kItem.value || ''
    }

    datasetSelectorUrl.value = currentUrl
    // 如果是掩码，传递空字符串，让后端自动读取数据库中的真实密钥
    datasetSelectorKey.value = currentKey.includes('****') ? '' : currentKey

    showRagSelector.value = true
}

const chatbiKbTesting = ref(false)
const testChatBiKb = async (item: ConfigItem) => {
  chatbiKbTesting.value = true
  try {
    const response = await axios.post(`/api/portal/system/test-connection/chatbi_kb`)
    const data = response.data
    if (data.status === 'success') {
      showToast('测试连接成功，已确保知识库 ID 正常', 'success')
      if (data.message && data.message.includes('ID:')) {
        const parts = data.message.split('ID:')
        const newId = parts[1].trim()
        if (newId) {
          item.value = newId
        }
      }
    } else {
      showToast(`测试连接失败: ${data.message}`, 'error')
    }
  } catch (error: any) {
    const msg = error.response?.data?.detail || error.message
    showToast(`测试请求失败: ${msg}`, 'error')
  } finally {
    chatbiKbTesting.value = false
  }
}

const globalEmbedTesting = ref(false)
const globalEmbedTestResult = ref<{
  ok: boolean
  ms: number
  dimensions?: number | null
  message?: string
} | null>(null)
const embedSource = ref<EmbedConfigSource>('registry')
const embedSourceTouched = ref(false)
const embedSourceUnresolved = computed(
  () =>
    !embeddingModelsLoaded.value
    && !normalizeStoredEmbedSource(originalConfigs.value?.[EMBED_SOURCE_CONFIG_KEY]),
)
const selectedEmbedModelId = ref('')
const manualEmbedDraft = ref<{ url: string; key: string; model: string } | null>(null)
const embeddingModelsForConfig = computed(() =>
  models.value.filter((m) => m.type === 'embedding' && m.is_active)
)
const selectedEmbedModel = computed(
  () => embeddingModelsForConfig.value.find((m) => m.id === selectedEmbedModelId.value) || null,
)
const isCurrentEmbedLegacyImplicit = computed(() => {
  const modifiedEmbedKeys = [EMBED_SOURCE_CONFIG_KEY, 'embed_api_url', 'embed_api_key', 'embed_model_name'].filter(
    (k) => isConfigItemModified(k),
  )
  return isLegacyImplicitEmbedSource({
    storedSource: originalConfigs.value[EMBED_SOURCE_CONFIG_KEY],
    embedSourceTouched: embedSourceTouched.value,
    modifiedKeys: modifiedEmbedKeys,
  })
})
const selectedEmbedModelAuth = computed(() =>
  selectedEmbedModel.value
    ? describeEmbedModelAuth(selectedEmbedModel.value, { strict: !isCurrentEmbedLegacyImplicit.value })
    : null,
)
const EMBED_PROVIDER_LABELS: Record<string, { label: string; badge: string; color: string }> = {
  openai: { label: 'OpenAI', badge: 'AI', color: '#111827' },
  azure: { label: 'Azure OpenAI', badge: 'AZ', color: '#2563eb' },
  deepseek: { label: 'DeepSeek', badge: 'DS', color: '#2563eb' },
  kimi: { label: 'Kimi', badge: 'K', color: '#7c3aed' },
  zhipu: { label: '智谱 AI', badge: 'GLM', color: '#0f766e' },
  siliconflow: { label: '硅基流动', badge: 'SF', color: '#ea580c' },
  dashscope: { label: '阿里云百炼', badge: 'Q', color: '#0891b2' },
  volcengine: { label: '火山引擎', badge: 'ARK', color: '#f95738' },
  ollama: { label: 'Ollama', badge: 'OL', color: '#374151' },
  other: { label: 'OpenAI 兼容服务', badge: 'API', color: '#64748b' },
}
const embedProviderMeta = (provider?: string) =>
  EMBED_PROVIDER_LABELS[String(provider || '').toLowerCase()] || { label: provider || '自定义', badge: 'API', color: '#64748b' }

const syncEmbedSourceFromLoaded = () => {
  if (embedSourceTouched.value) return
  const sourceItem = findConfigItemByKey(EMBED_SOURCE_CONFIG_KEY)
  const urlItem = findConfigItemByKey('embed_api_url')
  const keyItem = findConfigItemByKey('embed_api_key')
  const modelItem = findConfigItemByKey('embed_model_name')
  if (!urlItem && !modelItem) return
  const storedSource = normalizeStoredEmbedSource(sourceItem?.value)
  // 模型列表还没加载成功时不能当作“一个模型都没有”，否则 legacy 会被误推成 manual。
  if (!embeddingModelsLoaded.value && !storedSource) return
  const resolved = resolveInitialEmbedSource({
    storedSource: sourceItem?.value,
    embedModelName: modelItem?.value,
    embedApiUrl: urlItem?.value,
    embedApiKey: keyItem?.value,
    models: embeddingModelsForConfig.value,
  })
  embedSource.value = resolved.source
  selectedEmbedModelId.value = resolved.matchedModelId
  manualEmbedDraft.value = {
    url: urlItem?.value || '',
    key: keyItem?.value || '',
    model: modelItem?.value || '',
  }
}

watch(embeddingModelsForConfig, (list) => {
  if (selectedEmbedModelId.value && !list.some((m) => m.id === selectedEmbedModelId.value)) {
    selectedEmbedModelId.value = ''
  }
  syncEmbedSourceFromLoaded()
})
/** 多模态类型标识：各供应商登记方式不一（multimodal / vision / image2text），
 *  类型清单已收敛到 utils/modelSelect（模型下拉也在用），此处不再各留一份。 */
const isMultimodalModel = (m: { type?: string }) => isMultimodalModelType(m.type)
const multimodalModelsForConfig = computed(() =>
  models.value.filter((m) => isMultimodalModel(m) && m.is_active)
)
const sttModelsForConfig = computed(() =>
  models.value.filter((m) => m.type === 'stt' && m.is_active)
)
/** 默认大模型候选：除 `llm` 外一并放行多模态模型。
 *
 * GPT-4o、Qwen-VL 这类多模态模型本身具备文本对话能力，常被直接用作平台默认底座；
 * 此前只列 `type === 'llm'`，导致它们在「默认大模型」下拉里根本选不到。
 */
const llmModelsForConfig = computed(() =>
  models.value.filter((m) => m.is_active && (m.type === 'llm' || isMultimodalModel(m)))
)

const findConfigItemByKey = (key: string): ConfigItem | null => {
  for (const list of Object.values(configGroups.value)) {
    const item = list.find((x) => x.key === key)
    if (item) return item
  }
  return null
}

const legacyEmbedConnectionEdited = computed(() => {
  if (embedSourceTouched.value) return false
  if (normalizeStoredEmbedSource(originalConfigs.value[EMBED_SOURCE_CONFIG_KEY])) return false
  return [EMBED_SOURCE_CONFIG_KEY, ...EMBED_MANUAL_ONLY_KEYS].some((key) =>
    isConfigItemModified(key),
  )
})

/**
 * 测试结果只在与当前表单连接上下文一致时有效。
 * 修改 URL / Key / 模型名 / 来源，或模型管理里的凭据状态变化，都必须立即让结果失效，
 * 否则旧实测维度仍可被“采用”进 embed_dimensions。
 */
const embedTestConnectionSignature = computed(() => JSON.stringify({
  source: embedSource.value,
  legacyImplicit: isCurrentEmbedLegacyImplicit.value,
  modelId: selectedEmbedModelId.value,
  url: String(findConfigItemByKey('embed_api_url')?.value || '').trim(),
  key: String(findConfigItemByKey('embed_api_key')?.value || '').trim(),
  modelName: String(findConfigItemByKey('embed_model_name')?.value || '').trim(),
  registryModel: selectedEmbedModel.value
    ? {
        id: selectedEmbedModel.value.id,
        model_id: selectedEmbedModel.value.model_id,
        provider: selectedEmbedModel.value.provider || '',
        type: selectedEmbedModel.value.type || '',
        api_base_url: selectedEmbedModel.value.api_base_url || '',
        has_api_key: Boolean(selectedEmbedModel.value.has_api_key),
        api_key_credential_id: selectedEmbedModel.value.api_key_credential_id || '',
        api_key_credential_status: selectedEmbedModel.value.api_key_credential_status || '',
        has_credential_ref: Boolean(selectedEmbedModel.value.has_credential_ref),
      }
    : null,
}))
let embedTestRequestSeq = 0
watch(embedTestConnectionSignature, () => {
  embedTestRequestSeq += 1
  if (globalEmbedTesting.value) globalEmbedTesting.value = false
  if (globalEmbedTestResult.value) globalEmbedTestResult.value = null
}, { flush: 'sync' })

// 手动模型名被改掉后，之前的 registry 选择 id 就不再代表当前输入；切回模型管理时必须按当前名称重选。
watch(
  () => findConfigItemByKey('embed_model_name')?.value,
  (next, previous) => {
    if (
      next !== previous
      && embedSource.value === 'manual'
      && (embedSourceTouched.value || isConfigItemModified('embed_model_name'))
    ) {
      selectedEmbedModelId.value = ''
    }
  },
)

type RagflowConnectionResult = {
  status: 'success' | 'error'
  message: string
  datasetCount?: number
}

const ragflowConnectionTesting = ref(false)
const ragflowConnectionResult = ref<RagflowConnectionResult | null>(null)
const ragflowApiUrl = computed(() => findConfigItemByKey('ragflow_api_url')?.value ?? '')
const ragflowApiKey = computed(() => findConfigItemByKey('ragflow_api_key')?.value ?? '')
const ragflowTestDisabled = computed(() => {
  const hasApiKey = ragflowApiKey.value.trim().length > 0
  const hasSavedApiKey = ragflowApiKey.value.includes('****')
  return !canSave ||
    metadataProvider.value !== 'ragflow' ||
    !ragflowApiUrl.value.trim() ||
    (!hasApiKey && !hasSavedApiKey)
})

const clearRagflowConnectionResult = () => {
  ragflowConnectionResult.value = null
}

watch(
  [metadataProvider, ragflowApiUrl, ragflowApiKey],
  clearRagflowConnectionResult
)

const testRagflowMetadataConnection = async () => {
  if (ragflowConnectionTesting.value || ragflowTestDisabled.value) return

  const apiUrl = ragflowApiUrl.value.trim()
  const apiKey = ragflowApiKey.value.trim()
  const useSavedApiKey = apiKey.includes('****')

  ragflowConnectionTesting.value = true
  ragflowConnectionResult.value = null
  try {
    const response = await axios.post('/api/portal/system/test-connection/ragflow_metadata', {
      ragflow_api_url: apiUrl,
      ragflow_api_key: useSavedApiKey ? '' : apiKey,
      use_saved_api_key: useSavedApiKey,
    })
    const data = response.data || {}
    const success = data.status === 'success'
    ragflowConnectionResult.value = {
      status: success ? 'success' : 'error',
      message: data.message || (success ? 'RAGFlow 连接成功' : '连接失败'),
      datasetCount: data.dataset_count,
    }
    showToast(
      success ? 'RAGFlow 连接测试成功' : `RAGFlow 连接测试失败：${data.message || '未知错误'}`,
      success ? 'success' : 'error'
    )
  } catch (error: any) {
    const message = error.response?.data?.detail || error.message || '未知错误'
    ragflowConnectionResult.value = {
      status: 'error',
      message: `连接失败：${message}`,
    }
    showToast(`RAGFlow 连接测试失败：${message}`, 'error')
  } finally {
    ragflowConnectionTesting.value = false
  }
}

type RemoteSqlConnectionResult = {
  status: 'success' | 'error'
  message: string
}

const remoteSqlConnectionTesting = ref(false)
const remoteSqlConnectionResult = ref<RemoteSqlConnectionResult | null>(null)
const externalSqlApiUrl = computed(() => findConfigItemByKey('external_sql_api_url')?.value ?? '')
const externalSqlApiKey = computed(() => findConfigItemByKey('external_sql_api_key')?.value ?? '')
const externalSqlDataSource = computed(() => findConfigItemByKey('external_sql_data_source')?.value ?? '')
const remoteSqlTestDisabled = computed(() => {
  const apiKey = externalSqlApiKey.value.trim()
  return !canSave ||
    sqlExecutionMode.value !== 'remote' ||
    !externalSqlApiUrl.value.trim() ||
    (!apiKey && !apiKey.includes('****')) ||
    !externalSqlDataSource.value.trim()
})

watch(
  [sqlExecutionMode, externalSqlApiUrl, externalSqlApiKey, externalSqlDataSource],
  () => { remoteSqlConnectionResult.value = null }
)

const testRemoteSqlConnection = async () => {
  if (remoteSqlConnectionTesting.value || remoteSqlTestDisabled.value) return

  const apiUrl = externalSqlApiUrl.value.trim()
  const apiKey = externalSqlApiKey.value.trim()
  const useSavedApiKey = apiKey.includes('****')

  remoteSqlConnectionTesting.value = true
  remoteSqlConnectionResult.value = null
  try {
    const response = await axios.post('/api/portal/system/test-connection/remote_sql', {
      external_sql_api_url: apiUrl,
      external_sql_api_key: useSavedApiKey ? '' : apiKey,
      external_sql_data_source: externalSqlDataSource.value.trim(),
      use_saved_external_sql_api_key: useSavedApiKey,
    })
    const data = response.data || {}
    const success = data.status === 'success'
    remoteSqlConnectionResult.value = {
      status: success ? 'success' : 'error',
      message: data.message || (success ? '远程 SQL 连接成功' : '连接失败'),
    }
    showToast(
      success ? '远程 SQL 连接测试成功' : `远程 SQL 连接测试失败：${data.message || '未知错误'}`,
      success ? 'success' : 'error'
    )
  } catch (error: any) {
    const message = error.response?.data?.detail || error.message || '未知错误'
    remoteSqlConnectionResult.value = { status: 'error', message: `连接失败：${message}` }
    showToast(`远程 SQL 连接测试失败：${message}`, 'error')
  } finally {
    remoteSqlConnectionTesting.value = false
  }
}

const sandboxConnectionConfigKeys: Record<'e2b' | 'ssh', string[]> = {
  e2b: [
    'sandbox_e2b_api_key',
    'sandbox_e2b_template',
    'sandbox_e2b_timeout_seconds',
  ],
  ssh: [
    'sandbox_ssh_host',
    'sandbox_ssh_port',
    'sandbox_ssh_user',
    'sandbox_ssh_auth_type',
    'sandbox_ssh_password',
    'sandbox_ssh_private_key',
    'sandbox_ssh_remote_workdir',
  ],
}

// --- SSH 沙箱私钥文本域与格式校验逻辑 ---
interface SshKeyValidationResult {
  status: 'empty' | 'valid' | 'invalid' | 'public_key' | 'masked'
  message: string
  keyType?: string
  lineCount: number
}

const sshPrivateKeyExampleExpanded = ref(false)
const sshPrivateKeyCopied = ref(false)
const sshPrivateKeyFocused = ref(false)

const validateSshPrivateKey = (keyContent: string | undefined): SshKeyValidationResult => {
  if (!keyContent || !keyContent.trim()) {
    return {
      status: 'empty',
      message: '尚未填写私钥内容（当认证方式为「私钥认证」时必填）',
      lineCount: 0,
    }
  }

  const trimmed = keyContent.trim()
  const lines = trimmed.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)

  // 0. 检查是否为服务端保存后脱敏回显的掩码值（如包含 ****）
  if (trimmed.includes('****')) {
    return {
      status: 'masked',
      message: '私钥已在服务端安全保存，当前展示脱敏掩码',
      lineCount: lines.length,
    }
  }

  // 1. 检查是否误填为 SSH 公钥 (例如: ssh-rsa AAAAB3NzaC1yc2EA..., ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA..., ecdsa-sha2-nistp256 AAAAE2VjZHNh...)
  const publicKeyPrefixes = [
    'ssh-rsa',
    'ssh-ed25519',
    'ssh-dss',
    'ecdsa-sha2-nistp256',
    'ecdsa-sha2-nistp384',
    'ecdsa-sha2-nistp521',
    'sk-ssh-ed25519@openssh.com',
    'sk-ecdsa-sha2-nistp256@openssh.com',
  ]
  if (publicKeyPrefixes.some((prefix) => trimmed.startsWith(prefix))) {
    return {
      status: 'public_key',
      message: '检测到当前填入的是公钥（Public Key）！此处必须填入用于登录的私钥（Private Key）。',
      lineCount: lines.length,
    }
  }

  // 2. 检查标准私钥标识
  const beginMatch = trimmed.match(/-----BEGIN ([A-Z0-9 ]+ )?PRIVATE KEY-----/)
  const endMatch = trimmed.match(/-----END ([A-Z0-9 ]+ )?PRIVATE KEY-----/)

  if (!beginMatch && !endMatch) {
    return {
      status: 'invalid',
      message: '缺少标准私钥首尾标记（需以 -----BEGIN ... PRIVATE KEY----- 开头，以 -----END ... PRIVATE KEY----- 结尾）',
      lineCount: lines.length,
    }
  }

  if (!beginMatch) {
    return {
      status: 'invalid',
      message: '缺少私钥起始标记（如 -----BEGIN OPENSSH PRIVATE KEY-----）',
      lineCount: lines.length,
    }
  }

  if (!endMatch) {
    return {
      status: 'invalid',
      message: '缺少私钥结束标记（如 -----END OPENSSH PRIVATE KEY-----），请确保完整复制且未被截断',
      lineCount: lines.length,
    }
  }

  const keyType = beginMatch[1]?.trim() || 'OPENSSH/PEM'

  if (lines.length < 3) {
    return {
      status: 'invalid',
      message: '私钥行数不足，请确保完整复制且未丢失内部换行符',
      keyType,
      lineCount: lines.length,
    }
  }

  if (keyType.includes('ENCRYPTED')) {
    return {
      status: 'valid',
      keyType,
      message: `检测到带密码保护的私钥（${keyType}）。注意：平台目前仅支持无密码保护（无 Passphrase）的私钥用于自动化登录。`,
      lineCount: lines.length,
    }
  }

  return {
    status: 'valid',
    keyType,
    message: `私钥格式正确（${keyType} 格式，共 ${lines.length} 行）`,
    lineCount: lines.length,
  }
}

const sshPrivateKeyExampleTemplate = `-----BEGIN OPENSSH PRIVATE KEY-----
b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW
QyNTUxOQAAACD6xQ...（此处替换为您的真实私钥 Base64 编码内容）...
-----END OPENSSH PRIVATE KEY-----`

const copySshPrivateKeyExample = async () => {
  try {
    await copyToClipboard(sshPrivateKeyExampleTemplate)
    sshPrivateKeyCopied.value = true
    showToast('已复制 OpenSSH 标准私钥示例到剪贴板', 'success')
    setTimeout(() => {
      sshPrivateKeyCopied.value = false
    }, 2500)
  } catch {
    showToast('复制失败，请手动选择复制', 'error')
  }
}

const normalizeSshKeyString = (val: string | undefined): string => {
  if (!val) return ''
  let text = val.trim()
  if ((text.startsWith('"') && text.endsWith('"')) || (text.startsWith("'") && text.endsWith("'"))) {
    text = text.slice(1, -1).trim()
  }
  // 替换字面量 \\n
  if (text.includes('\\n')) {
    text = text.replace(/\\r\\n/g, '\n').replace(/\\n/g, '\n')
  } else {
    text = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  }

  // 如果包含 BEGIN 和 END 但都在单行（换行被替换成了空格），尝试重新切行
  if (!text.includes('\n')) {
    const match = text.match(/(-----BEGIN [A-Z0-9 ]+?PRIVATE KEY-----)(.+?)(-----END [A-Z0-9 ]+?PRIVATE KEY-----)/)
    if (match && match[1] && match[2] && match[3]) {
      const header = match[1].trim()
      const body = match[2].trim()
      const footer = match[3].trim()
      const parts = body.split(/\s+/).filter(Boolean)
      const lines: string[] = []
      for (const p of parts) {
        if (p.length > 64) {
          for (let i = 0; i < p.length; i += 64) {
            lines.push(p.slice(i, i + 64))
          }
        } else {
          lines.push(p)
        }
      }
      text = [header, ...lines, footer].join('\n')
    }
  }

  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean)
  return lines.join('\n') + (lines.length ? '\n' : '')
}

const normalizeSshPrivateKey = (item: ConfigItem) => {
  if (!item.value) return
  const normalized = normalizeSshKeyString(item.value)
  item.value = normalized.trim()
  showToast('已完成私钥首尾空行与换行规整', 'success')
}

const testSandboxConnection = async (policy: 'e2b' | 'ssh') => {
  // 入口已按 canSave 隐藏，这里再守一道，避免无权限时创建真实沙箱
  if (!canSave) return
  if (sandboxConnectionTesting.value) return

  const values = Object.fromEntries(
    sandboxConnectionConfigKeys[policy].map((key) => [
      key,
      findConfigItemByKey(key)?.value ?? '',
    ])
  )

  if (policy === 'ssh') {
    const authType = values.sandbox_ssh_auth_type || 'password'
    if (authType === 'password') {
      if (!sandboxSshHasSshpass.value) {
        showToast('无法发起测试：平台后端环境未安装 sshpass 工具，密码认证不可用。请在服务端安装或改用私钥认证。', 'error')
        return
      }
      if (!values.sandbox_ssh_password || !values.sandbox_ssh_password.trim()) {
        showToast('无法发起测试：当前为密码认证方式，但尚未填写 SSH 密码', 'error')
        return
      }
    } else if (authType === 'key' || authType === 'private_key') {
      const rawKey = values.sandbox_ssh_private_key
      const normalizedKey = normalizeSshKeyString(rawKey)
      values.sandbox_ssh_private_key = normalizedKey
      const keyItem = findConfigItemByKey('sandbox_ssh_private_key')
      if (keyItem && normalizedKey.trim() && keyItem.value !== normalizedKey.trim()) {
        keyItem.value = normalizedKey.trim()
      }
      const validation = validateSshPrivateKey(normalizedKey)
      if (validation.status === 'empty') {
        showToast('无法发起测试：当前为私钥认证方式，但尚未填写私钥内容', 'error')
        return
      }
      if (validation.status === 'public_key') {
        showToast('无法发起测试：检测到填入的是公钥而非私钥，请更换为私钥内容', 'error')
        return
      }
      if (validation.status === 'invalid') {
        showToast(`无法发起测试：${validation.message}`, 'error')
        return
      }
    }
  }

  sandboxConnectionTesting.value = policy
  try {
    await axios.post(`/api/v1/admin/sandbox/${policy}/test-connection`, values)
    showToast(
      policy === 'e2b' ? 'E2B 沙箱连接测试成功' : 'SSH 沙箱连接测试成功',
      'success'
    )
  } catch (e: any) {
    const detail = e.response?.data?.detail || e.message || '未知错误'
    showToast(`连接测试失败：${detail}`, 'error')
  } finally {
    sandboxConnectionTesting.value = null
  }
}

// --- K8s Sandbox RBAC Checking Logic ---
const k8sChecking = ref(false)
const k8sCheckResult = ref<{
  ok: boolean
  message: string
  namespace?: string
  details?: {
    pods_create?: boolean
    pvc_create?: boolean
    [key: string]: any
  }
  suggestion?: string
} | null>(null)
const k8sRbacCommandCopied = ref(false)

const copyK8sRbacCommand = async () => {
  const cmd = 'kubectl apply -f k8s_deploy/sandbox-rbac.example.yaml'
  const ok = await copyToClipboard(cmd)
  if (ok) {
    k8sRbacCommandCopied.value = true
    showToast('RBAC 授权命令已复制到剪贴板', 'success')
    window.setTimeout(() => {
      k8sRbacCommandCopied.value = false
    }, 2000)
  } else {
    showToast('复制失败，请手动复制', 'error')
  }
}

const checkK8sRbac = async () => {
  // check-rbac 与保存配置同权（element:system:config_save），入口也按 canSave 隐藏
  if (!canSave) return
  if (k8sChecking.value) return
  k8sChecking.value = true
  k8sCheckResult.value = null
  try {
    const targetNs = findConfigItemByKey('sandbox_k8s_namespace')?.value?.trim() || undefined
    const res = await axios.post('/api/v1/admin/sandbox/k8s/check-rbac', null, {
      params: targetNs ? { namespace: targetNs } : {},
    })
    const data = res.data?.data || res.data
    k8sCheckResult.value = data
    if (data?.ok) {
      showToast(data.message || 'K8s 沙箱 RBAC 权限校验通过', 'success')
    } else {
      showToast(data.message || 'K8s 沙箱 RBAC 权限不足或未就绪', 'warning')
    }
  } catch (err: any) {
    const detail = err.response?.data?.detail || err.response?.data?.message || err.message || '请求失败'
    k8sCheckResult.value = {
      ok: false,
      message: `检测失败：${detail}`,
      suggestion: '请在集群中执行 kubectl apply -f k8s_deploy/sandbox-rbac.example.yaml 为平台 ServiceAccount 授权',
    }
    showToast(`校验请求失败：${detail}`, 'error')
  } finally {
    k8sChecking.value = false
  }
}

const applyEmbedRegistryModelToConfig = (model: Pick<AIModel, 'model_id' | 'api_base_url'>) => {
  const sourceItem = findConfigItemByKey(EMBED_SOURCE_CONFIG_KEY)
  const urlItem = findConfigItemByKey('embed_api_url')
  const keyItem = findConfigItemByKey('embed_api_key')
  const nameItem = findConfigItemByKey('embed_model_name')
  if (sourceItem) sourceItem.value = 'registry'
  if (urlItem) urlItem.value = (model.api_base_url || '').trim()
  if (nameItem) nameItem.value = model.model_id
  // 引用模型管理时清空手动覆盖的 Key，运行时统一按模型管理（含凭据中心）实时解析
  if (keyItem) keyItem.value = ''
}

const onSelectEmbedRegistryModel = (modelId: string) => {
  if (!canSave) return
  selectedEmbedModelId.value = modelId
  embedSourceTouched.value = true
  globalEmbedTestResult.value = null
  const model = embeddingModelsForConfig.value.find((m) => m.id === modelId)
  if (!model) return
  applyEmbedRegistryModelToConfig(model)
}

const switchEmbedSource = (next: EmbedConfigSource) => {
  if (!canSave) return
  if (next === 'registry' && embedSourceUnresolved.value) {
    showToast('Embedding 模型列表尚未加载成功，暂不能把当前配置确认为「从模型管理选择」', 'warning')
    return
  }
  if (embedSource.value === next) {
    // 存量空 source 下页面只是“推导”到了当前来源；用户点一次已激活的 tab
    // 也代表明确确认，必须允许之后保存连接字段时把来源显式固化。
    if (!normalizeStoredEmbedSource(originalConfigs.value[EMBED_SOURCE_CONFIG_KEY]) && !embedSourceTouched.value) {
      embedSourceTouched.value = true
      const sourceItem = findConfigItemByKey(EMBED_SOURCE_CONFIG_KEY)
      if (sourceItem) sourceItem.value = next
      if (next === 'registry' && selectedEmbedModel.value) {
        const urlItem = findConfigItemByKey('embed_api_url')
        const keyItem = findConfigItemByKey('embed_api_key')
        const nameItem = findConfigItemByKey('embed_model_name')
        manualEmbedDraft.value = {
          url: urlItem?.value || '',
          key: keyItem?.value || '',
          model: nameItem?.value || '',
        }
        // 存量空 embed_model_name 可能靠 bge-m3 推导命中模型管理，确认切入严格 registry
        // 时同步写入 model_id 与模型地址并清空旧手填密钥，避免落库成空模型名导致运行时报错。
        applyEmbedRegistryModelToConfig(selectedEmbedModel.value)
      }
      globalEmbedTestResult.value = null
    }
    return
  }
  const sourceItem = findConfigItemByKey(EMBED_SOURCE_CONFIG_KEY)
  const urlItem = findConfigItemByKey('embed_api_url')
  const keyItem = findConfigItemByKey('embed_api_key')
  const nameItem = findConfigItemByKey('embed_model_name')

  if (next === 'registry') {
    manualEmbedDraft.value = {
      url: urlItem?.value || '',
      key: keyItem?.value || '',
      model: nameItem?.value || '',
    }
    embedSource.value = 'registry'
    embedSourceTouched.value = true
    globalEmbedTestResult.value = null
    if (sourceItem) sourceItem.value = 'registry'
    const matched =
      matchRegisteredEmbedModel(embeddingModelsForConfig.value, nameItem?.value)
      || embeddingModelsForConfig.value.find((m) => m.id === selectedEmbedModelId.value)
      || embeddingModelsForConfig.value[0]
      || null
    if (matched) {
      selectedEmbedModelId.value = matched.id
      applyEmbedRegistryModelToConfig(matched)
    } else {
      selectedEmbedModelId.value = ''
    }
    return
  }

  embedSource.value = 'manual'
  embedSourceTouched.value = true
  globalEmbedTestResult.value = null
  if (sourceItem) sourceItem.value = 'manual'
  if (manualEmbedDraft.value) {
    if (urlItem) urlItem.value = manualEmbedDraft.value.url
    if (keyItem) keyItem.value = manualEmbedDraft.value.key
    if (nameItem) nameItem.value = manualEmbedDraft.value.model
  }
}

const adoptMeasuredEmbedDimensions = (dim: number) => {
  if (!globalEmbedTestResult.value?.ok || globalEmbedTestResult.value.dimensions !== dim) return
  const dimItem = findConfigItemByKey('embed_dimensions')
  if (!dimItem) return
  dimItem.value = String(dim)
  showToast(`已填入实测向量维度 ${dim}，请点击保存生效`, 'success')
}

const globalEmbedTestDisabled = computed(() => {
  if (!canSave || globalEmbedTesting.value) return true
  if (embedSource.value === 'registry') {
    if (embeddingModelsLoading.value || embeddingModelsLoadError.value) return true
    if (!selectedEmbedModel.value) return true
    if (selectedEmbedModelAuth.value?.blocked) return true
  }
  return false
})

const testGlobalEmbed = async () => {
  if (globalEmbedTestDisabled.value) return
  const requestSeq = ++embedTestRequestSeq
  const requestSignature = embedTestConnectionSignature.value
  globalEmbedTesting.value = true
  globalEmbedTestResult.value = null
  const startedAt = performance.now()
  let url = ''
  let key = ''
  let model = ''
  for (const list of Object.values(configGroups.value)) {
    const uItem = list.find(x => x.key === 'embed_api_url')
    if (uItem) url = uItem.value
    const kItem = list.find(x => x.key === 'embed_api_key')
    if (kItem) key = kItem.value
    const mItem = list.find(x => x.key === 'embed_model_name')
    if (mItem) model = mItem.value
  }
  try {
    const modifiedEmbedKeys = [EMBED_SOURCE_CONFIG_KEY, 'embed_api_url', 'embed_api_key', 'embed_model_name'].filter(
      (k) => isConfigItemModified(k),
    )
    const legacyImplicit = isLegacyImplicitEmbedSource({
      storedSource: originalConfigs.value[EMBED_SOURCE_CONFIG_KEY],
      embedSourceTouched: embedSourceTouched.value,
      modifiedKeys: modifiedEmbedKeys,
    })
    const requestBody = legacyImplicit
      ? {
          // 存量未指定来源且未修改连接三要素时，无论页面推导为 registry 还是 manual，
          // 均透传 embed_source=''，由后端与运行时同路径走 embed_* -> llm_* 兜底 + 非严格模型解析。
          embed_source: '',
          embed_api_url: url.trim() || undefined,
          embed_api_key: key.trim() || undefined,
          embed_model_name: model.trim() || undefined,
        }
      : embedSource.value === 'registry'
        ? {
            embed_source: 'registry',
            embed_model_id: selectedEmbedModelId.value,
            embed_model_name: selectedEmbedModel.value?.model_id || model,
          }
        : {
            embed_source: 'manual',
            embed_api_url: url,
            embed_api_key: key,
            embed_model_name: model,
          }
    const response = await axios.post(`/api/portal/system/test-connection/global_embed`, requestBody)
    if (requestSeq !== embedTestRequestSeq || requestSignature !== embedTestConnectionSignature.value) return
    const elapsedMs = Math.max(1, Math.round(performance.now() - startedAt))
    const data = response.data
    if (data.status === 'success') {
      const dims = typeof data.dimensions === 'number' ? data.dimensions : null
      globalEmbedTestResult.value = { ok: true, ms: elapsedMs, dimensions: dims }
      showToast(
        dims ? `全局 Embedding 连通性测试成功（实测维度 ${dims}）` : '全局 Embedding 连通性测试成功，接口响应正常',
        'success'
      )
    } else {
      globalEmbedTestResult.value = { ok: false, ms: elapsedMs, message: data.message || '连接失败' }
      showToast(`测试连接失败: ${data.message}`, 'error')
    }
  } catch (error: any) {
    if (requestSeq !== embedTestRequestSeq || requestSignature !== embedTestConnectionSignature.value) return
    const elapsedMs = Math.max(1, Math.round(performance.now() - startedAt))
    const msg = error.response?.data?.detail || error.message
    globalEmbedTestResult.value = { ok: false, ms: elapsedMs, message: msg }
    showToast(`测试请求失败: ${msg}`, 'error')
  } finally {
    if (requestSeq === embedTestRequestSeq) globalEmbedTesting.value = false
  }
}

const handleDatasetSelect = (val: string | string[]) => {
    if (workingConfigItem.value) {
        workingConfigItem.value.value = Array.isArray(val) ? val.join(',') : val
    }
}

/** 左侧简短说明；右侧控件下方仍用 item.description 展示详细备注 */
/**
 * 工具结果长度上限（系统配置 → 上下文管理）。
 *
 * 这些上限只接受正整数：字符类配置是字符数，token 类配置是 token 数；
 * 填成 "4k"/"64k" 或带单位会被后端口径回落默认值或判非法，表现为「改了没生效」。
 * 所以输入框一律做纯数字拦截，并给常用档位减少手滑。
 */
const TOOL_LIMIT_PRESETS: Record<string, Array<{ label: string; value: string }>> = {
  tool_log_display_max_chars: [
    { label: '2000 字', value: '2000' },
    { label: '4000 字 (推荐)', value: '4000' },
    { label: '8000 字', value: '8000' },
  ],
  tool_run_text_plain_max_chars: [
    { label: '2000 字', value: '2000' },
    { label: '8000 字 (推荐)', value: '8000' },
    { label: '16000 字', value: '16000' },
  ],
  tool_run_text_catalog_max_chars: [
    { label: '3400 字', value: '3400' },
    { label: '8000 字 (推荐)', value: '8000' },
  ],
  tool_run_text_total_max_chars: [
    { label: '8000 字', value: '8000' },
    { label: '16000 字', value: '16000' },
    { label: '32000 字 (推荐)', value: '32000' },
  ],
  agentscope_tool_result_limit: [
    { label: '16k token', value: '16384' },
    { label: '32k token', value: '32768' },
    { label: '64k token (推荐)', value: '65536' },
  ],
  tool_result_hard_max_chars: [
    { label: '256k 字', value: '256000' },
    { label: '1000k 字 (推荐)', value: '1000000' },
    { label: '2000k 字', value: '2000000' },
  ],
}

const TOOL_LIMIT_RANGES: Record<string, string> = {
  agentscope_tool_result_limit: '1k ~ 1000k',
  tool_result_hard_max_chars: '200 ~ 10000k',
}
const toolLimitRangeText = (key: string): string => TOOL_LIMIT_RANGES[key] || '200 ~ 320000'
const TOOL_LIMIT_UNITS: Record<string, string> = {
  agentscope_tool_result_limit: 'token',
}
const toolLimitUnitText = (key: string): string => TOOL_LIMIT_UNITS[key] || '字符'
const TOOL_LIMIT_PLACEHOLDERS: Record<string, string> = {
  agentscope_tool_result_limit: '正整数，如 65536',
  tool_result_hard_max_chars: '正整数，如 1000000',
}
const toolLimitPlaceholder = (key: string): string => TOOL_LIMIT_PLACEHOLDERS[key] || '正整数，如 4000'

/** 技能目录三个预算。范围 / 默认值与 `catalog.py` 的 SKILL_CATALOG_SETTING_BOUNDS 对齐。 */
const SKILL_CATALOG_PRESETS: Record<string, Array<{ label: string; value: string }>> = {
  skill_catalog_max_chars: [
    { label: '2000 字', value: '2000' },
    { label: '4000 字 (推荐)', value: '4000' },
    { label: '8000 字', value: '8000' },
    { label: '12000 字', value: '12000' },
  ],
  skill_catalog_desc_chars: [
    { label: '40 字', value: '40' },
    { label: '80 字', value: '80' },
    { label: '100 字 (推荐)', value: '100' },
    { label: '160 字', value: '160' },
  ],
  skill_catalog_max_entries: [
    { label: '20 条', value: '20' },
    { label: '50 条 (推荐)', value: '50' },
    { label: '100 条', value: '100' },
    { label: '200 条', value: '200' },
  ],
}
const SKILL_CATALOG_RANGES: Record<string, string> = {
  skill_catalog_max_chars: '800 ~ 20000',
  skill_catalog_desc_chars: '20 ~ 500',
  skill_catalog_max_entries: '1 ~ 200',
}
const SKILL_CATALOG_UNITS: Record<string, string> = {
  skill_catalog_max_chars: '字符',
  skill_catalog_desc_chars: '字符',
  skill_catalog_max_entries: '条',
}
const SKILL_CATALOG_PLACEHOLDERS: Record<string, string> = {
  skill_catalog_max_chars: '正整数，如 4000',
  skill_catalog_desc_chars: '正整数，如 100',
  skill_catalog_max_entries: '正整数，如 50',
}
const skillCatalogRangeText = (key: string): string => SKILL_CATALOG_RANGES[key] || '800 ~ 20000'
const skillCatalogUnitText = (key: string): string => SKILL_CATALOG_UNITS[key] || '字符'
const skillCatalogPlaceholder = (key: string): string => SKILL_CATALOG_PLACEHOLDERS[key] || '正整数'

/** 纯数字输入框按键拦截：放行快捷键与功能键（退格/删除/方向/Tab/回车），避免在 Firefox 下误拦。 */
const handleDigitsOnlyKeydown = (event: KeyboardEvent) => {
  if (event.ctrlKey || event.metaKey || event.altKey || event.key.length > 1) return
  if (!/[0-9]/.test(event.key)) {
    event.preventDefault()
  }
}

/** 纯数字输入清洗：同步回写 DOM target.value，避免清洗前后响应式值相等时界面残留非数字字符。 */
const handleDigitsOnlyInput = (item: ConfigItem, event: Event) => {
  const input = event.target as HTMLInputElement | null
  const cleaned = String(input?.value ?? item.value ?? '').replace(/\D/g, '')
  item.value = cleaned
  if (input && input.value !== cleaned) {
    input.value = cleaned
  }
}

const configShortDescriptions: Record<string, string> = {
  hide_login_apikey: '登录页是否提供 API Key（访问凭证）登录选项卡。',
  password_expire_days: '密码修改有效间隔天数（天）。个人中心将依据此天数提醒用户及时更新密码。默认 30 天。',
  user_registration_enabled: '账号自主注册申请开关。开启后登录页显示「申请账号」入口，注册申请须管理员审核通过后才能登录。',
  resource_square_show_datasets: '是否在「我的工作台 › 资源广场」展示数据集目录。关闭后普通用户看不到数据集卡片，只能由管理员手工授权。',
  agentscope_inject_runtime_state: '是否向 Agent 上下文注入运行时状态（当前时间、任务态、上下文占用）。',
  agentscope_inject_time_interval_hours: '运行时时间字段重复注入的最小间隔（小时）。',
  app_public_url: '平台对外的访问地址，下载链接、重置邮件、MCP 与通知深链都由它拼出。'
    + '只填协议 + 域名（如 https://your-domain.example.com），不要填写任何路径、文件名或 token。'
    + '留空时回退环境变量 APP_PUBLIC_URL。',
  multimodal_model_name: '当前对话模型不支持识图时，用此模型解析图片为文字。',
  stt_model_name: '聊天输入框语音转文字默认模型；留空或模型停用时自动隐藏麦克风入口。',
  llm_request_read_timeout: '大模型请求的读取超时（秒），指相邻两次数据到达的最大间隔，默认 180，范围 30-300。',
  agent_max_toolcall_timeout: '单次 Agent 工具调用的全局超时时间（秒），默认 180 秒，范围 1-3600；版本级配置优先于全局配置。',
  sql_execution_mode: 'remote 调用独立数据服务，local 由平台直连数据源。',
  external_sql_data_source: '远程 SQL 的默认数据源 ID；AI 调用工具时传入的实际 data_source 优先于此配置。',
  agent_context_max_tokens: '上下文 Token 预算上限 (默认 64k，超过则从最早历史开始截断)。',
  agent_max_context_messages: '发送给 LLM 的最大历史消息条目数 (Token 预算优先，此处作为绝对兜底上限，默认 60)。',
  agent_context_compaction_enabled: '上下文超预算时，是否把早期对话压缩为摘录注入，避免丢失关键信息。',
  agent_context_compaction_max_chars: '对话过长时历史摘录的正文上限（默认 4000），太小会把工具结论切在半句上。',
  skill_catalog_max_chars: '本轮技能目录的总字符预算（默认 4000），含标题、条目与末尾提示；不够时先丢描述再少列条目。',
  skill_catalog_desc_chars: '技能目录中单条 description 的最大字符数（默认 100），超出会截断并追加省略号。',
  skill_catalog_max_entries: '目录最多列出多少个技能（默认 50）；超出会提示用 list_available_skills 搜索。',
  tool_log_display_max_chars: '会话「执行过程」里工具输出最多显示多少字符（仅影响展示，不进模型上下文）。',
  tool_run_text_plain_max_chars: '单个工具结果带入下一轮对话的字符上限；调大能让追问看到更完整的上一次结果。',
  tool_run_text_catalog_max_chars: '清单类结果（技能、数据集等列表）的单条带入上限；设得过短会让模型把「没看到」当成「不存在」。',
  tool_run_text_total_max_chars: '一轮问答里所有工具结果带入下一轮对话的合计上限；超出后靠后的结果会被整条丢弃。',
  agentscope_tool_result_limit: 'AgentScope 单条工具结果的内联 token 上限（默认 64k）；超过后框架把尾部写入工作区文件，不是整段上下文预算。',
  tool_result_hard_max_chars: '平台侧单个工具结果的字符兜底上限（默认 1000k）；在 AgentScope 的 token 上限判断之前生效，只有超过这里才由平台直接截断。',
  agent_context_llm_summary_enabled: '是否用当前会话模型对历史做语义摘要，失败或超时会自动降级为确定性摘录。',
  sandbox_policy: '安全沙箱执行策略。local 表示在宿主机扩展进程内直接执行（当前默认）；docker 表示在自动构建的 Docker 容器内执行；e2b 表示在 E2B 云端沙箱内执行；ssh 表示在 SSH 远程主机上执行。',
  sandbox_docker_base_image: 'docker 策略使用的容器基础镜像（留空默认使用官方标准镜像 python:3.11-slim）。',
  sandbox_docker_memory_limit_mb: 'docker 策略沙箱容器的内存上限（整数 MB，默认 2048；填 0 表示不限）。同时把 swap 上限压到与内存一致，避免内存打满后继续吃宿主机 swap。改完只对新容器生效。',
  sandbox_docker_cpu_limit: 'docker 策略沙箱容器的 CPU 上限（核数，可填小数如 1.5，默认 2；填 0 表示不限）。防止单个死循环打满宿主机 CPU。改完只对新容器生效。',
  sandbox_docker_pids_limit: 'docker 策略沙箱容器内的进程数上限（默认 512；填 0 表示不限）。用于阻断 fork bomb，同时给 pip/uv 并发编译留足余量。改完只对新容器生效。',
  sandbox_k8s_namespace: 'k8s 策略沙箱 Pod 运行的命名空间（默认与平台同命名空间 nanzi-ai-agent；留空表示自动跟随平台命名空间）。注意：只有与平台同命名空间，沙箱才能通过 sandbox_k8s_existing_pvc 共享用户工作区（PVC 为命名空间级资源）。',
  sandbox_k8s_image: 'k8s 策略沙箱容器运行的基础镜像（默认 python:3.11-slim）。可填自动构建的“网关预置镜像” nanzi-sandbox-k8s:<版本> 加速冷启动（构建方式见下方提示）。',
  sandbox_k8s_existing_pvc: 'k8s 策略的共享数据卷：留空则自动探测平台自身数据卷并共享用户工作区（推荐，零配置，与 Docker 沙箱一致）；填 none 强制使用每工作区独立空卷（沙箱内看不到用户工作区）；填具体 PVC 名则显式指向该共享卷（须与平台同命名空间）。',
  sandbox_k8s_storage_class: 'k8s 策略动态创建独立 PVC 时的存储类名称（StorageClass，留空表示使用集群默认 StorageClass）。',
  sandbox_k8s_storage_size: 'k8s 策略动态创建独立 PVC 时的申请容量（默认 1Gi）。',
  sandbox_k8s_cpu_request: 'k8s 策略沙箱 Pod CPU 请求保障（requests.cpu，默认 100m），留空表示不设 requests。',
  sandbox_k8s_cpu_limit: 'k8s 策略沙箱 Pod CPU 限制上限（limits.cpu，例如 1000m、2），留空表示不限。',
  sandbox_k8s_memory_request: 'k8s 策略沙箱 Pod 内存请求保障（requests.memory，默认 128Mi），留空表示不设 requests。',
  sandbox_k8s_memory_limit: 'k8s 策略沙箱 Pod 内存限制上限（limits.memory，例如 512Mi、1Gi），留空表示不限。',
  sandbox_k8s_delete_pvc_on_close: 'k8s 策略沙箱到期关闭时是否同步删除动态创建的独立专属 PVC（默认 true）。仅对动态独立卷模式生效；共享的平台/已有 PVC 受保护，绝不删除。',
  sandbox_e2b_api_key: 'e2b 策略使用的 E2B API Key，留空则读取 E2B_API_KEY 环境变量。',
  sandbox_e2b_template: 'e2b 策略使用的沙箱模板名，留空使用默认模板 base。',
  sandbox_e2b_timeout_seconds: 'e2b 策略沙箱超时时间（秒），默认 300。',
  sandbox_ssh_host: 'ssh 策略连接的远程主机地址（IP 或域名），必填。',
  sandbox_ssh_port: 'ssh 策略连接的远程主机端口，默认 22。',
  sandbox_ssh_user: 'ssh 策略登录的远程用户名，可留空（SSH 默认使用当前用户）。',
  sandbox_ssh_auth_type: 'ssh 策略认证方式：password 表示密码认证（依赖 sshpass），key 表示私钥认证。',
  sandbox_ssh_password: 'ssh 策略密码认证的登录密码（敏感信息），仅在认证方式为 password 时使用。',
  sandbox_ssh_private_key: 'ssh 策略私钥认证的私钥内容（敏感信息），仅在认证方式为 key 时使用。',
  sandbox_ssh_remote_workdir: 'ssh 策略远程沙箱的工作目录（默认 /workspace），由平台自动创建 data/skills/sessions 等子目录。',
  agent_prompt_layout_mode: '提示词缓存布局策略：enabled（启用稳定前缀缓存优化，默认）、observe（仅观测命中指标）。',
  agent_prompt_cache_rollout_percent: '提示词缓存灰度生效比例（0-100%），基于会话哈希分桶控制新布局灰度。',
  // 图像分组：库里的 description 是给「？」弹层与接口消费者看的完整说明，
  // 行内只留一句话——否则 11 个字段平铺一屏，每条都是四五行，等于没人读。
  image_generation_enabled: '关闭后生图 / 改图工具都不会下发给智能体。',
  image_api_base_url: 'OpenAI 兼容地址（含 /v1），生图与改图共用。',
  image_api_key: '按 is_secret 脱敏展示；读取侧兼容密文与历史明文。',
  image_timeout_seconds: '单次请求超时（秒）；改图通常比生图慢，别设太小。',
  image_api_format: '生图打到哪条端点。点「？」看两种格式的路径与差异。',
  image_model: '必须是网关返回的模型 id；可从列表选也可手填。',
  image_default_size: '生图默认尺寸，必须落在下面的允许列表里。',
  image_allowed_sizes: '可出图尺寸白名单，模型只能从中挑。',
  image_max_images_per_call: '单次最多出图张数，每张单独计费。',
  image_prompt_prefix: '生图提示词前缀，只作用于从零画（改图不叠加）。',
  image_api_format_edit: '改图打到哪条端点、怎么传图。点「？」看三档格式的路径与差异。',
  image_model_edit: '留空跟随生图模型；填了就单独用这个模型跑改图。',

  // 平台 / 调度
  platform_timezone: '平台业务时区（IANA），影响定时任务、当前时间与时间展示。',
  sandbox_auto_warm: '打开或新建会话时自动预热沙箱；关闭后需手动启动。',
  sandbox_idle_time: '沙箱空闲多久自动回收（分钟，默认 30）。',
  sandbox_orphan_reconcile: '回收进程重启后遗留的孤儿沙箱；多副本部署须关闭，否则会互删在用的沙箱。',
  // 智能体 / 委派
  agent_max_iterations: '智能体一轮里最多「思考 → 调工具」多少轮，防死循环。',
  agent_chat_producer_hard_timeout_seconds: '整轮对话的总时长兜底（秒），超时取消本轮并释放会话锁；0 表示关闭。',
  delegation_max_batch_calls: '一次并行委派最多几个子任务（默认 4）；调大会放大并发与 token 消耗。',
  delegation_max_calls_per_agent: '同一轮里对同一个子智能体的调用次数上限（默认 2）。',
  intent_recognition_prompt: '意图识别阶段的系统提示词，决定路由到哪个智能体。',
  router_system_prompt: '智能路由器的系统提示词，描述各候选智能体的适用场景。',
  // Embedding
  embed_api_url: '全局 Embedding 服务地址，用于本地 HNSW 元数据与案例相似度计算。',
  embed_dimensions: 'Embedding 向量维度，必须与 Redis 索引维度一致。',
  // 邮件
  email_service_enabled: '平台邮件总开关；关闭后不发任何邮件，也不阻塞审核主流程。',
  email_smtp_host: 'SMTP 服务器地址，如 smtp.example.com 或内网中继地址。',
  email_smtp_port: 'SMTP 端口：SSL 常用 465，STARTTLS 常用 587，内网中继常用 25。',
  email_smtp_security: '加密方式：ssl（直连）/ starttls（先明文再升级）/ none（内网中继，不安全）。',
  email_smtp_user: 'SMTP 登录账号；免认证内网中继请留空（密码也要留空）。',
  email_broadcast_interval_ms: '邮件群发每封信之间的间隔（毫秒）。服务商限速时调大，内网中继可调小或填 0。',
  email_broadcast_max_retries: '邮件群发单封失败后的重试次数（0-5）。内网中继抖动多可调大，外部服务商建议 1-2。',
  // 知识库
  knowledge_base_enabled: '知识库总开关；关闭后管理、检索测试与智能体检索工具都不可用。',
  knowledge_ragflow_api_url: 'RAGFlow 服务地址；知识库问答检索始终用这一节的参数。',
  knowledge_ragflow_dataset_ids: '默认绑定的知识库 ID（可多选），为智能体问答召回背景文档。',
  knowledge_ragflow_similarity_threshold: '常规知识库检索的相似度阈值（0-1，建议 0.20），低于它的结果被过滤。',
  knowledge_ragflow_vector_weight: '常规知识库检索里向量相似度的权重（0-1，建议 0.30），其余归关键词匹配。',
  knowledge_ragflow_metadata_top_k: '知识库问答最多召回多少条片段；越大越费 Token。',
  knowledge_scope_gate_enabled: '可检索库较多且用户没指定范围时，先让用户确认检索范围。',
  knowledge_scope_gate_threshold: '参与检索的库数超过该值才提示确认范围（默认 5）。',
  knowledge_scope_gate_ranked_limit: '范围确认卡里「最相关库」展示几个（默认 3）。',
  knowledge_quota_max_datasets_per_user: '每个用户最多可创建的知识库数（0 或负数不限，默认 50）。',
  knowledge_quota_max_documents_per_dataset: '单个知识库最多可上传多少文档（0 或负数不限，默认 2000）。',
  // ChatBI / 元数据
  chatbi_sample_similarity_threshold: 'ChatBI 经验库的相似度阈值（0-1，建议 0.4），低于它的案例不注入。',
  chatbi_sample_vector_similarity_weight: 'ChatBI 经验库检索的向量权重（0-1，建议 0.85），其余归全文检索。',
  chatbi_sample_top_k: 'ChatBI 优质案例检索返回的条数；越多参考越足、越费 Token。',
  chatbi_sample_knowledge_base: '存放点赞沉淀的优质 SQL 案例的 RAGFlow 数据集 ID。',
  metadata_provider: '元数据提供者：local（本地管理）/ ragflow（语义检索）。',
  ragflow_similarity_threshold: 'RAGFlow 语义检索的最低相似度（0-1），越低召回越多但越不精准。',
  ragflow_vector_weight: 'RAGFlow 混合检索里的向量权重（0-1），其余归全文检索。',
  ragflow_metadata_top_k: 'RAGFlow 元数据检索返回的 Top K，决定 AI 能看到多少表结构。',
  // 其他
  data_api_timeout_seconds: '调用数据查数接口等待 SQL 结果的上限（秒）。',
  audit_log_retention_days: '系统日志与智能体步骤 Trace 的保留天数。',
  yovole_sso_enabled: '启用 Yovole SSO 统一登录；关闭后登录页 SSO 与用户同步入口隐藏。',
  miniprogram_enabled: '开启微信小程序微端自动开户与签票。',
  embedchat_watermark_style: '水印样式：用户名 + 时间戳，或自定义文字 + 时间戳。',
  embedchat_watermark_text: '水印自定义文字（仍会自动附加当前时间戳）。',
}

const getVisibleItems = (
  items: ConfigItem[] | undefined,
  category: string,
  // login 分组由 LoginOptionsPanel 整体渲染，通用循环要拿空数组；
  // 但**搜索**不能跟着变空，否则参数页搜不到登录选项里的任何一项。
  forRender = true,
) => {
  if (!items) return []
  let list = [...items]
  // 注意：下面这些 order 数组现在**只影响搜索结果与旧调用方的顺序**；
  // 参数页的渲染顺序已由 configSchema.ts 的 `items` 声明决定（见 configSectionsFor）。
  // 新增参数时以 schema 为准；若搜索/旧调用方也要保持同序，再同步这里。
  if (category === 'agent') {
    const layoutModeItem = list.find(x => x.key === 'agent_prompt_layout_mode')
    const layoutMode = (layoutModeItem?.value ?? 'enabled').trim()
    if (layoutMode !== 'enabled') {
      list = list.filter(x => x.key !== 'agent_prompt_cache_rollout_percent')
    }
    const order = [
      'agent_prompt_layout_mode',
      'agent_prompt_cache_rollout_percent',
      'agent_max_iterations',
      'agent_graceful_finish_enabled',
      'agent_tool_loop_global_limit',
      'agent_max_toolcall_timeout',
      'agent_chat_producer_hard_timeout_seconds',
      'delegation_max_batch_calls',
      'delegation_max_calls_per_agent',
      'llm_model_name',
      'multimodal_model_name',
      'stt_model_name',
      'llm_temperature',
      'llm_request_read_timeout',
      'embed_api_url',
      'embed_api_key',
      'embed_model_name',
      'embed_dimensions'
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'image') {
    // 总开关关着时，后面 8 项一个都用不上：地址密钥填了也不会生效，白占一屏还让人
    // 以为「是不是还得配点什么」。与 knowledge_base_enabled 同一惯例——只不渲染，
    // 值仍留在 configGroups 里，保存不会把已填的内容清空。
    const enabledItem = list.find(x => x.key === 'image_generation_enabled')
    const enabled = (enabledItem?.value ?? '0') === '1'
    if (!enabled) {
      list = list.filter(x => x.key === 'image_generation_enabled')
    }
    // 按「总闸 → 连接（共用） → 生图 → 改图」排：管理员从上到下填一遍就能用，
    // 且「哪几项是两边共用的」由顺序本身表达，不需要再读描述。
    const order = [
      'image_generation_enabled',
      // 连接：生图与改图共用地址、密钥、超时
      'image_api_base_url',
      'image_api_key',
      'image_timeout_seconds',
      // 生图：协议、模型、尺寸与行为
      'image_api_format',
      'image_model',
      'image_default_size',
      'image_allowed_sizes',
      'image_max_images_per_call',
      'image_prompt_prefix',
      // 改图：协议与模型（模型留空跟随生图模型）
      'image_api_format_edit',
      'image_model_edit'
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'agent_context') {
    const order = [
      'agent_context_max_tokens',
      'agent_max_context_messages',
      'agent_context_compaction_enabled',
      'agent_context_compaction_max_chars',
      'agent_context_llm_summary_enabled',
      'skill_catalog_max_chars',
      'skill_catalog_desc_chars',
      'skill_catalog_max_entries',
      'tool_log_display_max_chars',
      'tool_run_text_plain_max_chars',
      'tool_run_text_catalog_max_chars',
      'tool_run_text_total_max_chars',
      'agentscope_tool_result_limit',
      'tool_result_hard_max_chars'
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'general') {
    // 三个与登录相关的键已迁到 login 分组，这里不再排序它们
    const order = [
      'resource_square_show_datasets',
      'platform_timezone',
      'agentscope_inject_runtime_state',
      'agentscope_inject_time_interval_hours',
      'app_public_url',
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'login' && forRender) {
    // 本分组由 LoginOptionsPanel 整体渲染（原型里「账号处理策略」是一个整块，
    // 拆成三行独立配置既读不出策略语义，也让 22 项变成一堵墙）。
    // 这里返回空数组，通用逐项渲染不再介入；配置仍然共用同一份 ConfigItem，
    // 保存 / 还原 / 未保存提示照常生效。
    //
    // 注意只在 forRender 时清空：搜索要能搜到这些键（面板里挂了 config-item-<key> 锚点）。
    return []
  }

  if (category === 'metadata') {
    if (metadataProvider.value === 'local') {
      list = list.filter(x => !['ragflow_api_url', 'ragflow_api_key'].includes(x.key))
    }
    const order = [
      'metadata_provider',
      'ragflow_api_url',
      'ragflow_api_key',
      'ragflow_similarity_threshold',
      'ragflow_vector_weight',
      'ragflow_metadata_top_k'
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'knowledge') {
    const enabledItem = list.find(x => x.key === 'knowledge_base_enabled')
    const enabled = (enabledItem?.value ?? 'true') === 'true'
    if (!enabled) {
      list = list.filter(x => x.key === 'knowledge_base_enabled')
    }
    // 检索范围确认关闭时，阈值与推荐库数没有任何作用，留着只会让人以为还要配。
    // 与 knowledge_base_enabled 同一惯例：只不渲染，值仍在 configGroups 里，保存不会清空。
    const scopeGateEnabled = (list.find(x => x.key === 'knowledge_scope_gate_enabled')?.value ?? 'true') === 'true'
    if (!scopeGateEnabled) {
      list = list.filter(x => !['knowledge_scope_gate_threshold', 'knowledge_scope_gate_ranked_limit'].includes(x.key))
    }
    const order = [
      'knowledge_base_enabled',
      'knowledge_ragflow_api_url',
      'knowledge_ragflow_api_key',
      'knowledge_ragflow_dataset_ids',
      'knowledge_quota_max_datasets_per_user',
      'knowledge_quota_max_documents_per_dataset',
      'knowledge_ragflow_similarity_threshold',
      'knowledge_ragflow_vector_weight',
      'knowledge_ragflow_metadata_top_k',
      'knowledge_scope_gate_enabled',
      'knowledge_scope_gate_threshold',
      'knowledge_scope_gate_ranked_limit'
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'email') {
    // 与 knowledge_base_enabled 同一惯例：开关排第一；关闭时只留开关自己，
    // 不让人对着一屏用不上的 SMTP 明细发呆（关着的时候填它也没有任何作用）。
    // 注意：这里只是不渲染，值仍在 configGroups 里，保存不会清空已填的配置。
    const enabledItem = list.find(x => x.key === 'email_service_enabled')
    const enabled = (enabledItem?.value ?? 'false') === 'true'
    if (!enabled) {
      list = list.filter(x => x.key === 'email_service_enabled')
    }
    const order = [
      'email_service_enabled',
      'email_smtp_host',
      'email_smtp_port',
      'email_smtp_security',
      'email_smtp_user',
      'email_smtp_password',
      'email_from_address',
      'email_sender_name',
      // 群发节奏：只影响「系统运维 → 邮件群发」，但同属邮件服务，放一起才好找
      'email_broadcast_interval_ms',
      'email_broadcast_max_retries'
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'sandbox') {
    // 内部键不对用户展示：预构建标记 + 平台运行环境 + K8s in-cluster / Docker daemon 可用性探测标记 + sshpass/ssh CLI 可用性标记（后者仅用于对应策略可用性判断）
    list = list.filter(x => x.key !== 'sandbox_docker_prebuild_done' && x.key !== 'sandbox_runtime_env' && x.key !== 'sandbox_runtime_in_k8s' && x.key !== 'sandbox_docker_available' && x.key !== 'sandbox_ssh_has_sshpass' && x.key !== 'sandbox_ssh_has_ssh_cli')
    // 按当前 sandbox 策略动态过滤：仅展示与该策略相关的配置项
    const policy = targetSandboxPolicy()
    const policyKeySets: Record<string, string[]> = {
      docker: [
        'sandbox_docker_base_image',
        'sandbox_docker_memory_limit_mb', 'sandbox_docker_cpu_limit', 'sandbox_docker_pids_limit'
      ],
      k8s: [
        'sandbox_k8s_namespace', 'sandbox_k8s_image', 'sandbox_k8s_existing_pvc',
        'sandbox_k8s_storage_class', 'sandbox_k8s_storage_size',
        'sandbox_k8s_cpu_request', 'sandbox_k8s_cpu_limit',
        'sandbox_k8s_memory_request', 'sandbox_k8s_memory_limit',
        'sandbox_k8s_delete_pvc_on_close'
      ],
      e2b: ['sandbox_e2b_api_key', 'sandbox_e2b_template', 'sandbox_e2b_timeout_seconds'],
      ssh: [
        'sandbox_ssh_host', 'sandbox_ssh_port', 'sandbox_ssh_user', 'sandbox_ssh_auth_type',
        'sandbox_ssh_password', 'sandbox_ssh_private_key', 'sandbox_ssh_remote_workdir'
      ],
      local: []
    }
    const visibleForPolicy = policyKeySets[policy] || []
    // 通用容器沙箱键（docker/k8s 共用）：仅在 docker/k8s 策略下展示，local/e2b/ssh 不显示
    const containerCommonKeys = ['sandbox_auto_warm', 'sandbox_idle_time', 'sandbox_orphan_reconcile']
    const alwaysVisibleKeys = (policy === 'docker' || policy === 'k8s') ? containerCommonKeys : []
    const order = ['sandbox_policy', ...alwaysVisibleKeys, ...visibleForPolicy]
    list = list.filter(x => x.key === 'sandbox_policy' || visibleForPolicy.includes(x.key) || alwaysVisibleKeys.includes(x.key))
    if (policy === 'ssh') {
      list = list.filter(item => {
        if (item.key === 'sandbox_ssh_password') return sandboxSshAuthType.value !== 'key'
        if (item.key === 'sandbox_ssh_private_key') return sandboxSshAuthType.value === 'key'
        return true
      })
    }
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
  if (category === 'data_api') {
    const chatbiKeys = [
      'chatbi_sample_knowledge_base',
      'chatbi_sample_top_k',
      'chatbi_sample_similarity_threshold',
      'chatbi_sample_vector_similarity_weight'
    ]
    const chatbiItems = list.filter(x => chatbiKeys.includes(x.key))
    chatbiItems.sort((a, b) => chatbiKeys.indexOf(a.key) - chatbiKeys.indexOf(b.key))
    const restItems = list.filter(x => !chatbiKeys.includes(x.key))

    const modeItemIndex = restItems.findIndex(x => x.key === 'sql_execution_mode')
    if (modeItemIndex !== -1) {
      const modeItem = restItems[modeItemIndex]
      if (modeItem) {
        const commonDataApiKeys = ['data_api_timeout_seconds', 'schema_api_timeout_seconds']
        const remoteDataApiOrder = [
          'sql_execution_mode',
          'external_sql_api_url',
          'external_sql_api_key',
          'external_sql_data_source',
          ...commonDataApiKeys,
        ]
        let visibleRest = modeItem.value === 'local'
          ? [modeItem, ...restItems.filter(item => commonDataApiKeys.includes(item.key))]
          : [...restItems]
        visibleRest.sort((a, b) => {
          const idxA = remoteDataApiOrder.indexOf(a.key)
          const idxB = remoteDataApiOrder.indexOf(b.key)
          return (idxA === -1 ? remoteDataApiOrder.length : idxA) - (idxB === -1 ? remoteDataApiOrder.length : idxB)
        })
        list = [...chatbiItems, ...visibleRest]
      }
    } else {
      list = [...chatbiItems, ...restItems]
    }
  }
  if (category === 'other') {
    const enabledItem = list.find(x => x.key === 'embedchat_watermark_enabled')
    const enabled = enabledItem?.value === 'true'
    
    const styleItem = list.find(x => x.key === 'embedchat_watermark_style')
    const isCustomText = styleItem?.value === 'custom'
    
    list = list.filter(item => {
      if (item.key === 'embedchat_watermark_style') {
        return enabled
      }
      if (item.key === 'embedchat_watermark_text') {
        return enabled && isCustomText
      }
      return true
    })
  }
  return list
}

// --- Log Management Logic ---
const retentionDays = ref(90)
const partitions = ref<any[]>([])
const loadingPartitions = ref(false)
const savingLogConfig = ref(false)
const clearingLogs = ref(false)
const showCleanupConfirm = ref(false)

const fetchLogConfig = async () => {
  try {
    const res = await axios.get('/api/portal/system/logs/config')
    retentionDays.value = res.data.audit_log_retention_days
  } catch (e: any) {
    console.error('Failed to fetch log config:', e)
  }
}

const saveLogConfig = async () => {
  savingLogConfig.value = true
  try {
    await axios.post('/api/portal/system/logs/config', {
      audit_log_retention_days: Number(retentionDays.value)
    })
    showToast('日志保留配置保存成功', 'success')
  } catch (e: any) {
    showToast(`保存失败: ${e.response?.data?.detail || e.message}`, 'error')
  } finally {
    savingLogConfig.value = false
  }
}

const fetchPartitions = async () => {
  loadingPartitions.value = true
  try {
    const res = await axios.get('/api/portal/system/logs/partitions')
    partitions.value = res.data
  } catch (e: any) {
    showToast('获取日志分区信息失败', 'error')
  } finally {
    loadingPartitions.value = false
  }
}

const triggerCleanup = async () => {
  clearingLogs.value = true
  showCleanupConfirm.value = false
  try {
    const res = await axios.post('/api/portal/system/logs/cleanup')
    if (res.data.status === 'success') {
      showToast('日志手动清理成功', 'success')
      await fetchPartitions()
    } else {
      showToast(`清理跳过: ${res.data.message}`, 'info')
    }
  } catch (e: any) {
    showToast(`清理失败: ${e.response?.data?.detail || e.message}`, 'error')
  } finally {
    clearingLogs.value = false
  }
}

// --- Redis Browser Logic ---
const redisPattern = ref('*')
const redisKeys = ref<{ name: string; type: string }[]>([])
const redisKeysLoading = ref(false)
const selectedRedisKey = ref<string | null>(null)
const backToMobileRedisList = () => {
  selectedRedisKey.value = null
  redisKeyDetail.value = null
}
const redisKeyDetail = ref<{ name: string; type: string; ttl: number; value: any } | null>(null)
const redisDetailLoading = ref(false)
const showDeleteKeyConfirm = ref(false)
const pendingDeleteKey = ref<string | null>(null)

// --- Redis Key 业务分组 ---
// 规则按前缀长度降序排列并顺序匹配（长前缀优先），避免 `nanzi:` 抢走 `nanzi:agent:ltm:`。
// label 面向运维阅读，用业务名而非原始前缀；chip 是完整的 Tailwind 类名（不可动态拼接）。
const REDIS_KEY_GROUP_RULES: { prefix: string; label: string; desc: string; chip: string }[] = [
  { prefix: 'agent:dataset_navigation_recent_questions:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'agent:dataset_navigation:cache_generation', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'sys:meta:has_cross_dataset_relationship:', label: '元数据与向量索引', desc: '数据表/字段向量索引、推荐与跨集关系缓存', chip: 'bg-slate-50 text-slate-700 border-slate-200' },
  { prefix: 'agent:dataset_navigation_click_meta:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'agent:dataset_navigation_click_rank:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'agent:branding:default_agent_avatar', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'knowledge:ragflow:alive_dataset_ids', label: '知识库检索与引用', desc: '知识库引用统计与 RAGFlow 推荐缓存', chip: 'bg-teal-50 text-teal-700 dark:text-teal-300 border-teal-200' },
  { prefix: 'nanzi:lock:rebuild_local_vectors', label: '并发控制与后台任务', desc: '请求幂等、会话运行锁、任务互斥与限流', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'nanzi:chat_request_idempotency:', label: '并发控制与后台任务', desc: '请求幂等、会话运行锁、任务互斥与限流', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'agent:workspace_browser_prefs:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'agent:workspace_recent_files:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'sys:auth:permissions:v2:user:', label: '认证与会话令牌', desc: '登录会话、API Key、登录失败与 2FA 状态', chip: 'bg-rose-50 text-rose-700 border-rose-200' },
  { prefix: 'sys:auth:permissions:v3:user:', label: '认证与会话令牌', desc: '登录会话、API Key、登录失败与 2FA 状态', chip: 'bg-rose-50 text-rose-700 border-rose-200' },
  // v4（新增 models）/ v5（新增禁用技能）/ v6（新增智能体级作用域）都是当前版本链路实际
  // 写入的键。清单停在 v3 会让这个清理面板漏掉真正的权限缓存，运维"清完缓存仍不生效"。
  // v6 的键还带 agent 段（:agent:{scope|-}），前缀匹配即可覆盖整族。
  { prefix: 'sys:auth:permissions:v4:user:', label: '权限缓存', desc: '用户权限（含模型白名单）', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'sys:auth:permissions:v5:user:', label: '权限缓存', desc: '用户权限（含禁用技能）', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'sys:auth:permissions:v6:user:', label: '权限缓存', desc: '用户权限（含智能体级作用域）', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'memory:_vector_health_probe:', label: '长期记忆与摘要', desc: '长期记忆条目、会话/每日摘要与防抖标记', chip: 'bg-primary/5 text-primary border-primary/20' },
  { prefix: 'ragflow:doc_recommendations:', label: '知识库检索与引用', desc: '知识库引用统计与 RAGFlow 推荐缓存', chip: 'bg-teal-50 text-teal-700 dark:text-teal-300 border-teal-200' },
  { prefix: 'metadata:metric_rec:recent:', label: '元数据与向量索引', desc: '数据表/字段向量索引、推荐与跨集关系缓存', chip: 'bg-slate-50 text-slate-700 border-slate-200' },
  { prefix: 'agent:dataset_navigation:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'nanzi:skills:stats:daily:', label: 'AI 交互态与工具缓存', desc: '问答暂存、SQL 结果、嵌入票据与技能统计', chip: 'bg-sky-50 text-primary-dark border-sky-200' },
  { prefix: 'metadata:rel_rec:recent:', label: '元数据与向量索引', desc: '数据表/字段向量索引、推荐与跨集关系缓存', chip: 'bg-slate-50 text-slate-700 border-slate-200' },
  { prefix: 'nanzi:skills:stats:total', label: 'AI 交互态与工具缓存', desc: '问答暂存、SQL 结果、嵌入票据与技能统计', chip: 'bg-sky-50 text-primary-dark border-sky-200' },
  { prefix: 'agent:welcome_cards:v1:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'memory:summary:daily:', label: '长期记忆与摘要', desc: '长期记忆条目、会话/每日摘要与防抖标记', chip: 'bg-primary/5 text-primary border-primary/20' },
  { prefix: 'metadata_sync:events:', label: '审计与元数据同步', desc: '审计日志队列与元数据同步任务/事件', chip: 'bg-zinc-50 text-zinc-600 border-zinc-200' },
  { prefix: 'agent:portal_prefs:', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'auth:user_sessions:', label: '认证与会话令牌', desc: '登录会话、API Key、登录失败与 2FA 状态', chip: 'bg-rose-50 text-rose-700 border-rose-200' },
  { prefix: 'metadata_sync:task:', label: '审计与元数据同步', desc: '审计日志队列与元数据同步任务/事件', chip: 'bg-zinc-50 text-zinc-600 border-zinc-200' },
  { prefix: 'agent:dataset_menu', label: '工作台偏好与菜单缓存', desc: '工作区最近文件、门户偏好、数据集导航与欢迎卡', chip: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200' },
  { prefix: 'ai:user-question:', label: 'AI 交互态与工具缓存', desc: '问答暂存、SQL 结果、嵌入票据与技能统计', chip: 'bg-sky-50 text-primary-dark border-sky-200' },
  { prefix: 'auth:2fa_pending:', label: '认证与会话令牌', desc: '登录会话、API Key、登录失败与 2FA 状态', chip: 'bg-rose-50 text-rose-700 border-rose-200' },
  { prefix: 'metadata:dataset:', label: '元数据与向量索引', desc: '数据表/字段向量索引、推荐与跨集关系缓存', chip: 'bg-slate-50 text-slate-700 border-slate-200' },
  { prefix: 'sandbox:degraded:', label: '并发控制与后台任务', desc: '请求幂等、会话运行锁、任务互斥与限流', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'auth:login_fail:', label: '认证与会话令牌', desc: '登录会话、API Key、登录失败与 2FA 状态', chip: 'bg-rose-50 text-rose-700 border-rose-200' },
  { prefix: 'memory:debounce:', label: '长期记忆与摘要', desc: '长期记忆条目、会话/每日摘要与防抖标记', chip: 'bg-primary/5 text-primary border-primary/20' },
  { prefix: 'nanzi:agent:ltm:', label: '长期记忆与摘要', desc: '长期记忆条目、会话/每日摘要与防抖标记', chip: 'bg-primary/5 text-primary border-primary/20' },
  { prefix: 'audit:log_queue', label: '审计与元数据同步', desc: '审计日志队列与元数据同步任务/事件', chip: 'bg-zinc-50 text-zinc-600 border-zinc-200' },
  { prefix: 'auth:2fa_setup:', label: '认证与会话令牌', desc: '登录会话、API Key、登录失败与 2FA 状态', chip: 'bg-rose-50 text-rose-700 border-rose-200' },
  { prefix: 'lock:task_exec:', label: '并发控制与后台任务', desc: '请求幂等、会话运行锁、任务互斥与限流', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'mcp_rate_limit:', label: '并发控制与后台任务', desc: '请求幂等、会话运行锁、任务互斥与限流', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'memory:summary:', label: '长期记忆与摘要', desc: '长期记忆条目、会话/每日摘要与防抖标记', chip: 'bg-primary/5 text-primary border-primary/20' },
  { prefix: 'nanzi:conv_run:', label: '并发控制与后台任务', desc: '请求幂等、会话运行锁、任务互斥与限流', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'presence:touch:', label: '在线状态', desc: '用户在线心跳与在线集合', chip: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  { prefix: 'memory_config:', label: '配置缓存', desc: '平台与记忆相关配置项缓存', chip: 'bg-slate-50 text-slate-600 border-slate-200' },
  { prefix: 'nanzi:example:', label: 'ChatBI 样例库', desc: '经验案例向量索引', chip: 'bg-orange-50 text-orange-700 border-orange-200' },
  { prefix: 'presence:user:', label: '在线状态', desc: '用户在线心跳与在线集合', chip: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  { prefix: 'presence:users', label: '在线状态', desc: '用户在线心跳与在线集合', chip: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  { prefix: 'sql_result:v2:', label: 'AI 交互态与工具缓存', desc: '问答暂存、SQL 结果、嵌入票据与技能统计', chip: 'bg-sky-50 text-primary-dark border-sky-200' },
  { prefix: 'auth:api_key:', label: '认证与会话令牌', desc: '登录会话、API Key、登录失败与 2FA 状态', chip: 'bg-rose-50 text-rose-700 border-rose-200' },
  { prefix: 'conversation:', label: '会话记忆与上下文', desc: '会话历史、上下文快照、结果栈与调用统计', chip: 'bg-primary/5 text-primary border-primary/20' },
  { prefix: 'embed:ticket:', label: 'AI 交互态与工具缓存', desc: '问答暂存、SQL 结果、嵌入票据与技能统计', chip: 'bg-sky-50 text-primary-dark border-sky-200' },
  { prefix: 'kb:citation:', label: '知识库检索与引用', desc: '知识库引用统计与 RAGFlow 推荐缓存', chip: 'bg-teal-50 text-teal-700 dark:text-teal-300 border-teal-200' },
  { prefix: 'rate_limit:', label: '并发控制与后台任务', desc: '请求幂等、会话运行锁、任务互斥与限流', chip: 'bg-amber-50 text-amber-700 border-amber-200' },
  { prefix: 'sys_config:', label: '配置缓存', desc: '平台与记忆相关配置项缓存', chip: 'bg-slate-50 text-slate-600 border-slate-200' },
]

interface RedisKeyGroup {
  id: string
  desc: string
  chip: string
  keys: { name: string; type: string }[]
  typeSummary: { type: string; count: number }[]
}

const expandedRedisGroupIds = ref<string[]>([])

const redisKeyGroups = computed<RedisKeyGroup[]>(() => {
  const groups: RedisKeyGroup[] = []
  const index = new Map<string, RedisKeyGroup>()

  for (const key of redisKeys.value) {
    const rule = REDIS_KEY_GROUP_RULES.find((item) => key.name.startsWith(item.prefix))
    const id = rule ? rule.label : '其它 Key'
    let group = index.get(id)
    if (!group) {
      group = {
        id,
        desc: rule ? rule.desc : '未归入已知业务命名空间',
        chip: rule ? rule.chip : 'bg-gray-50 text-gray-600 border-gray-200',
        keys: [],
        typeSummary: [],
      }
      index.set(id, group)
      groups.push(group)
    }
    group.keys.push(key)
  }

  for (const group of groups) {
    const counter = new Map<string, number>()
    for (const key of group.keys) counter.set(key.type, (counter.get(key.type) || 0) + 1)
    group.typeSummary = Array.from(counter.entries())
      .map(([type, count]) => ({ type, count }))
      .sort((a, b) => b.count - a.count)
  }

  // 规则表顺序即业务优先级，「其它 Key」恒排最后
  const order = REDIS_KEY_GROUP_RULES.map((item) => item.label)
  return groups.sort((a, b) => {
    const ai = order.indexOf(a.id)
    const bi = order.indexOf(b.id)
    return (ai === -1 ? Number.MAX_SAFE_INTEGER : ai) - (bi === -1 ? Number.MAX_SAFE_INTEGER : bi)
  })
})

// 分组数 ≤ 1 时无需折叠，直接展示（避免「搜到一条还要再点一下」）
const isRedisGroupExpanded = (id: string): boolean =>
  expandedRedisGroupIds.value.includes(id) || redisKeyGroups.value.length <= 1

const allRedisGroupsExpanded = computed(
  () =>
    redisKeyGroups.value.length > 1 &&
    redisKeyGroups.value.every((group) => expandedRedisGroupIds.value.includes(group.id))
)

const toggleRedisGroup = (id: string) => {
  if (redisKeyGroups.value.length <= 1) return
  expandedRedisGroupIds.value = expandedRedisGroupIds.value.includes(id)
    ? expandedRedisGroupIds.value.filter((item) => item !== id)
    : [...expandedRedisGroupIds.value, id]
}

const toggleAllRedisGroups = () => {
  expandedRedisGroupIds.value = allRedisGroupsExpanded.value
    ? []
    : redisKeyGroups.value.map((group) => group.id)
}

const fetchRedisKeys = async () => {
  redisKeysLoading.value = true
  redisKeys.value = []
  redisKeyDetail.value = null
  selectedRedisKey.value = null
  try {
    const res = await axios.get('/api/portal/system/redis/keys-list', {
      params: { pattern: redisPattern.value || '*' }
    })
    redisKeys.value = res.data.keys || []
    expandedRedisGroupIds.value = []
  } catch (e: any) {
    showToast(`获取 Redis Keys 失败: ${e.response?.data?.detail || e.message}`, 'error')
  } finally {
    redisKeysLoading.value = false
  }
}

const fetchRedisKeyDetail = async (key: string) => {
  selectedRedisKey.value = key
  redisDetailLoading.value = true
  redisKeyDetail.value = null
  try {
    const res = await axios.get('/api/portal/system/redis/key-detail', { params: { key } })
    redisKeyDetail.value = res.data
  } catch (e: any) {
    showToast(`获取键详情失败: ${e.response?.data?.detail || e.message}`, 'error')
  } finally {
    redisDetailLoading.value = false
  }
}

const formatRedisValue = (value: any): string => {
  if (value === null || value === undefined) return '(null)'
  if (typeof value === 'string') {
    try {
      return JSON.stringify(JSON.parse(value), null, 2)
    } catch {
      return value
    }
  }
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

const confirmDeleteKey = (key: string) => {
  pendingDeleteKey.value = key
  showDeleteKeyConfirm.value = true
}

const executeDeleteKey = async () => {
  if (!pendingDeleteKey.value) return
  showDeleteKeyConfirm.value = false
  try {
    await axios.delete('/api/portal/system/redis/key', { params: { key: pendingDeleteKey.value } })
    showToast(`已删除键: ${pendingDeleteKey.value}`, 'success')
    redisKeyDetail.value = null
    selectedRedisKey.value = null
    await fetchRedisKeys()
  } catch (e: any) {
    showToast(`删除失败: ${e.response?.data?.detail || e.message}`, 'error')
  } finally {
    pendingDeleteKey.value = null
  }
}

// --- 业务分组批量删除 ---
const showDeleteGroupConfirm = ref(false)
const pendingDeleteGroup = ref<RedisKeyGroup | null>(null)
const deletingGroupLoading = ref(false)

const confirmDeleteGroup = (group: RedisKeyGroup) => {
  pendingDeleteGroup.value = group
  showDeleteGroupConfirm.value = true
}

const executeDeleteGroup = async () => {
  if (!pendingDeleteGroup.value || !pendingDeleteGroup.value.keys.length) {
    showDeleteGroupConfirm.value = false
    return
  }

  const group = pendingDeleteGroup.value
  const allKeys = group.keys.map((k) => k.name)
  showDeleteGroupConfirm.value = false
  deletingGroupLoading.value = true

  try {
    let totalDeleted = 0
    const chunkSize = 2000
    for (let i = 0; i < allKeys.length; i += chunkSize) {
      const chunk = allKeys.slice(i, i + chunkSize)
      const res = await axios.post('/api/portal/system/redis/delete-keys', { keys: chunk })
      totalDeleted += res.data?.deleted_count ?? chunk.length
    }

    showToast(`已清空分组「${group.id}」，共删除 ${totalDeleted} 个 Key`, 'success')
    appendLog(`>>> [OK] 已清空分组「${group.id}」，批量删除 ${totalDeleted} 个 Redis Key`)

    if (selectedRedisKey.value && allKeys.includes(selectedRedisKey.value)) {
      selectedRedisKey.value = null
      redisKeyDetail.value = null
    }

    await fetchRedisKeys()
  } catch (e: any) {
    const msg = e.response?.data?.detail || e.message
    showToast(`清空分组失败: ${msg}`, 'error')
    appendLog(`>>> [FAIL] 清空分组「${group.id}」失败: ${msg}`)
  } finally {
    deletingGroupLoading.value = false
    pendingDeleteGroup.value = null
  }
}

// ---------------------------------------------------------------------------
// 系统配置功能引导（全局一份，播完在 tab 栏右侧留一个只给自己的重播）
// ---------------------------------------------------------------------------
const sysTour = useSystemConfigTour()
const sysTourActive = ref(false)
const sysTourStepIndex = ref(0)
const sysTourRef = ref<InstanceType<typeof ChatTour> | null>(null)
const sysTourSkippedCount = ref(0)
let sysTourSkipGuard = -1
let sysTourBootTimer: number | undefined

/** 从 `[data-tour="config-<key>"]` 里取出参数键；非参数行步骤（如 config-toolbar）返回空串。 */
const configKeyFromSysTourSelector = (selector: string): string => {
  const matched = /^\[data-tour="config-([a-z0-9_]+)"\]$/.exec(selector)
  return matched?.[1] || ''
}

/** 等某个引导锚点真正出现：切 tab / 切分组后是整块重渲染，固定延时不够稳 */
const waitForSysTourAnchor = async (selector: string, timeout = 2000) => {
  const startedAt = Date.now()
  while (Date.now() - startedAt < timeout) {
    const anchor = document.querySelector(selector)
    // display:none 的节点 querySelector 仍能命中，但 getBoundingClientRect() 是全 0，
    // ChatTour 会画出一个看不见的高亮框；必须等它真的可见。
    if (anchor && anchor.getClientRects().length > 0) return true
    await new Promise((resolve) => window.setTimeout(resolve, 60))
  }
  return false
}

const finishSystemTour = async (skipped: boolean) => {
  sysTourActive.value = false
  await sysTour.markCompleted(skipped)
}

/**
 * 跳过当前步。
 *
 * 两个入口会同时想跳（页面等锚点超时、ChatTour 的 missing-target），
 * 不做去重会一次跳两步；同一 index 只允许跳一次，连续 3 步找不到锚点就直接结束。
 */
const skipSysTourStep = (index: number) => {
  // 期间用户已经自己翻页或退出：旧一步的等待结果不能把当前步再推一格
  if (!sysTourActive.value || sysTourStepIndex.value !== index) return
  if (sysTourSkipGuard === index) return
  sysTourSkipGuard = index
  sysTourSkippedCount.value += 1
  if (sysTourSkippedCount.value >= 3) {
    void finishSystemTour(true)
    return
  }
  window.setTimeout(() => sysTourRef.value?.goNext?.(), 0)
}

const handleSysTourEnter = async (
  index: number,
  step: (typeof SYSTEM_CONFIG_TOUR_STEPS)[number],
) => {
  if (step.tab && activeTab.value !== step.tab) activeTab.value = step.tab
  if (step.group && realizedActiveCategory.value !== step.group) {
    // false = 不做「滚到分组顶部」，精确定位交给 ChatTour 的 scrollIntoView
    selectConfigCategory(step.group, false)
  }
  if (step.group) {
    // 用户可能折起过这个分区；不展开的话锚点节点虽然存在但是 display:none，引导会打空。
    const configKey = configKeyFromSysTourSelector(step.selector)
    if (configKey) expandConfigSectionForConfigKey(step.group, configKey)
  }
  const found = await waitForSysTourAnchor(step.selector)
  // 等锚点期间用户可能连点「下一步」或直接退出，回来时这一步已经不该再处理
  if (!sysTourActive.value || sysTourStepIndex.value !== index) return
  if (!found) {
    skipSysTourStep(index)
    return
  }
  sysTourSkippedCount.value = 0
  sysTourRef.value?.refresh?.()
}

const handleSysTourMissing = (index: number) => skipSysTourStep(index)

const handleSysTourChange = (index: number) => {
  sysTourStepIndex.value = index
  sysTour.persistStep(index)
}

/** 重播：只给自己播，不写全局完成态 */
const replaySystemTour = async () => {
  activeTab.value = 'models'
  sysTourStepIndex.value = 0
  sysTourSkipGuard = -1
  sysTourSkippedCount.value = 0
  await nextTick()
  sysTourActive.value = true
}

/** 点空白处收起接口格式下拉（触发器与选项都带了 @click.stop）。 */
const handleImageFormatOutsideClick = () => {
  if (imageFormatOpenKey.value) imageFormatOpenKey.value = null
}

onMounted(async () => {
  window.addEventListener('keydown', handleGlobalKeydown)
  window.addEventListener('click', handleImageFormatOutsideClick)
  // 从「同步 LDAP 用户」抽屉跳过来时带 ?cat=login：
  // 不做消费的话会落在首屏「常规设置」，用户还得自己找分组。
  if (route.query.cat === 'login') {
    activeConfigCategory.value = 'login'
  }

  if (route.query.tab === 'mcp') {
    router.replace('/dashboard/mcp')
    return
  }
  const requestedTab = route.query.tab
  if (requestedTab === 'models' || requestedTab === 'tools' || requestedTab === 'configs' || requestedTab === 'branding' || requestedTab === 'diagnostics' || requestedTab === 'logs' || (requestedTab === 'secrets' && userInfo.value?.role === 'admin')) {
    activeTab.value = requestedTab
  }
  await fetchConfigs()
  await fetchOAuth2Meta()
  fetchBrandingConfig()
  fetchModelsForConfigs()
  if (userInfo.value?.role === 'admin') {
    fetchLogConfig()
    fetchPartitions()
    refreshDockerPrebuildStatus(true)
  }

  // 引导起播：只有要动手配置的人（config_save）才播，桌面端限定，?tour=0 可关
  sysTourBootTimer = window.setTimeout(async () => {
    if (!canSave) return
    if (window.innerWidth < 768) return
    const tourQuery = new URLSearchParams(window.location.search).get('tour')
    if (tourQuery === '0' || tourQuery === 'off') return
    // 配置没拉到时锚点必然缺失，不播残缺引导
    if (!configGroups.value || Object.keys(configGroups.value).length === 0) return
    await sysTour.loadState()
    if (!sysTour.shouldAutoPlay()) return
    // 第 0 步讲 tab 栏，先把高亮落到「模型管理」
    activeTab.value = 'models'
    sysTourStepIndex.value = sysTour.initialStep()
    await nextTick()
    sysTourActive.value = true
  }, 700)
})

onUnmounted(() => {
  modelsFetchSeq += 1
  window.removeEventListener('keydown', handleGlobalKeydown)
  window.removeEventListener('click', handleImageFormatOutsideClick)
  stopDockerPrebuildTimer()
  if (sysTourBootTimer) window.clearTimeout(sysTourBootTimer)
})
</script>

<template>
  <div class="flex h-full min-h-0 flex-col gap-3 px-3 pt-2.5 sm:gap-6 sm:px-0 sm:pt-0">
    <div class="flex flex-shrink-0 flex-col gap-3">
      <h1 class="hidden text-xl font-semibold text-gray-900 sm:block sm:text-2xl">系统配置与运维</h1>
      <!-- Tabs：窄屏横向滚动，避免文字被挤成竖排；重播引导在滚动区之外，滚动时不会跟着滚走 -->
      <div class="-mx-1 flex items-center gap-2 px-1">
        <div class="min-w-0 flex-1 overflow-x-auto no-scrollbar" style="-webkit-overflow-scrolling: touch;">
          <div data-tour="sys-tabs" class="inline-flex min-w-full gap-1 rounded-lg bg-gray-100 p-1 sm:min-w-0">
          <button
            type="button"
            @click="activeTab = 'models'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'models' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <SparklesIcon class="mr-1.5 h-4 w-4 shrink-0" />
            模型管理
          </button>
          <button
            type="button"
            @click="activeTab = 'tools'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'tools' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <WrenchScrewdriverIcon class="mr-1.5 h-4 w-4 shrink-0" />
            工具管理
          </button>
          <button
            type="button"
            @click="activeTab = 'configs'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'configs' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <Cog6ToothIcon class="mr-1.5 h-4 w-4 shrink-0" />
            参数配置
          </button>
          <!-- 与左侧菜单的「系统管理 → 凭据中心」同一页，这里只是第二个入口（仅管理员） -->
          <button
            v-if="isAdmin"
            type="button"
            @click="activeTab = 'secrets'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'secrets' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <KeyIcon class="mr-1.5 h-4 w-4 shrink-0" />
            凭证中心
          </button>
          <button
            type="button"
            @click="activeTab = 'branding'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'branding' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <PaintBrushIcon class="mr-1.5 h-4 w-4 shrink-0" />
            品牌个性化
          </button>
          <button
            type="button"
            @click="activeTab = 'diagnostics'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'diagnostics' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <CpuChipIcon class="mr-1.5 h-4 w-4 shrink-0" />
            系统运维
          </button>
          <button
            v-if="userInfo?.role === 'admin'"
            type="button"
            @click="activeTab = 'logs'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'logs' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <CircleStackIcon class="mr-1.5 h-4 w-4 shrink-0" />
            日志管理
          </button>
          <button
            type="button"
            @click="activeTab = 'langfuse'"
            class="inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-3 py-2 text-xs font-medium transition-all duration-200 sm:px-4 sm:text-sm"
            :class="activeTab === 'langfuse' ? 'bg-white text-primary shadow' : 'text-gray-500 hover:text-gray-700'"
          >
            <ChartBarSquareIcon class="mr-1.5 h-4 w-4 shrink-0" />
            链路追踪
          </button>
          </div>
        </div>
        <!-- 系统配置引导播完后才出现；只重播给自己看，不动全局完成态 -->
        <button
          v-if="sysTour.isCompletedForCurrentVersion.value"
          type="button"
          class="inline-flex h-7 shrink-0 items-center gap-1 rounded-lg border border-transparent px-2 text-[11px] font-bold text-gray-400 transition-colors hover:border-primary/20 hover:bg-primary/5 hover:text-primary dark:text-gray-500"
          title="重看系统配置引导（只影响自己，不改动其他管理员的状态）"
          @click="replaySystemTour"
        >
          <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" /></svg>
          引导
        </button>
      </div>
    </div>

    <!-- Content Area -->
    <div class="min-h-0 flex-1 overflow-hidden">

      <div v-if="activeTab === 'models'" class="h-full min-h-0">
          <ModelRegistry @models-changed="fetchModelsForConfigs" />
      </div>

      <div v-else-if="activeTab === 'tools'" class="h-full min-h-0">
          <ToolRegistry />
      </div>

      <!-- 凭证中心 TAB：复用「系统管理 → 凭据中心」同一个 AdminSecretCenter 页面 -->
      <div v-else-if="activeTab === 'secrets' && isAdmin" class="h-full min-h-0 overflow-y-auto overflow-x-hidden pb-12 custom-scrollbar">
          <AdminSecretCenter />
      </div>

      <!-- LANGFUSE TAB：独立表 + 独立组件，与「参数配置」的键值表格无关 -->
      <div v-else-if="activeTab === 'langfuse'" class="h-full min-h-0">
          <LangfuseConfig />
      </div>

        <!-- LOGS TAB -->
       <div v-else-if="activeTab === 'logs' && userInfo?.role === 'admin'" class="space-y-4 sm:space-y-6 h-full overflow-y-auto overflow-x-hidden pb-12 custom-scrollbar">
         <!-- 左栏固定 264px，与「参数配置 / 系统运维」的左栏同宽：
              三个管理页来回切时不该出现「左边一会儿宽一会儿窄」的跳动。 -->
         <div class="grid grid-cols-1 gap-4 sm:gap-6 lg:grid-cols-[264px_minmax(0,1fr)] lg:gap-5">
           <!-- Left: Config -->
           <div class="bg-white shadow rounded-lg p-4 space-y-5">
             <div>
               <h3 class="text-[15px] font-semibold text-gray-900 flex items-center">
                 <Cog6ToothIcon class="w-5 h-5 mr-2 shrink-0 text-primary" />
                 日志保留策略
               </h3>
               <p class="text-sm text-gray-500 mt-1">控制系统操作审计日志与 Trace 步骤的物理留存时长</p>
             </div>
             
             <div class="space-y-4">
               <div>
                 <label class="block text-sm font-medium text-gray-700">日志保留天数</label>
                 <div class="mt-1 flex rounded-md shadow-sm">
                   <input
                     type="number"
                     v-model.number="retentionDays"
	                     @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
	                     @input="retentionDays && typeof retentionDays === 'number' ? retentionDays = Math.floor(retentionDays) : undefined"
                     min="1"
                     max="3650"
                     :disabled="!canSave"
                     class="focus:ring-primary focus:border-primary block w-full min-w-0 border border-gray-300 rounded-l-md bg-white disabled:bg-gray-100 p-2 text-right tabular-nums sm:text-sm disabled:opacity-70 disabled:cursor-not-allowed"
                   />
                   <span class="inline-flex shrink-0 items-center px-3 rounded-r-md border border-l-0 border-gray-300 bg-gray-50 text-gray-500 text-sm">
                     天
                   </span>
                 </div>
                 <p class="text-xs text-gray-400 mt-1.5 leading-relaxed">
                   * 日志超出天数后，后台定时任务（Scheduler）会在每日凌晨 2:00 自动物理 Drop 过期的整月分区进行无损回收。
                 </p>
               </div>
               
               <button
                 @click="saveLogConfig"
                 :disabled="savingLogConfig || !canSave"
                 class="w-full flex justify-center py-2 px-4 border border-transparent rounded-md shadow-sm text-sm font-medium text-white bg-primary hover:bg-primary-dark disabled:opacity-50"
               >
                 {{ savingLogConfig ? '保存中...' : '保存配置' }}
               </button>
             </div>

             <div class="border-t border-gray-100 pt-6">
               <h4 class="text-sm font-semibold text-gray-900">手动清理</h4>
               <p class="text-xs text-gray-500 mt-1">立即手动触发一次日志清理机制，系统会自动检查并释放超出配置天数的历史数据。</p>
               <button
                 @click="showCleanupConfirm = true"
                 :disabled="clearingLogs || !canSave"
                 class="mt-3 w-full flex justify-center py-2 px-4 border border-red-300 rounded-md shadow-sm text-sm font-medium text-red-700 bg-red-50 hover:bg-red-100 disabled:opacity-50"
               >
                 <TrashIcon class="h-4 w-4 mr-2" />
                 {{ clearingLogs ? '正在清理...' : '立即手动清理' }}
               </button>
             </div>
           </div>

           <!-- Right: Partitions（左栏固定 264px 后右栏就是剩下的那条轨道，
                不能再写 col-span-2——两栏栅格里跨两列会让它掉到下一行、占满整宽） -->
           <div class="min-w-0 bg-white shadow rounded-lg p-4 sm:p-6 flex flex-col justify-between">
             <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
               <div class="min-w-0">
                 <h3 class="text-base sm:text-lg font-medium text-gray-900 flex items-center">
                   <CircleStackIcon class="w-5 h-5 mr-2 shrink-0 text-primary" />
                   日志表分区状态
                 </h3>
                 <p class="text-xs sm:text-sm text-gray-500 mt-1">显示目前已自动挂载的分区表（MySQL Range Partitions）</p>
               </div>
               <button
                 @click="fetchPartitions"
                 :disabled="loadingPartitions"
                 class="inline-flex shrink-0 items-center px-3 py-1.5 border border-gray-300 rounded-md text-xs font-medium text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50"
               >
                 <span v-if="loadingPartitions" class="animate-spin h-3.5 w-3.5 mr-1 border-2 border-gray-400 border-t-transparent rounded-full"></span>
                 刷新状态
               </button>
             </div>

             <!-- 移动端（<768px）分区状态卡片列表：消除 4 列宽表横滑 -->
             <div class="md:hidden space-y-2.5 flex-1">
               <div v-if="partitions.length === 0 && !loadingPartitions" class="py-10 text-center text-xs text-gray-400 italic">
                 暂无分区数据（或系统运行在未分区单表模式下）
               </div>
               <div
                 v-for="(p, index) in partitions"
                 :key="`mobile-part-${index}`"
                 class="rounded-xl border border-gray-200/80 bg-gray-50/50 p-3 space-y-1.5"
               >
                 <div class="flex items-start justify-between gap-2">
                   <span class="font-mono text-xs font-semibold text-gray-900 break-all">{{ p.table_name }}</span>
                   <span class="inline-flex shrink-0 items-center px-2 py-0.5 rounded-full text-[11px] font-medium bg-primary/5 text-primary-dark border border-primary/10 font-mono">
                     {{ p.partition_name }}
                   </span>
                 </div>
                 <div class="flex items-center justify-between gap-2 text-xs text-gray-500">
                   <span class="truncate">范围：{{ p.data_range }}</span>
                   <span class="shrink-0 font-mono font-semibold text-gray-900 tabular-nums">{{ p.table_rows.toLocaleString() }} 行</span>
                 </div>
               </div>
             </div>

             <!-- 桌面端（md 及以上）保持原表格 -->
             <div class="hidden md:block overflow-x-auto flex-1 min-h-[300px]">
               <table class="min-w-full divide-y divide-gray-100 text-sm">
                 <thead>
                   <tr class="text-left text-xs font-medium text-gray-500 whitespace-nowrap bg-gray-50">
                     <th class="py-2.5 px-4">物理数据表</th>
                     <th class="py-2.5 px-4">分区名称</th>
                     <th class="py-2.5 px-4">数据承载范围</th>
                     <th class="py-2.5 px-4 text-right">估算行数 (TABLE_ROWS)</th>
                   </tr>
                 </thead>
                 <tbody class="divide-y divide-gray-50 text-gray-700">
                   <tr v-if="partitions.length === 0 && !loadingPartitions">
                     <td colspan="4" class="py-12 text-center text-gray-400 italic">暂无分区数据（或系统运行在未分区单表模式下）</td>
                   </tr>
                   <tr v-for="(p, index) in partitions" :key="index" class="hover:bg-gray-50/50 transition-colors">
                     <td class="py-3 px-4 font-mono text-xs text-gray-900">{{ p.table_name }}</td>
                     <td class="py-3 px-4">
                       <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-primary/5 text-primary-dark border border-primary/10 font-mono">
                         {{ p.partition_name }}
                       </span>
                     </td>
                     <td class="py-3 px-4 text-gray-500 text-xs">{{ p.data_range }}</td>
                     <td class="py-3 px-4 text-right font-mono text-gray-900 font-medium">{{ p.table_rows.toLocaleString() }}</td>
                   </tr>
                 </tbody>
               </table>
             </div>
           </div>
         </div>
       </div>

        <!-- DIAGNOSTICS TAB -->
        <div v-else-if="activeTab === 'diagnostics'" class="flex h-full min-h-0 flex-col gap-3 lg:flex-row lg:gap-4">
          <!-- 二级导航：窄屏横排成一行页签，宽屏才恢复左侧栏（左栏宽度在 lg 才生效，
               否则手机上会把右侧压到 200px 以下，标题/按钮折成竖排字）。
               宽屏取 264px，与「参数配置 / 日志管理」的左栏同宽。 -->
          <aside class="flex shrink-0 lg:w-[264px]">
            <!-- 通高白卡：左栏只放两个页签，别让下面的版面底色露出来 -->
            <div class="flex w-full flex-col rounded-xl border border-gray-200/80 bg-white p-2 shadow-sm lg:flex-1">
              <div class="hidden px-2 pb-1.5 pt-1 text-[10.5px] font-semibold tracking-wide text-gray-400 lg:block">系统运维</div>
              <div class="flex items-center gap-1 lg:flex-col lg:items-stretch lg:gap-0">
                <button
                  type="button"
                  class="flex flex-1 items-center justify-center gap-2 whitespace-nowrap rounded-lg px-2 py-1.5 text-[13px] transition-colors cursor-pointer lg:mb-0.5 lg:flex-none lg:justify-start"
                  :class="diagSection === 'diag' ? 'bg-primary/10 font-semibold text-primary ring-1 ring-primary/20' : 'text-gray-600 hover:bg-gray-50'"
                  @click="diagSection = 'diag'"
                >
                  <BoltIcon class="h-4 w-4 shrink-0" />
                  诊断
                </button>
                <button
                  type="button"
                  class="flex flex-1 items-center justify-center gap-2 whitespace-nowrap rounded-lg px-2 py-1.5 text-[13px] transition-colors cursor-pointer lg:flex-none lg:justify-start"
                  :class="diagSection === 'instances' ? 'bg-primary/10 font-semibold text-primary ring-1 ring-primary/20' : 'text-gray-600 hover:bg-gray-50'"
                  @click="diagSection = 'instances'"
                >
                  <ServerStackIcon class="h-4 w-4 shrink-0" />
                  实例
                  <span
                    v-if="instanceSummary.total"
                    class="ml-1 rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-bold text-emerald-700 lg:ml-auto"
                  >
                    {{ instanceSummary.online }}/{{ instanceSummary.total }}
                  </span>
                </button>
                <button
                  v-if="isAdmin"
                  type="button"
                  class="flex flex-1 items-center justify-center gap-2 whitespace-nowrap rounded-lg px-2 py-1.5 text-[13px] transition-colors cursor-pointer lg:flex-none lg:justify-start"
                  :class="diagSection === 'broadcast' ? 'bg-primary/10 font-semibold text-primary ring-1 ring-primary/20' : 'text-gray-600 hover:bg-gray-50'"
                  @click="diagSection = 'broadcast'"
                >
                  <MegaphoneIcon class="h-4 w-4 shrink-0" />
                  站内信群发
                </button>
                <button
                  v-if="isAdmin"
                  type="button"
                  class="flex flex-1 items-center justify-center gap-2 whitespace-nowrap rounded-lg px-2 py-1.5 text-[13px] transition-colors cursor-pointer lg:flex-none lg:justify-start"
                  :class="diagSection === 'email_broadcast' ? 'bg-primary/10 font-semibold text-primary ring-1 ring-primary/20' : 'text-gray-600 hover:bg-gray-50'"
                  @click="diagSection = 'email_broadcast'"
                >
                  <EnvelopeIcon class="h-4 w-4 shrink-0" />
                  邮件群发
                </button>
                </div>
              <div v-if="diagSection !== 'broadcast' && diagSection !== 'email_broadcast'" class="mt-auto hidden rounded-lg border border-dashed border-gray-200 bg-gray-50/60 px-2 py-1.5 text-[10.5px] leading-relaxed text-gray-500 lg:block">
                主 / 从只影响定时调度，其他能力每个实例都一样。
              </div>
            </div>
          </aside>
          <div v-show="diagSection === 'diag'" class="flex min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto overflow-x-hidden custom-scrollbar pb-6">
          <!-- 顶部：连接与能力检查区域（支持智能 Mini 摘要条折叠/展开） -->
          <div class="flex-shrink-0 transition-all duration-200">
            <!-- 状态 1：折叠态 Mini 状态胶囊栏 -->
            <div
              v-if="diagnosticsOverviewCollapsed"
              class="rounded-xl border border-gray-200/80 bg-white shadow-xs px-4 py-2.5 flex items-center justify-between gap-3 flex-wrap transition-all duration-200"
            >
              <!-- 左侧：标题与服务状态胶囊 -->
              <div class="flex items-center gap-3.5 flex-wrap min-w-0">
                <div class="flex items-center gap-2 text-xs font-semibold text-gray-800">
                  <div class="h-6 w-6 rounded-lg bg-primary/10 border border-primary/20 flex items-center justify-center text-primary shadow-xs">
                    <BoltIcon class="h-3.5 w-3.5" />
                  </div>
                  <span>服务概览</span>
                </div>

                <div class="h-3.5 w-[1px] bg-gray-200 hidden sm:block"></div>

                <!-- Redis 状态胶囊 -->
                <div class="flex items-center gap-1.5 text-xs">
                  <span class="text-gray-500 font-medium">Redis:</span>
                  <span v-if="results.redis === 'success'" class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/80">
                    <span class="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                    正常
                  </span>
                  <span v-else-if="results.redis === 'failed'" class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-50 text-rose-700 border border-rose-200/80">
                    <span class="h-1.5 w-1.5 rounded-full bg-rose-500"></span>
                    失败
                  </span>
                  <span v-else class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-gray-50 text-gray-500 border border-gray-200/80">
                    <span class="h-1.5 w-1.5 rounded-full bg-gray-400"></span>
                    待检测
                  </span>
                </div>

                <!-- 向量搜索状态胶囊 -->
                <div class="flex items-center gap-1.5 text-xs">
                  <span class="text-gray-500 font-medium">向量引擎:</span>
                  <span v-if="results.redis_vector === 'success' || redisVectorHealth?.ok" class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/80">
                    <span class="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                    就绪
                  </span>
                  <span v-else-if="results.redis_vector === 'failed' || (redisVectorHealth && !redisVectorHealth.ok)" class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-50 text-rose-700 border border-rose-200/80">
                    <span class="h-1.5 w-1.5 rounded-full bg-rose-500"></span>
                    异常
                  </span>
                  <span v-else class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-gray-50 text-gray-500 border border-gray-200/80">
                    <span class="h-1.5 w-1.5 rounded-full bg-gray-400"></span>
                    待检测
                  </span>
                </div>
              </div>

              <!-- 右侧：快捷检测 + 展开按钮 -->
              <div class="flex items-center gap-2 ml-auto">
                <button
                  @click="testConnection('redis')"
                  :disabled="loading.redis || !canSave"
                  class="inline-flex items-center py-1 px-2.5 rounded-lg text-xs font-medium text-white bg-primary hover:bg-primary/90 disabled:opacity-50 transition-all cursor-pointer shadow-xs"
                  title="快速测试 Redis 连接"
                >
                  <PlayIcon v-if="!loading.redis" class="h-3 w-3 mr-1" />
                  <span v-else class="animate-spin h-3 w-3 mr-1 border-2 border-white border-t-transparent rounded-full"></span>
                  {{ loading.redis ? '测试中...' : '测试连接' }}
                </button>

                <button
                  @click="toggleDiagnosticsOverview"
                  type="button"
                  class="inline-flex items-center gap-1 py-1 px-2 rounded-lg text-xs font-medium text-gray-600 hover:text-primary hover:bg-gray-100 transition-colors cursor-pointer"
                >
                  <span>展开卡片</span>
                  <ChevronDownIcon class="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <!-- 状态 2：展开态完整双卡片 -->
            <div v-else class="space-y-2">
              <!-- 卡片上方轻量操作栏（放收起按钮） -->
              <div class="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-gray-500">
                <span class="flex items-center gap-1.5 font-medium text-gray-600">
                  <span class="h-1.5 w-1.5 rounded-full bg-primary/80"></span>
                  服务连接与组件能力概览
                </span>
                <button
                  @click="toggleDiagnosticsOverview"
                  type="button"
                  class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1 text-xs font-medium text-gray-500 transition-colors hover:bg-gray-100 hover:text-primary cursor-pointer"
                >
                  <span>收起概览</span>
                  <ChevronUpIcon class="h-3.5 w-3.5" />
                </button>
              </div>

              <!-- 双卡片 Grid -->
              <div class="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <!-- Redis 连接卡片 -->
            <div class="rounded-xl border border-gray-200/80 bg-white shadow-sm hover:shadow-md transition-all duration-200 p-4 sm:p-5 flex flex-col justify-between">
              <div>
                <!-- 卡片头部与状态徽章 -->
                <div class="flex flex-wrap items-start justify-between gap-3">
                  <div class="flex items-center gap-3 min-w-0">
                    <div class="h-10 w-10 rounded-xl bg-primary/10 border border-primary/20 flex items-center justify-center flex-shrink-0 text-primary shadow-xs">
                      <CircleStackIcon class="h-5 w-5" />
                    </div>
                    <div class="min-w-0">
                      <div class="flex flex-wrap items-center gap-2">
                        <h3 class="whitespace-nowrap text-base font-semibold text-gray-900 tracking-tight">Redis 服务</h3>
                        <span class="text-[10px] font-mono text-gray-500 bg-gray-100/90 border border-gray-200/60 px-1.5 py-0.5 rounded">Core Cache</span>
                      </div>
                      <p class="text-xs text-gray-500 mt-0.5 truncate">缓存加速、会话维持与限流队列</p>
                    </div>
                  </div>

                  <!-- 状态徽章 Badge -->
                  <div class="flex-shrink-0">
                    <span v-if="results.redis === 'success'" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/80">
                      <span class="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                      连接正常
                    </span>
                    <span v-else-if="results.redis === 'failed'" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-rose-50 text-rose-700 border border-rose-200/80">
                      <span class="h-1.5 w-1.5 rounded-full bg-rose-500"></span>
                      连接失败
                    </span>
                    <span v-else class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-gray-50 text-gray-500 border border-gray-200/80">
                      <span class="h-1.5 w-1.5 rounded-full bg-gray-400"></span>
                      待检测
                    </span>
                  </div>
                </div>

                <!-- 架构信息条 -->
                <div class="mt-3.5 mb-3 py-1.5 px-3 rounded-lg bg-gray-50/80 border border-gray-100 text-xs text-gray-500 flex flex-wrap items-center justify-between gap-2">
                  <span class="flex min-w-0 items-center gap-1.5 text-gray-600">
                    <InformationCircleIcon class="h-3.5 w-3.5 text-gray-400 flex-shrink-0" />
                    <span>核心组件：分布式缓存与热点数据读写</span>
                  </span>
                  <span class="text-[10px] text-gray-400 font-mono">STANDALONE</span>
                </div>
              </div>

              <!-- 底部操作按钮组 -->
              <div class="border-t border-gray-100 pt-3 flex flex-wrap items-center justify-between gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <!-- 主按钮：测试连接 -->
                  <button
                    @click="testConnection('redis')"
                    :disabled="loading.redis || !canSave"
                    class="inline-flex items-center py-1.5 px-3.5 rounded-lg text-xs font-medium text-white bg-primary hover:bg-primary/90 active:scale-[0.98] transition-all shadow-xs disabled:opacity-50 whitespace-nowrap cursor-pointer"
                  >
                    <PlayIcon v-if="!loading.redis" class="h-3.5 w-3.5 mr-1.5 flex-shrink-0" />
                    <span v-else class="animate-spin h-3.5 w-3.5 mr-1.5 border-2 border-white border-t-transparent rounded-full flex-shrink-0"></span>
                    {{ loading.redis ? '测试中...' : '测试连接' }}
                  </button>

                  <!-- 辅助按钮：扫描 Keys -->
                  <button
                    @click="scanRedisKeys"
                    :disabled="loading.redis_scan || !canSave"
                    class="inline-flex items-center py-1.5 px-3 rounded-lg text-xs font-medium text-gray-700 bg-gray-100/80 hover:bg-gray-200/70 active:scale-[0.98] transition-all disabled:opacity-50 whitespace-nowrap cursor-pointer"
                  >
                    <MagnifyingGlassIcon v-if="!loading.redis_scan" class="h-3.5 w-3.5 mr-1.5 text-gray-500 flex-shrink-0" />
                    <span v-else class="animate-spin h-3.5 w-3.5 mr-1.5 border-2 border-gray-400 border-t-transparent rounded-full flex-shrink-0"></span>
                    {{ loading.redis_scan ? '扫描中...' : '扫描 Keys' }}
                  </button>
                </div>

                <!-- 风险维护操作：清理 Keys -->
                <button
                  @click="openClearConfirm"
                  :disabled="!canSave"
                  class="inline-flex items-center py-1.5 px-2.5 rounded-lg text-xs font-medium text-rose-600 hover:text-rose-700 hover:bg-rose-50 border border-transparent hover:border-rose-200/60 active:scale-[0.98] transition-all disabled:opacity-50 whitespace-nowrap cursor-pointer ml-auto"
                  title="按业务分组或全局清理缓存 Key"
                >
                  <TrashIcon class="h-3.5 w-3.5 mr-1 text-rose-500 flex-shrink-0" />
                  清理 Keys
                </button>
              </div>
            </div>

            <!-- Redis 向量搜索卡片 -->
            <div class="rounded-xl border border-gray-200/80 bg-white shadow-sm hover:shadow-md transition-all duration-200 p-4 sm:p-5 flex flex-col justify-between">
              <div>
                <!-- 卡片头部与状态徽章 -->
                <div class="flex flex-wrap items-start justify-between gap-3">
                  <div class="flex items-center gap-3 min-w-0">
                    <div class="h-10 w-10 rounded-xl bg-primary/10 border border-primary/20 flex items-center justify-center flex-shrink-0 text-primary shadow-xs">
                      <CpuChipIcon class="h-5 w-5" />
                    </div>
                    <div class="min-w-0">
                      <div class="flex flex-wrap items-center gap-2">
                        <h3 class="whitespace-nowrap text-base font-semibold text-gray-900 tracking-tight">Redis 向量搜索</h3>
                        <span class="text-[10px] font-mono text-gray-500 bg-gray-100/90 border border-gray-200/60 px-1.5 py-0.5 rounded">RediSearch</span>
                      </div>
                      <p class="text-xs text-gray-500 mt-0.5 truncate">检测会话摘要、长期记忆与本地向量引擎能力</p>
                    </div>
                  </div>

                  <!-- 状态徽章与详情切换 -->
                  <div class="flex items-center gap-2 flex-shrink-0">
                    <span v-if="results.redis_vector === 'success' || redisVectorHealth?.ok" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/80">
                      <span class="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                      引擎就绪
                    </span>
                    <span v-else-if="results.redis_vector === 'failed' || (redisVectorHealth && !redisVectorHealth.ok)" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-rose-50 text-rose-700 border border-rose-200/80">
                      <span class="h-1.5 w-1.5 rounded-full bg-rose-500"></span>
                      异常 / 未就绪
                    </span>
                    <span v-else class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-gray-50 text-gray-500 border border-gray-200/80">
                      <span class="h-1.5 w-1.5 rounded-full bg-gray-400"></span>
                      待检测
                    </span>

                    <button
                      v-if="redisVectorHealth"
                      @click="vectorHealthExpanded = !vectorHealthExpanded"
                      class="inline-flex items-center text-xs font-medium text-gray-500 hover:text-primary transition-colors py-1 px-2 rounded-lg hover:bg-gray-100 whitespace-nowrap cursor-pointer"
                    >
                      {{ vectorHealthExpanded ? '收起详情' : '查看详情' }}
                      <ChevronDownIcon class="h-3.5 w-3.5 ml-0.5 transition-transform duration-200" :class="vectorHealthExpanded ? 'rotate-180' : ''" />
                    </button>
                  </div>
                </div>

                <!-- 架构信息条 -->
                <div class="mt-3.5 mb-3 py-1.5 px-3 rounded-lg bg-gray-50/80 border border-gray-100 text-xs text-gray-500 flex flex-wrap items-center justify-between gap-2">
                  <span class="flex min-w-0 items-center gap-1.5 text-gray-600">
                    <InformationCircleIcon class="h-3.5 w-3.5 text-gray-400 flex-shrink-0" />
                    <span>检索算法：HNSW 向量近似邻近索引</span>
                  </span>
                  <span class="text-[10px] text-gray-400 font-mono">VECTOR EXTENSION</span>
                </div>
              </div>

              <!-- 底部操作按钮组 -->
              <div class="border-t border-gray-100 pt-3 flex flex-wrap items-center justify-between gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <!-- 主按钮：重新检测 -->
                  <button
                    @click="testRedisVectorSearch(true)"
                    :disabled="loading.redis_vector || !canSave"
                    class="inline-flex items-center py-1.5 px-3.5 rounded-lg text-xs font-medium text-white bg-primary hover:bg-primary/90 active:scale-[0.98] transition-all shadow-xs disabled:opacity-50 whitespace-nowrap cursor-pointer"
                  >
                    <PlayIcon v-if="!loading.redis_vector" class="h-3.5 w-3.5 mr-1.5 flex-shrink-0" />
                    <span v-else class="animate-spin h-3.5 w-3.5 mr-1.5 border-2 border-white border-t-transparent rounded-full flex-shrink-0"></span>
                    {{ loading.redis_vector ? '检测中...' : '重新检测' }}
                  </button>
                </div>

                <!-- 维护操作：重构本地向量数据 -->
                <button
                  @click="openRebuildConfirm"
                  :disabled="loading.rebuild_vector || !canSave"
                  class="inline-flex items-center py-1.5 px-3 rounded-lg text-xs font-medium text-amber-700 bg-amber-50 hover:bg-amber-100/80 border border-amber-200/70 active:scale-[0.98] transition-all disabled:opacity-50 whitespace-nowrap cursor-pointer ml-auto"
                >
                  <ArrowPathIcon v-if="!loading.rebuild_vector" class="h-3.5 w-3.5 mr-1.5 text-amber-600 flex-shrink-0" />
                  <span v-else class="animate-spin h-3.5 w-3.5 mr-1.5 border-2 border-amber-500 border-t-transparent rounded-full flex-shrink-0"></span>
                  {{ loading.rebuild_vector ? '重构中...' : '重构本地向量数据' }}
                </button>
              </div>

              <!-- 检测详情（默认收起，点击右上「查看详情」展开） -->
              <div v-if="vectorHealthExpanded && redisVectorHealth" class="mt-3.5 space-y-2.5 pt-3 border-t border-gray-100">
                <div
                  class="rounded-lg border p-3 text-xs"
                  :class="redisVectorHealth.ok ? 'bg-emerald-50/80 border-emerald-200/70 text-emerald-900' : 'bg-amber-50/80 border-amber-200/70 text-amber-900'"
                >
                  <div class="font-semibold">{{ redisVectorHealth.message }}</div>
                  <div v-if="redisVectorHealth.redis_host" class="mt-1 text-[11px] opacity-85">
                    当前连接：{{ redisVectorHealth.redis_host }}:{{ redisVectorHealth.redis_port }} / db {{ redisVectorHealth.redis_db }}
                  </div>
                  <ul v-if="!redisVectorHealth.ok && redisVectorHealth.hints?.length" class="list-disc pl-4 mt-2 space-y-1 text-[11px]">
                    <li v-for="(hint, i) in redisVectorHealth.hints" :key="i">{{ hint }}</li>
                  </ul>
                </div>

                <div v-if="redisVectorHealth?.checks?.length" class="border border-gray-100 rounded-lg overflow-hidden divide-y divide-gray-100">
                  <div
                    v-for="check in redisVectorHealth.checks"
                    :key="check.name"
                    class="flex items-start justify-between gap-3 px-3 py-2 bg-gray-50/40 text-xs"
                  >
                    <div>
                      <div class="font-medium text-gray-800">{{ check.name }}</div>
                      <div class="text-[11px] text-gray-500 mt-0.5">{{ check.message }}</div>
                    </div>
                    <span
                      class="flex-shrink-0 px-2 py-0.5 rounded-full text-[10px] font-semibold"
                      :class="check.passed ? 'bg-emerald-100 text-emerald-700' : 'bg-rose-100 text-rose-700'"
                    >
                      {{ check.passed ? '通过' : '失败' }}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

          <!-- 下方：诊断控制台 / Redis 浏览器（全宽一体化面板） -->
          <div class="flex-1 min-h-[520px] bg-white rounded-xl shadow-sm border border-gray-200/80 flex flex-col overflow-hidden">
            <div class="flex flex-shrink-0 flex-wrap items-center justify-between gap-2 border-b border-gray-100 bg-white/95 px-4 py-2.5">
              <!-- 分段控制器 Tab -->
              <div class="inline-flex p-0.5 bg-gray-100/90 rounded-lg border border-gray-200/40">
                <button
                  @click="diagSubTab = 'console'"
                  type="button"
                  class="flex cursor-pointer items-center whitespace-nowrap rounded-md px-3.5 py-1.5 text-xs transition-all duration-150"
                  :class="diagSubTab === 'console' ? 'bg-white text-gray-900 shadow-xs font-semibold' : 'text-gray-500 hover:text-gray-900 font-medium'"
                >
                  <CommandLineIcon class="w-3.5 h-3.5 mr-1.5" :class="diagSubTab === 'console' ? 'text-primary' : 'text-gray-400'" />
                  诊断控制台
                </button>
                <button
                  @click="diagSubTab = 'redis'"
                  type="button"
                  class="flex cursor-pointer items-center whitespace-nowrap rounded-md px-3.5 py-1.5 text-xs transition-all duration-150"
                  :class="diagSubTab === 'redis' ? 'bg-white text-gray-900 shadow-xs font-semibold' : 'text-gray-500 hover:text-gray-900 font-medium'"
                >
                  <CircleStackIcon class="w-3.5 h-3.5 mr-1.5" :class="diagSubTab === 'redis' ? 'text-primary' : 'text-gray-400'" />
                  Redis 浏览器
                </button>
              </div>

              <!-- 右侧控制项 -->
              <div class="flex items-center gap-2">
                <button
                  v-if="diagSubTab === 'console'"
                  @click="clearLogs"
                  type="button"
                  class="inline-flex items-center text-xs text-gray-400 hover:text-gray-600 px-2 py-1 rounded hover:bg-gray-100 transition-colors cursor-pointer"
                  title="清空控制台输出"
                >
                  <TrashIcon class="w-3 h-3 mr-1 text-gray-400" />
                  清空日志
                </button>
              </div>
            </div>

            <!-- Tab: Console -->
            <div v-if="diagSubTab === 'console'" class="flex-1 bg-gray-950 p-4 overflow-y-auto font-mono text-sm space-y-1 custom-scrollbar text-green-400">
              <div v-if="logs.length === 0" class="text-gray-500 italic text-xs">等待执行测试... 点击上方「测试连接」或「重新检测」开始输出诊断日志。</div>
              <div v-else v-for="(log, index) in logs" :key="index" class="text-green-400 break-all text-xs leading-relaxed">
                <span class="text-gray-600 mr-2 select-none">></span>{{ log }}
              </div>
            </div>

            <!-- Tab: Redis Browser -->
            <!-- 窄屏 Master-Detail 切屏（max-h-68dvh 单层流畅滚动防长列表撑爆高度），lg 及以上恢复左右双栏 -->
            <div v-else-if="diagSubTab === 'redis'" class="flex-1 flex flex-col gap-3 overflow-hidden p-3 sm:p-4 bg-gray-50/60 lg:flex-row lg:gap-0 lg:space-x-4">
              <!-- Left Column: Keys list -->
              <div
                class="max-h-[68dvh] min-h-[240px] flex-1 w-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white p-3 shadow-xs lg:h-full lg:max-h-none lg:flex-none lg:w-2/5"
                :class="selectedRedisKey ? 'hidden lg:flex' : 'flex'"
              >
                <!-- 一体化搜索栏 -->
                <div class="mb-3 relative flex items-center flex-shrink-0">
                  <div class="pointer-events-none absolute inset-y-0 left-0 pl-3 flex items-center">
                    <MagnifyingGlassIcon class="h-4 w-4 text-gray-400" />
                  </div>
                  <input
                    type="search"
                    v-model="redisPattern"
                    placeholder="匹配模式 (例如 * 或 nanzi:*)..."
                    @keyup.enter="fetchRedisKeys"
                    class="block w-full pl-9 pr-[4.5rem] py-1.5 border border-gray-200 rounded-lg text-xs bg-gray-50/70 placeholder-gray-400 focus:bg-white focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary transition-all"
                  />
                  <div class="absolute inset-y-0 right-1 flex items-center pr-0.5">
                    <button
                      @click="fetchRedisKeys"
                      :disabled="redisKeysLoading"
                      type="button"
                      class="inline-flex items-center px-2.5 py-1 rounded-md text-xs font-medium text-white bg-primary hover:bg-primary/90 active:scale-95 disabled:opacity-50 transition-all cursor-pointer shadow-xs"
                    >
                      <span v-if="redisKeysLoading" class="animate-spin h-3 w-3 border-2 border-white border-t-transparent rounded-full mr-1"></span>
                      搜索
                    </button>
                  </div>
                </div>

                <div class="flex-1 overflow-y-auto min-h-0 custom-scrollbar border border-gray-100 rounded-lg">
                  <div v-if="redisKeys.length === 0 && !redisKeysLoading" class="p-8 text-center text-gray-400 italic text-xs">
                    无匹配的 Redis Keys
                  </div>
                  <div v-else-if="redisKeysLoading" class="p-12 text-center text-gray-400 flex flex-col items-center">
                    <span class="animate-spin h-7 w-7 border-2 border-primary border-t-transparent rounded-full mb-2"></span>
                    <span class="text-xs">正在扫描键名...</span>
                  </div>
                  <div v-else class="divide-y divide-gray-100">
                    <!-- 分组工具条：分组数 > 1 时提供一键展开/收起 -->
                    <div
                      v-if="redisKeyGroups.length > 1"
                      class="flex items-center justify-between px-3 py-1.5 bg-gray-50/90 backdrop-blur text-xs text-gray-500 sticky top-0 z-10 border-b border-gray-100"
                    >
                      <span class="font-medium text-gray-600 text-[11px]">
                        <span class="text-gray-900 font-semibold">{{ redisKeyGroups.length }}</span> 个业务分组 · 共 <span class="text-primary font-semibold">{{ redisKeys.length }}</span> 个 Key
                      </span>
                      <button @click="toggleAllRedisGroups" class="text-[11px] text-primary hover:underline font-medium cursor-pointer">
                        {{ allRedisGroupsExpanded ? '全部收起' : '全部展开' }}
                      </button>
                    </div>

                    <div v-for="group in redisKeyGroups" :key="group.id">
                      <!-- 组头：左侧折叠展开，右侧类型汇总与删除该组全部 key -->
                      <div
                        class="w-full flex items-center justify-between gap-1.5 px-2.5 py-1.5 transition-colors group hover:bg-gray-50/80"
                        :class="redisKeyGroups.length > 1 ? 'cursor-pointer' : 'cursor-default'"
                        :title="group.desc"
                      >
                        <!-- 折叠/展开触发区 -->
                        <div
                          @click="toggleRedisGroup(group.id)"
                          class="flex items-center gap-1.5 min-w-0 flex-1 py-0.5 select-none"
                        >
                          <ChevronDownIcon
                            class="h-3 w-3 flex-shrink-0 text-gray-400 transition-transform"
                            :class="isRedisGroupExpanded(group.id) ? '' : '-rotate-90'"
                          />
                          <span class="text-xs font-semibold text-gray-800 truncate">{{ group.id }}</span>
                          <span class="text-[10px] text-gray-400 flex-shrink-0 font-mono">{{ group.keys.length }}</span>
                        </div>

                        <!-- 右侧：类型汇总徽章 + 删除分组全部 Key 按钮 -->
                        <div class="ml-auto flex items-center justify-end gap-1.5 flex-shrink-0">
                          <span
                            v-for="item in group.typeSummary"
                            :key="item.type"
                            class="px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase border"
                            :class="group.chip"
                          >
                            {{ item.type }}×{{ item.count }}
                          </span>

                          <!-- 删除此分组全部 Key -->
                          <button
                            v-if="canSave && group.keys.length > 0"
                            @click.stop="confirmDeleteGroup(group)"
                            :disabled="deletingGroupLoading"
                            type="button"
                            class="p-1 rounded-md text-gray-400 hover:text-rose-600 hover:bg-rose-50 border border-transparent hover:border-rose-200/60 transition-all opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus:opacity-100 cursor-pointer"
                            :title="`清空「${group.id}」分组下的全部 ${group.keys.length} 个 Key`"
                          >
                            <TrashIcon class="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>

                      <!-- 组内 Key -->
                      <div v-if="isRedisGroupExpanded(group.id)" class="border-t border-gray-100">
                        <div
                          v-for="key in group.keys"
                          :key="key.name"
                          @click="fetchRedisKeyDetail(key.name)"
                          class="pl-6 pr-2.5 py-2 hover:bg-gray-50 cursor-pointer flex items-center justify-between transition-colors duration-150"
                          :class="selectedRedisKey === key.name ? 'bg-primary/5 hover:bg-primary/5' : ''"
                        >
                          <span class="text-xs font-mono break-all text-gray-700 font-medium select-all" :class="selectedRedisKey === key.name ? 'text-primary font-bold' : ''">
                            {{ key.name }}
                          </span>
                          <span class="ml-2 flex-shrink-0 px-2 py-0.5 rounded text-[10px] font-bold uppercase" :class="
                            key.type === 'string' ? 'bg-green-50 text-green-700 border border-green-100' :
                            key.type === 'hash' ? 'bg-primary/5 text-primary-dark border border-primary/10' :
                            key.type === 'list' ? 'bg-yellow-50 text-yellow-700 border border-yellow-100' :
                            'bg-gray-50 text-gray-600 border border-gray-100'
                          ">
                            {{ key.type }}
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
                <div class="mt-2 text-[10px] text-gray-400 font-mono text-right flex-shrink-0">
                  显示最多 5000 条结果
                </div>
              </div>

              <!-- Right Column: Key detail（窄屏选中 Key 后全屏展示并带返回键） -->
              <div
                class="max-h-[68dvh] min-h-[240px] flex-1 flex-col overflow-hidden rounded-lg border border-gray-200 bg-white p-3.5 sm:p-4 lg:h-full lg:max-h-none"
                :class="selectedRedisKey ? 'flex' : 'hidden lg:flex'"
              >
                <div class="mb-2.5 flex items-center justify-between lg:hidden">
                  <button
                    type="button"
                    class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1 text-xs font-semibold text-gray-700 hover:bg-gray-100"
                    @click="backToMobileRedisList"
                  >
                    ← Key 列表
                  </button>
                </div>
                <div v-if="redisDetailLoading" class="flex-1 flex flex-col items-center justify-center">
                  <span class="animate-spin h-8 w-8 border-2 border-primary border-t-transparent rounded-full mb-2"></span>
                  <p class="text-gray-400 text-xs">正在加载详情...</p>
                </div>
                <div v-else-if="redisKeyDetail" class="flex flex-col h-full min-h-0">
                  <!-- Header detail info -->
                  <div class="border-b border-gray-100 pb-3 mb-3 flex items-start justify-between flex-shrink-0">
                    <div class="space-y-1 min-w-0 pr-2">
                      <div class="flex items-center space-x-2">
                        <h3 class="text-sm font-bold text-gray-900 break-all font-mono select-all">
                          {{ redisKeyDetail.name }}
                        </h3>
                      </div>
                      <div class="flex items-center space-x-2 text-[10px]">
                        <span class="px-1.5 py-0.5 rounded-full font-bold uppercase bg-primary/5 text-primary-dark border border-primary/10">
                          {{ redisKeyDetail.type }}
                        </span>
                        <span class="font-mono text-gray-500">
                          TTL: {{ redisKeyDetail.ttl === -1 ? '永不过期 (-1)' : redisKeyDetail.ttl === -2 ? '已过期 (-2)' : `${redisKeyDetail.ttl} 秒` }}
                        </span>
                      </div>
                    </div>

                    <button
                      @click="confirmDeleteKey(redisKeyDetail.name)"
                      title="删除此键"
                      class="inline-flex items-center p-1.5 border border-red-200 rounded-md text-red-700 bg-red-50 hover:bg-red-100 transition-colors shadow-sm"
                    >
                      <TrashIcon class="h-3.5 w-3.5" />
                    </button>
                  </div>

                  <!-- Value area -->
                  <div class="flex-1 min-h-0 overflow-y-auto bg-gray-950 rounded-lg p-3 font-mono text-[11px] text-green-400 custom-scrollbar border border-gray-950">
                    <pre class="whitespace-pre-wrap break-all select-text selection:bg-primary/30">{{ formatRedisValue(redisKeyDetail.value) }}</pre>
                  </div>
                </div>
                <div v-else class="flex-1 flex flex-col items-center justify-center text-gray-400">
                  <CircleStackIcon class="h-10 w-10 text-gray-200 mb-2" />
                  <p class="text-xs">请从左侧列表选择一个 Key 查看详细内容</p>
                </div>
              </div>
            </div>
          </div>
          </div>

          <!-- 实例：多节点心跳（数据来自共享 Redis，15s 自动刷新） -->
          <div v-show="diagSection === 'instances'" class="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto overflow-x-hidden custom-scrollbar pb-6">
            <InstanceNodesPanel @summary="onInstanceSummary" />
          </div>

          <!-- 站内信群发 / 邮件群发：仅 admin 可见（后端 /broadcast 端点同样 require_admin） -->
          <SystemBroadcastPanel v-if="isAdmin && diagSection === 'broadcast'" />
          <EmailBroadcastPanel v-if="isAdmin && diagSection === 'email_broadcast'" />
        </div>

      <!-- BRANDING TAB -->
      <div v-else-if="activeTab === 'branding'" class="h-full overflow-y-auto overflow-x-hidden pb-6 custom-scrollbar lg:overflow-hidden lg:pb-0">
        <div class="w-full lg:grid lg:h-full lg:min-h-0 lg:grid-cols-[minmax(0,1.04fr)_minmax(0,0.96fr)] lg:gap-6">
          <!-- 左栏：桌面端上方表单独立滚动、底部保存栏固定不穿帮；移动端自然流式滚动 -->
          <div class="flex flex-col gap-4 lg:h-full lg:min-h-0 lg:gap-3">
            <div class="space-y-4 lg:flex-1 lg:min-h-0 lg:overflow-y-auto lg:pr-1.5 lg:pb-2 custom-scrollbar">
              <!-- 总开关 -->
            <div class="flex items-center justify-between gap-3 bg-white shadow-sm border border-gray-200/80 rounded-xl p-4 sm:p-5">
              <div class="min-w-0">
                <div class="flex items-center gap-2 flex-wrap">
                  <h3 class="text-base sm:text-lg font-bold text-gray-900">品牌个性化</h3>
                  <span
                    class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium"
                    :class="brandingConfig.enabled ? 'bg-emerald-50 text-emerald-700' : 'bg-gray-100 text-gray-500'"
                  >
                    <span
                      class="w-1.5 h-1.5 rounded-full"
                      :class="brandingConfig.enabled ? 'bg-emerald-500' : 'bg-gray-400'"
                    />
                    {{ brandingConfig.enabled ? '已开启' : '未开启' }}
                  </span>
                </div>
                <p class="text-xs sm:text-sm text-gray-500 mt-1">开启后可自定义产品名称、登录页、图标与联系信息</p>
              </div>
              <Switch v-model="brandingConfig.enabled" :disabled="!canSave" />
            </div>

            <fieldset :disabled="!brandingConfig.enabled || !canSave" class="space-y-4 disabled:opacity-60">
              <!-- 分组 1：品牌标识 -->
              <section class="bg-white shadow-sm border border-gray-200/80 rounded-xl p-4 sm:p-5 space-y-4">
                <div class="flex items-center justify-between gap-2 pb-3 border-b border-gray-100">
                  <h4 class="text-sm font-semibold text-gray-900">品牌标识</h4>
                  <span class="text-xs text-gray-400">名称、图标与默认助手</span>
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <div class="flex items-center justify-between gap-2 mb-1">
                      <label class="block text-sm font-medium text-gray-700">产品名称</label>
                      <button
                        type="button"
                        class="hidden lg:inline-flex items-center text-[11px] text-gray-400 hover:text-primary px-1.5 py-0.5 rounded-full border border-gray-200 hover:border-primary/40 transition-colors"
                        @click="focusBrandingPreview('product_name', true)"
                      >
                        预览位置 ↗
                      </button>
                    </div>
                    <input
                      v-model="brandingConfig.product_name"
                      type="text"
                      class="block w-full rounded-lg border-gray-300 shadow-sm focus:border-primary focus:ring-primary text-sm"
                      placeholder="NanZi AI Agent"
                      @focus="focusBrandingPreview('product_name')"
                    />
                    <p class="text-xs text-gray-400 mt-1">影响浏览器标题、左侧菜单栏名称、登录页</p>
                  </div>

                  <div>
                    <div class="flex items-center justify-between gap-2 mb-1">
                      <label class="block text-sm font-medium text-gray-700">默认智能助手名称</label>
                      <button
                        type="button"
                        class="hidden lg:inline-flex items-center text-[11px] text-gray-400 hover:text-primary px-1.5 py-0.5 rounded-full border border-gray-200 hover:border-primary/40 transition-colors"
                        @click="focusBrandingPreview('agent_name', true)"
                      >
                        预览位置 ↗
                      </button>
                    </div>
                    <input
                      v-model="brandingConfig.default_agent_name"
                      type="text"
                      class="block w-full rounded-lg border-gray-300 shadow-sm focus:border-primary focus:ring-primary text-sm"
                      placeholder="NanZi · AI"
                      @focus="focusBrandingPreview('agent_name')"
                    />
                    <p class="text-xs text-gray-400 mt-1">未单独指定智能体时的默认对话助手名称（例如：Nexus AI）</p>
                  </div>
                </div>

                <div>
                  <div class="flex items-center justify-between gap-2 mb-1.5">
                    <label class="block text-sm font-medium text-gray-700">Logo / Favicon</label>
                    <button
                      type="button"
                      class="hidden lg:inline-flex items-center text-[11px] text-gray-400 hover:text-primary px-1.5 py-0.5 rounded-full border border-gray-200 hover:border-primary/40 transition-colors"
                      @click="focusBrandingPreview('logo', true)"
                    >
                      预览位置 ↗
                    </button>
                  </div>
                  <div class="flex items-center gap-3.5 p-3 rounded-lg border border-gray-200/90 bg-gray-50/50">
                    <img
                      :src="brandingThumbSrc"
                      alt="Logo 预览"
                      class="w-12 h-12 rounded-lg border border-gray-200 object-cover bg-white shrink-0"
                      @error="onBrandingThumbError"
                    />
                    <div class="flex-1 min-w-0 space-y-2">
                      <div class="flex items-center flex-wrap gap-2.5">
                        <button
                          type="button"
                          class="inline-flex items-center px-3 py-1.5 text-xs font-medium rounded-lg border border-primary/30 bg-blue-50/80 text-primary hover:bg-blue-100/70 disabled:opacity-50 transition-colors"
                          :disabled="brandingIconUploading || !brandingConfig.enabled"
                          @click="triggerBrandingIconUpload"
                        >
                          {{ brandingIconUploading ? '上传中...' : '上传图片' }}
                        </button>
                        <button
                          v-if="isCustomBrandingIcon"
                          type="button"
                          class="text-xs text-gray-500 hover:text-gray-700 disabled:opacity-50"
                          :disabled="brandingIconResetting"
                          @click="resetBrandingIcon"
                        >
                          {{ brandingIconResetting ? '还原中...' : '还原默认' }}
                        </button>
                        <button
                          type="button"
                          class="ml-auto text-xs text-gray-400 hover:text-primary transition-colors"
                          @click="brandingShowCustomIconUrl = !brandingShowCustomIconUrl"
                        >
                          {{ brandingShowCustomIconUrl ? '收起路径 ▴' : '自定义路径 ▾' }}
                        </button>
                      </div>
                      <div v-show="brandingShowCustomIconUrl">
                        <input
                          v-model="brandingConfig.icon_url"
                          type="text"
                          class="block w-full rounded-lg border-gray-300 shadow-sm focus:border-primary focus:ring-primary text-xs font-mono"
                          placeholder="/favicon.svg 或 /branding/icon.png"
                          @focus="focusBrandingPreview('logo')"
                        />
                      </div>
                      <input
                        ref="brandingIconInput"
                        type="file"
                        accept="image/png,image/jpeg,image/webp,image/svg+xml"
                        class="hidden"
                        @change="onBrandingIconSelected"
                      />
                    </div>
                  </div>
                  <p class="text-xs text-gray-400 mt-1.5">用于登录页、侧栏左上角与浏览器标签（PNG/JPEG/WebP/SVG，最大 512KB）。iPhone 桌面图标是另一张自动生成的满版不透明图，在下方「iPhone 桌面图标」里预览与调整</p>
                </div>

                <div @click="focusBrandingPreview('ios_icon')">
                  <BrandingAppleTouchIcon
                    :icon-url="isCustomBrandingIcon ? brandingConfig.icon_url : ''"
                    :ready-url="brandingConfig.apple_touch_icon_url"
                    :enabled="brandingConfig.enabled"
                    v-model="brandingConfig.apple_touch_icon_params"
                    @saved="onAppleTouchIconSaved"
                  />
                </div>
              </section>

              <!-- 分组 2：登录页定制 -->
              <section class="bg-white shadow-sm border border-gray-200/80 rounded-xl p-4 sm:p-5 space-y-4">
                <div class="flex items-center justify-between gap-2 pb-3 border-b border-gray-100">
                  <h4 class="text-sm font-semibold text-gray-900">登录页定制</h4>
                  <span class="text-xs text-gray-400">副标题、SSO 入口与底部版权</span>
                </div>

                <div>
                  <div class="flex items-center justify-between gap-2 mb-1">
                    <label class="block text-sm font-medium text-gray-700">登录页副标题</label>
                    <button
                      type="button"
                      class="hidden lg:inline-flex items-center text-[11px] text-gray-400 hover:text-primary px-1.5 py-0.5 rounded-full border border-gray-200 hover:border-primary/40 transition-colors"
                      @click="focusBrandingPreview('subtitle', true)"
                    >
                      预览位置 ↗
                    </button>
                  </div>
                  <input
                    v-model="brandingConfig.login_subtitle"
                    type="text"
                    class="block w-full rounded-lg border-gray-300 shadow-sm focus:border-primary focus:ring-primary text-sm"
                    placeholder="Your Intelligent Agent Platform"
                    @focus="focusBrandingPreview('subtitle')"
                  />
                </div>

                <div class="flex items-center justify-between gap-3 py-2 border-t border-gray-100">
                  <div class="min-w-0 cursor-pointer" @click="focusBrandingPreview('sso')">
                    <p class="text-sm font-medium text-gray-700">隐藏登录页 SSO</p>
                    <p class="text-xs text-gray-400">开启后登录页不再显示 SSO 登录 Tab</p>
                  </div>
                  <Switch v-model="brandingConfig.hide_login_sso" class="shrink-0" @update:model-value="focusBrandingPreview('sso')" />
                </div>

                <div class="pt-2 border-t border-gray-100">
                  <div class="flex items-center justify-between gap-2 mb-1">
                    <label class="block text-sm font-medium text-gray-700">版权信息</label>
                    <button
                      type="button"
                      class="hidden lg:inline-flex items-center text-[11px] text-gray-400 hover:text-primary px-1.5 py-0.5 rounded-full border border-gray-200 hover:border-primary/40 transition-colors"
                      @click="focusBrandingPreview('copyright', true)"
                    >
                      预览位置 ↗
                    </button>
                  </div>
                  <textarea
                    v-model="brandingConfig.copyright_text"
                    rows="2"
                    class="block w-full rounded-lg border-gray-300 shadow-sm focus:border-primary focus:ring-primary text-sm"
                    placeholder="© 2026 公司名称 · All Rights Reserved"
                    @focus="focusBrandingPreview('copyright')"
                  />
                  <p class="text-xs text-gray-400 mt-1">启用品牌个性化后，显示在登录页底部（小字展示，支持换行）</p>
                </div>
              </section>

              <!-- 分组 3：关于与联系信息 -->
              <section class="bg-white shadow-sm border border-gray-200/80 rounded-xl p-4 sm:p-5 space-y-4">
                <div class="flex items-center justify-between gap-2 pb-3 border-b border-gray-100">
                  <h4 class="text-sm font-semibold text-gray-900">关于与联系信息</h4>
                  <span class="text-xs text-gray-400">账户菜单「关于」与个人中心展示</span>
                </div>

                <div class="flex items-center justify-between gap-3 py-2 border-t border-gray-100">
                  <div class="min-w-0 cursor-pointer" @click="focusBrandingPreview('version_link')">
                    <p class="text-sm font-medium text-gray-700">隐藏版本号外链</p>
                    <p class="text-xs text-gray-400">开启后账户菜单「关于」里不再显示仓库外链、版本检测与更新日志入口</p>
                  </div>
                  <Switch v-model="brandingConfig.hide_version_link" class="shrink-0" @update:model-value="focusBrandingPreview('version_link')" />
                </div>

                <div class="pt-2 border-t border-gray-100">
                  <div class="flex items-center justify-between gap-2 mb-1">
                    <label class="block text-sm font-medium text-gray-700">联系信息（Markdown）</label>
                    <button
                      type="button"
                      class="hidden lg:inline-flex items-center text-[11px] text-gray-400 hover:text-primary px-1.5 py-0.5 rounded-full border border-gray-200 hover:border-primary/40 transition-colors"
                      @click="focusBrandingPreview('contact_md', true)"
                    >
                      实时渲染预览 ↗
                    </button>
                  </div>
                  <textarea
                    v-model="brandingConfig.contact_markdown"
                    rows="6"
                    class="block w-full rounded-lg border-gray-300 shadow-sm focus:border-primary focus:ring-primary text-sm font-mono"
                    placeholder="支持 Markdown，将在「个人中心 → 我的权限 → 关于」中展示"
                    @focus="focusBrandingPreview('contact_md')"
                  />
                </div>
              </section>
            </fieldset>
            </div>

            <!-- 吸底保存栏 -->
            <div class="sticky bottom-0 z-10 lg:static shrink-0 bg-white/95 backdrop-blur border border-gray-200/90 rounded-xl shadow-md px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div class="flex items-center gap-2 text-xs sm:text-sm" :class="brandingDirtyCount > 0 ? 'text-amber-700 font-medium' : 'text-gray-500'">
                <span
                  class="w-2 h-2 rounded-full shrink-0"
                  :class="brandingDirtyCount > 0 ? 'bg-amber-500 ring-4 ring-amber-500/20' : 'bg-gray-300'"
                />
                <span>{{ brandingDirtyCount > 0 ? `有 ${brandingDirtyCount} 项未保存的更改` : '当前配置已保存' }}</span>
              </div>
              <div class="flex items-center gap-2 w-full sm:w-auto">
                <button
                  v-if="brandingDirtyCount > 0"
                  type="button"
                  :disabled="brandingSaving"
                  class="px-3.5 py-2 text-sm font-medium rounded-lg border border-gray-300 text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50 shrink-0"
                  @click="discardBrandingChanges"
                >
                  放弃更改
                </button>
                <button
                  type="button"
                  :disabled="brandingSaving || !canSave"
                  class="inline-flex w-full sm:w-auto items-center justify-center px-6 py-2.5 sm:py-2 text-sm font-medium rounded-lg sm:rounded-md text-white bg-primary hover:bg-primary/90 disabled:opacity-50"
                  @click="saveBrandingConfig"
                >
                  {{ brandingSaving ? '保存中...' : '保存品牌配置' }}
                </button>
              </div>
            </div>
          </div>

          <!-- 右栏：桌面端实时预览铺满右侧空间（移动端空间有限，自动隐藏） -->
          <aside class="hidden lg:flex lg:flex-col lg:h-full lg:min-h-0 lg:overflow-y-auto custom-scrollbar pb-1">
            <BrandingLivePreview
              :config="brandingConfig"
              :active-field="brandingPreviewField"
              :focus-seq="brandingPreviewSeq"
              :force-switch="brandingPreviewForceSwitch"
            />
          </aside>
        </div>
      </div>

      <!-- CONFIGS TAB
           移动端：整体一个滚动容器（左栏此时是横向选择条）。
           桌面端：左右两栏各自独立滚动，互不干扰——
           左侧分组列表再长也能自己滚到底，右侧切组定位也不会牵动左栏。 -->
      <div v-else-if="activeTab === 'configs'" class="h-full overflow-y-auto overflow-x-hidden custom-scrollbar md:overflow-hidden">
         <div v-if="configLoading" class="flex justify-center py-20">
             <div class="animate-spin rounded-full h-8 w-8 border-b-2 border-primary"></div>
         </div>
         <div v-else-if="!orderedCategories.length" class="py-10 text-center text-sm text-gray-400">暂无可用配置项</div>
         <div v-else class="md:grid md:h-full md:min-h-0 md:grid-cols-[264px_minmax(0,1fr)] md:gap-5">
             <!-- 移动端（<768px）：全局参数搜索框 + 横向可滚动分组胶囊（补齐原桌面左栏丢失的搜索能力） -->
             <div class="mb-2.5 space-y-2 md:hidden">
                <div class="relative">
                   <div class="flex items-center gap-2 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 shadow-2xs focus-within:border-primary focus-within:ring-2 focus-within:ring-primary/20">
                      <MagnifyingGlassIcon class="h-4 w-4 shrink-0 text-gray-400" />
                      <input
                        v-model="configSearchQuery"
                        type="search"
                        placeholder="搜索全部参数名或说明…"
                        class="w-full border-0 bg-transparent p-0 text-xs text-gray-700 placeholder:text-gray-400 focus:outline-none focus:ring-0"
                        @focus="configSearchOpen = true"
                        @blur="closeConfigSearchLater"
                        @click="configSearchOpen = true"
                      />
                      <button
                        v-if="configSearchQuery"
                        type="button"
                        @click="configSearchQuery = ''"
                        class="shrink-0 text-gray-400 hover:text-gray-600 transition-colors"
                        title="清空搜索"
                      >
                        <XMarkIcon class="h-4 w-4" />
                      </button>
                   </div>
                   <div
                     v-if="configSearchOpen && configSearchQuery"
                     class="absolute left-0 right-0 z-30 mt-1 max-h-60 overflow-y-auto rounded-lg border border-gray-200 bg-white shadow-xl custom-scrollbar"
                   >
                      <template v-if="configSearchResults.length">
                         <div
                           v-for="res in configSearchResults"
                           :key="`m-cfg-${res.item.key}`"
                           class="flex cursor-pointer items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-primary/5 transition-colors"
                           @mousedown.prevent="selectConfigSearchResult(res)"
                         >
                            <span class="min-w-0">
                               <span class="block truncate font-medium text-gray-800">{{ configTitleOf(res.item) }}</span>
                               <span class="block truncate font-mono text-[10.5px] text-gray-400">{{ res.item.key }}</span>
                            </span>
                            <span class="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-medium text-gray-500">{{ getCategoryLabel(res.category) }}</span>
                         </div>
                      </template>
                      <div v-else class="px-3 py-3 text-center text-xs text-gray-400">未找到匹配的参数</div>
                   </div>
                </div>
                <div class="flex min-h-[26px] items-center gap-1.5 overflow-x-auto pb-0.5 -mx-1 px-1 no-scrollbar">
                   <button
                      v-for="chip in configQuickFilterChips"
                      :key="`m-${chip.mode}`"
                      type="button"
                      class="inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] transition-colors cursor-pointer"
                      :class="configQuickFilter === chip.mode
                        ? 'border-primary/40 bg-primary/10 font-semibold text-primary'
                        : 'border-gray-200 bg-white text-gray-500'"
                      @click="configQuickFilter = chip.mode"
                   >
                      <span>{{ chip.label }}</span>
                      <span
                         v-if="chip.count !== null"
                         class="rounded-full px-1 text-[10px] font-bold tabular-nums"
                         :class="configQuickFilter === chip.mode ? 'bg-primary/15 text-primary' : 'bg-gray-100 text-gray-500'"
                      >{{ chip.count }}</span>
                   </button>
                </div>
                <div class="flex items-center gap-2 overflow-x-auto pb-1 -mx-1 px-1 no-scrollbar">
                <button
                   v-for="cat in configNavFlatCats"
                   :key="cat"
                   type="button"
                   @click="selectConfigCategory(cat)"
                   class="inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer"
                   :class="configQuickFilter === 'all' && cat === realizedActiveCategory
                     ? 'border-primary bg-primary text-white shadow-md shadow-primary/20'
                     : 'border-gray-200 bg-white text-gray-600 hover:border-primary/30 hover:text-primary'"
                >
                   <component :is="getCategoryIcon(String(cat))" class="h-3.5 w-3.5" />
                   {{ getCategoryLabel(String(cat)) }}
                   <div
                      v-if="changedConfigCountFor(String(cat)) > 0 || totalConfigCountFor(String(cat)) > 0"
                      class="inline-flex items-center gap-1"
                   >
                      <span
                         v-if="changedConfigCountFor(String(cat)) > 0"
                         class="h-1.5 w-1.5 rounded-full bg-amber-400 ring-1 ring-white/80 animate-pulse"
                         :title="`${changedConfigCountFor(String(cat))} 项未保存`"
                      ></span>
                      <span
                         class="rounded-full px-1.5 py-0.5 text-[10px] font-bold leading-none tabular-nums"
                         :class="cat === realizedActiveCategory ? 'bg-white/20 text-white' : 'bg-gray-100 text-gray-500'"
                         :title="`共 ${totalConfigCountFor(String(cat))} 项`"
                      >{{ totalConfigCountFor(String(cat)) }}</span>
                   </div>
                </button>
                </div>
             </div>
             <!-- 桌面端：左侧组导航栏（独立滚动；⌘K 命令面板触发 + 全站视图切换 + 模块状态胶囊） -->
             <aside class="hidden md:block md:h-full md:min-h-0 md:overflow-y-auto custom-scrollbar">
                <nav class="space-y-2 rounded-2xl border border-gray-200/80 bg-white p-3 shadow-[0_1px_2px_rgba(15,23,42,0.05)]">
                   <button
                     type="button"
                     class="flex w-full items-center gap-2 rounded-lg border border-gray-200 bg-slate-50/80 px-2.5 py-1.5 text-left text-xs text-gray-500 transition-colors hover:border-primary/40 hover:bg-white hover:text-gray-700 cursor-pointer"
                     title="打开全局参数搜索（含中文名与被门控折叠参数）"
                     @click="cmdPaletteOpen = true"
                   >
                      <MagnifyingGlassIcon class="h-4 w-4 shrink-0 text-gray-400" />
                      <span class="min-w-0 flex-1 truncate">搜索参数（含未启用）…</span>
                      <kbd class="shrink-0 rounded border border-gray-200 bg-white px-1.5 py-0.5 font-mono text-[10px] text-gray-400">⌘K</kbd>
                   </button>
                   <!-- 跨分组聚合视图切换：分组 / 未保存 / 非默认（全站口径，含登录选项） -->
                   <div class="grid grid-cols-3 gap-1 pt-0.5">
                      <button
                        v-for="chip in configQuickFilterChips"
                        :key="chip.mode"
                        type="button"
                        class="inline-flex items-center justify-center gap-1 rounded-lg border px-1.5 py-1 text-[11px] transition-colors cursor-pointer"
                        :class="configQuickFilter === chip.mode
                          ? 'border-primary/40 bg-primary/10 font-semibold text-primary'
                          : 'border-transparent bg-slate-50 text-gray-600 hover:bg-gray-100 hover:text-gray-900'"
                        :title="chip.title"
                        @click="configQuickFilter = chip.mode"
                      >
                         <span>{{ chip.label }}</span>
                         <span
                           v-if="chip.count !== null"
                           class="rounded-full px-1 text-[10px] font-bold tabular-nums"
                           :class="configQuickFilter === chip.mode
                             ? 'bg-primary/15 text-primary'
                             : chip.mode === 'dirty' && chip.count > 0
                               ? 'bg-amber-100 text-amber-700'
                               : 'bg-white text-gray-500'"
                         >{{ chip.count }}</span>
                      </button>
                   </div>
                   <div class="flex items-center justify-between gap-2 px-2 pt-2 pb-0.5 text-[11px] font-bold uppercase tracking-wide text-gray-400">
                      <span>配置分组</span>
                      <span class="font-normal normal-case text-gray-300">{{ orderedCategories.length }} 组</span>
                   </div>
                   <template v-for="domain in configNavDomains" :key="`navdom-${domain.name}`">
                   <div
                      v-if="configNavDomains.length > 1"
                      class="flex items-center gap-1.5 px-2 pb-0.5 pt-2 text-[10px] font-bold uppercase tracking-widest text-gray-400"
                   >
                      <span>{{ domain.name }}</span>
                      <span class="h-px flex-1 bg-gradient-to-r from-gray-200/80 to-transparent"></span>
                   </div>
                   <button
                      v-for="cat in domain.cats"
                      :key="cat"
                      type="button"
                      @click="selectConfigCategory(String(cat))"
                      class="group flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] transition-all cursor-pointer"
                      :class="configQuickFilter === 'all' && cat === realizedActiveCategory
                        ? 'bg-primary font-semibold text-white shadow-md shadow-primary/20'
                        : 'text-gray-600 hover:bg-slate-50 hover:text-gray-900'"
                   >
                         <span
                           class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border transition-colors"
                           :class="configQuickFilter === 'all' && cat === realizedActiveCategory
                             ? 'border-white/20 bg-white/15 text-white'
                             : 'border-gray-200/70 bg-white text-gray-500 group-hover:border-primary/20 group-hover:text-primary'"
                         >
                            <component :is="getCategoryIcon(String(cat))" class="h-3.5 w-3.5" />
                         </span>
                         <span class="flex-1 truncate" :title="getCategoryLabel(String(cat), false)">{{ getCategoryLabel(String(cat)) }}</span>
                         <div class="flex items-center gap-1.5 shrink-0">
                            <span
                              v-if="changedConfigCountFor(String(cat)) > 0"
                              class="h-2 w-2 rounded-full bg-amber-400 ring-2 ring-white/80 animate-pulse"
                              :title="`${changedConfigCountFor(String(cat))} 项未保存`"
                            ></span>
                            <span
                              v-if="getConfigCategoryBadge(String(cat))"
                              class="rounded px-1.5 py-0.5 text-[10px] font-semibold leading-none"
                              :class="configQuickFilter === 'all' && cat === realizedActiveCategory
                                ? 'bg-white/20 text-white'
                                : getConfigCategoryBadge(String(cat))?.tone === 'on'
                                  ? 'border border-emerald-200 bg-emerald-50 text-emerald-700'
                                  : getConfigCategoryBadge(String(cat))?.tone === 'off'
                                    ? 'border border-gray-200 bg-gray-100 text-gray-400'
                                    : 'border border-primary/20 bg-primary/10 text-primary'"
                            >{{ getConfigCategoryBadge(String(cat))?.text }}</span>
                            <span
                              v-else-if="totalConfigCountFor(String(cat)) > 0"
                              class="rounded-full px-1.5 py-0.5 text-[10px] font-bold leading-none tabular-nums"
                              :class="configQuickFilter === 'all' && cat === realizedActiveCategory ? 'bg-white/20 text-white' : 'bg-gray-100 text-gray-500'"
                              :title="`共 ${totalConfigCountFor(String(cat))} 项`"
                            >{{ totalConfigCountFor(String(cat)) }}</span>
                         </div>
                   </button>
                   </template>
                </nav>
             </aside>
             <!-- 右侧：单层融合吸顶分组头 + 跨分组聚合视图 / 当前组内容 -->
             <div class="min-w-0 pb-28 md:h-full md:min-h-0 md:overflow-y-auto custom-scrollbar">
             <!-- 跨分组聚合视图（未保存 / 非默认） -->
             <template v-if="configQuickFilter !== 'all'">
               <div data-config-toolbar data-tour="config-toolbar" class="sticky top-0 z-10 pb-2.5">
                 <div class="flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-gray-200/80 bg-white/95 px-4 py-3 shadow-[0_2px_8px_rgba(15,23,42,0.06)] backdrop-blur-md">
                   <div class="min-w-0 flex-1">
                     <div class="flex flex-wrap items-center gap-2">
                       <h3 class="text-[15px] font-semibold text-gray-900">
                         {{ configQuickFilter === 'dirty' ? '全局未保存修改' : '全局非默认参数（排障视图）' }}
                       </h3>
                       <span
                         class="rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums"
                         :class="configQuickFilter === 'dirty' ? 'bg-amber-100 text-amber-700' : 'bg-primary/10 text-primary'"
                       >{{ configAggregateGroups.reduce((sum, g) => sum + g.items.length, 0) }} 项</span>
                     </div>
                     <p class="mt-0.5 text-xs text-gray-500">
                       {{ configQuickFilter === 'dirty'
                         ? '汇总本次在全部 12 个分组中改过、尚未保存的参数，可一键定位或撤销'
                         : '汇总全站与出厂默认值不同的参数，排障时无需在 12 个分组间逐个翻找' }}
                     </p>
                   </div>
                   <div class="flex shrink-0 flex-wrap items-center gap-2">
                     <button
                       v-if="configQuickFilter === 'nd'"
                       type="button"
                       class="inline-flex items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/5 px-2.5 py-1.5 text-xs font-medium text-primary transition-colors hover:bg-primary/10 cursor-pointer"
                       @click="copyNonDefaultSummary"
                     >
                       <DocumentDuplicateIcon class="h-3.5 w-3.5" />
                       <span>复制排障摘要</span>
                     </button>
                     <button
                       v-if="configQuickFilter === 'dirty' && hasUnsavedConfigChanges && canSave"
                       type="button"
                       class="inline-flex items-center rounded-lg border border-primary/30 bg-primary/5 px-2.5 py-1.5 text-xs font-medium text-primary transition-colors hover:bg-primary/10 cursor-pointer"
                       @click="openConfigReview"
                     >
                       审阅改动
                     </button>
                     <button
                       type="button"
                       class="inline-flex items-center rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 transition-colors hover:bg-gray-50 cursor-pointer"
                       @click="configQuickFilter = 'all'"
                     >
                       返回分组视图
                     </button>
                   </div>
                 </div>
               </div>

               <div v-if="configAggregateGroups.length" class="space-y-3 px-0.5">
                 <section
                   v-for="group in configAggregateGroups"
                   :key="`agg-${group.cat}`"
                   class="overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04)]"
                 >
                   <div class="flex flex-wrap items-center gap-2 border-b border-gray-100 bg-gray-50/70 px-4 py-2.5 sm:px-5">
                     <component :is="getCategoryIcon(group.cat)" class="h-4 w-4 shrink-0 text-primary" />
                     <span class="text-[13px] font-semibold text-gray-800">{{ group.label }}</span>
                     <span class="hidden text-[11.5px] text-gray-400 sm:inline">{{ group.subtitle }}</span>
                     <div class="ml-auto flex items-center gap-2.5">
                       <span class="text-[11px] tabular-nums text-gray-400">{{ group.items.length }} 项</span>
                       <button
                         type="button"
                         class="text-xs font-medium text-primary transition-colors hover:text-primary-dark cursor-pointer"
                         @click="selectConfigCategory(group.cat)"
                       >进入该组 →</button>
                     </div>
                   </div>
                   <div class="divide-y divide-gray-100">
                     <div
                       v-for="item in group.items"
                       :key="`agg-item-${item.key}`"
                       class="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-slate-50/60 sm:px-5"
                       :class="isConfigItemModified(item.key) ? 'border-l-4 border-amber-300 bg-amber-50/40' : ''"
                     >
                       <div class="min-w-0 flex-1">
                         <div class="flex flex-wrap items-center gap-1.5">
                           <span class="text-sm font-semibold text-gray-800">{{ configTitleOf(item) }}</span>
                           <code class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[10.5px] text-gray-500">{{ item.key }}</code>
                           <span
                             v-if="configImpactLabelOf(item)"
                             class="rounded border border-violet-200 bg-violet-50 px-1.5 py-0.5 text-[10px] font-semibold text-violet-700"
                           >{{ configImpactLabelOf(item) }}</span>
                         </div>
                         <div class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-500">
                           <span>当前：<b class="font-mono text-gray-800">{{ configValueText(item) }}</b></span>
                           <span v-if="isConfigItemModified(item.key) && originalConfigs && (item.key in originalConfigs)">
                             原值：<span class="font-mono text-gray-400">{{ item.is_secret ? (originalConfigs[item.key] ? '已填写' : '未填写') : (originalConfigs[item.key] || '空') }}</span>
                           </span>
                           <span v-if="configDefaultLabel(item)">
                             默认：<span class="font-mono text-gray-400">{{ configDefaultLabel(item) }}</span>
                           </span>
                         </div>
                       </div>
                       <div class="flex shrink-0 items-center gap-2">
                         <button
                           v-if="isConfigItemModified(item.key) && canSave"
                           type="button"
                           class="rounded-md border border-amber-200 bg-white px-2 py-1 text-xs font-medium text-amber-700 transition-colors hover:bg-amber-50 cursor-pointer"
                           @click="resetSingleConfigItem(item.key)"
                         >撤销</button>
                         <button
                           type="button"
                           class="rounded-md border border-gray-200 bg-white px-2.5 py-1 text-xs font-medium text-primary transition-colors hover:border-primary/30 hover:bg-primary/5 cursor-pointer"
                           @click="locateConfigKey(item.key, group.cat)"
                         >定位编辑</button>
                       </div>
                     </div>
                   </div>
                 </section>
               </div>
               <div
                 v-else
                 class="rounded-xl border border-dashed border-gray-200 bg-white/80 px-6 py-12 text-center"
               >
                 <p class="text-sm font-medium text-gray-600">
                   {{ configQuickFilter === 'dirty' ? '目前没有未保存的参数修改' : '全站所有参数均与出厂默认值一致' }}
                 </p>
                 <button
                   type="button"
                   class="mt-3 rounded-lg border border-primary/30 bg-primary/5 px-3 py-1.5 text-xs font-medium text-primary transition-colors hover:bg-primary/10 cursor-pointer"
                   @click="configQuickFilter = 'all'"
                 >回到参数分组</button>
               </div>
             </template>

             <!-- 常规分组视图：单层融合吸顶分组头 + 分区卡片 -->
             <div v-else v-for="category in [realizedActiveCategory]" :key="category" data-config-group-card>
                  <div data-config-toolbar data-tour="config-toolbar" class="sticky top-0 z-10 pb-2.5">
                    <div class="rounded-xl border border-gray-200/80 bg-white/95 px-3.5 py-2.5 shadow-[0_2px_8px_rgba(15,23,42,0.06)] backdrop-blur-md sm:px-4">
                      <div class="flex flex-wrap items-center gap-2.5">
                        <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-primary/15 bg-primary/10 text-primary">
                           <component :is="getCategoryIcon(String(category))" class="h-5 w-5" />
                        </div>
                        <div class="min-w-0 flex-1">
                           <div class="flex flex-wrap items-center gap-2">
                              <h3 class="text-[15px] sm:text-base font-semibold text-gray-900" :title="getCategoryLabel(String(category), false)">{{ getCategoryLabel(String(category)) }}</h3>
                              <span class="shrink-0 rounded-full bg-gray-100 px-2 py-0.5 text-[11px] font-semibold text-gray-500 tabular-nums" :title="`共 ${totalConfigCountFor(String(category))} 项配置`">{{ totalConfigCountFor(String(category)) }} 项</span>
                              <div
                                v-if="hasUnsavedConfigChanges"
                                class="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700"
                              >
                                <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500"></span>
                                <span>已修改 {{ unsavedConfigCount }} 项参数（未保存）</span>
                              </div>
                           </div>
                           <p class="mt-0.5 text-[11.5px] text-gray-500 truncate">{{ getGroupSubtitle(String(category)) }}</p>
                        </div>
                        <div class="flex shrink-0 flex-wrap items-center gap-2">
                          <button
                            v-if="String(category) === 'agent_context'"
                            type="button"
                            class="hidden sm:inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/5 px-2.5 py-1 text-xs font-semibold text-primary shadow-sm transition-colors hover:bg-primary/10 cursor-pointer"
                            title="一图看懂上下文预算、历史压缩、技能目录与工具结果配额全部 14 项参数"
                            @click="contextGuideModalOpen = true"
                          >
                            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                              <rect x="3" y="3" width="18" height="14" rx="2" />
                              <path d="M8 21h8M12 17v4M7 8h6M7 12h10" />
                            </svg>
                            <span>可视化说明</span>
                          </button>
                          <button
                            v-if="hasUnsavedConfigChanges && canSave"
                            type="button"
                            @click="openConfigReview"
                            class="inline-flex items-center rounded-lg border border-amber-200 bg-amber-50/70 px-2.5 py-1 text-xs font-medium text-amber-800 transition-colors hover:bg-amber-100/80 cursor-pointer"
                            title="逐项看原值 → 新值与影响面"
                          >
                            审阅
                          </button>
                          <button
                            type="button"
                            class="hidden sm:inline-flex shrink-0 items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-xs font-medium text-gray-600 transition-colors hover:bg-gray-50 hover:text-gray-900 cursor-pointer"
                            title="一键复制全站非默认参数摘要，方便排障分享"
                            @click="copyNonDefaultSummary"
                          >
                            <DocumentDuplicateIcon class="h-3.5 w-3.5 text-gray-400" />
                            <span>复制非默认摘要</span>
                          </button>
                          <button
                            v-if="String(category) === 'sandbox' && canSave && sandboxManageBackend"
                            type="button"
                            class="hidden sm:inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-primary/30 bg-white px-2.5 sm:px-3 py-1 text-xs font-medium text-primary shadow-sm transition-colors hover:bg-primary/5 cursor-pointer"
                            @click="openSandboxInstancesModal"
                          >
                            <ServerStackIcon v-if="sandboxManageBackend === 'k8s'" class="h-3.5 w-3.5" />
                            <CubeIcon v-else class="h-3.5 w-3.5" />
                            <span>{{ sandboxManageBackend === 'k8s' ? '管理 K8s Pod' : '管理 Docker 容器' }}</span>
                            <span
                              v-if="sandboxInstancesSummary.backend === sandboxManageBackend && sandboxInstancesSummary.available"
                              class="rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-bold leading-none tabular-nums text-primary"
                            >{{ sandboxInstancesSummary.summary.all }}</span>
                          </button>
                          <button
                            v-if="String(category) === 'email' && canSave"
                            type="button"
                            class="shrink-0 rounded-lg border border-primary/30 bg-white px-2.5 sm:px-3 py-1 text-xs font-medium text-primary shadow-sm transition-colors hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                            :disabled="emailTestSending || !emailServiceEnabledSaved"
                            :title="emailServiceEnabledSaved
                              ? '使用已保存的配置，请先保存再测试'
                              : '邮件服务未启用：请先打开下方「email_service_enabled」开关并保存后再测试'"
                            @click="openEmailTestModal"
                          >
                            {{ emailTestSending ? '发送中...' : '发送测试邮件' }}
                          </button>
                        </div>
                      </div>
                      <!-- 长分组分区快捷锚点（仅展示当前生效的分区，>= 3 时自动出现） -->
                      <div
                        v-if="String(category) !== 'login' && activeAnchorSections.length >= 3"
                        class="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-gray-100 pt-2"
                      >
                        <span class="text-[11px] text-gray-400">快速跳转：</span>
                        <button
                          v-for="sec in activeAnchorSections"
                          :key="`anchor-${sec.id}`"
                          type="button"
                          class="rounded-full border border-gray-200/80 bg-slate-50 px-2.5 py-0.5 text-[11px] font-medium text-gray-600 transition-colors hover:border-primary/30 hover:bg-primary/5 hover:text-primary cursor-pointer"
                          @click="scrollToConfigSection(sec.id)"
                        >{{ sec.title }}</button>
                      </div>
                    </div>
                  </div>
                  <div
                      id="config-group-body"
                      class="px-0.5"
                  >
                     <div v-if="category === 'agent'" class="mb-3 flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-xs leading-relaxed text-amber-900">
                        <ExclamationTriangleIcon class="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
                        <div>
                           变更全局 <strong>Embedding 模型名</strong> 或 <strong>向量维度</strong> 后，已有的本地元数据与经验案例必须重新向量化重建。保存后请前往 <strong>【系统运维】</strong> 执行 <strong>【重构本地向量数据】</strong>。
                        </div>
                     </div>
                     <div v-if="category === 'knowledge' && !isKnowledgeFeatureEnabled && !activeGateSummary" class="mb-3 flex items-start gap-2 rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-xs leading-relaxed text-gray-600">
                        <InformationCircleIcon class="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
                        <div>
                           知识库功能已<strong>关闭</strong>。开启下方总开关后将显示 RAGFlow 连接与检索参数，并启用知识库管理与检索工具。
                        </div>
                     </div>
                     <div v-if="category === 'email' && emailServiceEnabledSaved" class="mb-3 flex items-start gap-2 rounded-xl border border-primary/20 bg-primary/5 px-3.5 py-2 text-xs leading-relaxed text-primary-dark">
                        <InformationCircleIcon class="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                        <div>
                           「发送测试邮件」<strong>使用已保存的配置</strong>；修改密码或授权码后请先保存再测。
                        </div>
                     </div>
                     <!-- data-tour 给引导用；id 与参数搜索的 getElementById('config-item-*') 对齐，
                          并落在整行上，让「高亮、搜索滚动、引导锚点」指向同一个盒子 -->
                     <!-- 登录面板自成一套分区（登录方式 / 注册与密码 / 登录日志），套一张卡与其它分区的视觉保持一致 -->
                     <div
                       v-if="String(category) === 'login'"
                       class="mb-3 rounded-xl border border-gray-200/80 bg-white px-4 py-1 shadow-[0_1px_2px_rgba(15,23,42,0.04)] sm:px-5"
                     >
                       <LoginOptionsPanel
                         :items="loginConfigItems"
                         :disabled="!canSave"
                         :dirty="hasUnsavedConfigChanges"
                         :oauth2-callback-url="oauth2CallbackUrl"
                         :oauth2-login-available="oauth2LoginAvailableInMeta"
                         @diagnose="openLdapDiagnostics"
                         @test-oauth2="handleOAuth2TestLogin"
                       />
                     </div>

                    <!-- 筛选后一个都不剩时给空态：否则只剩组标题，看起来像页面坏了 -->
                    <div
                      v-if="configQuickFilter !== 'all' && String(category) !== 'login' && !activeConfigSections.length"
                      class="rounded-xl border border-dashed border-gray-200 bg-white/70 px-6 py-9 text-center"
                    >
                      <p class="text-[13px] text-gray-500">
                        当前分组没有{{ configQuickFilter === 'dirty' ? '未保存' : '非默认值' }}的参数
                      </p>
                      <div v-if="configQuickFilterElsewhere.length" class="mt-2 flex flex-wrap items-center justify-center gap-1.5 text-[12px] text-gray-400">
                        <span>其它分组还有：</span>
                        <button
                          v-for="row in configQuickFilterElsewhere"
                          :key="`else-${row.cat}`"
                          type="button"
                          class="rounded-full border border-gray-200 bg-white px-2 py-0.5 font-medium text-primary transition-colors hover:border-primary/30 hover:bg-primary/5"
                          @click="selectConfigCategory(row.cat)"
                        >{{ row.label }} {{ row.count }}</button>
                      </div>
                      <button
                        type="button"
                        class="mt-2.5 text-[12px] font-medium text-primary transition-colors hover:text-primary-dark"
                        @click="configQuickFilter = 'all'"
                      >显示全部参数</button>
                    </div>

                    <!-- 分区：把「这一块在管什么」写在参数前面；分区级动作与门控占位都挂在分区头上。
                         行仍然来自 getVisibleItems()（显隐规则一处不搬），这里只负责分组与摆放。 -->
                    <!-- 整组被同一个开关挡住：收成一行，不要一墙黄框 -->
                    <div
                      v-if="activeGateSummary"
                      class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-dashed border-amber-200 bg-amber-50/40 px-4 py-3"
                    >
                      <div class="min-w-0 flex-1">
                        <div class="text-[12.5px] text-gray-700">
                          <b class="font-semibold">{{ activeGateSummary.reason }}</b>
                          <template v-if="activeGateSummary.gateValueText">（当前 {{ activeGateSummary.gateValueText }}）</template>
                          ，本组 {{ activeGateSummary.total }} 项参数当前不生效
                        </div>
                        <div class="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px] text-gray-500">
                          <span
                            v-for="section in activeGateSummary.sections"
                            :key="`sum-${section.id}`"
                            class="rounded-full border border-amber-200/70 bg-white px-2 py-0.5"
                          >{{ section.title }} {{ section.count }}</span>
                        </div>
                      </div>
                      <button
                        v-if="canSave && activeGateSummary.wanted && !activeGateSummary.gateSwitchVisible"
                        type="button"
                        class="shrink-0 rounded-lg border px-2.5 py-1 text-[11.5px] font-medium transition-colors"
                        :class="configGateBlockedReason(activeGateSummary.gateKey, activeGateSummary.wanted)
                          ? 'cursor-not-allowed border-gray-200 bg-gray-50 text-gray-400'
                          : 'border-primary/30 bg-white text-primary hover:bg-primary/5'"
                        :disabled="!!configGateBlockedReason(activeGateSummary.gateKey, activeGateSummary.wanted)"
                        :title="configGateBlockedReason(activeGateSummary.gateKey, activeGateSummary.wanted) || `把「${activeGateSummary.gateTitle}」切到可用状态（保存后生效）`"
                        @click="enableSummaryGate"
                      >开启并配置</button>
                      <span v-else-if="canSave && !activeGateSummary.wanted" class="shrink-0 text-[11.5px] text-gray-400">
                        请在下方选择需要的策略
                      </span>
                    </div>

                    <div
                      v-for="cfgSection in activeSectionsToRender"
                      :key="`cfgsec-${cfgSection.id}`"
                      :id="`config-section-${cfgSection.id}`"
                      class="mb-3 scroll-mt-28 divide-y divide-gray-100 rounded-xl border shadow-[0_1px_2px_rgba(15,23,42,0.04)] last:mb-0"
                      :class="[
                        cfgSection.id === '总开关'
                          ? (getConfigCategoryBadge(String(category))?.tone === 'on'
                            ? 'border-emerald-200/90 bg-gradient-to-br from-emerald-50/50 via-white to-white'
                            : 'border-gray-200/90 bg-gradient-to-br from-slate-50/80 via-white to-white')
                          : 'border-gray-200/80 bg-white',
                        { 'config-section-collapsed': isConfigSectionCollapsed(String(category), cfgSection.id) },
                      ]"
                      data-config-section
                    >
                    <div
                      v-if="cfgSection.title"
                      class="config-section-head flex cursor-pointer flex-wrap items-center gap-x-2 gap-y-1.5 rounded-t-xl bg-gray-50/70 px-4 py-2 transition-colors hover:bg-gray-100/70 sm:px-5"
                      @click="toggleConfigSectionCollapsed(String(category), cfgSection.id)"
                    >
                      <span class="text-[13px] font-semibold text-gray-800">{{ cfgSection.title }}</span>
                      <span v-if="cfgSection.sub" class="text-[11.5px] text-gray-400">{{ cfgSection.sub }}</span>
                      <!-- 方案 A：Embedding 向量分区头部内置「从模型管理选择 / 手动填写」二选一分段器 -->
                      <div
                        v-if="cfgSection.id === 'Embedding 向量'"
                        class="ml-auto inline-flex shrink-0 items-center gap-0.5 rounded-lg border border-gray-200/90 bg-slate-100 p-0.5"
                        role="tablist"
                        aria-label="Embedding 配置来源"
                        @click.stop
                      >
                        <button
                          type="button"
                          role="tab"
                          :aria-selected="embedSource === 'registry'"
                          :disabled="!canSave || embedSourceUnresolved"
                          :title="embedSourceUnresolved ? '模型列表尚未加载成功，请先重试或切换为手动填写' : ''"
                          class="inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs transition-all cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
                          :class="embedSource === 'registry' ? 'bg-white font-semibold text-primary-dark shadow-sm' : 'font-medium text-gray-500 hover:text-gray-800'"
                          @click.stop="switchEmbedSource('registry')"
                        >
                          <span>从模型管理选择</span>
                          <span class="rounded bg-primary/10 px-1 py-0.5 text-[10px] font-semibold leading-none text-primary">推荐</span>
                        </button>
                        <button
                          type="button"
                          role="tab"
                          :aria-selected="embedSource === 'manual'"
                          :disabled="!canSave"
                          class="inline-flex h-7 items-center gap-1 rounded-md px-2.5 text-xs transition-all cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
                          :class="embedSource === 'manual' ? 'bg-white font-semibold text-primary-dark shadow-sm' : 'font-medium text-gray-500 hover:text-gray-800'"
                          @click.stop="switchEmbedSource('manual')"
                        >
                          <span>手动填写</span>
                        </button>
                      </div>
                      <span v-else class="ml-auto shrink-0 text-[11px] tabular-nums text-gray-300">
                        {{ cfgSection.items.length ? `${cfgSection.items.length} 项` : `${cfgSection.hiddenItems.length} 项未生效` }}
                      </span>
                      <button
                        type="button"
                        data-config-section-toggle
                        class="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md border border-gray-200 bg-white text-base leading-none text-gray-400 transition-colors hover:border-primary/30 hover:bg-primary/5 hover:text-primary cursor-pointer"
                        :aria-expanded="!isConfigSectionCollapsed(String(category), cfgSection.id)"
                        :aria-label="`${isConfigSectionCollapsed(String(category), cfgSection.id) ? '展开' : '折叠'}「${cfgSection.title}」分区`"
                        :title="isConfigSectionCollapsed(String(category), cfgSection.id) ? '展开分区' : '折叠分区'"
                        @click.stop="toggleConfigSectionCollapsed(String(category), cfgSection.id)"
                      >
                        <span aria-hidden="true">{{ isConfigSectionCollapsed(String(category), cfgSection.id) ? '+' : '−' }}</span>
                      </button>
                    </div>
                    <div
                      v-if="cfgSection.hint"
                      class="bg-primary/5 px-4 py-2 text-[11.5px] leading-relaxed text-gray-600 sm:px-5"
                    >
                      {{ cfgSection.hint }}
                    </div>
                    <div
                      v-if="cfgSection.id === 'Embedding 向量' && legacyEmbedConnectionEdited"
                      class="mx-4 mt-3 rounded-lg border border-amber-200 bg-amber-50/90 px-3 py-2 text-[11.5px] leading-relaxed text-amber-800 sm:mx-5"
                      role="note"
                    >
                      当前是存量兼容配置（<code>embed_source</code> 为空），真实运行地址/密钥可能来自模型管理与手填字段的组合。
                      修改连接字段后，请先点选上方「从模型管理选择」或「手动填写」确认来源，再保存。
                    </div>
                    <!-- 依赖未满足：不再让参数静默消失，写清「谁在拦、拦了几项、怎么打开」 -->
                    <div
                      v-if="!cfgSection.items.length && cfgSection.hiddenItems.length"
                      class="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-dashed border-amber-200 bg-amber-50/40 px-3.5 py-2.5"
                    >
                      <div class="min-w-0 flex-1">
                        <div class="text-[12.5px] text-gray-700">
                          <b class="font-semibold">{{ configGateReasonOf(cfgSection) }}</b>
                          <template v-if="cfgSection.gateValueText">（当前 {{ cfgSection.gateValueText }}）</template>
                          ，以下 {{ cfgSection.hiddenItems.length }} 项当前不生效
                        </div>
                        <div class="mt-0.5 break-all text-[11.5px] text-gray-400">
                          {{ cfgSection.hiddenItems.map(h => configTitleOf(h)).join(' · ') }}
                        </div>
                      </div>
                      <button
                        v-if="canSave && cfgSection.gateWanted"
                        type="button"
                        class="shrink-0 rounded-lg border px-2.5 py-1 text-[11.5px] font-medium transition-colors"
                        :class="configGateBlockedReason(cfgSection.gateKey, cfgSection.gateWanted)
                          ? 'cursor-not-allowed border-gray-200 bg-gray-50 text-gray-400'
                          : 'border-primary/30 bg-white text-primary hover:bg-primary/5'"
                        :disabled="!!configGateBlockedReason(cfgSection.gateKey, cfgSection.gateWanted)"
                        :title="configGateBlockedReason(cfgSection.gateKey, cfgSection.gateWanted)
                          || `把「${cfgSection.gateTitle}」切到可用状态（保存后生效）`"
                        @click="enableConfigGate(cfgSection)"
                      >开启并配置</button>
                    </div>
                    <!-- 方案 A：「从模型管理选择」态渲染统一模型选择行 + 只读摘要卡，隐藏手动 URL / Key / 模型名三行 -->
                    <div
                      v-if="cfgSection.id === 'Embedding 向量' && embedSource === 'registry' && (configQuickFilter === 'all' || isConfigItemModified('embed_source') || isConfigItemModified('embed_model_name') || isConfigItemModified('embed_api_url'))"
                      data-tour="config-embed_api_url"
                      id="config-item-embed_model_name"
                      class="grid grid-cols-1 gap-x-6 gap-y-2.5 px-4 py-3.5 transition-all duration-150 sm:px-5 md:grid-cols-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,380px)]"
                      :class="[
                        (isConfigItemModified('embed_source') || isConfigItemModified('embed_model_name') || isConfigItemModified('embed_api_url')) ? 'bg-amber-50/50 border-l-4 border-amber-300' : '',
                        highlightedConfigKey === 'embed_model_name' ? 'ring-2 ring-primary/60 rounded-lg bg-primary/5 scroll-mt-24' : '',
                      ]"
                    >
                      <div class="pt-1 md:col-span-1">
                        <div class="flex flex-wrap items-center gap-1.5">
                          <span class="text-sm font-semibold text-gray-800">选择 Embedding 模型</span>
                          <span
                            class="inline-flex shrink-0 items-center rounded border border-violet-200 bg-violet-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-violet-700"
                            title="改动这个参数会影响已有向量，保存后按提示补做一次重建"
                          >改后需重建向量</span>
                          <span
                            v-if="isConfigItemModified('embed_source') || isConfigItemModified('embed_model_name') || isConfigItemModified('embed_api_url')"
                            class="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-700 leading-none"
                          >
                            <span class="h-1.5 w-1.5 rounded-full bg-amber-500"></span>
                            已修改
                          </span>
                        </div>
                        <p class="mt-1 text-xs text-gray-500">
                          直接引用「模型管理」中已启用的向量模型；地址、密钥与凭据轮换自动同步，无需重复填写。
                        </p>
                        <div class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-gray-400">
                          <span class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[10.5px] text-gray-500">embed_model_name</span>
                          <span>共 {{ embeddingModelsForConfig.length }} 个可用模型</span>
                        </div>
                      </div>
                      <div class="md:col-span-2 xl:col-span-1">
                        <select
                          v-model="selectedEmbedModelId"
                          :disabled="!canSave || embeddingModelsLoading || Boolean(embeddingModelsLoadError) || embeddingModelsForConfig.length === 0"
                          class="block h-9 w-full rounded-lg border border-gray-300 bg-white px-2.5 text-[13px] text-gray-800 shadow-sm outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/15 disabled:cursor-not-allowed disabled:bg-gray-50 disabled:text-gray-400"
                          aria-label="从模型管理选择 Embedding 模型"
                          @change="onSelectEmbedRegistryModel(selectedEmbedModelId)"
                        >
                          <option value="" disabled>
                            {{ embeddingModelsLoading ? '正在加载 Embedding 模型…' : embeddingModelsLoadError ? 'Embedding 模型列表加载失败' : embeddingModelsForConfig.length === 0 ? '暂无可用 Embedding 模型（请先在模型管理添加）' : '请选择模型管理中的 Embedding 模型…' }}
                          </option>
                          <option v-for="m in embeddingModelsForConfig" :key="m.id" :value="m.id">
                            {{ m.name }} ({{ m.model_id }}){{ m.api_key_credential_status === 'unavailable' ? ' [凭据失效]' : '' }}
                          </option>
                        </select>

                        <div v-if="embeddingModelsLoadError" class="mt-2.5 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50/90 px-3 py-2 text-[11.5px] leading-relaxed text-rose-800" role="alert">
                          <ExclamationTriangleIcon class="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                          <div class="min-w-0 flex-1">
                            加载 Embedding 模型列表失败：{{ embeddingModelsLoadError }}。
                            <button type="button" class="font-semibold underline underline-offset-2 cursor-pointer" @click="fetchModelsForConfigs">重试</button>
                          </div>
                        </div>

                        <!-- 模型管理为空时的引导 -->
                        <div v-else-if="embeddingModelsForConfig.length === 0" class="mt-2.5 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/90 px-3 py-2 text-[11.5px] leading-relaxed text-amber-800">
                          <ExclamationTriangleIcon class="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                          <div>
                            模型管理中暂无已启用的 Embedding 模型。可先
                            <button type="button" class="font-semibold underline underline-offset-2 cursor-pointer" @click="activeTab = 'models'">前往「模型管理」添加</button>，
                            或直接
                            <button v-if="canSave" type="button" class="font-semibold underline underline-offset-2 cursor-pointer" @click="switchEmbedSource('manual')">切换为手动填写</button>。
                          </div>
                        </div>

                        <!-- 选中后的紧凑只读摘要卡 -->
                        <div v-else-if="selectedEmbedModel" class="mt-2.5 rounded-lg border border-slate-200/90 bg-slate-50/90 px-3 py-2.5">
                          <div class="flex items-center justify-between gap-2 border-b border-dashed border-slate-200 pb-2">
                            <div class="flex min-w-0 items-center gap-1.5">
                              <span
                                class="inline-flex h-[18px] shrink-0 items-center rounded px-1.5 text-[10px] font-bold text-white"
                                :style="{ backgroundColor: embedProviderMeta(selectedEmbedModel.provider).color }"
                              >{{ embedProviderMeta(selectedEmbedModel.provider).badge }}</span>
                              <span class="truncate font-mono text-xs font-semibold text-slate-800" :title="selectedEmbedModel.model_id">{{ selectedEmbedModel.model_id }}</span>
                              <span class="shrink-0 text-[11px] text-slate-400">· {{ embedProviderMeta(selectedEmbedModel.provider).label }}</span>
                            </div>
                            <button
                              type="button"
                              class="shrink-0 text-[11.5px] font-medium text-primary hover:underline cursor-pointer"
                              @click="activeTab = 'models'"
                            >去模型管理编辑 ↗</button>
                          </div>
                          <div class="mt-2 grid grid-cols-1 gap-1.5 text-[11.5px] sm:grid-cols-2">
                            <div class="min-w-0">
                              <span class="block text-[10.5px] text-slate-400">接入地址（自动同步）</span>
                              <span
                                class="block truncate font-mono text-[11.5px] text-slate-700"
                                :title="selectedEmbedModel.api_base_url || (isCurrentEmbedLegacyImplicit ? '未单独配置（存量模式回退全局/LLM 地址）' : '使用供应商默认地址')"
                              >
                                {{ selectedEmbedModel.api_base_url || (isCurrentEmbedLegacyImplicit ? '未单独配置（存量模式回退全局/LLM 地址）' : '使用供应商默认地址') }}
                              </span>
                            </div>
                            <div class="min-w-0">
                              <span class="block text-[10.5px] text-slate-400">API Key 鉴权</span>
                              <span
                                v-if="selectedEmbedModelAuth"
                                class="mt-0.5 inline-flex max-w-full items-center gap-1 rounded border px-1.5 py-0.5 text-[10.5px] font-medium leading-tight"
                                :class="{
                                  'border-emerald-200 bg-emerald-50 text-emerald-700': selectedEmbedModelAuth.tone === 'ok',
                                  'border-slate-200 bg-white text-slate-600': selectedEmbedModelAuth.tone === 'manual',
                                  'border-amber-200 bg-amber-50 text-amber-700': selectedEmbedModelAuth.tone === 'warn',
                                  'border-rose-200 bg-rose-50 text-rose-700': selectedEmbedModelAuth.tone === 'err',
                                }"
                              >
                                <KeyIcon class="h-3 w-3 shrink-0" />
                                <span class="truncate">{{ selectedEmbedModelAuth.label }}</span>
                              </span>
                            </div>
                          </div>
                        </div>

                        <!-- 凭据失效强提醒 -->
                        <div
                          v-if="selectedEmbedModel && selectedEmbedModelAuth?.blocked"
                          class="mt-2 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[11.5px] leading-relaxed text-rose-700"
                          role="alert"
                        >
                          <ExclamationTriangleIcon class="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                          <div>
                            <span class="font-semibold">所选模型引用的凭据不可用</span>
                            （{{ selectedEmbedModel.api_key_credential_reason || '请到模型管理重新选择' }}）。请
                            <button type="button" class="font-semibold underline underline-offset-2 cursor-pointer" @click="activeTab = 'models'">去模型管理更换凭据</button>，或
                            <button v-if="canSave" type="button" class="font-semibold underline underline-offset-2 cursor-pointer" @click="switchEmbedSource('manual')">改为手动填写</button>。
                          </div>
                        </div>
                      </div>
                    </div>

                    <template v-for="item in cfgSection.items" :key="item.key">
                    <div
                      v-if="!(cfgSection.id === 'Embedding 向量' && embedSource === 'registry' && EMBED_MANUAL_ONLY_KEYS.has(item.key))"
                      :data-tour="`config-${item.key}`"
                      :id="`config-item-${item.key}`"
                      class="grid grid-cols-1 gap-x-6 gap-y-2.5 px-4 py-3.5 transition-all duration-150 sm:px-5"
                      :class="[
                      item.key === 'sandbox_policy' ? '' : 'md:grid-cols-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,380px)]',
                      isConfigItemModified(item.key) ? 'bg-amber-50/50 border-l-4 border-amber-300' : '',
                      highlightedConfigKey === item.key ? 'ring-2 ring-primary/60 rounded-lg bg-primary/5 scroll-mt-24' : ''
                    ]">
                      <!-- 分区标题（只对图像分组生效）：把「哪些字段两边共用、哪些只管生图 / 改图」写在字段前面 -->
                      <div
                        v-if="imageSectionOf(item.key, String(category))"
                        class="md:col-span-3 xl:col-span-2 -mb-1 flex flex-wrap items-center gap-2 border-t border-gray-100 pt-4 first:border-t-0 first:pt-0"
                      >
                        <span class="text-[13px] font-semibold text-gray-800">{{ imageSectionOf(item.key, String(category))?.title }}</span>
                        <span class="rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-medium text-gray-500">{{ imageSectionOf(item.key, String(category))?.caps }}</span>
                        <span class="text-[11px] text-gray-400">{{ imageSectionOf(item.key, String(category))?.note }}</span>
                      </div>
                      <div v-if="item.key === 'external_sql_api_url' && sqlExecutionMode === 'remote'" class="md:col-span-3 xl:col-span-2 rounded-lg border border-emerald-200/80 bg-white/70 px-4 py-3 text-sm leading-relaxed text-emerald-950">
                        <div class="flex flex-wrap items-center justify-between gap-2">
                          <span class="font-semibold">远程 SQL 模式怎么使用？</span>
                          <span class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs font-medium">
                            <a href="https://github.com/RandyChen1985/nanzi-api-data-platform/blob/main/HOW_TO_INSTALL.md" target="_blank" rel="noopener noreferrer" class="text-emerald-700 underline decoration-emerald-300 underline-offset-2 hover:text-emerald-900">查看部署教程 ↗</a>
                            <a href="https://github.com/RandyChen1985/nanzi-api-data-platform/blob/main/architech/api-schema/sql_execution_api_usage.md" target="_blank" rel="noopener noreferrer" class="text-emerald-700 underline decoration-emerald-300 underline-offset-2 hover:text-emerald-900">查看 API 接入说明 ↗</a>
                          </span>
                        </div>
                        <ol class="mt-2 grid gap-1 text-xs text-emerald-900/80 md:grid-cols-2">
                          <li><span class="font-semibold">1.</span> 部署 NanZi 数据服务平台（推荐 Docker）。</li>
                          <li><span class="font-semibold">2.</span> 在数据服务平台中配置数据源。</li>
                          <li><span class="font-semibold">3.</span> 创建或获取 API Key。</li>
                          <li><span class="font-semibold">4.</span> 填好下方 3 项后，点击「测试连接」。</li>
                        </ol>
                        <div class="mt-2 rounded-md bg-emerald-50/80 px-2.5 py-1.5 text-[11px] text-emerald-800">
                          服务地址示例：<code class="font-mono">http://your-server:8000/api/v1/chatbi/sql/execute</code>；测试会执行安全的 <code class="font-mono">SELECT 1</code>。
                        </div>
                      </div>
                       <div class="pt-1" :class="item.key === 'sandbox_policy' ? '' : 'md:col-span-1'">
                          <!-- 中文标题做主标题：用户扫列表时先认出「我要改的那个」，键名降级为可复制的吊牌 -->
                          <div class="flex flex-wrap items-center gap-1.5">
                             <span class="text-sm font-semibold text-gray-800">{{ configTitleOf(item) }}</span>
                             <span
                                v-if="configImpactLabelOf(item)"
                                class="inline-flex shrink-0 items-center rounded border border-violet-200 bg-violet-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-violet-700"
                                title="改动这个参数会影响已有数据，保存后按提示补做一次重建"
                             >{{ configImpactLabelOf(item) }}</span>
                             <span
                                v-if="imageScopeBadgeOf(item.key, String(category))"
                                class="inline-flex shrink-0 items-center rounded px-1.5 py-0.5 text-[10px] font-medium leading-none"
                                :class="imageScopeBadgeOf(item.key, String(category))?.cls"
                             >{{ imageScopeBadgeOf(item.key, String(category))?.text }}</span>
                             <span v-if="isConfigItemModified(item.key)" class="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-700 leading-none">
                                <span class="h-1.5 w-1.5 rounded-full bg-amber-500"></span>
                                已修改
                             </span>
                             <span
                                v-else-if="isConfigItemNonDefault(item)"
                                class="inline-flex shrink-0 whitespace-nowrap items-center rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-primary"
                                title="与出厂默认值不同（排障时先看这些）"
                             >非默认</span>
                             <button
                                v-if="CONFIG_HELP_MODAL_KEYS.has(item.key)"
                                type="button"
                                @click="showExplanation(item)"
                                class="text-gray-400 hover:text-primary transition-colors focus:outline-none shrink-0"
                                title="查看参数说明"
                             >
                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="w-4 h-4 inline-block">
                                   <path stroke-linecap="round" stroke-linejoin="round" d="M9.879 7.519c1.171-1.025 3.071-1.025 4.242 0 1.172 1.025 1.172 2.687 0 3.712-.203.179-.43.326-.67.442-.745.361-1.45.999-1.45 1.827v.75M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-9 5.25h.008v.008H12v-.008Z" />
                                </svg>
                             </button>
                          </div>
                          <p v-if="item.key !== 'sandbox_policy'" class="text-xs text-gray-500 mt-1">
                            {{ configShortDescriptions[item.key] || item.description }}
                          </p>
                          <!-- 键名 / 默认值 / 了解更多：排障要的那三件小事，压成一行小字 -->
                          <div class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-gray-400">
                             <button
                                v-if="configTitleOf(item) !== item.key"
                                type="button"
                                class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[10.5px] text-gray-500 transition-colors hover:bg-primary/10 hover:text-primary"
                                title="点击复制参数键"
                                @click="copyConfigKey(item.key)"
                             >{{ item.key }}</button>
                             <span v-if="configDefaultLabel(item)" :title="`出厂默认值：${configMetaOf(item)?.default}`">
                                默认 <b class="font-semibold text-gray-500">{{ configDefaultLabel(item) }}</b>
                             </span>
                             <!-- 默认压成和「默认 X」同一档灰：每行都挂一个亮蓝链接时整屏都是蓝点，
                                  点下去才需要醒目。虚线下划线给出「可点」的暗示，不靠颜色抢注意力。 -->
                             <button
                                v-if="configHelpTextOf(item)"
                                type="button"
                                class="text-gray-400 underline decoration-dotted decoration-gray-300 underline-offset-2 transition-colors hover:text-primary hover:decoration-primary/50"
                                @click="toggleConfigHelp(item)"
                             >{{ expandedConfigKeys.has(item.key) ? '收起说明' : '了解更多' }}</button>
                             <button
                                v-if="item.key === 'sandbox_policy' && isConfigItemModified(item.key) && canSave"
                                type="button"
                                @click="resetSingleConfigItem(item.key)"
                                class="ml-auto inline-flex items-center gap-1 rounded-md border border-amber-200 bg-amber-50/80 px-2 py-0.5 text-[11px] font-medium text-amber-700 transition-colors hover:bg-amber-100 cursor-pointer"
                                title="恢复此参数为原值"
                             >
                                <ArrowPathIcon class="h-3 w-3" />
                                <span>恢复原值</span>
                             </button>
                          </div>
                       </div>
                        <div class="relative flex min-w-0 items-start gap-2" :class="item.key === 'sandbox_policy' ? '' : 'md:col-span-2 xl:col-span-1'">
                          <div class="min-w-0 flex-1">
                          <div v-if="item.key === 'agent_prompt_layout_mode'">
                              <select v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed">
                                 <option value="enabled">enabled (启用优化：按灰度比例启用稳定层前置缓存布局)</option>
                                 <option value="observe">observe (仅观测：保持传统布局发送，仅统计供应商命中指标)</option>
                              </select>
                          </div>
                          <div v-else-if="isBooleanFlag(item)">
                            <div class="flex items-center gap-3">
                              <button
                                type="button"
                                role="switch"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                :aria-checked="isFlagOn(item)"
                                :aria-label="item.key"
                                @click="toggleFlag(item)"
                                class="relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed shadow-inner"
                                :class="isFlagOn(item) ? 'bg-primary' : 'bg-gray-200'"
                              >
                                <span
                                  aria-hidden="true"
                                  class="pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out"
                                  :class="isFlagOn(item) ? 'translate-x-5' : 'translate-x-0'"
                                ></span>
                              </button>
                              <span
                                class="text-xs font-medium"
                                :class="isFlagOn(item) ? 'text-primary font-semibold' : 'text-gray-500'"
                              >
                                {{ isFlagOn(item) ? getBooleanFlagLabels(item.key).on : getBooleanFlagLabels(item.key).off }}
                              </span>
                            </div>
                          </div>
                          <div v-else-if="isNumericStepper(item)">
                            <div class="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                :disabled="isConfigItemDisabled(String(category), item) || !canNudge(item, -1)"
                                :aria-label="`减少${stepperSpecOf(item)?.step ?? 1}`"
                                class="flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-gray-600 transition-colors hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40"
                                @click="nudgeLimit(item, -1)"
                              >−</button>
                              <!-- type=number 在部分浏览器里仍然能敲进字母（只是值变空），
                                   所以再加两道：按键期挡掉非数字、输入期过滤。失焦时夹到区间。 -->
                              <input
                                v-model="item.value"
                                type="number"
                                :min="stepperSpecOf(item)?.low ?? 0"
                                :max="stepperSpecOf(item)?.high ?? 9999"
                                :step="stepperSpecOf(item)?.step ?? 1"
                                inputmode="numeric"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                class="h-9 w-20 rounded-md border border-gray-300 bg-white text-center text-sm tabular-nums focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70"
                                @keypress="blockNonDigit($event)"
                                @input="filterStepperInput(item, $event)"
                                @blur="clampLimit(item)"
                              />
                              <button
                                type="button"
                                :disabled="isConfigItemDisabled(String(category), item) || !canNudge(item, 1)"
                                :aria-label="`增加${stepperSpecOf(item)?.step ?? 1}`"
                                class="flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-gray-600 transition-colors hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40"
                                @click="nudgeLimit(item, 1)"
                              >+</button>
                              <span class="text-xs text-gray-500">
                                {{ stepperSpecOf(item)?.unit }}（{{ stepperSpecOf(item)?.low }}-{{ stepperSpecOf(item)?.high }}）
                              </span>
                            </div>
                          </div>
                          <div v-else-if="item.key === 'agent_graceful_finish_enabled'">
                            <div class="flex items-center gap-3">
                              <button
                                type="button"
                                role="switch"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                :aria-checked="item.value === 'true'"
                                @click="item.value = item.value === 'true' ? 'false' : 'true'"
                                class="relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed shadow-inner"
                                :class="item.value === 'true' ? 'bg-primary' : 'bg-gray-200'"
                              >
                                <span
                                  aria-hidden="true"
                                  class="pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out"
                                  :class="item.value === 'true' ? 'translate-x-5' : 'translate-x-0'"
                                ></span>
                              </button>
                              <span
                                class="text-xs font-medium"
                                :class="item.value === 'true' ? 'text-primary font-semibold' : 'text-gray-500'"
                              >
                                {{ item.value === 'true' ? getBooleanFlagLabels(item.key).on : getBooleanFlagLabels(item.key).off }}
                              </span>
                            </div>
                          </div>
                          <div v-else-if="item.key === 'agent_prompt_cache_rollout_percent'">
                              <!-- 与 0.0-1.0 那组共用同一套对齐：数值框与滑块行等高居中 -->
                              <div class="flex items-start space-x-4">
                                  <div class="min-w-0 flex-1">
                                      <input
                                        type="range"
                                        min="0"
                                        max="100"
                                        step="1"
                                        :value="Number(item.value) || 0"
                                        :disabled="isConfigItemDisabled(String(category), item)"
                                        @input="(e) => item.value = String(Math.min(100, Math.max(0, parseInt((e.target as HTMLInputElement).value) || 0)))"
                                        class="w-full h-2 my-3.5 bg-gray-200 rounded-lg appearance-none cursor-pointer accent-primary disabled:opacity-50"
                                      />
                                      <div class="flex justify-between text-xs text-gray-400 mt-1 font-mono">
                                          <span>0% (全走传统布局)</span>
                                          <span>50%</span>
                                          <span>100% (全量生效)</span>
                                      </div>
                                  </div>
                                  <div class="flex h-9 w-20 shrink-0 items-center gap-1">
                                      <input
                                        type="number"
                                        v-model="item.value"
                                        :disabled="isConfigItemDisabled(String(category), item)"
                                        min="0"
                                        max="100"
                                        step="1"
                                        class="block h-9 w-full rounded-md border-gray-300 bg-white text-center font-mono text-sm shadow-sm focus:border-primary focus:ring-primary disabled:bg-gray-100 disabled:opacity-70"
                                      />
                                      <span class="text-xs text-gray-500 font-medium">%</span>
                                  </div>
                              </div>
                          </div>
                          <div v-else-if="item.key === 'llm_model_name'">
                              <!-- 模型列表很长，这里用可搜索下拉；候选卡片外仍在页面侧过滤（llmModelsForConfig 放行多模态） -->
                              <ModelSelect
                                  :model-value="item.value"
                                  :models="llmModelsForConfig"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  placeholder="选择默认模型..."
                                  show-model-id
                                  multimodal-badge="· 多模态"
                                  unknown-option-label="未知/环境变量"
                                  disabled-hint="该配置项当前不可修改"
                                  @update:model-value="item.value = $event"
                              />
                          </div>
                          <div v-else-if="item.key === 'multimodal_model_name'">
                              <ModelSelect
                                  :model-value="item.value"
                                  :models="multimodalModelsForConfig"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  allow-empty
                                  empty-label="未配置（不支持识图时提示用户）"
                                  placeholder="未配置（不支持识图时提示用户）"
                                  show-model-id
                                  unknown-option-label="未知/未启用"
                                  disabled-hint="该配置项当前不可修改"
                                  @update:model-value="item.value = $event"
                              />
                          </div>
                          <div v-else-if="item.key === 'stt_model_name'">
                              <ModelSelect
                                  :model-value="item.value"
                                  :models="sttModelsForConfig"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  allow-empty
                                  empty-label="未配置（关闭语音转文字入口）"
                                  placeholder="未配置（关闭语音转文字入口）"
                                  show-model-id
                                  unknown-option-label="未知/未启用"
                                  disabled-hint="该配置项当前不可修改"
                                  @update:model-value="item.value = $event"
                              />
                          </div>
                          <div v-else-if="item.key === 'metadata_provider'">
                              <div class="flex items-center gap-2">
                                <select v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block flex-1 min-w-0 sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed">
                                   <option value="local">local (本地元数据)</option>
                                   <option value="ragflow">ragflow (语义检索 RAG)</option>
                                </select>
                                <button
                                  v-if="item.value === 'local'"
                                  type="button"
                                  @click="openRebuildConfirm"
                                  :disabled="loading.rebuild_vector || !canSave"
                                  class="inline-flex shrink-0 items-center justify-center py-2 px-3 border border-rose-200 rounded-md shadow-sm text-sm font-medium text-rose-700 bg-rose-50 hover:bg-rose-100 disabled:opacity-50 whitespace-nowrap"
                                  title="重建本地 Redis 元数据与案例向量索引并全量同步"
                                >
                                  <ArrowPathIcon v-if="!loading.rebuild_vector" class="h-4 w-4 mr-1.5" />
                                  <span v-else class="animate-spin h-4 w-4 mr-1.5 border-2 border-rose-400 border-t-transparent rounded-full"></span>
                                  {{ loading.rebuild_vector ? '重构中...' : '一键重构' }}
                                </button>
                              </div>
                              <div v-if="item.value === 'local'" class="mt-2 text-xs text-primary-dark bg-primary/5 p-3 rounded-xl border border-primary/10 leading-relaxed select-none">
                                  <strong>本地元数据模式：</strong>直接在本地查询由元数据字典维护的表和字段，并使用全局 Embedding 算法计算向量，通过<strong>本地 Redis (HNSW) 向量索引</strong>进行高速检索，<strong>无需配置下方的 RAGFlow 地址与密钥</strong>。服务启动时会自动 ensure 索引并全量同步（不 DROP）；变更 Embedding 模型/维度或索引异常时，请点击右侧<strong>「一键重构」</strong>手动 DROP 后重建。
                              </div>
                              <div v-else-if="item.value === 'ragflow'" class="mt-2 text-xs text-amber-700 bg-amber-50/50 p-3 rounded-xl border border-amber-100/50 leading-relaxed select-none">
                                  <strong>RAGFlow 语义检索模式：</strong>需要将本地元数据字典一键同步至 RAGFlow 系统，系统在检索表和字段的描述信息时会调用下方配置的 RAGFlow 网关地址与 API 密钥进行全文 + 向量的混合检索。
                              </div>
                          </div>
                          <div v-else-if="item.key === 'sql_execution_mode'">
                             <select v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed">
                                <option value="remote">remote（调用远程数据服务）</option>
                                <option value="local">local（平台直连数据源）</option>
                             </select>
                          </div>
                          <div v-else-if="item.key === 'sandbox_policy'" class="relative">
                             <!-- 5 宫格通栏策略卡片直选：保留全部语义图标与环境可用性禁用逻辑 -->
                             <div class="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5" role="radiogroup" aria-label="沙箱执行策略">
                               <button
                                 v-for="opt in sandboxPolicyOptions"
                                 :key="opt.value"
                                 type="button"
                                 role="radio"
                                 :aria-checked="opt.value === item.value"
                                 :aria-disabled="opt.disabled ? 'true' : 'false'"
                                 :title="opt.label"
                                 @click="selectSandboxPolicy(item, opt.value)"
                                 :disabled="isConfigItemDisabled(String(category), item) || opt.disabled"
                                 class="flex flex-col gap-1.5 rounded-xl border p-3 text-left transition-all disabled:cursor-not-allowed disabled:opacity-50"
                                 :class="opt.value === item.value
                                   ? 'border-primary bg-primary/5 ring-2 ring-primary/15'
                                   : 'border-gray-200 bg-white hover:border-primary/40 hover:bg-slate-50/70 disabled:hover:border-gray-200 disabled:hover:bg-white'"
                               >
                                 <span class="flex items-center justify-between gap-1.5">
                                   <span class="flex min-w-0 items-center gap-1.5">
                                     <component
                                       :is="getSandboxPolicyIcon(opt.value)"
                                       class="h-4 w-4 shrink-0"
                                       :class="opt.value === item.value ? 'text-primary' : 'text-gray-500'"
                                       aria-hidden="true"
                                     />
                                     <span class="truncate text-[13px] font-semibold text-gray-900">{{ opt.shortLabel }}</span>
                                   </span>
                                   <span
                                     v-if="opt.value === item.value"
                                     class="shrink-0 rounded bg-primary px-1.5 py-0.5 text-[9.5px] font-semibold leading-none text-white"
                                   >当前</span>
                                   <span
                                     v-else-if="opt.disabled"
                                     class="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[9.5px] font-medium leading-none text-gray-400"
                                   >不可用</span>
                                   <span
                                     v-else
                                     class="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[9.5px] font-medium leading-none text-gray-400"
                                   >切换</span>
                                 </span>
                                 <span class="line-clamp-2 text-[11px] leading-relaxed text-gray-500">{{ opt.desc }}</span>
                               </button>
                             </div>

                             <!-- Docker / K8s 沙箱实例运行态概览与管理弹层入口（与保存配置同权） -->
                             <div
                               v-if="canSave && (item.value === 'docker' || item.value === 'k8s')"
                               class="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-gray-200 border-l-[3px] bg-gray-50/70 px-3.5 py-2.5"
                               :class="(sandboxInstancesSummary.backend === item.value && (sandboxInstancesSummary.summary.orphan + sandboxInstancesSummary.summary.zombie) > 0) ? 'border-l-amber-500' : 'border-l-primary'"
                             >
                               <div class="min-w-0 space-y-1">
                                 <div class="flex flex-wrap items-center gap-2 text-xs font-semibold text-gray-800">
                                   <span>{{ item.value === 'k8s' ? 'Kubernetes 沙箱 Pod 运行态' : 'Docker 沙箱容器运行态' }}</span>
                                   <span
                                     v-if="sandboxInstancesSummary.backend === item.value && sandboxInstancesSummary.scopeLabel"
                                     class="rounded-full border border-primary/20 bg-primary/5 px-2 py-0.5 font-mono text-[10px] font-medium text-primary"
                                   >{{ sandboxInstancesSummary.scopeLabel }}</span>
                                 </div>
                                 <div class="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-xs text-gray-600">
                                   <template v-if="sandboxInstancesSummaryLoading && sandboxInstancesSummary.backend !== item.value">
                                     <span class="text-gray-400">正在拉取实时实例数量…</span>
                                   </template>
                                   <template v-else-if="sandboxInstancesSummary.backend === item.value && sandboxInstancesSummary.available">
                                     <span class="inline-flex items-center gap-1.5">
                                       <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                                       受管运行 <strong class="tabular-nums text-gray-900">{{ sandboxInstancesSummary.summary.managed }}</strong>
                                     </span>
                                     <span class="inline-flex items-center gap-1.5">
                                       <span class="h-1.5 w-1.5 rounded-full bg-amber-500"></span>
                                       孤儿残留 <strong class="tabular-nums" :class="sandboxInstancesSummary.summary.orphan > 0 ? 'text-amber-600' : 'text-gray-900'">{{ sandboxInstancesSummary.summary.orphan }}</strong>
                                     </span>
                                     <span class="inline-flex items-center gap-1.5">
                                       <span class="h-1.5 w-1.5 rounded-full bg-rose-500"></span>
                                       僵死异常 <strong class="tabular-nums" :class="sandboxInstancesSummary.summary.zombie > 0 ? 'text-rose-600' : 'text-gray-900'">{{ sandboxInstancesSummary.summary.zombie }}</strong>
                                     </span>
                                   </template>
                                   <template v-else>
                                     <span class="text-gray-500">可查看全部运行中/孤儿/僵死沙箱，支持日志排查、手动 Kill 与重置</span>
                                   </template>
                                 </div>
                               </div>
                               <button
                                 type="button"
                                 class="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-white shadow-sm transition-colors hover:bg-primary-dark"
                                 @click="openSandboxInstancesModal"
                               >
                                 <ServerStackIcon v-if="item.value === 'k8s'" class="h-3.5 w-3.5" />
                                 <CubeIcon v-else class="h-3.5 w-3.5" />
                                 <span>{{ item.value === 'k8s' ? '查看与管理沙箱 Pod' : '查看与管理沙箱容器' }}</span>
                               </button>
                             </div>

                             <div v-if="item.value === 'k8s'" class="mt-3 text-xs bg-sky-50/70 p-3.5 rounded-xl border border-sky-100 leading-relaxed space-y-3">
                                 <div class="space-y-1">
                                   <div class="flex items-center gap-1.5 font-semibold text-primary-dark text-xs">
                                     <ServerStackIcon class="h-4 w-4 text-primary shrink-0" />
                                     <span>Kubernetes 集群沙箱配置与 RBAC 权限指引</span>
                                   </div>
                                   <p class="text-primary-dark text-[11px] leading-relaxed">
                                     在 Kubernetes 生产集群中，平台需通过 API Server 在目标命名空间（默认与平台同命名空间 <code class="font-mono text-primary-dark bg-sky-100/80 px-1 py-0.5 rounded">nanzi-ai-agent</code>）动态创建和管理独立的沙箱 Pod / PVC。同命名空间是共享用户工作区 PVC 的前置条件。
                                   </p>
                                 </div>

                                 <!-- 运维命令指引 -->
                                 <div class="bg-gray-900 text-gray-100 rounded-lg p-3 font-mono text-[11px] shadow-sm space-y-1.5">
                                   <div class="flex items-center justify-between text-gray-400 text-[10px] border-b border-gray-800 pb-1">
                                     <span># 在管理集群的运维终端执行一次性授权</span>
                                     <button
                                       type="button"
                                       @click="copyK8sRbacCommand"
                                       class="inline-flex items-center gap-1 text-primary hover:text-sky-300 transition-colors cursor-pointer"
                                       title="点击复制命令"
                                     >
                                       <span v-if="k8sRbacCommandCopied" class="text-emerald-400 font-medium">✓ 已复制</span>
                                       <span v-else class="font-sans">复制命令</span>
                                     </button>
                                   </div>
                                   <div class="text-emerald-400 break-all select-all font-mono">
                                     kubectl apply -f k8s_deploy/sandbox-rbac.example.yaml
                                   </div>
                                 </div>

                                 <!-- 权限检测操作栏（check-rbac 与保存配置同权：element:system:config_save） -->
                                 <div v-if="canSave" class="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-sky-100/80">
                                   <span class="text-primary-dark text-[11px]">
                                     配置好 RBAC 后，点击右侧按钮实时探测当前平台 Pod 是否具备所需权限：
                                   </span>
                                   <button
                                     type="button"
                                     @click="checkK8sRbac"
                                     :disabled="k8sChecking"
                                     class="inline-flex items-center justify-center py-1.5 px-3 border border-sky-300 rounded-md shadow-sm text-xs font-medium text-white bg-primary hover:bg-primary-dark disabled:opacity-50 transition-colors whitespace-nowrap cursor-pointer"
                                   >
                                     <ArrowPathIcon v-if="k8sChecking" class="animate-spin h-3.5 w-3.5 mr-1.5" />
                                     <span v-else class="mr-1.5 inline-block h-3.5 w-3.5 shrink-0" aria-hidden="true"></span>
                                     {{ k8sChecking ? "正在探测 K8s 权限..." : "校验 K8s 集群与 RBAC 权限" }}
                                   </button>
                                 </div>

                                 <!-- 校验结果面板 -->
                                 <div v-if="k8sCheckResult" class="rounded-lg p-2.5 text-[11px] transition-all"
                                   :class="k8sCheckResult.ok ? 'bg-emerald-50 border border-emerald-200 text-emerald-800' : 'bg-amber-50 border border-amber-200 text-amber-900'">
                                   <div class="flex items-start gap-2">
                                     <div class="shrink-0 mt-0.5">
                                       <CheckCircleIcon v-if="k8sCheckResult.ok" class="h-4 w-4 text-emerald-600" />
                                       <XCircleIcon v-else class="h-4 w-4 text-amber-600" />
                                     </div>
                                     <div class="space-y-1 min-w-0">
                                       <div class="font-medium">
                                         {{ k8sCheckResult.message }}
                                       </div>
                                       <div v-if="k8sCheckResult.details" class="flex flex-wrap gap-3 text-[10px] text-gray-600">
                                         <span class="flex items-center gap-1">
                                           命名空间: <code class="font-mono bg-white/70 px-1 py-0.5 rounded">{{ k8sCheckResult.namespace }}</code>
                                         </span>
                                         <span class="flex items-center gap-1">
                                           Pod 创建权限:
                                           <span :class="k8sCheckResult.details.pods_create ? 'text-emerald-600 font-semibold' : 'text-red-600 font-semibold'">
                                             {{ k8sCheckResult.details.pods_create ? '具备' : '缺少' }}
                                           </span>
                                         </span>
                                         <span class="flex items-center gap-1">
                                           PVC 创建权限:
                                           <span :class="k8sCheckResult.details.pvc_create ? 'text-emerald-600 font-semibold' : 'text-red-600 font-semibold'">
                                             {{ k8sCheckResult.details.pvc_create ? '具备' : '缺少' }}
                                           </span>
                                         </span>
                                       </div>
                                       <div v-if="k8sCheckResult.suggestion" class="text-gray-600 text-[10px]">
                                         <strong>处置建议：</strong>{{ k8sCheckResult.suggestion }}
                                       </div>
                                     </div>
                                   </div>
                                 </div>
                             </div>

                             <div v-if="item.value === 'e2b'" class="mt-3 text-xs text-primary-dark bg-primary/5 p-3 rounded-xl border border-primary/10 leading-relaxed select-none space-y-1.5">
                                 <div><strong>E2B 云端沙箱服务</strong>：E2B（<a href="https://e2b.dev" target="_blank" rel="noopener noreferrer" class="font-medium text-primary-dark underline decoration-primary/25 hover:decoration-primary">e2b.dev</a>）是第三方 AI 云端沙箱平台。选择本策略后，Bash 命令在 E2B 云端沙箱内执行；文件读写 / 搜索仍走平台上配置的本地工作目录，不随沙箱上传。</div>
                                 <div><strong>API Key 来源</strong>：优先读取下方 <code class="font-mono text-primary-dark">sandbox_e2b_api_key</code>；留空则读取进程环境变量 <code class="font-mono text-primary-dark">E2B_API_KEY</code>。两者均无时，初始化 E2B 沙箱会失败。请先在 e2b.dev 注册登录并生成 <code class="font-mono text-primary-dark">e2b_...</code> 形式的 Key。</div>
                                 <div><strong>云端付费</strong>：E2B 沙箱运行在第三方云端，按需创建、消耗配额并产生计费；会话结束后暂停（pause）保存磁盘供下次复用，请留意用量与费用。</div>
                                 <div><strong>相关配置</strong>：沙箱模板（<code class="font-mono text-primary-dark">sandbox_e2b_template</code>）为空时使用 E2B 默认模板；超时时间（<code class="font-mono text-primary-dark">sandbox_e2b_timeout_seconds</code>）默认 300 秒。</div>
                             </div>
                          </div>
                          <div v-else-if="item.key === 'platform_timezone'">
                             <select
                               v-model="item.value"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed"
                             >
                                <option value="Asia/Shanghai">Asia/Shanghai（中国标准时间，推荐）</option>
                                <option value="Asia/Hong_Kong">Asia/Hong_Kong</option>
                                <option value="Asia/Tokyo">Asia/Tokyo</option>
                                <option value="Asia/Singapore">Asia/Singapore</option>
                                <option value="UTC">UTC</option>
                                <option value="America/Los_Angeles">America/Los_Angeles</option>
                                <option value="America/New_York">America/New_York</option>
                                <option value="Europe/London">Europe/London</option>
                             </select>
                             <p class="mt-1.5 text-[11px] text-gray-500 leading-relaxed">
                               影响定时任务 Cron「每天 08:00」的解释与下次运行时间，以及平台时间展示。无法修改外部 MySQL 服务器时区时，仍以本项 + 应用容器 TZ 为准。
                             </p>
                          </div>
                          <div v-else-if="item.key === 'app_public_url'">
                             <input
                               type="url"
                               v-model="item.value"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               placeholder="https://your-domain.example.com"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed"
                             />
                             <div class="mt-2 text-xs text-primary-dark bg-primary/5 p-3 rounded-xl border border-primary/10 leading-relaxed">
                               <div class="flex items-start justify-between gap-3">
                                 <div class="min-w-0">
                                   <span>只填协议 + 域名（如 <code class="font-mono text-primary-dark">https://your-domain.example.com</code>），不要填路径、文件名或 token。留空时回退环境变量 <code class="font-mono text-primary-dark">APP_PUBLIC_URL</code>。</span>
                                 </div>
                                 <button
                                   type="button"
                                   class="inline-flex items-center flex-shrink-0 text-xs font-medium text-primary-dark hover:text-primary py-0.5 px-1.5 -my-0.5 rounded-lg hover:bg-primary/10 transition-colors cursor-pointer"
                                   @click="appPublicUrlHelpOpen = !appPublicUrlHelpOpen"
                                 >
                                   {{ appPublicUrlHelpOpen ? '收起说明' : '查看说明' }}
                                   <ChevronDownIcon class="h-3.5 w-3.5 ml-0.5 transition-transform duration-200" :class="appPublicUrlHelpOpen ? 'rotate-180' : ''" />
                                 </button>
                               </div>

                               <div v-if="appPublicUrlHelpOpen" class="mt-2.5 pt-2.5 border-t border-primary/10 space-y-1.5 text-primary-dark">
                                 <div class="font-semibold text-primary-dark">这个地址会被下面这些地方用到：</div>
                                 <div><strong>1）生成文件下载链接</strong>：<code class="font-mono text-primary-dark">https://your-domain.example.com/api/v1/chat/generated-files/...</code></div>
                                 <div><strong>2）忘记密码的重置邮件</strong>：<code class="font-mono text-primary-dark">https://your-domain.example.com/reset-password?token=...</code>。本项留空时登录页的「忘记密码」入口会整块隐藏，否则邮件里的相对地址点不开。</div>
                                 <div><strong>3）MCP</strong>：Echo 测试服务与平台级 MCP 的公网地址、OAuth 元数据（<code class="font-mono text-primary-dark">/.well-known/oauth-*</code>）以及 Host/Origin 白名单。保存后立即生效；已创建的 Echo 需回【MCP 管理】重新点一次「创建 Echo 测试 MCP」，刷新库里保存的 <code class="font-mono text-primary-dark">sse_url</code>。</div>
                                 <div><strong>4）报表订阅通知</strong>：定时任务推送到邮件 / 企微等渠道时附带的深链。</div>
                                 <div><strong>5）网页预览</strong>：判定第三方页面能否在平台内嵌打开时，用于识别「本平台自己的页面」。</div>
                                 <div class="pt-1 text-[11px] text-primary-dark/80">只写协议、域名和必要的反向代理前缀；<strong>不要</strong>写 API 路径、文件名、token，也不要写 <code class="font-mono text-primary-dark">/reset-password</code> 这类页面路径。</div>
                               </div>
                             </div>
                          </div>
                          <div v-else-if="item.key === 'sandbox_ssh_auth_type'" class="space-y-2">
                             <div class="relative">
                               <select
                                 v-model="item.value"
                                 :disabled="isConfigItemDisabled(String(category), item)"
                                 class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed"
                               >
                                 <option value="password">
                                   密码认证（{{ sandboxSshHasSshpass ? '依赖 sshpass · 已就绪' : '依赖 sshpass · 未安装' }}）
                                 </option>
                                 <option value="key">私钥认证（推荐 · 无需 sshpass）</option>
                                 <option v-if="item.value === 'private_key'" value="private_key">私钥认证（历史配置值）</option>
                               </select>
                             </div>

                             <!-- sshpass 就绪提示（密码认证且已安装） -->
                             <div
                               v-if="(item.value === 'password' || !item.value) && sandboxSshHasSshpass"
                               class="flex items-center gap-2 rounded-lg border border-emerald-200/90 bg-emerald-50/80 px-3 py-2 text-xs text-emerald-900 shadow-xs"
                             >
                               <CheckCircleIcon class="h-4 w-4 text-emerald-600 shrink-0" />
                               <span class="font-semibold text-emerald-800">sshpass 已就绪</span>
                               <span class="text-emerald-700 text-[11px]">平台后端已检测到该工具，密码认证可正常执行。</span>
                             </div>

                             <!-- sshpass 缺失警示（密码认证且未安装） -->
                             <div
                               v-else-if="(item.value === 'password' || !item.value) && !sandboxSshHasSshpass"
                               class="flex items-start gap-2.5 rounded-lg border border-amber-300/90 bg-amber-50/90 p-3 text-xs text-amber-900 leading-relaxed shadow-xs"
                             >
                               <ExclamationTriangleIcon class="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
                               <div class="space-y-1.5 flex-1">
                                 <div class="font-semibold text-amber-900 flex items-center gap-1.5">
                                   <span>平台后端环境尚未安装 sshpass 工具</span>
                                   <span class="rounded bg-amber-200/80 px-1.5 py-px text-[10px] text-amber-900 font-mono">密码认证受限</span>
                                 </div>
                                 <div class="text-amber-700 text-[11px] leading-relaxed">
                                   SSH 密码认证方式必须依赖服务端系统的 <code class="bg-amber-100 px-1 py-0.5 rounded font-mono">sshpass</code> CLI 才能非交互传递密码。当前环境缺失该工具，密码连接测试与执行将失败。
                                 </div>
                                 <div class="rounded-md bg-amber-100/70 p-2 text-[11px] text-amber-900 space-y-1 border border-amber-200/60">
                                   <div class="font-semibold">建议解决方案：</div>
                                   <div>1. <strong>改用私钥认证（推荐）</strong>：切换为上方「私钥认证」，免密码且无需安装 sshpass；</div>
                                   <div>2. <strong>在服务端环境安装</strong>：
                                     <div class="mt-1 space-y-0.5 font-mono text-[10px]">
                                       <div>• Debian / Ubuntu: <code class="bg-white/80 px-1 py-0.5 rounded border border-amber-200">apt-get install -y sshpass</code></div>
                                       <div>• macOS: <code class="bg-white/80 px-1 py-0.5 rounded border border-amber-200">brew install hudochenkov/sshpass/sshpass</code></div>
                                     </div>
                                   </div>
                                 </div>
                               </div>
                             </div>

                             <!-- 私钥认证友好提示 -->
                             <div
                               v-else
                               class="flex items-center gap-2 rounded-lg border border-sky-100 bg-sky-50/70 px-3 py-2 text-xs text-primary-dark"
                             >
                               <span class="text-primary font-bold">ℹ</span>
                               <span class="text-primary-dark text-[11px]">
                                 当前为私钥认证：依托下方私钥文本免密连接，无需依赖 sshpass 工具
                                 <span v-if="sandboxSshHasSshCli" class="ml-1 text-emerald-700 font-medium">（OpenSSH 客户端已就绪）</span>
                                 <span v-else class="ml-1 text-amber-700 font-medium">（未检测到 OpenSSH 客户端）</span>。
                               </span>
                             </div>

                             <p class="text-[11px] text-gray-500 leading-relaxed">
                               密码认证使用 sshpass 连接；私钥认证使用下方私钥内容，切换方式只隐藏另一字段，不会自动清空已保存内容。
                             </p>
                          </div>
                          <!-- SSH 沙箱专用私钥多行文本域与格式实时校验 -->
                          <div v-else-if="item.key === 'sandbox_ssh_private_key'" class="space-y-2.5">
                            <div class="rounded-xl border border-gray-200/90 bg-white p-3.5 shadow-xs transition-all duration-150">
                              <!-- 头部操作与状态工具条 -->
                              <div class="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 pb-2.5 mb-2.5 text-xs">
                                <div class="flex items-center gap-2">
                                  <span class="font-semibold text-gray-800">SSH 私钥内容 (OpenSSH / PEM)</span>
                                  <span
                                    v-if="validateSshPrivateKey(item.value).status === 'masked'"
                                    class="rounded bg-emerald-100/80 px-2 py-0.5 font-medium text-[11px] text-emerald-800"
                                    title="服务端已加密存储，当前展示安全掩码"
                                  >
                                    已加密保存
                                  </span>
                                  <span
                                    v-else-if="item.value && item.value.trim()"
                                    class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[11px] text-gray-600"
                                    :title="`当前共 ${item.value.trim().split(/\r?\n/).filter(Boolean).length} 行`"
                                  >
                                    {{ item.value.trim().split(/\r?\n/).filter(Boolean).length }} 行
                                  </span>
                                  <span
                                    v-if="validateSshPrivateKey(item.value).status === 'masked'"
                                    class="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 border border-emerald-200/80"
                                  >
                                    <CheckCircleIcon class="h-3.5 w-3.5 text-emerald-600" />
                                    已脱敏保护
                                  </span>
                                  <span
                                    v-else-if="validateSshPrivateKey(item.value).status === 'valid'"
                                    class="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 border border-emerald-200/80"
                                  >
                                    <CheckCircleIcon class="h-3.5 w-3.5 text-emerald-600" />
                                    格式合法
                                  </span>
                                  <span
                                    v-else-if="validateSshPrivateKey(item.value).status === 'public_key'"
                                    class="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700 border border-amber-200/80"
                                  >
                                    <ExclamationTriangleIcon class="h-3.5 w-3.5 text-amber-600" />
                                    误填公钥
                                  </span>
                                  <span
                                    v-else-if="validateSshPrivateKey(item.value).status === 'invalid'"
                                    class="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700 border border-rose-200/80"
                                  >
                                    <XCircleIcon class="h-3.5 w-3.5 text-rose-600" />
                                    格式异常
                                  </span>
                                </div>
                                <div class="flex items-center gap-1.5">
                                  <!-- 显示/隐藏明文 -->
                                  <button
                                    type="button"
                                    @click="toggleSecret(item.key)"
                                    class="inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-medium text-gray-600 shadow-xs hover:bg-gray-50 hover:text-gray-900 transition-colors"
                                    :title="showSecrets[item.key] ? '点击隐藏/开启脱敏遮罩' : '点击查看明文私钥'"
                                  >
                                    <EyeSlashIcon v-if="showSecrets[item.key]" class="h-3.5 w-3.5 text-gray-500" />
                                    <EyeIcon v-else class="h-3.5 w-3.5 text-gray-500" />
                                    <span>{{ showSecrets[item.key] ? '脱敏保护' : '查看明文' }}</span>
                                  </button>
                                  <!-- 规范格式 -->
                                  <button
                                    v-if="item.value && item.value.trim()"
                                    type="button"
                                    @click="normalizeSshPrivateKey(item)"
                                    :disabled="isConfigItemDisabled(String(category), item)"
                                    class="inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-medium text-gray-600 shadow-xs hover:bg-gray-50 hover:text-gray-900 disabled:opacity-50 transition-colors"
                                    title="去除首尾多余空白行并规范统一换行符"
                                  >
                                    <SparklesIcon class="h-3.5 w-3.5 text-primary" />
                                    <span>规范换行</span>
                                  </button>
                                  <!-- 格式示例切换 -->
                                  <button
                                    type="button"
                                    @click="sshPrivateKeyExampleExpanded = !sshPrivateKeyExampleExpanded"
                                    class="inline-flex items-center gap-1 rounded-md border border-sky-200 bg-sky-50/80 px-2 py-1 text-[11px] font-medium text-primary-dark shadow-xs hover:bg-sky-100 transition-colors"
                                  >
                                    <InformationCircleIcon class="h-3.5 w-3.5 text-primary" />
                                    <span>{{ sshPrivateKeyExampleExpanded ? '收起示例' : '格式示例' }}</span>
                                    <ChevronUpIcon v-if="sshPrivateKeyExampleExpanded" class="h-3 w-3" />
                                    <ChevronDownIcon v-else class="h-3 w-3" />
                                  </button>
                                  <!-- 清空 -->
                                  <button
                                    v-if="item.value && item.value.trim()"
                                    type="button"
                                    @click="item.value = ''"
                                    :disabled="isConfigItemDisabled(String(category), item)"
                                    class="inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-medium text-rose-600 shadow-xs hover:bg-rose-50 disabled:opacity-50 transition-colors"
                                    title="清空私钥输入框"
                                  >
                                    <TrashIcon class="h-3.5 w-3.5" />
                                    <span>清空</span>
                                  </button>
                                </div>
                              </div>

                              <!-- 多行文本域主体 -->
                              <div class="relative">
                                <textarea
                                  v-model="item.value"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  rows="7"
                                  @focus="sshPrivateKeyFocused = true"
                                  @blur="() => {
                                    sshPrivateKeyFocused = false
                                    if (item.value && (item.value.includes('\\n') || !item.value.includes('\n'))) {
                                      const cleaned = normalizeSshKeyString(item.value).trim()
                                      if (cleaned) item.value = cleaned
                                    }
                                  }"
                                  placeholder="-----BEGIN OPENSSH PRIVATE KEY-----&#10;b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAA...&#10;...在此完整粘贴包含首尾标记的私钥文本...&#10;-----END OPENSSH PRIVATE KEY-----"
                                  class="shadow-inner focus:ring-2 focus:ring-primary/20 focus:border-primary block w-full text-xs font-mono border-gray-300 rounded-lg p-3 leading-relaxed transition-all duration-150 disabled:opacity-70 disabled:cursor-not-allowed resize-y"
                                  :class="[
                                    !showSecrets[item.key] && !sshPrivateKeyFocused && item.value
                                      ? 'filter blur-[3.5px] select-none text-gray-500 bg-gray-50/90'
                                      : 'bg-slate-900 text-slate-100 placeholder-slate-500 selection:bg-primary/40'
                                  ]"
                                ></textarea>
                                <div
                                  v-if="!showSecrets[item.key] && !sshPrivateKeyFocused && item.value"
                                  @click="toggleSecret(item.key)"
                                  class="absolute inset-0 flex flex-col items-center justify-center bg-gray-900/10 backdrop-blur-[1.5px] rounded-lg cursor-pointer select-none group"
                                  title="点击解除遮罩查看完整明文"
                                >
                                  <span class="inline-flex items-center gap-1.5 rounded-full bg-white/95 px-3 py-1 text-xs font-medium text-gray-700 shadow-md border border-gray-200 group-hover:bg-white group-hover:scale-105 transition-all">
                                    <EyeIcon class="h-4 w-4 text-gray-500" />
                                    私钥已脱敏遮罩保护（点击查看明文）
                                  </span>
                                </div>
                              </div>

                              <!-- 实时状态校验与友好提示 -->
                              <div class="mt-2.5">
                                <!-- 公钥警告 -->
                                <div
                                  v-if="validateSshPrivateKey(item.value).status === 'public_key'"
                                  class="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-900 leading-relaxed"
                                >
                                  <ExclamationTriangleIcon class="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
                                  <div>
                                    <div class="font-semibold text-amber-800">格式严重警告：当前填入的是公钥（Public Key）！</div>
                                    <div class="mt-0.5 text-amber-700">
                                      此处必须填入用于 SSH 客户端登录的<strong>私钥（Private Key）</strong>文本。公钥（如 <code class="bg-amber-100/80 px-1 rounded font-mono">id_ed25519.pub</code>）应配置在远程主机的 <code class="bg-amber-100/80 px-1 rounded font-mono">~/.ssh/authorized_keys</code> 中，而非填在平台管理端。
                                    </div>
                                  </div>
                                </div>

                                <!-- 格式错误警告 -->
                                <div
                                  v-else-if="validateSshPrivateKey(item.value).status === 'invalid'"
                                  class="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-800 leading-relaxed"
                                >
                                  <XCircleIcon class="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
                                  <div>
                                    <div class="font-semibold text-rose-700">私钥格式不完整或缺少关键首尾标识</div>
                                    <div class="mt-0.5 text-rose-600">
                                      {{ validateSshPrivateKey(item.value).message }}
                                    </div>
                                  </div>
                                </div>

                                <!-- 已安全保存脱敏提示 -->
                                <div
                                  v-else-if="validateSshPrivateKey(item.value).status === 'masked'"
                                  class="flex items-start gap-2.5 rounded-lg border border-emerald-200/90 bg-emerald-50/80 p-3 text-xs text-emerald-900 leading-relaxed shadow-xs"
                                >
                                  <CheckCircleIcon class="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
                                  <div class="space-y-1">
                                    <div class="font-semibold text-emerald-900 flex items-center gap-1.5">
                                      <span>私钥已安全保存到服务端数据库</span>
                                      <span class="rounded bg-emerald-100 px-1.5 py-px text-[10px] text-emerald-800 font-mono">已脱敏保护</span>
                                    </div>
                                    <div class="text-emerald-700">
                                      为保障凭据安全，界面仅回显脱敏掩码（如 <code class="bg-emerald-100 px-1 py-0.5 rounded font-mono text-[11px]">---****----</code>）。若无需更换密钥，请<strong>保持当前内容不变</strong>；如需更换私钥，可点击右上角<strong>「清空」</strong>或直接全选粘贴新的完整私钥。
                                    </div>
                                  </div>
                                </div>

                                <!-- 校验通过提示 -->
                                <div
                                  v-else-if="validateSshPrivateKey(item.value).status === 'valid'"
                                  class="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50/70 p-2 text-xs text-emerald-800 leading-relaxed"
                                >
                                  <CheckCircleIcon class="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
                                  <div>
                                    <span class="font-medium text-emerald-700">{{ validateSshPrivateKey(item.value).message }}</span>
                                    <span class="ml-1 text-emerald-600 text-[11px]">平台将在执行时生成临时 0600 权限文件供 ssh -i 安全使用，任务完毕自动擦除。</span>
                                  </div>
                                </div>

                                <!-- 留空引导提示 -->
                                <div
                                  v-else
                                  class="text-[11px] text-gray-500 leading-relaxed space-y-0.5"
                                >
                                  <div><strong>填写指南：</strong>粘贴 OpenSSH 或 RSA PEM 格式的未加密私钥完整文本。平台会严格保护敏感内容，绝不在任何进程参数中暴露。</div>
                                </div>
                              </div>

                              <!-- 可折叠展开的格式示例与生成指引卡片 -->
                              <div
                                v-if="sshPrivateKeyExampleExpanded"
                                class="mt-3 rounded-lg border border-sky-100 bg-sky-50/60 p-3 text-xs text-primary-dark space-y-2.5"
                              >
                                <div class="flex items-center justify-between">
                                  <span class="font-semibold text-primary-dark">SSH 私钥标准格式与生成指引</span>
                                  <button
                                    type="button"
                                    @click="copySshPrivateKeyExample"
                                    class="inline-flex items-center gap-1 rounded bg-white px-2 py-0.5 text-[11px] font-medium text-primary-dark border border-sky-200 shadow-xs hover:bg-sky-50 transition-colors"
                                  >
                                    <DocumentDuplicateIcon class="h-3.5 w-3.5" />
                                    <span>{{ sshPrivateKeyCopied ? '已复制示例' : '复制标准格式模板' }}</span>
                                  </button>
                                </div>
                                <div class="text-[11px] leading-relaxed text-primary-dark">
                                  沙箱自动化连接推荐使用 <strong>无密码保护（No Passphrase）</strong> 的 Ed25519 或 RSA 密钥对：
                                  <code class="mt-1 block rounded bg-white/90 p-1.5 font-mono text-[11px] text-primary-dark border border-sky-100">
                                    ssh-keygen -t ed25519 -N "" -f ~/.ssh/nanzi_sandbox_key
                                  </code>
                                </div>
                                <div class="text-[11px] text-primary-dark">
                                  将生成的 <code class="font-mono bg-white/70 px-1 py-0.5 rounded border border-sky-100">nanzi_sandbox_key</code> 完整文本粘贴到上方输入框，并将对应的公钥 <code class="font-mono bg-white/70 px-1 py-0.5 rounded border border-sky-100">nanzi_sandbox_key.pub</code> 追加写入远端主机的 <code class="font-mono bg-white/70 px-1 py-0.5 rounded border border-sky-100">~/.ssh/authorized_keys</code>。
                                </div>
                              </div>
                            </div>
                          </div>
                          <div v-else-if="item.key === 'image_api_format' || item.key === 'image_api_format_edit'" class="space-y-2">
                            <!-- 自定义下拉而非原生 select：原生 option 只能放纯文本，
                                 而这两种协议必须同时看到「格式名 + 请求路径」才判断得出该选哪个。 -->
                            <div class="relative max-w-md">
                              <button
                                type="button"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                :aria-expanded="imageFormatOpenKey === item.key"
                                class="flex w-full items-center gap-2 rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 text-left transition-colors hover:border-gray-400 disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70"
                                :class="imageFormatOpenKey === item.key ? 'border-primary ring-1 ring-primary' : ''"
                                @click.stop="imageFormatOpenKey = imageFormatOpenKey === item.key ? null : item.key"
                              >
                                <span class="min-w-0 flex-1">
                                  <span class="flex items-center gap-1.5 text-[13px] font-semibold text-gray-800">
                                    {{ imageFormatCurrentOf(item).title }}
                                    <span
                                      v-if="imageFormatCurrentOf(item).badge"
                                      class="rounded-full bg-emerald-100 px-1.5 py-0.5 text-[9.5px] font-semibold text-emerald-700"
                                    >{{ imageFormatCurrentOf(item).badge }}</span>
                                  </span>
                                  <span class="mt-0.5 block truncate font-mono text-[10.5px] text-gray-400">
                                    {{ imageFormatCurrentOf(item).path }}
                                  </span>
                                </span>
                                <svg
                                  class="h-3.5 w-3.5 flex-none text-gray-400 transition-transform"
                                  :class="imageFormatOpenKey === item.key ? 'rotate-180' : ''"
                                  viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"
                                >
                                  <path stroke-linecap="round" stroke-linejoin="round" d="M6 9l6 6 6-6" />
                                </svg>
                              </button>

                              <div
                                v-if="imageFormatOpenKey === item.key"
                                class="absolute left-0 right-0 top-full z-30 mt-1 rounded-xl border border-gray-200 bg-white p-1 shadow-xl"
                              >
                                <button
                                  v-for="opt in imageFormatOptionsOf(item)"
                                  :key="opt.value"
                                  type="button"
                                  class="block w-full rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-gray-50"
                                  :class="item.value === opt.value ? 'bg-primary/5' : ''"
                                  @click="selectImageFormat(item, opt.value)"
                                >
                                  <span
                                    class="flex items-center gap-1.5 text-[13px] font-semibold"
                                    :class="item.value === opt.value ? 'text-primary' : 'text-gray-800'"
                                  >
                                    {{ opt.title }}
                                    <span
                                      v-if="opt.badge"
                                      class="rounded-full bg-emerald-100 px-1.5 py-0.5 text-[9.5px] font-semibold text-emerald-700"
                                    >{{ opt.badge }}</span>
                                  </span>
                                  <span class="mt-0.5 block break-all font-mono text-[10.5px] text-gray-500">{{ opt.path }}</span>
                                  <span class="mt-0.5 block text-[10.5px] leading-relaxed text-gray-400">{{ opt.note }}</span>
                                </button>
                              </div>
                            </div>
                            <p v-if="item.key === 'image_api_format'" class="text-[11px] leading-relaxed text-gray-500">
                              点下方「测试生成」立刻验证：<strong>404</strong> 是路径不对，<strong>No available channel</strong> 是该渠道不支持这个协议。
                            </p>
                            <p v-else class="text-[11px] leading-relaxed text-gray-500">
                              点下方「测试改图」立刻验证；三档互不影响，与生图格式也无关。
                            </p>
                          </div>
                          <div v-else-if="item.key === 'image_model'" class="space-y-2">
                             <div class="flex items-center gap-2">
                                <input
                                   type="text"
                                   v-model="item.value"
                                   :disabled="isConfigItemDisabled(String(category), item)"
                                   placeholder="如 qwen-image-21-turbo"
                                   class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed font-mono flex-1"
                                />
                                <button
                                   type="button"
                                   :disabled="isConfigItemDisabled(String(category), item)"
                                   class="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-primary/30 bg-white px-3 py-2 text-xs font-medium text-primary shadow-sm transition-colors hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-50"
                                   title="调用 GET {API 地址}/models 拉取列表后点选，比手打稳"
                                   @click="openImageModelModal()"
                                >
                                   <PhotoIcon class="h-3.5 w-3.5" />
                                   从列表选择
                                </button>
                             </div>
                             <p class="text-[11px] leading-relaxed text-gray-500">
                                必须与 <code class="font-mono">GET {API 地址}/models</code> 返回的 id 完全一致——手打差一个字母就 404。
                             </p>
                          </div>
                          <div v-else-if="item.key === 'image_model_edit'" class="space-y-2">
                            <div class="flex flex-wrap items-center gap-2">
                              <input
                                type="text"
                                v-model="item.value"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                :placeholder="imageEditModelPlaceholder"
                                class="shadow-sm focus:ring-primary focus:border-primary block w-full min-w-[12rem] flex-1 border-gray-300 rounded-md bg-white font-mono disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed sm:text-sm"
                              />
                              <button
                                type="button"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                class="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-gray-300 bg-white px-3 py-2 text-xs font-medium text-gray-700 shadow-sm transition-colors hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                                title="清空此项：改图跟随生图模型 image_model"
                                @click="followGenerationModel(item)"
                              >
                                跟随生图
                              </button>
                              <button
                                type="button"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                class="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-primary/30 bg-white px-3 py-2 text-xs font-medium text-primary shadow-sm transition-colors hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-50"
                                title="调用 GET {API 地址}/models 拉取列表后点选，比手打稳"
                                @click="openImageModelModal('image_model_edit')"
                              >
                                <PhotoIcon class="h-3.5 w-3.5" />
                                指定模型
                              </button>
                            </div>
                            <p class="text-[11px] leading-relaxed text-gray-500">
                              留空 = 跟随上面的生图模型；填了就单独用它跑改图。改图模型必须能接收图片输入——
                              只支持文生图的模型（如某些 kolors 部署）会让改图失败，用「测试改图」验证一次即可。
                            </p>
                          </div>
                          <div v-else-if="item.key === 'image_default_size'" class="space-y-2">
                            <!-- 下拉而不是文本框：这个值必须落在白名单里，自由输入只会造出
                                 「填了但保存后被纠正成别的」这种查不到的错位。 -->
                            <select
                              v-model="item.value"
                              :disabled="isConfigItemDisabled(String(category), item)"
                              class="block w-full max-w-xs rounded-md border-gray-300 bg-white p-2 shadow-sm focus:border-primary focus:ring-primary disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70 sm:text-sm"
                            >
                              <option v-for="opt in imageDefaultSizeOptions(item)" :key="opt" :value="opt">
                                {{ opt }}{{ ratioLabelOf(opt) ? `（${ratioLabelOf(opt)}）` : '' }}
                              </option>
                            </select>
                            <p class="text-[11px] leading-relaxed text-gray-500">
                              只能从「允许的分辨率」里选。用户没在对话里指定比例时用它。
                              <template v-if="!imageDefaultSizeInAllowed(item)">
                                <strong class="text-amber-700">当前值不在白名单内</strong>，保存后会被自动改成白名单里的第一个。
                              </template>
                            </p>
                          </div>
                          <div v-else-if="item.key === 'image_allowed_sizes'" class="space-y-2.5">
                             <div class="flex flex-wrap items-center gap-2">
                                <button
                                   v-for="size in imageSizeOptions(item)"
                                   :key="size"
                                   type="button"
                                   :disabled="isConfigItemDisabled(String(category), item)"
                                   class="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-60"
                                   :class="imageSizeList(item).includes(size)
                                     ? 'border-primary bg-primary text-white'
                                     : 'border-gray-300 bg-white text-gray-600 hover:border-primary/40 hover:bg-primary/5'"
                                   @click="toggleImageSize(item, size)"
                                >
                                   <svg v-if="imageSizeList(item).includes(size)" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="h-3.5 w-3.5">
                                      <path fill-rule="evenodd" d="M16.704 5.29a1 1 0 010 1.42l-7.5 7.5a1 1 0 01-1.42 0l-3.5-3.5a1 1 0 111.42-1.42l2.79 2.79 6.79-6.79a1 1 0 011.42 0z" clip-rule="evenodd" />
                                   </svg>
                                   <span class="font-mono">{{ size }}</span>
                                   <span class="text-[10px] opacity-70">{{ ratioLabelOf(size) }}</span>
                                </button>
                             </div>
                             <p class="text-[11px] leading-relaxed text-gray-500">
                                只有勾选的尺寸会写进工具说明，模型只能从中挑。聊天格式对不认识的尺寸<strong>不报错</strong>、
                                会静默回退成别的尺寸，原生图像格式才会明确报错——白名单是为了两种协议下都不出「看不出来的错」。
                             </p>
                          </div>
                          <div v-else-if="item.is_secret && item.key !== 'embed_api_key'">
                             <!-- relative 只能裹输入框和眼睛。之前它连下面的说明文字、测试连接按钮
                                  一起裹着，`inset-y-0` 按整块高度算，眼睛就被推到了输入框下沿。 -->
                             <div class="relative">
                                <input :type="showSecrets[item.key] ? 'text' : 'password'" v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md pr-10 bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed" @focus="focusSecretInput(item.key, $event)" />
                                <div @click="toggleSecret(item.key)" class="absolute inset-y-0 right-0 pr-3 flex items-center cursor-pointer text-gray-400">
                                   <EyeIcon v-if="!showSecrets[item.key]" class="h-5 w-5" />
                                   <EyeSlashIcon v-else class="h-5 w-5" />
                                </div>
                             </div>
                             <p v-if="item.key === 'image_api_key'" class="mt-1.5 text-[11px] leading-relaxed text-gray-500">
                               框里是脱敏值（形如 <code class="font-mono">abc****wxyz</code>）。点进来会全选，直接输入即可整体替换；
                               原样不动地保存不会改动已存的密钥。
                             </p>
                             <div v-if="item.key === 'ragflow_api_key'" class="mt-3 flex flex-wrap items-center gap-3">
                               <button
                                 type="button"
                                 @click="testRagflowMetadataConnection"
                                 :disabled="ragflowTestDisabled || ragflowConnectionTesting"
                                 class="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-sm font-medium text-primary-dark shadow-sm transition-colors hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-50"
                               >
                                 <PlayIcon v-if="!ragflowConnectionTesting" class="h-4 w-4" />
                                 <span v-else class="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent"></span>
                                 {{ ragflowConnectionTesting ? '测试中...' : '测试连接' }}
                               </button>
                               <span
                                 v-if="ragflowConnectionResult"
                                 class="inline-flex min-w-0 items-center gap-1 text-xs leading-relaxed"
                                 :class="ragflowConnectionResult.status === 'success' ? 'text-emerald-700' : 'text-rose-700'"
                               >
                                 <CheckCircleIcon v-if="ragflowConnectionResult.status === 'success'" class="h-4 w-4 shrink-0" />
                                 <XCircleIcon v-else class="h-4 w-4 shrink-0" />
                                 <span>{{ ragflowConnectionResult.message }}</span>
                               </span>
                               <span v-else class="text-xs text-gray-500">仅测试连接，不会自动保存配置</span>
                             </div>
                          </div>
                          <div v-else-if="item.key === 'external_sql_data_source'" class="space-y-2.5">
                            <input
                              type="text"
                              v-model="item.value"
                              :disabled="isConfigItemDisabled(String(category), item)"
                              class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2"
                              placeholder="如 default_clickhouse"
                            />
                            <div class="flex flex-wrap items-center gap-3">
                              <button
                                type="button"
                                @click="testRemoteSqlConnection"
                                :disabled="remoteSqlTestDisabled || remoteSqlConnectionTesting"
                                class="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm font-medium text-emerald-700 shadow-sm transition-colors hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                <PlayIcon v-if="!remoteSqlConnectionTesting" class="h-4 w-4" />
                                <span v-else class="h-4 w-4 animate-spin rounded-full border-2 border-emerald-400 border-t-transparent"></span>
                                {{ remoteSqlConnectionTesting ? '测试中...' : '测试连接' }}
                              </button>
                              <span
                                v-if="remoteSqlConnectionResult"
                                class="inline-flex min-w-0 items-center gap-1 text-xs leading-relaxed"
                                :class="remoteSqlConnectionResult.status === 'success' ? 'text-emerald-700' : 'text-rose-700'"
                              >
                                <CheckCircleIcon v-if="remoteSqlConnectionResult.status === 'success'" class="h-4 w-4 shrink-0" />
                                <XCircleIcon v-else class="h-4 w-4 shrink-0" />
                                <span>{{ remoteSqlConnectionResult.message }}</span>
                              </span>
                              <span v-else class="text-xs text-gray-500">仅测试连接，不会自动保存配置</span>
                            </div>
                          </div>
                          <div v-else-if="item.key === 'third_party_user_sync_config'">
                              <div class="border border-gray-200/80 rounded-xl p-4 bg-gray-50/50 space-y-4 shadow-inner">
                                 <!-- 状态与定时自动同步 -->
                                 <div class="flex flex-wrap items-center justify-between gap-3" :class="{ 'pb-3 border-b border-gray-200/60': showUserSyncDetail }">
                                    <div class="flex flex-wrap items-center gap-x-6 gap-y-2">
                                       <div class="flex items-center gap-2">
                                          <span class="text-xs font-semibold text-gray-500">同步状态:</span>
                                          <span v-if="parseJson(item.value)?.enabled" class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium bg-emerald-100 text-emerald-800 border border-emerald-200">
                                             <span class="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                                             已启用
                                          </span>
                                          <span v-else class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-800 border border-gray-200">
                                             <span class="w-1.5 h-1.5 rounded-full bg-gray-400"></span>
                                             已禁用
                                          </span>
                                       </div>
                                       <div class="flex items-center gap-2">
                                          <span class="text-xs font-semibold text-gray-500">定时周期:</span>
                                          <span class="text-xs font-medium text-gray-600 bg-gray-100/80 px-2.5 py-0.5 rounded border border-gray-200">
                                             {{ 
                                                parseJson(item.value)?.schedule === 'off' ? '未开启定时自动同步' :
                                                parseJson(item.value)?.schedule === 'hourly' ? '每小时自动同步' :
                                                parseJson(item.value)?.schedule === 'daily' ? '每日凌晨 2:00 同步' :
                                                parseJson(item.value)?.schedule === 'weekly' ? '每周一凌晨 2:00 同步' : '未开启'
                                             }}
                                          </span>
                                       </div>
                                    </div>

                                    <!-- Toggle Details Button -->
                                    <button 
                                       @click="showUserSyncDetail = !showUserSyncDetail"
                                       class="inline-flex items-center gap-1 text-[11px] font-medium text-gray-500 hover:text-primary hover:bg-white active:bg-gray-100 border border-gray-200 rounded-md px-2 py-1 transition-all focus:outline-none select-none shadow-sm cursor-pointer"
                                    >
                                       <span>{{ showUserSyncDetail ? '收起配置详情' : '查看配置详情' }}</span>
                                       <svg 
                                          class="w-3.5 h-3.5 transform transition-transform duration-200" 
                                          :class="{ 'rotate-180': showUserSyncDetail }"
                                          fill="none" stroke="currentColor" viewBox="0 0 24 24"
                                       >
                                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                                       </svg>
                                    </button>
                                 </div>
                                 
                                 <!-- 可折叠详细参数信息 -->
                                 <div v-show="showUserSyncDetail" class="space-y-4 pt-1 transition-all duration-300">
                                    <!-- 数据源与对应表 -->
                                    <div class="grid grid-cols-1 sm:grid-cols-2 gap-3.5 text-xs">
                                       <div class="flex items-center justify-between bg-white px-3 py-2 rounded-lg border border-gray-200">
                                          <span class="font-medium text-gray-500">外部数据源 ID:</span>
                                          <span class="font-mono text-gray-800 font-bold bg-slate-50 px-2 py-0.5 rounded border border-slate-200">{{ parseJson(item.value)?.connection_config_id || '未配置' }}</span>
                                       </div>
                                       <div class="flex items-center justify-between bg-white px-3 py-2 rounded-lg border border-gray-200">
                                          <span class="font-medium text-gray-500">外部用户表名:</span>
                                          <span class="font-mono text-primary-dark font-semibold bg-primary/5 px-2 py-0.5 rounded border border-primary/10">{{ parseJson(item.value)?.table_name || '未配置' }}</span>
                                       </div>
                                    </div>

                                    <!-- 核心字段映射 -->
                                    <div class="space-y-2">
                                       <span class="text-xs font-semibold text-gray-700 block">核心字段映射:</span>
                                       <div class="bg-white rounded-lg border border-gray-200 divide-y divide-gray-100 overflow-hidden shadow-sm">
                                          <div class="grid grid-cols-[110px_1fr] px-3.5 py-2.5 text-xs items-center">
                                             <span class="text-gray-500 font-medium">用户名 (user_name):</span>
                                             <span class="font-mono text-gray-800 bg-gray-100 px-2 py-0.5 rounded w-max border border-gray-200/60">{{ parseJson(item.value)?.field_map?.user_name || '未配置' }}</span>
                                          </div>
                                          <div class="grid grid-cols-[110px_1fr] px-3.5 py-2.5 text-xs items-center">
                                             <span class="text-gray-500 font-medium">真实姓名 (real_name):</span>
                                             <span class="font-mono text-gray-800 bg-gray-100 px-2 py-0.5 rounded w-max border border-gray-200/60">{{ parseJson(item.value)?.field_map?.real_name || '未配置' }}</span>
                                          </div>
                                          <div class="grid grid-cols-[110px_1fr] px-3.5 py-2.5 text-xs items-center">
                                             <span class="text-gray-500 font-medium">备注说明 (remark):</span>
                                             <span class="font-mono text-gray-800 bg-gray-100 px-2 py-0.5 rounded w-max border border-gray-200/60">{{ parseJson(item.value)?.field_map?.remark || '未配置' }}</span>
                                          </div>
                                          <div class="grid grid-cols-[110px_1fr] px-3.5 py-2.5 text-xs items-center">
                                             <span class="text-gray-500 font-medium">邮箱 (email):</span>
                                             <span class="font-mono text-gray-800 bg-gray-100 px-2 py-0.5 rounded w-max border border-gray-200/60">{{ parseJson(item.value)?.field_map?.email || '未配置' }}</span>
                                          </div>
                                       </div>
                                    </div>

                                    <!-- 额外字段扩展 -->
                                    <div v-if="parseJson(item.value)?.extra_data_mappings?.length" class="space-y-2 pt-1">
                                       <span class="text-xs font-semibold text-gray-700 block">扩展字段同步:</span>
                                       <div class="flex flex-wrap gap-2">
                                          <span v-for="map in parseJson(item.value).extra_data_mappings" :key="map.json_key" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-slate-100/80 text-slate-700 border border-slate-200/60 text-[11px] font-mono shadow-sm">
                                             {{ map.json_key }} 
                                             <span class="text-slate-400">←</span>
                                             {{ map.source_column }}
                                          </span>
                                       </div>
                                    </div>
                                 </div>
                              </div>
                              <p class="mt-2 text-xs text-primary bg-primary/5 p-2.5 rounded-lg border border-primary/10 leading-normal select-none">
                                  <strong>提示：</strong>该配置项为只读模式。如需配置或测试同步规则，请前往 <strong>【用户管理】</strong> 页面进行设置。
                              </p>
                          </div>
                          <div v-else-if="['ragflow_dataset_ids', 'knowledge_ragflow_dataset_ids'].includes(item.key)">
                               <div class="flex space-x-2">
                                   <input
                                type="text"
                                v-model="item.value"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                :placeholder="item.key === 'sandbox_k8s_existing_pvc' ? '留空自动共享平台数据卷；填 none 强制独立临时卷；也可填具体 PVC 名' : (item.key === 'sandbox_k8s_storage_class' ? '例如 local-path、gp3（可选，留空使用默认存储类）' : '')"
                                class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed"
                              />
                                   <button
                                       v-if="canSave"
                                       @click="openDatasetSelector(item)"
                                       class="inline-flex shrink-0 items-center gap-1.5 px-3 py-2 bg-white border border-gray-300 rounded-md text-gray-500 hover:text-primary hover:border-primary transition-colors"
                                       :title="item.key === 'knowledge_ragflow_dataset_ids' ? '测试连接并配置默认知识库' : '选择知识库'"
                                    >
                                       <CircleStackIcon class="w-5 h-5" />
                                       <span v-if="item.key === 'knowledge_ragflow_dataset_ids'" class="whitespace-nowrap text-xs font-medium">测试 &amp; 配置默认知识库</span>
                                   </button>
                               </div>
                          </div>
                          <div v-else-if="item.key === 'chatbi_sample_knowledge_base'">
                               <div v-if="metadataProvider === 'local'" class="text-sm text-gray-500 py-2 bg-gray-50 border border-gray-200 rounded-md px-3 font-medium flex items-center">
                                   <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium bg-primary/10 text-primary-dark mr-2 border border-primary/20 whitespace-nowrap shrink-0">local-redis</span>
                                   使用本地 Redis 向量存储 (HNSW)
                               </div>
                               <div v-else class="flex items-center space-x-2">
                                   <input type="text" v-model="item.value" :disabled="true" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed" />
                                   <span class="inline-flex items-center px-3 py-1.5 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800 shrink-0 select-none border border-emerald-200">
                                       chatbi-example-meta
                                   </span>
                                   <!-- 同「测试 Embedding 连接」：后端 test-connection 要求 config_save，无权限时必须隐藏 -->
                                   <button
                                       v-if="canSave"
                                       @click="testChatBiKb(item)"
                                       :disabled="chatbiKbTesting"
                                       class="inline-flex items-center px-3 py-2 border border-gray-300 shadow-sm text-sm leading-4 font-medium rounded-md text-gray-700 bg-white hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary disabled:opacity-50 shrink-0"
                                   >
                                       <PlayIcon v-if="!chatbiKbTesting" class="h-4 w-4 mr-1.5 text-gray-500" />
                                       <span v-else class="animate-spin h-4 w-4 mr-1.5 border-2 border-primary border-t-transparent rounded-full"></span>
                                       测试
                                   </button>
                               </div>
                          </div>
                          <div v-else-if="item.key === 'embed_api_url'">
                              <input
                                type="text"
                                v-model="item.value"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                placeholder="https://api.openai.com/v1"
                                class="block h-9 w-full rounded-lg border border-gray-300 bg-white px-2.5 font-mono text-[12.5px] text-gray-800 shadow-sm outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/15 disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70"
                              />
                              <p class="mt-1 text-[11px] text-gray-500">手动填写模式：保存后严格使用此处配置的独立网关地址与密钥。</p>
                          </div>
                          <div v-else-if="item.key === 'embed_api_key'">
                              <div class="relative">
                                  <input :type="showSecrets[item.key] ? 'text' : 'password'" v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" placeholder="粘贴 API Key（本地/无鉴权网关可留空）" class="block h-9 w-full rounded-lg border border-gray-300 bg-white pl-2.5 pr-9 font-mono text-[12.5px] text-gray-800 shadow-sm outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/15 disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70" />
                                  <div @click="toggleSecret(item.key)" class="absolute inset-y-0 right-0 pr-2.5 flex items-center cursor-pointer text-gray-400 hover:text-gray-600">
                                      <EyeIcon v-if="!showSecrets[item.key]" class="h-4 w-4" />
                                      <EyeSlashIcon v-else class="h-4 w-4" />
                                  </div>
                              </div>
                              <p class="mt-1 text-[11px] text-gray-500">API Key 可留空；若供应商需要鉴权，测试时会返回对应错误。</p>
                          </div>
                          <div v-else-if="item.key === 'embed_model_name'">
                              <input
                                type="text"
                                v-model="item.value"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                placeholder="例如: bge-m3 或 text-embedding-3-large"
                                class="block h-9 w-full rounded-lg border border-gray-300 bg-white px-2.5 font-mono text-[12.5px] text-gray-800 shadow-sm outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/15 disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70"
                              />
                          </div>
                          <div v-else-if="item.key === 'embed_dimensions'">
                              <input
                                type="text"
                                v-model="item.value"
                                @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                                @input="item.value = item.value.replace(/\D/g, '')"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                placeholder="例如: 1024"
                                class="block h-9 w-full max-w-[220px] rounded-lg border border-gray-300 bg-white px-2.5 font-mono text-[12.5px] text-gray-800 shadow-sm outline-none transition-colors focus:border-primary focus:ring-2 focus:ring-primary/15 disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70"
                              />
                              <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                                <button
                                  v-for="preset in EMBED_DIMENSION_PRESETS"
                                  :key="preset"
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  class="h-6 rounded border px-2 font-mono text-[11px] transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
                                  :class="String(item.value || '').trim() === String(preset) ? 'border-primary bg-white font-semibold text-primary shadow-2xs' : 'border-transparent bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-slate-900'"
                                  @click="item.value = String(preset)"
                                >{{ preset }}</button>
                              </div>
                              <!-- 无 element:system:config_save 时隐藏：test-connection 端点要求同权限，暴露只会 403 -->
                              <div v-if="canSave" class="mt-3 flex flex-wrap items-center gap-2">
                                <button
                                    v-if="canSave"
                                    type="button"
                                    @click="testGlobalEmbed"
                                    :disabled="globalEmbedTestDisabled"
                                    class="inline-flex h-8 min-w-[144px] items-center justify-center gap-1.5 rounded-lg border border-gray-300 bg-white px-3 text-xs font-medium text-gray-700 shadow-2xs transition-colors hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary/20 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                                >
                                    <PlayIcon v-if="!globalEmbedTesting" class="h-3.5 w-3.5 text-gray-500" />
                                    <span v-else class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-primary border-t-transparent"></span>
                                    <span>{{ globalEmbedTesting ? '测试中…' : '测试 Embedding 连接' }}</span>
                                </button>
                                <span
                                  v-if="globalEmbedTestResult && !globalEmbedTestResult.ok"
                                  class="inline-flex items-center rounded-md border border-rose-200 bg-rose-50 px-2 py-1 text-[11.5px] text-rose-700"
                                >✗ {{ globalEmbedTestResult.message || '连接失败' }}</span>
                                <span
                                  v-else-if="globalEmbedTestResult && globalEmbedTestResult.ok && globalEmbedTestResult.dimensions && String(globalEmbedTestResult.dimensions) !== String(item.value || '').trim()"
                                  class="inline-flex flex-wrap items-center gap-1.5 rounded-md border border-amber-200 bg-amber-50 px-2 py-1 text-[11.5px] text-amber-800"
                                >
                                  <span>✓ 连接正常 ({{ globalEmbedTestResult.ms }}ms) · 实测维度 <b>{{ globalEmbedTestResult.dimensions }}</b> ≠ 当前 {{ item.value || '空' }}</span>
                                  <button
                                    type="button"
                                    class="font-semibold text-amber-900 underline underline-offset-2 cursor-pointer"
                                    @click="adoptMeasuredEmbedDimensions(globalEmbedTestResult.dimensions!)"
                                  >采用 {{ globalEmbedTestResult.dimensions }}</button>
                                </span>
                                <span
                                  v-else-if="globalEmbedTestResult && globalEmbedTestResult.ok"
                                  class="inline-flex items-center rounded-md border border-emerald-200 bg-emerald-50 px-2 py-1 text-[11.5px] text-emerald-700"
                                >
                                  ✓ 连接正常 · {{ globalEmbedTestResult.ms }}ms<template v-if="globalEmbedTestResult.dimensions"> · 实测维度 {{ globalEmbedTestResult.dimensions }}（已匹配）</template>
                                </span>
                              </div>
                          </div>
                          <div v-else-if="['ragflow_similarity_threshold', 'ragflow_vector_weight', 'chatbi_sample_similarity_threshold', 'chatbi_sample_vector_similarity_weight', 'knowledge_ragflow_similarity_threshold', 'knowledge_ragflow_vector_weight', 'llm_temperature'].includes(item.key)">
                              <!-- items-start + 数值框等高（h-9）：让数值框与「滑块行」中心对齐，
                                   而不是在整个「滑块 + 刻度 + 温度引导」区域里居中导致视觉下坠。 -->
                              <div class="flex items-start space-x-4">
                                  <div class="min-w-0 flex-1">
                                      <input
                                        type="range"
                                        min="0"
                                        max="1"
                                        step="0.05"
                                        :value="Number(item.value)"
                                        :disabled="isConfigItemDisabled(String(category), item)"
                                        @input="(e) => item.value = (e.target as HTMLInputElement).value"
                                        class="w-full h-2 my-3.5 bg-gray-200 rounded-lg appearance-none cursor-pointer accent-primary disabled:opacity-50"
                                      />
                                      <div class="flex justify-between text-xs text-gray-400 mt-1 font-mono">
                                          <span class="flex items-center">
                                            0.0
                                            <span v-if="item.key === 'llm_temperature'" class="text-[10px] text-gray-500 font-sans ml-1 select-none">(更严谨/精准)</span>
                                            <span v-else-if="['ragflow_similarity_threshold', 'chatbi_sample_similarity_threshold', 'knowledge_ragflow_similarity_threshold'].includes(item.key)" class="text-[10px] text-gray-500 font-sans ml-1 select-none">(无门槛)</span>
                                            <span v-else-if="['ragflow_vector_weight', 'chatbi_sample_vector_similarity_weight', 'knowledge_ragflow_vector_weight'].includes(item.key)" class="text-[10px] text-gray-500 font-sans ml-1 select-none">(只看关键词)</span>
                                          </span>
                                          <span>0.5</span>
                                          <span class="flex items-center">
                                            1.0
                                            <span v-if="item.key === 'llm_temperature'" class="text-[10px] text-gray-500 font-sans ml-1 select-none">(更随机/发散)</span>
                                            <span v-else-if="['ragflow_similarity_threshold', 'chatbi_sample_similarity_threshold', 'knowledge_ragflow_similarity_threshold'].includes(item.key)" class="text-[10px] text-gray-500 font-sans ml-1 select-none">(极高门槛)</span>
                                            <span v-else-if="['ragflow_vector_weight', 'chatbi_sample_vector_similarity_weight', 'knowledge_ragflow_vector_weight'].includes(item.key)" class="text-[10px] text-gray-500 font-sans ml-1 select-none">(只看语义)</span>
                                          </span>
                                      </div>
                                      <div v-if="item.key === 'llm_temperature'" class="mt-2 grid grid-cols-1 gap-1 text-[11px] leading-4 text-gray-500 sm:grid-cols-3 sm:gap-2">
                                          <p v-for="guidance in temperatureScaleGuidance" :key="guidance.range">
                                              <span class="font-medium text-gray-600">{{ guidance.range }}</span>：{{ guidance.description }}
                                          </p>
                                          <p class="sm:col-span-3 text-primary">
                                              当前 {{ Number(item.value).toFixed(2) }}：{{ getTemperatureGuidance(item.value) }}
                                          </p>
                                      </div>
                                  </div>
                                  <div class="w-20 shrink-0">
                                      <input
                                        type="number"
                                        v-model="item.value"
                                        :disabled="isConfigItemDisabled(String(category), item)"
                                        min="0"
                                        max="1"
                                        step="0.05"
                                        class="block h-9 w-full rounded-md border-gray-300 bg-white text-center font-mono text-sm shadow-sm focus:border-primary focus:ring-primary disabled:bg-gray-100 disabled:opacity-70"
                                      />
                                  </div>
                              </div>
                          </div>
                          <div v-else-if="item.key === 'password_expire_days'">
                             <div class="flex items-center gap-2 max-w-xs">
                               <input
                                 type="number"
                                 min="1"
                                 step="1"
                                 :value="item.value"
                                 :disabled="isConfigItemDisabled(String(category), item)"
                                 @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                                 @input="(e) => {
                                   const raw = (e.target as HTMLInputElement).value.replace(/\D/g, '')
                                   item.value = raw
                                   ;(e.target as HTMLInputElement).value = raw
                                 }"
                                 @blur="() => {
                                   if (!item.value || parseInt(item.value, 10) < 1) {
                                     item.value = '30'
                                   }
                                 }"
                                 class="w-28 px-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary/20 focus:border-primary outline-none transition-all disabled:bg-white disabled:cursor-not-allowed"
                                 placeholder="30"
                               />
                               <span class="text-xs font-semibold text-gray-500">天</span>
                               <span class="text-[11px] text-gray-400">（默认 30 天）</span>
                             </div>
                             <p
                               v-if="item.description"
                               class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                             >{{ item.description }}</p>
                          </div>
                          <div v-else-if="['sandbox_auto_warm', 'sandbox_orphan_reconcile'].includes(item.key)">
                              <div class="flex items-center">
                                <button
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @click="item.value = item.value === 'true' ? 'false' : 'true'"
                                  class="relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed shadow-inner"
                                  :class="item.value === 'true' ? 'bg-primary' : 'bg-gray-200'"
                                  :aria-label="item.key === 'sandbox_auto_warm' ? '自动预热沙箱开关' : '孤儿沙箱对账开关'"
                                >
                                  <span
                                    aria-hidden="true"
                                    class="pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out"
                                    :class="item.value === 'true' ? 'translate-x-5' : 'translate-x-0'"
                                  ></span>
                                </button>
                                <span class="ml-3 text-xs font-medium" :class="item.value === 'true' ? 'text-primary font-semibold' : 'text-gray-500'">
                                  {{ item.key === 'sandbox_auto_warm'
                                    ? (item.value === 'true' ? '已开启（沙箱空闲时自动预热）' : '已关闭（禁用自动预热）')
                                    : (item.value === 'true' ? '已开启（自动回收孤儿沙箱）' : '已关闭（不回收孤儿沙箱）') }}
                                </span>
                              </div>
                              <p
                                v-if="item.description"
                                class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                              >{{ item.description }}</p>
                           </div>
                           <div v-else-if="item.key === 'sandbox_idle_time'">
                              <div class="flex items-center gap-2 max-w-xs">
                                <input
                                  type="number"
                                  inputmode="decimal"
                                  min="1"
                                  step="1"
                                  :value="item.value"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                                  @input="(e) => {
                                    const raw = (e.target as HTMLInputElement).value.replace(/\D/g, '')
                                    item.value = raw
                                    ;(e.target as HTMLInputElement).value = raw
                                  }"
                                  @blur="() => {
                                    const n = Number(item.value)
                                    if (!Number.isFinite(n) || item.value === '' || n < 1) {
                                      item.value = '30'
                                    }
                                  }"
                                  class="w-28 px-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary/20 focus:border-primary outline-none transition-all disabled:bg-white disabled:cursor-not-allowed"
                                  placeholder="30"
                                />
                                <span class="text-xs font-semibold text-gray-500">分钟</span>
                                <span class="text-[11px] text-gray-400">（默认 30 分钟）</span>
                              </div>
                              <p
                                v-if="item.description"
                                class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                              >{{ item.description }}</p>
                           </div>
                           <div v-else-if="['user_registration_enabled', 'embedchat_watermark_enabled', 'yovole_sso_enabled', 'knowledge_base_enabled', 'email_service_enabled', 'agentscope_inject_runtime_state', 'miniprogram_enabled', 'resource_square_show_datasets', 'knowledge_scope_gate_enabled'].includes(item.key)">
                             <div class="flex items-center">
                             <button
                               type="button"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               @click="item.value = item.value === 'true' ? 'false' : 'true'"
                               class="relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed shadow-inner"
                               :class="item.value === 'true' ? 'bg-primary' : 'bg-gray-200'"
                             >
                               <span
                                 aria-hidden="true"
                                 class="pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out"
                                 :class="item.value === 'true' ? 'translate-x-5' : 'translate-x-0'"
                               ></span>
                             </button>
                             </div>
                             <p
                               v-if="item.key === 'agentscope_inject_runtime_state' && item.description"
                               class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                             >{{ item.description }}</p>
                          </div>
                          <div v-else-if="item.key === 'email_smtp_security'">
                             <select v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed">
                               <option value="ssl">SSL/TLS（常用端口 465）</option>
                               <option value="starttls">STARTTLS（常用端口 587）</option>
                               <option value="none">不加密（仅内网中继，不安全）</option>
                             </select>
                             <p
                               v-if="item.description"
                               class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                             >{{ item.description }}</p>
                           </div>
                           <div v-else-if="item.key === 'email_smtp_port'">
                             <div class="flex items-center gap-2 max-w-xs">
                               <input
                                 type="number"
                                 min="1"
                                 max="65535"
                                 step="1"
                                 :value="item.value"
                                 :disabled="isConfigItemDisabled(String(category), item)"
                                 @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                                 @input="(e) => {
                                   const raw = (e.target as HTMLInputElement).value.replace(/\D/g, '')
                                   item.value = raw
                                   ;(e.target as HTMLInputElement).value = raw
                                 }"
                                 @blur="() => {
                                   const n = parseInt(item.value, 10)
                                   if (!item.value || !Number.isFinite(n) || n < 1 || n > 65535) {
                                     item.value = '465'
                                   }
                                 }"
                                 class="w-32 px-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary/20 focus:border-primary outline-none transition-all disabled:bg-white disabled:cursor-not-allowed"
                                 placeholder="465"
                               />
                               <span class="text-xs font-semibold text-gray-500">端口</span>
                               <span class="text-[11px] text-gray-400">（SSL 常用 465，STARTTLS 常用 587）</span>
                             </div>
                             <p
                               v-if="item.description"
                               class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                             >{{ item.description }}</p>
                           </div>
                           <div v-else-if="broadcastNumberSpec(item.key)">
                             <div class="flex flex-wrap items-center gap-2 max-w-xs">
                               <input
                                 type="number"
                                 inputmode="numeric"
                                 :min="broadcastNumberSpec(item.key)?.min"
                                 :max="broadcastNumberSpec(item.key)?.max"
                                 step="1"
                                 :value="item.value"
                                 :disabled="isConfigItemDisabled(String(category), item)"
                                 @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                                 @input="onBroadcastNumberInput(item, $event)"
                                 @blur="onBroadcastNumberBlur(item, item.key)"
                                 :placeholder="broadcastNumberSpec(item.key)?.fallback"
                                 class="w-32 px-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary/20 focus:border-primary outline-none transition-all disabled:bg-white disabled:cursor-not-allowed"
                               />
                               <span class="text-xs font-semibold text-gray-500 shrink-0">{{ broadcastNumberSpec(item.key)?.unit }}</span>
                               <span class="text-[11px] text-gray-400 shrink-0">{{ broadcastNumberSpec(item.key)?.hint }}</span>
                             </div>
                             <p
                               v-if="item.description"
                               class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                             >{{ item.description }}</p>
                           </div>
                           <div v-else-if="item.key === 'agentscope_inject_time_interval_hours'">
                             <div class="flex items-center gap-3 max-w-xs">
                               <input
                                 type="number"
                                 inputmode="decimal"
                                 min="0"
                                 max="24"
                                 step="0.1"
                                 :value="item.value"
                                 :disabled="isConfigItemDisabled(String(category), item)"
                                 @keypress="!/[0-9.]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                                 @input="(e) => {
                                   const raw = (e.target as HTMLInputElement).value.replace(/[^\d.]/g, '')
                                   const parts = raw.split('.')
                                   const normalized = parts.length <= 1 ? raw : `${parts[0]}.${parts.slice(1).join('').slice(0, 2)}`
                                   item.value = normalized
                                   ;(e.target as HTMLInputElement).value = normalized
                                 }"
                                 @blur="() => {
                                   const n = Number(item.value)
                                   if (!Number.isFinite(n) || item.value === '' || item.value === '.') {
                                     item.value = '0.5'
                                     return
                                   }
                                   item.value = String(Math.min(24, Math.max(0, n)))
                                 }"
                                 class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:opacity-70 disabled:cursor-not-allowed p-2"
                               />
                               <span class="text-sm text-gray-500 shrink-0">小时</span>
                             </div>
                             <p
                               v-if="item.description"
                               class="mt-1.5 text-[11px] text-gray-500 leading-relaxed"
                             >{{ item.description }}</p>
                          </div>
                          <div v-else-if="['agent_context_compaction_enabled', 'agent_context_llm_summary_enabled', 'sandbox_k8s_delete_pvc_on_close'].includes(item.key)">
                             <select v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed">
                                <option value="true">true (开启)</option>
                                <option value="false">false (关闭)</option>
                             </select>
                          </div>
                          <div v-else-if="item.key === 'embedchat_watermark_style'">
                             <select v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 p-2 disabled:opacity-70 disabled:cursor-not-allowed">
                                <option value="user_time">用户名 + 时间戳</option>
                                <option value="custom">自定义文字</option>
                             </select>
                          </div>
                          <div v-else-if="item.key === 'image_prompt_prefix'" class="space-y-1.5">
                            <!-- 风格前缀通常就一句话，不该套用 isLongText 的 rows=10：
                                 一屏高的大文本框里只有一行字，既浪费空间也让人以为要写很多。
                                 保留多行能力（可能想分行罗列风格词），默认两行高。 -->
                            <textarea
                              v-model="item.value"
                              :disabled="isConfigItemDisabled(String(category), item)"
                              rows="2"
                              placeholder="例如：企业级扁平插画，主色 #0172a2 / #2563eb，留白充足，画面内不要出现文字"
                              class="block w-full rounded-md border-gray-300 bg-white p-2.5 text-sm leading-relaxed shadow-sm focus:border-primary focus:ring-primary disabled:cursor-not-allowed disabled:bg-gray-100 disabled:opacity-70"
                            ></textarea>
                            <p class="text-[11px] leading-relaxed text-gray-500">
                              留空则完全按用户描述生成。这段前缀会计入每次出图的提示词，写得越长越容易盖掉用户自己的描述。
                            </p>
                          </div>
                          <div v-else-if="isLongText(item)">
                             <textarea v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" rows="10" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md font-mono text-xs bg-white disabled:bg-gray-100 p-3 disabled:opacity-70 disabled:cursor-not-allowed"></textarea>
                             <p v-if="item.key === 'third_party_user_sync_config'" class="mt-2 text-xs text-primary bg-primary/5 p-2.5 rounded-lg border border-primary/10 leading-normal select-none">
                                 <strong>提示：</strong>该配置项为只读模式。如需配置或测试同步规则，请前往 <strong>【用户管理】</strong> 页面进行设置。
                             </p>
                          </div>
                          <div v-else-if="item.key === 'agent_context_max_tokens'">
                             <input
                               type="text"
                               v-model="item.value"
                               @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                               @input="item.value = item.value.replace(/\D/g, '')"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2 font-mono"
                               placeholder="如 65536"
                             />
                             <div class="flex flex-wrap items-center gap-1.5 mt-2">
                                <span class="text-[11px] text-gray-400 select-none mr-0.5">常用预设:</span>
                                <button
                                  v-for="preset in [
                                    { label: '16k', value: '16384' },
                                    { label: '32k', value: '32768' },
                                    { label: '64k (推荐)', value: '65536' },
                                    { label: '128k', value: '131072' },
                                    { label: '256k', value: '262144' },
                                    { label: '512k', value: '524288' },
                                    { label: '1m', value: '1048576' },
                                  ]"
                                  :key="preset.value"
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @click="item.value = preset.value"
                                  class="px-2 py-0.5 text-xs rounded-md border transition-all duration-150 select-none disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value
                                    ? 'bg-primary/10 text-primary border-primary/30 font-medium shadow-xs ring-1 ring-primary/20'
                                    : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50 hover:border-gray-300 hover:text-gray-900'"
                                >
                                  {{ preset.label }}
                                </button>
                             </div>
                             <p class="mt-2 text-[11px] text-gray-500 leading-relaxed">
                                系统优先采用当前模型配置的上下文窗口；本配置仅在模型未配置有效上下文大小时作为兜底预算。
                             </p>
                          </div>
                          <div v-else-if="item.key === 'agent_max_context_messages'">
                             <input
                               type="text"
                               v-model="item.value"
                               @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                               @input="item.value = item.value.replace(/\D/g, '')"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2 font-mono"
                               placeholder="如 60"
                             />
                             <div class="flex flex-wrap items-center gap-1.5 mt-2">
                                <span class="text-[11px] text-gray-400 select-none mr-0.5">常用预设:</span>
                                <button
                                  v-for="preset in [
                                    { label: '30 条', value: '30' },
                                    { label: '60 条 (推荐)', value: '60' },
                                    { label: '100 条', value: '100' },
                                    { label: '200 条', value: '200' },
                                  ]"
                                  :key="preset.value"
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @click="item.value = preset.value"
                                  class="px-2 py-0.5 text-xs rounded-md border transition-all duration-150 select-none disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value
                                    ? 'bg-primary/10 text-primary border-primary/30 font-medium shadow-xs ring-1 ring-primary/20'
                                    : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50 hover:border-gray-300 hover:text-gray-900'"
                                >
                                  {{ preset.label }}
                                </button>
                             </div>
                          </div>
                          <div v-else-if="['knowledge_quota_max_datasets_per_user', 'knowledge_quota_max_documents_per_dataset'].includes(item.key)">
                             <input
                               type="text"
                               v-model="item.value"
                               @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()"
                               @input="item.value = item.value.replace(/\D/g, '')"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2 font-mono"
                               :placeholder="item.key === 'knowledge_quota_max_datasets_per_user' ? '如 50' : '如 2000'"
                             />
                             <div class="flex flex-wrap items-center gap-1.5 mt-2">
                                <span class="text-[11px] text-gray-400 select-none mr-0.5">常用预设:</span>
                                <button
                                  v-for="preset in (item.key === 'knowledge_quota_max_datasets_per_user'
                                    ? [
                                        { label: '20', value: '20' },
                                        { label: '50 (默认)', value: '50' },
                                        { label: '100', value: '100' },
                                        { label: '不限', value: '0' },
                                      ]
                                    : [
                                        { label: '500', value: '500' },
                                        { label: '2000 (默认)', value: '2000' },
                                        { label: '5000', value: '5000' },
                                        { label: '不限', value: '0' },
                                      ])"
                                  :key="preset.value"
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @click="item.value = preset.value"
                                  class="px-2 py-0.5 text-xs rounded-md border transition-all duration-150 select-none disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value
                                    ? 'bg-primary/10 text-primary border-primary/30 font-medium shadow-xs ring-1 ring-primary/20'
                                    : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50 hover:border-gray-300 hover:text-gray-900'"
                                >
                                  {{ preset.label }}
                                </button>
                             </div>
                             <p class="mt-1.5 text-[11px] text-gray-400 leading-relaxed">
                               填 0 表示不限。超限时用户会被拒绝并看到「现在多少 / 上限多少」，不会静默失败。
                             </p>
                          </div>
                          <div v-else-if="item.key === 'agent_context_compaction_max_chars'">
                             <input
                               type="text"
                               inputmode="numeric"
                               v-model="item.value"
                               @keydown="handleDigitsOnlyKeydown"
                               @input="handleDigitsOnlyInput(item, $event)"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2 font-mono"
                               placeholder="如 4000"
                             />
                             <div class="flex flex-wrap items-center gap-1.5 mt-2">
                                <span class="text-[11px] text-gray-400 select-none mr-0.5">常用预设:</span>
                                <button
                                  v-for="preset in [
                                    { label: '1200 字', value: '1200' },
                                    { label: '2000 字', value: '2000' },
                                    { label: '3000 字', value: '3000' },
                                    { label: '4000 字 (推荐)', value: '4000' },
                                    { label: '6000 字', value: '6000' },
                                  ]"
                                  :key="preset.value"
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @click="item.value = preset.value"
                                  class="px-2 py-0.5 text-xs rounded-md border transition-all duration-150 select-none disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value
                                    ? 'bg-primary/10 text-primary border-primary/30 font-medium shadow-xs ring-1 ring-primary/20'
                                    : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50 hover:border-gray-300 hover:text-gray-900'"
                                >
                                  {{ preset.label }}
                                </button>
                             </div>
                          </div>
                          <div v-else-if="SKILL_CATALOG_PRESETS[item.key]">
                             <input
                               type="text"
                               inputmode="numeric"
                               v-model="item.value"
                               @keydown="handleDigitsOnlyKeydown"
                               @input="handleDigitsOnlyInput(item, $event)"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2 font-mono"
                               :placeholder="skillCatalogPlaceholder(item.key)"
                             />
                             <p class="mt-1.5 text-[11px] text-gray-400 leading-relaxed">
                               只填正整数（单位：{{ skillCatalogUnitText(item.key) }}），有效范围 <span class="font-mono">{{ skillCatalogRangeText(item.key) }}</span>，留空或超出范围无法保存。
                             </p>
                             <div class="flex flex-wrap items-center gap-1.5 mt-2">
                                <span class="text-[11px] text-gray-400 select-none mr-0.5">常用档位:</span>
                                <button
                                  v-for="preset in SKILL_CATALOG_PRESETS[item.key]"
                                  :key="preset.value"
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @click="item.value = preset.value"
                                  class="px-2 py-0.5 text-xs rounded-md border transition-all duration-150 select-none disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value
                                    ? 'bg-primary/10 text-primary border-primary/30 font-medium shadow-xs ring-1 ring-primary/20'
                                    : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50 hover:border-gray-300 hover:text-gray-900'"
                                >
                                  {{ preset.label }}
                                </button>
                             </div>
                          </div>
                          <div v-else-if="TOOL_LIMIT_PRESETS[item.key]">
                             <input
                               type="text"
                               inputmode="numeric"
                               v-model="item.value"
                               @keydown="handleDigitsOnlyKeydown"
                               @input="handleDigitsOnlyInput(item, $event)"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2 font-mono"
                               :placeholder="toolLimitPlaceholder(item.key)"
                             />
                             <p class="mt-1.5 text-[11px] text-gray-400 leading-relaxed">
                               只填正整数（单位：{{ toolLimitUnitText(item.key) }}），有效范围 <span class="font-mono">{{ toolLimitRangeText(item.key) }}</span>，留空或超出范围无法保存。
                             </p>
                             <div class="flex flex-wrap items-center gap-1.5 mt-2">
                                <span class="text-[11px] text-gray-400 select-none mr-0.5">常用档位:</span>
                                <button
                                  v-for="preset in TOOL_LIMIT_PRESETS[item.key]"
                                  :key="preset.value"
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  @click="item.value = preset.value"
                                  class="px-2 py-0.5 text-xs rounded-md border transition-all duration-150 select-none disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value
                                    ? 'bg-primary/10 text-primary border-primary/30 font-medium shadow-xs ring-1 ring-primary/20'
                                    : 'bg-white text-gray-600 border-gray-200 hover:bg-gray-50 hover:border-gray-300 hover:text-gray-900'"
                                >
                                  {{ preset.label }}
                                </button>
                             </div>
                          </div>
                          <div v-else-if="item.key === 'agent_max_toolcall_timeout'" class="flex items-center gap-2 max-w-xs">
                             <button
                               type="button"
                               aria-label="减少工具调用超时时间"
                               :disabled="isConfigItemDisabled(String(category), item) || getAgentToolcallTimeoutValue(item) <= 1"
                               @click="adjustAgentToolcallTimeout(item, -1)"
                               class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                             >−</button>
                             <input
                               type="number"
                               inputmode="numeric"
                               min="1"
                               max="3600"
                               step="1"
                               :value="item.value"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               @keydown="handleAgentToolcallTimeoutKeydown"
                               @input="handleAgentToolcallTimeoutInput(item, $event)"
                               @blur="normalizeAgentToolcallTimeoutInput(item)"
                               aria-label="Agent 工具调用最大超时时间（秒）"
                               class="min-w-[5rem] rounded-md border border-gray-300 bg-white disabled:bg-gray-100 px-3 py-2 text-center font-mono text-sm text-gray-700 shadow-sm focus:border-primary focus:ring-primary disabled:cursor-not-allowed disabled:opacity-70"
                             />
                             <button
                               type="button"
                               aria-label="增加工具调用超时时间"
                               :disabled="isConfigItemDisabled(String(category), item) || getAgentToolcallTimeoutValue(item) >= 3600"
                               @click="adjustAgentToolcallTimeout(item, 1)"
                               class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                             >+</button>
                             <span class="text-xs text-gray-500">秒</span>
                          </div>
                                                    <div v-else-if="item.key === 'agent_chat_producer_hard_timeout_seconds'" class="flex items-center gap-2 max-w-xs">
                            <button
                              type="button"
                              aria-label="减少看门狗超时时间"
                              :disabled="isConfigItemDisabled(String(category), item) || getProducerHardTimeoutValue(item) <= PRODUCER_HARD_TIMEOUT_MIN"
                              @click="adjustProducerHardTimeout(item, -1)"
                              class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                            >−</button>
                            <input
                              type="number"
                              inputmode="numeric"
                              :min="PRODUCER_HARD_TIMEOUT_MIN"
                              :max="PRODUCER_HARD_TIMEOUT_MAX"
                              step="1"
                              :value="item.value"
                              :disabled="isConfigItemDisabled(String(category), item)"
                              @keydown="handleProducerHardTimeoutKeydown"
                              @input="handleProducerHardTimeoutInput(item, $event)"
                              @blur="normalizeProducerHardTimeoutInput(item)"
                              aria-label="producer 硬超时看门狗（秒），0 表示关闭"
                              class="min-w-[5rem] rounded-md border border-gray-300 bg-white disabled:bg-gray-100 px-3 py-2 text-center font-mono text-sm text-gray-700 shadow-sm focus:border-primary focus:ring-primary disabled:cursor-not-allowed disabled:opacity-70"
                            />
                            <button
                              type="button"
                              aria-label="增加看门狗超时时间"
                              :disabled="isConfigItemDisabled(String(category), item) || getProducerHardTimeoutValue(item) >= PRODUCER_HARD_TIMEOUT_MAX"
                              @click="adjustProducerHardTimeout(item, 1)"
                              class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                            >+</button>
                            <span class="text-xs text-gray-500">秒</span>
                          </div>
                          <div v-else-if="item.key === 'llm_request_read_timeout'">
                             <!-- 与 0.0-1.0、0-100% 两组共用同一套排版：数值框与滑块行等高居中对齐 -->
                             <div class="flex items-start space-x-4">
                                <div class="min-w-0 flex-1">
                                   <input
                                     type="range"
                                     :min="LLM_READ_TIMEOUT_MIN"
                                     :max="LLM_READ_TIMEOUT_MAX"
                                     :step="LLM_READ_TIMEOUT_STEP"
                                     :value="getLlmReadTimeoutValue(item)"
                                     :disabled="isConfigItemDisabled(String(category), item)"
                                     @input="handleLlmReadTimeoutInput(item, $event)"
                                     aria-label="大模型请求读取超时时间（秒）"
                                     class="w-full h-2 my-3.5 bg-gray-200 rounded-lg appearance-none cursor-pointer accent-primary disabled:opacity-50"
                                   />
                                   <div class="flex justify-between font-mono text-xs text-gray-400 mt-1">
                                      <span>{{ LLM_READ_TIMEOUT_MIN }}</span>
                                      <span class="font-sans text-gray-500">默认 {{ LLM_READ_TIMEOUT_DEFAULT }} 秒，上限 {{ LLM_READ_TIMEOUT_MAX }} 秒（再大则重试来不及执行）</span>
                                      <span>{{ LLM_READ_TIMEOUT_MAX }}</span>
                                   </div>
                                </div>
                                <div class="flex h-9 w-20 shrink-0 items-center gap-1">
                                   <input
                                     type="number"
                                     inputmode="numeric"
                                     v-model="item.value"
                                     :disabled="isConfigItemDisabled(String(category), item)"
                                     :min="LLM_READ_TIMEOUT_MIN"
                                     :max="LLM_READ_TIMEOUT_MAX"
                                     :step="LLM_READ_TIMEOUT_STEP"
                                     @blur="normalizeLlmReadTimeoutInput(item)"
                                     aria-label="大模型请求读取超时时间输入（秒）"
                                     class="block h-9 w-full rounded-md border-gray-300 bg-white text-center font-mono text-sm shadow-sm focus:border-primary focus:ring-primary disabled:bg-gray-100 disabled:opacity-70"
                                   />
                                   <span class="text-xs text-gray-500 font-medium">秒</span>
                                </div>
                             </div>
                          </div>
                          <div v-else-if="item.key === 'agent_tool_loop_global_limit'" class="flex items-center gap-2 max-w-xs">
                             <button
                               type="button"
                               aria-label="减少工具调用总次数上限"
                               :disabled="isConfigItemDisabled(String(category), item) || getAgentToolLoopGlobalLimitValue(item) <= 1"
                               @click="adjustAgentToolLoopGlobalLimit(item, -1)"
                               class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                             >−</button>
                             <input
                               type="number"
                               inputmode="numeric"
                               min="1"
                               max="3600"
                               step="1"
                               :value="item.value"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               @keydown="handleAgentToolLoopGlobalLimitKeydown"
                               @input="handleAgentToolLoopGlobalLimitInput(item, $event)"
                               @blur="normalizeAgentToolLoopGlobalLimitInput(item)"
                               aria-label="Agent 工具调用总次数上限"
                               class="min-w-[5rem] rounded-md border border-gray-300 bg-white disabled:bg-gray-100 px-3 py-2 text-center font-mono text-sm text-gray-700 shadow-sm focus:border-primary focus:ring-primary disabled:cursor-not-allowed disabled:opacity-70"
                             />
                             <button
                               type="button"
                               aria-label="增加工具调用总次数上限"
                               :disabled="isConfigItemDisabled(String(category), item) || getAgentToolLoopGlobalLimitValue(item) >= 3600"
                               @click="adjustAgentToolLoopGlobalLimit(item, 1)"
                               class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                             >+</button>
                             <span class="text-xs text-gray-500">次</span>
                          </div>
                          <div v-else-if="DELEGATION_LIMIT_RANGES[item.key]" class="flex items-center gap-2 max-w-xs">
                             <button
                               type="button"
                               :aria-label="`减少${DELEGATION_LIMIT_LABELS[item.key]}`"
                               :disabled="isConfigItemDisabled(String(category), item) || getDelegationLimitValue(item) <= getDelegationLimitMin(item)"
                               @click="adjustDelegationLimit(item, -1)"
                               class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                             >−</button>
                             <input
                               type="number"
                               inputmode="numeric"
                               :min="getDelegationLimitMin(item)"
                               :max="getDelegationLimitMax(item)"
                               step="1"
                               :value="item.value"
                               :disabled="isConfigItemDisabled(String(category), item)"
                               @keydown="handleDelegationLimitKeydown"
                               @input="handleDelegationLimitInput(item, $event)"
                               @blur="normalizeDelegationLimitInput(item)"
                               :aria-label="`${DELEGATION_LIMIT_LABELS[item.key]}（${getDelegationLimitMin(item)}-${getDelegationLimitMax(item)}）`"
                               class="min-w-[5rem] rounded-md border border-gray-300 bg-white disabled:bg-gray-100 px-3 py-2 text-center font-mono text-sm text-gray-700 shadow-sm focus:border-primary focus:ring-primary disabled:cursor-not-allowed disabled:opacity-70"
                             />
                             <button
                               type="button"
                               :aria-label="`增加${DELEGATION_LIMIT_LABELS[item.key]}`"
                               :disabled="isConfigItemDisabled(String(category), item) || getDelegationLimitValue(item) >= getDelegationLimitMax(item)"
                               @click="adjustDelegationLimit(item, 1)"
                               class="inline-flex h-9 w-9 items-center justify-center rounded-md border border-gray-300 bg-white text-lg leading-none text-gray-600 shadow-sm hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
                             >+</button>
                             <span class="text-xs text-gray-500">{{ getDelegationLimitRange(item).unit }}</span>
                             <span class="text-xs text-gray-400">范围 {{ getDelegationLimitMin(item) }}-{{ getDelegationLimitMax(item) }}</span>
                          </div>
                          <div v-else-if="['audit_log_retention_days', 'agent_max_iterations', 'agent_max_context_turns', 'data_api_timeout_seconds', 'schema_api_timeout_seconds', 'ragflow_metadata_top_k', 'knowledge_ragflow_metadata_top_k', 'chatbi_sample_top_k', 'knowledge_scope_gate_threshold', 'knowledge_scope_gate_ranked_limit'].includes(item.key)">
	                             <input type="text" v-model="item.value" @keypress="!/[0-9]/.test(($event as KeyboardEvent).key) && ($event as KeyboardEvent).preventDefault()" @input="item.value = item.value.replace(/\D/g, '')" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed p-2" />
                          </div>
                          <div v-else-if="item.key === 'sandbox_docker_base_image'" class="space-y-2.5">
                            <div class="relative">
                              <button
                                type="button"
                                @click="toggleDockerBaseImage(item)"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                aria-haspopup="listbox"
                                :aria-expanded="dockerBaseImageOpen"
                                class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-gray-100 p-2 text-left disabled:opacity-70 disabled:cursor-not-allowed"
                                title="选择内置镜像或自定义镜像地址"
                              >
                                <span class="block font-medium text-gray-700 truncate">{{ currentDockerBaseImageLabel }}</span>
                              </button>
                              <ChevronDownIcon class="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-gray-400" />
                              <div
                                v-if="dockerBaseImageOpen"
                                class="fixed inset-0 z-30"
                                @click="dockerBaseImageOpen = false"
                                @contextmenu.prevent="dockerBaseImageOpen = false"
                              ></div>
                              <div
                                v-if="dockerBaseImageOpen"
                                class="absolute left-0 top-full mt-1 w-full z-40 bg-white rounded-lg border border-gray-200 shadow-lg py-1 max-h-72 overflow-y-auto"
                                role="listbox"
                              >
                                <button
                                  v-for="preset in dockerBaseImagePresets"
                                  :key="preset.value"
                                  type="button"
                                  @click="selectDockerBaseImage(item, preset.value)"
                                  role="option"
                                  :aria-selected="item.value === preset.value && !isCustomDockerBaseImage"
                                  class="block w-full px-3 py-2 text-left text-sm transition-colors hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value && !isCustomDockerBaseImage ? 'bg-primary/5 font-medium text-primary' : 'text-gray-700'"
                                >
                                  <span class="block">{{ preset.label }}</span>
                                </button>
                                <button
                                  type="button"
                                  @click="selectDockerBaseImage(item, '_custom')"
                                  role="option"
                                  :aria-selected="isCustomDockerBaseImage"
                                  class="block w-full px-3 py-2 text-left text-sm transition-colors hover:bg-gray-50"
                                  :class="isCustomDockerBaseImage ? 'bg-primary/5 font-medium text-primary' : 'text-gray-700'"
                                >
                                  自定义镜像地址…
                                </button>
                              </div>
                            </div>

                            <div v-if="isCustomDockerBaseImage" class="pt-0.5">
                              <input
                                type="text"
                                @change="refreshDockerPrebuildStatus(true)"
                                @input="refreshDockerPrebuildStatus(true)"
                                v-model="item.value"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white p-2 font-mono disabled:opacity-70 disabled:cursor-not-allowed"
                                placeholder="如 registry.example.com/ai/python:3.11-slim"
                              />
                              <p class="mt-1 text-[11px] text-gray-500">
                                请填写可拉取的 Docker 镜像完整路径（需内置 Python 3.10+ 与 Debian/Ubuntu apt 环境）。
                              </p>
                            </div>

                            <div v-if="!isConfigItemDisabled(String(category), item)" class="mt-3 flex flex-wrap items-center gap-3">
                               <button
                                 type="button"
                                 @click="refreshDockerPrebuildStatus()"
                                 :disabled="dockerPrebuilding || dockerPrebuildChecking"
                                 class="inline-flex shrink-0 items-center justify-center py-2 px-3 border border-gray-200 rounded-md shadow-sm text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50 whitespace-nowrap"
                                 title="只查询当前 Docker 沙箱镜像是否已预构建，不会触发构建"
                               >
                                 <ArrowPathIcon :class="['h-4 w-4 mr-1.5', dockerPrebuildChecking ? 'animate-spin' : '']" />
                                 {{ dockerPrebuildChecking ? '检查中...' : '刷新状态' }}
                               </button>
                               <button
                                 type="button"
                                 @click="executeDockerPrebuild"
                                 :disabled="dockerPrebuilding || dockerPrebuildChecking"
                                 class="inline-flex shrink-0 items-center justify-center py-2 px-3 border border-primary/20 rounded-md shadow-sm text-sm font-medium text-primary-dark bg-primary/5 hover:bg-primary/10 disabled:opacity-50 whitespace-nowrap"
                                 title="按当前 sandbox_docker_base_image 预构建/复用沙箱镜像，避免首个会话等待构建"
                               >
                                 <ArrowPathIcon v-if="!dockerPrebuilding" class="h-4 w-4 mr-1.5" />
                                 <span v-else class="animate-spin h-4 w-4 mr-1.5 border-2 border-primary border-t-transparent rounded-full"></span>
                                 <template v-if="dockerPrebuilding">预构建中 {{ dockerPrebuildElapsedSeconds }}s</template>
                                 <template v-else>{{ dockerPrebuilt ? '重新预构建' : '预构建镜像' }}</template>
                               </button>
                               <span v-if="dockerPrebuildChecking" class="text-xs text-gray-500">正在检查预构建状态...</span>
                               <span v-else-if="dockerPrebuilt" class="text-xs text-green-700 bg-green-50 border border-green-100 rounded-md px-2.5 py-1">
                                 镜像已预构建
                                 <template v-if="dockerPrebuildReused">（复用了既有缓存）</template>
                               </span>
                               <span v-else class="text-xs text-amber-700 bg-amber-50 border border-amber-100 rounded-md px-2.5 py-1">
                                 镜像尚未预构建，首个 docker 沙箱会话需等待构建
                               </span>
                             </div>
                             <div
                               v-if="dockerPrebuilding || dockerPrebuildLogs.length || dockerPrebuildError"
                               class="mt-3 overflow-hidden rounded-md border border-slate-200 bg-slate-950 shadow-inner"
                             >
                               <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-700 px-3 py-2 text-xs text-slate-200">
                                 <div class="flex items-center gap-2">
                                   <span class="h-2 w-2 rounded-full" :class="dockerPrebuildError ? 'bg-red-400' : (dockerPrebuilding ? 'animate-pulse bg-amber-400' : 'bg-emerald-400')"></span>
                                   <button
                                     type="button"
                                     @click="toggleDockerPrebuildLogs"
                                     class="font-medium text-left text-slate-200 hover:text-white"
                                   >
                                     {{ dockerPrebuildLogsExpanded ? '收起构建日志' : '展开构建日志' }}
                                   </button>
                                   <span class="text-slate-400">{{ dockerPrebuildError ? '构建失败' : dockerPrebuildStageLabel }}</span>
                                   <span class="text-slate-400">{{ dockerPrebuildLogs.length }} 条日志</span>
                                 </div>
                                 <button
                                   type="button"
                                   @click="copyDockerPrebuildLogs"
                                   :disabled="!dockerPrebuildLogsText"
                                   class="rounded border border-slate-600 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                                 >
                                   {{ dockerPrebuildLogsCopied ? '已复制' : '复制构建日志' }}
                                 </button>
                               </div>
                               <pre
                                 v-if="dockerPrebuildLogsExpanded"
                                 ref="dockerPrebuildLogContainer"
                                 @scroll="handleDockerPrebuildLogScroll"
                                 class="max-h-72 overflow-y-auto whitespace-pre-wrap break-words px-3 py-2 font-mono text-[11px] leading-relaxed text-slate-200"
                               >{{ dockerPrebuildLogsText || '正在等待 Docker 构建输出…' }}</pre>
                               <div v-if="dockerPrebuildError" class="border-t border-red-900/80 bg-red-950/60 px-3 py-2 text-xs leading-relaxed text-red-200">
                                 <span class="font-semibold">失败原因：</span>{{ dockerPrebuildError }}
                               </div>
                             </div>
                             <div v-if="dockerPrebuildTag" class="mt-1.5 text-[11px] text-gray-500 leading-relaxed select-none">
                               当前预构建镜像 Tag：<code class="font-mono text-primary-dark">{{ dockerPrebuildTag }}</code>
                             </div>
                             <div v-if="dockerPrebuildMessage && !dockerPrebuilt" class="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                               <div class="font-medium">{{ dockerPrebuildMessage }}</div>
                               <a
                                 :href="dockerPrebuildHelpUrl"
                                 target="_blank"
                                 rel="noopener noreferrer"
                                 class="mt-1.5 inline-flex items-center gap-1 text-primary-dark underline hover:text-primary font-medium"
                               >
                                 查看 FAQ 离线镜像与沙箱环境排查指南 ↗
                               </a>
                             </div>
                          </div>
                          <div v-else-if="item.key === 'sandbox_k8s_image'" class="space-y-2.5">
                            <div class="relative">
                              <button
                                type="button"
                                @click="toggleK8sImage(item)"
                                :disabled="isConfigItemDisabled(String(category), item)"
                                aria-haspopup="listbox"
                                :aria-expanded="k8sImageOpen"
                                class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-gray-100 p-2 text-left disabled:opacity-70 disabled:cursor-not-allowed"
                                title="选择内置镜像或自定义镜像地址"
                              >
                                <span class="block font-medium text-gray-700 truncate">{{ currentK8sImageLabel }}</span>
                              </button>
                              <ChevronDownIcon class="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-gray-400" />
                              <div
                                v-if="k8sImageOpen"
                                class="fixed inset-0 z-30"
                                @click="k8sImageOpen = false"
                                @contextmenu.prevent="k8sImageOpen = false"
                              ></div>
                              <div
                                v-if="k8sImageOpen"
                                class="absolute left-0 top-full mt-1 w-full z-40 bg-white rounded-lg border border-gray-200 shadow-lg py-1 max-h-72 overflow-y-auto"
                                role="listbox"
                              >
                                <button
                                  v-for="preset in k8sImagePresets"
                                  :key="preset.value"
                                  type="button"
                                  @click="selectK8sImage(item, preset.value)"
                                  role="option"
                                  :aria-selected="item.value === preset.value && !isCustomK8sImage"
                                  class="block w-full px-3 py-2 text-left text-sm transition-colors hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
                                  :class="item.value === preset.value && !isCustomK8sImage ? 'bg-primary/5 font-medium text-primary' : 'text-gray-700'"
                                >
                                  <span class="block">{{ preset.label }}</span>
                                </button>
                                <button
                                  type="button"
                                  @click="selectK8sImage(item, '_custom')"
                                  role="option"
                                  :aria-selected="isCustomK8sImage"
                                  class="block w-full px-3 py-2 text-left text-sm transition-colors hover:bg-gray-50"
                                  :class="isCustomK8sImage ? 'bg-primary/5 font-medium text-primary' : 'text-gray-700'"
                                >
                                  自定义镜像地址…
                                </button>
                              </div>
                            </div>

                            <div v-if="isCustomK8sImage" class="pt-0.5">
                              <div class="flex gap-2">
                                <input
                                  type="text"
                                  v-model="item.value"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  class="shadow-sm focus:ring-primary focus:border-primary block w-full min-w-0 flex-1 sm:text-sm border-gray-300 rounded-md bg-white p-2 font-mono disabled:opacity-70 disabled:cursor-not-allowed"
                                  placeholder="如 registry.example.com/ai/python:3.11-slim"
                                />
                                <button
                                  type="button"
                                  :disabled="isConfigItemDisabled(String(category), item)"
                                  class="inline-flex shrink-0 items-center gap-1 rounded-md border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-xs font-medium text-primary-dark hover:bg-sky-100 disabled:opacity-50 whitespace-nowrap"
                                  title="沙箱镜像需先在节点构建并导入；点击查看构建/导入/查看指引"
                                  @click="showK8sImageGuide = true"
                                >
                                  如何构建镜像？
                                </button>
                              </div>
                              <p class="mt-1 text-[11px] text-gray-500">
                                请填写平台可在集群中拉取到的容器镜像完整路径（需内置 Python 3.11 与 Debian/Ubuntu 基础环境）。
                              </p>
                            </div>

                            <!-- 可选加速：K8s 沙箱网关预置镜像构建提示 -->
                            <div class="mt-2 space-y-1.5 rounded-xl border border-sky-200 bg-sky-50/70 p-3 text-[11px] leading-relaxed text-primary-dark dark:border-primary/30 dark:bg-primary-dark/40 dark:text-sky-100">
                              <div class="font-semibold text-primary-dark dark:text-sky-100">可选加速：K8s 沙箱“网关预置镜像”</div>
                              <div>沙箱每次冷启动都会初始化 AgentScope 网关环境（装 venv/依赖），较慢。可先手动构建一个预置镜像（把网关环境与常用排障工具 <span class="font-mono">tree</span>、<span class="font-mono">telnet</span>、<span class="font-mono">netstat</span> 等直接打进镜像），把本项填为该镜像后，新沙箱 Pod 冷启动会直接复用、从数十秒降到秒级。</div>
                              <div>在可访问 Docker 的构建机（k8s_deploy 目录）执行构建与导入：
                                <code class="mt-1 block rounded bg-white/70 px-1.5 py-0.5 font-mono text-primary-dark dark:bg-gray-900/60 dark:text-sky-100">./build-k8s-sandbox-image.sh --version 1.0.0</code>
                                <span class="block">脚本会自动 docker build → save → 导入节点 containerd（ctr -n k8s.io / k3s ctr）；也支持无参数交互引导或免交互默认构建 <code class="font-mono">./build-k8s-sandbox-image.sh -y</code>。</span>
                              </div>
                              <div>本项填写格式：<span class="font-mono">nanzi-sandbox-k8s:&lt;版本&gt;</span>（可选用上方预置列表或“自定义镜像地址”）。填入后请点击页面右上角<b>【保存变更 (⌘S)】</b>保存生效。未使用预置镜像时留空/保持默认 <span class="font-mono">python:3.11-slim</span> 即可。</div>
                              <div>想先确认节点已导入该镜像（含版本号核对）：<span class="font-mono">./build-k8s-sandbox-image.sh --list</span> 或 <span class="font-mono">./install.sh check-sandbox-image nanzi-sandbox-k8s:&lt;版本&gt;</span></div>
                            </div>
                          </div>
                          <div v-else>
                             <input type="text" v-model="item.value" :disabled="isConfigItemDisabled(String(category), item)" class="shadow-sm focus:ring-primary focus:border-primary block w-full sm:text-sm border-gray-300 rounded-md bg-white disabled:bg-gray-100 disabled:opacity-70 disabled:cursor-not-allowed" />
                             <div v-if="canSave && item.key === 'sandbox_e2b_timeout_seconds'" class="mt-3">
                               <button
                                 type="button"
                                 @click="testSandboxConnection('e2b')"
                                 :disabled="sandboxConnectionTesting !== null"
                                 class="inline-flex items-center justify-center py-2 px-3 border border-primary/20 rounded-md shadow-sm text-sm font-medium text-primary-dark bg-primary/5 hover:bg-primary/10 disabled:opacity-50 whitespace-nowrap"
                                 title="按当前页面填写的 E2B 配置创建一次临时沙箱并立即释放"
                               >
                                 <ArrowPathIcon v-if="sandboxConnectionTesting !== 'e2b'" class="h-4 w-4 mr-1.5" />
                                 <span v-else class="animate-spin h-4 w-4 mr-1.5 border-2 border-primary border-t-transparent rounded-full"></span>
                                 {{ sandboxConnectionTesting === 'e2b' ? '测试中...' : '测试连接' }}
                               </button>
                               <p class="mt-1.5 text-[11px] text-gray-500 leading-relaxed">
                                 使用当前填写值测试，不会保存配置；E2B 会创建临时云沙箱并消耗配额。
                               </p>
                             </div>
                             <div v-else-if="canSave && item.key === 'sandbox_ssh_remote_workdir'" class="mt-3">
                               <button
                                 type="button"
                                 @click="testSandboxConnection('ssh')"
                                 :disabled="sandboxConnectionTesting !== null"
                                 class="inline-flex items-center justify-center py-2 px-3 border border-sky-200 rounded-md shadow-sm text-sm font-medium text-primary-dark bg-sky-50 hover:bg-sky-100 disabled:opacity-50 whitespace-nowrap"
                                 title="按当前页面填写的 SSH 配置执行一次真实连接与远程工作目录检查"
                               >
                                 <ArrowPathIcon v-if="sandboxConnectionTesting !== 'ssh'" class="h-4 w-4 mr-1.5" />
                                 <span v-else class="animate-spin h-4 w-4 mr-1.5 border-2 border-primary border-t-transparent rounded-full"></span>
                                 {{ sandboxConnectionTesting === 'ssh' ? '测试中...' : '测试连接' }}
                               </button>
                               <p class="mt-1.5 text-[11px] text-gray-500 leading-relaxed">
                                 使用当前填写值测试，不会保存配置；会检查 SSH 认证和远程工作目录。
                               </p>
                             </div>
                              <div v-else-if="item.key === 'sandbox_k8s_existing_pvc'" class="mt-2 text-xs text-primary-dark bg-sky-50/70 p-3 rounded-xl border border-sky-100/80 leading-relaxed space-y-1.5">
                                <div><strong>参数作用与是否必填：</strong>可选参数（<strong>建议留空</strong>）。用于决定沙箱 Pod 的 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">/workspace</code> 是「共享平台数据卷中的用户工作区（与 Docker 沙箱一致）」还是「每个工作区独立的全新临时卷（强隔离）」。<strong>留空即可满足绝大多数场景，无需手工填写卷名。</strong></div>
                                <div><strong>留空（默认处理）：</strong>走<strong>自动探测共享模式</strong>。平台自动读取自身 Pod 的存储配置，探测出自身数据目录（<code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">/app/data</code>）背后的 PVC 并共享之，因此兼容自定义 PVC 名的部署；若探测失败（平台未运行在 Kubernetes 中、数据目录不是 PVC 等），则安全回退为独立临时卷，并在日志与「校验 K8s 集群与 RBAC 权限」结果中给出提醒。</div>
                                <div><strong>想强制独立临时卷（强隔离）：</strong>填写 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">none</code>（也支持 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">disabled</code> / <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">off</code> / <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">false</code> / <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">-</code>）。平台为每个工作区动态申请独立 PVC（按下方 storage_size 大小），会话结束且超时后随 Pod 自动删除，用户/会话间数据物理隔离——此模式下沙箱内看不到用户工作区（属有意选择，平台不再告警）。</div>
                                <div><strong>要显式指定某个共享 PVC 时：</strong>填写当前命名空间中<strong>已存在的 PVC 资源名称</strong>（例如 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">nanzi-ai-agent-data</code>（平台主 PVC）或 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">my-shared-pvc</code>，纯名称，不带路径）。PVC 为命名空间级资源，沙箱命名空间必须与平台同命名空间才能引用该 PVC，否则沙箱 Pod 会因找不到 PVC 而长期 Pending。</div>
                                <div><strong>最终映射路径：</strong>共享模式下挂载至沙箱容器内部的 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">/workspace</code>。底层通过 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">subPath: agent_workspaces/{user_key}</code> 挂载该用户<strong>完整工作区</strong>（与 Docker 沙箱一致，可读写其 sessions/docs 等全部内容），且无法访问整卷根目录或其他用户数据；若平台挂载了公共文档，则自动只读挂载至 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">/workspace/public/docs</code>。</div>
                              </div>
                              <div v-else-if="item.key === 'sandbox_k8s_storage_class'" class="mt-2 text-xs text-primary-dark bg-sky-50/70 p-3 rounded-xl border border-sky-100/80 leading-relaxed space-y-1.5">
                                <div><strong>参数作用与生效前提：</strong>可选参数（<strong>默认留空</strong>）。<strong>仅在沙箱回退为动态独立卷模式时生效</strong>（即上方 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">sandbox_k8s_existing_pvc</code> 填了 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">none</code>，或留空但平台数据卷自动探测失败）；若已共享平台/已有 PVC，则此配置项自动被忽略。</div>
                                <div><strong>留空（默认处理）：</strong>创建 PVC 时不指定 StorageClass，Kubernetes 会自动使用集群管理员标记为 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">(default)</code> 的默认存储类进行自动分配。</div>
                                <div><strong>填写的格式：</strong>填写集群支持的存储类标识名称（可通过运维终端命令 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">kubectl get sc</code> 查询，例如 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">local-path</code>、<code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">nfs-client</code> 或云厂商提供的 <code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">gp3</code>、<code class="font-mono text-primary-dark bg-white/80 px-1 py-0.5 rounded border border-sky-200">alicloud-disk-topology</code>）。</div>
                              </div>
                          </div>
                          </div>
                          <!-- 内联撤销槽位：固定宽度，修改前后行高完全不变、零跳动（通栏策略卡撤销按钮在标题行，不占此处宽度） -->
                          <div v-if="item.key !== 'sandbox_policy'" class="w-7 shrink-0 pt-0.5">
                            <button
                              v-if="isConfigItemModified(item.key) && canSave"
                              type="button"
                              @click="resetSingleConfigItem(item.key)"
                              class="flex h-7 w-7 items-center justify-center rounded-md border border-amber-200 bg-amber-50/80 text-amber-600 transition-colors hover:bg-amber-100 cursor-pointer"
                              title="恢复此参数为原值"
                            >
                              <ArrowPathIcon class="h-3.5 w-3.5" />
                            </button>
                          </div>
                       </div>
                       <!-- 说明面板跨整行：提示词缓存、压缩策略这类长文在 1/3 宽的列里读不动 -->
                       <div
                          v-if="expandedConfigKeys.has(item.key) && configHelpTextOf(item)"
                          class="-mt-1 max-h-72 overflow-y-auto whitespace-pre-line rounded-lg border border-gray-100 bg-gray-50/80 px-3.5 py-2.5 text-[11.5px] leading-relaxed text-gray-600 custom-scrollbar"
                          :class="item.key === 'sandbox_policy' ? '' : 'md:col-span-3 xl:col-span-2'"
                       >{{ configHelpTextOf(item) }}</div>
                   </div>
                    </template>
                    <!-- 分区里「部分项被门控」时补一句：单项依赖（SSH 密码/私钥、水印样式）不该凭空消失 -->
                    <div
                      v-if="cfgSection.items.length && cfgSection.hiddenItems.length"
                      class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg bg-gray-50/80 px-3 py-1.5 text-[11.5px] text-gray-500"
                    >
                      <span class="shrink-0">⏸</span>
                      <span>
                        {{ configGateReasonOf(cfgSection) }}：
                        <b class="font-medium text-gray-600">{{ cfgSection.hiddenItems.map(h => configTitleOf(h)).join('、') }}</b>
                        当前不生效（已填的值会保留，不会被清空）
                      </span>
                      <button
                        v-if="canSave && cfgSection.gateWanted"
                        type="button"
                        class="shrink-0 font-medium transition-colors"
                        :class="configGateBlockedReason(cfgSection.gateKey, cfgSection.gateWanted)
                          ? 'cursor-not-allowed text-gray-300'
                          : 'text-primary hover:text-primary-dark'"
                        :disabled="!!configGateBlockedReason(cfgSection.gateKey, cfgSection.gateWanted)"
                        :title="configGateBlockedReason(cfgSection.gateKey, cfgSection.gateWanted) || ''"
                        @click="enableConfigGate(cfgSection)"
                      >切到可用状态</button>
                    </div>
                    </div>

                    <!-- 测试：走和工具完全相同的请求路径，真跑一次但不落库。
                         两个 tab 与上方「生图 / 改图」两张卡一一对应——两个结果同时闪出来
                         时用户分不清哪张对应哪次点击。 -->
                    <div
                      v-if="category === 'image' && imageGroupEnabled"
                      class="mt-2 rounded-xl border border-gray-200 bg-slate-50/60 p-4"
                    >
                      <div class="mb-2 flex flex-wrap items-baseline gap-x-2 gap-y-1">
                        <span class="text-sm font-semibold text-gray-900">测试</span>
                        <span class="text-[11px] text-gray-500">用当前填写的配置真实调一次，<strong class="text-gray-700">不落库、不计入统计</strong></span>
                        <!-- 只读账号：按钮是禁用的，但不说原因等于让人反复点。 -->
                        <span v-if="!canSave" class="text-[11px] text-amber-700">
                          当前账号没有「保存配置」权限（element:system:config_save），无法发起真实调用
                        </span>
                      </div>

                      <div class="flex gap-1 border-b border-gray-200">
                        <button
                          type="button"
                          class="inline-flex items-center gap-1.5 rounded-t-lg border border-b-0 px-3 py-1.5 text-xs font-medium transition-colors"
                          :class="imageTestTab === 'gen' ? 'border-gray-200 bg-white text-gray-900' : 'border-transparent text-gray-500 hover:text-gray-700'"
                          @click="imageTestTab = 'gen'"
                        >
                          测试生成
                          <span class="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium leading-none text-primary">生图</span>
                        </button>
                        <button
                          type="button"
                          class="inline-flex items-center gap-1.5 rounded-t-lg border border-b-0 px-3 py-1.5 text-xs font-medium transition-colors"
                          :class="imageTestTab === 'edit' ? 'border-gray-200 bg-white text-gray-900' : 'border-transparent text-gray-500 hover:text-gray-700'"
                          @click="imageTestTab = 'edit'"
                        >
                          测试改图
                          <span class="rounded bg-teal-50 px-1.5 py-0.5 text-[10px] font-medium leading-none text-teal-700">改图</span>
                        </button>
                      </div>

                      <!-- 生图测试：用 image_api_format + image_model -->
                      <div v-show="imageTestTab === 'gen'" class="pt-3">
                        <div class="flex flex-wrap items-center gap-2">
                          <input
                            v-model="imageTestPrompt"
                            type="text"
                            :disabled="imageTestLoading"
                            placeholder="描述想生成的画面，例如：一只戴圆框眼镜、正在敲键盘的橘猫"
                            class="min-w-[12rem] flex-1 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-800 placeholder-gray-400 focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary disabled:bg-gray-50 disabled:opacity-70"
                            @keydown.enter="onImageTestEnter"
                          />
                          <button
                            type="button"
                            :disabled="imageTestLoading || !canSave"
                            class="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-50"
                            @click="runImageTest"
                          >
                            <span v-if="imageTestLoading" class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/60 border-t-transparent"></span>
                            <svg v-else xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="h-3.5 w-3.5">
                              <path d="M11.3 1.05a.75.75 0 01.55.9l-1.2 4.8h4.1a.75.75 0 01.58 1.22l-7.2 8.9a.75.75 0 01-1.33-.62l1.2-4.8h-4.1a.75.75 0 01-.58-1.22l7.2-8.9a.75.75 0 01.78-.28z" />
                            </svg>
                            {{ imageTestLoading ? '生成中…' : '生成' }}
                          </button>
                        </div>
                        <p class="mt-2 text-[11px] leading-relaxed text-gray-500">
                          用「生图」那张卡的协议与模型真实调一次；结果里写明实际生效的协议。切换协议不用先保存。
                        </p>

                        <p v-if="imageTestError" class="mt-2 break-all rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-2 text-[11px] leading-relaxed text-rose-700">
                          {{ imageTestError }}
                        </p>

                        <div v-if="imageTestResult" class="mt-3 flex flex-wrap items-start gap-3">
                          <img
                            :src="imageTestResult.image"
                            :alt="imageTestPrompt"
                            class="max-h-52 w-auto rounded-lg border border-gray-200 bg-white object-contain shadow-sm"
                          />
                          <div class="min-w-[9rem] space-y-1 text-[11px] text-gray-600">
                            <div>尺寸：<span class="font-mono text-gray-800">{{ imageTestResult.width || '?' }}×{{ imageTestResult.height || '?' }}</span><span class="ml-1 text-gray-400">（请求 {{ imageTestResult.size }}）</span></div>
                            <div>耗时：<span class="font-mono text-gray-800">{{ (imageTestResult.elapsed_ms / 1000).toFixed(1) }}s</span>　大小：<span class="font-mono text-gray-800">{{ formatBytes(imageTestResult.bytes) }}</span></div>
                            <div class="break-all">模型：<span class="font-mono text-gray-800">{{ imageTestResult.model }}</span></div>
                            <!-- 协议决定出图体积与画质，也是排查「这次出来的图和上次不一样」时第一个该看的字段 -->
                            <div v-if="imageTestResult.api_format" class="break-all">协议：<span class="font-mono text-gray-800">{{ imageFormatLabel(imageTestResult.api_format) }}</span></div>
                            <p class="pt-1 text-[10px] leading-relaxed text-emerald-700">测试通过。这张图只用于预览，未保存为产物。</p>
                          </div>
                        </div>
                      </div>

                      <!-- 改图测试：用 image_api_format_edit + image_model_edit -->
                      <div v-show="imageTestTab === 'edit'" class="pt-3">
                        <div class="flex flex-wrap items-center gap-2">
                          <div class="flex min-w-[12rem] flex-1 items-center gap-2 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-500">
                            <span class="shrink-0 rounded border border-gray-200 bg-gray-50 px-1.5 py-0.5 text-[10px]">内置样图 256×256</span>
                            <span class="truncate">把背景换成浅蓝色，主体保持不变</span>
                          </div>
                          <button
                            type="button"
                            :disabled="imageEditTestLoading || !canSave"
                            title="用内置样图验证这套改图配置能不能真的改图"
                            class="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-50"
                            @click="runImageEditTest"
                          >
                            <span v-if="imageEditTestLoading" class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/60 border-t-transparent"></span>
                            <svg v-else xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="h-3.5 w-3.5">
                              <path d="M13.5 3a.75.75 0 01.75.75V6h2.25a.75.75 0 010 1.5H14.25v2.25a.75.75 0 01-1.5 0V7.5H10.5a.75.75 0 010-1.5h2.25V3.75A.75.75 0 0113.5 3zM2 12a.75.75 0 01.75-.75h6.5a.75.75 0 010 1.5h-6.5A.75.75 0 012 12z" />
                            </svg>
                            {{ imageEditTestLoading ? '测试中…' : '测试改图' }}
                          </button>
                        </div>
                        <p class="mt-2 text-[11px] leading-relaxed text-gray-500">
                          用「改图」那张卡的协议与模型跑内置样图：样图与指令固定，方便横向比较模型。
                          改图模型留空时跟随生图模型；只支持文生图的模型会在这里失败。
                        </p>

                        <p v-if="imageEditTestError" class="mt-2 break-all rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-2 text-[11px] leading-relaxed text-rose-700">
                          {{ imageEditTestError }}
                        </p>
                        <div v-if="imageEditTestResult" class="mt-3 flex flex-wrap items-start gap-3 rounded-lg border border-emerald-200 bg-emerald-50/50 p-2.5">
                          <img
                            :src="imageEditTestResult.image"
                            alt="改图测试结果"
                            class="max-h-40 w-auto rounded-lg border border-emerald-200 bg-white object-contain shadow-sm"
                          />
                          <div class="min-w-[9rem] space-y-1 text-[11px] text-gray-600">
                            <div class="text-[12px] font-semibold text-emerald-700">✓ 这个模型可以改图</div>
                            <div>输出：<span class="font-mono text-gray-800">{{ imageEditTestResult.width || '?' }}×{{ imageEditTestResult.height || '?' }}</span></div>
                            <div>耗时：<span class="font-mono text-gray-800">{{ (imageEditTestResult.elapsed_ms / 1000).toFixed(1) }}s</span>　大小：<span class="font-mono text-gray-800">{{ formatBytes(imageEditTestResult.bytes) }}</span></div>
                            <div class="break-all">
                              模型：<span class="font-mono text-gray-800">{{ imageEditTestResult.model }}</span>
                              <span
                                v-if="imageEditTestResult.model_source === 'custom'"
                                class="ml-1 rounded bg-teal-50 px-1.5 py-0.5 text-[10px] font-medium text-teal-700"
                              >改图指定</span>
                              <span v-else class="ml-1 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-medium text-gray-600">跟随生图</span>
                            </div>
                            <!-- 三档改图协议都可能命中，这里显示的是这次真跑的那一档 -->
                            <div v-if="imageEditTestResult.api_format" class="break-all">协议：<span class="font-mono text-gray-800">{{ imageFormatLabel(imageEditTestResult.api_format) }}</span></div>
                            <p class="pt-1 text-[10px] leading-relaxed text-gray-500">
                              指令：{{ imageEditTestResult.instruction }}<br>
                              现在可以到智能体配置里勾选 <code class="font-mono">edit_image</code> 了。
                            </p>
                          </div>
                        </div>
                      </div>
                    </div>
                </div>
             </div>
            </div><!-- /当前组内容 -->
          </div>
       </div>

       <!-- 底部浮动吸底保存提示条 (Sticky Save Bar) -->
       <teleport to="body">
         <transition
           enter-active-class="transition-all duration-300 ease-out"
           enter-from-class="transform translate-y-16 opacity-0 scale-95"
           enter-to-class="transform translate-y-0 opacity-100 scale-100"
           leave-active-class="transition-all duration-200 ease-in"
           leave-from-class="transform translate-y-0 opacity-100 scale-100"
           leave-to-class="transform translate-y-16 opacity-0 scale-95"
         >
           <div
             v-if="activeTab === 'configs' && hasUnsavedConfigChanges && canSave"
             class="fixed bottom-4 sm:bottom-6 left-1/2 z-[70] flex w-[calc(100vw-24px)] max-w-xl sm:w-auto sm:max-w-none -translate-x-1/2 items-center justify-between gap-2.5 sm:gap-4 rounded-xl border border-slate-700/80 bg-slate-900 px-3.5 sm:px-4 py-2.5 text-white shadow-xl mb-[env(safe-area-inset-bottom)] sm:mb-0"
           >
             <div class="flex min-w-0 items-center gap-2">
               <span class="h-2 w-2 shrink-0 rounded-full bg-amber-400"></span>
               <div class="text-xs font-medium text-slate-100 flex items-center gap-1.5 flex-wrap">
                 <span class="whitespace-nowrap">有 <strong class="text-amber-300 font-semibold tabular-nums">{{ unsavedConfigCount }}</strong> 项未保存<span class="hidden sm:inline">修改</span></span>
                 <div class="hidden md:flex items-center gap-1 max-w-xs overflow-hidden text-ellipsis whitespace-nowrap">
                   <span
                     v-for="cfg in changedConfigsList.slice(0, 2)"
                     :key="cfg.key"
                     class="inline-block font-mono text-[10px] bg-white/10 text-slate-200 rounded px-1.5 py-0.5 truncate max-w-[120px]"
                     :title="cfg.key"
                   >{{ cfg.key }}</span>
                   <span v-if="changedConfigsList.length > 2" class="text-[10px] text-slate-400 font-mono">
                     +{{ changedConfigsList.length - 2 }}
                   </span>
                 </div>
               </div>
             </div>

             <div class="flex shrink-0 items-center gap-1.5 sm:gap-2 border-l border-white/15 pl-2.5 sm:pl-4">
               <button
                 type="button"
                 class="whitespace-nowrap rounded-lg bg-white/10 px-2.5 sm:px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/20 hover:text-white transition-colors cursor-pointer"
                 @click="openConfigReview"
               >
                 审阅改动
               </button>
               <button
                 type="button"
                 class="whitespace-nowrap rounded-lg bg-white/10 px-2.5 sm:px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/20 hover:text-white transition-colors cursor-pointer"
                 @click="resetUnsavedConfigs"
               >
                 <span class="sm:hidden">放弃</span><span class="hidden sm:inline">放弃修改</span>
               </button>
               <button
                 type="button"
                 :disabled="saving"
                 class="inline-flex whitespace-nowrap items-center gap-1.5 rounded-lg bg-primary px-3 sm:px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-primary-dark transition-colors disabled:opacity-50 cursor-pointer"
                 @click="saveConfigs"
               >
                 <svg v-if="saving" class="h-3.5 w-3.5 animate-spin" fill="none" viewBox="0 0 24 24">
                   <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                   <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                 </svg>
                 <span class="sm:hidden">{{ saving ? '保存中...' : '保存变更' }}</span>
                 <span class="hidden sm:inline">{{ saving ? '保存中...' : '保存变更 (⌘S)' }}</span>
               </button>
             </div>
           </div>
         </transition>
       </teleport>
    </div>

    <RagFlowResourceSelector
        v-model="showRagSelector"
        type="dataset"
        :initial-selected="workingConfigItem?.value ? workingConfigItem.value.split(',').filter(Boolean) : []"
        :override-url="datasetSelectorUrl"
        :override-key="datasetSelectorKey"
        :include-missing="false"
        exclude-private
        @select="handleDatasetSelect"
    />

    <ConfigChangesDrawer
      :open="reviewDrawerOpen"
      :groups="configReviewGroups"
      :saving="saving"
      @close="reviewDrawerOpen = false"
      @save="saveConfigsFromReview"
      @revert="revertConfigFromReview"
      @locate="locateConfigKey"
    />

    <ContextManagementGuideModal
      :open="contextGuideModalOpen"
      :config-values="contextGuideValues"
      :original-values="contextGuideOriginalValues"
      :loaded-keys="contextGuideLoadedKeys"
      @close="contextGuideModalOpen = false"
      @locate="handleLocateContextGuideKey"
    />

    <ConfigCommandPalette
      :open="cmdPaletteOpen"
      :items="commandPaletteItems"
      @close="cmdPaletteOpen = false"
      @select="handleCommandPaletteSelect"
    />

    <RedisKeyCleanupModal
      :show="showRedisCleanupModal"
      @close="showRedisCleanupModal = false"
      @deleted="handleRedisKeysDeleted"
    />

    <ConfirmModal
      v-if="showRebuildConfirm"
      title="重构本地向量索引与数据？"
      message="此操作将删除本地 Redis 中的元数据和经验案例的向量索引定义并清理其已存向量，随后重新创建索引并触发全量数据的重新向量化后台同步。如果变更了 Embedding 模型或维度，必须执行此操作。确定执行吗？"
      confirm-text="确认重构"
      cancel-text="取消"
      type="danger"
      @confirm="executeRebuildVectors"
      @cancel="showRebuildConfirm = false"
    />

    <!-- 本地向量重构实时进度（元数据 + 经验案例） -->
    <TaskProgressDrawer
      :open="rebuildTaskOpen"
      title="本地向量重构"
      subtitle="本次重构包含元数据与经验案例：删除并重建向量索引定义、清理已存向量，随后触发全量数据重新向量化。"
      :stream-url="rebuildTaskStreamUrl"
      @close="rebuildTaskOpen = false"
      @finished="handleRebuildTaskFinished"
    />

    <!-- K8s 沙箱镜像：构建 / 导入 / 查看指引 Modal -->
    <div v-if="showK8sImageGuide" class="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm animate-fade-in" @click.self="showK8sImageGuide = false">
      <div class="bg-white dark:bg-gray-800 rounded-2xl shadow-2xl max-w-2xl w-full overflow-hidden border border-gray-100 dark:border-gray-700 flex flex-col text-[13px]">
        <div class="px-5 py-3.5 border-b border-gray-100 dark:border-gray-700 flex justify-between items-center bg-sky-50/50 dark:bg-primary-dark/30">
          <div>
            <h3 class="text-base font-bold text-gray-900 dark:text-gray-100">如何构建与导入 K8s 沙箱镜像</h3>
            <p class="text-[11px] text-gray-500 dark:text-gray-400 mt-0.5">平台（Pod 内）无法直接读取节点镜像列表，请按以下指引在<b>节点/构建机</b>完成构建与导入</p>
          </div>
          <button type="button" class="rounded-lg p-1.5 text-gray-400 hover:bg-gray-200/60 hover:text-gray-600 dark:hover:bg-gray-700" aria-label="关闭" @click="showK8sImageGuide = false">
            ✕
          </button>
        </div>

        <div class="flex-1 overflow-y-auto px-5 py-4 space-y-4 custom-scrollbar">
          <!-- Tab 切换：标准 containerd / K3s -->
          <div class="inline-flex rounded-lg border border-gray-200 dark:border-gray-600 p-0.5 bg-gray-50 dark:bg-gray-900/40">
            <button
              type="button"
              class="px-3 py-1 rounded-md text-xs font-medium transition-colors"
              :class="k8sImageGuideTab === 'standard' ? 'bg-white dark:bg-gray-700 text-primary-dark dark:text-sky-200 shadow-sm' : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'"
              @click="k8sImageGuideTab = 'standard'"
            >
              标准 containerd
            </button>
            <button
              type="button"
              class="px-3 py-1 rounded-md text-xs font-medium transition-colors"
              :class="k8sImageGuideTab === 'k3s' ? 'bg-white dark:bg-gray-700 text-primary-dark dark:text-sky-200 shadow-sm' : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'"
              @click="k8sImageGuideTab = 'k3s'"
            >
              K3s（自带 containerd）
            </button>
          </div>

          <!-- 当前 Tab 的查看 / 导入命令 -->
          <div v-if="k8sImageGuideTab === 'standard'" class="space-y-2">
            <div>
              <div class="font-medium text-gray-700 dark:text-gray-200 mb-1">① 查看节点（普通 containerd）是否已有该镜像及版本：</div>
              <code class="block rounded-lg bg-gray-900 text-emerald-300 px-3 py-2 text-xs font-mono select-all">ctr -n k8s.io images ls | grep nanzi-sandbox-k8s</code>
            </div>
            <div>
              <div class="font-medium text-gray-700 dark:text-gray-200 mb-1">② 导入镜像：</div>
              <code class="block rounded-lg bg-gray-900 text-emerald-300 px-3 py-2 text-xs font-mono select-all">ctr -n k8s.io images import nanzi-sandbox-k8s_1.0.0.tar</code>
            </div>
          </div>
          <div v-else class="space-y-2">
            <div>
              <div class="font-medium text-gray-700 dark:text-gray-200 mb-1">① 查看节点（K3s 自带 containerd）是否已有该镜像及版本：</div>
              <code class="block rounded-lg bg-gray-900 text-emerald-300 px-3 py-2 text-xs font-mono select-all">k3s ctr images ls | grep nanzi-sandbox-k8s</code>
            </div>
            <div>
              <div class="font-medium text-gray-700 dark:text-gray-200 mb-1">② 导入镜像：</div>
              <code class="block rounded-lg bg-gray-900 text-emerald-300 px-3 py-2 text-xs font-mono select-all">k3s ctr images import nanzi-sandbox-k8s_1.0.0.tar</code>
            </div>
            <p class="text-[11px] text-amber-600 dark:text-amber-400">K3s 自带一套 containerd；若机器上另有系统 containerd，普通 <code class="font-mono">ctr -n k8s.io</code> 导入不会进入 K3s 运行时，必须用 <code class="font-mono">k3s ctr</code>。</p>
          </div>
          <p class="text-[11px] text-gray-500 dark:text-gray-400 -mt-1">看到形如 <code class="font-mono">docker.io/library/nanzi-sandbox-k8s:1.0.0</code> 即已就绪——请<b>仔细核对版本号（如 1.0.0）与下方配置填写一致</b>，Tag 对不上会导致 Pod 拉取不到。</p>

          <div class="border-t border-gray-100 dark:border-gray-700 pt-3 space-y-2">
            <div class="font-medium text-gray-700 dark:text-gray-200">③ 构建网关预置镜像（在可访问 Docker 的构建机，k8s_deploy 目录）：</div>
            <code class="block rounded-lg bg-gray-900 text-emerald-300 px-3 py-2 text-xs font-mono select-all">cd k8s_deploy &amp;&amp; ./build-k8s-sandbox-image.sh --version 1.0.0</code>
            <p class="text-[11px] text-gray-500 dark:text-gray-400">预置网关与常用排障工具（tree、telnet、netstat 等）；免交互默认构建可加 <code class="font-mono">-y</code>，仅预览可加 <code class="font-mono">--dry-run</code>。</p>
          </div>

          <div class="border-t border-gray-100 dark:border-gray-700 pt-3 space-y-2">
            <div class="font-medium text-gray-700 dark:text-gray-200">④ 一键导入 / 复核（也可用目录工具自动识别运行时）：</div>
            <code class="block rounded-lg bg-gray-900 text-emerald-300 px-3 py-2 text-xs font-mono select-all">./install.sh import nanzi-sandbox-k8s_1.0.0.tar</code>
            <code class="block rounded-lg bg-gray-900 text-emerald-300 px-3 py-2 text-xs font-mono select-all">./install.sh check-sandbox-image nanzi-sandbox-k8s:1.0.0</code>
          </div>

          <div class="border-t border-gray-100 dark:border-gray-700 pt-3">
            <div class="font-medium text-gray-700 dark:text-gray-200">⑤ 填回本配置并保存：</div>
            <p class="text-[11px] text-gray-500 dark:text-gray-400 mt-1">把本项填为 <code class="font-mono">nanzi-sandbox-k8s:1.0.0</code>（或 registry 完整路径），并点击页面右上角<b>【保存变更 (⌘S)】</b>保存生效。新建/重启沙箱 Pod 即可秒级启动。</p>
          </div>
        </div>

        <div class="px-5 py-3 border-t border-gray-100 dark:border-gray-700 flex justify-end bg-gray-50/50 dark:bg-gray-900/30">
          <button
            type="button"
            class="rounded-lg bg-primary px-4 py-1.5 text-sm font-medium text-white hover:bg-primary-hover"
            @click="showK8sImageGuide = false"
          >
            我知道了
          </button>
        </div>
      </div>
    </div>

    <!-- LLM Model Name Explanation Modal -->
    <div v-if="showModelExplanation" class="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm animate-fade-in" @click.self="showModelExplanation = false">
      <div class="bg-white rounded-2xl shadow-2xl max-w-lg w-full overflow-hidden scale-100 transition-all duration-200 border border-gray-100 flex flex-col">
        <!-- Header -->
        <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
          <div class="flex items-center space-x-2.5">
            <div class="p-2 bg-primary/5 rounded-xl text-primary">
              <SparklesIcon class="w-5 h-5" />
            </div>
            <div>
              <h3 class="text-base font-bold text-gray-900">默认大模型参数影响场景</h3>
              <p class="text-xs text-gray-400 mt-0.5">参数名：llm_model_name</p>
            </div>
          </div>
          <button @click="showModelExplanation = false" class="text-gray-400 hover:text-gray-600 focus:outline-none transition-colors">
            <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <!-- Content -->
        <div class="p-6 space-y-4 text-sm text-gray-600 max-h-[400px] overflow-y-auto custom-scrollbar">
          <p class="text-gray-500 leading-relaxed">
            该参数配置了整个平台默认使用的大语言模型名称（例如 <code class="bg-gray-100 text-gray-800 px-1.5 py-0.5 rounded font-mono text-xs">deepseek-chat</code>）。它作为系统的基础底座模型，将主要影响以下核心业务场景：
          </p>
          
          <div class="space-y-3.5">
            <!-- Scenario 1 -->
            <div class="flex gap-3 p-3 rounded-xl bg-gray-50 hover:bg-gray-100/60 transition-colors">
              <div class="flex-shrink-0 flex items-center justify-center w-7 h-7 rounded-lg bg-primary/10 text-primary-dark font-bold text-xs">1</div>
              <div class="space-y-1">
                <h4 class="font-bold text-gray-900">智能意图路由与分发决策 (Intent Routing)</h4>
                <p class="text-xs text-gray-500 leading-relaxed">
                  在多智能体混合对话模式下，系统通过此模型对用户提问进行<strong>指代消解、上下文理解和意图识别</strong>，最终决定将任务分发给哪个特定的专家智能体（如 ChatBI、知识库、Jira 等）。
                </p>
              </div>
            </div>

            <!-- Scenario 2 -->
            <div class="flex gap-3 p-3 rounded-xl bg-gray-50 hover:bg-gray-100/60 transition-colors">
              <div class="flex-shrink-0 flex items-center justify-center w-7 h-7 rounded-lg bg-emerald-100 text-emerald-700 font-bold text-xs">2</div>
              <div class="space-y-1">
                <h4 class="font-bold text-gray-900">智能体兜底执行模型 (Fallback Execution)</h4>
                <p class="text-xs text-gray-500 leading-relaxed">
                  当用户调用<strong>未明确配置大模型</strong>的智能体（如使用默认模型设置），或者在执行某步 ReAct 逻辑链且模型参数为空时，系统将使用该参数配置的默认模型作为兜底进行回复生成。
                </p>
              </div>
            </div>

            <!-- Scenario 3 -->
            <div class="flex gap-3 p-3 rounded-xl bg-gray-50 hover:bg-gray-100/60 transition-colors">
              <div class="flex-shrink-0 flex items-center justify-center w-7 h-7 rounded-lg bg-amber-100 text-amber-700 font-bold text-xs">3</div>
              <div class="space-y-1">
                <h4 class="font-bold text-gray-900">系统内置辅助推理流 (System Internal Tasks)</h4>
                <p class="text-xs text-gray-500 leading-relaxed">
                  影响系统后台运行的一些自动化 AI 任务，包括但不限于：<strong>聊天会话每日摘要生成、分析推理过程（thought process）的二次修剪提取、AI 辅助生成元数据描述和标签</strong>等。
                </p>
              </div>
            </div>
            
            <!-- Scenario 4 -->
            <div class="flex gap-3 p-3 rounded-xl bg-gray-50 hover:bg-gray-100/60 transition-colors">
              <div class="flex-shrink-0 flex items-center justify-center w-7 h-7 rounded-lg bg-primary/10 text-primary-dark font-bold text-xs">4</div>
              <div class="space-y-1">
                <h4 class="font-bold text-gray-900">轻量级文本清洗与 RAG 决策 (Text Clean & RAG)</h4>
                <p class="text-xs text-gray-500 leading-relaxed">
                  在进行知识库关联检索、经验样本 Few-Shot 前置数据清洗以及查询结果数据过滤时，提供对文本片段的结构化分析与评判决策。
                </p>
              </div>
            </div>
          </div>
        </div>
        <!-- Footer -->
        <div class="bg-gray-50 px-6 py-4 flex justify-end border-t border-gray-100">
          <button 
            @click="showModelExplanation = false" 
            type="button" 
            class="px-5 py-2 rounded-xl text-sm font-bold text-white bg-primary hover:bg-primary-dark transition-all duration-200 active:scale-95 shadow-sm focus:outline-none"
          >
            我知道了
          </button>
        </div>
      </div>
    </div>

    <!-- Metadata Provider Explanation Modal -->
    <div v-if="showMetadataExplanation" class="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm animate-fade-in" @click.self="showMetadataExplanation = false">
      <div class="bg-white rounded-2xl shadow-2xl max-w-xl w-full overflow-hidden scale-100 transition-all duration-200 border border-gray-100 flex flex-col">
        <!-- Header -->
        <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
          <div class="flex items-center space-x-2.5">
            <div class="p-2 bg-primary/5 rounded-xl text-primary">
              <CircleStackIcon class="w-5 h-5" />
            </div>
            <div>
              <h3 class="text-base font-bold text-gray-900">元数据提供方参数说明</h3>
              <p class="text-xs text-gray-400 mt-0.5">参数名：metadata_provider</p>
            </div>
          </div>
          <button @click="showMetadataExplanation = false" class="text-gray-400 hover:text-gray-600 focus:outline-none transition-colors">
            <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <!-- Content -->
        <div class="p-6 space-y-4 text-sm text-gray-600 max-h-[500px] overflow-y-auto custom-scrollbar">
          <p class="text-gray-500 leading-relaxed">
            该参数决定了系统在“元数据检索（获取表/字段描述来生成 SQL）”场景下通过何种途径来获取数据：
          </p>
          
          <div class="space-y-3">
            <!-- Mode 1: Local -->
            <div class="flex gap-3 p-3 rounded-xl bg-gray-50 hover:bg-gray-100/60 transition-colors">
              <div class="flex-shrink-0 flex items-center justify-center px-2 h-7 rounded-lg bg-primary/10 text-primary-dark font-bold text-xs font-mono">local</div>
              <div class="space-y-1">
                <h4 class="font-bold text-gray-900">本地元数据模式 (Local Metadata)</h4>
                <p class="text-xs text-gray-500 leading-relaxed">
                  直接检索系统内手工填写维护的本地元数据字典。在包含检索词的场景下，系统调用本地 Embedding 服务生成向量，并使用<strong>本地 Redis 向量数据库 (HNSW 索引)</strong> 进行高效的相似度检索过滤。
                </p>
              </div>
            </div>

            <!-- Mode 2: RAGFlow -->
            <div class="flex gap-3 p-3 rounded-xl bg-gray-50 hover:bg-gray-100/60 transition-colors">
              <div class="flex-shrink-0 flex items-center justify-center px-2 h-7 rounded-lg bg-emerald-100 text-emerald-700 font-bold text-xs font-mono">ragflow</div>
              <div class="space-y-1">
                <h4 class="font-bold text-gray-900">知识库检索模式 (RAGFlow Retrieval)</h4>
                <p class="text-xs text-gray-500 leading-relaxed">
                  系统将元数据字典同步至 RAGFlow，并通过调用 RAGFlow 后端 API，自动在绑定的元数据知识库中进行全文 + 向量的混合语义匹配检索。
                </p>
              </div>
            </div>

            <!-- Shared parameters section -->
            <div class="p-3 rounded-xl bg-amber-50/50 border border-amber-100 space-y-2">
              <h4 class="font-bold text-amber-900 flex items-center text-xs">
                元数据检索参数说明（仅适用于元数据检索场景）
              </h4>
              <p class="text-xs text-amber-800 leading-relaxed">
                以下三个配置参数仅控制了<strong>元数据检索</strong>的召回和过滤评分（无论是<strong>本地元数据检索</strong>还是 <strong>RAGFlow 元数据检索</strong>模式，均会使用这组参数）：
              </p>
              <ul class="text-xs text-amber-900 space-y-1.5 list-disc pl-4">
                <li>
                  <strong class="font-mono">ragflow_metadata_top_k</strong>: 元数据检索时最大召回的候选文档/描述条数上限。值越大召回越丰富，但大模型上下文占用（Token）也会越高。
                </li>
                <li>
                  <strong class="font-mono">ragflow_similarity_threshold</strong>: 元数据相似度匹配过滤阈值（0.0 至 1.0）。低于此设定值的检索结果将被过滤，以防混入不相关的上下文。推荐配置为 <code class="bg-amber-100/80 px-1 py-0.5 rounded font-mono text-amber-900">0.40</code>。
                </li>
                <li>
                  <strong class="font-mono">ragflow_vector_weight</strong>: 元数据混合检索中向量相似度匹配的分数占比（其余比例为全文关键词匹配）。注：此权重目前主要在 RAGFlow 的混合检索中生效，本地 Redis 模式下固定使用纯向量检索。
                </li>
              </ul>
            </div>
          </div>
        </div>
        <!-- Footer -->
        <div class="bg-gray-50 px-6 py-4 flex justify-end border-t border-gray-100">
          <button 
            @click="showMetadataExplanation = false" 
            type="button" 
            class="px-5 py-2 rounded-xl text-sm font-bold text-white bg-primary hover:bg-primary-dark transition-all duration-200 active:scale-95 shadow-sm focus:outline-none"
          >
            我知道了
          </button>
        </div>
      </div>
    </div>

    <!-- Generic Config Explanation Modal -->
    <div v-if="activeExplanationItem" class="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm" @click.self="activeExplanationItem = null">
      <div class="bg-white rounded-2xl shadow-2xl max-w-lg w-full max-h-[85vh] overflow-hidden scale-100 transition-all duration-200 border border-gray-100 flex flex-col">
        <!-- Header -->
        <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50 shrink-0">
          <div class="flex items-center space-x-2.5">
            <div class="p-2 bg-primary/10 rounded-xl text-primary">
              <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-5 h-5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M9.879 7.519c1.171-1.025 3.071-1.025 4.242 0 1.172 1.025 1.172 2.687 0 3.712-.203.179-.43.326-.67.442-.745.361-1.45.999-1.45 1.827v.75M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-9 5.25h.008v.008H12v-.008Z" />
              </svg>
            </div>
            <div>
              <h3 class="text-base font-bold text-gray-900">配置参数说明</h3>
              <p class="text-xs text-gray-400 mt-0.5 font-mono">{{ activeExplanationItem.key }}</p>
            </div>
          </div>
          <button @click="activeExplanationItem = null" class="text-gray-400 hover:text-gray-600 focus:outline-none transition-colors">
            <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <!-- Content -->
        <div class="p-6 space-y-4 text-sm text-gray-600 overflow-y-auto custom-scrollbar flex-1">
          <div class="space-y-2">
            <span class="text-xs font-bold text-gray-400 uppercase tracking-wider font-mono">功能描述</span>
            <p class="text-gray-700 leading-relaxed bg-gray-50 p-4 rounded-xl border border-gray-100 whitespace-pre-wrap">
              {{ activeExplanationItem.key === 'sandbox_policy' ? sandboxPolicyTip : (activeExplanationItem.key === 'sql_execution_mode' ? 'SQL 查询执行位置。当前仅支持 remote 和 local 两种模式。' : (activeExplanationItem.description || '暂无描述信息。')) }}
            </p>
          </div>
          
          <!-- 图像协议：行内只留一句话，每档的端点与传参摊在这里 -->
          <div v-if="imageFormatDetailOf(activeExplanationItem.key).length" class="space-y-2">
            <span class="text-xs font-bold text-gray-400 uppercase tracking-wider font-mono">可选格式对照</span>
            <div class="space-y-2">
              <div
                v-for="opt in imageFormatDetailOf(activeExplanationItem.key)"
                :key="opt.value"
                class="rounded-xl border border-gray-200 bg-gray-50/70 p-3"
              >
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-xs font-semibold text-gray-800">{{ opt.title }}</span>
                  <code class="rounded bg-white px-1.5 py-0.5 font-mono text-[10.5px] text-gray-600">{{ opt.value }}</code>
                  <span v-if="opt.badge" class="rounded-full bg-emerald-100 px-1.5 py-0.5 text-[9.5px] font-semibold text-emerald-700">{{ opt.badge }}</span>
                </div>
                <div class="mt-1 font-mono text-[11px] text-gray-500">{{ opt.path }}</div>
                <div class="mt-1 text-[11px] leading-relaxed text-gray-600">{{ opt.note }}</div>
              </div>
            </div>
          </div>

          <!-- Category specific tips -->
          <div class="space-y-2" v-if="getCategoryTip(activeExplanationItem.key)">
            <span class="text-xs font-bold text-gray-400 uppercase tracking-wider font-mono">使用建议与配置指引</span>
            <p class="text-xs leading-relaxed bg-primary/5 p-4 rounded-xl border border-primary/10 text-primary-dark whitespace-pre-wrap">
              {{ getCategoryTip(activeExplanationItem.key) }}
            </p>
          </div>

          <!-- SSH 私钥配置专属命令助手 -->
          <div v-if="activeExplanationItem.key === 'sandbox_ssh_private_key'" class="space-y-3 rounded-xl border border-sky-200 bg-sky-50/80 p-4 text-xs text-primary-dark">
            <div class="font-bold text-primary-dark flex items-center justify-between">
              <span>快速配置命令助手</span>
              <span class="text-[11px] font-normal text-primary">已自动带入当前主机与端口</span>
            </div>
            
            <div class="space-y-1">
              <div class="flex items-center justify-between text-[11px] text-primary-dark">
                <span class="font-medium">① 本地终端生成免密私钥对：</span>
                <button type="button" @click="copySshKeygenCommand" class="text-primary hover:text-primary-dark font-medium underline inline-flex items-center gap-0.5">
                  <DocumentDuplicateIcon class="h-3 w-3" />
                  复制命令
                </button>
              </div>
              <code class="block rounded bg-white p-2 font-mono text-[11px] text-slate-800 border border-sky-100 select-all break-all">
                ssh-keygen -t ed25519 -N "" -f ~/.ssh/nanzi_sandbox_key
              </code>
            </div>

            <div class="space-y-1">
              <div class="flex items-center justify-between text-[11px] text-primary-dark">
                <span class="font-medium">② 将公钥一键追加到远程服务器：</span>
                <button type="button" @click="copySshSetupCommand" class="text-primary hover:text-primary-dark font-medium underline inline-flex items-center gap-0.5">
                  <DocumentDuplicateIcon class="h-3 w-3" />
                  复制命令
                </button>
              </div>
              <code class="block rounded bg-white p-2 font-mono text-[11px] text-slate-800 border border-sky-100 select-all break-all">
                {{ sshPrivateKeySetupCommand }}
              </code>
            </div>

            <div class="text-[11px] text-primary-dark leading-relaxed">
              ③ 查看私钥文本：<code class="font-mono bg-white px-1 py-0.5 rounded border border-sky-100">cat ~/.ssh/nanzi_sandbox_key</code>，粘贴到输入框后点击右上角【规范换行】保存即可。
            </div>
          </div>
        </div>
        <!-- Footer -->
        <div class="bg-gray-50 px-6 py-4 flex justify-end border-t border-gray-100 shrink-0">
          <button 
            @click="activeExplanationItem = null" 
            type="button" 
            class="px-5 py-2 rounded-xl text-sm font-bold text-white bg-primary hover:bg-primary-dark transition-all duration-200 active:scale-95 shadow-sm focus:outline-none"
          >
            我知道了
          </button>
        </div>
      </div>
    </div>
    <ConfirmModal
      v-if="showCleanupConfirm"
      title="手动清理历史日志？"
      message="此操作将秒级 DROP 所有满足过期条件的整月日志分区。未分区环境将使用微批量 DELETE 进行平滑删除，本操作不可逆，是否确定清理？"
      confirm-text="确认清理"
      cancel-text="取消"
      type="danger"
      @confirm="triggerCleanup"
      @cancel="showCleanupConfirm = false"
    />
    <ConfirmModal
      v-if="showDeleteKeyConfirm"
      title="确认删除此 Redis Key？"
      :message="`即将物理删除键 「${pendingDeleteKey}」，此操作不可恢复，是否继续？`"
      confirm-text="确认删除"
      cancel-text="取消"
      type="danger"
      @confirm="executeDeleteKey"
      @cancel="showDeleteKeyConfirm = false"
    />
    <ConfirmModal
      v-if="showResetIconConfirm"
      title="还原为默认图标？"
      message="将把 Logo / Favicon 还原为平台默认图标（/favicon.svg），并删除已上传的自定义图标文件。此操作不可撤销，是否继续？"
      confirm-text="确认还原"
      cancel-text="取消"
      type="danger"
      @confirm="executeResetBrandingIcon"
      @cancel="showResetIconConfirm = false"
    />
    <ConfirmModal
      v-if="showDeleteGroupConfirm"
      :title="`确认清空分组「${pendingDeleteGroup?.id}」？`"
      :message="`即将物理删除业务分组「${pendingDeleteGroup?.id}」下的全部 ${pendingDeleteGroup?.keys.length || 0} 个 Redis Key，此操作不可撤销并可能重置相关模块缓存或状态，是否确定继续清空？`"
      confirm-text="确认清空分组"
      cancel-text="取消"
      type="danger"
      @confirm="executeDeleteGroup"
      @cancel="showDeleteGroupConfirm = false"
    />

    <!-- Image Cropper Modal -->
    <!-- 发送测试邮件：原先用浏览器原生输入弹窗，视觉与交互都和平台脱节（无法做格式校验、
         无法展示发送中状态、部分浏览器会拦截），改为与其它弹窗同一套内联模态。 -->
    <div
      v-if="showEmailTestModal"
      class="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm animate-fade-in"
      @click.self="closeEmailTestModal"
      @keydown.esc="closeEmailTestModal"
    >
      <div class="bg-white rounded-2xl shadow-2xl max-w-md w-full overflow-hidden border border-gray-100">
        <div class="px-6 py-4 border-b border-gray-100 flex items-center space-x-2.5 bg-gray-50/50">
          <div class="p-2 bg-primary/10 rounded-xl text-primary">
            <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-5 h-5">
              <path stroke-linecap="round" stroke-linejoin="round" d="M21.75 6.75v10.5a2.25 2.25 0 0 1-2.25 2.25h-15a2.25 2.25 0 0 1-2.25-2.25V6.75m19.5 0A2.25 2.25 0 0 0 19.5 4.5h-15a2.25 2.25 0 0 0-2.25 2.25m19.5 0v.243a2.25 2.25 0 0 1-1.07 1.916l-7.5 4.615a2.25 2.25 0 0 1-2.36 0L3.32 8.91a2.25 2.25 0 0 1-1.07-1.916V6.75" />
            </svg>
          </div>
          <h3 class="text-base font-bold text-gray-900">发送测试邮件</h3>
        </div>
        <div class="px-6 py-5 space-y-3">
          <label class="block text-xs font-medium text-gray-700">收件人</label>
          <input
            ref="emailTestInputRef"
            v-model="emailTestTo"
            type="text"
            :disabled="emailTestSending"
            placeholder="留空则发给发件人地址"
            class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm text-gray-800 placeholder-gray-400 focus:border-primary focus:ring-1 focus:ring-primary focus:outline-none disabled:bg-gray-50"
            @keydown.enter="submitEmailTest"
          />
          <p v-if="emailTestError" class="text-xs text-red-600">{{ emailTestError }}</p>
          <p class="text-[11px] text-gray-500 leading-relaxed">
            使用<strong class="text-gray-700">已保存</strong>的配置发送。前端只持有脱敏后的密码，请先保存再测试。
          </p>
        </div>
        <div class="px-6 py-4 border-t border-gray-100 bg-gray-50/50 flex justify-end space-x-3">
          <button
            type="button"
            :disabled="emailTestSending"
            class="px-4 py-2 rounded-xl text-sm font-bold text-gray-600 bg-white border border-gray-200 hover:bg-gray-50 active:scale-95 transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
            @click="closeEmailTestModal"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="emailTestSending"
            class="px-5 py-2 rounded-xl text-sm font-bold text-white bg-primary hover:bg-primary-dark transition-all duration-200 active:scale-95 shadow-sm focus:outline-none disabled:opacity-50 disabled:cursor-not-allowed"
            @click="submitEmailTest"
          >
            {{ emailTestSending ? '发送中...' : '发送' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="showCropper" class="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm" @click.self="showCropper = false">
      <div class="bg-white rounded-2xl shadow-2xl max-w-md w-full overflow-hidden scale-100 transition-all duration-200 border border-gray-100 flex flex-col">
        <!-- Header -->
        <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center bg-gray-50/50 shrink-0">
          <div class="flex items-center space-x-2.5">
            <div class="p-2 bg-primary/10 rounded-xl text-primary">
              <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-5 h-5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 6h9.75M10.5 6a1.5 1.5 0 1 1-3 0m3 0a1.5 1.5 0 1 0-3 0M3.75 6H7.5m3 12h9.75m-9.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-3.75 0H7.5m9-6h3.75m-3.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-9.75 0h9.75" />
              </svg>
            </div>
            <h3 class="text-base font-bold text-gray-900">裁剪个性化图标</h3>
          </div>
          <button @click="showCropper = false" class="text-gray-400 hover:text-gray-600 focus:outline-none transition-colors">
            <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <!-- Content -->
        <div class="p-6 flex flex-col items-center justify-center space-y-6 select-none">
          <!-- Cropping Area container -->
          <div 
            class="relative w-[240px] h-[240px] border border-gray-200 rounded-2xl bg-gray-900 overflow-hidden cursor-move shadow-inner"
            @mousedown="onCropperMouseDown"
            @mousemove="onCropperMouseMove"
            @mouseup="onCropperMouseUp"
            @mouseleave="onCropperMouseUp"
            @touchstart="onCropperTouchStart"
            @touchmove="onCropperTouchMove"
            @touchend="onCropperMouseUp"
          >
            <!-- Image to crop -->
            <img 
              :src="cropperImageSrc" 
              alt="裁剪预览" 
              class="absolute pointer-events-none max-w-none"
              :style="cropperImageStyle"
            />
            <!-- Highlighting central viewport (200x200) with circle border -->
            <div class="absolute inset-0 pointer-events-none flex items-center justify-center">
              <div class="w-[200px] h-[200px] border-2 border-dashed border-primary rounded-xl shadow-[0_0_0_9999px_rgba(0,0,0,0.6)] z-10"></div>
            </div>
          </div>
          <!-- Zoom Slider Control -->
          <div class="w-full flex flex-col space-y-2">
            <div class="flex justify-between items-center px-1">
              <span class="text-xs font-bold text-gray-400">缩放比例</span>
              <span class="text-xs font-mono font-bold text-primary">{{ Math.round(cropperZoom * 100) }}%</span>
            </div>
            <div class="flex items-center space-x-3">
              <span class="text-xs text-gray-400">缩小</span>
              <input 
                v-model.number="cropperZoom" 
                type="range" 
                min="0.5" 
                max="3" 
                step="0.05" 
                class="flex-1 h-1.5 bg-gray-200 rounded-lg appearance-none cursor-pointer accent-primary focus:outline-none"
              />
              <span class="text-xs text-gray-400">放大</span>
            </div>
          </div>
          <p class="text-xs text-gray-400 text-center leading-relaxed">
            按住鼠标左键并拖拽可移动图片位置，使用下方滑块进行缩放。<br/>
            系统会自动把图片压缩并裁剪到标准清晰尺寸，避免大图上传失败。
          </p>
        </div>
        <!-- Footer -->
        <div class="bg-gray-50 px-6 py-4 flex justify-end space-x-3 border-t border-gray-100 shrink-0">
          <button 
            @click="showCropper = false" 
            type="button" 
            class="px-4 py-2 rounded-xl text-sm font-bold text-gray-600 bg-white border border-gray-200 hover:bg-gray-50 active:scale-95 transition-all duration-200"
          >
            取消
          </button>
          <button 
            @click="handleCropperConfirm" 
            type="button" 
            class="px-5 py-2 rounded-xl text-sm font-bold text-white bg-primary hover:bg-primary-dark transition-all duration-200 active:scale-95 shadow-sm focus:outline-none"
          >
            确认裁剪并上传
          </button>
        </div>
      </div>
    </div>

    <!-- 图像模型列表：由后端代理 GET {API 地址}/models（密钥不落到浏览器） -->
    <div
      v-if="showImageModelModal"
      class="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm animate-fade-in"
      @click.self="closeImageModelModal"
    >
      <div class="bg-white rounded-2xl shadow-2xl max-w-lg w-full overflow-hidden border border-gray-100 flex flex-col max-h-[80vh]">
        <div class="px-6 py-4 border-b border-gray-100 flex items-center space-x-2.5 bg-gray-50/50 shrink-0">
          <div class="p-2 bg-primary/10 rounded-xl text-primary">
            <PhotoIcon class="h-5 w-5" />
          </div>
          <div class="min-w-0">
            <h3 class="text-base font-bold text-gray-900">选择模型</h3>
            <p class="text-[11px] text-gray-500 truncate" :title="imageModelEndpoint">
              即时请求 <code class="font-mono">{{ imageModelEndpoint || 'GET {API 地址}/models' }}</code>，用上方已填的地址与密钥
            </p>
          </div>
        </div>

        <div class="px-5 py-3 border-b border-gray-100 flex flex-wrap items-center gap-2 shrink-0">
          <input
            v-model="imageModelSearch"
            type="search"
            placeholder="搜索模型 id，例如 image"
            class="flex-1 min-w-[9rem] rounded-lg border border-gray-200 px-3 py-1.5 text-xs text-gray-800 placeholder-gray-400 focus:border-primary focus:ring-1 focus:ring-primary focus:outline-none"
          />
          <div class="flex overflow-hidden rounded-lg border border-gray-300">
            <button
              v-for="opt in [{ key: 'all', label: `全部 ${imageModelCounts.total}` }, { key: 'image', label: `图像 ${imageModelCounts.image}` }, { key: 'other', label: `其他 ${imageModelCounts.other}` }]"
              :key="opt.key"
              type="button"
              class="px-2.5 py-1.5 text-[11px] font-medium transition-colors"
              :class="imageModelFilter === opt.key ? 'bg-gray-900 text-white' : 'bg-white text-gray-600 hover:bg-gray-50'"
              @click="setImageModelFilter(opt.key)"
            >
              {{ opt.label }}
            </button>
          </div>
          <button
            type="button"
            :disabled="imageModelLoading"
            class="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-gray-200 text-gray-500 transition-colors hover:bg-gray-50 disabled:opacity-50"
            title="重新拉取"
            @click="loadImageModels"
          >
            <ArrowPathIcon class="h-4 w-4" :class="{ 'animate-spin': imageModelLoading }" />
          </button>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto px-3 py-2">
          <div v-if="imageModelLoading" class="flex items-center justify-center gap-2 py-10 text-xs text-gray-500">
            <span class="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent"></span>
            正在拉取模型列表…
          </div>
          <div v-else-if="imageModelEmptyHint" class="mx-2 my-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs leading-relaxed text-amber-800">
            <div class="font-semibold">列表为空</div>
            <div class="mt-1">{{ imageModelEmptyHint }}</div>
          </div>
          <div v-else-if="imageModelError" class="mx-2 my-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs leading-relaxed text-rose-700">
            <div class="font-semibold">列表拉取失败</div>
            <div class="mt-1 break-all font-mono text-[11px]">{{ imageModelError }}</div>
            <div class="mt-1.5 text-[11px] text-rose-600">常见原因：API 地址少了 <code class="font-mono">/v1</code>、密钥无效、或该网关不提供 <code class="font-mono">/models</code>。可直接手填模型 id。</div>
          </div>
          <div v-else-if="!imageModelCandidates.length" class="py-10 text-center text-xs text-gray-500">
            没有匹配的模型
          </div>
          <!-- 全部置灰时没有可点项，会让人以为坏了：这里明确指示手填。 -->
          <div
            v-else-if="imageModelCandidates.length && !imageModelCounts.image"
            class="mx-2 my-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs leading-relaxed text-amber-800"
          >
            <div class="font-semibold">这个网关里没识别到图像生成模型</div>
            <div class="mt-1">
              下面按名称置灰了（它们都不是出图模型）。请直接在上方「模型 id」输入框手填网关文档里的出图模型名，
              再用「{{ imageModelTargetKey === 'image_model_edit' ? '测试改图' : '测试生成' }}」验证能不能出图。
            </div>
          </div>
          <!-- 非图像模型置灰禁选：这个框填的是 image_model，选错了不会当场报错，
               只会在真出图时报 404 / Model mismatch，或者网关静默按默认尺寸出图——
               比「选不到」更难查。名字没被认出来的出图模型走上面输入框手填。 -->
          <button
            v-for="mid in imageModelCandidates"
            :key="mid"
            type="button"
            class="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left transition-colors"
            :class="isImageModelId(mid)
              ? (imageModelSelected === mid ? 'bg-primary/10' : 'hover:bg-gray-50')
              : 'cursor-not-allowed opacity-45'"
            :disabled="!isImageModelId(mid)"
            :title="isImageModelId(mid)
              ? mid
              : '该模型不像图像生成模型，选中它也出不了图。如果确认它能出图，请直接在上方「模型 id」输入框手填这个名字。'"
            @click="imageModelSelected = mid"
          >
            <span
              class="flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
              :class="imageModelSelected === mid ? 'border-primary' : 'border-gray-300'"
            >
              <span v-if="imageModelSelected === mid" class="h-2 w-2 rounded-full bg-primary"></span>
            </span>
            <span
              class="min-w-0 flex-1 truncate font-mono text-xs"
              :class="isImageModelId(mid) ? 'text-gray-800' : 'text-gray-400'"
            >{{ mid }}</span>
            <span
              v-if="isImageModelId(mid)"
              class="shrink-0 rounded bg-primary/5 px-1.5 py-0.5 text-[10px] font-medium text-primary-dark"
            >图像生成</span>
            <span v-else class="shrink-0 text-[10px] text-gray-400">其他 · 不可选</span>
          </button>
        </div>

        <div class="px-5 py-3 border-t border-gray-100 bg-gray-50/50 flex items-center gap-3 shrink-0">
          <p class="min-w-0 flex-1 text-[11px] leading-relaxed text-gray-500">
            <template v-if="imageModelSelected">
              已选 <code class="font-mono break-all text-gray-700">{{ imageModelSelected }}</code>
              <span v-if="!isImageModelId(imageModelSelected)" class="text-amber-600">（名字不像图像模型，请确认能出图）</span>
            </template>
            <template v-else>选择一个模型后点「使用该模型」</template>
          </p>
          <button
            type="button"
            class="px-3 py-1.5 rounded-lg text-xs font-bold text-gray-600 bg-white border border-gray-200 hover:bg-gray-50 transition-colors"
            @click="closeImageModelModal"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="!imageModelSelected"
            class="px-3 py-1.5 rounded-lg text-xs font-bold text-white bg-primary hover:opacity-90 transition-opacity disabled:opacity-40 disabled:cursor-not-allowed"
            @click="applyImageModel"
          >
            使用该模型
          </button>
        </div>
      </div>
    </div>

    <SandboxInstancesModal
      v-if="sandboxManageBackend"
      :show="sandboxInstancesModalOpen"
      :backend="sandboxManageBackend"
      :can-manage="canSave"
      :orphan-reconcile-enabled="sandboxOrphanReconcileEnabled"
      @close="sandboxInstancesModalOpen = false"
      @summary-change="handleSandboxSummaryChange"
    />

    <ChatTour
      ref="sysTourRef"
      v-model="sysTourActive"
      :steps="SYSTEM_CONFIG_TOUR_STEPS"
      :initial-index="sysTourStepIndex"
      :missing-grace-ms="2500"
      @change="handleSysTourChange"
      @enter="handleSysTourEnter"
      @missing-target="handleSysTourMissing"
      @finish="finishSystemTour(false)"
      @skip="finishSystemTour(true)"
    />

    <LdapDiagnosticsDrawer
      :visible="ldapDrawerOpen"
      :initial-mode="ldapDrawerMode"
      @close="ldapDrawerOpen = false"
    />
  </div>
</template>

<style scoped>
/* 分区折叠：只保留带 .config-section-head 的标题行；正文全部隐藏。
   用同层选择器而不是逐个 v-show，避免以后在分区里新增块时漏掉折叠。 */
.config-section-collapsed > :not(.config-section-head) {
  display: none;
}

.config-section-collapsed > .config-section-head {
  border-bottom-left-radius: 0.75rem;
  border-bottom-right-radius: 0.75rem;
}
</style>
