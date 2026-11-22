<template>
  <Teleport to="body">
    <Transition name="app-center-drawer">
      <div
        v-if="open && app"
        class="fixed inset-0 z-[110] flex justify-end"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
      >
        <button
          type="button"
          class="absolute inset-0 bg-black/30 backdrop-blur-[1px]"
          aria-label="关闭应用详情"
          @click="emit('close')"
        />
        <aside
          class="relative flex h-full w-full max-w-md flex-col border-l border-gray-200 bg-white shadow-2xl dark:border-gray-700 dark:bg-gray-900"
        >
          <div class="flex items-start gap-3 border-b border-gray-100 px-5 py-4 dark:border-gray-800">
            <span
              class="mt-0.5 flex h-11 w-11 shrink-0 items-center justify-center rounded-xl"
              :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
              aria-hidden="true"
            >
              <AppCenterIconGlyph :icon="app.icon" />
            </span>
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <h2
                  :id="titleId"
                  class="truncate text-base font-bold text-gray-900 dark:text-gray-100"
                >
                  {{ app.name }}
                </h2>
                <span
                  class="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium"
                  :class="APP_CENTER_STATUS_CLASS[app.status ?? '占位']"
                >
                  {{ app.status ?? '占位' }}
                </span>
              </div>
              <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                {{ app.publisher }} · {{ app.category }}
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

          <div class="flex-1 space-y-5 overflow-y-auto px-5 py-4">
            <section>
              <h3 class="mb-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400">
                应用说明
              </h3>
              <p class="text-[13px] leading-relaxed text-gray-700 dark:text-gray-300">
                {{ app.fullDescription }}
              </p>
            </section>

            <section v-if="app.capabilities.length">
              <h3 class="mb-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400">
                能力标签
              </h3>
              <div class="flex flex-wrap gap-1.5">
                <span
                  v-for="cap in app.capabilities"
                  :key="cap"
                  class="rounded-md bg-gray-100 px-2 py-0.5 text-[11px] font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300"
                >
                  {{ cap }}
                </span>
              </div>
            </section>

            <section>
              <h3 class="mb-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400">
                权限提示
              </h3>
              <p class="rounded-lg border border-gray-100 bg-gray-50 px-3 py-2 text-[12.5px] leading-relaxed text-gray-600 dark:border-gray-800 dark:bg-gray-800/50 dark:text-gray-400">
                {{ app.permissionsHint }}
              </p>
            </section>

            <p
              v-if="app.openable === false"
              class="text-[11px] leading-5 text-amber-700 dark:text-amber-300"
            >
              当前账号缺少打开权限，无法进入该应用。
            </p>
          </div>

          <div class="flex gap-2 border-t border-gray-100 px-5 py-3 dark:border-gray-800">
            <button
              type="button"
              class="inline-flex flex-1 items-center justify-center rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:border-blue-200 hover:text-blue-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200 dark:hover:border-blue-600 dark:hover:text-blue-300"
              @click="emit('toggle-pin', app.id)"
            >
              {{ pinned ? "取消常用" : "钉到常用" }}
            </button>
            <button
              type="button"
              class="inline-flex flex-1 items-center justify-center rounded-lg bg-gray-900 px-3 py-2 text-sm font-semibold text-white hover:bg-gray-800 disabled:cursor-not-allowed disabled:bg-gray-300 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white dark:disabled:bg-gray-700"
              :disabled="app.openable === false"
              @click="emit('open', app)"
            >
              打开应用
            </button>
          </div>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import {
  APP_CENTER_STATUS_CLASS,
  APP_CENTER_TONE_CLASS,
  type AppCenterItem,
} from "@/constants/appCenterCatalog"
import AppCenterIconGlyph from "./AppCenterIconGlyph.vue"

defineProps<{
  open: boolean
  app: AppCenterItem | null
  pinned: boolean
}>()

const emit = defineEmits<{
  close: []
  open: [app: AppCenterItem]
  "toggle-pin": [id: string]
}>()

const titleId = "app-center-detail-title"
</script>

<style scoped>
.app-center-drawer-enter-active,
.app-center-drawer-leave-active {
  transition: opacity 0.18s ease;
}
.app-center-drawer-enter-active aside,
.app-center-drawer-leave-active aside {
  transition: transform 0.2s ease;
}
.app-center-drawer-enter-from,
.app-center-drawer-leave-to {
  opacity: 0;
}
.app-center-drawer-enter-from aside,
.app-center-drawer-leave-to aside {
  transform: translateX(100%);
}
</style>
