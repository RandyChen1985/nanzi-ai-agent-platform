<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <!-- 卡片标题栏 -->
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="10" />
          <path d="M2 12h20" />
          <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || widget.config?.share_name || "嵌入分享网页" }}
      </h2>
      <span
        v-if="resolvedUrl"
        class="hidden shrink-0 rounded-full px-2 py-0.5 text-[10.5px] font-medium sm:inline-flex"
        :class="isPlatformShare ? 'bg-violet-50 text-violet-700 dark:bg-violet-950/50 dark:text-violet-300' : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300'"
      >
        {{ isPlatformShare ? (widget.config?.content_mode === "live" ? "平台分享 · 实时" : "平台分享") : "外部网页" }}
      </span>
      <div class="flex shrink-0 items-center gap-0.5">
        <button
          v-if="resolvedUrl"
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
          title="刷新嵌入网页"
          @click="reloadFrame"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
          </svg>
        </button>
        <button
          v-if="resolvedUrl"
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
          title="全屏专注预览"
          @click="fullscreenOpen = true"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M15 3h6v6" />
            <path d="M9 21H3v-6" />
            <path d="M21 3l-7 7" />
            <path d="M3 21l7-7" />
          </svg>
        </button>
        <a
          v-if="openExternalUrl"
          :href="openExternalUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
          title="在新标签页打开"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
            <polyline points="15 3 21 3 21 9" />
            <line x1="10" y1="14" x2="21" y2="3" />
          </svg>
        </a>
        <button
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
          title="配置嵌入来源与高度"
          @click="$emit('configure', widget)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="12" cy="12" r="1.5" />
            <circle cx="19" cy="12" r="1.5" />
            <circle cx="5" cy="12" r="1.5" />
          </svg>
        </button>
      </div>
    </div>

    <!-- 地址与状态副条 -->
    <div
      v-if="resolvedUrl && !widget.config?.hide_chrome"
      class="flex items-center gap-2 border-b border-gray-100 bg-gray-50/70 px-3.5 py-1.5 text-[11px] text-gray-500 dark:border-gray-800 dark:bg-gray-900/70 dark:text-gray-400"
    >
      <span
        class="h-1.5 w-1.5 shrink-0 rounded-full"
        :class="failed ? 'bg-amber-500' : 'bg-emerald-500'"
      />
      <span class="min-w-0 flex-1 truncate font-mono text-[10.5px]" :title="openExternalUrl">
        {{ displayUrl }}
      </span>
      <span class="hidden shrink-0 text-[10.5px] text-gray-400 sm:inline">
        {{ isPlatformShare ? "纯净嵌入模式" : "外部网页嵌入" }}
      </span>
      <div
        v-if="widget.hide_header"
        data-testid="embed-hidden-header-actions"
        class="flex shrink-0 items-center gap-0.5"
      >
        <button
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-200/70 hover:text-primary dark:hover:bg-gray-800"
          title="刷新嵌入网页"
          aria-label="刷新嵌入网页"
          @click="reloadFrame"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
          </svg>
        </button>
        <button
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-200/70 hover:text-primary dark:hover:bg-gray-800"
          title="全屏专注预览"
          aria-label="全屏专注预览"
          @click="fullscreenOpen = true"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M15 3h6v6" />
            <path d="M9 21H3v-6" />
            <path d="M21 3l-7 7" />
            <path d="M3 21l7-7" />
          </svg>
        </button>
        <a
          v-if="openExternalUrl"
          :href="openExternalUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-200/70 hover:text-primary dark:hover:bg-gray-800"
          title="在新标签页打开"
          aria-label="在新标签页打开"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
            <polyline points="15 3 21 3 21 9" />
            <line x1="10" y1="14" x2="21" y2="3" />
          </svg>
        </a>
      </div>
    </div>

    <!-- 非法或禁止循环嵌套地址提示 -->
    <div
      v-if="blockedSelfEmbed"
      class="flex flex-1 flex-col items-center overflow-y-auto p-3 text-center sm:p-4"
      :class="heightClass"
    >
      <div class="my-auto flex flex-col items-center">
        <p class="text-sm font-semibold text-amber-700 dark:text-amber-300">禁止嵌套平台内部页面</p>
        <p class="mt-1 max-w-sm text-xs text-gray-500 dark:text-gray-400">
          为避免工作台循环套娃或越权嵌入，本站域名下仅允许嵌入 <code class="rounded bg-gray-100 px-1 py-0.5 dark:bg-gray-800">/s/</code> 分享链接。
        </p>
        <button
          type="button"
          class="mt-2.5 rounded-lg border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300"
          @click="$emit('configure', widget)"
        >
          修改嵌入地址
        </button>
      </div>
    </div>

    <!-- 未配置引导 -->
    <div
      v-else-if="!resolvedUrl"
      class="flex flex-1 flex-col items-center overflow-y-auto p-3 text-center sm:p-4"
      :class="heightClass"
    >
      <div class="my-auto flex flex-col items-center">
        <p class="text-sm font-semibold text-gray-700 dark:text-gray-200">尚未绑定分享网页或外部看板</p>
        <p class="mt-1 max-w-sm text-xs text-gray-400 dark:text-gray-500">
          可以直接选择你在工作空间创建的 HTML 文件/目录分享（支持定时覆盖实时同步），或粘贴外部 BI / 监控地址。
        </p>
        <button
          type="button"
          class="mt-2.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-hover"
          @click="$emit('configure', widget)"
        >
          选择分享页或输入网址
        </button>
      </div>
    </div>

    <!-- 嵌入容器 -->
    <div v-else class="relative flex-1 bg-gray-50 dark:bg-gray-950" :class="heightClass">
      <div
        v-if="widget.hide_header && widget.config?.hide_chrome && !editing && !fullscreenOpen"
        data-testid="embed-hidden-header-floating-actions"
        class="absolute right-2 top-2 z-20 flex items-center gap-0.5 rounded-lg border border-gray-200/90 bg-white/90 p-0.5 opacity-10 shadow-xs backdrop-blur-xs transition-opacity duration-200 hover:opacity-100 focus-within:opacity-100 dark:border-gray-700 dark:bg-gray-900/90 dark:opacity-10"
      >
        <button
          type="button"
          class="rounded-md p-1 text-gray-500 hover:bg-gray-100 hover:text-primary dark:text-gray-300 dark:hover:bg-gray-800"
          title="刷新嵌入网页"
          aria-label="刷新嵌入网页"
          @click="reloadFrame"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
          </svg>
        </button>
        <button
          type="button"
          class="rounded-md p-1 text-gray-500 hover:bg-gray-100 hover:text-primary dark:text-gray-300 dark:hover:bg-gray-800"
          title="全屏专注预览"
          aria-label="全屏专注预览"
          @click="fullscreenOpen = true"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M15 3h6v6" />
            <path d="M9 21H3v-6" />
            <path d="M21 3l-7 7" />
            <path d="M3 21l7-7" />
          </svg>
        </button>
        <a
          v-if="openExternalUrl"
          :href="openExternalUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="rounded-md p-1 text-gray-500 hover:bg-gray-100 hover:text-primary dark:text-gray-300 dark:hover:bg-gray-800"
          title="在新标签页打开"
          aria-label="在新标签页打开"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
            <polyline points="15 3 21 3 21 9" />
            <line x1="10" y1="14" x2="21" y2="3" />
          </svg>
        </a>
      </div>
      <div
        v-if="fullscreenOpen"
        class="flex h-full items-center justify-center text-xs text-gray-400"
      >
        正在全屏专注预览中…
      </div>
      <iframe
        v-else
        v-show="!failed"
        :key="frameKey"
        :src="resolvedUrl"
        class="h-full w-full border-0 bg-white dark:bg-gray-950"
        :title="widget.title || '嵌入网页'"
        :sandbox="iframeSandbox"
        referrerpolicy="no-referrer"
        @load="handleLoad"
        @error="markFailed"
      />

      <!-- 编辑态透明防吞拖拽遮罩 -->
      <div
        v-if="editing"
        class="absolute inset-0 z-10 flex items-center justify-center bg-white/40 backdrop-blur-[1px] dark:bg-gray-950/40"
      >
        <span class="rounded-lg border border-gray-200 bg-white/95 px-3 py-1.5 text-xs font-medium text-gray-600 shadow-xs dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300">
          编辑模式已暂停 iframe 交互，可直接拖拽调整卡片位置
        </span>
      </div>

      <!-- 加载提示 -->
      <div
        v-if="loading && !failed && !editing"
        class="pointer-events-none absolute inset-0 flex items-center justify-center bg-white/75 dark:bg-gray-950/75"
      >
        <span class="flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
          <span class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-gray-300 border-t-primary" />
          正在加载页面…
        </span>
      </div>

      <!-- 超时 / X-Frame-Options 兜底卡片（与 ExternalMenuView.vue 口径一致） -->
      <div
        v-if="failed && !editing && !fullscreenOpen"
        class="absolute inset-0 flex overflow-y-auto p-3"
      >
        <div class="m-auto max-w-md rounded-xl border border-gray-200 bg-white p-3.5 text-center shadow-xs dark:border-gray-700 dark:bg-gray-900">
          <p class="text-sm font-semibold text-gray-900 dark:text-gray-100">目标网页暂时无法内嵌显示</p>
          <p class="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
            对方站点可能设置了 <code class="rounded bg-gray-100 px-1 py-0.5 text-[11px] dark:bg-gray-800">X-Frame-Options</code>
            或 <code class="rounded bg-gray-100 px-1 py-0.5 text-[11px] dark:bg-gray-800">CSP frame-ancestors</code> 禁止内嵌，或当前网络超时。
          </p>
          <div class="mt-2.5 flex flex-wrap justify-center gap-2">
            <a
              :href="openExternalUrl"
              target="_blank"
              rel="noopener noreferrer"
              class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover"
            >
              在新标签页打开
            </a>
            <button
              type="button"
              class="rounded-lg border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
              @click="reloadFrame"
            >
              重试加载
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 全屏专注预览 Modal -->
    <Teleport to="body">
      <div
        v-if="fullscreenOpen && resolvedUrl"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-3 backdrop-blur-xs sm:p-6"
        @click.self="fullscreenOpen = false"
      >
        <div
          ref="fullscreenDialogRef"
          role="dialog"
          aria-modal="true"
          tabindex="-1"
          class="flex h-[86vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl outline-none dark:border-gray-700 dark:bg-gray-900"
        >
          <div class="flex items-center justify-between gap-3 border-b border-gray-200 px-4 py-3 dark:border-gray-800">
            <div class="min-w-0">
              <h3 class="truncate text-sm font-bold text-gray-900 dark:text-gray-100">
                {{ widget.title || "专注预览" }}
              </h3>
              <p class="truncate font-mono text-[11px] text-gray-400">{{ displayUrl }}</p>
            </div>
            <div class="flex shrink-0 items-center gap-2">
              <a
                :href="openExternalUrl"
                target="_blank"
                rel="noopener noreferrer"
                class="rounded-lg border border-gray-200 px-2.5 py-1 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300"
              >
                新标签打开
              </a>
              <button
                type="button"
                class="rounded-lg bg-gray-900 px-3 py-1 text-xs font-medium text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900"
                @click="fullscreenOpen = false"
              >
                关闭
              </button>
            </div>
          </div>
          <iframe
            :src="resolvedUrl"
            class="flex-1 border-0 bg-white dark:bg-gray-950"
            :title="widget.title || '专注预览'"
            :sandbox="iframeSandbox"
            referrerpolicy="no-referrer"
          />
        </div>
      </div>
    </Teleport>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import {
  hasRawAuthorityAtSign,
  hasUnsafeUrlPath,
  isInternalShareUrl,
  isSameSiteNonShareUrl,
  isValidShareId,
} from "@/utils/workbenchUrl"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"
import type { WorkbenchWidget } from "@/types/workbench"

