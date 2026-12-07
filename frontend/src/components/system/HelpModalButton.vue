<script setup lang="ts">
/**
 * 「?」按钮 + 点击弹出的说明弹层（站内信 / 邮件群发面板共用）。
 *
 * 为什么不用 hover tooltip：群发面板的头部卡片有 `overflow` 与固定高度，气泡是
 * 相对定位的绝对子元素，稍长一点就被卡片边缘裁掉 —— 实际表现是「点了 ? 只看到
 * 上半截，还得往上滚才知道写了什么」。
 *
 * 交互与「参数配置 → 配置参数说明」保持一致（同一个产品里，同一种「看说明」的
 * 动作不该有两种打开方式）：点击 ? → 居中模态 + 遮罩 → 点遮罩 / ✕ / Esc 关闭。
 */
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps<{
  /** 弹层标题，一般就是面板名 */
  title: string
  /** 说明正文；支持换行（渲染时保留） */
  text: string
}>()

const open = ref(false)

const onKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape' && open.value) open.value = false
}

// 只在有弹层打开时才需要监听键盘，但挂/卸一致更简单，成本也可以忽略
onMounted(() => document.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))
</script>

<template>
  <button
    type="button"
    class="shrink-0 rounded-full text-gray-400 transition-colors hover:text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
    :aria-label="`查看${props.title}说明`"
    aria-haspopup="dialog"
    :aria-expanded="open"
    @click.stop="open = true"
  >
    <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="inline-block h-4 w-4">
      <path
        stroke-linecap="round"
        stroke-linejoin="round"
        d="M9.879 7.519c1.171-1.025 3.071-1.025 4.242 0 1.172 1.025 1.172 2.687 0 3.712-.203.179-.43.326-.67.442-.745.361-1.45.999-1.45 1.827v.75M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-9 5.25h.008v.008H12v-.008Z"
      />
    </svg>
  </button>

  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-[200] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      :aria-label="`${props.title}说明`"
      @click.self="open = false"
    >
      <div class="flex w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-gray-100 bg-white shadow-2xl">
        <div class="flex shrink-0 items-center gap-2.5 border-b border-gray-100 bg-gray-50/50 px-5 py-3.5">
          <div class="rounded-xl bg-primary/10 p-2 text-primary">
            <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="h-5 w-5">
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                d="M9.879 7.519c1.171-1.025 3.071-1.025 4.242 0 1.172 1.025 1.172 2.687 0 3.712-.203.179-.43.326-.67.442-.745.361-1.45.999-1.45 1.827v.75M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-9 5.25h.008v.008H12v-.008Z"
              />
            </svg>
          </div>
          <h3 class="text-base font-bold text-gray-900">{{ props.title }}</h3>
          <button
            type="button"
            class="ml-auto rounded-lg p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
            aria-label="关闭"
            @click="open = false"
          >
            <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div class="max-h-[70vh] overflow-y-auto px-5 py-4">
          <span class="text-[10px] font-bold uppercase tracking-wider text-gray-400">功能描述</span>
          <p class="mt-2 whitespace-pre-wrap rounded-xl border border-gray-100 bg-gray-50 p-4 text-sm leading-relaxed text-gray-700">
            {{ props.text }}
          </p>
        </div>
      </div>
    </div>
  </Teleport>
</template>
