<template>
  <section class="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <header
      v-if="!widget.hide_header"
      :inert="Boolean(editing)"
      class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800"
    >
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor">
          <path d="m12 3 2.8 5.9 6.4.9-4.6 4.5 1.1 6.4-5.7-3-5.7 3 1.1-6.4L3 9.8l6.4-.9z" />
        </svg>
      </span>
      <div class="min-w-0 flex-1">
        <h2 class="truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
          {{ widget.title || "我的收藏" }}
        </h2>
        <p class="mt-0.5 truncate text-[10.5px] text-gray-400 dark:text-gray-500">报表与知识库，一处快速打开</p>
      </div>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新我的收藏"
        aria-label="刷新我的收藏"
        :disabled="reportsLoading || knowledgeLoading"
        @click="reloadAll"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': reportsLoading || knowledgeLoading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </header>

    <div :inert="Boolean(editing)" class="flex min-h-0 flex-1 flex-col gap-2.5 px-3.5 pb-3 pt-2.5">
      <div class="inline-flex w-fit shrink-0 items-center gap-0.5 rounded-lg bg-gray-100 p-0.5 dark:bg-gray-800" role="tablist" aria-label="我的收藏类型">
        <button
          type="button"
          role="tab"
          :aria-selected="view === 'reports'"
          class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors"
          :class="view === 'reports' ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-700 dark:text-gray-100' : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="view = 'reports'"
        >
          <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 19V5m0 14h16M8 15v-4m4 4V7m4 8v-6" /></svg>
          报表
          <span class="rounded-full bg-violet-50 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-violet-700 dark:bg-violet-950/50 dark:text-violet-300">{{ reportTotal }}</span>
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="view === 'knowledge'"
          class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors"
          :class="view === 'knowledge' ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-700 dark:text-gray-100' : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="view = 'knowledge'"
        >
          <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" /><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2Z" /></svg>
          知识库
          <span class="rounded-full bg-violet-50 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-violet-700 dark:bg-violet-950/50 dark:text-violet-300">{{ knowledgeTotal }}</span>
        </button>
      </div>

      <div
        v-if="currentError"
        class="flex shrink-0 items-start gap-2 rounded-lg bg-amber-50 px-2.5 py-2 text-[11px] leading-relaxed text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ currentError }}</span>
        <button type="button" class="shrink-0 font-semibold underline" @click="reloadCurrent">重试</button>
      </div>

      <div v-if="currentLoading && !currentLoaded" class="space-y-2" aria-hidden="true">
        <div class="h-12 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-12 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div v-else-if="currentItems.length" class="min-h-0 flex-1 space-y-1.5 overflow-y-auto pr-0.5" :class="widget.height_px ? '' : 'max-h-[440px]'">
        <template v-if="view === 'reports'">
          <article
            v-for="item in displayedReports"
            :key="`report:${item.id}`"
            class="flex items-start gap-2 rounded-xl border border-gray-100 bg-gray-50/70 px-2.5 py-2 transition-colors hover:border-violet-200 hover:bg-violet-50/30 dark:border-gray-800 dark:bg-gray-800/40 dark:hover:border-violet-900"
          >
            <button type="button" class="flex min-w-0 flex-1 items-start gap-2 text-left" :title="`打开报表：${item.title}`" @click="openReport(item)">
              <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-violet-50 text-violet-600 dark:bg-violet-950/40 dark:text-violet-400" aria-hidden="true">
                <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 19V5m0 14h16M8 15v-4m4 4V7m4 8v-6" /></svg>
              </span>
              <span class="min-w-0 flex-1">
                <span class="block truncate text-xs font-semibold text-gray-800 dark:text-gray-100">{{ item.title || "未命名报表" }}</span>
                <span class="mt-0.5 block truncate text-[10.5px] text-gray-400 dark:text-gray-500">{{ item.description || "数据门户报表" }}</span>
                <span v-if="reportTags(item).length" class="mt-1 flex flex-wrap gap-1">
                  <span v-for="tag in reportTags(item)" :key="tag" class="rounded bg-gray-100 px-1.5 py-0.5 text-[9.5px] text-gray-500 dark:bg-gray-800 dark:text-gray-400">{{ tag }}</span>
                </span>
              </span>
              <span class="shrink-0 pt-1 text-[10.5px] text-gray-400 dark:text-gray-500">{{ formatTime(item.updated_at) }}</span>
            </button>
            <button
              type="button"
              class="shrink-0 rounded-md p-1 text-sm leading-none text-amber-400 transition-colors hover:bg-amber-50 hover:text-amber-500 disabled:cursor-not-allowed disabled:opacity-40 dark:hover:bg-amber-950/30"
              :disabled="Boolean(busyKey)"
              title="取消收藏"
              :aria-label="`取消收藏 ${item.title || '未命名报表'}`"
              @click="removeReport(item)"
            >
              <span :class="{ 'animate-pulse': busyKey === `report:${item.id}` }">★</span>
            </button>
          </article>
        </template>

        <template v-else>
          <article
            v-for="item in displayedKnowledge"
            :key="`kb:${item.id}`"
            class="flex items-start gap-2 rounded-xl border border-gray-100 bg-gray-50/70 px-2.5 py-2 transition-colors hover:border-violet-200 hover:bg-violet-50/30 dark:border-gray-800 dark:bg-gray-800/40 dark:hover:border-violet-900"
          >
            <button type="button" class="flex min-w-0 flex-1 items-start gap-2 text-left" :title="`打开知识库：${item.name}`" @click="openKnowledge(item)">
              <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600 dark:bg-blue-950/40 dark:text-blue-400" aria-hidden="true">
                <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" /><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2Z" /></svg>
              </span>
              <span class="min-w-0 flex-1">
                <span class="block truncate text-xs font-semibold text-gray-800 dark:text-gray-100">{{ item.name || "未命名知识库" }}</span>
                <span class="mt-0.5 block truncate text-[10.5px] text-gray-400 dark:text-gray-500">{{ item.doc_count }} 篇文档 · 知识库</span>
                <span class="mt-1 block text-[10.5px] text-gray-400 dark:text-gray-500">{{ formatTime(item.updated_at) }}</span>
              </span>
            </button>
            <button
              type="button"
              class="shrink-0 rounded-md p-1 text-sm leading-none text-amber-400 transition-colors hover:bg-amber-50 hover:text-amber-500 disabled:cursor-not-allowed disabled:opacity-40 dark:hover:bg-amber-950/30"
              :disabled="Boolean(busyKey)"
              title="取消收藏"
              :aria-label="`取消收藏 ${item.name || '未命名知识库'}`"
              @click="removeKnowledge(item)"
            >
              <span :class="{ 'animate-pulse': busyKey === `knowledge:${item.id}` }">★</span>
            </button>
          </article>
        </template>

        <p v-if="currentTotal > currentItems.length" class="pt-0.5 text-[10.5px] text-gray-400 dark:text-gray-500">
          还有 {{ currentTotal - currentItems.length }} 个{{ view === 'reports' ? '报表' : '知识库' }}收藏未展示。
        </p>
      </div>

      <div v-else-if="!currentError" class="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 px-4 py-8 text-center dark:border-gray-700">
        <span class="flex h-9 w-9 items-center justify-center rounded-xl bg-violet-50 text-violet-600 dark:bg-violet-950/40 dark:text-violet-400" aria-hidden="true">
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 17.3-5.1 3.1 1.36-5.88L4 10.6l6.02-.52L12 4.5l1.98 5.58L20 10.6l-4.26 3.92 1.36 5.88z" /></svg>
        </span>
        <p class="mt-2 text-xs font-medium text-gray-600 dark:text-gray-300">{{ view === 'reports' ? "还没有收藏报表" : "还没有收藏知识库" }}</p>
        <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">{{ view === 'reports' ? "在数据门户遇到常用报表时点亮星标，这里会汇总出现。" : "在知识库里点亮收藏星标，这里会汇总出现。" }}</p>
      </div>
    </div>

    <footer class="flex shrink-0 items-center justify-between gap-2 border-t border-gray-100 px-3.5 py-2 text-[10.5px] text-gray-400 dark:border-gray-800 dark:text-gray-500">
      <span class="min-w-0 truncate">共 {{ currentTotal }} 个收藏</span>
      <button
        type="button"
        class="pointer-events-auto shrink-0 rounded-md bg-violet-600 px-2 py-1 text-[10.5px] font-semibold text-white transition-colors hover:bg-violet-700 disabled:cursor-not-allowed disabled:opacity-40"
        :disabled="!canImportFavorites"
        :title="importButtonTitle"
        @click="importFavorites"
      >
        加入快捷入口
      </button>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { useToast } from "@/composables/useToast"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import {
  WORKBENCH_REFRESH_TOKEN_KEY,
  type WorkbenchQuickLinkItem,
  type WorkbenchWidget,
} from "@/types/workbench"

