<template>
  <section class="flex h-full min-h-0 flex-col gap-3 overflow-hidden">
    <section
      v-if="showInput"
      class="shrink-0 rounded-xl border border-gray-200/80 bg-white p-3.5 shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
    >
      <div v-if="!widget.hide_header" class="mb-2 flex items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <span class="flex h-6 w-6 items-center justify-center rounded-md bg-primary/10 text-primary" aria-hidden="true">
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 3c.6 3.6 2.4 5.4 6 6-3.6.6-5.4 2.4-6 6-.6-3.6-2.4-5.4-6-6 3.6-.6 5.4-2.4 6-6Z" />
            </svg>
          </span>
          <h2 class="text-[12.5px] font-semibold text-gray-900 dark:text-gray-100">
            {{ widget.title || "AI 快捷提问" }}
          </h2>
        </div>
        <button
          type="button"
          class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800"
          title="配置快捷指令"
          @click="$emit('configure', widget)"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="12" cy="12" r="1.5" />
            <circle cx="19" cy="12" r="1.5" />
            <circle cx="5" cy="12" r="1.5" />
          </svg>
        </button>
      </div>

      <form
        class="flex items-center gap-1.5 rounded-lg border border-gray-200 bg-gray-50/70 p-1 pl-2.5 focus-within:border-primary focus-within:bg-white focus-within:ring-2 focus-within:ring-primary/15 dark:border-gray-700 dark:bg-gray-800/70 dark:focus-within:bg-gray-900"
        @submit.prevent="submitQuestion"
      >
        <input
          v-model="question"
          type="text"
          class="min-w-0 flex-1 bg-transparent text-xs text-gray-900 placeholder-gray-400 outline-none dark:text-gray-100"
          placeholder="输入问题直接开聊，回车进入智能助手…"
        />
        <button
          type="submit"
          class="shrink-0 rounded-md bg-primary px-2.5 py-1 text-[11.5px] font-semibold text-white transition-colors hover:bg-primary-hover disabled:opacity-50"
          :disabled="!question.trim()"
        >
          发送
        </button>
      </form>

      <div v-if="prompts.length" class="mt-2.5 flex flex-wrap gap-1.5">
        <button
          v-for="(chip, idx) in prompts"
          :key="idx"
          type="button"
          class="max-w-full truncate rounded-full border border-gray-200 bg-white px-2.5 py-0.5 text-[11px] text-gray-600 transition-colors hover:border-primary/40 hover:bg-primary/5 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
          @click="triggerChip(chip)"
        >
          {{ chip }}
        </button>
      </div>
    </section>

    <div class="flex min-h-0 flex-1 flex-col overflow-hidden">
      <WorkbenchAgents
        class="min-h-0 flex-1 overflow-y-auto"
        :agents="agents"
        :hide-header="widget.hide_header"
        @open-agent="$emit('open-agent', $event)"
        @view-all="$emit('view-all')"
      />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from "vue"
import WorkbenchAgents from "@/components/workbench/WorkbenchAgents.vue"
import type { WorkbenchAgent, WorkbenchWidget } from "@/types/workbench"

const props = defineProps<{
  widget: WorkbenchWidget
  agents: WorkbenchAgent[]
}>()

const emit = defineEmits<{
  (e: "open-agent", agent: WorkbenchAgent): void
  (e: "view-all"): void
  (e: "ask", prompt: string, agentId?: string): void
  (e: "configure", widget: WorkbenchWidget): void
}>()

const question = ref("")
const showInput = computed(() => props.widget.config?.show_input !== false)
const prompts = computed(() => props.widget.config?.prompts || [])
const defaultAgentId = computed(() => props.widget.config?.default_agent_id || "")

function submitQuestion() {
  const text = question.value.trim()
  if (!text) return
  question.value = ""
  emit("ask", text, defaultAgentId.value || undefined)
}

function triggerChip(text: string) {
  emit("ask", text, defaultAgentId.value || undefined)
}
</script>
