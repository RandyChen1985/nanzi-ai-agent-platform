<script setup lang="ts">
/**
 * 「我的沙箱」治理弹层。
 *
 * 场景：沙箱身份 = 用户 + 技能集合令牌，换智能体 / 启停平台技能都会额外拉起一台，
 * 旧的要等空闲回收。对话里的沙箱浮标只能看到**当前会话那一台**，用户没法清掉自己的
 * 其余沙箱。这个弹层补上「用户视角的沙箱清单 + 自助清理」。
 *
 * 边界（与后端 `/sandbox/instances/mine` 一致）：
 * 1. 只列本人实例，动作目标由后端按实时归属集合复核，混进他人的 ID 整批拒绝；
 * 2. 当前会话正在用的那台**不可在此停止**——停它会打断本轮执行，入口仍在浮标的
 *    「操作 → 停止关机」；这里只保留终端 / 体检 / 重启（都走父组件的既有链路）；
 * 3. 停止只销毁运行壳，`/workspace` 工作区文件保留，下次调用工具自动重建。
 */
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { formatSandboxIdleLeftText } from '../../utils/sandboxIdle';
import {
  ArrowPathIcon,
  CubeIcon,
  InformationCircleIcon,
  MagnifyingGlassIcon,
  PowerIcon,
  XMarkIcon,
} from "@heroicons/vue/24/outline";
import ConfirmModal from "../ConfirmModal.vue";
import { useMySandboxes, type MySandboxItem } from "../../composables/chat/useMySandboxes";

const props = withDefaults(
  defineProps<{
    show: boolean;
    backend?: "docker" | "k8s";
    /** 当前会话正在使用的沙箱实例标识（Docker 容器 ID / K8s Pod 名） */
    currentInstanceId?: string | null;
    /** 空闲回收分钟数（后端 sandbox_idle_minutes，与回收器同源） */
    idleMinutes?: number | null;
    authHeaders?: () => Record<string, string> | undefined;
    showToast?: (msg: string, type?: "success" | "error" | "info" | "warning") => void;
  }>(),
  {
    backend: "docker",
    currentInstanceId: null,
    idleMinutes: null,
  }
);

const emit = defineEmits<{
  (e: "close"): void;
  /** 当前会话那台的动作：交给父组件用既有沙箱链路处理 */
  (e: "current-action", action: "terminal" | "health" | "restart"): void;
  /** 台数变化：父组件用它刷新入口胶囊上的数字 */
  (e: "changed", total: number): void;
}>();

const {
  items,
  counts,
  available,
  loading,
  operating,
  busyIds,
  error,
  snapshot,
  fetchMySandboxes,
  stopSandboxes,
  restartSandboxes,
} = useMySandboxes({
  authHeaders: props.authHeaders,
  showToast: props.showToast,
});

type FilterKey = "all" | "running" | "cleanup" | "stopped";
const filter = ref<FilterKey>("all");
const keyword = ref("");
const selected = ref<Set<string>>(new Set());
const hintOpen = ref(false);
const confirmAction = ref<
  | { kind: "stop" | "restart"; ids: string[] }
  | null
>(null);
const confirmLoading = ref(false);

const backendLabel = computed(() => (props.backend === "k8s" ? "K8s" : "Docker"));
/** 后端给的不可用原因优先于前端兜底文案 */
const backendError = computed(() => error.value || snapshot.value?.error || "");
const idleLimitText = computed(() =>
  props.idleMinutes && props.idleMinutes > 0 ? `空闲 ${props.idleMinutes} 分钟自动回收` : "空闲超时自动回收"
);
const instanceWord = computed(() => (props.backend === "k8s" ? "Pod" : "容器"));

const isCurrent = (item: MySandboxItem) =>
  Boolean(item.is_current) ||
  (Boolean(props.currentInstanceId) &&
    [item.id, item.name].includes(String(props.currentInstanceId)));

const isBusy = (item: MySandboxItem) => busyIds.value.has(item.id);
/** 过渡态（启动中/终止中）不参与勾选与操作，避免打断创建 */
const isPending = (item: MySandboxItem) => item.state === "pending";
const canSelect = (item: MySandboxItem) =>
  !isCurrent(item) && !isPending(item) && !isBusy(item);

const needsCleanup = (item: MySandboxItem) =>
  item.state === "stopped" || (item.state === "running" && item.idle_overdue);

const tabs = computed(() => [
  { key: "all" as FilterKey, label: "全部", count: counts.value.total },
  { key: "running" as FilterKey, label: "运行中", count: counts.value.running },
  { key: "cleanup" as FilterKey, label: "待清理", count: counts.value.needs_cleanup },
  { key: "stopped" as FilterKey, label: "已停止", count: counts.value.stopped },
]);

