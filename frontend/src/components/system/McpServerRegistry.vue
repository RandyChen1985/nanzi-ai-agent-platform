<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch, computed, nextTick } from 'vue'
import axios from '@/utils/axios'
import { copyToClipboard } from '@/utils/clipboard'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import { useUser } from '@/composables/useUser'
import ConfirmModal from '../../components/ConfirmModal.vue'
import Switch from '../Switch.vue'
import McpToolTester from './McpToolTester.vue'
import {
  buildMcpServerNamePrefix,
  describeMcpServerNameSuffixError,
  resolveEditedServerName,
  stripMcpServerNamePrefix,
  suggestUniqueServerNameSuffix,
} from '@/utils/mcpServerName'
import {
  parseMcpServersPaste,
  suggestMcpNameSuffixFromKey,
} from '@/utils/parseMcpServersPaste'
import { 
  PlusIcon,
  BeakerIcon,
  CodeBracketIcon,
  ListBulletIcon,
  ArrowPathIcon,
  TrashIcon,
  PencilSquareIcon,
  LinkIcon,
  MagnifyingGlassIcon,
  SparklesIcon,
  ShoppingBagIcon,
  DocumentDuplicateIcon,
  ChevronLeftIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  ArrowRightIcon,
  XMarkIcon,
  CheckCircleIcon,
  InformationCircleIcon,
  DocumentTextIcon,
  EllipsisHorizontalIcon,
  KeyIcon,
  UserIcon,
  FolderIcon,
  TableCellsIcon,
} from '@heroicons/vue/24/outline'
import McpServerLogModal from './McpServerLogModal.vue'
import McpContextAttrPicker from '../mcp/McpContextAttrPicker.vue'
import McpHeaderSourceMenu from '../mcp/McpHeaderSourceMenu.vue'
import {
  headerDisplayParts,
  headerHasContextExpr,
  headerSourceOf as resolveHeaderSource,
  headerValueFilled,
  planContextInsertion,
  planHeaderBindingStash,
  planHeaderUnbind,
  planHeaderUnlock,
  type HeaderSource,
} from '@/utils/mcpHeaderRows'
import { parseMcpContextParams } from '@/utils/userVariables'
import CredentialPicker from '../secrets/CredentialPicker.vue'
import SecretFieldSelect from '../secrets/SecretFieldSelect.vue'
import SecretBindingLabel from '../secrets/SecretBindingLabel.vue'
import SecretFieldMappingPanel from '../secrets/SecretFieldMappingPanel.vue'
import SecretLocatorEditor, { ruleSummary, type LocatorRule } from '../secrets/SecretLocatorEditor.vue'

/** 把绑定上的取用字段并回规则草稿：编辑已有规则时不能把它弄丢。 */
function withRulePath(rule: LocatorRule | null, valuePath?: string | null): LocatorRule | null {
  if (!rule) return null
  return { ...rule, value_path: valuePath || '' }
}
import { isAuthorizationHeader, planMcpAuthHeaders } from '@/utils/mcpAuthHeaders'
import McpServerAgentsDrawer from './McpServerAgentsDrawer.vue'
import McpDefinitionChangesDrawer from '../mcp/McpDefinitionChangesDrawer.vue'
import ToolGroupTabs from './ToolGroupTabs.vue'
import { ALL_GROUP_KEY, computeGroupTabs, type GroupableTool } from '@/utils/toolGroupTabs'
import { buildJavaMcpSample, buildPythonMcpSample } from './mcpCodeSamples'

const props = withDefaults(defineProps<{
  scope?: 'global' | 'personal'
}>(), {
  scope: 'global'
})

const emit = defineEmits<{
  (e: 'server-count-changed', payload: { scope: 'global' | 'personal'; count: number }): void
  (e: 'share-server', server: any): void
}>()

const { showToast } = useToast()
/** 确认框：替代 window.confirm，用产品自己的弹层（原生弹窗在容器里标题会变成域名） */
const { confirm } = useConfirm()
const { userInfo, hasPermission } = useUser()

// MCP 写操作已按动作分码校验（见 app/api/portal/endpoints/mcp.py），
// 按钮跟着收起来，避免「点了才知道没权限」。
const canCreateMcp = computed(() => hasPermission('element:mcp_management:create'))
const canEditMcp = computed(() => hasPermission('element:mcp_management:edit'))
const canDeleteMcp = computed(() => hasPermission('element:mcp_management:delete'))
const canSyncMcp = computed(() => hasPermission('element:mcp_management:sync'))
const canPublishMcp = computed(() => hasPermission('element:mcp_management:publish'))
const canSave = computed(() => {
  if (props.scope === 'personal') return true
  return userInfo.value?.role === 'admin'
})

const myUserId = computed(() => userInfo.value?.user_id ?? userInfo.value?.id)
const myUserName = computed(() => String(userInfo.value?.user_name || ''))

// 前缀是 priv-<base36(user_id)>- / pub-<base36(user_id)>-：归属段不可被误认成别人，
// 人可读的「创建人」由服务列表的 owner_display_name 补出来。
const namePrefix = computed(() =>
  buildMcpServerNamePrefix(props.scope, myUserId.value),
)

// 这个组件同时服务两个入口：系统管理的「平台 MCP」（scope=global）和
// 个人中心的「我的 MCP」（scope=personal）。绑定语义完全不同——
// 平台服务配一次给所有人用，个人服务只属于建它的那个人。
// 一律当全局处理的话，个人 MCP 上绑凭据会被后端拒（个人凭据不能全局绑定），
// 或者更糟：管理员给个人 MCP 配出一条全局绑定。
const isGlobalBinding = computed(() => props.scope === 'global')

// 平台 MCP 列表里「谁建的」有价值；个人页只有自己，不再重复一行。
const showOwnerBadge = (server: any) =>
  props.scope === 'global'
  && Boolean(server?.owner_display_name || server?.owner_user_name)

const servers = ref<any[]>([])
const searchQuery = ref('')
const showAddDropdown = ref(false)

/** 只看已启用（运行中）的服务——停用的排不进实际调用 */
const onlyRunning = ref(false)

/** 列表排序：默认「运行中优先 → 最近同步」，服务多了再按需切换 */
type ServerSortKey = 'default' | 'recent' | 'name' | 'tools'
const sortBy = ref<ServerSortKey>('default')

const syncTimestamp = (server: any): number => {
  const parsed = server?.last_sync_at ? new Date(server.last_sync_at).getTime() : 0
  return Number.isNaN(parsed) ? 0 : parsed
}

/** 不改原数组：sort 原地排序会打乱后端顺序，切回默认时无法复原 */
function sortServers(list: any[]): any[] {
  const next = [...list]
  switch (sortBy.value) {
    case 'name':
      return next.sort((a, b) =>
        String(a.server_name || '').localeCompare(String(b.server_name || ''), 'zh-Hans-CN'))
    case 'recent':
      return next.sort((a, b) => syncTimestamp(b) - syncTimestamp(a))
    case 'tools':
      return next.sort((a, b) => (b.tool_count || 0) - (a.tool_count || 0))
    default:
      return next.sort((a, b) => {
        const running = Number(b.enabled_status === 1) - Number(a.enabled_status === 1)
        return running || syncTimestamp(b) - syncTimestamp(a)
      })
  }
}

/**
 * 右栏概览里的「值得处理」四项：点一下就把左栏切成对应筛选。
 * 它们不进后端（列表接口只有 scope 一个参数），纯前端过滤即可。
 */
type McpTodoKey =
  | 'offline'
  | 'unpublished'
  | 'stale-tools'
  | 'stale-sync'
  | 'definition-changed'
  | 'probe-failing'
const todoFilter = ref<McpTodoKey | ''>('')

const MCP_TODO_LABELS: Record<McpTodoKey, string> = {
  offline: '未启用',
  unpublished: '一个工具都没发布',
  'stale-tools': '远端已失效',
  'stale-sync': '超过 7 天未同步',
  'definition-changed': '工具定义有变更',
  // 抄近路把 stale-sync 的判据换成「多久没探测」是错的：探测每天跑，那个待办会
  // 永远为空，而标签还写着「未同步」。探测的问题单独成一项，语义才不串。
  'probe-failing': '探测连不上远端',
}

const STALE_SYNC_MS = 7 * 24 * 60 * 60 * 1000

const matchesTodo = (server: any, key: McpTodoKey): boolean => {
  if (key === 'offline') return server.enabled_status !== 1
  if (key === 'unpublished') {
    return server.enabled_status === 1 && Number(server.published_tool_count || 0) === 0
  }
  if (key === 'stale-tools') return Number(server.stale_tool_count || 0) > 0
  if (key === 'definition-changed') return Number(server.pending_change_count || 0) > 0
  if (key === 'probe-failing') {
    return String(server.last_probe_status || '') === 'unreachable'
      || Number(server.probe_failure_count || 0) >= 3
  }
  const ts = server.last_sync_at ? new Date(server.last_sync_at).getTime() : 0
  return !ts || Date.now() - ts > STALE_SYNC_MS
}

/**
 * 只做「仅运行中 + 关键词 + 待办筛选」，**不含业务分组**。
 *
 * 页签的每个数字必须等于「切到那一组能看到的条数」，所以计数从这一层取；
 * 分组条件在下面的 filteredServers 里再套一次。与工具注册表、智能体中心同一套拆法。
 */
const serversMatchingFilters = computed(() => {
  let base = onlyRunning.value
    ? servers.value.filter((s: any) => s.enabled_status === 1)
    : servers.value
  if (todoFilter.value) {
    base = base.filter((s: any) => matchesTodo(s, todoFilter.value as McpTodoKey))
  }
  const query = searchQuery.value.trim().toLowerCase()
  if (!query) return base
  return base.filter((s: any) => {
    const nameMatch = (s.server_name || '').toLowerCase().includes(query)
    // 接口字段是 remark / sse_url（McpServerResponse）；早先这里写成 description / url，
    // 两个都不存在，按备注或地址搜索一律 0 结果。
    const descMatch = (s.remark || '').toLowerCase().includes(query)
    const urlMatch = (s.sse_url || '').toLowerCase().includes(query)
    // 名字里只剩 base36 归属编码后，「谁建的」这条线索只能靠 owner 字段搜索补回来
    const ownerMatch =
      (s.owner_user_name || '').toLowerCase().includes(query) ||
      (s.owner_display_name || '').toLowerCase().includes(query)
    return nameMatch || descMatch || urlMatch || ownerMatch
  })
})

/* ---------------- 业务分组 ---------------- */

/** 「未分组」页签与下拉共用的哨兵值 */
const UNGROUPED_MCP_GROUP = '__ungrouped__'

/** 服务归一口径：去空白，空白即未分组（与后端 normalize_group_name 一致） */
const mcpGroupName = (server: any) => String(server?.group_name || '').trim()

/**
 * 交给共享分组模块的形状映射。页签顺序、未分组固定末位、同名按中文排序这些规则
 * 与工具注册表 / 元数据管理 / 技能工作台 / 智能体中心完全一致，不在这里另立一套。
 */
const toGroupableServer = (server: any): GroupableTool => ({
  id: server.id,
  name: server.server_name,
  display_name: server.server_name,
  description: server.remark,
  url_template: server.sse_url,
  is_active: server.enabled_status === 1,
  group_name: server.group_name ?? '',
})

const mcpGroupFilter = ref<string>(ALL_GROUP_KEY)

/** 输入是「已过筛选」的列表、filters 传空 → 每个数字就是点进去能看到的条数 */
const mcpGroupTabsData = computed(() =>
  computeGroupTabs(serversMatchingFilters.value.map(toGroupableServer), {}, UNGROUPED_MCP_GROUP),
)
const mcpGroupTabs = computed(() => mcpGroupTabsData.value.items)

/**
 * 分组页签默认显示，手动收起后记住选择。
 *
 * 左栏只有约 400px：页签是「不认识业务域时用来认路」的辅助，认识的人只想看列表，
 * 常驻一行在后者眼里就是白占高度。收起后开关仍在原位，不会藏起来找不回。
 */
const MCP_GROUP_TABS_VISIBLE_KEY = 'mcp-console:group-tabs-visible'

const readMcpGroupTabsVisible = (): boolean => {
  try {
    const raw = localStorage.getItem(MCP_GROUP_TABS_VISIBLE_KEY)
    return raw === null ? true : raw !== '0'
  } catch {
    return true
  }
}

const mcpGroupTabsVisible = ref(readMcpGroupTabsVisible())

watch(mcpGroupTabsVisible, (visible) => {
  try {
    localStorage.setItem(MCP_GROUP_TABS_VISIBLE_KEY, visible ? '1' : '0')
  } catch {
    /* 隐私模式写不进去：不影响本次会话 */
  }
})

/** 一个分组都没建时整行连开关都不出现——先教用户点一个没用的开关是负收益 */
const mcpGroupTabsAvailable = computed(() => mcpGroupTabs.value.length > 2)
const showMcpGroupTabs = computed(() => mcpGroupTabsAvailable.value && mcpGroupTabsVisible.value)

/**
 * 页签整行消失时必须退回「全部」。
 *
 * 两种会让它消失：只剩「全部 + 一个分组」（`length > 2` 不成立），或用户手动收起。
 * 这两种情况下页面上**没有任何切回「全部」的入口**，而列表仍按某个分组过滤——
 * 典型触发路径：在「未分组」里把最后一个未分组服务归了组，页签条随之消失，用户看到的
 * 是一片空列表，只能刷新页面。收起开关同理：既然不展示分组了，就别再按分组过滤。
 */
watch(showMcpGroupTabs, (visible) => {
  if (!visible && mcpGroupFilter.value !== ALL_GROUP_KEY) {
    mcpGroupFilter.value = ALL_GROUP_KEY
  }
})

/**
 * 点卡片分组徽标切到具体分组时：
 * - 若页签栏已被手动收起且存在多个分组，自动展开页签栏以便随时切回「全部」；
 * - 若全局仅 1 个分组（页签栏不会出现），立即归位「全部」，避免锁死在无出口的筛选态。
 */
watch(mcpGroupFilter, (next) => {
  if (next === ALL_GROUP_KEY) return
  if (!mcpGroupTabsAvailable.value) {
    mcpGroupFilter.value = ALL_GROUP_KEY
    return
  }
  if (!mcpGroupTabsVisible.value) {
    mcpGroupTabsVisible.value = true
  }
})

/**
 * 分组候选（「设置分组」弹窗与编辑表单共用的 datalist）。
 *
 * 必须从**全量**服务里取：`mcpGroupTabsData` 建立在 `serversMatchingFilters` 之上，
 * 开着搜索或「仅运行中」时它只剩命中的那几组，用户会把已有分组再打一遍（打错一个字就多一组）。
 */
const mcpGroupOptions = computed(() => {
  const names = new Set<string>()
  for (const server of servers.value) {
    const name = mcpGroupName(server)
    if (name) names.add(name)
  }
  return Array.from(names).sort((a, b) => a.localeCompare(b, 'zh-Hans-CN'))
})

/** 当前分组被删空 / 切了 scope 之后要能自动回到「全部」，否则会停在一个不存在的组上看到空列表 */
watch([() => props.scope, mcpGroupTabsData], () => {
  if (mcpGroupFilter.value === ALL_GROUP_KEY) return
  if (!mcpGroupTabs.value.some((item) => item.key === mcpGroupFilter.value)) {
    mcpGroupFilter.value = ALL_GROUP_KEY
  }
})

/**
 * 卡片密度：宽松（默认）看完整信息，紧凑则隐藏备注与同步时间，一屏多出一倍行数。
 * 服务多的用户（55 个）只想「快速找到那一个」，所以给个开关并记住选择。
 */
const MCP_CARD_DENSITY_KEY = 'mcp-console:card-density'

const readCardDensity = (): 'comfy' | 'compact' => {
  try {
    return localStorage.getItem(MCP_CARD_DENSITY_KEY) === 'compact' ? 'compact' : 'comfy'
  } catch {
    return 'comfy'
  }
}

const cardDensity = ref<'comfy' | 'compact'>(readCardDensity())

watch(cardDensity, (value) => {
  try {
    localStorage.setItem(MCP_CARD_DENSITY_KEY, value)
  } catch {
    /* 同上：存不了不影响当前会话 */
  }
})

/**
 * 右栏空态的两块内容：分组分布 + 四类待办。
 * 未选中服务时右半屏是全页最大的一块面积，与其只写一句提示，不如让它回答
 * 「哪个业务域最重、有多少服务白配了没发布、谁已经挂了」。
 */
const mcpGroupDistribution = computed(() => {
  const { groups, ungrouped } = mcpGroupTabsData.value
  const max = Math.max(1, ungrouped, ...groups.map(([, count]) => count))
  const bars = groups.map(([name, count]) => ({
    name,
    count,
    pct: Math.round((count / max) * 100),
    muted: false,
  }))
  if (ungrouped > 0) {
    bars.push({ name: '未分组', count: ungrouped, pct: Math.round((ungrouped / max) * 100), muted: true })
  }
  return bars
})

const mcpTodoCounts = computed(() => {
  const rows = serversMatchingFilters.value
  return ([
    'definition-changed',
    'probe-failing',
    'offline',
    'unpublished',
    'stale-tools',
    'stale-sync',
  ] as McpTodoKey[])
    .map((key) => ({
      key,
      label: MCP_TODO_LABELS[key],
      count: rows.filter((server: any) => matchesTodo(server, key)).length,
    }))
    .filter((item) => item.count > 0)
})

/** 筛选行上显示的当前待办名（模板里不做 `as` 断言，避免依赖编译期剥离） */
const todoFilterLabel = computed(() => (todoFilter.value ? MCP_TODO_LABELS[todoFilter.value] : ''))

const toggleTodoFilter = (key: McpTodoKey) => {
  todoFilter.value = todoFilter.value === key ? '' : key
}

const filteredServers = computed(() => {
  const base = mcpGroupFilter.value === ALL_GROUP_KEY
    ? serversMatchingFilters.value
    : serversMatchingFilters.value.filter((s: any) => (
        mcpGroupFilter.value === UNGROUPED_MCP_GROUP
          ? !mcpGroupName(s)
          : mcpGroupName(s) === mcpGroupFilter.value
      ))
  return sortServers(base)
})

/** 用户只填后缀；保存时与固定前缀拼接 */
const serverNameSuffix = ref('')
/** 编辑态回填的原始完整名：用户没改后缀时必须原样保留，绝不重新拼前缀 */
const editingOriginalName = ref('')
/**
 * 后缀字符集校验：中文/空格/全角会让名字进「服务:工具」标识后难复制、难排查。
 * 回填的存量名（平台 Echo 的中文名、历史带空格名）只要**没被改动**就跳过校验，
 * 否则管理员改个备注都保存不了——判据与 resolveEditedServerName 完全一致。
 */
const serverNameSuffixError = computed(() => {
  const reason = describeMcpServerNameSuffixError(serverNameSuffix.value)
  if (!reason) return ''
  const original = editingOriginalName.value
  const untouchedSuffix = original
    ? stripMcpServerNamePrefix(original, props.scope, myUserId.value, myUserName.value)
    : ''
  if (original && serverNameSuffix.value.trim() === untouchedSuffix) return ''
  return reason
})
/** 第一步录入方式：手动 / JSON 粘贴 */
const connectionInputTab = ref<'manual' | 'json'>('manual')
const mcpJsonPaste = ref('')
const mcpJsonPasteHint = ref('')

const syncFullServerName = () => {
  newServer.value.server_name = resolveEditedServerName(
    editingOriginalName.value,
    props.scope,
    myUserId.value,
    serverNameSuffix.value,
    myUserName.value,
  )
}

watch(serverNameSuffix, () => {
  syncFullServerName()
})

watch(
  () => [props.scope, myUserId.value, myUserName.value] as const,
  () => {
    syncFullServerName()
  },
)

const getApiErrorMessage = (error: any, fallback: string) => {
  const responseData = error?.response?.data
  const candidates = [
    responseData?.message,
    responseData?.detail,
    responseData?.data?.message,
    responseData?.data?.detail,
  ]
  const message = candidates.find((value) => typeof value === 'string' && value.trim())
  return message || fallback
}

const loading = ref(false)
const showAddModal = ref(false)
const isEditing = ref(false)
const editingId = ref('')

// Tool Tester Logic
const showTester = ref(false)
const toolToTest = ref<any>(null)

const openTester = (tool: any) => {
  toolToTest.value = tool
  showTester.value = true
}

// Outbound Audit Log Modal
const showLogModal = ref(false)
const selectedLogServer = ref<any>(null)

const openLogModal = (server: any) => {
  selectedLogServer.value = server
  showLogModal.value = true
}

const wizardStep = ref<1 | 2 | 3>(1) // 1: Input & Verify, 2: Preview & Name, 3: Success & Publish Guide
const createdServer = ref<any | null>(null)
const publishAllLoading = ref(false)
const verifying = ref(false)
/** 探测时被跳过的「上下文属性」Header：有操作者也可能缺某个扩展字段，
 *  显示出来免得用户以为头发出去了。 */
const verifyContextSkipped = ref<string[]>([])
const savingServer = ref(false)
// 编辑态记录库里已保存的开关值：仅凭表单开关无法判断签名私钥是否已经生成。
const savedUserAssertionEnabled = ref(false)
const discoveredTools = ref<any[]>([])
const syncLoading = ref<Record<string, boolean>>({})
const statusLoading = ref<Record<string, boolean>>({})

type McpAgentUsage = {
  id: string
  name: string
  display_name: string
  is_enabled: boolean
  active: boolean
  version_count: number
}

type McpServerUsage = {
  server_id: string
  bound_agent_count: number
  active_agent_count: number
  bound_version_count: number
  agents: McpAgentUsage[]
}

const selectedServerUsage = ref<McpServerUsage | null>(null)
const showAgentUsageDrawer = ref(false)
const usageLoading = ref<Record<string, boolean>>({})
const showStatusConfirm = ref(false)
const statusConfirmServer = ref<any | null>(null)
const statusConfirmUsage = ref<McpServerUsage | null>(null)
const statusConfirmLoading = ref(false)

// Batch Actions Logic
const selectedToolIds = ref<Set<string>>(new Set())
const selectedServer = ref<any>(null)
const tools = ref<any[]>([])
const toolsLoading = ref(false)

/* ---------------- 工具定义变更（自动探测发现，只读结果） ---------------- */

const showChangesDrawer = ref(false)
/** 当前服务下「定义已变更」的工具全名集合，工具行据此显示徽章 */
const changedToolNames = ref<Set<string>>(new Set())

/**
 * 拉当前服务的待确认变更。
 *
 * 只取 tool_name 用于工具行徽章；明细在抽屉里（抽屉自己请求，避免把 before/after
 * 全量塞进列表响应——一个服务几十条变更时那是几百 KB 的无用载荷）。
 */
const fetchDefinitionChanges = async (serverId: string) => {
  try {
    const res = await axios.get('/api/portal/mcp/changes', {
      params: { server_id: serverId, status: 'pending', days: 90, limit: 200 },
    })
    if (selectedServer.value?.id !== serverId) return
    const list = Array.isArray(res.data?.items) ? res.data.items : []
    changedToolNames.value = new Set(list.map((item: any) => String(item.tool_name)))
  } catch {
    // 变更列表拉不到不该挡住工具列表：工具照常展示，只是不显示「定义已变更」徽章。
    changedToolNames.value = new Set()
  }
}

const pendingChangeCount = computed(() => Number(selectedServer.value?.pending_change_count || 0))

/** 全平台待确认变更总数：提示条与页签角标都从服务列表的聚合字段来，不额外查库 */
const totalPendingChanges = computed(() =>
  servers.value.reduce((sum: number, server: any) => sum + Number(server.pending_change_count || 0), 0))

const hasChangedTool = (tool: any) => changedToolNames.value.has(String(tool?.tool_name || ''))

/**
 * 进页面时看到提示条就够一次，关掉别再来烦。
 * 与分组页签的收起状态同一个套路：认状态存本地，不问你第二遍。
 */
const DEFINITION_HINT_DISMISSED_KEY = 'mcp-console:definition-changes-hint-dismissed'
const definitionHintDismissed = ref(false)
try {
  definitionHintDismissed.value = localStorage.getItem(DEFINITION_HINT_DISMISSED_KEY) === '1'
} catch {
  definitionHintDismissed.value = false
}
const dismissDefinitionHint = () => {
  definitionHintDismissed.value = true
  try {
    localStorage.setItem(DEFINITION_HINT_DISMISSED_KEY, '1')
  } catch {
    // 隐私模式下写不进去：本次会话内仍然生效
  }
}

const openChangesDrawer = () => {
  if (!selectedServer.value?.id) return
  showChangesDrawer.value = true
}

/** 抽屉里应用/忽略之后：卡片角标与工具行徽章都要跟着变 */
const onDefinitionChangesUpdated = () => {
  const id = selectedServer.value?.id
  // fetchServers 内部会顺带刷新变更角标，不用再单独 fetchDefinitionChanges
  fetchServers()
  // 应用变更走的是「整服务 sync_tools」，工具的描述/参数/增删都变了——不刷新工具列表，
  // 用户关掉抽屉后看到的还是旧定义，会以为没生效。
  if (id) fetchTools(id)
}
/** 工具列表请求序号：快速切换服务时，旧响应不得覆盖新选中服务的工具。 */
let toolsRequestSeq = 0

/**
 * 列表刷新后用新对象重绑当前选中服务。
 *
 * 选中对象是列表项的引用：fetchServers 会整体替换 servers 数组，如果不重绑，
 * 改名 / 改地址 / 同步后的工具计数会一直停在旧对象上（右侧标题和“清理已失效”
 * 按钮都读 selectedServer）。服务已不存在时清空选中，避免操作到已删除的服务。
 */
const reconcileSelectedServer = () => {
  const current = selectedServer.value
  if (!current) return
  const fresh = servers.value.find((item: any) => item.id === current.id)
  if (fresh) {
    selectedServer.value = fresh
    return
  }
  selectedServer.value = null
  selectedServerUsage.value = null
  showAgentUsageDrawer.value = false
  tools.value = []
  selectedToolIds.value = new Set()
  toolsRequestSeq += 1
}

const isSelectedServerEnabled = computed(() => Number(selectedServer.value?.enabled_status) === 1)
const canManageSelectedTools = computed(() => canSave.value && isSelectedServerEnabled.value)
const canManageTool = (tool: any) => canManageSelectedTools.value && tool?.is_available !== false

const isAllSelected = computed(() => {
  const selectableTools = tools.value.filter(tool => tool.is_available !== false)
  return selectableTools.length > 0 && selectedToolIds.value.size === selectableTools.length
})

const toggleSelectAll = () => {
  if (!canManageSelectedTools.value) return
  if (isAllSelected.value) {
    selectedToolIds.value.clear()
  } else {
    tools.value
      .filter(tool => tool.is_available !== false)
      .forEach(tool => selectedToolIds.value.add(tool.id))
  }
}

const toggleSelectTool = (id: string) => {
  if (!canManageSelectedTools.value) return
  if (selectedToolIds.value.has(id)) {
    selectedToolIds.value.delete(id)
  } else {
    selectedToolIds.value.add(id)
  }
}

/** 批量操作条上的「取消选择」：整体替换 Set，确保依赖选中集合的 UI 同步刷新 */
const clearToolSelection = () => {
  selectedToolIds.value = new Set()
}

const batchUpdating = ref(false)

const batchUpdateStatus = async (published: boolean) => {
  if (batchUpdating.value) return
  const targetServerId = selectedServer.value?.id
  const ids = tools.value
    .filter(tool => selectedToolIds.value.has(tool.id) && tool.is_available !== false)
    .map(tool => tool.id)
  if (!canManageSelectedTools.value || ids.length === 0) return

  batchUpdating.value = true
  try {
    // 并行请求里部分失败是常态（并发上限、单个工具被远端删除），不能因为一个失败
    // 就丢掉其余成功结果、也不刷新界面。allSettled + 统一刷新。
    const results = await Promise.allSettled(
      ids.map(id => axios.put(`/api/portal/mcp/tools/${id}/publish?published=${published}`))
    )
    const failed = results.filter(item => item.status === 'rejected').length
    const succeeded = ids.length - failed
    if (failed > 0) {
      showToast(`已${published ? '发布' : '下线'} ${succeeded} 个，${failed} 个失败`, 'warning')
    } else {
      showToast(`成功${published ? '发布' : '下线'} ${ids.length} 个工具`, 'success')
    }
    if (targetServerId) {
      fetchTools(targetServerId)
      fetchServerUsage(targetServerId).then((usage) => {
        if (selectedServer.value?.id === targetServerId) selectedServerUsage.value = usage
      })
      fetchServers()
    }
    selectedToolIds.value.clear()
  } finally {
    batchUpdating.value = false
  }
}

const publishedToolsCount = computed(() => tools.value.filter(tool => tool.is_published && tool.is_available !== false).length)
const isAllToolsUnpublished = computed(() => {
  const availableTools = tools.value.filter(tool => tool.is_available !== false)
  return availableTools.length > 0 && publishedToolsCount.value === 0
})
const isPublishingAllCurrent = ref(false)

const publishAllCurrentServerTools = async () => {
  const targetServerId = selectedServer.value?.id
  if (!targetServerId || !canManageSelectedTools.value) return
  const unpub = tools.value.filter(tool => !tool.is_published && tool.is_available !== false)
  if (unpub.length === 0) return

  isPublishingAllCurrent.value = true
  try {
    const results = await Promise.allSettled(
      unpub.map(tool => axios.put(`/api/portal/mcp/tools/${tool.id}/publish?published=true`))
    )
    const failed = results.filter(item => item.status === 'rejected').length
    if (failed > 0) {
      showToast(`已发布 ${unpub.length - failed} 个，${failed} 个失败`, 'warning')
    } else {
      showToast(`成功发布全部 ${unpub.length} 个工具`, 'success')
    }
    fetchTools(targetServerId)
    fetchServerUsage(targetServerId).then((usage) => {
      if (selectedServer.value?.id === targetServerId) selectedServerUsage.value = usage
    })
    fetchServers()
    selectedToolIds.value.clear()
  } finally {
    isPublishingAllCurrent.value = false
  }
}

// Headers Editing Logic
const headerMode = ref<'simple' | 'advanced'>('simple')
type HeaderPair = {
  key: string
  value: string
  maskedValue?: string
  existing?: boolean
  editing?: boolean
  changed?: boolean
  removed?: boolean
  /**
   * 切到「来自凭据」时把原来的值挪到这里暂存：解绑或切回「自己填」时还原。
   * 以前直接丢掉，用户解绑后得重新写一遍表达式。
   */
  stashValue?: string
  /** 从下拉选「插入上下文属性」后，这一行挂载属性选择器 */
  contextPickerOpen?: boolean
  /** 用户显式点过「清空值」：保存时该 Header 会被删除 */
  cleared?: boolean
}

const headerPairs = ref<HeaderPair[]>([{ key: '', value: '', editing: true }])
const authHeadersTouched = ref(false)
const authorizationEnabled = ref(false)
const authorizationEditing = ref(false)
const authorizationToken = ref('')
const hasSavedAuthorizationToken = ref(false)
// 编辑态记录已保存地址：地址未变时连接测试可复用已保存凭据，地址变更后必须重新输入 Token。
const savedSseUrl = ref('')

const verifyReusesSavedAuth = computed(() => (
  isEditing.value
  && Boolean(editingId.value)
  && Boolean(savedSseUrl.value)
  && newServer.value.sse_url.trim() === savedSseUrl.value
))

const verifyAddressChanged = computed(() => (
  isEditing.value
  && Boolean(editingId.value)
  && Boolean(savedSseUrl.value)
  && newServer.value.sse_url.trim() !== savedSseUrl.value
))

const clearPendingAuthBinding = () => {
  if (editingId.value) return
  if ('header:Authorization' in pendingBindings.value) {
    const next = { ...pendingBindings.value }
    delete next['header:Authorization']
    pendingBindings.value = next
  }
  mcpBinding.value = null
  mcpBindingSecretId.value = null
  mcpBindingPicked.value = null
  mcpBindingValuePath.value = ''
  mcpBindingNeedsField.value = false
}

const updateAuthorizationEnabled = (enabled: boolean) => {
  authorizationEnabled.value = enabled
  if (enabled) {
    authorizationEditing.value = !isEditing.value || !hasSavedAuthorizationToken.value
  } else {
    authorizationEditing.value = false
    authorizationToken.value = ''
    clearPendingAuthBinding()
  }
}

const startAuthorizationEdit = () => {
  authorizationEditing.value = true
  authorizationToken.value = ''
}

const cancelAuthorizationEdit = () => {
  authorizationEditing.value = false
  authorizationToken.value = ''
}

const handleAuthorizationInput = (event: Event) => {
  authorizationToken.value = (event.target as HTMLInputElement).value
}

// ── 凭据中心的凭据（覆盖固定 Token）────────────────────────────────────
//
// MCP 的 `fixed_token` 是服务级单值：管理员配一个，全平台共用。这里让每个用户
// 绑自己的——**绑定优先于 fixed_token**（`apply_mcp_bindings` 里覆盖，不是只补空位）。
//
// 保存绑定是独立动作，不跟着表单提交：绑定的消费者是 `mcp_server` + 服务 id，
// 服务还没入库就没有可绑的对象，所以只在编辑态出现。
/** 鉴权来源：固定 Token（服务级默认值）或来自凭据中心（每人用自己的）。 */
const authSource = ref<'token' | 'credential'>('token')

watch(authSource, (mode) => {
  if (mode === 'token') {
    clearPendingAuthBinding()
  }
  if (
    mode === 'token'
    && authorizationEnabled.value
    && (!isEditing.value || !hasSavedAuthorizationToken.value)
  ) {
    authorizationEditing.value = true
  }
})

/** 一个参数的三种值来源 */
type ParamSource = 'model' | 'cred' | 'rule' | 'context'

type HeaderBinding = {
  /** 规则行没有具体凭据，这里为空串（不是 null：调用方到处要 string） */
  secret_id: string
  secret_key: string
  secret_name: string
  /** 绑定还在，但凭据可能已被停用/过期 —— 界面要标出来 */
  secret_status?: string
  /** ``fixed``（绑死一条）/ ``rule``（按规则定位）。规则行没有 secret_id */
  strategy?: string
  /** 规则原文，编辑时回填 */
  rule?: LocatorRule | null
  /** 规则的一句话摘要，列表与 chip 用 */
  rule_summary?: string | null
  /** 只取凭据的某个字段时给路径；空串 = 整段。结构化凭据必须给 */
  value_path?: string
  /** text | json —— 列表里要标出「结构化 · 模板名」 */
  value_format?: string
  value_template?: string | null
  /**
   * user | system。重开弹窗时靠它判断「这条绑定是不是只对我生效」，
   * 不带回的话提示会消失，用户以为配的是全平台共用的。
   */
  owner_scope?: string
  /**
   * 后端该条绑定实际落库的是全局层（true）还是本人层（false）。
   * 平台 MCP 上选个人凭据会被后端降级为 is_global=false，解绑时必须回传
   * 这条记录真实的 is_global，否则传 true 会删除 0 行导致永远解不掉。
   */
  is_global?: boolean
  /**
   * 多值配法的组标识。有值说明这条规则是「多值凭据」一次保存生成的
   * （N 个参数共用同一条规则、各取不同字段），不是单值页逐条配的。
   */
  binding_group_id?: string | null
  /** 同组共有几个槽位，界面要说清「统一管理（5 个参数）」 */
  binding_group_size?: number
}

const bindingIssue = (binding: HeaderBinding | null): string => {
  if (!binding || !binding.secret_status || binding.secret_status === 'active') return ''
  if (binding.secret_status === 'disabled') return '凭据已停用'
  if (binding.secret_status === 'expired') return '凭据已过期'
  return '凭据不可用'
}
const headerBindings = ref<Record<string, HeaderBinding>>({})

/**
 * 同一槽位的**规则**绑定单独存一份。
 *
 * 规则与固定凭据是两条独立记录（唯一索引 `uk_binding_slot_strategy` 含
 * strategy），可以并存：规则负责按入参定位，固定那条是
 * ``on_miss=fallback_fixed`` 的回退目标。两者都塞进 `headerBindings[slot]`
 * 的话，后遍历到的那条会盖掉前一条——规则或回退目标必然有一个「消失」，
 * 表现就是「刚配完，重新打开又变成未配」。
 */
const slotRules = ref<Record<string, HeaderBinding>>({})

/**
 * 新建态选的凭据。
 *
 * 绑定是 ``(consumer_id, slot)`` 维度的，而新建向导里服务还没有 id——以前干脆
 * 把「来自凭据中心」整个藏掉，只让用固定 Token。这等于逼用户先存一遍空配置再
 * 回来改。现在把选择先挂在这里，保存拿到 id 后再补写。
 */
const pendingBindings = ref<Record<string, HeaderBinding>>({})

/** 某个 header 名的绑定；槽位约定是 ``header:<名称>``。未保存的也算。 */
const bindingOfHeader = (key: string): HeaderBinding | null =>
  headerBindings.value[`header:${key.trim()}`] || pendingBindings.value[`header:${key.trim()}`] || null

/* ── Header 值里的「上下文属性」表达式 ────────────────────────────────
 * 判定与状态迁移都在 `@/utils/mcpHeaderRows` 里（纯函数、有行为测试）；
 * 这里只负责把它们接到响应式状态、DOM 光标和 toast 上。
 */

/** 把选中的属性写进值框：整值只有占位符时替换，否则插到光标处。 */
const insertHeaderContextVar = (index: number, expr: string) => {
  const pair = headerPairs.value[index]
  if (!pair || !expr) return
  // 与凭据绑定互斥：同一个 Header 既解密凭据又注入上下文属性，谁说了算没有答案。
  if (bindingOfHeader(pair.key)) return
  const el = document.querySelector<HTMLInputElement>(`[data-header-value-index="${index}"]`)
  const plan = planContextInsertion(
    pair.value,
    expr,
    el ? { start: el.selectionStart, end: el.selectionEnd } : null,
  )
  pair.value = plan.value
  pair.changed = true
  authHeadersTouched.value = true
  // 光标落到插入内容之后（替换模式下就是末尾），方便继续拼
  void nextTick(() => {
    const next = document.querySelector<HTMLInputElement>(`[data-header-value-index="${index}"]`)
    if (!next) return
    next.focus()
    next.setSelectionRange(plan.caret, plan.caret)
  })
}

/** 点值区解锁编辑：已保存行的回显是掩码或表达式，只有纯表达式能安全预填。 */
const unlockHeaderValue = (index: number) => {
  const pair = headerPairs.value[index]
  if (!pair) return
  const plan = planHeaderUnlock(pair, Boolean(bindingOfHeader(pair.key)))
  if (!plan) return
  if (plan.prefill !== null) pair.value = plan.prefill
  pair.editing = true
}

