<!--
  工作空间左栏目录树（Task 12）。

  三组：我的 / 公共资源 / 团队空间。公共资源是平台公有目录（整组只读），团队空间则
  按人按目录授权——所以团队空间每一行都带 `my_permission` 徽标（可编辑 / 只读 / 未知）。

  刻意**不用** `readonly` 布尔位反推权限：同一份列表里每行的可写性可能不同，布尔位一旦
  漏传或写死，就会把「能写」显示成「只读」，用户会以为系统吞了他的保存。徽标只认后端
  下发的 `my_permission`；`is_owner` 也只用于「能否管理授权」，不参与徽标判定。
  `my_permission` 缺失时显示中性的「未知」——把「权限没查清」写成「只读」同样会误导。

  「公共资源」的子目录由页面传入的 `publicEntries`（后端 `prefer=public_root` 的根列表）
  驱动，组件内不拼任何子目录名：`skills` 在部分部署下不在公共根里，硬拼出来就是一个
  403 的死链接。`publicEntries` 为空时整组（含表头）不渲染，绝不拿用户根或 data 根顶上
  ——拼错根路径会把别人的目录列进导航。

  配色只用平台既有的中性灰 + 主色蓝（`primary`）：选中态与「上传目录」一致
  （`bg-primary/10 text-primary`），徽标可编辑走 `primary`、只读走中性灰。深色模式
  逐一给出 `dark:` 变体，不留「亮色改了、暗色还是旧色」的半截状态。

  管理入口在团队空间行上：右键（桌面）或行末 `⋯`（触屏）打开同一份菜单。菜单项按
  `is_owner` 收敛——普通成员只有「打开」，所有者才有「授权 / 编辑（改名）/ 删除」。
  菜单面板 Teleport 到 body 并用 `position: fixed` + 视口坐标：左栏/移动端 Sheet 都有
  `overflow-y-auto`，就地渲染会被裁成一条缝。组件只抛 `space-action` 事件，弹窗与请求
  全在页面层（移动端 Bottom Sheet 复用同一个组件，不另造一套导航）。
