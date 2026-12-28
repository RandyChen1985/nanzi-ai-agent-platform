import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './style.css'
import App from '@/App.vue'
import router from '@/router'
import { tooltip } from '@/directives/tooltip'
import { clearUserScopedStorage } from './utils/sessionCleanup'
import {
  isStaleAuthRequest,
  isEmbeddedAuthContext,
  markAuthExpired,
  markStaleAuthError,
  redirectToLoginOnce,
  shouldIgnoreAuthInvalidation,
  stampAuthEpoch,
} from './utils/authSessionEvents'
import { recoverFromChunkError } from './utils/chunkLoadRecovery'
import { installScrollbarReveal } from './utils/scrollbarReveal'

import axios from 'axios'

// 门户认证统一依赖同源 HttpOnly Cookie（portal_session），不再从 localStorage 注入 X-API-Key：
// 凭据不进 JS 可读的存储，即使发生 XSS 也无法带走会话凭据。
// 显式传入 X-API-Key / Authorization 的调用方不受影响（本文件不做任何覆盖）。
// 嵌入场景的凭据由 EmbedChat 自行注入。

// Global Axios Interceptor for 401 Unauthorized
// 请求侧记录发起时的认证代次，供 401 响应判断是否属于旧会话的迟到请求。
axios.interceptors.request.use(
  config => stampAuthEpoch(config),
  error => Promise.reject(error)
)

axios.interceptors.response.use(
  response => response,
  error => {
    if (error.response && error.response.status === 401) {
      if (isStaleAuthRequest(error.config)) {
        markStaleAuthError(error)
        console.warn("[Auth] 401 from stale auth epoch ignored");
        return Promise.reject(error)
      }
      if (shouldIgnoreAuthInvalidation(error.config)) {
        console.warn("[Auth] 401 error suppressed for probe request");
        return Promise.reject(error);
      }
      // In embedded mode we don't want to force redirect to login;
      // still broadcast auth-expired so active background pollers stop immediately.
      if (isEmbeddedAuthContext()) {
        markAuthExpired({ url: error.config?.url, status: 401, embedded: true })
        console.warn("[Auth] 401 error suppressed for embed request; polling halted");
        return Promise.reject(error);
      }

      // 先广播认证失效停掉页面内全部轮询，再清理客户端存储并防重入跳转登录。
      markAuthExpired({ url: error.config?.url, status: 401, embedded: false })

      // 清理范围统一由 `utils/sessionCleanup` 决定：这里和 `utils/axios.ts` 的 401
      // 分支此前各写一份 removeItem，都漏掉了导航快照、MCP 会话令牌和 sessionStorage，
      // 换账号后能看到上一个人的菜单/业务状态。
      //
      // 注意这只影响前端本地副本，**不构成登出**：门户会话 Cookie 是 HttpOnly，
      // JS 既读不到也写不了；会话真正失效只有两条路：后端
      // POST /api/portal/auth/logout（吊销 Redis 会话 + delete_cookie），或自然过期。
      clearUserScopedStorage()
      redirectToLoginOnce()
    }
    return Promise.reject(error)
  }
)

const app = createApp(App)
app.use(createPinia())
app.use(router)

// 注册全局提示指令 v-tooltip：统一替代浏览器原生 title
app.directive('tooltip', tooltip)

// 注册全局权限指令 v-has-perm
app.directive('has-perm', {
  mounted(el, binding) {
    const { value } = binding;
    if (!value) return;

    const userInfoStr = localStorage.getItem('user_info');
    
    const applyDisabled = () => {
      el.disabled = true;
      el.classList.add('opacity-50', 'cursor-not-allowed', 'filter', 'grayscale-[0.5]');
      el.title = '暂无操作权限';
      // 阻止所有点击事件
      el.style.pointerEvents = 'none';
    };

    if (!userInfoStr) {
      applyDisabled();
      return;
    }

    try {
      const userInfo = JSON.parse(userInfoStr);
      if (userInfo.role === 'admin') return;

      // Backwards compatibility: check for flat list first, then legacy elements object
      const permissions = userInfo.permissions || [];
      const hasPermission = Array.isArray(permissions) 
        ? permissions.includes(value)
        : permissions.elements?.includes(value);

      if (!hasPermission) {
        applyDisabled();
      }
    } catch (e) {
      applyDisabled();
    }
  }
})

// Vite 预加载静态资源失败（典型于重新部署后旧 chunk 已被替换）：若成功触发重载恢复，则阻止默认抛错
window.addEventListener('vite:preloadError', (event) => {
  if (recoverFromChunkError()) {
    event.preventDefault()
  }
})

// 滚动条「滚动时才出现」：样式在 style.css 的 .custom-scrollbar，显隐靠
// scroll 事件给容器打 data-scroll-active（纯 CSS 没有「正在滚动」这个状态）。
// 文档级只挂这一处，别在组件里重复安装。
installScrollbarReveal()

app.mount('#app')

// 拉取平台时区（公开配置），供任务中心等展示对齐业务时区
void import('@/utils/axios')
  .then(({ default: api }) => api.get('/api/portal/auth/config/public'))
  .then((response) => {
    const tz = response.data?.data?.platform_timezone
    if (tz) {
      return import('@/utils/platformTimezone').then(({ setPlatformTimezone }) => {
        setPlatformTimezone(tz)
      })
    }
  })
  .catch(() => {
    /* ignore bootstrap failures */
  })
