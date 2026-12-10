<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useConfirm } from '@/composables/useConfirm'
import { useToast } from '../composables/useToast'
import { useUser } from '../composables/useUser'
import {
  getPlugin,
  listPluginCalls,
  listPlugins,
  probePlugin,
  updatePlugin,
  updatePluginCapabilities,
  type PluginCallLog,
  type PluginCapability,
  type PluginItem,
} from '../api/plugins'

const HTTP_METHODS = ['GET', 'POST', 'PUT', 'DELETE', 'PATCH'] as const

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()
const { confirm } = useConfirm()
const { hasPermission, userInfo } = useUser()

const canEdit = computed(
  () =>
    userInfo.value?.role === 'admin' ||
    hasPermission('element:plugin_management:edit'),
)

const loading = ref(false)
const items = ref<PluginItem[]>([])
const detail = ref<PluginItem | null>(null)
const activeTab = ref<'config' | 'capabilities' | 'calls'>('config')
const saving = ref(false)
const probing = ref(false)
const savingCaps = ref(false)

const form = reactive({
  enabled: false,
  base_url: '',
  app_key: '',
  corpid: '',
  app_secret: '',
})

const capDraft = ref<PluginCapability[]>([])
const editingCapIndex = ref<number | null>(null)
const capEditor = reactive({
  module: '',
  name: '',
  method: 'GET',
  path: '',
})

const calls = ref<PluginCallLog[]>([])
const callsTotal = ref(0)
const callsPage = ref(1)
const callsLoading = ref(false)
const callStatus = ref('')
const selectedCall = ref<PluginCallLog | null>(null)

const selectedKey = computed(() => {
  const raw = route.params.key
  return typeof raw === 'string' && raw ? raw : ''
})

const statusClass = (item: PluginItem) => {
  if (item.probe_failed) return 'bg-amber-50 text-amber-800 ring-amber-200'
  if (item.status === '已启用') return 'bg-emerald-50 text-emerald-800 ring-emerald-200'
  if (item.status === '已停用') return 'bg-slate-100 text-slate-600 ring-slate-200'
  return 'bg-orange-50 text-orange-800 ring-orange-200'
}

async function loadList() {
  loading.value = true
  try {
    const res = await listPlugins()
    items.value = Array.isArray(res?.items) ? res.items : Array.isArray(res) ? res : []
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '加载插件列表失败', 'error')
  } finally {
    loading.value = false
  }
}

function syncForm(item: PluginItem) {
  form.enabled = !!item.enabled
  form.base_url = item.base_url || ''
  form.app_key = item.app_key || ''
  form.corpid = item.corpid || ''
  form.app_secret = ''
}

function syncCapabilities(item: PluginItem) {
  capDraft.value = (item.capabilities || []).map((c) => ({ ...c }))
  editingCapIndex.value = null
  resetCapEditor()
}

function resetCapEditor() {
  capEditor.module = ''
  capEditor.name = ''
  capEditor.method = 'GET'
  capEditor.path = ''
}

function startEditCapability(index: number) {
  const row = capDraft.value[index]
  if (!row) return
  editingCapIndex.value = index
  capEditor.module = row.module
  capEditor.name = row.name
  capEditor.method = row.method || 'GET'
  capEditor.path = row.path
}

function cancelEditCapability() {
  editingCapIndex.value = null
  resetCapEditor()
}

function applyCapability() {
  const next: PluginCapability = {
    module: capEditor.module.trim(),
    name: capEditor.name.trim(),
    method: (capEditor.method || 'GET').toUpperCase(),
    path: capEditor.path.trim(),
  }
  if (!next.module || !next.name || !next.path) {
    showToast('请填齐模块、名称和路径', 'error')
    return
  }
  if (editingCapIndex.value === null) {
    capDraft.value = [...capDraft.value, next]
  } else {
    const copy = [...capDraft.value]
    copy[editingCapIndex.value] = next
    capDraft.value = copy
  }
  cancelEditCapability()
}

async function removeCapability(index: number) {
  if (!canEdit.value) return
  if (!(await confirm({ message: '确定删除这条能力？' }))) return
  capDraft.value = capDraft.value.filter((_, i) => i !== index)
  if (editingCapIndex.value === index) cancelEditCapability()
  else if (editingCapIndex.value !== null && editingCapIndex.value > index) {
    editingCapIndex.value -= 1
  }
}

