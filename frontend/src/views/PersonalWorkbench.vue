<template>
  <div class="relative space-y-3 px-3 py-3 sm:space-y-4 sm:px-0 sm:py-0">
    <!-- 进度条始终占位，用透明度切换，避免出现/消失时视觉跳动 -->
    <div
      class="pointer-events-none absolute inset-x-0 top-0 h-0.5 overflow-hidden rounded-full transition-opacity duration-150"
      :class="refreshing ? 'opacity-100' : 'opacity-0'"
      aria-hidden="true"
    >
      <div
        class="h-full w-1/3 rounded-full bg-primary"
        :class="refreshing ? 'animate-pulse' : ''"
      />
    </div>

    <header>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex min-w-0 flex-wrap items-center gap-3">
          <h1 class="min-w-0 text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">
            我的工作台
          </h1>

          <!-- 多视图自定义页签（仅在工作台 Tab 下显示） -->
          <div
            v-if="activeTab === 'workbench'"
            class="inline-flex flex-wrap items-center gap-1 rounded-[10px] bg-[#e9eef6] p-[3px] ring-1 ring-inset ring-slate-200/80 dark:bg-gray-800 dark:ring-gray-700/70"
            role="tablist"
            aria-label="自定义工作台视图"
          >
            <button
              v-for="view in views"
              :key="view.id"
              type="button"
              role="tab"
              :aria-selected="view.id === activeView.id"
              class="rounded-[7px] px-2.5 py-1 text-xs font-semibold transition-all"
              :class="
                view.id === activeView.id
                  ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-900 dark:text-gray-100'
                  : 'text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-200'
              "
              @click="switchView(view.id)"
            >
              {{ view.name }}
            </button>
            <button
              v-if="views.length < WORKBENCH_MAX_VIEWS"
              type="button"
              class="rounded-[7px] px-2 py-1 text-xs font-semibold text-primary transition-colors hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-45"
              :disabled="layoutLoadFailed || layoutLoading || enteringEdit"
              :title="layoutLoadFailed ? '布局尚未成功加载，请先重试或恢复默认布局' : layoutLoading ? '正在加载工作台布局…' : enteringEdit ? '正在保存当前布局，请稍候…' : '新建一个自定义工作台视图'"
              @click="openNewViewModal"
            >
              + 新建视图
            </button>
          </div>
        </div>

        <div class="flex shrink-0 items-center gap-2">
          <button
            type="button"
            class="workbench-refresh-btn inline-flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm font-medium text-gray-500 transition-colors hover:bg-primary/5 hover:text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/20 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-primary"
            :disabled="busy"
            :aria-busy="busy"
            :aria-label="
              busy
                ? '刷新中'
                : activeTab === 'square'
                  ? '刷新资源广场'
                  : activeTab === 'gallery'
                    ? '刷新技能广场'
                    : '刷新工作台'
            "
            @click="refreshCurrent"
          >
            <svg
              class="h-3.5 w-3.5"
              :class="{ 'animate-spin': busy }"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M4 4v5h.6m14.8 2A8 8 0 004.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 014.6 13m14.8 2H15"
              />
            </svg>
            <span>{{ busy ? "刷新中" : "刷新" }}</span>
          </button>

          <button
            v-if="activeTab === 'workbench' && !editing"
            type="button"
            class="workbench-customize-btn inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-primary-hover active:scale-95 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="layoutLoadFailed || layoutLoading || enteringEdit"
            :title="layoutLoadFailed ? '布局尚未成功加载，请先重试或恢复默认布局' : layoutLoading ? '正在加载工作台布局…' : enteringEdit ? '正在保存当前布局，请稍候…' : '自定义当前工作台布局'"
            @click="enterEditMode"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="3" y="3" width="7" height="7" rx="1" />
              <rect x="14" y="3" width="7" height="7" rx="1" />
              <rect x="14" y="14" width="7" height="7" rx="1" />
              <path d="M6.5 14v7M3 17.5h7" />
            </svg>
            <span>{{ enteringEdit ? "保存中…" : "自定义工作台" }}</span>
          </button>
        </div>
      </div>
    </header>

    <nav class="flex items-center justify-between gap-4 border-b border-slate-200/90 dark:border-gray-800" aria-label="工作台视图">
      <div class="flex gap-6">
        <button
          type="button"
          class="-mb-px border-b-2 pb-2.5 text-sm font-medium transition-colors"
          :class="activeTab === 'workbench' ? 'border-primary text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="switchTab('workbench')"
        >
          工作台
        </button>
        <button
          type="button"
          class="-mb-px border-b-2 pb-2.5 text-sm font-medium transition-colors"
          :class="activeTab === 'square' ? 'border-primary text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="switchTab('square')"
        >
          资源广场
        </button>
        <button
          type="button"
          class="-mb-px border-b-2 pb-2.5 text-sm font-medium transition-colors"
          :class="activeTab === 'gallery' ? 'border-primary text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="switchTab('gallery')"
        >
          技能广场
        </button>
      </div>

      <div
        v-if="activeTab === 'workbench'"
        class="hidden pb-2 text-[11.5px] text-gray-400 sm:flex sm:items-center sm:gap-2 dark:text-gray-500"
      >
        <span>12 栏网格 · {{ activeView.widgets.length }} 个组件</span>
      </div>
    </nav>

    <!-- 编辑态引导工具栏 -->
    <div
      v-if="activeTab === 'workbench' && editing"
      class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-primary/25 bg-gradient-to-r from-primary/[0.06] to-violet-500/[0.05] px-4 py-2.5 dark:border-primary/40 dark:from-primary/15 dark:to-violet-950/30"
    >
      <div class="flex min-w-0 flex-wrap items-center gap-2.5">
        <span class="h-2 w-2 shrink-0 rounded-full bg-primary ring-4 ring-primary/20" aria-hidden="true" />
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-xs font-bold text-gray-900 dark:text-gray-100">正在自定义：</span>
          <input
            :value="activeView.name"
            type="text"
            maxlength="32"
            aria-label="当前视图名称"
            class="w-36 rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-xs font-semibold text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
            @input="renameActiveView(($event.target as HTMLInputElement).value)"
            @blur="($event.target as HTMLInputElement).value = activeView.name"
          />
          <select
            aria-label="套用预设模板"
            class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs text-gray-600 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
            @change="onApplyPreset"
          >
            <option value="">套用预设模板…</option>
            <option v-for="opt in WORKBENCH_PRESET_OPTIONS" :key="opt.key" :value="opt.key">
              {{ opt.name }}
            </option>
          </select>
          <button
            v-if="views.length > 1"
            type="button"
            class="rounded-lg px-2 py-1 text-xs font-medium text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
            @click="requestDeleteActiveView"
          >
            删除此视图
          </button>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="activeView.widgets.length >= WORKBENCH_MAX_WIDGETS_PER_VIEW"
          :title="activeView.widgets.length >= WORKBENCH_MAX_WIDGETS_PER_VIEW ? `单视图最多添加 ${WORKBENCH_MAX_WIDGETS_PER_VIEW} 个组件` : '从组件库添加组件'"
          @click="catalogOpen = true"
        >
          <span>+ 添加组件</span>
        </button>
        <button
          type="button"
          class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
          :disabled="layoutSaving"
          @click="resetConfirmOpen = true"
        >
          恢复默认
        </button>
        <button
          type="button"
          class="rounded-lg px-2.5 py-1.5 text-xs font-medium text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
          :disabled="layoutSaving"
          @click="cancelEditMode"
        >
          取消
        </button>
        <button
          type="button"
          class="rounded-lg bg-gray-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900"
          :disabled="layoutSaving"
          @click="handleSaveLayout"
        >
          {{ layoutSaving ? "保存中…" : "保存布局" }}
        </button>
      </div>
    </div>

    <div
      v-if="bannerMessage"
      class="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-700 dark:border-amber-700/60 dark:bg-amber-950/30 dark:text-amber-300"
    >
      <span class="min-w-0 flex-1">{{ bannerMessage }}</span>
      <div v-if="layoutLoadFailed && !editing" class="flex shrink-0 items-center gap-2">
        <button
          type="button"
          class="rounded-md border border-amber-300 bg-white/70 px-2 py-1 text-xs font-semibold hover:bg-white dark:border-amber-700 dark:bg-amber-900/30 dark:hover:bg-amber-900/60"
          :disabled="layoutLoading"
          @click="loadLayout"
        >
          {{ layoutLoading ? "加载中…" : "重试加载布局" }}
        </button>
        <button
          type="button"
          class="rounded-md border border-amber-300 bg-white/70 px-2 py-1 text-xs font-semibold hover:bg-white dark:border-amber-700 dark:bg-amber-900/30 dark:hover:bg-amber-900/60"
          :disabled="layoutSaving"
          @click="resetConfirmOpen = true"
        >
          恢复默认
        </button>
      </div>
    </div>

    <div v-if="activeTab === 'workbench'">
      <div
        v-if="loading && !payload"
        class="grid grid-cols-1 gap-4 md:grid-cols-12"
      >
        <div class="h-32 animate-pulse rounded-xl bg-gray-100 md:col-span-8 dark:bg-gray-800/50" />
        <div class="h-32 animate-pulse rounded-xl bg-gray-100 md:col-span-4 dark:bg-gray-800/50" />
        <div class="h-52 animate-pulse rounded-xl bg-gray-100 md:col-span-8 dark:bg-gray-800/50" />
        <div class="h-52 animate-pulse rounded-xl bg-gray-100 md:col-span-4 dark:bg-gray-800/50" />
      </div>

      <div v-else class="space-y-4">
        <!-- 新用户未自定义时保留首屏欢迎与场景包引导 -->
        <template v-if="newUserMode && !layout.customized && !editing">
          <section
            class="rounded-xl border border-gray-200/80 bg-white px-6 py-8 text-center shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
          >
            <span
              class="mx-auto mb-3 flex h-[46px] w-[46px] items-center justify-center rounded-[14px] bg-primary/5 text-primary dark:bg-primary-dark/50 dark:text-primary"
              aria-hidden="true"
            >
              <svg class="h-6 w-6" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M12 3c.6 3.6 2.4 5.4 6 6-3.6.6-5.4 2.4-6 6-.6-3.6-2.4-5.4-6-6 3.6-.6 5.4-2.4 6-6Z" />
                <path d="M19 15c.3 1.8 1.2 2.7 3 3-1.8.3-2.7 1.2-3 3-.3-1.8-1.2-2.7-3-3 1.8-.3 2.7-1.2 3-3Z" />
              </svg>
            </span>
            <h2 class="text-[17px] font-bold tracking-tight text-gray-900 dark:text-gray-100">
              {{
                failedSources.length
                  ? "工作台部分数据暂时不可用"
                  : `欢迎使用 ${branding.product_name || "NanZi AI Agent"}`
              }}
            </h2>
            <p class="mt-1.5 text-[13px] text-gray-500 dark:text-gray-400">
              {{
                failedSources.length
                  ? "你仍可从当前可用的业务助手继续工作。"
                  : "选择一个业务场景、找一个助手开始，或点击右上角「自定义工作台」添置你的数据指标与实时分享看板。"
              }}
            </p>
            <div class="mt-4 flex flex-wrap justify-center gap-2">
              <button
                type="button"
                class="rounded-lg bg-gray-900 px-3.5 py-1.5 text-[13px] font-semibold text-white hover:bg-gray-800 active:scale-95 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
                @click="openScenarios"
              >
                浏览场景包
              </button>
              <button
                type="button"
                class="rounded-lg border border-gray-200 bg-white px-3.5 py-1.5 text-[13px] font-semibold text-gray-700 hover:border-primary/20 hover:text-primary active:scale-95 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
                @click="openChat"
              >
                打开智能助手
              </button>
            </div>
          </section>

          <WorkbenchScenarios
            :scenarios="payload?.recommended_scenarios || []"
            :agents-available="(payload?.favorite_agents?.length || 0) > 0"
            @open-scenario="openScenario"
            @view-all="openScenarios"
          />
        </template>

        <!-- 方案 A：12 栏自由网格画布 -->
        <WorkbenchCanvas
          :widgets="visibleCanvasWidgets"
          :editing="editing"
          :payload="canvasPayload"
          :feed-items="feedItems"
          :personal-resources="workbenchPersonalResources"
          :quiet-mode="quietMode"
          :report-metrics="reportMetrics"
          :report-metrics-loading="reportMetricsLoading"
          @reorder="reorderWidgets"
          @move="moveWidget"
          @resize="setWidgetSpan"
          @resize-height="setWidgetHeight"
          @remove="removeWidget"
          @configure="openWidgetConfig"
          @update-widget="updateWidget"
          @open-catalog="catalogOpen = true"
          @open-item="openItem"
          @open-tasks="openTasks"
          @feed-view-all="onFeedViewAll"
          @open-resource="openPersonalResource"
          @open-agent="openAgent"
          @open-chat="openChat"
          @open-report="openReportById"
          @refresh-report="(rid) => loadReportMetrics([rid])"
          @refresh-reports="(ids) => loadReportMetrics(ids)"
          @pin-share="pinShareToWorkbench"
          @quick-ask="openQuickAsk"
          @navigate="navigateQuickLink"
        />

        <!-- 当前视图清空时的引导 -->
        <div
          v-if="!activeView.widgets.length && !editing"
          class="rounded-xl border border-dashed border-gray-200 bg-white px-6 py-10 text-center dark:border-gray-700 dark:bg-gray-900/40"
        >
          <p class="text-sm font-semibold text-gray-700 dark:text-gray-200">
            「{{ activeView.name }}」还没有任何组件
          </p>
          <p class="mt-1 text-xs text-gray-400">
            点击自定义工作台，添加固化报表数据卡片、嵌入分享网页或效率组件
          </p>
          <button
            type="button"
            class="mt-3 rounded-lg bg-primary px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="layoutLoading || layoutLoadFailed || enteringEdit"
            @click="enterEditAndOpenCatalog"
          >
            + 添加第一个组件
          </button>
        </div>
      </div>
    </div>

    <ResourceSquarePanel v-if="activeTab === 'square'" ref="squarePanel" />
    <SkillGalleryPanel v-if="activeTab === 'gallery'" ref="galleryPanel" />

    <!-- 组件库抽屉 -->
    <WorkbenchCatalogDrawer
      :visible="catalogOpen"
      @close="catalogOpen = false"
      @select="onSelectCatalogType"
    />

    <!-- 组件属性配置抽屉 -->
    <WorkbenchWidgetConfigDrawer
      :visible="configOpen"
      :widget="configuringWidget"
      :is-new="configuringIsNew"
      :available-resources="workbenchPersonalResources"
      :report-metrics="reportMetrics"
      @close="closeConfigDrawer"
      @save="onSaveWidgetConfig"
      @prefetch-report="(rid) => loadReportMetrics([rid])"
    />

    <!-- 恢复默认布局二次确认弹窗，防止编辑态误点永久清空多视图与待办 -->
    <ConfirmModal
      v-if="resetConfirmOpen"
      title="恢复默认工作台布局"
      message="将清除当前账号下所有自定义视图、数据指标卡、嵌入网页与待办配置，并恢复为系统默认布局，确定继续吗？"
      confirm-text="确认恢复"
      type="danger"
      :loading="layoutSaving"
      initial-focus="cancel"
      @confirm="handleResetLayout"
      @cancel="resetConfirmOpen = false"
    />
    <ConfirmModal
      v-if="deleteConfirmOpen"
      title="删除工作台视图"
      :message="`确定删除视图「${activeView.name}」吗？点击「保存布局」后删除才会生效。`"
      confirm-text="删除此视图"
      type="danger"
      initial-focus="cancel"
      @confirm="confirmDeleteActiveView"
      @cancel="deleteConfirmOpen = false"
    />

    <!-- 新建自定义视图：可视模板中心弹窗 -->
    <WorkbenchNewViewModal
      :visible="newViewModalOpen"
      :existing-names="views.map((v) => v.name)"
      @close="newViewModalOpen = false"
      @create="handleCreateView"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router"
