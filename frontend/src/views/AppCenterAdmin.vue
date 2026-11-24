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
import {
  APP_CENTER_TONE_CLASS,
  type AppCenterTone,
} from '../constants/appCenterCatalog'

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
const auditItems = ref<{ id: number; app_id: string; action: string; user_name?: string | null; created_at?: string | null }[]>([])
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

function toneClass(row: AppCenterRecord): string {
  const tone = String(row.tone || 'slate') as AppCenterTone
  return APP_CENTER_TONE_CLASS[tone]?.iconBg || APP_CENTER_TONE_CLASS.slate.iconBg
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

function auditText(item: { action: string; app_id: string }): string {
  const map: Record<string, string> = {
    listing: '上架状态变更',
    runtime: '运行启停',
    binding: '能力绑定',
    review: '审核',
    create: '登记应用',
    meta: '元数据更新',
    publish_submit: '开发者提交审核',
  }
  return `${map[item.action] || item.action} · ${item.app_id}`
}

onMounted(() => {
  void load()
  if (adminTab.value === 'users') void loadUsers()
})
</script>

<template>
  <div class="flex min-h-0 flex-col gap-4 lg:flex-row">
    <!-- 左侧四栏导航 -->
    <aside class="shrink-0 lg:w-44">
      <header class="mb-3 flex items-center justify-between gap-2 lg:mb-4">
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
      <nav class="flex gap-1 overflow-x-auto lg:flex-col lg:gap-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <button
          v-for="t in ADMIN_TABS"
          :key="t.id"
          type="button"
          class="flex shrink-0 items-center gap-2.5 rounded-xl px-3 py-2.5 text-sm whitespace-nowrap transition-colors lg:w-full"
          :class="
            adminTab === t.id
              ? 'bg-blue-50 font-semibold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
              : 'text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800'
          "
          @click="switchTab(t.id)"
        >
          <span class="min-w-0 flex-1 text-left">{{ t.label }}</span>
          <span
            v-if="t.id === 'review' && pendingCount"
            class="rounded-md bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-600"
          >
            {{ pendingCount }}
          </span>
        </button>
      </nav>
      <div class="mt-4 hidden gap-2 lg:flex lg:flex-col">
        <button
          type="button"
          class="rounded-xl bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700"
          @click="openRegister"
        >
          登记应用
        </button>
        <button
          type="button"
          class="rounded-xl border border-gray-200 px-3 py-2 text-sm text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300"
          :disabled="loading"
          @click="load"
        >
          刷新
        </button>
      </div>
    </aside>

    <div class="min-w-0 flex-1 space-y-4">
      <div class="flex flex-wrap items-center justify-end gap-2 lg:hidden">
        <button
          type="button"
          class="rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700"
          @click="openRegister"
        >
          登记应用
        </button>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-3 py-2 text-sm text-gray-600 dark:border-gray-700"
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

      <div v-if="loading && !items.length" class="rounded-2xl border border-dashed border-gray-200 py-16 text-center text-sm text-gray-400">
        加载中…
      </div>

      <!-- 概览 -->
      <template v-else-if="adminTab === 'overview'">
        <div class="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div
            v-for="card in [
              { label: '应用总数', value: stats.total, tone: 'from-blue-500 to-violet-500' },
              { label: '已上架', value: stats.published, tone: 'from-emerald-400 to-teal-500' },
              { label: '待审核', value: stats.pending, tone: 'from-amber-400 to-orange-500' },
              { label: '运行停用', value: stats.runtime_off, tone: 'from-slate-400 to-slate-600' },
            ]"
            :key="card.label"
            class="rounded-2xl border border-gray-100 bg-white p-4 shadow-sm dark:border-gray-800 dark:bg-gray-950/40"
          >
            <div
              class="mb-3 flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br text-xs font-bold text-white"
              :class="card.tone"
            >
              {{ card.label.slice(0, 1) }}
            </div>
            <div class="text-2xl font-bold text-gray-900 dark:text-gray-100">{{ card.value }}</div>
            <div class="mt-0.5 text-xs text-gray-500">{{ card.label }}</div>
          </div>
        </div>
        <div class="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div class="rounded-2xl border border-gray-100 bg-white p-5 shadow-sm dark:border-gray-800 dark:bg-gray-950/40 lg:col-span-2">
            <h4 class="mb-3 font-bold text-gray-900 dark:text-gray-100">状态分布</h4>
            <div class="flex h-40 items-end gap-3">
              <div
                v-for="bar in [
                  { label: '上架', value: stats.published, color: 'bg-emerald-400/80' },
                  { label: '待审', value: stats.pending, color: 'bg-amber-400/80' },
                  { label: '下架', value: stats.unpublished, color: 'bg-slate-300' },
                ]"
                :key="bar.label"
                class="flex h-full flex-1 flex-col items-center justify-end gap-1.5"
              >
                <span class="text-xs text-gray-400">{{ bar.value }}</span>
                <div
                  class="w-full rounded-t-lg"
                  :class="bar.color"
                  :style="{ height: `${Math.max(8, stats.total ? (bar.value / stats.total) * 100 : 8)}%` }"
                />
                <span class="text-xs text-gray-400">{{ bar.label }}</span>
              </div>
            </div>
          </div>
          <div class="rounded-2xl border border-gray-100 bg-white p-5 shadow-sm dark:border-gray-800 dark:bg-gray-950/40">
            <h4 class="mb-3 font-bold text-gray-900 dark:text-gray-100">最近审计</h4>
            <ul v-if="auditItems.length" class="space-y-3 text-sm">
              <li v-for="a in auditItems" :key="a.id" class="min-w-0">
                <div class="truncate font-medium text-gray-800 dark:text-gray-200">{{ auditText(a) }}</div>
                <div class="text-xs text-gray-400">
                  {{ a.user_name || '系统' }} · {{ a.created_at || '—' }}
                </div>
              </li>
            </ul>
            <p v-else class="py-8 text-center text-sm text-gray-400">暂无近期审计</p>
          </div>
        </div>
      </template>

      <!-- 应用管理 -->
      <template v-else-if="adminTab === 'apps'">
        <div class="overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm dark:border-gray-700 dark:bg-gray-950/40">
          <div class="flex flex-wrap items-center justify-between gap-3 border-b border-gray-100 p-4 dark:border-gray-800">
            <div class="flex flex-wrap gap-2">
              <button
                v-for="chip in APPS_FILTERS"
                :key="chip.key"
                type="button"
                class="rounded-full border px-3 py-1.5 text-xs transition"
                :class="
                  appsFilter === chip.key
                    ? 'border-transparent bg-blue-600 text-white'
                    : 'border-gray-200 hover:border-blue-300 dark:border-gray-700'
                "
                @click="appsFilter = chip.key"
              >
                {{ chip.label }} {{ filterCount(chip.key) }}
              </button>
            </div>
            <label class="relative block w-full sm:w-56">
              <span class="sr-only">搜索名称或 app_id</span>
              <input
                v-model="query"
                type="search"
                placeholder="搜索名称或 app_id"
                class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-3 pr-3 text-sm dark:border-gray-700 dark:bg-gray-900"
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
            <table class="w-full min-w-[720px] text-sm">
              <thead>
                <tr class="border-b border-gray-100 text-left text-xs text-gray-400 dark:border-gray-800">
                  <th class="px-5 py-3 font-medium">应用</th>
                  <th class="hidden px-4 py-3 font-medium md:table-cell">开发者</th>
                  <th class="hidden px-4 py-3 font-medium lg:table-cell">分类</th>
                  <th class="px-4 py-3 font-medium">状态</th>
                  <th class="px-5 py-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in filteredApps"
                  :key="row.app_id"
                  class="border-b border-gray-50 hover:bg-gray-50/60 dark:border-gray-900 dark:hover:bg-gray-900/40"
                >
                  <td class="px-5 py-3">
                    <div class="flex items-center gap-3">
                      <span
                        class="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-xs font-bold"
                        :class="toneClass(row)"
                      >
                        {{ (row.name || '?').slice(0, 1) }}
                      </span>
                      <div class="min-w-0">
                        <div class="truncate font-medium text-gray-900 dark:text-gray-100">{{ row.name }}</div>
                        <div class="font-mono text-[11px] text-gray-400">
                          {{ row.version_label || row.app_id }}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td class="hidden px-4 py-3 text-gray-600 md:table-cell dark:text-gray-400">
                    {{ row.publisher || '—' }}
                  </td>
                  <td class="hidden px-4 py-3 text-gray-600 lg:table-cell dark:text-gray-400">
                    {{ row.category || '—' }}
                  </td>
                  <td class="px-4 py-3">
                    <span class="rounded-md px-2 py-0.5 text-xs font-medium" :class="listingBadgeClass(row.listing_status)">
                      {{ listingLabel(row.listing_status) }}
                    </span>
                  </td>
                  <td class="px-5 py-3 text-right whitespace-nowrap">
                    <template v-if="row.listing_status === 'draft'">
                      <button
                        type="button"
                        class="mr-2 rounded-lg bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-600 hover:bg-emerald-100 disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="reviewApp(row, 'approve')"
                      >
                        通过
                      </button>
                      <button
                        type="button"
                        class="rounded-lg bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-600 hover:bg-rose-100 disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="reviewApp(row, 'reject')"
                      >
                        拒绝
                      </button>
                    </template>
                    <template v-else-if="row.listing_status === 'published'">
                      <button
                        type="button"
                        class="mr-2 rounded-lg bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-200 disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="setListingQuick(row, 'unpublished')"
                      >
                        下架
                      </button>
                      <button
                        type="button"
                        class="rounded-lg px-3 py-1.5 text-xs font-medium text-gray-700 ring-1 ring-inset ring-gray-200 hover:bg-gray-50"
                        @click="openConfig(row)"
                      >
                        配置
                      </button>
                    </template>
                    <template v-else>
                      <button
                        type="button"
                        class="mr-2 rounded-lg bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-600 hover:bg-blue-100 disabled:opacity-50"
                        :disabled="!!actingId"
                        @click="setListingQuick(row, 'published')"
                      >
                        上架
                      </button>
                      <button
                        type="button"
                        class="rounded-lg px-3 py-1.5 text-xs font-medium text-gray-700 ring-1 ring-inset ring-gray-200 hover:bg-gray-50"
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
        <div class="rounded-2xl border border-gray-200 bg-white p-5 shadow-sm dark:border-gray-700 dark:bg-gray-950/40">
          <div class="mb-4 flex items-center justify-between">
            <h4 class="font-bold text-gray-900 dark:text-gray-100">待审核应用</h4>
            <span class="text-xs text-gray-400">{{ pendingApps.length }} 个待处理</span>
          </div>
          <div v-if="!pendingApps.length" class="py-14 text-center text-sm text-gray-400">
            所有申请均已处理完毕
          </div>
          <div
            v-for="row in pendingApps"
            :key="row.app_id"
            class="mb-3 flex flex-col gap-4 rounded-2xl border border-gray-100 p-4 transition hover:border-blue-200 sm:flex-row sm:items-center dark:border-gray-800"
          >
            <div class="flex min-w-0 flex-1 items-center gap-4">
              <span
                class="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-xl text-sm font-bold"
                :class="toneClass(row)"
              >
                {{ (row.name || '?').slice(0, 1) }}
              </span>
              <div class="min-w-0">
                <div class="truncate font-semibold text-gray-900 dark:text-gray-100">
                  {{ row.name }}
                  <span class="ml-1 text-xs font-normal text-gray-400">{{ row.version_label || row.app_id }}</span>
                </div>
                <div class="mt-1 text-xs text-gray-500">
                  {{ row.publisher || '—' }} · {{ row.category || '未分类' }}
                </div>
                <div class="mt-2 flex flex-wrap gap-2">
                  <span
                    v-if="row.external_url"
                    class="break-all rounded-md bg-gray-100 px-2 py-0.5 text-xs text-gray-600 dark:bg-gray-800"
                  >
                    {{ row.external_url }}
                  </span>
                  <span class="rounded-md bg-emerald-50 px-2 py-0.5 text-xs text-emerald-600">
                    {{ visibilityHint(row) }}
                  </span>
                  <span
                    class="rounded-md px-2 py-0.5 text-xs"
                    :class="row.sso_enabled !== false ? 'bg-blue-50 text-blue-600' : 'bg-gray-100 text-gray-500'"
                  >
                    {{ row.sso_enabled !== false ? 'SSO 免登' : '需二次登录' }}
                  </span>
                </div>
                <p class="mt-2 line-clamp-2 text-sm text-gray-600 dark:text-gray-400">
                  {{ row.description || '无简介' }}
                </p>
              </div>
            </div>
            <div class="flex shrink-0 gap-2 sm:flex-col md:flex-row">
              <button
                type="button"
                class="h-9 rounded-xl bg-emerald-50 px-4 text-sm font-medium text-emerald-600 hover:bg-emerald-100 disabled:opacity-50"
                :disabled="!!actingId"
                @click="reviewApp(row, 'approve')"
              >
                通过
              </button>
              <button
                type="button"
                class="h-9 rounded-xl bg-rose-50 px-4 text-sm font-medium text-rose-600 hover:bg-rose-100 disabled:opacity-50"
                :disabled="!!actingId"
                @click="reviewApp(row, 'reject')"
              >
                拒绝
              </button>
            </div>
          </div>
        </div>
      </template>

      <!-- 用户管理 -->
      <template v-else>
        <div class="overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm dark:border-gray-700 dark:bg-gray-950/40">
          <div class="flex items-center justify-between border-b border-gray-100 p-4 dark:border-gray-800">
            <h4 class="font-bold text-gray-900 dark:text-gray-100">
              成员
              <span class="ml-1 text-xs font-normal text-gray-400">{{ users.length }} 人</span>
            </h4>
            <button
              type="button"
              class="rounded-xl border border-gray-200 px-3 py-2 text-sm text-gray-600 hover:bg-gray-50 dark:border-gray-700"
              :disabled="usersLoading"
              @click="loadUsers"
            >
              {{ usersLoading ? '加载中…' : '刷新' }}
            </button>
          </div>
          <div v-if="usersLoading && !users.length" class="py-12 text-center text-sm text-gray-400">加载成员…</div>
          <div v-else-if="!users.length" class="py-12 text-center text-sm text-gray-400">暂无成员数据</div>
          <div v-else class="overflow-x-auto">
            <table class="w-full min-w-[560px] text-sm">
              <thead>
                <tr class="border-b border-gray-100 text-left text-xs text-gray-400 dark:border-gray-800">
                  <th class="px-5 py-3 font-medium">成员</th>
                  <th class="hidden px-4 py-3 font-medium md:table-cell">邮箱</th>
                  <th class="px-4 py-3 font-medium">角色</th>
                  <th class="px-4 py-3 font-medium">状态</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="u in users"
                  :key="u.id"
                  class="border-b border-gray-50 dark:border-gray-900"
                >
                  <td class="px-5 py-3">
                    <div class="flex items-center gap-3">
                      <span class="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-slate-500 to-slate-700 text-xs font-bold text-white">
                        {{ (u.real_name || u.user_name || '?').slice(0, 1) }}
                      </span>
                      <span class="font-medium text-gray-900 dark:text-gray-100">
                        {{ u.real_name || u.user_name }}
                      </span>
                    </div>
                  </td>
                  <td class="hidden px-4 py-3 text-gray-600 md:table-cell dark:text-gray-400">
                    {{ u.email || '—' }}
                  </td>
                  <td class="px-4 py-3">
                    <span class="rounded-md bg-gray-100 px-2 py-0.5 text-xs text-gray-600 dark:bg-gray-800">
                      {{ u.role || '—' }}
                    </span>
                  </td>
                  <td class="px-4 py-3">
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
