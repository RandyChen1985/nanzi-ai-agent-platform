<script setup lang="ts">
/**
 * 单应用配置：上架 / 启停 / 绑定走治理 API；可用范围只读；安全核对仅本地勾选。
 * 「开放与安全」走 open-security：能力包、IP 白名单、轮换密钥（明文只展示一次）。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  appCenterApi,
  type AppCenterAuditItem,
  type AppCenterRecord,
  type AppListingStatus,
  type AppOpenSecurity,
} from '../api/appCenter'
import { useConfirm } from '@/composables/useConfirm'
import { useToast } from '../composables/useToast'
import {
  APP_CENTER_TONE_CLASS,
  type AppCenterTone,
} from '../constants/appCenterCatalog'
import { copyToClipboard } from '../utils/clipboard'
import { formatAppCenterAuditLine } from '../utils/appCenterAuditCopy'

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

const OPEN_SECURITY_PACKS: { code: string; title: string; unwired?: boolean }[] = [
  { code: 'app.catalog.read', title: '读应用目录 / 自身元数据' },
  { code: 'app.gate', title: '门禁预检' },
  { code: 'app.invoke', title: '调绑定 Agent / 查结局' },
  { code: 'app.external_ticket', title: '外链打开凭证' },
  { code: 'event.publish', title: '事件投递（含试跑）' },
  { code: 'notify.test', title: '通知试投', unwired: true },
]

/** 业务预设 → 能力包；管理台默认只展示预设，细项进高级。 */
const CAPABILITY_PRESETS: {
  id: string
  title: string
  hint: string
  packs: string[]
  unwired?: boolean
}[] = [
  {
    id: 'run_agent',
    title: '跑智能体',
    hint: '读目录 · 过门禁 · 调绑定 Agent',
    packs: ['app.catalog.read', 'app.gate', 'app.invoke'],
  },
  {
    id: 'external_link',
    title: '外链打开',
    hint: '签发外链一次性凭证',
    packs: ['app.external_ticket'],
  },
  {
    id: 'publish_event',
    title: '投事件',
    hint: '事件投递与 App 侧试跑',
    packs: ['event.publish'],
  },
  {
    id: 'notify_test',
    title: '试通知',
    hint: '通知试投',
    packs: ['notify.test'],
    unwired: true,
  },
]

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()
const { confirm } = useConfirm()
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
const openSecurity = ref<AppOpenSecurity | null>(null)
const openSecurityError = ref('')
const openSecurityLoading = ref(false)
const savingOpenSecurity = ref(false)
const rotatingSecret = ref(false)
const selectedPacks = ref<string[]>([])
const ipAllowlistText = ref('')
const revealedSecret = ref('')
const appId = computed(() => String(route.params.appId || ''))

const listingStatus = computed(() => String(row.value?.listing_status || ''))
const runtimeEnabled = computed(() => Boolean(row.value?.runtime_enabled))
const boundAgentId = computed(() => row.value?.bound_agent_id || '')
const ipAllowlist = computed(() => parseIpAllowlist(ipAllowlistText.value))
const hasOpenSecret = computed(() => Boolean(openSecurity.value?.has_secret) || Boolean(revealedSecret.value))
const secretPrefix = computed(() => openSecurity.value?.app_secret_prefix || '')
const machineOpenIncomplete = computed(() => ipAllowlist.value.length === 0)
const securityComplete = computed(() => {
  if (machineOpenIncomplete.value) return false
  return selectedPacks.value.length > 0 && hasOpenSecret.value && runtimeEnabled.value
})
const openStatusLabel = computed(() => {
  if (machineOpenIncomplete.value) return '未完成机器开放'
  if (!securityComplete.value) return '未完成安全配置'
  return '已安全开放'
})

type DetailPanel = 'overview' | 'capability' | 'security'
const DETAIL_PANELS: { id: DetailPanel; label: string; hint: string }[] = [
  { id: 'overview', label: '基本与上架', hint: '名称、目录、可见范围' },
  { id: 'capability', label: '分析能力', hint: '绑定智能体' },
  { id: 'security', label: '开放与安全', hint: '能调什么、IP、凭证' },
]
const activePanel = ref<DetailPanel>('overview')
const showAdvancedPacks = ref(false)

/** 外链 / 纯 API·事件 App（如 platform-lab）不展示「分析能力」绑定。 */
const needsAgentBinding = computed(() => {
  const t = String(row.value?.app_type || 'internal')
  return t === 'internal' || t === 'native'
})

const detailPanels = computed(() =>
  DETAIL_PANELS.filter((panel) => panel.id !== 'capability' || needsAgentBinding.value),
)

