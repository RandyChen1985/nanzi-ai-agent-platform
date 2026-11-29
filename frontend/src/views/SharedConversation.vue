<template>
  <div class="min-h-screen bg-[#f6f7fb] text-gray-900">
    <!-- 阅读进度：真实页面滚动的是 document，所以进度条固定在视口顶部 -->
    <div v-if="phase === 'ready'" class="fixed inset-x-0 top-0 z-40 h-[2px] bg-transparent" aria-hidden="true">
      <div class="h-full bg-primary transition-[width] duration-100" :style="{ width: `${readProgress}%` }"></div>
    </div>

    <!-- 加载 -->
    <div v-if="phase === 'loading'" class="mx-auto flex min-h-screen max-w-[860px] flex-col gap-3 px-4 py-10">
      <div class="flex items-center gap-2">
        <div class="h-4 w-4 animate-pulse rounded-[5px] bg-gray-200"></div>
        <div class="h-3 w-28 animate-pulse rounded bg-gray-200"></div>
      </div>
      <div class="h-6 w-2/5 animate-pulse rounded-lg bg-gray-200"></div>
      <div class="h-3 w-1/4 animate-pulse rounded bg-gray-200"></div>
      <div class="mt-4 h-24 animate-pulse rounded-2xl bg-white"></div>
      <div class="h-40 animate-pulse rounded-2xl bg-white"></div>
      <p class="mt-2 text-center text-[11.5px] text-gray-400">正在加载分享内容…</p>
    </div>

    <!-- 失效 / 出错 -->
    <div v-else-if="phase === 'error'" class="grid min-h-screen place-items-center px-4">
      <ShareGoneCard
        :message="errorMessage"
        :owner-display="meta?.owner_display || ''"
        @reload="reloadPage"
      />
    </div>

    <!-- 需要密码 -->
    <div v-else-if="phase === 'locked'" class="grid min-h-screen place-items-center px-4">
      <ShareLockCard
        :title="meta?.title || '对方给你分享了一段会话'"
        :owner-display="meta?.owner_display || ''"
        :expiry-label="expiryLabel"
        submit-label="查看会话"
        :error="unlockError"
        :busy="unlocking"
        @submit="onUnlock"
      />
    </div>

    <!-- 正文 -->
    <div v-else-if="phase === 'ready'" class="pb-16">
      <div class="doc-layout mx-auto w-full max-w-[1200px]" :class="`toc-${tocMode}`">
        <!-- 左侧目录 -->
        <aside
          v-if="tocMode !== 'hidden'"
          class="toc-side sticky top-0 max-h-screen self-start overflow-y-auto border-r border-gray-200/70 bg-[#fbfcfe] px-3 py-4"
          aria-label="会话目录"
        >
          <div class="toc-overview rounded-xl border border-gray-200 bg-white px-2.5 py-2">
            <dl class="space-y-px">
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>分享人</dt><dd class="font-bold text-gray-700">{{ meta?.owner_display || '—' }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>智能体</dt><dd class="truncate font-bold text-gray-700">{{ agentName || '—' }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>轮次</dt><dd class="font-bold text-gray-700">{{ turnSummary }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>对话时间</dt><dd class="font-bold text-gray-700">{{ conversationAtText || '—' }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>有效期</dt>
                <dd class="font-bold" :class="expirySoon ? 'text-amber-700' : 'text-gray-700'">{{ expiryLabel }}</dd>
              </div>
            </dl>
          </div>

          <div class="toc-head mt-3 flex items-center justify-between gap-1.5 px-1 pb-1.5">
            <span class="toc-head-title text-[10px] font-extrabold uppercase tracking-[0.08em] text-gray-400">问题导航</span>
            <button type="button" class="toc-btn" title="收起目录" aria-label="收起目录为图标条" @click="handleTocModeClick('rail')">
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">
                <rect x="1.6" y="2.6" width="12.8" height="10.8" rx="2.4" /><path d="M6.3 2.6v10.8" /><path d="M4.7 6.4L3.1 8l1.6 1.6" />
              </svg>
            </button>
          </div>

          <nav aria-label="问题导航">
            <ol class="flex flex-col gap-px">
              <li v-for="item in tocItems" :key="item.index">
                <a
                  :href="`#turn-${item.index}`"
                  :data-q="item.summary"
                  class="toc-item"
                  :class="{ 'is-active': activeTurn === item.index }"
                  @click.prevent="jumpToTurn(item.index)"
                >
                  <b class="toc-item-no">{{ item.index }}</b>
                  <span class="toc-item-label">{{ item.label }}</span>
                </a>
              </li>
            </ol>
          </nav>

          <div class="toc-rail-expand mt-2.5 flex justify-center">
            <button type="button" class="toc-btn" title="展开目录" aria-label="展开目录" @click="handleTocModeClick('expand')">
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">
                <path d="M2.6 4.4h10.8M2.6 8h10.8M2.6 11.6h10.8" />
              </svg>
            </button>
          </div>
        </aside>

        <!-- 右侧正文 -->
        <div class="min-w-0">
          <header class="sticky top-0 z-20 border-b border-gray-200/70 bg-[#f6f7fb]/90 backdrop-blur">
            <div class="relative mx-auto w-full max-w-[820px] px-5 py-3">
              <ShareBrandBar padless>
                <template #meta>
                  <span class="text-gray-300">·</span>
                  <span class="text-[11px] text-gray-500">
                    由 {{ meta?.owner_display || '匿名用户' }} 分享
                  </span>
                </template>
                <template #actions>
                  <button
                    v-if="tocMode === 'hidden' || isNarrow"
                    type="button"
                    class="toc-fab"
                    :aria-expanded="floatingTocOpen"
                    @click="floatingTocOpen = !floatingTocOpen"
                  >
                    <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round">
                      <path d="M2.6 4.4h10.8M2.6 8h10.8M2.6 11.6h10.8" />
                    </svg>
                    目录（{{ turns.length }}）
                  </button>
                  <button type="button" class="toc-fab" @click="copyLink">
                    {{ copied === 'link' ? '已复制' : '复制链接' }}
                  </button>
                </template>
              </ShareBrandBar>

              <h1 class="mt-1.5 text-[17px] font-extrabold leading-snug text-gray-900">
                {{ content?.title || meta?.title || '会话分享' }}
              </h1>

              <div class="mt-2 flex flex-wrap items-center gap-1.5">
                <span class="chip">{{ turns.length }} 轮问答</span>
                <span v-if="conversationAtText" class="chip">对话时间 {{ conversationAtText }}</span>
                <span class="chip" :class="expirySoon ? 'chip-warn' : ''" :title="expiryTitle">{{ expiryLabel }}</span>
              </div>

              <!-- 完全收起时的浮层目录 -->
              <div v-if="(tocMode === 'hidden' || isNarrow) && floatingTocOpen" class="toc-panel" role="dialog" aria-label="目录">
                <div class="flex items-center justify-between gap-2 px-2 pb-1.5 pt-1 text-[10px] font-extrabold uppercase tracking-[0.06em] text-gray-400">
                  <span>本次会话 · {{ turns.length }} 轮</span>
                  <span class="flex items-center gap-2.5">
                    <button
                      v-if="!isNarrow"
                      type="button"
                      class="text-[10.5px] font-extrabold normal-case tracking-normal text-primary"
                      @click="handleTocModeClick('expand')"
                    >展开为侧栏</button>
                    <button type="button" class="grid h-[18px] w-[18px] place-items-center rounded-md border border-gray-200 text-[10px] text-gray-400" aria-label="关闭目录" @click="floatingTocOpen = false">✕</button>
                  </span>
                </div>
                <ol>
                  <li v-for="item in tocItems" :key="item.index">
                    <a :href="`#turn-${item.index}`" class="toc-panel-item" @click.prevent="jumpToTurn(item.index)">
                      <b>{{ item.index }}</b><span>{{ item.label }}</span>
                    </a>
                  </li>
                </ol>
              </div>
            </div>
          </header>

          <main class="mx-auto w-full max-w-[820px] px-5 pb-4 pt-4">
            <div class="space-y-3.5">
              <article
                v-for="turn in turns"
                :id="`turn-${turn.index}`"
                :key="turn.index"
                :data-turn="turn.index"
                :aria-label="`第 ${turn.index} 轮问答`"
                class="turn scroll-mt-[132px]"
              >
                <!-- 轮次标记刻意做得很弱：默认只有一个浅灰编号，时间与复制 hover 才淡入 -->
                <div class="turn-mark">
                  <span class="turn-no">{{ turn.index }}</span>
                  <span class="turn-time">{{ turnStamp(turn) }}</span>
                  <span class="turn-acts">
                    <button
                      v-if="turn.question"
                      type="button"
                      class="turn-tool"
                      @click="copyTurn(turn, 'question')"
                    >{{ copied === `q-${turn.index}` ? '已复制' : '复制提问' }}</button>
                    <button
                      v-if="turn.answer"
                      type="button"
                      class="turn-tool"
                      @click="copyTurn(turn, 'answer')"
                    >{{ copied === `a-${turn.index}` ? '已复制' : '复制回答' }}</button>
                  </span>
                </div>

                <div v-if="turn.question" class="msg-row msg-row-user">
                  <div class="bubble-user">{{ turn.question }}</div>
                  <div class="avatar-user" aria-hidden="true">{{ ownerInitial }}</div>
                </div>

                <div class="msg-row msg-row-ai">
                  <div class="avatar-ai" aria-hidden="true">AI</div>
                  <div class="bubble-ai">
                    <div class="markdown-body text-[13.5px] leading-[1.75] text-gray-800">
                      <MessageRenderer
                        v-if="turn.answer"
                        :content="turn.answer"
                        theme="default"
                        hide-quick-buttons
                        :readonly="true"
                      />
                      <p v-else class="text-[12px] text-gray-400">这一轮没有回答正文</p>
                    </div>
                  </div>
                </div>
              </article>
            </div>

            <div v-if="turns.length === 0" class="py-16 text-center text-[12px] text-gray-400">
              这个会话没有可展示的正文
            </div>

            <footer class="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-xl border border-gray-200 bg-white px-3.5 py-2.5 text-[10.5px] text-gray-400">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <rect x="4.5" y="10" width="15" height="10.5" rx="2.5" /><path d="M8.5 10V7a3.5 3.5 0 017 0v3" />
              </svg>
              <span>只读快照 · 冻结于 {{ shareCreatedAtText || '分享创建时' }}，不会随原会话更新</span>
              <span class="ml-auto flex gap-1.5">
                <button type="button" class="turn-tool" @click="printPage">打印 / 存为 PDF</button>
                <button type="button" class="turn-tool" @click="copyLink">{{ copied === 'link' ? '已复制' : '复制链接' }}</button>
              </span>
            </footer>
          </main>
        </div>
      </div>
    </div>

    <!-- 回到顶部 -->
    <button
      v-if="phase === 'ready' && showBackTop"
      type="button"
      class="fixed bottom-6 right-6 z-30 grid h-10 w-10 place-items-center rounded-full border border-gray-200 bg-white text-gray-500 shadow-lg hover:border-primary hover:text-primary"
      aria-label="回到顶部"
      @click="scrollToTop"
    >
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 19V5M5 12l7-7 7 7" />
      </svg>
    </button>
  </div>
</template>

<script setup lang="ts">
/**
 * 公开只读分享页（方案 B：阅读器化）。
 *
 * 加载顺序刻意分三步：先取元信息（不带内容、不计数），再判断要不要密码，最后才取正文。
 * 令牌存 sessionStorage 而不是 URL query——URL 会进浏览器历史、Referer 和访问日志。
 *
 * 三个形态约束：
 *
 * 1. **固定浅色**：公开链接不跟随访客的系统主题，避免深色下 Markdown 对比度失控；
 * 2. **访问态只走 sessionStorage**：第三方 iframe 里 localStorage 可能被拦，token 不能被它拖累；
 *    目录折叠偏好是纯 UI 偏好，允许走 localStorage，读写失败一律静默降级；
 * 3. **不上登录态依赖**：除 `MessageRenderer` 的 `readonly` 分支外，页面不请求任何需要鉴权的接口。
 */
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import {
  fetchShareContent,
  fetchShareMeta,
  unlockShare,
  type ShareContent,
  type ShareMessage,
  type ShareMeta,
} from '@/api/chatShare'
import ShareBrandBar from '@/components/share/ShareBrandBar.vue'
import ShareGoneCard from '@/components/share/ShareGoneCard.vue'
import ShareLockCard from '@/components/share/ShareLockCard.vue'
import { useBranding } from '@/composables/useBranding'
import { copyToClipboard } from '@/utils/clipboard'
import { formatRemaining } from '@/utils/shareExpiry'
import { formatShareDateTime, formatShareMessageStamp, parseShareTime } from '@/utils/shareTime'
import {
  readTocMode,
  resolveDefaultTocMode,
  writeTocMode,
  type TocMode,
} from '@/utils/shareReaderToc'

// echarts / mermaid 体积大，渲染内核必须懒加载，不能压进分享页首屏包
const MessageRenderer = defineAsyncComponent(() => import('@/components/MessageRenderer.vue'))

type Phase = 'loading' | 'locked' | 'ready' | 'error'

/** 一轮问答：把快照里的 user / assistant 两条消息折叠成一张卡。 */
interface ShareTurn {
  index: number
  question: string
  answer: string
  created_at: string | null
}

const route = useRoute()
const shareId = computed(() => String(route.params.shareId || ''))

const phase = ref<Phase>('loading')
const meta = ref<ShareMeta | null>(null)
const content = ref<ShareContent | null>(null)
const unlocking = ref(false)
const unlockError = ref('')
const errorMessage = ref('')
const copied = ref('')

const tokenKey = computed(() => `share_token:${shareId.value}`)

/* ----------------------------- 品牌 ----------------------------- */
const { branding, loadBranding } = useBranding()
const brandName = computed(() => branding.value.product_name || 'NanZi AI Agent')

/* ----------------------------- 正文派生 ----------------------------- */
const turns = computed<ShareTurn[]>(() => {
  const out: ShareTurn[] = []
  for (const message of content.value?.messages || []) {
    if (message.role === 'user') {
      out.push({
        index: out.length + 1,
        question: message.content,
        answer: '',
        created_at: message.created_at,
      })
      continue
    }
    // assistant：并入上一轮；快照以 assistant 开头时单独成轮（问题为空），
    // 否则这段回答会整段消失
    if (out.length === 0) {
      out.push({ index: 1, question: '', answer: message.content, created_at: message.created_at })
    } else {
      const last = out[out.length - 1]
      if (last) last.answer = message.content
    }
  }
  return out
})

const agentName = computed(() => content.value?.agent_name || meta.value?.agent_name || '')

/**
 * 用户侧头像里的字：分享人显示名的首字。
 *
 * 分享快照里的 user 消息必然全部来自分享人本人（后端按 owner_user_id 过滤），
 * 所以这里放首字而不是真实头像——`ShareMeta` 也没有头像字段。与聊天页一致：
 * 用户消息右侧同样有头像，分享页缺一块会让左右失衡。
 */
const ownerInitial = computed(() => {
  const name = String(meta.value?.owner_display || '').trim()
  return name ? name.slice(0, 1) : '我'
})

const conversationAt = computed<string | null>(() => {
  const first = (content.value?.messages || []).find((m) => m.created_at)
  return first?.created_at || null
})
const conversationAtText = computed(() => formatShareDateTime(conversationAt.value))

/** 会话时长：首条到最后一条消息，只用于目录里的「6 轮 · 41 分钟」。 */
const turnSummary = computed(() => {
  const list = content.value?.messages || []
  const stamps = list
    .map((m: ShareMessage) => parseShareTime(m.created_at))
    .filter((value): value is Date => value !== null)
  const first = stamps[0]
  const last = stamps[stamps.length - 1]
  if (!first || !last) return `${turns.value.length} 轮`
  const spanMinutes = Math.round((last.getTime() - first.getTime()) / 60000)
  if (spanMinutes < 1) return `${turns.value.length} 轮`
  return `${turns.value.length} 轮 · ${spanMinutes} 分钟`
})

const shareCreatedAtText = computed(() => formatShareDateTime(meta.value?.created_at))

const expiryLabel = computed(() => {
  if (!meta.value?.expires_at) return '永久有效'
  return formatRemaining(meta.value.expires_at)
})
const expiryTitle = computed(() => {
  const exact = formatShareDateTime(meta.value?.expires_at)
  return exact ? `失效时间 ${exact}` : ''
})
/** 48 小时内到期就换琥珀色：访客可能刚收藏就失效，得让人看见。 */
const expirySoon = computed(() => {
  const target = parseShareTime(meta.value?.expires_at)
  if (!target) return false
  const diff = target.getTime() - Date.now()
  return diff > 0 && diff <= 48 * 3600 * 1000
})

/** 消息时间标签：同一轮问答的 user/assistant 共享同一个 created_at，一轮只打一次。 */
function turnStamp(turn: ShareTurn): string {
  const previous = turns.value[turn.index - 2]?.created_at || null
  return formatShareMessageStamp(turn.created_at, previous)
}

/* ----------------------------- 目录折叠 ----------------------------- */
const tocMode = ref<TocMode>('expand')
const floatingTocOpen = ref(false)

/** 窄屏（< 820px）：侧栏被 CSS 隐藏，目录整体改成顶栏浮层，与 `hidden` 共用同一套 UI。 */
const NARROW_MAX_WIDTH = 820
const isNarrow = ref(false)

function syncNarrow(): void {
  isNarrow.value = typeof window !== 'undefined' && window.innerWidth < NARROW_MAX_WIDTH
}

interface TocItem {
  index: number
  label: string
  summary: string
}

const tocItems = computed<TocItem[]>(() =>
  turns.value.map((turn) => {
    const question = (turn.question || '（无提问正文）').replace(/\s+/g, ' ').trim()
    return {
      index: turn.index,
      label: question.length > 26 ? `${question.slice(0, 26)}…` : question,
      summary: question.length > 56 ? `${question.slice(0, 56)}…` : question,
    }
  }),
)

function tocStorage(): Storage | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

function setTocMode(mode: TocMode): void {
  tocMode.value = mode
  floatingTocOpen.value = false
  writeTocMode(mode, tocStorage())
}

/** 目录折叠记忆中「用户是否显式选过」：选过就不再被窗口宽度覆盖。 */
let userChoseToc = false

function handleTocModeClick(mode: TocMode): void {
  userChoseToc = true
  setTocMode(mode)
}

/* ----------------------------- 滚动与当前轮 ----------------------------- */
const activeTurn = ref<number | null>(null)
const readProgress = ref(0)
const showBackTop = ref(false)
let observer: IntersectionObserver | null = null

function onWindowScroll(): void {
  const doc = document.documentElement
  const max = doc.scrollHeight - window.innerHeight
  readProgress.value = max > 0 ? Math.min(100, Math.max(0, (window.scrollY / max) * 100)) : 0
  showBackTop.value = window.scrollY > 240
}

function scrollToTop(): void {
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function jumpToTurn(index: number): void {
  floatingTocOpen.value = false
  const target = document.getElementById(`turn-${index}`)
  if (!target) return
  target.scrollIntoView({ block: 'start', behavior: 'smooth' })
}

/** 目录高亮：只认进入视口中段的卡片，避免「跳到某轮后上下两轮同时高亮」。 */
function setupTurnObserver(): void {
  observer?.disconnect()
  observer = null
  if (typeof IntersectionObserver === 'undefined') return
  observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue
        const index = Number((entry.target as HTMLElement).dataset.turn || 0)
        if (index) activeTurn.value = index
      }
    },
    { rootMargin: '-20% 0px -60% 0px' },
  )
  document.querySelectorAll<HTMLElement>('[data-turn]').forEach((el) => observer?.observe(el))
}

/* ----------------------------- 复制 / 打印 ----------------------------- */
async function copyText(text: string, marker: string): Promise<void> {
  const ok = await copyToClipboard(text)
  if (!ok) return
  copied.value = marker
  window.setTimeout(() => {
    if (copied.value === marker) copied.value = ''
  }, 1800)
}

function copyLink(): void {
  void copyText(window.location.href, 'link')
}

function copyTurn(turn: ShareTurn, kind: 'question' | 'answer'): void {
  const text = kind === 'question' ? turn.question : turn.answer
  if (!text) return
  void copyText(text, `${kind === 'question' ? 'q' : 'a'}-${turn.index}`)
}

function printPage(): void {
  window.print()
}

function reloadPage(): void {
  window.location.reload()
}

/* ----------------------------- 加载流程 ----------------------------- */
function readToken(): string {
  try {
    return sessionStorage.getItem(tokenKey.value) || ''
  } catch {
    return ''
  }
}

function writeToken(token: string): void {
  try {
    if (token) sessionStorage.setItem(tokenKey.value, token)
    else sessionStorage.removeItem(tokenKey.value)
  } catch {
    /* 隐私模式下 storage 可能不可用：退化为仅本次内存有效 */
  }
}

function markError(message: string): void {
  errorMessage.value = message
  phase.value = 'error'
}

async function loadContent(token?: string): Promise<void> {
  try {
    content.value = await fetchShareContent(shareId.value, token)
    phase.value = 'ready'
  } catch (error: any) {
    const status = error?.response?.status
    if (status === 401) {
      // 缓存的令牌可能已过期：清掉后回到密码卡片，而不是直接判失败
      writeToken('')
      phase.value = 'locked'
      return
    }
    if (status === 404) {
      markError('分享可能已被作废或已过期。')
      return
    }
    markError('加载失败，请稍后重试。')
  }
}

async function boot(): Promise<void> {
  if (!shareId.value) {
    markError('链接地址不完整。')
    return
  }
  try {
    meta.value = await fetchShareMeta(shareId.value)
  } catch (error: any) {
    const status = error?.response?.status
    markError(status === 404 ? '分享可能已被作废或已过期。' : '加载失败，请稍后重试。')
    return
  }

  if (meta.value.access_mode === 'public') {
    await loadContent()
    return
  }

  // 设密分享：先试上次解锁留下的令牌，401 才落回密码卡片
  const cached = readToken()
  if (cached) {
    await loadContent(cached)
    return
  }
  phase.value = 'locked'
}

/**
 * 密码卡片回传的密码。
 *
 * 输入框、显示/隐藏、大小写提示都由 `ShareLockCard` 自己管（文件分享页共用同一份），
 * 这里只负责换令牌和决定去哪一态。
 */
async function onUnlock(secret: string): Promise<void> {
  if (unlocking.value) return
  unlocking.value = true
  unlockError.value = ''
  try {
    const result = await unlockShare(shareId.value, secret)
    writeToken(result.token)
    await loadContent(result.token)
  } catch (error: any) {
    const status = error?.response?.status
    // 分享在这期间被作废/过期：留在密码卡片上没有意义，直接转到失效页
    if (status === 404) {
      markError('分享可能已被作废或已过期。')
      return
    }
    unlockError.value = status === 429 ? '输错次数过多，请 10 分钟后再试' : '密码不正确，请重新输入'
  } finally {
    unlocking.value = false
  }
}

/* ----------------------------- 生命周期 ----------------------------- */
/** 首屏按宽度 + 偏好定形态；窄屏再切宽屏时，用户没手动选过才跟随重算。 */
function applyViewportTocMode(): void {
  syncNarrow()
  if (userChoseToc) return
  tocMode.value = resolveDefaultTocMode(window.innerWidth, readTocMode(tocStorage()))
}

function handleResize(): void {
  applyViewportTocMode()
}

watch(
  () => content.value,
  (value) => {
    if (!value) return
    void nextTick(() => setupTurnObserver())
    document.title = value.title ? `${value.title} - ${brandName.value}` : brandName.value
  },
)

watch(
  () => tocMode.value,
  (mode) => {
    if (mode !== 'hidden') floatingTocOpen.value = false
  },
)

onMounted(() => {
  applyViewportTocMode()
  void loadBranding()
  window.addEventListener('scroll', onWindowScroll, { passive: true })
  window.addEventListener('resize', handleResize)
  onWindowScroll()
  void boot()
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
  window.removeEventListener('scroll', onWindowScroll)
  window.removeEventListener('resize', handleResize)
})
</script>

<style scoped>
/* 分享页固定浅色：公开链接不跟随访客的系统主题，避免深色下 Markdown 对比度失控 */
:deep(.markdown-body) {
  color: #1f2937;
  word-break: break-word;
}
:deep(.markdown-body table) {
  width: 100%;
  border-collapse: collapse;
}
:deep(.markdown-body th),
:deep(.markdown-body td) {
  border: 1px solid #e5e7eb;
  padding: 6px 10px;
  font-size: 12px;
}

/* ---------- 双列布局：收成图标条 / 完全收起时列宽必须跟着变 ---------- */
.doc-layout {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  align-items: start;
  transition: grid-template-columns 0.2s ease;
}
.doc-layout.toc-rail {
  grid-template-columns: 56px minmax(0, 1fr);
}
/* 收起时侧栏是 v-if 移除的，网格只剩正文一列——这里必须切回单列，
   否则正文会落进第 1 列（宽度 0）被压成竖排 */
.doc-layout.toc-hidden {
  grid-template-columns: minmax(0, 1fr);
}
@media (max-width: 820px) {
  .doc-layout,
  .doc-layout.toc-expand,
  .doc-layout.toc-rail,
  .doc-layout.toc-hidden {
    grid-template-columns: minmax(0, 1fr);
  }
  .toc-side {
    display: none;
  }
}

/* ---------- 目录 ---------- */
.toc-btn {
  display: grid;
  place-items: center;
  flex: none;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #9ca3af;
  cursor: pointer;
}
.toc-btn:hover {
  border-color: #1677ff;
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}

.toc-item {
  display: flex;
  gap: 7px;
  padding: 6px 8px;
  border-left: 2px solid transparent;
  border-radius: 8px;
  color: #6b7280;
  font-size: 11.5px;
  line-height: 1.45;
  text-decoration: none;
}
.toc-item b {
  flex: 0 0 14px;
  color: #9ca3af;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.toc-item span {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.toc-item:hover {
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}
.toc-item.is-active {
  border-left-color: #1677ff;
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
  font-weight: 600;
}

/* 图标条形态：只留序号，hover 浮出问题摘要 */
.toc-rail .toc-overview,
.toc-rail .toc-head-title,
.toc-rail .toc-item-label {
  display: none;
}
.toc-rail .toc-head {
  justify-content: center;
}
.toc-rail .toc-head .toc-btn {
  display: none;
}
.toc-rail .toc-side {
  overflow: visible;
  padding-left: 8px;
  padding-right: 8px;
}
.toc-rail .toc-item {
  position: relative;
  justify-content: center;
  gap: 0;
  border-left: 0;
  padding: 5px 0;
}
.toc-rail .toc-item b {
  display: grid;
  place-items: center;
  flex: none;
  width: 22px;
  height: 22px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  font-size: 10.5px;
}
.toc-rail .toc-item.is-active b {
  border-color: #1677ff;
  background: #1677ff;
  color: #fff;
}
.toc-rail .toc-item::after {
  content: attr(data-q);
  position: absolute;
  left: calc(100% + 10px);
  top: 50%;
  z-index: 30;
  width: 212px;
  padding: 7px 9px;
  transform: translateY(-50%);
  border: 1px solid #e5e7eb;
  border-radius: 9px;
  background: #fff;
  box-shadow: 0 12px 28px -14px rgba(16, 24, 40, 0.45);
  color: #374151;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.55;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.12s;
}
.toc-rail .toc-item:hover::after {
  opacity: 1;
}
.toc-rail-expand {
  display: none;
}
.toc-rail .toc-rail-expand {
  display: flex;
}

/* ---------- 顶栏控件 ---------- */
.chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2.5px 8px;
  border: 1px solid #e5e7eb;
  border-radius: 999px;
  background: #fff;
  color: #6b7280;
  font-size: 11px;
  font-weight: 600;
}
.chip-warn {
  border-color: #fde68a;
  background: #fffbeb;
  color: #b45309;
}

.toc-fab {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #6b7280;
  font-size: 10.5px;
  font-weight: 700;
  cursor: pointer;
}
.toc-fab:hover {
  border-color: #1677ff;
  color: #0958d9;
}

.toc-panel {
  position: absolute;
  left: 20px;
  right: 20px;
  top: calc(100% - 4px);
  z-index: 30;
  max-height: 360px;
  overflow-y: auto;
  padding: 6px;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 20px 44px -18px rgba(16, 24, 40, 0.35);
}
.toc-panel-item {
  display: flex;
  gap: 8px;
  padding: 7px 8px;
  border-radius: 8px;
  color: #374151;
  font-size: 12px;
  line-height: 1.45;
  text-decoration: none;
}
.toc-panel-item b {
  flex: 0 0 18px;
  color: #9ca3af;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.toc-panel-item span {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.toc-panel-item:hover {
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}

/* ---------- 每轮卡片里的复制按钮 ---------- */
.turn-tool {
  padding: 3.5px 9px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #6b7280;
  font-size: 10.5px;
  font-weight: 700;
  cursor: pointer;
}
.turn-tool:hover {
  border-color: #1677ff;
  color: #0958d9;
}

/* ---------- 打印 / 存为 PDF ---------- */
/* ---------- 轮次与气泡：与聊天页一致的左右对话 ---------- */
.turn {
  margin-bottom: 18px;
}

/* 轮次标记：默认只有一个浅灰编号。时间和复制按钮用 opacity 淡入而不是 display，
   否则鼠标划过会因为元素出现/消失而抖一下 */
.turn-mark {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 2px 5px;
  min-height: 14px;
  font-size: 10px;
  color: #9ca3af;
  font-variant-numeric: tabular-nums;
}
.turn-no {
  font-weight: 800;
  color: #c3cad6;
  letter-spacing: 0.02em;
}
.turn-time,
.turn-acts {
  opacity: 0;
  transition: opacity 0.15s;
}
.turn-acts {
  margin-left: auto;
  display: flex;
  gap: 4px;
}
.turn:hover .turn-time,
.turn:hover .turn-acts {
  opacity: 1;
}

.msg-row {
  display: flex;
  gap: 10px;
  width: 100%;
}
.msg-row + .msg-row {
  margin-top: 8px;
}
.msg-row-user {
  justify-content: flex-end;
}

.bubble-user {
  max-width: 85%;
  padding: 10px 14px;
  border-radius: 16px 16px 6px 16px;
  background: #1677ff;
  color: #fff;
  font-size: 13.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.bubble-ai {
  flex: 1;
  min-width: 0;
  max-width: calc(100% - 34px);
  padding: 12px 14px;
  border: 1px solid #eef0f5;
  border-radius: 16px 16px 16px 6px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 1px 3px rgba(16, 24, 40, 0.06);
}

.avatar-ai,
.avatar-user {
  display: grid;
  place-items: center;
  flex: 0 0 24px;
  width: 24px;
  height: 24px;
  margin-top: 4px;
  border-radius: 50%;
  font-size: 10px;
  font-weight: 800;
  user-select: none;
}
.avatar-ai {
  background: rgba(22, 119, 255, 0.1);
  color: #0958d9;
}
/* 与聊天页一致：渐变蓝底 + 分享人首字 */
.avatar-user {
  background: linear-gradient(135deg, #60a5fa, #3b82f6);
  color: #fff;
  font-size: 11px;
}

@media print {
  .turn-time {
    opacity: 1;
  }
  .turn-acts {
    display: none;
  }
  /* 打印时不保留任何浮层、固定定位与底色：气泡底色、进度条、回顶按钮都会脏页 */
  .toc-side,
  .toc-panel,
  .toc-fab,
  .turn-tool,
  [aria-label='回到顶部'] {
    display: none !important;
  }
  .doc-layout,
  .doc-layout.toc-expand,
  .doc-layout.toc-rail {
    display: block !important;
  }
  header {
    position: static !important;
    background: #fff !important;
    backdrop-filter: none !important;
  }
  article {
    break-inside: avoid;
    page-break-inside: avoid;
    box-shadow: none !important;
  }
  :deep(.markdown-body table) {
    display: table;
    width: 100% !important;
  }
  :deep(.markdown-body th),
  :deep(.markdown-body td) {
    white-space: normal !important;
  }
}
</style>
