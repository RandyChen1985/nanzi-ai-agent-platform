<script setup lang="ts">
/**
 * 知识库连接中的唯一空态。
 *
 * RAGFlow 未确认连通时，页面上不再渲染旧工作台（包括上次拉到的缓存数据），
 * 只在这里说明当前状态与恢复路径。连接中沿用同一张卡片，避免先闪一下旧列表。
 *
 * 原型：prototypes/2026-12-26-knowledge-connection-failure.html。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useToast } from '../../composables/useToast'

type ConnectionStatus = 'checking' | 'disconnected'

type DiagnosisRow = {
  label: string
  value: string
  mono: boolean
  status?: 'ok' | 'missing'
}

const props = withDefaults(
  defineProps<{
    status: ConnectionStatus
    errorMessage?: string
    ragflowApiUrl?: string
    apiKeyConfigured?: boolean
  }>(),
  {
    errorMessage: '',
    ragflowApiUrl: '',
    apiKeyConfigured: false,
  },
)

const emit = defineEmits<{
  (e: 'retry'): void
}>()

const { showToast } = useToast()

const isChecking = computed(() => props.status === 'checking')
const displayUrl = computed(() => props.ragflowApiUrl?.trim() || '未配置')
const displayError = computed(() => String(props.errorMessage || '').trim() || '未返回具体错误信息')

const diagnosisRows = computed<DiagnosisRow[]>(() => [
  { label: '连接地址', value: displayUrl.value, mono: true },
  {
    label: 'API Key',
    value: props.apiKeyConfigured ? '已配置' : '未配置',
    mono: false,
    status: props.apiKeyConfigured ? 'ok' : 'missing',
  },
  { label: '错误信息', value: displayError.value, mono: true },
])

const diagnosticText = computed(() =>
  [
    'RAGFlow 连接诊断',
    `连接地址：${displayUrl.value}`,
    `API Key：${props.apiKeyConfigured ? '已配置' : '未配置'}`,
    `错误信息：${displayError.value}`,
  ].join('\n'),
)

const statusHeading = ref<HTMLElement | null>(null)
const guideOpen = ref(false)
const guideTrigger = ref<HTMLElement | null>(null)
const guidePanel = ref<HTMLElement | null>(null)
const guideCloseButton = ref<HTMLButtonElement | null>(null)
const copyNotice = ref('')
let previousBodyOverflow = ''

/** 重试 / 失败切换时把焦点移到状态标题，避免删除按钮后焦点掉回 body。 */
watch(
  () => props.status,
  async (next, previous) => {
    if (previous !== undefined && previous === next) return
    // 初次挂载的 checking 不抢焦点；断连后新挂载的空态仍要把焦点放到标题上
    if (previous === undefined && next !== 'disconnected') return
    if (guideOpen.value) await closeGuide(false)
    await nextTick()
    statusHeading.value?.focus({ preventScroll: true })
  },
  { immediate: true },
)

const guideFocusable = (): HTMLElement[] => {
  if (!guidePanel.value) return []
  return Array.from(
    guidePanel.value.querySelectorAll<HTMLElement>(
      'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.getClientRects().length > 0)
}

const onGuideKeydown = (event: KeyboardEvent) => {
  if (!guideOpen.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    void closeGuide()
    return
  }
  if (event.key !== 'Tab') return

  const items = guideFocusable()
  const first = items[0]
  const last = items[items.length - 1]
  if (!first || !last) {
    event.preventDefault()
    guidePanel.value?.focus()
    return
  }

  const active = document.activeElement
  if (!guidePanel.value?.contains(active)) {
    event.preventDefault()
    const target = event.shiftKey ? last : first
    target.focus()
  } else if (event.shiftKey && (active === first || active === guidePanel.value)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
  }
}

async function openGuide(event?: Event) {
  if (guideOpen.value) return
  const trigger = event?.currentTarget
  if (trigger instanceof HTMLElement) guideTrigger.value = trigger
  else guideTrigger.value = document.activeElement instanceof HTMLElement ? document.activeElement : null
  guideOpen.value = true
  previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  document.addEventListener('keydown', onGuideKeydown)
  await nextTick()
  guideCloseButton.value?.focus({ preventScroll: true })
}

async function closeGuide(restoreFocus = true) {
  if (!guideOpen.value) return
  guideOpen.value = false
  document.removeEventListener('keydown', onGuideKeydown)
  document.body.style.overflow = previousBodyOverflow

  const trigger = guideTrigger.value
  guideTrigger.value = null
  if (restoreFocus && trigger?.isConnected) {
    await nextTick()
    trigger.focus({ preventScroll: true })
  }
}

function fallbackCopy(text: string): boolean {
  const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.top = '-9999px'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()
  let copied = false
  try {
    copied = document.execCommand('copy')
  } catch {
    copied = false
  } finally {
    document.body.removeChild(textarea)
    if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true })
  }
  return copied
}

