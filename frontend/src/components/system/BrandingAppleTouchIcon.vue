<script setup lang="ts">
/**
 * iPhone 桌面图标（Apple touch icon）配置区。
 *
 * iOS 在「添加到主屏幕」那一刻只会抓 `/apple-touch-icon.png` 这一张固定图，
 * 而且必须满版不透明（它自己套圆角、外层垫黑底）。所以这里把「合成预览 + 参数调整 + 应用」
 * 收在一块折叠卡片里：管理员能先看到桌面上的实际效果，再决定缩放和背景。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import axios from '@/utils/axios'
import { useToast } from '@/composables/useToast'
import {
  APPLE_TOUCH_BACKGROUND_OPTIONS,
  APPLE_TOUCH_FULL_BLEED_RATIO,
  DEFAULT_APPLE_TOUCH_PARAMS,
  buildAppleTouchIconBlob,
  buildAppleTouchIconCanvas,
  measureSourceMetrics,
  paintIconToCanvas,
  pickDominantColor,
  type AppleTouchIconParams,
} from '@/utils/appleTouchIcon'

const props = defineProps<{
  /** 当前品牌原图地址（可能为空：还没上传过） */
  iconUrl: string
  /** 已生成的桌面图标地址；null 表示库里还没有（iOS 会拿到默认图） */
  readyUrl: string | null
  /** 合成参数（后端持久化，父组件持有） */
  modelValue: AppleTouchIconParams
  /** 品牌个性化是否启用；未启用时不允许改 */
  enabled: boolean
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: AppleTouchIconParams): void
  (
    event: 'saved',
    payload: { apple_touch_icon_url: string | null; apple_touch_icon_params: AppleTouchIconParams },
  ): void
}>()

const { showToast } = useToast()

const COLLAPSE_STORAGE_KEY = 'nanzi_branding_apple_touch_collapsed'
const collapsed = ref(false)

const outputCanvas = ref<HTMLCanvasElement | null>(null)
const homeCanvas = ref<HTMLCanvasElement | null>(null)
const miniCanvas = ref<HTMLCanvasElement | null>(null)

const applying = ref(false)
/** 上一次真正保存到后端的参数；用来提示「调了但没点应用」 */
const lastAppliedParams = ref<AppleTouchIconParams>({ ...DEFAULT_APPLE_TOUCH_PARAMS })
const contrastNote = ref('')
/** 源图的不透明覆盖率与平均亮度：一次解码算出来，供「满版判定」和对比度告警共用 */
const sourceMetrics = ref({ coverage: 0, brightness: 0 })

const isFullBleedSource = computed(() => sourceMetrics.value.coverage >= APPLE_TOUCH_FULL_BLEED_RATIO)

const params = computed(() => props.modelValue || DEFAULT_APPLE_TOUCH_PARAMS)

const backgroundLabel = computed(
  () => APPLE_TOUCH_BACKGROUND_OPTIONS.find((option) => option.value === params.value.background)?.label || '品牌渐变',
)

const summaryText = computed(() => {
  const background = params.value.background === 'custom'
    ? `${backgroundLabel.value}色${params.value.gradient ? '渐变' : '纯色'}`
    : backgroundLabel.value
  const scaleText = params.value.background === 'cover' ? '整图铺满' : `内容 ${Math.round(params.value.scale * 100)}%`
  return `${background} · ${scaleText} · ${props.readyUrl ? '已生成' : '未生成合成图'}`
})

const canEdit = computed(() => Boolean(props.iconUrl) && props.enabled)

/** 参数改了但还没点「应用」：此时预览是新的、桌面上还是旧的，必须提示 */
const hasPendingChanges = computed(() => {
  const current = params.value
  const saved = lastAppliedParams.value
  return current.scale !== saved.scale
    || current.background !== saved.background
    || current.color1 !== saved.color1
    || current.color2 !== saved.color2
    || current.gradient !== saved.gradient
})

function updateParams(patch: Partial<AppleTouchIconParams>) {
  // 换了背景，上一条「取不到色」的提示就不再适用
  if (patch.background !== undefined || patch.color1 !== undefined) contrastNote.value = ''
  emit('update:modelValue', { ...params.value, ...patch })
}

let previewSeq = 0
let frameHandle = 0

/**
 * 重画三块预览。
 *
 * 一次合成、三块 canvas 复用同一张图：拖滑块时 input 事件很密集，逐块合成等于每次都
 * 重复解码原图 + PNG 编码，明显卡顿。另外用 seq 丢弃过期结果——快速拖动时先发后到的
 * 旧参数结果不能覆盖新参数的画面。
 */
