<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <polyline points="14 2 14 8 20 8" />
          <line x1="16" y1="13" x2="8" y2="13" />
          <line x1="16" y1="17" x2="8" y2="17" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "看板说明" }}
      </h2>
      <button
        type="button"
        class="rounded-md border border-gray-200 px-2 py-0.5 text-[11px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:text-gray-300"
        @click="toggleEdit"
      >
        {{ isEditing ? "保存预览" : "编辑" }}
      </button>
    </div>

    <div class="relative flex min-h-0 flex-1 flex-col p-3.5">
      <button
        v-if="widget.hide_header && !isEditing"
        type="button"
        data-testid="markdown-hidden-header-edit-button"
        class="absolute right-2.5 top-2.5 z-10 rounded-md border border-gray-200/90 bg-white/90 px-2 py-0.5 text-[11px] font-medium text-gray-600 shadow-2xs backdrop-blur-xs transition-colors hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-900/90 dark:text-gray-300"
        @click="toggleEdit"
      >
        编辑
      </button>

      <template v-if="isEditing">
        <textarea
          v-model="draftContent"
          maxlength="8000"
          rows="7"
          class="w-full flex-1 resize-y rounded-lg border border-primary/50 bg-white p-2.5 font-mono text-xs leading-relaxed text-gray-800 outline-none focus:ring-2 focus:ring-primary/15 dark:bg-gray-900 dark:text-gray-100"
          placeholder="支持 ### 标题、- 列表、> 引用、**加粗** 与 `行内代码`…"
        />
        <div v-if="widget.hide_header" class="mt-2 flex justify-end">
          <button
            type="button"
            data-testid="markdown-hidden-header-save-button"
            class="rounded-md bg-primary px-2.5 py-1 text-[11px] font-medium text-white hover:bg-primary-hover"
            @click="toggleEdit"
          >
            保存预览
          </button>
        </div>
      </template>

      <template v-else>
        <!-- 宿主 409 回滚或保存被拒时保留草稿恢复提示 -->
        <div
          v-if="rollbackDraft !== null"
          class="mb-2 flex shrink-0 items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-800 dark:bg-amber-950/40 dark:text-amber-300"
          :class="widget.hide_header ? 'pr-12' : ''"
          role="alert"
        >
          <span class="min-w-0 flex-1 break-words">上次便签保存未生效，已暂存刚才编辑的草稿</span>
          <div class="flex shrink-0 items-center gap-2">
            <button
              type="button"
              class="font-semibold text-primary hover:underline"
              @click="restoreRollbackDraft"
            >
              恢复草稿
            </button>
            <button
              type="button"
              class="text-amber-700/80 hover:underline dark:text-amber-300/80"
              @click="dismissRollbackDraft"
            >
              忽略
            </button>
          </div>
        </div>

        <!-- 结构化纯 Vue 模板渲染，避免原始 HTML 注入 -->
        <div
          class="overflow-y-auto text-xs leading-relaxed text-gray-700 dark:text-gray-200"
          :class="widget.height_px ? 'min-h-0 flex-1' : 'max-h-64'"
        >
        <div class="space-y-1.5" :class="widget.hide_header ? 'pr-12' : ''">
          <template v-for="(block, idx) in parsedBlocks" :key="idx">
            <h3 v-if="block.kind === 'heading'" class="pt-1 text-[13px] font-bold text-gray-900 dark:text-gray-100">
              <template v-for="(seg, sIdx) in block.segments" :key="sIdx">
                <strong v-if="seg.bold" class="font-bold">{{ seg.text }}</strong>
                <code v-else-if="seg.code" class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[11px] dark:bg-gray-800">{{ seg.text }}</code>
                <template v-else>{{ seg.text }}</template>
              </template>
            </h3>

            <blockquote
              v-else-if="block.kind === 'quote'"
              class="border-l-2 border-primary/50 bg-primary/[0.03] py-1 pl-2.5 text-gray-600 dark:text-gray-300"
            >
              <template v-for="(seg, sIdx) in block.segments" :key="sIdx">
                <strong v-if="seg.bold" class="font-semibold text-gray-900 dark:text-gray-100">{{ seg.text }}</strong>
                <code v-else-if="seg.code" class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[11px] dark:bg-gray-800">{{ seg.text }}</code>
                <template v-else>{{ seg.text }}</template>
              </template>
            </blockquote>

            <div v-else-if="block.kind === 'bullet'" class="flex items-start gap-1.5 pl-1">
              <span class="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-primary/70" aria-hidden="true" />
              <span class="min-w-0 flex-1 break-words">
                <template v-for="(seg, sIdx) in block.segments" :key="sIdx">
                  <strong v-if="seg.bold" class="font-semibold text-gray-900 dark:text-gray-100">{{ seg.text }}</strong>
                  <code v-else-if="seg.code" class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[11px] dark:bg-gray-800">{{ seg.text }}</code>
                  <template v-else>{{ seg.text }}</template>
                </template>
              </span>
            </div>

            <p v-else class="break-words">
              <template v-for="(seg, sIdx) in block.segments" :key="sIdx">
                <strong v-if="seg.bold" class="font-semibold text-gray-900 dark:text-gray-100">{{ seg.text }}</strong>
                <code v-else-if="seg.code" class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[11px] dark:bg-gray-800">{{ seg.text }}</code>
                <template v-else>{{ seg.text }}</template>
              </template>
            </p>
          </template>

          <p v-if="!parsedBlocks.length" class="py-5 text-center text-gray-400">
            点击「编辑」写下看板公告、项目说明或常用 Prompt 模板
          </p>
        </div>
      </div>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue"
