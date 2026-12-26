<!--
  文件分享清单抽屉（工作空间用）。

  两个入口共用这一个组件：
  1. 点文件行上的「已分享 · N」胶囊 → 只看这一个文件的链接（`grouped=false`）；
  2. 点顶部「已分享 N」chip → 跨目录看全部已分享文件，按文件分组（`grouped=true`）。

  **为什么不复用会话侧栏的 `SharedLinksPanel`**：那个面板是"全部文件链接"的平铺列表，
  工作空间需要的是"按文件聚合 + 能跳回文件所在目录 + 就地切内容模式"，两边的操作集不同。
  行样式仍与它保持一致（状态徽标、链接槽、复制/作废的位置），避免两处长得不一样。

  与 `ShareFileDialog` 的分工：弹窗负责"创建/复用某个文件的分享"，抽屉负责"浏览与管理
  已经存在的分享"。作废与切模式在这里做，因为用户看到问题时（比如快照已落后）就应该能就地修，
  而不是再点一次分享。
-->
<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-[1200] flex justify-end bg-slate-900/35 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      :aria-label="title"
      @click.self="emit('close')"
    >
      <div class="flex h-full w-full max-w-[420px] flex-col bg-white shadow-2xl dark:bg-gray-900">
        <div class="flex items-start gap-2 border-b border-gray-100 px-4 py-3 dark:border-gray-800">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-1.5">
              <h3 class="text-[14px] font-extrabold text-gray-900 dark:text-gray-100">{{ title }}</h3>
              <span
                class="rounded-md px-1.5 py-0.5 text-[10px] font-bold"
                :class="activeCount
                  ? 'bg-emerald-50 text-emerald-700'
                  : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'"
              >{{ activeCount ? `${activeCount} 条生效中` : '无生效链接' }}</span>
            </div>
            <p class="mt-1 truncate text-[11px] text-gray-400" :title="subtitle">{{ subtitle }}</p>
          </div>
          <button
            type="button"
            class="ml-auto shrink-0 rounded-md p-1 text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800"
            aria-label="关闭"
            @click="emit('close')"
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto custom-scrollbar px-3 py-3">
          <p v-if="!items.length" class="px-2 py-10 text-center text-[11.5px] leading-relaxed text-gray-400">
            <template v-if="grouped">还没有分享出去的文件。<br /></template>
            <template v-else>这个文件还没有分享过。<br /></template>
            在文件操作菜单里点「分享文件」即可创建链接。
          </p>

          <!-- 分组形态：每行是一个文件，展开看它的多条链接 -->
          <div v-else-if="grouped" class="space-y-2">
            <div
              v-for="group in groups"
              :key="group.key"
              class="overflow-hidden rounded-xl border border-gray-100 dark:border-gray-800"
            >
              <button
                type="button"
                class="flex w-full items-start gap-2 px-3 py-2.5 text-left hover:bg-gray-50 dark:hover:bg-gray-800/60"
                :aria-expanded="openGroupKey === group.key ? 'true' : 'false'"
                @click="toggleGroup(group.key)"
              >
                <div class="min-w-0 flex-1">
                  <p
                    class="truncate text-[12.5px] font-bold"
                    :class="group.activeCount
                      ? 'text-gray-800 dark:text-gray-100'
                      : 'text-gray-500 dark:text-gray-400'"
                  >
                    {{ group.fileName }}
                  </p>
                  <p class="mt-0.5 flex flex-wrap items-center gap-1 text-[10.5px] text-gray-400">
                    <span class="truncate" :title="group.relPath">{{ group.isTeam ? '团队空间 · ' : '' }}{{ group.isDirectory ? `目录 · ${group.relPath}` : parentLabel(group.relPath) }}</span>
                    <span>·</span>
                    <span>{{ group.items.length }} 条</span>
                    <!-- 状态必须写在分组头上：「N 条」不带状态时，顶部「1 条生效中」
                         和每一组的「1 条」长得一模一样，用户对不出是哪一条。 -->
                    <span
                      v-if="group.activeCount"
                      class="rounded border border-emerald-200 bg-emerald-50 px-1 py-px font-bold text-emerald-700"
                    >生效中 {{ group.activeCount }}</span>
                    <span
                      v-if="group.inactiveCount"
                      class="rounded border border-gray-200 bg-gray-50 px-1 py-px font-bold text-gray-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400"
                    >已失效 {{ group.inactiveCount }}</span>
                    <span
                      v-if="groupHasLive(group)"
                      class="rounded border border-blue-200 bg-blue-50 px-1 py-px font-bold text-blue-700"
                    >实时</span>
                    <span
                      v-if="groupHasStale(group)"
                      class="rounded border border-amber-200 bg-amber-50 px-1 py-px font-bold text-amber-700"
                    >快照已落后</span>
                  </p>
                </div>
                <svg
                  class="mt-1 h-3.5 w-3.5 shrink-0 text-gray-400 transition-transform"
                  :class="openGroupKey === group.key ? 'rotate-180' : ''"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2.4"
                ><path d="M6 9l6 6 6-6" /></svg>
              </button>

              <div v-if="openGroupKey === group.key" class="border-t border-gray-100 bg-gray-50/60 px-3 py-2 dark:border-gray-800 dark:bg-gray-800/30">
                <div v-if="!group.isTeam" class="mb-2 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    class="rounded-md border border-primary/25 bg-primary/5 px-2 py-1 text-[11px] font-bold text-primary hover:bg-primary/10"
                    @click="emit('go', group.relPath, group.isDirectory)"
                  >在目录中打开</button>
                  <button
                    type="button"
                    class="rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
                    @click="emit('create', group.relPath, group.isDirectory)"
                  >再分享一条</button>
                </div>
                <ShareRow
                  v-for="row in group.items"
                  :key="row.share_id"
                  :item="row"
                  :busy="busyId === row.share_id"
                  @copy="(kind) => emit('copy', row, kind)"
                  @revoke="() => emit('revoke', row.share_id)"
                  @toggle-mode="(mode) => emit('toggle-mode', row.share_id, mode)"
                />
              </div>
            </div>
          </div>

          <!-- 单文件形态：直接平铺该文件的全部链接 -->
          <div v-else class="space-y-2">
            <ShareRow
              v-for="row in sortedItems"
              :key="row.share_id"
              :item="row"
              :busy="busyId === row.share_id"
              @copy="(kind) => emit('copy', row, kind)"
              @revoke="() => emit('revoke', row.share_id)"
              @toggle-mode="(mode) => emit('toggle-mode', row.share_id, mode)"
            />
          </div>
        </div>

        <div class="border-t border-gray-100 px-3 py-2.5 text-[10.5px] leading-relaxed text-gray-400 dark:border-gray-800">
          作废后链接立即失效，无法恢复；「改为实时跟随」会让该链接始终展示源文件最新内容。
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
/**
 * 分享清单抽屉。
 *
 * 逻辑尽量留在父组件（数据与请求都在 `WorkspaceManage`），这里只负责分组、展开与展示，
 * 通过 emit 把动作交回去——否则"作废后要不要刷新索引"这种判断会散落在两个文件里。
 */
