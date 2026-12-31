<script setup lang="ts">
/**
 * 智能体头像选择弹框（字段内「更多」打开）。
 *
 * 只负责「选一个预设」：分组标签、搜索、网格、草稿态、焦点与滚动管理。
 * 过滤与选中判定都在 `@/utils/agentAvatarLibrary` 的纯函数里，Node 可直接跑测试。
 *
 * 交互口径（与 2026-12-31 原型一致）：
 * - 打开时重置到「全部」、清空搜索，并聚焦当前选中的图标（自定义外链时聚焦搜索框）；
 * - 点图标只改草稿；点「使用这个头像」才 emit confirm（官方默认 emit 空串，表示继承全局）；
 * - 取消 / Esc / 点遮罩只 emit close，不修改表单；关闭后把焦点还给触发按钮；
 * - Esc 在本层 stopPropagation，避免背后的智能体编辑抽屉也被一起关掉。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { PRESET_AGENT_AVATARS, type PresetAgentAvatar } from '@/utils/presetAgentAvatars';
import {
  buildAgentAvatarGroupTabs,
  filterAgentAvatars,
  findAgentAvatarPresetIdByValue,
  getAgentAvatarGroupName,
  type AgentAvatarGroupFilter,
  type AgentAvatarGroupTab,
} from '@/utils/agentAvatarLibrary';

const props = withDefaults(
  defineProps<{
    visible: boolean;
    /** 表单里当前的头像地址；空串表示继承全局形象 */
    modelValue?: string;
    title?: string;
  }>(),
  {
    modelValue: '',
    title: '选择智能体头像',
  },
);

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'confirm', value: string): void;
}>();

type AvatarGroupTabId = AgentAvatarGroupFilter;

const presetById = new Map<string, PresetAgentAvatar>(
  PRESET_AGENT_AVATARS.map((preset) => [preset.id, preset]),
);

const activeGroup = ref<AvatarGroupTabId>('all');
const query = ref('');
const draftId = ref<string | null>(null);
const gridRef = ref<HTMLElement | null>(null);
const bodyRef = ref<HTMLElement | null>(null);
const searchRef = ref<HTMLInputElement | null>(null);
const dialogRef = ref<HTMLElement | null>(null);

let previousActive: HTMLElement | null = null;
let previousBodyOverflow: string | null = null;

const groupTabs = computed<AgentAvatarGroupTab[]>(() =>
  buildAgentAvatarGroupTabs(PRESET_AGENT_AVATARS),
);

const draftPreset = computed<PresetAgentAvatar | null>(() =>
  draftId.value ? presetById.get(draftId.value) ?? null : null,
);

const filteredPresets = computed(() =>
  filterAgentAvatars(PRESET_AGENT_AVATARS, activeGroup.value, query.value),
);

const isSearching = computed(() => query.value.trim().length > 0);

const allSearchCount = computed(() =>
  isSearching.value ? filterAgentAvatars(PRESET_AGENT_AVATARS, 'all', query.value).length : 0,
);

const bodyTitle = computed(() => {
  if (isSearching.value) return `搜索结果「${query.value.trim()}」`;
  return activeGroup.value === 'all' ? '全部图标' : getAgentAvatarGroupName(activeGroup.value);
});

/** 当前分组搜不到、但其它分组有结果时，给一个「去全部里看」的入口。 */
const emptyCrossGroupCount = computed(() =>
  isSearching.value && activeGroup.value !== 'all' ? allSearchCount.value : 0,
);

const currentName = computed(() => {
  const preset = draftPreset.value;
  if (!preset) return '尚未选择图标';
  return preset.isDefault ? '官方默认（继承全局形象）' : preset.name;
});

const currentNote = computed(() => {
  const preset = draftPreset.value;
  if (!preset) return '点上方任意图标进行选择';
  return preset.isDefault
    ? '清空头像，继承全局 AI 形象'
    : `${getAgentAvatarGroupName(preset.group)} · 确认后写入头像地址`;
});

