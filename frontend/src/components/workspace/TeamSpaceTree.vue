<!--
  工作空间左栏目录树（Task 12）。

  三组：我的 / 公共资源 / 团队空间。公共资源是平台公有目录（整组只读），团队空间则
  按人按目录授权——所以团队空间每一行都带 `my_permission` 徽标（可编辑 / 只读 / 未知）。

  刻意**不用** `readonly` 布尔位反推权限：同一份列表里每行的可写性可能不同，布尔位一旦
  漏传或写死，就会把「能写」显示成「只读」，用户会以为系统吞了他的保存。徽标只认后端
  下发的 `my_permission`；`can_manage` 只管管理入口，不参与徽标判定。
  `my_permission` 为 `null` 时显示中性的「按目录」——那是「空间根没直接授权、只有某些
  子目录被授权」的刻意取值，说成「未知」会让人以为权限系统坏了（规格 §9）。

  「公共资源」的子目录由页面传入的 `publicEntries`（后端 `prefer=public_root` 的根列表）
  驱动，组件内不拼任何子目录名：`skills` 在部分部署下不在公共根里，硬拼出来就是一个
  403 的死链接。`publicEntries` 为空时整组（含表头）不渲染，绝不拿用户根或 data 根顶上
  ——拼错根路径会把别人的目录列进导航。

  配色只用平台既有的中性灰 + 主色蓝（`primary`）：选中态与「上传目录」一致
  （`bg-primary/10 text-primary`），徽标可编辑走 `primary`、只读走中性灰。深色模式
  逐一给出 `dark:` 变体，不留「亮色改了、暗色还是旧色」的半截状态。

  管理入口在团队空间行上：右键（桌面）或行末 `⋯`（触屏）打开同一份菜单。菜单项按后端
  下发的 `can_manage`（owner 或平台管理员）收敛——普通成员只有「打开」，能管理者才有
  「授权 / 属性详情 / 编辑（改名）/ 删除」。前端不自己判角色（规格 §8）。
  菜单面板 Teleport 到 body 并用 `position: fixed` + 视口坐标：左栏/移动端 Sheet 都有
  `overflow-y-auto`，就地渲染会被裁成一条缝。组件只抛 `space-action` 事件，弹窗与请求
  全在页面层（移动端 Bottom Sheet 复用同一个组件，不另造一套导航）。
