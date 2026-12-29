<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-cyan-50 text-cyan-600 dark:bg-cyan-950/50 dark:text-cyan-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="11" cy="11" r="7" />
          <path d="m21 21-4.3-4.3" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "知识库直搜" }}
      </h2>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800"
        title="配置检索参数"
        @click="$emit('configure', widget)"
      >
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="1.5" />
          <circle cx="19" cy="12" r="1.5" />
          <circle cx="5" cy="12" r="1.5" />
        </svg>
      </button>
    </div>

    <div class="flex flex-1 flex-col gap-2.5 p-3.5">
      <form class="flex flex-wrap gap-1.5" @submit.prevent="runSearch">
        <select
          v-model="selectedDatasetId"
          aria-label="选择知识库"
          class="max-w-[160px] rounded-lg border border-gray-200 bg-white px-2 py-1.5 text-xs text-gray-700 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
        >
          <option value="">全部已授权 ({{ datasets.length }})</option>
          <option v-for="ds in datasets" :key="ds.id" :value="ds.id">
            {{ ds.name }}
          </option>
        </select>
        <input
          v-model="query"
          type="text"
          class="min-w-[140px] flex-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs text-gray-900 placeholder-gray-400 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
          placeholder="输入关键词直搜知识库片段…"
        />
        <button
          type="submit"
          class="shrink-0 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:opacity-50"
          :disabled="searching || !query.trim() || !datasets.length"
        >
          {{ searching ? "检索中…" : "检索" }}
        </button>
      </form>

      <div
        v-if="!selectedDatasetId && datasets.length > 10"
        class="rounded-lg bg-amber-50/80 px-2.5 py-1.5 text-[11px] leading-relaxed text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
      >
        当前已授权 {{ datasets.length }} 个知识库，「全部已授权」仅检索前 10 个，建议选择具体知识库以获得完整结果。
      </div>

      <div
        v-if="datasetsError"
        class="flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ datasetsError }}</span>
        <button
          type="button"
          class="shrink-0 font-semibold underline disabled:opacity-50"
          :disabled="datasetsLoading"
          @click="loadDatasets"
        >
          重试
        </button>
      </div>

      <div v-if="errorMsg" class="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-700 dark:bg-amber-950/30 dark:text-amber-300">
        {{ errorMsg }}
      </div>

      <div v-else-if="searching" class="space-y-2 py-1">
        <div class="h-14 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-14 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div
        v-else-if="displayedHits.length"
        class="space-y-2 overflow-y-auto pr-0.5"
        :class="widget.height_px ? 'min-h-0 flex-1' : 'max-h-60'"
      >
        <div
          v-for="(hit, idx) in displayedHits"
          :key="hit.id || idx"
          class="rounded-lg border border-gray-100 bg-gray-50/70 p-2.5 dark:border-gray-800 dark:bg-gray-800/50"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="truncate text-xs font-semibold text-gray-800 dark:text-gray-100">
              {{ hit.document_keyword || hit.doc_name || "知识库文档片段" }}
            </span>
            <span v-if="hit.similarity != null" class="shrink-0 rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-primary">
              {{ Math.round(Number(hit.similarity) * 100) }}%
            </span>
          </div>
          <p class="mt-1 line-clamp-2 text-[11.5px] leading-relaxed text-gray-500 dark:text-gray-400">
            {{ hit.content_with_weight || hit.content || "" }}
          </p>
          <div class="mt-1.5 flex justify-end">
            <button
              type="button"
              class="text-[11px] font-medium text-primary hover:underline"
              @click="askWithHit(hit)"
            >
              带着片段问 AI →
            </button>
          </div>
        </div>
      </div>

      <div
        v-else-if="searched"
        class="flex flex-1 items-center justify-center py-6 text-xs text-gray-400"
      >
        未检索到匹配片段，试试更换关键词或切换知识库
      </div>

      <div
        v-else-if="!datasetsError"
        class="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-gray-200 px-3 py-5 text-center dark:border-gray-700"
      >
        <p class="text-xs text-gray-500 dark:text-gray-400">
          {{ datasetsLoading ? "正在加载已授权知识库…" : datasets.length ? `已就绪 ${datasets.length} 个知识库，输入问题立即直搜` : "暂无可用知识库，可前往资源广场申请权限" }}
        </p>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"

