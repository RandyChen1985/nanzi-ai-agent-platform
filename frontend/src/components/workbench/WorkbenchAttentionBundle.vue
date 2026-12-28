<template>
  <section class="flex h-full min-h-0 flex-col gap-3">
    <div
      v-if="isEmptyState"
      class="flex min-h-[200px] flex-1 flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
    >
      <div v-if="!hideHeader" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
        <span
          class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400"
          aria-hidden="true"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <rect x="8" y="2" width="8" height="4" rx="1" />
            <path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" />
            <path d="m9 14 2 2 4-4" />
          </svg>
        </span>
        <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
          {{ title || "待处理与运行态" }}
        </h2>
      </div>
      <div class="flex flex-1 flex-col items-center justify-center px-4 py-6 text-center">
        <span
          class="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400"
          aria-hidden="true"
        >
          <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
            <path d="M20 6 9 17l-5-5" />
          </svg>
        </span>
        <p class="mt-3 text-[13px] font-semibold text-gray-900 dark:text-gray-100">今天没有待处理事项</p>
        <p class="mt-1 max-w-[34rem] text-[11.5px] leading-relaxed text-gray-400 dark:text-gray-500">
          需要你确认的事项、正在运行的任务和即将执行的定时任务，会出现在这里。
        </p>
        <button
          type="button"
          class="mt-3 text-[11.5px] font-medium text-primary hover:text-primary-dark dark:text-primary dark:hover:text-primary-hover"
          @click="$emit('view-all')"
        >
          查看全部任务 →
        </button>
      </div>
    </div>

    <div
      v-else-if="quietMode"
      class="flex items-center gap-2.5 rounded-xl border border-gray-200/80 bg-white px-3.5 py-3 shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
    >
      <span
        class="flex h-[21px] w-[21px] shrink-0 items-center justify-center rounded-full bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400"
        aria-hidden="true"
      >
        <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
          <path d="M20 6 9 17l-5-5" />
        </svg>
      </span>
      <span class="text-[13px] font-semibold text-gray-900 dark:text-gray-100">今天没有待处理事项</span>
      <span class="text-xs text-gray-400 dark:text-gray-500">有新的进展会在这里提示</span>
    </div>

    <WorkbenchAttention
      v-if="payload.attention.length"
      :items="payload.attention"
      :hide-header="hideHeader"
      @open-item="$emit('open-item', $event)"
      @view-all="$emit('view-all')"
    />

    <WorkbenchRunning
      v-if="payload.running_items.length"
      :items="payload.running_items"
      :hide-header="hideHeader"
      @open-item="$emit('open-item', $event)"
    />

    <WorkbenchNextScheduled
      v-if="payload.next_scheduled_item"
      :item="payload.next_scheduled_item"
      @open-item="$emit('open-item', $event)"
    />
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue"
import WorkbenchAttention from "@/components/workbench/WorkbenchAttention.vue"
import WorkbenchRunning from "@/components/workbench/WorkbenchRunning.vue"
import WorkbenchNextScheduled from "@/components/workbench/WorkbenchNextScheduled.vue"
import type { WorkbenchHomePayload, WorkbenchItem } from "@/types/workbench"

const props = defineProps<{
  payload: WorkbenchHomePayload
  quietMode?: boolean
  title?: string
  hideHeader?: boolean
}>()

defineEmits<{
  (e: "open-item", item: WorkbenchItem): void
  (e: "view-all"): void
}>()

const isEmptyState = computed(
  () =>
    !props.payload.attention.length &&
    !props.payload.running_items.length &&
    !props.payload.next_scheduled_item,
)
</script>
