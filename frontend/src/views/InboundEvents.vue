<script setup lang="ts">
/**
 * 兼容旧入口：统一跳到事件中心工作台「入站事件」Tab。
 * 列表 / 详情 / 重放逻辑已合入 EventSources.vue。
 */
import { onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

onMounted(() => {
  const query: Record<string, string> = { tab: 'inbound' }
  const sourceKey = String(route.query.source_key || '').trim()
  const status = String(route.query.status || '').trim()
  if (sourceKey) query.source_key = sourceKey
  if (status) query.status = status
  void router.replace({ path: '/dashboard/event-sources', query })
})
</script>

<template>
  <div class="flex min-h-[40vh] items-center justify-center text-sm text-gray-400">
    正在打开事件中心…
  </div>
</template>
