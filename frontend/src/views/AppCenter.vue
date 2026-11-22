<template>
  <div class="flex h-full min-h-0 flex-col gap-4">
    <!-- Header -->
    <header class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div class="min-w-0">
        <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">应用中心</h1>
        <p class="mt-0.5 text-sm text-gray-500 dark:text-gray-400">发现并打开企业场景应用</p>
      </div>
      <div class="flex w-full items-center gap-2 sm:w-auto">
        <button
          v-if="!showAppFlowGuide"
          type="button"
          class="hidden shrink-0 whitespace-nowrap text-xs font-medium text-gray-500 underline-offset-2 transition-colors hover:text-blue-600 hover:underline sm:inline"
          title="重新在页面顶部显示流程引导"
          @click="restoreAppFlowGuide"
        >
          显示指引
        </button>
        <label class="relative block min-w-0 flex-1 sm:w-64 sm:flex-none">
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
            placeholder="搜索名称、分类或能力"
            class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-9 pr-3 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100 dark:focus:border-blue-600 dark:focus:ring-blue-900/40"
          />
        </label>
      </div>
    </header>

    <!-- 应用中心 5 步使用指引（对齐任务调度台） -->
    <div v-if="showAppFlowGuide" class="flex-shrink-0">
      <AppCenterFlowGuideBanner
        mode="user"
        @action="handleAppBannerAction"
        @close="handleCloseAppFlowGuide"
        @dismiss="handleDismissAppFlowGuide"
      />
    </div>

    <p
      v-if="loadError"
      class="rounded-xl border border-amber-200/80 bg-amber-50 px-3.5 py-2.5 text-xs leading-5 text-amber-900 dark:border-amber-900/40 dark:bg-amber-950/30 dark:text-amber-100"
    >
      {{ loadError }}（已显示本地目录）
    </p>

    <div v-if="loading" class="rounded-2xl border border-dashed border-gray-200 py-16 text-center text-sm text-gray-400 dark:border-gray-700">
      加载应用目录…
    </div>

    <div
      v-else-if="!catalog.length"
      class="rounded-2xl border border-dashed border-gray-300 bg-gray-50 px-4 py-12 text-center dark:border-gray-700 dark:bg-gray-900/30"
    >
      <p class="text-sm text-gray-500 dark:text-gray-400">暂无可用应用</p>
      <p class="mt-1 text-xs text-gray-400">管理员上架后会出现在这里</p>
    </div>

    <!-- Main layout: sidebar + content -->
    <div v-else class="flex min-h-0 flex-1 gap-5">
      <!-- Left sidebar: category nav -->
      <aside class="hidden w-44 shrink-0 md:flex md:flex-col md:gap-0.5">
        <button
          v-for="item in navItems"
          :key="item.key"
          type="button"
          class="flex w-full items-center justify-between rounded-lg px-3 py-2 text-sm transition-colors"
          :class="
            categoryFilter === item.key
              ? 'bg-blue-50 font-semibold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
              : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100'
          "
          @click="categoryFilter = item.key"
        >
          <span class="flex items-center gap-2 min-w-0">
            <!-- pin icon for 常用 -->
            <svg
              v-if="item.key === '__pinned__'"
              class="h-3.5 w-3.5 shrink-0"
              viewBox="0 0 24 24"
              fill="currentColor"
              aria-hidden="true"
            >
              <path d="M16 12V4h1V2H7v2h1v8l-2 2v2h5.2v6h1.6v-6H18v-2l-2-2z" />
            </svg>
            <!-- grid icon for 全部 -->
            <svg
              v-else-if="item.key === 'all'"
              class="h-3.5 w-3.5 shrink-0"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              aria-hidden="true"
            >
              <rect x="3" y="3" width="7" height="7" rx="1" />
              <rect x="14" y="3" width="7" height="7" rx="1" />
              <rect x="3" y="14" width="7" height="7" rx="1" />
              <rect x="14" y="14" width="7" height="7" rx="1" />
            </svg>
            <!-- folder icon for categories -->
            <svg
              v-else
              class="h-3.5 w-3.5 shrink-0"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              aria-hidden="true"
            >
              <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
            </svg>
            <span class="truncate">{{ item.label }}</span>
          </span>
          <span
            class="ml-1 shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
            :class="
              categoryFilter === item.key
                ? 'bg-blue-100 text-blue-700 dark:bg-blue-900/50 dark:text-blue-300'
                : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'
            "
          >
            {{ item.count }}
          </span>
        </button>
      </aside>

      <!-- Mobile: horizontal chips (shown when sidebar is hidden) -->
      <div class="flex flex-wrap gap-1.5 md:hidden">
        <button
          v-for="item in navItems"
          :key="item.key"
          type="button"
          class="rounded-full px-2.5 py-1 text-xs font-medium transition-colors"
          :class="
            categoryFilter === item.key
              ? 'bg-blue-50 text-blue-700 ring-1 ring-blue-200 dark:bg-blue-950/40 dark:text-blue-300 dark:ring-blue-900'
              : 'bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700'
          "
          @click="categoryFilter = item.key"
        >
          {{ item.label }}
          <span class="ml-1 text-[10px] opacity-70">{{ item.count }}</span>
        </button>
      </div>

      <!-- Right content area -->
      <div class="min-w-0 flex-1">
        <!-- Empty state for query -->
        <div
          v-if="query && !filteredApps.length"
          class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center dark:border-gray-700 dark:bg-gray-900/30"
        >
          <p class="text-sm text-gray-500 dark:text-gray-400">没有匹配「{{ query }}」的应用</p>
        </div>

        <!-- App cards grid -->
        <div
          v-else
          class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-3 2xl:grid-cols-4"
        >
          <button
            v-for="app in filteredApps"
            :key="app.id"
            type="button"
            class="group relative flex items-start gap-3 rounded-xl border border-gray-200 bg-white p-4 text-left shadow-xs transition-all hover:border-blue-200 hover:shadow-md dark:border-gray-700 dark:bg-gray-900/40 dark:hover:border-blue-700"
            :class="selectedApp?.id === app.id ? 'border-blue-300 ring-2 ring-blue-100 dark:border-blue-600 dark:ring-blue-900/40' : ''"
            @click="openDetail(app)"
          >
            <!-- icon -->
            <span
              class="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl"
              :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
              aria-hidden="true"
            >
              <AppCenterIconGlyph :icon="app.icon" />
            </span>

            <!-- text -->
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">{{ app.name }}</span>
                <span
                  v-if="shouldShowAppTileStatusBadge(app.status)"
                  class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium"
                  :class="APP_CENTER_STATUS_CLASS[app.status!]"
                >
                  {{ app.status }}
                </span>
              </div>
              <p class="mt-1 line-clamp-2 text-[12px] leading-relaxed text-gray-500 dark:text-gray-400">
                {{ app.description || app.fullDescription || '暂无简介' }}
              </p>
              <div class="mt-2 flex flex-wrap items-center gap-1.5">
                <span
                  v-if="app.category"
                  class="rounded-md bg-gray-100 px-1.5 py-0.5 text-[11px] text-gray-500 dark:bg-gray-800 dark:text-gray-400"
                >
                  {{ app.category }}
                </span>
                <span
                  v-for="cap in app.capabilities"
                  :key="cap"
                  class="rounded-md bg-blue-50 px-1.5 py-0.5 text-[11px] text-blue-600 dark:bg-blue-950/30 dark:text-blue-400"
                >
                  {{ cap }}
                </span>
              </div>
            </div>

            <!-- pin indicator -->
            <span
              class="absolute right-2 top-2 inline-flex h-6 w-6 items-center justify-center rounded-md transition-opacity"
              :class="
                pinnedSet.has(app.id)
                  ? 'text-amber-500 opacity-100'
                  : 'text-gray-300 opacity-0 group-hover:opacity-100'
              "
              :title="pinnedSet.has(app.id) ? '取消常用' : '钉到常用'"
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
      </div>
    </div>

    <!-- Detail drawer (reused component) -->
    <AppCenterDetailDrawer
      :open="drawerOpen"
      :app="selectedApp"
      :pinned="selectedApp ? pinnedSet.has(selectedApp.id) : false"
      @close="drawerOpen = false"
      @open="launchApp"
      @toggle-pin="togglePin"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import AppCenterIconGlyph from "@/components/apps/AppCenterIconGlyph.vue"