-->
<template>
  <nav class="flex flex-col gap-3 text-[12.5px]" aria-label="工作空间目录">
    <div v-if="mineLinks.length">
      <button
        type="button"
        class="group/head flex w-full items-center gap-1 rounded-md px-2 pb-1 text-left text-[11px] font-bold uppercase tracking-wide text-gray-400 hover:text-gray-600 dark:hover:text-gray-200"
        :aria-expanded="!collapsedGroups.mine"
        aria-controls="tree-group-mine"
        @click="toggleGroup('mine')"
      >
        <svg
          class="h-3 w-3 shrink-0 transition-transform duration-150"
          :class="collapsedGroups.mine ? '-rotate-90' : ''"
          viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"
        ><path stroke-linecap="round" stroke-linejoin="round" d="m6 9 6 6 6-6" /></svg>
        我的
      </button>
      <div v-show="!collapsedGroups.mine" id="tree-group-mine">
      <button
        v-for="item in mineLinks"
        :key="item.key"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
        :class="item.path === currentPath ? mineRowClass : ''"
        :aria-current="item.path === currentPath ? 'page' : undefined"
        @click="emit('navigate', item.path)"
      >
        <WorkspaceTreeIcon
          :name="item.icon"
          :class="item.path === currentPath
            ? 'text-[#7ba4ea] dark:text-primary-bright/80'
            : 'text-gray-400 dark:text-gray-500'"
        />
        <span class="truncate">{{ item.label }}</span>
      </button>
      </div>
    </div>

    <div v-if="showPublicGroup">
      <div
        class="flex items-center gap-1 px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400"
      >
        <button
          type="button"
          class="flex min-w-0 flex-1 items-center gap-1 text-left hover:text-gray-600 dark:hover:text-gray-200"
          :aria-expanded="!collapsedGroups.public"
          aria-controls="tree-group-public"
          @click="toggleGroup('public')"
        >
          <svg
            class="h-3 w-3 shrink-0 transition-transform duration-150"
            :class="collapsedGroups.public ? '-rotate-90' : ''"
            viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"
          ><path stroke-linecap="round" stroke-linejoin="round" d="m6 9 6 6 6-6" /></svg>
          公共资源
        </button>
        <span
          class="shrink-0 rounded-full border border-sky-300 bg-sky-50 px-1 text-[9px] font-semibold text-sky-700 dark:border-sky-700 dark:bg-sky-950/40 dark:text-sky-300"
        >只读</span>
      </div>
      <div v-show="!collapsedGroups.public" id="tree-group-public">
      <button
        v-for="item in publicLinks"
        :key="item.key"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
        :class="item.path === currentPath ? mineRowClass : ''"
        :aria-current="item.path === currentPath ? 'page' : undefined"
        @click="emit('navigate', item.path)"
      >
        <WorkspaceTreeIcon
          :name="item.icon"
          :class="item.path === currentPath
            ? 'text-[#7ba4ea] dark:text-primary-bright/80'
            : 'text-gray-400 dark:text-gray-500'"
        />
        <span class="truncate">{{ item.label }}</span>
      </button>
      </div>
    </div>

    <div>
      <p
        class="flex items-center justify-between px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400"
      >
        <button
          type="button"
          class="flex min-w-0 flex-1 items-center gap-1 text-left hover:text-gray-600 dark:hover:text-gray-200"
          :aria-expanded="!collapsedGroups.team"
          aria-controls="tree-group-team"
          @click="toggleGroup('team')"
        >
          <svg
            class="h-3 w-3 shrink-0 transition-transform duration-150"
            :class="collapsedGroups.team ? '-rotate-90' : ''"
            viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"
          ><path stroke-linecap="round" stroke-linejoin="round" d="m6 9 6 6 6-6" /></svg>
          团队空间
          <span
            v-if="spaces.length"
            class="shrink-0 rounded-full bg-gray-200/80 px-1.5 text-[9px] font-semibold leading-4 text-gray-500 dark:bg-gray-700 dark:text-gray-300"
            :title="`共 ${spaces.length} 个团队空间`"
          >{{ spaces.length }}</span>
        </button>
        <button
          type="button"
          class="text-[11px] font-semibold text-primary"
          title="新建团队空间"
          @click="emit('create-space')"
        >
          ＋ 新建
        </button>
      </p>
      <div v-show="!collapsedGroups.team" id="tree-group-team">
      <p v-if="!spaces.length" class="px-2 py-1.5 text-[11.5px] text-gray-400">
        还没有可访问的团队空间
      </p>
      <!-- 行容器带右键：整行（含徽标与 ⋯）都能唤出同一个菜单 -->
      <div
        v-for="space in spaces"
        :key="space.id"
        class="rounded-lg"
      >
        <div
          class="group flex items-center rounded-lg"
          :class="spaceRowClass(space)"
          @contextmenu.prevent="openSpaceMenu(space, $event)"
        >
          <!-- 按需展开空间内子目录：目录级授权的主场景是「某个子目录给了谁」，
               树上必须能展开到那一层，否则权限徽标只停在空间根。停用空间不可展开。 -->
          <button
            v-if="loadSpaceChildren"
            type="button"
            class="ml-1 mt-1 shrink-0 rounded-md p-1 text-gray-400 hover:bg-gray-200 hover:text-gray-700 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent dark:hover:bg-gray-700 dark:hover:text-gray-200"
            :disabled="isSpaceDisabled(space)"
            :aria-expanded="!isSpaceDisabled(space) && !!expandedSpaces[space.id]"
            :aria-label="`${expandedSpaces[space.id] ? '收起' : '展开'} ${space.name} 的子目录`"
            :title="isSpaceDisabled(space) ? '该空间已停用，无法展开' : expandedSpaces[space.id] ? '收起子目录' : '展开子目录'"
            @click.stop="toggleSpace(space, { byUser: true })"
          >
            <svg
              class="h-3 w-3 transition-transform duration-150"
              :class="expandedSpaces[space.id] ? 'rotate-90' : ''"
              viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"
            ><path stroke-linecap="round" stroke-linejoin="round" d="m9 6 6 6-6 6" /></svg>
          </button>
          <!--
            双行：第一行「图标 + 空间名 + 权限徽标」，第二行「谁 · 多久前建的」。
            为什么值得多占 16px 行高：「这是谁的地盘」是决定要不要往里放文件的第一步，
            原来只能展开属性面板才看得到。徽标留在第一行右侧，保证「能不能写」仍然一眼可见。
            副标题的三段都可能缺（见 spaceMetaLine），缺哪段就整段省略，绝不拼出「· 创建」这种残句。
          -->
          <button
            type="button"
            class="flex min-w-0 flex-1 items-start gap-2 rounded-lg px-2 py-1.5 text-left"
            :aria-current="space.id === activeSpaceId ? 'page' : undefined"
            :disabled="isSpaceDisabled(space)"
            :title="isSpaceDisabled(space) ? '该空间已停用，点 ⋯ 里的「属性」可重新启用' : spaceMetaTitle(space)"
            @click="handleOpenSpace(space)"
          >
            <WorkspaceTreeIcon name="team" class="mt-0.5 shrink-0" :class="spaceIconClass(space)" />
            <span class="flex min-w-0 flex-1 flex-col">
              <span class="flex min-w-0 items-center gap-1.5">
                <span
                  class="min-w-0 flex-1 truncate"
                  :class="isSpaceDisabled(space) ? 'text-gray-400 line-through dark:text-gray-500' : ''"
                >{{ space.name }}</span>
                <!-- 已停用：内容对所有人（含所有者）不可访问，点进去只会 403。
                     这里必须显式标出来，否则用户会把它当成一个「点开是空的」的空间。 -->
                <span
                  v-if="isSpaceDisabled(space)"
                  class="shrink-0 rounded-full border border-gray-300 px-1 py-px text-[9px] font-normal text-gray-500 dark:border-gray-600 dark:text-gray-400"
                  title="已停用：内容对所有人不可访问，可由空间所有者或平台管理员重新启用"
                >已停用</span>
                <span
                  v-else-if="showPermissionBadge(space)"
                  class="shrink-0 rounded-full border px-1 py-px text-[9px] font-normal"
                  :class="permissionClass(space)"
                  :title="permissionHint(space)"
                >{{ permissionLabel(space) }}</span>
              </span>
              <!-- 副标题两端对齐：左边「这是谁的」，右边「多久前建的」。
                   时间贴右侧后多行纵向对齐，扫一眼就能比较；人名过长时自己省略，不会把时间挤走。 -->
              <span
                v-if="spaceMetaLine(space)"
                class="mt-px flex items-baseline justify-between gap-2 text-[10.5px] leading-4 text-[#a8b3c2] dark:text-gray-500"
              >
                <span class="min-w-0 truncate">{{ spaceOwnerLabel(space) }}</span>
                <span
                  v-if="spaceCreatedRelative(space)"
                  class="shrink-0 tabular-nums text-[#b6c0cd] dark:text-gray-500"
                >{{ spaceCreatedRelative(space) }}</span>
              </span>
            </span>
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
        <div
          v-show="expandedSpaces[space.id] && !isSpaceDisabled(space)"
          class="ml-5 flex flex-col border-l border-gray-200 pl-1 dark:border-gray-700"
        >
          <p v-if="loadingSpaces[space.id]" class="px-2 py-1 text-[11px] text-gray-400">加载中…</p>
          <!-- 失败与「真的没有子目录」必须分开说：混在一起会让用户以为空间是空的，
               而且永远没有重试入口（后端 403/500 会一直是这个状态）。 -->
          <button
            v-else-if="failedSpaces[space.id]"
            type="button"
            class="px-2 py-1 text-left text-[11px] text-rose-600 hover:underline dark:text-rose-400"
            @click.stop="retrySpaceChildren(space)"
          >加载失败，点击重试</button>
          <p
            v-else-if="!(childrenBySpace[space.id] || []).length"
            class="px-2 py-1 text-[11px] text-gray-400"
          >没有可访问的子目录</p>
          <button
            v-for="child in (childrenBySpace[space.id] || [])"
            :key="child.path"
            type="button"
            class="relative flex w-full items-center gap-1.5 rounded-md px-2 py-1 text-left text-[12px] hover:bg-gray-100 dark:hover:bg-gray-800"
            :class="isChildActive(child)
              ? 'bg-primary/[0.05] font-semibold text-gray-700 before:absolute before:left-0 before:top-1.5 before:bottom-1.5 before:w-0.5 before:rounded-full before:bg-primary/70 dark:bg-primary/10 dark:text-gray-200'
              : 'text-gray-600 dark:text-gray-300'"
            :title="child.my_permission ? `我在该目录：${child.my_permission === 'write' ? '可编辑' : '只读'}` : '仅可进入（按目录授权）'"
            @click="emit('navigate', child.path)"
          >
            <WorkspaceTreeIcon name="folder" class="text-gray-400 dark:text-gray-500" />
            <span class="min-w-0 flex-1 truncate">{{ child.name }}</span>
            <!-- 与空间行同一口径：可编辑不标，只标受限；「按目录」由 title 说明，不再堆徽标 -->
            <span
              v-if="child.my_permission === 'read'"
              class="shrink-0 rounded-full border border-gray-300 px-1 py-px text-[9px] font-normal text-gray-500 dark:border-gray-600 dark:text-gray-400"
            >只读</span>
          </button>
        </div>
      </div>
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
        <template v-for="entry in spaceMenuEntries" :key="entry.key">
        <div
          v-if="entry.separatorBefore"
          class="my-1 border-t border-gray-100 dark:border-gray-700/80"
          role="separator"
        />
        <button
          type="button"
          role="menuitem"
          class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors"
          :class="entry.danger
            ? 'text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40'
            : 'text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60'"
          @click="runSpaceAction(entry.key)"
        >
          <WorkspaceActionIcon :name="entry.icon" />
          <span class="truncate">{{ entry.label }}</span>
        </button>
        </template>
      </div>
    </Teleport>
  </nav>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import type { TeamSpace } from '@/api/fsTeam'
