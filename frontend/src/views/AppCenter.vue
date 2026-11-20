<template>
  <div class="relative space-y-3 sm:space-y-4">
    <header>
      <div class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div class="min-w-0">
          <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">应用中心</h1>
          <p class="mt-0.5 truncate text-sm text-gray-500 dark:text-gray-400">
            场景应用 · 基于平台能力的日抛型入口
          </p>
        </div>
        <label class="relative block w-full sm:max-w-xs">
          <span class="sr-only">搜索应用</span>
          <svg
            class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            v-model.trim="query"
            type="search"
            placeholder="搜索应用名称或说明"
            class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-9 pr-3 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100 dark:focus:border-blue-600 dark:focus:ring-blue-900/40"
          />
        </label>
      </div>
    </header>

    <p class="rounded-xl border border-gray-200/80 bg-white px-3.5 py-2.5 text-xs leading-5 text-gray-500 shadow-xs dark:border-gray-800 dark:bg-gray-900/40 dark:text-gray-400">
      原型目录：打开应用不会调用真实 Agent / 事件通道；后续由 Mozi / 平台 Agent API 闭环。
    </p>

    <div
      v-if="filteredApps.length"
      class="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4"
    >
      <button
        v-for="app in filteredApps"
        :key="app.id"
        type="button"
        class="group overflow-hidden rounded-2xl border border-gray-100/90 bg-white p-3.5 text-left shadow-xs transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md dark:border-gray-700/70 dark:bg-gray-800/80"
        :class="APP_CENTER_TONE_CLASS[app.tone].hoverBorder"
        @click="openApp(app)"
      >
        <div class="flex items-start gap-3">
          <span
            class="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl transition-transform group-hover:scale-110"
            :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
            aria-hidden="true"
          >
            <!-- approval：清单勾选 -->
            <svg v-if="app.icon === 'approval'" class="h-[22px] w-[22px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M9 11l3 3L22 4" />
              <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
            </svg>
            <!-- chart：费用趋势 -->
            <svg v-else-if="app.icon === 'chart'" class="h-[22px] w-[22px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M3 3v18h18" />
              <path d="M7 14l4-4 3 3 5-6" />
            </svg>
            <!-- inbox：消息 -->
            <svg v-else-if="app.icon === 'inbox'" class="h-[22px] w-[22px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M22 12h-6l-2 3h-4l-2-3H2" />
              <path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />
            </svg>
            <!-- tools：扳手 -->
            <svg v-else class="h-[22px] w-[22px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
            </svg>
          </span>

          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2">
              <h2 class="truncate text-[15px] font-semibold text-gray-900 dark:text-gray-100">
                {{ app.name }}
              </h2>
              <span
                v-if="app.badge"
                class="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium"
                :class="APP_CENTER_TONE_CLASS[app.tone].badge"
              >
                {{ app.badge }}
              </span>
            </div>
            <p class="mt-1 line-clamp-2 text-[13px] leading-5 text-gray-500 dark:text-gray-400">
              {{ app.description }}
            </p>
          </div>
        </div>
      </button>
    </div>

    <div
      v-else
      class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-900/30 dark:text-gray-400"
    >
      没有匹配「{{ query }}」的应用
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue"
import { useRouter } from "vue-router"
import {
  APP_CENTER_CATALOG,
  APP_CENTER_TONE_CLASS,
  type AppCenterItem,
} from "@/constants/appCenterCatalog"

const router = useRouter()
const query = ref("")

const filteredApps = computed(() => {
  const q = query.value.toLowerCase()
  if (!q) return APP_CENTER_CATALOG
  return APP_CENTER_CATALOG.filter(
    (app) =>
      app.name.toLowerCase().includes(q) ||
      app.description.toLowerCase().includes(q),
  )
})

const openApp = (app: AppCenterItem) => {
  void router.push(app.path)
}
</script>
