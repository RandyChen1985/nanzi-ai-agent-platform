<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { copyToClipboard } from '../../utils/clipboard'
import {
  buildGenericIntegrationMarkdown,
  buildSourceIntegrationMarkdown,
  downloadIntegrationMarkdown,
  integrationGuideFilename,
  type EventIntegrationSourceContext,
} from '../../utils/eventIntegrationGuide'
import { useToast } from '../../composables/useToast'

const props = defineProps<{
  open: boolean
  mode: 'generic' | 'source'
  source?: EventIntegrationSourceContext | null
}>()

const emit = defineEmits<{ (e: 'close'): void }>()

const { showToast } = useToast()
const markdown = ref('')

const title = computed(() =>
  props.mode === 'source' ? '本源对接文档' : '通用对接手册',
)

const filename = computed(() =>
  integrationGuideFilename(props.mode === 'source' ? props.source?.source_key : null),
)

watch(
  () => [props.open, props.mode, props.source] as const,
  ([open]) => {
    if (!open) {
      markdown.value = ''
      return
    }
    if (props.mode === 'source') {
      if (!props.source?.source_key) {
        markdown.value = ''
        return
      }
      markdown.value = buildSourceIntegrationMarkdown(props.source)
    } else {
      markdown.value = buildGenericIntegrationMarkdown()
    }
  },
  { immediate: true },
)

async function copyMd() {
  if (!markdown.value) return
  const ok = await copyToClipboard(markdown.value)
  showToast(ok ? '已复制 Markdown' : '复制失败', ok ? 'success' : 'error')
}

function downloadMd() {
  if (!markdown.value) return
  downloadIntegrationMarkdown(filename.value, markdown.value)
  showToast('已开始下载', 'success')
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-[120] flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
      @click.self="emit('close')"
    >
      <div
        class="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl dark:border-gray-700 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
      >
        <div class="flex items-start justify-between gap-3 border-b border-gray-100 px-5 py-4 dark:border-gray-800">
          <div>
            <h2 class="text-base font-bold text-gray-900 dark:text-gray-100">{{ title }}</h2>
            <p class="mt-0.5 text-xs text-gray-500">
              可复制或下载后发给外部开发者。密钥仅为占位符；平台不主动回调，对方需轮询结局。
            </p>
          </div>
          <button
            type="button"
            class="text-xl leading-none text-gray-400 hover:text-gray-700"
            aria-label="关闭"
            @click="emit('close')"
          >
            &times;
          </button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-3">
          <textarea
            :value="markdown"
            readonly
            rows="18"
            class="w-full rounded-lg border border-gray-200 bg-slate-50 px-3 py-2 font-mono text-xs text-gray-800 dark:border-gray-700 dark:bg-gray-950 dark:text-gray-200"
          />
        </div>
        <div class="flex flex-wrap justify-end gap-2 border-t border-gray-100 px-5 py-3 dark:border-gray-800">
          <button
            type="button"
            class="rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-700 hover:bg-gray-50"
            @click="emit('close')"
          >
            关闭
          </button>
          <button
            type="button"
            class="rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-50"
            :disabled="!markdown"
            @click="copyMd"
          >
            复制 Markdown
          </button>
          <button
            type="button"
            class="rounded-md bg-blue-600 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            :disabled="!markdown"
            @click="downloadMd"
          >
            下载 {{ filename }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
