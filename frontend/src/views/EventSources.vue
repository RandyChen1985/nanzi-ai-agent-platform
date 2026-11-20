<script setup lang="ts">
/**
 * 事件中心 · 来源列表（专业模式）。
 * 登记 / 启停；详情页做映射、试投、路由与密钥。
 */
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { eventIngressApi, type EventSource } from '../api/eventIngress'
import { useToast } from '../composables/useToast'

const router = useRouter()
const { showToast } = useToast()

const loading = ref(false)
const sources = ref<EventSource[]>([])
const showCreate = ref(false)
const creating = ref(false)
const form = ref({
  source_key: '',
  name: '',
  description: '',
  verify_header: 'x-signature',
  enabled: true,
})

async function loadSources() {
  loading.value = true
  try {
    const data = await eventIngressApi.listSources()
    sources.value = data.items || []
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '加载事件来源失败', 'error')
  } finally {
    loading.value = false
  }
}

async function createSource() {
  const key = form.value.source_key.trim()
  const name = form.value.name.trim()
  if (!key || !name) {
    showToast('请填写来源标识与名称', 'error')
    return
  }
  creating.value = true
  try {
    const created = await eventIngressApi.createSource({
      source_key: key,
      name,
      description: form.value.description.trim() || undefined,
      verify_header: form.value.verify_header.trim() || 'x-signature',
      enabled: form.value.enabled,
    })
    showToast('已创建事件来源', 'success')
    showCreate.value = false
    form.value = {
      source_key: '',
      name: '',
      description: '',
      verify_header: 'x-signature',
      enabled: true,
    }
    await loadSources()
    router.push(`/dashboard/event-sources/${created.id}`)
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '创建失败', 'error')
  } finally {
    creating.value = false
  }
}

async function toggleEnabled(row: EventSource) {
  try {
    await eventIngressApi.updateSource(row.id, { enabled: !row.enabled })
    showToast(row.enabled ? '已停用' : '已启用', 'success')
    await loadSources()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '更新失败', 'error')
  }
}

onMounted(loadSources)
</script>

<template>
  <div class="space-y-5">
    <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <h1 class="text-2xl font-semibold text-gray-900">事件中心</h1>
        <p class="mt-1 text-sm text-gray-500">
          登记企业 Webhook 来源，配置确定性映射后异步派发到智能体。
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <router-link
          to="/dashboard/inbound-events"
          class="inline-flex items-center rounded-md border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
        >
          入站事件
        </router-link>
        <button
          type="button"
          class="inline-flex items-center rounded-md bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700"
          @click="showCreate = true"
        >
          新建来源
        </button>
      </div>
    </div>

    <div class="overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm">
      <table class="min-w-full divide-y divide-gray-200">
        <thead class="bg-gray-50">
          <tr>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">名称</th>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">来源标识</th>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">验签头</th>
            <th class="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">状态</th>
            <th class="px-4 py-3 text-right text-xs font-semibold uppercase tracking-wider text-gray-500">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-gray-200 bg-white">
          <tr v-if="loading">
            <td colspan="5" class="px-4 py-10 text-center text-sm text-gray-500">加载中…</td>
          </tr>
          <tr v-else-if="!sources.length">
            <td colspan="5" class="px-4 py-10 text-center text-sm text-gray-500">暂无事件来源，点击「新建来源」开始。</td>
          </tr>
          <tr
            v-for="row in sources"
            :key="row.id"
            class="hover:bg-gray-50"
          >
            <td class="px-4 py-3 text-sm font-medium text-gray-900">
              <router-link :to="`/dashboard/event-sources/${row.id}`" class="text-blue-600 hover:text-blue-800">
                {{ row.name }}
              </router-link>
            </td>
            <td class="px-4 py-3 font-mono text-sm text-gray-700">{{ row.source_key }}</td>
            <td class="px-4 py-3 font-mono text-xs text-gray-600">{{ row.verify_header }}</td>
            <td class="px-4 py-3 text-sm">
              <span
                class="inline-flex rounded-full px-2 py-0.5 text-xs font-medium"
                :class="row.enabled ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-600'"
              >
                {{ row.enabled ? '启用' : '停用' }}
              </span>
            </td>
            <td class="px-4 py-3 text-right text-sm">
              <button
                type="button"
                class="mr-3 text-blue-600 hover:text-blue-800"
                @click="router.push(`/dashboard/event-sources/${row.id}`)"
              >
                配置
              </button>
              <button
                type="button"
                class="text-gray-600 hover:text-gray-900"
                @click="toggleEnabled(row)"
              >
                {{ row.enabled ? '停用' : '启用' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div
      v-if="showCreate"
      class="fixed inset-0 z-40 flex items-center justify-center bg-gray-900/40 p-4"
      @click.self="showCreate = false"
    >
      <div class="w-full max-w-lg rounded-lg bg-white shadow-xl">
        <div class="border-b border-gray-200 px-5 py-4">
          <h2 class="text-lg font-medium text-gray-900">新建事件来源</h2>
        </div>
        <div class="space-y-4 px-5 py-4">
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700">来源标识 source_key</label>
            <input
              v-model="form.source_key"
              type="text"
              placeholder="如 erp-orders"
              class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
            />
            <p class="mt-1 text-xs text-gray-500">写入 ingest URL，创建后勿轻易改名。</p>
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700">显示名称</label>
            <input
              v-model="form.name"
              type="text"
              class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700">说明</label>
            <textarea
              v-model="form.description"
              rows="2"
              class="w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
            />
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium text-gray-700">验签头</label>
            <input
              v-model="form.verify_header"
              type="text"
              class="w-full rounded-md border border-gray-300 px-3 py-2 font-mono text-sm focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
            />
          </div>
          <label class="flex items-center gap-2 text-sm text-gray-700">
            <input v-model="form.enabled" type="checkbox" class="rounded border-gray-300 text-blue-600" />
            创建后立即启用
          </label>
        </div>
        <div class="flex justify-end gap-2 border-t border-gray-200 bg-gray-50 px-5 py-3">
          <button
            type="button"
            class="rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-700 hover:bg-gray-50"
            @click="showCreate = false"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-md bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            :disabled="creating"
            @click="createSource"
          >
            {{ creating ? '创建中…' : '创建' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
