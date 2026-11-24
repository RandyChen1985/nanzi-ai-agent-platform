<template>
  <div class="flex h-full min-h-0 flex-col gap-4">
    <!-- 顶栏：品牌信号 + 搜索 + 管理 -->
    <header class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <div class="flex items-center gap-2.5">
            <span
              class="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600 to-sky-500 text-white shadow-sm"
              aria-hidden="true"
            >
              <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <rect x="3" y="3" width="7" height="7" rx="1.5" />
                <rect x="14" y="3" width="7" height="7" rx="1.5" />
                <rect x="3" y="14" width="7" height="7" rx="1.5" />
                <rect x="14" y="14" width="7" height="7" rx="1.5" />
              </svg>
            </span>
            <div>
              <h1 class="text-xl font-bold tracking-normal text-gray-900 dark:text-gray-100 sm:text-2xl">应用中心</h1>
              <p class="text-xs text-gray-500 dark:text-gray-400">企业应用统一入口</p>
            </div>
          </div>
          <button
            v-if="!showAppFlowGuide"
            type="button"
            class="hidden shrink-0 whitespace-nowrap text-xs font-medium text-gray-500 underline-offset-2 transition-colors hover:text-blue-600 hover:underline sm:inline"
            title="重新在页面顶部显示流程引导"
            @click="restoreAppFlowGuide"
          >
            显示指引
          </button>
        </div>
      </div>
      <div class="flex w-full items-center gap-2 sm:w-auto">
        <label class="relative block min-w-0 flex-1 sm:w-72 sm:flex-none">
          <span class="sr-only">搜索应用</span>
          <svg
            class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            v-model.trim="query"
            type="search"
            placeholder="搜索应用、发布方、分类…"
            class="w-full rounded-full border border-transparent bg-gray-100 py-2 pl-9 pr-3 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100 dark:focus:border-blue-600 dark:focus:ring-blue-900/40"
          />
        </label>
        <button
          type="button"
          class="shrink-0 rounded-full border border-gray-200 px-3 py-2 text-sm text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
          :disabled="loading"
          title="刷新目录"
          @click="loadCatalog"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
          </svg>
        </button>
        <button
          type="button"
          class="hidden shrink-0 items-center gap-1 rounded-full border border-gray-200 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 sm:inline-flex dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
          @click="startPublish"
        >
          发布应用
        </button>
        <button
          v-if="canOpenAdmin"
          type="button"
          class="hidden shrink-0 items-center gap-1 rounded-full border border-gray-200 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 sm:inline-flex dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
          @click="router.push('/dashboard/app-center-admin')"
        >
          管理中心
        </button>
      </div>
    </header>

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
      目录暂时不可用，已显示示例应用。{{ loadError }}
    </p>

    <div
      v-if="loading"
      class="flex flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-gray-200 py-16 text-sm text-gray-400 dark:border-gray-700"
    >
      <svg class="h-5 w-5 animate-spin text-blue-500" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="3" />
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v3a5 5 0 00-5 5H4z" />
      </svg>
      加载应用目录…
    </div>

    <div
      v-else-if="!catalog.length"
      class="rounded-2xl border border-dashed border-gray-300 bg-gray-50 px-4 py-12 text-center dark:border-gray-700 dark:bg-gray-900/30"
    >
      <p class="text-sm text-gray-500 dark:text-gray-400">暂无可用应用</p>
      <p class="mt-1 text-xs text-gray-400">管理员上架后会出现在这里</p>
    </div>

    <div v-else class="flex min-h-0 flex-1 gap-6">
      <!-- 左侧分类（对齐原型侧栏） -->
      <aside class="hidden w-44 shrink-0 lg:block">
        <nav class="sticky top-2 space-y-0.5">
          <button
            v-for="item in navItems"
            :key="item.key"
            type="button"
            class="flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-sm transition-colors"
            :class="
              categoryFilter === item.key
                ? 'bg-blue-50 font-semibold text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
                : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-100'
            "
            @click="categoryFilter = item.key"
          >
            <span class="min-w-0 flex-1 truncate text-left">{{ item.label }}</span>
            <span
              class="shrink-0 rounded-md px-1.5 py-0.5 text-[10px] font-semibold"
              :class="
                categoryFilter === item.key
                  ? 'bg-blue-100 text-blue-700 dark:bg-blue-900/50 dark:text-blue-300'
                  : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'
              "
            >
              {{ item.count }}
            </span>
          </button>
        </nav>
        <div
          class="mt-6 rounded-2xl border border-blue-100 bg-gradient-to-br from-blue-50 to-sky-50 p-4 dark:border-blue-900/40 dark:from-blue-950/30 dark:to-slate-900/40"
        >
          <div class="text-sm font-semibold text-gray-900 dark:text-gray-100">开发者入口</div>
          <p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
            {{ isOnboarded ? '已入驻，可提交应用上架审核。' : '入驻后即可发布外链应用。' }}
          </p>
          <button
            type="button"
            class="mt-3 w-full rounded-xl bg-blue-600 py-2 text-sm font-medium text-white hover:bg-blue-700"
            @click="startPublish"
          >
            {{ isOnboarded ? '发布应用' : '开发者入驻' }}
          </button>
          <button
            v-if="canOpenAdmin"
            type="button"
            class="mt-2 w-full rounded-xl border border-blue-200 bg-white/70 py-2 text-sm font-medium text-blue-700 hover:bg-white dark:border-blue-800 dark:bg-transparent dark:text-blue-300"
            @click="router.push('/dashboard/app-center-admin')"
          >
            进入管理中心
          </button>
        </div>
      </aside>

      <main class="min-w-0 flex-1 space-y-6">
        <!-- 移动端分类 chips -->
        <div class="flex gap-2 overflow-x-auto pb-1 lg:hidden [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          <button
            v-for="item in navItems"
            :key="`m-${item.key}`"
            type="button"
            class="shrink-0 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors"
            :class="
              categoryFilter === item.key
                ? 'border-transparent bg-blue-600 text-white'
                : 'border-gray-200 bg-white text-gray-600 hover:border-blue-300 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300'
            "
            @click="categoryFilter = item.key"
          >
            {{ item.label }}
          </button>
        </div>

        <!-- Hero 推荐（发现态且无搜索时） -->
        <section
          v-if="showHero"
          class="grid grid-cols-1 gap-4 md:grid-cols-3"
        >
          <div
            class="relative overflow-hidden rounded-3xl bg-gradient-to-br from-blue-600 via-sky-600 to-cyan-500 text-white md:col-span-2"
            :class="heroApp ? 'min-h-[11rem] sm:min-h-[13rem]' : 'min-h-[9rem]'"
          >
            <div class="absolute inset-0 flex flex-col justify-between p-6 sm:p-8">
              <div>
                <span class="inline-block rounded-full bg-white/20 px-2.5 py-1 text-xs backdrop-blur-sm">今日推荐</span>
                <h2 class="mt-3 text-2xl font-bold sm:text-3xl">{{ heroApp?.name || '企业场景应用' }}</h2>
                <p class="mt-1 max-w-md text-sm text-white/80">
                  {{ heroApp?.description || '发现并打开已上架的企业场景应用' }}
                </p>
              </div>
              <button
                v-if="heroApp"
                type="button"
                class="w-fit rounded-xl bg-white px-4 py-2 text-sm font-semibold text-blue-700 hover:bg-white/90"
                @click="launchApp(heroApp)"
              >
                打开应用
              </button>
            </div>
          </div>
          <div class="grid grid-rows-2 gap-4">
            <button
              v-for="side in sideHeroApps"
              :key="side.id"
              type="button"
              class="flex items-center gap-3 rounded-3xl border border-gray-100 bg-white p-4 text-left shadow-xs transition hover:shadow-md dark:border-gray-800 dark:bg-gray-900/50"
              @click="openDetail(side)"
            >
              <span
                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl"
                :class="APP_CENTER_TONE_CLASS[side.tone].iconBg"
              >
                <AppCenterIconGlyph :icon="side.icon" />
              </span>
              <span class="min-w-0">
                <span class="block truncate font-semibold text-gray-900 dark:text-gray-100">{{ side.name }}</span>
                <span class="mt-0.5 block truncate text-xs text-gray-500">{{ side.description }}</span>
              </span>
            </button>
            <div
              v-if="sideHeroApps.length < 2"
              class="rounded-3xl border border-dashed border-gray-200 bg-gray-50 p-4 text-xs text-gray-400 dark:border-gray-700 dark:bg-gray-900/30"
            >
              更多应用上架后会出现在这里
            </div>
          </div>
        </section>

        <!-- 主题 chips -->
        <div class="flex gap-2 overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          <button
            v-for="tag in themeTags"
            :key="tag"
            type="button"
            class="shrink-0 rounded-full border px-3.5 py-2 text-xs font-medium transition-colors sm:text-sm"
            :class="
              activeTheme === tag
                ? 'border-transparent bg-blue-600 text-white'
                : 'border-gray-200 bg-white text-gray-600 hover:border-blue-300 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300'
            "
            @click="activeTheme = tag"
          >
            {{ tag }}
          </button>
        </div>

        <!-- 精选网格 -->
        <section>
          <div class="mb-4 flex items-end justify-between">
            <h3 class="text-lg font-bold text-gray-900 dark:text-gray-100">精选应用</h3>
            <button
              v-if="categoryFilter !== 'all' || query || activeTheme !== '全部'"
              type="button"
              class="text-sm text-blue-600 hover:underline"
              @click="resetFilters"
            >
              查看全部 ›
            </button>
          </div>

          <div
            v-if="!filteredApps.length"
            class="rounded-2xl border border-dashed border-gray-300 bg-gray-50 px-4 py-12 text-center dark:border-gray-700 dark:bg-gray-900/30"
          >
            <p class="text-sm text-gray-500 dark:text-gray-400">
              <template v-if="query">没有匹配「{{ query }}」的应用</template>
              <template v-else-if="categoryFilter === '__pinned__'">还没有收藏，可在卡片右上角星标固定</template>
              <template v-else>此分类下暂无应用</template>
            </p>
            <div class="mt-3 flex flex-wrap items-center justify-center gap-3">
              <button
                v-if="query"
                type="button"
                class="text-xs font-semibold text-blue-600 hover:text-blue-800"
                @click="query = ''"
              >
                清空搜索
              </button>
              <button
                type="button"
                class="text-xs font-semibold text-blue-600 hover:text-blue-800"
                @click="resetFilters"
              >
                查看全部
              </button>
            </div>
          </div>

          <div
            v-else
            class="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4"
          >
            <article
              v-for="app in filteredApps"
              :key="app.id"
              class="group relative cursor-pointer rounded-2xl border border-gray-100 bg-white p-4 shadow-xs transition hover:shadow-md dark:border-gray-800 dark:bg-gray-900/40"
              @click="openDetail(app)"
            >
              <button
                type="button"
                class="absolute right-3 top-3 z-10 inline-flex h-8 w-8 items-center justify-center rounded-full text-gray-300 transition hover:text-amber-400"
                :class="pinnedSet.has(app.id) ? 'text-amber-400' : ''"
                :title="pinnedSet.has(app.id) ? '取消收藏' : '加入收藏'"
                @click.stop="togglePin(app.id)"
              >
                <svg
                  class="h-4 w-4"
                  viewBox="0 0 24 24"
                  :fill="pinnedSet.has(app.id) ? 'currentColor' : 'none'"
                  stroke="currentColor"
                  stroke-width="2"
                  aria-hidden="true"
                >
                  <path d="M12 17.27L18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z" />
                </svg>
              </button>

              <div class="flex items-start gap-3">
                <span
                  class="flex h-14 w-14 shrink-0 items-center justify-center rounded-xl"
                  :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
                >
                  <AppCenterIconGlyph :icon="app.icon" />
                </span>
                <div class="min-w-0 pr-6">
                  <h4 class="truncate font-semibold text-gray-900 transition group-hover:text-blue-600 dark:text-gray-100">
                    {{ app.name }}
                  </h4>
                  <p class="mt-0.5 truncate text-xs text-gray-500">{{ app.publisher }}</p>
                  <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-gray-400">
                    <span
                      v-if="shouldShowAppTileStatusBadge(app.status)"
                      class="rounded px-1.5 py-0.5 text-[10px] font-medium"
                      :class="APP_CENTER_STATUS_CLASS[app.status!]"
                    >
                      {{ app.status }}
                    </span>
                    <span v-else-if="app.capabilities.length" class="text-blue-600">{{ app.capabilities[0] }}</span>
                    <span v-if="app.category">· {{ app.category }}</span>
                  </div>
                </div>
              </div>
              <p class="mt-3 line-clamp-2 h-10 text-xs leading-5 text-gray-500">
                {{ app.description || app.fullDescription || '暂无简介' }}
              </p>
              <div class="mt-4 flex items-center gap-2">
                <button
                  type="button"
                  class="flex-1 rounded-xl bg-blue-50 py-2 text-sm font-medium text-blue-600 transition hover:bg-blue-100 dark:bg-blue-950/40 dark:text-blue-300 dark:hover:bg-blue-950/70"
                  @click.stop="launchApp(app)"
                >
                  打开
                </button>
                <span class="max-w-[40%] truncate text-xs text-gray-400" :title="entryHint(app)">
                  {{ entryHint(app) }}
                </span>
              </div>
            </article>
          </div>
        </section>

        <!-- 三榜（数据不足时用现有目录近似） -->
        <section
          v-if="showHero && catalog.length >= 2"
          class="grid grid-cols-1 gap-4 md:grid-cols-3"
        >
          <div
            v-for="board in rankBoards"
            :key="board.title"
            class="rounded-3xl border border-gray-100 bg-white p-5 shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
          >
            <h4 class="mb-4 font-bold text-gray-900 dark:text-gray-100">{{ board.title }}</h4>
            <ol class="space-y-3">
              <li
                v-for="(app, idx) in board.items"
                :key="`${board.title}-${app.id}`"
                class="flex cursor-pointer items-center gap-3"
                @click="openDetail(app)"
              >
                <span
                  class="w-5 text-center text-sm font-bold"
                  :class="idx < 3 ? 'text-amber-500' : 'text-gray-300'"
                >
                  {{ idx + 1 }}
                </span>
                <span
                  class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg"
                  :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
                >
                  <AppCenterIconGlyph :icon="app.icon" />
                </span>
                <span class="min-w-0 flex-1">
                  <span class="block truncate text-sm font-medium text-gray-900 dark:text-gray-100">{{ app.name }}</span>
                  <span class="block truncate text-xs text-gray-400">{{ app.publisher }}</span>
                </span>
              </li>
            </ol>
          </div>
        </section>
      </main>
    </div>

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
import { useAppCenterDeveloper } from "@/composables/useAppCenterDeveloper"
import { useToast } from "@/composables/useToast"
import { useUser } from "@/composables/useUser"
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
const { hasPermission } = useUser()
const { isOnboarded } = useAppCenterDeveloper()

