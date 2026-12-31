<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import WorkbenchShareTargetGlyph from "./WorkbenchShareTargetGlyph.vue"
import WorkbenchViewMiniPreview from "./WorkbenchViewMiniPreview.vue"
import WorkbenchViewShareSaveDialog from "./WorkbenchViewShareSaveDialog.vue"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"
import {
  acceptWorkbenchViewShare,
  fetchReceivedWorkbenchShares,
  fetchSentWorkbenchShares,
  workbenchShareErrorDetail,
  type WorkbenchShareAcceptResult,
  type WorkbenchShareReceivedItem,
  type WorkbenchShareSentItem,
  type WorkbenchShareTargetSummary,
} from "@/api/workbenchViewShare"
import { workbenchShareTargetTypeLabel } from "@/utils/workbenchViewShare"

const PAGE_SIZE = 100

const props = withDefaults(
  defineProps<{
    visible: boolean
    initialTab?: "received" | "sent"
    existingViewNames?: readonly string[]
    saveDisabledReason?: string
  }>(),
  {
    initialTab: "received",
    existingViewNames: () => [],
    saveDisabledReason: "",
  },
)

const emit = defineEmits<{
  (e: "close"): void
  (e: "accepted", result: WorkbenchShareAcceptResult): void
  (e: "open-view", viewId: string): void
  (e: "request-share"): void
}>()

const dialogRef = ref<HTMLElement | null>(null)
const activeTab = ref<"received" | "sent">("received")
const receivedItems = ref<WorkbenchShareReceivedItem[]>([])
const sentItems = ref<WorkbenchShareSentItem[]>([])
const receivedPending = ref(0)
const receivedTotal = ref(0)
const sentTotal = ref(0)
const receivedLoaded = ref(false)
const sentLoaded = ref(false)
const loadingReceived = ref(false)
const loadingSent = ref(false)
const loadingMoreReceived = ref(false)
const loadingMoreSent = ref(false)
const errorReceived = ref("")
const errorSent = ref("")
const moreReceivedError = ref("")
const moreSentError = ref("")
const saveTarget = ref<WorkbenchShareReceivedItem | null>(null)
const saveDialogOpen = ref(false)
const savingShare = ref(false)
const saveError = ref("")
let receivedSeq = 0
let sentSeq = 0

const receivedCount = computed(() =>
  receivedLoaded.value ? receivedTotal.value : receivedItems.value.length,
)
const sentCount = computed(() => (sentLoaded.value ? sentTotal.value : sentItems.value.length))
const receivedHasMore = computed(
  () => receivedLoaded.value && receivedItems.value.length < receivedTotal.value,
)
const sentHasMore = computed(
  () => sentLoaded.value && sentItems.value.length < sentTotal.value,
)

useWorkbenchDialogFocus({
  visible: () => props.visible,
  dialog: dialogRef,
})

function formatTime(value?: string | null): string {
  if (!value) return ""
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
}

function initials(name?: string | null): string {
  return (name || "同").trim().slice(0, 1) || "同"
}

function receivedStatusLabel(status: string): string {
  return status === "PENDING" ? "待保存" : "已保存"
}

function targetChipClass(type: string): string {
  if (type === "department") {
    return "bg-teal-50 text-teal-700 dark:bg-teal-950/30 dark:text-teal-300"
  }
  if (type === "role") {
    return "bg-amber-50 text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
  }
  return "bg-blue-50 text-blue-700 dark:bg-blue-950/30 dark:text-blue-300"
}

function sentState(item: WorkbenchShareSentItem): { label: string; className: string } {
  if (item.pending_count === 0) {
    return {
      label: "全部已处理",
      className: "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/30 dark:text-emerald-300",
    }
  }
  if (item.saved_count > 0) {
    return {
      label: "进行中",
      className: "bg-blue-50 text-blue-700 dark:bg-blue-950/30 dark:text-blue-300",
    }
  }
  return {
    label: "等待接受",
    className: "bg-amber-50 text-amber-700 dark:bg-amber-950/30 dark:text-amber-300",
  }
}

