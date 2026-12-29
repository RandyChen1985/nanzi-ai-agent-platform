<template>
  <Teleport to="body">
    <div
      v-if="visible"
      data-testid="workbench-artifact-preview-modal"
      class="fixed inset-0 z-[1200] flex items-center justify-center bg-black/50 p-3 backdrop-blur-[2px] sm:p-6"
      @click.self="$emit('close')"
    >
      <div
        ref="dialogRef"
        tabindex="-1"
        role="dialog"
        aria-modal="true"
        :aria-label="`预览 ${filename}`"
        class="flex h-[min(88vh,880px)] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl dark:border-gray-800 dark:bg-gray-900"
      >
        <header class="flex shrink-0 items-center gap-2.5 border-b border-gray-100 px-4 py-3 dark:border-gray-800">
          <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-sky-50 text-sky-600 dark:bg-sky-950/50 dark:text-sky-400" aria-hidden="true">
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <path d="M14 2v6h6" />
              <path d="M12 12v6" />
              <path d="m9 15 3 3 3-3" />
            </svg>
          </span>
          <div class="min-w-0 flex-1">
            <h3 class="truncate text-[13px] font-semibold text-gray-900 dark:text-gray-100">{{ filename }}</h3>
            <p class="truncate text-[11px] text-gray-400 dark:text-gray-500">{{ subtitle }}</p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-[11.5px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            @click="download"
          >
            下载
          </button>
          <button
            type="button"
            class="shrink-0 rounded-lg p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭产物预览"
            @click="$emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </header>

        <div class="relative flex min-h-0 flex-1 flex-col bg-gray-50 dark:bg-gray-950">
          <div v-if="loading" class="flex flex-1 flex-col items-center justify-center gap-3 text-xs text-gray-400 dark:text-gray-500">
            <div class="h-6 w-6 animate-spin rounded-full border-2 border-gray-200 border-t-primary dark:border-gray-700"></div>
            <span>正在加载预览…</span>
          </div>

          <div v-else-if="errorMessage" class="flex flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
            <p class="text-xs text-gray-500 dark:text-gray-400">{{ errorMessage }}</p>
            <div class="flex items-center gap-2">
              <button
                type="button"
                class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                @click="reload"
              >
                重试
              </button>
              <button
                type="button"
                class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover"
                @click="download"
              >
                下载原文件
              </button>
            </div>
          </div>

          <template v-else-if="previewData">
            <div v-if="isDocumentPreview" class="min-h-0 flex-1 overflow-hidden bg-white dark:bg-gray-950">
              <DocumentViewer
                :url="String(previewData.content || '')"
                :filename="previewData.documentMeta?.filename || previewData.title || filename"
                :meta="previewData.documentMeta"
                :theme="canvasTheme"
                @fallback-download="download"
              />
            </div>
            <div
              v-else-if="previewData.type === 'image'"
              class="flex min-h-0 flex-1 items-center justify-center overflow-auto p-4"
            >
              <img
                :src="String(previewData.content || '')"
                :alt="previewData.title || filename"
                class="max-h-full max-w-full object-contain"
              />
            </div>
            <iframe
              v-else-if="previewData.type === 'html'"
              :key="serveFrameKey"
              :src="htmlServeUrl || undefined"
              :srcdoc="htmlServeUrl ? undefined : String(previewData.content || '')"
              :sandbox="
                htmlServeUrl
                  ? 'allow-scripts allow-forms allow-modals allow-popups'
                  : 'allow-scripts'
              "
              class="h-full w-full flex-1 border-0 bg-white"
              :title="previewData.title || filename"
            ></iframe>
            <pre
              v-else-if="previewData.type === 'code'"
              class="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words bg-white p-4 font-mono text-xs leading-relaxed text-gray-800 dark:bg-gray-950 dark:text-gray-100"
            >{{ previewData.content }}</pre>
            <div
              v-else
              class="flex flex-1 flex-col items-center justify-center gap-3 px-6 text-center text-xs text-gray-500 dark:text-gray-400"
            >
              <p>该格式暂不支持在线预览，请下载后查看。</p>
              <button
                type="button"
                class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover"
                @click="download"
              >
                下载原文件
              </button>
            </div>
          </template>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import DocumentViewer from "@/components/embed/DocumentViewer.vue"
import { useDarkThemeFlag } from "@/composables/useDarkThemeFlag"
import { useToast } from "@/composables/useToast"
import { openGeneratedFileInCanvas } from "@/utils/generatedFilePreview"
import { buildArtifactDownloadUrl } from "@/utils/generatedFilePreviewPlan"
import { extractArtifactId } from "@/utils/generatedArtifact"
import { resolveGeneratedFileHref } from "@/utils/generatedFileUrl"
import { computeServeRenewalDelay, requestWorkspaceServeTicket } from "@/utils/workspaceFilePreview"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"
import type { CanvasPanelData } from "@/types/canvas"
import type { WorkbenchItem } from "@/types/workbench"

const props = defineProps<{
  visible: boolean
  item: WorkbenchItem | null
}>()

const emit = defineEmits<{
  (e: "close"): void
}>()

const { showToast } = useToast()
const isDark = useDarkThemeFlag()
const canvasTheme = computed<"light" | "dark">(() => (isDark.value ? "dark" : "light"))
const dialogRef = ref<HTMLElement | null>(null)

useWorkbenchDialogFocus({
  visible: () => props.visible,
  dialog: dialogRef,
})

const loading = ref(false)
const errorMessage = ref("")
const previewData = ref<CanvasPanelData | null>(null)
const serveFrameKey = ref(0)
const blobUrlRef = { value: "" }
let previewSeq = 0
let serveRenewalTimer: ReturnType<typeof setTimeout> | null = null

const filename = computed(() => {
  const target = props.item?.target || {}
  return String(target.filename || props.item?.title || "AI 产物")
})
const subtitle = computed(() => props.item?.subtitle || "AI 产物")
const isDocumentPreview = computed(
  () => previewData.value?.type === "document" || previewData.value?.type === "pdf",
)
const htmlServeUrl = computed(() =>
  previewData.value?.type === "html" ? String(previewData.value.serveUrl || "") : "",
)

function clearServeRenewal() {
  if (serveRenewalTimer !== null) {
    clearTimeout(serveRenewalTimer)
    serveRenewalTimer = null
  }
}

function artifactIdOf(item: WorkbenchItem | null): string {
  const fromTarget = String(item?.target?.artifact_id || "").trim()
  if (fromTarget) return fromTarget
  const raw = String(item?.target?.download_url || "").trim()
  return raw ? extractArtifactId(raw) : ""
}

/**
 * 多文件 HTML 产物的目录票据 10 分钟过期：到期前换一张新票并重建 iframe，
 * 否则停留在预览里的相对资源（css/js/图片）会全部 403。
 */
function scheduleServeRenewal(data: CanvasPanelData | null) {
  clearServeRenewal()
  const serveUrl = String(data?.serveUrl || "")
  const expiresAt = Number(data?.serveExpiresAt || 0)
  if (!serveUrl || !expiresAt) return
  const artifactId = artifactIdOf(props.item)
  if (!artifactId) return
  const delay = computeServeRenewalDelay(expiresAt)
  if (delay <= 0) return
  const timer = setTimeout(async () => {
    serveRenewalTimer = null
    if (!props.visible) return
    const ticket = await requestWorkspaceServeTicket({ artifactId })
    if (!ticket || !props.visible || !previewData.value) return
    previewData.value = {
      ...previewData.value,
      serveUrl: ticket.entryUrl,
      serveExpiresAt: ticket.expiresAt,
    }
    serveFrameKey.value += 1
    scheduleServeRenewal(previewData.value)
  }, delay)
  ;(timer as unknown as { unref?: () => void })?.unref?.()
  serveRenewalTimer = timer
}

function revokeBlobUrl() {
  if (!blobUrlRef.value) return
  try {
    URL.revokeObjectURL(blobUrlRef.value)
  } catch {
    // ignore
  }
  blobUrlRef.value = ""
}

function download() {
  const raw = String(props.item?.target?.download_url || "").trim()
  if (!raw) {
    showToast({ title: "该产物下载地址不可用", type: "warning" })
    return
  }
  const href = buildArtifactDownloadUrl(resolveGeneratedFileHref(raw))
  window.open(href, "_blank", "noopener,noreferrer")
}

async function loadPreview() {
  const seq = ++previewSeq
  clearServeRenewal()
  revokeBlobUrl()
  previewData.value = null
  errorMessage.value = ""
  const raw = String(props.item?.target?.download_url || "").trim()
  if (!raw) {
    loading.value = false
    errorMessage.value = "该产物缺少下载地址"
    return
  }
  const url = resolveGeneratedFileHref(raw)
  const name = filename.value
  loading.value = true
  try {
    const opened = await openGeneratedFileInCanvas({
      url,
      name,
      showToast: (message, type) => showToast(message, type || "error"),
      activeBlobUrlRef: blobUrlRef,
      isStale: () => seq !== previewSeq,
      onOpen: (data) => {
        if (seq !== previewSeq) {
          revokeBlobUrl()
          return
        }
        previewData.value = data
        scheduleServeRenewal(data)
      },
    })
    if (seq !== previewSeq) return
    if (!opened) {
      errorMessage.value = "暂时无法加载该产物预览，请下载查看"
    }
  } finally {
    if (seq === previewSeq) loading.value = false
  }
}

function reload() {
  void loadPreview()
}

watch(
  () => [props.visible, props.item] as const,
  ([visible]) => {
    if (!visible) {
      previewSeq += 1
      clearServeRenewal()
      loading.value = false
      errorMessage.value = ""
      previewData.value = null
      revokeBlobUrl()
      return
    }
    void loadPreview()
  },
  { immediate: true },
)

function onKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && props.visible) emit("close")
}

onMounted(() => window.addEventListener("keydown", onKeydown))
onBeforeUnmount(() => {
  previewSeq += 1
  clearServeRenewal()
  revokeBlobUrl()
  window.removeEventListener("keydown", onKeydown)
})
</script>
