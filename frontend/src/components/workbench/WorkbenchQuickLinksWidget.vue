<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 px-3.5 pb-2 pt-3">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[12.5px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "快捷入口" }}
      </h2>
      <button
        type="button"
        class="text-[11.5px] font-medium text-primary hover:text-primary-dark"
        @click="$emit('configure', widget)"
      >
        管理
      </button>
    </div>

    <div
      class="flex-1 px-3.5 pb-3.5"
      :class="widget.hide_header ? 'pt-3' : 'pt-1'"
    >
      <div v-if="links.length" class="grid grid-cols-2 gap-2">
        <button
          v-for="item in links"
          :key="item.id"
          type="button"
          class="group flex min-w-0 items-center gap-2 rounded-lg border border-gray-200/80 bg-white px-2.5 py-2 text-left transition-all hover:border-primary/40 hover:bg-primary/5 dark:border-gray-800 dark:bg-gray-900/60 dark:hover:border-primary/50"
          @click="openLink(item)"
        >
          <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gray-100 text-gray-600 group-hover:bg-primary/10 group-hover:text-primary dark:bg-gray-800 dark:text-gray-300">
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path v-for="(d, idx) in iconPaths(item.icon)" :key="idx" :d="d" />
            </svg>
          </span>
          <span class="min-w-0 flex-1">
            <span class="block truncate text-xs font-semibold text-gray-900 dark:text-gray-100">{{ item.name }}</span>
            <span class="block truncate text-[10.5px] text-gray-400 dark:text-gray-500">
              {{ item.subtitle || item.url }}
            </span>
          </span>
        </button>
      </div>

      <div
        v-else
        class="flex h-full min-h-[100px] flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 p-4 text-center dark:border-gray-700"
      >
        <p class="text-xs text-gray-400">暂无快捷入口</p>
        <button
          type="button"
          class="mt-2 text-xs font-medium text-primary hover:underline"
          @click="$emit('configure', widget)"
        >
          + 添加站内页面或外部网址
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue"
import type { WorkbenchQuickLinkItem, WorkbenchWidget } from "@/types/workbench"

const props = defineProps<{ widget: WorkbenchWidget }>()
const emit = defineEmits<{
  (e: "navigate", url: string, newTab: boolean): void
  (e: "configure", widget: WorkbenchWidget): void
}>()

const links = computed(() => props.widget.config?.links || [])

const DEFAULT_LINK_ICON = [
  "M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71",
  "M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71",
]
const ICON_MAP: Record<string, string[]> = {
  chart: ["M3 3v18h18", "M18 17V9", "M13 17V5", "M8 17v-3"],
  book: ["M4 19.5A2.5 2.5 0 0 1 6.5 17H20", "M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"],
  spark: ["m12 3 1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9L12 3Z"],
  clock: ["M12 6v6l4 2", "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0z"],
  link: DEFAULT_LINK_ICON,
}

function iconPaths(key?: string): string[] {
  return ICON_MAP[key || "link"] ?? DEFAULT_LINK_ICON
}

function openLink(item: WorkbenchQuickLinkItem) {
  const isExternal = /^https?:\/\//i.test(item.url)
  emit("navigate", item.url, Boolean(item.open_in_new_tab || isExternal))
}
</script>