import { computed, defineComponent, h, type PropType, ref, watch } from 'vue'

import type { FileShareItem } from '@/api/fileShare'

interface ShareGroup {
  key: string
  relPath: string
  fileName: string
  /** 团队空间分享：清单里不提供「在目录中打开 / 再分享一条」（那两个动作只认本人工作区路径）。 */
  isTeam: boolean
  /** 目录分享固定 live，不提供「切回快照」（后端 409）。 */
  isDirectory: boolean
  items: FileShareItem[]
  /** 该文件有几条生效中 / 已失效的链接。分组头上直接标出来——只写「N 条」的话，
   *  顶部写着「1 条生效中」而每一组都是「1 条」，用户根本对不出是哪一条。 */
  activeCount: number
  inactiveCount: number
}

const props = withDefaults(
  defineProps<{
    open: boolean
    items: FileShareItem[]
    title: string
    subtitle?: string
    /** true = 按文件分组（跨目录清单）；false = 单文件的链接列表。 */
    grouped?: boolean
    /** 正在作废/切模式的 share_id，用于禁用按钮防连点。 */
    busyId?: string
  }>(),
  { subtitle: '', grouped: false, busyId: '' },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'copy', item: FileShareItem, kind: 'info' | 'url'): void
  (e: 'revoke', shareId: string): void
  (e: 'toggle-mode', shareId: string, mode: 'snapshot' | 'live'): void
  (e: 'go', relPath: string, isDirectory: boolean): void
  (e: 'create', relPath: string, isDirectory: boolean): void
}>()

