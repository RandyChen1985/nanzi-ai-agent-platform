<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { ArrowPathIcon, SparklesIcon, XMarkIcon } from "@heroicons/vue/24/outline";

/**
 * 输入框「优化表达」建议浮层（方案 A：透明上下文条 + 开关 + 原文锚定紫调流光骨架屏）。
 *
 * 只负责展示与收集用户决定：原稿、可编辑的建议、换了哪些点、还差什么，
 * 以及结合上下文开关 / 换一版 / 取消 / 替换输入框。请求与撤销由父组件 ChatInput 管。
 */
const props = withDefaults(
  defineProps<{
    phase: "loading" | "success" | "error";
    original: string;
    draft: string;
    changes: string[];
    questions: string[];
    variant: number;
    errorMessage: string;
    useContext?: boolean;
    hasContext?: boolean;
    contextTags?: string[];
  }>(),
  {
    useContext: true,
    hasContext: false,
    contextTags: () => [],
  },
);

const emit = defineEmits<{
  (e: "update:draft", value: string): void;
  (e: "apply"): void;
  (e: "close"): void;
  (e: "retry"): void;
  (e: "another"): void;
  (e: "toggle-context"): void;
}>();

const loadingStageIndex = ref(0);
let loadingStageTimers: Array<ReturnType<typeof setTimeout>> = [];

const clearLoadingStageTimers = () => {
  for (const timer of loadingStageTimers) {
    clearTimeout(timer);
  }
  loadingStageTimers = [];
};

const startLoadingStageCycle = () => {
  clearLoadingStageTimers();
  loadingStageIndex.value = 0;
  loadingStageTimers.push(
    setTimeout(() => {
      if (props.phase === "loading") loadingStageIndex.value = 1;
    }, 850),
  );
  loadingStageTimers.push(
    setTimeout(() => {
      if (props.phase === "loading") loadingStageIndex.value = 2;
    }, 1750),
  );
};

watch(
  [() => props.phase, () => props.useContext, () => props.variant],
  ([next]) => {
    if (next === "loading") {
      startLoadingStageCycle();
    } else {
      clearLoadingStageTimers();
      loadingStageIndex.value = 0;
    }
  },
  { immediate: true },
);

onUnmounted(() => {
  clearLoadingStageTimers();
});

const loadingStageText = computed(() => {
  const withContext = props.hasContext && props.useContext;
  if (loadingStageIndex.value === 0) {
    return withContext ? "正在读取当前对话与上下文…" : "正在梳理你的表达…";
  }
  if (loadingStageIndex.value === 1) {
    return "正在梳理更清晰的提问结构…";
  }
  return "正在生成修改说明与补充建议…";
});

const subtitle = computed(() => {
  if (props.phase === "loading") return loadingStageText.value;
  if (props.phase === "error") return "原文没有变化，可以再试一次";
  return "先看一版，确认后再替换输入框";
});

