<script setup lang="ts">
/**
 * 群发向导的步骤条（站内信 / 邮件两个面板共用）。
 *
 * 为什么抽出来：两个通道的向导四步名字只有「内容」这一步的字段不同，步骤条本身
 * 完全一样。分开写两份的结果一定是某天一边加了「已完成 ✓」另一边没加、或者
 * 一边允许点回去改另一边不允许——这类不一致最终会变成「站内信能改收件人、
 * 邮件不能」的诡异 bug 单。
 *
 * 只允许点「已经到达过的步骤」：直接点第 4 步会绕过前三步的校验（收件人没选、
 * 正文没填却能落到「确认发送」页），所以可达性由父组件用 reachable 控制，
 * 这里只负责渲染与派发。
 *
 * 两套排版：宽屏是完整的四步链；窄屏（<sm）压成「进度线段 + 第 2 / 4 步 · 内容」，
 * 因为四个中文标签在手机上必然折成两行，把表单挤下去的收益远小于它占的位置。
 */
const props = defineProps<{
  /** 四步的中文名，例如 ["收件人", "内容", "预览与试发", "确认发送"] */
  steps: string[]
  /** 当前处于第几步（从 1 开始） */
  current: number
  /** 曾经到达过的最大步数：超过它的步骤不可点 */
  reachable: number
}>()

const emit = defineEmits<{ (event: "select", step: number): void }>()

const canSelect = (index: number) => {
  const target = index + 1
  return target <= props.reachable && target !== props.current
}
</script>

<template>
  <!-- 窄屏：一行说完「到哪了」，剩下的高度留给表单 -->
  <div class="flex items-center gap-2 sm:hidden">
    <div class="flex flex-1 items-center gap-1" aria-hidden="true">
      <span
        v-for="(name, index) in steps"
        :key="`bar-${name}`"
        class="h-1 flex-1 rounded-full"
        :class="current > index ? 'bg-primary' : 'bg-gray-200'"
      ></span>
    </div>
    <span class="whitespace-nowrap text-[11px] font-bold text-gray-600">
      第 {{ current }} / {{ steps.length }} 步 · {{ steps[current - 1] }}
    </span>
  </div>

  <!-- 宽屏：完整四步链 -->
  <div class="hidden flex-wrap items-center gap-1.5 sm:flex">
    <template v-for="(name, index) in steps" :key="name">
      <button
        type="button"
        class="flex items-center gap-1.5 rounded-lg px-1 py-1 disabled:cursor-default"
        :disabled="!canSelect(index)"
        :aria-current="current === index + 1 ? 'step' : undefined"
        @click="emit('select', index + 1)"
      >
        <span
          class="grid h-5 w-5 shrink-0 place-items-center rounded-full border text-[10.5px] font-bold"
          :class="
            current === index + 1
              ? 'border-primary bg-primary text-white'
              : current > index + 1
                ? 'border-emerald-200 bg-emerald-50 text-emerald-600'
                : 'border-gray-200 bg-white text-gray-400'
          "
        >{{ current > index + 1 ? "✓" : index + 1 }}</span>
        <span
          class="whitespace-nowrap text-[11.5px] font-bold"
          :class="
            current === index + 1
              ? 'text-primary'
              : current > index + 1
                ? 'text-gray-600'
                : 'text-gray-400'
          "
        >{{ name }}</span>
      </button>
      <span
        v-if="index < steps.length - 1"
        class="h-px min-w-[10px] flex-1"
        :class="current > index + 1 ? 'bg-emerald-200' : 'bg-gray-200'"
      ></span>
    </template>
  </div>
</template>
