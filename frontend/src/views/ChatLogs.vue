<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, computed, watch, nextTick } from 'vue'
import {
  agentApi,
  type AgentExecutionHistory,
  type AIAgent,
  type ContextCompactionRecord,
  type ChatUserSummary,
} from '../api/agent'
import {
  ChatBubbleLeftRightIcon,
  FunnelIcon,
  ArrowPathIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  MagnifyingGlassIcon,
  ClockIcon,
  ExclamationCircleIcon,
  SparklesIcon,
  ArrowDownTrayIcon,
  DocumentDuplicateIcon,
  DocumentIcon,
  FolderIcon,
  PrinterIcon,
  WrenchScrewdriverIcon,
  XMarkIcon,
  Squares2X2Icon,
} from '@heroicons/vue/24/outline'
import { format } from 'date-fns'
import { zhCN } from 'date-fns/locale'
import { renderMarkdown } from '@/utils/markdown'
import { useToast } from '@/composables/useToast'
import { useUser } from '@/composables/useUser'
import { parsePageInput } from '../utils/pagination'
import {
  buildChatSessionMarkdown,
  buildSessionExportFilename,
  downloadMarkdownFile,
  type ChatTraceDetail,
} from '@/utils/chatSessionExport'
import { copyToClipboard } from '@/utils/clipboard'
import ContextCompactionTimeline from '@/components/chat/ContextCompactionTimeline.vue'
import ChatLogStylePopover from '@/components/chat/ChatLogStylePopover.vue'
// 日志页没有画布宿主：AI 回复里的 PDF / Office / 图片 / HTML 链接改由只读预览弹窗接管，
// 否则渲染器 emit 后立刻 preventDefault，点文件毫无反应（用户反馈的「打不开文件」）。
import LogFilePreviewModal from '@/components/chat/LogFilePreviewModal.vue'
import {
  resolveWorkspaceCanvasPreviewPayload,
  useReadonlyFilePreview,
} from '@/composables/useReadonlyFilePreview'
import UserQuestionCard from '@/components/UserQuestionCard.vue'
// AI 回复必须与聊天页走同一个渲染器，否则 ```chart / ```mermaid / <sql_plan> 会退化成
// 裸代码块（日志里只剩一坨 JSON）。只读模式：不接引用面板、产物下载按钮与画布。
import MessageRenderer from '@/components/MessageRenderer.vue'
// 该渲染器的排版样式一直由宿主提供，抽成一份共用，避免日志页再手抄一遍。
import '@/styles/messageMarkdownHost.css'
// 聊天日志专属的阅读与打印排版主题（严格作用域在 .chat-log-reading-area，不影响 AI 聊天页）
import '@/styles/chatLogReadingThemes.css'
import {
  getChatLogReadingStyle,
  readChatLogReadingPrefs,
  saveChatLogReadingPrefs,
  type ChatLogReadingPrefs,
} from '@/utils/chatLogReadingStyle'
import {
  applyUserQuestionReceipts,
  parseUserQuestionReceipt,
  userQuestionStatesFromTimeline,
  userQuestionTextFromTimeline,
  type UserQuestionReceipt,
  type UserQuestionState,
} from '@/utils/userQuestion'
import {
  formatSubagentTraceSummary,
  normalizeSubagentTraceMeta,
  subagentDisplayName,
} from '@/utils/subagentTrace'
import { imageUsageChips, imageUsageFromStep } from '@/utils/traceUsage'
import {
  compactSingleLine,
  countTurnToolSteps,
  formatChatLogUserName,
  formatDurationMs,
  getChatLogStatusMeta,
  getTraceEventMeta,
  parseAttachmentHints,
  parseChatLogQuery,
  summarizeTraceStep,
  type ParsedAttachmentHint,
} from '@/utils/chatLogPresentation'
import {
  resolveDocumentViewerMime,
  resolveFsPreviewUrl,
} from '@/utils/workspaceFilePreview'
import { buildWorkspaceDownloadUrl } from '@/utils/workspaceDownloadUrl'
import { resolveGeneratedPreviewPlan } from '@/utils/generatedFilePreviewPlan'

const { showToast } = useToast()
const { hasPermission } = useUser()

const canExportLogs = computed(() => hasPermission('element:chat_logs:export'))

const cachedUser = localStorage.getItem('user_info')
const userInfo = ref(cachedUser ? JSON.parse(cachedUser) : null)
const isAdmin = computed(() => userInfo.value?.role === 'admin')

/**
 * 聊天日志审计页的两套数据源。
 *
 * - admin：走 `/api/v1/chat/admin/*` 审计端点，可跨用户查看（这是本页存在的意义）；
 * - 其他用户（拥有 `menu:chat_logs` 时）：退化为只看自己的会话。
 *
 * 后端把两者做成不同端点，是为了让聊天界面（EmbedChat）不可能误用跨用户视图：
 * 常规 `/chat/history`、`/chat/logs/*` 始终按当前用户过滤，任何角色都一样。
 */
const historyApi = computed(() =>
  isAdmin.value ? agentApi.getAdminChatHistory : agentApi.getChatHistory,
)
const traceApi = computed(() =>
  isAdmin.value ? agentApi.getAdminChatTrace : agentApi.getChatTrace,
)
const compactionsApi = computed(() =>
  isAdmin.value ? agentApi.getAdminContextCompactions : agentApi.getContextCompactions,
)

/**
 * 左侧列表的三种视图：
 * - `conversation`：按会话分组（默认）
 * - `turn`：按调用（每轮一行）
 * - `user`：按用户聚合。回答「谁在用、用了多少、谁在报错」，是先列用户、
 *   点进去再用 `activeUser` 过滤出这个人会话的两级结构。
 *
 * `user` 视图只有 admin 有：普通用户的日志本来就只有自己，按人分组没有信息量。
 */
const viewMode = ref<'conversation' | 'turn' | 'user'>('conversation')
/** 「按用户」视图的用户聚合行（会话数 / 轮次数 / 异常数 / 最近活跃） */
const userSummaries = ref<ChatUserSummary[]>([])
/**
 * 已进入的某个用户（存整行聚合快照，而不是只存用户名）：面包屑要显示
 * 「N 会话 · N 轮 · N 异常」，若只存用户名就得依赖上一页的列表数据，
 * 而进入用户后列表会被会话数据替换，统计会整行消失。
 */
const activeUser = ref<ChatUserSummary | null>(null)
/** 用户列表排序：recent（最近活跃）| sessions | errors | name */
const userSort = ref<'recent' | 'sessions' | 'errors' | 'name'>('recent')
/**
 * 「按用户」第一层的搜索词（后端只匹配用户名 / 真实姓名）。
 *
 * 下钻到某个用户后，同一个关键词在后端变成「搜消息正文」——不暂存并清空的话，
 * 「搜真实姓名找到人 → 点进去」会拿这个姓名去搜正文，直接得到空列表，
 * 面包屑却还写着这个人有 N 个会话。
 */
const userListKeyword = ref('')

const isUserListView = computed(() => viewMode.value === 'user' && !activeUser.value)
const isUserSessionView = computed(() => viewMode.value === 'user' && !!activeUser.value)

/** 用户展示名：`用户名 · 真实姓名`（真实姓名缺失时只显示用户名）。 */
const userLabel = (user: { username?: string | null; real_name?: string | null } | null) =>
  formatChatLogUserName(user?.username, user?.real_name)

/** 会话行 / 轮次行的归属人展示名。 */
const logUserLabel = (log: { username?: string | null; user_real_name?: string | null } | null) =>
  formatChatLogUserName(log?.username, log?.user_real_name)

const logs = ref<AgentExecutionHistory[]>([])
const agents = ref<AIAgent[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(15)

// 会话常达数百上千条，只靠上一页/下一页要翻几十次；这里支持直接输入页码跳转
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const pageInput = ref('')
watch(page, (value) => { pageInput.value = String(value) }, { immediate: true })

const applyPageInput = () => {
  const target = parsePageInput(pageInput.value, page.value, totalPages.value)
  pageInput.value = String(target)
  if (target !== page.value) page.value = target // watch([page, pageSize]) 负责重新拉取
}

const loading = ref(false)
const showFilters = ref(false)
const isListCollapsed = ref(false)
/** 移动端（<768px）Master-Detail 切屏状态：false 看列表页，true 看全屏详情页 */
const mobileDetailOpen = ref(false)

const filters = ref({
  agent_id: '',
  username: '',
  keyword: '',
  status: '',
  start_date: '',
  end_date: '',
})

const quickStatusOptions = [
  { value: '', label: '全部', dotClass: '' },
  { value: 'success', label: '成功', dotClass: 'bg-emerald-500' },
  { value: 'error', label: '异常', dotClass: 'bg-red-500' },
  { value: 'cancelled', label: '已取消', dotClass: 'bg-slate-400' },
] as const

const selectedId = ref<number | string | null>(null)
const activeDetailTab = ref<'conversation' | 'trace' | 'context'>('conversation')
const replyViewMode = ref<'render' | 'source'>('render')
const turnReplyModes = ref<Record<string | number, 'render' | 'source'>>({})
const expandedAutoRuleTurns = ref<Record<string | number, boolean>>({})
const expandedTraceSteps = ref<Record<string, boolean>>({})
const traceDetail = ref<any>(null)
const traceLoading = ref(false)
const contextCompactions = ref<ContextCompactionRecord[]>([])
const contextLoading = ref(false)
const contextError = ref(false)
const contextLoadedFor = ref('')
let contextRequestVersion = 0
const exporting = ref(false)

// 桌面端排版样式偏好（持久化到 localStorage；移动端不展示该入口，不影响 AI 聊天页）
const readingPrefs = ref<ChatLogReadingPrefs>(readChatLogReadingPrefs())
const currentReadingStyle = computed(() => getChatLogReadingStyle(readingPrefs.value.styleId))
watch(readingPrefs, (next) => saveChatLogReadingPrefs(next), { deep: true })

// 右上角「导出 ▾」下拉菜单（导出 Markdown / 按当前排版打印；按触发源单点挂载，避免展开态与折叠态双份 DOM）
const exportMenuPlacement = ref<'full' | 'compact' | null>(null)
const exportMenuOpen = computed(() => exportMenuPlacement.value !== null)
const exportMenuRef = ref<HTMLElement | null>(null)
const exportMenuCompactRef = ref<HTMLElement | null>(null)

const closeExportMenu = () => {
  exportMenuPlacement.value = null
}

const toggleExportMenu = (placement: 'full' | 'compact') => {
  exportMenuPlacement.value = exportMenuPlacement.value === placement ? null : placement
}

const handleExportMenuOutsidePointerDown = (event: PointerEvent) => {
  if (!exportMenuOpen.value) return
  const target = event.target as Node
  const insideFull = exportMenuRef.value?.contains(target) ?? false
  const insideCompact = exportMenuCompactRef.value?.contains(target) ?? false
  if (!insideFull && !insideCompact) {
    closeExportMenu()
  }
}

const handleExportMenuKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape' && exportMenuOpen.value) {
    event.preventDefault()
    event.stopImmediatePropagation()
    closeExportMenu()
  }
}

// 桌面端详情头部可折叠（方案 A 38px 单行紧凑条 + 方案 C 滚动自动收起 + localStorage 记住手动折叠状态）
const DETAIL_HEADER_COLLAPSED_STORAGE_KEY = 'nanzi_chat_logs_detail_header_collapsed'
const DETAIL_HEADER_AUTO_COLLAPSE_TOP = 96
const DETAIL_HEADER_AUTO_EXPAND_TOP = 12
const DETAIL_HEADER_MIN_SCROLL_SLACK = 140
const DETAIL_HEADER_SCROLL_COOLDOWN_MS = 260

