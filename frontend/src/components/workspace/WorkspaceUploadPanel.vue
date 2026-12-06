<!--
  工作空间上传进度面板（公共组件）。

  为什么抽出来：主页面原先把进度贴在「整页最底部、文件列表以下」的文档流里——列表一长
  或用户停在中间就完全看不到；而且只有「3 / 24」计数与百分比文字，引擎早就算好的
  `speedBps` / `remainingSeconds` 一个都没用上。聊天抽屉那边另有一套（有进度条、有速度、
  有 3 秒自动淡出），两套实现长期并存。

  形态只保留一种：**右下角浮层**（收起态是一枚胶囊）。

  曾经还做过「落点目录 == 当前目录就吸在列表上方」的内联宿主，A+C 两套并存；实际用下来
  两套切换反而让人找不到进度——从列表上方跳到右下角、再跳回来，位置不稳定比位置不理想更糟。
  固定右下角还顺带解决了两件事：不占列表高度（长列表时不挤内容）、切目录/搜索/翻页都不丢。

  刻意不在这里做请求与定时器：队列引擎（`utils/workspaceUploadQueue`）已经负责并发、速率、
  取消重试与 400ms 刷新节奏，本组件只是把快照画出来 + 把用户动作 emit 回去。

  两条收尾规则与抽屉保持同一口径：
  - 全部成功：停留 `DONE_LINGER_MS` 让用户看到「已完成」，再 `emit('dismiss')` 让父组件清空；
  - 有失败 / 有取消：**永不自动消失**，失败要留给用户重试，取消要让用户看到「可能已保存」。
