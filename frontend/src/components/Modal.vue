<script lang="ts">
// 模块级浮层栈：确保嵌套 Modal/Drawer 打开时只有最顶层浮层消费 Escape，防止误关底层抽屉。
let modalInstanceSeed = 0
interface OpenModalEntry {
  id: number
  getZIndex: () => number
}
const openModalStack: OpenModalEntry[] = []

const isTopmostModal = (id: number): boolean => {
  if (openModalStack.length === 0) return false
  let top = openModalStack[0]
  for (let i = 1; i < openModalStack.length; i += 1) {
    const item = openModalStack[i]
    if (!item || !top) continue
    if (item.getZIndex() >= top.getZIndex()) {
      top = item
    }
  }
  return top?.id === id
}

// 抽屉模式滚动锁（引用计数）：锁住 body 与 Dashboard 主滚动容器，关闭/卸载时恢复。
let drawerScrollLockCount = 0
let drawerPrevBodyOverflow: string | null = null
let drawerPrevMainOverflow: string | null = null
let drawerMainEl: HTMLElement | null = null

const acquireDrawerScrollLock = () => {
  if (typeof document === 'undefined') return
  if (drawerScrollLockCount === 0) {
    const main = document.querySelector('main') as HTMLElement | null
    drawerPrevBodyOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    drawerMainEl = main
    if (main) {
      drawerPrevMainOverflow = main.style.overflow
      main.style.overflow = 'hidden'
    }
  }
  drawerScrollLockCount += 1
}

const releaseDrawerScrollLock = () => {
  if (typeof document === 'undefined') return
  if (drawerScrollLockCount <= 0) return
  drawerScrollLockCount -= 1
  if (drawerScrollLockCount > 0) return
  if (drawerPrevBodyOverflow !== null) {
    document.body.style.overflow = drawerPrevBodyOverflow
    drawerPrevBodyOverflow = null
  }
  if (drawerMainEl && drawerPrevMainOverflow !== null) {
    drawerMainEl.style.overflow = drawerPrevMainOverflow
  }
  drawerMainEl = null
  drawerPrevMainOverflow = null
}

</script>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'

const props = withDefaults(defineProps<{
  title: string
  show?: boolean
  size?: string
  zIndex?: number | string
  /** 是否提供「最大化 / 还原」按钮，默认关闭，避免影响既有 32 处弹框。 */
  maximizable?: boolean
  /**
   * 手机端（<768px）改成底部抽屉：贴底、只留上圆角、底部补 iOS 安全区。
   * 默认关闭——不传的调用方（既有 32 处弹框）在手机上仍是居中模态，零回归。
   */
  mobileSheet?: boolean
  /**
   * 右侧滑出抽屉模式（贴右全高，宽度由 size 控制）。默认关闭，零影响既有弹窗。
   */
  drawer?: boolean
  /**
   * 普通模态框是否显式启用 Escape 关闭（仅在最顶层时生效）；drawer 模式默认支持 Esc 关闭。
   */
  closeOnEsc?: boolean
}>(), {
  show: true,
  zIndex: 60,
  maximizable: false,
  mobileSheet: false,
  drawer: false,
  closeOnEsc: false
})

const emit = defineEmits(['close', 'update:modelValue'])

/**
 * 抽屉模式下把弹窗抬到页面 Bottom Sheet 之上。
 *
 * 页面的移动端抽屉用的是 z-100（遮罩）/ z-110 / z-115（抽屉本体），而 Modal 默认只有 60：
 * 从左栏抽屉里点「发现」「新建知识库」、或在某个已选中的库上点「编辑元数据」时，
 * 弹窗会被抽屉的遮罩整个压住，用户只会觉得"我点了但没反应"。
 * 仍然低于 ConfirmModal（z-13000）与 Toast（z-100000），删除确认与提示照常压在上面。
 */
const resolvedZIndex = computed<number | string>(() => {
  if (!props.mobileSheet) return props.zIndex
  const base = Number(props.zIndex)
  return Number.isFinite(base) && base > 115 ? props.zIndex : 120
})

/**
 * 最大化状态由 Modal 自己持有：按钮、尺寸、关闭复位本就是一个整体，
 * 拆给使用方会导致别处想复用就得把按钮和逻辑再抄一遍。
 * 默认插槽通过 slot prop 把状态透出去，使用方按需调整内容高度。
 */
const isMaximized = ref(false)

const close = () => {
  emit('close')
  emit('update:modelValue', false)
}

const modalId = ++modalInstanceSeed

