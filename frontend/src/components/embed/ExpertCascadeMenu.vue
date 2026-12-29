<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { agentOwnAvatarUrl } from '@/utils/agentAvatar'
import { getAgentModelIssueBadge } from '@/utils/agentModelIssue'

type FilterCategory = 'all' | 'starred' | 'team' | 'system' | 'custom'

const STARRED_STORAGE_KEY = 'nanzi_expert_starred_ids'
const AUTO_FOCUS_ID = '__AUTO__'

const props = withDefaults(
  defineProps<{
    routingMode?: string
    expertAgentId?: string
    allowedAgents?: any[]
    isLoadingAgents?: boolean
    compact?: boolean
    /** 移动端底部抽屉内铺满宽度 */
    fullWidth?: boolean
    /** 桌面侧栏浮层：高度铺满左侧加号菜单，上下对齐 */
    fillHeight?: boolean
  }>(),
  {
    routingMode: 'auto',
    expertAgentId: '',
    allowedAgents: () => [],
    isLoadingAgents: false,
    compact: false,
    fullWidth: false,
    fillHeight: false,
  },
)

const emit = defineEmits<{
  (e: 'select-auto'): void
  (e: 'select-expert', agentId: string): void
  (e: 'refresh'): void
  (e: 'close'): void
}>()

const menuRootRef = ref<HTMLElement | null>(null)
const searchInputRef = ref<HTMLInputElement | null>(null)
const listContainerRef = ref<HTMLElement | null>(null)

const activeCategory = ref<FilterCategory>('all')
const expertSearchQuery = ref('')
const focusedId = ref<string>(AUTO_FOCUS_ID)

const loadStarredIds = (): string[] => {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(STARRED_STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string' && !!id) : []
  } catch {
    return []
  }
}

const saveStarredIds = (ids: string[]) => {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(STARRED_STORAGE_KEY, JSON.stringify(ids))
  } catch {
    // 忽略无痕模式或配额异常
  }
}

const starredIds = ref<string[]>(loadStarredIds())

const isExpertMode = (routingMode?: string, expertAgentId?: string) =>
  routingMode === 'expert' && !!expertAgentId

const isMainAgent = (agent: any) => {
  if (!agent) return false
  if (typeof agent === 'string') return agent === 'sys-agent-chat' || agent === 'main'
  return (
    agent.id === 'sys-agent-chat' ||
    ['main', 'assistant', 'general-chat'].includes(String(agent.name || '').trim().toLowerCase())
  )
}

// 三个基础分类保持互斥：团主专家一律归「专家团」，不再重复计入系统 / 自定义，
// 保证三个分类的计数之和始终与总专家数一致。
const systemAgents = computed(() => {
  const sys = (props.allowedAgents || []).filter(
    (agent) => (agent.is_system || isMainAgent(agent)) && !agent.is_expert_team_lead,
  )
  return [...sys].sort((a, b) => {
    const aMain = isMainAgent(a) ? 1 : 0
    const bMain = isMainAgent(b) ? 1 : 0
    if (aMain !== bMain) return bMain - aMain
    return (b.sort_order || 0) - (a.sort_order || 0)
  })
})

const customAgents = computed(() => {
  return (props.allowedAgents || [])
    .filter((agent) => !agent.is_system && !isMainAgent(agent) && !agent.is_expert_team_lead)
    .sort((a, b) => (b.sort_order || 0) - (a.sort_order || 0))
})

const expertTeams = computed(() => {
  return (props.allowedAgents || [])
    .filter((agent) => !isMainAgent(agent) && agent.is_expert_team_lead === true)
    .sort((a, b) => (b.sort_order || 0) - (a.sort_order || 0))
})

const allOrderedAgents = computed(() => [
  ...systemAgents.value,
  ...expertTeams.value,
  ...customAgents.value,
])

const agentIndexById = computed(() => {
  const map = new Map<string, any>()
  for (const agent of props.allowedAgents || []) {
    if (agent?.id) map.set(String(agent.id), agent)
    if (agent?.name) map.set(String(agent.name), agent)
  }
  return map
})

const starredIdSet = computed(() => new Set(starredIds.value))

const starredAgents = computed(() =>
  allOrderedAgents.value.filter((agent) => starredIdSet.value.has(String(agent.id))),
)

const isStarred = (agentId: string) => starredIdSet.value.has(String(agentId))