async function refreshPreview() {
  const icon = props.iconUrl
  if (!icon) return
  const seq = ++previewSeq
  const composed = await buildAppleTouchIconCanvas(icon, params.value)
  if (seq !== previewSeq) return
  paintIconToCanvas(outputCanvas.value, composed)
  paintIconToCanvas(homeCanvas.value, composed)
  paintIconToCanvas(miniCanvas.value, composed)
}

/** 同一帧内的多次触发合并成一次重画（滑块 input 是高频事件） */
function schedulePreview() {
  if (frameHandle) return
  frameHandle = requestAnimationFrame(() => {
    frameHandle = 0
    void refreshPreview()
  })
}

async function refreshSourceMetrics() {
  sourceMetrics.value = await measureSourceMetrics(props.iconUrl)
}

// 父组件每次都整对象替换，不需要 deep
watch(
  [() => props.iconUrl, () => props.modelValue],
  () => schedulePreview(),
  { flush: 'post' },
)

watch(
  () => props.iconUrl,
  () => {
    void refreshSourceMetrics()
    schedulePreview()
  },
  { immediate: true, flush: 'post' },
)

// 桌面图标被重新生成（上传原图时一并合成，或点了「应用」）→ 当前参数即已应用，
// 否则「未应用」提示会在刚上传完图后误报。
watch(
  () => props.readyUrl,
  () => { lastAppliedParams.value = { ...props.modelValue } },
)

onMounted(() => {
  lastAppliedParams.value = { ...props.modelValue }
  try {
    collapsed.value = localStorage.getItem(COLLAPSE_STORAGE_KEY) === '1'
  } catch {
    collapsed.value = false
  }
  // immediate watch 在 setup 阶段就跑了，那时 canvas ref 还没挂上；
  // 挂载后补一次，否则首次进入页面预览是空的。
  schedulePreview()
})

onUnmounted(() => {
  // 切到别的 tab 时别再让待执行的帧去解码一张没人看的图
  if (frameHandle) cancelAnimationFrame(frameHandle)
  frameHandle = 0
  previewSeq += 1
})

watch(collapsed, (value) => {
  try {
    localStorage.setItem(COLLAPSE_STORAGE_KEY, value ? '1' : '0')
  } catch {
    // 隐私模式写不进去只影响记忆，不影响功能
  }
})

const showContrastWarning = computed(
  () => params.value.background === 'white' && sourceMetrics.value.brightness > 200,
)

async function applyToHomeScreen() {
  if (!canEdit.value || applying.value) return
  applying.value = true
  try {
    const blob = await buildAppleTouchIconBlob(props.iconUrl, params.value)
    if (!blob) {
      showToast('合成失败：浏览器无法解码这张原图，请换一张 PNG/JPEG 或重新上传', 'error')
      return
    }
    const form = new FormData()
    form.append('apple_touch_icon', new File([blob], 'apple-touch-icon.png', { type: 'image/png' }))
    form.append('apple_touch_scale', String(params.value.scale))
    form.append('apple_touch_background', params.value.background)
    form.append('apple_touch_color1', params.value.color1)
    form.append('apple_touch_color2', params.value.color2)
    form.append('apple_touch_gradient', String(params.value.gradient))
    const response = await axios.post('/api/portal/system/branding/icon/apple-touch', form)
    const data = response.data || {}
    const appliedParams: AppleTouchIconParams = { ...params.value }
    lastAppliedParams.value = appliedParams
    emit('saved', {
      apple_touch_icon_url: data.apple_touch_icon_url ?? null,
      apple_touch_icon_params: data.apple_touch_icon_params ?? appliedParams,
    })
    showToast('桌面图标已保存。iPhone 上需要删除旧图标、重新「添加到主屏幕」才会更新', 'success')
  } catch (error: any) {
    showToast(error.response?.data?.detail || '生成桌面图标失败', 'error')
  } finally {
    applying.value = false
  }
}

async function pickColorFromIcon() {
  const color = await pickDominantColor(props.iconUrl)
  if (!color) {
    contrastNote.value = '原图的不透明区域偏白，取不到有参考价值的颜色，请手动挑一个深色底。'
    return
  }
  contrastNote.value = ''
  updateParams({ color1: color })
}

function resetParams() {
  contrastNote.value = ''
  emit('update:modelValue', { ...DEFAULT_APPLE_TOUCH_PARAMS })
}

function toggleCollapsed() {
  collapsed.value = !collapsed.value
}

function onHeadKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    toggleCollapsed()
  }
}

