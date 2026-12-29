<template>
  <section class="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "工作空间 & 我的分享" }}
      </h2>
      <div class="inline-flex rounded-lg bg-gray-100 p-0.5 text-[11px] dark:bg-gray-800">
        <button
          v-for="tab in contentTabOptions"
          :key="tab.value"
          type="button"
          class="rounded-md px-2 py-0.5 font-medium transition-colors"
          :class="activeTab === tab.value ? 'bg-white text-gray-900 shadow-2xs dark:bg-gray-900 dark:text-gray-100' : 'text-gray-500'"
          :aria-pressed="activeTab === tab.value"
          @click="activeTab = tab.value"
        >
          {{ tab.label }}
        </button>
      </div>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新"
        @click="loadAll"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </div>

    <!-- 页签是内容导航，不属于可隐藏的标题头；隐藏头部时保留，否则另一半内容不可达。 -->
    <div
      v-if="widget.hide_header"
      class="flex shrink-0 items-center justify-between gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800"
      data-testid="workspace-content-tabs-fallback"
    >
      <div class="inline-flex rounded-lg bg-gray-100 p-0.5 text-[11px] dark:bg-gray-800" aria-label="切换工作空间展示内容">
        <button
          v-for="tab in contentTabOptions"
          :key="tab.value"
          type="button"
          class="rounded-md px-2 py-0.5 font-medium transition-colors"
          :class="activeTab === tab.value ? 'bg-white text-gray-900 shadow-2xs dark:bg-gray-900 dark:text-gray-100' : 'text-gray-500'"
          :aria-pressed="activeTab === tab.value"
          @click="activeTab = tab.value"
        >
          {{ tab.label }}
        </button>
      </div>
      <button
        type="button"
        class="shrink-0 text-[11px] text-gray-400 hover:text-primary disabled:opacity-50"
        :disabled="loading"
        @click="loadAll"
      >
        {{ loading ? "刷新中…" : "刷新" }}
      </button>
    </div>

    <div class="flex min-h-0 flex-1 flex-col justify-between p-3.5">
      <div
        v-if="currentError"
        class="mb-2 flex shrink-0 items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ currentError }}</span>
        <button
          type="button"
          class="shrink-0 font-semibold underline disabled:opacity-50"
          :disabled="loading"
          @click="loadAll"
        >
          重试
        </button>
      </div>

      <div v-if="loading && !shares.length && !files.length" class="min-h-0 flex-1 space-y-2 overflow-y-auto">
        <div class="h-11 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-11 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <!-- 我的分享列表 -->
      <div v-else-if="activeTab === 'shares'" class="min-h-0 flex-1 space-y-2 overflow-y-auto pr-0.5">
        <div
          v-for="item in visibleShares"
          :key="item.share_id"
          class="flex items-center gap-2.5 rounded-lg border border-gray-100 bg-gray-50/70 px-2.5 py-2 dark:border-gray-800 dark:bg-gray-800/40"
        >
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-1.5">
              <span class="truncate text-xs font-semibold text-gray-900 dark:text-gray-100">{{ item.file_name }}</span>
              <span class="shrink-0 rounded-full bg-violet-50 px-1.5 py-0.5 text-[10px] font-medium text-violet-700 dark:bg-violet-950/50 dark:text-violet-300">
                {{ item.share_kind === "directory" ? "目录" : item.content_mode === "live" ? "实时" : "快照" }}
              </span>
            </div>
            <p class="mt-0.5 truncate text-[10.5px] text-gray-400">
              访问 {{ item.view_count ?? 0 }} 次
              <template v-if="item.created_at"> · {{ formatWorkbenchRelativeTime(item.created_at) }}</template>
            </p>
          </div>
          <div class="flex shrink-0 items-center gap-1">
            <button
              type="button"
              class="rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
              @click="copyShareUrl(item)"
            >
              {{ copiedId === item.share_id ? "已复制" : "复制" }}
            </button>
            <button
              type="button"
              class="rounded-md bg-primary px-2 py-1 text-[11px] font-semibold text-white hover:bg-primary-hover"
              title="一键添加到当前工作台视图作为嵌入网页卡片"
              @click="$emit('pin-share', item)"
            >
              钉到工作台
            </button>
          </div>
        </div>

        <p v-if="!visibleShares.length" class="py-6 text-center text-xs text-gray-400">
          暂无生效中的文件分享，可在「工作空间」分享 HTML 报告或目录
        </p>
      </div>

      <!-- 工作区最近文件 -->
      <div v-else class="min-h-0 flex-1 space-y-2 overflow-y-auto pr-0.5">
        <div
          v-for="file in visibleFiles"
          :key="file.path || file.name"
          class="flex items-center gap-2.5 rounded-lg border border-gray-100 bg-gray-50/70 px-2.5 py-2 dark:border-gray-800 dark:bg-gray-800/40"
        >
          <span class="text-xs text-gray-400">{{ file.is_dir ? "目录" : "文件" }}</span>
          <div class="min-w-0 flex-1">
            <div class="truncate text-xs font-semibold text-gray-900 dark:text-gray-100">{{ file.name }}</div>
            <p class="truncate text-[10.5px] text-gray-400">
              {{ file.is_dir ? "文件夹" : formatSize(file.size) }}
              <template v-if="file.mtime"> · {{ formatMtime(file.mtime) }}</template>
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            @click="openWorkspaceFile(file)"
          >
            前往查看
          </button>
        </div>

        <p v-if="!visibleFiles.length" class="py-6 text-center text-xs text-gray-400">
          个人工作空间根目录暂无文件
        </p>
      </div>

      <div class="mt-3 flex shrink-0 items-center justify-between border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800">
        <span>支持将 HTML 分享直接钉成实时看板</span>
        <button
          type="button"
          class="font-medium text-primary hover:underline"
          @click="$emit('navigate', '/dashboard/workspace', false)"
        >
          打开工作空间 →
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { listFileShares, type FileShareItem } from "@/api/fileShare"
import { useToast } from "@/composables/useToast"
import { copyToClipboard } from "@/utils/clipboard"
import { isTeamRootEntry } from "@/utils/workspaceTeamRoot"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface WorkspaceEntry {
  name: string
  path?: string
  is_dir?: boolean
  size?: number
  mtime?: number
  ref?: string | null
}

