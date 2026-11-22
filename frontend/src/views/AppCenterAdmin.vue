<script setup lang="ts">
/**
 * 应用管理列表：扫视 + 筛选 + 进入单应用配置。
 * 上架 / 启停 / 绑定不在表格内操作（见 AppCenterAdminDetail）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { appCenterApi, type AppCenterRecord } from '../api/appCenter'
import { useToast } from '../composables/useToast'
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

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="space-y-4">
    <header class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div class="min-w-0">
        <h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">应用管理</h1>
        <p class="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
          企业已登记应用 · 配置启用、可见与绑定
        </p>
      </div>
      <div class="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:items-center">
        <label class="relative block w-full sm:w-64">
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
          class="rounded-lg bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          @click="openRegister"
        >
          登记应用
        </button>
        <button
          type="button"
          class="rounded-lg bg-gray-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900"
          :disabled="loading"
          @click="load"
        >
          刷新
        </button>
      </div>
    </header>

    <div class="flex flex-wrap items-center gap-2">
      <button
        v-for="chip in FILTERS"
        :key="chip.key"
        type="button"
        class="rounded-full px-3 py-1 text-xs font-medium ring-1 ring-inset transition-colors"
        :class="
          filter === chip.key
            ? 'bg-blue-50 text-blue-700 ring-blue-200 dark:bg-blue-950/40 dark:text-blue-300 dark:ring-blue-800'
            : 'bg-white text-gray-600 ring-gray-200 hover:bg-gray-50 dark:bg-gray-900/40 dark:text-gray-300 dark:ring-gray-700'
        "
        @click="filter = chip.key"
      >
        {{ chip.label }}
      </button>
    </div>

    <div class="overflow-x-auto rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
      <table class="min-w-full divide-y divide-gray-200 text-sm dark:divide-gray-800">
        <thead class="bg-gray-50 text-left text-xs font-medium tracking-wide text-gray-500 dark:bg-gray-900/80 dark:text-gray-400">
          <tr>
            <th class="px-4 py-3">应用</th>
            <th class="px-4 py-3">目录</th>
            <th class="px-4 py-3">运行</th>
            <th class="px-4 py-3">可用范围</th>
            <th class="px-4 py-3">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-gray-100 dark:divide-gray-800">
          <tr v-if="loading">
            <td colspan="5" class="px-4 py-8 text-center text-gray-400">加载中…</td>
          </tr>
          <tr v-else-if="!items.length">
            <td colspan="5" class="px-4 py-8 text-center text-gray-400">暂无登记应用</td>
          </tr>
          <tr v-else-if="!filtered.length">
            <td colspan="5" class="px-4 py-8 text-center text-gray-400">没有匹配的应用</td>
          </tr>
          <tr
            v-for="row in filtered"
            :key="row.app_id"
            class="text-gray-800 dark:text-gray-200"
          >
            <td class="px-4 py-3">
              <div class="flex items-center gap-3">
                <span
                  class="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-sm font-semibold"
                  :class="toneClass(row)"
                  aria-hidden="true"
                >
                  {{ (row.name || '?').slice(0, 1) }}
                </span>
                <div class="min-w-0">
                  <div class="font-medium">{{ row.name }}</div>
                  <div class="mt-0.5 font-mono text-[11px] text-gray-500">{{ row.app_id }}</div>
                </div>
              </div>
            </td>
            <td class="px-4 py-3">
              <span
                class="inline-flex rounded-full px-2 py-0.5 text-xs font-medium"
                :class="listingBadgeClass(row.listing_status)"
              >
                {{ listingLabel[row.listing_status || ''] || row.listing_status || '—' }}
              </span>
            </td>
            <td class="px-4 py-3">
              <span
                class="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium"
                :class="
                  row.runtime_enabled
                    ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
                    : 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300'
                "
              >
                <span class="h-1.5 w-1.5 rounded-full bg-current" />
                {{ row.runtime_enabled ? '已启用' : '已停用' }}
              </span>
            </td>
            <td class="px-4 py-3 text-sm text-gray-600 dark:text-gray-300">
              {{ scopeSummary(row) }}
            </td>
            <td class="px-4 py-3">
              <button
                type="button"
                class="rounded-lg px-2.5 py-1 text-xs font-medium text-gray-700 ring-1 ring-inset ring-gray-200 hover:bg-gray-50 dark:text-gray-200 dark:ring-gray-700 dark:hover:bg-gray-800"
                @click="openConfig(row)"
              >
                配置
              </button>
            </td>
          </tr>
        </tbody>
      </table>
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