const props = defineProps<{
  widget: WorkbenchWidget
  editing?: boolean
  customHeightPx?: number | null
}>()

defineEmits<{
  (e: "configure", widget: WorkbenchWidget): void
}>()

const LOAD_TIMEOUT_MS = 8000
const frameKey = ref(0)
const loading = ref(false)
const failed = ref(false)
const fullscreenOpen = ref(false)
const fullscreenDialogRef = ref<HTMLElement | null>(null)
let timeoutHandle: ReturnType<typeof setTimeout> | null = null

useWorkbenchDialogFocus({
  visible: () => fullscreenOpen.value && Boolean(resolvedUrl.value),
  dialog: fullscreenDialogRef,
})

function sanitizeDisplayUrl(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed) return ""
  if (trimmed.startsWith("//")) return ""
  if (hasUnsafeUrlPath(trimmed)) return ""
  if (trimmed.startsWith("/")) {
    return isInternalShareUrl(trimmed, window.location.origin) ? trimmed : ""
  }
  if (/^https?:\/\//i.test(trimmed)) {
    if (hasRawAuthorityAtSign(trimmed)) return ""
    try {
      const parsed = new URL(trimmed)
      if (!parsed.hostname || parsed.username || parsed.password) return ""
      return trimmed
    } catch {
      return ""
    }
  }
  return ""
}

