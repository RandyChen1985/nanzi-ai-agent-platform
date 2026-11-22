<template>
  <div class="relative space-y-3 sm:space-y-4">
    <header>
      <div class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div class="min-w-0">
          <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">应用中心</h1>
          <p class="mt-0.5 truncate text-sm text-gray-500 dark:text-gray-400">企业场景应用</p>
        </div>
        <label class="relative block w-full sm:max-w-xs">
          <span class="sr-only">搜索应用</span>
          <svg
            class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            v-model.trim="query"
            type="search"
            placeholder="搜索应用"
            class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-9 pr-3 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100 dark:focus:border-blue-600 dark:focus:ring-blue-900/40"
          />
        </label>
      </div>
    </header>

    <p
      v-if="loadError"
      class="rounded-xl border border-amber-200/80 bg-amber-50 px-3.5 py-2.5 text-xs leading-5 text-amber-900 dark:border-amber-900/40 dark:bg-amber-950/30 dark:text-amber-100"
    >
      {{ loadError }}（已回退本地种子目录）
    </p>

    <div v-if="loading" class="py-10 text-center text-sm text-gray-400">加载应用目录…</div>

    <div
      v-else-if="!catalog.length"
      class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-900/30 dark:text-gray-400"
    >
      暂无可用应用
    </div>

    <div v-else class="wb space-y-1">
      <section v-if="showPinnedSection" class="wb-section py-2">
        <div class="wb-section-h mb-2 flex items-center justify-between px-1">
          <h2 class="text-[13px] font-semibold text-gray-500 dark:text-gray-400">常用</h2>
          <span class="text-xs text-gray-400 dark:text-gray-500">置顶 · 个人维度</span>
        </div>
        <div
          v-if="displayedPinnedApps.length"
          class="wb-grid grid grid-cols-3 gap-x-0.5 gap-y-1 sm:grid-cols-4 xl:grid-cols-6"
        >
          <button
            v-for="app in displayedPinnedApps"
            :key="`pin-${app.id}`"
            type="button"
            class="app-tile group relative flex flex-col items-center gap-2 rounded-[10px] px-2 pb-3 pt-3.5 text-center hover:bg-gray-100 dark:hover:bg-gray-800/70"
            @click="launchApp(app)"
          >
            <span
              class="flex h-12 w-12 items-center justify-center rounded-xl"
              :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
              aria-hidden="true"
            >
              <AppCenterIconGlyph :icon="app.icon" />
            </span>
            <span class="max-w-[84px] text-xs leading-tight text-gray-800 dark:text-gray-200">{{ app.name }}</span>
            <span
              v-if="shouldShowAppTileStatusBadge(app.status)"
              class="absolute bottom-1 left-1/2 max-w-[72px] -translate-x-1/2 truncate rounded px-1 py-px text-[9px] font-medium leading-none"
              :class="APP_CENTER_STATUS_CLASS[app.status!]"
            >
              {{ app.status }}
            </span>
            <span
              class="absolute right-1 top-1 inline-flex h-6 w-6 items-center justify-center rounded-md text-amber-500"
              title="取消常用"
              aria-label="取消常用"
              @click.stop="togglePin(app.id)"
            >
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <path d="M16 12V4h1V2H7v2h1v8l-2 2v2h5.2v6h1.6v-6H18v-2l-2-2z" />
              </svg>
            </span>
          </button>
        </div>
        <p v-else class="px-1 py-4 text-center text-xs text-gray-400 dark:text-gray-500">
          还没有常用应用，点击磁贴右上角图钉即可钉到常用
        </p>
      </section>

      <section v-for="group in categoryGroups" :key="group.category" class="wb-section py-2">
        <div class="wb-section-h mb-2 flex items-center justify-between px-1">
          <h2 class="text-[13px] font-semibold text-gray-500 dark:text-gray-400">{{ group.category }}</h2>
        </div>
        <div class="wb-grid grid grid-cols-3 gap-x-0.5 gap-y-1 sm:grid-cols-4 xl:grid-cols-6">
          <button
            v-for="app in group.apps"
            :key="app.id"
            type="button"
            class="app-tile group relative flex flex-col items-center gap-2 rounded-[10px] px-2 pb-3 pt-3.5 text-center hover:bg-gray-100 dark:hover:bg-gray-800/70"
            @click="launchApp(app)"
          >
            <span
              class="flex h-12 w-12 items-center justify-center rounded-xl"
              :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
              aria-hidden="true"
            >
              <AppCenterIconGlyph :icon="app.icon" />
            </span>
            <span class="max-w-[84px] text-xs leading-tight text-gray-800 dark:text-gray-200">{{ app.name }}</span>
            <span
              v-if="shouldShowAppTileStatusBadge(app.status)"
              class="absolute bottom-1 left-1/2 max-w-[72px] -translate-x-1/2 truncate rounded px-1 py-px text-[9px] font-medium leading-none"
              :class="APP_CENTER_STATUS_CLASS[app.status!]"
            >
              {{ app.status }}
            </span>
            <span
              class="absolute right-1 top-1 inline-flex h-6 w-6 items-center justify-center rounded-md text-gray-400 opacity-0 transition-opacity hover:bg-gray-200 hover:text-amber-500 group-hover:opacity-100 group-focus-within:opacity-100 dark:hover:bg-gray-700"
              :class="pinnedSet.has(app.id) ? 'text-amber-500 opacity-100' : ''"
              :title="pinnedSet.has(app.id) ? '取消常用' : '钉到常用'"
              :aria-label="pinnedSet.has(app.id) ? '取消常用' : '钉到常用'"
              @click.stop="togglePin(app.id)"
            >
              <svg
                class="h-3.5 w-3.5"
                viewBox="0 0 24 24"
                :fill="pinnedSet.has(app.id) ? 'currentColor' : 'none'"
                stroke="currentColor"
                stroke-width="2"
                aria-hidden="true"
              >
                <path d="M16 12V4h1V2H7v2h1v8l-2 2v2h5.2v6h1.6v-6H18v-2l-2-2z" />
              </svg>
            </span>
          </button>
        </div>
      </section>

      <p
        v-if="query && !categoryGroups.length"
        class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-900/30 dark:text-gray-400"
      >
        没有匹配「{{ query }}」的应用
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import AppCenterIconGlyph from "@/components/apps/AppCenterIconGlyph.vue"
import { appCenterApi, mapRecordToAppCenterItem } from "@/api/appCenter"
import { useToast } from "@/composables/useToast"
import {
  APP_CENTER_CATALOG,
  APP_CENTER_STATUS_CLASS,
  APP_CENTER_TONE_CLASS,
  loadPinnedAppIds,
  matchesAppCenterQuery,
  savePinnedAppIds,
  shouldShowAppTileStatusBadge,
  type AppCenterItem,
} from "@/constants/appCenterCatalog"

