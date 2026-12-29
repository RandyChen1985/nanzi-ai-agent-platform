<template>
  <section class="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <header v-if="!widget.hide_header" class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2Z" />
          <path d="M12 11v6M9 14h6" />
        </svg>
      </span>
      <div class="min-w-0 flex-1">
        <h2 class="truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
          {{ widget.title || "团队空间最近更新" }}
        </h2>
        <p class="mt-0.5 truncate text-[10.5px] text-gray-400 dark:text-gray-500">近 {{ daysValue }} 天团队文件动态</p>
      </div>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新团队空间最近更新"
        aria-label="刷新团队空间最近更新"
        :disabled="loading"
        @click="loadRecent({ forceRefresh: true })"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </header>

    <div class="flex min-h-0 flex-1 flex-col gap-2.5 px-3.5 pb-3 pt-2.5">
      <div v-if="spaces.length" class="-mx-0.5 flex shrink-0 gap-1.5 overflow-x-auto px-0.5 pb-0.5" aria-label="按团队空间筛选">
        <button
          type="button"
          class="inline-flex flex-none items-center gap-1 rounded-full px-2 py-1 text-[10.5px] font-medium transition-colors"
          :class="activeSpaceId === 'all' ? 'bg-emerald-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700'"
          :aria-pressed="activeSpaceId === 'all'"
          @click="activeSpaceId = 'all'"
        >
          全部空间
          <span class="tabular-nums opacity-75">{{ allTotal }}</span>
        </button>
        <button
          v-for="space in spaces"
          :key="space.id"
          type="button"
          class="inline-flex flex-none items-center gap-1 rounded-full px-2 py-1 text-[10.5px] font-medium transition-colors"
          :class="activeSpaceId === space.id ? 'bg-emerald-600 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700'"
          :aria-pressed="activeSpaceId === space.id"
          :title="`${space.member_count} 位成员`"
          @click="activeSpaceId = space.id"
        >
          {{ space.name }}
          <span class="tabular-nums opacity-75">{{ space.recent_count }}</span>
        </button>
      </div>

      <label class="flex shrink-0 items-center gap-2 rounded-lg border border-gray-200 bg-gray-50/70 px-2.5 py-1.5 dark:border-gray-700 dark:bg-gray-800/50">
        <svg class="h-3.5 w-3.5 shrink-0 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-3.5-3.5" />
        </svg>
        <input
          v-model="query"
          type="search"
          maxlength="120"
          class="min-w-0 flex-1 bg-transparent text-xs text-gray-700 outline-none placeholder:text-gray-400 dark:text-gray-100 dark:placeholder:text-gray-500"
          placeholder="搜索文件名或目录"
          aria-label="搜索团队空间最近更新"
        />
        <button v-if="query" type="button" class="shrink-0 text-[10px] text-gray-400 hover:text-gray-600" @click="query = ''">清除</button>
      </label>

      <div
        v-if="error"
        class="flex shrink-0 items-start gap-2 rounded-lg bg-amber-50 px-2.5 py-2 text-[11px] leading-relaxed text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ error }}</span>
        <button type="button" class="shrink-0 font-semibold underline" @click="loadRecent({ forceRefresh: true })">重试</button>
      </div>

      <div v-if="loading && !loaded" class="min-h-0 flex-1 space-y-2 overflow-y-auto" aria-hidden="true">
        <div class="h-5 w-2/3 animate-pulse rounded bg-gray-100 dark:bg-gray-800" />
        <div class="h-12 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-12 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div v-else-if="!loaded && !error" class="min-h-0 flex-1 text-[11px] text-gray-400">正在读取团队空间…</div>

      <template v-else-if="!error">
        <div v-if="!items.length" class="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto rounded-lg border border-dashed border-gray-200 px-4 py-8 text-center dark:border-gray-700">
          <span class="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 dark:bg-emerald-950/40 dark:text-emerald-400" aria-hidden="true">
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2Z" />
            </svg>
          </span>
          <template v-if="hasActiveFilters">
            <p class="mt-2 text-xs font-medium text-gray-600 dark:text-gray-300">没有匹配的文件</p>
            <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">换个关键词，或清除当前的空间 / 搜索筛选。</p>
            <button type="button" class="mt-2 text-[11px] font-medium text-primary hover:underline" @click="clearFilters">清除筛选</button>
          </template>
          <template v-else>
            <p class="mt-2 text-xs font-medium text-gray-600 dark:text-gray-300">{{ spaces.length ? `近 ${daysValue} 天团队空间暂无更新` : "还没有可访问的团队空间" }}</p>
            <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">{{ spaces.length ? "可以调大配置里的「最近天数」再看看。" : "团队空间出现并且你有访问权限后，这里会显示最近文件。" }}</p>
          </template>
        </div>

        <div v-else class="min-h-0 flex-1 space-y-2.5 overflow-y-auto pr-0.5" :class="widget.height_px ? '' : 'max-h-[440px]'">
          <section v-for="group in groupedItems" :key="group.key">
            <p class="mb-1 text-[10.5px] font-semibold tracking-wide text-gray-400 dark:text-gray-500">{{ group.label }}</p>
            <div class="space-y-1.5">
              <div
                v-for="item in group.items"
                :key="item.ref"
                class="group flex w-full items-center gap-2.5 rounded-xl border border-gray-100 bg-gray-50/70 px-2.5 py-2 text-left transition-colors hover:border-emerald-200 hover:bg-emerald-50/40 dark:border-gray-800 dark:bg-gray-800/40 dark:hover:border-emerald-900 dark:hover:bg-emerald-950/20"
              >
                <button
                  type="button"
                  class="flex min-w-0 flex-1 items-center gap-2.5 text-left disabled:cursor-wait disabled:opacity-70"
                  :title="`在此预览 ${item.name}`"
                  :disabled="previewOpeningRef === item.ref"
                  @click="openItem(item)"
                >
                  <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg" :class="fileTone(item.name)" aria-hidden="true">
                    <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z" />
                      <path d="M14 2v6h6" />
                    </svg>
                  </span>
                  <span class="min-w-0 flex-1">
                    <span class="block truncate text-xs font-semibold text-gray-800 dark:text-gray-100">{{ item.name }}</span>
                    <span class="mt-0.5 block truncate text-[10.5px] text-gray-400 dark:text-gray-500">
                      {{ item.space_name }}<template v-if="directoryOf(item)"> / {{ directoryOf(item) }}</template>
                    </span>
                  </span>
                  <span class="flex shrink-0 flex-col items-end gap-0.5">
                    <span class="text-[10.5px] text-gray-400 dark:text-gray-500">{{ formatTime(item.modified_at) }}</span>
                    <span class="text-[10px] text-gray-300 transition-colors group-hover:text-emerald-500 dark:text-gray-600">
                      {{ previewOpeningRef === item.ref ? "载入中…" : "预览 →" }}
                    </span>
                  </span>
                </button>
                <button
                  type="button"
                  class="shrink-0 rounded-md border border-gray-200/80 bg-white px-2 py-1 text-[10px] font-medium text-gray-500 transition-colors hover:border-emerald-300 hover:text-emerald-600 dark:border-gray-700 dark:bg-gray-900/50 dark:text-gray-400 dark:hover:border-emerald-800 dark:hover:text-emerald-400"
                  :title="`在工作空间打开 ${item.name}`"
                  @click="openInWorkspace(item)"
                >
                  打开 ↗
                </button>
              </div>
            </div>
          </section>
        </div>

        <p v-if="truncated" class="shrink-0 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[10.5px] leading-relaxed text-amber-700 dark:bg-amber-950/30 dark:text-amber-300">
          文件较多，扫描在上限处截断；当前结果可能不完整，请用搜索、空间筛选或到团队空间查看全部。
        </p>
        <p v-else-if="total > items.length" class="shrink-0 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[10.5px] leading-relaxed text-amber-700 dark:bg-amber-950/30 dark:text-amber-300">
          还有 {{ total - items.length }} 个匹配文件未展示，请用搜索或空间筛选缩小范围，或到团队空间查看全部。
        </p>
      </template>
    </div>

    <footer class="flex shrink-0 items-center justify-between gap-2 border-t border-gray-100 px-3.5 py-2 text-[10.5px] text-gray-400 dark:border-gray-800 dark:text-gray-500">
      <div class="flex min-w-0 items-center gap-2.5">
        <span class="truncate">最近修改倒序 · 只显示有权限的文件</span>
        <button
          v-if="widget.hide_header"
          type="button"
          class="shrink-0 hover:text-primary disabled:opacity-50"
          :disabled="loading"
          @click="loadRecent({ forceRefresh: true })"
        >
          {{ loading ? "刷新中…" : "刷新" }}
        </button>
      </div>
      <button type="button" class="shrink-0 font-medium text-primary hover:underline disabled:cursor-not-allowed disabled:opacity-40" :disabled="!spaces.length" @click="openTeamSpace">跳转到团队空间 →</button>
    </footer>
  </section>
  <LogFilePreviewModal
    :open="Boolean(filePreview)"
    :payload="filePreview"
    @close="closeFilePreview"
  />
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import type { LogFilePreviewPayload } from "@/components/chat/LogFilePreviewModal.vue"
import { useReadonlyFilePreview } from "@/composables/useReadonlyFilePreview"
import axios from "@/utils/axios"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import {
  computeServeRenewalDelay,
  requestWorkspaceServeTicket,
} from "@/utils/workspaceFilePreview"
import {
  buildTeamRecentFilePreviewPayload,
  buildWorkbenchTeamFileUrl,
} from "@/utils/workbenchTeamLinks"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

