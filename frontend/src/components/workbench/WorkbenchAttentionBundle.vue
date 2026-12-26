<template>
  <section class="flex h-full min-h-0 flex-col gap-3">
    <div
      v-if="showQuietBanner"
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
      @open-item="$emit('open-item', $event)"
      @view-all="$emit('view-all')"
    />

    <WorkbenchRunning
      v-if="payload.running_items.length"
      :items="payload.running_items"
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
}>()

defineEmits<{
  (e: "open-item", item: WorkbenchItem): void
  (e: "view-all"): void
}>()

const showQuietBanner = computed(
  () =>
    Boolean(props.quietMode) ||
    (!props.payload.attention.length &&
      !props.payload.running_items.length &&
      !props.payload.next_scheduled_item),
)
</script>
