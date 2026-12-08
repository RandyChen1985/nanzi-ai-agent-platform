<script setup lang="ts">
/**
 * 事件中心 · 帮助
 * Tab1：我怎么配（白话三步）
 * Tab2：给对方看的对接说明（正文可读 + 复制/下载）
 */
import { computed, ref, watch } from 'vue'
import { copyToClipboard } from '../../utils/clipboard'
import {
  buildGenericIntegrationMarkdown,
  buildSourceIntegrationMarkdown,
  downloadIntegrationMarkdown,
  integrationGuideFilename,
  type EventIntegrationSourceContext,
} from '../../utils/eventIntegrationGuide'
import { buildIntegrationBashScript } from '../../utils/eventIntegrationScripts'
import { renderMarkdown } from '../../utils/markdown'
import { useToast } from '../../composables/useToast'
import '../../styles/messageMarkdownHost.css'

const props = defineProps<{
  open: boolean
  /** 当前来源详情上下文（工作台打开时可空 → 通用对接说明） */
  sourceId?: string | null
  sourceKey?: string | null
  sourceName?: string | null
  verifyHeader?: string | null
  verifyPrefix?: string | null
  /** 打开时直接落到「给对方看的对接说明」 */
  startOnDocs?: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (
    e: 'action',
    type: 'create' | 'create-template' | 'inbound' | 'open-source',
  ): void
}>()

type HelpTab = 'setup' | 'docs'

const { showToast } = useToast()
const activeTab = ref<HelpTab>('setup')
const docsMarkdown = ref('')

const hasSource = computed(() => Boolean(props.sourceId && props.sourceKey))

const sourceContext = computed<EventIntegrationSourceContext | null>(() => {
  if (!props.sourceKey) return null
  return {
    name: props.sourceName || props.sourceKey,
    source_key: props.sourceKey,
    verify_header: (props.verifyHeader || 'x-signature').trim() || 'x-signature',
    verify_prefix: props.verifyPrefix ?? null,
  }
})

const docsTitle = computed(() =>
  hasSource.value ? '本源对接说明' : '通用对接说明',
)

const docsFilename = computed(() =>
  integrationGuideFilename(hasSource.value ? props.sourceKey : null),
)

/** 抽屉内用网页 Markdown 阅读；复制/下载仍用原文。 */
const docsHtml = computed(() => renderMarkdown(docsMarkdown.value || ''))

watch(
  () => [props.open, props.sourceKey, props.sourceName, props.verifyHeader, props.verifyPrefix] as const,
  ([open]) => {
    if (!open) return
    if (hasSource.value && sourceContext.value) {
      docsMarkdown.value = buildSourceIntegrationMarkdown(sourceContext.value)
    } else {
      docsMarkdown.value = buildGenericIntegrationMarkdown()
    }
  },
  { immediate: true },
)

watch(
  () => props.open,
  (open) => {
    if (open) activeTab.value = props.startOnDocs ? 'docs' : 'setup'
  },
)

const setupSteps = computed(() => [
  {
    step: 1,
    title: '新建一个事件来源',
    desc: '手填名称与标识，或用「配置模板」改几处占位符就创建。创建后系统会给你入站地址和密钥。',
    action: 'create' as const,
    actionText: '新建来源',
    secondary: 'create-template' as const,
    secondaryText: '从配置模板开始',
  },
  {
    step: 2,
    title: '配映射、IP、试投，再发布',
    desc: hasSource.value
      ? `打开「${props.sourceName || props.sourceKey}」：粘贴对方样例报文 → 填对照表 → 试投通过 → 发布映射；并在「IP 策略」放行对方出口（或设 0.0.0.0）。未发布前生产流量不会按新映射跑。`
      : '进入某一来源详情：粘贴对方样例报文 → 填对照表 → 试投通过 → 发布映射；并在「IP 策略」放行对方出口（或设 0.0.0.0）。未发布前生产流量不会按新映射跑。',
    action: 'open-source' as const,
    actionText: hasSource.value ? '打开当前来源' : '先去选一个来源',
  },
  {
    step: 3,
    title: '把对接说明发给对方',
    desc: '切换到「给对方看的对接说明」，复制或下载 Markdown 发给外部开发者。平台不主动回调；对方用同一把密钥轮询结局，等到 runs[].state=done 再读 output（结构由智能体/技能的输出契约决定）。',
    action: null,
    actionText: '查看对接说明',
    goDocs: true,
  },
])

