<script setup lang="ts">
import { SparklesIcon } from "@heroicons/vue/24/outline";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import HoverTip from '../components/HoverTip.vue'
import TagInput from '../components/TagInput.vue'
import { useRoute, useRouter } from 'vue-router'
import axios from '../utils/axios'
import Modal from '../components/Modal.vue'
import ConfirmModal from '../components/ConfirmModal.vue'
import KnowledgeEditPolicyDialog from '../components/knowledge/KnowledgeEditPolicyDialog.vue'
import KnowledgeFlowGuideBanner from '../components/knowledge/KnowledgeFlowGuideBanner.vue'
import DocWorkspace from '../components/knowledge/DocWorkspace.vue'
import ImageToMarkdownUploader from '../components/knowledge/ImageToMarkdownUploader.vue'
import HeroSilhouette from '../components/common/HeroSilhouette.vue'
import PaginationBar from '../components/common/PaginationBar.vue'
import { useToast } from '../composables/useToast'
import { ragflowApi } from '../api/ragflow'
import { useUser } from '../composables/useUser'
import { formatDate } from '../utils/date'
import DocumentViewer from '@/components/embed/DocumentViewer.vue'
import {
  canPreviewWithDocumentViewer,
  resolveDocumentViewerMime,
  PDF_EXTENSIONS,
  getWorkspaceFileExtension,
} from '@/utils/workspaceFilePreview'

const router = useRouter()
const route = useRoute()

type KnowledgeBase = {
  id: string
  ragflow_dataset_id?: string
  name?: string
  description?: string
  platform_name?: string
  platform_description?: string
  owner?: string
  // 业务归属部门：仅用于左侧树分组与过滤，不参与权限判定
  owner_dept_id?: number | null
  /**
   * 可见范围（真实权限语义，见后端 PermissionService）：
   * public = 授权可见（需授权）；team = TEAM 级（归属部门含下级自动只读）；private = 个人私有（仅创建人）
   */
  visibility?: string
  tags?: string[]
  notes?: string
  doc_count?: number
  document_count?: number
  chunk_count?: number
  chunk_method?: string
  embedding_model?: string
  update_time?: string
  updated_at?: string
  status?: string
  is_missing_in_ragflow?: boolean
  /** 当前用户是否收藏过（后端列表接口带回，「我的收藏」按它过滤） */
  is_favorited?: boolean
  /** 授权给了多少用户 / 多少角色（后端按 dataset 聚合，明细走 /permissions） */
  grant_user_count?: number
  grant_role_count?: number
  created_by?: string
  /** 归属人（管理权真源）。为空时后端回落 created_by 文本，兼容未回填的老库 */
  owner_user_id?: number
  owner_user_name?: string
  can_write?: boolean
  /** 管理级：改元数据/可见范围/删库/授权。部门成员只有内容级（can_write） */
  can_manage?: boolean
  can_view_chunks?: boolean
  is_read_only?: boolean
  /** 被多少个智能体引用（删除/收窄可见范围前的影响面） */
  agent_ref_count?: number
  agent_refs?: { id: string; name: string; display_name: string; is_enabled: boolean }[]
  local_metadata?: {
    extra_config?: Record<string, unknown> & {
      folder_structure?: Record<string, string[]>
    }
  }
}

type KnowledgeDocument = {
  id: string
  name?: string
  status?: string
  run?: string | number
  chunk_count?: number
  size?: number
  update_time?: string
  created_at?: string
  progress?: number
  progress_msg?: string
  /** RAGFlow 侧是否参与检索；停用后切片保留但不召回 */
  enabled?: boolean | number
}

type RagFlowConfigSummary = {
  api_url: string
  api_key_configured: boolean
  configured: boolean
  knowledge_base_enabled?: boolean
}

/** 只读部门目录节点（来自 /api/portal/departments/options，不含成员数） */
type DeptOptionNode = {
  id: number
  parent_id: number | null
  code: string
  name: string
  path: string
  status: number
  children?: DeptOptionNode[]
}

/** 左侧树的一级节点：部门分组（deptId=null 表示「未关联部门」或平铺模式） */
type DeptDatasetGroup = {
  key: string
  deptId: number | null
  label: string
  path: string
  level: number
  ancestors: number[]
  datasets: KnowledgeBase[]
  /** 含下级部门的库总数 */
  totalCount: number
  hasChildren: boolean
  isUnassigned: boolean
  /** 平铺模式（授权可见 / 个人私有 tab）：不渲染分组头，只列出库 */
  isFlat?: boolean
}

/** 可见范围三档（与后端 PermissionService 的常量一致） */
type VisibilityScope = 'public' | 'team' | 'private'

const VISIBILITY_TABS: { key: VisibilityScope; label: string; hint: string }[] = [
  { key: 'public', label: '授权可见', hint: '默认只有创建人可用，其他人需显式授权' },
  { key: 'team', label: 'TEAM 级', hint: '归属部门（含下级部门）成员自动只读' },
  { key: 'private', label: '个人私有', hint: '仅自己可见，不支持分配授权' },
]

/**
 * 可见范围下拉的选项：下拉里双行展示「名称 + 适用场景」。
 * 顺序按「默认项在前」排，`private` 是新建库的默认值，所以加了「默认」徽标，
 * 避免用户没注意就建出一个只有自己能看到的库。
 */
const VISIBILITY_SCOPE_OPTIONS: {
  key: VisibilityScope
  label: string
  hint: string
  scene: string
  /** 图标路径（heroicons 24 描边风格），用 currentColor 上色 */
  iconPath: string
  /** 图标颜色：与三个 tab / 徽标的配色保持一致，便于扫读时按颜色识别 */
  iconClass: string
  isDefault?: boolean
}[] = [
  {
    key: 'private',
    label: '个人私有',
    hint: '仅自己可见，不能分配授权',
    scene: '草稿、个人笔记、待整理资料',
    // 锁：仅自己能打开
    iconPath:
      'M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z',
    iconClass: 'text-amber-500',
    isDefault: true,
  },
  {
    key: 'team',
    label: 'TEAM 级',
    hint: '归属部门（含下级部门）成员自动只读',
    scene: '部门内部资料、团队对齐',
    // 楼宇：代表部门/组织
    iconPath:
      'M3.75 21h16.5M4.5 3h15M5.25 3v18m13.5-18v18M9 6.75h1.5m-1.5 3h1.5m-1.5 3h1.5m3-6H15m-1.5 3H15m-1.5 3H15M9 21v-3.375c0-.621.504-1.125 1.125-1.125h3.75c.621 0 1.125.504 1.125 1.125V21',
    iconClass: 'text-primary',
  },
  {
    key: 'public',
    label: '授权可见',
    hint: '默认只有创建人可用，其他人需显式授权',
    scene: '跨部门共享、需要精确控制名单',
    // 地球：代表跨部门/可对外共享
    iconPath:
      'M12 21a9 9 0 100-18 9 9 0 000 18zM3.6 9h16.8M3.6 15h16.8M12 3c2.4 2.4 3.6 5.4 3.6 9s-1.2 6.6-3.6 9c-2.4-2.4-3.6-5.4-3.6-9S9.6 5.4 12 3z',
    iconClass: 'text-primary',
  },
]

/** 可见范围徽标配色：与下拉图标色、权限配置页徽标保持一致 */
const VISIBILITY_BADGE_CLASS: Record<VisibilityScope, string> = {
  public: 'bg-primary/5 text-primary border-primary/10',
  team: 'bg-primary/5 text-primary border-primary/10',
  private: 'bg-amber-50 text-amber-700 border-amber-100',
}

/** 归一化可见范围：空值/未知值按 public 兜底，与后端判定口径保持一致 */
const visibilityOf = (dataset: KnowledgeBase): VisibilityScope => {
  const token = String(dataset.visibility || '').trim().toLowerCase()
  return token === 'team' || token === 'private' ? token : 'public'
}

/** 可见范围的中文标签（详情页/提示文案用） */
const visibilityLabel = (dataset: KnowledgeBase): string => {
  const labels: Record<VisibilityScope, string> = {
    public: '授权可见',
    team: 'TEAM 级',
    private: '个人私有',
  }
  return labels[visibilityOf(dataset)]
}

/** 详情页标题旁的可见范围徽标配色 */
const visibilityBadgeClass = (dataset: KnowledgeBase) =>
  VISIBILITY_BADGE_CLASS[visibilityOf(dataset)]

/** 徽标 hover 提示：取下拉选项的说明，与切换可见范围时看到的是同一句话 */
const visibilityHint = (dataset: KnowledgeBase) =>
  visibilityOptionOf(visibilityOf(dataset)).hint

type VisibilityScopeOption = (typeof VISIBILITY_SCOPE_OPTIONS)[number]

/** 兜底项：字段取值异常时也不让下拉显示空白（与默认值 private 保持一致） */
const FALLBACK_VISIBILITY_OPTION: VisibilityScopeOption = {
  key: 'private',
  label: '个人私有',
  hint: '仅自己可见，不能分配授权',
  scene: '草稿、个人笔记、待整理资料',
  iconPath:
    'M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z',
  iconClass: 'text-amber-500',
  isDefault: true,
}

/** 按档位取下拉选项（未知值回落到默认项） */
const visibilityOptionOf = (scope: string): VisibilityScopeOption =>
  VISIBILITY_SCOPE_OPTIONS.find(option => option.key === scope) ?? FALLBACK_VISIBILITY_OPTION

const { showToast } = useToast()
const { hasPermission, isAdmin, userInfo } = useUser()

const loading = ref(false)
const syncing = ref(false)
const creatingDataset = ref(false)
const savingMetadata = ref(false)
const engineStatus = ref<'checking' | 'connected' | 'disconnected'>('checking')
const showErrorBanner = ref(true)
const datasets = ref<KnowledgeBase[]>([])
const errorMessage = ref('')
const ragflowConfig = ref<RagFlowConfigSummary | null>(null)

// 部门目录（只读）：用于「业务归属部门」选择器与左侧树部门分组。
// 与部门管理页的 /departments/tree 分开取：知识库编辑者通常没有部门管理权限。
const departmentOptions = ref<DeptOptionNode[]>([])
const departmentOptionsError = ref('')
// 部门分组折叠状态，key 为分组 key（dept:<id> 或 unassigned）
const collapsedDeptGroups = ref<Record<string, boolean>>({})
// 左栏可见范围 tab：授权可见 / TEAM 级 / 个人私有（对应 visibility 三档）
const activeVisibility = ref<VisibilityScope>('public')

// 自定义下拉的展开状态：可见范围（两个弹窗共用）+ 解析算法（创建弹窗）。
// 靠 data 属性判断"点了别处"，避免两个菜单同时展开时互相干扰。
const visibilityMenuOpen = ref(false)
const chunkMenuOpen = ref(false)
const closeFloatingMenusOnOutsideClick = (event: MouseEvent) => {
  const target = event.target as HTMLElement | null
  if (target?.closest('[data-visibility-select]')) return
  if (target?.closest('[data-chunk-select]')) return
  if (target?.closest('[data-dept-select]')) return
  visibilityMenuOpen.value = false
  chunkMenuOpen.value = false
  deptMenuOpen.value = false
}
onMounted(() => document.addEventListener('click', closeFloatingMenusOnOutsideClick))
onUnmounted(() => document.removeEventListener('click', closeFloatingMenusOnOutsideClick))

// 选中状态
const selectedType = ref<'dataset' | 'document' | null>(null)
const selectedId = ref<string>('')
const selectedDataset = ref<KnowledgeBase | null>(null)
const selectedDocument = ref<KnowledgeDocument | null>(null)

// 树状展开和数据加载状态
const expandedDatasetIds = ref<Record<string, boolean>>({})
const documentsMap = ref<Record<string, KnowledgeDocument[]>>({})
const documentsLoadingMap = ref<Record<string, boolean>>({})
const documentsErrorMap = ref<Record<string, boolean>>({})

// 检索过滤
const searchQuery = ref('')

const showCreateModal = ref(false)
const showEditModal = ref(false)
const aiAnalyzing = ref(false)
const customQuestions = ref<{ label: string, query: string }[]>([])
const deletingDataset = ref<KnowledgeBase | null>(null)
const deletingDocument = ref<KnowledgeDocument | null>(null)
const pendingPermissionRemoval = ref<{ type: string; id: number; name: string } | null>(null)
const pendingFolderRemoval = ref<{ dataset: KnowledgeBase; folderName: string } | null>(null)

// 转移归属：知识库的管理权从一个人交给另一个人（离职/调岗）
const showTransferOwnerModal = ref(false)
const transferTarget = ref<KnowledgeBase | null>(null)
const transferCandidates = ref<{ id: number; user_name: string; real_name?: string; can_manage?: boolean }[]>([])
const transferKeyword = ref('')
const transferUserId = ref<number | null>(null)
const transferring = ref(false)
const loadingTransferCandidates = ref(false)
const selectedTransferCandidate = computed(
  () => transferCandidates.value.find((c) => c.id === transferUserId.value) || null,
)

const form = ref({
  name: '',
  description: '',
  chunk_method: 'naive',
  // 业务归属部门：0 表示未关联部门；ownerText 是历史自由文本（只读兜底，不参与新写入）
  ownerDeptId: 0 as number,
  ownerText: '',
  visibility: 'private',
  tags: [] as string[],
  notes: ''
})

const canCreate = computed(() => hasPermission('element:knowledge:create'))
const canEdit = computed(() => hasPermission('element:knowledge:edit'))
const canDelete = computed(() => hasPermission('element:knowledge:delete'))
const canUpload = computed(() => hasPermission('element:knowledge:upload_document'))
const canDeleteDocument = computed(() => hasPermission('element:knowledge:delete_document'))
const canParse = computed(() => hasPermission('element:knowledge:parse_document'))

// ---------------------------------------------------------------- 操作日志
// 后端已经把「谁上传/删除/解析/改设置/授权/转移」写进专用审计表
// （ai_agent_knowledge_audit_logs），这里只负责按库取回来并翻成人话。
// 「失联」到底是什么意思：平台元数据里有、RAGFlow 里找不到。
// 只写四个字没人能懂，必须讲清成因和处理办法。
const MISSING_DATASET_HINT =
  'RAGFlow 侧已找不到这个知识库：可能被直接在 RAGFlow 里删除了，或 RAGFlow 重建后 ID 变了。' +
  '这里只剩平台保存的名称、描述和标签，文档列表为空，不能上传或解析。' +
  '确认不再需要时，直接删除即可——不会去 RAGFlow 侧执行删除。'

// 文档列表已经常驻主区，抽屉里只剩「库信息」三页
const detailTab = ref<'settings' | 'audit' | 'references'>('settings')

// 右侧抽屉：文档详情与库信息共用一个容器，避免主区被挤来挤去
const drawerOpen = ref(false)
const drawerMode = ref<'doc' | 'lib'>('doc')
const auditLogs = ref<any[]>([])
const auditTotal = ref(0)
const auditPage = ref(1)
const auditLoading = ref(false)
const auditAction = ref('')
const auditCanManage = ref(false)

// ---------- 全平台审计（管理员） ----------
const showGlobalAudit = ref(false)
const globalAuditItems = ref<any[]>([])
const globalAuditTotal = ref(0)
const globalAuditPage = ref(1)
const globalAuditLoading = ref(false)
const globalAuditKeyword = ref('')
const globalAuditStart = ref('')
const globalAuditEnd = ref('')
const globalAuditAction = ref('')
const GLOBAL_AUDIT_PAGE_SIZE = 20

/** 审计表里落到具体库的记录显示库名，而不是一串 uuid */
const datasetNameById = (id: string | null | undefined) => {
  if (!id) return ''
  const found = datasets.value.find((item: any) => (item.ragflow_dataset_id || item.id) === id)
  return found?.platform_name || found?.name || ''
}

const globalAuditFilterParams = () => ({
  keyword: globalAuditKeyword.value.trim() || undefined,
  start: globalAuditStart.value || undefined,
  end: globalAuditEnd.value || undefined,
  action: globalAuditAction.value || undefined,
})

const openGlobalAudit = () => {
  showGlobalAudit.value = true
  globalAuditPage.value = 1
  void fetchGlobalAudit(1)
}

const fetchGlobalAudit = async (page = 1) => {
  globalAuditLoading.value = true
  try {
    const response = await axios.get('/api/portal/ragflow/audit-logs', {
      params: { page, size: GLOBAL_AUDIT_PAGE_SIZE, ...globalAuditFilterParams() },
    })
    const data = response.data?.data || {}
    globalAuditItems.value = data.items || []
    globalAuditTotal.value = data.total || 0
    globalAuditPage.value = page
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    globalAuditLoading.value = false
  }
}

const exportGlobalAudit = async () => {
  try {
    const response = await axios.get('/api/portal/ragflow/audit-logs', {
      params: { export: 'csv', ...globalAuditFilterParams() },
      responseType: 'blob',
    })
    const url = URL.createObjectURL(new Blob([response.data], { type: 'text/csv' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `knowledge-audit-${new Date().toISOString().slice(0, 10)}.csv`
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  } catch (err) {
    showToast(extractError(err), 'error')
  }
}

const AUDIT_ACTION_LABELS: Record<string, string> = {
  'datasets:create': '创建知识库',
  'datasets:update_metadata': '修改设置',
  'datasets:delete': '删除知识库',
  'datasets:grant': '新增授权',
  'datasets:revoke': '取消授权',
  'datasets:transfer_owner': '转移归属人',
  'documents:upload': '上传文档',
  'documents:replace': '替换文档',
  'documents:update': '重命名 / 启停文档',
  'documents:delete': '删除文档',
  'documents:parse': '解析文档',
  'chunks:create': '新增切片',
  'chunks:update': '修改切片',
  'chunks:delete': '删除切片',
  'datasets:sync': '从 RAGFlow 同步',
  'datasets:update_layout': '调整文档目录结构',
  'retrieval-test': '检索测试',
}

/** 敏感操作只对管理级可见；部门成员/被授权成员只看文档内容类。 */
const ADMIN_ONLY_AUDIT_ACTIONS = [
  'datasets:create',
  'datasets:update_metadata',
  'datasets:delete',
  'datasets:grant',
  'datasets:revoke',
  'datasets:transfer_owner',
  'datasets:sync',
]
const auditActionOptions = computed(() => {
  const keys = Object.keys(AUDIT_ACTION_LABELS).filter(
    (key) => auditCanManage.value || !ADMIN_ONLY_AUDIT_ACTIONS.includes(key),
  )
  return keys.map((key) => ({ value: key, label: AUDIT_ACTION_LABELS[key] }))
})

const currentDatasetId = () => {
  const dataset = selectedDataset.value
  return dataset ? (dataset.ragflow_dataset_id || dataset.id || '') : ''
}

const loadAuditLogs = async (reset = false) => {
  const datasetId = currentDatasetId()
  if (!datasetId || auditLoading.value) return
  if (reset) {
    auditPage.value = 1
    // 刻意不清空旧列表：切换 tab 会走到这里，先清空会让面板闪一下空白。
    // 请求成功后再整体替换；失败则保留上一次的结果。
  }
  auditLoading.value = true
  try {
    const res = await axios.get(
      `/api/portal/ragflow/datasets/${encodeURIComponent(datasetId)}/audit-logs`,
      {
        params: {
          page: auditPage.value,
          size: 20,
          ...(auditAction.value ? { action: auditAction.value } : {}),
        },
      },
    )
    const data = res.data?.data || {}
    const items = data.items || []
    auditLogs.value = reset ? items : [...auditLogs.value, ...items]
    auditTotal.value = data.total ?? items.length
    auditCanManage.value = data.can_manage === true
    auditPage.value += 1
  } catch (err) {
    console.error('获取操作日志失败:', err)
    // 刷新失败保留旧数据：把用户正在看的内容清空，比不刷新更糟
  } finally {
    auditLoading.value = false
  }
}

/** 把审计 payload 翻成一句人话——原始 JSON 给使用者看没有意义。 */
const auditLogText = (log: any) => {
  const detail = log?.detail || {}
  const who = log?.user_name || '未知用户'
  const count = (list: any) => (Array.isArray(list) ? list.length : 0)
  switch (log?.action) {
    case 'documents:upload':
      return `${who} 上传了「${detail.file_name || '文档'}」`
    case 'documents:delete':
      return `${who} 删除了 ${count(detail.document_ids) || 1} 个文档`
    case 'documents:parse':
      return `${who} 触发了 ${count(detail.document_ids) || 1} 个文档的解析`
    case 'retrieval-test':
      return `${who} 做了检索测试（命中 ${detail.hit_count ?? 0} 段）`
    case 'datasets:create':
      return `${who} 创建了知识库「${detail.name || ''}」`
    case 'datasets:update_metadata':
      return `${who} 修改了知识库设置`
    case 'datasets:delete':
      return `${who} 删除了知识库`
    case 'datasets:grant':
      return `${who} 新增授权：${detail.target_type === 'role' ? '角色' : '用户'} ${count(detail.target_ids)} 项，影响 ${detail.affected_user_count ?? 0} 人`
    case 'datasets:revoke':
      return `${who} 取消了授权，影响 ${detail.affected_user_count ?? 0} 人`
    case 'datasets:transfer_owner':
      return `${who} 转移了知识库归属人`
    case 'datasets:sync':
      return `${who} 从 RAGFlow 同步了知识库（新增 ${detail.sync_result?.created ?? 0}、更新 ${detail.sync_result?.updated ?? 0}）`
    case 'datasets:update_layout':
      return `${who} 调整了文档目录结构`
    default:
      return `${who} 执行了 ${log?.action || '未知操作'}`
  }
}

// 切到日志 tab 就重新拉一次：
// 只在"列表为空"时加载会导致——在文档 tab 传完文件再切回来，看到的还是旧列表，
// 而"这条操作到底记没记上"恰恰是用户切回来的唯一目的。
watch(detailTab, (tab: 'settings' | 'audit' | 'references') => {
  if (tab === 'audit') loadAuditLogs(true)
  if (tab === 'references') void loadDatasetReferences()
})

// 换库要清空，否则会短暂看到上一个库的记录
watch(
  () => currentDatasetId(),
  () => {
    auditLogs.value = []
    auditTotal.value = 0
    auditPage.value = 1
    auditAction.value = ''
    agentRefs.value = []
    void loadDatasetQuota()
    if (detailTab.value === 'audit') loadAuditLogs(true)
    if (detailTab.value === 'references') void loadDatasetReferences()
  },
)

// ---------- 发现：看得见但还没权限的公共/部门库 ----------
const showDiscover = ref(false)
const discoverItems = ref<any[]>([])
const discoverTotal = ref(0)
const discoverPage = ref(1)
const discoverLoading = ref(false)
const discoverKeyword = ref('')
const applyingDataset = ref<any>(null)
const applyReason = ref('')
const applySubmitting = ref(false)
const DISCOVER_PAGE_SIZE = 10

const openDiscover = () => {
  showDiscover.value = true
  discoverPage.value = 1
  void fetchDiscover(1)
}

const fetchDiscover = async (page = 1) => {
  discoverLoading.value = true
  try {
    const response = await axios.get('/api/portal/ragflow/datasets/discover', {
      params: {
        page,
        size: DISCOVER_PAGE_SIZE,
        keyword: discoverKeyword.value.trim() || undefined,
      },
    })
    const data = response.data?.data || {}
    discoverItems.value = data.items || []
    discoverTotal.value = data.total || 0
    discoverPage.value = page
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    discoverLoading.value = false
  }
}

const startAccessRequest = (item: any) => {
  applyingDataset.value = item
  applyReason.value = ''
}

const submitAccessRequest = async () => {
  const target = applyingDataset.value
  if (!target || applySubmitting.value) return
  applySubmitting.value = true
  try {
    await axios.post(
      `/api/portal/ragflow/datasets/${encodeURIComponent(target.dataset_id)}/access-requests`,
      { reason: applyReason.value.trim() || null },
    )
    showToast('申请已提交，等待库归属人审批', 'success')
    applyingDataset.value = null
    await fetchDiscover(discoverPage.value)
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    applySubmitting.value = false
  }
}

const discoverUpdatedText = (item: any) => {
  const raw = item?.engine_update_time || item?.updated_at
  if (!raw) return ''
  const ts = typeof raw === 'number' ? (raw > 1e12 ? raw : raw * 1000) : Date.parse(String(raw).replace(' ', 'T'))
  if (!ts || Number.isNaN(ts)) return ''
  const days = Math.floor((Date.now() - ts) / 86400000)
  if (days <= 0) return '今天'
  if (days === 1) return '昨天'
  if (days < 30) return `${days} 天前`
  if (days < 365) return `${Math.floor(days / 30)} 个月前`
  return `${Math.floor(days / 365)} 年前`
}

const discoverStatusLabel = (status: string | null) => {
  if (status === 'pending') return '审批中'
  if (status === 'approved') return '已通过'
  if (status === 'rejected') return '已驳回'
  if (status === 'cancelled') return '已撤回'
  return ''
}

// ---------- 配额用量 ----------
const datasetQuota = ref<any>(null)
const docQuotaRatio = computed(() => {
  const docs = datasetQuota.value?.documents
  if (!docs || !docs.limit || docs.used == null) return 0
  return Math.min(1, Number(docs.used) / Number(docs.limit))
})
/** 剩余额度：比比例更直观，「还能传 1997 份」和「用了 3/2000」是同一个数的两种说法 */
const docQuotaRemaining = computed(() => {
  const docs = datasetQuota.value?.documents
  if (!docs || !docs.limit || docs.used == null) return null
  return Math.max(0, Number(docs.limit) - Number(docs.used))
})
const docQuotaTone = computed(() => {
  if (docQuotaRatio.value >= 0.95) return 'bg-red-500 text-red-600'
  if (docQuotaRatio.value >= 0.8) return 'bg-amber-500 text-amber-600'
  return 'bg-emerald-500 text-gray-400'
})

/**
 * 左栏配额条要的是「我还能建几个库」——与当前看哪个库无关，是全局固定值。
 * 所以它有自己的状态：只由 /datasets/quota/me 写，切库、切页面都不动它。
 * 千万不要复用按库查询的 datasetQuota（切库会被清空，数字就会跳）。
 */
const ownedQuota = ref<{ used: number; limit: number } | null>(null)
const quotaLoading = ref(true)
const loadOwnedDatasetQuota = async () => {
  try {
    const response = await axios.get('/api/portal/ragflow/datasets/quota/me')
    const owned = response.data?.data?.owned_datasets
    if (owned && typeof owned.used === 'number') {
      ownedQuota.value = { used: owned.used, limit: Number(owned.limit) || 0 }
    }
  } catch {
    // 拿不到就保持 null（显示「—」）。绝不拿「可见库数」顶替：
    // 可见 = 我拥有的 + 别人授权给我的，口径不同，会让人以为配额在变。
  } finally {
    quotaLoading.value = false
  }
}

const loadDatasetQuota = async () => {
  const dsId = currentDatasetId()
  datasetQuota.value = null
  if (!dsId) return
  try {
    const response = await axios.get(`/api/portal/ragflow/datasets/${encodeURIComponent(dsId)}/quota`)
    datasetQuota.value = response.data?.data || null
  } catch {
    // 配额只是辅助信息：拿不到就不显示，不影响文档列表
  }
}


const canManagePermissions = computed(() => {
  // 与后端 authorization 同码：element:user:edit（菜单可见不等于有权改授权）
  if (!(isAdmin.value || hasPermission('element:user:edit'))) return false
  // 后端的 GET/POST /permissions 都要求**管理级**写权限（部门成员也不行）。
  return canManageDataset(selectedDataset.value)
})
const isKnowledgeEnabled = computed(() => ragflowConfig.value?.knowledge_base_enabled !== false)
const isEngineReady = computed(() => isKnowledgeEnabled.value && engineStatus.value === 'connected' && !loading.value)
/**
 * 引擎连接状态的短文案：挂在标题行的小圆点旁边。
 *
 * 已连接时返回空串 —— 正常状态只留一个绿点，不跟主标题抢注意力；
 * 检测中 / 断连 / 功能关闭才补回两三个字，否则「一个黄点」信息量为零。
 */
const engineStatusHint = computed(() => {
  if (!isKnowledgeEnabled.value) return '功能未开启'
  if (engineStatus.value === 'checking') return '引擎连接中'
  if (engineStatus.value === 'connected') return ''
  return '引擎未连接'
})

/**
 * 圆点本身没有文字，屏幕阅读器与 tooltip 需要一句带主语的完整描述，
 * 不能直接复用上面的短文案（「未连接」单独播报会让人不知道连的是什么）。
 */
const engineStatusAriaLabel = computed(() => {
  if (!isKnowledgeEnabled.value) return '知识库功能未开启'
  if (engineStatus.value === 'checking') return '知识库引擎连接中'
  if (engineStatus.value === 'connected') return '知识库引擎已连接'
  return '知识库引擎未连接'
})

const selectedDatasetId = computed(() => selectedDataset.value?.ragflow_dataset_id || selectedDataset.value?.id || '')

/**
 * 解析算法选项：说明文案内联到下拉里（第一行名称 + 算法码，第二行说明），
 * 不再在下拉外面挂一条蓝色提示框——选完就得往下看半天才知道它是什么意思。
 */
const CHUNK_METHOD_OPTIONS: { value: string; label: string; code: string; desc: string }[] = [
  {
    value: 'naive',
    label: '通用切分',
    code: 'Naive',
    desc: '适合绝大部分规则文档，按段落与 Token 长度物理切分，简单高效。',
  },
  {
    value: 'qa',
    label: '问答对模型',
    code: 'QA',
    desc: '适合 FAQ 常见问答库、客服指引，自动调用大模型提取匹配的 Q&A 问答对。',
  },
  {
    value: 'table',
    label: '表格切片',
    code: 'Table',
    desc: '适合报表、带密集表格的 PDF 或 Excel，专门保留表格的行列逻辑特征。',
  },
  {
    value: 'laws',
    label: '法律法规',
    code: 'Laws',
    desc: '适合条规文件，按「第 X 条 / 第 X 款」进行层级解析切片。',
  },
  {
    value: 'paper',
    label: '学术论文',
    code: 'Paper',
    desc: '针对论文报告结构设计，自动识别标题和段落，智能排除参考文献等噪音。',
  },
  {
    value: 'resume',
    label: '简历解析',
    code: 'Resume',
    desc: '专门解析个人履历，智能识别并提取教育背景、工作经历等核心属性。',
  },
  {
    value: 'book',
    label: '图书解析',
    code: 'Book',
    desc: '针对长篇连贯文学作品，按大篇幅连续小说段落逻辑进行切片。',
  },
  {
    value: 'manual',
    label: '手动微调',
    code: 'Manual',
    desc: '适合对分块有严苛要求的文件，解析后由人工手动调整切分边界。',
  },
  {
    value: 'one',
    label: '单文件不切分',
    code: 'One',
    desc: '将整个文档作为一个 Chunk，适合短语列表、特定规则名称等无需分割的文件。',
  },
]

/** 兜底项：历史脏值也不让下拉显示空白（显式写字面量，避免下标访问被判为可能 undefined） */
const FALLBACK_CHUNK_OPTION = {
  value: 'naive',
  label: '通用切分',
  code: 'Naive',
  desc: '适合绝大部分规则文档，按段落与 Token 长度物理切分，简单高效。',
}

const chunkMethodOptionOf = (value: string) =>
  CHUNK_METHOD_OPTIONS.find(option => option.value === value) ?? FALLBACK_CHUNK_OPTION

const extractError = (err: unknown) => {
  const anyErr = err as any
  return anyErr?.response?.data?.detail || anyErr?.response?.data?.message || anyErr?.message || '操作失败'
}

const friendlyRagFlowError = computed(() => {
  if (!errorMessage.value) return ''
  const lower = errorMessage.value.toLowerCase()
  if (
    lower.includes('ragflow') ||
    lower.includes('bad gateway') ||
    lower.includes('failed to connect') ||
    lower.includes('configuration missing')
  ) {
    return '当前无法连接 RAGFlow 服务，请确认 RAGFlow 服务是否可访问、网关是否正常，以及系统配置中的 RAGFlow 地址/API Key 是否正确。'
  }
  return errorMessage.value
}
)

const ragflowApiUrl = computed(() => ragflowConfig.value?.api_url || '未配置')
const apiData = (response: any) => response?.data?.data ?? response?.data ?? []
// 中英文逗号都认：手动粘贴或 AI 回填经常给中文逗号，
// 只按半角拆会得到一个"财务，报税"这样的整标签。
const normalizeTags = (text: string) =>
  text.split(/[,，\n]/).map(t => t.trim()).filter(Boolean)

const resetForm = () => {
  form.value = {
    name: '',
    description: '',
    chunk_method: 'naive',
    ownerDeptId: 0,
    ownerText: '',
    visibility: 'private',
    tags: [] as string[],
    notes: ''
  }
}

const openCreate = () => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能创建知识库', 'warning')
    return
  }
  resetForm()
  // 下拉展开态是弹窗级状态，重新打开时必须收起，避免"上次没关掉的菜单"
  visibilityMenuOpen.value = false
  chunkMenuOpen.value = false
  deptMenuOpen.value = false
  showCreateModal.value = true
}

const openEdit = (dataset: KnowledgeBase) => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能编辑知识库', 'warning')
    return
  }
  // 从左侧树直接点「编辑」时，详情页可能还停在上一个库：datasetPermissions
  // 会是别人的数据，弹窗里「将失去 N 个授权」的数字就错位了。走 selectDatasetNode
  // 顺带把权限列表刷成这个库的；已经选中时只更新引用，不重复请求。
  const editingDsId = dataset.ragflow_dataset_id || dataset.id || ''
  if (editingDsId && editingDsId !== selectedId.value) {
    selectDatasetNode(dataset)
  } else {
    selectedDataset.value = dataset
  }
  visibilityMenuOpen.value = false
  deptMenuOpen.value = false
  form.value = {
    name: dataset.platform_name || dataset.name || '',
    description: dataset.platform_description || dataset.description || '',
    chunk_method: 'naive',
    ownerDeptId: dataset.owner_dept_id || 0,
    ownerText: dataset.owner || '',
    // 与详情页展示口径一致：元数据缺失 / visibility 为空时按 public 兜底。
    // 原先写 `|| 'private'`，这类库在弹窗里会显示成「个人私有」，用户只改个
    // 名称保存就把它静默改成 private，其他被授权的人瞬间失去访问。
    visibility: visibilityOf(dataset),
    tags: [...(dataset.tags || [])],
    notes: dataset.notes || ''
  }

  customQuestions.value = []
  const localExtra = dataset.local_metadata?.extra_config || {}
  if (localExtra.custom_questions && Array.isArray(localExtra.custom_questions)) {
    customQuestions.value = localExtra.custom_questions.map(q => ({
      label: q.label || '',
      query: q.query || ''
    }))
  }
  
  showEditModal.value = true
}

const aiOverwritePending = ref(false)

const analyzeMetadataByAI = async () => {
  if (!selectedDataset.value) return
  const datasetId = selectedDataset.value.ragflow_dataset_id || selectedDataset.value.id
  if (!datasetId) return

  // AI 结果会直接写回表单，已填内容会被静默冲掉，先征得确认
  const hasContent = Boolean(
    form.value.description?.trim() || form.value.tags?.length || form.value.notes?.trim()
  )
  if (hasContent) {
    aiOverwritePending.value = true
    return
  }
  await runAiAnalyze()
}

const confirmAiOverwrite = async () => {
  aiOverwritePending.value = false
  await runAiAnalyze()
}

const runAiAnalyze = async () => {
  if (!selectedDataset.value) return
  const datasetId = selectedDataset.value.ragflow_dataset_id || selectedDataset.value.id
  if (!datasetId) return

  aiAnalyzing.value = true
  try {
    const response = await axios.post(`/api/portal/ragflow/datasets/${datasetId}/ai-analyze`)
    const resData = apiData(response)
    if (resData) {
      if (resData.description) form.value.description = resData.description
      if (resData.tags) form.value.tags = normalizeTags(String(resData.tags))
      if (resData.notes) form.value.notes = resData.notes
      showToast('AI 智能分析完成，已自动填充元数据', 'success')
    }
  } catch (err) {
    showToast(extractError(err) || 'AI 分析失败，请重试', 'error')
  } finally {
    aiAnalyzing.value = false
  }
}

// 获取知识库列表
const retryAfterError = async () => {
  showErrorBanner.value = false
  errorMessage.value = ''
  await fetchDatasets()
}

/** 引擎挂了但还能看到旧数据时置为 true，页面顶部提示"这是缓存" */
const datasetsStale = ref(false)

const fetchDatasets = async (force = false) => {
  if (!isKnowledgeEnabled.value) {
    datasets.value = []
    engineStatus.value = 'disconnected'
    loading.value = false
    return
  }
  loading.value = true
  engineStatus.value = 'checking'
  errorMessage.value = ''
  try {
    const response = await axios.get('/api/portal/ragflow/datasets', {
      params: { page_size: 5000, refresh: force ? 1 : 0 },
    })
    datasets.value = apiData(response)
    datasetsStale.value = response.data?.stale === true
    engineStatus.value = 'connected'
    void loadOwnedDatasetQuota()
    void loadRecentVisits()
    // 列表页的数据源与 datasets 分开（服务端分页）：刷新数据后同步当前页，
    // 否则刚改完可见范围/删完库，列表还停在旧数据上
    if (listScope.value) void fetchLibraryList()
    
    // 进页面落在「概览」，不再默认选中第一个库。原先的默认选中必须顺手改
    // activeVisibility 去对齐 tab，否则左侧「授权可见 0 个」右侧却显示一个
    // TEAM 级库——为了兜这个错位才有的补偿逻辑，去掉默认选中后一起消失。
    if (selectedType.value === 'dataset' && selectedId.value) {
      // 刷新后保持之前的选中，只更新数据引用
      const found = datasets.value.find(d => (d.ragflow_dataset_id || d.id) === selectedId.value)
      if (found) {
        selectedDataset.value = found
      } else {
        // 库被删除或已失去可见性：回落概览，别让右侧停在一个左侧不存在的节点上
        showOverview()
      }
    }
  } catch (err) {
    errorMessage.value = extractError(err)
    engineStatus.value = 'disconnected'
    showErrorBanner.value = true
  } finally {
    loading.value = false
  }
}

// 只读部门目录：失败不阻塞知识库列表，仅在归属部门选择器里提示
const fetchDepartmentOptions = async () => {
  try {
    const response = await axios.get('/api/portal/departments/options')
    departmentOptions.value = response.data?.items || []
    departmentOptionsError.value = ''
  } catch (err) {
    departmentOptions.value = []
    departmentOptionsError.value = extractError(err) || '部门目录加载失败'
  }
}

// 展开/收起知识库，展开时懒加载文档
const toggleDatasetExpand = async (dataset: KnowledgeBase, forceExpand = false) => {
  const dsId = dataset.ragflow_dataset_id || dataset.id || ''
  if (!dsId) return

  if (forceExpand) {
    expandedDatasetIds.value[dsId] = true
  } else {
    expandedDatasetIds.value[dsId] = !expandedDatasetIds.value[dsId]
  }

  // 展开即拉当前页：文档列表现在只有一页数据，缓存整份没有意义，
  // 而沿用旧页会导致「页码回到 1、内容还是上次翻到的那页」
  if (expandedDatasetIds.value[dsId] && !dataset.is_missing_in_ragflow) {
    await fetchDocumentsForDataset(dsId)
  }
}

// 获取某个知识库下的文档
// 同一知识库可能被轮询、手动刷新、上传后刷新同时触发，用序号只认最后一次请求
const documentsReqSeq: Record<string, number> = {}

/** 图片转 md 确认入库后刷新列表：新文档会出现在别处渲染的文档区 */
const onImageMarkdownUploaded = () => {
  if (selectedDataset.value?.id) {
    fetchDocumentsForDataset(selectedDataset.value.id, { silent: true })
  }
}

const onUploaderNotify = (payload: { message: string; type: 'success' | 'error' | 'warning' }) => {
  showToast(payload.message, payload.type)
}

/** 上传入口分两档：文档走 RAGFlow 直接解析，图片先转 md 再入库 */
const uploadTab = ref<'doc' | 'img'>('doc')

/**
 * 文档列表的浏览状态（分页 + 筛选 + 排序）。
 *
 * 为什么全部交给服务端：一个库可能有几千份文档，原来前端一次拉 1000 条、
 * 再在本地过滤/排序，超过 1000 份会**静默截断**（列表和文档数一起少算），
 * 而且「共 N 份」与实际条数对不上。现在只拉当前页，过滤/排序/总数都由后端算。
 */
const docPage = ref(1)
const docPageSize = ref(50)
const docKeyword = ref('')
const docStatus = ref('')
const docSort = ref('updated')
const docFolder = ref('')
const docTotal = ref(0)
const docAllTotal = ref(0)
const docStatusCounts = ref<Record<string, number>>({})
const docFolderCounts = ref<Record<string, number>>({})
const DOC_PAGE_SIZES = [20, 50, 100]
let docSearchTimer: ReturnType<typeof setTimeout> | null = null

const resetDocBrowsing = () => {
  docPage.value = 1
  docKeyword.value = ''
  docStatus.value = ''
  docSort.value = 'updated'
  docFolder.value = ''
  docTotal.value = 0
  docAllTotal.value = 0
  docStatusCounts.value = {}
  docFolderCounts.value = {}
  if (docSearchTimer) {
    clearTimeout(docSearchTimer)
    docSearchTimer = null
  }
}

const fetchDocumentsForDataset = async (
  dsId: string,
  options: { silent?: boolean; refresh?: boolean } = {},
) => {
  const seq = (documentsReqSeq[dsId] = (documentsReqSeq[dsId] || 0) + 1)
  documentsLoadingMap.value[dsId] = true
  try {
    // 页码/关键字/状态/排序/文件夹全部下发给后端：本地只剩当前页，
    // 再过滤一次会漏掉其他页的命中，也会让分页总数与实际条数打架。
    const params: Record<string, string | number> = {
      page: docPage.value,
      page_size: docPageSize.value,
      sort: docSort.value,
    }
    const keyword = docKeyword.value.trim()
    if (keyword) params.name = keyword
    if (docStatus.value) params.status = docStatus.value
    if (docFolder.value) params.folder = docFolder.value
    // 解析中的状态只能靠回源看到：后端对文档全量做了 60s 缓存，
    // 轮询不带 refresh 的话进度条会卡一分钟不动
    if (options.refresh) params.refresh = 1

    const response = await axios.get(`/api/portal/ragflow/datasets/${dsId}/documents`, { params })
    if (seq !== documentsReqSeq[dsId]) return
    const docs = apiData(response) as KnowledgeDocument[]
    documentsMap.value[dsId] = docs
    documentsErrorMap.value[dsId] = false

    // 真实总数与全库总数分开记：「共 N 份」用过滤后的 total，
    // 空态判断（这个库到底有没有文档）用 all_total
    const total = Number(response.data?.total)
    const allTotal = Number(response.data?.all_total)
    docTotal.value = Number.isFinite(total) ? total : docs.length
    docAllTotal.value = Number.isFinite(allTotal) ? allTotal : docs.length
    docStatusCounts.value = (response.data?.status_counts || {}) as Record<string, number>
    docFolderCounts.value = (response.data?.folders || {}) as Record<string, number>

    // 页码越界（删除/筛选变化后）回退到最后一页，别让界面停在空白页
    const maxPage = Math.max(1, Math.ceil(docTotal.value / docPageSize.value))
    if (docPage.value > maxPage) {
      docPage.value = maxPage
      if (seq === documentsReqSeq[dsId]) {
        void fetchDocumentsForDataset(dsId, options)
      }
      return
    }

    // 更新对应知识库的文档数量计数：用全库总数，不是当前页条数
    const dataset = datasets.value.find(d => (d.ragflow_dataset_id || d.id) === dsId)
    if (dataset) {
      dataset.doc_count = docAllTotal.value
      dataset.document_count = docAllTotal.value
    }

    // 自动更新并同步清理 parsingDocIds
    const nextParsing = { ...parsingDocIds.value }
    let updated = false
    for (const d of docs) {
      if (nextParsing[d.id] && getDocStatus(d) !== 'parsing') {
        delete nextParsing[d.id]
        updated = true
      }
    }
    if (updated) {
      parsingDocIds.value = nextParsing
    }

    // 自动触发或检查是否需要轮询
    checkAndStartDatasetPolling(dsId)
  } catch (err) {
    if (seq !== documentsReqSeq[dsId]) return
    // 显式区分「加载失败」与「确实没有文档」，否则树里会显示成「暂无文档」
    documentsErrorMap.value[dsId] = true
    // 搜索会一次性拉多个库，失败时逐个弹 toast 会把界面刷屏
    if (!options.silent) showToast(extractError(err), 'error')
    documentsMap.value[dsId] = []
  } finally {
    // 只有最后一次请求才有权关掉 loading，否则早返回的请求会让 spinner 提前消失
    if (seq === documentsReqSeq[dsId]) documentsLoadingMap.value[dsId] = false
  }
}

const datasetPermissions = ref<{ users: any[], roles: any[], ownerUserId: number | null }>({
  users: [],
  roles: [],
  ownerUserId: null,
})
const loadingPermissions = ref(false)
const permissionsError = ref(false)
/** 只读成员查不到授权名单（后端按写权限校验），这是既定权限而不是故障 */
const permissionsRestricted = ref(false)

/** 当前选中的库是否为个人私有：private 的语义是「仅创建人」，因此不允许分配授权 */
const isPrivateDataset = computed(
  () => !!selectedDataset.value && visibilityOf(selectedDataset.value) === 'private'
)

/** 当前库是否已有授权对象：把可见范围改成 private 前必须提示"授权会失效" */
const hasExistingPermissions = computed(
  () => datasetPermissions.value.users.length > 0 || datasetPermissions.value.roles.length > 0
)

const fetchDatasetPermissions = async (datasetId: string) => {
  // 只读成员对这个库没有写权限，后端 GET /permissions 必然 403。
  // 与其发一个注定失败的请求再显示"读取失败"，不如直接说明"看不到名单是权限所致"，
  // 否则用户会以为系统故障（红色报错 + 重试按钮）。
  const target = datasets.value.find(d => (d.ragflow_dataset_id || d.id) === datasetId)
  if (target && !canManageDataset(target)) {
    permissionsRestricted.value = true
    permissionsError.value = false
    datasetPermissions.value = { users: [], roles: [], ownerUserId: null }
    loadingPermissions.value = false
    return
  }
  permissionsRestricted.value = false
  loadingPermissions.value = true
  permissionsError.value = false
  datasetPermissions.value = { users: [], roles: [], ownerUserId: null }
  try {
    const response = await axios.get(`/api/portal/ragflow/datasets/${datasetId}/permissions`)
    const data = response.data?.data || {}
    datasetPermissions.value = {
      users: data.users || [],
      roles: data.roles || [],
      ownerUserId: data.owner_user_id ?? null,
    }
  } catch (err) {
    // 必须显式区分失败：静默时界面会显示「未分配权限」，让管理员误判为无人有权限
    permissionsError.value = true
    console.error('获取知识库权限分配失败:', err)
  } finally {
    loadingPermissions.value = false
  }
}

// 反向分配成员授权的状态与交互
const showAddPermissionModal = ref(false)
const assignType = ref<'role' | 'user'>('role')
const selectedCandidateIds = ref<number[]>([])
const candidates = ref<{ roles: any[], users: any[] }>({ roles: [], users: [] })
const savingPerms = ref(false)
const candidateSearchQuery = ref('')

const availableRoles = computed(() => {
  const grantedCodes = (datasetPermissions.value.roles || []).map(r => r.code)
  let filtered = (candidates.value.roles || []).filter(r => !grantedCodes.includes(r.code))
  if (candidateSearchQuery.value) {
    const q = candidateSearchQuery.value.toLowerCase()
    filtered = filtered.filter(r => 
      (r.name && r.name.toLowerCase().includes(q)) || 
      (r.code && r.code.toLowerCase().includes(q))
    )
  }
  return filtered
})

const availableUsers = computed(() => {
  const grantedNames = (datasetPermissions.value.users || []).map(u => u.user_name)
  let filtered = (candidates.value.users || []).filter(u => !grantedNames.includes(u.user_name))
  if (candidateSearchQuery.value) {
    const q = candidateSearchQuery.value.toLowerCase()
    filtered = filtered.filter(u =>
      (u.real_name && u.real_name.toLowerCase().includes(q)) ||
      (u.user_name && u.user_name.toLowerCase().includes(q)) ||
      // 按部门名搜：想找"开发部的人"时不用逐个点开看
      (u.departments || []).some((dept: any) =>
        String(dept?.name || '').toLowerCase().includes(q),
      )
    )
  }
  return filtered
})

const openAddPermissionModal = async () => {
  selectedCandidateIds.value = []
  showAddPermissionModal.value = true
  try {
    const res = await axios.get('/api/portal/metadata/candidates')
    candidates.value = res.data?.data || { roles: [], users: [] }
  } catch (err) {
    console.error('获取候选列表失败:', err)
  }
}

const closeAddPermissionModal = () => {
  showAddPermissionModal.value = false
  selectedCandidateIds.value = []
  candidateSearchQuery.value = ''
}

const toggleCandidateSelection = (id: number) => {
  const idx = selectedCandidateIds.value.indexOf(id)
  if (idx > -1) {
    selectedCandidateIds.value.splice(idx, 1)
  } else {
    selectedCandidateIds.value.push(id)
  }
}

const submitPermissions = async () => {
  if (!selectedCandidateIds.value.length || !selectedDatasetId.value) return
  savingPerms.value = true
  try {
    await axios.post(`/api/portal/ragflow/datasets/${selectedDatasetId.value}/permissions`, {
      target_type: assignType.value,
      target_ids: selectedCandidateIds.value
    })
    showToast('分配授权成功', 'success')
    closeAddPermissionModal()
    await fetchDatasetPermissions(selectedDatasetId.value)
  } catch (err) {
    showToast('分配授权失败', 'error')
  } finally {
    savingPerms.value = false
  }
}

const removePermission = async (type: string, id: number, name: string) => {
  if (!selectedDatasetId.value) return
  pendingPermissionRemoval.value = { type, id, name }
}

const removingPermission = ref(false)
const confirmRemovePermission = async () => {
  const pending = pendingPermissionRemoval.value
  if (!pending || !selectedDatasetId.value || removingPermission.value) return
  removingPermission.value = true
  try {
    await axios.delete(`/api/portal/ragflow/datasets/${selectedDatasetId.value}/permissions`, {
      data: {
        target_type: pending.type,
        target_id: pending.id
      }
    })
    showToast('取消授权成功', 'success')
    await fetchDatasetPermissions(selectedDatasetId.value)
  } catch (err) {
    showToast('取消授权失败', 'error')
  } finally {
    removingPermission.value = false
    pendingPermissionRemoval.value = null
  }
}

/**
 * 回到概览态：右侧换成资产汇总，左侧「概览」入口高亮。
 *
 * 概览用 `selectedType === null` 表达，不另加一个 boolean：选中态本来就只有一个，
 * 多一个 showOverview 标志就会出现「概览开着、某个库也选着」的矛盾状态。
 */
// 快捷视图的「全部 / 收藏 / 最近」不是筛选可见范围，而是换主区内容：
// null = 概览面板，'all' | 'favorite' | 'recent' = 库列表
const listScope = ref<null | 'all' | 'favorite' | 'recent'>(null)
/** 快捷视图是否收起（默认展开；收起后左栏只剩搜索、配额、按范围与部门树） */
const quickViewsCollapsed = ref(false)

/** 左栏折叠：表格列多的时候把导航整列收起来，主区吃满宽度 */
const navCollapsed = ref(
  typeof window !== 'undefined' && window.matchMedia('(max-width: 1023px)').matches,
)

/**
 * 手机视口（<768px）：方案 A 的移动端形态开关。
 * 与「我的任务 / 工作空间 / 系统设置」三页保持一致，统一按 768px 切分；
 * 桌面端一律走原样分支——新增样式全部带 md: 回退，保证 ≥768px 零回归。
 */
const phoneMediaQuery = typeof window !== 'undefined'
  ? window.matchMedia('(max-width: 767px)')
  : null
const isPhone = ref(phoneMediaQuery?.matches ?? false)

const syncPhoneViewport = () => {
  const next = phoneMediaQuery?.matches ?? false
  if (next === isPhone.value) return
  isPhone.value = next
  if (next) {
    // 桌面（左栏展开、navCollapsed=false）拖窄到手机宽度时，左栏会立刻以全屏抽屉＋遮罩
    // 的姿态弹出来；这里主动收起，手机端进入时保持「一屏一件事」的初始态。
    navCollapsed.value = true
  } else {
    // 跨回桌面时收掉移动端浮层，避免桌面上凭空挂着抽屉
    mobileDatasetMenu.value = null
  }
}

onMounted(() => {
  syncPhoneViewport()
  phoneMediaQuery?.addEventListener('change', syncPhoneViewport)
})
onUnmounted(() => {
  phoneMediaQuery?.removeEventListener('change', syncPhoneViewport)
})

// 收藏与最近访问后端还没有接口，先占位：计数为 0、列表走空态，不放假数据
/**
 * 引用与授权两个数字回答「改动这个库会波及谁」：
 * 引用 = 智能体检索不到内容，授权 = 这些人/角色失去入口。列表只给数量，明细在库信息里看。
 */
/** 列表看字段对齐、卡片看整体轮廓：库多时列表扫得快，库少时卡片更好点 */
const LIBRARY_VIEW_OPTIONS = [
  { key: 'list', label: '列表', icon: 'M4 6h16M4 12h16M4 18h16' },
  { key: 'card', label: '卡片', icon: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z' },
] as const
const libraryView = ref<'list' | 'card'>('list')
/** 手机上 11 列列表必然横溢，强制走卡片流；桌面端仍按用户选择的视图 */
const effectiveLibraryView = computed(() => (isPhone.value ? 'card' : libraryView.value))

const libraryRefHint = (ds: KnowledgeBase): string => {
  const count = ds.agent_ref_count ?? 0
  return count ? `被 ${count} 个智能体引用` : '没有智能体引用这个库'
}

const libraryGrantText = (ds: KnowledgeBase): string => {
  const users = ds.grant_user_count ?? 0
  const roles = ds.grant_role_count ?? 0
  if (!users && !roles) return '—'
  if (users && roles) return `${users}+${roles}`
  return users ? `${users} 人` : `${roles} 角色`
}

const libraryDescOf = (ds: KnowledgeBase): string =>
  (ds.platform_description || ds.description || '').trim() || '暂无描述'

const libraryGrantHint = (ds: KnowledgeBase): string => {
  const users = ds.grant_user_count ?? 0
  const roles = ds.grant_role_count ?? 0
  if (!users && !roles) return '没有额外授权，只有归属人和可见范围决定谁能进'
  return `授权给 ${users} 个用户、${roles} 个角色`
}

/** 收藏是个人视图：列表接口带回 is_favorited，前端直接数，不再留占位 */
const favoriteCount = computed(() => datasets.value.filter(dataset => dataset.is_favorited).length)

/** 最近访问：后端 Redis 里按人留 30 天，这里只拿顺序，库数据仍来自 datasets */
const recentIds = ref<string[]>([])
const recentCount = computed(() => recentIds.value.length)
const loadRecentVisits = async () => {
  try {
    const response = await axios.get('/api/portal/ragflow/datasets/recent', { params: { limit: 20 } })
    recentIds.value = response.data?.data?.dataset_ids || []
  } catch {
    recentIds.value = []
  }
}

const isOverviewView = computed(() => selectedType.value === null && !listScope.value)

// 库列表的本地过滤条件：不联动左栏树，列表页自己筛自己
const libraryQuery = ref('')
const libraryScope = ref<'all' | 'missing' | VisibilityScope>('all')

const libraryRowId = (dataset: KnowledgeBase) => dataset.ragflow_dataset_id || dataset.id || ''

/**
 * 库列表改成**服务端分页**。
 *
 * 左树仍然需要完整的部门结构（datasets 全量），但列表页是「浏览 + 批量操作」：
 * 上千个库一次全渲染既拖首屏也拖滚动；更关键的是搜索/可见范围过滤必须和分页
 * 落在同一个数据源上，否则「第 2 页」只是本地过滤后的切片，页码与总数对不上。
 */
const libraryRows = ref<KnowledgeBase[]>([])
const libraryTotal = ref(0)
const libraryPage = ref(1)
const libraryPageSize = ref(20)
const libraryLoading = ref(false)
const librarySort = ref<'updated' | 'name' | 'docs'>('updated')
let libraryRequestSeq = 0
let librarySearchTimer: ReturnType<typeof setTimeout> | null = null

const LIBRARY_PAGE_SIZES = [20, 50, 100]
const LIBRARY_SORT_OPTIONS = [
  { key: 'updated' as const, label: '最近更新' },
  { key: 'name' as const, label: '名称' },
  { key: 'docs' as const, label: '文档数' },
] as const

const fetchLibraryList = async () => {
  if (!listScope.value) return
  const seq = (libraryRequestSeq += 1)
  libraryLoading.value = true
  try {
    const params: Record<string, string | number> = {
      page: libraryPage.value,
      page_size: libraryPageSize.value,
      sort: librarySort.value,
    }
    const keyword = libraryQuery.value.trim()
    if (keyword) params.keyword = keyword
    if (libraryScope.value === 'missing') params.missing = 1
    else if (libraryScope.value !== 'all') params.visibility = libraryScope.value
    if (listScope.value === 'favorite') params.favorite = 1
    if (listScope.value === 'recent') {
      // 最近访问按 ZSET 顺序取；没有记录就不要发请求（空 ids 会被后端当成「不过滤」）
      if (!recentIds.value.length) {
        libraryRows.value = []
        libraryTotal.value = 0
        return
      }
      params.ids = recentIds.value.join(',')
    }

    const response = await axios.get('/api/portal/ragflow/datasets', { params })
    if (seq !== libraryRequestSeq) return
    libraryRows.value = apiData(response) as KnowledgeBase[]
    const total = Number(response.data?.total)
    libraryTotal.value = Number.isFinite(total) ? total : libraryRows.value.length

    // 删库/筛选变化后当前页可能越界：退到最后一页，别让界面停在一张空白页上
    const maxPage = Math.max(1, Math.ceil(libraryTotal.value / libraryPageSize.value))
    if (libraryPage.value > maxPage) {
      libraryPage.value = maxPage
      if (seq === libraryRequestSeq) void fetchLibraryList()
    }
  } catch (err) {
    if (seq !== libraryRequestSeq) return
    libraryRows.value = []
    libraryTotal.value = 0
    showToast(extractError(err) || '知识库列表加载失败', 'error')
  } finally {
    if (seq === libraryRequestSeq) libraryLoading.value = false
  }
}

/** 搜索框：300ms 防抖后回第 1 页再请求（每敲一个字就打一次引擎会把列表拖到没法用） */
const onLibraryQueryInput = (value: string) => {
  libraryQuery.value = value
  libraryPage.value = 1
  if (librarySearchTimer) clearTimeout(librarySearchTimer)
  librarySearchTimer = setTimeout(() => { void fetchLibraryList() }, 300)
}

const onLibraryScopeChange = (event: Event) => {
  libraryScope.value = (event.target as HTMLSelectElement).value as 'all' | 'missing' | VisibilityScope
  libraryPage.value = 1
  void fetchLibraryList()
}

const onLibrarySortChange = (event: Event) => {
  librarySort.value = (event.target as HTMLSelectElement).value as 'updated' | 'name' | 'docs'
  libraryPage.value = 1
  void fetchLibraryList()
}

const onLibraryPageChange = (page: number) => {
  libraryPage.value = page
  void fetchLibraryList()
}

const onLibraryPageSizeChange = (size: number) => {
  libraryPageSize.value = size
  libraryPage.value = 1
  void fetchLibraryList()
}

/** 能勾选的只有能管理的库：没权限的勾上也删不掉，不如直接置灰 */
const librarySelectableRows = computed(() => libraryRows.value.filter(canManageDataset))

const librarySelectedCount = computed(() =>
  librarySelectableRows.value.filter(dataset => selectedDatasetIds.value.includes(libraryRowId(dataset))).length
)

const libraryAllSelected = computed(() =>
  librarySelectableRows.value.length > 0
  && librarySelectedCount.value === librarySelectableRows.value.length
)

const toggleLibrarySelectAll = () => {
  const ids = librarySelectableRows.value.map(libraryRowId)
  // 全选只作用于当前页：跨页全选等于「一键勾上 860 个库」，配合批量删除是灾难。
  // 已勾选的跨页保留，并在分页条上写明数量。
  selectedDatasetIds.value = libraryAllSelected.value
    ? selectedDatasetIds.value.filter(id => !ids.includes(id))
    : Array.from(new Set([...selectedDatasetIds.value, ...ids]))
}

const libraryListTitle = computed(() => {
  if (listScope.value === 'favorite') return '我的收藏'
  if (listScope.value === 'recent') return '最近访问'
  return '全部知识库'
})

const libraryListSubtitle = computed(() => {
  if (listScope.value === 'favorite') return `${libraryTotal.value} 个已收藏的知识库`
  if (listScope.value === 'recent') return `${recentIds.value.length} 个最近打开过的知识库（保留 30 天）`
  return `${libraryTotal.value} 个知识库`
})

const libraryListEmpty = computed(() => {
  if (listScope.value === 'favorite') return '还没有收藏的知识库，进入任意库点右上角「收藏」即可'
  if (listScope.value === 'recent') return '还没有访问记录，进任意库看一次就会出现在这里'
  return '还没有知识库'
})

/** 收藏 / 取消收藏：只影响自己的「我的收藏」，不动权限 */
const favoriteBusy = ref(false)
/** 库头「更多」下拉：编辑 / 转移 / 引用授权 / 删除都收在这里 */
const libMoreOpen = ref(false)
const toggleFavorite = async (dataset?: KnowledgeBase | null) => {
  const target = dataset || selectedDataset.value
  const dsId = target?.ragflow_dataset_id || target?.id
  if (!target || !dsId || favoriteBusy.value) return
  const next = !target.is_favorited
  favoriteBusy.value = true
  try {
    if (next) {
      await axios.post(`/api/portal/ragflow/datasets/${encodeURIComponent(dsId)}/favorite`)
    } else {
      await axios.delete(`/api/portal/ragflow/datasets/${encodeURIComponent(dsId)}/favorite`)
    }
    // 列表与当前选中是同一批对象引用，改一处就同时生效
    const hit = datasets.value.find(item => (item.ragflow_dataset_id || item.id) === dsId)
    if (hit) hit.is_favorited = next
    if (target !== hit) target.is_favorited = next
    showToast(next ? '已加入「我的收藏」' : '已取消收藏', 'success')
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    favoriteBusy.value = false
  }
}

/** 该库的虚拟文件夹数（folder_structure 的 key 数） */
const datasetFolderCount = computed(() => {
  const structure = selectedDataset.value?.local_metadata?.extra_config?.folder_structure
  return structure ? Object.keys(structure).length : 0
})

/** 负责人：归属人优先，历史库回落到创建人文本 */
const libraryOwnerOf = (dataset: KnowledgeBase) =>
  dataset.owner_user_name || dataset.created_by || dataset.owner || '—'

const libraryUpdatedAtOf = (dataset: KnowledgeBase) => {
  const raw = dataset.update_time || dataset.updated_at
  return raw ? formatDate(raw) : '—'
}

/** 切到库列表：不选具体库，抽屉也收起，避免列表被详情挤走 */
/**
 * 切到库列表：不选具体库，抽屉也收起，避免列表被详情挤走。
 *
 * 列表数据独立于左树的 datasets（服务端分页），所以要显式请求一次；
 * 「最近访问」的顺序来自 Redis，得先把它取回来，否则 ids 为空会退化成空列表。
 */
const openLibraryList = async (scope: 'all' | 'favorite' | 'recent') => {
  // 手机端抽屉里点快捷视图：主区已经切过去了，抽屉必须一起收起，否则用户看不到变化
  if (isPhone.value) navCollapsed.value = true
  listScope.value = scope
  selectedDatasetIds.value = []
  selectedType.value = null
  selectedId.value = ''
  selectedDataset.value = null
  selectedDocument.value = null
  drawerOpen.value = false
  libraryPage.value = 1
  libraryRows.value = []
  libraryTotal.value = 0
  if (scope === 'recent') await loadRecentVisits()
  await fetchLibraryList()
}

const showOverview = () => {
  // 同 openLibraryList：手机端抽屉里点「概览」也要收起抽屉
  if (isPhone.value) navCollapsed.value = true
  listScope.value = null
  selectedType.value = null
  selectedId.value = ''
  selectedDataset.value = null
  selectedDocument.value = null
}

// 选中知识库节点
// 树节点右键菜单：树里不挂悬停按钮，操作都收进这里
const datasetMenu = ref<{ x: number; y: number; dataset: KnowledgeBase } | null>(null)

const openDatasetMenu = (event: MouseEvent, dataset: KnowledgeBase) => {
  event.preventDefault()
  datasetMenu.value = { x: event.clientX, y: event.clientY, dataset }
}

const closeDatasetMenu = () => {
  datasetMenu.value = null
}

const runDatasetMenu = (action: 'folder' | 'edit' | 'delete', datasetArg?: KnowledgeBase) => {
  const target = datasetArg ?? datasetMenu.value?.dataset
  closeDatasetMenu()
  if (!target) return
  if (action === 'folder') startCreateFolder(target)
  else if (action === 'edit') openEdit(target)
  else triggerDeleteDataset(target)
}

/**
 * 手机端库节点操作：触屏没有右键，右键菜单里的「新建文件夹 / 编辑元数据 / 删除知识库」
 * 在手机上一律够不到。节点行末给一个 ⋯ 触发底部抽屉，动作与鉴权条件复用桌面那三个分支。
 */
const mobileDatasetMenu = ref<KnowledgeBase | null>(null)
const openMobileDatasetMenu = (dataset: KnowledgeBase) => { mobileDatasetMenu.value = dataset }
const closeMobileDatasetMenu = () => { mobileDatasetMenu.value = null }
const runMobileDatasetAction = (action: 'folder' | 'edit' | 'delete') => {
  const target = mobileDatasetMenu.value
  mobileDatasetMenu.value = null
  if (target) runDatasetMenu(action, target)
}
/**
 * 「引用与授权」也要先取目标再关抽屉：
 * 模板里写成 `close(); fn(mobileDatasetMenu)` 会在关掉之后读到 null。
 */
const openMobileDatasetReferences = () => {
  const target = mobileDatasetMenu.value
  mobileDatasetMenu.value = null
  if (target) openDatasetReferencesFor(target)
}

/** 手机端顶部「当前知识库」胶囊的文案 */
const mobileNavLabel = computed(() => {
  if (selectedDataset.value) {
    return selectedDataset.value.platform_name || selectedDataset.value.name
  }
  if (listScope.value === 'favorite') return '我的收藏'
  if (listScope.value === 'recent') return '最近访问'
  if (listScope.value === 'all') return '全部知识库'
  // listScope 为 null 时主区是「知识库概览」，别错写成「全部知识库」
  return '知识库概览'
})
const mobileNavSub = computed(() => {
  if (selectedDataset.value) {
    const count = docCountOf(selectedDataset.value)
    return count ? `${count} 篇文档` : '知识库详情'
  }
  // 概览态：手机端没有概览头那行「当前可见范围 N 个知识库 · M 篇文档」，
  // 这两个数字挪到工具条副行，省掉一整块头部的同时不丢信息。
  if (listScope.value === null) {
    return `${overviewStats.value.total} 个知识库 · ${overviewStats.value.totalDocs} 篇文档`
  }
  return `${filteredDatasets.value.length} 个知识库`
})

/** 上报一次访问：失败静默，不能因为「最近访问」把进库卡住 */
const recordDatasetVisit = (dataset?: KnowledgeBase | null) => {
  const dsId = dataset ? libraryRowId(dataset) : ''
  if (!dsId) return
  // 本地先置顶：不等接口回来，角标与「最近访问」当场就对
  recentIds.value = [dsId, ...recentIds.value.filter(id => id !== dsId)].slice(0, 20)
  void axios.post(`/api/portal/ragflow/datasets/${encodeURIComponent(dsId)}/visit`).catch(() => {})
}

const selectDatasetNode = (dataset: KnowledgeBase) => {
  selectedType.value = 'dataset'
  const dsId = dataset.ragflow_dataset_id || dataset.id || ''
  selectedId.value = dsId
  selectedDataset.value = dataset
  selectedDocument.value = null
  drawerOpen.value = false
  // 换库复位浏览状态：文件夹、搜索、状态筛选、页码都属于上一个库，
  // 不清掉会出现「在 A 库筛了失败状态，切到 B 库还是失败状态」
  resetDocBrowsing()
  toggleDatasetExpand(dataset, true)
  // 换库要清空上一批勾选：批量解析/删除以 bulkDocDatasetId 为准，
  // 把 A 库的 docId 发到 B 库会删错东西
  selectedDocIds.value = []
  bulkDocDatasetId.value = dsId
  recordDatasetVisit(dataset)
  if (dsId) {
    fetchDatasetPermissions(dsId)
  }
  // 手机端选中即收起导航抽屉：一屏一件事，选完直接看文档
  if (isPhone.value) navCollapsed.value = true
}

/**
 * 原图入口：只有「图片转 md」的文档才有。
 * 靠文档名的哈希尾巴（`名字-8位内容哈希.md`）认出这类文档，再去问后端原图还在不在，
 * 存在才渲染入口——不然点开是裂图。
 */
const sourceImage = ref<{ name: string; size: number; url: string } | null>(null)
const sourceImageOpen = ref(false)

const looksLikeImageDerivedDoc = (name?: string) => !!name && /-[0-9a-f]{8}\.md$/i.test(name)

const probeSourceImage = async (doc: KnowledgeDocument | null | undefined, dataset: KnowledgeBase | null | undefined) => {
  sourceImage.value = null
  sourceImageOpen.value = false
  const dsId = dataset?.ragflow_dataset_id || dataset?.id
  if (!doc?.name || !dsId || !looksLikeImageDerivedDoc(doc.name)) return
  try {
    const res = await ragflowApi.getImageSourceInfo(dsId, doc.name)
    const data = res.data?.data
    if (data?.exists && data.url && data.name) {
      sourceImage.value = { name: data.name, size: data.size ?? 0, url: data.url }
    }
  } catch {
    // 探测失败就当没有原图：这是旁路信息，不该在详情里报错
    sourceImage.value = null
  }
}

// 选中文档节点
const selectDocumentNode = (doc: KnowledgeDocument, dataset: KnowledgeBase) => {
  selectedType.value = 'document'
  selectedId.value = doc.id
  selectedDataset.value = dataset
  selectedDocument.value = doc
  // 详情走右侧抽屉：主区保持文档列表不动，关掉抽屉就回到原浏览位置
  drawerMode.value = 'doc'
  drawerOpen.value = true
  void probeSourceImage(doc, dataset)
  const dsId = dataset.ragflow_dataset_id || dataset.id || ''
  const status = getDocStatus(doc)
  if (dsId && (status === 'parsing' || parsingDocIds.value[doc.id])) {
    if (!parsingDocIds.value[doc.id]) {
      parsingDocIds.value = { ...parsingDocIds.value, [doc.id]: true }
    }
    checkAndStartDatasetPolling(dsId)
  }
}

// ==================== 业务归属部门：只读目录 + 左侧树部门分组 ====================
// 说明：owner_dept_id 只用于"按部门浏览/过滤"，不参与任何权限判定——
// 谁能看到、谁能修改知识库仍由后端的 get_knowledge_base_access 决定。

/** 部门 id → 节点（含停用部门：历史归属仍要能显示名称） */
const deptById = computed(() => {
  const map = new Map<number, DeptOptionNode>()
  const walk = (nodes: DeptOptionNode[]) => {
    for (const node of nodes) {
      map.set(node.id, node)
      if (node.children?.length) walk(node.children)
    }
  }
  walk(departmentOptions.value)
  return map
})

/** 先序索引：保证下拉与分组顺序与部门管理页（sort_order → id）一致 */
const deptOrderIndex = computed(() => {
  const index = new Map<number, number>()
  let cursor = 0
  const walk = (nodes: DeptOptionNode[]) => {
    for (const node of nodes) {
      index.set(node.id, cursor++)
      if (node.children?.length) walk(node.children)
    }
  }
  walk(departmentOptions.value)
  return index
})

const deptDepth = (id: number): number => {
  const path = deptById.value.get(id)?.path || ''
  return Math.max(path.split('/').filter(Boolean).length - 1, 0)
}

const deptName = (id?: number | null): string => {
  if (!id) return ''
  return deptById.value.get(Number(id))?.name || ''
}

/** 归属部门的展示文本：部门名优先（部门改名后自动跟随），历史自由文本兜底 */
const datasetOwnerLabel = (dataset: KnowledgeBase): string => {
  return deptName(dataset.owner_dept_id) || dataset.owner || ''
}

/** 部门名称链（根 → 自身）。物化 path 存的是部门 id，转成名字才能给人看 */
const deptNamePath = (id: number): string[] => {
  const path = deptById.value.get(id)?.path || ''
  return path
    .split('/')
    .filter(Boolean)
    .map((seg) => deptById.value.get(Number(seg))?.name || '')
    .filter(Boolean)
}

/** 选项 label 用全角空格表示层级缩进，回填到按钮上时要剥掉，否则文字会整体右移 */
const stripDeptIndent = (label: string) => label.replace(/^[　\s]+/, '').trim()

/** 原生 select 无法渲染树，用全角空格表达层级 */
const deptSelectOptions = computed(() => {
  const rows = [...deptById.value.values()]
    .sort((a, b) => (deptOrderIndex.value.get(a.id) ?? 0) - (deptOrderIndex.value.get(b.id) ?? 0))
    .map((node) => ({
      id: node.id,
      label: `${'　'.repeat(deptDepth(node.id))}${node.name}${node.status === 0 ? '（已停用）' : ''}`,
      path: deptNamePath(node.id),
    }))
  return rows
})

/** 部门下拉的展开态；与可见范围/解析算法共用「点空白处收起」的处理 */
const deptMenuOpen = ref(false)

/** 部门下拉的关键词；与开合态一起在弹窗打开、点空白处时重置 */
const deptSearchKeyword = ref('')

const deptSearching = computed(() => deptSearchKeyword.value.trim().length > 0)

/**
 * 下拉选项：0 号是「未关联部门」，其后是带层级缩进的部门树。
 * 部门多时靠缩进逐层找太慢，支持按名称搜索——匹配时忽略缩进，
 * 命中项在名称后补父级路径，层级信息不丢。
 */
const deptMenuOptions = computed(() => {
  const all = [{ id: 0, label: '未关联部门', path: ['未关联部门'] }, ...deptSelectOptions.value]
  const kw = deptSearchKeyword.value.trim().toLowerCase()
  if (!kw) return all
  return all.filter((option) => stripDeptIndent(option.label).toLowerCase().includes(kw))
})

const onDeptSearchInput = (event: Event) => {
  // 过滤后条目变少，原来的滚动位置可能落在空白处，看起来像「搜不到」
  const panel = (event.target as HTMLElement | null)
    ?.closest('[data-dept-select]')
    ?.querySelector('[data-dept-menu]')
  panel?.scrollTo({ top: 0 })
}

/** 每次打开都重置关键词：否则上次搜过的词还在，列表看起来像「部门没了」 */
const toggleDeptMenu = () => {
  deptMenuOpen.value = !deptMenuOpen.value
  if (deptMenuOpen.value) deptSearchKeyword.value = ''
}

/** 当前选中的部门名；0 / 已删除部门都回落到「未关联部门」 */
const selectedDeptLabel = computed(() => {
  const id = Number(form.value.ownerDeptId || 0)
  if (!id) return '未关联部门'
  const hit = deptSelectOptions.value.find((option) => option.id === id)
  return hit ? stripDeptIndent(hit.label) : '未关联部门'
})

/**
 * 下拉下方的说明行（双行结构的第二行）。
 * 右侧「解析算法」也是两行，高度对齐靠这行撑起来；文案按当前可见范围给出。
 */
const deptHintText = computed(() => {
  if (form.value.visibility !== 'team') {
    // 已选的部门不会被清空，切回 TEAM 级即生效——这一点必须说明，否则用户以为白选了
    return form.value.ownerDeptId
      ? '仅「TEAM 级」需要归属部门；已选值会保留'
      : '仅「TEAM 级」需要归属部门'
  }
  if (!form.value.ownerDeptId) {
    if (form.value.ownerText) return `历史归属：${form.value.ownerText}`
    return '未选部门会退化为授权可见'
  }
  return '含下级部门，成员自动只读'
})

/** 未选部门的告警色：切回 TEAM 级却忘了选，是要提醒的 */
const deptHintClass = computed(() =>
  form.value.visibility === 'team' && !form.value.ownerDeptId && !form.value.ownerText
    ? 'text-amber-600'
    : 'text-gray-400'
)

/** 搜索命中的部门及其所有下级部门（按部门名匹配，含下级是刻意的） */
const searchMatchedDeptIds = computed(() => {
  const query = searchQuery.value.trim().toLowerCase()
  const ids = new Set<number>()
  if (!query) return ids
  const matchedRoots = [...deptById.value.values()].filter((node) =>
    node.name.toLowerCase().includes(query)
  )
  if (!matchedRoots.length) return ids
  for (const node of deptById.value.values()) {
    // path 末尾带 `/`，因此 `/1/7/` 不会误匹配 `/1/70/`
    if (matchedRoots.some((root) => node.path && node.path.startsWith(root.path))) {
      ids.add(node.id)
    }
  }
  return ids
})

// 计算过滤后的知识库树
const isSearchEmpty = computed(
  () => searchQuery.value.trim().length > 0 && filteredDatasets.value.length === 0
)

/** 当前 tab 下的库（可见范围维度）：与搜索正交，先按 tab 圈定范围再搜 */
const visibilityScopeDatasets = computed(() =>
  datasets.value.filter(dataset => visibilityOf(dataset) === activeVisibility.value)
)

/**
 * 我的知识库配额：后端在 quota 接口里回 owned_datasets 才拿得到上限，
 * 拿不到就退回当前可见库数，不编造一个上限值。
 */
const ownedDatasetUsage = computed<number | null>(() => ownedQuota.value?.used ?? null)
const ownedDatasetLimit = computed<number | null>(() => ownedQuota.value?.limit || null)
const ownedDatasetRatio = computed(() => {
  const limit = ownedDatasetLimit.value
  const used = ownedDatasetUsage.value
  if (!limit || used === null) return 0
  return Math.min(1, Math.round((used / limit) * 100) / 100)
})
const quotaBarTone = computed(() => {
  if (ownedDatasetRatio.value >= 0.9) return 'bg-red-500'
  if (ownedDatasetRatio.value >= 0.7) return 'bg-amber-500'
  return 'bg-primary'
})

/** 每个范围下的库数量（全量口径，搜索时角标不跟着跳） */
const visibilityTabCount = (scope: VisibilityScope): number =>
  datasets.value.filter(dataset => visibilityOf(dataset) === scope).length

/** 文档数口径：RAGFlow 直出 doc_count，本地元数据兜底 document_count */
const docCountOf = (dataset: KnowledgeBase) =>
  Number(dataset.doc_count ?? dataset.document_count ?? 0) || 0
const agentRefCountOf = (dataset: KnowledgeBase) => Number(dataset.agent_ref_count) || 0

/**
 * 概览态的数据。
 *
 * 刻意按**全部可见范围**聚合，不跟 activeVisibility 走：切 tab 只是换左栏列表，
 * 右侧数字若跟着跳，用户会以为总量变了；三档构成交给「可见范围分布」解释。
 *
 * 有意留白的地方：
 * - 不做「解析中 / 失败文档数」——那要逐库拉文档列表（N 次请求），概览不该为一个
 *   数字打出去一趟；
 * - 不显示「上次同步时间」——后端没有这个字段，宁可不写也不编。
 */
const overviewStats = computed(() => {
  const all = datasets.value
  const totalDocs = all.reduce((sum, d) => sum + docCountOf(d), 0)
  const totalChunks = all.reduce((sum, d) => sum + (Number(d.chunk_count) || 0), 0)
  const totalRefs = all.reduce((sum, d) => sum + agentRefCountOf(d), 0)

  const counts: Record<VisibilityScope, number> = { public: 0, team: 0, private: 0 }
  all.forEach((d) => { counts[visibilityOf(d)] += 1 })

  const updateAt = (d: KnowledgeBase) => new Date(d.update_time || d.updated_at || 0).getTime()
  const recent = all.slice().sort((a, b) => updateAt(b) - updateAt(a)).slice(0, 5)
  // 单独取一次：noUncheckedIndexedAccess 下 recent[0] 是可能 undefined 的
  const latestDataset = recent[0]

  const myName = String(userInfo.value?.user_name || '')

  return {
    total: all.length,
    totalDocs,
    totalChunks,
    totalRefs,
    counts,
    referencedCount: all.filter((d) => agentRefCountOf(d) > 0).length,
    mineCount: myName ? all.filter((d) => String(d.owner_user_name || '') === myName).length : 0,
    hasMine: Boolean(myName),
    missing: all.filter((d) => d.is_missing_in_ragflow),
    empty: all.filter((d) => docCountOf(d) === 0),
    unreferenced: all.filter((d) => agentRefCountOf(d) === 0),
    recent,
    avgDocs: all.length ? Math.round(totalDocs / all.length) : 0,
    avgChunks: totalDocs ? Math.round((totalChunks / totalDocs) * 10) / 10 : 0,
    latestText: latestDataset
      ? formatDate(latestDataset.update_time || latestDataset.updated_at || '')
      : '暂无',
  }
})

/** 概览里各类角标百分比（分母为 0 时返回 0，避免 NaN 宽度） */
const overviewPercent = (n: number) =>
  overviewStats.value.total ? Math.round((n / overviewStats.value.total) * 100) : 0

/** 「可见范围分布」三条：直接复用 tab 的定义，免得中文标签/图标出现第二份 */
const overviewVisibilityRows = computed(() =>
  VISIBILITY_TABS.map((tab) => ({
    key: tab.key,
    label: tab.label,
    hint: tab.hint,
    count: overviewStats.value.counts[tab.key],
    percent: overviewPercent(overviewStats.value.counts[tab.key]),
    iconPath: visibilityOptionOf(tab.key).iconPath,
    iconClass: visibilityOptionOf(tab.key).iconClass,
    barClass:
      tab.key === 'public' ? 'bg-primary' : tab.key === 'team' ? 'bg-primary' : 'bg-amber-500',
  }))
)

/** 「需要关注」总条数：三类互不排斥，同一个库可能既空又没被引用 */
const overviewTodoCount = computed(
  () =>
    overviewStats.value.missing.length +
    overviewStats.value.empty.length +
    overviewStats.value.unreferenced.length
)

/** 从概览跳到详情：概览是全局聚合，目标库不一定在当前 tab 内，先对齐 tab 再选中 */
const openDatasetFromOverview = (dataset: KnowledgeBase) => {
  activeVisibility.value = visibilityOf(dataset)
  selectDatasetNode(dataset)
}

/** 点「需要关注」的某一条：跳到该类里排在最前的库（空列表就什么也不做） */
const openFirstOf = (list: KnowledgeBase[]) => {
  const first = list[0]
  if (first) openDatasetFromOverview(first)
}

/**
 * 手机端只留一条「需要关注」摘要，桌面端仍是完整的三条卡片。
 *
 * 为什么把优先级写死成 失联 > 空库 > 未被引用：手机上只显示一行，
 * 挑错的那类等于没提示——失联会让检索静默落空，最该先修。
 */
const overviewTodoSummary = computed(() => {
  const { missing, empty, unreferenced } = overviewStats.value
  if (missing.length) {
    return { text: `${missing.length} 个知识库在 RAGFlow 侧已失效`, list: missing, danger: true }
  }
  if (empty.length) {
    return { text: `${empty.length} 个知识库还没有文档`, list: empty, danger: false }
  }
  if (unreferenced.length) {
    return { text: `${unreferenced.length} 个知识库未被任何智能体引用`, list: unreferenced, danger: false }
  }
  return null
})

/** 空态文案随 tab 变化：三档的「为什么这里是空的」并不相同 */
const emptyVisibilityText = computed(() => {
  if (activeVisibility.value === 'team') return '还没有可访问的部门知识库'
  if (activeVisibility.value === 'private') return '你还没有个人私有知识库'
  return '还没有可访问的公共知识库'
})

/**
 * 「这个库里有名字命中的文档」的探测结果，键是 dataset id。
 * 搜索文档名走它，不再把每个库的文档列表整包拉下来比对。
 */
const docNameHits = ref<Record<string, boolean>>({})

const filteredDatasets = computed(() => {
  const query = searchQuery.value.trim().toLowerCase()
  if (!query) return visibilityScopeDatasets.value

  const deptHit = searchMatchedDeptIds.value

  return visibilityScopeDatasets.value.filter(ds => {
    // 部门名命中（含下级部门）时，该部门下的库整体命中
    if (ds.owner_dept_id && deptHit.has(ds.owner_dept_id)) return true

    const nameMatch = (ds.platform_name || ds.name || '').toLowerCase().includes(query)
    const descMatch = (ds.platform_description || ds.description || '').toLowerCase().includes(query)
    // owner 文本可能是历史自由文本（未关联部门），仍允许被搜到
    const ownerMatch = (ds.owner || '').toLowerCase().includes(query)
    const tagsMatch = (ds.tags || []).some(t => t.toLowerCase().includes(query))

    const dsId = String(ds.ragflow_dataset_id || ds.id || '')
    // 支持按知识库 ID 搜索：详情页展示的就是这个 ID，复制后粘回搜索框要能定位到库。
    // 用 includes 而不是精确比较，方便只粘前缀（排障时拿到的往往是被截断的 ID）。
    const idMatch = !!dsId && dsId.toLowerCase().includes(query)

    // 文档名命中由后端探测（见 ensureDocumentsForSearch）：本地只有当前页，
    // 拿它来搜等于只搜「已经翻到的那一页」。
    const docMatch = docNameHits.value[dsId] === true

    return nameMatch || descMatch || ownerMatch || tagsMatch || idMatch || docMatch
  })
})

/**
 * 搜索文档名时按需探测命中。
 *
 * 原来的做法是把每个库的文档列表整包拉下来再比对（并发 4）：库一多就是几百次
 * RAGFlow 请求，而且每次都拉上千条。现在只问「这个库里有没有名字匹配的文档」，
 * 请求降到 page_size=1 —— 传输量与耗时都小了几个数量级。
 *
 * 并发上限 4 避免打爆引擎；300ms 防抖避免连续输入触发请求风暴。
 */
const SEARCH_DOC_CONCURRENCY = 4
const SEARCH_DOC_DEBOUNCE_MS = 300
const searchDocLoading = ref(false)
let searchDocTimer: ReturnType<typeof setTimeout> | null = null

const probeDocNameMatch = async (dsId: string, keyword: string): Promise<boolean> => {
  try {
    const response = await axios.get(`/api/portal/ragflow/datasets/${dsId}/documents`, {
      params: { page: 1, page_size: 1, name: keyword },
    })
    return Number(response.data?.total) > 0
  } catch {
    // 探测失败按「没命中」处理：搜索只是辅助，不能因为某个库抖动就整页报错
    return false
  }
}

const ensureDocumentsForSearch = async () => {
  const keyword = searchQuery.value.trim()
  if (!keyword) return
  const targets = visibilityScopeDatasets.value
    .filter((dataset) => !dataset.is_missing_in_ragflow)
    .map((dataset) => dataset.ragflow_dataset_id || dataset.id)
    .filter((id): id is string => Boolean(id))
  if (!targets.length) return
  searchDocLoading.value = true
  const next: Record<string, boolean> = {}
  try {
    for (let i = 0; i < targets.length; i += SEARCH_DOC_CONCURRENCY) {
      const chunk = targets.slice(i, i + SEARCH_DOC_CONCURRENCY)
      const results = await Promise.all(chunk.map((id) => probeDocNameMatch(id, keyword)))
      chunk.forEach((id, idx) => { next[id] = results[idx] === true })
      // 用户已经改了关键词：这批结果作废，别把旧命中写回去
      if (searchQuery.value.trim() !== keyword) return
    }
    docNameHits.value = next
  } finally {
    searchDocLoading.value = false
  }
}

watch(searchQuery, (value) => {
  if (searchDocTimer) clearTimeout(searchDocTimer)
  const query = value.trim().toLowerCase()
  if (!query) {
    docNameHits.value = {}
    searchDocLoading.value = false
    return
  }
  // 只在「搜到的是 ID」这件事上短路文档预加载：粘贴 32 位 Dataset ID 时用户显然在找库，
  // 没必要为此把所有库的文档列表都拉一遍（库一多就是一串串行 RAGFlow 请求）。
  // 加 8 位长度阈值，避免 "test" 这类短词恰好是某个 ID 的子串就把文档搜索整段跳过。
  if (
    query.length >= 8 &&
    visibilityScopeDatasets.value.some((ds) =>
      String(ds.ragflow_dataset_id || ds.id || '').toLowerCase().includes(query)
    )
  ) {
    return
  }
  docNameHits.value = {}
  searchDocTimer = setTimeout(() => {
    void ensureDocumentsForSearch()
  }, SEARCH_DOC_DEBOUNCE_MS)
})

/**
 * 左侧树的一级节点。
 *
 * 一律按业务归属部门分组：可见范围只决定「显示哪些库」，不改变树的形状——
 * 切范围时树突然拍平，用户会以为换了一套结构。
 * 只渲染「子树内有知识库」的部门，但父部门即使自身没有库也会出现以保留层级；
 * `totalCount` 是含下级部门的库数，用于徽标；`owner_dept_id` 为空统一归入「未关联部门」。
 */
const deptDatasetGroups = computed<DeptDatasetGroup[]>(() => {
  const direct = new Map<number, KnowledgeBase[]>()
  const unassigned: KnowledgeBase[] = []
  for (const dataset of filteredDatasets.value) {
    const deptId = dataset.owner_dept_id
    if (deptId && deptById.value.has(deptId)) {
      const list = direct.get(deptId)
      if (list) list.push(dataset)
      else direct.set(deptId, [dataset])
    } else {
      unassigned.push(dataset)
    }
  }

  if (!direct.size && !unassigned.length) return []

  // 有库的部门 + 其祖先链（父部门可能自身无库，仍需作为层级展示）
  const needed = new Set<number>()
  for (const deptId of direct.keys()) {
    let cursor: DeptOptionNode | undefined = deptById.value.get(deptId)
    while (cursor) {
      needed.add(cursor.id)
      cursor = cursor.parent_id ? deptById.value.get(cursor.parent_id) : undefined
    }
  }

  const totalInSubtree = (node: DeptOptionNode): number => {
    let total = direct.get(node.id)?.length || 0
    for (const [deptId, list] of direct) {
      if (deptId === node.id) continue
      const child = deptById.value.get(deptId)
      if (child && node.path && child.path.startsWith(node.path)) total += list.length
    }
    return total
  }

  const groups: DeptDatasetGroup[] = []
  const emitted = new Set<number>()
  const walk = (node: DeptOptionNode, ancestors: number[], level: number) => {
    if (!needed.has(node.id)) return
    const children = (node.children || []).filter(child => needed.has(child.id))
    groups.push({
      key: `dept:${node.id}`,
      deptId: node.id,
      label: node.name,
      path: node.path,
      level,
      ancestors,
      datasets: direct.get(node.id) || [],
      totalCount: totalInSubtree(node),
      hasChildren: children.length > 0,
      isUnassigned: false,
    })
    emitted.add(node.id)
    for (const child of children) walk(child, [...ancestors, node.id], level + 1)
  }
  for (const root of departmentOptions.value) walk(root, [], 0)

  // 兜底：owner_dept_id 指向部门树里已不存在的部门时，不能把库藏起来
  const orphanIds = [...direct.keys()].filter(id => !emitted.has(id))
  for (const orphanId of orphanIds) unassigned.push(...(direct.get(orphanId) || []))

  if (unassigned.length) {
    groups.push({
      key: 'unassigned',
      deptId: null,
      label: '未关联部门',
      path: '',
      level: 0,
      ancestors: [],
      datasets: unassigned,
      totalCount: unassigned.length,
      hasChildren: false,
      isUnassigned: true,
    })
  }

  return groups
})

/**
 * 部门树的缩进量。
 *
 * 分组头和**它下面的知识库节点**必须用同一个函数：原来只给头加了
 * `level * 10`，库节点所在的容器写死 `ml-1.5`（6px）——于是第三层部门
 * （A1子部门，头缩进 20px）下面的库只缩进 16px，比自己的父部门还靠左，
 * 看上去既没缩进、又像退回到了上一级。
 *
 * `extra` 给子节点容器用：容器还要画那条竖直引导线（`border-l` + `pl-2.5`），
 * 起点要落在头文字的左边一点，所以比头的缩进再让 6px。
 */
function deptIndent(level: number, extra = 0): string {
  return `${level * 10 + extra}px`
}

const isDeptGroupCollapsed = (group: DeptDatasetGroup): boolean =>
  !!collapsedDeptGroups.value[group.key]

/**
 * 树里每个部门分组默认先渲染 6 个，点「再显示」每次加 10 个。
 *
 * 树不做页码：页码 + 部门层级 + 折叠态三者叠加，用户根本记不住自己在第几页。
 * 增量渲染只解决「DOM 太多」，排序与分组仍是一次算好的完整结果。
 */
const TREE_GROUP_PAGE = 6
const TREE_GROUP_STEP = 10
const treeGroupShown = ref<Record<string, number>>({})

const visibleGroupDatasets = (group: DeptDatasetGroup): KnowledgeBase[] => {
  // 搜索时不再截断：命中结果已经是用户主动缩小的集合，再藏起来只会像「搜不到」
  if (searchQuery.value.trim()) return group.datasets
  const limit = treeGroupShown.value[group.key] ?? TREE_GROUP_PAGE
  return group.datasets.slice(0, limit)
}

const treeGroupRemaining = (group: DeptDatasetGroup): number => {
  if (searchQuery.value.trim()) return 0
  return Math.max(0, group.datasets.length - visibleGroupDatasets(group).length)
}

const expandTreeGroup = (group: DeptDatasetGroup) => {
  const current = treeGroupShown.value[group.key] ?? TREE_GROUP_PAGE
  treeGroupShown.value = { ...treeGroupShown.value, [group.key]: current + TREE_GROUP_STEP }
}

const toggleDeptGroup = (group: DeptDatasetGroup) => {
  collapsedDeptGroups.value = {
    ...collapsedDeptGroups.value,
    [group.key]: !collapsedDeptGroups.value[group.key],
  }
}

/** 祖先部门折叠时，子部门分组整体隐藏；搜索态强制展开，避免命中结果被折叠藏起来 */
const isDeptGroupHidden = (group: DeptDatasetGroup): boolean => {
  if (searchQuery.value.trim()) return false
  return group.ancestors.some(ancestorId => !!collapsedDeptGroups.value[`dept:${ancestorId}`])
}

/** 分组内容是否展开：搜索时一律展开，平铺模式没有分组头可点，恒展开 */
const isDeptGroupOpen = (group: DeptDatasetGroup): boolean => {
  if (group.isFlat) return true
  if (searchQuery.value.trim()) return true
  return !isDeptGroupHidden(group) && !isDeptGroupCollapsed(group)
}


const syncFromRagFlow = async () => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能同步', 'warning')
    return
  }
  syncing.value = true
  errorMessage.value = ''
  try {
    const response = await axios.post('/api/portal/ragflow/datasets/sync')
    const result = response.data?.data || {}
    showToast(
      `同步完成：新增 ${result.created || 0} 个，更新 ${result.updated || 0} 个，跳过 ${result.skipped || 0} 个`,
      'success'
    )
    // 同步的语义就是「我要最新」，绕过 60s 列表缓存
    await fetchDatasets(true)
  } catch (err) {
    errorMessage.value = extractError(err)
    // 用户可能已关闭过横幅，失败时必须重新展开，否则只剩 3 秒 toast
    showErrorBanner.value = true
    showToast('从 RAGFlow 同步失败', 'error')
  } finally {
    syncing.value = false
  }
}

const fetchRagFlowConfig = async () => {
  try {
    const response = await axios.get('/api/portal/ragflow/config')
    ragflowConfig.value = response.data?.data || null
  } catch {
    ragflowConfig.value = null
  }
}

const createDataset = async () => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能创建知识库', 'warning')
    return
  }
  if (!form.value.name.trim()) {
    showToast('请输入知识库名称', 'warning')
    return
  }
  if (creatingDataset.value) return
  creatingDataset.value = true
  try {
    const res = await axios.post('/api/portal/ragflow/datasets', {
      name: form.value.name.trim(),
      description: form.value.description,
      chunk_method: form.value.chunk_method,
      // 业务归属部门：只影响左侧树分组，不参与权限
      owner_dept_id: form.value.ownerDeptId || null,
      visibility: form.value.visibility,
      tags: form.value.tags,
      notes: form.value.notes
    })
    showToast('知识库创建成功', 'success')
    showCreateModal.value = false
    await fetchDatasets()
    
    // 自动选中并展开新建的知识库
    const newId = res.data?.data?.id
    if (newId) {
      const found = datasets.value.find(d => (d.ragflow_dataset_id || d.id) === newId)
      if (found) {
        // 新库按所选可见范围落在对应 tab，否则刚建完在左栏里"消失"
        activeVisibility.value = visibilityOf(found)
        selectDatasetNode(found)
      }
    }
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    creatingDataset.value = false
  }
}

const updateMetadata = async () => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能保存元数据', 'warning')
    return
  }
  if (!selectedDatasetId.value) return
  // 名称是必填展示字段，此前允许清空后保存
  if (!form.value.name.trim()) {
    showToast('请输入知识库名称', 'warning')
    return
  }
  if (savingMetadata.value) return
  savingMetadata.value = true
  try {
    // 只提交 custom_questions 这一个键。extra_config 里还躺着 folder_structure，
    // 而这里手里只有打开弹窗时的快照 —— 整份回写会把别人（或自己另一个标签页）
    // 刚做的目录调整一起回滚，就是典型的 lost update。
    const customQuestionsPayload = customQuestions.value
      .filter(q => q.label.trim() && q.query.trim())

    const payload: Record<string, unknown> = {
      name: form.value.name,
      description: form.value.description,
      // 0 表示清空部门归属；后端据 owner_dept_id 回填 owner 文本快照
      owner_dept_id: form.value.ownerDeptId || 0,
      visibility: form.value.visibility,
      tags: form.value.tags,
      notes: form.value.notes,
      custom_questions: customQuestionsPayload
    }
    // 未关联部门时，历史自由文本由前端决定保留还是清除；选了部门则由后端按部门名回填
    if (!form.value.ownerDeptId) {
      payload.owner = form.value.ownerText
    }

    await axios.put(`/api/portal/ragflow/datasets/${selectedDatasetId.value}/metadata`, payload)
    showToast('知识库元数据已更新', 'success')
    showEditModal.value = false
    await fetchDatasets()
    // 可见范围改到别的档后，库会落到另一个 tab；不跟随切换会让它看起来"消失了"
    const saved = datasets.value.find(
      d => (d.ragflow_dataset_id || d.id) === selectedDatasetId.value
    )
    if (saved) {
      activeVisibility.value = visibilityOf(saved)
      selectedDataset.value = saved
    }
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    savingMetadata.value = false
  }
}

// ==================== 虚拟文件夹层级管理开始 ====================
const activeFileMoveMenuDocId = ref<string | null>(null)

// 打开新建文件夹输入框：文件夹入口只在工作区，这里负责选中库并切到文档页
const startCreateFolder = (dataset: KnowledgeBase) => {
  selectDatasetNode(dataset)
  void nextTick(() => workspaceRef.value?.startCreateAtRoot())
}

const removeFolder = async (dataset: KnowledgeBase, folderName: string) => {
  pendingFolderRemoval.value = { dataset, folderName }
}

const removingFolder = ref(false)
const confirmRemoveFolder = async () => {
  const pending = pendingFolderRemoval.value
  if (!pending || removingFolder.value) return
  removingFolder.value = true
  const { dataset, folderName } = pending
  const structure = {
    ...(dataset.local_metadata?.extra_config?.folder_structure || {}),
  }

  // 多级目录：删「制度文件」时子路径「制度文件/2025 年度」也要一起删，
  // 否则解析时会按残留的 key 把父节点又补回来，看起来像没删掉
  const prefix = `${folderName}/`
  for (const key of Object.keys(structure)) {
    if (key === folderName || key.startsWith(prefix)) delete structure[key]
  }

  try {
    await saveFolderStructure(dataset, structure)
    showToast('文件夹已删除', 'success')
  } catch (err) {
    showToast('删除文件夹失败: ' + extractError(err), 'error')
  } finally {
    removingFolder.value = false
    pendingFolderRemoval.value = null
  }
}

// 移动文档至文件夹
const moveDocumentToFolder = async (dataset: KnowledgeBase, docId: string, targetFolderName: string | null) => {
  const structure: Record<string, string[]> = {
    ...(dataset.local_metadata?.extra_config?.folder_structure || {}),
  }

  // 1. 从之前所在的文件夹中移除 docId
  for (const fName in structure) {
    if (Array.isArray(structure[fName])) {
      structure[fName] = structure[fName].filter((id: string) => id !== docId)
    }
  }

  // 2. 如果指定了目标文件夹，加入进去
  if (targetFolderName) {
    if (!Array.isArray(structure[targetFolderName])) {
      structure[targetFolderName] = []
    }
    if (!structure[targetFolderName].includes(docId)) {
      structure[targetFolderName].push(docId)
    }
  }

  try {
    await saveFolderStructure(dataset, structure)
    showToast('移动文档成功', 'success')
    activeFileMoveMenuDocId.value = null
  } catch (err) {
    showToast('移动文档失败: ' + extractError(err), 'error')
  }
}

// 内部方法：只保存虚拟文件夹映射
// 这里刻意不再走整份 PUT /metadata：移动一个文档会把前端缓存的 name/visibility
// 一起回写，并发操作就是 lost update（最坏情况是把公开库改成私有）。
const saveFolderStructure = async (
  dataset: KnowledgeBase,
  structure: Record<string, string[]>,
) => {
  const datasetId = dataset.ragflow_dataset_id || dataset.id
  const res = await axios.put(
    `/api/portal/ragflow/datasets/${datasetId}/folder-structure`,
    { folder_structure: structure },
  )
  const saved = res.data?.data?.extra_config?.folder_structure || {}
  if (!dataset.local_metadata) dataset.local_metadata = {}
  dataset.local_metadata.extra_config = {
    ...(dataset.local_metadata.extra_config || {}),
    folder_structure: saved,
  }
  // 当前视图可能正按文件夹过滤：结构一变，计数与命中集合都变了，必须重取当前页
  if (datasetId === workspaceDatasetId.value) refreshWorkspaceDocs()
}

/** 文档被删除后清理目录里的悬空引用，避免树里出现点不开的条目。 */
const removeDocumentFromFolders = async (dataset: KnowledgeBase, docId: string) => {
  const structure = dataset.local_metadata?.extra_config?.folder_structure
  if (!structure) return
  const next: Record<string, string[]> = {}
  let changed = false
  for (const [folder, ids] of Object.entries(structure)) {
    const filtered = (ids || []).filter((id) => id !== docId)
    if (filtered.length !== (ids || []).length) changed = true
    next[folder] = filtered
  }
  if (!changed) return
  try {
    await saveFolderStructure(dataset, next)
  } catch (err) {
    // 清理失败不影响文档删除本身，但要让用户知道目录里可能有残留
    showToast('文档已删除，但目录引用清理失败：' + extractError(err), 'warning')
  }
}
// ==================== 虚拟文件夹层级管理结束 ====================

const triggerDeleteDataset = (dataset: KnowledgeBase) => {
  deletingDataset.value = dataset
  const dsId = dataset.ragflow_dataset_id || dataset.id
  if (dsId) {
    // 异步静默拉取该知识库的最新授权记录，以便在确认弹窗中即时呈现正确的同步警告
    fetchDatasetPermissions(dsId)
    // 引用关系同理：删除前必须让用户看见「会打挂哪些智能体」
    void loadDeleteAgentRefs(dataset)
  }
}

/** 删除确认弹窗里的智能体引用影响面。 */
const deleteAgentRefs = ref<{ id: string; name: string; display_name: string; is_enabled: boolean }[]>([])
const deleteAgentRefsUnknown = ref(false)

const loadDeleteAgentRefs = async (dataset: KnowledgeBase) => {
  const dsId = dataset.ragflow_dataset_id || dataset.id
  deleteAgentRefs.value = []
  deleteAgentRefsUnknown.value = false
  if (!dsId) return
  try {
    const res = await axios.get(`/api/portal/ragflow/datasets/${dsId}/agents`)
    deleteAgentRefs.value = res.data?.data?.items || []
  } catch {
    // 读不到影响面不阻断删除，但弹窗要说清「引用关系未知」，
    // 否则「没有警告」会被误解成「没有智能体在用」。
    deleteAgentRefsUnknown.value = true
  }
}

const deleteDatasetMessage = computed(() => {
  if (!deletingDataset.value) return ''
  const name = deletingDataset.value.platform_name || deletingDataset.value.name
  
  // 检查当前拉取出来的 datasetPermissions 中是否有授权角色或用户
  const hasPerms = datasetPermissions.value.users?.length > 0 || datasetPermissions.value.roles?.length > 0
  // 权限没读到时不能当作「没有授权」，否则会静默丢掉这条风险警告
  const permsUnknown = permissionsError.value
  const permWarning = permsUnknown
    ? '（[WARN] 授权信息读取失败，无法确认该知识库是否存在授权关系）'
    : '（[WARN] 该知识库当前已授权的角色/用户访问权限关系也将被同步清除）'

  const assetRefs = deleteAgentRefs.value
  const refWarning = assetRefs.length
    ? `（[WARN] 该库正被 ${assetRefs.length} 个智能体引用：${assetRefs
        .map((agent) => agent.display_name)
        .slice(0, 3)
        .join('、')}${assetRefs.length > 3 ? ' 等' : ''}；删除后这些智能体将检索不到本库内容）`
    : deleteAgentRefsUnknown.value
      ? '（[WARN] 引用关系读取失败，无法确认是否仍有智能体在使用本库）'
      : ''
  
  if (deletingDataset.value.is_missing_in_ragflow) {
    let baseMsg = '检测到该知识库已在 RAGFlow 端不存在或已被物理删除，确定清理平台本地残留的相关配置和元数据信息吗？'
    if (hasPerms || permsUnknown) {
      baseMsg += permWarning
    }
    return baseMsg + refWarning
  } else {
    let baseMsg = `确定真实删除知识库「${name}」吗？RAGFlow 侧相应集群数据也将同步卸载，此操作不可逆。`
    if (permsUnknown) {
      baseMsg += permWarning
    } else if (hasPerms) {
      baseMsg += '（[WARN] 注意：该知识库当前已授权给角色/用户，删除后系统关联的全部授权记录将被同步擦除清理）'
    }
    return baseMsg + refWarning
  }
})

const confirmDeleteDataset = async () => {
  // 如果当前删除的是在 RAGFlow 中已失效的配置，允许跳过引擎连接校验直接清理
  if (!isEngineReady.value && !deletingDataset.value?.is_missing_in_ragflow) {
    showToast('知识库引擎未连接，暂不能删除知识库', 'warning')
    return
  }
  if (!deletingDataset.value) return
  deleting.value = true
  try {
    const id = deletingDataset.value.ragflow_dataset_id || deletingDataset.value.id
    const isMissing = deletingDataset.value.is_missing_in_ragflow
    await axios.delete('/api/portal/ragflow/datasets', { data: { ids: [id] } })
    showToast(isMissing ? '本地失效配置已清理' : '知识库已删除', 'success')
    
    const deletedId = id
    deletingDataset.value = null
    
    // 如果删除的是当前选中的知识库，切换选中状态
    if (selectedId.value === deletedId) {
      selectedType.value = null
      selectedId.value = ''
      selectedDataset.value = null
      selectedDocument.value = null
    }
    
    await fetchDatasets()
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    deleting.value = false
  }
}

// 与后端 KNOWLEDGE_UPLOAD_MAX_BYTES / ALLOWED_EXTENSIONS 保持一致；
// 前端先拦一道，用户不用等整个文件传上去才看到 413。
const KNOWLEDGE_UPLOAD_MAX_MB = 256
// 不含图片：RAGFlow 的图片解析要视觉模型，当前部署没打通，传上去只会停在「解析失败」。
// 需要图片里的内容，先转成 PDF 再传。
const KNOWLEDGE_UPLOAD_EXTENSIONS = [
  'pdf', 'doc', 'docx', 'txt', 'md', 'csv', 'xls', 'xlsx',
  'ppt', 'pptx', 'html', 'htm', 'epub',
]

/** 选择文件和拖拽走同一套校验：拖进来的也必须拦，否则到服务端才 415 */
const filterKnowledgeUploadFiles = (files: File[]) => {
  const rejected: string[] = []
  const accepted = files.filter((f) => {
    const ext = f.name.split('.').pop()?.toLowerCase() || ''
    if (!KNOWLEDGE_UPLOAD_EXTENSIONS.includes(ext)) {
      rejected.push(`${f.name}（类型不支持）`)
      return false
    }
    if (f.size > KNOWLEDGE_UPLOAD_MAX_MB * 1024 * 1024) {
      rejected.push(`${f.name}（超过 ${KNOWLEDGE_UPLOAD_MAX_MB}MB）`)
      return false
    }
    return true
  })
  if (rejected.length) {
    showToast(
      `已跳过 ${rejected.length} 个文件：${rejected.slice(0, 3).join('、')}${rejected.length > 3 ? ' 等' : ''}`,
      'warning',
    )
  }
  return accepted
}

const onFileChange = (event: Event) => {
  const input = event.target as HTMLInputElement
  if (!input.files) return
  const accepted = filterKnowledgeUploadFiles(Array.from(input.files))
  const newFiles = accepted.filter(
    (f) => !uploadFiles.value.some((existing) => existing.name === f.name && existing.size === f.size),
  )
  uploadFiles.value = [...uploadFiles.value, ...newFiles]
  // 允许用户重复选择同一个被拒文件（清空后二次选择仍能触发 change）
  input.value = ''
}

const uploadConflicts = ref<{ file: File; oldDocumentId: string; oldName: string }[]>([])
const pendingUploadClean = ref<File[]>([])

/**
 * 查重用：单独取一页足够大的列表。
 *
 * 不能复用工作区缓存——那份只有当前页（默认 50 条），拿它查重会漏掉后面几页的
 * 同名文档，用户点了「保留两者」才发现库里早就有一份。后端对全量文档做了
 * 60s 缓存，这里多要 1000 条只是一次切片，成本可以接受。
 */
const fetchDatasetDocumentsForUpload = async (dsId: string): Promise<KnowledgeDocument[]> => {
  const response = await axios.get(`/api/portal/ragflow/datasets/${dsId}/documents`, {
    params: { page: 1, page_size: 1000 },
  })
  return (apiData(response) || []) as KnowledgeDocument[]
}

/**
 * 上传入口：先查重，有同名文档就弹「跳过 / 替换 / 保留两者」。
 *
 * 重名在 RAGFlow 侧不会报错，只会静默多存一份（或被加上 "(1)" 后缀），
 * 用户看到的却是「我明明替换了，怎么有两份」——所以必须在客户端先问清楚。
 */
const uploadDocument = async () => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能上传文档', 'warning')
    return
  }
  if (uploadFiles.value.length === 0 || !selectedDatasetId.value) {
    showToast('请先选择要上传的文件', 'warning')
    return
  }
  const targetDatasetId = selectedDatasetId.value

  let existing: KnowledgeDocument[] = []
  try {
    existing = await fetchDatasetDocumentsForUpload(targetDatasetId)
  } catch {
    // 查重失败不阻断上传：宁可让用户传，也不要因为列表接口抖动就传不了
    existing = []
  }

  const conflicts: { file: File; oldDocumentId: string; oldName: string }[] = []
  const clean: File[] = []
  for (const file of uploadFiles.value) {
    const hit = existing.find((doc) => (doc.name || '') === file.name)
    if (hit) conflicts.push({ file, oldDocumentId: hit.id, oldName: hit.name || file.name })
    else clean.push(file)
  }

  if (conflicts.length) {
    pendingUploadClean.value = clean
    uploadConflicts.value = conflicts
    return
  }
  await runUpload(clean, new Map())
}

const resolveUploadConflicts = async (strategy: 'skip' | 'replace' | 'keep') => {
  const conflicts = uploadConflicts.value
  const clean = pendingUploadClean.value
  uploadConflicts.value = []
  pendingUploadClean.value = []
  if (!conflicts.length) return

  const conflictFiles = conflicts.map((item) => item.file)
  if (strategy === 'skip') {
    await runUpload(clean, new Map())
    return
  }
  if (strategy === 'keep') {
    await runUpload([...clean, ...conflictFiles], new Map())
    return
  }
  const replaceMap = new Map<File, string>(
    conflicts.map((item) => [item.file, item.oldDocumentId] as const),
  )
  await runUpload([...clean, ...conflictFiles], replaceMap)
}

const runUpload = async (files: File[], replaceMap: Map<File, string>) => {
  const targetDatasetId = selectedDatasetId.value
  if (!targetDatasetId || !files.length) {
    showToast('没有需要上传的文件', 'warning')
    return
  }
  // 上传期间左侧知识库树仍可点击，必须固定目标库，
  // 否则中途切换会把剩余文件传到另一个知识库、刷新也会落到错误的库
  uploading.value = true

  const total = files.length
  let successCount = 0
  let failCount = 0
  let parseFailCount = 0

  for (let i = 0; i < total; i++) {
    const file = files[i]
    if (!file) continue
    uploadProgressText.value = `正在上传并解析: ${i + 1} / ${total} (${file.name})`

    try {
      if (replaceMap.has(file)) {
        // 替换由后端编排（上传→改名→删旧→解析），前端不再单独触发解析
        const payload = new FormData()
        payload.append('file', file)
        payload.append('old_document_id', replaceMap.get(file) as string)
        const response = await axios.post(
          `/api/portal/ragflow/datasets/${targetDatasetId}/documents/replace`,
          payload,
        )
        const newId = response.data?.data?.id
        if (newId) {
          parsingDocIds.value = { ...parsingDocIds.value, [newId]: true }
        }
        successCount++
        continue
      }

      const payload = new FormData()
      payload.append('file', file)
      const response = await axios.post(
        `/api/portal/ragflow/datasets/${targetDatasetId}/documents/upload`,
        payload,
      )
      const resData = response.data?.data || {}
      const docId = resData.id

      if (docId) {
        parsingDocIds.value = { ...parsingDocIds.value, [docId]: true }
        try {
          await axios.post(`/api/portal/ragflow/datasets/${targetDatasetId}/documents/parse`, {
            ids: [docId]
          })
        } catch (parseErr) {
          // 上传成功但解析未触发：单独计数，不再混入「上传成功」
          parseFailCount++
          const nextParsing = { ...parsingDocIds.value }
          delete nextParsing[docId]
          parsingDocIds.value = nextParsing
          console.error(`文档 ${file.name} 自动解析失败:`, parseErr)
        }
      }
      successCount++
    } catch (err) {
      failCount++
      console.error(`文档 ${file.name} 上传失败:`, err)
    }
  }

  if (failCount === total) {
    showToast('全部文档上传失败，请检查网络或知识库配置', 'error')
  } else if (parseFailCount > 0) {
    showToast(`上传成功 ${successCount} 个，其中 ${parseFailCount} 个自动解析未触发，请在列表中手动触发解析`, 'warning')
  } else if (failCount > 0) {
    showToast(`批量上传完成：成功 ${successCount} 个，失败 ${failCount} 个`, 'warning')
  } else {
    showToast(`成功批量上传并触发解析了 ${successCount} 个文档`, 'success')
  }

  clearAllUploadFiles()
  await fetchDocumentsForDataset(targetDatasetId)
  uploading.value = false
  uploadProgressText.value = ''
}

const confirmDeleteDocument = async () => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能删除文档', 'warning')
    return
  }
  if (!deletingDocument.value || !selectedDatasetId.value) return
  deleting.value = true
  try {
    const docId = deletingDocument.value.id
    await axios.delete(`/api/portal/ragflow/datasets/${selectedDatasetId.value}/documents`, {
      data: { ids: [docId] }
    })
    showToast('文档已删除', 'success')
    
    deletingDocument.value = null
    
    // 如果删除的是当前选中的文档，清空选中并回退到选中的知识库
    if (selectedType.value === 'document' && selectedId.value === docId) {
      selectedType.value = 'dataset'
      selectedId.value = selectedDatasetId.value
      selectedDocument.value = null
    }

    // 目录里还留着这个 docId 的话，树里会出现点不开的条目
    const targetDataset = datasets.value.find(
      (item) => (item.ragflow_dataset_id || item.id) === selectedDatasetId.value,
    )
    if (targetDataset) await removeDocumentFromFolders(targetDataset, docId)

    await fetchDocumentsForDataset(selectedDatasetId.value)
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    deleting.value = false
  }
}

/** 已触发解析、等待 RAGFlow 返回终态（防重复点击） */
const parsingDocIds = ref<Record<string, boolean>>({})

// 基于知识库维度的自适应渐进退避轮询机制
let isUnmounted = false
const datasetPollTimers = new Map<string, ReturnType<typeof setTimeout>>()
const datasetPollCounts = new Map<string, number>()

const stopDatasetPolling = (dsId: string) => {
  const timer = datasetPollTimers.get(dsId)
  if (timer) {
    clearTimeout(timer)
    datasetPollTimers.delete(dsId)
  }
  datasetPollCounts.delete(dsId)
}

const checkAndStartDatasetPolling = (dsId: string) => {
  const docs = documentsMap.value[dsId] || []
  const hasParsing = docs.some(d => getDocStatus(d) === 'parsing')
  
  if (hasParsing) {
    startDatasetStatusPolling(dsId)
  } else {
    stopDatasetPolling(dsId)
  }
}

const startDatasetStatusPolling = (dsId: string) => {
  if (datasetPollTimers.has(dsId)) return
  datasetPollCounts.set(dsId, 0)
  
  const poll = async () => {
    let count = datasetPollCounts.get(dsId) || 0
    count += 1
    datasetPollCounts.set(dsId, count)
    
    try {
      await fetchDocumentsForDataset(dsId, { silent: true, refresh: true })
      if (isUnmounted) return
      
      // 同步当前选中的文档详情信息
      const currentDocument = selectedDocument.value
      if (currentDocument && selectedDatasetId.value === dsId) {
        const updatedDoc = (documentsMap.value[dsId] || []).find(d => d.id === currentDocument.id)
        if (updatedDoc) {
          selectedDocument.value = updatedDoc
        }
      }
      
      const docs = documentsMap.value[dsId] || []
      const stillHasParsing = docs.some(d => getDocStatus(d) === 'parsing')
      
      if (!stillHasParsing) {
        stopDatasetPolling(dsId)
        return
      }
      
      const maxPolls = 60 // 约 5-6 分钟
      if (count >= maxPolls) {
        stopDatasetPolling(dsId)
        showToast('文档解析状态轮询超时，请手动刷新查看', 'warning')
        return
      }
      
      // 自适应渐进退避间隔：1~5次3秒，6~20次6秒，21次以上15秒
      let interval = 3000
      if (count > 20) {
        interval = 15000
      } else if (count > 5) {
        interval = 6000
      }
      
      const timer = setTimeout(poll, interval)
      datasetPollTimers.set(dsId, timer)
    } catch {
      if (isUnmounted) return
      const maxPolls = 60
      if (count >= maxPolls) {
        stopDatasetPolling(dsId)
      } else {
        const timer = setTimeout(poll, 10000)
        datasetPollTimers.set(dsId, timer)
      }
    }
  }
  
  const timer = setTimeout(poll, 3000)
  datasetPollTimers.set(dsId, timer)
}

const isDocParsing = (doc?: KnowledgeDocument | null) => {
  if (!doc) return false
  if (parsingDocIds.value[doc.id]) return true
  const status = getDocStatus(doc)
  return status === 'parsing'
}

const isParseButtonDisabled = (doc?: KnowledgeDocument | null) => {
  if (!isEngineReady.value || !doc) return true
  return isDocParsing(doc)
}

// 解析单个文档
const parseSingleDocument = async (docId: string) => {
  const dsId = selectedDatasetId.value
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能解析文档', 'warning')
    return
  }
  if (!dsId) return

  const currentDoc = selectedDocument.value?.id === docId
    ? selectedDocument.value
    : (documentsMap.value[dsId] || []).find(d => d.id === docId)
  if (isParseButtonDisabled(currentDoc)) return

  parsingDocIds.value = { ...parsingDocIds.value, [docId]: true }
  try {
    await axios.post(`/api/portal/ragflow/datasets/${dsId}/documents/parse`, {
      ids: [docId]
    })
    showToast('解析任务已触发', 'success')
    await fetchDocumentsForDataset(dsId)
  } catch (err) {
    const nextParsing = { ...parsingDocIds.value }
    delete nextParsing[docId]
    parsingDocIds.value = nextParsing
    showToast(extractError(err), 'error')
  }
}

const formatTime = (value?: string) => value ? new Date(value).toLocaleString() : '-'
const formatSize = (value?: number) => {
  if (!value) return '-'
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / 1024 / 1024).toFixed(1)} MB`
}

/**
 * 管理级写权限：改元数据、可见范围、归属部门、删库、分配授权、看授权名单。
 * 部门成员拿到的是内容级（能传/删/解析文档、看切片），到这里一律为 false。
 * `can_manage` 缺省（旧接口 / 未刷新）时沿用「能写就能管」的老口径，避免全站变只读。
 */
const canManageDataset = (dataset?: KnowledgeBase | null) => {
  if (!dataset) return false
  if (isAdmin.value) return true
  if (isReadOnlyDataset(dataset)) return false
  return dataset.can_manage ?? true
}

/** 归属人显示名：优先归属人，未回填的老库才回退创建人 */
const datasetOwnerUserLabel = (dataset?: KnowledgeBase | null) => {
  if (!dataset) return '未知'
  if (dataset.owner_user_id) {
    // 有 owner_user_id 却解析不出名字 = 账号已被删除。这里回退成创建人会让页面
    // 看起来「根本没转移过」，把问题藏起来；宁可显示成「用户#12（已删除）」，
    // 一眼就知道该重新指派人。
    return dataset.owner_user_name || `用户#${dataset.owner_user_id}（已删除）`
  }
  return dataset.created_by || '未知'
}

/**
 * 能否转移归属：编辑权限码 + 对该库的管理级写权限，与后端
 * `require_element_permission(element:knowledge:edit) + require_dataset_write_access` 同口径。
 * 部门成员只有内容级写权限，看不到这个入口。
 */
const canTransferOwner = (dataset?: KnowledgeBase | null) =>
  canEdit.value && canManageDataset(dataset)

const fetchTransferCandidates = async () => {
  loadingTransferCandidates.value = true
  try {
    const res = await axios.get('/api/portal/ragflow/owner-candidates', {
      params: { keyword: transferKeyword.value.trim() },
    })
    transferCandidates.value = apiData(res) || []
  } catch (err) {
    transferCandidates.value = []
    showToast('加载候选用户失败: ' + extractError(err), 'error')
  } finally {
    loadingTransferCandidates.value = false
  }
}

const openTransferOwner = async (dataset: KnowledgeBase) => {
  transferTarget.value = dataset
  transferUserId.value = null
  transferKeyword.value = ''
  showTransferOwnerModal.value = true
  await fetchTransferCandidates()
}

const closeTransferOwner = () => {
  showTransferOwnerModal.value = false
  transferTarget.value = null
  transferUserId.value = null
  transferCandidates.value = []
}

const submitTransferOwner = async () => {
  const target = transferTarget.value
  const userId = transferUserId.value
  if (!target || !userId || transferring.value) return
  transferring.value = true
  try {
    await axios.post(
      `/api/portal/ragflow/datasets/${target.ragflow_dataset_id || target.id}/owner`,
      { user_id: userId },
    )
    showToast('归属人已转移，原归属人的管理权已收回', 'success')
    closeTransferOwner()
    await fetchDatasets()
  } catch (err) {
    // 常见失败：目标账号在你打开弹窗后被停用、或你已被别人抢先转移走了管理权
    showToast(extractError(err), 'error')
    await fetchDatasets()
  } finally {
    transferring.value = false
  }
}

const isReadOnlyDataset = (dataset?: KnowledgeBase | null) => {
  if (!dataset) return false
  const name = dataset.platform_name || dataset.name
  if (name === 'chatbi-example-meta') return true
  if (dataset.is_read_only === true) return true
  if (dataset.can_write === false) return true
  return false
}

// ==================== 批量操作 ====================
// 后端早就支持 ids 数组，只是没暴露入口：库一多，逐个删是纯体力活。
// 勾选入口放在「全部知识库」列表页，左栏树保持只负责导航。
const selectedDatasetIds = ref<string[]>([])
const selectedDocIds = ref<string[]>([])
/** 文档批量操作限定在单库内：跨库混选时「批量解析」的目标库会不明确 */
const bulkDocDatasetId = ref('')
const bulkWorking = ref(false)
const pendingBulkDelete = ref<string[] | null>(null)

const toggleDatasetSelection = (dataset: KnowledgeBase) => {
  const id = dataset.ragflow_dataset_id || dataset.id
  if (!id || !canManageDataset(dataset)) return
  selectedDatasetIds.value = selectedDatasetIds.value.includes(id)
    ? selectedDatasetIds.value.filter((item) => item !== id)
    : [...selectedDatasetIds.value, id]
}


const bulkDeleteDatasets = async () => {
  const ids = pendingBulkDelete.value
  if (!ids?.length || bulkWorking.value) return
  bulkWorking.value = true
  try {
    await axios.delete('/api/portal/ragflow/datasets', { data: { ids } })
    showToast(`已删除 ${ids.length} 个知识库`, 'success')
    pendingBulkDelete.value = null
    selectedDatasetIds.value = []
    await fetchDatasets()
    if (selectedType.value === 'dataset' && ids.includes(selectedId.value)) {
      if (datasets.value[0]) selectDatasetNode(datasets.value[0])
    }
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    bulkWorking.value = false
  }
}

const bulkParseDocuments = async () => {
  const datasetId = bulkDocDatasetId.value
  const ids = [...selectedDocIds.value]
  if (!datasetId || !ids.length || bulkWorking.value) return
  bulkWorking.value = true
  try {
    await axios.post(`/api/portal/ragflow/datasets/${datasetId}/documents/parse`, { ids })
    ids.forEach((id) => {
      parsingDocIds.value = { ...parsingDocIds.value, [id]: true }
    })
    showToast(`已触发 ${ids.length} 个文档解析`, 'success')
    selectedDocIds.value = []
    await fetchDocumentsForDataset(datasetId)
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    bulkWorking.value = false
  }
}

const bulkDeleteDocuments = async () => {
  const datasetId = bulkDocDatasetId.value
  const ids = [...selectedDocIds.value]
  if (!datasetId || !ids.length || bulkWorking.value) return
  bulkWorking.value = true
  try {
    await axios.delete(`/api/portal/ragflow/datasets/${datasetId}/documents`, {
      data: { ids },
    })
    showToast(`已删除 ${ids.length} 个文档`, 'success')
    const targetDataset = datasets.value.find(
      (item) => (item.ragflow_dataset_id || item.id) === datasetId,
    )
    if (targetDataset) {
      for (const docId of ids) await removeDocumentFromFolders(targetDataset, docId)
    }
    selectedDocIds.value = []
    await fetchDocumentsForDataset(datasetId)
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    bulkWorking.value = false
  }
}
// ==================== 批量操作结束 ====================

/** 当前详情页的库是否可写：只读成员只能看内容，不能改元数据/上传/授权 */
const selectedDatasetWritable = computed(() => canManageDataset(selectedDataset.value))

/** 我能不能改这个库的文档（数据层）：与「编辑权限范围」策略无关，是策略算到我头上的结果 */
const selectedDatasetContentWritable = computed(
  () => Boolean(selectedDataset.value) && !isReadOnlyDataset(selectedDataset.value),
)

/**
 * 头部「可编辑 / 只读」标签的悬浮说明。
 *
 * 只读有两种完全不同的原因，混成一句「无权限」会让人排查错方向：
 * ① 数据层没给我写权限（编辑策略/授权没覆盖到我）；
 * ② 数据层给了，但我的角色没有上传/删除/解析这些功能权限。
 */
const contentWritableHint = computed(() => {
  if (!selectedDataset.value) return ''
  if (selectedDatasetContentWritable.value) {
    return `你可以编辑「${selectedDataset.value.platform_name || selectedDataset.value.name || ''}」的文档（上传 / 删除 / 解析）`
  }
  if (!canUpload.value && !canDeleteDocument.value && !canParse.value) {
    return '只读：当前角色没有知识库的上传/删除/解析功能权限，即使库允许编辑也无法操作'
  }
  return '只读：本库的编辑权限范围没有覆盖到你，请联系库的归属人或管理员'
})

/* ---------------- 编辑权限范围（谁能改库里的文档） ---------------- */
const showEditPolicyDialog = ref(false)
const editPolicyTarget = ref<any>(null)

/**
 * 入口可见性：全局 element:knowledge:edit 是前置，再叠加管理级权限
 * （管理员或归属人）。两者缺一，入口整个不渲染 —— 置灰会让人以为「再找找就能点」。
 */
const canConfigureEditPolicy = (dataset: any) => canEdit.value && canManageDataset(dataset)

const EDIT_POLICY_LABELS: Record<string, string> = {
  readonly: '只读',
  granted: '被授权者可编辑',
  all_viewers: '所有可见者可编辑',
  team_members: '部门成员可编辑',
  selected: '指定成员可编辑',
}

/** 当前库的编辑策略；老库没有这个字段时按可见范围的默认值显示 */
const editPolicyOf = (dataset: any) => {
  const policy = dataset?.edit_policy || {}
  const visibility = visibilityOf(dataset)
  if (visibility === 'private') return { mode: '', editors: [] as any[] }
  const fallback = visibility === 'team' ? 'team_members' : 'readonly'
  return {
    mode: String(policy.mode || fallback),
    editors: Array.isArray(policy.editors) ? policy.editors : [],
  }
}

const editPolicyLabel = (dataset: any) => {
  const mode = editPolicyOf(dataset).mode
  return mode ? EDIT_POLICY_LABELS[mode] || mode : '—'
}

const editPolicyHint = (dataset: any) => {
  const policy = editPolicyOf(dataset)
  if (!policy.mode) return '个人私有库不支持设置编辑权限范围'
  if (policy.mode === 'selected') {
    const names = policy.editors.map((item: any) => item.real_name || item.user_name).filter(Boolean)
    return names.length ? `可编辑：${names.join('、')}` : '可编辑：指定成员'
  }
  return `编辑权限：${EDIT_POLICY_LABELS[policy.mode] || policy.mode}（管理权不受影响）`
}

const openEditPolicyDialog = (dataset: any) => {
  if (!canConfigureEditPolicy(dataset)) return
  editPolicyTarget.value = dataset
  showEditPolicyDialog.value = true
  // 候选用户由弹窗自己按「知识库编辑权限」口径拉取，不依赖元数据管理的接口
}

/** 保存后先就地更新，再拉一次列表：徽标要立刻变，不能等下次进详情 */
const onEditPolicySaved = (policy: any) => {
  const target = editPolicyTarget.value
  if (target) target.edit_policy = policy
  void fetchDatasets(true)
}

// ==================== 引用与授权（影响面） ====================
// 两件事必须分开看：
// - 智能体引用 = 智能体 engine_config.dataset_ids 里选中了本库，删库会让它检索不到内容；
// - 授权访问 = ResourcePermission 里给了角色/用户访问权，删库会让这些人失去入口。
// 给角色分配知识库**不会**产生智能体引用，两者不是同一件事，所以在同一个 tab 里并列说明。
const agentRefs = ref<{ id: string; name: string; display_name: string; is_enabled: boolean }[]>([])
const referencesLoading = ref(false)
const referencesError = ref('')

const loadDatasetReferences = async () => {
  const dsId = currentDatasetId()
  if (!dsId) return
  referencesLoading.value = true
  referencesError.value = ''
  try {
    const res = await axios.get(`/api/portal/ragflow/datasets/${dsId}/agents`)
    agentRefs.value = res.data?.data?.items || []
  } catch (err) {
    referencesError.value = extractError(err)
    agentRefs.value = []
  } finally {
    referencesLoading.value = false
  }
  // 授权名单是另一个接口，tab 里要一起展示；已加载过就不重复拉
  if (
    !permissionsRestricted.value
    && !datasetPermissions.value.users.length
    && !datasetPermissions.value.roles.length
  ) {
    void fetchDatasetPermissions(dsId)
  }
}

/** 「更多」菜单里的「引用与授权」：直接打开库信息抽屉并落到授权页 */
const openDatasetReferences = () => {
  if (!selectedDataset.value) return
  openLibDrawer('references')
  void loadDatasetReferences()
}

/**
 * 列表里点「授权」列：选中该库并直接打开抽屉的「引用与授权」页。
 * 原来要先点进详情、再切 Tab 才能分配授权，列表上多这一步没有意义。
 */
const openDatasetReferencesFor = (dataset: any) => {
  if (!canManageDataset(dataset)) return
  selectDatasetNode(dataset)
  openLibDrawer('references')
  void loadDatasetReferences()
}

/** RAGFlow 用 enabled=0/1 表示文档是否参与检索；停用后切片仍在，只是不召回 */
const isDocDisabled = (doc?: KnowledgeDocument | null) => {
  if (!doc) return false
  // RAGFlow 可能回 0/1、也可能回 "0"/"1"，两种都要认，否则停用了却显示"参与检索"
  const enabled = (doc as { enabled?: unknown }).enabled
  return enabled === false || enabled === 0 || enabled === '0'

}

const renamingDoc = ref<KnowledgeDocument | null>(null)
const docRenameValue = ref('')
const docRenameBusy = ref(false)
const docToggleBusy = ref(false)

const currentDocDatasetId = () =>
  selectedDataset.value?.ragflow_dataset_id || selectedDataset.value?.id || ''

/** 本地就地更新，省一次列表请求：改名/启停只影响这一条 */
const patchDocumentLocally = (dsId: string, doc: KnowledgeDocument, patch: Partial<KnowledgeDocument>) => {
  const list = documentsMap.value[dsId]
  if (list) {
    const index = list.findIndex((item) => item.id === doc.id)
    const existing = index >= 0 ? list[index] : undefined
    if (existing) list[index] = { ...existing, ...patch }
  }
  if (selectedDocument.value?.id === doc.id) {
    selectedDocument.value = { ...selectedDocument.value, ...patch }
  }
}

const startRenameDocument = (doc: KnowledgeDocument) => {
  renamingDoc.value = doc
  docRenameValue.value = doc.name || ''
}

const confirmRenameDocument = async () => {
  const doc = renamingDoc.value
  const name = docRenameValue.value.trim()
  const dsId = currentDocDatasetId()
  if (!doc || !name || !dsId || docRenameBusy.value) return
  docRenameBusy.value = true
  try {
    await axios.put(`/api/portal/ragflow/datasets/${dsId}/documents/${doc.id}`, { name })
    patchDocumentLocally(dsId, doc, { name })
    renamingDoc.value = null
    showToast('已重命名。改名不会触发重新解析，已有切片保持不变', 'success')
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    docRenameBusy.value = false
  }
}

const toggleDocumentEnabled = async (doc: KnowledgeDocument) => {
  const dsId = currentDocDatasetId()
  if (!dsId || docToggleBusy.value) return
  const next = isDocDisabled(doc)
  docToggleBusy.value = true
  try {
    await axios.put(`/api/portal/ragflow/datasets/${dsId}/documents/${doc.id}`, { enabled: next })
    patchDocumentLocally(dsId, doc, { enabled: next })
    showToast(next ? '已启用，重新参与检索' : '已停用，不再参与检索召回（切片仍保留）', 'success')
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    docToggleBusy.value = false
  }
}

/** 批量启用/停用检索：RAGFlow 只有单条接口，逐条提交，单条失败不影响其余 */
const bulkEnabledBusy = ref(false)
const bulkToggleDocEnabled = async (payload: { ids: string[]; enabled: boolean }) => {
  const dsId = currentDocDatasetId()
  if (!dsId || !payload.ids.length || bulkEnabledBusy.value) return
  bulkEnabledBusy.value = true
  let done = 0
  let failed = 0
  try {
    for (const id of payload.ids) {
      const doc = workspaceDocs.value.find(item => item.id === id)
      if (!doc) continue
      try {
        await axios.put(`/api/portal/ragflow/datasets/${dsId}/documents/${id}`, { enabled: payload.enabled })
        patchDocumentLocally(dsId, doc, { enabled: payload.enabled })
        done += 1
      } catch {
        failed += 1
      }
    }
    if (failed === 0) {
      showToast(payload.enabled ? `已启用 ${done} 份，重新参与检索` : `已停用 ${done} 份，切片保留但不再召回`, 'success')
    } else {
      showToast(`成功 ${done} 份，失败 ${failed} 份`, 'warning')
    }
  } finally {
    bulkEnabledBusy.value = false
  }
}

const canViewChunks = (dataset?: KnowledgeBase | null) => {
  if (!dataset) return false
  if (dataset.can_view_chunks === true) return true
  if (dataset.can_view_chunks === false) return false
  return !isReadOnlyDataset(dataset)
}

const getDocStatus = (doc: any) => {
  if (!doc) return 'unparsed'
  
  // RAGFlow returns parsing status in the 'run' field:
  // "0" / "UNSTART": unparsed, "1" / "DONE": completed/parsed, "2" / "RUNNING": parsing, "3" / "FAIL": failed
  const run = String(doc.run ?? '').toUpperCase()
  if (run === 'RUNNING' || run === '2') return 'parsing'
  if (run === 'DONE' || run === '1') return 'parsed'
  if (run === 'FAIL' || run === '3') return 'failed'
  if (run === 'UNSTART' || run === '0') return 'unparsed'
  
  // Fallback to doc.status only if run is completely unavailable
  if (doc.run === undefined || doc.run === null) {
    const status = String(doc.status ?? '').toUpperCase()
    // Note: status '1' in RAGFlow means file is active/enabled. DO NOT map '1' or '0' to parsing status here!
    if (status === 'COMPLETED' || status === 'PARSED') return 'parsed'
    if (status === 'RUNNING' || status === 'PARSING') return 'parsing'
    if (status === 'FAILED') return 'failed'
  }
  
  return 'unparsed'
}

const getDocStatusText = (doc: any) => {
  const status = getDocStatus(doc)
  switch (status) {
    case 'parsed': return '解析完成'
    case 'parsing': return '解析中'
    case 'failed': return '解析失败'
    default: return '未解析'
  }
}

const showChunksModal = ref(false)
const viewingDocument = ref<any>(null)
const chunksList = ref<any[]>([])
const chunksTotal = ref(0)
const chunksPage = ref(1)
const loadingChunks = ref(false)
const chunksError = ref(false)

const openChunksModal = async (doc: any) => {
  viewingDocument.value = doc
  showChunksModal.value = true
  previewPage.value = null
  chunksPage.value = 1
  chunksList.value = []
  chunksTotal.value = 0
  await fetchChunks()
}

const closeChunksModal = () => {
  showChunksModal.value = false
  viewingDocument.value = null
  chunksList.value = []
  chunksTotal.value = 0
}

// ---------- 切片增删改 ----------
const editingChunkId = ref<string | null>(null)
const editingChunkContent = ref('')
const newChunkContent = ref('')
const showNewChunkForm = ref(false)
const chunkSaving = ref(false)

/** RAGFlow 用 available / available_int 表示切片是否参与召回，两种都认 */
const isChunkDisabled = (chunk: any) => {
  const value = chunk?.available ?? chunk?.available_int
  return value === 0 || value === '0' || value === false
}

const currentChunkDatasetId = () =>
  selectedDataset.value?.ragflow_dataset_id || selectedDataset.value?.id || ''

const chunkTargetPath = (chunkId?: string) => {
  const dsId = currentChunkDatasetId()
  const docId = viewingDocument.value?.id
  if (!dsId || !docId) return ''
  const base = `/api/portal/ragflow/datasets/${dsId}/documents/${docId}/chunks`
  return chunkId ? `${base}/${chunkId}` : base
}

const startEditChunk = (chunk: any) => {
  editingChunkId.value = chunk.id
  editingChunkContent.value = chunk.content || ''
}

const cancelEditChunk = () => {
  editingChunkId.value = null
  editingChunkContent.value = ''
}

const saveChunk = async () => {
  const chunkId = editingChunkId.value
  const content = editingChunkContent.value.trim()
  const url = chunkTargetPath(chunkId || undefined)
  if (!chunkId || !content || !url || chunkSaving.value) return
  chunkSaving.value = true
  try {
    await axios.put(url, { content })
    const target = chunksList.value.find((item: any) => item.id === chunkId)
    if (target) {
      target.content = content
      target.content_with_weight = content
    }
    editingChunkId.value = null
    showToast('已保存，向量重建需数秒后生效', 'success')
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    chunkSaving.value = false
  }
}

const toggleChunk = async (chunk: any) => {
  const url = chunkTargetPath(chunk.id)
  if (!url || chunkSaving.value) return
  const next = isChunkDisabled(chunk)
  chunkSaving.value = true
  try {
    await axios.put(url, { available: next })
    chunk.available = next ? 1 : 0
    chunk.available_int = next ? 1 : 0
    showToast(next ? '已启用，重新参与召回' : '已停用，不再参与召回（内容仍保留）', 'success')
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    chunkSaving.value = false
  }
}

const removeChunk = async (chunk: any) => {
  const url = chunkTargetPath(chunk.id)
  if (!url || chunkSaving.value) return
  chunkSaving.value = true
  try {
    await axios.delete(url)
    chunksList.value = chunksList.value.filter((item: any) => item.id !== chunk.id)
    chunksTotal.value = Math.max(0, chunksTotal.value - 1)
    showToast('已删除切片', 'success')
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    chunkSaving.value = false
  }
}

const createChunk = async () => {
  const content = newChunkContent.value.trim()
  const url = chunkTargetPath()
  if (!content || !url || chunkSaving.value) return
  chunkSaving.value = true
  try {
    await axios.post(url, { content })
    newChunkContent.value = ''
    showNewChunkForm.value = false
    showToast('已新增切片，向量重建需数秒后生效', 'success')
    await fetchChunks()
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    chunkSaving.value = false
  }
}

const showDocPreview = ref(false)
/** 从切片跳原文时的目标页；null 表示普通预览（不带页锚） */
const previewPage = ref<number | null>(null)
const previewDocUrl = computed(() => {
  if (!selectedDatasetId.value || !selectedDocument.value) return ''
  const dsId = encodeURIComponent(selectedDatasetId.value)
  const docId = encodeURIComponent(selectedDocument.value.id)
  const base = `/api/portal/ragflow/datasets/${dsId}/documents/${docId}/file`
  return previewPage.value ? `${base}#page=${previewPage.value}` : base
})

const isPdfSelectedDocument = computed(() =>
  PDF_EXTENSIONS.has(getWorkspaceFileExtension(selectedDocument.value?.name || '')),
)
/**
 * PDF 要跳页时必须用 iframe：浏览器原生 PDF 阅读器认 `#page=N`，
 * 而 file-viewer 的 pdf 渲染器不认这个 fragment。
 */
const mustUseIframeForPage = computed(
  () => isPdfSelectedDocument.value && previewPage.value !== null,
)

/**
 * 交给 DocumentViewer 渲染的格式：Office + 文本（canPreviewWithDocumentViewer），
 * **外加 PDF**。
 *
 * PDF 在知识库这里并入，是有意的、而且**只在这一个调用点并入**：知识库「预览原文件」
 * 没有引用页跳转需求，用它换取统一工具栏（搜索/缩放/打印/目录），并摆脱对浏览器原生
 * PDF 阅读器的依赖（移动端与部分嵌入 WebView 会直接下载而不是预览）。
 *
 * RAG 引用抽屉必须保持 iframe —— 它靠 `#page=N` 跳到引用页，而 file-viewer 的 pdf
 * 渲染器不认这个 URL fragment。所以 `.pdf` 绝不能加进共享的
 * DOCUMENT_VIEWER_EXTENSIONS（详见 utils/documentPreviewFormats.ts 的 PDF_EXTENSIONS）。
 *
 * 其余 file-viewer 不支持的格式（.rst/.env/.ppt 等）继续走 iframe 兜底。
 */
const canPreviewSelectedDocument = computed(() => {
  // 需要跳页的 PDF 交给 iframe，DocumentViewer 不认 #page
  if (mustUseIframeForPage.value) return false
  const name = selectedDocument.value?.name || ''
  return (
    canPreviewWithDocumentViewer(name) ||
    PDF_EXTENSIONS.has(getWorkspaceFileExtension(name))
  )
})

/** 组件内部下载兜底的接收方；与画布版 downloadWorkspaceFile 一致的临时 a 标签写法 */
const downloadPreviewDocument = () => {
  if (!previewDocUrl.value) return
  const link = document.createElement('a')
  link.href = previewDocUrl.value
  link.download = selectedDocument.value?.name || ''
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
}

const openDocPreview = () => {
  if (!previewDocUrl.value) return
  showDocPreview.value = true
}
const closeDocPreview = () => {
  showDocPreview.value = false
  previewPage.value = null
}

/** 切片里能拿到的页码：优先 page_no，其次 positions[].page_no（JSON 字符串） */
const resolveChunkPage = (chunk: any): number | null => {
  const direct = Number(chunk?.page_no ?? chunk?.page ?? chunk?.page_number)
  if (Number.isFinite(direct) && direct > 0) return Math.floor(direct)

  const raw = chunk?.positions ?? chunk?.position
  if (!raw) return null
  try {
    const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw
    const list = Array.isArray(parsed) ? parsed : [parsed]
    for (const item of list) {
      const candidate = Number(item?.page_no ?? item?.page ?? item?.page_number)
      if (Number.isFinite(candidate) && candidate > 0) return Math.floor(candidate)
    }
  } catch {
    return null
  }
  return null
}

const openChunkSource = (chunk: any) => {
  const page = resolveChunkPage(chunk)
  if (!selectedDocument.value || selectedDocument.value.id !== viewingDocument.value?.id) {
    // 抽屉里的文档必须就是详情页选中的那份，否则预览会打开另一份文件
    showToast('请从文档详情页打开切片后再查看原文', 'warning')
    return
  }
  previewPage.value = page
  closeChunksModal()
  showDocPreview.value = true
}

const CHUNKS_PAGE_SIZE = 30
const chunksTotalPages = computed(() => Math.max(1, Math.ceil(chunksTotal.value / CHUNKS_PAGE_SIZE)))
let chunksReqSeq = 0

const loadChunksPage = async (page: number) => {
  const prevPage = chunksPage.value
  chunksPage.value = page
  await fetchChunks()
  // 失败时回滚页码，避免「页码前进了但内容还是上一页」
  if (chunksError.value) chunksPage.value = prevPage
}

const fetchChunks = async () => {
  if (!viewingDocument.value) return
  const seq = ++chunksReqSeq
  loadingChunks.value = true
  chunksError.value = false
  try {
    const res = await axios.get(`/api/portal/ragflow/datasets/${selectedDatasetId.value}/documents/${viewingDocument.value.id}/chunks`, {
      params: {
        page: chunksPage.value,
        page_size: CHUNKS_PAGE_SIZE
      }
    })
    // 快速切文档时旧响应可能后到，丢弃非最新请求的结果
    if (seq !== chunksReqSeq) return
    const resData = res.data?.data || {}
    chunksList.value = resData.chunks || []
    chunksTotal.value = resData.total || resData.chunks?.length || 0
  } catch (err) {
    if (seq !== chunksReqSeq) return
    chunksError.value = true
    showToast(extractError(err), 'error')
  } finally {
    if (seq === chunksReqSeq) loadingChunks.value = false
  }
}
const uploading = ref(false)
const uploadProgressText = ref('')
const isDragOver = ref(false)
const fileInputRef = ref<HTMLInputElement | null>(null)
const uploadFiles = ref<File[]>([])

const triggerFileSelect = () => {
  if (uploading.value) return
  fileInputRef.value?.click()
}

const clearAllUploadFiles = () => {
  uploadFiles.value = []
  if (fileInputRef.value) {
    fileInputRef.value.value = ''
  }
}

const removeUploadFile = (index: number) => {
  uploadFiles.value.splice(index, 1)
  if (uploadFiles.value.length === 0 && fileInputRef.value) {
    fileInputRef.value.value = ''
  }
}

const onFileDrop = (e: DragEvent) => {
  isDragOver.value = false
  if (uploading.value) return
  const files = e.dataTransfer?.files
  if (files && files.length > 0) {
    const fileList = filterKnowledgeUploadFiles(Array.from(files))
    const newFiles = fileList.filter(f => !uploadFiles.value.some(existing => existing.name === f.name && existing.size === f.size))
    uploadFiles.value = [...uploadFiles.value, ...newFiles]
  }
}

const getFileExtension = (filename: string) => {
  if (!filename) return 'FILE'
  const idx = filename.lastIndexOf('.')
  return idx !== -1 ? filename.slice(idx + 1).toLowerCase() : 'FILE'
}

const getFileIconClass = (filename: string) => {
  const ext = getFileExtension(filename)
  switch (ext) {
    case 'pdf': return 'bg-red-500 shadow-[0_0_4px_#ef4444]'
    case 'doc':
    case 'docx': return 'bg-primary shadow-[0_0_4px_#3b82f6]'
    case 'xls':
    case 'xlsx': return 'bg-emerald-500 shadow-[0_0_4px_#10b981]'
    case 'ppt':
    case 'pptx': return 'bg-orange-500 shadow-[0_0_4px_#f97316]'
    case 'txt':
    case 'md': return 'bg-gray-500 shadow-[0_0_4px_#6b7280]'
    default: return 'bg-primary shadow-[0_0_4px_#1e40af]'
  }
}

const formatFileSize = (bytes: number) => {
  if (bytes === 0) return '0 Bytes'
  const k = 1024
  const sizes = ['Bytes', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i]
}

const deleting = ref(false)
const refreshingDocs = ref(false)
// ==================== 文档工作区（DocWorkspace）接线 ====================
// 工作区只负责「浏览、排序、筛选、选择」，写操作全部复用既有函数，
// 避免同一条链路出现两套实现（尤其是 folder_structure 的并发覆盖问题）。
const workspaceRef = ref<InstanceType<typeof DocWorkspace> | null>(null)

const workspaceDatasetId = computed(
  () => selectedDataset.value?.ragflow_dataset_id || selectedDataset.value?.id || '',
)
const workspaceDocs = computed(() => documentsMap.value[workspaceDatasetId.value] || [])
const workspaceDocsLoading = computed(() => !!documentsLoadingMap.value[workspaceDatasetId.value])
const workspaceFolderStructure = computed(
  () => selectedDataset.value?.local_metadata?.extra_config?.folder_structure || {},
)
const workspaceCanManage = computed(() => canEdit.value && canManageDataset(selectedDataset.value))

const openLibDrawer = (tab: 'settings' | 'audit' | 'references' = 'settings') => {
  detailTab.value = tab
  drawerMode.value = 'lib'
  drawerOpen.value = true
}

/**
 * 工作区的翻页/筛选/排序都回到这里发请求。
 *
 * 每个 handler 先判「值真的变了没」：DocWorkspace 在切库时会主动把
 * keyword/status/folder/page 复位并 emit 一遍，不复判就会在切库瞬间多打一次
 * 完全相同的请求。
 */
const refreshWorkspaceDocs = () => {
  const dsId = workspaceDatasetId.value
  if (!dsId) return
  void fetchDocumentsForDataset(dsId, { silent: true })
}

const onDocPageChange = (page: number) => {
  if (page === docPage.value) return
  docPage.value = page
  refreshWorkspaceDocs()
}

const onDocPageSizeChange = (size: number) => {
  if (size === docPageSize.value) return
  docPageSize.value = size
  docPage.value = 1
  refreshWorkspaceDocs()
}

const onDocKeywordInput = (keyword: string) => {
  if (keyword === docKeyword.value) return
  docKeyword.value = keyword
  docPage.value = 1
  if (docSearchTimer) clearTimeout(docSearchTimer)
  docSearchTimer = setTimeout(refreshWorkspaceDocs, 300)
}

const onDocStatusChange = (status: string) => {
  if (status === docStatus.value) return
  docStatus.value = status
  docPage.value = 1
  refreshWorkspaceDocs()
}

const onDocSortChange = (sort: string) => {
  if (sort === docSort.value) return
  docSort.value = sort
  docPage.value = 1
  refreshWorkspaceDocs()
}

const onDocFolderChange = (folder: string) => {
  if (folder === docFolder.value) return
  docFolder.value = folder
  docPage.value = 1
  refreshWorkspaceDocs()
}

const workspaceUpdateSelection = (ids: string[]) => {
  selectedDocIds.value = ids
  // 批量接口读的是 bulkDocDatasetId，不同步就会「点了删除但什么都没发生」
  bulkDocDatasetId.value = ids.length ? workspaceDatasetId.value : ''
}

const workspaceOpenDoc = (doc: KnowledgeDocument) => {
  const dataset = selectedDataset.value
  if (!dataset) return
  selectDocumentNode(doc, dataset)
}

const workspaceParseDoc = (doc: KnowledgeDocument) => {
  void parseSingleDocument(doc.id)
}

const workspaceMoveDoc = ({ docId, folderPath }: { docId: string; folderPath: string }) => {
  const dataset = selectedDataset.value
  if (!dataset) return
  void moveDocumentToFolder(dataset, docId, folderPath || null)
}

const workspaceCreateFolder = async ({ parentPath, name }: { parentPath: string; name: string }) => {
  const dataset = selectedDataset.value
  if (!dataset) return
  const folderPath = parentPath ? `${parentPath}/${name}` : name
  const structure = { ...(dataset.local_metadata?.extra_config?.folder_structure || {}) }
  if (structure[folderPath]) {
    showToast('同名文件夹已存在', 'warning')
    return
  }
  structure[folderPath] = []
  try {
    await saveFolderStructure(dataset, structure)
    showToast('文件夹已创建', 'success')
  } catch (err) {
    showToast('创建文件夹失败: ' + extractError(err), 'error')
  }
}

const workspaceRenameFolder = async ({ path: folderPath, name }: { path: string; name: string }) => {
  const dataset = selectedDataset.value
  if (!dataset) return
  const structure = { ...(dataset.local_metadata?.extra_config?.folder_structure || {}) }
  const parentPath = folderPath.includes('/') ? folderPath.slice(0, folderPath.lastIndexOf('/')) : ''
  const nextPath = parentPath ? `${parentPath}/${name}` : name
  if (nextPath === folderPath) return
  if (structure[nextPath]) {
    showToast('目标文件夹已存在', 'warning')
    return
  }
  // 重命名要级联改所有子路径，否则子文件夹会变成孤儿
  const next: Record<string, string[]> = {}
  for (const [key, ids] of Object.entries(structure)) {
    if (key === folderPath) {
      next[nextPath] = [...(ids || [])]
    } else if (key.startsWith(`${folderPath}/`)) {
      next[`${nextPath}${key.slice(folderPath.length)}`] = [...(ids || [])]
    } else {
      next[key] = [...(ids || [])]
    }
  }
  try {
    await saveFolderStructure(dataset, next)
    showToast('文件夹已重命名', 'success')
  } catch (err) {
    showToast('重命名失败: ' + extractError(err), 'error')
  }
}

const workspaceDeleteFolder = (folderPath: string) => {
  const dataset = selectedDataset.value
  if (!dataset) return
  removeFolder(dataset, folderPath)
}

const handleManualRefreshDocs = async () => {
  const dsId = selectedDataset.value?.ragflow_dataset_id || selectedDataset.value?.id
  if (!dsId) return
  refreshingDocs.value = true
  try {
    // 必须回源：文档全量列表在后端有 60s 缓存，不带 refresh 时点「同步」
    // 拿到的还是同一份旧快照，用户会以为按钮没反应
    await fetchDocumentsForDataset(dsId, { refresh: true })
    showToast('已刷新当前文档列表及状态', 'success')
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    refreshingDocs.value = false
  }
}

const reparsingDocId = ref('')
const handleReparseDocument = async (doc: any) => {
  if (!isEngineReady.value) {
    showToast('知识库引擎未连接，暂不能重新解析', 'warning')
    return
  }
  reparsingDocId.value = doc.id
  try {
    await axios.post(`/api/portal/ragflow/datasets/${selectedDatasetId.value}/documents/parse`, {
      ids: [doc.id]
    })
    showToast('已重新触发该文档的解析任务', 'success')
    parsingDocIds.value = { ...parsingDocIds.value, [doc.id]: true }
    await fetchDocumentsForDataset(selectedDatasetId.value)
  } catch (err) {
    showToast(extractError(err), 'error')
  } finally {
    reparsingDocId.value = ''
  }
}

onUnmounted(() => {
  // 置位后，正在 await 中的 poll 不会再把自己重新挂回定时器
  isUnmounted = true
  for (const dsId of datasetPollTimers.keys()) {
    stopDatasetPolling(dsId)
  }
})

// 运营分析页下钻：?dataset=<id> 直接定位到对应知识库
const applyDeepLinkFromQuery = () => {
  const targetDatasetId = String(route.query.dataset || '').trim()
  if (!targetDatasetId) return
  const dataset = datasets.value.find(
    (item) => (item.ragflow_dataset_id || item.id) === targetDatasetId
  )
  if (!dataset) return
  // 目标库可能是 TEAM 级/私有：左侧 Tab 若停在授权可见就根本看不到这个节点，
  // 表现为「右侧凭空选中了一个左侧不存在的库」。
  activeVisibility.value = visibilityOf(dataset)
  selectDatasetNode(dataset)
}

onMounted(async () => {
  await fetchRagFlowConfig()
  // 部门目录与知识库列表互不依赖：并行取，部门加载失败不影响列表可用
  await Promise.all([fetchDepartmentOptions(), fetchDatasets()])
  applyDeepLinkFromQuery()
})

// 标题区折叠：只收起副标题和上下留白，操作区一律保留——
// 折叠是为了把高度让给文档列表，不能顺手把「新建知识库」也藏起来。
const HERO_COLLAPSED_KEY = 'nanzi_knowledge_hero_collapsed'
// 默认折叠：这块卡占 100px 左右，多数时候只是路过；要看副标题点一下展开。
// 判断写成「不等于 '0'」而不是「等于 '1'」——没存过值时也要落到折叠态，
// 用户手动展开过才存 '0'。
const heroCollapsed = ref(localStorage.getItem(HERO_COLLAPSED_KEY) !== '0')
const toggleHeroCollapsed = () => {
  heroCollapsed.value = !heroCollapsed.value
  localStorage.setItem(HERO_COLLAPSED_KEY, heroCollapsed.value ? '1' : '0')
}

/**
 * 手机端概览统计条：四张 KPI 卡在手机上默认收成一行数字条，点开才铺成 2×2。
 *
 * 为什么默认收起：手机上四卡是 2×2 网格，占 190px 左右，而它承载的四个数字
 * 与概览头那行摘要完全重复；收起后首屏能多放 4 条知识库。
 * 记忆与 hero 折叠同口径——没存过值落在收起态，用户手动展开过才存 '1'。
 */
const MOBILE_STATS_OPEN_KEY = 'nanzi_knowledge_mobile_stats_open'
const mobileStatsOpen = ref(localStorage.getItem(MOBILE_STATS_OPEN_KEY) === '1')
const toggleMobileStats = () => {
  mobileStatsOpen.value = !mobileStatsOpen.value
  localStorage.setItem(MOBILE_STATS_OPEN_KEY, mobileStatsOpen.value ? '1' : '0')
}

/**
 * 手机端工具条「更多」面板：同步、全平台审计、帮助、显示指引都收进这一枚。
 * 桌面端这些仍各自锚在标题行 / 概览头，手机上并排会把图标挤成两行。
 */
const mobileToolbarMenuOpen = ref(false)

// 知识库 5 步全流程指引状态管理
const KNOWLEDGE_FLOW_GUIDE_DISMISSED_KEY = 'nanzi_knowledge_flow_guide_dismissed'
const showHelp = ref(false)
const activeHelpTab = ref<'flow' | 'chunking' | 'retrieval'>('flow')
const showKnowledgeFlowGuide = ref(localStorage.getItem(KNOWLEDGE_FLOW_GUIDE_DISMISSED_KEY) !== '1')

const closeKnowledgeFlowGuide = () => {
  showKnowledgeFlowGuide.value = false
}

const dismissKnowledgeFlowGuide = () => {
  showKnowledgeFlowGuide.value = false
  localStorage.setItem(KNOWLEDGE_FLOW_GUIDE_DISMISSED_KEY, '1')
  showToast('已设为不再提示流程指引，可在标题旁重新开启', 'info')
}

const restoreKnowledgeFlowGuide = () => {
  showKnowledgeFlowGuide.value = true
  localStorage.removeItem(KNOWLEDGE_FLOW_GUIDE_DISMISSED_KEY)
}

const handleFlowGuideAction = (type: 'create' | 'sync') => {
  if (type === 'create') {
    openCreate()
  } else if (type === 'sync') {
    if (!canEdit.value) {
      showToast('当前账号没有同步权限（需要知识库编辑权限）', 'warning')
      return
    }
    syncFromRagFlow()
  }
}
</script>

<template>
  <!-- 手机上纵向间距收到 12px：页面只剩「工具条 + 一张主卡」，24px 的缝会把它读成两个区域 -->
  <div class="space-y-3 md:space-y-6">
    <div
      v-if="!isKnowledgeEnabled"
      class="bg-amber-50 border border-amber-200 rounded-xl p-4 flex items-start gap-3 shadow-sm"
    >
      <div class="w-8 h-8 rounded-full bg-amber-100 flex items-center justify-center text-amber-600 border border-amber-200 shrink-0">
        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/></svg>
      </div>
      <div>
        <h4 class="text-sm font-bold text-amber-900">知识库功能未开启</h4>
        <p class="text-xs text-amber-700 mt-1">请在系统配置 → 知识库设置中开启「knowledge_base_enabled」开关后，再使用知识库管理与文档解析能力。</p>
      </div>
    </div>

    <!-- Header Section -->
    <!--
      手机端（<768px）整块不渲染，由下面的紧凑工具条取代：
      Dashboard 顶栏已经显示「知识库管理」，这里再摆一张大标题卡，等于把首屏 60px 送给一句重复文案。
      768px 起恢复原样——那时左栏与主区并排，页面确实需要一个标题锚点。
    -->
    <!-- base 里没有 gap-4：折叠态必须自己带上，否则 768–1023px 堆叠时两块会贴在一起（HEAD 是 gap-4） -->
    <div
      v-if="!isPhone"
      class="hero-surface flex flex-col justify-between bg-white rounded-2xl border border-gray-200/80 shadow-sm transition-all lg:flex-row lg:items-center lg:gap-4"
      :class="heroCollapsed ? 'gap-4 p-2.5 md:p-3' : 'gap-4 p-4 md:p-5'"
    >
      <!-- 书架剪影：贴着卡片下沿的一排书脊，只在视觉上交代「这里放的是知识库」 -->
      <HeroSilhouette variant="books" />
      <div class="relative z-10 flex min-w-0 flex-col gap-1">
        <div class="flex items-center gap-3">
          <h1
            class="font-bold text-gray-900 tracking-tight transition-all"
            :class="heroCollapsed ? 'text-lg' : 'text-2xl'"
          >
            知识库管理
          </h1>
          <button
            type="button"
            class="hidden sm:flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-800 dark:hover:text-gray-300 cursor-pointer"
            title="知识库设计规范与全流程指引"
            @click="showHelp = true"
          >
            <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093M12 17h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
          </button>
          <button
            v-if="!showKnowledgeFlowGuide"
            type="button"
            class="hidden sm:inline shrink-0 whitespace-nowrap text-xs font-medium text-gray-500 underline-offset-2 transition-colors hover:text-primary hover:underline cursor-pointer"
            title="重新展开知识库全流程指引"
            @click="restoreKnowledgeFlowGuide"
          >
            <span class="whitespace-nowrap">显示指引</span>
          </button>

          <!-- 引擎连接状态：正常态只留一个小圆点（hover 出地址 / Key），
               检测中、断连、功能关闭才补短文案——纯黄点没人知道出了什么事。
               它属于页面级运行前提，锚在标题行，不再占操作区那一行。 -->
          <div
            class="group relative ml-1 flex shrink-0 cursor-help items-center gap-1.5"
            tabindex="0"
            role="status"
            :aria-label="engineStatusAriaLabel"
          >
            <span
              class="inline-block h-2 w-2 shrink-0 rounded-full transition-colors"
              :class="{
                'animate-pulse bg-blue-500': isKnowledgeEnabled && engineStatus === 'checking',
                'bg-emerald-500': isKnowledgeEnabled && engineStatus === 'connected',
                'bg-amber-500': !isKnowledgeEnabled || engineStatus === 'disconnected'
              }"
            />
            <span
              v-if="engineStatusHint"
              class="whitespace-nowrap text-xs font-medium"
              :class="isKnowledgeEnabled && engineStatus === 'checking' ? 'text-primary' : 'text-amber-600'"
            >
              {{ engineStatusHint }}
            </span>

            <!-- 悬浮 Tooltip 提示引擎详细配置：正常态标题行只留点，完整信息放这里。
                 窄屏居中对齐，否则从标题右侧向右铺 224px 会顶出屏幕。 -->
            <span class="pointer-events-none absolute left-1/2 top-full z-50 mt-2 hidden w-56 -translate-x-1/2 rounded-lg bg-slate-900 p-2.5 text-left font-sans text-xs font-normal text-white shadow-xl group-hover:block group-focus-within:block sm:left-0 sm:translate-x-0">
              <div class="mb-1 border-b border-white/10 pb-1 font-medium">知识库引擎信息</div>
              <div class="break-all opacity-80">地址: {{ ragflowApiUrl }}</div>
              <div class="mt-1 opacity-80">
                API Key:
                <span v-if="ragflowConfig?.api_key_configured" class="text-emerald-400">已配置</span>
                <span v-else class="text-amber-400">未配置</span>
              </div>
            </span>
          </div>
          <!-- 折叠按钮独立于整卡点击：卡里有四个可点控件，整卡可点会互相抢事件 -->
          <button
            type="button"
            class="hidden sm:flex h-5 w-5 shrink-0 items-center justify-center rounded-md border border-gray-200 text-gray-400 transition-colors hover:border-primary/40 hover:text-primary cursor-pointer"
            :title="heroCollapsed ? '展开标题区' : '折叠标题区'"
            :aria-expanded="!heroCollapsed"
            @click="toggleHeroCollapsed"
          >
            <svg
              class="h-3.5 w-3.5 transition-transform duration-200"
              :class="{ 'rotate-180': heroCollapsed }"
              fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"
            >
              <path stroke-linecap="round" stroke-linejoin="round" d="M6 15l6-6 6 6" />
            </svg>
          </button>
        </div>
        <p v-if="!heroCollapsed" class="text-sm text-gray-500 mt-0.5">管理 RAGFlow 知识库、平台扩展元数据及一体化文档解析。</p>
      </div>
      <!--
        操作区：窄屏一行图标，lg 起恢复文字按钮。
        文字按钮并排会把中文挤成两三行，两行又占竖向空间，所以窄屏只留图标；
        图标按钮用 aria-label 保留语义。
        引擎状态已经移到标题行（正常态只留一个圆点），不在这里占位；
        同步按钮也不在这里：概览面板右上角已有同一个入口，两处并排纯属重复。
      -->
      <div class="relative z-10 flex shrink-0 items-center gap-2 lg:gap-3">
        <button
          type="button"
          class="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-gray-200 bg-white text-gray-600 transition-all hover:bg-gray-50 lg:h-auto lg:w-auto lg:px-4 lg:py-2"
          aria-label="刷新知识库列表"
          @click="fetchDatasets(true)"
        >
          <svg class="h-5 w-5 lg:hidden" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99" />
          </svg>
          <span class="hidden whitespace-nowrap text-sm font-medium lg:inline">刷新</span>
        </button>
        <button
          v-if="isAdmin"
          type="button"
          class="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-gray-200 bg-white text-gray-600 transition-all hover:bg-gray-50"
          aria-label="全平台审计"
          title="全平台审计：按人 / 动作 / 时间查所有库的操作记录"
          @click="openGlobalAudit"
        >
          <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751A11.959 11.959 0 0112 2.714z" />
          </svg>
        </button>
        <button
          v-if="canCreate"
          type="button"
          class="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary text-white shadow-sm transition-all hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50 lg:h-auto lg:w-auto lg:px-4 lg:py-2"
          aria-label="新建知识库"
          :disabled="!isEngineReady"
          @click="openCreate"
        >
          <svg class="h-5 w-5 lg:hidden" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4.5v15m7.5-7.5h-15" />
          </svg>
          <span class="hidden whitespace-nowrap text-sm font-medium lg:inline">新建知识库</span>
        </button>
      </div>
    </div>

    <!-- 知识库 5 步全流程指引横幅 -->
    <KnowledgeFlowGuideBanner
      v-if="showKnowledgeFlowGuide"
      :engine-status="engineStatus"
      :is-engine-ready="isEngineReady"
      :ragflow-api-url="ragflowApiUrl"
      @action="handleFlowGuideAction"
      @close="closeKnowledgeFlowGuide"
      @dismiss="dismissKnowledgeFlowGuide"
    />

    <!-- Error Banner -->
    <div v-if="errorMessage && showErrorBanner" class="relative rounded-2xl border border-amber-200 bg-amber-50 p-4 pr-10 text-sm text-amber-800 shadow-sm flex items-start gap-3">
      <svg class="w-5 h-5 text-amber-500 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
      </svg>
      <div>
        <div class="font-semibold text-amber-900">RAGFlow 服务连通性故障</div>
        <div class="mt-1 text-amber-800/90">{{ friendlyRagFlowError }}</div>
        <div class="mt-2 text-xs font-mono text-amber-700 bg-amber-100/50 p-2 rounded-lg">
          <div>连接地址: <a :href="ragflowApiUrl" target="_blank" rel="noopener noreferrer" :title="ragflowApiUrl" class="hover:underline truncate max-w-[200px] sm:max-w-[300px] inline-block align-bottom">{{ ragflowApiUrl }}</a></div>
          <div class="mt-0.5">错误日志: {{ errorMessage }}</div>
        </div>
      </div>
      <!-- 右上角操作区 -->
      <div class="absolute top-3.5 right-3.5 flex items-center gap-1">
        <button
          @click="retryAfterError"
          class="rounded-lg border border-amber-300 bg-white/70 px-2.5 py-1 text-xs font-semibold text-amber-700 hover:bg-amber-100 transition-colors"
          title="重新加载知识库列表"
        >
          重试
        </button>
        <button @click="showErrorBanner = false" class="p-1 text-amber-500 hover:text-amber-700 transition-colors" title="关闭">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>
    </div>

    <!--
      手机端（<768px）紧凑工具条。
      原来这里与上面一共三块——hero 标题卡、「当前知识库」切换条、概览头，
      加起来约 232px，承载的却是同一份 overviewStats 和同一组动作的重复陈列
      （标题两遍、库数与文档数两遍、新建入口两遍）。现在合成一条 50px 的工具条：
      左边是「当前视图 + 切换」，右边是刷新 / 更多 / 新建。
      左栏整块移进底部抽屉后，这里仍是唯一的显式切换入口。
    -->
    <div
      v-if="isPhone"
      class="relative flex items-center gap-2 rounded-2xl border border-gray-200/80 bg-white p-1.5 shadow-sm md:hidden"
    >
      <button
        type="button"
        class="flex min-w-0 flex-1 items-center gap-2 rounded-xl px-1.5 py-1 text-left transition-colors active:bg-gray-50"
        aria-label="切换知识库"
        @click="navCollapsed = false"
      >
        <span class="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary">
          <svg class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24" aria-hidden="true">
            <ellipse cx="12" cy="6.2" rx="7.6" ry="3" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 6.2v11.6c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3V6.2" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 12c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3" />
          </svg>
        </span>
        <span class="min-w-0 flex-1">
          <span class="flex items-center gap-1 text-[13px] font-bold text-gray-900">
            <span class="truncate">{{ mobileNavLabel }}</span>
            <svg class="h-3 w-3 shrink-0 text-gray-400" fill="none" stroke="currentColor" stroke-width="2.4" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" d="M19 9l-7 7-7-7" />
            </svg>
          </span>
          <span class="block truncate text-[10.5px] text-gray-400">{{ mobileNavSub }}</span>
        </span>
      </button>

      <div class="flex shrink-0 items-center gap-1.5">
        <!-- 刷新：引擎状态缩成右上角一个小点。桌面端那个圆点挂在标题行，手机端随 hero 一起收走了；
             断连时概览里的琥珀色提示条负责把话说清楚，这里只留「有没有连上」的一眼判断。 -->
        <button
          type="button"
          class="relative inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-gray-200 bg-white text-gray-600 transition-colors active:bg-gray-50"
          aria-label="刷新知识库列表"
          :title="`刷新知识库列表（${engineStatusAriaLabel}）`"
          @click="fetchDatasets(true)"
        >
          <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99" />
          </svg>
          <span
            class="pointer-events-none absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full ring-2 ring-white transition-colors"
            :class="{
              'animate-pulse bg-blue-500': isKnowledgeEnabled && engineStatus === 'checking',
              'bg-emerald-500': isKnowledgeEnabled && engineStatus === 'connected',
              'bg-amber-500': !isKnowledgeEnabled || engineStatus === 'disconnected'
            }"
          />
        </button>
        <!-- 更多：同步 / 全平台审计 / 帮助 / 显示指引。这些在桌面端各占一格，
             手机上并排会把图标挤成两行，收进面板才留得住一条单行工具条。 -->
        <button
          type="button"
          class="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-gray-200 bg-white text-gray-600 transition-colors active:bg-gray-50"
          aria-label="更多知识库操作"
          :aria-expanded="mobileToolbarMenuOpen ? 'true' : 'false'"
          @click="mobileToolbarMenuOpen = !mobileToolbarMenuOpen"
        >
          <svg class="h-4 w-4" fill="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="5" cy="12" r="1.8" />
            <circle cx="12" cy="12" r="1.8" />
            <circle cx="19" cy="12" r="1.8" />
          </svg>
        </button>
        <button
          v-if="canCreate"
          type="button"
          class="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary text-white shadow-sm transition-all hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
          aria-label="新建知识库"
          :disabled="!isEngineReady"
          @click="openCreate"
        >
          <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4.5v15m7.5-7.5h-15" />
          </svg>
        </button>
      </div>

      <!-- 面板外任意位置收起 -->
      <div v-if="mobileToolbarMenuOpen" class="fixed inset-0 z-30" @click="mobileToolbarMenuOpen = false"></div>
      <div
        v-if="mobileToolbarMenuOpen"
        class="absolute right-1.5 top-full z-40 mt-1.5 w-52 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-lg"
      >
        <button
          v-if="canEdit"
          type="button"
          class="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] font-medium text-gray-700 transition-colors active:bg-gray-50 disabled:opacity-50"
          :disabled="syncing"
          @click="mobileToolbarMenuOpen = false; syncFromRagFlow()"
        >
          <svg class="h-4 w-4 shrink-0 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99" />
          </svg>
          从 RAGFlow 同步
        </button>
        <button
          v-if="isAdmin"
          type="button"
          class="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] font-medium text-gray-700 transition-colors active:bg-gray-50"
          @click="mobileToolbarMenuOpen = false; openGlobalAudit()"
        >
          <svg class="h-4 w-4 shrink-0 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751A11.959 11.959 0 0112 2.714z" />
          </svg>
          全平台审计
        </button>
        <button
          type="button"
          class="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] font-medium text-gray-700 transition-colors active:bg-gray-50"
          @click="mobileToolbarMenuOpen = false; showHelp = true"
        >
          <svg class="h-4 w-4 shrink-0 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093M12 17h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
          知识库设计规范
        </button>
        <button
          v-if="!showKnowledgeFlowGuide"
          type="button"
          class="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] font-medium text-gray-700 transition-colors active:bg-gray-50"
          @click="mobileToolbarMenuOpen = false; restoreKnowledgeFlowGuide()"
        >
          <svg class="h-4 w-4 shrink-0 text-gray-400" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 6h16M4 12h10M4 18h13" />
          </svg>
          显示流程指引
        </button>
      </div>
    </div>

    <!-- Main Workspace Layout -->
    <!-- 导航与主区同属一张卡片：分开两张卡会在中间留出一道缝，视线被判成两个区域 -->
    <div class="relative flex flex-col lg:flex-row min-h-[calc(100vh-16rem)] items-stretch rounded-2xl border border-gray-200 bg-white shadow-sm overflow-hidden">
      
      <!-- Left Side: Knowledge base & Document tree navigation -->
      <!-- 手机端（<768px）抽屉遮罩与抽屉本体必须一起 Teleport 到 body：
           桌面端 :disabled="!isPhone" 保持原 DOM 位置（228px 左栏）零回归；
           手机端两者同处 body 根层叠上下文，z-[110] 抽屉稳压 z-[100] 遮罩，且不落入 Dashboard 触摸冒泡链。 -->
      <Teleport to="body" :disabled="!isPhone">
        <div
          v-if="isPhone && !navCollapsed"
          class="fixed inset-0 z-[100] bg-gray-900/45 backdrop-blur-[1px] md:hidden"
          @click="navCollapsed = true"
        ></div>
        <section
        v-show="!navCollapsed"
        class="flex-shrink-0 flex-col overflow-hidden"
        :class="isPhone
          ? 'fixed inset-x-0 bottom-0 z-[110] flex max-h-[86dvh] w-full rounded-t-2xl border-t border-gray-200 bg-white pb-[env(safe-area-inset-bottom)] shadow-2xl md:hidden'
          : 'flex w-full border-b border-gray-100 lg:w-[228px] lg:border-b-0 lg:border-r'"
      >
        <!-- 手机端抽屉头：把手 + 标题 + 关闭（桌面端左栏不需要） -->
        <div v-if="isPhone" class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-4 py-2.5">
          <span class="mx-auto h-1 w-9 rounded-full bg-gray-300"></span>
        </div>
        <div v-if="isPhone" class="flex shrink-0 items-center justify-between gap-2 border-b border-gray-100 px-4 pb-2.5">
          <span class="text-[13.5px] font-bold text-gray-900">选择知识库</span>
          <button
            type="button"
            class="rounded-lg bg-gray-100 px-3 py-1 text-[11.5px] font-semibold text-gray-600 transition-colors active:bg-gray-200"
            @click="navCollapsed = true"
          >关闭</button>
        </div>
        <!-- 引擎挂了但本地有上次快照：明确告诉用户"这是旧数据"，别让他以为库真的被删了 -->
        <div
          v-if="datasetsStale"
          class="mx-3 mt-3 rounded-xl bg-amber-50 border border-amber-200 px-3 py-2 text-[11px] text-amber-700 flex items-start gap-2"
        >
          <span class="shrink-0">⚠</span>
          <span class="flex-1 leading-relaxed">知识库引擎连接异常，当前展示的是上次成功获取的数据，可能不是最新。</span>
          <button type="button" class="shrink-0 font-semibold hover:underline" @click="fetchDatasets(true)">刷新</button>
        </div>
        <div class="p-4 border-b border-gray-100/80 bg-gray-50/50">
          <div class="mb-2 flex items-center justify-between px-0.5">
            <span class="text-[10.5px] font-bold uppercase tracking-wider text-gray-400 select-none">知识库</span>
            <button
              type="button"
              class="grid h-[22px] w-[22px] place-items-center rounded-md text-gray-400 transition-colors hover:bg-gray-200/60 hover:text-gray-600"
              title="收起导航"
              @click="navCollapsed = true"
            >
              <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M15 6l-6 6 6 6" />
              </svg>
            </button>
          </div>
          <!-- 搜索框 + 批量入口同一行：开关常驻但不占额外一行，点开才在树顶展开操作条 -->
          <div class="flex items-center gap-2">
            <div class="relative flex-1 min-w-0">
              <input
                v-model="searchQuery"
                type="search"
                placeholder="搜索知识库"
                class="w-full pl-9 pr-4 py-2 bg-white border border-gray-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary transition-all placeholder-gray-400"
              />
              <svg class="w-4 h-4 text-gray-400 absolute left-3 top-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
              </svg>
              <button v-if="searchQuery" class="absolute right-3 top-3 text-gray-400 hover:text-gray-600" @click="searchQuery = ''">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
            <button
              v-if="!isAdmin"
              type="button"
              class="shrink-0 px-2.5 py-2 rounded-xl border border-gray-200 bg-white text-[11px] font-semibold text-gray-500 hover:border-primary hover:text-primary transition-all flex items-center gap-1"
              title="发现：浏览你还没有权限的公共 / 部门知识库，直接申请访问"
              @click="openDiscover"
            >
              <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
              </svg>
              发现
            </button>
          </div>

          <!--
            配额条放在快捷视图之上：额度是"我还能建几个库"的前提，
            比入口更需要先看到。后端目前只回 owned_datasets 时才有上限，
            没有上限就只显示实际数量，不画一条永远不满的进度条。
          -->
          <div class="mt-3 rounded-lg bg-gray-50/80 px-2.5 py-2">
            <div class="flex items-center justify-between text-[11px]">
              <span class="text-gray-500">知识库配额</span>
              <span v-if="quotaLoading" class="h-3 w-9 animate-pulse rounded bg-gray-200" aria-hidden="true"></span>
              <span v-else class="font-semibold tabular-nums text-gray-700">
                <template v-if="ownedDatasetUsage !== null">
                  {{ ownedDatasetUsage }}<span v-if="ownedDatasetLimit" class="font-normal text-gray-400"> / {{ ownedDatasetLimit }}</span>
                </template>
                <span v-else class="font-normal text-gray-400" title="配额接口暂时不可用">—</span>
              </span>
            </div>
            <!-- 没有上限时也占住同样高度：否则加载完成后下面的入口会往上跳一截 -->
            <div class="mt-1.5 h-1 overflow-hidden rounded-full" :class="ownedDatasetLimit ? 'bg-gray-200/70' : 'bg-transparent'">
              <div
                v-if="ownedDatasetLimit && !quotaLoading"
                class="h-full rounded-full transition-all"
                :class="quotaBarTone"
                :style="{ width: `${ownedDatasetRatio * 100}%` }"
              ></div>
            </div>
          </div>

          <!-- 快捷视图：点标题可收起，长期只用部门树时能把这几行让出来 -->
          <div class="mt-3 space-y-0.5">
            <button
              type="button"
              class="flex w-full items-center gap-1 rounded-md px-2 pb-1 text-left text-[11px] font-semibold text-gray-400 transition-colors select-none hover:text-gray-600"
              :aria-expanded="!quickViewsCollapsed"
              @click="quickViewsCollapsed = !quickViewsCollapsed"
            >
              <svg
                class="h-3 w-3 shrink-0 transition-transform"
                :class="quickViewsCollapsed ? '' : 'rotate-90'"
                fill="none" stroke="currentColor" stroke-width="2.4" viewBox="0 0 24 24"
              >
                <path stroke-linecap="round" stroke-linejoin="round" d="M9 6l6 6-6 6" />
              </svg>
              快捷视图
            </button>
            <template v-if="!quickViewsCollapsed">
            <button
              type="button"
              class="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
              :class="isOverviewView ? 'bg-primary/10 font-semibold text-primary' : 'text-gray-700 hover:bg-gray-50'"
              @click="showOverview"
            >
              <svg class="h-4 w-4 shrink-0" :class="isOverviewView ? 'text-primary' : 'text-gray-400'" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                <rect x="3.5" y="3.5" width="7" height="7" rx="1.6" />
                <rect x="13.5" y="3.5" width="7" height="7" rx="1.6" />
                <rect x="3.5" y="13.5" width="7" height="7" rx="1.6" />
                <rect x="13.5" y="13.5" width="7" height="7" rx="1.6" />
              </svg>
              <span class="min-w-0 flex-1 truncate text-left">知识库概览</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
              :class="listScope === 'all' ? 'bg-primary/10 font-semibold text-primary' : 'text-gray-700 hover:bg-gray-50'"
              @click="openLibraryList('all')"
            >
              <svg class="h-4 w-4 shrink-0" :class="listScope === 'all' ? 'text-primary' : 'text-gray-400'" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M4 6.5A2.5 2.5 0 016.5 4H19v16H6.5A2.5 2.5 0 004 22V6.5z" />
                <path stroke-linecap="round" d="M8 8h7M8 12h7" />
              </svg>
              <span class="min-w-0 flex-1 truncate text-left">全部知识库</span>
              <span class="shrink-0 text-[11px] font-medium text-gray-400">{{ datasets.length }}</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
              :class="listScope === 'favorite' ? 'bg-primary/10 font-semibold text-primary' : 'text-gray-700 hover:bg-gray-50'"
              @click="openLibraryList('favorite')"
            >
              <svg class="h-4 w-4 shrink-0" :class="listScope === 'favorite' ? 'text-primary' : 'text-gray-400'" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M11.5 3.5l2.35 4.76 5.25.77-3.8 3.7.9 5.23-4.7-2.47-4.7 2.47.9-5.23-3.8-3.7 5.25-.77L11.5 3.5z" />
              </svg>
              <span class="min-w-0 flex-1 truncate text-left">我的收藏</span>
              <span class="shrink-0 text-[11px] font-medium text-gray-400">{{ favoriteCount }}</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
              :class="listScope === 'recent' ? 'bg-primary/10 font-semibold text-primary' : 'text-gray-700 hover:bg-gray-50'"
              @click="openLibraryList('recent')"
            >
              <svg class="h-4 w-4 shrink-0" :class="listScope === 'recent' ? 'text-primary' : 'text-gray-400'" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24">
                <circle cx="12" cy="12" r="8.5" />
                <path stroke-linecap="round" d="M12 7.5V12l3 1.8" />
              </svg>
              <span class="min-w-0 flex-1 truncate text-left">最近访问</span>
              <span class="shrink-0 text-[11px] font-medium text-gray-400">{{ recentCount }}</span>
            </button>
            </template>
          </div>

          <!-- 按范围：筛选下方部门树，样式做轻，不抢分组标题 -->
          <div class="mt-3">
            <div class="flex items-center justify-between px-2 pb-1 text-[11px] font-semibold text-gray-400 select-none">
              <span>按范围</span>
              <svg class="h-3 w-3 text-gray-300" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" d="M4 6h16M7 12h10M10 18h4" />
              </svg>
            </div>
            <div class="flex items-center gap-0.5 px-1 pb-1">
              <button
                v-for="tab in VISIBILITY_TABS"
                :key="tab.key"
                type="button"
                class="whitespace-nowrap rounded-md border-b-2 border-transparent px-1.5 py-1 text-[10.5px] font-semibold text-gray-400 transition-colors hover:bg-gray-50 hover:text-gray-600"
                :class="activeVisibility === tab.key ? '!border-primary text-primary' : ''"
                :title="tab.hint"
                @click="activeVisibility = tab.key"
              >
                {{ tab.label }}<span class="ml-0.5 text-[9.5px] font-normal text-gray-400">{{ visibilityTabCount(tab.key) }}</span>
              </button>
            </div>
          </div>
          <div v-if="searchDocLoading" class="mt-1.5 text-[11px] text-gray-400">正在检索文档名…</div>
        </div>

        <!-- Scrollable tree region -->
        <div class="flex-1 select-none overflow-y-auto px-2 py-2 space-y-0.5">

          <div v-if="loading" class="text-center text-gray-400 py-12 text-sm flex flex-col items-center gap-3">
            <span class="w-6 h-6 border-2 border-primary border-t-transparent rounded-full animate-spin"></span>
            <span>加载数据中...</span>
          </div>
          <div v-else-if="isSearchEmpty" class="text-center text-gray-400 py-12 text-sm italic flex flex-col items-center gap-3">
            <span>没有匹配「{{ searchQuery }}」的知识库</span>
            <!--
              搜索只在当前分类（授权可见/TEAM 级/个人私有）内进行：按 ID 搜索时，
              库若在别的分类里就会「查无此库」，不说清楚容易被误判成 ID 错了。
            -->
            <span class="text-[11px] text-gray-400 not-italic">
              当前只在「{{ visibilityOptionOf(activeVisibility).label }}」分类下搜索，可切换上方分类再试
            </span>
            <button type="button" class="text-xs font-semibold text-primary hover:underline" @click="searchQuery = ''">清除搜索条件</button>
          </div>
          <div v-else-if="deptDatasetGroups.length === 0" class="text-center text-gray-400 py-12 text-sm italic flex flex-col items-center gap-3">
            <span>{{ emptyVisibilityText }}</span>
            <div class="flex items-center gap-2">
              <button
                v-if="canCreate"
                type="button"
                class="px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary/90 transition-all"
                @click="openCreate"
              >
                新建知识库
              </button>
              <button
                v-if="!isAdmin"
                type="button"
                class="px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-semibold text-gray-600 hover:border-primary hover:text-primary transition-all"
                @click="openDiscover"
              >
                去发现已有的库
              </button>
            </div>
          </div>
          <div v-else class="space-y-0.5">
            <div v-for="group in deptDatasetGroups" :key="group.key" class="space-y-0.5">
              <!-- 部门分组头：仅 TEAM 级 tab 渲染，授权可见/个人私有 tab 是平铺列表 -->
              <div
                v-if="!group.isFlat && !isDeptGroupHidden(group)"
                class="group/dept flex h-9 items-center justify-between gap-1.5 rounded-md px-1.5 cursor-pointer select-none transition-colors hover:bg-gray-50 md:h-7"
                :class="group.isUnassigned ? 'text-gray-500' : 'text-gray-600'"
                :style="{ marginLeft: deptIndent(group.level) }"
                :title="group.isUnassigned
                  ? '未关联部门的库（含历史自由文本归属）'
                  : `业务归属部门：${group.label}`"
                @click="toggleDeptGroup(group)"
              >
                <div class="flex items-center gap-1.5 min-w-0 flex-1">
                  <svg
                    class="w-3 h-3 shrink-0 text-gray-400 transition-transform duration-200"
                    :class="{ '-rotate-90': isDeptGroupCollapsed(group) }"
                    fill="none" stroke="currentColor" viewBox="0 0 24 24"
                  >
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M19 9l-7 7-7-7" />
                  </svg>
                  <svg class="w-3.5 h-3.5 shrink-0" :class="group.isUnassigned ? 'text-gray-400' : 'text-primary'" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" />
                  </svg>
                  <span class="truncate text-[11.5px] font-semibold">{{ group.label }}</span>
                </div>
                <span
                  class="shrink-0 text-[10px] font-semibold tabular-nums"
                  :class="group.isUnassigned ? 'text-gray-400' : 'text-primary'"
                  :title="group.hasChildren ? `含下级部门共 ${group.totalCount} 个知识库` : `${group.totalCount} 个知识库`"
                >
                  {{ group.totalCount }}
                </span>
              </div>

              <!-- 库节点容器必须跟着部门层级缩进，否则子节点会跑到父部门头左边去 -->
              <div
                v-show="isDeptGroupOpen(group)"
                class="space-y-0.5"
                :class="group.isFlat ? '' : 'border-l border-gray-100 pl-2.5'"
                :style="group.isFlat ? undefined : { marginLeft: deptIndent(group.level, 6) }"
              >
                <div v-for="dataset in visibleGroupDatasets(group)" :key="dataset.ragflow_dataset_id || dataset.id">
              
              <!-- Dataset Node (Parent) -->
              <div
                class="group relative flex h-11 items-center justify-between gap-1.5 rounded-md px-1.5 cursor-pointer transition-colors md:h-7"
                :class="[
                  selectedType === 'dataset' && selectedId === (dataset.ragflow_dataset_id || dataset.id)
                    ? 'bg-primary/10 font-semibold text-primary'
                    : 'text-gray-700 hover:bg-gray-50'
                ]"
                @click="selectDatasetNode(dataset)"
                @contextmenu.prevent="openDatasetMenu($event, dataset)"
              >
                <div class="flex min-w-0 flex-1 items-center gap-1.5">
                  <!-- Toggle arrow -->
                  <button
                    class="shrink-0 rounded p-1.5 text-gray-400 transition-transform duration-200 hover:text-gray-600 md:p-0.5"
                    :class="{ 'rotate-90': expandedDatasetIds[dataset.ragflow_dataset_id || dataset.id] }"
                    @click.stop="selectDatasetNode(dataset)"
                  >
                    <svg class="h-3 w-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                    </svg>
                  </button>
                  <!-- 知识库专属图标（圆柱）：与「全部知识库」的书本、库内文件夹都区分开 -->
                  <svg class="h-3.5 w-3.5 shrink-0" :class="dataset.is_missing_in_ragflow ? 'text-amber-500' : 'text-primary'" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24">
                    <ellipse cx="12" cy="6.2" rx="7.6" ry="3" />
                    <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 6.2v11.6c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3V6.2" />
                    <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 12c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3" />
                  </svg>
                  <!-- Display name + creator -->
                  <div class="flex min-w-0 flex-1 items-center gap-1.5">
                      <span
                        class="truncate text-[12.5px]"
                        :class="dataset.is_missing_in_ragflow ? 'text-amber-600' : ''"
                      >{{ dataset.platform_name || dataset.name }}</span>
                  </div>
                </div>
                
                <!-- Indicators & Actions -->
                <div class="flex items-center gap-2 shrink-0 min-w-[24px] justify-end">
                  <!-- Display doc count -->
                  <span
                    v-if="!dataset.is_missing_in_ragflow"
                    class="shrink-0 text-[10px] font-semibold text-gray-400 tabular-nums transition-opacity group-hover:opacity-0"
                  >
                    {{ dataset.doc_count ?? dataset.document_count ?? 0 }}
                  </span>
                  <!-- 失联时右侧不重复标注：状态已常驻在名称旁，避免悬停时被按钮顶替 -->

                  <!-- 手机端（<768px）行末 ⋯：触屏没有右键，这是新建文件夹/编辑元数据/删除库的唯一入口 -->
                  <button
                    v-if="isPhone"
                    type="button"
                    class="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-gray-200 bg-white text-base font-bold leading-none text-gray-500 md:hidden"
                    :aria-label="`${dataset.platform_name || dataset.name} 的更多操作`"
                    @click.stop="openMobileDatasetMenu(dataset)"
                  >⋯</button>
                </div>
              </div>


                </div>

                <!--
                  分组内增量渲染：一个部门下有几百个库时，全渲染会把 DOM 撑到上千个节点。
                  树不做页码（翻页找部门很反直觉），而是「先给 6 个，再看 10 个」，
                  搜索时直接展开全部命中——那时列表已经足够短。
                -->
                <button
                  v-if="treeGroupRemaining(group) > 0"
                  type="button"
                  class="ml-1 flex h-6 w-full items-center gap-1 rounded-md px-2 text-[11px] text-gray-400 transition-colors hover:bg-gray-50 hover:text-primary"
                  @click="expandTreeGroup(group)"
                >
                  <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M12 5v14M5 12h14" />
                  </svg>
                  再显示 {{ Math.min(10, treeGroupRemaining(group)) }} 个
                  <span class="text-gray-300">（还剩 {{ treeGroupRemaining(group) }} 个）</span>
                </button>
              </div>
            </div>
          </div>
        </div>
        </section>
      </Teleport>

      <!-- 库节点右键菜单：树里不再挂悬停按钮 -->
      <div
        v-if="datasetMenu"
        class="fixed inset-0 z-40"
        @click="closeDatasetMenu"
        @contextmenu.prevent="closeDatasetMenu"
      ></div>
      <div
        v-if="datasetMenu"
        class="fixed z-50 w-44 overflow-hidden rounded-lg border border-gray-200 bg-white py-1 shadow-xl"
        :style="{ left: `${datasetMenu.x}px`, top: `${datasetMenu.y}px` }"
      >
        <button
          v-if="canEdit && canManageDataset(datasetMenu.dataset) && !datasetMenu.dataset.is_missing_in_ragflow"
          type="button"
          class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] text-gray-700 hover:bg-gray-50"
          @click="runDatasetMenu('folder')"
        >新建文件夹</button>
        <button
          v-if="canEdit && canManageDataset(datasetMenu.dataset) && !datasetMenu.dataset.is_missing_in_ragflow"
          type="button"
          class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] text-gray-700 hover:bg-gray-50"
          @click="runDatasetMenu('edit')"
        >编辑元数据</button>
        <button
          v-if="canDelete && canManageDataset(datasetMenu.dataset)"
          type="button"
          class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] text-red-600 hover:bg-red-50"
          @click="runDatasetMenu('delete')"
        >{{ datasetMenu.dataset.is_missing_in_ragflow ? '清理失效配置' : '删除知识库' }}</button>
      </div>

      <!--
        手机端（<768px）库节点操作抽屉：触屏没有右键，右键菜单里的三个动作在这里可达。
        鉴权条件与桌面右键菜单逐条对齐，避免移动端多出桌面上没有的入口。
      -->
      <Teleport to="body">
        <div
          v-if="mobileDatasetMenu"
          data-kb-dataset-menu
          class="fixed inset-0 z-[115] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
          @click.self="closeMobileDatasetMenu"
        >
          <div class="w-full max-h-[80dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl">
            <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300"></div>
            <div class="flex items-center justify-between gap-2 border-b border-gray-100 pb-2.5">
              <h4 class="min-w-0 flex-1 truncate text-sm font-bold text-gray-900">{{ mobileDatasetMenu.platform_name || mobileDatasetMenu.name }}</h4>
              <button
                type="button"
                class="shrink-0 rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600"
                @click="closeMobileDatasetMenu"
              >关闭</button>
            </div>
            <div class="divide-y divide-gray-100 text-sm font-medium">
              <button
                v-if="canEdit && canManageDataset(mobileDatasetMenu) && !mobileDatasetMenu.is_missing_in_ragflow"
                type="button"
                class="flex w-full items-center gap-2.5 py-3 text-left text-gray-800"
                @click="runMobileDatasetAction('folder')"
              >新建文件夹</button>
              <button
                v-if="canEdit && canManageDataset(mobileDatasetMenu) && !mobileDatasetMenu.is_missing_in_ragflow"
                type="button"
                class="flex w-full items-center gap-2.5 py-3 text-left text-gray-800"
                @click="runMobileDatasetAction('edit')"
              >编辑元数据</button>
              <button
                v-if="canManageDataset(mobileDatasetMenu)"
                type="button"
                class="flex w-full items-center gap-2.5 py-3 text-left text-gray-800"
                @click="openMobileDatasetReferences"
              >引用与授权</button>
              <button
                v-if="canDelete && canManageDataset(mobileDatasetMenu)"
                type="button"
                class="flex w-full items-center gap-2.5 py-3 text-left text-red-600"
                @click="runMobileDatasetAction('delete')"
              >{{ mobileDatasetMenu.is_missing_in_ragflow ? '清理失效配置' : '删除知识库' }}</button>
            </div>
          </div>
        </div>
      </Teleport>

      <!-- 折叠后主区吃满宽度，左上角留一个悬浮的展开按钮 -->
      <button
        v-if="navCollapsed && !isPhone"
        type="button"
        class="absolute left-3 top-3 z-20 grid h-[30px] w-[30px] place-items-center rounded-lg border border-gray-200 bg-white text-gray-500 shadow-sm transition-colors hover:border-primary/40 hover:text-primary"
        title="展开导航"
        @click="navCollapsed = false"
      >
        <svg class="h-[15px] w-[15px]" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" d="M9 6l6 6-6 6" />
        </svg>
      </button>

      <!-- Right Side: Workbench / Details panel -->
      <section
        class="flex flex-1 flex-col min-w-0"
        :class="isPhone ? 'p-3' : (navCollapsed ? 'p-6 pl-14' : 'p-6')"
      >
        
        <!-- Case 1: Knowledge base metadata details selected -->
        <div v-if="selectedDataset && selectedType !== null" class="flex flex-1 flex-col gap-2">
          <!--
            手机端（<768px）返回入口：面包屑那行只有 12px 灰字，单手操作时够不着也不好认，
            这里补一个显式的「‹ 返回列表」，与方案 A 原型一致（桌面端不渲染）。
          -->
          <button
            v-if="isPhone"
            type="button"
            class="inline-flex h-8 w-fit shrink-0 items-center gap-1 rounded-lg border border-gray-200 bg-gray-50 px-2.5 text-[12px] font-semibold text-gray-600 transition-colors active:bg-gray-100"
            @click="openLibraryList('all')"
          >‹ 返回列表</button>
          <!-- 面包屑：随时知道自己是从哪一层进来的，「全部知识库」可直接退回列表 -->
          <nav class="flex min-w-0 items-center gap-1.5 text-[12px] text-gray-400" aria-label="当前位置">
            <button
              type="button"
              class="shrink-0 transition-colors hover:text-primary"
              @click="openLibraryList('all')"
            >全部知识库</button>
            <template v-if="datasetOwnerLabel(selectedDataset)">
              <span class="shrink-0 text-gray-300">/</span>
              <span class="shrink-0 truncate max-w-[180px]">{{ datasetOwnerLabel(selectedDataset) }}</span>
            </template>
            <span class="shrink-0 text-gray-300">/</span>
            <span class="min-w-0 truncate font-semibold text-gray-700">{{ selectedDataset.platform_name || selectedDataset.name }}</span>
          </nav>

          <!--
            头部信息：可见范围/更新时间这类"一眼确认状态"的字段收进标题与右上角，
            其余元数据压成一行小字。原先 7 张等宽卡片要占掉三行高度，
            在右侧详情区里把真正的内容（文档列表）挤到首屏之外。
          -->
          <div class="border-b border-gray-100 pb-2.5">
            <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 flex-wrap">
                <h2 class="text-xl font-bold text-gray-900 truncate">{{ selectedDataset.platform_name || selectedDataset.name }}</h2>
                <span
                  class="shrink-0 px-2 py-0.5 rounded-full border text-[11px] font-semibold leading-normal cursor-default"
                  :class="visibilityBadgeClass(selectedDataset)"
                  :title="visibilityHint(selectedDataset)"
                >{{ visibilityLabel(selectedDataset) }}</span>
                <!-- 我的编辑权限：用户最关心的其实是「我能不能改」，不是策略本身 -->
                <span
                  class="shrink-0 cursor-default rounded-full border px-2 py-0.5 text-[11px] font-semibold leading-normal"
                  :class="selectedDatasetContentWritable
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-600'
                    : 'border-gray-200 bg-gray-50 text-gray-500'"
                  :title="contentWritableHint"
                >{{ selectedDatasetContentWritable ? '可编辑' : '只读' }}</span>
                <HoverTip
                  v-if="selectedDataset.is_missing_in_ragflow"
                  :text="MISSING_DATASET_HINT"
                  :width="320"
                >
                  <span class="shrink-0 px-2 py-0.5 rounded-full bg-amber-100 text-amber-700 text-xs font-semibold cursor-help select-none">
                    RAGFlow 侧已失联
                  </span>
                </HoverTip>
              </div>

            </div>

            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                class="flex items-center gap-1.5 rounded-lg border border-gray-200 px-3 py-1.5 text-[12.5px] font-medium text-gray-600 transition-colors hover:bg-gray-50"
                @click="openLibDrawer('settings')"
              >
                <svg class="h-3.5 w-3.5 text-gray-400" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M4 6h16M4 12h10M4 18h7" />
                </svg>
                库信息
              </button>
              <button
                type="button"
                class="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors disabled:opacity-50"
                :class="selectedDataset.is_favorited
                  ? 'border-amber-200 bg-amber-50 text-amber-700'
                  : 'border-gray-200 text-gray-600 hover:bg-gray-50'"
                :title="selectedDataset.is_favorited ? '从「我的收藏」移除' : '加入「我的收藏」，方便下次直接进入'"
                :disabled="favoriteBusy"
                @click="toggleFavorite(selectedDataset)"
              >
                <svg
                  class="h-3.5 w-3.5"
                  :class="selectedDataset.is_favorited ? 'text-amber-500' : 'text-gray-400'"
                  :fill="selectedDataset.is_favorited ? 'currentColor' : 'none'"
                  stroke="currentColor"
                  stroke-width="1.8"
                  viewBox="0 0 24 24"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" d="M11.5 3.5l2.35 4.76 5.25.77-3.8 3.7.9 5.23-4.7-2.47-4.7 2.47.9-5.23-3.8-3.7 5.25-.77L11.5 3.5z" />
                </svg>
                {{ selectedDataset.is_favorited ? '取消收藏' : '收藏' }}
              </button>
              <button
                type="button"
                class="flex items-center gap-1.5 rounded-lg border border-gray-200 px-3 py-1.5 text-[12.5px] font-medium text-gray-600 transition-colors hover:bg-gray-50 disabled:opacity-50"
                title="重新拉取该库的文档与解析状态"
                :disabled="refreshingDocs"
                @click="handleManualRefreshDocs"
              >
                <svg class="h-3.5 w-3.5 text-gray-400" :class="{ 'animate-spin': refreshingDocs }" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M16.023 9.348h4.992M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99" />
                </svg>
                同步
              </button>
              <button
                v-if="canUpload && !isReadOnlyDataset(selectedDataset)"
                type="button"
                class="flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-[12.5px] font-semibold text-white transition-colors hover:bg-primary/90"
                @click="openLibDrawer('settings')"
              >
                <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5" />
                  <path stroke-linecap="round" d="M4.5 15v3.5A1.5 1.5 0 006 20h12a1.5 1.5 0 001.5-1.5V15" />
                </svg>
                上传文档
              </button>
              <div class="relative">
                <button
                  type="button"
                  class="rounded-lg border border-gray-200 px-2 py-1.5 text-gray-500 transition-colors hover:bg-gray-50"
                  title="更多操作"
                  @click="libMoreOpen = !libMoreOpen"
                >
                  <svg class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                    <circle cx="6" cy="12" r="1.4" fill="currentColor" stroke="none" />
                    <circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none" />
                    <circle cx="18" cy="12" r="1.4" fill="currentColor" stroke="none" />
                  </svg>
                </button>
                <div v-if="libMoreOpen" class="fixed inset-0 z-20" @click="libMoreOpen = false"></div>
                <div
                  v-if="libMoreOpen"
                  class="absolute right-0 top-full z-30 mt-1.5 w-36 overflow-hidden rounded-lg border border-gray-200 bg-white py-1 shadow-lg"
                >
                  <button
                    v-if="canEdit && canManageDataset(selectedDataset)"
                    type="button"
                    class="block w-full px-3 py-1.5 text-left text-[12px] text-gray-700 hover:bg-gray-50"
                    @click="libMoreOpen = false; openEdit(selectedDataset)"
                  >编辑元数据</button>
                  <button
                    v-if="canTransferOwner(selectedDataset)"
                    type="button"
                    class="block w-full px-3 py-1.5 text-left text-[12px] text-gray-700 hover:bg-gray-50"
                    @click="libMoreOpen = false; openTransferOwner(selectedDataset)"
                  >转移负责人</button>
                  <button
                    type="button"
                    class="block w-full px-3 py-1.5 text-left text-[12px] text-gray-700 hover:bg-gray-50"
                    @click="libMoreOpen = false; openDatasetReferences()"
                  >引用与授权</button>
                  <button
                    v-if="canDelete && canManageDataset(selectedDataset)"
                    type="button"
                    class="block w-full px-3 py-1.5 text-left text-[12px] text-red-600 hover:bg-red-50"
                    @click="libMoreOpen = false; triggerDeleteDataset(selectedDataset)"
                  >{{ selectedDataset.is_missing_in_ragflow ? '清理失效配置' : '删除知识库' }}</button>
                </div>
              </div>
            </div>
            </div>
            <div v-if="selectedDataset.platform_description || selectedDataset.description" class="mt-2.5 pl-3.5 border-l-[3px] border-primary bg-gray-50/80 py-2 pr-4 rounded-r-xl">
              <p class="text-sm text-gray-600 leading-relaxed italic">
                "{{ selectedDataset.platform_description || selectedDataset.description }}"
              </p>
            </div>
            <p v-else class="text-xs text-gray-400 italic mt-2 select-none">暂无对该知识库的描述说明</p>

            <!-- 元信息条：创建人 · 切片 · 归属部门 · ID（可复制） -->
            <div class="mt-2.5 flex flex-wrap items-center gap-x-3.5 gap-y-1.5 text-xs text-gray-500">
              <span>{{ selectedDataset.doc_count ?? selectedDataset.document_count ?? 0 }} 份文档</span>
              <span class="text-gray-300">·</span>
              <span>{{ datasetFolderCount }} 个文件夹</span>
              <span class="text-gray-300">·</span>
              <span>{{ (selectedDataset.chunk_count ?? 0).toLocaleString() }} 个切片</span>
              <span class="text-gray-300">·</span>
              <span>更新于 {{ formatTime(selectedDataset.update_time || selectedDataset.updated_at) }}</span>
              <span class="text-gray-300">·</span>
              <!-- 转移入口只放「更多」菜单里：头部这行是只读信息，不再挂操作 -->
              <span class="inline-flex items-center gap-1">
                负责人
                <span class="font-medium text-gray-700">{{ datasetOwnerUserLabel(selectedDataset) }}</span>
              </span>
              <!-- 文档配额：以前只藏在「库信息」抽屉里，快满时来不及反应 -->
              <span
                class="inline-flex items-center gap-1.5 w-full sm:ml-auto sm:w-auto"
                :title="datasetQuota?.documents?.limit
                  ? `这个库已用 ${datasetQuota.documents.used ?? 0} 篇，上限 ${datasetQuota.documents.limit} 篇`
                  : '文档配额暂时读不到'"
              >
                <span>文档配额</span>
                <span class="font-semibold tabular-nums" :class="datasetQuota?.documents?.limit ? docQuotaTone.split(' ')[1] : 'text-gray-300'">
                  {{ datasetQuota?.documents?.used ?? '—' }}
                  <span class="font-normal text-gray-300">/</span>
                  {{ datasetQuota?.documents?.limit ?? '不限' }}
                </span>
                <span class="h-1 w-16 shrink-0 overflow-hidden rounded-full bg-gray-200/70">
                  <span
                    class="block h-full rounded-full transition-all"
                    :class="docQuotaTone.split(' ')[0]"
                    :style="{ width: `${Math.round(docQuotaRatio * 100)}%` }"
                  ></span>
                </span>
              </span>
            </div>
          </div>

            <!-- 给工作区一个明确的高度区间（仅桌面生效）：手机端走自然流，避免小屏/横屏下列表被压成 0 高 -->
            <div class="flex flex-1 flex-col min-h-0 md:max-h-[calc(100vh-19rem)] md:min-h-[460px]">
            <DocWorkspace
              ref="workspaceRef"
              :docs="workspaceDocs"
              :folder-structure="workspaceFolderStructure"
              :loading="workspaceDocsLoading"
              :can-manage="workspaceCanManage"
              :can-parse="canParse"
              :can-delete-doc="canDeleteDocument && !isReadOnlyDataset(selectedDataset)"
              :selected-ids="selectedDocIds"
              :active-id="selectedDocument?.id ?? null"
              :root-key="workspaceDatasetId"
              :total="docTotal"
              :all-total="docAllTotal"
              :page="docPage"
              :page-size="docPageSize"
              :page-sizes="DOC_PAGE_SIZES"
              :keyword="docKeyword"
              :status="docStatus"
              :sort="docSort"
              :folder="docFolder"
              :status-counts="docStatusCounts"
              :folder-counts="docFolderCounts"
              @open-doc="workspaceOpenDoc"
              @parse-doc="workspaceParseDoc"
              @delete-doc="deletingDocument = $event"
              @move-doc="workspaceMoveDoc"
              @create-folder="workspaceCreateFolder"
              @rename-folder="workspaceRenameFolder"
              @delete-folder="workspaceDeleteFolder"
              @update:selected-ids="workspaceUpdateSelection"
              @update:page="onDocPageChange"
              @update:page-size="onDocPageSizeChange"
              @update:keyword="onDocKeywordInput"
              @update:status="onDocStatusChange"
              @update:sort="onDocSortChange"
              @update:folder="onDocFolderChange"
              @bulk-parse="bulkParseDocuments()"
              @bulk-delete="bulkDeleteDocuments()"
              @bulk-move="showToast('拖动文件到下方文件夹标签即可批量移动', 'warning')"
              :bulk-enabled-busy="bulkEnabledBusy"
              @bulk-toggle-enabled="bulkToggleDocEnabled"
            />
            </div>

        </div>


        <!--
          Case 2: 库列表（全部 / 我的收藏 / 最近访问）
          只看不点：行点进去就是该库的工作台，和左栏点库同一条路径。
        -->
        <div v-else-if="listScope" class="flex-1 flex flex-col min-h-0">
          <div class="pb-4 border-b border-gray-100">
            <h2 class="text-lg font-bold text-gray-900">{{ libraryListTitle }}</h2>
            <p class="mt-1 text-xs text-gray-500">{{ libraryListSubtitle }}</p>
          </div>

          <!-- 过滤条件：搜索 + 可见范围，都在列表页就地生效 -->
          <div class="mt-3 flex flex-wrap items-center gap-2">
            <div class="relative min-w-[180px] flex-1">
              <input
                :value="libraryQuery"
                type="search"
                placeholder="搜索知识库名称 / 负责人 / ID"
                class="w-full rounded-lg border border-gray-200 bg-white py-1.5 pl-8 pr-3 text-[12px] placeholder-gray-400 transition-all focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                @input="onLibraryQueryInput(($event.target as HTMLInputElement).value)"
              />
              <svg class="absolute left-2.5 top-2 h-3.5 w-3.5 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
              </svg>
            </div>
            <select
              :value="libraryScope"
              class="rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-[12px] text-gray-600 focus:border-primary focus:outline-none"
              aria-label="可见范围"
              @change="onLibraryScopeChange"
            >
              <option value="all">全部范围</option>
              <option v-for="tab in VISIBILITY_TABS" :key="tab.key" :value="tab.key">{{ tab.label }}</option>
              <option value="missing">仅失联库</option>
            </select>
            <select
              :value="librarySort"
              class="rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-[12px] text-gray-600 focus:border-primary focus:outline-none"
              aria-label="排序方式"
              @change="onLibrarySortChange"
            >
              <option v-for="option in LIBRARY_SORT_OPTIONS" :key="option.key" :value="option.key">{{ option.label }}</option>
            </select>
            <div class="hidden shrink-0 items-center rounded-lg bg-gray-100 p-0.5 md:flex" role="tablist" aria-label="视图切换">
              <button
                v-for="option in LIBRARY_VIEW_OPTIONS"
                :key="option.key"
                type="button"
                class="flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors"
                :class="libraryView === option.key ? 'bg-white text-primary shadow-sm' : 'text-gray-500 hover:text-gray-700'"
                :aria-selected="libraryView === option.key"
                role="tab"
                @click="libraryView = option.key"
              >
                <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" :d="option.icon" />
                </svg>
                {{ option.label }}
              </button>
            </div>
            <!--
              批量删除只在列表视图出现：勾选入口（行首 checkbox）也只在那有。
              卡片视图里看不到「哪几个被选中」却摆着一个「批量删除（3）」，是误删风险
              （手机强制卡片流，这条尤其重要）。
            -->
            <button
              v-if="librarySelectedCount && canDelete && effectiveLibraryView === 'list'"
              type="button"
              class="rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] font-semibold text-red-600 hover:bg-red-100 disabled:opacity-50"
              :disabled="bulkWorking"
              @click="pendingBulkDelete = [...selectedDatasetIds]"
            >批量删除（{{ librarySelectedCount }}）</button>
            <button
              v-if="librarySelectedCount && effectiveLibraryView === 'list'"
              type="button"
              class="text-[11px] text-gray-500 hover:text-gray-700"
              @click="selectedDatasetIds = []"
            >清空</button>
          </div>

          <div
            v-if="libraryLoading && !libraryRows.length"
            class="flex flex-1 items-center justify-center text-sm text-gray-400"
          >正在加载知识库列表…</div>

          <div
            v-else-if="!libraryRows.length"
            class="flex flex-1 flex-col items-center justify-center gap-1.5 text-center"
          >
            <p class="text-sm text-gray-400">{{ libraryListEmpty }}</p>
            <p v-if="libraryQuery.trim() || libraryScope !== 'all'" class="text-xs text-gray-300">
              换个关键词，或把可见范围切回「全部范围」
            </p>
          </div>

          <div v-else-if="effectiveLibraryView === 'list'" class="mt-3 flex-1 overflow-x-auto overflow-y-auto">
            <div class="grid h-8 grid-cols-[18px_24px_minmax(0,1fr)_88px_48px_52px_62px_78px_72px_88px_16px] items-center gap-x-2.5 rounded-lg bg-gray-50 px-3 text-[11px] font-semibold text-gray-400">
              <input
                type="checkbox"
                class="h-3.5 w-3.5 rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="libraryAllSelected"
                :disabled="!librarySelectableRows.length"
                :title="libraryAllSelected ? '取消全选（当前页）' : `全选当前页 ${librarySelectableRows.length} 个可管理的库`"
                @change="toggleLibrarySelectAll"
              />
              <span></span>
              <span>名称</span>
              <span>可见范围</span>
              <span>文档</span>
              <span>引用</span>
              <span>授权</span>
              <span>编辑权限</span>
              <span>负责人</span>
              <span>更新时间</span>
            </div>
            <div
              v-for="ds in libraryRows"
              :key="ds.ragflow_dataset_id || ds.id"
              class="grid w-full cursor-pointer grid-cols-[18px_24px_minmax(0,1fr)_88px_48px_52px_62px_78px_72px_88px_16px] items-center gap-x-2.5 border-b border-gray-100 px-3 h-11 text-left transition-colors hover:bg-gray-50"
              @click="selectDatasetNode(ds)"
            >
              <input
                type="checkbox"
                class="h-3.5 w-3.5 rounded border-gray-300 text-primary focus:ring-primary/30 disabled:opacity-40"
                :checked="selectedDatasetIds.includes(libraryRowId(ds))"
                :disabled="!canManageDataset(ds)"
                :title="canManageDataset(ds) ? '选中后可批量删除' : '没有管理权限，不能批量操作'"
                @click.stop
                @change="toggleDatasetSelection(ds)"
              />
              <span class="text-primary">
                <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24">
                  <ellipse cx="12" cy="6.2" rx="7.6" ry="3" />
                  <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 6.2v11.6c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3V6.2" />
                  <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 12c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3" />
                </svg>
              </span>
              <span class="flex min-w-0 items-center gap-1.5">
                <span class="truncate text-[13px] font-medium" :class="ds.is_missing_in_ragflow ? 'text-amber-600' : 'text-gray-800'">{{ ds.platform_name || ds.name }}</span>
                <span
                  v-if="ds.is_missing_in_ragflow"
                  class="shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700"
                  :title="MISSING_DATASET_HINT"
                >失联</span>
              </span>
              <span>
                <span
                  class="inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold"
                  :class="visibilityBadgeClass(ds)"
                  :title="visibilityHint(ds)"
                >{{ visibilityLabel(ds) }}</span>
              </span>
              <span class="text-[11px] text-gray-500 tabular-nums">{{ docCountOf(ds) }}</span>
              <span class="text-[11px] tabular-nums" :class="(ds.agent_ref_count ?? 0) ? 'text-gray-500' : 'text-gray-300'" :title="libraryRefHint(ds)">
                {{ (ds.agent_ref_count ?? 0) || '—' }}
              </span>
              <button
                v-if="canManageDataset(ds)"
                type="button"
                class="group/auth inline-flex max-w-full items-center gap-0.5 rounded px-1 py-0.5 text-[11px] tabular-nums transition-colors hover:bg-primary/5 hover:text-primary"
                :class="(ds.grant_user_count ?? 0) || (ds.grant_role_count ?? 0) ? 'text-gray-500' : 'text-gray-300'"
                :title="`${libraryGrantHint(ds)}；点击分配授权成员`"
                @click.stop="openDatasetReferencesFor(ds)"
              >
                <span class="truncate">{{ libraryGrantText(ds) }}</span>
                <svg class="h-2.5 w-2.5 shrink-0 opacity-0 transition-opacity group-hover/auth:opacity-100" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2" stroke-linecap="round" />
                  <circle cx="9" cy="7" r="4" />
                  <path d="M19 8v6M22 11h-6" stroke-linecap="round" />
                </svg>
              </button>
              <span
                v-else
                class="truncate text-[11px] tabular-nums"
                :class="(ds.grant_user_count ?? 0) || (ds.grant_role_count ?? 0) ? 'text-gray-500' : 'text-gray-300'"
                :title="libraryGrantHint(ds)"
              >{{ libraryGrantText(ds) }}</span>
              <button
                type="button"
                class="group/edit inline-flex max-w-full items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold transition-colors disabled:cursor-default"
                :class="[
                  editPolicyOf(ds).mode === 'readonly'
                    ? 'border-gray-200 bg-white text-gray-500'
                    : 'border-primary/30 bg-primary/10 text-primary',
                  canConfigureEditPolicy(ds) ? 'hover:border-primary/50 hover:bg-primary/5' : '',
                ]"
                :disabled="!canConfigureEditPolicy(ds)"
                :title="canConfigureEditPolicy(ds) ? '点击设置编辑权限范围' : editPolicyHint(ds)"
                @click.stop="canConfigureEditPolicy(ds) ? openEditPolicyDialog(ds) : undefined"
              >
                <span class="truncate">{{ editPolicyLabel(ds) }}</span>
                <!-- 只有有权限时才显示笔图标：它是「这里可以点」的信号，不是装饰 -->
                <svg
                  v-if="canConfigureEditPolicy(ds)"
                  class="h-2.5 w-2.5 shrink-0 opacity-0 transition-opacity group-hover/edit:opacity-100 group-hover/edit:text-primary"
                  viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
                >
                  <path d="M12 20h9" stroke-linecap="round" />
                  <path d="M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
              </button>
              <span class="truncate text-[11px] text-gray-500">{{ libraryOwnerOf(ds) }}</span>
              <span class="text-[11px] text-gray-500 tabular-nums">{{ libraryUpdatedAtOf(ds) }}</span>
              <svg class="h-3 w-3 text-gray-300" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M9 6l6 6-6 6" />
              </svg>
            </div>
          </div>

          <!-- 卡片视图：同样的数据换一种扫读方式，点卡片等价于点行 -->
          <div v-else class="mt-3 grid flex-1 content-start gap-3 overflow-y-auto pb-2 grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            <div
              v-for="ds in libraryRows"
              :key="libraryRowId(ds)"
              class="group relative flex flex-col rounded-xl border border-gray-200 bg-white transition-all hover:border-primary/40 hover:shadow-sm"
            >
              <button
                type="button"
                class="flex flex-1 flex-col p-3 text-left"
                @click="selectDatasetNode(ds)"
              >
              <div class="flex min-w-0 items-center gap-1.5 max-md:pr-9">
                <span class="shrink-0 text-primary">
                  <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24">
                    <ellipse cx="12" cy="6.2" rx="7.6" ry="3" />
                    <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 6.2v11.6c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3V6.2" />
                    <path stroke-linecap="round" stroke-linejoin="round" d="M4.4 12c0 1.66 3.4 3 7.6 3s7.6-1.34 7.6-3" />
                  </svg>
                </span>
                <span class="truncate text-[13px] font-medium" :class="ds.is_missing_in_ragflow ? 'text-amber-600' : 'text-gray-800'">{{ ds.platform_name || ds.name }}</span>
                <span
                  v-if="ds.is_missing_in_ragflow"
                  class="shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700"
                  :title="MISSING_DATASET_HINT"
                >失联</span>
                <span
                  class="ml-auto shrink-0 inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold"
                  :class="visibilityBadgeClass(ds)"
                  :title="visibilityHint(ds)"
                >{{ visibilityLabel(ds) }}</span>
              </div>
              <p class="mt-1.5 min-h-[34px] text-[11.5px] leading-relaxed text-gray-400 line-clamp-2">{{ libraryDescOf(ds) }}</p>
              <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-gray-400">
                <span><b class="font-semibold text-gray-600 tabular-nums">{{ docCountOf(ds) }}</b> 文档</span>
                <span :title="libraryRefHint(ds)"><b class="font-semibold text-gray-600 tabular-nums">{{ (ds.agent_ref_count ?? 0) || '—' }}</b> 引用</span>
                <span
                  :title="canManageDataset(ds) ? `${libraryGrantHint(ds)}；点击分配授权成员` : libraryGrantHint(ds)"
                  :class="canManageDataset(ds) ? 'cursor-pointer underline decoration-dotted underline-offset-2 hover:text-primary' : ''"
                  :role="canManageDataset(ds) ? 'button' : undefined"
                  :tabindex="canManageDataset(ds) ? 0 : undefined"
                  @click.stop="openDatasetReferencesFor(ds)"
                  @keydown.enter.stop="openDatasetReferencesFor(ds)"
                ><b class="font-semibold text-gray-600 tabular-nums">{{ libraryGrantText(ds) }}</b> 授权</span>
                <!-- 卡片本身是 <button>，这里只能用 span：HTML 不允许 button 套 button。
                     有权限时给下划线 + hover 变蓝，和行视图的笔图标表达同一件事 -->
                <span
                  role="button"
                  tabindex="0"
                  class="inline-flex items-center gap-0.5"
                  :class="canConfigureEditPolicy(ds)
                    ? 'cursor-pointer underline decoration-dotted underline-offset-2 hover:text-primary'
                    : ''"
                  :title="canConfigureEditPolicy(ds) ? '点击设置编辑权限范围' : editPolicyHint(ds)"
                  @click.stop="canConfigureEditPolicy(ds) ? openEditPolicyDialog(ds) : undefined"
                  @keydown.enter.stop="canConfigureEditPolicy(ds) ? openEditPolicyDialog(ds) : undefined"
                >{{ editPolicyLabel(ds) }}</span>
              </div>
              <div class="mt-2 flex items-center gap-1.5 border-t border-dashed border-gray-100 pt-2 text-[10.5px] text-gray-400">
                <span class="truncate">{{ libraryOwnerOf(ds) }}</span>
                <span class="text-gray-300">·</span>
                <span class="shrink-0">{{ libraryUpdatedAtOf(ds) }}</span>
              </div>
              </button>
              <!--
                手机端（<768px）卡片右上 ⋯：卡片主体本身就是一个 button，
                这里必须是并列的第二个 button——把可点元素嵌进 button 是不合法的 HTML，
                键盘 Space 也不会触发，屏幕阅读器还会读出嵌套按钮。
              -->
              <button
                v-if="isPhone"
                type="button"
                class="absolute right-2.5 top-2.5 grid h-8 w-8 place-items-center rounded-lg border border-gray-200 bg-white text-base font-bold leading-none text-gray-500 transition-colors active:bg-gray-100"
                :aria-label="`${ds.platform_name || ds.name} 的更多操作`"
                @click.stop="openMobileDatasetMenu(ds)"
              >⋯</button>
            </div>
          </div>

          <!--
            分页条常驻底部：翻页要能随时点，不该跟着列表一起滚走。
            「全选」只作用于当前页，跨页勾选保留并在右侧写明数量。
          -->
          <PaginationBar
            v-if="libraryRows.length"
            :total="libraryTotal"
            :page="libraryPage"
            :page-size="libraryPageSize"
            :page-sizes="LIBRARY_PAGE_SIZES"
            unit="个知识库"
            :note="librarySelectedCount ? `已选 ${librarySelectedCount} 个（跨页保留）` : ''"
            @update:page="onLibraryPageChange"
            @update:page-size="onLibraryPageSizeChange"
          />
        </div>

        <!--
          Case 3: 概览（默认态）
          进来先看「我有什么、哪里不对」，点左侧某个库才进详情。
          这里所有数字都来自列表接口已返回的字段，不额外请求。
        -->
        <div v-else class="flex-1 flex flex-col min-h-0">
          <!--
            概览头（标题 + 统计行 + 新建/同步）：手机上整块不渲染。
            标题由工具条承担，统计数字由下面的数字条承担，新建在工具条、同步在「更多」——
            这三样在手机首屏各占一次重复，加起来 96px。
          -->
          <div v-if="!isPhone" class="flex flex-wrap items-start justify-between gap-3 pb-4 border-b border-gray-100">
            <div class="min-w-0">
              <h2 class="text-lg font-bold text-gray-900">知识库概览</h2>
              <div class="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-gray-500">
                <span>当前可见范围 <strong class="text-gray-700">{{ overviewStats.total }}</strong> 个知识库</span>
                <span class="text-gray-300">·</span>
                <span>{{ overviewStats.totalDocs.toLocaleString() }} 篇文档</span>
                <span class="text-gray-300">·</span>
                <span>最近更新 {{ overviewStats.latestText }}</span>
              </div>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <button
                v-if="canCreate"
                type="button"
                class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary/90 transition-all"
                @click="openCreate"
              >新建知识库</button>
              <button
                v-if="canEdit"
                type="button"
                class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-semibold text-gray-600 hover:border-primary hover:text-primary transition-all disabled:opacity-50"
                :disabled="syncing"
                @click="syncFromRagFlow"
              >从 RAGFlow 同步</button>
            </div>
          </div>

          <!-- 引擎断开时概览读的是缓存，必须说清楚，否则会让人以为数据是新的 -->
          <div
            v-if="engineStatus !== 'connected'"
            class="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-800"
          >
            知识库引擎当前未连接，{{ engineStatus === 'checking' ? '正在检查连接状态' : '下列数字来自上一次成功拉取的缓存' }}。
          </div>

          <!-- 一个库都没有：先引导建库，别摆一排 0 -->
          <div v-if="overviewStats.total === 0" class="flex-1 flex flex-col items-center justify-center text-center gap-3 py-16">
            <div class="w-14 h-14 rounded-full bg-gray-100 flex items-center justify-center text-gray-400">
              <svg class="w-7 h-7" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 012-2m0 0V5a2 2 0 114 0v2m-4 0h4" />
              </svg>
            </div>
            <p class="text-sm font-semibold text-gray-900">还没有可见的知识库</p>
            <p class="text-xs text-gray-500 max-w-xs">新建一个知识库并上传文档，智能体就能检索到里面的内容。</p>
            <button
              v-if="canCreate"
              type="button"
              class="px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary/90 transition-all"
              @click="openCreate"
            >新建知识库</button>
          </div>

          <div v-else class="flex-1 overflow-y-auto mt-4 max-md:mt-2 pr-1">
            <!--
              手机端：四张 KPI 卡收成一行数字条，点开才铺成 2×2。
              四个数字一次扫完比上下两行各扫一遍快，而脚注（「平均每库 2 篇」这类衍生值）
              本来就不是首屏要回答的问题；默认收起后首屏能多放 4 条知识库。
            -->
            <button
              v-if="isPhone"
              type="button"
              class="flex w-full items-stretch rounded-xl border border-gray-200 bg-white px-1 py-2 shadow-sm transition-colors active:bg-gray-50"
              :aria-expanded="mobileStatsOpen ? 'true' : 'false'"
              :aria-label="mobileStatsOpen ? '收起数据概览' : '展开数据概览'"
              @click="toggleMobileStats"
            >
              <span class="min-w-0 flex-1 border-l border-gray-100 px-1 text-center first:border-l-0">
                <span class="block text-[15px] font-bold leading-tight text-gray-900 tabular-nums">{{ overviewStats.total }}</span>
                <span class="block text-[10px] text-gray-400">知识库</span>
              </span>
              <span class="min-w-0 flex-1 border-l border-gray-100 px-1 text-center">
                <span class="block text-[15px] font-bold leading-tight text-gray-900 tabular-nums">{{ overviewStats.totalDocs.toLocaleString() }}</span>
                <span class="block text-[10px] text-gray-400">文档</span>
              </span>
              <span class="min-w-0 flex-1 border-l border-gray-100 px-1 text-center">
                <span class="block text-[15px] font-bold leading-tight text-gray-900 tabular-nums">{{ overviewStats.totalChunks.toLocaleString() }}</span>
                <span class="block text-[10px] text-gray-400">切片</span>
              </span>
              <span class="min-w-0 flex-1 border-l border-gray-100 px-1 text-center">
                <span class="block text-[15px] font-bold leading-tight text-gray-900 tabular-nums">{{ overviewStats.referencedCount }}</span>
                <span class="block text-[10px] text-gray-400">引用</span>
              </span>
              <span class="flex shrink-0 items-center pl-1 pr-0.5 text-gray-300">
                <svg
                  class="h-3.5 w-3.5 transition-transform"
                  :class="{ 'rotate-180': mobileStatsOpen }"
                  fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24" aria-hidden="true"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" d="M6 9l6 6 6-6" />
                </svg>
              </span>
            </button>

            <!--
              手机端「需要关注」压成一行提到列表之上：它是首屏唯一「要动手」的信息，
              压在 KPI 后面等于没提示。桌面端仍是右栏那张完整的三条卡片。
            -->
            <button
              v-if="isPhone && overviewTodoSummary"
              type="button"
              class="mt-2 flex w-full items-center gap-2 rounded-xl border px-3 py-2 text-left transition-colors active:opacity-80"
              :class="overviewTodoSummary.danger ? 'border-red-200 bg-red-50 text-red-700' : 'border-amber-200 bg-amber-50 text-amber-800'"
              @click="openFirstOf(overviewTodoSummary.list)"
            >
              <span
                class="grid h-4 w-4 shrink-0 place-items-center rounded-full text-[10px] font-bold text-white"
                :class="overviewTodoSummary.danger ? 'bg-red-500' : 'bg-amber-500'"
                aria-hidden="true"
              >!</span>
              <span class="min-w-0 flex-1 truncate text-[11.5px] font-semibold">{{ overviewTodoSummary.text }}</span>
              <span class="shrink-0 text-[10.5px] font-semibold opacity-70">查看 ›</span>
            </button>

            <!-- KPI 四卡：图标在左、指标在右，尺寸参照「我的资源」那种横排卡。
                 手机端默认收起（由上面那条数字条代表），展开后才铺开。 -->
            <div
              v-if="!isPhone || mobileStatsOpen"
              class="grid grid-cols-2 xl:grid-cols-4 gap-3"
              :class="isPhone ? 'mt-2' : ''"
            >
              <div class="rounded-xl border border-gray-200 bg-gradient-to-b from-gray-50/70 to-white p-3.5">
                <div class="flex items-center gap-3">
                  <span class="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">
                    <svg class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                      <ellipse cx="12" cy="6" rx="8" ry="3.2" />
                      <path d="M4 6v6c0 1.8 3.6 3.2 8 3.2s8-1.4 8-3.2V6M4 12v6c0 1.8 3.6 3.2 8 3.2s8-1.4 8-3.2v-6" />
                    </svg>
                  </span>
                  <div class="min-w-0">
                    <div class="text-xs text-gray-500">可见知识库</div>
                    <div class="mt-0.5 text-2xl font-bold leading-none text-gray-900 tabular-nums">{{ overviewStats.total }}</div>
                  </div>
                </div>
                <div class="mt-2.5 border-t border-dashed border-gray-100 pt-2 text-[11px] text-gray-400">
                  <template v-if="overviewStats.hasMine">其中 <strong class="text-gray-600">{{ overviewStats.mineCount }}</strong> 个由我创建</template>
                  <template v-else>跨 3 档可见范围</template>
                </div>
              </div>
              <div class="rounded-xl border border-gray-200 bg-gradient-to-b from-gray-50/70 to-white p-3.5">
                <div class="flex items-center gap-3">
                  <span class="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-emerald-50 text-emerald-600">
                    <svg class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                      <path d="M6 3.5h7l5 5v12a1.5 1.5 0 01-1.5 1.5h-10A1.5 1.5 0 015 20.5v-16A1 1 0 016 3.5z" stroke-linejoin="round" />
                    </svg>
                  </span>
                  <div class="min-w-0">
                    <div class="text-xs text-gray-500">文档总数</div>
                    <div class="mt-0.5 text-2xl font-bold leading-none text-gray-900 tabular-nums">{{ overviewStats.totalDocs.toLocaleString() }}</div>
                  </div>
                </div>
                <div class="mt-2.5 border-t border-dashed border-gray-100 pt-2 text-[11px] text-gray-400">
                  平均每库 <strong class="text-gray-600">{{ overviewStats.avgDocs }}</strong> 篇
                </div>
              </div>
              <div class="rounded-xl border border-gray-200 bg-gradient-to-b from-gray-50/70 to-white p-3.5">
                <div class="flex items-center gap-3">
                  <span class="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-primary/5 text-primary">
                    <svg class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                      <path d="M4 7h16M4 12h10M4 17h13" stroke-linecap="round" />
                    </svg>
                  </span>
                  <div class="min-w-0">
                    <div class="text-xs text-gray-500">切片总数</div>
                    <div class="mt-0.5 text-2xl font-bold leading-none text-gray-900 tabular-nums">{{ overviewStats.totalChunks.toLocaleString() }}</div>
                  </div>
                </div>
                <div class="mt-2.5 border-t border-dashed border-gray-100 pt-2 text-[11px] text-gray-400">
                  平均每篇 <strong class="text-gray-600">{{ overviewStats.avgChunks }}</strong> 片
                </div>
              </div>
              <div class="rounded-xl border border-gray-200 bg-gradient-to-b from-gray-50/70 to-white p-3.5">
                <div class="flex items-center gap-3">
                  <span class="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-amber-50 text-amber-600">
                    <svg class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                      <rect x="4" y="8" width="16" height="12" rx="3" />
                      <path d="M12 4v4M9 14h.01M15 14h.01" stroke-linecap="round" />
                    </svg>
                  </span>
                  <div class="min-w-0">
                    <div class="text-xs text-gray-500">被智能体引用</div>
                    <div class="mt-0.5 text-2xl font-bold leading-none text-gray-900 tabular-nums">{{ overviewStats.referencedCount }}</div>
                  </div>
                </div>
                <div class="mt-2.5 border-t border-dashed border-gray-100 pt-2 text-[11px] text-gray-400">
                  共 <strong class="text-gray-600">{{ overviewStats.totalRefs }}</strong> 处引用关系
                </div>
              </div>
            </div>

            <div class="mt-4 grid grid-cols-1 xl:grid-cols-3 gap-4 items-start">
              <!-- 左：最近更新 + 分布 -->
              <div class="xl:col-span-2 space-y-4">
                <div class="rounded-xl border border-gray-200 p-3.5">
                  <div class="flex items-center justify-between">
                    <h3 class="text-[13px] font-bold text-gray-900">最近更新</h3>
                    <span class="text-[11px] text-gray-400">按更新时间排序</span>
                  </div>
                  <div class="mt-1.5 -mx-1">
                    <button
                      v-for="ds in overviewStats.recent"
                      :key="ds.ragflow_dataset_id || ds.id"
                      type="button"
                      class="w-full flex items-center gap-2.5 px-2 py-2 rounded-lg hover:bg-gray-50 text-left transition-colors"
                      @click="openDatasetFromOverview(ds)"
                    >
                      <span class="min-w-0 flex-1">
                        <span class="flex items-center gap-1.5 min-w-0">
                          <span class="text-[13px] font-medium text-gray-900 truncate">{{ ds.platform_name || ds.name || '未命名知识库' }}</span>
                          <span
                            class="shrink-0 text-[10px] px-1.5 py-0.5 rounded-full border font-semibold"
                            :class="visibilityBadgeClass(ds)"
                          >{{ visibilityLabel(ds) }}</span>
                        </span>
                        <span class="block text-[11px] text-gray-400 mt-0.5 truncate">
                          {{ docCountOf(ds) }} 篇文档 · 归属 {{ ds.owner_user_name || ds.created_by || '未知' }}
                        </span>
                      </span>
                      <span class="text-[11px] text-gray-500 shrink-0">{{ formatDate(ds.update_time || ds.updated_at || '') }}</span>
                      <svg class="w-3 h-3 text-gray-300 shrink-0" fill="none" stroke="currentColor" stroke-width="2.4" viewBox="0 0 24 24">
                        <path d="M9 6l6 6-6 6" stroke-linecap="round" stroke-linejoin="round" />
                      </svg>
                    </button>
                  </div>
                </div>

                <div class="rounded-xl border border-gray-200 p-3.5">
                  <div class="flex items-center justify-between">
                    <h3 class="text-[13px] font-bold text-gray-900">可见范围分布</h3>
                  </div>
                  <p class="text-[11px] text-gray-400 mt-0.5">决定谁能在检索与智能体里用到这些知识</p>
                  <div class="mt-3 space-y-2.5">
                    <div v-for="row in overviewVisibilityRows" :key="row.key" class="flex items-center gap-2.5">
                      <span class="w-20 shrink-0 flex items-center gap-1 text-[11px] text-gray-600" :title="row.hint">
                        <svg class="w-3 h-3 shrink-0" :class="row.iconClass" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                          <path :d="row.iconPath" />
                        </svg>
                        {{ row.label }}
                      </span>
                      <span class="flex-1 h-2 rounded-full bg-gray-100 overflow-hidden">
                        <span class="block h-full rounded-full" :class="row.barClass" :style="{ width: `${row.percent}%` }"></span>
                      </span>
                      <span class="w-20 shrink-0 text-right text-[11px] text-gray-500 tabular-nums">
                        <strong class="text-gray-700">{{ row.count }}</strong> · {{ row.percent }}%
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 右：需要关注 + 引擎与配额 -->
              <div class="space-y-4">
                <!-- 手机端这张卡已压成一行提到列表之上（见 overviewTodoSummary），这里不再重复渲染第二份 -->
                <div v-if="!isPhone" class="rounded-xl border border-gray-200 p-3.5">
                  <div class="flex items-center justify-between">
                    <h3 class="text-[13px] font-bold text-gray-900">需要关注</h3>
                    <span class="text-[11px] text-gray-400">共 {{ overviewTodoCount }} 项</span>
                  </div>
                  <div class="mt-2.5 space-y-2">
                    <button
                      v-if="overviewStats.missing.length"
                      type="button"
                      class="w-full flex items-start gap-2 p-2 rounded-lg bg-red-50 border border-red-100 hover:bg-red-100/70 text-left transition-colors"
                      @click="openFirstOf(overviewStats.missing)"
                    >
                      <svg class="w-3.5 h-3.5 shrink-0 mt-0.5 text-red-600" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                        <path d="M12 4.5l8.5 15H3.5l8.5-15z" stroke-linejoin="round" />
                        <path d="M12 10v4M12 17h.01" stroke-linecap="round" />
                      </svg>
                      <span class="min-w-0">
                        <span class="block text-[12px] font-semibold text-red-700">{{ overviewStats.missing.length }} 个知识库在 RAGFlow 侧已失效</span>
                        <span class="block text-[11px] text-red-600/80 mt-0.5 leading-snug">本地配置残留，检索会静默落空，建议清理或重建</span>
                      </span>
                    </button>

                    <button
                      v-if="overviewStats.empty.length"
                      type="button"
                      class="w-full flex items-start gap-2 p-2 rounded-lg bg-amber-50 border border-amber-100 hover:bg-amber-100/70 text-left transition-colors"
                      @click="openFirstOf(overviewStats.empty)"
                    >
                      <svg class="w-3.5 h-3.5 shrink-0 mt-0.5 text-amber-600" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                        <circle cx="12" cy="12" r="9" />
                        <path d="M12 8v5M12 16h.01" stroke-linecap="round" />
                      </svg>
                      <span class="min-w-0">
                        <span class="block text-[12px] font-semibold text-amber-800">{{ overviewStats.empty.length }} 个知识库还没有文档</span>
                        <span class="block text-[11px] text-amber-700/80 mt-0.5 leading-snug">
                          {{ overviewStats.empty.slice(0, 2).map(d => d.platform_name || d.name || '未命名').join('、') }}{{ overviewStats.empty.length > 2 ? ' 等' : '' }} — 引用它们的智能体检索不到内容
                        </span>
                      </span>
                    </button>

                    <button
                      v-if="overviewStats.unreferenced.length"
                      type="button"
                      class="w-full flex items-start gap-2 p-2 rounded-lg bg-amber-50 border border-amber-100 hover:bg-amber-100/70 text-left transition-colors"
                      @click="openFirstOf(overviewStats.unreferenced)"
                    >
                      <svg class="w-3.5 h-3.5 shrink-0 mt-0.5 text-amber-600" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                        <circle cx="12" cy="12" r="9" />
                        <path d="M12 8v5M12 16h.01" stroke-linecap="round" />
                      </svg>
                      <span class="min-w-0">
                        <span class="block text-[12px] font-semibold text-amber-800">{{ overviewStats.unreferenced.length }} 个知识库未被任何智能体引用</span>
                        <span class="block text-[11px] text-amber-700/80 mt-0.5 leading-snug">要么还没接入，要么是废弃库，可按需清理</span>
                      </span>
                    </button>

                    <p v-if="overviewTodoCount === 0" class="text-[11px] text-gray-400 py-1">
                      没有需要处理的项。
                    </p>
                  </div>
                </div>

                <div class="rounded-xl border border-gray-200 p-3.5">
                  <h3 class="text-[13px] font-bold text-gray-900">引擎与配额</h3>
                  <div class="mt-3 space-y-2.5 text-[12px]">
                    <div class="flex items-center justify-between">
                      <span class="flex items-center gap-1.5 text-gray-500">
                        <span
                          class="w-1.5 h-1.5 rounded-full"
                          :class="engineStatus === 'connected' ? 'bg-emerald-500' : engineStatus === 'checking' ? 'bg-gray-300' : 'bg-amber-500'"
                        ></span>
                        RAGFlow 引擎
                      </span>
                      <span
                        class="font-semibold"
                        :class="engineStatus === 'connected' ? 'text-emerald-600' : engineStatus === 'checking' ? 'text-gray-400' : 'text-amber-600'"
                      >{{ engineStatus === 'connected' ? '已连接' : engineStatus === 'checking' ? '检查中' : '未连接' }}</span>
                    </div>
                    <div class="flex items-center justify-between">
                      <span class="text-gray-500">我创建的知识库</span>
                      <span class="font-semibold text-gray-800 tabular-nums">
                        {{ overviewStats.hasMine ? `${overviewStats.mineCount} 个` : '—' }}
                      </span>
                    </div>
                    <div class="flex items-center justify-between">
                      <span class="text-gray-500">单库文档上限</span>
                      <span class="font-semibold text-gray-800 tabular-nums">2,000 篇</span>
                    </div>
                    <div class="flex items-center justify-between">
                      <span class="text-gray-500">已建切片</span>
                      <span class="font-semibold text-gray-800 tabular-nums">{{ overviewStats.totalChunks.toLocaleString() }}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    class="mt-3 w-full px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-[11px] font-semibold text-gray-600 hover:border-primary hover:text-primary transition-all disabled:opacity-50"
                    :disabled="loading"
                    @click="fetchDatasets(true)"
                  >刷新状态</button>
                </div>
              </div>
            </div>
          </div>
        </div>


      </section>

      <!-- Right Drawer: 文档详情 -->
      <!-- 浮层抽屉：不占布局宽度，主区始终是「导航 + 主体」两栏。
           定位用 fixed 而不是 absolute：absolute 会相对页面内容容器，于是抽屉顶部
           落在 hero 下沿、高度跟着内容走；改成 relative 到视口后，它紧贴 header 下沿
           一直铺到屏幕底部，滚主区时抽屉也不跟着动。
           top-12 = 顶栏 h-12，正好从 header 下沿开始，不遮住面包屑与右侧操作。 -->
      <transition name="drawer-slide">
      <aside
        v-if="drawerOpen"
        class="fixed bottom-0 right-0 top-12 z-40 flex w-full flex-col overflow-hidden border-l border-gray-200 bg-white shadow-[-18px_0_44px_rgba(16,24,40,0.16)] lg:w-[402px] lg:max-w-[calc(100%-72px)]"
      >
        <div class="flex items-center justify-between gap-2 border-b border-gray-100 px-4 py-2.5 shrink-0">
          <span class="text-xs font-semibold text-gray-500 select-none">
            {{ drawerMode === 'doc' ? '文档详情' : '库信息' }}
          </span>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
            title="关闭"
            @click="drawerOpen = false"
          >
            <svg class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
              <path stroke-linecap="round" d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <template v-if="drawerMode === 'doc' && selectedDocument">
          <!-- 文档详情：右侧抽屉，与主区并排，不覆盖浏览位置 -->
        <div class="space-y-6 flex flex-col">
          <!-- 头部只放身份信息，操作按钮另起一行：状态徽标与按钮同排时会被挤到重叠 -->
          <div class="border-b border-gray-100 pb-4">
            <div class="flex items-start gap-2.5">
              <span class="mt-0.5 shrink-0 rounded-md bg-red-50 px-1.5 py-0.5 text-[10px] font-bold uppercase text-red-500">
                {{ (selectedDocument.name || '').includes('.') ? (selectedDocument.name || '').split('.').pop() : 'FILE' }}
              </span>
              <div class="min-w-0 flex-1">
                <h2 class="truncate text-[13.5px] font-semibold text-gray-900" :title="selectedDocument.name || selectedDocument.id">
                  {{ selectedDocument.name || selectedDocument.id }}
                </h2>
                <p class="mt-0.5 truncate text-[11px] text-gray-400" :title="selectedDocument.id">
                  {{ selectedDataset?.platform_name || selectedDataset?.name }}
                </p>
              </div>
            </div>
            <div class="mt-3 flex flex-wrap items-center gap-1.5">
              <button
                v-if="canEdit && !isReadOnlyDataset(selectedDataset)"
                type="button"
                class="rounded-lg border border-gray-200 px-2.5 py-1 text-[11.5px] font-medium text-gray-600 transition-colors hover:bg-gray-50 disabled:opacity-50"
                :disabled="!isEngineReady"
                @click="startRenameDocument(selectedDocument)"
              >重命名</button>
              <label
                v-if="canEdit && !isReadOnlyDataset(selectedDataset)"
                class="flex select-none items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11.5px] font-medium transition-colors"
                :class="isDocDisabled(selectedDocument)
                  ? 'border-amber-200 bg-amber-50 text-amber-700'
                  : 'border-emerald-200 bg-emerald-50 text-emerald-700'"
                title="停用后切片仍保留，但不再参与检索召回；随时可以重新启用"
              >
                <input
                  type="checkbox"
                  class="h-3 w-3 cursor-pointer rounded border-gray-300 text-primary focus:ring-primary"
                  :checked="!isDocDisabled(selectedDocument)"
                  :disabled="docToggleBusy || !isEngineReady"
                  @change="toggleDocumentEnabled(selectedDocument)"
                />
                {{ isDocDisabled(selectedDocument) ? '已停用' : '参与检索' }}
              </label>
              <button
                v-if="canParse && !isReadOnlyDataset(selectedDataset)"
                type="button"
                class="flex items-center gap-1 rounded-lg bg-primary px-2.5 py-1 text-[11.5px] font-semibold text-white transition-colors hover:bg-primary/90 disabled:opacity-50"
                :disabled="isParseButtonDisabled(selectedDocument) || selectedDataset?.is_missing_in_ragflow === true"
                @click="parseSingleDocument(selectedDocument.id)"
              >
                <span v-if="isDocParsing(selectedDocument)" class="h-3 w-3 shrink-0 animate-spin rounded-full border-2 border-white/40 border-t-white" />
                {{ isDocParsing(selectedDocument) ? '解析中…' : '触发解析' }}
              </button>
              <button
                v-if="canDeleteDocument && !isReadOnlyDataset(selectedDataset)"
                type="button"
                class="rounded-lg border border-red-200 px-2.5 py-1 text-[11.5px] font-medium text-red-600 transition-colors hover:bg-red-50 disabled:opacity-50"
                :disabled="!isEngineReady"
                @click="deletingDocument = selectedDocument"
              >删除</button>
              <span v-if="isReadOnlyDataset(selectedDataset)" class="select-none rounded-lg border border-amber-100 bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-600">只读</span>
            </div>
          </div>

          <!-- 基本信息：原型是逐行 key-value，比三张等宽卡片省一半高度 -->
          <dl class="divide-y divide-gray-100 rounded-xl border border-gray-200">
            <div class="flex items-center justify-between px-3.5 py-2.5">
              <dt class="text-[11.5px] text-gray-500">解析状态</dt>
              <dd class="flex items-center gap-1.5 text-[12px] font-medium text-gray-800">
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="{
                    'bg-emerald-500': getDocStatus(selectedDocument) === 'parsed',
                    'bg-amber-500 animate-pulse': getDocStatus(selectedDocument) === 'parsing',
                    'bg-red-500': getDocStatus(selectedDocument) === 'failed',
                    'bg-gray-300': getDocStatus(selectedDocument) === 'unparsed',
                  }"
                ></span>
                {{ getDocStatusText(selectedDocument) }}
                <span class="text-[11px] font-normal text-gray-400">· {{ selectedDocument.chunk_count ?? 0 }} 个切片</span>
              </dd>
            </div>
            <div v-if="sourceImage" class="flex items-center justify-between gap-3 px-3.5 py-2.5">
              <dt class="shrink-0 text-[11.5px] text-gray-500">原图</dt>
              <dd class="min-w-0 text-right">
                <button
                  type="button"
                  class="text-[12px] font-semibold text-primary underline decoration-dashed decoration-primary/40 underline-offset-2 transition-colors hover:decoration-solid cursor-pointer"
                  :title="sourceImage.name"
                  @click="sourceImageOpen = true"
                >
                  查看原图
                </button>
                <span class="ml-1.5 text-[10.5px] font-normal text-gray-400">{{ formatSize(sourceImage.size) }}</span>
              </dd>
            </div>
            <div class="flex items-center justify-between px-3.5 py-2.5">
              <dt class="text-[11.5px] text-gray-500">文件大小</dt>
              <dd class="text-[12px] font-medium text-gray-800">{{ formatSize(selectedDocument.size) }}</dd>
            </div>
            <div class="flex items-center justify-between px-3.5 py-2.5">
              <dt class="text-[11.5px] text-gray-500">已分切片</dt>
              <dd class="text-[12px] font-medium text-gray-800">{{ selectedDocument.chunk_count ?? 0 }} 个</dd>
            </div>
            <div class="flex items-center justify-between px-3.5 py-2.5">
              <dt class="text-[11.5px] text-gray-500">更新时间</dt>
              <dd class="text-[12px] font-medium text-gray-800">{{ formatTime(selectedDocument.update_time || selectedDocument.created_at) }}</dd>
            </div>
            <div class="flex items-center justify-between gap-3 px-3.5 py-2.5">
              <dt class="shrink-0 text-[11.5px] text-gray-500">文档 ID</dt>
              <dd class="min-w-0 truncate font-mono text-[11px] text-gray-500" :title="selectedDocument.id">{{ selectedDocument.id }}</dd>
            </div>
          </dl>

          <div class="flex flex-wrap items-center gap-3">
            <button
              v-if="getDocStatus(selectedDocument) === 'parsed' && canViewChunks(selectedDataset)"
              type="button"
              class="text-[11.5px] font-semibold text-primary hover:underline"
              @click="openChunksModal(selectedDocument)"
            >查看分块详情</button>
            <button
              v-if="canViewChunks(selectedDataset)"
              type="button"
              class="text-[11.5px] font-semibold text-primary hover:underline"
              @click="openDocPreview"
            >预览原文件</button>
            <span
              v-if="getDocStatus(selectedDocument) === 'parsed' && !canViewChunks(selectedDataset)"
              class="text-[11px] text-gray-400"
            >无权限查看分块明细（仅创建人或管理员）</span>
          </div>

          <!-- RAG 解析状态诊断看板 -->
          <div 
            v-if="selectedDocument"
            class="p-4 rounded-xl border select-none"
            :class="{
              'bg-primary/5 border-blue-100': getDocStatus(selectedDocument) === 'parsing',
              'bg-red-50/20 border-red-100': getDocStatus(selectedDocument) === 'failed',
              'bg-emerald-50/20 border-emerald-100': getDocStatus(selectedDocument) === 'parsed',
              'bg-gray-50/30 border-gray-200': getDocStatus(selectedDocument) === 'unparsed'
            }"
          >
            <div class="flex items-start justify-between gap-4">
              <div class="space-y-1.5 flex-1 min-w-0">
                <span class="text-xs font-bold uppercase tracking-wider block" :class="{
                  'text-blue-600': getDocStatus(selectedDocument) === 'parsing',
                  'text-red-600': getDocStatus(selectedDocument) === 'failed',
                  'text-emerald-600': getDocStatus(selectedDocument) === 'parsed',
                  'text-gray-400': getDocStatus(selectedDocument) === 'unparsed'
                }">
                  RAG 解析状态诊断
                </span>
                
                <!-- 解析中：显示进度条 -->
                <div v-if="getDocStatus(selectedDocument) === 'parsing'" class="space-y-2 mt-2">
                  <div class="flex items-center justify-between text-xs">
                    <span class="text-gray-500 font-medium">切片构建进度：</span>
                    <span class="font-bold text-primary">{{ ((selectedDocument.progress ?? 0) * 100).toFixed(1) }}%</span>
                  </div>
                  <div class="w-full bg-primary/10 rounded-full h-2 overflow-hidden">
                    <div 
                      class="bg-primary h-2 rounded-full transition-all duration-500 ease-out"
                      :style="{ width: `${Math.min(100, (selectedDocument.progress ?? 0) * 100)}%` }"
                    ></div>
                  </div>
                  <p class="text-[11px] text-primary/80 font-mono italic mt-1.5 truncate" :title="selectedDocument.progress_msg">
                    实时状态: {{ selectedDocument.progress_msg || '正在启动解析器...' }}
                  </p>
                </div>

                <!-- 解析失败：显示红字报错 -->
                <div v-else-if="getDocStatus(selectedDocument) === 'failed'" class="space-y-1.5 mt-2">
                  <div class="flex items-start gap-1.5 text-xs text-red-600 bg-red-50/50 p-2.5 rounded-lg border border-red-100/30">
                    <svg class="w-4 h-4 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                    </svg>
                    <div class="break-all font-mono leading-normal">
                      <strong>解析失败原因：</strong>
                      {{ selectedDocument.progress_msg || '未知外部切片解析故障。请确保文件可读且非加密 PDF。' }}
                    </div>
                  </div>
                </div>

                <!-- 解析完成 -->
                <div v-else-if="getDocStatus(selectedDocument) === 'parsed'" class="text-xs text-emerald-600/80 mt-2 flex items-center gap-1.5">
                  <svg class="w-4 h-4 text-emerald-500 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
                  </svg>
                  <span>该文档已顺利完成切片构建与向量化，当前可提供高质量的语义召回服务。</span>
                </div>

                <!-- 未解析 -->
                <div v-else class="text-xs text-gray-500 mt-2 flex items-center gap-1.5">
                  <svg class="w-4 h-4 text-gray-400 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                  <span>文档处于就绪态，尚未执行分块解析。请点击上方按钮触发解析。</span>
                </div>
              </div>

              <!-- 右侧独立控制：失败时的一键重新解析 -->
              <div v-if="getDocStatus(selectedDocument) === 'failed' && canParse && !isReadOnlyDataset(selectedDataset)" class="shrink-0 self-center">
                <button
                  class="px-3 py-1.5 rounded-lg border border-red-200 hover:border-red-300 bg-white hover:bg-red-50 text-red-600 hover:text-red-700 text-xs font-semibold shadow-sm transition-all flex items-center gap-1 disabled:opacity-50 disabled:cursor-not-allowed"
                  :disabled="reparsingDocId === selectedDocument.id || !isEngineReady"
                  @click="handleReparseDocument(selectedDocument)"
                >
                  <svg 
                    class="w-3.5 h-3.5" 
                    :class="{ 'animate-spin': reparsingDocId === selectedDocument.id }"
                    fill="none" 
                    stroke="currentColor" 
                    viewBox="0 0 24 24"
                  >
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 1121.21 15H18" />
                  </svg>
                  <span>重新解析</span>
                </button>
              </div>
            </div>
          </div>

        </div>
          </template>
          <template v-else-if="selectedDataset">
            <!-- 视图切换：文档与设置 / 操作日志 -->
            <div class="mb-4 flex items-center gap-1 border-b border-gray-100">
              <button
                v-for="tab in [{ key: 'settings', label: '库设置' }, { key: 'audit', label: '操作日志' }, { key: 'references', label: '引用与授权' }]"
                :key="tab.key"
                type="button"
                class="px-3 py-1.5 text-xs font-semibold rounded-t-lg transition-all -mb-px border-b-2"
                :class="detailTab === tab.key
                  ? 'text-primary border-primary'
                  : 'text-gray-400 border-transparent hover:text-gray-600'"
                @click="detailTab = (tab.key as 'settings' | 'audit' | 'references')"
              >
                {{ tab.label }}
              </button>
            </div>

            <template v-if="detailTab === 'settings'">
            <section class="space-y-2.5">

              <!-- 配额用量：接近上限时提前预警，别等传不进去才发现 -->
              <div
                v-if="datasetQuota?.documents?.limit"
                class="space-y-2.5 rounded-xl border border-gray-200 bg-white px-4 py-3"
              >
                <div class="flex items-baseline justify-between gap-2 select-none">
                  <span class="text-[11px] font-medium text-gray-500">文档配额</span>
                  <span class="text-[11px] text-gray-400">
                    <span class="text-sm font-semibold font-mono" :class="docQuotaTone.split(' ')[1]">
                      {{ datasetQuota.documents.used ?? '-' }}
                    </span>
                    <span class="text-gray-300"> / {{ datasetQuota.documents.limit }}</span>
                  </span>
                </div>
                <div class="h-[5px] w-full overflow-hidden rounded-full bg-gray-100">
                  <div
                    class="h-full rounded-full transition-all"
                    :class="docQuotaTone.split(' ')[0]"
                    :style="{ width: `${Math.max(0.5, Math.round(docQuotaRatio * 100))}%` }"
                  ></div>
                </div>
                <div class="flex items-center justify-between gap-2 text-[10.5px] text-gray-400 select-none">
                  <span v-if="docQuotaRemaining !== null">还能上传 {{ docQuotaRemaining }} 份</span>
                  <span v-else />
                  <span v-if="ownedDatasetUsage !== null">
                    我的知识库
                    <span class="ml-1 font-semibold tabular-nums text-gray-600">
                      {{ ownedDatasetUsage }}
                      <span class="font-normal text-gray-300">/</span>
                      {{ ownedDatasetLimit || '不限' }}
                    </span>
                  </span>
                </div>
                <p v-if="docQuotaRatio >= 0.9" class="text-[11px] font-semibold text-red-600">
                  快满了，建议先清理不再需要的文档
                </p>
              </div>
            </section>

            <section class="space-y-2.5 border-t border-gray-200 pt-5 mt-5">

              <!-- ② 上传文档 -->
              <div class="space-y-2.5">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <h3 class="flex items-center gap-1.5 text-[12.5px] font-semibold text-gray-800">
                    <svg class="h-3.5 w-3.5 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5" />
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4.5 15v3.5A1.5 1.5 0 006 20h12a1.5 1.5 0 001.5-1.5V15" />
                    </svg>
                    上传文档
                  </h3>
                  <div class="flex gap-0.5 rounded-lg bg-gray-100 p-0.5">
                    <button
                      type="button"
                      class="rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors"
                      :class="uploadTab === 'doc' ? 'bg-white text-primary shadow-sm' : 'text-gray-500 hover:text-gray-700'"
                      @click="uploadTab = 'doc'"
                    >
                      文档
                    </button>
                    <button
                      type="button"
                      class="rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors"
                      :class="uploadTab === 'img' ? 'bg-white text-primary shadow-sm' : 'text-gray-500 hover:text-gray-700'"
                      @click="uploadTab = 'img'"
                    >
                      图片
                    </button>
                  </div>
                </div>
                <template v-if="uploadTab === 'doc'">
                <div
                  v-if="canUpload && !selectedDataset.is_missing_in_ragflow && !isReadOnlyDataset(selectedDataset)"
                  class="border border-dashed rounded-xl px-3.5 py-3 transition-all duration-300 flex flex-col justify-center bg-gray-50/30 group relative overflow-hidden"
                  :class="[
                    isDragOver ? 'border-primary bg-primary/5 scale-[1.01]' : 'border-gray-300 hover:border-primary',
                    uploading ? 'pointer-events-none' : ''
                  ]"
                  @dragover.prevent="isDragOver = true"
                  @dragleave.prevent="isDragOver = false"
                  @drop.prevent="onFileDrop"
                >
                  <!-- 隐藏的真实多文件输入框 -->
                  <input
                    ref="fileInputRef"
                    type="file"
                    multiple
                    class="hidden"
                    accept=".pdf,.docx,.doc,.txt,.md,.csv,.xlsx,.xls,.pptx,.ppt,.html,.htm,.epub"
                    :disabled="uploading || !isEngineReady"
                    @change="onFileChange"
                  />

                  <!-- 上传中全局模糊遮罩 -->
                  <div
                    v-if="uploading"
                    class="absolute inset-0 bg-white/95 backdrop-blur-sm flex flex-col items-center justify-center rounded-2xl transition-all duration-300 z-10 p-4"
                  >
                    <span class="w-9 h-9 rounded-full border-2 border-primary border-t-transparent animate-spin"></span>
                    <p class="text-xs font-bold text-gray-800 mt-4 text-center animate-pulse leading-relaxed">
                      {{ uploadProgressText || '正在上传文件，请稍候...' }}
                    </p>
                  </div>

                  <!-- 1. 未选择文件时的引导界面 -->
                  <div
                    v-if="uploadFiles.length === 0"
                    class="w-full flex items-center gap-2.5 cursor-pointer select-none"
                    @click="triggerFileSelect"
                  >
                    <div class="w-8 h-8 shrink-0 rounded-lg bg-white border border-gray-200 flex items-center justify-center text-primary group-hover:border-primary/40 transition-colors">
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                      </svg>
                    </div>
                    <div class="min-w-0">
                      <p class="text-[12.5px] font-semibold leading-tight text-gray-700">
                        拖拽文件到此处，或 <span class="text-primary font-semibold">点击上传</span>
                      </p>
                      <p class="mt-0.5 text-[10.5px] leading-snug text-gray-400">
                        PDF / DOCX / TXT / MD / XLSX 等 · 单文件 ≤ {{ KNOWLEDGE_UPLOAD_MAX_MB }}MB · 支持多选
                      </p>
                    </div>
                  </div>

                  <!-- 2. 已选择文件时的批量卡片队列展示 -->
                  <div v-else class="w-full space-y-4">
                    <div class="flex items-center justify-between text-xs text-gray-400 border-b pb-2 select-none">
                      <span>待上传队列 ({{ uploadFiles.length }} 个文件)</span>
                      <button class="text-red-500 hover:underline font-semibold" @click="clearAllUploadFiles">清空全部</button>
                    </div>
                
                    <!-- 待上传文件滚动卡片容器 -->
                    <div class="max-h-[160px] overflow-y-auto pr-1 space-y-2 custom-scrollbar">
                      <div 
                        v-for="(f, fIdx) in uploadFiles" 
                        :key="fIdx"
                        class="flex items-center gap-3 p-2.5 bg-white rounded-xl border border-gray-200 shadow-sm relative group/card"
                      >
                        <!-- 文件后缀高亮块 -->
                        <div 
                          class="w-8 h-8 rounded-lg flex items-center justify-center text-white shrink-0 font-bold text-[9px] uppercase select-none"
                          :class="getFileIconClass(f.name)"
                        >
                          {{ getFileExtension(f.name) }}
                        </div>
                        <!-- 文件名与大小 -->
                        <div class="flex-1 min-w-0">
                          <p class="text-xs font-semibold text-gray-800 truncate" :title="f.name">
                            {{ f.name }}
                          </p>
                          <p class="text-[10px] text-gray-400 mt-0.5 select-none">
                            {{ formatFileSize(f.size) }}
                          </p>
                        </div>
                        <!-- 移出队列按钮 -->
                        <button 
                          class="p-1 rounded-full text-gray-400 hover:text-red-500 hover:bg-red-50 transition-colors"
                          title="移出队列"
                          @click="removeUploadFile(fIdx)"
                        >
                          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                          </svg>
                        </button>
                      </div>
                    </div>

                    <!-- 动作按钮区 -->
                    <div class="flex items-center justify-center gap-3 pt-2">
                      <button
                        class="px-4 py-2 border border-gray-200 rounded-xl hover:bg-gray-50 text-gray-600 text-xs font-semibold transition-all"
                        @click="triggerFileSelect"
                      >
                        继续添加文件
                      </button>
                      <button
                        class="px-5 py-2 rounded-xl bg-primary hover:bg-primary/90 text-white text-xs font-semibold shadow-md shadow-primary/10 hover:shadow-lg transition-all flex items-center justify-center gap-1.5 disabled:opacity-50"
                        :disabled="uploading || !isEngineReady"
                        @click="uploadDocument"
                      >
                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                        </svg>
                        <span>确认批量上传解析</span>
                      </button>
                    </div>
                  </div>
                </div>
                <div v-else class="rounded-xl bg-gray-50/50 p-4 border text-center text-sm text-gray-400 select-none">
                  <span v-if="isReadOnlyDataset(selectedDataset)" class="text-amber-600 font-medium">只读模式：您不是该知识库的创建人，仅可查看，不可修改或上传文档</span>
                  <span v-else>当前状态无法向知识库上传文档（可能由于 RAGFlow 失联或权限受限）</span>
                </div>
                </template>
                <ImageToMarkdownUploader
                  v-else
                  :dataset-id="selectedDataset.id"
                  :can-upload="canUpload && !selectedDataset.is_missing_in_ragflow && !isReadOnlyDataset(selectedDataset)"
                  @uploaded="onImageMarkdownUploaded"
                  @notify="onUploaderNotify"
                />
              </div>
            </section>

            <section class="space-y-2.5 border-t border-gray-200 pt-5 mt-5">
              <!-- ③ 分类标签 -->
              <div class="space-y-2.5">
                  <div class="flex items-center gap-1.5 text-gray-400">
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 7h.01M6 20h12a2 2 0 002-2V8a2 2 0 00-2-2H6a2 2 0 00-2 2v10a2 2 0 002 2z" />
                    </svg>
                    <h3 class="text-xs font-semibold uppercase tracking-wider">分类标签</h3>
                  </div>
                  <div v-if="selectedDataset.tags?.length" class="flex flex-wrap gap-1.5">
                    <span
                      v-for="tag in selectedDataset.tags"
                      :key="tag"
                      class="px-2.5 py-1 text-xs rounded-lg bg-primary/5 text-primary-dark border border-primary/10 font-medium transition-all hover:bg-primary/10 select-none cursor-default"
                    >
                      {{ tag }}
                    </span>
                  </div>
                  <span v-else class="text-sm text-gray-400 italic select-none block pt-1">暂无分类标签</span>
                </div>
            </section>

            <section class="space-y-2.5 border-t border-gray-200 pt-5 mt-5">
              <!-- ④ 平台备注说明 -->
              <div class="space-y-2.5">
                  <div class="flex items-center gap-1.5 text-gray-400">
                    <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                    </svg>
                    <h3 class="text-xs font-semibold uppercase tracking-wider">平台备注说明</h3>
                  </div>
                  <p class="max-h-24 overflow-auto text-sm text-gray-600 bg-amber-50/20 p-3.5 rounded-xl border border-amber-100/50 leading-relaxed">
                    {{ selectedDataset.notes || '暂无备注说明。' }}
                  </p>
                </div>
            </section>

            </template>

            <!-- 操作日志：谁在什么时候对这个库做了什么 -->
            <div v-if="detailTab === 'audit'" class="flex-1 flex flex-col min-h-0">
              <div class="flex items-center justify-between gap-2 border-b border-gray-100 pb-2 shrink-0">
                <div class="flex items-center gap-2">
                  <span class="text-xs text-gray-400 select-none">{{ auditTotal }} 条记录</span>
                  <select
                    v-model="auditAction"
                    class="text-[11px] rounded-lg border border-gray-200 px-2 py-1 bg-white text-gray-600"
                    @change="loadAuditLogs(true)"
                  >
                    <option value="">全部操作</option>
                    <option v-for="opt in auditActionOptions" :key="opt.value" :value="opt.value">
                      {{ opt.label }}
                    </option>
                  </select>
                </div>
                <button
                  type="button"
                  class="text-[11px] text-gray-400 hover:text-primary transition-colors disabled:opacity-50"
                  :disabled="auditLoading"
                  @click="loadAuditLogs(true)"
                >
                  刷新
                </button>
              </div>

              <div v-if="auditLoading && !auditLogs.length" class="text-xs text-gray-400 text-center py-10 select-none">
                正在读取操作日志...
              </div>
              <div v-else-if="!auditLogs.length" class="text-xs text-gray-400 text-center py-10 select-none">
                暂无操作记录
              </div>
              <template v-else>
                <ul class="divide-y divide-gray-100 overflow-y-auto flex-1 min-h-0">
                  <li v-for="log in auditLogs" :key="log.id" class="py-2.5 flex items-start gap-2.5">
                    <span
                      class="mt-1.5 w-1.5 h-1.5 rounded-full shrink-0"
                      :class="log.status_code >= 400 ? 'bg-red-400' : 'bg-emerald-400'"
                    ></span>
                    <div class="min-w-0 flex-1">
                      <p class="text-xs text-gray-700 leading-relaxed">
                        {{ auditLogText(log) }}
                        <span v-if="log.status_code >= 400" class="ml-1 text-red-500 font-semibold">· 失败</span>
                      </p>
                      <p class="text-[10px] text-gray-400 mt-0.5">
                        {{ formatTime(log.created_at) }}
                        <span v-if="log.client_ip"> · {{ log.client_ip }}</span>
                      </p>
                    </div>
                  </li>
                </ul>
                <button
                  v-if="auditLogs.length < auditTotal"
                  type="button"
                  class="mt-2 shrink-0 w-full py-1.5 text-[11px] text-gray-500 border border-gray-200 rounded-lg hover:bg-gray-50 transition-all disabled:opacity-50"
                  :disabled="auditLoading"
                  @click="loadAuditLogs(false)"
                >
                  {{ auditLoading ? '加载中...' : '加载更多' }}
                </button>
              </template>
            </div>

            <!-- 引用与授权：智能体绑定了本库 / 谁被授权访问本库 -->
            <div v-if="detailTab === 'references'" class="flex-1 space-y-4 pt-2 min-h-0 overflow-y-auto">
              <!-- 编辑权限范围：谁能改这个库里的文档（不含库设置） -->
              <section
                v-if="visibilityOf(selectedDataset) !== 'private'"
                class="rounded-xl border p-4"
                :class="canConfigureEditPolicy(selectedDataset) ? 'border-primary/30 bg-primary/[0.03]' : 'border-gray-200 bg-white'"
              >
                <div class="flex items-center justify-between gap-2">
                  <h3 class="text-sm font-semibold text-gray-800">
                    编辑权限范围
                    <span class="ml-1 text-xs font-normal text-gray-400">谁能改这个库的文档</span>
                  </h3>
                  <button
                    v-if="canConfigureEditPolicy(selectedDataset)"
                    type="button"
                    class="rounded-lg bg-primary px-2.5 py-1 text-[11px] font-bold text-white shadow-sm transition-colors hover:bg-primary/90"
                    @click="openEditPolicyDialog(selectedDataset)"
                  >设置编辑范围</button>
                </div>
                <p class="mt-1 text-[11px] leading-relaxed text-gray-500">
                  当前策略：
                  <span class="ml-0.5 inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-bold"
                    :class="editPolicyOf(selectedDataset).mode === 'readonly' ? 'bg-gray-100 text-gray-500' : 'bg-primary/10 text-primary'"
                  >{{ editPolicyLabel(selectedDataset) }}</span>
                  <span v-if="editPolicyOf(selectedDataset).mode === 'selected'" class="ml-1">
                    {{ editPolicyHint(selectedDataset) }}
                  </span>
                </p>
                <p class="mt-1 text-[11px] leading-relaxed text-gray-400">
                  编辑权 ≠ 管理权：能改文档的人改不了可见范围、授权名单，也删不了库。收窄策略立即生效。
                </p>
              </section>

              <section class="rounded-xl border border-gray-200 bg-white p-4">
                <div class="flex items-center justify-between gap-2">
                  <h3 class="text-sm font-semibold text-gray-800">
                    智能体引用
                    <span class="ml-1 text-xs font-normal text-gray-400">{{ agentRefs.length }} 个</span>
                  </h3>
                  <button
                    type="button"
                    class="text-[11px] text-gray-400 hover:text-primary transition-colors disabled:opacity-50"
                    :disabled="referencesLoading"
                    @click="loadDatasetReferences"
                  >刷新</button>
                </div>
                <p class="mt-1 text-[11px] text-gray-400 leading-relaxed">
                  这些智能体在「知识库绑定 / 默认 Dataset IDs」里选中了本库。删除本库或收窄可见范围后，它们将检索不到本库内容。
                </p>
                <div v-if="referencesLoading" class="py-6 text-center text-xs text-gray-400 select-none">正在读取…</div>
                <div v-else-if="referencesError" class="py-4 text-xs text-red-500">{{ referencesError }}</div>
                <div v-else-if="!agentRefs.length" class="py-6 text-center text-xs text-gray-400 italic select-none">
                  暂无智能体引用本库
                </div>
                <ul v-else class="mt-3 divide-y divide-gray-100">
                  <li v-for="agent in agentRefs" :key="agent.id" class="flex items-center justify-between gap-3 py-2">
                    <div class="min-w-0">
                      <p class="text-sm text-gray-800 truncate">{{ agent.display_name }}</p>
                      <p class="text-[11px] text-gray-400 font-mono truncate">{{ agent.name }}</p>
                    </div>
                    <span
                      class="shrink-0 text-[11px] px-2 py-0.5 rounded-full border"
                      :class="agent.is_enabled
                        ? 'bg-emerald-50 text-emerald-600 border-emerald-100'
                        : 'bg-gray-50 text-gray-400 border-gray-200'"
                    >
                      {{ agent.is_enabled ? '已启用' : '已停用' }}
                    </span>
                  </li>
                </ul>
              </section>

              <section class="rounded-xl border border-gray-200 bg-white p-4">
                <div class="flex items-center justify-between gap-2">
                  <h3 class="text-sm font-semibold text-gray-800">
                    授权访问
                    <span class="ml-1 text-xs font-normal text-gray-400">{{ datasetPermissions.roles.length + datasetPermissions.users.length }} 个</span>
                  </h3>
                  <div class="flex items-center gap-2">
                    <span v-if="loadingPermissions" class="text-[11px] text-gray-400 animate-pulse select-none">读取中…</span>
                    <button
                      v-if="canManagePermissions && !loadingPermissions && !isPrivateDataset"
                      type="button"
                      class="px-2 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-bold shadow-sm transition-all flex items-center gap-1 cursor-pointer"
                      @click="openAddPermissionModal"
                    >
                      <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M18 9v3m0 0v3m0-3h3m-3 0h-3m-2-5a4 4 0 11-8 0 4 4 0 018 0zM3 20a6 6 0 0112 0v1H3v-1z" />
                      </svg>
                      分配授权成员
                    </button>
                  </div>
                </div>
                <p class="mt-1 text-[11px] text-gray-400 leading-relaxed">
                  被授权的人能打开本库、检索里面的内容。这只是访问权限 —— 给角色分配知识库不等于智能体会用它。删除本库会一并清除这些授权。
                </p>

                <!-- 可见范围说明：三档语义真实生效，这里必须与后端判定一致 -->
                <p class="mt-2 rounded-lg bg-gray-50 px-2.5 py-2 text-[11px] leading-relaxed text-gray-500 select-none">
                  可见范围为
                  <span class="font-bold text-gray-800 uppercase px-1.5 py-0.5 rounded bg-white border border-gray-200 text-[10px]">{{ visibilityLabel(selectedDataset) }}</span>。
                  <span v-if="visibilityOf(selectedDataset) === 'public'">授权可见：创建人自动可用，其他人<b>必须</b>在下方被显式授权才能访问（不会被自动放行）。</span>
                  <span v-else-if="visibilityOf(selectedDataset) === 'team'">TEAM 级：{{ datasetOwnerLabel(selectedDataset) || '未设置归属部门' }} 的成员（<b>含下级部门</b>）自动获得只读权限<template v-if="selectedDatasetWritable">；也可在下方额外授权给其他用户/角色</template>。</span>
                  <span v-else>
                    个人私有：仅你自己可见，<b>不支持</b>分配授权。如需共享，请先把可见范围改为授权可见或 TEAM 级。
                    <template v-if="datasetPermissions.users.length || datasetPermissions.roles.length">
                      下面的历史授权在当前范围内<b>不生效</b>，可逐条清除。
                    </template>
                  </span>
                </p>

                <div v-if="permissionsRestricted" class="mt-3 py-3 text-xs text-gray-400 italic select-none">
                  仅创建人与管理员可查看授权名单。
                </div>
                <div v-else-if="permissionsError" class="mt-3 flex items-center justify-between gap-3 text-xs">
                  <span class="text-amber-600">授权信息读取失败，当前无法确认谁有访问权限</span>
                  <button
                    type="button"
                    class="font-semibold text-primary hover:underline shrink-0"
                    @click="fetchDatasetPermissions(selectedDatasetId)"
                  >重试</button>
                </div>
                <div v-else-if="!loadingPermissions && !datasetPermissions.roles.length && !datasetPermissions.users.length" class="mt-3 py-3 text-xs text-gray-400 italic select-none">
                  {{ isPrivateDataset ? '个人私有知识库不支持分配授权。' : '尚未授权给任何角色或用户' }}
                </div>
                <div v-else class="mt-3 space-y-2.5">
                  <div v-if="datasetPermissions.roles.length" class="flex items-start gap-2">
                    <span class="text-gray-400 font-medium shrink-0 mt-0.5 text-[11px] select-none">授权角色:</span>
                    <div class="flex flex-wrap gap-1.5">
                      <span
                        v-for="role in datasetPermissions.roles"
                        :key="`ref-role-${role.id}`"
                        class="px-2 py-0.5 rounded bg-primary/5 text-primary-dark text-[11px] font-semibold border border-primary/10 flex items-center gap-1"
                      >
                        角色 · {{ role.name }}
                        <button
                          v-if="canManagePermissions"
                          type="button"
                          class="text-primary hover:text-red-500 font-bold focus:outline-none cursor-pointer"
                          title="取消授权"
                          @click.stop="removePermission('role', role.id, role.name)"
                        >×</button>
                      </span>
                    </div>
                  </div>
                  <div v-if="datasetPermissions.users.length" class="flex items-start gap-2">
                    <span class="text-gray-400 font-medium shrink-0 mt-0.5 text-[11px] select-none">授权用户:</span>
                    <div class="flex flex-wrap gap-1.5">
                      <span
                        v-for="user in datasetPermissions.users"
                        :key="`ref-user-${user.id}`"
                        class="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 text-[11px] font-semibold border border-emerald-100 flex items-center gap-1"
                      >
                        {{ user.real_name || user.user_name }}
                        <span v-if="user.id === datasetPermissions.ownerUserId" class="text-[10px] text-primary">归属人</span>
                        <button
                          v-if="canManagePermissions && user.id !== datasetPermissions.ownerUserId"
                          type="button"
                          class="text-emerald-400 hover:text-red-500 font-bold focus:outline-none cursor-pointer"
                          title="取消授权"
                          @click.stop="removePermission('user', user.id, user.real_name || user.user_name)"
                        >×</button>
                      </span>
                    </div>
                  </div>
                </div>
              </section>
            </div>
          </template>
        </div>
      </aside>
      </transition>
    </div>

    <!--
      原图预览浮层：图片走鉴权端点（同源带 cookie），不是 /static/uploads 裸链。
      放抽屉外层：抽屉本身 overflow-hidden，浮层放进去会被裁掉右半边。
    -->
    <div
      v-if="sourceImage && sourceImageOpen"
      class="fixed inset-0 z-[60] flex items-center justify-center bg-gray-900/60 p-6 backdrop-blur-sm"
      @click.self="sourceImageOpen = false"
    >
      <div class="relative flex max-h-full max-w-3xl flex-col gap-2 rounded-xl bg-white p-2.5 shadow-2xl">
        <button
          type="button"
          class="absolute -right-2.5 -top-2.5 grid h-7 w-7 place-items-center rounded-full border border-gray-200 bg-white text-gray-500 shadow-sm transition-colors hover:border-red-200 hover:text-red-500 cursor-pointer"
          aria-label="关闭原图预览"
          @click="sourceImageOpen = false"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
        <img
          :src="sourceImage.url"
          :alt="sourceImage.name"
          class="max-h-[72vh] max-w-full rounded-lg object-contain"
        />
        <p class="px-1 pb-0.5 text-center text-[10.5px] text-gray-400">
          {{ sourceImage.name }} · {{ formatSize(sourceImage.size) }} · 点击空白处关闭
        </p>
      </div>
    </div>

    <!-- Create dataset modal -->
    <Modal mobile-sheet :show="showCreateModal" title="创建知识库" size="max-w-xl" @close="showCreateModal = false">
      <div class="space-y-4">
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">知识库名称 *</label>
          <input v-model="form.name" class="w-full border border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" placeholder="请输入知识库名称" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">业务描述</label>
          <textarea v-model="form.description" class="w-full border border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" rows="2" placeholder="请输入知识库描述"></textarea>
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">可见范围</label>
          <div data-visibility-select class="relative">
            <button
              type="button"
              class="w-full flex items-center justify-between gap-2 border border-gray-200 rounded-xl px-3 py-2 text-left bg-white hover:border-gray-300 focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary"
              @click="visibilityMenuOpen = !visibilityMenuOpen"
            >
              <span class="flex items-center gap-2 min-w-0 flex-1">
                <svg
                  class="w-5 h-5 shrink-0"
                  :class="visibilityOptionOf(form.visibility).iconClass"
                  fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path :d="visibilityOptionOf(form.visibility).iconPath" />
                </svg>
                <span class="min-w-0 flex-1">
                  <span class="flex items-center gap-1.5">
                    <span class="text-sm font-semibold text-gray-800">{{ visibilityOptionOf(form.visibility).label }}</span>
                    <span v-if="visibilityOptionOf(form.visibility).isDefault" class="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-700 font-bold shrink-0">默认</span>
                  </span>
                  <span class="block text-[11px] text-gray-400 truncate">{{ visibilityOptionOf(form.visibility).hint }}</span>
                </span>
              </span>
              <svg class="w-4 h-4 shrink-0 text-gray-400 transition-transform" :class="{ 'rotate-180': visibilityMenuOpen }" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
              </svg>
            </button>
            <div v-if="visibilityMenuOpen" class="absolute z-30 mt-1 w-full rounded-xl border border-gray-200 bg-white shadow-lg p-1 space-y-0.5">
              <button
                v-for="option in VISIBILITY_SCOPE_OPTIONS"
                :key="option.key"
                type="button"
                class="w-full text-left rounded-lg px-2.5 py-2 transition-colors"
                :class="form.visibility === option.key ? 'bg-primary/5' : 'hover:bg-gray-50'"
                @click="form.visibility = option.key; visibilityMenuOpen = false"
              >
                <span class="flex items-start gap-2">
                  <svg
                    class="w-5 h-5 shrink-0 mt-px"
                    :class="option.iconClass"
                    fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" viewBox="0 0 24 24"
                    aria-hidden="true"
                  >
                    <path :d="option.iconPath" />
                  </svg>
                  <span class="min-w-0 flex-1">
                    <span class="flex items-center gap-1.5">
                      <span class="text-sm font-semibold text-gray-800">{{ option.label }}</span>
                      <span v-if="option.isDefault" class="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-700 font-bold shrink-0">默认</span>
                      <svg v-if="form.visibility === option.key" class="w-3.5 h-3.5 text-primary ml-auto shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
                      </svg>
                    </span>
                    <span class="block text-[11px] text-gray-500 mt-0.5 leading-snug">{{ option.hint }}</span>
                    <span class="block text-[11px] text-gray-400 leading-snug">适合：{{ option.scene }}</span>
                  </span>
                </span>
              </button>
            </div>
          </div>
          <p v-if="form.visibility === 'private'" class="mt-1.5 flex items-start gap-1.5 text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-2 py-1.5 leading-snug">
            <svg class="w-3.5 h-3.5 shrink-0 mt-px" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" />
            </svg>
            <span>当前为<b>个人私有</b>：建好后只有你能看到，其他人无法访问、也不能被授权。要共享请先改成 TEAM 级或授权可见。</span>
          </p>
          <p v-else-if="form.visibility === 'team'" class="mt-1.5 text-[11px] text-gray-500 leading-snug">归属部门的成员（含下级部门）会自动获得只读权限；未选归属部门时会退化为授权可见。</p>
          <p v-else class="mt-1.5 text-[11px] text-gray-500 leading-snug">创建人之外的人需要你在详情页「引用与授权」里点「分配授权成员」后才能访问。</p>
        </div>
        <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <label class="block text-xs font-semibold mb-1.5" :class="form.visibility === 'team' ? 'text-gray-400' : 'text-gray-300'">业务归属部门/负责人</label>
            <div data-dept-select class="relative">
              <button
                type="button"
                :disabled="form.visibility !== 'team'"
                class="w-full flex items-center justify-between gap-2 border border-gray-200 rounded-xl px-3 py-2 text-left bg-white hover:border-gray-300 focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary disabled:bg-gray-50 disabled:cursor-not-allowed disabled:hover:border-gray-200"
                @click="toggleDeptMenu"
              >
                <span class="min-w-0 flex-1">
                  <span class="block text-sm font-semibold truncate" :class="form.visibility === 'team' ? 'text-gray-800' : 'text-gray-400'">{{ selectedDeptLabel }}</span>
                  <span class="block text-[11px] truncate" :class="deptHintClass">{{ deptHintText }}</span>
                </span>
                <svg class="w-4 h-4 shrink-0 text-gray-400 transition-transform" :class="{ 'rotate-180': deptMenuOpen }" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
              <div v-if="deptMenuOpen && form.visibility === 'team'" data-dept-menu class="absolute z-30 mt-1 w-full max-h-64 overflow-y-auto rounded-xl border border-gray-200 bg-white shadow-lg p-1 space-y-0.5">
                <div class="sticky top-0 z-10 -mx-1 -mt-1 rounded-t-xl bg-white px-1 pb-1.5 pt-1">
                  <input
                    v-model="deptSearchKeyword"
                    type="search"
                    placeholder="搜索部门"
                    class="w-full rounded-lg border border-gray-200 px-2.5 py-1.5 text-sm placeholder:text-gray-400 focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
                    @input="onDeptSearchInput"
                    @keydown.esc.stop="deptSearchKeyword = ''"
                  />
                </div>
                <div v-if="!deptMenuOptions.length" class="px-3 py-3 text-center text-xs text-gray-400">
                  没有匹配「{{ deptSearchKeyword.trim() }}」的部门
                </div>
                <button
                  v-for="option in deptMenuOptions"
                  :key="option.id"
                  type="button"
                  class="w-full text-left rounded-lg px-2.5 py-1.5 text-sm transition-colors"
                  :class="form.ownerDeptId === option.id ? 'bg-primary/5 text-primary font-semibold' : 'text-gray-700 hover:bg-gray-50'"
                  @click="form.ownerDeptId = option.id; deptMenuOpen = false"
                >
                  <span>{{ deptSearching ? stripDeptIndent(option.label) : option.label }}</span>
                  <span v-if="deptSearching && option.path.length > 1" class="ml-1.5 text-[11px] text-gray-400">
                    {{ option.path.slice(0, -1).join(' / ') }}
                  </span>
                </button>
              </div>
            </div>
            <p v-if="departmentOptionsError" class="mt-1 text-[11px] text-amber-600">{{ departmentOptionsError }}</p>
          </div>
          <div>
            <label class="block text-xs font-semibold text-gray-400 mb-1.5">解析算法 *</label>
            <div data-chunk-select class="relative">
              <button
                type="button"
                class="w-full flex items-center justify-between gap-2 border border-gray-200 rounded-xl px-3 py-2 text-left bg-white hover:border-gray-300 focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary"
                @click="chunkMenuOpen = !chunkMenuOpen"
              >
                <span class="min-w-0 flex-1">
                  <span class="flex items-center gap-1.5">
                    <span class="text-sm font-semibold text-gray-800">{{ chunkMethodOptionOf(form.chunk_method).label }}</span>
                    <span class="text-[10px] px-1.5 py-0.5 rounded bg-gray-100 text-gray-500 font-mono font-bold leading-none shrink-0">{{ chunkMethodOptionOf(form.chunk_method).code }}</span>
                  </span>
                  <span class="block text-[11px] text-gray-400 truncate">{{ chunkMethodOptionOf(form.chunk_method).desc }}</span>
                </span>
                <svg class="w-4 h-4 shrink-0 text-gray-400 transition-transform" :class="{ 'rotate-180': chunkMenuOpen }" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
              <div v-if="chunkMenuOpen" class="absolute z-30 mt-1 w-full max-h-72 overflow-y-auto rounded-xl border border-gray-200 bg-white shadow-lg p-1 space-y-0.5">
                <button
                  v-for="option in CHUNK_METHOD_OPTIONS"
                  :key="option.value"
                  type="button"
                  class="w-full text-left rounded-lg px-2.5 py-2 transition-colors"
                  :class="form.chunk_method === option.value ? 'bg-primary/5' : 'hover:bg-gray-50'"
                  @click="form.chunk_method = option.value; chunkMenuOpen = false"
                >
                  <span class="flex items-center gap-1.5">
                    <span class="text-sm font-semibold text-gray-800">{{ option.label }}</span>
                    <span class="text-[10px] px-1.5 py-0.5 rounded bg-gray-100 text-gray-500 font-mono font-bold leading-none shrink-0">{{ option.code }}</span>
                    <svg v-if="form.chunk_method === option.value" class="w-3.5 h-3.5 text-primary ml-auto shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
                    </svg>
                  </span>
                  <span class="block text-[11px] text-gray-500 mt-0.5 leading-snug">{{ option.desc }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">标签<span class="ml-1 font-normal text-gray-300">（回车或逗号分隔，可多个）</span></label>
          <TagInput v-model="form.tags" placeholder="输入后按回车添加，例如：财务" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">平台备注</label>
          <textarea v-model="form.notes" class="w-full border border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" rows="2" placeholder="请输入备注"></textarea>
        </div>
        <div class="flex justify-end gap-3 pt-2">
          <button class="px-4 py-2 rounded-xl border text-sm font-semibold hover:bg-gray-50 transition-all" @click="showCreateModal = false">取消</button>
          <button class="px-4 py-2 rounded-xl bg-primary text-white text-sm font-semibold disabled:opacity-50" :disabled="!isEngineReady || creatingDataset" @click="createDataset">{{ creatingDataset ? '创建中…' : '确定创建' }}</button>
        </div>
      </div>
    </Modal>

    <!-- Edit metadata modal -->
    <Modal mobile-sheet :show="showEditModal" title="编辑知识库元数据" size="max-w-xl" @close="showEditModal = false">
      <div class="space-y-4">
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">平台展示名称 *</label>
          <input v-model="form.name" class="w-full border border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" placeholder="展示名称" />
        </div>
        <div>
          <div class="flex justify-between items-center mb-1.5">
            <label class="block text-xs font-semibold text-gray-400">描述说明</label>
            <button
              v-if="selectedDataset && (selectedDataset.doc_count ?? selectedDataset.document_count ?? 0) > 0"
              class="flex items-center gap-1 text-xs text-primary hover:text-primary-hover font-semibold transition-colors disabled:opacity-50"
              :disabled="aiAnalyzing"
              @click="analyzeMetadataByAI"
            >
              <svg v-if="aiAnalyzing" class="animate-spin h-3.5 w-3.5 text-primary" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
              </svg>
              <SparklesIcon v-else class="h-3.5 w-3.5" aria-hidden="true" />
              <span>{{ aiAnalyzing ? 'AI 分析中...' : 'AI 智能分析元数据' }}</span>
            </button>
          </div>
          <textarea v-model="form.description" class="w-full border border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" rows="2" placeholder="由 AI 自动分析生成或手动输入"></textarea>
        </div>
        <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <label class="block text-xs font-semibold text-gray-400 mb-1.5">可见范围</label>
            <div data-visibility-select class="relative">
              <button
                type="button"
                class="w-full flex items-center justify-between gap-2 border border-gray-200 rounded-xl px-3 py-2 text-left bg-white hover:border-gray-300 focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary"
                @click="visibilityMenuOpen = !visibilityMenuOpen"
              >
                <span class="flex items-center gap-2 min-w-0 flex-1">
                  <svg
                    class="w-5 h-5 shrink-0"
                    :class="visibilityOptionOf(form.visibility).iconClass"
                    fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" viewBox="0 0 24 24"
                    aria-hidden="true"
                  >
                    <path :d="visibilityOptionOf(form.visibility).iconPath" />
                  </svg>
                  <span class="min-w-0 flex-1">
                    <span class="flex items-center gap-1.5">
                      <span class="text-sm font-semibold text-gray-800">{{ visibilityOptionOf(form.visibility).label }}</span>
                      <span v-if="visibilityOptionOf(form.visibility).isDefault" class="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-700 font-bold shrink-0">默认</span>
                    </span>
                    <span class="block text-[11px] text-gray-400 truncate">{{ visibilityOptionOf(form.visibility).hint }}</span>
                  </span>
                </span>
                <svg class="w-4 h-4 shrink-0 text-gray-400 transition-transform" :class="{ 'rotate-180': visibilityMenuOpen }" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
              <div v-if="visibilityMenuOpen" class="absolute z-30 mt-1 w-full rounded-xl border border-gray-200 bg-white shadow-lg p-1 space-y-0.5">
                <button
                  v-for="option in VISIBILITY_SCOPE_OPTIONS"
                  :key="option.key"
                  type="button"
                  class="w-full text-left rounded-lg px-2.5 py-2 transition-colors"
                  :class="form.visibility === option.key ? 'bg-primary/5' : 'hover:bg-gray-50'"
                  @click="form.visibility = option.key; visibilityMenuOpen = false"
                >
                  <span class="flex items-start gap-2">
                    <svg
                      class="w-5 h-5 shrink-0 mt-px"
                      :class="option.iconClass"
                      fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" viewBox="0 0 24 24"
                      aria-hidden="true"
                    >
                      <path :d="option.iconPath" />
                    </svg>
                    <span class="min-w-0 flex-1">
                      <span class="flex items-center gap-1.5">
                        <span class="text-sm font-semibold text-gray-800">{{ option.label }}</span>
                        <span v-if="option.isDefault" class="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-700 font-bold shrink-0">默认</span>
                        <svg v-if="form.visibility === option.key" class="w-3.5 h-3.5 text-primary ml-auto shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
                        </svg>
                      </span>
                      <span class="block text-[11px] text-gray-500 mt-0.5 leading-snug">{{ option.hint }}</span>
                      <span class="block text-[11px] text-gray-400 leading-snug">适合：{{ option.scene }}</span>
                    </span>
                  </span>
                </button>
              </div>
            </div>
            <p v-if="form.visibility === 'private'" class="mt-1.5 text-[11px] text-gray-500 leading-snug">仅你自己可用；个人私有库不支持分配授权。</p>
            <p v-else-if="form.visibility === 'team'" class="mt-1.5 text-[11px] text-gray-500 leading-snug">归属部门的成员会自动获得只读权限，也可额外分配授权；未选归属部门时退化为授权可见，更换归属部门会立即改变可访问人群。</p>
            <p v-else class="mt-1.5 text-[11px] text-gray-500 leading-snug">创建人之外的人必须在这里「分配授权成员」后才能访问。</p>
            <!-- 改成个人私有会让已有授权失效，必须显式提示，避免静默撤权 -->
            <p
              v-if="form.visibility === 'private' && hasExistingPermissions"
              class="mt-1 text-[11px] text-rose-600 bg-rose-50 border border-rose-100 rounded-lg px-2 py-1.5"
            >
              <template v-if="isPrivateDataset">
                当前范围内这 {{ datasetPermissions.users.length + datasetPermissions.roles.length }} 个历史授权不生效，可逐条清除。
              </template>
              <template v-else>
                保存后，现有的 {{ datasetPermissions.users.length + datasetPermissions.roles.length }} 个授权对象将失去访问权。
              </template>
            </p>
          </div>
          <div>
            <label class="block text-xs font-semibold mb-1.5" :class="form.visibility === 'team' ? 'text-gray-400' : 'text-gray-300'">业务归属部门/负责人</label>
            <div data-dept-select class="relative">
              <button
                type="button"
                :disabled="form.visibility !== 'team'"
                class="w-full flex items-center justify-between gap-2 border border-gray-200 rounded-xl px-3 py-2 text-left bg-white hover:border-gray-300 focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary disabled:bg-gray-50 disabled:cursor-not-allowed disabled:hover:border-gray-200"
                @click="toggleDeptMenu"
              >
                <span class="min-w-0 flex-1">
                  <span class="block text-sm font-semibold truncate" :class="form.visibility === 'team' ? 'text-gray-800' : 'text-gray-400'">{{ selectedDeptLabel }}</span>
                  <span class="block text-[11px] truncate" :class="deptHintClass">{{ deptHintText }}</span>
                </span>
                <svg class="w-4 h-4 shrink-0 text-gray-400 transition-transform" :class="{ 'rotate-180': deptMenuOpen }" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                </svg>
              </button>
              <div v-if="deptMenuOpen && form.visibility === 'team'" data-dept-menu class="absolute z-30 mt-1 w-full max-h-64 overflow-y-auto rounded-xl border border-gray-200 bg-white shadow-lg p-1 space-y-0.5">
                <div class="sticky top-0 z-10 -mx-1 -mt-1 rounded-t-xl bg-white px-1 pb-1.5 pt-1">
                  <input
                    v-model="deptSearchKeyword"
                    type="search"
                    placeholder="搜索部门"
                    class="w-full rounded-lg border border-gray-200 px-2.5 py-1.5 text-sm placeholder:text-gray-400 focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
                    @input="onDeptSearchInput"
                    @keydown.esc.stop="deptSearchKeyword = ''"
                  />
                </div>
                <div v-if="!deptMenuOptions.length" class="px-3 py-3 text-center text-xs text-gray-400">
                  没有匹配「{{ deptSearchKeyword.trim() }}」的部门
                </div>
                <button
                  v-for="option in deptMenuOptions"
                  :key="option.id"
                  type="button"
                  class="w-full text-left rounded-lg px-2.5 py-1.5 text-sm transition-colors"
                  :class="form.ownerDeptId === option.id ? 'bg-primary/5 text-primary font-semibold' : 'text-gray-700 hover:bg-gray-50'"
                  @click="form.ownerDeptId = option.id; deptMenuOpen = false"
                >
                  <span>{{ deptSearching ? stripDeptIndent(option.label) : option.label }}</span>
                  <span v-if="deptSearching && option.path.length > 1" class="ml-1.5 text-[11px] text-gray-400">
                    {{ option.path.slice(0, -1).join(' / ') }}
                  </span>
                </button>
              </div>
            </div>
            <p v-if="departmentOptionsError" class="mt-1 text-[11px] text-amber-600">{{ departmentOptionsError }}</p>
            <p v-else-if="form.visibility === 'team' && !form.ownerDeptId && form.ownerText" class="mt-1 flex items-center gap-2 text-[11px] text-gray-400">
              <span class="truncate">历史归属「{{ form.ownerText }}」归入未关联部门</span>
              <button type="button" class="text-primary hover:underline shrink-0" @click="form.ownerText = ''">清除</button>
            </p>
          </div>
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">标签<span class="ml-1 font-normal text-gray-300">（回车或逗号分隔，可多个）</span></label>
          <TagInput v-model="form.tags" placeholder="输入后按回车添加" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5">备注信息</label>
          <textarea v-model="form.notes" class="w-full border border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" rows="2" placeholder="备注"></textarea>
        </div>
        
        <!-- 自定义提问置顶配置 -->
        <div class="border border-gray-100 bg-gray-50/30 p-3 rounded-xl space-y-2">
          <div class="flex justify-between items-center">
            <label class="block text-xs font-semibold text-gray-400 select-none">门户快捷提问置顶 (最多 3 个)</label>
            <button 
              v-if="customQuestions.length < 3"
              type="button"
              class="text-xs text-primary hover:text-primary-hover font-semibold transition-colors flex items-center gap-0.5 cursor-pointer"
              @click="customQuestions.push({ label: '', query: '' })"
            >
              ＋ 添加提问
            </button>
          </div>
          
          <div v-if="customQuestions.length === 0" class="text-xs text-gray-400 italic py-2 text-center select-none">
            暂无置顶提问（当前由大模型智能推荐）
          </div>
          
          <div v-else class="space-y-2">
            <div 
              v-for="(q, idx) in customQuestions" 
              :key="idx"
              class="bg-white p-2 rounded-lg border border-gray-200/60 shadow-sm relative group flex flex-col gap-2"
            >
              <button 
                type="button" 
                class="absolute top-1 right-2.5 text-gray-300 hover:text-red-500 font-bold focus:outline-none transition-colors cursor-pointer text-sm" 
                @click="customQuestions.splice(idx, 1)"
              >
                ×
              </button>
              <div class="grid grid-cols-1 gap-2 pr-4 pt-1 md:grid-cols-3">
                <div class="md:col-span-1">
                  <input 
                    v-model="q.label" 
                    class="w-full border border-gray-200 rounded-lg px-2 py-1 text-xs focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" 
                    placeholder="按钮简称" 
                    maxlength="15" 
                  />
                </div>
                <div class="md:col-span-2">
                  <input 
                    v-model="q.query" 
                    class="w-full border border-gray-200 rounded-lg px-2 py-1 text-xs focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary" 
                    placeholder="给 AI 的提问问题..." 
                  />
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="flex justify-end gap-3 pt-2">
          <button class="px-4 py-2 rounded-xl border text-sm font-semibold hover:bg-gray-50 transition-all" @click="showEditModal = false">取消</button>
          <button class="px-4 py-2 rounded-xl bg-primary text-white text-sm font-semibold disabled:opacity-50" :disabled="!isEngineReady || savingMetadata" @click="updateMetadata">{{ savingMetadata ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </Modal>

    <!-- Confirm delete modals -->
    <ConfirmModal
      v-if="deletingDataset"
      :title="deletingDataset.is_missing_in_ragflow ? '清理失效残留配置' : '删除知识库'"
      :message="deleteDatasetMessage"
      :confirm-text="deletingDataset.is_missing_in_ragflow ? '确认清理残留配置' : '确认物理删除'"
      :loading="deleting"
      @confirm="confirmDeleteDataset"
      @cancel="deletingDataset = null"
    />
    <ConfirmModal
      v-if="deletingDocument"
      title="删除文档"
      :message="`确定从当前知识库中删除文档「${deletingDocument.name || deletingDocument.id}」吗？已解析的 Vector Chunks 数据将同步清空，此操作不可逆。`"
      confirm-text="确认删除"
      :loading="deleting"
      @confirm="confirmDeleteDocument"
      @cancel="deletingDocument = null"
    />
    <ConfirmModal
      v-if="pendingPermissionRemoval"
      title="确认移除知识库授权"
      :loading="removingPermission"
      :message="`确定要移除${pendingPermissionRemoval.type === 'role' ? '角色' : '用户'}「${pendingPermissionRemoval.name}」对此知识库的访问授权吗？该对象将立即失去访问权限。`"
      confirm-text="确认移除"
      @confirm="confirmRemovePermission"
      @cancel="pendingPermissionRemoval = null"
    />
    <Modal
      mobile-sheet
      :show="uploadConflicts.length > 0"
      title="同名文档已存在"
      size="max-w-lg"
      @close="resolveUploadConflicts('skip')"
    >
      <div class="space-y-4">
        <p class="text-sm text-gray-600">
          本次上传中有 <b class="text-primary">{{ uploadConflicts.length }}</b> 个文件名与库中已有文档重名：
        </p>
        <ul class="max-h-40 overflow-y-auto rounded-lg bg-gray-50 border border-gray-100 p-2 text-xs space-y-1">
          <li v-for="item in uploadConflicts" :key="item.oldDocumentId" class="truncate text-gray-500">
            · {{ item.oldName }}
          </li>
        </ul>
        <div class="rounded-lg bg-amber-50 border border-amber-100 p-3 text-[11px] text-amber-700 leading-relaxed">
          替换 = 删除旧文档后上传新文件并重新切片。<b>历史引用（对话引用、智能体检索）会指向已删除的旧文档</b>，需要重新提问才会命中新内容。
        </div>
        <div class="flex flex-col gap-2">
          <button
            type="button"
            class="w-full px-3 py-2 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary/90 disabled:opacity-50"
            :disabled="uploading"
            @click="resolveUploadConflicts('replace')"
          >替换这 {{ uploadConflicts.length }} 个（重新切片）</button>
          <button
            type="button"
            class="w-full px-3 py-2 rounded-xl border border-gray-200 text-gray-600 text-xs font-semibold hover:bg-gray-50 disabled:opacity-50"
            :disabled="uploading"
            @click="resolveUploadConflicts('keep')"
          >保留两者（新文件另存一份）</button>
          <button
            type="button"
            class="w-full px-3 py-2 rounded-xl border border-gray-200 text-gray-400 text-xs font-semibold hover:bg-gray-50 disabled:opacity-50"
            :disabled="uploading"
            @click="resolveUploadConflicts('skip')"
          >跳过这 {{ uploadConflicts.length }} 个</button>
        </div>
      </div>
    </Modal>
    <Modal mobile-sheet :show="!!renamingDoc" title="重命名文档" size="max-w-md" @close="renamingDoc = null">
      <div class="space-y-4">
        <input
          v-model="docRenameValue"
          type="text"
          maxlength="255"
          class="w-full rounded-xl border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary"
          placeholder="文档名称"
          @keyup.enter="confirmRenameDocument"
        />
        <p class="text-xs text-gray-400 leading-relaxed">
          改名不会触发重新解析，已有切片与引用保持不变；只影响列表里显示的名字。
        </p>
        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="px-3 py-1.5 rounded-lg border border-gray-200 text-gray-600 text-xs font-semibold hover:bg-gray-50"
            @click="renamingDoc = null"
          >取消</button>
          <button
            type="button"
            class="px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary/90 disabled:opacity-50"
            :disabled="docRenameBusy || !docRenameValue.trim()"
            @click="confirmRenameDocument"
          >{{ docRenameBusy ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </Modal>
    <ConfirmModal
      v-if="pendingBulkDelete"
      title="确认批量删除知识库"
      :loading="bulkWorking"
      :message="`确定删除选中的 ${pendingBulkDelete.length} 个知识库吗？RAGFlow 侧集群数据将同步卸载，此操作不可逆。`"
      confirm-text="确认删除"
      @confirm="bulkDeleteDatasets"
      @cancel="pendingBulkDelete = null"
    />
    <ConfirmModal
      v-if="pendingFolderRemoval"
      title="确认删除文件夹"
      :loading="removingFolder"
      :message="`确定要删除文件夹「${pendingFolderRemoval.folderName}」吗？其中的所有文档将自动移入未分类根目录（不会删除物理文档）。`"
      confirm-text="确认删除"
      @confirm="confirmRemoveFolder"
      @cancel="pendingFolderRemoval = null"
    />
    <ConfirmModal
      v-if="aiOverwritePending"
      title="覆盖已填写的元数据"
      message="AI 智能分析的结果会直接覆盖当前已填写的「描述说明 / 标签 / 备注」，且无法撤销。确定继续吗？"
      confirm-text="继续覆盖"
      @confirm="confirmAiOverwrite"
      @cancel="aiOverwritePending = false"
    />

    <!-- Document original file preview -->
    <Modal
      mobile-sheet
      :show="showDocPreview"
      :title="`原文件预览：${selectedDocument?.name || ''}`"
      size="max-w-5xl"
      maximizable
      @close="closeDocPreview"
    >
      <!-- maximized 由 Modal 内部状态透出：普通态仍是固定的 70vh（与原行为一致），
           最大化时改用 h-full 吃满内容区高度，DocumentViewer 与 iframe 两个分支共用 -->
      <template #default="{ maximized }">
      <div :class="maximized ? 'h-full w-full' : 'h-[70vh] w-full'">
        <DocumentViewer
          v-if="canPreviewSelectedDocument && showDocPreview && previewDocUrl"
          :url="previewDocUrl"
          :filename="selectedDocument?.name || ''"
          :meta="{ filename: selectedDocument?.name || '', mime: resolveDocumentViewerMime(selectedDocument?.name || '') }"
          theme="light"
          @fallback-download="downloadPreviewDocument"
        />
        <iframe
          v-else-if="showDocPreview && previewDocUrl"
          :src="previewDocUrl"
          class="w-full h-full rounded-xl border border-gray-200 bg-white"
          title="文档原文件预览"
        ></iframe>
      </div>
      </template>
    </Modal>

    <!-- 发现：看得见存在、但还没拿到权限的公共 / 部门库 -->
    <Modal mobile-sheet :show="showDiscover" title="发现知识库" size="max-w-3xl" @close="showDiscover = false">
      <div class="space-y-3">
        <div class="flex items-center gap-2">
          <input
            v-model="discoverKeyword"
            type="search"
            placeholder="按名称 / 描述 / 归属部门搜索"
            class="min-w-0 flex-1 rounded-xl border border-gray-300 px-3 py-2 text-sm"
            @keyup.enter="fetchDiscover(1)"
          />
          <button type="button" class="px-3 py-2 rounded-xl bg-primary text-white text-sm font-semibold hover:bg-primary/90" @click="fetchDiscover(1)">搜索</button>
        </div>
        <p class="text-[11px] text-gray-400 leading-relaxed">
          这里只列授权可见与 TEAM 级知识库，且只列你还没有权限的库（申请中的也算没有）。个人私有库既不会出现在这里，也无法申请——它的可见范围由归属人自己决定。
        </p>
        <p class="text-[11px] text-gray-400 leading-relaxed">
          没有知识库管理菜单？可以在「我的工作台 › 资源广场」看到完整目录（含已授权的库）并提交申请。
        </p>

        <div v-if="discoverLoading" class="py-10 text-center text-sm text-gray-400">加载中…</div>
        <div v-else-if="!discoverItems.length" class="py-10 text-center text-sm text-gray-400 italic">
          没有可发现的知识库。你可能已经拥有全部可见库的权限，或者平台还没有公共库。
        </div>
        <ul v-else class="max-h-[55vh] space-y-2 overflow-y-auto pr-1">
          <li v-for="item in discoverItems" :key="item.dataset_id" class="rounded-xl border border-gray-200 p-3 hover:border-gray-300 transition-colors">
            <div class="flex items-start justify-between gap-3">
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-2">
                  <p class="truncate text-sm font-semibold text-gray-900">{{ item.name }}</p>
                  <span
                    class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold"
                    :class="item.visibility === 'public' ? 'bg-primary/5 text-primary' : 'bg-violet-50 text-violet-600 dark:bg-violet-900/30 dark:text-violet-300'"
                  >{{ item.visibility === 'public' ? '授权可见' : 'TEAM 级' }}</span>
                </div>
                <p class="mt-1 text-xs text-gray-500 line-clamp-2 leading-relaxed">{{ item.description || '暂无描述' }}</p>

                <!-- 规模与新鲜度：判断「值不值得申请」主要看这几个数 -->
                <div class="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-gray-400">
                  <span class="inline-flex items-center gap-1">
                    <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
                      <path stroke-linecap="round" stroke-linejoin="round" d="M7 21h10a2 2 0 002-2V9l-6-6H7a2 2 0 00-2 2v14a2 2 0 002 2z" />
                    </svg>
                    {{ item.doc_count === null || item.doc_count === undefined ? '—' : item.doc_count }} 个文档
                  </span>
                  <span class="inline-flex items-center gap-1">
                    <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
                      <path stroke-linecap="round" stroke-linejoin="round" d="M4 6h16M4 12h16M4 18h10" />
                    </svg>
                    {{ item.chunk_count === null || item.chunk_count === undefined ? '—' : item.chunk_count }} 个切片
                  </span>
                  <span v-if="item.owner" class="truncate">归属 {{ item.owner }}</span>
                  <span v-if="discoverUpdatedText(item)">更新于 {{ discoverUpdatedText(item) }}</span>
                </div>

                <div v-if="item.tags && item.tags.length" class="mt-1.5 flex flex-wrap gap-1">
                  <span v-for="tag in item.tags" :key="tag" class="rounded bg-gray-100 px-1.5 py-0.5 text-[10px] text-gray-500">{{ tag }}</span>
                </div>
              </div>
              <div class="shrink-0 pt-0.5">
                <span
                  v-if="item.request_status"
                  class="text-[11px] font-semibold"
                  :class="{
                    'text-amber-600': item.request_status === 'pending',
                    'text-emerald-600': item.request_status === 'approved',
                    'text-red-500': item.request_status === 'rejected',
                    'text-gray-400': item.request_status === 'cancelled',
                  }"
                >{{ discoverStatusLabel(item.request_status) }}</span>
                <button
                  v-else
                  type="button"
                  class="rounded-lg bg-primary px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-primary/90"
                  @click="startAccessRequest(item)"
                >申请访问</button>
              </div>
            </div>
          </li>
        </ul>

        <div class="flex items-center justify-between border-t pt-2">
          <span class="text-xs text-gray-500">共 {{ discoverTotal }} 个可申请</span>
          <div class="flex items-center gap-2">
            <button type="button" class="px-2.5 py-1.5 border rounded-lg text-xs font-semibold hover:bg-gray-50 disabled:opacity-40" :disabled="discoverPage <= 1 || discoverLoading" @click="fetchDiscover(discoverPage - 1)">上一页</button>
            <span class="text-xs text-gray-600 font-mono">{{ discoverPage }} / {{ Math.max(1, Math.ceil(discoverTotal / DISCOVER_PAGE_SIZE)) }}</span>
            <button type="button" class="px-2.5 py-1.5 border rounded-lg text-xs font-semibold hover:bg-gray-50 disabled:opacity-40" :disabled="discoverPage >= Math.ceil(discoverTotal / DISCOVER_PAGE_SIZE) || discoverLoading" @click="fetchDiscover(discoverPage + 1)">下一页</button>
          </div>
        </div>
      </div>
    </Modal>

    <!-- 申请理由 -->
    <Modal mobile-sheet :show="!!applyingDataset" title="申请访问知识库" size="max-w-lg" @close="applyingDataset = null">
      <div class="space-y-3">
        <div class="rounded-xl bg-gray-50 px-3 py-2">
          <p class="text-sm font-semibold text-gray-900">{{ applyingDataset?.name }}</p>
          <p class="mt-0.5 text-xs text-gray-500">{{ applyingDataset?.description || '暂无描述' }}</p>
        </div>
        <label class="block">
          <span class="mb-1 block text-xs font-medium text-gray-700">申请理由（可选，写清楚更容易通过）</span>
          <textarea
            v-model="applyReason"
            rows="3"
            maxlength="2000"
            placeholder="例如：季度对账需要查 2024 年的报销制度"
            class="w-full rounded-lg border border-gray-300 p-3 text-sm focus:outline-none focus:ring-2 focus:ring-primary/20"
          />
        </label>
        <p class="text-[11px] text-gray-400 leading-relaxed">
          提交后由库归属人审批，通过时会直接给你加上访问授权。审批进度可以在「个人中心 → 我的申请」里看。
        </p>
        <div class="flex justify-end gap-2 border-t pt-2">
          <button type="button" class="px-3 py-1.5 rounded-lg border border-gray-200 text-sm text-gray-600 font-semibold hover:bg-gray-50" @click="applyingDataset = null">取消</button>
          <button
            type="button"
            class="px-3 py-1.5 rounded-lg bg-primary text-white text-sm font-semibold hover:bg-primary/90 disabled:opacity-50"
            :disabled="applySubmitting"
            @click="submitAccessRequest"
          >{{ applySubmitting ? '提交中…' : '提交申请' }}</button>
        </div>
      </div>
    </Modal>

    <!-- 全平台审计（管理员）：逐库的操作日志只回答"这个库发生了什么"，
         这里回答"某个人今天动了哪些库" -->
    <Modal mobile-sheet :show="showGlobalAudit" title="全平台审计日志" size="max-w-5xl" @close="showGlobalAudit = false">
      <div class="space-y-3">
        <div class="flex flex-wrap items-end gap-2 rounded-xl bg-gray-50 border border-gray-200 px-3 py-2.5">
          <label class="flex flex-col gap-1">
            <span class="text-[11px] font-medium text-gray-500">关键词（操作人 / 错误信息）</span>
            <input v-model="globalAuditKeyword" type="search" placeholder="如 alice" class="w-40 rounded-lg border border-gray-300 px-2 py-1.5 text-xs" @keyup.enter="fetchGlobalAudit(1)" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[11px] font-medium text-gray-500">开始日期</span>
            <input v-model="globalAuditStart" type="date" class="rounded-lg border border-gray-300 px-2 py-1.5 text-xs" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[11px] font-medium text-gray-500">结束日期</span>
            <input v-model="globalAuditEnd" type="date" class="rounded-lg border border-gray-300 px-2 py-1.5 text-xs" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[11px] font-medium text-gray-500">动作</span>
            <select v-model="globalAuditAction" class="rounded-lg border border-gray-300 px-2 py-1.5 text-xs">
              <option value="">全部动作</option>
              <option v-for="(label, key) in AUDIT_ACTION_LABELS" :key="key" :value="key">{{ label }}</option>
            </select>
          </label>
          <button type="button" class="px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary/90" @click="fetchGlobalAudit(1)">查询</button>
          <button type="button" class="px-3 py-1.5 rounded-lg border border-gray-200 bg-white text-xs font-semibold text-gray-600 hover:bg-gray-50" @click="exportGlobalAudit">导出 CSV</button>
        </div>

        <!-- 手机端（<768px）审计记录卡片流：6 列 whitespace-nowrap 表格在 390px 上必然横溢 -->
        <div class="max-h-[60vh] space-y-2 overflow-y-auto md:hidden">
          <div v-if="globalAuditLoading" class="rounded-xl border border-gray-200 bg-white px-3 py-8 text-center text-xs text-gray-400">加载中…</div>
          <div v-else-if="globalAuditItems.length === 0" class="rounded-xl border border-dashed border-gray-200 bg-gray-50 px-3 py-8 text-center text-xs italic text-gray-400">没有匹配的记录</div>
          <article
            v-for="item in globalAuditItems"
            :key="`m-audit-${item.id}`"
            class="space-y-1.5 rounded-xl border border-gray-200 bg-white p-3"
          >
            <div class="flex items-start justify-between gap-2">
              <span class="min-w-0 flex-1 truncate text-[12.5px] font-bold text-gray-900">{{ AUDIT_ACTION_LABELS[item.action] || item.action }}</span>
              <span
                class="shrink-0 text-[11px] font-semibold"
                :class="item.status_code === 200 ? 'text-emerald-600' : 'text-red-600'"
              >{{ item.status_code === 200 ? '成功' : (item.status_code || '失败') }}</span>
            </div>
            <p class="truncate text-[11px] text-gray-500">
              {{ item.dataset_id === '__global__' ? '（全局）' : (datasetNameById(item.dataset_id) || item.dataset_id) }}
              · {{ item.user_name || item.user_id || '-' }}
            </p>
            <p class="font-mono text-[10.5px] text-gray-400">{{ String(item.created_at || '').replace('T', ' ').slice(0, 19) }}</p>
            <p
              v-if="item.error_message || item.detail"
              class="line-clamp-2 break-words text-[11px] leading-relaxed text-gray-500"
            >{{ item.error_message || JSON.stringify(item.detail || {}) }}</p>
          </article>
        </div>

        <div class="hidden max-h-[60vh] overflow-x-auto overflow-y-auto rounded-xl border border-gray-200 md:block">
          <table class="min-w-full text-xs">
            <thead class="bg-gray-50 sticky top-0">
              <tr class="text-left text-gray-500">
                <th class="px-3 py-2 font-semibold whitespace-nowrap">时间</th>
                <th class="px-3 py-2 font-semibold whitespace-nowrap">动作</th>
                <th class="px-3 py-2 font-semibold">知识库</th>
                <th class="px-3 py-2 font-semibold whitespace-nowrap">操作人</th>
                <th class="px-3 py-2 font-semibold whitespace-nowrap">结果</th>
                <th class="px-3 py-2 font-semibold">详情</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-gray-100">
              <tr v-if="globalAuditLoading">
                <td colspan="6" class="px-3 py-8 text-center text-gray-400">加载中…</td>
              </tr>
              <tr v-else-if="globalAuditItems.length === 0">
                <td colspan="6" class="px-3 py-8 text-center text-gray-400 italic">没有匹配的记录</td>
              </tr>
              <template v-else>
              <tr v-for="item in globalAuditItems" :key="item.id" class="hover:bg-gray-50/60">
                <td class="px-3 py-2 font-mono text-gray-500 whitespace-nowrap">{{ String(item.created_at || '').replace('T', ' ').slice(0, 19) }}</td>
                <td class="px-3 py-2 whitespace-nowrap text-gray-700">{{ AUDIT_ACTION_LABELS[item.action] || item.action }}</td>
                <td class="px-3 py-2 font-mono text-gray-500">
                  <span v-if="item.dataset_id === '__global__'" class="text-gray-400">（全局）</span>
                  <span v-else>{{ datasetNameById(item.dataset_id) || item.dataset_id }}</span>
                </td>
                <td class="px-3 py-2 whitespace-nowrap text-gray-700">{{ item.user_name || item.user_id || '-' }}</td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <span v-if="item.status_code === 200" class="text-emerald-600">成功</span>
                  <span v-else class="text-red-600" :title="item.error_message || ''">{{ item.status_code || '失败' }}</span>
                </td>
                <td class="px-3 py-2 text-gray-500 max-w-[22rem] truncate" :title="JSON.stringify(item.detail || {})">{{ item.error_message || JSON.stringify(item.detail || {}) }}</td>
              </tr>
              </template>
            </tbody>
          </table>
        </div>

        <div class="flex items-center justify-between">
          <span class="text-xs text-gray-500">共 {{ globalAuditTotal }} 条</span>
          <div class="flex items-center gap-2">
            <button type="button" class="px-2.5 py-1.5 border rounded-lg text-xs font-semibold hover:bg-gray-50 disabled:opacity-40" :disabled="globalAuditPage <= 1 || globalAuditLoading" @click="fetchGlobalAudit(globalAuditPage - 1)">上一页</button>
            <span class="text-xs text-gray-600 font-mono">{{ globalAuditPage }} / {{ Math.max(1, Math.ceil(globalAuditTotal / GLOBAL_AUDIT_PAGE_SIZE)) }}</span>
            <button type="button" class="px-2.5 py-1.5 border rounded-lg text-xs font-semibold hover:bg-gray-50 disabled:opacity-40" :disabled="globalAuditPage >= Math.ceil(globalAuditTotal / GLOBAL_AUDIT_PAGE_SIZE) || globalAuditLoading" @click="fetchGlobalAudit(globalAuditPage + 1)">下一页</button>
          </div>
          <button type="button" class="px-4 py-2 rounded-xl bg-gray-900 text-white text-sm font-semibold hover:bg-gray-800" @click="showGlobalAudit = false">关闭</button>
        </div>
      </div>
    </Modal>

    <!-- View chunks modal -->
    <Modal mobile-sheet :show="showChunksModal" title="文档切片内容查看" size="max-w-4xl" @close="closeChunksModal">
      <div class="space-y-4">
        <div class="flex items-center justify-between border-b pb-3">
          <div>
            <h3 class="text-sm font-bold text-gray-900 truncate max-w-lg">{{ viewingDocument?.name }}</h3>
            <p class="text-xs text-gray-400 mt-1">
              共 {{ chunksTotal }} 个分块，当前展示第 {{ chunksPage }} 页
              <span class="ml-1 text-gray-300">·「查看原文」对 PDF 会跳到对应页，其余格式只打开文件</span>
            </p>
          </div>
          <div class="flex items-center gap-2">
            <button
              class="px-2.5 py-1.5 border rounded-lg text-xs font-semibold hover:bg-gray-50 disabled:opacity-40"
              :disabled="chunksPage <= 1 || loadingChunks"
              @click="loadChunksPage(chunksPage - 1)"
            >
              上一页
            </button>
            <span class="text-xs text-gray-600 font-medium font-mono">{{ chunksPage }} / {{ chunksTotalPages }}</span>
            <button
              class="px-2.5 py-1.5 border rounded-lg text-xs font-semibold hover:bg-gray-50 disabled:opacity-40"
              :disabled="chunksPage >= chunksTotalPages || loadingChunks"
              @click="loadChunksPage(chunksPage + 1)"
            >
              下一页
            </button>
          </div>
        </div>

        <div v-if="loadingChunks" class="py-12 text-center text-gray-400 text-sm flex flex-col items-center gap-3">
          <span class="w-6 h-6 border-2 border-primary border-t-transparent rounded-full animate-spin"></span>
          <span>加载切片数据中...</span>
        </div>
        <div v-else-if="chunksError" class="py-12 text-center text-sm flex flex-col items-center gap-2">
          <span class="text-amber-600">切片数据加载失败</span>
          <button type="button" class="text-xs font-semibold text-primary hover:underline" @click="fetchChunks">重试</button>
        </div>
        <div v-else-if="chunksList.length === 0" class="py-12 text-center text-gray-400 text-sm italic">
          暂无切片数据，可能文档尚未解析成功
        </div>
        <div v-else class="space-y-3 max-h-[60vh] overflow-y-auto pr-1">
          <div
            v-for="(chunk, idx) in chunksList"
            :key="chunk.id || idx"
            class="bg-gray-50 p-4 rounded-xl border border-gray-200 hover:border-gray-200 transition-all flex flex-col gap-2"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-bold text-gray-400 font-mono">#{{ (chunksPage - 1) * 30 + idx + 1 }} (ID: {{ chunk.id || '-' }})</span>
              <div v-if="canEdit" class="flex items-center gap-2 shrink-0">
                <label
                  class="flex items-center gap-1 text-[11px] cursor-pointer select-none"
                  :class="isChunkDisabled(chunk) ? 'text-amber-600' : 'text-gray-500'"
                  title="停用后这条切片仍保留，但不再参与召回"
                >
                  <input
                    type="checkbox"
                    class="w-3 h-3 rounded border-gray-300 text-primary focus:ring-primary cursor-pointer"
                    :checked="!isChunkDisabled(chunk)"
                    :disabled="chunkSaving"
                    @change="toggleChunk(chunk)"
                  />
                  {{ isChunkDisabled(chunk) ? '已停用' : '参与召回' }}
                </label>
                <button
                  type="button"
                  class="text-[11px] text-primary hover:underline disabled:text-gray-300 disabled:no-underline"
                  :disabled="!resolveChunkPage(chunk)"
                  :title="resolveChunkPage(chunk)
                    ? `在原文第 ${resolveChunkPage(chunk)} 页查看`
                    : '这条切片没有页码信息（纯文本类文档无法定位原页）'"
                  @click="openChunkSource(chunk)"
                >查看原文{{ resolveChunkPage(chunk) ? ` p.${resolveChunkPage(chunk)}` : '' }}</button>
                <button type="button" class="text-[11px] text-primary hover:underline" @click="startEditChunk(chunk)">编辑</button>
                <button type="button" class="text-[11px] text-red-500 hover:underline" @click="removeChunk(chunk)">删除</button>
              </div>
            </div>
            <template v-if="editingChunkId === chunk.id">
              <textarea
                v-model="editingChunkContent"
                rows="6"
                class="w-full text-xs font-mono leading-relaxed rounded-lg border border-primary/40 p-3 bg-white focus:outline-none focus:ring-2 focus:ring-primary/20"
              />
              <div class="flex items-center justify-between">
                <span class="text-[11px] text-gray-400">保存后需要数秒重建向量，期间召回可能仍是旧内容</span>
                <div class="flex gap-2">
                  <button type="button" class="px-2.5 py-1 rounded-lg border border-gray-200 text-[11px] text-gray-600 font-semibold hover:bg-white" @click="cancelEditChunk">取消</button>
                  <button
                    type="button"
                    class="px-2.5 py-1 rounded-lg bg-primary text-white text-[11px] font-semibold hover:bg-primary/90 disabled:opacity-50"
                    :disabled="chunkSaving || !editingChunkContent.trim()"
                    @click="saveChunk"
                  >{{ chunkSaving ? '保存中…' : '保存' }}</button>
                </div>
              </div>
            </template>
            <p
              v-else
              class="text-sm text-gray-700 leading-relaxed font-mono whitespace-pre-wrap select-text bg-white p-3 rounded-lg border border-gray-200/50 shadow-inner"
              :class="isChunkDisabled(chunk) ? 'opacity-60 line-through decoration-gray-300' : ''"
            >{{ chunk.content_with_weight || chunk.content || '-' }}</p>
          </div>
        </div>

        <!-- 手工补切片：把 QA / 口径 / 注意事项直接塞进知识库，不必先造个文档 -->
        <div v-if="canEdit" class="border-t pt-3">
          <div v-if="showNewChunkForm" class="space-y-2">
            <textarea
              v-model="newChunkContent"
              rows="4"
              placeholder="粘贴要补充的内容（QA、口径、注意事项均可）。新增后需要数秒重建向量。"
              class="w-full text-xs font-mono leading-relaxed rounded-lg border border-gray-300 p-3 bg-white focus:outline-none focus:ring-2 focus:ring-primary/20"
            />
            <div class="flex justify-end gap-2">
              <button
                type="button"
                class="px-3 py-1.5 rounded-lg border border-gray-200 text-xs text-gray-600 font-semibold hover:bg-gray-50"
                @click="showNewChunkForm = false; newChunkContent = ''"
              >取消</button>
              <button
                type="button"
                class="px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary/90 disabled:opacity-50"
                :disabled="chunkSaving || !newChunkContent.trim()"
                @click="createChunk"
              >{{ chunkSaving ? '新增中…' : '新增切片' }}</button>
            </div>
          </div>
          <button
            v-else
            type="button"
            class="w-full py-2 rounded-xl border border-dashed border-gray-300 text-xs font-semibold text-gray-500 hover:border-primary hover:text-primary transition-all"
            @click="showNewChunkForm = true"
          >+ 手工新增一条切片</button>
        </div>

        <div class="flex justify-end pt-2 border-t">
          <button class="px-4 py-2 rounded-xl bg-gray-900 hover:bg-gray-800 text-white text-sm font-semibold transition-all" @click="closeChunksModal">关闭</button>
        </div>
      </div>
    </Modal>

    <!-- Transfer owner modal -->
    <Modal
      mobile-sheet
      :show="showTransferOwnerModal"
      title="转移知识库归属人"
      size="max-w-lg"
      @close="closeTransferOwner"
    >
      <div class="space-y-4">
        <div class="rounded-xl bg-amber-50 border border-amber-100 px-4 py-3 text-xs text-amber-700 leading-relaxed">
          转移后，<b>你不再拥有该库的管理权</b>（不能改元数据、删库、分配授权）。<br />
          <template v-if="transferTarget && visibilityOf(transferTarget) === 'private'">
            这是<b>个人私有</b>库：原归属人会立刻失去访问，之后只有新归属人能看到。
          </template>
          <template v-else>
            授权可见 / TEAM 级的授权名单与部门可见范围不变，只是管理权换人。
          </template>
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-gray-700">搜索用户</label>
          <div class="flex gap-2">
            <input
              v-model="transferKeyword"
              type="search"
              class="min-w-0 flex-1 rounded-lg border border-gray-300 px-3 py-2 text-sm"
              placeholder="按姓名或登录名搜索"
              @keyup.enter="fetchTransferCandidates"
            />
            <button
              type="button"
              class="rounded-lg border border-gray-300 px-3 text-xs text-gray-600 hover:bg-gray-50"
              :disabled="loadingTransferCandidates"
              @click="fetchTransferCandidates"
            >
              搜索
            </button>
          </div>
        </div>

        <div class="max-h-64 overflow-y-auto rounded-xl border border-gray-200 divide-y divide-gray-100">
          <div v-if="loadingTransferCandidates" class="py-8 text-center text-xs text-gray-400">加载中...</div>
          <div v-else-if="!transferCandidates.length" class="py-8 text-center text-xs text-gray-400">
            没有匹配的启用用户
          </div>
          <button
            v-for="candidate in transferCandidates"
            :key="candidate.id"
            type="button"
            class="w-full px-4 py-2.5 text-left text-sm flex items-center justify-between hover:bg-gray-50 transition-colors"
            :class="transferUserId === candidate.id ? 'bg-primary/5' : ''"
            @click="transferUserId = candidate.id"
          >
            <span class="flex items-center gap-2 min-w-0">
              <span class="font-medium text-gray-800 truncate">{{ candidate.real_name || candidate.user_name }}</span>
              <span
                v-if="candidate.can_manage === false"
                class="shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-700"
                title="缺少 element:knowledge:edit，转移后改元数据 / 再转移 / 分配授权会被拒"
              >
                无编辑权限
              </span>
            </span>
            <span class="text-xs text-gray-400 font-mono shrink-0">{{ candidate.user_name }}</span>
          </button>
        </div>

        <div
          v-if="selectedTransferCandidate && selectedTransferCandidate.can_manage === false"
          class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-700 leading-relaxed"
        >
          该用户没有<b>知识库编辑</b>权限：转移后他能接手归属，但改元数据、再转移、分配授权仍会被拒。
          转移完成后需要管理员给他补上 <code class="font-mono">element:knowledge:edit</code>。
        </div>

        <div class="flex justify-end gap-2 pt-2 border-t">
          <button
            type="button"
            class="px-4 py-2 rounded-xl border border-gray-200 text-sm hover:bg-gray-50"
            @click="closeTransferOwner"
          >
            取消
          </button>
          <button
            type="button"
            class="px-4 py-2 rounded-xl bg-primary text-white text-sm font-semibold transition-all disabled:opacity-40"
            :disabled="!transferUserId || transferring"
            @click="submitTransferOwner"
          >
            {{ transferring ? '转移中...' : '确认转移' }}
          </button>
        </div>
      </div>
    </Modal>

    <!-- Add Permission Modal -->
    <Modal mobile-sheet :show="showAddPermissionModal" title="分配知识库授权成员" size="max-w-md" @close="closeAddPermissionModal">
      <div class="space-y-4">
        <!-- 切换类型 -->
        <div>
          <label class="block text-xs font-semibold text-gray-400 mb-1.5 select-none">成员授权类型</label>
          <div class="grid grid-cols-2 gap-2 bg-gray-50 p-1 rounded-xl border border-gray-200">
            <button 
              type="button"
              @click="assignType = 'role'; selectedCandidateIds = []"
              class="py-2 text-xs font-semibold rounded-lg transition-all cursor-pointer font-bold"
              :class="assignType === 'role' ? 'bg-white shadow text-primary' : 'text-gray-500 hover:text-gray-800'"
            >
              按角色授权 (Role)
            </button>
            <button 
              type="button"
              @click="assignType = 'user'; selectedCandidateIds = []"
              class="py-2 text-xs font-semibold rounded-lg transition-all cursor-pointer font-bold"
              :class="assignType === 'user' ? 'bg-white shadow text-primary' : 'text-gray-500 hover:text-gray-800'"
            >
              按个人授权 (User)
            </button>
          </div>
        </div>

        <!-- 搜索输入框 -->
        <div class="relative">
          <span class="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400">
             <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
               <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/>
             </svg>
          </span>
          <input 
            v-model="candidateSearchQuery"
            type="search"
            class="block w-full pl-9 pr-3 py-2 border border-gray-200 rounded-xl leading-5 bg-gray-50 placeholder-gray-400 focus:outline-none focus:ring-1 focus:ring-primary focus:border-primary sm:text-xs transition-all focus:bg-white"
            :placeholder="assignType === 'role' ? '搜索角色名称或代码...' : '搜索用户姓名、账号或部门...'"
          />
        </div>

        <!-- 候选人列表勾选 -->
        <div class="space-y-2">
          <label class="block text-xs font-semibold text-gray-400 select-none">
            选择要添加的{{ assignType === 'role' ? '角色' : '用户' }} (可多选)
          </label>
          <div class="border border-gray-200 rounded-xl max-h-[30vh] overflow-y-auto divide-y divide-gray-100 bg-white">
            <!-- 候选角色 -->
            <template v-if="assignType === 'role'">
              <div 
                v-for="r in availableRoles" 
                :key="r.id"
                class="flex items-center gap-3 p-3 hover:bg-gray-50 transition-all select-none cursor-pointer"
                @click="toggleCandidateSelection(r.id)"
              >
                <input 
                  type="checkbox" 
                  :checked="selectedCandidateIds.includes(r.id)"
                  class="rounded text-primary border-gray-300 focus:ring-primary" 
                  @click.stop="toggleCandidateSelection(r.id)"
                />
                <div class="flex flex-col">
                  <span class="text-sm font-semibold text-gray-800">{{ r.name }}</span>
                  <span class="text-[10px] text-gray-400 font-mono mt-0.5">{{ r.code }}</span>
                </div>
              </div>
              <div v-if="!availableRoles.length" class="text-xs text-gray-400 text-center py-8 select-none">
                所有角色已完成分配授权。
              </div>
            </template>

            <!-- 候选用户 -->
            <template v-if="assignType === 'user'">
              <div 
                v-for="u in availableUsers" 
                :key="u.id"
                class="flex items-center gap-3 p-3 hover:bg-gray-50 transition-all select-none cursor-pointer"
                @click="toggleCandidateSelection(u.id)"
              >
                <input 
                  type="checkbox" 
                  :checked="selectedCandidateIds.includes(u.id)"
                  class="rounded text-emerald-600 border-gray-300 focus:ring-emerald-500" 
                  @click.stop="toggleCandidateSelection(u.id)"
                />
                <div class="flex flex-col min-w-0">
                  <span class="text-sm font-semibold text-gray-800 truncate">{{ u.real_name || u.user_name }}</span>
                  <span class="text-[10px] text-gray-400 font-mono mt-0.5 truncate">{{ u.user_name }}</span>
                </div>
                <!-- 部门：授权时最难判断的就是「这个人到底在不在我要授权的部门」 -->
                <span v-if="u.departments?.length" class="ml-auto flex flex-wrap gap-1 justify-end shrink-0 max-w-[45%]">
                  <span
                    v-for="dept in u.departments"
                    :key="dept.id"
                    class="text-[10px] leading-none px-1.5 py-0.5 rounded bg-gray-100 text-gray-600 border border-gray-200/70"
                  >{{ dept.name }}</span>
                </span>
                <span v-else class="ml-auto text-[10px] text-gray-300 shrink-0">未分配部门</span>
              </div>
              <div v-if="!availableUsers.length" class="text-xs text-gray-400 text-center py-8 select-none">
                所有活跃用户已完成分配授权。
              </div>
            </template>
          </div>
        </div>

        <div class="flex justify-end gap-3 pt-2">
          <button class="px-4 py-2 rounded-xl border text-sm font-semibold hover:bg-gray-50 transition-all" @click="closeAddPermissionModal">取消</button>
          <button 
            class="px-4 py-2 rounded-xl text-sm font-semibold text-white transition-all shadow-md disabled:opacity-50 bg-primary hover:bg-primary-hover"
            :disabled="!selectedCandidateIds.length || savingPerms"
            @click="submitPermissions"
          >
            确认分配
          </button>
        </div>
      </div>
    </Modal>
  </div>
    <!-- 知识库设计规范与全流程指引 Modal -->
    <Teleport to="body">
      <div v-if="showHelp" class="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" @click.self="showHelp = false">
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-5xl h-[85vh] flex flex-col overflow-hidden border border-gray-100 animate-fade-in-up">
          <!-- Header -->
          <div class="p-6 border-b border-gray-100 flex justify-between items-center bg-emerald-50/30">
            <div class="flex items-center gap-3">
               <div class="w-10 h-10 rounded-xl bg-emerald-600 text-white flex items-center justify-center shadow-md shadow-emerald-500/20" style="background-color: #059669; color: #ffffff;">
                  <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"/></svg>
               </div>
               <div>
                 <h2 class="text-xl font-bold text-gray-900">知识库设计规范与全流程指引</h2>
                 <p class="text-xs text-gray-500 font-medium mt-0.5">从基础设施连通、切分策略定义，到多模态解析、权限下发与多智能体挂载。</p>
               </div>
            </div>
            <div class="flex items-center gap-3">
              <button
                v-if="!showKnowledgeFlowGuide"
                type="button"
                @click="restoreKnowledgeFlowGuide"
                class="inline-flex items-center gap-1 text-xs font-medium text-emerald-700 bg-emerald-100/70 hover:bg-emerald-200 px-3 py-1.5 rounded-lg transition-colors cursor-pointer"
              >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/></svg>
                <span>恢复顶部流程提示</span>
              </button>
              <button @click="showHelp = false" class="text-gray-400 hover:text-gray-600 transition-colors cursor-pointer">
                <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
              </button>
            </div>
          </div>

          <!-- Tabs -->
          <div class="flex border-b border-gray-200 bg-white px-6">
             <button 
               v-for="tab in ['flow', 'chunking', 'retrieval']" 
               :key="tab"
               @click="activeHelpTab = tab as any"
               class="px-4 py-3 text-sm font-medium border-b-2 transition-colors cursor-pointer"
               :class="activeHelpTab === tab ? 'border-emerald-600 text-emerald-700' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'"
             >
               {{ tab === 'flow' ? '全流程指引 (Workflow)' :
                  tab === 'chunking' ? '切分模板选型 (Chunk Methods)' : '检索调优与评测 (Retrieval & Rerank)' }}
             </button>
          </div>

          <!-- Content -->
          <div class="flex-1 overflow-y-auto p-6 sm:p-8 bg-gray-50/50">
             <!-- Tab 1: Workflow Flow -->
             <div v-if="activeHelpTab === 'flow'" class="space-y-6 max-w-4xl mx-auto">
                <div class="bg-gradient-to-r from-emerald-50 to-teal-50 border-l-4 border-emerald-600 p-4 rounded-r-xl shadow-sm">
                   <h3 class="font-bold text-emerald-900 mb-1">知识库 5 步全生命周期构建体系</h3>
                   <p class="text-xs text-emerald-700 leading-relaxed">
                      以 RAGFlow 为核心引擎。前置需确保系统配置连通；解析后建议先在召回测试台验证 Top-K 命中率；通过角色管理分配访问权限后挂载至智能体。
                   </p>
                </div>

                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                   <!-- Step 1 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-emerald-600 text-white flex items-center justify-center text-xs font-bold">1</span>
                            <h4 class="font-bold text-gray-900 text-sm">环境连通与库创建</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            部署 RAGFlow 并在「系统配置」填入 API 地址与密钥确保引擎连通就绪。选择通用、QA 问答对、表格等模板创建知识库或一键同步。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex items-center justify-end gap-2">
                         <button
                            type="button"
                            @click="showHelp = false; router.push('/dashboard/system?tab=configs')"
                            class="text-xs text-gray-600 hover:text-gray-900 font-medium px-2 py-1 rounded bg-gray-100 hover:bg-gray-200 cursor-pointer"
                         >
                            系统配置 &rarr;
                         </button>
                         <button
                            type="button"
                            @click="showHelp = false; openCreate()"
                            class="text-xs text-emerald-600 hover:text-emerald-800 font-bold cursor-pointer"
                         >
                            新建知识库 &rarr;
                         </button>
                      </div>
                   </div>

                   <!-- Step 2 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-primary text-white flex items-center justify-center text-xs font-bold">2</span>
                            <h4 class="font-bold text-gray-900 text-sm">文档上传与解析</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            批量上传 PDF/Word/Excel/Markdown 等；自动完成版面分析并生成 Chunks 切片，支持逐条审校与修正。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex justify-end text-xs text-gray-400">
                         左侧树选择知识库上传并启动解析
                      </div>
                   </div>

                   <!-- Step 3 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-primary text-white flex items-center justify-center text-xs font-bold">3</span>
                            <h4 class="font-bold text-gray-900 text-sm">召回测试与调优</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            输入真实业务提问验证 Top-K 向量相似度、全文检索与 Rerank 命中精度；在指标监控中心查看检索频次与命中趋势。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex items-center justify-end gap-2">
                         <button
                            type="button"
                            @click="showHelp = false; router.push('/dashboard/knowledge-metrics')"
                            class="text-xs text-gray-600 hover:text-gray-900 font-medium px-2 py-1 rounded bg-gray-100 hover:bg-gray-200 cursor-pointer"
                         >
                            指标监控 &rarr;
                         </button>
                         <button
                            type="button"
                            @click="showHelp = false; router.push('/dashboard/knowledge-retrieval-test')"
                            class="text-xs text-primary hover:text-primary-dark font-bold cursor-pointer"
                         >
                            召回测试 &rarr;
                         </button>
                      </div>
                   </div>

                   <!-- Step 4 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-primary text-white flex items-center justify-center text-xs font-bold">4</span>
                            <h4 class="font-bold text-gray-900 text-sm">权限授权与角色分配</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            配置知识库公开/私有范围与协作者读写权限；在「角色管理」中授予对应角色访问权限，确保业务人员可正常检索。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex justify-end">
                         <button
                            type="button"
                            @click="showHelp = false; router.push('/dashboard/roles')"
                            class="text-xs text-primary hover:text-primary-dark font-medium cursor-pointer"
                         >
                            前往角色管理 &rarr;
                         </button>
                      </div>
                   </div>

                   <!-- Step 5 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between md:col-span-2">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-amber-600 text-white flex items-center justify-center text-xs font-bold">5</span>
                            <h4 class="font-bold text-gray-900 text-sm">智能体挂载与知识问答</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            在「智能体中心」为目标智能体显式绑定该知识库（`dataset_ids`）；智能体在对话中自主调用 RAG 工具，生成带切片溯源的高质量回答。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex justify-end">
                         <button
                            type="button"
                            @click="showHelp = false; router.push('/dashboard/agent-management')"
                            class="text-xs text-amber-600 hover:text-amber-800 font-medium cursor-pointer"
                         >
                            前往智能体中心挂载 &rarr;
                         </button>
                      </div>
                   </div>
                </div>
             </div>

             <!-- Tab 2: Chunking Methods -->
             <div v-else-if="activeHelpTab === 'chunking'" class="space-y-4 max-w-4xl mx-auto">
                <div class="bg-white p-6 rounded-2xl border border-gray-200 shadow-sm space-y-4 text-sm text-gray-600 leading-relaxed">
                   <h4 class="font-bold text-gray-900 text-base">RAGFlow 切分策略选型推荐</h4>
                   <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                      <div class="p-3.5 bg-primary/5 rounded-xl border border-primary/10 space-y-1">
                         <span class="font-bold text-primary-dark text-sm">naive（通用分块，推荐）</span>
                         <p class="text-gray-600 leading-relaxed">适用于大部分文章、产品说明书、Wiki 文档与 Markdown。按段落标点自适应合并切分。</p>
                      </div>
                      <div class="p-3.5 bg-emerald-50/60 rounded-xl border border-emerald-100 space-y-1">
                         <span class="font-bold text-emerald-900 text-sm">qa（问答对模式）</span>
                         <p class="text-gray-600 leading-relaxed">适用于 FAQ 客服手册、常见问题解答。自动提取 Q&A 问答对并向量化 Question。</p>
                      </div>
                      <div class="p-3.5 bg-primary/5 rounded-xl border border-primary/10 space-y-1">
                         <span class="font-bold text-primary-dark text-sm">table（表格模式）</span>
                         <p class="text-gray-600 leading-relaxed">适用于 Excel、CSV、财务数据表。保留行列结构与表头，避免跨行错位。</p>
                      </div>
                      <div class="p-3.5 bg-amber-50/60 rounded-xl border border-amber-100 space-y-1">
                         <span class="font-bold text-amber-900 text-sm">laws / book（法律/长篇专著）</span>
                         <p class="text-gray-600 leading-relaxed">按法律条文、合同章节、书籍目录层级结构进行树状切分，召回定位精准。</p>
                      </div>
                   </div>
                </div>
             </div>

             <!-- Tab 3: Retrieval & Rerank -->
             <div v-else-if="activeHelpTab === 'retrieval'" class="space-y-4 max-w-4xl mx-auto">
                <div class="bg-white p-6 rounded-2xl border border-gray-200 shadow-sm space-y-4 text-sm text-gray-600 leading-relaxed">
                   <h4 class="font-bold text-gray-900 text-base">RAG 混合检索与重排（Rerank）调优最佳实践</h4>
                   <div class="space-y-3 text-xs">
                      <div class="p-3.5 bg-gray-50 rounded-xl border border-gray-100 space-y-1">
                         <span class="font-bold text-gray-800">1. 混合检索（Hybrid Search）</span>
                         <p class="text-gray-600">结合 Dense 稠密向量（语义相近）与 Sparse 稀疏关键词（精准专有名词、错误码、型号），兼顾语义与精确字面匹配。</p>
                      </div>
                      <div class="p-3.5 bg-gray-50 rounded-xl border border-gray-100 space-y-1">
                         <span class="font-bold text-gray-800">2. 重排模型（Reranker）</span>
                         <p class="text-gray-600">初筛 Top-20 后通过 Cross-Encoder 语义重排输出最终 Top-5 最强相关切片，显著压低大模型幻觉。</p>
                      </div>
                      <div class="p-3.5 bg-gray-50 rounded-xl border border-gray-100 space-y-1">
                         <span class="font-bold text-gray-800">3. 召回测试验证</span>
                         <p class="text-gray-600">在上线前务必通过「知识库召回测试」验证关键高频提问的匹配分数（建议相似度 > 0.65）。</p>
                      </div>
                   </div>
                </div>
             </div>
          </div>
        </div>
</div>
    </Teleport>

  <!-- 编辑权限范围设置：详情页与列表页共用同一个弹窗。
       必须挂在根级：放进帮助面板/抽屉的分支里，分支不渲染时点按钮就没反应。 -->
  <KnowledgeEditPolicyDialog
    :show="showEditPolicyDialog"
    :dataset="editPolicyTarget"
    @close="showEditPolicyDialog = false"
    @saved="onEditPolicySaved"
  />
</template>

<style scoped>
/* ---------- 顶部标题卡 ----------
   卡片底色/光晕在全局 .hero-surface（style.css），底部剪影在
   components/common/HeroSilhouette.vue —— 四个页面共用同一套配方。 */

/* slide-down vertical transitions */
.slide-down-enter-active,
.slide-down-leave-active {
  transition: max-height 0.25s ease-in-out, opacity 0.2s ease-in-out;
  max-height: 1000px;
}

.drawer-slide-enter-active,
.drawer-slide-leave-active {
  transition: transform 0.2s cubic-bezier(0.4, 0, 0.2, 1), opacity 0.2s ease;
}

.drawer-slide-enter-from,
.drawer-slide-leave-to {
  transform: translateX(24px);
  opacity: 0;
}

.slide-down-enter-from,
.slide-down-leave-to {
  max-height: 0;
  opacity: 0;
}
</style>