interface SavedReportFavorite {
  id: string
  title?: string
  description?: string | null
  tags?: string[]
  updated_at?: string | null
  is_favorite?: boolean
}

interface KnowledgeFavorite {
  id: string
  name?: string
  doc_count?: number
  updated_at?: string | null
  is_favorited?: boolean
}

const props = defineProps<{
  widget: WorkbenchWidget
  editing?: boolean
}>()
const emit = defineEmits<{
  (e: "navigate", url: string, newTab: boolean): void
  (e: "import-favorites", links: WorkbenchQuickLinkItem[]): void
}>()

const { showToast } = useToast()

const view = ref<"reports" | "knowledge">("reports")
const reportFavorites = ref<SavedReportFavorite[]>([])
const knowledgeFavorites = ref<KnowledgeFavorite[]>([])
const reportTotal = ref(0)
const knowledgeTotal = ref(0)
const reportsLoading = ref(true)
const knowledgeLoading = ref(true)
const reportsLoaded = ref(false)
const knowledgeLoaded = ref(false)
const knowledgeComplete = ref(false)
const reportsError = ref("")
const knowledgeError = ref("")
const busyKey = ref("")
let reportsSeq = 0
let knowledgeSeq = 0
let unmounted = false
let reportsRemovedDuringLoad = new Set<string>()
let knowledgeRemovedDuringLoad = new Set<string>()

