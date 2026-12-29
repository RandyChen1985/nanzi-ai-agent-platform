<template>
  <Teleport to="body">
    <div
      v-if="visible"
      data-testid="workbench-preset-confirm-modal"
      class="fixed inset-0 z-[70] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      @click.self="$emit('close')"
    >
      <div
        ref="dialogRef"
        tabindex="-1"
        class="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl dark:border-gray-800 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-labelledby="workbench-preset-confirm-title"
      >
        <div class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div class="min-w-0">
            <span class="text-[10px] font-semibold uppercase tracking-wide text-primary">套用预设模板</span>
            <h3 id="workbench-preset-confirm-title" class="mt-0.5 text-base font-bold text-gray-900 dark:text-gray-100">
              套用「{{ preset?.name || "预设模板" }}」？
            </h3>
            <p v-if="preset" class="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
              {{ preset.description }}
            </p>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭套用模板确认"
            @click="$emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div class="rounded-xl border border-gray-200 bg-gray-50/70 p-3 dark:border-gray-800 dark:bg-gray-950/40">
            <div v-if="previewWidgets.length" class="grid grid-cols-12 gap-1.5">
              <div
                v-for="widget in previewWidgets"
                :key="widget.id"
                :class="previewColSpanClass(widget.span)"
                class="truncate rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-[10.5px] text-gray-600 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
              >
                <span class="mr-1 inline-block h-1.5 w-1.5 rounded-sm bg-primary/70" aria-hidden="true" />
                {{ widget.title || "未命名组件" }}
              </div>
            </div>
            <p v-else class="py-4 text-center text-xs text-gray-400">这是一个空白画布模板</p>
          </div>

          <div class="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-800 dark:border-amber-700/60 dark:bg-amber-950/30 dark:text-amber-300">
            将替换当前视图「{{ viewName }}」的
            <b class="font-semibold">{{ widgetCount }}</b> 个组件。
            替换后仍可点「撤销」恢复原布局。
          </div>
        </div>

        <div class="flex flex-wrap justify-end gap-2 border-t border-gray-200 px-5 py-4 dark:border-gray-800">
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            @click="$emit('close')"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-semibold text-gray-700 hover:border-primary/40 hover:text-primary disabled:cursor-not-allowed disabled:opacity-45 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            :disabled="!canCreateNewView"
            :title="canCreateNewView ? '基于此模板新建一个视图' : maxViewsReason"
            @click="$emit('create-new')"
          >
            新建为视图
          </button>
          <button
            type="button"
            class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover"
            @click="$emit('replace')"
          >
            替换当前视图
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue"
import {
  WORKBENCH_MAX_VIEWS,
  WORKBENCH_PRESET_OPTIONS,
  buildPresetWidgets,
  type WorkbenchPresetKey,
} from "@/constants/workbenchCatalog"
import type { WorkbenchWidgetSpan } from "@/types/workbench"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"

const props = withDefaults(
  defineProps<{
    visible: boolean
    presetKey: WorkbenchPresetKey | null
    viewName: string
    widgetCount: number
    canCreateView?: boolean
    maxViews?: number
  }>(),
  { canCreateView: true },
)

const maxViewLimit = computed(() => props.maxViews ?? WORKBENCH_MAX_VIEWS)
const canCreateNewView = computed(() => props.canCreateView !== false)
const maxViewsReason = computed(() => `最多允许创建 ${maxViewLimit.value} 个工作台视图`)
const dialogRef = ref<HTMLElement | null>(null)

useWorkbenchDialogFocus({
  visible: () => props.visible,
  dialog: dialogRef,
})

const emit = defineEmits<{
  (e: "close"): void
  (e: "replace"): void
  (e: "create-new"): void
}>()

const preset = computed(
  () => WORKBENCH_PRESET_OPTIONS.find((opt) => opt.key === props.presetKey) || null,
)
const previewWidgets = computed(() =>
  props.presetKey ? buildPresetWidgets(props.presetKey) : [],
)

function previewColSpanClass(span: WorkbenchWidgetSpan): string {
  switch (span) {
    case 3:
      return "col-span-6 sm:col-span-3"
    case 4:
      return "col-span-6 sm:col-span-4"
    case 6:
      return "col-span-6 sm:col-span-6"
    case 8:
      return "col-span-12 sm:col-span-8"
    case 12:
      return "col-span-12"
    default:
      return "col-span-6 sm:col-span-4"
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === "Escape" && props.visible) emit("close")
}

onMounted(() => window.addEventListener("keydown", onKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown))
</script>
