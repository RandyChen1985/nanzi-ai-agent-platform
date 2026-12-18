<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-[9999] flex justify-end bg-gray-900/40 backdrop-blur-sm"
      @click.self="close"
    >
      <div class="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl">
        <!-- 头部 -->
        <div class="flex shrink-0 items-start justify-between border-b border-gray-100 px-6 py-4">
          <div>
            <h2 class="text-base font-bold text-gray-900">LDAP 连接诊断</h2>
            <p class="mt-0.5 text-xs text-gray-400">
              读的是已保存的配置 —— 改完先保存再测，否则测的还是上一份
            </p>
          </div>
          <button class="rounded-lg p-2 transition-colors hover:bg-gray-100" @click="close">
            <span class="text-lg leading-none text-gray-400">×</span>
          </button>
        </div>

        <!-- 动作条 -->
        <div class="flex shrink-0 flex-wrap items-center gap-2 border-b border-gray-100 px-6 py-3">
          <button
            type="button"
            class="rounded-lg bg-primary px-3 py-1.5 text-sm font-semibold text-white transition-colors hover:bg-primary-dark disabled:opacity-50"
            :disabled="busy"
            @click="runTest"
          >
            {{ busy && mode === 'test' ? '测试中…' : '测试连接' }}
          </button>
          <button
            type="button"
            class="rounded-lg border border-gray-200 px-3 py-1.5 text-sm font-medium text-gray-600 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
            :disabled="busy"
            @click="runPreview"
          >
            {{ busy && mode === 'preview' ? '读取中…' : '预览可登录用户（前 20 条）' }}
          </button>
          <button
            v-if="rawJson"
            type="button"
            class="ml-auto rounded-lg border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-600 transition-colors hover:border-primary hover:text-primary"
            @click="copyJson"
          >
            {{ copied ? '已复制' : '复制完整响应' }}
          </button>
        </div>

        <!-- 内容 -->
        <div class="flex-1 space-y-4 overflow-y-auto px-6 py-4">
          <p v-if="!hasResult && !error" class="py-10 text-center text-sm text-gray-400">
            点上方「测试连接」跑一次连接与检索；或「预览可登录用户」看目录里有哪些人
          </p>

          <div
            v-if="error"
            class="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm leading-relaxed text-rose-700"
          >
            <p class="font-semibold">请求失败</p>
            <p class="mt-1 break-all font-mono text-xs">{{ error }}</p>
          </div>

          <!-- 测试连接：分步 -->
          <div v-if="mode === 'test' && testResult" class="space-y-3">
            <div
              class="rounded-xl border p-3"
              :class="testResult.ok
                ? 'border-emerald-200 bg-emerald-50/70'
                : 'border-rose-200 bg-rose-50/70'"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-bold" :class="testResult.ok ? 'text-emerald-700' : 'text-rose-700'">
                  {{ testResult.ok ? '连接成功' : '连接失败' }}
                </span>
                <span class="text-xs text-gray-500">用时 {{ elapsedMs }}ms</span>
                <span v-if="testResult.user_count != null" class="text-xs text-gray-500">
                  · 根 DN 下 {{ testResult.user_count }} 个用户对象
                </span>
              </div>

              <ol class="mt-2 space-y-1.5">
                <li
                  v-for="(step, i) in testResult.steps || []"
                  :key="`${step.step}-${i}`"
                  class="flex items-start gap-2 text-[12.5px] leading-relaxed"
                >
                  <span
                    class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] font-bold text-white"
                    :class="step.ok ? 'bg-emerald-500' : 'bg-rose-500'"
                  >{{ step.ok ? '✓' : '✕' }}</span>
                  <span class="min-w-0">
                    <span class="font-mono text-gray-700">{{ step.step }}</span>
                    <span v-if="step.detail" class="ml-1.5 break-all text-gray-500">{{ step.detail }}</span>
                  </span>
                </li>
              </ol>
            </div>

            <div v-if="testResult.samples?.length" class="rounded-xl border border-gray-200 p-3">
              <p class="mb-1.5 text-xs font-semibold text-gray-600">抽样映射结果</p>
              <div class="space-y-1 font-mono text-[11.5px] text-gray-600">
                <div v-for="s in testResult.samples" :key="s.dn" class="truncate" :title="s.dn">
                  {{ s.user_name }} <span class="text-gray-400">←</span> {{ s.dn }}
                </div>
              </div>
            </div>
          </div>

          <!-- 预览用户 -->
          <div v-if="mode === 'preview' && previewResult" class="space-y-3">
            <p class="text-xs text-gray-500">
              目录中共 {{ previewResult.total }} 人，其中
              <strong class="text-gray-800">{{ previewResult.unsynced }}</strong> 人未在平台开通。
              下面只显示前 {{ previewList.length }} 条。
            </p>
            <div
              v-if="previewResult.truncated"
              class="rounded-lg border-l-[3px] border-rose-400 bg-rose-50 px-3 py-2 text-[11.5px] leading-relaxed text-rose-700"
            >
              ⚠ 目录返回达 {{ previewResult.directory_limit || 5000 }} 条上限，接口只取到前 {{ previewResult.directory_limit || 5000 }} 人（本表只展示前 {{ previewList.length }} 条），上方「共 X 人」不是目录完整人数 —— 请缩小用户过滤器或根 DN 后再试。
            </div>
            <!-- 检索到但映射不出登录名：不解释的话，这个页面显示「0 人」，
                 而参数页的「试算可登录人数」是 16 —— 两个数对不上，看不出是映射配错了 -->
            <div
              v-if="previewResult.unmappable > 0"
              class="rounded-lg border-l-[3px] border-amber-400 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-800"
            >
              另外有 <strong>{{ previewResult.unmappable }}</strong> 个目录对象<strong>映射不出登录名</strong>，已排除在列表外。<br />
              字段映射里「平台字段 <code class="rounded bg-white px-1 font-mono">user_name</code> ← 目录属性
              <code class="rounded bg-white px-1 font-mono">{{ previewResult.search_attr }}</code>」——
              这个目录里没有 <code class="rounded bg-white px-1 font-mono">{{ previewResult.search_attr }}</code> 这个属性。<br />
              去「同步 LDAP 用户 › 字段映射」把<strong>右端</strong>换成目录真实存在的属性
              （OpenLDAP 常用 <code class="rounded bg-white px-1 font-mono">uid</code>，AD 用
              <code class="rounded bg-white px-1 font-mono">sAMAccountName</code>）再试。
            </div>
            <div class="overflow-hidden rounded-xl border border-gray-200">
              <table class="min-w-full divide-y divide-gray-100 text-[12.5px]">
                <thead class="bg-gray-50">
                  <tr>
                    <th class="px-2 py-1.5 text-left text-[11px] font-semibold text-gray-500">账号 / 姓名</th>
                    <th class="px-2 py-1.5 text-left text-[11px] font-semibold text-gray-500">邮箱</th>
                    <th class="px-2 py-1.5 text-left text-[11px] font-semibold text-gray-500">状态</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-50">
                  <tr v-for="u in previewList" :key="u.user_name">
                    <td class="px-2 py-1.5">
                      <span class="font-semibold text-gray-800">{{ u.user_name }}</span>
                      <span class="ml-1 text-gray-400">{{ u.real_name }}</span>
                    </td>
                    <td class="px-2 py-1.5 text-gray-600">{{ u.email || '—' }}</td>
                    <td class="px-2 py-1.5">
                      <span
                        class="rounded border px-1.5 py-0.5 text-[10px] font-semibold"
                        :class="u.disabled_in_dir
                          ? 'border-rose-200 bg-rose-50 text-rose-600'
                          : u.is_synced
                            ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                            : 'border-gray-200 bg-gray-100 text-gray-500'"
                      >{{ u.disabled_in_dir ? '目录已停用' : u.is_synced ? '已开通' : '未开通' }}</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- 原始响应：调试要看的就是这个 -->
          <details v-if="rawJson" class="rounded-xl border border-gray-200">
            <summary class="cursor-pointer select-none px-3 py-2 text-xs font-semibold text-gray-600">
              完整响应 JSON（{{ rawBytes }} 字节，点开可全选复制）
            </summary>
            <pre class="max-h-[420px] overflow-auto border-t border-gray-100 bg-gray-900 px-3 py-2 text-[11px] leading-relaxed text-gray-100">{{ rawJson }}</pre>
          </details>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import axios from "../utils/axios";

