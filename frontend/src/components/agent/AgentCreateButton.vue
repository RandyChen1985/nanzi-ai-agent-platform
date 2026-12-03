<template>
  <!-- 「新建智能体」按钮组：主按钮 + 更多创建方式下拉。
       抽成组件是因为窄屏要把它从页头挪到搜索行末尾，与「搜索框 + 筛选」同行——
       同一套按钮写两份迟早改一处漏一处，所以只留这一份实现。 -->
  <div v-has-perm="'element:agent:create'" class="relative" @click.stop>
    <!-- 移动端 Sheet 模式：单个大按钮弹出全宽 Bottom Sheet，避免 22px 窄箭头误触 -->
    <template v-if="mobileSheet">
      <button
        type="button"
        class="inline-flex h-9 items-center gap-1 whitespace-nowrap rounded-lg bg-primary px-3 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-primary-dark cursor-pointer"
        :aria-expanded="menuOpen"
        @click="openMenu"
      >
        <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
        </svg>
        新建
      </button>

      <Teleport to="body">
        <div
          v-if="menuOpen"
          class="fixed inset-0 z-[100] flex items-end bg-slate-900/45 backdrop-blur-[1px] md:hidden"
          @click.self="closeMenu"
        >
          <div
            ref="sheetPanelRef"
            id="agent-create-sheet-panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="agent-create-sheet-title"
            tabindex="-1"
            class="w-full rounded-t-2xl bg-white px-4 pt-2.5 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-2xl outline-none"
            @click.stop
          >
            <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300"></div>
            <div class="mb-2 flex items-center justify-between border-b border-gray-100 pb-2.5">
              <h3 id="agent-create-sheet-title" class="text-sm font-bold text-gray-900">新建智能体</h3>
              <button type="button" class="rounded-md px-2 py-1 text-xs text-gray-500" @click="closeMenu">取消</button>
            </div>
            <div class="space-y-1.5">
              <button
                type="button"
                class="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors hover:bg-gray-50"
                @click="closeMenu(); emit('create')"
              >
                <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
                  <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
                  </svg>
                </span>
                <div class="min-w-0 flex-1">
                  <div class="text-sm font-semibold text-gray-900">空白新建</div>
                  <div class="text-[11px] text-gray-500">从零配置名称、模型、工具与初始版本</div>
                </div>
              </button>
              <button
                type="button"
                class="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors hover:bg-gray-50"
                @click="closeMenu(); emit('template')"
              >
                <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600">
                  <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 7h16M4 12h10M4 17h7" />
                  </svg>
                </span>
                <div class="min-w-0 flex-1">
                  <div class="text-sm font-semibold text-gray-900">从场景模板交付</div>
                  <div class="text-[11px] text-gray-500">一键复用官方精选智能体模板</div>
                </div>
              </button>
            </div>
          </div>
        </div>
      </Teleport>
    </template>

    <!-- 桌面端分裂按钮模式：原样保留 -->
    <template v-else>
      <div class="flex items-stretch overflow-hidden rounded-lg shadow-sm">
        <button
          type="button"
          class="flex items-center gap-1.5 whitespace-nowrap bg-primary px-3.5 py-2 text-sm font-medium text-white transition-colors hover:bg-primary-dark cursor-pointer"
          @click="emit('create')"
        >
          <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
          </svg>
          新建
        </button>
        <button
          type="button"
          class="border-l border-white/25 bg-primary px-2 text-white transition-colors hover:bg-primary-dark cursor-pointer"
          title="更多创建方式"
          :aria-expanded="menuOpen"
          @click="menuOpen = !menuOpen"
        >
          <svg class="h-4 w-4 transition-transform" :class="{ 'rotate-180': menuOpen }" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
          </svg>
        </button>
      </div>
      <div
        v-if="menuOpen"
        class="absolute right-0 top-full z-40 mt-1 w-52 overflow-hidden rounded-lg border border-gray-100 bg-white py-1 shadow-xl"
      >
        <button
          type="button"
          class="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-gray-700 hover:bg-gray-50"
          @click="closeMenu(); emit('create')"
        >
          <svg class="h-4 w-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
          </svg>
          空白新建
        </button>
        <button
          type="button"
          class="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-gray-700 hover:bg-gray-50"
          @click="closeMenu(); emit('template')"
        >
          <svg class="h-4 w-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 7h16M4 12h10M4 17h7" />
          </svg>
          从场景模板交付
        </button>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useBodyScrollLock } from '@/composables/useBodyScrollLock'

const props = withDefaults(defineProps<{ mobileSheet?: boolean }>(), {
  mobileSheet: false,
})

const emit = defineEmits<{
  (e: 'create'): void
  (e: 'template'): void
  (e: 'open'): void
}>()

/** 下拉展开态由组件自己持有：页头与窄屏搜索行各渲染一份，共享状态会互相牵连。 */
const menuOpen = ref(false)
const sheetPanelRef = ref<HTMLElement | null>(null)

useBodyScrollLock(() => menuOpen.value && props.mobileSheet)

watch(
  () => props.mobileSheet,
  () => {
    menuOpen.value = false
  },
)

watch(
  () => menuOpen.value && props.mobileSheet,
  (opened) => {
    if (opened) {
      void nextTick(() => sheetPanelRef.value?.focus())
    }
  },
)

const openMenu = () => {
  emit('open')
  menuOpen.value = true
}

const closeMenu = () => {
  menuOpen.value = false
}

const handleKeydown = (event: KeyboardEvent) => {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  if (menuOpen.value) {
    event.preventDefault()
    menuOpen.value = false
  }
}

onMounted(() => {
  document.addEventListener('keydown', handleKeydown)
})

onUnmounted(() => {
  document.removeEventListener('keydown', handleKeydown)
})
</script>