function progressWidth(count: number, total: number): string {
  if (!total) return "0%"
  return `${Math.max(0, Math.min(100, (count / total) * 100))}%`
}

function targetLabel(target: WorkbenchShareTargetSummary): string {
  return workbenchShareTargetTypeLabel(target.type)
}

function appendUniqueById<T extends { id: string }>(current: T[], incoming: T[]): T[] {
  const seen = new Set(current.map((item) => item.id))
  const merged = [...current]
  for (const item of incoming) {
    if (seen.has(item.id)) continue
    seen.add(item.id)
    merged.push(item)
  }
  return merged
}

async function loadReceived() {
  const seq = ++receivedSeq
  loadingReceived.value = true
  loadingMoreReceived.value = false
  errorReceived.value = ""
  moreReceivedError.value = ""
  try {
    const data = await fetchReceivedWorkbenchShares("all", PAGE_SIZE, 0)
    if (seq !== receivedSeq) return
    receivedItems.value = data.items
    receivedPending.value = data.pending_count
    receivedTotal.value = data.total || data.items.length
    receivedLoaded.value = true
  } catch (error) {
    if (seq !== receivedSeq) return
    errorReceived.value = workbenchShareErrorDetail(error, "加载收到的分享失败，请重试")
  } finally {
    if (seq === receivedSeq) loadingReceived.value = false
  }
}

async function loadSent() {
  const seq = ++sentSeq
  loadingSent.value = true
  loadingMoreSent.value = false
  errorSent.value = ""
  moreSentError.value = ""
  try {
    const data = await fetchSentWorkbenchShares(PAGE_SIZE, 0)
    if (seq !== sentSeq) return
    sentItems.value = data.items
    sentTotal.value = data.total || data.items.length
    sentLoaded.value = true
  } catch (error) {
    if (seq !== sentSeq) return
    errorSent.value = workbenchShareErrorDetail(error, "加载发出的分享失败，请重试")
  } finally {
    if (seq === sentSeq) loadingSent.value = false
  }
}

async function loadMoreReceived() {
  if (loadingReceived.value || loadingMoreReceived.value || !receivedHasMore.value) return
  const seq = ++receivedSeq
  loadingMoreReceived.value = true
  moreReceivedError.value = ""
  try {
    const data = await fetchReceivedWorkbenchShares(
      "all",
      PAGE_SIZE,
      receivedItems.value.length,
    )
    if (seq !== receivedSeq) return
    receivedItems.value = appendUniqueById(receivedItems.value, data.items)
    receivedPending.value = data.pending_count
    receivedTotal.value = data.total || receivedItems.value.length
  } catch (error) {
    if (seq !== receivedSeq) return
    moreReceivedError.value = workbenchShareErrorDetail(
      error,
      "加载更多收到的分享失败，请重试",
    )
  } finally {
    if (seq === receivedSeq) loadingMoreReceived.value = false
  }
}

async function loadMoreSent() {
  if (loadingSent.value || loadingMoreSent.value || !sentHasMore.value) return
  const seq = ++sentSeq
  loadingMoreSent.value = true
  moreSentError.value = ""
  try {
    const data = await fetchSentWorkbenchShares(PAGE_SIZE, sentItems.value.length)
    if (seq !== sentSeq) return
    sentItems.value = appendUniqueById(sentItems.value, data.items)
    sentTotal.value = data.total || sentItems.value.length
  } catch (error) {
    if (seq !== sentSeq) return
    moreSentError.value = workbenchShareErrorDetail(
      error,
      "加载更多发出的分享失败，请重试",
    )
  } finally {
    if (seq === sentSeq) loadingMoreSent.value = false
  }
}

