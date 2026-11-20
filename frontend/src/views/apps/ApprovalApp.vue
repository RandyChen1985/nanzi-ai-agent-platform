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
          审批中心（原型）
        </h1>
        <p class="mt-1 max-w-2xl text-sm leading-6 text-gray-500 dark:text-gray-400">
          后续将通过 Mozi/平台 Agent API 与事件通道闭环。当前仅示意应用壳与待办列表，无真实流转。
        </p>
      </div>
      <span class="inline-flex shrink-0 items-center rounded-lg bg-blue-50 px-2.5 py-1 text-xs font-semibold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300">
        示意 · 未接线
      </span>
    </header>

    <section class="grid gap-2.5 sm:grid-cols-3">
      <div
        v-for="stat in stats"
        :key="stat.label"
        class="rounded-xl border border-gray-200/80 bg-white px-3.5 py-3 shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
      >
        <div class="text-xs text-gray-400 dark:text-gray-500">{{ stat.label }}</div>
        <div class="mt-1 text-xl font-bold text-gray-900 dark:text-gray-100">{{ stat.value }}</div>
      </div>
    </section>

    <section class="overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
      <div class="flex items-center justify-between border-b border-gray-100 px-4 py-3 dark:border-gray-800">
        <h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">待我处理</h2>
        <span class="text-xs text-gray-400">{{ todos.length }} 条假数据</span>
      </div>
      <ul class="divide-y divide-gray-100 dark:divide-gray-800">
        <li
          v-for="item in todos"
          :key="item.id"
          class="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
        >
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <span class="truncate text-sm font-medium text-gray-900 dark:text-gray-100">{{ item.title }}</span>
              <span
                class="rounded px-1.5 py-0.5 text-[11px] font-medium"
                :class="item.urgent ? 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300' : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300'"
              >
                {{ item.urgent ? '加急' : item.type }}
              </span>
            </div>
            <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
              {{ item.applicant }} · {{ item.amount }} · {{ item.submittedAt }}
            </p>
          </div>
          <div class="flex shrink-0 gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 hover:border-blue-200 hover:text-blue-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
              @click="toast = `已记录「退回」示意：${item.title}`"
            >
              退回
            </button>
            <button
              type="button"
              class="rounded-lg bg-gray-900 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
              @click="toast = `已记录「通过」示意：${item.title}`"
            >
              通过
            </button>
          </div>
        </li>
      </ul>
    </section>

    <p
      v-if="toast"
      class="rounded-lg border border-blue-100 bg-blue-50 px-3 py-2 text-xs text-blue-700 dark:border-blue-900/50 dark:bg-blue-950/30 dark:text-blue-300"
      role="status"
    >
      {{ toast }}
    </p>
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue"
import { useRouter } from "vue-router"

const router = useRouter()
const toast = ref("")

const stats = [
  { label: "待处理", value: "3" },
  { label: "今日已办（示意）", value: "5" },
  { label: "超时催办", value: "1" },
]

const todos = [
  {
    id: "1",
    title: "差旅报销 · 上海出差",
    type: "费用",
    urgent: false,
    applicant: "张三",
    amount: "¥2,480",
    submittedAt: "今天 09:12",
  },
  {
    id: "2",
    title: "采购申请 · 办公显示器 ×2",
    type: "采购",
    urgent: true,
    applicant: "李四",
    amount: "¥3,600",
    submittedAt: "昨天 16:40",
  },
  {
    id: "3",
    title: "请假 · 年假 2 天",
    type: "人事",
    urgent: false,
    applicant: "王五",
    amount: "—",
    submittedAt: "昨天 11:05",
  },
]
</script>
