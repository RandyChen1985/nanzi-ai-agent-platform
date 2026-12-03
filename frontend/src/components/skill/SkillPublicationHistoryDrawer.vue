<script setup lang="ts">
/**
 * 技能发布历史抽屉：一条谱系从提交到审核、驳回、下架的时间线。
 *
 * 入口有两处，都由父组件决定：
 *   - 「我的技能」的「⋯」菜单 → 作者视角，走 `/skills/personal/{skill_id}/publication-history`
 *   - 「已发布」列表的「历史」按钮 → 管理员视角，按 `publication_id` 查任意作者
 *
 * 只读：不提供任何改状态的按钮。历史里的旧版本快照在驳回/撤销/下架时已被清理，
 * 因此只展示元数据（版本号、文件数、体积、SHA、操作人与意见），底部明确说明这一点，
 * 免得评审以为这里能打开当时的代码。
 *
 * 分组、文案、汇总口径都在 utils/skillPublicationHistory.ts，由 node 行为测试覆盖；
 * 这个组件只负责取数与渲染。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import axios from '../../utils/axios'
import {
  formatFileSize,
  formatHistoryWeekday,
  groupHistoryByDay,
  historyActionDot,
  historyActionLabel,
  historyActionTone,
  historyFilterOf,
  shortSha,
  summarizeHistory,
  type PublicationHistoryEvent,
  type PublicationHistoryLike,
} from '../../utils/skillPublicationHistory'

const props = withDefaults(defineProps<{
  isOpen: boolean
  /** 作者视角必填：个人技能 ID */
  skillId?: string | null
  /** 已发布列表带过来的展示名 */
  skillName?: string | null
  /** 管理员视角必填：发布谱系 ID */
  publicationId?: string | null
  /** true = 管理员按 publication_id 查任意谱系 */
  adminMode?: boolean
}>(), {
  skillId: null,
  skillName: null,
  publicationId: null,
  adminMode: false,
})

const emit = defineEmits<{ (e: 'close'): void }>()

type FilterKey = 'all' | 'submit' | 'approve' | 'reject' | 'withdraw' | 'revoke'

const FILTERS: Array<{ key: FilterKey; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'submit', label: '提交' },
  { key: 'approve', label: '通过' },
  { key: 'reject', label: '驳回' },
  { key: 'withdraw', label: '撤销' },
  { key: 'revoke', label: '下架' },
]

// Tailwind 需要在源码里看到完整类名，不能运行时拼字符串
const DOT_CLASS: Record<string, string> = {
  primary: 'border-primary/25 bg-primary/10 text-primary',
  green: 'border-emerald-200 bg-emerald-50 text-emerald-600',
  red: 'border-red-200 bg-red-50 text-red-600',
  amber: 'border-amber-200 bg-amber-50 text-amber-600',
  gray: 'border-gray-200 bg-gray-50 text-gray-500',
}

const COMMENT_CLASS: Record<string, string> = {
  danger: 'border-l-red-400 text-gray-800',
  warn: 'border-l-amber-300 text-gray-800',
  normal: 'border-l-gray-300 text-gray-700',
}

const loading = ref(false)
const errorMessage = ref('')
const history = ref<(PublicationHistoryLike & { name?: string; skill_id?: string }) | null>(null)
const activeFilter = ref<FilterKey>('all')

const events = computed<PublicationHistoryEvent[]>(() => history.value?.events || [])
const summary = computed(() => summarizeHistory(history.value || {}))

const counts = computed<Record<FilterKey, number>>(() => {
  const result: Record<FilterKey, number> = {
    all: events.value.length,
    submit: 0,
    approve: 0,
    reject: 0,
    withdraw: 0,
    revoke: 0,
  }
  for (const event of events.value) {
    const bucket = historyFilterOf(event.action) as FilterKey
    if (bucket in result) result[bucket] += 1
  }
  return result
})

const visibleEvents = computed(() => {
  if (activeFilter.value === 'all') return events.value
  return events.value.filter((event) => historyFilterOf(event.action) === activeFilter.value)
})

const days = computed(() => groupHistoryByDay(visibleEvents.value))

const subtitle = computed(() => {
  const name = history.value?.name || props.skillName || ''
  const skillId = history.value?.skill_id || props.skillId || ''
  if (name && skillId) return `${name} · ID: ${skillId}`
  return name || (skillId ? `ID: ${skillId}` : '')
})

const pad2 = (value: number) => String(value).padStart(2, '0')