const query = ref("")
const categoryFilter = ref<string>("all")
const activeTheme = ref("全部")
const pinnedIds = ref<string[]>([])
const catalog = ref<AppCenterItem[]>([...APP_CENTER_CATALOG])
const loading = ref(true)
const loadError = ref("")
const drawerOpen = ref(false)
const selectedApp = ref<AppCenterItem | null>(null)

const APP_FLOW_GUIDE_KEY = "nanzi_app_center_flow_guide_dismissed"
const showAppFlowGuide = ref(localStorage.getItem(APP_FLOW_GUIDE_KEY) !== "true")

const canOpenAdmin = computed(() => hasPermission("menu:app_center_admin"))

function startPublish() {
  if (!isOnboarded.value) {
    void router.push({ name: "AppCenterOnboard" })
    return
  }
  void router.push({ name: "AppCenterPublish" })
}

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
    return
  }
  if (type === "refresh") {
    void loadCatalog()
  }
}

const pinnedSet = computed(() => new Set(pinnedIds.value))

const navItems = computed(() => {
  const pinnedCount = catalog.value.filter((a) => pinnedSet.value.has(a.id)).length
  const counts = new Map<string, number>()
  for (const app of catalog.value) {
    const cat = app.category || "未分类"
    counts.set(cat, (counts.get(cat) || 0) + 1)
  }
  const items: { key: string; label: string; count: number }[] = [
    { key: "all", label: "发现", count: catalog.value.length },
  ]
  for (const [cat, count] of [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0], "zh"))) {
    items.push({ key: cat, label: cat, count })
  }
  items.push({ key: "__pinned__", label: "我的收藏", count: pinnedCount })
  return items
})

