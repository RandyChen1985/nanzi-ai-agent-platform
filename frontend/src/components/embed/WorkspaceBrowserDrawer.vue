<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick, markRaw, type Component } from 'vue'
import axios from '@/utils/axios'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import { useBodyScrollLock } from '@/composables/useBodyScrollLock'
import {
  resolveFileTypeVisual,
  type FileTypeCategory,
} from '@/utils/fileTypeVisual'
import { workspaceFileIcon } from '@/utils/workspaceFileIcon'
import { canPreviewWorkspaceFile, downloadWorkspaceFile, createWorkspaceEntry, renameWorkspaceEntry, deleteWorkspaceEntry, copyTextToClipboard, restoreWorkspaceEntry, purgeWorkspaceEntry, emptyWorkspaceTrash, extractWorkspaceArchive, copyFileToWorkspace, fetchWorkspaceUsage } from '@/utils/workspaceFilePreview'
import { parentDirectoryOf, extractTrashRootPath, isTrashRootEntry, isProtectedWorkspaceEntry, inferDataBaseDir, isWithinDirectory } from '@/utils/workspacePath'
import { isTeamRootEntry } from '@/utils/workspaceTeamRoot'
import WorkspaceActionMenu from '@/components/embed/WorkspaceActionMenu.vue'
import WorkspaceActionIcon from '@/components/workspace/WorkspaceActionIcon.vue'
import {
  ACTION_MENU_ITEM_CLASS,
  ACTION_MENU_ITEM_TONE_CLASS,
  ACTION_MENU_PANEL_CLASS,
  ACTION_MENU_SEPARATOR_CLASS,
  ACTION_MENU_WIDTH_CLASS,
} from '@/utils/workspaceActionMenuStyles'
import WorkspaceDirectorySaveDialog from '@/components/embed/WorkspaceDirectorySaveDialog.vue'
import ConfirmModal from '@/components/ConfirmModal.vue'
import FileVersionDrawer from '@/components/workspace/FileVersionDrawer.vue'
import { planBatchDelete, selectAllState, toggleSelectAllPaths } from '@/utils/workspaceBatchSelection'
import ShareFileDialog from '@/components/ShareFileDialog.vue'
import { fetchPathPermission, listTeamSpaces, type TeamSpace } from '@/api/fsTeam'
import InputModal from '@/components/InputModal.vue'
import TeamSpaceGrantDrawer from '@/components/workspace/TeamSpaceGrantDrawer.vue'
import { buildWorkspaceActionEntries, buildWorkspaceItemMenuContext, isPublicWorkspaceItem } from '@/utils/workspaceActionEntries'
import type { WorkspaceActionKey, WorkspaceActionTarget, WorkspaceMenuContext } from '@/utils/workspaceActionEntries'
import { useWorkspaceUploadQueue } from '@/composables/useWorkspaceUploadQueue'
import { shouldAutoDismissUploads } from '@/utils/workspaceUploadQueue'
import {
  ArchiveBoxIcon,
  ArrowPathIcon,
  ArrowUpTrayIcon,
  BriefcaseIcon,
  ChatBubbleLeftEllipsisIcon,
  ChatBubbleLeftRightIcon,
  CheckCircleIcon,
  CircleStackIcon,
  ClockIcon,
  CodeBracketIcon,
  ComputerDesktopIcon,
  DocumentIcon,
  DocumentTextIcon,
  EllipsisVerticalIcon,
  FilmIcon,
  FolderIcon,
  GlobeAltIcon,
  HomeIcon,
  ListBulletIcon,
  PhotoIcon,
  PresentationChartBarIcon,
  SpeakerWaveIcon,
  Squares2X2Icon,
  TableCellsIcon,
  TrashIcon,
  XMarkIcon,
} from '@heroicons/vue/24/outline'

const LEGACY_RECENT_FILES_KEY = 'workspace_recent_files_v1'
const LEGACY_BROWSER_PREFS_KEY = 'workspace_browser_prefs_v1'
const SHOW_TYPE_FILTER_KEY = 'workspace_show_type_filter_v1'
const MAX_RECENT = 20
const LIST_PAGE_SIZE = 200

const modelValue = defineModel<boolean>({ default: false })
const keepOpenOnSelect = defineModel<boolean>('keepOpenOnSelect', { default: false })
const pinned = defineModel<boolean>('pinned', { default: false })
const drawerWidth = defineModel<number>('drawerWidth', { default: 448 })

const props = withDefaults(
  defineProps<{
    /**
     * 与其它钉住面板并排时距视口右边的像素偏移。
     *
     * 必须收 number 走内联 style，不能收 Tailwind 类名：父级曾用
     * `right-[${rem}rem]` 拼字符串传进来，而 Tailwind 只做静态扫描，构建产物里
     * 根本没有这些规则，多个面板并排时偏移失效、直接叠在同一位置。
     */
    pinnedDockRight?: number
    conversationId?: string | null
    /** 当前会话是否已开始（有消息往来）；未开始时「本会话目录」不可用 */
    sessionStarted?: boolean
  }>(),
  { pinnedDockRight: 0, conversationId: null, sessionStarted: false },
)

const emit = defineEmits<{
  (e: 'select', payload: { type: 'local_file' | 'local_dir'; path: string; name: string; size: number; ext: string }): void
  (e: 'preview', payload: { path: string; name: string }): void
  (e: 'workspace-root-change', root: string): void
}>()

const currentPath = ref<string>('')
const parentPath = ref<string | null>(null)
const isRoot = ref<boolean>(true)
const isVirtualRoot = ref(false)
const scope = ref<'admin_all' | 'user_scoped'>('user_scoped')
const isAdminScope = computed(() => scope.value === 'admin_all')
const items = ref<any[]>([])
const loading = ref<boolean>(false)
const baseDir = ref<string>('')
const currentPathWritable = ref(false)
const userWorkspaceRoot = ref<string>('')

const createDialog = ref<{ kind: 'file' | 'dir'; parentPath: string; name: string } | null>(null)
const createSubmitting = ref(false)
const renameDialog = ref<{ path: string; name: string; isDir: boolean } | null>(null)
const renameSubmitting = ref(false)
const extractDialog = ref<{ item: WorkspaceItemLike; parentPath: string; defaultName: string } | null>(null)
const extractSubmitting = ref(false)
const deleteTarget = ref<{ path: string; name: string; isDir: boolean; isPublic?: boolean } | null>(null)
const deleteSubmitting = ref(false)
const purgeTarget = ref<{ path: string; name: string; isDir: boolean } | null>(null)
const purgeSubmitting = ref(false)
const emptyTrashConfirm = ref(false)
const emptyTrashSubmitting = ref(false)
const uploadInputRef = ref<HTMLInputElement | null>(null)
const uploadTargetPath = ref('')
const highlightedPath = ref('')
const selectedPaths = ref<Set<string>>(new Set())
const multiSelectMode = ref(false)
const batchDeleteConfirm = ref(false)
const batchDeleteSubmitting = ref(false)
const batchDeleteProgress = ref({ done: 0, total: 0 })

/**
 * 清空当前勾选。
 *
 * 勾选按 path 记录，切换目录/搜索条件后旧路径已不在列表内；若不清空，
 * 计数与批量动作就会出现「看不见却被操作」的条目。
 */
const resetBatchSelection = () => {
  if (selectedPaths.value.size > 0) selectedPaths.value = new Set()
}
type ViewMode = 'list' | 'grid'
const viewMode = ref<ViewMode>('list')
const listPage = ref(1)
const recentFiles = ref<Array<{ path: string; name: string; mtime: number }>>([])
const recentFilesOpen = ref(false)
const recentFilesMenuRef = ref<HTMLElement | null>(null)
const recentFilesMenuPos = ref({ top: 0, left: 0 })
const RECENT_FILES_MENU_WIDTH = 288

const quickNavOpen = ref(false)
const quickNavMenuRef = ref<HTMLElement | null>(null)
const quickNavTriggerRef = ref<HTMLElement | null>(null)
const quickNavMenuPos = ref({ top: 0, left: 0 })
const QUICK_NAV_MENU_WIDTH = 220
const longPressTimer = ref<ReturnType<typeof setTimeout> | null>(null)

const { showToast } = useToast()
const { state: confirmState } = useConfirm()

// --------------------------------------------------------------------------
// 上传队列：进度、取消、重试统一由零依赖引擎编排（见 utils/workspaceUploadQueue.ts）。
// 之所以不再是「串行 await + 逐个 toast」：浏览器把请求体写入 socket 缓冲区即算发送完成，
// 5MB 文件只会触发一次进度事件，若不显式建模「服务端写入中」阶段，界面就会长时间静默。
// --------------------------------------------------------------------------
const {
  snapshot: uploadSnapshot,
  enqueue: enqueueWorkspaceUpload,
  cancel: cancelWorkspaceUpload,
  retry: retryWorkspaceUpload,
  clearFinished: clearFinishedWorkspaceUpload,
  setMaxBytes: setWorkspaceUploadMaxBytes,
} = useWorkspaceUploadQueue()
const uploadPanelCollapsed = ref(false)
const uploadMaxBytes = ref(0)
let uploadLimitLoaded = false
const announcedUploadTaskIds = new Set<string>()
const retryUploadTask = (taskId: string) => {
  announcedUploadTaskIds.delete(taskId)
  retryWorkspaceUpload(taskId)
}

const loadUploadLimit = async () => {
  if (uploadLimitLoaded) return
  try {
    const usage = await fetchWorkspaceUsage()
    if (usage?.upload_max_bytes && usage.upload_max_bytes > 0) {
      uploadMaxBytes.value = usage.upload_max_bytes
      setWorkspaceUploadMaxBytes(usage.upload_max_bytes)
      uploadLimitLoaded = true
    }
  } catch {
    /* 静默降级：上传时后端仍会校验 413 */
  }
}

// 全部成功后自动清除队列面板：抽屉是常驻挂载的（父组件用 v-model 而非 v-if），
// 若只靠手动「清除已完成」，成功的浮层会一直跟着用户跨目录、跨会话占位。
// 留 3 秒是为了让「已完成」有机会被看见；有失败或取消时不清除，见 shouldAutoDismissUploads。
const UPLOAD_PANEL_AUTO_DISMISS_MS = 3000
let uploadAutoDismissTimer: ReturnType<typeof setTimeout> | null = null

const cancelUploadAutoDismiss = () => {
  if (uploadAutoDismissTimer === null) return
  clearTimeout(uploadAutoDismissTimer)
  uploadAutoDismissTimer = null
}

// 手动清除也要撤销待执行的自动清除，否则面板已清空后还会再触发一次空清除
const clearFinishedUploads = () => {
  cancelUploadAutoDismiss()
  clearFinishedWorkspaceUpload()
  announcedUploadTaskIds.clear()
}

