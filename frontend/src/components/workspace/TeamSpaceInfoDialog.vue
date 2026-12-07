<!--
  团队空间属性详情：归属 / 时间 / 统计 / 全空间授权汇总。

  为什么单独一屏而不是塞进授权抽屉：授权抽屉回答「**这个目录**谁能做什么」，
  属性面板回答「**这个空间**是谁建的、占了多少、一共给了谁什么」。
  两个问题的层次不同，合成一屏会让「在根上授权」和「看全局名单」互相干扰。

  只读：所有修改入口都在别处（行菜单的「授权」「编辑」）。这里放编辑按钮等于
  在同一个浮层里做两件事，用户分不清保存的是哪一份。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[130] bg-slate-900/34" @click="requestClose" />
    <aside
      v-if="open"
      class="fixed right-0 top-0 z-[131] flex h-full w-[min(520px,94vw)] flex-col bg-white shadow-2xl dark:bg-gray-900"
      role="dialog"
      aria-modal="true"
      aria-label="团队空间属性"
    >
      <header class="flex items-start justify-between gap-2 border-b border-gray-200 px-4 py-3 dark:border-gray-700">
        <div class="min-w-0">
          <h3 class="truncate text-sm font-bold text-gray-900 dark:text-gray-100">
            属性 · {{ spaceName }}
          </h3>
          <p class="mt-0.5 truncate text-[11px] text-gray-400">
            目录名 {{ overview?.slug || '—' }} · 只读信息，修改请用空间菜单
          </p>
        </div>
        <button
          type="button"
          class="shrink-0 rounded-md p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
          title="关闭"
          aria-label="关闭"
          :disabled="statusSubmitting"
          @click="requestClose"
        >✕</button>
      </header>

      <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        <p v-if="loading" class="py-10 text-center text-xs text-gray-400">正在读取空间信息…</p>
        <div v-else-if="error" class="py-10 text-center text-xs">
          <p class="text-rose-500">{{ error }}</p>
          <button
            type="button"
            class="mt-2 text-primary hover:underline"
            @click="load"
          >重试</button>
        </div>

        <template v-else-if="overview">
          <!-- 统计 -->
          <section>
            <h4 class="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-gray-400">概览</h4>
            <div class="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <div
                v-for="stat in statCards"
                :key="stat.key"
                class="rounded-xl border border-gray-100 px-2.5 py-2 dark:border-gray-800"
              >
                <p class="text-[10px] text-gray-400">{{ stat.label }}</p>
                <p class="mt-0.5 truncate text-sm font-bold text-gray-800 dark:text-gray-100">{{ stat.value }}</p>
              </div>
            </div>
            <p v-if="overview.stats.truncated" class="mt-1.5 text-[10px] text-amber-600 dark:text-amber-400">
              文件较多，已扫描前 {{ SCAN_LIMIT }} 项，实际数字会更大。
            </p>
          </section>

          <!-- 归属与时间 -->
          <section class="mt-4">
            <h4 class="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-gray-400">归属</h4>
            <dl class="rounded-xl border border-gray-100 px-3 py-2 text-[12px] dark:border-gray-800">
              <div class="flex items-start justify-between gap-3 py-1">
                <dt class="shrink-0 text-gray-400">所有者</dt>
                <dd class="min-w-0 text-right text-gray-800 dark:text-gray-100">
                  {{ overview.owner_user_name || (!overview.owner_user_id ? '未指派（无主）' : `已删除账号 #${overview.owner_user_id}`) }}
                </dd>
              </div>
              <div v-if="overview.description" class="flex items-start justify-between gap-3 py-1">
                <dt class="shrink-0 text-gray-400">描述</dt>
                <dd class="min-w-0 text-right text-gray-800 dark:text-gray-100">{{ overview.description }}</dd>
              </div>
              <div class="flex items-start justify-between gap-3 py-1">
                <dt class="shrink-0 text-gray-400">创建时间</dt>
                <dd class="min-w-0 text-right text-gray-800 dark:text-gray-100">{{ formatMoment(overview.created_at) }}</dd>
              </div>
              <div class="flex items-start justify-between gap-3 py-1">
                <dt class="shrink-0 text-gray-400">最近更新</dt>
                <dd class="min-w-0 text-right text-gray-800 dark:text-gray-100">{{ formatMoment(overview.updated_at) }}</dd>
              </div>
              <div class="flex items-start justify-between gap-3 py-1">
                <dt class="shrink-0 text-gray-400">状态</dt>
                <dd class="flex min-w-0 items-center justify-end gap-1.5 text-right">
                  <span
                    class="rounded-full border px-1.5 py-px text-[10px] font-semibold"
                    :class="overview.status === 1
                      ? 'border-emerald-200 text-emerald-600 dark:border-emerald-800 dark:text-emerald-400'
                      : 'border-amber-200 text-amber-700 dark:border-amber-700 dark:text-amber-400'"
                  >{{ overview.status === 1 ? '启用中' : '已停用' }}</span>
                  <!-- 停用/启用只给能管理这个空间的人：它是「把空间从所有人视野里摘掉」的
                       治理动作，普通成员既不该看见也不该能点（后端同样只放行 owner/admin）。 -->
                  <button
                    v-if="canManage"
                    type="button"
                    class="rounded-md border border-gray-300 px-1.5 py-0.5 text-[10.5px] font-semibold text-primary transition-colors hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-600"
                    :disabled="statusSubmitting"
                    @click="toggleStatus"
                  >{{ statusSubmitting ? '处理中…' : overview.status === 1 ? '停用' : '启用' }}</button>
                </dd>
              </div>
              <p
                v-if="overview.status !== 1"
                class="py-1 text-[11px] leading-relaxed text-amber-600 dark:text-amber-400"
              >
                空间已停用：成员列不出、搜不到、直接拼路径也会被拒；资料完整保留，启用后立即恢复。
              </p>
              <p v-if="actionError" class="py-1 text-[11px] text-rose-600 dark:text-rose-400">{{ actionError }}</p>
            </dl>
          </section>

          <!-- 授权汇总 -->
          <section class="mt-4">
            <h4 class="mb-1.5 flex items-center justify-between text-[11px] font-bold uppercase tracking-wide text-gray-400">
              <span>授权名单</span>
              <span class="font-normal normal-case tracking-normal text-gray-400">
                {{ overview.grants.length }} 条 · {{ overview.stats.grant_targets }} 个对象
              </span>
            </h4>
            <p
              v-if="!overview.grants.length"
              class="rounded-xl border border-dashed border-gray-200 px-3 py-4 text-center text-[11px] text-gray-400 dark:border-gray-700"
            >
              还没有任何授权：除所有者外，没人能访问这个空间。
            </p>
            <ul v-else class="space-y-1">
              <li
                v-for="(row, index) in groupedGrants"
                :key="`${row.target_type}_${row.target_id}_${index}`"
                class="rounded-xl border border-gray-100 px-3 py-2 dark:border-gray-800"
              >
                <div class="flex items-center gap-2">
                  <span
                    class="shrink-0 rounded px-1 py-px text-[9px] font-semibold"
                    :class="TARGET_CLASS[row.target_type]"
                  >{{ TARGET_LABEL[row.target_type] }}</span>
                  <span class="min-w-0 flex-1 truncate text-[12px] font-medium text-gray-800 dark:text-gray-100">
                    {{ row.target_name || `已失效对象 #${row.target_id}` }}
                  </span>
                  <span
                    class="shrink-0 rounded-full border px-1.5 py-px text-[9px] font-normal"
                    :class="row.permission === 'write'
                      ? 'border-primary/25 text-primary/80'
                      : 'border-gray-300 text-gray-500'"
                  >{{ row.permission === 'write' ? '可编辑' : '只读' }}</span>
                </div>
                <!-- 一条授权可能覆盖多个目录且权限各不相同：逐条列出目录与各自真实权限，
                     避免汇总成最高权限后把只读目录误展示为可编辑 -->
                <ul class="mt-1 space-y-0.5 pl-1">
                  <li
                    v-for="(scope, scopeIndex) in row.scopes"
                    :key="scopeIndex"
                    class="flex items-center justify-between gap-2 text-[10.5px] text-gray-400"
                    :title="`${scope.rel_path || '空间根'}${scope.include_children ? '（含下级目录）' : ''} · ${scope.permission === 'write' ? '可编辑' : '只读'}`"
                  >
                    <span class="min-w-0 truncate">
                      · {{ scope.rel_path || '空间根' }}{{ scope.include_children ? '（含下级）' : '' }}
                    </span>
                    <span
                      class="shrink-0 rounded-full border px-1.5 py-px text-[9px] font-normal"
                      :class="scope.permission === 'write'
                        ? 'border-primary/25 text-primary/80'
                        : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
                    >{{ scope.permission === 'write' ? '可编辑' : '只读' }}</span>
                  </li>
                </ul>
              </li>
            </ul>
          </section>
        </template>
      </div>
    </aside>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { fetchSpaceOverview, updateTeamSpace, type SpaceOverview } from '@/api/fsTeam'
