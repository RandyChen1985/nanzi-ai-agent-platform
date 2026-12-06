<template>
  <!-- 全屏遮罩弹层必须 Teleport 到 body：留在组件树里会被父级 overflow/transform 裁切，
       z-index 也可能被上层上下文限制（契约 test_guide_overlay_contract 的要求）。 -->
  <Teleport to="body">
  <div v-if="show" class="fixed inset-0 z-[120] flex justify-end" role="dialog" aria-modal="true">
    <div class="absolute inset-0 bg-black/30" @click="close" />
    <aside class="relative flex h-full w-full max-w-[640px] flex-col bg-white shadow-2xl dark:bg-gray-900">
      <header class="flex items-start justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-gray-800">
        <div class="min-w-0">
          <h3 class="flex items-center gap-2 text-sm font-bold text-gray-900 dark:text-gray-100">
            <span class="truncate">工具完整输出 · {{ toolName || '工具' }}</span>
            <span
              class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold"
              :class="badgeClass"
            >{{ badgeText }}</span>
          </h3>
          <div class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 font-mono text-[10px] text-gray-400">
            <span v-if="toolCallId">call: {{ toolCallId }}</span>
            <span v-if="charCount">{{ charCount.toLocaleString() }} 字符</span>
            <span v-if="sourceLabel">{{ sourceLabel }}</span>
          </div>
        </div>
        <button
          type="button"
          class="shrink-0 rounded-md bg-gray-100 px-2 py-1 text-xs text-gray-500 hover:text-gray-700 dark:bg-gray-800 dark:text-gray-400"
          @click="close"
        >✕</button>
      </header>

      <div class="flex items-center gap-2 border-b border-gray-100 bg-gray-50/70 px-4 py-2 dark:border-gray-800 dark:bg-gray-800/40">
        <button
          type="button"
          class="rounded-md border border-gray-200 bg-white px-2.5 py-1 text-[11px] text-gray-600 hover:border-gray-300 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
          :disabled="loading || !body"
          @click="copyAll"
        >{{ copied ? '已复制' : '复制全部' }}</button>
        <button
          type="button"
          class="rounded-md border px-2.5 py-1 text-[11px] transition-colors disabled:cursor-not-allowed disabled:opacity-40"
          :class="pretty
            ? 'border-gray-900 bg-gray-900 text-white dark:border-gray-100 dark:bg-gray-100 dark:text-gray-900'
            : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300'"
          :disabled="!isJson"
          :title="isJson ? '按 JSON 缩进展示' : '该工具输出不是完整 JSON，无法格式化'"
          @click="pretty = !pretty"
        >格式化 JSON</button>
        <span class="ml-auto text-[10px] text-gray-400">{{ loading ? '加载中…' : noteText }}</span>
      </div>

      <div class="min-h-0 flex-1 overflow-auto px-4 py-3">
        <p
          v-if="notice"
          class="mb-3 rounded-lg border px-3 py-2 text-[11px] leading-relaxed"
          :class="auditTruncated
            ? 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-800 dark:bg-amber-900/20 dark:text-amber-300'
            : 'border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-800 dark:bg-sky-900/20 dark:text-sky-300'"
        >{{ notice }}</p>
        <pre class="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-gray-700 dark:text-gray-200">{{ body }}</pre>
      </div>
    </aside>
  </div>
  </Teleport>
</template>

<script setup lang="ts">
/**
 * 工具完整输出抽屉。
 *
 * 为什么单独一个组件：会话时间线里工具输出被展示层截断（`tool_log_display_max_chars`），
 * 卡片里看到的只是前 N 个字符。完整内容在审计轨迹（`step.tool_output`），有 64KB 上限，
 * 按需拉取比塞进 SSE 更合适——一次 4 万字符的日志不该跟着每个 token 帧下发。
 *
 * 只读展示：不提供编辑，也不回写时间线数据。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';

const props = withDefaults(
  defineProps<{
    show: boolean;
    toolName?: string;
    toolCallId?: string;
    /** 完整输出正文（父组件从审计轨迹取到后传入） */
    content?: string;
    /** 该轮工具输出的真实字符数（来自 SSE 事件的 details_full_chars） */
    fullChars?: number;
    loading?: boolean;
    /** 审计层是否已截断（超过 64KB 时后端只保留前 64KB） */
    auditTruncated?: boolean;
    sourceLabel?: string;
  }>(),
  {
    toolName: '',
    toolCallId: '',
    content: '',
    fullChars: 0,
    loading: false,
    auditTruncated: false,
    sourceLabel: '',
  },
);

