<template>
  <div class="flex h-full min-h-0 flex-col gap-4">
    <!-- 顶栏：对齐任务调度台密度，少装饰 -->
    <header class="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
      <div class="flex min-w-0 items-center gap-3">
        <div class="min-w-0">
          <h1 class="text-xl font-bold text-gray-900 dark:text-gray-100 sm:text-2xl">应用中心</h1>
          <p class="text-xs text-gray-500 dark:text-gray-400">企业应用统一入口</p>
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
      <div class="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:flex-nowrap">
        <label class="relative block min-w-0 flex-1 sm:w-64 sm:flex-none">
          <span class="sr-only">搜索应用</span>
          <svg
            class="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400"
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
            placeholder="搜索应用"
            class="w-full rounded-lg border border-gray-200 bg-white py-1.5 pl-8 pr-3 text-sm text-gray-800 placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100 dark:focus:border-blue-600 dark:focus:ring-blue-900/40"
          />
        </label>
        <button
          type="button"
          class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-gray-200 text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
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
          class="hidden shrink-0 rounded-lg border border-gray-200 px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 sm:inline-flex dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
          @click="startPublish"
        >
          发布应用
        </button>
        <button
          v-if="canOpenAdmin"
          type="button"
          class="hidden shrink-0 rounded-lg border border-gray-200 px-2.5 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 sm:inline-flex dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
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
            class="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors"
            :class="
              categoryFilter === item.key
                ? 'bg-gray-100 font-semibold text-gray-900 dark:bg-gray-800 dark:text-gray-100'
                : 'text-gray-600 hover:bg-gray-50 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800/60 dark:hover:text-gray-100'
            "
            @click="categoryFilter = item.key"
          >
            <span class="min-w-0 flex-1 truncate text-left">{{ item.label }}</span>
            <span class="shrink-0 text-[11px] tabular-nums text-gray-400">
              {{ item.count }}
            </span>
          </button>
        </nav>
        <div class="mt-6 rounded-xl border border-gray-200 bg-white p-3 dark:border-gray-800 dark:bg-gray-900/40">
          <div class="text-sm font-semibold text-gray-900 dark:text-gray-100">开发者</div>
          <p class="mt-1 text-xs leading-5 text-gray-500 dark:text-gray-400">
            {{ isOnboarded ? '可提交应用上架审核。' : '入驻后可发布外链应用。' }}
          </p>
          <button
            type="button"
            class="mt-3 w-full rounded-lg bg-gray-900 py-1.5 text-xs font-medium text-white hover:bg-gray-800 dark:bg-gray-100 dark:text-gray-900"
            @click="startPublish"
          >
            {{ isOnboarded ? '发布应用' : '开发者入驻' }}
          </button>
          <button
            v-if="canOpenAdmin"
            type="button"
            class="mt-2 w-full rounded-lg border border-gray-200 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
            @click="router.push('/dashboard/app-center-admin')"
          >
            进入管理中心
          </button>
        </div>
      </aside>

      <main class="min-w-0 flex-1 space-y-5">
        <!-- 移动端分类 -->
        <div class="flex gap-1.5 overflow-x-auto border-b border-gray-200 pb-px lg:hidden dark:border-gray-800 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          <button
            v-for="item in navItems"
            :key="`m-${item.key}`"
            type="button"
            class="shrink-0 border-b-2 px-2.5 py-2 text-xs font-medium transition-colors"
            :class="
              categoryFilter === item.key
                ? 'border-blue-600 text-blue-700 dark:border-blue-400 dark:text-blue-300'
                : 'border-transparent text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'
            "
            @click="categoryFilter = item.key"
          >
            {{ item.label }}
          </button>
        </div>

        <!-- 今日推荐：单行扁条 -->
        <section
          v-if="showHero && heroApp"
          class="flex items-center gap-3 rounded-xl border border-gray-200 bg-white px-3 py-2.5 dark:border-gray-800 dark:bg-gray-900/40"
        >
          <span
            class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg"
            :class="APP_CENTER_TONE_CLASS[heroApp.tone].iconBg"
          >
            <AppCenterIconGlyph :icon="heroApp.icon" />
          </span>
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span class="text-[11px] font-medium text-gray-400">今日推荐</span>
              <h2 class="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">
                {{ heroApp.name }}
              </h2>
            </div>
            <p class="mt-0.5 truncate text-xs text-gray-500">
              {{ heroApp.description || '发现并打开已上架应用' }}
            </p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
            @click="launchApp(heroApp)"
          >
            打开应用
          </button>
        </section>

        <!-- 能力/关键词筛选：仅当侧栏分类不够用时展示，避免和分类重复一排大胶囊 -->
        <div
          v-if="themeTags.length > 2"
          class="flex gap-1.5 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          <button
            v-for="tag in themeTags"
            :key="tag"
            type="button"
            class="shrink-0 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors"
            :class="
              activeTheme === tag
                ? 'border-blue-600 bg-blue-50 text-blue-700 dark:border-blue-500 dark:bg-blue-950/40 dark:text-blue-300'
                : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300'
            "
            @click="activeTheme = tag"
          >
            {{ tag }}
          </button>
        </div>

        <!-- 精选网格 -->
        <section>
          <div class="mb-3 flex items-end justify-between">
            <h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">精选应用</h3>
            <button
              v-if="categoryFilter !== 'all' || query || activeTheme !== '全部'"
              type="button"
              class="text-xs text-blue-600 hover:underline"
              @click="resetFilters"
            >
              查看全部 ›
            </button>
          </div>

          <div
            v-if="!filteredApps.length"
            class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center dark:border-gray-700 dark:bg-gray-900/30"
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
            class="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4"
          >
            <article
              v-for="app in filteredApps"
              :key="app.id"
              class="group relative cursor-pointer rounded-xl border border-gray-200 bg-white p-3.5 transition hover:border-blue-300 dark:border-gray-800 dark:bg-gray-900/40 dark:hover:border-blue-700"
              @click="openDetail(app)"
            >
              <button
                type="button"
                class="absolute right-2.5 top-2.5 z-10 inline-flex h-7 w-7 items-center justify-center rounded-md text-gray-300 transition hover:bg-gray-50 hover:text-amber-400 dark:hover:bg-gray-800"
                :class="pinnedSet.has(app.id) ? 'text-amber-400' : ''"
                :title="pinnedSet.has(app.id) ? '取消收藏' : '加入收藏'"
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
                  <path d="M12 17.27L18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z" />
                </svg>
              </button>

              <div class="flex items-start gap-3">
                <span
                  class="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg"
                  :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
                >
                  <AppCenterIconGlyph :icon="app.icon" />
                </span>
                <div class="min-w-0 pr-6">
                  <h4 class="truncate text-sm font-semibold text-gray-900 transition group-hover:text-blue-600 dark:text-gray-100">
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
                    <span v-else-if="app.capabilities.length">{{ app.capabilities[0] }}</span>
                    <span v-if="app.category">· {{ app.category }}</span>
                  </div>
                </div>
              </div>
              <p class="mt-2.5 line-clamp-2 h-9 text-xs leading-relaxed text-gray-500">
                {{ app.description || app.fullDescription || '暂无简介' }}
              </p>
              <div class="mt-3 flex items-center justify-between border-t border-gray-100 pt-2.5 dark:border-gray-800">
                <button
                  type="button"
                  class="text-xs font-medium text-blue-600 hover:text-blue-800 dark:text-blue-400"
                  @click.stop="launchApp(app)"
                >
                  打开
                </button>
                <span
                  v-if="isExternalLaunch(app)"
                  class="max-w-[55%] truncate text-[11px] text-gray-400"
                  :title="entryHint(app)"
                >
                  {{ entryHint(app) }}
                </span>
              </div>
            </article>
          </div>
        </section>

        <!-- 三榜：目录够多时再显示，避免和小网格重复刷屏 -->
        <section
          v-if="showHero && catalog.length >= 6"
          class="grid grid-cols-1 gap-3 md:grid-cols-3"
        >
          <div
            v-for="board in rankBoards"
            :key="board.title"
            class="rounded-xl border border-gray-200 bg-white p-3.5 dark:border-gray-800 dark:bg-gray-900/40"
          >
            <h4 class="mb-2.5 text-xs font-semibold text-gray-500 dark:text-gray-400">{{ board.title }}</h4>
            <ol class="space-y-1.5">
              <li
                v-for="(app, idx) in board.items"
                :key="`${board.title}-${app.id}`"
                class="flex cursor-pointer items-center gap-2 rounded-md px-1 py-1 hover:bg-gray-50 dark:hover:bg-gray-800/60"
                @click="openDetail(app)"
              >
                <span
                  class="w-4 shrink-0 text-center text-xs font-semibold"
                  :class="idx < 3 ? 'text-blue-600' : 'text-gray-400'"
                >
                  {{ idx + 1 }}
                </span>
                <span class="min-w-0 flex-1 truncate text-sm text-gray-800 dark:text-gray-200">{{ app.name }}</span>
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
  const open = (a: AppCenterItem) => a.openable !== false && a.status !== "停用"
  // 优先真实联调 / 平台样板，避免硬推示意壳
  const preferred =
    catalog.value.find((a) => a.id === "platform-lab" && open(a)) ||
    catalog.value.find((a) => a.app_type === "external" && open(a)) ||
    catalog.value.find((a) => a.id === "expense" && open(a)) ||
    catalog.value.find((a) => open(a)) ||
    catalog.value[0]
  return preferred || null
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