import {
  resolveSpaceSelection,
  type TeamSpaceSelection,
} from '@/utils/teamSpaceSelection'
import {
  spaceCreatedRelative,
  spaceMetaLine,
  spaceMetaTitle,
  spaceOwnerLabel,
} from '@/utils/teamSpaceMeta'
import WorkspaceActionIcon from '@/components/workspace/WorkspaceActionIcon.vue'
import WorkspaceTreeIcon from '@/components/workspace/WorkspaceTreeIcon.vue'
import type { WorkspaceActionIconName } from '@/utils/workspaceActionIcons'
import type { WorkspaceTreeIconName } from '@/components/workspace/WorkspaceTreeIcon.vue'

interface TreeLink {
  key: string
  label: string
  /** 语义图标名，交给 `WorkspaceTreeIcon` 渲染；不再存 emoji 字符。 */
  icon: WorkspaceTreeIconName
  path: string
}

/**
 * 三个分组都可折叠，状态存 localStorage（`workspace.tree.collapsed-groups`）。
 *
 * 存 localStorage 而不是后端 `/fs/browser-prefs`：这是「这台设备上我怎么看导航」的
 * 本地偏好，跟账号无关；写后端会让同一账号在另一台机器上被同步成一样的折叠态。
 * 存的是「已折叠的组名数组」而不是整张对象——以后加组时旧数据天然兼容（新组默认展开）。
 */