const readSavedDetailHeaderCollapsed = () => {
  if (typeof localStorage === 'undefined') return false
  try {
    return localStorage.getItem(DETAIL_HEADER_COLLAPSED_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

const persistDetailHeaderCollapsed = (collapsed: boolean) => {
  if (typeof localStorage === 'undefined') return
  try {
    localStorage.setItem(DETAIL_HEADER_COLLAPSED_STORAGE_KEY, collapsed ? '1' : '0')
  } catch {
    // 忽略配额或隐私模式异常
  }
}

const isDetailHeaderPinnedCollapsed = ref<boolean>(readSavedDetailHeaderCollapsed())
const isDetailHeaderAutoCollapsed = ref(false)
const isDetailHeaderCollapsed = computed(
  () => isDetailHeaderPinnedCollapsed.value || isDetailHeaderAutoCollapsed.value,
)
const conversationScrollRef = ref<HTMLElement | null>(null)
const traceScrollRef = ref<HTMLElement | null>(null)
let detailHeaderScrollLockUntil = 0
let detailHeaderAutoThreshold = DETAIL_HEADER_AUTO_COLLAPSE_TOP

const getActiveDetailScrollEl = () => {
  if (activeDetailTab.value === 'conversation') return conversationScrollRef.value
  if (activeDetailTab.value === 'trace') return traceScrollRef.value
  return null
}

const lockDetailHeaderScrollBriefly = () => {
  detailHeaderScrollLockUntil =
    (typeof performance !== 'undefined' ? performance.now() : Date.now()) +
    DETAIL_HEADER_SCROLL_COOLDOWN_MS
}

const collapseDetailHeaderPinned = () => {
  closeExportMenu()
  isDetailHeaderPinnedCollapsed.value = true
  isDetailHeaderAutoCollapsed.value = false
  persistDetailHeaderCollapsed(true)
  lockDetailHeaderScrollBriefly()
}

const expandDetailHeader = () => {
  closeExportMenu()
  isDetailHeaderPinnedCollapsed.value = false
  isDetailHeaderAutoCollapsed.value = false
  persistDetailHeaderCollapsed(false)
  lockDetailHeaderScrollBriefly()
  // 如果是在阅读中途手动展开，把再次自动收起的门槛抬高到当前滚动位置 + 120px，
  // 避免刚展开看元信息/Trace 时轻微滚动就又被自动收回去；滚回顶部后自动恢复默认门槛。
  const currentTop = getActiveDetailScrollEl()?.scrollTop ?? 0
  detailHeaderAutoThreshold =
    currentTop > DETAIL_HEADER_AUTO_EXPAND_TOP
      ? currentTop + 120
      : DETAIL_HEADER_AUTO_COLLAPSE_TOP
}

const handleDetailBodyScroll = (event: Event) => {
  // 仅桌面端启用折叠联动；用户已手动固定折叠时无需滚动干预
  if (typeof window !== 'undefined' && window.innerWidth < 768) return
  if (isDetailHeaderPinnedCollapsed.value) return
  const now = typeof performance !== 'undefined' ? performance.now() : Date.now()
  if (now < detailHeaderScrollLockUntil) return

  const el = event.target as HTMLElement | null
  if (!el) return
  const scrollTop = el.scrollTop

  if (scrollTop <= DETAIL_HEADER_AUTO_EXPAND_TOP) {
    detailHeaderAutoThreshold = DETAIL_HEADER_AUTO_COLLAPSE_TOP
    if (isDetailHeaderAutoCollapsed.value) {
      closeExportMenu()
      isDetailHeaderAutoCollapsed.value = false
      lockDetailHeaderScrollBriefly()
    }
    return
  }

  // 内容可滚余量不足时不触发自动收起，防止高度缩减后把 scrollTop 压回顶部引发来回抖动
  const scrollSlack = el.scrollHeight - el.clientHeight
  if (
    !isDetailHeaderAutoCollapsed.value &&
    scrollSlack > DETAIL_HEADER_MIN_SCROLL_SLACK &&
    scrollTop >= detailHeaderAutoThreshold
  ) {
    closeExportMenu()
    isDetailHeaderAutoCollapsed.value = true
    lockDetailHeaderScrollBriefly()
  }
}

// 桌面端左侧列表可拖拽调宽（持久化到 localStorage；移动端不启用）
const LIST_WIDTH_STORAGE_KEY = 'nanzi_chat_logs_list_width'
const DEFAULT_LIST_WIDTH = 336
const MIN_LIST_WIDTH = 240
const MAX_LIST_WIDTH = 560

const readSavedListWidth = () => {
  if (typeof localStorage === 'undefined') return DEFAULT_LIST_WIDTH
  try {
    const num = Number(localStorage.getItem(LIST_WIDTH_STORAGE_KEY))
    if (Number.isFinite(num) && num >= MIN_LIST_WIDTH && num <= MAX_LIST_WIDTH) {
      return Math.round(num)
    }
  } catch {
    // 忽略隐私模式读取失败
  }
  return DEFAULT_LIST_WIDTH
}

const splitContainerRef = ref<HTMLElement | null>(null)
const listWidth = ref<number>(readSavedListWidth())
const isResizingList = ref(false)
/** 拖拽变窄后自动切换紧凑顶部/底部分页，避免按钮文字与页码折行或被截断 */
const isCompactListHeader = computed(() => listWidth.value < 292)
const isCompactListFooter = computed(() => listWidth.value < 312)
let resizeStartX = 0
let resizeStartWidth = DEFAULT_LIST_WIDTH

const clampListWidth = (candidate: number) => {
  const containerWidth = splitContainerRef.value?.clientWidth || 0
  const dynamicMax = containerWidth > 0 ? Math.min(MAX_LIST_WIDTH, Math.floor(containerWidth * 0.52)) : MAX_LIST_WIDTH
  const upper = Math.max(MIN_LIST_WIDTH, dynamicMax)
  return Math.max(MIN_LIST_WIDTH, Math.min(upper, Math.round(candidate)))
}

const persistListWidth = (width: number) => {
  if (typeof localStorage === 'undefined') return
  try {
    localStorage.setItem(LIST_WIDTH_STORAGE_KEY, String(width))
  } catch {
    // 忽略配额或隐私模式异常
  }
}

const handleResizePointerMove = (event: PointerEvent) => {
  if (!isResizingList.value) return
  listWidth.value = clampListWidth(resizeStartWidth + (event.clientX - resizeStartX))
}

const stopListResize = () => {
  if (!isResizingList.value) return
  isResizingList.value = false
  window.removeEventListener('pointermove', handleResizePointerMove)
  window.removeEventListener('pointerup', stopListResize)
  window.removeEventListener('pointercancel', stopListResize)
  if (typeof document !== 'undefined') {
    document.body.style.userSelect = ''
    document.body.style.cursor = ''
  }
  persistListWidth(listWidth.value)
}

const startListResize = (event: PointerEvent) => {
  if (event.button !== 0) return
  event.preventDefault()
  isResizingList.value = true
  resizeStartX = event.clientX
  resizeStartWidth = listWidth.value
  if (typeof document !== 'undefined') {
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'col-resize'
  }
  window.addEventListener('pointermove', handleResizePointerMove)
  window.addEventListener('pointerup', stopListResize)
  window.addEventListener('pointercancel', stopListResize)
}

const resetListWidth = () => {
  listWidth.value = clampListWidth(DEFAULT_LIST_WIDTH)
  persistListWidth(listWidth.value)
}

const handleListSplitterKeydown = (event: KeyboardEvent) => {
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    event.preventDefault()
    const delta = event.key === 'ArrowRight' ? 16 : -16
    listWidth.value = clampListWidth(listWidth.value + delta)
    persistListWidth(listWidth.value)
  } else if (event.key === 'Home') {
    event.preventDefault()
    resetListWidth()
  }
}

const syncListWidthOnViewportResize = () => {
  // 仅在桌面端视口校准宽度，避免浏览器临时缩窄到移动端尺寸时把用户调好的桌面宽度压回最小值
  if (typeof window !== 'undefined' && window.innerWidth < 768) return
  listWidth.value = clampListWidth(listWidth.value)
}

let cleanupPrintClass: (() => void) | null = null

/** 按当前选中的排版样式调用浏览器打印机（或另存为 PDF）。 */
const printSession = async () => {
  closeExportMenu()
  if (!canExportLogs.value) {
    showToast('无导出权限', 'warning')
    return
  }
  if (!selectedLog.value) return
  if (turnsLoading.value) {
    showToast('对话记录仍在加载中，请稍候再打印', 'info')
    return
  }
  if (activeDetailTab.value !== 'conversation') {
    activeDetailTab.value = 'conversation'
  }
  await nextTick()
  if (typeof document === 'undefined' || typeof window === 'undefined') return

  cleanupPrintClass?.()
  document.body.classList.add('chat-logs-printing')
  let raf1 = 0
  let raf2 = 0
  let canceled = false
  const finish = () => {
    canceled = true
    if (raf1) cancelAnimationFrame(raf1)
    if (raf2) cancelAnimationFrame(raf2)
    raf1 = 0
    raf2 = 0
    document.body.classList.remove('chat-logs-printing')
    window.removeEventListener('afterprint', finish)
    cleanupPrintClass = null
  }
  cleanupPrintClass = finish
  window.addEventListener('afterprint', finish, { once: true })

  // 等两帧让切 Tab 与打印样式布局稳定后再弹系统打印对话框；卸载时会通过 finish 取消 rAF
  raf1 = requestAnimationFrame(() => {
    if (canceled) return
    raf2 = requestAnimationFrame(() => {
      if (canceled) return
      try {
        window.print()
      } catch {
        finish()
      }
    })
  })
}

// 只读文件预览：画布事件与产物链接两条入口收敛在 composable 里，页面额外补齐本地工作区路径转换与附件入口
const {
  filePreview: logFilePreview,
  openFilePreview,
  closeFilePreview: closeLogFilePreview,
  handleCanvasPreview: handleBaseCanvasPreview,
  handleGeneratedFilePreview,
} = useReadonlyFilePreview()

const handleCanvasPreview = (payload: Parameters<typeof handleBaseCanvasPreview>[0]) => {
  // 日志页已登录：AI 回复里的 `[打开]` 按钮（canvas://file?path=...）与裸服务器路径
  // 统一解析为鉴权预览 + 下载地址；其它链接（产物 / 静态 / 外链）走通用分支。
  const convId = activeTurn.value?.conversation_id || selectedLog.value?.conversation_id || undefined
  const workspacePayload = resolveWorkspaceCanvasPreviewPayload(payload, convId)
  if (workspacePayload) {
    openFilePreview(workspacePayload)
    return
  }
  handleBaseCanvasPreview(payload)
}

/**
 * 每轮的用户附件卡片数据（从提问文本解析，历史行没有结构化的 files 字段）。
 *
 * 放在 computed 里按轮缓存：模板里列表气泡与详情气泡都会用到，逐次调用正则
 * 在长会话（100 轮）里会明显拖慢滚动。
 */
const attachmentsByTurn = computed(() => {
  const map: Record<string, ParsedAttachmentHint[]> = {}
  for (const turn of conversationTurns.value) {
    const list = parseAttachmentHints(turn.query)
    if (list.length) map[String(turn.id)] = list
  }
  return map
})

/** 点附件卡片：走鉴权预览接口，类型按扩展名判定（与工作区/画布同一套规则）。 */
const openAttachmentPreview = (attachment: ParsedAttachmentHint, conversationId?: string | null) => {
  if (attachment.kind === 'dir' || !attachment.path) {
    showToast('该附件没有可预览的文件路径', 'info')
    return
  }
  const previewUrl = resolveFsPreviewUrl(attachment.path, conversationId || undefined)
  const plan = resolveGeneratedPreviewPlan(attachment.filename)
  openFilePreview({
    type: plan.canvasType || '',
    title: attachment.filename,
    content: previewUrl,
    // 预览接口按扩展名白名单放行，下载必须走 fs/download（zip 等在那里才不会被 400）
    downloadUrl: buildWorkspaceDownloadUrl(attachment.path, conversationId || undefined),
    documentMeta: {
      filename: attachment.filename,
      mime: resolveDocumentViewerMime(attachment.filename),
    },
  })
}

// 多轮对话状态
/** 日志轮次：附带从 process_timeline 快照重建的提问卡，用于只读回放 AI 的主动提问。 */
type ConversationTurn = AgentExecutionHistory & {
  userQuestion?: UserQuestionState
  /** 修复前落库的轮次没有卡片快照，退化为只回放问题文本 */
  userQuestionText?: string
}
const conversationTurns = ref<ConversationTurn[]>([])
/** 该会话的总轮数（后端 total）。详情首屏只取最近 100 轮，更早的按需补拉。 */
const turnsTotal = ref(0)
const turnsLoading = ref(false)
/** 「加载更早的轮次」进行中。与首屏 turnsLoading 分开：切换会话时首屏请求会作废旧补拉。 */
const loadingOlderTurns = ref(false)
const selectedTraceId = ref<string | null>(null)
let turnsRequestVersion = 0
/** 会话详情单页轮次上限：首屏只取最近这么多轮，其余由「加载更早的轮次」补齐。 */
const CHAT_TURNS_PAGE_SIZE = 100
/**
 * 单次点击最多补拉几页。
 *
 * 每轮都是一整段 AI 回复（`MessageRenderer` 全量渲染），一次补到上千轮会把详情区
 * 同时渲染的回复数量翻十倍——那正是当初只取 100 轮的顾虑。缺几十轮（107 轮这种
 * 最常见的情况）仍是一次点击补完；缺口更大时按钮会继续显示剩余量，再点一次。
 */
const MAX_OLDER_PAGES_PER_CLICK = 3

const selectedLog = computed(
  () => logs.value.find((l) => l.id === selectedId.value) || null,
)

const activeTurn = computed(() => {
  if (selectedTraceId.value) {
    const found = conversationTurns.value.find((t) => t.trace_id === selectedTraceId.value)
    if (found) return found
  }
  return selectedLog.value
})

const activeTurnIndex = computed(() => {
  if (!conversationTurns.value.length) return -1
  if (selectedTraceId.value) {
    const idx = conversationTurns.value.findIndex((t) => t.trace_id === selectedTraceId.value)
    if (idx !== -1) return idx
  }
  return conversationTurns.value.length - 1
})

/**
 * 已载入轮次是「最近 N 轮」时，数组首项对应的真实轮次号 = 偏移 + 1。
 *
 * 会话超过 100 轮时详情首屏只载入最近 100 轮；若仍按下标从 1 编号，真实第 8~107 轮
 * 会被标成「第 1~100 轮」——审计场景按轮次号对账会整体错位，比少显示几轮更隐蔽。
 */
const turnsIndexOffset = computed(() =>
  Math.max(0, turnsTotal.value - conversationTurns.value.length),
)
/** 尚未载入的更早轮次数；> 0 说明列表顶部缺了这一段。 */
const hasOlderTurns = computed(() => turnsIndexOffset.value > 0)
/** 数组下标 → 真实轮次号（1 起）。模板里所有「第 N 轮」都走这里，避免再出现按下标编号。 */
const turnNumberLabel = (index: number) => index + turnsIndexOffset.value + 1

const selectedSessionParsedQuery = computed(() => {
  const firstTurn = conversationTurns.value[0]
  return parseChatLogQuery(firstTurn?.query || selectedLog.value?.query)
})

const selectedStatusMeta = computed(() =>
  getChatLogStatusMeta(activeTurn.value?.status || selectedLog.value?.status),
)

const getTurnReplyMode = (id: string | number) => turnReplyModes.value[id] || 'render'
const setTurnReplyMode = (id: string | number, mode: 'render' | 'source') => {
  turnReplyModes.value[id] = mode
}

const isAutoRuleExpanded = (id: string | number) => !!expandedAutoRuleTurns.value[id]
const toggleAutoRuleExpanded = (id: string | number) => {
  expandedAutoRuleTurns.value[id] = !expandedAutoRuleTurns.value[id]
}

const traceSteps = computed<any[]>(() => traceDetail.value?.steps || [])

const traceTotalStepMs = computed(() =>
  traceSteps.value.reduce((sum, step) => sum + Math.max(0, Number(step?.execution_time_ms || 0)), 0),
)

const traceToolCallCount = computed(() =>
  traceSteps.value.filter((step) => step?.event_type === 'tool_call' || !!step?.tool_name).length,
)

const getTraceStepKey = (idx: number) => `${selectedTraceId.value || 'trace'}-${idx}`

const isTraceStepExpanded = (step: any, idx: number) => {
  const key = getTraceStepKey(idx)
  if (expandedTraceSteps.value[key] !== undefined) {
    return expandedTraceSteps.value[key]
  }
  // 异常步、子代理委派、图像用量或少步链路默认展开，降低排查点击次数
  return (
    step?.status !== 'success' ||
    step?.event_type === 'error' ||
    !!step?.error_message ||
    !!getSubagentMeta(step) ||
    !!imageUsageFromStep(step) ||
    traceSteps.value.length <= 2
  )
}

const toggleTraceStep = (step: any, idx: number) => {
  const key = getTraceStepKey(idx)
  expandedTraceSteps.value[key] = !isTraceStepExpanded(step, idx)
}

const setAllTraceStepsExpanded = (expanded: boolean) => {
  traceSteps.value.forEach((_, idx) => {
    expandedTraceSteps.value[getTraceStepKey(idx)] = expanded
  })
}

const stepDurationPercent = (step: any) => {
  const totalMs = traceTotalStepMs.value
  const ms = Math.max(0, Number(step?.execution_time_ms || 0))
  if (!totalMs || !ms) return 0
  return Math.max(4, Math.min(100, Math.round((ms / totalMs) * 100)))
}

/** 无回复轮次的说明文案。
 *
 * 原先只显示「(无响应内容)」，用户看不出这是被取消、执行失败，还是模型确实没返回——
 * 这三种情况的处置完全不同（取消无需追查、失败要看轨迹、静默无返回才可能是异常）。
 */
const emptyReplyView = (turn: ConversationTurn) => {
  const status = (turn.status || '').trim().toLowerCase()
  if (status === 'cancelled') {
    return {
      title: '该轮已取消，未产生回复',
      detail: '在模型返回前被中断或取消，因此没有回复内容。',
    }
  }
  if (status === 'interrupted') {
    return {
      title: '该轮已中断，未产生回复',
      detail: '执行在中途被中断，因此没有产生完整回复，可在「轨迹」页签中查看中断前步骤。',
    }
  }
  if (status === 'error') {
    return {
      title: '该轮执行失败，未产生回复',
      detail: '可在「轨迹」页签中查看具体的错误信息。',
    }
  }
  if (status === 'awaiting_permission') {
    return {
      title: '该轮正在等待工具授权，尚未产生回复',
      detail: '模型请求工具授权后挂起等待确认，可在「轨迹」页签中查看待确认工具。',
    }
  }
  if (status === 'awaiting_external_execution') {
    return {
      title: '该轮正在等待外部执行结果，尚未产生回复',
      detail: '工具已交给外部环境执行，尚未收到回传结果。',
    }
  }
  if (status === 'awaiting_user') {
    return {
      title: '该轮正在等待用户交互，尚未产生回复',
      detail: '模型或子代理正在等待用户确认或授权，可在「轨迹」页签中查看详情。',
    }
  }
  if (status === 'rejected') {
    return {
      title: '该轮工具授权已被拒绝，未产生回复',
      detail: '用户拒绝了工具执行请求，因此未继续生成最终回复。',
    }
  }
  return {
    title: '该轮未产生回复',
    detail: '模型没有返回任何内容，可在「轨迹」页签中确认执行情况。',
  }
}

const hasAdvancedFilters = computed(() =>
  Boolean(
    filters.value.agent_id ||
      filters.value.username ||
      filters.value.start_date ||
      filters.value.end_date,
  ),
)

const hasActiveFilters = computed(() =>
  Object.values(filters.value).some((v) => v !== ''),
)

const fetchAgents = async () => {
  try {
    // 审计页要能筛选历史日志，因此连同已停用智能体一起取；
    // /agents/ 需要「智能体管理」菜单权限，仅有 menu:chat_logs 时会 403 导致筛选为空。
    const res = await agentApi.listAllowedAgents({ includeDisabled: true })
    agents.value = res.data
  } catch (e) {
    console.error('Failed to fetch agents', e)
  }
}

let logsRequestVersion = 0

/** 用户视图下的一次聚合请求：只取一页用户统计，不加载任何会话正文。 */
const fetchUserSummaries = async (requestVersion: number) => {
  const res = await agentApi.getAdminChatUserSummary({
    page: page.value,
    page_size: pageSize.value,
    keyword: filters.value.keyword || undefined,
    status: filters.value.status || undefined,
    agent_id: filters.value.agent_id || undefined,
    start_date: filters.value.start_date || undefined,
    end_date: filters.value.end_date || undefined,
    sort: userSort.value,
  })
  if (requestVersion !== logsRequestVersion) return
  userSummaries.value = res.data.data.items || []
  total.value = res.data.data.total
  // 用户视图没有「当前会话」：右侧详情回到空态，避免停在上一屏的会话上。
  logs.value = []
  selectedId.value = null
  mobileDetailOpen.value = false
}

const fetchLogs = async () => {
  // 与 loadContextCompactions / loadConversationTurns 保持同一套竞态保护：
  // 连续切换筛选或翻页时，先发的请求可能后到，不加版本号就会用旧结果覆盖新列表。
  const requestVersion = ++logsRequestVersion
  loading.value = true
  try {
    if (isUserListView.value) {
      await fetchUserSummaries(requestVersion)
      return
    }
    userSummaries.value = []

    const params: Record<string, any> = {
      page: page.value,
      page_size: pageSize.value,
      // 「按用户」进入某个用户后看到的仍是会话列表，必须按会话分组，
      // 否则同一个对话会被拆成一行一轮。
      group_by_conversation: viewMode.value !== 'turn',
      ...filters.value,
    }
    // 进入某个用户后以该用户为准：高级筛选里可能还留着上一个用户的用户名。
    // 用聚合键 user_key 而不是用户名：用户名等值过滤会漏掉 username 为空串、
    // 只有 user_id 的历史行——那些行在用户卡上已经算进了这个人的会话数。
    if (activeUser.value?.user_key) {
      params.user_key = activeUser.value.user_key
    }
    Object.keys(params).forEach((key) => {
      if (params[key] === '') delete params[key]
    })

    const res = await historyApi.value(params)
    if (requestVersion !== logsRequestVersion) return
    logs.value = res.data.data.items || []
    total.value = res.data.data.total

    if (
      selectedId.value == null ||
      !logs.value.some((l) => l.id === selectedId.value)
    ) {
      selectedId.value = logs.value[0]?.id ?? null
    }
    if (logs.value.length === 0) {
      mobileDetailOpen.value = false
    }
  } catch (e) {
    if (requestVersion !== logsRequestVersion) return
    console.error('Failed to fetch logs', e)
    showToast(isUserListView.value ? '获取用户统计失败' : '获取聊天日志失败', 'error')
  } finally {
    if (requestVersion === logsRequestVersion) loading.value = false
  }
}

const changeViewMode = (mode: 'conversation' | 'turn' | 'user') => {
  if (viewMode.value === mode) {
    // 已在「按用户」第二层时再点一次「按用户」= 回到用户列表，省得去找面包屑
    if (mode === 'user' && activeUser.value) backToUserList()
    return
  }
  viewMode.value = mode
  // 切换视图一律退回第一层：从「按用户 → 某个人」切走再切回来，不该停在上次那个人。
  activeUser.value = null
  // 用户视图的筛选口径里没有 username（它是等值匹配登录名的会话级条件），
  // 残留下来只会让「高级筛选」按钮亮着但结果不变。
  if (mode === 'user') filters.value.username = ''
  userListKeyword.value = ''
  userSummaries.value = []
  page.value = 1
  selectedId.value = null
  mobileDetailOpen.value = false
  fetchLogs()
}

/** 进入某个用户的会话列表（「按用户」视图的第二层）。 */
const selectUser = (user: ChatUserSummary) => {
  // user_key 是后端聚合键，两种来源都能定位到人；连它都没有说明这行归属全空，
  // 展开只会拿到所有人的会话，宁可明确提示也不要把无关会话挂在某个人名下。
  if (!user.user_key) {
    showToast('该用户的日志缺少归属信息，无法展开会话', 'warning')
    return
  }
  activeUser.value = user
  // 第一层关键词是「找人」，下钻后后端按正文搜；不换手就会把姓名当正文搜成空列表
  userListKeyword.value = filters.value.keyword
  filters.value.keyword = ''
  page.value = 1
  selectedId.value = null
  mobileDetailOpen.value = false
  fetchLogs()
}

const backToUserList = () => {
  if (!activeUser.value) return
  activeUser.value = null
  filters.value.keyword = userListKeyword.value
  page.value = 1
  selectedId.value = null
  mobileDetailOpen.value = false
  fetchLogs()
}

const applyUserSort = () => {
  // v-model 已把 userSort 改成新值，这里只负责回到第一页并重拉
  page.value = 1
  fetchLogs()
}

const applyQuickStatus = (status: string) => {
  if (filters.value.status === status) return
  filters.value.status = status
  applyFilters()
}

const clearKeyword = () => {
  if (!filters.value.keyword) return
  filters.value.keyword = ''
  applyFilters()
}

const resetFilters = () => {
  filters.value = {
    agent_id: '',
    username: '',
    keyword: '',
    status: '',
    start_date: '',
    end_date: '',
  }
  userListKeyword.value = ''
  page.value = 1
  selectedId.value = null
  mobileDetailOpen.value = false
  fetchLogs()
}

const applyFilters = () => {
  page.value = 1
  selectedId.value = null
  mobileDetailOpen.value = false
  fetchLogs()
}

const selectLog = (log: AgentExecutionHistory) => {
  selectedId.value = log.id
  mobileDetailOpen.value = true
}

const backToMobileList = () => {
  isListCollapsed.value = false
  mobileDetailOpen.value = false
}

let traceRequestVersion = 0

const loadTrace = async (traceId?: string) => {
  const requestVersion = ++traceRequestVersion
  if (!traceId) {
    traceDetail.value = null
    return
  }
  traceLoading.value = true
  traceDetail.value = null
  try {
    const res = await traceApi.value(traceId)
    // 快速连点列表项时，上一条的链路响应可能后到；丢了它，否则右侧会显示与左侧选中项
    // 不一致的链路（高亮 B、详情却是 A）。
    if (requestVersion !== traceRequestVersion) return
    traceDetail.value = res.data.data
  } catch (e) {
    if (requestVersion !== traceRequestVersion) return
    console.error('Failed to fetch trace', e)
    showToast('获取执行链路失败', 'error')
  } finally {
    if (requestVersion === traceRequestVersion) traceLoading.value = false
  }
}

const loadContextCompactions = async (conversationId?: string, force = false) => {
  const requestVersion = ++contextRequestVersion
  const id = conversationId?.trim() || ''
  if (!id) {
    contextCompactions.value = []
    contextLoadedFor.value = ''
    contextError.value = false
    contextLoading.value = false
    return
  }
  if (!force && contextLoadedFor.value === id && !contextError.value) return

  contextLoading.value = true
  contextError.value = false
  try {
    const res = await compactionsApi.value(id)
    if (requestVersion !== contextRequestVersion) return
    contextCompactions.value = res.data.data.records || []
    contextLoadedFor.value = id
  } catch (e) {
    if (requestVersion !== contextRequestVersion) return
    console.error('Failed to fetch context compactions', e)
    contextCompactions.value = []
    contextLoadedFor.value = ''
    contextError.value = true
  } finally {
    if (requestVersion === contextRequestVersion) contextLoading.value = false
  }
}

const formatDate = (dateStr: string) =>
  format(new Date(dateStr), 'yyyy-MM-dd HH:mm:ss', { locale: zhCN })

const formatListTime = (iso?: string) => {
  if (!iso) return '-'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '-'
  const diffMs = Date.now() - date.getTime()
  const dayMs = 24 * 60 * 60 * 1000
  if (diffMs >= 0 && diffMs < dayMs) {
    return date.toLocaleTimeString('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  }
  return date.toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

const getAgentName = (agentId: string) => {
  const agent = agents.value.find((a) => a.id === agentId)
  return agent ? agent.display_name : agentId
}

const copyText = async (text: string, label = '内容') => {
  if (!text) {
    showToast('内容为空', 'warning')
    return
  }
  const ok = await copyToClipboard(text)
  if (ok) {
    showToast(`${label}已复制`, 'success')
  } else {
    showToast('复制失败，请手动复制', 'error')
  }
}

const stepViewModes = ref<Record<string, 'json' | 'render'>>({})

const toggleStepViewMode = (key: string, mode: 'json' | 'render') => {
  stepViewModes.value[key] = mode
}

const getStepViewMode = (key: string, defaultMode: 'json' | 'render' = 'json') => {
  return stepViewModes.value[key] || defaultMode
}

const escapeHtml = (unsafe: unknown): string => {
  return String(unsafe ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;')
}

const parsePayloadObject = (value: unknown): { isObject: boolean; obj: any; textContent: string | null; hasMarkdown: boolean } => {
  if (value == null) return { isObject: false, obj: null, textContent: null, hasMarkdown: false }
  let target = value
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
      try {
        target = JSON.parse(trimmed)
      } catch {
        // keep as string
      }
    }
  }

  if (typeof target === 'object' && target !== null) {
    const candidate = (target as any).content || (target as any).thought || (target as any).answer || (target as any).summary || (target as any).response || (target as any).query
    const textContent = typeof candidate === 'string' && candidate.length > 20 ? candidate : null
    const hasMarkdown = !!textContent && (textContent.includes('\n') || textContent.includes('#') || textContent.includes('*') || textContent.includes('`'))
    return { isObject: true, obj: target, textContent, hasMarkdown }
  }

  const text = String(target)
  const hasMarkdown = text.length > 20 && (text.includes('\n') || text.includes('#') || text.includes('*'))
  return { isObject: false, obj: target, textContent: hasMarkdown ? text : null, hasMarkdown }
}

const formatStepPayload = (value: unknown) => {
  if (value == null) return ''
  let obj = value
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
      try {
        obj = JSON.parse(trimmed)
      } catch {
        return value
      }
    } else {
      return value
    }
  }
  try {
    return JSON.stringify(obj, null, 2)
  } catch {
    return String(value)
  }
}

const highlightJsonHtml = (val: unknown): string => {
  if (val == null) return '<span class="text-slate-400">null</span>'
  let obj = val
  if (typeof val === 'string') {
    const trimmed = val.trim()
    if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
      try {
        obj = JSON.parse(trimmed)
      } catch {
        return escapeHtml(val)
      }
    } else {
      return escapeHtml(val)
    }
  }

  const jsonStr = JSON.stringify(obj, null, 2)
  const escaped = escapeHtml(jsonStr)
  return escaped.replace(
    /("(\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+\-]?\d+)?)/g,
    (match) => {
      let cls = 'text-amber-300' // number
      if (/^&quot;/.test(match) || /^"/.test(match)) {
        if (/:$/.test(match) || /&quot;:$/.test(match)) {
          cls = 'text-cyan-300 font-semibold' // key
        } else {
          cls = 'text-emerald-300' // string
        }
      } else if (/true|false/.test(match)) {
        cls = 'text-violet-300 font-semibold' // boolean
      } else if (/null/.test(match)) {
        cls = 'text-slate-500 italic' // null
      }
      return `<span class="${cls}">${match}</span>`
    },
  )
}

const renderPayloadMarkdown = (text: string) => {
  try {
    return renderMarkdown(text)
  } catch {
    return escapeHtml(text)
  }
}

/** 详情面板里 payload 的解析结果缓存。
 *
 * 每个 step 在模板中要多次用到解析结果（判空、hasMarkdown、两种渲染），而 Vue 模板里的
 * 函数调用**每次重渲染都会重新执行**：原先同一字段在一次渲染里被 parsePayloadObject
 * 解析 3~4 次，再各自套一次 JSON 高亮 / Markdown 渲染——一个 100+ 步、payload 几十 KB 的
 * 链路，切换页签、hover、resize 都会引发全量重算，卡顿明显。
 *
 * 这里按「原始值」缓存整份视图结果：字符串 payload 是不可变的，用 Map（限容防长会话吃内存）；
 * 对象 payload 走 WeakMap，元素被回收时缓存自动释放。
 */
type PayloadView = {
  isObject: boolean
  textContent: string | null
  hasMarkdown: boolean
  jsonHtml: string
  markdownHtml: string
}

const payloadObjectCache = new WeakMap<object, PayloadView>()
const payloadTextCache = new Map<string, PayloadView>()
const PAYLOAD_TEXT_CACHE_MAX = 500

const payloadView = (value: unknown): PayloadView => {
  const isObject = value !== null && typeof value === 'object'
  if (isObject) {
    const hit = payloadObjectCache.get(value as object)
    if (hit) return hit
  } else if (typeof value === 'string') {
    const hit = payloadTextCache.get(value)
    if (hit) return hit
  }

  const parsed = parsePayloadObject(value)
  const view: PayloadView = {
    isObject: parsed.isObject,
    textContent: parsed.textContent,
    hasMarkdown: parsed.hasMarkdown,
    jsonHtml: highlightJsonHtml(value),
    markdownHtml: parsed.textContent ? renderPayloadMarkdown(parsed.textContent) : '',
  }

  if (isObject) {
    payloadObjectCache.set(value as object, view)
  } else if (typeof value === 'string') {
    if (payloadTextCache.size >= PAYLOAD_TEXT_CACHE_MAX) payloadTextCache.clear()
    payloadTextCache.set(value, view)
  }
  return view
}

const getSubagentMeta = (step: { meta_info?: Record<string, unknown> | null }) =>
  normalizeSubagentTraceMeta(step.meta_info?.subagent)

const formatStepTime = (iso?: string) => {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
}

/**
 * 拉取某会话的一页轮次。
 *
 * 后端按 `id desc` 排序，因此 `page=1` 是**最近**的一页；要更早的轮次得继续翻页。
 * 详情首屏与「加载更早的轮次」、导出全量共用这一个入口，保证三处的
 * `page_size` / `user_key` 口径不会各写一份（曾经只有导出翻页，详情写死 page 1，
 * 于是同一个会话「导出拿得到 107 轮、查看只给 100 轮」）。
 */
const fetchConversationTurnsPage = async (conversationId: string, page: number) => {
  const res = await historyApi.value({
    conversation_id: conversationId,
    user_key: isUserSessionView.value ? activeUser.value?.user_key || undefined : undefined,
    page,
    page_size: CHAT_TURNS_PAGE_SIZE,
  })
  const data = res.data.data
  return {
    items: (data.items || []) as AgentExecutionHistory[],
    /** 后端未返回 total 时为 null，由调用方按本页条数兜底 */
    total: data.total == null ? null : Number(data.total),
  }
}

const fetchAllTurnsForExport = async (log: AgentExecutionHistory) => {
  const conversationId = log.conversation_id?.trim()
  if (!conversationId) {
    return [log]
  }
  let batchPage = 1
  const collected: AgentExecutionHistory[] = []
  do {
    const { items: batch, total } = await fetchConversationTurnsPage(conversationId, batchPage)
    const batchTotal = total ?? collected.length + batch.length
    collected.push(...batch)
    if (collected.length >= batchTotal || batch.length < CHAT_TURNS_PAGE_SIZE) break
    batchPage += 1
  } while (batchPage <= 50)

  collected.sort(
    (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
  )
  return collected.length ? collected : [log]
}

const fetchTracesForTurns = async (turns: AgentExecutionHistory[]) => {
  const tracesByTraceId: Record<string, ChatTraceDetail | undefined> = {}
  await Promise.all(
    turns.map(async (turn) => {
      if (!turn.trace_id) return
      try {
        const res = await traceApi.value(turn.trace_id)
        tracesByTraceId[turn.trace_id] = res.data.data as ChatTraceDetail
      } catch (e) {
        console.error('Failed to fetch trace for export', turn.trace_id, e)
        tracesByTraceId[turn.trace_id] = { trace_id: turn.trace_id, steps: [] }
      }
    }),
  )
  return tracesByTraceId
}

const exportSession = async (log: AgentExecutionHistory) => {
  if (!canExportLogs.value) {
    showToast('无导出权限', 'warning')
    return
  }
  if (exporting.value) return
  exporting.value = true
  try {
    const turns = await fetchAllTurnsForExport(log)
    const tracesByTraceId = await fetchTracesForTurns(turns)
    const agentLabel = getAgentName(log.agent_id)
    const markdown = buildChatSessionMarkdown(turns, tracesByTraceId, {
      agentLabel,
      username: logUserLabel(log),
      conversationId: log.conversation_id,
      exportedAt: new Date(),
    })
    const filename = buildSessionExportFilename(turns, log.conversation_id)
    downloadMarkdownFile(filename, markdown)
    showToast(
      log.conversation_id
        ? `已导出会话（${turns.length} 轮）`
        : '已导出当前轮次',
      'success',
    )
  } catch (e) {
    console.error('Export session failed', e)
    showToast('导出失败', 'error')
  } finally {
    exporting.value = false
  }
}

/**
 * 为日志轮次附加从 process_timeline 快照重建的提问卡，并按后续轮的「用户回答」回执回填状态。
 *
 * 主动提问轮的 summary 为空（模型只提了问题、没有正文），若不重建，聊天日志
 * 只会显示「(无响应内容)」，看不到 AI 究竟问了什么、用户选了什么。
 */
const setConversationTurns = (turns: ConversationTurn[]) => {
  for (const turn of turns) {
    const states = userQuestionStatesFromTimeline(turn.process_timeline)
    if (states.length > 0) {
      turn.userQuestion = states[0]
    } else {
      // 修复前落库的轮次没有卡片快照，退化为回放问题文本
      const legacyText = userQuestionTextFromTimeline(turn.process_timeline)
      if (legacyText) turn.userQuestionText = legacyText
    }
  }
  const receipts = turns
    .map((turn) => parseUserQuestionReceipt(turn.query))
    .filter((receipt): receipt is UserQuestionReceipt => receipt !== null)
  applyUserQuestionReceipts(turns, receipts)
  conversationTurns.value = turns
}

const loadConversationTurns = async (log: AgentExecutionHistory | null) => {
  const reqVer = ++turnsRequestVersion
  loadingOlderTurns.value = false
  if (!log) {
    turnsTotal.value = 0
    conversationTurns.value = []
    selectedTraceId.value = null
    traceDetail.value = null
    return
  }

  // 单调用模式或无 conversation_id，直接作为单轮展示
  if (viewMode.value === 'turn' || !log.conversation_id?.trim()) {
    // 单轮展示必须把总数归零：留着上一会话的 total 会让轮次编号偏移出「第 107 轮」。
    turnsTotal.value = 0
    setConversationTurns([log])
    selectedTraceId.value = log.trace_id
    void loadTrace(log.trace_id)
    return
  }

  turnsLoading.value = true
  try {
    // 首屏只取最近 CHAT_TURNS_PAGE_SIZE 轮：会话动辄上百轮，一次拉全会让详情
    // 首屏变慢（每轮都带 process_timeline）。更早的轮次由 loadOlderTurns 按需补拉。
    const { items, total } = await fetchConversationTurnsPage(
      log.conversation_id.trim(),
      1,
    )
    if (reqVer !== turnsRequestVersion) return
    turnsTotal.value = total ?? items.length
    if (items.length > 0) {
      items.sort(
        (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
      )
      setConversationTurns(items)
      // 默认聚焦最新的一轮
      const last = items[items.length - 1]
      if (last) {
        selectedTraceId.value = last.trace_id
        void loadTrace(last.trace_id)
      } else {
        selectedTraceId.value = log.trace_id
        void loadTrace(log.trace_id)
      }
    } else {
      // 后端说没有轮次（或只剩这一行）：同样归零 total，避免编号偏移沿用上一会话
      turnsTotal.value = 0
      setConversationTurns([log])
      selectedTraceId.value = log.trace_id
      void loadTrace(log.trace_id)
    }
  } catch (e) {
    if (reqVer !== turnsRequestVersion) return
    console.error('Failed to load conversation turns', e)
    // 退化成单轮展示：总数必须归零，否则残留的上一会话 total 会让这一轮显示成「第 107 轮」
    turnsTotal.value = 0
    setConversationTurns([log])
    selectedTraceId.value = log.trace_id
    void loadTrace(log.trace_id)
  } finally {
    if (reqVer === turnsRequestVersion) {
      turnsLoading.value = false
    }
  }
}

/**
 * 补拉更早的轮次（首屏只载入最近 100 轮，超出部分由此补齐）。
 *
 * 后端按 `id desc` 分页，首屏拿的是 page 1，因此从 `已载入条数 / 页大小 + 1` 接着翻。
 * 期间会话若继续追加轮次，分页窗口会整体下移、与已载入部分重叠——按 id/trace_id
 * 去重即可，重复拉到的行直接丢掉。
 */
const loadOlderTurns = async () => {
  const conversationId = selectedLog.value?.conversation_id?.trim()
  if (!conversationId || !hasOlderTurns.value) return
  if (loadingOlderTurns.value || turnsLoading.value) return
  const reqVer = turnsRequestVersion
  loadingOlderTurns.value = true
  try {
    const total = turnsTotal.value
    const merged = [...conversationTurns.value]
    const seen = new Set(merged.map((turn) => String(turn.id ?? turn.trace_id ?? '')))
    let page = Math.floor(merged.length / CHAT_TURNS_PAGE_SIZE) + 1
    const lastPage = Math.ceil(total / CHAT_TURNS_PAGE_SIZE)
    // 单次点击最多补 MAX_OLDER_PAGES_PER_CLICK 页，剩余缺口留给下一次点击
    const pageLimit = Math.min(lastPage, page + MAX_OLDER_PAGES_PER_CLICK - 1)
    while (merged.length < total && page <= pageLimit) {
      const { items } = await fetchConversationTurnsPage(conversationId, page)
      // 拉取途中切换了会话：丢弃这批结果，且不要把新会话的 loading 关掉
      if (reqVer !== turnsRequestVersion) return
      if (!items.length) break
      for (const item of items) {
        const key = String(item.id ?? item.trace_id ?? '')
        if (seen.has(key)) continue
        seen.add(key)
        merged.push(item as ConversationTurn)
      }
      page += 1
    }
    merged.sort(
      (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
    )
    setConversationTurns(merged)
  } catch (e) {
    console.error('Failed to load older conversation turns', e)
    showToast('加载更早的轮次失败', 'error')
  } finally {
    if (reqVer === turnsRequestVersion) {
      loadingOlderTurns.value = false
    }
  }
}

const scrollToTurn = (turn: AgentExecutionHistory, idx: number) => {
  if (turn.trace_id && selectedTraceId.value !== turn.trace_id) {
    selectedTraceId.value = turn.trace_id
    void loadTrace(turn.trace_id)
  }
  const el = document.getElementById(`chat-log-turn-${idx}`)
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
}

const viewTurnTrace = (turn: AgentExecutionHistory) => {
  selectedTraceId.value = turn.trace_id
  activeDetailTab.value = 'trace'
  void loadTrace(turn.trace_id)
}

const switchTraceTurn = (turn: AgentExecutionHistory) => {
  if (selectedTraceId.value === turn.trace_id) return
  selectedTraceId.value = turn.trace_id
  void loadTrace(turn.trace_id)
}

/**
 * 轮次总览（桌面弹层 / 移动端底部抽屉）。
 *
 * 轮次条本质是一条横滑带：会话到几十轮时，要找的那一轮被推出可视区，
 * 只能横向拖着逐个读耗时猜是哪一轮。轮次超过阈值后在第一轮前面露出一个入口，
 * 点开一次看全：状态、耗时、时间、提问摘要与作答智能体，并支持搜索 + 状态筛选。
 *
 * 桌面端锚定在入口按钮下方（Teleport + fixed，避免被详情区 overflow 裁掉），
 * 移动端（< 768px）改为底部抽屉——窄屏没有横向空间放 720px 的浮层。
 */
const ROUND_PICKER_THRESHOLD = 8
const roundPickerOpen = ref(false)
const roundPickerQuery = ref('')
const roundPickerFilter = ref<'all' | 'error' | 'cancelled'>('all')
const roundPickerCursor = ref(0)
const roundPickerAnchor = ref<HTMLElement | null>(null)
const roundPickerGrid = ref<HTMLElement | null>(null)
const roundPickerPos = ref({ left: 8, top: 0 })

/** 卡片只要 HH:mm:ss；完整时间在轮次分隔带与详情头里已经有。 */
const formatTurnClock = (value?: string | null) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

/** 未经过滤的全量轮次，附带卡片要展示的派生字段（只算一次，模板里不再重复解析）。 */
const roundPickerAll = computed(() =>
  conversationTurns.value.map((turn, index) => {
    const meta = getChatLogStatusMeta(turn.status)
    return {
      turn,
      index,
      /** 真实轮次号：会话只载入最近 N 轮时不能直接用数组下标 */
      number: turnNumberLabel(index),
      meta,
      preview: parseChatLogQuery(turn.query).displayText,
      clock: formatTurnClock(turn.created_at),
      duration: turn.execution_time_ms ? formatDurationMs(turn.execution_time_ms) : '',
      agent: turn.agent_display_name || getAgentName(turn.agent_id),
    }
  }),
)

const roundPickerItems = computed(() => {
  const keyword = roundPickerQuery.value.trim().toLowerCase()
  return roundPickerAll.value.filter((item) => {
    if (roundPickerFilter.value === 'error' && item.meta.tone !== 'error') return false
    if (roundPickerFilter.value === 'cancelled' && item.meta.tone !== 'cancelled') return false
    if (!keyword) return true
    return (
      item.preview.toLowerCase().includes(keyword) ||
      String(item.number) === keyword ||
      `第${item.number}轮`.includes(keyword)
    )
  })
})

const roundPickerErrorCount = computed(
  () => roundPickerAll.value.filter((item) => item.meta.tone === 'error').length,
)
const roundPickerCancelledCount = computed(
  () => roundPickerAll.value.filter((item) => item.meta.tone === 'cancelled').length,
)
const roundPickerFilterOptions = computed(() => [
  { value: 'all' as const, label: '全部', count: conversationTurns.value.length },
  { value: 'error' as const, label: '异常', count: roundPickerErrorCount.value },
  { value: 'cancelled' as const, label: '已取消', count: roundPickerCancelledCount.value },
])

/** 当前正在看的那一轮（未手动选中时为最后一轮，与 activeTurnIndex 保持一致）。 */
const roundPickerActiveIndex = computed(() =>
  activeTurnIndex.value >= 0 ? activeTurnIndex.value : conversationTurns.value.length - 1,
)

const setRoundPickerFilter = (value: 'all' | 'error' | 'cancelled') => {
  roundPickerFilter.value = value
}

const syncRoundPickerPosition = () => {
  const anchor = roundPickerAnchor.value
  if (!anchor) return
  const rect = anchor.getBoundingClientRect()
  // 弹层固定 720px，靠近右侧时左移，避免溢出视口
  const width = Math.min(720, window.innerWidth - 16)
  // 下方放不下就翻到锚点上方（详情区贴底时按钮常在屏幕下半）
  const estimatedHeight = Math.min(window.innerHeight * 0.7, 460)
  const below = rect.bottom + 6
  const top = below + estimatedHeight > window.innerHeight - 8 ? Math.max(8, rect.top - estimatedHeight - 6) : below
  roundPickerPos.value = {
    left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)),
    top: Math.round(top),
  }
}

/** 位置通过 CSS 变量传给 Tailwind 的任意值类（md:left-[var(--round-pop-left)]）。 */
const roundPickerStyle = computed(
  () =>
    ({
      '--round-pop-left': `${roundPickerPos.value.left}px`,
      '--round-pop-top': `${roundPickerPos.value.top}px`,
    }) as Record<string, string>,
)

const scrollRoundPickerToActive = () => {
  void nextTick(() => {
    const host = roundPickerGrid.value
    if (!host) return
    const el = host.querySelector<HTMLElement>('[data-round-active="true"]')
    if (!el) return
    host.scrollTop = Math.max(0, el.offsetTop - 8)
  })
}

const openRoundPicker = () => {
  roundPickerQuery.value = ''
  roundPickerFilter.value = 'all'
  roundPickerCursor.value = Math.max(
    0,
    roundPickerItems.value.findIndex((item) => item.index === roundPickerActiveIndex.value),
  )
  syncRoundPickerPosition()
  roundPickerOpen.value = true
  scrollRoundPickerToActive()
}

const closeRoundPicker = () => {
  roundPickerOpen.value = false
}

const toggleRoundPicker = () => {
  if (roundPickerOpen.value) closeRoundPicker()
  else openRoundPicker()
}

const pickRoundTurn = (item: { turn: ConversationTurn; index: number }) => {
  closeRoundPicker()
  // 轨迹 Tab 下选中即切轮次；对话 Tab 下滚动定位到该轮
  if (activeDetailTab.value === 'trace') switchTraceTurn(item.turn)
  else scrollToTurn(item.turn, item.index)
}

const moveRoundPickerCursor = (delta: number) => {
  const items = roundPickerItems.value
  if (!items.length) return
  roundPickerCursor.value = Math.min(items.length - 1, Math.max(0, roundPickerCursor.value + delta))
  void nextTick(() => {
    const host = roundPickerGrid.value
    const el = host?.querySelector<HTMLElement>('[data-round-cursor="true"]')
    if (host && el) {
      host.scrollTop = Math.max(0, el.offsetTop - host.clientHeight / 2 + el.offsetHeight / 2)
    }
  })
}

const jumpToFirstErrorTurn = () => {
  const items = roundPickerItems.value
  const currentIndex = roundPickerActiveIndex.value
  const target =
    items.find((item) => item.meta.tone === 'error' && item.index > currentIndex) ||
    items.find((item) => item.meta.tone === 'error')
  if (!target) {
    showToast('本会话没有异常轮次', 'info')
    return
  }
  pickRoundTurn(target)
}

const handleRoundPickerKeydown = (event: KeyboardEvent) => {
  if (!roundPickerOpen.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    closeRoundPicker()
    roundPickerAnchor.value?.focus()
    return
  }
  // 在搜索框里打字时，左右键留给文本光标；上下键与 Enter 仍可用来选轮次
  const typingInSearch = document.activeElement instanceof HTMLInputElement
  if (typingInSearch && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) return
  // 网格换行选择：桌面 3 列、移动端 2 列
  const columns = window.innerWidth >= 768 ? 3 : 2
  if (event.key === 'ArrowRight') {
    event.preventDefault()
    moveRoundPickerCursor(1)
  } else if (event.key === 'ArrowLeft') {
    event.preventDefault()
    moveRoundPickerCursor(-1)
  } else if (event.key === 'ArrowDown') {
    event.preventDefault()
    moveRoundPickerCursor(columns)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    moveRoundPickerCursor(-columns)
  } else if (event.key === 'Enter') {
    const item = roundPickerItems.value[roundPickerCursor.value]
    if (item) {
      event.preventDefault()
      pickRoundTurn(item)
    }
  }
}

// 搜索/筛选变化后把光标落到当前轮（不在结果里就回到第一条）
watch([roundPickerQuery, roundPickerFilter], () => {
  roundPickerCursor.value = Math.max(
    0,
    roundPickerItems.value.findIndex((item) => item.index === roundPickerActiveIndex.value),
  )
})

watch(selectedLog, (log) => {
  replyViewMode.value = 'render'
  expandedAutoRuleTurns.value = {}
  expandedTraceSteps.value = {}
  isDetailHeaderAutoCollapsed.value = false
  detailHeaderAutoThreshold = DETAIL_HEADER_AUTO_COLLAPSE_TOP
  lockDetailHeaderScrollBriefly()
  if (conversationScrollRef.value) conversationScrollRef.value.scrollTop = 0
  if (traceScrollRef.value) traceScrollRef.value.scrollTop = 0
  closeExportMenu()
  closeRoundPicker()
  void loadConversationTurns(log)
  contextCompactions.value = []
  contextLoadedFor.value = ''
  contextError.value = false
  if (activeDetailTab.value === 'context') {
    void loadContextCompactions(log?.conversation_id || undefined)
  }
})

watch(activeDetailTab, (tab) => {
  // 切换 Tab 时根据目标滚动容器位置校准自动收起态，避免从长对话切到顶部的轨迹/上下文 Tab 时仍挂着自动折叠
  if (!isDetailHeaderPinnedCollapsed.value) {
    void nextTick(() => {
      const top = getActiveDetailScrollEl()?.scrollTop ?? 0
      if (top <= DETAIL_HEADER_AUTO_EXPAND_TOP) {
        isDetailHeaderAutoCollapsed.value = false
        detailHeaderAutoThreshold = DETAIL_HEADER_AUTO_COLLAPSE_TOP
      }
    })
  }
  if (tab === 'context') {
    void loadContextCompactions(selectedLog.value?.conversation_id || undefined)
  }
})

watch(isDetailHeaderCollapsed, () => {
  if (roundPickerOpen.value) {
    void nextTick(syncRoundPickerPosition)
  }
})

watch([page, pageSize], () => {
  fetchLogs()
})

onMounted(() => {
  fetchAgents()
  fetchLogs()
  window.addEventListener('keydown', handleRoundPickerKeydown)
  window.addEventListener('keydown', handleExportMenuKeydown, true)
  document.addEventListener('pointerdown', handleExportMenuOutsidePointerDown, true)
  window.addEventListener('resize', closeRoundPicker)
  window.addEventListener('resize', closeExportMenu)
  window.addEventListener('resize', syncListWidthOnViewportResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleRoundPickerKeydown)
  window.removeEventListener('keydown', handleExportMenuKeydown, true)
  document.removeEventListener('pointerdown', handleExportMenuOutsidePointerDown, true)
  window.removeEventListener('resize', closeRoundPicker)
  window.removeEventListener('resize', closeExportMenu)
  window.removeEventListener('resize', syncListWidthOnViewportResize)
  stopListResize()
  cleanupPrintClass?.()
})
</script>

<template>
  <!-- 高度用 h-full 而不是 calc(100vh-7.5rem)：<main> 自身没有内边距，硬编码 7.5rem
       会少算 Dashboard 头部的高度，整块内容因此贴不到底、下方露出一条空白。 -->
  <div class="chat-logs-root flex flex-col h-full md:min-h-[560px] max-w-[1640px] mx-auto gap-2 md:gap-2.5">
    <!-- 单行融合工具条：桌面端合并双层页面头 + 搜索卡；移动端精简为 2 行，进入详情页后隐藏 -->
    <section
      class="chat-log-no-print relative z-[25] shrink-0 bg-white rounded-xl border border-gray-200/80 shadow-2xs"
      :class="mobileDetailOpen ? 'hidden md:block' : 'block'"
    >
      <div class="px-2.5 py-2 md:px-3 flex flex-wrap items-center gap-2 md:gap-2.5">
        <div class="hidden md:flex items-center gap-2 pr-2.5 border-r border-gray-200/80 shrink-0">
          <div class="w-7 h-7 rounded-lg bg-primary/10 text-primary flex items-center justify-center shrink-0">
            <ChatBubbleLeftRightIcon class="w-4 h-4" />
          </div>
          <h1 class="text-sm font-bold text-slate-900 tracking-tight">聊天日志</h1>
          <span class="px-2 py-0.5 rounded-full bg-slate-100 text-slate-500 text-[11px] font-semibold font-mono tabular-nums">
            <template v-if="isUserListView">{{ total }} 用户</template>
            <template v-else>{{ total }} {{ viewMode === 'conversation' || isUserSessionView ? '会话' : '条' }}</template>
          </span>
        </div>

        <!-- 搜索框 -->
        <div class="relative flex-1 min-w-0 md:min-w-[200px] md:max-w-[440px] order-1">
          <MagnifyingGlassIcon class="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-slate-400 pointer-events-none" />
          <input
            v-model="filters.keyword"
            type="text"
            data-search-no-clear
            :placeholder="isUserListView
              ? '搜索用户名或真实姓名，回车查询…'
              : '搜索问题、回复或智能体名称，回车查询…'"
            class="w-full h-8 pl-8 pr-7 text-xs border border-gray-200 rounded-lg bg-slate-50/80 text-slate-800 placeholder:text-slate-400 focus:bg-white focus:ring-2 focus:ring-primary/15 focus:border-primary outline-none transition-all"
            @keyup.enter="applyFilters"
          />
          <button
            v-if="filters.keyword"
            type="button"
            class="absolute right-2 top-1/2 -translate-y-1/2 w-4 h-4 rounded-full bg-slate-200/80 text-slate-500 hover:bg-slate-300 hover:text-slate-700 flex items-center justify-center"
            title="清空关键词"
            @click="clearKeyword"
          >
            <XMarkIcon class="w-3 h-3" />
          </button>
        </div>

        <!-- 快捷状态筛选（直接走后端 status 过滤，含已取消；移动端占满第 2 行 4 格均分） -->
        <div
          class="grid grid-cols-4 md:inline-flex items-center p-0.5 rounded-lg bg-slate-100 border border-slate-200/70 w-full md:w-auto shrink-0 order-3 md:order-2"
          role="group"
          aria-label="状态快捷筛选"
        >
          <button
            v-for="opt in quickStatusOptions"
            :key="opt.value || 'all'"
            type="button"
            class="px-2 md:px-2.5 py-1 rounded-md text-xs font-medium inline-flex items-center justify-center gap-1 md:gap-1.5 transition-all whitespace-nowrap"
            :class="filters.status === opt.value
              ? 'bg-white text-slate-900 font-semibold shadow-2xs'
              : 'text-slate-500 hover:text-slate-800'"
            @click="applyQuickStatus(opt.value)"
          >
            <span v-if="opt.dotClass" class="w-1.5 h-1.5 rounded-full shrink-0" :class="opt.dotClass" />
            {{ opt.label }}
          </button>
        </div>

        <div class="flex items-center gap-1.5 shrink-0 order-2 md:order-3 md:ml-auto">
          <!-- 桌面端专属：排版样式选择弹层（移动端空间有限不展示） -->
          <ChatLogStylePopover v-model="readingPrefs" />
          <button
            type="button"
            class="relative h-8 w-8 md:w-auto md:px-2.5 inline-flex items-center justify-center gap-1.5 text-xs font-medium rounded-lg border transition-colors"
            :class="showFilters || hasAdvancedFilters
              ? 'border-primary/30 bg-primary/5 text-primary font-semibold'
              : 'border-gray-200 bg-white text-slate-600 hover:bg-slate-50'"
            title="筛选"
            @click="showFilters = !showFilters"
          >
            <FunnelIcon class="w-3.5 h-3.5" />
            <span class="hidden md:inline">筛选</span>
            <span
              v-if="hasAdvancedFilters"
              class="w-1.5 h-1.5 rounded-full bg-primary absolute top-1.5 right-1.5 md:static"
            />
          </button>
          <button
            type="button"
            class="h-8 w-8 inline-flex items-center justify-center rounded-lg border border-gray-200 bg-white text-slate-600 hover:bg-slate-50 hover:text-slate-900 transition-colors"
            title="刷新列表"
            @click="fetchLogs"
          >
            <ArrowPathIcon class="w-3.5 h-3.5" :class="{ 'animate-spin': loading }" />
          </button>
        </div>
      </div>

      <!-- 折叠式高级筛选面板 -->
      <div v-show="showFilters" class="px-2.5 md:px-3 pb-3 pt-2.5 border-t border-gray-100 bg-slate-50/40 rounded-b-xl">
        <div class="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-2.5 items-end">
          <div class="space-y-1" :class="isAdmin ? 'col-span-2 lg:col-span-1' : ''">
            <label class="text-[11px] font-semibold text-slate-500">智能体</label>
            <select
              v-model="filters.agent_id"
              class="w-full h-8 text-xs border border-gray-200 rounded-lg bg-white px-2 outline-none focus:ring-2 focus:ring-primary/15 focus:border-primary"
            >
              <option value="">全部智能体</option>
              <option v-for="a in agents" :key="a.id" :value="a.id">{{ a.display_name }}</option>
            </select>
          </div>
          <!-- 「按用户」视图不接收 username（找人在顶部关键词里搜），字段隐藏，避免填了不生效 -->
          <div v-if="isAdmin && viewMode !== 'user'" class="space-y-1">
            <label class="text-[11px] font-semibold text-slate-500">用户</label>
            <input
              v-model="filters.username"
              type="text"
              placeholder="输入用户名"
              class="w-full h-8 text-xs border border-gray-200 rounded-lg bg-white px-2.5 outline-none focus:ring-2 focus:ring-primary/15 focus:border-primary"
              @keyup.enter="applyFilters"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] font-semibold text-slate-500">状态</label>
            <select
              v-model="filters.status"
              class="w-full h-8 text-xs border border-gray-200 rounded-lg bg-white px-2 outline-none focus:ring-2 focus:ring-primary/15 focus:border-primary"
            >
              <option value="">全部状态</option>
              <option value="success">成功</option>
              <option value="error">异常</option>
              <option value="cancelled">已取消</option>
              <option value="awaiting_user">待回答</option>
              <option value="awaiting_permission">待审批</option>
            </select>
          </div>
          <div class="space-y-1">
            <label class="text-[11px] font-semibold text-slate-500">开始日期</label>
            <input
              v-model="filters.start_date"
              type="date"
              class="w-full h-8 text-xs border border-gray-200 rounded-lg bg-white px-2 outline-none focus:ring-2 focus:ring-primary/15 focus:border-primary"
            />
          </div>
          <div class="space-y-1">
            <label class="text-[11px] font-semibold text-slate-500">结束日期</label>
            <input
              v-model="filters.end_date"
              type="date"
              class="w-full h-8 text-xs border border-gray-200 rounded-lg bg-white px-2 outline-none focus:ring-2 focus:ring-primary/15 focus:border-primary"
            />
          </div>
          <div class="col-span-2 lg:col-span-1 flex items-center justify-end gap-1.5">
            <button
              v-if="hasActiveFilters"
              type="button"
              class="h-8 px-2.5 text-xs font-medium text-slate-500 hover:text-slate-800 rounded-lg border border-gray-200 bg-white hover:bg-slate-50"
              @click="resetFilters"
            >
              重置
            </button>
            <button
              type="button"
              class="h-8 px-3.5 bg-primary text-white text-xs font-semibold rounded-lg hover:bg-primary-dark transition-colors"
              @click="applyFilters(); showFilters = false"
            >
              应用筛选
            </button>
          </div>
        </div>
      </div>
    </section>

    <!-- 主分栏容器：移动端（< md）采用 Master-Detail 双态切屏，桌面端（md 及以上）保持左右双栏 -->
    <div
      ref="splitContainerRef"
      class="chat-logs-split flex-1 min-h-0 bg-white rounded-xl border border-gray-200/80 shadow-2xs overflow-hidden flex flex-col md:flex-row"
    >
      <!-- 左侧会话列表（支持桌面端折叠与拖拽调宽给宽表格/长回复留全宽；移动端在详情态隐藏） -->
      <aside
        v-show="!isListCollapsed"
        class="chat-logs-aside chat-log-no-print flex-1 md:flex-none shrink-0 bg-slate-50/50 flex-col min-h-0"
        :class="mobileDetailOpen ? 'hidden md:flex' : 'flex'"
        :style="{ '--chat-logs-list-width': `${listWidth}px` }"
      >
        <div
          class="py-2 border-b border-gray-100 flex items-center justify-between shrink-0 gap-1.5 bg-white"
          :class="isCompactListHeader ? 'px-2' : 'px-3'"
        >
          <div class="inline-flex shrink-0 p-0.5 rounded-lg bg-slate-100 border border-slate-200/60 text-[11px] font-medium">
            <button
              type="button"
              class="py-0.5 rounded-md whitespace-nowrap transition-all"
              :class="[
                isCompactListHeader ? 'px-2' : 'px-2.5',
                viewMode === 'conversation'
                  ? 'bg-white text-slate-900 shadow-2xs font-semibold'
                  : 'text-slate-500 hover:text-slate-800',
              ]"
              @click="changeViewMode('conversation')"
            >
              按会话
            </button>
            <button
              type="button"
              class="py-0.5 rounded-md whitespace-nowrap transition-all"
              :class="[
                isCompactListHeader ? 'px-2' : 'px-2.5',
                viewMode === 'turn'
                  ? 'bg-white text-slate-900 shadow-2xs font-semibold'
                  : 'text-slate-500 hover:text-slate-800',
              ]"
              @click="changeViewMode('turn')"
            >
              按调用
            </button>
            <!-- 「按用户」只给审计视图：普通用户的日志本就只有自己，按人分组没有信息量 -->
            <button
              v-if="isAdmin"
              type="button"
              class="py-0.5 rounded-md whitespace-nowrap transition-all"
              :class="[
                isCompactListHeader ? 'px-2' : 'px-2.5',
                viewMode === 'user'
                  ? 'bg-white text-slate-900 shadow-2xs font-semibold'
                  : 'text-slate-500 hover:text-slate-800',
              ]"
              title="按用户聚合：谁在用、用了多少、谁在报错"
              @click="changeViewMode('user')"
            >
              按用户
            </button>
          </div>
          <span
            class="font-mono text-[11px] text-slate-400 tabular-nums whitespace-nowrap shrink-0"
            :title="isUserListView
              ? `共 ${total} 个用户`
              : (isUserSessionView || viewMode === 'conversation' ? `共 ${total} 个会话` : `共 ${total} 条`)"
          >
            <template v-if="isCompactListHeader">{{ total }}</template>
            <template v-else-if="isUserListView">共 {{ total }} 个用户</template>
            <template v-else-if="isUserSessionView">共 {{ total }} 个会话</template>
            <template v-else>共 {{ total }} {{ viewMode === 'conversation' ? '个会话' : '条' }}</template>
          </span>
        </div>

        <!-- 「按用户」第一层：排序切换（默认最近活跃，与「最近谁在用」的审计习惯一致） -->
        <div
          v-if="isUserListView"
          class="shrink-0 px-2.5 py-1.5 border-b border-gray-100 bg-slate-50/70 flex items-center gap-1.5"
        >
          <span class="text-[10.5px] text-slate-400 shrink-0">排序</span>
          <!-- 不要给原生 select 设固定高度：macOS Chrome 的原生控件自带内边距与内在高度，
               h-6（24px）的内容盒装不下按 line-height 排版的文字，会上下各切掉一截。
               与同页 pageSize 下拉保持同一写法（无 height，靠 py 撑开）。 -->
          <select
            v-model="userSort"
            class="text-[10.5px] py-0.5 pl-1 pr-0.5 border border-gray-200 rounded-md bg-white text-slate-600 outline-none focus:ring-1 focus:ring-primary/30"
            title="用户列表排序"
            @change="applyUserSort"
          >
            <option value="recent">最近活跃</option>
            <option value="sessions">会话数</option>
            <option value="errors">异常数</option>
            <option value="name">姓名</option>
          </select>
          <span class="ml-auto text-[10.5px] text-slate-400 truncate">点用户查看其会话</span>
        </div>

        <!-- 「按用户」第二层：已进入某个用户，给一条能回到用户列表的面包屑 -->
        <div
          v-if="isUserSessionView && activeUser"
          class="shrink-0 px-2.5 py-1.5 border-b border-gray-100 bg-slate-50/70 flex items-center gap-1.5"
        >
          <button
            type="button"
            class="inline-flex items-center gap-0.5 h-6 pl-1 pr-1.5 rounded-md border border-gray-200 bg-white text-[11px] font-semibold text-slate-600 hover:border-primary/30 hover:text-primary transition-colors shrink-0"
            title="返回用户列表"
            @click="backToUserList"
          >
            <ChevronLeftIcon class="w-3 h-3" />
            用户列表
          </button>
          <span class="inline-flex items-center gap-1 min-w-0 text-[11.5px] font-semibold text-slate-800">
            <span class="truncate" :title="userLabel(activeUser)">{{ userLabel(activeUser) }}</span>
          </span>
          <!-- 这里不再放用户聚合快照的统计：下钻列表的会话数（total）会随筛选变化，
               两块数字并排只会互相打脸；实时口径统一由上方「共 N 个会话」给出。 -->
          <span class="ml-auto font-mono text-[10.5px] text-slate-400 whitespace-nowrap tabular-nums">
            共 {{ total }} 个会话
          </span>
        </div>

        <div class="flex-1 overflow-y-auto custom-scrollbar min-h-0 p-1.5 space-y-1">
          <!-- 「按用户」第一层：用户聚合卡（会话数 / 轮次数 / 异常数 / 最近活跃） -->
          <template v-if="isUserListView">
            <div v-if="loading && userSummaries.length === 0" class="py-16 text-center text-xs text-slate-400">
              加载中...
            </div>
            <div v-else-if="!loading && userSummaries.length === 0" class="py-16 px-6 text-center">
              <ChatBubbleLeftRightIcon class="w-9 h-9 text-slate-200 mx-auto mb-2.5" />
              <!-- total>0 说明是页码越界而不是真的没数据，文案要区分开，否则用户会以为筛选把数据清空了 -->
              <p class="text-xs font-semibold text-slate-500">
                {{ total > 0 ? '本页没有数据' : '暂无用户记录' }}
              </p>
              <p class="text-[11px] text-slate-400 mt-1">
                {{ total > 0 ? '页码可能已超出范围，回到第 1 页看看' : '试试切换状态或调整筛选条件' }}
              </p>
            </div>
            <div
              v-for="user in userSummaries"
              :key="user.user_key"
              role="button"
              tabindex="0"
              class="group relative w-full text-left px-3 py-2.5 rounded-lg border transition-all cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/30 bg-transparent border-transparent hover:bg-white hover:border-gray-200/70"
              :title="user.user_key ? `查看 ${userLabel(user)} 的会话` : '该用户缺少归属信息，无法展开'"
              @click="selectUser(user)"
              @keyup.enter="selectUser(user)"
            >
              <div class="flex items-start gap-2.5">
                <span
                  class="w-7 h-7 rounded-lg bg-primary/10 text-primary flex items-center justify-center text-[11px] font-bold shrink-0"
                >
                  {{ (user.real_name || user.username || '?').slice(0, 1).toUpperCase() }}
                </span>
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-1.5 min-w-0">
                    <span class="text-[12.5px] font-semibold text-slate-800 truncate">
                      {{ userLabel(user) }}
                    </span>
                    <span
                      v-if="user.role === 'admin'"
                      class="shrink-0 px-1.5 py-0 rounded border border-amber-200/80 bg-amber-50 text-amber-700 text-[9.5px] font-bold leading-[1.6]"
                    >
                      管理员
                    </span>
                  </div>
                  <div class="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-500 min-w-0">
                    <span class="font-semibold text-slate-700 tabular-nums">{{ user.session_count }}</span> 会话
                    <span class="text-slate-300">·</span>
                    <span class="font-semibold text-slate-700 tabular-nums">{{ user.turn_count }}</span> 轮
                    <template v-if="user.error_count">
                      <span class="text-slate-300">·</span>
                      <span class="font-semibold text-red-600 tabular-nums">{{ user.error_count }} 异常</span>
                    </template>
                  </div>
                  <div class="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-slate-400 min-w-0">
                    <span class="whitespace-nowrap">最近 {{ formatListTime(user.last_active_at || undefined) }}</span>
                  </div>
                </div>
                <ChevronRightIcon class="w-3.5 h-3.5 text-slate-300 group-hover:text-primary transition-colors shrink-0 mt-1" />
              </div>
            </div>
          </template>

          <template v-else>
          <div v-if="loading && logs.length === 0" class="py-16 text-center text-xs text-slate-400">
            加载中...
          </div>
          <div v-else-if="!loading && logs.length === 0" class="py-16 px-6 text-center">
            <ChatBubbleLeftRightIcon class="w-9 h-9 text-slate-200 mx-auto mb-2.5" />
            <p class="text-xs font-semibold text-slate-500">暂无聊天记录</p>
            <p class="text-[11px] text-slate-400 mt-1">试试切换状态或调整筛选条件</p>
          </div>
          <div
            v-for="log in logs"
            :key="log.id"
            role="button"
            tabindex="0"
            class="group relative w-full text-left px-3 py-2.5 rounded-lg border transition-all cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
            :class="selectedId === log.id
              ? 'bg-white border-primary/35 shadow-xs'
              : 'bg-transparent border-transparent hover:bg-white hover:border-gray-200/70'"
            @click="selectLog(log)"
            @keyup.enter="selectLog(log)"
          >
            <!-- 选中态左侧 3px 主色指示条 -->
            <span
              class="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-full transition-colors"
              :class="selectedId === log.id ? 'bg-primary' : 'bg-transparent'"
            />

            <div class="flex items-center justify-between gap-2 mb-1">
              <div class="flex items-center gap-1.5 min-w-0 text-[11px]">
                <!-- 已进入某个用户时不再重复用户名：面包屑已经写明是谁 -->
                <template v-if="isAdmin && !isUserSessionView">
                  <span class="font-semibold text-slate-700 truncate max-w-[120px]" :title="logUserLabel(log)">
                    {{ logUserLabel(log) }}
                  </span>
                  <span class="text-slate-300">·</span>
                </template>
                <span class="text-primary font-medium truncate">
                  {{ getAgentName(log.agent_id) }}
                </span>
              </div>
              <span class="text-[10.5px] font-mono text-slate-400 whitespace-nowrap shrink-0 tabular-nums">
                {{ formatListTime(log.created_at) }}
              </span>
            </div>

            <p
              class="text-[13px] leading-snug line-clamp-2 break-words"
              :class="selectedId === log.id ? 'text-slate-900 font-semibold' : 'text-slate-700'"
            >
              <span
                v-if="parseChatLogQuery(log.query).isAutomation"
                class="inline-flex items-center px-1.5 py-0 mr-1 rounded bg-sky-50 text-sky-700 border border-sky-200/80 text-[10px] font-semibold align-[1px]"
              >
                定时任务{{ parseChatLogQuery(log.query).taskId ? ` #${parseChatLogQuery(log.query).taskId}` : '' }}
              </span>
              {{ compactSingleLine(parseChatLogQuery(log.query).displayText, 76) }}
            </p>

            <div class="mt-1.5 flex items-center justify-between gap-1.5">
              <div class="flex items-center gap-2 min-w-0 text-[11px]">
                <span
                  class="inline-flex items-center gap-1 font-semibold"
                  :class="getChatLogStatusMeta(log.status).textClass"
                >
                  <span
                    class="w-1.5 h-1.5 rounded-full shrink-0"
                    :class="getChatLogStatusMeta(log.status).dotClass"
                  />
                  {{ getChatLogStatusMeta(log.status).label }}
                </span>
                <span
                  v-if="log.agent_version"
                  class="font-mono text-[10.5px] text-slate-400"
                >
                  {{ log.agent_version }}
                </span>
                <span
                  v-if="viewMode !== 'turn' && log.turn_count"
                  class="px-1.5 py-0.5 rounded text-[10px] font-semibold leading-none tabular-nums"
                  :class="selectedId === log.id ? 'bg-primary/10 text-primary' : 'bg-slate-200/70 text-slate-600'"
                >
                  {{ log.turn_count }} 轮
                </span>
                <span
                  v-else-if="log.execution_time_ms"
                  class="text-[10.5px] font-mono text-slate-400 tabular-nums"
                >
                  {{ formatDurationMs(log.execution_time_ms) }}
                </span>
              </div>
              <button
                v-if="canExportLogs"
                type="button"
                class="hidden md:inline-flex shrink-0 p-1 rounded-md text-slate-400 hover:text-primary hover:bg-primary/10 transition-all disabled:opacity-40"
                :class="selectedId === log.id ? 'opacity-100' : 'opacity-0 group-hover:opacity-100 focus:opacity-100'"
                :disabled="exporting"
                title="导出会话为 Markdown"
                @click.stop="exportSession(log)"
              >
                <ArrowDownTrayIcon class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
          </template>
        </div>

        <!-- 底部分页 -->
        <div
          class="shrink-0 py-2 border-t border-gray-100 bg-white flex items-center justify-between gap-1.5"
          :class="isCompactListFooter ? 'px-2' : 'px-2.5'"
        >
          <div class="flex items-center gap-1.5 min-w-0 shrink-0">
            <span
              v-if="!isCompactListFooter"
              class="text-[10.5px] text-slate-400 font-mono whitespace-nowrap tabular-nums"
            >
              {{ total === 0 ? '0' : `${(page - 1) * pageSize + 1}-${Math.min(page * pageSize, total)}` }} / {{ total }}
            </span>
            <!-- 会话量常达数百条，15 条/页要翻几十页。换页大小后必须回到第 1 页：watch 只负责
                 重新拉取，不会改页码，否则会停在一个很深的页码上，看起来像"跳过了数据"。 -->
            <select
              v-model.number="pageSize"
              class="text-[10.5px] py-0.5 pl-1 pr-0.5 border border-gray-200 rounded-md bg-white text-slate-500 hover:border-gray-300 focus:outline-none focus:ring-1 focus:ring-primary/30 shrink-0"
              :title="`每页显示条数（共 ${total} 条）`"
              @change="page = 1"
            >
              <option :value="15">15/页</option>
              <option :value="30">30/页</option>
              <option :value="50">50/页</option>
            </select>
          </div>
          <div class="flex items-center gap-1 shrink-0">
            <button
              type="button"
              class="p-1 border border-gray-200 rounded-md text-slate-600 hover:bg-slate-50 disabled:opacity-30 shrink-0"
              :disabled="page === 1 || loading"
              @click="page--"
            >
              <ChevronLeftIcon class="w-3.5 h-3.5" />
            </button>
            <input
              v-model="pageInput"
              type="text"
              inputmode="numeric"
              :title="`共 ${totalPages} 页，输入页码后回车跳转`"
              class="text-center text-[11px] font-semibold text-slate-700 px-1 py-0.5 border border-gray-200 rounded-md bg-white focus:outline-none focus:ring-1 focus:ring-primary/30 focus:border-primary/40 tabular-nums shrink-0"
              :class="isCompactListFooter ? 'w-8' : 'w-10'"
              @keyup.enter="applyPageInput"
              @blur="applyPageInput"
            />
            <span class="text-[10.5px] text-slate-400 tabular-nums whitespace-nowrap shrink-0">/ {{ totalPages }}</span>
            <button
              type="button"
              class="p-1 border border-gray-200 rounded-md text-slate-600 hover:bg-slate-50 disabled:opacity-30 shrink-0"
              :disabled="page * pageSize >= total || loading"
              @click="page++"
            >
              <ChevronRightIcon class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </aside>

      <!-- 桌面端左右分栏可拖拽分割线（视觉 1px、热区 8px，中点带柔和抓手，双击恢复默认宽度） -->
      <div
        v-show="!isListCollapsed"
        role="separator"
        aria-orientation="vertical"
        aria-label="左右拖动调整列表宽度"
        :aria-valuenow="listWidth"
        :aria-valuemin="MIN_LIST_WIDTH"
        :aria-valuemax="MAX_LIST_WIDTH"
        tabindex="0"
        title="左右拖动调整列表宽度，双击恢复默认"
        class="chat-log-no-print hidden md:block relative w-px shrink-0 bg-gray-200/80 select-none group/splitter focus:outline-none"
        @pointerdown="startListResize"
        @dblclick="resetListWidth"
        @keydown="handleListSplitterKeydown"
      >
        <div
          class="absolute inset-y-0 -left-[3px] -right-[4px] z-10 cursor-col-resize flex items-center justify-center"
        >
          <span
            class="h-full transition-all duration-150"
            :class="isResizingList
              ? 'w-[2px] bg-primary'
              : 'w-[2px] bg-transparent group-hover/splitter:bg-primary/50 group-focus-visible/splitter:bg-primary/60'"
          />
          <span
            class="pointer-events-none absolute w-[3px] h-7 rounded-full transition-colors duration-150"
            :class="isResizingList
              ? 'bg-primary'
              : 'bg-slate-300/75 group-hover/splitter:bg-primary'"
          />
        </div>
      </div>

      <!-- 右侧详情工作区（移动端在点击会话后全屏显示） -->
      <section
        class="chat-logs-detail flex-1 min-w-0 min-h-0 flex-col bg-white"
        :class="mobileDetailOpen ? 'flex' : 'hidden md:flex'"
      >
        <template v-if="selectedLog">
          <!-- 精炼双层头部：1. 移动端返回键 / 桌面折叠键 + 会话主题 + 状态 + 操作区；2. Tab 导航 + 轻量化元信息条 -->
          <!-- 桌面端折叠时由下方 38px 单行紧凑条替代，移动端保持原双层头不受影响 -->
          <div
            class="chat-log-no-print relative z-20 shrink-0 px-3 pt-2 md:px-5 md:pt-2.5 border-b border-gray-200/80 bg-white"
            :class="isDetailHeaderCollapsed ? 'md:hidden' : ''"
          >
            <div class="flex items-center justify-between gap-2 md:gap-3 pb-2">
              <div class="flex items-center gap-2 min-w-0 flex-1">
                <!-- 移动端返回会话列表按钮 -->
                <button
                  type="button"
                  class="md:hidden inline-flex items-center gap-0.5 h-7 pl-1.5 pr-2 rounded-lg border border-gray-200 bg-slate-50 text-xs font-semibold text-slate-700 hover:bg-slate-100 transition-colors shrink-0"
                  title="返回会话列表"
                  @click="backToMobileList"
                >
                  <ChevronLeftIcon class="w-3.5 h-3.5" />
                  <span>列表</span>
                </button>
                <button
                  type="button"
                  class="hidden md:inline-flex items-center justify-center w-7 h-7 rounded-lg border transition-colors shrink-0"
                  :class="isListCollapsed
                    ? 'border-primary/30 bg-primary/5 text-primary'
                    : 'border-gray-200 text-slate-500 hover:bg-slate-50 hover:text-slate-800'"
                  :title="isListCollapsed ? '展开左侧会话列表' : '折叠左侧会话列表，宽屏阅读'"
                  :aria-label="isListCollapsed ? '展开左侧会话列表' : '折叠左侧会话列表'"
                  @click="isListCollapsed = !isListCollapsed"
                >
                  <svg
                    class="w-4 h-4"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.75"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                  >
                    <rect x="3" y="4" width="18" height="16" rx="2.5" />
                    <path d="M9 4v16" />
                    <path v-if="isListCollapsed" d="M13.5 9.5L16 12l-2.5 2.5" />
                    <path v-else d="M15.5 9.5L13 12l2.5 2.5" />
                  </svg>
                </button>
                <span
                  v-if="selectedSessionParsedQuery.isAutomation"
                  class="shrink-0 inline-flex items-center px-1.5 py-0.5 rounded bg-sky-50 text-sky-700 border border-sky-200/80 text-[10.5px] font-semibold"
                  :title="`定时任务${selectedSessionParsedQuery.taskId ? ` #${selectedSessionParsedQuery.taskId}` : ''}`"
                >
                  <span class="hidden md:inline">定时任务</span>
                  <span v-if="selectedSessionParsedQuery.taskId" class="md:ml-0.5">#{{ selectedSessionParsedQuery.taskId }}</span>
                  <span v-else class="md:hidden">任务</span>
                </span>
                <h2
                  class="text-[13.5px] md:text-[14.5px] font-bold text-slate-900 truncate tracking-tight min-w-0"
                  :title="selectedSessionParsedQuery.displayText"
                >
                  {{ compactSingleLine(selectedSessionParsedQuery.displayText, 96) }}
                </h2>
                <span
                  class="hidden md:inline-flex shrink-0 items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-semibold border"
                  :class="selectedStatusMeta.pillClass"
                >
                  <span class="w-1.5 h-1.5 rounded-full" :class="selectedStatusMeta.dotClass" />
                  {{ selectedStatusMeta.label }}
                </span>
              </div>

              <div class="flex items-center gap-1.5 shrink-0">
                <button
                  v-if="activeTurn?.trace_id || selectedLog.trace_id"
                  type="button"
                  class="h-7 px-1.5 md:px-2 inline-flex items-center gap-1 md:gap-1.5 rounded-md bg-slate-50 border border-gray-200 text-[11px] font-mono text-slate-500 hover:text-primary hover:border-primary/30 hover:bg-primary/5 transition-colors"
                  :title="`点击复制完整 Trace ID：${activeTurn?.trace_id || selectedLog.trace_id}`"
                  @click="copyText((activeTurn?.trace_id || selectedLog.trace_id)!, 'Trace ID')"
                >
                  <span class="hidden md:inline font-sans text-[10.5px] text-slate-400">Trace</span>
                  <span class="md:hidden">{{ (activeTurn?.trace_id || selectedLog.trace_id)!.slice(0, 6) }}</span>
                  <span class="hidden md:inline">{{ (activeTurn?.trace_id || selectedLog.trace_id)!.slice(0, 8) }}</span>
                  <DocumentDuplicateIcon class="w-3 h-3 opacity-70" />
                </button>
                <div v-if="canExportLogs" ref="exportMenuRef" class="relative">
                  <button
                    type="button"
                    class="h-7 px-2 md:px-2.5 inline-flex items-center gap-1 text-xs font-semibold rounded-md border transition-colors disabled:opacity-40"
                    :class="exportMenuPlacement === 'full'
                      ? 'border-primary/30 bg-primary/5 text-primary'
                      : 'border-gray-200 bg-white text-slate-600 hover:text-primary hover:border-primary/30 hover:bg-primary/5'"
                    :disabled="exporting"
                    title="导出或打印当前会话"
                    aria-haspopup="menu"
                    :aria-expanded="exportMenuPlacement === 'full'"
                    @click.stop="toggleExportMenu('full')"
                  >
                    <ArrowDownTrayIcon class="w-3.5 h-3.5" />
                    <span class="hidden md:inline">{{ exporting ? '导出中…' : '导出' }}</span>
                    <ChevronDownIcon class="w-3 h-3 opacity-70 transition-transform" :class="exportMenuPlacement === 'full' ? 'rotate-180' : ''" />
                  </button>

                  <div
                    v-if="exportMenuPlacement === 'full'"
                    class="absolute top-[calc(100%+6px)] right-0 z-40 w-[236px] rounded-xl border border-gray-200 bg-white p-1.5 shadow-xl"
                    role="menu"
                    @click.stop
                  >
                    <button
                      type="button"
                      class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5 disabled:opacity-50"
                      role="menuitem"
                      :disabled="exporting"
                      @click="closeExportMenu(); exportSession(selectedLog)"
                    >
                      <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                        <ArrowDownTrayIcon class="w-4 h-4" />
                      </span>
                      <span class="min-w-0">
                        <span class="block text-xs font-semibold text-slate-800">导出 Markdown</span>
                        <span class="block text-[10.5px] text-slate-400 mt-0.5 leading-snug">下载完整多轮对话与执行链路（.md）</span>
                      </span>
                    </button>
                    <button
                      type="button"
                      class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5"
                      role="menuitem"
                      @click="printSession"
                    >
                      <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                        <PrinterIcon class="w-4 h-4" />
                      </span>
                      <span class="min-w-0">
                        <span class="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                          <span>打印</span>
                          <span class="hidden md:inline-flex px-1.5 py-0 rounded-full bg-primary/10 text-primary text-[9.5px] font-semibold">
                            {{ currentReadingStyle.name }}
                          </span>
                        </span>
                        <span class="block text-[10.5px] text-slate-400 mt-0.5 leading-snug">按当前排版样式调用打印机或另存 PDF</span>
                      </span>
                    </button>
                  </div>
                </div>
                <button
                  type="button"
                  class="hidden md:inline-flex items-center justify-center w-7 h-7 rounded-md border border-gray-200 bg-white text-slate-500 hover:text-primary hover:border-primary/30 hover:bg-primary/5 transition-colors shrink-0"
                  title="折叠详情头部（固定为单行紧凑条，节省阅读空间）"
                  aria-label="折叠详情头部"
                  :aria-expanded="true"
                  @click="collapseDetailHeaderPinned"
                >
                  <ChevronUpIcon class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            <!-- 第二行：Tab 与轻量元信息同行对齐（移动端右侧显示状态胶囊，元信息条不挤压折叠） -->
            <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
              <div class="flex items-center justify-between w-full md:w-auto gap-3">
                <div class="flex items-center gap-3.5 md:gap-5">
                  <button
                    type="button"
                    class="py-2 text-xs font-semibold border-b-2 transition-all flex items-center gap-1.5"
                    :class="activeDetailTab === 'conversation'
                      ? 'border-primary text-primary'
                      : 'border-transparent text-slate-500 hover:text-slate-900'"
                    @click="activeDetailTab = 'conversation'"
                  >
                    <ChatBubbleLeftRightIcon class="w-3.5 h-3.5" />
                    对话
                    <span
                      v-if="conversationTurns.length"
                      class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none tabular-nums"
                      :class="activeDetailTab === 'conversation' ? 'bg-primary/10 text-primary' : 'bg-slate-100 text-slate-500'"
                    >
                      {{ conversationTurns.length }}
                    </span>
                  </button>
                  <button
                    type="button"
                    class="py-2 text-xs font-semibold border-b-2 transition-all flex items-center gap-1.5"
                    :class="activeDetailTab === 'trace'
                      ? 'border-primary text-primary'
                      : 'border-transparent text-slate-500 hover:text-slate-900'"
                    @click="activeDetailTab = 'trace'"
                  >
                    <ClockIcon class="w-3.5 h-3.5" />
                    轨迹
                    <span
                      v-if="traceDetail?.steps?.length"
                      class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none tabular-nums"
                      :class="activeDetailTab === 'trace' ? 'bg-primary/10 text-primary' : 'bg-slate-100 text-slate-500'"
                    >
                      {{ traceDetail.steps.length }}
                    </span>
                  </button>
                  <button
                    type="button"
                    class="py-2 text-xs font-semibold border-b-2 transition-all flex items-center gap-1.5"
                    :class="activeDetailTab === 'context'
                      ? 'border-primary text-primary'
                      : 'border-transparent text-slate-500 hover:text-slate-900'"
                    @click="activeDetailTab = 'context'"
                  >
                    <ExclamationCircleIcon class="w-3.5 h-3.5" />
                    上下文
                    <span
                      v-if="contextCompactions.length"
                      class="px-1.5 py-0.5 rounded-full text-[10px] font-mono leading-none tabular-nums"
                      :class="activeDetailTab === 'context' ? 'bg-primary/10 text-primary' : 'bg-slate-100 text-slate-500'"
                    >
                      {{ contextCompactions.length }}
                    </span>
                  </button>
                </div>
                <span
                  class="md:hidden shrink-0 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10.5px] font-semibold border"
                  :class="selectedStatusMeta.pillClass"
                >
                  <span class="w-1.5 h-1.5 rounded-full" :class="selectedStatusMeta.dotClass" />
                  {{ selectedStatusMeta.label }}
                </span>
              </div>

              <!-- 轻量化元信息条 + 当前 Tab 刷新操作（所有子项 shrink-0，彻底修复窄屏压缩出空圆点） -->
              <div class="flex items-center gap-1.5 md:gap-2 pb-1.5 text-[11px] text-slate-500 overflow-x-auto no-scrollbar max-w-full">
                <span class="font-semibold text-primary whitespace-nowrap shrink-0">
                  {{ getAgentName(activeTurn?.agent_id || selectedLog.agent_id) }}
                </span>
                <template v-if="isAdmin">
                  <span class="text-slate-300 shrink-0">·</span>
                  <span class="font-medium text-slate-700 whitespace-nowrap shrink-0">
                    {{ logUserLabel(activeTurn || selectedLog) }}
                  </span>
                </template>
                <template v-if="(activeTurn?.agent_version || selectedLog.agent_version)?.trim()">
                  <span class="text-slate-300 shrink-0">·</span>
                  <span class="font-mono whitespace-nowrap shrink-0">{{ activeTurn?.agent_version || selectedLog.agent_version }}</span>
                </template>
                <template v-if="(activeTurn?.model_id || selectedLog.model_id)?.trim()">
                  <span class="text-slate-300 shrink-0">·</span>
                  <span
                    class="font-mono truncate max-w-[150px] shrink-0"
                    :title="activeTurn?.model_id || selectedLog.model_id"
                  >
                    {{ activeTurn?.model_id || selectedLog.model_id }}
                  </span>
                </template>
                <span class="text-slate-300 shrink-0">·</span>
                <span class="font-mono tabular-nums whitespace-nowrap shrink-0">
                  {{ formatDurationMs(activeTurn?.execution_time_ms ?? selectedLog.execution_time_ms) }}
                </span>
                <span class="text-slate-300 shrink-0">·</span>
                <span class="font-mono text-slate-400 tabular-nums whitespace-nowrap shrink-0">
                  {{ formatDate(activeTurn?.created_at || selectedLog.created_at) }}
                </span>
                <template v-if="activeDetailTab === 'trace' && (selectedTraceId || selectedLog.trace_id)">
                  <span class="text-slate-300 shrink-0">|</span>
                  <button
                    type="button"
                    class="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-primary transition-colors whitespace-nowrap shrink-0"
                    :disabled="traceLoading"
                    title="重新加载链路"
                    @click="loadTrace(selectedTraceId || selectedLog.trace_id)"
                  >
                    <ArrowPathIcon class="w-3 h-3" :class="{ 'animate-spin': traceLoading }" />
                    刷新链路
                  </button>
                </template>
                <template v-else-if="activeDetailTab === 'context'">
                  <span class="text-slate-300 shrink-0">|</span>
                  <button
                    type="button"
                    class="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-primary transition-colors whitespace-nowrap shrink-0"
                    :disabled="contextLoading"
                    title="重新加载上下文压缩记录"
                    @click="loadContextCompactions(selectedLog.conversation_id || undefined, true)"
                  >
                    <ArrowPathIcon class="w-3 h-3" :class="{ 'animate-spin': contextLoading }" />
                    刷新上下文
                  </button>
                </template>
              </div>
            </div>
          </div>

          <!-- 桌面端折叠态：38px 单行紧凑条（保留侧栏切换、Tab、标题、导出与展开；滚动正文也会自动切入） -->
          <div
            v-show="isDetailHeaderCollapsed"
            class="chat-log-no-print hidden md:flex relative z-20 shrink-0 h-[38px] px-4 border-b border-gray-200/80 bg-slate-50/60 items-center gap-2"
          >
            <button
              type="button"
              class="inline-flex items-center justify-center w-[26px] h-[26px] rounded-md border transition-colors shrink-0"
              :class="isListCollapsed
                ? 'border-primary/30 bg-primary/5 text-primary'
                : 'border-gray-200 bg-white text-slate-500 hover:bg-slate-50 hover:text-slate-800'"
              :title="isListCollapsed ? '展开左侧会话列表' : '折叠左侧会话列表，宽屏阅读'"
              :aria-label="isListCollapsed ? '展开左侧会话列表' : '折叠左侧会话列表'"
              @click="isListCollapsed = !isListCollapsed"
            >
              <svg
                class="w-3.5 h-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.75"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <rect x="3" y="4" width="18" height="16" rx="2.5" />
                <path d="M9 4v16" />
                <path v-if="isListCollapsed" d="M13.5 9.5L16 12l-2.5 2.5" />
                <path v-else d="M15.5 9.5L13 12l2.5 2.5" />
              </svg>
            </button>

            <div class="inline-flex items-center p-0.5 rounded-lg bg-slate-200/60 border border-slate-200/70 shrink-0">
              <button
                type="button"
                class="px-2 py-0.5 rounded-md text-[11px] font-semibold transition-all inline-flex items-center gap-1 whitespace-nowrap"
                :class="activeDetailTab === 'conversation'
                  ? 'bg-white text-primary shadow-2xs'
                  : 'text-slate-500 hover:text-slate-800'"
                @click="activeDetailTab = 'conversation'"
              >
                <span>对话</span>
                <span v-if="conversationTurns.length" class="font-mono text-[10px] opacity-80 tabular-nums">
                  {{ conversationTurns.length }}
                </span>
              </button>
              <button
                type="button"
                class="px-2 py-0.5 rounded-md text-[11px] font-semibold transition-all inline-flex items-center gap-1 whitespace-nowrap"
                :class="activeDetailTab === 'trace'
                  ? 'bg-white text-primary shadow-2xs'
                  : 'text-slate-500 hover:text-slate-800'"
                @click="activeDetailTab = 'trace'"
              >
                <span>轨迹</span>
                <span v-if="traceDetail?.steps?.length" class="font-mono text-[10px] opacity-80 tabular-nums">
                  {{ traceDetail.steps.length }}
                </span>
              </button>
              <button
                type="button"
                class="px-2 py-0.5 rounded-md text-[11px] font-semibold transition-all inline-flex items-center gap-1 whitespace-nowrap"
                :class="activeDetailTab === 'context'
                  ? 'bg-white text-primary shadow-2xs'
                  : 'text-slate-500 hover:text-slate-800'"
                @click="activeDetailTab = 'context'"
              >
                <span>上下文</span>
                <span v-if="contextCompactions.length" class="font-mono text-[10px] opacity-80 tabular-nums">
                  {{ contextCompactions.length }}
                </span>
              </button>
            </div>

            <span class="w-px h-3.5 bg-gray-200 shrink-0" aria-hidden="true" />

            <span
              class="w-1.5 h-1.5 rounded-full shrink-0"
              :class="selectedStatusMeta.dotClass"
              :title="selectedStatusMeta.label"
            />
            <span
              v-if="selectedSessionParsedQuery.isAutomation"
              class="shrink-0 inline-flex items-center px-1.5 py-0 rounded bg-sky-50 text-sky-700 border border-sky-200/80 text-[10px] font-semibold"
              :title="`定时任务${selectedSessionParsedQuery.taskId ? ` #${selectedSessionParsedQuery.taskId}` : ''}`"
            >
              {{ selectedSessionParsedQuery.taskId ? `#${selectedSessionParsedQuery.taskId}` : '任务' }}
            </span>
            <span
              class="text-xs font-bold text-slate-800 truncate min-w-0 flex-1"
              :title="selectedSessionParsedQuery.displayText"
            >
              {{ compactSingleLine(selectedSessionParsedQuery.displayText, 96) }}
            </span>

            <span class="hidden xl:inline-flex items-center gap-1.5 text-[11px] text-slate-400 shrink-0 max-w-[220px] truncate">
              <span class="font-medium text-primary/90 truncate">{{ getAgentName(activeTurn?.agent_id || selectedLog.agent_id) }}</span>
              <span class="text-slate-300">·</span>
              <span class="font-mono tabular-nums shrink-0">{{ formatDurationMs(activeTurn?.execution_time_ms ?? selectedLog.execution_time_ms) }}</span>
            </span>

            <div class="flex items-center gap-1.5 shrink-0">
              <button
                v-if="activeDetailTab === 'trace' && (selectedTraceId || selectedLog.trace_id)"
                type="button"
                class="w-[26px] h-[26px] inline-flex items-center justify-center rounded-md border border-gray-200 bg-white text-slate-500 hover:text-primary hover:border-primary/30 transition-colors"
                :disabled="traceLoading"
                title="重新加载链路"
                @click="loadTrace(selectedTraceId || selectedLog.trace_id)"
              >
                <ArrowPathIcon class="w-3 h-3" :class="{ 'animate-spin': traceLoading }" />
              </button>
              <button
                v-else-if="activeDetailTab === 'context'"
                type="button"
                class="w-[26px] h-[26px] inline-flex items-center justify-center rounded-md border border-gray-200 bg-white text-slate-500 hover:text-primary hover:border-primary/30 transition-colors"
                :disabled="contextLoading"
                title="重新加载上下文压缩记录"
                @click="loadContextCompactions(selectedLog.conversation_id || undefined, true)"
              >
                <ArrowPathIcon class="w-3 h-3" :class="{ 'animate-spin': contextLoading }" />
              </button>

              <div v-if="canExportLogs" ref="exportMenuCompactRef" class="relative">
                <button
                  type="button"
                  class="h-[26px] px-2 inline-flex items-center gap-1 text-[11px] font-semibold rounded-md border transition-colors disabled:opacity-40"
                  :class="exportMenuPlacement === 'compact'
                    ? 'border-primary/30 bg-primary/5 text-primary'
                    : 'border-gray-200 bg-white text-slate-600 hover:text-primary hover:border-primary/30 hover:bg-primary/5'"
                  :disabled="exporting"
                  title="导出或打印当前会话"
                  aria-haspopup="menu"
                  :aria-expanded="exportMenuPlacement === 'compact'"
                  @click.stop="toggleExportMenu('compact')"
                >
                  <ArrowDownTrayIcon class="w-3 h-3" />
                  <span>{{ exporting ? '导出中…' : '导出' }}</span>
                  <ChevronDownIcon class="w-2.5 h-2.5 opacity-70 transition-transform" :class="exportMenuPlacement === 'compact' ? 'rotate-180' : ''" />
                </button>

                <div
                  v-if="exportMenuPlacement === 'compact'"
                  class="absolute top-[calc(100%+6px)] right-0 z-40 w-[236px] rounded-xl border border-gray-200 bg-white p-1.5 shadow-xl"
                  role="menu"
                  @click.stop
                >
                  <button
                    type="button"
                    class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5 disabled:opacity-50"
                    role="menuitem"
                    :disabled="exporting"
                    @click="closeExportMenu(); exportSession(selectedLog)"
                  >
                    <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                      <ArrowDownTrayIcon class="w-4 h-4" />
                    </span>
                    <span class="min-w-0">
                      <span class="block text-xs font-semibold text-slate-800">导出 Markdown</span>
                      <span class="block text-[10.5px] text-slate-400 mt-0.5 leading-snug">下载完整多轮对话与执行链路（.md）</span>
                    </span>
                  </button>
                  <button
                    type="button"
                    class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5"
                    role="menuitem"
                    @click="printSession"
                  >
                    <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                      <PrinterIcon class="w-4 h-4" />
                    </span>
                    <span class="min-w-0">
                      <span class="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                        <span>打印</span>
                        <span class="inline-flex px-1.5 py-0 rounded-full bg-primary/10 text-primary text-[9.5px] font-semibold">
                          {{ currentReadingStyle.name }}
                        </span>
                      </span>
                      <span class="block text-[10.5px] text-slate-400 mt-0.5 leading-snug">按当前排版样式调用打印机或另存 PDF</span>
                    </span>
                  </button>
                </div>
              </div>

              <button
                type="button"
                class="inline-flex items-center justify-center w-[26px] h-[26px] rounded-md border transition-colors shrink-0"
                :class="isDetailHeaderPinnedCollapsed
                  ? 'border-primary/35 bg-primary/10 text-primary hover:bg-primary/15'
                  : 'border-gray-200 bg-white text-slate-500 hover:text-primary hover:border-primary/30 hover:bg-primary/5'"
                :title="isDetailHeaderPinnedCollapsed
                  ? '展开完整头部信息（取消固定折叠）'
                  : '展开完整头部信息（滚回顶部也会自动恢复）'"
                aria-label="展开详情头部"
                :aria-expanded="false"
                @click="expandDetailHeader"
              >
                <ChevronDownIcon class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <!-- 多轮快捷定位条（对话 Tab 用于锚点直达；轨迹 Tab 用于切换轮次 + 全部展开/收起；移动端允许折行避免互相挤压） -->
          <div
            v-if="
              (activeDetailTab === 'conversation' && conversationTurns.length > 1) ||
              (activeDetailTab === 'trace' && (conversationTurns.length > 1 || traceSteps.length > 0))
            "
            class="chat-log-no-print shrink-0 px-3 md:px-5 py-1.5 md:py-2 border-b border-gray-100 bg-slate-50/70 flex flex-wrap md:flex-nowrap items-center gap-x-2.5 gap-y-1.5"
          >
            <div v-if="conversationTurns.length > 1" class="flex items-center gap-2 min-w-0 w-full md:w-auto md:flex-1">
              <span class="text-[11px] font-semibold text-slate-400 shrink-0">
                {{ activeDetailTab === 'trace' ? '切换轮次' : '轮次定位' }}
              </span>
              <!-- 轮次超过阈值才露出总览入口：轮次少时横条本身就够用，不给工具条加噪音 -->
              <button
                v-if="conversationTurns.length > ROUND_PICKER_THRESHOLD"
                ref="roundPickerAnchor"
                type="button"
                class="px-2 py-1 rounded-md text-[11px] font-semibold border transition-colors inline-flex items-center gap-1.5 shrink-0"
                :class="
                  roundPickerOpen
                    ? 'bg-primary/10 border-primary text-primary'
                    : 'bg-white border-gray-200 text-slate-600 hover:border-primary hover:text-primary'
                "
                :aria-expanded="roundPickerOpen"
                aria-haspopup="dialog"
                title="打开全部轮次总览（搜索、筛异常、按轮次直达）"
                @click="toggleRoundPicker"
              >
                <Squares2X2Icon class="w-2.5 h-2.5" aria-hidden="true" />
                <span>全部轮次</span>
                <!-- 显示会话的真实总轮数（后端 total），不是已载入条数：
                     超长会话首屏只载入最近 100 轮，若这里写 100，用户会以为这就是全部。 -->
                <span class="font-mono text-primary">{{ turnsTotal || conversationTurns.length }}</span>
                <ChevronDownIcon
                  class="w-3 h-3 transition-transform"
                  :class="{ 'rotate-180': roundPickerOpen }"
                  aria-hidden="true"
                />
              </button>
              <div class="flex items-center gap-1.5 flex-1 min-w-0 overflow-x-auto no-scrollbar">
                <button
                  v-for="(turn, idx) in conversationTurns"
                  :key="turn.id || turn.trace_id"
                  type="button"
                  class="px-2 py-1 rounded-md text-[11px] font-semibold border transition-all inline-flex items-center gap-1.5 shrink-0"
                  :class="
                    selectedTraceId === turn.trace_id
                      ? turn.status === 'error'
                        ? 'bg-red-50 border-red-400 text-red-700'
                        : 'bg-primary/10 border-primary text-primary'
                      : turn.status === 'error'
                        ? 'bg-red-50/60 border-red-200 text-red-600 hover:bg-red-50'
                        : 'bg-white border-gray-200 text-slate-600 hover:border-gray-300 hover:text-slate-900'
                  "
                  @click="activeDetailTab === 'trace' ? switchTraceTurn(turn) : scrollToTurn(turn, Number(idx))"
                >
                  <span class="w-1.5 h-1.5 rounded-full shrink-0" :class="getChatLogStatusMeta(turn.status).dotClass" />
                  <span>第 {{ turnNumberLabel(Number(idx)) }} 轮</span>
                  <span
                    v-if="turn.execution_time_ms"
                    class="text-[10px] font-mono opacity-70 tabular-nums"
                  >
                    {{ formatDurationMs(turn.execution_time_ms) }}
                  </span>
                </button>
              </div>
            </div>

            <div
              v-if="activeDetailTab === 'trace' && traceSteps.length > 0"
              class="ml-auto flex items-center gap-1.5 shrink-0"
            >
              <button
                type="button"
                class="px-2 py-1 rounded-md text-[11px] font-medium bg-white border border-gray-200 text-slate-600 hover:text-slate-900 hover:border-gray-300 transition-colors"
                @click="setAllTraceStepsExpanded(true)"
              >
                全部展开
              </button>
              <button
                type="button"
                class="px-2 py-1 rounded-md text-[11px] font-medium bg-white border border-gray-200 text-slate-600 hover:text-slate-900 hover:border-gray-300 transition-colors"
                @click="setAllTraceStepsExpanded(false)"
              >
                全部收起
              </button>
            </div>
          </div>

          <!-- 轮次总览：桌面锚定入口按钮下方（Teleport 避免被详情区 overflow 裁掉），
               移动端（< 768px）改为底部抽屉——窄屏放不下 720px 浮层。 -->
          <Teleport to="body">
            <div
              v-if="roundPickerOpen"
              class="fixed inset-0 z-[70]"
              :style="roundPickerStyle"
            >
              <!-- 遮罩：移动端半透明；桌面透明，只用来捕获取消点击 -->
              <div
                class="absolute inset-0 bg-slate-900/40 md:bg-transparent"
                @click="closeRoundPicker"
                @touchmove.prevent
              ></div>

              <div
                role="dialog"
                aria-modal="true"
                aria-label="轮次总览"
                class="absolute inset-x-0 bottom-0 flex max-h-[78vh] flex-col overflow-hidden rounded-t-2xl border border-gray-200 bg-white shadow-2xl md:inset-x-auto md:bottom-auto md:left-[var(--round-pop-left)] md:top-[var(--round-pop-top)] md:max-h-[70vh] md:w-[720px] md:rounded-xl"
              >
                <div class="flex shrink-0 flex-wrap items-center gap-2 border-b border-gray-100 px-3 py-2">
                  <div class="text-[13px] font-bold text-slate-900">
                    轮次总览
                    <span class="ml-1.5 text-[11px] font-medium text-slate-400">
                      共 {{ turnsTotal || conversationTurns.length }} 轮<template v-if="hasOlderTurns"> · 已载入最近 {{ conversationTurns.length }} 轮</template> · 当前第
                      {{ turnNumberLabel(roundPickerActiveIndex) }} 轮
                    </span>
                  </div>
                  <div class="ml-auto inline-flex gap-0.5 rounded-lg border border-gray-200 bg-slate-50 p-0.5">
                    <button
                      v-for="opt in roundPickerFilterOptions"
                      :key="opt.value"
                      type="button"
                      class="px-2 py-1 rounded-md text-[11px] font-semibold transition-colors"
                      :class="
                        roundPickerFilter === opt.value
                          ? 'bg-white text-slate-900 shadow-2xs'
                          : 'text-slate-500 hover:text-slate-900'
                      "
                      @click="setRoundPickerFilter(opt.value)"
                    >
                      {{ opt.label }}<span class="ml-1 font-mono text-[10px] opacity-60">{{ opt.count }}</span>
                    </button>
                  </div>
                  <button
                    type="button"
                    class="shrink-0 rounded-md p-1 text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700"
                    aria-label="关闭轮次总览"
                    @click="closeRoundPicker"
                  >
                    <XMarkIcon class="w-3.5 h-3.5" aria-hidden="true" />
                  </button>
                </div>

                <div class="shrink-0 border-b border-gray-100 px-3 py-2">
                  <!-- 搜索框统一用 type="search"：浏览器自带清空按钮，
                       视觉由 style.css 里的 input[type=search] 规则统一兜底 -->
                  <input
                    v-model="roundPickerQuery"
                    type="search"
                    placeholder="搜索轮次号或提问关键词，如「周报」「第 12 轮」"
                    class="w-full rounded-lg border border-gray-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-700 outline-none transition-colors placeholder:text-slate-400 focus:border-primary focus:bg-white"
                  />
                </div>

                <!-- relative 是给滚动定位用的：卡片 offsetTop 需要以网格为基准 -->
                <div
                  ref="roundPickerGrid"
                  class="relative grid min-h-0 flex-1 grid-cols-2 gap-1.5 overflow-y-auto px-3 py-2 custom-scrollbar md:grid-cols-3"
                >
                  <!-- 更早的轮次尚未载入时在网格顶部给补拉入口：会话超过 100 轮时首屏
                       只载入最近 100 轮，没有这个入口用户会以为那就是全部记录。 -->
                  <button
                    v-if="hasOlderTurns"
                    type="button"
                    class="col-span-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-dashed border-amber-300 bg-amber-50/60 px-2 py-1.5 text-[11px] font-semibold text-amber-800 transition-colors hover:bg-amber-50 disabled:opacity-60"
                    :disabled="loadingOlderTurns"
                    @click="loadOlderTurns"
                  >
                    <ArrowPathIcon
                      v-if="loadingOlderTurns"
                      class="w-3 h-3 animate-spin"
                      aria-hidden="true"
                    />
                    <ChevronUpIcon v-else class="w-3 h-3" aria-hidden="true" />
                    {{ loadingOlderTurns ? '正在加载更早的轮次…' : `加载更早的轮次（${turnsIndexOffset} 轮未载入）` }}
                  </button>
                  <button
                    v-for="(item, i) in roundPickerItems"
                    :key="item.turn.trace_id || item.index"
                    type="button"
                    class="min-w-0 rounded-lg border px-2 py-1.5 text-left transition-colors"
                    :class="[
                      item.index === roundPickerActiveIndex
                        ? item.meta.tone === 'error'
                          ? 'border-red-400 bg-red-50'
                          : 'border-primary bg-primary/5'
                        : item.meta.tone === 'error'
                          ? 'border-red-200 bg-red-50/40 hover:bg-red-50'
                          : 'border-gray-200 bg-white hover:border-gray-300 hover:bg-slate-50',
                      i === roundPickerCursor ? 'ring-2 ring-primary/40 ring-offset-1' : '',
                    ]"
                    :data-round-active="item.index === roundPickerActiveIndex ? 'true' : undefined"
                    :data-round-cursor="i === roundPickerCursor ? 'true' : undefined"
                    @click="pickRoundTurn(item)"
                  >
                    <div
                      class="flex items-center gap-1.5 text-[11px] font-bold text-slate-700"
                      :class="{ 'text-primary': item.index === roundPickerActiveIndex && item.meta.tone !== 'error' }"
                    >
                      <span class="w-1.5 h-1.5 rounded-full shrink-0" :class="item.meta.dotClass" />
                      <span class="shrink-0">第 {{ item.number }} 轮</span>
                      <span class="ml-auto font-mono text-[10px] font-medium text-slate-400">
                        {{ item.duration || item.meta.label }}
                      </span>
                    </div>
                    <p class="mt-1 line-clamp-2 break-words text-[11.5px] leading-snug text-slate-600">
                      {{ item.preview || '(空)' }}
                    </p>
                    <div class="mt-1 flex items-center gap-1 text-[10px] text-slate-400">
                      <span class="font-mono shrink-0">{{ item.clock }}</span>
                      <template v-if="item.agent">
                        <span class="shrink-0">·</span>
                        <span class="truncate">{{ item.agent }}</span>
                      </template>
                    </div>
                  </button>
                  <p v-if="!roundPickerItems.length" class="col-span-full py-8 text-center text-xs text-slate-400">
                    没有匹配的轮次，换个关键词试试
                  </p>
                </div>

                <div class="flex shrink-0 items-center gap-2 border-t border-gray-100 bg-slate-50/70 px-3 py-1.5">
                  <span class="hidden text-[10.5px] text-slate-400 md:inline">↑↓←→ 选择 · ↵ 跳转 · Esc 关闭</span>
                  <button
                    type="button"
                    class="ml-auto text-[11px] font-semibold text-primary transition-colors hover:opacity-80"
                    @click="jumpToFirstErrorTurn"
                  >
                    跳到第一个异常轮 →
                  </button>
                </div>
              </div>
            </div>
          </Teleport>

          <!-- Tab 1: 对话流（去套娃宽幅文档流排版；桌面端与打印态支持排版样式切换） -->
          <div
            ref="conversationScrollRef"
            v-show="activeDetailTab === 'conversation'"
            class="chat-log-reading-area flex-1 overflow-y-auto overflow-x-hidden custom-scrollbar min-h-0 px-3 py-3.5 md:px-6 md:py-5"
            :data-reading-style="readingPrefs.styleId"
            :data-reading-size="readingPrefs.size"
            :class="{
              'chat-log-hide-meta': readingPrefs.hideMeta,
              'chat-log-hide-turn-divider': readingPrefs.hideTurnDivider,
              'chat-log-hide-turn-highlight': readingPrefs.hideTurnHighlight,
            }"
            @scroll.passive="handleDetailBodyScroll"
          >
            <div class="chat-log-reading-paper max-w-[920px] mx-auto space-y-5 md:space-y-6">
              <!-- 仅打印时呈现的归档文档抬头（屏幕浏览时隐藏） -->
              <header class="chat-log-print-header">
                <p class="text-[10.5px] font-bold tracking-wider uppercase text-slate-400 mb-1">
                  对话记录归档 · {{ currentReadingStyle.name }}
                </p>
                <h1 class="text-xl font-bold text-slate-900 leading-snug">
                  {{ compactSingleLine(selectedSessionParsedQuery.displayText, 120) }}
                </h1>
                <div class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-500">
                  <span>智能体：{{ getAgentName(activeTurn?.agent_id || selectedLog.agent_id) }}</span>
                  <span v-if="isAdmin">用户：{{ logUserLabel(activeTurn || selectedLog) }}</span>
                  <span v-if="(activeTurn?.model_id || selectedLog.model_id)?.trim()" class="font-mono">
                    模型：{{ activeTurn?.model_id || selectedLog.model_id }}
                  </span>
                  <span class="font-mono">时间：{{ formatDate(activeTurn?.created_at || selectedLog.created_at) }}</span>
                  <span v-if="activeTurn?.trace_id || selectedLog.trace_id" class="font-mono">
                    Trace：{{ (activeTurn?.trace_id || selectedLog.trace_id)!.slice(0, 12) }}
                  </span>
                </div>
              </header>

              <!-- 详情首屏只取最近 100 轮（多页会更早的轮次由图内补拉按钮取），
                   超出的会话必须明说 + 给出口，否则用户会以为这就是全部记录。 -->
              <div
                v-if="hasOlderTurns"
                class="chat-log-no-print flex flex-wrap items-center gap-2 rounded-lg border border-amber-200/80 bg-amber-50/70 px-3 py-2 text-amber-800"
              >
                <ExclamationCircleIcon class="w-4 h-4 shrink-0" aria-hidden="true" />
                <p class="text-xs leading-relaxed">
                  本会话共 {{ turnsTotal }} 轮，已载入最近 {{ conversationTurns.length }} 轮（第
                  {{ turnsIndexOffset + 1 }}–{{ turnsTotal }} 轮）。
                </p>
                <button
                  type="button"
                  class="ml-auto inline-flex items-center gap-1 rounded-md border border-amber-300 bg-white/70 px-2 py-1 text-[11px] font-semibold text-amber-800 transition-colors hover:bg-white disabled:opacity-60"
                  :disabled="loadingOlderTurns"
                  @click="loadOlderTurns"
                >
                  <ArrowPathIcon
                    v-if="loadingOlderTurns"
                    class="w-3 h-3 animate-spin"
                    aria-hidden="true"
                  />
                  <ChevronUpIcon v-else class="w-3 h-3" aria-hidden="true" />
                  {{ loadingOlderTurns ? '正在加载…' : `加载更早的轮次（${turnsIndexOffset} 轮未载入）` }}
                </button>
              </div>

              <div v-if="turnsLoading && conversationTurns.length === 0" class="py-20 text-center text-sm text-slate-400">
                <ArrowPathIcon class="w-6 h-6 animate-spin mx-auto mb-2 text-primary" />
                正在加载对话记录...
              </div>

              <article
                v-for="(turn, index) in conversationTurns"
                :id="`chat-log-turn-${index}`"
                :key="turn.id || turn.trace_id"
                class="chat-log-turn-article scroll-mt-4 pb-6 md:pb-7 last:pb-2 transition-colors"
                :class="selectedTraceId === turn.trace_id && conversationTurns.length > 1
                  ? 'rounded-xl bg-primary/[0.02] border border-primary/25 p-2.5 -mx-1.5 md:p-4 md:-mx-4'
                  : ''"
              >
                <!-- 轮次分隔带：居中细线 + 轮次号 + 时间 + 状态 + 耗时。
                     左右分栏后「第 N 轮」不再独占一行，而是压成对话流里的分隔标记——
                     扫读时先认出这是新的一问一答，再看是谁在说、说了什么。 -->
                <div class="chat-log-turn-divider flex items-center gap-2 md:gap-3 mb-3.5 md:mb-4">
                  <span class="h-px flex-1 bg-gray-100" aria-hidden="true"></span>
                  <div class="flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-[11px] whitespace-nowrap">
                    <span
                      class="chat-log-turn-badge px-2 py-0.5 rounded-full font-bold text-[11px] tabular-nums border"
                      :class="selectedTraceId === turn.trace_id && conversationTurns.length > 1
                        ? 'bg-primary border-primary text-white'
                        : 'bg-slate-50 border-gray-200 text-slate-600'"
                    >
                      第 {{ turnNumberLabel(Number(index)) }} 轮
                    </span>
                    <span class="font-mono text-slate-400 tabular-nums">
                      {{ formatDate(turn.created_at) }}
                    </span>
                    <span
                      class="chat-log-turn-meta-extra inline-flex items-center gap-1 font-semibold"
                      :class="getChatLogStatusMeta(turn.status).textClass"
                    >
                      <span
                        class="w-1.5 h-1.5 rounded-full"
                        :class="getChatLogStatusMeta(turn.status).dotClass"
                      />
                      {{ getChatLogStatusMeta(turn.status).label }}
                    </span>
                    <span
                      v-if="turn.execution_time_ms"
                      class="chat-log-turn-meta-extra font-mono text-slate-400 tabular-nums"
                    >
                      {{ formatDurationMs(turn.execution_time_ms) }}
                    </span>
                  </div>
                  <span class="h-px flex-1 bg-gray-100" aria-hidden="true"></span>
                </div>

                <!-- 用户消息：右侧主色气泡。桌面限宽 74%，移动端放宽至 88% -->
                <div data-chat-role="user-row" class="flex flex-row-reverse items-start gap-2.5 mb-3.5">
                  <span
                    class="chat-log-user-avatar w-7 h-7 rounded-lg bg-slate-200 text-slate-700 flex items-center justify-center text-[11px] font-bold shrink-0"
                  >
                    {{ (turn.user_real_name || turn.username || 'U').charAt(0).toUpperCase() }}
                  </span>
                  <div class="chat-log-user-col flex flex-col items-end min-w-0 max-w-[74%] max-md:max-w-[88%]">
                    <div class="chat-log-user-label flex items-center gap-2 mb-1 text-[11px] text-slate-400 max-w-full">
                      <span
                        v-if="parseChatLogQuery(turn.query).isAutomation"
                        class="inline-flex items-center px-1.5 py-0.5 rounded bg-sky-50 text-sky-700 border border-sky-200/80 text-[10px] font-semibold shrink-0"
                      >
                        定时任务{{ parseChatLogQuery(turn.query).taskId ? ` #${parseChatLogQuery(turn.query).taskId}` : '' }}
                      </span>
                      <button
                        v-if="parseChatLogQuery(turn.query).systemPrefix"
                        type="button"
                        class="chat-log-no-print shrink-0 font-medium hover:text-primary transition-colors"
                        @click="toggleAutoRuleExpanded(turn.id)"
                      >
                        {{ isAutoRuleExpanded(turn.id) ? '收起系统规则' : '查看系统规则' }}
                      </button>
                      <span class="font-semibold text-slate-500 truncate">
                        {{ logUserLabel(turn) }} 提问
                      </span>
                    </div>
                    <div
                      class="chat-log-user-bubble relative group/user-bubble rounded-2xl rounded-tr-sm bg-primary text-white px-3.5 py-2.5 text-[13.5px] leading-relaxed max-w-full shadow-sm"
                    >
                      <button
                        type="button"
                        class="chat-log-user-copy absolute top-1.5 right-1.5 z-10 inline-flex items-center justify-center w-6 h-6 rounded-md bg-white/15 hover:bg-white/25 text-white/90 hover:text-white backdrop-blur-sm opacity-0 pointer-events-none group-hover/user-bubble:opacity-100 group-hover/user-bubble:pointer-events-auto focus-visible:opacity-100 focus-visible:pointer-events-auto transition-opacity"
                        title="复制用户提问"
                        aria-label="复制用户提问"
                        @click="copyText(
                          parseChatLogQuery(turn.query).systemPrefix && isAutoRuleExpanded(turn.id)
                            ? (turn.query || '')
                            : parseChatLogQuery(turn.query).displayText,
                          '用户提问',
                        )"
                      >
                        <DocumentDuplicateIcon class="w-3.5 h-3.5" />
                      </button>
                      <span class="block whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{{
                        parseChatLogQuery(turn.query).systemPrefix && isAutoRuleExpanded(turn.id)
                          ? turn.query
                          : (parseChatLogQuery(turn.query).displayText || '(空)')
                      }}</span>
                    </div>
                    <!-- 用户附件卡片：历史行只存提问全文，卡片由 parseAttachmentHints 从文本还原 -->
                    <div
                      v-if="attachmentsByTurn[turn.id]?.length"
                      class="mt-1.5 flex flex-wrap justify-end gap-1.5 max-w-full"
                    >
                      <button
                        v-for="attachment in attachmentsByTurn[turn.id]"
                        :key="`${attachment.filename}-${attachment.path}`"
                        type="button"
                        class="inline-flex max-w-[240px] items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2 py-1 text-[10.5px] font-semibold text-slate-600 transition-colors hover:border-primary/30 hover:text-primary"
                        :title="isAdmin ? (attachment.path || attachment.filename) : attachment.filename"
                        @click="openAttachmentPreview(attachment, turn.conversation_id || selectedLog?.conversation_id)"
                      >
                        <FolderIcon v-if="attachment.kind === 'dir'" class="w-3 h-3 shrink-0" />
                        <DocumentIcon v-else class="w-3 h-3 shrink-0" />
                        <span class="truncate">{{ attachment.filename }}</span>
                      </button>
                    </div>
                  </div>
                </div>

                <!-- AI 回复：左侧白底文档流。正文含表格 / 代码 / 图表，所以不按气泡限宽 -->
                <div class="flex items-start gap-2.5 group/reply">
                  <span
                    class="chat-log-ai-avatar w-7 h-7 rounded-lg bg-primary/10 text-primary flex items-center justify-center shrink-0"
                  >
                    <SparklesIcon class="w-3.5 h-3.5" />
                  </span>
                  <div class="flex-1 min-w-0">
                    <div class="flex items-center gap-2 mb-1.5 flex-wrap text-[11px] text-slate-400">
                      <span class="text-xs font-bold text-slate-700">AI 回复</span>
                      <!-- 回复归属：同一会话常在主助手 / 专家 / 子代理之间切换，只看「AI 回复」
                           四个字分不清是谁答的，非要点进轨迹才发现。 -->
                      <span
                        v-if="turn.agent_display_name || turn.agent_id"
                        class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-violet-50 text-violet-700 border border-violet-200/70 text-[10.5px] font-semibold max-w-[260px]"
                        :title="`本轮由「${turn.agent_display_name || getAgentName(turn.agent_id)}」回复`"
                      >
                        <span class="truncate">{{ turn.agent_display_name || getAgentName(turn.agent_id) }}</span>
                        <span v-if="turn.agent_version" class="opacity-70 shrink-0">{{ turn.agent_version }}</span>
                      </span>
                      <button
                        v-if="countTurnToolSteps(turn.process_timeline) > 0 && turn.trace_id"
                        type="button"
                        class="chat-log-ai-meta-extra inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-slate-50 border border-gray-200 text-slate-500 hover:text-primary hover:border-primary/30 hover:bg-primary/5 transition-colors"
                        title="点击查看此轮详细执行步骤"
                        @click="viewTurnTrace(turn)"
                      >
                        <WrenchScrewdriverIcon class="w-3 h-3" />
                        执行 {{ countTurnToolSteps(turn.process_timeline) }} 步
                      </button>
                      <div
                        v-if="turn.summary"
                        class="chat-log-no-print inline-flex rounded-md bg-slate-100 p-0.5 text-[11px]"
                      >
                        <button
                          type="button"
                          class="px-2 py-0.5 rounded transition-all"
                          :class="getTurnReplyMode(turn.id) === 'render'
                            ? 'bg-white text-slate-900 font-semibold shadow-2xs'
                            : 'text-slate-500 hover:text-slate-800'"
                          @click="setTurnReplyMode(turn.id, 'render')"
                        >
                          渲染
                        </button>
                        <button
                          type="button"
                          class="px-2 py-0.5 rounded transition-all"
                          :class="getTurnReplyMode(turn.id) === 'source'
                            ? 'bg-white text-slate-900 font-semibold shadow-2xs'
                            : 'text-slate-500 hover:text-slate-800'"
                          @click="setTurnReplyMode(turn.id, 'source')"
                        >
                          源码
                        </button>
                      </div>
                      <div class="chat-log-ai-meta-extra ml-auto flex items-center gap-2.5 shrink-0">
                        <span
                          v-if="turn.model_id"
                          class="font-mono text-slate-400 hidden md:inline"
                        >
                          {{ turn.model_id }}
                        </span>
                        <button
                          v-if="turn.trace_id"
                          type="button"
                          class="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-primary/10 text-primary text-[11px] font-semibold hover:bg-primary hover:text-white transition-colors"
                          @click="viewTurnTrace(turn)"
                        >
                          <ClockIcon class="w-3.5 h-3.5" />
                          查看此轮轨迹
                        </button>
                      </div>
                    </div>

                    <!-- 气泡体：白底圆角，左上角收窄指向 AI 头像（overflow-x-clip 仅裁横向溢出，避免切掉图表纵向 tooltip） -->
                    <div
                      class="chat-log-ai-body relative group/reply-bubble rounded-2xl rounded-tl-sm border border-gray-100 bg-white px-3.5 py-3 shadow-2xs min-w-0 max-w-full overflow-x-clip"
                    >
                      <button
                        v-if="turn.summary || turn.userQuestion?.question || turn.userQuestionText"
                        type="button"
                        class="chat-log-ai-copy absolute top-2 right-2 z-10 inline-flex items-center justify-center w-7 h-7 rounded-lg border border-gray-200/80 bg-white/90 text-slate-400 hover:text-primary hover:border-primary/30 hover:bg-white shadow-2xs backdrop-blur-sm opacity-0 pointer-events-none group-hover/reply-bubble:opacity-100 group-hover/reply-bubble:pointer-events-auto focus-visible:opacity-100 focus-visible:pointer-events-auto transition-all"
                        title="复制回复内容"
                        aria-label="复制回复内容"
                        @click="copyText(turn.summary || turn.userQuestion?.question || turn.userQuestionText || '', '回复内容')"
                      >
                        <DocumentDuplicateIcon class="w-3.5 h-3.5" />
                      </button>
                      <div
                        v-if="!turn.summary && !turn.userQuestion && !turn.userQuestionText"
                        class="flex items-start gap-2.5 rounded-lg border border-dashed px-3 py-2.5"
                        :class="turn.status === 'error'
                          ? 'border-red-200 bg-red-50/60 text-red-700'
                          : 'border-gray-200 bg-slate-50/70 text-slate-600'"
                      >
                        <ExclamationCircleIcon class="w-4 h-4 shrink-0 mt-0.5 opacity-80" />
                        <div>
                          <p class="text-xs font-semibold">{{ emptyReplyView(turn).title }}</p>
                          <p class="text-[11px] opacity-80 mt-0.5">{{ emptyReplyView(turn).detail }}</p>
                        </div>
                      </div>

                      <!-- 主动提问轮没有正文（模型只提了问题），回放提问卡，否则日志里只剩「(无响应内容)」 -->
                      <UserQuestionCard
                        v-if="turn.userQuestion"
                        :payload="turn.userQuestion"
                        disabled
                        class="mb-2"
                      />
                      <!-- 修复前落库的轮次没有卡片快照，退化为只回放问题文本 -->
                      <div
                        v-else-if="turn.userQuestionText"
                        class="mb-2 rounded-lg border border-primary/20 bg-primary/5 px-3 py-2 text-xs leading-relaxed text-primary-dark"
                      >
                        <span class="font-semibold">AI 提问：</span>{{ turn.userQuestionText }}
                      </div>

                      <div
                        v-if="turn.summary && getTurnReplyMode(turn.id) === 'render'"
                        class="message-host chat-log-message-host max-w-none text-slate-800 break-words"
                      >
                        <MessageRenderer
                          :content="turn.summary"
                          :conversation-id="turn.conversation_id || selectedLog?.conversation_id || undefined"
                          theme="default"
                          hide-quick-buttons
                          readonly
                          enable-path-open
                          @open-canvas="handleCanvasPreview"
                          @preview-generated-file="handleGeneratedFilePreview"
                        />
                      </div>
                      <pre
                        v-else-if="turn.summary"
                        class="text-xs text-slate-700 whitespace-pre-wrap break-words [overflow-wrap:anywhere] max-w-full leading-relaxed font-mono bg-slate-50 border border-gray-200 rounded-lg p-3 overflow-x-auto"
                      >{{ turn.summary }}</pre>
                    </div>
                  </div>
                </div>
              </article>
            </div>
          </div>

          <!-- Tab 2: 轨迹内容（总览卡 + 耗时占比条 + 可折叠步骤卡片） -->
          <div
            ref="traceScrollRef"
            v-show="activeDetailTab === 'trace'"
            class="flex-1 overflow-y-auto overflow-x-hidden custom-scrollbar min-h-0 px-3 py-3.5 md:px-6 md:py-5"
            @scroll.passive="handleDetailBodyScroll"
          >
            <div v-if="traceLoading" class="py-20 text-center text-sm text-slate-400">
              <ArrowPathIcon class="w-6 h-6 animate-spin mx-auto mb-2 text-primary" />
              正在加载执行链路...
            </div>
            <div
              v-else-if="!traceSteps.length"
              class="py-16 text-center text-sm text-slate-400"
            >
              <ClockIcon class="w-8 h-8 text-slate-200 mx-auto mb-2" />
              暂无执行链路数据
            </div>
            <div v-else class="max-w-[940px] mx-auto space-y-3.5 md:space-y-4 pb-4">
              <!-- 单轮执行概览条 -->
              <div class="rounded-xl border border-gray-200/80 bg-slate-50/80 px-3 py-2.5 md:px-4 md:py-3 flex flex-wrap items-center justify-between gap-2.5 md:gap-3">
                <div class="flex flex-wrap items-center gap-x-4 gap-y-2 md:gap-5 text-xs">
                  <div>
                    <div class="text-[10.5px] text-slate-400">当前轮次</div>
                    <div class="font-bold text-slate-900 mt-0.5 tabular-nums">
                      {{ activeTurnIndex >= 0 ? `第 ${activeTurnIndex + 1} 轮` : '单次调用' }}
                    </div>
                  </div>
                  <div>
                    <div class="text-[10.5px] text-slate-400">状态</div>
                    <div
                      class="font-semibold mt-0.5 inline-flex items-center gap-1"
                      :class="getChatLogStatusMeta(activeTurn?.status || selectedLog.status).textClass"
                    >
                      <span
                        class="w-1.5 h-1.5 rounded-full"
                        :class="getChatLogStatusMeta(activeTurn?.status || selectedLog.status).dotClass"
                      />
                      {{ getChatLogStatusMeta(activeTurn?.status || selectedLog.status).label }}
                    </div>
                  </div>
                  <div>
                    <div class="text-[10.5px] text-slate-400">总耗时</div>
                    <div class="font-mono font-bold text-slate-900 mt-0.5 tabular-nums">
                      {{ formatDurationMs(activeTurn?.execution_time_ms ?? traceTotalStepMs) }}
                    </div>
                  </div>
                  <div>
                    <div class="text-[10.5px] text-slate-400">步骤 / 工具调用</div>
                    <div class="font-semibold text-slate-900 mt-0.5 tabular-nums">
                      {{ traceSteps.length }} 步 / {{ traceToolCallCount }} 次工具
                    </div>
                  </div>
                </div>
                <button
                  v-if="selectedTraceId || selectedLog.trace_id"
                  type="button"
                  class="px-2.5 py-1 rounded-lg bg-white border border-gray-200 text-[11px] font-mono text-slate-500 hover:text-primary hover:border-primary/30 transition-colors inline-flex items-center gap-1.5"
                  :title="selectedTraceId || selectedLog.trace_id"
                  @click="copyText((selectedTraceId || selectedLog.trace_id)!, 'Trace ID')"
                >
                  <span>{{ (selectedTraceId || selectedLog.trace_id)!.slice(0, 14) }}…</span>
                  <DocumentDuplicateIcon class="w-3.5 h-3.5" />
                </button>
              </div>

              <!-- 可折叠轨迹步骤列表 -->
              <div class="space-y-2">
                <div
                  v-for="(step, idx) in traceSteps"
                  :key="idx"
                  class="rounded-xl border bg-white overflow-hidden transition-colors"
                  :class="step.status !== 'success' || step.error_message
                    ? 'border-red-200'
                    : 'border-gray-200/80 hover:border-gray-300'"
                >
                  <!-- 步骤折叠头（移动端对长工具名与子代理标签限宽截断，避免挤出耗时与展开箭头） -->
                  <button
                    type="button"
                    class="w-full px-2.5 py-2 md:px-3.5 md:py-2.5 flex items-center gap-1.5 md:gap-2.5 text-left hover:bg-slate-50/70 transition-colors"
                    @click="toggleTraceStep(step, Number(idx))"
                  >
                    <span
                      class="w-5 h-5 rounded-md text-[11px] font-bold flex items-center justify-center shrink-0 tabular-nums"
                      :class="step.status !== 'success' || step.error_message
                        ? 'bg-red-50 text-red-600'
                        : 'bg-slate-100 text-slate-600'"
                    >
                      {{ Number(step.step_number ?? (Number(idx) + 1)) }}
                    </span>

                    <span
                      class="px-1.5 py-0.5 rounded text-[10.5px] font-semibold border shrink-0"
                      :class="getTraceEventMeta(step.event_type).badgeClass"
                      :title="step.event_type"
                    >
                      {{ getTraceEventMeta(step.event_type).label }}
                    </span>

                    <span
                      v-if="getSubagentMeta(step)"
                      class="px-1.5 py-0.5 rounded-full text-[10px] font-semibold border border-primary/20 bg-primary/5 text-primary shrink-0 max-w-[96px] truncate md:max-w-none"
                      :title="formatSubagentTraceSummary(getSubagentMeta(step))"
                    >
                      子代理 · {{ subagentDisplayName(getSubagentMeta(step)) }}
                    </span>

                    <div class="flex-1 min-w-0 flex items-center gap-1.5 md:gap-2 text-xs text-slate-600">
                      <code
                        v-if="step.tool_name"
                        class="px-1.5 py-0.5 bg-slate-100 border border-slate-200/80 rounded font-mono text-slate-800 text-[11px] font-semibold truncate max-w-[140px] md:max-w-none md:shrink-0"
                        :title="step.tool_name"
                      >
                        {{ step.tool_name }}
                      </code>
                      <span
                        class="truncate text-slate-500"
                        :class="step.tool_name ? 'hidden sm:inline' : ''"
                      >
                        {{ summarizeTraceStep(step) }}
                      </span>
                    </div>

                    <span
                      v-if="formatStepTime(step.timestamp)"
                      class="hidden md:inline text-[10.5px] font-mono text-slate-400 shrink-0 tabular-nums"
                    >
                      {{ formatStepTime(step.timestamp) }}
                    </span>

                    <div
                      v-if="step.execution_time_ms"
                      class="hidden sm:flex items-center gap-2 w-[96px] shrink-0"
                      :title="`占本轮步骤总耗时 ${stepDurationPercent(step)}%`"
                    >
                      <div class="flex-1 h-1.5 rounded-full bg-slate-100 overflow-hidden">
                        <div
                          class="h-full rounded-full"
                          :class="step.status !== 'success' || step.error_message ? 'bg-red-500' : 'bg-primary'"
                          :style="{ width: `${stepDurationPercent(step)}%` }"
                        />
                      </div>
                    </div>

                    <span class="w-11 sm:w-14 text-right text-[11px] font-mono text-slate-500 shrink-0 tabular-nums">
                      {{ step.execution_time_ms ? formatDurationMs(step.execution_time_ms) : '-' }}
                    </span>

                    <ChevronDownIcon
                      class="w-4 h-4 text-slate-400 shrink-0 transition-transform duration-150"
                      :class="isTraceStepExpanded(step, Number(idx)) ? 'rotate-180' : ''"
                    />
                  </button>

                  <!-- 步骤展开详情 -->
                  <div
                    v-if="isTraceStepExpanded(step, Number(idx))"
                    class="px-4 pb-4 pt-3 border-t border-gray-100 bg-slate-50/40 space-y-3"
                  >
                    <div
                      v-if="getSubagentMeta(step)"
                      class="rounded-lg border border-primary/15 bg-primary/5 p-3 space-y-2"
                    >
                      <div class="flex items-center justify-between gap-2">
                        <span class="text-xs font-bold text-primary-dark">子代理委派</span>
                        <span class="text-[10.5px] text-primary">
                          {{ formatSubagentTraceSummary(getSubagentMeta(step)) }}
                        </span>
                      </div>
                      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-[11px] text-primary-dark/75">
                        <template v-if="getSubagentMeta(step)?.run_id">
                          <dt class="font-semibold">Run ID</dt>
                          <dd class="font-mono break-all">{{ getSubagentMeta(step)?.run_id }}</dd>
                        </template>
                        <template v-if="getSubagentMeta(step)?.parent_trace_id">
                          <dt class="font-semibold">父 Trace</dt>
                          <dd class="font-mono break-all">{{ getSubagentMeta(step)?.parent_trace_id }}</dd>
                        </template>
                        <template v-if="getSubagentMeta(step)?.child_trace_id">
                          <dt class="font-semibold">子 Trace</dt>
                          <dd class="font-mono break-all">{{ getSubagentMeta(step)?.child_trace_id }}</dd>
                        </template>
                        <template v-if="getSubagentMeta(step)?.stop_reason">
                          <dt class="font-semibold">停止原因</dt>
                          <dd>{{ getSubagentMeta(step)?.stop_reason }}</dd>
                        </template>
                        <template v-if="getSubagentMeta(step)?.tool_filter?.length">
                          <dt class="font-semibold">工具过滤</dt>
                          <dd class="break-all">{{ getSubagentMeta(step)?.tool_filter?.join('、') }}</dd>
                        </template>
                      </dl>
                    </div>

                    <!-- 图像用量：后端把生图/改图的张数与尺寸写进 meta_info.image_usage -->
                    <div
                      v-if="imageUsageFromStep(step)"
                      class="flex flex-wrap items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-50/70 px-2.5 py-1.5"
                    >
                      <span class="text-[10px] font-bold text-amber-700/80 uppercase tracking-wider">用量</span>
                      <span
                        v-for="chip in imageUsageChips(step)"
                        :key="`usage-${idx}-${chip}`"
                        class="text-[11px] font-medium text-amber-900 bg-white/80 border border-amber-200 rounded px-1.5 py-0.5"
                      >
                        {{ chip }}
                      </span>
                    </div>

                    <div v-if="step.tool_input" class="space-y-1.5">
                      <div class="flex items-center justify-between gap-2">
                        <label class="text-[11px] font-semibold text-slate-500">
                          输入参数 / 思考内容
                        </label>
                        <div class="flex items-center gap-1.5">
                          <div
                            v-if="payloadView(step.tool_input).hasMarkdown"
                            class="inline-flex rounded-md border border-gray-200 bg-white p-0.5 text-[10.5px]"
                          >
                            <button
                              type="button"
                              class="px-1.5 py-0.5 rounded transition-colors"
                              :class="getStepViewMode(`input-${idx}`) === 'json'
                                ? 'bg-slate-800 text-white font-medium'
                                : 'text-slate-500 hover:text-slate-800'"
                              @click="toggleStepViewMode(`input-${idx}`, 'json')"
                            >
                              JSON
                            </button>
                            <button
                              type="button"
                              class="px-1.5 py-0.5 rounded transition-colors"
                              :class="getStepViewMode(`input-${idx}`) === 'render'
                                ? 'bg-primary text-white font-medium'
                                : 'text-slate-500 hover:text-primary'"
                              @click="toggleStepViewMode(`input-${idx}`, 'render')"
                            >
                              渲染预览
                            </button>
                          </div>
                          <button
                            type="button"
                            class="text-[11px] text-slate-400 hover:text-primary transition-colors"
                            title="复制原始参数"
                            @click="copyText(formatStepPayload(step.tool_input), '参数内容')"
                          >
                            复制
                          </button>
                        </div>
                      </div>

                      <div
                        v-if="getStepViewMode(`input-${idx}`) === 'render' && payloadView(step.tool_input).textContent"
                        class="payload-markdown max-w-none text-slate-800 break-words bg-white border border-gray-200/80 rounded-lg p-3.5"
                        v-html="payloadView(step.tool_input).markdownHtml"
                      />
                      <pre
                        v-else
                        class="text-xs text-slate-100 leading-relaxed font-mono bg-[#0d1117] border border-slate-800 rounded-lg p-3.5 overflow-x-auto"
                        v-html="payloadView(step.tool_input).jsonHtml"
                      />
                    </div>

                    <div v-if="step.tool_output" class="space-y-1.5">
                      <div class="flex items-center justify-between gap-2">
                        <label class="text-[11px] font-semibold text-slate-500">
                          返回结果
                        </label>
                        <div class="flex items-center gap-1.5">
                          <div
                            v-if="payloadView(step.tool_output).hasMarkdown"
                            class="inline-flex rounded-md border border-gray-200 bg-white p-0.5 text-[10.5px]"
                          >
                            <button
                              type="button"
                              class="px-1.5 py-0.5 rounded transition-colors"
                              :class="getStepViewMode(`output-${idx}`) === 'json'
                                ? 'bg-slate-800 text-white font-medium'
                                : 'text-slate-500 hover:text-slate-800'"
                              @click="toggleStepViewMode(`output-${idx}`, 'json')"
                            >
                              JSON
                            </button>
                            <button
                              type="button"
                              class="px-1.5 py-0.5 rounded transition-colors"
                              :class="getStepViewMode(`output-${idx}`) === 'render'
                                ? 'bg-primary text-white font-medium'
                                : 'text-slate-500 hover:text-primary'"
                              @click="toggleStepViewMode(`output-${idx}`, 'render')"
                            >
                              渲染预览
                            </button>
                          </div>
                          <button
                            type="button"
                            class="text-[11px] text-slate-400 hover:text-primary transition-colors"
                            title="复制原始结果"
                            @click="copyText(formatStepPayload(step.tool_output), '返回结果')"
                          >
                            复制
                          </button>
                        </div>
                      </div>

                      <div
                        v-if="getStepViewMode(`output-${idx}`) === 'render' && payloadView(step.tool_output).textContent"
                        class="payload-markdown max-w-none text-slate-800 break-words bg-white border border-gray-200/80 rounded-lg p-3.5"
                        v-html="payloadView(step.tool_output).markdownHtml"
                      />
                      <pre
                        v-else
                        class="text-xs text-slate-100 leading-relaxed font-mono bg-[#0d1117] border border-slate-800 rounded-lg p-3.5 overflow-x-auto"
                        v-html="payloadView(step.tool_output).jsonHtml"
                      />
                    </div>

                    <div
                      v-if="step.error_message"
                      class="flex items-start gap-2 bg-red-50/70 border border-red-200/80 rounded-lg p-3 text-red-700"
                    >
                      <ExclamationCircleIcon class="w-4 h-4 shrink-0 mt-0.5" />
                      <p class="text-xs font-mono leading-relaxed break-words">{{ step.error_message }}</p>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- Tab 3: 上下文压缩记录 -->
          <ContextCompactionTimeline
            v-show="activeDetailTab === 'context'"
            :records="contextCompactions"
            :loading="contextLoading"
            :error="contextError"
            :show-refresh="false"
            @refresh="loadContextCompactions(selectedLog.conversation_id || undefined, true)"
          />
        </template>

        <div
          v-else
          class="flex-1 flex flex-col items-center justify-center text-slate-400 px-6"
        >
          <div class="w-12 h-12 rounded-2xl bg-slate-50 border border-gray-200/80 flex items-center justify-center mb-3">
            <ChatBubbleLeftRightIcon class="w-6 h-6 text-slate-300" />
          </div>
          <!-- 用户视图的左侧是用户卡，空态文案跟着换，否则会让人去找并不存在的「会话」 -->
          <p class="text-sm font-medium text-slate-600">
            {{ isUserListView ? '从左侧选择一个用户' : '从左侧选择一条会话' }}
          </p>
          <p class="text-xs mt-1 text-center text-slate-400">
            {{ isUserListView
              ? '点用户查看这个人的全部会话与执行链路'
              : '列表只展示摘要，完整内容与执行链路在这里查看' }}
          </p>
        </div>
      </section>
    </div>
  </div>

  <!-- 只读文件预览（审计页只看文件本身，不接画布的编辑 / 保存能力） -->
  <LogFilePreviewModal
    :open="!!logFilePreview"
    :payload="logFilePreview"
    @close="closeLogFilePreview"
  />
