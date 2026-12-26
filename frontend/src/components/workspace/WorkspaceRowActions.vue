<!--
  工作空间的行内操作菜单（列表与卡片视图共用）。

  条目与聊天抽屉的右键菜单保持一致（复用 `buildWorkspaceActionEntries` 的语义），
  唯一的差异是**去掉「挂载到会话」**：独立页没有目标会话，这个动作只属于聊天。

  菜单面板通过 Teleport 挂载到 body 并按视口边界自动上下翻转，避免：
  1. 列表/卡片最末行被父容器 `overflow-auto` 裁切；
  2. 卡片视图里鼠标移出卡片范围后因 `group-hover` 失效导致菜单隐身。
-->
<template>
  <div class="relative">
    <button
      ref="triggerRef"
      type="button"
      class="flex h-7 w-7 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-700 dark:hover:text-gray-200"
      :class="open ? 'bg-gray-100 text-gray-700 dark:bg-gray-700 dark:text-gray-200' : ''"
      title="更多操作"
      aria-haspopup="menu"
      :aria-expanded="open"
      @click.stop="toggleMenu"
    >
      <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
        <circle cx="5.5" cy="12" r=".9" fill="currentColor" />
        <circle cx="12" cy="12" r=".9" fill="currentColor" />
        <circle cx="18.5" cy="12" r=".9" fill="currentColor" />
      </svg>
    </button>

    <Teleport to="body">
      <!-- 桌面端（md 及以上）：跟随触发按钮的浮层菜单 -->
      <div
        v-if="open"
        ref="menuRef"
        :style="menuStyle"
        class="hidden md:block fixed z-[1200] overflow-hidden"
        :class="[ACTION_MENU_WIDTH_CLASS, ACTION_MENU_PANEL_CLASS]"
        role="menu"
        @click.stop
      >
        <template v-for="entry in entries" :key="entry.key">
          <!-- 表头项（如「公共目录（管理员）」）只是说明，不是动作 -->
          <div
            v-if="entry.key === 'header'"
            :class="ACTION_MENU_HEADER_CLASS"
          >
            <WorkspaceActionIcon :name="entry.icon" class="inline-block align-[-2px]" />
            <span class="ml-1">{{ entry.label }}</span>
          </div>
          <template v-else>
            <div
              v-if="entry.separatorBefore"
              :class="ACTION_MENU_SEPARATOR_CLASS"
              role="separator"
            />
            <button
              type="button"
              role="menuitem"
              :class="[
                ACTION_MENU_ITEM_CLASS,
                entry.danger ? ACTION_MENU_ITEM_TONE_CLASS.danger : ACTION_MENU_ITEM_TONE_CLASS.normal,
              ]"
              :disabled="entry.disabled"
              :title="entry.disabledHint || entry.label"
              @click="run(entry.key)"
            >
              <WorkspaceActionIcon :name="entry.icon" />
              <span class="truncate">{{ entry.label }}</span>
            </button>
          </template>
        </template>
      </div>

      <!-- 移动端（<768px）：全宽 Bottom Sheet 动作面板（大触控热区、零裁切、适配安全区） -->
      <div
        v-if="open"
        ref="mobileSheetRef"
        class="fixed inset-0 z-[1200] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
        role="dialog"
        aria-modal="true"
        @click.self="closeMenu"
      >
        <div
          class="w-full max-h-[80dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900"
          @click.stop
        >
          <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="flex items-center justify-between gap-2 pb-2.5 border-b border-gray-100 dark:border-gray-800">
            <span class="min-w-0 truncate text-sm font-bold text-gray-900 dark:text-gray-100">{{ sheetTitle }}</span>
            <button
              type="button"
              class="shrink-0 rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300"
              @click="closeMenu"
            >关闭</button>
          </div>
          <div class="divide-y divide-gray-100 dark:divide-gray-800">
            <template v-for="entry in entries" :key="`mobile-${entry.key}`">
              <div
                v-if="entry.key === 'header'"
                class="select-none py-2 text-[11px] font-bold text-primary/80 dark:text-primary/70"
              >
                <WorkspaceActionIcon :name="entry.icon" class="inline-block align-[-2px]" />
                <span class="ml-1">{{ entry.label }}</span>
              </div>
              <button
                v-else
                type="button"
                role="menuitem"
                class="flex w-full items-center gap-2.5 py-3 text-left text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40"
                :class="entry.danger
                  ? 'text-red-600 dark:text-red-400'
                  : 'text-gray-800 dark:text-gray-100'"
                :disabled="entry.disabled"
                @click="run(entry.key)"
              >
                <WorkspaceActionIcon :name="entry.icon" class="h-5 w-5" />
                <span class="min-w-0 flex-1 truncate">{{ entry.label }}</span>
              </button>
            </template>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue"