const themeTags = computed(() => {
  const tags = new Set<string>(["全部"])
  for (const app of catalog.value) {
    for (const cap of app.capabilities) tags.add(cap)
    for (const kw of app.keywords.slice(0, 2)) tags.add(kw)
  }
  return [...tags].slice(0, 8)
})

const filteredApps = computed(() => {
  let apps = catalog.value
  if (categoryFilter.value === "__pinned__") {
    apps = apps.filter((a) => pinnedSet.value.has(a.id))
  } else if (categoryFilter.value !== "all") {
    apps = apps.filter((a) => (a.category || "未分类") === categoryFilter.value)
  }
  if (activeTheme.value !== "全部") {
    const t = activeTheme.value
    apps = apps.filter(
      (a) =>
        a.capabilities.includes(t as never) ||
        a.keywords.some((k) => k === t) ||
        a.category === t,
    )
  }
  if (query.value) {
    apps = apps.filter((a) => matchesAppCenterQuery(a, query.value))
  }
  return apps
})

const showHero = computed(
  () => categoryFilter.value === "all" && !query.value && activeTheme.value === "全部",
)

const heroApp = computed(() => {
  const preferred =
    catalog.value.find((a) => a.id === "expense" && a.openable !== false) ||
    catalog.value.find((a) => a.openable !== false && a.status !== "停用") ||
    catalog.value[0]
  return preferred || null
})

const sideHeroApps = computed(() => {
  const heroId = heroApp.value?.id
  return catalog.value.filter((a) => a.id !== heroId).slice(0, 2)
})

const rankBoards = computed(() => {
  const pinned = catalog.value.filter((a) => pinnedSet.value.has(a.id))
  const agentFirst = [...catalog.value].sort((a, b) => {
    const as = a.capabilities.includes("Agent") ? 1 : 0
    const bs = b.capabilities.includes("Agent") ? 1 : 0
    return bs - as
  })
  const newest = [...catalog.value].reverse()
  return [
    { title: "常用收藏", items: (pinned.length ? pinned : catalog.value).slice(0, 5) },
    { title: "能力推荐", items: agentFirst.slice(0, 5) },
    { title: "目录精选", items: newest.slice(0, 5) },
  ]
})

function resetFilters() {
  categoryFilter.value = "all"
  activeTheme.value = "全部"
  query.value = ""
}

function entryHint(app: AppCenterItem): string {
  if (isExternalLaunch(app)) {
    try {
      return new URL(String(app.external_url)).hostname
    } catch {
      return "外链应用"
    }
  }
  return app.path.replace(/^\/dashboard/, "") || "站内应用"
}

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
