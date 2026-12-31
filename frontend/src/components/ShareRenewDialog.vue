<!--
  分享续期弹层：会话链接与文件链接共用。

  只负责收集「延长多久」并预览新到期时间，不发请求——确认后由宿主（SharedLinksPanel）
  按链接类型调对应接口，再用响应就地更新列表。这样两套列表的续期规则只有这一份，且
  请求失败时弹层保持打开，用户可以直接重试。
-->
<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-[1250] flex items-end justify-center bg-slate-900/35 backdrop-blur-[1px] sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="share-renew-title"
      @click.self="requestClose"
    >
      <div
        ref="panelRef"
        tabindex="-1"
        class="flex max-h-[92vh] w-full flex-col overflow-hidden rounded-t-2xl bg-white shadow-2xl outline-none dark:bg-gray-900 sm:max-w-[420px] sm:rounded-2xl"
      >
        <div class="flex items-start gap-2 border-b border-gray-100 px-4 py-3.5 dark:border-gray-800">
          <div class="min-w-0 flex-1">
            <h2 id="share-renew-title" class="text-[15px] font-extrabold text-gray-900 dark:text-gray-100">续期分享</h2>
            <p class="mt-1 truncate text-[11.5px] text-gray-500 dark:text-gray-400" :title="title">
              {{ typeLabel }} · {{ title }}
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-lg bg-gray-100 p-1.5 text-gray-500 hover:bg-gray-200 disabled:opacity-50 dark:bg-gray-800 dark:text-gray-400 dark:hover:bg-gray-700"
            aria-label="关闭"
            :disabled="busy"
            @click="requestClose"
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          <div class="flex items-center justify-between gap-2 rounded-xl border border-gray-100 bg-gray-50/80 px-3 py-2.5 dark:border-gray-800 dark:bg-gray-800/60">
            <div class="min-w-0">
              <p class="text-[10.5px] font-semibold text-gray-400">当前到期</p>
              <p class="mt-0.5 text-[12px] font-bold" :class="isExpired ? 'text-amber-700 dark:text-amber-400' : 'text-gray-700 dark:text-gray-200'">
                {{ currentExpiryText }}
              </p>
            </div>
          </div>

          <p class="mb-1.5 mt-3.5 text-[11.5px] font-bold text-gray-600 dark:text-gray-300">延长多久</p>
          <div class="flex flex-wrap gap-1.5" role="radiogroup" aria-label="延长时长">
            <button
              v-for="option in OPTIONS"
              :key="option.value"
              type="button"
              role="radio"
              :aria-checked="choice === option.value"
              class="rounded-lg border px-3 py-1.5 text-[12px] font-semibold transition-colors disabled:opacity-50"
              :class="choice === option.value
                ? 'border-primary bg-primary/5 font-bold text-primary ring-1 ring-primary'
                : 'border-gray-200 bg-white text-gray-600 hover:border-primary/30 hover:bg-primary/5 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300'"
              :disabled="busy"
              @click="choice = option.value"
            >
              {{ option.label }}
            </button>
          </div>

          <div v-if="choice === 'custom'" class="mt-2 flex gap-2">
            <input
              v-model="customValue"
              type="number"
              min="1"
              step="1"
              inputmode="numeric"
              aria-label="自定义时长"
              class="h-9 min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-2.5 text-[12.5px] font-semibold text-gray-700 focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/15 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              :disabled="busy"
            />
            <select
              v-model="customUnit"
              aria-label="自定义单位"
              class="h-9 w-[84px] shrink-0 rounded-lg border border-gray-200 bg-white px-2 text-[12.5px] font-semibold text-gray-700 focus:border-primary focus:outline-none disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              :disabled="busy"
            >
              <option value="hour">小时</option>
              <option value="day">天</option>
            </select>
          </div>

          <div
            class="mt-3.5 rounded-xl border px-3 py-2.5"
            :class="preview.valid
              ? 'border-primary/20 bg-gradient-to-b from-blue-50/70 to-blue-50/30 dark:border-primary/25 dark:from-primary/10 dark:to-primary/5'
              : 'border-red-200 bg-red-50/60 dark:border-red-900/50 dark:bg-red-950/20'"
          >
            <p class="text-[10.5px] font-bold tracking-wide" :class="preview.valid ? 'text-blue-700/70 dark:text-blue-300/70' : 'text-red-600 dark:text-red-400'">续期后</p>
            <template v-if="preview.valid">
              <div class="mt-1 flex flex-wrap items-center gap-1.5">
                <span class="text-[12px] font-semibold text-slate-400 line-through">{{ formatFull(expiresAt) }}</span>
                <span class="text-[12px] font-bold text-blue-300">→</span>
                <span class="text-[13.5px] font-bold text-primary">{{ preview.at ? formatFull(preview.at) : '永久有效' }}</span>
              </div>
              <p class="mt-1 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">{{ preview.note }}</p>
            </template>
            <p v-else class="mt-1 text-[11.5px] font-semibold text-red-600 dark:text-red-400">{{ preview.error }}</p>
          </div>

          <div class="mt-2.5 space-y-1">
            <p class="flex items-start gap-1.5 text-[11px] leading-relaxed text-gray-400">
              <svg class="mt-0.5 shrink-0 text-emerald-500" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5" /></svg>
              链接地址和访问密码都不变，不用重新发给访客。
            </p>
            <p v-if="isExpired" class="flex items-start gap-1.5 text-[11px] leading-relaxed text-gray-400">
              <svg class="mt-0.5 shrink-0 text-emerald-500" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5" /></svg>
              已过期的链接续期成功后立即恢复访问。
            </p>
          </div>
        </div>

        <div class="flex gap-2 border-t border-gray-100 px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] dark:border-gray-800 sm:pb-3">
          <button
            type="button"
            class="flex-1 rounded-lg border border-gray-200 bg-white px-3 py-2 text-[12.5px] font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-gray-800"
            :disabled="busy"
            @click="requestClose"
          >取消</button>
          <button
            type="button"
            class="flex-[1.7] rounded-lg bg-primary px-3 py-2 text-[12.5px] font-bold text-white shadow-sm shadow-primary/30 hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="busy || !preview.valid"
            @click="submit"
          >{{ busy ? '续期中…' : '确认续期' }}</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';