const emit = defineEmits<{ close: [] }>();

const pretty = ref(false);
const copied = ref(false);
let copyTimer: ReturnType<typeof setTimeout> | null = null;

const charCount = computed(() => props.fullChars || props.content.length);

/**
 * 徽章必须跟着真实状态走：加载中或取不到内容时挂一个绿色「完整」，
 * 与正文的「没能取到完整输出」自相矛盾，用户会以为抽屉坏了。
 */
const badgeText = computed(() => {
  if (props.loading) return '加载中';
  if (!props.content) return '未取到';
  return props.auditTruncated ? '审计层已截断' : '完整';
});

const badgeClass = computed(() => {
  if (props.loading) {
    return 'bg-gray-50 text-gray-500 border border-gray-200 dark:bg-gray-800 dark:text-gray-400 dark:border-gray-700';
  }
  if (!props.content) {
    return 'bg-rose-50 text-rose-700 border border-rose-200 dark:bg-rose-900/30 dark:text-rose-300 dark:border-rose-800';
  }
  return props.auditTruncated
    ? 'bg-amber-50 text-amber-700 border border-amber-200 dark:bg-amber-900/30 dark:text-amber-300 dark:border-amber-800'
    : 'bg-emerald-50 text-emerald-700 border border-emerald-200 dark:bg-emerald-900/30 dark:text-emerald-300 dark:border-emerald-800';
});

const isJson = computed(() => {
  const text = props.content.trim();
  if (!text || (text[0] !== '{' && text[0] !== '[')) return false;
  try {
    JSON.parse(text);
    return true;
  } catch {
    return false;
  }
});

const body = computed(() => {
  if (pretty.value && isJson.value) {
    try {
      return JSON.stringify(JSON.parse(props.content), null, 2);
    } catch {
      return props.content;
    }
  }
  return props.content;
});

const notice = computed(() => {
  if (props.loading) return '';
  if (props.auditTruncated) {
    return '该结果超过审计层 64KB 上限，库里只保留了前 64KB，下面是已保留的部分。';
  }
  if (props.content) return '这是工具返回的完整内容（未经展示层截断），来自审计轨迹，只读。';
  return '没能取到完整输出：审计轨迹可能还在写入，或该轮记录已被清理。';
});

const noteText = computed(() => (props.sourceLabel || '来自审计轨迹 · 只读'));

/** ESC 关闭：抽屉是覆盖层，键盘用户不该只能靠点 ✕ */
const onKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape' && props.show) {
    event.preventDefault();
    emit('close');
  }
};

onMounted(() => window.addEventListener('keydown', onKeydown));
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown);
  if (copyTimer) clearTimeout(copyTimer);
});

/** 每次打开重置视图状态，避免上一次的「格式化/已复制」残留到新内容上 */
watch(
  () => props.show,
  (open) => {
    if (open) {
      pretty.value = false;
      copied.value = false;
    }
  },
);

const close = () => emit('close');

const copyAll = async () => {
  const text = body.value || '';
  if (!text) return;
  let ok = false;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text);
      ok = true;
    }
  } catch {
    ok = false;
  }
  // 非 HTTPS 内网部署下 navigator.clipboard 不可用，降级走隐藏 textarea 复制
  if (!ok) {
    try {
      const textarea = document.createElement('textarea');
      textarea.value = text;
      textarea.setAttribute('readonly', 'true');
      textarea.style.position = 'fixed';
      textarea.style.left = '-9999px';
      document.body.appendChild(textarea);
      textarea.select();
      ok = document.execCommand('copy');
      document.body.removeChild(textarea);
    } catch {
      ok = false;
    }
  }
  copied.value = ok;
  if (ok) {
    if (copyTimer) clearTimeout(copyTimer);
    copyTimer = setTimeout(() => { copied.value = false; }, 1200);
  }
};
</script>