async function saveCapabilities() {
  if (!selectedKey.value || !canEdit.value) return
  savingCaps.value = true
  try {
    const res = await updatePluginCapabilities(selectedKey.value, {
      capabilities: capDraft.value,
    })
    detail.value = res as PluginItem
    syncCapabilities(res as PluginItem)
    showToast('能力清单已保存', 'success')
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '保存能力失败', 'error')
  } finally {
    savingCaps.value = false
  }
}

async function resetCapabilities() {
  if (!selectedKey.value || !canEdit.value) return
  if (!(await confirm({ message: '恢复为插件默认能力清单？当前定制会清空。' }))) return
  savingCaps.value = true
  try {
    const res = await updatePluginCapabilities(selectedKey.value, {
      capabilities: [],
      reset: true,
    })
    detail.value = res as PluginItem
    syncCapabilities(res as PluginItem)
    showToast('已恢复默认能力', 'success')
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '恢复默认失败', 'error')
  } finally {
    savingCaps.value = false
  }
}

async function loadDetail(key: string) {
  loading.value = true
  try {
    const res = await getPlugin(key)
    detail.value = res as PluginItem
    syncForm(res as PluginItem)
    syncCapabilities(res as PluginItem)
    if (activeTab.value === 'calls') await loadCalls()
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '加载插件详情失败', 'error')
    detail.value = null
  } finally {
    loading.value = false
  }
}

async function loadCalls() {
  if (!selectedKey.value) return
  callsLoading.value = true
  try {
    const res = await listPluginCalls(selectedKey.value, {
      page: callsPage.value,
      page_size: 20,
      status: callStatus.value || undefined,
    })
    calls.value = Array.isArray(res?.items) ? res.items : []
    callsTotal.value = Number(res?.total || 0)
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '加载调用日志失败', 'error')
  } finally {
    callsLoading.value = false
  }
}

async function saveConfig() {
  if (!selectedKey.value || !canEdit.value) return
  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      enabled: form.enabled,
      base_url: form.base_url.trim(),
      app_key: form.app_key.trim(),
      corpid: form.corpid.trim(),
    }
    if (form.app_secret.trim()) payload.app_secret = form.app_secret.trim()
    const res = await updatePlugin(selectedKey.value, payload as any)
    detail.value = res as PluginItem
    syncForm(res as PluginItem)
    showToast('已保存', 'success')
    await loadList()
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '保存失败', 'error')
  } finally {
    saving.value = false
  }
}

async function runProbe() {
  if (!selectedKey.value || !canEdit.value) return
  probing.value = true
  try {
    const res = await probePlugin(selectedKey.value)
    if (res?.setting) {
      detail.value = res.setting as PluginItem
      syncForm(res.setting as PluginItem)
    }
    showToast(res?.message || (res?.ok ? '连接成功' : '连接失败'), res?.ok ? 'success' : 'error')
    await loadList()
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '测试连接失败', 'error')
  } finally {
    probing.value = false
  }
}

function openDetail(key: string) {
  router.push(`/dashboard/plugins/${encodeURIComponent(key)}`)
}

function backToList() {
  router.push('/dashboard/plugins')
}

watch(
  () => selectedKey.value,
  async (key) => {
    if (key) await loadDetail(key)
    else {
      detail.value = null
      await loadList()
    }
  },
)

watch(activeTab, async (tab) => {
  if (tab === 'calls' && selectedKey.value) await loadCalls()
})

watch(callStatus, async () => {
  callsPage.value = 1
  await loadCalls()
})

onMounted(async () => {
  if (selectedKey.value) await loadDetail(selectedKey.value)
  else await loadList()
})
</script>

