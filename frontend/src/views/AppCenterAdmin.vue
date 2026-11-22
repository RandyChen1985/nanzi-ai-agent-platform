<script setup lang="ts">
/**
 * 应用管理列表：扫视 + 筛选 + 进入单应用配置。
 * 上架 / 启停 / 绑定不在表格内操作（见 AppCenterAdminDetail）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { appCenterApi, type AppCenterRecord } from '../api/appCenter'
import { useToast } from '../composables/useToast'
import AppCenterFlowGuideBanner from '../components/apps/AppCenterFlowGuideBanner.vue'
import {
  APP_CENTER_TONE_CLASS,
  type AppCenterTone,
} from '../constants/appCenterCatalog'

type Filter = 'all' | 'runtime_on' | 'runtime_off' | 'published' | 'not_published'

const FILTERS: { key: Filter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'runtime_on', label: '运行中' },
  { key: 'runtime_off', label: '已停用' },
  { key: 'published', label: '已上架' },
  { key: 'not_published', label: '草稿/下架' },
]

const listingLabel: Record<string, string> = {
  draft: '草稿',
  published: '已上架',
  unpublished: '已下架',
}

const CATEGORY_OPTIONS = ['审批协作', '数据分析', '消息通知', '运维工具'] as const
const ICON_OPTIONS = ['approval', 'chart', 'inbox', 'tools'] as const
const TONE_OPTIONS = ['blue', 'emerald', 'amber', 'slate'] as const

const router = useRouter()
const { showToast } = useToast()
const loading = ref(false)
const items = ref<AppCenterRecord[]>([])
const query = ref('')
const filter = ref<Filter>('all')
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

watch(
  () => registerForm.value.app_id,
  (id) => {
    if (pathTouched.value) return
    const slug = id.trim()
    registerForm.value.path = slug ? `/dashboard/apps/${slug}` : ''
  },
)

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

const filtered = computed(() => {
  let rows = items.value
  const q = query.value.trim().toLowerCase()
  if (q) {
    rows = rows.filter(
      (r) =>
        r.name.toLowerCase().includes(q) ||
        r.app_id.toLowerCase().includes(q),
    )
  }
  switch (filter.value) {
    case 'runtime_on':
      return rows.filter((r) => r.runtime_enabled)
    case 'runtime_off':
      return rows.filter((r) => !r.runtime_enabled)
    case 'published':
      return rows.filter((r) => r.listing_status === 'published')
    case 'not_published':
      return rows.filter((r) => r.listing_status !== 'published')
    default:
      return rows
  }
})

function toneClass(row: AppCenterRecord): string {
  const tone = String(row.tone || 'slate') as AppCenterTone
  return APP_CENTER_TONE_CLASS[tone]?.iconBg || APP_CENTER_TONE_CLASS.slate.iconBg
}

function listingBadgeClass(status: string | undefined): string {
  if (status === 'published') return 'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
  if (status === 'unpublished') return 'bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-300'
  return 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300'
}

function scopeSummary(row: AppCenterRecord): string {
  const code = String(row.open_permission || '').trim()
  if (!code) return '—'
  if (code === 'element:app_center:open') return '全部可开角色'
  if (code.startsWith('element:app_center:open:')) return '按角色指定'
  return '全部可开角色'
}

function filterCount(key: Filter): number {
  switch (key) {
    case 'runtime_on': return items.value.filter((r) => r.runtime_enabled).length
    case 'runtime_off': return items.value.filter((r) => !r.runtime_enabled).length
    case 'published': return items.value.filter((r) => r.listing_status === 'published').length
    case 'not_published': return items.value.filter((r) => r.listing_status !== 'published').length
    default: return items.value.length
  }
}

function openConfig(row: AppCenterRecord) {
  void router.push({ name: 'AppCenterAdminDetail', params: { appId: row.app_id } })
}

async function load() {
  loading.value = true
  try {
    const data = await appCenterApi.adminListApps()
    items.value = data.items || []
  } catch (e: any) {
    showToast(e?.response?.data?.detail?.message || e?.response?.data?.detail || '加载应用列表失败', 'error')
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

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="space-y-4">
    <!-- Header -->
    <header class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div class="min-w-0">
        <h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">应用管理</h1>
        <p class="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
          登记应用、控制上架与运行，并绑定分析能力
        </p>
      </div>
      <div class="flex w-full items-center gap-2 sm:w-auto">
        <button
          v-if="!showAppAdminFlowGuide"
          type="button"
          class="hidden shrink-0 whitespace-nowrap text-xs font-medium text-gray-500 underline-offset-2 transition-colors hover:text-blue-600 hover:underline sm:inline"
          title="重新在页面顶部显示流程引导"
          @click="restoreAppAdminFlowGuide"
        >
          显示指引
        </button>
        <label class="relative block min-w-0 flex-1 sm:w-64 sm:flex-none">
          <span class="sr-only">搜索名称或 app_id</span>
          <svg
            class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            v-model="query"
            type="search"
            placeholder="搜索名称或 app_id"
            class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-9 pr-3 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
          />
        </label>
        <button
          type="button"
          class="shrink-0 rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700"
          @click="openRegister"
        >
          登记应用
        </button>
        <button
          type="button"
          class="shrink-0 rounded-lg border border-gray-200 px-3 py-2 text-sm text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
          :disabled="loading"
          @click="load"
          title="刷新"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
          </svg>
        </button>
      </div>
    </header>

    <!-- 应用管理 5 步运营指引（对齐任务调度台） -->
    <div v-if="showAppAdminFlowGuide" class="flex-shrink-0">
      <AppCenterFlowGuideBanner
        mode="admin"
        @action="handleAppAdminBannerAction"
        @close="handleCloseAppAdminFlowGuide"
        @dismiss="handleDismissAppAdminFlowGuide"
      />
    </div>

    <!-- Filter tabs (like skills workbench top tabs) -->
    <div class="flex items-center overflow-x-auto border-b border-gray-200 dark:border-gray-700 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
      <button
        v-for="chip in FILTERS"
        :key="chip.key"
        type="button"
        class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:px-4 sm:text-sm"
        :class="
          filter === chip.key
            ? 'border-blue-600 text-blue-600'
            : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'
        "
        @click="filter = chip.key"
      >
        {{ chip.label }}
        <span
          class="ml-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
          :class="filter === chip.key ? 'bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300' : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'"
        >
          {{ chip.key === 'all' ? items.length : filterCount(chip.key) }}
        </span>
      </button>
    </div>

    <!-- Loading -->
    <div v-if="loading" class="rounded-2xl border border-dashed border-gray-200 py-16 text-center text-sm text-gray-400 dark:border-gray-700">
      加载中…
    </div>

    <!-- Empty: no apps registered -->
    <div
      v-else-if="!items.length"
      class="rounded-2xl border border-dashed border-gray-300 bg-gray-50 px-4 py-12 text-center dark:border-gray-700 dark:bg-gray-900/30"
    >
      <p class="text-sm text-gray-500 dark:text-gray-400">还没有登记应用</p>
      <button
        type="button"
        class="mt-2 text-xs font-semibold text-blue-600 hover:underline"
        @click="openRegister"
      >
        去登记
      </button>
    </div>

    <!-- Empty: no match -->
    <div
      v-else-if="!filtered.length"
      class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center dark:border-gray-700 dark:bg-gray-900/30"
    >
      <p class="text-sm text-gray-500 dark:text-gray-400">没有匹配的应用</p>
    </div>

    <!-- App card list -->
    <div v-else class="divide-y divide-gray-100 overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm dark:divide-gray-800 dark:border-gray-700 dark:bg-gray-950/40">
      <div
        v-for="row in filtered"
        :key="row.app_id"
        class="flex items-center gap-4 px-4 py-3.5 transition-colors hover:bg-gray-50 dark:hover:bg-gray-800/40"
      >
        <!-- Icon -->
        <span
          class="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl text-base font-bold"
          :class="toneClass(row)"
          aria-hidden="true"
        >
          {{ (row.name || '?').slice(0, 1) }}
        </span>

        <!-- Name + meta -->
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-2">
            <span class="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">{{ row.name }}</span>
            <!-- listing badge -->
            <span
              class="shrink-0 rounded-full px-2 py-0.5 text-xs font-medium"
              :class="listingBadgeClass(row.listing_status)"
            >
              {{ listingLabel[row.listing_status || ''] || row.listing_status || '草稿' }}
            </span>
            <!-- runtime badge -->
            <span
              class="inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium"
              :class="
                row.runtime_enabled
                  ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
                  : 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300'
              "
            >
              <span class="h-1.5 w-1.5 rounded-full bg-current" />
              {{ row.runtime_enabled ? '运行中' : '已停用' }}
            </span>
          </div>
          <div class="mt-0.5 flex items-center gap-3">
            <span class="font-mono text-[11px] text-gray-400 dark:text-gray-500">{{ row.app_id }}</span>
            <span v-if="row.category" class="text-[11px] text-gray-400 dark:text-gray-500">{{ row.category }}</span>
            <span class="text-[11px] text-gray-400 dark:text-gray-500">{{ scopeSummary(row) }}</span>
          </div>
        </div>

        <!-- Action -->
        <button
          type="button"
          class="shrink-0 rounded-lg px-3 py-1.5 text-xs font-medium text-gray-700 ring-1 ring-inset ring-gray-200 transition-colors hover:bg-gray-100 dark:text-gray-300 dark:ring-gray-700 dark:hover:bg-gray-800"
          @click="openConfig(row)"
        >
          配置
        </button>
      </div>
    </div>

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
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 font-mono text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
              :class="registerFieldError ? 'border-rose-300 focus:border-rose-400 focus:ring-rose-100' : ''"
            />
            <p v-if="registerFieldError" class="mt-1 text-xs text-rose-600 dark:text-rose-400">
              {{ registerFieldError }}
            </p>
            <p v-else class="mt-1 text-xs text-gray-500">创建后不建议修改；与前端路由约定一致。</p>
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">显示名称</label>
            <input
              v-model="registerForm.name"
              type="text"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 shadow-xs focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">入口路径 path</label>
            <input
              v-model="registerForm.path"
              type="text"
              placeholder="/dashboard/apps/…"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 font-mono text-sm text-gray-800 shadow-xs focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
              @input="pathTouched = true"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">简介（可选）</label>
            <textarea
              v-model="registerForm.description"
              rows="2"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 shadow-xs focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">分类（可选）</label>
            <select
              v-model="registerForm.category"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 shadow-xs focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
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
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 shadow-xs dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
              >
                <option v-for="ic in ICON_OPTIONS" :key="ic" :value="ic">{{ ic }}</option>
              </select>
            </div>
            <div>
              <label class="mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300">色调</label>
              <select
                v-model="registerForm.tone"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 shadow-xs dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
              >
                <option v-for="t in TONE_OPTIONS" :key="t" :value="t">{{ t }}</option>
              </select>
            </div>
          </div>
        </div>
        <div class="flex justify-end gap-2 border-t border-gray-200 bg-gray-50 px-5 py-3 dark:border-gray-800 dark:bg-gray-900/80">
          <button
            type="button"
            class="rounded-lg px-3 py-2 text-sm font-medium text-gray-700 ring-1 ring-inset ring-gray-200 hover:bg-white dark:text-gray-200 dark:ring-gray-700"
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
