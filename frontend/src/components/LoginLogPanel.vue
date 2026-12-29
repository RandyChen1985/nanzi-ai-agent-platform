<template>
  <div class="space-y-4">
    <div
      v-if="forbidden"
      class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-6 text-center text-sm text-amber-800"
    >
      当前账号没有查看登录日志的权限（需要「用户管理 › 编辑」），请联系管理员
    </div>
    <div
      v-else-if="errorText"
      class="rounded-xl border border-rose-200 bg-rose-50 px-4 py-6 text-center text-sm text-rose-700"
    >
      {{ errorText }}
    </div>
    <template v-else>
    <!-- 筛选条：移动端两列网格，桌面端一行 -->
    <div class="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
      <input
        v-model="filters.user_name"
        type="search"
        placeholder="搜索用户名"
        class="col-span-2 w-full rounded-lg border border-gray-200 px-3 py-1.5 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 sm:col-span-1 sm:w-44"
        @keyup.enter="reload"
      />
      <select
        v-model="filters.auth_method"
        class="w-full rounded-lg border border-gray-200 px-3 py-1.5 text-sm outline-none focus:border-primary sm:w-auto"
      >
        <option value="">全部方式</option>
        <option value="ldap">LDAP 登录</option>
        <option value="oauth2">OAuth2 登录</option>
        <option value="sso">SSO 登录</option>
        <option value="local">本地账号</option>
        <option value="apikey">API Key</option>
        <option value="2fa">两步验证</option>
      </select>
      <select
        v-model="filters.success"
        class="w-full rounded-lg border border-gray-200 px-3 py-1.5 text-sm outline-none focus:border-primary sm:w-auto"
      >
        <option value="">全部结果</option>
        <option value="true">仅成功</option>
        <option value="false">仅失败</option>
      </select>
      <select
        v-model="filters.reason"
        class="col-span-2 w-full rounded-lg border border-gray-200 px-3 py-1.5 text-sm outline-none focus:border-primary sm:col-span-1 sm:w-auto"
      >
        <option value="">失败原因：全部</option>
        <option v-for="opt in REASON_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
      </select>
      <button
        type="button"
        class="w-full rounded-lg bg-primary px-3 py-1.5 text-sm font-semibold text-white transition-colors hover:bg-primary-dark disabled:opacity-50 sm:w-auto"
        :disabled="loading"
        @click="reload"
      >
        {{ loading ? "查询中…" : "查询" }}
      </button>
      <button
        type="button"
        class="w-full rounded-lg border border-gray-200 px-3 py-1.5 text-sm font-medium text-gray-600 transition-colors hover:border-primary hover:text-primary sm:w-auto"
        @click="resetFilters"
      >
        重置
      </button>
      <button
        v-if="canExport"
        type="button"
        class="col-span-2 w-full rounded-lg border border-gray-200 px-3 py-1.5 text-sm font-medium text-gray-600 transition-colors hover:border-primary hover:text-primary sm:col-span-1 sm:ml-auto sm:w-auto"
        @click="exportCsv"
      >
        导出 CSV
      </button>
    </div>

    <!-- 统计：移动端横向滑动（不丢指标、不留空档），桌面端五等分 -->
    <div class="-mx-1 flex gap-2 overflow-x-auto px-1 pb-1 sm:mx-0 sm:grid sm:grid-cols-5 sm:overflow-visible sm:px-0 sm:pb-0">
      <div
        v-for="card in statCards"
        :key="card.label"
        class="min-w-[104px] shrink-0 rounded-xl border border-gray-200 px-3 py-2 sm:min-w-0 sm:shrink"
      >
        <div class="text-lg font-bold" :class="card.tone">{{ card.value }}</div>
        <div class="whitespace-nowrap text-[11px] text-gray-400">{{ card.label }}</div>
      </div>
    </div>

    <!-- 明细：桌面端表格 -->
    <div class="hidden overflow-x-auto rounded-xl border border-gray-200 sm:block">
      <table class="min-w-full divide-y divide-gray-100 text-sm">
        <thead class="bg-gray-50">
          <tr>
            <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">时间</th>
            <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">用户</th>
            <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">方式</th>
            <th class="w-16 whitespace-nowrap px-3 py-2 text-left text-xs font-semibold text-gray-500">结果</th>
            <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">原因</th>
            <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">IP</th>
            <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">客户端</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-gray-50">
          <tr v-if="items.length === 0">
            <td colspan="7" class="px-3 py-12 text-center text-sm text-gray-400">
              {{ loading ? "加载中…" : "没有符合条件的登录记录" }}
            </td>
          </tr>
          <tr v-for="row in items" :key="row.id" class="hover:bg-gray-50/60">
            <td class="whitespace-nowrap px-3 py-2 font-mono text-xs text-gray-500">{{ row.created_at }}</td>
            <td class="px-3 py-2 text-gray-800">{{ row.user_name }}</td>
            <td class="px-3 py-2">
              <span class="whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] font-semibold" :class="methodClass(row.auth_method)">
                {{ methodLabel(row.auth_method) }}
              </span>
            </td>
            <td class="px-3 py-2">
              <span :class="row.success ? 'text-emerald-600' : 'text-rose-600'" class="text-xs font-semibold">
                {{ row.success ? "成功" : "失败" }}
              </span>
            </td>
            <td class="px-3 py-2 text-xs text-gray-600">{{ reasonLabel(row.reason) }}</td>
            <td class="px-3 py-2">
              <button
                v-if="row.client_ip"
                type="button"
                class="block max-w-[130px] truncate rounded px-1 py-0.5 text-left font-mono text-xs text-gray-500 transition-colors hover:bg-gray-100 hover:text-primary"
                :title="row.client_ip"
                @click="openCellDetail('IP 地址', row.client_ip)"
              >{{ row.client_ip }}</button>
              <span v-else class="text-xs text-gray-400">—</span>
            </td>
            <td class="px-3 py-2">
              <button
                v-if="row.user_agent"
                type="button"
                class="block max-w-[220px] truncate rounded px-1 py-0.5 text-left text-xs text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary"
                :title="row.user_agent"
                @click="openCellDetail('客户端', row.user_agent)"
              >{{ row.user_agent }}</button>
              <span v-else class="text-xs text-gray-400">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 明细：移动端卡片（表格在手机上横向挤成一团，改成一屏一条） -->
    <div class="space-y-2 sm:hidden">
      <div v-if="items.length === 0" class="rounded-xl border border-gray-200 px-4 py-10 text-center text-sm text-gray-400">
        {{ loading ? "加载中…" : "没有符合条件的登录记录" }}
      </div>
      <div
        v-for="row in items"
        :key="`m-${row.id}`"
        class="rounded-xl border border-gray-200 px-3 py-2.5"
      >
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <div class="truncate text-sm font-semibold text-gray-800">{{ row.user_name }}</div>
            <div class="mt-0.5 font-mono text-[11px] text-gray-400">{{ row.created_at }}</div>
          </div>
          <div class="flex shrink-0 items-center gap-1.5">
            <span class="whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px] font-semibold" :class="methodClass(row.auth_method)">
              {{ methodLabel(row.auth_method) }}
            </span>
            <span
              class="whitespace-nowrap text-[11px] font-bold"
              :class="row.success ? 'text-emerald-600' : 'text-rose-600'"
            >{{ row.success ? "成功" : "失败" }}</span>
          </div>
        </div>
        <div v-if="row.reason" class="mt-1.5 text-[11px] text-gray-600">
          {{ reasonLabel(row.reason) }}
        </div>
        <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px] text-gray-400">
          <span v-if="row.client_ip" class="font-mono">{{ row.client_ip }}</span>
          <span v-if="row.user_agent" class="min-w-0 truncate">{{ row.user_agent }}</span>
        </div>
      </div>
    </div>

    <div class="flex items-center justify-between text-xs text-gray-500">
      <span>已加载 {{ items.length }} 条</span>
      <button
        v-if="nextCursor"
        type="button"
        class="rounded-lg border border-gray-200 px-3 py-1.5 text-sm font-medium text-gray-600 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="loading"
        @click="loadMore"
      >
        下一页
      </button>
    </div>
    </template>

    <!-- 单元格详情：长 IP / 长 UA 在表格里被截断，点开看全文并可直接复制 -->
    <Teleport to="body">
      <div
        v-if="cellDetail"
        class="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 p-4"
        @click.self="cellDetail = null"
      >
        <div class="w-full max-w-[520px] overflow-hidden rounded-2xl bg-white shadow-2xl">
          <header class="flex items-center gap-3 border-b border-gray-100 px-5 py-3">
            <h3 class="text-[14px] font-bold text-gray-900">{{ cellDetail.label }}</h3>
            <button
              type="button"
              class="ml-auto rounded-lg px-2 py-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
              @click="cellDetail = null"
            >✕</button>
          </header>
          <div class="px-5 py-4">
            <p class="break-all rounded-lg bg-gray-50 px-3 py-2 font-mono text-[12px] leading-relaxed text-gray-700">{{ cellDetail.value }}</p>
          </div>
          <footer class="flex justify-end gap-2 border-t border-gray-100 bg-gray-50 px-5 py-3">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-4 py-1.5 text-xs text-gray-700 hover:bg-gray-50"
              @click="copyCellDetail"
            >{{ cellCopied ? '已复制' : '复制' }}</button>
            <button
              type="button"
              class="rounded-lg bg-primary px-4 py-1.5 text-xs font-semibold text-white hover:bg-primary-dark"
              @click="cellDetail = null"
            >关闭</button>
          </footer>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import axios from "../utils/axios";