-->
<template>
  <div :class="hostClass">
    <!-- 折叠态：一枚深色胶囊，只留「进行到哪 + 有没有失败」，不抢注意力 -->
    <button
      v-if="collapsed"
      type="button"
      class="flex w-full items-center gap-2 rounded-full bg-gray-900 px-3 py-1.5 text-left text-white shadow-lg shadow-black/20 transition-colors hover:bg-gray-800 dark:bg-gray-800 dark:hover:bg-gray-700"
      :title="collapsedHint"
      @click="collapsed = false"
    >
      <span class="relative h-4 w-4 shrink-0">
        <svg class="h-4 w-4 -rotate-90" viewBox="0 0 22 22" aria-hidden="true">
          <circle cx="11" cy="11" r="8.6" fill="none" stroke-width="3.6" class="stroke-white/25" />
          <circle cx="11" cy="11" r="8.6" fill="none" stroke-width="3.6" stroke-linecap="round"
                  :class="finishedAll ? 'stroke-emerald-400' : 'stroke-primary'"
                  :stroke-dasharray="RING_CIRCUMFERENCE" :stroke-dashoffset="ringOffset" />
        </svg>
      </span>
      <span class="min-w-0 flex-1 text-[11.5px] font-semibold tabular-nums">{{ headline }}</span>
      <span class="shrink-0 text-[10px] opacity-70">展开</span>
    </button>

    <!-- 展开态 -->
    <div
      v-else
      class="overflow-hidden rounded-xl border border-gray-200 bg-white/95 shadow-xl shadow-black/15 ring-1 ring-black/5 backdrop-blur dark:border-gray-700 dark:bg-gray-900/95"
      role="region"
      aria-label="上传进度"
    >
      <div class="flex items-center justify-between gap-2 border-b border-gray-100 px-3 py-1.5 dark:border-gray-800">
        <span class="min-w-0 truncate text-[11.5px] font-bold text-gray-700 dark:text-gray-100">
          {{ headline }}
          <span v-if="!finishedAll && activeCount > 0" class="ml-1 font-medium text-gray-400">
            {{ speedText }}<template v-if="etaText"> · 剩余 {{ etaText }}</template>
          </span>
        </span>
        <span class="flex shrink-0 items-center gap-1">
          <button
            v-if="activeCount > 0"
            type="button"
            class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-gray-100 hover:text-red-600 dark:hover:bg-gray-800"
            @click="$emit('cancel-all')"
          >全部取消</button>
          <button
            v-else
            type="button"
            class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-gray-100 dark:hover:bg-gray-800"
            @click="$emit('clear-finished')"
          >清空</button>
          <button
            type="button"
            class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-gray-100 dark:hover:bg-gray-800"
            @click="collapsed = true"
          >收起</button>
        </span>
      </div>

      <!-- 总进度：字节加权，不看计数（大文件占大头时计数会骗人） -->
      <div class="h-1 w-full overflow-hidden bg-gray-100 dark:bg-gray-800">
        <div
          class="h-full transition-all duration-300"
          :class="finishedAll ? 'bg-emerald-400' : 'bg-primary'"
          :style="{ width: `${percent}%` }"
        />
      </div>

      <div class="flex items-center justify-between gap-2 px-3 py-1 text-[10px] text-gray-400 tabular-nums">
        <span>{{ formatBytes(aggregate.loadedBytes) }} / {{ formatBytes(aggregate.totalBytes) }} · {{ percent }}%</span>
        <span>{{ aggregate.done }}/{{ aggregate.total }}</span>
      </div>

      <!-- 失败汇总：一条就把「有几个坏、怎么处理」讲完，不必去列表里数 -->
      <div
        v-if="aggregate.failed > 0"
        class="mx-2 mb-1 flex items-center gap-1.5 rounded-lg border border-red-200 bg-red-50 px-2 py-1 text-[10.5px] text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"
      >
        <span aria-hidden="true">⚠</span>
        <span class="min-w-0 flex-1 truncate">{{ aggregate.failed }} 个上传失败</span>
        <button
          type="button"
          class="shrink-0 rounded border border-red-200 bg-white px-1.5 py-0.5 text-[10px] font-bold text-red-600 hover:bg-red-50 dark:border-red-500/40 dark:bg-transparent dark:text-red-300"
          @click="$emit('retry-failed')"
        >重试全部</button>
      </div>

      <div class="max-h-32 space-y-1.5 overflow-y-auto px-3 py-1.5 md:max-h-44">
        <template v-for="group in groups" :key="group.key">
          <!-- 跨目录排队时才显示分组头：单目录上传时它是纯噪音 -->
          <div
            v-if="groups.length > 1"
            class="sticky top-0 z-10 flex items-center gap-1 bg-white/95 py-0.5 text-[10px] font-bold text-gray-500 backdrop-blur dark:bg-gray-900/95 dark:text-gray-400"
          >
            <span aria-hidden="true">📁</span>
            <span class="min-w-0 flex-1 truncate" :title="group.key">{{ group.label }}</span>
            <span class="shrink-0 font-medium tabular-nums text-gray-400">{{ group.done }}/{{ group.total }}</span>
          </div>

          <div v-for="task in group.tasks" :key="task.id" class="space-y-0.5">
            <div class="flex items-baseline gap-1.5">
              <span
                class="min-w-0 flex-1 truncate text-[11px] font-medium text-gray-700 dark:text-gray-200"
                :title="task.relativePath || task.storedName || task.name"
              >{{ task.relativePath || task.name }}</span>
              <span
                class="shrink-0 text-[10px] tabular-nums"
                :class="task.status === 'failed' ? 'text-red-600 dark:text-red-400' : task.status === 'done' ? 'text-emerald-600 dark:text-emerald-400' : 'text-gray-400'"
              >{{ task.status === 'failed' ? '失败' : task.status === 'done' ? '完成' : task.status === 'canceled' ? '已取消' : task.status === 'committing' ? '写入中…' : task.status === 'queued' ? '排队中' : `${Math.round(task.percent)}%` }}</span>
              <button
                v-if="task.status === 'queued' || task.status === 'transferring' || task.status === 'committing'"
                type="button"
                class="shrink-0 rounded px-1 text-[10px] text-gray-400 transition-colors hover:text-red-500"
                @click="$emit('cancel', task.id)"
              >取消</button>
              <button
                v-else-if="task.status === 'failed' || task.status === 'canceled'"
                type="button"
                class="shrink-0 rounded px-1 text-[10px] font-bold text-primary hover:underline"
                @click="$emit('retry', task.id)"
              >重试</button>
            </div>

            <div class="h-1 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
              <div
                class="h-full rounded-full transition-all duration-300"
                :class="task.status === 'failed'
                  ? 'bg-red-400'
                  : task.status === 'canceled'
                    ? 'bg-gray-300 dark:bg-gray-600'
                    : task.status === 'done'
                      ? 'bg-emerald-400'
                      : task.status === 'committing'
                        ? 'animate-pulse bg-primary/60'
                        : 'bg-primary'"
                :style="{ width: `${task.percent}%` }"
              />
            </div>

            <div class="flex items-center justify-between gap-2 text-[10px] text-gray-400">
              <span class="min-w-0 truncate">
                {{ task.status === 'failed' ? (task.error || '失败') : task.status === 'canceled' ? '已取消，可能已保存' : task.status === 'committing' ? '服务端写入中…' : task.status === 'done' ? '已保存' : [formatBytes(task.size), formatSpeed(task.speedBps)].filter(Boolean).join(' · ') }}
              </span>
              <!-- 默认保留原名，只有重名才改名：变了必须说清楚，否则用户以为传错了文件 -->
              <span
                v-if="task.status === 'done' && task.storedName && task.storedName !== task.name"
                class="shrink-0 truncate text-gray-400"
                :title="task.storedName"
              >已存为 {{ task.storedName }}</span>
            </div>
          </div>
        </template>
      </div>

      <p v-if="hiddenUploadTaskCount > 0" class="px-3 pb-1.5 text-[10px] text-gray-400">
        另有 {{ hiddenUploadTaskCount }} 个任务未显示（共 {{ aggregate.total }} 个{{ aggregate.failed > 0 ? `，其中失败 ${aggregate.failed} 个` : '' }}）
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { WorkspaceUploadSnapshot, WorkspaceUploadTask } from '@/utils/workspaceUploadQueue'