watch(needsAgentBinding, (needed) => {
  if (!needed && activePanel.value === 'capability') {
    activePanel.value = 'overview'
  }
})

function presetEnabled(packs: string[]): boolean {
  if (!packs.length) return false
  const selected = new Set(selectedPacks.value)
  return packs.every((code) => selected.has(code))
}

function togglePreset(packs: string[], enabled: boolean) {
  const next = new Set(selectedPacks.value)
  if (enabled) {
    for (const code of packs) next.add(code)
  } else {
    for (const code of packs) next.delete(code)
  }
  selectedPacks.value = Array.from(next)
}

function toneClass(record: AppCenterRecord): string {
  const tone = String(record.tone || 'slate') as AppCenterTone
  return APP_CENTER_TONE_CLASS[tone]?.iconBg || APP_CENTER_TONE_CLASS.slate.iconBg
}

function scopeSummary(record: AppCenterRecord): string {
  const code = String(record.open_permission || '').trim()
  if (code.startsWith('element:app_center:open:')) {
    return '只有被单独授权「打开本应用」的人能看到'
  }
  return '所有已授权使用应用中心的人都能看到'
}

function scopeHint(_record: AppCenterRecord): string {
  return '这里暂时只能查看。要增减可见对象，请到「角色管理」给角色勾选对应的打开权限。'
}

function parseIpAllowlist(raw: string): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const part of raw.split(/[\n,]+/)) {
    const item = part.trim()
    if (!item || seen.has(item)) continue
    seen.add(item)
    out.push(item)
  }
  return out
}

function applyOpenSecurity(data: AppOpenSecurity) {
  openSecurity.value = data
  selectedPacks.value = [...data.capability_packs]
  ipAllowlistText.value = data.ip_allowlist.join('\n')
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
    await Promise.all([loadAudit(), loadOpenSecurity(id)])
  } catch (e: unknown) {
    showToast(errMsg(e, '加载应用失败'), 'error')
    void router.replace({ name: 'AppCenterAdmin' })
  } finally {
    loading.value = false
  }
}

async function loadOpenSecurity(id: string) {
  openSecurityLoading.value = true
  openSecurityError.value = ''
  revealedSecret.value = ''
  try {
    applyOpenSecurity(await appCenterApi.getOpenSecurity(id))
  } catch (e: unknown) {
    openSecurity.value = null
    selectedPacks.value = []
    ipAllowlistText.value = ''
    openSecurityError.value = errMsg(e, '开放与安全配置暂不可用')
  } finally {
    openSecurityLoading.value = false
  }
}

async function saveOpenSecurity() {
  if (!row.value || savingOpenSecurity.value) return
  const capability_packs = [...selectedPacks.value]
  const ip_allowlist = ipAllowlist.value
  savingOpenSecurity.value = true
  try {
    const updated = await appCenterApi.putOpenSecurity(row.value.app_id, {
      capability_packs,
      ip_allowlist,
    })
    applyOpenSecurity({
      ...updated,
      capability_packs: updated.capability_packs.length ? updated.capability_packs : capability_packs,
      ip_allowlist: updated.ip_allowlist.length ? updated.ip_allowlist : ip_allowlist,
      runtime_enabled: runtimeEnabled.value,
    })
    showToast(
      ip_allowlist.length ? '已保存开放配置' : '已保存。IP 为空，机器调用仍会被拒绝',
      'success',
    )
    await loadAudit()
  } catch (e: unknown) {
    showToast(errMsg(e, '保存开放配置失败'), 'error')
  } finally {
    savingOpenSecurity.value = false
  }
}

async function rotateAppSecret() {
  if (!row.value || rotatingSecret.value) return
  if (!(await confirm({ message: '轮换后旧密钥立即失效，确认继续？', danger: true }))) return
  rotatingSecret.value = true
  try {
    const out = await appCenterApi.rotateOpenSecret(row.value.app_id)
    revealedSecret.value = out.app_secret
    const prefix = out.app_secret.slice(0, 8) || null
    if (openSecurity.value) {
      openSecurity.value = {
        ...openSecurity.value,
        has_secret: Boolean(out.app_secret) || openSecurity.value.has_secret,
        app_secret_prefix: prefix || openSecurity.value.app_secret_prefix,
      }
    }
    showToast('密钥已轮换，请立即复制明文（只显示一次）', 'success')
    await loadAudit()
  } catch (e: unknown) {
    showToast(errMsg(e, '轮换密钥失败'), 'error')
  } finally {
    rotatingSecret.value = false
  }
}