<template>
  <div class="mx-auto max-w-6xl px-4 py-6 sm:px-6">
    <div class="mb-6 flex items-end justify-between gap-4">
      <div>
        <h1 class="text-xl font-semibold text-slate-900">插件管理</h1>
        <p class="mt-1 text-sm text-slate-500">配置内置插件、测试连接，并查看业务调用流水。</p>
      </div>
      <button
        v-if="selectedKey"
        type="button"
        class="rounded-lg px-3 py-1.5 text-sm text-slate-600 ring-1 ring-slate-200 transition hover:bg-slate-50"
        @click="backToList"
      >
        返回列表
      </button>
    </div>

    <!-- 列表 -->
    <div v-if="!selectedKey" class="space-y-3">
      <div v-if="loading" class="text-sm text-slate-500">加载中…</div>
      <div
        v-else-if="!items.length"
        class="rounded-xl border border-dashed border-slate-200 px-6 py-12 text-center text-sm text-slate-500"
      >
        暂无已注册插件
      </div>
      <button
        v-for="item in items"
        :key="item.key"
        type="button"
        class="flex w-full items-start justify-between gap-4 rounded-xl border border-slate-200 bg-white px-5 py-4 text-left transition hover:border-slate-300 hover:shadow-sm"
        @click="openDetail(item.key)"
      >
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-base font-medium text-slate-900">{{ item.display_name }}</span>
            <span
              class="rounded-full px-2 py-0.5 text-xs ring-1"
              :class="statusClass(item)"
            >
              {{ item.probe_failed ? '探测失败' : item.status }}
            </span>
          </div>
          <p class="mt-1 text-sm text-slate-500">{{ item.summary }}</p>
          <p v-if="item.env_fallback_hint" class="mt-1 text-xs text-amber-700">
            可用环境变量（建议迁入配置）
          </p>
        </div>
        <div class="shrink-0 text-right text-xs text-slate-400">
          <div>最近探测</div>
          <div class="mt-0.5 text-slate-600">{{ item.last_probe_at || '尚未探测' }}</div>
        </div>
      </button>
    </div>

    <!-- 详情 -->
    <div v-else>
      <div v-if="loading && !detail" class="text-sm text-slate-500">加载中…</div>
      <template v-else-if="detail">
        <div class="mb-4">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="text-lg font-semibold text-slate-900">{{ detail.display_name }}</h2>
            <span class="rounded-full px-2 py-0.5 text-xs ring-1" :class="statusClass(detail)">
              {{ detail.probe_failed ? '探测失败' : detail.status }}
            </span>
          </div>
          <p class="mt-1 text-sm text-slate-500">{{ detail.summary }}</p>
        </div>

        <div class="mb-4 flex gap-1 border-b border-slate-200">
          <button
            v-for="tab in [
              { id: 'config', label: '配置' },
              { id: 'capabilities', label: '能力' },
              { id: 'calls', label: '调用日志' },
            ]"
            :key="tab.id"
            type="button"
            class="px-3 py-2 text-sm transition"
            :class="
              activeTab === tab.id
                ? 'border-b-2 border-slate-900 font-medium text-slate-900'
                : 'text-slate-500 hover:text-slate-800'
            "
            @click="activeTab = tab.id as any"
          >
            {{ tab.label }}
          </button>
        </div>

        <!-- 配置 -->
        <div v-if="activeTab === 'config'" class="max-w-xl space-y-4">
          <label class="block text-sm">
            <span class="text-slate-700">OpenAPI 基址</span>
            <input
              v-model="form.base_url"
              :disabled="!canEdit"
              class="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm disabled:bg-slate-50"
              placeholder="http://oa.example.com/papi/openapi"
            />
          </label>
          <label class="block text-sm">
            <span class="text-slate-700">应用标识 app_key</span>
            <input
              v-model="form.app_key"
              :disabled="!canEdit"
              class="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm disabled:bg-slate-50"
            />
          </label>
          <label class="block text-sm">
            <span class="text-slate-700">应用密钥 app_secret</span>
            <input
              v-model="form.app_secret"
              type="password"
              autocomplete="new-password"
              :disabled="!canEdit"
              class="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm disabled:bg-slate-50"
              :placeholder="detail.secret_configured ? '已配置，留空则不修改' : '请输入应用密钥'"
            />
          </label>
          <label class="block text-sm">
            <span class="text-slate-700">公司 ID corpid</span>
            <input
              v-model="form.corpid"
              :disabled="!canEdit"
              class="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm disabled:bg-slate-50"
            />
          </label>
          <label class="flex items-center gap-2 text-sm text-slate-700">
            <input v-model="form.enabled" type="checkbox" :disabled="!canEdit" class="rounded border-slate-300" />
            启用插件
          </label>
          <p
            v-if="detail.last_probe_message"
            class="text-xs"
            :class="detail.last_probe_ok ? 'text-emerald-700' : 'text-rose-600'"
          >
            最近探测：{{ detail.last_probe_message }}
          </p>
          <div class="flex flex-wrap gap-2 pt-2">
            <button
              type="button"
              class="rounded-lg bg-slate-900 px-4 py-2 text-sm text-white transition hover:bg-slate-800 disabled:opacity-50"
              :disabled="!canEdit || saving"
              @click="saveConfig"
            >
              {{ saving ? '保存中…' : '保存' }}
            </button>
            <button
              type="button"
              class="rounded-lg px-4 py-2 text-sm text-slate-700 ring-1 ring-slate-200 transition hover:bg-slate-50 disabled:opacity-50"
              :disabled="!canEdit || probing"
              @click="runProbe"
            >
              {{ probing ? '测试中…' : '测试连接' }}
            </button>
          </div>
        </div>

        <!-- 能力 -->
        <div v-else-if="activeTab === 'capabilities'" class="space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="text-sm text-slate-500">
              {{
                detail.capabilities_customized
                  ? '当前为定制清单（已脱离默认）'
                  : '当前使用插件默认清单，保存后即变为定制'
              }}
            </p>
            <div class="flex flex-wrap gap-2">
              <button
                type="button"
                class="rounded-lg px-3 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200 transition hover:bg-slate-50 disabled:opacity-50"
                :disabled="!canEdit || savingCaps || !detail.capabilities_customized"
                @click="resetCapabilities"
              >
                恢复默认
              </button>
              <button
                type="button"
                class="rounded-lg bg-slate-900 px-3 py-1.5 text-sm text-white transition hover:bg-slate-800 disabled:opacity-50"
                :disabled="!canEdit || savingCaps"
                @click="saveCapabilities"
              >
                {{ savingCaps ? '保存中…' : '保存能力' }}
              </button>
            </div>
          </div>

          <div class="overflow-hidden rounded-xl border border-slate-200">
            <table class="min-w-full text-left text-sm">
              <thead class="bg-slate-50 text-slate-500">
                <tr>
                  <th class="px-3 py-2 font-medium">模块</th>
                  <th class="px-3 py-2 font-medium">名称</th>
                  <th class="px-3 py-2 font-medium">方法</th>
                  <th class="px-3 py-2 font-medium">路径</th>
                  <th v-if="canEdit" class="px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!capDraft.length">
                  <td
                    class="px-3 py-8 text-center text-slate-400"
                    :colspan="canEdit ? 5 : 4"
                  >
                    暂无能力，可在下方添加
                  </td>
                </tr>
                <tr
                  v-for="(cap, idx) in capDraft"
                  :key="`${cap.method}-${cap.path}-${idx}`"
                  class="border-t border-slate-100"
                  :class="editingCapIndex === idx ? 'bg-sky-50' : ''"
                >
                  <td class="px-3 py-2">{{ cap.module }}</td>
                  <td class="px-3 py-2">{{ cap.name }}</td>
                  <td class="px-3 py-2">{{ cap.method }}</td>
                  <td class="px-3 py-2 font-mono text-xs text-slate-600">{{ cap.path }}</td>
                  <td v-if="canEdit" class="px-3 py-2 whitespace-nowrap">
                    <button
                      type="button"
                      class="mr-2 text-sky-700 hover:underline"
                      @click="startEditCapability(idx)"
                    >
                      编辑
                    </button>
                    <button
                      type="button"
                      class="text-rose-600 hover:underline"
                      @click="removeCapability(idx)"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div
            v-if="canEdit"
            class="rounded-xl border border-slate-200 bg-slate-50/60 p-4"
          >
            <div class="mb-3 text-sm font-medium text-slate-800">
              {{ editingCapIndex === null ? '添加能力' : `编辑第 ${editingCapIndex + 1} 条` }}
            </div>
            <div class="grid gap-3 sm:grid-cols-2">
              <label class="block text-sm">
                <span class="text-slate-600">模块</span>
                <input
                  v-model="capEditor.module"
                  class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
                  placeholder="如 工作流程"
                />
              </label>
              <label class="block text-sm">
                <span class="text-slate-600">名称</span>
                <input
                  v-model="capEditor.name"
                  class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
                  placeholder="如 待办流程列表"
                />
              </label>
              <label class="block text-sm">
                <span class="text-slate-600">方法</span>
                <select
                  v-model="capEditor.method"
                  class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
                >
                  <option v-for="m in HTTP_METHODS" :key="m" :value="m">{{ m }}</option>
                </select>
              </label>
              <label class="block text-sm sm:col-span-2">
                <span class="text-slate-600">路径</span>
                <input
                  v-model="capEditor.path"
                  class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-sm"
                  placeholder="/api/workflow/..."
                />
              </label>
            </div>
            <div class="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                class="rounded-lg bg-slate-900 px-3 py-1.5 text-sm text-white hover:bg-slate-800"
                @click="applyCapability"
              >
                {{ editingCapIndex === null ? '添加到列表' : '更新本条' }}
              </button>
              <button
                v-if="editingCapIndex !== null"
                type="button"
                class="rounded-lg px-3 py-1.5 text-sm text-slate-600 ring-1 ring-slate-200"
                @click="cancelEditCapability"
              >
                取消编辑
              </button>
            </div>
          </div>
        </div>

        <!-- 调用日志 -->
        <div v-else class="space-y-3">
          <div class="flex flex-wrap items-center gap-2">
            <select
              v-model="callStatus"
              class="rounded-lg border border-slate-200 px-2 py-1.5 text-sm"
            >
              <option value="">全部结果</option>
              <option value="success">成功</option>
              <option value="error">失败</option>
            </select>
            <span class="text-xs text-slate-400">共 {{ callsTotal }} 条</span>
          </div>
          <div v-if="callsLoading" class="text-sm text-slate-500">加载日志…</div>
          <div v-else-if="!calls.length" class="rounded-xl border border-dashed border-slate-200 px-4 py-10 text-center text-sm text-slate-500">
            暂无调用记录
          </div>
          <div v-else class="overflow-hidden rounded-xl border border-slate-200">
            <table class="min-w-full text-left text-sm">
              <thead class="bg-slate-50 text-slate-500">
                <tr>
                  <th class="px-3 py-2 font-medium">功能模块</th>
                  <th class="px-3 py-2 font-medium">结果</th>
                  <th class="px-3 py-2 font-medium">操作人</th>
                  <th class="px-3 py-2 font-medium">操作时间</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in calls"
                  :key="row.id"
                  class="cursor-pointer border-t border-slate-100 hover:bg-slate-50"
                  @click="selectedCall = row"
                >
                  <td class="px-3 py-2 font-mono text-xs">{{ row.sys_module }}</td>
                  <td class="px-3 py-2">
                    <span
                      :class="
                        row.status === 'success' ? 'text-emerald-700' : 'text-rose-700'
                      "
                    >{{ row.status }}</span>
                  </td>
                  <td class="px-3 py-2">{{ row.operator_name }}</td>
                  <td class="px-3 py-2 text-slate-500">{{ row.created_at }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="flex gap-2">
            <button
              type="button"
              class="rounded-lg px-3 py-1.5 text-sm ring-1 ring-slate-200 disabled:opacity-40"
              :disabled="callsPage <= 1"
              @click="callsPage -= 1; loadCalls()"
            >
              上一页
            </button>
            <button
              type="button"
              class="rounded-lg px-3 py-1.5 text-sm ring-1 ring-slate-200 disabled:opacity-40"
              :disabled="callsPage * 20 >= callsTotal"
              @click="callsPage += 1; loadCalls()"
            >
              下一页
            </button>
          </div>
        </div>
      </template>
    </div>

    <!-- 报文抽屉 -->
    <div
      v-if="selectedCall"
      class="fixed inset-0 z-40 flex justify-end bg-slate-900/20"
      @click.self="selectedCall = null"
    >
      <aside class="flex h-full w-full max-w-xl flex-col bg-white shadow-xl">
        <div class="flex items-center justify-between border-b border-slate-200 px-4 py-3">
          <div>
            <div class="font-medium text-slate-900">{{ selectedCall.sys_module }}</div>
            <div class="text-xs text-slate-500">{{ selectedCall.created_at }} · {{ selectedCall.operator_name }}</div>
          </div>
          <button type="button" class="text-sm text-slate-500" @click="selectedCall = null">关闭</button>
        </div>
        <div class="flex-1 space-y-4 overflow-auto p-4 text-sm">
          <div>
            <div class="mb-1 text-xs font-medium text-slate-500">请求报文</div>
            <pre class="whitespace-pre-wrap break-all rounded-lg bg-slate-50 p-3 text-xs text-slate-800">{{ selectedCall.request_body || '（空）' }}</pre>
          </div>
          <div>
            <div class="mb-1 text-xs font-medium text-slate-500">返回报文</div>
            <pre class="whitespace-pre-wrap break-all rounded-lg bg-slate-50 p-3 text-xs text-slate-800">{{ selectedCall.response_body || '（空）' }}</pre>
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>
