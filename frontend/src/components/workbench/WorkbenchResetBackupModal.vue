<template>
  <Teleport to="body">
    <div
      v-if="visible"
      data-testid="workbench-reset-backup-modal"
      class="fixed inset-0 z-[70] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      @click.self="$emit('close')"
    >
      <div
        ref="dialogRef"
        tabindex="-1"
        class="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl dark:border-gray-800 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-labelledby="workbench-reset-backup-title"
      >
        <div class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div>
            <span class="text-[10px] font-semibold uppercase tracking-wide text-red-500">重置与备份</span>
            <h3 id="workbench-reset-backup-title" class="mt-0.5 text-base font-bold text-gray-900 dark:text-gray-100">
              恢复默认布局
            </h3>
            <p class="mt-0.5 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
              先选范围，再执行；编辑态里的重置操作可撤销。重置后仍需点「保存布局」才会写入服务器。
            </p>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭重置与备份"
            @click="$emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div class="space-y-2">
            <button
              type="button"
              data-testid="workbench-reset-current-option"
              class="flex w-full items-start gap-3 rounded-xl border border-gray-200 bg-gray-50/60 px-3.5 py-3 text-left transition-colors hover:border-primary/40 hover:bg-primary/[0.03] dark:border-gray-800 dark:bg-gray-950/30"
              @click="$emit('reset-current')"
            >
              <span class="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-sm text-primary" aria-hidden="true">↺</span>
              <span class="min-w-0">
                <b class="block text-xs font-semibold text-gray-900 dark:text-gray-100">仅重置当前视图</b>
                <span class="mt-0.5 block text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
                  {{ currentResetDescription }}
                </span>
              </span>
            </button>
            <button
              type="button"
              data-testid="workbench-reset-all-option"
              class="flex w-full items-start gap-3 rounded-xl border border-red-100 bg-red-50/40 px-3.5 py-3 text-left transition-colors hover:border-red-300 hover:bg-red-50/70 dark:border-red-900/40 dark:bg-red-950/20"
              @click="$emit('reset-all')"
            >
              <span class="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-red-100 text-sm text-red-600 dark:bg-red-950/60 dark:text-red-300" aria-hidden="true">✕</span>
              <span class="min-w-0">
                <b class="block text-xs font-semibold text-red-700 dark:text-red-300">重置全部工作台</b>
                <span class="mt-0.5 block text-[11px] leading-relaxed text-red-500/80 dark:text-red-300/70">
                  回到系统默认的单个「日常总览」视图；当前所有自定义视图会被替换。重置仍可撤销，保存布局后才会生效。
                </span>
              </span>
            </button>
          </div>

          <div class="mt-4 border-t border-gray-200 pt-4 dark:border-gray-800">
            <div class="flex flex-wrap items-center gap-2">
              <strong class="text-xs font-semibold text-gray-700 dark:text-gray-200">备份与迁移</strong>
              <button
                type="button"
                data-testid="workbench-export-layout-button"
                class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                @click="$emit('export')"
              >
                导出布局 JSON
              </button>
              <button
                type="button"
                data-testid="workbench-import-layout-button"
                class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                @click="$emit('import')"
              >
                导入布局 JSON
              </button>
            </div>
            <p class="mt-2 text-[10.5px] leading-relaxed text-gray-400">
              导出会包含全部视图、组件配置、宽度、高度与固定默认视图；导入前会校验结构，导入后仍可撤销。
            </p>
          </div>
        </div>

        <div class="flex justify-end border-t border-gray-200 px-5 py-3 dark:border-gray-800">
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            @click="$emit('close')"
          >
            取消
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue"
import { WORKBENCH_PRESET_OPTIONS } from "@/constants/workbenchCatalog"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"

const props = defineProps<{
  visible: boolean
  viewName: string
  viewWidgetCount: number
  viewPreset?: string | null
}>()

const emit = defineEmits<{
  (e: "close"): void
  (e: "reset-current"): void
  (e: "reset-all"): void
  (e: "export"): void
  (e: "import"): void
}>()

const dialogRef = ref<HTMLElement | null>(null)

useWorkbenchDialogFocus({
  visible: () => props.visible,
  dialog: dialogRef,
})

const currentResetDescription = computed(() => {
  const preset = WORKBENCH_PRESET_OPTIONS.find((opt) => opt.key === props.viewPreset)
  if (preset) {
    return `将「${props.viewName}」恢复为「${preset.name}」的推荐布局（当前 ${props.viewWidgetCount} 个组件）；其它视图不变。`
  }
  return `将清空「${props.viewName}」的 ${props.viewWidgetCount} 个组件（我的模板/自定义视图没有可回退的系统布局）；其它视图不变。`
})

function onKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === "Escape" && props.visible) emit("close")
}

onMounted(() => window.addEventListener("keydown", onKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown))
</script>