const normalizedShareId = computed(() => {
  const cfg = props.widget.config || {}
  if (cfg.source_mode !== "share") return ""
  const raw = String(cfg.share_id || "").trim()
  return isValidShareId(raw) ? raw : ""
})

const hasInvalidShareId = computed(() => {
  const cfg = props.widget.config || {}
  if (cfg.source_mode !== "share") return false
  const raw = String(cfg.share_id || "").trim()
  return Boolean(raw) && !isValidShareId(raw)
})

const blockedSelfEmbed = computed(() => {
  if (hasInvalidShareId.value) return true
  const cfg = props.widget.config || {}
  if (cfg.source_mode === "share" && normalizedShareId.value) return false
  const raw = (cfg.url || "").trim()
  if (!raw) return false
  if (hasUnsafeUrlPath(raw)) return true
  if (raw.startsWith("/")) {
    return !isInternalShareUrl(raw, window.location.origin)
  }
  if (typeof window !== "undefined" && isSameSiteNonShareUrl(raw, window.location.origin)) {
    return true
  }
  return false
})

const openExternalUrl = computed(() => {
  if (blockedSelfEmbed.value) return ""
  const cfg = props.widget.config || {}
  if (cfg.source_mode === "share" && normalizedShareId.value) {
    return `/s/${encodeURIComponent(normalizedShareId.value)}`
  }
  return sanitizeDisplayUrl(cfg.url || "")
})