-->
<template>
  <nav class="flex flex-col gap-3 text-[12.5px]" aria-label="工作空间目录">
    <div v-if="mineLinks.length">
      <p class="px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400">我的</p>
      <button
        v-for="item in mineLinks"
        :key="item.key"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
        :class="item.path === currentPath ? 'bg-primary/10 font-semibold text-primary' : ''"
        :aria-current="item.path === currentPath ? 'page' : undefined"
        @click="emit('navigate', item.path)"
      >
        <span aria-hidden="true">{{ item.icon }}</span>
        <span class="truncate">{{ item.label }}</span>
      </button>
    </div>

    <div v-if="showPublicGroup">
      <p
        class="flex items-center gap-1 px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400"
      >
        公共资源
        <span
          class="rounded-full border border-sky-300 bg-sky-50 px-1 text-[9px] font-semibold text-sky-700 dark:border-sky-700 dark:bg-sky-950/40 dark:text-sky-300"
        >只读</span>
      </p>
      <button
        v-for="item in publicLinks"
        :key="item.key"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
        :class="item.path === currentPath ? 'bg-primary/10 font-semibold text-primary' : ''"
        :aria-current="item.path === currentPath ? 'page' : undefined"
        @click="emit('navigate', item.path)"
      >
        <span aria-hidden="true">{{ item.icon }}</span>
        <span class="truncate">{{ item.label }}</span>
      </button>
    </div>

    <div>
      <p
        class="flex items-center justify-between px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400"
      >
        <span>团队空间</span>
        <button
          type="button"
          class="text-[11px] font-semibold text-primary"
          title="新建团队空间"
          @click="emit('create-space')"
        >
          ＋ 新建
        </button>
      </p>
      <p v-if="!spaces.length" class="px-2 py-1.5 text-[11.5px] text-gray-400">
        还没有可访问的团队空间
      </p>
      <!-- 行容器带右键：整行（含徽标与 ⋯）都能唤出同一个菜单 -->
      <div
        v-for="space in spaces"
        :key="space.id"
        class="group flex items-center rounded-lg"
        :class="spaceRowClass(space)"
        @contextmenu.prevent="openSpaceMenu(space, $event)"
      >
        <button
          type="button"
          class="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2 py-1.5 text-left"
          :aria-current="space.id === activeSpaceId ? 'page' : undefined"
          @click="emit('open-space', space)"
        >
          <span aria-hidden="true">🗂</span>
          <span class="min-w-0 flex-1 truncate">{{ space.name }}</span>
          <span
            class="shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-semibold"
            :class="permissionClass(space)"
            :title="permissionHint(space)"
          >{{ permissionLabel(space) }}</span>
        </button>
        <!-- 触屏没有右键：md 以下常显，md 及以上 hover / 聚焦时才出现 -->
        <button
          type="button"
          class="mr-0.5 shrink-0 rounded-md p-1 text-gray-400 transition-opacity hover:bg-gray-200 hover:text-gray-700 focus-visible:opacity-100 md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100 dark:hover:bg-gray-700 dark:hover:text-gray-200"
          :title="`${space.name} 的操作菜单`"
          :aria-label="`${space.name} 的操作菜单`"
          aria-haspopup="menu"
          :aria-expanded="spaceMenu?.space.id === space.id ? 'true' : 'false'"
          @click.stop="toggleSpaceMenu(space, $event)"
        >
          <span aria-hidden="true">⋯</span>
        </button>
      </div>
    </div>

    <!-- 菜单挂到 body + fixed 坐标：父级 overflow-y-auto 裁不到它 -->
    <Teleport to="body">
      <div
        v-if="spaceMenu"
        ref="menuRef"
        :style="spaceMenuStyle"
        class="fixed z-[1200] w-40 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800"
        role="menu"
        :aria-label="`${spaceMenu.space.name} 的空间操作`"
        @click.stop
        @contextmenu.prevent
      >
        <p
          class="select-none truncate border-b border-gray-100 px-3 py-1.5 text-[10px] font-bold text-gray-400 dark:border-gray-700/80 dark:text-gray-500"
        >
          {{ spaceMenu.space.name }}
        </p>
        <button
          v-for="entry in spaceMenuEntries"
          :key="entry.key"
          type="button"
          role="menuitem"
          class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors"
          :class="entry.danger
            ? 'text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40'
            : 'text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60'"
          @click="runSpaceAction(entry.key)"
        >
          <span aria-hidden="true">{{ entry.icon }}</span>
          <span class="truncate">{{ entry.label }}</span>
        </button>
      </div>
    </Teleport>
  </nav>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import type { TeamSpace } from '@/api/fsTeam'

interface TreeLink {
  key: string
  label: string
  icon: string
  path: string
}

/** 页面从后端取到的公共根条目；组件只负责渲染，不拼路径。 */
export interface PublicEntry {
  name: string
  path: string
}

/** 团队空间行的管理动作；页面据此弹各自的框（改名 / 删除 / 授权）。 */
export type TeamSpaceAction = 'open' | 'grant' | 'rename' | 'delete'

interface SpaceMenuEntry {
  key: TeamSpaceAction
  label: string
  icon: string
  danger?: boolean
}

interface SpaceMenuState {
  space: TeamSpace
  top: number
  left: number
}

const props = defineProps<{
  /** 当前用户私有工作区根；为空时「我的」组整组不渲染。 */
  userRoot: string
  /**
   * 平台公共根下的条目（`name` + 绝对 `path`），由页面向后端要。
   *
   * 组件不自己拼公共根的子目录名（`branding` / `docs` / `skills` …）：实际有哪些目录
   * 由后端列表决定，条目为空时「公共资源」整组不渲染。
   */
  publicEntries?: PublicEntry[]
  /** 当前所在绝对路径，用于高亮当前行。 */
  currentPath: string
  /** 当前用户有权限的团队空间（后端已过滤，没授权的不会下发）。 */
  spaces: TeamSpace[]
  /** 当前打开的团队空间 id，用于高亮。 */
  activeSpaceId?: string
}>()

const emit = defineEmits<{
  (e: 'navigate', path: string): void
  (e: 'open-space', space: TeamSpace): void
  (e: 'create-space'): void
  (e: 'space-action', space: TeamSpace, action: TeamSpaceAction): void
}>()