const COLLAPSED_GROUPS_STORAGE_KEY = 'workspace.tree.collapsed-groups'
type TreeGroupKey = 'mine' | 'public' | 'team'

const collapsedGroups = reactive<Record<TreeGroupKey, boolean>>({
  mine: false,
  public: false,
  team: false,
})

function persistCollapsedGroups(): void {
  try {
    const collapsed = (Object.keys(collapsedGroups) as TreeGroupKey[]).filter(
      (key) => collapsedGroups[key],
    )
    localStorage.setItem(COLLAPSED_GROUPS_STORAGE_KEY, JSON.stringify(collapsed))
  } catch {
    // 隐私模式 / 配额满：写不进去不影响本次会话内的折叠
  }
}

function toggleGroup(key: TreeGroupKey): void {
  collapsedGroups[key] = !collapsedGroups[key]
  persistCollapsedGroups()
}

function restoreCollapsedGroups(): void {
  try {
    const raw = localStorage.getItem(COLLAPSED_GROUPS_STORAGE_KEY)
    if (!raw) return
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return
    for (const key of Object.keys(collapsedGroups) as TreeGroupKey[]) {
      collapsedGroups[key] = parsed.includes(key)
    }
  } catch {
    // 坏数据当成没存过：导航可折叠是锦上添花，不该因为它打不开页面
  }
}

/** 页面从后端取到的公共根条目；组件只负责渲染，不拼路径。 */
export interface PublicEntry {
  name: string
  path: string
}

/** 空间内的一级子目录（展开时由页面按 `ref=team/<id>` 拉取）。 */
export interface TeamSpaceChildEntry {
  name: string
  path: string
  ref?: string | null
  /** 该目录上的有效权限；祖先目录为 null（可进入但读不到内容）。 */
  my_permission?: string | null
}

/** 团队空间行的管理动作；页面据此弹各自的框（改名 / 删除 / 授权）。 */
export type TeamSpaceAction = 'open' | 'grant' | 'properties' | 'rename' | 'delete'

