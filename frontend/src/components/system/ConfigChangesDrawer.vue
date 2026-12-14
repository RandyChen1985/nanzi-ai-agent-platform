<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'

/**
 * 「审阅改动」抽屉：保存前把「原值 → 新值 + 影响面」摊开。
 *
 * 为什么要有它：参数页的改动散在很长的列表里，保存前只有一个「已修改 N 项」的数字。
 * 改 Embedding 维度这种会让已有向量失效的操作，也应该在保存前被看见，而不是保存后才想起来重建。
 *
 * 纯展示组件：不读接口、不写配置，只把 props 摆出来并抛事件（撤销 / 保存 / 关闭）。
 */
export interface ConfigReviewRow {
  key: string
  title: string
  before: string
  after: string
  /** 影响面标签，例如「改后需重建向量」 */
  impact?: string
}

export interface ConfigReviewGroup {
  title: string
  rows: ConfigReviewRow[]
}

const props = defineProps<{
  open: boolean
  groups: ConfigReviewGroup[]
  saving?: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'save'): void
  (e: 'revert', key: string): void
  (e: 'locate', key: string): void
}>()

const totalCount = () => props.groups.reduce((sum, g) => sum + g.rows.length, 0)
const reindexRows = () =>
  props.groups.flatMap((g) => g.rows).filter((row) => !!row.impact)

// Esc 关闭：抽屉是覆盖整屏的浮层，没有键盘退路会被当成卡死（与页面其它弹层同一习惯）
const onKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && props.open) {
    // window 上的监听器之间 stopPropagation 拦不住彼此，要 stopImmediatePropagation
    // 才能确保同一按键不会顺带关掉页面里其它弹层
    e.stopImmediatePropagation()
    emit('close')
  }
}
onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <teleport to="body">
    <transition
      enter-active-class="transition-opacity duration-200"
      enter-from-class="opacity-0"
      leave-active-class="transition-opacity duration-150"
      leave-to-class="opacity-0"
    >
      <div v-if="open" class="fixed inset-0 z-[130] bg-slate-900/35 backdrop-blur-[1px]" @click="emit('close')"></div>
    </transition>

    <transition
      enter-active-class="transition-transform duration-200 ease-out"
      enter-from-class="translate-x-full"
      leave-active-class="transition-transform duration-200 ease-in"
      leave-to-class="translate-x-full"
    >
      <aside
        v-if="open"
        class="fixed right-0 top-0 bottom-0 z-[140] flex w-full max-w-[30rem] flex-col bg-white shadow-2xl"
        role="dialog"
        aria-label="审阅配置改动"
      >
        <header class="flex items-start gap-3 border-b border-gray-100 px-4 py-3.5">
          <div class="min-w-0">
            <h3 class="text-[15px] font-semibold text-gray-900">审阅改动</h3>
            <p class="mt-0.5 text-[11.5px] text-gray-500">保存前确认每一项 原值 → 新值，以及它带来的影响</p>
          </div>
          <button
            type="button"
            class="ml-auto grid h-7 w-7 shrink-0 place-items-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
            aria-label="关闭"
            @click="emit('close')"
          >✕</button>
        </header>

        <div class="flex-1 overflow-y-auto px-4 py-3 custom-scrollbar">
          <template v-if="totalCount()">
            <div
              v-if="reindexRows().length"
              class="mb-3 flex gap-2 rounded-lg border border-violet-200 bg-violet-50/80 px-3 py-2 text-[11.5px] leading-relaxed text-violet-800"
            >
              <span class="shrink-0">◆</span>
              <div>
                <b class="font-semibold">保存后需要重建向量</b>：
                {{ reindexRows().map((row) => row.title).join('、') }}。
                重建前已有的元数据与经验案例检索不到，保存后到「系统运维 › 重构本地向量数据」执行一次。
              </div>
            </div>

            <div v-for="group in groups" :key="group.title">
              <div class="mb-1.5 mt-3 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-gray-400 first:mt-0">
                <span>{{ group.title }}</span>
                <span class="font-normal normal-case text-gray-300">· {{ group.rows.length }} 项</span>
              </div>
              <div
                v-for="row in group.rows"
                :key="row.key"
                class="mb-2 rounded-xl border border-gray-200 px-3 py-2 transition-shadow hover:shadow-sm"
              >
                <div class="flex flex-wrap items-center gap-1.5">
                  <b class="text-[12.5px] font-semibold text-gray-800">{{ row.title }}</b>
                  <code class="rounded bg-gray-100 px-1 py-0.5 font-mono text-[10px] text-gray-500">{{ row.key }}</code>
                  <span
                    v-if="row.impact"
                    class="rounded border border-violet-200 bg-violet-50 px-1 py-0.5 text-[10px] font-semibold text-violet-700"
                  >{{ row.impact }}</span>
                  <div class="ml-auto flex items-center gap-2.5">
                    <button
                      type="button"
                      class="text-[11.5px] font-medium text-gray-500 transition-colors hover:text-primary"
                      @click="emit('locate', row.key)"
                    >定位</button>
                    <button
                      type="button"
                      class="text-[11.5px] font-medium text-primary transition-colors hover:text-primary-dark"
                      @click="emit('revert', row.key)"
                    >撤销</button>
                  </div>
                </div>
                <div class="mt-1.5 grid grid-cols-[1fr_auto_1fr] items-center gap-1.5 text-[11.5px]">
                  <span class="break-all rounded bg-rose-50 px-1.5 py-0.5 text-rose-700">{{ row.before }}</span>
                  <span class="text-gray-300">→</span>
                  <span class="break-all rounded bg-emerald-50 px-1.5 py-0.5 font-semibold text-emerald-700">{{ row.after }}</span>
                </div>
              </div>
            </div>
          </template>
          <div v-else class="py-16 text-center text-[13px] text-gray-400">没有未保存的改动</div>
        </div>

        <footer class="flex items-center gap-2 border-t border-gray-100 px-4 py-3">
          <span class="mr-auto text-[11.5px] text-gray-500">
            共 {{ totalCount() }} 项 · 涉及 {{ groups.length }} 个分组
          </span>
          <button
            type="button"
            class="rounded-md border border-gray-200 bg-white px-3 py-1.5 text-[12.5px] font-medium text-gray-600 transition-colors hover:bg-gray-50"
            @click="emit('close')"
          >继续编辑</button>
          <button
            type="button"
            :disabled="saving || !totalCount()"
            class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3.5 py-1.5 text-[12.5px] font-semibold text-white transition-colors hover:bg-primary/90 disabled:opacity-50"
            @click="emit('save')"
          >
            <span v-if="saving" class="h-3 w-3 animate-spin rounded-full border-2 border-white/60 border-t-transparent"></span>
            {{ saving ? '保存中...' : '确认保存' }}
          </button>
        </footer>
      </aside>
    </transition>
  </teleport>
</template>
