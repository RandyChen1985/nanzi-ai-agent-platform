<script setup lang="ts">
import { computed, ref } from "vue";
import { ArrowPathIcon, SparklesIcon, XMarkIcon } from "@heroicons/vue/24/outline";

/**
 * 输入框「优化表达」建议浮层。
 *
 * 只负责展示与收集用户决定：原稿、可编辑的建议、换了哪些点、还差什么，
 * 以及换一版 / 取消 / 替换输入框。请求与撤销由父组件 ChatInput 管。
 */
const props = defineProps<{
  phase: "loading" | "success" | "error";
  original: string;
  draft: string;
  changes: string[];
  questions: string[];
  variant: number;
  errorMessage: string;
}>();

const emit = defineEmits<{
  (e: "update:draft", value: string): void;
  (e: "apply"): void;
  (e: "close"): void;
  (e: "retry"): void;
  (e: "another"): void;
}>();

const subtitle = computed(() => {
  if (props.phase === "loading") return "正在梳理你的表达…";
  if (props.phase === "error") return "原文没有变化，可以再试一次";
  return "先看一版，确认后再替换输入框";
});

const originalCount = computed(() => Array.from(props.original).length);

const rootRef = ref<HTMLElement | null>(null);
const draftRef = ref<HTMLTextAreaElement | null>(null);

const onDraftInput = (event: Event) => {
  emit("update:draft", (event.target as HTMLTextAreaElement).value);
};

/**
 * 焦点管理入口（由 ChatInput 在打开 / 建议就绪后调用）：
 * 打开时先把焦点收进对话框（键盘用户不会「一打字就把浮层关掉」），
 * 建议一就绪就把焦点放到可编辑的文本框上，能直接改。
 */
defineExpose({
  focusPanel: () => rootRef.value?.focus(),
  focusDraft: () => draftRef.value?.focus(),
});
</script>