/**
 * 登录日志查询面板。
 *
 * 关键行为：
 *   - 失败原因**显示中文**，不把内部码直接抛给管理员（原因码只用于筛选参数）
 *   - 游标分页（next_cursor），不用 offset —— 登录日志持续写入，深分页会拖库
 *   - 移动端不硬塞表格：7 列在 375px 宽下会把「本地账号」压成两行，
 *     改成「一屏一条」的卡片，方式与结果放同一行右上角
 */
const props = withDefaults(
  defineProps<{ canExport?: boolean }>(),
  { canExport: true },
);

interface LoginLogRow {
  id: number;
  user_id: number | null;
  user_name: string;
  auth_method: string;
  login_type: string | null;
  success: boolean;
  reason: string | null;
  client_ip: string | null;
  user_agent: string | null;
  detail: string | null;
  created_at: string | null;
}

const REASON_OPTIONS = [
  { value: "bad_credential", label: "用户名或密码错误" },
  { value: "not_provisioned", label: "未开通账号" },
  { value: "account_disabled", label: "账号已禁用" },
  { value: "account_disabled_in_dir", label: "目录已停用该账号" },
  { value: "protected_account", label: "保护账号不允许此登录方式" },
  { value: "dir_unreachable", label: "目录服务不可达" },
  { value: "bad_config", label: "登录服务配置有误" },
  { value: "filter_ambiguous", label: "检索到多个同名账号" },
  { value: "login_disabled", label: "LDAP 登录已关闭" },
  { value: "oauth2_cancelled", label: "已取消 OAuth2 授权" },
  { value: "oauth2_invalid_state", label: "OAuth2 登录请求已失效" },
  { value: "oauth2_not_configured", label: "OAuth2 登录未配置完整" },
  { value: "oauth2_invalid_request", label: "OAuth2 授权回调参数不完整" },
  { value: "oauth2_provider_error", label: "身份提供方返回错误" },
  { value: "oauth2_token_exchange_failed", label: "换取访问令牌失败" },
  { value: "oauth2_userinfo_failed", label: "读取 OAuth2 用户信息失败" },
  { value: "oauth2_invalid_identity", label: "OAuth2 用户信息缺少身份标识" },
  { value: "oauth2_temporarily_unavailable", label: "OAuth2 登录暂时不可用" },
  { value: "oauth2_provision_failed", label: "OAuth2 自动创建账号失败" },
  { value: "oauth2_email_not_verified", label: "OAuth2 邮箱未验证" },
  { value: "oauth2_account_conflict", label: "OAuth2 匹配到多个候选账号" },
  { value: "too_many_requests", label: "登录过于频繁" },
  { value: "invalid_api_key", label: "无效的 API Key" },
  { value: "2fa_failed", label: "两步验证失败" },
  { value: "error_no_password", label: "账号未设置密码" },
  { value: "pending_review", label: "待审核" },
];

