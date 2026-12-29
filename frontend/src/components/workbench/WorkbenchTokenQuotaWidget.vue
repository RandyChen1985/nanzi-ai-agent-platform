<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "我的 Token 配额" }}
      </h2>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新配额"
        @click="loadQuota"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </div>

    <div class="flex flex-1 flex-col justify-between p-3.5">
      <div
        v-if="errorMsg"
        class="mb-2 flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ errorMsg }}</span>
        <button
          type="button"
          class="shrink-0 font-semibold underline disabled:opacity-50"
          :disabled="loading"
          @click="loadQuota"
        >
          重试
        </button>
      </div>

      <div v-if="loading && !quota" class="h-24 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />

      <template v-else-if="quota">
        <div class="flex items-center gap-4">
          <svg class="h-20 w-20 shrink-0" viewBox="0 0 88 88" aria-hidden="true">
            <circle cx="44" cy="44" r="35" fill="none" stroke="currentColor" class="text-gray-100 dark:text-gray-800" stroke-width="9" />
            <circle
              cx="44"
              cy="44"
              r="35"
              fill="none"
              :stroke="ringColor"
              stroke-width="9"
              stroke-linecap="round"
              :stroke-dasharray="220"
              :stroke-dashoffset="ringOffset"
              transform="rotate(-90 44 44)"
            />
            <text x="44" y="42" text-anchor="middle" font-size="14" font-weight="700" class="fill-gray-900 dark:fill-gray-100">
              {{ ringLabel }}
            </text>
            <text x="44" y="56" text-anchor="middle" font-size="9.5" class="fill-gray-400">
              {{ quota.limit_tokens != null ? "已用配额" : "本月已用" }}
            </text>
          </svg>

          <div class="min-w-0 flex-1 space-y-1.5">
            <div class="flex items-baseline justify-between gap-2">
              <span class="text-xs text-gray-500 dark:text-gray-400">本月累计消耗</span>
              <span class="text-base font-bold tabular-nums text-gray-900 dark:text-gray-100">
                {{ formatTokenCompact(quota.used_tokens) }}
              </span>
            </div>
            <div class="flex items-baseline justify-between gap-2 text-xs">
              <span class="text-gray-400">月度上限</span>
              <span class="font-semibold tabular-nums text-gray-700 dark:text-gray-200">
                {{ quota.is_admin_bypass ? "管理员豁免" : quota.limit_tokens != null ? formatTokenCompact(quota.limit_tokens) : "不限额" }}
              </span>
            </div>
            <div v-if="quota.remaining_tokens != null" class="flex items-baseline justify-between gap-2 text-xs">
              <span class="text-gray-400">剩余可用</span>
              <span class="font-semibold tabular-nums text-emerald-600 dark:text-emerald-400">
                {{ formatTokenCompact(quota.remaining_tokens) }}
              </span>
            </div>
          </div>
        </div>

        <div class="mt-3 flex items-center justify-between border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800">
          <span class="truncate">来源：{{ sourceLabel }}</span>
          <button
            type="button"
            class="shrink-0 font-medium text-primary hover:underline"
            @click="$emit('navigate', '/dashboard/personal?tab=tokens', false)"
          >
            消耗明细 →
          </button>
        </div>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { formatTokenCompact } from "@/utils/tokenFormat"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface QuotaStatus {
  period: string
  period_start: string
  period_end: string
  used_tokens: number
  limit_tokens: number | null
  remaining_tokens: number | null
  source: string
  source_label?: string | null
  is_admin_bypass: boolean
}

defineProps<{ widget: WorkbenchWidget }>()
defineEmits<{
  (e: "navigate", url: string, newTab: boolean): void
}>()

const quota = ref<QuotaStatus | null>(null)
const loading = ref(false)
const errorMsg = ref("")
let loadSeq = 0

const usagePercent = computed(() => {
  if (!quota.value || quota.value.limit_tokens === null || quota.value.limit_tokens === undefined) {
    return null
  }
  if (quota.value.limit_tokens <= 0) return 100
  return Math.min(100, Math.round((quota.value.used_tokens / quota.value.limit_tokens) * 100))
})

const ringOffset = computed(() => {
  const pct = usagePercent.value ?? 18
  return Math.round(220 - (220 * pct) / 100)
})

const ringColor = computed(() => {
  const pct = usagePercent.value
  if (pct === null) return "#1677ff"
  if (pct >= 90) return "#dc2626"
  if (pct >= 75) return "#d97706"
  return "#1677ff"
})

const ringLabel = computed(() => {
  if (usagePercent.value !== null) return `${usagePercent.value}%`
  return formatTokenCompact(quota.value?.used_tokens ?? 0)
})

const sourceLabel = computed(() => {
  if (!quota.value) return "--"
  if (quota.value.source_label) return quota.value.source_label
  const map: Record<string, string> = {
    user: "个人专属配额",
    role: "角色模板配额",
    system: "系统默认配额",
    unlimited: "不限额",
    admin_bypass: "管理员不限额",
  }
  return map[quota.value.source] || quota.value.source
})

async function loadQuota() {
  const seq = ++loadSeq
  loading.value = true
  errorMsg.value = ""
  try {
    const res = await axios.get("/api/portal/quota/me")
    if (seq !== loadSeq) return
    quota.value = (res.data?.data || res.data) as QuotaStatus
  } catch {
    if (seq !== loadSeq) return
    errorMsg.value = "暂时无法获取个人配额信息"
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadQuota()
  })
}

onMounted(() => {
  void loadQuota()
})

onBeforeUnmount(() => {
  loadSeq += 1
})
</script>
