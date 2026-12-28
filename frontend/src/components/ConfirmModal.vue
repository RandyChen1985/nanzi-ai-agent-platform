<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  popExternalDialogTrap,
  pushExternalDialogTrap,
} from './workbench/useWorkbenchDialogFocus'

interface Props {
  title: string
  message?: string
  confirmText?: string
  cancelText?: string
  type?: 'danger' | 'primary' | 'warning'
  loading?: boolean
  details?: string[]
  detailsLabel?: string
  detailsLimit?: number
  /** 危险操作默认把焦点放到「取消」，防一个回车就确认清空。 */
  initialFocus?: 'confirm' | 'cancel'
}

const props = withDefaults(defineProps<Props>(), {
  confirmText: '确认',
  cancelText: '取消',
  type: 'danger',
  loading: false,
  details: () => [],
  detailsLabel: '影响配置',
  detailsLimit: 5
})

const emit = defineEmits<{
  (e: 'confirm'): void
  (e: 'cancel'): void
}>()

const dialogRef = ref<HTMLElement | null>(null)
const confirmButtonRef = ref<HTMLButtonElement | null>(null)
const cancelButtonRef = ref<HTMLButtonElement | null>(null)
const showAllDetails = ref(false)
const dialogTrapToken = Symbol('confirm-modal-trap')
const visibleDetails = computed(() => props.details?.slice(0, props.detailsLimit) || [])
const hasHiddenDetails = computed(() => (props.details?.length || 0) > props.detailsLimit)

const toggleDetails = () => {
  showAllDetails.value = !showAllDetails.value
}

const handleKeydown = (e: KeyboardEvent) => {
  if (e.isComposing || e.keyCode === 229) return
  if (e.key === 'Escape') {
    // 无论是否 loading，确认框处于顶层时必须拦截并消费 Esc，防止事件穿透到底层抽屉或弹窗
    e.preventDefault()
    e.stopPropagation()
    if (props.loading) return
    emit('cancel')
    return
  }
  if (e.key === 'Enter') {
    const active = document.activeElement as HTMLElement | null
    // 仅当焦点位于当前确认框内部且落在「取消 / 展开查看」等非确认按钮的交互元素（或插槽表单控件）上时，
    // 非 loading 时放行原生行为；焦点已逃逸到确认框外部（如 Shift+Tab）时仍阻断，防止穿透点击底层页面！
    const isOtherInteractiveInside =
      active !== null &&
      Boolean(dialogRef.value?.contains(active)) &&
      active !== confirmButtonRef.value &&
      Boolean(active.closest('button, a[href], input, textarea, select'))
    if (isOtherInteractiveInside) {
      if (props.loading) {
        e.preventDefault()
        e.stopPropagation()
      }
      return
    }
    e.preventDefault()
    e.stopPropagation()
    if (props.loading) return
    emit('confirm')
  }
}

onMounted(() => {
  pushExternalDialogTrap(dialogTrapToken)
  if (props.initialFocus === 'cancel') {
    cancelButtonRef.value?.focus()
  } else {
    confirmButtonRef.value?.focus()
  }
  document.addEventListener('keydown', handleKeydown, true)
})

onUnmounted(() => {
  popExternalDialogTrap(dialogTrapToken)
  document.removeEventListener('keydown', handleKeydown, true)
})
</script>

