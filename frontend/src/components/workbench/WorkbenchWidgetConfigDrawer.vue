<template>
  <Teleport to="body">
    <div
      v-if="visible && draft"
      class="fixed inset-0 z-50 flex justify-end bg-black/35 backdrop-blur-[2px]"
      @click.self="$emit('close')"
    >
      <div
        class="flex h-full w-full max-w-[460px] flex-col bg-white shadow-2xl dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-label="配置工作台组件"
      >
        <div class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div>
            <h2 class="text-base font-bold text-gray-900 dark:text-gray-100">
              {{ isNew ? "配置新组件" : `配置「${draft.title || "组件"}」` }}
            </h2>
            <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
              调整组件标题、宽度与绑定的数据或网页来源
            </p>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800"
            aria-label="关闭配置"
            @click="$emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-xs">
          <!-- 通用：标题与宽度 -->
          <div class="space-y-1.5">
            <label class="block font-semibold text-gray-700 dark:text-gray-200">卡片标题</label>
            <input
              v-model="draft.title"
              type="text"
              maxlength="60"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
              placeholder="输入卡片展示标题"
            />
          </div>

          <div class="space-y-1.5">
            <label class="block font-semibold text-gray-700 dark:text-gray-200">卡片宽度（12 栏网格）</label>
            <select
              v-model.number="draft.span"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
            >
              <option v-for="opt in WORKBENCH_SPAN_OPTIONS" :key="opt.span" :value="opt.span">
                {{ opt.fullLabel }}
              </option>
            </select>
          </div>

          <!-- 1. 嵌入分享网页 / 外部链接 -->
          <template v-if="draft.type === 'embed_web'">
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">嵌入来源方式</label>
              <div class="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  class="rounded-xl border p-2.5 text-left transition-colors"
                  :class="
                    draft.config.source_mode !== 'url'
                      ? 'border-primary bg-primary/5 text-primary'
                      : 'border-gray-200 text-gray-600 dark:border-gray-700 dark:text-gray-300'
                  "
                  @click="draft.config.source_mode = 'share'"
                >
                  <div class="font-semibold">我的文件 / 目录分享</div>
                  <div class="mt-0.5 text-[11px] opacity-80">一键选择 HTML 实时看板</div>
                </button>
                <button
                  type="button"
                  class="rounded-xl border p-2.5 text-left transition-colors"
                  :class="
                    draft.config.source_mode === 'url'
                      ? 'border-primary bg-primary/5 text-primary'
                      : 'border-gray-200 text-gray-600 dark:border-gray-700 dark:text-gray-300'
                  "
                  @click="draft.config.source_mode = 'url'"
                >
                  <div class="font-semibold">粘贴自定义 URL</div>
                  <div class="mt-0.5 text-[11px] opacity-80">支持 /s/... 或 https://</div>
                </button>
              </div>
            </div>

            <div v-if="draft.config.source_mode !== 'url'" class="space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="font-semibold text-gray-700 dark:text-gray-200">选择工作空间分享</label>
                <button
                  type="button"
                  class="text-[11px] text-primary hover:underline"
                  @click="loadShares"
                >
                  {{ sharesLoading ? "加载中…" : "刷新列表" }}
                </button>
              </div>
              <select
                v-model="draft.config.share_id"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                @change="onSelectShare"
              >
                <option value="">-- 请选择有效分享链接 --</option>
                <option v-for="item in activeShares" :key="item.share_id" :value="item.share_id">
                  {{ item.file_name }}（{{ item.share_kind === "directory" ? "目录整站" : "单文件" }} · {{ item.content_mode === "live" ? "实时" : "快照" }}）
                </option>
              </select>
              <p v-if="!sharesLoading && !activeShares.length" class="text-[11px] text-gray-400">
                暂无生效中的文件分享，可先在「工作空间」创建 HTML 文件或目录分享，或切换到右侧「粘贴自定义 URL」。
              </p>
            </div>

            <div v-else class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">网页地址（URL）</label>
              <input
                v-model="draft.config.url"
                type="url"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                placeholder="https://... 或 /s/你的分享ID"
              />
              <p class="text-[11px] text-gray-400">
                仅允许 https://、http:// 或站内 /s/ 分享路径。若对方站点禁止内嵌，将自动展示降级卡片。
              </p>
            </div>

            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">容器高度</label>
              <select
                v-model="draft.config.height"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
              >
                <option value="sm">紧凑（260px）</option>
                <option value="md">标准（380px，推荐）</option>
                <option value="lg">高展（520px，适合完整报表看板）</option>
              </select>
            </div>

            <label class="flex cursor-pointer items-center gap-2">
              <input v-model="draft.config.clean_embed" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              <span class="text-gray-700 dark:text-gray-300">平台分享自动隐藏顶栏（?embed=1 纯净模式）</span>
            </label>
            <label class="flex cursor-pointer items-center gap-2">
              <input v-model="draft.config.hide_chrome" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              <span class="text-gray-700 dark:text-gray-300">隐藏卡片地址副条</span>
            </label>
          </template>

          <!-- 2. 数据指标卡 & 固化报表迷你图 -->
          <template v-else-if="draft.type === 'kpi' || draft.type === 'report_chart'">
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="font-semibold text-gray-700 dark:text-gray-200">绑定固化报表</label>
                <button
                  type="button"
                  class="text-[11px] text-primary hover:underline"
                  @click="loadReports"
                >
                  {{ reportsLoading ? "加载中…" : "刷新列表" }}
                </button>
              </div>
              <select
                v-model="draft.config.report_id"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                @change="onSelectReport"
              >
                <option value="">-- 请选择有权限的固化报表 --</option>
                <option v-for="rpt in reports" :key="rpt.id" :value="rpt.id">
                  {{ rpt.title }}（{{ rpt.data_source }}）
                </option>
              </select>
              <p v-if="!reportsLoading && !reports.length" class="text-[11px] text-gray-400">
                当前暂无可用固化报表，可先在「数据门户」创建并执行一次固化报表。
              </p>
            </div>

            <div v-if="availableColumns.length" class="grid grid-cols-2 gap-2.5">
              <div class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">数值指标列</label>
                <select
                  v-model="draft.config.value_column"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                >
                  <option value="">自动识别首列数值</option>
                  <option v-for="col in availableColumns" :key="col.key" :value="col.key">
                    {{ col.label }} {{ col.numeric ? "(数值)" : "" }}
                  </option>
                </select>
              </div>
              <div v-if="draft.type === 'report_chart'" class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">维度标签列</label>
                <select
                  v-model="draft.config.label_column"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                >
                  <option value="">自动识别维度列</option>
                  <option v-for="col in availableColumns" :key="col.key" :value="col.key">
                    {{ col.label }}
                  </option>
                </select>
              </div>
            </div>

            <template v-if="draft.type === 'kpi'">
              <div class="grid grid-cols-2 gap-2.5">
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">展示样式</label>
                  <select
                    v-model="draft.config.style"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="spark">核心数字 + 趋势折线</option>
                    <option value="progress">核心数字 + 目标进度条</option>
                  </select>
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">取值方式</label>
                  <select
                    v-model="draft.config.aggregation"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="first">首行（最新 / Top1 / 汇总）</option>
                    <option value="last">末行（适合时间正序报表）</option>
                    <option value="sum">全行求和（合计）</option>
                    <option value="avg">全行均值</option>
                  </select>
                </div>
              </div>

              <div class="grid grid-cols-3 gap-2.5">
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">主题色</label>
                  <select
                    v-model="draft.config.accent"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="blue">科技蓝</option>
                    <option value="emerald">翡翠绿</option>
                    <option value="amber">琥珀橙</option>
                    <option value="violet">紫罗兰</option>
                  </select>
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">单位（可选）</label>
                  <input
                    v-model="draft.config.unit"
                    type="text"
                    maxlength="24"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                    placeholder="元 / 单 / %"
                  />
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">目标值</label>
                  <input
                    v-model.number="draft.config.target_value"
                    type="number"
                    min="0"
                    step="any"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                    placeholder="进度条用"
                  />
                </div>
              </div>
            </template>

            <template v-else>
              <div class="grid grid-cols-2 gap-2.5">
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">呈现形式</label>
                  <select
                    v-model="draft.config.chart_type"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="bar">柱状对比图</option>
                    <option value="table">紧凑数据明细表</option>
                  </select>
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">最多展示条数</label>
                  <input
                    v-model.number="draft.config.max_items"
                    type="number"
                    min="3"
                    max="15"
                    class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  />
                </div>
              </div>
            </template>
          </template>

          <!-- 3. 我的资源：勾选子项 -->
          <template v-else-if="draft.type === 'resources'">
            <div class="space-y-2">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">勾选展示的资源项</label>
              <div class="grid grid-cols-2 gap-2">
                <label
                  v-for="res in availableResources"
                  :key="res.key"
                  class="flex cursor-pointer items-center gap-2 rounded-lg border border-gray-200 px-2.5 py-2 dark:border-gray-700"
                >
                  <input
                    type="checkbox"
                    class="h-3.5 w-3.5 accent-primary"
                    :checked="isResourceChecked(res.key)"
                    @change="toggleResourceKey(res.key)"
                  />
                  <span>{{ res.label }}</span>
                </label>
              </div>
            </div>
          </template>

          <!-- 4. AI 快捷提问 -->
          <template v-else-if="draft.type === 'quick_ask'">
            <label class="flex cursor-pointer items-center gap-2">
              <input v-model="draft.config.show_input" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              <span class="text-gray-700 dark:text-gray-300">显示顶部快捷提问输入框</span>
            </label>
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">快捷指令胶囊（每行一条，最多 8 条）</label>
              <textarea
                v-model="promptsText"
                rows="4"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs leading-relaxed outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800"
                placeholder="例如：总结今天的待办和异常任务"
              />
            </div>
          </template>

          <!-- 5. 快捷入口墙 -->
          <template v-else-if="draft.type === 'quick_links'">
            <div class="space-y-2">
              <div class="flex items-center justify-between">
                <label class="font-semibold text-gray-700 dark:text-gray-200">已有入口（{{ (draft.config.links || []).length }}）</label>
              </div>
              <div class="space-y-1.5">
                <div
                  v-for="(lk, idx) in draft.config.links || []"
                  :key="lk.id"
                  class="flex items-center justify-between gap-2 rounded-lg border border-gray-200 px-2.5 py-2 dark:border-gray-700"
                >
                  <div class="min-w-0 flex-1">
                    <div class="truncate font-semibold text-gray-800 dark:text-gray-100">{{ lk.name }}</div>
                    <div class="truncate text-[11px] text-gray-400">{{ lk.url }}</div>
                  </div>
                  <button
                    type="button"
                    class="rounded px-1.5 py-0.5 text-[11px] text-red-500 hover:bg-red-50 dark:hover:bg-red-950/40"
                    @click="removeQuickLink(idx)"
                  >
                    删除
                  </button>
                </div>
              </div>

              <div class="space-y-2 rounded-xl border border-dashed border-gray-200 p-3 dark:border-gray-700">
                <div class="font-semibold text-gray-700 dark:text-gray-200">新增快捷入口</div>
                <input
                  v-model="newLinkName"
                  type="text"
                  maxlength="40"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                  placeholder="名称，如：Q4 复盘文档"
                />
                <input
                  v-model="newLinkUrl"
                  type="text"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                  placeholder="站内路径（/dashboard/... 或 /s/...）或 https://..."
                />
                <input
                  v-model="newLinkSub"
                  type="text"
                  maxlength="60"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                  placeholder="副标题说明（可选）"
                />
                <button
                  type="button"
                  class="rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-gray-800 disabled:opacity-40 dark:bg-gray-100 dark:text-gray-900"
                  :disabled="!newLinkName.trim() || !newLinkUrl.trim()"
                  @click="appendQuickLink"
                >
                  + 添加到入口列表
                </button>
              </div>
            </div>
          </template>

          <p v-if="formError" class="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-600 dark:bg-red-950/40 dark:text-red-300">
            {{ formError }}
          </p>
        </div>

        <div class="flex items-center justify-end gap-2 border-t border-gray-200 bg-gray-50 px-5 py-3 dark:border-gray-800 dark:bg-gray-900/70">
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            @click="$emit('close')"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-lg bg-primary px-4 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover"
            @click="submit"
          >
            {{ isNew ? "添加到工作台" : "应用配置" }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { listFileShares, type FileShareItem } from "@/api/fileShare"
import {
  WORKBENCH_MAX_QUICK_LINKS,
  WORKBENCH_SPAN_OPTIONS,
} from "@/constants/workbenchCatalog"
import type {
  WorkbenchPersonalResource,
  WorkbenchReportMetricSnapshot,
  WorkbenchWidget,
} from "@/types/workbench"

interface SavedReportOption {
  id: string
  title: string
  data_source: string
}

const props = defineProps<{
  visible: boolean
  widget: WorkbenchWidget | null
  isNew?: boolean
  availableResources: WorkbenchPersonalResource[]
  reportMetrics: Record<string, WorkbenchReportMetricSnapshot>
}>()

const emit = defineEmits<{
  (e: "close"): void
  (e: "save", widget: WorkbenchWidget): void
  (e: "prefetch-report", reportId: string): void
}>()

const draft = ref<WorkbenchWidget | null>(null)
const formError = ref("")

const reports = ref<SavedReportOption[]>([])
const reportsLoading = ref(false)
const shares = ref<FileShareItem[]>([])
const sharesLoading = ref(false)

const promptsText = ref("")
const newLinkName = ref("")
const newLinkUrl = ref("")
const newLinkSub = ref("")
const lastAutoTitle = ref("")

const activeShares = computed(() => shares.value.filter((item) => item.status === "active"))

const availableColumns = computed(() => {
  const rid = draft.value?.config?.report_id
  if (!rid) return []
  return props.reportMetrics[rid]?.columns || []
})

async function loadReports() {
  reportsLoading.value = true
  try {
    const res = await axios.get("/api/portal/saved-reports", { params: { scope: "all" } })
    reports.value = (res.data?.data || []) as SavedReportOption[]
  } catch {
    reports.value = []
  } finally {
    reportsLoading.value = false
  }
}

async function loadShares() {
  sharesLoading.value = true
  try {
    const res = await listFileShares({ include_revoked: false })
    shares.value = res.items || []
  } catch {
    shares.value = []
  } finally {
    sharesLoading.value = false
  }
}

watch(
  () => [props.visible, props.widget] as const,
  ([visible, widget]) => {
    formError.value = ""
    if (!visible || !widget) {
      draft.value = null
      return
    }
    const copy: WorkbenchWidget = JSON.parse(JSON.stringify(widget))
    copy.config = copy.config || {}
    lastAutoTitle.value = copy.config.share_name || copy.config.report_title || ""
    if (copy.type === "embed_web") {
      copy.config.source_mode = copy.config.source_mode || (copy.config.share_id ? "share" : "url")
      copy.config.height = copy.config.height || "md"
      if (copy.config.clean_embed === undefined) copy.config.clean_embed = true
      void loadShares()
    } else if (copy.type === "kpi" || copy.type === "report_chart") {
      if (copy.type === "kpi" && !copy.config.aggregation) {
        copy.config.aggregation = "first"
      }
      void loadReports()
      if (copy.config.report_id) emit("prefetch-report", copy.config.report_id)
    } else if (copy.type === "quick_ask") {
      if (copy.config.show_input === undefined) copy.config.show_input = true
      promptsText.value = (copy.config.prompts || []).join("\n")
    } else if (copy.type === "quick_links") {
      copy.config.links = copy.config.links || []
      newLinkName.value = ""
      newLinkUrl.value = ""
      newLinkSub.value = ""
    }
    draft.value = copy
  },
  { immediate: true },
)

function shouldAutoSyncTitle(currentTitle: string, defaults: string[]): boolean {
  const trimmed = currentTitle.trim()
  if (!trimmed) return true
  if (lastAutoTitle.value && trimmed === lastAutoTitle.value) return true
  return defaults.some((d) => trimmed === d || trimmed.startsWith(d))
}

function onSelectShare() {
  if (!draft.value) return
  const found = activeShares.value.find((s) => s.share_id === draft.value?.config.share_id)
  if (found) {
    draft.value.config.share_name = found.file_name
    draft.value.config.share_kind = found.share_kind || "file"
    draft.value.config.content_mode = found.content_mode || "snapshot"
    if (shouldAutoSyncTitle(draft.value.title, ["实时分享看板", "嵌入分享网页"])) {
      draft.value.title = found.file_name
    }
    lastAutoTitle.value = found.file_name
  }
}

function onSelectReport() {
  if (!draft.value) return
  const rid = draft.value.config.report_id
  // 切换报表时清空上一张表的列绑定，避免残留失效列名
  draft.value.config.value_column = ""
  draft.value.config.label_column = ""
  if (!rid) return
  const found = reports.value.find((r) => r.id === rid)
  if (found) {
    draft.value.config.report_title = found.title
    if (shouldAutoSyncTitle(draft.value.title, ["核心", "报表趋势概览", "固化报表"])) {
      draft.value.title = found.title
    }
    lastAutoTitle.value = found.title
  }
  emit("prefetch-report", rid)
}

function isResourceChecked(key: string): boolean {
  const keys = draft.value?.config?.visible_keys
  if (!keys || !keys.length) return true
  return keys.includes(key)
}

function toggleResourceKey(key: string) {
  if (!draft.value) return
  const current = draft.value.config.visible_keys?.length
    ? [...draft.value.config.visible_keys]
    : props.availableResources.map((r) => r.key)
  const exists = current.includes(key)
  const next = exists ? current.filter((k) => k !== key) : [...current, key]
  if (!next.length) return
  draft.value.config.visible_keys = next
}

function appendQuickLink(): boolean {
  if (!draft.value) return false
  const name = newLinkName.value.trim()
  const url = newLinkUrl.value.trim()
  if (!name || !url) return false
  const links = [...(draft.value.config.links || [])]
  if (links.length >= WORKBENCH_MAX_QUICK_LINKS) {
    formError.value = `单个快捷入口卡片最多添加 ${WORKBENCH_MAX_QUICK_LINKS} 条链接`
    return false
  }
  if (!/^(\/dashboard\/|\/s\/|\/share\/|https?:\/\/)/i.test(url)) {
    formError.value = "快捷入口仅支持站内路径（/dashboard/...、/s/...）或 https:// / http:// 地址"
    return false
  }
  formError.value = ""
  links.push({
    id: `lk-${Date.now().toString(36)}`,
    name,
    subtitle: newLinkSub.value.trim(),
    url,
    icon: "link",
    open_in_new_tab: /^https?:\/\//i.test(url),
  })
  draft.value.config.links = links
  newLinkName.value = ""
  newLinkUrl.value = ""
  newLinkSub.value = ""
  return true
}

function removeQuickLink(index: number) {
  if (!draft.value?.config.links) return
  draft.value.config.links = draft.value.config.links.filter((_, idx) => idx !== index)
}

function submit() {
  if (!draft.value) return
  formError.value = ""

  if (draft.value.type === "embed_web") {
    if (draft.value.config.source_mode === "url") {
      const rawUrl = (draft.value.config.url || "").trim()
      if (rawUrl && !/^(\/s\/|\/share\/|https?:\/\/)/i.test(rawUrl)) {
        formError.value = "嵌入网页仅支持 https://、http:// 或站内 /s/ 分享路径"
        return
      }
      if (rawUrl && /^https?:\/\//i.test(rawUrl)) {
        try {
          const parsed = new URL(rawUrl)
          if (
            parsed.origin === window.location.origin &&
            !(parsed.pathname.startsWith("/s/") || parsed.pathname.startsWith("/share/"))
          ) {
            formError.value = "为避免页面循环嵌套，本站域名下仅支持嵌入 /s/ 分享链接"
            return
          }
        } catch {
          formError.value = "请输入格式正确的网页地址"
          return
        }
      }
      draft.value.config.share_id = ""
    } else {
      draft.value.config.url = ""
    }
  }

  if (draft.value.type === "kpi") {
    const rawTarget = draft.value.config.target_value as unknown
    if (rawTarget === "" || rawTarget === null || rawTarget === undefined) {
      draft.value.config.target_value = null
    } else {
      const num = Number(rawTarget)
      draft.value.config.target_value = Number.isFinite(num) && num > 0 ? num : null
    }
  }

  if (draft.value.type === "report_chart") {
    const num = Number(draft.value.config.max_items)
    draft.value.config.max_items = Number.isFinite(num) ? Math.max(3, Math.min(15, Math.round(num))) : 7
  }

  if (draft.value.type === "quick_ask") {
    draft.value.config.prompts = promptsText.value
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean)
      .slice(0, 8)
  }

  if (draft.value.type === "quick_links") {
    const hasName = Boolean(newLinkName.value.trim())
    const hasUrl = Boolean(newLinkUrl.value.trim())
    if (hasName && hasUrl) {
      // 用户填完名称与地址直接点「应用配置」时自动并入，不丢弃输入
      if (!appendQuickLink()) return
    } else if (hasName || hasUrl) {
      formError.value = "请补全快捷入口的名称和地址，或清空后再保存"
      return
    }
  }

  emit("save", draft.value)
}

function onDrawerKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && props.visible) {
    emit("close")
  }
}

onMounted(() => window.addEventListener("keydown", onDrawerKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", onDrawerKeydown))
</script>
