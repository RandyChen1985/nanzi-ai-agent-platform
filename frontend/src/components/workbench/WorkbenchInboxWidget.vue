<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
          <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "收件箱" }}
      </h2>
      <span
        v-if="unreadCount > 0"
        class="rounded-full bg-primary/10 px-2 py-0.5 text-[10.5px] font-semibold tabular-nums text-primary"
      >
        {{ unreadCount }} 未读
      </span>
      <button
        v-if="unreadCount > 0"
        type="button"
        class="rounded-md px-1.5 py-0.5 text-[11px] font-medium text-gray-500 hover:bg-gray-100 hover:text-primary disabled:opacity-50 dark:hover:bg-gray-800"
        :disabled="markingAll"
        @click="markAllRead"
      >
        {{ markingAll ? "处理中…" : "全标已读" }}
      </button>
    </div>

    <div class="flex flex-1 flex-col justify-between p-3.5">
      <div
        v-if="errorMsg"
        class="mb-2 flex items-center gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ errorMsg }}</span>
        <button type="button" class="shrink-0 font-semibold underline" @click="loadInbox">重试</button>
      </div>

      <div v-if="loading && !items.length" class="space-y-2">
        <div class="h-11 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-11 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div
        v-else-if="items.length"
        class="space-y-2 overflow-y-auto pr-0.5"
        :class="widget.height_px ? 'min-h-0 flex-1' : 'max-h-60'"
      >
        <div
          v-for="msg in items"
          :key="msg.id"
          class="flex items-start gap-2 rounded-lg border px-2.5 py-2 transition-colors"
          :class="
            msg.read_at
              ? 'border-gray-100 bg-white dark:border-gray-800 dark:bg-gray-900/30'
              : 'border-primary/20 bg-primary/[0.03] dark:border-primary/30 dark:bg-primary/10'
          "
        >
          <span
            class="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full"
            :class="msg.read_at ? 'bg-gray-300 dark:bg-gray-600' : 'bg-primary'"
          />
          <div class="min-w-0 flex-1">
            <div class="truncate text-xs text-gray-900 dark:text-gray-100" :class="msg.read_at ? 'font-medium' : 'font-semibold'">
              {{ msg.title }}
            </div>
            <p v-if="msg.content" class="mt-0.5 line-clamp-1 text-[11px] text-gray-500 dark:text-gray-400">
              {{ msg.content }}
            </p>
            <span class="text-[10.5px] text-gray-400">
              {{ msg.created_at ? formatWorkbenchRelativeTime(msg.created_at) : "" }}
            </span>
          </div>
          <button
            v-if="!msg.read_at"
            type="button"
            class="shrink-0 rounded border border-gray-200 bg-white px-1.5 py-0.5 text-[10.5px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            :disabled="markingIds.has(msg.id) || markingAll"
            @click="markOneRead(msg)"
          >
            已读
          </button>
        </div>
      </div>

      <div v-else class="flex flex-1 items-center justify-center py-6 text-xs text-gray-400">
        {{ unreadOnly ? "暂无未读消息" : "收件箱为空" }}
      </div>

      <div class="mt-3 flex items-center justify-between gap-2 border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800">
        <div class="flex items-center gap-2.5">
          <button type="button" class="hover:text-primary" @click="loadInbox">刷新消息</button>
          <button
            v-if="widget.hide_header && unreadCount > 0"
            type="button"
            class="hover:text-primary disabled:opacity-50"
            :disabled="markingAll"
            @click="markAllRead"
          >
            {{ markingAll ? "处理中…" : `全标已读（${unreadCount}）` }}
          </button>
        </div>
        <button type="button" class="font-medium text-primary hover:underline" @click="openInbox">
          打开完整收件箱 →
        </button>
      </div>
    </div>
  </section>
</template>

<script lang="ts">
let workbenchInboxInstanceSeq = 0
</script>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { openPortalInboxPanel } from "@/constants/personalResources"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface InboxMessage {
  id: number
  title: string
  content?: string
  read_at?: string | null
  created_at?: string | null
}

const PORTAL_INBOX_CHANGED_EVENT = "nanzi:portal-inbox-changed"
const instanceId = `workbench_inbox_${++workbenchInboxInstanceSeq}`

const props = defineProps<{ widget: WorkbenchWidget }>()

const items = ref<InboxMessage[]>([])
const totalUnreadCount = ref<number | null>(null)
const loading = ref(false)
const errorMsg = ref("")
const markingAll = ref(false)
const markingIds = ref<Set<number>>(new Set())
let loadSeq = 0
let unmounted = false

