<script setup lang="ts">
import { computed, defineAsyncComponent, onUnmounted, ref, shallowRef, watch } from 'vue'
import axios from '@/utils/axios'
import type { CanvasDocumentMeta } from '@/types/canvas'
// 宿主容器的基础样式（width / height）；组件内部样式由 Shadow DOM 自动注入
import '@file-viewer/vue3/dist/file-viewer3.css'

const props = defineProps<{
  /** 需要鉴权的文档地址；走 axios 获取，因此跨站嵌入场景同样可用 */
  url?: string
  /**
   * 直接给出文本内容时使用：跳过网络请求，由本组件包装成 File 交给渲染器。
   * 画布的文本格式已经取到内容，不必再由本组件重复请求一次。
   */
  content?: string
  filename: string
  meta?: CanvasDocumentMeta
  theme: 'light' | 'dark'
  /** 公开分享等未登录场景：401 时只在本组件内展示加载失败，不触发全局跳登录页 */
  ignoreAuthRedirect?: boolean
}>()

const emit = defineEmits<{
  (e: 'error', message: string): void
  (e: 'fallback-download'): void
}>()

/**
 * 懒加载组件本体：file-viewer 及其 renderer / Worker / WASM 资产
 * 不进入首屏包，仅在真正打开文档时才加载。
 *
 * 渲染器注册模块也在这里加载（`vite.config.ts` 已关掉插件的 HTML 入口注入）：
 * 否则全部渲染器会被 index.html 的 modulepreload 拉进首屏——那是约 1MB 的
 * 「可能永远用不到」的下载，挂在第三方站点里的挂件首屏尤其受影响。
 * 先注册再取组件，保证 FileViewer 渲染时注册表已就绪。
 */
const FileViewer = defineAsyncComponent(async () => {
  await import('virtual:file-viewer-renderers')
  const mod = await import('@file-viewer/vue3')
  return mod.FileViewer
})

type ViewerStatus = 'loading' | 'ready' | 'error'

const status = ref<ViewerStatus>('loading')
const errorMessage = ref('')
/** 用 shallowRef 保存文件对象：无需深层响应式，也避免 Vue 代理二进制对象 */
const fileBlob = shallowRef<File | null>(null)

let controller: AbortController | null = null

async function loadBlob() {
  controller?.abort()
  controller = new AbortController()

  status.value = 'loading'
  errorMessage.value = ''
  fileBlob.value = null

  const resolvedName = props.meta?.filename || props.filename || 'document'

  // 直接给出内容：不请求网络（画布文本格式走这条）。
  // 空字符串是合法内容（空文件），因此用 undefined/null 判断而不是真值判断。
  if (props.content !== undefined && props.content !== null) {
    fileBlob.value = new File([props.content], resolvedName, { type: props.meta?.mime || '' })
    status.value = 'ready'
    return
  }

  if (!props.url) {
    status.value = 'error'
    errorMessage.value = '缺少文件地址'
    emit('error', errorMessage.value)
    return
  }

  try {
    const response = await axios.get(props.url, {
      responseType: 'blob',
      signal: controller.signal,
      headers: props.ignoreAuthRedirect ? { 'X-Ignore-Auth-Redirect': '1' } : undefined,
    })
    // 必须包装成带文件名的 File：渲染器靠扩展名选择预览链路，
    // 裸 Blob 没有 name，会导致 renderer 选择失败。
    // 仍然不创建对象 URL，从根上避免对象 URL 泄漏。
    const blob = response.data as Blob
    fileBlob.value = new File(
      [blob],
      props.meta?.filename || props.filename || 'document',
      { type: props.meta?.mime || blob.type || '' },
    )
    status.value = 'ready'
  } catch (err: any) {
    const canceled = err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED'
    if (canceled) return
    status.value = 'error'
    errorMessage.value = err?.response?.data?.detail || err?.message || '文档加载失败'
    emit('error', errorMessage.value)
  }
}

const viewerOptions = computed(() => ({
  theme: props.theme,
  locale: 'auto',
  // 默认 auto 会解析为 Shadow DOM，组件样式不会污染画布
  styleIsolation: 'auto' as const,
}))

const resolvedFilename = computed(() => props.meta?.filename || props.filename || 'document')
const resolvedType = computed(() => props.meta?.mime)

watch(() => [props.url, props.content], loadBlob, { immediate: true })

onUnmounted(() => {
  controller?.abort()
  controller = null
})
</script>

<template>
  <div class="w-full h-full min-h-[500px] relative">
    <div
      v-if="status === 'loading'"
      class="flex h-full min-h-[500px] w-full flex-col items-center justify-center gap-3 text-xs text-gray-400 dark:text-gray-500"
    >
      <div class="h-6 w-6 animate-spin rounded-full border-2 border-gray-200 border-t-primary dark:border-gray-700"></div>
      <span>正在加载文档…</span>
    </div>

    <div
      v-else-if="status === 'error'"
      class="flex h-full min-h-[500px] w-full flex-col items-center justify-center gap-3 px-6 text-center"
    >
      <p class="text-xs text-gray-500 dark:text-gray-400">{{ errorMessage }}</p>
      <button
        type="button"
        class="rounded-lg bg-primary px-3 py-1.5 text-xs font-bold text-white hover:bg-primary/90"
        @click="emit('fallback-download')"
      >
        下载原文件
      </button>
    </div>

    <FileViewer
      v-else-if="fileBlob"
      :file="fileBlob ?? undefined"
      :filename="resolvedFilename"
      :type="resolvedType"
      :options="viewerOptions"
      class="h-full w-full"
    />
  </div>
</template>