<template>
  <Teleport to="body">
    <div
      class="fixed inset-0 z-[13000] flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      @click.self="!loading && $emit('cancel')"
    >
      <!-- 宽度：原来是 384px（`max-w-sm`），中文长句会折成每行十来个字的碎行，统一放宽到 512px -->
      <!-- 限高可滚：文案较长（多段说明）时小屏会把按钮挤出视口，整体可滚比裁掉按钮更安全
           （数据集弹窗当年就踩过「看不到确定按钮」这个坑） -->
      <div
        ref="dialogRef"
        class="bg-white dark:bg-gray-800 rounded-xl shadow-2xl w-full max-w-lg flex flex-col overflow-hidden max-h-[calc(var(--app-height,100dvh)-2rem)] scale-100 transition-transform duration-200"
      >
        <div class="min-h-0 flex-1 overflow-y-auto p-6 text-center">
          <div class="mx-auto flex items-center justify-center h-12 w-12 rounded-full mb-4" :class="{
            'bg-red-100 text-red-600': type === 'danger',
            'bg-primary/10 text-blue-600': type === 'primary',
            'bg-yellow-100 text-yellow-600': type === 'warning'
          }">
            <svg v-if="type === 'danger'" class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" /></svg>
            <svg v-else-if="type === 'warning'" class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" /></svg>
            <svg v-else class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
          </div>
          <h3 class="text-lg leading-6 font-medium text-gray-900 dark:text-gray-100">{{ title }}</h3>
          <!-- slot 优先：有 slot 内容时左对齐展示结构化信息；否则回退到 message 文本 -->
          <div v-if="$slots.default" class="mt-3 text-left">
            <slot />
          </div>
          <!-- 长文案或含多行换行时左对齐（居中会让每一行都参差不齐），单行短文案仍居中保持紧凑观感 -->
          <p
            v-else-if="message"
            class="text-sm leading-relaxed text-gray-500 dark:text-gray-400 mt-2 whitespace-pre-line break-words"
            :class="(message.length > 40 || message.includes('\n')) ? 'text-left' : 'text-center'"
          >{{ message }}</p>
          <div v-if="details?.length" class="mt-3 text-left">
            <p class="mb-1 text-xs font-semibold text-gray-500 dark:text-gray-400">
              {{ detailsLabel }}（{{ details.length }}）
            </p>
            <ul class="max-h-36 space-y-1 overflow-y-auto rounded-lg bg-gray-50 p-2 text-xs text-gray-600 dark:bg-gray-900/40 dark:text-gray-300">
              <li v-for="(detail, index) in (showAllDetails ? details : visibleDetails)" :key="`${index}-${detail}`" class="break-words leading-relaxed" :title="detail">
                {{ detail }}
              </li>
            </ul>
            <button
              v-if="hasHiddenDetails"
              type="button"
              class="mt-1 text-xs font-medium text-primary hover:underline"
              @click="toggleDetails"
            >
              {{ showAllDetails ? '收起列表' : `还有 ${details.length - detailsLimit} 个，展开查看` }}
            </button>
          </div>
        </div>
        <div class="shrink-0 bg-gray-50 dark:bg-gray-900/50 px-4 py-3 sm:px-6 sm:flex sm:flex-row-reverse">
          <button
            ref="confirmButtonRef"
            @click="!loading && $emit('confirm')"
            type="button"
            class="w-full inline-flex justify-center items-center gap-1.5 rounded-md border border-transparent shadow-sm px-4 py-2 text-base font-medium text-white sm:ml-3 sm:w-auto sm:text-sm transition-all focus:outline-none focus:ring-2 focus:ring-offset-2 disabled:opacity-60 disabled:cursor-not-allowed"
            :class="{
              'bg-red-600 hover:bg-red-700 focus:ring-red-500': type === 'danger',
              'bg-primary hover:bg-primary-dark focus:ring-primary': type === 'primary',
              'bg-yellow-600 hover:bg-yellow-700 focus:ring-yellow-500': type === 'warning'
            }"
            :disabled="loading"
          >
            <!-- SVG Loading Spinner -->
            <svg v-if="loading" class="animate-spin -ml-1 mr-1 h-4 w-4 text-white" fill="none" viewBox="0 0 24 24">
              <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
              <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
            </svg>
            <span>{{ loading ? '处理中...' : confirmText }}</span>
          </button>
          <button
            ref="cancelButtonRef"
            @click="!loading && $emit('cancel')" 
            type="button" 
            class="mt-3 w-full inline-flex justify-center rounded-md border border-gray-300 dark:border-gray-600 shadow-sm px-4 py-2 bg-white dark:bg-gray-800 text-base font-medium text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-700 sm:mt-0 sm:ml-3 sm:w-auto sm:text-sm focus:outline-none disabled:opacity-50 disabled:cursor-not-allowed"
            :disabled="loading"
          >
            {{ cancelText }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