const swatchStyle = (mode: string): Record<string, string> => {
  if (mode === 'white') return { background: '#ffffff' }
  if (mode === 'black') return { background: '#0f172a' }
  if (mode === 'custom') return { background: params.value.color1 }
  if (mode === 'cover') return { background: 'linear-gradient(135deg,#4c4ce6 0 45%,#fff 45% 55%,#4464ee 55% 100%)' }
  return { background: 'linear-gradient(135deg,#4c4ce6,#4464ee)' }
}
</script>

<template>
  <section class="apple-touch-card">
    <div
      class="collapse-head"
      role="button"
      tabindex="0"
      :aria-expanded="!collapsed"
      aria-controls="branding-apple-touch-body"
      @click="toggleCollapsed"
      @keydown="onHeadKeydown"
    >
      <div class="min-w-0">
        <h4 class="title">iPhone 桌面图标</h4>
        <p class="desc">
          iOS 会自己套圆角并在外层垫黑底，所以要单独生成一张 <strong>180×180 满版不透明</strong> 的方图；改完需要在 iPhone 上删除旧图标再重新「添加到主屏幕」才会更新。
        </p>
        <p class="summary">{{ summaryText }}</p>
      </div>
      <div class="side">
        <span class="mini-thumb"><canvas ref="miniCanvas" width="36" height="36"></canvas></span>
        <span class="badge" :class="readyUrl ? 'badge-ok' : 'badge-warn'">
          <span class="dot"></span>{{ readyUrl ? '已生成' : '未生成合成图' }}
        </span>
        <svg class="chevron" :class="{ 'chevron-collapsed': collapsed }" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path d="M5 7.5 10 12.5 15 7.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </div>
    </div>

    <div v-show="!collapsed" id="branding-apple-touch-body" class="body">
      <p v-if="!enabled" class="hint hint-warn">品牌个性化未启用：这里的设置保存后暂不生效，启用品牌个性化后手机会拿到这张图标。</p>
      <p v-else-if="!iconUrl" class="hint hint-warn">还没有品牌图标：先用上方「上传图片」传一张，再回到这里调整桌面图标。</p>

      <div class="grid">
        <div class="cell">
          <p class="cap">源图（你上传的）</p>
          <div class="src-thumb">
            <img v-if="iconUrl" :src="iconUrl" alt="品牌图标源图" />
          </div>
        </div>

        <div class="cell">
          <p class="cap">桌面图标（合成结果）</p>
          <div class="out-thumb"><canvas ref="outputCanvas" width="180" height="180"></canvas></div>
          <p class="cap cap-sub">180×180 · 不透明 PNG</p>
        </div>

        <div class="controls">
          <div class="field">
            <div class="field-head">
              <span class="label">内容占比</span>
              <span class="value">{{ Math.round(params.scale * 100) }}%</span>
            </div>
            <input
              type="range"
              min="50"
              max="100"
              step="1"
              :value="Math.round(params.scale * 100)"
              :disabled="!canEdit || params.background === 'cover' || isFullBleedSource"
              class="range"
              @input="updateParams({ scale: Number(($event.target as HTMLInputElement).value) / 100 })"
            />
            <p v-if="isFullBleedSource && params.background !== 'cover'" class="hint hint-warn">
              这张原图自带整块底板，会按铺满处理（否则会叠出「底里再套一块」的双层边框），内容占比对它不起作用。
            </p>
            <p v-else class="hint">越小留白越多；「原图铺满」会忽略该值，直接把原图铺满整块。</p>
          </div>

          <div class="field">
            <div class="field-head"><span class="label">背景</span></div>
            <div class="bg-options">
              <button
                v-for="option in APPLE_TOUCH_BACKGROUND_OPTIONS"
                :key="option.value"
                type="button"
                class="bg-opt"
                :class="{ 'bg-opt-active': params.background === option.value }"
                :disabled="!canEdit"
                :aria-pressed="params.background === option.value"
                @click="updateParams({ background: option.value })"
              >
                <span class="swatch" :style="swatchStyle(option.value)"></span>
                <span>{{ option.label }}</span>
              </button>
            </div>
          </div>

          <div v-if="params.background === 'custom'" class="custom-panel">
            <label class="color-chip" :style="{ background: params.color1 }" title="主色">
              <input type="color" :value="params.color1" @input="updateParams({ color1: ($event.target as HTMLInputElement).value })" />
            </label>
            <label
              class="color-chip"
              :class="{ 'color-chip-muted': !params.gradient }"
              :style="{ background: params.color2 }"
              title="次色"
            >
              <input
                type="color"
                :value="params.color2"
                :disabled="!params.gradient"
                @input="updateParams({ color2: ($event.target as HTMLInputElement).value })"
              />
            </label>
            <label class="gradient-toggle">
              <input
                type="checkbox"
                :checked="params.gradient"
                @change="updateParams({ gradient: ($event.target as HTMLInputElement).checked })"
              />
              <span>双色渐变</span>
            </label>
            <button type="button" class="link-btn" :disabled="!canEdit" @click="pickColorFromIcon">从原图取色</button>
          </div>

          <p v-if="contrastNote" class="hint hint-warn">{{ contrastNote }}</p>
          <p v-else-if="showContrastWarning" class="hint hint-warn">
            这张原图偏白，纯白背景会把图形吃掉，建议换成品牌渐变、纯黑或自定义深色。
          </p>

          <div class="actions">
            <button type="button" class="btn" :disabled="!canEdit" title="恢复内容占比 72%、品牌渐变背景" @click="resetParams">恢复默认</button>
            <span class="spacer"></span>
            <span
              v-if="hasPendingChanges"
              class="pending-note"
              title="参数已调整，尚未应用到桌面图标"
            ><span class="pending-dot"></span>未应用</span>
            <button type="button" class="btn btn-primary" :disabled="!canEdit || applying" @click="applyToHomeScreen">
              {{ applying ? '生成中…' : (readyUrl ? '应用到桌面图标' : '用当前原图生成') }}
            </button>
          </div>
        </div>
      </div>

      <div class="desktop-strip">
        <div>
          <p class="cap">iOS 桌面观感</p>
          <div class="ios-home"><canvas ref="homeCanvas" width="180" height="180"></canvas></div>
        </div>
        <p class="hint strip-hint">
          参数只影响这张合成图，不改你的原图；浏览器标签页图标（favicon）仍用原图。
          缩到桌面实际尺寸（约 60px）后，文字型 logo 容易糊，建议加大内容占比或换成图形标记。
        </p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.apple-touch-card {
  margin-top: 1rem;
  padding: 0.75rem 1rem 0.85rem;
  border: 1px solid rgb(226 232 240);
  border-radius: 0.75rem;
  background: rgb(248 250 252 / 0.6);
}
.collapse-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  cursor: pointer;
  user-select: none;
  border-radius: 0.5rem;
  outline: none;
  margin: -0.35rem -0.5rem 0;
  padding: 0.35rem 0.5rem;
}
.collapse-head:hover { background: rgb(255 255 255 / 0.9); }
.collapse-head:focus-visible { box-shadow: 0 0 0 3px rgb(37 99 235 / 0.18); }
.title { margin: 0 0 0.15rem; font-size: 0.875rem; font-weight: 700; color: rgb(15 23 42); }
.desc { margin: 0; font-size: 0.75rem; line-height: 1.6; color: rgb(100 116 139); }
.summary { margin: 0.4rem 0 0; display: inline-flex; align-items: center; gap: 0.35rem; font-size: 0.75rem; color: rgb(51 65 85); }
.summary::before { content: ''; width: 5px; height: 5px; border-radius: 50%; background: rgb(37 99 235); }
.side { display: flex; align-items: center; gap: 0.6rem; flex: none; }
.mini-thumb { width: 36px; height: 36px; border-radius: 0.55rem; overflow: hidden; background: #000; display: inline-block; }
.mini-thumb canvas { width: 100%; height: 100%; display: block; }
.badge {
  display: inline-flex; align-items: center; gap: 0.3rem;
  font-size: 0.6875rem; font-weight: 600; border-radius: 999px; padding: 0.1rem 0.5rem; border: 1px solid;
}
.badge-ok { color: rgb(4 120 87); border-color: rgb(167 243 208); background: rgb(236 253 245); }
.badge-warn { color: rgb(180 83 9); border-color: rgb(253 230 138); background: rgb(255 251 235); }
.dot { width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
.chevron { width: 18px; height: 18px; color: rgb(148 163 184); transition: transform 0.18s ease; flex: none; }
.chevron-collapsed { transform: rotate(-90deg); }
.body { margin-top: 0.85rem; }
.grid { display: grid; grid-template-columns: 120px 190px minmax(0, 1fr); gap: 1.25rem; align-items: start; }
@media (max-width: 1100px) { .grid { grid-template-columns: 1fr; } }
.cell { text-align: left; }
.cap { margin: 0 0 0.3rem; font-size: 0.6875rem; color: rgb(148 163 184); }
.cap-sub { margin-top: 0.4rem; }
.src-thumb {
  width: 120px; height: 120px; border-radius: 0.6rem; border: 1px solid rgb(226 232 240);
  background: repeating-conic-gradient(rgb(241 245 249) 0% 25%, #fff 0% 50%) 50% / 16px 16px;
  display: flex; align-items: center; justify-content: center; overflow: hidden;
}
.src-thumb img { width: 100%; height: 100%; object-fit: contain; }
.out-thumb { width: 180px; height: 180px; border-radius: 0.75rem; border: 1px solid rgb(226 232 240); overflow: hidden; background: #fff; }
.out-thumb canvas { width: 100%; height: 100%; display: block; }
.controls { min-width: 0; }
.field { margin-bottom: 0.85rem; }
.field-head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 0.3rem; }
.label { font-size: 0.8125rem; font-weight: 600; color: rgb(51 65 85); }
.value { font-size: 0.75rem; font-weight: 700; color: rgb(37 99 235); font-variant-numeric: tabular-nums; }
.range { width: 100%; accent-color: rgb(37 99 235); }
.hint { margin: 0.3rem 0 0; font-size: 0.6875rem; line-height: 1.65; color: rgb(148 163 184); }
.hint-warn { color: rgb(180 83 9); }
.bg-options { display: flex; flex-wrap: wrap; gap: 0.4rem; }
.bg-opt {
  display: inline-flex; flex-direction: column; align-items: center; gap: 0.25rem;
  min-width: 64px; padding: 0.35rem 0.5rem; border-radius: 0.6rem;
  border: 1px solid rgb(226 232 240); background: #fff; color: rgb(71 85 105);
  font-size: 0.6875rem; cursor: pointer; transition: 0.15s;
}
.bg-opt:disabled { opacity: 0.5; cursor: not-allowed; }
.bg-opt-active { border-color: rgb(37 99 235); color: rgb(37 99 235); font-weight: 600; box-shadow: 0 0 0 3px rgb(37 99 235 / 0.12); }
.swatch { width: 26px; height: 26px; border-radius: 0.4rem; border: 1px solid rgb(15 23 42 / 0.08); }
.custom-panel {
  display: flex; align-items: center; flex-wrap: wrap; gap: 0.6rem;
  margin: 0.5rem 0 0.2rem; padding: 0.5rem 0.65rem;
  border: 1px dashed rgb(203 213 225); border-radius: 0.6rem; background: rgb(248 250 252);
}
.color-chip { position: relative; width: 30px; height: 30px; border-radius: 0.5rem; border: 1px solid rgb(15 23 42 / 0.12); box-shadow: inset 0 0 0 2px #fff; cursor: pointer; }
.color-chip input[type='color'] { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; border: 0; padding: 0; cursor: pointer; }
.color-chip-muted { opacity: 0.4; }
.gradient-toggle { display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.75rem; color: rgb(51 65 85); }
.gradient-toggle input { accent-color: rgb(37 99 235); }
.link-btn { border: 0; background: transparent; color: rgb(37 99 235); font-size: 0.75rem; font-weight: 600; cursor: pointer; }
.link-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
  row-gap: 0.45rem;
  margin-top: 0.6rem;
}
.spacer { flex: 1 1 0; min-width: 0; }
.pending-note {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.6875rem;
  color: rgb(180 83 9);
  white-space: nowrap;
  flex: 0 0 auto;
}
.pending-dot { width: 6px; height: 6px; border-radius: 50%; background: rgb(217 119 6); }
.btn {
  height: 32px;
  padding: 0 0.75rem;
  border-radius: 0.5rem;
  border: 1px solid rgb(226 232 240);
  background: #fff;
  color: rgb(51 65 85);
  font-size: 0.75rem;
  font-weight: 600;
  cursor: pointer;
  /* 按钮文案不折行：窄容器下宁可整块换行，也不要「恢复默认参/数」这种断字 */
  white-space: nowrap;
  flex: 0 0 auto;
}
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.btn-primary {
  background: rgb(37 99 235);
  border-color: rgb(37 99 235);
  color: #fff;
  /* 窄容器下换行后主按钮仍贴右，不至于孤零零落在左边 */
  margin-left: auto;
}
.desktop-strip { display: flex; align-items: flex-start; gap: 1rem; margin-top: 0.9rem; }
.ios-home { width: 92px; height: 92px; border-radius: 21px; overflow: hidden; background: #000; box-shadow: 0 6px 16px rgb(15 23 42 / 0.18); }
.ios-home canvas { width: 100%; height: 100%; display: block; }
.strip-hint { max-width: 520px; margin: 0; }
</style>