const limit = computed(() => {
  const value = Number(props.widget.config?.limit)
  return Number.isFinite(value) ? Math.max(3, Math.min(20, Math.round(value))) : 6
})
const displayedReports = computed(() => reportFavorites.value.slice(0, limit.value))
const displayedKnowledge = computed(() => knowledgeFavorites.value.slice(0, limit.value))
const currentItems = computed(() => view.value === "reports" ? displayedReports.value : displayedKnowledge.value)
const currentTotal = computed(() => view.value === "reports" ? reportTotal.value : knowledgeTotal.value)
const currentLoaded = computed(() => view.value === "reports" ? reportsLoaded.value : knowledgeLoaded.value)
const currentLoading = computed(() => view.value === "reports" ? reportsLoading.value : knowledgeLoading.value)
const currentError = computed(() => view.value === "reports" ? reportsError.value : knowledgeError.value)
const favoriteQuickLinks = computed<WorkbenchQuickLinkItem[]>(() => {
  const reportLinks: WorkbenchQuickLinkItem[] = reportFavorites.value.map((item) => ({
    id: `fav-report-${item.id}`.slice(0, 64),
    name: String(item.title || "未命名报表").slice(0, 40),
    subtitle: "来自我的收藏 · 报表",
    url: `/dashboard/chat?dataset_portal=1&report_id=${encodeURIComponent(item.id)}`,
    icon: "chart",
    open_in_new_tab: false,
  }))
  const knowledgeLinks: WorkbenchQuickLinkItem[] = knowledgeFavorites.value.map((item) => ({
    id: `fav-knowledge-${item.id}`.slice(0, 64),
    name: String(item.name || "未命名知识库").slice(0, 40),
    subtitle: "来自我的收藏 · 知识库",
    url: `/dashboard/resource-square/knowledge/${encodeURIComponent(item.id)}`,
    icon: "book",
    open_in_new_tab: false,
  }))
  return [...reportLinks, ...knowledgeLinks].filter((item) => item.name.trim() && item.url)
})
const canImportFavorites = computed(() =>
  reportsLoaded.value &&
  knowledgeLoaded.value &&
  knowledgeComplete.value &&
  !reportsLoading.value &&
  !knowledgeLoading.value &&
  !reportsError.value &&
  !knowledgeError.value &&
  favoriteQuickLinks.value.length > 0
)

function apiError(error: any, fallback: string): string {
  const detail = error?.response?.data?.detail
  if (typeof detail === "string" && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length) return String(detail[0]?.msg || fallback)
  return fallback
}

function formatTime(value?: string | null): string {
  return formatWorkbenchRelativeTime(value) || ""
}

