<script setup lang="ts">
/**
 * 智能体头像设置控件（新建 / 编辑智能体共用）。
 *
 * 用户反馈「新建时只有一个输入框，编辑时才有上传与预设」——两处必须**外观与能力完全一致**，
 * 因此整块 UI（预览 / URL 输入 / 上传 / 继承全局形象 / 常用快选 / 更多图标 / 裁剪弹窗）
 * 收敛到本组件，由调用方用 `v-model` 绑定表单里的 avatar_url。
 *
 * 常用区只放常用 12 个（按容器宽度自动收缩），其余 88 个收进「更多」里的分组选择弹框：
 * - 一屏放得下就展示 12 个 + 更多，放不下按宽度少展示几个，剩余数量实时显示在「更多」上；
 * - 当前选中的图标被收进「更多」时，按钮上直接显示它的缩略图并高亮，避免用户找不到已选头像；
 * - 弹框是草稿态，确认后才写回；点常用位则立即写回（与旧版一致）。
 *
 * 上传只回填 URL，不直接写库：智能体编辑是「表单 + 保存」语义。
 * 新建时还没有 agent_id，走待绑定上传接口（见 useAgentAvatarUpload）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import AvatarCropperModal from '../common/AvatarCropperModal.vue';
import AgentAvatarPickerModal from './AgentAvatarPickerModal.vue';
import { AGENT_AVATAR_URL_MAX_LENGTH } from '@/utils/agentAvatar';
import { PRESET_AGENT_AVATARS, type PresetAgentAvatar } from '@/utils/presetAgentAvatars';
import { useAgentAvatarUpload } from '@/composables/useAgentAvatarUpload';
import {
  AGENT_AVATAR_MORE_WIDTH,
  AGENT_AVATAR_QUICK_GAP,
  AGENT_AVATAR_QUICK_ITEM_SIZE,
  QUICK_AGENT_AVATAR_IDS,
  getVisibleAgentAvatarCount,
  isAgentAvatarPresetSelected,
} from '@/utils/agentAvatarLibrary';

const props = defineProps<{
  /** 头像地址（表单字段） */
  modelValue?: string;
  /** 已有智能体 ID；新建流程为空，此时上传走待绑定接口 */
  agentId?: string;
  /** 自定义提示文案；不传则用默认的继承说明 */
  hint?: string;
}>();

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void;
}>();

const avatarUrl = computed({
  get: () => String(props.modelValue || ''),
  set: (value: string) => emit('update:modelValue', value),
});
const previewUrl = computed(() => avatarUrl.value.trim());
const defaultHint = computed(
  () =>
    `未设置时继承管理员配置的全局 AI 形象；上传会裁剪为 256×256 圆形头像，地址上限 ${AGENT_AVATAR_URL_MAX_LENGTH} 字符。`,
);

/* ── 常用快选区：12 个常用位 + 更多 ─────────── */
const presetById = new Map<string, PresetAgentAvatar>(
  PRESET_AGENT_AVATARS.map((preset) => [preset.id, preset]),
);
const quickPresets = computed<PresetAgentAvatar[]>(() =>
  QUICK_AGENT_AVATAR_IDS.map((id) => presetById.get(id)).filter(
    (preset): preset is PresetAgentAvatar => !!preset,
  ),
);

const quickRowRef = ref<HTMLElement | null>(null);
const visibleQuickCount = ref(QUICK_AGENT_AVATAR_IDS.length);
const visibleQuickPresets = computed(() => quickPresets.value.slice(0, visibleQuickCount.value));
const hiddenQuickCount = computed(() =>
  Math.max(0, PRESET_AGENT_AVATARS.length - visibleQuickPresets.value.length),
);

const selectedPreset = computed(
  () =>
    PRESET_AGENT_AVATARS.find((preset) => isAgentAvatarPresetSelected(preset, avatarUrl.value)) ??
    null,
);
/** 当前选中的预设不在常用区里时，让「更多」按钮带上它的缩略图与高亮。 */
const selectedHiddenQuickPreset = computed(() => {
  const selected = selectedPreset.value;
  if (!selected) return null;
  return visibleQuickPresets.value.some((preset) => preset.id === selected.id) ? null : selected;
});

function updateVisibleQuickCount(): void {
  const width = quickRowRef.value?.clientWidth ?? 0;
  if (width <= 0) return;
  visibleQuickCount.value = getVisibleAgentAvatarCount(width, quickPresets.value.length, {
    itemSize: AGENT_AVATAR_QUICK_ITEM_SIZE,
    gap: AGENT_AVATAR_QUICK_GAP,
    moreWidth: AGENT_AVATAR_MORE_WIDTH,
  });
}

let resizeObserver: ResizeObserver | null = null;
onMounted(() => {
  updateVisibleQuickCount();
  if (typeof ResizeObserver !== 'undefined' && quickRowRef.value) {
    resizeObserver = new ResizeObserver(updateVisibleQuickCount);
    resizeObserver.observe(quickRowRef.value);
  } else {
    window.addEventListener('resize', updateVisibleQuickCount);
  }
});
onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  window.removeEventListener('resize', updateVisibleQuickCount);
});

const showPicker = ref(false);

function selectPreset(preset: PresetAgentAvatar): void {
  avatarUrl.value = preset.isDefault ? '' : preset.url;
}

function handlePresetConfirmed(url: string): void {
  avatarUrl.value = url;
}

/* ── 上传 / 裁剪 ─────────────────────────── */
const fileInput = ref<HTMLInputElement | null>(null);
const {
  uploading,
  showCropper,
  cropperSrc,
  pickFile,
  handleFileChange,
  handleCropped,
} = useAgentAvatarUpload({
  getAgentId: () => props.agentId,
  onUploaded: (url) => {
    avatarUrl.value = url;
  },
});
</script>