function formatAt(value?: string | null): string {
  if (!value) return '时间未知'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '时间未知'
  return `${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

function commentTone(action: string): string {
  if (action === 'REJECTED' || action === 'REVOKED') return 'danger'
  return 'warn'
}

function commentLabel(action: string): string {
  if (action === 'REVOKED') return '下架原因'
  if (action === 'REJECTED') return '驳回意见'
  return '备注'
}

function metaLine(event: PublicationHistoryEvent): string[] {
  const parts: string[] = []
  if (event.file_count) parts.push(`${event.file_count} 个文件`)
  const size = formatFileSize(event.total_size)
  if (size !== '—') parts.push(size)
  const sha = shortSha(event.content_sha256)
  if (sha) parts.push(`SHA ${sha}`)
  return parts
}

/**
 * 操作人展示名。
 *
 * 下架会覆盖版本行上的 reviewed_by，后端的「审核通过」事件因此只能把操作人置空
 * 并附 note 说明；这里不能把空值渲染成「已注销用户」——那是另一件事实。
 */
function actorLabel(event: PublicationHistoryEvent): string {
  const name = String(event.actor_name || '').trim()
  if (!name || name === '—') return '审核人未记录'
  return name
}

function eventKey(dayKeyValue: string, event: PublicationHistoryEvent, index: number): string {
  return `${dayKeyValue}-${event.action}-${event.version_number}-${index}`
}

// 请求序号：快速切换目标（或关掉立刻开另一个）时，只认最后一次请求的结果，
// 避免旧响应后到、把新目标的时间线覆盖成上一个技能的数据。
let loadToken = 0

async function load(): Promise<void> {
  const token = ++loadToken
  loading.value = true
  errorMessage.value = ''
  history.value = null
  activeFilter.value = 'all'

  const url = props.adminMode
    ? '/api/portal/skills/publication-history'
    : `/api/portal/skills/personal/${encodeURIComponent(props.skillId || '')}/publication-history`
  const params = props.adminMode ? { publication_id: props.publicationId } : undefined

  try {
    const response = await axios.get(url, { params })
    if (token !== loadToken) return
    history.value = response.data?.data || null
  } catch (error: any) {
    if (token !== loadToken) return
    // 404 = 从未提交过：这是正常状态，用空态文案而不是红色报错
    if (error?.response?.status === 404) {
      history.value = { events: [] }
    } else {
      errorMessage.value = error?.response?.data?.detail || '获取技能发布历史失败'
    }
  } finally {
    if (token === loadToken) loading.value = false
  }
}

/** 打开抽屉前的 body overflow，关闭时原样还回去（不要硬写回空字符串）。 */
let previousBodyOverflow: string | null = null

function lockBodyScroll(): void {
  // 抽屉打开时锁住背景滚动：长列表在抽屉背后滚动会让人以为列表本身在动
  if (previousBodyOverflow === null) previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
}

function unlockBodyScroll(): void {
  if (previousBodyOverflow !== null) {
    document.body.style.overflow = previousBodyOverflow
    previousBodyOverflow = null
  }
}

// 一个 watch 管全部：打开、换目标都在这里取数。
// 拆成两个 watch 时，「打开 + 换目标」发生在同一次更新里会重复打两次同样的请求。
watch(
  [() => props.isOpen, () => props.skillId, () => props.publicationId, () => props.adminMode],
  ([open]) => {
    if (open) {
      lockBodyScroll()
      void load()
    } else {
      unlockBodyScroll()
    }
  },
  { immediate: true },
)

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.isOpen) emit('close')
}

onMounted(() => window.addEventListener('keydown', handleKeydown))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  unlockBodyScroll()
})
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[9950] overflow-hidden">
      <div
        class="absolute inset-0 bg-black/30 backdrop-blur-[2px]"
        @click="emit('close')"
      ></div>

      <div class="absolute inset-y-0 right-0 flex max-w-full pl-0 lg:pl-10">
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="skill-history-title"
          class="flex h-full w-screen max-w-2xl flex-col border-l border-gray-200 bg-white shadow-2xl"
        >
          <!-- 头部 -->
          <div class="flex shrink-0 items-center justify-between gap-3 border-b border-gray-200 bg-gray-50 px-5 py-4">
            <div class="flex min-w-0 items-center gap-3">
              <div class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 2m6-2a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
              </div>
              <div class="min-w-0">
                <h2 id="skill-history-title" class="text-base font-bold text-gray-800">发布历史</h2>
                <p class="truncate font-mono text-[11px] text-gray-500">{{ subtitle }}</p>
              </div>
            </div>
            <button
              type="button"
              class="shrink-0 rounded-lg p-2 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
              aria-label="关闭发布历史"
              @click="emit('close')"
            >
              <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <!-- 汇总 -->
          <div v-if="!loading && !errorMessage" class="grid shrink-0 grid-cols-4 border-b border-gray-200">
            <div class="border-r border-gray-100 px-4 py-3">
              <div class="text-[11px] text-gray-500">线上版本</div>
              <div class="mt-0.5 text-[13px] font-bold text-gray-900">{{ summary.online }}</div>
            </div>
            <div class="border-r border-gray-100 px-4 py-3">
              <div class="text-[11px] text-gray-500">待审版本</div>
              <div class="mt-0.5 text-[13px] font-bold text-gray-900">{{ summary.pending }}</div>
            </div>
            <div class="border-r border-gray-100 px-4 py-3">
              <div class="text-[11px] text-gray-500">累计提交</div>
              <div class="mt-0.5 text-[13px] font-bold text-gray-900">{{ summary.submits }} 版</div>
            </div>
            <div class="px-4 py-3">
              <div class="text-[11px] text-gray-500">最近结论</div>
              <div class="mt-0.5 text-[13px] font-bold text-gray-900">{{ summary.last }}</div>
            </div>
          </div>

          <!-- 筛选 -->
          <div v-if="!loading && !errorMessage && events.length" class="flex shrink-0 flex-wrap gap-1.5 border-b border-gray-100 px-5 py-2.5">
            <button
              v-for="filter in FILTERS"
              :key="filter.key"
              type="button"
              class="rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors"
              :class="activeFilter === filter.key
                ? 'border-gray-900 bg-gray-900 text-white'
                : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300'"
              @click="activeFilter = filter.key"
            >
              {{ filter.label }}
              <span class="ml-0.5 text-[11px] opacity-60">{{ counts[filter.key] }}</span>
            </button>
          </div>

          <!-- 内容 -->
          <div class="min-h-0 flex-1 overflow-y-auto px-5 pb-6">
            <div v-if="loading" class="flex flex-col items-center justify-center py-24">
              <div class="h-8 w-8 animate-spin rounded-full border-4 border-primary border-t-transparent"></div>
              <p class="mt-3 text-xs font-medium text-gray-400">载入发布历史...</p>
            </div>

            <div v-else-if="errorMessage" class="py-20 text-center">
              <p class="text-sm text-red-600">{{ errorMessage }}</p>
              <button
                type="button"
                class="mt-3 rounded-lg border border-gray-200 px-3 py-1.5 text-xs text-gray-600 hover:bg-gray-50"
                @click="load"
              >重试</button>
            </div>

            <div v-else-if="!events.length" class="py-20 text-center text-gray-500">
              <div class="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-xl border border-dashed border-gray-300 text-lg text-gray-400">
                ◌
              </div>
              <p class="text-sm">这个技能还没有提交过平台审核</p>
              <p class="mt-1 text-xs text-gray-400">提交后会在这里记录每一版的提交、审核、驳回与下架。</p>
            </div>

            <div v-else-if="!visibleEvents.length" class="py-20 text-center text-gray-500">
              <p class="text-sm">这个筛选下没有记录</p>
              <p class="mt-1 text-xs text-gray-400">换个筛选条件看看。</p>
            </div>

            <template v-else>
              <div v-for="day in days" :key="day.key" class="mt-3">
                <div class="sticky top-0 z-[1] flex items-center gap-2 bg-white py-2 text-[11px] font-semibold text-gray-500">
                  <span>
                    {{ day.label }}
                    <span v-if="day.date" class="ml-1 font-normal text-gray-400">{{ formatHistoryWeekday(day.date) }}</span>
                  </span>
                  <span class="h-px flex-1 bg-gray-200"></span>
                </div>

                <div
                  v-for="(event, index) in day.items"
                  :key="eventKey(day.key, event, index)"
                  class="grid grid-cols-[28px_minmax(0,1fr)] gap-2"
                >
                  <div class="relative flex justify-center">
                    <span
                      class="relative z-[1] flex h-6 w-6 items-center justify-center rounded-full border text-[11px]"
                      :class="DOT_CLASS[historyActionTone(event.action)]"
                    >{{ historyActionDot(event.action) }}</span>
                  </div>

                  <div class="min-w-0 pb-4">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="text-[13px] font-semibold text-gray-900">{{ historyActionLabel(event.action) }}</span>
                      <span class="rounded border border-gray-200 bg-gray-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-gray-600">
                        v{{ event.version_number }}
                      </span>
                      <span class="ml-auto text-[11px] tabular-nums text-gray-400">{{ formatAt(event.at) }}</span>
                    </div>

                    <div class="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-gray-500">
                      <span class="font-semibold text-gray-700">{{ actorLabel(event) }}</span>
                      <span class="text-gray-300">·</span>
                      <span>{{ event.actor_role || '操作人' }}</span>
                      <template v-for="(part, partIndex) in metaLine(event)" :key="`${part}-${partIndex}`">
                        <span class="text-gray-300">·</span>
                        <span>{{ part }}</span>
                      </template>
                    </div>

                    <p v-if="event.note" class="mt-1 text-[11px] leading-relaxed text-amber-600">
                      {{ event.note }}
                    </p>

                    <div
                      v-if="event.comment"
                      class="mt-1.5 whitespace-pre-wrap border-l-2 py-0.5 pl-2.5 text-[12.5px] leading-relaxed"
                      :class="COMMENT_CLASS[commentTone(event.action)]"
                    >
                      <span class="font-semibold">{{ commentLabel(event.action) }}：</span>{{ event.comment }}
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </div>

          <!-- 底部说明 -->
          <div class="shrink-0 border-t border-gray-200 bg-gray-50 px-5 py-2.5 text-[11px] leading-relaxed text-gray-500">
            只保留元数据：驳回、撤销、下架的版本快照已被清理，无法回看当时的文件内容。
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