import type { ShareExpiryPayload } from '@/api/chatShare';
import {
  deriveShareStatus,
  formatRemaining,
  resolveRenewedExpiry,
  type ExpiryChoice,
  type ShareStatus,
} from '@/utils/shareExpiry';

type Choice = '1d' | '7d' | '30d' | 'custom' | 'permanent';

const OPTIONS: { value: Choice; label: string }[] = [
  { value: '1d', label: '1 天' },
  { value: '7d', label: '7 天' },
  { value: '30d', label: '30 天' },
  { value: 'custom', label: '自定义' },
  { value: 'permanent', label: '转为永久' },
];

const props = withDefaults(
  defineProps<{
    open: boolean;
    title: string;
    typeLabel: string;
    expiresAt: string | null;
    status: ShareStatus;
    busy?: boolean;
  }>(),
  { busy: false },
);

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'confirm', expiry: ShareExpiryPayload): void;
}>();

const choice = ref<Choice>('7d');
const customValue = ref<number | string>(7);
const customUnit = ref<'hour' | 'day'>('day');
const panelRef = ref<HTMLElement | null>(null);
const now = ref(new Date());
let clockTimer: number | null = null;
let previousFocus: HTMLElement | null = null;
let appRoot: HTMLElement | null = null;

function reset(): void {
  choice.value = '7d';
  customValue.value = 7;
  customUnit.value = 'day';
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      reset();
      activate();
    } else {
      deactivate();
    }
  },
  { immediate: true },
);

/** 展示状态以本地时间兜底：服务端列表的 status 可能还没刷新到「已过期」。 */
const effectiveStatus = computed<ShareStatus>(() =>
  deriveShareStatus({ status: props.status, expires_at: props.expiresAt }, now.value),
);
const isExpired = computed(() => effectiveStatus.value === 'expired');

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