function toIsoTimestamp(value: unknown): string | null {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null
  const text = String(value).trim()
  if (!text) return null
  let millis: number
  if (/^\d+(?:\.\d+)?$/.test(text)) {
    const numeric = Number(text)
    if (!Number.isFinite(numeric)) return null
    // RAGFlow 的 update_time 是毫秒；本地元数据常见为秒。
    millis = numeric > 1e11 ? numeric : numeric * 1000
  } else {
    millis = new Date(text).getTime()
  }
  if (!Number.isFinite(millis)) return null
  const date = new Date(millis)
  return Number.isNaN(date.getTime()) ? null : date.toISOString()
}

function reportTags(item: SavedReportFavorite): string[] {
  return Array.isArray(item.tags) ? item.tags.filter(Boolean).slice(0, 2) : []
}

function normalizeReport(item: any): SavedReportFavorite | null {
  const id = String(item?.id || "").trim()
  if (!id) return null
  return {
    id,
    title: String(item.title || ""),
    description: item.description ?? "",
    tags: Array.isArray(item.tags) ? item.tags.map((tag: unknown) => String(tag)) : [],
    updated_at: item.updated_at ?? null,
    is_favorite: item.is_favorite === true,
  }
}

function normalizeKnowledge(item: any): KnowledgeFavorite | null {
  const id = String(item?.id || item?.ragflow_dataset_id || "").trim()
  if (!id) return null
  return {
    id,
    name: String(item.name || item.title || ""),
    doc_count: Number(item.doc_count ?? item.document_count ?? 0) || 0,
    updated_at: toIsoTimestamp(item.update_time) ?? toIsoTimestamp(item.updated_at),
    is_favorited: item.is_favorited === true,
  }
}

async function loadReports() {
  const seq = ++reportsSeq
  reportsRemovedDuringLoad = new Set<string>()
  reportsLoading.value = true
  reportsError.value = ""
  try {
    const response = await axios.get("/api/portal/saved-reports", { params: { scope: "all" } })
    if (seq !== reportsSeq) return
    const raw = response.data?.data
    const list = Array.isArray(raw) ? raw : []
    reportFavorites.value = list
      .filter(
        (item: any) =>
          item?.is_favorite === true
          && !reportsRemovedDuringLoad.has(String(item?.id || "")),
      )
      .map(normalizeReport)
      .filter((item: SavedReportFavorite | null): item is SavedReportFavorite => Boolean(item))
    reportTotal.value = reportFavorites.value.length
    reportsLoaded.value = true
  } catch (error: any) {
    if (seq !== reportsSeq) return
    reportsError.value = apiError(error, "暂时无法获取收藏的报表")
  } finally {
    if (seq === reportsSeq) reportsLoading.value = false
  }
}

let knowledgeAbortController: AbortController | null = null

async function loadKnowledge() {
  const seq = ++knowledgeSeq
  knowledgeAbortController?.abort()
  const controller = new AbortController()
  knowledgeAbortController = controller
  knowledgeRemovedDuringLoad = new Set<string>()
  knowledgeLoading.value = true
  knowledgeError.value = ""
  knowledgeComplete.value = false
  try {
    const collected: any[] = []
    const seenIds = new Set<string>()
    let total = 0
    let page = 1
    let truncatedByDuplicatePage = false
    while (page <= 100) {
      if (seq !== knowledgeSeq || controller.signal.aborted) return
      const response = await axios.get("/api/portal/ragflow/datasets", {
        params: { favorite: 1, page, page_size: 5000, include_missing: 0 },
        signal: controller.signal,
      })
      if (seq !== knowledgeSeq || controller.signal.aborted) return
      const raw = response.data?.data
      const batch = Array.isArray(raw) ? raw : []
      let addedInPage = 0
      for (const item of batch) {
        const rawId = String(item?.id || item?.ragflow_dataset_id || "").trim()
        if (rawId) {
          if (seenIds.has(rawId)) continue
          seenIds.add(rawId)
        }
        collected.push(item)
        addedInPage += 1
      }
      total = Number(response.data?.total ?? collected.length) || 0
      if (!batch.length || addedInPage === 0) {
        if (batch.length > 0 && addedInPage === 0) truncatedByDuplicatePage = true
        break
      }
      if (collected.length >= total) break
      page += 1
    }
    const knowledgeIdOf = (item: any) =>
      String(item?.id || item?.ragflow_dataset_id || "").trim()
    const removedVisibleCount = collected.filter((item: any) =>
      knowledgeRemovedDuringLoad.has(knowledgeIdOf(item)),
    ).length
    const normalized = collected
      .filter(
        (item: any) =>
          item?.is_favorited !== false
          && !knowledgeRemovedDuringLoad.has(knowledgeIdOf(item)),
      )
      .map(normalizeKnowledge)
      .filter((item: KnowledgeFavorite | null): item is KnowledgeFavorite => Boolean(item))
    const unique = new Map<string, KnowledgeFavorite>()
    for (const item of normalized) unique.set(item.id, item)
    knowledgeFavorites.value = Array.from(unique.values())
    const allLoaded = !truncatedByDuplicatePage && collected.length >= total
    knowledgeComplete.value = allLoaded
    knowledgeTotal.value = allLoaded
      ? knowledgeFavorites.value.length
      : Math.max(0, total - removedVisibleCount)
    knowledgeLoaded.value = true
    if (truncatedByDuplicatePage) {
      knowledgeError.value = "知识库收藏分页数据出现重复，结果可能不完整，请点击刷新重试"
    }
  } catch (error: any) {
    if (seq !== knowledgeSeq || controller.signal.aborted) return
    knowledgeError.value = apiError(error, "暂时无法获取收藏的知识库")
  } finally {
    if (knowledgeAbortController === controller) knowledgeAbortController = null
    if (seq === knowledgeSeq) knowledgeLoading.value = false
  }
}

