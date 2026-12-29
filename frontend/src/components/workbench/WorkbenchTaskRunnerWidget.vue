<template>
  <section class="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="9" />
          <polyline points="12 7 12 12 15 15" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "我的定时任务" }}
      </h2>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新任务列表"
        @click="loadTasks"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </div>

    <div class="flex min-h-0 flex-1 flex-col justify-between p-3.5">
      <div v-if="notice" class="mb-2 shrink-0 rounded-lg bg-emerald-50 px-2.5 py-1.5 text-xs text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300">
        {{ notice }}
      </div>
      <div
        v-if="errorMsg"
        class="mb-2 flex shrink-0 items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ errorMsg }}</span>
        <button
          type="button"
          class="shrink-0 font-semibold underline disabled:opacity-50"
          :disabled="loading"
          @click="loadTasks"
        >
          重试
        </button>
      </div>

      <div v-if="loading && !tasks.length" class="min-h-0 flex-1 space-y-2 overflow-y-auto">
        <div class="h-11 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-11 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div v-else-if="visibleTasks.length" class="min-h-0 flex-1 space-y-2 overflow-y-auto pr-0.5">
        <div
          v-for="task in visibleTasks"
          :key="task.id"
          class="flex items-center gap-2.5 rounded-lg border border-gray-100 bg-gray-50/70 px-2.5 py-2 dark:border-gray-800 dark:bg-gray-800/40"
        >
          <span
            class="h-2 w-2 shrink-0 rounded-full"
            :class="taskStatusDot(task)"
          />
          <div class="min-w-0 flex-1">
            <div class="truncate text-xs font-semibold text-gray-900 dark:text-gray-100">
              {{ task.name }}
            </div>
            <p class="truncate text-[10.5px] text-gray-400">
              {{ taskStatusSubtitle(task) }}
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-md bg-primary px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-primary-hover disabled:opacity-50"
            :disabled="runningIds.has(task.id)"
            @click="triggerRun(task)"
          >
            {{ runningIds.has(task.id) ? "触发中…" : "立即执行" }}
          </button>
        </div>
      </div>

      <div v-else class="flex min-h-0 flex-1 items-center justify-center py-6 text-xs text-gray-400">
        暂无定时任务，可前往「定时任务」创建自动化计划
      </div>

      <div class="mt-3 flex shrink-0 items-center justify-between gap-2 border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800">
        <div class="flex items-center gap-2.5">
          <span>共 {{ tasks.length }} 个任务</span>
          <button
            v-if="widget.hide_header"
            type="button"
            class="hover:text-primary disabled:opacity-50"
            :disabled="loading"
            @click="loadTasks"
          >
            {{ loading ? "刷新中…" : "刷新" }}
          </button>
        </div>
        <button
          type="button"
          class="shrink-0 font-medium text-primary hover:underline"
          @click="$emit('navigate', '/dashboard/my-tasks', false)"
        >
          管理全部任务 →
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { useUser } from "@/composables/useUser"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface TaskItem {
  id: number
  user_id?: number | string | null
  name: string
  cron_expr: string
  status: number | string
  next_run_at?: string | null
  consecutive_failures?: number
  last_error?: string | null
}

function isTaskEnabled(task: TaskItem): boolean {
  return task.status === 1 || task.status === "active"
}

function taskStatusDot(task: TaskItem): string {
  if (!isTaskEnabled(task)) return "bg-gray-300 dark:bg-gray-600"
  if ((task.consecutive_failures || 0) > 0 || task.last_error) return "bg-red-500"
  return "bg-emerald-500"
}

function taskStatusSubtitle(task: TaskItem): string {
  if (!isTaskEnabled(task)) return task.status === 2 ? "已完成" : "已暂停"
  if (task.last_error) return `最近失败：${task.last_error}`
  return task.next_run_at ? `下次：${formatWorkbenchRelativeTime(task.next_run_at)}` : task.cron_expr
}

const props = defineProps<{ widget: WorkbenchWidget }>()
defineEmits<{
  (e: "navigate", url: string, newTab: boolean): void
}>()

const { userInfo } = useUser()
const currentUserId = computed(() => {
  const raw = userInfo.value?.user_id ?? userInfo.value?.id
  return raw !== undefined && raw !== null && String(raw).trim() !== "" ? String(raw) : ""
})

const tasks = ref<TaskItem[]>([])
const loading = ref(false)
const runningIds = ref<Set<number>>(new Set())
const notice = ref("")
const errorMsg = ref("")
let loadSeq = 0

const limit = computed(() => Math.max(3, Math.min(12, props.widget.config?.limit || 5)))
const visibleTasks = computed(() => tasks.value.slice(0, limit.value))

async function loadTasks() {
  const seq = ++loadSeq
  loading.value = true
  errorMsg.value = ""
  try {
    const res = await axios.get("/api/v1/tasks/", { params: { mine_only: true } })
    if (seq !== loadSeq) return
    const raw = res.data?.data || []
    const list: TaskItem[] = Array.isArray(raw) ? raw : []
    const uid = currentUserId.value
    tasks.value = uid
      ? list.filter((task) => task.user_id == null || String(task.user_id) === uid)
      : list
  } catch {
    if (seq !== loadSeq) return
    errorMsg.value = "暂时无法获取定时任务列表"
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function triggerRun(task: TaskItem) {
  if (runningIds.value.has(task.id)) return
  const next = new Set(runningIds.value)
  next.add(task.id)
  runningIds.value = next
  notice.value = ""
  errorMsg.value = ""
  try {
    await axios.post(`/api/v1/tasks/${task.id}/run`)
    notice.value = `已触发「${task.name}」立即执行`
  } catch (err: any) {
    errorMsg.value = err?.response?.data?.detail || `触发「${task.name}」失败`
  } finally {
    const after = new Set(runningIds.value)
    after.delete(task.id)
    runningIds.value = after
  }
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadTasks()
  })
}

onMounted(() => {
  void loadTasks()
})

onBeforeUnmount(() => {
  loadSeq += 1
})
</script>
