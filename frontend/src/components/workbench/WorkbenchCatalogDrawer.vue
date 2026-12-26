<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-50 flex justify-end bg-black/35 backdrop-blur-[2px]"
      @click.self="$emit('close')"
    >
      <div
        class="flex h-full w-full max-w-[440px] flex-col bg-white shadow-2xl dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-label="添加工作台组件"
      >
        <div class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div>
            <h2 class="text-base font-bold text-gray-900 dark:text-gray-100">添加工作台组件</h2>
            <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
              自由组合固化报表指标卡、分享网页看板与常用效率组件
            </p>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800"
            aria-label="关闭组件库"
            @click="$emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="flex-1 space-y-3.5 overflow-y-auto px-5 py-4">
          <input
            v-model="query"
            type="text"
            class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 placeholder-gray-400 outline-none focus:border-primary focus:ring-2 focus:ring-primary/15 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
            placeholder="搜索组件，如：数据卡片、分享网页、快捷入口、待办…"
          />

          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="cat in categories"
              :key="cat.value"
              type="button"
              class="rounded-full border px-2.5 py-1 text-[11.5px] font-medium transition-colors"
              :class="
                activeCategory === cat.value
                  ? 'border-primary bg-primary text-white'
                  : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'
              "
              @click="activeCategory = cat.value"
            >
              {{ cat.label }}
            </button>
          </div>

          <div class="space-y-2.5">
            <div
              v-for="item in filteredItems"
              :key="item.type"
              class="flex items-start gap-3 rounded-xl border border-gray-200/80 bg-white p-3.5 transition-colors hover:border-primary/40 hover:bg-primary/[0.02] dark:border-gray-800 dark:bg-gray-900/60"
            >
              <span
                class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg"
                :class="categoryTone(item.category)"
                aria-hidden="true"
              >
                <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path v-for="(d, idx) in categoryIcon(item.type)" :key="idx" :d="d" />
                </svg>
              </span>

              <div class="min-w-0 flex-1">
                <div class="text-[13px] font-semibold text-gray-900 dark:text-gray-100">
                  {{ item.name }}
                </div>
                <p class="mt-0.5 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
                  {{ item.description }}
                </p>
                <div class="mt-2 flex flex-wrap gap-1.5">
                  <span
                    v-for="tag in item.tags"
                    :key="tag"
                    class="rounded-full bg-gray-100 px-2 py-0.5 text-[10.5px] font-medium text-gray-500 dark:bg-gray-800 dark:text-gray-400"
                  >
                    {{ tag }}
                  </span>
                </div>
              </div>

              <button
                type="button"
                class="shrink-0 rounded-lg bg-primary px-2.5 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover"
                @click="$emit('select', item.type)"
              >
                {{ item.needsConfig ? "配置并添加" : "+ 添加" }}
              </button>
            </div>

            <p v-if="!filteredItems.length" class="py-8 text-center text-xs text-gray-400">
              未找到匹配的组件
            </p>
          </div>
        </div>

        <div class="flex justify-end border-t border-gray-200 bg-gray-50 px-5 py-3 dark:border-gray-800 dark:bg-gray-900/70">
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            @click="$emit('close')"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import {
  WORKBENCH_CATALOG,
  type WorkbenchCatalogCategory,
} from "@/constants/workbenchCatalog"
import type { WorkbenchWidgetType } from "@/types/workbench"

const props = defineProps<{ visible: boolean }>()

const emit = defineEmits<{
  (e: "close"): void
  (e: "select", type: WorkbenchWidgetType): void
}>()

const query = ref("")
const activeCategory = ref<WorkbenchCatalogCategory>("all")

watch(
  () => props.visible,
  (open) => {
    if (open) {
      query.value = ""
      activeCategory.value = "all"
    }
  },
)

function onKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && props.visible) {
    emit("close")
  }
}

onMounted(() => window.addEventListener("keydown", onKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown))

const categories: Array<{ value: WorkbenchCatalogCategory; label: string }> = [
  { value: "all", label: "全部" },
  { value: "data", label: "数据报表" },
  { value: "embed", label: "网页嵌入" },
  { value: "ai", label: "AI 与效率" },
  { value: "status", label: "状态与动态" },
]

const filteredItems = computed(() => {
  const kw = query.value.trim().toLowerCase()
  return WORKBENCH_CATALOG.filter((item) => {
    if (activeCategory.value !== "all" && item.category !== activeCategory.value) return false
    if (!kw) return true
    return `${item.name} ${item.description} ${item.tags.join(" ")}`.toLowerCase().includes(kw)
  })
})

function categoryTone(cat: string): string {
  if (cat === "data") return "bg-primary/10 text-primary"
  if (cat === "embed") return "bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-400"
  if (cat === "ai") return "bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400"
  return "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400"
}

const ICONS: Record<WorkbenchWidgetType, string[]> = {
  kpi: ["M3 3v18h18", "m19 9-5 5-4-4-3 3"],
  report_chart: ["M18 20V10", "M12 20V4", "M6 20v-6"],
  embed_web: ["M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z", "M2 12h20"],
  quick_ask: ["M12 3c.6 3.6 2.4 5.4 6 6-3.6.6-5.4 2.4-6 6-.6-3.6-2.4-5.4-6-6 3.6-.6 5.4-2.4 6-6Z"],
  attention: ["M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9", "M10.3 21a1.94 1.94 0 0 0 3.4 0"],
  feed: ["M12 8v4l3 3", "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0z"],
  resources: ["M4 6h16", "M4 12h16", "M4 18h16"],
  quick_links: ["M13 2 3 14h9l-1 8 10-12h-9l1-8z"],
  notes: ["M9 11l3 3L22 4", "M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"],
}

function categoryIcon(type: WorkbenchWidgetType): string[] {
  return ICONS[type] || ICONS.kpi
}
</script>
