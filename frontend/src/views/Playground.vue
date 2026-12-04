<script setup lang="ts">
// 只静态引 CSS，不静态引组件。
//
// `@scalar/api-reference` 的源码约 55MB、数千个模块，是整条构建链里最大的单个依赖
// （和 mermaid 83MB、echarts 54MB 同级）。静态 import 会让它进入常规 chunk 图，
// Rollup 生成阶段要拼接的 chunk 因此过大——`./dev.sh` 的 `vite build` 就是在这里
// 「Reached heap limit」的。改成动态 import 后它单独成 chunk，只有真正打开 API 调试页
// 才下载，构建与首屏都受益。
//
// CSS 仍然静态引入是有意的：它落在本页（懒加载）自己的 CSS 里，不会进主 CSS；
// 而保持静态能保证样式顺序与原先一致——本页 `<style scoped>` 里大量 `:deep()`
// 覆盖 Scalar 内部类名，CSS 若改成运行时注入会排到覆盖规则之后，反而把覆盖顶掉。
import '@scalar/api-reference/style.css'
import { computed, onMounted, ref, shallowRef, type Component } from 'vue'
import { clearUserSession } from '../utils/userSession'

/**
 * Scalar 组件本体（异步）。
 *
 * 与 `openapi.json` 的拉取**并行**开始下载：等 spec 解析完再开始下载 55MB，
 * 用户会对着转圈多等很久；并行的话多数情况下两个一起就绪。
 * 加载失败单独记一条错误，不伪装成「凭证失效」——那是完全不同的处置动作。
 */
const ApiReference = shallowRef<Component | null>(null)
const scalarError = ref('')

const loadScalarReference = async (): Promise<void> => {
  // 重试入口与首次加载共用这个函数：进来先清错误，否则「重试成功」仍卡在错误块上
  scalarError.value = ''
  try {
    const mod = await import('@scalar/api-reference')
    ApiReference.value = mod.ApiReference
  } catch (e) {
    console.error('Failed to load ApiReference', e)
    scalarError.value = 'API 调试器加载失败，请检查网络后刷新页面重试。'
  }
}

// 门户凭据由同源 HttpOnly Cookie 承载，前端不再从 localStorage 读取。
// token 为空时，Scalar 的 Try-it 请求仍会携带同源 Cookie。
const apiKey = ref('')
const specContent = ref<any>(null)
const authError = ref(false)

onMounted(async () => {
  // 不 await：与下面的 spec 拉取并行进行，先完成哪个都不影响另一个
  void loadScalarReference()
  try {
    const response = await fetch('/openapi.json')
    if (!response.ok) throw new Error('Failed to fetch openapi.json')
    const spec = await response.json()
    
    // Filter paths to only include those starting with /api/v1
    const filteredPaths: Record<string, any> = {}
    if (spec.paths) {
      Object.keys(spec.paths).forEach(path => {
        if (path.startsWith('/api/v1')) {
          filteredPaths[path] = spec.paths[path]
        }
      })
      spec.paths = filteredPaths
    }
    
    specContent.value = spec
  } catch (e) {
    console.error('Failed to load or filter openapi.json', e)
    // If we get a 401/403 here, it might mean the session is actually invalid
    authError.value = true
  }
})

const configuration = computed(() => ({
  spec: {
    content: specContent.value,
  },
  authentication: {
    preferredSecurityScheme: 'APIKeyHeader',
    apiKey: {
      token: apiKey.value
    }
  },
  theme: 'default',
  hideDownloadButton: true
} as const))

const goToLogin = () => {
  // 与其它 401 出口共用同一份清理清单，避免残留导航快照 / 业务偏好
  clearUserSession()
  window.location.href = '/login'
}
</script>