async function copyDiagnostics() {
  let copied = false
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(diagnosticText.value)
      copied = true
    } else {
      copied = fallbackCopy(diagnosticText.value)
    }
  } catch {
    copied = fallbackCopy(diagnosticText.value)
  }
  const message = copied ? '已复制诊断信息' : '复制失败，请手动选择诊断信息'
  // Toast 没有 live region；这里单独给读屏播报，并清一下让重复点击也能再次播报。
  copyNotice.value = ''
  await nextTick()
  copyNotice.value = message
  if (copied) showToast(message, 'success')
  else showToast(message, 'error')
}

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onGuideKeydown)
  if (guideOpen.value) document.body.style.overflow = previousBodyOverflow
})
</script>

<template>
  <section
    class="connection-state relative flex min-h-[calc(100vh-16rem)] items-center justify-center overflow-hidden rounded-2xl border border-gray-200 bg-white px-4 py-10 shadow-sm sm:px-6 md:py-14"
    :aria-busy="isChecking"
    :inert="guideOpen"
    aria-label="知识库引擎连接状态"
  >
    <div class="relative z-10 flex w-full max-w-[620px] flex-col items-center text-center">
      <div
        class="connection-art relative mb-6 flex items-start justify-center"
        :role="isChecking ? 'status' : 'img'"
        :aria-label="isChecking ? '正在连接知识库与 RAGFlow' : '知识库与 RAGFlow 之间的连接已中断'"
      >
        <div class="relative z-10 w-16 text-center sm:w-[78px]">
          <div class="connection-node mx-auto grid h-14 w-14 place-items-center rounded-2xl border border-blue-100 bg-gradient-to-br from-white to-blue-50/70 text-blue-700 sm:h-16 sm:w-16">
            <svg class="h-6 w-6 sm:h-7 sm:w-7" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" aria-hidden="true">
              <path d="M4.5 5.5h3.1v13.8H4.5zM9.7 4.5h3.1v14.8H9.7zM14.9 6.1l2.85.77-3.45 12.78-2.85-.77z" />
              <path d="M3.2 19.8h17.2" stroke-linecap="round" />
            </svg>
          </div>
          <span class="mt-1.5 block text-[10.5px] font-semibold text-gray-500 sm:text-[11.5px]">知识库</span>
        </div>

        <div class="relative z-10 mx-0.5 flex h-14 w-16 items-center gap-1 sm:h-16 sm:w-28" aria-hidden="true">
          <span class="connection-wire h-0.5 flex-1" :class="{ 'is-checking': isChecking }" />
          <span
            class="connection-break grid h-6 w-6 shrink-0 place-items-center rounded-full border"
            :class="isChecking ? 'border-blue-200 bg-blue-50 text-primary' : 'border-amber-200 bg-amber-50 text-amber-700'"
          >
            <span v-if="isChecking" class="connection-spinner h-3.5 w-3.5 rounded-full border-2 border-blue-200 border-t-primary" />
            <svg v-else class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true">
              <path d="M12 7.5v5.2M12 16.2h.01" />
            </svg>
          </span>
          <span class="connection-wire h-0.5 flex-1" :class="{ 'is-checking': isChecking }" />
        </div>

        <div class="relative z-10 w-16 text-center sm:w-[78px]">
          <div class="connection-node mx-auto grid h-14 w-14 place-items-center rounded-2xl border border-gray-200 bg-gradient-to-br from-white to-slate-50 text-slate-600 sm:h-16 sm:w-16">
            <svg class="h-6 w-6 sm:h-7 sm:w-7" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" aria-hidden="true">
              <rect x="4" y="4.3" width="16" height="6.2" rx="2" />
              <rect x="4" y="13.5" width="16" height="6.2" rx="2" />
              <path d="M7.8 7.4h.01M7.8 16.6h.01" stroke-width="2" stroke-linecap="round" />
            </svg>
          </div>
          <span class="mt-1.5 block text-[10.5px] font-semibold text-gray-500 sm:text-[11.5px]">RAGFlow</span>
        </div>
      </div>

      <h2
        ref="statusHeading"
        class="text-xl font-bold tracking-tight text-gray-900 focus:outline-none sm:text-[22px]"
        tabindex="-1"
      >
        {{ isChecking ? '正在连接知识库引擎…' : '知识库暂时无法使用' }}
      </h2>
      <p class="mt-2 max-w-[540px] text-sm leading-7 text-gray-500">
        {{ isChecking ? '正在确认 RAGFlow 服务状态，请稍候。' : '无法连接知识库引擎 RAGFlow。知识库、文档和检索暂不可用，请检查连接配置。' }}
      </p>

      <div v-if="!isChecking" class="mt-5 flex w-full max-w-[380px] flex-col gap-2.5 sm:max-w-none sm:flex-row sm:justify-center">
        <button
          type="button"
          class="inline-flex items-center justify-center gap-1.5 rounded-xl bg-primary px-4 py-2 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-primary/90"
          @click="emit('retry')"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M20 11a8 8 0 1 0-2.35 6.65M20 4.5V11h-6.5" />
          </svg>
          重新连接
        </button>
        <button
          type="button"
          class="inline-flex items-center justify-center rounded-xl border border-gray-200 bg-white px-4 py-2 text-sm font-semibold text-gray-600 transition-colors hover:border-gray-300 hover:bg-gray-50 hover:text-gray-800"
          @click="openGuide"
        >
          查看配置指引
        </button>
      </div>

      <details v-if="!isChecking" class="connection-diagnostics mt-3 w-full max-w-[566px] text-center">
        <summary class="mx-auto inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-semibold text-gray-500 transition-colors hover:bg-gray-50 hover:text-gray-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30">
          <span>查看连接诊断</span>
          <svg class="diagnostics-chevron h-3.5 w-3.5 transition-transform" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </summary>
        <div class="connection-diagnostic-body mt-2 rounded-xl border border-gray-200 bg-gray-50/70 px-4 py-3 text-left">
          <dl class="space-y-2.5">
            <div
              v-for="row in diagnosisRows"
              :key="row.label"
              class="grid grid-cols-[68px_minmax(0,1fr)] gap-2.5 text-xs leading-6 sm:grid-cols-[78px_minmax(0,1fr)]"
            >
              <dt class="text-gray-400">{{ row.label }}</dt>
              <dd class="min-w-0 whitespace-pre-wrap break-all text-gray-600" :class="{ 'font-mono text-[11.5px]': row.mono }">
                <span
                  v-if="row.status"
                  class="inline-flex items-center gap-1.5 font-semibold"
                  :class="row.status === 'ok' ? 'text-emerald-700' : 'text-amber-600'"
                >
                  <i class="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true"></i>{{ row.value }}
                </span>
                <span v-else>{{ row.value }}</span>
              </dd>
            </div>
          </dl>
          <button
            type="button"
            class="mt-2 inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11.5px] font-semibold text-gray-500 transition-colors hover:bg-gray-200/60 hover:text-gray-700"
            @click="copyDiagnostics"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true">
              <rect x="8" y="8" width="11" height="11" rx="2" />
              <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
            </svg>
            复制诊断信息
          </button>
        </div>
      </details>
      <p class="mt-3 text-[11px] leading-5 text-gray-400">
        连接恢复前不显示上次成功获取的数据，避免把旧内容当成当前状态。
      </p>
    </div>

    <Teleport to="body">
      <div v-if="guideOpen" class="fixed inset-0 z-[120]">
        <div class="absolute inset-0 bg-gray-900/45 backdrop-blur-[1px]" aria-hidden="true" @click="closeGuide()"></div>
        <aside
          ref="guidePanel"
          role="dialog"
          aria-modal="true"
          aria-labelledby="knowledge-connection-guide-title"
          class="connection-guide-panel absolute inset-y-0 right-0 flex w-full max-w-[460px] flex-col border-l border-gray-200 bg-white shadow-2xl focus:outline-none"
          tabindex="-1"
        >
          <header class="flex shrink-0 items-start justify-between gap-3 border-b border-gray-200 px-6 pb-4 pt-6">
            <div>
              <p class="mb-1 text-[11px] font-semibold tracking-[0.03em] text-gray-400">连接配置</p>
              <h3 id="knowledge-connection-guide-title" class="text-xl font-bold tracking-tight text-gray-900">恢复 RAGFlow 连接</h3>
            </div>
            <button
              ref="guideCloseButton"
              type="button"
              class="-mr-1 -mt-1 grid h-8 w-8 shrink-0 place-items-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
              aria-label="关闭配置指引"
              @click="closeGuide()"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" aria-hidden="true">
                <path d="m6 6 12 12M18 6 6 18" />
              </svg>
            </button>
          </header>

          <div class="min-h-0 flex-1 overflow-y-auto px-6 py-5">
            <p class="text-xs leading-6 text-gray-500">按下面 3 步检查。如果配置不在你手里，把连接诊断交给管理员。</p>

            <ol class="mt-4 space-y-4">
              <li class="relative pl-9">
                <span class="absolute left-0 top-0.5 grid h-6 w-6 place-items-center rounded-full border border-blue-200 bg-blue-50 text-[11px] font-bold text-primary">1</span>
                <div class="text-[13px] font-semibold text-gray-800">确认 RAGFlow 服务可访问</div>
                <p class="mt-1 text-xs leading-6 text-gray-500">在部署环境访问下方地址，确认 RAGFlow 已启动、网关没有拦截，并且返回了正常响应。</p>
                <span class="mt-2 inline-block max-w-full break-all rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1.5 font-mono text-[11.5px] leading-5 text-gray-600">{{ displayUrl }}</span>
              </li>
              <li class="relative pl-9">
                <span class="absolute left-0 top-0.5 grid h-6 w-6 place-items-center rounded-full border border-blue-200 bg-blue-50 text-[11px] font-bold text-primary">2</span>
                <div class="text-[13px] font-semibold text-gray-800">核对连接地址与 API Key</div>
                <p class="mt-1 text-xs leading-6 text-gray-500">管理员进入「系统配置」，确认 RAGFlow 地址、API Key 与当前服务一致后保存。</p>
              </li>
              <li class="relative pl-9">
                <span class="absolute left-0 top-0.5 grid h-6 w-6 place-items-center rounded-full border border-blue-200 bg-blue-50 text-[11px] font-bold text-primary">3</span>
                <div class="text-[13px] font-semibold text-gray-800">回到本页重新连接</div>
                <p class="mt-1 text-xs leading-6 text-gray-500">关闭本指引后点「重新连接」。只有引擎确认可用，才会重新显示你有权限查看的知识库。</p>
              </li>
            </ol>

            <div class="mt-5 rounded-xl border border-gray-200 bg-gray-50/70 px-4 py-3">
              <h4 class="text-xs font-semibold text-gray-700">当前连接</h4>
              <dl class="mt-2.5 space-y-2">
                <div
                  v-for="row in diagnosisRows"
                  :key="`guide-${row.label}`"
                  class="grid grid-cols-[68px_minmax(0,1fr)] gap-2.5 text-[11px] leading-5"
                >
                  <dt class="text-gray-400">{{ row.label }}</dt>
                  <dd class="min-w-0 whitespace-pre-wrap break-all text-gray-600" :class="{ 'font-mono': row.mono }">
                    <span
                      v-if="row.status"
                      class="inline-flex items-center gap-1.5 font-semibold"
                      :class="row.status === 'ok' ? 'text-emerald-700' : 'text-amber-600'"
                    >
                      <i class="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true"></i>{{ row.value }}
                    </span>
                    <span v-else>{{ row.value }}</span>
                  </dd>
                </div>
              </dl>
            </div>

            <div class="mt-3 flex gap-2 rounded-xl border border-blue-100 bg-blue-50/60 px-3 py-2.5 text-[11.5px] leading-6 text-slate-600">
              <svg class="mt-1 h-4 w-4 shrink-0 text-blue-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="9" />
                <path d="M12 10.5v5M12 7.5h.01" />
              </svg>
              <span>普通成员看不到系统配置时，可以直接复制诊断信息发给管理员。</span>
            </div>
          </div>

          <footer class="flex shrink-0 items-center gap-2 border-t border-gray-200 bg-gray-50/40 px-6 py-3">
            <button
              type="button"
              class="inline-flex items-center justify-center rounded-xl bg-primary px-3.5 py-2 text-[13px] font-semibold text-white transition-colors hover:bg-primary/90"
              @click="copyDiagnostics"
            >
              复制诊断信息
            </button>
            <button
              type="button"
              class="inline-flex items-center justify-center rounded-xl border border-gray-200 bg-white px-3.5 py-2 text-[13px] font-semibold text-gray-600 transition-colors hover:border-gray-300 hover:bg-gray-50"
              @click="closeGuide()"
            >
              关闭
            </button>
          </footer>
        </aside>
      </div>
    </Teleport>
  </section>

  <!-- 放在 inert 的 section 外：配置指引抽屉打开时复制按钮仍要能被读屏播报 -->
  <span class="sr-only" role="status" aria-live="polite" aria-atomic="true">{{ copyNotice }}</span>