function onSetupAction(step: (typeof setupSteps.value)[number]) {
  if (step.goDocs) {
    activeTab.value = 'docs'
    return
  }
  if (!step.action) return
  if (step.action === 'open-source' && !hasSource.value) {
    emit('close')
    return
  }
  emit('action', step.action)
}

async function copyDocs() {
  if (!docsMarkdown.value) return
  const ok = await copyToClipboard(docsMarkdown.value)
  showToast(ok ? '已复制对接说明' : '复制失败', ok ? 'success' : 'error')
}

function downloadDocs() {
  if (!docsMarkdown.value) return
  downloadIntegrationMarkdown(docsFilename.value, docsMarkdown.value)
  showToast('已开始下载', 'success')
}

async function copyProbeScript() {
  if (!props.sourceKey) {
    showToast('请在来源详情打开帮助后再复制本源脚本', 'error')
    return
  }
  const origin = typeof window !== 'undefined' ? window.location.origin : 'https://example.com'
  const text = buildIntegrationBashScript({
    origin,
    sourceKey: props.sourceKey,
    verifyHeader: (props.verifyHeader || 'x-signature').trim() || 'x-signature',
    verifyPrefix: props.verifyPrefix ?? null,
  })
  const ok = await copyToClipboard(text)
  showToast(ok ? '已复制对接脚本' : '复制失败', ok ? 'success' : 'error')
}
</script>