const formatBytes = (bytes: number) => {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value >= 100 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`
}

const formatUploadSpeed = (bps: number | null) => (bps && bps > 0 ? `${formatBytes(bps)}/s` : '')

const formatUploadEta = (seconds: number | null) => {
  if (!seconds || seconds <= 0) return ''
  if (seconds < 60) return `约 ${seconds} 秒`
  return `约 ${Math.ceil(seconds / 60)} 分钟`
}

const UPLOAD_STATUS_TEXT: Record<string, string> = {
  queued: '等待中',
  transferring: '传输中',
  committing: '服务端写入中…',
  done: '已完成',
  failed: '失败',
  canceled: '已取消',
}

const uploadTaskStatusText = (status: string) => UPLOAD_STATUS_TEXT[status] ?? status

const uploadTaskHint = (task: { status: string; error: string | null; speedBps: number | null; remainingSeconds: number | null }) => {
  if (task.status === 'failed') return task.error || '上传失败'
  // 取消只能中止传输：请求体可能已完整送达并被服务端落盘，因此不承诺「未保存」
  if (task.status === 'canceled') return '已取消，可能已保存'
  if (task.status === 'done') return '已保存'
  if (task.status === 'committing') return '文件已送达，正在写入工作空间…'
  return [formatUploadSpeed(task.speedBps), formatUploadEta(task.remainingSeconds)].filter(Boolean).join(' · ')
}

const uploadTaskActive = (status: string) =>
  status === 'queued' || status === 'transferring' || status === 'committing'

const selectedItem = ref<any | null>(null)
const searchQuery = ref('')
const includeSubdirs = ref(true)
const showHidden = ref(false)
const hiddenCount = ref(0)
const teamHiddenCount = ref(0)
let hydratingBrowserPrefs = false
let skipNextShowHiddenRefresh = false
const searchLoading = ref(false)
const recursiveSearchResults = ref<any[]>([])
const searchTruncated = ref(false)
type TypeFilterKey = 'all' | FileTypeCategory | 'markdown' | 'html'
const typeFilter = ref<TypeFilterKey>('all')
/** 默认收起类型筛选，节省纵向空间；有活跃筛选时自动展开 */
const showTypeFilter = ref(
  typeof window !== 'undefined' && localStorage.getItem(SHOW_TYPE_FILTER_KEY) === '1',
)

const TYPE_FILTER_OPTIONS: Array<{ key: TypeFilterKey; label: string; icon: Component }> = [
  { key: 'all', label: '全部', icon: Squares2X2Icon },
  { key: 'folder', label: '文件夹', icon: FolderIcon },
  { key: 'image', label: '图片', icon: PhotoIcon },
  { key: 'markdown', label: 'Markdown', icon: DocumentTextIcon },
  { key: 'document', label: '文档', icon: DocumentIcon },
  { key: 'html', label: 'HTML', icon: GlobeAltIcon },
  { key: 'code', label: '代码', icon: CodeBracketIcon },
  { key: 'spreadsheet', label: '表格', icon: TableCellsIcon },
  { key: 'presentation', label: '演示', icon: PresentationChartBarIcon },
  { key: 'archive', label: '压缩包', icon: ArchiveBoxIcon },
  { key: 'video', label: '视频', icon: FilmIcon },
  { key: 'audio', label: '音频', icon: SpeakerWaveIcon },
  { key: 'data', label: '数据', icon: CircleStackIcon },
]

/** 仅选类型、无搜索词时，按扩展名通配符递归扫描子目录 */
const TYPE_SCAN_PATTERNS: Partial<Record<TypeFilterKey, string[]>> = {
  markdown: ['*.md'],
  html: ['*.html', '*.htm'],
  image: ['*.png', '*.jpg', '*.jpeg', '*.webp', '*.gif', '*.svg', '*.bmp'],
  document: ['*.pdf', '*.doc', '*.docx', '*.txt', '*.rtf'],
  code: ['*.py', '*.js', '*.ts', '*.tsx', '*.jsx', '*.json', '*.yaml', '*.yml', '*.css', '*.sh', '*.sql', '*.xml'],
  spreadsheet: ['*.xls', '*.xlsx', '*.csv'],
  presentation: ['*.ppt', '*.pptx'],
  archive: ['*.zip', '*.rar', '*.tar', '*.gz', '*.7z'],
  video: ['*.mp4', '*.mov', '*.avi', '*.mkv', '*.webm'],
  audio: ['*.mp3', '*.wav', '*.flac', '*.aac'],
  data: ['*.db', '*.sqlite', '*.parquet'],
}

const loadBrowserPrefs = async () => {
  hydratingBrowserPrefs = true
  try {
    const res = await axios.get('/api/v1/chat/fs/browser-prefs')
    const prefs = res.data?.data
    if (prefs && typeof prefs.include_subdirs === 'boolean') {
      includeSubdirs.value = prefs.include_subdirs
    }
    if (prefs?.type_filter) typeFilter.value = prefs.type_filter as TypeFilterKey
    if (prefs && typeof prefs.show_hidden === 'boolean') {
      showHidden.value = prefs.show_hidden
    }
    if (typeFilter.value !== 'all') showTypeFilter.value = true
    await migrateLegacyBrowserPrefsIfNeeded()
  } catch { /* ignore */ } finally {
    hydratingBrowserPrefs = false
  }
}

let browserPrefsPersistTimer: ReturnType<typeof setTimeout> | null = null

const persistBrowserPrefsNow = async () => {
  try {
    await axios.put('/api/v1/chat/fs/browser-prefs', {
      include_subdirs: includeSubdirs.value,
      type_filter: typeFilter.value,
      show_hidden: showHidden.value,
    })
  } catch {
    /* ignore */
  }
}

const saveBrowserPrefs = () => {
  if (browserPrefsPersistTimer) clearTimeout(browserPrefsPersistTimer)
  browserPrefsPersistTimer = setTimeout(() => {
    browserPrefsPersistTimer = null
    void persistBrowserPrefsNow()
  }, 300)
}

const migrateLegacyBrowserPrefsIfNeeded = async () => {
  try {
    const raw = localStorage.getItem(LEGACY_BROWSER_PREFS_KEY)
    if (!raw) return
    const legacy = JSON.parse(raw) as { includeSubdirs?: boolean; typeFilter?: string }
    localStorage.removeItem(LEGACY_BROWSER_PREFS_KEY)
    if (typeof legacy.includeSubdirs === 'boolean') {
      includeSubdirs.value = legacy.includeSubdirs
    }
    if (legacy.typeFilter) {
      typeFilter.value = legacy.typeFilter as TypeFilterKey
    }
    await persistBrowserPrefsNow()
  } catch {
    localStorage.removeItem(LEGACY_BROWSER_PREFS_KEY)
  }
}

const loadRecentFiles = async () => {
  try {
    const res = await axios.get('/api/v1/chat/fs/recent-files')
    recentFiles.value = res.data?.data?.items || []
    await migrateLegacyRecentFilesIfNeeded()
  } catch {
    recentFiles.value = []
  }
}

let recentFilesPersistTimer: ReturnType<typeof setTimeout> | null = null

const persistRecentFilesNow = async () => {
  try {
    await axios.put('/api/v1/chat/fs/recent-files', { items: recentFiles.value })
  } catch {
    /* ignore */
  }
}

const persistRecentFiles = () => {
  if (recentFilesPersistTimer) clearTimeout(recentFilesPersistTimer)
  recentFilesPersistTimer = setTimeout(() => {
    recentFilesPersistTimer = null
    void persistRecentFilesNow()
  }, 300)
}

const migrateLegacyRecentFilesIfNeeded = async () => {
  try {
    const raw = localStorage.getItem(LEGACY_RECENT_FILES_KEY)
    if (!raw) return
    const legacy = JSON.parse(raw) as Array<{ path: string; name: string; mtime?: number }>
    localStorage.removeItem(LEGACY_RECENT_FILES_KEY)
    if (!Array.isArray(legacy) || legacy.length === 0) return
    if (recentFiles.value.length > 0) return
    recentFiles.value = legacy
      .map((item) => ({ path: item.path, name: item.name, mtime: item.mtime || Date.now() / 1000 }))
      .slice(0, MAX_RECENT)
    await persistRecentFilesNow()
  } catch {
    localStorage.removeItem(LEGACY_RECENT_FILES_KEY)
  }
}

const trackRecentFile = (item: { path: string; name: string; mtime?: number }) => {
  if (item.path.includes('/.trash/')) return
  // 团队文件不进「最近文件」：这份记录只服务于「我的空间」面板，而该面板的面包屑根、
  // 写权限、回收站语义全按个人工作区算。一条 `…/team/<slug>/x.md` 记进来后点开，
  // 会把个人面板整个导航到团队绝对路径（顺带把 slug 露在面包屑里）。
  if (isTeamEntryPath(item.path)) return
  const next = [{ path: item.path, name: item.name, mtime: item.mtime || Date.now() / 1000 }, ...recentFiles.value.filter((r) => r.path !== item.path)]
  recentFiles.value = next.slice(0, MAX_RECENT)
  persistRecentFiles()
}

const removeRecentFile = (path: string) => {
  recentFiles.value = recentFiles.value.filter((r) => r.path !== path)
  persistRecentFiles()
}

const clearRecentFiles = () => {
  recentFiles.value = []
  void persistRecentFilesNow()
  showToast('已清空最近记录', 'success')
}

const updateRecentFilesMenuPosition = () => {
  const trigger = quickNavTriggerRef.value
  if (!trigger) return
  const rect = trigger.getBoundingClientRect()
  const width = Math.min(RECENT_FILES_MENU_WIDTH, window.innerWidth - 16)
  let left = rect.left
  left = Math.max(8, Math.min(left, window.innerWidth - width - 8))
  recentFilesMenuPos.value = { top: rect.bottom + 4, left }
}

const syncRecentFilesMenuPosition = () => {
  if (recentFilesOpen.value) updateRecentFilesMenuPosition()
  if (quickNavOpen.value) updateQuickNavMenuPosition()
}

const updateQuickNavMenuPosition = () => {
  const trigger = quickNavTriggerRef.value
  if (!trigger) return
  const rect = trigger.getBoundingClientRect()
  const width = Math.min(QUICK_NAV_MENU_WIDTH, window.innerWidth - 16)
  let left = rect.left
  left = Math.max(8, Math.min(left, window.innerWidth - width - 8))
  quickNavMenuPos.value = { top: rect.bottom + 4, left }
}

const closeQuickNavMenu = () => {
  quickNavOpen.value = false
}

const toggleQuickNavMenu = () => {
  if (quickNavOpen.value) {
    closeQuickNavMenu()
    return
  }
  closeRecentFilesMenu()
  quickNavOpen.value = true
  nextTick(updateQuickNavMenuPosition)
}

const openRecentFilesFromQuickNav = () => {
  closeQuickNavMenu()
  void loadRecentFiles()
  recentFilesOpen.value = true
  nextTick(updateRecentFilesMenuPosition)
}

const closeRecentFilesMenu = () => {
  recentFilesOpen.value = false
}

const formatRecentFileLocation = (filePath: string) => {
  const parent = filePath.split('/').slice(0, -1).join('/')
  const root = userWorkspaceRoot.value
  if (root && parent.startsWith(root)) {
    const rel = parent.slice(root.length).replace(/^\//, '')
    return rel || '我的目录'
  }
  const parts = parent.split('/').filter(Boolean)
  if (parts.length >= 2) return `…/${parts.slice(-2).join('/')}`
  return parts.length ? parts[parts.length - 1] : '—'
}

let highlightClearTimer: ReturnType<typeof setTimeout> | null = null
const clearHighlightTimer = () => {
  if (highlightClearTimer !== null) {
    clearTimeout(highlightClearTimer)
    highlightClearTimer = null
  }
}
const setHighlightedPath = (path: string) => {
  clearHighlightTimer()
  highlightedPath.value = path
  if (path) {
    highlightClearTimer = setTimeout(() => {
      highlightClearTimer = null
      highlightedPath.value = ''
    }, 3000)
  }
}

const openRecentFile = async (recent: { path: string; name: string; mtime: number }) => {
  closeRecentFilesMenu()
  const parentDir = recent.path.split('/').slice(0, -1).join('/')
  // 若最近文件本身是隐藏点文件或位于隐藏点目录下，自动开启 showHidden，避免跳进目录后找不到无法高亮
  const targetsHiddenEntry =
    String(recent.name || '').startsWith('.')
    || String(recent.path || '')
      .replace(/\\/g, '/')
      .split('/')
      .some((seg) => seg.startsWith('.') && seg.toLowerCase() !== '.trash')
  if (targetsHiddenEntry && !showHidden.value) {
    skipNextShowHiddenRefresh = true
    showHidden.value = true
  }
  setHighlightedPath(recent.path)
  if (isTeamEntryPath(recent.path)) {
    await loadTeamSpaces(true)
    if (!teamSpaces.value.length) {
      backToSpaceList()
      scopeTab.value = 'mine'
      setHighlightedPath('')
      showToast('暂无可访问的团队空间', 'warning')
      return
    }
    const targetSlug = extractTeamSlugFromPath(recent.path)
    const targetSpace = targetSlug
      ? teamSpaces.value.find((space) => space.slug === targetSlug)
      : undefined
    if (!targetSpace) {
      scopeTab.value = 'mine'
      setHighlightedPath('')
      showToast('该文件所属团队空间不存在或无权访问', 'warning')
      return
    }
    if (isTeamSpaceDisabled(targetSpace)) {
      scopeTab.value = 'mine'
      setHighlightedPath('')
      showToast('该文件所属团队空间已停用，无法访问', 'warning')
      return
    }
    scopeTab.value = 'team'
    const loaded = await loadTeamDir(parentDir)
    if (loaded) {
      setHighlightedPath(recent.path)
    } else {
      setHighlightedPath('')
    }
    return
  }
  scopeTab.value = 'mine'
  // 跳到最近文件所在目录时清空旧搜索与类型筛选，避免文件被旧筛选藏掉看不见
  await fetchDirectory(parentDir)
  await nextTick()
  const index = sortedDisplayItems.value.findIndex((item) => item.path === recent.path)
  if (index >= 0) {
    listPage.value = Math.floor(index / LIST_PAGE_SIZE) + 1
  }
  const matched = items.value.find((item) => item.path === recent.path)
  selectedItem.value = matched || {
    path: recent.path,
    name: recent.name,
    is_dir: false,
    mtime: recent.mtime,
  }
  setHighlightedPath(recent.path)
}

void loadBrowserPrefs()
void loadRecentFiles()

let searchDebounceTimer: ReturnType<typeof setTimeout> | null = null

const isMobile = ref(
  typeof window !== 'undefined' && window.matchMedia('(max-width: 639px)').matches,
)
let mobileMq: MediaQueryList | null = null

const syncMobile = () => {
  const wasMobile = isMobile.value
  isMobile.value = !!mobileMq?.matches
  if (!wasMobile && isMobile.value && pinned.value) {
    pinned.value = false
  }
}

// 移动端抽屉打开时与其它弹层共用引用计数滚动锁（同时锁 html，防 iOS 页面穿透滚动）：
// 视口拉宽/旋转到桌面、关闭抽屉或组件卸载都会自动释放，不会覆盖或清掉其他弹层的锁。
const mobileScrollLocked = computed(() => Boolean(modelValue.value) && isMobile.value)
useBodyScrollLock(mobileScrollLocked, { lockDocumentElement: true })

let recursiveSearchSeq = 0

const clearSearch = () => {
  recursiveSearchSeq += 1
  searchLoading.value = false
  searchQuery.value = ''
  recursiveSearchResults.value = []
  searchTruncated.value = false
}

const resetSearchState = () => {
  clearSearch()
  typeFilter.value = 'all'
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
}

/** 非管理员虚拟根目录的 currentPath 为 data 根，不可作为搜索起点 */
const resolveSearchPathParam = (): string | undefined => {
  if (isRoot.value && scope.value === 'user_scoped') return undefined
  return currentPath.value || undefined
}

const nameMatchesSearchQuery = (name: string, query: string): boolean => {
  const lowerName = name.toLowerCase()
  const lowerQuery = query.toLowerCase()
  if (/[*?]/.test(lowerQuery)) {
    const escaped = lowerQuery.replace(/[.+^${}()|[\]\\]/g, '\\$&')
    const pattern = `^${escaped.replace(/\*/g, '.*').replace(/\?/g, '.')}$`
    return new RegExp(pattern).test(lowerName)
  }
  return lowerName.includes(lowerQuery)
}

const filteredCurrentItems = computed(() => {
  const q = searchQuery.value.trim()
  if (!q) return items.value
  return items.value.filter((item) => nameMatchesSearchQuery(item.name, q))
})

const isSearchActive = computed(() => searchQuery.value.trim().length > 0)
const isTypeFilterActive = computed(() => typeFilter.value !== 'all')
const isTypeScanActive = computed(() => {
  const key = typeFilter.value
  return key !== 'all' && key !== 'folder' && !searchQuery.value.trim()
})
const isRecursiveListingActive = computed(
  () => isTypeScanActive.value || (isSearchActive.value && includeSubdirs.value),
)

const resolveRecursiveSearchPatterns = (): string[] => {
  const userQ = searchQuery.value.trim()
  if (userQ) return [userQ]
  if (isTypeScanActive.value) {
    return TYPE_SCAN_PATTERNS[typeFilter.value] || []
  }
  return []
}

const fetchRecursiveSearch = async () => {
  const patterns = resolveRecursiveSearchPatterns()
  if (!patterns.length || !isRecursiveListingActive.value) {
    recursiveSearchSeq += 1
    searchLoading.value = false
    recursiveSearchResults.value = []
    searchTruncated.value = false
    return
  }

  const reqSeq = ++recursiveSearchSeq
  searchLoading.value = true
  try {
    const merged = new Map<string, any>()
    let truncated = false
    for (const q of patterns) {
      const searchParams: Record<string, any> = {
        q,
        path: resolveSearchPathParam(),
        max_results: 80,
      }
      if (showHidden.value) searchParams.show_hidden = true
      const res = await axios.get('/api/v1/chat/fs/search', {
        params: searchParams,
      })
      if (reqSeq !== recursiveSearchSeq) return
      if (res.data?.data) {
        for (const item of res.data.data.items || []) {
          merged.set(item.path, item)
        }
        if (res.data.data.truncated) truncated = true
      }
    }
    if (reqSeq !== recursiveSearchSeq) return
    recursiveSearchResults.value = Array.from(merged.values())
    searchTruncated.value = truncated
  } catch (error) {
    if (reqSeq !== recursiveSearchSeq) return
    console.error('Failed to search files:', error)
    recursiveSearchResults.value = []
    showToast('搜索失败，请稍后重试', 'error')
  } finally {
    if (reqSeq === recursiveSearchSeq) searchLoading.value = false
  }
}

const scheduleRecursiveSearch = (delay = 200) => {
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer)
  searchDebounceTimer = setTimeout(fetchRecursiveSearch, delay)
}

watch(searchQuery, () => {
  selectedItem.value = null
  resetBatchSelection()
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer)

  if (!searchQuery.value.trim() && !isTypeScanActive.value) {
    recursiveSearchSeq += 1
    searchLoading.value = false
    recursiveSearchResults.value = []
    searchTruncated.value = false
    return
  }

  if (isRecursiveListingActive.value) {
    scheduleRecursiveSearch(300)
  } else {
    recursiveSearchResults.value = []
    searchTruncated.value = false
  }
})

watch(includeSubdirs, () => {
  selectedItem.value = null
  if (isTypeScanActive.value) return
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer)
  if (searchQuery.value.trim() && includeSubdirs.value) {
    scheduleRecursiveSearch(200)
  } else {
    recursiveSearchResults.value = []
    searchTruncated.value = false
  }
})

watch(typeFilter, () => {
  selectedItem.value = null
  resetBatchSelection()
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer)
  if (isTypeScanActive.value || (searchQuery.value.trim() && includeSubdirs.value)) {
    scheduleRecursiveSearch(150)
  } else if (!searchQuery.value.trim()) {
    recursiveSearchResults.value = []
    searchTruncated.value = false
  }
})

const itemMatchesTypeFilter = (item: { name: string; is_dir: boolean }) => {
  if (typeFilter.value === 'all') return true
  const visual = getItemVisual(item)
  if (typeFilter.value === 'folder') return item.is_dir
  if (item.is_dir) {
    if (isRecursiveListingActive.value) return false
    return false
  }
  if (typeFilter.value === 'markdown') return visual.ext === 'md'
  if (typeFilter.value === 'html') return visual.ext === 'html' || visual.ext === 'htm'
  if (typeFilter.value === 'document') {
    return visual.category === 'document' && visual.ext !== 'md'
  }
  return visual.category === typeFilter.value
}

const baseDisplayItems = computed(() => {
  if (isRecursiveListingActive.value) return recursiveSearchResults.value
  if (isSearchActive.value) return filteredCurrentItems.value
  return items.value
})

const displayItems = computed(() => baseDisplayItems.value.filter(itemMatchesTypeFilter))

type SortKey = 'name' | 'type' | 'size' | 'mtime'
const sortKey = ref<SortKey>('type')
const sortDir = ref<'asc' | 'desc'>('asc')

const toggleSort = (key: SortKey) => {
  if (sortKey.value === key) {
    sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
  } else {
    sortKey.value = key
    sortDir.value = key === 'size' || key === 'mtime' ? 'desc' : 'asc'
  }
}

/** 仅当前排序列显示 ↑/↓，未激活列不显示静态 ↕ */
const activeSortArrow = (key: SortKey) => {
  if (sortKey.value !== key) return ''
  return sortDir.value === 'asc' ? '↑' : '↓'
}

const sortedDisplayItems = computed(() => {
  const list = [...displayItems.value]
  const dir = sortDir.value === 'asc' ? 1 : -1

  list.sort((a, b) => {
    let cmp = 0
    switch (sortKey.value) {
      case 'name':
        if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
        cmp = a.name.localeCompare(b.name, 'zh-CN', { sensitivity: 'base', numeric: true })
        break
      case 'type': {
        if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
        const va = getItemVisual(a)
        const vb = getItemVisual(b)
        cmp = va.label.localeCompare(vb.label, 'zh-CN', { sensitivity: 'base' })
          || va.ext.localeCompare(vb.ext)
        break
      }
      case 'size':
        if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
        cmp = (a.size || 0) - (b.size || 0)
        break
      case 'mtime':
        cmp = (a.mtime || 0) - (b.mtime || 0)
        break
    }
    return cmp * dir
  })
  return list
})

/**
 * 全选的作用范围＝当前列表（搜索/类型筛选 + 排序后）的全部条目。
 *
 * 与「批量挂载」的取数保持一致：两个批量动作看到的集合必须是同一个，
 * 否则用户会以为「全选后挂载」和「全选后删除」操作的是同一批文件。
 */
const batchSelectablePaths = computed(() => sortedDisplayItems.value.map((item) => item.path))
const batchSelectAllState = computed(() => selectAllState(batchSelectablePaths.value, selectedPaths.value))
/** 只统计仍在当前列表内的勾选，避免跨目录残留路径虚增计数 */
const batchSelectedItems = computed(() =>
  sortedDisplayItems.value.filter((item) => selectedPaths.value.has(item.path)),
)

const toggleSelectAllItems = () => {
  selectedPaths.value = toggleSelectAllPaths(batchSelectablePaths.value, selectedPaths.value)
}

const displayEmptyHint = computed(() => {
  if (isRecursiveListingActive.value && searchLoading.value) return ''
  if (isTypeScanActive.value) return '未找到符合类型筛选的文件'
  if (isTypeFilterActive.value && !isSearchActive.value) return '当前目录下没有符合类型筛选的项'
  if (!isSearchActive.value && !isTypeFilterActive.value) return '暂无子文件或子目录'
  if (isTypeFilterActive.value) return '未找到符合搜索与类型筛选的文件'
  return '未找到匹配的文件或目录'
})

const paginatedDisplayItems = computed(() => {
  const end = listPage.value * LIST_PAGE_SIZE
  return sortedDisplayItems.value.slice(0, end)
})

const hasMoreListItems = computed(() => paginatedDisplayItems.value.length < sortedDisplayItems.value.length)

const loadMoreListItems = () => {
  if (hasMoreListItems.value) listPage.value += 1
}

watch([displayItems, sortKey, sortDir], () => {
  listPage.value = 1
})

watch([includeSubdirs, typeFilter, showHidden], () => {
  if (!hydratingBrowserPrefs) saveBrowserPrefs()
})

watch(showHidden, () => {
  if (skipNextShowHiddenRefresh) {
    skipNextShowHiddenRefresh = false
    return
  }
  // 抽屉未打开且未钉住时（如 setup 阶段回填 browser-prefs），不要后台偷发 /list 请求
  if (!modelValue.value && !pinned.value) return
  // 双边同步刷新：在个人区切开关后切回已进过的团队空间（或反之）不会残留旧缓存
  if (activeTeamTarget.value) {
    void loadTeamDir(activeTeamTarget.value)
  }
  if (currentPath.value || isRoot.value) {
    // fetchDirectory(preserveSearch: true) 内部会在递归搜索/类型筛选激活时自动重跑 fetchRecursiveSearch，
    // 这里不再重复调用，避免切换隐藏文件时双发 /search 请求。
    void fetchDirectory(currentPath.value, { preserveSearch: true })
  }
})

watch(showTypeFilter, (show) => {
  try {
    localStorage.setItem(SHOW_TYPE_FILTER_KEY, show ? '1' : '0')
  } catch { /* ignore */ }
  if (!show && typeFilter.value !== 'all') {
    typeFilter.value = 'all'
  }
})

const setTypeFilter = (key: TypeFilterKey) => {
  typeFilter.value = key
  saveBrowserPrefs()
}

const activeTypeFilterLabel = computed(() => {
  const opt = TYPE_FILTER_OPTIONS.find((o) => o.key === typeFilter.value)
  return opt?.label || '全部'
})

const getItemLocationHint = (itemPath: string) => {
  const parent = itemPath.split('/').slice(0, -1).join('/')
  if (!parent || parent === currentPath.value) return ''
  const base = baseDir.value || currentPath.value
  const rel = parent.startsWith(base) ? parent.slice(base.length).replace(/^\//, '') : parent
  return rel || parent.split('/').pop() || ''
}

const normalizeFsPathForCompare = (path: string) => path.replace(/\\/g, '/').replace(/\/+$/, '')

const trashDirPath = computed(() => (userWorkspaceRoot.value ? `${userWorkspaceRoot.value}/.trash` : ''))
/**
 * 当前正在浏览的**哪个**回收站。
 *
 * 管理员能浏览他人工作区与团队空间的 `.trash`，但 `empty-trash` 不传 path 时清的是
 * **请求者自己**的回收站——在别人的回收站里点「清空」，永久删掉的是自己删过的文件
 * （review C12）。所以必须把当前路径所属的回收站根显式传下去。
 */
const activeTrashRootPath = computed(() => {
  const fromCurrent = extractTrashRootPath(currentPath.value)
  if (fromCurrent) return fromCurrent
  return isTrashPath(currentPath.value || '') ? trashDirPath.value : ''
})

const isTrashPath = (path: string) => Boolean(extractTrashRootPath(path))

const isTrashView = computed(() => isTrashPath(currentPath.value))

const displayItemName = (item: { name: string; path: string; is_dir: boolean }) => {
  if (item.name === '.trash' || isTrashRootItem(item)) {
    return '回收站'
  }
  return item.name
}

const formatTrashItemName = (name: string) => {
  const match = name.match(/^\d+_[a-f0-9]{8}_(.+)$/)
  return match?.[1] || name
}

const resolveItemDisplayName = (item: { name: string; path: string; is_dir: boolean }) => {
  if (isUserSessionsContainerItem(item)) return '会话目录'
  return isTrashView.value ? formatTrashItemName(item.name) : displayItemName(item)
}

const isTrashRootItem = (item: { path: string; name: string; is_dir: boolean }) => (
  isTrashRootEntry(item, userWorkspaceRoot.value)
)

const isTrashListItem = (item: { path: string; name: string; is_dir: boolean }) => (
  isTrashPath(item.path) && !isTrashRootItem(item)
)

const isHiddenEntry = (item: { path?: string; name?: string; is_dir?: boolean }) => {
  if (isTrashView.value) return false
  if (isTrashRootItem({ path: item.path || '', name: item.name || '', is_dir: Boolean(item.is_dir) })) return false
  return String(item?.name || '').startsWith('.')
}

const isHiddenTeamEntry = (item: { name?: string }) => {
  const name = String(item?.name || '')
  return name.startsWith('.') && name.toLowerCase() !== '.trash'
}

const USER_WORKSPACE_RESERVED_DIRS = new Set(['docs', 'uploads', 'sandbox', '.trash', 'skills', 'sessions'])
const SESSION_DIR_NAME_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

const isSessionDirName = (name: string) => (
  SESSION_DIR_NAME_RE.test(name) || name.startsWith('conv_')
)

const isUserSessionsContainerItem = (item: { name: string; path: string; is_dir: boolean }) => {
  if (!item.is_dir || item.name !== 'sessions') return false
  const root = userWorkspaceRoot.value
  if (!root || !item.path) return false
  const norm = normalizeFsPathForCompare(item.path)
  const rootNorm = normalizeFsPathForCompare(root)
  if (!norm.startsWith(`${rootNorm}/`)) return false
  const relative = norm.slice(rootNorm.length + 1)
  return relative === 'sessions'
}

const isSessionDirItem = (item: { name: string; path: string; is_dir: boolean }) => {
  if (!item.is_dir) return false
  if (isUserSessionsContainerItem(item)) return true
  const root = userWorkspaceRoot.value
  if (!root || !item.path) return false
  const norm = normalizeFsPathForCompare(item.path)
  const rootNorm = normalizeFsPathForCompare(root)
  if (!norm.startsWith(`${rootNorm}/`)) return false
  const relative = norm.slice(rootNorm.length + 1)
  const parts = relative.split('/')
  const sessionName = parts[1]
  if (parts.length === 2 && parts[0] === 'sessions' && sessionName && isSessionDirName(sessionName)) {
    return true
  }
  if (parts.length === 1 && !USER_WORKSPACE_RESERVED_DIRS.has(item.name)) {
    return isSessionDirName(item.name)
  }
  return false
}

const isPathInUserWorkspace = (path: string) => {
  const root = userWorkspaceRoot.value
  if (!root || !path) return false
  const norm = normalizeFsPathForCompare(path)
  const rootNorm = normalizeFsPathForCompare(root)
  return norm === rootNorm || norm.startsWith(`${rootNorm}/`)
}

/**
 * 公共条目判定：委托给 `isPublicWorkspaceItem`，与管理页（WorkspaceManage）同口径。
 * 「管理员删公共目录 = 永久删除」有两个使用方，各内联一份判定就会分叉，别在这里重写。
 */
const isPublicItem = (item?: { path?: string; is_public?: boolean; is_user_workspace?: boolean; is_dir?: boolean } | null) =>
  isPublicWorkspaceItem(item, userWorkspaceRoot.value)

const canCreateInPath = (parentPath: string) => {
  if (isAdminScope.value && currentPathWritable.value && !isTrashPath(parentPath)) return true
  return isPathInUserWorkspace(parentPath) && !isTrashPath(parentPath)
}

const canUseCreateMenu = computed(
  () => !isRecursiveListingActive.value && !loading.value && !searchLoading.value,
)

type WorkspaceItemLike = {
  path: string
  name: string
  is_dir: boolean
  is_public?: boolean
  is_user_workspace?: boolean
  size?: number
  mtime?: number
  /**
   * 团队空间条目所属的空间 id（后端下发）。
   *
   * 本抽屉里它是「团队文件」的权威标记：菜单据此给「历史版本」入口与团队专门的
   * 分享提示。判定只认这个字段，不用路径前缀或只读位反推（规格 §8）。
   */
  team_space_id?: string | null
  /** 团队条目的内容级权限：read / write / null（仅可进入） */
  my_permission?: string | null
  /** 资源标识：team/<space_id>/<rel> 用于取团队分享的相对路径 */
  ref?: string | null
}

type WorkspaceActionMenuState = {
  ctx: WorkspaceMenuContext
  anchor: { x: number; y: number }
  parentPath: string
  item?: WorkspaceItemLike
  source: 'row' | 'context'
}

const actionMenu = ref<WorkspaceActionMenuState | null>(null)
const actionMenuEntries = computed(() =>
  actionMenu.value ? buildWorkspaceActionEntries(actionMenu.value.ctx) : [],
)

const closeActionMenu = () => {
  actionMenu.value = null
}

/** 把一条文件记录翻译成纯函数需要的场景描述（⋮ 与右键共用同一套判定）。 */
const buildItemMenuContext = (item: WorkspaceItemLike): WorkspaceMenuContext => {
  const target: WorkspaceActionTarget = {
    name: resolveItemDisplayName(item),
    path: item.path,
    isDir: !!item.is_dir,
    isPreviewable: item.is_dir ? undefined : canPreviewWorkspaceFile(item.name),
  }
  // 场景判定收敛到纯函数模块（管理页行操作复用同一份），这里只提供上下文
  return buildWorkspaceItemMenuContext({
    item,
    target,
    userWorkspaceRoot: userWorkspaceRoot.value,
    isAdminScope: isAdminScope.value,
    isTrashRoot: isTrashRootItem(item),
    inTrash: isTrashListItem(item),
    isSystemProtected: isSystemProtectedDir(item),
    canManage: canManageItem(item),
    // 团队条目的 `team_space_id` 必须透传：少了它，「历史版本」入口根本不出现（那正是
    // 团队文件唯一的版本出口），分享也会退回「只能分享本人工作区的文件」这种非团队文案。
    // 分享是否可点看 item.my_permission（read / write 即可，由 builder 取 item 上的字段）。
    teamSpaceId: item.team_space_id ?? null,
  })
}

const openContextMenu = (
  event: MouseEvent,
  parentPath: string,
  item?: WorkspaceItemLike,
) => {
  if (!canUseCreateMenu.value && !item) return
  const ctx: WorkspaceMenuContext = item
    ? buildItemMenuContext(item)
    : { scene: 'empty-area', canCreateHere: canCreateInPath(parentPath) }
  // 「能不能开菜单」与「菜单里有几项」用同一个判定，行内 ⋮ 和右键才不会一个能开一个不能
  if (!buildWorkspaceActionEntries(ctx).length) return
  if (typeof event.preventDefault === 'function') event.preventDefault()
  if (typeof event.stopPropagation === 'function') event.stopPropagation()
  actionMenu.value = {
    ctx,
    anchor: { x: event.clientX, y: event.clientY },
    parentPath,
    item,
    source: 'context',
  }
}

const handleListContextMenu = (event: MouseEvent) => {
  if (!currentPath.value || !currentPathWritable.value) return
  openContextMenu(event, currentPath.value)
}

const handleItemContextMenu = (event: MouseEvent, item: WorkspaceItemLike) => {
  const parentPath = item.is_dir ? item.path : currentPath.value
  if (!parentPath) return
  openContextMenu(event, parentPath, item)
}

const isRowActionMenuOpen = (item: { path: string }) =>
  actionMenu.value?.source === 'row' && actionMenu.value.item?.path === item.path

/** 行尾 ⋮：锚在按钮左下角，再由菜单组件按视口夹取/翻转。 */
const toggleRowActionMenu = (event: MouseEvent, item: WorkspaceItemLike) => {
  event.stopPropagation()
  if (actionMenu.value?.source === 'row' && actionMenu.value.item?.path === item.path) {
    closeActionMenu()
    return
  }
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  actionMenu.value = {
    ctx: buildItemMenuContext(item),
    anchor: { x: rect.left, y: rect.bottom + 4 },
    parentPath: item.is_dir ? item.path : currentPath.value,
    item,
    source: 'row',
  }
}

/** 菜单项 key → 既有动作函数。菜单项由纯函数生成，这里只做派发。 */
const runWorkspaceAction = (key: WorkspaceActionKey) => {
  const state = actionMenu.value
  if (!state) return
  const item = state.item
  const parentPath = state.parentPath
  closeActionMenu()

  switch (key) {
    case 'preview':
      if (item) previewItem(item)
      break
    case 'download':
      if (item) void downloadItem(item)
      break
    case 'share':
      if (item) openShareDialog(item)
      break
    case 'copy-and-share':
      if (item) void copyAndShare(item)
      break
    case 'extract':
      if (item) openExtractDialog(item)
      break
    case 'file-versions':
      if (item) openVersionDrawer(item)
      break
    case 'copy-path':
      if (item) void copyItemPath(item.path)
      break
    case 'mount':
      if (item) mountItemToSession(item)
      break
    case 'open-dir':
      if (item) void fetchDirectory(item.path)
      break
    case 'rename':
      if (item) startRenameEntry(item)
      break
    case 'delete':
      if (item) confirmDeleteEntry(item)
      break
    case 'purge':
      if (item) confirmPurgeEntry(item)
      break
    case 'restore':
      if (item) void restoreTrashItem(item)
      break
    case 'empty-trash':
      confirmEmptyTrash(item?.path)
      break
    case 'create-file':
      startCreateEntry('file', parentPath)
      break
    case 'create-dir':
      startCreateEntry('dir', parentPath)
      break
    case 'upload':
      openUploadPicker(parentPath)
      break
    case 'header':
    default:
      break
  }
}

// ---------------------------------------------------------------------------
// 团队文件历史版本（review H15：菜单里有「历史版本」，但 switch 漏了这个分支、
// 也没挂载 FileVersionDrawer，点下去什么都不会发生——一个纯死按钮）
// ---------------------------------------------------------------------------
const versionTarget = ref<{ path: string; name: string; canRestore: boolean } | null>(null)
const versionDrawerOpen = ref(false)

const openVersionDrawer = (item: { path: string; name: string; is_dir?: boolean; team_space_id?: string | null; my_permission?: string | null }) => {
  if (!item.team_space_id || item.is_dir) return
  versionTarget.value = {
    path: item.path,
    name: item.name,
    // 回滚是一次覆盖写：只读成员能看历史，但不该看到回滚按钮（后端也会拦）
    canRestore: item.my_permission === 'write',
  }
  versionDrawerOpen.value = true
}

const closeVersionDrawer = () => {
  versionDrawerOpen.value = false
  versionTarget.value = null
}

const onVersionRestored = async () => {
  // 团队文件的列表由 `teamItems` 承载，刷个人通道（`fetchDirectory`）等于没刷：
  // 兼容 path 形态（`teamRef === ''`）时回退到 `teamCurrentPath`（`activeTeamTarget`）。
  if (scopeTab.value === 'team' && activeTeamTarget.value) {
    await loadTeamDir(activeTeamTarget.value)
  } else {
    await fetchDirectory(currentPath.value, { preserveSearch: true })
  }
  showToast('已回滚到所选版本（回滚前的内容也保留了，可再退回）', 'success')
}

const startCreateEntry = (kind: 'file' | 'dir', parentPath: string) => {
  createDialog.value = {
    kind,
    parentPath,
    name: kind === 'file' ? '未命名.md' : '新建文件夹',
  }
  closeActionMenu()
}

/** 压缩包名去后缀：与后端 archive_stem 保持同一套后缀，避免默认文件夹名不一致。 */
const ARCHIVE_SUFFIXES = ['.tar.gz', '.tgz', '.tar', '.zip']
const archiveStem = (name: string) => {
  const lower = name.toLowerCase()
  const suffix = ARCHIVE_SUFFIXES.find((item) => lower.endsWith(item))
  return suffix ? name.slice(0, name.length - suffix.length) : name.replace(/\.[^.]+$/, '')
}

const openExtractDialog = (item: WorkspaceItemLike) => {
  extractDialog.value = {
    item,
    parentPath: currentPath.value,
    defaultName: archiveStem(resolveItemDisplayName(item)),
  }
  closeActionMenu()
}

const closeExtractDialog = () => {
  if (extractSubmitting.value) return
  extractDialog.value = null
}

const submitExtract = async (payload: { parentPath: string; name: string }) => {
  const state = extractDialog.value
  if (!state || extractSubmitting.value) return
  extractSubmitting.value = true
  try {
    const res = await extractWorkspaceArchive({
      archivePath: state.item.path,
      targetDir: payload.parentPath,
      subdir: payload.name,
    })
    const data = res.data?.data
    const count = Number(data?.file_count ?? 0)
    showToast(`已解压 ${count} 个文件到 ${data?.path || payload.parentPath}`, 'success')
    extractDialog.value = null
    await fetchDirectory(currentPath.value, { preserveSearch: true })
  } catch (error: any) {
    showToast(error?.response?.data?.detail || '解压失败，请稍后重试', 'error')
  } finally {
    extractSubmitting.value = false
  }
}

const cancelCreateEntry = () => {
  createDialog.value = null
}

const submitCreateEntry = async () => {
  if (!createDialog.value || createSubmitting.value) return
  const { kind, parentPath, name } = createDialog.value
  const trimmed = name.trim()
  if (!trimmed) {
    showToast('请输入名称', 'error')
    return
  }

  createSubmitting.value = true
  try {
    const res = await createWorkspaceEntry({
      parentPath,
      name: trimmed,
      kind,
      content: kind === 'file' ? '' : undefined,
    })
    const created = res.data?.data
    if (trimmed.startsWith('.') && !showHidden.value) {
      skipNextShowHiddenRefresh = true
      showHidden.value = true
      showToast(kind === 'file' ? '隐藏文件已创建，已自动开启显示隐藏文件' : '隐藏文件夹已创建，已自动开启显示隐藏文件', 'success')
    } else {
      showToast(kind === 'file' ? '文件已创建' : '文件夹已创建', 'success')
    }
    createDialog.value = null

    const refreshPath = normalizeFsPathForCompare(currentPath.value) === normalizeFsPathForCompare(parentPath)
      ? parentPath
      : currentPath.value
    await fetchDirectory(refreshPath, { preserveSearch: true })

    if (created && kind === 'file') {
      selectedItem.value = {
        path: created.path,
        name: created.name,
        is_dir: false,
        size: created.size ?? 0,
      }
    }
  } catch (error: any) {
    const detail = error?.response?.data?.detail || error?.response?.data?.message
    showToast(detail || '创建失败，请稍后重试', 'error')
  } finally {
    createSubmitting.value = false
  }
}

/**
 * 目录加载的请求序号（review H17）。
 *
 * 抽屉里「点目录 / 点最近文件 / 面包屑回退 / 团队 tab 切空间」都是异步的，慢请求回来时
 * 用户可能已经在看别的目录了：没有序号守卫，旧响应会把 `currentPath` 与 `items` 整体改写回
 * 上一个目录，表现为「越点越乱、文件列表对不上路径」。
 */
let directoryRequestSeq = 0

const fetchDirectory = async (pathUrl: string = '', options?: { preserveSearch?: boolean }) => {
  // 目标目录变了：旧的勾选已不在列表内，留着会让批量删除误伤其它目录的条目
  if (normalizeFsPathForCompare(pathUrl || '') !== normalizeFsPathForCompare(currentPath.value)) {
    resetBatchSelection()
  }
  loading.value = true
  selectedItem.value = null
  closeActionMenu()
  closeRecentFilesMenu()
  if (!options?.preserveSearch) {
    resetSearchState()
  }
  const requestSeq = ++directoryRequestSeq
  try {
    const listParams: Record<string, any> = { path: pathUrl }
    if (showHidden.value) listParams.show_hidden = true
    const res = await axios.get('/api/v1/chat/fs/list', {
      params: listParams,
    })
    // 过期响应直接丢弃：连 `loading` 都不要碰，避免把新请求的 loading 提前关掉
    if (requestSeq !== directoryRequestSeq) return
    if (res.data?.data) {
      const data = res.data.data
      currentPath.value = data.current_path
      parentPath.value = data.parent_path
      isRoot.value = data.is_root
      isVirtualRoot.value = !!data.is_virtual_root
      scope.value = data.scope === 'admin_all' ? 'admin_all' : 'user_scoped'
      hiddenCount.value = typeof data.hidden_count === 'number' ? data.hidden_count : 0
      // 虚拟根里的 `team` 是**内部根**（`get_allowed_fs_roots()` 追加的团队根，规格 §7）：
      // 名字不可读，点进去是一串 slug。本抽屉已用上方的「团队空间」tab 正经承载这块内容，
      // 留着它就是同一份内容两个入口、还顺带把 slug 露给用户。判据与 `@` 文件选择器
      // 共用 `@/utils/workspaceTeamRoot`，两处口径不会分叉。
      const listed = Array.isArray(data.items) ? data.items : []
      // 只在**虚拟根**里摘掉 `team`：那里它是 `get_allowed_fs_roots()` 追加的内部根
      // （名字不可读、点进去是一串 slug），而抽屉已经用「团队空间」tab 正经承载这块内容。
      // 管理员浏览 `data` 根时列出来的 `team` 是**普通目录**，那是他排查违规空间数据的
      // 唯一入口，摘掉等于把管理路径也一起藏了。
      items.value = data.is_virtual_root
        ? listed.filter((item: any) => !isTeamRootEntry(item))
        : listed
      currentPathWritable.value = !!data.writable
      if (data.user_workspace_root) {
        userWorkspaceRoot.value = data.user_workspace_root
        emit('workspace-root-change', data.user_workspace_root)
      }
      if (data.is_root && !baseDir.value) {
        baseDir.value = data.current_path
      }
      // 处于类型筛选或含子目录搜索时，渲染源是 recursiveSearchResults：
      // 删除/重命名/上传/解压等刷新必须同步重跑递归搜索，避免已删条目残留在列表里点出 404。
      if (options?.preserveSearch && isRecursiveListingActive.value) {
        void fetchRecursiveSearch()
      }
    }
  } catch (error) {
    // 过期请求的失败同样不该弹提示（那是「上一次操作」的错误，用户已经走开了）
    if (requestSeq !== directoryRequestSeq) return
    console.error('Failed to fetch file system:', error)
    showToast('安全越权拦截或读取目录失败，请重试', 'error')
  } finally {
    if (requestSeq === directoryRequestSeq) loading.value = false
  }
}

/* ─────────────────────────── 团队空间（tab 内浏览） ───────────────────────────
 *
 * 为什么团队空间单独一套状态，而不是塞进上面的 currentPath/items：
 *
 * 1. 两个根不同（本人工作区 vs `data/team/<slug>`），上面那一套的每一处判定
 *    （`breadcrumbs` 的根拼接、`canCreateInPath` 的"本人工作区"判定、回收站语义）
 *    都以 `userWorkspaceRoot` 为前提，硬套会算错。
 * 2. 团队空间用 `ref` 寻址（`team/<space_id>/<rel>`），不推导服务器绝对路径——
 *    抽屉虽然不是地址栏持有者，但没必要把 `/app/data/team/<slug>` 写进请求日志。
 * 3. 浏览能力也不同：团队目录的写权限是**逐目录**算的（深层可收窄），
 *    所以「能不能上传」要跟着当前目录的 `my_permission` 走，而不是跟 tab 走。
 *
 * 本步只做「看得到 + 能浏览 + 能预览/下载」。上传、授权、复制到我的目录属于第二步。
 */
const scopeTab = ref<'mine' | 'team'>('mine')
const teamSpaces = ref<TeamSpace[]>([])
const teamSpacesLoaded = ref(false)
const teamLoadingSpaces = ref(false)
/** 已进入的空间 id；为空表示停在「空间列表」这一层。 */
const activeTeamSpaceId = ref('')
/** 当前目录的 ref：`team/<space_id>` 或 `team/<space_id>/<rel>`。 */
const teamRef = ref('')
const teamItems = ref<Array<{ name: string; path: string; ref?: string | null; is_dir: boolean; size?: number; mtime?: number; my_permission?: string | null }>>([])
const teamLoading = ref(false)
/** 当前目录是否可写（后端 `writable`，已按 ACL 算好）。 */
const teamWritable = ref(false)
/**
 * 团队 tab 当前目录的**绝对路径**（后端 `/fs/list` 的 `current_path`）。
 *
 * path 形态（`build_ref` 返回 null：管理员浏览未授权子目录）下 `teamRef` 是空串，
 * 没有这个值就既补不出 ref、也算不出「授权此目录」的相对路径（review P1 复核）。
 */
const teamCurrentPath = ref('')
/** 当前团队目录寻址目标：优先 ref，path 形态（`teamRef === ''`）时回退绝对路径。 */
const activeTeamTarget = computed(() => teamRef.value || teamCurrentPath.value)

/** 没有任何团队空间时整行 tab 不出现——不给一个点进去是空列表的入口。 */
const showScopeTabs = computed(() => teamSpaces.value.length > 0)
const enabledTeamSpaces = computed(() => teamSpaces.value.filter((space) => space.status !== 0))
const isTeamSpaceDisabled = (space: TeamSpace) => space.status === 0
const teamInSpace = computed(() => Boolean(activeTeamSpaceId.value))
const activeTeamSpace = computed(
  () => teamSpaces.value.find((space) => space.id === activeTeamSpaceId.value) || null,
)

let teamSpacesLoadSeq = 0
const loadTeamSpaces = async (force = false) => {
  if (teamSpacesLoaded.value && !force) return
  const seq = ++teamSpacesLoadSeq
  teamLoadingSpaces.value = true
  try {
    const spaces = await listTeamSpaces()
    if (seq !== teamSpacesLoadSeq) return
    teamSpaces.value = spaces
    teamSpacesLoaded.value = true
  } catch (error) {
    if (seq !== teamSpacesLoadSeq) return
    console.error('Failed to load team spaces:', error)
    teamSpaces.value = []
    // 失败必须复位「已加载」标记：抽屉在 EmbedChat / AgentDebug 里是**常挂载**的
    // （关闭只是 v-model 隐藏，组件不重建），不复位的话下一次 `loadTeamSpaces()`
    // （非 force）会在第一行短路返回，列表永远是空、`showScopeTabs` 永远为假——
    // 团队 tab 这一整行就再也不会出现，只能刷新整个页面。
    teamSpacesLoaded.value = false
    showToast('团队空间列表加载失败', 'error')
  } finally {
    if (seq === teamSpacesLoadSeq) teamLoadingSpaces.value = false
  }
}

/**
 * 切换到团队 tab。
 *
 * 只有一个空间时**直接落地到该空间**：用户点一次 tab 就到目录，不用再点一次列表。
 * 多空间时才停在列表；已经进过某个空间则回到那个空间（切 tab 不该丢上下文）。
 */
const switchScope = async (tab: 'mine' | 'team') => {
  scopeTab.value = tab
  if (tab !== 'team') return
  // 强制刷新：空间可能刚被收回授权或被删除，进去时以服务端为准
  await loadTeamSpaces(true)
  // 快速切回「我的空间」时丢弃过期回调，避免后台覆盖团队状态或弹无关错误
  if (scopeTab.value !== 'team') return
  // 列表空了（授权被收回 / 全部停用 / 这次刷新失败）就必须退回「我的空间」：
  // tab 行由 `showScopeTabs`（= 列表长度）控制，列表一空整行 tab 会卸载；此时若
  // `scopeTab` 还停在 'team'，「我的空间」面板被 v-show 藏起来又没有 tab 可点，
  // 用户就被困在一个只剩「你还没有可访问的团队空间」的面板里，只能关抽屉重开。
  if (!teamSpaces.value.length) {
    // 只改 `scopeTab` 不够：`activeTeamSpaceId` / `teamRef` / `teamItems` 会原样留着，
    // 等列表恢复后再进团队 tab，就会落在「没有空间名的面包屑 + 上一轮的条目」这种
    // 半残状态（`activeTeamSpace` 为 null 但 `teamInSpace` 为 true）。
    backToSpaceList()
    scopeTab.value = 'mine'
    return
  }
  // 当前所在空间已不在列表里或已停用（被删除 / 停用 / 收回授权）：同样回到空间列表，别停在失效空间里
  if (teamInSpace.value && (!activeTeamSpace.value || activeTeamSpace.value.status === 0)) {
    backToSpaceList()
  }
  if (teamInSpace.value && activeTeamSpace.value) {
    await loadTeamDir(activeTeamTarget.value || `team/${activeTeamSpaceId.value}`)
    return
  }
  const only = enabledTeamSpaces.value.length === 1 ? enabledTeamSpaces.value[0] : undefined
  if (only) {
    await openTeamSpace(only)
  }
}

/* ── 第二步：团队空间内的写操作与行菜单 ──
 *
 * 上传/新建走 `parent_ref`（不是 `parent_path`）：团队空间用 ref 寻址，
 * 不必推导服务器绝对路径。写权限由后端按当前目录的 ACL 再判一次，
 * 前端只是提前把按钮收起来（点了才 403 是最差的体验）。
 */
type TeamItem = {
  name: string
  path: string
  ref?: string | null
  is_dir: boolean
  size?: number
  mtime?: number
  my_permission?: string | null
}

const teamUploadInputRef = ref<HTMLInputElement | null>(null)
const teamUploading = ref(false)
/** 团队上传进度：`done / total`（含失败），供按钮文案显示「上传中 3/12」。 */
const teamUploadProgress = ref<{ done: number; total: number }>({ done: 0, total: 0 })
/**
 * 团队上传的并发上限。
 *
 * 抽屉团队上传原来是纯串行 `for` 循环：一个 40 张图的文件夹要等 40 个来回，
 * 且中途没有任何进度可看（review H15-②）。这里改成固定并发池——不必引入完整上传队列
 * 就能拿到「并发 + 进度 + 失败不中断」，取消/重试仍走后续队列化改造。
 */
const TEAM_UPLOAD_CONCURRENCY = 3
/**
 * 团队上传的取消句柄：一批上传共享一个 `AbortController`。
 *
 * 抽屉的团队通道还没接入完整上传队列引擎，但「传错目录还得等 40 个请求跑完」
 * 是最难受的一点，所以先补最小可用的取消（review H15-②）。
 */
let teamUploadAbort: AbortController | null = null
/** 抽屉实例已卸载：团队上传在卸载 abort 后不再刷新目录或弹跨页 toast。 */
let drawerUnmounted = false
const teamUploadCanceled = ref(false)

const cancelTeamUpload = () => {
  if (!teamUploadAbort || !teamUploading.value) return
  teamUploadCanceled.value = true
  teamUploadAbort.abort()
}

const openTeamUploadPicker = () => {
  if (!teamWritable.value) {
    showToast('当前目录为只读，无法上传', 'info')
    return
  }
  teamUploadInputRef.value?.click()
}

const onTeamUploadPicked = async (event: Event) => {
  const input = event.target as HTMLInputElement
  const rawFiles = Array.from(input.files || [])
  // 读取完立刻清空 input，避免任意 early return 后再选同一个文件不触发 change
  input.value = ''
  if (!rawFiles.length) return
  if (teamUploading.value) {
    showToast('当前团队目录正在上传中，请稍候或先取消当前批次', 'info')
    return
  }
  let files = rawFiles
  if (uploadMaxBytes.value > 0) {
    const oversized = rawFiles.filter((file) => file.size > uploadMaxBytes.value)
    if (oversized.length > 0) {
      files = rawFiles.filter((file) => file.size <= uploadMaxBytes.value)
      showToast(
        `${oversized.length} 个文件超过单文件上传上限（${formatBytes(uploadMaxBytes.value)}），已跳过`,
        'warning',
      )
      if (!files.length) return
    }
  }
  // 提前占锁：防止在下方 await loadTeamDir(rebuilt) 期间用户再次选文件造成并发重入覆盖句柄
  teamUploading.value = true
  teamUploadProgress.value = { done: 0, total: files.length }
  teamUploadAbort = new AbortController()
  teamUploadCanceled.value = false
  const signal = teamUploadAbort.signal
  let succeeded = 0
  let failed = 0
  let canceled = 0
  const renamed: Array<{ original: string; stored: string }> = []
  let uploadTarget = ''
  try {
    const target = teamRef.value
    if (!target) {
      // path 形态（管理员浏览未授权子目录、`build_ref` 返回 null）下 `teamRef` 是空串：
      // 按当前空间 + 相对路径补回一个 ref，若仍为空则直接走 parent_path 兜底
      const spaceId = activeTeamSpaceId.value
      if (spaceId) {
        const rel = teamRelPathFromView()
        const rebuilt = rel ? `team/${spaceId}/${rel}` : `team/${spaceId}`
        const expectedSeq = teamDirRequestSeq + 1
        const loaded = await loadTeamDir(rebuilt)
        if (signal.aborted) return
        if (!loaded) {
          // 仅在加载期间被用户切目录打断（teamDirRequestSeq 已推进）时提示已切换；
          // 接口失败时 loadTeamDir 已弹出真实错误 toast，不覆盖它。
          if (teamDirRequestSeq !== expectedSeq) {
            showToast('当前目录已切换，上传已取消', 'info')
          }
          return
        }
        if (!teamWritable.value) {
          showToast('当前目录为只读，无法上传', 'info')
          return
        }
      }
    }
    if (signal.aborted) return
    const uploadRef = teamRef.value
    const uploadPath = teamCurrentPath.value
    uploadTarget = uploadRef || uploadPath
    if (!uploadTarget) {
      showToast('当前位置不支持上传，请从团队空间根目录重新进入', 'warning')
      return
    }
    const pending = [...files]
    const workers = Array.from(
      { length: Math.min(TEAM_UPLOAD_CONCURRENCY, pending.length) },
      async () => {
        for (;;) {
          if (signal.aborted) return
          const file = pending.shift()
          if (!file) return
          const form = new FormData()
          if (file.name) form.append('file', file, file.name)
          else form.append('file', file)
          try {
            const res = await axios.post('/api/v1/chat/fs/upload', form, {
              params: uploadRef ? { parent_ref: uploadRef } : { parent_path: uploadPath },
              signal,
              timeout: 0,
            })
            const storedName = res.data?.data?.stored_name
            if (typeof storedName === 'string' && storedName && storedName !== file.name) {
              renamed.push({ original: file.name, stored: storedName })
            }
            succeeded += 1
          } catch (error: any) {
            if (signal.aborted || error?.code === 'ERR_CANCELED') {
              canceled += 1
              return
            }
            failed += 1
            // 单个文件失败不打断整批：其余文件继续传，最后统一汇总
            console.error('Team upload failed:', file.name, error)
          } finally {
            teamUploadProgress.value = {
              done: teamUploadProgress.value.done + 1,
              total: files.length,
            }
          }
        }
      },
    )
    await Promise.all(workers)
  } finally {
    teamUploading.value = false
    teamUploadProgress.value = { done: 0, total: 0 }
    teamUploadAbort = null
    // 仅在确有文件落盘成功且当前仍停在上传目标目录时刷新，避免取消或切目录后多余重拉
    if (!drawerUnmounted && succeeded > 0 && uploadTarget && activeTeamTarget.value === uploadTarget) {
      await loadTeamDir(uploadTarget)
    }
  }
  if (drawerUnmounted || !uploadTarget) return
  // 取消时队列里尚未出队的 pending 也要算入已取消，避免误报「已上传 N 个文件」
  const canceledCount = Math.max(canceled, files.length - succeeded - failed)
  if (failed > 0) {
    const parts: string[] = []
    if (succeeded > 0) parts.push(`${succeeded} 个成功`)
    parts.push(`${failed} 个失败`)
    if (canceledCount > 0) parts.push(`${canceledCount} 个已取消`)
    showToast(parts.join('，'), 'error')
  } else if (canceledCount > 0) {
    showToast(
      succeeded > 0
        ? `已上传 ${succeeded} 个文件，${canceledCount} 个已取消`
        : `已取消上传（${canceledCount} 个未完成）`,
      'info',
    )
  } else if (succeeded > 0) {
    if (renamed.length === 1) {
      showToast(`已上传（重名自动存为 ${renamed[0]!.stored}）`, 'success')
    } else if (renamed.length > 1) {
      showToast(`已上传 ${succeeded} 个文件（其中 ${renamed.length} 个重名已自动加后缀）`, 'success')
    } else {
      showToast(`已上传 ${succeeded} 个文件`, 'success')
    }
  }
}

const teamCreateDialog = ref<{ kind: 'file' | 'dir' } | null>(null)
const teamCreateName = ref('')
const teamCreateSubmitting = ref(false)

const openTeamCreate = (kind: 'file' | 'dir') => {
  if (!teamWritable.value) {
    showToast('当前目录为只读，无法新建', 'info')
    return
  }
  teamCreateName.value = kind === 'dir' ? '新建文件夹' : '新建文件.txt'
  teamCreateDialog.value = { kind }
}

const cancelTeamCreate = () => {
  if (teamCreateSubmitting.value) return
  teamCreateDialog.value = null
  teamCreateName.value = ''
}

const submitTeamCreate = async () => {
  const dialog = teamCreateDialog.value
  const name = teamCreateName.value.trim()
  if (!dialog || !name || teamCreateSubmitting.value) return
  const targetRef = teamRef.value
  const targetPath = teamCurrentPath.value
  const refreshTarget = targetRef || targetPath
  if (!refreshTarget) {
    showToast('当前位置无法新建，请重新进入团队空间后再试', 'warning')
    return
  }
  teamCreateSubmitting.value = true
  try {
    await axios.post('/api/v1/chat/fs/create-entry', {
      ...(targetRef ? { parent_ref: targetRef } : { parent_path: targetPath }),
      name,
      kind: dialog.kind,
      content: '',
    })
    teamCreateDialog.value = null
    teamCreateName.value = ''
    if (name.startsWith('.') && !showHidden.value) {
      skipNextShowHiddenRefresh = true
      showHidden.value = true
      showToast(dialog.kind === 'dir' ? '隐藏文件夹已创建，已自动开启显示隐藏文件' : '隐藏文件已创建，已自动开启显示隐藏文件', 'success')
    }
    await loadTeamDir(refreshTarget)
  } catch (error: any) {
    const detail = error?.response?.data?.detail || error?.response?.data?.message
    showToast(detail || '新建失败，请稍后重试', 'error')
  } finally {
    teamCreateSubmitting.value = false
  }
}

/** 行菜单：Teleport + fixed 坐标，避免被列表的 `overflow-y-auto` 裁掉。 */
const teamMenu = ref<{ item: TeamItem; top: number; left: number } | null>(null)
const teamMenuRef = ref<HTMLElement | null>(null)
/**
 * 菜单宽度（px），必须与 `ACTION_MENU_WIDTH_CLASS`（`w-44` = 11rem = 176px）一致：
 * 这里只用于算右对齐落点，写小了菜单会往右溢出视口。
 */
const TEAM_MENU_WIDTH = 176

const openTeamMenu = (item: TeamItem, event: MouseEvent) => {
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const left = Math.min(
    Math.max(8, rect.right - TEAM_MENU_WIDTH),
    window.innerWidth - TEAM_MENU_WIDTH - 8,
  )
  const top = Math.min(rect.bottom + 4, window.innerHeight - 180)
  teamMenu.value = { item, top, left }
}

const closeTeamMenu = () => {
  teamMenu.value = null
}

/**
 * 行菜单点「预览 / 下载」：**先把条目取出来，再关菜单**。
 *
 * 之前模板里是「先调关菜单、再读 `teamMenu.item`」的写法：关闭动作已经把
 * `teamMenu` 置空，紧接着读 `.item` 必然抛
 * `Cannot read properties of null`（TS 的非空断言 `!` 编译后不存在，拦不住运行时），
 * 用户看到的就是「点了没反应」。
 *
 * 这里也用同一个出口把模板里对 `teamMenu` 的取值收进函数：浮层状态在事件里被改写时，
 * 模板表达式不该再依赖「此刻一定还有值」。
 */
const onTeamMenuPick = (action: 'preview' | 'download') => {
  const item = teamMenu.value?.item
  if (!item) return
  closeTeamMenu()
  if (action === 'preview') {
    previewItem(item)
    return
  }
  void downloadItem(item)
}

/** 行菜单点「复制到我的目录」：先取值打开目录选择弹层（不直接复制到根）。 */
const onTeamMenuCopy = () => {
  const item = teamMenu.value?.item
  if (!item) return
  closeTeamMenu()
  teamCopyTarget.value = item
}

/** 行菜单点「授权此目录」：先取值（`openTeamGrant` 内部会关菜单）。 */
const onTeamMenuGrant = () => {
  const item = teamMenu.value?.item
  if (!item) return
  openTeamGrant(item)
}

/**
 * 团队行菜单的「历史版本」。
 *
 * 团队 tab 走的是自绘 `teamMenu`（`runWorkspaceAction` 只服务个人区），所以
 * 只在 switch 里加 `file-versions` 分支对团队文件是无效的：团队成员与空间所有者
 * 在抽屉里始终没有版本入口（review P1 复核）。
 */
const onTeamMenuVersions = () => {
  const item = teamMenu.value?.item
  if (!item || item.is_dir) return
  closeTeamMenu()
  openVersionDrawer({
    path: item.path,
    name: item.name,
    is_dir: item.is_dir,
    team_space_id: activeTeamSpaceId.value || 'team',
    my_permission: item.my_permission ?? null,
  })
}

/** 团队页签的分享入口：基于当前空间 id + teamRef 给弹窗补齐团队身份。 */
const canShareTeamItem = (item: TeamItem): boolean =>
  (item.my_permission === 'read' || item.my_permission === 'write')
  && activeTeamSpace.value?.status !== 0

const onTeamMenuShare = () => {
  const item = teamMenu.value?.item
  if (!item || !canShareTeamItem(item)) return
  closeTeamMenu()
  const baseRef = String(teamRef.value || '').replace(/\/+$/, '')
  const ref = item.ref || (baseRef ? `${baseRef}/${item.name}` : '')
  const refParts = String(ref).split('/')
  const refSpaceId = refParts[0] === 'team' ? refParts[1] || '' : ''
  const spaceId = activeTeamSpaceId.value || refSpaceId
  openShareDialog({
    path: item.path,
    name: item.name,
    size: item.size || 0,
    is_dir: item.is_dir,
    team_space_id: spaceId || null,
    ref,
  })
}

/** `<data>/team/<slug>` 前缀：空间在磁盘上的根。 */
const teamSpaceDiskRoot = (): string => {
  const space = activeTeamSpace.value
  const base = inferDataBaseDir(userWorkspaceRoot.value) || baseDir.value
  if (!space || !base) return ''
  return `${base.replace(/[\\/]+$/, '')}/team/${space.slug}`
}

/**
 * 当前团队目录相对空间根的路径（补 ref、算授权 relPath 都用它）。
 *
 * 只看 `teamRef` 是不够的：path 形态下它是空串，而绝对路径（`teamCurrentPath`）
 * 两种情况都有。
 */
const teamRelPathFromView = (): string => {
  const root = teamSpaceDiskRoot()
  const current = teamCurrentPath.value
  if (!root || !current) return ''
  const norm = (value: string) => value.replace(/\\/g, '/').replace(/\/+$/, '')
  const rootNorm = norm(root)
  const currentNorm = norm(current)
  if (currentNorm === rootNorm) return ''
  if (!currentNorm.startsWith(`${rootNorm}/`)) return ''
  return currentNorm.slice(rootNorm.length + 1)
}

/** 条目在当前空间里的相对目录；`relPath` 是授权接口的口径。 */
const teamRelPathOf = (item: TeamItem): string => {
  const spaceId = activeTeamSpaceId.value
  const ref = item.ref || ''
  if (spaceId && ref.startsWith(`team/${spaceId}`)) {
    return ref.slice(`team/${spaceId}`.length).replace(/^\/+/, '')
  }
  // `ref` 为空（管理员浏览未授权子目录时 `build_ref` 返回 null）：过去直接返回空串，
  // 等于把「授权此目录」的目标静默放大成**整个空间根**（review P1 复核）。
  // 用绝对路径相对当前目录反推，推不出来就返回空串交由调用方拒绝。
  const root = teamSpaceDiskRoot()
  const current = teamCurrentPath.value
  if (!root || !current || !item.name) return ''
  const norm = (value: string) => value.replace(/\\/g, '/').replace(/\/+$/, '')
  const currentNorm = norm(current)
  const rootNorm = norm(root)
  if (!currentNorm.startsWith(`${rootNorm}/`) && currentNorm !== rootNorm) return ''
  const relDir = currentNorm === rootNorm ? '' : currentNorm.slice(rootNorm.length + 1)
  return relDir ? `${relDir}/${item.name}` : item.name
}

/** 授权抽屉：目标在打开时冻结（与工作空间页同一套理由——抽屉开着时可能导航/切空间）。 */
const teamGrantTarget = ref<{ spaceId: string; relPath: string; spaceName: string } | null>(null)
const teamGrantSpace = computed<TeamSpace | null>(() =>
  teamSpaces.value.find((space) => space.id === teamGrantTarget.value?.spaceId) || null,
)

/**
 * 团队回收站及其子路径（`<space>/.trash/...`）。
 *
 * 后端对 `.trash` 一律拒绝授权（回收站里的条目路径不稳定，授权出来只会指向一个
 * 随时会被清空的目录）。前端不提前挡掉，用户点下去只能看到 400（review H15-①）。
 */
const isTeamTrashEntry = (item: { name?: string; path?: string; ref?: string | null }): boolean =>
  item.name === '.trash'
  || /(^|[\\/])\.trash([\\/]|$)/.test(String(item.path || item.ref || ''))

const isTeamTrashView = computed(() =>
  /(^|[\\/])\.trash([\\/]|$)/.test(teamRef.value || teamCurrentPath.value),
)

const openTeamGrant = (item: TeamItem) => {
  const space = activeTeamSpace.value
  if (!space) return
  if (!teamRelPathOf(item)) {
    // 拿不到相对路径时绝不退化成「空间根」——那会把权限放大到整片空间
    showToast('无法确定该目录的位置，请从空间根重新进入后再授权', 'warning')
    return
  }
  if (isTeamTrashEntry(item)) {
    showToast('回收站目录不支持授权', 'info')
    return
  }
  teamGrantTarget.value = {
    spaceId: space.id,
    relPath: teamRelPathOf(item),
    spaceName: space.name,
  }
  closeTeamMenu()
}

const closeTeamGrant = () => {
  teamGrantTarget.value = null
}

const onTeamGrantsSaved = () => {
  showToast('授权已保存', 'success')
  closeTeamGrant()
  void loadTeamSpaces(true)
  if (activeTeamTarget.value) void loadTeamDir(activeTeamTarget.value)
}

const onTeamGrantSaveFailed = (message: string) => {
  showToast(message || '授权保存失败，请稍后重试', 'error')
}

const onTeamOwnerChanged = async () => {
  await loadTeamSpaces(true)
  showToast('已变更空间负责人', 'success')
}

/**
 * 团队文件「复制到我的目录」：先选目标文件夹再复制。
 *
 * 过去直接 `copyFileToWorkspace(item.path)`（不传 target_dir）→ 副本固定落在「我的目录」根，
 * 而用户此刻还在团队空间视图里，既看不到副本、也不知道它落在哪。后端 target_dir 早已支持，
 * 这里补上选择弹层，并在 toast 里写明落点。
 */
const teamCopyTarget = ref<TeamItem | null>(null)
const teamCopySubmitting = ref(false)
/** 打开时默认定位到「我的目录」根；后端仍会校验目标必须落在本人工作区内。 */
const teamCopyDefaultPath = computed(() => userWorkspaceRoot.value || null)

const closeTeamCopyDialog = () => {
  teamCopyTarget.value = null
  teamCopySubmitting.value = false
}

const submitTeamCopy = async (payload: { parentPath: string; name: string }) => {
  const item = teamCopyTarget.value
  const parentPath = String(payload?.parentPath || '').trim()
  if (!item || !parentPath || teamCopySubmitting.value) return
  teamCopySubmitting.value = true
  // 绝对路径太长，toast 只报目标目录名（末段）
  const dirLabel = parentPath.split('/').filter(Boolean).pop() || '我的目录'
  try {
    const res = await copyFileToWorkspace(item.path, parentPath)
    const created = res.data?.data
    showToast(`已复制到「${dirLabel}」：${created?.name || item.name}`, 'success')
    closeTeamCopyDialog()
  } catch (error: any) {
    const detail = error?.response?.data?.detail || error?.response?.data?.message
    showToast(detail || '复制失败，请稍后重试', 'error')
  } finally {
    teamCopySubmitting.value = false
  }
}

const openTeamSpace = async (space: TeamSpace) => {
  if (space.status === 0) {
    showToast('该团队空间已停用，无法访问', 'warning')
    return
  }
  activeTeamSpaceId.value = space.id
  await loadTeamDir(`team/${space.id}`)
}

/** 绝对路径是否落在团队空间内（`<data>/team/<slug>/...`）。
 *
 * 优先基于 `inferDataBaseDir(userWorkspaceRoot)` 或 `baseDir` 构造 `${dataBase}/team/` 精确前缀判断，
 * 避免个人目录下名为 `team/` 的普通文件夹被误判为团队路径。
 */
const isTeamEntryPath = (path: string) => {
  if (!path) return false
  const norm = normalizeFsPathForCompare(path)
  const dataBase =
    inferDataBaseDir(userWorkspaceRoot.value) ||
    (baseDir.value ? normalizeFsPathForCompare(baseDir.value) : '')
  if (dataBase) {
    const teamBase = `${dataBase}/team`
    return isWithinDirectory(norm, teamBase) && norm !== teamBase
  }
  return /(^|\/)data\/team\/[^/]+\//.test(norm)
}

/** 从绝对团队路径中提取 `<slug>`（用于匹配空间列表与校验目标归属）。 */
const extractTeamSlugFromPath = (path: string): string => {
  if (!path) return ''
  const norm = normalizeFsPathForCompare(path)
  const dataBase =
    inferDataBaseDir(userWorkspaceRoot.value) ||
    (baseDir.value ? normalizeFsPathForCompare(baseDir.value) : '')
  if (dataBase) {
    const prefix = `${dataBase}/team/`
    if (norm.startsWith(prefix)) {
      return norm.slice(prefix.length).split('/')[0] || ''
    }
  }
  const match = /(?:^|\/)team\/([^/]+)/.exec(norm)
  return match?.[1] || ''
}

/** 回到空间列表（多空间时才有意义；单空间也保留这个出口，避免以后加了空间找不到列表）。 */
const backToSpaceList = () => {
  // 作废在途的团队目录请求，防止回列表后旧请求回写把用户拉回空间内
  teamDirRequestSeq += 1
  teamLoading.value = false
  activeTeamSpaceId.value = ''
  teamRef.value = ''
  teamCurrentPath.value = ''
  teamItems.value = []
  teamHiddenCount.value = 0
  teamWritable.value = false
  // 关键词是「当前目录内过滤」的瞬时状态，离开这个目录就没有意义
  teamKeyword.value = ''
}

/**
 * 团队目录加载的请求序号（review P1 复核）。
 *
 * `fetchDirectory` 有 `directoryRequestSeq`，团队通道此前没有：切空间/切目录时旧响应
 * 会把 `teamItems`、`teamRef`、`teamWritable`、`activeTeamSpaceId` 整体改回去，
 * 之后点「上传」就可能以**上一个空间**的 ref 为目标。
 */
let teamDirRequestSeq = 0

const loadTeamDir = async (target: string) => {
  if (!target || drawerUnmounted) return false
  // 进目录 / 切空间 / 刷新一律清空关键词，与「我的空间」那套 `resetSearchState()` 同口径。
  // 留着上一处的关键词会让新目录直接显示「没有匹配的文件」——用户会以为目录是空的。
  teamKeyword.value = ''
  teamLoading.value = true
  const requestSeq = ++teamDirRequestSeq
  const isAbsolutePath = target.startsWith('/')
  const resolveTargetSpaceId = (): string => {
    if (!isAbsolutePath) {
      return /^team\/([^/]+)/.exec(target)?.[1] || ''
    }
    const slug = extractTeamSlugFromPath(target)
    return slug ? (teamSpaces.value.find((entry) => entry.slug === slug)?.id || '') : ''
  }
  const targetSpaceId = resolveTargetSpaceId()
  try {
    // 入参有两种形态：资源标识（`team/<space_id>/docs`）与**绝对路径**（`<data>/team/<slug>/...`）。
    // 过去一律塞进 `ref`：`item.ref` 为空时传绝对路径，后端 `_is_ref_safe_segments`
    // 直接 400，界面表现为「点了进不去」（review H15）。按是否绝对路径分流。
    const teamListParams: Record<string, any> = isAbsolutePath ? { path: target } : { ref: target }
    if (showHidden.value) teamListParams.show_hidden = true
    const res = await axios.get('/api/v1/chat/fs/list', {
      params: teamListParams,
    })
    if (requestSeq !== teamDirRequestSeq) return false
    const data = res.data?.data
    if (!data) return false
    // 用响应里的 `current_ref` 而不是入参：后端可能补全/规范化，以它为准才不会两套地址。
    // path 形态的响应可能没有 ref（或后端拒绝推导），此时留空并由下方按 slug 反查。
    teamRef.value = data.current_ref || (isAbsolutePath ? '' : target)
    teamItems.value = Array.isArray(data.items) ? data.items : []
    teamHiddenCount.value = typeof data.hidden_count === 'number' ? data.hidden_count : 0
    teamCurrentPath.value = typeof data.current_path === 'string' ? data.current_path : ''
    teamWritable.value = !!data.writable
    const matched = /^team\/([^/]+)/.exec(teamRef.value)
    if (matched?.[1]) {
      activeTeamSpaceId.value = matched[1]
    } else if (isAbsolutePath) {
      // 绝对路径里只有 slug：按 slug 反查 space_id，保证面包屑/上传仍能用 ref 寻址
      const slug = extractTeamSlugFromPath(target)
      const space = slug
        ? teamSpaces.value.find((entry) => entry.slug === slug)
        : undefined
      if (space) activeTeamSpaceId.value = space.id
    }
    return true
  } catch (error) {
    if (requestSeq !== teamDirRequestSeq) return false
    console.error('Failed to load team directory:', error)
    teamItems.value = []
    // 目标不属于当前已进入的空间（或尚未进入该空间 / ref 错位）时，复位空间与路径状态防面包屑错位
    const refBelongsToActive =
      Boolean(activeTeamSpaceId.value)
      && (teamRef.value === `team/${activeTeamSpaceId.value}`
        || teamRef.value.startsWith(`team/${activeTeamSpaceId.value}/`))
    if (!targetSpaceId || targetSpaceId !== activeTeamSpaceId.value || (!refBelongsToActive && !teamCurrentPath.value)) {
      activeTeamSpaceId.value = ''
      teamRef.value = ''
      teamCurrentPath.value = ''
      teamWritable.value = false
    }
    showToast('读取团队目录失败，请重试', 'error')
    return false
  } finally {
    if (requestSeq === teamDirRequestSeq) teamLoading.value = false
  }
}

/** 面包屑：第一段是空间名（不是 slug），之后逐级相对路径；兼容 path 形态（`teamRef === ''`）。 */
const teamBreadcrumbs = computed<Array<{ name: string; ref: string }>>(() => {
  const space = activeTeamSpace.value
  if (!space) return []
  const base = `team/${space.id}`
  const crumbs: Array<{ name: string; ref: string }> = [{ name: space.name, ref: base }]
  const hasRef = teamRef.value.startsWith(base)
  const rel = hasRef
    ? teamRef.value.slice(base.length).replace(/^\/+/, '')
    : teamRelPathFromView()
  if (hasRef) {
    let acc = base
    for (const segment of rel.split('/').filter(Boolean)) {
      acc = `${acc}/${segment}`
      crumbs.push({ name: segment, ref: acc })
    }
  } else {
    const diskRoot = teamSpaceDiskRoot()
    let acc = diskRoot || base
    for (const segment of rel.split('/').filter(Boolean)) {
      acc = `${acc}/${segment}`
      crumbs.push({ name: segment, ref: acc })
    }
  }
  return crumbs
})

const teamCanGoParent = computed(() => teamBreadcrumbs.value.length > 1)

const teamGoParent = () => {
  const crumbs = teamBreadcrumbs.value
  const parent = crumbs.length >= 2 ? crumbs[crumbs.length - 2] : undefined
  if (!parent) return
  void loadTeamDir(parent.ref)
}

/**
 * 不支持预览的格式必须有个反应。
 *
 * 以前双击是 `if (可预览) previewItem()` —— 不可预览时静默 return：用户双击一个 .zip、
 * 字体或没有扩展名的文件，界面一动不动，只能猜「是不是卡住了 / 没点上」。
 * 工作空间页对同一个动作会弹「该格式不支持预览，请下载后查看」，这里对齐成同一句话；
 * 文案常量收在一处，两条入口（个人 tab 双击 / 团队 tab 单击）不会各说一套。
 */
const UNPREVIEWABLE_HINT = '该格式不支持预览，请下载后查看'

const notifyUnpreviewable = () => {
  showToast(UNPREVIEWABLE_HINT, 'warning')
}

const teamOpenItem = (item: { name: string; path: string; ref?: string | null; is_dir: boolean }) => {
  if (item.is_dir) {
    // 目录优先用 ref 继续走 ACL 判定；ref 缺失（后端表达不出来）才退回 path
    void loadTeamDir(item.ref || item.path)
    return
  }
  // 团队 tab 是**单击**就打开，点了没反应比个人 tab 更让人困惑，所以同样要给提示
  if (!canPreviewWorkspaceFile(item.name)) {
    notifyUnpreviewable()
    return
  }
  previewItem(item)
}

/** 团队空间内的搜索只在**当前目录**内过滤，不跨空间（跨空间会把未授权空间的文件名带出来）。 */
const teamKeyword = ref('')
const teamDisplayItems = computed(() => {
  const keyword = teamKeyword.value.trim().toLowerCase()
  if (!keyword) return teamItems.value
  return teamItems.value.filter((item) => item.name.toLowerCase().includes(keyword))
})


watch(
  modelValue,
  (open) => {
    if (open) {
      baseDir.value = ''
      // 抽屉关闭期间列表可能已被外部改动，重开时旧勾选没有意义
      resetBatchSelection()
      loadRecentFiles()
      fetchDirectory()
      // 停在团队 tab 重开抽屉时主动刷新团队空间与当前目录，避免展示过期缓存；
      // 其余场景仍预加载一次团队空间列表（避免 showScopeTabs 死锁）。
      if (scopeTab.value === 'team') {
        void switchScope('team')
      }
      if (scopeTab.value !== 'team') {
        void loadTeamSpaces()
      }
      void loadUploadLimit()
    } else {
      resetBatchSelection()
      closeQuickNavMenu()
      closeRecentFilesMenu()
    }
  },
  { immediate: true },
)

const onGlobalKeydown = (event: KeyboardEvent) => {
  if (!modelValue.value) return
  if (confirmState.open) return
  if (event.key === 'Escape') {
    const hasInlineDialog = Boolean(
      createDialog.value
      || renameDialog.value
      || deleteTarget.value
      || purgeTarget.value
      || emptyTrashConfirm.value
      || teamCreateDialog.value,
    )
    const hasChildOverlay = Boolean(
      extractDialog.value
      || teamCopyTarget.value
      || shareTarget.value
      || (versionDrawerOpen.value && versionTarget.value)
      || teamGrantTarget.value
      || batchDeleteConfirm.value,
    )
    const hasOpenMenu = Boolean(
      quickNavOpen.value
      || recentFilesOpen.value
      || actionMenu.value
      || teamMenu.value,
    )
    if (hasInlineDialog) {
      // 命中任何已打开的内置弹窗（含提交中 `*Submitting === true` 被保护不关的分支）时，
      // 必须彻底消费 Esc，防止事件穿透到 AgentDebug 等外层 window 监听误关整个抽屉。
      event.preventDefault()
      event.stopPropagation()
      event.stopImmediatePropagation()
      if (createDialog.value && !createSubmitting.value) {
        createDialog.value = null
      }
      if (renameDialog.value && !renameSubmitting.value) {
        renameDialog.value = null
      }
      if (deleteTarget.value && !deleteSubmitting.value) {
        deleteTarget.value = null
      }
      if (purgeTarget.value && !purgeSubmitting.value) {
        purgeTarget.value = null
      }
      if (emptyTrashConfirm.value && !emptyTrashSubmitting.value) {
        emptyTrashConfirm.value = false
      }
      if (teamCreateDialog.value && !teamCreateSubmitting.value) {
        cancelTeamCreate()
      }
      return
    }
    if (hasChildOverlay) return
    if (hasOpenMenu) {
      event.preventDefault()
      event.stopPropagation()
      event.stopImmediatePropagation()
      closeQuickNavMenu()
      closeRecentFilesMenu()
      closeActionMenu()
      closeTeamMenu()
      return
    }
    return
  }
  if (event.key === 'Enter' && createDialog.value && !createSubmitting.value) {
    event.preventDefault()
    submitCreateEntry()
  }
}

let globalKeydownBound = false
const bindGlobalKeydown = () => {
  if (globalKeydownBound) return
  document.addEventListener('keydown', onGlobalKeydown, true)
  globalKeydownBound = true
}
const unbindGlobalKeydown = () => {
  if (!globalKeydownBound) return
  document.removeEventListener('keydown', onGlobalKeydown, true)
  globalKeydownBound = false
}

watch(
  modelValue,
  (open) => {
    if (open) {
      bindGlobalKeydown()
    } else {
      unbindGlobalKeydown()
    }
  },
  { immediate: true },
)

const onDocumentClick = (event: MouseEvent) => {
  // 移动端长按弹出菜单松手后会触发浏览器合成 click，一次性消费掉该合成 click，避免菜单刚弹即关或误吞后续真实点击
  if (shouldSuppressSyntheticClick(event)) return
  closeActionMenu()
  const target = event.target as Node
  // 团队行菜单自己挂在 body 上，点面板外任意处都要收起（否则会跟着滚动漂在那儿）
  if (teamMenu.value && !teamMenuRef.value?.contains(target)) closeTeamMenu()
  if (quickNavOpen.value) {
    if (!quickNavMenuRef.value?.contains(target) && !quickNavTriggerRef.value?.contains(target)) {
      closeQuickNavMenu()
    }
  }
  if (recentFilesOpen.value) {
    if (!recentFilesMenuRef.value?.contains(target) && !quickNavTriggerRef.value?.contains(target)) {
      closeRecentFilesMenu()
    }
  }
}

onMounted(() => {
  mobileMq = window.matchMedia('(max-width: 639px)')
  syncMobile()
  if (isMobile.value && pinned.value) {
    pinned.value = false
  }
  mobileMq.addEventListener('change', syncMobile)
  document.addEventListener('click', onDocumentClick)
  window.addEventListener('resize', syncRecentFilesMenuPosition)
  window.addEventListener('scroll', syncRecentFilesMenuPosition, true)
})

onUnmounted(() => {
  drawerUnmounted = true
  // 让在途目录刷新的回包（含错误 toast）在卸载后作废
  teamDirRequestSeq += 1
  cancelUploadAutoDismiss()
  clearHighlightTimer()
  if (longPressTimer.value) {
    clearTimeout(longPressTimer.value)
    longPressTimer.value = null
  }
  teamUploadAbort?.abort()
  teamUploadAbort = null
  if (recentFilesPersistTimer) {
    clearTimeout(recentFilesPersistTimer)
    recentFilesPersistTimer = null
    void persistRecentFilesNow()
  }
  if (browserPrefsPersistTimer) {
    clearTimeout(browserPrefsPersistTimer)
    browserPrefsPersistTimer = null
    void persistBrowserPrefsNow()
  }
  mobileMq?.removeEventListener('change', syncMobile)
  document.removeEventListener('click', onDocumentClick)
  unbindGlobalKeydown()
  window.removeEventListener('resize', syncRecentFilesMenuPosition)
  window.removeEventListener('scroll', syncRecentFilesMenuPosition, true)
  resetSearchState()
})

const formatSize = (bytes: number) => {
  if (bytes === 0) return '-'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(1))} ${sizes[i]}`
}

