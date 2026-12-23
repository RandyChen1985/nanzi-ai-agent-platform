<template>
  <span
    ref="triggerRef"
    class="relative inline-flex items-center"
    @mouseenter="hovered = true"
    @mouseleave="hovered = false"
    @focusin="hovered = true"
    @focusout="onBlur"
  >
    <button
      type="button"
      class="inline-flex items-center justify-center rounded-full text-current opacity-70 transition-opacity hover:opacity-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      :aria-label="label"
      :aria-expanded="visible"
      @click.stop="pinned = !pinned"
    >
      <svg class="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
        <path
          stroke-linecap="round"
          stroke-linejoin="round"
          stroke-width="2"
          d="M12 9h.01M11 12.5h1V17h1M21 12a9 9 0 11-18 0 9 9 0 0118 0z"
        />
      </svg>
    </button>

    <Teleport to="body" :disabled="!useFixed">
      <span
        v-if="visible"
        role="tooltip"
        class="z-[60] w-64 rounded-lg px-3 py-2 text-left text-[11px] font-normal leading-relaxed shadow-lg"
        :class="[
          useFixed ? 'info-tooltip-fixed' : [
            'absolute',
            placement === 'bottom' ? 'top-full mt-2' : 'bottom-full mb-2',
            align === 'left' ? 'left-0' : 'right-0',
          ],
        ]"
        :style="useFixed ? fixedTooltipStyle : undefined"
      >
        <span class="absolute inset-0 rounded-lg bg-gray-900 opacity-95 dark:bg-gray-700"></span>
        <span class="relative block text-white">{{ text }}</span>
        <span
          class="absolute h-2 w-2 rotate-45 bg-gray-900 dark:bg-gray-700"
          :class="[
            placement === 'bottom' ? '-top-1' : '-bottom-1',
            align === 'left' ? 'left-3' : 'right-3',
          ]"
        ></span>
      </span>
    </Teleport>
  </span>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

/**
 * 自定义说明气泡，替代原生 `title`。
 *
 * 原生 tooltip 的问题：1 秒左右才出现、无法控制样式与换行、移动端（触摸）根本不显示、
 * 长解释会被压成一行。像"人数为什么和各部门相加对不上"这种需要解释清楚的文案，
 * 用原生 title 等于没解释。
 *
 * 交互：悬停即显（桌面）、点击可固定（触摸）、按钮可聚焦（键盘 Tab + Enter）。
 */
const props = withDefaults(
  defineProps<{
    /** 说明文字，可较长，气泡内会自动换行 */
    text: string
    /** 无障碍标签，默认用 text 的开头部分 */
    label?: string
    /** 气泡对齐：靠近右边界时用 right，避免横向溢出 */
    align?: 'left' | 'right'
    /** 气泡方向：默认向上；放在 overflow 容器内的表头等场景用 bottom，避免被裁切 */
    placement?: 'top' | 'bottom'
    /** 放在 overflow-x-auto 等裁剪容器内时改 position: fixed，按视口坐标定位 */
    useFixed?: boolean
  }>(),
  { label: '', align: 'right', placement: 'top', useFixed: false }
)

const hovered = ref(false)
const pinned = ref(false)
const triggerRef = ref<HTMLElement | null>(null)
const fixedTooltipStyle = ref<Record<string, string>>({})

const visible = computed(() => hovered.value || pinned.value)
const label = computed(() => props.label || props.text)

const updateFixedPosition = () => {
  if (!props.useFixed || !triggerRef.value || typeof window === 'undefined') return
  const rect = triggerRef.value.getBoundingClientRect()
  const width = 256
  let left = props.align === 'left' ? rect.left : rect.right - width
  left = Math.max(8, Math.min(left, window.innerWidth - width - 8))
  const style: Record<string, string> = {
    left: `${Math.round(left)}px`,
    width: `${width}px`,
    zIndex: '2147483000',
  }
  if (props.placement === 'bottom') {
    style.top = `${Math.round(rect.bottom + 8)}px`
  } else {
    style.bottom = `${Math.round(window.innerHeight - rect.top + 8)}px`
  }
  fixedTooltipStyle.value = style
}

const removeFixedListeners = () => {
  if (typeof window === 'undefined') return
  window.removeEventListener('resize', updateFixedPosition)
  document.removeEventListener('scroll', updateFixedPosition, true)
}

watch(visible, (isVisible) => {
  if (!props.useFixed || typeof window === 'undefined') return
  if (isVisible) {
    updateFixedPosition()
    window.addEventListener('resize', updateFixedPosition)
    document.addEventListener('scroll', updateFixedPosition, true)
    void nextTick(updateFixedPosition)
  } else {
    removeFixedListeners()
  }
})

onBeforeUnmount(removeFixedListeners)

const onBlur = () => {
  hovered.value = false
  pinned.value = false
}
</script>

<style scoped>
.info-tooltip-fixed {
  position: fixed;
}
</style>
