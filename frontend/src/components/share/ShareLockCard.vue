<template>
  <!-- 需要访问密码的分享：会话页与文件页共用同一套交互 -->
  <div class="w-full max-w-[420px] overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm">
    <div class="border-b border-gray-100 bg-[#fbfcfe]">
      <ShareBrandBar :badge="badge" :hide-brand="hideBrand" />
    </div>

    <form class="px-5 pb-5 pt-5" @submit.prevent="submit">
      <h1 class="text-[15px] font-extrabold text-gray-900">这个分享受密码保护</h1>
      <p class="mt-1.5 line-clamp-2 text-[11.5px] leading-relaxed text-gray-500">
        {{ title || '对方给你分享了一段内容' }}
        <template v-if="ownerDisplay"> · 由 <b class="font-bold text-gray-700">{{ ownerDisplay }}</b> 分享</template>
      </p>

      <div class="relative mt-3.5">
        <input
          ref="inputEl"
          v-model="secret"
          :type="visible ? 'text' : 'password'"
          autocomplete="one-time-code"
          aria-label="访问密码"
          :aria-invalid="Boolean(error)"
          placeholder="请输入访问密码"
          class="h-[42px] w-full rounded-[10px] border px-3 pr-[64px] text-center font-mono text-[14px] tracking-[0.18em] text-gray-800 outline-none transition-shadow focus:border-primary focus:shadow-[0_0_0_3px_rgba(22,119,255,0.10)]"
          :class="error ? 'border-red-300' : 'border-gray-200'"
          @keyup="syncCapsLock"
        />
        <button
          type="button"
          class="absolute right-2 top-1/2 -translate-y-1/2 rounded-md px-1.5 py-1 text-[11px] font-bold text-gray-500 hover:text-primary"
          @click="visible = !visible"
        >{{ visible ? '隐藏' : '显示' }}</button>
      </div>

      <p v-if="error" class="mt-2 flex items-start gap-1 text-[11px] leading-relaxed text-red-600">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="mt-0.5 shrink-0">
          <circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16.5v.5" />
        </svg>
        {{ error }}
      </p>
      <p v-if="capsLockOn" class="mt-1.5 text-[11px] text-amber-700">大写锁定已开启，请注意密码大小写。</p>

      <button
        type="submit"
        class="mt-3 h-[42px] w-full rounded-[10px] bg-primary text-[13px] font-bold text-white disabled:opacity-60"
        :disabled="busy || !secret.trim()"
      >{{ busy ? '验证中…' : submitLabel }}</button>

      <div class="mt-3.5 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-gray-100 pt-3 text-[10.5px] text-gray-500">
        <span>🔒 验证通过后 12 小时内免重复输入</span>
        <span v-if="expiryLabel">· {{ expiryLabel }}</span>
      </div>
      <p v-if="ownerDisplay" class="mt-1.5 text-[10.5px] leading-relaxed text-gray-400">
        拿不到密码？请联系分享人 <b class="font-bold text-gray-600">{{ ownerDisplay }}</b> 重新获取；连续输错 5 次需等待 10 分钟。
      </p>
    </form>
  </div>
</template>

<script setup lang="ts">
/**
 * 设密分享的密码卡片（会话页与文件页共用）。
 *
 * 密钥输入的两个细节刻意放在这里而不是各页面：`autofocus`（否则访客还要点一下输入框）
 * 与「显示密码」（密码是 8 位随机串，看不见时抄错一位就得重试，且 5 次后会锁 10 分钟）。
 */
import { nextTick, onMounted, ref, watch } from 'vue'

import ShareBrandBar from './ShareBrandBar.vue'

const props = withDefaults(
  defineProps<{
    /** 被分享内容的标题（文件名 / 会话标题）。 */
    title?: string
    ownerDisplay?: string
    /** 剩余有效期文案，例如「剩余 1 天 3 小时」。 */
    expiryLabel?: string
    /** 主按钮文案：「查看会话」/「打开文件」。 */
    submitLabel?: string
    /** 顶部徽标文案。 */
    badge?: string
    /** 父级回传的错误文案（密码错 / 429 / 已失效）。 */
    error?: string
    busy?: boolean
    /**
     * 隐藏平台品牌（文件分享的「纯净页」）。
     *
     * 必须在**密码卡**上生效：访客看到的第一个界面就是这张卡，如果它还带着 logo 与产品名，
     * 「不暴露平台」这件事就已经漏了——而这恰恰是分享人开纯净页最主要的目的。
     */
    hideBrand?: boolean
  }>(),
  {
    title: '',
    ownerDisplay: '',
    expiryLabel: '',
    submitLabel: '查看内容',
    badge: '需要密码',
    error: '',
    busy: false,
    hideBrand: false,
  },
)

const emit = defineEmits<{ (e: 'submit', secret: string): void }>()

const secret = ref('')
const visible = ref(false)
const capsLockOn = ref(false)
const inputEl = ref<HTMLInputElement | null>(null)

function focus(): void {
  void nextTick(() => inputEl.value?.focus())
}

function submit(): void {
  const value = secret.value.trim()
  if (!value || props.busy) return
  emit('submit', value)
}

function syncCapsLock(event: KeyboardEvent): void {
  try {
    capsLockOn.value = event.getModifierState?.('CapsLock') || false
  } catch {
    capsLockOn.value = false
  }
}

// 父级把错误塞回来时：清空输入并重新聚焦，避免访客在旧密码上继续改一位
watch(
  () => props.error,
  (value) => {
    if (!value) return
    secret.value = ''
    focus()
  },
)

onMounted(focus)
</script>