const REASON_LABELS: Record<string, string> = Object.fromEntries(
  REASON_OPTIONS.map((opt) => [opt.value, opt.label]),
);

const METHOD_LABELS: Record<string, string> = {
  ldap: "LDAP",
  oauth2: "OAuth2",
  sso: "SSO",
  local: "本地",
  apikey: "API Key",
  // 两步验证的二次提交（/login/2fa）：密码已通过，卡在动态码这一步
  "2fa": "两步验证",
};

const METHOD_CLASSES: Record<string, string> = {
  ldap: "bg-violet-50 text-violet-600 border-violet-200",
  oauth2: "bg-teal-50 text-teal-700 border-teal-200",
  sso: "bg-primary/10 text-primary border-primary/20",
  local: "bg-gray-100 text-gray-500 border-gray-200",
  apikey: "bg-amber-50 text-amber-700 border-amber-200",
  "2fa": "bg-sky-50 text-sky-700 border-sky-200",
};

const filters = reactive({
  user_name: "",
  auth_method: "",
  success: "",
  reason: "",
});

const items = ref<LoginLogRow[]>([]);
const nextCursor = ref<number | null>(null);
const loading = ref(false);
const stats = ref<Record<string, any>>({});
const forbidden = ref(false)
/** 单元格详情弹层：IP / 客户端太长时点开看全文 */
const cellDetail = ref<{ label: string; value: string } | null>(null)
const cellCopied = ref(false)
const openCellDetail = (label: string, value: string) => {
  cellDetail.value = { label, value }
  cellCopied.value = false
}
async function copyCellDetail() {
  try {
    await navigator.clipboard.writeText(cellDetail.value?.value || '')
    cellCopied.value = true
    setTimeout(() => { cellCopied.value = false }, 1500)
  } catch {
    /* 非 https 下剪贴板不可用，用户可以手动选中 */
  }
};
const errorText = ref("");