const mineLinks = computed<TreeLink[]>(() => {
  const root = props.userRoot
  if (!root) return []
  return [
    { key: 'home', label: '我的目录', icon: '📁', path: root },
    { key: 'docs', label: '我的文档', icon: '📄', path: `${root}/docs` },
    { key: 'uploads', label: '上传目录', icon: '⬆', path: `${root}/uploads` },
    { key: 'trash', label: '回收站', icon: '🗑', path: `${root}/.trash` },
  ]
})

/**
 * 公共资源条目全部来自 `publicEntries`（后端 `prefer=public_root` 的根列表）。
 *
 * 组件里不再出现 `branding` / `docs` / `skills` 这类子目录名：公共根下实际有哪些目录
 * 由后端决定，前端硬拼会把不存在的目录列成 403 死链。
 */
const publicLinks = computed<TreeLink[]>(() =>
  (props.publicEntries ?? []).map((entry) => ({
    key: `public-${entry.path}`,
    label: entry.name,
    icon: '📚',
    path: entry.path,
  })),
)

/** 没有公共条目时连表头一起不渲染：留一个空的「公共资源」标题会让人以为加载失败。 */
const showPublicGroup = computed(() => publicLinks.value.length > 0)

/**
 * 徽标三态：`write` / `read` / 缺失（未知）。
 *
 * 「权限没查清」不能渲染成「只读」：那会让用户以为自己的可编辑权限被收走了。
 */
function permissionState(space: TeamSpace): 'write' | 'read' | 'unknown' {
  if (space.my_permission === 'write') return 'write'
  if (space.my_permission === 'read') return 'read'
  return 'unknown'
}

/** 徽标文案只认 `my_permission`：没有 write 不猜只读，缺失就如实说未知。 */
function permissionLabel(space: TeamSpace): string {
  const state = permissionState(space)
  if (state === 'write') return '可编辑'
  if (state === 'read') return '只读'
  return '未知'
}

/** 未知态悬停说明：讲清是「后端没给权限」而不是「你没有权限」。 */
function permissionHint(space: TeamSpace): string {
  const state = permissionState(space)
  if (state === 'unknown') return '权限未知：后端未下发 my_permission，无法判断能否编辑'
  return `我在该空间的权限：${permissionLabel(space)}`
}

function permissionClass(space: TeamSpace): string {
  const state = permissionState(space)
  if (state === 'write') {
    return 'border-primary/40 bg-primary/5 text-primary dark:border-primary/50 dark:bg-primary/10 dark:text-primary-bright'
  }
  if (state === 'read') {
    return 'border-gray-300 bg-white text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400'
  }
  return 'border-dashed border-gray-300 bg-transparent text-gray-400 dark:border-gray-600 dark:text-gray-500'
}

/** 选中态与「我的 / 上传目录」同一套：`bg-primary/10 text-primary`，不要紫、不要渐变。 */
function spaceRowClass(space: TeamSpace): string {
  return space.id === props.activeSpaceId
    ? 'bg-primary/10 font-semibold text-primary dark:bg-primary/15 dark:text-primary-bright'
    : 'text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800'
}

/* ---------------- 团队空间行菜单 ---------------- */

const MENU_WIDTH = 160
const MENU_ITEM_HEIGHT = 30
const MENU_CHROME_HEIGHT = 40
const VIEWPORT_MARGIN = 8

const spaceMenu = ref<SpaceMenuState | null>(null)
const menuRef = ref<HTMLElement | null>(null)

/**
 * 菜单项按 `is_owner` 收敛：徽标回答「内容能不能写」，菜单回答「空间能不能管」。
 * 平台管理员在别人的空间里也只看到「打开」——后端 `_assert_space_admin` 有管理员兜底，
 * 但前端多给入口会让人把「管得动」误当成「有内容权限」。
 */
function spaceMenuActionsFor(space: TeamSpace): SpaceMenuEntry[] {
  const entries: SpaceMenuEntry[] = [{ key: 'open', label: '打开', icon: '↗' }]
  if (space.is_owner === true) {
    entries.push({ key: 'grant', label: '授权', icon: '🔑' })
    entries.push({ key: 'rename', label: '编辑（改名）', icon: '✏️' })
    entries.push({ key: 'delete', label: '删除', icon: '🗑', danger: true })
  }
  return entries
}

