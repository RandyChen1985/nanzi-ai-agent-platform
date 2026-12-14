<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { DEFAULT_BRANDING, DEFAULT_ICON_URL } from '@/constants/branding'
import { renderMarkdown } from '@/utils/markdown'

export type BrandingPreviewField =
  | 'product_name'
  | 'agent_name'
  | 'logo'
  | 'ios_icon'
  | 'subtitle'
  | 'sso'
  | 'copyright'
  | 'version_link'
  | 'contact_md'

export type BrandingPreviewTab = 'login' | 'workspace' | 'about' | 'iphone'

export interface BrandingPreviewConfig {
  enabled: boolean
  product_name: string
  login_subtitle: string
  default_agent_name: string
  icon_url: string
  apple_touch_icon_url?: string | null
  hide_login_sso: boolean
  hide_version_link: boolean
  contact_markdown: string
  copyright_text: string
}

const props = defineProps<{
  config: BrandingPreviewConfig
  activeField: BrandingPreviewField | null
  focusSeq: number
  /** 仅当用户显式点击「预览位置 ↗」时为 true，忽略 autoSync 强制切到对应 Tab */
  forceSwitch?: boolean
}>()

const activeTab = ref<BrandingPreviewTab>('login')
const autoSync = ref(true)
const highlightedKey = ref<BrandingPreviewField | null>(null)
const iphoneLightWallpaper = ref(false)
const iconLoadFailed = ref(false)
const iosIconLoadFailed = ref(false)

let highlightTimer: ReturnType<typeof setTimeout> | null = null

const FIELD_TO_TAB: Record<BrandingPreviewField, BrandingPreviewTab> = {
  product_name: 'login',
  subtitle: 'login',
  sso: 'login',
  copyright: 'login',
  agent_name: 'workspace',
  logo: 'workspace',
  version_link: 'about',
  contact_md: 'about',
  ios_icon: 'iphone',
}

const IMPACT_MAP: Record<BrandingPreviewField, string[]> = {
  product_name: ['登录页主标题', '浏览器标签页', '左侧边栏名称', '关于弹窗'],
  agent_name: ['对话页默认助手名称', '输入框占位提示'],
  logo: ['登录页 Logo', '侧边栏 Logo', '浏览器 Favicon'],
  ios_icon: ['iOS 添加到主屏幕图标'],
  subtitle: ['登录页副标题'],
  sso: ['登录页 SSO 登录 Tab'],
  copyright: ['登录页底部版权区'],
  version_link: ['关于弹窗仓库外链与更新检测'],
  contact_md: ['个人中心 → 关于 联系信息'],
}

const TABS: Array<{ key: BrandingPreviewTab; label: string }> = [
  { key: 'login', label: '登录页' },
  { key: 'workspace', label: '工作台与标签页' },
  { key: 'about', label: '关于弹窗' },
  { key: 'iphone', label: 'iPhone 桌面' },
]

function triggerHighlight(field: BrandingPreviewField | null, forceSwitch = false) {
  if (!field) return
  if (forceSwitch || autoSync.value) {
    activeTab.value = FIELD_TO_TAB[field]
  }
  highlightedKey.value = field
  if (highlightTimer) clearTimeout(highlightTimer)
  highlightTimer = setTimeout(() => {
    highlightedKey.value = null
  }, 2400)
}

watch(
  () => props.focusSeq,
  () => {
    if (props.activeField) {
      triggerHighlight(props.activeField, !!props.forceSwitch)
    }
  },
)

watch(
  () => [props.config.enabled, props.config.icon_url],
  () => {
    iconLoadFailed.value = false
  },
)

watch(
  () => [props.config.enabled, props.config.apple_touch_icon_url, props.config.icon_url],
  () => {
    iosIconLoadFailed.value = false
  },
)

onUnmounted(() => {
  if (highlightTimer) clearTimeout(highlightTimer)
})

