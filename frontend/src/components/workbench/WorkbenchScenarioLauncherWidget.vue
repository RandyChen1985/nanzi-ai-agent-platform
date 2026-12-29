<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z" />
          <path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "场景与快捷指令" }}
      </h2>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800"
        title="配置显示模式"
        @click="$emit('configure', widget)"
      >
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="1.5" />
          <circle cx="19" cy="12" r="1.5" />
          <circle cx="5" cy="12" r="1.5" />
        </svg>
      </button>
    </div>

    <div class="flex flex-1 flex-col justify-between p-3.5">
      <div
        v-if="currentError"
        class="mb-2 flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ currentError }}</span>
        <button
          type="button"
          class="shrink-0 font-semibold underline disabled:opacity-50"
          :disabled="loading"
          @click="loadAll(true)"
        >
          重试
        </button>
      </div>

      <div v-if="loading && !entries.length" class="grid grid-cols-2 gap-2">
        <div class="h-16 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-16 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div v-else-if="entries.length" class="grid grid-cols-2 gap-2">
        <button
          v-for="item in entries"
          :key="item.key"
          type="button"
          class="flex flex-col items-start gap-1 rounded-xl border border-gray-200/80 bg-white p-2.5 text-left transition-all hover:border-primary/40 hover:bg-primary/[0.03] dark:border-gray-800 dark:bg-gray-900/60"
          @click="launch(item)"
        >
          <span
            class="rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
            :class="item.kind === 'command' ? 'bg-violet-50 text-violet-700 dark:bg-violet-950/50 dark:text-violet-300' : 'bg-primary/10 text-primary'"
          >
            {{ item.badge }}
          </span>
          <span class="w-full truncate text-xs font-semibold text-gray-900 dark:text-gray-100">
            {{ item.title }}
          </span>
          <span class="line-clamp-1 w-full text-[10.5px] text-gray-400">
            {{ item.desc }}
          </span>
        </button>
      </div>

      <div v-else class="flex flex-1 items-center justify-center py-6 text-xs text-gray-400">
        暂无可用的场景模板或斜杠指令
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface LauncherEntry {
  key: string
  kind: "scenario" | "command"
  badge: string
  title: string
  desc: string
  scenarioId?: string
  prompt?: string
}

const props = defineProps<{ widget: WorkbenchWidget }>()
const emit = defineEmits<{
  (e: "configure", widget: WorkbenchWidget): void
  (e: "ask", prompt: string): void
  (e: "navigate", url: string, newTab: boolean): void
}>()

const loading = ref(false)
const scenarios = ref<LauncherEntry[]>([])
const commands = ref<LauncherEntry[]>([])
const scenariosLoaded = ref(false)
const commandsLoaded = ref(false)
const scenariosError = ref("")
const commandsError = ref("")
let loadSeq = 0

const mode = computed(() => props.widget.config?.mode || "all")
const limit = computed(() => Math.max(4, Math.min(12, props.widget.config?.limit || 6)))

const currentError = computed(() => {
  if (mode.value === "scenarios") return scenariosError.value
  if (mode.value === "commands") return commandsError.value
  const parts: string[] = []
  if (scenariosError.value) parts.push("场景模板")
  if (commandsError.value) parts.push("快捷指令")
  if (!parts.length) return ""
  return `暂时无法加载${parts.join("与")}`
})

const entries = computed(() => {
  if (mode.value === "scenarios") return scenarios.value.slice(0, limit.value)
  if (mode.value === "commands") return commands.value.slice(0, limit.value)
  return [...commands.value, ...scenarios.value].slice(0, limit.value)
})

function launch(item: LauncherEntry) {
  if (item.kind === "command" && item.prompt) {
    emit("ask", item.prompt)
    return
  }
  if (item.scenarioId) {
    emit("navigate", `/dashboard/scenario-templates/${encodeURIComponent(item.scenarioId)}`, false)
  }
}

async function loadAll(force = false) {
  const needScenarios = mode.value !== "commands" && (force || !scenariosLoaded.value)
  const needCommands = mode.value !== "scenarios" && (force || !commandsLoaded.value)
  if (!needScenarios && !needCommands) return

  const seq = ++loadSeq
  loading.value = true
  if (needScenarios) scenariosError.value = ""
  if (needCommands) commandsError.value = ""
  try {
    const [scRes, cmdRes] = await Promise.all([
      needScenarios
        ? axios.get("/api/portal/scenario-templates").then(
            (value) => ({ status: "fulfilled" as const, value }),
            (reason) => ({ status: "rejected" as const, reason }),
          )
        : Promise.resolve(null),
      needCommands
        ? axios.get("/api/portal/slash-commands/").then(
            (value) => ({ status: "fulfilled" as const, value }),
            (reason) => ({ status: "rejected" as const, reason }),
          )
        : Promise.resolve(null),
    ])
    if (seq !== loadSeq) return
    if (scRes) {
      if (scRes.status === "fulfilled") {
        const list = scRes.value.data?.data || []
        scenarios.value = Array.isArray(list)
          ? list.map((s: any) => ({
              key: `sc-${s.id}`,
              kind: "scenario" as const,
              badge: s.category || "场景包",
              title: String(s.name || "业务场景"),
              desc: String(s.description || "一键进入场景模板"),
              scenarioId: String(s.id),
            }))
          : []
        scenariosLoaded.value = true
        scenariosError.value = ""
      } else {
        scenariosError.value = "暂时无法加载场景模板"
      }
    }
    if (cmdRes) {
      if (cmdRes.status === "fulfilled") {
        const list = Array.isArray(cmdRes.value.data) ? cmdRes.value.data : cmdRes.value.data?.data || []
        commands.value = Array.isArray(list)
          ? list
              .filter((c: any) => c && (c.label || c.command))
              .map((c: any) => {
                const prompt = String(c.command || "").trim()
                const label = String(c.label || prompt.slice(0, 16) || "快捷指令")
                return {
                  key: `cmd-${c.id || label}`,
                  kind: "command" as const,
                  badge: "快捷指令",
                  title: label,
                  desc: prompt || "点击一键发送给智能助手",
                  prompt: prompt || label,
                }
              })
          : []
        commandsLoaded.value = true
        commandsError.value = ""
      } else {
        commandsError.value = "暂时无法加载快捷指令"
      }
    }
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch(mode, () => {
  void loadAll(false)
})

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadAll(true)
  })
}

onMounted(() => {
  void loadAll(true)
})

onBeforeUnmount(() => {
  loadSeq += 1
})
</script>