/** 全部成功后停留多久再让父组件清空：太短看不见「已完成」，太长压着列表。 */
const DONE_LINGER_MS = 2500
/** 进度面板最多渲染多少行：文件夹上传一次几千个文件，全量 v-for 会把渲染拖死。 */
const UPLOAD_PANEL_MAX_ROWS = 200
/** 折叠胶囊上进度环的周长（r = 8.6）。 */
const RING_CIRCUMFERENCE = 54.03

const props = withDefaults(
  defineProps<{
    snapshot: WorkspaceUploadSnapshot
    /** 把任务里的地址串（`mine/docs` / `team/12` / 绝对路径）渲染成人能读的目录名。 */
    labelOf?: (address: string) => string
    /**
     * 是否抬高浮层。
     *
     * 移动端勾选条目后底部会升起批量操作条，浮层正好被压在底下——那期间把浮层顶上去，
     * 否则「上传进度」和「已选 3 项」两条信息会互相盖住。
     */
    lifted?: boolean
  }>(),
  { labelOf: undefined, lifted: false },
)

const emit = defineEmits<{
  (e: 'cancel', taskId: string): void
  (e: 'retry', taskId: string): void
  (e: 'retry-failed'): void
  (e: 'cancel-all'): void
  (e: 'clear-finished'): void
  /** 面板自己判定「该收场了」（当前只有「全部成功且停留期满」一种情况）。 */
  (e: 'dismiss'): void
}>()

const collapsed = ref(false)

/**
 * 新一批上传开始时把胶囊重新展开。
 *
 * 「收起」是一次性的偏好，不该跨批次延续：用户上一批点过收起，这一批如果也沿用收起态，
 * 他会以为「这次什么都没传」。只在 0 → N 时触发，批内新增文件不动用户当前选择。
 */
watch(
  () => props.snapshot.tasks.length,
  (count, previous) => {
    if (count > 0 && previous === 0) collapsed.value = false
  },
)

const aggregate = computed(() => props.snapshot.aggregate)

interface UploadGroup {
  key: string
  label: string
  total: number
  done: number
  tasks: WorkspaceUploadTask[]
}

/** 进行中 / 已失败的任务优先保留，避免截断后失败项被挤到榜尾看不见。 */
const visibleUploadTasks = computed(() => {
  const all = props.snapshot.tasks
  if (all.length <= UPLOAD_PANEL_MAX_ROWS) return all
  const pending = all.filter((task) => task.status !== 'done')
  const done = all.filter((task) => task.status === 'done')
  if (pending.length >= UPLOAD_PANEL_MAX_ROWS) return pending.slice(0, UPLOAD_PANEL_MAX_ROWS)
  const room = UPLOAD_PANEL_MAX_ROWS - pending.length
  return [...pending, ...done.slice(Math.max(0, done.length - room))]
})

const hiddenUploadTaskCount = computed(() => props.snapshot.tasks.length - visibleUploadTasks.value.length)

/**
 * 按落点目录分组。
 *
 * 组头计数用**全量**任务算（截断只影响行），否则「3/12」会随截断跳变，读起来像进度倒退。
 */
const groups = computed<UploadGroup[]>(() => {
  const visibleIds = new Set(visibleUploadTasks.value.map((task) => task.id))
  const buckets = new Map<string, UploadGroup>()
  for (const task of props.snapshot.tasks) {
    const key = task.parentPath || ''
    let bucket = buckets.get(key)
    if (!bucket) {
      bucket = { key, label: labelFor(key), total: 0, done: 0, tasks: [] }
      buckets.set(key, bucket)
    }
    bucket.total += 1
    if (task.status === 'done') bucket.done += 1
    if (visibleIds.has(task.id)) bucket.tasks.push(task)
  }
  return [...buckets.values()].filter((bucket) => bucket.tasks.length > 0)
})

