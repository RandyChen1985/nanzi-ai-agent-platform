<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Modal from '../components/Modal.vue'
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
  updatePluginOpenPermissions,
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
const activeTab = ref<'config' | 'capabilities' | 'open_permissions' | 'calls'>(
  'config',
)
const saving = ref(false)
const probing = ref(false)
const savingCaps = ref(false)
const savingPerms = ref(false)

const form = reactive({
  enabled: false,
  base_url: '',
  app_key: '',
  corpid: '',
  app_secret: '',
})

const capDraft = ref<PluginCapability[]>([])
const editingCapIndex = ref<number | null>(null)
const capEditorOpen = ref(false)
const capEditor = reactive({
  module: '',
  name: '',
  method: 'GET',
  path: '',
})
const capEditorTitle = computed(() =>
  editingCapIndex.value === null ? '添加能力' : '编辑能力',
)

const permDraft = ref<PluginCapability[]>([])
const editingPermIndex = ref<number | null>(null)
const permEditorOpen = ref(false)
const permEditor = reactive({
  module: '',
  name: '',
  method: 'GET',
  path: '',
})
const permEditorTitle = computed(() =>
  editingPermIndex.value === null ? '添加开放权限' : '编辑开放权限',
)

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
  cancelEditCapability()
}

function syncOpenPermissions(item: PluginItem) {
  permDraft.value = (item.open_permissions || []).map((c) => ({ ...c }))
  cancelEditPermission()
}

function resetCapEditor() {
  capEditor.module = ''
  capEditor.name = ''
  capEditor.method = 'GET'
  capEditor.path = ''
}

async function focusCapEditor() {
  await nextTick()
  const focusEl = document.querySelector<HTMLInputElement>(
    '[data-cap-editor-modal] input, [data-cap-editor-modal] select',
  )
  focusEl?.focus()
}

function startAddCapability() {
  if (!canEdit.value) return
  editingCapIndex.value = null
  resetCapEditor()
  capEditorOpen.value = true
  void focusCapEditor()
}

async function startEditCapability(index: number) {
  const row = capDraft.value[index]
  if (!row) return
  editingCapIndex.value = index
  capEditor.module = row.module
  capEditor.name = row.name
  capEditor.method = row.method || 'GET'
  capEditor.path = row.path
  capEditorOpen.value = true
  await focusCapEditor()
}

function cancelEditCapability() {
  capEditorOpen.value = false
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

function resetPermEditor() {
  permEditor.module = ''
  permEditor.name = ''
  permEditor.method = 'GET'
  permEditor.path = ''
}

async function focusPermEditor() {
  await nextTick()
  const focusEl = document.querySelector<HTMLInputElement>(
    '[data-perm-editor-modal] input, [data-perm-editor-modal] select',
  )
  focusEl?.focus()
}

function startAddPermission() {
  if (!canEdit.value) return
  editingPermIndex.value = null
  resetPermEditor()
  permEditorOpen.value = true
  void focusPermEditor()
}

async function startEditPermission(index: number) {
  const row = permDraft.value[index]
  if (!row) return
  editingPermIndex.value = index
  permEditor.module = row.module
  permEditor.name = row.name
  permEditor.method = row.method || 'GET'
  permEditor.path = row.path
  permEditorOpen.value = true
  await focusPermEditor()
}

function cancelEditPermission() {
  permEditorOpen.value = false
  editingPermIndex.value = null
  resetPermEditor()
}

function applyPermission() {
  const next: PluginCapability = {
    module: permEditor.module.trim(),
    name: permEditor.name.trim(),
    method: (permEditor.method || 'GET').toUpperCase(),
    path: permEditor.path.trim(),
  }
  if (!next.module || !next.name || !next.path) {
    showToast('请填齐模块、名称和路径', 'error')
    return
  }
  if (editingPermIndex.value === null) {
    permDraft.value = [...permDraft.value, next]
  } else {
    const copy = [...permDraft.value]
    copy[editingPermIndex.value] = next
    permDraft.value = copy
  }
  cancelEditPermission()
}

async function removePermission(index: number) {
  if (!canEdit.value) return
  if (!(await confirm({ message: '确定删除这条开放权限？' }))) return
  permDraft.value = permDraft.value.filter((_, i) => i !== index)
  if (editingPermIndex.value === index) cancelEditPermission()
  else if (editingPermIndex.value !== null && editingPermIndex.value > index) {
    editingPermIndex.value -= 1
  }
}

async function saveOpenPermissions() {
  if (!selectedKey.value || !canEdit.value) return
  savingPerms.value = true
  try {
    const res = await updatePluginOpenPermissions(selectedKey.value, {
      open_permissions: permDraft.value,
    })
    detail.value = res as PluginItem
    syncOpenPermissions(res as PluginItem)
    showToast('开放权限清单已保存', 'success')
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '保存开放权限失败', 'error')
  } finally {
    savingPerms.value = false
  }
}

