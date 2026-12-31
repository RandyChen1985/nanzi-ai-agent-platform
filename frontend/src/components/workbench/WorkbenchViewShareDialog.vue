<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue"
import WorkbenchShareTargetGlyph from "./WorkbenchShareTargetGlyph.vue"
import WorkbenchViewMiniPreview from "./WorkbenchViewMiniPreview.vue"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"
import { useToast } from "@/composables/useToast"
import type { WorkbenchView } from "@/types/workbench"
import {
  createWorkbenchViewShare,
  fetchWorkbenchShareTargets,
  previewWorkbenchShareTargets,
  workbenchShareErrorDetail,
  type WorkbenchShareTargetOption,
  type WorkbenchShareTargetPreview,
  type WorkbenchShareTargetScopePayload,
  type WorkbenchShareTargetType,
} from "@/api/workbenchViewShare"

const props = defineProps<{
  visible: boolean
  view: WorkbenchView | null
}>()

const emit = defineEmits<{
  (e: "close"): void
  (e: "sent", payload: { recipientCount: number; viewId: string }): void
}>()

const TARGET_TABS: Array<{
  key: WorkbenchShareTargetType
  label: string
  hint: string
}> = [
  { key: "user", label: "指定人", hint: "搜索姓名或用户名" },
  { key: "department", label: "部门", hint: "搜索部门名称" },
  { key: "role", label: "角色", hint: "搜索角色名称" },
]

const { showToast } = useToast()
const dialogRef = ref<HTMLElement | null>(null)
const searchInputRef = ref<HTMLInputElement | null>(null)
const activeTab = ref<WorkbenchShareTargetType>("user")
const keyword = ref("")
const loading = ref(false)
const optionsError = ref("")
const options = reactive<Record<WorkbenchShareTargetType, WorkbenchShareTargetOption[]>>({
  user: [],
  department: [],
  role: [],
})
const selected = reactive<Record<WorkbenchShareTargetType, WorkbenchShareTargetOption[]>>({
  user: [],
  department: [],
  role: [],
})
const message = ref("")
const previewCount = ref(0)
const previewMax = ref(200)
const previewAllowed = ref(false)
const previewLoading = ref(false)
const previewError = ref("")
const sending = ref(false)
let searchTimer: ReturnType<typeof setTimeout> | null = null
let requestSeq = 0
let previewSeq = 0

const activeTabMeta = computed(
  () => TARGET_TABS.find((tab) => tab.key === activeTab.value) || TARGET_TABS[0],
)
const currentOptions = computed(() => options[activeTab.value])
const selectedGroups = computed(() =>
  TARGET_TABS.map((tab) => ({ ...tab, items: selected[tab.key] })).filter(
    (group) => group.items.length > 0,
  ),
)
const selectedTargetCount = computed(
  () => selected.user.length + selected.department.length + selected.role.length,
)
const scopePayload = computed<WorkbenchShareTargetScopePayload>(() => ({
  user_ids: selected.user.map((item) => item.id),
  department_ids: selected.department.map((item) => item.id),
  role_ids: selected.role.map((item) => item.id),
}))
const selectionKey = computed(() => JSON.stringify(scopePayload.value))
const messageCount = computed(() => message.value.length)
const canSend = computed(
  () =>
    !!props.view &&
    selectedTargetCount.value > 0 &&
    !previewLoading.value &&
    !previewError.value &&
    previewCount.value > 0 &&
    previewAllowed.value &&
    !sending.value,
)

const sendButtonLabel = computed(() => {
  if (!selectedTargetCount.value) return "选择接收对象"
  if (previewLoading.value) return "计算送达人数…"
  if (previewError.value) return "无法计算送达人数"
  if (previewCount.value <= 0) return "没有可接收的同事"
  if (!previewAllowed.value) return `超过 ${previewMax.value} 人上限`
  if (sending.value) return "发送中…"
  return `分享给 ${previewCount.value} 人`
})

useWorkbenchDialogFocus({
  visible: () => props.visible,
  dialog: dialogRef,
  initialFocus: () => searchInputRef.value,
})

function invalidateRequests() {
  requestSeq += 1
  previewSeq += 1
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
}