</template>

<style scoped>
/* 桌面端左侧列表可拖拽宽度（仅 >=768px 生效，移动端继续保持 flex-1 全宽） */
@media (min-width: 768px) {
  .chat-logs-aside {
    width: var(--chat-logs-list-width, 336px);
  }
}
.line-clamp-2 {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* 日志审阅场景中把 Markdown 标题收敛为深墨色，避免和系统主色按钮撞色抢焦点 */
.chat-log-message-host :deep(.markdown-body h1),
.chat-log-message-host :deep(.markdown-body h2),
.chat-log-message-host :deep(.markdown-body h3) {
  color: #0f172a;
  font-weight: 700;
}

.chat-log-message-host :deep(.markdown-body h3) {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}

.chat-log-message-host :deep(.markdown-body h3::before) {
  content: '';
  width: 3px;
  height: 0.9em;
  border-radius: 9999px;
  background-color: var(--primary-color, #1677ff);
  flex-shrink: 0;
}

.payload-markdown {
  font-size: 14px;
  line-height: 1.65;
  max-width: 100%;
  overflow-x: auto;
  overflow-wrap: anywhere;
}
.payload-markdown :deep(p) { margin-bottom: 0.85em; }
.payload-markdown :deep(p:last-child) { margin-bottom: 0; }
.payload-markdown :deep(h1),
.payload-markdown :deep(h2),
.payload-markdown :deep(h3),
.payload-markdown :deep(h4) {
  font-weight: 700;
  color: #111827;
  margin-top: 1.1em;
  margin-bottom: 0.5em;
  line-height: 1.35;
}
.payload-markdown :deep(h1) { font-size: 1.35em; }
.payload-markdown :deep(h2) { font-size: 1.2em; }
.payload-markdown :deep(h3) { font-size: 1.05em; }
.payload-markdown :deep(h1:first-child),
.payload-markdown :deep(h2:first-child),
.payload-markdown :deep(h3:first-child) { margin-top: 0; }
.payload-markdown :deep(ul) {
  list-style-type: disc;
  padding-left: 1.4em;
  margin-bottom: 0.85em;
}
.payload-markdown :deep(ol) {
  list-style-type: decimal;
  padding-left: 1.4em;
  margin-bottom: 0.85em;
}
.payload-markdown :deep(li) { margin-bottom: 0.35em; }
.payload-markdown :deep(strong) { font-weight: 700; color: #111827; }
.payload-markdown :deep(a) { color: #2563eb; text-decoration: underline; }
.payload-markdown :deep(code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  background-color: rgba(175, 184, 193, 0.22);
  padding: 0.15em 0.35em;
  border-radius: 4px;
  font-size: 85%;
  color: #b91c1c;
}
.payload-markdown :deep(pre) {
  margin: 0.85em 0;
  padding: 0.85em 1em;
  background-color: #1e293b;
  border-radius: 8px;
  overflow: auto;
}
.payload-markdown :deep(pre code) {
  background: transparent;
  color: #e2e8f0;
  padding: 0;
  font-size: 12.5px;
}
.payload-markdown :deep(blockquote) {
  border-left: 3px solid #93c5fd;
  padding-left: 0.85em;
  color: #4b5563;
  margin: 0.85em 0;
}
.payload-markdown :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 0.85em 0;
  font-size: 13px;
}
.payload-markdown :deep(th),
.payload-markdown :deep(td) {
  border: 1px solid #e5e7eb;
  padding: 0.4em 0.6em;
}
.payload-markdown :deep(th) {
  background: #f8fafc;
  font-weight: 600;
}
</style>
