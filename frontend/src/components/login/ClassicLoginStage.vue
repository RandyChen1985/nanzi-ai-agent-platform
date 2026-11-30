<script setup lang="ts">
/**
 * 重构前登录页左侧轮播主视觉（经典默认）。
 * 新 8 套科技风主题仍可在个人中心自选；未设置偏好时走这一套。
 */
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import MagnifierTitle from './MagnifierTitle.vue'

defineProps<{
  productName: string
  loginSubtitle: string
  iconUrl: string
}>()

const currentSlide = ref(0)
type PauseReason = 'visual-hover' | 'form-focus'
const pauseReasons = reactive(new Set<PauseReason>())
const reducedMotion = ref(false)
const mouseLightX = ref(50)
const mouseLightY = ref(50)

const slides = [
  {
    key: 'c',
    title: '一个入口，连接所有智能',
    subtitle: 'One entrance to every intelligent capability',
    desc: '连接智能体、工具与知识，形成可协作、可扩展的智能生态。',
    features: ['Agents', 'Tools', 'Knowledge'],
    gradient: 'from-violet-600/30 via-violet-950/60 to-[#0d0617]',
    accent: 'text-violet-400',
    glow: 'bg-violet-500/10',
    bg: 'bg-[#0d0617]',
    light: false,
  },
  {
    key: 'b',
    title: '从自然语言到可执行结果',
    subtitle: 'Natural language into executable outcomes',
    desc: '轻盈、可信、企业友好。把产品能力放进真实工作流的入口。',
    features: ['ChatBI', 'Knowledge', 'MCP'],
    gradient: 'from-blue-500/30 via-blue-950/60 to-[#0b1830]',
    accent: 'text-blue-300',
    glow: 'bg-cyan-400/10',
    bg: 'bg-[#0b1830]',
    light: false,
  },
  {
    key: 'a',
    title: '智能体，第二操作系统',
    subtitle: 'The second operating system for your organization',
    desc: '开放连接模型、知识与工具，让每一次对话都能落到真实业务。',
    features: ['开放', '智能', '可控'],
    gradient: 'from-blue-600/30 via-blue-950/60 to-[#020617]',
    accent: 'text-blue-400',
    glow: 'bg-blue-500/10',
    bg: 'bg-[#020617]',
    light: false,
  },
]

let slideTimer: ReturnType<typeof setInterval> | null = null
let motionMediaQuery: MediaQueryList | null = null
const sessionStartKey = 'nanzi.login.visual.initial-slide'

const clearSlideTimer = () => {
  if (slideTimer) clearInterval(slideTimer)
  slideTimer = null
}

const restartSlideTimer = () => {
  clearSlideTimer()
  if (reducedMotion.value || pauseReasons.size > 0) return
  slideTimer = setInterval(() => {
    currentSlide.value = (currentSlide.value + 1) % slides.length
  }, 7000)
}

const getInitialSlide = () => {
  try {
    const stored = window.sessionStorage.getItem(sessionStartKey)
    const parsed = stored === null ? NaN : Number(stored)
    if (Number.isInteger(parsed) && parsed >= 0 && parsed < slides.length) return parsed
    const random = Math.random()
    const next = random < 0.5 ? 0 : random < 0.75 ? 1 : 2
    window.sessionStorage.setItem(sessionStartKey, String(next))
    return next
  } catch {
    const random = Math.random()
    return random < 0.5 ? 0 : random < 0.75 ? 1 : 2
  }
}

const setPauseReason = (reason: PauseReason, paused: boolean) => {
  if (paused) pauseReasons.add(reason)
  else pauseReasons.delete(reason)
  restartSlideTimer()
}

const pauseSlideTimer = (reason: PauseReason = 'visual-hover') => setPauseReason(reason, true)
const resumeSlideTimer = (reason: PauseReason = 'visual-hover') => setPauseReason(reason, false)

const resetVisualLight = () => {
  mouseLightX.value = 50
  mouseLightY.value = 50
}

const handleVisualMouseMove = (event: MouseEvent) => {
  if (reducedMotion.value) return
  const panel = event.currentTarget as HTMLElement | null
  if (!panel) return
  const rect = panel.getBoundingClientRect()
  if (!rect.width || !rect.height) return
  mouseLightX.value = Math.min(100, Math.max(0, ((event.clientX - rect.left) / rect.width) * 100))
  mouseLightY.value = Math.min(100, Math.max(0, ((event.clientY - rect.top) / rect.height) * 100))
}

const handleVisualMouseLeave = () => {
  resumeSlideTimer('visual-hover')
  resetVisualLight()
}

const selectSlide = (index: number) => {
  if (index < 0 || index >= slides.length) return
  currentSlide.value = index
  restartSlideTimer()
}

const handleMotionPreferenceChange = (event: MediaQueryListEvent) => {
  reducedMotion.value = event.matches
  restartSlideTimer()
}

/** 供右侧登录表单聚焦时暂停轮播 */
defineExpose({
  pauseForForm: () => pauseSlideTimer('form-focus'),
  resumeForForm: () => resumeSlideTimer('form-focus'),
})

onMounted(() => {
  currentSlide.value = getInitialSlide()
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    motionMediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
    reducedMotion.value = motionMediaQuery.matches
    motionMediaQuery.addEventListener('change', handleMotionPreferenceChange)
  }
  restartSlideTimer()
})

onUnmounted(() => {
  clearSlideTimer()
  motionMediaQuery?.removeEventListener('change', handleMotionPreferenceChange)
  motionMediaQuery = null
})
</script>

