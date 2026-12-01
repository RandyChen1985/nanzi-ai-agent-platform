<template>
  <Teleport to="body">
    <transition name="ov-drawer-fade">
      <div
        v-if="open"
        class="fixed inset-0 z-[120] flex justify-end bg-slate-900/45 backdrop-blur-[1px]"
        role="dialog"
        aria-modal="true"
        :aria-label="title"
        @click.self="emit('close')"
      >
        <div
          class="flex h-full w-full max-w-[440px] flex-col border-l border-gray-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900"
        >
          <div class="flex items-center justify-between gap-3 border-b border-gray-100 px-5 py-4 dark:border-slate-800">
            <h3 class="truncate text-sm font-bold text-gray-900 dark:text-slate-100">{{ title }}</h3>
            <button
              type="button"
              class="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100"
              aria-label="关闭抽屉"
              @click="emit('close')"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
          <div class="flex-1 space-y-4 overflow-y-auto px-5 py-4">
            <slot></slot>
          </div>
        </div>
      </div>
    </transition>
  </Teleport>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, watch } from 'vue'

const props = defineProps<{
  open: boolean
  title: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const onKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && props.open) {
    emit('close')
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (typeof document !== 'undefined') {
      document.body.style.overflow = isOpen ? 'hidden' : ''
    }
  },
)

onMounted(() => document.addEventListener('keydown', onKeydown))
onUnmounted(() => {
  document.removeEventListener('keydown', onKeydown)
  if (typeof document !== 'undefined') {
    document.body.style.overflow = ''
  }
})
</script>

<style scoped>
.ov-drawer-fade-enter-active,
.ov-drawer-fade-leave-active {
  transition: opacity 0.18s ease;
}
.ov-drawer-fade-enter-from,
.ov-drawer-fade-leave-to {
  opacity: 0;
}
</style>