const limit = computed(() => Math.max(3, Math.min(12, props.widget.config?.limit || 6)))
const unreadOnly = computed(() => Boolean(props.widget.config?.unread_only))
const unreadCount = computed(() =>
  totalUnreadCount.value !== null
    ? totalUnreadCount.value
    : items.value.filter((m) => !m.read_at).length,
)

function notifyInboxChanged() {
  if (typeof window === "undefined") return
  window.dispatchEvent(
    new CustomEvent(PORTAL_INBOX_CHANGED_EVENT, {
      detail: { source: "workbench_inbox", instanceId },
    }),
  )
}

async function loadInbox() {
  const seq = ++loadSeq
  loading.value = true
  errorMsg.value = ""
  try {
    const [res, unreadRes] = await Promise.all([
      axios.get("/api/portal/inbox", {
        params: { limit: limit.value, unread_only: unreadOnly.value },
      }),
      axios.get("/api/portal/inbox/unread-count").catch(() => null),
    ])
    if (seq !== loadSeq) return
    const list = res.data?.data || []
    items.value = Array.isArray(list) ? list : []
    const rawTotal = unreadRes?.data?.data?.count
    if (rawTotal !== undefined && rawTotal !== null) {
      const parsed = Number(rawTotal)
      totalUnreadCount.value = Number.isFinite(parsed)
        ? Math.max(0, parsed)
        : items.value.filter((m) => !m.read_at).length
    } else {
      totalUnreadCount.value = items.value.filter((m) => !m.read_at).length
    }
  } catch (err: any) {
    if (seq !== loadSeq) return
    // 保留已有 items，仅展示错误提示，避免瞬时网络错误把已展示列表清空。
    const detail = err?.response?.data?.detail
    errorMsg.value =
      typeof detail === "string" && detail.trim() ? detail : "消息加载失败，请稍后重试"
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function markOneRead(msg: InboxMessage) {
  if (markingAll.value || markingIds.value.has(msg.id)) return
  const next = new Set(markingIds.value)
  next.add(msg.id)
  markingIds.value = next
  errorMsg.value = ""
  try {
    await axios.post(`/api/portal/inbox/${msg.id}/read`)
    if (unmounted) return
    loadSeq += 1
    loading.value = false
    const now = new Date().toISOString()
    if (unreadOnly.value) {
      items.value = items.value.filter((item) => item.id !== msg.id)
    } else {
      items.value = items.value.map((item) =>
        item.id === msg.id ? { ...item, read_at: item.read_at || now } : item,
      )
    }
    if (totalUnreadCount.value !== null) {
      totalUnreadCount.value = Math.max(0, totalUnreadCount.value - 1)
    }
    notifyInboxChanged()
    if (unreadOnly.value && items.value.length === 0 && unreadCount.value > 0) {
      void loadInbox()
    }
  } catch (err: any) {
    if (unmounted) return
    const detail = err?.response?.data?.detail
    errorMsg.value =
      typeof detail === "string" && detail.trim() ? detail : "标记已读失败，请稍后重试"
  } finally {
    if (!unmounted) {
      const after = new Set(markingIds.value)
      after.delete(msg.id)
      markingIds.value = after
    }
  }
}

async function markAllRead() {
  if (markingAll.value) return
  markingAll.value = true
  errorMsg.value = ""
  try {
    await axios.post("/api/portal/inbox/read-all")
    if (unmounted) return
    loadSeq += 1
    loading.value = false
    if (unreadOnly.value) {
      items.value = []
    } else {
      const now = new Date().toISOString()
      items.value = items.value.map((m) => ({ ...m, read_at: m.read_at || now }))
    }
    totalUnreadCount.value = 0
    notifyInboxChanged()
  } catch (err: any) {
    if (unmounted) return
    const detail = err?.response?.data?.detail
    errorMsg.value =
      typeof detail === "string" && detail.trim() ? detail : "全部标记已读失败，请稍后重试"
  } finally {
    if (!unmounted) markingAll.value = false
  }
}

function openInbox() {
  openPortalInboxPanel()
}

function handleExternalInboxChanged(event: Event) {
  const detail = (event as CustomEvent<{ source?: string; instanceId?: string }>).detail
  if (detail?.instanceId === instanceId) return
  void loadInbox()
}

watch([limit, unreadOnly], () => {
  void loadInbox()
})

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadInbox()
  })
}

onMounted(() => {
  if (typeof window !== "undefined") {
    window.addEventListener(PORTAL_INBOX_CHANGED_EVENT, handleExternalInboxChanged)
  }
  void loadInbox()
})

onBeforeUnmount(() => {
  unmounted = true
  loadSeq += 1
  if (typeof window !== "undefined") {
    window.removeEventListener(PORTAL_INBOX_CHANGED_EVENT, handleExternalInboxChanged)
  }
})
</script>