/** 单条链接卡片：分组与平铺两种形态共用，写成局部组件避免模板重复一遍。 */
const ShareRow = defineComponent({
  props: {
    item: { type: Object as PropType<FileShareItem>, required: true },
    busy: { type: Boolean, default: false },
  },
  emits: ['copy', 'revoke', 'toggle-mode'],
  setup(rowProps, { emit: rowEmit }) {
    // 作废是**不可恢复**的（链接立刻失效），抽屉与弹窗要有同一道确认：
    // 这里原本一点就作废，而同一个动作在分享弹窗里是两步，两处不一致会让人误操作。
    const confirming = ref(false)
    const confirmActions = ref(false)
    return () => {
      const item = rowProps.item
      const active = item.status === 'active'
      const live = item.content_mode === 'live'
      const stale = active && !live && item.source_changed === true
      const missing = active && item.source_missing === true
      const hiddenCount = countHidden(item)
      const badges: any[] = [
        h('span', {
          class: active
            ? 'rounded-md bg-emerald-50 px-1.5 py-0.5 text-[10px] font-bold text-emerald-700'
            : 'rounded-md bg-gray-100 px-1.5 py-0.5 text-[10px] font-bold text-gray-500',
        }, active ? '生效中' : item.status === 'expired' ? '已过期' : '已作废'),
        h('span', { class: 'rounded-md bg-gray-100 px-1.5 py-0.5 text-[10px] font-bold text-gray-600' },
          item.access_mode === 'secret' ? '🔑 密钥访问' : '🌐 公开链接'),
        h('span', {
          class: live
            ? 'rounded-md border border-blue-200 bg-blue-50 px-1.5 py-0.5 text-[10px] font-bold text-blue-700'
            : 'rounded-md bg-gray-100 px-1.5 py-0.5 text-[10px] font-bold text-gray-600',
          title: live ? '对方每次打开都取源文件最新内容' : '内容冻结在创建那一刻',
        }, live ? '实时跟随' : '快照'),
      ]
      if (missing) {
        badges.push(h('span', {
          class: 'rounded-md border border-red-200 bg-red-50 px-1.5 py-0.5 text-[10px] font-bold text-red-600',
          title: '源文件已删除或移出工作区，链接已无法取到内容',
        }, '源文件已不存在'))
      } else if (stale) {
        badges.push(h('span', {
          class: 'rounded-md border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-bold text-amber-700',
          title: '源文件在分享后被改动过，对方打开会提示「文件已更新」',
        }, '源文件已更新'))
      }
      if (hiddenCount > 0) {
        badges.push(h('span', {
          class: 'rounded-md border border-violet-200 bg-violet-50 px-1.5 py-0.5 text-[10px] font-bold text-violet-700',
          title: `访客页隐藏了 ${hiddenCount} 项信息`,
        }, '纯净页'))
      }
      if (item.watermark_enabled !== false) {
        badges.push(h('span', {
          class: 'rounded-md border border-gray-200 bg-gray-50 px-1.5 py-0.5 text-[10px] font-semibold text-gray-500',
        }, '水印'))
      }

      const ops: any[] = []
      if (active) {
        ops.push(h('button', {
          type: 'button',
          class: 'rounded-md border border-primary/25 bg-primary/5 px-2 py-1 text-[10.5px] font-bold text-primary hover:bg-primary/10 disabled:opacity-50',
          disabled: rowProps.busy,
          onClick: () => rowEmit('copy', 'info'),
        }, '复制分享信息'))
        ops.push(h('button', {
          type: 'button',
          class: 'rounded-md border border-gray-200 bg-white px-2 py-1 text-[10.5px] font-semibold text-gray-600 hover:bg-gray-50',
          onClick: () => rowEmit('copy', 'url'),
        }, '仅链接'))
        if (stale) {
          ops.push(h('button', {
            type: 'button',
            class: 'rounded-md border border-amber-200 bg-amber-50 px-2 py-1 text-[10.5px] font-bold text-amber-700 hover:bg-amber-100 disabled:opacity-50',
            disabled: rowProps.busy,
            title: '改成实时后，对方就能看到最新内容，不必重新发链接',
            onClick: () => rowEmit('toggle-mode', 'live'),
          }, '改为实时跟随'))
        } else if (live && item.share_kind !== 'directory') {
          ops.push(h('button', {
            type: 'button',
            class: 'rounded-md border border-gray-200 bg-white px-2 py-1 text-[10.5px] font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50',
            disabled: rowProps.busy,
            title: '切回快照会以此刻的文件内容重新冻结，链接不变',
            onClick: () => rowEmit('toggle-mode', 'snapshot'),
          }, '切回快照'))
        }
        if (confirming.value) {
          ops.length = 0
          ops.push(h('span', { class: 'mr-auto text-[10.5px] font-bold text-red-600' }, '作废后链接立即失效，无法恢复'))
          ops.push(h('button', {
            type: 'button',
            class: 'rounded-md border border-gray-200 bg-white px-2 py-1 text-[10.5px] font-semibold text-gray-600',
            onClick: () => { confirming.value = false },
          }, '取消'))
          ops.push(h('button', {
            type: 'button',
            class: 'rounded-md border border-red-200 bg-white px-2 py-1 text-[10.5px] font-bold text-red-600 disabled:opacity-50',
            disabled: rowProps.busy,
            onClick: () => {
              confirmActions.value = true
              confirming.value = false
              rowEmit('revoke')
            },
          }, rowProps.busy ? '作废中…' : '确认作废'))
        } else {
          ops.push(h('button', {
            type: 'button',
            class: 'ml-auto rounded-md border border-red-200 bg-red-50/70 px-2 py-1 text-[10.5px] font-bold text-red-600 hover:bg-red-100/70 disabled:opacity-50',
            disabled: rowProps.busy,
            onClick: () => { confirming.value = true },
          }, '作废'))
        }
      }

      return h('div', {
        class: 'rounded-lg border border-gray-100 bg-white px-2.5 py-2 dark:border-gray-800 dark:bg-gray-900',
      }, [
        h('div', { class: 'flex flex-wrap items-center gap-1' }, badges),
        h('p', { class: 'mt-1 text-[10.5px] text-gray-400' }, [
          `${expiryText(item)} · 浏览 ${item.view_count ?? 0} · 下载 ${item.download_count ?? 0}`,
        ]),
        h('div', {
          class: 'mt-1.5 flex items-center gap-1.5 rounded-md border border-gray-100 bg-slate-50/80 px-2 py-1',
        }, [
          h('span', { class: 'min-w-0 flex-1 truncate font-mono text-[10.5px] text-gray-600', title: item.url }, item.url),
        ]),
        ops.length ? h('div', { class: 'mt-1.5 flex flex-wrap items-center gap-1' }, ops) : null,
      ])
    }
  },
})