const LogFilePreviewModal = defineAsyncComponent(
  () => import("@/components/chat/LogFilePreviewModal.vue"),
)

interface TeamRecentSpace {
  id: string
  name: string
  member_count: number
  recent_count: number
}

interface TeamRecentItem {
  space_id: string
  space_name: string
  name: string
  ref: string
  rel_path: string
  modified_at: string
}

const props = defineProps<{ widget: WorkbenchWidget }>()
const emit = defineEmits<{
  (e: "navigate", url: string, newTab: boolean): void
}>()
const { filePreview, openFilePreview, closeFilePreview } = useReadonlyFilePreview()

const loading = ref(true)
const loaded = ref(false)
const error = ref("")
const spaces = ref<TeamRecentSpace[]>([])
const items = ref<TeamRecentItem[]>([])
const total = ref(0)
const truncated = ref(false)
const activeSpaceId = ref("all")
const query = ref("")
const previewOpeningRef = ref("")
let loadSeq = 0
let queryTimer: ReturnType<typeof setTimeout> | null = null
let previewOpenSeq = 0
let serveRenewalTimer: ReturnType<typeof setTimeout> | null = null

const limit = computed(() => {
  const value = Number(props.widget.config?.limit)
  return Number.isFinite(value) ? Math.max(3, Math.min(12, Math.round(value))) : 8
})
const daysValue = computed(() => {
  const value = Number(props.widget.config?.days)
  return Number.isFinite(value) ? Math.max(1, Math.min(30, Math.round(value))) : 7
})
const allTotal = computed(() =>
  spaces.value.reduce((sum, space) => sum + Number(space.recent_count || 0), 0)
)
const hasActiveFilters = computed(() =>
  activeSpaceId.value !== "all" || query.value.trim().length > 0
)