import AppCenterDetailDrawer from "@/components/apps/AppCenterDetailDrawer.vue"
import AppCenterFlowGuideBanner from "@/components/apps/AppCenterFlowGuideBanner.vue"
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
const categoryFilter = ref<string>("all")
const pinnedIds = ref<string[]>([])
const catalog = ref<AppCenterItem[]>([...APP_CENTER_CATALOG])
const loading = ref(true)
const loadError = ref("")
const drawerOpen = ref(false)
const selectedApp = ref<AppCenterItem | null>(null)

const APP_FLOW_GUIDE_KEY = "nanzi_app_center_flow_guide_dismissed"
const showAppFlowGuide = ref(localStorage.getItem(APP_FLOW_GUIDE_KEY) !== "true")

const handleCloseAppFlowGuide = () => {
  showAppFlowGuide.value = false
}

const handleDismissAppFlowGuide = () => {
  showAppFlowGuide.value = false
  localStorage.setItem(APP_FLOW_GUIDE_KEY, "true")
}

const restoreAppFlowGuide = () => {
  localStorage.removeItem(APP_FLOW_GUIDE_KEY)
  showAppFlowGuide.value = true
}

const handleAppBannerAction = (type: "register" | "admin" | "open-expense" | "refresh") => {
  if (type === "open-expense") {
    void router.push("/dashboard/apps/expense")
    return
  }
  if (type === "admin") {
    void router.push("/dashboard/app-center-admin")
  }
}

const pinnedSet = computed(() => new Set(pinnedIds.value))

// Nav items: 常用 + 全部 + each category
const navItems = computed(() => {
  const pinnedCount = catalog.value.filter((a) => pinnedSet.value.has(a.id)).length
  const counts = new Map<string, number>()
  for (const app of catalog.value) {
    const cat = app.category || "未分类"
    counts.set(cat, (counts.get(cat) || 0) + 1)
  }
  const items: { key: string; label: string; count: number }[] = []
  if (pinnedCount > 0) {
    items.push({ key: "__pinned__", label: "常用", count: pinnedCount })
  }
  items.push({ key: "all", label: "全部", count: catalog.value.length })
  for (const [cat, count] of [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0], "zh"))) {
    items.push({ key: cat, label: cat, count })
  }
  return items
})

const filteredApps = computed(() => {
  let apps = catalog.value
  if (categoryFilter.value === "__pinned__") {
    apps = apps.filter((a) => pinnedSet.value.has(a.id))
  } else if (categoryFilter.value !== "all") {
    apps = apps.filter((a) => (a.category || "未分类") === categoryFilter.value)
  }
  if (query.value) {
    apps = apps.filter((a) => matchesAppCenterQuery(a, query.value))
  }
  return apps
})

function openDetail(app: AppCenterItem) {
  selectedApp.value = app
  drawerOpen.value = true
}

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
  // If we're on pinned view and unpinned the last one, switch to 'all'
  if (categoryFilter.value === "__pinned__" && next.length === 0) {
    categoryFilter.value = "all"
  }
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