const formatTime = (timestamp: number) => {
  const date = new Date(timestamp * 1000)
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

const getFileExt = (filename: string) => {
  const parts = filename.split('.')
  return parts.length > 1 ? `.${parts.pop()?.toLowerCase()}` : ''
}

const getItemVisual = (item: { name: string; is_dir: boolean }) =>
  resolveFileTypeVisual(item.name, item.is_dir)


const getRowVisual = (item: { name: string; is_dir: boolean; path: string }) => {
  if (isTrashRootItem(item)) {
    return {
      icon: TrashIcon,
      label: '回收站',
      iconBg: 'bg-amber-50 dark:bg-amber-500/10',
      iconRing: 'ring-amber-200/60 dark:ring-amber-500/20',
      badgeBg: 'bg-amber-50 dark:bg-amber-500/10',
      badgeText: 'text-amber-700 dark:text-amber-300',
      category: 'folder' as FileTypeCategory,
      ext: '',
    }
  }
  if (isSessionDirItem(item)) {
    return {
      icon: ChatBubbleLeftRightIcon,
      label: '会话目录',
      iconBg: 'bg-sky-50 dark:bg-primary/10',
      iconRing: 'ring-sky-200/60 dark:ring-primary/20',
      badgeBg: 'bg-sky-50 dark:bg-primary/10',
      badgeText: 'text-primary-dark dark:text-sky-300',
      category: 'folder' as FileTypeCategory,
      ext: '',
    }
  }
  return { ...getItemVisual(item), icon: workspaceFileIcon(item.name, item.is_dir) }
}

/** 行首图标：回收站/会话目录用自己的图标，其余按扩展名分类 */
const rowIcon = (item: { name: string; is_dir: boolean; path: string }) => {
  const visual = getRowVisual(item)
  return visual.icon ?? workspaceFileIcon(item.name, item.is_dir)
}

const scopedHomeCrumbName = () => '工作空间'

const userHomeCrumbLabel = () => {
  const root = userWorkspaceRoot.value
  if (!root) return '我的目录'
  const base = root.split('/').filter(Boolean).pop()
  return base ? `我的目录 (${base})` : '我的目录'
}

const breadcrumbs = computed(() => {
  if (isVirtualRoot.value && scope.value === 'user_scoped') {
    return [{ name: scopedHomeCrumbName(), path: '', isBase: true, navigable: true }]
  }

  const crumbs: Array<{ name: string; path: string; isBase: boolean; navigable: boolean }> = [
    { name: scopedHomeCrumbName(), path: '', isBase: true, navigable: true },
  ]

  const root = userWorkspaceRoot.value
  const current = currentPath.value
  if (!current) return crumbs

  if (root && normalizeFsPathForCompare(current).startsWith(normalizeFsPathForCompare(root))) {
    crumbs.push({ name: userHomeCrumbLabel(), path: root, isBase: false, navigable: true })
    const rel = normalizeFsPathForCompare(current) === normalizeFsPathForCompare(root)
      ? ''
      : current.slice(root.length).replace(/^[/\\]+/, '')
    if (rel) {
      let acc = root
      for (const seg of rel.split(/[/\\]/).filter(Boolean)) {
        acc = `${acc}/${seg}`
        crumbs.push({
          name: seg === '.trash' ? '回收站' : seg,
          path: acc,
          isBase: false,
          navigable: true,
        })
      }
    }
    return crumbs
  }

  const base = baseDir.value
  if (base && current.startsWith(base)) {
    const relParts = current.slice(base.length).replace(/^[/\\]+/, '').split(/[/\\]/).filter(Boolean)
    let acc = base
    for (const seg of relParts) {
      acc = `${acc}/${seg}`
      const navigable = !(scope.value === 'user_scoped' && seg === 'agent_workspaces')
      crumbs.push({ name: seg, path: acc, isBase: false, navigable })
    }
  }

  return crumbs
})

const goParent = () => {
  if (isRoot.value || loading.value) return
  fetchDirectory(parentPath.value || '')
}

const clickBreadcrumb = (path: string) => {
  fetchDirectory(path)
}

/** 双击送达入口：目录进去，文件开预览；不支持预览的格式给出提示，不静默吞掉。 */
const handleDoubleClick = (item: any) => {
  if (item.is_dir) {
    fetchDirectory(item.path)
    return
  }
  previewItem(item)
}

const previewItem = (item: { path: string; name: string }) => {
  const displayName = isTrashView.value ? formatTrashItemName(item.name) : item.name
  if (!canPreviewWorkspaceFile(displayName)) {
    notifyUnpreviewable()
    return
  }
  trackRecentFile({ path: item.path, name: displayName })
  emit('preview', { path: item.path, name: displayName })
}

const downloadItem = async (item: { path: string; name: string }) => {
  await downloadWorkspaceFile({
    path: item.path,
    name: item.name,
    showToast,
  })
}

/*
 * 文件分享：路径原样交给后端解析（绝对路径或相对工作区根都能认）。
 * 抽屉挂在聊天里，宿主可能是嵌入页——`authHeaders` 由外层传入时透传，门户页不传走 Cookie。
 */
const shareTarget = ref<null | {
  path: string
  name: string
  size: number
  relPath?: string
  sourceScope?: 'personal' | 'team'
  teamSpaceId?: string
  shareKind?: 'file' | 'directory'
}>(null)

const openShareDialog = async (item: {
  path: string
  name: string
  size?: number
  is_dir?: boolean
  team_space_id?: string | null
  my_permission?: string | null
  ref?: string | null
}) => {
  const isTeam = !!item.team_space_id || item.my_permission != null
  let spaceId = String(item.team_space_id || '')
  let relPath = ''
  if (isTeam) {
    const parts = String(item.ref || '').split('/')
    if (parts[0] === 'team' && parts.length >= 3) {
      if (!spaceId) spaceId = parts[1] || ''
      relPath = parts.slice(2).join('/')
    }
    // 管理员浏览未授权团队空间时列表项可能没有 team_space_id / ref，补查权威身份，
    // 避免退化成 personal 导致已有团队分享拉不出来。
    if (!spaceId || !relPath) {
      try {
        const info = await fetchPathPermission(item.path)
        if (info.is_team && info.team_space_id && info.team_rel_path) {
          spaceId = info.team_space_id
          relPath = info.team_rel_path
        }
      } catch {
        showToast('无法确认该团队条目的分享位置，请稍后重试', 'error')
        return
      }
    }
    if (!spaceId || !relPath) {
      showToast('无法确认该团队条目的分享位置，请刷新后重试', 'error')
      return
    }
  }
  shareTarget.value = {
    path: item.path,
    name: item.name,
    size: Number(item.size || 0),
    relPath,
    sourceScope: isTeam ? 'team' : 'personal',
    teamSpaceId: isTeam ? spaceId : '',
    shareKind: item.is_dir ? 'directory' : 'file',
  }
}

const handleShareCreated = () => {
  showToast('分享已创建', 'success')
}

/**
 * 公共只读文件先复制到本人工作区，再对副本分享。
 *
 * 分享记录按 `(workspace_key, rel_path)` 定位文件，只有工作区内的文件进得来；
 * 公共目录直接分享会在用户填完密码和有效期之后才报「文件不在工作区目录内」。
 */
const copyingShareSource = ref<Record<string, boolean>>({})
const copyAndShare = async (item: { path: string; name: string; size?: number }) => {
  if (copyingShareSource.value[item.path]) return
  copyingShareSource.value = { ...copyingShareSource.value, [item.path]: true }
  try {
    const res = await copyFileToWorkspace(item.path)
    const created = res.data?.data
    if (!created?.path) {
      showToast('复制失败：服务端未返回新文件路径', 'error')
      return
    }
    showToast(`已复制到我的目录：${created.name}`, 'success')
    // 副本落在本人工作区根（target_dir 未指定），而此刻用户看的是公共目录——
    // 刷新当前目录看不到副本，跳到副本所在目录才让它在列表里出现。
    void fetchDirectory(parentDirectoryOf(created.path))
    openShareDialog({ path: created.path, name: created.name, size: created.size })
  } catch (err: any) {
    showToast(err?.response?.data?.detail || err?.message || '复制失败', 'error')
  } finally {
    const next = { ...copyingShareSource.value }
    delete next[item.path]
    copyingShareSource.value = next
  }
}

const handleSelectRow = (item: any) => {
  closeActionMenu()
  selectedItem.value = item
}

const toggleMultiSelect = (item: { path: string }) => {
  const next = new Set(selectedPaths.value)
  if (next.has(item.path)) next.delete(item.path)
  else next.add(item.path)
  selectedPaths.value = next
}

const clearMultiSelect = () => {
  resetBatchSelection()
  batchDeleteConfirm.value = false
  multiSelectMode.value = false
}

const toggleMultiSelectMode = () => {
  multiSelectMode.value = !multiSelectMode.value
  if (!multiSelectMode.value) clearMultiSelect()
}

const onItemRowClick = (item: any, event?: MouseEvent) => {
  if (shouldSuppressSyntheticClick(event)) return
  if (multiSelectMode.value) {
    toggleMultiSelect(item)
  } else {
    handleRowClick(item)
  }
}

const handleRowClick = (item: any) => {
  closeActionMenu()
  if (isMobile.value && item.is_dir) {
    fetchDirectory(item.path)
    selectedItem.value = null
    return
  }
  handleSelectRow(item)
}

const finishSelect = (payload: {
  type: 'local_file' | 'local_dir'
  path: string
  name: string
  size: number
  ext: string
}) => {
  emit('select', payload)
  selectedItem.value = null
  if (!keepOpenOnSelect.value) {
    modelValue.value = false
  }
}

const mountItemToSession = (item: { path: string; name: string; is_dir: boolean; size?: number }) => {
  trackRecentFile({ path: item.path, name: item.name })
  if (!item.is_dir) {
    finishSelect({
      type: 'local_file',
      path: item.path,
      name: item.name,
      size: item.size ?? 0,
      ext: getFileExt(item.name),
    })
    return
  }
  finishSelect({
    type: 'local_dir',
    path: item.path,
    name: item.name,
    size: 0,
    ext: '',
  })
}

const mountSelectedBatch = () => {
  const selected = batchSelectedItems.value
  if (!selected.length) return
  for (const item of selected) {
    mountItemToSession(item)
  }
  clearMultiSelect()
}

const shouldShowRowActions = (item: { path: string }) => selectedItem.value?.path === item.path

const trashNavLink = computed(() => {
  if (!userWorkspaceRoot.value) return null
  return {
    key: 'trash',
    label: '回收站',
    path: `${userWorkspaceRoot.value}/.trash`,
    icon: markRaw(TrashIcon),
  }
})

const quickNavLinks = computed(() => {
  const links: Array<{
    key: string
    label: string
    path: string
    icon: Component
    disabled?: boolean
    disabledTitle?: string
  }> = []
  if (userWorkspaceRoot.value) {
    links.push({ key: 'home', label: '我的目录', path: userWorkspaceRoot.value, icon: markRaw(HomeIcon) })
    links.push({ key: 'docs', label: '我的文档', path: `${userWorkspaceRoot.value}/docs`, icon: markRaw(DocumentTextIcon) })
    // 与工作空间页的左栏/顶部快捷入口保持同一套入口与顺序
    links.push({ key: 'projects', label: '我的项目', path: `${userWorkspaceRoot.value}/projects`, icon: markRaw(BriefcaseIcon) })
    if (props.conversationId) {
      links.push({
        key: 'session',
        label: '本会话目录',
        path: `${userWorkspaceRoot.value}/sessions/${props.conversationId}`,
        icon: markRaw(ChatBubbleLeftEllipsisIcon),
        disabled: !props.sessionStarted,
        disabledTitle: '发送首条消息后会话目录才会创建',
      })
    }
    links.push({ key: 'uploads', label: '上传目录', path: `${userWorkspaceRoot.value}/uploads`, icon: markRaw(ArrowUpTrayIcon) })
  }
  return links
})

const isQuickLinkActive = (path: string) => Boolean(path) && currentPath.value === path

const handleQuickNavClick = (link: { path: string; disabled?: boolean; disabledTitle?: string }) => {
  if (link.disabled) {
    showToast(link.disabledTitle || '当前不可用', 'info')
    return
  }
  closeQuickNavMenu()
  navigateQuick(link.path)
}

const navigateQuick = (path: string) => {
  if (!path) return fetchDirectory('')
  fetchDirectory(path)
}

const openUploadPicker = (parentPath?: string) => {
  const target = parentPath || currentPath.value
  if (!target || !canCreateInPath(target)) {
    showToast('仅可在本人工作目录内上传', 'error')
    return
  }
  uploadTargetPath.value = target
  uploadInputRef.value?.click()
}

const handleUploadFiles = async (event: Event) => {
  const input = event.target as HTMLInputElement
  const files = input.files
  const target = uploadTargetPath.value
  if (!files?.length || !target) return
  // 入队即返回：并发、进度、取消、重试全部交给队列引擎，此处不再串行阻塞
  // 同步撤销待执行的自动清除：若新任务在同一 tick 内就进入终态（例如超限被立即判失败），
  // active 会 true→false 一闪而过，下面那个 watcher 只看到最终值 false 就直接返回，
  // 上一轮的定时器不会被撤销，3 秒后会把这一批失败条目一起清掉。
  cancelUploadAutoDismiss()
  enqueueWorkspaceUpload(Array.from(files), target)
  input.value = ''
}

// 目录刷新收敛为「队列全部进入终态后刷一次」：
// 逐个文件刷新会让批量上传十几次互相打断滚动位置与选中项。
watch(
  () => uploadSnapshot.value.aggregate.active,
  async (active, wasActive) => {
    // 新一轮上传开始：撤销尚未到期的自动清除，并解除正在重传任务的旧终态去重标记
    if (active) {
      cancelUploadAutoDismiss()
      for (const task of uploadSnapshot.value.tasks) {
        if (uploadTaskActive(task.status)) {
          announcedUploadTaskIds.delete(task.id)
        }
      }
      return
    }
    if (!wasActive) return
    const tasks = uploadSnapshot.value.tasks
    const newlySettled = tasks.filter(
      (task) =>
        (task.status === 'done' || task.status === 'failed' || task.status === 'canceled') &&
        !announcedUploadTaskIds.has(task.id),
    )
    for (const task of newlySettled) announcedUploadTaskIds.add(task.id)
    const newlyDone = newlySettled.filter((task) => task.status === 'done')
    const newlyFailed = newlySettled.filter((task) => task.status === 'failed')
    const newlyCanceled = newlySettled.filter((task) => task.status === 'canceled')

    // 仅当本轮新完成任务命中当前浏览目录时才刷新列表，避免无谓重拉或丢失滚动位置
    const normCurrent = normalizeFsPathForCompare(currentPath.value)
    const touchesCurrentDir = newlyDone.some((task) => {
      const parent = normalizeFsPathForCompare(String(task.parentPath || '').trim())
      return !parent || (Boolean(normCurrent) && parent === normCurrent)
    })
    if (touchesCurrentDir) {
      await fetchDirectory(currentPath.value, { preserveSearch: true })
    }
    if (newlyFailed.length > 0) {
      showToast(`${newlyDone.length} 个文件上传成功，${newlyFailed.length} 个失败`, 'error')
    } else if (newlyDone.length > 0) {
      const tail = newlyCanceled.length > 0 ? `，${newlyCanceled.length} 个已取消` : ''
      showToast(`${newlyDone.length} 个文件上传完成${tail}`, 'success')
    }
    // 全部成功才自动清除；有失败/取消时保留条目，供重试和确认「可能已保存」
    if (shouldAutoDismissUploads(uploadSnapshot.value.aggregate)) {
      cancelUploadAutoDismiss()
      uploadAutoDismissTimer = setTimeout(() => {
        uploadAutoDismissTimer = null
        clearFinishedUploads()
      }, UPLOAD_PANEL_AUTO_DISMISS_MS)
    }
  },
)

const copyItemPath = async (path: string) => {
  try {
    await copyTextToClipboard(path)
    showToast('路径已复制', 'success')
  } catch {
    showToast('复制失败', 'error')
  }
  closeActionMenu()
}

const startRenameEntry = (item: { path: string; name: string; is_dir: boolean }) => {
  renameDialog.value = { path: item.path, name: item.name, isDir: item.is_dir }
  closeActionMenu()
}

const submitRename = async () => {
  if (!renameDialog.value || renameSubmitting.value) return
  renameSubmitting.value = true
  try {
    const nextName = renameDialog.value.name.trim()
    await renameWorkspaceEntry(renameDialog.value.path, nextName)
    if (nextName.startsWith('.') && !showHidden.value) {
      skipNextShowHiddenRefresh = true
      showHidden.value = true
      showToast('重命名成功，已自动开启显示隐藏文件', 'success')
    } else {
      showToast('重命名成功', 'success')
    }
    renameDialog.value = null
    await fetchDirectory(currentPath.value, { preserveSearch: true })
  } catch (error: any) {
    showToast(error?.response?.data?.detail || '重命名失败', 'error')
  } finally {
    renameSubmitting.value = false
  }
}

const confirmDeleteEntry = (item: { path: string; name: string; is_dir: boolean; is_public?: boolean }) => {
  deleteTarget.value = { path: item.path, name: item.name, isDir: item.is_dir, isPublic: isAdminScope.value && !!item.is_public }
  closeActionMenu()
}

const submitDelete = async () => {
  if (!deleteTarget.value || deleteSubmitting.value) return
  deleteSubmitting.value = true
  try {
    const isPublic = deleteTarget.value.isPublic
    await deleteWorkspaceEntry(deleteTarget.value.path)
    showToast(isPublic ? '已永久删除' : '已移入回收站', 'success')
    deleteTarget.value = null
    await fetchDirectory(currentPath.value, { preserveSearch: true })
  } catch (error: any) {
    showToast(error?.response?.data?.detail || '删除失败', 'error')
  } finally {
    deleteSubmitting.value = false
  }
}

const restoreTrashItem = async (item: { path: string; name: string }) => {
  try {
    const res = await restoreWorkspaceEntry(item.path)
    const restored = res.data?.data
    showToast(`已恢复至我的目录：${restored?.name || formatTrashItemName(item.name)}`, 'success')
    selectedItem.value = null
    await fetchDirectory(currentPath.value, { preserveSearch: true })
  } catch (error: any) {
    showToast(error?.response?.data?.detail || '恢复失败', 'error')
  }
}

const confirmPurgeEntry = (item: { path: string; name: string; is_dir: boolean }) => {
  purgeTarget.value = { path: item.path, name: item.name, isDir: item.is_dir }
  closeActionMenu()
}

const submitPurge = async () => {
  if (!purgeTarget.value || purgeSubmitting.value) return
  purgeSubmitting.value = true
  try {
    await purgeWorkspaceEntry(purgeTarget.value.path)
    showToast('已永久删除', 'success')
    purgeTarget.value = null
    selectedItem.value = null
    await fetchDirectory(currentPath.value, { preserveSearch: true })
  } catch (error: any) {
    showToast(error?.response?.data?.detail || '永久删除失败', 'error')
  } finally {
    purgeSubmitting.value = false
  }
}

const emptyTrashTargetPath = ref('')

const confirmEmptyTrash = (targetPath?: string | Event) => {
  // 显式记录被点击的 `.trash` 路径：管理员停在团队空间根或他人工作区根对着 `.trash` 行点
  // 「清空回收站」时，不能回退成未传 path（后端默认清空管理员自己的个人回收站，永久误删）。
  emptyTrashTargetPath.value = typeof targetPath === 'string' ? targetPath : ''
  emptyTrashConfirm.value = true
  closeActionMenu()
}

const submitEmptyTrash = async () => {
  if (emptyTrashSubmitting.value) return
  emptyTrashSubmitting.value = true
  try {
    const trashRoot = emptyTrashTargetPath.value || activeTrashRootPath.value
    const res = await emptyWorkspaceTrash(trashRoot || undefined)
    const count = res.data?.data?.deleted_count ?? 0
    showToast(count > 0 ? `已清空回收站（${count} 项）` : '回收站已是空的', 'success')
    emptyTrashConfirm.value = false
    emptyTrashTargetPath.value = ''
    selectedItem.value = null
    // 在回收站子目录里清空时回到回收站根（子目录已被清掉，直接刷会 404）；
    // 停在工作区根/空间根右键 `.trash` 清空时保持在当前目录，不强行跳进 `.trash`。
    await fetchDirectory(
      isTrashView.value
        ? (trashRoot || trashDirPath.value)
        : (currentPath.value || trashRoot || trashDirPath.value),
      { preserveSearch: true },
    )
  } catch (error: any) {
    showToast(error?.response?.data?.detail || '清空回收站失败', 'error')
  } finally {
    emptyTrashSubmitting.value = false
  }
}

/**
 * 系统级保护目录：data 根下的顶层固定目录，任何人（含管理员）不可删除。
 * 包括三个公共只读目录（docs/skills/branding）和用户工作区容器（agent_workspaces）。
 */
const isSystemProtectedDir = (item: { path: string; is_dir?: boolean }) => {
  if (!item.is_dir && !item.path) return false
  const base = baseDir.value
  if (!base) return false
  const PROTECTED_NAMES = new Set(['docs', 'skills', 'branding', 'agent_workspaces'])
  const normBase = normalizeFsPathForCompare(base)
  const normPath = normalizeFsPathForCompare(item.path)
  // 必须是 data 根的直接子目录
  if (!normPath.startsWith(`${normBase}/`)) return false
  const relative = normPath.slice(normBase.length + 1)
  // 没有再深一层斜杠，说明是直接子目录
  if (relative.includes('/')) return false
  return PROTECTED_NAMES.has(relative)
}

const canManageItem = (item: { path: string; is_dir?: boolean; name?: string }) => {
  if (isSystemProtectedDir(item)) return false
  // 私有工作区根下的保留目录（docs / uploads / sessions / sandbox / skills / .trash 等）
  // 不允许重命名或删除：后端会直接拒，前端露出入口只会让用户点了才看到 403
  // （review H15）。判定与独立页同一份 `isProtectedWorkspaceEntry`，两处口径不分叉。
  if (isProtectedWorkspaceEntry({ ...item, name: item.name || '' }, userWorkspaceRoot.value)) return false
  // 用户主目录本身不允许重命名或删除
  if (
    userWorkspaceRoot.value &&
    normalizeFsPathForCompare(item.path) === normalizeFsPathForCompare(userWorkspaceRoot.value)
  ) return false
  if (isAdminScope.value && !isTrashPath(item.path)) return true
  return isPathInUserWorkspace(item.path) && !isTrashPath(item.path)
}

// --------------------------------------------------------------------------
// 批量删除：先按「可管理」拆分选中项，再用通用 ConfirmModal 二次确认。
// 不许绕过确认直接删：一次误操作会同时移走多个文件，回收站虽然可恢复，
// 但用户很难回忆起自己刚才勾了哪些。
// --------------------------------------------------------------------------
const batchDeletePlan = computed(() =>
  planBatchDelete(batchSelectedItems.value, (item) => canManageItem(item) && !isTrashPath(item.path)),
)

/** 管理员删公共目录内容是永久删除（后端直接 rmtree/remove），确认框必须说清楚 */
const batchDeletePermanentCount = computed(
  () => batchDeletePlan.value.deletable.filter((item) => isAdminScope.value && isPublicItem(item)).length,
)

const batchDeleteDetails = computed(() =>
  batchDeletePlan.value.deletable.map((item) => resolveItemDisplayName(item)),
)

const batchDeleteMessage = computed(() => {
  if (batchDeleteSubmitting.value) {
    return `正在删除 ${batchDeleteProgress.value.done}/${batchDeleteProgress.value.total} 项…`
  }
  const plan = batchDeletePlan.value
  const permanentCount = batchDeletePermanentCount.value
  const trashedCount = plan.deletable.length - permanentCount
  const lines: string[] = []
  if (trashedCount > 0) lines.push(`${trashedCount} 项将移入回收站，可随时恢复。`)
  if (permanentCount > 0) lines.push(`${permanentCount} 项属于公共目录，将被永久删除且不可恢复。`)
  if (plan.skipped.length > 0) lines.push(`另有 ${plan.skipped.length} 项只读或受保护，将自动跳过。`)
  return lines.join('\n')
})

const requestBatchDelete = () => {
  if (isTrashView.value || batchDeleteSubmitting.value) return
  const plan = batchDeletePlan.value
  if (plan.deletable.length === 0) {
    showToast(plan.skipped.length > 0 ? '所选项目为只读或受保护，无法删除' : '请先选择要删除的项目', 'info')
    return
  }
  batchDeleteConfirm.value = true
  closeActionMenu()
}

const submitBatchDelete = async () => {
  if (batchDeleteSubmitting.value) return
  const plan = batchDeletePlan.value
  if (plan.deletable.length === 0) {
    batchDeleteConfirm.value = false
    return
  }
  const permanentPaths = new Set(
    plan.deletable.filter((item) => isAdminScope.value && isPublicItem(item)).map((item) => item.path),
  )
  batchDeleteSubmitting.value = true
  batchDeleteProgress.value = { done: 0, total: plan.deletable.length }
  const succeededPaths: string[] = []
  const failed: Array<{ name: string; error: string }> = []
  // 逐项调用既有单条删除接口：不新增后端，单项失败也不影响其余条目
  for (const item of plan.deletable) {
    try {
      await deleteWorkspaceEntry(item.path)
      succeededPaths.push(item.path)
    } catch (error: any) {
      failed.push({
        name: resolveItemDisplayName(item),
        error: error?.response?.data?.detail || '删除失败',
      })
    }
    batchDeleteProgress.value = {
      done: batchDeleteProgress.value.done + 1,
      total: plan.deletable.length,
    }
  }
  batchDeleteSubmitting.value = false
  batchDeleteConfirm.value = false

  // 成功项移出勾选；失败项保留，用户可以直接重试
  const next = new Set(selectedPaths.value)
  for (const path of succeededPaths) next.delete(path)
  selectedPaths.value = next

  const permanentDeleted = succeededPaths.filter((path) => permanentPaths.has(path)).length
  const trashed = succeededPaths.length - permanentDeleted
  const summary: string[] = []
  if (trashed > 0) summary.push(`${trashed} 项已移入回收站`)
  if (permanentDeleted > 0) summary.push(`${permanentDeleted} 项已永久删除`)
  if (plan.skipped.length > 0) summary.push(`${plan.skipped.length} 项只读已跳过`)
  if (summary.length > 0) showToast(summary.join('，'), 'success')
  if (failed.length > 0) {
    // failed.length 已 > 0，取首项只是让索引访问的类型成立
    const first = failed[0]
    showToast(`${failed.length} 项删除失败：${first?.name} — ${first?.error}`, 'error')
  }

  await fetchDirectory(currentPath.value, { preserveSearch: true })
}

/** 移动端长按弹出菜单后抑制松手时的合成 click（一次性消费 + 短超时兜底，不吞后续真实点击）。 */
let suppressNextClickUntil = 0
let suppressedClickEvent: Event | null = null
let longPressTriggered = false

const shouldSuppressSyntheticClick = (event?: MouseEvent): boolean => {
  if (event && event === suppressedClickEvent) return true
  if (Date.now() < suppressNextClickUntil) {
    suppressNextClickUntil = 0
    suppressedClickEvent = event ?? null
    return true
  }
  return false
}

const handleTouchStart = (event: TouchEvent, item: { path: string; name: string; is_dir: boolean }) => {
  if (!isMobile.value) return
  const parentPath = item.is_dir ? item.path : currentPath.value
  const itemAllowed = canManageItem(item) || isTrashListItem(item) || isTrashRootItem(item)
  if (!canCreateInPath(parentPath) && !itemAllowed) return
  longPressTriggered = false
  if (longPressTimer.value) {
    clearTimeout(longPressTimer.value)
    longPressTimer.value = null
  }
  // 必须在事件同步阶段读取坐标，避免 550ms 后 TouchList 失效
  const touch = event.touches[0]
  if (!touch) return
  const anchorX = touch.clientX
  const anchorY = touch.clientY
  longPressTimer.value = setTimeout(() => {
    longPressTimer.value = null
    longPressTriggered = true
    suppressedClickEvent = null
    suppressNextClickUntil = Date.now() + 400
    openContextMenu({ clientX: anchorX, clientY: anchorY } as MouseEvent, parentPath, item)
  }, 550)
}

const handleTouchMove = () => {
  if (longPressTimer.value) {
    clearTimeout(longPressTimer.value)
    longPressTimer.value = null
  }
}

const handleTouchEnd = (event?: TouchEvent) => {
  if (longPressTimer.value) {
    clearTimeout(longPressTimer.value)
    longPressTimer.value = null
  }
  // 浏览器合成的 mousedown/click 发生在松手（touchend）之后：
  // 长按已触发菜单时阻止默认合成鼠标事件（防 WorkspaceActionMenu 的 document mousedown 立刻关掉菜单），并刷新 click 抑制窗口
  if (longPressTriggered) {
    if (event?.cancelable) event.preventDefault()
    longPressTriggered = false
    suppressedClickEvent = null
    suppressNextClickUntil = Date.now() + 400
  }
}

const refreshDirectory = async (highlightPathArg?: string) => {
  if (highlightPathArg) setHighlightedPath(highlightPathArg)
  await fetchDirectory(currentPath.value || '', { preserveSearch: true })
  if (highlightPathArg) {
    setHighlightedPath(highlightPathArg)
  }
}

defineExpose({ refreshDirectory })

const sheetEnterFrom = computed(() => (isMobile.value ? 'translate-y-full' : 'translate-x-full'))
const sheetLeaveTo = computed(() => (isMobile.value ? 'translate-y-full' : 'translate-x-full'))

const pinButtonTitle = computed(() => {
  if (pinned.value) {
    return isMobile.value ? '取消钉住（恢复全屏抽屉）' : '取消钉住（恢复遮罩模式）'
  }
  return isMobile.value
    ? '钉住底部抽屉（去掉遮罩，可继续聊天）'
    : '钉住侧栏（去掉遮罩，可继续浏览聊天）'
})

const pinnedContainerClass = computed(() => {
  if (!pinned.value) return ''
  return isMobile.value
    ? 'fixed inset-x-0 bottom-0 max-w-full flex flex-col justify-end pointer-events-none'
    : 'fixed inset-y-0 right-0 max-w-full flex pointer-events-none'
})

const pinnedContainerStyle = computed(() => {
  if (!pinned.value || isMobile.value) return undefined
  return { right: `${Math.max(0, props.pinnedDockRight || 0)}px` }
})

const closeDrawer = () => {
  modelValue.value = false
}

const CANVAS_WIDTH_STORAGE_KEY = 'nanzi_workspace_browser_drawer_width'
const customWidth = ref<number | null>(null)
const isResizing = ref(false)

const loadCustomWidth = () => {
  if (typeof window === 'undefined') return
  const saved = localStorage.getItem(CANVAS_WIDTH_STORAGE_KEY)
  if (saved) {
    const parsed = parseInt(saved, 10)
    if (!isNaN(parsed) && parsed >= 320) {
      customWidth.value = parsed
      drawerWidth.value = parsed
    }
  }
}

const startResize = (e: MouseEvent) => {
  if (isMobile.value) return
  e.preventDefault()
  isResizing.value = true
  document.body.classList.add('select-none')
  window.addEventListener('mousemove', handleResizing)
  window.addEventListener('mouseup', stopResize)
}

const handleResizing = (e: MouseEvent) => {
  if (!isResizing.value) return
  const viewportWidth = window.innerWidth
  const newWidth = viewportWidth - e.clientX
  const minWidth = 320
  const maxWidth = Math.max(minWidth, viewportWidth - 300)
  const clampedWidth = Math.min(maxWidth, Math.max(minWidth, newWidth))
  customWidth.value = clampedWidth
  drawerWidth.value = clampedWidth
}

const stopResize = () => {
  if (!isResizing.value) return
  isResizing.value = false
  document.body.classList.remove('select-none')
  window.removeEventListener('mousemove', handleResizing)
  window.removeEventListener('mouseup', stopResize)
  if (customWidth.value) {
    localStorage.setItem(CANVAS_WIDTH_STORAGE_KEY, String(customWidth.value))
  }
}

const resetWidth = () => {
  customWidth.value = null
  drawerWidth.value = 448
  localStorage.removeItem(CANVAS_WIDTH_STORAGE_KEY)
}

const drawerPanelStyle = computed(() => {
  if (isMobile.value) return {}
  if (customWidth.value) {
    return {
      width: `${customWidth.value}px`,
      maxWidth: `calc(100vw - 300px)`,
    }
  }
  return {}
})

onMounted(() => {
  loadCustomWidth()
})

onUnmounted(() => {
  stopResize()
})
</script>

<template>
  <teleport to="body">
    <div
      v-show="modelValue"
      :style="pinnedContainerStyle"
      :class="[
        'z-[125]',
        pinned
          ? pinnedContainerClass
          : isMobile
            ? 'fixed inset-0 flex flex-col overflow-hidden'
            : 'fixed inset-0 overflow-hidden',
      ]"
    >
      <transition
        v-if="!pinned"
        enter-active-class="ease-out duration-300"
        enter-from-class="opacity-0"
        enter-to-class="opacity-100"
        leave-active-class="ease-in duration-200"
        leave-from-class="opacity-100"
        leave-to-class="opacity-0"
      >
        <div
          v-show="modelValue"
          :class="[
            'bg-gray-500/30 backdrop-blur-xs transition-opacity',
            isMobile ? 'flex-1 min-h-0 w-full' : 'absolute inset-0',
          ]"
          @click="closeDrawer"
        />
      </transition>

      <div
        :class="[
          pinned
            ? isMobile
              ? 'w-full flex pointer-events-auto min-h-0 max-h-[58%]'
              : 'h-full flex pointer-events-auto'
            : isMobile
              ? 'w-full flex justify-center min-h-0 max-h-[92%] shrink-0'
              : 'absolute inset-y-0 right-0 pl-0 sm:pl-10 max-w-full flex',
        ]"
      >
        <transition
          enter-active-class="transform transition ease-in-out duration-300"
          :enter-from-class="sheetEnterFrom"
          enter-to-class="translate-x-0 translate-y-0"
          leave-active-class="transform transition ease-in-out duration-300"
          leave-from-class="translate-x-0 translate-y-0"
          :leave-to-class="sheetLeaveTo"
        >
          <div
            v-show="modelValue"
            :class="[
              'bg-white dark:bg-gray-900 shadow-2xl flex flex-col relative z-10 min-h-0 pb-[env(safe-area-inset-bottom,0px)]',
              isResizing ? 'transition-none select-none' : 'transition-all duration-300',
              isMobile
                ? 'w-full max-w-none rounded-t-2xl border-t border-gray-200 dark:border-gray-800 h-full max-h-full'
                : 'w-screen max-w-[min(100vw,28rem)] h-full border-l border-gray-200 dark:border-gray-800',
            ]"
            :style="drawerPanelStyle"
          >
            <!-- Drag Overlay Guard during resizing -->
            <div v-if="isResizing" class="fixed inset-0 z-[300] cursor-col-resize select-none" />

            <!-- Resizer Handle Bar -->
            <div
              v-if="!isMobile"
              class="absolute top-0 bottom-0 -left-1.5 w-3 z-50 flex items-center justify-center cursor-col-resize group select-none touch-none transition-colors"
              :class="isResizing ? 'bg-primary/30' : 'hover:bg-primary/20'"
              title="按住左右拖拽调整工作空间宽度（双击重置）"
              @mousedown="startResize"
              @dblclick="resetWidth"
            >
              <div
                class="w-1 h-8 rounded-full transition-all flex flex-col items-center justify-center gap-0.5"
                :class="isResizing ? 'bg-primary scale-110 shadow-sm' : 'bg-gray-300 dark:bg-gray-600 group-hover:bg-primary group-hover:scale-105'"
              >
                <div class="w-0.5 h-0.5 rounded-full bg-white dark:bg-gray-900" />
                <div class="w-0.5 h-0.5 rounded-full bg-white dark:bg-gray-900" />
                <div class="w-0.5 h-0.5 rounded-full bg-white dark:bg-gray-900" />
              </div>
            </div>
            <div
              v-if="isMobile"
              class="shrink-0 flex justify-center pt-2 pb-1"
              aria-hidden="true"
            >
              <div class="w-10 h-1 rounded-full bg-gray-300 dark:bg-gray-600" />
            </div>

            <div
              class="shrink-0 px-4 py-3 sm:py-4 border-b border-gray-200 dark:border-gray-800 bg-gray-50/50 dark:bg-gray-800/20 flex items-center justify-between gap-2"
            >
              <span class="text-sm font-bold text-gray-900 dark:text-gray-100 flex items-center gap-1.5 select-none min-w-0">
                <ComputerDesktopIcon class="h-5 w-5 flex-shrink-0 text-primary" aria-hidden="true" />
                <span class="truncate">浏览工作空间</span>
                <span
                  v-if="pinned"
                  class="hidden sm:inline-flex shrink-0 items-center px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-wide whitespace-nowrap text-primary bg-primary/5 border border-primary/10 dark:text-primary-hover dark:bg-primary/10 dark:border-primary/20"
                >
                  已钉住
                </span>
              </span>
              <div class="flex items-center gap-2 flex-shrink-0">
                <label
                  class="hidden sm:flex items-center gap-1.5 text-[10px] text-gray-500 dark:text-gray-400 cursor-pointer select-none whitespace-nowrap"
                  title="开启后确认添加不会关闭侧栏，可连续选择"
                >
                  <input
                    v-model="keepOpenOnSelect"
                    type="checkbox"
                    class="rounded border-gray-300 text-primary focus:ring-primary/30"
                  />
                  添加后保持
                </label>
                <button
                  type="button"
                  class="hidden sm:inline-flex text-gray-400 hover:text-primary dark:hover:text-primary p-1 rounded-md hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
                  :class="{ 'text-primary dark:text-primary bg-primary/5 dark:bg-blue-500/10': pinned }"
                  :title="pinButtonTitle"
                  :aria-label="pinned ? '取消钉住' : '钉住侧栏'"
                  @click="pinned = !pinned"
                >
                  <svg
                    v-if="pinned"
                    class="h-5 w-5 -rotate-45"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                    stroke-width="2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M12 17v5" />
                    <path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v3.76" />
                  </svg>
                  <svg
                    v-else
                    class="h-5 w-5"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                    stroke-width="2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M12 17v5" />
                    <path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v3.76" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="text-gray-400 hover:text-gray-500 dark:hover:text-gray-300 p-1.5 rounded-md hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
                  title="关闭 (Esc)"
                  aria-label="关闭工作空间"
                  @click="closeDrawer"
                >
                  <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M6 18L18 6M6 6l12 12" />
                  </svg>
                </button>
              </div>
            </div>

            <div class="workspace-drawer-scroll flex-1 overflow-y-auto overscroll-y-contain p-3 sm:p-4 bg-white dark:bg-gray-900/60 min-h-0 touch-pan-y flex flex-col">
              <!-- 「我的空间 / 团队空间」：两个不同的根、两套权限模型，用 tab 明确切开。
                   没有任何团队空间时整行不渲染——不给一个点进去是空列表的入口。 -->
              <div
                v-if="showScopeTabs"
                class="mb-2 flex shrink-0 items-center gap-1 border-b border-gray-100 dark:border-gray-800"
                role="tablist"
                aria-label="工作空间范围"
              >
                <button
                  type="button"
                  role="tab"
                  class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 py-1.5 text-[11.5px] font-bold transition-colors"
                  :class="scopeTab === 'mine'
                    ? 'border-primary text-primary'
                    : 'border-transparent text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
                  :aria-selected="scopeTab === 'mine'"
                  @click="switchScope('mine')"
                >我的空间</button>
                <button
                  type="button"
                  role="tab"
                  class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 py-1.5 text-[11.5px] font-bold transition-colors"
                  :class="scopeTab === 'team'
                    ? 'border-primary text-primary'
                    : 'border-transparent text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
                  :aria-selected="scopeTab === 'team'"
                  @click="switchScope('team')"
                >
                  团队空间
                  <span
                    class="rounded-full px-1 text-[9px] font-semibold leading-4"
                    :class="scopeTab === 'team' ? 'bg-primary/10 text-primary' : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'"
                    :title="`共 ${teamSpaces.length} 个团队空间`"
                  >{{ teamSpaces.length }}</span>
                </button>
              </div>
              <!-- 「我的空间」与团队面板用**同源**守卫：tab 行（`showScopeTabs`）一旦消失，
                   这里必须无条件显示，否则「我的空间」和「团队空间」会一起被藏起来
                   —— 用户就被困在空面板里（见 switchScope 的空列表回退）。 -->
              <div v-show="scopeTab === 'mine' || !showScopeTabs" class="flex flex-col flex-1 min-h-0">
                <div
                  v-if="isTrashView"
                  class="mb-2 px-2.5 py-2 rounded-lg text-[10px] text-amber-700 dark:text-amber-300 bg-amber-50 dark:bg-amber-500/10 border border-amber-200/60 dark:border-amber-500/20 shrink-0 flex items-center justify-between gap-2"
                >
                  <span>已删文件暂存于此，可恢复至目录根，或永久删除。</span>
                  <button
                    v-if="displayItems.length > 0"
                    type="button"
                    class="shrink-0 px-2 py-1 rounded-md text-[10px] font-bold text-red-600 dark:text-red-400 bg-white/80 dark:bg-gray-900/60 border border-red-200/60 dark:border-red-500/30 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors focus:outline-none"
                    @click="confirmEmptyTrash"
                  >
                    清空回收站
                  </button>
                </div>

                <div class="flex items-center gap-2 mb-2 shrink-0">
                  <div class="flex items-center space-x-2 px-2 py-1.5 bg-gray-50 dark:bg-gray-800/50 rounded-lg border border-gray-100 dark:border-gray-800 flex-1 min-w-0 overflow-x-auto no-scrollbar">
                    <button
                      ref="quickNavTriggerRef"
                      type="button"
                      class="inline-flex items-center gap-0.5 px-1.5 py-1 rounded-md text-[10px] font-bold shrink-0 transition-colors focus:outline-none"
                      :class="quickNavOpen || recentFilesOpen
                        ? 'text-primary bg-primary/10'
                        : 'text-gray-500 hover:text-primary hover:bg-gray-200/70 dark:hover:bg-gray-700'"
                      title="快捷入口"
                      aria-label="快捷入口"
                      aria-haspopup="menu"
                      :aria-expanded="quickNavOpen ? 'true' : 'false'"
                      @click.stop="toggleQuickNavMenu"
                    >
                      <span>快捷</span>
                      <svg
                        class="w-3 h-3 transition-transform"
                        :class="quickNavOpen ? 'rotate-180' : ''"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                        aria-hidden="true"
                      >
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M19 9l-7 7-7-7" />
                      </svg>
                    </button>
                    <span class="text-gray-300 dark:text-gray-700 shrink-0">|</span>
                    <button
                      class="p-1 rounded hover:bg-gray-200 dark:hover:bg-gray-700 text-gray-500 disabled:opacity-30 disabled:hover:bg-transparent transition-colors shrink-0"
                      :disabled="isRoot || loading"
                      title="返回上一级"
                      @click="goParent"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M15 19l-7-7 7-7" />
                      </svg>
                    </button>
                    <span class="text-gray-300 dark:text-gray-700 shrink-0">|</span>
                    <div class="flex items-center space-x-1 whitespace-nowrap text-xs min-w-0 flex-1 overflow-x-auto no-scrollbar">
                      <template v-for="(crumb, idx) in breadcrumbs" :key="idx">
                        <span v-if="idx > 0" class="text-gray-400 dark:text-gray-600">/</span>
                        <button
                          v-if="crumb.navigable"
                          class="font-medium hover:text-primary transition-colors focus:outline-none"
                          :class="idx === breadcrumbs.length - 1 ? 'text-gray-800 dark:text-gray-200 font-bold' : 'text-gray-400 dark:text-gray-500'"
                          :disabled="loading"
                          @click="clickBreadcrumb(crumb.path)"
                        >
                          {{ crumb.name }}
                        </button>
                        <span
                          v-else
                          class="font-medium text-gray-400/70 dark:text-gray-500/70 cursor-default select-none"
                          :class="idx === breadcrumbs.length - 1 ? 'text-gray-600 dark:text-gray-400 font-bold' : ''"
                          title="无权访问该目录"
                        >
                          {{ crumb.name }}
                        </span>
                      </template>
                      <span
                        v-if="!currentPathWritable && !isVirtualRoot"
                        class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-bold bg-amber-50 dark:bg-amber-500/10 text-amber-700 dark:text-amber-300 ring-1 ring-amber-200/60 dark:ring-amber-500/20 shrink-0 ml-auto"
                        title="当前处于公共只读目录，禁止新建、修改或删除"
                      >
                         只读
                      </span>
                    </div>
                  </div>
                </div>

                <div class="flex items-center gap-2 mb-2 shrink-0">
                  <div class="relative flex-1 min-w-0">
                    <span class="absolute inset-y-0 left-0 pl-2.5 flex items-center pointer-events-none text-gray-400">
                      <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                      </svg>
                    </span>
                    <input
                      v-model="searchQuery"
                      type="search"
                      placeholder="搜索文件名..."
                      class="w-full pl-8 pr-8 py-2 text-xs bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 rounded-lg focus:ring-2 focus:ring-primary/30 focus:border-primary focus:outline-none transition-all"
                    />
                    <button
                      v-if="searchQuery"
                      type="button"
                      class="absolute inset-y-0 right-0 pr-2.5 flex items-center text-gray-400 hover:text-gray-600 dark:hover:text-gray-200"
                      title="清除搜索"
                      @click="clearSearch"
                    >
                      <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" />
                      </svg>
                    </button>
                  </div>
                  <button
                    type="button"
                    class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-gray-200 bg-white text-gray-500 transition-colors hover:border-primary/30 hover:text-primary disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
                    :disabled="loading || searchLoading"
                    title="刷新当前目录"
                    aria-label="刷新当前目录"
                    @click="refreshDirectory()"
                  >
                    <ArrowPathIcon class="h-4 w-4" :class="{ 'animate-spin': loading }" aria-hidden="true" />
                  </button>
                  <label
                    class="inline-flex items-center gap-1 shrink-0 text-[10px] font-bold text-gray-500 dark:text-gray-400 cursor-pointer select-none"
                    title="搜索时是否包含子目录"
                  >
                    <input
                      v-model="includeSubdirs"
                      type="checkbox"
                      class="rounded border-gray-300 text-primary focus:ring-primary/30"
                    />
                    含子目录
                  </label>
                  <label
                    class="inline-flex items-center gap-1 shrink-0 text-[10px] font-bold cursor-pointer select-none"
                    :class="showTypeFilter || isTypeFilterActive ? 'text-primary' : 'text-gray-500 dark:text-gray-400'"
                    title="显示文件类型筛选"
                  >
                    <input
                      v-model="showTypeFilter"
                      type="checkbox"
                      class="rounded border-gray-300 text-primary focus:ring-primary/30"
                    />
                    类型
                  </label>
                  <label
                    v-if="!isTrashView && !isVirtualRoot"
                    class="inline-flex items-center gap-1 shrink-0 text-[10px] font-bold cursor-pointer select-none"
                    :class="showHidden ? 'text-primary' : 'text-gray-500 dark:text-gray-400'"
                    title="显示以 . 开头的隐藏文件与目录（系统保留项始终屏蔽）"
                  >
                    <input
                      v-model="showHidden"
                      type="checkbox"
                      class="rounded border-gray-300 text-primary focus:ring-primary/30"
                    />
                    隐藏
                    <span
                      v-if="hiddenCount > 0"
                      class="rounded-full px-1 text-[9px] font-semibold leading-3.5"
                      :class="showHidden ? 'bg-primary/15 text-primary' : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'"
                    >{{ showHidden ? `+${hiddenCount}` : hiddenCount }}</span>
                  </label>
                </div>

                <div
                  v-if="showTypeFilter"
                  class="flex items-center gap-1.5 mb-2 shrink-0 min-w-0"
                >
                  <div class="flex-1 min-w-0 overflow-x-auto no-scrollbar">
                    <div class="flex items-center gap-1.5 pr-1">
                      <button
                        v-for="opt in TYPE_FILTER_OPTIONS"
                        :key="opt.key"
                        type="button"
                        class="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[9px] font-bold border transition-all whitespace-nowrap focus:outline-none"
                        :class="typeFilter === opt.key
                          ? 'bg-primary/10 border-primary/30 text-primary shadow-sm'
                          : 'bg-white dark:bg-gray-900 border-gray-200 dark:border-gray-700 text-gray-500 hover:border-primary/20 hover:text-primary'"
                        @click="setTypeFilter(opt.key)"
                      >
                        <component :is="opt.icon" class="h-3 w-3" aria-hidden="true" />
                        {{ opt.label }}
                      </button>
                    </div>
                  </div>
                </div>

                <div v-if="isSearchActive || isTypeFilterActive" class="flex items-center justify-between px-1 mb-2 text-[10px] text-gray-400 shrink-0">
                  <span>
                    <template v-if="isRecursiveListingActive && searchLoading">正在搜索...</template>
                    <template v-else>
                      找到 {{ displayItems.length }} 项
                      <span v-if="isTypeFilterActive" class="text-primary/80">（{{ activeTypeFilterLabel }}）</span>
                    </template>
                    <span v-if="searchTruncated" class="text-amber-600 dark:text-amber-400 ml-1">（结果已截断，请缩小范围）</span>
                  </span>
                  <span v-if="isRecursiveListingActive" class="font-mono truncate max-w-[50%]">{{ isRoot && scope === 'user_scoped' ? '全部授权目录' : currentPath }}</span>
                  <span v-else-if="isSearchActive">仅当前目录</span>
                </div>

                <div class="flex-1 min-h-[240px] border border-gray-100 dark:border-gray-800 rounded-xl overflow-hidden flex flex-col relative bg-gray-50/10">
                  <div class="flex items-center justify-start border-b border-gray-100 px-3 py-2 dark:border-gray-800">
                    <div class="inline-flex rounded-lg border border-gray-200 bg-white p-0.5 dark:border-gray-700 dark:bg-gray-900" role="group" aria-label="文件视图">
                      <button
                        type="button"
                        class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-bold transition-colors"
                        :class="viewMode === 'list' ? 'bg-primary/10 text-primary' : 'text-gray-500 hover:text-primary'"
                        title="切换到列表视图"
                        aria-label="切换到列表视图"
                        @click="viewMode = 'list'"
                      >
                        <ListBulletIcon class="h-3.5 w-3.5" aria-hidden="true" />
                        列表
                      </button>
                      <button
                        type="button"
                        class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-bold transition-colors"
                        :class="viewMode === 'grid' ? 'bg-primary/10 text-primary' : 'text-gray-500 hover:text-primary'"
                        title="切换到文件夹视图"
                        aria-label="切换到文件夹视图"
                        @click="viewMode = 'grid'"
                      >
                        <Squares2X2Icon class="h-3.5 w-3.5" aria-hidden="true" />
                        文件夹
                      </button>
                    </div>
                  </div>
                  <div v-if="viewMode === 'list'" class="grid grid-cols-12 gap-2 px-4 py-2 border-b border-gray-100 dark:border-gray-800 bg-gray-50/50 dark:bg-gray-900/20 text-[10px] font-bold text-gray-400 tracking-wider shrink-0">
                    <div v-if="multiSelectMode" class="col-span-1 flex items-center">
                      <input
                        type="checkbox"
                        class="rounded border-gray-300 text-primary"
                        :checked="batchSelectAllState === 'all'"
                        :indeterminate="batchSelectAllState === 'partial'"
                        :disabled="batchSelectablePaths.length === 0"
                        :title="batchSelectAllState === 'all' ? '取消全选' : '全选当前列表'"
                        :aria-label="batchSelectAllState === 'all' ? '取消全选' : '全选当前列表'"
                        @click.stop="toggleSelectAllItems"
                      >
                    </div>
                    <button
                      type="button"
                      class="inline-flex items-center gap-1 text-left hover:text-primary transition-colors focus:outline-none"
                      :class="[
                        multiSelectMode ? 'col-span-6 sm:col-span-5' : 'col-span-7 sm:col-span-6',
                        sortKey === 'name' ? 'text-primary' : '',
                      ]"
                      @click="toggleSort('name')"
                    >
                      <span>名称</span>
                      <span v-if="activeSortArrow('name')" class="text-[9px] opacity-80 ml-0.5">{{ activeSortArrow('name') }}</span>
                    </button>
                    <button
                      type="button"
                      class="col-span-2 hidden sm:inline-flex items-center hover:text-primary transition-colors focus:outline-none"
                      :class="sortKey === 'type' ? 'text-primary' : ''"
                      @click="toggleSort('type')"
                    >
                      <span>类型</span>
                      <span v-if="activeSortArrow('type')" class="text-[9px] opacity-80 ml-0.5">{{ activeSortArrow('type') }}</span>
                    </button>
                    <div class="col-span-5 sm:col-span-4 text-right leading-tight">
                      <button
                        type="button"
                        class="inline-flex items-center justify-end w-full hover:text-primary transition-colors focus:outline-none"
                        :class="sortKey === 'size' ? 'text-primary' : ''"
                        @click="toggleSort('size')"
                      >
                        <span>大小</span>
                        <span v-if="activeSortArrow('size')" class="text-[9px] opacity-80 ml-0.5">{{ activeSortArrow('size') }}</span>
                      </button>
                      <button
                        type="button"
                        class="inline-flex items-center justify-end w-full text-[9px] font-normal mt-0.5 hover:text-primary transition-colors focus:outline-none"
                        :class="sortKey === 'mtime' ? 'text-primary font-bold' : 'text-gray-300 dark:text-gray-600'"
                        @click="toggleSort('mtime')"
                      >
                        <span>修改时间</span>
                        <span v-if="activeSortArrow('mtime')" class="opacity-80 ml-0.5">{{ activeSortArrow('mtime') }}</span>
                      </button>
                    </div>
                  </div>

                  <div
                    v-if="loading || (isRecursiveListingActive && searchLoading)"
                    class="absolute inset-0 bg-white/70 dark:bg-gray-900/70 z-10 flex items-center justify-center"
                  >
                    <div class="flex flex-col items-center space-y-2">
                      <div class="w-8 h-8 border-4 border-primary border-t-transparent rounded-full animate-spin" />
                      <span class="text-xs text-gray-400 font-medium">正在读取文件系统...</span>
                    </div>
                  </div>

                  <div v-if="viewMode === 'list'" class="flex-1 overflow-y-auto custom-scrollbar p-1 pb-16 min-h-0" @contextmenu="handleListContextMenu" @scroll.passive="closeActionMenu">
                    <div v-if="displayItems.length === 0 && !searchLoading" class="h-full flex flex-col items-center justify-center text-gray-400 py-12 px-4">
                      <span class="text-4xl mb-2">{{ isRecursiveListingActive || isSearchActive ? '🔍' : '📂' }}</span>
                      <span class="text-xs font-bold">{{ displayEmptyHint }}</span>
                      <div v-if="currentPathWritable && !isRecursiveListingActive && !isSearchActive" class="mt-4 flex flex-wrap items-center justify-center gap-2">
                        <button type="button" class="px-3 py-1.5 rounded-lg text-[10px] font-bold bg-primary text-white" @click="createDialog = { kind: 'file', parentPath: currentPath, name: '未命名.md' }">新建文件</button>
                        <button type="button" class="px-3 py-1.5 rounded-lg text-[10px] font-bold border border-gray-200 dark:border-gray-700" @click="createDialog = { kind: 'dir', parentPath: currentPath, name: '新建文件夹' }">新建文件夹</button>
                        <button type="button" class="px-3 py-1.5 rounded-lg text-[10px] font-bold border border-gray-200 dark:border-gray-700" @click="openUploadPicker()">上传文件</button>
                      </div>
                    </div>

                    <div v-else class="space-y-0.5">
                      <div
                        v-for="item in paginatedDisplayItems"
                        :key="item.path"
                        class="grid grid-cols-12 gap-2 px-3 py-2 rounded-lg cursor-pointer transition-all duration-150 select-none group items-center"
                        :class="[
                          selectedItem?.path === item.path || selectedPaths.has(item.path) || highlightedPath === item.path
                            ? 'bg-primary/10 dark:bg-primary/20 ring-1 ring-primary/20'
                            : 'hover:bg-gray-100/50 dark:hover:bg-gray-800/40',
                        ]"
                        @click="onItemRowClick(item, $event)"
                        @dblclick="handleDoubleClick(item)"
                        @contextmenu="handleItemContextMenu($event, item)"
                        @touchstart.passive="handleTouchStart($event, item)"
                        @touchend="handleTouchEnd($event)"
                        @touchcancel="handleTouchEnd($event)"
                        @touchmove="handleTouchMove"
                      >
                        <div v-if="multiSelectMode" class="col-span-1 flex items-center">
                          <input type="checkbox" class="rounded border-gray-300 text-primary" :checked="selectedPaths.has(item.path)" @click.stop="toggleMultiSelect(item)">
                        </div>
                        <template v-for="visual in [getRowVisual(item)]" :key="item.path + '-visual'">
                          <div
                            class="flex items-start gap-2.5 min-w-0"
                            :class="multiSelectMode ? 'col-span-6 sm:col-span-5' : 'col-span-7 sm:col-span-6'"
                          >
                            <div
                              class="w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0 ring-1 text-[9px] font-semibold tracking-tight leading-none mt-0.5 transition-opacity"
                              :class="[visual.iconBg, visual.iconRing, isHiddenEntry(item) ? 'opacity-65 group-hover:opacity-100' : '']"
                            >
                              <component :is="visual.icon" class="h-3.5 w-3.5" aria-hidden="true" />
                            </div>
                            <div class="min-w-0 flex-1">
                              <div class="flex items-center gap-1.5 min-w-0">
                                <div
                                  class="text-xs font-medium break-all leading-snug"
                                  :class="[
                                    selectedItem?.path === item.path
                                      ? 'text-primary font-bold'
                                      : isHiddenEntry(item)
                                        ? 'font-mono text-gray-500 dark:text-gray-300'
                                        : 'text-gray-700 dark:text-gray-200',
                                  ]"
                                  :title="resolveItemDisplayName(item)"
                                >
                                  {{ resolveItemDisplayName(item) }}
                                </div>
                                <span
                                  v-if="isHiddenEntry(item)"
                                  class="shrink-0 rounded-full border border-dashed border-gray-300 bg-gray-50 px-1 py-0.5 text-[9px] font-medium leading-none text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400"
                                >隐藏</span>
                              </div>
                              <span
                                v-if="item.is_user_workspace"
                                class="inline-flex mt-1 px-1.5 py-0.5 rounded-md text-[9px] font-bold bg-primary/10 text-primary ring-1 ring-primary/20"
                                title="当前登录用户的 AI 会话工作目录"
                              >
                                用户工作目录
                              </span>
                              <span
                                v-else-if="isPublicItem(item)"
                                class="inline-flex items-center gap-1 mt-1 px-1.5 py-0.5 rounded-md text-[9px] font-bold bg-amber-50 dark:bg-amber-500/10 text-amber-700 dark:text-amber-300 ring-1 ring-amber-200/60 dark:ring-amber-500/20"
                                :title="isAdminScope ? '公共目录（管理员可编辑）' : '公共只读目录或资源，禁止修改或删除'"
                              >
                                <span>公共目录</span>
                                <span v-if="!isAdminScope" class="text-[8px] opacity-75 font-normal">· 只读</span>
                              </span>
                              <span
                                v-if="isSessionDirItem(item)"
                                class="inline-flex sm:hidden mt-1 px-1.5 py-0.5 rounded-md text-[9px] font-bold bg-sky-50 dark:bg-primary/10 text-primary-dark dark:text-sky-300 ring-1 ring-sky-200/60 dark:ring-primary/20"
                              >
                                会话目录
                              </span>
                              <div
                                v-if="isRecursiveListingActive && getItemLocationHint(item.path)"
                                class="text-[9px] text-gray-400 dark:text-gray-500 mt-0.5 truncate font-mono"
                                :title="item.path"
                              >
                                 {{ getItemLocationHint(item.path) }}
                              </div>
                            </div>
                          </div>
                          <div class="col-span-2 hidden sm:flex items-center">
                            <span
                              class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-bold whitespace-nowrap"
                              :class="[visual.badgeBg, visual.badgeText]"
                            >
                              {{ visual.label }}
                            </span>
                          </div>
                        </template>
                        <div class="col-span-5 sm:col-span-4 flex items-center justify-end gap-1.5">
                          <div class="text-right text-[10px] font-mono text-gray-400 dark:text-gray-500 leading-tight whitespace-nowrap">
                            <div>{{ item.is_dir ? '—' : formatSize(item.size) }}</div>
                            <div class="text-[9px] text-gray-400/80 dark:text-gray-500/80">{{ formatTime(item.mtime) }}</div>
                          </div>
                          <button
                            v-if="!multiSelectMode && (shouldShowRowActions(item) || !isMobile)"
                            type="button"
                            class="relative p-1 rounded-md border shadow-sm transition-colors before:absolute before:-inset-1.5 before:content-[''] focus:outline-none focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-primary/40"
                            :class="[
                              isRowActionMenuOpen(item)
                                ? 'border-primary/60 bg-primary/10 text-primary opacity-100'
                                : 'border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-500 dark:text-gray-400 hover:border-primary/50 hover:bg-primary/5 hover:text-primary',
                              shouldShowRowActions(item)
                                ? 'opacity-100'
                                : 'opacity-40 group-hover:opacity-100 group-focus-within:opacity-100',
                            ]"
                            aria-haspopup="menu"
                            aria-label="更多操作"
                            :aria-expanded="isRowActionMenuOpen(item) ? 'true' : 'false'"
                            :title="`${resolveItemDisplayName(item)} 的更多操作`"
                            @mousedown.stop
                            @click.stop="toggleRowActionMenu($event, item)"
                          >
                            <EllipsisVerticalIcon class="h-4 w-4" aria-hidden="true" />
                          </button>
                        </div>
                      </div>
                      <div v-if="hasMoreListItems" class="py-3 text-center">
                        <button type="button" class="text-[10px] font-bold text-primary hover:opacity-80" @click="loadMoreListItems">
                          加载更多 ({{ paginatedDisplayItems.length }}/{{ sortedDisplayItems.length }})
                        </button>
                      </div>
                    </div>
                  </div>

                  <div v-else class="flex-1 overflow-y-auto custom-scrollbar p-2 pb-16 min-h-0" @contextmenu="handleListContextMenu" @scroll.passive="closeActionMenu">
                    <div v-if="displayItems.length === 0 && !searchLoading" class="h-full flex flex-col items-center justify-center text-gray-400 py-12 px-4">
                      <span class="text-4xl mb-2">{{ isRecursiveListingActive || isSearchActive ? '🔍' : '📂' }}</span>
                      <span class="text-xs font-bold">{{ displayEmptyHint }}</span>
                    </div>
                    <div v-else class="grid grid-cols-2 gap-2 sm:grid-cols-3">
                      <div
                        v-for="item in paginatedDisplayItems"
                        :key="item.path"
                        class="group min-w-0 cursor-pointer rounded-xl border bg-white p-2.5 transition-all hover:border-primary/30 hover:bg-primary/5 dark:bg-gray-900/40"
                        :class="[
                          selectedItem?.path === item.path || selectedPaths.has(item.path) || highlightedPath === item.path
                            ? 'border-primary/40 bg-primary/10 ring-1 ring-primary/20'
                            : isHiddenEntry(item)
                              ? 'border-dashed border-gray-300 bg-gray-50/40 dark:border-gray-700'
                              : 'border-gray-100 dark:border-gray-800',
                        ]"
                        @click="onItemRowClick(item, $event)"
                        @dblclick="handleDoubleClick(item)"
                        @contextmenu="handleItemContextMenu($event, item)"
                        @touchstart.passive="handleTouchStart($event, item)"
                        @touchend="handleTouchEnd($event)"
                        @touchcancel="handleTouchEnd($event)"
                        @touchmove="handleTouchMove"
                      >
                        <div class="flex items-start justify-between gap-1">
                          <div
                            class="flex h-10 w-10 items-center justify-center rounded-lg text-[9px] font-semibold tracking-tight leading-none transition-opacity"
                            :class="[getRowVisual(item).iconBg, getRowVisual(item).iconRing, isHiddenEntry(item) ? 'opacity-65 group-hover:opacity-100' : '']"
                          >
                            <component
                              :is="rowIcon(item)"
                              class="h-4 w-4"
                              aria-hidden="true"
                            />
                          </div>
                          <span
                            v-if="isHiddenEntry(item) && !multiSelectMode"
                            class="rounded-full border border-dashed border-gray-300 bg-gray-50 px-1 py-0.5 text-[9px] font-medium leading-none text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400"
                          >隐藏</span>
                          <input
                            v-if="multiSelectMode"
                            type="checkbox"
                            class="mt-1 rounded border-gray-300 text-primary"
                            :checked="selectedPaths.has(item.path)"
                            @click.stop="toggleMultiSelect(item)"
                          >
                        </div>
                        <div
                          class="mt-2 truncate text-xs font-bold"
                          :class="isHiddenEntry(item) ? 'font-mono text-gray-500 dark:text-gray-300' : 'text-gray-700 dark:text-gray-200'"
                          :title="resolveItemDisplayName(item)"
                        >
                          {{ resolveItemDisplayName(item) }}
                        </div>
                        <div class="mt-1 flex items-center justify-between gap-1 text-[9px] text-gray-400">
                          <span class="truncate">{{ item.is_dir ? '文件夹' : formatSize(item.size) }}</span>
                          <span v-if="isRecursiveListingActive" class="max-w-[55%] truncate" :title="item.path">{{ getItemLocationHint(item.path) }}</span>
                        </div>
                      </div>
                    </div>
                    <div v-if="hasMoreListItems" class="py-3 text-center">
                      <button type="button" class="text-[10px] font-bold text-primary hover:opacity-80" @click="loadMoreListItems">
                        加载更多 ({{ paginatedDisplayItems.length }}/{{ sortedDisplayItems.length }})
                      </button>
                    </div>
                  </div>

                  <div class="absolute bottom-3 right-3 z-20 flex flex-col items-end gap-2 pointer-events-none">
                    <!-- 多选操作条：「全选」常驻（没选任何项时也要能全选），删除/挂载按可用性出现 -->
                    <div
                      v-if="multiSelectMode"
                      class="pointer-events-auto flex items-center gap-1 rounded-full border border-gray-200 bg-white/95 px-1.5 py-1 shadow-lg ring-1 ring-black/5 dark:border-gray-700 dark:bg-gray-900/95"
                    >
                      <button
                        type="button"
                        class="rounded-full px-2.5 py-1.5 text-[11px] font-bold text-gray-600 transition-colors hover:bg-gray-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:opacity-40 dark:text-gray-300 dark:hover:bg-gray-800"
                        :disabled="batchSelectablePaths.length === 0"
                        :title="batchSelectAllState === 'all' ? '取消全选当前列表' : '全选当前列表'"
                        @click="toggleSelectAllItems"
                      >
                        {{ batchSelectAllState === 'all' ? '取消全选' : '全选' }}
                      </button>
                      <span class="h-4 w-px bg-gray-200 dark:bg-gray-700" aria-hidden="true" />
                      <button
                        v-if="!isTrashView"
                        type="button"
                        class="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] font-bold text-red-600 transition-colors hover:bg-red-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-400/40 disabled:cursor-not-allowed disabled:opacity-40 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-400 dark:hover:bg-red-500/20"
                        :disabled="batchDeletePlan.deletable.length === 0 || batchDeleteSubmitting"
                        :title="batchDeletePlan.deletable.length === 0 ? '请选择可删除的项目' : '批量删除所选项目'"
                        @click="requestBatchDelete"
                      >
                        <TrashIcon class="h-3.5 w-3.5" aria-hidden="true" />
                        批量删除 ({{ batchDeletePlan.deletable.length }})
                      </button>
                      <button
                        v-if="batchSelectedItems.length > 0"
                        type="button"
                        class="inline-flex items-center gap-1.5 rounded-full border border-primary/20 bg-primary px-3 py-1.5 text-[11px] font-bold text-white shadow-primary/20 transition-all hover:brightness-105 active:scale-[0.98] focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                        @click="mountSelectedBatch"
                      >
                        批量挂载 ({{ batchSelectedItems.length }})
                      </button>
                    </div>
                    <button
                      type="button"
                      class="pointer-events-auto flex h-11 w-11 items-center justify-center rounded-full border shadow-lg transition-all active:scale-95"
                      :class="multiSelectMode
                        ? 'border-primary bg-primary text-white shadow-primary/25'
                        : 'border-gray-200 bg-white text-gray-600 hover:border-primary/30 hover:text-primary dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300 dark:shadow-black/30'"
                      :title="multiSelectMode ? '取消多选' : '多选'"
                      :aria-label="multiSelectMode ? '取消多选' : '多选'"
                      @click="toggleMultiSelectMode"
                    >
                      <XMarkIcon v-if="multiSelectMode" class="h-5 w-5" aria-hidden="true" />
                      <CheckCircleIcon v-else class="h-5 w-5" aria-hidden="true" />
                    </button>
                  </div>

                  <!-- 上传队列面板：传输中 / 服务端写入中 / 失败重试都在这里可见，
                       避免上传大文件时界面完全静默（用户无法区分「在传」和「卡死」） -->
                  <!-- 淡出交给 transition：自动清除时先播完 200ms 再移除 DOM，
                       否则面板「啪」地消失，最后一条状态来不及被看见 -->
                  <transition
                    enter-active-class="transition-opacity ease-out duration-150"
                    enter-from-class="opacity-0"
                    enter-to-class="opacity-100"
                    leave-active-class="transition-opacity ease-in duration-200"
                    leave-from-class="opacity-100"
                    leave-to-class="opacity-0"
                  >
                  <div
                    v-if="uploadSnapshot.tasks.length > 0"
                    class="absolute bottom-5 left-3 z-30 w-[min(22rem,calc(100%-1.5rem))] rounded-xl border border-gray-200 bg-white/95 shadow-lg ring-1 ring-black/5 backdrop-blur dark:border-gray-700 dark:bg-gray-900/95"
                    role="region"
                    aria-label="上传队列"
                  >
                    <div class="flex items-center justify-between gap-2 border-b border-gray-100 px-3 py-2 dark:border-gray-800">
                      <div class="flex min-w-0 items-center gap-2">
                        <span class="text-[11px] font-bold text-gray-700 dark:text-gray-200">
                          上传 {{ uploadSnapshot.aggregate.done }}/{{ uploadSnapshot.aggregate.total }}
                        </span>
                        <span class="truncate text-[10px] text-gray-400">
                          {{ formatBytes(uploadSnapshot.aggregate.loadedBytes) }} / {{ formatBytes(uploadSnapshot.aggregate.totalBytes) }}
                        </span>
                      </div>
                      <div class="flex items-center gap-1">
                        <button
                          type="button"
                          class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-gray-100 dark:hover:bg-gray-800"
                          @click="uploadPanelCollapsed = !uploadPanelCollapsed"
                        >{{ uploadPanelCollapsed ? '展开' : '收起' }}</button>
                        <button
                          v-if="!uploadSnapshot.aggregate.active"
                          type="button"
                          class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-gray-100 dark:hover:bg-gray-800"
                          @click="clearFinishedUploads()"
                        >清除已完成</button>
                      </div>
                    </div>

                    <div v-if="!uploadPanelCollapsed" class="max-h-56 space-y-2 overflow-y-auto px-3 py-2">
                      <div v-for="task in uploadSnapshot.tasks" :key="task.id" class="space-y-1">
                        <div class="flex items-center justify-between gap-2">
                          <span class="min-w-0 flex-1 truncate text-[11px] font-medium text-gray-700 dark:text-gray-200" :title="task.name">
                            {{ task.name }}
                          </span>
                          <button
                            v-if="uploadTaskActive(task.status)"
                            type="button"
                            class="shrink-0 rounded px-1.5 py-0.5 text-[10px] text-gray-400 transition-colors hover:text-red-500"
                            @click="cancelWorkspaceUpload(task.id)"
                          >取消</button>
                          <button
                            v-else-if="task.status === 'failed' || task.status === 'canceled'"
                            type="button"
                            class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold text-primary hover:underline"
                            @click="retryUploadTask(task.id)"
                          >重试</button>
                        </div>

                        <div class="h-1.5 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                          <div
                            class="h-full rounded-full transition-all"
                            :class="task.status === 'failed'
                              ? 'bg-red-400'
                              : task.status === 'canceled'
                                ? 'bg-gray-300 dark:bg-gray-600'
                                : task.status === 'committing'
                                  ? 'animate-pulse bg-primary/60'
                                  : 'bg-primary'"
                            :style="{ width: `${task.percent}%` }"
                          />
                        </div>

                        <div class="flex items-center justify-between gap-2 text-[10px]">
                          <span :class="task.status === 'failed' ? 'text-red-500' : 'text-gray-500 dark:text-gray-400'">
                            {{ uploadTaskStatusText(task.status) }}
                          </span>
                          <span class="truncate text-gray-400">{{ uploadTaskHint(task) }}</span>
                        </div>

                        <!-- 默认保留原名，只有重名才会改名：变了就必须显式说明，否则用户会以为传错了文件 -->
                        <div
                          v-if="task.status === 'done' && task.storedName && task.storedName !== task.name"
                          class="truncate text-[10px] text-gray-400"
                          :title="task.storedName"
                        >
                          已存为 {{ task.storedName }}（同名已存在，自动加后缀）
                        </div>
                      </div>
                    </div>
                  </div>
                  </transition>
                </div>
              </div>
              <!-- 团队空间（第一步：看得到 + 能浏览 + 能预览/下载）。
                   刻意不复用上面那一套列表：它的面包屑根、写权限判定、回收站语义全部以「本人工作区」
                   为前提，硬套会算错；而且团队目录的写权限是**逐目录**算的（深层可收窄），
                   「能不能上传」要跟着当前目录走，不能跟着 tab 走。 -->
              <div v-show="scopeTab === 'team' && showScopeTabs" class="flex flex-1 min-h-0 flex-col">
                <!-- 面包屑栏：第一段是空间名（不是 slug），末尾给当前目录的读写状态 -->
                <div class="mb-2 flex shrink-0 items-center gap-2">
                  <div class="flex min-w-0 flex-1 items-center space-x-2 overflow-x-auto rounded-lg border border-gray-100 bg-gray-50 px-2 py-1.5 no-scrollbar dark:border-gray-800 dark:bg-gray-800/50">
                    <button
                      v-if="teamInSpace"
                      type="button"
                      class="inline-flex shrink-0 items-center gap-0.5 rounded-md px-1.5 py-1 text-[10px] font-bold text-gray-500 transition-colors hover:bg-gray-200/70 hover:text-primary dark:hover:bg-gray-700"
                      title="返回团队空间列表"
                      @click="backToSpaceList"
                    >‹ 全部空间</button>
                    <span v-if="teamInSpace" class="shrink-0 text-gray-300 dark:text-gray-700">|</span>
                    <button
                      type="button"
                      class="shrink-0 rounded p-1 text-gray-500 transition-colors hover:bg-gray-200 disabled:opacity-30 disabled:hover:bg-transparent dark:hover:bg-gray-700"
                      :disabled="!teamCanGoParent || teamLoading"
                      title="返回上一级"
                      @click="teamGoParent"
                    >
                      <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M15 19l-7-7 7-7" />
                      </svg>
                    </button>
                    <span class="shrink-0 text-gray-300 dark:text-gray-700">|</span>
                    <div class="flex min-w-0 flex-1 items-center space-x-1 overflow-x-auto whitespace-nowrap text-xs no-scrollbar">
                      <template v-if="teamInSpace">
                        <template v-for="(crumb, idx) in teamBreadcrumbs" :key="crumb.ref">
                          <span v-if="idx > 0" class="text-gray-400 dark:text-gray-600">/</span>
                          <button
                            type="button"
                            class="font-medium transition-colors hover:text-primary focus:outline-none"
                            :class="idx === teamBreadcrumbs.length - 1 ? 'font-bold text-gray-800 dark:text-gray-200' : 'text-gray-400 dark:text-gray-500'"
                            :disabled="teamLoading"
                            @click="loadTeamDir(crumb.ref)"
                          >{{ crumb.name }}</button>
                        </template>
                      </template>
                      <span v-else class="font-bold text-gray-800 dark:text-gray-200">团队空间</span>
                      <span
                        v-if="teamInSpace && !teamWritable"
                        class="ml-auto inline-flex shrink-0 items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] font-bold text-amber-700 ring-1 ring-amber-200/60 dark:bg-amber-500/10 dark:text-amber-300 dark:ring-amber-500/20"
                        title="当前目录对你只读：可以查看与下载，不能新建、修改或删除"
                      >只读</span>
                    </div>
                  </div>
                </div>

                <!-- 空间列表层 -->
                <div v-if="!teamInSpace" class="min-h-[240px] flex-1">
                  <div v-if="teamLoadingSpaces" class="flex h-full items-center justify-center py-12 text-xs text-gray-400">
                    正在加载团队空间…
                  </div>
                  <div v-else-if="!teamSpaces.length" class="flex h-full flex-col items-center justify-center px-4 py-12 text-center text-gray-400">
                    <span class="mb-2 text-3xl opacity-50" aria-hidden="true">🗂</span>
                    <p class="text-xs">你还没有可访问的团队空间</p>
                    <p class="mt-1 text-[11px]">请在工作空间页请求空间所有者授权</p>
                  </div>
                  <div v-else class="space-y-1">
                    <button
                      v-for="space in teamSpaces"
                      :key="space.id"
                      type="button"
                      class="flex w-full items-center gap-2.5 rounded-xl border border-gray-100 bg-white px-3 py-2.5 text-left transition-colors dark:border-gray-800 dark:bg-gray-900/40"
                      :class="isTeamSpaceDisabled(space)
                        ? 'cursor-not-allowed opacity-60'
                        : 'hover:border-gray-200 hover:bg-gray-50 dark:hover:border-gray-700'"
                      :disabled="isTeamSpaceDisabled(space)"
                      :title="isTeamSpaceDisabled(space) ? '该空间已停用，无法访问' : undefined"
                      @click="openTeamSpace(space)"
                    >
                      <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/5 text-primary" aria-hidden="true">
                        <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M17 20h5v-2a3 3 0 00-5.36-1.86M17 20H7m10 0v-2c0-.66-.13-1.29-.36-1.86M7 20H2v-2a3 3 0 015.36-1.86M7 20v-2c0-.66.13-1.29.36-1.86m0 0a5 5 0 019.28 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z" />
                        </svg>
                      </span>
                      <span class="min-w-0 flex-1">
                        <span
                          class="block truncate text-[13px] font-bold"
                          :class="isTeamSpaceDisabled(space)
                            ? 'text-gray-400 line-through dark:text-gray-500'
                            : 'text-gray-800 dark:text-gray-100'"
                        >{{ space.name }}</span>
                        <span v-if="space.description" class="block truncate text-[11px] text-gray-400">{{ space.description }}</span>
                      </span>
                      <span
                        v-if="isTeamSpaceDisabled(space)"
                        class="shrink-0 rounded-full border border-gray-300 px-1.5 py-px text-[9px] font-normal text-gray-500 dark:border-gray-600 dark:text-gray-400"
                      >已停用</span>
                      <span
                        v-else-if="space.my_permission"
                        class="shrink-0 rounded-full border px-1.5 py-px text-[9px] font-normal"
                        :class="space.my_permission === 'write'
                          ? 'border-primary/20 text-primary/70 dark:border-primary/25 dark:text-primary-bright/70'
                          : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
                      >{{ space.my_permission === 'write' ? '可编辑' : '只读' }}</span>
                      <span class="shrink-0 text-gray-300 dark:text-gray-600" aria-hidden="true">›</span>
                    </button>
                  </div>
                </div>

                <!-- 空间内浏览层 -->
                <div v-else class="flex min-h-0 flex-1 flex-col">
                  <div class="mb-2 flex shrink-0 items-center gap-2">
                    <div class="relative min-w-0 flex-1">
                      <span class="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-2.5 text-gray-400">
                        <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                        </svg>
                      </span>
                      <input
                        v-model="teamKeyword"
                        type="search"
                        placeholder="在当前目录内搜索文件名…"
                        class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-8 pr-2 text-xs transition-all focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/30 dark:border-gray-700 dark:bg-gray-900"
                      >
                    </div>
                    <label
                      v-if="!isTeamTrashView"
                      class="inline-flex shrink-0 cursor-pointer select-none items-center gap-1 rounded-lg border px-2 py-1.5 text-[10px] font-bold transition-colors"
                      :class="showHidden
                        ? 'border-primary/40 bg-primary/5 text-primary dark:border-primary/50 dark:bg-primary/15'
                        : 'border-gray-200 bg-white text-gray-500 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-400'"
                      title="显示以 . 开头的隐藏文件与目录（.versions / .trash_meta.json 等系统保留项始终屏蔽）"
                    >
                      <input
                        v-model="showHidden"
                        type="checkbox"
                        class="rounded border-gray-300 text-primary focus:ring-primary/30"
                      />
                      隐藏
                      <span
                        v-if="teamHiddenCount > 0"
                        class="rounded-full px-1 text-[9px] font-semibold leading-3.5"
                        :class="showHidden ? 'bg-primary/15 text-primary' : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'"
                      >{{ showHidden ? `+${teamHiddenCount}` : teamHiddenCount }}</span>
                    </label>
                    <button
                      type="button"
                      class="shrink-0 rounded-lg border border-gray-200 p-2 text-gray-400 transition-colors hover:text-primary disabled:opacity-40 dark:border-gray-700"
                      :disabled="teamLoading || !activeTeamTarget"
                      title="刷新当前目录"
                      @click="loadTeamDir(activeTeamTarget)"
                    >
                      <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                      </svg>
                    </button>
                      <button
                        type="button"
                        class="shrink-0 rounded-lg border border-gray-200 p-2 text-gray-400 transition-colors hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-700"
                        :disabled="!teamWritable && !teamUploading"
                        :title="teamUploading
                          ? `上传中 ${teamUploadProgress.done}/${teamUploadProgress.total}，点击取消`
                          : teamWritable ? '上传文件到当前目录' : '当前目录为只读，无法上传'"
                        aria-label="上传文件"
                        @click="teamUploading ? cancelTeamUpload() : openTeamUploadPicker()"
                      >
                        <svg class="h-3.5 w-3.5" :class="teamUploading ? 'animate-pulse' : ''" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                        </svg>
                      </button>
                      <button
                        type="button"
                        class="shrink-0 rounded-lg border border-gray-200 p-2 text-gray-400 transition-colors hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-700"
                        :disabled="!teamWritable"
                        :title="teamWritable ? '新建文件夹' : '当前目录为只读，无法新建'"
                        aria-label="新建文件夹"
                        @click="openTeamCreate('dir')"
                      >
                        <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M12 4v16m8-8H4" />
                        </svg>
                      </button>
                      <input
                        ref="teamUploadInputRef"
                        type="file"
                        multiple
                        class="hidden"
                        @change="onTeamUploadPicked"
                      >
                  </div>

                  <div class="relative flex min-h-[240px] flex-1 flex-col overflow-hidden rounded-xl border border-gray-100 bg-gray-50/10 dark:border-gray-800">
                    <div class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-3 py-2 text-[10px] font-bold tracking-wider text-gray-400 dark:border-gray-800">
                      <span class="flex-1">名称</span>
                      <span class="hidden w-28 shrink-0 text-right sm:block">修改时间</span>
                      <span class="w-8 shrink-0"></span>
                    </div>

                    <div v-if="teamLoading" class="flex flex-1 items-center justify-center py-12 text-xs text-gray-400">
                      正在加载…
                    </div>
                    <div v-else-if="!teamDisplayItems.length" class="flex flex-1 flex-col items-center justify-center px-4 py-12 text-center text-gray-400">
                      <span class="mb-2 text-2xl opacity-50" aria-hidden="true">📂</span>
                      <p class="text-xs">{{ teamKeyword.trim() ? '没有匹配的文件' : '这个目录还是空的' }}</p>
                      <!-- 第二步已经在这一屏加了上传 / 新建按钮，空态不该再把人支去别的页面 -->
                      <p v-if="teamWritable && !teamKeyword.trim()" class="mt-1 text-[11px]">用上方「上传」或「新建文件夹」往里放内容</p>
                    </div>
                    <div v-else class="min-h-0 flex-1 overflow-y-auto">
                      <div
                        v-for="item in teamDisplayItems"
                        :key="item.path"
                        class="flex w-full items-center gap-2.5 border-b border-gray-50 px-3 py-2 text-left transition-colors last:border-b-0 dark:border-gray-800/60"
                        :class="highlightedPath === item.path
                          ? 'bg-primary/10 ring-1 ring-inset ring-primary/20'
                          : 'hover:bg-white dark:hover:bg-gray-800/40'"
                      >
                        <button
                          type="button"
                          class="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                          @click="teamOpenItem(item)"
                        >
                          <component
                            :is="rowIcon(item)"
                            class="h-4 w-4 shrink-0 text-gray-400"
                            :class="isHiddenTeamEntry(item) ? 'opacity-65' : ''"
                            aria-hidden="true"
                          />
                          <span class="min-w-0 flex-1">
                            <span class="flex items-center gap-1.5 min-w-0">
                              <span
                                class="block truncate text-[12.5px] font-medium"
                                :class="isHiddenTeamEntry(item) ? 'font-mono text-gray-600 dark:text-gray-300' : 'text-gray-800 dark:text-gray-100'"
                              >{{ item.name }}</span>
                              <span
                                v-if="isHiddenTeamEntry(item)"
                                class="shrink-0 rounded-full border border-dashed border-gray-300 bg-gray-50 px-1 py-0.5 text-[9px] font-medium leading-none text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400"
                              >隐藏</span>
                            </span>
                            <span v-if="item.is_dir && item.my_permission && item.my_permission !== 'write'" class="text-[10px] text-gray-400">只读目录</span>
                          </span>
                          <span class="hidden w-28 shrink-0 text-right text-[10px] text-gray-400 sm:block">{{ item.mtime ? formatTime(item.mtime) : '' }}</span>
                        </button>
                        <button
                          type="button"
                          class="shrink-0 rounded p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-700 dark:hover:text-gray-200"
                          :title="`${item.name} 的更多操作`"
                          :aria-label="`${item.name} 的更多操作`"
                          aria-haspopup="menu"
                          @click.stop="openTeamMenu(item, $event)"
                        >
                          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2.4">
                            <circle cx="5" cy="12" r="1" fill="currentColor" />
                            <circle cx="12" cy="12" r="1" fill="currentColor" />
                            <circle cx="19" cy="12" r="1" fill="currentColor" />
                          </svg>
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </transition>
      </div>
    </div>

