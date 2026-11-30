<script setup lang="ts">
/**
 * 事件中心 · 平台操作帮助（管理员）。
 * 与对外对接 Markdown 分离：本面板讲「在本平台点哪里」。
 */
import { computed } from 'vue'

const props = defineProps<{
  open: boolean
  /** 当前来源详情上下文（工作台打开时可空） */
  sourceId?: string | null
  sourceKey?: string | null
  sourceName?: string | null
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (
    e: 'action',
    type:
      | 'create'
      | 'mapping'
      | 'routes'
      | 'dry-run'
      | 'inbound'
      | 'export-generic'
      | 'export-source'
      | 'import-md',
  ): void
}>()

const hasSource = computed(() => Boolean(props.sourceId))

const steps = computed(() => {
  const srcHint = hasSource.value
    ? `当前来源：${props.sourceName || props.sourceKey || props.sourceId}`
    : '先在「事件来源」选一条进入配置，或新建来源'
  return [
    {
      step: 1,
      title: '登记事件来源',
      desc: '创建 source_key、显示名称与验签头；轮换密钥后把明文密钥交给对接方（只出现一次）。',
      action: 'create' as const,
      actionText: '新建来源',
      hint: srcHint,
    },
    {
      step: 2,
      title: '配置映射',
      desc: '贴对方 Webhook 报文，用「AI 填写对照表」或「导入 MD」生成草稿；保存草稿后勿忘试投再发布。',
      action: 'mapping' as const,
      actionText: hasSource.value ? '打开映射' : '先选来源',
      secondary: 'import-md' as const,
      secondaryText: '导入 MD',
    },
    {
      step: 3,
      title: '配置路由',
      desc: '按 type_pattern 绑定目标智能体（指定执行或编排协作）。',
      action: 'routes' as const,
      actionText: hasSource.value ? '打开路由' : '先选来源',
    },
    {
      step: 4,
      title: '试投校验',
      desc: '在映射页用样例做试投，确认验签、字段与路由命中后再接生产流量。',
      action: 'dry-run' as const,
      actionText: hasSource.value ? '去试投' : '先选来源',
    },
    {
      step: 5,
      title: '观测入站与结局',
      desc: '「入站事件」查看排队/派发/失败；详情中的派发结局含 summary 与 run_id。对接方则轮询公开 outcome API。',
      action: 'inbound' as const,
      actionText: '入站事件',
    },
    {
      step: 6,
      title: '失败重放',
      desc: '对失败或排队中的事件一键重放，结合结局与审计排障。',
      action: 'inbound' as const,
      actionText: '去入站列表',
    },
  ]
})

function onAction(
  type:
    | 'create'
    | 'mapping'
    | 'routes'
    | 'dry-run'
    | 'inbound'
    | 'export-generic'
    | 'export-source'
    | 'import-md',
) {
  emit('action', type)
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
          aria-label="关闭平台操作帮助"
          @click="emit('close')"
        />
        <aside
          class="relative flex h-full w-full max-w-lg flex-col border-l border-gray-200 bg-white shadow-2xl dark:border-gray-700 dark:bg-gray-900"
        >
          <div class="flex items-start gap-3 border-b border-gray-100 px-5 py-4 dark:border-gray-800">
            <div class="min-w-0 flex-1">
              <h2
                id="event-ops-help-title"
                class="text-base font-bold text-gray-900 dark:text-gray-100"
              >
                平台操作帮助
              </h2>
              <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                管理员：在本平台如何配通事件中心。给外部开发者请导出对接文档。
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

          <div class="flex-1 space-y-3 overflow-y-auto px-5 py-4">
            <div
              class="rounded-xl border border-orange-100 bg-gradient-to-r from-orange-50/80 to-amber-50/40 px-3 py-2 text-xs text-orange-900"
            >
              与「导出/导入 MD」配置交换不同：本面板管操作路径；HTTP 入站与查结局协议见对接 Markdown。
            </div>

            <article
              v-for="item in steps"
              :key="item.step"
              class="rounded-xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-700 dark:bg-gray-900"
            >
              <div class="flex items-start gap-3">
                <span
                  class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-orange-600 text-xs font-bold text-white"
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
                  <p
                    v-if="item.hint"
                    class="mt-1 text-[11px] text-gray-400"
                  >
                    {{ item.hint }}
                  </p>
                  <div class="mt-3 flex flex-wrap gap-2">
                    <button
                      type="button"
                      class="rounded-md bg-blue-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-gray-300"
                      :disabled="
                        (item.action === 'mapping' ||
                          item.action === 'routes' ||
                          item.action === 'dry-run') &&
                        !hasSource
                      "
                      @click="onAction(item.action)"
                    >
                      {{ item.actionText }}
                    </button>
                    <button
                      v-if="item.secondary"
                      type="button"
                      class="rounded-md border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200"
                      :disabled="!hasSource"
                      @click="onAction(item.secondary)"
                    >
                      {{ item.secondaryText }}
                    </button>
                  </div>
                </div>
              </div>
            </article>
          </div>

          <div class="space-y-2 border-t border-gray-100 px-5 py-4 dark:border-gray-800">
            <p class="text-xs font-medium text-gray-700 dark:text-gray-300">给对接方</p>
            <div class="flex flex-wrap gap-2">
              <button
                type="button"
                class="rounded-md border border-gray-300 bg-white px-3 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200"
                @click="onAction('export-generic')"
              >
                导出通用对接手册
              </button>
              <button
                type="button"
                class="rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-xs font-semibold text-blue-700 hover:bg-blue-100 disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="!hasSource"
                @click="onAction('export-source')"
              >
                导出本源对接文档
              </button>
            </div>
            <p class="text-[11px] text-gray-400">
              仅复制/下载 Markdown；不含明文密钥。公开分享链接后续再做。
            </p>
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
</style>