<template>
  <div class="bg-white rounded-lg shadow min-h-full flex flex-col">
    <!-- Auth Error State -->
    <div v-if="authError" class="flex-1 flex flex-col items-center justify-center p-12 text-center">
      <div class="w-16 h-16 bg-red-50 text-red-500 rounded-full flex items-center justify-center mb-6 shadow-sm border border-red-100">
        <svg class="w-8 h-8" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m0 4h.01M5.071 19.071A9 9 0 1118.929 5.071M12 9v4m-7.071 3.071L12 12V9" />
        </svg>
      </div>
      <h3 class="text-lg font-bold text-gray-800 mb-2">登录已超时或凭证失效</h3>
      <p class="text-sm text-gray-500 max-w-sm mb-8 leading-relaxed">
        为了保障您的数据安全，API 调试功能需要有效的验证凭证。请尝试重新登录系统后再进行操作。
      </p>
      <button 
        @click="goToLogin"
        class="px-6 py-2.5 bg-primary text-white text-sm font-bold rounded-xl hover:bg-primary-dark transition-all shadow-lg shadow-primary/20 flex items-center"
      >
        <svg class="w-4 h-4 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 16l-4-4m0 0l4-4m-4 4h14m-5 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
        </svg>
        重新登录系统
      </button>
    </div>

    <!-- Scalar 组件本体加载失败：与「凭证失效」分开提示，处置动作不同 -->
    <div v-else-if="scalarError" class="flex-1 flex flex-col items-center justify-center p-12 text-center">
      <div class="w-16 h-16 bg-amber-50 text-amber-500 rounded-full flex items-center justify-center mb-6 shadow-sm border border-amber-100">
        <svg class="w-8 h-8" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v3.75m9-.75a9 9 0 11-18 0 9 9 0 0118 0zm-9 3.75h.008v.008H12v-.008z" />
        </svg>
      </div>
      <h3 class="text-lg font-bold text-gray-800 mb-2">调试器加载失败</h3>
      <p class="text-sm text-gray-500 max-w-sm mb-8 leading-relaxed">{{ scalarError }}</p>
      <button
        @click="loadScalarReference"
        class="px-6 py-2.5 bg-primary text-white text-sm font-bold rounded-xl hover:bg-primary-dark transition-all shadow-lg shadow-primary/20"
      >重试</button>
    </div>

    <!-- loading State -->
    <div v-else-if="!specContent || !ApiReference" class="flex-1 flex flex-col items-center justify-center p-12 text-center text-gray-400">
      <div class="w-10 h-10 border-4 border-gray-100 border-t-primary rounded-full animate-spin mb-4"></div>
      <p class="text-sm font-medium">
        {{ !specContent ? '正在解析 API 定义文件...' : '正在加载 API 调试器...' }}
      </p>
    </div>

    <!-- Normal Content -->
    <component :is="ApiReference" v-else :configuration="configuration" />
  </div>
</template>

<style scoped>
/* Removed h-full and overflow-hidden to allow natural scrolling within the dashboard content area */

/* Localization Overrides */

/* "Test Request" Button Styling */
:deep(.show-api-client-button) {
  background: var(--color-primary, #1677ff) !important;
  color: white !important;
  border-radius: 8px !important;
  font-weight: 600 !important;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08) !important;
  border: none !important;
  transition: background-color 0.15s ease !important;
  padding: 8px 16px !important;
}

:deep(.show-api-client-button:hover) {
  background: var(--color-primary-dark, #0958d9) !important;
}

:deep(.show-api-client-button span) {
  font-size: 0 !important;
}
:deep(.show-api-client-button span::after) {
  content: '调试接口';
  font-size: 14px;
}

/* "Body" Header */
:deep(.request-body-title) {
    font-size: 0 !important;
}
:deep(.request-body-title::after) {
    content: '请求体';
    font-size: 13px;
    font-weight: 500;
}

/* Generic Headers (Responses, Parameters) - This is tricky as classes are generic */
/* Attempting to target via text content is impossible directly in CSS. */
/* We will target specific containers where we know the order or structure */

/* Responses Header often has specific classes */
/* .text-c-1.mt-3.mb-3.leading-\[1\.45\].font-medium */
/* Since we can't be precise without unique classes, we will skip riskier generic overrides */
/* But "Operation" title sections might be targetable */

:deep(.scalar-card-header-title) {
  font-size: 0 !important;
}
:deep(.scalar-card-header-title::after) {
  content: '接口定义'; /* Or 'Operations' translated */
  font-size: 1rem;
}
</style>