const originalCount = computed(() => Array.from(props.original).length);
const visibleContextTags = computed(() => (props.contextTags || []).slice(0, 3));
const hiddenContextTagCount = computed(() => Math.max(0, (props.contextTags || []).length - 3));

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
    class="absolute bottom-[calc(100%+0.5rem)] right-2 z-50 max-h-[70vh] w-[440px] max-w-[calc(100%-0.5rem)] overflow-y-auto rounded-2xl border bg-white text-left shadow-2xl transition-all duration-200 focus:outline-none dark:bg-gray-800"
    :class="
      phase === 'loading'
        ? 'border-violet-300 ring-2 ring-violet-500/15 dark:border-violet-500/50 dark:ring-violet-500/20'
        : 'border-gray-200 ring-1 ring-black/5 dark:border-gray-700'
    "
    @click.stop
  >
    <header class="flex items-start gap-2.5 px-3.5 pt-3">
      <span
        class="polish-sparkle-badge relative mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-violet-200 bg-violet-50 text-violet-600 dark:border-violet-500/40 dark:bg-violet-500/15 dark:text-violet-300"
        :class="{ 'is-loading': phase === 'loading' }"
        aria-hidden="true"
      >
        <SparklesIcon class="relative z-10 h-4 w-4" />
      </span>
      <div class="min-w-0 flex-1">
        <h2 class="text-sm font-semibold leading-5 text-gray-900 dark:text-gray-100">优化表达</h2>
        <p
          class="mt-0.5 flex items-center gap-1.5 text-[11.5px] leading-relaxed text-gray-500 dark:text-gray-400"
          aria-live="polite"
        >
          <span
            v-if="phase === 'loading'"
            class="polish-stage-dot inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-violet-500"
            aria-hidden="true"
          ></span>
          <span class="truncate">{{ subtitle }}</span>
        </p>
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

    <!-- 方案 A：透明上下文条 + 结合上下文开关（仅有可用上下文时展示） -->
    <div
      v-if="hasContext"
      data-testid="composer-input-polish-context-bar"
      class="mx-3.5 mt-2 flex items-center justify-between gap-2 rounded-lg border border-gray-200/80 bg-gray-50/90 px-2.5 py-1.5 text-[11px] dark:border-gray-700/70 dark:bg-gray-900/50"
    >
      <div class="flex min-w-0 flex-wrap items-center gap-1 text-gray-500 dark:text-gray-400">
        <template v-if="useContext">
          <span class="shrink-0">已参考</span>
          <span
            v-for="tag in visibleContextTags"
            :key="tag"
            :title="tag"
            class="max-w-[140px] truncate rounded bg-violet-50 px-1.5 py-0.5 font-medium text-violet-700 dark:bg-violet-500/15 dark:text-violet-300"
          >{{ tag }}</span>
          <span
            v-if="hiddenContextTagCount > 0"
            class="rounded bg-gray-100 px-1 py-0.5 text-[10px] text-gray-500 dark:bg-gray-800 dark:text-gray-400"
          >+{{ hiddenContextTagCount }}</span>
        </template>
        <span
          v-else
          class="truncate rounded bg-gray-100 px-1.5 py-0.5 text-gray-500 dark:bg-gray-800 dark:text-gray-400"
        >仅按当前输入框原文改写（未读上下文）</span>
      </div>
      <button
        type="button"
        role="switch"
        data-testid="composer-input-polish-context-toggle"
        :aria-checked="useContext ? 'true' : 'false'"
        class="inline-flex shrink-0 items-center gap-1.5 rounded-md px-0.5 py-0.5 text-[11px] font-medium text-gray-600 transition-colors hover:text-gray-900 focus:outline-none focus:ring-2 focus:ring-violet-400/40 dark:text-gray-300 dark:hover:text-gray-100"
        @click="emit('toggle-context')"
      >
        <span>结合上下文</span>
        <span
          class="relative inline-flex h-4 w-7 items-center rounded-full transition-colors"
          :class="useContext ? 'bg-violet-600' : 'bg-gray-300 dark:bg-gray-600'"
          aria-hidden="true"
        >
          <span
            class="inline-block h-3 w-3 transform rounded-full bg-white shadow-sm transition-transform"
            :class="useContext ? 'translate-x-3.5' : 'translate-x-0.5'"
          ></span>
        </span>
      </button>
    </div>

    <div class="px-3.5 pb-1 pt-2">
      <!-- 加载中（动效 A：原文锚定 + 紫调流光 Shimmer 骨架屏） -->
      <div
        v-if="phase === 'loading'"
        data-testid="composer-input-polish-skeleton"
        class="pb-1"
      >
        <div
          v-if="original"
          class="rounded-lg border border-gray-200/80 bg-gray-50 px-2.5 py-2 dark:border-gray-700/70 dark:bg-gray-900/40"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-medium text-gray-500 dark:text-gray-400">你写的</span>
            <span class="text-[10.5px] tabular-nums text-gray-400 dark:text-gray-500">{{ originalCount }} 字</span>
          </div>
          <p class="mt-0.5 max-h-20 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-relaxed text-gray-600 dark:text-gray-300">{{ original }}</p>
        </div>

        <div
          class="polish-draft-loading relative mt-2 overflow-hidden rounded-lg border border-violet-200 bg-violet-50/50 px-2.5 py-2.5 dark:border-violet-500/30 dark:bg-violet-500/10"
          aria-hidden="true"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-medium text-violet-700 dark:text-violet-300">正在生成建议…</span>
            <span class="text-[10.5px] text-violet-500/80 dark:text-violet-300/70">
              {{ hasContext && useContext ? "已结合上下文" : "纯字面改写" }}
            </span>
          </div>
          <div class="mt-2.5 space-y-2">
            <div class="polish-shimmer polish-shimmer-violet h-3 w-[95%] rounded"></div>
            <div class="polish-shimmer polish-shimmer-violet polish-shimmer-delay-1 h-3 w-[86%] rounded"></div>
            <div class="polish-shimmer polish-shimmer-violet polish-shimmer-delay-2 h-3 w-[62%] rounded"></div>
          </div>
        </div>

        <div class="mt-2.5 space-y-1.5 px-0.5" aria-hidden="true">
          <div class="polish-shimmer polish-shimmer-delay-2 h-2.5 w-[58%] rounded"></div>
          <div class="polish-shimmer polish-shimmer-delay-3 h-2.5 w-[42%] rounded"></div>
        </div>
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
      <div v-else-if="phase === 'loading'" class="text-[10.5px] text-gray-400 dark:text-gray-500">
        预计 1~3 秒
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

