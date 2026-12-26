import type { WorkspaceActionIconName } from './workspaceActionIcons'

/**
 * 工作区行操作菜单项构造 —— 刻意保持零运行时依赖。
 *
 * 行内 ⋮ 与右键菜单共用本函数，保证两个入口的条目、顺序、禁用态完全一致
 * （此前行内是四个平铺按钮、右键是模板里的硬编码分支，能力并不相同：
 * 移动端没有右键，就等于没有重命名/删除）。
 *
 * 放在零依赖模块里，是为了能被 `node --experimental-strip-types` 直接加载，
 * 对「公共只读 / 管理员 / 系统保护目录 / 回收站」这些分支组合做真实行为断言
 * （见 tests/frontend/workspace_action_entries.mjs）。
 */

export type WorkspaceActionKey =
  | 'header'
  | 'open-dir'
  | 'preview'
  | 'download'
  | 'file-versions'
  | 'share'
  | 'copy-and-share'
  | 'copy-to-team-space'
  | 'extract'
  | 'copy-path'
  | 'mount'
  | 'rename'
  | 'delete'
  | 'restore'
  | 'purge'
  | 'empty-trash'
  | 'create-file'
  | 'create-dir'
  | 'upload'

export type WorkspaceMenuScene =
  | 'regular-item'
  | 'public-item'
  | 'trash-item'
  | 'trash-root'
  | 'empty-area'

export interface WorkspaceActionTarget {
  name: string
  path: string
  isDir: boolean
  isPreviewable?: boolean
}

export interface WorkspaceMenuContext {
  scene: WorkspaceMenuScene
  target?: WorkspaceActionTarget
  isAdminScope?: boolean
  /**
   * 本人私有工作区根。
   *
   * 管理员的范围是 `admin_all`，能浏览任何人的目录，但「能看」不等于「能分享」：
   * 分享链接在 public_router 上公开可读、access_mode 还能选 public 免密码，
   * 后端因此把分享收紧成 owner 严格相等。场景判定要拿它区分「我的」与「别人的」。
   */
  userWorkspaceRoot?: string | null
  /** 系统保护目录（docs / skills / branding / agent_workspaces）不可重命名或删除。 */
  isSystemProtected?: boolean
  /** 当前条目是否可管理（用户工作区根目录本身不可重命名/删除）。缺省视为可管理。 */
  canManage?: boolean
  canCreateHere?: boolean
  /** 团队空间条目所属的空间 id；团队文件 / 目录的分享按下面的 myPermission 判定。 */
  teamSpaceId?: string | null
  /** 显式标明该条目属于团队空间（停用空间或管理员未授权空间时不能靠清空 myPermission 抹掉团队身份）。 */
  isTeamEntry?: boolean
  /**
   * 当前用户对该团队条目的**内容级**权限：read / write / null（仅可进入的祖先目录）。
   * 只读成员也可以分享链接（2026-12-26 起）：创建与每次访客访问都会按分享人当前
   * 读权限复核，撤权即失效。
   */
  myPermission?: string | null
  /** 宿主显式禁用分享（如团队空间已停用 / 团队空间根 / 无法确定身份），不影响团队条目识别。 */
  shareDisabled?: boolean
  /** 宿主显式禁用分享时的自定义提示文案。 */
  shareDisabledHint?: string
  /**
   * 当前用户是否至少有一个**可写**团队空间。
   *
   * 「复制到团队空间」只在个人工作区的条目上出现，且必须真有地方可写——
   * 一个空间都没有时摆一个点了只会提示「没有可写的空间」的入口是噪音。
   */
  hasWritableTeamSpace?: boolean
}

export interface WorkspaceActionEntry {
  key: WorkspaceActionKey
  label: string
  /**
   * 语义图标名（见 `@/utils/workspaceActionIcons`），由 `<WorkspaceActionIcon>` 渲染成 SVG。
   *
   * 不再是 emoji 字符：emoji 不跟随 `currentColor`，危险项（删除）没法连图标一起变红；
   * 各系统字形也各不相同。
   */
  icon: WorkspaceActionIconName
  disabled?: boolean
  /** 禁用原因，渲染为 title，避免「灰了但不知道为什么」。 */
  disabledHint?: string
  danger?: boolean
  separatorBefore?: boolean
}