/**
 * LDAP 连接诊断抽屉。
 *
 * 为什么要抽屉而不是页面内联提示：连接失败时最需要的是**完整响应**——
 * 是 DNS 解析不出来、TLS 握手失败、服务账号绑不上、还是根 DN 检索不到，
 * 分步列表能给结论，原始 JSON 才够贴进工单或对照 ldapsearch 的输出。
 */
const props = defineProps<{ visible: boolean; initialMode?: 'test' | 'preview' }>();
const emit = defineEmits<{ (e: "close"): void }>();

const mode = ref<"test" | "preview" | null>(null);
const busy = ref(false);
const error = ref("");
const testResult = ref<any>(null);
const previewResult = ref<any>(null);
const elapsedMs = ref(0);
const rawJson = ref("");
const copied = ref(false);

const hasResult = computed(() => Boolean(testResult.value || previewResult.value));
const previewList = computed(() => (previewResult.value?.items || []).slice(0, 20));
const rawBytes = computed(() => new Blob([rawJson.value]).size);

function setRaw(data: unknown) {
  rawJson.value = JSON.stringify(data, null, 2);
  copied.value = false;
}

async function runTest() {
  busy.value = true;
  mode.value = "test";
  error.value = "";
  testResult.value = null;
  const started = performance.now();
  try {
    const res = await axios.post("/api/portal/auth/ldap/test");
    testResult.value = res.data?.data || null;
    setRaw(res.data);
  } catch (e: any) {
    const detail = e?.response?.data?.detail;
    error.value = typeof detail === "string" ? detail : String(e?.message || e);
    setRaw(e?.response?.data ?? { message: error.value });
  } finally {
    elapsedMs.value = Math.round(performance.now() - started);
    busy.value = false;
  }
}

async function runPreview() {
  busy.value = true;
  mode.value = "preview";
  error.value = "";
  previewResult.value = null;
  try {
    const res = await axios.get("/api/portal/management/ldap-users");
    previewResult.value = res.data?.data || null;
    setRaw(res.data);
  } catch (e: any) {
    const detail = e?.response?.data?.detail;
    error.value = typeof detail === "string" ? detail : String(e?.message || e);
    setRaw(e?.response?.data ?? { message: error.value });
  } finally {
    busy.value = false;
  }
}

async function copyJson() {
  try {
    await navigator.clipboard.writeText(rawJson.value);
    copied.value = true;
    setTimeout(() => { copied.value = false; }, 1500);
  } catch {
    /* 剪贴板被拒（非 https / 无权限）时用户可手动全选 pre 里的内容 */
  }
}

function close() {
  emit("close");
}

watch(
  () => props.visible,
  (open) => {
    if (!open) return;
    // 打开即跑：默认连接测试；从「预览可登录用户」进来的直接列人
    if (props.initialMode === 'preview') void runPreview();
    else void runTest();
  },
);
</script>