async function reloadAll() {
  await Promise.all([loadReports(), loadKnowledge()])
}

async function reloadCurrent() {
  if (view.value === "reports") await loadReports()
  else await loadKnowledge()
}

function openReport(item: SavedReportFavorite) {
  emit("navigate", `/dashboard/chat?dataset_portal=1&report_id=${encodeURIComponent(item.id)}`, false)
}

function openKnowledge(item: KnowledgeFavorite) {
  emit("navigate", `/dashboard/resource-square/knowledge/${encodeURIComponent(item.id)}`, false)
}

async function removeReport(item: SavedReportFavorite) {
  const key = `report:${item.id}`
  if (busyKey.value) return
  busyKey.value = key
  try {
    await axios.put(`/api/portal/saved-reports/${encodeURIComponent(item.id)}/prefs`, { is_favorite: false })
    if (reportsLoading.value) reportsRemovedDuringLoad.add(item.id)
    if (unmounted) return
    reportFavorites.value = reportFavorites.value.filter((entry) => entry.id !== item.id)
    reportTotal.value = reportFavorites.value.length
    showToast("已取消收藏", "success")
  } catch (error: any) {
    if (!unmounted) showToast(apiError(error, "取消收藏失败，请稍后重试"), "error")
  } finally {
    if (!unmounted && busyKey.value === key) busyKey.value = ""
  }
}

async function removeKnowledge(item: KnowledgeFavorite) {
  const key = `knowledge:${item.id}`
  if (busyKey.value) return
  busyKey.value = key
  try {
    await axios.delete(`/api/portal/ragflow/datasets/${encodeURIComponent(item.id)}/favorite`)
    if (knowledgeLoading.value) knowledgeRemovedDuringLoad.add(item.id)
    if (unmounted) return
    knowledgeFavorites.value = knowledgeFavorites.value.filter((entry) => entry.id !== item.id)
    knowledgeTotal.value = knowledgeComplete.value
      ? knowledgeFavorites.value.length
      : Math.max(0, knowledgeTotal.value - 1)
    showToast("已取消收藏", "success")
  } catch (error: any) {
    if (!unmounted) showToast(apiError(error, "取消收藏失败，请稍后重试"), "error")
  } finally {
    if (!unmounted && busyKey.value === key) busyKey.value = ""
  }
}

function importFavorites() {
  if (!canImportFavorites.value) return
  emit("import-favorites", favoriteQuickLinks.value)
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void reloadAll()
  })
}

const importButtonTitle = computed(() => {
  if (canImportFavorites.value) return "把全部收藏加入快捷入口"
  if (knowledgeLoaded.value && !knowledgeComplete.value) {
    return "知识库收藏尚未完整加载（分页不完整），请先刷新知识库收藏后再导入"
  }
  return "请等待两个收藏来源都加载成功，或先重试失败的来源"
})

onMounted(() => {
  void reloadAll()
})

onBeforeUnmount(() => {
  unmounted = true
  reportsSeq += 1
  knowledgeSeq += 1
  knowledgeAbortController?.abort()
  knowledgeAbortController = null
})
</script>