/** 关闭品牌总开关时，实时预览回退为平台默认品牌，方便管理员直观对比差异 */
const effective = computed(() => {
  if (!props.config.enabled) {
    return {
      productName: DEFAULT_BRANDING.product_name,
      loginSubtitle: DEFAULT_BRANDING.login_subtitle,
      agentName: DEFAULT_BRANDING.default_agent_name,
      iconUrl: DEFAULT_ICON_URL,
      iosIconUrl: DEFAULT_ICON_URL,
      hideLoginSso: false,
      hideVersionLink: false,
      contactMarkdown: '',
      copyrightText: '',
    }
  }
  return {
    productName: (props.config.product_name || '').trim() || DEFAULT_BRANDING.product_name,
    loginSubtitle: (props.config.login_subtitle || '').trim() || DEFAULT_BRANDING.login_subtitle,
    agentName: (props.config.default_agent_name || '').trim() || DEFAULT_BRANDING.default_agent_name,
    iconUrl: (props.config.icon_url || '').trim() || DEFAULT_ICON_URL,
    iosIconUrl: props.config.apple_touch_icon_url || (props.config.icon_url || '').trim() || DEFAULT_ICON_URL,
    hideLoginSso: !!props.config.hide_login_sso,
    hideVersionLink: !!props.config.hide_version_link,
    contactMarkdown: props.config.contact_markdown || '',
    copyrightText: (props.config.copyright_text || '').trim(),
  }
})

const displayIconUrl = computed(() => (iconLoadFailed.value ? DEFAULT_ICON_URL : effective.value.iconUrl))
const displayIosIconUrl = computed(() => (iosIconLoadFailed.value ? DEFAULT_ICON_URL : effective.value.iosIconUrl))

const onIconError = () => {
  if (displayIconUrl.value !== DEFAULT_ICON_URL) {
    iconLoadFailed.value = true
  }
}

const onIosIconError = () => {
  if (displayIosIconUrl.value !== DEFAULT_ICON_URL) {
    iosIconLoadFailed.value = true
  }
}

const contactHtml = computed(() => {
  if (!effective.value.contactMarkdown.trim()) return ''
  return renderMarkdown(effective.value.contactMarkdown)
})

const currentImpactChips = computed(() => {
  if (props.activeField && IMPACT_MAP[props.activeField]) {
    return IMPACT_MAP[props.activeField]
  }
  return ['登录页', '侧边栏', '浏览器标签页', '关于弹窗']
})

const hlClass = (key: BrandingPreviewField) =>
  highlightedKey.value === key
    ? 'ring-2 ring-primary ring-offset-2 bg-primary/5 transition-all duration-200'
    : 'transition-all duration-200'
</script>