import ConfirmModal from "@/components/ConfirmModal.vue"
import WorkbenchCanvas from "@/components/workbench/WorkbenchCanvas.vue"
import WorkbenchCatalogDrawer from "@/components/workbench/WorkbenchCatalogDrawer.vue"
import WorkbenchNewViewModal from "@/components/workbench/WorkbenchNewViewModal.vue"
import WorkbenchScenarios from "@/components/workbench/WorkbenchScenarios.vue"
import WorkbenchWidgetConfigDrawer from "@/components/workbench/WorkbenchWidgetConfigDrawer.vue"
import ResourceSquarePanel from "@/components/resource-square/ResourceSquarePanel.vue"
import SkillGalleryPanel from "@/components/skill-gallery/SkillGalleryPanel.vue"

import { useWorkbenchHome } from "@/composables/useWorkbenchHome"
import { useWorkbenchLayout } from "@/composables/useWorkbenchLayout"
import { useBranding } from "@/composables/useBranding"
import {
  WORKBENCH_CATALOG,
  WORKBENCH_MAX_VIEWS,
  WORKBENCH_MAX_WIDGETS_PER_VIEW,
  WORKBENCH_PRESET_OPTIONS,
  createDefaultWidget,
  type WorkbenchPresetKey,
} from "@/constants/workbenchCatalog"
import {
  filterWorkbenchPersonalResources,
  isInboxPersonalResource,
  openPortalInboxPanel,
} from "@/constants/personalResources"
import type { FileShareItem } from "@/api/fileShare"
import type {
  WorkbenchAgent,
  WorkbenchHomePayload,
  WorkbenchItem,
  WorkbenchPersonalResource,
  WorkbenchScenario,
  WorkbenchWidget,
  WorkbenchWidgetType,
} from "@/types/workbench"