const toggleStar = (agentId: string) => {
  const id = String(agentId)
  if (!id) return
  if (starredIdSet.value.has(id)) {
    starredIds.value = starredIds.value.filter((item) => item !== id)
  } else {
    starredIds.value = [id, ...starredIds.value]
  }
  saveStarredIds(starredIds.value)
  if (activeCategory.value === 'starred' && starredAgents.value.length === 0) {
    activeCategory.value = 'all'
  }
}

/** 根据后端下发的 team_member_ids 从当前可用列表反查成员显示名 */
const resolveTeamMemberNames = (agent: any): string[] => {
  if (!agent?.is_expert_team_lead || !Array.isArray(agent.team_member_ids)) return []
  const names: string[] = []
  for (const memberId of agent.team_member_ids) {
    const matched = agentIndexById.value.get(String(memberId))
    if (matched?.display_name) {
      names.push(String(matched.display_name))
    }
  }
  return names
}

/** 团主专家的简明副标题 */
const teamSubtitle = (agent: any): string => {
  const name = String(agent.team_name || '').trim()
  if (!name) return ''
  const count = agent.team_member_count
  if (count === null || count === undefined) return `${name} · 全部可用子专家`
  if (count === 0) return `${name} · 暂无子专家`
  return `${name} · ${count} 位子专家`
}