const sortedItems = computed(() => sortRows(props.items))

/** 按 `rel_path` 分组；拿不到路径的老记录退回用文件名分组，至少不会把不同文件混在一起。 */
const groups = computed<ShareGroup[]>(() => {
  const map = new Map<string, ShareGroup>()
  for (const row of props.items) {
    const relPath = String(row.rel_path || row.file_name || '')
    const scope = row.source_scope || 'personal'
    const space = row.team_space_id || ''
    const kind = row.share_kind || 'file'
    // 同名路径可能同时是个人文件与团队文件、文件与目录：分组 key 必须带完整身份。
    const groupKey = `${scope}|${space}|${kind}|${relPath}`
    let group = map.get(groupKey)
    if (!group) {
      group = {
        key: groupKey,
        relPath,
        fileName: row.file_name || '未命名文件',
        isTeam: scope === 'team',
        isDirectory: kind === 'directory',
        items: [],
        activeCount: 0,
        inactiveCount: 0,
      }
      map.set(groupKey, group)
    }
    group.items.push(row)
  }
  return Array.from(map.values())
    .map((group) => {
      const items = sortRows(group.items)
      const activeCount = items.filter((row) => row.status === 'active').length
      return { ...group, items, activeCount, inactiveCount: items.length - activeCount }
    })
    .sort((a, b) => {
      // 有生效链接的文件排前面，其余按文件名。否则顶部写着「N 条生效中」，
      // 用户得一组组展开才找得到是哪个文件——列表一长基本等于找不到。
      if ((a.activeCount > 0) !== (b.activeCount > 0)) return a.activeCount > 0 ? -1 : 1
      return a.fileName.localeCompare(b.fileName, 'zh-CN')
    })
})