const isPlatformShare = computed(() => {
  if (hasInvalidShareId.value) return false
  const cfg = props.widget.config || {}
  if (cfg.source_mode === "share" && normalizedShareId.value) return true
  const base = openExternalUrl.value
  if (!base) return false
  return isInternalShareUrl(base, window.location.origin)
})

// 同源 /s/ 分享页的 HTML 预览已由 SharedFile.vue 二层沙箱与后端 CSP 严格隔离，
// 外层不设 sandbox 才能让 Chromium 内置 PDF 阅读器与同源下载正常工作；
// 外部网页继续严格受沙箱保护且禁止下载与弹窗逃逸，并搭配 referrerpolicy="no-referrer"。
const iframeSandbox = computed<string | undefined>(() =>
  isPlatformShare.value
    ? undefined
    : "allow-scripts allow-same-origin allow-forms allow-popups",
)

const resolvedUrl = computed(() => {
  const base = openExternalUrl.value
  if (!base) return ""
  const clean = props.widget.config?.clean_embed !== false
  if (isPlatformShare.value && clean) {
    try {
      const parsed = new URL(base, window.location.origin)
      if (parsed.searchParams.get("embed") !== "1" && parsed.searchParams.get("clean") !== "1") {
        parsed.searchParams.set("embed", "1")
      }
      return base.startsWith("/")
        ? `${parsed.pathname}${parsed.search}${parsed.hash}`
        : parsed.toString()
    } catch {
      if (/[?&](embed|clean)=1\b/.test(base)) return base
      return base.includes("?") ? `${base}&embed=1` : `${base}?embed=1`
    }
  }
  return base
})

const displayUrl = computed(() => openExternalUrl.value)

const heightClass = computed(() => {
  if (typeof props.customHeightPx === "number" && Number.isFinite(props.customHeightPx)) {
    return "min-h-0 flex-1"
  }
  const h = props.widget.config?.height || "md"
  if (h === "sm") return "min-h-[260px] h-[260px]"
  if (h === "lg") return "min-h-[520px] h-[520px]"
  return "min-h-[380px] h-[380px]"
})

function clearTimer() {
  if (timeoutHandle !== null) {
    clearTimeout(timeoutHandle)
    timeoutHandle = null
  }
}

function startWatch() {
  clearTimer()
  if (!resolvedUrl.value) {
    loading.value = false
    failed.value = false
    return
  }
  loading.value = true
  failed.value = false
  timeoutHandle = setTimeout(() => {
    if (loading.value) {
      loading.value = false
      failed.value = true
    }
  }, LOAD_TIMEOUT_MS)
}

function reloadFrame() {
  frameKey.value += 1
  startWatch()
}

function handleLoad() {
  clearTimer()
  loading.value = false
  failed.value = false
}

function markFailed() {
  clearTimer()
  loading.value = false
  failed.value = true
}

watch(resolvedUrl, () => {
  frameKey.value += 1
  if (!fullscreenOpen.value) startWatch()
}, { immediate: true })

watch(fullscreenOpen, (open) => {
  if (open) {
    // 进入全屏时卡片内 iframe 会卸载，必须立刻停掉超时计时器，避免误判加载失败
    clearTimer()
    loading.value = false
  } else if (resolvedUrl.value) {
    frameKey.value += 1
    startWatch()
  }
})

function onKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === "Escape" && fullscreenOpen.value) {
    fullscreenOpen.value = false
  }
}

onMounted(() => {
  window.addEventListener("keydown", onKeydown)
})

onBeforeUnmount(() => {
  clearTimer()
  window.removeEventListener("keydown", onKeydown)
})
</script>