const numericZIndex = (): number => {
  const n = Number(resolvedZIndex.value)
  return Number.isFinite(n) ? n : 60
}

const handleEscapeKeydown = (e: KeyboardEvent) => {
  if (e.key !== 'Escape') return
  if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return
  if (!props.show || !(props.drawer || props.closeOnEsc)) return
  if (!isTopmostModal(modalId)) return
  e.preventDefault()
  close()
}

/** 关闭即复位：每次打开登记进模块级浮层栈；drawer 或 closeOnEsc 模式仅最顶层消费 Esc（onCleanup 覆盖卸载清理）。 */
watch(
  () => [props.show, props.drawer, props.closeOnEsc] as const,
  ([visible, isDrawer, allowEsc], _prev, onCleanup) => {
    if (!visible) isMaximized.value = false
    if (!visible) return
    const entry: OpenModalEntry = { id: modalId, getZIndex: numericZIndex }
    openModalStack.push(entry)
    const shouldListenEsc = isDrawer || allowEsc
    if (shouldListenEsc) {
      // 监听在 window 冒泡阶段，确保页面内部组件（如下拉菜单）在 document 上消费 Esc + preventDefault() 后不会误关底层抽屉
      window.addEventListener('keydown', handleEscapeKeydown)
    }
    if (isDrawer) acquireDrawerScrollLock()
    onCleanup(() => {
      const idx = openModalStack.findIndex((item) => item.id === modalId)
      if (idx !== -1) openModalStack.splice(idx, 1)
      if (shouldListenEsc) {
        window.removeEventListener('keydown', handleEscapeKeydown)
      }
      if (isDrawer) releaseDrawerScrollLock()
    })
  },
  { immediate: true },
)

const toggleMaximize = async () => {
  isMaximized.value = !isMaximized.value
  // 容器尺寸变了，但浏览器不会因此派发 resize。使用方多是文件预览类组件
  // （pdf.js / docx 之流），若它们只监听 window resize，画面就会停在旧尺寸。
  // 这里补一次事件，效果与用户手动拖窗口一致。实测若确认库自身用
  // ResizeObserver 重排，应删掉这段，免得白让页面上其他 resize 监听者重算。
  await nextTick()
  requestAnimationFrame(() => window.dispatchEvent(new Event('resize')))
}
</script>

