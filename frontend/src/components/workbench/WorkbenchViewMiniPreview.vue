<script setup lang="ts">
import { computed } from "vue"
import type { WorkbenchView } from "@/types/workbench"

const props = withDefaults(
  defineProps<{
    view: WorkbenchView | null
    compact?: boolean
    limit?: number
  }>(),
  { compact: false, limit: 8 },
)

const widgets = computed(() => {
  const list = props.view ? props.view.widgets : []
  return list.slice(0, props.limit)
})

function spanOf(widget: { span?: number | null }): number {
  return Math.max(3, Math.min(12, Number(widget.span) || 12))
}
</script>

<template>
  <div
    v-if="widgets.length"
    class="grid grid-cols-12 gap-1 overflow-hidden rounded-lg border border-gray-200 bg-gray-100 p-1.5 dark:border-gray-700 dark:bg-gray-800/60"
    :class="compact ? 'max-h-28' : 'max-h-44'"
    role="img"
    :aria-label="`视图预览，共 ${widgets.length} 个组件`"
  >
    <div
      v-for="widget in widgets"
      :key="widget.id"
      class="min-w-0 overflow-hidden rounded border border-gray-200/80 bg-white px-1.5 py-1 dark:border-gray-700 dark:bg-gray-900"
      :style="{ gridColumn: `span ${spanOf(widget)} / span ${spanOf(widget)}` }"
    >
      <div class="truncate text-[7px] font-semibold leading-tight text-gray-500 dark:text-gray-400">
        {{ widget.title || "组件" }}
      </div>
      <div class="mt-1 flex flex-col gap-0.5" aria-hidden="true">
        <span
          v-for="bar in compact ? 2 : 3"
          :key="bar"
          class="block h-1 rounded-sm bg-gray-100 dark:bg-gray-700"
          :style="{ width: `${90 - bar * 16}%` }"
        />
      </div>
    </div>
  </div>
  <div
    v-else
    class="flex h-20 items-center justify-center rounded-lg border border-dashed border-gray-200 bg-gray-50 text-[11px] text-gray-400 dark:border-gray-700 dark:bg-gray-900/40"
  >
    空视图
  </div>
</template>