const visibleItems = computed(() => {
  let list = items.value;
  if (filter.value === "running") list = list.filter((it) => it.state === "running");
  if (filter.value === "cleanup") list = list.filter((it) => needsCleanup(it));
  if (filter.value === "stopped") list = list.filter((it) => it.state === "stopped");
  const kw = keyword.value.trim().toLowerCase();
  if (kw) {
    list = list.filter((it) =>
      [it.id, it.name, it.skill_token, it.workspace_id]
        .join(" ")
        .toLowerCase()
        .includes(kw)
    );
  }
  return list;
});

const selectedItems = computed(() => items.value.filter((it) => selected.value.has(it.id)));
/** 批量目标：除当前会话那台与过渡态之外的所有沙箱 */
const stopAllTargets = computed(() =>
  items.value.filter((it) => !isCurrent(it) && !isPending(it)).map((it) => it.id)
);

/** 切筛选同时清空勾选：批量条上的数字必须和眼前能看到的行对得上 */
const selectFilter = (key: FilterKey) => {
  if (filter.value !== key) clearSelection();
  filter.value = key;
};

const toggleSelect = (item: MySandboxItem) => {
  if (!canSelect(item)) return;
  const next = new Set(selected.value);
  if (next.has(item.id)) next.delete(item.id);
  else next.add(item.id);
  selected.value = next;
};

const clearSelection = () => {
  selected.value = new Set();
};

const stateLabel = (item: MySandboxItem) => {
  if (isBusy(item)) return "处理中…";
  if (item.state === "running") return "运行中";
  if (item.state === "pending") {
    // 过渡态不能一律叫「启动中」：正在终止的显示启动中会让人误以为快好了；
    // Unknown 是节点失联，Pod 可能还在跑
    const raw = String(item.runtime_state || "").toLowerCase();
    if (raw === "terminating") return "终止中";
    if (raw === "unknown") return "状态未知";
    return "启动中";
  }
  return "已停止";
};

const stateDotClass = (item: MySandboxItem) => {
  if (isBusy(item)) return "bg-primary animate-pulse";
  if (item.state === "running") {
    return item.idle_overdue ? "bg-amber-500" : "bg-emerald-500";
  }
  if (item.state === "pending") return "bg-amber-400 animate-pulse";
  return "bg-gray-300 dark:bg-gray-600";
};

const formatIdle = (item: MySandboxItem) => {
  if (item.state === "stopped") return "可清理释放资源";
  if (item.state === "pending") return "等待就绪";
  if (item.idle_seconds_left === null || item.idle_seconds_left === undefined) {
    return item.unmanaged ? "未受管（主服务重启遗留）" : "空闲计时未知";
  }
  // 文案与聊天浮标共用同一份（utils/sandboxIdle）：同一件事在两处说成两种句式，
  // 用户会怀疑哪个才是真的回收时间。
  const left = Number(item.idle_seconds_left);
  // 超阈值那句由 utils 统一给（会写明「约 1 分钟内回收」——回收是定时巡检，不是秒表）
  return formatSandboxIdleLeftText(left);
};