const router = useRouter()
const route = useRoute()

type WorkbenchTab = "workbench" | "square" | "gallery"

const TAB_QUERY_VALUES: readonly WorkbenchTab[] = ["square", "gallery"]

function tabFromQuery(value: unknown): WorkbenchTab {
  const raw = Array.isArray(value) ? value[0] : value
  return TAB_QUERY_VALUES.includes(raw as WorkbenchTab) ? (raw as WorkbenchTab) : "workbench"
}

const activeTab = ref<WorkbenchTab>(tabFromQuery(route.query.tab))

function switchTab(next: WorkbenchTab) {
  activeTab.value = next
  const query = { ...route.query }
  if (next === "workbench") {
    delete query.tab
    delete query.section
    delete query.status
  } else {
    query.tab = next
    if (next === "gallery") {
      delete query.section
      delete query.status
    }
  }
  router.replace({ query })
}

watch(
  () => route.query.tab,
  (tab) => {
    activeTab.value = tabFromQuery(tab)
  },
)

const { branding } = useBranding()
const { payload, loading, refreshing, error, load, refresh } = useWorkbenchHome()
const {
  layout,
  views,
  activeView,
  loading: layoutLoading,
  saving: layoutSaving,
  error: layoutError,
  editing,
  enteringEdit,
  reportMetrics,
  reportMetricsLoading,
  layoutLoadFailed,
  hasPendingPersist,
  flushPendingPersist,
  loadLayout,
  loadReportMetrics,
  enterEditMode,
  cancelEditMode,
  saveEditMode,
  resetLayoutToDefault,
  switchView,
  createView,
  renameActiveView,
  deleteActiveView,
  applyPresetToActiveView,
  addWidget,
  updateWidget,
  persistLayout,
  removeWidget,
  setWidgetSpan,
  setWidgetHeight,
  reorderWidgets,
  moveWidget,
} = useWorkbenchLayout()

