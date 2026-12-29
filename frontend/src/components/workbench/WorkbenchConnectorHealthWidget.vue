<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 22v-5" />
          <path d="M9 8V2" />
          <path d="M15 8V2" />
          <path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "连接器与引擎健康" }}
      </h2>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="重新探测"
        @click="probeAll(true)"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </div>

    <div class="flex flex-1 flex-col justify-between p-3.5">
      <div v-if="loading && !nodes.length" class="grid grid-cols-2 gap-2">
        <div class="h-14 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-14 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div v-else class="grid grid-cols-2 gap-2">
        <div
          v-for="node in nodes"
          :key="node.id"
          class="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-2"
          :class="
            node.status === 'ok'
              ? 'border-gray-100 bg-gray-50/70 dark:border-gray-800 dark:bg-gray-800/40'
              : node.status === 'error'
                ? 'border-red-200 bg-red-50/60 dark:border-red-900/50 dark:bg-red-950/30'
                : 'border-amber-200 bg-amber-50/60 dark:border-amber-900/50 dark:bg-amber-950/30'
          "
        >
          <div class="min-w-0">
            <div class="truncate text-xs font-semibold text-gray-900 dark:text-gray-100">
              {{ node.name }}
            </div>
            <div class="truncate text-[10.5px] text-gray-400">
              {{ node.detail }}
            </div>
          </div>
          <span
            class="shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
            :class="
              node.status === 'ok'
                ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-400'
                : node.status === 'error'
                  ? 'bg-red-100 text-red-700 dark:bg-red-950/60 dark:text-red-300'
                  : 'bg-amber-100 text-amber-700 dark:bg-amber-950/60 dark:text-amber-300'
            "
          >
            {{ node.badge }}
          </span>
        </div>
      </div>

      <div class="mt-3 flex items-center justify-between gap-2 border-t border-gray-100 pt-2 text-[11px] text-gray-400 dark:border-gray-800">
        <div class="flex items-center gap-2.5">
          <span>正常 {{ okCount }} / {{ nodes.length }}</span>
          <button
            v-if="widget.hide_header"
            type="button"
            class="hover:text-primary disabled:opacity-50"
            :disabled="loading"
            @click="probeAll(true)"
          >
            {{ loading ? "探测中…" : "重新探测" }}
          </button>
        </div>
        <button
          type="button"
          class="font-medium text-primary hover:underline"
          @click="$emit('navigate', mcpManageUrl, false)"
        >
          连接器管理 →
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { useUiMode } from "@/composables/useUiMode"
import { useUser } from "@/composables/useUser"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface HealthNode {
  id: string
  name: string
  detail: string
  status: "ok" | "warn" | "error"
  badge: string
}

defineProps<{ widget: WorkbenchWidget }>()
defineEmits<{
  (e: "navigate", url: string, newTab: boolean): void
}>()

const { hasPermission } = useUser()
const { isUserMode } = useUiMode()
const mcpManageUrl = computed(() =>
  isUserMode.value || hasPermission("menu:mcp_management")
    ? "/dashboard/mcp"
    : "/dashboard/personal?tab=mcp",
)

const nodes = ref<HealthNode[]>([])
const loading = ref(false)
const okCount = computed(() => nodes.value.filter((n) => n.status === "ok").length)
let probeSeq = 0

