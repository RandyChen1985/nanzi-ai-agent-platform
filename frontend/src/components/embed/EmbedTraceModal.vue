<template>
  <Teleport to="body">
    <div
      v-if="show"
      class="fixed inset-0 z-[120] flex items-center justify-center bg-black/60 backdrop-blur-sm sm:p-4"
      :class="{ dark: isDark }"
      @click.self.stop="emit('close')"
    >
      <div
        class="bg-white dark:bg-gray-800 w-full flex flex-col overflow-hidden animate-fade-in-up border border-gray-200 dark:border-gray-700 shadow-2xl transition-all duration-300"
        :class="windowWidth < 640 ? 'h-full rounded-none' : 'max-w-3xl h-[80vh] rounded-xl'"
      >
        <!-- Header -->
        <div
          class="px-4 py-3 sm:px-6 sm:py-4 border-b border-gray-100 dark:border-gray-700 flex justify-between items-center bg-gray-50/50 dark:bg-gray-800/50 flex-shrink-0"
          :class="windowWidth < 640 ? 'justify-center relative' : 'justify-between'"
        >
          <div
            class="flex items-center gap-2 sm:gap-3 min-w-0"
            :class="windowWidth < 640 ? 'flex-col gap-0.5' : ''"
          >
            <!-- Watermark Number -->
            <div
              v-if="activeHistoryIndex >= 0"
              class="flex items-center justify-center w-5 h-5 rounded-full border flex-shrink-0 text-[9px] font-bold select-none pointer-events-none -rotate-12 opacity-80"
              :style="{
                color: `hsl(${(activeHistoryIndex * 137.5) % 360}, 70%, 50%)`,
                borderColor: `hsl(${(activeHistoryIndex * 137.5) % 360}, 70%, 40%, 0.3)`,
              }"
            >
              {{ activeHistoryIndex + 1 }}
            </div>

            <h3 class="text-sm sm:text-lg font-bold text-gray-800 dark:text-gray-100 truncate">会话回溯详情</h3>
            <!-- 排查「两个窗口是不是同一个会话」时，界面上必须有个地方能看到会话 ID；
                 只露前 8 位（完整 UUID 会挤爆标题行），title 给全文，点击复制完整值。 -->
            <button
              v-if="traceLogData?.history?.conversation_id"
              type="button"
              class="text-[9px] sm:text-xs text-gray-400 font-mono bg-white dark:bg-gray-700 px-1.5 py-0.5 rounded border border-gray-100 dark:border-gray-600 flex-shrink-0 hover:text-primary hover:border-primary/40"
              :title="`点击复制完整会话 ID：${traceLogData.history.conversation_id}`"
              @click.stop="emit('copy', traceLogData.history.conversation_id, 'conversation_id')"
            >
              ID {{ String(traceLogData.history.conversation_id).slice(0, 8) }}
            </button>
            <span v-if="traceLogData?.history?.created_at" class="text-[9px] sm:text-xs text-gray-400 font-mono bg-white dark:bg-gray-700 px-1.5 py-0.5 rounded border border-gray-100 dark:border-gray-600 flex-shrink-0">
              {{ formatDate(traceLogData.history.created_at).split(' ')[0] }}
            </span>
          </div>
          <div
            class="flex items-center gap-1 sm:gap-2 flex-shrink-0"
            :class="windowWidth < 640 ? 'absolute right-3' : ''"
          >
            <button
              v-if="traceLogData"
              @click.stop="emit('continue-chat')"
              class="flex items-center space-x-1.5 px-3 py-1.5 bg-primary/10 text-primary hover:bg-primary hover:text-white rounded-lg transition-all text-xs font-bold border border-primary/20"
              title="加载此会话并继续聊天"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
              </svg>
              <span>继续聊天</span>
            </button>

            <div v-if="traceLogData" class="w-px h-4 bg-gray-300 dark:bg-gray-600 mx-1"></div>

            <button
              v-if="traceLogData?.trace_id"
              @click.stop="emit('delete', traceLogData?.trace_id)"
              class="p-1.5 text-gray-400 hover:text-red-600 hover:bg-red-50 dark:hover:bg-red-900/30 rounded-lg transition-colors"
              title="删除此记录"
              aria-label="删除此条执行日志"
            >
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" /></svg>
            </button>

            <div v-if="traceLogData?.trace_id" class="w-px h-4 bg-gray-300 dark:bg-gray-600 mx-1"></div>

            <button
              type="button"
              aria-label="关闭执行日志"
              @click.stop="emit('close')"
              class="rounded-full transition-colors flex items-center justify-center bg-gray-100 dark:bg-gray-700 text-gray-500"
              :class="windowWidth < 640 ? 'w-8 h-8' : 'p-2 hover:text-gray-800 dark:text-gray-400 dark:hover:text-white bg-transparent dark:bg-transparent'"
            >
              <svg class="w-5 h-5 sm:w-6 sm:h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" /></svg>
            </button>

            <!-- Back Button Helper for Mobile (Left side) -->
            <button
              v-if="windowWidth < 640"
              type="button"
              aria-label="返回"
              @click.stop="emit('close')"
              class="absolute left-[calc(-100vw+60px)] top-1/2 -translate-y-1/2 p-2"
            >
              <!-- Invisible hit area extension if needed, or just rely on top right close -->
            </button>
          </div>
        </div>
        <!-- Content -->
        <div class="flex-1 overflow-y-auto p-4 sm:p-6 bg-gray-50 dark:bg-gray-900 custom-scrollbar">
          <div v-if="loading" class="flex flex-col items-center justify-center h-full text-gray-400 py-20">
            <svg class="w-10 h-10 animate-spin mb-3 text-primary" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
            <p class="text-xs font-bold uppercase tracking-widest">正在安全同步执行链路</p>
          </div>
          <div v-else-if="traceLogData" class="space-y-4 sm:space-y-6 pb-10">
            <!-- Conversation Thread -->
            <div v-if="conversationTurns.length > 0" class="space-y-6">
              <div
                v-for="(turn, tIdx) in conversationTurns"
                :key="turn.id"
                class="bg-white dark:bg-gray-800 p-4 rounded-3xl border border-gray-200 dark:border-gray-700 shadow-sm relative overflow-hidden"
                :class="{ 'ring-2 ring-primary/20': turn.trace_id === traceLogData.trace_id }"
              >
                <!-- Turn Header -->
                <div class="flex justify-between items-center mb-4">
                  <span class="text-[10px] font-bold text-gray-400 uppercase tracking-widest flex items-center gap-1.5">
                    <span class="w-2 h-2 rounded-full bg-primary shadow-sm shadow-primary/20"></span>
                    对话回合 #{{ tIdx + 1 }}
                  </span>
                  <span class="text-[9px] text-gray-400 font-mono bg-gray-50 dark:bg-gray-700/50 px-2 py-0.5 rounded-full">{{ formatDate(turn.created_at) }}</span>
                </div>

                <!-- Q&A Content -->
                <div class="space-y-4">
                  <div>
                    <div class="text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-2 opacity-70">提问 · Query</div>
                    <div class="text-gray-800 dark:text-gray-200 text-sm font-bold leading-relaxed whitespace-pre-wrap bg-gray-50/50 dark:bg-gray-900/30 p-3 rounded-xl border border-gray-100 dark:border-gray-800">
                      {{ turn.query || 'N/A' }}
                    </div>
                  </div>
                  <div>
                    <div class="text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-2 opacity-70">回答 · Response</div>
                    <div class="text-gray-600 dark:text-gray-300 text-xs sm:text-sm leading-relaxed">
                      <MessageRenderer
                        :content="stripInternalContextBlocks(turn.summary || 'N/A')"
                        :theme="markdownTheme"
                        :conversation-id="conversationId"
                        :enable-browser-open="true"
                        @open-browser-url="emit('open-browser-url', $event)"
                      />
                    </div>
                  </div>
                </div>

                <!-- Embedded Thinking Chain (Steps) -->
                <div class="mt-6 pt-4 border-t border-gray-50 dark:border-gray-700/50">
                  <button
                    @click="emit('toggle-turn-steps', turn)"
                    class="flex items-center justify-between w-full p-2.5 rounded-xl hover:bg-gray-50 dark:hover:bg-gray-700/50 transition-all group/btn"
                  >
                    <div class="flex items-center space-x-2 text-[11px] font-bold text-gray-500 group-hover/btn:text-primary transition-colors uppercase tracking-widest">
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M13 10V3L4 14h7v7l9-11h-7z" /></svg>
                      <span>执行全链路 (Steps)</span>
                      <span v-if="turn.steps?.length" class="bg-gray-100 dark:bg-gray-700 px-1.5 py-0.5 rounded text-[9px] font-mono">{{ turn.steps.length }}</span>
                    </div>
                    <div class="flex items-center">
                      <div v-if="turn.loading" class="w-3.5 h-3.5 border-2 border-primary/30 border-t-primary rounded-full animate-spin mr-2"></div>
                      <svg
                        class="w-4 h-4 text-gray-400 transform transition-transform duration-300"
                        :class="{ 'rotate-180': turn.isExpanded }"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                      >
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M19 9l-7 7-7-7" />
                      </svg>
                    </div>
                  </button>

                  <!-- Steps List -->
                  <div v-show="turn.isExpanded" class="mt-4 space-y-4 pl-4 border-l-2 border-gray-100 dark:border-gray-700/50 animate-fade-in">
                    <div v-if="turn.steps && turn.steps.length > 0" class="space-y-4">
                      <div v-for="(step, sIdx) in turn.steps" :key="sIdx" class="relative group/step">
                        <!-- Step Dot -->
                        <div
                          class="absolute -left-[26px] top-1 w-5 h-5 rounded-full border border-gray-200 dark:border-gray-700 shadow-sm flex items-center justify-center text-[9px] font-bold text-white z-10"
                          :class="step.status === 'error' ? 'bg-amber-500' : 'bg-primary'"
                        >
                          {{ Number(sIdx) + 1 }}
                        </div>
                        <!-- Step Card -->
                        <div class="bg-white dark:bg-gray-800 rounded-xl border border-gray-200 dark:border-gray-700 p-3 shadow-sm">
                          <div class="flex justify-between items-center mb-2">
                            <div class="flex items-center gap-2">
                              <span
                                class="text-[9px] font-bold px-1.5 py-0.5 rounded uppercase tracking-tighter"
                                :class="step.event_type === 'thought' ? 'bg-primary/5 text-primary' : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300'"
                              >
                                {{ step.event_type }}
                              </span>
                              <span v-if="step.tool_name" class="text-[9px] font-bold text-primary bg-primary/5 px-1.5 py-0.5 rounded">
                                {{ step.tool_name }}
                              </span>
                            </div>
                            <span class="text-[8px] text-gray-400 font-mono">{{ step.execution_time_ms ? `${step.execution_time_ms.toFixed(0)}ms` : '' }}</span>
                          </div>
                          <div class="space-y-2">
                            <pre v-if="step.tool_input" class="bg-gray-50 dark:bg-gray-900 p-2 rounded-lg text-[9px] text-gray-500 overflow-x-auto font-mono border border-gray-100 dark:border-gray-800">{{ typeof step.tool_input === 'string' ? step.tool_input : JSON.stringify(step.tool_input, null, 2) }}</pre>
                            <div v-if="step.tool_output && step.tool_output.content" class="text-[11px] text-gray-600 dark:text-gray-300 leading-relaxed bg-primary/5 p-2 rounded-lg border border-primary/10">
                              {{ step.tool_output.content }}
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                    <div v-else-if="!turn.loading" class="py-4 text-center text-[10px] text-gray-400 italic">
                      暂无详细执行记录
                    </div>
                  </div>
                </div>

                <!-- Indicator for current trace -->
                <div v-if="turn.trace_id === traceLogData.trace_id" class="absolute top-0 right-0">
                  <div class="bg-primary text-white text-[8px] font-bold px-2.5 py-1 rounded-bl-xl uppercase tracking-tighter shadow-sm animate-pulse">
                    Current Turn
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div v-else class="text-center py-16 text-gray-400 bg-white dark:bg-gray-800 rounded-2xl border border-dashed border-gray-200 dark:border-gray-700">
            <div class="mb-2 opacity-20"><svg class="w-12 h-12 mx-auto" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2" /></svg></div>
            <p class="text-xs font-bold uppercase tracking-tighter">暂无详细执行日志回溯</p>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import MessageRenderer from "@/components/MessageRenderer.vue";
import { stripInternalContextBlocks } from "@/utils/streamContentSanitize";
import type { MarkdownTheme } from "@/types/markdownTheme";

defineProps<{
  show: boolean;
  windowWidth: number;
  loading: boolean;
  traceLogData: any;
  conversationTurns: any[];
  activeHistoryIndex: number;
  markdownTheme: MarkdownTheme;
  conversationId: string;
  isDark: boolean;
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "copy", text: string, id: string): void;
  (e: "continue-chat"): void;
  (e: "delete", traceId: string): void;
  (e: "toggle-turn-steps", turn: any): void;
  (e: "open-browser-url", url: string): void;
}>();

const formatDate = (dateStr: string) => {
  if (!dateStr) return "-";
  return new Date(dateStr).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
};
</script>
<style scoped src="@/styles/embedChatMarkdown.css"></style>
<style scoped>
/* 「Current Turn」徽标原先命中父组件 scoped 的 pulse-skeleton，抽离后需自带同一节奏。 */
@keyframes pulse-skeleton {
  0%,
  100% {
    opacity: 0.5;
  }
  50% {
    opacity: 1;
  }
}
.animate-pulse {
  animation: pulse-skeleton 2s cubic-bezier(0.4, 0, 0.6, 1) infinite;
}
</style>