import type { WorkbenchWidget } from "@/types/workbench"

interface InlineSegment {
  text: string
  bold?: boolean
  code?: boolean
}

interface MarkdownBlock {
  kind: "heading" | "bullet" | "quote" | "paragraph"
  segments: InlineSegment[]
}

const ROLLBACK_GUARD_WINDOW_MS = 15_000

const props = defineProps<{
  widget: WorkbenchWidget
  layoutLoadFailed?: boolean
  editing?: boolean
}>()
const emit = defineEmits<{
  (e: "update-widget", next: WorkbenchWidget, autoPersist: boolean): void
}>()

const isEditing = ref(false)
const draftContent = ref(props.widget.config?.content || "")
const lastSubmittedContent = ref<string | null>(null)
const rollbackDraft = ref<string | null>(null)
let rollbackWindowTimer: ReturnType<typeof setTimeout> | null = null
let unmounted = false

function clearSubmittedTracking() {
  lastSubmittedContent.value = null
  if (rollbackWindowTimer !== null) {
    clearTimeout(rollbackWindowTimer)
    rollbackWindowTimer = null
  }
}

function armSubmittedTracking(submitted: string) {
  clearSubmittedTracking()
  lastSubmittedContent.value = submitted
  rollbackWindowTimer = setTimeout(() => {
    rollbackWindowTimer = null
    lastSubmittedContent.value = null
  }, ROLLBACK_GUARD_WINDOW_MS)
}

watch(
  () => props.editing,
  (isCanvasEditing) => {
    // 进入画布编辑态后的抽屉修改 / Ctrl+Z 撤销 / 恢复默认均属用户主动操作，清理历史提交追踪避免误报回滚。
    if (isCanvasEditing) clearSubmittedTracking()
  },
)

watch(
  () => props.widget.config?.content,
  (val, oldVal) => {
    const nextVal = val || ""
    const prevVal = oldVal || ""
    if (!isEditing.value) {
      // 仅在刚提交后的保护窗口内，且非画布编辑态（或刚触发 layoutLoadFailed）下由已提交值被回退时，才判定为回滚。
      if (
        lastSubmittedContent.value !== null &&
        prevVal === lastSubmittedContent.value &&
        nextVal !== lastSubmittedContent.value &&
        (!props.editing || props.layoutLoadFailed)
      ) {
        rollbackDraft.value = lastSubmittedContent.value
        clearSubmittedTracking()
      }
      draftContent.value = nextVal
    }
  },
)