async function probeAll(forceRefresh = false) {
  const seq = ++probeSeq
  loading.value = true
  const result: HealthNode[] = []
  try {
    const ragProbePromise = (async (): Promise<HealthNode> => {
      let ragCfg: Record<string, any>
      try {
        const ragCfgRes = await axios.get("/api/portal/ragflow/config")
        ragCfg = ragCfgRes.data?.data || {}
      } catch {
        return {
          id: "ragflow",
          name: "知识库引擎",
          detail: "连接不可达",
          status: "error",
          badge: "异常",
        }
      }
      if (ragCfg.knowledge_base_enabled === false) {
        return {
          id: "ragflow",
          name: "知识库引擎",
          detail: "系统未启用",
          status: "warn",
          badge: "停用",
        }
      }
      if (ragCfg.configured === false) {
        return {
          id: "ragflow",
          name: "知识库引擎",
          detail: "尚未配置连接",
          status: "warn",
          badge: "未配置",
        }
      }
      try {
        const params: Record<string, number> = { page: 1, page_size: 1 }
        if (forceRefresh) params.refresh = 1
        const ragDsRes = await axios.get("/api/portal/ragflow/datasets", { params })
        const dsData = ragDsRes.data || {}
        if (dsData.stale === true) {
          return {
            id: "ragflow",
            name: "知识库引擎",
            detail: "引擎抖动（缓存降级）",
            status: "warn",
            badge: "降级",
          }
        }
        const ok = dsData.code === 0
        return {
          id: "ragflow",
          name: "知识库引擎",
          detail: ok ? "检索服务正常" : "连接中断",
          status: ok ? "ok" : "error",
          badge: ok ? "在线" : "异常",
        }
      } catch {
        return {
          id: "ragflow",
          name: "知识库引擎",
          detail: "连接不可达",
          status: "error",
          badge: "异常",
        }
      }
    })()

    const [ragNode, llmRes, mcpRes] = await Promise.all([
      ragProbePromise,
      axios.get("/api/portal/health/health").then(
        (value) => ({ status: "fulfilled" as const, value }),
        (reason) => ({ status: "rejected" as const, reason }),
      ),
      axios.get("/api/portal/mcp/servers").then(
        (value) => ({ status: "fulfilled" as const, value }),
        (reason) => ({ status: "rejected" as const, reason }),
      ),
    ])
    if (seq !== probeSeq) return

    result.push(ragNode)

    if (llmRes.status === "fulfilled") {
      const payload = llmRes.value.data || {}
      if (payload.error) {
        result.push({
          id: "llm",
          name: "主对话模型",
          detail: String(payload.error),
          status: "error",
          badge: "异常",
        })
      } else {
        const inst = payload.llm_instance || {}
        if (inst.status === "success") {
          result.push({
            id: "llm",
            name: "主对话模型",
            detail: String(payload.llm_model_name?.value || "已就绪"),
            status: "ok",
            badge: "在线",
          })
        } else if (inst.status || inst.message) {
          result.push({
            id: "llm",
            name: "主对话模型",
            detail: String(inst.message || "模型初始化失败"),
            status: "error",
            badge: "异常",
          })
        } else {
          result.push({
            id: "llm",
            name: "主对话模型",
            detail: "尚未配置模型",
            status: "warn",
            badge: "未配置",
          })
        }
      }
    } else {
      result.push({ id: "llm", name: "主对话模型", detail: "探测受限", status: "warn", badge: "受限" })
    }

    if (mcpRes.status === "fulfilled") {
      const list = Array.isArray(mcpRes.value.data) ? mcpRes.value.data : mcpRes.value.data?.data || []
      for (const srv of list.slice(0, 4)) {
        const enabled = srv.enabled_status !== 0
        const probe = String(srv.last_probe_status || "")
        let status: "ok" | "warn" | "error" = "ok"
        let badge = "在线"
        let detail = `${srv.tool_count ?? 0} 个工具`
        if (!enabled || probe === "skipped_disabled") {
          status = "warn"
          badge = "停用"
          detail = "已禁用"
        } else if (probe === "unreachable") {
          status = "error"
          badge = "异常"
          detail = "服务不可达"
        } else if (probe === "needs_user") {
          status = "warn"
          badge = "待授权"
          detail = "需个人授权"
        }
        result.push({
          id: `mcp-${srv.id}`,
          name: String(srv.server_name || "MCP 服务"),
          detail,
          status,
          badge,
        })
      }
    } else {
      result.push({
        id: "mcp-unavailable",
        name: "MCP 连接器",
        detail: "探测失败或无权限",
        status: "warn",
        badge: "受限",
      })
    }
  } finally {
    if (seq === probeSeq) {
      nodes.value = result
      loading.value = false
    }
  }
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void probeAll(true)
  })
}

onMounted(() => {
  void probeAll(false)
})

onBeforeUnmount(() => {
  probeSeq += 1
})
</script>
