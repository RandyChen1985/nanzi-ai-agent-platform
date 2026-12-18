<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { AIModel, AIModelReference } from '../../api/model'

const props = withDefaults(defineProps<{
  open: boolean
  model: AIModel | null
  references: AIModelReference[]
  loading?: boolean
  error?: string
}>(), {
  loading: false,
  error: '',
})

const emit = defineEmits<{
  close: []
}>()

// 与后端口径一致：草稿 / 已发布计入，已归档仅作历史（仅兜底过滤，后端已排除归档）。
const visibleReferences = computed(() => props.references.filter((reference) =>
  reference.kind !== 'agent_version'
  || String(reference.version_status || 'DRAFT').toUpperCase() !== 'ARCHIVED'
))
const systemReferences = computed(() => visibleReferences.value.filter((reference) => reference.kind === 'system_config'))
const agentReferences = computed(() => visibleReferences.value.filter((reference) => reference.kind === 'agent_version'))
const roleReferences = computed(() => visibleReferences.value.filter((reference) => reference.kind === 'role_whitelist'))
const userReferences = computed(() => visibleReferences.value.filter((reference) => reference.kind === 'user_whitelist'))
const whitelistReferences = computed(() => [...roleReferences.value, ...userReferences.value])

const statusLabels: Record<string, string> = {
  DRAFT: '草稿',
  PUBLISHED: '已发布',
  ARCHIVED: '已归档',
}

const statusClass = (status?: string) => {
  if (status === 'PUBLISHED') return 'bg-green-50 text-green-700'
  if (status === 'ARCHIVED') return 'bg-gray-100 text-gray-500'
  return 'bg-amber-50 text-amber-700'
}

type UsageSectionKey = 'all' | 'sys' | 'agent' | 'perm'

const bodyRef = ref<HTMLElement | null>(null)
const collapsedSections = ref<Record<string, boolean>>({})

const isSectionCollapsed = (key: string) => collapsedSections.value[key] === true

const setSectionCollapsed = (key: string, collapsed: boolean) => {
  if (isSectionCollapsed(key) === collapsed) return
  collapsedSections.value = { ...collapsedSections.value, [key]: collapsed }
}

const toggleSection = (key: string) => setSectionCollapsed(key, !isSectionCollapsed(key))

const scrollToSection = async (key: UsageSectionKey) => {
  const mainEl = bodyRef.value
  if (!mainEl) return
  if (key === 'all') {
    mainEl.scrollTo({ top: 0, behavior: 'smooth' })
    return
  }
  // 目标分组处于折叠状态时先展开，再滚动定位
  setSectionCollapsed(key, false)
  await nextTick()
  const target = mainEl.querySelector<HTMLElement>(`#model-usage-section-${key}`)
  if (!target) return
  const offset =
    target.getBoundingClientRect().top - mainEl.getBoundingClientRect().top + mainEl.scrollTop - 12
  mainEl.scrollTo({ top: Math.max(0, offset), behavior: 'smooth' })
}