<template>
  <div class="rounded-xl border border-gray-200 bg-gray-50/70 p-3">
    <div class="flex items-center justify-between gap-2">
      <label class="flex items-center gap-1 text-sm font-medium text-gray-700">
        <span>智能体头像</span>
        <span
          class="inline-flex h-4 w-4 cursor-help items-center justify-center rounded-full border border-gray-300 text-[10px] font-semibold text-gray-400"
          title="仅影响该智能体在对话气泡与智能体列表中的形象；留空则继承全局 AI 形象"
          >?</span
        >
      </label>
      <button
        v-if="avatarUrl"
        type="button"
        class="text-[11px] text-primary hover:text-primary-dark hover:underline"
        @click="avatarUrl = ''"
      >
        继承全局形象
      </button>
    </div>

    <div class="mt-3 flex items-center gap-3">
      <img
        v-if="previewUrl"
        :src="previewUrl"
        class="h-12 w-12 shrink-0 rounded-full border border-gray-200 object-cover"
        alt="智能体头像预览"
      />
      <div
        v-else
        class="flex h-12 w-12 shrink-0 items-center justify-center rounded-full border border-dashed border-gray-300 text-[10px] text-gray-400"
      >
        未设置
      </div>
      <div class="min-w-0 flex-1">
        <div class="flex items-center gap-2">
          <input
            v-model="avatarUrl"
            :maxlength="AGENT_AVATAR_URL_MAX_LENGTH"
            placeholder="可选：填写图片 URL，或点右侧上传"
            class="w-full min-w-0 rounded-lg border border-gray-300 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-primary/30"
          />
          <button
            type="button"
            class="shrink-0 rounded-lg border border-gray-300 bg-white px-3 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-60"
            :disabled="uploading"
            @click="pickFile(fileInput)"
          >
            {{ uploading ? '上传中…' : '上传' }}
          </button>
        </div>
        <p class="mt-1 text-[11px] text-gray-400">{{ hint || defaultHint }}</p>
      </div>
    </div>

    <!-- 常用快选：一行放不下时由容器宽度决定展示几个，其余收进「更多」 -->
    <div class="-mx-1 mt-2 overflow-hidden px-1 py-1">
      <div ref="quickRowRef" class="flex items-center gap-2">
        <button
          v-for="preset in visibleQuickPresets"
          :key="preset.id"
          type="button"
          :title="preset.isDefault ? '继承全局形象（清空本智能体头像）' : preset.name"
          :aria-label="`使用头像：${preset.name}`"
          :aria-pressed="isAgentAvatarPresetSelected(preset, avatarUrl)"
          class="h-10 w-10 shrink-0 overflow-hidden rounded-full border-2 transition-all hover:scale-110 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
          :class="
            isAgentAvatarPresetSelected(preset, avatarUrl)
              ? 'border-primary ring-2 ring-primary/30'
              : 'border-transparent hover:border-gray-300'
          "
          @click="selectPreset(preset)"
        >
          <img :src="preset.url" class="h-full w-full object-cover" :alt="preset.name" />
        </button>

        <button
          type="button"
          aria-haspopup="dialog"
          :aria-label="`更多图标，还有 ${hiddenQuickCount} 个未展示，点击打开图标库`"
          :title="`打开图标库，按分组查找全部 ${PRESET_AGENT_AVATARS.length} 个图标`"
          class="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-full border px-3 pl-1.5 text-xs font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
          :class="
            selectedHiddenQuickPreset
              ? 'border-primary bg-primary/5 text-primary-dark ring-2 ring-primary/20'
              : 'border-dashed border-gray-300 bg-white text-gray-600 hover:border-primary/60 hover:bg-primary/5 hover:text-primary-dark'
          "
          @click="showPicker = true"
        >
          <span
            class="flex h-[26px] w-[26px] shrink-0 items-center justify-center overflow-hidden rounded-full"
            :class="selectedHiddenQuickPreset ? '' : 'bg-gray-100 text-gray-500'"
          >
            <img
              v-if="selectedHiddenQuickPreset"
              :src="selectedHiddenQuickPreset.url"
              :alt="selectedHiddenQuickPreset.name"
              class="h-full w-full object-cover"
            />
            <svg v-else width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
              <rect x="2" y="2" width="5" height="5" rx="1.5" />
              <rect x="9" y="2" width="5" height="5" rx="1.5" />
              <rect x="2" y="9" width="5" height="5" rx="1.5" />
              <rect x="9" y="9" width="5" height="5" rx="1.5" />
            </svg>
          </span>
          <span class="whitespace-nowrap">更多</span>
          <span class="text-[11px] tabular-nums text-gray-400">+{{ hiddenQuickCount }}</span>
        </button>
      </div>
    </div>
    <p class="mt-1.5 text-[11px] leading-relaxed text-gray-400">
      常用图标直接点选；放不下的收进「更多」，在弹框里按分组查找全部
      {{ PRESET_AGENT_AVATARS.length }} 个。
    </p>

    <input
      ref="fileInput"
      type="file"
      accept="image/png,image/jpeg,image/webp,image/gif,image/svg+xml"
      class="hidden"
      @change="handleFileChange"
    />

    <AvatarCropperModal
      :visible="showCropper"
      :image-src="cropperSrc"
      :loading="uploading"
      title="裁剪智能体头像"
      @close="showCropper = false"
      @confirm="handleCropped"
    />

    <AgentAvatarPickerModal
      :visible="showPicker"
      :model-value="avatarUrl"
      title="选择智能体头像"
      @close="showPicker = false"
      @confirm="handlePresetConfirmed"
    />
  </div>
</template>