const methodLabel = (method: string) => METHOD_LABELS[method] || method;
const methodClass = (method: string) => METHOD_CLASSES[method] || METHOD_CLASSES.local;
const reasonLabel = (reason: string | null) =>
  reason ? REASON_LABELS[reason] || reason : "—";

const methodCount = (method: string) => {
  const bucket = stats.value?.by_method?.[method];
  if (!bucket) return 0;
  return (bucket.success || 0) + (bucket.failure || 0);
};

/**
 * 统计卡数据。
 *
 * 五项平铺在移动端两列网格里必然最后一张独占一行 —— 改成横向滑动后
 * 既不丢指标也不留空档；桌面端仍是五等分。
 */
const statCards = computed(() => [
  { label: "今日登录成功", value: stats.value.success ?? "—", tone: "text-gray-900" },
  { label: "今日失败", value: stats.value.failure ?? "—", tone: "text-rose-600" },
  { label: "失败率", value: `${stats.value.failure_rate ?? 0}%`, tone: "text-gray-900" },
  { label: "LDAP 登录", value: methodCount("ldap"), tone: "text-gray-900" },
  { label: "SSO 登录", value: methodCount("sso"), tone: "text-gray-900" },
]);

function buildParams(withCursor = false) {
  const params: Record<string, any> = { limit: 50 };
  if (filters.user_name.trim()) params.user_name = filters.user_name.trim();
  if (filters.auth_method) params.auth_method = filters.auth_method;
  if (filters.success) params.success = filters.success === "true";
  if (filters.reason) params.reason = filters.reason;
  if (withCursor && nextCursor.value) params.cursor_id = nextCursor.value;
  return params;
}

/**
 * 统计卡文案写的是「今日」，所以查询必须带今天 00:00 的下界。
 * 不带参数时后端对整个表做 GROUP BY —— 卡片会显示「建表以来」，与文案不符。
 */
async function fetchStats() {
  try {
    const now = new Date();
    const startOfDay = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const pad = (n: number) => String(n).padStart(2, "0");
    const start =
      `${startOfDay.getFullYear()}-${pad(startOfDay.getMonth() + 1)}-${pad(startOfDay.getDate())} ` +
      "00:00:00";
    const res = await axios.get("/api/portal/management/login-logs/stats", {
      params: { start },
    });
    stats.value = res.data?.data || {};
  } catch {
    stats.value = {};
  }
}

async function reload() {
  loading.value = true;
  nextCursor.value = null;
  forbidden.value = false;
  errorText.value = "";
  try {
    const res = await axios.get("/api/portal/management/login-logs", {
      params: buildParams(false),
    });
    items.value = res.data?.data?.items || [];
    nextCursor.value = res.data?.data?.next_cursor ?? null;
    await fetchStats();
  } catch (e: any) {
    items.value = [];
    nextCursor.value = null;
    // 403 是「没权限」，不能显示成「没有登录记录」——两者对管理员含义完全不同
    if (e?.response?.status === 403) forbidden.value = true;
    else errorText.value = e?.response?.data?.detail || "登录日志读取失败";
  } finally {
    loading.value = false;
  }
}

async function loadMore() {
  if (!nextCursor.value) return;
  loading.value = true;
  try {
    const res = await axios.get("/api/portal/management/login-logs", {
      params: buildParams(true),
    });
    items.value = [...items.value, ...(res.data?.data?.items || [])];
    nextCursor.value = res.data?.data?.next_cursor ?? null;
  } catch {
    /* 翻页失败保持现状，用户可再点一次 */
  } finally {
    loading.value = false;
  }
}

function resetFilters() {
  filters.user_name = "";
  filters.auth_method = "";
  filters.success = "";
  filters.reason = "";
  reload();
}

async function exportCsv() {
  // 直接走浏览器下载，让后端设 Content-Disposition（带 BOM，Excel 打开不乱码）
  const params = new URLSearchParams();
  const p = buildParams(false);
  delete p.limit;
  Object.entries(p).forEach(([k, v]) => params.append(k, String(v)));
  window.open(`/api/portal/management/login-logs/export?${params.toString()}`, "_blank");
}

onMounted(reload);
</script>