/** 完整到期时间，如 2027-01-07 08:26；null 表示永久。 */
function formatFull(value: string | Date | null | undefined): string {
  if (!value) return '永久有效';
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '永久有效';
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const currentExpiryText = computed(() => {
  if (!props.expiresAt) return '永久有效';
  if (isExpired.value) return `${formatFull(props.expiresAt)} · 已过期`;
  return `${formatFull(props.expiresAt)} · ${formatRemaining(props.expiresAt, now.value)}`;
});

const customError = computed(() => {
  if (choice.value !== 'custom') return '';
  const value = Number(customValue.value);
  if (!Number.isInteger(value) || value <= 0) return '请输入大于 0 的整数';
  const high = customUnit.value === 'hour' ? 24 * 365 : 365;
  if (value > high) {
    return customUnit.value === 'hour'
      ? `小时数需在 1-${high} 之间`
      : `天数需在 1-${high} 之间`;
  }
  return '';
});

const durationLabel = computed(() => {
  if (choice.value === '1d') return '1 天';
  if (choice.value === '7d') return '7 天';
  if (choice.value === '30d') return '30 天';
  if (choice.value === 'permanent') return '永久';
  return `${customValue.value} ${customUnit.value === 'hour' ? '小时' : '天'}`;
});

const expiryChoice = computed<ExpiryChoice>(() => {
  if (choice.value === 'permanent') return { mode: 'permanent' };
  if (choice.value === 'custom') {
    return {
      mode: 'custom',
      value: Number(customValue.value),
      unit: customUnit.value,
    };
  }
  const preset = choice.value === '1d' ? '24h' : choice.value;
  return { mode: 'preset', preset };
});

const preview = computed<{ valid: true; at: Date | null; note: string } | { valid: false; error: string }>(() => {
  if (customError.value) return { valid: false, error: customError.value };
  if (choice.value === 'permanent') {
    return {
      valid: true,
      at: null,
      note: '此链接将不再自动过期，之后仍可随时作废。',
    };
  }
  const at = resolveRenewedExpiry(props.expiresAt, expiryChoice.value, now.value);
  if (!at) return { valid: false, error: '请输入有效的延长时间' };
  return {
    valid: true,
    at,
    note: isExpired.value
      ? `链接当前已过期，从当前时间起顺延 ${durationLabel.value}，确认后立即恢复访问。`
      : `在原到期时间基础上顺延 ${durationLabel.value}，不吞掉剩余有效期。`,
  };
});

function requestClose(): void {
  if (props.busy) return;
  emit('close');
}

function submit(): void {
  if (props.busy || !preview.value.valid) return;
  emit('confirm', expiryChoice.value);
}

/**
 * 打开时把焦点移入弹层并禁用背景；关闭时恢复触发元素。
 *
 * 弹层 Teleport 到 body，与应用根节点 #app 是兄弟：把 #app 标成 inert 不会禁用弹层自身。
 * 同时拦截 Tab 做焦点循环，兼容不支持 inert 的旧环境。
 */
function activate(): void {
  previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  appRoot = document.getElementById('app');
  appRoot?.setAttribute('inert', '');
  now.value = new Date();
  if (clockTimer === null) {
    clockTimer = window.setInterval(() => {
      now.value = new Date();
    }, 30000);
  }
  void nextTick(() => panelRef.value?.focus());
}

function deactivate(): void {
  if (clockTimer !== null) {
    window.clearInterval(clockTimer);
    clockTimer = null;
  }
  appRoot?.removeAttribute('inert');
  appRoot = null;
  const target = previousFocus;
  previousFocus = null;
  if (target && target.isConnected) target.focus();
}

function focusableItems(): HTMLElement[] {
  const panel = panelRef.value;
  if (!panel) return [];
  return Array.from(
    panel.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
    ),
  );
}

function onKeydown(event: KeyboardEvent): void {
  if (!props.open) return;
  if (event.key === 'Escape') {
    if (event.isComposing) return;
    // 与其它分享弹窗一致：捕获阶段消费，避免同一次 Esc 连带关闭下面的浮层/抽屉。
    event.preventDefault();
    event.stopImmediatePropagation();
    requestClose();
    return;
  }
  if (event.key !== 'Tab') return;
  const panel = panelRef.value;
  if (!panel) return;
  const items = focusableItems();
  const first = items[0];
  const last = items[items.length - 1];
  if (!first || !last) {
    event.preventDefault();
    panel.focus();
    return;
  }
  const active = document.activeElement;
  if (event.shiftKey) {
    if (active === first || !panel.contains(active)) {
      event.preventDefault();
      last.focus();
    }
  } else if (active === last || !panel.contains(active)) {
    event.preventDefault();
    first.focus();
  }
}

onMounted(() => document.addEventListener('keydown', onKeydown, true));
onUnmounted(() => {
  document.removeEventListener('keydown', onKeydown, true);
  deactivate();
});
</script>