function openSave(item: WorkbenchShareReceivedItem) {
  if (item.status !== "PENDING" || props.saveDisabledReason) return
  saveTarget.value = item
  saveError.value = ""
  saveDialogOpen.value = true
}

function closeSaveDialog() {
  if (savingShare.value) return
  saveDialogOpen.value = false
  saveTarget.value = null
  saveError.value = ""
}

async function confirmSave(name: string) {
  if (!saveTarget.value || savingShare.value) return
  savingShare.value = true
  saveError.value = ""
  try {
    const result = await acceptWorkbenchViewShare(saveTarget.value.id, name)
    if (!result.layout || !Array.isArray(result.layout.views)) {
      saveError.value = "服务端未返回完整的工作台布局，请稍后重试"
      return
    }
    saveDialogOpen.value = false
    saveTarget.value = null
    emit("accepted", result)
  } catch (error) {
    saveError.value = workbenchShareErrorDetail(error, "保存视图失败，请稍后重试")
  } finally {
    savingShare.value = false
  }
}

function openSavedView(item: WorkbenchShareReceivedItem) {
  if (!item.saved_view_id) return
  emit("open-view", item.saved_view_id)
}

function handleKeydown(event: KeyboardEvent) {
  if (!props.visible || event.key !== "Escape" || event.isComposing) return
  if (saveDialogOpen.value) return
  event.preventDefault()
  emit("close")
}

watch(
  () => [props.visible, props.initialTab] as const,
  ([visible, initialTab]) => {
    if (visible) {
      activeTab.value = initialTab
      saveDialogOpen.value = false
      saveTarget.value = null
      saveError.value = ""
      void loadReceived()
      void loadSent()
    } else {
      receivedSeq += 1
      sentSeq += 1
      loadingReceived.value = false
      loadingSent.value = false
      loadingMoreReceived.value = false
      loadingMoreSent.value = false
      saveDialogOpen.value = false
      saveTarget.value = null
      savingShare.value = false
    }
  },
  { immediate: true },
)

