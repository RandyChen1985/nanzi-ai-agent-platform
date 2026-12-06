<template>
  <button
    v-if="visible"
    type="button"
    class="mt-1 rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 text-[10px] font-medium text-sky-700 hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-sky-800 dark:bg-sky-900/30 dark:text-sky-300"
    @click.stop="emit('view', { toolName, toolCallId, fullChars })"
  >查看完整输出</button>
</template>

<script setup lang="ts">
/**
 * 工具输出被展示层截断时的「查看完整输出」入口。
 *
 * 为什么单独一个组件：时间线里 details 有 5 处渲染分支（顶层卡、思考块下的卡片、
 * 子代理子步骤、顶层子步骤、深层嵌套），只在一处加按钮的话，带思考过程的轮次里
 * 工具卡归入 `text.children`，按钮根本不出现——而那正是多数推理模型的常态。
 *
 * 判定用「截断标记文本」兜底而不只看字段：`details_truncated` 是较新的事件字段，
 * 历史会话与已结束的流里没有它，但 details 末尾那句「… [日志预览已截断]」一直都在。
 */
import { computed } from 'vue';
import type { ProcessTimelineLogItem } from '@/utils/processTimeline';

const props = withDefaults(
  defineProps<{
    item: ProcessTimelineLogItem;
    /** 已经过 visibleTimelineText 清洗的正文（父组件传入，避免重复清洗与缓存失效） */
    detailsText?: string;
    /** 父组件是否支持处理该事件；不支持时不渲染，避免出现点了没反应的死按钮 */
    enabled?: boolean;
  }>(),
  { detailsText: '', enabled: false },
);

const emit = defineEmits<{
  (e: 'view', payload: { toolName: string; toolCallId: string; fullChars: number }): void;
}>();

const asLog = computed(() => props.item as unknown as Record<string, unknown>);

const isToolItem = computed(
  () => Boolean(asLog.value.tool_name) || asLog.value.category === 'tool',
);

const visible = computed(() => {
  if (!props.enabled || !isToolItem.value) return false;
  if (asLog.value.details_truncated === true) return true;
  return props.detailsText.includes('[日志预览已截断]');
});

/**
 * 老历史会话落库时不含 `tool_name`，仅剩 `工具完成: Bash (12ms)` / `调用工具: Read` 这类标题。
 * 从标题回退解析工具名，避免按钮点了却传空字符串导致审计轨迹 100% 匹配不到。
 */
function fallbackToolNameFromTitle(title: unknown): string {
  const text = String(title || '').trim();
  // 兼容子代理转发的 `[数据分析专家] 工具完成: run_sql` 前缀及旧版尾部 `(12ms)` 耗时
  const matched = text.match(
    /^(?:\[[^\]]*\]\s*)?(?:工具完成|调用工具)[:：]\s*(.+?)(?:\s*\([^)]*\))?$/,
  );
  return matched?.[1]?.trim() || '';
}

const toolName = computed(
  () => String(asLog.value.tool_name || '').trim() || fallbackToolNameFromTitle(props.item.title),
);
const toolCallId = computed(() => String(props.item.id ?? ''));
const fullChars = computed(() => Number(asLog.value.details_full_chars || 0));
</script>