interface DatasetOption {
  id: string
  name: string
}

interface RetrievalChunk {
  id?: string
  document_keyword?: string
  doc_name?: string
  content?: string
  content_with_weight?: string
  similarity?: number
}

const props = defineProps<{ widget: WorkbenchWidget }>()
const emit = defineEmits<{
  (e: "configure", widget: WorkbenchWidget): void
  (e: "ask", prompt: string): void
}>()

const datasets = ref<DatasetOption[]>([])
const datasetsLoading = ref(false)
const datasetsError = ref("")
const selectedDatasetId = ref(props.widget.config?.default_dataset_id || "")
const query = ref("")
const lastSearchedQuery = ref("")
const searching = ref(false)
const searched = ref(false)
const hits = ref<RetrievalChunk[]>([])
const errorMsg = ref("")
let abortController: AbortController | null = null
let datasetLoadSeq = 0

const topN = computed(() => Math.max(1, Math.min(10, props.widget.config?.top_n || 4)))
const displayedHits = computed(() => hits.value.slice(0, topN.value))

watch(
  () => props.widget.config?.default_dataset_id,
  (val) => {
    selectedDatasetId.value = val || ""
  },
)

async function loadDatasets() {
  const seq = ++datasetLoadSeq
  datasetsLoading.value = true
  datasetsError.value = ""
  try {
    const res = await axios.get("/api/portal/ragflow/datasets", {
      params: { page: 1, page_size: 50, include_missing: false },
    })
    if (seq !== datasetLoadSeq) return
    const raw = res.data?.data?.items || res.data?.data || []
    datasets.value = Array.isArray(raw)
      ? raw
          .filter((item: any) => item && item.id && !item.is_missing_in_ragflow)
          .map((item: any) => ({ id: String(item.id), name: String(item.name || item.id) }))
      : []
    if (
      selectedDatasetId.value &&
      !datasets.value.some((ds) => ds.id === selectedDatasetId.value)
    ) {
      selectedDatasetId.value = ""
    }
  } catch (err: any) {
    if (seq !== datasetLoadSeq) return
    const detail = err?.response?.data?.detail
    datasetsError.value =
      typeof detail === "string" && detail.trim() ? detail : "暂时无法加载知识库列表，请稍后重试"
  } finally {
    if (seq === datasetLoadSeq) datasetsLoading.value = false
  }
}

async function runSearch() {
  const kw = query.value.trim()
  if (!kw || !datasets.value.length) return
  abortController?.abort()
  const controller = new AbortController()
  abortController = controller
  searching.value = true
  searched.value = true
  errorMsg.value = ""
  const targetIds = selectedDatasetId.value
    ? [selectedDatasetId.value]
    : datasets.value.slice(0, 10).map((d) => d.id)
  try {
    const res = await axios.post(
      "/api/portal/ragflow/retrieval-test",
      {
        query: kw,
        dataset_ids: targetIds,
        top_n: topN.value,
        similarity_threshold: 0.2,
        vector_similarity_weight: 0.3,
      },
      { signal: controller.signal },
    )
    const list = res.data?.data || []
    lastSearchedQuery.value = kw
    hits.value = Array.isArray(list) ? list.slice(0, topN.value) : []
  } catch (err: any) {
    if (controller.signal.aborted) return
    const status = err?.response?.status
    if (status === 403) {
      errorMsg.value = "当前账号没有知识库直搜权限，请联系管理员开通检索测试权限。"
    } else {
      errorMsg.value = err?.response?.data?.detail || "知识库检索暂时不可用，请确认知识库引擎已连接。"
    }
    hits.value = []
  } finally {
    if (abortController === controller) {
      searching.value = false
    }
  }
}

function askWithHit(hit: RetrievalChunk) {
  const title = hit.document_keyword || hit.doc_name || "知识库文档"
  const snippet = String(hit.content_with_weight || hit.content || "").slice(0, 260)
  const question = lastSearchedQuery.value || query.value.trim() || title
  emit("ask", `基于知识库文档《${title}》的以下内容，请帮我解答「${question}」：\n\n${snippet}`)
}

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void loadDatasets()
  })
}

onMounted(() => {
  void loadDatasets()
})

onBeforeUnmount(() => {
  datasetLoadSeq += 1
  abortController?.abort()
  abortController = null
})
</script>