<!-- ── 团队空间行菜单：Teleport + fixed 坐标，列表的 overflow-y-auto 裁不到它 ── -->
<Teleport to="body">
  <!-- 团队空间行菜单：视觉与「我的空间」的 ⋯ 菜单、以及工作空间页的行菜单共用
       `workspaceActionMenuStyles`（同一套宽度/行高/配色/图标），只有条目来源不同。 -->
  <div
    v-if="teamMenu"
    ref="teamMenuRef"
    class="fixed z-[1200] overflow-hidden"
    :class="[ACTION_MENU_WIDTH_CLASS, ACTION_MENU_PANEL_CLASS]"
    :style="{ top: `${teamMenu.top}px`, left: `${teamMenu.left}px` }"
    role="menu"
    :aria-label="`${teamMenu.item.name} 的操作`"
    @click.stop
  >
    <p class="truncate border-b border-gray-100 px-3 py-1.5 text-[10px] font-bold text-gray-400 dark:border-gray-700/80">
      {{ teamMenu.item.name }}
    </p>
    <button
      v-if="!teamMenu.item.is_dir && canPreviewWorkspaceFile(teamMenu.item.name)"
      type="button"
      role="menuitem"
      :class="[ACTION_MENU_ITEM_CLASS, ACTION_MENU_ITEM_TONE_CLASS.normal]"
      @click="onTeamMenuPick('preview')"
    >
      <WorkspaceActionIcon name="preview" />
      <span class="truncate">预览</span>
    </button>
    <button
      v-if="!teamMenu.item.is_dir"
      type="button"
      role="menuitem"
      :class="[ACTION_MENU_ITEM_CLASS, ACTION_MENU_ITEM_TONE_CLASS.normal]"
      @click="onTeamMenuPick('download')"
    >
      <WorkspaceActionIcon name="download" />
      <span class="truncate">下载</span>
    </button>
    <!-- 团队页签走独立 teamMenu（不经过 workspaceActionEntries）：分享入口要单独补。
         内容级 read / write 才可分享，只可进入的祖先目录（null）置灰。 -->
    <button
      v-if="!isTeamTrashView"
      type="button"
      role="menuitem"
      :class="[ACTION_MENU_ITEM_CLASS, ACTION_MENU_ITEM_TONE_CLASS.normal, canShareTeamItem(teamMenu.item) ? '' : 'cursor-not-allowed opacity-45']"
      :disabled="!canShareTeamItem(teamMenu.item)"
      :title="canShareTeamItem(teamMenu.item) ? '' : '需要该目录/文件的读权限才能分享'"
      @click="onTeamMenuShare()"
    >
      <WorkspaceActionIcon name="share" />
      <span class="truncate">{{ teamMenu.item.is_dir ? '分享目录' : '分享文件' }}</span>
    </button>
    <!-- 把团队内容取回个人空间（读写成员都可用）：先落到本人工作区，之后随意处理。
         与上面的「预览/下载」用一条分隔线隔开——前者是查看，这条开始改变数据归属。 -->
    <template v-if="!teamMenu.item.is_dir && !isTeamTrashView">
      <div :class="ACTION_MENU_SEPARATOR_CLASS" role="separator" />
      <button
        type="button"
        role="menuitem"
        :class="[ACTION_MENU_ITEM_CLASS, ACTION_MENU_ITEM_TONE_CLASS.normal]"
        @click="onTeamMenuCopy()"
      >
        <WorkspaceActionIcon name="copy-to-workspace" />
        <span class="truncate">复制到我的目录…</span>
      </button>
      <button
        type="button"
        role="menuitem"
        :class="[ACTION_MENU_ITEM_CLASS, ACTION_MENU_ITEM_TONE_CLASS.normal]"
        @click="onTeamMenuVersions()"
      >
        <WorkspaceActionIcon name="file-versions" />
        <span class="truncate">历史版本</span>
      </button>
    </template>
    <!-- 授权入口按后端下发的 `can_manage`（owner 或平台管理员），与工作空间页同一口径。
         用 `is_owner` 会把管理员挡在外面：他在别人的空间里本来能兜底，却被告知
         「授权由空间所有者管理」，与规格 §8「前端不自己判角色」相反。 -->
    <template v-if="teamMenu.item.is_dir && !isTeamTrashEntry(teamMenu.item)">
      <div :class="ACTION_MENU_SEPARATOR_CLASS" role="separator" />
      <button
        v-if="activeTeamSpace?.can_manage"
        type="button"
        role="menuitem"
        :class="[ACTION_MENU_ITEM_CLASS, ACTION_MENU_ITEM_TONE_CLASS.normal]"
        @click="onTeamMenuGrant()"
      >
        <WorkspaceActionIcon name="grant-directory" />
        <span class="truncate">授权此目录</span>
      </button>
      <div
        v-else
        class="px-3 py-1.5 text-[10px] leading-relaxed text-gray-400 dark:text-gray-500"
      >授权由空间所有者或平台管理员管理</div>
    </template>
  </div>
