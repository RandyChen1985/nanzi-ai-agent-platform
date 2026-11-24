<script setup lang="ts">
/**
 * 单应用配置：上架 / 启停 / 绑定走治理 API；可用范围只读；安全核对仅本地勾选。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  appCenterApi,
  type AppCenterAuditItem,
  type AppCenterRecord,
  type AppListingStatus,
} from '../api/appCenter'
import { useToast } from '../composables/useToast'
import {
  APP_CENTER_TONE_CLASS,
  type AppCenterTone,
} from '../constants/appCenterCatalog'

const LISTING_OPTIONS: { value: AppListingStatus; label: string }[] = [
  { value: 'published', label: '已上架' },
  { value: 'unpublished', label: '已下架' },
  { value: 'draft', label: '草稿' },
]

const listingLabel: Record<string, string> = {
  draft: '草稿',
  published: '已上架',
  unpublished: '已下架',
}

const ACTION_LABEL: Record<string, string> = {
  runtime: '运行',
  listing: '目录',
  binding: '绑定',
}

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()
const row = ref<AppCenterRecord | null>(null)
const loading = ref(true)
const saving = ref(false)
const auditItems = ref<AppCenterAuditItem[]>([])
const auditLoading = ref(false)
const bindingDraft = ref('')
const metaNameDraft = ref('')
const metaDescDraft = ref('')
const savingMeta = ref(false)
const checkAppIdMatch = ref(false)
const checkAgentPublished = ref(false)
const checkNoPermProbe = ref(false)
const appId = computed(() => String(route.params.appId || ''))

const listingStatus = computed(() => String(row.value?.listing_status || ''))
const runtimeEnabled = computed(() => Boolean(row.value?.runtime_enabled))
const boundAgentId = computed(() => row.value?.bound_agent_id || '')

function toneClass(record: AppCenterRecord): string {
  const tone = String(record.tone || 'slate') as AppCenterTone
  return APP_CENTER_TONE_CLASS[tone]?.iconBg || APP_CENTER_TONE_CLASS.slate.iconBg
}

function scopeSummary(record: AppCenterRecord): string {
  const code = String(record.open_permission || '').trim()
  if (code.startsWith('element:app_center:open:')) return '按角色指定'
  return '全部可开角色'
}

function errMsg(e: unknown, fallback: string): string {
  const err = e as { response?: { data?: { detail?: { message?: string } | string } } }
  const detail = err?.response?.data?.detail
  if (detail && typeof detail === 'object' && detail.message) return String(detail.message)
  if (typeof detail === 'string' && detail) return detail
  return fallback
}

function goList() {
  void router.push({ name: 'AppCenterAdmin' })
}

async function loadAudit() {
  const id = appId.value
  if (!id) {
    auditItems.value = []
    return
  }
  auditLoading.value = true
  try {
    const data = await appCenterApi.adminListAuditByApp(id, 40)
    auditItems.value = data.items || []
  } catch (e: unknown) {
    showToast(errMsg(e, '加载操作记录失败'), 'error')
  } finally {
    auditLoading.value = false
  }
}

async function applyRecord(updated: AppCenterRecord) {
  if (row.value) {
    row.value = { ...row.value, ...updated }
  } else {
    row.value = updated
  }
  bindingDraft.value = row.value.bound_agent_id || ''
  metaNameDraft.value = row.value.name || ''
  metaDescDraft.value = row.value.description || ''
  await loadAudit()
}

async function saveMeta() {
  if (!row.value || savingMeta.value) return
  const name = metaNameDraft.value.trim()
  if (!name) {
    showToast('名称不能为空', 'error')
    return
  }
  const description = metaDescDraft.value.trim() || null
  if (name === row.value.name && (row.value.description || '') === (description || '')) {
    showToast('展示信息未变化', 'info')
    return
  }
  savingMeta.value = true
  try {
    const updated = await appCenterApi.adminUpdateMeta(row.value.app_id, { name, description })
    await applyRecord(updated)
    showToast('已保存展示信息', 'success')
  } catch (e: unknown) {
    showToast(errMsg(e, '保存展示信息失败'), 'error')
  } finally {
    savingMeta.value = false
  }
}

async function load() {
  const id = appId.value
  if (!id) {
    showToast('缺少应用标识，已返回列表', 'warning')
    void router.replace({ name: 'AppCenterAdmin' })
    return
  }
  loading.value = true
  try {
    const data = await appCenterApi.adminListApps()
    row.value = (data.items || []).find((item) => item.app_id === id) || null
    if (!row.value) {
      showToast('未找到该应用，已返回列表', 'warning')
      void router.replace({ name: 'AppCenterAdmin' })
      return
    }
    bindingDraft.value = row.value.bound_agent_id || ''
    metaNameDraft.value = row.value.name || ''
    metaDescDraft.value = row.value.description || ''
    await loadAudit()
  } catch (e: unknown) {
    showToast(errMsg(e, '加载应用失败'), 'error')
    void router.replace({ name: 'AppCenterAdmin' })
  } finally {
    loading.value = false
  }
}

async function toggleRuntime() {
  if (!row.value || saving.value) return
  saving.value = true
  const next = !runtimeEnabled.value
  try {
    const updated = await appCenterApi.setRuntime(row.value.app_id, next)
    await applyRecord(updated)
    showToast(next ? '运行已启用' : '运行已停用 · 新执行将被拒绝', 'success')
  } catch (e: unknown) {
    showToast(errMsg(e, '更新运行状态失败'), 'error')
  } finally {
    saving.value = false
  }
}

async function changeListing(status: AppListingStatus) {
  if (!row.value || saving.value) return
  if (listingStatus.value === status) return
  saving.value = true
  try {
    const updated = await appCenterApi.setListing(row.value.app_id, status)
    await applyRecord(updated)
    showToast(`目录状态 → ${listingLabel[status] || status}`, 'success')
  } catch (e: unknown) {
    showToast(errMsg(e, '更新目录状态失败'), 'error')
  } finally {
    saving.value = false
  }
}

async function saveBinding() {
  if (!row.value || saving.value) return
  const next = bindingDraft.value.trim() || null
  if ((row.value.bound_agent_id || '') === (next || '')) {
    showToast('绑定未变化', 'info')
    return
  }
  saving.value = true
  try {
    const updated = await appCenterApi.setBinding(row.value.app_id, next)
    await applyRecord(updated)
    showToast(next ? '已保存分析能力绑定' : '已解绑分析能力', 'success')
  } catch (e: unknown) {
    showToast(errMsg(e, '更新绑定失败'), 'error')
  } finally {
    saving.value = false
  }
}

async function unbindAgent() {
  if (!row.value || saving.value) return
  if (!boundAgentId.value) return
  bindingDraft.value = ''
  saving.value = true
  try {
    const updated = await appCenterApi.setBinding(row.value.app_id, null)
    await applyRecord(updated)
    showToast('已解绑分析能力', 'success')
  } catch (e: unknown) {
    showToast(errMsg(e, '解绑失败'), 'error')
  } finally {
    saving.value = false
  }
}

function formatAuditTime(item: AppCenterAuditItem): string {
  const raw = String(item.created_at || '').trim()
  return raw || '—'
}

function formatAuditValue(action: string, value: unknown): string {
  if (action === 'runtime') {
    if (value === true || value === 'true') return '启用'
    if (value === false || value === 'false') return '停用'
  }
  if (action === 'listing') {
    const key = String(value || '')
    return listingLabel[key] || key || '—'
  }
  if (value == null || value === '') return '—'
  return String(value)
}

function auditMessage(item: AppCenterAuditItem): string {
  const action = String(item.action || '')
  const label = ACTION_LABEL[action] || action || '变更'
  const detail = (item.detail || {}) as Record<string, unknown>
  const before = formatAuditValue(action, detail.before)
  const after = formatAuditValue(action, detail.after)
  if (item.status_code && item.status_code >= 400) {
    return `${label} · 失败（${item.status_code}）`
  }
  return `${label} · ${before} → ${after}`
}

watch(appId, () => {
  void load()
}, { immediate: true })
</script>

<template>
  <div class="space-y-4">
    <nav class="flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400">
      <button
        type="button"
        class="hover:text-gray-800 dark:hover:text-gray-200"
        @click="goList"
      >
        应用管理
      </button>
      <span>/</span>
      <span class="text-gray-800 dark:text-gray-200">{{ row?.name || appId || '应用配置' }}</span>
    </nav>

    <div v-if="loading" class="py-10 text-center text-sm text-gray-400">加载应用配置…</div>

    <template v-else-if="row">
      <header class="flex flex-col gap-4 rounded-xl border border-gray-200 bg-white px-5 py-4 shadow-xs dark:border-gray-800 dark:bg-gray-900/40 sm:flex-row sm:items-start sm:justify-between">
        <div class="flex min-w-0 items-start gap-3">
          <span
            class="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-xl text-lg font-semibold"
            :class="toneClass(row)"
            aria-hidden="true"
          >
            {{ (row.name || '?').slice(0, 1) }}
          </span>
          <div class="min-w-0">
            <h1 class="text-xl font-bold text-gray-900 dark:text-gray-100">{{ row.name }}</h1>
            <div class="mt-1 flex flex-wrap items-center gap-2 text-xs text-gray-500">
              <code class="rounded bg-gray-50 px-1.5 py-0.5 font-mono dark:bg-black/30">{{ row.app_id }}</code>
              <span>{{ row.category || '未分类' }}</span>
              <span>{{ row.publisher || '平台内置' }}</span>
              <span
                class="inline-flex rounded-full px-2 py-0.5 font-medium"
                :class="
                  listingStatus === 'published'
                    ? 'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
                    : listingStatus === 'unpublished'
                      ? 'bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-300'
                      : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300'
                "
              >
                {{ listingLabel[listingStatus] || listingStatus || '—' }}
              </span>
            </div>
          </div>
        </div>
        <div class="flex items-center gap-2 sm:pt-1">
          <span class="text-sm font-medium" :class="runtimeEnabled ? 'text-emerald-700 dark:text-emerald-300' : 'text-rose-700 dark:text-rose-300'">
            {{ runtimeEnabled ? '已启用' : '已停用' }}
          </span>
          <button
            type="button"
            role="switch"
            class="inline-flex h-6 w-11 items-center rounded-full px-0.5 transition-colors disabled:cursor-not-allowed disabled:opacity-60"
            :class="runtimeEnabled ? 'bg-emerald-500' : 'bg-gray-300 dark:bg-gray-700'"
            :aria-checked="runtimeEnabled"
            :aria-pressed="runtimeEnabled"
            :disabled="saving"
            :title="runtimeEnabled ? '运行停用' : '运行启用'"
            @click="toggleRuntime"
          >
            <span
              class="h-5 w-5 rounded-full bg-white shadow-xs transition-transform"
              :class="runtimeEnabled ? 'translate-x-5' : 'translate-x-0'"
            />
          </button>
        </div>
      </header>

      <div class="grid gap-4 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div class="space-y-4">
          <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
            <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
              <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">基本信息</h2>
              <p class="mt-0.5 text-xs text-gray-500">用于用户目录展示；入口可改，应用标识保持不变</p>
            </div>
            <div class="space-y-3 px-4 py-3 text-sm">
              <div>
                <label class="text-xs text-gray-500">名称</label>
                <input
                  v-model="metaNameDraft"
                  type="text"
                  class="mt-0.5 w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-sm text-gray-800 shadow-xs focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
                  :disabled="savingMeta"
                />
              </div>
              <div>
                <label class="text-xs text-gray-500">简介</label>
                <textarea
                  v-model="metaDescDraft"
                  rows="2"
                  class="mt-0.5 w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-sm text-gray-800 shadow-xs focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
                  :disabled="savingMeta"
                />
              </div>
              <div>
                <dt class="text-xs text-gray-500">入口路径</dt>
                <dd class="mt-0.5 font-mono text-xs text-gray-700 dark:text-gray-300">{{ row.path || '—' }}</dd>
              </div>
              <div class="flex justify-end pt-1">
                <button
                  type="button"
                  class="rounded-lg bg-gray-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900"
                  :disabled="savingMeta"
                  @click="saveMeta"
                >
                  {{ savingMeta ? '保存中…' : '保存' }}
                </button>
              </div>
            </div>
          </section>

          <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
            <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
              <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">目录上架</h2>
              <p class="mt-0.5 text-xs text-gray-500">控制是否出现在用户应用中心；与运行启停分立</p>
            </div>
            <div class="px-4 py-3">
              <div class="inline-flex rounded-lg bg-gray-50 p-0.5 text-xs dark:bg-gray-800/80">
                <button
                  v-for="opt in LISTING_OPTIONS"
                  :key="opt.value"
                  type="button"
                  class="rounded-md px-3 py-1 disabled:cursor-not-allowed disabled:opacity-60"
                  :class="listingStatus === opt.value ? 'bg-white font-medium text-gray-900 shadow-xs dark:bg-gray-700 dark:text-gray-100' : 'text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'"
                  :disabled="saving"
                  :aria-pressed="listingStatus === opt.value"
                  @click="changeListing(opt.value)"
                >
                  {{ opt.label }}
                </button>
              </div>
              <p class="mt-2 text-xs text-gray-500">下架 = 用户目录不可见。需要硬拒绝新执行时，请同时关闭右上角「已启用」。</p>
            </div>
          </section>

          <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
            <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
              <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">可用范围</h2>
              <p class="mt-0.5 text-xs text-gray-500">本期只读展示；请在角色管理中授权「打开应用中心」</p>
            </div>
            <div class="space-y-2 px-4 py-3 text-sm">
              <p class="text-gray-800 dark:text-gray-200">{{ scopeSummary(row) }}</p>
              <details class="text-xs text-gray-500">
                <summary class="cursor-pointer select-none hover:text-gray-700 dark:hover:text-gray-300">高级：权限码</summary>
                <p class="mt-1 font-mono text-[11px] text-gray-500">{{ row.open_permission || 'element:app_center:open' }}</p>
              </details>
            </div>
          </section>

          <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
            <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
              <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">分析能力</h2>
              <p class="mt-0.5 text-xs text-gray-500">绑定已发布智能体；应用壳可换，绑定可随时改</p>
            </div>
            <div class="space-y-3 px-4 py-3 text-sm">
              <div class="rounded-lg border border-gray-100 px-3 py-2.5 dark:border-gray-800">
                <div class="text-xs text-gray-500">已发布智能体</div>
                <div class="mt-0.5 font-mono text-xs text-gray-800 dark:text-gray-200">
                  {{ boundAgentId || '未绑定' }}
                </div>
                <div class="mt-2 flex flex-wrap items-center gap-2">
                  <input
                    v-model="bindingDraft"
                    type="text"
                    placeholder="智能体 ID"
                    class="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 font-mono text-xs text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
                    :disabled="saving"
                  />
                  <button
                    type="button"
                    class="rounded-lg bg-gray-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900"
                    :disabled="saving"
                    @click="saveBinding"
                  >
                    保存
                  </button>
                  <button
                    type="button"
                    class="rounded-lg px-2.5 py-1.5 text-xs font-medium text-gray-700 ring-1 ring-inset ring-gray-200 hover:bg-gray-50 disabled:opacity-50 dark:text-gray-200 dark:ring-gray-700 dark:hover:bg-gray-800"
                    :disabled="saving || !boundAgentId"
                    @click="unbindAgent"
                  >
                    解绑
                  </button>
                </div>
              </div>
              <div class="rounded-lg border border-gray-100 px-3 py-2.5 dark:border-gray-800">
                <div class="text-xs text-gray-500">事件订阅</div>
                <div class="mt-0.5 text-xs text-gray-400">未绑定（后续版本）</div>
              </div>
            </div>
          </section>
        </div>

        <aside class="space-y-4">
          <section class="rounded-xl border border-gray-200 bg-white px-4 py-3 shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
            <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">安全核对</h2>
            <p class="mt-1 text-xs text-gray-500">本地勾选，不落库。</p>
            <div class="mt-3 space-y-2 text-xs text-gray-700 dark:text-gray-300">
              <label class="flex items-start gap-2">
                <input v-model="checkAppIdMatch" type="checkbox" class="mt-0.5" />
                <span>应用标识与入口一致</span>
              </label>
              <label class="flex items-start gap-2">
                <input v-model="checkAgentPublished" type="checkbox" class="mt-0.5" />
                <span>绑定智能体已发布且范围匹配</span>
              </label>
              <label class="flex items-start gap-2">
                <input v-model="checkNoPermProbe" type="checkbox" class="mt-0.5" />
                <span>已用无权限账号试开目录</span>
              </label>
            </div>
          </section>
          <section class="rounded-xl border border-gray-200 bg-white px-4 py-3 shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
            <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">操作记录</h2>
            <div v-if="auditLoading" class="mt-2 text-xs text-gray-400">加载操作记录…</div>
            <div v-else-if="!auditItems.length" class="mt-2 text-xs text-gray-400">暂无操作记录</div>
            <ul v-else class="mt-2 space-y-2">
              <li
                v-for="item in auditItems"
                :key="item.id"
                class="border-b border-gray-50 pb-2 last:border-0 last:pb-0 dark:border-gray-800"
              >
                <div class="text-[11px] text-gray-400">{{ formatAuditTime(item) }} · {{ item.user_name || '—' }}</div>
                <div class="mt-0.5 text-xs text-gray-700 dark:text-gray-300">{{ auditMessage(item) }}</div>
              </li>
            </ul>
          </section>
        </aside>
      </div>
    </template>
  </div>
</template>
