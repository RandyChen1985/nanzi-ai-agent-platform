import { computed, ref } from "vue";
import axios from "axios";

/** 用户侧沙箱条目（字段与后端 `sandbox_self_service._project_item` 一一对应）。 */
export interface MySandboxItem {
  id: string;
  name: string;
  short_id: string;
  backend: "docker" | "k8s" | string;
  /** 用户视角三态：running / pending（启动中或终止中）/ stopped */
  state: "running" | "pending" | "stopped" | string;
  runtime_state: string;
  workspace_id: string;
  skill_token: string;
  skills_count: number;
  skills_enumerable: boolean;
  /** 是不是当前会话正在用的那一台（由前端传入的实例标识比对得出） */
  is_current: boolean;
  idle_seconds_left: number | null;
  /** 运行中但空闲已超阈值仍是活的：回收可能没命中 */
  idle_overdue: boolean;
  /** 不在主服务进程登记表里（重启/多副本遗留） */
  unmanaged: boolean;
  created_at: string | null;
  started_at: string | null;
  age_seconds: number | null;
  node_or_host: string;
}

export interface MySandboxesCounts {
  total: number;
  running: number;
  pending: number;
  stopped: number;
  /** 已停止残留 + 超时空闲：点一下就能释放资源的那些 */
  needs_cleanup: number;
}

export interface MySandboxesSnapshot {
  backend: string;
  available: boolean;
  error: string | null;
  current_instance_id: string | null;
  items: MySandboxItem[];
  counts: MySandboxesCounts;
}

const EMPTY_COUNTS: MySandboxesCounts = {
  total: 0,
  running: 0,
  pending: 0,
  stopped: 0,
  needs_cleanup: 0,
};

/** 计数缓存有效期：入口胶囊上的台数不值得每次开面板都扫一遍 Docker/K8s。 */
const COUNT_TTL_MS = 15000;

export interface UseMySandboxesOptions {
  authHeaders?: () => Record<string, string> | undefined;
  showToast?: (msg: string, type?: "success" | "error" | "info" | "warning") => void;
}

/**
 * 「我的沙箱」数据源：列表 + 计数缓存 + 批量停止/重启。
 *
 * 与 `useSandboxWorkspace` 的分工：那个管**当前会话那台**的状态机与启停，
 * 这个管**该用户全部沙箱**的治理动作。两者共用同一套后端，但停止当前那台仍走
 * `useSandboxWorkspace`（后端会同步会话状态机），这里只处理其余沙箱。
 */
