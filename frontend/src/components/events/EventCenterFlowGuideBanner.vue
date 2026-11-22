<script setup lang="ts">
import { ref } from 'vue'

const emit = defineEmits<{
  (e: 'action', type: 'create' | 'inbound' | 'sources'): void
  (e: 'close'): void
  (e: 'dismiss'): void
}>()

const isCollapsed = ref(true)

const steps = [
  {
    step: 1,
    title: '登记事件来源',
    subtitle: 'Webhook 身份与验签',
    desc: '创建来源标识、显示名称与验签头；获得稳定的入站地址后交给业务系统配置。',
    tag: '接入',
    tagClass: 'bg-orange-50 text-orange-700 border-orange-200',
    iconBg: 'bg-orange-600 text-white font-bold',
    actionText: '新建来源',
    actionType: 'create' as const,
    hintText: '',
  },
  {
    step: 2,
    title: '映射与路由',
    subtitle: '字段对照与智能体',
    desc: '在来源详情中配置样例、字段映射与路由规则，指定执行智能体或协作编排。',
    tag: '编排',
    tagClass: 'bg-blue-50 text-blue-700 border-blue-200',
    iconBg: 'bg-blue-600 text-white font-bold',
    actionText: '',
    actionType: null,
    hintText: '点来源名称进入「配置」',
  },
  {
    step: 3,
    title: '试投验证',
    subtitle: '沙箱确认链路',
    desc: '使用详情页「试投」发送样例，确认验签、匹配与派发链路无误后再接生产流量。',
    tag: '验证',
    tagClass: 'bg-teal-50 text-teal-700 border-teal-200',
    iconBg: 'bg-teal-600 text-white font-bold',
    actionText: '',
    actionType: null,
    hintText: '配置页「试投」',
  },
  {
    step: 4,
    title: '入站观测',
    subtitle: '状态与派发结局',
    desc: '在「入站事件」查看排队、派发、失败等状态；打开详情核对摘要与运行编号。',
    tag: '观测',
    tagClass: 'bg-purple-50 text-purple-700 border-purple-200',
    iconBg: 'bg-purple-600 text-white font-bold',
    actionText: '入站事件',
    actionType: 'inbound' as const,
    hintText: '',
  },
  {
    step: 5,
    title: '失败重放',
    subtitle: '异常处置',
    desc: '对失败或排队中的事件一键重放；结合派发结局与审计完成排障闭环。',
    tag: '治理',
    tagClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    iconBg: 'bg-emerald-600 text-white font-bold',
    actionText: '事件来源',
    actionType: 'sources' as const,
    hintText: '',
  },
]
</script>

<template>
  <section
    aria-label="事件中心全流程指引"
    class="relative overflow-hidden rounded-2xl border border-orange-100 bg-gradient-to-r from-orange-50/70 via-amber-50/40 to-slate-50/60 p-4 shadow-sm transition-all sm:p-5"
  >
    <div
      class="pointer-events-none absolute -right-16 -top-16 h-48 w-48 rounded-full bg-orange-200/30 blur-3xl"
      aria-hidden="true"
    />
    <div class="relative z-10 flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-3">
        <div
          class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-orange-600 text-white shadow-md shadow-orange-600/30"
        >
          <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M13 10V3L4 14h7v7l9-11h-7z" />
          </svg>
        </div>
        <div>
          <div class="flex items-center gap-2">
            <h3 class="text-sm font-bold text-gray-900 sm:text-base">事件中心全流程构建指引</h3>
            <span class="rounded-full bg-orange-100/80 px-2 py-0.5 text-[11px] font-semibold text-orange-700">
              5 步接入闭环
            </span>
          </div>
          <p class="mt-0.5 text-xs text-gray-500">
            从来源登记、映射试投到入站观测与失败重放，对齐任务调度台指引体验
          </p>
        </div>
      </div>
      <div class="flex items-center gap-1.5 sm:gap-2">
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white/80 px-2.5 py-1 text-xs font-medium text-gray-600 shadow-2xs transition-colors hover:bg-white hover:text-gray-900"
          @click="isCollapsed = !isCollapsed"
        >
          <span>{{ isCollapsed ? '展开流程' : '收起' }}</span>
          <svg
            class="h-3.5 w-3.5 transition-transform duration-200"
            :class="{ 'rotate-180': !isCollapsed }"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
          </svg>
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white/80 px-2.5 py-1 text-xs font-medium text-gray-500 shadow-2xs transition-colors hover:bg-white hover:text-amber-600"
          @click="emit('dismiss')"
        >
          <span>不再提示</span>
        </button>
        <button
          type="button"
          class="flex h-7 w-7 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-200/50 hover:text-gray-700"
          @click="emit('close')"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>
    </div>

    <div
      v-show="!isCollapsed"
      class="relative z-10 mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5"
    >
      <div
        v-for="(item, idx) in steps"
        :key="item.step"
        class="group relative flex flex-col justify-between rounded-xl border border-white/80 bg-white/85 p-3 shadow-2xs backdrop-blur-xs transition-all duration-200 hover:-translate-y-0.5 hover:border-orange-200 hover:bg-white hover:shadow-md"
      >
        <div
          v-if="idx < steps.length - 1"
          class="pointer-events-none absolute -right-2 top-1/2 z-20 hidden -translate-y-1/2 text-orange-300 lg:block"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
          </svg>
        </div>
        <div>
          <div class="flex items-start justify-between gap-1.5">
            <div class="flex min-w-0 items-center gap-1.5">
              <span
                class="flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold shadow-2xs"
                :class="item.iconBg"
              >
                {{ item.step }}
              </span>
              <span class="truncate text-xs font-bold leading-tight text-gray-900">{{ item.title }}</span>
            </div>
            <span
              class="shrink-0 whitespace-nowrap rounded-md border px-1.5 py-0.5 text-[10px] font-semibold leading-none"
              :class="item.tagClass"
            >
              {{ item.tag }}
            </span>
          </div>
          <div class="mt-2.5">
            <p class="text-[11px] font-medium text-orange-900/80">{{ item.subtitle }}</p>
            <p class="mt-1 text-[11px] leading-relaxed text-gray-500">{{ item.desc }}</p>
          </div>
        </div>
        <div class="mt-3.5 border-t border-gray-100/80 pt-2.5">
          <button
            v-if="item.actionType"
            type="button"
            class="inline-flex w-full items-center justify-center gap-1 rounded-lg border border-orange-200 bg-orange-50/60 py-1 text-xs font-medium text-orange-700 transition-colors hover:bg-orange-600 hover:text-white"
            @click="emit('action', item.actionType)"
          >
            <span>{{ item.actionText }}</span>
            <svg class="h-3 w-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
            </svg>
          </button>
          <div
            v-else
            class="flex items-center justify-center rounded-lg bg-gray-50/80 py-1 text-[11px] font-medium text-gray-400"
          >
            {{ item.hintText }}
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
