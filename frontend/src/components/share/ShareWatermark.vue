<template>
  <!--
    公开分享页防截屏水印（会话分享页与文件分享页共用）。

    - 固定浅色页上使用克制的 4% 深石板灰斜向 SVG 砖墙平铺，不干扰阅读、截屏可溯源；
    - 置于正文/气泡/文件预览 iframe 之上（z-index: 45），pointer-events: none 不拦任何交互；
    - 打印 / 存为 PDF 时通过 @media print 隐藏，保持纸面整洁。
  -->
  <div
    v-if="enabled && tile.dataUrl"
    ref="layerEl"
    :key="renderKey"
    class="share-watermark"
    aria-hidden="true"
    :style="layerStyle"
  />
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import {
  buildWatermarkSvgTile,
  buildWatermarkText,
  formatWatermarkTimestamp,
} from '@/utils/shareWatermark'

const props = withDefaults(
  defineProps<{
    /** 分享人账号名（meta.owner_display） */
    ownerDisplay?: string
    /** 是否启用水印（分享页默认始终开启） */
    enabled?: boolean
  }>(),
  {
    ownerDisplay: '',
    enabled: true,
  },
)

const layerEl = ref<HTMLElement | null>(null)
const renderKey = ref(0)
/** 以分钟字符串作为响应式键：每 15 秒校验一次，仅在分钟真正翻页时才重建 SVG。 */
const minuteStamp = ref(formatWatermarkTimestamp())
const nowDate = ref(new Date())

const watermarkText = computed(() => {
  void minuteStamp.value
  return buildWatermarkText(props.ownerDisplay, nowDate.value)
})
const tile = computed(() => buildWatermarkSvgTile(watermarkText.value))

const layerStyle = computed<Record<string, string>>(() => ({
  backgroundImage: tile.value.dataUrl ? `url("${tile.value.dataUrl}")` : 'none',
  backgroundRepeat: 'repeat',
  backgroundPosition: '0 0',
  backgroundSize: tile.value.width > 0 ? `${tile.value.width}px ${tile.value.height}px` : 'auto',
}))

/** 正常水印层不应被写入任何布局/可见性内联样式；出现任一项即视为篡改。 */
const FORBIDDEN_INLINE_PROPS = [
  'display',
  'visibility',
  'opacity',
  'filter',
  'transform',
  'clip-path',
  'width',
  'height',
  'z-index',
  'position',
  'inset',
  'top',
  'left',
  'right',
  'bottom',
] as const

let timerId: number | null = null
let selfObserver: MutationObserver | null = null
let parentObserver: MutationObserver | null = null
let restoring = false

function disconnectObservers(): void {
  selfObserver?.disconnect()
  selfObserver = null
  parentObserver?.disconnect()
  parentObserver = null
}

/**
 * 基础防篡改：水印节点被从 DOM 移除或内联样式/属性被篡改时自动重建。
 * 通过 `restoring` 闸门避免自我恢复触发递归观察；`@media print` 走样式表不改内联属性，不受影响。
 */
function triggerRestore(): void {
  if (restoring || !props.enabled) return
  restoring = true
  disconnectObservers()
  renderKey.value += 1
  void nextTick(() => {
    restoring = false
    attachObservers()
  })
}

function isLayerTampered(el: HTMLElement): boolean {
  if (!el.isConnected || el.hidden || !el.classList.contains('share-watermark')) {
    return true
  }
  const style = el.style
  for (const prop of FORBIDDEN_INLINE_PROPS) {
    if (style.getPropertyValue(prop)) return true
  }
  if (!style.backgroundImage || style.backgroundImage === 'none') {
    return true
  }
  if (tile.value.dataUrl && !style.backgroundImage.includes(tile.value.dataUrl)) {
    return true
  }
  return false
}

function attachObservers(): void {
  disconnectObservers()
  if (!props.enabled || typeof MutationObserver === 'undefined') return
  const el = layerEl.value
  if (!el) return

  selfObserver = new MutationObserver(() => {
    if (restoring) return
    const current = layerEl.value
    if (!current || isLayerTampered(current)) {
      triggerRestore()
    }
  })
  selfObserver.observe(el, {
    attributes: true,
    attributeFilter: ['style', 'class', 'hidden'],
  })

  if (el.parentElement) {
    parentObserver = new MutationObserver((mutations) => {
      if (restoring) return
      for (const mutation of mutations) {
        for (const removed of Array.from(mutation.removedNodes)) {
          if (removed === el) {
            triggerRestore()
            return
          }
        }
      }
    })
    parentObserver.observe(el.parentElement, { childList: true })
  }
}

watch(
  () => [props.enabled, tile.value.dataUrl] as const,
  () => {
    void nextTick(() => attachObservers())
  },
)

function syncClock(): void {
  const now = new Date()
  const next = formatWatermarkTimestamp(now)
  if (next !== minuteStamp.value) {
    nowDate.value = now
    minuteStamp.value = next
  }
}

onMounted(() => {
  syncClock()
  void nextTick(() => attachObservers())
  // 每 15 秒检查一次分钟变化：准点翻分钟且无多余重渲染
  timerId = window.setInterval(syncClock, 15_000)
})

onBeforeUnmount(() => {
  disconnectObservers()
  if (timerId !== null) {
    window.clearInterval(timerId)
    timerId = null
  }
})
</script>

<style scoped>
.share-watermark {
  position: fixed;
  inset: 0;
  z-index: 45;
  pointer-events: none;
  user-select: none;
  overflow: hidden;
}

@media print {
  /* 打印 / 存为 PDF 时隐藏水印，保持导出文档整洁 */
  .share-watermark {
    display: none !important;
  }
}
</style>