import { useConfirm } from '@/composables/useConfirm'

/** 与后端 `MAX_OVERVIEW_SCAN_ENTRIES` 保持一致的展示口径。 */
const SCAN_LIMIT = 20000

const TARGET_LABEL: Record<string, string> = { user: '成员', dept: '部门', role: '角色' }
const TARGET_CLASS: Record<string, string> = {
  user: 'bg-primary/10 text-primary dark:bg-primary/20',
  dept: 'bg-sky-100 text-sky-700 dark:bg-sky-900/40 dark:text-sky-300',
  role: 'bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300',
}

const props = defineProps<{
  open: boolean
  spaceId: string
  spaceName: string
  /** 能否管理该空间（后端 `can_manage` = owner 或平台管理员）。决定是否显示停用/启用。 */
  canManage?: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  /** 空间状态已变更：页面据此重拉 `GET /team-spaces`（左栏徽标与移动端面板要跟着变）。 */
  (e: 'changed'): void
}>()

const overview = ref<SpaceOverview | null>(null)
const loading = ref(false)
const error = ref('')
/** 停用/启用失败的落地提示：留在面板里，别让用户以为已经生效。 */
const actionError = ref('')
const statusSubmitting = ref(false)
let loadSeq = 0

const load = async () => {
  const seq = ++loadSeq
  const targetSpaceId = props.spaceId
  if (!props.open || !targetSpaceId) {
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    const result = await fetchSpaceOverview(targetSpaceId)
    if (seq !== loadSeq) return
    overview.value = result
  } catch (e) {
    if (seq !== loadSeq) return
    console.error('Failed to load space overview:', e)
    error.value = '读取空间信息失败，请重试'
    overview.value = null
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const { state: confirmState, confirm } = useConfirm()

function requestClose(): void {
  if (statusSubmitting.value) return
  emit('close')
}

function onKeydown(event: KeyboardEvent): void {
  if (!props.open || event.key !== 'Escape') return
  if (confirmState.open) return
  event.preventDefault()
  event.stopImmediatePropagation()
  if (statusSubmitting.value) return
  requestClose()
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown, true)
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown, true)
  loadSeq += 1
})