<template>
  <div
    class="hidden lg:flex flex-1 relative overflow-hidden transition-all duration-1000"
    data-login-classic-stage
    :class="slides[currentSlide]?.bg || ''"
    @mouseenter="pauseSlideTimer('visual-hover')"
    @mousemove="handleVisualMouseMove"
    @mouseleave="handleVisualMouseLeave"
  >
    <div
      class="absolute top-10 left-10 xl:top-12 xl:left-12 z-30 flex items-center gap-3"
      :class="slides[currentSlide]?.light ? 'text-slate-900' : 'text-white'"
    >
      <img :src="iconUrl" class="w-12 h-12 rounded-2xl object-cover shadow-xl" alt="NanZi logo" />
      <div class="text-left">
        <div class="text-base font-bold tracking-tight">{{ productName }}</div>
        <div
          class="text-[10px] tracking-[0.16em] uppercase"
          :class="slides[currentSlide]?.light ? 'text-slate-500' : 'text-slate-300/80'"
        >
          {{ loginSubtitle }}
        </div>
      </div>
    </div>

    <div
      aria-hidden="true"
      class="absolute inset-0 bg-[radial-gradient(circle_at_30%_30%,_var(--tw-gradient-stops))] transition-all duration-1000 scale-150"
      :class="slides[currentSlide]?.gradient || ''"
    />
    <div
      aria-hidden="true"
      class="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[1000px] h-[1000px] rounded-full blur-[180px] animate-pulse transition-all duration-1000 opacity-20"
      :class="slides[currentSlide]?.glow || ''"
    />
    <div
      aria-hidden="true"
      class="absolute inset-0 opacity-[0.04]"
      style="background-image: linear-gradient(#3b82f6 1px, transparent 1px), linear-gradient(90deg, #3b82f6 1px, transparent 1px); background-size: 60px 60px;"
    />
    <div
      aria-hidden="true"
      class="pointer-events-none absolute z-0 h-[360px] w-[360px] -translate-x-1/2 -translate-y-1/2 rounded-full blur-[72px] transition-[left,top] duration-300 ease-out motion-reduce:transition-none"
      :style="{ left: `${mouseLightX}%`, top: `${mouseLightY}%`, background: 'radial-gradient(circle, rgba(96, 165, 250, 0.24) 0%, rgba(34, 211, 238, 0.08) 42%, transparent 72%)' }"
    />

    <div class="relative w-full h-full flex items-center justify-center">
      <div
        v-for="(slide, index) in slides"
        :key="slide.key"
        class="absolute inset-0 flex flex-col items-center justify-center text-center px-12 xl:px-20 transition-all duration-700 ease-in-out motion-reduce:transition-none"
        :class="currentSlide === index ? 'opacity-100 translate-x-0' : 'opacity-0 translate-x-8 pointer-events-none'"
        :aria-hidden="currentSlide !== index"
      >
        <div class="relative z-10 max-w-4xl xl:max-w-[1100px]">
          <MagnifierTitle
            :text="slide.title"
            :tone="slide.light ? 'light' : 'dark'"
            :active="currentSlide === index"
            class="mb-4"
          />
          <p
            class="text-xl xl:text-2xl font-light tracking-[0.05em] mb-4"
            :class="slide.light ? 'text-slate-600' : 'text-slate-300'"
          >
            {{ slide.subtitle }}
          </p>
          <p
            class="text-sm tracking-[0.12em] mb-12 opacity-80"
            :class="slide.light ? 'text-slate-500' : 'text-slate-400'"
          >
            {{ slide.desc }}
          </p>

          <div class="flex items-center justify-center gap-7 xl:gap-12">
            <template v-for="(feature, fIndex) in slide.features" :key="feature">
              <div class="flex flex-col items-center gap-2">
                <span
                  class="font-bold text-lg tracking-widest transition-colors duration-500"
                  :class="slide.accent"
                >{{ feature }}</span>
                <span
                  class="text-[10px] uppercase font-mono tracking-tighter"
                  :class="slide.light ? 'text-slate-400' : 'text-slate-500'"
                >Capability 0{{ fIndex + 1 }}</span>
              </div>
              <div
                v-if="fIndex < slide.features.length - 1"
                class="w-px h-8"
                :class="slide.light ? 'bg-slate-300' : 'bg-slate-700'"
              />
            </template>
          </div>
        </div>
      </div>
    </div>

    <div class="absolute bottom-24 left-1/2 -translate-x-1/2 flex gap-3 z-30" role="group" aria-label="登录页主视觉章节">
      <button
        v-for="(slide, index) in slides"
        :key="slide.key"
        type="button"
        :aria-label="`切换到${slide.title}主视觉`"
        :aria-current="currentSlide === index ? 'true' : undefined"
        class="h-1.5 transition-all duration-500 rounded-full motion-reduce:transition-none cursor-pointer"
        :class="currentSlide === index ? 'w-10 bg-blue-400 shadow-[0_0_10px_rgba(96,165,250,0.7)]' : 'w-4 bg-slate-500/50 hover:bg-slate-300'"
        @click="selectSlide(index)"
      />
    </div>

    <div aria-hidden="true" class="absolute bottom-10 left-12 flex items-center gap-4 opacity-40">
      <div class="flex items-center gap-2">
        <span class="w-1.5 h-1.5 rounded-full bg-green-500 animate-pulse" />
        <span class="text-[10px] text-slate-400 font-mono tracking-widest uppercase">System Operational</span>
      </div>
      <span class="text-slate-700">|</span>
      <span class="text-[10px] text-slate-400 font-mono tracking-widest uppercase">Nodes: 0x081</span>
    </div>
  </div>
</template>