type EntryExtras = Omit<WorkspaceActionEntry, 'key' | 'label' | 'icon'>

function entry(
  key: WorkspaceActionKey,
  label: string,
  icon: WorkspaceActionIconName,
  extras: EntryExtras = {},
): WorkspaceActionEntry {
  return { key, label, icon, ...extras }
}

/**
 * 路径比较用的归一化：统一分隔符、去掉尾部斜杠。
 *
 * 与抽屉里的历史内联实现保持一致（`\` → `/`，尾斜杠去掉），
 * 抽到这里是为了让抽屉与管理页共用同一份口径。
 */
export function normalizeComparablePath(path: string): string {
  return String(path || '').replace(/\\/g, '/').replace(/\/+$/, '')
}

/** 判断路径是否落在某个根目录（含根本身）下。 */
export function isPathUnderRoot(path: string, root: string): boolean {
  const target = normalizeComparablePath(path)
  const base = normalizeComparablePath(root)
  if (!target || !base) return false
  return target === base || target.startsWith(`${base}/`)
}

/**
 * 条目是否落在本人工作区根下——只有这种文件才允许分享。
 *
 * 判不出来（没有本人工作区根）时返回 true：宁可让后端拒绝，也不能凭空
 * 禁掉用户分享自己的文件。
 */
export function canShareOwnedItem(
  target: { path?: string } | null | undefined,
  userWorkspaceRoot?: string | null,
): boolean {
  if (!target?.path) return false
  if (!normalizeComparablePath(userWorkspaceRoot || '')) return true
  return isPathUnderRoot(target.path, userWorkspaceRoot || '')
}

export interface WorkspacePublicityItem {
  path?: string
  is_public?: boolean
  is_user_workspace?: boolean
}

/**
 * 条目是否属于「公共目录」（平台只读资源，如 docs / skills / branding）。
 *
 * 这是「管理员删它 = 永久删除、不进任何人回收站」的唯一判定来源，
 * 抽屉的菜单/确认框与管理页的确认框都必须走这里。
 * 后端下发的 `is_public` 优先；字段缺失时才按「是否在本人工作区根内」兜底，
 * 判不出来一律返回 false —— 宁可提示「移入回收站」，也不能凭空宣称永久删除。
 */
export function isPublicWorkspaceItem(
  item: WorkspacePublicityItem | null | undefined,
  userWorkspaceRoot?: string | null,
): boolean {
  if (!item) return false
  // 用户工作区容器本身：别人的私有目录不是公共资源
  if (item.is_user_workspace) return false
  if (typeof item.is_public === 'boolean') return item.is_public
  if (!item.path) return false
  // 拿不到本人工作区根就无法判断「是不是我的」，此时不下「公共」结论
  if (!normalizeComparablePath(userWorkspaceRoot || '')) return false
  return !isPathUnderRoot(item.path, userWorkspaceRoot || '')
}

/** 一条文件记录里与本模块判定相关的字段（抽屉与管理页的条目结构都满足）。 */
export interface WorkspaceItemLike {
  path?: string
  name?: string
  is_dir?: boolean
  is_public?: boolean
  is_user_workspace?: boolean
  /** 团队空间条目所属的空间 id；非团队路径为空。 */
  team_space_id?: string | null
  /** 团队条目的内容级权限：read / write / null（仅可进入）。 */
  my_permission?: string | null
}

