<script setup lang="ts">
/**
 * MCP「其他 Header」每行的**值来源下拉**。
 *
 * 为什么把它收进下拉：每行平铺 `{ }`、🔑、清空、解绑、删除五个按钮时，值区被挤得
 * 只剩一条缝（长表达式根本看不清），按钮数量还随状态变，列不对齐、层级也混乱。
 * 这里只留一个入口，按当前状态列出可用动作，不适用的项置灰而不是消失——位置不跳动，
 * 也不容易误点。
 *
 * 组件本身**不碰业务状态**：解绑、清空、切换都由父组件处理（解绑要落库、切换要暂存原值），
 * 这里只负责「看起来对不对」和「点了通知谁」。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ChevronDownIcon } from '@heroicons/vue/24/outline'

export type HeaderSource = 'manual' | 'context' | 'cred'

const props = withDefaults(defineProps<{
  /** 当前值来源：自己填 / 上下文表达式 / 来自凭据 */
  source?: HeaderSource
  /** 「自己填」且值非空时才能清空 */
  hasValue?: boolean
  /** 切到凭据时暂存了原值，解绑后会自动还原——菜单里点明这一点 */
  hasStash?: boolean
  disabled?: boolean
}>(), {
  source: 'manual',
  hasValue: false,
  hasStash: false,
  disabled: false,
})

const emit = defineEmits<{
  (e: 'manual'): void
  (e: 'insert-context'): void
  (e: 'bind-credential'): void
  (e: 'change-credential'): void
  (e: 'clear'): void
  (e: 'unbind'): void
  (e: 'remove'): void
}>()

const triggerRef = ref<HTMLElement | null>(null)
const menuRef = ref<HTMLElement | null>(null)
const open = ref(false)
const pos = ref({ top: 0, left: 0 })

const sourceLabel = computed(() => {
  if (props.source === 'cred') return '凭据'
  if (props.source === 'context') return '上下文'
  return '自己填'
})

const triggerClass = computed(() => {
  if (props.source === 'cred') return 'bg-emerald-50 text-emerald-700 border-r-emerald-200 hover:bg-emerald-100'
  if (props.source === 'context') return 'bg-sky-50 text-sky-700 border-r-sky-200 hover:bg-sky-100'
  return 'bg-gray-50 text-gray-600 border-r-gray-200 hover:bg-gray-100'
})

function updatePosition() {
  const el = triggerRef.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  // 打开后必须量真实菜单高度：按来源写死的估算值（264/292）比实际菜单高很多，
  // 向上展开时 top = rect.top - height - 6 会在菜单与触发器之间留出一大段空白。
  const width = menuRef.value?.offsetWidth || 268
  const height = menuRef.value?.offsetHeight || (props.source === 'cred' ? 292 : 264)
  const spaceBelow = window.innerHeight - rect.bottom
  const top = spaceBelow < height && rect.top > height
    ? Math.max(12, rect.top - height - 6)
    : Math.min(window.innerHeight - height - 12, rect.bottom + 5)
  pos.value = {
    top,
    left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)),
  }
}

function toggleMenu() {
  if (props.disabled) return
  if (open.value) {
    open.value = false
    return
  }
  updatePosition()
  open.value = true
  void nextTick(updatePosition)
}

function close() {
  open.value = false
}

function pick(action: () => void) {
  open.value = false
  action()
}

/** 已绑定时是「更换」，未绑时是「来自凭据」——写成分支，别让 TS 收窄联合事件名。 */
function onCredentialAction() {
  if (props.source === 'cred') emit('change-credential')
  else emit('bind-credential')
}

function onDocumentClick(event: MouseEvent) {
  if (!open.value) return
  const target = event.target as Node | null
  if (target && (triggerRef.value?.contains(target) || menuRef.value?.contains(target))) return
  close()
}

function onKeydown(event: KeyboardEvent) {
  if (open.value && event.key === 'Escape') {
    event.stopPropagation()
    close()
  }
}

function onReposition() {
  if (open.value) updatePosition()
}

