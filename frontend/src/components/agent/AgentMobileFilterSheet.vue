<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

const props = defineProps<{
  open: boolean
  statusFilter: 'all' | 'enabled' | 'disabled'
  typeFilter: 'all' | 'GENERAL' | 'CHATBI' | 'KNOWLEDGE_BASE'
  engineFilter: 'all' | 'LOCAL' | 'RAGFLOW' | 'OPENCLAW'
  readinessFilter: 'all' | 'ready' | 'unready'
  sourceFilter: 'all' | 'system' | 'custom'
  ownerFilter: 'all' | 'orphan'
  teamLeadFilter: 'all' | 'yes' | 'no'
  subAgentFilter: 'all' | 'yes' | 'no'
  teamFilter: 'all' | string
  teamFilterOptions: Array<{ id: string; name: string }>
  filteredCount: number
  refreshing: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'reset'): void
  (e: 'refresh'): void
  (e: 'update:statusFilter', value: 'all' | 'enabled' | 'disabled'): void
  (e: 'update:typeFilter', value: 'all' | 'GENERAL' | 'CHATBI' | 'KNOWLEDGE_BASE'): void
  (e: 'update:engineFilter', value: 'all' | 'LOCAL' | 'RAGFLOW' | 'OPENCLAW'): void
  (e: 'update:readinessFilter', value: 'all' | 'ready' | 'unready'): void
  (e: 'update:sourceFilter', value: 'all' | 'system' | 'custom'): void
  (e: 'update:ownerFilter', value: 'all' | 'orphan'): void
  (e: 'update:teamLeadFilter', value: 'all' | 'yes' | 'no'): void
  (e: 'update:subAgentFilter', value: 'all' | 'yes' | 'no'): void
  (e: 'update:teamFilter', value: 'all' | string): void
}>()

const panelRef = ref<HTMLElement | null>(null)

watch(
  () => props.open,
  (val) => {
    if (val) {
      void nextTick(() => panelRef.value?.focus())
    }
  },
)