export interface WorkspaceItemMenuInput {
  item: WorkspaceItemLike
  /** 已解析好的展示名（列表返回的 name 与展示名不一定相同，交给调用方解析）。 */
  target: WorkspaceActionTarget
  /** 本人私有工作区根，用于在 `is_public` 缺失时兜底判定公共性。 */
  userWorkspaceRoot?: string | null
  isAdminScope?: boolean
  /** 回收站条目（在 .trash 下，但不是 .trash 本身）。 */
  inTrash?: boolean
  /** 回收站根目录本身。 */
  isTrashRoot?: boolean
  /** 系统保护目录（docs / skills / branding / agent_workspaces 等），由调用方判定。 */
  isSystemProtected?: boolean
  /** 该条目是否可管理（用户工作区根目录本身不可重命名/删除），缺省视为可管理。 */
  canManage?: boolean
  /** 团队空间条目所属的空间 id。 */
  teamSpaceId?: string | null
  /** 显式标明该条目属于团队空间（不依赖 myPermission 非空）。 */
  isTeamEntry?: boolean
  /** 团队条目的 my_permission（缺省时退回 item.my_permission）。 */
  myPermission?: string | null
  /** 宿主显式禁用分享（如停用空间 / 空间根），保留团队条目其余菜单语义。 */
  shareDisabled?: boolean
  /** 宿主显式禁用分享时的提示文案。 */
  shareDisabledHint?: string
  /** 是否至少有一个可写团队空间：决定个人条目上是否出现「复制到团队空间」。 */
  hasWritableTeamSpace?: boolean
}

/**
 * 条目 → 菜单场景。
 *
 * 抽屉（⋮ / 右键 / 批量）与独立页行操作共用这一份判定，避免「同一个公共目录
 * 在抽屉里是只读、在管理页却能点删除」这类分叉。判定顺序有含义：
 * 回收站优先（.trash 里的路径不在任何「公共目录」语义内），其后才是公共性。
 */
export function buildWorkspaceItemMenuContext(input: WorkspaceItemMenuInput): WorkspaceMenuContext {
  const { item, target } = input
  const userWorkspaceRoot = input.userWorkspaceRoot
  if (input.isTrashRoot) return { scene: 'trash-root', target, userWorkspaceRoot }
  if (input.inTrash) return { scene: 'trash-item', target, userWorkspaceRoot }
  if (isPublicWorkspaceItem(item, input.userWorkspaceRoot)) {
    return {
      scene: 'public-item',
      target,
      userWorkspaceRoot,
      isAdminScope: !!input.isAdminScope,
      isSystemProtected: !!input.isSystemProtected,
    }
  }
  const teamSpaceId = input.teamSpaceId !== undefined ? input.teamSpaceId : (item.team_space_id ?? null)
  const myPermission = input.myPermission !== undefined ? input.myPermission : (item.my_permission ?? null)
  return {
    scene: 'regular-item',
    target,
    userWorkspaceRoot,
    canManage: input.canManage !== false,
    teamSpaceId,
    isTeamEntry: input.isTeamEntry !== undefined
      ? input.isTeamEntry
      : (!!teamSpaceId || item.my_permission != null || myPermission != null),
    myPermission,
    shareDisabled: !!input.shareDisabled,
    shareDisabledHint: input.shareDisabledHint,
    hasWritableTeamSpace: !!input.hasWritableTeamSpace,
  }
}

function mountEntry(isDir: boolean): WorkspaceActionEntry {
  return isDir
    ? entry('mount', '挂载文件夹到会话', 'mount')
    : entry('mount', '挂载文件到会话', 'mount')
}

function previewEntry(target: WorkspaceActionTarget): WorkspaceActionEntry {
  const disabled = target.isPreviewable === false
  return entry('preview', '画布打开预览', 'preview', {
    disabled,
    disabledHint: disabled ? '该格式不支持预览' : undefined,
  })
}

/** 服务端能解的格式，必须与 app/services/workspace_archive.py 的白名单一致。 */
const EXTRACTABLE_SUFFIXES = ['.tar.gz', '.tgz', '.tar', '.zip']
/** 认识但解不了的格式：保留入口、置灰并说明，而不是凭空消失。 */
const UNSUPPORTED_ARCHIVE_SUFFIXES = ['.rar', '.7z']

export function isExtractableArchive(name: string): boolean {
  const lower = String(name || '').toLowerCase()
  return EXTRACTABLE_SUFFIXES.some((suffix) => lower.endsWith(suffix))
}

