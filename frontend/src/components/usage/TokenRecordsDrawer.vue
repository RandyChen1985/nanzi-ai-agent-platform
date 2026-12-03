<template>
  <Teleport to="body">
    <transition name="ts-drawer-fade">
      <div
        v-if="open"
        class="fixed inset-0 z-[120] flex justify-end bg-slate-900/45 backdrop-blur-[1px]"
        role="dialog"
        aria-modal="true"
        :aria-label="drawerTitle"
        @click.self="emit('close')"
      >
        <div class="flex h-full w-full max-w-[480px] flex-col border-l border-gray-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900">
          <!-- Header -->
          <div class="flex items-center justify-between gap-3 border-b border-gray-100 px-5 py-4 dark:border-slate-800">
            <div class="min-w-0">
              <h3 class="truncate text-sm font-bold text-gray-900 dark:text-slate-100">{{ drawerTitle }}</h3>
              <p class="mt-0.5 truncate text-[11.5px] text-gray-400 tabular-nums dark:text-slate-400">
                区间：{{ rangeLabel }} · 共 {{ total.toLocaleString() }} 条记录
              </p>
            </div>
            <button
              type="button"
              class="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100"
              aria-label="关闭明细抽屉"
              @click="emit('close')"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <!-- 智能体筛选提示条 -->
          <div
            v-if="activeAgentFilter"
            class="flex items-center justify-between gap-2 border-b border-gray-100 bg-primary/5 px-5 py-2 text-xs text-primary dark:border-slate-800 dark:bg-primary/15 dark:text-primary-bright"
          >
            <span class="truncate">已聚焦智能体：<strong>{{ activeAgentFilter }}</strong></span>
            <button
              type="button"
              class="shrink-0 whitespace-nowrap font-semibold hover:underline"
              @click="activeAgentFilter = ''"
            >
              查看全部
            </button>
          </div>

          <!-- Body -->
          <div class="flex-1 space-y-2.5 overflow-y-auto px-5 py-4">
            <div v-if="loading && records.length === 0" class="py-14 text-center text-xs text-gray-400 dark:text-slate-500">
              加载消耗明细中…
            </div>
            <div v-else-if="displayedRecords.length === 0" class="py-14 text-center text-xs text-gray-400 dark:text-slate-500">
              {{ activeAgentFilter ? '当前页暂无该智能体的消耗明细，可加载更多或查看全部' : '该区间暂无逐条消耗记录' }}
            </div>
            <template v-else>
              <div
                v-for="item in displayedRecords"
                :key="item.id"
                class="rounded-xl border border-gray-100 bg-slate-50/70 p-3 text-xs dark:border-slate-800 dark:bg-slate-800/40"
              >
                <div class="flex items-center justify-between gap-2">
                  <div class="flex min-w-0 items-center gap-1.5">
                    <span class="truncate font-semibold text-gray-900 dark:text-slate-100" :title="item.agent_name">
                      {{ item.agent_name || item.agent_id || '未知智能体' }}
                    </span>
                    <span
                      class="inline-flex shrink-0 whitespace-nowrap rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
                      :class="
                        item.status === 'success'
                          ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
                          : 'bg-red-50 text-red-700 dark:bg-red-500/15 dark:text-red-300'
                      "
                    >
                      {{ item.status === 'success' ? '成功' : item.status || '异常' }}
                    </span>
                  </div>
                  <span class="shrink-0 whitespace-nowrap text-[11px] text-gray-400 tabular-nums dark:text-slate-400">
                    {{ formatStamp(item.created_at) }}
                  </span>
                </div>

                <div v-if="item.model_id" class="mt-1 truncate font-mono text-[11px] text-gray-400 dark:text-slate-400">
                  {{ item.model_id }}
                </div>

                <div class="mt-2 flex items-center justify-between gap-2 border-t border-dashed border-gray-200/80 pt-2 tabular-nums dark:border-slate-700">
                  <div class="flex items-center gap-2.5 text-[11.5px]">
                    <span class="text-primary dark:text-primary-bright" :title="formatTokenFull(item.prompt_tokens)">
                      入 <strong>{{ formatTokenCompact(item.prompt_tokens) }}</strong>
                    </span>
                    <span class="text-rose-600 dark:text-rose-400" :title="formatTokenFull(item.completion_tokens)">
                      出 <strong>{{ formatTokenCompact(item.completion_tokens) }}</strong>
                    </span>
                  </div>
                  <span class="font-bold text-gray-900 dark:text-slate-100" :title="formatTokenFull(item.total_tokens)">
                    合计 {{ formatTokenCompact(item.total_tokens) }}
                  </span>
                </div>
              </div>
            </template>
          </div>

          <!-- Footer Pagination -->
          <div class="flex items-center justify-between gap-2 border-t border-gray-100 bg-slate-50/70 px-5 py-3 text-xs text-gray-500 dark:border-slate-800 dark:bg-slate-900/90 dark:text-slate-400">
            <span class="tabular-nums">已加载 {{ records.length }} / {{ total }} 条</span>
            <button
              v-if="records.length < total"
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-semibold text-gray-700 transition-colors hover:border-primary/40 hover:text-primary disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              :disabled="loading"
              @click="loadMore"
            >
              {{ loading ? '加载中…' : '加载更多' }}
            </button>
          </div>
        </div>
      </div>
    </transition>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import axios from "@/utils/axios";