const spaceMenuEntries = computed<SpaceMenuEntry[]>(() =>
  spaceMenu.value ? spaceMenuActionsFor(spaceMenu.value.space) : [],
)

const spaceMenuStyle = computed(() => ({
  top: `${spaceMenu.value?.top ?? 0}px`,
  left: `${spaceMenu.value?.left ?? 0}px`,
}))

/** 视口夹取：菜单贴边时往里收，避免右 / 下边缘被切掉。 */
function clampToViewport(left: number, top: number, menuHeight: number) {
  if (typeof window === 'undefined') return { top, left }
  return {
    top: Math.round(
      Math.max(VIEWPORT_MARGIN, Math.min(top, window.innerHeight - menuHeight - VIEWPORT_MARGIN)),
    ),
    left: Math.round(
      Math.max(VIEWPORT_MARGIN, Math.min(left, window.innerWidth - MENU_WIDTH - VIEWPORT_MARGIN)),
    ),
  }
}

function menuHeightFor(space: TeamSpace): number {
  return spaceMenuActionsFor(space).length * MENU_ITEM_HEIGHT + MENU_CHROME_HEIGHT
}

/** 顺带通知页面的顶栏菜单与行操作菜单收起，避免同时挂两个浮层。 */
function notifyOtherMenus() {
  if (typeof window === 'undefined') return
  window.dispatchEvent(new CustomEvent('workspace-row-actions-open'))
}

function openSpaceMenu(space: TeamSpace, event: MouseEvent) {
  event.preventDefault()
  event.stopPropagation()
  notifyOtherMenus()
  const position = clampToViewport(
    event.clientX,
    event.clientY,
    menuHeightFor(space),
  )
  spaceMenu.value = { space, ...position }
}

/**
 * 行末 `⋯`：贴在按钮右下角；下方放不下就翻到上方。
 *
 * 按钮本身没有坐标语义，只能读 `getBoundingClientRect()`；算完仍交给
 * `clampToViewport` 兜一遍左右边界。
 */
function toggleSpaceMenu(space: TeamSpace, event: MouseEvent) {
  event.preventDefault()
  event.stopPropagation()
  if (spaceMenu.value?.space.id === space.id) {
    closeSpaceMenu()
    return
  }
  const rect = (event.currentTarget as HTMLElement | null)?.getBoundingClientRect()
  if (!rect) return
  notifyOtherMenus()
  const menuHeight = menuHeightFor(space)
  const opensUpward =
    typeof window !== 'undefined' && rect.bottom + 4 + menuHeight > window.innerHeight - VIEWPORT_MARGIN
  const top = opensUpward ? rect.top - menuHeight - 4 : rect.bottom + 4
  const position = clampToViewport(rect.right - MENU_WIDTH, top, menuHeight)
  spaceMenu.value = { space, ...position }
}

const closeSpaceMenu = () => {
  spaceMenu.value = null
}

function runSpaceAction(action: TeamSpaceAction) {
  const menu = spaceMenu.value
  if (!menu) return
  closeSpaceMenu()
  emit('space-action', menu.space, action)
}

/** 点击外部关闭：菜单 Teleport 在 body 上，只能按 `menuRef` 判断是否点在面板内。 */
const onDocumentClick = (event: MouseEvent) => {
  if (!spaceMenu.value) return
  const target = event.target as Node | null
  if (target && menuRef.value?.contains(target)) return
  closeSpaceMenu()
}

const onDocumentKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape') closeSpaceMenu()
}

/** 左栏滚动后 fixed 坐标就和行脱钩了，直接收起（捕获阶段才能收到 aside 的滚动）。 */
const onViewportScroll = (event: Event) => {
  if (!spaceMenu.value) return
  const target = event.target as Node | null
  if (target && menuRef.value?.contains(target)) return
  closeSpaceMenu()
}

onMounted(() => {
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('keydown', onDocumentKeydown)
  window.addEventListener('scroll', onViewportScroll, true)
  window.addEventListener('resize', closeSpaceMenu)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('keydown', onDocumentKeydown)
  window.removeEventListener('scroll', onViewportScroll, true)
  window.removeEventListener('resize', closeSpaceMenu)
})
</script>