onMounted(() => {
  document.addEventListener('click', onDocumentClick, true)
  window.addEventListener('resize', onReposition)
  window.addEventListener('scroll', onReposition, true)
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick, true)
  window.removeEventListener('resize', onReposition)
  window.removeEventListener('scroll', onReposition, true)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="relative flex shrink-0 items-stretch">
    <button
      ref="triggerRef"
      type="button"
      :disabled="disabled"
      class="inline-flex items-center gap-1 border-0 border-r border-solid px-2 text-[10px] font-extrabold transition-colors disabled:cursor-not-allowed disabled:opacity-50"
      :class="triggerClass"
      :title="disabled ? '该行当前不可修改' : '值来源：切换、插入上下文属性、清空、解绑'"
      :aria-haspopup="true"
      :aria-expanded="open"
      @click.stop="toggleMenu"
    >
      {{ sourceLabel }}
      <ChevronDownIcon class="h-3 w-3 opacity-60" />
    </button>

    <Teleport to="body">
      <div
        v-if="open"
        ref="menuRef"
        class="fixed z-[9999] w-[268px] overflow-hidden rounded-xl border border-gray-200 bg-white p-1 shadow-xl"
        :style="{ top: `${pos.top}px`, left: `${pos.left}px` }"
        role="menu"
        @click.stop
      >
        <div class="px-2 pb-1 pt-2 text-[9px] font-extrabold uppercase tracking-wider text-gray-400">值来源</div>

        <button
          type="button"
          class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] transition-colors hover:bg-gray-100"
          :class="source !== 'cred' ? 'bg-sky-50 font-bold text-sky-800' : 'text-gray-700'"
          role="menuitemradio"
          :aria-checked="source !== 'cred'"
          @click="pick(() => emit('manual'))"
        >
          <span class="w-4 shrink-0 whitespace-nowrap text-center text-[10px]">{{ source !== 'cred' ? '✓' : '' }}</span>
          <span>自己填</span>
          <span class="ml-auto text-[9.5px] text-gray-400">{{ source === 'context' ? '上下文表达式' : '固定值' }}</span>
        </button>

        <button
          type="button"
          class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] text-gray-700 transition-colors hover:bg-gray-100"
          role="menuitem"
          @click="pick(() => emit('insert-context'))"
        >
          <span class="w-4 shrink-0 whitespace-nowrap text-center font-mono text-[10px] text-gray-500">{}</span>
          <span>插入上下文属性…</span>
        </button>

        <button
          type="button"
          class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] transition-colors hover:bg-gray-100"
          :class="source === 'cred' ? 'bg-emerald-50 font-bold text-emerald-700' : 'text-gray-700'"
          role="menuitemradio"
          :aria-checked="source === 'cred'"
          @click="pick(onCredentialAction)"
        >
          <span class="w-4 shrink-0 whitespace-nowrap text-center text-[10px]">{{ source === 'cred' ? '✓' : '🔑' }}</span>
          <span>{{ source === 'cred' ? '更换凭据…' : '来自凭据…' }}</span>
        </button>

        <div class="my-1 h-px bg-gray-100"></div>
        <div class="px-2 pb-1 text-[9px] font-extrabold uppercase tracking-wider text-gray-400">操作</div>

        <button
          type="button"
          :disabled="source === 'cred' || !hasValue"
          class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] transition-colors"
          :class="source === 'cred' || !hasValue
            ? 'cursor-not-allowed text-gray-300'
            : 'text-gray-700 hover:bg-gray-100'"
          role="menuitem"
          @click="pick(() => emit('clear'))"
        >
          <span class="w-4 shrink-0 whitespace-nowrap text-center text-[10px]">⌫</span>
          <span>清空值</span>
        </button>

        <button
          v-if="source === 'cred'"
          type="button"
          class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] text-gray-700 transition-colors hover:bg-gray-100"
          role="menuitem"
          @click="pick(() => emit('unbind'))"
        >
          <span class="w-4 shrink-0 whitespace-nowrap text-center text-[10px]">⏏</span>
          <span>解绑凭据</span>
          <span v-if="hasStash" class="ml-auto text-[9.5px] text-emerald-600">还原原值</span>
        </button>

        <button
          type="button"
          class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] text-rose-600 transition-colors hover:bg-rose-50"
          role="menuitem"
          @click="pick(() => emit('remove'))"
        >
          <span class="w-4 shrink-0 whitespace-nowrap text-center text-[10px]">🗑</span>
          <span>删除该行</span>
        </button>
      </div>
    </Teleport>
  </div>
</template>
