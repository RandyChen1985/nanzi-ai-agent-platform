<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import WorkspaceFilePicker from '@/components/embed/WorkspaceFilePicker.vue';

const props = withDefaults(
  defineProps<{
    visible: boolean;
    keyword: string;
    /** 浮层锚点：left 为输入框左侧偏移，bottom 为面板底边到视口底部的距离。 */
    position: { left: number; bottom: number };
    /** 已挂到输入框的文件/目录路径，用于置灰 */
    mountedFilePaths?: string[];
  }>(),
  { mountedFilePaths: () => [] },
);

const emit = defineEmits<{
  (
    e: 'select-file',
    payload: { type: 'local_file' | 'local_dir'; path: string; name: string; size: number; ext: string },
  ): void;
  (e: 'open-workspace'): void;
  (e: 'close'): void;
}>();

const pickerRef = ref<any>(null);
const panelRef = ref<HTMLElement | null>(null);
const windowWidth = ref(window.innerWidth);
const windowHeight = ref(window.innerHeight);
const PANEL_MAX_HEIGHT = 560;
/** 顶部至少留 64px：EmbedChat 标题栏 h-12(48px) + 16px 间距，否则面板顶部会钻到标题栏下面。 */
const PANEL_TOP_CLEARANCE = 64;

const updateViewport = () => {
  windowWidth.value = window.innerWidth;
  windowHeight.value = window.innerHeight;
};

/** 点面板外关闭：大面板遮挡内容时，不能只靠右上角 X 或 Esc 才能退出。 */
const handleOutsidePointerDown = (event: PointerEvent) => {
  if (!props.visible) return;
  const target = event.target as Node | null;
  if (target && panelRef.value?.contains(target)) return;
  emit('close');
};

/** 焦点落在面板非输入区域时，键盘仍应由当前选择器接管（原型为 document 级监听）。 */
const handleDocumentKeydown = (event: KeyboardEvent) => {
  if (!props.visible || event.defaultPrevented) return;
  const target = event.target instanceof Element ? event.target : null;
  // 按钮、tab、链接等交给原生键盘行为；否则在 tab 上按 Enter 会误选当前文件。
  const isInteractive = Boolean(
    target?.closest('button, a, input, textarea, select, [contenteditable="true"]'),
  );
  if (isInteractive && event.key !== "Escape") return;
  if (handleKeydown(event)) event.preventDefault();
};

/** 点标题/页脚等空白区域后把焦点交还搜索框，否则用户继续输入不会进入搜索。 */
const handlePanelClick = (event: MouseEvent) => {
  const target = event.target as HTMLElement | null;
  if (
    target?.closest(
      'button, a, input, textarea, select, [role="option"], [contenteditable="true"]',
    )
  ) {
    return;
  }
  pickerRef.value?.focusSearch?.();
};

onMounted(() => {
  window.addEventListener('resize', updateViewport);
  document.addEventListener('pointerdown', handleOutsidePointerDown, true);
  document.addEventListener('keydown', handleDocumentKeydown);
});
onUnmounted(() => {
  window.removeEventListener('resize', updateViewport);
  document.removeEventListener('pointerdown', handleOutsidePointerDown, true);
  document.removeEventListener('keydown', handleDocumentKeydown);
});

const panelStyle = computed(() => {
  const bottom = Math.max(12, props.position.bottom || 12);
  if (windowWidth.value < 640) {
    return {
      left: '8px',
      right: '8px',
      bottom: `${bottom}px`,
      height: `${Math.round(windowHeight.value * 0.64)}px`,
    };
  }
  const width = Math.min(760, Math.max(320, windowWidth.value - 32));
  // 实机反馈面板顶到页头；除最大高度收到 560px 外，还必须给顶部标题栏留出空间，
  // 否则当可用高度先于 560px 触顶时，单纯改上限不会让面板下移。
  const height = Math.min(
    PANEL_MAX_HEIGHT,
    Math.max(0, windowHeight.value - bottom - PANEL_TOP_CLEARANCE),
  );
  const left = Math.max(16, Math.min(props.position.left, windowWidth.value - width - 16));
  return {
    width: `${width}px`,
    height: `${height}px`,
    left: `${left}px`,
    bottom: `${bottom}px`,
  };
});

watch(
  () => props.visible,
  (visible) => {
    if (visible) nextTick(() => pickerRef.value?.focusSearch?.());
  },
);

const handleKeydown = (event: KeyboardEvent) => {
  if (event.isComposing || event.keyCode === 229) return false;
  return pickerRef.value?.handleKeydown?.(event) ?? false;
};

defineExpose({ handleKeydown });
</script>

<template>
  <div
    v-if="visible"
    ref="panelRef"
    class="fixed z-[100] bg-white dark:bg-gray-800 rounded-2xl shadow-2xl border border-gray-200 dark:border-gray-700 overflow-hidden flex flex-col animate-fade-in-up"
    :style="panelStyle"
    role="dialog"
    aria-label="选择文件或目录"
    @click="handlePanelClick"
  >
    <div class="px-4 pt-3.5 pb-2.5 border-b border-gray-200 dark:border-gray-700 flex items-start justify-between gap-3 shrink-0 bg-white dark:bg-gray-800">
      <div class="flex items-center gap-2.5 min-w-0">
        <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-primary/10 text-primary dark:bg-primary/20">
          <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M3.5 7.8A2.3 2.3 0 0 1 5.8 5.5h3.4l1.8 2.1h7.2a2.3 2.3 0 0 1 2.3 2.3v6.3a2.3 2.3 0 0 1-2.3 2.3H5.8a2.3 2.3 0 0 1-2.3-2.3V7.8Z" />
          </svg>
        </span>
        <div class="min-w-0">
          <h2 class="text-sm font-bold leading-5 text-gray-900 dark:text-gray-100">选择文件或目录</h2>
          <p class="mt-0.5 text-[11px] leading-4 text-gray-500 dark:text-gray-400">选择文件或目录作为上下文；目录可按 Tab 进入浏览</p>
        </div>
      </div>
      <button
        type="button"
        class="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-700 dark:hover:text-gray-200"
        aria-label="关闭文件选择器"
        title="关闭"
        @click="emit('close')"
      >
        <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true">
          <path d="M6 6l12 12M18 6L6 18" />
        </svg>
      </button>
    </div>

    <WorkspaceFilePicker
      ref="pickerRef"
      :initial-keyword="keyword"
      :mounted-paths="mountedFilePaths"
      @select="(payload) => emit('select-file', payload)"
      @open-workspace="emit('open-workspace')"
      @close="emit('close')"
    />
  </div>
</template>