</template>

<style scoped>
.connection-state::before {
  content: '';
  position: absolute;
  left: 50%;
  top: 39%;
  width: 480px;
  height: 270px;
  transform: translate(-50%, -50%);
  background: radial-gradient(ellipse, rgba(22, 119, 255, 0.07), rgba(22, 119, 255, 0) 68%);
  pointer-events: none;
}

.connection-art::before {
  content: '';
  position: absolute;
  left: 50%;
  top: 32px;
  width: 330px;
  height: 90px;
  transform: translate(-50%, -50%);
  background: radial-gradient(closest-side, rgba(22, 119, 255, 0.1), rgba(22, 119, 255, 0));
  filter: blur(2px);
  pointer-events: none;
}

.connection-node {
  box-shadow:
    0 12px 24px -18px rgba(22, 119, 255, 0.55),
    inset 0 1px 0 #fff;
}

.connection-wire {
  background: repeating-linear-gradient(90deg, #c3d2e5 0 5px, transparent 5px 10px);
}

.connection-wire.is-checking {
  background: repeating-linear-gradient(90deg, #90bcf8 0 5px, transparent 5px 10px);
  background-size: 20px 2px;
  animation: connection-wire-flow 1.15s linear infinite;
}

.connection-break {
  box-shadow: 0 0 0 4px #fff;
}

.connection-spinner {
  animation: connection-spin 0.8s linear infinite;
}

.connection-diagnostics summary {
  list-style: none;
}

.connection-diagnostics summary::-webkit-details-marker {
  display: none;
}

.connection-diagnostics[open] .diagnostics-chevron {
  transform: rotate(180deg);
}

.connection-guide-panel {
  animation: connection-drawer-in 0.22s cubic-bezier(0.16, 1, 0.3, 1) both;
}

@keyframes connection-spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes connection-wire-flow {
  to {
    background-position: 20px 0;
  }
}

@keyframes connection-drawer-in {
  from {
    transform: translateX(22px);
    opacity: 0.55;
  }
  to {
    transform: none;
    opacity: 1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .connection-wire.is-checking,
  .connection-spinner,
  .connection-guide-panel {
    animation: none !important;
  }

  .diagnostics-chevron {
    transition: none !important;
  }
}
</style>