/**
 * 停用 / 启用空间。
 *
 * 两个要点：
 * 1. **停用前必须用页面内确认框**（`useConfirm`，不是原生 `confirm`——内嵌 WebView
 *    里可能被拦），并说明「所有人立刻不可见、资料保留」：这是治理动作，误点一下
 *    整个团队就看不到资料了；
 * 2. 切换成功后回读一次 overview 再 `emit('changed')`：状态徽标与页面左栏都由服务端
 *    数据驱动，前端不自己翻转本地布尔值。
 */
async function toggleStatus(): Promise<void> {
  const current = overview.value?.status
  const targetSpaceId = props.spaceId
  const targetSpaceName = props.spaceName
  if (statusSubmitting.value || !targetSpaceId || current === undefined || current === null) return
  const next: 0 | 1 = current === 1 ? 0 : 1
  if (next === 0) {
    const confirmed = await confirm({
      title: '停用这个团队空间？',
      message:
        `停用后「${targetSpaceName}」对所有人立刻不可见（成员列不出、搜不到、直接拼路径 403）。\n`
        + '资料会完整保留，重新启用后立即恢复。',
      confirmText: '停用空间',
      cancelText: '取消',
      danger: true,
    })
    if (!confirmed) return
  }
  statusSubmitting.value = true
  actionError.value = ''
  try {
    await updateTeamSpace(targetSpaceId, { status: next })
    if (props.open && props.spaceId === targetSpaceId) {
      await load()
    }
    emit('changed')
  } catch (err: any) {
    if (props.spaceId === targetSpaceId) {
      actionError.value = err?.response?.data?.detail || '状态切换失败，请稍后重试'
    }
  } finally {
    statusSubmitting.value = false
  }
}

watch(
  () => [props.open, props.spaceId] as const,
  ([open]) => {
    if (open) {
      overview.value = null
      actionError.value = ''
      void load()
    } else {
      loadSeq += 1
      loading.value = false
    }
  },
  { immediate: true },
)

const formatBytes = (bytes: number): string => {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`
}

const formatMoment = (value?: string | null): string => {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

const statCards = computed(() => {
  const stats = overview.value?.stats
  if (!stats) return []
  return [
    { key: 'files', label: '文件', value: String(stats.files) },
    { key: 'dirs', label: '文件夹', value: String(stats.dirs) },
    { key: 'usage', label: '占用', value: formatBytes(stats.usage_bytes) },
    { key: 'targets', label: '授权对象', value: String(stats.grant_targets) },
  ]
})

/**
 * 把逐条授权按「对象」聚合成一行。
 *
 * 后端返回的是 `(对象, 目录)` 明细（那是事实）；直接逐条渲染的话，同一个人被授了
 * 5 个目录就会出现 5 行同名，用户看不出「这个人整体能干什么」。
 */
const groupedGrants = computed(() => {
  const groups = new Map<string, {
    target_type: string
    target_id: number
    target_name?: string | null
    permission: 'read' | 'write'
    scopes: { rel_path: string; include_children: boolean; permission: 'read' | 'write' }[]
  }>()
  for (const grant of overview.value?.grants ?? []) {
    const key = `${grant.target_type}_${grant.target_id}`
    const existing = groups.get(key)
    if (!existing) {
      groups.set(key, {
        target_type: grant.target_type,
        target_id: grant.target_id,
        target_name: grant.target_name,
        permission: grant.permission,
        scopes: [{ rel_path: grant.rel_path, include_children: grant.include_children, permission: grant.permission }],
      })
      continue
    }
    // 同一对象多目录授权时汇总徽标取最宽，但每条 scope 仍保留自身真实权限
    if (grant.permission === 'write') existing.permission = 'write'
    existing.scopes.push({ rel_path: grant.rel_path, include_children: grant.include_children, permission: grant.permission })
  }
  return [...groups.values()]
})
</script>