const openGroupKey = ref('')
watch(
  () => [props.open, groups.value.length] as const,
  ([open]) => {
    // 每次打开默认展开**第一个还有生效链接**的组：顶部计数说的是「还有几条能用」，
    // 展开一个全是过期链接的组会让人以为那就是「生效中」的那条。
    // `immediate` 是必须的：父组件用 `v-if` 控制本组件挂载（不需要时不占一个 Teleport），
    // 挂载那一刻 `open` 已经是 true，非 immediate 的 watch 不会触发，分组会全是收起的。
    const firstUsable = groups.value.find((group) => group.activeCount > 0)
    openGroupKey.value = open ? firstUsable?.key || groups.value[0]?.key || '' : ''
  },
  { immediate: true },
)

const activeCount = computed(() => props.items.filter((row) => row.status === 'active').length)

function toggleGroup(key: string): void {
  openGroupKey.value = openGroupKey.value === key ? '' : key
}

function sortRows(rows: FileShareItem[]): FileShareItem[] {
  // 生效中的排前面，其次按创建时间倒序（与服务端列表口径一致，避免两处顺序不同让人困惑）
  return [...rows].sort((a, b) => {
    const aActive = a.status === 'active' ? 1 : 0
    const bActive = b.status === 'active' ? 1 : 0
    if (aActive !== bActive) return bActive - aActive
    return String(b.created_at || '').localeCompare(String(a.created_at || ''))
  })
}

function groupHasLive(group: ShareGroup): boolean {
  return group.items.some((row) => row.status === 'active' && row.content_mode === 'live')
}
function groupHasStale(group: ShareGroup): boolean {
  return group.items.some(
    (row) => row.status === 'active' && row.content_mode !== 'live' && row.source_changed === true,
  )
}
function parentLabel(relPath: string): string {
  const idx = relPath.lastIndexOf('/')
  return idx > 0 ? `${relPath.slice(0, idx)}/` : '工作区根目录'
}
function countHidden(item: FileShareItem): number {
  const opts = item.viewer_options
  if (!opts) return 0
  // 只统计「藏了内容」的项：`header_folded` 只是默认收起顶栏，不算隐藏信息；
  // `allow_download` 关掉算隐藏（访客拿不到文件本体）。
  return [opts.hide_owner, opts.hide_brand, opts.hide_name, opts.hide_meta, opts.hide_expiry,
    !opts.allow_download].filter(Boolean).length
}
function expiryText(item: FileShareItem): string {
  if (item.status === 'revoked') return '已作废'
  if (!item.expires_at) return item.status === 'expired' ? '已过期' : '永久有效'
  if (item.status === 'expired') return '已过期'
  return `${String(item.expires_at).slice(0, 10)} 失效`
}
</script>