</Teleport>

<!-- 团队空间新建文件夹 -->
<InputModal
  v-if="teamCreateDialog"
  v-model:model-value="teamCreateName"
  title="新建文件夹"
  message="在当前团队目录下创建，创建后可以继续上传文件进去。"
  placeholder="文件夹名称"
  confirm-text="创建"
  :loading="teamCreateSubmitting"
  @confirm="submitTeamCreate"
  @cancel="cancelTeamCreate"
/>

<!-- 团队空间授权抽屉：目标在打开时冻结，抽屉开着时导航/切空间不会写错地方 -->
<TeamSpaceGrantDrawer
  v-if="teamGrantTarget"
  :open="true"
  :space-id="teamGrantTarget.spaceId"
  :rel-path="teamGrantTarget.relPath"
  :space-name="teamGrantTarget.spaceName"
  :member-count="teamGrantSpace?.member_count ?? 0"
  :usage-bytes="teamGrantSpace?.usage_bytes ?? 0"
  :file-count="teamGrantSpace?.file_count ?? 0"
  :owner-user-id="teamGrantSpace?.owner_user_id ?? 0"
  :owner-user-name="teamGrantSpace?.owner_user_name ?? null"
  :can-assign-owner="teamGrantSpace?.can_assign_owner === true"
  @close="closeTeamGrant"
  @saved="onTeamGrantsSaved"
  @save-failed="onTeamGrantSaveFailed"
  @owner-changed="onTeamOwnerChanged"
