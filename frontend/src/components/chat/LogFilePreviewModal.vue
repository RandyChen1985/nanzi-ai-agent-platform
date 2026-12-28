<script lang="ts">
import type { CanvasDocumentMeta } from '@/types/canvas'

/** 可内嵌预览的类型（与 `resolveGeneratedPreviewPlan().canvasType` 对齐） */
export type LogFilePreviewKind = 'pdf' | 'image' | 'document' | 'html' | 'csv' | 'code'

/** 预览载荷：type 直接用画布类型枚举，调用方拿不到时传空串走「不支持内嵌」 */
export interface LogFilePreviewPayload {
  type: LogFilePreviewKind | string
  title: string
  /** PDF / Office / 图片 / HTML 场景是文件地址；文本场景是正文内容 */
  content: string
  documentMeta?: CanvasDocumentMeta
  /**
   * 可选的自定义下载地址。
   *
   * 工作区文件（用户附件）的预览走 `/chat/fs/preview`、下载必须走 `/chat/fs/download`：
   * 预览接口按扩展名白名单放行，zip / 无扩展名文件在那里会 400。产物链接则直接靠
   * `?download=1`，所以默认值仍是 `buildArtifactDownloadUrl`。
   */
  downloadUrl?: string
  /**
   * 多文件 HTML 的目录级签名地址。
   *
   * 有它时 iframe 用真实 URL 加载入口页，同目录的 CSS / JS / JSON 才能随相对引用
   * 一起加载；没有（换票失败 / 单文件权限）仍回退 `srcdoc` 单文件渲染。
   */
  serveUrl?: string
  /** 目录级签名地址的过期时间（unix 秒），供调用方安排续签。 */
  serveExpiresAt?: number
  /** 续签目录票据时使用的资源标识（只有 `serveUrl` 的 ref 调用方会填）。 */
  serveRef?: string
}
</script>