/** 切回「自己填」：绑着凭据就先解绑（并还原暂存值），否则只是解锁输入框。 */
/** 组件侧薄包装：把「这一行绑没绑凭据」喂给纯函数；状态机本身在 utils 里。 */
const headerSourceOf = (pair: HeaderPair): HeaderSource =>
  resolveHeaderSource(pair, Boolean(bindingOfHeader(pair.key)))

const headerSourceToManual = (index: number) => {
  const pair = headerPairs.value[index]
  if (!pair) return
  if (bindingOfHeader(pair.key)) {
    void unbindHeaderCredential(index)
    return
  }
  pair.editing = true
}

/** 打开属性选择器（凭据态先解绑，避免两个来源同时生效）。 */
const headerSourceInsertContext = (index: number) => {
  const pair = headerPairs.value[index]
  if (!pair) return
  if (bindingOfHeader(pair.key)) {
    void unbindHeaderCredential(index).then(() => openHeaderContextPicker(index))
    return
  }
  // 用 unlockHeaderValue：未解锁的行会先把回显里的纯表达式预填进输入框，
  // 再走插入就成了「替换」；直接 editing = true 会让输入框是空的，等于新建。
  unlockHeaderValue(index)
  openHeaderContextPicker(index)
}

const openHeaderContextPicker = (index: number) => {
  headerPairs.value.forEach((item, i) => {
    item.contextPickerOpen = i === index
  })
}

const closeHeaderContextPicker = (index: number) => {
  const pair = headerPairs.value[index]
  if (pair) pair.contextPickerOpen = false
}

/** 清空当前值：只清内容不删行，也不动绑定（绑着凭据时菜单项是灰的）。 */
const clearHeaderValue = (index: number) => {
  const pair = headerPairs.value[index]
  if (!pair) return
  pair.value = ''
  pair.stashValue = ''
  pair.maskedValue = ''
  pair.editing = true
  pair.changed = true
  // 显式删除意图：plan 只认这个标记，其它"碰巧为空"的情况不会动库里的值
  pair.cleared = true
  authHeadersTouched.value = true
}

/** 解绑凭据：立即落库（编辑态走接口，新建态删草稿绑定），并还原切换前暂存的值。 */
const unbindHeaderCredential = async (index: number) => {
  const pair = headerPairs.value[index]
  if (!pair) return false
  const name = String(pair.key || '').trim()
  if (!name) return false
  const slot = `header:${name}`
  if (editingId.value) {
    try {
      await writeBinding(slot, null)
      await loadMcpBinding()
    } catch (e: any) {
      showToast(e?.response?.data?.detail || e?.message || '解绑失败', 'error')
      return false
    }
  } else if (slot in pendingBindings.value) {
    const next = { ...pendingBindings.value }
    delete next[slot]
    pendingBindings.value = next
  }
  // 还原/保持的判定在 utils：存量绑定没有 stash，绝不能因此置 changed
  // （否则保存时「编辑态 + 空值」会被当成删除意图，把库里那条 Header 静默删掉）
  const plan = planHeaderUnbind(pair)
  pair.stashValue = plan.stashValue
  if (plan.restored) {
    pair.value = plan.value
    pair.editing = true
    pair.changed = plan.changed
    authHeadersTouched.value = true
  } else {
    pair.editing = false
  }
  showToast(
    plan.restored
      ? `已解绑 ${name}，原来的值已还原`
      : `已解绑 ${name}，库里的原值保持不变（点值区可修改）`,
    'success',
  )
  return true
}

/** 绑凭据成功时把当前值挪进 stash：解绑后能原样还原，不再当作配置写进库里。 */
const stashHeaderValueForBinding = (name: string) => {
  const target = String(name || '').trim()
  const pair = headerPairs.value.find((item) => item.key.trim() === target)
  if (!pair) return
  const plan = planHeaderBindingStash(pair)
  if (plan.changed && !pair.changed) {
    pair.changed = true
    authHeadersTouched.value = true
  }
  pair.value = plan.value
  pair.stashValue = plan.stashValue
  pair.editing = plan.editing
}

/** 正在为哪个「其他 Header」挑凭据；非空时显示绑定弹窗。 */
const headerBindSlot = ref<string | null>(null)
const headerBindSecretId = ref<string | null>(null)
/** 选中的凭据：带形态信息，新建态记账才不会丢掉「结构化 / 模板」 */
type PickedSecret = {
  id: string
  secret_key: string
  /** user | system：平台级服务上选个人凭据只有本人能用，要就地提示 */
  owner_scope?: string
  value_format?: string
  value_template?: string | null
}
// 缺了 value_format / value_template，新建态那个绿框里就看不出是结构化凭据
const headerBindPicked = ref<PickedSecret | null>(null)
const headerBindBusy = ref(false)
const headerBindError = ref('')
/** 只取凭据的某个字段（结构化凭据必填） */
const headerBindValuePath = ref('')
const headerBindNeedsField = ref(false)

const mcpBindingSecretId = ref<string | null>(null)
const mcpBinding = ref<{
  secret_key: string
  secret_name: string
  /** 取哪个字段 / 什么形态：列表上要标出来，否则不知道 Authorization 里填的是什么 */
  value_format?: string
  value_template?: string | null
  value_path?: string
} | null>(null)
const mcpBindingBusy = ref(false)
const mcpBindingError = ref('')
const mcpBindingPicked = ref<PickedSecret | null>(null)
/** 只取凭据的某个字段（结构化凭据必填） */
const mcpBindingValuePath = ref('')
const mcpBindingNeedsField = ref(false)

/**
 * 「平台级服务 + 你自己的凭据 = 只有你能用」。
 *
 * `isGlobalBinding` 为真说明这是平台级消费者，绑定默认是全局的；此时选中
 * 个人凭据，后端会把它降级成本人绑定——别人调用时拿到的仍是「未绑定」。
 * 这个落差要在选中那一刻说清楚。
 */
const mcpPersonalScopeNotice = computed(() => {
  if (!isGlobalBinding.value) return ''
  const item = mcpBindingSecretId.value ? mcpBindingPicked.value : null
  if (!item || item.owner_scope !== 'user') return ''
  return '这是你自己的凭据，绑定只对你生效：别人调用这个服务时拿不到值。要让每人用自己的账号，请改用「按规则匹配」。'
})

const paramPersonalScopeNotice = computed(() => {
  // 个人 MCP 上绑自己的凭据是正常的（canSave 对 scope=personal 直接放行，
  // 个人中心也能进这个弹窗），只有平台级工具才需要提醒「别人拿不到」
  if (!isGlobalBinding.value) return ''
  const item = paramBindSecretId.value ? paramBindPicked.value : null
  if (!item || item.owner_scope !== 'user') return ''
  return '这是你自己的凭据，绑定只对你生效：别人调用这个工具时这个参数拿不到值。要让每人用自己的账号，请改用「按规则匹配」。'
})

const headerPersonalScopeNotice = computed(() => {
  if (!isGlobalBinding.value) return ''
  const item = headerBindSecretId.value ? headerBindPicked.value : null
  if (!item || item.owner_scope !== 'user') return ''
  return '这是你自己的凭据，绑定只对你生效：别人调用这个服务时拿不到值。'
})

async function loadMcpBinding() {
  mcpBindingSecretId.value = null
  mcpBinding.value = null
  mcpBindingPicked.value = null
  mcpBindingError.value = ''
  // 字段路径也要清：它是「上一条凭据」的东西，切到另一个服务后还在，
  // 下一次保存就会带着它——单值凭据会被后端判成「没有可选字段」直接 400。
  mcpBindingValuePath.value = ''
  mcpBindingNeedsField.value = false
  // 先清空再请求：请求失败时 catch 什么也不做，如果留着上一条服务的绑定表，
  // 界面会把「服务 A 的凭据」当成「服务 B 的绑定」显示，解绑还会带着 A 的
  // is_global 去删 B 的绑定（可能删掉全平台那一条）。
  headerBindings.value = {}
  slotRules.value = {}
  if (!editingId.value) {
    // 从「编辑服务 A」跳到「添加」时，新向导不能显示 A 的 header 绑定
    return
  }
  try {
    const requestedId = editingId.value
    const res = await axios.get('/api/portal/secrets/bindings', {
      params: { consumer_type: 'mcp_server', consumer_id: requestedId },
    })
    // 编辑 A 的过程中切到 B，A 的响应晚到会盖掉 B 的绑定
    if (editingId.value !== requestedId) return
    const map: Record<string, HeaderBinding> = {}
    const rules: Record<string, HeaderBinding> = {}
    // 全局层在前、个人层在后：同一槽位同时存在全局与个人绑定时，让个人层稳定覆盖全局层（与运行时优先级一致）
    const sortedRows = [...(res.data?.data || [])].sort(
      (a: any, b: any) => (a?.is_global ? 0 : 1) - (b?.is_global ? 0 : 1),
    )
    for (const row of sortedRows) {
      // 平台 MCP：管理员设的全局绑定要算「已绑定」，别人的个人绑定看不见。
      // 个人 MCP：只有自己绑的才算——这里的「全局」对它没有意义。
      if (!row.bound_by_me && !(isGlobalBinding.value && row.is_global)) continue
      const entry: HeaderBinding = {
        secret_id: row.secret_id || '',
        secret_key: row.secret_key || '',
        secret_name: row.secret_name || '',
        secret_status: row.secret_status,
        strategy: row.strategy || 'fixed',
        rule: withRulePath(row.rule, row.value_path),
        rule_summary: row.rule_summary || null,
        value_path: row.value_path || '',
        // 缺了它，后面 `mcpBindingPicked = { ..., owner_scope: hit.owner_scope }`
        // 和 `openHeaderBind` 拿到的永远是 undefined，「只对你生效」的提示不出现。
        owner_scope: row.owner_scope,
        is_global: Boolean(row.is_global),
        value_format: row.value_format || 'text',
        value_template: row.value_template || null,
        binding_group_id: row.binding_group_id || null,
        binding_group_size: row.binding_group_size || 0,
      }
      // 规则行单独放：同槽位还能有一条固定凭据（规则未命中时的回退目标），
      // 混在一张表里会互相覆盖，见 slotRules 的注释。
      if ((row.strategy || 'fixed') === 'rule') rules[row.slot] = entry
      else map[row.slot] = entry
    }
    headerBindings.value = map
    slotRules.value = rules
    const hit = map['header:Authorization']
    if (hit) {
      mcpBindingSecretId.value = hit.secret_id
      mcpBinding.value = {
        secret_key: hit.secret_key,
        secret_name: hit.secret_name,
        value_format: hit.value_format,
        value_template: hit.value_template,
        value_path: hit.value_path || '',
      }
      mcpBindingPicked.value = {
        id: hit.secret_id,
        secret_key: hit.secret_key,
        // 同 headerBindPicked：提示要靠它判断「是不是只对我生效」
        owner_scope: hit.owner_scope,
        value_format: hit.value_format,
        value_template: hit.value_template,
      }
      mcpBindingValuePath.value = hit.value_path || ''
      // 仅凭据绑定、没有固定 Token 的服务在 openEditModal 时 authorization_configured 为 false；
      // 回显出 Authorization 开启并落在「来自凭据中心」，才能看见当前生效绑定并继续编辑。
      authorizationEnabled.value = true
      authSource.value = 'credential'
    }
  } catch {
    // 拿不到绑定不该挡住编辑 MCP 服务，按「没绑」显示
  }
}

/**
 * 写一条绑定（或解除）。两个入口共用，槽位不同。
 *
 * ``valuePath``：只取凭据的某个字段。MCP 的 Header 值不在这个页面编辑，
 * 所以「取哪一部分」只能靠绑定记录表达。
 */
async function writeBinding(
  slot: string,
  secretId: string | null,
  valuePath = '',
  targetIsGlobal?: boolean,
  /** 该 Header 原本是 {user.xxx} 上下文属性，本次绑定要顺带把它清掉 */
  replaceContextHeader = false,
) {
  // 新建态：还没 id，无法落库。调用方负责写进 pendingBindings。
  if (!editingId.value) return null
  if (!secretId) {
    const resolvedIsGlobal =
      typeof targetIsGlobal === 'boolean'
        ? targetIsGlobal
        : (typeof headerBindings.value[slot]?.is_global === 'boolean'
            ? headerBindings.value[slot].is_global
            : isGlobalBinding.value)
    return axios.delete('/api/portal/secrets/bindings', {
      data: {
        consumer_type: 'mcp_server',
        consumer_id: editingId.value,
        slot,
        is_global: resolvedIsGlobal,
      },
    })
  }
  return axios.post('/api/portal/secrets/bindings', {
    secret_id: secretId,
    consumer_type: 'mcp_server',
    consumer_id: editingId.value,
    slot,
    is_global: isGlobalBinding.value,
    value_path: valuePath,
    replace_context_header: replaceContextHeader,
  })
}

async function saveMcpBinding() {
  // 结构化凭据没选字段就保存，注进去的是一整段 JSON——调用方必错
  if (mcpBindingSecretId.value && mcpBindingNeedsField.value && !mcpBindingValuePath.value) {
    mcpBindingError.value = '这条凭据是结构化的，请先选择要取用的字段'
    return
  }
  mcpBindingBusy.value = true
  mcpBindingError.value = ''

  // 新建态：先记着，等保存服务拿到 id 再补写（见 flushPendingBindings）
  if (!editingId.value) {
    const picked = mcpBindingSecretId.value ? mcpBindingPicked.value : null
    const next = { ...pendingBindings.value }
    if (picked) {
      next['header:Authorization'] = {
        secret_id: picked.id,
        secret_key: picked.secret_key,
        secret_name: mcpBinding.value?.secret_name || picked.secret_key,
        value_path: mcpBindingValuePath.value,
        owner_scope: picked.owner_scope,
        value_format: picked.value_format,
        value_template: picked.value_template,
      }
      // 本地回显也要带：新建未保存时界面上那个绿框读的是 mcpBinding
      mcpBinding.value = {
        secret_key: picked.secret_key,
        secret_name: picked.secret_key,
        value_format: picked.value_format,
        value_template: picked.value_template,
        value_path: mcpBindingValuePath.value,
      }
      authSource.value = 'credential'
      showToast('已选中凭据，保存后会绑定到这条服务', 'success')
    } else {
      delete next['header:Authorization']
      mcpBinding.value = null
      authSource.value = 'token'
      showToast('已取消凭据，将使用固定 Token', 'success')
    }
    pendingBindings.value = next
    mcpBindingBusy.value = false
    return
  }

  try {
    if (!mcpBindingSecretId.value) {
      const res = await writeBinding('header:Authorization', null)
      const removed = Number(res?.data?.data?.removed ?? 1)
      if (removed === 0) {
        showToast('未找到可解除的绑定，已刷新最新状态', 'warning')
      } else {
        mcpBinding.value = null
        mcpBindingPicked.value = null
        authSource.value = 'token'
        showToast('已解除凭据绑定', 'success')
      }
    } else {
      const picked = mcpBindingPicked.value
      if (!picked) throw new Error('请选择凭据')
      await writeBinding('header:Authorization', picked.id, mcpBindingValuePath.value)
      authSource.value = 'credential'
      showToast('已绑定，调用将使用这条凭据', 'success')
    }
    await loadMcpBinding()
  } catch (e: any) {
    mcpBindingError.value = e?.response?.data?.detail || e?.message || '保存绑定失败'
  } finally {
    mcpBindingBusy.value = false
  }
}

function openHeaderBind(key: string) {
  const name = key.trim()
  if (!name) {
    // 槽位是「header:<名称>」，没有名称就没有可绑的对象。以前这里直接 return，
    // 点了钥匙什么都不发生，看起来像按钮坏了。
    showToast('先填写这个 Header 的名称，再绑定凭据', 'warning')
    return
  }
  headerBindSlot.value = name
  const existing = bindingOfHeader(name)
  headerBindSecretId.value = existing?.secret_id || null
  headerBindValuePath.value = existing?.value_path || ''
  headerBindNeedsField.value = false
  // 形态必须一起带上：新建态下重开这个弹窗、不换凭据直接点保存时，
  // saveHeaderBind 会拿 picked 的字段写进 pendingBindings——缺了就等于
  // 把已经选好的「结构化 + 模板」洗成一条裸标识。
  headerBindPicked.value = existing
    ? {
        id: existing.secret_id,
        secret_key: existing.secret_key,
        owner_scope: existing.owner_scope,
        value_format: existing.value_format,
        value_template: existing.value_template,
      }
    : null
  headerBindError.value = ''
}

function onMcpBindingFieldsLoaded(info: { format: string; fields: { name: string }[] }) {
  mcpBindingNeedsField.value = info.format === 'json' && info.fields.length > 0
}

function onHeaderBindFieldsLoaded(info: { format: string; fields: { name: string }[] }) {
  headerBindNeedsField.value = info.format === 'json' && info.fields.length > 0
}

function onParamBindFieldsLoaded(info: { format: string; fields: { name: string }[] }) {
  paramBindNeedsField.value = info.format === 'json' && info.fields.length > 0
}

function onParamBindPicked(item: PickedSecret | null) {
  paramBindPicked.value = item
  // 换凭据就清掉上一个凭据的字段路径
  if (item?.id !== paramBindSecretId.value) paramBindValuePath.value = ''
}

function onHeaderBindPicked(item: PickedSecret | null) {
  headerBindPicked.value = item
  // 换凭据就清掉上一个凭据的字段路径：字段名在另一条凭据里通常不存在
  if (item?.id !== headerBindSecretId.value) headerBindValuePath.value = ''
}

async function saveHeaderBind() {
  if (!headerBindSlot.value) return
  if (headerBindSecretId.value && headerBindNeedsField.value && !headerBindValuePath.value) {
    headerBindError.value = '这条凭据是结构化的，请先选择要取用的字段'
    return
  }
  headerBindBusy.value = true
  headerBindError.value = ''

  // 新建态：同样是先记着，保存服务后再补写
  if (!editingId.value) {
    const slot = `header:${headerBindSlot.value}`
    const picked = headerBindSecretId.value ? headerBindPicked.value : null
    const next = { ...pendingBindings.value }
    if (picked) {
      next[slot] = {
        secret_id: picked.id,
        secret_key: picked.secret_key,
        secret_name: picked.secret_key,
        value_path: headerBindValuePath.value,
        owner_scope: picked.owner_scope,
        value_format: picked.value_format,
        value_template: picked.value_template,
      }
      // 值挪进 stash：解绑时还原，也别让残留表达式跟着配置写进库
      stashHeaderValueForBinding(String(headerBindSlot.value))
      showToast(
        `已为 ${headerBindSlot.value} 选中凭据，保存后生效`,
        'success',
      )
    } else {
      delete next[slot]
      showToast('已取消该 Header 的凭据', 'success')
    }
    pendingBindings.value = next
    headerBindSlot.value = null
    headerBindBusy.value = false
    return
  }

  try {
    const picked = headerBindSecretId.value ? headerBindPicked.value : null
    // 这一行原本是 {user.xxx} 上下文属性时必须告诉后端「我要换来源」：
    // 界面上清空只是草稿，库里还是表达式，后端按库里状态会拒掉绑定。
    const bindTarget = headerPairs.value.find(
      (item) => item.key.trim() === String(headerBindSlot.value || '').trim(),
    )
    const replaceContextHeader = Boolean(bindTarget && headerSourceOf(bindTarget) === 'context')
    const res = await writeBinding(
      `header:${headerBindSlot.value}`,
      picked?.id || null,
      headerBindValuePath.value,
      undefined,
      replaceContextHeader && Boolean(picked),
    )
    if (picked) {
      stashHeaderValueForBinding(String(headerBindSlot.value))
      showToast(
        `已为 ${headerBindSlot.value} 绑定凭据`,
        'success',
      )
    } else if (Number(res?.data?.data?.removed ?? 1) === 0) {
      showToast('未找到可解除的绑定，已刷新最新状态', 'warning')
    } else {
      showToast('已解除绑定', 'success')
    }
    headerBindSlot.value = null
    await loadMcpBinding()
  } catch (e: any) {
    headerBindError.value = e?.response?.data?.detail || e?.message || '保存绑定失败'
  } finally {
    headerBindBusy.value = false
  }
}

function syncPendingAuthFromPicker() {
  if (editingId.value || authSource.value !== 'credential') return
  const next = { ...pendingBindings.value }
  const picked = mcpBindingSecretId.value ? mcpBindingPicked.value : null
  if (!picked) {
    if ('header:Authorization' in next) {
      delete next['header:Authorization']
      pendingBindings.value = next
      mcpBinding.value = null
    }
    return
  }
  if (mcpBindingNeedsField.value && !mcpBindingValuePath.value) return
  next['header:Authorization'] = {
    secret_id: picked.id,
    secret_key: picked.secret_key,
    secret_name: mcpBinding.value?.secret_name || picked.secret_key,
    value_path: mcpBindingValuePath.value,
    owner_scope: picked.owner_scope,
    value_format: picked.value_format,
    value_template: picked.value_template,
  }
  pendingBindings.value = next
  mcpBinding.value = {
    secret_key: picked.secret_key,
    secret_name: picked.secret_key,
    value_format: picked.value_format,
    value_template: picked.value_template,
    value_path: mcpBindingValuePath.value,
  }
}

function onMcpBindingPicked(item: PickedSecret | null) {
  mcpBindingPicked.value = item
  // 换凭据就清掉上一个凭据的字段路径：字段名在另一条凭据里通常不存在
  if (item?.id !== mcpBindingSecretId.value) mcpBindingValuePath.value = ''
  if (!editingId.value && !item) syncPendingAuthFromPicker()
}

watch(editingId, () => void loadMcpBinding(), { immediate: true })

const addHeaderPair = () => {
  // 新行直接可编辑：以前要再点一下「编辑」才出现输入框
  headerPairs.value.push({ key: '', value: '', editing: true })
}

const removeHeaderPair = (index: number) => {
  const pair = headerPairs.value[index]
  if (pair && bindingOfHeader(pair.key)) {
    // 删行不会删绑定（绑定在另一张表）。以后有人再加一个同名 Header，旧绑定会
    // 静默复活——所以至少要说一声，别让人以为「删了行就连绑定一起没了」。
    showToast(
      `${pair.key} 的凭据绑定仍然保留；重新添加同名 Header 会继续用它，需要一并解除请先「解绑凭据」`,
      'warning',
    )
  }
  if (pair?.existing) {
    pair.removed = true
    pair.changed = true
    pair.editing = false
    return
  }
  const removedKey = pair?.key?.trim()
  if (removedKey && !editingId.value) {
    const slot = `header:${removedKey}`
    if (slot in pendingBindings.value) {
      const next = { ...pendingBindings.value }
      delete next[slot]
      pendingBindings.value = next
    }
  }
  headerPairs.value.splice(index, 1)
  if (headerPairs.value.length === 0) addHeaderPair()
}





const restoreHeaderPair = (index: number) => {
  const pair = headerPairs.value[index]
  if (!pair) return
  pair.removed = false
  pair.changed = false
}

const newServer = ref({
  server_name: '',
  remark: '',
  group_name: '',
  sse_url: '',
  auth_headers: '{}',
  enabled_status: 1,
  credential_mode: 'static' as 'static' | 'fixed_token_signed_user',
  user_assertion_enabled: false,
  user_assertion_header: 'X-Nanzi-User-Assertion',
  user_assertion_audience: '',
  user_assertion_key_id: '',
  user_assertion_issuer: 'nanzi-platform',
})

/**
 * 开关已打开但库里还没有这份配置：签名私钥要等保存时才生成，
 * 此时探测请求无法签发断言，必须提供「先保存」的入口。
 */
const userAssertionPendingSave = computed(() => {
  if (!newServer.value.user_assertion_enabled) return false
  return !isEditing.value || !savedUserAssertionEnabled.value
})

const buildServerPayload = (server: any) => {
  const isFormPayload = isEditing.value || server === newServer.value
  const payload: Record<string, any> = {
    ...server,
    scope: props.scope,
    credential_mode: server.credential_mode || 'static',
    user_assertion_enabled: Boolean(server.user_assertion_enabled),
    user_assertion_header: server.user_assertion_header || 'X-Nanzi-User-Assertion',
    user_assertion_audience: server.user_assertion_audience || null,
    user_assertion_key_id: server.user_assertion_key_id || null,
    user_assertion_issuer: server.user_assertion_issuer || 'nanzi-platform',
  }

  if (isFormPayload) {
    payload.authorization_enabled = authorizationEnabled.value
    if (authorizationEnabled.value) {
      payload.auth_source = authSource.value
    }
    if (
      authorizationEnabled.value
      && authSource.value === 'token'
      && authorizationEditing.value
      && authorizationToken.value.trim()
    ) {
      payload.fixed_token = authorizationToken.value.trim()
    }

    // 「其他 Header」统一走纯函数：新建态取 headers，编辑态取 patch。
    const authPlan = planMcpAuthHeaders(
      headerPairs.value,
      (name) => Boolean(bindingOfHeader(name)),
    )

    if (isEditing.value) {
      delete payload.auth_headers
      // 只绑凭据、不填值的行也会出现在 patch 里（值为空串）：运行时注入循环
      // 只遍历服务配置中已存在的 Header 名，名字不在配置里绑定就永远查不到。
      if (Object.keys(authPlan.patch).length) payload.auth_headers_patch = authPlan.patch
    } else if (headerMode.value === 'simple') {
      payload.auth_headers = JSON.stringify(authPlan.headers, null, 2)
    } else {
      try {
        const advancedHeaders = JSON.parse(newServer.value.auth_headers || '{}')
        if (advancedHeaders && typeof advancedHeaders === 'object' && !Array.isArray(advancedHeaders)) {
          Object.keys(advancedHeaders).forEach((key) => {
            if (isAuthorizationHeader(key)) delete advancedHeaders[key]
          })
        }
        payload.auth_headers = JSON.stringify(advancedHeaders || {}, null, 2)
      } catch {
        payload.auth_headers = '{}'
      }
    }
  } else if (isEditing.value && !authHeadersTouched.value) {
    // 兼容其他调用方：编辑时未修改认证区域，后端保留原配置。
    delete payload.auth_headers
  }
  return payload
}

/**
 * 「其他 Header」的帮助文案：这块的规则多（值来源、上下文注入、中文编码、互斥、巡检），
 * 全铺在表单里会把输入区挤到看不见，收进标题旁的帮助弹框按需展开。
 */
const MCP_HEADER_HELP = [
  'Authorization 是服务级的主认证入口，已单独配置。这里填的是「除它之外」还要随请求一起发的自定义请求头，比如租户、用户、部门这类业务标识。',
  '',
  '【怎么填】',
  '· 名称：Header 名（大小写不敏感），如 X-Tenant。已保存的行不能改名——改名会让已有绑定对不上新名字。',
  '· 值，三种写法可以混用：',
  '  1) 固定值：原样发送，如 prod；',
  '  2) 上下文属性：写 {user.属性}，运行时按当前登录用户展开，如 {user.dept_code}；',
  '  3) 拼接：固定文本 + 属性混写，如 nanzi:{user.id} 会发成 nanzi:7。',
  '',
  '【值来源下拉】',
  '· 自己填：固定值或 {user.属性} 表达式，随表单保存一起提交；',
  '· 插入上下文属性…：从属性列表选，插到光标处；',
  '· 来自凭据…：值由凭据中心提供，运行时才解析，不落库到服务配置；',
  '· 清空值：只清内容不删行，保存后这个 Header 不再发送；',
  '· 解绑凭据：解除绑定，并还原切换来源前暂存的那个值；',
  '· 删除该行：整行删掉（行尾的删除图标是同一个动作）。',
  '',
  '【能用哪些属性】',
  '内置：用户 ID、用户名、真实姓名、邮箱、部门代码、组织全路径、角色。',
  '扩展：用户 extra_data 里展平的字段；password / token / api_key 这类敏感键一律不暴露。',
  '保存时不校验属性名是否存在（扩展字段因人而异），取不到值只在运行时告警。',
  '',
  '【运行时怎么注入】',
  '每次调用该 MCP 前，按「当前登录用户」把 {user.属性} 展开再发送：',
  '· 取不到值 → 跳过这个 Header 并留告警，不会发空串，也不会把 {user.x} 原文发出去；',
  '· 与凭据绑定互斥 → 同一个 Header 只能有一个值来源，绑了凭据就以凭据为准；',
  '· Authorization 不支持占位符 → 那个头由 Token 开关或凭据绑定统一管理。',
  '',
  '【中文等非 ASCII 字符】',
  'HTTP 头只能承载 ASCII，而 {user.real_name}（张三）、{user.org_path}（/总部/研发中心）展开出来是中文。',
  '平台会按 UTF-8 percent-encoding 只编码非 ASCII 字符后发送：张三 → %E5%BC%A0%E4%B8%89，',
  '/总部/研发中心 → /%E6%80%BB%E9%83%A8/%E7%A0%94%E5%8F%91%E4%B8%AD%E5%BF%83（斜杠等 ASCII 符号保持原样）。',
  '对接方需要对该 Header 做一次 URL-decode 才能拿到原文；不 decode 也能收到请求，只是看到的是带百分号的串。',
  '',
  '【后台巡检与探测】',
  '定时巡检没有操作者身份，依赖上下文属性的 Header 会被跳过，巡检结果会标注「仅供参考」；需要准确结果请在页面内手动探测。',
  '',
  '【安全边界】',
  '这些头是明文、可伪造的，只适合做路由、审计、租户隔离。需要防伪造请开启下面的「用户身份传递」，用签名的 X-Nanzi-User-Assertion 表达身份。',
].join('\n')

const authHelp = ref<{ title: string, content: string } | null>(null)
const openAuthHelp = (title: string, content: string) => {
  authHelp.value = { title, content }
}
const closeAuthHelp = () => {
  authHelp.value = null
}

const showPayloadHelp = ref(false)
const payloadFieldRows = [
  { location: 'HTTP Header', field: 'X-Nanzi-User-Assertion', required: '开启时必有', usage: '业务 MCP 读取完整 JWS，并交给验签中间件。' },
  { location: 'HTTP Header', field: 'X-Request-ID', required: '必有', usage: '关联 NanZi 与业务 MCP 两侧日志。' },
  { location: 'JWT Header', field: 'alg', required: '必有', usage: '签名算法，当前为 EdDSA（Ed25519）。' },
  { location: 'JWT Header', field: 'kid', required: '必有', usage: '公钥版本编号；业务方据此从 JWKS 选择公钥。' },
  { location: 'JWT Header', field: 'typ', required: '必有', usage: '令牌类型，当前为 JWT。' },
  { location: 'JWT Payload', field: 'iss', required: '必有', usage: '签发方，固定为 nanzi-platform；校验 iss。' },
  { location: 'JWT Payload', field: 'aud', required: '必有', usage: '目标 MCP，系统按 MCP ID 自动生成；校验 aud。' },
  { location: 'JWT Payload', field: 'sub', required: '必有', usage: '稳定主体标识，格式为 nanzi:user:{user_id}。' },
  { location: 'user_context', field: 'user_id', required: '必有', usage: 'NanZi 用户 ID；业务方用它关联业务用户。' },
  { location: 'user_context', field: 'user_name / real_name', required: '有值时', usage: '登录名和用户姓名，按用户资料有值情况传递。' },
  { location: 'user_context', field: 'dept_code / org_path', required: '有值时', usage: '部门编码和组织路径，按用户资料有值情况传递。' },
  { location: 'custom_attributes', field: '安全扩展 key-value', required: '必有（可为空对象）', usage: '来自用户资料 extra_data 的安全扩展字段，平台自动过滤敏感 key。' },
  { location: 'JWT Payload', field: 'agent_id', required: '必有', usage: '发起本次调用的智能体 ID。' },
  { location: 'JWT Payload', field: 'agent_version_id', required: '有值时', usage: '当前智能体版本 ID。' },
  { location: 'JWT Payload', field: 'agent_name', required: '有值时', usage: '当前智能体名称。' },
  { location: 'JWT Payload', field: 'request_id', required: '必有', usage: '本次 NanZi 请求链路 ID。' },
  { location: 'JWT Payload', field: 'jti', required: '必有', usage: '本次断言唯一 ID；业务方可存储它进行防重放。' },
  { location: 'JWT Payload', field: 'iat / exp', required: '必有', usage: '签发时间和过期时间，默认有效期 60 秒。' },
]
const openPayloadHelp = () => {
  showPayloadHelp.value = true
}
const closePayloadHelp = () => {
  showPayloadHelp.value = false
}

const copiedMcpValue = ref('')
const mcpAudienceValue = computed(() => {
  const serverId = editingId.value || createdServer.value?.id
  return newServer.value.user_assertion_audience || (
    serverId ? `mcp:${serverId}` : '保存后由系统自动生成'
  )
})
const mcpIssuerValue = computed(() => newServer.value.user_assertion_issuer || 'nanzi-platform')
const mcpJwksUrl = computed(() => {
  const serverId = editingId.value || createdServer.value?.id
  if (!serverId) return ''
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return `${origin}/.well-known/nanzi/mcp/${serverId}/jwks.json`
})

const copyMcpValue = async (value: string, label: string) => {
  if (!value || value === '保存后由系统自动生成') {
    showToast('保存 MCP 后才能复制该信息', 'warning')
    return
  }
  const copied = await copyToClipboard(value)
  if (!copied) {
    showToast(`复制${label}失败，请手动复制`, 'error')
    return
  }
  copiedMcpValue.value = label
  showToast(`${label}已复制`, 'success')
  window.setTimeout(() => {
    if (copiedMcpValue.value === label) copiedMcpValue.value = ''
  }, 1600)
}

const copyJwksUrl = () => copyMcpValue(mcpJwksUrl.value, 'JWKS 地址')

const showMcpCodeModal = ref(false)
const mcpCodeLanguage = ref<'python' | 'java'>('python')
const generatedMcpCode = computed(() => {
  const config = {
    audience: mcpAudienceValue.value,
    issuer: mcpIssuerValue.value,
    jwksUrl: mcpJwksUrl.value,
  }
  return mcpCodeLanguage.value === 'java'
    ? buildJavaMcpSample(config)
    : buildPythonMcpSample(config)
})

const openMcpCodeModal = () => {
  if (!mcpJwksUrl.value) {
    showToast('保存 MCP 后才能生成调用模拟代码', 'warning')
    return
  }
  showMcpCodeModal.value = true
}

const copyMcpCode = async () => {
  const copied = await copyToClipboard(generatedMcpCode.value)
  if (copied) showToast(`${mcpCodeLanguage.value === 'python' ? 'Python' : 'Java'} 模拟代码已复制`, 'success')
  else showToast('复制失败，请手动复制模拟代码', 'error')
}

// Sync Header Pairs to JSON string
watch(headerPairs, (newPairs) => {
  if (headerMode.value === 'simple' && !isEditing.value) {
    const obj: Record<string, string> = {}
    newPairs.forEach(p => {
      if (p.key.trim() && !isAuthorizationHeader(p.key)) obj[p.key.trim()] = p.value
    })
    newServer.value.auth_headers = JSON.stringify(obj, null, 2)
  }
}, { deep: true })

// Sync JSON string to Header Pairs
const syncJsonToPairs = () => {
  try {
    const obj = JSON.parse(newServer.value.auth_headers)
    const entries = Object.entries(obj)
    const authorizationEntry = entries.find(([key]) => isAuthorizationHeader(key))
    if (authorizationEntry) {
      authorizationEnabled.value = true
      authorizationEditing.value = true
      authorizationToken.value = String(authorizationEntry[1]).replace(/^Bearer\s+/i, '').trim()
    }
    // editing: true —— 新模板只有编辑态才渲染输入框；不给的话这些行会显示
    // 「空值（保存时忽略）」，而它们其实会正常写进配置并发出去。
    const pairs = entries
      .filter(([key]) => !isAuthorizationHeader(key))
      .map(([k, v]) => ({ key: k, value: String(v), editing: true }))
    headerPairs.value = pairs.length > 0 ? pairs : [{ key: '', value: '', editing: true }]
  } catch (e) {
    console.error("Invalid JSON for headers")
  }
}

const toggleHeaderMode = () => {
  if (headerMode.value === 'advanced') {
    syncJsonToPairs()
    headerMode.value = 'simple'
  } else {
    headerMode.value = 'advanced'
  }
}

let serversRequestSeq = 0

const fetchServers = async () => {
  const seq = ++serversRequestSeq
  loading.value = true
  try {
    const res = await axios.get('/api/portal/mcp/servers', {
      params: { scope: props.scope }
    })
    if (seq !== serversRequestSeq) return
    servers.value = Array.isArray(res.data) ? res.data : []
    reconcileSelectedServer()
    emit('server-count-changed', {
      scope: props.scope,
      count: servers.value.length,
    })
    serversLoaded.value = true
    // 列表刷新后角标是新的，当前服务的工具徽章也要跟着刷新（只读平台页不发 403 请求）
    if (canSave.value && canSyncMcp.value && selectedServer.value?.id) {
      fetchDefinitionChanges(selectedServer.value.id)
    }
    // 从「收到的分享」点「去我的 MCP 看看」时列表可能刚重建，加载完再落选中
    if (pendingFocusServerId && !tryResolvePendingFocus()) {
      settlePendingFocus(false)
    }
  } catch (e) {
    if (seq !== serversRequestSeq) return
    settlePendingFocus(false)
    showToast(getApiErrorMessage(e, '获取 MCP 服务列表失败'), 'error')
  } finally {
    if (seq === serversRequestSeq) loading.value = false
  }
}

/** Echo 测试 MCP 的地址带 /mcp/echo/ 前缀；Token 与 audience 绑定实例，不能分享。 */
const isEchoTestServer = (server: any) =>
  String(server?.sse_url || '').includes('/mcp/echo/')

/** 卡片时间的 tooltip：同步时间 + 探测时间一起给，避免两个时间在界面上打架 */
const probeTimeHint = (server: any): string => {
  const lines: string[] = []
  if (server?.last_sync_at) lines.push(`最近同步：${new Date(server.last_sync_at).toLocaleString()}`)
  if (server?.last_probe_at) {
    lines.push(`最近检查远端定义：${new Date(server.last_probe_at).toLocaleString()}`)
  }
  if (server?.last_probe_error) lines.push(`最近一次探测失败：${server.last_probe_error}`)
  return lines.join('\n')
}