// /home 失败时仍渲染画布：KPI、嵌入网页、便签、番茄钟等卡片不依赖首页聚合数据。
const canvasPayload = computed<WorkbenchHomePayload>(() => payload.value ?? {
  mode: "quiet",
  attention: [],
  latest_results: [],
  resume_items: [],
  recent_tasks: [],
  favorite_agents: [],
  recommended_scenarios: [],
  running_items: [],
  next_scheduled_item: null,
  personal_resources: [],
  source_status: {},
  generated_at: "",
})

const squarePanel = ref<InstanceType<typeof ResourceSquarePanel> | null>(null)
const squareRefreshing = ref(false)
const galleryPanel = ref<InstanceType<typeof SkillGalleryPanel> | null>(null)
const galleryRefreshing = ref(false)

const catalogOpen = ref(false)
const configOpen = ref(false)
const configuringWidget = ref<WorkbenchWidget | null>(null)
const configuringIsNew = ref(false)

const newViewModalOpen = ref(false)
const resetConfirmOpen = ref(false)
const deleteConfirmOpen = ref(false)

const busy = computed(
  () =>
    refreshing.value ||
    loading.value ||
    reportMetricsLoading.value ||
    squareRefreshing.value ||
    galleryRefreshing.value,
)

async function refreshCurrent() {
  if (layoutLoadFailed.value && !editing.value) {
    await loadLayout()
  }
  if (activeTab.value === 'gallery') {
    galleryRefreshing.value = true
    try {
      await Promise.all([refresh(), galleryPanel.value?.reloadAll() ?? Promise.resolve()])
    } finally {
      galleryRefreshing.value = false
    }
    return
  }
  if (activeTab.value !== 'square') {
    await Promise.all([refresh(), loadReportMetrics()])
    return
  }
  squareRefreshing.value = true
  try {
    await Promise.all([refresh(), squarePanel.value?.reloadAll() ?? Promise.resolve()])
  } finally {
    squareRefreshing.value = false
  }
}