<script setup lang="ts">
/**
 * 只读文件预览弹窗：聊天日志 / 公开分享会话 / 分享文件页 / 智能体历史弹窗共用。
 *
 * 为什么需要它：`MessageRenderer` 对 PDF / Office / 图片 / HTML 链接的处理是
 * 「emit('open-canvas') 后立刻 preventDefault」，聊天页由画布面板接管；而审计页、
 * 分享页没有画布宿主，此前事件无人监听、默认行为又被拦掉，于是**点文件毫无反应**
 * （用户反馈的「聊天里能打开、日志里打不开文件」）。
 *
 * 这里刻意只做「看一眼文件」，不接画布的编辑 / 保存到目录 / 缩放平移：
 * 这些宿主看的往往是他人会话，工作区写入语义不成立。
 *
 * 鉴权细节：`/api/**` 的文件地址要求 `X-API-Key`，**不能直接塞进 `<img src>` / `<iframe src>`**
 * （浏览器标签不会带请求头，会 401）。所以这类地址统一先用 axios 取回内容，图片 / PDF
 * 转成 objectURL，HTML / 文本转成 srcdoc 或纯文本；`/static/` 与外部 http(s) 地址才直接引用。
 *
 * 文本分支为什么必须自己解码：交给 XHR 直接取文本时，浏览器一律按 UTF-8 解码，
 * GBK（Windows 中文 Excel 另存 CSV）里的中文会变成 U+FFFD，而 U+FFFD 不可逆——用户反馈过
 * 画布预览乱码、保存后又把源文件写坏。所以文本一律取 `arraybuffer` 再交给 `decodeAxiosTextData` 探测。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowDownTrayIcon,
  ArrowTopRightOnSquareIcon,
  ArrowPathIcon,
  ExclamationTriangleIcon,
  XMarkIcon,
} from '@heroicons/vue/24/outline'
import axios from '@/utils/axios'
import DocumentViewer from '@/components/embed/DocumentViewer.vue'
import { useDarkThemeFlag } from '@/composables/useDarkThemeFlag'
import { buildArtifactDownloadUrl } from '@/utils/generatedFilePreviewPlan'
import { readErrorDetail } from '@/utils/httpErrorDetail'
import { renderMarkdown } from '@/utils/markdown'
import { decodeAxiosTextData } from '@/utils/textEncoding'

const props = defineProps<{
  open: boolean
  payload: LogFilePreviewPayload | null
}>()

const emit = defineEmits<{ (e: 'close'): void }>()

const isDark = useDarkThemeFlag()
const viewerTheme = computed<'light' | 'dark'>(() => (isDark.value ? 'dark' : 'light'))

const filename = computed(() => props.payload?.documentMeta?.filename || props.payload?.title || '文件')
const fileUrl = computed(() => String(props.payload?.content || ''))

/** 判断是否同源 `/api/` 或 `/static/` 地址（同时兼容相对路径与带当前域名的绝对 URL）。 */
const isSameOriginManagedUrl = (url: string): boolean => {
  if (!url) return false
  if (/^\/(api|static)\//.test(url)) return true
  if (!/^(https?:)?\/\//i.test(url)) return false
  if (typeof window === 'undefined' || !window.location?.origin) return false
  try {
    const parsed = new URL(url, window.location.origin)
    return parsed.origin === window.location.origin && /^\/(api|static)\//.test(parsed.pathname)
  } catch {
    return false
  }
}

const isGeneratedFileUrl = (url: string): boolean =>
  /\/api\/v1\/chat\/generated-files\/[0-9a-f]{32}\b/i.test(url)

const isDataUrl = computed(() => /^data:/i.test(fileUrl.value))
const needsFetch = computed(() => isSameOriginManagedUrl(fileUrl.value))
const isExternalHttpUrl = computed(() => !needsFetch.value && /^(https?:)?\/\//i.test(fileUrl.value))

const TYPE_LABELS: Record<string, string> = {
  pdf: 'PDF',
  document: '文档',
  image: '图片',
  html: '网页',
  csv: 'CSV',
  code: '文本',
}

const INLINE_KINDS = new Set<LogFilePreviewKind | string>(['pdf', 'image', 'document', 'html', 'csv', 'code'])

/**
 * 地址是否真的能加载。
 *
 * 消息里还可能出现 `canvas://file?path=…` 这类画布内部协议（AI 回复里写成链接时），
 * iframe / img / axios 都不认它；这些宿主又没有画布面板来解析，所以宁可走「不支持内嵌」
 * 分支，也不要渲染一块空白 iframe 让人以为文件坏了。
 */
const isLoadableUrl = computed(() => {
  const url = fileUrl.value
  if (!url) return false
  return (
    /^(https?:)?\/\//i.test(url)
    || url.startsWith('/api/')
    || url.startsWith('/static/')
    || url.startsWith('data:')
  )
})

/**
 * 下载地址：
 * - 显式传 `downloadUrl`（工作区附件 `/fs/download`）优先；
 * - 仅 AI 产物接口（`/api/v1/chat/generated-files/...`）追加 `download=1`，
 *   避免破坏第三方预签名 URL（OSS/S3）或 `data:` URL。
 */
const downloadUrl = computed(() => {
  if (props.payload?.downloadUrl) return props.payload.downloadUrl
  if (!fileUrl.value || !isLoadableUrl.value) return ''
  return isGeneratedFileUrl(fileUrl.value) ? buildArtifactDownloadUrl(fileUrl.value) : fileUrl.value
})

const inlineKind = computed<LogFilePreviewKind | 'unsupported'>(() => {
  const type = props.payload?.type || ''
  if (!isLoadableUrl.value || !INLINE_KINDS.has(type)) return 'unsupported'
  // 跨域外部地址无法通过 axios 拉取纯文本（会被 CORS 拒），降级为「不支持内嵌」给出出口，避免渲染空 <pre>
  if (isExternalHttpUrl.value && (type === 'code' || type === 'csv')) return 'unsupported'
  return type as LogFilePreviewKind
})

/** 独立校验多文件 HTML 目录签名地址协议：仅允许同源 /api/ 相对路径或合法 http(s)://，拒绝控制字符、反斜杠、路径穿越及危险协议。 */
const isSafeHtmlServeUrl = (url: string): boolean => {
  if (!url || url.startsWith('//') || /[\u0000-\u001f\u007f]/.test(url)) return false
  if (url.startsWith('/api/')) {
    const withoutHash = url.split('#', 1)[0] || ''
    const pathPart = withoutHash.split('?', 1)[0] || ''
    if (pathPart.includes('\\')) return false
    if (pathPart.split('/').some((segment) => segment === '..')) return false
    let decoded: string
    try {
      decoded = decodeURIComponent(pathPart)
    } catch {
      return false
    }
    if (/[\u0000-\u001f\u007f]/.test(decoded) || decoded.includes('\\')) return false
    if (decoded.split('/').some((segment) => segment === '..')) return false
    return decoded.startsWith('/api/')
  }
  if (!/^https?:\/\//i.test(url)) return false
  try {
    const parsed = new URL(url)
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') && Boolean(parsed.hostname)
  } catch {
    return false
  }
}

/** 多文件 HTML 的目录级预览地址；为空时保留 srcdoc 单文件回退。 */
const htmlServeUrl = computed(() => {
  if (inlineKind.value !== 'html') return ''
  const url = String(props.payload?.serveUrl || '').trim()
  return isSafeHtmlServeUrl(url) ? url : ''
})

const typeLabel = computed(() => TYPE_LABELS[inlineKind.value] || '文件')

const loading = ref(false)
const loadError = ref('')
/** 图片 / PDF 的 blob 地址 */
const objectUrl = ref('')
/** HTML / CSV / 文本的内容 */
const textContent = ref('')
const serveHtmlLoading = ref(false)
const serveHtmlReady = ref(false)
const serveHtmlError = ref('')
const serveHtmlKey = ref('')
let loadSeq = 0
let abortController: AbortController | null = null

const previewLoading = computed(
  () =>
    loading.value
    || Boolean(
      inlineKind.value === 'html'
      && htmlServeUrl.value
      && serveHtmlLoading.value
      && !serveHtmlReady.value,
    ),
)
const previewLoadError = computed(() => loadError.value || serveHtmlError.value)
const originalFileUrl = computed(() => {
  if (objectUrl.value) return objectUrl.value
  if (htmlServeUrl.value) return htmlServeUrl.value
  if (!needsFetch.value) return fileUrl.value
  return ''
})
const canOpenOriginal = computed(() => isLoadableUrl.value && Boolean(originalFileUrl.value))

const renderedMarkdown = computed(() => {
  if (inlineKind.value !== 'code') return ''
  return /\.(md|markdown)$/i.test(filename.value) ? renderMarkdown(textContent.value) : ''
})

const releaseObjectUrl = () => {
  if (objectUrl.value) {
    URL.revokeObjectURL(objectUrl.value)
    objectUrl.value = ''
  }
}

const reset = () => {
  abortController?.abort()
  abortController = null
  releaseObjectUrl()
  textContent.value = ''
  loadError.value = ''
  serveHtmlError.value = ''
  serveHtmlLoading.value = false
  loading.value = false
}

/** 公开分享页也会复用本弹窗：401 时只在本弹窗内报错，禁止触发全局 axios 拦截器踢回 /login。 */
const PREVIEW_AUTH_HEADERS = { 'X-Ignore-Auth-Redirect': '1' }

/**
 * 兜底：响应既不是可解码的字节、也不是字符串时（典型是 `transformResponse` 把它转成了对象），
 * 按旧逻辑 JSON.stringify，避免预览静默留空白。
 */
const fallbackResponseText = (data: unknown): string => {
  if (typeof data === 'string') return data
  // 字节已交给 decodeAxiosTextData 处理过，这里不再二次解读（空文件 / 只有 BOM 时本就没有正文）
  if (data === null || data === undefined || data instanceof ArrayBuffer || ArrayBuffer.isView(data)) return ''
  try {
    return JSON.stringify(data, null, 2)
  } catch {
    return String(data)
  }
}

const loadContent = async () => {
  const seq = ++loadSeq
  reset()
  if (!props.open) {
    serveHtmlReady.value = false
    serveHtmlKey.value = ''
    return
  }
  const kind = inlineKind.value
  // Office 交给 DocumentViewer 自己取（它已处理 blob + 渲染器懒加载）
  if (kind === 'unsupported' || kind === 'document') {
    serveHtmlReady.value = false
    serveHtmlKey.value = ''
    return
  }

  // 多文件 HTML 使用目录级签名 iframe。iframe 拿到 403/404 也会触发 load，
  // 无法从跨域 sandbox 内可靠区分错误页与正常页面，所以先用一次同源校验确认凭证仍可读；
  // 续签同一资源时保留当前 iframe，不重复闪 loading 遮罩。
  if (kind === 'html' && htmlServeUrl.value) {
    if (isSameOriginManagedUrl(htmlServeUrl.value)) {
      void verifyServeHtml(seq)
    } else {
      serveHtmlKey.value = serveHtmlResourceKey(htmlServeUrl.value)
      serveHtmlReady.value = true
      serveHtmlLoading.value = false
    }
    return
  }
  serveHtmlReady.value = false
  serveHtmlKey.value = ''

  // data: URL 与跨域外部 http(s) 地址直接交给浏览器原生加载（避免无谓请求或 CORS 报错）
  if (isDataUrl.value || isExternalHttpUrl.value) return

  const controller = new AbortController()
  abortController = controller
  loading.value = true
  try {
    if (kind === 'image' || kind === 'pdf') {
      const response = await axios.get(fileUrl.value, {
        responseType: 'blob',
        signal: controller.signal,
        headers: PREVIEW_AUTH_HEADERS,
      })
      if (seq !== loadSeq || !props.open) return
      const rawBlob = response.data instanceof Blob ? response.data : new Blob([response.data])
      // 某些代理或下载链路会返回 application/octet-stream，iframe 只有拿到 application/pdf 才会启用内置查看器
      const blob =
        kind === 'pdf' && rawBlob.type !== 'application/pdf'
          ? new Blob([rawBlob], { type: 'application/pdf' })
          : rawBlob
      releaseObjectUrl()
      objectUrl.value = URL.createObjectURL(blob)
    } else if (kind === 'html') {
      const response = await axios.get(fileUrl.value, {
        responseType: 'arraybuffer',
        transformResponse: [(data) => data],
        signal: controller.signal,
        headers: PREVIEW_AUTH_HEADERS,
      })
      if (seq !== loadSeq || !props.open) return
      const decoded = decodeAxiosTextData(response.data)
      // 保留原来的防御语义：拿不到文本时退到字符串化，绝不渲染一块空白 iframe
      textContent.value = decoded.text || fallbackResponseText(response.data)
    } else {
      const response = await axios.get(fileUrl.value, {
        responseType: 'arraybuffer',
        transformResponse: [(data) => data],
        signal: controller.signal,
        headers: PREVIEW_AUTH_HEADERS,
      })
      if (seq !== loadSeq || !props.open) return
      const decoded = decodeAxiosTextData(response.data)
      const raw = decoded.text || fallbackResponseText(response.data)
      // 文本预览截断：审计页里翻一份 10 万行日志没有意义，也会卡住渲染
      textContent.value = raw.length > 200_000 ? `${raw.slice(0, 200_000)}\n\n…（已截断，完整内容请下载）` : raw
    }
  } catch (error: any) {
    const canceled = error?.name === 'CanceledError' || error?.code === 'ERR_CANCELED'
    if (canceled || seq !== loadSeq || !props.open) return
    // 不再在这里手工解字节：`readErrorDetail` 已统一支持 Blob / ArrayBuffer / 字符串，
    // 各调用点各写一套反而会让口径漂移
    const detail = await readErrorDetail(error?.response?.data)
    if (seq !== loadSeq || !props.open) return
    loadError.value = detail || error?.message || '文件加载失败'
  } finally {
    if (seq === loadSeq) {
      loading.value = false
      if (abortController === controller) abortController = null
    }
  }
}

const serveHtmlResourceKey = (url: string): string => {
  const matched = url.match(/^\/api\/v1\/chat\/fs\/serve\/[^/]+\/[^/]+\/(.+)$/)
  return matched ? matched[1]! : url
}

const verifyServeHtml = async (seq: number) => {
  const url = htmlServeUrl.value
  if (!url) return
  const key = serveHtmlResourceKey(url)
  const keepReady = serveHtmlReady.value && serveHtmlKey.value === key
  if (!keepReady) {
    serveHtmlReady.value = false
    serveHtmlLoading.value = true
  } else {
    serveHtmlLoading.value = false
  }
  serveHtmlError.value = ''

  const controller = new AbortController()
  abortController = controller
  try {
    await axios.get(url, {
      responseType: 'arraybuffer',
      transformResponse: [(data) => data],
      signal: controller.signal,
      headers: PREVIEW_AUTH_HEADERS,
    })
    if (seq !== loadSeq || !props.open) return
    serveHtmlKey.value = key
    serveHtmlReady.value = true
    serveHtmlError.value = ''
  } catch (error: any) {
    const canceled = error?.name === 'CanceledError' || error?.code === 'ERR_CANCELED'
    if (canceled || seq !== loadSeq || !props.open) return
    const detail = await readErrorDetail(error?.response?.data)
    if (seq !== loadSeq || !props.open) return
    serveHtmlReady.value = false
    serveHtmlKey.value = ''
    serveHtmlError.value = detail || error?.message || '预览页面加载失败，请重试'
  } finally {
    if (seq === loadSeq) {
      serveHtmlLoading.value = false
      if (abortController === controller) abortController = null
    }
  }
}

const handleServeHtmlFrameError = () => {
  if (!htmlServeUrl.value) return
  serveHtmlReady.value = false
  serveHtmlError.value = '预览页面加载失败，请重试'
}

const close = () => emit('close')

const openInNewTab = () => {
  if (!isLoadableUrl.value) return
  // blob: 或已校验的签名 HTML 地址可直接打开；裸 /api/** 没带鉴权头，此时按钮不显示
  const url = originalFileUrl.value
  if (!url) return
  window.open(url, '_blank', 'noopener')
}

const triggerAnchorDownload = (href: string, name: string) => {
  const anchor = document.createElement('a')
  anchor.href = href
  anchor.download = name
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
}

const download = () => {
  if (!isLoadableUrl.value || !downloadUrl.value) return
  // data: 与跨域外链不走带 withCredentials 的 axios，避免跨域 CORS 拒或破坏 data URL
  if (isDataUrl.value) {
    triggerAnchorDownload(downloadUrl.value, filename.value)
    return
  }
  if (!isSameOriginManagedUrl(downloadUrl.value)) {
    window.open(downloadUrl.value, '_blank', 'noopener')
    return
  }
  axios
    .get(downloadUrl.value, { responseType: 'blob', headers: PREVIEW_AUTH_HEADERS })
    .then((response) => {
      const href = URL.createObjectURL(new Blob([response.data]))
      triggerAnchorDownload(href, filename.value)
      setTimeout(() => URL.revokeObjectURL(href), 10_000)
    })
    .catch(() => {
      // 下载失败退回浏览器默认行为，至少让用户拿到文件
      window.open(downloadUrl.value, '_blank', 'noopener')
    })
}

let lockedBodyScroll = false
let previousBodyOverflow = ''

const syncBodyScrollLock = (shouldLock: boolean) => {
  if (typeof document === 'undefined') return
  if (shouldLock && !lockedBodyScroll) {
    previousBodyOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    lockedBodyScroll = true
  } else if (!shouldLock && lockedBodyScroll) {
    document.body.style.overflow = previousBodyOverflow
    previousBodyOverflow = ''
    lockedBodyScroll = false
  }
}

const handleKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape' && props.open) {
    // 捕获阶段抢先消费 Esc，避免嵌套在 AgentHistoryModal 等弹窗上层时一次 Esc 关两层
    event.preventDefault()
    event.stopImmediatePropagation()
    close()
  }
}

watch([() => props.open, () => props.payload], () => {
  void loadContent()
  syncBodyScrollLock(props.open)
}, { immediate: true })

// 事件绑定放 onMounted：本项目有 SSR 场景，setup 顶层直接碰 window 会崩
onMounted(() => window.addEventListener('keydown', handleKeydown, true))

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown, true)
  abortController?.abort()
  abortController = null
  releaseObjectUrl()
  syncBodyScrollLock(false)
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open && payload"
      class="fixed inset-0 z-[80] flex items-center justify-center bg-slate-900/60 p-2 backdrop-blur-sm md:p-8"
      role="dialog"
      aria-modal="true"
      :aria-label="`文件预览：${filename}`"
      @click.self="close"
    >
      <div class="flex h-full max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <header class="flex shrink-0 items-center gap-2 border-b border-gray-200/80 px-3 py-2.5 md:px-4">
          <span class="shrink-0 rounded-md border border-primary/20 bg-primary/5 px-1.5 py-0.5 text-[10px] font-bold text-primary">
            {{ typeLabel }}
          </span>
          <span class="min-w-0 flex-1 truncate text-[13px] font-semibold text-slate-800" :title="filename">
            {{ filename }}
          </span>
          <button
            v-if="canOpenOriginal"
            type="button"
            class="hidden h-7 items-center gap-1 rounded-md border border-gray-200 bg-white px-2 text-[11px] font-semibold text-slate-600 transition-colors hover:border-primary/30 hover:text-primary md:inline-flex"
            title="在新窗口打开原文件"
            @click="openInNewTab"
          >
            <ArrowTopRightOnSquareIcon class="h-3.5 w-3.5" />
            原文件
          </button>
          <button
            v-if="isLoadableUrl && downloadUrl"
            type="button"
            class="inline-flex h-7 items-center gap-1 rounded-md border border-gray-200 bg-white px-2 text-[11px] font-semibold text-slate-600 transition-colors hover:border-primary/30 hover:text-primary"
            title="下载文件"
            @click="download"
          >
            <ArrowDownTrayIcon class="h-3.5 w-3.5" />
            <span class="hidden md:inline">下载</span>
          </button>
          <button
            type="button"
            class="inline-flex h-7 w-7 items-center justify-center rounded-md border border-gray-200 bg-white text-slate-500 transition-colors hover:bg-slate-50 hover:text-slate-800"
            title="关闭（Esc）"
            @click="close"
          >
            <XMarkIcon class="h-4 w-4" />
          </button>
        </header>

        <div class="relative min-h-0 flex-1 bg-slate-50">
          <div v-if="previewLoading" class="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 bg-slate-50/80 text-slate-400">
            <ArrowPathIcon class="h-5 w-5 animate-spin" />
            <span class="text-xs font-semibold">加载中…</span>
          </div>

          <div v-else-if="previewLoadError" class="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
            <ExclamationTriangleIcon class="h-9 w-9 text-amber-400" />
            <p class="text-sm font-semibold text-slate-600">文件加载失败</p>
            <p class="max-w-md break-words text-xs leading-relaxed text-slate-400">{{ previewLoadError }}</p>
            <button
              type="button"
              class="inline-flex h-8 items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-3 text-xs font-semibold text-slate-700 hover:border-primary/30 hover:text-primary"
              @click="loadContent"
            >
              重试
            </button>
          </div>

          <!-- PDF：objectURL / 直链交给浏览器内置查看器（鉴权地址必须等 objectUrl 就绪，绝不把裸 /api/** 塞进 src） -->
          <iframe
            v-else-if="inlineKind === 'pdf' && (objectUrl || !needsFetch)"
            :src="objectUrl || fileUrl"
            class="h-full w-full border-none bg-white"
            :title="filename"
          />

          <!-- 图片：居中并等比缩放 -->
          <div v-else-if="inlineKind === 'image' && (objectUrl || !needsFetch)" class="flex h-full items-center justify-center overflow-auto p-3">
            <img :src="objectUrl || fileUrl" :alt="filename" class="max-h-full max-w-full rounded-lg object-contain shadow-sm" />
          </div>

          <!-- Office（docx / xlsx / pptx）：复用聊天画布同一套渲染器，保证两处一致 -->
          <DocumentViewer
            v-else-if="inlineKind === 'document'"
            :url="fileUrl"
            :filename="filename"
            :meta="payload?.documentMeta"
            :theme="viewerTheme"
            ignore-auth-redirect
            @fallback-download="download"
          />

          <!-- HTML：只给脚本权限，不给同源权限，避免来源不明页面拿到宿主身份 -->
          <template v-else-if="inlineKind === 'html'">
            <!-- 目录级签名 iframe：相对引用由浏览器按入口页目录解析，CSS / JS 随 HTML 一起加载 -->
            <iframe
              v-if="htmlServeUrl && serveHtmlReady"
              :key="htmlServeUrl"
              :src="htmlServeUrl"
              sandbox="allow-scripts allow-forms allow-modals allow-popups"
              class="h-full w-full border-none bg-white"
              :title="filename"
              @error="handleServeHtmlFrameError"
            />
            <iframe
              v-else
              :src="isExternalHttpUrl ? fileUrl : undefined"
              :srcdoc="isExternalHttpUrl ? undefined : textContent"
              sandbox="allow-scripts allow-forms allow-popups"
              class="h-full w-full border-none bg-white"
              :title="filename"
            />
          </template>

          <!-- 文本（脚本产物 / 附件）：Markdown 走渲染，其余按纯文本展示 -->
          <div v-else-if="inlineKind === 'code' || inlineKind === 'csv'" class="h-full overflow-auto bg-white">
            <div
              v-if="renderedMarkdown"
              class="markdown-body px-4 py-3 text-[13px] leading-relaxed text-slate-800"
              v-html="renderedMarkdown"
            />
            <pre
              v-else
              class="min-h-full whitespace-pre-wrap break-words px-4 py-3 text-[12px] leading-relaxed text-slate-700"
            >{{ textContent }}</pre>
          </div>

          <!-- 其余类型（旧版 .ppt / 压缩包 / 画布内部协议）：给出口而不是空白页 -->
          <div v-else class="flex h-full flex-col items-center justify-center gap-3 px-6 py-10 text-center">
            <ExclamationTriangleIcon class="h-10 w-10 text-slate-300" />
            <p class="text-sm font-semibold text-slate-600">该类型暂不支持内嵌预览</p>
            <p class="max-w-md text-xs leading-relaxed text-slate-400">
              {{ isLoadableUrl
                ? '文件本身仍可正常打开或下载，用上方「原文件 / 下载」按钮即可。'
                : '该链接为画布内部地址，聊天日志暂不支持直接打开。' }}
            </p>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