async function copyRevealedSecret() {
  if (!revealedSecret.value) return
  const ok = await copyToClipboard(revealedSecret.value)
  showToast(ok ? '已复制密钥' : '复制失败', ok ? 'success' : 'error')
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

function auditMessage(item: AppCenterAuditItem): string {
  return formatAppCenterAuditLine({
    action: item.action,
    appId: item.app_id,
    appName: row.value?.name || item.app_id,
    detail: item.detail,
    statusCode: item.status_code,
  })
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

      <div
        class="flex gap-1 overflow-x-auto border-b border-gray-200 pb-px dark:border-gray-800"
        role="tablist"
        aria-label="应用配置分区"
      >
        <button
          v-for="panel in detailPanels"
          :key="panel.id"
          type="button"
          role="tab"
          class="shrink-0 border-b-2 px-3 py-2 text-left transition-colors"
          :class="activePanel === panel.id
            ? 'border-blue-600 text-blue-700 dark:border-blue-400 dark:text-blue-300'
            : 'border-transparent text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'"
          :aria-selected="activePanel === panel.id"
          @click="activePanel = panel.id"
        >
          <div class="text-sm font-medium">{{ panel.label }}</div>
          <div class="text-[11px] opacity-70">{{ panel.hint }}</div>
        </button>
      </div>

      <div class="grid gap-4 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div class="space-y-4">
          <template v-if="activePanel === 'overview'">
            <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
              <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
                <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">基本信息</h2>
                <p class="mt-0.5 text-xs text-gray-500">用户目录展示文案；应用标识不可改</p>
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
                <p class="mt-0.5 text-xs text-gray-500">是否出现在用户应用中心；与右上角运行启停分立</p>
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
                <p class="mt-2 text-xs text-gray-500">下架只藏目录；要硬拒绝执行请关闭右上角「已启用」。</p>
              </div>
            </section>

            <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
              <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
                <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">谁能打开</h2>
                <p class="mt-0.5 text-xs text-gray-500">{{ scopeHint(row) }}</p>
              </div>
              <div class="space-y-2 px-4 py-3 text-sm">
                <p class="text-gray-800 dark:text-gray-200">{{ scopeSummary(row) }}</p>
                <details class="text-xs text-gray-500">
                  <summary class="cursor-pointer select-none hover:text-gray-700 dark:hover:text-gray-300">给管理员看的技术细节</summary>
                  <p class="mt-1 text-[11px] text-gray-500">
                    权限标识（一般不用关心）：
                    <span class="font-mono">{{ row.open_permission || 'element:app_center:open' }}</span>
                  </p>
                </details>
              </div>
            </section>
          </template>

          <template v-else-if="activePanel === 'capability'">
            <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
              <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
                <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">分析能力</h2>
                <p class="mt-0.5 text-xs text-gray-500">绑定已发布智能体；壳可换，绑定可改</p>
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
          </template>

          <template v-else>
            <div
              data-section="open-security"
              class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-200 bg-white px-4 py-3 shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
            >
              <div>
                <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">开放与安全</h2>
                <p class="mt-0.5 text-xs text-gray-500">分三块配置：能调什么 · 从哪来 · 用哪把钥匙</p>
              </div>
              <span
                class="shrink-0 rounded-full px-2 py-0.5 text-xs font-medium"
                :class="securityComplete
                  ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
                  : 'bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-300'"
              >
                {{ openStatusLabel }}
              </span>
            </div>

            <p v-if="openSecurityLoading" class="text-xs text-gray-400">加载开放配置…</p>
            <p v-else-if="openSecurityError" class="text-xs text-amber-700 dark:text-amber-300">{{ openSecurityError }}</p>

            <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
              <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
                <h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">① 能调什么</h3>
                <p class="mt-0.5 text-xs text-gray-500">默认全关；勾业务意图即可，底层仍按能力包落库</p>
              </div>
              <div class="space-y-2 px-4 py-3">
                <label
                  v-for="preset in CAPABILITY_PRESETS"
                  :key="preset.id"
                  class="flex items-start gap-2.5 rounded-lg border border-gray-100 px-3 py-2.5 text-sm text-gray-800 dark:border-gray-800 dark:text-gray-200"
                >
                  <input
                    type="checkbox"
                    class="mt-0.5"
                    :checked="presetEnabled(preset.packs)"
                    :disabled="savingOpenSecurity"
                    @change="togglePreset(preset.packs, ($event.target as HTMLInputElement).checked)"
                  />
                  <span class="min-w-0">
                    <span class="font-medium">{{ preset.title }}</span>
                    <span v-if="preset.unwired" class="ml-1 text-xs text-amber-700 dark:text-amber-300">未接线</span>
                    <span class="mt-0.5 block text-xs text-gray-500">{{ preset.hint }}</span>
                  </span>
                </label>
                <details
                  class="rounded-lg border border-dashed border-gray-200 px-3 py-2 text-xs text-gray-500 dark:border-gray-700"
                  :open="showAdvancedPacks"
                  @toggle="showAdvancedPacks = ($event.target as HTMLDetailsElement).open"
                >
                  <summary class="cursor-pointer select-none font-medium text-gray-600 hover:text-gray-800 dark:text-gray-300 dark:hover:text-gray-100">
                    高级：按能力包细调
                  </summary>
                  <div class="mt-2 grid gap-1.5 sm:grid-cols-2">
                    <label
                      v-for="pack in OPEN_SECURITY_PACKS"
                      :key="pack.code"
                      class="flex items-start gap-2 rounded-md bg-gray-50 px-2 py-1.5 text-xs text-gray-700 dark:bg-gray-800/60 dark:text-gray-300"
                    >
                      <input
                        v-model="selectedPacks"
                        type="checkbox"
                        class="mt-0.5"
                        :value="pack.code"
                        :disabled="savingOpenSecurity"
                      />
                      <span>
                        <span>{{ pack.title }}</span>
                        <span v-if="pack.unwired" class="ml-1 text-amber-700 dark:text-amber-300">未接线</span>
                        <code class="mt-0.5 block font-mono text-[11px] text-gray-400">{{ pack.code }}</code>
                      </span>
                    </label>
                  </div>
                </details>
              </div>
            </section>

            <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
              <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
                <h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">② 来源限制（IP）</h3>
                <p class="mt-0.5 text-xs text-gray-500">只约束 App Key 机器调用；空名单 = 拒绝机器调用</p>
              </div>
              <div class="space-y-2 px-4 py-3">
                <label class="sr-only" for="open-security-ip-allowlist">IP 白名单</label>
                <textarea
                  id="open-security-ip-allowlist"
                  v-model="ipAllowlistText"
                  rows="4"
                  placeholder="每行一个 IP 或 CIDR&#10;127.0.0.1&#10;10.0.0.0/8"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 font-mono text-xs text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
                  :disabled="savingOpenSecurity"
                />
                <p class="text-xs text-gray-500">本机联调写 127.0.0.1 或 ::1。不对浏览器用户出口做白名单。</p>
              </div>
            </section>

            <section class="rounded-xl border border-gray-200 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
              <div class="border-b border-gray-100 px-4 py-3 dark:border-gray-800">
                <h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">③ App 凭证</h3>
                <p class="mt-0.5 text-xs text-gray-500">一把密钥；轮换后旧钥立即失效，明文只显示一次</p>
              </div>
              <div class="space-y-3 px-4 py-3 text-sm">
                <div class="text-xs text-gray-700 dark:text-gray-300">
                  <template v-if="hasOpenSecret">
                    已配置<span v-if="secretPrefix"> · 前缀 {{ secretPrefix }}</span>（不回显明文）
                  </template>
                  <template v-else>尚未签发，请先轮换生成</template>
                </div>
                <button
                  type="button"
                  class="rounded-lg px-2.5 py-1.5 text-xs font-medium text-amber-800 ring-1 ring-inset ring-amber-200 hover:bg-amber-50 disabled:opacity-50 dark:text-amber-200 dark:ring-amber-900"
                  :disabled="rotatingSecret"
                  @click="rotateAppSecret"
                >
                  {{ rotatingSecret ? '轮换中…' : '轮换密钥' }}
                </button>
                <div
                  v-if="revealedSecret"
                  class="rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-100"
                >
                  <div class="font-medium">新密钥只显示一次，离开本页后无法再查看明文。</div>
                  <div class="mt-1 break-all font-mono">{{ revealedSecret }}</div>
                  <button type="button" class="mt-1 text-blue-700 hover:underline dark:text-blue-300" @click="copyRevealedSecret">
                    复制密钥
                  </button>
                </div>
              </div>
            </section>

            <div class="flex flex-wrap items-center gap-3">
              <button
                type="button"
                class="rounded-lg bg-gray-900 px-3 py-2 text-xs font-medium text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900"
                :disabled="savingOpenSecurity"
                @click="saveOpenSecurity"
              >
                {{ savingOpenSecurity ? '保存中…' : '保存开放配置' }}
              </button>
              <p class="text-xs text-gray-500">
                运行{{ runtimeEnabled ? '已启用' : '已停用' }}
                ·
                <button
                  type="button"
                  class="text-gray-700 underline disabled:opacity-50 dark:text-gray-300"
                  :disabled="saving"
                  @click="toggleRuntime"
                >
                  切换启停
                </button>
              </p>
            </div>
          </template>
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
