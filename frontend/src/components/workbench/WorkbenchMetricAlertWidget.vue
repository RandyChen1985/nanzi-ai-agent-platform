<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-red-50 text-red-600 dark:bg-red-950/50 dark:text-red-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
          <line x1="12" y1="9" x2="12" y2="13" />
          <line x1="12" y1="17" x2="12.01" y2="17" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "指标异动监控" }}
      </h2>
      <span
        v-if="alertCount > 0"
        class="rounded-full bg-red-50 px-2 py-0.5 text-[10.5px] font-semibold text-red-600 dark:bg-red-950/50 dark:text-red-400"
      >
        {{ alertCount }} 项异常
      </span>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新监控"
        @click="loadSubs"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </div>

    <div class="flex flex-1 flex-col justify-between p-3.5">
      <div v-if="notice" class="mb-2 rounded-lg bg-emerald-50 px-2.5 py-1.5 text-xs text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300">
        {{ notice }}
      </div>
      <div
        v-if="errorMsg"
        class="mb-2 flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ errorMsg }}</span>
        <button
          type="button"
          class="shrink-0 font-semibold underline disabled:opacity-50"
          :disabled="loading"
          @click="loadSubs"
        >
          重试
        </button>
      </div>

      <div v-if="loading && !subs.length" class="space-y-2">
        <div class="h-12 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-12 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div v-else-if="visibleSubs.length" class="space-y-2">
        <div
          v-for="sub in visibleSubs"
          :key="sub.subscription_id"
          class="flex items-center gap-2 rounded-lg border-l-4 px-2.5 py-2"
          :class="rowTone(sub)"
        >
          <div class="min-w-0 flex-1">
            <div class="truncate text-xs font-semibold text-gray-900 dark:text-gray-100">
              {{ sub.name }}
            </div>
            <p class="truncate text-[10.5px] text-gray-500 dark:text-gray-400">
              {{ subSubtitle(sub) }}
            </p>
          </div>
          <div class="flex shrink-0 items-center gap-1">
            <button
              type="button"
              class="rounded-md border border-gray-200 bg-white px-2 py-0.5 text-[11px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
              :disabled="runningSubIds.has(sub.subscription_id)"
              @click="runSub(sub)"
            >
              {{ runningSubIds.has(sub.subscription_id) ? "巡检中…" : "巡检" }}
            </button>
            <button
              v-if="hasAlert(sub)"
              type="button"
              class="rounded-md bg-primary px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-primary-hover"
              @click="askAlertReason(sub)"
            >
              归因
            </button>
          </div>
        </div>
      </div>

      <div v-else class="flex flex-1 flex-col items-center justify-center py-6 text-center text-xs text-gray-400">
        <p>暂无报表指标订阅监控</p>
        <p class="mt-1 text-[11px]">可在数据门户固化报表或 ChatBI 对话中创建指标监控</p>
      </div>

      <div
        v-if="remainingCount > 0"
        class="mt-2.5 flex items-center justify-between gap-2 border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800 dark:text-gray-500"
      >
        <span>还有 {{ remainingCount }} 项监控未展示</span>
        <button
          type="button"
          class="shrink-0 font-medium text-primary hover:underline"
          @click="goToMyTasks"
        >
          前往任务中心 →
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import { useRouter } from "vue-router"
import axios from "@/utils/axios"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface ReportSubscriptionItem {
  subscription_id: number
  name: string
  status: number | string
  consecutive_failures?: number
  last_error?: string | null
}

function isSubActive(sub: ReportSubscriptionItem): boolean {
  return sub.status === 1 || sub.status === "active"
}

function hasAlert(sub: ReportSubscriptionItem): boolean {
  return Boolean(sub.last_error) || Number(sub.consecutive_failures || 0) > 0
}

function subSortPriority(sub: ReportSubscriptionItem): number {
  if (hasAlert(sub)) return 0
  if (isSubActive(sub)) return 1
  return 2
}

function subSubtitle(sub: ReportSubscriptionItem): string {
  if (sub.last_error) return `最近失败：${sub.last_error}`
  if (Number(sub.consecutive_failures || 0) > 0) return `连续失败 ${sub.consecutive_failures} 次`
  return isSubActive(sub) ? "监控运行正常" : "已暂停监控"
}

