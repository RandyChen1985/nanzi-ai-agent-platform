<script setup lang="ts">
/**
 * 公开会话分享页排版样式选择弹层（仅桌面端展示，移动端不挤压顶栏）。
 *
 * 与聊天日志共用同一套 10 套精美排版预设，并针对分享页提供
 * 「隐藏轮次序号 / 隐藏头像 / 隐藏快照页脚」三项净化开关，屏幕阅读与打印同步生效。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { CheckIcon, ChevronDownIcon, SparklesIcon, XMarkIcon } from '@heroicons/vue/24/outline'
import {
  SHARE_READING_STYLES,
  getShareReadingStyle,
  type ShareReadingPrefs,
  type ShareReadingSize,
  type ShareReadingStyleId,
} from '@/utils/shareReadingStyle'

const props = defineProps<{
  modelValue: ShareReadingPrefs
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: ShareReadingPrefs): void
  (e: 'open-change', open: boolean): void
}>()

const open = ref(false)
const rootRef = ref<HTMLElement | null>(null)

const currentStyle = computed(() => getShareReadingStyle(props.modelValue.styleId))
const hasCustomReadingPrefs = computed(
  () =>
    props.modelValue.styleId !== 'default' ||
    props.modelValue.size !== 'normal' ||
    props.modelValue.hideTurnNo ||
    props.modelValue.hideAvatars ||
    props.modelValue.hideFooter,
)

const sizeOptions: Array<{ value: ShareReadingSize; label: string }> = [
  { value: 'compact', label: '紧凑' },
  { value: 'normal', label: '标准' },
  { value: 'comfort', label: '舒适' },
]

watch(open, (val) => {
  emit('open-change', val)
})

const updatePrefs = (patch: Partial<ShareReadingPrefs>) => {
  emit('update:modelValue', { ...props.modelValue, ...patch })
}

const selectStyle = (styleId: ShareReadingStyleId) => {
  updatePrefs({ styleId })
}

const selectSize = (size: ShareReadingSize) => {
  updatePrefs({ size })
}

const toggleHideTurnNo = (event: Event) => {
  const checked = (event.target as HTMLInputElement).checked
  updatePrefs({ hideTurnNo: checked })
}

const toggleHideAvatars = (event: Event) => {
  const checked = (event.target as HTMLInputElement).checked
  updatePrefs({ hideAvatars: checked })
}

const toggleHideFooter = (event: Event) => {
  const checked = (event.target as HTMLInputElement).checked
  updatePrefs({ hideFooter: checked })
}

const isAllCleanEnabled = computed(
  () =>
    props.modelValue.hideTurnNo &&
    props.modelValue.hideAvatars &&
    props.modelValue.hideFooter,
)

const toggleAllClean = () => {
  const next = !isAllCleanEnabled.value
  updatePrefs({
    hideTurnNo: next,
    hideAvatars: next,
    hideFooter: next,
  })
}

const close = () => {
  open.value = false
}

const handleDocumentPointerDown = (event: PointerEvent) => {
  if (!open.value) return
  if (rootRef.value && !rootRef.value.contains(event.target as Node)) {
    open.value = false
  }
}

const handleKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopImmediatePropagation()
    open.value = false
  }
}

onMounted(() => {
  // 捕获阶段监听：与目录浮层等带 stop 的交互天然互斥
  document.addEventListener('pointerdown', handleDocumentPointerDown, true)
  window.addEventListener('keydown', handleKeydown, true)
  window.addEventListener('resize', close)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown, true)
  window.removeEventListener('keydown', handleKeydown, true)
  window.removeEventListener('resize', close)
})

defineExpose({ close })
</script>

<template>
  <div ref="rootRef" class="hidden md:block relative">
    <button
      type="button"
      class="h-[26px] px-2 inline-flex items-center gap-1.5 text-[11px] font-medium rounded-[7px] border transition-colors whitespace-nowrap"
      :class="open || hasCustomReadingPrefs
        ? 'border-primary/35 bg-primary/5 text-primary font-semibold'
        : 'border-gray-200 bg-white text-slate-600 hover:border-gray-300 hover:bg-slate-50'"
      title="切换分享页阅读与打印排版样式"
      aria-haspopup="dialog"
      :aria-expanded="open"
      @click.stop="open = !open"
    >
      <SparklesIcon class="w-3.5 h-3.5 shrink-0" />
      <span>排版</span>
      <span
        class="w-2 h-2 rounded-full border border-slate-900/15 shrink-0"
        :style="{ backgroundColor: currentStyle.swatch }"
      />
      <span class="text-[10.5px] font-normal opacity-80">{{ currentStyle.name }}</span>
      <ChevronDownIcon class="w-3 h-3 opacity-70 transition-transform" :class="open ? 'rotate-180' : ''" />
    </button>

    <div
      v-if="open"
      class="absolute top-[calc(100%+8px)] right-0 z-50 w-[486px] max-w-[calc(100vw-24px)] max-h-[calc(100vh-96px)] flex flex-col rounded-2xl border border-gray-200 bg-white p-3.5 shadow-xl text-left"
      role="dialog"
      aria-label="选择分享页排版样式"
      @click.stop
    >
      <div class="shrink-0 flex items-start justify-between gap-2 mb-2.5">
        <div>
          <p class="text-[13px] font-bold text-slate-900">选择分享页排版样式</p>
          <p class="text-[11px] text-slate-400 mt-0.5">即时切换阅读风格，打印或另存 PDF 时同步沿用此排版</p>
        </div>
        <button
          type="button"
          class="w-6 h-6 rounded-md inline-flex items-center justify-center text-slate-400 hover:bg-slate-100 hover:text-slate-700 transition-colors"
          title="关闭"
          @click="open = false"
        >
          <XMarkIcon class="w-4 h-4" />
        </button>
      </div>

      <div class="grid grid-cols-2 gap-2.5 overflow-y-auto max-h-[400px] p-0.5 pr-1 custom-scrollbar">
        <button
          v-for="item in SHARE_READING_STYLES"
          :key="item.id"
          type="button"
          class="group relative text-left rounded-xl border p-2 transition-all flex flex-col gap-1.5"
          :class="modelValue.styleId === item.id
            ? 'border-primary bg-primary/[0.03] ring-2 ring-primary/15'
            : 'border-gray-200 bg-white hover:border-slate-300 hover:shadow-xs'"
          @click="selectStyle(item.id)"
        >
          <span
            v-if="modelValue.styleId === item.id"
            class="absolute top-1.5 right-1.5 w-4 h-4 rounded-full bg-primary text-white flex items-center justify-center shadow-xs"
          >
            <CheckIcon class="w-2.5 h-2.5 stroke-[3]" />
          </span>

          <!-- 微缩视觉预览卡 -->
          <div
            class="relative h-[62px] rounded-lg border border-slate-900/10 px-2 py-1.5 flex flex-col gap-1 overflow-hidden"
            :style="{ backgroundColor: item.thumb.bg }"
          >
            <div
              v-if="item.thumb.topBar"
              class="absolute top-0 left-0 right-0 h-[3px]"
              :style="{ background: item.thumb.topBar }"
            />
            <div
              v-if="item.thumb.flatQ"
              class="h-2.5 w-[74%] pl-1 rounded-r-[3px] flex items-center"
              :style="{
                borderLeft: `2.5px solid ${item.thumb.accent}`,
                backgroundColor: item.thumb.q === item.thumb.accent ? 'transparent' : item.thumb.q,
              }"
            >
              <span
                class="h-[3.5px] w-[82%] rounded-full"
                :style="{
                  backgroundColor: item.thumb.qDark ? '#e2e8f0' : item.thumb.h,
                  opacity: item.thumb.qDark ? 0.9 : 0.7,
                }"
              />
            </div>
            <div
              v-else
              class="self-end h-2.5 w-[54%] rounded-[6px_6px_2px_6px]"
              :style="{ backgroundColor: item.thumb.q }"
            />

            <div
              class="flex-1 rounded-md px-1.5 py-1 flex flex-col gap-1"
              :style="{
                backgroundColor: item.thumb.a,
                border: `1px solid ${item.thumb.aBorder}`,
              }"
            >
              <span class="h-[3.5px] w-[48%] rounded-full opacity-85" :style="{ backgroundColor: item.thumb.h }" />
              <span class="h-[3.5px] w-[90%] rounded-full" :style="{ backgroundColor: item.thumb.line }" />
              <div class="grid grid-cols-3 gap-0.5 mt-0.5">
                <span class="h-[3.5px] rounded-[1px]" :style="{ backgroundColor: item.thumb.tbl }" />
                <span class="h-[3.5px] rounded-[1px]" :style="{ backgroundColor: item.thumb.tbl }" />
                <span class="h-[3.5px] rounded-[1px]" :style="{ backgroundColor: item.thumb.tbl }" />
              </div>
            </div>
          </div>

          <div class="flex items-center justify-between gap-1">
            <span class="inline-flex items-center gap-1.5 text-xs font-bold text-slate-800">
              <span
                class="w-2 h-2 rounded-full border border-slate-900/15 shrink-0"
                :style="{ backgroundColor: item.swatch }"
              />
              {{ item.name }}
            </span>
            <span class="text-[10px] font-semibold px-1.5 py-0 rounded-full bg-slate-100 text-slate-500">
              {{ item.tag }}
            </span>
          </div>
          <p class="text-[10.5px] text-slate-400 leading-snug line-clamp-2">
            {{ item.desc }}
          </p>
        </button>
      </div>

      <div class="shrink-0 mt-3 pt-2.5 border-t border-gray-100 flex flex-col gap-2">
        <div class="flex items-center justify-between gap-2">
          <div class="inline-flex items-center gap-1.5 text-[11px] font-semibold text-slate-500">
            <span>字号</span>
            <div class="inline-flex p-0.5 rounded-lg bg-slate-100 border border-gray-200/80">
              <button
                v-for="opt in sizeOptions"
                :key="opt.value"
                type="button"
                class="px-2 py-0.5 rounded-md text-[11px] font-semibold transition-all"
                :class="modelValue.size === opt.value
                  ? 'bg-white text-slate-900 shadow-2xs'
                  : 'text-slate-500 hover:text-slate-800'"
                @click="selectSize(opt.value)"
              >
                {{ opt.label }}
              </button>
            </div>
          </div>
          <span class="text-[10.5px] text-slate-400">阅读与打印同步生效</span>
        </div>

        <div class="rounded-xl border border-gray-200/70 bg-slate-50/70 px-2.5 py-2 flex flex-col gap-1.5">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-semibold text-slate-700">纯净阅读与打印净化</span>
            <button
              type="button"
              class="text-[10.5px] font-semibold text-primary hover:bg-primary/10 px-1.5 py-0.5 rounded transition-colors"
              @click="toggleAllClean"
            >
              {{ isAllCleanEnabled ? '全部还原' : '一键极致纯净' }}
            </button>
          </div>
          <div class="grid grid-cols-3 gap-1.5">
            <label
              class="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-[11px] cursor-pointer select-none transition-colors whitespace-nowrap"
              :class="modelValue.hideTurnNo
                ? 'border-primary/35 bg-primary/5 text-primary font-semibold'
                : 'border-gray-200 bg-white text-slate-600 hover:border-slate-300'"
              title="隐藏每轮左上角的数字编号与时间栏"
            >
              <input
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="modelValue.hideTurnNo"
                @change="toggleHideTurnNo"
              />
              <span>隐藏轮次序号</span>
            </label>
            <label
              class="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-[11px] cursor-pointer select-none transition-colors whitespace-nowrap"
              :class="modelValue.hideAvatars
                ? 'border-primary/35 bg-primary/5 text-primary font-semibold'
                : 'border-gray-200 bg-white text-slate-600 hover:border-slate-300'"
              title="隐藏提问与 AI 圆形头像，切换为纯文档流"
            >
              <input
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="modelValue.hideAvatars"
                @change="toggleHideAvatars"
              />
              <span>隐藏头像</span>
            </label>
            <label
              class="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-[11px] cursor-pointer select-none transition-colors whitespace-nowrap"
              :class="modelValue.hideFooter
                ? 'border-primary/35 bg-primary/5 text-primary font-semibold'
                : 'border-gray-200 bg-white text-slate-600 hover:border-slate-300'"
              title="隐藏底部只读快照说明条"
            >
              <input
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="modelValue.hideFooter"
                @change="toggleHideFooter"
              />
              <span>隐藏快照页脚</span>
            </label>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
