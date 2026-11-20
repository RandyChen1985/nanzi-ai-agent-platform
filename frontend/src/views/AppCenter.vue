<template>
  <div class="relative space-y-3 sm:space-y-4">
    <header>
      <div class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div class="min-w-0">
          <h1 class="text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">应用中心</h1>
          <p class="mt-0.5 truncate text-sm text-gray-500 dark:text-gray-400">
            场景应用 · 基于平台能力的可替换入口
          </p>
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
            placeholder="搜索名称、说明、分类或关键词"
            class="w-full rounded-lg border border-gray-200 bg-white py-2 pl-9 pr-3 text-sm text-gray-800 shadow-xs placeholder:text-gray-400 focus:border-blue-300 focus:outline-none focus:ring-2 focus:ring-blue-100 dark:border-gray-700 dark:bg-gray-900/60 dark:text-gray-100 dark:focus:border-blue-600 dark:focus:ring-blue-900/40"
          />
        </label>
      </div>
    </header>

    <div class="flex flex-wrap gap-1.5" role="tablist" aria-label="应用分类">
      <button
        v-for="chip in APP_CENTER_CATEGORY_CHIPS"
        :key="chip"
        type="button"
        role="tab"
        :aria-selected="activeChip === chip"
        class="rounded-lg px-2.5 py-1 text-xs font-medium transition-colors"
        :class="
          activeChip === chip
            ? 'bg-gray-900 text-white dark:bg-gray-100 dark:text-gray-900'
            : 'bg-white text-gray-600 ring-1 ring-inset ring-gray-200 hover:bg-gray-50 dark:bg-gray-900/40 dark:text-gray-300 dark:ring-gray-700 dark:hover:bg-gray-800'
        "
        @click="activeChip = chip"
      >
        {{ chip }}
      </button>
    </div>

    <p class="rounded-xl border border-gray-200/80 bg-white px-3.5 py-2.5 text-xs leading-5 text-gray-500 shadow-xs dark:border-gray-800 dark:bg-gray-900/40 dark:text-gray-400">
      原型目录：打开应用不会调用真实 Agent / 事件通道；后续由 Mozi / 平台 Agent API 闭环。
    </p>

    <div
      v-if="filteredApps.length"
      class="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4"
    >
      <button
        v-for="app in filteredApps"
        :key="app.id"
        type="button"
        class="group overflow-hidden rounded-2xl border border-gray-100/90 bg-white p-3.5 text-left shadow-xs transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md dark:border-gray-700/70 dark:bg-gray-800/80"
        :class="APP_CENTER_TONE_CLASS[app.tone].hoverBorder"
        @click="openDetail(app)"
      >
        <div class="flex items-start gap-3">
          <span
            class="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl transition-transform group-hover:scale-110"
            :class="APP_CENTER_TONE_CLASS[app.tone].iconBg"
            aria-hidden="true"
          >
            <AppCenterIconGlyph :icon="app.icon" />
          </span>

          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2">
              <h2 class="truncate text-[15px] font-semibold text-gray-900 dark:text-gray-100">
                {{ app.name }}
              </h2>
              <span
                class="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium"
                :class="APP_CENTER_STATUS_CLASS[app.status]"
              >
                {{ app.status }}
              </span>
              <span
                v-if="pinnedSet.has(app.id)"
                class="shrink-0 text-[11px] font-medium text-amber-600 dark:text-amber-400"
                title="已钉到常用"
              >
                常用
              </span>
            </div>
            <p class="mt-1 line-clamp-1 text-[13px] leading-5 text-gray-500 dark:text-gray-400">
              {{ app.description }}
            </p>
            <div v-if="app.capabilities.length" class="mt-1.5 flex flex-wrap gap-1">
              <span
                v-for="cap in app.capabilities"
                :key="cap"
                class="rounded bg-gray-50 px-1.5 py-0.5 text-[10.5px] font-medium text-gray-500 dark:bg-gray-900/60 dark:text-gray-400"
              >
                {{ cap }}
              </span>
            </div>
          </div>
        </div>
      </button>
    </div>

    <div
      v-else
      class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-10 text-center text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-900/30 dark:text-gray-400"
    >
      <template v-if="activeChip === '常用' && !query">
        还没有常用应用，打开详情后可「钉到常用」
      </template>
      <template v-else-if="query">
        没有匹配「{{ query }}」的应用
      </template>
      <template v-else>
        该分类下暂无应用
      </template>
    </div>

    <AppCenterDetailDrawer
      :open="detailOpen"
      :app="selectedApp"
      :pinned="selectedApp ? pinnedSet.has(selectedApp.id) : false"
      @close="closeDetail"
      @open="launchApp"
      @toggle-pin="togglePin"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue"
import { useRouter } from "vue-router"
import AppCenterDetailDrawer from "@/components/apps/AppCenterDetailDrawer.vue"
import AppCenterIconGlyph from "@/components/apps/AppCenterIconGlyph.vue"
import {
  APP_CENTER_CATALOG,
  APP_CENTER_CATEGORY_CHIPS,
  APP_CENTER_STATUS_CLASS,
  APP_CENTER_TONE_CLASS,
  loadPinnedAppIds,
  matchesAppCenterQuery,
  savePinnedAppIds,
  type AppCenterItem,
} from "@/constants/appCenterCatalog"

const router = useRouter()
const query = ref("")
const activeChip = ref<string>("全部")
const pinnedIds = ref<string[]>([])
const detailOpen = ref(false)
const selectedApp = ref<AppCenterItem | null>(null)

const pinnedSet = computed(() => new Set(pinnedIds.value))

const filteredApps = computed(() => {
  let list = APP_CENTER_CATALOG.filter((app) => matchesAppCenterQuery(app, query.value))
  if (activeChip.value === "常用") {
    list = list.filter((app) => pinnedSet.value.has(app.id))
  } else if (activeChip.value !== "全部") {
    list = list.filter((app) => app.category === activeChip.value)
  }
  // 常用优先：同分类内把已钉的排前面
  return [...list].sort((a, b) => {
    const ap = pinnedSet.value.has(a.id) ? 0 : 1
    const bp = pinnedSet.value.has(b.id) ? 0 : 1
    return ap - bp
  })
})

const openDetail = (app: AppCenterItem) => {
  selectedApp.value = app
  detailOpen.value = true
}

const closeDetail = () => {
  detailOpen.value = false
}

const launchApp = (app: AppCenterItem) => {
  detailOpen.value = false
  void router.push(app.path)
}

const togglePin = (id: string) => {
  const next = pinnedIds.value.includes(id)
    ? pinnedIds.value.filter((x) => x !== id)
    : [...pinnedIds.value, id]
  pinnedIds.value = next
  savePinnedAppIds(next)
}

const onKeydown = (event: KeyboardEvent) => {
  if (event.key === "Escape" && detailOpen.value) {
    closeDetail()
  }
}

onMounted(() => {
  pinnedIds.value = loadPinnedAppIds()
  window.addEventListener("keydown", onKeydown)
})

onUnmounted(() => {
  window.removeEventListener("keydown", onKeydown)
})
</script>