import {
  buildWorkspaceActionEntries,
  buildWorkspaceItemMenuContext,
  isPublicWorkspaceItem,
} from "@/utils/workspaceActionEntries"
import type { WorkspaceActionEntry, WorkspaceActionKey } from "@/utils/workspaceActionEntries"
import { canPreviewWorkspaceFile } from "@/utils/workspaceFilePreview"
import { displayFileName, parseTrashedFileName } from "@/utils/workspaceFileName"
import WorkspaceActionIcon from "@/components/workspace/WorkspaceActionIcon.vue"
import {
  ACTION_MENU_HEADER_CLASS,
  ACTION_MENU_ITEM_CLASS,
  ACTION_MENU_ITEM_TONE_CLASS,
  ACTION_MENU_PANEL_CLASS,
  ACTION_MENU_SEPARATOR_CLASS,
  ACTION_MENU_WIDTH_CLASS,
} from "@/utils/workspaceActionMenuStyles"

export type ManageRowActionKey =
  | WorkspaceActionKey
  | "move"
  | "copy-to-workspace"
  | "download-zip"
  | "ask-ai"
  | "grant-directory"

export interface ManageRowActionEntry extends Omit<WorkspaceActionEntry, "key"> {
  key: ManageRowActionKey
}

interface RowItem {
  name: string
  path: string
  is_dir: boolean
  /**
   * 大小与修改时间。
   *
   * 行操作本身用不到它们，但页面把 `FsItem` 直接传进来，而下载 / 重命名 / 删除等
   * 处理函数的签名都收 `FsItem`。缺这两个字段，RowItem 就不是 FsItem 的子类型，
   * 参数逆变检查会让两处调用的 18 个事件绑定全部报「类型不兼容」。
   */
  size: number
  mtime: number
  is_public?: boolean
  is_user_workspace?: boolean
  readonly?: boolean
  /** 团队空间条目所属空间 id。 */
  team_space_id?: string | null
  /** 团队条目的内容级权限：read / write / null（仅可进入） */
  my_permission?: string | null
}