<template>
  <section
    ref="rootRef"
    data-testid="composer-input-polish-panel"
    role="dialog"
    aria-modal="false"
    aria-label="优化表达"
    tabindex="-1"
    :aria-busy="phase === 'loading' ? 'true' : 'false'"
    class="absolute bottom-[calc(100%+0.5rem)] right-2 z-50 max-h-[70vh] w-[440px] max-w-[calc(100vw-2rem)] overflow-y-auto rounded-2xl border border-gray-200 bg-white text-left shadow-2xl ring-1 ring-black/5 focus:outline-none dark:border-gray-700 dark:bg-gray-800"
    @click.stop
  >
    <header class="flex items-start gap-2.5 px-3.5 pt-3">
      <span
        class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-violet-200 bg-violet-50 text-violet-600 dark:border-violet-500/40 dark:bg-violet-500/15 dark:text-violet-300"
        aria-hidden="true"
      >
        <SparklesIcon class="h-4 w-4" :class="{ 'animate-pulse': phase === 'loading' }" />
      </span>
      <div class="min-w-0 flex-1">
        <h2 class="text-sm font-semibold leading-5 text-gray-900 dark:text-gray-100">优化表达</h2>
        <p
          class="mt-0.5 text-[11.5px] leading-relaxed text-gray-500 dark:text-gray-400"
          aria-live="polite"
        >{{ subtitle }}</p>
      </div>
      <button
        type="button"
        class="-mr-1 -mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 focus:outline-none focus:ring-2 focus:ring-violet-400/40 dark:hover:bg-gray-700 dark:hover:text-gray-200"
        aria-label="关闭优化建议"
        title="关闭"
        @click="emit('close')"
      >
        <XMarkIcon class="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </header>

    <div class="px-3.5 pb-1">
      <!-- 加载中 -->
      <div v-if="phase === 'loading'" class="py-2" aria-hidden="true">
        <div class="h-14 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-700/60"></div>
        <div class="mt-3 h-16 animate-pulse rounded-lg bg-violet-50 dark:bg-violet-500/10"></div>
        <div class="mt-2.5 h-2.5 w-2/3 animate-pulse rounded bg-gray-100 dark:bg-gray-700/60"></div>
      </div>

      <!-- 失败 -->
      <div v-else-if="phase === 'error'" class="py-2 text-center">
        <span
          class="mx-auto mb-2 flex h-8 w-8 items-center justify-center rounded-full bg-amber-100 text-sm font-bold text-amber-700 dark:bg-amber-500/20 dark:text-amber-300"
          aria-hidden="true"
        >!</span>
        <h3 class="text-[13px] font-semibold text-gray-900 dark:text-gray-100">这次没整理好</h3>
        <p class="mx-auto mt-1 max-w-[280px] text-xs leading-relaxed text-gray-500 dark:text-gray-400">
          {{ errorMessage || "可能是网络抖动，或者模型这次没有给出可用的建议。" }}
        </p>
        <button
          type="button"
          data-testid="composer-input-polish-retry"
          class="mt-3 rounded-lg bg-violet-600 px-3.5 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-violet-700 focus:outline-none focus:ring-2 focus:ring-violet-400/50 disabled:opacity-50"
          @click="emit('retry')"
        >
          重试
        </button>
      </div>

      <!-- 成功 -->
      <template v-else>
        <div class="rounded-lg border border-gray-200/80 bg-gray-50 px-2.5 py-2 dark:border-gray-700/70 dark:bg-gray-900/40">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-medium text-gray-500 dark:text-gray-400">你写的</span>
            <span class="text-[10.5px] tabular-nums text-gray-400 dark:text-gray-500">{{ originalCount }} 字</span>
          </div>
          <p class="mt-0.5 max-h-20 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-relaxed text-gray-600 dark:text-gray-300">{{ original }}</p>
        </div>

        <div class="mt-2 rounded-lg border border-violet-200 bg-violet-50/50 px-2.5 py-2 focus-within:border-violet-400 focus-within:ring-2 focus-within:ring-violet-400/15 dark:border-violet-500/30 dark:bg-violet-500/10">
          <div class="flex items-center justify-between gap-2">
            <label class="text-[11px] font-medium text-violet-700 dark:text-violet-300" for="composer-input-polish-draft">建议</label>
            <span class="text-[10.5px] text-violet-500/80 dark:text-violet-300/70">可以直接改</span>
          </div>
          <textarea
            ref="draftRef"
            id="composer-input-polish-draft"
            data-testid="composer-input-polish-draft"
            :value="draft"
            rows="4"
            spellcheck="false"
            aria-label="优化后的输入内容"
            class="mt-1 block w-full resize-none border-0 bg-transparent p-0 text-[13px] leading-relaxed text-gray-900 outline-none placeholder-gray-400 focus:ring-0 dark:text-gray-100"
            @input="onDraftInput"
          ></textarea>
        </div>

        <ul v-if="changes.length" class="mt-1.5 space-y-0.5 px-0.5 text-[11.5px] leading-relaxed text-violet-700 dark:text-violet-300">
          <li v-for="(item, index) in changes" :key="`polish-change-${index}`" class="break-words">
            <span aria-hidden="true">＋ </span>{{ item }}
          </li>
        </ul>
        <ul v-if="questions.length" class="mt-1 space-y-0.5 px-0.5 text-[11.5px] leading-relaxed text-amber-700 dark:text-amber-300">
          <li v-for="(item, index) in questions" :key="`polish-question-${index}`" class="break-words">
            <span aria-hidden="true">！ </span>{{ item }}
          </li>
        </ul>
      </template>
    </div>

    <footer class="mt-2 flex items-center justify-between gap-2 border-t border-gray-100 px-3.5 pb-3 pt-2.5 dark:border-gray-700">
      <div v-if="phase === 'success'" class="flex min-w-0 items-center gap-1.5">
        <button
          type="button"
          data-testid="composer-input-polish-another"
          class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2 py-1 text-[11.5px] text-gray-600 transition-colors hover:border-gray-300 hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-violet-400/40 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700"
          @click="emit('another')"
        >
          <ArrowPathIcon class="h-3 w-3" aria-hidden="true" />
          换一版
        </button>
        <span class="text-[10.5px] tabular-nums text-gray-400 dark:text-gray-500">第 {{ variant + 1 }} 版</span>
      </div>
      <div v-else></div>
      <div class="flex shrink-0 items-center gap-1">
        <button
          type="button"
          data-testid="composer-input-polish-cancel"
          class="rounded-lg px-2 py-1.5 text-xs text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-700 focus:outline-none focus:ring-2 focus:ring-violet-400/40 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-gray-200"
          @click="emit('close')"
        >
          取消
        </button>
        <button
          v-if="phase === 'success'"
          type="button"
          data-testid="composer-input-polish-apply"
          class="rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-violet-700 focus:outline-none focus:ring-2 focus:ring-violet-400/50 disabled:opacity-50"
          :disabled="!draft.trim()"
          @click="emit('apply')"
        >
          替换输入框
        </button>
      </div>
    </footer>
    <p class="px-3.5 pb-2.5 text-[10.5px] leading-snug text-gray-400 dark:text-gray-500">
      只替换输入框里的文字 · 不会发送 · 附件与上下文设置都不动
    </p>
  </section>
</template>
