<template>
  <div class="space-y-3 sm:space-y-4">
    <header>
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
        {{ title }}（原型）
      </h1>
      <p class="mt-1 max-w-2xl text-sm leading-6 text-gray-500 dark:text-gray-400">
        后续将通过 Mozi/平台 Agent API 与事件通道闭环。本页仅为场景应用壳占位。
      </p>
    </header>

    <section class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center dark:border-gray-700 dark:bg-gray-900/30">
      <p class="text-sm font-medium text-gray-700 dark:text-gray-200">{{ blurb }}</p>
      <p class="mt-2 text-xs text-gray-500 dark:text-gray-400">
        slug：{{ slug }} · 占位壳 · 无真实数据 / 无 Agent 调用
      </p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue"
import { useRoute, useRouter } from "vue-router"
import { APP_CENTER_CATALOG } from "@/constants/appCenterCatalog"

const route = useRoute()
const router = useRouter()

const slug = computed(() => String(route.params.slug || ""))

const catalogItem = computed(() =>
  APP_CENTER_CATALOG.find((item) => item.id === slug.value),
)

const title = computed(() => catalogItem.value?.name || "场景应用")
const blurb = computed(
  () => catalogItem.value?.description || "该应用尚未配置示意内容。",
)
</script>