<template>
  <Teleport to="body">
    <Transition name="event-ops-help">
      <div
        v-if="open"
        class="fixed inset-0 z-[110] flex justify-end"
        role="dialog"
        aria-modal="true"
        aria-labelledby="event-ops-help-title"
      >
        <button
          type="button"
          class="absolute inset-0 bg-black/30 backdrop-blur-[1px]"
          aria-label="关闭帮助"
          @click="emit('close')"
        />
        <aside
          class="relative flex h-full w-full max-w-2xl flex-col border-l border-gray-200 bg-white shadow-2xl dark:border-gray-700 dark:bg-gray-900"
        >
          <div class="flex items-start gap-3 border-b border-gray-100 px-5 py-4 dark:border-gray-800">
            <div class="min-w-0 flex-1">
              <h2
                id="event-ops-help-title"
                class="text-base font-bold text-gray-900 dark:text-gray-100"
              >
                帮助
              </h2>
              <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                把对方系统的回调接到这里，并查到智能体跑完的结果。
              </p>
            </div>
            <button
              type="button"
              class="shrink-0 text-xl leading-none text-gray-400 hover:text-gray-700 dark:hover:text-gray-200"
              aria-label="关闭"
              @click="emit('close')"
            >
              &times;
            </button>
          </div>

          <div class="border-b border-gray-100 px-5 pt-3 dark:border-gray-800">
            <div class="flex gap-1 rounded-lg bg-gray-100 p-1 dark:bg-gray-800">
              <button
                type="button"
                class="flex-1 rounded-md px-3 py-1.5 text-sm font-medium transition-colors"
                :class="
                  activeTab === 'setup'
                    ? 'bg-white text-gray-900 shadow-sm dark:bg-gray-900 dark:text-gray-100'
                    : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'
                "
                @click="activeTab = 'setup'"
              >
                我怎么配
              </button>
              <button
                type="button"
                class="flex-1 rounded-md px-3 py-1.5 text-sm font-medium transition-colors"
                :class="
                  activeTab === 'docs'
                    ? 'bg-white text-gray-900 shadow-sm dark:bg-gray-900 dark:text-gray-100'
                    : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'
                "
                @click="activeTab = 'docs'"
              >
                给对方看的对接说明
              </button>
            </div>
            <p class="mt-2 pb-3 text-[11px] text-gray-400">
              「配置 Markdown」用来在平台创建/改来源；「对接说明」只讲对方怎么推事件、怎么查结果。
            </p>
          </div>

          <div v-if="activeTab === 'setup'" class="flex-1 space-y-3 overflow-y-auto px-5 py-4">
            <article
              v-for="item in setupSteps"
              :key="item.step"
              class="rounded-xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-700 dark:bg-gray-900"
            >
              <div class="flex items-start gap-3">
                <span
                  class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-600 text-xs font-bold text-white"
                >
                  {{ item.step }}
                </span>
                <div class="min-w-0 flex-1">
                  <h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
                    {{ item.title }}
                  </h3>
                  <p class="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
                    {{ item.desc }}
                  </p>
                  <div class="mt-3 flex flex-wrap gap-2">
                    <button
                      type="button"
                      class="rounded-md bg-blue-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
                      @click="onSetupAction(item)"
                    >
                      {{ item.actionText }}
                    </button>
                    <button
                      v-if="item.secondary"
                      type="button"
                      class="rounded-md border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200"
                      @click="emit('action', item.secondary)"
                    >
                      {{ item.secondaryText }}
                    </button>
                  </div>
                </div>
              </div>
            </article>
          </div>

          <div v-else class="flex min-h-0 flex-1 flex-col">
            <div class="border-b border-gray-100 px-5 py-3 dark:border-gray-800">
              <h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">{{ docsTitle }}</h3>
              <p class="mt-0.5 text-[11px] text-gray-400">
                密钥只用占位符，不会写入明文。发给对方后请单独安全传递真实密钥。
              </p>
            </div>
            <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              <div
                class="message-host event-help-docs text-sm text-gray-800 dark:text-gray-200"
              >
                <div class="markdown-body max-w-none break-words" v-html="docsHtml" />
              </div>
            </div>
            <div class="flex flex-wrap gap-2 border-t border-gray-100 px-5 py-4 dark:border-gray-800">
              <button
                type="button"
                class="rounded-md bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700"
                @click="copyDocs"
              >
                复制对接说明
              </button>
              <button
                type="button"
                class="rounded-md border border-gray-300 bg-white px-3 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200"
                @click="downloadDocs"
              >
                下载 Markdown
              </button>
              <button
                v-if="hasSource"
                type="button"
                class="rounded-md border border-gray-300 bg-white px-3 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200"
                @click="copyProbeScript"
              >
                复制对接脚本
              </button>
            </div>
          </div>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.event-ops-help-enter-active,
.event-ops-help-leave-active {
  transition: opacity 0.18s ease;
}
.event-ops-help-enter-active aside,
.event-ops-help-leave-active aside {
  transition: transform 0.2s ease;
}
.event-ops-help-enter-from,
.event-ops-help-leave-to {
  opacity: 0;
}
.event-ops-help-enter-from aside,
.event-ops-help-leave-to aside {
  transform: translateX(100%);
}

/* 帮助抽屉里的对接说明：比聊天正文略紧一点，标题用正文色而非品牌蓝 */
.event-help-docs :deep(.markdown-body) {
  font-size: 13px;
  line-height: 1.65;
}
.event-help-docs :deep(.markdown-body h1),
.event-help-docs :deep(.markdown-body h2),
.event-help-docs :deep(.markdown-body h3) {
  color: inherit;
  margin-top: 1.15em;
}
.event-help-docs :deep(.markdown-body h1:first-child),
.event-help-docs :deep(.markdown-body h2:first-child),
.event-help-docs :deep(.markdown-body h3:first-child) {
  margin-top: 0;
}
.event-help-docs :deep(.markdown-body pre) {
  font-size: 11px;
}
.dark .event-help-docs :deep(.markdown-body) {
  color: #e5e7eb;
}
</style>
