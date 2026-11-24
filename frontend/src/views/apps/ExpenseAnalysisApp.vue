<template>
  <div class="flex min-h-0 flex-col gap-0">
    <div class="mb-3 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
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
        <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">费用分析</h1>
        <p class="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
          基于已发布能力给出费用概览与异常提示，结果只读、可追溯
        </p>
      </div>
      <span
        class="inline-flex shrink-0 items-center rounded-full px-2.5 py-1 text-[11px] font-semibold"
        :class="
          channelReady
            ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300'
            : 'bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200'
        "
      >
        {{ channelReady ? '可分析' : gateLoading ? '检查中…' : '暂不可用' }}
      </span>
    </div>

    <!-- 顶部分区（对齐任务调度台蓝下划线） -->
    <div
      class="mb-4 flex items-center overflow-x-auto border-b border-gray-200 [scrollbar-width:none] dark:border-gray-800 [&::-webkit-scrollbar]:hidden"
    >
      <button
        type="button"
        class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:px-4 sm:text-sm"
        :class="
          activeTab === 'analyze'
            ? 'border-blue-600 text-blue-600'
            : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'
        "
        @click="activeTab = 'analyze'"
      >
        分析
      </button>
      <button
        type="button"
        class="flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-xs font-medium transition-colors sm:px-4 sm:text-sm"
        :class="
          activeTab === 'history'
            ? 'border-blue-600 text-blue-600'
            : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'
        "
        @click="activeTab = 'history'; loadRecentExecutions()"
      >
        近期记录
        <span
          v-if="recentExecutions.length"
          class="rounded-full bg-blue-100 px-1.5 py-0.5 text-[10px] font-semibold text-blue-700 dark:bg-blue-900/50 dark:text-blue-300"
        >
          {{ recentExecutions.length }}
        </span>
      </button>
    </div>

    <div v-if="activeTab === 'analyze'" class="space-y-3">
      <div
        v-if="!gateLoading && !gateOk"
        class="rounded-2xl border border-amber-200/80 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-900/40 dark:bg-amber-950/30 dark:text-amber-100"
      >
        {{ gateFriendlyMessage }}
      </div>

      <section class="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-800 dark:bg-gray-950/40">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">提出分析问题</h2>
          <span class="text-[11px] text-gray-400">{{ invokeHint }}</span>
        </div>
        <textarea
          v-model="prompt"
          rows="3"
          placeholder="例如：本月费用有哪些异常？与上月相比如何？"
          class="mt-3 w-full rounded-xl border border-gray-200 bg-white px-3 py-2.5 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100"
          :disabled="invoking"
        />
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <button
            type="button"
            class="rounded-lg px-3.5 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-gray-300 dark:disabled:bg-gray-700"
            :class="canInvoke ? 'bg-blue-600 hover:bg-blue-700' : 'bg-gray-300 dark:bg-gray-700'"
            :disabled="!canInvoke || invoking"
            @click="runInvoke"
          >
            {{ invoking ? '分析中…' : '开始分析' }}
          </button>
          <span v-if="invoking" class="text-xs text-gray-400">约需数十秒，请稍候…</span>
        </div>

        <div
          v-if="invokeError"
          class="mt-3 rounded-xl border border-rose-100 bg-rose-50 px-3 py-2.5 text-sm text-rose-700 dark:border-rose-900/40 dark:bg-rose-950/30 dark:text-rose-300"
          role="alert"
        >
          {{ invokeError }}
          <button
            type="button"
            class="ml-2 text-xs font-semibold underline underline-offset-2"
            @click="activeTab = 'history'; loadRecentExecutions()"
          >
            查看近期记录
          </button>
        </div>

        <div
          v-if="resultContent"
          class="mt-3 space-y-2 rounded-xl border border-gray-100 bg-gray-50 px-3.5 py-3 dark:border-gray-800 dark:bg-gray-900/50"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-xs font-semibold text-gray-500">分析结果</span>
            <button
              v-if="executionId"
              type="button"
              class="text-[10px] text-gray-400 hover:text-gray-600"
              title="复制追踪编号"
              @click="copyExecutionId(executionId)"
            >
              复制追踪编号
            </button>
          </div>
          <div class="whitespace-pre-wrap text-sm leading-6 text-gray-800 dark:text-gray-100">{{ resultContent }}</div>
        </div>
      </section>
    </div>

    <div v-else class="rounded-2xl border border-gray-200 bg-white shadow-sm dark:border-gray-800 dark:bg-gray-950/40">
      <div v-if="!recentExecutions.length" class="mx-4 my-8 rounded-xl border border-dashed border-gray-200 py-10 text-center dark:border-gray-700">
        <p class="text-sm text-gray-500">还没有分析记录</p>
        <button
          type="button"
          class="mt-3 text-xs font-semibold text-blue-600 hover:text-blue-800"
          @click="activeTab = 'analyze'"
        >
          去发起一次分析
        </button>
      </div>
      <ul v-else class="divide-y divide-gray-100 dark:divide-gray-800">
        <li
          v-for="row in recentExecutions"
          :key="row.execution_id"
          class="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm"
        >
          <div class="min-w-0">
            <div class="truncate text-sm font-medium text-gray-800 dark:text-gray-100">
              {{ formatTime(row.created_at) }}
            </div>
            <div class="mt-0.5 text-[11px] text-gray-400">
              {{ historyStatusLabel(row.status) }}
              <button
                type="button"
                class="ml-1 underline-offset-2 hover:underline"
                title="复制追踪编号"
                @click="copyExecutionId(row.execution_id)"
              >
                复制编号
              </button>
            </div>
          </div>
          <span
            class="inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold"
            :class="historyStatusClass(row.status)"
          >
            {{ historyStatusLabel(row.status) }}
          </span>
        </li>
      </ul>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import axios from "@/utils/axios"
