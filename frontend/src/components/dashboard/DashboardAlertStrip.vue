<template>
  <div
    v-if="!dismissed && (apiCount > 0 || toolCount > 0)"
    class="flex flex-wrap items-center gap-2.5 rounded-xl border border-amber-200 bg-amber-50/70 px-3.5 py-[11px] text-[12.5px] text-amber-900"
  >
    <svg class="h-[15px] w-[15px] shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M10.29 3.86a2 2 0 0 1 3.42 0l8.6 14.86A2 2 0 0 1 20.6 21H3.4a2 2 0 0 1-1.71-2.28z" />
      <path d="M12 9v4" />
      <path d="M12 17h.01" />
    </svg>
    <span class="min-w-0">
      {{ periodLabel }}
      <template v-if="apiCount > 0">
        <strong class="font-bold tabular-nums">{{ apiCount }}</strong> 次接口请求失败<span v-if="apiSubjects">（<span class="font-mono">{{ apiSubjects }}</span>）</span>
      </template>
      <span v-if="apiCount > 0 && toolCount > 0" class="mx-1.5 text-amber-400" aria-hidden="true">·</span>
      <template v-if="toolCount > 0">
        工具执行失败 <strong class="font-bold tabular-nums">{{ toolCount }}</strong> 次<span v-if="toolSubjects">，集中在 <strong>{{ toolSubjects }}</strong></span>
      </template>
    </span>
    <button
      type="button"
      class="ml-auto grid h-[22px] w-[22px] shrink-0 place-items-center rounded-md text-amber-700 opacity-60 transition-all hover:bg-amber-900/10 hover:text-amber-800 hover:opacity-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-400"
      title="今天不再提示"
      aria-label="关闭失败提示"
      @click="dismiss"
    >
      <svg class="h-[13px] w-[13px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
        <path stroke-linecap="round" d="M6 6l12 12M18 6L6 18" />
      </svg>
    </button>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

/**
 * 概览页异常摘要条。
 *
 * 只说「12 次失败」的话，用户还得自己去翻日志找是哪个工具；这里把失败集中在
 * 哪些对象一起给出来。
 *
 * **两类失败必须分开说**。接口请求失败（HTTP ≥ 400）与工具执行失败（轨迹
 * `status='error'`）是两份完全不同的读数：前者常常来自页面自身的请求（列表校验、
 * 空路径、过期 token），后者才是智能体调工具挂了。早先这里拿「接口 4xx 次数」配
 * 「轨迹失败的工具名」，会写出「今日 1 次调用失败，集中在 sub_agent_call 与 Bash」
 * ——1 次失败不可能集中在两个工具上。现在次数与对象都来自同一个窗口、同一份数据：
 * 接口那段给 endpoint，工具那段给工具名。
 *
 * 刻意不带跳转按钮：失败明细就在下方「工具调用分布」卡片的 footer 里，
 * 逐条可点进具体 trace，条上再放一个「查看失败详情」是重复入口。
 *
 * 但必须能关掉：这是常驻告警，已经知道哪个工具在报错、正在处理时，
 * 它就一直占着首屏最好的位置。关闭状态按「当天 + 当前统计周期」记：
 * 跨天或换区间会重新出现，因为失败数本来就是这两个维度的读数。
 */
const props = withDefaults(
  defineProps<{
    /** 区间内接口请求失败数（HTTP ≥ 400） */
    apiCount?: number
    /** 失败最集中的接口，如「/api/v1/chat/fs/list 与 /api/v1/chat/fs/preview」 */
    apiSubjects?: string
    /** 区间内工具执行失败次数 */
    toolCount?: number
    /** 失败最集中的工具，如「sub_agent_call 与 Bash」 */
    toolSubjects?: string
    /** 统计区间（预设 key 或 A~B），参与关闭状态的记忆范围 */
    scope?: string
    /** 文案里的周期名（今日 / 本周 / 自定义区间），跟页面上的筛选保持一致 */
    periodLabel?: string
  }>(),
  {
    apiCount: 0,
    apiSubjects: '',
    toolCount: 0,
    toolSubjects: '',
    scope: 'today',
    periodLabel: '今日',
  },
)

const dismissed = ref(false)

const storageKey = computed(() => {
  // sv-SE 输出 YYYY-MM-DD，正好当日期前缀，且用的是本地时区
  const day = new Date().toLocaleDateString('sv-SE')
  return `ov:alert-dismissed:${day}:${props.scope}`
})

const readDismissed = () => {
  try {
    dismissed.value = localStorage.getItem(storageKey.value) === '1'
  } catch {
    // 隐私模式 / 配额满：存不下就当没关过，不能因此让页面报错
    dismissed.value = false
  }
}

onMounted(readDismissed)
watch(storageKey, readDismissed)

const dismiss = () => {
  dismissed.value = true
  try {
    localStorage.setItem(storageKey.value, '1')
  } catch {
    /* 存不下就只在本次会话里隐藏 */
  }
}
</script>
