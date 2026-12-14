<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { MagnifyingGlassIcon, XMarkIcon } from '@heroicons/vue/24/outline'

/**
 * 全局参数命令面板（⌘K）：
 * - 同时匹配中文标题、参数键、短说明与分组名；
 * - 纳入被总开关 / 策略门控折叠的参数，标注「需先开启 XXX」；
 * - 支持键盘 ↑ / ↓ / Enter / Esc 全键盘导航。
 */
export interface CommandPaletteItem {
  key: string
  title: string
  description: string
  category: string
  categoryLabel: string
  /** 若当前被门控折叠，给出门控原因短语（如「需先开启 邮件服务」） */
  gatedHint?: string
  /** 解锁该参数所需的全部前置门控（支持多重门控，如水印开关 + 自定义样式） */
  gatedActions?: Array<{ key: string; title: string; value: string }>
  isModified?: boolean
  isNonDefault?: boolean
}

const props = defineProps<{
  open: boolean
  items: CommandPaletteItem[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'select', item: CommandPaletteItem): void
}>()

const query = ref('')
const activeIndex = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) {
    // 默认优先展示：已修改 → 非默认 → 常见核心项（前 12 条）
    return [...props.items]
      .sort((a, b) => Number(!!b.isModified) - Number(!!a.isModified) || Number(!!b.isNonDefault) - Number(!!a.isNonDefault))
      .slice(0, 12)
  }
  return props.items
    .filter((it) =>
      it.title.toLowerCase().includes(q)
      || it.key.toLowerCase().includes(q)
      || it.description.toLowerCase().includes(q)
      || it.categoryLabel.toLowerCase().includes(q),
    )
    .slice(0, 20)
})

watch(
  () => props.open,
  async (val) => {
    if (val) {
      query.value = ''
      activeIndex.value = 0
      await nextTick()
      inputRef.value?.focus()
    }
  },
)

watch(filtered, (list) => {
  if (activeIndex.value >= list.length) activeIndex.value = 0
})

const selectActive = () => {
  const target = filtered.value[activeIndex.value]
  if (target) emit('select', target)
}

const onInputKeydown = (e: KeyboardEvent) => {
  const len = filtered.value.length
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    if (len) activeIndex.value = (activeIndex.value + 1) % len
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    if (len) activeIndex.value = (activeIndex.value - 1 + len) % len
  } else if (e.key === 'Enter') {
    e.preventDefault()
    selectActive()
  } else if (e.key === 'Escape') {
    e.preventDefault()
    emit('close')
  }
}

const onWindowKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && props.open) {
    e.stopImmediatePropagation()
    emit('close')
  }
}

onMounted(() => window.addEventListener('keydown', onWindowKeydown))
onUnmounted(() => window.removeEventListener('keydown', onWindowKeydown))
</script>

<template>
  <teleport to="body">
    <transition
      enter-active-class="transition-opacity duration-150"
      enter-from-class="opacity-0"
      leave-active-class="transition-opacity duration-100"
      leave-to-class="opacity-0"
    >
      <div
        v-if="open"
        class="fixed inset-0 z-[135] flex items-start justify-center bg-slate-900/40 px-4 pt-[11vh] backdrop-blur-[2px]"
        @click.self="emit('close')"
      >
        <div
          class="w-full max-w-[640px] overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl"
          role="dialog"
          aria-label="全局参数搜索"
        >
          <div class="flex items-center gap-2.5 border-b border-gray-100 px-4 py-3">
            <MagnifyingGlassIcon class="h-4.5 w-4.5 shrink-0 text-gray-400" />
            <input
              ref="inputRef"
              v-model="query"
              type="text"
              placeholder="输入中文名、参数键、或说明（含未启用/被折叠参数）…"
              class="w-full border-0 bg-transparent p-0 text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none focus:ring-0"
              @keydown="onInputKeydown"
            />
            <button
              v-if="query"
              type="button"
              class="rounded p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
              title="清空"
              @click="query = ''"
            >
              <XMarkIcon class="h-4 w-4" />
            </button>
            <button
              type="button"
              class="shrink-0 rounded border border-gray-200 px-1.5 py-0.5 font-mono text-[10px] text-gray-400 hover:bg-gray-50 hover:text-gray-600"
              @click="emit('close')"
            >ESC</button>
          </div>

          <div class="max-h-[380px] overflow-y-auto p-1.5 custom-scrollbar">
            <template v-if="filtered.length">
              <button
                v-for="(item, idx) in filtered"
                :key="item.key"
                type="button"
                class="flex w-full items-center gap-3 rounded-xl px-3 py-2 text-left transition-colors"
                :class="idx === activeIndex ? 'bg-primary/10' : 'hover:bg-gray-50'"
                @mouseenter="activeIndex = idx"
                @click="emit('select', item)"
              >
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="text-[13px] font-semibold text-gray-900">{{ item.title }}</span>
                    <code class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[10.5px] text-gray-500">{{ item.key }}</code>
                    <span
                      v-if="item.isModified"
                      class="rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700"
                    >已修改</span>
                    <span
                      v-else-if="item.isNonDefault"
                      class="rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary"
                    >非默认</span>
                  </div>
                  <div class="mt-0.5 truncate text-[11.5px] text-gray-500">{{ item.description }}</div>
                </div>
                <div class="flex shrink-0 items-center gap-1.5">
                  <span
                    v-if="item.gatedHint"
                    class="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700"
                  >{{ item.gatedHint }}</span>
                  <span class="rounded bg-gray-100 px-1.5 py-0.5 text-[10.5px] font-medium text-gray-500">
                    {{ item.categoryLabel }}
                  </span>
                </div>
              </button>
            </template>
            <div v-else class="py-10 text-center text-xs text-gray-400">
              未找到匹配的参数，试试输入中文关键词或参数键
            </div>
          </div>

          <div class="flex items-center justify-between border-t border-gray-100 bg-gray-50/80 px-4 py-2 text-[11px] text-gray-400">
            <span>支持搜索被总开关 / 策略折叠的参数</span>
            <span class="hidden sm:inline">
              <kbd class="rounded border border-gray-200 bg-white px-1 font-mono text-[10px] text-gray-500">↑</kbd>
              <kbd class="rounded border border-gray-200 bg-white px-1 font-mono text-[10px] text-gray-500">↓</kbd>
              选择 ·
              <kbd class="rounded border border-gray-200 bg-white px-1 font-mono text-[10px] text-gray-500">Enter</kbd>
              直达
            </span>
          </div>
        </div>
      </div>
    </transition>
  </teleport>
</template>