import { appCenterApi, type AppExecutionListItem } from "@/api/appCenter"

const APP_ID = "expense"
const router = useRouter()

const activeTab = ref<"analyze" | "history">("analyze")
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
const canInvoke = computed(() => channelReady.value && !invoking.value)

const gateFriendlyMessage = computed(() => {
  if (gateCode.value === "runtime_disabled") return "此应用已暂停服务，请联系管理员启用后再试。"
  if (gateCode.value === "agent_unbound" || (gateOk.value && !boundAgentId.value)) {
    return "功能配置中，请联系管理员绑定分析能力后再使用。"
  }
  if (gateCode.value === "open_denied") return "当前账号无权打开此应用。"
  if (gateCode.value) return gateMessage.value || "暂时无法使用，请稍后重试。"
  return gateMessage.value || "暂时无法使用"
})

const invokeHint = computed(() => {
  if (!gateOk.value) return "完成可用性检查后可分析"
  if (!boundAgentId.value) return "等待管理员完成配置"
  return "结果可在「近期记录」中回看"
})

function detailFromError(err: unknown): { code?: string; message?: string } {
  const detail = (err as { response?: { data?: { detail?: { code?: string; message?: string } | string } } })
    ?.response?.data?.detail
  if (detail && typeof detail === "object") return detail
  if (typeof detail === "string") return { message: detail }
  return {}
}

function formatTime(value?: string | null) {
  if (!value) return "—"
  try {
    return new Date(value).toLocaleString()
  } catch {
    return value
  }
}

async function copyExecutionId(id: string) {
  const text = String(id || "").trim()
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    /* ignore clipboard failures */
  }
}

function historyStatusLabel(status: string) {
  const map: Record<string, string> = {
    pending: "进行中",
    running: "进行中",
    success: "成功",
    failed: "失败",
    timeout: "超时",
    awaiting: "等待中",
  }
  return map[status] || status || "—"
}

function historyStatusClass(status: string) {
  if (status === "success") return "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300"
  if (status === "timeout" || status === "failed") return "bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300"
  if (status === "pending" || status === "running" || status === "awaiting") {
    return "bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
  }
  return "bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300"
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

const INVOKE_POLL_MS = 1500
const INVOKE_POLL_MAX = 120

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function runInvoke() {
  if (!canInvoke.value || invoking.value) return
  invoking.value = true
  invokeError.value = ""
  resultContent.value = ""
  executionId.value = ""
  conversationId.value = ""
  try {
    const started = await appCenterApi.invokeApp(APP_ID, {
      prompt: prompt.value.trim() || null,
    })
    executionId.value = String(started.execution_id || "")
    if (!executionId.value) {
      invokeError.value = "未能创建分析任务，请重试"
      return
    }
    let finalStatus = String(started.status || "pending")
    for (let i = 0; i < INVOKE_POLL_MAX; i += 1) {
      if (finalStatus !== "pending" && finalStatus !== "running") break
      await sleep(INVOKE_POLL_MS)
      const data = await appCenterApi.getInvokeResult(APP_ID, executionId.value)
      finalStatus = String(data.status || "")
      conversationId.value = String(data.conversation_id || conversationId.value || "")
      if (finalStatus === "success") {
        resultContent.value = String(data.content || "")
        if (!resultContent.value) invokeError.value = "分析完成，但没有返回内容"
        void loadRecentExecutions()
        return
      }
      if (finalStatus === "timeout" || data.error_code === "invoke_timeout") {
        invokeError.value = "分析耗时较长，请稍候重试"
        void loadRecentExecutions()
        return
      }
      if (finalStatus === "failed" || finalStatus === "awaiting") {
        invokeError.value = data.message || "分析未能完成，请稍后重试"
        void loadRecentExecutions()
        return
      }
    }
    invokeError.value = "分析仍在进行，可到「近期记录」查看"
  } catch (err: unknown) {
    const detail = detailFromError(err)
    const httpStatus = (err as { response?: { status?: number } })?.response?.status
    if (detail.code === "invoke_timeout" || httpStatus === 504) {
      invokeError.value = "分析耗时较长，请稍候重试"
    } else {
      invokeError.value = detail.message || "调用失败"
    }
  } finally {
    invoking.value = false
    void loadRecentExecutions()
  }
}
</script>
