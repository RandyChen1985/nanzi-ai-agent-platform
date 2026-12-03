<template>
  <div class="space-y-4 sm:space-y-5">
    <!-- 精简 1 行口径条，可展开详情，避免移动端霸占首屏 -->
    <div class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50/75 px-3.5 py-2.5 text-xs leading-relaxed text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-100">
      <span class="min-w-0 flex-1">
        生图 / 改图统计<strong>不并入</strong>大模型 Token 与月度额度；上游未返回 usage 的调用单独计数，<strong>不按 0 计算</strong>。
      </span>
      <button
        type="button"
        class="shrink-0 whitespace-nowrap font-semibold text-amber-800 hover:underline dark:text-amber-300"
        @click="noticeExpanded = !noticeExpanded"
      >
        {{ noticeExpanded ? '收起说明' : '口径说明 ⓘ' }}
      </button>
      <div
        v-if="noticeExpanded"
        class="w-full border-t border-dashed border-amber-300/70 pt-2 text-[11.5px] text-amber-800/90 dark:border-amber-500/30 dark:text-amber-200/90"
      >
        数据源取自执行轨迹的 <span class="font-mono">meta_info.image_usage</span>，上游折算 Token 按网关原样累加（非人民币金额）；页面汇总与 CSV 导出共用后端同一聚合口径。
      </div>
    </div>

    <!-- 首屏加载态：不能落到「暂无数据」分支 -->
    <div
      v-if="loading && !loaded"
      class="rounded-2xl border border-[#e5e9f0] bg-white px-4 py-16 text-center text-sm text-gray-400 shadow-sm dark:border-slate-800 dark:bg-slate-900 dark:text-slate-500"
    >
      加载中…
    </div>

    <template v-else>
      <!-- 汇总脉搏带：琥珀主角卡 + 3 张紧凑指标卡，防折行 -->
      <div class="grid grid-cols-2 gap-3 xl:grid-cols-[minmax(290px,1.85fr)_repeat(3,minmax(0,1fr))]">
        <div
          class="img-hero relative col-span-2 flex min-w-0 flex-col justify-between gap-2.5 overflow-hidden rounded-[14px] border border-amber-200/90 bg-gradient-to-br from-[#fffcf2] to-white px-4 py-3.5 pl-[18px] shadow-sm dark:border-amber-500/30 dark:from-[#231d12] dark:to-[#111827] xl:col-span-1"
        >
          <div class="flex min-w-0 items-center justify-between gap-2">
            <span class="truncate whitespace-nowrap text-xs font-semibold text-gray-500 dark:text-slate-400">出图张数</span>
            <span
              class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums"
              :class="
                summary.failed > 0
                  ? 'bg-amber-100/80 text-amber-800 dark:bg-amber-500/20 dark:text-amber-300'
                  : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
              "
            >
              {{ summary.requested > 0 ? `成图率 ${successRateText}%` : '暂无请求' }}
            </span>
          </div>

          <div class="flex min-w-0 items-end justify-between gap-2.5">
            <div class="shrink-0 whitespace-nowrap text-[31px] font-bold leading-none tracking-tight text-gray-900 tabular-nums dark:text-slate-100 sm:text-[34px]">
              {{ summary.images }}<span class="ml-1 text-sm font-semibold text-gray-400 dark:text-slate-400">张</span>
            </div>
            <div class="shrink-0 whitespace-nowrap text-right text-[11.5px] leading-relaxed text-gray-400 tabular-nums dark:text-slate-400">
              <div>请求 <strong class="font-semibold text-gray-700 dark:text-slate-200">{{ summary.requested }}</strong> 张</div>
              <div>
                失败
                <strong
                  class="font-semibold"
                  :class="summary.failed > 0 ? 'text-rose-600 dark:text-rose-400' : 'text-gray-700 dark:text-slate-200'"
                >{{ summary.failed }}</strong>
                张
              </div>
            </div>
          </div>

          <div class="flex h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
            <span class="h-full bg-amber-500 transition-all duration-300" :style="{ width: `${successRateNum}%` }"></span>
            <span v-if="summary.failed > 0" class="h-full bg-rose-400 transition-all duration-300" :style="{ width: `${Math.max(0, 100 - successRateNum)}%` }"></span>
          </div>
        </div>

        <div class="img-mini">
          <span class="img-mini-label">上游折算 Token</span>
          <div class="img-mini-val" :title="formatTokenFull(summary.upstream_tokens)">
            {{ formatTokenCompact(summary.upstream_tokens) }}
          </div>
          <div class="img-mini-foot">
            <span class="truncate">按网关 usage 原样累加，非金额</span>
          </div>
          <p v-if="summary.tokens_missing_calls > 0" class="truncate text-[11px] font-semibold text-amber-700 dark:text-amber-300">
            上游未返回：{{ summary.tokens_missing_calls }} 次调用
          </p>
        </div>

        <div class="img-mini">
          <span class="img-mini-label">工具调用次数</span>
          <div class="img-mini-val">
            {{ summary.calls }}<span class="ml-0.5 text-xs font-semibold text-gray-400">次</span>
          </div>
          <div class="img-mini-foot">
            <span>生图 + 改图合计</span>
          </div>
        </div>

        <div class="img-mini col-span-2 xl:col-span-1">
          <span class="img-mini-label">平均单次耗时</span>
          <div class="img-mini-val">{{ formatElapsed(summary.avg_elapsed_ms) }}</div>
          <div class="img-mini-foot">
            <span>含上游生成与回传</span>
          </div>
        </div>
      </div>

      <!-- 按天趋势 -->
      <div class="img-card">
        <div class="img-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h2 class="img-card-title">按天出图</h2>
            <span class="hidden shrink-0 whitespace-nowrap rounded-full bg-amber-50 px-2 py-0.5 text-[10.5px] font-semibold text-amber-700 tabular-nums dark:bg-amber-500/15 dark:text-amber-300 sm:inline-flex">
              {{ rangeLabel }}
            </span>
          </div>
          <div class="flex items-center gap-3 text-[11.5px] text-gray-500 dark:text-slate-400">
            <span class="inline-flex items-center gap-1.5"><span class="h-2 w-2 rounded-full bg-amber-500"></span>成功</span>
            <span class="inline-flex items-center gap-1.5"><span class="h-2 w-2 rounded-full bg-rose-300"></span>失败</span>
          </div>
        </div>
        <div class="p-4 sm:p-5">
          <div class="relative flex h-56 w-full items-center justify-center sm:h-72">
            <div v-if="loading" class="text-sm text-gray-400 dark:text-slate-500">加载中…</div>
            <div v-else-if="!hasTrend" class="text-sm text-gray-400 dark:text-slate-500">暂无图片用量记录</div>
            <v-chart v-else class="h-full w-full" :option="trendChartOption" autoresize />
          </div>
        </div>
      </div>

      <!-- 明细 -->
      <div class="img-card">
        <div class="img-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h2 class="img-card-title">用量明细</h2>
            <span class="shrink-0 whitespace-nowrap rounded-full bg-slate-100 px-2 py-0.5 text-[10.5px] font-semibold text-gray-500 dark:bg-slate-800 dark:text-slate-400">
              按{{ groupBy === 'user' ? '用户' : '智能体' }}聚合
            </span>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <div class="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs font-semibold dark:bg-slate-800">
              <button
                type="button"
                class="whitespace-nowrap rounded-md px-2.5 py-1 transition-all"
                :class="
                  groupBy === 'agent'
                    ? 'bg-white text-gray-900 shadow-xs dark:bg-slate-900 dark:text-slate-100'
                    : 'text-gray-500 hover:text-gray-800 dark:text-slate-400 dark:hover:text-slate-200'
                "
                @click="setGroupBy('agent')"
              >
                按智能体
              </button>
              <!-- 后端对普通用户的 group_by=user 直接 400，前端就不该给出这个选项 -->
              <button
                v-if="isAdmin"
                type="button"
                class="whitespace-nowrap rounded-md px-2.5 py-1 transition-all"
                :class="
                  groupBy === 'user'
                    ? 'bg-white text-gray-900 shadow-xs dark:bg-slate-900 dark:text-slate-100'
                    : 'text-gray-500 hover:text-gray-800 dark:text-slate-400 dark:hover:text-slate-200'
                "
                @click="setGroupBy('user')"
              >
                按用户
              </button>
            </div>

            <button
              type="button"
              class="inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg border border-gray-200 bg-white px-3 text-xs font-semibold text-gray-700 shadow-xs transition-all hover:border-amber-400/60 hover:text-amber-700 active:scale-95 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
              :disabled="exporting"
              @click="exportCsv"
            >
              <svg class="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 3v12m0 0l-4-4m4 4l4-4M4 19h16" />
              </svg>
              {{ exporting ? '导出中…' : '导出 CSV' }}
            </button>
          </div>
        </div>

        <div class="p-4 pt-3 sm:p-5 sm:pt-3">
          <div v-if="loading" class="py-10 text-center text-sm text-gray-400 dark:text-slate-500">加载中…</div>
          <div v-else-if="!hasRows" class="py-10 text-center text-sm text-gray-400 dark:text-slate-500">暂无图片用量明细</div>
          <template v-else>
            <!-- 桌面宽表 -->
            <div class="hidden overflow-x-auto md:block">
              <table class="w-full min-w-[600px] border-collapse text-sm">
                <thead>
                  <tr class="border-b border-gray-100 text-[11px] font-semibold text-gray-400 whitespace-nowrap dark:border-slate-800 dark:text-slate-400">
                    <th class="pb-2.5 pr-3.5 text-left">{{ groupBy === 'user' ? '账号' : '智能体' }}</th>
                    <th class="pb-2.5 pr-3.5 text-right">出图 / 请求</th>
                    <th class="pb-2.5 pr-3.5 text-right">上游 Token</th>
                    <th class="pb-2.5 pr-3.5 text-right">调用</th>
                    <th class="pb-2.5 pr-3.5 text-right">平均耗时</th>
                    <th class="pb-2.5 text-right">最近一次</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-50 text-[12.5px] text-gray-700 dark:divide-slate-800/80 dark:text-slate-300">
                  <tr
                    v-for="row in groups"
                    :key="row.key"
                    class="transition-colors hover:bg-slate-50/80 dark:hover:bg-slate-800/50"
                  >
                    <td class="max-w-[14rem] truncate py-2.5 pr-3.5 font-semibold text-gray-900 dark:text-slate-100" :title="row.label">
                      {{ row.label }}
                    </td>
                    <td class="py-2.5 pr-3.5 text-right tabular-nums">
                      <span class="font-semibold text-gray-900 dark:text-slate-100">{{ row.images }}</span>
                      <span class="text-gray-400 dark:text-slate-400"> / {{ row.requested }}</span>
                      <span v-if="row.failed > 0" class="ml-1.5 text-xs font-semibold text-rose-600 dark:text-rose-400">失败 {{ row.failed }}</span>
                    </td>
                    <td class="py-2.5 pr-3.5 text-right tabular-nums">
                      <span v-if="row.upstream_tokens > 0" :title="formatTokenFull(row.upstream_tokens)">
                        {{ formatTokenCompact(row.upstream_tokens) }}
                      </span>
                      <span v-else-if="row.tokens_missing_calls > 0" class="text-xs font-semibold text-amber-600 dark:text-amber-300">
                        上游未返回
                      </span>
                      <span v-else class="text-gray-300 dark:text-slate-600">-</span>
                    </td>
                    <td class="py-2.5 pr-3.5 text-right tabular-nums">
                      {{ row.calls }}
                      <span v-if="row.tokens_missing_calls > 0" class="ml-1 text-[11px] text-amber-600 dark:text-amber-300">
                        （{{ row.tokens_missing_calls }} 次无用量）
                      </span>
                    </td>
                    <td class="py-2.5 pr-3.5 text-right text-gray-500 tabular-nums dark:text-slate-400">{{ formatElapsed(row.avg_elapsed_ms) }}</td>
                    <td class="whitespace-nowrap py-2.5 text-right text-gray-500 tabular-nums dark:text-slate-400">
                      {{ formatStamp(row.last_at) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <!-- 移动端卡片流 -->
            <div class="flex flex-col gap-2.5 md:hidden">
              <div
                v-for="row in groups"
                :key="row.key"
                class="flex flex-col gap-2 rounded-xl border border-gray-100 bg-slate-50/70 p-3 dark:border-slate-800 dark:bg-slate-800/40"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="truncate text-[13px] font-semibold text-gray-900 dark:text-slate-100">{{ row.label }}</span>
                  <span class="inline-flex shrink-0 whitespace-nowrap rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700 tabular-nums dark:bg-amber-500/15 dark:text-amber-300">
                    {{ row.images }} / {{ row.requested }} 张
                  </span>
                </div>
                <div class="grid grid-cols-3 gap-2 text-[11px] text-gray-400 tabular-nums dark:text-slate-400">
                  <div>
                    <div>上游 Token</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-gray-800 dark:text-slate-100">
                      <template v-if="row.upstream_tokens > 0">{{ formatTokenCompact(row.upstream_tokens) }}</template>
                      <span v-else-if="row.tokens_missing_calls > 0" class="text-amber-600 dark:text-amber-300">未返回</span>
                      <template v-else>-</template>
                    </div>
                  </div>
                  <div>
                    <div>调用 / 均耗</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-gray-800 dark:text-slate-100">{{ row.calls }} · {{ formatElapsed(row.avg_elapsed_ms) }}</div>
                  </div>
                  <div>
                    <div>最近一次</div>
                    <div class="mt-0.5 text-[12px] font-medium text-gray-700 dark:text-slate-300">{{ formatStamp(row.last_at) }}</div>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import axios from "@/utils/axios";
import { useToast } from "@/composables/useToast";
import { formatTokenCompact, formatTokenFull } from "@/utils/tokenFormat";
import VChart from "vue-echarts";
import { use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";

use([CanvasRenderer, BarChart, GridComponent, TooltipComponent]);

const API_BASE = "";
const ENDPOINT = "/api/portal/dashboard/token-stats/image-usage";

const props = defineProps<{
  /** 与「大模型 Token」Tab 共用的同一个区间：切 Tab 不能重置日期 */
  dateRange: { start: string; end: string };
  rangeLabel: string;
  /** 页头「刷新」按钮递增这个计数，两个 Tab 一起重取 */
  refreshTick: number;
  isAdmin: boolean;
}>();

const { showToast } = useToast();

type ImageUsageSummary = {
  images: number;
  requested: number;
  failed: number;
  calls: number;
  upstream_tokens: number;
  tokens_missing_calls: number;
  avg_elapsed_ms: number;
  last_at?: string | null;
};

type ImageUsageTrend = {
  date: string;
  images: number;
  failed: number;
};

type ImageUsageGroup = ImageUsageSummary & {
  key: string;
  label: string;
};

const emptySummary = (): ImageUsageSummary => ({
  images: 0,
  requested: 0,
  failed: 0,
  calls: 0,
  upstream_tokens: 0,
  tokens_missing_calls: 0,
  avg_elapsed_ms: 0,
  last_at: null,
});

const loading = ref(false);
/** 首屏是否已经成功取过一次：用来把「加载中」和「确实没有」分开 */
const loaded = ref(false);
const exporting = ref(false);
const noticeExpanded = ref(false);
const groupBy = ref<"agent" | "user">("agent");
const summary = ref<ImageUsageSummary>(emptySummary());
const trends = ref<ImageUsageTrend[]>([]);
const groups = ref<ImageUsageGroup[]>([]);

const hasRows = computed(() => groups.value.length > 0);
const hasTrend = computed(() => trends.value.length > 0);

const successRateNum = computed(() => {
  if (summary.value.requested <= 0) return 0;
  return Math.min(100, Math.max(0, (summary.value.images / summary.value.requested) * 100));
});
const successRateText = computed(() => successRateNum.value.toFixed(1));

// 连点时段/刷新时先发的请求可能后到，按版本号丢弃，避免旧区间覆盖新区间
let requestVersion = 0;

const queryParams = () => ({
  start_date: props.dateRange.start,
  end_date: props.dateRange.end,
  group_by: groupBy.value,
});

const fetchData = async () => {
  const version = ++requestVersion;
  loading.value = true;
  try {
    const res = await axios.get(`${API_BASE}${ENDPOINT}`, { params: queryParams() });
    if (version !== requestVersion) return;
    const data = res.data ?? {};
    summary.value = { ...emptySummary(), ...(data.summary ?? {}) };
    trends.value = data.trends ?? [];
    groups.value = data.groups ?? [];
    loaded.value = true;
  } catch (error) {
    if (version !== requestVersion) return;
    summary.value = emptySummary();
    trends.value = [];
    groups.value = [];
    console.error("Failed to load image usage stats:", error);
    showToast("加载图片用量失败，请稍后重试", "error");
  } finally {
    if (version === requestVersion) loading.value = false;
  }
};

const setGroupBy = (next: "agent" | "user") => {
  if (groupBy.value === next) return;
  groupBy.value = next;
  fetchData();
};

watch(
  () => [props.dateRange.start, props.dateRange.end, props.refreshTick],
  () => fetchData(),
  { immediate: true },
);

const trendChartOption = computed(() => ({
  animationDuration: 350,
  tooltip: {
    trigger: "axis",
    backgroundColor: "rgba(255,255,255,.96)",
    borderColor: "#e5e9f0",
    borderWidth: 1,
    textStyle: { fontSize: 12, color: "#334155" },
  },
  grid: { left: 8, right: 12, top: 14, bottom: 18, containLabel: true },
  xAxis: {
    type: "category",
    data: trends.value.map((row) => (row.date || "").slice(5)),
    axisLine: { lineStyle: { color: "#e5e9f0" } },
    axisTick: { show: false },
    axisLabel: { color: "#94a3b8", fontSize: 10.5 },
  },
  yAxis: {
    type: "value",
    minInterval: 1,
    splitLine: { lineStyle: { type: "dashed", color: "#edf2f7" } },
    axisLabel: { color: "#94a3b8", fontSize: 10 },
  },
  series: [
    {
      name: "成功",
      type: "bar",
      stack: "image",
      barMaxWidth: 24,
      itemStyle: { color: "#f59e0b", borderRadius: [3, 3, 0, 0] },
      data: trends.value.map((row) => row.images ?? 0),
    },
    {
      name: "失败",
      type: "bar",
      stack: "image",
      barMaxWidth: 24,
      itemStyle: { color: "#fca5a5" },
      data: trends.value.map((row) => row.failed ?? 0),
    },
  ],
}));

const formatElapsed = (ms?: number | null): string => {
  const value = Number(ms || 0);
  if (!value) return "-";
  return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${Math.round(value)}ms`;
};

const formatStamp = (iso?: string | null): string => {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

const exportCsv = async () => {
  exporting.value = true;
  try {
    const res = await axios.get(`${API_BASE}${ENDPOINT}/export`, {
      params: queryParams(),
      responseType: "blob",
    });
    const blob = new Blob([res.data], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `image-usage-${props.dateRange.start}_${props.dateRange.end}.csv`;
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
    URL.revokeObjectURL(url);
  } catch (error) {
    console.error("Failed to export image usage:", error);
    showToast("导出失败，请稍后重试", "error");
  } finally {
    exporting.value = false;
  }
};
</script>

<style scoped>
.img-hero::before {
  content: "";
  position: absolute;
  left: 0;
  top: 13px;
  bottom: 13px;
  width: 3.5px;
  border-radius: 0 3px 3px 0;
  background: #d97706;
}
.img-mini {
  @apply flex min-w-0 flex-col justify-between gap-2 rounded-[14px] border border-[#e5e9f0] bg-white px-3.5 py-3 shadow-sm dark:border-slate-800 dark:bg-slate-900;
}
.img-mini-label {
  @apply truncate whitespace-nowrap text-xs font-semibold text-gray-500 dark:text-slate-400;
}
.img-mini-val {
  @apply whitespace-nowrap text-[21px] font-bold leading-tight tracking-tight text-gray-900 tabular-nums dark:text-slate-100 sm:text-[23px];
}
.img-mini-foot {
  @apply flex min-w-0 items-center justify-between gap-1.5 whitespace-nowrap text-[11px] text-gray-400 dark:text-slate-400;
}
.img-card {
  @apply overflow-hidden rounded-2xl border border-[#e5e9f0] bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900;
}
.img-card-head {
  @apply flex flex-wrap items-center justify-between gap-2.5 border-b border-gray-100 px-4 py-3 dark:border-slate-800 sm:px-5;
}
.img-card-title {
  @apply truncate text-sm font-bold text-gray-900 dark:text-slate-100;
}
</style>