const props = withDefaults(
  defineProps<{
    item: RowItem
    inTrash?: boolean
    /** 是否为回收站根目录（`.trash` 本身）。 */
    isTrashRoot?: boolean
    /** 当前是否管理员视图：公共目录条目据它决定是否露出重命名/永久删除。 */
    isAdminScope?: boolean
    /** 系统保护目录（docs / skills / branding / uploads 等根级目录），不可删除/重命名。 */
    isSystemProtected?: boolean
    /** 该条目是否允许重命名/删除（结合权限、归属与保护规则）。 */
    canManage?: boolean
    /** 本人私有工作区根：`is_public` 缺失时兜底判定公共性。 */
    userWorkspaceRoot?: string
    /**
     * 额外给出「复制到我的目录」入口，只对文件生效。
     *
     * 公共目录靠 `is_public` + 「复制并分享」自带这个按钮；团队空间里的只读文件是普通
     * 路径（`is_public` 为 false），重命名/删除又全被权限收走，没有这个出口用户就只剩
     * 「下载再上传」。默认 false，其它调用方（聊天抽屉）的菜单一条都不变。
     */
    allowCopyToWorkspace?: boolean
    /**
     * 额外给出「授权此目录」入口，只对目录生效。
     *
     * 团队空间的授权是按目录配的，管理员授权最自然的落点就是这个目录自己的 `⋯` 菜单
     * ——而不是工具栏上一颗要「先导航到这里才能点」的按钮。页面只在「当前用户是该空间
     * 所有者」时传 true，普通成员与平台管理员都看不到。
     */
    allowGrantDirectory?: boolean
    /**
     * 当前用户是否至少有一个**可写**团队空间。
     *
     * 组件内部**自己**构建菜单上下文（不复用页面那份），所以每个影响菜单项的上下文
     * 字段都必须在这里单独声明并透传——漏一个就会出现「右键菜单有、⋯ 菜单没有」
     * 这种同一行两套结果的问题（本项就踩过：页面传了、组件没传）。
     */
    hasWritableTeamSpace?: boolean
    /** 团队条目的空间已停用 / 是空间根 / 身份不确定：分享项要置灰（其他菜单不变）。 */
    teamShareDisabled?: boolean
  }>(),
  {
    inTrash: false,
    isTrashRoot: false,
    isAdminScope: false,
    isSystemProtected: false,
    canManage: true,
    userWorkspaceRoot: "",
    allowCopyToWorkspace: false,
    allowGrantDirectory: false,
    hasWritableTeamSpace: false,
    teamShareDisabled: false,
  },
)

const emit = defineEmits<{
  (e: "open-dir", item: RowItem): void
  (e: "preview", item: RowItem): void
  (e: "download", item: RowItem): void
  (e: "download-zip", item: RowItem): void
  (e: "share", item: RowItem): void
  (e: "copy-and-share", item: RowItem): void
  (e: "copy-to-workspace", item: RowItem): void
  (e: "grant-directory", item: RowItem): void
  (e: "file-versions", item: RowItem): void
  (e: "copy-to-team-space", item: RowItem): void
  (e: "ask-ai", item: RowItem): void
  (e: "move", item: RowItem): void
  (e: "rename", item: RowItem): void
  (e: "copy-path", item: RowItem): void
  (e: "extract", item: RowItem): void
  (e: "delete", item: RowItem): void
  (e: "restore", item: RowItem): void
  (e: "purge", item: RowItem): void
  (e: "empty-trash"): void
  (e: "open-change", open: boolean): void
}>()

const MENU_OPEN_EVENT = "workspace-row-actions-open"
const MENU_WIDTH = 176
const VIEWPORT_MARGIN = 8

const instanceId = Symbol("workspace-row-actions")
const open = ref(false)
const triggerRef = ref<HTMLElement | null>(null)
const menuRef = ref<HTMLElement | null>(null)
const mobileSheetRef = ref<HTMLElement | null>(null)
const menuPos = ref<{ top: number; left: number }>({ top: 0, left: 0 })

const sheetTitle = computed(() => {
  if (props.isTrashRoot) return "回收站"
  if (props.inTrash) return parseTrashedFileName(props.item.name).displayName
  return displayFileName(props.item.name)
})

const menuStyle = computed(() => ({
  top: `${menuPos.value.top}px`,
  left: `${menuPos.value.left}px`,
}))

/**
 * 菜单分组：先按组号稳定排序，再在组号变化处插分隔线。
 *
 * 用户反馈两轮：①「这些菜单能不能分组加一下分割线之类」——十来个动作平铺一排，
 * 「下载」和「删除」紧挨着，误点代价不对等；② 分组后「删除」跑到了「复制到我的目录」
 * 上面——因为「复制到我的目录」是**末尾兜底追加**的（团队/只读条目才补），
 * 插线不重排就会留在最后。
 *
 * 所以这里必须**先稳定排序再插线**：只插线不重排，等于把「危险操作」夹在两组之间。
 * 排序是稳定的（同组内保持构建逻辑的原顺序），并且用原始下标兜底比较，
 * 不依赖引擎对 `sort` 稳定性的承诺。
 */
