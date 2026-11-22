<template>
  <div class="space-y-3 sm:space-y-4">
    <header class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div class="min-w-0">
        <button
          type="button"
          class="mb-2 inline-flex items-center gap-1 text-xs font-medium text-gray-500 hover:text-blue-600 dark:text-gray-400 dark:hover:text-blue-400"
          @click="router.push('/dashboard/app-center')"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M15 18l-6-6 6-6" />
          </svg>
          返回应用中心
        </button>
        <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">
          费用分析
        </h1>
        <p class="mt-1 max-w-2xl text-sm leading-6 text-gray-500 dark:text-gray-400">
          只读样板：打开 → 门禁 → 通道②调已发布 Agent → 结果与执行编号可追溯。不写回业务权威源。
        </p>
      </div>
      <span
        class="inline-flex shrink-0 items-center rounded-lg px-2.5 py-1 text-xs font-semibold"
        :class="channelReady
          ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
          : 'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'"
      >
        {{ channelReady ? '通道②已就绪' : '示意 · 待绑定 Agent' }}
      </span>
    </header>

    <p class="text-xs text-gray-400 dark:text-gray-500">
      app_id：<code class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[11px] text-gray-700 dark:bg-gray-800 dark:text-gray-300">{{ APP_ID }}</code>
      <span v-if="boundAgentId" class="ml-2">
        agent：<code class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[11px] text-gray-700 dark:bg-gray-800 dark:text-gray-300">{{ boundAgentId }}</code>
      </span>
    </p>

    <section class="grid gap-2.5 sm:grid-cols-3">
      <div
        v-for="card in overviewCards"
        :key="card.label"
        class="rounded-xl border border-gray-200/80 bg-white px-3.5 py-3 shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
      >
        <div class="text-xs text-gray-400 dark:text-gray-500">{{ card.label }}</div>
        <div class="mt-1 text-xl font-bold text-gray-900 dark:text-gray-100">{{ card.value }}</div>
        <div class="mt-0.5 text-[11px] text-gray-400">{{ card.hint }}</div>
      </div>
    </section>

    <section class="rounded-xl border border-gray-200/80 bg-white p-4 shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
      <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">运行门禁（P0-0b）</h2>
      <p class="mt-2 text-xs" :class="gateOk ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'">
        {{ gateLabel }}
      </p>
      <p v-if="!boundAgentId && !gateLoading" class="mt-2 text-[11px] leading-5 text-gray-500 dark:text-gray-400">
        在 <code class="font-mono">.env</code> 配置
        <code class="font-mono">APP_CENTER_EXPENSE_AGENT_ID=&lt;已发布AgentId&gt;</code>
        后重启服务，即可启用通道②。
      </p>
    </section>

    <section class="rounded-xl border border-gray-200/80 bg-white p-4 shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
      <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">Agent 分析（通道②）</h2>
      <label class="mt-2 block">
        <span class="sr-only">分析提示</span>
        <textarea
          v-model="prompt"
          rows="2"
          placeholder="可选：自定义分析问题（留空用默认只读提示）"
          class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
        />
      </label>
      <div class="mt-3 flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="rounded-lg px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:bg-gray-300 dark:disabled:bg-gray-700"
          :class="canInvoke ? 'bg-gray-900 hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900' : 'bg-gray-300 dark:bg-gray-700'"
          :disabled="!canInvoke || invoking"
          @click="runInvoke"
        >
          {{ invoking ? '分析中…' : '分析费用' }}
        </button>
        <span class="text-[11px] text-gray-400">{{ invokeHint }}</span>
      </div>

      <div
        v-if="invokeError"
        class="mt-3 rounded-lg border border-rose-100 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900/40 dark:bg-rose-950/30 dark:text-rose-300"
        role="alert"
      >
        {{ invokeError }}
      </div>

      <div
        v-if="resultContent"
        class="mt-3 space-y-2 rounded-lg border border-gray-100 bg-gray-50 px-3 py-3 dark:border-gray-800 dark:bg-gray-900/50"
      >
        <div class="text-[11px] text-gray-500 dark:text-gray-400">
          execution_id：
          <code class="font-mono text-gray-700 dark:text-gray-300">{{ executionId || '—' }}</code>
          <span v-if="conversationId" class="ml-2">
            conversation：
            <code class="font-mono text-gray-700 dark:text-gray-300">{{ conversationId }}</code>
          </span>
        </div>
        <p class="whitespace-pre-wrap text-sm leading-6 text-gray-800 dark:text-gray-200">{{ resultContent }}</p>
      </div>
    </section>

    <section class="rounded-xl border border-gray-200/80 bg-white p-4 shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
      <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">近期执行记录</h2>
      <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">最近 50 次通道②调用（不含提示词原文）</p>
      <template v-if="recentExecutions.length">
        <div class="mt-3 overflow-x-auto">
          <table class="w-full min-w-[28rem] text-left text-xs text-gray-600 dark:text-gray-400">
            <thead>
              <tr class="border-b border-gray-100 text-[11px] text-gray-400 dark:border-gray-800">
                <th class="pb-2 pr-3 font-medium">execution_id</th>
                <th class="pb-2 pr-3 font-medium">status</th>
                <th class="pb-2 pr-3 font-medium">agent</th>
                <th class="pb-2 font-medium">时间</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in recentExecutions"
                :key="row.execution_id"
                class="border-b border-gray-50 last:border-0 dark:border-gray-800/60"
              >
                <td class="py-2 pr-3 font-mono text-[10px] text-gray-700 dark:text-gray-300">
                  {{ row.execution_id }}
                </td>
                <td class="py-2 pr-3">{{ row.status }}</td>
                <td class="py-2 pr-3 font-mono text-[10px]">{{ row.agent_id || '—' }}</td>
                <td class="py-2 whitespace-nowrap text-[10px]">{{ row.created_at || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
      <p v-else class="mt-3 text-xs text-gray-400 dark:text-gray-500">暂无执行记录</p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import axios from "@/utils/axios"
import { appCenterApi, type AppExecutionListItem } from "@/api/appCenter"

/** 与目录 catalog.id 对齐的稳定 App 身份（ADR §3.3.1） */
const APP_ID = "expense"

const router = useRouter()

const gateLoading = ref(true)
const gateOk = ref(false)
const gateCode = ref<string | null>(null)
const gateMessage = ref("")
const boundAgentId = ref<string | null>(null)

const prompt = ref("")
const invoking = ref(false)
const invokeError = ref("")
const resultContent = ref("")
const executionId = ref("")
const conversationId = ref("")
const recentExecutions = ref<AppExecutionListItem[]>([])

const channelReady = computed(() => gateOk.value && Boolean(boundAgentId.value))
const canInvoke = computed(() => channelReady.value)

const gateLabel = computed(() => {
  if (gateLoading.value) return "正在预检运行门禁…"
  if (gateOk.value) {
    return boundAgentId.value
      ? "门禁通过，已绑定 Agent，可发起通道②分析"
      : "门禁通过，但尚未绑定已发布 Agent"
  }
  if (gateCode.value) return `门禁未通过：${gateCode.value}${gateMessage.value ? ` · ${gateMessage.value}` : ""}`
  return gateMessage.value || "门禁预检失败"
})

const invokeHint = computed(() => {
  if (!gateOk.value) return "先通过运行门禁"
  if (!boundAgentId.value) return "配置 APP_CENTER_EXPENSE_AGENT_ID 后可用"
  return "结果将带 execution_id 便于追溯"
})

const overviewCards = [
  { label: "本月费用（示意）", value: "—", hint: "以 Agent 摘要为准" },
  { label: "异常笔数（示意）", value: "—", hint: "只读分析" },
  { label: "对比上月（示意）", value: "—", hint: "无业务写回" },
]

function detailFromError(err: unknown): { code?: string; message?: string } {
  const detail = (err as { response?: { data?: { detail?: { code?: string; message?: string } | string } } })
    ?.response?.data?.detail
  if (detail && typeof detail === "object") return detail
  if (typeof detail === "string") return { message: detail }
  return {}
}

async function loadRecentExecutions() {
  try {
    const { items } = await appCenterApi.listExecutions(APP_ID, 50)
    recentExecutions.value = items
  } catch {
    recentExecutions.value = []
  }
}

onMounted(async () => {
  void loadRecentExecutions()
  try {
    const { data } = await axios.get(`/api/portal/app-center/apps/${APP_ID}`)
    boundAgentId.value = data?.bound_agent_id ? String(data.bound_agent_id) : null
    gateOk.value = Boolean(data?.callable)
    gateCode.value = data?.gate_code ? String(data.gate_code) : null
    if (!gateOk.value && !gateCode.value) {
      const gate = await axios.post(`/api/portal/app-center/apps/${APP_ID}/gate`, {
        require_agent_binding: false,
      })
      gateOk.value = Boolean(gate.data?.ok)
      boundAgentId.value = gate.data?.bound_agent_id
        ? String(gate.data.bound_agent_id)
        : boundAgentId.value
    }
  } catch (err: unknown) {
    gateOk.value = false
    const detail = detailFromError(err)
    gateCode.value = detail.code ?? "request_failed"
    gateMessage.value = detail.message ?? "请求失败"
  } finally {
    gateLoading.value = false
  }
})

async function runInvoke() {
  if (!canInvoke.value || invoking.value) return
  invoking.value = true
  invokeError.value = ""
  resultContent.value = ""
  executionId.value = ""
  conversationId.value = ""
  try {
    const { data } = await axios.post(
      `/api/portal/app-center/apps/${APP_ID}/invoke`,
      { prompt: prompt.value.trim() || null },
      { timeout: 180000 },
    )
    resultContent.value = String(data?.content || "")
    executionId.value = String(data?.execution_id || data?.trace_id || "")
    conversationId.value = String(data?.conversation_id || "")
    if (!resultContent.value) {
      invokeError.value = "Agent 返回空内容"
    }
  } catch (err: unknown) {
    const detail = detailFromError(err)
    const httpStatus = (err as { response?: { status?: number } })?.response?.status
    if (detail.code === "invoke_timeout" || httpStatus === 504) {
      invokeError.value = "分析耗时较长，请稍候重试"
    } else {
      const code = detail.code ? `[${detail.code}] ` : ""
      invokeError.value = `${code}${detail.message || "调用失败"}`
    }
  } finally {
    invoking.value = false
    void loadRecentExecutions()
  }
}
</script>