export function isUnsupportedArchive(name: string): boolean {
  const lower = String(name || '').toLowerCase()
  return UNSUPPORTED_ARCHIVE_SUFFIXES.some((suffix) => lower.endsWith(suffix))
}

function extractEntry(target: WorkspaceActionTarget): WorkspaceActionEntry | null {
  if (isExtractableArchive(target.name)) {
    return entry('extract', '解压到…', 'extract')
  }
  if (isUnsupportedArchive(target.name)) {
    return entry('extract', '解压到…', 'extract', {
      disabled: true,
      disabledHint: '暂不支持 rar / 7z，请先转成 zip',
    })
  }
  return null
}

export function buildWorkspaceActionEntries(ctx: WorkspaceMenuContext): WorkspaceActionEntry[] {
  const { scene, target } = ctx

  if (scene === 'empty-area') {
    if (!ctx.canCreateHere) return []
    return [
      entry('create-file', '新建文件', 'create-file'),
      entry('create-dir', '新建文件夹', 'create-dir'),
      entry('upload', '上传到此目录', 'upload'),
    ]
  }

  if (!target) return []

  const isDir = !!target.isDir

  if (scene === 'trash-root') {
    return [
      entry('open-dir', '打开', 'open-dir'),
      entry('empty-trash', '清空回收站', 'empty-trash', { danger: true }),
    ]
  }

  if (scene === 'trash-item') {
    const entries = [
      entry('restore', '恢复', 'restore'),
      entry('purge', '永久删除', 'purge', { danger: true }),
    ]
    // 与既有模板一致：不可预览的回收站文件不显示预览项，而不是置灰。
    if (!isDir && target.isPreviewable !== false) {
      entries.push(entry('preview', '画布打开预览', 'preview'))
    }
    entries.push(entry('copy-path', '复制路径', 'copy-path'))
    return entries
  }

  if (scene === 'public-item') {
    const isAdminScope = !!ctx.isAdminScope
    const entries: WorkspaceActionEntry[] = [
      entry(
        'header',
        isAdminScope ? '公共目录（管理员）' : '公共只读资源',
        isAdminScope ? 'public-admin' : 'public-readonly',
      ),
    ]
    if (isDir) {
      entries.push(entry('open-dir', '打开目录', 'open-dir'))
    } else {
      entries.push(previewEntry(target))
      entries.push(entry('download', '下载文件', 'download'))
      // 公共目录只读，且不在分享支持的路径范围内（分享记录按工作区内的相对路径定位文件），
      // 直接「分享文件」会在填完密码和有效期之后才报「文件不在工作区目录内」。
      // 改成「复制并分享」：先落到本人工作区，再对副本分享，一步可达。
      entries.push(entry('copy-and-share', '复制并分享', 'copy-and-share'))
      // 公共目录只读的是「源」，解压目标另行选择，普通用户也能解到自己的目录
      const extract = extractEntry(target)
      if (extract) entries.push(extract)
    }
    entries.push(mountEntry(isDir))
    entries.push(entry('copy-path', '复制路径', 'copy-path'))

    if (isAdminScope && !ctx.isSystemProtected) {
      entries.push(entry('rename', '重命名', 'rename', { separatorBefore: true }))
      // 表单上写「永久删除」，派发的却是 delete：公共目录不属于任何人的回收站，
      // 后端 /fs/delete-entry 对 admin + 公共路径直接 rmtree/remove（trashed_path 为空）。
      // 不能派发 purge —— /fs/purge-entry 只接受回收站内路径，会 403「只能操作回收站内的文件或文件夹」。
      // 抽屉侧据 is_public 切换确认文案，这里只需保证走对接口。
      entries.push(entry('delete', '永久删除', 'delete', { danger: true }))
    }
    return entries
  }

  // regular-item：用户自己的文件/目录
  const canManage = ctx.canManage !== false
  const manageEntries = canManage
    ? [
        entry('rename', '重命名', 'rename', { separatorBefore: true }),
        entry('delete', '删除', 'delete', { danger: true }),
      ]
    : []

  // 管理员浏览未授权团队空间时 team_space_id/ref 可能为空，但 my_permission 仍有值
  //（team_path_permission 对 admin 直接给 write）；宿主也可显式传 isTeamEntry。
  const isTeamScoped = !!ctx.isTeamEntry || !!ctx.teamSpaceId || ctx.myPermission != null
  const isPersonalWorkspaceRoot =
    isDir && !isTeamScoped && !!ctx.userWorkspaceRoot
    && normalizeComparablePath(target.path) === normalizeComparablePath(ctx.userWorkspaceRoot)

  // 个人工作区 → 团队空间：文件与目录都给（整目录共享是常见诉求）。
  // 只在个人条目上出现：团队条目本身已有「复制到我的目录」走反方向。
  const teamCopyEntry = ctx.hasWritableTeamSpace && !isTeamScoped
    ? [entry('copy-to-team-space', '复制到团队空间', 'copy-to-team-space')]
    : []

  // 个人条目：所有者才能分享；团队条目：内容级 read / write 即可（只读成员也能分享）。
  // 「可进入」的祖先目录 my_permission 为 null，不能拿来分享。
  // 工作区根目录本身后端不允许分享（split_workspace_path 要求有子路径），这里前置置灰。
  let shareable = isTeamScoped
    ? ctx.myPermission === 'read' || ctx.myPermission === 'write'
    : canShareOwnedItem(target, ctx.userWorkspaceRoot) && !isPersonalWorkspaceRoot
  let shareDisabledHint = isTeamScoped
    ? `需要该${isDir ? '目录' : '文件'}的读权限，才能分享`
    : `只能分享本人工作区的${isDir ? '目录' : '文件'}；要分享他人或公共内容，先复制到我的工作区`
  if (isPersonalWorkspaceRoot) {
    shareable = false
    shareDisabledHint = '工作区根目录不支持分享，请进入子目录后再分享'
  }
  if (ctx.shareDisabled) {
    shareable = false
    shareDisabledHint = ctx.shareDisabledHint || (
      isTeamScoped
        ? `当前团队${isDir ? '目录' : '文件'}不可分享（空间已停用或不支持分享根目录）`
        : shareDisabledHint
    )
  }

  if (isDir) {
    return [
      entry('open-dir', '打开目录', 'open-dir'),
      entry('copy-path', '复制路径', 'copy-path'),
      shareable
        ? entry('share', '分享目录', 'share')
        : entry('share', '分享目录', 'share', { disabled: true, disabledHint: shareDisabledHint }),
      ...teamCopyEntry,
      mountEntry(isDir),
      ...manageEntries,
    ]
  }

  // 管理员浏览他人工作区时也走 regular-item（`is_public_fs_path` 只认公共目录，
  // 别人的私有目录一律 false），所以分享权限必须在这里再判一次归属——
  // 否则菜单可点、点完才收到「只能分享本人工作区的文件」。
  const fileEntries: WorkspaceActionEntry[] = [
    previewEntry(target),
    entry('download', '下载文件', 'download'),
    // 历史版本只对团队空间文件有意义：覆盖写前平台会把旧内容留在 `.versions/`，
    // 私有工作区没有这套机制（后端会返回 400），所以不在那里显示一个点了必失败的入口。
    ...(isTeamScoped
      ? [entry('file-versions', '历史版本', 'file-versions')]
      : []),
    // 分享紧跟下载：都属于「把这份文件交给别人」，挨着放才顺手
    shareable
      ? entry('share', '分享文件', 'share')
      : entry('share', '分享文件', 'share', {
          disabled: true,
          disabledHint: shareDisabledHint,
        }),
  ]
  const extract = extractEntry(target)
  if (extract) fileEntries.push(extract)
  fileEntries.push(
    ...teamCopyEntry,
    entry('copy-path', '复制路径', 'copy-path'),
    mountEntry(isDir),
    ...manageEntries,
  )
  return fileEntries
}