function resetDraft() {
  activeTab.value = "user"
  keyword.value = ""
  options.user = []
  options.department = []
  options.role = []
  selected.user = []
  selected.department = []
  selected.role = []
  message.value = ""
  previewCount.value = 0
  previewMax.value = 200
  previewAllowed.value = false
  previewLoading.value = false
  previewError.value = ""
  optionsError.value = ""
  sending.value = false
}

async function loadOptions() {
  const tab = activeTab.value
  const seq = ++requestSeq
  loading.value = true
  optionsError.value = ""
  try {
    const data = await fetchWorkbenchShareTargets(tab, keyword.value.trim(), 50)
    if (seq !== requestSeq || !props.visible) return
    options[tab] = data.items
  } catch (error) {
    if (seq !== requestSeq || !props.visible) return
    optionsError.value = workbenchShareErrorDetail(error, "加载分享对象失败，请重试")
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

function scheduleSearch() {
  if (searchTimer) clearTimeout(searchTimer)
  // 输入新关键词即作废旧查询，避免防抖窗口内旧结果先回来覆盖当前搜索。
  requestSeq += 1
  loading.value = true
  searchTimer = setTimeout(() => {
    searchTimer = null
    void loadOptions()
  }, 250)
}

function selectTab(tab: WorkbenchShareTargetType) {
  if (activeTab.value === tab) return
  activeTab.value = tab
  keyword.value = ""
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
  void loadOptions()
}

function clearKeyword() {
  keyword.value = ""
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
  void loadOptions()
  searchInputRef.value?.focus()
}

function isSelected(id: number): boolean {
  return selected[activeTab.value].some((item) => item.id === id)
}

function toggleOption(item: WorkbenchShareTargetOption) {
  const list = selected[activeTab.value]
  const index = list.findIndex((entry) => entry.id === item.id)
  if (index >= 0) list.splice(index, 1)
  else list.push({ ...item })
}

function removeSelected(type: WorkbenchShareTargetType, id: number) {
  const list = selected[type]
  const index = list.findIndex((entry) => entry.id === id)
  if (index >= 0) list.splice(index, 1)
}

function clearSelected() {
  selected.user = []
  selected.department = []
  selected.role = []
}

async function refreshPreview() {
  const seq = ++previewSeq
  if (selectedTargetCount.value === 0) {
    previewCount.value = 0
    previewAllowed.value = false
    previewLoading.value = false
    previewError.value = ""
    return
  }
  previewLoading.value = true
  previewError.value = ""
  try {
    const data: WorkbenchShareTargetPreview = await previewWorkbenchShareTargets(
      scopePayload.value,
    )
    if (seq !== previewSeq || !props.visible) return
    previewCount.value = Number(data.recipient_count || 0)
    previewMax.value = Number(data.max_recipients || 200)
    previewAllowed.value = Boolean(data.allowed)
  } catch (error) {
    if (seq !== previewSeq || !props.visible) return
    previewCount.value = 0
    previewAllowed.value = false
    previewError.value = workbenchShareErrorDetail(error, "计算送达人数失败，请重试")
  } finally {
    if (seq === previewSeq) previewLoading.value = false
  }
}

async function sendShare() {
  if (!canSend.value || !props.view) return
  const viewId = props.view.id
  sending.value = true
  try {
    const result = await createWorkbenchViewShare({
      view_id: viewId,
      ...scopePayload.value,
      message: message.value.trim() || null,
    })
    emit("sent", {
      recipientCount: Number(result.recipient_count || previewCount.value),
      viewId,
    })
    emit("close")
  } catch (error) {
    showToast({
      title: workbenchShareErrorDetail(error, "分享视图失败，请稍后重试"),
      type: "error",
    })
  } finally {
    sending.value = false
  }
}

function handleKeydown(event: KeyboardEvent) {
  if (!props.visible || event.key !== "Escape" || event.isComposing) return
  if (sending.value) return
  event.preventDefault()
  emit("close")
}

watch(
  () => props.visible,
  (visible) => {
    if (visible) {
      invalidateRequests()
      resetDraft()
      void loadOptions()
    } else {
      invalidateRequests()
      sending.value = false
    }
  },
  { immediate: true },
)

watch(selectionKey, () => {
  if (!props.visible) return
  void refreshPreview()
})

onMounted(() => window.addEventListener("keydown", handleKeydown))
onBeforeUnmount(() => {
  window.removeEventListener("keydown", handleKeydown)
  invalidateRequests()
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible && view"
      data-testid="workbench-view-share-dialog"
      class="fixed inset-0 z-[70] flex items-start justify-center overflow-y-auto bg-black/45 p-3 py-4 backdrop-blur-[2px] sm:items-center sm:p-4"
      @click.self="!sending && emit('close')"
    >
      <section
        ref="dialogRef"
        tabindex="-1"
        class="my-auto flex max-h-[calc(100vh-24px)] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl outline-none sm:max-h-[90vh] dark:border-gray-800 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-labelledby="workbench-view-share-title"
      >
        <header class="flex shrink-0 items-start justify-between gap-3 border-b border-gray-200 px-4 py-3.5 sm:px-5 sm:py-4 dark:border-gray-800">
          <div class="flex min-w-0 items-start gap-2.5">
            <span
              class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary"
              aria-hidden="true"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="18" cy="5" r="3" />
                <circle cx="6" cy="12" r="3" />
                <circle cx="18" cy="19" r="3" />
                <path d="m8.59 13.51 6.83 3.98M15.41 6.51l-6.82 3.98" />
              </svg>
            </span>
            <div class="min-w-0">
              <h2 id="workbench-view-share-title" class="text-base font-bold text-gray-900 dark:text-gray-100">
                分享视图
              </h2>
              <p class="mt-0.5 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
                分享「{{ view.name }}」给同事、部门或角色
              </p>
            </div>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 disabled:opacity-40 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭分享弹窗"
            :disabled="sending"
            @click="emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </header>

        <div class="grid min-h-0 flex-1 overflow-y-auto lg:grid-cols-[minmax(0,1.15fr)_minmax(280px,0.85fr)] lg:overflow-hidden">
          <div class="min-h-0 p-4 sm:p-5 lg:overflow-y-auto">
            <div class="flex items-start justify-between gap-3">
              <div>
                <h3 class="text-sm font-bold text-gray-900 dark:text-gray-100">分享给谁</h3>
                <p class="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
                  可同时选择指定人、部门和角色，送达时按人去重。
                </p>
              </div>
              <span class="shrink-0 pt-0.5 text-[11px] text-gray-400 dark:text-gray-500">必选</span>
            </div>

            <div
              class="mt-3 flex w-fit max-w-full flex-wrap items-center gap-0.5 rounded-lg bg-gray-100 p-0.5 dark:bg-gray-800"
              role="tablist"
              aria-label="选择接收对象类型"
            >
              <button
                v-for="tab in TARGET_TABS"
                :key="tab.key"
                type="button"
                role="tab"
                :aria-selected="activeTab === tab.key"
                class="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
                :class="
                  activeTab === tab.key
                    ? 'bg-white text-primary shadow-xs dark:bg-gray-900'
                    : 'text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200'
                "
                @click="selectTab(tab.key)"
              >
                <WorkbenchShareTargetGlyph :type="tab.key" />
                {{ tab.label }}
                <span
                  v-if="selected[tab.key].length"
                  class="inline-grid h-4 min-w-4 place-items-center rounded-full px-1 text-[10px] leading-none"
                  :class="
                    activeTab === tab.key
                      ? 'bg-primary/10 text-primary'
                      : 'bg-gray-200 text-gray-600 dark:bg-gray-700 dark:text-gray-300'
                  "
                >
                  {{ selected[tab.key].length }}
                </span>
              </button>
            </div>

            <div class="relative mt-2.5">
              <span class="pointer-events-none absolute inset-y-0 left-3 flex items-center text-gray-400">
                <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="11" cy="11" r="7" />
                  <path d="m20 20-3.5-3.5" />
                </svg>
              </span>
              <input
                ref="searchInputRef"
                v-model="keyword"
                data-testid="workbench-share-target-search"
                type="search"
                autocomplete="off"
                :placeholder="activeTabMeta?.hint"
                class="h-9 w-full rounded-lg border border-gray-300 bg-white pl-9 pr-9 text-xs text-gray-900 outline-none focus:border-primary focus:ring-2 focus:ring-primary/15 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                @input="scheduleSearch"
                @keydown.enter.prevent="loadOptions"
              />
              <button
                v-if="keyword"
                type="button"
                class="absolute right-1.5 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-md text-gray-400 hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-800"
                aria-label="清空搜索"
                @click="clearKeyword"
              >
                <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M18 6 6 18M6 6l12 12" />
                </svg>
              </button>
            </div>

            <div class="mt-2 max-h-64 min-h-40 overflow-y-auto rounded-xl border border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-900">
              <div v-if="loading" class="divide-y divide-gray-100 dark:divide-gray-800">
                <div v-for="index in 4" :key="index" class="flex items-center gap-2.5 px-3 py-3">
                  <span class="h-7 w-7 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
                  <span class="min-w-0 flex-1 space-y-1.5">
                    <span class="block h-3 w-2/5 animate-pulse rounded bg-gray-100 dark:bg-gray-800" />
                    <span class="block h-2.5 w-3/5 animate-pulse rounded bg-gray-50 dark:bg-gray-800/70" />
                  </span>
                </div>
              </div>
              <div
                v-else-if="optionsError"
                class="flex min-h-40 flex-col items-center justify-center gap-2 px-4 text-center"
              >
                <p class="text-xs text-red-600 dark:text-red-400">{{ optionsError }}</p>
                <button
                  type="button"
                  class="rounded-lg border border-gray-200 px-2.5 py-1 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
                  @click="loadOptions"
                >
                  重试
                </button>
              </div>
              <div
                v-else-if="!currentOptions.length"
                class="flex min-h-40 flex-col items-center justify-center px-4 text-center"
              >
                <p class="text-xs font-semibold text-gray-500 dark:text-gray-300">
                  没有找到匹配的{{ activeTabMeta?.label }}
                </p>
                <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">
                  换个关键词试试，或切换为其它对象类型。
                </p>
              </div>
              <div v-else>
                <button
                  v-for="item in currentOptions"
                  :key="`${activeTab}-${item.id}`"
                  type="button"
                  class="flex w-full items-center gap-2.5 border-t border-gray-100 px-3 py-2.5 text-left transition-colors first:border-t-0 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800/70"
                  :class="isSelected(item.id) ? 'bg-primary/[0.035] dark:bg-primary/10' : ''"
                  :aria-pressed="isSelected(item.id)"
                  @click="toggleOption(item)"
                >
                  <span
                    class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg"
                    :class="
                      activeTab === 'user'
                        ? 'bg-blue-50 text-blue-600 dark:bg-blue-950/40 dark:text-blue-300'
                        : activeTab === 'department'
                          ? 'bg-teal-50 text-teal-700 dark:bg-teal-950/40 dark:text-teal-300'
                          : 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300'
                    "
                    aria-hidden="true"
                  >
                    <WorkbenchShareTargetGlyph :type="activeTab" />
                  </span>
                  <span class="min-w-0 flex-1">
                    <span class="flex min-w-0 items-center gap-1.5">
                      <span class="truncate text-xs font-semibold text-gray-900 dark:text-gray-100">
                        {{ item.name }}
                      </span>
                      <span
                        v-if="activeTab === 'user' && item.user_name"
                        class="truncate text-[10px] text-gray-400 dark:text-gray-500"
                      >
                        @{{ item.user_name }}
                      </span>
                    </span>
                    <span class="mt-0.5 block truncate text-[11px] text-gray-500 dark:text-gray-400">
                      <template v-if="activeTab === 'user'">
                        {{ item.department || "未归属部门" }}
                      </template>
                      <template v-else>
                        {{ item.description || "暂无说明" }}
                      </template>
                    </span>
                  </span>
                  <span class="flex shrink-0 items-center gap-2">
                    <span class="hidden text-[11px] text-gray-400 sm:inline dark:text-gray-500">
                      {{ activeTab === "user" ? "" : `${item.member_count ?? 0} 人` }}
                    </span>
                    <span
                      class="grid h-[18px] w-[18px] place-items-center rounded-md border"
                      :class="
                        isSelected(item.id)
                          ? 'border-primary bg-primary text-white'
                          : 'border-gray-300 bg-white dark:border-gray-600 dark:bg-gray-900'
                      "
                      aria-hidden="true"
                    >
                      <svg
                        v-if="isSelected(item.id)"
                        class="h-3 w-3"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="2.6"
                      >
                        <path d="m5 12 4.5 4.5L19 7" />
                      </svg>
                    </span>
                  </span>
                </button>
              </div>
            </div>

            <div class="mt-3">
              <div class="flex items-center justify-between gap-3 text-[11px] text-gray-500 dark:text-gray-400">
                <span>
                  已选择 <b class="font-bold text-gray-700 dark:text-gray-200">{{ selectedTargetCount }}</b> 个对象
                </span>
                <button
                  v-if="selectedTargetCount"
                  type="button"
                  class="text-xs font-semibold text-primary hover:text-primary-hover"
                  @click="clearSelected"
                >
                  清空
                </button>
              </div>
              <div v-if="selectedGroups.length" class="mt-2 flex flex-wrap gap-1.5">
                <template v-for="group in selectedGroups" :key="group.key">
                  <span
                    v-for="item in group.items"
                    :key="`${group.key}-${item.id}`"
                    class="inline-flex items-center gap-1 rounded-md border px-1.5 py-1 text-[11px] font-semibold"
                    :class="
                      group.key === 'user'
                        ? 'border-blue-200 bg-blue-50 text-blue-700 dark:border-blue-900/60 dark:bg-blue-950/30 dark:text-blue-300'
                        : group.key === 'department'
                          ? 'border-teal-200 bg-teal-50 text-teal-700 dark:border-teal-900/60 dark:bg-teal-950/30 dark:text-teal-300'
                          : 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-300'
                    "
                  >
                    <WorkbenchShareTargetGlyph :type="group.key" />
                    <span class="max-w-[170px] truncate">{{ item.name }}</span>
                    <button
                      type="button"
                      class="rounded p-0.5 opacity-60 hover:bg-black/5 hover:opacity-100"
                      :aria-label="`移除${item.name}`"
                      @click="removeSelected(group.key, item.id)"
                    >
                      <svg class="h-2.5 w-2.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M18 6 6 18M6 6l12 12" />
                      </svg>
                    </button>
                  </span>
                </template>
              </div>
              <p v-else class="mt-2 text-[11px] text-gray-400 dark:text-gray-500">
                还没有选择接收对象，先从上方挑选。
              </p>
            </div>

            <div class="mt-3.5">
              <div class="mb-1.5 flex items-center justify-between gap-3">
                <label for="workbench-view-share-message" class="text-xs font-semibold text-gray-700 dark:text-gray-300">
                  附言 <span class="font-normal text-gray-400 dark:text-gray-500">（可选）</span>
                </label>
                <span class="text-[11px] tabular-nums text-gray-400 dark:text-gray-500">
                  {{ messageCount }}/120
                </span>
              </div>
              <textarea
                id="workbench-view-share-message"
                v-model="message"
                rows="3"
                maxlength="120"
                placeholder="说一句用途，方便对方判断要不要保存，比如：下周启动 Q1 续约，这版把风险队列和跟进节奏放到了一起。"
                class="w-full resize-y rounded-lg border border-gray-300 bg-white px-3 py-2 text-xs leading-relaxed text-gray-900 outline-none placeholder:text-gray-400 focus:border-primary focus:ring-2 focus:ring-primary/15 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
              />
            </div>
          </div>

          <aside class="min-h-0 border-t border-gray-200 bg-gray-50/70 p-4 sm:p-5 lg:overflow-y-auto lg:border-l lg:border-t-0 dark:border-gray-800 dark:bg-gray-950/30">
            <div class="mb-2 flex items-center justify-between gap-2 text-[11px] font-semibold text-gray-500 dark:text-gray-400">
              <span class="inline-flex items-center gap-1.5">
                <span class="h-1.5 w-1.5 rounded-full bg-sky-400" aria-hidden="true" />
                将分享的视图
              </span>
              <span class="font-normal text-gray-400 dark:text-gray-500">已保存布局</span>
            </div>

            <WorkbenchViewMiniPreview :view="view" :limit="8" />

            <h3 class="mt-3 text-sm font-bold leading-snug text-gray-900 dark:text-gray-100">
              {{ view.name }}
            </h3>
            <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">
              {{ view.widgets.length }} 个组件 · 保存于你自己的自定义视图
            </p>

            <div class="mt-3.5 rounded-xl border border-gray-200 bg-white p-3.5 dark:border-gray-700 dark:bg-gray-900">
              <div class="flex items-start justify-between gap-3">
                <div>
                  <div class="text-[11px] text-gray-500 dark:text-gray-400">预计送达</div>
                  <div class="mt-1 text-2xl font-bold leading-none tracking-tight text-gray-900 tabular-nums dark:text-gray-100">
                    <span v-if="previewLoading" class="text-base font-medium text-gray-400">计算中…</span>
                    <template v-else>
                      {{ previewCount }}<span class="ml-1 text-xs font-medium text-gray-500 dark:text-gray-400">人</span>
                    </template>
                  </div>
                </div>
                <div class="text-right text-[10px] leading-relaxed text-gray-400 dark:text-gray-500">
                  已去重<br />自动排除你本人
                </div>
              </div>

              <div class="mt-3 flex flex-wrap gap-1.5 border-t border-gray-100 pt-3 dark:border-gray-800">
                <span class="rounded-md bg-blue-50 px-1.5 py-1 text-[11px] font-semibold text-blue-700 dark:bg-blue-950/30 dark:text-blue-300">
                  指定人 {{ selected.user.length }}
                </span>
                <span class="rounded-md bg-teal-50 px-1.5 py-1 text-[11px] font-semibold text-teal-700 dark:bg-teal-950/30 dark:text-teal-300">
                  部门 {{ selected.department.length }}
                </span>
                <span class="rounded-md bg-amber-50 px-1.5 py-1 text-[11px] font-semibold text-amber-700 dark:bg-amber-950/30 dark:text-amber-300">
                  角色 {{ selected.role.length }}
                </span>
                <span class="rounded-md bg-gray-100 px-1.5 py-1 text-[11px] text-gray-500 dark:bg-gray-800 dark:text-gray-400">
                  按人去重
                </span>
              </div>

              <p class="mt-2.5 text-[11px] leading-relaxed text-gray-400 dark:text-gray-500">
                部门包含下级部门；部门与角色按发送时成员名单计算，已排除你本人并去重。
              </p>
              <p v-if="previewError" class="mt-2 text-[11px] leading-relaxed text-red-600 dark:text-red-400">
                {{ previewError }}
              </p>
            </div>

            <div class="mt-4 flex items-start gap-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
              <svg class="mt-0.5 h-3.5 w-3.5 shrink-0 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
                <path d="M9 12h6" />
              </svg>
              <span>
                <b class="font-semibold text-gray-600 dark:text-gray-300">仅分享视图布局与组件配置。</b>
                不包含数据；数据按接收人的权限加载，对方也不会看到你的其他视图。
              </span>
            </div>
          </aside>
        </div>

        <footer class="flex shrink-0 items-center justify-between gap-3 border-t border-gray-200 bg-gray-50/60 px-4 py-3 sm:px-5 dark:border-gray-800 dark:bg-gray-800/50">
          <p class="hidden items-center gap-1.5 text-[11px] text-gray-400 sm:flex dark:text-gray-500">
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 8v4M12 16h.01" />
            </svg>
            对方接受后，可以保存为自己的独立视图。
          </p>
          <div class="ml-auto flex items-center gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs text-gray-600 transition-colors hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-gray-800"
              :disabled="sending"
              @click="emit('close')"
            >
              取消
            </button>
            <button
              type="button"
              data-testid="workbench-share-send-button"
              class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canSend"
              @click="sendShare"
            >
              {{ sendButtonLabel }}
            </button>
          </div>
        </footer>
      </section>
    </div>
  </Teleport>
</template>