/** 同步时间放完整时间会在窄卡片里挤成一坨：显示相对时间，完整值留给 title */
function formatRelativeTime(value: string | null | undefined, verb = '同步'): string {
  if (!value) return ''
  const ts = new Date(value).getTime()
  if (Number.isNaN(ts)) return ''
  const diff = Date.now() - ts
  if (diff < 60_000) return `刚刚${verb}`
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前${verb}`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前${verb}`
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)} 天前${verb}`
  return `${new Date(ts).toLocaleDateString('zh-CN')} ${verb}`
}

/** 参数名只做展示：坏 schema 不能把整个工具列表的渲染打断 */
function toolParamNames(tool: any): string[] {
  try {
    const schema = typeof tool?.parameter_schema === 'string'
      ? JSON.parse(tool.parameter_schema)
      : tool?.parameter_schema
    const properties = schema?.properties
    return properties && typeof properties === 'object' ? Object.keys(properties) : []
  } catch {
    return []
  }
}

/** 读取某个参数在远端 JSON Schema 中声明的标量类型（自动解包 Optional anyOf/oneOf）。 */
function toolParamType(tool: any, name: string): string {
  try {
    const schema = typeof tool?.parameter_schema === 'string'
      ? JSON.parse(tool.parameter_schema)
      : tool?.parameter_schema
    const prop = schema?.properties?.[name]
    if (!prop || typeof prop !== 'object') return ''
    if (typeof prop.type === 'string') return prop.type
    if (Array.isArray(prop.type)) {
      return prop.type.find((t: unknown) => typeof t === 'string' && t !== 'null') || ''
    }
    const variants = Array.isArray(prop.anyOf) ? prop.anyOf : Array.isArray(prop.oneOf) ? prop.oneOf : null
    if (variants) {
      const nonNull = variants.find((item: any) => item && typeof item === 'object' && item.type && item.type !== 'null')
      if (typeof nonNull?.type === 'string') return nonNull.type
    }
    return ''
  } catch {
    return ''
  }
}

/** 对象或数组参数不支持上下文属性注入（仅标量支持）。 */
function isComplexParamType(tool: any, name: string): boolean {
  const t = toolParamType(tool, name)
  return t === 'object' || t === 'array'
}

/**
 * 参数 chip 的 `title`：完整 `parameter_schema` 原文。
 *
 * 只读用户没有测试台（点「在线测试」既看不到按钮，也拿不到执行权限），参数 chip
 * 的悬停提示是他们唯一能看到「这个工具到底要什么入参」的地方，所以这里给全文而不是
 * 摘要；同时它只放在 `title` 属性里——把长 JSON 铺在 chip 旁边会把工具行撑成一团。
 * 坏 schema 也照原样给出来：能看到原文总比什么都没有强。
 */
function toolParameterSchemaTitle(tool: any): string {
  const raw = tool?.parameter_schema
  if (raw === null || raw === undefined || raw === '') return ''
  if (typeof raw !== 'string') {
    try {
      return JSON.stringify(raw, null, 2)
    } catch {
      return ''
    }
  }
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    return raw
  }
}

// ── 参数级凭据 ────────────────────────────────────────────────────────
//
// 标记后这个参数从**模型可见**的 schema 里消失，改由每个调用者绑定凭据。
// 因为影响的是所有人（不只是操作者），chip 点一下只是打开确认弹层，不直接改。

const paramMarkTarget = ref<{ tool: any } | null>(null)
/** 「一条凭据供多个参数」：先选凭据再分字段，和逐参数配是同一份数据的两副面孔 */
/** 参数设置的两种配法：单值逐参数配 / 多值一条供一组 */
const paramTab = ref<'single' | 'multi'>('single')
/**
 * 弹窗是否还在拉绑定。
 *
 * 草稿必须等绑定回来才能算（否则回填的是上一个服务的状态），所以打开瞬间
 * 表格先不渲染：让用户看到「加载中」比看到一份错的来源好。
 */
const paramBindingsLoading = ref(false)
/**
 * 弹窗里的草稿：参数名 → 值的来源。一次改完再提交。
 *
 * ``model`` = 模型自己填；``cred`` = 绑死一条；``rule`` = 按规则动态定位。
 * 后两者都会从模型可见的参数里移除，区别只在于「谁来选这条凭据」。
 */
const paramDraft = ref<Record<string, ParamSource>>({})
/**
 * 草稿基线：``buildParamDraft`` 之后拍一张，用来算「有几处改动没保存」。
 *
 * 拍结构化快照而不是序列化整串：要按参数报数（「保存（3 处改动）」），
 * 光知道「有变化」不够。
 *
 * 只比「来源 + 规则」：这一页选凭据走的是独立请求（``submitParamBind`` 立刻
 * POST /bindings），已经落库，不该算成待保存；``pendingBindings`` 是 Header 与
 * 服务向导那边的内存草稿，不属于这一页。
 */
const paramDraftBaseline = ref<{
  draft: Record<string, ParamSource>
  rules: Record<string, string>
  contexts: Record<string, string>
} | null>(null)
/** 参数名 → 草稿里的规则（只有 ``rule`` 才有值，没填过就是 null） */
const paramRuleDraft = ref<Record<string, LocatorRule | null>>({})
/** 参数名 → 草稿里的上下文属性变量（只有 ``context`` 才有值，如 ``{user.user_name}``） */
const paramContextDraft = ref<Record<string, string>>({})
/**
 * 正在编辑规则的参数。
 *
 * 只有「工具参数」能做规则定位：Header 的注入链路拿不到这次调用的入参
 * （``apply_mcp_bindings`` 不传 ``rule_args``），规则只能按身份字段匹配，
 * 用处有限，所以 Header 保持「固定凭据」一种来源。
 */
const locatorTarget = ref<{
  slot: string
  title: string
  args: string[]
  paramName: string
  existingRule: LocatorRule | null
} | null>(null)
/** 从 chip 点进来时高亮这一行，省得用户在一长串参数里找 */
const paramFocus = ref('')
const paramMarkBusy = ref(false)

const draftCredentialCount = computed(
  () => Object.values(paramDraft.value).filter((source) => source === 'cred' || source === 'rule').length,
)

const draftContextCount = computed(
  () => Object.values(paramDraft.value).filter((source) => source === 'context').length,
)

/**
 * 缺什么就分三组报：绑死凭据缺的是「选凭据」，按规则缺的是「配规则」，上下文属性缺的是「选属性」。
 */
function splitUnfinished(target: any) {
  const missingCred: string[] = []
  const missingRule: string[] = []
  const missingContext: string[] = []
  for (const [name, source] of Object.entries(paramDraft.value)) {
    const slot = paramSlot(target.tool, name)
    // 绑死一条：必须真选了凭据
    if (source === 'cred' && !fixedBindingOfSlot(slot)) missingCred.push(name)
    // 按规则：必须有规则（规则里没存凭据，所以不检查绑定）
    if (source === 'rule' && !paramRuleDraft.value[name]) missingRule.push(name)
    // 上下文属性：必须选中一个 {user.xxx}
    if (source === 'context' && !String(paramContextDraft.value[name] || '').trim()) {
      missingContext.push(name)
    }
  }
  return { missingCred, missingRule, missingContext }
}

const draftMissingCred = computed(() => {
  const target = paramMarkTarget.value
  return target ? splitUnfinished(target).missingCred : []
})
const draftMissingRule = computed(() => {
  const target = paramMarkTarget.value
  return target ? splitUnfinished(target).missingRule : []
})
const draftMissingContext = computed(() => {
  const target = paramMarkTarget.value
  return target ? splitUnfinished(target).missingContext : []
})

const draftUnboundNames = computed(() => [
  ...draftMissingCred.value,
  ...draftMissingRule.value,
  ...draftMissingContext.value,
])

function credentialParamList(tool: any): string[] {
  const raw = tool?.credential_params
  if (!raw) return []
  try {
    const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw
    return Array.isArray(parsed) ? parsed.map(String) : []
  } catch {
    return []
  }
}

const _contextParamCache = new Map<string, Record<string, string>>()

function contextParamMap(tool: any): Record<string, string> {
  const raw = tool?.context_params
  if (!raw) return {}
  if (typeof raw === 'string') {
    const cached = _contextParamCache.get(raw)
    if (cached) return cached
    const parsed = parseMcpContextParams(raw)
    if (_contextParamCache.size > 200) _contextParamCache.clear()
    _contextParamCache.set(raw, parsed)
    return parsed
  }
  return parseMcpContextParams(raw)
}

const isCredentialParam = (tool: any, name: string) =>
  credentialParamList(tool).includes(name)

const isContextParam = (tool: any, name: string) =>
  Boolean(contextParamMap(tool)[name])

/** 工具卡片「参数设置」按钮上的总数：凭据参数 + 上下文属性参数 */
function configuredParamCount(tool: any): number {
  const set = new Set<string>([
    ...credentialParamList(tool),
    ...Object.keys(contextParamMap(tool)),
  ])
  return set.size
}

/** 长工具名取 `:` 后的短名——槽位里只用短名，服务已由 consumer_id 限定 */
function shortToolName(tool: any): string {
  const full = String(tool?.tool_name || '')
  return full.includes(':') ? full.split(':').slice(1).join(':') : full
}

function paramSlot(tool: any, name: string): string {
  return `arg:${shortToolName(tool)}:${name}`
}

/**
 * 只把绑定表拉回来，**不动** Authorization 那几个表单状态。
 *
 * `loadMcpBinding()` 开头有 `if (!editingId) return`——它服务于「编辑配置」弹窗，
 * 那个场景才有 id。参数设置是独立弹窗，从工具卡片直接进，`editingId` 是空的，
 * 复用它会静默不加载，表现就是「绑成功了但界面还显示未选」。
 */
async function loadBindingsFor(serverId: string) {
  if (!serverId) return
  try {
    const res = await axios.get('/api/portal/secrets/bindings', {
      params: { consumer_type: 'mcp_server', consumer_id: serverId },
    })
    // 参数设置弹窗和编辑弹窗会同时发请求（先开 A 再点 B 的工具卡片），
    // 谁后返回谁覆盖。晚到的旧响应必须丢掉，否则参数设置里会显示别的服务的绑定。
    if (paramMarkTarget.value?.tool?.server_id !== serverId) return
    const map: Record<string, HeaderBinding> = {}
    const rules: Record<string, HeaderBinding> = {}
    const sortedRows = [...(res.data?.data || [])].sort(
      (a: any, b: any) => (a?.is_global ? 0 : 1) - (b?.is_global ? 0 : 1),
    )
    for (const row of sortedRows) {
      // 别人的个人绑定看不见；平台 MCP 还要把全局绑定算进来
      if (!row.bound_by_me && !(isGlobalBinding.value && row.is_global)) continue
      const entry: HeaderBinding = {
        secret_id: row.secret_id || '',
        secret_key: row.secret_key || '',
        secret_name: row.secret_name || '',
        secret_status: row.secret_status,
        strategy: row.strategy || 'fixed',
        rule: withRulePath(row.rule, row.value_path),
        rule_summary: row.rule_summary || null,
        value_path: row.value_path || '',
        // 缺了它，后面 `mcpBindingPicked = { ..., owner_scope: hit.owner_scope }`
        // 和 `openHeaderBind` 拿到的永远是 undefined，「只对你生效」的提示不出现。
        owner_scope: row.owner_scope,
        is_global: Boolean(row.is_global),
        value_format: row.value_format || 'text',
        value_template: row.value_template || null,
        // 和 loadMcpBinding 那份 entry 必须一个字不差：这两个函数读的是同一个接口，
        // 漏掉字段就会「后端返回了、界面拿不到」。参数设置弹窗走的是这个函数——
        // 少了组标识，多值配法会被当成 N 条独立规则，默认 tab 也回落到单值页。
        binding_group_id: row.binding_group_id || null,
        binding_group_size: row.binding_group_size || 0,
      }
      if ((row.strategy || 'fixed') === 'rule') rules[row.slot] = entry
      else map[row.slot] = entry
    }
    // 必须以服务端为准：合并的话，服务端已经删掉的绑定在本地还留着——
    // 表现就是「提示已解除，界面还显示着那个凭据」。
    // 和 loadMcpBinding 拉的是同一个服务的全部绑定，谁先谁后内容都一致。
    headerBindings.value = map
    slotRules.value = rules
  } catch {
    // 拉不到就按「未绑」显示，不该挡住参数设置
  }
}

/** 任意槽位的固定绑定（header:/arg: 共用一个 map；规则另有 slotRules） */
const bindingOfSlot = (slot: string): HeaderBinding | null =>
  headerBindings.value[slot] || pendingBindings.value[slot] || null

/** 同槽位的「规则」绑定。规则与固定绑定是两条独立记录，可以同时存在。 */
const ruleBindingOfSlot = (slot: string): HeaderBinding | null => {
  const binding = slotRules.value[slot] || pendingBindings.value[slot] || null
  return binding && (binding.strategy || 'fixed') === 'rule' ? binding : null
}

/** 同槽位的「固定凭据」绑定（规则未命中时的回退目标也是它） */
const fixedBindingOfSlot = (slot: string): HeaderBinding | null => {
  const binding = headerBindings.value[slot] || pendingBindings.value[slot] || null
  return binding && (binding.strategy || 'fixed') !== 'rule' ? binding : null
}

/**
 * 这个槽位的规则是不是「多值凭据统一配的」。
 *
 * 多值保存会写成「N 个 slot 各一条 rule 绑定」，与单值页逐条配出来的**完全同形**。
 * 以前没有组标识，单值页只能看到「这个参数也有规则」，于是把一条规则映射多个字段
 * 的配置显示成 N 条独立规则；更糟的是每行都有「改规则」——改一行只改一个 slot，
 * 其余 N-1 个还是旧规则，多值结构被悄悄拆散，而系统不知道原本是一组。
 */
const multiManagedRuleOfSlot = (slot: string): HeaderBinding | null => {
  const rule = ruleBindingOfSlot(slot)
  // 组里只有一个参数时不算多值：那不是「一条规则供一组」，锁成只读只会让用户
  // 在单值页改不了它，还得先回多值页或整表清空。
  if (!rule || !rule.binding_group_id || (rule.binding_group_size || 0) < 2) return null
  return rule
}

/**
 * 这个槽位的**固定凭据**是不是「多值凭据统一配的」（一条凭据铺了多个参数）。
 *
 * 和规则型一样要锁：多值页选固定凭据铺 N 个参数时，N 行 fixed 共享一个组标识，
 * 在这里单独「换凭据」只会让其中一行指向别的凭据，组还在、语义已经散了。
 */
const multiManagedFixedOfSlot = (slot: string): HeaderBinding | null => {
  const binding = fixedBindingOfSlot(slot)
  if (!binding || !binding.binding_group_id || (binding.binding_group_size || 0) < 2) return null
  return binding
}

/**
 * 这个槽位是不是由多值凭据统一管理（规则型或固定型都算）。
 *
 * 单值页按「单值草稿整表提交」，一旦把组内槽位一起提交，等于用单值视角重写
 * 整组的 value_path / 规则——值看起来没变，但组的语义（一条凭据供 N 个参数
 * 各取一个字段）就散了，而且从界面上看不出来。所以保存时要把这些槽位**排除
 * 在外**，让它们原样留在库里。
 */
const multiManagedSlotOf = (slot: string) => multiManagedRuleOfSlot(slot) || multiManagedFixedOfSlot(slot)

/** 单值页里有多少参数是由多值组统一管理的（界面提示用） */
const paramMultiManagedCount = computed(() => {
  const tool = paramMarkTarget.value?.tool
  if (!tool) return 0
  return Object.keys(paramDraft.value).filter((name) =>
    multiManagedSlotOf(paramSlot(tool, name))
  ).length
})

/**
 * 这份配置是**多值配法**吗（一次保存、一条规则/凭据供多个参数）。
 *
 * 依据是组标识：多值保存会写一个 ``binding_group_id`` 给整批，单值页逐条配出来的
 * 永远是 NULL。别用「几个参数的 rule_json 是否相同」推断——用户单独改过其中一个
 * 参数之后那个推断就不成立了。
 */
const hasMultiValueConfig = (): boolean => {
  const grouped = (binding: HeaderBinding) =>
    !!binding.binding_group_id && (binding.binding_group_size || 0) > 1
  return (
    Object.values(slotRules.value).some(grouped) ||
    Object.values(headerBindings.value).some(grouped)
  )
}

/** 正在为哪个参数挑凭据；非空时显示绑定弹窗。和 Header 那个是同一套选择器。 */
const paramBindCtx = ref<{ tool: any; name: string } | null>(null)
const paramBindSecretId = ref<string | null>(null)
const paramBindPicked = ref<PickedSecret | null>(null)
const paramBindBusy = ref(false)
/** 只取凭据的某个字段（结构化凭据必填）；参数是整值注入，没有别处能表达 */
const paramBindValuePath = ref('')
const paramBindNeedsField = ref(false)

function openParamBind(tool: any, name: string) {
  paramBindCtx.value = { tool, name }
  const existing = bindingOfSlot(paramSlot(tool, name))
  paramBindSecretId.value = existing?.secret_id || null
  paramBindValuePath.value = existing?.value_path || ''
  paramBindNeedsField.value = false
  // 形态与作用域一起带上：重开弹窗时徽标要显示、个人凭据要提示「只对你生效」
  paramBindPicked.value = existing
    ? {
        id: existing.secret_id,
        secret_key: existing.secret_key,
        owner_scope: existing.owner_scope,
        value_format: existing.value_format,
        value_template: existing.value_template,
      }
    : null
}

/**
 * 写参数槽位的绑定。
 *
 * 用工具自己的 ``server_id`` 而不是 ``editingId``：参数设置是从工具卡片进的，
 * 那里不一定处于「编辑服务」状态，``editingId`` 可能是空的。
 */
async function saveParamBind() {
  const ctx = paramBindCtx.value
  if (!ctx || paramBindBusy.value) return
  const serverId = ctx.tool?.server_id
  if (!serverId) {
    showToast('这个工具还没有所属服务，无法绑定', 'error')
    return
  }
  const slot = paramSlot(ctx.tool, ctx.name)
  const secretId = paramBindSecretId.value ? paramBindPicked.value?.id || null : null
  // 参数是整值注入：结构化凭据不选字段，注进去的就是一整段 JSON
  if (secretId && paramBindNeedsField.value && !paramBindValuePath.value) {
    showToast('这条凭据是结构化的，请先选择要取用的字段', 'error')
    return
  }
  paramBindBusy.value = true
  try {
    if (secretId) {
      await axios.post('/api/portal/secrets/bindings', {
        secret_id: secretId,
        consumer_type: 'mcp_server',
        consumer_id: serverId,
        slot,
        is_global: isGlobalBinding.value,
        value_path: paramBindValuePath.value,
      })
      showToast(`已为 ${ctx.name} 绑定凭据`, 'success')
    } else {
      const existing = bindingOfSlot(slot)
      const resolvedIsGlobal =
        typeof existing?.is_global === 'boolean' ? existing.is_global : isGlobalBinding.value
      const res = await axios.delete('/api/portal/secrets/bindings', {
        data: {
          consumer_type: 'mcp_server',
          consumer_id: serverId,
          slot,
          is_global: resolvedIsGlobal,
        },
      })
      if (Number(res?.data?.data?.removed ?? 1) === 0) {
        showToast('未找到可解除的绑定，已刷新最新状态', 'warning')
      } else {
        // 立刻清本地，别等 load——万一 load 失败，界面会一直显示已解绑的样子
        delete headerBindings.value[slot]
        delete pendingBindings.value[slot]
        showToast(`已解除 ${ctx.name} 的绑定`, 'success')
      }
    }
    paramBindCtx.value = null
    // 按工具所属服务重载，不能用 loadMcpBinding（它认 editingId）
    await loadBindingsFor(String(serverId))
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '保存失败', 'error')
  } finally {
    paramBindBusy.value = false
  }
}

/** 打开规则编辑器。参数必须是「模型可见的普通参数」，凭据参数不能当键。 */
function openLocator(tool: any, name: string) {
  locatorTarget.value = {
    slot: paramSlot(tool, name),
    title: name,
    args: locatorArgOptions(tool, name),
    paramName: name,
    existingRule: paramRuleDraft.value[name] || null,
  }
}

/** 规则编辑器返回：只写回草稿，点弹窗「保存」才真的落库 */
function applyLocatorRule(rule: LocatorRule) {
  const target = locatorTarget.value
  locatorTarget.value = null
  if (!target) return
  paramRuleDraft.value[target.paramName] = rule
  // 选了规则就等于把来源改成了 rule：省得用户还要回头再拨一次下拉
  paramDraft.value[target.paramName] = 'rule'
}

/** 该参数可当键的入参名：所有模型可见的普通参数去掉自己（凭据与上下文参数均已移除） */
function locatorArgOptions(tool: any, self: string): string[] {
  const marked = new Set([
    ...credentialParamList(tool),
    ...Object.keys(contextParamMap(tool)),
  ])
  return toolParamNames(tool).filter((name) => name !== self && !marked.has(name))
}

function openParamMark(tool: any, param = '') {
  // canPublishMcp 是 computed，漏写 .value 时 `!ref` 恒为 false，等于这道权限守卫
  // 根本不存在：卡片上虽然按 ref 自动解包隐藏了按钮，但每个参数的 `<code>` 芯片
  // 也绑了点击/回车打开这个弹窗，无 publish 权限一样能进来。
  if (!canManageTool(tool) || !canPublishMcp.value) return
  void reloadParamMark(tool, param)
}

/**
 * 批量映射保存完：把「哪些参数由凭据提供」也同步过去。
 *
 * 绑定只解决「取哪条凭据的哪个字段」，工具还另有一份 ``credential_params`` 决定
 * 参数是否从模型可见的 schema 里剔除、调用时是否注入。不同步的话，库里明明绑好了，
 * 运行时却照旧让模型填（或直接缺参）——用户看到的现象是「保存成功但没生效」。
 */
async function onParamMappingSaved(payload: {
  saved: number
  removed: number
  bound: string[]
  freed: string[]
  credentialParams: string[] | null
  contextParams?: Record<string, string> | null
}) {
  const tool = paramMarkTarget.value?.tool
  if (!tool) return
  if (payload.contextParams && typeof payload.contextParams === 'object') {
    tool.context_params = Object.keys(payload.contextParams).length
      ? JSON.stringify(payload.contextParams)
      : null
  }
  if (payload.credentialParams) {
    tool.credential_params = JSON.stringify(payload.credentialParams)
    showToast(
      payload.bound.length
        ? `已保存：${payload.bound.length} 个参数由凭据提供` +
            (payload.freed.length ? `，${payload.freed.length} 个未映射凭据` : '')
        : '已保存：多值凭据映射已清空',
      'success',
    )
  } else {
    // 没拿到清单只可能是权限不够（清单是服务端级配置，个人绑定仍可生效）
    showToast(
      payload.bound.length
        ? '绑定已保存。这个工具的参数清单只有管理员能改，非管理员保存后可能仍需管理员同步一次'
        : '已保存',
      payload.bound.length ? 'warning' : 'success',
    )
  }
  await reloadParamMark(tool)
  await fetchServers()
  // 清单变了 → 模型可见的参数表也变了，工具列表要一起刷新
  if (tool.server_id) await fetchTools(String(tool.server_id))
}

/** 单值页里已配了凭据的参数（参数名 → 凭据标识），多值页据此提示会被覆盖 */
const paramSingleValueMap = computed(() => {
  const map: Record<string, string> = {}
  const tool = paramMarkTarget.value?.tool
  if (!tool) return map
  for (const name of Object.keys(paramDraft.value)) {
    const slot = paramSlot(tool, name)
    const fixed = fixedBindingOfSlot(slot)
    if (fixed?.secret_key) map[name] = fixed.secret_key
    else if (ruleBindingOfSlot(slot)) map[name] = '按规则匹配'
  }
  return map
})

/** 当前工具已保存的上下文属性参数（供多值凭据页保留保护与只读提示） */
const paramSavedContextMap = computed<Record<string, string>>(() => {
  const tool = paramMarkTarget.value?.tool
  return tool ? contextParamMap(tool) : {}
})

/** 参数名 → 槽位：批量映射要直接写绑定，得知道每个参数落在哪个槽位 */
function paramSlotMap(tool: any): Record<string, string> {
  const map: Record<string, string> = {}
  if (!tool) return map
  for (const name of toolParamNames(tool)) map[name] = paramSlot(tool, name)
  return map
}

/**
 * 打开参数设置弹窗：**先等绑定拉回来，再算草稿**。
 *
 * 不等的话读到的是上一个服务留在 `headerBindings` / `slotRules` 里的状态：
 * 第一次打开时它们还是空的，`marked.has(name)` 兜底把来源判成「固定凭据」，
 * 界面就显示「固定凭据 · 未选」「mailkey 还没选凭据」——而规则其实早就配好了；
 * 关掉再打开（此时上一次的请求已经落地）才变成「按规则匹配」。同一个弹窗两次
 * 打开显示不同结果，用户只会以为自己刚改的被覆盖了。
 */
async function reloadParamMark(tool: any, param = '') {
  const serverId = String(tool?.server_id || '')
  // 先挂上目标：`loadBindingsFor` 的守卫要求它已经指向这个服务，晚到的旧响应才会被丢掉
  paramMarkTarget.value = { tool }
  paramFocus.value = param
  paramDraft.value = {}
  paramRuleDraft.value = {}
  paramContextDraft.value = {}
  paramBindingsLoading.value = true
  try {
    await loadBindingsFor(serverId)
  } finally {
    paramBindingsLoading.value = false
  }
  // 拉的过程中用户可能已经关了弹窗、或点了另一个工具的参数设置
  if (paramMarkTarget.value?.tool !== tool) return
  buildParamDraft(tool)
  // 若从工具卡片点了某个具体参数芯片，且该参数不在多值凭据组内（例如上下文属性芯片），
  // 直接落在「单值配置」页，避免被其他参数的多值组强行跳进多值页。
  const clickedSingleParam = Boolean(param && !multiManagedSlotOf(paramSlot(tool, param)))
  paramTab.value = !clickedSingleParam && hasMultiValueConfig() ? 'multi' : 'single'
}

/** 按「刚拉回来的绑定 + 上下文配置」算草稿：以真正生效的清单为准，避免未保存孤儿绑定盖掉已生效上下文 */
function buildParamDraft(tool: any) {
  const marked = new Set(credentialParamList(tool))
  const savedContexts = contextParamMap(tool)
  const draft: Record<string, ParamSource> = {}
  const rules: Record<string, LocatorRule | null> = {}
  const contexts: Record<string, string> = {}
  for (const name of toolParamNames(tool)) {
    const slot = paramSlot(tool, name)
    const rule = ruleBindingOfSlot(slot)?.rule || null
    if (rule && (marked.has(name) || !savedContexts[name])) {
      // 有规则且确实生效（或没有已生效的上下文配置）时以规则为准
      draft[name] = 'rule'
      rules[name] = rule as LocatorRule
    } else if (marked.has(name)) {
      draft[name] = 'cred'
    } else if (savedContexts[name]) {
      draft[name] = 'context'
      contexts[name] = savedContexts[name]
    } else if (fixedBindingOfSlot(slot)) {
      draft[name] = 'cred'
    } else {
      draft[name] = 'model'
    }
  }
  paramDraft.value = draft
  paramRuleDraft.value = rules
  paramContextDraft.value = contexts
  snapshotParamDraft()
}

function snapshotParamDraft() {
  paramDraftBaseline.value = {
    draft: { ...paramDraft.value },
    rules: Object.fromEntries(
      Object.entries(paramRuleDraft.value).map(([name, rule]) => [name, JSON.stringify(rule ?? null)])
    ),
    contexts: { ...paramContextDraft.value },
  }
}

/**
 * 有几处来源/规则/上下文属性改动还没保存。
 */
const paramChangeCount = computed(() => {
  const base = paramDraftBaseline.value
  if (!base) return 0
  let changed = 0
  const names = new Set([...Object.keys(paramDraft.value), ...Object.keys(base.draft)])
  for (const name of names) {
    const nowSource = paramDraft.value[name] || 'model'
    const beforeSource = base.draft[name] || 'model'
    const nowRule = JSON.stringify(paramRuleDraft.value[name] ?? null)
    const beforeRule = base.rules[name] || 'null'
    const nowCtx = nowSource === 'context' ? String(paramContextDraft.value[name] || '').trim() : ''
    const beforeCtx = beforeSource === 'context' ? String(base.contexts[name] || '').trim() : ''
    if (nowSource !== beforeSource || nowRule !== beforeRule || nowCtx !== beforeCtx) changed += 1
  }
  return changed
})

const singleTabDirty = computed(() => paramChangeCount.value > 0)

/** 多值面板的脏状态由它自己算（字段映射 + 来源/规则改动） */
const multiPanelRef = ref<{ isDirty?: boolean } | null>(null)
const multiTabDirty = computed(() => !!multiPanelRef.value?.isDirty)

/**
 * 切换「单值凭据 / 多值凭据」。
 *
 * 两个标签页写的是**同一份绑定数据**：单值页按参数逐条配，多值页一次整表覆盖。
 * 页面一换，两边显示的内容可能对不上（多值面板是 v-if 挂载的，切走即销毁，没保存
 * 的映射会无声消失；单值草稿却是父组件的 ref，切走再切回还留着）。用户切一次就
 * 可能丢配置或看到过期的对照表，所以：有未保存改动先问一句，确认后统一从服务端
 * 重载，让两页看到的是同一份事实。
 */
async function switchParamTab(tab: 'single' | 'multi') {
  if (tab === paramTab.value) return
  const dirty = paramTab.value === 'single' ? singleTabDirty.value : multiTabDirty.value
  if (dirty) {
    const label = paramTab.value === 'single' ? '单值配置' : '多值凭据'
    const ok = await confirm({
      title: `切换会丢弃「${label}」页的改动`,
      message: '这一页还有没保存的改动，切到另一页就没了。确定要切换吗？',
      confirmText: '切换',
      danger: true,
    })
    if (!ok) return
  }
  paramTab.value = tab
  // 无论有没有丢改动都重载：另一个标签页的保存会整表覆盖绑定，
  // 带着旧草稿切过去就是一份过期对照表。
  const tool = paramMarkTarget.value?.tool
  if (tool && !paramBindingsLoading.value) {
    paramBindingsLoading.value = true
    try {
      await loadBindingsFor(String(tool.server_id || ''))
    } finally {
      paramBindingsLoading.value = false
    }
    if (paramMarkTarget.value?.tool === tool) buildParamDraft(tool)
  }
}

/** 单值页里真正来自凭据的参数个数（判「有没有东西可清」） */
const paramBoundCount = computed(() =>
  Object.values(paramDraft.value).filter((source) => source !== 'model').length
)

/**
 * 关闭参数设置弹窗。
 *
 * 多值面板是 ``v-if`` 挂载的，关掉即销毁，没保存的字段映射会无声消失；
 * 单值页的来源改动同理（它要按保存才生效）。所以关之前先问一句。
 */
async function closeParamMark() {
  if (paramTab.value === 'multi' && multiPanelRef.value?.isDirty) {
    if (!(await confirm({
      title: '关闭会丢弃未保存的映射',
      message: '多值凭据页还有没保存的字段映射，关闭后就没了。确定要关闭吗？',
      confirmText: '关闭',
      danger: true,
    }))) return
  } else if (paramTab.value === 'single' && paramChangeCount.value) {
    if (!(await confirm({
      title: '关闭会丢弃未保存的改动',
      message: `单值配置页还有 ${paramChangeCount.value} 处改动没保存，关闭后就没了。确定要关闭吗？`,
      confirmText: '关闭',
      danger: true,
    }))) return
  }
  paramMarkTarget.value = null
}

/**
 * 一键清空：所有参数回到「模型填写」。
 *
 * 复用 ``submitParamMark`` 而不是另写一条提交路径：它把 model 参数提交成
 * ``strategy='none'``，后端会把该槽位的 fixed 与 rule 两条都删掉，这正是「清空」。
 *
 * 文档里要提醒的是：多值配法写的也是 slot 级绑定，所以这里的清空对
 * 「由多值凭据统一管理的参数」同样生效——它们是只读（防单条改坏整组），
 * 但清空是另一个动作。
 */
async function clearParamMark() {
  const target = paramMarkTarget.value
  if (!target || paramMarkBusy.value || paramBindingsLoading.value) return
  const total = Object.keys(paramDraft.value).length
  if (!paramBoundCount.value) {
    showToast('这个工具当前没有已配置的注入参数', 'info')
    return
  }
  // 固定凭据型也算：多值页选「固定凭据」铺 N 个参数时同样是一组，
  // 只统计规则型会让确认框漏掉这句提醒
  const grouped = Object.keys(paramDraft.value).filter((name) =>
    multiManagedSlotOf(paramSlot(target.tool, name))
  ).length
  const ok = await confirm({
    title: '清空全部参数配置',
    message:
      `将清除这个工具全部 ${total} 个参数的注入配置（固定凭据、匹配规则与上下文属性都会删除，参数回到「模型填写」）。` +
      (grouped ? `\n其中 ${grouped} 个参数由多值凭据统一管理，也会一并清除。` : ''),
    confirmText: '清空',
    danger: true,
  })
  if (!ok) return
  for (const name of Object.keys(paramDraft.value)) paramDraft.value[name] = 'model'
  paramRuleDraft.value = {}
  paramContextDraft.value = {}
  await submitParamMark()
}

async function submitParamMark() {
  const target = paramMarkTarget.value
  if (!target || paramMarkBusy.value) return
  // 多值页有它自己的保存（SecretFieldMappingPanel 整表覆盖）。这里再挡一次：
  // 按单值草稿提交会把多值配置的组打散。
  if (paramTab.value !== 'single') return
  // 绑定还没回来时草稿是空的，这时候保存会把所有来源清成「模型填写」
  if (paramBindingsLoading.value) return
  // 按钮已经禁用了，这里再兜一次：快捷键/程序触发绕过 disabled 时也要挡住
  if (draftUnboundNames.value.length) {
    const parts: string[] = []
    if (draftMissingCred.value.length) parts.push(`${draftMissingCred.value.join('、')} 还没选凭据`)
    if (draftMissingRule.value.length) parts.push(`${draftMissingRule.value.join('、')} 还没配规则`)
    if (draftMissingContext.value.length) parts.push(`${draftMissingContext.value.join('、')} 还没选上下文属性`)
    showToast(`请先补全：${parts.join('；')}`, 'error')
    return
  }
  const tool = target.tool
  const serverId = String(tool?.server_id || '')
  const nextCreds = Object.entries(paramDraft.value)
    .filter(([, source]) => source === 'cred' || source === 'rule')
    .map(([name]) => name)
  const nextContexts: Record<string, string> = {}
  for (const [name, source] of Object.entries(paramDraft.value)) {
    if (source === 'context') {
      const expr = String(paramContextDraft.value[name] || '').trim()
      if (expr) nextContexts[name] = expr
    }
  }
  paramMarkBusy.value = true
  try {
    const items = Object.entries(paramDraft.value).map(([name, source]) => {
      const slot = paramSlot(tool, name)
      const groupId = multiManagedSlotOf(slot)?.binding_group_id || ''
      const base = { slot, name, binding_group_id: groupId }
      if (source === 'rule') {
        const rule = paramRuleDraft.value[name] || null
        if (!rule) return { ...base, strategy: 'none' as const }
        const { value_path: rulePath = '', ...ruleBody } = rule
        return { ...base, strategy: 'rule' as const, rule: ruleBody, value_path: rulePath }
      }
      if (source === 'cred') {
        const fixed = fixedBindingOfSlot(slot)
        if (fixed?.secret_id) {
          return {
            ...base,
            strategy: 'fixed' as const,
            secret_id: fixed.secret_id,
            value_path: fixed.value_path || '',
          }
        }
      }
      // ``model`` 与 ``context`` 均不占用凭据槽位，提交 none 清除该槽位可能残留的旧凭据绑定/规则
      return { ...base, strategy: 'none' as const }
    })
    const res = await axios.post('/api/portal/secrets/bindings/batch', {
      consumer_type: 'mcp_server',
      consumer_id: serverId,
      is_global: isGlobalBinding.value,
      items,
      as_group: false,
      mcp_tool_id: String(tool.id || ''),
      context_params: nextContexts,
    })
    const savedList = res.data?.data?.credential_params
    const savedContexts = res.data?.data?.context_params
    const ctxCount = Object.keys(nextContexts).length
    const contextsSynced = savedContexts !== null && typeof savedContexts === 'object'
    if (Array.isArray(savedList)) {
      tool.credential_params = savedList.length ? JSON.stringify(savedList) : null
    }
    if (contextsSynced) {
      tool.context_params = Object.keys(savedContexts).length
        ? JSON.stringify(savedContexts)
        : null
    }
    if (Array.isArray(savedList) && contextsSynced) {
      const parts: string[] = []
      if (nextCreds.length) parts.push(`${nextCreds.length} 个由凭据提供`)
      if (ctxCount) parts.push(`${ctxCount} 个由上下文属性注入`)
      showToast(
        parts.length
          ? `已保存：${parts.join('，')}，模型不再看到它们`
          : '已恢复为全部由模型填写',
        'success',
      )
    } else {
      showToast(
        '绑定已保存，但「由凭据提供」的清单没改成功（可能没有这个服务的清单权限），请让管理员再保存一次',
        'warning',
      )
    }
    paramMarkTarget.value = null
    await fetchServers()
    if (serverId) await fetchTools(serverId)
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '保存失败', 'error')
  } finally {
    paramMarkBusy.value = false
  }
}

/** 卡片「⋯」操作菜单：桌面 fixed 浮层，移动端升级全宽 Bottom Sheet */
const actionMenu = ref<{ server: any; x: number; top: number | null; bottom: number | null } | null>(null)

/** 移动端方案 A 专属 Bottom Sheet 状态（互斥） */
const mobileFilterSheetOpen = ref(false)
const mobileAddSheetOpen = ref(false)
const mobileDetailMoreOpen = ref(false)
/** 移动端工具卡片超过 4 个参数时按工具 ID 展开 */
const expandedParamTools = ref<Set<string>>(new Set())

const isToolParamsExpanded = (toolId: string) => expandedParamTools.value.has(toolId)
const toggleToolParamsExpanded = (toolId: string) => {
  const next = new Set(expandedParamTools.value)
  if (next.has(toolId)) next.delete(toolId)
  else next.add(toolId)
  expandedParamTools.value = next
}

const mobileActiveFilterCount = computed(() => {
  let count = 0
  if (onlyRunning.value) count += 1
  if (sortBy.value !== 'default') count += 1
  if (todoFilter.value) count += 1
  if (mcpGroupFilter.value !== ALL_GROUP_KEY) count += 1
  return count
})

/** 移动端待办预警条：只读用户隐藏 admin-only 的定义变更/探测失败待办。
 *  卡片徽标对只读成员是隐藏的（见 test_mcp_definition_changes_contract /
 *  test_platform_readonly_contract 两份契约），若这里仍列出来，点进去筛完看不到任何
 *  解释性徽标，等于给了一条走不通的入口。桌面右栏暂未加同一层过滤，属已知口径差异。 */
const mobileTodoCounts = computed(() =>
  mcpTodoCounts.value.filter((item) => {
    if (item.key === 'definition-changed') return canSave.value && canSyncMcp.value
    if (item.key === 'probe-failing') return canSave.value
    return true
  }),
)

const resetMobileOverlays = () => {
  mobileFilterSheetOpen.value = false
  mobileAddSheetOpen.value = false
  mobileDetailMoreOpen.value = false
  showAddDropdown.value = false
}

const openMobileFilterSheet = () => {
  closeActionMenu()
  resetMobileOverlays()
  mobileFilterSheetOpen.value = true
}

const openMobileAddSheet = () => {
  closeActionMenu()
  resetMobileOverlays()
  mobileAddSheetOpen.value = true
}

const openMobileDetailMore = () => {
  closeActionMenu()
  resetMobileOverlays()
  mobileDetailMoreOpen.value = true
}

function openActionMenu(event: MouseEvent, server: any) {
  resetMobileOverlays()
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const width = 192
  const x = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))
  // 下方放不下时向上展开；用 bottom 定位，菜单底部正好贴住按钮顶部，不依赖高度估算
  const openUp = window.innerHeight - rect.bottom < 240
  actionMenu.value = {
    server,
    x,
    top: openUp ? null : rect.bottom + 6,
    bottom: openUp ? window.innerHeight - rect.top + 6 : null,
  }
}

function closeActionMenu() {
  actionMenu.value = null
}

function runServerAction(action: 'share' | 'logs' | 'edit' | 'group' | 'sync' | 'delete') {
  const server = actionMenu.value?.server
  closeActionMenu()
  if (!server) return
  if (action === 'share') emit('share-server', server)
  else if (action === 'logs') openLogModal(server)
  else if (action === 'edit') openEditModal(server)
  else if (action === 'group') openGroupDialog(server)
  else if (action === 'sync') syncTools(server.id)
  else if (action === 'delete') confirmDeleteServer(server)
}

/* ---------------- 设置分组 ---------------- */

/**
 * 分组弹窗走**专用轻端点** `PUT /api/portal/mcp/servers/{id}/group`。
 *
 * 不用整表单保存：那条路要求回传 server_name / sse_url，改名会迁移智能体的工具名引用，
 * 服务启用时还会触发一次远端 sync_tools。归个类不该顺手打一次外部服务。
 */
const groupDialog = ref<{ server: any; value: string } | null>(null)
const savingGroup = ref(false)

function openGroupDialog(server: any) {
  groupDialog.value = { server, value: mcpGroupName(server) }
}

function closeGroupDialog() {
  if (savingGroup.value) return
  groupDialog.value = null
}

async function saveGroup() {
  const target = groupDialog.value
  if (!target || savingGroup.value) return
  const nextValue = target.value.trim()
  if (nextValue === mcpGroupName(target.server)) {
    groupDialog.value = null
    return
  }
  savingGroup.value = true
  try {
    const { data } = await axios.put(`/api/portal/mcp/servers/${target.server.id}/group`, {
      group_name: nextValue || null,
    })
    // 列表项与右侧详情是同一个对象引用，改一处两处同步
    target.server.group_name = data?.group_name ?? (nextValue || null)
    showToast(nextValue ? `已归入「${nextValue}」` : '已移出分组', 'success')
    groupDialog.value = null
  } catch (error: any) {
    showToast(getApiErrorMessage(error, '设置分组失败'), 'error')
  } finally {
    savingGroup.value = false
  }
}

const createEchoTestMcp = async () => {
  if (!canSave.value) return
  if (props.scope === 'personal') {
    if (!canCreateMcp.value) {
      showToast('没有创建个人 MCP 服务的权限', 'error')
      return
    }
  } else if (!canEditMcp.value) {
    showToast('没有创建 Echo 测试 MCP 的权限', 'error')
    return
  }

  try {
    const response = await axios.post('/api/portal/mcp/servers/echo-test', null, {
      params: { scope: props.scope },
    })
    await fetchServers()
    const created = servers.value.find((server: any) => server.id === response.data?.id)
    if (created) selectServer(created)
    showToast(
      props.scope === 'personal'
        ? '个人 Echo 测试 MCP 已就绪，可用于验证本人调用链路的用户身份透传'
        : 'Echo 测试 MCP 已就绪，所有智能体都可以挂载',
      'success',
    )
  } catch (error: any) {
    showToast(getApiErrorMessage(error, '创建 Echo 测试 MCP 失败'), 'error')
  }
}

const resetWizard = () => {
  isEditing.value = false
  editingId.value = ''
  editingOriginalName.value = ''
  wizardStep.value = 1
  createdServer.value = null
  publishAllLoading.value = false
  verifying.value = false
  savingServer.value = false
  savedUserAssertionEnabled.value = false
  discoveredTools.value = []
  newServer.value = {
    server_name: '',
    remark: '',
    group_name: '',
    sse_url: '',
    auth_headers: '{}',
    enabled_status: 1,
    credential_mode: 'static',
    user_assertion_enabled: false,
    user_assertion_header: 'X-Nanzi-User-Assertion',
    user_assertion_audience: '',
    user_assertion_key_id: '',
    user_assertion_issuer: 'nanzi-platform',
  }
  serverNameSuffix.value = ''
  connectionInputTab.value = 'manual'
  mcpJsonPaste.value = ''
  mcpJsonPasteHint.value = ''
  headerPairs.value = [{ key: '', value: '', editing: true }]
  headerMode.value = 'simple'
  authHeadersTouched.value = false
  authorizationEnabled.value = false
  authorizationEditing.value = false
  authorizationToken.value = ''
  hasSavedAuthorizationToken.value = false
  savedSseUrl.value = ''
  // 没保存就关掉的向导，选的凭据也不该留着——下次新建时突然冒出一条绑定会很怪
  pendingBindings.value = {}
  mcpBindingSecretId.value = null
  mcpBinding.value = null
  mcpBindingPicked.value = null
  mcpBindingError.value = ''
  mcpBindingValuePath.value = ''
  mcpBindingNeedsField.value = false
  // Header 凭据弹窗的三个状态也要清：向导关掉时它可能正开着，
  // 不清的话下次打开向导会直接弹出上一次的半开状态，还带着旧的选中值
  headerBindSlot.value = null
  headerBindSecretId.value = null
  headerBindPicked.value = null
  authSource.value = 'token'
}

const closeWizard = () => {
  showAddModal.value = false
  resetWizard()
}

const openAddModal = (initialTab: 'manual' | 'json' = 'manual') => {
  // 这条路径也被页面级引导入口（市场/JSON 粘贴）调用，不只是按钮点击，
  // 所以权限在函数里再兜一次：无 create 码或只读平台视图均直接提示，不打开向导。
  if (!canCreateMcp.value) {
    showToast('没有创建 MCP 服务的权限', 'error')
    return
  }
  if (!canSave.value) {
    showToast('平台 MCP 为只读，无法在此新建服务', 'warning')
    return
  }
  resetWizard()
  connectionInputTab.value = initialTab
  // 上一次探测的「跳过上下文 Header」提示不能带进这次向导
  verifyContextSkipped.value = []
  showAddModal.value = true
}

/** 列表是否已经加载过一次（用于判断「找不到」是没加载完还是真没有） */
const serversLoaded = ref(false)
let pendingFocusServerId = ''
let pendingFocusResolve: ((found: boolean) => void) | null = null

const settlePendingFocus = (found: boolean) => {
  const resolve = pendingFocusResolve
  pendingFocusResolve = null
  pendingFocusServerId = ''
  resolve?.(found)
}

/** 列表可能还没加载完，先记下要选中的服务，等 fetchServers 回来再兑现。 */
const tryResolvePendingFocus = (): boolean => {
  if (!pendingFocusServerId) return false
  const found = servers.value.find((item: any) => item.id === pendingFocusServerId)
  if (!found) return false
  selectServer(found)
  settlePendingFocus(true)
  return true
}

/**
 * 选中指定服务，并告知是否真的选中了。
 * 返回 false 的场景：列表已加载完但没有这条（例如接受分享后又把它删了）。
 */
const focusServer = (serverId: string): Promise<boolean> => {
  if (!serverId) return Promise.resolve(false)
  return new Promise<boolean>((resolve) => {
    pendingFocusResolve?.(false)
    pendingFocusResolve = resolve
    pendingFocusServerId = serverId
    if (serversLoaded.value && !tryResolvePendingFocus()) {
      settlePendingFocus(false)
    }
  })
}

defineExpose({
  openAddModal,
  resetWizard,
  focusServer,
})

const openEditModal = (server: any) => {
  isEditing.value = true
  editingId.value = server.id
  // 记住原始完整名：无前缀（平台 Echo）/历史无用户名前缀的名字不会被重新拼前缀改写。
  editingOriginalName.value = String(server.server_name || '')
  // 只有库里已经开启（且已有私钥）时才允许直接签发断言做探测。
  savedUserAssertionEnabled.value = Boolean(server.user_assertion_enabled)
  wizardStep.value = 1
  serverNameSuffix.value = stripMcpServerNamePrefix(
    server.server_name,
    props.scope,
    myUserId.value,
    myUserName.value,
  )
  newServer.value = {
    server_name: server.server_name,
    remark: server.remark || '',
    // 必须回填：整表单保存会把没带的字段写回默认值，漏这一行等于「编辑一次配置就丢了分组」
    group_name: server.group_name || '',
    sse_url: server.sse_url,
    auth_headers: '{}',
    enabled_status: server.enabled_status,
    credential_mode: server.credential_mode || 'static',
    user_assertion_enabled: Boolean(server.user_assertion_enabled),
    user_assertion_header: server.user_assertion_header || 'X-Nanzi-User-Assertion',
    user_assertion_audience: server.user_assertion_audience || '',
    user_assertion_key_id: server.user_assertion_key_id || '',
    user_assertion_issuer: server.user_assertion_issuer || 'nanzi-platform',
  }
  authorizationEnabled.value = Boolean(server.authorization_configured)
  hasSavedAuthorizationToken.value = Boolean(server.authorization_configured)
  authorizationEditing.value = false
  authorizationToken.value = ''
  savedSseUrl.value = String(server.sse_url || '').trim()
  const maskedHeaders = Object.entries(server.masked_auth_headers || {})
  headerPairs.value = maskedHeaders.length
    ? maskedHeaders.map(([key, value]) => ({
      key,
      value: '',
      maskedValue: String(value),
      existing: true,
      editing: false,
      changed: false,
      removed: false,
    }))
    : [{ key: '', value: '', editing: true }]
  syncFullServerName()
  authHeadersTouched.value = false
  // 上一次探测的「跳过上下文 Header」提示不能带进这次向导
  verifyContextSkipped.value = []
  showAddModal.value = true
}

const toggleServerStatus = async (server: any, enabled: boolean) => {
  if (!canSave.value || statusLoading.value[server.id]) return false

  const nextStatus = enabled ? 1 : 0
  if (Number(server.enabled_status) === nextStatus) return true

  statusLoading.value[server.id] = true
  try {
    const response = await axios.put(`/api/portal/mcp/servers/${server.id}`, {
      ...buildServerPayload(server),
      server_name: server.server_name,
      remark: server.remark || '',
      sse_url: server.sse_url,
      enabled_status: nextStatus,
    })
    const savedStatus = Number(response.data?.enabled_status ?? nextStatus)
    server.enabled_status = savedStatus
    if (selectedServer.value?.id === server.id) {
      selectedServer.value = { ...selectedServer.value, enabled_status: savedStatus }
      fetchTools(server.id)
    }
    showToast(savedStatus === 1 ? 'MCP 服务已启用' : 'MCP 服务已禁用', 'success')
    return true
  } catch (e: any) {
    showToast(getApiErrorMessage(e, '更新 MCP 服务状态失败'), 'error')
    return false
  } finally {
    statusLoading.value[server.id] = false
  }
}

const fetchServerUsage = async (serverId: string): Promise<McpServerUsage | null> => {
  usageLoading.value[serverId] = true
  try {
    const response = await axios.get(`/api/portal/mcp/servers/${serverId}/usage`)
    return response.data
  } catch (e: any) {
    showToast(getApiErrorMessage(e, '获取 MCP 使用情况失败'), 'error')
    return null
  } finally {
    usageLoading.value[serverId] = false
  }
}

const refreshSelectedServerUsage = async () => {
  const serverId = selectedServer.value?.id
  if (!serverId) return
  const usage = await fetchServerUsage(serverId)
  // 刷新期间用户可能已切到别的服务；只在还是同一个服务时写回，避免串数据。
  if (usage && selectedServer.value?.id === serverId) selectedServerUsage.value = usage
}

const openAgentUsageDrawer = async () => {
  if (!selectedServer.value) return
  showAgentUsageDrawer.value = true
  // 正在刷新（连点或切服务后的自动拉取）时不重复发起：抽屉先展示已有数据。
  if (usageLoading.value[selectedServer.value.id]) return
  // 统计行里的数据可能是几分钟前拉的；打开时静默刷新，失败则保留旧值（fetchServerUsage 已提示）。
  await refreshSelectedServerUsage()
}

const closeAgentUsageDrawer = () => {
  showAgentUsageDrawer.value = false
}

const formatUsageImpact = (usage: McpServerUsage | null, action: '禁用' | '删除') => {
  if (!usage || usage.bound_agent_count === 0) {
    return `${action}后，关联的 MCP 工具将立即不可用。`
  }

  const names = usage.agents
    .slice(0, 5)
    .map(agent => agent.display_name || agent.name)
    .join('、')
  const more = usage.agents.length > 5 ? ` 等 ${usage.agents.length} 个智能体` : ''
  return `${action}后，关联的 MCP 工具将立即不可用。\n受影响智能体：${names}${more}\n其中当前生效：${usage.active_agent_count} 个。`
}

const handleServerStatusChange = async (server: any, enabled: boolean) => {
  if (enabled) {
    await toggleServerStatus(server, true)
    return
  }

  if (statusLoading.value[server.id]) return
  statusLoading.value[server.id] = true
  try {
    const usage = await fetchServerUsage(server.id)
    if (!usage) return
    statusConfirmServer.value = server
    statusConfirmUsage.value = usage
    showStatusConfirm.value = true
  } finally {
    statusLoading.value[server.id] = false
  }
}

const executeStatusChange = async () => {
  if (!statusConfirmServer.value) return
  statusConfirmLoading.value = true
  const success = await toggleServerStatus(statusConfirmServer.value, false)
  statusConfirmLoading.value = false
  if (success) {
    showStatusConfirm.value = false
    statusConfirmServer.value = null
    statusConfirmUsage.value = null
  }
}

const cancelStatusConfirm = () => {
  if (statusConfirmLoading.value) return
  showStatusConfirm.value = false
  statusConfirmServer.value = null
  statusConfirmUsage.value = null
}

const applyMcpJsonPaste = (options?: { connect?: boolean }) => {
  const result = parseMcpServersPaste(mcpJsonPaste.value)
  if (!result.ok) {
    mcpJsonPasteHint.value = result.error
    showToast(result.error, 'warning')
    return false
  }
  const entry = result.entries[0]
  if (!entry) {
    mcpJsonPasteHint.value = '未解析到有效的 MCP 配置'
    showToast(mcpJsonPasteHint.value, 'warning')
    return false
  }
  newServer.value.sse_url = entry.url

  const headerEntries = Object.entries(entry.headers || {})
  const authorizationEntry = headerEntries.find(([key]) => isAuthorizationHeader(key))
  authorizationEnabled.value = Boolean(authorizationEntry)
  authorizationEditing.value = Boolean(authorizationEntry)
  authorizationToken.value = authorizationEntry
    ? String(authorizationEntry[1]).replace(/^Bearer\s+/i, '').trim()
    : ''
  const dynamicHeaderEntries = headerEntries.filter(([key]) => !isAuthorizationHeader(key))
  if (dynamicHeaderEntries.length) {
    headerMode.value = 'simple'
    headerPairs.value = dynamicHeaderEntries.map(([key, value]) => ({ key, value }))
    newServer.value.auth_headers = JSON.stringify(Object.fromEntries(dynamicHeaderEntries), null, 2)
  } else {
    headerPairs.value = [{ key: '', value: '', editing: true }]
    newServer.value.auth_headers = '{}'
  }

  const suggested = suggestMcpNameSuffixFromKey(entry.key)
  if (suggested) {
    serverNameSuffix.value = suggested
    syncFullServerName()
  }

  if (entry.key) {
    newServer.value.remark = `来自配置：${entry.key}${entry.type ? `（${entry.type}）` : ''}`
  }

  mcpJsonPasteHint.value = result.warning
    || `已解析「${entry.key}」→ ${entry.url}`

  if (options?.connect) {
    // JSON 粘贴同样是新建流程：开关未保存时先跳过断言探测，保存时再生成密钥。
    void handleVerify({ skipUserAssertion: userAssertionPendingSave.value })
  } else {
    showToast(`已从 JSON 解析：${entry.key}`, 'success')
  }
  return true
}

/**
 * 名字后缀为空时按地址推导一个不冲突的后缀。
 *
 * 第一步表单里没有后缀输入框，用户直接点「保存并启用透传」时后缀仍是空的；
 * 这里在保存前补齐，避免"唯一的主按钮点了没反应"。
 */
const ensureServerNameSuffixFromUrl = () => {
  // 判据用「有没有输入」而不是「归一化后是否为空」：用户填了中文时归一化会得到空串，
  // 那会把他刚输入的内容悄悄换成按地址推导的后缀，看起来像输入被吞了。
  if (serverNameSuffix.value.trim()) return false
  const existingNames = servers.value
    .filter((server: any) => server.id !== editingId.value)
    .map((server: any) => server.server_name)
  serverNameSuffix.value = suggestUniqueServerNameSuffix(
    newServer.value.sse_url,
    props.scope,
    myUserId.value,
    existingNames,
  )
  syncFullServerName()
  return true
}

const handleVerify = async (options?: { skipUserAssertion?: boolean }) => {
  if (!newServer.value.sse_url) {
    showToast(connectionInputTab.value === 'json' ? '请先粘贴并解析有效的 MCP JSON' : '请输入服务地址', 'warning')
    return
  }
  
  if (!isEditing.value) {
    syncPendingAuthFromPicker()
  }
  if (
    authorizationEnabled.value
    && authSource.value === 'credential'
    && mcpBindingSecretId.value
    && mcpBindingNeedsField.value
    && !mcpBindingValuePath.value
  ) {
    showToast('Authorization 选中的是结构化凭据，请先选择要取用的字段', 'warning')
    return
  }

  // 第 1 步没有名字输入框（展示名在验证成功后的第 2 步才渲染），但探测请求需要它：
  // 新建态先按地址推导默认后缀，避免「连接并发现工具」被后端判成参数校验失败。
  // 编辑态绝不参与推导——无前缀的历史服务名（如平台 Echo）会被重拼成当前前缀，等于静默改名。
  if (!isEditing.value && !newServer.value.server_name) ensureServerNameSuffixFromUrl()

  verifying.value = true
  // 每次都从干净状态开始：上一次探测留下的「跳过 Header」提示不能带进这一轮
  verifyContextSkipped.value = []
  try {
    const payload = buildServerPayload(newServer.value)
    const verifyBindings: Record<string, { secret_id: string; value_path: string }> = {}
    for (const [slot, item] of Object.entries(pendingBindings.value)) {
      if (item?.secret_id) {
        verifyBindings[slot] = { secret_id: item.secret_id, value_path: item.value_path || '' }
      }
    }
    if (authorizationEnabled.value && authSource.value === 'credential' && mcpBindingSecretId.value) {
      verifyBindings['header:Authorization'] = {
        secret_id: mcpBindingSecretId.value,
        value_path: mcpBindingValuePath.value || '',
      }
    }
    if (Object.keys(verifyBindings).length) {
      payload.pending_secret_bindings = verifyBindings
    }
    if (options?.skipUserAssertion) {
      // 未保存的透传配置还没有私钥：本次只验证地址与 Token，断言等保存后再测。
      payload.user_assertion_enabled = false
    }
    if (isEditing.value && editingId.value) {
      // 编辑态带上 server_id：后端复用已保存的凭据完成探测（地址变更也沿用）。
      payload.server_id = editingId.value
    }
    const res = await axios.post('/api/portal/mcp/verify', payload)
    discoveredTools.value = res.data.tools
    verifyContextSkipped.value = Array.isArray(res.data?.context_headers_skipped)
      ? res.data.context_headers_skipped.map((name: unknown) => String(name))
      : []
    wizardStep.value = 2
    ensureServerNameSuffixFromUrl()
    if (verifyContextSkipped.value.length) {
      showToast(
        `连接成功，但跳过了 ${verifyContextSkipped.value.join('、')}（当前账号缺少对应上下文属性）`,
        'warning',
      )
    } else {
      showToast('连接成功，已发现工具', 'success')
    }
  } catch (e: any) {
    showToast(getApiErrorMessage(e, '连接失败，请检查地址或认证信息'), 'error')
  } finally {
    verifying.value = false
  }
}

const addServer = async (options?: { closeAfterSave?: boolean }) => {
  // 按钮已用 savingServer 禁用，这里再兜一层：双击/回车连发不能变成两次 POST/PUT。
  if (savingServer.value) return false
  // 新建走 POST /servers（后端要求 create 码）；编辑走 PUT（要求 edit 码）；平台视图需 admin（canSave）。
  if (!isEditing.value && !canCreateMcp.value) {
    showToast('没有创建 MCP 服务的权限', 'error')
    return false
  }
  if (isEditing.value && !canEditMcp.value) {
    showToast('没有编辑 MCP 服务的权限', 'error')
    return false
  }
  if (!canSave.value) {
    showToast('当前视图为只读，无法保存修改', 'error')
    return false
  }
  const suffixError = serverNameSuffixError.value
  if (suffixError) {
    showToast(suffixError, 'warning')
    return false
  }
  syncFullServerName()
  if (!newServer.value.server_name || !newServer.value.sse_url) {
    showToast('请填写完整信息', 'warning')
    return false
  }
  if (
    authorizationEnabled.value
    && authSource.value === 'token'
    && authorizationEditing.value
    && !authorizationToken.value.trim()
  ) {
    showToast('请输入 Authorization Token', 'warning')
    return false
  }
  if (
    authorizationEnabled.value
    && authSource.value === 'credential'
    && mcpBindingSecretId.value
    && mcpBindingNeedsField.value
    && !mcpBindingValuePath.value
  ) {
    showToast('Authorization 选中的是结构化凭据，请先选择要取用的字段', 'warning')
    return false
  }
  if (!isEditing.value) {
    syncPendingAuthFromPicker()
  }
  if (headerMode.value === 'advanced') {
    try {
      JSON.parse(newServer.value.auth_headers)
      syncJsonToPairs()
    }
    catch (e) { showToast('JSON 格式错误', 'error'); return false }
  }

  savingServer.value = true
  try {
    const payload = buildServerPayload(newServer.value)
    if (isEditing.value) {
      if (authorizationEnabled.value && authSource.value === 'credential' && mcpBindingSecretId.value) {
        const currentAuth = headerBindings.value['header:Authorization']
        const nextPath = mcpBindingValuePath.value || ''
        if (!currentAuth || currentAuth.secret_id !== mcpBindingSecretId.value || (currentAuth.value_path || '') !== nextPath) {
          await writeBinding('header:Authorization', mcpBindingSecretId.value, nextPath)
        }
      }
      await axios.put(`/api/portal/mcp/servers/${editingId.value}`, payload)
      savedUserAssertionEnabled.value = Boolean(payload.user_assertion_enabled)
      showToast(
        options?.closeAfterSave && payload.user_assertion_enabled
          ? '已保存：用户身份传递已开启，签名密钥已生成；再次进入编辑点「连接并发现工具」可验证验签链路'
          : '更新成功',
        'success',
      )
      closeWizard()
      fetchServers()
      return true
    }

    // 发起 POST 前先按当前有效表单状态快照一份待写入凭据，避免保存过程中残留失效槽位或被关闭重置清空
    const activeHeaderSlots = new Set(
      headerPairs.value
        .filter((pair) => !pair.removed && pair.key.trim())
        .map((pair) => `header:${pair.key.trim()}`),
    )
    const pendingSnapshot: Record<string, HeaderBinding> = {}
    for (const [slot, binding] of Object.entries(pendingBindings.value)) {
      if (!binding?.secret_id) continue
      // Authorization 有两条绑定入口：凭据中心单槽位，以及「自定义 Header」里手写
      // 一行名为 Authorization 的 Header（saveHeaderBind 也写 pendingBindings）。
      // 只认前一种会把后一种在保存时静默丢掉，所以两个条件取「或」。
      const authorizationSlotActive =
        (authorizationEnabled.value && authSource.value === 'credential')
        || activeHeaderSlots.has(slot)
      if (slot === 'header:Authorization') {
        if (authorizationSlotActive) pendingSnapshot[slot] = binding
      } else if (activeHeaderSlots.has(slot)) {
        pendingSnapshot[slot] = binding
      }
    }

    const res = await axios.post('/api/portal/mcp/servers', payload)
    savedUserAssertionEnabled.value = Boolean(payload.user_assertion_enabled)
    const newId = res.data?.id ? String(res.data.id) : ''
    let boundCount = 0
    if (newId) {
      boundCount = await flushPendingBindings(newId, pendingSnapshot)
      // 后端 POST /servers 内部首次同步早于凭据绑定落库；使用凭据中心鉴权新建时，
      // 绑定完成后补一次同步，确保第 3 步工具列表与「一键全部发布」立即有数据。
      if (boundCount > 0 && payload.enabled_status !== 0) {
        try {
          await axios.post(`/api/portal/mcp/servers/${newId}/sync`)
        } catch (syncErr: any) {
          // 不能只 console.warn：没有 sync 权限（403）或远端临时不通时，
          // 用户看到的是一个「建好了但 0 个工具」的服务，必须说清原因和下一步。
          const status = syncErr?.response?.status
          showToast(
            status === 403
              ? '凭据已保存，但当前账号没有同步工具的权限，工具列表仍为空：请让管理员同步，或授予 element:mcp_management:sync'
              : '凭据已保存，但首次同步工具失败，请在服务卡片上点「同步」重试',
            status === 403 ? 'warning' : 'error',
          )
        }
      }
    }
    if (options?.closeAfterSave) {
      showToast(
        payload.user_assertion_enabled
          ? '已保存：用户身份传递已开启，签名密钥已生成；可在列表中编辑该服务测试连接'
          : '添加成功',
        'success',
      )
      closeWizard()
      fetchServers()
      return true
    }
    showToast('添加成功', 'success')
    createdServer.value = res.data
    await fetchServers()
    const matched = servers.value.find((s: any) => s.id === res.data?.id) || res.data
    selectServer(matched)
    wizardStep.value = 3
    return true
  } catch (e: any) {
    showToast(getApiErrorMessage(e, '操作失败'), 'error')
    return false
  } finally {
    savingServer.value = false
  }
}

/** 保存成功后，把新建态选的凭据真正绑上，返回成功写入的条数。 */
async function flushPendingBindings(
  serverId: string,
  snapshot?: Record<string, HeaderBinding>,
): Promise<number> {
  const source = snapshot ?? pendingBindings.value
  const entries = Object.entries(source)
  if (!entries.length) return 0
  const failed: string[] = []
  const keep: Record<string, HeaderBinding> = {}
  let succeeded = 0
  for (const [slot, binding] of entries) {
    try {
      await axios.post('/api/portal/secrets/bindings', {
        secret_id: binding.secret_id,
        consumer_type: 'mcp_server',
        consumer_id: serverId,
        slot,
        // 向导里给结构化凭据选过字段，落库时必须带上；漏了就等于「选了 password，
        // 结果整段 JSON 注进去」
        value_path: binding.value_path || '',
        is_global: isGlobalBinding.value,
      })
      succeeded += 1
    } catch {
      // 服务已经建好了，绑定失败不该让它回滚——但要让人知道，否则界面显示
      // 「已绑定」，实际调用却拿不到值。
      failed.push(slot.replace(/^header:/, ''))
      // 失败的留在暂存里：目前向导里没有「重试」入口（关窗会走 resetWizard 清空），
      // 留着是为了别在同一个会话里丢掉用户选过的凭据，真要重绑还是走编辑态。
      keep[slot] = binding
    }
  }
  pendingBindings.value = keep
  if (failed.length) {
    showToast(`服务已创建，但 ${failed.join('、')} 的凭据绑定失败，请到编辑态重新绑定`, 'error')
  } else {
    showToast(`已绑定 ${entries.length} 条凭据`, 'success')
  }
  return succeeded
}

/**
 * 开关在库里尚未开启时，签名私钥还不存在，第一步探测必然失败。
 * 这里先保存并生成密钥，再让用户回到编辑态做一次带断言的完整测试。
 */
const saveAndEnableUserAssertion = async () => {
  // 第一步没有后缀输入框：先按地址补齐，否则唯一的主按钮只会提示"请填写后缀"。
  ensureServerNameSuffixFromUrl()
  await addServer({ closeAfterSave: true })
}

const publishAllCreatedTools = async () => {
  const targetServerId = createdServer.value?.id || selectedServer.value?.id
  if (!targetServerId) {
    closeWizard()
    return
  }
  publishAllLoading.value = true
  try {
    let serverTools = tools.value
    if (!serverTools.length || selectedServer.value?.id !== targetServerId) {
      const res = await axios.get(`/api/portal/mcp/servers/${targetServerId}/tools`)
      serverTools = Array.isArray(res.data) ? res.data : []
    }
    const unpublishedTools = serverTools.filter((t: any) => !t.is_published && t.is_available !== false)
    if (unpublishedTools.length > 0) {
      const results = await Promise.allSettled(
        unpublishedTools.map((t: any) =>
          axios.put(`/api/portal/mcp/tools/${t.id}/publish?published=true`)
        )
      )
      const failed = results.filter(item => item.status === 'rejected').length
      if (failed > 0) {
        showToast(`已发布 ${unpublishedTools.length - failed} 个，${failed} 个失败`, 'warning')
      } else {
        showToast(`成功发布全部 ${unpublishedTools.length} 个工具`, 'success')
      }
    } else {
      showToast('没有需要发布的工具', 'info')
    }
    // 部分失败也刷新列表，让用户看到真实状态后手动处理。
    if (selectedServer.value?.id === targetServerId) fetchTools(targetServerId)
    fetchServers()
    closeWizard()
  } catch (e: any) {
    showToast(getApiErrorMessage(e, '批量发布失败，请前往右侧列表手动操作'), 'error')
  } finally {
    publishAllLoading.value = false
  }
}

// Deletion Logic
const showDeleteConfirm = ref(false)
const serverToDelete = ref<string | null>(null)
const deleteServerUsage = ref<McpServerUsage | null>(null)
const deleteLoading = ref(false)

const confirmDeleteServer = async (server: any) => {
  const usage = await fetchServerUsage(server.id)
  if (!usage) return
  serverToDelete.value = server.id
  deleteServerUsage.value = usage
  showDeleteConfirm.value = true
}

const executeDeleteServer = async () => {
  if (!serverToDelete.value) return
  const deletingId = serverToDelete.value
  deleteLoading.value = true
  try {
    const response = await axios.delete(`/api/portal/mcp/servers/${deletingId}`)
    // 后端会顺手清理版本里的死引用；告诉用户不用再手动去智能体里解绑。
    const affectedVersions = Number(response.data?.affected_agent_versions || 0)
    showToast(
      affectedVersions > 0
        ? `删除成功，已从 ${affectedVersions} 个智能体版本中移除失效引用`
        : '删除成功',
      'success',
    )
    showDeleteConfirm.value = false
    serverToDelete.value = null
    deleteServerUsage.value = null
    fetchServers()
    if (selectedServer.value?.id === deletingId) {
      selectedServer.value = null
      selectedServerUsage.value = null
    }
  } catch (e) {
    showToast(getApiErrorMessage(e, '删除失败'), 'error')
  } finally {
    deleteLoading.value = false
  }
}

const cancelDeleteServer = () => {
  if (deleteLoading.value) return
  showDeleteConfirm.value = false
  serverToDelete.value = null
  deleteServerUsage.value = null
}

const syncGuardServerId = ref<string | null>(null)
const syncGuardMessage = ref('')
const showSyncGuardConfirm = ref(false)

const syncTools = async (id: string, options?: { force?: boolean }) => {
  if (syncLoading.value[id]) return

  syncLoading.value[id] = true
  try {
    const response = await axios.post(
      `/api/portal/mcp/servers/${id}/sync`,
      null,
      options?.force ? { params: { force: true } } : undefined,
    )
    const remoteDeletedCount = Number(response.data?.remote_deleted_count || 0)
    showToast(
      remoteDeletedCount > 0
        ? `同步成功，已标记 ${remoteDeletedCount} 个远端已删除工具`
        : '同步成功',
      'success',
    )
    fetchServers()
    if (selectedServer.value?.id === id) {
        fetchTools(id)
        fetchServerUsage(id).then((usage) => {
          if (selectedServer.value?.id === id) selectedServerUsage.value = usage
        })
    }
  } catch (e: any) {
    if (!options?.force && e?.response?.status === 409) {
      // 远端返回 0 个工具、本地仍有可用工具：后端默认拒绝，避免一次异常把工具全下线。
      syncGuardServerId.value = id
      syncGuardMessage.value = String(
        e?.response?.data?.detail || '远端返回 0 个工具，疑似异常，已拒绝本次同步。',
      )
      showSyncGuardConfirm.value = true
      return
    }
    showToast(getApiErrorMessage(e, '同步失败'), 'error')
  } finally {
    syncLoading.value[id] = false
  }
}

const confirmForceSync = async () => {
  const id = syncGuardServerId.value
  showSyncGuardConfirm.value = false
  syncGuardServerId.value = null
  if (id) await syncTools(id, { force: true })
}

const cancelForceSync = () => {
  showSyncGuardConfirm.value = false
  syncGuardServerId.value = null
}

/**
 * 清理「远端已删除」工具：只删失效缓存与智能体版本里的死引用，
 * 不动服务配置与出站调用审计（删服务才会连带清空审计日志）。
 */
const showCleanupConfirm = ref(false)
const cleanupStaleLoading = ref(false)
const staleToolNames = computed(() =>
  tools.value
    .filter((tool: any) => tool.is_available === false)
    .map((tool: any) => tool.tool_name),
)
const staleToolCount = computed(
  () => Number(selectedServer.value?.stale_tool_count || staleToolNames.value.length),
)

const cleanupStaleTools = async () => {
  const server = selectedServer.value
  if (!server || cleanupStaleLoading.value) return
  cleanupStaleLoading.value = true
  try {
    const response = await axios.delete(`/api/portal/mcp/servers/${server.id}/stale-tools`)
    showToast(response.data?.message || '已清理远端已删除的工具', 'success')
    showCleanupConfirm.value = false
    // 后端已删干净：先就地把计数清零，避免刷新返回前按钮和提示还挂着
    if (selectedServer.value?.id === server.id) selectedServer.value.stale_tool_count = 0
    fetchServers()
    fetchTools(server.id)
  } catch (e: any) {
    showToast(getApiErrorMessage(e, '清理失败'), 'error')
  } finally {
    cleanupStaleLoading.value = false
  }
}

const fetchTools = async (serverId: string) => {
  const seq = ++toolsRequestSeq
  toolsLoading.value = true
  try {
    const res = await axios.get(`/api/portal/mcp/servers/${serverId}/tools`)
    if (seq !== toolsRequestSeq || selectedServer.value?.id !== serverId) return
    tools.value = Array.isArray(res.data) ? res.data : []
  } catch (e) {
    if (seq === toolsRequestSeq) {
      showToast(getApiErrorMessage(e, '获取工具列表失败'), 'error')
    }
  } finally {
    if (seq === toolsRequestSeq) toolsLoading.value = false
  }
}

const selectServer = (server: any) => {
  selectedServer.value = server
  selectedServerUsage.value = null
  selectedToolIds.value = new Set()
  // 先清空，避免新服务的标题下短暂展示上一个服务的工具；同时让旧请求失效。
  tools.value = []
  toolsRequestSeq += 1
  changedToolNames.value = new Set()
  fetchTools(server.id)
  // 用量统计与定义变更都是 admin-only 接口：只读时一次都不发，
  // 否则每次选中服务都弹一条「获取 MCP 使用情况失败」，把只读浏览变成持续报错。
  if (canSave.value) {
    fetchDefinitionChanges(server.id)
    fetchServerUsage(server.id).then((usage) => {
      if (selectedServer.value?.id === server.id) selectedServerUsage.value = usage
    })
  }
}

const serverToolsPanelRef = ref<HTMLElement | null>(null)

/** 发布状态：0 已发布和全部已发布绝不能同一种绿色，否则列表在替异常背书。 */
const serverPublishState = (server: any): 'disabled' | 'empty' | 'none' | 'partial' | 'full' => {
  if (server.enabled_status !== 1) return 'disabled'
  const total = Number(server.tool_count || 0)
  const published = Number(server.published_tool_count || 0)
  if (total <= 0) return 'empty'
  if (published <= 0) return 'none'
  if (published < total) return 'partial'
  return 'full'
}

const unpublishedToolCount = (server: any) =>
  Math.max(0, Number(server.tool_count || 0) - Number(server.published_tool_count || 0))

/**
 * 卡片上的「去发布」：选中服务并把视线带到右侧的一键发布条。
 * 不直接执行批量发布——一次改变多个工具的可见性该由用户在面板里确认。
 */
const goPublishServerTools = (server: any) => {
  selectServer(server)
  nextTick(() => {
    serverToolsPanelRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

/** 移动端从工具详情返回服务列表 */
const clearSelectedServer = () => {
  resetMobileOverlays()
  selectedServer.value = null
  selectedServerUsage.value = null
  showAgentUsageDrawer.value = false
  tools.value = []
  selectedToolIds.value = new Set()
  expandedParamTools.value = new Set()
  toolsRequestSeq += 1
}

/** 任一移动端 Bottom Sheet 打开时锁 body 滚动（含手机端卡片 ⋯ 菜单，桌面端行内菜单不锁）。
 *  这些 Sheet 是 `fixed inset-0`，没有滚动锁时在 iOS/Android 上手指在上半屏拖动，
 *  背后的服务列表会跟着一起滚，视觉上像是弹层「漏」了。 */
const isPhoneViewport = ref(false)
const anyMobileSheetOpen = computed(
  () =>
    mobileFilterSheetOpen.value ||
    mobileAddSheetOpen.value ||
    mobileDetailMoreOpen.value ||
    (Boolean(actionMenu.value) && isPhoneViewport.value),
)
let previousBodyOverflow: string | null = null
const releaseBodyScrollLock = () => {
  if (typeof document === 'undefined' || previousBodyOverflow === null) return
  document.body.style.overflow = previousBodyOverflow
  previousBodyOverflow = null
}
watch(anyMobileSheetOpen, async (open) => {
  if (typeof document === 'undefined') return
  if (!open) {
    releaseBodyScrollLock()
    return
  }
  if (previousBodyOverflow === null) previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  // 焦点必须进面板：否则键盘 Tab 会继续在遮罩后面的搜索框/开关/卡片之间游走。
  const panelId = mobileFilterSheetOpen.value
    ? 'mcp-filter-sheet-panel'
    : mobileAddSheetOpen.value
      ? 'mcp-add-sheet-panel'
      : mobileDetailMoreOpen.value
        ? 'mcp-detail-more-sheet-panel'
        : actionMenu.value && isPhoneViewport.value
          ? 'mcp-action-sheet-panel'
          : ''
  if (!panelId) return
  await nextTick()
  const panel = document.getElementById(panelId)
  if (panel && typeof (panel as HTMLElement).focus === 'function') {
    ;(panel as HTMLElement).focus()
  }
})

const handleRegistryKeydown = (event: KeyboardEvent) => {
  if (event.key !== 'Escape') return
  // 与 McpToolTester / McpDefinitionChangesDrawer 同口径：上层 ConfirmModal 在捕获阶段
  // 已经 preventDefault 时不要连带关掉下面这一层 Sheet。
  if (event.defaultPrevented) return
  if (mobileFilterSheetOpen.value || mobileAddSheetOpen.value || mobileDetailMoreOpen.value || actionMenu.value || showAddDropdown.value) {
    resetMobileOverlays()
    closeActionMenu()
  }
}

let mobileMediaQuery: MediaQueryList | null = null
const handleBreakpointChange = (event?: MediaQueryListEvent) => {
  isPhoneViewport.value = event ? event.matches : Boolean(mobileMediaQuery?.matches)
  resetMobileOverlays()
  closeActionMenu()
}

watch(() => props.scope, () => {
  resetMobileOverlays()
  closeActionMenu()
  expandedParamTools.value = new Set()
})

watch(() => selectedServer.value?.id, () => {
  mobileDetailMoreOpen.value = false
  expandedParamTools.value = new Set()
})

const togglePublish = async (tool: any) => {
  if (!canManageTool(tool)) return
  const targetServerId = selectedServer.value?.id
  try {
    const newStatus = !tool.is_published
    await axios.put(`/api/portal/mcp/tools/${tool.id}/publish?published=${newStatus}`)
    tool.is_published = newStatus
    showToast(newStatus ? '工具已发布' : '工具已下线', 'success')
    // 列表卡片上的“N 已发布”来自 server 记录；只改 tool 会留下旧计数。
    fetchServers()
    if (targetServerId) {
      fetchServerUsage(targetServerId).then((usage) => {
        if (selectedServer.value?.id === targetServerId) selectedServerUsage.value = usage
      })
    }
  } catch (e) {
    showToast(getApiErrorMessage(e, '操作失败'), 'error')
  }
}

onMounted(() => {
  fetchServers()
  document.addEventListener('keydown', handleRegistryKeydown)
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    mobileMediaQuery = window.matchMedia('(max-width: 767px)')
    isPhoneViewport.value = mobileMediaQuery.matches
    mobileMediaQuery.addEventListener?.('change', handleBreakpointChange)
  }
})

onUnmounted(() => {
  document.removeEventListener('keydown', handleRegistryKeydown)
  mobileMediaQuery?.removeEventListener?.('change', handleBreakpointChange)
  releaseBodyScrollLock()
})
</script>

<template>
  <div class="flex h-full min-h-0 min-w-0 flex-col gap-3 max-md:gap-2.5 md:min-h-[28rem] lg:flex-row lg:gap-6 lg:min-h-0">
    <!-- Left: Server List — 移动端选中服务后隐藏，避免左右挤成一条 -->
    <div
      class="flex min-h-0 flex-1 w-full flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm lg:flex-none lg:w-[360px] lg:shrink-0 xl:w-[400px]"
      :class="selectedServer ? 'hidden lg:flex' : 'flex'"
    >
      <!--
        市场入口：有服务时收成一行链接，低频外链不该占列表首屏；
        列表为空时才展开成引导卡；移动端有服务时收纳到筛选抽屉底部。
      -->
      <a
        v-if="!loading && servers.length > 0"
        href="https://modelscope.cn/mcp"
        target="_blank"
        rel="noopener noreferrer"
        class="hidden md:flex items-center gap-1.5 border-b border-gray-100 bg-gray-50/60 px-3 py-1.5 text-[11px] text-gray-500 transition-colors hover:text-primary dark:border-gray-800 dark:bg-gray-800/40 dark:text-gray-400 dark:hover:text-primary-hover sm:px-4"
      >
        <ShoppingBagIcon class="h-3.5 w-3.5 shrink-0" />
        <span class="truncate">去魔搭发现更多 MCP 服务</span>
        <span class="ml-auto shrink-0" aria-hidden="true">→</span>
      </a>

      <!-- Market Guide (only when the list is empty) -->
      <div
        v-else-if="!loading"
        class="border-b border-white/10 px-3 py-2 text-white transition-colors duration-300 sm:px-4 sm:py-2.5"
        :class="props.scope === 'personal' ? 'bg-slate-950' : 'bg-slate-900'"
      >
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 flex-1">
            <h4
              class="flex items-center text-sm font-bold transition-colors duration-300"
              :class="props.scope === 'personal' ? 'text-emerald-400' : 'text-primary'"
            >
              <ShoppingBagIcon class="mr-1.5 h-4 w-4 shrink-0" />
              探索 MCP 市场
            </h4>
            <p class="mt-0.5 text-[10px] leading-relaxed text-slate-400 truncate">
              {{ props.scope === 'personal' ? '去魔搭寻找并接入私有扩展' : '去魔搭寻找更多公共工具集' }}
            </p>
          </div>
          <div class="shrink-0">
            <a
              href="https://modelscope.cn/mcp"
              target="_blank"
              rel="noopener noreferrer"
              class="inline-flex items-center rounded px-2.5 py-1 text-[10px] font-bold text-white shadow-sm transition-all duration-200 whitespace-nowrap"
              :class="props.scope === 'personal' ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-primary hover:bg-primary'"
            >
              立即前往市场
              <MagnifyingGlassIcon class="ml-1 h-3 w-3" />
            </a>
          </div>
        </div>
      </div>

      <div class="flex flex-col gap-2 border-b border-gray-100 bg-gray-50/80 px-3 py-2 sm:px-4 sm:py-2.5">
        <!-- 第一行：搜索 + 新建。搜索是列表页第一动作，吃满剩余宽度 -->
        <div class="flex items-center gap-2">
          <div class="relative min-w-0 flex-1">
            <MagnifyingGlassIcon class="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" />
            <input
              v-model="searchQuery"
              type="search"
              placeholder="搜索服务名、备注、地址或创建人..."
              class="h-8 w-full rounded-md border border-gray-200 bg-white pl-8 pr-7 text-xs leading-none text-gray-700 shadow-sm transition-all placeholder:text-gray-400 focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            />
            <button
              v-if="searchQuery"
              type="button"
              @click="searchQuery = ''"
              class="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-gray-400 hover:text-gray-600 dark:hover:text-gray-200"
              aria-label="清空搜索"
            >
              <XMarkIcon class="h-3.5 w-3.5" />
            </button>
          </div>

          <span v-if="props.scope === 'global' && !canSave" class="shrink-0 rounded border border-amber-200/60 bg-amber-50 px-1.5 py-0.5 text-[9px] font-normal text-amber-600">
            只读
          </span>

          <!-- 移动端筛选/排序/密度抽屉触发器（桌面端使用下方完整工具条） -->
          <button
            type="button"
            class="relative inline-flex h-8 shrink-0 items-center gap-1 rounded-md border px-2 text-[11px] font-semibold transition-colors md:hidden"
            :class="mobileActiveFilterCount > 0
              ? 'border-primary/30 bg-primary/5 text-primary-dark dark:border-primary/40 dark:bg-primary/15 dark:text-primary-hover'
              : 'border-gray-200 bg-white text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
            aria-label="打开筛选与视图选项"
            @click="openMobileFilterSheet"
          >
            <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 4a1 1 0 011-1h16a1 1 0 011 1v2.586a1 1 0 01-.293.707l-6.414 6.414a1 1 0 00-.293.707V17l-4 4v-6.586a1 1 0 00-.293-.707L3.293 7.293A1 1 0 013 6.586V4z" />
            </svg>
            <span>筛选</span>
            <span
              v-if="mobileActiveFilterCount > 0"
              class="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-bold text-white"
            >{{ mobileActiveFilterCount }}</span>
          </button>

          <!-- 新建服务 -->
          <div v-if="canSave" class="relative ml-auto flex shrink-0 items-center">
            <!-- 移动端单按钮弹出添加 Bottom Sheet，替代难按的 22px 分裂小箭头 -->
            <button
              v-if="(props.scope === 'personal' && canCreateMcp) || (props.scope !== 'personal' && (canCreateMcp || canEditMcp))"
              type="button"
              class="inline-flex h-8 items-center justify-center rounded-md px-2.5 text-[11px] font-bold leading-none text-white shadow-sm transition-all md:hidden"
              :class="props.scope === 'personal' ? 'bg-emerald-600 hover:bg-emerald-700' : 'bg-primary hover:bg-primary-dark'"
              @click="openMobileAddSheet"
            >
              <PlusIcon class="mr-1 h-3.5 w-3.5 shrink-0" />
              <span>添加</span>
            </button>

            <!-- 个人 MCP: 添加 + 创建 Echo 测试（同一 create 码收敛） -->
            <div
              v-if="props.scope === 'personal' && canCreateMcp"
              class="relative hidden h-8 items-stretch rounded-md shadow-sm md:inline-flex"
            >
              <button
                type="button"
                @click="resetWizard(); showAddModal = true"
                class="inline-flex h-full items-center justify-center rounded-l-md bg-emerald-600 px-2.5 text-[11px] font-bold leading-none text-white transition-all hover:bg-emerald-700 sm:px-3"
              >
                <PlusIcon class="mr-1 h-3.5 w-3.5 shrink-0" />
                <span>添加</span>
              </button>
              <button
                type="button"
                @click.stop="showAddDropdown = !showAddDropdown"
                class="inline-flex h-full items-center justify-center rounded-r-md border-l border-white/20 bg-emerald-600 px-1.5 text-white transition-all hover:bg-emerald-700"
                title="更多添加选项"
              >
                <ChevronDownIcon class="h-3.5 w-3.5 shrink-0 transition-transform duration-200" :class="{ 'rotate-180': showAddDropdown }" />
              </button>

              <div
                v-if="showAddDropdown"
                class="fixed inset-0 z-20 cursor-default"
                @click="showAddDropdown = false"
              ></div>

              <div
                v-if="showAddDropdown"
                class="absolute right-0 top-full z-30 mt-1.5 w-52 origin-top-right rounded-xl border border-gray-100 bg-white p-1.5 shadow-xl ring-1 ring-black/5 dark:border-gray-700 dark:bg-gray-800"
                @click.stop
              >
                <button
                  type="button"
                  @click="showAddDropdown = false; resetWizard(); showAddModal = true"
                  class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-gray-700 transition-colors hover:bg-primary/5 hover:text-primary dark:text-gray-200 dark:hover:bg-gray-700"
                >
                  <PlusIcon class="h-4 w-4 text-primary shrink-0" />
                  <div class="min-w-0 flex-1">
                    <div>添加 MCP 服务</div>
                    <div class="text-[10px] font-normal text-gray-400">配置自定义工具服务</div>
                  </div>
                </button>

                <div class="my-1 border-t border-gray-100 dark:border-gray-700"></div>
                <p class="px-2.5 pb-0.5 pt-1 text-[10px] font-normal text-gray-400">测试工具</p>
                <button
                  type="button"
                  @click="showAddDropdown = false; createEchoTestMcp()"
                  class="mt-0.5 flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-primary-dark transition-colors hover:bg-primary/5 dark:text-primary dark:hover:bg-primary-dark/40"
                  title="创建个人 Echo 测试 MCP；不会展示固定 Token 或用户身份签名原文"
                >
                  <BeakerIcon class="h-4 w-4 text-primary shrink-0" />
                  <div class="min-w-0 flex-1">
                    <div>创建 Echo 测试 MCP</div>
                    <div class="text-[10px] font-normal text-gray-400">个人联调诊断服务</div>
                  </div>
                </button>
              </div>
            </div>

            <!-- 平台 MCP: 分裂式添加按钮 + 更多操作下拉
                 主按钮只给 canCreateMcp：只有 edit 码的角色（如内置 Echo、改服务配置）
                 不该看到「添加」，否则能打开新建向导、填完才在 POST /servers 上撞 403。
                 箭头只给 canEditMcp：「添加 MCP 服务」需 create，Echo 测试需 edit，
                 没有 edit 时下拉里没有可选项，留一个空箭头等于噪音。 -->
            <div
              v-else-if="props.scope !== 'personal' && (canCreateMcp || canEditMcp)"
              class="relative hidden h-8 items-stretch rounded-md shadow-sm md:inline-flex"
            >
              <button
                v-if="canCreateMcp"
                type="button"
                @click="resetWizard(); showAddModal = true"
                class="inline-flex h-full items-center justify-center bg-primary px-2.5 text-[11px] font-bold leading-none text-white transition-all hover:bg-primary-dark sm:px-3"
                :class="canEditMcp ? 'rounded-l-md' : 'rounded-md'"
              >
                <PlusIcon class="mr-1 h-3.5 w-3.5 shrink-0" />
                <span>添加</span>
              </button>
              <button
                v-if="canEditMcp"
                type="button"
                @click.stop="showAddDropdown = !showAddDropdown"
                class="inline-flex h-full items-center justify-center bg-primary px-1.5 text-white transition-all hover:bg-primary-dark"
                :class="canCreateMcp ? 'rounded-r-md border-l border-white/20' : 'rounded-md'"
                title="更多添加选项"
              >
                <ChevronDownIcon class="h-3.5 w-3.5 shrink-0 transition-transform duration-200" :class="{ 'rotate-180': showAddDropdown }" />
              </button>

              <!-- 遮罩关闭 -->
              <div
                v-if="showAddDropdown"
                class="fixed inset-0 z-20 cursor-default"
                @click="showAddDropdown = false"
              ></div>

              <!-- 下拉浮层 -->
              <div
                v-if="showAddDropdown"
                class="absolute right-0 top-full z-30 mt-1.5 w-52 origin-top-right rounded-xl border border-gray-100 bg-white p-1.5 shadow-xl ring-1 ring-black/5 dark:border-gray-700 dark:bg-gray-800"
                @click.stop
              >
                <button
                  v-if="canCreateMcp"
                  type="button"
                  @click="showAddDropdown = false; resetWizard(); showAddModal = true"
                  class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-gray-700 transition-colors hover:bg-primary/5 hover:text-primary dark:text-gray-200 dark:hover:bg-gray-700"
                >
                  <PlusIcon class="h-4 w-4 text-primary shrink-0" />
                  <div class="min-w-0 flex-1">
                    <div>添加 MCP 服务</div>
                    <div class="text-[10px] font-normal text-gray-400">配置自定义工具服务</div>
                  </div>
                </button>

                <div class="my-1 border-t border-gray-100 dark:border-gray-700"></div>
                <p class="px-2.5 pb-0.5 pt-1 text-[10px] font-normal text-gray-400">测试工具</p>
                <button
                  v-if="canEditMcp"
                  type="button"
                  @click="showAddDropdown = false; createEchoTestMcp()"
                  class="mt-0.5 flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-primary-dark transition-colors hover:bg-primary/5 dark:text-primary dark:hover:bg-primary-dark/40"
                  title="创建平台内置 Echo 测试 MCP；不会展示固定 Token 或用户身份签名原文"
                >
                  <BeakerIcon class="h-4 w-4 text-primary shrink-0" />
                  <div class="min-w-0 flex-1">
                    <div>创建 Echo 测试 MCP</div>
                    <div class="text-[10px] font-normal text-gray-400">平台内置联调诊断服务</div>
                  </div>
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- 业务分组页签：与工具注册表 / 元数据 / 技能 / 智能体共用同一个组件，
             顺序、未分组殿后、溢出收进「更多分组」的规则完全一致 -->
        <div v-if="showMcpGroupTabs" class="mt-2">
          <ToolGroupTabs
            v-model="mcpGroupFilter"
            :items="mcpGroupTabs"
            aria-label="按业务分组浏览 MCP 服务"
          />
        </div>

        <!-- 移动端/窄平板待办预警横滑条：与桌面右栏（hidden lg:flex）严格互补；
             当 todoFilter 激活时始终保留出口，防止唯一待办消除后整条消失导致筛选锁死 -->
        <div
          v-if="mobileTodoCounts.length > 0 || todoFilter"
          class="flex items-center gap-1.5 overflow-x-auto pb-0.5 [scrollbar-width:none] lg:hidden [&::-webkit-scrollbar]:hidden"
        >
          <button
            type="button"
            class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
            :class="!todoFilter
              ? 'border-primary/30 bg-primary/10 text-primary-dark dark:border-primary/40 dark:bg-primary/20 dark:text-primary-hover'
              : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
            @click="todoFilter = ''"
          >
            全部
          </button>
          <button
            v-if="todoFilter && !mobileTodoCounts.some((item) => item.key === todoFilter)"
            type="button"
            class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-amber-400 bg-amber-500 px-2.5 py-1 text-[11px] font-semibold text-white transition-colors"
            @click="todoFilter = ''"
          >
            {{ todoFilterLabel }}
            <XMarkIcon class="h-3 w-3" />
          </button>
          <button
            v-for="todo in mobileTodoCounts"
            :key="todo.key"
            type="button"
            class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
            :class="todoFilter === todo.key
              ? (todo.key === 'definition-changed'
                ? 'border-violet-500 bg-violet-600 text-white'
                : 'border-amber-400 bg-amber-500 text-white')
              : (todo.key === 'definition-changed'
                ? 'border-violet-200 bg-violet-50 text-violet-700 dark:border-violet-500/40 dark:bg-violet-500/15 dark:text-violet-300'
                : 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300')"
            @click="toggleTodoFilter(todo.key)"
          >
            {{ todo.label }}
            <span class="font-bold tabular-nums">{{ todo.count }}</span>
          </button>
        </div>

        <!-- 第二行：筛选 + 排序 + 当前条数。固定两行，避免窄左栏把新建挤到下一行；移动端收纳进筛选 Bottom Sheet -->
        <div class="hidden flex-wrap items-center gap-2 md:flex">
          <button
            type="button"
            class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border px-2 text-[11px] transition-colors"
            :class="onlyRunning
              ? 'border-primary/20 bg-primary/5 text-primary-dark dark:border-primary-dark dark:bg-primary-dark/40 dark:text-primary-hover'
              : 'border-gray-200 bg-white text-gray-500 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400'"
            :aria-pressed="onlyRunning"
            title="只显示已启用的 MCP 服务"
            @click="onlyRunning = !onlyRunning"
          >
            <span class="h-1.5 w-1.5 rounded-full" :class="onlyRunning ? 'bg-primary' : 'bg-gray-300'"></span>
            仅运行中
          </button>

          <button
            v-if="todoFilter"
            type="button"
            class="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-amber-200 bg-amber-50 px-2 text-[11px] text-amber-700 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-300"
            title="清除该筛选"
            @click="todoFilter = ''"
          >
            {{ todoFilterLabel }}
            <XMarkIcon class="h-3 w-3" />
          </button>

          <select
            v-model="sortBy"
            class="h-8 shrink-0 rounded-md border border-gray-200 bg-white px-1.5 text-[11px] text-gray-600 shadow-sm focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            aria-label="服务排序方式"
          >
            <option value="default">默认排序</option>
            <option value="recent">最近同步</option>
            <option value="name">名称</option>
            <option value="tools">工具数</option>
          </select>

          <span class="ml-auto shrink-0 text-[10px] text-gray-400">
            {{ filteredServers.length }} / {{ servers.length }} 个服务
          </span>

          <!-- 分组页签收起开关：一个分组都没建时不出现（点了也没用） -->
          <button
            v-if="mcpGroupTabsAvailable"
            type="button"
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-gray-200 bg-white text-gray-500 transition-colors hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400"
            :aria-pressed="mcpGroupTabsVisible"
            :title="mcpGroupTabsVisible ? '隐藏分组页签' : '显示分组页签'"
            :aria-label="mcpGroupTabsVisible ? '隐藏分组页签' : '显示分组页签'"
            @click="mcpGroupTabsVisible = !mcpGroupTabsVisible"
          >
            <FolderIcon class="h-4 w-4" :class="mcpGroupTabsVisible ? 'text-primary' : ''" />
          </button>

          <!-- 卡片密度：55 个服务时紧凑模式一屏能多看一倍 -->
          <button
            type="button"
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-gray-200 bg-white text-gray-500 transition-colors hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400"
            :aria-pressed="cardDensity === 'compact'"
            :title="cardDensity === 'compact' ? '切换为宽松视图' : '切换为紧凑视图'"
            :aria-label="cardDensity === 'compact' ? '切换为宽松视图' : '切换为紧凑视图'"
            @click="cardDensity = cardDensity === 'compact' ? 'comfy' : 'compact'"
          >
            <TableCellsIcon class="h-4 w-4" :class="cardDensity === 'compact' ? 'text-primary' : ''" />
          </button>
        </div>

        <!-- 进页面就能看见的提示条：发现变更时出现一次，关掉不再烦 -->
        <div
          v-if="canSave && canSyncMcp && !definitionHintDismissed && totalPendingChanges > 0"
          class="flex items-start gap-2 rounded-md border border-violet-200 bg-violet-50 px-2 py-1.5"
        >
          <svg class="mt-0.5 h-3.5 w-3.5 shrink-0 text-violet-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="9" />
            <path d="M12 7v5.2l3.2 2" />
          </svg>
          <div class="min-w-0 flex-1">
            <p class="text-[11px] leading-snug text-violet-900">
              有 <strong>{{ totalPendingChanges }} 处工具定义变更</strong>待确认，探测只记录差异、未改动任何工具。
            </p>
            <button
              type="button"
              class="mt-0.5 text-[10px] font-bold text-violet-700 underline decoration-violet-300 underline-offset-2 hover:text-violet-900"
              @click="todoFilter = 'definition-changed'"
            >只看有变更的服务 →</button>
          </div>
          <button
            type="button"
            class="shrink-0 rounded p-0.5 text-violet-400 transition-colors hover:text-violet-700"
            aria-label="收起变更提示"
            @click="dismissDefinitionHint"
          >
            <XMarkIcon class="h-3.5 w-3.5" />
          </button>
        </div>

      </div>

      <div class="custom-scrollbar min-h-0 flex-1 overflow-y-auto">
        <!-- 骨架屏：列表高度不跳，比单个 spinner 更少突兀 -->
        <div v-if="loading" class="space-y-2 p-3">
          <div
            v-for="index in 3"
            :key="index"
            class="animate-pulse rounded-lg border border-gray-100 p-3 dark:border-gray-800"
          >
            <div class="h-3 w-1/2 rounded bg-gray-100 dark:bg-gray-800"></div>
            <div class="mt-2 h-2.5 w-3/4 rounded bg-gray-100 dark:bg-gray-800"></div>
            <div class="mt-3 h-2.5 w-2/5 rounded bg-gray-100 dark:bg-gray-800"></div>
          </div>
        </div>
        <div v-else-if="servers.length === 0" class="p-8 text-center text-sm text-gray-400">
          暂无配置 MCP 服务
        </div>
        <div v-else-if="filteredServers.length === 0" class="p-8 text-center">
          <p class="text-xs text-gray-400">
            当前筛选条件下没有匹配的 MCP 服务
          </p>
          <button
            type="button"
            @click="searchQuery = ''; onlyRunning = false; todoFilter = ''; mcpGroupFilter = ALL_GROUP_KEY"
            class="mt-2 text-[11px] font-medium text-primary hover:underline"
          >
            清空搜索与筛选
          </button>
        </div>
        <div v-else class="[&>*+*]:border-t [&>*+*]:border-t-gray-50 dark:[&>*+*]:border-t-gray-800">
          <div
            v-for="server in filteredServers"
            :key="server.id"
            @click="selectServer(server)"
            class="group relative cursor-pointer border-l-4 transition-colors"
            :class="[
              cardDensity === 'compact' ? 'p-2 sm:p-2.5' : 'p-3 sm:p-4',
              selectedServer?.id === server.id
                ? 'border-primary bg-primary/10 ring-1 ring-inset ring-primary/25 hover:bg-primary/15 dark:bg-primary/15 dark:ring-primary/25 dark:hover:bg-primary/20'
                : 'border-transparent hover:bg-gray-50 dark:hover:bg-gray-800/50',
            ]"
            :aria-current="selectedServer?.id === server.id ? 'true' : undefined"
          >
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0 flex-1">
                <div class="flex min-w-0 items-center gap-1.5">
                  <span
                    class="truncate text-sm font-bold"
                    :class="selectedServer?.id === server.id ? 'text-primary' : 'text-gray-900 dark:text-gray-100'"
                  >{{ server.server_name }}</span>
                  <template v-if="mcpGroupFilter === ALL_GROUP_KEY">
                    <button
                      v-if="mcpGroupName(server)"
                      type="button"
                      class="inline-flex shrink-0 items-center rounded border border-violet-100 bg-violet-50 px-1.5 py-0.5 text-[9px] font-semibold text-violet-700 transition-colors hover:bg-violet-100 dark:border-violet-500/30 dark:bg-violet-500/10 dark:text-violet-300"
                      :title="`只看「${mcpGroupName(server)}」分组`"
                      @click.stop="mcpGroupFilter = mcpGroupName(server)"
                    >{{ mcpGroupName(server) }}</button>
                    <span
                      v-else
                      class="inline-flex shrink-0 items-center rounded border border-dashed border-gray-300 px-1.5 py-0.5 text-[9px] font-semibold text-gray-400 dark:border-gray-600 dark:text-gray-500"
                    >未分组</span>
                  </template>
                </div>
                <div v-if="server.user_assertion_enabled || isEchoTestServer(server)" class="mt-1 flex flex-wrap items-center gap-1">
                  <span
                    v-if="server.user_assertion_enabled"
                    class="inline-flex rounded border border-primary/10 bg-primary/5 px-1.5 py-0.5 text-[9px] font-semibold text-primary-dark dark:border-primary/30 dark:bg-primary/10 dark:text-primary-hover"
                  >已启用用户身份签名</span>
                  <span
                    v-if="isEchoTestServer(server)"
                    class="inline-flex rounded border border-emerald-100 bg-emerald-50 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300"
                  >平台测试 MCP / 所有智能体可挂载</span>
                </div>
                <p
                  v-if="server.remark && cardDensity !== 'compact'"
                  class="mt-1 line-clamp-2 text-[11px] leading-snug text-gray-500"
                  :title="server.remark"
                >{{ server.remark }}</p>
                <!-- 名字里的归属段只是 base36(user_id) 编码，谁建的要靠这个徽标说清 -->
                <div v-if="showOwnerBadge(server)" class="mt-1 flex flex-wrap items-center gap-1">
                  <span
                    class="inline-flex max-w-full items-center gap-1 truncate rounded border border-gray-200 bg-gray-50 px-1.5 py-0.5 text-[9px] font-semibold text-gray-600 dark:border-gray-600 dark:bg-gray-700/40 dark:text-gray-300"
                    :title="`创建人：${server.owner_display_name || server.owner_user_name}（${server.owner_user_name}）`"
                  >
                    创建人：{{ server.owner_display_name || server.owner_user_name }}
                  </span>
                </div>
              </div>

              <!-- 状态只留圆点 + 开关：「运行中」文字与开关是同一件事，重复说反而占位 -->
              <div class="flex shrink-0 items-center gap-2" @click.stop>
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="server.enabled_status === 1 ? 'bg-emerald-500' : 'bg-gray-300 dark:bg-gray-600'"
                  :title="server.enabled_status === 1 ? '运行中' : '已禁用'"
                ></span>
                <Switch
                  v-if="canSave"
                  :model-value="server.enabled_status === 1"
                  :disabled="!canSave || !canEditMcp || statusLoading[server.id]"
                  :loading="statusLoading[server.id]"
                  :aria-label="`${server.server_name}${server.enabled_status === 1 ? '禁用' : '启用'}`"
                  @update:model-value="handleServerStatusChange(server, $event)"
                />
                <button
                  v-if="canSave"
                  type="button"
                  class="rounded p-2.5 text-gray-400 transition-all hover:bg-white hover:text-gray-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary dark:hover:bg-gray-800 dark:hover:text-gray-200 lg:p-1"
                  :class="actionMenu?.server?.id === server.id
                    ? 'bg-gray-100 text-gray-600 opacity-100 dark:bg-gray-800 dark:text-gray-200'
                    : 'opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:focus-visible:opacity-100'"
                  :aria-label="`${server.server_name} 的更多操作`"
                  title="更多操作"
                  @click="openActionMenu($event, server)"
                >
                  <EllipsisHorizontalIcon class="h-4 w-4" />
                </button>
              </div>
            </div>

            <p
              v-if="server.shared_from"
              class="mb-1 mt-1 text-[10px] font-medium text-emerald-600 dark:text-emerald-400"
            >
              来自 {{ server.shared_from.source_real_name || server.shared_from.source_user_name }} 的分享
            </p>

            <!-- 底部只留「一眼要判断」的指标：工具数、发布情况、远端失效、分享数、最近同步 -->
            <div class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px]">
              <span class="rounded bg-gray-100 px-1.5 py-0.5 text-gray-500 dark:bg-gray-800 dark:text-gray-400">
                {{ server.tool_count }} 工具
              </span>
              <!-- 发布状态按比例着色：0 已发布若沿用绿色，等于替「智能体完全看不到」背书 -->
              <span
                v-if="serverPublishState(server) === 'disabled'"
                class="rounded bg-gray-100 px-1.5 py-0.5 font-bold text-gray-400 dark:bg-gray-800 dark:text-gray-500"
              >服务已禁用</span>
              <span
                v-else-if="serverPublishState(server) === 'empty'"
                class="rounded bg-gray-100 px-1.5 py-0.5 text-gray-400 dark:bg-gray-800 dark:text-gray-500"
              >暂无工具</span>
              <span
                v-else-if="serverPublishState(server) === 'none'"
                class="cursor-help rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 font-bold text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300"
                v-tooltip="'MCP 工具发布后，智能体才能在版本配置里勾选、问答时调用。当前 0 个已发布，这个服务对智能体完全不可见。'"
              >未发布 · 智能体不可见</span>
              <span
                v-else-if="serverPublishState(server) === 'partial'"
                class="cursor-help rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 font-bold text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300"
                v-tooltip="`还有 ${unpublishedToolCount(server)} 个工具未发布，智能体只能看到已发布的 ${server.published_tool_count} 个。`"
              >{{ server.published_tool_count }} / {{ server.tool_count }} 已发布</span>
              <span
                v-else
                class="rounded bg-green-50 px-1.5 py-0.5 font-bold text-green-600 dark:bg-green-900/30 dark:text-green-400"
              >{{ server.published_tool_count }} 已发布</span>
              <!-- 「远端已删除」不是错误而是存量提示：上次同步时远端没再返回这些工具。
                   文案必须解释「为什么出现 + 影响什么 + 怎么恢复」，否则用户只会当成故障。 -->
              <span
                v-if="server.stale_tool_count > 0"
                class="cursor-help text-amber-600"
                v-tooltip="`这 ${server.stale_tool_count} 个工具在上次同步时已从远端消失，常见原因是远端改名、下架，或凭证与权限收窄导致 tools/list 少返回。它们仍保留在列表里供核对，但不可发布、不可执行，也不会被智能体调用；远端恢复同名工具后，下次同步会恢复可用性，但已下线的工具需要重新发布。`"
              >{{ server.stale_tool_count }} 个远端已删除</span>
              <span
                v-if="server.share_count > 0"
                class="rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300"
              >
                已分享 {{ server.share_count }} 次
              </span>
              <!-- 定义变更用紫色：amber 已被「未发布 / 远端已删除」占用，绿色是「已发布」，
                   red 是错误。同一屏里颜色不能有两种含义。 -->
              <span
                v-if="canSave && canSyncMcp && Number(server.pending_change_count || 0) > 0"
                class="cursor-help rounded border border-violet-200 bg-violet-50 px-1.5 py-0.5 font-bold text-violet-700 dark:border-violet-500/30 dark:bg-violet-500/10 dark:text-violet-300"
                v-tooltip="`自动探测发现 ${server.pending_change_count} 处远端定义与本地不一致（描述、参数等）。这些差异只被记录下来，还没有改动任何工具；确认后才应用。`"
              >{{ server.pending_change_count }} 项定义变更</span>
              <!-- 显示「最近同步」而不是「最近检查」：这张卡上用户想判断的是
                   「本地数据多新」，而探测时间只代表「系统看过」——后者放 tooltip 就够，
                   占着右下角会让人误以为工具定义刚刚被更新过。 -->
              <span
                v-if="server.last_sync_at && cardDensity !== 'compact'"
                class="ml-auto shrink-0 text-gray-400"
                :title="probeTimeHint(server)"
              >{{ formatRelativeTime(server.last_sync_at) }}</span>
            </div>

            <!-- 「0 发布」只报数字，用户会当成配置已完成；这里点破后果并给一个直达动作 -->
            <div
              v-if="serverPublishState(server) === 'none' || serverPublishState(server) === 'partial'"
              class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5"
            >
              <span class="text-[10px] leading-snug text-amber-700/90 dark:text-amber-300/80">
                <template v-if="serverPublishState(server) === 'none'">工具已同步，但一个都没发布，智能体看不到</template>
                <template v-else>还有 {{ unpublishedToolCount(server) }} 个工具未发布</template>
              </span>
              <button
                v-if="canSave && canPublishMcp"
                type="button"
                class="text-[10px] font-bold text-amber-700 underline decoration-amber-300 underline-offset-2 transition-colors hover:text-amber-900 dark:text-amber-300 dark:hover:text-amber-200"
                @click.stop="goPublishServerTools(server)"
              >去发布 →</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Right: Tool List — 移动端仅在选中服务后展示 -->
    <div
      ref="serverToolsPanelRef"
      class="flex min-h-[20rem] min-w-0 flex-1 flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm md:min-h-[22rem] lg:min-h-0"
      :class="selectedServer ? 'flex' : 'hidden lg:flex'"
    >
      <div v-if="!selectedServer" class="flex flex-1 flex-col items-center justify-center px-6 py-8 text-gray-400">
        <SparklesIcon class="mb-3 h-10 w-10 opacity-20" />
        <p class="text-sm">从左侧选一个服务查看工具，或先看这里的分布</p>

        <div v-if="mcpGroupDistribution.length" class="mt-6 w-full max-w-md space-y-1.5">
          <div class="mb-1 text-[10px] font-semibold uppercase tracking-wider text-gray-400">分组分布</div>
          <div
            v-for="bar in mcpGroupDistribution"
            :key="bar.name"
            class="flex items-center gap-2 text-xs"
          >
            <span class="w-24 shrink-0 truncate text-gray-500" :class="bar.muted ? 'italic text-gray-400' : ''">{{ bar.name }}</span>
            <span class="h-1.5 flex-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
              <span
                class="block h-full rounded-full"
                :class="bar.muted ? 'bg-gray-300 dark:bg-gray-600' : 'bg-primary'"
                :style="{ width: `${bar.pct}%` }"
              ></span>
            </span>
            <span class="w-8 shrink-0 text-right text-[10px] tabular-nums text-gray-400">{{ bar.count }}</span>
          </div>
        </div>

        <div v-if="mcpTodoCounts.length" class="mt-5 w-full max-w-md">
          <div class="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-gray-400">值得处理</div>
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="todo in mcpTodoCounts"
              :key="todo.key"
              type="button"
              class="inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] transition-colors"
              :class="todoFilter === todo.key
                ? 'border-amber-300 bg-amber-50 text-amber-700 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-300'
                : 'border-gray-200 bg-white text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700'"
              :aria-pressed="todoFilter === todo.key"
              :title="todoFilter === todo.key ? '再次点击取消该筛选' : `只看「${todo.label}」的服务`"
              @click="toggleTodoFilter(todo.key)"
            >
              {{ todo.label }}
              <span class="font-bold tabular-nums">{{ todo.count }}</span>
            </button>
          </div>
        </div>
      </div>
      
      <template v-else>
        <!-- 移动端顶部导航条：返回列表 + 主动作同步 + 更多 Bottom Sheet（带变更/失效角标） -->
        <div class="flex items-center justify-between gap-2 border-b border-gray-200 bg-white px-3 py-2 dark:border-gray-800 dark:bg-gray-900 md:hidden">
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1.5 text-xs font-semibold text-gray-700 active:scale-[0.98] dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            aria-label="返回服务列表"
            @click="clearSelectedServer"
          >
            <ChevronLeftIcon class="h-4 w-4" />
            <span>服务列表</span>
          </button>
          <div class="flex items-center gap-1.5">
            <button
              v-if="canSave && canSyncMcp"
              type="button"
              @click="syncTools(selectedServer.id)"
              :disabled="syncLoading[selectedServer.id]"
              class="inline-flex h-9 items-center gap-1 rounded-lg bg-primary px-2.5 text-xs font-semibold text-white shadow-sm active:scale-[0.98] disabled:opacity-60 md:h-8"
            >
              <ArrowPathIcon class="h-3.5 w-3.5" :class="syncLoading[selectedServer.id] ? 'animate-spin' : ''" />
              <span>{{ syncLoading[selectedServer.id] ? '同步中' : '同步' }}</span>
            </button>
            <button
              v-if="canSave"
              type="button"
              class="relative inline-flex h-9 items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 text-xs font-semibold text-gray-700 shadow-sm active:scale-[0.98] dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200 md:h-8"
              aria-label="更多服务操作"
              @click="openMobileDetailMore"
            >
              <EllipsisHorizontalIcon class="h-4 w-4" />
              <span>更多</span>
              <span
                v-if="canSyncMcp && pendingChangeCount > 0"
                class="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-violet-600 px-1 text-[9px] font-bold leading-none text-white"
                :title="`${pendingChangeCount} 项工具定义变更待确认`"
              >{{ pendingChangeCount }}</span>
              <span
                v-if="canDeleteMcp && staleToolCount > 0"
                class="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-amber-500 px-1 text-[9px] font-bold leading-none text-white"
                :title="`${staleToolCount} 个工具已从远端消失`"
              >{{ staleToolCount }}</span>
            </button>
          </div>
        </div>

        <div class="flex flex-col gap-3 max-md:gap-2.5 border-b border-gray-200 bg-slate-50 p-3 sm:flex-row sm:items-center sm:justify-between sm:p-4">
          <div class="flex min-w-0 flex-1 items-start gap-2">
            <button
              type="button"
              class="-ml-1 mt-0.5 hidden rounded-md p-1.5 text-gray-500 hover:bg-white hover:text-gray-800 md:inline-flex lg:hidden"
              aria-label="返回服务列表"
              @click="clearSelectedServer"
            >
              <ChevronLeftIcon class="h-5 w-5" />
            </button>
            <input 
              v-if="canSave"
              type="checkbox" 
              :checked="isAllSelected" 
              :disabled="!canManageSelectedTools"
              @change="toggleSelectAll"
              class="mr-1 mt-1 h-4 w-4 rounded border-gray-400 text-primary focus:ring-primary sm:mr-2" 
            />
            <div class="min-w-0 flex-1">
              <h3 class="truncate text-sm font-bold text-slate-800">{{ selectedServer.server_name }} 工具</h3>
              <!-- 只读时「测试 / 发布 / 下线」三个入口本身就不存在，别再承诺这些操作 -->
              <p class="mt-0.5 text-[10px] text-amber-600" v-if="!isSelectedServerEnabled">{{ canSave ? '服务已禁用，工具暂不可测试、发布或下线' : '服务已禁用，工具不可用' }}</p>
              <p class="mt-0.5 text-[10px] text-slate-500" v-else-if="selectedToolIds.size === 0">发布后的工具智能体才可见</p>
              <p class="mt-0.5 text-[10px] font-bold text-primary" v-else>已选中 {{ selectedToolIds.size }} 个项</p>
              <div v-if="selectedServerUsage" class="mt-1">
                <button
                  type="button"
                  class="group -mx-1 inline-flex max-w-full flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md px-1 py-0.5 text-left text-[10px] transition-colors hover:bg-white hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
                  :title="selectedServerUsage.bound_agent_count > 0
                    ? `查看绑定该服务的 ${selectedServerUsage.bound_agent_count} 个智能体`
                    : '查看绑定智能体（当前没有智能体绑定）'"
                  aria-label="查看绑定该 MCP 服务的智能体清单"
                  @click="openAgentUsageDrawer"
                >
                  <span class="text-slate-500">绑定 {{ selectedServerUsage.bound_agent_count }} 个智能体</span>
                  <span class="text-emerald-600">生效 {{ selectedServerUsage.active_agent_count }} 个</span>
                  <span class="text-slate-400">{{ selectedServerUsage.bound_version_count }} 个版本配置</span>
                  <span class="inline-flex items-center gap-0.5 font-medium text-slate-400 transition-colors group-hover:text-primary">
                    查看<ChevronRightIcon class="h-3 w-3" />
                  </span>
                </button>
              </div>
              <span v-else-if="usageLoading[selectedServer.id]" class="mt-1 text-[10px] text-slate-400">正在统计使用情况...</span>
              <p
                v-if="selectedServer.sse_url"
                class="mt-1 flex min-w-0 items-center gap-1 font-mono text-[10px] text-gray-400"
                :title="selectedServer.sse_url"
              >
                <LinkIcon class="h-3 w-3 shrink-0" />
                <span class="truncate">{{ selectedServer.sse_url }}</span>
              </p>
            </div>
          </div>
          
          <div class="hidden flex-wrap items-center gap-2 md:flex sm:max-w-[60%] sm:justify-end">
            <button
              v-if="canSave"
              type="button"
              @click="openLogModal(selectedServer)"
              class="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-gray-200 bg-white text-slate-500 shadow-sm transition-all hover:border-primary/20 hover:bg-primary/5 hover:text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/20 active:scale-[0.96]"
              v-tooltip="'查看该服务的出站调用日志'"
              aria-label="查看该服务的出站调用日志"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <path d="M14 2v6h6" />
                <path d="M8 13h8" />
                <path d="M8 17h5" />
              </svg>
            </button>
            <button
              v-if="canSave && canSyncMcp"
              type="button"
              @click="syncTools(selectedServer.id)"
              :disabled="syncLoading[selectedServer.id]"
              class="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-gray-200 bg-white text-slate-500 shadow-sm transition-all hover:border-primary/30 hover:bg-primary/5 hover:text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/30 active:scale-[0.96] disabled:cursor-wait disabled:opacity-60"
              v-tooltip="syncLoading[selectedServer.id] ? '正在同步远端工具…' : '重新同步远端工具列表'"
              :aria-label="syncLoading[selectedServer.id] ? '正在同步远端工具' : '重新同步远端工具列表'"
            >
              <svg
                class="h-4 w-4"
                :class="syncLoading[selectedServer.id] ? 'animate-spin' : ''"
                viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
              >
                <path d="M21 12a9 9 0 1 1-2.636-6.364" />
                <path d="M21 3v6h-6" />
              </svg>
            </button>
            <!-- 「远端已删除」是存量噪音：给一个有权限的人可执行的动作，而不是只有提示 -->
            <button
              v-if="canSave && canDeleteMcp && staleToolCount > 0"
              type="button"
              class="relative inline-flex h-8 w-8 items-center justify-center rounded-lg border border-amber-200 bg-amber-50/60 text-amber-600 shadow-sm transition-all hover:border-amber-300 hover:bg-amber-50 hover:text-amber-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-200 active:scale-[0.96]"
              :class="cleanupStaleLoading ? 'cursor-wait opacity-60' : ''"
              :disabled="cleanupStaleLoading"
              @click="showCleanupConfirm = true"
              v-tooltip="`清理 ${staleToolCount} 个远端已删除的工具`"
              :aria-label="`清理 ${staleToolCount} 个远端已删除的工具`"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M3 6h18" />
                <path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2" />
                <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
                <path d="M10 11v6M14 11v6" />
              </svg>
              <span class="absolute -right-1.5 -top-1.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-amber-500 px-1 text-[9px] font-bold leading-none text-white shadow-sm">{{ staleToolCount }}</span>
            </button>
            <!-- 定义变更：自动探测发现远端与本地不一致时，入口就在这里 -->
            <button
              v-if="canSave && canSyncMcp"
              type="button"
              class="relative inline-flex h-8 items-center justify-center gap-1 rounded-lg border px-2 shadow-sm transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-300 active:scale-[0.96]"
              :class="pendingChangeCount > 0
                ? 'border-violet-200 bg-violet-50/70 text-violet-600 hover:border-violet-300 hover:bg-violet-50 hover:text-violet-700'
                : 'border-gray-200 bg-white text-slate-400 hover:border-violet-200 hover:bg-violet-50/60 hover:text-violet-600'"
              @click="openChangesDrawer"
              v-tooltip="pendingChangeCount > 0
                ? `该服务有 ${pendingChangeCount} 项工具定义变更待确认（探测只记录差异，未改动任何工具）`
                : '查看工具定义变更历史（自动探测远端 tools/list 的差异）'"
              :aria-label="`查看工具定义变更历史，待确认 ${pendingChangeCount} 项`"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="9" />
                <path d="M12 7v5.2l3.2 2" />
              </svg>
              <span v-if="pendingChangeCount > 0" class="text-[11px] font-bold tabular-nums">{{ pendingChangeCount }}</span>
            </button>
          </div>
        </div>

        <!-- 批量操作条：桌面端位于头部下方；移动端改放底部吸底并留安全区 -->
        <div
          v-if="canSave && canPublishMcp && selectedToolIds.size > 0"
          class="hidden flex-wrap items-center gap-2 border-b border-primary/10 bg-primary/5 px-3 py-2 md:flex sm:px-4 animate-fade-in"
        >
          <span class="inline-flex items-center gap-1.5 text-[11px] font-semibold text-primary-dark">
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M9 11l3 3L22 4" />
              <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
            </svg>
            批量操作
            <span class="rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-bold text-primary-dark">{{ selectedToolIds.size }}</span>
          </span>
          <div class="ml-auto flex flex-wrap items-center gap-2">
            <button
              type="button"
              @click="clearToolSelection"
              class="rounded-md px-2 py-1 text-[11px] font-semibold text-slate-500 transition-colors hover:bg-white hover:text-slate-700"
            >
              取消选择
            </button>
            <button
              type="button"
              @click="batchUpdateStatus(true)"
              :disabled="!canManageSelectedTools || batchUpdating"
              class="inline-flex items-center gap-1.5 rounded-md bg-green-600 px-3 py-1.5 text-[11px] font-bold text-white shadow-sm transition-all hover:bg-green-700 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" />
                <circle cx="12" cy="12" r="3" />
              </svg>
              批量发布
            </button>
            <button
              type="button"
              @click="batchUpdateStatus(false)"
              :disabled="!canManageSelectedTools || batchUpdating"
              class="inline-flex items-center gap-1.5 rounded-md bg-slate-600 px-3 py-1.5 text-[11px] font-bold text-white shadow-sm transition-all hover:bg-slate-700 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49" />
                <path d="M14.084 14.158a3 3 0 0 1-4.242-4.242" />
                <path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143" />
                <path d="m2 2 20 20" />
              </svg>
              批量下线
            </button>
          </div>
        </div>

        <!-- 定义变更服务级提示条：探测发现差异时出现，一键进抽屉 -->
        <div
          v-if="canSave && canSyncMcp && pendingChangeCount > 0"
          class="flex flex-col gap-2 border-b border-violet-200 bg-violet-50/80 px-3 py-2.5 animate-fade-in sm:flex-row sm:items-center sm:justify-between sm:px-4"
        >
          <div class="flex min-w-0 items-center gap-2">
            <svg class="h-4 w-4 shrink-0 text-violet-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 7v5.2l3.2 2" />
            </svg>
            <span class="text-xs leading-snug text-violet-900">
              自动探测发现该服务有 <strong class="text-violet-800">{{ pendingChangeCount }} 处工具定义变更</strong>待确认。
              <span class="text-violet-700/80">探测只记录差异，没有改动任何工具。</span>
            </span>
          </div>
          <button
            type="button"
            class="inline-flex shrink-0 items-center justify-center gap-1 rounded-md bg-violet-600 px-3 py-1.5 text-xs font-bold text-white shadow-sm transition-all hover:bg-violet-700 active:scale-95"
            @click="openChangesDrawer"
          >
            查看差异
          </button>
        </div>

        <!-- 全待发布提示条（当服务启用且工具全部为待发布时展示） -->
        <div 
          v-if="isSelectedServerEnabled && isAllToolsUnpublished"
          class="flex flex-col gap-2 border-b border-amber-200 bg-amber-50/90 px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:px-4 animate-fade-in"
        >
          <div class="flex items-center gap-2 min-w-0">
            <InformationCircleIcon class="h-4 w-4 shrink-0 text-amber-600" />
            <span class="text-xs text-amber-900 leading-snug">
              当前服务下所有工具均为 <strong class="text-amber-800 underline decoration-amber-300">待发布</strong> 状态，智能体在配置与问答中<strong>无法搜索或调用</strong>这些工具。
            </span>
          </div>
          <button
            v-if="canManageSelectedTools && canPublishMcp"
            @click="publishAllCurrentServerTools"
            :disabled="isPublishingAllCurrent"
            class="inline-flex shrink-0 items-center justify-center rounded-md bg-amber-600 px-3 py-1.5 text-xs font-bold text-white shadow-sm transition-all hover:bg-amber-700 active:scale-95 disabled:opacity-50"
          >
            <ArrowPathIcon v-if="isPublishingAllCurrent" class="mr-1.5 h-3.5 w-3.5 animate-spin" />
            <SparklesIcon v-else class="mr-1.5 h-3.5 w-3.5" />
            {{ isPublishingAllCurrent ? '正在发布...' : '一键全部发布' }}
          </button>
        </div>

        <div class="custom-scrollbar flex-1 overflow-y-auto p-3 sm:p-4">
          <div v-if="toolsLoading" class="p-12 text-center">
            <ArrowPathIcon class="mx-auto h-8 w-8 animate-spin text-gray-200" />
          </div>
          <div v-else-if="tools.length === 0" class="p-12 text-center">
            <p class="text-sm text-gray-400">该服务下暂无同步到的工具，请点击同步按钮。</p>
          </div>
          <div v-else class="grid grid-cols-1 gap-3 sm:gap-4">
            <div 
              v-for="tool in tools" 
              :key="tool.id" 
              @click="canManageTool(tool) && toggleSelectTool(tool.id)"
              class="group flex min-w-0 flex-col gap-3 rounded-lg border p-3 transition-all sm:flex-row sm:items-start sm:justify-between sm:p-4"
              :class="[
                canManageTool(tool) ? 'cursor-pointer' : 'cursor-default',
                selectedToolIds.has(tool.id) ? 'border-primary bg-primary/5 shadow-sm' : 'border-gray-100 bg-gray-50/30 hover:border-primary/30'
              ]"
            >
              <div class="flex min-w-0 flex-1 items-start pr-0 sm:pr-4">
                <input 
                  v-if="canSave"
                  type="checkbox" 
                  :checked="selectedToolIds.has(tool.id)" 
                  :disabled="!canManageTool(tool)"
                  @click.stop="toggleSelectTool(tool.id)"
                  class="mr-3 mt-1 h-3.5 w-3.5 rounded border-gray-300 text-primary focus:ring-primary" 
                />
                <div class="min-w-0 flex-1">
                  <div class="mb-1 flex flex-wrap items-center gap-1.5">
                    <span class="text-sm font-bold text-gray-900 break-all">{{ tool.tool_name }}</span>
                    <span v-if="tool.usage_count > 0" class="inline-flex items-center rounded bg-primary/10 px-1.5 py-0.5 text-[9px] font-medium text-primary-dark" title="被智能体引用次数">
                      <LinkIcon class="mr-0.5 h-3 w-3" />{{ tool.usage_count }}
                    </span>
                    <span v-if="!isSelectedServerEnabled" class="rounded border border-amber-100 bg-amber-50 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-tighter text-amber-600">服务已禁用</span>
                    <span
                      v-else-if="tool.is_available === false"
                      class="cursor-help rounded border border-amber-100 bg-amber-50 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-tighter text-amber-600"
                      v-tooltip="'该工具在最近一次同步时已从远端消失，因此不能勾选给智能体、不能发布，测试台也无法执行。远端重新提供同名工具后，再次同步可恢复可用性；发布状态需重新确认（或重新发布）。若远端已改名，旧记录需删除整个服务重建。'"
                    >远端已删除</span>
                    <span v-else-if="tool.is_published" class="rounded border border-green-100 bg-green-50 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-tighter text-green-600">已发布</span>
                    <span v-else class="rounded border border-gray-200 bg-gray-100 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-tighter text-gray-400">待发布</span>
                    <!-- 必须放在上面那条 v-if/v-else-if/v-else 四态链**之外**：中间插一个
                         v-if 会把后面的 v-else-if / v-else 接到这个按钮上，结果是「定义
                         已变更」一出现，发布状态徽标就消失；而服务禁用／远端已删除的工具
                         又会同时显示矛盾的发布状态。 -->
                    <button
                      v-if="canSave && canSyncMcp && tool.is_available !== false && hasChangedTool(tool)"
                      type="button"
                      class="cursor-pointer rounded border border-violet-200 bg-violet-50 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-tighter text-violet-700 transition-colors hover:bg-violet-100"
                      v-tooltip="'远端这份工具的定义与本地生效的不一致，正在等人工确认。点开看差异；确认前智能体仍按本地旧定义调用。'"
                      @click.stop="openChangesDrawer"
                    >定义已变更</button>
                  </div>
                  <p class="line-clamp-2 text-xs leading-relaxed text-gray-600 dark:text-gray-400">
                    {{ tool.tool_description || '暂无描述' }}
                  </p>
                  <div class="mt-2 flex flex-wrap items-center gap-1" v-if="toolParamNames(tool).length">
                    <button
                      v-if="canManageTool(tool) && canPublishMcp"
                      type="button"
                      class="mr-1 inline-flex shrink-0 items-center gap-0.5 rounded border border-primary/20 bg-primary/5 px-1.5 py-0.5 text-[9px] font-medium text-primary hover:bg-primary/10"
                      v-tooltip="'设置哪些参数的值由凭据中心或用户上下文属性提供'"
                      @click.stop="openParamMark(tool)"
                    >
                      <KeyIcon class="h-2.5 w-2.5" />
                      参数设置<span v-if="configuredParamCount(tool)"> {{ configuredParamCount(tool) }}</span>
                    </button>
                    <code
                      v-for="(paramName, paramIdx) in toolParamNames(tool)"
                      :key="paramName"
                      role="button"
                      tabindex="0"
                      :title="toolParameterSchemaTitle(tool)"
                      :class="[
                        'items-center gap-0.5 rounded border px-1 text-[9px] transition-colors',
                        paramIdx >= 4 && !isToolParamsExpanded(tool.id) ? 'hidden md:inline-flex' : 'inline-flex',
                        isCredentialParam(tool, paramName)
                          ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                          : isContextParam(tool, paramName)
                            ? 'border-sky-200 bg-sky-50 text-sky-700'
                            : 'bg-white text-gray-500 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-400',
                        canManageTool(tool) && canPublishMcp
                          ? 'cursor-pointer hover:border-primary/25 hover:text-primary'
                          : 'cursor-default',
                      ]"
                      v-tooltip="isCredentialParam(tool, paramName)
                        ? `${paramName} 的值由凭据中心提供，模型看不到它。点击打开参数设置。`
                        : isContextParam(tool, paramName)
                          ? `${paramName} 的值由上下文属性 ${contextParamMap(tool)[paramName]} 自动注入，模型看不到它。点击打开参数设置。`
                          : (canManageTool(tool) && canPublishMcp
                              ? `点击打开参数设置，可把 ${paramName} 改为由凭据或上下文属性提供`
                              : `${paramName}｜完整参数定义：${toolParameterSchemaTitle(tool)}`)"
                      @click.stop="openParamMark(tool, paramName)"
                      @keydown.enter.stop="openParamMark(tool, paramName)"
                    >
                      <KeyIcon v-if="isCredentialParam(tool, paramName)" class="h-2.5 w-2.5" />
                      <UserIcon v-else-if="isContextParam(tool, paramName)" class="h-2.5 w-2.5" />
                      {{ paramName }}
                    </code>
                    <button
                      v-if="toolParamNames(tool).length > 4"
                      type="button"
                      class="inline-flex items-center rounded border border-primary/20 bg-primary/5 px-1.5 py-0.5 text-[9px] font-semibold text-primary md:hidden"
                      @click.stop="toggleToolParamsExpanded(tool.id)"
                    >
                      {{ isToolParamsExpanded(tool.id) ? '收起参数' : `+${toolParamNames(tool).length - 4} 参数` }}
                    </button>
                  </div>
                </div>
              </div>
              <!-- 桌面端：右侧紧凑图标操作 -->
              <div v-if="canSave" class="hidden shrink-0 flex-row items-center justify-end gap-2 md:flex sm:flex-col sm:items-end sm:space-y-0 sm:gap-2">
                <button 
                  @click.stop="openTester(tool)"
                  :disabled="!canManageTool(tool)"
                  class="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-primary/10 bg-white text-primary shadow-sm transition-all hover:border-primary/20 hover:bg-primary/5 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/20 active:scale-[0.96] disabled:cursor-not-allowed disabled:opacity-40 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:focus-visible:opacity-100"
                  v-tooltip="'在线测试'"
                  aria-label="在线测试"
                >
                  <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M10 2v7.31" />
                    <path d="M14 9.3V2" />
                    <path d="M8.5 2h7" />
                    <path d="M14 9.3a6.5 6.5 0 1 1-4 0" />
                    <path d="M5.52 16h12.96" />
                  </svg>
                </button>
                <button 
                  @click.stop="togglePublish(tool)"
                  :disabled="!canManageTool(tool) || !canPublishMcp"
                  class="inline-flex h-7 w-7 items-center justify-center rounded-lg border shadow-sm transition-all focus:outline-none focus-visible:ring-2 active:scale-[0.96] disabled:cursor-not-allowed disabled:opacity-40 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:focus-visible:opacity-100"
                  :class="tool.is_published ? 'border-gray-200 bg-white text-gray-500 hover:border-red-200 hover:bg-red-50/60 hover:text-red-600 focus-visible:ring-red-200' : 'border-transparent bg-primary text-white hover:bg-primary-dark focus-visible:ring-primary/30'"
                  v-tooltip="tool.is_published ? '下线该工具，智能体将不再可见' : '发布该工具，智能体配置中即可勾选'"
                  :aria-label="tool.is_published ? '下线该工具' : '发布该工具'"
                >
                  <svg v-if="tool.is_published" class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49" />
                    <path d="M14.084 14.158a3 3 0 0 1-4.242-4.242" />
                    <path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143" />
                    <path d="m2 2 20 20" />
                  </svg>
                  <svg v-else class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" />
                    <circle cx="12" cy="12" r="3" />
                  </svg>
                </button>
              </div>
              <!-- 移动端：底部 2 格等宽带文字触控按钮，告别 28px 纯图标盲点 -->
              <div
                v-if="canSave"
                class="grid grid-cols-2 gap-2 border-t border-gray-100 pt-2.5 dark:border-gray-800 md:hidden"
              >
                <button
                  type="button"
                  @click.stop="openTester(tool)"
                  :disabled="!canManageTool(tool)"
                  class="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-primary/20 bg-primary/5 text-xs font-semibold text-primary-dark transition-colors active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40 dark:border-primary/30 dark:bg-primary/15 dark:text-primary-hover"
                >
                  <BeakerIcon class="h-3.5 w-3.5" />
                  <span>在线测试</span>
                </button>
                <button
                  type="button"
                  @click.stop="togglePublish(tool)"
                  :disabled="!canManageTool(tool) || !canPublishMcp"
                  class="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border text-xs font-semibold transition-colors active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40"
                  :class="tool.is_published
                    ? 'border-gray-200 bg-white text-gray-700 hover:border-red-200 hover:text-red-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200'
                    : 'border-transparent bg-primary text-white hover:bg-primary-dark'"
                >
                  <span>{{ tool.is_published ? '下线工具' : '发布工具' }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- 移动端吸底批量操作条（含安全区留白） -->
        <div
          v-if="canSave && canPublishMcp && selectedToolIds.size > 0"
          class="shrink-0 border-t border-primary/20 bg-white px-3 pt-2.5 pb-[max(0.75rem,env(safe-area-inset-bottom))] shadow-[0_-4px_16px_rgba(15,23,42,0.06)] dark:border-gray-800 dark:bg-gray-900 md:hidden"
        >
          <div class="mb-2 flex items-center justify-between text-xs">
            <span class="font-semibold text-slate-700 dark:text-gray-200">
              已选 <span class="text-primary">{{ selectedToolIds.size }}</span> 个工具
            </span>
            <button
              type="button"
              @click="clearToolSelection"
              class="text-xs font-medium text-slate-500 hover:text-slate-700 dark:text-gray-400"
            >
              取消选择
            </button>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <button
              type="button"
              @click="batchUpdateStatus(true)"
              :disabled="!canManageSelectedTools || batchUpdating"
              class="inline-flex h-9 items-center justify-center rounded-lg bg-green-600 text-xs font-bold text-white shadow-sm active:scale-[0.98] disabled:opacity-50"
            >
              批量发布
            </button>
            <button
              type="button"
              @click="batchUpdateStatus(false)"
              :disabled="!canManageSelectedTools || batchUpdating"
              class="inline-flex h-9 items-center justify-center rounded-lg bg-slate-600 text-xs font-bold text-white shadow-sm active:scale-[0.98] disabled:opacity-50"
            >
              批量下线
            </button>
          </div>
        </div>
      </template>
    </div>

    <!-- Tool Tester Drawer -->
    <McpToolTester 
      v-if="toolToTest"
      :tool="toolToTest" 
      :is-open="showTester" 
      @close="showTester = false" 
    />

    <!-- Add Server Modal (Connection Wizard) -->
    <div v-if="showAddModal" class="fixed inset-0 z-[60] flex items-end justify-center bg-gray-900/50 p-0 backdrop-blur-sm sm:items-center sm:p-4">
      <div class="flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-t-2xl bg-white shadow-2xl animate-fade-in-up sm:rounded-xl">
        <!-- Wizard Header -->
        <div class="shrink-0 border-b border-gray-100 bg-gray-50/50 p-4 sm:p-6">
          <div class="flex items-center justify-between mb-4">
            <h3 class="text-lg font-bold text-gray-900">
              {{ isEditing ? '编辑配置' : (wizardStep === 1 ? '第一步：建立连接' : (wizardStep === 2 ? '第二步：确认工具并命名' : '第三步：完成与发布指引')) }}
            </h3>
            <div class="flex items-center space-x-1.5" v-if="!isEditing">
              <div class="h-2 rounded-full transition-all duration-300" :class="wizardStep === 1 ? 'bg-primary w-5' : 'bg-gray-200 w-2'"></div>
              <div class="h-2 rounded-full transition-all duration-300" :class="wizardStep === 2 ? 'bg-primary w-5' : 'bg-gray-200 w-2'"></div>
              <div class="h-2 rounded-full transition-all duration-300" :class="wizardStep === 3 ? 'bg-green-600 w-5' : 'bg-gray-200 w-2'"></div>
            </div>
          </div>
          <p class="text-xs text-gray-500">
            {{ wizardStep === 1
              ? (connectionInputTab === 'json'
                ? '粘贴 mcpServers JSON，解析后将自动连接并发现工具。'
                : '手动填写服务地址与鉴权，然后连接并发现工具。')
              : (wizardStep === 2
                ? `探测成功！共发现 ${discoveredTools.length} 个工具。请检查列表并为该服务命名。`
                : 'MCP 服务已成功接入系统，请发布工具以便在智能体中使用。') }}
          </p>
        </div>

        <!-- Wizard Step 1: Input -->
        <div v-if="wizardStep === 1" class="flex flex-1 flex-col gap-5 overflow-y-auto p-4 sm:p-6">
          <div
            v-if="!isEditing"
            class="flex items-center gap-1 rounded-lg bg-gray-100 dark:bg-gray-800 p-0.5"
          >
            <button
              type="button"
              class="flex-1 py-1.5 text-center text-xs font-semibold rounded-md transition-colors"
              :class="connectionInputTab === 'manual'
                ? 'bg-white shadow-sm text-gray-900'
                : 'text-gray-500 hover:text-gray-700'"
              @click="connectionInputTab = 'manual'"
            >
              手动填写
            </button>
            <button
              type="button"
              class="flex-1 py-1.5 text-center text-xs font-semibold rounded-md transition-colors flex items-center justify-center gap-1"
              :class="connectionInputTab === 'json'
                ? 'bg-white shadow-sm text-primary-dark'
                : 'text-gray-500 hover:text-gray-700'"
              @click="connectionInputTab = 'json'"
            >
              <DocumentDuplicateIcon class="w-3.5 h-3.5" />
              JSON 粘贴
            </button>
          </div>

          <!-- JSON 粘贴 Tab -->
          <div v-if="connectionInputTab === 'json' && !isEditing" class="space-y-3">
            <p class="text-[11px] text-gray-500 leading-relaxed">
              支持 Cursor / Claude Desktop 的
              <code class="px-1 bg-gray-100 rounded text-[10px]">mcpServers</code>
              配置（含 streamable_http）。点击下方按钮将解析并直接连接发现工具。
            </p>
            <textarea
              v-model="mcpJsonPaste"
              rows="8"
              placeholder='{ "mcpServers": { "mcp-trends-hub": { "type": "streamable_http", "url": "https://..." } } }'
              class="w-full px-3 py-2 text-xs border border-gray-200 rounded-lg focus:ring-2 focus:ring-primary outline-none font-mono bg-white text-gray-800 disabled:bg-gray-100"
              @keydown.stop
            />
            <p v-if="mcpJsonPasteHint" class="text-[10px] text-primary-dark leading-snug">{{ mcpJsonPasteHint }}</p>
            <p v-if="newServer.sse_url" class="text-[10px] text-gray-500 font-mono truncate" :title="newServer.sse_url">
              当前地址：{{ newServer.sse_url }}
            </p>
          </div>

          <!-- 手动填写区域与通用用户身份传递配置 -->
          <div class="contents">
            <div v-if="connectionInputTab === 'manual' || isEditing" class="order-1">
              <label class="block text-xs font-bold text-gray-700 uppercase tracking-wider mb-1.5 flex items-center">
                <LinkIcon class="w-3 h-3 mr-1" /> 服务地址（SSE / HTTP）
              </label>
              <input v-model="newServer.sse_url" placeholder="https://..." class="w-full px-3 py-2 text-sm border rounded-lg focus:ring-2 focus:ring-primary outline-none font-mono" />
              <p class="text-[10px] text-gray-400 mt-1">支持 MCP SSE 与 streamable HTTP（如 ModelScope）；连接时自动探测协议。</p>
            </div>

            <!-- 分割线：Header 配置和「身份传递」是两件不同的事——前者是服务怎么认
                 我们，后者是我们怎么告诉服务「现在是谁在调」。混在同一段里，容易
                 以为关掉 Header 就一起关掉了身份传递。 -->
            <div class="order-3 h-px shrink-0 bg-gray-300" aria-hidden="true"></div>

            <div class="order-3 rounded-lg border border-primary/10 bg-primary/5 p-3">
              <div class="flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <label class="text-xs font-bold text-gray-700">开启用户身份传递</label>
                    <button
                      type="button"
                      class="inline-flex h-4 w-4 items-center justify-center rounded-full border border-primary/25 text-[10px] font-bold text-primary"
                      title="用户身份传递说明"
                      @click="openAuthHelp('开启用户身份传递', '开启后，系统会把当前登录用户和当前智能体生成短期签名 UserContext，通过 X-Nanzi-User-Assertion 发送给当前 MCP。关闭时完全沿用原有身份认证方式。')"
                    >?</button>
                  </div>
                  <p class="mt-1 text-[10px] leading-relaxed text-gray-500">
                    关闭时保持原有 MCP 调用方式；开启后仅为当前 MCP 增加签名用户身份。签名私钥由系统自动生成并加密保存，业务方只使用公钥验签。
                  </p>
                  <p v-if="userAssertionPendingSave" class="mt-1 text-[10px] font-semibold leading-relaxed text-primary">
                    当前开关尚未保存：签名私钥在保存时才生成，未保存前无法发送带签名的连接测试。
                  </p>
                </div>
                <Switch
                  :model-value="newServer.user_assertion_enabled"
                  aria-label="开启用户身份传递"
                  @update:model-value="newServer.user_assertion_enabled = $event"
                />
              </div>

              <div v-if="newServer.user_assertion_enabled" class="mt-4 space-y-3 border-t border-primary/10 pt-3">
                <div>
                  <div class="mb-1 flex items-center gap-1.5">
                    <label class="text-[11px] font-semibold text-gray-700">MCP Audience（系统生成）</label>
                    <button
                      type="button"
                      class="inline-flex h-4 w-4 items-center justify-center rounded-full border border-primary/25 text-[10px] font-bold text-primary"
                      title="Audience 说明"
                      @click="openAuthHelp('MCP Audience 在哪里使用？', '系统会按当前 MCP 的 server_id 自动生成 Audience，例如 mcp:当前MCP的ID。业务方把这个只读值配置为验签时的 aud 期望值，用来防止其他 MCP 接受本 MCP 的身份断言。用户不需要填写。')"
                    >?</button>
                  </div>
                  <div class="flex items-center gap-2">
                    <input
                      :value="mcpAudienceValue"
                      readonly
                      aria-label="当前 MCP Audience"
                      class="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-3 py-2.5 text-sm font-mono text-gray-600 outline-none disabled:bg-gray-100 read-only:bg-gray-100"
                    />
                    <button
                      v-if="mcpAudienceValue !== '保存后由系统自动生成'"
                      type="button"
                      class="shrink-0 rounded border border-primary/20 bg-primary/5 px-2 py-1.5 text-[10px] font-semibold text-primary-dark hover:bg-primary/10"
                      aria-label="复制 Audience"
                      @click="copyMcpValue(mcpAudienceValue, 'Audience')"
                    >{{ copiedMcpValue === 'Audience' ? '已复制' : '复制 Audience' }}</button>
                  </div>
                </div>

                <div>
                  <div class="mb-1 flex items-center gap-1.5">
                    <label class="text-[11px] font-semibold text-gray-700">签名 Issuer（系统固定）</label>
                    <button
                      type="button"
                      class="inline-flex h-4 w-4 items-center justify-center rounded-full border border-primary/25 text-[10px] font-bold text-primary"
                      title="Issuer 说明"
                      @click="openAuthHelp('签名 Issuer 在哪里使用？', 'Issuer 表示这份用户身份签名由谁签发。系统固定使用 nanzi-platform。业务方把这个只读值配置为验签时的 iss 期望值，用户不需要填写。')"
                    >?</button>
                  </div>
                  <div class="flex items-center gap-2">
                    <input
                      :value="mcpIssuerValue"
                      readonly
                      aria-label="当前 MCP 签名 Issuer"
                      class="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-3 py-2.5 text-sm font-mono text-gray-600 outline-none disabled:bg-gray-100 read-only:bg-gray-100"
                    />
                    <button
                      type="button"
                      class="shrink-0 rounded border border-primary/20 bg-primary/5 px-2 py-1.5 text-[10px] font-semibold text-primary-dark hover:bg-primary/10"
                      aria-label="复制 Issuer"
                      @click="copyMcpValue(mcpIssuerValue, 'Issuer')"
                    >{{ copiedMcpValue === 'Issuer' ? '已复制' : '复制 Issuer' }}</button>
                  </div>
                </div>

                <div class="rounded-md border border-primary/10 bg-white/70 p-2.5 text-[10px] leading-relaxed text-gray-500">
                  <div class="flex items-center gap-1.5 font-semibold text-gray-700">
                    <span>默认透传字段</span>
                    <button
                      type="button"
                      class="inline-flex h-4 w-4 items-center justify-center rounded-full border border-primary/25 text-[10px] font-bold text-primary"
                      title="默认透传字段说明"
                      @click="openPayloadHelp"
                    >?</button>
                  </div>
                  <p class="mt-1">用户身份结构为 user_context + custom_attributes，业务 MCP 通过验签后的 user_context.user_id 关联业务用户。</p>
                </div>

                <div class="rounded-md border border-primary/10 bg-white/70 p-2.5 text-[10px] leading-relaxed text-gray-500">
                  <div class="flex items-center gap-1.5 font-semibold text-gray-700">
                    <span>公钥获取地址（JWKS）</span>
                    <button
                      type="button"
                      class="inline-flex h-4 w-4 items-center justify-center rounded-full border border-primary/25 text-[10px] font-bold text-primary"
                      title="业务方如何使用"
                      @click="openAuthHelp('业务方如何使用公钥验签？', `业务 MCP 不需要获取或保存 NanZi 私钥，只需配置当前 MCP 的 JWKS 地址。示例：GET ${mcpJwksUrl || 'https://<NanZi域名>/.well-known/nanzi/mcp/<server_id>/jwks.json'}，缓存返回的公钥；收到 X-Nanzi-User-Assertion 后，根据 JWT Header 的 kid 选择公钥并验证签名，同时校验 iss、aud、exp、iat 和 jti。验签成功后，从 user_context.user_id 关联业务用户。例如：const userId = claims.user_context.user_id。关闭本开关的 MCP 不会发送这个 Header。`)"
                    >?</button>
                  </div>
                  <div v-if="mcpJwksUrl" class="mt-2 flex items-center gap-2">
                    <input
                      :value="mcpJwksUrl"
                      readonly
                      aria-label="当前 MCP 公钥获取地址"
                      class="min-w-0 flex-1 rounded border border-gray-200 bg-white px-2 py-1.5 font-mono text-[10px] text-gray-600 outline-none disabled:bg-gray-100 read-only:bg-gray-100"
                    />
                    <button
                      type="button"
                      class="shrink-0 rounded border border-primary/20 bg-primary/5 px-2 py-1.5 font-semibold text-primary-dark hover:bg-primary/10"
                      aria-label="复制 JWKS 地址"
                      @click="copyJwksUrl"
                    >{{ copiedMcpValue === 'JWKS 地址' ? '已复制' : '复制 JWKS 地址' }}</button>
                  </div>
                  <p v-else class="mt-1">保存 MCP 后，系统会生成当前 MCP 专属地址；业务方访问该地址获取公钥。</p>
                </div>

                <div class="flex items-center justify-between gap-3 rounded-md border border-primary/20 bg-primary/5 p-2.5">
                  <div class="min-w-0 text-[10px] leading-relaxed text-primary-dark">
                    <div class="font-semibold">业务方接入示例</div>
                    <p>自动带入上面的 Audience、Issuer 和 JWKS 地址，生成可复制的验签示例。</p>
                  </div>
                  <button
                    type="button"
                    class="shrink-0 rounded-lg bg-primary px-3 py-2 text-[10px] font-semibold text-white shadow-sm hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-50"
                    :disabled="!mcpJwksUrl"
                    @click="openMcpCodeModal"
                  >一键生成调用模拟代码</button>
                </div>
              </div>
            </div>
          
            <!-- Authorization：固定 Token 与凭据中心二选一 -->
            <div v-if="connectionInputTab === 'manual' || isEditing" class="order-2 rounded-lg border border-primary/10 bg-primary/5 p-3">
              <div class="flex items-center justify-between gap-3">
                <div class="min-w-0">
                  <label class="block text-xs font-bold text-gray-700">Authorization</label>
                  <p class="mt-1 text-[10px] leading-relaxed text-gray-500">Bearer 前缀固定，只填写 Token。</p>
                </div>
                <Switch
                  :model-value="authorizationEnabled"
                  aria-label="Authorization 开关"
                  @update:model-value="updateAuthorizationEnabled"
                />
              </div>

              <template v-if="authorizationEnabled">
                <!-- 来源二选一。新建时也能选凭据：先记在 pendingBindings，保存拿到 id 后补写 -->
                <div class="mt-3 inline-flex rounded-lg bg-white p-0.5 ring-1 ring-primary/10">
                  <button
                    type="button"
                    class="rounded-md px-2.5 py-1 text-[10px] font-semibold"
                    :class="authSource === 'token' ? 'bg-primary text-white' : 'text-gray-600 hover:bg-gray-50'"
                    @click="authSource = 'token'"
                  >固定 Token</button>
                  <button
                    type="button"
                    class="rounded-md px-2.5 py-1 text-[10px] font-semibold"
                    :class="authSource === 'credential' ? 'bg-emerald-600 text-white' : 'text-gray-600 hover:bg-gray-50'"
                    @click="authSource = 'credential'"
                  >来自凭据中心</button>
                </div>

                <!-- 固定 Token：服务级默认值，全平台共用 -->
                <div v-if="authSource === 'token'" class="mt-3">
                  <div class="flex items-center gap-2">
                    <span class="shrink-0 rounded border border-primary/10 bg-white px-2 py-2 font-mono text-xs text-gray-500">Bearer</span>
                    <input
                      :value="(authorizationEditing || !hasSavedAuthorizationToken) ? authorizationToken : '********'"
                      type="password"
                      :readonly="isEditing && hasSavedAuthorizationToken && !authorizationEditing"
                      placeholder="请输入 Token"
                      aria-label="Authorization Token"
                      class="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs font-mono outline-none focus:ring-1 focus:ring-primary read-only:bg-gray-100"
                      @input="handleAuthorizationInput"
                    />
                    <button
                      v-if="isEditing && hasSavedAuthorizationToken && !authorizationEditing"
                      type="button"
                      class="shrink-0 rounded border border-primary/20 bg-white px-2.5 py-2 text-[10px] font-semibold text-primary-dark hover:bg-primary/5"
                      @click="startAuthorizationEdit"
                    >编辑</button>
                    <button
                      v-else-if="isEditing && hasSavedAuthorizationToken && authorizationEditing"
                      type="button"
                      class="shrink-0 rounded border border-gray-200 bg-white px-2.5 py-2 text-[10px] font-semibold text-gray-600 hover:bg-gray-50"
                      @click="cancelAuthorizationEdit"
                    >取消</button>
                  </div>
                  <p v-if="isEditing && hasSavedAuthorizationToken" class="mt-2 text-[10px] leading-relaxed text-amber-600">已配置 Token 不会回显；点击“编辑”后填写新 Token，保存后才会替换。</p>
                  <p v-if="verifyReusesSavedAuth && !authorizationEditing" class="mt-1 text-[10px] leading-relaxed text-gray-500">“连接并发现工具”与保存都会沿用已保存的 Token。</p>
                  <p v-if="verifyAddressChanged && !authorizationEditing" class="mt-1 text-[10px] leading-relaxed text-gray-500">地址已变更，测试与保存会继续沿用已保存的 Token；如需更换请点击“编辑”。</p>
                  <!-- 二选一必须诚实：还有绑定在，实际走的就不是这个 Token -->
                  <p v-if="mcpBinding" class="mt-2 rounded border border-amber-200 bg-amber-50 px-2 py-1 text-[10px] leading-relaxed text-amber-800">
                    你还有一条凭据绑定（<code>{{ mcpBinding.secret_key }}</code>）没解除，调用时会用它盖过这里的固定 Token。要真正走固定 Token，请切到「来自凭据中心」解除绑定。
                  </p>
                </div>

                <!-- 来自凭据中心：每人用自己的，盖过固定 Token -->
                <div v-else class="mt-3">
                  <div class="flex items-center gap-2">
                    <div class="min-w-0 flex-1">
                      <CredentialPicker
                        v-model="mcpBindingSecretId"
                        scene="mcp"
                        placeholder="未绑定 —— 这条服务没有可用的 Authorization"
                        @picked="onMcpBindingPicked"
                      />
                    </div>
                    <button
                      type="button"
                      :disabled="mcpBindingBusy"
                      class="shrink-0 rounded-lg bg-emerald-600 px-3 py-2 text-[10px] font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                      @click="saveMcpBinding"
                    >
                      {{ mcpBindingBusy ? '保存中…' : mcpBindingSecretId ? '保存绑定' : '解除绑定' }}
                    </button>
                  </div>
                  <!-- Header 值不在这页编辑，取哪一部分只能靠绑定记录表达 -->
                  <div v-if="mcpBindingSecretId" class="mt-2">
                    <SecretFieldSelect
                      v-model="mcpBindingValuePath"
                      :secret-id="mcpBindingSecretId"
                      compact
                      @loaded="onMcpBindingFieldsLoaded"
                    />
                  </div>
                  <p
                    v-if="mcpPersonalScopeNotice && !mcpBindingError"
                    class="mt-1.5 rounded bg-amber-50 px-2 py-1 text-[10px] leading-relaxed text-amber-700"
                  >{{ mcpPersonalScopeNotice }}</p>
                  <p v-if="mcpBindingError" class="mt-1.5 text-[10px] text-red-600">{{ mcpBindingError }}</p>
                  <!-- 只给标识不够：这条凭据是多字段时，不写清楚取哪一个，
                       用户没法确认 Authorization 里到底会填什么 -->
                  <p v-else-if="mcpBinding" class="mt-1.5 flex flex-wrap items-center gap-1 text-[10px] text-emerald-700">
                    <span>当前生效：</span>
                    <SecretBindingLabel
                      :secret-key="mcpBinding.secret_key"
                      :format="mcpBinding.value_format"
                      :template="mcpBinding.value_template"
                      :value-path="mcpBinding.value_path"
                    />
                  </p>
                  <p v-else class="mt-1.5 text-[10px] leading-relaxed text-gray-500">
                    绑定后只对你自己生效。需要先到「个人中心 → 我的凭据」建一条允许 MCP 场景的凭据。
                  </p>

                  <!-- 平台服务：按所选凭据作用域动态说明（系统共享凭据全平台生效；个人凭据仅本人可用） -->
                  <div
                    v-if="scope === 'global' && mcpBindingPicked?.owner_scope === 'system'"
                    class="mt-2 rounded border border-emerald-200 bg-emerald-50 px-2 py-1.5 text-[10px] leading-relaxed text-emerald-800"
                  >
                    <b>系统级全局绑定：</b>所选为系统共享凭据，保存后将作为全平台默认凭据对所有已授权用户的调用生效；个人用户仍可在「个人中心 → 我的 MCP → 平台服务」绑定自己的凭据覆盖。
                  </div>
                  <div
                    v-else-if="scope === 'global' && !mcpPersonalScopeNotice"
                    class="mt-2 rounded border border-amber-200 bg-amber-50 px-2 py-1.5 text-[10px] leading-relaxed text-amber-800"
                  >
                    <b>这是平台服务。</b>选择<strong>系统共享凭据</strong>将作为全局绑定对全平台生效；若选择你自己的<strong>个人凭据</strong>，则仅对你自己的调用生效（别人拿不到值）。
                  </div>
                </div>
              </template>

              <!-- 关掉 Authorization 却还留着绑定时要提醒：绑定会继续往请求头里塞值 -->
              <p v-if="!authorizationEnabled && mcpBinding" class="mt-2 rounded border border-amber-200 bg-amber-50 px-2 py-1 text-[10px] leading-relaxed text-amber-800">
                开关关掉了，但你还绑着 <code>{{ mcpBinding.secret_key }}</code>——它仍会被注入到 Authorization 头。要彻底不用鉴权，请打开开关切到「来自凭据中心」解除绑定。
              </p>
            </div>

            <!-- 分割线：Authorization 是「服务怎么认我们」的主入口，其他 Header 是次要补充。
                 不加线的话两块连成一片，看起来像同一个开关的不同部分。 -->
            <div class="order-2 h-px shrink-0 bg-gray-300" aria-hidden="true"></div>

            <!-- Dynamic Headers Editor -->
            <div v-if="connectionInputTab === 'manual' || isEditing" class="order-2">
              <div class="mb-2 flex items-center justify-between gap-3">
                <div>
                  <div class="flex items-center gap-1.5">
                    <label class="block text-xs font-bold uppercase tracking-wider text-gray-700">其他 Header（可选）</label>
                    <button
                      type="button"
                      class="inline-flex h-4 w-4 items-center justify-center rounded-full border border-primary/25 text-[10px] font-bold text-primary"
                      title="其他 Header 配置说明"
                      aria-label="其他 Header 配置说明"
                      @click="openAuthHelp('其他 Header 怎么配？', MCP_HEADER_HELP)"
                    >?</button>
                  </div>
                </div>
                <button v-if="!isEditing" type="button" @click="toggleHeaderMode" class="flex items-center text-[10px] font-bold text-primary hover:underline">
                  <component :is="headerMode === 'simple' ? CodeBracketIcon : ListBulletIcon" class="mr-1 h-3 w-3" />
                  切换到{{ headerMode === 'simple' ? '高级 JSON' : '可视化列表' }}
                </button>
              </div>

              <div v-if="headerMode === 'simple'" class="space-y-3">
                <div class="max-h-[180px] space-y-2 overflow-y-auto rounded-lg border border-gray-100 bg-gray-50 p-3 custom-scrollbar">
                  <div v-for="(pair, index) in headerPairs" :key="index">
                    <!-- 待删除行：只留撤销入口 -->
                    <div v-if="pair.existing && pair.removed" class="flex items-center gap-2">
                      <span class="min-w-0 flex-1 text-xs text-gray-400 line-through">{{ pair.key }}</span>
                      <span class="flex-1 text-[10px] text-red-500">保存后删除</span>
                      <button type="button" class="shrink-0 text-[10px] font-semibold text-primary-dark hover:underline" @click="restoreHeaderPair(index)">撤销</button>
                    </div>

                    <!-- 常规行：名称 + [值来源下拉 | 值] + 删除。
                         切换来源、插入上下文属性、清空、解绑、删除全部收在左侧下拉里：
                         平铺一排图标会把值区挤成一条缝，按钮数量还随状态变、列不对齐。 -->
                    <div v-else class="flex items-center gap-2">
                      <input
                        v-model="pair.key"
                        :readonly="pair.existing || Boolean(bindingOfHeader(pair.key))"
                        placeholder="名称（如 X-Tenant）"
                        class="w-[124px] shrink-0 rounded border px-2.5 py-1.5 font-mono text-[11.5px] outline-none focus:ring-1 focus:ring-primary read-only:bg-gray-100 read-only:text-gray-500"
                        @input="pair.changed = true; authHeadersTouched = true"
                      />

                      <!-- min-h 固定住行高：三种状态的内容高度不同（输入框 ~29px、
                           凭据标识只有一行文字），不固定的话切到「凭据」整行会矮一截。 -->
                      <div
                        class="flex min-h-[32px] min-w-0 flex-1 items-stretch overflow-hidden rounded border bg-white focus-within:ring-1 focus-within:ring-primary"
                        :class="headerSourceOf(pair) === 'cred'
                          ? 'border-emerald-200'
                          : (headerSourceOf(pair) === 'context' ? 'border-sky-200' : 'border-gray-200')"
                      >
                        <McpHeaderSourceMenu
                          :source="headerSourceOf(pair)"
                          :has-value="headerValueFilled(pair)"
                          :has-stash="Boolean(pair.stashValue)"
                          @manual="headerSourceToManual(index)"
                          @insert-context="headerSourceInsertContext(index)"
                          @bind-credential="openHeaderBind(pair.key)"
                          @change-credential="openHeaderBind(pair.key)"
                          @clear="clearHeaderValue(index)"
                          @unbind="unbindHeaderCredential(index)"
                          @remove="removeHeaderPair(index)"
                        />

                        <div class="flex min-w-0 flex-1 items-center">
                          <!-- 凭据态：值根本不在服务配置里，只交代来源 -->
                          <SecretBindingLabel
                            v-if="headerSourceOf(pair) === 'cred'"
                            class="flex min-w-0 items-center px-2.5"
                            compact
                            :secret-key="bindingOfHeader(pair.key)?.secret_key"
                            :format="bindingOfHeader(pair.key)?.value_format"
                            :template="bindingOfHeader(pair.key)?.value_template"
                            :value-path="bindingOfHeader(pair.key)?.value_path"
                          />
                          <!-- 自己填：解锁后直接编辑 -->
                          <input
                            v-else-if="pair.editing"
                            v-model="pair.value"
                            :data-header-value-index="index"
                            type="text"
                            placeholder="固定值，或用左侧 ▾ 插入 {user.属性}"
                            class="w-full border-0 bg-transparent px-2.5 py-1.5 font-mono text-[11.5px] outline-none"
                            :class="headerHasContextExpr(pair.value) ? 'font-semibold text-sky-800' : 'text-gray-700'"
                            @input="pair.changed = true; authHeadersTouched = true"
                          />
                          <!-- 未解锁：表达式芯片 / 掩码 / 空值，点一下即可编辑。
                               回显里的 {user.xxx} 不是秘密，后端只放行表达式、其余仍是 ******** -->
                          <button
                            v-else
                            type="button"
                            class="w-full min-w-0 px-2.5 py-1.5 text-left text-[11.5px]"
                            title="点击编辑这一行的值"
                            @click="unlockHeaderValue(index)"
                          >
                            <template v-if="headerHasContextExpr(pair.maskedValue)">
                              <span class="mr-1.5 shrink-0 font-semibold text-sky-800">上下文注入</span>
                              <template v-for="(part, partIndex) in headerDisplayParts(pair.maskedValue)" :key="partIndex">
                                <code
                                  v-if="part.kind === 'expr'"
                                  class="mr-1 rounded bg-sky-50 px-1 py-0.5 font-mono text-[10px] text-sky-700 ring-1 ring-inset ring-sky-200"
                                >{{ part.text }}</code>
                                <span v-else class="mr-1 font-mono tracking-widest text-gray-400">{{ part.text }}</span>
                              </template>
                            </template>
                            <span v-else-if="pair.maskedValue" class="font-mono tracking-widest text-gray-400">{{ pair.maskedValue }}</span>
                            <span v-else class="text-gray-400">{{ pair.existing ? '已清空（保存后不再发送该 Header）' : '空值（保存时忽略）' }}</span>
                          </button>
                        </div>
                      </div>

                      <button
                        type="button"
                        class="shrink-0 rounded p-1.5 text-gray-400 hover:text-red-500"
                        aria-label="删除 Header"
                        @click="removeHeaderPair(index)"
                      >
                        <TrashIcon class="h-4 w-4" />
                      </button>

                      <!-- 从下拉选「插入上下文属性」后在此展开：不渲染触发器，浮层自己按值区定位 -->
                      <McpContextAttrPicker
                        v-if="pair.contextPickerOpen"
                        mode="insert"
                        hide-trigger
                        default-open
                        @insert="(expr: string) => insertHeaderContextVar(index, expr)"
                        @close="closeHeaderContextPicker(index)"
                      />
                    </div>

                    <!-- 行内说明压成单行：文案一长就折行，把行高撑开、和相邻行错位。
                         完整规则放 title（悬停可见），这里只留一句能扫过去的短句。 -->
                    <div
                      v-if="pair.stashValue"
                      class="ml-[132px] mt-1 truncate text-[10px] text-gray-400"
                      :title="`切换来源前的值 ${pair.stashValue} 已暂存；选「解绑凭据」或切回「自己填」会自动还原`"
                    >
                      原值 <b class="text-sky-700">{{ pair.stashValue }}</b> 已暂存，解绑后还原
                    </div>
                    <div
                      v-else-if="headerSourceOf(pair) === 'context'"
                      class="ml-[132px] mt-1 truncate text-[10px] text-gray-400"
                      title="运行时按每位登录用户各自的属性取值；取不到值时跳过这个 Header，不会发送占位符原文"
                    >
                      按当前用户取值 · 缺失则跳过
                    </div>
                  </div>

                  <button type="button" @click="addHeaderPair" class="mt-2 flex items-center text-[10px] font-bold text-primary hover:underline">
                    <PlusIcon class="mr-1 h-3 w-3" /> 继续添加
                  </button>
                </div>
              </div>
              <div v-else>
                <textarea v-model="newServer.auth_headers" rows="4" @input="authHeadersTouched = true" class="w-full rounded-lg border bg-gray-900 px-3 py-2 font-mono text-sm text-green-400 outline-none focus:ring-2 focus:ring-primary" placeholder='{}'></textarea>
              </div>
            </div>
          </div>
        </div>

        <!-- Wizard Step 2: Preview -->
        <div v-else-if="wizardStep === 2" class="flex-1 space-y-5 overflow-y-auto p-4 sm:p-6">
          <div
            v-if="verifyContextSkipped.length"
            class="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] leading-relaxed text-amber-800"
          >
            <span class="shrink-0 font-bold">!</span>
            <div>
              本次探测跳过了依赖用户上下文的 Header：
              <span class="font-mono font-semibold">{{ verifyContextSkipped.join('、') }}</span>
              （当前账号没有对应属性值）。真实调用会按每位登录用户的属性分别注入，不受影响。
            </div>
          </div>
          <div>
            <label class="block text-xs font-bold text-gray-700 uppercase tracking-wider mb-1.5">服务显示名称</label>
            <div class="flex items-stretch rounded-lg border border-gray-200 overflow-hidden focus-within:ring-2 focus-within:ring-primary/40">
              <span
                class="shrink-0 px-2.5 py-2 text-sm font-mono bg-gray-100 text-gray-500 border-r border-gray-200 select-all"
                :title="`${namePrefix}（归属编码：当前账号 ${myUserName || '未知'}）`"
              >{{ namePrefix }}</span>
              <input
                v-model="serverNameSuffix"
                type="text"
                placeholder="自定义后缀，如 hcp"
                class="flex-1 min-w-0 border-0 px-3 py-2 text-sm font-mono outline-none focus:ring-0"
                :aria-invalid="Boolean(serverNameSuffixError)"
                @keydown.stop
              />
            </div>
            <p v-if="serverNameSuffixError" class="mt-1.5 text-[11px] font-medium text-rose-600 dark:text-rose-400">
              {{ serverNameSuffixError }}
            </p>
            <p class="mt-1.5 text-[10px] text-gray-400 leading-relaxed">
              完整名称：
              <span class="font-mono text-gray-600">{{ newServer.server_name || `${namePrefix}…` }}</span>
            </p>
          </div>

          <div>
            <label class="block text-xs font-bold text-gray-700 uppercase tracking-wider mb-1.5">
              备注
              <span class="ml-1 font-normal text-gray-400 normal-case tracking-normal">选填</span>
            </label>
            <textarea
              v-model="newServer.remark"
              rows="2"
              maxlength="500"
              placeholder="简要说明该 MCP 的用途，便于在挂载与列表中识别"
              class="w-full px-3 py-2 text-sm border rounded-lg focus:ring-2 focus:ring-primary outline-none resize-none"
            />
          </div>

          <div>
            <label class="block text-xs font-bold text-gray-700 uppercase tracking-wider mb-1.5">
              业务分组
              <span class="ml-1 font-normal text-gray-400 normal-case tracking-normal">选填</span>
            </label>
            <input
              v-model="newServer.group_name"
              list="mcp-group-name-options"
              maxlength="64"
              placeholder="例如：研发效能 / 数据平台（留空即「未分组」）"
              class="w-full px-3 py-2 text-sm border rounded-lg focus:ring-2 focus:ring-primary outline-none"
            />
            <p class="mt-1 text-[10px] text-gray-400 leading-relaxed">
              只影响「MCP 工具集」左栏的分组页签与筛选，不改动服务配置与调用链路。
            </p>
          </div>
          
          <div>
            <label class="block text-xs font-bold text-gray-700 uppercase tracking-wider mb-2">发现的工具预览</label>
            <div class="bg-gray-50 rounded-lg border border-gray-100 max-h-[250px] overflow-y-auto divide-y divide-gray-200 custom-scrollbar">
              <div v-for="tool in discoveredTools" :key="tool.name" class="p-3">
                <div class="text-xs font-bold text-gray-800">{{ tool.name }}</div>
                <div class="text-[10px] text-gray-500 line-clamp-1">{{ tool.description || '无描述' }}</div>
              </div>
            </div>
          </div>
        </div>

        <!-- Wizard Step 3: Success & Publish Guide -->
        <div v-else-if="wizardStep === 3" class="flex-1 space-y-4 overflow-y-auto p-4 sm:p-6">
          <!-- 成功状态卡片 -->
          <div class="rounded-xl border border-green-200 bg-green-50/70 p-4 text-center">
            <div class="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-green-100 text-green-600 mb-2">
              <CheckCircleIcon class="h-7 w-7" />
            </div>
            <h4 class="text-sm font-bold text-gray-900">MCP 服务添加成功！</h4>
            <p class="mt-1 text-xs text-gray-600">
              已成功接入 <span class="font-mono font-bold text-gray-800">{{ createdServer?.server_name || newServer.server_name }}</span>，
              共发现 <span class="font-bold text-green-700">{{ discoveredTools.length }}</span> 个工具。
            </p>
          </div>

          <!-- 重要提示与发布操作指引 -->
          <div class="rounded-xl border border-amber-200 bg-amber-50/60 p-4 space-y-3">
            <div class="flex items-start gap-2.5">
              <span class="inline-flex items-center justify-center px-1.5 py-0.5 rounded text-[10px] font-bold bg-amber-500 text-white shrink-0 mt-0.5">
                重要提示
              </span>
              <div class="space-y-1 text-xs text-amber-950 leading-relaxed">
                <p class="font-bold">
                  新接入的 MCP 工具默认处于 <span class="text-amber-800 underline decoration-amber-400">「未发布」</span> 状态。
                </p>
                <p class="text-gray-600 text-[11px]">
                  未发布的工具不会出现在智能体编排挂载列表中。必须先进行<span class="font-semibold text-gray-900">「发布」</span>，智能体方可正常识别与调用。
                </p>
              </div>
            </div>

            <!-- 操作引导提示 -->
            <div class="pt-2.5 border-t border-amber-200/60 space-y-2">
              <div class="text-[11px] font-bold text-gray-700 flex items-center gap-1">
                <SparklesIcon class="w-3.5 h-3.5 text-amber-600" />
                如何发布工具？
              </div>
              <div class="grid grid-cols-1 gap-2 text-[11px]">
                <div class="flex items-start gap-2 rounded-lg bg-white/80 p-2.5 border border-amber-100">
                  <span class="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-amber-100 text-[10px] font-bold text-amber-800 mt-0.5">1</span>
                  <span class="text-gray-700 leading-relaxed">
                    点击下方 <strong>【一键全部发布】</strong> 按钮，系统将立即将该服务下的所有工具批量发布。
                  </span>
                </div>
                <div class="flex items-start gap-2 rounded-lg bg-white/80 p-2.5 border border-amber-100">
                  <span class="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-amber-100 text-[10px] font-bold text-amber-800 mt-0.5">2</span>
                  <span class="text-gray-700 leading-relaxed">
                    或点击 <strong>【前往工具列表】</strong>，在右侧工具列表中选择工具点击 <strong>【发布】</strong> 或 <strong>【批量发布】</strong>。
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Wizard Footer -->
        <div class="flex shrink-0 flex-col-reverse gap-3 border-t border-gray-100 bg-gray-50 p-4 sm:flex-row sm:items-center sm:justify-between sm:p-6">
          <button
            v-if="wizardStep !== 3"
            type="button"
            :disabled="savingServer"
            @click="closeWizard"
            class="px-4 py-2 text-sm font-medium text-gray-500 hover:text-gray-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            取消
          </button>
          <button 
            v-else
            @click="closeWizard" 
            class="px-4 py-2 text-sm font-medium text-gray-500 hover:text-gray-700"
          >
            稍后手动发布
          </button>
          
          <div class="flex flex-col gap-2 sm:flex-row sm:space-x-3 sm:gap-0">
            <button v-if="wizardStep === 2" @click="wizardStep = 1" class="px-4 py-2 text-sm font-medium text-primary hover:underline">返回修改</button>
            
            <button 
              v-if="wizardStep === 1 && connectionInputTab === 'json' && !isEditing"
              @click="applyMcpJsonPaste({ connect: true })" 
              :disabled="verifying"
              class="flex items-center justify-center rounded-lg bg-primary px-4 py-2.5 text-sm font-bold text-white shadow-lg shadow-indigo-600/20 transition-all hover:bg-primary-dark disabled:opacity-50 sm:px-6 sm:py-2"
            >
              <ArrowPathIcon v-if="verifying" class="mr-2 h-4 w-4 animate-spin" />
              {{ verifying ? '正在连接并发现工具...' : '解析并连接发现工具' }}
            </button>

            <template v-else-if="wizardStep === 1 && userAssertionPendingSave">
              <button
                @click="handleVerify({ skipUserAssertion: true })"
                :disabled="verifying || savingServer"
                class="px-4 py-2 text-sm font-medium text-gray-500 hover:text-gray-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                仅测试连接（不含透传）
              </button>
              <button
                @click="saveAndEnableUserAssertion"
                :disabled="savingServer || verifying"
                class="flex items-center justify-center rounded-lg bg-green-600 px-4 py-2.5 text-sm font-bold text-white shadow-lg shadow-green-600/20 transition-all hover:bg-green-700 disabled:cursor-not-allowed disabled:opacity-50 sm:px-6 sm:py-2"
              >
                <ArrowPathIcon v-if="savingServer" class="mr-2 h-4 w-4 animate-spin" />
                {{ savingServer ? '正在保存...' : '保存并启用透传' }}
              </button>
            </template>

            <button 
              v-else-if="wizardStep === 1"
              @click="handleVerify()" 
              :disabled="verifying"
              class="flex items-center justify-center rounded-lg bg-primary px-4 py-2.5 text-sm font-bold text-white shadow-lg shadow-primary/20 transition-all hover:bg-primary-dark disabled:opacity-50 sm:px-6 sm:py-2"
            >
              <ArrowPathIcon v-if="verifying" class="mr-2 h-4 w-4 animate-spin" />
              {{ verifying ? '正在尝试建立连接...' : '连接并发现工具' }}
            </button>
            
            <button 
              v-else-if="wizardStep === 2"
              @click="addServer()" 
              :disabled="savingServer || (!isEditing && !canCreateMcp)"
              class="rounded-lg bg-green-600 px-4 py-2.5 text-sm font-bold text-white shadow-lg shadow-green-600/20 transition-all hover:bg-green-700 active:scale-95 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-green-600 sm:px-6 sm:py-2"
            >
              {{ savingServer ? '保存中...' : isEditing ? '保存修改' : '确认并完成添加' }}
            </button>

            <template v-else-if="wizardStep === 3">
              <button
                @click="closeWizard"
                class="flex items-center justify-center rounded-lg border border-gray-300 bg-white px-4 py-2.5 text-sm font-medium text-gray-700 shadow-sm hover:bg-gray-50 active:scale-95 sm:px-5 sm:py-2"
              >
                前往工具列表
              </button>
              <button
                v-if="canPublishMcp"
                @click="publishAllCreatedTools"
                :disabled="publishAllLoading"
                class="flex items-center justify-center rounded-lg bg-green-600 px-4 py-2.5 text-sm font-bold text-white shadow-lg shadow-green-600/20 transition-all hover:bg-green-700 active:scale-95 disabled:opacity-50 sm:px-6 sm:py-2"
              >
                <ArrowPathIcon v-if="publishAllLoading" class="mr-2 h-4 w-4 animate-spin" />
                <SparklesIcon v-else class="mr-1.5 h-4 w-4" />
                {{ publishAllLoading ? '正在批量发布...' : '一键全部发布' }}
              </button>
            </template>
          </div>
        </div>
      </div>
    </div>

    <!-- 服务卡片「⋯」操作菜单：桌面端 fixed 浮层，移动端切为全宽 Bottom Sheet -->
    <div v-if="actionMenu" class="fixed inset-0 z-[60] hidden md:block" @click="closeActionMenu"></div>
    <div
      v-if="actionMenu"
      class="fixed z-[61] hidden w-48 rounded-xl border border-gray-100 bg-white p-1 shadow-xl ring-1 ring-black/5 dark:border-gray-700 dark:bg-gray-800 md:block"
      :style="actionMenu.top !== null
        ? { left: `${actionMenu.x}px`, top: `${actionMenu.top}px` }
        : { left: `${actionMenu.x}px`, bottom: `${actionMenu.bottom}px` }"
      @click.stop
    >
      <button
        v-if="props.scope === 'personal' && !isEchoTestServer(actionMenu.server)"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
        @click="runServerAction('share')"
      >
        <svg class="h-4 w-4 shrink-0 text-emerald-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 12v7a2 2 0 002 2h12a2 2 0 002-2v-7M16 6l-4-4-4 4M12 2v13" />
        </svg>
        分享给同事
      </button>
      <button
        v-if="canSave"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
        @click="runServerAction('logs')"
      >
        <DocumentTextIcon class="h-4 w-4 shrink-0 text-primary" />
        调用日志
      </button>
      <template v-if="canSave">
        <div class="my-1 border-t border-gray-100 dark:border-gray-700"></div>
        <button
          v-if="canEditMcp"
          type="button"
          class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
          @click="runServerAction('group')"
        >
          <FolderIcon class="h-4 w-4 shrink-0 text-violet-500" />
          设置分组
        </button>
        <button
          v-if="canEditMcp"
          type="button"
          class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
          @click="runServerAction('edit')"
        >
          <PencilSquareIcon class="h-4 w-4 shrink-0 text-gray-400" />
          编辑配置
        </button>
        <button
          v-if="canSyncMcp"
          type="button"
          class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700"
          @click="runServerAction('sync')"
        >
          <ArrowPathIcon
            class="h-4 w-4 shrink-0 text-gray-400"
            :class="actionMenu?.server && syncLoading[actionMenu.server.id] ? 'animate-spin' : ''"
          />
          同步工具
        </button>
        <button
          v-if="canDeleteMcp"
          type="button"
          class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-red-600 transition-colors hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"
          @click="runServerAction('delete')"
        >
          <TrashIcon class="h-4 w-4 shrink-0" />
          删除服务
        </button>
      </template>
    </div>

    <!-- 移动端卡片「⋯」Bottom Sheet -->
    <Teleport to="body">
      <div
        v-if="actionMenu"
        class="fixed inset-0 z-[100] flex items-end bg-slate-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="closeActionMenu"
      >
        <div
          id="mcp-action-sheet-panel"
          tabindex="-1"
          role="dialog"
          aria-modal="true"
          aria-labelledby="mcp-action-sheet-title"
          class="w-full rounded-t-2xl bg-white px-4 pt-2.5 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-2xl focus:outline-none dark:bg-gray-900"
        >
          <div class="mx-auto mb-3 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="mb-2 flex items-center justify-between gap-2 border-b border-gray-100 pb-2.5 dark:border-gray-800">
            <span id="mcp-action-sheet-title" class="truncate text-sm font-bold text-gray-900 dark:text-gray-100">{{ actionMenu.server?.server_name }}</span>
            <button type="button" class="rounded-md px-2 py-1 text-xs text-gray-500 hover:bg-gray-100" @click="closeActionMenu">关闭</button>
          </div>
          <div class="space-y-1">
            <button
              v-if="props.scope === 'personal' && !isEchoTestServer(actionMenu.server)"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="runServerAction('share')"
            >
              <svg class="h-4 w-4 shrink-0 text-emerald-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 12v7a2 2 0 002 2h12a2 2 0 002-2v-7M16 6l-4-4-4 4M12 2v13" />
              </svg>
              分享给同事
            </button>
            <button
              v-if="canSave"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="runServerAction('logs')"
            >
              <DocumentTextIcon class="h-4 w-4 shrink-0 text-primary" />
              查看调用日志
            </button>
            <button
              v-if="canSave && canEditMcp"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="runServerAction('group')"
            >
              <FolderIcon class="h-4 w-4 shrink-0 text-violet-500" />
              设置业务分组
            </button>
            <button
              v-if="canSave && canEditMcp"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="runServerAction('edit')"
            >
              <PencilSquareIcon class="h-4 w-4 shrink-0 text-gray-500" />
              编辑连接配置
            </button>
            <button
              v-if="canSave && canSyncMcp"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="runServerAction('sync')"
            >
              <ArrowPathIcon
                class="h-4 w-4 shrink-0 text-gray-500"
                :class="actionMenu?.server && syncLoading[actionMenu.server.id] ? 'animate-spin' : ''"
              />
              重新同步工具
            </button>
            <button
              v-if="canSave && canDeleteMcp"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"
              @click="runServerAction('delete')"
            >
              <TrashIcon class="h-4 w-4 shrink-0" />
              删除该服务
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端「筛选与视图选项」Bottom Sheet -->
    <Teleport to="body">
      <div
        v-if="mobileFilterSheetOpen"
        class="fixed inset-0 z-[100] flex items-end bg-slate-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileFilterSheetOpen = false"
      >
        <div
          role="dialog"
          aria-modal="true"
          id="mcp-filter-sheet-panel"
          aria-labelledby="mcp-filter-sheet-title"
          tabindex="-1"
          class="focus:outline-none max-h-[82dvh] w-full overflow-y-auto rounded-t-2xl bg-white px-4 pt-2.5 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900"
        >
          <div class="mx-auto mb-3 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="mb-3 flex items-center justify-between border-b border-gray-100 pb-2.5 dark:border-gray-800">
            <div>
              <h3 id="mcp-filter-sheet-title" class="text-sm font-bold text-gray-900 dark:text-gray-100">筛选与视图选项</h3>
              <p class="text-[11px] text-gray-400">当前显示 {{ filteredServers.length }} / {{ servers.length }} 个服务</p>
            </div>
            <button
              type="button"
              class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white"
              @click="mobileFilterSheetOpen = false"
            >
              完成
            </button>
          </div>

          <div class="space-y-4 text-xs">
            <div class="flex items-center justify-between gap-3">
              <div>
                <div class="font-semibold text-gray-800 dark:text-gray-100">仅显示运行中服务</div>
                <div class="text-[11px] text-gray-400">隐藏已禁用的 MCP 服务</div>
              </div>
              <Switch
                :model-value="onlyRunning"
                aria-label="仅显示运行中服务"
                @update:model-value="onlyRunning = $event"
              />
            </div>

            <div>
              <div class="mb-2 font-semibold text-gray-800 dark:text-gray-100">排序方式</div>
              <div class="grid grid-cols-2 gap-2">
                <button
                  v-for="opt in [
                    { key: 'default', label: '默认排序' },
                    { key: 'recent', label: '最近同步' },
                    { key: 'name', label: '按名称' },
                    { key: 'tools', label: '工具数最多' },
                  ]"
                  :key="opt.key"
                  type="button"
                  class="rounded-lg border px-3 py-2 text-xs font-semibold transition-colors"
                  :class="sortBy === opt.key
                    ? 'border-primary bg-primary/10 text-primary-dark dark:border-primary dark:bg-primary/20 dark:text-primary-hover'
                    : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
                  @click="sortBy = opt.key as ServerSortKey"
                >
                  {{ opt.label }}
                </button>
              </div>
            </div>

            <div v-if="mcpGroupTabsAvailable" class="flex items-center justify-between gap-3">
              <div>
                <div class="font-semibold text-gray-800 dark:text-gray-100">显示业务分组页签</div>
                <div class="text-[11px] text-gray-400">按业务域快速切换服务分组</div>
              </div>
              <Switch
                :model-value="mcpGroupTabsVisible"
                aria-label="显示业务分组页签"
                @update:model-value="mcpGroupTabsVisible = $event"
              />
            </div>

            <div class="flex items-center justify-between gap-3">
              <div>
                <div class="font-semibold text-gray-800 dark:text-gray-100">紧凑卡片密度</div>
                <div class="text-[11px] text-gray-400">隐藏备注与同步时间，一屏显示更多服务</div>
              </div>
              <Switch
                :model-value="cardDensity === 'compact'"
                aria-label="切换紧凑卡片密度"
                @update:model-value="cardDensity = $event ? 'compact' : 'comfy'"
              />
            </div>

            <div v-if="mobileActiveFilterCount > 0" class="pt-1">
              <button
                type="button"
                class="w-full rounded-lg border border-gray-200 bg-gray-50 py-2 text-xs font-semibold text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                @click="onlyRunning = false; sortBy = 'default'; todoFilter = ''; mcpGroupFilter = ALL_GROUP_KEY"
              >
                重置筛选条件
              </button>
            </div>

            <div class="border-t border-gray-100 pt-3 dark:border-gray-800">
              <a
                href="https://modelscope.cn/mcp"
                target="_blank"
                rel="noopener noreferrer"
                class="flex items-center justify-between rounded-xl border border-gray-200 bg-gray-50 px-3 py-2.5 text-xs font-semibold text-gray-700 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              >
                <span class="flex items-center gap-2">
                  <ShoppingBagIcon class="h-4 w-4 text-primary" />
                  去魔搭发现更多 MCP 服务
                </span>
                <span aria-hidden="true">→</span>
              </a>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端「添加 MCP 服务」Bottom Sheet -->
    <Teleport to="body">
      <div
        v-if="mobileAddSheetOpen && canSave"
        class="fixed inset-0 z-[100] flex items-end bg-slate-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileAddSheetOpen = false"
      >
        <div
          role="dialog"
          aria-modal="true"
          id="mcp-add-sheet-panel"
          aria-labelledby="mcp-add-sheet-title"
          tabindex="-1"
          class="focus:outline-none w-full rounded-t-2xl bg-white px-4 pt-2.5 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900"
        >
          <div class="mx-auto mb-3 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="mb-2 flex items-center justify-between border-b border-gray-100 pb-2.5 dark:border-gray-800">
            <h3 id="mcp-add-sheet-title" class="text-sm font-bold text-gray-900 dark:text-gray-100">添加 MCP 服务</h3>
            <button type="button" class="rounded-md px-2 py-1 text-xs text-gray-500 hover:bg-gray-100" @click="mobileAddSheetOpen = false">取消</button>
          </div>
          <div class="space-y-1.5">
            <button
              v-if="canCreateMcp"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors hover:bg-gray-50 dark:hover:bg-gray-800"
              @click="mobileAddSheetOpen = false; resetWizard(); showAddModal = true"
            >
              <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
                <PlusIcon class="h-5 w-5" />
              </span>
              <div class="min-w-0 flex-1">
                <div class="text-sm font-semibold text-gray-900 dark:text-gray-100">添加自定义 MCP 服务</div>
                <div class="text-[11px] text-gray-500">支持 SSE / Streamable HTTP 或粘贴 mcpServers JSON</div>
              </div>
            </button>
            <button
              v-if="(props.scope === 'personal' && canCreateMcp) || (props.scope !== 'personal' && canEditMcp)"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors hover:bg-gray-50 dark:hover:bg-gray-800"
              @click="mobileAddSheetOpen = false; createEchoTestMcp()"
            >
              <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 dark:bg-emerald-900/30 dark:text-emerald-400">
                <BeakerIcon class="h-5 w-5" />
              </span>
              <div class="min-w-0 flex-1">
                <div class="text-sm font-semibold text-gray-900 dark:text-gray-100">创建 Echo 测试 MCP</div>
                <div class="text-[11px] text-gray-500">{{ props.scope === 'personal' ? '个人联调诊断服务' : '平台内置联调诊断服务' }}</div>
              </div>
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端「服务详情更多操作」Bottom Sheet -->
    <Teleport to="body">
      <div
        v-if="mobileDetailMoreOpen && selectedServer && canSave"
        class="fixed inset-0 z-[100] flex items-end bg-slate-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileDetailMoreOpen = false"
      >
        <div
          role="dialog"
          aria-modal="true"
          id="mcp-detail-more-sheet-panel"
          aria-labelledby="mcp-detail-more-sheet-title"
          tabindex="-1"
          class="focus:outline-none w-full rounded-t-2xl bg-white px-4 pt-2.5 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900"
        >
          <div class="mx-auto mb-3 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="mb-2 flex items-center justify-between gap-2 border-b border-gray-100 pb-2.5 dark:border-gray-800">
            <span id="mcp-detail-more-sheet-title" class="truncate text-sm font-bold text-gray-900 dark:text-gray-100">{{ selectedServer.server_name }}</span>
            <button type="button" class="rounded-md px-2 py-1 text-xs text-gray-500 hover:bg-gray-100" @click="mobileDetailMoreOpen = false">关闭</button>
          </div>
          <div class="space-y-1">
            <button
              v-if="canSyncMcp"
              type="button"
              class="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="mobileDetailMoreOpen = false; openChangesDrawer()"
            >
              <span class="flex items-center gap-3">
                <svg class="h-4 w-4 shrink-0 text-violet-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" />
                  <path d="M12 7v5.2l3.2 2" />
                </svg>
                工具定义变更
              </span>
              <span
                v-if="pendingChangeCount > 0"
                class="rounded-full bg-violet-100 px-2 py-0.5 text-[11px] font-bold text-violet-700"
              >{{ pendingChangeCount }} 项待确认</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="mobileDetailMoreOpen = false; openLogModal(selectedServer)"
            >
              <DocumentTextIcon class="h-4 w-4 shrink-0 text-primary" />
              查看出站调用日志
            </button>
            <button
              v-if="canDeleteMcp && staleToolCount > 0"
              type="button"
              class="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-amber-700 hover:bg-amber-50 dark:text-amber-300 dark:hover:bg-amber-500/10"
              @click="mobileDetailMoreOpen = false; showCleanupConfirm = true"
            >
              <span class="flex items-center gap-3">
                <TrashIcon class="h-4 w-4 shrink-0" />
                清理远端已删除工具
              </span>
              <span class="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-700">{{ staleToolCount }} 个</span>
            </button>
            <button
              v-if="canEditMcp"
              type="button"
              class="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-semibold text-gray-800 hover:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-800"
              @click="mobileDetailMoreOpen = false; openEditModal(selectedServer)"
            >
              <PencilSquareIcon class="h-4 w-4 shrink-0 text-gray-500" />
              编辑服务配置
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 分组候选：卡片「⋯ → 设置分组」与编辑/新建表单共用同一份，两处不会给出不同建议 -->
    <datalist id="mcp-group-name-options">
      <option v-for="name in mcpGroupOptions" :key="name" :value="name"></option>
    </datalist>

    <!-- 设置分组弹窗：走专用轻端点，不触发整表单保存 -->
    <Teleport to="body">
      <div v-if="groupDialog" class="fixed inset-0 z-[80] flex items-center justify-center p-4">
        <div class="absolute inset-0 bg-slate-900/40" @click="closeGroupDialog"></div>
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="mcp-group-title"
          class="relative w-full max-w-md rounded-xl border border-gray-100 bg-white p-5 shadow-2xl dark:border-gray-700 dark:bg-gray-900"
        >
          <h3 id="mcp-group-title" class="text-sm font-bold text-gray-900 dark:text-gray-100">设置分组</h3>
          <p class="mt-1 truncate text-[11px] text-gray-500" :title="groupDialog.server?.server_name">
            {{ groupDialog.server?.server_name }}
          </p>
          <input
            v-model="groupDialog.value"
            list="mcp-group-name-options"
            maxlength="64"
            placeholder="例如：研发效能 / 数据平台"
            aria-label="业务分组名"
            class="mt-3 w-full rounded-lg border border-gray-200 px-3 py-2 text-xs text-gray-800 focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
            @keydown.enter.prevent="saveGroup"
            @keydown.esc.prevent="closeGroupDialog"
          />
          <p class="mt-1.5 text-[10px] text-gray-400">
            留空表示移出分组（按「未分组」统计）。分组只影响左栏页签与筛选，不改动服务配置。
          </p>
          <div class="mt-4 flex justify-end gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 px-3 py-1.5 text-xs font-semibold text-gray-600 transition-colors hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
              @click="closeGroupDialog"
            >取消</button>
            <button
              type="button"
              class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-primary/90 disabled:opacity-60"
              :disabled="savingGroup"
              @click="saveGroup"
            >{{ savingGroup ? '保存中…' : '保存' }}</button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- MCP 接入模拟代码 Modal -->
    <div
      v-if="showMcpCodeModal"
      class="fixed inset-0 z-[80] flex items-center justify-center bg-gray-900/40 p-4 backdrop-blur-sm"
      @click.self="showMcpCodeModal = false"
    >
      <div class="flex max-h-[90vh] w-full max-w-6xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl">
        <div class="flex items-start justify-between gap-3 border-b border-gray-100 p-5">
          <div>
            <h4 class="text-base font-bold text-gray-900">业务方 MCP 调用模拟代码</h4>
            <p class="mt-1 text-xs leading-relaxed text-gray-500">
              一份能直接跑起来的 Echo MCP，{{ mcpCodeLanguage === 'python' ? '保存成 .py 文件即可启动' : '按 ①②③ 合并进现有工程' }}；代码里标出了验签嵌在请求链路的哪一层。
            </p>
          </div>
          <button type="button" class="text-xl leading-none text-gray-400 hover:text-gray-700" @click="showMcpCodeModal = false">×</button>
        </div>

        <div class="flex flex-wrap items-center gap-2 border-b border-gray-100 bg-slate-50 px-5 py-2.5 text-[11px]">
          <span class="font-semibold text-gray-700">嵌入位置</span>
          <span class="rounded bg-white px-2 py-0.5 font-mono text-gray-600 ring-1 ring-gray-200">HTTP 请求</span>
          <ArrowRightIcon class="h-3 w-3 shrink-0 text-gray-400" />
          <span class="rounded bg-primary/5 px-2 py-0.5 font-semibold text-primary-dark ring-1 ring-primary/20">① 认证中间件 / Filter（验签，失败直接 401）</span>
          <ArrowRightIcon class="h-3 w-3 shrink-0 text-gray-400" />
          <span class="rounded bg-white px-2 py-0.5 font-mono text-gray-600 ring-1 ring-gray-200">② MCP 端点 /mcp</span>
          <ArrowRightIcon class="h-3 w-3 shrink-0 text-gray-400" />
          <span class="rounded bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700 ring-1 ring-emerald-200">③ 业务工具 echo（读已验签身份）</span>
        </div>

        <div class="flex items-center justify-between border-b border-gray-100 px-5 py-3">
          <div class="flex gap-2">
            <button
              type="button"
              class="rounded-md px-3 py-1.5 text-xs font-semibold"
              :class="mcpCodeLanguage === 'python' ? 'bg-primary/10 text-primary-dark' : 'text-gray-500 hover:bg-gray-100'"
              @click="mcpCodeLanguage = 'python'"
            >Python</button>
            <button
              type="button"
              class="rounded-md px-3 py-1.5 text-xs font-semibold"
              :class="mcpCodeLanguage === 'java' ? 'bg-primary/10 text-primary-dark' : 'text-gray-500 hover:bg-gray-100'"
              @click="mcpCodeLanguage = 'java'"
            >Java</button>
          </div>
          <button
            type="button"
            class="rounded-lg border border-primary/20 bg-primary/5 px-3 py-1.5 text-xs font-semibold text-primary-dark hover:bg-primary/10"
            @click="copyMcpCode"
          >复制全部代码</button>
        </div>

        <pre class="m-0 flex-1 overflow-auto bg-gray-950 p-5 text-xs leading-6 text-gray-100"><code>{{ generatedMcpCode }}</code></pre>

        <div class="border-t border-gray-100 bg-gray-50 px-5 py-3">
          <div class="grid gap-2.5 text-[11px] leading-relaxed text-gray-600 sm:grid-cols-3">
            <div>
              <div class="font-semibold text-gray-800">代码放哪里</div>
              <p class="mt-0.5">整段复制：Python 存成 business_echo_mcp.py；Java 按 ①②③ 合并进工程。别只截 verify 函数——中间件挂载和工具注册才决定它嵌在哪一层。</p>
            </div>
            <div>
              <div class="font-semibold text-gray-800">三个值从哪来</div>
              <p class="mt-0.5">Audience 校验 aud，Issuer 校验 iss，JWKS 地址按 kid 取公钥；都来自本页只读配置，代码已自动带入。</p>
            </div>
            <div>
              <div class="font-semibold text-gray-800">怎么确认跑通</div>
              <p class="mt-0.5">在 MCP 测试台调用 echo，返回 user_id 即通过。401 多半是固定 Token 或断言校验失败；工具层报 replay 说明同一条断言被用了两次。</p>
            </div>
          </div>
          <p class="mt-2 border-t border-gray-200 pt-2 text-[11px] leading-relaxed text-gray-500">
            <code class="rounded bg-gray-200 px-1">user_context.user_id</code> 用于关联业务用户，
            <code class="rounded bg-gray-200 px-1">custom_attributes</code> 已过滤敏感 key。
            <template v-if="mcpCodeLanguage === 'python'">
              Python 按 MCP SDK 2.x 编写，1.x 换成 <code class="rounded bg-gray-200 px-1">FastMCP</code>；非 ASGI 框架把验签函数放进自己的中间件。
            </template>
            <template v-else>
              Java 片段基于 Spring AI 的 MCP Server starter，需要合并进现有工程后再编译。
            </template>
          </p>
        </div>
      </div>
    </div>

    <!-- Default Payload Fields Modal -->
    <div
      v-if="showPayloadHelp"
      class="fixed inset-0 z-[80] flex items-center justify-center bg-gray-900/40 p-4 backdrop-blur-sm"
      @click.self="closePayloadHelp"
    >
      <div class="flex max-h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl">
        <div class="flex items-start justify-between gap-3 border-b border-gray-100 p-5">
          <div>
            <h4 class="text-base font-bold text-gray-900">默认透传字段（完整结构）</h4>
            <p class="mt-1 text-xs leading-relaxed text-gray-500">以下信息只在开启用户身份传递后，随当前 MCP 调用发送。业务方先验签，再读取用户和智能体信息。</p>
          </div>
          <button type="button" class="text-xl leading-none text-gray-400 hover:text-gray-700" @click="closePayloadHelp">×</button>
        </div>

        <div class="flex-1 overflow-auto p-5">
          <div class="overflow-hidden rounded-lg border border-gray-200">
            <table class="min-w-full divide-y divide-gray-200 text-left text-xs">
              <thead class="bg-gray-50 text-[11px] font-semibold text-gray-600">
                <tr>
                  <th class="whitespace-nowrap px-3 py-2.5">字段位置</th>
                  <th class="whitespace-nowrap px-3 py-2.5">字段</th>
                  <th class="whitespace-nowrap px-3 py-2.5">是否必有</th>
                  <th class="px-3 py-2.5">业务方使用方式</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-gray-100 bg-white text-gray-600">
                <tr v-for="row in payloadFieldRows" :key="`${row.location}-${row.field}`" class="align-top hover:bg-primary/5">
                  <td class="whitespace-nowrap px-3 py-2 font-medium text-primary-dark">{{ row.location }}</td>
                  <td class="whitespace-nowrap px-3 py-2 font-mono text-gray-800">{{ row.field }}</td>
                  <td class="whitespace-nowrap px-3 py-2">{{ row.required }}</td>
                  <td class="px-3 py-2 leading-relaxed">{{ row.usage }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="mt-4 grid gap-3 text-[11px] leading-relaxed text-gray-600 sm:grid-cols-2">
            <div class="rounded-lg border border-amber-100 bg-amber-50/70 p-3">
              <div class="font-semibold text-amber-900">过滤规则：不会透传的敏感字段</div>
              <p class="mt-1">password、token、api_key、authorization、cookie、secret、private_key、session_token 等敏感字段会自动过滤。</p>
            </div>
            <div class="rounded-lg border border-primary/10 bg-primary/5 p-3">
              <div class="font-semibold text-primary-dark">当前版本暂不包含</div>
              <p class="mt-1">当前第一期不传 `tenant_id`、`scope` 和完整权限树；业务权限仍由业务 MCP 自己判断。</p>
            </div>
          </div>
        </div>

        <div class="flex justify-end border-t border-gray-100 bg-gray-50 p-4">
          <button type="button" class="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white hover:bg-primary-dark" @click="closePayloadHelp">知道了</button>
        </div>
      </div>
    </div>

    <!-- UserContext Help Modal -->
    <div
      v-if="authHelp"
      class="fixed inset-0 z-[80] flex items-center justify-center bg-gray-900/40 p-4 backdrop-blur-sm"
      @click.self="closeAuthHelp"
    >
      <div class="flex max-h-[85vh] w-full max-w-xl flex-col rounded-xl bg-white p-5 shadow-2xl">
        <div class="flex items-start justify-between gap-3">
          <h4 class="text-base font-bold text-gray-900">{{ authHelp.title }}</h4>
          <button type="button" class="text-xl leading-none text-gray-400 hover:text-gray-700" @click="closeAuthHelp">×</button>
        </div>
        <!-- 帮助文案可能很长（如「其他 Header」的完整规则），内容区独立滚动，按钮始终可见 -->
        <p class="mt-3 min-h-0 flex-1 overflow-y-auto whitespace-pre-line text-sm leading-7 text-gray-600 custom-scrollbar">{{ authHelp.content }}</p>
        <div class="mt-5 flex justify-end">
          <button type="button" class="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white hover:bg-primary-dark" @click="closeAuthHelp">知道了</button>
        </div>
      </div>
    </div>

    <!-- Delete Confirmation -->
    <ConfirmModal 
      v-if="showDeleteConfirm"
      title="删除 MCP 服务"
      :message="`确定要删除该服务及其缓存的所有工具吗？此操作不可恢复。\n${formatUsageImpact(deleteServerUsage, '删除')}\n删除时会自动从智能体版本配置中移除这些引用，无需再去智能体里手动解绑。`"
      type="danger"
      :loading="deleteLoading"
      @confirm="executeDeleteServer"
      @cancel="cancelDeleteServer"
    />

    <ConfirmModal
      v-if="showStatusConfirm"
      title="禁用 MCP 服务"
      :message="formatUsageImpact(statusConfirmUsage, '禁用')"
      type="warning"
      confirm-text="确认禁用"
      :loading="statusConfirmLoading"
      @confirm="executeStatusChange"
      @cancel="cancelStatusConfirm"
    />

    <!-- 清理远端已删除工具：只删失效缓存，不动服务配置与调用日志 -->
    <ConfirmModal
      v-if="showCleanupConfirm"
      title="清理远端已删除的工具"
      :message="`确定要删除该服务下 ${staleToolCount} 条已失效工具的缓存记录吗？\n这些工具在最近一次同步时已从远端消失，本来就不能发布、不能执行，也不会被智能体调用。清理不会改动服务配置，也不会删除出站调用日志；若远端之后恢复同名工具，需要重新同步并在智能体版本配置里重新勾选。`"
      type="warning"
      confirm-text="确认清理"
      :loading="cleanupStaleLoading"
      :details="staleToolNames"
      details-label="将被清理的工具"
      @confirm="cleanupStaleTools"
      @cancel="showCleanupConfirm = false"
    />

    <ConfirmModal
      v-if="showSyncGuardConfirm"
      title="远端返回 0 个工具"
      :message="`${syncGuardMessage}\n\n确认远端确实已清空全部工具吗？继续会把这些工具标记为远端已删除，已发布工具将被下线。`"
      type="warning"
      confirm-text="仍要同步"
      @confirm="confirmForceSync"
      @cancel="cancelForceSync"
    />

    <!-- Outbound Audit Log Modal -->
    <McpServerLogModal
      :visible="showLogModal"
      :server="selectedLogServer"
      @close="showLogModal = false"
    />

    <!-- 绑定智能体清单：只读抽屉，数据复用 selectedServerUsage，不额外请求 -->
    <McpServerAgentsDrawer
      :visible="showAgentUsageDrawer"
      :server="selectedServer"
      :usage="selectedServerUsage"
      :loading="!!(selectedServer && usageLoading[selectedServer.id])"
      @close="closeAgentUsageDrawer"
      @refresh="refreshSelectedServerUsage"
    />

    <!-- 工具定义变更抽屉：看差异 + 决定，应用前不会改动任何工具 -->
    <McpDefinitionChangesDrawer
      :visible="showChangesDrawer"
      :server-id="selectedServer?.id || ''"
      :server-name="selectedServer?.server_name || ''"
      @close="showChangesDrawer = false"
      @changed="onDefinitionChangesUpdated"
    />
  </div>
        <!-- 参数级凭据：像工具参数那样一张表里逐个选，一次提交 -->
        <Teleport to="body">
          <div
            v-if="paramMarkTarget"
            class="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 p-4"
            @click.self="closeParamMark"
          >
            <div class="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl bg-white shadow-2xl">
              <div class="flex items-start justify-between gap-3 border-b border-gray-100 px-5 py-4">
                <div class="min-w-0">
                  <h3 class="text-base font-semibold text-gray-900">参数设置</h3>
                  <p class="mt-0.5 truncate text-xs text-gray-500">
                    {{ paramMarkTarget.tool.tool_name }}
                  </p>
                </div>
                <button
                  type="button"
                  class="shrink-0 rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
                  @click="closeParamMark"
                >
                  <XMarkIcon class="h-4 w-4" />
                </button>
              </div>

              <!-- 两种配法：单值凭据逐参数配，多值凭据一条供一组 -->
              <div class="flex gap-1 border-b border-gray-100 px-5">
                <button
                  v-for="tab in (['single', 'multi'] as const)"
                  :key="tab"
                  type="button"
                  class="-mb-px border-b-2 px-3 py-2 text-xs transition-colors"
                  :class="paramTab === tab
                    ? 'border-primary font-semibold text-primary-dark'
                    : 'border-transparent text-gray-500 hover:text-gray-700'"
                  @click="switchParamTab(tab)"
                >
                  {{ tab === 'single' ? '单值配置' : '多值凭据' }}
                  <!-- 有没保存的改动时点个圆点：切换会丢弃，先让人看见 -->
                  <span
                    v-if="(tab === 'single' && singleTabDirty) || (tab === 'multi' && multiTabDirty)"
                    class="ml-1 inline-block h-1.5 w-1.5 rounded-full bg-amber-500 align-middle"
                    title="这一页有没保存的改动，切换会丢弃"
                  ></span>
                </button>
              </div>

              <div class="min-h-0 flex-1 overflow-y-auto px-5 py-3">
                <!-- 绑定没回来之前不渲染来源下拉：草稿还是空的，画出来就是一堆
                     「模型填写」，用户会以为之前的规则丢了 -->
                <p v-if="paramBindingsLoading" class="py-10 text-center text-xs text-gray-400">
                  加载中…
                </p>
                <SecretFieldMappingPanel
                  v-if="!paramBindingsLoading && paramTab === 'multi'"
                  ref="multiPanelRef"
                  :consumer-type="'mcp_server'"
                  :consumer-id="String(paramMarkTarget?.tool?.server_id || '')"
                  :is-global="isGlobalBinding"
                  :params="paramMarkTarget ? toolParamNames(paramMarkTarget.tool) : []"
                  :slots="paramSlotMap(paramMarkTarget?.tool)"
                  :single-value-params="paramSingleValueMap"
                  :context-params="paramSavedContextMap"
                  :subject="paramMarkTarget?.tool?.tool_name || ''"
                  :mcp-tool-id="String(paramMarkTarget?.tool?.id || '')"
                  @saved="onParamMappingSaved"
                />
                <table v-else-if="!paramBindingsLoading" class="w-full table-fixed text-xs">
                  <thead>
                    <!-- 参数名都很短（api_key / tenant_token），来源列却要放下
                         「选凭据 + 凭据名 + 状态」三样东西。以前参数名按内容吃走
                         大半宽度、来源列被钉死在 160px，结果凭据名被截成 `xx-p…`、
                         「未选 · 各人绑自己的」竖排成四行。改成固定列宽：左边只拿
                         三成，剩下的全给来源列。 -->
                    <tr class="text-left text-[11px] text-gray-400">
                      <th class="w-[30%] pb-2 pl-2 pr-3 font-medium">参数名</th>
                      <th class="pb-2 pr-2 font-medium">值的来源</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="name in toolParamNames(paramMarkTarget.tool)"
                      :key="name"
                      :class="[
                        'border-t border-gray-100 transition-colors',
                        paramFocus === name ? 'bg-primary/5' : 'hover:bg-gray-50/60',
                      ]"
                    >
                      <td class="py-2.5 pl-2 pr-3 align-top">
                        <!-- 与右侧 32px（h-8）控件顶对齐：首行参数名+徽标在 32px 行高内居中 -->
                        <div class="flex min-h-[32px] flex-wrap items-center gap-1.5">
                          <code class="break-all font-mono text-xs font-medium text-gray-800">{{ name }}</code>
                          <span
                            v-if="paramDraft[name] === 'model'"
                            class="inline-flex items-center rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-medium leading-none text-gray-600"
                            title="模型可见，由模型在调用时自行填写"
                          >模型填写</span>
                          <span
                            v-else-if="paramDraft[name] === 'context'"
                            class="inline-flex cursor-help items-center rounded border border-sky-200 bg-sky-50 px-1.5 py-0.5 text-[10px] font-medium leading-none text-sky-700"
                            :title="`服务端自动注入当前用户上下文属性，模型看不到这个值`"
                          >服务端注入 · 上下文</span>
                          <span
                            v-else
                            class="inline-flex cursor-help items-center rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-medium leading-none text-emerald-700"
                            :title="`服务端注入，模型看不到这个值 · 绑定位置：${paramSlot(paramMarkTarget.tool, name)}`"
                          >服务端注入{{
                            paramDraft[name] === 'rule'
                              ? (multiManagedRuleOfSlot(paramSlot(paramMarkTarget.tool, name)) ? ' · 多值规则' : ' · 规则')
                              : ''
                          }}</span>
                        </div>
                      </td>
                      <td class="py-2.5 pr-2 align-top">
                        <!-- 顶对齐两栏布局：左侧固定宽度等高（h-8）下拉，右侧控件与下方摘要垂直排布，不再拉偏下拉框 -->
                        <div class="flex items-start gap-2">
                          <select
                            v-model="paramDraft[name]"
                            :disabled="!!multiManagedSlotOf(paramSlot(paramMarkTarget.tool, name))"
                            :title="multiManagedSlotOf(paramSlot(paramMarkTarget.tool, name))
                              ? '这个参数由「多值凭据」统一管理，来源不能在这里单独改。要调整请到多值凭据页整组修改。'
                              : ''"
                            class="h-8 w-32 shrink-0 rounded-md border border-gray-300 bg-white px-2.5 py-0 text-xs text-gray-800 shadow-sm focus:border-primary focus:ring-primary disabled:bg-gray-50 disabled:text-gray-400"
                          >
                            <option value="model">模型填写</option>
                            <option value="cred">固定凭据</option>
                            <option value="rule">按规则匹配</option>
                            <option
                              value="context"
                              :disabled="isComplexParamType(paramMarkTarget.tool, name)"
                            >{{ isComplexParamType(paramMarkTarget.tool, name) ? '上下文属性（仅标量）' : '上下文属性' }}</option>
                          </select>
                          <!-- 上下文属性：结构化单选一个用户上下文变量（方案 A） -->
                          <template v-if="paramDraft[name] === 'context'">
                            <McpContextAttrPicker
                              v-model="paramContextDraft[name]"
                              :param-type="toolParamType(paramMarkTarget.tool, name)"
                            />
                          </template>
                          <!-- 按规则匹配：不选具体凭据，只配「怎么找」 -->
                          <div
                            v-else-if="paramDraft[name] === 'rule'"
                            class="flex flex-wrap items-center min-w-0 flex-1 gap-x-2 gap-y-1"
                          >
                            <template v-if="multiManagedRuleOfSlot(paramSlot(paramMarkTarget.tool, name))">
                              <span
                                class="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-primary/20 bg-primary/5 px-2.5 text-[11px] font-medium text-primary-dark"
                                title="这条规则由「多值凭据」一次性配置，组内所有参数共用同一条规则、各取不同字段。要改请到多值凭据页整组修改，在这里单独改会把它拆散。"
                              >
                                由多值凭据统一管理{{
                                  multiManagedRuleOfSlot(paramSlot(paramMarkTarget.tool, name))
                                    ?.binding_group_size
                                    ? `（${multiManagedRuleOfSlot(paramSlot(paramMarkTarget.tool, name))?.binding_group_size} 个参数）`
                                    : ''
                                }}
                              </span>
                              <span
                                v-if="paramRuleDraft[name]"
                                class="min-w-0 basis-full break-all text-[11px] text-primary"
                              >{{ ruleSummary(paramRuleDraft[name]) }}</span>
                            </template>
                            <template v-else>
                              <button
                                type="button"
                                class="inline-flex h-8 shrink-0 items-center gap-1 rounded-md px-2.5 text-xs font-medium shadow-sm transition-colors"
                                :class="paramRuleDraft[name]
                                  ? 'border border-emerald-300 bg-white text-emerald-700 hover:bg-emerald-50'
                                  : 'bg-emerald-600 text-white hover:bg-emerald-700'"
                                @click.stop="openLocator(paramMarkTarget.tool, name)"
                              >
                                <KeyIcon class="h-3.5 w-3.5" />
                                {{ paramRuleDraft[name] ? '改规则' : '配规则' }}
                              </button>
                              <span
                                v-if="paramRuleDraft[name]"
                                class="min-w-0 basis-full break-all text-[11px] text-emerald-700"
                              >{{ ruleSummary(paramRuleDraft[name]) }}</span>
                              <span v-else class="text-[11px] text-gray-400">未配</span>
                            </template>
                          </div>
                          <div
                            v-else-if="paramDraft[name] === 'cred'"
                            class="flex flex-wrap items-center min-w-0 flex-1 gap-x-2 gap-y-1"
                          >
                            <span
                              v-if="multiManagedFixedOfSlot(paramSlot(paramMarkTarget.tool, name))"
                              class="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-primary/20 bg-primary/5 px-2.5 text-[11px] font-medium text-primary-dark"
                              title="这条凭据由「多值凭据」一次性选好、供组内多个参数各取一个字段。要换请到多值凭据页整组换，在这里单独换会把它拆散。"
                            >
                              由多值凭据统一管理（{{ multiManagedFixedOfSlot(paramSlot(paramMarkTarget.tool, name))?.binding_group_size }} 个参数）
                            </span>
                            <button
                              v-else
                              type="button"
                              class="inline-flex h-8 shrink-0 items-center gap-1 rounded-md px-2.5 text-xs font-medium shadow-sm transition-colors"
                              :class="fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))
                                ? 'border border-violet-300 bg-white text-violet-700 hover:bg-violet-50'
                                : 'bg-violet-600 text-white hover:bg-violet-700'"
                              @click.stop="openParamBind(paramMarkTarget.tool, name)"
                            >
                              <KeyIcon class="h-3.5 w-3.5" />
                              {{ fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name)) ? '换凭据' : '选凭据' }}
                            </button>
                            <span
                              v-if="fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))"
                              class="min-w-0 truncate text-[11px]"
                              :class="bindingIssue(fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name)))
                                ? 'text-amber-700' : 'text-emerald-600'"
                              :title="bindingIssue(fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name)))
                                ? `已绑定 ${fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))?.secret_key}，但${bindingIssue(fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name)))}`
                                : (fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))?.secret_key || '')"
                            >
                              <SecretBindingLabel
                                :secret-key="fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))?.secret_key"
                                :format="fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))?.value_format"
                                :template="fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))?.value_template"
                                :value-path="fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))?.value_path"
                              />
                            </span>
                            <span
                              v-if="bindingIssue(fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name)))"
                              class="shrink-0 rounded bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-700"
                            >{{ bindingIssue(fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))) }}</span>
                            <span
                              v-else-if="!fixedBindingOfSlot(paramSlot(paramMarkTarget.tool, name))"
                              class="text-[11px] text-gray-400"
                            >{{ isGlobalBinding ? '未选 · 各人绑自己的' : '未选' }}</span>
                          </div>
                        </div>
                      </td>
                    </tr>
                  </tbody>
                </table>

                <p
                  v-if="draftCredentialCount"
                  class="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] leading-relaxed text-amber-700"
                >
                  标为「固定凭据 / 按规则匹配」的参数会从<strong>模型可见的参数</strong>里移除，值由平台在调用时注入。<br />
                  <template v-if="isGlobalBinding">
                    在这里选的凭据<strong>全平台共用</strong>；调用者自己再绑一条会更优先（个人绑定优先于这里）。
                  </template>
                  <template v-else>
                    在这里选的凭据<strong>只对这个服务生效</strong>，别人用自己的账号调不到它。
                  </template>
                </p>
                <p
                  v-if="draftContextCount"
                  class="mt-2 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-[11px] leading-relaxed text-sky-800"
                >
                  标为「上下文属性」的参数同样会从<strong>模型可见的参数</strong>里移除，调用时按当前登录用户自动从上下文取值并按参数类型转换后注入；若当前用户未配置该属性，调用将明确拦截并报错。
                </p>
              </div>

              <!-- 底栏只服务单值页。多值页有自己的一套（清空全部 / 保存映射），
                   而这里的「保存」走 submitParamMark——按**单值草稿**整表提交。
                   摆到多值页上，一点就把多值配置（一条规则供多个参数、共享组标识）
                   重写成单值视角的形状，组会被打散。 -->
              <div
                v-if="paramTab === 'single'"
                class="flex items-center gap-2 border-t border-gray-100 px-5 py-3"
              >
                <!-- 信息区必须能收缩（min-w-0 + flex-1）：这里文案会随状态变长，
                     不设边界就会把右侧按钮挤成竖排——「取 消」「保 存」那样。 -->
                <div class="min-w-0 flex-1 text-[11px] text-gray-400">
                  <template v-if="draftCredentialCount || draftContextCount">
                    <template v-if="draftCredentialCount">{{ draftCredentialCount }} 个由凭据提供</template>
                    <template v-if="draftCredentialCount && draftContextCount">，</template>
                    <template v-if="draftContextCount">{{ draftContextCount }} 个由上下文属性注入</template>
                  </template>
                  <template v-else>全部由模型填写</template>
                  <!-- 两个动作是分开落库的，不讲清楚会以为「选完凭据就好了」 -->
                  <span class="text-gray-300"> · </span>
                  <span v-if="paramChangeCount" class="font-medium text-amber-600">
                    有 {{ paramChangeCount }} 处改动未保存，点「保存」才生效
                  </span>
                  <span v-else class="text-gray-400">选凭据即刻生效，来源改动需点「保存」</span>
                  <!-- 长句不进正文：它只在这一页「什么都改不了」时才出现，
                       而那一页正文已经够长，塞进去会顶掉按钮 -->
                  <span
                    v-if="paramMultiManagedCount"
                    class="ml-1.5 inline-flex items-center rounded bg-primary/5 px-1.5 py-0.5 font-medium text-primary-dark"
                    :title="`${paramMultiManagedCount} 个参数由多值凭据统一管理（一条凭据供多个参数各取一个字段）。要改其中某个参数，请到「多值凭据」页整组修改；在这一页单独改会把组拆散。`"
                  >多值管理 {{ paramMultiManagedCount }}</span>
                  <span v-if="draftMissingCred.length" class="text-red-600">
                    <span class="text-gray-300"> · </span>
                    {{ draftMissingCred.join('、') }} 还没选凭据
                  </span>
                  <span v-if="draftMissingRule.length" class="text-red-600">
                    <span class="text-gray-300"> · </span>
                    {{ draftMissingRule.join('、') }} 还没配规则
                  </span>
                  <span v-if="draftMissingContext.length" class="text-red-600">
                    <span class="text-gray-300"> · </span>
                    {{ draftMissingContext.join('、') }} 还没选上下文属性
                  </span>
                </div>
                <div class="ml-auto flex shrink-0 items-center gap-2 whitespace-nowrap">
                  <!-- 配错时逐个改回「模型填写」要 N 次操作，还容易漏掉某个参数 -->
                  <button
                    type="button"
                    :disabled="paramMarkBusy || paramBindingsLoading || !paramBoundCount"
                    class="shrink-0 rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-sm font-medium text-rose-600 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40"
                    title="清除这个工具所有参数的凭据与上下文属性配置"
                    @click="clearParamMark"
                  >清空全部</button>
                  <button
                    type="button"
                    class="shrink-0 rounded-lg px-3 py-1.5 text-sm text-gray-600 hover:bg-gray-100"
                    @click="closeParamMark"
                  >取消</button>
                  <button
                    type="button"
                    :disabled="paramMarkBusy || paramBindingsLoading || draftUnboundNames.length > 0 || !paramChangeCount"
                    :title="draftUnboundNames.length
                      ? [
                          draftMissingCred.length ? draftMissingCred.join('、') + ' 还没选凭据' : '',
                          draftMissingRule.length ? draftMissingRule.join('、') + ' 还没配规则' : '',
                          draftMissingContext.length ? draftMissingContext.join('、') + ' 还没选上下文属性' : '',
                        ].filter(Boolean).join('；')
                      : (paramChangeCount
                        ? (paramMultiManagedCount
                          ? `${paramMultiManagedCount} 个参数由多值凭据统一管理，保存不会改动它们`
                          : '')
                        : '没有改动可保存')"
                    class="shrink-0 rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-white hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-60"
                    :class="paramChangeCount ? 'ring-2 ring-amber-400 ring-offset-1' : ''"
                    @click="submitParamMark"
                  >
                    {{ paramMarkBusy
                      ? '保存中…'
                      : (paramChangeCount ? `保存（${paramChangeCount} 处改动）` : '保存') }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </Teleport>

        <!-- 为参数绑定凭据：和 Header 同一个选择器 -->
        <Teleport to="body">
          <div
            v-if="paramBindCtx"
            class="fixed inset-0 z-[110] flex items-center justify-center bg-black/40 p-4"
            @click.self="paramBindCtx = null"
          >
            <div class="w-full max-w-md rounded-2xl bg-white p-5 shadow-2xl">
              <h3 class="text-base font-semibold text-gray-900">
                为 <code class="rounded bg-gray-100 px-1.5 py-0.5 text-sm">{{ paramBindCtx.name }}</code> 绑定凭据
              </h3>
              <p class="mt-1 text-xs leading-relaxed text-gray-500">
                <template v-if="isGlobalBinding">
                  选了就是<strong>全平台共用</strong>这一条，所有调用者都不必再配；不选则各人绑自己的。
                </template>
                <template v-else>
                  选一条<strong>你自己的凭据</strong>，只对你这个服务生效。
                </template>
                留空保存即解除。
              </p>
              <p class="mt-2 text-[11px] leading-relaxed text-gray-400">
                绑定位置：<code class="font-mono">{{ paramSlot(paramBindCtx.tool, paramBindCtx.name) }}</code>
              </p>

              <div class="mt-3 space-y-2">
                <CredentialPicker v-model="paramBindSecretId" scene="mcp" @picked="onParamBindPicked" />
                <!-- 参数是整值注入：结构化凭据不选字段，注进去的就是一整段 JSON -->
                <SecretFieldSelect
                  v-if="paramBindSecretId"
                  v-model="paramBindValuePath"
                  :secret-id="paramBindSecretId"
                  @loaded="onParamBindFieldsLoaded"
                />
              </div>

              <!-- 平台级工具 + 个人凭据：后端会降级成本人绑定，别人调用拿不到值 -->
              <p
                v-if="paramPersonalScopeNotice"
                class="mt-2 rounded-md bg-amber-50 px-2 py-1.5 text-[11px] leading-relaxed text-amber-700"
              >{{ paramPersonalScopeNotice }}</p>

              <div class="mt-4 flex justify-end gap-2">
                <button
                  type="button"
                  class="rounded-lg px-3 py-1.5 text-sm text-gray-600 hover:bg-gray-100"
                  @click="paramBindCtx = null"
                >取消</button>
                <button
                  type="button"
                  :disabled="paramBindBusy"
                  class="rounded-lg bg-violet-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-violet-700 disabled:opacity-60"
                  @click="saveParamBind"
                >
                  {{ paramBindBusy ? '保存中…' : paramBindSecretId ? '保存绑定' : '解除绑定' }}
                </button>
              </div>
            </div>
          </div>
        </Teleport>

        <!-- 为「其他 Header」绑定凭据 -->
        <Teleport to="body">
          <div
            v-if="headerBindSlot"
            class="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 p-4"
            @click.self="headerBindSlot = null"
          >
            <div class="w-full max-w-md rounded-2xl bg-white p-5 shadow-2xl">
              <h3 class="text-base font-semibold text-gray-900">
                为 <code class="rounded bg-gray-100 px-1.5 py-0.5 text-sm">{{ headerBindSlot }}</code> 绑定凭据
              </h3>
              <p class="mt-1 text-xs leading-relaxed text-gray-500">
                绑定后这个 Header 的值不写进服务配置，调用时按当前用户现取——
                导出服务配置、复制给别人的时候都不会带走密钥。
              </p>

              <div class="mt-3 space-y-2">
                <CredentialPicker v-model="headerBindSecretId" scene="mcp" @picked="onHeaderBindPicked" />
                <!-- 结构化凭据必须落到具体字段，否则注进去的是一整段 JSON -->
                <SecretFieldSelect
                  v-if="headerBindSecretId"
                  v-model="headerBindValuePath"
                  :secret-id="headerBindSecretId"
                  @loaded="onHeaderBindFieldsLoaded"
                />
              </div>

              <p
                v-if="headerPersonalScopeNotice && !headerBindError"
                class="mt-2 rounded-md bg-amber-50 px-2 py-1.5 text-[11px] leading-relaxed text-amber-700"
              >{{ headerPersonalScopeNotice }}</p>
              <p v-if="headerBindError" class="mt-2 text-[11px] text-red-600">{{ headerBindError }}</p>
              <p v-else-if="!headerPersonalScopeNotice && headerBindSlot && bindingOfHeader(headerBindSlot)" class="mt-2 text-[11px] text-emerald-600">
                当前已绑定
                <SecretBindingLabel
                  :secret-key="bindingOfHeader(headerBindSlot)?.secret_key"
                  :format="bindingOfHeader(headerBindSlot)?.value_format"
                  :template="bindingOfHeader(headerBindSlot)?.value_template"
                  :value-path="bindingOfHeader(headerBindSlot)?.value_path"
                  size="sm"
                />
              </p>

              <div class="mt-4 flex justify-end gap-2">
                <button type="button" class="rounded-lg px-3 py-1.5 text-sm text-gray-600 hover:bg-gray-100" @click="headerBindSlot = null">
                  取消
                </button>
                <button
                  type="button"
                  :disabled="headerBindBusy"
                  class="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-60"
                  @click="saveHeaderBind"
                >
                  {{ headerBindBusy ? '保存中…' : headerBindSecretId ? '保存绑定' : '解除绑定' }}
                </button>
              </div>
            </div>
          </div>
        </Teleport>

    <!-- 规则编辑器：与参数设置弹窗并列，自己一层 Teleport。
         放在最外层是因为它会在参数弹窗之上再弹一层，嵌进去会被自己的
         overflow 容器裁掉。 -->
    <!-- show-value-path=false：参数入口要的是「一个整段值」，规则命中的凭据整段注入。
         摆出「取用字段」等于问一个此刻没法回答的问题——命中哪条凭据运行时才知道。 -->
    <SecretLocatorEditor
      :open="Boolean(locatorTarget)"
      :rule="locatorTarget ? locatorTarget.existingRule : null"
      :slot="locatorTarget ? locatorTarget.slot : ''"
      consumer-type="mcp_server"
      :arg-options="locatorTarget ? locatorTarget.args : []"
      :title="locatorTarget ? `凭据匹配规则 · ${locatorTarget.title}` : '凭据匹配规则'"
      :show-value-path="false"
      :show-value-template="false"
      @update:open="(value: boolean) => { if (!value) locatorTarget = null }"
      @save="applyLocatorRule"
    />

</template>

<style scoped>

</style>
