<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z" />
          <path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z" />
          <path d="M12 5v13" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "AI 个人记忆" }}
      </h2>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新记忆"
        @click="loadMemory"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </div>

    <div class="flex flex-1 flex-col justify-between gap-2.5 p-3.5">
      <div
        v-if="errorMsg"
        class="flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ errorMsg }}</span>
        <button
          type="button"
          class="shrink-0 font-semibold underline disabled:opacity-50"
          :disabled="loading"
          @click="loadMemory"
        >
          重试
        </button>
      </div>

      <div v-if="loading && !entries.length" class="space-y-2">
        <div class="h-9 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-9 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div
        v-else-if="!unavailable || entries.length"
        class="space-y-1.5 overflow-y-auto pr-0.5"
        :class="widget.height_px ? 'min-h-0 flex-1' : 'max-h-48'"
      >
        <div
          v-for="item in entries"
          :key="item.key"
          class="group flex items-start justify-between gap-2 rounded-lg bg-gray-50/80 px-2.5 py-1.5 text-xs dark:bg-gray-800/60"
        >
          <div class="min-w-0 flex-1">
            <span class="font-semibold text-violet-700 dark:text-violet-300">{{ item.key }}：</span>
            <span class="break-words text-gray-700 dark:text-gray-200">{{ item.value }}</span>
          </div>
          <button
            type="button"
            class="shrink-0 rounded p-0.5 text-gray-400 hover:text-red-500 focus-visible:opacity-100 disabled:opacity-40 sm:opacity-0 sm:group-hover:opacity-100"
            title="删除记忆"
            aria-label="删除记忆"
            :disabled="deletingKeys.has(item.key)"
            @click="deletePref(item.key)"
          >
            <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <p v-if="!entries.length" class="py-4 text-center text-xs text-gray-400">
          暂无长期偏好记忆，在下方添加一条让 AI 记住你的习惯
        </p>
      </div>

      <form v-if="!unavailable" class="flex gap-1.5" @submit.prevent="addPref">
        <input
          v-model="newKey"
          type="text"
          maxlength="24"
          :disabled="saving"
          class="w-24 rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-xs outline-none focus:border-primary disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900"
          placeholder="偏好名"
        />
        <input
          v-model="newVal"
          type="text"
          maxlength="120"
          :disabled="saving"
          class="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-xs outline-none focus:border-primary disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900"
          placeholder="例如：默认按万元含税口径汇报"
        />
        <button
          type="submit"
          class="shrink-0 rounded-lg bg-primary px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:opacity-40"
          :disabled="saving || !newKey.trim() || !newVal.trim()"
        >
          记住
        </button>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface MemoryPair {
  key: string
  value: string
}

defineProps<{ widget: WorkbenchWidget }>()

const entries = ref<MemoryPair[]>([])
const loading = ref(false)
const saving = ref(false)
const unavailable = ref(false)
const errorMsg = ref("")
const newKey = ref("")
const newVal = ref("")
const deletingKeys = ref<Set<string>>(new Set())
let loadSeq = 0
let unmounted = false

function extractErrorMessage(err: any, fallback: string): string {
  const detail = err?.response?.data?.detail
  if (typeof detail === "string" && detail.trim()) return detail.trim()
  if (Array.isArray(detail) && detail.length > 0) {
    const firstMsg = detail[0]?.msg
    if (typeof firstMsg === "string" && firstMsg.trim()) return firstMsg.trim()
  }
  if (detail && typeof detail === "object") {
    const candidate = detail.message || detail.reason
    if (typeof candidate === "string" && candidate.trim()) return candidate.trim()
  }
  return fallback
}

async function loadMemory() {
  const seq = ++loadSeq
  loading.value = true
  errorMsg.value = ""
  unavailable.value = false
  try {
    const res = await axios.get("/api/portal/memory/my/ltm")
    if (seq !== loadSeq) return
    const data = res.data?.data || {}
    // ltm_service.fetch_memory 直接返回 Dict[str, str]；仅当嵌套子对象存在时才取子对象，防键名冲突
    const prefs =
      data && typeof data.preferences === "object" && data.preferences !== null && !Array.isArray(data.preferences)
        ? data.preferences
        : data
    if (prefs && typeof prefs === "object" && !Array.isArray(prefs)) {
      entries.value = Object.entries(prefs)
        .filter(([, v]) => v !== null && v !== undefined && typeof v !== "object")
        .map(([k, v]) => ({ key: String(k), value: String(v) }))
    } else {
      entries.value = []
    }
  } catch (err: any) {
    if (seq !== loadSeq) return
    unavailable.value = true
    errorMsg.value = extractErrorMessage(err, "个人长期记忆服务未开启或暂不可用")
  } finally {
    if (!unmounted && seq === loadSeq) loading.value = false
  }
}

async function addPref() {
  if (saving.value) return
  const key = newKey.value.trim()
  const value = newVal.value.trim()
  if (!key || !value) return
  saving.value = true
  errorMsg.value = ""
  try {
    await axios.put("/api/portal/memory/my/ltm", { key, value })
    if (unmounted) return
    newKey.value = ""
    newVal.value = ""
    await loadMemory()
  } catch (err: any) {
    if (unmounted) return
    errorMsg.value = extractErrorMessage(err, "保存记忆失败")
  } finally {
    if (!unmounted) saving.value = false
  }
}

async function deletePref(key: string) {
  if (deletingKeys.value.has(key)) return
  const next = new Set(deletingKeys.value)
  next.add(key)
  deletingKeys.value = next
  errorMsg.value = ""
  try {
    await axios.delete(`/api/portal/memory/my/ltm/${encodeURIComponent(key)}`)
    if (unmounted) return
    loadSeq += 1
    loading.value = false
    entries.value = entries.value.filter((item) => item.key !== key)
  } catch (err: any) {
    if (unmounted) return
    errorMsg.value = extractErrorMessage(err, "删除记忆失败")
  } finally {
    if (!unmounted) {
      const after = new Set(deletingKeys.value)
      after.delete(key)
      deletingKeys.value = after
    }
  }
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadMemory()
  })
}

onMounted(() => {
  void loadMemory()
})

onBeforeUnmount(() => {
  unmounted = true
  loadSeq += 1
})
</script>