const matchesQuery = (agent: any, query: string): boolean => {
  if (!query) return true
  const q = query.toLowerCase()
  const memberNames = resolveTeamMemberNames(agent).join(' ')
  const capabilities = Array.isArray(agent.capabilities) ? agent.capabilities.join(' ') : ''
  const teamIntro = agent.team_profile && typeof agent.team_profile === 'object' ? agent.team_profile.intro || '' : ''
  const haystack = [
    agent.name,
    agent.display_name,
    agent.description,
    agent.group_name,
    agent.team_name,
    teamIntro,
    capabilities,
    memberNames,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()
  return haystack.includes(q)
}

const trimmedQuery = computed(() => expertSearchQuery.value.trim())

/** 有搜索词且不在「★ 常用」内时，处于跨全部分类全局搜索态 */
const isGlobalSearchMode = computed(() => Boolean(trimmedQuery.value && activeCategory.value !== 'starred'))

/** 胶囊条的视觉高亮分类：跨分类搜索时高亮「全部」，避免停在旧子分类造成认知错位 */
const highlightedCategory = computed<FilterCategory>(() =>
  isGlobalSearchMode.value ? 'all' : activeCategory.value,
)

/**
 * 列表数据源：
 * - 无搜索词：严格按当前胶囊分类展示；
 * - 有搜索词：除「★ 常用」外自动跨全部分类检索，避免用户不记得专家归属哪一类而搜空。
 */
const displayedAgents = computed(() => {
  const q = trimmedQuery.value
  if (q) {
    const pool = activeCategory.value === 'starred' ? starredAgents.value : allOrderedAgents.value
    return pool.filter((agent) => matchesQuery(agent, q))
  }
  if (activeCategory.value === 'starred') return starredAgents.value
  if (activeCategory.value === 'team') return expertTeams.value
  if (activeCategory.value === 'system') return systemAgents.value
  if (activeCategory.value === 'custom') return customAgents.value
  return allOrderedAgents.value
})

/** 智能委派作为顶层路由模式：无搜索词时跨分类常驻置顶，有搜索词时按关键词命中显示 */
const shouldShowAutoRow = computed(() => {
  const q = trimmedQuery.value.toLowerCase()
  if (!q) return true
  return '智能委派自动委派自动路由主助手auto'.includes(q)
})

/** 键盘可导航 ID 序列（智能委派 + 当前展示专家） */
const navigableIds = computed<string[]>(() => {
  const ids: string[] = []
  if (shouldShowAutoRow.value) ids.push(AUTO_FOCUS_ID)
  for (const agent of displayedAgents.value) {
    if (agent?.id) ids.push(String(agent.id))
  }
  return ids
})

const highlightParts = (text: string, query: string): Array<{ text: string; match: boolean }> => {
  const source = String(text || '')
  const q = query.trim()
  if (!q) return [{ text: source, match: false }]
  const lowerSource = source.toLowerCase()
  const lowerQ = q.toLowerCase()
  const parts: Array<{ text: string; match: boolean }> = []
  let cursor = 0
  while (cursor < source.length) {
    const idx = lowerSource.indexOf(lowerQ, cursor)
    if (idx === -1) {
      parts.push({ text: source.slice(cursor), match: false })
      break
    }
    if (idx > cursor) {
      parts.push({ text: source.slice(cursor, idx), match: false })
    }
    parts.push({ text: source.slice(idx, idx + q.length), match: true })
    cursor = idx + q.length
  }
  return parts.length ? parts : [{ text: source, match: false }]
}

const syncDefaultFocus = () => {
  if (isExpertMode(props.routingMode, props.expertAgentId)) {
    const targetId = String(props.expertAgentId)
    if (navigableIds.value.includes(targetId)) {
      focusedId.value = targetId
      return
    }
  }
  focusedId.value = navigableIds.value[0] || AUTO_FOCUS_ID
}

watch(
  () => [props.expertAgentId, props.routingMode],
  () => {
    syncDefaultFocus()
  },
  { immediate: true },
)

watch(navigableIds, (ids) => {
  if (!ids.length) {
    focusedId.value = AUTO_FOCUS_ID
    return
  }
  if (!ids.includes(focusedId.value)) {
    focusedId.value = ids[0] ?? AUTO_FOCUS_ID
  }
})

const switchCategory = (cat: FilterCategory) => {
  // 在全局搜索态点击某个子分类时，清空搜索词并立即切到该分类
  if (isGlobalSearchMode.value && cat !== 'all') {
    expertSearchQuery.value = ''
  }
  if (activeCategory.value === cat) return
  activeCategory.value = cat
}

const clearSearch = () => {
  expertSearchQuery.value = ''
  if (!props.fullWidth && !props.fillHeight) {
    nextTick(() => searchInputRef.value?.focus())
  }
}

const handleSelectAuto = () => {
  expertSearchQuery.value = ''
  emit('select-auto')
}

const handleSelectExpert = (agentId: string) => {
  expertSearchQuery.value = ''
  emit('select-expert', agentId)
}

const scrollFocusedRowIntoView = () => {
  nextTick(() => {
    const container = listContainerRef.value
    if (!container) return
    const target = container.querySelector<HTMLElement>('[data-focused="true"]')
    target?.scrollIntoView({ block: 'nearest' })
  })
}

const isEditableOutsideMenu = (target: EventTarget | null): boolean => {
  if (!(target instanceof HTMLElement)) return false
  if (menuRootRef.value?.contains(target)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
}

const isInteractiveButtonInsideMenu = (target: EventTarget | null): boolean => {
  if (!(target instanceof HTMLElement)) return false
  if (!menuRootRef.value?.contains(target)) return false
  return Boolean(target.closest('button'))
}

const handleKeydown = (e: KeyboardEvent) => {
  // 兼容 Safari/macOS IME 拼音上屏时 isComposing 可能已为 false 但 keyCode 仍为 229
  if (e.isComposing || e.keyCode === 229) return

  if (e.key === 'Escape') {
    e.preventDefault()
    e.stopPropagation()
    emit('close')
    return
  }

  // 焦点停在面板外部输入区（如加号侧栏悬停展开时仍在聊天输入框打字）不截获键盘事件
  if (isEditableOutsideMenu(e.target)) return

  const ids = navigableIds.value
  if (!ids.length) return

  if (e.key === 'ArrowDown') {
    e.preventDefault()
    const currentIdx = ids.indexOf(focusedId.value)
    focusedId.value = ids[(currentIdx + 1 + ids.length) % ids.length] ?? AUTO_FOCUS_ID
    scrollFocusedRowIntoView()
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    const currentIdx = ids.indexOf(focusedId.value)
    focusedId.value = ids[(currentIdx - 1 + ids.length) % ids.length] ?? AUTO_FOCUS_ID
    scrollFocusedRowIntoView()
  } else if (e.key === 'Enter') {
    // 焦点在面板内的工具/分类/星标按钮上时，让按钮自身点击生效，不劫持 Enter
    if (isInteractiveButtonInsideMenu(e.target)) return
    e.preventDefault()
    if (focusedId.value === AUTO_FOCUS_ID) {
      handleSelectAuto()
    } else if (focusedId.value) {
      handleSelectExpert(focusedId.value)
    }
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  // 仅桌面独立命令面板自动聚焦搜索框；移动端抽屉（避免弹软键盘）与加号侧栏悬停态（避免抢焦点）不主动聚焦
  if (!props.fullWidth && !props.fillHeight) {
    nextTick(() => searchInputRef.value?.focus())
  }
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <div
    ref="menuRootRef"
    class="flex flex-col overflow-hidden bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 shadow-2xl"
    :class="fullWidth
      ? 'w-full max-h-[min(72vh,34rem)] rounded-none border-x-0 border-b-0 shadow-none'
      : fillHeight
        ? 'h-full w-[min(29rem,calc(100vw-1.5rem))] max-h-none rounded-2xl shadow-xl'
        : compact
          ? 'w-[min(27rem,calc(100vw-1.25rem))] max-h-[min(70vh,34rem)] rounded-2xl shadow-xl'
          : 'w-[min(29rem,calc(100vw-1.5rem))] max-h-[min(72vh,35rem)] rounded-2xl shadow-xl'"
    role="menu"
    aria-label="专家中心"
  >
    <!-- 顶部命令搜索栏：常驻不跳动，打开即搜；使用 type=text 避免浏览器原生重复清除按钮 -->
    <div class="flex items-center gap-2 px-3 py-2.5 border-b border-gray-100 dark:border-gray-700/80 bg-white dark:bg-gray-800 shrink-0">
      <svg
        class="h-4 w-4 text-primary shrink-0"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path
          stroke-linecap="round"
          stroke-linejoin="round"
          stroke-width="2.2"
          d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"
        />
      </svg>
      <input
        ref="searchInputRef"
        v-model="expertSearchQuery"
        type="text"
        data-search-no-clear
        inputmode="search"
        enterkeyhint="search"
        autocomplete="off"
        placeholder="搜索专家名称、标识、领域或团成员..."
        class="flex-1 min-w-0 bg-transparent text-sm text-gray-900 dark:text-gray-100 placeholder-gray-400 dark:placeholder-gray-500 outline-none"
        @click.stop
      />
      <button
        v-if="expertSearchQuery"
        type="button"
        class="px-1.5 py-0.5 rounded text-[11px] font-medium text-gray-500 hover:bg-gray-100 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-gray-200 transition-colors shrink-0"
        title="清空搜索"
        @click.stop="clearSearch"
      >
        清空
      </button>
      <button
        type="button"
        class="flex h-6 w-6 items-center justify-center rounded-md text-gray-400 hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-700 transition-colors shrink-0"
        :class="{ 'animate-spin text-primary': isLoadingAgents }"
        title="刷新专家列表"
        aria-label="刷新专家列表"
        @click.stop="emit('refresh')"
      >
        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
        </svg>
      </button>
      <button
        v-if="!fullWidth"
        type="button"
        class="flex h-6 items-center justify-center rounded-md px-1.5 text-[10px] font-mono font-medium text-gray-400 border border-gray-200 dark:border-gray-600 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-700 dark:hover:text-gray-200 transition-colors shrink-0"
        aria-label="关闭专家中心"
        title="关闭 (Esc)"
        @click.stop="emit('close')"
      >
        Esc
      </button>
    </div>

    <!-- 轻量分类胶囊条 -->
    <div class="px-2.5 py-1.5 border-b border-gray-100 dark:border-gray-700/80 bg-gray-50/70 dark:bg-gray-800/90 shrink-0 flex items-center gap-1 overflow-x-auto no-scrollbar">
      <button
        type="button"
        class="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors border"
        :class="highlightedCategory === 'all'
          ? 'bg-primary/10 text-primary border-primary/20 font-semibold dark:bg-primary/20'
          : 'border-transparent text-gray-500 hover:bg-gray-200/60 hover:text-gray-800 dark:text-gray-400 dark:hover:bg-gray-700/70 dark:hover:text-gray-200'"
        @click.stop="switchCategory('all')"
      >
        <span>全部</span>
        <span class="text-[10px] opacity-75">
          {{ isGlobalSearchMode ? `${displayedAgents.length}/${allowedAgents.length}` : allowedAgents.length }}
        </span>
      </button>

      <button
        v-if="starredAgents.length > 0"
        type="button"
        class="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors border"
        :class="highlightedCategory === 'starred'
          ? 'bg-amber-50 text-amber-700 border-amber-200 font-semibold dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-800'
          : 'border-transparent text-gray-500 hover:bg-gray-200/60 hover:text-gray-800 dark:text-gray-400 dark:hover:bg-gray-700/70 dark:hover:text-gray-200'"
        @click.stop="switchCategory('starred')"
      >
        <span>★ 常用</span>
        <span class="text-[10px] opacity-75">{{ starredAgents.length }}</span>
      </button>

      <button
        type="button"
        class="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors border"
        :class="highlightedCategory === 'system'
          ? 'bg-primary/10 text-primary border-primary/20 font-semibold dark:bg-primary/20'
          : 'border-transparent text-gray-500 hover:bg-gray-200/60 hover:text-gray-800 dark:text-gray-400 dark:hover:bg-gray-700/70 dark:hover:text-gray-200'"
        @click.stop="switchCategory('system')"
      >
        <span>系统</span>
        <span class="text-[10px] opacity-75">{{ systemAgents.length }}</span>
      </button>

      <button
        type="button"
        class="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors border"
        :class="highlightedCategory === 'custom'
          ? 'bg-emerald-50 text-emerald-700 border-emerald-200 font-semibold dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-800'
          : 'border-transparent text-gray-500 hover:bg-gray-200/60 hover:text-gray-800 dark:text-gray-400 dark:hover:bg-gray-700/70 dark:hover:text-gray-200'"
        @click.stop="switchCategory('custom')"
      >
        <span>自定义</span>
        <span class="text-[10px] opacity-75">{{ customAgents.length }}</span>
      </button>

      <button
        type="button"
        class="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors border"
        :class="highlightedCategory === 'team'
          ? 'bg-teal-50 text-teal-700 border-teal-200 font-semibold dark:bg-teal-950/50 dark:text-teal-300 dark:border-teal-800'
          : 'border-transparent text-gray-500 hover:bg-gray-200/60 hover:text-gray-800 dark:text-gray-400 dark:hover:bg-gray-700/70 dark:hover:text-gray-200'"
        title="只看专家团：选中后由团主专家调度整团"
        @click.stop="switchCategory('team')"
      >
        <span>专家团</span>
        <span class="text-[10px] opacity-75">{{ expertTeams.length }}</span>
      </button>
    </div>

    <!-- 高密度单行列表区 -->
    <div
      ref="listContainerRef"
      class="overflow-y-auto custom-scrollbar p-1.5 space-y-0.5 bg-white dark:bg-gray-800"
      :class="fillHeight ? 'flex-1 min-h-0' : fullWidth ? 'min-h-[12rem] max-h-[min(54vh,26rem)]' : 'min-h-[9rem] max-h-[min(42vh,19rem)]'"
    >
      <div v-if="isLoadingAgents && allowedAgents.length === 0" class="flex flex-col items-center justify-center py-10 opacity-60">
        <svg class="w-6 h-6 animate-spin text-primary mb-2" fill="none" viewBox="0 0 24 24">
          <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
          <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
        </svg>
        <span class="text-xs font-medium text-gray-400">正在加载专家列表...</span>
      </div>

      <template v-else>
        <!-- 置顶路由模式：智能委派（跨分类常驻，随时一键切回） -->
        <div
          v-if="shouldShowAutoRow"
          role="menuitem"
          tabindex="-1"
          :data-focused="focusedId === AUTO_FOCUS_ID ? 'true' : 'false'"
          class="group w-full flex items-center gap-2.5 px-2 py-1.5 rounded-lg cursor-pointer transition-colors text-left"
          :class="[
            !isExpertMode(routingMode, expertAgentId)
              ? 'bg-primary/10 dark:bg-primary/20'
              : focusedId === AUTO_FOCUS_ID
                ? 'bg-gray-100/90 dark:bg-gray-700/70'
                : 'hover:bg-gray-50 dark:hover:bg-gray-700/50',
          ]"
          @mouseenter="focusedId = AUTO_FOCUS_ID"
          @click.stop="handleSelectAuto"
        >
          <div class="w-7 h-7 rounded-full bg-primary text-white flex items-center justify-center shrink-0 shadow-sm">
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4" d="M13 10V3L4 14h7v7l9-11h-7z" />
            </svg>
          </div>
          <div class="flex-1 min-w-0 flex items-baseline gap-2">
            <span
              class="text-[13px] font-semibold whitespace-nowrap shrink-0"
              :class="!isExpertMode(routingMode, expertAgentId) ? 'text-primary' : 'text-gray-900 dark:text-gray-100'"
            >
              智能委派
            </span>
            <span class="text-xs text-gray-400 dark:text-gray-400 truncate">
              自动识别意图并按需调度专家
            </span>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <span class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-primary/10 text-primary dark:bg-primary/25">
              自动
            </span>
            <svg
              v-if="!isExpertMode(routingMode, expertAgentId)"
              class="w-3.5 h-3.5 text-primary shrink-0"
              fill="currentColor"
              viewBox="0 0 20 20"
            >
              <path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clip-rule="evenodd" />
            </svg>
          </div>
        </div>

        <div
          v-if="shouldShowAutoRow && displayedAgents.length"
          class="h-px bg-gray-100 dark:bg-gray-700/80 my-1 mx-2"
        />

        <!-- 专家单行列表：外层 role=menuitem，右侧独立 button 标星，避免 button 嵌套 -->
        <div
          v-for="agent in displayedAgents"
          :key="agent.id"
          role="menuitem"
          tabindex="-1"
          :data-focused="focusedId === String(agent.id) ? 'true' : 'false'"
          class="group w-full flex items-center gap-2.5 px-2 py-1.5 rounded-lg cursor-pointer transition-colors text-left"
          :class="[
            isExpertMode(routingMode, expertAgentId) && expertAgentId === agent.id
              ? 'bg-primary/10 dark:bg-primary/20'
              : focusedId === String(agent.id)
                ? 'bg-gray-100/90 dark:bg-gray-700/70'
                : 'hover:bg-gray-50 dark:hover:bg-gray-700/50',
          ]"
          :title="getAgentModelIssueBadge(agent.model_issue)?.tooltip || agent.description || agent.display_name"
          @mouseenter="focusedId = String(agent.id)"
          @click.stop="handleSelectExpert(agent.id)"
        >
          <div
            class="w-7 h-7 rounded-full bg-gray-100 dark:bg-gray-700 flex items-center justify-center overflow-hidden border border-gray-200 dark:border-gray-600 shrink-0"
            :class="agent.is_expert_team_lead ? 'ring-2 ring-teal-500/35 dark:ring-teal-400/40' : ''"
          >
            <img v-if="agentOwnAvatarUrl(agent)" :src="agentOwnAvatarUrl(agent)" class="w-full h-full object-cover" />
            <span v-else class="text-[11px] font-bold text-gray-600 dark:text-gray-300">
              {{ Array.from(agent.display_name || 'E')[0] }}
            </span>
          </div>

          <div class="flex-1 min-w-0 flex items-baseline gap-2">
            <span
              class="text-[13px] font-semibold whitespace-nowrap shrink-0 max-w-[10.5rem] truncate"
              :class="isExpertMode(routingMode, expertAgentId) && expertAgentId === agent.id
                ? 'text-primary'
                : 'text-gray-900 dark:text-gray-100'"
            >
              <template v-for="(part, idx) in highlightParts(agent.display_name, trimmedQuery)" :key="idx">
                <mark v-if="part.match" class="bg-amber-200/70 dark:bg-amber-500/35 text-inherit rounded-sm px-0.5">{{ part.text }}</mark>
                <template v-else>{{ part.text }}</template>
              </template>
            </span>
            <span class="text-xs text-gray-400 dark:text-gray-400 truncate">
              <template v-for="(part, idx) in highlightParts(teamSubtitle(agent) || agent.description || '专属能力专家', trimmedQuery)" :key="idx">
                <mark v-if="part.match" class="bg-amber-200/70 dark:bg-amber-500/35 text-inherit rounded-sm px-0.5">{{ part.text }}</mark>
                <template v-else>{{ part.text }}</template>
              </template>
            </span>
          </div>

          <div class="flex items-center gap-1 shrink-0">
            <span
              v-if="getAgentModelIssueBadge(agent.model_issue)"
              data-testid="expert-model-issue-badge"
              class="px-1.5 py-0.5 rounded text-[10px] font-semibold border whitespace-nowrap"
              :class="getAgentModelIssueBadge(agent.model_issue)?.severity === 'error'
                ? 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800/70'
                : 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800/70'"
              :title="getAgentModelIssueBadge(agent.model_issue)?.tooltip"
            >
              {{ getAgentModelIssueBadge(agent.model_issue)?.label }}
            </span>
            <span
              v-if="agent.is_expert_team_lead"
              class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-teal-50 text-teal-700 dark:bg-teal-950/60 dark:text-teal-300"
              :title="`专家团主专家：${agent.team_name || agent.display_name}`"
            >
              {{ typeof agent.team_member_count === 'number' ? `${agent.team_member_count}人团` : '专家团' }}
            </span>
            <span
              v-else-if="isMainAgent(agent)"
              class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-50 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300"
            >
              主助手
            </span>
            <span
              v-else-if="!agent.is_system"
              class="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300"
            >
              自定义
            </span>

            <button
              type="button"
              class="flex h-5 w-5 items-center justify-center rounded transition-opacity hover:bg-gray-200/70 dark:hover:bg-gray-600/70"
              :class="[
                isStarred(agent.id)
                  ? 'opacity-100 text-amber-500'
                  : fullWidth
                    ? 'opacity-60 text-gray-400'
                    : 'opacity-0 group-hover:opacity-100 text-gray-400 hover:text-amber-500',
                focusedId === String(agent.id) && !isStarred(agent.id) ? '!opacity-80' : '',
              ]"
              :title="isStarred(agent.id) ? '取消常用' : '星标为常用'"
              :aria-label="isStarred(agent.id) ? '取消常用' : '星标为常用'"
              @click.stop="toggleStar(agent.id)"
            >
              <svg v-if="isStarred(agent.id)" class="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 20 20">
                <path d="M9.049 2.927c.3-.921 1.603-.921 1.902 0l1.286 3.957a1 1 0 00.95.69h4.162c.969 0 1.371 1.24.588 1.81l-3.368 2.448a1 1 0 00-.364 1.118l1.287 3.957c.3.921-.755 1.688-1.54 1.118l-3.368-2.448a1 1 0 00-1.175 0l-3.368 2.448c-.784.57-1.838-.197-1.539-1.118l1.287-3.957a1 1 0 00-.364-1.118L2.075 9.384c-.783-.57-.38-1.81.588-1.81h4.162a1 1 0 00.95-.69l1.274-3.957z" />
              </svg>
              <svg v-else class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M11.049 2.927c.3-.921 1.603-.921 1.902 0l1.519 4.674a1 1 0 00.95.69h4.915c.969 0 1.371 1.24.588 1.81l-3.976 2.888a1 1 0 00-.363 1.118l1.518 4.674c.3.922-.755 1.688-1.538 1.118l-3.976-2.888a1 1 0 00-1.176 0l-3.976 2.888c-.783.57-1.838-.197-1.538-1.118l1.518-4.674a1 1 0 00-.363-1.118l-3.976-2.888c-.784-.57-.38-1.81.588-1.81h4.914a1 1 0 00.951-.69l1.519-4.674z" />
              </svg>
            </button>

            <svg
              v-if="isExpertMode(routingMode, expertAgentId) && expertAgentId === agent.id"
              class="w-3.5 h-3.5 text-primary shrink-0"
              fill="currentColor"
              viewBox="0 0 20 20"
            >
              <path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clip-rule="evenodd" />
            </svg>
          </div>
        </div>

        <!-- 空状态 -->
        <div v-if="!displayedAgents.length && !shouldShowAutoRow" class="py-8 px-4 text-center text-xs text-gray-400">
          <p v-if="trimmedQuery">
            未找到与 "<span class="text-gray-600 dark:text-gray-300 font-medium">{{ trimmedQuery }}</span>" 匹配的专家
          </p>
          <p v-else-if="activeCategory === 'team'">还没有专家团。在智能体编辑里打开「专家团主专家」并配好调度范围即可。</p>
          <p v-else-if="activeCategory === 'custom'">暂无自定义专家</p>
          <p v-else-if="activeCategory === 'system'">暂无系统专家</p>
          <p v-else>暂无可用专家</p>
          <button
            v-if="trimmedQuery"
            type="button"
            class="mt-2 px-2.5 py-1 rounded-md bg-primary/10 text-[11px] font-medium text-primary hover:bg-primary/15 transition-colors"
            @click.stop="clearSearch"
          >
            清空搜索条件
          </button>
        </div>
        <div
          v-else-if="!displayedAgents.length && shouldShowAutoRow && !trimmedQuery"
          class="py-5 px-4 text-center text-xs text-gray-400"
        >
          <p v-if="activeCategory === 'team'">还没有专家团。在智能体编辑里打开「专家团主专家」并配好调度范围即可。</p>
          <p v-else-if="activeCategory === 'custom'">暂无自定义专家</p>
          <p v-else-if="activeCategory === 'system'">暂无系统专家</p>
        </div>
      </template>
    </div>
  </div>
</template>
