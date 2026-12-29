<template>
  <section class="flex h-full flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <div v-if="!widget.hide_header" class="flex items-center gap-2 px-3.5 pb-2 pt-3">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M9 11l3 3L22 4" />
          <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
        </svg>
      </span>
      <h2 class="min-w-0 flex-1 truncate text-[12.5px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
        {{ widget.title || "今日待办" }}
      </h2>
      <span class="rounded-full bg-gray-100 px-2 py-0.5 text-[10.5px] font-semibold tabular-nums text-gray-500 dark:bg-gray-800 dark:text-gray-400">
        {{ personal.loaded ? `${doneCount}/${items.length}` : "—" }}
      </span>
    </div>

    <div
      v-if="personal.error && (!personal.errorArea || personal.errorArea === 'todo')"
      class="mx-3.5 mb-2 flex items-center gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
    >
      <span class="min-w-0 flex-1 break-words">{{ personal.error }}</span>
      <button
        type="button"
        class="shrink-0 font-semibold underline disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="personal.pending || personal.loading"
        @click="personal.load()"
      >
        重试
      </button>
    </div>

    <div
      v-if="!personal.loaded"
      class="flex flex-1 flex-col items-center justify-center gap-2 px-4 py-6 text-center text-xs text-gray-400"
    >
      <span>{{ personal.loading ? "加载中…" : "个人数据暂时不可用，请重试" }}</span>
      <button
        v-if="!personal.loading"
        type="button"
        class="rounded-md border border-gray-200 px-2.5 py-1 text-[11px] font-medium text-gray-600 hover:border-primary/40 hover:text-primary disabled:opacity-50 dark:border-gray-700 dark:text-gray-300"
        :disabled="personal.pending"
        @click="personal.load()"
      >
        重新加载
      </button>
    </div>

    <div
      v-else
      class="flex flex-1 flex-col justify-between gap-2.5 px-3.5 pb-3.5"
      :class="widget.hide_header ? 'pt-3' : 'pt-1'"
    >
      <div
        class="space-y-1.5 overflow-y-auto pr-0.5"
        :class="widget.height_px ? 'min-h-0 flex-1' : 'max-h-52'"
      >
        <div
          v-for="item in items"
          :key="item.id"
          class="group flex items-start gap-2 rounded-lg bg-gray-50/80 px-2.5 py-1.5 text-xs dark:bg-gray-800/60"
        >
          <input
            type="checkbox"
            class="mt-0.5 h-3.5 w-3.5 shrink-0 cursor-pointer rounded border-gray-300 accent-primary"
            :checked="item.done"
            :disabled="personal.pending"
            @change="toggleItem(item.id, $event)"
          />
          <span
            class="min-w-0 flex-1 break-words leading-relaxed"
            :class="item.done ? 'text-gray-400 line-through dark:text-gray-500' : 'text-gray-700 dark:text-gray-200'"
          >
            {{ item.text }}
          </span>
          <button
            type="button"
            class="shrink-0 rounded p-0.5 text-gray-400 transition-opacity hover:text-red-500 focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100"
            title="删除"
            aria-label="删除待办"
            :disabled="personal.pending"
            @click="deleteItem(item.id)"
          >
            <svg class="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <p v-if="!items.length" class="py-4 text-center text-xs text-gray-400">
          写下今天的关注事项或快捷备忘
        </p>
      </div>

      <form class="flex gap-1.5" @submit.prevent="addItem">
        <input
          v-model="draftText"
          type="text"
          maxlength="200"
          :disabled="reachedLimit || personal.pending || (!personal.loaded && personal.loading)"
          class="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs text-gray-900 placeholder-gray-400 outline-none focus:border-primary disabled:bg-gray-50 disabled:text-gray-400 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
          :placeholder="reachedLimit ? `最多保留 ${WORKBENCH_MAX_TODOS} 条待办` : '新增一条待办，回车保存…'"
        />
        <button
          type="submit"
          class="shrink-0 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:border-primary/40 hover:text-primary disabled:opacity-40 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
          :disabled="reachedLimit || personal.pending || (!personal.loaded && personal.loading) || !draftText.trim()"
        >
          添加
        </button>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from "vue"
import { WORKBENCH_MAX_TODOS } from "@/constants/workbenchCatalog"
import { useWorkbenchPersonalState } from "@/composables/useWorkbenchPersonalState"
import type { WorkbenchNoteItem, WorkbenchWidget } from "@/types/workbench"

const props = defineProps<{ widget: WorkbenchWidget }>()
const personal = useWorkbenchPersonalState(props.widget.id)

const draftText = ref("")
const items = computed<WorkbenchNoteItem[]>(() => personal.todos)
const doneCount = computed(() => items.value.filter((item) => item.done).length)
const reachedLimit = computed(() => items.value.length >= WORKBENCH_MAX_TODOS)

async function addItem() {
  if (reachedLimit.value) return
  const text = draftText.value.trim()
  if (!text) return
  const ok = await personal.addTodo(text)
  if (ok) draftText.value = ""
}

async function toggleItem(id: string, event: Event) {
  const input = event.target as HTMLInputElement | null
  const item = items.value.find((it) => it.id === id)
  if (!item) return
  const previousDone = item.done
  const ok = await personal.toggleTodo(id, !previousDone)
  if (!ok && input) {
    input.checked = previousDone
  }
}

function deleteItem(id: string) {
  void personal.deleteTodo(id)
}
</script>
