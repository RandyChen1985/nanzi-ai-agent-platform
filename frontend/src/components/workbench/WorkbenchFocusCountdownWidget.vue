<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-cyan-50 text-cyan-600 dark:bg-cyan-950/50 dark:text-cyan-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="13" r="8" />
          <path d="M12 9v4l2 2" />
          <path d="M5 3 2 6" />
          <path d="m22 6-3-3" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "专注与里程碑" }}
      </h2>
      <span class="text-[11px] text-gray-400">{{ todayLabel }}</span>
    </div>

    <div
      v-if="personal.error && (!personal.errorArea || personal.errorArea === 'focus' || personal.errorArea === 'milestone')"
      class="mx-3.5 mt-2 flex items-center gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
    >
      <span class="min-w-0 flex-1 break-words">{{ personal.error }}</span>
      <button
        type="button"
        class="shrink-0 font-semibold underline disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="personal.pending || personal.loading"
        @click="personal.load()"
      >
        重试
      </button>
    </div>

    <div
      v-if="!personal.loaded"
      class="flex flex-1 flex-col items-center justify-center gap-2 px-4 py-6 text-center text-xs text-gray-400"
    >
      <span>{{ personal.loading ? "加载中…" : "个人数据暂时不可用，请重试" }}</span>
      <button
        v-if="!personal.loading"
        type="button"
        class="rounded-md border border-gray-200 px-2.5 py-1 text-[11px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary disabled:opacity-50 dark:border-gray-700 dark:text-gray-300"
        :disabled="personal.pending"
        @click="personal.load()"
      >
        重新加载
      </button>
    </div>

    <div v-else class="flex flex-1 flex-col justify-between gap-2.5 p-3.5">
      <!-- 番茄专注钟 -->
      <div class="flex items-center justify-between gap-3 rounded-xl bg-slate-900 px-3.5 py-3 text-white dark:bg-slate-800">
        <div>
          <div class="text-[10.5px] text-slate-400">
            {{ finished ? "本轮专注已完成" : running ? "专注计时中" : "专注番茄钟" }}
          </div>
          <div class="mt-0.5 text-2xl font-bold tabular-nums tracking-wider">
            {{ clockDisplay }}
          </div>
        </div>
        <div class="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            class="rounded-lg bg-primary px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="personal.pending || (!personal.loaded && personal.loading)"
            @click="toggleTimer"
          >
            {{ running ? "暂停" : finished ? "再来一轮" : "开始" }}
          </button>
          <button
            type="button"
            class="rounded-lg border border-white/15 bg-white/10 px-2 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/20 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="personal.pending || (!personal.loaded && personal.loading)"
            @click="resetTimer"
          >
            重置
          </button>
        </div>
      </div>

      <!-- 里程碑倒计时列表 -->
      <div
        class="space-y-1.5 overflow-y-auto"
        :class="widget.height_px ? 'min-h-0 flex-1' : 'max-h-36'"
      >
        <div
          v-for="ms in milestones"
          :key="ms.id"
          class="group flex items-center justify-between gap-2 rounded-lg border border-gray-100 bg-gray-50/70 px-2.5 py-1.5 text-xs dark:border-gray-800 dark:bg-gray-800/40"
        >
          <div class="min-w-0 flex-1">
            <span class="break-words font-semibold text-gray-800 dark:text-gray-100">{{ ms.title }}</span>
            <span class="ml-1.5 text-[10.5px] tabular-nums text-gray-400">{{ ms.target_date }}</span>
          </div>
          <span
            class="shrink-0 rounded-full px-2 py-0.5 text-[10.5px] font-semibold tabular-nums"
            :class="countdownTone(ms.target_date)"
          >
            {{ countdownText(ms.target_date) }}
          </span>
          <button
            type="button"
            class="shrink-0 rounded p-0.5 text-gray-400 hover:text-red-500 focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100"
            title="删除里程碑"
            aria-label="删除里程碑"
            :disabled="personal.pending"
            @click="removeMilestone(ms.id)"
          >
            <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>
      </div>

      <form class="flex gap-1.5" @submit.prevent="addMilestone">
        <input
          v-model="newTitle"
          type="text"
          maxlength="48"
          :disabled="reachedLimit || personal.pending || (!personal.loaded && personal.loading)"
          class="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900"
          :placeholder="reachedLimit ? `最多 ${WORKBENCH_MAX_MILESTONES} 个节点` : '添加里程碑…'"
        />
        <input
          v-model="newDate"
          type="date"
          :disabled="reachedLimit || personal.pending || (!personal.loaded && personal.loading)"
          class="w-[118px] rounded-lg border border-gray-200 bg-white px-1.5 py-1 text-[11px] outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900"
        />
        <button
          type="submit"
          class="shrink-0 rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs font-medium text-gray-700 hover:border-primary/40 hover:text-primary disabled:opacity-40 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
          :disabled="reachedLimit || personal.pending || (!personal.loaded && personal.loading) || !newTitle.trim() || !newDate"
        >
          +
        </button>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import { WORKBENCH_MAX_MILESTONES } from "@/constants/workbenchCatalog"