function dateKey(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return "unknown"
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`
}

function groupLabel(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return "不知道时间"
  const today = new Date()
  const midnight = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime()
  const target = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
  const diff = Math.round((midnight - target) / 86400000)
  if (diff === 0) return "今天"
  if (diff === 1) return "昨天"
  return `${date.getMonth() + 1}月${date.getDate()}日`
}

const groupedItems = computed(() => {
  const groups: { key: string; label: string; items: TeamRecentItem[] }[] = []
  const byKey = new Map<string, { key: string; label: string; items: TeamRecentItem[] }>()
  for (const item of items.value) {
    const key = dateKey(item.modified_at)
    let group = byKey.get(key)
    if (!group) {
      group = { key, label: groupLabel(item.modified_at), items: [] }
      byKey.set(key, group)
      groups.push(group)
    }
    group.items.push(item)
  }
  return groups
})

function formatTime(value: string): string {
  return formatWorkbenchRelativeTime(value) || ""
}

function apiError(error: any, fallback: string): string {
  const detail = error?.response?.data?.detail
  if (typeof detail === "string" && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length) return String(detail[0]?.msg || fallback)
  return fallback
}

function directoryOf(item: TeamRecentItem): string {
  const index = item.rel_path.lastIndexOf("/")
  return index > 0 ? item.rel_path.slice(0, index) : ""
}

function fileTone(name: string): string {
  const ext = name.split(".").pop()?.toLowerCase() || ""
  if (["pdf"].includes(ext)) return "bg-rose-50 text-rose-600 dark:bg-rose-950/40 dark:text-rose-400"
  if (["xlsx", "xls", "csv"].includes(ext)) return "bg-emerald-50 text-emerald-600 dark:bg-emerald-950/40 dark:text-emerald-400"
  if (["doc", "docx"].includes(ext)) return "bg-blue-50 text-blue-600 dark:bg-blue-950/40 dark:text-blue-400"
  if (["html", "htm"].includes(ext)) return "bg-violet-50 text-violet-600 dark:bg-violet-950/40 dark:text-violet-400"
  return "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400"
}

function clearFilters() {
  activeSpaceId.value = "all"
  query.value = ""
}

async function loadRecent(options: { forceRefresh?: boolean } = {}) {
  if (queryTimer !== null) {
    clearTimeout(queryTimer)
    queryTimer = null
  }
  const seq = ++loadSeq
  loading.value = true
  error.value = ""
  try {
    const params: Record<string, string | number | boolean> = {
      limit: limit.value,
      days: daysValue.value,
    }
    if (options.forceRefresh) params.refresh = true
    if (activeSpaceId.value !== "all") params.space_id = activeSpaceId.value
    const keyword = query.value.trim().slice(0, 120)
    if (keyword) params.keyword = keyword
    const response = await axios.get("/api/v1/chat/fs/team-spaces/recent", {
      params,
    })
    if (seq !== loadSeq) return
    const data = response.data?.data || {}
    items.value = Array.isArray(data.items) ? data.items as TeamRecentItem[] : []
    spaces.value = Array.isArray(data.spaces) ? data.spaces as TeamRecentSpace[] : []
    total.value = Number(data.total ?? 0) || 0
    truncated.value = Boolean(data.truncated)
    if (activeSpaceId.value !== "all" && !spaces.value.some((space) => space.id === activeSpaceId.value)) {
      activeSpaceId.value = "all"
    }
    loaded.value = true
  } catch (err: any) {
    if (seq !== loadSeq) return
    error.value = apiError(err, "暂时无法获取团队空间最近更新")
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function clearServeRenewalTimer() {
  if (serveRenewalTimer !== null) {
    clearTimeout(serveRenewalTimer)
    serveRenewalTimer = null
  }
}

const SERVE_RENEWAL_RETRY_DELAY_MS = 10_000
const SERVE_RENEWAL_MIN_REMAINING_MS = 30_000
const SERVE_RENEWAL_MAX_RETRIES = 2

function scheduleServeRenewal(payload: LogFilePreviewPayload, retryCount = 0) {
  clearServeRenewalTimer()
  if (!payload.serveUrl || !payload.serveExpiresAt || !payload.serveRef) return
  const delay =
    retryCount > 0 ? SERVE_RENEWAL_RETRY_DELAY_MS : computeServeRenewalDelay(payload.serveExpiresAt)
  if (delay <= 0) return
  serveRenewalTimer = setTimeout(async () => {
    serveRenewalTimer = null
    if (filePreview.value !== payload) return
    const ticket = await requestWorkspaceServeTicket({
      ref: payload.serveRef,
      name: payload.title,
    })
    if (filePreview.value !== payload) return
    if (!ticket) {
      const remainingMs = payload.serveExpiresAt! * 1000 - Date.now()
      if (retryCount < SERVE_RENEWAL_MAX_RETRIES && remainingMs > SERVE_RENEWAL_MIN_REMAINING_MS) {
        scheduleServeRenewal(payload, retryCount + 1)
      }
      return
    }
    // 新票据换掉 iframe 的 src，页面会重新加载一次；这是签名 URL 续签的代价。
    filePreview.value = {
      ...payload,
      serveUrl: ticket.entryUrl,
      serveExpiresAt: ticket.expiresAt,
    }
  }, delay)
}

watch(filePreview, (payload) => {
  if (!payload?.serveUrl) {
    clearServeRenewalTimer()
    return
  }
  scheduleServeRenewal(payload)
})

async function openItem(item: TeamRecentItem) {
  if (previewOpeningRef.value === item.ref) return
  const seq = ++previewOpenSeq
  const payload = buildTeamRecentFilePreviewPayload(item)
  if (payload.type !== "html") {
    previewOpeningRef.value = ""
    openFilePreview(payload)
    return
  }

  previewOpeningRef.value = item.ref
  const ticket = await requestWorkspaceServeTicket({ ref: item.ref, name: item.name })
  if (seq !== previewOpenSeq) return
  previewOpeningRef.value = ""
  openFilePreview(buildTeamRecentFilePreviewPayload(item, ticket))
}

function openInWorkspace(item: TeamRecentItem) {
  const url = buildWorkbenchTeamFileUrl(item.ref)
  if (url) emit("navigate", url, false)
}

function openTeamSpace() {
  if (!spaces.value.length) return
  const spaceId = activeSpaceId.value !== "all" ? activeSpaceId.value : (spaces.value[0]?.id || "")
  const url = spaceId
    ? `/dashboard/workspace?ref=${encodeURIComponent(`team/${spaceId}`)}`
    : "/dashboard/workspace"
  emit("navigate", url, false)
}

watch([limit, daysValue], () => {
  void loadRecent()
})

watch([activeSpaceId, query], () => {
  if (queryTimer !== null) clearTimeout(queryTimer)
  queryTimer = setTimeout(() => {
    queryTimer = null
    void loadRecent()
  }, 250)
})

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadRecent({ forceRefresh: true })
  })
}

onMounted(() => {
  void loadRecent()
})

onBeforeUnmount(() => {
  if (queryTimer !== null) clearTimeout(queryTimer)
  loadSeq += 1
  previewOpenSeq += 1
  clearServeRenewalTimer()
})
</script>
