<script setup lang="ts">
/**
 * 应用管理中心四栏：概览 / 应用 / 审核 / 成员（对齐商店原型）。
 * 上架 / 启停 / 绑定仍进 AppCenterAdminDetail；列表支持快捷审核与上下架。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { appCenterApi, type AppCenterAdminStats, type AppCenterRecord } from '../api/appCenter'
import { portalApi, type User } from '../api/portal'
import { useToast } from '../composables/useToast'
import AppCenterFlowGuideBanner from '../components/apps/AppCenterFlowGuideBanner.vue'
import { formatAppCenterAuditLine } from '../utils/appCenterAuditCopy'
import type { AppCenterAuditItem } from '../api/appCenter'

type AdminTab = 'overview' | 'apps' | 'review' | 'users'
type AppsFilter = 'all' | 'published' | 'draft' | 'unpublished'

const ADMIN_TABS: { id: AdminTab; label: string }[] = [
  { id: 'overview', label: '数据概览' },
  { id: 'apps', label: '应用管理' },
  { id: 'review', label: '审核中心' },
  { id: 'users', label: '用户管理' },
]

const APPS_FILTERS: { key: AppsFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'published', label: '已上架' },
  { key: 'draft', label: '待审核' },
  { key: 'unpublished', label: '已下架' },
]

const CATEGORY_OPTIONS = ['审批协作', '数据分析', '消息通知', '运维工具'] as const
const ICON_OPTIONS = ['approval', 'chart', 'inbox', 'tools'] as const
const TONE_OPTIONS = ['blue', 'emerald', 'amber', 'slate'] as const

const router = useRouter()
const route = useRoute()
const { showToast } = useToast()

const loading = ref(false)
const items = ref<AppCenterRecord[]>([])
const stats = ref<AppCenterAdminStats>({
  total: 0,
  published: 0,
  pending: 0,
  unpublished: 0,
  runtime_off: 0,
})
const auditItems = ref<AppCenterAuditItem[]>([])
const users = ref<User[]>([])
const usersLoading = ref(false)
const query = ref('')
const appsFilter = ref<AppsFilter>('all')
const adminTab = ref<AdminTab>('overview')
const actingId = ref('')

const showRegister = ref(false)
const registering = ref(false)
const pathTouched = ref(false)
const registerFieldError = ref('')
const registerForm = ref({
  app_id: '',
  name: '',
  path: '',
  description: '',
  category: '',
  icon: 'tools',
  tone: 'slate',
})

const pendingCount = computed(
  () => items.value.filter((r) => r.listing_status === 'draft').length,
)

const filteredApps = computed(() => {
  let rows = items.value
  const q = query.value.trim().toLowerCase()
  if (q) {
    rows = rows.filter(
      (r) =>
        r.name.toLowerCase().includes(q) ||
        r.app_id.toLowerCase().includes(q) ||
        String(r.publisher || '').toLowerCase().includes(q),
    )
  }
  if (appsFilter.value === 'all') return rows
  return rows.filter((r) => r.listing_status === appsFilter.value)
})

const pendingApps = computed(() =>
  items.value.filter((r) => r.listing_status === 'draft'),
)

watch(
  () => registerForm.value.app_id,
  (id) => {
    if (pathTouched.value) return
    const slug = id.trim()
    registerForm.value.path = slug ? `/dashboard/apps/${slug}` : ''
  },
)

watch(
  () => route.query.tab,
  (tab) => {
    if (tab === 'overview' || tab === 'apps' || tab === 'review' || tab === 'users') {
      adminTab.value = tab
    }
  },
  { immediate: true },
)

function switchTab(tab: AdminTab) {
  adminTab.value = tab
  void router.replace({ query: { ...route.query, tab } })
  if (tab === 'users' && !users.value.length) void loadUsers()
}

function listingLabel(status: string | undefined): string {
  if (status === 'published') return '已上架'
  if (status === 'unpublished') return '已下架'
  return '待审核'
}

function listingBadgeClass(status: string | undefined): string {
  if (status === 'published') return 'bg-emerald-50 text-emerald-600 dark:bg-emerald-950/40 dark:text-emerald-300'
  if (status === 'unpublished') return 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'
  return 'bg-amber-50 text-amber-600 dark:bg-amber-950/40 dark:text-amber-300'
}

function visibilityHint(row: AppCenterRecord): string {
  const mode = row.visibility_mode || 'all'
  if (mode === 'all') return '全员可见'
  if (mode === 'dept') return `部门:${row.visibility_scope || '—'}`
  if (mode === 'role') return `角色:${row.visibility_scope || '—'}`
  return String(mode)
}

function filterCount(key: AppsFilter): number {
  if (key === 'all') return items.value.length
  return items.value.filter((r) => r.listing_status === key).length
}

function openConfig(row: AppCenterRecord) {
  void router.push({ name: 'AppCenterAdminDetail', params: { appId: row.app_id } })
}

function resetRegisterForm() {
  pathTouched.value = false
  registerFieldError.value = ''
  registerForm.value = {
    app_id: '',
    name: '',
    path: '',
    description: '',
    category: '',
    icon: 'tools',
    tone: 'slate',
  }
}

function openRegister() {
  resetRegisterForm()
  showRegister.value = true
}

function registerErrMsg(e: unknown, fallback: string): string {
  const err = e as { response?: { data?: { detail?: { message?: string; code?: string } | string } } }
  const detail = err?.response?.data?.detail
  if (detail && typeof detail === 'object' && detail.message) return String(detail.message)
  if (typeof detail === 'string' && detail) return detail
  return fallback
}

async function submitRegister() {
  const appId = registerForm.value.app_id.trim()
  const name = registerForm.value.name.trim()
  const path = registerForm.value.path.trim()
  registerFieldError.value = ''
  if (!appId || !name || !path) {
    showToast('请填写 app_id、名称与入口路径', 'error')
    return
  }
  if (!path.startsWith('/')) {
    showToast('入口路径须以 / 开头', 'error')
    return
  }
  registering.value = true
  try {
    const desc = registerForm.value.description.trim()
    const category = registerForm.value.category.trim()
    await appCenterApi.adminCreateApp({
      app_id: appId,
      name,
      path,
      description: desc || undefined,
      category: category || undefined,
      icon: registerForm.value.icon || undefined,
      tone: registerForm.value.tone || undefined,
    })
    showToast('应用已登记', 'success')
    showRegister.value = false
    void router.push({ name: 'AppCenterAdminDetail', params: { appId } })
  } catch (e: unknown) {
    const status = (e as { response?: { status?: number } })?.response?.status
    const msg = registerErrMsg(e, '登记失败')
    if (status === 409) {
      registerFieldError.value = msg || '该 app_id 已存在'
    }
    showToast(msg, 'error')
  } finally {
    registering.value = false
  }
}

async function reviewApp(row: AppCenterRecord, action: 'approve' | 'reject') {
  actingId.value = `${row.app_id}:${action}`
  try {
    await appCenterApi.adminReview(row.app_id, action)
    showToast(
      action === 'approve' ? `已通过并上架「${row.name}」` : `已拒绝「${row.name}」`,
      'success',
    )
    await load()
  } catch (e: unknown) {
    showToast(registerErrMsg(e, '审核失败'), 'error')
  } finally {
    actingId.value = ''
  }
}

async function setListingQuick(row: AppCenterRecord, status: 'published' | 'unpublished') {
  actingId.value = `${row.app_id}:listing`
  try {
    await appCenterApi.setListing(row.app_id, status)
    showToast(status === 'published' ? `已上架「${row.name}」` : `已下架「${row.name}」`, 'success')
    await load()
  } catch (e: unknown) {
    showToast(registerErrMsg(e, '操作失败'), 'error')
  } finally {
    actingId.value = ''
  }
}

async function loadUsers() {
  usersLoading.value = true
  try {
    const { data } = await portalApi.getUsers({ page: 1, size: 50 })
    const body = data?.data ?? data
    users.value = Array.isArray((body as { items?: User[] })?.items)
      ? ((body as { items: User[] }).items)
      : []
  } catch {
    users.value = []
    showToast('加载成员失败', 'error')
  } finally {
    usersLoading.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const [listData, statsData, auditData] = await Promise.all([
      appCenterApi.adminListApps(),
      appCenterApi.adminStats(),
      appCenterApi.adminListAudit({ limit: 8 }),
    ])
    items.value = listData.items || []
    stats.value = statsData
    auditItems.value = auditData.items || []
  } catch (e: unknown) {
    showToast(registerErrMsg(e, '加载应用列表失败'), 'error')
  } finally {
    loading.value = false
  }
}

const APP_ADMIN_FLOW_GUIDE_KEY = 'nanzi_app_admin_flow_guide_dismissed'
const showAppAdminFlowGuide = ref(localStorage.getItem(APP_ADMIN_FLOW_GUIDE_KEY) !== 'true')

const handleCloseAppAdminFlowGuide = () => {
  showAppAdminFlowGuide.value = false
}

const handleDismissAppAdminFlowGuide = () => {
  showAppAdminFlowGuide.value = false
  localStorage.setItem(APP_ADMIN_FLOW_GUIDE_KEY, 'true')
}

const restoreAppAdminFlowGuide = () => {
  localStorage.removeItem(APP_ADMIN_FLOW_GUIDE_KEY)
  showAppAdminFlowGuide.value = true
}

const handleAppAdminBannerAction = (type: 'register' | 'admin' | 'open-expense' | 'refresh') => {
  if (type === 'register') openRegister()
  else if (type === 'refresh') void load()
}

function appDisplayName(appId: string): string {
  const hit = items.value.find((row) => row.app_id === appId)
  return (hit?.name || '').trim() || appId
}

function auditText(item: AppCenterAuditItem): string {
  return formatAppCenterAuditLine({
    action: item.action,
    appId: item.app_id,
    appName: appDisplayName(item.app_id),
    detail: item.detail,
    statusCode: item.status_code,
  })
}

onMounted(() => {
  void load()
  if (adminTab.value === 'users') void loadUsers()
})
</script>

<template>
  <div class="flex min-h-0 flex-col gap-4 lg:flex-row">
    <!-- 左侧四栏：对齐发现页密度 -->
    <aside class="shrink-0 lg:w-40">
      <header class="mb-3 flex items-center justify-between gap-2 lg:mb-3">
        <div class="min-w-0">
          <h1 class="text-xl font-bold text-gray-900 dark:text-gray-100 sm:text-2xl">应用管理</h1>
          <p class="mt-0.5 hidden text-xs text-gray-500 sm:block">概览 · 应用 · 审核 · 成员</p>
        </div>
        <button
          v-if="!showAppAdminFlowGuide"
          type="button"
          class="shrink-0 text-xs font-medium text-gray-500 underline-offset-2 hover:text-blue-600 hover:underline"
          title="重新在页面顶部显示流程引导"
          @click="restoreAppAdminFlowGuide"
        >
          显示指引
        </button>
      </header>
      <nav class="flex gap-1 overflow-x-auto border-b border-gray-200 pb-px lg:flex-col lg:gap-0.5 lg:border-0 lg:pb-0 dark:border-gray-800 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <button
          v-for="t in ADMIN_TABS"
          :key="t.id"
          type="button"
          class="flex shrink-0 items-center gap-2 px-2.5 py-2 text-sm whitespace-nowrap transition-colors lg:w-full lg:rounded-lg"
          :class="
            adminTab === t.id
              ? 'border-b-2 border-blue-600 font-semibold text-blue-700 lg:border-0 lg:bg-gray-100 lg:text-gray-900 dark:border-blue-400 dark:text-blue-300 dark:lg:bg-gray-800 dark:lg:text-gray-100'
              : 'border-b-2 border-transparent text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-100 lg:hover:bg-gray-50 dark:lg:hover:bg-gray-800/60'
          "
          @click="switchTab(t.id)"
        >
          <span class="min-w-0 flex-1 text-left">{{ t.label }}</span>
          <span
            v-if="t.id === 'review' && pendingCount"
            class="rounded px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-amber-700 bg-amber-50 dark:bg-amber-950/40 dark:text-amber-300"
          >
            {{ pendingCount }}
          </span>
        </button>
      </nav>
      <div class="mt-3 hidden gap-1.5 lg:flex lg:flex-col">
        <button
          type="button"
          class="rounded-lg bg-gray-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900"
          @click="openRegister"
        >
          登记应用
        </button>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2.5 py-1.5 text-xs text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
          :disabled="loading"
          @click="load"
        >
          刷新
        </button>
      </div>
    </aside>

    <div class="min-w-0 flex-1 space-y-3">
      <div class="flex flex-wrap items-center justify-end gap-2 lg:hidden">
        <button
          type="button"
          class="rounded-lg bg-gray-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-gray-800"
          @click="openRegister"
        >
          登记应用
        </button>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2.5 py-1.5 text-xs text-gray-600 dark:border-gray-700"
          :disabled="loading"
          @click="load"
        >
          刷新
        </button>
      </div>

      <div v-if="showAppAdminFlowGuide" class="flex-shrink-0">
        <AppCenterFlowGuideBanner
          mode="admin"
          @action="handleAppAdminBannerAction"
          @close="handleCloseAppAdminFlowGuide"
          @dismiss="handleDismissAppAdminFlowGuide"
        />
      </div>

      <div v-if="loading && !items.length" class="rounded-xl border border-dashed border-gray-200 py-12 text-center text-sm text-gray-400">
        加载中…
      </div>

      <!-- 概览：一行数字 + 最近操作，不做仪表盘柱图 -->
      <template v-else-if="adminTab === 'overview'">
        <div class="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-xl border border-gray-200 bg-white px-3.5 py-2.5 text-sm dark:border-gray-800 dark:bg-gray-900/40">
          <span class="text-gray-500">共 <strong class="tabular-nums text-gray-900 dark:text-gray-100">{{ stats.total }}</strong> 个应用</span>
          <span class="text-gray-500">已上架 <strong class="tabular-nums text-gray-900 dark:text-gray-100">{{ stats.published }}</strong></span>
          <span class="text-gray-500">待审核 <strong class="tabular-nums text-gray-900 dark:text-gray-100">{{ stats.pending }}</strong></span>
          <span class="text-gray-500">已下架 <strong class="tabular-nums text-gray-900 dark:text-gray-100">{{ stats.unpublished }}</strong></span>
          <span class="text-gray-500">运行停用 <strong class="tabular-nums text-gray-900 dark:text-gray-100">{{ stats.runtime_off }}</strong></span>
          <button
            type="button"
            class="ml-auto text-xs font-medium text-blue-600 hover:underline"
            @click="switchTab(stats.pending ? 'review' : 'apps')"
          >
            {{ stats.pending ? '去处理审核 ›' : '去管理应用 ›' }}
          </button>
        </div>
        <div class="rounded-xl border border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900/40">
          <div class="flex items-center justify-between border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
            <h4 class="text-sm font-semibold text-gray-900 dark:text-gray-100">最近操作</h4>
            <span class="text-[11px] text-gray-400">{{ auditItems.length ? `近 ${auditItems.length} 条` : '' }}</span>
          </div>
          <ul v-if="auditItems.length" class="divide-y divide-gray-50 dark:divide-gray-800">
            <li
              v-for="a in auditItems"
              :key="a.id"
              class="flex min-w-0 items-baseline gap-3 px-3.5 py-2 text-sm"
            >
              <div class="min-w-0 flex-1 truncate text-gray-800 dark:text-gray-200">{{ auditText(a) }}</div>
              <div class="shrink-0 text-[11px] text-gray-400">
                {{ a.user_name || '系统' }} · {{ a.created_at || '—' }}
              </div>
            </li>
          </ul>
          <p v-else class="px-3.5 py-8 text-center text-sm text-gray-400">暂无近期操作</p>
        </div>
      </template>

      <!-- 应用管理 -->
      <template v-else-if="adminTab === 'apps'">
        <div class="overflow-hidden rounded-xl border border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900/40">
          <div class="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 px-3 py-2.5 dark:border-gray-800">
            <div class="flex flex-wrap gap-1">
              <button
                v-for="chip in APPS_FILTERS"
                :key="chip.key"
                type="button"
                class="rounded-md border px-2.5 py-1 text-xs font-medium transition"
                :class="
                  appsFilter === chip.key
                    ? 'border-blue-600 bg-blue-50 text-blue-700 dark:border-blue-500 dark:bg-blue-950/40 dark:text-blue-300'
                    : 'border-gray-200 text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:text-gray-300'
                "
                @click="appsFilter = chip.key"
              >
                {{ chip.label }} {{ filterCount(chip.key) }}
              </button>
            </div>
            <label class="relative block w-full sm:w-52">
              <span class="sr-only">搜索名称或 app_id</span>
              <input
                v-model="query"
                type="search"
                placeholder="搜索名称或标识"
                class="w-full rounded-lg border border-gray-200 bg-white py-1.5 pl-2.5 pr-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
              />
            </label>
          </div>

          <div v-if="!items.length" class="px-4 py-12 text-center">
            <p class="text-sm text-gray-500">还没有登记应用</p>
            <button type="button" class="mt-2 text-xs font-semibold text-blue-600 hover:underline" @click="openRegister">
              去登记
            </button>
          </div>
          <div v-else-if="!filteredApps.length" class="px-4 py-10 text-center text-sm text-gray-400">
            没有匹配的应用
          </div>
          <div v-else class="overflow-x-auto">
            <table class="w-full min-w-[680px] text-sm">
              <thead>
                <tr class="border-b border-gray-100 text-left text-xs text-gray-400 dark:border-gray-800">
                  <th class="px-3.5 py-2 font-medium">应用</th>
                  <th class="hidden px-3 py-2 font-medium md:table-cell">发布方</th>
                  <th class="hidden px-3 py-2 font-medium lg:table-cell">分类</th>
                  <th class="px-3 py-2 font-medium">状态</th>
                  <th class="px-3.5 py-2 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in filteredApps"
                  :key="row.app_id"
                  class="border-b border-gray-50 hover:bg-gray-50/70 dark:border-gray-900 dark:hover:bg-gray-900/40"
                >
                  <td class="px-3.5 py-2.5">
                    <div class="min-w-0">
                      <div class="truncate font-medium text-gray-900 dark:text-gray-100">{{ row.name }}</div>
                      <div class="truncate text-[11px] text-gray-400">{{ row.app_id }}</div>
                    </div>
                  </td>
                  <td class="hidden px-3 py-2.5 text-gray-600 md:table-cell dark:text-gray-400">
                    {{ row.publisher || '—' }}
                  </td>
                  <td class="hidden px-3 py-2.5 text-gray-600 lg:table-cell dark:text-gray-400">
                    {{ row.category || '—' }}
                  </td>
                  <td class="px-3 py-2.5">
                    <span class="rounded px-1.5 py-0.5 text-xs font-medium" :class="listingBadgeClass(row.listing_status)">
                      {{ listingLabel(row.listing_status) }}
                    </span>
                  </td>
                  <td class="px-3.5 py-2.5 text-right whitespace-nowrap">
                    <template v-if="row.listing_status === 'draft'">
                      <button
                        type="button"
                        class="mr-2 text-xs font-medium text-emerald-600 hover:underline disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="reviewApp(row, 'approve')"
                      >
                        通过
                      </button>
                      <button
                        type="button"
                        class="text-xs font-medium text-rose-600 hover:underline disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="reviewApp(row, 'reject')"
                      >
                        拒绝
                      </button>
                    </template>
                    <template v-else-if="row.listing_status === 'published'">
                      <button
                        type="button"
                        class="mr-2 text-xs font-medium text-gray-600 hover:underline disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="setListingQuick(row, 'unpublished')"
                      >
                        下架
                      </button>
                      <button
                        type="button"
                        class="text-xs font-medium text-blue-600 hover:underline"
                        @click="openConfig(row)"
                      >
                        配置
                      </button>
                    </template>
                    <template v-else>
                      <button
                        type="button"
                        class="mr-2 text-xs font-medium text-blue-600 hover:underline disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="setListingQuick(row, 'published')"
                      >
                        上架
                      </button>
                      <button
                        type="button"
                        class="text-xs font-medium text-blue-600 hover:underline"
                        @click="openConfig(row)"
                      >
                        配置
                      </button>
                    </template>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>

      <!-- 审核中心 -->
      <template v-else-if="adminTab === 'review'">
        <div class="rounded-xl border border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900/40">
          <div class="flex items-center justify-between border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
            <h4 class="text-sm font-semibold text-gray-900 dark:text-gray-100">待审核</h4>
            <span class="text-xs text-gray-400">{{ pendingApps.length }} 个待处理</span>
          </div>
          <div v-if="!pendingApps.length" class="px-3.5 py-10 text-center text-sm text-gray-400">
            暂无待审申请
          </div>
          <ul v-else class="divide-y divide-gray-50 dark:divide-gray-800">
            <li
              v-for="row in pendingApps"
              :key="row.app_id"
              class="flex flex-col gap-2 px-3.5 py-3 sm:flex-row sm:items-center sm:gap-4"
            >
              <div class="min-w-0 flex-1">
                <div class="truncate text-sm font-medium text-gray-900 dark:text-gray-100">
                  {{ row.name }}
                  <span class="ml-1 text-xs font-normal text-gray-400">{{ row.app_id }}</span>
                </div>
                <div class="mt-0.5 text-xs text-gray-500">
                  {{ row.publisher || '—' }} · {{ row.category || '未分类' }}
                  <template v-if="row.external_url"> · 外链</template>
                  · {{ visibilityHint(row) }}
                  · {{ row.sso_enabled !== false ? 'SSO 免登' : '需二次登录' }}
                </div>
                <p class="mt-1 line-clamp-1 text-xs text-gray-500">
                  {{ row.description || '无简介' }}
                </p>
              </div>
              <div class="flex shrink-0 gap-3">
                <button
                  type="button"
                  class="text-xs font-medium text-emerald-600 hover:underline disabled:opacity-50"
                  :disabled="!!actingId"
                  @click="reviewApp(row, 'approve')"
                >
                  通过
                </button>
                <button
                  type="button"
                  class="text-xs font-medium text-rose-600 hover:underline disabled:opacity-50"
                  :disabled="!!actingId"
                  @click="reviewApp(row, 'reject')"
                >
                  拒绝
                </button>
              </div>
            </li>
          </ul>
        </div>
      </template>

      <!-- 用户管理 -->
      <template v-else>
        <div class="overflow-hidden rounded-xl border border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900/40">
          <div class="flex items-center justify-between border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
            <h4 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
              成员
              <span class="ml-1 text-xs font-normal text-gray-400">{{ users.length }} 人</span>
            </h4>
            <button
              type="button"
              class="rounded-lg border border-gray-200 px-2.5 py-1 text-xs text-gray-600 hover:bg-gray-50 dark:border-gray-700"
              :disabled="usersLoading"
              @click="loadUsers"
            >
              {{ usersLoading ? '加载中…' : '刷新' }}
            </button>
          </div>
          <div v-if="usersLoading && !users.length" class="py-10 text-center text-sm text-gray-400">加载成员…</div>
          <div v-else-if="!users.length" class="py-10 text-center text-sm text-gray-400">暂无成员数据</div>
          <div v-else class="overflow-x-auto">
            <table class="w-full min-w-[520px] text-sm">
              <thead>
                <tr class="border-b border-gray-100 text-left text-xs text-gray-400 dark:border-gray-800">
                  <th class="px-3.5 py-2 font-medium">成员</th>
                  <th class="hidden px-3 py-2 font-medium md:table-cell">邮箱</th>
                  <th class="px-3 py-2 font-medium">角色</th>
                  <th class="px-3 py-2 font-medium">状态</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="u in users"
                  :key="u.id"
                  class="border-b border-gray-50 dark:border-gray-900"
                >
                  <td class="px-3.5 py-2.5 font-medium text-gray-900 dark:text-gray-100">
                    {{ u.real_name || u.user_name }}
                  </td>
                  <td class="hidden px-3 py-2.5 text-gray-600 md:table-cell dark:text-gray-400">
                    {{ u.email || '—' }}
                  </td>
                  <td class="px-3 py-2.5 text-xs text-gray-600 dark:text-gray-400">
                    {{ u.role || '—' }}
                  </td>
                  <td class="px-3 py-2.5">
                    <span :class="u.is_active ? 'text-xs text-emerald-600' : 'text-xs text-gray-400'">
                      {{ u.is_active ? '启用中' : '已禁用' }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </div>

    <!-- 登记应用弹窗（契约保留文案） -->
    <div
      v-if="showRegister"
      class="fixed inset-0 z-40 flex items-center justify-center bg-gray-900/40 p-4 dark:bg-black/50"
      @click.self="showRegister = false"
    >
      <div
        class="flex max-h-[min(90vh,640px)] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-gray-200 bg-white shadow-xl dark:border-gray-700 dark:bg-gray-900"
        role="dialog"
        aria-labelledby="register-app-title"
      >
        <div class="border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <h2 id="register-app-title" class="text-lg font-semibold text-gray-900 dark:text-gray-100">
            登记应用
          </h2>
          <p class="mt-0.5 text-xs text-gray-500">登记目录元数据；运行与上架在配置页完成。</p>
        </div>
        <div class="space-y-3 overflow-y-auto px-5 py-4">
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">app_id</label>
            <input
              v-model="registerForm.app_id"
              type="text"
              placeholder="如 expense-report"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 font-mono text-sm shadow-xs focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60"
              :class="registerFieldError ? 'border-rose-300' : ''"
            />
            <p v-if="registerFieldError" class="mt-1 text-xs text-rose-600">{{ registerFieldError }}</p>
            <p v-else class="mt-1 text-xs text-gray-500">创建后不建议修改；与前端路由约定一致。</p>
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">显示名称</label>
            <input
              v-model="registerForm.name"
              type="text"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-900/60"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">入口路径 path</label>
            <input
              v-model="registerForm.path"
              type="text"
              placeholder="/dashboard/apps/…"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 font-mono text-sm dark:border-gray-700 dark:bg-gray-900/60"
              @input="pathTouched = true"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">简介（可选）</label>
            <textarea
              v-model="registerForm.description"
              rows="2"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-900/60"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">分类（可选）</label>
            <select
              v-model="registerForm.category"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-900/60"
            >
              <option value="">未分类</option>
              <option v-for="cat in CATEGORY_OPTIONS" :key="cat" :value="cat">{{ cat }}</option>
            </select>
          </div>
          <div class="grid grid-cols-2 gap-3">
            <div>
              <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">图标</label>
              <select
                v-model="registerForm.icon"
                class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-900/60"
              >
                <option v-for="ic in ICON_OPTIONS" :key="ic" :value="ic">{{ ic }}</option>
              </select>
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">色调</label>
              <select
                v-model="registerForm.tone"
                class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-900/60"
              >
                <option v-for="t in TONE_OPTIONS" :key="t" :value="t">{{ t }}</option>
              </select>
            </div>
          </div>
        </div>
        <div class="flex justify-end gap-2 border-t border-gray-200 bg-gray-50 px-5 py-3 dark:border-gray-800 dark:bg-gray-900/80">
          <button
            type="button"
            class="rounded-lg px-3 py-2 text-sm font-medium text-gray-700 ring-1 ring-inset ring-gray-200"
            :disabled="registering"
            @click="showRegister = false"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            :disabled="registering"
            @click="submitRegister"
          >
            {{ registering ? '提交中…' : '登记' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
