/**
 * 应用中心开发者入驻状态（对齐原型 localStorage，后续可换服务端档案）。
 */
import { computed, ref } from 'vue'

const ONBOARD_FLAG_KEY = 'nanzi_app_center_onboarded'
const ONBOARD_DATA_KEY = 'nanzi_app_center_onboard'

export interface AppCenterOnboardProfile {
  team: string
  contact: string
  email: string
  org: string
  domain: string
  cert: string
  agree: boolean
}

const DEFAULT_PROFILE: AppCenterOnboardProfile = {
  team: '',
  contact: '',
  email: '',
  org: '',
  domain: '办公软件',
  cert: '',
  agree: false,
}

function readOnboarded(): boolean {
  try {
    return localStorage.getItem(ONBOARD_FLAG_KEY) === '1'
  } catch {
    return false
  }
}

function readProfile(): AppCenterOnboardProfile {
  try {
    const raw = localStorage.getItem(ONBOARD_DATA_KEY)
    if (!raw) return { ...DEFAULT_PROFILE }
    const parsed = JSON.parse(raw) as Partial<AppCenterOnboardProfile>
    return { ...DEFAULT_PROFILE, ...parsed }
  } catch {
    return { ...DEFAULT_PROFILE }
  }
}

const onboarded = ref(readOnboarded())
const profile = ref<AppCenterOnboardProfile>(readProfile())

export function useAppCenterDeveloper() {
  const isOnboarded = computed(() => onboarded.value)

  function saveProfile(next: AppCenterOnboardProfile) {
    profile.value = { ...next }
    try {
      localStorage.setItem(ONBOARD_DATA_KEY, JSON.stringify(profile.value))
    } catch {
      /* ignore quota */
    }
  }

  function completeOnboard(next: AppCenterOnboardProfile) {
    saveProfile(next)
    onboarded.value = true
    try {
      localStorage.setItem(ONBOARD_FLAG_KEY, '1')
    } catch {
      /* ignore */
    }
  }

  function resetOnboardForTests() {
    onboarded.value = false
    profile.value = { ...DEFAULT_PROFILE }
    try {
      localStorage.removeItem(ONBOARD_FLAG_KEY)
      localStorage.removeItem(ONBOARD_DATA_KEY)
    } catch {
      /* ignore */
    }
  }

  return {
    isOnboarded,
    profile,
    saveProfile,
    completeOnboard,
    resetOnboardForTests,
  }
}
