/**
 * Axios 全局配置
 * 统一处理请求/响应拦截、错误处理
 */
import axios from 'axios'
import type { AxiosError, InternalAxiosRequestConfig } from 'axios'
import { clearUserScopedStorage } from './sessionCleanup'
import {
  isStaleAuthRequest,
  isEmbeddedAuthContext,
  markAuthExpired,
  markStaleAuthError,
  redirectToLoginOnce,
  shouldIgnoreAuthInvalidation,
  stampAuthEpoch,
} from './authSessionEvents'

// 创建 axios instance
const instance = axios.create({
  // 不需要 baseURL，Vite 代理会自动转发 /api 请求到后端
  timeout: 60000, // 默认提高到 1 分钟，复杂任务请在请求中手动覆盖
  headers: {
    'Content-Type': 'application/json',
  },
  withCredentials: true, // Auto send cookies
})

// 请求拦截器
instance.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    // 记录请求发起时的认证代次；重新登录/换票后，旧代次迟到的 401 会被识别并跳过全局失效处理。
    stampAuthEpoch(config)
    // FormData 必须由浏览器自动带 multipart boundary；全局 application/json 会导致 file 字段丢失
    if (config.data instanceof FormData && config.headers) {
      delete config.headers['Content-Type']
    }

    // 门户认证统一依赖同源 HttpOnly Cookie（portal_session），不再从 localStorage 注入任何凭据：
    // 凭据不进 JS 可读的存储，即使发生 XSS 也无法带走会话凭据。
    // 嵌入场景的显式 Bearer 令牌由其自身按需注入（EmbedChat / BrowserPanel）。
    return config
  },
  (error: AxiosError) => {
    console.error('Request error:', error)
    return Promise.reject(error)
  }
)

// 响应拦截器
instance.interceptors.response.use(
  (response) => {
    return response
  },
  (error: AxiosError) => {
    // 统一错误处理
    if (error.response) {
      const status = error.response.status
      const data: any = error.response.data
      
      switch (status) {
        case 401:
          if (isStaleAuthRequest(error.config)) {
            markStaleAuthError(error)
            console.warn("[Auth] 401 from stale auth epoch ignored.");
            break;
          }
          if (shouldIgnoreAuthInvalidation(error.config)) {
            console.warn("[Auth] 401 unauthorized suppressed for probe request.");
            break;
          }
          // In embedded mode we don't force redirect to /login or clear host storage,
          // but we still broadcast auth-expired so background pollers halt immediately.
          if (isEmbeddedAuthContext()) {
            markAuthExpired({ url: error.config?.url, status: 401, embedded: true })
            console.warn("[Auth] 401 unauthorized suppressed for embed request; polling halted.");
            break;
          }
          // 先广播失效让页面内全部后台轮询立即停表（即使 beforeunload 弹窗暂时阻断跳转也不会继续刷 401）。
          markAuthExpired({ url: error.config?.url, status: 401, embedded: false })
          // 未授权，清除本地存储并跳转登录。
          //
          // 与 main.ts 的 401 拦截器同理：本地清理不构成登出；门户会话 Cookie 是
          // HttpOnly，document.cookie 无法增删，故不在此处尝试删 Cookie（会话失效
          // 只能由后端 logout 完成）。
          //
          // 清理范围统一由 `sessionCleanup` 决定：此前这里手写 removeItem，漏掉了
          // 导航快照、MCP 会话令牌以及整个 sessionStorage，换号后会看到上一个人的
          // 菜单/业务状态（见 2026-11 换号串菜单排查）。
          clearUserScopedStorage()
          redirectToLoginOnce()
          break;
          
        case 403:
          console.error('权限不足:', data.detail || '您没有权限执行此操作')
          break
          
        case 404:
          console.error('资源未找到:', data.detail || '请求的资源不存在')
          break
          
        case 422:
          // 验证错误
          console.error('验证错误:', data.detail || '请求参数不正确')
          break
          
        case 500:
          console.error('服务器错误:', data.detail || '服务器内部错误，请稍后重试')
          break
          
        default:
          console.error('请求失败:', data.detail || `请求失败 (${status})`)
      }
    } else if (error.request) {
      // 请求已发出但没有收到响应
      console.error('网络错误:', '网络连接失败，请检查网络设置')
    } else {
      // 其他错误
      console.error('请求错误:', error.message)
    }
    
    return Promise.reject(error)
  }
)

export default instance