const workbenchPersonalResources = computed(() =>
  filterWorkbenchPersonalResources(payload.value?.personal_resources || []),
)
const quietMode = computed(() => payload.value?.mode === "quiet")
const newUserMode = computed(() => payload.value?.mode === "new_user")

/** 新用户未自定义且处于浏览态时，顶部已有欢迎卡与场景包，跳过空的待处理与活动流避免零内容空卡 */
const visibleCanvasWidgets = computed<WorkbenchWidget[]>(() => {
  const list = activeView.value.widgets
  if (!newUserMode.value || layout.value.customized || editing.value) return list
  return list.filter((w) => {
    if (w.type === "feed" && !feedItems.value.length) return false
    if (
      w.type === "attention" &&
      !payload.value?.attention.length &&
      !payload.value?.running_items.length &&
      !payload.value?.next_scheduled_item
    ) {
      return false
    }
    return true
  })
})

const feedItems = computed<WorkbenchItem[]>(() => {
  const data = payload.value
  if (!data) return []
  return [...data.resume_items, ...data.latest_results, ...data.recent_tasks].sort(
    (a, b) => timestampOf(b.occurred_at) - timestampOf(a.occurred_at),
  )
})

function timestampOf(value?: string | null): number {
  if (!value) return 0
  const parsed = new Date(value).getTime()
  return Number.isNaN(parsed) ? 0 : parsed
}