const props = defineProps<{ widget: WorkbenchWidget }>()
const emit = defineEmits<{
  (e: "ask", prompt: string): void
}>()

const router = useRouter()
const subs = ref<ReportSubscriptionItem[]>([])
const loading = ref(false)
const runningSubIds = ref<Set<number>>(new Set())
const notice = ref("")
const errorMsg = ref("")
let loadSeq = 0
let unmounted = false
let noticeTimer: ReturnType<typeof setTimeout> | null = null

const limit = computed(() => Math.max(3, Math.min(12, props.widget.config?.limit || 5)))
const sortedSubs = computed(() =>
  [...subs.value].sort((a, b) => subSortPriority(a) - subSortPriority(b)),
)
const visibleSubs = computed(() => sortedSubs.value.slice(0, limit.value))
const remainingCount = computed(() => Math.max(0, subs.value.length - visibleSubs.value.length))
const alertCount = computed(() => subs.value.filter(hasAlert).length)

function clearNoticeTimer() {
  if (noticeTimer !== null) {
    clearTimeout(noticeTimer)
    noticeTimer = null
  }
}

function showTransientNotice(text: string) {
  clearNoticeTimer()
  notice.value = text
  if (!text) return
  noticeTimer = setTimeout(() => {
    noticeTimer = null
    if (!unmounted) notice.value = ""
  }, 4000)
}

function rowTone(sub: ReportSubscriptionItem): string {
  if (hasAlert(sub)) {
    return "border-l-red-500 bg-red-50/70 dark:bg-red-950/30"
  }
  if (isSubActive(sub)) {
    return "border-l-emerald-500 bg-emerald-50/50 dark:bg-emerald-950/20"
  }
  return "border-l-gray-300 bg-gray-50 dark:border-l-gray-600 dark:bg-gray-800/40"
}

function askAlertReason(sub: ReportSubscriptionItem) {
  const reason = sub.last_error
    ? sub.last_error
    : `连续失败 ${sub.consecutive_failures || 1} 次`
  emit("ask", `固化报表监控「${sub.name}」出现异常：${reason}，请帮我分析可能原因并给出排查建议`)
}

function goToMyTasks() {
  if (router) {
    void router.push("/dashboard/my-tasks").catch(() => undefined)
  } else if (typeof window !== "undefined") {
    window.location.assign("/dashboard/my-tasks")
  }
}

async function loadSubs() {
  const seq = ++loadSeq
  loading.value = true
  clearNoticeTimer()
  notice.value = ""
  errorMsg.value = ""
  try {
    const res = await axios.get("/api/v1/tasks/report-subscriptions")
    if (seq !== loadSeq) return
    const raw = res.data?.data || []
    subs.value = Array.isArray(raw) ? raw : []
  } catch (err: any) {
    if (seq !== loadSeq) return
    const detail = err?.response?.data?.detail
    errorMsg.value =
      typeof detail === "string" && detail.trim() ? detail : "暂时无法获取指标订阅监控"
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function runSub(sub: ReportSubscriptionItem) {
  if (runningSubIds.value.has(sub.subscription_id)) return
  const next = new Set(runningSubIds.value)
  next.add(sub.subscription_id)
  runningSubIds.value = next
  clearNoticeTimer()
  notice.value = ""
  errorMsg.value = ""
  try {
    await axios.post(`/api/v1/tasks/report-subscriptions/${sub.subscription_id}/run`)
    if (!unmounted) {
      showTransientNotice(`已触发「${sub.name}」立即巡检`)
    }
  } catch (err: any) {
    if (!unmounted) {
      const detail = err?.response?.data?.detail
      errorMsg.value =
        typeof detail === "string" && detail.trim() ? detail : `触发「${sub.name}」巡检失败`
    }
  } finally {
    if (!unmounted) {
      const after = new Set(runningSubIds.value)
      after.delete(sub.subscription_id)
      runningSubIds.value = after
    }
  }
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadSubs()
  })
}

onMounted(() => {
  void loadSubs()
})

onBeforeUnmount(() => {
  unmounted = true
  loadSeq += 1
  clearNoticeTimer()
})
</script>