/>
  </teleport>

  <input ref="uploadInputRef" type="file" multiple class="hidden" @change="handleUploadFiles">

  <Teleport to="body">
    <div
      v-if="quickNavOpen"
      ref="quickNavMenuRef"
      class="fixed z-[130] max-w-[calc(100vw-2rem)] rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 shadow-xl ring-1 ring-black/5 py-1 text-xs"
      :style="{ top: `${quickNavMenuPos.top}px`, left: `${quickNavMenuPos.left}px`, width: `${QUICK_NAV_MENU_WIDTH}px` }"
      role="menu"
      @click.stop
    >
      <div class="px-3 py-1.5 text-[9px] font-bold text-gray-400 uppercase tracking-wide border-b border-gray-100 dark:border-gray-800 mb-0.5">
        快捷入口
      </div>
      <button
        v-for="link in quickNavLinks"
        :key="link.key"
        type="button"
        role="menuitem"
        class="w-full px-3 py-2 text-left flex items-center gap-2 transition-colors focus:outline-none"
        :class="link.disabled
          ? 'opacity-40 cursor-not-allowed text-gray-400 dark:text-gray-500'
          : isQuickLinkActive(link.path)
            ? 'bg-primary/5 text-primary font-bold'
            : 'text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800'"
        :title="link.disabled ? link.disabledTitle : link.label"
        :aria-disabled="link.disabled ? 'true' : undefined"
        @click="handleQuickNavClick(link)"
      >
        <component :is="link.icon" class="h-5 w-5 shrink-0" aria-hidden="true" />
        <span class="truncate flex-1">{{ link.label }}</span>
        <span
          v-if="isQuickLinkActive(link.path) && !link.disabled"
          class="text-[9px] font-bold text-primary/70"
        >当前</span>
      </button>
      <div class="my-1 border-t border-gray-100 dark:border-gray-800" />
      <button
        type="button"
        role="menuitem"
        class="w-full px-3 py-2 text-left flex items-center gap-2 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors focus:outline-none"
        @click="openRecentFilesFromQuickNav"
      >
        <ClockIcon class="h-5 w-5 shrink-0" aria-hidden="true" />
        <span class="truncate flex-1">最近文件</span>
        <svg class="w-3 h-3 text-gray-400 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
        </svg>
      </button>
      <button
        v-if="trashNavLink"
        type="button"
        role="menuitem"
        class="w-full px-3 py-2 text-left flex items-center gap-2 transition-colors focus:outline-none"
        :class="isTrashView
          ? 'bg-primary/5 text-primary font-bold'
          : 'text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800'"
        @click="handleQuickNavClick(trashNavLink)"
      >
        <component :is="trashNavLink.icon" class="h-5 w-5 shrink-0" aria-hidden="true" />
        <span class="truncate flex-1">{{ trashNavLink.label }}</span>
        <span v-if="isTrashView" class="text-[9px] font-bold text-primary/70">当前</span>
      </button>
    </div>
  </Teleport>

  <Teleport to="body">
    <div
      v-if="recentFilesOpen"
      ref="recentFilesMenuRef"
      class="fixed z-[130] w-72 max-w-[calc(100vw-2rem)] max-h-60 overflow-y-auto rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 shadow-xl ring-1 ring-black/5 py-1 text-xs"
      :style="{ top: `${recentFilesMenuPos.top}px`, left: `${recentFilesMenuPos.left}px` }"
      @click.stop
    >
      <div class="px-3 py-1.5 text-[9px] font-bold text-gray-400 uppercase tracking-wide border-b border-gray-100 dark:border-gray-800 mb-0.5 flex items-center justify-between gap-2">
        <span>最近打开 / 添加的文件</span>
        <span v-if="recentFiles.length" class="normal-case font-medium text-gray-400/80">{{ recentFiles.length }}/{{ MAX_RECENT }}</span>
      </div>
      <template v-if="recentFiles.length">
        <div
          v-for="recent in recentFiles"
          :key="recent.path"
          class="flex items-start gap-0.5 px-1.5 py-1 border-b border-gray-50 dark:border-gray-800/60 last:border-b-0 group hover:bg-gray-50 dark:hover:bg-gray-800/80 transition-colors"
        >
          <button
            type="button"
            class="flex-1 min-w-0 px-1.5 py-1 text-left rounded-md focus:outline-none"
            @click="openRecentFile(recent)"
          >
            <div class="flex items-start gap-2 min-w-0">
              <component :is="workspaceFileIcon(recent.name)" class="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-400" aria-hidden="true" />
              <div class="min-w-0 flex-1">
                <div class="text-[11px] font-bold text-gray-700 dark:text-gray-200 truncate" :title="recent.name">
                  {{ recent.name }}
                </div>
                <div class="text-[9px] text-gray-400 dark:text-gray-500 truncate mt-0.5" :title="recent.path">
                  {{ formatRecentFileLocation(recent.path) }}
                </div>
                <div class="text-[9px] text-gray-400/80 dark:text-gray-500/80 mt-0.5">
                  {{ formatTime(recent.mtime) }}
                </div>
              </div>
            </div>
          </button>
          <button
            type="button"
            class="shrink-0 p-1.5 mt-0.5 rounded-md text-gray-300 dark:text-gray-600 hover:text-red-500 dark:hover:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 opacity-60 group-hover:opacity-100 transition-all focus:outline-none"
            title="从最近列表移除"
            aria-label="从最近列表移除"
            @click.stop="removeRecentFile(recent.path)"
          >
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div class="px-3 py-2 border-t border-gray-100 dark:border-gray-800">
          <button
            type="button"
            class="w-full text-[10px] font-bold text-red-500 dark:text-red-400 hover:text-red-600 dark:hover:text-red-300 transition-colors focus:outline-none"
            @click="clearRecentFiles"
          >
            清空记录
          </button>
        </div>
      </template>
      <div v-else class="px-3 py-5 text-center text-[10px] text-gray-400 leading-relaxed">
        暂无最近文件<br>
        <span class="text-[9px] text-gray-400/70">预览或挂载文件后会出现在这里</span>
      </div>
    </div>
  </Teleport>

  <WorkspaceActionMenu
    :open="!!actionMenu"
    :entries="actionMenuEntries"
    :anchor="actionMenu?.anchor ?? null"
    @select="runWorkspaceAction"
    @close="closeActionMenu"
  />

  <Teleport to="body">
    <div
      v-if="createDialog"
      class="fixed inset-0 z-[131] flex items-center justify-center p-4 bg-black/30 backdrop-blur-[1px]"
      @click.self="cancelCreateEntry"
    >
      <div
        class="w-full max-w-lg rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 shadow-2xl p-4"
        @click.stop
      >
        <h3 class="text-sm font-bold text-gray-800 dark:text-gray-100 mb-3">
          {{ createDialog.kind === 'file' ? '新建文件' : '新建文件夹' }}
        </h3>
        <input
          v-model="createDialog.name"
          type="text"
          class="w-full px-3 py-2 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-950 focus:ring-2 focus:ring-primary/30 focus:border-primary focus:outline-none"
          :placeholder="createDialog.kind === 'file' ? '例如 notes.md' : '文件夹名称'"
          autofocus
        >
        <p class="mt-2 text-[10px] text-gray-400 leading-relaxed">
          仅可在本人工作目录内创建；文件支持常见文本类型（如 .md、.txt、.json）。
        </p>
        <div class="mt-4 flex justify-end gap-2">
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-bold text-gray-500 hover:text-gray-700 dark:hover:text-gray-200 rounded-lg focus:outline-none"
            :disabled="createSubmitting"
            @click="cancelCreateEntry"
          >
            取消
          </button>
          <button
            type="button"
            class="px-3 py-1.5 text-xs font-bold text-white bg-primary hover:bg-primary/90 rounded-lg focus:outline-none disabled:opacity-60"
            :disabled="createSubmitting"
            @click="submitCreateEntry"
          >
            {{ createSubmitting ? '创建中…' : '创建' }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>

  <Teleport to="body">
    <div v-if="renameDialog" class="fixed inset-0 z-[131] flex items-center justify-center p-4 bg-black/30" @click.self="!renameSubmitting && (renameDialog = null)">
      <div class="w-full max-w-lg rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 shadow-2xl p-4" @click.stop>
        <h3 class="text-sm font-bold mb-3">重命名</h3>
        <input v-model="renameDialog.name" type="text" :disabled="renameSubmitting" class="w-full px-3 py-2 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-950 focus:outline-none focus:ring-2 focus:ring-primary/30 disabled:opacity-60">
        <div class="mt-4 flex justify-end gap-2">
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-gray-500 disabled:opacity-50" :disabled="renameSubmitting" @click="renameDialog = null">取消</button>
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-white bg-primary rounded-lg disabled:opacity-60" :disabled="renameSubmitting" @click="submitRename">{{ renameSubmitting ? '重命名中…' : '确定' }}</button>
        </div>
      </div>
    </div>
  </Teleport>

  <Teleport to="body">
    <div v-if="deleteTarget" class="fixed inset-0 z-[131] flex items-center justify-center p-4 bg-black/30" @click.self="!deleteSubmitting && (deleteTarget = null)">
      <div class="w-full max-w-lg rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 shadow-2xl p-4" @click.stop>
        <h3 class="text-sm font-bold mb-2" :class="deleteTarget.isPublic ? 'text-red-600' : ''">{{ deleteTarget.isPublic ? '永久删除？' : '移入回收站？' }}</h3>
        <p class="text-xs text-gray-500 mb-1">{{ deleteTarget.name }}</p>
        <p v-if="deleteTarget.isPublic" class="text-xs text-red-500 mb-4"> 该文件属于公共目录，将被<strong>永久删除</strong>，不可恢复。</p>
        <p v-else class="text-xs text-gray-400 mb-4">将被移入回收站，可在回收站中恢复。</p>
        <div class="flex justify-end gap-2">
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-gray-500 disabled:opacity-50" :disabled="deleteSubmitting" @click="deleteTarget = null">取消</button>
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-white bg-red-500 rounded-lg disabled:opacity-60" :disabled="deleteSubmitting" @click="submitDelete">{{ deleteSubmitting ? '删除中…' : deleteTarget.isPublic ? '永久删除' : '删除' }}</button>
        </div>
      </div>
    </div>
  </Teleport>

  <Teleport to="body">
    <div v-if="purgeTarget" class="fixed inset-0 z-[131] flex items-center justify-center p-4 bg-black/30" @click.self="!purgeSubmitting && (purgeTarget = null)">
      <div class="w-full max-w-lg rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 shadow-2xl p-4" @click.stop>
        <h3 class="text-sm font-bold mb-2 text-red-600">永久删除？</h3>
        <p class="text-xs text-gray-500 mb-4">{{ formatTrashItemName(purgeTarget.name) }} — 删除后无法恢复。</p>
        <div class="flex justify-end gap-2">
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-gray-500 disabled:opacity-50" :disabled="purgeSubmitting" @click="purgeTarget = null">取消</button>
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-white bg-red-500 rounded-lg disabled:opacity-60" :disabled="purgeSubmitting" @click="submitPurge">{{ purgeSubmitting ? '删除中…' : '永久删除' }}</button>
        </div>
      </div>
    </div>
  </Teleport>

  <Teleport to="body">
    <div v-if="emptyTrashConfirm" class="fixed inset-0 z-[131] flex items-center justify-center p-4 bg-black/30" @click.self="!emptyTrashSubmitting && (emptyTrashConfirm = false)">
      <div class="w-full max-w-lg rounded-2xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 shadow-2xl p-4" @click.stop>
        <h3 class="text-sm font-bold mb-2 text-red-600">清空回收站？</h3>
        <p class="text-xs text-gray-500 mb-4">将永久删除回收站内的全部文件和文件夹，此操作无法撤销。</p>
        <div class="flex justify-end gap-2">
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-gray-500" :disabled="emptyTrashSubmitting" @click="emptyTrashConfirm = false">取消</button>
          <button type="button" class="px-3 py-1.5 text-xs font-bold text-white bg-red-500 rounded-lg disabled:opacity-60" :disabled="emptyTrashSubmitting" @click="submitEmptyTrash">
            {{ emptyTrashSubmitting ? '清空中…' : '确认清空' }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>

  <!-- 团队文件历史版本：覆盖写前平台自动留的副本，可预览、可回滚 -->
  <FileVersionDrawer
    :open="versionDrawerOpen && !!versionTarget"
    :file-path="versionTarget?.path || ''"
    :file-name="versionTarget?.name || ''"
    :can-restore="versionTarget?.canRestore === true"
    @close="closeVersionDrawer"
    @restored="onVersionRestored"
  />

  <!-- 解压目标选择：与「保存到目录」共用同一个目录树，语义靠这几项文案区分 -->
  <WorkspaceDirectorySaveDialog
    :visible="!!extractDialog"
    :conversation-id="conversationId"
    :default-filename="extractDialog?.defaultName || ''"
    :default-path="extractDialog?.parentPath || null"
    title="解压到目录"
    subtitle="压缩包只读；解压目标必须是你可以写入的目录"
    name-label="子文件夹名"
    submit-label="开始解压"
    :submitting="extractSubmitting"
    allow-empty-name
    @close="closeExtractDialog"
    @save="submitExtract"
  />

  <!-- 团队文件复制到我的目录：先选目标文件夹（后端 target_dir 已支持，见 copyFileToWorkspace） -->
  <WorkspaceDirectorySaveDialog
    :visible="!!teamCopyTarget"
    :conversation-id="conversationId"
    :default-filename="''"
    :default-path="teamCopyDefaultPath"
    title="复制到我的目录"
    subtitle="选择目标文件夹（仅本人工作区）"
    submit-label="复制到此目录"
    :submitting="teamCopySubmitting"
    hide-name-input
    @close="closeTeamCopyDialog"
    @save="submitTeamCopy"
  />

  <!-- 文件分享：与会话分享同一个弹窗范式（访问方式 / 密码 / 有效期 → 链接+密码） -->
  <ShareFileDialog
    :visible="!!shareTarget"
    :file-path="shareTarget?.path || ''"
    :rel-path="shareTarget?.relPath || ''"
    :file-name="shareTarget?.name || ''"
    :file-size="shareTarget?.size || 0"
    :source-scope="shareTarget?.sourceScope || 'personal'"
    :team-space-id="shareTarget?.teamSpaceId || ''"
    :share-kind="shareTarget?.shareKind || 'file'"
    @close="shareTarget = null"
    @created="handleShareCreated"
    @toast="showToast"
  />

  <!-- 批量删除二次确认：复用仓库通用 ConfirmModal，列出待删项与跳过项，
       避免「一次点击删掉一批」且用户记不清自己勾了什么 -->
  <ConfirmModal
    v-if="batchDeleteConfirm"
    :title="batchDeletePermanentCount > 0 ? '确认删除选中项？' : '移入回收站？'"
    :message="batchDeleteMessage"
    :details="batchDeleteDetails"
    details-label="将删除以下项目"
    confirm-text="确认删除"
    :loading="batchDeleteSubmitting"
    @confirm="submitBatchDelete"
    @cancel="batchDeleteConfirm = false"
  />
</template>

<style scoped>
.workspace-drawer-scroll {
  -webkit-overflow-scrolling: touch;
  overscroll-behavior: contain;
}
.no-scrollbar::-webkit-scrollbar {
  display: none;
}
.no-scrollbar {
  -ms-overflow-style: none;
  scrollbar-width: none;
}
</style>