const formatAge = (item: MySandboxItem) => {
  const seconds = Number(item.age_seconds ?? 0);
  if (!seconds || seconds < 0) return "—";
  if (seconds < 3600) return `${Math.max(1, Math.floor(seconds / 60))} 分钟`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时${Math.floor((seconds % 3600) / 60)} 分`;
  return `${Math.floor(seconds / 86400)} 天${Math.floor((seconds % 86400) / 3600)} 小时`;
};

const skillText = (item: MySandboxItem) => {
  if (!item.skills_enumerable) return "技能打包挂载";
  return item.skills_count > 0 ? `${item.skills_count} 个公共技能` : "无技能挂载";
};

const requestStop = (item: MySandboxItem) => {
  if (!canSelect(item)) return;
  confirmAction.value = { kind: "stop", ids: [item.id] };
};

const requestRestart = (item: MySandboxItem) => {
  if (isCurrent(item)) {
    emit("current-action", "restart");
    return;
  }
  if (!canSelect(item)) return;
  confirmAction.value = { kind: "restart", ids: [item.id] };
};

const requestBulkStop = () => {
  const ids = selectedItems.value
    .map((it) => it.id)
    .filter((id) => {
      const item = items.value.find((it) => it.id === id);
      return item ? canSelect(item) : false;
    });
  if (!ids.length) return;
  confirmAction.value = { kind: "stop", ids };
};

const requestStopAll = () => {
  if (!stopAllTargets.value.length) {
    props.showToast?.("除当前会话外没有可停止的沙箱", "info");
    return;
  }
  confirmAction.value = { kind: "stop", ids: stopAllTargets.value };
};

const confirmDetails = computed(() => {
  if (!confirmAction.value) return [];
  return items.value
    .filter((it) => confirmAction.value!.ids.includes(it.id))
    .map((it) => `${it.short_id} · ${skillText(it)}`);
});

const confirmTitle = computed(() => {
  if (!confirmAction.value) return "";
  const n = confirmAction.value.ids.length;
  return confirmAction.value.kind === "stop" ? `停止 ${n} 台沙箱？` : `重启 ${n} 台沙箱？`;
});

const confirmMessage = computed(() => {
  if (!confirmAction.value) return "";
  return confirmAction.value.kind === "stop"
    ? "销毁运行壳并释放资源；各会话 /workspace 下的文件保留，下次调用工具时自动重新拉起。"
    : "销毁运行壳后按需重建，常用于沙箱卡死或换了技能集合；工作区文件同样保留。";
});

const runConfirm = async () => {
  if (!confirmAction.value) return;
  const { kind, ids } = confirmAction.value;
  confirmLoading.value = true;
  try {
    const init = { backend: props.backend, currentInstanceId: props.currentInstanceId };
    if (kind === "stop") await stopSandboxes(ids, init);
    else await restartSandboxes(ids, init);
    clearSelection();
  } finally {
    confirmLoading.value = false;
    confirmAction.value = null;
  }
};

const refresh = () => {
  void fetchMySandboxes({
    backend: props.backend,
    currentInstanceId: props.currentInstanceId,
  });
};

const close = () => emit("close");

const handleKeydown = (event: KeyboardEvent) => {
  if (!props.show) return;
  if (event.key === "Escape") {
    if (confirmAction.value) {
      confirmAction.value = null;
      return;
    }
    close();
  }
};

watch(
  () => props.show,
  (show) => {
    if (!show) return;
    filter.value = "all";
    keyword.value = "";
    hintOpen.value = false;
    clearSelection();
    confirmAction.value = null;
    refresh();
  }
);

watch(
  () => counts.value.total,
  (total) => emit("changed", total)
);

onMounted(() => window.addEventListener("keydown", handleKeydown));
onUnmounted(() => window.removeEventListener("keydown", handleKeydown));
</script>

<template>
  <Teleport to="body">
    <div
      v-if="show"
      class="fixed inset-0 z-[110] flex h-[100dvh] items-end justify-center bg-black/50 backdrop-blur-sm md:h-auto md:items-center md:p-5"
      @click.self="close"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="我的沙箱"
        class="flex h-full w-full flex-col overflow-hidden bg-white shadow-2xl dark:bg-gray-900 md:h-auto md:max-h-[calc(100vh-40px)] md:max-w-[960px] md:rounded-2xl md:border md:border-gray-100 dark:md:border-gray-800"
      >
        <!-- 顶栏 -->
        <div
          class="flex shrink-0 items-start gap-2.5 border-b border-gray-100 px-3.5 pb-2.5 pt-3 dark:border-gray-800 md:px-4 md:pb-3 md:pt-4"
        >
          <div
            class="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-primary/20 bg-primary/5 text-primary md:h-9 md:w-9"
          >
            <CubeIcon class="h-4 w-4 md:h-[18px] md:w-[18px]" aria-hidden="true" />
          </div>
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2">
              <h3 class="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">
                我的沙箱
              </h3>
              <span
                class="shrink-0 rounded-full border border-primary/20 bg-primary/5 px-1.5 py-0.5 font-mono text-[10px] font-bold text-primary"
              >
                {{ counts.total }}
              </span>
            </div>
            <p class="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[11px] text-gray-500 dark:text-gray-400">
              <span>{{ backendLabel }}</span>
              <span class="text-gray-300 dark:text-gray-600">·</span>
              <span>{{ idleLimitText }}</span>
              <!-- 移动端把关键汇总放在副行，省掉整块 KPI -->
              <span class="text-gray-300 dark:text-gray-600 md:hidden">·</span>
              <span class="font-mono text-[10px] text-gray-400 dark:text-gray-500 md:hidden">
                {{ counts.running }} 运行 · {{ counts.needs_cleanup }} 待清理
              </span>
            </p>
          </div>
          <div class="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              class="flex h-7 w-7 items-center justify-center rounded-lg border border-gray-200 text-gray-500 transition-colors hover:border-primary/30 hover:bg-primary/5 hover:text-primary disabled:opacity-50 dark:border-gray-700 dark:text-gray-400"
              :disabled="loading"
              title="刷新列表"
              @click="refresh"
            >
              <ArrowPathIcon class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" />
            </button>
            <button
              type="button"
              class="flex h-7 w-7 items-center justify-center rounded-lg border border-gray-200 text-gray-500 transition-colors hover:border-gray-300 hover:bg-gray-50 hover:text-gray-700 dark:border-gray-700 dark:text-gray-400 dark:hover:bg-gray-800"
              title="关闭"
              @click="close"
            >
              <XMarkIcon class="h-4 w-4" />
            </button>
          </div>
        </div>

        <!-- 桌面端：KPI + 工具栏 -->
        <div class="hidden shrink-0 md:block">
          <div class="grid grid-cols-4 gap-px border-b border-gray-100 bg-gray-100 dark:border-gray-800 dark:bg-gray-800">
            <div class="bg-white px-3.5 py-2.5 dark:bg-gray-900">
              <p class="text-[10px] text-gray-400 dark:text-gray-500">运行中</p>
              <p class="font-mono text-lg font-semibold leading-tight text-gray-900 dark:text-gray-100">
                {{ counts.running }}<span class="ml-1 font-sans text-[10px] font-normal text-gray-400">台</span>
              </p>
              <p class="text-[9.5px] text-gray-400 dark:text-gray-500">
                含当前会话 {{ items.filter((it) => isCurrent(it)).length }} 台
              </p>
            </div>
            <div class="bg-white px-3.5 py-2.5 dark:bg-gray-900">
              <p class="text-[10px] text-gray-400 dark:text-gray-500">待清理</p>
              <p
                class="font-mono text-lg font-semibold leading-tight"
                :class="counts.needs_cleanup ? 'text-amber-600 dark:text-amber-400' : 'text-gray-900 dark:text-gray-100'"
              >
                {{ counts.needs_cleanup }}<span class="ml-1 font-sans text-[10px] font-normal text-gray-400">台</span>
              </p>
              <p class="text-[9.5px] text-gray-400 dark:text-gray-500">已停止残留 / 超时空闲 / 未受管</p>
            </div>
            <div class="bg-white px-3.5 py-2.5 dark:bg-gray-900">
              <p class="text-[10px] text-gray-400 dark:text-gray-500">过渡中</p>
              <p class="font-mono text-lg font-semibold leading-tight text-gray-900 dark:text-gray-100">
                {{ counts.pending }}<span class="ml-1 font-sans text-[10px] font-normal text-gray-400">台</span>
              </p>
              <p class="text-[9.5px] text-gray-400 dark:text-gray-500">启动中 / 终止中</p>
            </div>
            <div class="bg-white px-3.5 py-2.5 dark:bg-gray-900">
              <p class="text-[10px] text-gray-400 dark:text-gray-500">台账合计</p>
              <p class="font-mono text-lg font-semibold leading-tight text-gray-900 dark:text-gray-100">
                {{ counts.total }}<span class="ml-1 font-sans text-[10px] font-normal text-gray-400">台</span>
              </p>
              <p class="text-[9.5px] text-gray-400 dark:text-gray-500">停止后可重新按需拉起</p>
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-2 border-b border-gray-100 px-4 py-2.5 dark:border-gray-800">
            <label
              class="flex h-7 w-[220px] items-center gap-1.5 rounded-full border border-gray-200 bg-gray-50 px-2.5 dark:border-gray-700 dark:bg-gray-800"
            >
              <MagnifyingGlassIcon class="h-3 w-3 shrink-0 text-gray-400" />
              <input
                v-model="keyword"
                type="search"
                aria-label="搜索沙箱"
                placeholder="搜索容器名 / 技能令牌"
                class="w-full min-w-0 border-0 bg-transparent p-0 text-[11px] leading-5 text-gray-700 shadow-none outline-none ring-0 focus:border-0 focus:outline-none focus:ring-0 placeholder:text-gray-400 dark:text-gray-200"
              />
            </label>
            <div class="flex items-center gap-0.5 rounded-lg bg-gray-100 p-0.5 dark:bg-gray-800">
              <button
                v-for="tab in tabs"
                :key="tab.key"
                type="button"
                class="flex items-center gap-1 rounded-md px-2 py-1 text-[10.5px] transition-colors"
                :class="
                  filter === tab.key
                    ? 'bg-white font-semibold text-primary shadow-sm dark:bg-gray-700 dark:text-primary'
                    : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'
                "
                :title="`筛选「${tab.label}」会清空当前勾选`"
                @click="selectFilter(tab.key)"
              >
                {{ tab.label }}
                <span class="font-mono text-[9.5px] text-gray-400">{{ tab.count }}</span>
              </button>
            </div>
            <div class="ml-auto flex items-center gap-2">
              <button
                type="button"
                class="flex items-center gap-1 rounded-lg border border-gray-200 px-2.5 py-1 text-[10.5px] text-gray-500 transition-colors hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600 disabled:opacity-50 dark:border-gray-700 dark:text-gray-400 dark:hover:bg-rose-950/40"
                :disabled="operating || !stopAllTargets.length"
                :title="stopAllTargets.length ? '停止除当前会话外的全部沙箱' : '除当前会话外没有可停止的沙箱'"
                @click="requestStopAll"
              >
                <PowerIcon class="h-3 w-3" />
                全部停止（保留当前）
              </button>
            </div>
          </div>
        </div>

        <!-- 移动端：横滑筛选胶囊（与计数合体，不额外占 KPI 高度） -->
        <div class="shrink-0 border-b border-gray-100 dark:border-gray-800 md:hidden">
          <div class="flex items-center justify-between gap-1.5 px-3 py-2">
            <button
              v-for="tab in tabs"
              :key="tab.key"
              type="button"
              class="flex flex-1 items-center justify-center gap-1 rounded-full border px-1.5 py-1 text-[10.5px] transition-colors"
              :class="[
                filter === tab.key
                  ? 'border-primary bg-primary font-semibold text-white'
                  : 'border-gray-200 bg-white text-gray-500 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-400',
                tab.key === 'cleanup' && filter !== 'cleanup'
                  ? 'border-amber-200 text-amber-600 dark:border-amber-900 dark:text-amber-400'
                  : '',
              ]"
              :title="`筛选「${tab.label}」会清空当前勾选`"
              @click="selectFilter(tab.key)"
            >
              {{ tab.label }}
              <span
                class="font-mono text-[9.5px]"
                :class="filter === tab.key ? 'text-white/85' : 'text-gray-400'"
              >
                {{ tab.count }}
              </span>
            </button>
          </div>
        </div>

        <!-- 为什么会有多台：桌面常驻，移动端默认压成一行 -->
        <div class="shrink-0 px-3.5 pt-2 dark:text-gray-400 md:px-4 md:pt-2.5">
          <button
            v-if="!hintOpen"
            type="button"
            class="flex w-full items-center gap-1.5 rounded-lg border border-dashed border-gray-200 px-2.5 py-1.5 text-left text-[10px] text-gray-400 transition-colors hover:border-primary/30 hover:text-primary dark:border-gray-700 dark:text-gray-500 md:hidden"
            @click="hintOpen = true"
          >
            <span
              class="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full border border-current text-[8px] font-bold"
            >
              ?
            </span>
            <span class="truncate">为什么会有多台？不同智能体 / 技能集合各占一台</span>
            <span class="ml-auto shrink-0 text-[9.5px] text-primary">展开</span>
          </button>
          <!-- 桌面端常驻：这里不能再用 v-else，否则折叠按钮是 md:hidden 的，
               桌面上两个分支都不渲染，说明条整块消失 -->
          <div
            class="items-start gap-1.5 rounded-lg border border-dashed border-gray-200 bg-gray-50/60 px-2.5 py-1.5 text-[10px] leading-relaxed text-gray-500 dark:border-gray-700 dark:bg-gray-800/40 dark:text-gray-400"
            :class="hintOpen ? 'flex' : 'hidden md:flex'"
          >
            <InformationCircleIcon class="mt-0.5 h-3 w-3 shrink-0" />
            <span>
              <strong class="font-semibold text-gray-700 dark:text-gray-200">为什么会有多台？</strong>
              沙箱按「用户 + 技能集合」各占一台：换智能体、启停平台技能都会拉起新沙箱，旧的要等空闲回收；回收没命中就成了「超时空闲」残留。
            </span>
            <button
              v-if="hintOpen"
              type="button"
              class="ml-auto shrink-0 text-[9.5px] text-primary md:hidden"
              @click="hintOpen = false"
            >
              收起
            </button>
          </div>
        </div>

        <!-- 列表主体 -->
        <div class="min-h-0 flex-1 overflow-y-auto px-3.5 py-2.5 md:px-4">
          <div
            v-if="!available"
            class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-700 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-300"
          >
            沙箱后端当前不可用：{{ backendError || '无法连接 Docker / K8s' }}
          </div>

          <div
            v-else-if="loading && !items.length"
            class="py-10 text-center text-[11px] text-gray-400"
          >
            正在读取沙箱列表…
          </div>

          <div
            v-else-if="!visibleItems.length"
            class="py-10 text-center text-[11px] text-gray-400"
          >
            {{ items.length ? '没有符合筛选条件的沙箱' : '当前没有沙箱，发一条需要执行工具的指令就会按需拉起' }}
          </div>

          <!-- 桌面表格 -->
          <table v-else class="hidden w-full border-separate border-spacing-0 md:table">
            <thead>
              <tr class="text-left text-[10px] font-normal text-gray-400">
                <th class="w-7 pb-1.5"></th>
                <th class="w-[78px] pb-1.5">状态</th>
                <th class="pb-1.5">沙箱</th>
                <th class="w-[120px] pb-1.5">技能集合</th>
                <th class="w-[118px] pb-1.5">存活 / 回收</th>
                <th class="pb-1.5 text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in visibleItems"
                :key="item.id"
                class="transition-colors hover:bg-gray-50/80 dark:hover:bg-gray-800/40"
                :class="selected.has(item.id) ? 'bg-primary/5 dark:bg-primary/10' : ''"
              >
                <td class="border-t border-gray-100 py-2 align-middle dark:border-gray-800">
                  <button
                    type="button"
                    class="flex h-3.5 w-3.5 items-center justify-center rounded border text-[9px] leading-none transition-colors"
                    :class="
                      selected.has(item.id)
                        ? 'border-primary bg-primary text-white'
                        : 'border-gray-300 bg-white text-transparent dark:border-gray-600 dark:bg-gray-800'
                    "
                    :disabled="!canSelect(item)"
                    :title="
                      isCurrent(item)
                        ? '当前会话正在使用，不能在这里停止'
                        : isPending(item)
                          ? '启动中/终止中，暂不可操作'
                          : '选择'
                    "
                    @click="toggleSelect(item)"
                  >
                    ✓
                  </button>
                </td>
                <td class="border-t border-gray-100 py-2 align-middle dark:border-gray-800">
                  <span class="flex items-center gap-1.5 text-[10.5px] font-medium">
                    <span class="h-1.5 w-1.5 rounded-full" :class="stateDotClass(item)"></span>
                    <span
                      :class="
                        item.state === 'running'
                          ? item.idle_overdue
                            ? 'text-amber-600 dark:text-amber-400'
                            : 'text-emerald-600 dark:text-emerald-400'
                          : 'text-gray-400'
                      "
                    >
                      {{ stateLabel(item) }}
                    </span>
                  </span>
                </td>
                <td class="border-t border-gray-100 py-2 align-middle dark:border-gray-800">
                  <div class="flex flex-wrap items-center gap-1">
                    <span class="font-mono text-[10px] text-gray-700 dark:text-gray-200">
                      {{ item.short_id }}
                    </span>
                    <span
                      v-if="isCurrent(item)"
                      class="shrink-0 rounded border border-emerald-200 bg-emerald-50 px-1 py-0.5 text-[8.5px] font-semibold text-emerald-600 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-400"
                    >
                      当前会话
                    </span>
                    <span
                      v-if="item.idle_overdue"
                      class="shrink-0 rounded border border-amber-200 bg-amber-50 px-1 py-0.5 text-[8.5px] font-semibold text-amber-600 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-400"
                      title="空闲已超阈值仍在运行，回收可能没命中"
                    >
                      超时空闲
                    </span>
                    <span
                      v-else-if="item.state === 'running' && item.idle_seconds_left !== null && item.idle_seconds_left <= 300"
                      class="shrink-0 rounded border border-amber-200 bg-amber-50 px-1 py-0.5 text-[8.5px] font-semibold text-amber-600 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-400"
                    >
                      即将回收
                    </span>
                  </div>
                  <p class="mt-0.5 truncate font-mono text-[9px] text-gray-400" :title="item.name">
                    {{ item.name }}
                  </p>
                </td>
                <td class="border-t border-gray-100 py-2 align-middle dark:border-gray-800">
                  <p class="text-[10px] text-gray-600 dark:text-gray-300">{{ skillText(item) }}</p>
                  <p class="font-mono text-[9px] text-gray-400">{{ item.skill_token || '—' }}</p>
                </td>
                <td
                  class="border-t border-gray-100 py-2 align-middle dark:border-gray-800"
                  :title="item.idle_seconds_left !== null && idleMinutes && item.idle_seconds_left > idleMinutes * 60
                    ? '会话仍持有引用时后端会按倍数放宽回收，这里显示的是真实剩余时间'
                    : ''"
                >
                  <p class="text-[10px] text-gray-600 dark:text-gray-300">
                    {{ item.state === 'running' ? `已运行 ${formatAge(item)}` : '运行壳已销毁' }}
                  </p>
                  <p class="text-[9.5px] text-gray-400">{{ formatIdle(item) }}</p>
                </td>
                <td class="border-t border-gray-100 py-2 text-right align-middle dark:border-gray-800">
                  <div class="flex items-center justify-end gap-0.5">
                    <template v-if="isCurrent(item)">
                      <button
                        type="button"
                        class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-primary/5 hover:text-primary dark:text-gray-400"
                        @click="emit('current-action', 'terminal')"
                      >
                        终端
                      </button>
                      <button
                        type="button"
                        class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-primary/5 hover:text-primary dark:text-gray-400"
                        @click="emit('current-action', 'health')"
                      >
                        体检
                      </button>
                    </template>
                    <button
                      type="button"
                      class="rounded px-1.5 py-0.5 text-[10px] text-gray-500 transition-colors hover:bg-primary/5 hover:text-primary disabled:opacity-40 dark:text-gray-400"
                      :disabled="isPending(item) || isBusy(item)"
                      @click="requestRestart(item)"
                    >
                      重启
                    </button>
                    <button
                      type="button"
                      class="rounded px-1.5 py-0.5 text-[10px] transition-colors hover:bg-rose-50 hover:text-rose-600 disabled:opacity-40 dark:hover:bg-rose-950/40"
                      :class="item.state === 'stopped' ? 'text-rose-500' : 'text-gray-500 dark:text-gray-400'"
                      :disabled="!canSelect(item)"
                      :title="isCurrent(item) ? '当前会话正在使用，请先用浮标里「操作 → 停止关机」' : '停止并释放资源'"
                      @click="requestStop(item)"
                    >
                      {{ item.state === 'stopped' ? '清理' : '停止' }}
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>

          <!-- 移动端卡片流 -->
          <div v-if="visibleItems.length" class="flex flex-col gap-2 md:hidden">
            <div
              v-for="item in visibleItems"
              :key="`m-${item.id}`"
              class="rounded-xl border border-gray-200 bg-white p-2.5 shadow-sm dark:border-gray-700 dark:bg-gray-900"
              :class="selected.has(item.id) ? 'border-primary/40 bg-primary/5 dark:bg-primary/10' : ''"
            >
              <div class="flex items-center gap-1.5">
                <button
                  type="button"
                  class="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border text-[9px] leading-none"
                  :class="
                    selected.has(item.id)
                      ? 'border-primary bg-primary text-white'
                      : 'border-gray-300 bg-white text-transparent dark:border-gray-600 dark:bg-gray-800'
                  "
                  :disabled="!canSelect(item)"
                  @click="toggleSelect(item)"
                >
                  ✓
                </button>
                <span class="flex items-center gap-1 text-[10.5px] font-medium">
                  <span class="h-1.5 w-1.5 rounded-full" :class="stateDotClass(item)"></span>
                  <span
                    :class="
                      item.state === 'running'
                        ? item.idle_overdue
                          ? 'text-amber-600 dark:text-amber-400'
                          : 'text-emerald-600 dark:text-emerald-400'
                        : 'text-gray-400'
                    "
                  >
                    {{ stateLabel(item) }}
                  </span>
                </span>
                <span
                  v-if="isCurrent(item)"
                  class="rounded border border-emerald-200 bg-emerald-50 px-1 py-0.5 text-[8.5px] font-semibold text-emerald-600 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-400"
                >
                  当前会话
                </span>
                <span
                  v-if="item.idle_overdue"
                  class="rounded border border-amber-200 bg-amber-50 px-1 py-0.5 text-[8.5px] font-semibold text-amber-600 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-400"
                >
                  超时空闲
                </span>
              </div>
              <p class="mt-1.5 break-all font-mono text-[9.5px] text-gray-500 dark:text-gray-400">
                {{ item.name }}
              </p>
              <div class="mt-2 grid grid-cols-2 gap-1.5 border-t border-dashed border-gray-100 pt-2 dark:border-gray-800">
                <div>
                  <p class="text-[9px] text-gray-400">技能</p>
                  <p class="text-[10.5px] text-gray-700 dark:text-gray-200">{{ skillText(item) }}</p>
                </div>
                <div>
                  <p class="text-[9px] text-gray-400">{{ item.state === 'running' ? '已运行' : '状态' }}</p>
                  <p class="text-[10.5px] text-gray-700 dark:text-gray-200">
                    {{ item.state === 'running' ? formatAge(item) : stateLabel(item) }}
                  </p>
                </div>
                <div class="col-span-2">
                  <p class="text-[9px] text-gray-400">空闲 / 回收</p>
                  <p class="text-[10.5px] text-gray-700 dark:text-gray-200">{{ formatIdle(item) }}</p>
                </div>
              </div>
              <div class="mt-2 flex gap-1.5">
                <template v-if="isCurrent(item)">
                  <button
                    type="button"
                    class="flex-1 rounded-lg border border-gray-200 py-1.5 text-[10.5px] text-gray-600 dark:border-gray-700 dark:text-gray-300"
                    @click="emit('current-action', 'terminal')"
                  >
                    终端
                  </button>
                </template>
                <button
                  type="button"
                  class="flex-1 rounded-lg border border-gray-200 py-1.5 text-[10.5px] text-gray-600 disabled:opacity-40 dark:border-gray-700 dark:text-gray-300"
                  :disabled="isPending(item) || isBusy(item)"
                  @click="requestRestart(item)"
                >
                  重启
                </button>
                <button
                  type="button"
                  class="flex-1 rounded-lg border py-1.5 text-[10.5px] disabled:opacity-40"
                  :class="
                    canSelect(item)
                      ? 'border-rose-200 bg-rose-50 text-rose-600 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-400'
                      : 'border-gray-200 text-gray-400 dark:border-gray-700'
                  "
                  :disabled="!canSelect(item)"
                  @click="requestStop(item)"
                >
                  {{ item.state === 'stopped' ? '清理' : '停止' }}
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- 选中后的批量条 -->
        <div
          v-if="selectedItems.length"
          class="flex shrink-0 flex-wrap items-center gap-2 bg-slate-900 px-3.5 py-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] text-[11px] text-slate-200 md:px-4 md:pb-2"
        >
          <span>
            已选 <strong class="font-mono text-white">{{ selectedItems.length }}</strong> 台
          </span>
          <span class="ml-auto flex items-center gap-2">
            <button
              type="button"
              class="rounded-lg border border-slate-600 px-2.5 py-1 text-[10.5px] text-slate-200 transition-colors hover:border-slate-400 hover:text-white"
              @click="clearSelection"
            >
              取消
            </button>
            <button
              type="button"
              class="rounded-lg bg-primary px-2.5 py-1 text-[10.5px] font-semibold text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
              :disabled="operating"
              @click="requestBulkStop"
            >
              停止并清理
            </button>
          </span>
        </div>

        <!-- 移动端底栏（iOS 主屏 PWA 下补安全区留白） -->
        <div
          class="flex shrink-0 items-center justify-between gap-2 border-t border-gray-100 bg-white px-3.5 py-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] text-[10.5px] text-gray-500 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-400 md:hidden"
        >
          <span>
            当前 <strong class="font-mono text-gray-800 dark:text-gray-100">{{ counts.running }}</strong> 台运行 ·
            待清理 <strong class="font-mono text-gray-800 dark:text-gray-100">{{ counts.needs_cleanup }}</strong>
          </span>
          <button
            type="button"
            class="rounded-lg border border-gray-200 px-2.5 py-1 text-[10.5px] transition-colors disabled:opacity-50 dark:border-gray-700"
            :disabled="operating || !stopAllTargets.length"
            @click="requestStopAll"
          >
            全部停止（保留当前）
          </button>
        </div>

        <!-- 底栏说明 -->
        <div
          class="flex shrink-0 items-center gap-1.5 border-t border-gray-100 px-3.5 py-1.5 pb-[max(0.375rem,env(safe-area-inset-bottom))] text-[9.5px] leading-relaxed text-gray-400 dark:border-gray-800 dark:text-gray-500 md:px-4 md:pb-1.5"
        >
          <InformationCircleIcon class="h-3 w-3 shrink-0" />
          <span>
            停止只销毁运行壳（{{ instanceWord }}）；各会话 <code class="font-mono">/workspace</code> 下的文件保留在宿主机，下次调用工具时自动重新拉起。
          </span>
        </div>
      </div>

      <ConfirmModal
        v-if="confirmAction"
        :title="confirmTitle"
        :message="confirmMessage"
        :details="confirmDetails"
        details-label="将影响"
        :details-limit="6"
        :confirm-text="confirmAction.kind === 'stop' ? '停止并清理' : '重启'"
        :type="confirmAction.kind === 'stop' ? 'danger' : 'warning'"
        :loading="confirmLoading"
        @confirm="runConfirm"
        @cancel="confirmAction = null"
      />
    </div>
  </Teleport>
</template>
