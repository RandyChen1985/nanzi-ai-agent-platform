<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue"
import type { WorkbenchShareReceivedItem } from "@/api/workbenchViewShare"
import { uniqueSharedViewName } from "@/utils/workbenchViewShare"
import WorkbenchViewMiniPreview from "./WorkbenchViewMiniPreview.vue"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"

const props = withDefaults(
  defineProps<{
    visible: boolean
    share: WorkbenchShareReceivedItem | null
    existingNames?: readonly string[]
    saving?: boolean
    error?: string
  }>(),
  { existingNames: () => [], saving: false, error: "" },
)

const emit = defineEmits<{
  (e: "close"): void
  (e: "confirm", name: string): void
}>()

const dialogRef = ref<HTMLElement | null>(null)
const nameInputRef = ref<HTMLInputElement | null>(null)
const name = ref("")

const trimmedName = computed(() => name.value.trim())
const existingKeySet = computed(
  () =>
    new Set(
      props.existingNames
        .map((item) => (item || "").trim().toLowerCase())
        .filter(Boolean),
    ),
)
const hasDuplicateName = computed(
  () => !!trimmedName.value && existingKeySet.value.has(trimmedName.value.toLowerCase()),
)
const finalName = computed(() =>
  uniqueSharedViewName(trimmedName.value, props.existingNames),
)
const nameHint = computed(() => {
  if (!trimmedName.value) return "请输入视图名称。"
  if (hasDuplicateName.value) {
    return `已有同名视图，保存时会自动命名为「${finalName.value}」。`
  }
  return "保存后会出现在工作台的视图页签中。"
})
const canSubmit = computed(() => !!trimmedName.value && !props.saving)

useWorkbenchDialogFocus({
  visible: () => props.visible && Boolean(props.share),
  dialog: dialogRef,
  initialFocus: () => nameInputRef.value,
})

watch(
  () => [props.visible, props.share?.id] as const,
  ([visible]) => {
    if (!visible) return
    name.value = (props.share?.view?.name || "分享的视图").slice(0, 32)
    void nextTick(() => {
      nameInputRef.value?.focus()
      nameInputRef.value?.select()
    })
  },
  { immediate: true },
)

function submit() {
  if (!canSubmit.value) return
  emit("confirm", trimmedName.value)
}

function handleNameEnter(event: KeyboardEvent) {
  // 中文输入法候选确认也会触发 Enter；组合态不能提前提交保存。
  if (event.isComposing) return
  event.preventDefault()
  submit()
}

function handleKeydown(event: KeyboardEvent) {
  if (!props.visible || event.key !== "Escape" || event.isComposing) return
  if (props.saving) return
  event.preventDefault()
  emit("close")
}

