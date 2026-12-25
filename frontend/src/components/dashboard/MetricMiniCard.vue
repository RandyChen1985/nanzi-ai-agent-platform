<template>
  <component
    :is="clickable ? 'button' : 'div'"
    :type="clickable ? 'button' : undefined"
    class="metric-mini group flex min-w-0 flex-col justify-between gap-2 rounded-[14px] border border-[#e5e9f0] bg-white px-3.5 py-3 text-left shadow-sm transition-all duration-150 dark:border-slate-800 dark:bg-slate-900"
    :class="
      clickable
        ? 'cursor-pointer hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/30 dark:hover:border-primary/50'
        : 'hover:shadow-md'
    "
    @click="clickable && emit('select')"
  >
    <div class="flex min-w-0 items-center justify-between gap-1.5">
      <div class="flex min-w-0 items-center gap-1.5 whitespace-nowrap text-[12px] font-semibold text-gray-500 dark:text-slate-400">
        <!-- 图标继承 currentColor：color 由 iconColor 控制 -->
        <span
          v-if="$slots.icon"
          class="flex h-[14px] w-[14px] shrink-0 items-center justify-center"
          :style="{ color: iconColor }"
          aria-hidden="true"
        >
          <slot name="icon"></slot>
        </span>
        <span class="truncate">{{ label }}</span>
      </div>
      <span
        v-if="clickable"
        class="shrink-0 text-xs text-gray-400 opacity-0 transition-all duration-150 group-hover:translate-x-0.5 group-hover:text-primary group-hover:opacity-100 dark:text-slate-500 dark:group-hover:text-primary-bright"
        aria-hidden="true"
      >
        →
      </span>
    </div>

    <div
      class="whitespace-nowrap text-[21px] font-bold leading-tight tracking-tight text-gray-900 tabular-nums dark:text-slate-100 sm:text-[23px]"
      :class="valueClass"
    >
      {{ value }}<span v-if="unit" class="ml-0.5 text-[12px] font-semibold tracking-normal text-gray-400 dark:text-slate-400">{{ unit }}</span>
    </div>

    <div class="flex min-w-0 flex-col gap-1">
      <div class="flex min-w-0 items-center justify-between gap-1.5 whitespace-nowrap text-[11px] text-gray-400 dark:text-slate-400">
        <span class="truncate" :title="foot">{{ foot }}</span>
        <span v-if="subFoot" class="shrink-0 font-medium tabular-nums" :class="subFootClass">{{ subFoot }}</span>
      </div>
      <slot name="extra"></slot>
    </div>
  </component>
</template>

<script setup lang="ts">
/**
 * 概览页次级指标卡：与主角卡同排，字号退一档，支持点击下钻与底部附加条（如 Token 输入/输出占比条）。
 * 所有标签、数值与脚注强制单行防折行，移动端 2×2 网格也能整齐对齐。
 */
withDefaults(
  defineProps<{
    label: string
    value: string | number
    unit?: string
    foot?: string
    /** 右侧辅助脚注（如在线人数、工具调用次数） */
    subFoot?: string
    subFootClass?: string
    /** 图标语义色（必填） */
    iconColor: string
    /** 少数卡片需要定制数值颜色或字号 */
    valueClass?: string
    /** 是否可点击下钻 */
    clickable?: boolean
  }>(),
  {
    valueClass: '',
    subFootClass: 'text-gray-400 dark:text-slate-400',
    clickable: false,
  },
)

const emit = defineEmits<{
  (e: 'select'): void
}>()
</script>