onMounted(() => window.addEventListener("keydown", handleKeydown))
onBeforeUnmount(() => {
  window.removeEventListener("keydown", handleKeydown)
  receivedSeq += 1
  sentSeq += 1
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible"
      data-testid="workbench-view-share-center-modal"
      class="fixed inset-0 z-[70] flex items-start justify-center overflow-y-auto bg-black/45 p-3 py-4 backdrop-blur-[2px] sm:items-center sm:p-4"
      @click.self="!saveDialogOpen && emit('close')"
    >
      <section
        ref="dialogRef"
        tabindex="-1"
        :inert="saveDialogOpen"
        :aria-hidden="saveDialogOpen ? 'true' : undefined"
        class="my-auto flex h-[min(90vh,760px)] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl outline-none dark:border-gray-800 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-labelledby="workbench-view-share-center-title"
      >
        <header class="flex shrink-0 items-start justify-between gap-3 border-b border-gray-200 px-4 py-3.5 sm:px-5 sm:py-4 dark:border-gray-800">
          <div class="flex min-w-0 items-start gap-2.5">
            <span
              class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary"
              aria-hidden="true"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M22 12h-6l-2 3h-4l-2-3H2" />
                <path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />
              </svg>
            </span>
            <div class="min-w-0">
              <h2
                id="workbench-view-share-center-title"
                class="text-base font-bold text-gray-900 dark:text-gray-100"
              >
                分享中心
              </h2>
              <p class="mt-0.5 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
                <template v-if="receivedPending > 0">
                  有 {{ receivedPending }} 个新视图等待保存；保存后成为你的独立视图。
                </template>
                <template v-else>
                  收到的分享都在这里；保存后成为你的独立视图。
                </template>
              </p>
            </div>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭分享中心"
            @click="emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </header>

        <div
          class="flex shrink-0 items-center gap-1 border-b border-gray-200 px-4 sm:px-5 dark:border-gray-800"
          role="tablist"
          aria-label="分享中心分类"
        >
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'received'"
            class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 pb-2.5 pt-2.5 text-xs font-semibold transition-colors"
            :class="
              activeTab === 'received'
                ? 'border-primary text-gray-900 dark:text-gray-100'
                : 'border-transparent text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200'
            "
            @click="activeTab = 'received'"
          >
            收到的分享
            <span
              class="inline-grid h-[18px] min-w-[18px] place-items-center rounded-full px-1 text-[10px] tabular-nums"
              :class="
                activeTab === 'received'
                  ? 'bg-primary/10 text-primary'
                  : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'
              "
            >
              {{ receivedCount }}
            </span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="activeTab === 'sent'"
            class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 pb-2.5 pt-2.5 text-xs font-semibold transition-colors"
            :class="
              activeTab === 'sent'
                ? 'border-primary text-gray-900 dark:text-gray-100'
                : 'border-transparent text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200'
            "
            @click="activeTab = 'sent'"
          >
            我发出的
            <span
              class="inline-grid h-[18px] min-w-[18px] place-items-center rounded-full px-1 text-[10px] tabular-nums"
              :class="
                activeTab === 'sent'
                  ? 'bg-primary/10 text-primary'
                  : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'
              "
            >
              {{ sentCount }}
            </span>
          </button>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto bg-gray-50/70 p-3 sm:p-5 dark:bg-gray-950/30">
          <template v-if="activeTab === 'received'">
            <div
              v-if="errorReceived && !receivedItems.length"
              class="flex h-full min-h-60 flex-col items-center justify-center gap-2 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-8 text-center dark:border-amber-800/60 dark:bg-amber-950/20"
            >
              <p class="text-xs font-medium text-amber-800 dark:text-amber-200">{{ errorReceived }}</p>
              <button
                type="button"
                data-testid="workbench-share-center-received-retry"
                class="rounded-lg border border-amber-300 bg-white/70 px-2.5 py-1 text-xs font-semibold text-amber-800 hover:bg-white dark:border-amber-700 dark:bg-amber-900/30 dark:text-amber-200"
                @click="loadReceived"
              >
                重试
              </button>
            </div>
            <div
              v-else-if="!receivedLoaded"
              class="space-y-3"
              aria-hidden="true"
            >
              <div v-for="index in 2" :key="index" class="h-40 animate-pulse rounded-xl bg-white dark:bg-gray-900" />
            </div>
            <div
              v-else-if="!receivedItems.length"
              class="flex h-full min-h-60 flex-col items-center justify-center rounded-xl border border-dashed border-gray-300 bg-white px-4 py-8 text-center dark:border-gray-700 dark:bg-gray-900"
            >
              <span class="flex h-11 w-11 items-center justify-center rounded-xl bg-gray-100 text-gray-400 dark:bg-gray-800 dark:text-gray-500" aria-hidden="true">
                <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                  <path d="M22 12h-6l-2 3h-4l-2-3H2" />
                  <path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />
                </svg>
              </span>
              <h3 class="mt-3 text-sm font-semibold text-gray-700 dark:text-gray-200">
                暂时没有收到的分享
              </h3>
              <p class="mt-1 max-w-sm text-xs leading-relaxed text-gray-400 dark:text-gray-500">
                同事把工作台视图分享给你后，会出现在这里；保存后会加入你自己的视图页签。
              </p>
            </div>
            <template v-else>
              <div
                v-if="errorReceived"
                class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-800/60 dark:bg-amber-950/20 dark:text-amber-200"
              >
                <span>{{ errorReceived }}</span>
                <button type="button" class="font-semibold underline" @click="loadReceived">重试</button>
              </div>
              <article
                v-for="item in receivedItems"
                :key="item.id"
                class="rounded-xl border border-gray-200 bg-white p-3.5 shadow-xs sm:p-4 dark:border-gray-700 dark:bg-gray-900"
              >
                <div class="flex items-center gap-2.5">
                  <span
                    class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-xs font-bold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300"
                    aria-hidden="true"
                  >
                    {{ initials(item.source_real_name || item.source_user_name) }}
                  </span>
                  <div class="min-w-0 flex-1">
                    <p class="truncate text-xs font-semibold text-gray-700 dark:text-gray-200">
                      {{ item.source_real_name || item.source_user_name || "同事" }}
                      <span class="ml-1 font-normal text-[11px] text-gray-400 dark:text-gray-500">
                        {{ item.source_department || "" }} · 分享给你
                      </span>
                    </p>
                  </div>
                  <time class="shrink-0 text-[11px] text-gray-400 dark:text-gray-500">
                    {{ formatTime(item.created_at) }}
                  </time>
                </div>

                <div class="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1fr)_220px] sm:items-start">
                  <div class="order-2 min-w-0 sm:order-1">
                    <div class="flex flex-wrap items-center gap-2">
                      <h3 class="text-[15px] font-bold leading-snug text-gray-900 dark:text-gray-100">
                        {{ item.view.name }}
                      </h3>
                      <span
                        class="rounded-full px-2 py-0.5 text-[10px] font-semibold"
                        :class="
                          item.status === 'PENDING'
                            ? 'bg-amber-50 text-amber-700 dark:bg-amber-950/30 dark:text-amber-300'
                            : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/30 dark:text-emerald-300'
                        "
                      >
                        {{ receivedStatusLabel(item.status) }}
                      </span>
                    </div>

                    <p
                      v-if="item.message"
                      class="mt-2 border-l-2 border-blue-200 pl-2.5 text-xs leading-relaxed text-gray-600 dark:border-blue-800 dark:text-gray-300"
                    >
                      {{ item.message }}
                    </p>

                    <div class="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-gray-400 dark:text-gray-500">
                      <span class="inline-flex items-center gap-1">
                        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                          <rect x="3" y="3" width="7" height="7" rx="1" />
                          <rect x="14" y="3" width="7" height="7" rx="1" />
                          <rect x="14" y="14" width="7" height="7" rx="1" />
                          <path d="M6.5 14v7M3 17.5h7" />
                        </svg>
                        {{ item.view.widgets.length }} 个组件
                      </span>
                      <span aria-hidden="true">·</span>
                      <span class="inline-flex items-center gap-1">
                        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
                          <path d="M9 12h6" />
                        </svg>
                        数据按你的权限加载
                      </span>
                    </div>

                    <div class="mt-3 flex flex-wrap items-center gap-2">
                      <button
                        v-if="item.status === 'PENDING'"
                        type="button"
                        class="rounded-lg bg-primary px-3 py-2 text-xs font-semibold text-white transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-45 sm:py-1.5"
                        :disabled="!!saveDisabledReason"
                        :title="saveDisabledReason || '保存为我的独立视图'"
                        @click="openSave(item)"
                      >
                        保存到我的视图
                      </button>
                      <button
                        v-else
                        type="button"
                        class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs font-semibold text-gray-700 transition-colors hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-45 sm:py-1.5 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
                        :disabled="!item.saved_view_id"
                        @click="openSavedView(item)"
                      >
                        打开我的视图
                      </button>
                    </div>
                    <p
                      v-if="item.status === 'PENDING' && saveDisabledReason"
                      class="mt-2 text-[11px] leading-relaxed text-amber-700 dark:text-amber-300"
                    >
                      暂不能保存：{{ saveDisabledReason }}
                    </p>
                  </div>

                  <div class="order-1 sm:order-2">
                    <WorkbenchViewMiniPreview :view="item.view" compact :limit="6" />
                  </div>
                </div>
              </article>
              <div
                v-if="receivedHasMore || loadingMoreReceived || moreReceivedError"
                class="mt-3 flex flex-col items-center gap-2"
              >
                <p v-if="moreReceivedError" class="text-xs text-red-600 dark:text-red-400">
                  {{ moreReceivedError }}
                </p>
                <button
                  v-if="receivedHasMore"
                  type="button"
                  data-testid="workbench-share-center-received-more"
                  class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-semibold text-gray-600 hover:border-primary/40 hover:text-primary disabled:cursor-not-allowed disabled:opacity-45 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
                  :disabled="loadingMoreReceived"
                  @click="loadMoreReceived"
                >
                  {{ loadingMoreReceived ? "加载中…" : moreReceivedError ? "重试加载更多" : "加载更多" }}
                </button>
              </div>
            </template>
          </template>

          <template v-else>
            <div
              v-if="errorSent && !sentItems.length"
              class="flex h-full min-h-60 flex-col items-center justify-center gap-2 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-8 text-center dark:border-amber-800/60 dark:bg-amber-950/20"
            >
              <p class="text-xs font-medium text-amber-800 dark:text-amber-200">{{ errorSent }}</p>
              <button
                type="button"
                data-testid="workbench-share-center-sent-retry"
                class="rounded-lg border border-amber-300 bg-white/70 px-2.5 py-1 text-xs font-semibold text-amber-800 hover:bg-white dark:border-amber-700 dark:bg-amber-900/30 dark:text-amber-200"
                @click="loadSent"
              >
                重试
              </button>
            </div>
            <div v-else-if="!sentLoaded" class="space-y-3" aria-hidden="true">
              <div v-for="index in 2" :key="index" class="h-32 animate-pulse rounded-xl bg-white dark:bg-gray-900" />
            </div>
            <div
              v-else-if="!sentItems.length"
              class="flex h-full min-h-60 flex-col items-center justify-center rounded-xl border border-dashed border-gray-300 bg-white px-4 py-8 text-center dark:border-gray-700 dark:bg-gray-900"
            >
              <span class="flex h-11 w-11 items-center justify-center rounded-xl bg-primary/10 text-primary" aria-hidden="true">
                <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="18" cy="5" r="3" />
                  <circle cx="6" cy="12" r="3" />
                  <circle cx="18" cy="19" r="3" />
                  <path d="m8.59 13.51 6.83 3.98M15.41 6.51l-6.82 3.98" />
                </svg>
              </span>
              <h3 class="mt-3 text-sm font-semibold text-gray-700 dark:text-gray-200">
                你还没有发出过视图分享
              </h3>
              <p class="mt-1 max-w-sm text-xs leading-relaxed text-gray-400 dark:text-gray-500">
                选好要分享的视图后，点「分享视图」选择接收人。
              </p>
              <button
                type="button"
                class="mt-3 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover"
                @click="emit('request-share')"
              >
                去分享视图
              </button>
            </div>
            <template v-else>
              <div
                v-if="errorSent"
                class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-800/60 dark:bg-amber-950/20 dark:text-amber-200"
              >
                <span>{{ errorSent }}</span>
                <button type="button" class="font-semibold underline" @click="loadSent">重试</button>
              </div>
              <article
                v-for="item in sentItems"
                :key="item.id"
                class="rounded-xl border border-gray-200 bg-white p-3.5 shadow-xs sm:p-4 dark:border-gray-700 dark:bg-gray-900"
              >
                <div class="flex flex-wrap items-start justify-between gap-2">
                  <div class="min-w-0">
                    <h3 class="text-sm font-bold leading-snug text-gray-900 dark:text-gray-100">
                      {{ item.view_name }}
                    </h3>
                    <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">
                      {{ formatTime(item.created_at) }} · 发送给 {{ item.targets.length }} 个对象
                    </p>
                  </div>
                  <span
                    class="shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold"
                    :class="sentState(item).className"
                  >
                    {{ sentState(item).label }}
                  </span>
                </div>

                <div class="mt-2.5 flex flex-wrap gap-1.5">
                  <span
                    v-for="target in item.targets"
                    :key="`${item.id}-${target.type}-${target.id}`"
                    class="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] font-semibold"
                    :class="targetChipClass(target.type)"
                    :title="targetLabel(target)"
                  >
                    <WorkbenchShareTargetGlyph :type="target.type" />
                    {{ target.name }}
                  </span>
                </div>

                <p
                  v-if="item.message"
                  class="mt-2.5 rounded-lg bg-gray-50 px-2.5 py-2 text-[11px] leading-relaxed text-gray-500 dark:bg-gray-800/70 dark:text-gray-400"
                >
                  {{ item.message }}
                </p>

                <div class="mt-3 flex flex-wrap items-center gap-x-3.5 gap-y-2 border-t border-gray-100 pt-2.5 dark:border-gray-800">
                  <div class="flex shrink-0 items-baseline gap-1">
                    <b class="text-lg font-bold leading-none text-gray-800 tabular-nums dark:text-gray-100">
                      {{ item.recipient_count }}
                    </b>
                    <span class="text-[11px] text-gray-400 dark:text-gray-500">人送达</span>
                  </div>
                  <div class="min-w-[180px] flex-1">
                    <div class="flex h-1.5 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                      <span
                        class="block h-full bg-emerald-500"
                        :style="{ width: progressWidth(item.saved_count, item.recipient_count) }"
                      />
                      <span
                        class="block h-full bg-amber-400"
                        :style="{ width: progressWidth(item.pending_count, item.recipient_count) }"
                      />
                    </div>
                    <div class="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-gray-400 dark:text-gray-500">
                      <span class="inline-flex items-center gap-1">
                        <i class="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" />
                        已保存 {{ item.saved_count }}
                      </span>
                      <span class="inline-flex items-center gap-1">
                        <i class="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
                        待接受 {{ item.pending_count }}
                      </span>
                    </div>
                  </div>
                </div>
              </article>
              <div
                v-if="sentHasMore || loadingMoreSent || moreSentError"
                class="mt-3 flex flex-col items-center gap-2"
              >
                <p v-if="moreSentError" class="text-xs text-red-600 dark:text-red-400">
                  {{ moreSentError }}
                </p>
                <button
                  v-if="sentHasMore"
                  type="button"
                  data-testid="workbench-share-center-sent-more"
                  class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-semibold text-gray-600 hover:border-primary/40 hover:text-primary disabled:cursor-not-allowed disabled:opacity-45 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
                  :disabled="loadingMoreSent"
                  @click="loadMoreSent"
                >
                  {{ loadingMoreSent ? "加载中…" : moreSentError ? "重试加载更多" : "加载更多" }}
                </button>
              </div>
            </template>
          </template>
        </div>

        <footer class="flex shrink-0 items-center justify-between gap-3 border-t border-gray-200 bg-white px-4 py-3 sm:px-5 dark:border-gray-800 dark:bg-gray-900">
          <p class="hidden items-center gap-1.5 text-[11px] text-gray-400 sm:flex dark:text-gray-500">
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="3" y="3" width="7" height="7" rx="1" />
              <rect x="14" y="3" width="7" height="7" rx="1" />
              <rect x="14" y="14" width="7" height="7" rx="1" />
              <path d="M6.5 14v7M3 17.5h7" />
            </svg>
            保存后归你所有；原分享者的后续修改不会同步到你的副本。
          </p>
          <button
            type="button"
            class="ml-auto rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900"
            @click="emit('close')"
          >
            完成
          </button>
        </footer>
      </section>

      <WorkbenchViewShareSaveDialog
        v-if="saveTarget"
        :visible="saveDialogOpen"
        :share="saveTarget"
        :existing-names="existingViewNames"
        :saving="savingShare"
        :error="saveError"
        @close="closeSaveDialog"
        @confirm="confirmSave"
      />
    </div>
  </Teleport>
</template>
