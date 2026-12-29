<template>
  <div class="flex flex-col group/msg relative">
    <!-- Editing Mode -->
    <div
      v-if="isEditing"
      class="flex flex-col items-end space-y-2 self-end"
      :class="hideChatAvatar ? 'max-w-[94%]' : 'max-w-[90%]'"
    >
      <textarea
        v-model="editContentModel"
        :disabled="isEditResending"
        class="w-full p-3 border border-primary/30 rounded-lg shadow-sm focus:ring-2 focus:ring-primary focus:border-primary text-sm min-h-[80px] bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100"
      ></textarea>
      <div class="flex space-x-2">
        <button
          @click="emit('cancel-edit')"
          :disabled="isEditResending"
          class="px-3 py-1 text-xs text-gray-500 bg-gray-100 hover:bg-gray-200 disabled:opacity-50 disabled:cursor-not-allowed dark:bg-gray-700 dark:text-gray-300 dark:hover:bg-gray-600 rounded"
        >
          取消
        </button>
        <button
          @click="emit('save-and-resend')"
          :disabled="isEditResending"
          class="px-3 py-1 text-xs text-white bg-primary hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed rounded"
          :style="{ backgroundColor: 'var(--primary-color, #1677ff)' }"
        >
          发送
        </button>
      </div>
    </div>
    <!-- Normal Mode -->
    <div v-else>
      <div class="flex justify-end items-start" :class="{ 'space-x-2': !hideChatAvatar }">
        <div
          class="text-white px-4 py-2.5 rounded-2xl rounded-tr-sm shadow-sm text-sm leading-relaxed transition-colors duration-300 relative"
          :class="hideChatAvatar ? 'max-w-[94%]' : 'max-w-[85%]'"
          :style="{ backgroundColor: 'var(--primary-color, #1677ff)' }"
        >
          <template v-for="parts in [splitUserMessageContent(msg.content)]" :key="'user-parts'">
            <template v-if="parts.hasContext">
              <div v-if="parts.userPart" class="whitespace-pre-wrap">{{ parts.userPart }}</div>
              <div v-if="parts.userPart" class="my-2.5 border-t border-white/30" role="separator" />
              <details class="group/sys mt-2 text-[10px] text-white/70 select-none">
                <summary class="cursor-pointer hover:text-white flex items-center gap-1 font-semibold focus:outline-none list-none [&::-webkit-details-marker]:hidden">
                  <svg class="w-3 h-3 transform transition-transform duration-200 group-open/sys:rotate-90" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
                  </svg>
                  <span>附加系统元数据说明 (点击展开)</span>
                </summary>
                <div class="mt-1.5 p-2 rounded bg-black/15 text-white/85 font-mono text-[10px] leading-relaxed whitespace-pre-wrap break-all select-text selection:bg-white/20">
                  {{ parts.contextPart }}
                </div>
              </details>
            </template>
            <div v-else class="whitespace-pre-wrap">{{ msg.content }}</div>
          </template>

          <!-- Attached Files In Bubble -->
          <div v-if="msg.files && msg.files.length > 0" class="mt-2 space-y-2 border-t border-white/20 pt-2">
            <div
              v-for="(file, fIdx) in msg.files"
              :key="fIdx"
              class="flex items-center rounded-lg p-1.5 max-w-xs select-none"
              :class="
                file.type === 'skill' && resolveSkillScopeFromFile(file) === 'personal'
                  ? 'bg-emerald-500/25 border border-emerald-200/40'
                  : 'bg-white/10'
              "
            >
              <!-- Image Thumb -->
              <AttachmentImageThumb
                v-if="isImageAttachment(file)"
                :file="file"
                clickable
                class="mr-2 border-white/10"
                @click="(url) => emit('preview-image', url, file.filename)"
              />
              <!-- Skill Icon -->
              <div v-else-if="file.type === 'skill'" class="w-8 h-8 rounded bg-white/20 flex items-center justify-center text-white text-sm flex-shrink-0 mr-2 font-mono"><Cog6ToothIcon class="h-4 w-4" aria-hidden="true" /></div>
              <!-- Metadata Dataset Icon -->
              <div v-else-if="file.type === 'metadata_dataset'" class="w-8 h-8 rounded bg-white/20 flex items-center justify-center text-white text-sm flex-shrink-0 mr-2"><ChartBarIcon class="h-4 w-4" aria-hidden="true" /></div>
              <!-- Knowledge Base Icon -->
              <div v-else-if="file.type === 'knowledge_base'" class="w-8 h-8 rounded bg-white/20 flex items-center justify-center text-white text-sm flex-shrink-0 mr-2"><BookOpenIcon class="h-4 w-4" aria-hidden="true" /></div>
              <!-- Memory Icon -->
              <div v-else-if="file.type === 'memory'" class="w-8 h-8 rounded bg-white/20 flex items-center justify-center text-white text-sm flex-shrink-0 mr-2"><CircleStackIcon class="h-4 w-4" aria-hidden="true" /></div>
              <!-- File Icon -->
              <div v-else class="w-8 h-8 rounded bg-white/20 flex items-center justify-center text-white text-sm flex-shrink-0 mr-2"><DocumentIcon class="h-4 w-4" aria-hidden="true" /></div>
              <div class="flex-1 min-w-0 flex flex-col">
                <div v-if="file.type === 'skill'" class="flex items-center gap-1 min-w-0">
                  <span class="text-xs font-bold text-white truncate">{{ file.filename }}</span>
                  <span
                    v-if="skillScopeShortTag(resolveSkillScopeFromFile(file))"
                    class="shrink-0 rounded px-1 py-px text-[8.5px] font-semibold leading-none text-white"
                    :class="resolveSkillScopeFromFile(file) === 'personal' ? 'bg-emerald-500/90' : 'bg-white/25'"
                  >{{ skillScopeShortTag(resolveSkillScopeFromFile(file)) }}</span>
                </div>
                <span v-else-if="file.type === 'knowledge_base' || file.type === 'metadata_dataset' || file.type === 'memory'" class="text-xs font-bold text-white truncate">{{ file.filename }}</span>
                <template v-else>
                  <span v-if="canPreviewFile(file)" @click="emit('preview-file', file)" class="text-xs font-bold text-white hover:underline cursor-pointer truncate">{{ file.filename }}</span>
                  <a v-else :href="resolveFileUrl(file.url)" target="_blank" class="text-xs font-bold text-white hover:underline truncate">{{ file.filename }}</a>
                </template>
                <span class="text-[9px] text-white/75 font-mono">
                  {{
                    file.type === "skill"
                      ? skillScopeDisplayLabel(resolveSkillScopeFromFile(file))
                      : file.type === "knowledge_base"
                        ? "知识库"
                        : file.type === "metadata_dataset"
                          ? "数据集"
                          : file.type === "memory"
                            ? "记忆记录"
                            : formatBytes(file.size)
                  }}
                </span>
              </div>
            </div>
          </div>
        </div>
        <!-- User Avatar -->
        <div
          v-if="!hideChatAvatar"
          class="w-8 h-8 rounded-full flex items-center justify-center flex-shrink-0 text-white shadow-sm overflow-hidden border border-white dark:border-gray-800"
          :style="{
            background: userAvatar
              ? `url(${userAvatar}) center/cover no-repeat`
              : 'linear-gradient(135deg, #60a5fa, #3b82f6)',
          }"
        >
          <svg
            v-if="!userAvatar"
            class="w-5 h-5 opacity-90"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              stroke-width="2"
              d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z"
            />
          </svg>
        </div>
      </div>
      <!-- User Message Actions Row -->
      <div
        class="flex justify-end items-center space-x-2 mt-1"
        :class="hideChatAvatar ? 'pr-0' : 'pr-10'"
      >
        <!-- Actions -->
        <div class="flex flex-nowrap items-center space-x-2">
          <button
            @click="emit('start-edit', msg)"
            class="flex shrink-0 items-center space-x-1 text-[10px] text-gray-400 hover:text-primary transition-colors rounded hover:bg-gray-100 dark:hover:bg-gray-800"
            :class="windowWidth < 640 ? 'p-2.5' : 'px-1.5 py-0.5'"
            title="编辑"
            :disabled="isProcessing || isEditResending"
          >
            <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
            </svg>
            <span class="hidden sm:inline">编辑</span>
          </button>
          <button
            @click="emit('copy', splitUserMessageContent(msg.content).userPart || visibleStreamBody(msg))"
            class="flex shrink-0 items-center space-x-1 text-[10px] text-gray-400 hover:text-primary transition-colors rounded hover:bg-gray-100 dark:hover:bg-gray-800"
            :class="windowWidth < 640 ? 'p-2.5' : 'px-1.5 py-0.5'"
            title="复制"
          >
            <svg
              class="w-3 h-3"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"
              />
            </svg>
            <span class="hidden sm:inline">复制</span>
          </button>
          <!-- Time -->
          <span v-if="msg.timestamp" class="text-[10px] text-gray-400 dark:text-gray-500 select-none ml-1 whitespace-nowrap shrink-0">{{ formatBubbleTime(msg.timestamp) }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import {
  BookOpenIcon,
  ChartBarIcon,
  CircleStackIcon,
  Cog6ToothIcon,
  DocumentIcon,
} from "@heroicons/vue/24/outline";
import AttachmentImageThumb from "@/components/embed/AttachmentImageThumb.vue";
import { splitUserMessageContent } from "@/composables/chat/useChatAttachments";
import type { ChatFile, Message } from "@/types/embedChat";
import { isImageAttachment } from "@/utils/attachmentImages";
import { formatBubbleTime, visibleStreamBody } from "@/utils/embed/messageHelpers";
import {
  resolveSkillScopeFromFile,
  skillScopeDisplayLabel,
  skillScopeShortTag,
} from "@/utils/skillFlowBadges";

const props = defineProps<{
  msg: Message;
  isEditing: boolean;
  editContent: string;
  isEditResending: boolean;
  hideChatAvatar: boolean;
  userAvatar: string;
  windowWidth: number;
  isProcessing: boolean;
  canPreviewFile: (file: ChatFile) => boolean;
  resolveFileUrl: (rawUrl: string) => string;
  formatBytes: (bytes: number) => string;
}>();

const emit = defineEmits<{
  (e: "update:editContent", value: string): void;
  (e: "cancel-edit"): void;
  (e: "save-and-resend"): void;
  (e: "start-edit", msg: Message): void;
  (e: "copy", content: string): void;
  (e: "preview-image", url: string, filename: string): void;
  (e: "preview-file", file: ChatFile): void;
}>();

// 原生 v-model 的 composition 守卫由 Vue 的 v-model 指令负责：拼音组词过程中
// 不把未上屏的中间态写回父级，避免提前解锁 / 干扰 IME。
const editContentModel = computed({
  get: () => props.editContent,
  set: (value: string) => emit("update:editContent", value),
});
</script>