<template>
  <teleport to="body">
    <transition v-if="drawer" name="drawer">
      <div
        v-if="show"
        class="fixed inset-0 flex justify-end items-stretch p-0"
        :style="{ zIndex: resolvedZIndex }"
      >
        <!-- Backdrop -->
        <div class="absolute inset-0 bg-slate-900/40 backdrop-blur-[1px]" @click="close"></div>

        <!-- Right Drawer Container -->
        <div
          role="dialog"
          aria-modal="true"
          :aria-label="title"
          class="relative flex h-full w-full flex-col overflow-hidden border-l border-gray-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900"
          :class="size || 'max-w-2xl'"
        >
          <!-- Header -->
          <div class="shrink-0 px-4 py-3.5 sm:px-5 sm:py-4 border-b border-gray-100 dark:border-slate-800 flex items-center justify-between bg-gray-50/80 dark:bg-slate-900">
            <h3 class="text-base sm:text-lg font-bold text-gray-900 dark:text-slate-100 truncate pr-2">{{ title }}</h3>
            <div class="flex items-center gap-2 sm:gap-2.5 shrink-0">
              <slot name="header-extra"></slot>
              <button
                type="button"
                @click="close"
                class="p-1.5 hover:bg-gray-200/80 active:bg-gray-300/80 dark:hover:bg-slate-800 rounded-lg text-gray-400 hover:text-gray-700 dark:hover:text-slate-200 transition-colors cursor-pointer"
                aria-label="关闭抽屉"
              >
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
          </div>

          <!-- Content -->
          <div class="custom-scrollbar overscroll-contain min-h-0 flex-1 overflow-y-auto p-4 sm:p-5">
            <slot :maximized="false"></slot>
          </div>

          <!-- Footer -->
          <div v-if="$slots.footer" class="shrink-0 border-t border-gray-100 dark:border-slate-800 bg-gray-50/90 dark:bg-slate-900 px-4 py-3 sm:px-5 sm:py-3.5">
            <slot name="footer"></slot>
          </div>
        </div>
      </div>
    </transition>
    <transition v-else name="modal">
      <div
        v-if="show"
        class="fixed inset-0 flex justify-center"
        :class="mobileSheet ? 'items-end p-0 md:items-center md:p-4' : 'items-center p-3 sm:p-4'"
        :style="{ zIndex: resolvedZIndex }"
      >
        <!-- Backdrop -->
        <div class="absolute inset-0 bg-black/50 backdrop-blur-sm" @click="close"></div>
        
        <!-- Modal Container -->
        <div 
          class="relative flex w-full flex-col overflow-hidden rounded-2xl bg-white shadow-2xl transition-all duration-300"
          :class="[
            isMaximized
              ? 'max-w-none h-[calc(100dvh-1.5rem)] sm:h-[calc(100vh-2rem)]'
              : (size || 'max-w-md'),
            mobileSheet
              ? 'rounded-b-none pb-[env(safe-area-inset-bottom)] max-md:max-w-none max-md:max-h-[92dvh] md:rounded-2xl md:pb-0 md:max-h-[calc(100vh-2rem)]'
              : 'max-h-[calc(100dvh-1.5rem)] sm:max-h-[calc(100vh-2rem)]',
          ]"
        >
          <!-- Header -->
          <div class="shrink-0 px-4 py-3.5 sm:px-6 sm:py-4 border-b border-gray-100 flex items-center justify-between bg-gray-50/70">
            <h3 class="text-base sm:text-lg font-bold text-gray-900 truncate pr-2">{{ title }}</h3>
            <div class="flex items-center gap-2 sm:gap-3 shrink-0">
              <slot name="header-extra"></slot>
              <!-- 小屏隐藏：Modal 在窄屏已经是 p-3 + w-full，可用区接近满屏，
                   最大化几乎没有视觉差异，留着按钮只会让人点了觉得没反应 -->
              <button
                v-if="maximizable"
                type="button"
                @click="toggleMaximize"
                class="hidden sm:inline-flex p-1.5 sm:p-2 hover:bg-gray-200/80 active:bg-gray-300/80 rounded-lg text-gray-400 hover:text-gray-700 transition-colors cursor-pointer"
                :title="isMaximized ? '还原窗口' : '最大化预览'"
                :aria-label="isMaximized ? '还原窗口' : '最大化预览'"
              >
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path
                    v-if="isMaximized"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    stroke-width="2"
                    d="M4 14h6v6m10-6h-6v6M4 10h6V4m10 6h-6V4"
                  />
                  <path
                    v-else
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    stroke-width="2"
                    d="M4 8V4h4m12 4V4h-4M4 16v4h4m12-4v4h-4"
                  />
                </svg>
              </button>
              <button
                type="button"
                @click="close"
                class="p-1.5 sm:p-2 hover:bg-gray-200/80 active:bg-gray-300/80 rounded-lg text-gray-400 hover:text-gray-700 transition-colors cursor-pointer"
                aria-label="关闭弹窗"
              >
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
          </div>
          
          <!-- Content -->
          <div class="custom-scrollbar min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
            <!-- maximized 透给使用方，让文件预览这类内容自行决定要不要吃满高度 -->
            <slot :maximized="isMaximized"></slot>
          </div>

          <!-- Footer -->
          <div v-if="$slots.footer" class="shrink-0 border-t border-gray-100 bg-gray-50/90 px-4 py-3 sm:px-6 sm:py-3.5">
            <slot name="footer"></slot>
          </div>
        </div>
      </div>
    </transition>
  </teleport>
</template>

<style scoped>
.modal-enter-active,
.modal-leave-active {
  transition: opacity 0.3s ease;
}

.modal-enter-from,
.modal-leave-to {
  opacity: 0;
}

.modal-enter-active > div:nth-child(2),
.modal-leave-active > div:nth-child(2) {
  transition: transform 0.3s cubic-bezier(0.34, 1.56, 0.64, 1), opacity 0.3s ease;
}

.modal-enter-from > div:nth-child(2),
.modal-leave-to > div:nth-child(2) {
  transform: scale(0.95) translateY(10px);
  opacity: 0;
}

.drawer-enter-active,
.drawer-leave-active {
  transition: opacity 0.25s ease;
}

.drawer-enter-from,
.drawer-leave-to {
  opacity: 0;
}

.drawer-enter-active > div:nth-child(2),
.drawer-leave-active > div:nth-child(2) {
  transition: transform 0.25s cubic-bezier(0.22, 1, 0.36, 1);
}

.drawer-enter-from > div:nth-child(2),
.drawer-leave-to > div:nth-child(2) {
  transform: translateX(100%);
}
</style>