const MENU_GROUP: Record<string, number> = {
  // 0 查看（不改数据）
  'open-dir': 0,
  preview: 0,
  download: 0,
  'download-zip': 0,
  'file-versions': 0,
  // 1 取出与引用（把内容搬走或建立外部引用）
  'copy-to-workspace': 1,
  'copy-and-share': 1,
  'copy-to-team-space': 1,
  'copy-path': 1,
  'ask-ai': 1,
  share: 1,
  extract: 1,
  mount: 1,
  // 2 管理（改名字/位置/权限）
  rename: 2,
  move: 2,
  'grant-directory': 2,
  restore: 2,
  'create-file': 2,
  'create-dir': 2,
  upload: 2,
  // 3 危险（不可撤销）
  delete: 3,
  purge: 3,
  'empty-trash': 3,
  // 表头项（如「公共目录（管理员）」）只是说明文字，永远排最前
  header: -1,
}

const groupOf = (key: string): number => MENU_GROUP[key] ?? 2

const withGroupSeparators = (
  list: ManageRowActionEntry[],
): ManageRowActionEntry[] => {
  // 1) 稳定排序：组号升序，同组保持原顺序（危险组因此永远落到最后一段）
  const ordered = list
    .map((entry, index) => ({ entry, index }))
    .sort(
      (a, b) =>
        groupOf(a.entry.key) - groupOf(b.entry.key) || a.index - b.index,
    )
    .map(({ entry }) => entry)

  // 2) 组号变化处插分隔线；缺项不会留下空线，表头后不重复画线
  return ordered.map((entry, index) => {
    // 显式判空：tsconfig 开了 noUncheckedIndexedAccess，`ordered[index - 1]` 可能为 undefined
    const prev = index > 0 ? ordered[index - 1] : undefined
    if (!prev) return { ...entry, separatorBefore: false }
    // 表头项自带下边框，紧跟其后的第一项再加线就成双线
    if (prev.key === 'header') return entry
    const needs = groupOf(entry.key) > groupOf(prev.key)
    return needs && !entry.separatorBefore
      ? { ...entry, separatorBefore: true }
      : entry
  })
}