const activeCount = computed(
  () =>
    props.snapshot.tasks.filter(
      (task) => task.status === 'queued' || task.status === 'transferring' || task.status === 'committing',
    ).length,
)

/** 字节加权总进度：按文件计数会在大文件场景严重失真。 */
const percent = computed(() => {
  const { totalBytes, loadedBytes } = aggregate.value
  if (!totalBytes) return aggregate.value.done > 0 ? 100 : 0
  return Math.min(100, Math.round((loadedBytes / totalBytes) * 100))
})

/** 聚合速率：只算真正在传的（写入中/排队中不该被计入分母）。 */
const movingSpeedBps = computed(() =>
  props.snapshot.tasks.reduce(
    (sum, task) => (task.status === 'transferring' ? sum + (task.speedBps || 0) : sum),
    0,
  ),
)

const etaSeconds = computed(() => {
  const remaining = Math.max(0, aggregate.value.totalBytes - aggregate.value.loadedBytes)
  if (remaining <= 0 || movingSpeedBps.value <= 0) return null
  return remaining / movingSpeedBps.value
})

const finishedAll = computed(
  () =>
    !aggregate.value.active &&
    aggregate.value.done > 0 &&
    aggregate.value.failed === 0 &&
    aggregate.value.canceled === 0,
)

const headline = computed(() => {
  const { done, total, failed, canceled, active } = aggregate.value
  if (finishedAll.value) return `已全部完成 · ${done} 个文件`
  if (!active) {
    if (failed > 0) return `上传结束 · 成功 ${done} / 失败 ${failed}`
    if (canceled > 0) return `上传结束 · 成功 ${done} / 取消 ${canceled}`
  }
  return `上传中 ${done}/${total}`
})

const collapsedHint = computed(() => {
  const { failed, canceled } = aggregate.value
  if (finishedAll.value) return '点开查看本次上传'
  if (failed > 0) return `${failed} 个失败待处理`
  if (canceled > 0) return `${canceled} 个已取消`
  return [speedText.value, etaText.value ? `剩余 ${etaText.value}` : ''].filter(Boolean).join(' · ')
})

const speedText = computed(() => (movingSpeedBps.value > 0 ? `${formatBytes(movingSpeedBps.value)}/s` : ''))
const etaText = computed(() => {
  const seconds = etaSeconds.value
  if (seconds === null) return ''
  if (seconds <= 0) return '0 秒'
  if (seconds < 60) return `${Math.ceil(seconds)} 秒`
  return `${Math.ceil(seconds / 60)} 分钟`
})

const ringOffset = computed(() => RING_CIRCUMFERENCE * (1 - percent.value / 100))

const hostClass = computed(() => [
  'fixed right-3 z-30 w-[min(22rem,calc(100vw-1.5rem))] pb-[env(safe-area-inset-bottom)] md:right-4',
  props.lifted ? 'bottom-20 md:bottom-4' : 'bottom-3 md:bottom-4',
])

function labelFor(address: string): string {
  if (props.labelOf) return props.labelOf(address)
  if (!address) return '未知目录'
  const segments = address.split('/').filter(Boolean)
  return segments[segments.length - 1] || address
}

function formatBytes(bytes: number): string {
  const value = Number(bytes)
  if (!Number.isFinite(value) || value <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1)
  return `${parseFloat((value / Math.pow(1024, index)).toFixed(1))} ${units[index]}`
}

function formatSpeed(bps: number | null): string {
  return bps && bps > 0 ? `${formatBytes(bps)}/s` : ''
}

/**
 * 全部成功时先停 `DONE_LINGER_MS` 再收场。
 *
 * 原先父组件一看到 `active` 变 false 就清空队列，面板「啪」地消失，用户只收到一个
 * 一闪而过的 toast。失败/取消时本判定为 false，因此永远不会走到这里。
 */
let dismissTimer: ReturnType<typeof setTimeout> | null = null
function clearDismissTimer() {
  if (dismissTimer !== null) {
    clearTimeout(dismissTimer)
    dismissTimer = null
  }
}
watch(
  finishedAll,
  (finished) => {
    clearDismissTimer()
    if (!finished) return
    dismissTimer = setTimeout(() => {
      dismissTimer = null
      emit('dismiss')
    }, DONE_LINGER_MS)
  },
  { immediate: true },
)

onBeforeUnmount(clearDismissTimer)

defineExpose({ clearDismissTimer })
</script>
