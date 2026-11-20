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
          只读样板：用于验证应用中心打开 → 通道②调已发布 Agent → 结果可追溯。当前尚未接线，不查询真实账本。
        </p>
      </div>
      <span class="inline-flex shrink-0 items-center rounded-lg bg-blue-50 px-2.5 py-1 text-xs font-semibold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300">
        示意 · 待接通道②
      </span>
    </header>

    <p class="text-xs text-gray-400 dark:text-gray-500">
      app_id：<code class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[11px] text-gray-700 dark:bg-gray-800 dark:text-gray-300">{{ APP_ID }}</code>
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
      <p class="mt-1 text-xs leading-5 text-gray-500 dark:text-gray-400">
        打开时向服务端预检可信 <code class="font-mono">app_id</code>、登录态与运行停用。通道②调用仍待 P0-1。
      </p>
      <p class="mt-2 text-xs" :class="gateOk ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'">
        {{ gateLabel }}
      </p>
    </section>

    <section class="rounded-xl border border-gray-200/80 bg-white p-4 shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
      <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">Agent 分析（通道②）</h2>
      <p class="mt-1 text-xs leading-5 text-gray-500 dark:text-gray-400">
        下一步（P0-1）：经门禁后调用已发布 Agent，展示摘要与执行编号。本页不提交业务写回。
      </p>
      <div class="mt-3 flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="cursor-not-allowed rounded-lg bg-gray-200 px-3 py-1.5 text-xs font-semibold text-gray-500 dark:bg-gray-800 dark:text-gray-400"
          disabled
        >
          分析费用（待接线）
        </button>
        <span class="text-[11px] text-gray-400">接线后将显示 execution / conversation id</span>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import axios from "@/utils/axios"

/** 与目录 catalog.id 对齐的稳定 App 身份（ADR §3.3.1） */
export const APP_ID = "expense"

const router = useRouter()

const gateLoading = ref(true)
const gateOk = ref(false)
const gateCode = ref<string | null>(null)
const gateMessage = ref("")

const gateLabel = computed(() => {
  if (gateLoading.value) return "正在预检运行门禁…"
  if (gateOk.value) return "门禁通过：可调用（Agent 尚未绑定 / 通道②未接）"
  if (gateCode.value) return `门禁未通过：${gateCode.value}${gateMessage.value ? ` · ${gateMessage.value}` : ""}`
  return gateMessage.value || "门禁预检失败"
})

const overviewCards = [
  { label: "本月费用（示意）", value: "—", hint: "未接数据源" },
  { label: "异常笔数（示意）", value: "—", hint: "待 Agent 摘要" },
  { label: "对比上月（示意）", value: "—", hint: "只读，无写回" },
]

onMounted(async () => {
  try {
    const { data } = await axios.post(`/api/portal/app-center/apps/${APP_ID}/gate`, {
      require_agent_binding: false,
    })
    gateOk.value = Boolean(data?.ok)
    gateCode.value = null
    gateMessage.value = ""
  } catch (err: unknown) {
    gateOk.value = false
    const detail = (err as { response?: { data?: { detail?: { code?: string; message?: string } } } })
      ?.response?.data?.detail
    gateCode.value = detail?.code ?? "request_failed"
    gateMessage.value = detail?.message ?? "请求失败"
  } finally {
    gateLoading.value = false
  }
})
</script>