import { useWorkbenchPersonalState } from "@/composables/useWorkbenchPersonalState"
import type { WorkbenchMilestoneItem, WorkbenchWidget } from "@/types/workbench"

const props = defineProps<{ widget: WorkbenchWidget }>()
const personal = useWorkbenchPersonalState(props.widget.id)

const focus = computed(() => personal.focus)
const milestones = computed<WorkbenchMilestoneItem[]>(() => personal.milestones)
const reachedLimit = computed(() => milestones.value.length >= WORKBENCH_MAX_MILESTONES)

function formatLocalDateOffset(days: number): string {
  const d = new Date()
  d.setDate(d.getDate() + days)
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, "0")
  const day = String(d.getDate()).padStart(2, "0")
  return `${y}-${m}-${day}`
}

const newTitle = ref("")
const newDate = ref(formatLocalDateOffset(7))

const nowMs = ref(Date.now())
let nowTimer: ReturnType<typeof setInterval> | null = null

const todayLabel = computed(() => {
  const now = new Date(nowMs.value)
  const weekdays = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
  return `${now.getMonth() + 1}月${now.getDate()}日 ${weekdays[now.getDay()] ?? ""}`
})

const serverNow = computed(() => nowMs.value + personal.serverOffsetMs)
const remainingSeconds = computed(() => {
  const value = focus.value
  if (value.running && value.ends_at !== null) {
    return Math.max(0, Math.ceil((value.ends_at - serverNow.value) / 1000))
  }
  return Math.max(0, value.remaining_seconds)
})
const running = computed(
  () => focus.value.running && focus.value.ends_at !== null && remainingSeconds.value > 0,
)
const finished = computed(
  () => !running.value && (focus.value.finished || remainingSeconds.value <= 0),
)

function rescheduleClockTimer(isRunning: boolean) {
  if (nowTimer !== null) {
    clearInterval(nowTimer)
    nowTimer = null
  }
  // 计时进行中按 1s 刷新倒计时；静止态降频至 60s 仅刷新日期基准，避免空闲空转。
  nowTimer = setInterval(
    () => {
      nowMs.value = Date.now()
    },
    isRunning ? 1000 : 60_000,
  )
}

onMounted(() => {
  rescheduleClockTimer(running.value)
})

watch(running, (isRunning) => {
  nowMs.value = Date.now()
  rescheduleClockTimer(isRunning)
})

onBeforeUnmount(() => {
  if (nowTimer !== null) {
    clearInterval(nowTimer)
    nowTimer = null
  }
})

const clockDisplay = computed(() => {
  const mins = Math.floor(remainingSeconds.value / 60)
  const secs = remainingSeconds.value % 60
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
})

function toggleTimer() {
  if (personal.pending || (!personal.loaded && personal.loading)) return
  if (running.value) {
    void personal.pauseFocus()
  } else {
    void personal.startFocus()
  }
}

function resetTimer() {
  if (personal.pending || (!personal.loaded && personal.loading)) return
  void personal.resetFocus()
}

function diffDays(targetDate: string): number | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(targetDate || "").trim())
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const targetObj = new Date(year, month - 1, day)
  if (
    targetObj.getFullYear() !== year ||
    targetObj.getMonth() !== month - 1 ||
    targetObj.getDate() !== day
  ) {
    return null
  }
  const today = new Date(nowMs.value)
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime()
  return Math.round((targetObj.getTime() - start) / 86400_000)
}

function countdownText(targetDate: string): string {
  const d = diffDays(targetDate)
  if (d === null) return "日期无效"
  if (d === 0) return "就是今天"
  if (d > 0) return `剩 ${d} 天`
  return `已过 ${Math.abs(d)} 天`
}

function countdownTone(targetDate: string): string {
  const d = diffDays(targetDate)
  if (d === null || d < 0) return "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400"
  if (d <= 3) return "bg-amber-50 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300"
  return "bg-primary/10 text-primary"
}

async function addMilestone() {
  if (reachedLimit.value) return
  const title = newTitle.value.trim()
  if (!title || !newDate.value) return
  const ok = await personal.addMilestone(title, newDate.value)
  if (ok) newTitle.value = ""
}

function removeMilestone(id: string) {
  void personal.deleteMilestone(id)
}
</script>