// 切换模型时重置折叠状态并回到顶部，避免上一个模型的折叠/滚动位置带到新模型
watch(() => props.model?.id, () => {
  collapsedSections.value = {}
  nextTick(() => bodyRef.value?.scrollTo({ top: 0 }))
})
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-[70]"
    role="dialog"
    aria-modal="true"
    aria-labelledby="model-usage-title"
    @click.self="emit('close')"
  >
    <div class="absolute inset-0 bg-slate-950/35 backdrop-blur-[1px]" @click="emit('close')"></div>
    <aside class="absolute right-0 top-0 flex h-full w-full max-w-xl flex-col bg-white shadow-2xl">
      <header class="shrink-0 border-b border-slate-200 px-5 py-4">
        <div class="flex items-start justify-between gap-4">
          <div class="min-w-0">
            <p class="text-xs font-medium uppercase tracking-wide text-primary">模型使用关系中心</p>
            <h2 id="model-usage-title" class="mt-1 truncate text-lg font-semibold text-slate-900">
              {{ model?.name || '模型' }}
            </h2>
            <p class="mt-1 truncate font-mono text-xs text-slate-500" :title="model?.model_id">
              {{ model?.model_id }}
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-full p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭模型使用关系"
            title="关闭"
            @click="emit('close')"
          >
            <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <button
            type="button"
            class="rounded-lg bg-slate-50 px-3 py-2 text-left transition hover:ring-1 hover:ring-slate-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
            :class="visibleReferences.length ? '' : 'opacity-60'"
            title="回到顶部"
            @click="scrollToSection('all')"
          >
            <span class="block text-xs text-slate-500">全部关系</span>
            <span class="mt-1 block text-lg font-semibold text-slate-900">{{ visibleReferences.length }}</span>
          </button>
          <button
            type="button"
            class="rounded-lg bg-primary/5 px-3 py-2 text-left transition hover:ring-1 hover:ring-primary/40 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
            :class="agentReferences.length ? '' : 'opacity-60'"
            title="跳转到智能体版本"
            @click="scrollToSection('agent')"
          >
            <span class="block text-xs text-primary">智能体版本</span>
            <span class="mt-1 block text-lg font-semibold text-primary-dark">{{ agentReferences.length }}</span>
          </button>
          <button
            type="button"
            class="rounded-lg bg-amber-50 px-3 py-2 text-left transition hover:ring-1 hover:ring-amber-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
            :class="systemReferences.length ? '' : 'opacity-60'"
            title="跳转到系统配置"
            @click="scrollToSection('sys')"
          >
            <span class="block text-xs text-amber-700">系统配置</span>
            <span class="mt-1 block text-lg font-semibold text-amber-800">{{ systemReferences.length }}</span>
          </button>
          <button
            type="button"
            class="rounded-lg bg-cyan-50 px-3 py-2 text-left transition hover:ring-1 hover:ring-cyan-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
            :class="whitelistReferences.length ? '' : 'opacity-60'"
            title="跳转到角色/用户白名单"
            @click="scrollToSection('perm')"
          >
            <span class="block text-xs text-cyan-700">角色/用户白名单</span>
            <span class="mt-1 block text-lg font-semibold text-cyan-800">{{ whitelistReferences.length }}</span>
          </button>
        </div>
      </header>

      <main ref="bodyRef" class="min-h-0 flex-1 overflow-y-auto px-5 py-5">
        <div v-if="loading" class="flex min-h-48 items-center justify-center text-sm text-slate-500">
          正在读取使用关系…
        </div>
        <div v-else-if="error" class="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {{ error }}
        </div>
        <div v-else-if="visibleReferences.length === 0" class="flex min-h-48 flex-col items-center justify-center text-center">
          <div class="flex h-12 w-12 items-center justify-center rounded-full bg-slate-100 text-slate-400">
            <svg class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
          </div>
          <p class="mt-3 text-sm font-medium text-slate-700">当前没有发现配置引用</p>
          <p class="mt-1 text-xs text-slate-500">该模型暂未被系统默认配置、智能体版本或角色/用户白名单使用。</p>
        </div>
        <div v-else class="space-y-6">
          <section v-if="systemReferences.length" id="model-usage-section-sys">
            <div class="mb-2 flex items-center justify-between gap-3">
              <button
                type="button"
                class="group flex min-w-0 flex-1 items-start gap-1.5 rounded text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                :aria-expanded="!isSectionCollapsed('sys')"
                @click="toggleSection('sys')"
              >
                <svg
                  class="mt-0.5 h-4 w-4 shrink-0 text-slate-400 transition-transform group-hover:text-slate-600"
                  :class="!isSectionCollapsed('sys') ? 'rotate-90' : ''"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                </svg>
                <span class="min-w-0">
                  <span class="block text-sm font-semibold text-slate-900">系统配置</span>
                </span>
              </button>
              <span class="shrink-0 text-xs text-slate-400">{{ systemReferences.length }} 项</span>
            </div>
            <div v-show="!isSectionCollapsed('sys')" class="space-y-2">
              <div
                v-for="reference in systemReferences"
                :key="`${reference.kind}-${reference.key}`"
                class="rounded-lg border border-slate-200 bg-white px-3 py-3"
              >
                <p class="text-sm font-medium text-slate-800">{{ reference.label }}</p>
                <p class="mt-1 break-all font-mono text-xs text-slate-500">{{ reference.detail }}</p>
              </div>
            </div>
          </section>

          <section v-if="agentReferences.length" id="model-usage-section-agent">
            <div class="mb-2 flex items-center justify-between gap-3">
              <button
                type="button"
                class="group flex min-w-0 flex-1 items-start gap-1.5 rounded text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                :aria-expanded="!isSectionCollapsed('agent')"
                @click="toggleSection('agent')"
              >
                <svg
                  class="mt-0.5 h-4 w-4 shrink-0 text-slate-400 transition-transform group-hover:text-slate-600"
                  :class="!isSectionCollapsed('agent') ? 'rotate-90' : ''"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                </svg>
                <span class="min-w-0">
                  <span class="block text-sm font-semibold text-slate-900">智能体版本</span>
                  <span class="mt-0.5 block text-xs text-slate-400">显示已发布和草稿版本，已归档版本不计入</span>
                </span>
              </button>
              <span class="shrink-0 text-xs text-slate-400">{{ agentReferences.length }} 项</span>
            </div>
            <div v-show="!isSectionCollapsed('agent')" class="space-y-2">
              <div
                v-for="reference in agentReferences"
                :key="`${reference.version_id || reference.label}-${reference.detail}`"
                class="rounded-lg border border-slate-200 bg-white px-3 py-3"
              >
                <div class="flex items-start justify-between gap-3">
                  <p class="min-w-0 truncate text-sm font-medium text-slate-800" :title="reference.label">
                    {{ reference.label }}
                  </p>
                  <span
                    v-if="reference.version_status"
                    class="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium"
                    :class="statusClass(reference.version_status)"
                  >
                    {{ statusLabels[reference.version_status] || reference.version_status }}
                  </span>
                </div>
                <div class="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                  <span class="rounded-full bg-primary/5 px-2 py-0.5 text-primary-dark">{{ reference.detail }}</span>
                  <span v-if="reference.agent_enabled === false" class="rounded-full bg-red-50 px-2 py-0.5 text-red-700">智能体已停用</span>
                  <span v-if="reference.version_id" class="font-mono text-slate-400">{{ reference.version_id }}</span>
                </div>
              </div>
            </div>
          </section>

          <section v-if="whitelistReferences.length" id="model-usage-section-perm">
            <div class="mb-2 flex items-center justify-between gap-3">
              <button
                type="button"
                class="group flex min-w-0 flex-1 items-start gap-1.5 rounded text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                :aria-expanded="!isSectionCollapsed('perm')"
                @click="toggleSection('perm')"
              >
                <svg
                  class="mt-0.5 h-4 w-4 shrink-0 text-slate-400 transition-transform group-hover:text-slate-600"
                  :class="!isSectionCollapsed('perm') ? 'rotate-90' : ''"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                </svg>
                <span class="min-w-0">
                  <span class="block text-sm font-semibold text-slate-900">角色 / 用户白名单</span>
                  <span class="mt-0.5 block text-xs text-slate-400">限定聊天可手动切换的模型范围，未配置 = 不限制</span>
                </span>
              </button>
              <span class="shrink-0 text-xs text-slate-400">{{ whitelistReferences.length }} 项</span>
            </div>
            <div v-show="!isSectionCollapsed('perm')" class="mb-3 rounded-lg border border-cyan-100 bg-cyan-50 px-3 py-2 text-[11.5px] leading-5 text-cyan-800">
              未配置白名单 = 不限制；一旦角色或用户在「可用模型」里勾选了白名单，成员/用户只能在白名单（角色与用户直配取并集）内手动切换聊天模型。智能体版本自带的默认模型与管理员不受此限制。
            </div>

            <div v-if="roleReferences.length && !isSectionCollapsed('perm')" class="space-y-2">
              <div class="flex items-center justify-between">
                <h4 class="text-xs font-semibold text-slate-700">角色白名单</h4>
                <span class="text-xs text-slate-400">{{ roleReferences.length }} 个角色</span>
              </div>
              <div
                v-for="reference in roleReferences"
                :key="`role-${reference.role_id || reference.key}`"
                class="rounded-lg border border-slate-200 bg-white px-3 py-3"
              >
                <div class="flex items-start justify-between gap-3">
                  <div class="flex min-w-0 items-center gap-2.5">
                    <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-cyan-100 bg-cyan-50 text-xs font-semibold text-cyan-700">
                      {{ (reference.role_name || reference.label || '角').slice(0, 1) }}
                    </span>
                    <div class="min-w-0">
                      <p class="truncate text-sm font-medium text-slate-800" :title="reference.role_name || reference.label">
                        {{ reference.role_name || reference.label }}
                      </p>
                      <div class="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                        <span v-if="reference.role_code" class="font-mono">{{ reference.role_code }}</span>
                        <span v-if="typeof reference.member_count === 'number'">{{ reference.member_count }} 名成员</span>
                        <span v-if="typeof reference.whitelist_model_count === 'number'">白名单共 {{ reference.whitelist_model_count }} 个模型</span>
                      </div>
                    </div>
                  </div>
                  <span class="shrink-0 rounded-full border border-cyan-100 bg-cyan-50 px-2 py-0.5 text-[11px] font-medium text-cyan-700">限定可切换</span>
                </div>
              </div>
            </div>

            <div v-if="userReferences.length && !isSectionCollapsed('perm')" class="mt-4 space-y-2">
              <div class="flex items-center justify-between">
                <h4 class="text-xs font-semibold text-slate-700">用户直配</h4>
                <span class="text-xs text-slate-400">{{ userReferences.length }} 个用户</span>
              </div>
              <div
                v-for="reference in userReferences"
                :key="`user-${reference.user_id || reference.key}`"
                class="rounded-lg border border-slate-200 bg-white px-3 py-3"
              >
                <div class="flex items-start justify-between gap-3">
                  <div class="flex min-w-0 items-center gap-2.5">
                    <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-violet-100 bg-violet-50 text-xs font-semibold text-violet-700">
                      {{ (reference.display_name || reference.username || '用').slice(0, 1) }}
                    </span>
                    <div class="min-w-0">
                      <p class="truncate text-sm font-medium text-slate-800" :title="reference.display_name || reference.label">
                        {{ reference.display_name || reference.label }}
                      </p>
                      <div class="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                        <span v-if="reference.username" class="font-mono">@{{ reference.username }}</span>
                        <span v-if="reference.dept_name">{{ reference.dept_name }}</span>
                      </div>
                    </div>
                  </div>
                  <span class="shrink-0 rounded-full border border-violet-100 bg-violet-50 px-2 py-0.5 text-[11px] font-medium text-violet-700">用户直配</span>
                </div>
              </div>
            </div>
          </section>
        </div>
      </main>

      <footer class="shrink-0 border-t border-slate-200 bg-slate-50 px-5 py-3 text-xs leading-5 text-slate-500">
        禁用或删除模型后，上述配置与白名单仍会保留引用，但运行时将无法调用该模型；白名单内的该模型也会从聊天候选消失。请先切换相关配置。
      </footer>
    </aside>
  </div>
</template>