watch(
  () => props.layoutLoadFailed,
  (failed) => {
    if (failed && !isEditing.value && lastSubmittedContent.value !== null) {
      const currentVal = props.widget.config?.content || ""
      if (currentVal !== lastSubmittedContent.value) {
        rollbackDraft.value = lastSubmittedContent.value
        clearSubmittedTracking()
      }
    }
  },
)

// 头部隐藏会让「保存预览」入口一起消失；若正在便签内编辑，先把当前草稿收尾，避免状态卡死或丢字。
watch(
  () => props.widget.hide_header,
  (hidden) => {
    if (hidden && isEditing.value) toggleEdit()
  },
)

function parseInline(text: string): InlineSegment[] {
  const parts: InlineSegment[] = []
  const regex = /(\*\*[^*]+\*\*|`[^`]+`)/g
  let lastIndex = 0
  let match: RegExpExecArray | null
  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push({ text: text.slice(lastIndex, match.index) })
    }
    const token = match[0]
    if (token.startsWith("**") && token.endsWith("**")) {
      parts.push({ text: token.slice(2, -2), bold: true })
    } else if (token.startsWith("`") && token.endsWith("`")) {
      parts.push({ text: token.slice(1, -1), code: true })
    }
    lastIndex = match.index + token.length
  }
  if (lastIndex < text.length) {
    parts.push({ text: text.slice(lastIndex) })
  }
  return parts
}

const parsedBlocks = computed<MarkdownBlock[]>(() => {
  const raw = props.widget.config?.content || ""
  const blocks: MarkdownBlock[] = []
  for (const line of raw.split("\n")) {
    const trimmed = line.trim()
    if (!trimmed) continue
    if (/^#{1,3}\s+/.test(trimmed)) {
      blocks.push({ kind: "heading", segments: parseInline(trimmed.replace(/^#{1,3}\s+/, "")) })
    } else if (trimmed.startsWith("> ")) {
      blocks.push({ kind: "quote", segments: parseInline(trimmed.slice(2)) })
    } else if (/^[-*]\s+/.test(trimmed)) {
      blocks.push({ kind: "bullet", segments: parseInline(trimmed.replace(/^[-*]\s+/, "")) })
    } else {
      blocks.push({ kind: "paragraph", segments: parseInline(trimmed) })
    }
  }
  return blocks
})

function restoreRollbackDraft() {
  if (rollbackDraft.value === null) return
  draftContent.value = rollbackDraft.value
  rollbackDraft.value = null
  clearSubmittedTracking()
  isEditing.value = true
}

function dismissRollbackDraft() {
  rollbackDraft.value = null
  clearSubmittedTracking()
}

function toggleEdit() {
  if (isEditing.value) {
    const currentContent = props.widget.config?.content || ""
    if (draftContent.value === currentContent) {
      isEditing.value = false
      clearSubmittedTracking()
      rollbackDraft.value = null
      return
    }
    const submitted = draftContent.value
    if (props.layoutLoadFailed) {
      // 布局加载失败/锁定态仍向宿主发 update-widget 触发报错提示，但保持编辑态不丢草稿。
      emit(
        "update-widget",
        {
          ...props.widget,
          config: { ...props.widget.config, content: submitted },
        },
        true,
      )
      return
    }
    armSubmittedTracking(submitted)
    rollbackDraft.value = null
    isEditing.value = false
    emit(
      "update-widget",
      {
        ...props.widget,
        config: { ...props.widget.config, content: submitted },
      },
      true,
    )
    void nextTick(() => {
      if (unmounted || isEditing.value) return
      const applied = props.widget.config?.content || ""
      if (applied !== submitted && lastSubmittedContent.value === submitted) {
        // 宿主（如 layoutLoading / enteringEdit）同步拦截了本次更新，保留草稿供恢复，防止静默丢稿。
        rollbackDraft.value = submitted
        clearSubmittedTracking()
      }
    })
  } else {
    clearSubmittedTracking()
    rollbackDraft.value = null
    draftContent.value = props.widget.config?.content || ""
    isEditing.value = true
  }
}

onBeforeUnmount(() => {
  unmounted = true
  clearSubmittedTracking()
})
</script>