const router = useRouter()
const { showToast } = useToast()
const query = ref("")
const pinnedIds = ref<string[]>([])
const catalog = ref<AppCenterItem[]>([...APP_CENTER_CATALOG])
const loading = ref(true)
const loadError = ref("")

const pinnedSet = computed(() => new Set(pinnedIds.value))

const pinnedApps = computed(() => catalog.value.filter((a) => pinnedSet.value.has(a.id)))

const displayedPinnedApps = computed(() =>
  pinnedApps.value.filter((app) => matchesAppCenterQuery(app, query.value)),
)

const showPinnedSection = computed(() => !query.value.trim() || displayedPinnedApps.value.length > 0)

const categoryGroups = computed(() => {
  const map = new Map<string, AppCenterItem[]>()
  for (const app of catalog.value) {
    if (!matchesAppCenterQuery(app, query.value)) continue
    const cat = app.category || "未分类"
    const list = map.get(cat) ?? []
    if (!map.has(cat)) map.set(cat, list)
    list.push(app)
  }
  return [...map.entries()].map(([category, apps]) => ({ category, apps }))
})

function isExternalLaunch(app: AppCenterItem): boolean {
  return app.app_type === "external" || Boolean((app.external_url || "").trim())
}

async function launchApp(app: AppCenterItem) {
  if (app.status === "停用") {
    showToast("此应用暂停服务", "error")
    return
  }
  if (app.openable === false) {
    showToast("暂不可用", "error")
    return
  }
  if (isExternalLaunch(app)) {
    try {
      const ticket = await appCenterApi.createExternalTicket(app.id)
      const url = ticket.launch_url || ticket.external_url
      if (!url) {
        showToast("外链地址未配置", "error")
        return
      }
      window.open(url, "_blank", "noopener,noreferrer")
    } catch (e: unknown) {
      const detail = (e as { response?: { data?: { detail?: { message?: string } | string } } })
        ?.response?.data?.detail
      const msg =
        (typeof detail === "object" && detail?.message) ||
        (typeof detail === "string" ? detail : "") ||
        "外链签发失败"
      showToast(msg, "error")
    }
    return
  }
  void router.push(app.path)
}

function togglePin(id: string) {
  const next = pinnedIds.value.includes(id)
    ? pinnedIds.value.filter((x) => x !== id)
    : [...pinnedIds.value, id]
  pinnedIds.value = next
  savePinnedAppIds(next)
}

async function loadCatalog() {
  loading.value = true
  loadError.value = ""
  try {
    const data = await appCenterApi.listApps()
    const items = (data.items || []).map(mapRecordToAppCenterItem)
    catalog.value = items.length ? items : []
  } catch (e: unknown) {
    const msg =
      (e as { response?: { data?: { detail?: { message?: string } | string } } })?.response?.data
        ?.detail
    loadError.value =
      (typeof msg === "object" && msg?.message) ||
      (typeof msg === "string" ? msg : "") ||
      "目录加载失败"
    catalog.value = [...APP_CENTER_CATALOG]
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  pinnedIds.value = loadPinnedAppIds()
  void loadCatalog()
})
</script>