export function useMySandboxes(options: UseMySandboxesOptions = {}) {
  const { authHeaders, showToast } = options;

  const snapshot = ref<MySandboxesSnapshot | null>(null);
  /**
   * 请求序号：动作后自动刷新与用户手动刷新可能并发，响应乱序时旧快照会把刚停掉的
   * 沙箱又显示成「运行中」。只接受最新一次请求的结果。
   */
  let fetchSeq = 0;
  const loading = ref(false);
  const operating = ref(false);
  const error = ref("");
  const lastFetchedAt = ref(0);

  /**
   * 弹层内动作完成后的台数回填。
   *
   * 弹层自己持有一份快照（它要展示完整列表），动作后不需要再让宿主重拉一遍列表——
   * 宿主只需要那颗胶囊上的数字对得上，所以这里允许被直接覆盖。
   */
  const countOverride = ref<number | null>(null);
  const count = computed(() => countOverride.value ?? snapshot.value?.counts?.total ?? 0);
  const counts = computed<MySandboxesCounts>(() => snapshot.value?.counts ?? EMPTY_COUNTS);
  const items = computed<MySandboxItem[]>(() => snapshot.value?.items ?? []);
  const available = computed(() => snapshot.value?.available ?? true);

  /** 批量停/重启后行级反馈用：记录正在处理的目标。 */
  const busyIds = ref<Set<string>>(new Set());

  const notify = (msg: string, type: "success" | "error" | "info" | "warning") => {
    showToast?.(msg, type);
  };

  const buildUrl = (suffix: string) => `/api/v1/sandbox/instances/mine${suffix}`;

  async function fetchMySandboxes(init?: {
    backend?: string;
    currentInstanceId?: string | null;
  }): Promise<MySandboxesSnapshot | null> {
    const seq = ++fetchSeq;
    loading.value = true;
    error.value = "";
    try {
      const response = await axios.get(buildUrl(""), {
        params: {
          backend: init?.backend || "auto",
          ...(init?.currentInstanceId
            ? { current_instance_id: init.currentInstanceId }
            : {}),
        },
        headers: authHeaders?.(),
      });
      const data = (response.data?.data || null) as MySandboxesSnapshot | null;
      if (seq !== fetchSeq) return snapshot.value; // 已有更新的请求在跑，丢弃本次结果
      snapshot.value = data;
      countOverride.value = null;
      lastFetchedAt.value = Date.now();
      return data;
    } catch (exc: any) {
      if (seq !== fetchSeq) return snapshot.value;
      const status = exc?.response?.status;
      if (status === 403) {
        // 权限层（verify_v1_api_access）拒绝时后端给的是英文
        // 「Permission denied for API: GET:/api/v1/...」，直接甩给用户只会让人一头雾水；
        // 这类属于「账号没开通该能力」，给一句能行动的话即可
        error.value = "当前账号没有沙箱管理权限，请联系管理员开通";
        notify(error.value, "warning");
        return null;
      }
      error.value =
        exc?.response?.data?.detail?.message ||
        exc?.response?.data?.detail ||
        exc?.message ||
        "获取沙箱列表失败";
      notify(error.value, "error");
      return null;
    } finally {
      if (seq === fetchSeq) loading.value = false;
    }
  }

  /**
   * 只刷新「台数」：入口胶囊用。
   *
   * - 有 TTL：面板反复开关、沙箱状态频繁变更时不会每次都打后端；
   * - `force` 用于沙箱刚变 running（此时台数确实可能变了）。
   */
  async function refreshCount(
    init?: { backend?: string; currentInstanceId?: string | null; force?: boolean }
  ): Promise<number> {
    const age = Date.now() - lastFetchedAt.value;
    if (!init?.force && snapshot.value && age < COUNT_TTL_MS) return count.value;
    const data = await fetchMySandboxes(init);
    return data?.counts?.total ?? 0;
  }

  async function runAction(
    action: "stop" | "restart",
    targetIds: string[],
    init?: { backend?: string; currentInstanceId?: string | null }
  ) {
    const ids = targetIds.filter(Boolean);
    if (!ids.length) return;
    if (operating.value) {
      notify("上一次操作还在进行中，请稍候", "info");
      return;
    }
    operating.value = true;
    busyIds.value = new Set(ids);
    try {
      const response = await axios.post(
        buildUrl(`/${action}`),
        {
          backend: init?.backend || "auto",
          target_ids: ids,
          // 声明「当前会话正在用哪台」：后端会因此在目标命中它时回 409，
          // 避免前端 is_current 标记滞后时把正在用的沙箱顺手停掉
          ...(init?.currentInstanceId
            ? { current_instance_id: init.currentInstanceId }
            : {}),
        },
        { headers: authHeaders?.() }
      );
      const result = response.data?.data || {};
      const succeeded = Number(result.succeeded || 0);
      const failed = Number(result.failed || 0);
      if (failed > 0) {
        notify(
          `${action === "stop" ? "停止" : "重启"}完成：成功 ${succeeded} 台，失败 ${failed} 台`,
          "warning"
        );
      } else {
        notify(
          `${action === "stop" ? "已停止" : "已重启"} ${succeeded} 台沙箱`,
          "success"
        );
      }
      await fetchMySandboxes(init);
    } catch (exc: any) {
      const detail = exc?.response?.data?.detail;
      notify(
        detail?.message || detail || (action === "stop" ? "停止沙箱失败" : "重启沙箱失败"),
        "error"
      );
    } finally {
      operating.value = false;
      busyIds.value = new Set();
    }
  }

  const stopSandboxes = (
    ids: string[],
    init?: { backend?: string; currentInstanceId?: string | null }
  ) => runAction("stop", ids, init);

  const restartSandboxes = (
    ids: string[],
    init?: { backend?: string; currentInstanceId?: string | null }
  ) => runAction("restart", ids, init);

  /** 弹层回填台数（只在列表已由弹层自己刷新过时使用）。 */
  const applyCount = (total: number) => {
    if (!Number.isFinite(total) || total < 0) return;
    countOverride.value = Math.floor(total);
    lastFetchedAt.value = Date.now();
  };

  /** 换会话 / 关闭面板时清掉计数，避免把上一轮的台数带过来。 */
  const resetMySandboxes = () => {
    snapshot.value = null;
    error.value = "";
    countOverride.value = null;
    lastFetchedAt.value = 0;
  };

  return {
    snapshot,
    items,
    counts,
    count,
    available,
    loading,
    operating,
    busyIds,
    error,
    fetchMySandboxes,
    refreshCount,
    stopSandboxes,
    restartSandboxes,
    applyCount,
    resetMySandboxes,
  };
}