<template>
  <div class="bg-white border border-gray-200/90 rounded-xl shadow-sm overflow-hidden flex flex-col lg:flex-1 lg:min-h-0">
    <!-- 顶部栏 -->
    <div class="px-4 py-3 border-b border-gray-100 bg-gray-50/70 flex items-center justify-between gap-2">
      <div class="flex items-center gap-2 min-w-0">
        <span class="text-sm font-semibold text-gray-900">实时预览</span>
        <span
          v-if="config.enabled"
          class="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium bg-blue-50 text-primary"
        >
          所见即所得
        </span>
        <span
          v-else
          class="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-50 text-amber-700"
        >
          总开关已关闭 · 预览默认品牌
        </span>
      </div>
      <label class="inline-flex items-center gap-1.5 text-xs text-gray-500 cursor-pointer select-none shrink-0">
        <input
          v-model="autoSync"
          type="checkbox"
          class="rounded border-gray-300 text-primary focus:ring-primary h-3.5 w-3.5"
        />
        <span>跟随编辑项</span>
      </label>
    </div>

    <!-- 场景切换 Tab -->
    <div class="flex items-center gap-1 p-2 bg-gray-50/60 border-b border-gray-100" role="tablist">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        type="button"
        role="tab"
        :aria-selected="activeTab === tab.key"
        class="flex-1 px-2.5 py-1.5 rounded-lg text-xs font-medium transition-all whitespace-nowrap"
        :class="
          activeTab === tab.key
            ? 'bg-white text-primary shadow-sm font-semibold'
            : 'text-gray-500 hover:text-gray-800 hover:bg-gray-200/50'
        "
        @click="activeTab = tab.key"
      >
        {{ tab.label }}
      </button>
    </div>

    <!-- 预览舞台 -->
    <div class="p-4 sm:p-5 bg-gradient-to-b from-slate-100/90 to-slate-200/60 min-h-[380px] flex-1 flex items-center justify-center overflow-y-auto custom-scrollbar">
      <!-- 1. 登录页预览 -->
      <div v-if="activeTab === 'login'" class="w-full h-full flex">
        <div
          class="w-full rounded-xl border border-slate-200/90 bg-gradient-to-br from-blue-50 via-white to-indigo-50/80 p-5 min-h-[348px] flex-1 flex flex-col items-center justify-between"
        >
          <div class="h-1" />
          <div class="w-full max-w-[360px] bg-white rounded-2xl border border-slate-200/80 shadow-md p-6 text-center">
            <div
              class="w-11 h-11 mx-auto mb-2.5 rounded-xl border border-gray-200 bg-white flex items-center justify-center overflow-hidden p-1"
              :class="hlClass('logo')"
            >
              <img :src="displayIconUrl" alt="Logo" class="w-full h-full object-contain" @error="onIconError" />
            </div>
            <div>
              <h4
                class="inline-block max-w-full break-words text-base font-bold text-slate-900 px-1.5 rounded-md"
                :class="hlClass('product_name')"
              >
                {{ effective.productName }}
              </h4>
            </div>
            <div class="mt-0.5 mb-3.5">
              <p
                class="inline-block max-w-full break-words text-xs text-slate-500 px-1.5 rounded-md"
                :class="hlClass('subtitle')"
              >
                {{ effective.loginSubtitle }}
              </p>
            </div>

            <!-- 账号 / SSO Tab -->
            <div
              class="flex bg-slate-100 p-0.5 rounded-lg mb-3.5 gap-1"
              :class="hlClass('sso')"
            >
              <div class="flex-1 py-1 text-[11px] font-medium rounded-md bg-white text-slate-900 shadow-sm">
                本地账号
              </div>
              <div
                v-if="!effective.hideLoginSso"
                class="flex-1 py-1 text-[11px] font-medium rounded-md text-slate-500"
              >
                SSO 登录
              </div>
            </div>

            <div class="space-y-2 text-left">
              <div class="h-8 rounded-lg border border-slate-200 bg-slate-50 px-2.5 flex items-center text-[11px] text-slate-400">
                请输入账号或邮箱
              </div>
              <div class="h-8 rounded-lg border border-slate-200 bg-slate-50 px-2.5 flex items-center text-[11px] text-slate-400">
                请输入密码
              </div>
            </div>
            <div class="mt-3 h-8 rounded-lg bg-primary text-white text-xs font-semibold flex items-center justify-center">
              登 录
            </div>
          </div>

          <div
            class="mt-4 text-[11px] text-center whitespace-pre-line break-words leading-relaxed px-2.5 py-1 rounded-md max-w-full"
            :class="[
              hlClass('copyright'),
              config.enabled && effective.copyrightText ? 'text-slate-500' : 'text-slate-400 italic',
            ]"
          >
            {{
              config.enabled && effective.copyrightText
                ? effective.copyrightText
                : config.enabled
                  ? '（未设置版权信息，登录页底部留空）'
                  : '（关闭品牌个性化时不显示自定义版权）'
            }}
          </div>
        </div>
      </div>

      <!-- 2. 工作台与标签页预览 -->
      <div v-else-if="activeTab === 'workspace'" class="w-full">
        <div class="bg-white border border-slate-300/80 rounded-xl overflow-hidden shadow-md">
          <!-- 浏览器顶部标签栏 -->
          <div class="bg-slate-200/90 px-2.5 pt-2 flex items-end gap-2.5">
            <div class="flex items-center gap-1.5 pb-2">
              <span class="w-2.5 h-2.5 rounded-full bg-red-400" />
              <span class="w-2.5 h-2.5 rounded-full bg-amber-400" />
              <span class="w-2.5 h-2.5 rounded-full bg-emerald-400" />
            </div>
            <div
              class="bg-white rounded-t-lg px-3 py-1.5 flex items-center gap-1.5 max-w-[230px] text-[11px] font-medium text-slate-800"
              :class="hlClass('product_name')"
            >
              <img :src="displayIconUrl" alt="Favicon" class="w-3.5 h-3.5 rounded-sm object-contain shrink-0" @error="onIconError" />
              <span class="truncate">{{ effective.productName }} - 工作台</span>
            </div>
          </div>

          <!-- 侧边栏 + 主对话区 -->
          <div class="grid grid-cols-[152px_1fr] min-h-[310px]">
            <div class="bg-slate-50 border-r border-gray-200/80 p-2.5 flex flex-col gap-1.5">
              <div class="flex items-center gap-2 p-1.5 rounded-lg">
                <div
                  class="w-6 h-6 rounded-md border border-gray-200 bg-white p-0.5 flex items-center justify-center shrink-0 overflow-hidden"
                  :class="hlClass('logo')"
                >
                  <img :src="displayIconUrl" alt="Logo" class="w-full h-full object-contain" @error="onIconError" />
                </div>
                <span
                  class="text-xs font-bold text-slate-900 truncate rounded px-1 -mx-1"
                  :class="hlClass('product_name')"
                >{{ effective.productName }}</span>
              </div>
              <div class="px-2.5 py-1.5 rounded-md bg-blue-50 text-primary text-xs font-semibold">对话工作台</div>
              <div class="px-2.5 py-1.5 rounded-md text-slate-500 text-xs">知识库</div>
              <div class="px-2.5 py-1.5 rounded-md text-slate-500 text-xs">智能体广场</div>
              <div class="px-2.5 py-1.5 rounded-md text-slate-500 text-xs">系统设置</div>
            </div>

            <div class="p-4 flex flex-col justify-between bg-white">
              <div class="my-auto text-center px-2">
                <div class="w-10 h-10 mx-auto mb-2.5 rounded-xl bg-blue-50 border border-blue-100 p-1.5 flex items-center justify-center overflow-hidden">
                  <img :src="displayIconUrl" alt="Agent" class="w-full h-full object-contain" @error="onIconError" />
                </div>
                <div
                  class="inline-block max-w-full break-words text-sm font-bold text-slate-900 px-2 py-0.5 rounded-md"
                  :class="hlClass('agent_name')"
                >
                  {{ effective.agentName }}
                </div>
                <p class="text-[11px] text-slate-400 mt-1">有什么我可以帮你的？随时开始对话</p>
              </div>

              <div class="border border-slate-200 rounded-lg px-3 py-2 text-[11px] text-slate-400 flex items-center justify-between">
                <span class="truncate">给 <strong class="text-slate-600">{{ effective.agentName }}</strong> 发消息...</span>
                <span class="text-primary font-semibold shrink-0 ml-2">发送</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 3. 关于弹窗预览 -->
      <div v-else-if="activeTab === 'about'" class="w-full">
        <div class="w-full max-w-[460px] mx-auto bg-white rounded-2xl border border-slate-200 shadow-md overflow-hidden">
          <div class="px-5 py-4 border-b border-gray-100 flex items-center gap-3">
            <div class="w-10 h-10 rounded-xl border border-gray-200 bg-white p-1 flex items-center justify-center shrink-0 overflow-hidden">
              <img :src="displayIconUrl" alt="Logo" class="w-full h-full object-contain" @error="onIconError" />
            </div>
            <div class="min-w-0 flex-1">
              <h4 class="text-sm font-bold text-slate-900 truncate">{{ effective.productName }}</h4>
              <div
                class="mt-1 flex items-center flex-wrap gap-2 text-[11px] text-slate-500 rounded px-1 -mx-1"
                :class="hlClass('version_link')"
              >
                <span>当前版本</span>
                <template v-if="!effective.hideVersionLink">
                  <span class="text-slate-300">·</span>
                  <span class="text-primary font-medium">检查更新</span>
                  <span class="text-primary font-medium">更新日志</span>
                  <span class="text-primary font-medium">仓库外链 ↗</span>
                </template>
                <span v-else class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-400 text-[10px]">
                  外链与版本检测已隐藏
                </span>
              </div>
            </div>
          </div>

          <div class="p-4">
            <div class="text-[11px] font-semibold text-slate-400 mb-2">联系与支持信息</div>
            <div
              class="rounded-xl border border-slate-100 bg-slate-50/80 p-3 min-h-[120px] max-h-[220px] overflow-y-auto custom-scrollbar"
              :class="hlClass('contact_md')"
            >
              <div
                v-if="contactHtml"
                class="prose prose-sm max-w-none break-words text-slate-700 text-xs leading-relaxed prose-headings:text-xs prose-headings:my-1.5 prose-p:my-1 prose-ul:my-1"
                v-html="contactHtml"
              />
              <p v-else class="text-xs text-slate-400 italic">
                暂未填写联系信息，此处将显示平台默认说明
              </p>
            </div>
          </div>
        </div>
      </div>

      <!-- 4. iPhone 桌面预览 -->
      <div v-else class="flex flex-col items-center gap-3">
        <div
          class="w-[248px] h-[340px] rounded-[28px] border-[6px] border-slate-800 p-4 shadow-xl flex flex-col justify-between transition-all duration-200"
          :class="
            iphoneLightWallpaper
              ? 'bg-gradient-to-br from-sky-100 via-violet-100 to-pink-100 text-slate-900'
              : 'bg-gradient-to-br from-sky-500 via-blue-600 to-indigo-700 text-white'
          "
        >
          <div>
            <div class="flex items-center justify-between text-[10px] font-semibold opacity-90">
              <span>09:41</span>
              <span>5G · 100%</span>
            </div>
            <div class="grid grid-cols-4 gap-2.5 mt-5">
              <div class="flex flex-col items-center gap-1">
                <div
                  class="w-11 h-11 rounded-[10px] overflow-hidden shadow-md bg-white flex items-center justify-center"
                  :class="hlClass('ios_icon')"
                >
                  <img :src="displayIosIconUrl" alt="iPhone Icon" class="w-full h-full object-cover" @error="onIosIconError" />
                </div>
                <span class="text-[10px] max-w-[52px] truncate text-center">{{ effective.productName }}</span>
              </div>
              <div v-for="app in ['邮件', '日历', '备忘录', '消息', '文档', '设置', 'Safari']" :key="app" class="flex flex-col items-center gap-1">
                <div class="w-11 h-11 rounded-[10px] bg-white/25 backdrop-blur-sm" />
                <span class="text-[10px] max-w-[48px] truncate text-center opacity-85">{{ app }}</span>
              </div>
            </div>
          </div>

          <div class="h-12 rounded-2xl bg-white/25 backdrop-blur-md flex items-center justify-around px-3">
            <span v-for="i in 4" :key="i" class="w-8 h-8 rounded-lg bg-white/35" />
          </div>
        </div>

        <button
          type="button"
          class="px-3 py-1 rounded-lg border border-gray-300 bg-white text-xs text-gray-600 hover:bg-gray-50 transition-colors"
          @click="iphoneLightWallpaper = !iphoneLightWallpaper"
        >
          切换{{ iphoneLightWallpaper ? '深色' : '浅色' }}壁纸
        </button>
      </div>
    </div>

    <!-- 底部影响范围提示 -->
    <div class="px-4 py-2.5 bg-white border-t border-gray-100 flex items-center justify-between gap-2 text-xs text-gray-500 flex-wrap">
      <span>{{ activeField ? '当前字段影响范围：' : '点击左侧字段可高亮定位生效区域' }}</span>
      <div class="flex items-center gap-1.5 flex-wrap">
        <span
          v-for="chip in currentImpactChips"
          :key="chip"
          class="px-2 py-0.5 rounded bg-slate-100 text-slate-600 text-[11px]"
        >
          {{ chip }}
        </span>
      </div>
    </div>
  </div>
</template>