const entries = computed<ManageRowActionEntry[]>(() => {
  const target = {
    name: props.item.name,
    path: props.item.path,
    isDir: props.item.is_dir,
    isPreviewable: !props.item.is_dir && canPreviewWorkspaceFile(props.item.name),
  }

  const raw = buildWorkspaceActionEntries(
    buildWorkspaceItemMenuContext({
      item: props.item,
      target,
      userWorkspaceRoot: props.userWorkspaceRoot,
      isAdminScope: props.isAdminScope,
      inTrash: props.inTrash,
      isTrashRoot: props.isTrashRoot,
      isSystemProtected: props.isSystemProtected,
      canManage: props.canManage && !props.isSystemProtected,
      teamSpaceId: props.item.team_space_id ?? null,
      isTeamEntry: Boolean(props.item.team_space_id) || props.item.my_permission != null,
      myPermission: props.item.my_permission ?? null,
      shareDisabled: props.teamShareDisabled,
      hasWritableTeamSpace: props.hasWritableTeamSpace,
    }),
  )

  const base: ManageRowActionEntry[] = raw
    .filter((entry) => entry.key !== "mount") // 独立页没有会话，不展示挂载
    .map((entry) => ({
      ...entry,
      // 抽屉里「画布打开预览」这个名字依赖画布宿主，这里改成通用的「预览」
      label: entry.key === "preview" ? "预览" : entry.key === "download" ? "下载" : entry.label,
    }))

  // 独立页扩展动作：保持与抽屉的基础语义一致，同时补齐文件管理高频能力
  const result: ManageRowActionEntry[] = []
  const isPublic = isPublicWorkspaceItem(props.item, props.userWorkspaceRoot)
  const canMove =
    !props.inTrash &&
    !props.isTrashRoot &&
    !props.isSystemProtected &&
    !isPublic &&
    props.canManage

  for (const item of base) {
    result.push(item)
    // 团队目录紧跟「打开目录」提供「授权此目录」（仅空间所有者，页面用 allowGrantDirectory 控制）
    if (item.key === "open-dir" && props.item.is_dir && props.allowGrantDirectory) {
      result.push({ key: "grant-directory", label: "授权此目录", icon: "grant-directory" })
    }
    // 目录紧跟「打开目录」提供「打包下载」（排除回收站根与回收站子树）
    if (item.key === "open-dir" && props.item.is_dir && !props.inTrash && !props.isTrashRoot) {
      result.push({ key: "download-zip", label: "打包下载", icon: "download-zip" })
    }
    // 公共文件紧跟「复制并分享」提供单独「复制到我的目录」，无需强制走分享流程
    if (item.key === "copy-and-share" && !props.item.is_dir) {
      result.push({ key: "copy-to-workspace", label: "复制到我的目录", icon: "copy-to-workspace" })
    }
    // 普通文件紧跟「复制路径」提供「用 AI 分析」与「复制到我的目录」
    if (item.key === "copy-path" && !props.item.is_dir && !props.inTrash) {
      result.push({ key: "ask-ai", label: "用 AI 分析", icon: "ask-ai" })
    }
    // 可管理条目紧跟「重命名」提供「移动到…」
    if (item.key === "rename" && canMove) {
      result.push({ key: "move", label: "移动到…", icon: "move" })
    }
  }

  // 团队空间只读文件：源是只读的，但这个副本入口必须给——否则用户唯一能做的是先下载再上传。
  // 只补「缺失时加一条」，已由 `copy-and-share` 带出来的公共目录不动。
  if (
    props.allowCopyToWorkspace &&
    !props.inTrash &&
    !props.isTrashRoot &&
    !props.item.is_dir &&
    !result.some((entry) => entry.key === "copy-to-workspace")
  ) {
    result.push({ key: "copy-to-workspace", label: "复制到我的目录", icon: "copy-to-workspace" })
  }

  return withGroupSeparators(result)
})

const updateMenuPosition = () => {
  const trigger = triggerRef.value
  if (!trigger) return
  const rect = trigger.getBoundingClientRect()
  const menuEl = menuRef.value
  const menuWidth = menuEl?.offsetWidth || MENU_WIDTH
  const menuHeight = menuEl?.offsetHeight || Math.max(40, entries.value.length * 32 + 12)

  let left = rect.right - menuWidth
  left = Math.max(VIEWPORT_MARGIN, Math.min(left, window.innerWidth - menuWidth - VIEWPORT_MARGIN))

  const spaceBelow = window.innerHeight - rect.bottom - VIEWPORT_MARGIN
  const spaceAbove = rect.top - VIEWPORT_MARGIN
  let top = rect.bottom + 4
  if (spaceBelow < menuHeight && spaceAbove > spaceBelow) {
    top = Math.max(VIEWPORT_MARGIN, rect.top - menuHeight - 4)
  } else {
    top = Math.max(VIEWPORT_MARGIN, Math.min(top, window.innerHeight - menuHeight - VIEWPORT_MARGIN))
  }
  menuPos.value = { top: Math.round(top), left: Math.round(left) }
}

const closeMenu = () => {
  if (!open.value) return
  open.value = false
}

const toggleMenu = async () => {
  if (open.value) {
    open.value = false
    return
  }
  // 通知其它已展开的行菜单（以及页面顶栏菜单）自动收起，一次点击直接切换
  window.dispatchEvent(new CustomEvent(MENU_OPEN_EVENT, { detail: instanceId }))
  open.value = true
  await nextTick()
  updateMenuPosition()
}

watch(open, (val) => {
  emit("open-change", val)
})

