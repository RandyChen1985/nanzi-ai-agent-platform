import { ref, computed } from 'vue'

function readStoredUserInfo(): Record<string, any> | null {
  try {
    const raw = localStorage.getItem('user_info')
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

const sharedUserInfo = ref<Record<string, any> | null>(readStoredUserInfo())
let listenersBound = false

function syncSharedUserInfo() {
  sharedUserInfo.value = readStoredUserInfo()
}

function ensureUserInfoListeners() {
  if (listenersBound || typeof window === 'undefined') return
  listenersBound = true
  window.addEventListener('nanzi:user-info-updated', syncSharedUserInfo)
  window.addEventListener('storage', (event: StorageEvent) => {
    if (event.key === null || event.key === 'user_info') {
      syncSharedUserInfo()
    }
  })
}

export function useUser() {
  ensureUserInfoListeners()
  syncSharedUserInfo()

  const userInfo = sharedUserInfo

  const isAdmin = computed(() => {
    if (userInfo.value?.role === 'admin') return true
    const roles = userInfo.value?.roles
    return Array.isArray(roles) && roles.includes('admin')
  })

  const hasPermission = (perm: string) => {
    if (isAdmin.value) return true
    const permissions = userInfo.value?.permissions
    if (Array.isArray(permissions)) {
      return permissions.includes(perm)
    }
    // Fallback for legacy nested object structure
    if (permissions && typeof permissions === 'object') {
      const menus = (permissions as { menus?: string[]; elements?: string[] }).menus || []
      const elements = (permissions as { menus?: string[]; elements?: string[] }).elements || []
      if (perm.startsWith('menu:')) return menus.includes(perm)
      return elements.includes(perm)
    }
    return false
  }

  const refreshUser = () => {
    syncSharedUserInfo()
  }

  return {
    userInfo,
    isAdmin,
    hasPermission,
    refreshUser
  }
}