function onFeedViewAll(filter: string) {
  if (filter === "report") {
    openReports()
    return
  }
  if (filter === "task") {
    openMyTasks()
    return
  }
  openChat()
}

const sourceLabels: Record<string, string> = {
  notifications: "通知",
  tasks: "任务",
  reports: "报表",
  conversations: "会话",
  agents: "助手",
  scenarios: "场景",
  running: "运行态",
}
const failedSources = computed(() =>
  Object.entries(payload.value?.source_status || {})
    .filter(([, status]) => status === "error")
    .map(([name]) => sourceLabels[name] || name),
)

const bannerMessage = computed(() => {
  const parts: string[] = []
  if (error.value) parts.push(error.value)
  if (layoutError.value) parts.push(layoutError.value)
  if (failedSources.value.length) {
    parts.push(`部分数据暂时无法获取（${failedSources.value.join("、")}），其他区域仍可正常使用。`)
  }
  return parts.join(" ")
})

// ==================== 自定义工作台交互 ====================

async function enterEditAndOpenCatalog() {
  if (layoutLoading.value || layoutLoadFailed.value) return
  await enterEditMode()
  if (editing.value) catalogOpen.value = true
}

function onSelectCatalogType(type: WorkbenchWidgetType) {
  const meta = WORKBENCH_CATALOG.find((item) => item.type === type)
  const draft = createDefaultWidget(type)
  catalogOpen.value = false
  if (meta?.needsConfig) {
    configuringWidget.value = draft
    configuringIsNew.value = true
    configOpen.value = true
  } else {
    addWidget(draft)
  }
}