/* ── 焦点与滚动 ─────────────────────────── */
function getFocusableElements(): HTMLElement[] {
  const root = dialogRef.value;
  if (!root) return [];
  return Array.from(
    root.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.offsetParent !== null);
}

function focusCurrentSelection(): void {
  const selected = gridRef.value?.querySelector<HTMLElement>(
    '[data-avatar-option][aria-pressed="true"]',
  );
  if (selected) {
    selected.focus({ preventScroll: true });
    return;
  }
  searchRef.value?.focus({ preventScroll: true });
}

function restoreAfterClose(): void {
  if (previousBodyOverflow !== null) {
    document.body.style.overflow = previousBodyOverflow;
    previousBodyOverflow = null;
  }
  const target = previousActive;
  previousActive = null;
  if (target && document.contains(target)) {
    target.focus({ preventScroll: true });
  }
}

function handleVisibleChange(visible: boolean): void {
  if (visible) {
    if (typeof document === 'undefined') return;
    activeGroup.value = 'all';
    query.value = '';
    draftId.value = findAgentAvatarPresetIdByValue(PRESET_AGENT_AVATARS, props.modelValue);
    previousActive = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    previousBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    void nextTick(() => {
      focusCurrentSelection();
    });
    return;
  }
  restoreAfterClose();
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    emit('close');
    return;
  }
  if (event.key !== 'Tab') return;
  const focusable = getFocusableElements();
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (!first || !last) return;
  const activeElement = document.activeElement as HTMLElement | null;
  if (event.shiftKey && (activeElement === first || activeElement === dialogRef.value)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

/* ── 过滤与选择 ─────────────────────────── */
function scrollBodyToTop(): void {
  if (bodyRef.value) bodyRef.value.scrollTop = 0;
}

function selectDraft(preset: PresetAgentAvatar): void {
  draftId.value = preset.id;
}

function selectGroup(groupId: AvatarGroupTabId): void {
  activeGroup.value = groupId;
  scrollBodyToTop();
}

function handleSearchInput(): void {
  scrollBodyToTop();
}

function clearSearch(): void {
  query.value = '';
  scrollBodyToTop();
  searchRef.value?.focus();
}

function viewAllResults(): void {
  activeGroup.value = 'all';
  scrollBodyToTop();
}

function handleConfirm(): void {
  if (!draftPreset.value) return;
  emit('confirm', draftPreset.value.isDefault ? '' : draftPreset.value.url);
  emit('close');
}

watch(() => props.visible, handleVisibleChange, { immediate: true });
onBeforeUnmount(restoreAfterClose);
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="avatar-picker-overlay fixed inset-0 z-[12000] flex items-center justify-center bg-black/50 p-0 backdrop-blur-[6px] md:p-4"
      @click.self="emit('close')"
      @keydown="handleKeydown"
    >
      <section
        ref="dialogRef"
        role="dialog"
        aria-modal="true"
        aria-labelledby="agentAvatarPickerTitle"
        tabindex="-1"
        class="avatar-picker-panel flex h-full w-full flex-col overflow-hidden bg-white shadow-2xl outline-none md:h-[min(720px,calc(100vh_-_32px))] md:w-[min(900px,100%)] md:rounded-[20px]"
      >
        <header class="flex shrink-0 items-start justify-between gap-4 px-4 pb-3.5 pt-5 md:px-6">
          <div>
            <h2
              id="agentAvatarPickerTitle"
              class="text-[18px] font-bold leading-7 tracking-[-0.01em] text-gray-900"
            >
              {{ title }}
            </h2>
            <p class="mt-1 text-[12.5px] leading-relaxed text-gray-500">
              {{ PRESET_AGENT_AVATARS.length }} 个图标按使用场景分组；选中后点「使用这个头像」才会写回表单。
            </p>
          </div>
          <button
            type="button"
            class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
            aria-label="关闭图标选择"
            @click="emit('close')"
          >
            <svg
              class="h-4 w-4"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linecap="round"
              aria-hidden="true"
            >
              <path d="M3.5 3.5l9 9M12.5 3.5l-9 9" />
            </svg>
          </button>
        </header>

        <div class="flex shrink-0 items-center gap-3 px-4 pb-3 md:px-6">
          <div class="relative min-w-0 flex-1 md:max-w-[380px]">
            <svg
              class="pointer-events-none absolute left-3 top-1/2 h-[15px] w-[15px] -translate-y-1/2 text-gray-400"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              aria-hidden="true"
            >
              <circle cx="10.5" cy="10.5" r="6.3" />
              <path d="M15.2 15.2l5.3 5.3" />
            </svg>
            <input
              ref="searchRef"
              v-model="query"
              type="search"
              placeholder="搜索图标，如：数据、客服、文档"
              autocomplete="off"
              aria-label="搜索图标"
              class="h-9 w-full rounded-lg border border-gray-200 bg-white pl-[34px] pr-9 text-[13px] text-gray-700 outline-none placeholder:text-gray-400 focus:border-primary/60 focus:ring-2 focus:ring-primary/20"
              @input="handleSearchInput"
            />
            <button
              v-if="query"
              type="button"
              class="absolute right-1.5 top-1/2 flex h-[22px] w-[22px] -translate-y-1/2 items-center justify-center rounded-full bg-gray-100 text-sm leading-none text-gray-500 hover:bg-gray-200 hover:text-gray-700"
              aria-label="清空搜索"
              @click="clearSearch"
            >
              ×
            </button>
          </div>
          <span
            class="ml-auto shrink-0 pr-0.5 text-xs tabular-nums text-gray-400"
            aria-live="polite"
          >
            {{ isSearching ? '匹配' : '共' }} {{ filteredPresets.length }} 个
          </span>
        </div>

        <div
          class="flex shrink-0 flex-wrap gap-1.5 px-4 pb-3.5 md:px-6"
          role="group"
          aria-label="图标分组"
        >
          <button
            v-for="tab in groupTabs"
            :key="tab.id"
            type="button"
            :aria-pressed="activeGroup === tab.id"
            class="inline-flex h-[30px] items-center gap-1.5 rounded-full border border-transparent px-3 text-[12.5px] transition-colors"
            :class="
              activeGroup === tab.id
                ? 'bg-primary font-semibold text-white'
                : 'bg-[#f3f6fa] text-gray-600 hover:bg-gray-200/70'
            "
            @click="selectGroup(tab.id)"
          >
            {{ tab.name }}
            <span
              class="text-[11px] tabular-nums"
              :class="activeGroup === tab.id ? 'opacity-80' : 'opacity-60'"
            >
              {{ tab.count }}
            </span>
          </button>
        </div>

        <div
          ref="bodyRef"
          class="min-h-0 flex-1 overflow-y-auto overscroll-contain border-t border-gray-100 bg-gradient-to-b from-[#fbfcff] to-white px-4 pb-5 pt-4 md:px-6"
        >
          <div class="mb-2.5 flex items-baseline gap-2 pl-0.5">
            <b class="text-[13px] font-semibold text-gray-800">{{ bodyTitle }}</b>
            <span class="text-[11.5px] text-gray-400">{{ filteredPresets.length }} 个</span>
          </div>

          <div
            v-if="filteredPresets.length"
            ref="gridRef"
            class="grid grid-cols-4 gap-x-1.5 gap-y-1 sm:grid-cols-5 md:grid-cols-8 lg:grid-cols-10"
          >
            <button
              v-for="preset in filteredPresets"
              :key="preset.id"
              type="button"
              data-avatar-option
              :aria-pressed="draftId === preset.id"
              :aria-label="preset.name"
              :title="preset.name"
              class="group flex flex-col items-center gap-1.5 rounded-xl border px-1 pb-2 pt-2.5 transition-colors"
              :class="
                draftId === preset.id
                  ? 'border-[#bcd9ff] bg-primary/5'
                  : 'border-transparent hover:bg-slate-50'
              "
              @click="selectDraft(preset)"
            >
              <span class="relative inline-flex h-[52px] w-[52px] items-center justify-center">
                <img
                  :src="preset.url"
                  :alt="preset.name"
                  class="h-[52px] w-[52px] rounded-full transition-transform group-hover:scale-105"
                  loading="lazy"
                  decoding="async"
                  draggable="false"
                />
                <span
                  v-if="draftId === preset.id"
                  class="pointer-events-none absolute -inset-[3px] rounded-full border-2 border-primary"
                ></span>
                <span
                  v-if="draftId === preset.id"
                  class="pointer-events-none absolute -bottom-[3px] -right-[3px] flex h-[18px] w-[18px] items-center justify-center rounded-full border-2 border-white bg-primary"
                >
                  <svg
                    width="10"
                    height="10"
                    viewBox="0 0 10 10"
                    fill="none"
                    stroke="#fff"
                    stroke-width="1.8"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M2 5.2l2 2 4-4.4" />
                  </svg>
                </span>
              </span>
              <span
                class="w-full truncate text-center text-[11.5px] leading-4"
                :class="
                  draftId === preset.id
                    ? 'font-semibold text-primary-dark'
                    : 'text-gray-500 group-hover:text-gray-700'
                "
              >
                {{ preset.name }}
              </span>
            </button>
          </div>

          <div
            v-else
            class="px-5 py-14 text-center text-[12.5px] leading-relaxed text-gray-500"
          >
            <b class="mb-1 block text-[14px] font-semibold text-gray-700">
              {{ isSearching ? '没有找到匹配的图标' : '这个分组暂时没有图标' }}
            </b>
            <p v-if="isSearching">换个关键词试试，比如「数据」「客服」「文档」。</p>
            <button
              v-if="emptyCrossGroupCount > 0"
              type="button"
              class="mt-2.5 text-[12.5px] font-medium text-primary hover:text-primary-dark hover:underline"
              @click="viewAllResults"
            >
              在全部图标中查看 {{ emptyCrossGroupCount }} 个结果
            </button>
          </div>
        </div>

        <footer
          class="flex shrink-0 flex-col gap-2.5 border-t border-gray-200 bg-white px-4 py-3 md:flex-row md:items-center md:justify-between md:gap-4 md:px-6"
        >
          <div class="flex min-w-0 items-center gap-2.5">
            <span
              class="h-[34px] w-[34px] shrink-0 overflow-hidden rounded-full"
              :class="draftPreset ? '' : 'opacity-0'"
              aria-hidden="true"
            >
              <img
                v-if="draftPreset"
                :src="draftPreset.url"
                :alt="draftPreset.name"
                class="h-full w-full object-cover"
              />
            </span>
            <span class="min-w-0 text-[11.5px] leading-[1.45] text-gray-400">
              <b class="block truncate text-[13px] font-semibold text-gray-900">
                {{ currentName }}
              </b>
              {{ currentNote }}
            </span>
          </div>
          <div class="flex shrink-0 justify-end gap-2">
            <button
              type="button"
              class="h-9 rounded-lg border border-gray-200 bg-white px-4 text-xs font-medium text-gray-600 transition-colors hover:bg-gray-50"
              @click="emit('close')"
            >
              取消
            </button>
            <button
              type="button"
              class="h-9 rounded-lg bg-primary px-4 text-xs font-semibold text-white shadow-sm transition-all hover:bg-primary-dark active:scale-95 disabled:cursor-not-allowed disabled:bg-blue-200"
              :disabled="!draftPreset"
              @click="handleConfirm"
            >
              使用这个头像
            </button>
          </div>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.avatar-picker-overlay {
  animation: avatar-picker-fade 0.16s ease-out;
}

.avatar-picker-panel {
  animation: avatar-picker-pop 0.2s cubic-bezier(0.2, 0.8, 0.2, 1);
}

.avatar-picker-overlay :focus-visible {
  outline: 2px solid #1677ff;
  outline-offset: 2px;
}

@keyframes avatar-picker-fade {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}

@keyframes avatar-picker-pop {
  from {
    opacity: 0;
    transform: translateY(10px) scale(0.985);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .avatar-picker-overlay,
  .avatar-picker-panel {
    animation: none;
  }
}
</style>