<style scoped>
.polish-sparkle-badge.is-loading::after {
  content: "";
  position: absolute;
  inset: -45%;
  background: conic-gradient(
    from 0deg,
    transparent 0%,
    rgba(139, 92, 246, 0.28) 26%,
    transparent 52%
  );
  animation: polishSpinHalo 2.1s linear infinite;
}

.polish-sparkle-badge.is-loading svg {
  animation: polishSparkleFloat 1.55s ease-in-out infinite;
}

.polish-stage-dot {
  animation: polishDotPulse 1.2s ease-in-out infinite;
}

.polish-draft-loading::before {
  content: "";
  position: absolute;
  top: 0;
  left: -45%;
  width: 45%;
  height: 2px;
  background: linear-gradient(90deg, transparent, rgba(139, 92, 246, 0.85), transparent);
  animation: polishTopSweep 1.4s ease-in-out infinite;
}

.polish-shimmer {
  position: relative;
  overflow: hidden;
  background: #eceef5;
}

.polish-shimmer-violet {
  background: rgba(139, 92, 246, 0.14);
}

.polish-shimmer::after {
  content: "";
  position: absolute;
  inset: 0;
  transform: translateX(-100%);
  background: linear-gradient(
    90deg,
    transparent 0%,
    rgba(255, 255, 255, 0.78) 46%,
    transparent 92%
  );
  animation: polishShimmerSweep 1.35s cubic-bezier(0.4, 0, 0.2, 1) infinite;
}

.polish-shimmer-violet::after {
  background: linear-gradient(
    90deg,
    transparent 0%,
    rgba(139, 92, 246, 0.3) 48%,
    transparent 92%
  );
}

.polish-shimmer-delay-1::after {
  animation-delay: 0.12s;
}

.polish-shimmer-delay-2::after {
  animation-delay: 0.24s;
}

.polish-shimmer-delay-3::after {
  animation-delay: 0.36s;
}

/* 深色模式：必须写 scoped 形态的 `.dark .polish-shimmer*`，禁止用 :global() 包裹 .dark，
   避免 Vue 编译后脱出作用域污染全局 `.dark` 容器（见 test_embed_theme_sync_contract.py）。 */
.dark .polish-shimmer {
  background: rgba(75, 85, 99, 0.45);
}

.dark .polish-shimmer::after {
  background: linear-gradient(
    90deg,
    transparent 0%,
    rgba(156, 163, 175, 0.28) 46%,
    transparent 92%
  );
}

.dark .polish-shimmer-violet {
  background: rgba(139, 92, 246, 0.18);
}

.dark .polish-shimmer-violet::after {
  background: linear-gradient(
    90deg,
    transparent 0%,
    rgba(167, 139, 250, 0.36) 48%,
    transparent 92%
  );
}

@keyframes polishShimmerSweep {
  0% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(100%);
  }
}

@keyframes polishTopSweep {
  0% {
    left: -45%;
  }
  100% {
    left: 105%;
  }
}

@keyframes polishSpinHalo {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}

@keyframes polishSparkleFloat {
  0%,
  100% {
    transform: scale(1) rotate(0deg);
  }
  50% {
    transform: scale(1.12) rotate(12deg);
  }
}

@keyframes polishDotPulse {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.85);
  }
  50% {
    opacity: 1;
    transform: scale(1.15);
  }
}

@media (prefers-reduced-motion: reduce) {
  .polish-sparkle-badge.is-loading::after,
  .polish-sparkle-badge.is-loading svg,
  .polish-stage-dot,
  .polish-draft-loading::before,
  .polish-shimmer::after {
    animation: none !important;
  }
}
</style>