import { useToast } from "@/composables/useToast";
import { formatTokenCompact, formatTokenFull } from "@/utils/tokenFormat";

interface TokenRecordItem {
  id: number | string;
  created_at?: string | null;
  agent_id?: string;
  agent_name?: string;
  model_id?: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  status?: string;
}

const props = defineProps<{
  open: boolean;
  dateRange: { start: string; end: string };
  rangeLabel: string;
  initialAgentName?: string;
}>();

const emit = defineEmits<{
  (e: "close"): void;
}>();

const { showToast } = useToast();
const records = ref<TokenRecordItem[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = 30;
const loading = ref(false);
const activeAgentFilter = ref("");
let reqVersion = 0;

const drawerTitle = computed(() =>
  activeAgentFilter.value
    ? `消耗明细 · ${activeAgentFilter.value}`
    : "逐条 Token 消耗明细",
);

const displayedRecords = computed(() => {
  const filter = activeAgentFilter.value.trim().toLowerCase();
  if (!filter) return records.value;
  return records.value.filter(
    (item) =>
      String(item.agent_name || "").toLowerCase() === filter ||
      String(item.agent_id || "").toLowerCase() === filter,
  );
});

const fetchRecords = async (targetPage: number, append = false) => {
  const version = ++reqVersion;
  loading.value = true;
  try {
    const res = await axios.get("/api/portal/dashboard/token-stats/records", {
      params: {
        start_date: props.dateRange.start,
        end_date: props.dateRange.end,
        page: targetPage,
        size: pageSize,
      },
    });
    if (version !== reqVersion) return;
    const data = res.data ?? {};
    const items: TokenRecordItem[] = Array.isArray(data.items) ? data.items : [];
    records.value = append ? [...records.value, ...items] : items;
    total.value = Number(data.total || 0);
    page.value = targetPage;
  } catch (error) {
    if (version !== reqVersion) return;
    console.error("Failed to fetch token records:", error);
    showToast("加载逐条消耗明细失败，请重试", "error");
  } finally {
    if (version === reqVersion) loading.value = false;
  }
};

const loadMore = () => {
  if (loading.value || records.value.length >= total.value) return;
  void fetchRecords(page.value + 1, true);
};

const formatStamp = (iso?: string | null) => {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

watch(
  () => props.open,
  (isOpen) => {
    if (typeof document !== "undefined") {
      document.body.style.overflow = isOpen ? "hidden" : "";
    }
    if (isOpen) {
      activeAgentFilter.value = props.initialAgentName || "";
      records.value = [];
      total.value = 0;
      void fetchRecords(1, false);
    }
  },
);

const onKeydown = (e: KeyboardEvent) => {
  if (e.key === "Escape" && props.open) emit("close");
};

onMounted(() => document.addEventListener("keydown", onKeydown));
onUnmounted(() => {
  document.removeEventListener("keydown", onKeydown);
  if (typeof document !== "undefined") {
    document.body.style.overflow = "";
  }
});
</script>

<style scoped>
.ts-drawer-fade-enter-active,
.ts-drawer-fade-leave-active {
  transition: opacity 0.18s ease;
}
.ts-drawer-fade-enter-from,
.ts-drawer-fade-leave-to {
  opacity: 0;
}
</style>