onMounted(() => window.addEventListener("keydown", handleKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", handleKeydown))
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible && share"
      data-testid="workbench-view-share-save-dialog"
      class="fixed inset-0 z-[80] flex items-start justify-center overflow-y-auto bg-black/35 p-3 py-4 backdrop-blur-[1px] sm:items-center sm:p-4"
      @click.self="!saving && emit('close')"
    >
      <section
        ref="dialogRef"
        tabindex="-1"
        class="my-auto flex max-h-[calc(100vh-24px)] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl outline-none sm:max-h-[90vh] dark:border-gray-800 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-labelledby="workbench-view-share-save-title"
      >
        <header class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div class="flex min-w-0 items-start gap-2.5">
            <span
              class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary"
              aria-hidden="true"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M12 3v12M7 10l5 5 5-5" />
                <path d="M5 21h14" />
              </svg>
            </span>
            <div class="min-w-0">
              <h2
                id="workbench-view-share-save-title"
                class="text-base font-bold text-gray-900 dark:text-gray-100"
              >
                保存到我的视图
              </h2>
              <p class="mt-0.5 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
                保存后可以在工作台页签中随时打开和编辑。
              </p>
            </div>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 disabled:opacity-40 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭保存弹窗"
            :disabled="saving"
            @click="emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </header>

        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div class="grid gap-3 rounded-xl border border-gray-200 bg-gray-50/70 p-3 sm:grid-cols-[150px_minmax(0,1fr)] sm:items-center dark:border-gray-800 dark:bg-gray-950/30">
            <WorkbenchViewMiniPreview :view="share.view" compact :limit="6" />
            <div class="min-w-0">
              <p class="text-[11px] text-gray-500 dark:text-gray-400">
                来自 {{ share.source_real_name || share.source_user_name || "同事" }}
                <template v-if="share.source_department">（{{ share.source_department }}）</template>
                的分享
              </p>
              <h3 class="mt-1 text-sm font-bold leading-snug text-gray-900 dark:text-gray-100">
                {{ share.view.name }}
              </h3>
              <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">
                {{ share.view.widgets.length }} 个组件 · 保存后可独立编辑
              </p>
            </div>
          </div>

          <div class="mt-4">
            <label
              for="workbench-view-share-save-name"
              class="mb-1.5 block text-xs font-semibold text-gray-700 dark:text-gray-300"
            >
              视图名称
            </label>
            <input
              id="workbench-view-share-save-name"
              ref="nameInputRef"
              v-model="name"
              data-testid="workbench-view-share-save-name"
              type="text"
              maxlength="32"
              autocomplete="off"
              placeholder="给视图起个名字"
              class="h-10 w-full rounded-lg border border-gray-300 bg-white px-3 text-sm font-medium text-gray-900 outline-none focus:border-primary focus:ring-2 focus:ring-primary/15 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
              @keydown.enter="handleNameEnter"
            />
            <p
              data-testid="workbench-view-share-save-hint"
              class="mt-1.5 min-h-[18px] text-[11px] leading-relaxed"
              :class="
                !trimmedName
                  ? 'text-red-600 dark:text-red-400'
                  : hasDuplicateName
                    ? 'text-amber-700 dark:text-amber-300'
                    : 'text-gray-400 dark:text-gray-500'
              "
            >
              {{ nameHint }}
            </p>
          </div>

          <div
            v-if="error"
            role="alert"
            class="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs leading-relaxed text-red-700 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-300"
          >
            {{ error }}
          </div>

          <div class="mt-4 flex flex-col gap-2.5 border-t border-gray-200 pt-4 dark:border-gray-800">
            <div class="flex items-start gap-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
              <svg class="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <rect x="3" y="3" width="7" height="7" rx="1" />
                <rect x="14" y="3" width="7" height="7" rx="1" />
                <rect x="14" y="14" width="7" height="7" rx="1" />
                <path d="M6.5 14v7M3 17.5h7" />
              </svg>
              <span>
                <b class="font-semibold text-gray-700 dark:text-gray-200">独立副本。</b>
                保存后归你所有；原分享者的后续修改不会同步，你也不会影响对方。
              </span>
            </div>
            <div class="flex items-start gap-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
              <svg class="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
                <path d="M9 12h6" />
              </svg>
              <span>
                <b class="font-semibold text-gray-700 dark:text-gray-200">数据按你的权限加载。</b>
                保存的是布局与组件配置，不包含数据；无权访问的报表或知识库会提示无权限。
              </span>
            </div>
            <div class="flex items-start gap-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
              <svg class="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M4 20h4l10.5-10.5a2.8 2.8 0 0 0-4-4L4 16v4z" />
                <path d="m13.5 6.5 4 4" />
              </svg>
              <span>
                <b class="font-semibold text-gray-700 dark:text-gray-200">可继续调整。</b>
                保存后可在「自定义工作台」中重新排序、替换组件或改宽度。
              </span>
            </div>
          </div>
        </div>

        <footer class="flex shrink-0 items-center justify-between gap-3 border-t border-gray-200 bg-gray-50/60 px-5 py-3 dark:border-gray-800 dark:bg-gray-800/50">
          <span class="hidden text-[11px] text-gray-400 sm:inline dark:text-gray-500">
            保存在你个人的工作台下。
          </span>
          <div class="ml-auto flex items-center gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs text-gray-600 transition-colors hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-gray-800"
              :disabled="saving"
              @click="emit('close')"
            >
              取消
            </button>
            <button
              type="button"
              data-testid="workbench-view-share-save-confirm"
              class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canSubmit"
              @click="submit"
            >
              {{ saving ? "保存中…" : "保存到我的视图" }}
            </button>
          </div>
        </footer>
      </section>
    </div>
  </Teleport>
</template>