const props = defineProps<{ widget: WorkbenchWidget }>()
const emit = defineEmits<{
  (e: "pin-share", share: FileShareItem): void
  (e: "navigate", url: string, newTab: boolean): void
}>()

const { showToast } = useToast()

const activeTab = ref<"shares" | "files">(props.widget.config?.tab || "shares")
const contentTabOptions: { value: "shares" | "files"; label: string }[] = [
  { value: "shares", label: "我的分享" },
  { value: "files", label: "工作区文件" },
]
const loading = ref(false)
const shares = ref<FileShareItem[]>([])
const files = ref<WorkspaceEntry[]>([])
const sharesError = ref("")
const filesError = ref("")
const copiedId = ref("")
let copyTimer: ReturnType<typeof setTimeout> | null = null
let loadSeq = 0

const currentError = computed(() =>
  activeTab.value === "shares" ? sharesError.value : filesError.value,
)

function formatMtime(mtime?: number): string {
  if (!mtime || !Number.isFinite(mtime)) return ""
  const ms = mtime > 1e12 ? mtime : mtime * 1000
  return formatWorkbenchRelativeTime(new Date(ms).toISOString())
}

const limit = computed(() => Math.max(3, Math.min(12, props.widget.config?.limit || 5)))
const visibleShares = computed(() =>
  shares.value.filter((s) => s.status === "active").slice(0, limit.value),
)
const visibleFiles = computed(() => files.value.slice(0, limit.value))

watch(
  () => props.widget.config?.tab,
  (val) => {
    if (val === "shares" || val === "files") activeTab.value = val
  },
)

function formatSize(size?: number): string {
  if (!size || size <= 0) return "0 B"
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

function openWorkspaceFile(file: WorkspaceEntry) {
  const refToken = typeof file.ref === "string" ? file.ref.trim() : ""
  if (!refToken) {
    emit("navigate", "/dashboard/workspace", false)
    return
  }
  const url = file.is_dir
    ? `/dashboard/workspace?ref=${encodeURIComponent(refToken)}`
    : `/dashboard/workspace?ref=mine&open_file=${encodeURIComponent(refToken)}`
  emit("navigate", url, false)
}

async function copyShareUrl(item: FileShareItem) {
  const url = item.url || `${window.location.origin}/s/${item.share_id}`
  const ok = await copyToClipboard(url)
  if (!ok) {
    showToast("复制失败，请手动复制分享链接", "error")
    return
  }
  copiedId.value = item.share_id
  if (copyTimer !== null) clearTimeout(copyTimer)
  copyTimer = setTimeout(() => {
    if (copiedId.value === item.share_id) copiedId.value = ""
    copyTimer = null
  }, 1800)
}

async function loadAll() {
  const seq = ++loadSeq
  loading.value = true
  sharesError.value = ""
  filesError.value = ""
  try {
    const [shareRes, fileRes] = await Promise.allSettled([
      listFileShares({ include_revoked: false }),
      axios.get("/api/v1/chat/fs/list", { params: { ref: "mine", prefer: "user_root" } }),
    ])
    if (seq !== loadSeq) return
    if (shareRes.status === "fulfilled") {
      shares.value = shareRes.value.items || []
    } else {
      sharesError.value = "暂时无法获取文件分享列表"
    }
    if (fileRes.status === "fulfilled") {
      const items = fileRes.value.data?.data?.items || []
      files.value = Array.isArray(items)
        ? [...items]
            .filter((item: any) => item && !isTeamRootEntry(item) && !String(item.name || "").startsWith("."))
            .sort((a: any, b: any) => Number(b.mtime || 0) - Number(a.mtime || 0))
        : []
    } else {
      filesError.value = "暂时无法获取工作空间文件列表"
    }
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadAll()
  })
}

onMounted(() => {
  void loadAll()
})

onBeforeUnmount(() => {
  loadSeq += 1
  if (copyTimer !== null) {
    clearTimeout(copyTimer)
    copyTimer = null
  }
})
</script>