function openWidgetConfig(widget: WorkbenchWidget) {
  configuringWidget.value = widget
  configuringIsNew.value = false
  configOpen.value = true
}

function closeConfigDrawer() {
  configOpen.value = false
  configuringWidget.value = null
  configuringIsNew.value = false
}

function onSaveWidgetConfig(nextWidget: WorkbenchWidget) {
  if (configuringIsNew.value) {
    addWidget(nextWidget)
  } else {
    // 非编辑态下直接修改单卡配置时自动持久化
    updateWidget(nextWidget, !editing.value)
  }
  closeConfigDrawer()
}

function onApplyPreset(event: Event) {
  const select = event.target as HTMLSelectElement
  const value = select.value as WorkbenchPresetKey | ""
  if (!value) return
  applyPresetToActiveView(value)
  select.value = ""
}

async function handleSaveLayout() {
  await saveEditMode()
}

async function handleResetLayout() {
  const ok = await resetLayoutToDefault()
  // 成功/失败都关掉确认框：失败信息在页面横幅里，不能继续被弹窗挡住。
  resetConfirmOpen.value = false
  return ok
}

function requestDeleteActiveView() {
  if (views.value.length <= 1) return
  deleteConfirmOpen.value = true
}

function confirmDeleteActiveView() {
  deleteConfirmOpen.value = false
  deleteActiveView()
}

function handleBeforeUnload(event: BeforeUnloadEvent) {
  if (!editing.value && !hasPendingPersist()) return
  event.preventDefault()
  event.returnValue = ""
}

onBeforeRouteLeave(async () => {
  if (editing.value) {
    return window.confirm("正在编辑工作台，离开将丢失未保存的布局修改，确定离开吗？")
  }
  if (hasPendingPersist()) {
    const outcome = await flushPendingPersist()
    if (outcome !== "saved") {
      return window.confirm("工作台最新修改保存失败，仍要离开吗？")
    }
  }
  return true
})

async function pinShareToWorkbench(share: FileShareItem) {
  const widget = createDefaultWidget("embed_web")
  widget.title = share.file_name || "实时分享看板"
  widget.config = {
    source_mode: "share",
    share_id: share.share_id,
    share_name: share.file_name,
    share_kind: share.share_kind || "file",
    content_mode: share.content_mode || "snapshot",
    height: "md",
    hide_chrome: false,
    clean_embed: true,
    url: "",
  }
  const beforeCount = activeView.value.widgets.length
  addWidget(widget)
  if (!editing.value && activeView.value.widgets.length > beforeCount) {
    const outcome = await persistLayout()
    if (outcome === "failed" || outcome === "conflict") removeWidget(widget.id)
  }
}

function openNewViewModal() {
  if (layoutLoading.value || layoutLoadFailed.value || enteringEdit.value) return
  newViewModalOpen.value = true
}

let createViewSubmitting = false
async function handleCreateView(payload: { name: string; preset: WorkbenchPresetKey }) {
  if (createViewSubmitting) return
  createViewSubmitting = true
  newViewModalOpen.value = false
  try {
    await createView(payload.name, payload.preset)
  } finally {
    createViewSubmitting = false
  }
}