const selectValue = (event: Event) => (event.target as HTMLSelectElement).value
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-[100] flex items-end bg-slate-900/45 backdrop-blur-[1px] md:hidden"
      @click.self="emit('close')"
    >
      <div
        ref="panelRef"
        id="agent-mobile-filter-sheet-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="agent-mobile-filter-sheet-title"
        tabindex="-1"
        class="flex max-h-[84dvh] w-full flex-col overflow-hidden rounded-t-2xl bg-white shadow-2xl outline-none"
        @click.stop
      >
        <div class="shrink-0 border-b border-gray-100 px-4 pb-2.5 pt-2.5">
          <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300"></div>
          <div class="flex items-center justify-between gap-2">
            <div>
              <h3 id="agent-mobile-filter-sheet-title" class="text-sm font-bold text-gray-900">高级筛选</h3>
              <p class="text-[11px] text-gray-400">当前匹配 {{ filteredCount }} 个智能体</p>
            </div>
            <button
              type="button"
              class="rounded-lg bg-primary px-3.5 py-1.5 text-xs font-semibold text-white"
              @click="emit('close')"
            >
              完成
            </button>
          </div>
        </div>

        <div class="flex-1 space-y-3 overflow-y-auto overscroll-contain px-4 py-3.5">
          <div class="grid grid-cols-2 gap-2.5">
            <label class="block">
              <span class="mb-1 block text-[11px] font-semibold text-gray-500">状态</span>
              <select
                :value="statusFilter"
                class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                @change="emit('update:statusFilter', selectValue($event) as any)"
              >
                <option value="all">全部</option>
                <option value="enabled">已启用</option>
                <option value="disabled">已禁用</option>
              </select>
            </label>
            <label class="block">
              <span class="mb-1 block text-[11px] font-semibold text-gray-500">类型</span>
              <select
                :value="typeFilter"
                class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                @change="emit('update:typeFilter', selectValue($event) as any)"
              >
                <option value="all">全部</option>
                <option value="GENERAL">通用助手</option>
                <option value="CHATBI">ChatBI</option>
                <option value="KNOWLEDGE_BASE">知识库助手</option>
              </select>
            </label>
            <label class="block">
              <span class="mb-1 block text-[11px] font-semibold text-gray-500">引擎</span>
              <select
                :value="engineFilter"
                class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                @change="emit('update:engineFilter', selectValue($event) as any)"
              >
                <option value="all">全部</option>
                <option value="LOCAL">LOCAL</option>
                <option value="RAGFLOW">RAGFlow</option>
                <option value="OPENCLAW">OpenClaw</option>
              </select>
            </label>
            <label class="block">
              <span class="mb-1 block text-[11px] font-semibold text-gray-500">就绪度</span>
              <select
                :value="readinessFilter"
                class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                @change="emit('update:readinessFilter', selectValue($event) as any)"
              >
                <option value="all">全部</option>
                <option value="ready">已就绪</option>
                <option value="unready">待完善</option>
              </select>
            </label>
            <label class="block">
              <span class="mb-1 block text-[11px] font-semibold text-gray-500">来源</span>
              <select
                :value="sourceFilter"
                class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                @change="emit('update:sourceFilter', selectValue($event) as any)"
              >
                <option value="all">全部</option>
                <option value="system">系统级</option>
                <option value="custom">自定义</option>
              </select>
            </label>
            <label class="block">
              <span class="mb-1 block text-[11px] font-semibold text-gray-500">权属人</span>
              <select
                :value="ownerFilter"
                class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                @change="emit('update:ownerFilter', selectValue($event) as any)"
              >
                <option value="all">全部</option>
                <option value="orphan">权属人已停用</option>
              </select>
            </label>
          </div>

          <div class="border-t border-gray-100 pt-3">
            <div class="mb-2 text-[11px] font-bold text-primary-dark">团队</div>
            <div class="grid grid-cols-2 gap-2.5">
              <label class="block">
                <span class="mb-1 block text-[11px] font-semibold text-gray-500">专家团主专家</span>
                <select
                  :value="teamLeadFilter"
                  class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                  @change="emit('update:teamLeadFilter', selectValue($event) as any)"
                >
                  <option value="all">全部</option>
                  <option value="yes">只看团主专家</option>
                  <option value="no">排除团主专家</option>
                </select>
              </label>
              <label class="block">
                <span class="mb-1 block text-[11px] font-semibold text-gray-500">子专家</span>
                <select
                  :value="subAgentFilter"
                  class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                  @change="emit('update:subAgentFilter', selectValue($event) as any)"
                >
                  <option value="all">全部</option>
                  <option value="yes">只看子专家</option>
                  <option value="no">排除子专家</option>
                </select>
              </label>
              <label class="col-span-2 block">
                <span class="mb-1 block text-[11px] font-semibold text-gray-500">所属团</span>
                <select
                  :value="teamFilter"
                  class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-2 text-xs outline-none focus:border-primary"
                  @change="emit('update:teamFilter', selectValue($event))"
                >
                  <option value="all">全部</option>
                  <option v-for="team in teamFilterOptions" :key="team.id" :value="team.id">{{ team.name }}</option>
                </select>
              </label>
            </div>
            <p class="mt-2 text-[11px] leading-5 text-gray-400">
              子专家＝被某个专家团的调度范围纳入的智能体。两个条件都选「是」时结果为空。
            </p>
          </div>
        </div>

        <div class="grid shrink-0 grid-cols-2 gap-2 border-t border-gray-100 bg-gray-50 px-4 pt-2.5 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <button
            type="button"
            class="rounded-lg border border-gray-200 bg-white py-2 text-xs font-semibold text-gray-600"
            @click="emit('reset')"
          >
            重置筛选
          </button>
          <button
            type="button"
            class="inline-flex items-center justify-center gap-1.5 rounded-lg border border-gray-200 bg-white py-2 text-xs font-semibold text-gray-700 disabled:opacity-50"
            :disabled="refreshing"
            @click="emit('refresh')"
          >
            <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': refreshing }" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
            </svg>
            {{ refreshing ? '刷新中…' : '刷新列表' }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