async function resetOpenPermissions() {
  if (!selectedKey.value || !canEdit.value) return
  if (
    !(await confirm({
      message: '恢复为插件默认开放权限清单？当前定制会清空。',
    }))
  )
    return
  savingPerms.value = true
  try {
    const res = await updatePluginOpenPermissions(selectedKey.value, {
      open_permissions: [],
      reset: true,
    })
    detail.value = res as PluginItem
    syncOpenPermissions(res as PluginItem)
    showToast('已恢复默认开放权限', 'success')
  } catch (err: any) {
    showToast(err?.response?.data?.detail || '恢复默认失败', 'error')
  } finally {
    savingPerms.value = false
  }
}

async function loadDetail(key: string) {
  loading.value = true
  try {
    const res = await getPlugin(key)
    detail.value = res as PluginItem
    syncForm(res as PluginItem)
    syncCapabilities(res as PluginItem)
    syncOpenPermissions(res as PluginItem)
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
              { id: 'open_permissions', label: '开放权限' },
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
            <div
              v-if="canEdit"
              class="flex flex-nowrap items-center gap-2"
              data-cap-toolbar
            >
              <button
                type="button"
                class="shrink-0 rounded-lg px-3 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200 transition hover:bg-slate-50 disabled:opacity-50"
                :disabled="savingCaps || !detail.capabilities_customized"
                @click="resetCapabilities"
              >
                恢复默认
              </button>
              <button
                type="button"
                class="shrink-0 rounded-lg bg-slate-900 px-3 py-1.5 text-sm text-white transition hover:bg-slate-800 disabled:opacity-50"
                :disabled="savingCaps"
                @click="saveCapabilities"
              >
                {{ savingCaps ? '保存中…' : '保存能力' }}
              </button>
              <button
                type="button"
                class="shrink-0 rounded-lg px-3 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200 transition hover:bg-slate-50"
                @click="startAddCapability"
              >
                添加能力
              </button>
            </div>
          </div>

          <div
            class="overflow-x-auto rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900"
            data-cap-table
          >
            <table class="w-full min-w-[52rem] table-fixed text-left text-sm">
              <thead class="bg-slate-50 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                <tr>
                  <th class="w-24 px-3 py-2 font-medium">模块</th>
                  <th class="w-36 px-3 py-2 font-medium">名称</th>
                  <th class="w-20 px-3 py-2 font-medium">方法</th>
                  <th class="px-3 py-2 font-medium">路径</th>
                  <th v-if="canEdit" class="w-24 px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody class="text-slate-800 dark:text-slate-100">
                <tr v-if="!capDraft.length">
                  <td
                    class="px-3 py-8 text-center text-slate-400 dark:text-slate-500"
                    :colspan="canEdit ? 5 : 4"
                  >
                    暂无能力，点击「添加能力」写入
                  </td>
                </tr>
                <tr
                  v-for="(cap, idx) in capDraft"
                  :key="`cap-${idx}`"
                  class="border-t border-slate-100 dark:border-slate-700"
                  :class="editingCapIndex === idx && capEditorOpen ? 'bg-sky-50 dark:bg-sky-950/40' : ''"
                >
                  <td class="px-3 py-2 whitespace-nowrap">{{ cap.module }}</td>
                  <td class="px-3 py-2 whitespace-nowrap">{{ cap.name }}</td>
                  <td class="px-3 py-2 whitespace-nowrap font-medium">{{ cap.method }}</td>
                  <td
                    class="px-3 py-2 font-mono text-xs break-all text-slate-600 dark:text-slate-300"
                    :title="cap.path"
                  >{{ cap.path }}</td>
                  <td v-if="canEdit" class="px-3 py-2 whitespace-nowrap">
                    <button
                      type="button"
                      class="mr-2 text-sky-700 hover:underline dark:text-sky-400"
                      @click="startEditCapability(idx)"
                    >
                      编辑
                    </button>
                    <button
                      type="button"
                      class="text-rose-600 hover:underline dark:text-rose-400"
                      @click="removeCapability(idx)"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- 开放权限 -->
        <div v-else-if="activeTab === 'open_permissions'" class="space-y-4">
          <p class="text-sm text-slate-500">
            以下接口需在泛微开放平台对当前应用授权；与「能力」清单相互独立。
          </p>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="text-sm text-slate-500">
              {{
                detail.open_permissions_customized
                  ? '当前为定制清单（已脱离默认）'
                  : '当前使用插件默认清单，保存后即变为定制'
              }}
            </p>
            <div
              v-if="canEdit"
              class="flex flex-nowrap items-center gap-2"
              data-perm-toolbar
            >
              <button
                type="button"
                class="shrink-0 rounded-lg px-3 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200 transition hover:bg-slate-50 disabled:opacity-50"
                :disabled="savingPerms || !detail.open_permissions_customized"
                @click="resetOpenPermissions"
              >
                恢复默认
              </button>
              <button
                type="button"
                class="shrink-0 rounded-lg bg-slate-900 px-3 py-1.5 text-sm text-white transition hover:bg-slate-800 disabled:opacity-50"
                :disabled="savingPerms"
                @click="saveOpenPermissions"
              >
                {{ savingPerms ? '保存中…' : '保存开放权限' }}
              </button>
              <button
                type="button"
                class="shrink-0 rounded-lg px-3 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200 transition hover:bg-slate-50"
                @click="startAddPermission"
              >
                添加开放权限
              </button>
            </div>
          </div>

          <div
            class="overflow-x-auto rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900"
            data-perm-table
          >
            <table class="w-full min-w-[52rem] table-fixed text-left text-sm">
              <thead class="bg-slate-50 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                <tr>
                  <th class="w-24 px-3 py-2 font-medium">模块</th>
                  <th class="w-36 px-3 py-2 font-medium">名称</th>
                  <th class="w-20 px-3 py-2 font-medium">方法</th>
                  <th class="px-3 py-2 font-medium">路径</th>
                  <th v-if="canEdit" class="w-24 px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody class="text-slate-800 dark:text-slate-100">
                <tr v-if="!permDraft.length">
                  <td
                    class="px-3 py-8 text-center text-slate-400 dark:text-slate-500"
                    :colspan="canEdit ? 5 : 4"
                  >
                    暂无开放权限，点击「添加开放权限」写入
                  </td>
                </tr>
                <tr
                  v-for="(perm, idx) in permDraft"
                  :key="`perm-${idx}`"
                  class="border-t border-slate-100 dark:border-slate-700"
                  :class="editingPermIndex === idx && permEditorOpen ? 'bg-sky-50 dark:bg-sky-950/40' : ''"
                >
                  <td class="px-3 py-2 whitespace-nowrap">{{ perm.module }}</td>
                  <td class="px-3 py-2 whitespace-nowrap">{{ perm.name }}</td>
                  <td class="px-3 py-2 whitespace-nowrap font-medium">{{ perm.method }}</td>
                  <td
                    class="px-3 py-2 font-mono text-xs break-all text-slate-600 dark:text-slate-300"
                    :title="perm.path"
                  >{{ perm.path }}</td>
                  <td v-if="canEdit" class="px-3 py-2 whitespace-nowrap">
                    <button
                      type="button"
                      class="mr-2 text-sky-700 hover:underline dark:text-sky-400"
                      @click="startEditPermission(idx)"
                    >
                      编辑
                    </button>
                    <button
                      type="button"
                      class="text-rose-600 hover:underline dark:text-rose-400"
                      @click="removePermission(idx)"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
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

    <Modal
      mobile-sheet
      :show="capEditorOpen"
      :title="capEditorTitle"
      size="max-w-2xl"
      @close="cancelEditCapability"
    >
      <div data-cap-editor-modal class="grid gap-3 sm:grid-cols-2">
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
            @keyup.enter="applyCapability"
          />
        </label>
      </div>
      <template #footer>
        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="rounded-lg px-3 py-1.5 text-sm text-slate-600 ring-1 ring-slate-200 transition hover:bg-slate-50"
            @click="cancelEditCapability"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-lg bg-slate-900 px-3 py-1.5 text-sm text-white transition hover:bg-slate-800"
            @click="applyCapability"
          >
            {{ editingCapIndex === null ? '添加到列表' : '更新本条' }}
          </button>
        </div>
      </template>
    </Modal>

    <Modal
      mobile-sheet
      :show="permEditorOpen"
      :title="permEditorTitle"
      size="max-w-2xl"
      @close="cancelEditPermission"
    >
      <div data-perm-editor-modal class="grid gap-3 sm:grid-cols-2">
        <label class="block text-sm">
          <span class="text-slate-600">模块</span>
          <input
            v-model="permEditor.module"
            class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
            placeholder="如 工作流程"
          />
        </label>
        <label class="block text-sm">
          <span class="text-slate-600">名称</span>
          <input
            v-model="permEditor.name"
            class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
            placeholder="如 待办流程列表"
          />
        </label>
        <label class="block text-sm">
          <span class="text-slate-600">方法</span>
          <select
            v-model="permEditor.method"
            class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
          >
            <option v-for="m in HTTP_METHODS" :key="m" :value="m">{{ m }}</option>
          </select>
        </label>
        <label class="block text-sm sm:col-span-2">
          <span class="text-slate-600">路径</span>
          <input
            v-model="permEditor.path"
            class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-sm"
            placeholder="/api/workflow/..."
            @keyup.enter="applyPermission"
          />
        </label>
      </div>
      <template #footer>
        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="rounded-lg px-3 py-1.5 text-sm text-slate-600 ring-1 ring-slate-200 transition hover:bg-slate-50"
            @click="cancelEditPermission"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-lg bg-slate-900 px-3 py-1.5 text-sm text-white transition hover:bg-slate-800"
            @click="applyPermission"
          >
            {{ editingPermIndex === null ? '添加到列表' : '更新本条' }}
          </button>
        </div>
      </template>
    </Modal>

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
