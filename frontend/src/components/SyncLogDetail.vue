<template>
  <div v-if="loading" class="text-[11px] text-gray-400">加载明细…</div>
  <div v-else-if="error" class="text-[11px] text-rose-600">{{ error }}</div>
  <div v-else-if="detail" class="space-y-2 text-[11px] leading-relaxed">
    <!-- 整体失败 -->
    <p v-if="detail.error_summary" class="text-rose-700">
      <span class="font-semibold">失败原因：</span>{{ detail.error_summary }}
    </p>

    <!-- 逐人失败 -->
    <div v-if="failures.length">
      <p class="font-semibold text-rose-700">失败 {{ failures.length }} 人：</p>
      <ul class="mt-1 max-h-40 space-y-0.5 overflow-y-auto pl-4">
        <li v-for="(f, i) in failures" :key="i" class="text-rose-700">
          <code class="rounded border border-rose-200 bg-white px-1 font-mono text-[10.5px]">{{ f.user_name || '(未映射)' }}</code>
          <span class="mx-1 font-semibold">{{ f.reason }}</span>
          <span v-if="f.detail" class="text-rose-500">— {{ f.detail }}</span>
        </li>
      </ul>
    </div>

    <!-- 跳过原因分组 -->
    <div v-if="skippedEntries.length">
      <p class="font-semibold text-gray-600">跳过 {{ totalSkipped }} 人（按原因）：</p>
      <div class="mt-1 flex flex-wrap gap-1.5">
        <span
          v-for="[reason, count] in skippedEntries"
          :key="reason"
          class="rounded border border-gray-200 bg-white px-1.5 py-0.5 text-[10.5px] text-gray-600"
        >{{ skipLabel(reason) }} <b>{{ count }}</b></span>
      </div>
    </div>

    <!-- 配置层面的提醒 -->
    <div v-if="warnings.length" class="space-y-1">
      <p
        v-for="w in warnings"
        :key="w.code"
        class="rounded border-l-[3px] border-amber-400 bg-amber-50 px-2 py-1 text-[11px] text-amber-800"
      >{{ w.message }}</p>
    </div>

    <!-- 目录截断：超出上限的部分既不在 failures 也不在 skipped，必须单独说明 -->
    <p
      v-if="detail?.detail?.truncated"
      class="rounded border-l-[3px] border-rose-400 bg-rose-50 px-2 py-1 text-[11px] text-rose-700"
    >
      本次同步目录返回达到单次拉取上限，超出部分未处理 —— 请缩小用户过滤器或根 DN 后重试。
    </p>

    <!-- 部门挂靠（第三方同步专有） -->
    <p v-if="deptText" class="text-gray-500">{{ deptText }}</p>

    <p v-if="isEmpty" class="text-gray-400">这次同步没有需要展开的明细。</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import axios from '../utils/axios'

/**
 * 单条同步记录的展开明细。
 *
 * 明细单独一个接口取：列表页不解析 `detail_json`，一次同步几百个失败时
 * 列表响应会被撑爆，而绝大多数记录用户根本不会点开。
 */
interface FailureItem {
  user_name: string
  reason: string
  detail: string
}
interface WarnItem {
  code: string
  message: string
}

const props = defineProps<{ logId: number }>()

const loading = ref(true)
const error = ref('')
const detail = ref<Record<string, any> | null>(null)

const failures = computed<FailureItem[]>(() =>
  Array.isArray(detail.value?.detail?.failures) ? detail.value!.detail.failures : [],
)
const warnings = computed<WarnItem[]>(() =>
  Array.isArray(detail.value?.detail?.warnings) ? detail.value!.detail.warnings : [],
)
const skippedEntries = computed<[string, number][]>(() => {
  const map = detail.value?.detail?.skipped_by_reason
  if (!map || typeof map !== 'object') return []
  return Object.entries(map as Record<string, number>).sort((a, b) => b[1] - a[1])
})
const totalSkipped = computed(() => skippedEntries.value.reduce((sum, [, n]) => sum + n, 0))

const SKIP_LABELS: Record<string, string> = {
  already_exists: '已存在',
  no_change: '无变化',
  not_in_directory: '不在目录里',
  protected: '保护账号',
  disabled: '已禁用不复活',
}
const skipLabel = (reason: string) => SKIP_LABELS[reason] || reason

const deptText = computed(() => {
  const d = detail.value?.detail
  if (!d) return ''
  const linked = Number(d.dept_linked || 0)
  const skipped = Number(d.dept_skipped || 0)
  if (!linked && !skipped) return ''
  return `部门挂靠：成功 ${linked} 个，跳过 ${skipped} 个`
})

const isEmpty = computed(
  () => !failures.value.length && !skippedEntries.value.length && !warnings.value.length
    && !detail.value?.error_summary && !deptText.value
    && !detail.value?.detail?.truncated,
)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await axios.get(`/api/portal/management/sync-logs/${props.logId}`)
    detail.value = res.data?.data || null
  } catch (e: any) {
    error.value =
      (typeof e?.response?.data?.detail === 'string' && e.response.data.detail) || '加载明细失败'
  } finally {
    loading.value = false
  }
}

watch(() => props.logId, load, { immediate: true })
</script>
