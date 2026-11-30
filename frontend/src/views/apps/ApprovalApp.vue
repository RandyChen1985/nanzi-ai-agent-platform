<template>
  <div class="space-y-3 sm:space-y-4">
    <header class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div class="min-w-0">
        <button
          type="button"
          class="mb-2 inline-flex items-center gap-1 text-xs font-medium text-gray-500 hover:text-blue-600 dark:text-gray-400 dark:hover:text-blue-400"
          @click="router.push('/dashboard/app-center')"
        >
          <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M15 18l-6-6 6-6" />
          </svg>
          返回应用中心
        </button>
        <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">
          智能审批中心
        </h1>
        <p class="mt-1 max-w-2xl text-sm leading-6 text-gray-500 dark:text-gray-400">
          正式工作台已迁至独立 picc 外链应用。本期无应用中心 SSO；请在 picc 登录页配置门户 API Key 后使用。
        </p>
      </div>
      <span class="inline-flex shrink-0 items-center rounded-lg bg-blue-50 px-2.5 py-1 text-xs font-semibold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300">
        外链 · SSO 后置
      </span>
    </header>

    <section class="rounded-xl border border-gray-200/80 bg-white px-4 py-5 shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
      <p class="text-sm text-gray-600 dark:text-gray-300">
        打开 picc：
        <a
          :href="piccUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="font-medium text-blue-600 underline-offset-2 hover:underline dark:text-blue-400"
        >
          {{ piccUrl }}
        </a>
      </p>
      <p class="mt-2 text-xs text-gray-400 dark:text-gray-500">
        可通过环境变量 <code class="rounded bg-gray-100 px-1 dark:bg-gray-800">VITE_PICC_EXTERNAL_URL</code>
        覆盖；未配置时默认 <code class="rounded bg-gray-100 px-1 dark:bg-gray-800">http://localhost:5188</code>。
      </p>
      <div class="mt-4">
        <a
          :href="piccUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center rounded-lg bg-gray-900 px-3 py-2 text-sm font-semibold text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
        >
          在新标签打开智能审批中心
        </a>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { useRouter } from "vue-router"

const router = useRouter()

const piccUrl = (
  (import.meta.env.VITE_PICC_EXTERNAL_URL as string | undefined)?.trim() ||
  "http://localhost:5188"
).replace(/\/$/, "") || "http://localhost:5188"
</script>
