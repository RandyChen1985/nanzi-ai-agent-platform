<template>
  <div
    v-if="show"
    class="absolute inset-0 z-50 flex items-center justify-center bg-black/20 backdrop-blur-sm p-4"
    @click.self="emit('close')"
  >
    <div class="bg-white dark:bg-gray-800 rounded-xl shadow-2xl w-full max-w-lg overflow-hidden animate-fade-in-up border border-gray-200 dark:border-gray-700">
      <div class="px-4 py-3 border-b border-gray-100 dark:border-gray-700 flex items-center justify-between bg-gray-50 dark:bg-gray-800/50">
        <h3 class="text-sm font-bold text-gray-800 dark:text-gray-200">新建快捷指令</h3>
        <button type="button" aria-label="关闭新建快捷指令" @click="emit('close')" class="text-gray-400 hover:text-gray-600 dark:hover:text-gray-300">
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>
      <div class="p-4 space-y-4">
        <div>
          <label class="block text-[10px] font-bold text-gray-400 uppercase mb-1">显示名称</label>
          <input
            v-model="labelModel"
            type="text"
            placeholder="如：查机房"
            class="w-full text-sm bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 rounded-lg px-3 py-2 outline-none focus:ring-1 focus:ring-primary transition-all dark:text-gray-100 disabled:bg-gray-100"
          />
        </div>
        <div>
          <label class="block text-[10px] font-bold text-gray-400 uppercase mb-1">指令内容</label>
          <textarea
            v-model="commandModel"
            rows="2"
            placeholder="输入要发送给 AI 的文字..."
            class="w-full text-sm bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 rounded-lg px-3 py-2 outline-none focus:ring-1 focus:ring-primary transition-all dark:text-gray-100 resize-none disabled:bg-gray-100"
          ></textarea>
        </div>
        <button
          @click="emit('submit')"
          :disabled="!label || !command"
          class="w-full py-2.5 bg-primary text-white text-sm font-bold rounded-lg hover:opacity-90 disabled:opacity-50 transition-all shadow-md shadow-primary/20"
          :style="{ backgroundColor: 'var(--primary-color, #1677ff)' }"
        >
          添加指令
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";

const props = defineProps<{
  show: boolean;
  label: string;
  command: string;
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "update:label", value: string): void;
  (e: "update:command", value: string): void;
  (e: "submit"): void;
}>();

// 用原生 v-model 把父级值写回：Vue 的 v-model 指令带 composition 守卫，
// 中文拼音未上屏时不会把中间态 emit 给父级（否则会提前解锁提交按钮并干扰组词）。
const labelModel = computed({
  get: () => props.label,
  set: (value: string) => emit("update:label", value),
});
const commandModel = computed({
  get: () => props.command,
  set: (value: string) => emit("update:command", value),
});
</script>