const run = (key: ManageRowActionKey) => {
  open.value = false
  switch (key) {
    case "open-dir":
      emit("open-dir", props.item)
      break
    case "preview":
      emit("preview", props.item)
      break
    case "download":
      emit("download", props.item)
      break
    case "download-zip":
      emit("download-zip", props.item)
      break
    case "rename":
      emit("rename", props.item)
      break
    case "move":
      emit("move", props.item)
      break
    case "share":
      emit("share", props.item)
      break
    case "copy-and-share":
      emit("copy-and-share", props.item)
      break
    case "copy-to-workspace":
      emit("copy-to-workspace", props.item)
      break
    case "ask-ai":
      emit("ask-ai", props.item)
      break
    case "grant-directory":
      emit("grant-directory", props.item)
      break
    case "file-versions":
      emit("file-versions", props.item)
      break
    case "copy-to-team-space":
      emit("copy-to-team-space", props.item)
      break
    case "copy-path":
      emit("copy-path", props.item)
      break
    case "extract":
      emit("extract", props.item)
      break
    case "delete":
      emit("delete", props.item)
      break
    case "restore":
      emit("restore", props.item)
      break
    case "purge":
      emit("purge", props.item)
      break
    case "empty-trash":
      emit("empty-trash")
      break
    default:
      break
  }
}

const onDocumentClick = (event: MouseEvent) => {
  if (!open.value) return
  const target = event.target as Node | null
  if (target && (triggerRef.value?.contains(target) || menuRef.value?.contains(target) || mobileSheetRef.value?.contains(target))) return
  open.value = false
}

const onWindowScroll = (event: Event) => {
  if (!open.value) return
  // 移动端（<768px）使用全屏固定 Bottom Sheet，不依赖触发按钮坐标，
  // 避免 iOS Safari 抽屉滚动到边界发生穿透回弹时误关动作面板
  if (typeof window !== "undefined" && window.innerWidth < 768) return
  const target = event.target as Node | null
  if (target && (menuRef.value?.contains(target) || mobileSheetRef.value?.contains(target))) return
  closeMenu()
}

const onOtherMenuOpen = (event: Event) => {
  if ((event as CustomEvent).detail !== instanceId) closeMenu()
}

const onKeydown = (event: KeyboardEvent) => {
  if (open.value && event.key === "Escape") closeMenu()
}

/**
 * 全局监听只在菜单**打开时**挂载。
 *
 * 每个文件行都是一个本组件实例，过去每行各挂 5 个全局监听：一个 300 行的目录就是
 * 1500 个监听器，滚动/resize 时全部触发一次空跑（review P3#14）。
 */
let globalListenersAttached = false
/** 组件已卸载：`nextTick` 回调可能晚于 `onBeforeUnmount`，必须自己能识别并放弃挂载。 */
let componentUnmounted = false

function attachGlobalListeners() {
  if (globalListenersAttached) return
  document.addEventListener("click", onDocumentClick)
  window.addEventListener(MENU_OPEN_EVENT, onOtherMenuOpen)
  window.addEventListener("scroll", onWindowScroll, true)
  window.addEventListener("resize", closeMenu)
  document.addEventListener("keydown", onKeydown)
  globalListenersAttached = true
}

function detachGlobalListeners() {
  if (!globalListenersAttached) return
  document.removeEventListener("click", onDocumentClick)
  window.removeEventListener(MENU_OPEN_EVENT, onOtherMenuOpen)
  window.removeEventListener("scroll", onWindowScroll, true)
  window.removeEventListener("resize", closeMenu)
  document.removeEventListener("keydown", onKeydown)
  globalListenersAttached = false
}

watch(open, (value) => {
  if (!value) {
    detachGlobalListeners()
    return
  }
  // 菜单是同一次点击里置真的：监听要等这轮事件冒泡结束后再挂，
  // 否则「打开菜单」的这个 click 会被自己新挂的 document 监听立刻判成「点到外面」并关掉。
  void nextTick(() => {
    // 同一 tick 内「打开菜单 + 列表刷新导致本行卸载」时，回调会晚于卸载执行：
    // 不拦就会挂上一组再无卸载点的全局监听（每行一个实例，长目录下持续累积）。
    if (!componentUnmounted && open.value) attachGlobalListeners()
  })
})

onBeforeUnmount(() => {
  componentUnmounted = true
  detachGlobalListeners()
})
</script>