interface SpaceMenuEntry {
  key: TeamSpaceAction
  label: string
  /** 语义图标名，交给 `<WorkspaceActionIcon>` 渲染（与文件行菜单同一套）。 */
  icon: WorkspaceActionIconName
  /** 在这一项**之前**画一条分割线：用于把「查看/配置」和「改名/删除」分开。 */
  separatorBefore?: boolean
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
  /** 当前打开的团队空间 id（保留：菜单与授权弹窗按 id 定位空间）。 */
  activeSpaceId?: string
  /**
   * 当前团队的**空间根绝对路径**（如 `<workspace>/team/<slug>`）。
   *
   * 选中态不能只看 `activeSpaceId`：它只表示「当前属于哪个空间」，点进子目录后仍然成立，
   * 于是父行一直强高亮、真正选中的子目录没有任何反馈（看起来像没点动）。
   * 有了根路径就能区分三种状态：正好在根 → 强高亮；在根之下 → 弱选中；不在 → 不亮。
   */
  activeSpaceRootPath?: string
  /**
   * 展开空间时按需加载子目录。
   *
   * 组件本身不直接发请求（保持可 SSR / 零网络依赖），由页面注入。不传时整棵树
   * 只有空间一层——旧部署或不需要展开的场景行为不变。
   */
  loadSpaceChildren?: (space: TeamSpace) => Promise<TeamSpaceChildEntry[]>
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
    { key: 'home', label: '我的目录', icon: 'folder', path: root },
    { key: 'docs', label: '我的文档', icon: 'document', path: `${root}/docs` },
    // 与收起态 railShortcuts、顶部 quickNavLinks 保持一致：三处都要有「我的项目」，
    // 否则收起时有公文包图标、展开后这一层就消失了。
    { key: 'projects', label: '我的项目', icon: 'briefcase', path: `${root}/projects` },
    { key: 'uploads', label: '上传目录', icon: 'upload', path: `${root}/uploads` },
    { key: 'trash', label: '回收站', icon: 'trash', path: `${root}/.trash` },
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
    icon: 'public',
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

/**
 * 空间是否已停用（`status=0`）。
 *
 * 停用后快照里没有它，`/fs/list` 会 403，所以行必须不可点、并显示「已停用」；
 * 只有所有者与平台管理员能重新启用（入口在属性面板），因此这里不提供点击。
 */
const isSpaceDisabled = (space: TeamSpace) => space.status === 0

/**
 * 徽标文案只认 `my_permission`。
 *
 * `null` 的语义是「空间根没有直接授权，只有某些子目录被授权」（后端刻意不下发 read），
 * 不能显示成「未知」——那会让用户以为权限系统坏了；也不能显示成「只读」——那会让人
 * 以为兄弟目录也能看。
 */
function permissionLabel(space: TeamSpace): string {
  const state = permissionState(space)
  if (state === 'write') return '可编辑'
  if (state === 'read') return '只读'
  return '按目录'
}

function permissionHint(space: TeamSpace): string {
  const state = permissionState(space)
  if (state === 'unknown') {
    return '空间根未直接授权：可进入空间后查看被授权给你的目录（只读或可编辑）'
  }
  return `我在该空间根目录的权限：${permissionLabel(space)}`
}

/**
 * 徽标配色：只做「静音的状态标记」，不做高亮。
 *
 * 团队空间里绝大多数行都是「可编辑」（自己的空间），给它蓝底 + 加粗只会让左栏一片
 * 蓝色噪音、盖过空间名本身。三档统一成「无底色 + 淡边框 + 淡文字」，只在悬停的
 * title 里给完整解释；需要强提示的是「只读」（写操作会失败），所以它比「可编辑」
 * 稍实一点。
 */
function permissionClass(space: TeamSpace): string {
  const state = permissionState(space)
  if (state === 'write') {
    return 'border-primary/20 text-primary/70 dark:border-primary/25 dark:text-primary-bright/70'
  }
  if (state === 'read') {
    return 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'
  }
  return 'border-dashed border-gray-300 text-gray-400 dark:border-gray-600 dark:text-gray-500'
}

/**
 * 这一行是不是「当前所在的那个空间」。
 *
 * 必须先过这道门：`activeSpaceRootPath` 只有**一个**值（当前空间的根），拿它去和每一行
 * 比路径前缀，所有空间行都会命中同一个前缀，于是整列一起高亮（线上就踩过）。
 * 路径只能用来区分「在根上 / 在子目录里」，不能用来判断「是不是这个空间」。
 */
function isCurrentSpace(space: TeamSpace): boolean {
  return Boolean(space.id) && space.id === props.activeSpaceId
}

/** 三态判定的唯一入口，实现见 `utils/teamSpaceSelection.ts`（纯函数，有探针真跑）。 */
function spaceSelection(space: TeamSpace): TeamSpaceSelection {
  return resolveSpaceSelection(isCurrentSpace(space), props.activeSpaceRootPath, props.currentPath)
}

/** 当前路径是否正好在这个空间的根上（强高亮）。 */
function isSpaceRootActive(space: TeamSpace): boolean {
  return spaceSelection(space) === 'root'
}

/** 当前路径是否在这个空间之内、但不是根（弱选中）。 */
function isSpaceAncestorActive(space: TeamSpace): boolean {
  return spaceSelection(space) === 'ancestor'
}

/**
 * 选中态与「我的 / 上传目录」同一套：`bg-primary/10 text-primary`，不要紫、不要渐变。
 * 弱选中（人在该空间的子目录里）换成中性底板：树上的"你在这一支"只是上下文，
 * 真正的位置由子目录那一行承担，两层都刷主色会互相抢焦点。
 */
function spaceRowClass(space: TeamSpace): string {
  if (isSpaceRootActive(space)) {
    // 选中态取最淡的一档：双行之后它上面还压着副标题，整行被"点亮"会显得很重，
    // 在一列灰字里也跳得突兀。这里把三层提示都压到最低——极淡底（5%）、中性字、
    // 淡蓝图标（#7ba4ea）；「我在这」靠这三者叠加仍然成立，但不再抢注意力。
    return 'bg-primary/[0.05] font-semibold text-gray-700 dark:bg-primary/10 dark:text-gray-200'
  }
  if (isSpaceAncestorActive(space)) {
    return 'bg-slate-400/10 font-semibold text-gray-600 dark:bg-slate-500/15 dark:text-gray-300'
  }
  return 'text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800'
}

/**
 * 「我的 / 公共资源」两组的选中态。
 *
 * 与团队空间行保持同一套数值（极淡底 + 中性深灰字 + 淡蓝图标）：同一个左栏里两种选中
 * 样式并存会割裂——一边是饱和主色文字，一边是灰字，看起来像两套设计。
 */
const mineRowClass =
  'bg-primary/[0.05] font-semibold text-gray-700 dark:bg-primary/10 dark:text-gray-200'

/** 空间图标：仅「当前空间」用主色，其余保持灰，避免整列都插一面小蓝旗。 */
function spaceIconClass(space: TeamSpace): string {
  return isSpaceRootActive(space)
    ? 'text-[#7ba4ea] dark:text-primary-bright/80'
    : 'text-gray-400 dark:text-gray-500'
}

/** 子目录是否就是当前路径（或其祖先）。 */
function isChildActive(child: TeamSpaceChildEntry): boolean {
  if (!props.currentPath || !child.path) return false
  const current = props.currentPath.replace(/\/+$/, '')
  const target = child.path.replace(/\/+$/, '')
  return current === target || current.startsWith(target + '/')
}

/**
 * 徽标是否值得画。
 *
 * 「可编辑」是团队空间里最常见、也是用户最期待的状态，把它标出来等于给每一行都加一条
 * 噪音——展开一层就是五六个蓝徽标，真正该警示的「只读 / 按目录」反而被淹掉。
 * 所以只标**受限**的那两档；能不能写仍然由 `title`（permissionHint）兜住。
 */
function showPermissionBadge(space: TeamSpace): boolean {
  return permissionLabel(space) !== '可编辑'
}

/* ---------------- 空间内子目录展开 ---------------- */

const expandedSpaces = reactive<Record<string, boolean>>({})
const childrenBySpace = reactive<Record<string, TeamSpaceChildEntry[]>>({})
const loadingSpaces = reactive<Record<string, boolean>>({})
/**
 * 每个空间独立的递增请求序号：
 * - `invalidateSpaceChildren` 不再因 `loadingSpaces[id]` 跳过重拉，而是递增序号覆盖旧请求；
 * - 空间被停用/移除时同样递增序号，旧请求回包直接丢弃，绝不把脏数据写回 `childrenBySpace`。
 */
const spaceLoadSeq: Record<string, number> = {}
const nextSpaceLoadSeq = (id: string): number => {
  const next = (spaceLoadSeq[id] ?? 0) + 1
  spaceLoadSeq[id] = next
  return next
}
const isSpaceActiveEnabled = (id: string): boolean => {
  const space = props.spaces.find((item) => item.id === id)
  return Boolean(space && !isSpaceDisabled(space))
}
/**
 * 加载失败的空间 id。
 *
 * 失败**不能**写进 `childrenBySpace`（那是「已经拉到结果」的位置，写空数组等于把失败
 * 伪装成「没有可访问的子目录」，而且之后 `if (!childrenBySpace[id])` 永远不再重试）。
 * 单独记一份，展开区据此渲染「加载失败，点击重试」。
 */
const failedSpaces = reactive<Record<string, boolean>>({})

/**
 * 首次展开时才请求：目录可能很多，不能一进页面就把每个空间都拉一遍。
 *
 * 两条边界：
 * 1. 加载中再点不重复发请求（`loadingSpaces` 参与判定）——否则连点两次就是两次
 *    `ref=team/<id>` 请求，慢网下还会互相覆盖结果；
 * 2. 失败后允许重试：清掉失败标记再走一次，而不是永久停在失败态。
 */
/**
 * 用户手动收起过的空间。
 *
 * 点行进入空间会自动展开子目录（省掉"先点箭头才能看到里面"这一步），但如果用户刚刚
 * 手动收起过，再点行时又自动弹开会很烦——记一笔，之后只认他点箭头。
 */
const userCollapsedSpaces = reactive<Record<string, boolean>>({})

async function toggleSpace(space: TeamSpace, options: { byUser?: boolean } = {}) {
  if (!props.loadSpaceChildren || isSpaceDisabled(space)) return
  if (expandedSpaces[space.id]) {
    expandedSpaces[space.id] = false
    if (options.byUser) userCollapsedSpaces[space.id] = true
    return
  }
  if (loadingSpaces[space.id]) return
  if (!childrenBySpace[space.id] && !failedSpaces[space.id]) {
    const seq = nextSpaceLoadSeq(space.id)
    loadingSpaces[space.id] = true
    try {
      const result = await props.loadSpaceChildren(space)
      if (seq !== spaceLoadSeq[space.id] || !isSpaceActiveEnabled(space.id)) return
      childrenBySpace[space.id] = result
      failedSpaces[space.id] = false
    } catch {
      if (seq !== spaceLoadSeq[space.id] || !isSpaceActiveEnabled(space.id)) return
      failedSpaces[space.id] = true
    } finally {
      if (seq === spaceLoadSeq[space.id]) {
        loadingSpaces[space.id] = false
      }
    }
  }
  if (!isSpaceActiveEnabled(space.id)) return
  expandedSpaces[space.id] = true
  if (options.byUser) userCollapsedSpaces[space.id] = false
}

/**
 * 点空间行：进入空间 + 顺带展开子目录。
 *
 * 原来必须精确点最左侧那个 12px 的箭头才能看到子目录，进了空间还要再点一次。
 * 收起仍然只走箭头（`toggleSpace(space, { byUser: true })`），所以"点行展开、点箭头收起"。
 */
async function handleOpenSpace(space: TeamSpace) {
  emit('open-space', space)
  if (!props.loadSpaceChildren || isSpaceDisabled(space)) return
  if (expandedSpaces[space.id] || loadingSpaces[space.id]) return
  // 用户手动收起过就尊重他的意图，等他点箭头
  if (userCollapsedSpaces[space.id]) return
  await toggleSpace(space)
}

/** 展开区里点「加载失败，点击重试」：清掉失败标记后按正常流程再拉一次。 */
async function retrySpaceChildren(space: TeamSpace) {
  if (isSpaceDisabled(space)) return
  failedSpaces[space.id] = false
  expandedSpaces[space.id] = false
  await toggleSpace(space)
}

/**
 * 失效并按需重拉左树缓存的团队子目录（增删改移 / 复制 / 改授权后由页面调用）。
 *
 * - 传 `spaceId` 时仅刷新该空间；不传时清理全部已缓存空间。
 * - 已展开且仍启用的空间会立即异步重拉（即便当前已在加载中也递增序号覆盖），未展开的空间只清缓存。
 */
async function invalidateSpaceChildren(spaceId?: string): Promise<void> {
  const targetIds = spaceId
    ? [spaceId]
    : Array.from(
        new Set([
          ...Object.keys(childrenBySpace),
          ...Object.keys(expandedSpaces),
          ...Object.keys(failedSpaces),
          ...Object.keys(loadingSpaces),
        ]),
      )
  for (const id of targetIds) {
    const seq = nextSpaceLoadSeq(id)
    delete childrenBySpace[id]
    delete failedSpaces[id]
    if (!expandedSpaces[id] || !props.loadSpaceChildren) {
      loadingSpaces[id] = false
      continue
    }
    const space = props.spaces.find((item) => item.id === id)
    if (!space || isSpaceDisabled(space)) {
      expandedSpaces[id] = false
      loadingSpaces[id] = false
      continue
    }
    loadingSpaces[id] = true
    try {
      const result = await props.loadSpaceChildren(space)
      if (seq !== spaceLoadSeq[id] || !isSpaceActiveEnabled(id)) continue
      childrenBySpace[id] = result
      failedSpaces[id] = false
    } catch {
      if (seq !== spaceLoadSeq[id] || !isSpaceActiveEnabled(id)) continue
      failedSpaces[id] = true
    } finally {
      if (seq === spaceLoadSeq[id]) {
        loadingSpaces[id] = false
      }
    }
  }
}

watch(
  () => props.spaces,
  (nextSpaces) => {
    const validEnabledIds = new Set(
      nextSpaces.filter((space) => !isSpaceDisabled(space)).map((space) => space.id),
    )
    const trackedIds = new Set([
      ...Object.keys(childrenBySpace),
      ...Object.keys(expandedSpaces),
      ...Object.keys(failedSpaces),
      ...Object.keys(loadingSpaces),
      ...Object.keys(spaceLoadSeq),
    ])
    for (const id of trackedIds) {
      if (!validEnabledIds.has(id)) {
        nextSpaceLoadSeq(id)
        delete childrenBySpace[id]
        delete expandedSpaces[id]
        delete failedSpaces[id]
        delete loadingSpaces[id]
      }
    }
  },
)

defineExpose({ invalidateSpaceChildren })

/* ---------------- 团队空间行菜单 ---------------- */

const MENU_WIDTH = 160
const MENU_ITEM_HEIGHT = 30
const MENU_CHROME_HEIGHT = 40
const VIEWPORT_MARGIN = 8

const spaceMenu = ref<SpaceMenuState | null>(null)
const menuRef = ref<HTMLElement | null>(null)

/**
 * 菜单项按 `can_manage` 收敛：徽标回答「内容能不能写」，菜单回答「空间能不能管」。
 *
 * 两者都是**后端下发**的字段，前端不互相推导、也不自己判角色（规格 §8）：
 * `can_manage = is_owner or is_fs_admin`，所以平台管理员在别人的空间里同样拿到管理入口
 * （成员删错东西找管理员救，这条路在界面上必须是通的）。
 */
function spaceMenuActionsFor(space: TeamSpace): SpaceMenuEntry[] {
  const entries: SpaceMenuEntry[] = []
  // 停用空间（status=0）不可进入，隐藏「打开」动作避免点进去吃 403
  if (!isSpaceDisabled(space)) {
    entries.push({ key: 'open', label: '打开', icon: 'open' })
  }
  // `can_manage` = owner 或平台管理员，由后端下发：管理员在别人的空间里也要有兜底入口。
  if (space.can_manage === true) {
    entries.push({ key: 'grant', label: '授权', icon: 'grant' })
    // 属性详情含完整授权名单（谁能看到什么），属管理信息：只给能管理这个空间的人。
    entries.push({ key: 'properties', label: '属性详情', icon: 'info' })
    // 分割线：上面是「查看与配置」，下面是「改名 / 删除」这类会改动空间本身的动作。
    // 「删除」单独一组还有个现实原因——它是破坏性的，离常规动作越远越不容易点错。
    entries.push({ key: 'rename', label: '编辑（改名）', icon: 'rename', separatorBefore: true })
    entries.push({ key: 'delete', label: '删除', icon: 'delete', danger: true })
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

/**
 * 反向互斥（review P2#11）：行操作菜单 / 其它菜单打开时关掉本树的右键菜单。
 *
 * `notifyOtherMenus()` 只解决了「左树开菜单 → 关别人」，反方向一直是漏的：
 * 右键空间后再点列表行的 `⋯`，两个浮层会同时挂在屏幕上。
 *
 * 时序是安全的：本树自己开菜单时先派发事件（此刻 `spaceMenu` 还是旧值或 null）、
 * 再写入新菜单，所以不会把自己刚打开的菜单关掉。
 */
function onExternalMenuOpen() {
  if (spaceMenu.value) closeSpaceMenu()
}

function openSpaceMenu(space: TeamSpace, event: MouseEvent) {
  event.preventDefault()
  event.stopPropagation()
  if (!spaceMenuActionsFor(space).length) return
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
  if (!spaceMenuActionsFor(space).length) return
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
  restoreCollapsedGroups()
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('keydown', onDocumentKeydown)
  window.addEventListener('scroll', onViewportScroll, true)
  window.addEventListener('resize', closeSpaceMenu)
  // 行操作菜单等外部菜单打开时收起本树的右键菜单（互斥，review P2#11）
  window.addEventListener('workspace-row-actions-open', onExternalMenuOpen)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('keydown', onDocumentKeydown)
  window.removeEventListener('scroll', onViewportScroll, true)
  window.removeEventListener('resize', closeSpaceMenu)
  window.removeEventListener('workspace-row-actions-open', onExternalMenuOpen)
})
</script>
