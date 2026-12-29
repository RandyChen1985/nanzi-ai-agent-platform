<template>
  <Teleport to="body">
    <div
      v-if="visible"
      data-testid="workbench-view-manager-modal"
      class="fixed inset-0 z-[70] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      @click.self="$emit('close')"
    >
      <div
        ref="dialogRef"
        tabindex="-1"
        class="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl dark:border-gray-800 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-labelledby="workbench-view-manager-title"
      >
        <div class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div>
            <h3 id="workbench-view-manager-title" class="text-base font-bold text-gray-900 dark:text-gray-100">
              视图管理
            </h3>
            <p class="mt-0.5 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
              排序、重命名、复制、删除和默认打开都收在这里；改动可撤销，点「保存布局」后生效。
            </p>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭视图管理"
            @click="$emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-3">
          <div class="space-y-2">
            <div
              v-for="(view, index) in views"
              :key="view.id"
              :data-testid="`workbench-view-manager-row-${view.id}`"
              class="rounded-xl border px-3 py-2.5 transition-colors"
              :class="
                view.id === activeViewId
                  ? 'border-primary/40 bg-primary/[0.04] dark:bg-primary/10'
                  : 'border-gray-200 bg-gray-50/50 dark:border-gray-800 dark:bg-gray-950/30'
              "
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="w-5 shrink-0 text-center text-[10px] tabular-nums text-gray-400">{{ index + 1 }}</span>
                <input
                  :value="view.name"
                  type="text"
                  maxlength="32"
                  :aria-label="`视图名称 ${view.name}`"
                  class="min-w-0 flex-1 rounded-lg border border-transparent bg-transparent px-2 py-1 text-xs font-semibold text-gray-900 outline-none hover:border-gray-300 focus:border-primary focus:bg-white dark:text-gray-100 dark:hover:border-gray-600 dark:focus:bg-gray-900"
                  @change="onNameChange(view.id, $event)"
                  @keydown.enter="onNameEnter($event)"
                />
                <span
                  v-if="view.id === activeViewId"
                  class="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary"
                >
                  当前
                </span>
                <span
                  v-if="view.id === defaultViewId"
                  class="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
                >
                  ★ 默认打开
                </span>
                <span class="shrink-0 text-[10.5px] tabular-nums text-gray-400">
                  {{ view.widgets.length }} 个组件
                </span>
              </div>

              <div class="mt-2 flex flex-wrap items-center gap-1 pl-7">
                <button
                  type="button"
                  class="rounded px-1.5 py-1 text-[10.5px] text-gray-500 hover:bg-white hover:text-primary disabled:cursor-not-allowed disabled:opacity-30 dark:text-gray-400 dark:hover:bg-gray-800"
                  :disabled="index === 0"
                  :aria-label="`上移视图 ${view.name}`"
                  @click="$emit('move', view.id, -1)"
                >
                  ↑ 上移
                </button>
                <button
                  type="button"
                  class="rounded px-1.5 py-1 text-[10.5px] text-gray-500 hover:bg-white hover:text-primary disabled:cursor-not-allowed disabled:opacity-30 dark:text-gray-400 dark:hover:bg-gray-800"
                  :disabled="index === views.length - 1"
                  :aria-label="`下移视图 ${view.name}`"
                  @click="$emit('move', view.id, 1)"
                >
                  ↓ 下移
                </button>
                <button
                  type="button"
                  class="rounded px-1.5 py-1 text-[10.5px] text-gray-500 hover:bg-white hover:text-primary dark:text-gray-400 dark:hover:bg-gray-800"
                  @click="$emit('set-default', view.id === defaultViewId ? null : view.id)"
                >
                  {{ view.id === defaultViewId ? "取消默认" : "设为默认" }}
                </button>
                <button
                  type="button"
                  class="rounded px-1.5 py-1 text-[10.5px] text-gray-500 hover:bg-white hover:text-primary disabled:cursor-not-allowed disabled:opacity-30 dark:text-gray-400 dark:hover:bg-gray-800"
                  :disabled="!canAddMoreViews"
                  :title="canAddMoreViews ? '复制此视图' : maxViewsReason"
                  @click="$emit('duplicate', view.id)"
                >
                  复制
                </button>
                <button
                  type="button"
                  class="rounded px-1.5 py-1 text-[10.5px] text-gray-500 hover:bg-white hover:text-primary dark:text-gray-400 dark:hover:bg-gray-800"
                  @click="$emit('switch', view.id)"
                >
                  打开
                </button>
                <button
                  type="button"
                  class="rounded px-1.5 py-1 text-[10.5px] text-red-500 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-30 dark:text-red-400 dark:hover:bg-red-950/30"
                  :disabled="views.length <= 1"
                  @click="$emit('remove', view.id)"
                >
                  删除
                </button>
              </div>
            </div>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2 border-t border-gray-200 px-5 py-3 dark:border-gray-800">
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="rounded-lg border border-primary/30 bg-primary/5 px-2.5 py-1.5 text-xs font-semibold text-primary hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-45"
              :disabled="!canAddMoreViews"
              :title="canAddMoreViews ? '新建一个自定义工作台视图' : maxViewsReason"
              @click="$emit('new-view')"
            >
              ＋ 新建视图
            </button>
            <button
              type="button"
              class="rounded-lg px-2 py-1.5 text-xs font-medium text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
              @click="$emit('open-reset')"
            >
              重置与备份…
            </button>
          </div>
          <button
            type="button"
            class="rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900"
            @click="$emit('close')"
          >
            完成
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue"
import { WORKBENCH_MAX_VIEWS } from "@/constants/workbenchCatalog"
import type { WorkbenchView } from "@/types/workbench"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"

const props = withDefaults(
  defineProps<{
    visible: boolean
    views: WorkbenchView[]
    activeViewId: string
    defaultViewId?: string | null
    canCreateView?: boolean
    maxViews?: number
  }>(),
  { canCreateView: true },
)

const maxViewLimit = computed(() => props.maxViews ?? WORKBENCH_MAX_VIEWS)
const canAddMoreViews = computed(
  () => (props.canCreateView ?? true) && props.views.length < maxViewLimit.value,
)
const maxViewsReason = computed(() => `最多允许创建 ${maxViewLimit.value} 个工作台视图`)
const dialogRef = ref<HTMLElement | null>(null)

useWorkbenchDialogFocus({
  visible: () => props.visible,
  dialog: dialogRef,
})

const emit = defineEmits<{
  (e: "close"): void
  (e: "switch", viewId: string): void
  (e: "rename", viewId: string, name: string): void
  (e: "duplicate", viewId: string): void
  (e: "remove", viewId: string): void
  (e: "move", viewId: string, delta: -1 | 1): void
  (e: "set-default", viewId: string | null): void
  (e: "new-view"): void
  (e: "open-reset"): void
}>()

function onNameChange(viewId: string, event: Event) {
  const target = event.target as HTMLInputElement
  const name = target.value.trim().slice(0, 32)
  if (!name) {
    target.value = props.views.find((view) => view.id === viewId)?.name || ""
    return
  }
  target.value = name
  emit("rename", viewId, name)
}

function onNameEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  ;(event.target as HTMLInputElement).blur()
}

function onKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === "Escape" && props.visible) emit("close")
}

onMounted(() => window.addEventListener("keydown", onKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown))
</script>