// ==================== 路由跳转（完全闭合） ====================

function openPersonalResource(item: WorkbenchPersonalResource) {
  if (item.key === "knowledge" || item.key === "datasets") {
    router.push({
      path: "/dashboard/workbench",
      query: {
        tab: "square",
        section: item.key === "knowledge" ? "knowledge" : "datasets",
        status: "has",
      },
    })
    return
  }
  if (isInboxPersonalResource(item)) {
    openPortalInboxPanel()
    return
  }
  router.push({ path: "/dashboard/personal", query: { tab: item.tab } })
}

function openItem(item: WorkbenchItem) {
  const target = item.target || {}
  if (
    item.action === "open_task_log" ||
    item.action === "open_task" ||
    item.action === "open_task_run"
  ) {
    router.push({
      path: "/dashboard/personal",
      query: {
        tab: "tasks",
        view: item.action === "open_task_run" ? "history" : "tasks",
        ...(target.task_id != null ? { task_id: String(target.task_id) } : {}),
        ...(target.run_id != null ? { run_id: String(target.run_id) } : {}),
        ...(target.trace_id ? { trace_id: String(target.trace_id) } : {}),
      },
    })
  } else if (item.action === "open_digest") {
    router.push({
      path: "/dashboard/chat",
      query: {
        dataset_portal: "1",
        report_id: target.report_id,
        run_id: target.run_id,
        delivery: "1",
      },
    })
  } else if (item.action === "open_report") {
    router.push({
      path: "/dashboard/chat",
      query: {
        dataset_portal: "1",
        report_id: target.report_id,
        run_id: target.run_id,
      },
    })
  } else if (item.action === "open_conversation") {
    router.push({
      path: "/dashboard/chat",
      query: { conversation_id: target.conversation_id },
    })
  }
}

function openReportById(reportId: string, runId?: number) {
  router.push({
    path: "/dashboard/chat",
    query: {
      dataset_portal: "1",
      report_id: reportId,
      ...(runId != null ? { run_id: String(runId) } : {}),
    },
  })
}

function openQuickAsk(prompt: string, agentId?: string) {
  const cleaned = prompt.trim()
  if (!cleaned) return
  // 与 Chat.vue 对齐：通过 portal_question + portal_action=send + new=1 触发新建会话并自动发送
  router.push({
    path: "/dashboard/chat",
    query: {
      new: "1",
      portal_question: cleaned,
      portal_action: "send",
      ...(agentId ? { agent_id: agentId } : {}),
    },
  })
}

function navigateQuickLink(url: string, newTab: boolean) {
  if (newTab || /^https?:\/\//i.test(url) || url.startsWith("/s/") || url.startsWith("/share/")) {
    window.open(url, "_blank", "noopener,noreferrer")
    return
  }
  router.push(url)
}

function openAgent(agent: WorkbenchAgent) {
  if (agent.action === "open_agent") {
    router.push({ path: "/dashboard/chat", query: { agent_id: agent.target.agent_id } })
  }
}

function openScenario(scenario: WorkbenchScenario) {
  if (scenario.action === "open_scenario") {
    router.push({
      path: `/dashboard/scenario-templates/${scenario.target.scenario_id || scenario.id}`,
    })
  }
}

function openTasks() {
  router.push({ path: "/dashboard/personal", query: { tab: "tasks" } })
}

function openMyTasks() {
  router.push({ path: "/dashboard/personal", query: { tab: "tasks", view: "history" } })
}

function openReports() {
  router.push({ path: "/dashboard/chat", query: { dataset_portal: "1" } })
}

function openChat() {
  router.push({ path: "/dashboard/chat" })
}

function openScenarios() {
  router.push({ path: "/dashboard/scenario-templates" })
}

onMounted(() => {
  window.addEventListener("beforeunload", handleBeforeUnload)
  void Promise.all([load(), loadLayout()])
})

onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", handleBeforeUnload)
})
</script>
