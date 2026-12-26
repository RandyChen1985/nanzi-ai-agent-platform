/**
 * 团队共享空间与目录级授权的 HTTP 层（Task 11）。
 *
 * 写法与 `WorkspaceManage.vue` 里已有的 `axios.get("/api/v1/chat/fs/...")` 一致：
 * 一次调用一个请求，路径直接写全，不再包一层通用 request 函数。这里用共享实例
 * `@/utils/axios`（就是 `WorkspaceManage.vue` 里那个 `axios`），而不是 npm 的
 * `axios` 默认实例——同源 Cookie、60s 超时、401 清理跳转、403/404 的统一提示都挂在
 * 共享实例的拦截器上。空间列表是页面首屏请求，登录过期或权限不足必须走同一套处置，
 * 绕开实例就得在每个调用点重写一遍。
 *
 * 端点对应 `app/api/v1/endpoints/fs_team.py`（挂在 `/api/v1/chat/fs` 前缀下）：
 * - `GET/POST  /api/v1/chat/fs/team-spaces`
 * - `PATCH     /api/v1/chat/fs/team-spaces/{id}`（改名 / 停用，owner 或平台管理员）
 * - `DELETE    /api/v1/chat/fs/team-spaces/{id}`（软删除：停用 + 目录移入 `.deleted/`）
 * - `GET/PUT   /api/v1/chat/fs/team-spaces/{id}/grants?rel_path=`
 * - `GET       /api/v1/chat/fs/team-spaces/{id}/effective?rel_path=`
 * - `GET       /api/v1/chat/fs/team-spaces/{id}/grant-candidates?q=`（授权对象候选）
 *
 * 响应统一是 `{code, message, data}`：信封只在**这一个文件**里拆掉，调用方拿到的永远
 * 是业务数据（列表为空就是 `[]`），不必在组件里写 `res.data.data.spaces`。4xx/5xx 仍由
 * axios 抛出，不在这里吞成空数组——「没权限」和「一个空间都没有」对用户是两件事。
 */
import axios from '@/utils/axios'
import type { StandardResponse } from './common'

/** 空间内权限只有两档；目录级的继承合成由后端 `effective_permission` 算完再下发。 */
export type TeamPermission = 'read' | 'write'

export interface TeamSpace {
  id: string
  /** 磁盘目录名，创建时冻结。展示用 `name`，拼路径进目录用 `slug`。 */
  slug: string
  name: string
  description?: string | null
  owner_user_id: number
  /** 所有者展示名；无主（0）或账号已删除时为 null，界面显示占位而不是 id。 */
  owner_user_name?: string | null
  /** 能否变更所有者（仅平台管理员）。所有者自己也不行。 */
  can_assign_owner?: boolean
  /**
   * 空间内是否存在**任意**可写位置。
   *
   * 与 `my_permission`（空间根的权限）不是一个口径：根上只读、但某个子目录可写是
   * 常见配置。判断「能不能往这个空间写」必须用本字段。
   */
  can_write?: boolean
  /**
   * 当前用户在该空间**根目录**的权限。
   *
   * 徽标文案只能读它：同一份列表里每行的可写性可能不同（按目录授权），
   * 别用 `is_owner` 或某个 `readonly` 布尔位反推。
   */
  /** 根上没有任何授权时为 null（后端不再回落成 read，避免把「没权限」显示成「只读」） */
  my_permission: TeamPermission | null
  /** 是否空间所有者：只用于展示归属，不等于内容可写。 */
  is_owner?: boolean
  /** 能否管理（owner 或平台管理员）：授权/改名/删除入口只认它。 */
  can_manage?: boolean
  member_count?: number
  /** 空间磁盘用量与文件数（不含回收站）。 */
  usage_bytes?: number
  file_count?: number
  /**
   * 0 = 停用，1 = 启用。
   *
   * 停用的空间对**成员**彻底不可见（列不出 / 搜不到 / 直接拼路径 403），但平台管理员
   * 仍会拿到条目——否则一次停用就让空间「人间蒸发」，管理员连重新启用的入口都没有。
   */
  status?: 0 | 1
  /**
   * 空间创建时间（ISO 字符串，老数据可能为空）。
   *
   * 树上每行用它渲染「多久前建的」；格式化成相对时间由 `utils/date.ts` 负责，
   * 这里保持后端原样，不做时区转换。
   */
  created_at?: string | null
}

/** 空间属性详情：归属 / 时间 / 统计 / 全空间授权汇总。 */
export interface SpaceOverviewGrant {
  target_type: 'user' | 'dept' | 'role'
  target_id: number
  /** 对象展示名；对象已删除时为 null，界面显示「已失效对象 #id」 */
  target_name?: string | null
  permission: TeamPermission
  /** 这条授权落在哪个目录（空串 = 空间根） */
  rel_path: string
  include_children: boolean
}

export interface SpaceOverviewStats {
  files: number
  dirs: number
  usage_bytes: number
  /** 授权对象数（按对象去重：同一个人授了 3 个目录只算 1） */
  grant_targets: number
  /** 扫到条目上限就停了，数字是下限不是准确值 */
  truncated: boolean
}

export interface SpaceOverview {
  id: string
  slug: string
  name: string
  description?: string | null
  status: number
  owner_user_id: number
  owner_user_name?: string | null
  /** ISO 字符串；老数据可能为空 */
  created_at?: string | null
  updated_at?: string | null
  stats: SpaceOverviewStats
  grants: SpaceOverviewGrant[]
}

export interface GrantItem {
  target_type: 'user' | 'dept' | 'role'
  target_id: number
  permission: TeamPermission
  /** 目录授权是否向子目录递归；单文件路径上后端会忽略它。 */
  include_children?: boolean
  /**
   * 回显名（人名 / 部门名 / 角色名），由后端批量解析后下发。
   *
   * 对象已被删除、或后端解析失败时为 `null`：前端退回「成员 #12」这种占位，
   * 不能把「查不到名字」渲染成空白行——那看起来像渲染故障而不是历史授权。
   */
  target_name?: string | null
}

export interface EffectiveEntry {
  target_type: 'user' | 'dept' | 'role'
  target_id: number
  permission: TeamPermission
  include_children?: boolean
  /** 授权所在的目录（相对空间根），用于「从上层继承」里点回上层。 */
  rel_path: string
  /** 相对**当前查看的路径**来自父目录：抽屉靠它把「显式」与「继承」分成两块。 */
  inherited: boolean
  /** 同 `GrantItem.target_name`：可读名，缺失时前端自己拼占位。 */
  target_name?: string | null
}

/**
 * 授权对象候选。
 *
 * 字段是后端刻意裁剪过的最小集（只有选中需要的名字）：不要在这里加邮箱、手机号之类，
 * 授权只需要「认出是谁」，不需要身份画像。
 */
export interface GrantCandidateUser {
  id: number
  /** 展示名（真名，没填真名的老账号回落账号名）。 */
  name: string
  user_name: string
  dept_name?: string | null
}

export interface GrantCandidateDept {
  id: number
  name: string
  /** 物化路径（`/1/2/`），用作完整层级的悬停提示。 */
  path: string
  /** 层级数，从 1 起：前端按 `depth - 1` 做缩进。 */
  depth: number
}

export interface GrantCandidateRole {
  id: number
  name: string
}

export interface GrantCandidates {
  users: GrantCandidateUser[]
  depts: GrantCandidateDept[]
  roles: GrantCandidateRole[]
}

export interface EffectivePreview {
  rel_path: string
  /** 没有任何来源时为 `null`（平台管理员能管授权，但不因此获得内容权限）。 */
  my_permission: TeamPermission | null
  chain: EffectiveEntry[]
}

export interface CreateTeamSpacePayload {
  name: string
  description?: string
  /** 不传则由后端按 `name` 生成；传了必须满足 `^[a-z0-9][a-z0-9-]{1,62}$`。 */
  slug?: string
}

export interface UpdateTeamSpacePayload {
  name?: string
  description?: string
  /**
   * 停用 / 启用（0 = 停用，1 = 启用）。
   *
   * 停用不等于删除：目录与授权都保留，重新启用后立即恢复；空间属性面板的
   * 「停用 / 启用」按钮走这个字段。
   */
  status?: 0 | 1
  /**
   * 指派空间所有者（仅平台管理员生效；0 = 置为无主）。
   *
   * 存在理由：所有者账号被删除后空间会置为无主，没有这个能力就只能改库救。
   */
  owner_user_id?: number
}

/** 删除结果：后端软删除后回显 id / slug，`deleted` 恒为真（失败会直接抛 4xx/5xx）。 */
export interface DeleteTeamSpaceResult {
  id: string
  slug: string
  deleted: boolean
}

/** 拆 `{code, message, data}` 信封。 */
function unwrap<T>(payload: StandardResponse<T>): T {
  return payload.data
}

/** 当前用户**有权限**的空间；没授权的不会出现在列表里，而不是显示成不可点。 */
export async function listTeamSpaces(): Promise<TeamSpace[]> {
  const res = await axios.get<StandardResponse<{ spaces: TeamSpace[] }>>(
    '/api/v1/chat/fs/team-spaces',
  )
  return unwrap(res.data).spaces ?? []
}

/** 建空间 = 建目录 + 写记录；owner 恒为当前用户，因此创建后立刻可读写。 */
export async function createTeamSpace(body: CreateTeamSpacePayload): Promise<TeamSpace> {
  const res = await axios.post<StandardResponse<TeamSpace>>(
    '/api/v1/chat/fs/team-spaces',
    body,
  )
  return unwrap(res.data)
}

export async function updateTeamSpace(id: string, body: UpdateTeamSpacePayload): Promise<void> {
  await axios.patch(`/api/v1/chat/fs/team-spaces/${encodeURIComponent(id)}`, body)
}

/**
 * 软删除空间：后端立刻停用（所有人不可见），目录移到 `data/team/.deleted/` 保留。
 *
 * 不是真删文件：确认框里必须把这个语义讲清楚，别让用户以为内容被销毁。
 */
export async function deleteTeamSpace(id: string): Promise<DeleteTeamSpaceResult> {
  const res = await axios.delete<StandardResponse<DeleteTeamSpaceResult>>(
    `/api/v1/chat/fs/team-spaces/${encodeURIComponent(id)}`,
  )
  return unwrap(res.data)
}

/** 读某个目录的授权名单（只读该路径一层，不含父目录继承）。 */
export async function listGrants(spaceId: string, relPath = ''): Promise<GrantItem[]> {
  const res = await axios.get<StandardResponse<{ rel_path: string; grants: GrantItem[] }>>(
    `/api/v1/chat/fs/team-spaces/${encodeURIComponent(spaceId)}/grants`,
    { params: { rel_path: relPath } },
  )
  return unwrap(res.data).grants ?? []
}

/**
 * 授权对象候选：成员（按 `q` 模糊搜）/ 部门（全量，带 `depth` 做缩进）/ 角色（全量）。
 *
 * 权限口径与授权 CRUD 一致（`_assert_space_admin`），所以**空间所有者**能直接用；
 * 这也是不能复用管理后台那三个接口的原因——那些要求菜单权限，普通所有者会 403。
 *
 * `q` 只过滤成员：部门与角色是组织树 / 角色表量级，全量下发让前端本地筛选更省事。
 */
export async function getGrantCandidates(spaceId: string, q = ''): Promise<GrantCandidates> {
  const res = await axios.get<StandardResponse<GrantCandidates>>(
    `/api/v1/chat/fs/team-spaces/${encodeURIComponent(spaceId)}/grant-candidates`,
    { params: { q } },
  )
  const data = unwrap(res.data)
  // 三个字段逐个兜底：某一类为空不能让整块候选区渲染崩掉
  return { users: data?.users ?? [], depts: data?.depts ?? [], roles: data?.roles ?? [] }
}

/**
 * 整体提交一个目录的授权集合：先删该目录旧记录再插入。
 *
 * 不做逐条增删：UI 上就是「这个目录的名单」，逐条会让「移除」和「没保存」两种状态在
 * 页面上分不清；整体提交天然幂等，重复点保存不会长出重复行。
 */
export async function saveGrants(
  spaceId: string,
  relPath: string,
  grants: GrantItem[],
): Promise<void> {
  await axios.put(`/api/v1/chat/fs/team-spaces/${encodeURIComponent(spaceId)}/grants`, {
    rel_path: relPath,
    grants,
  })
}

/**
 * 空间属性详情。
 *
 * 不缓存：用户点开这个面板往往正是为了确认「刚才那次授权生效了没」，
 * 给一份 60 秒前的快照只会让人怀疑系统。
 */
export async function fetchSpaceOverview(spaceId: string): Promise<SpaceOverview> {
  const res = await axios.get<StandardResponse<SpaceOverview>>(
    `/api/v1/chat/fs/team-spaces/${encodeURIComponent(spaceId)}/overview`,
  )
  return unwrap(res.data)
}

/** 某路径的生效权限 + 继承来源链：UI 用它解释「为什么我在这里能编辑 / 只能读」。 */
export async function fetchEffective(spaceId: string, relPath = ''): Promise<EffectivePreview> {
  const res = await axios.get<StandardResponse<EffectivePreview>>(
    `/api/v1/chat/fs/team-spaces/${encodeURIComponent(spaceId)}/effective`,
    { params: { rel_path: relPath } },
  )
  return unwrap(res.data)
}

/* ------------------------------------------------------------------ *
 * 团队文件的历史版本
 *
 * 覆盖写前会自动把旧内容留在 `<space>/.versions/`（后端 `fs_versions.py`）。
 * 没有读取入口的话这份副本等于不存在——出事时只能让运维进机器捞文件。
 *
 * 权限：列出/预览要读权限，回滚要写权限（回滚本身就是一次覆盖写，
 * 且后端会在回滚前把当前内容再备份一份，所以点错了还能退回来）。
 * ------------------------------------------------------------------ */

export interface FileVersion {
  /** 版本标识，预览/回滚时原样传回。 */
  version_id: string
  /** 备份时间戳，如 `20261204-153012`。 */
  stamp: string
  size: number
  mtime: number
  /** 最近一次覆盖前的版本（列表按新 → 旧排）。 */
  is_latest: boolean
}

export interface FileVersionList {
  path: string
  versions: FileVersion[]
}

export interface FileVersionPreview {
  path: string
  version_id: string
  size: number
  kind: 'text' | 'binary'
  content: string
}

export interface FileVersionRestoreResult {
  path: string
  version_id: string
  size: number
  /** 回滚前的当前内容被另存成的版本标识（可再回滚回去）。 */
  backup_of_previous: string | null
}

export async function listFileVersions(path: string): Promise<FileVersionList> {
  const res = await axios.get<StandardResponse<FileVersionList>>(
    '/api/v1/chat/fs/versions',
    { params: { path } },
  )
  return unwrap(res.data)
}

export async function previewFileVersion(
  path: string,
  versionId: string,
): Promise<FileVersionPreview> {
  const res = await axios.get<StandardResponse<FileVersionPreview>>(
    '/api/v1/chat/fs/versions/preview',
    { params: { path, version_id: versionId } },
  )
  return unwrap(res.data)
}

export async function restoreFileVersion(
  path: string,
  versionId: string,
): Promise<FileVersionRestoreResult> {
  const res = await axios.post<StandardResponse<FileVersionRestoreResult>>(
    '/api/v1/chat/fs/versions/restore',
    { path, version_id: versionId },
  )
  return unwrap(res.data)
}


/** 画布等「只有路径」的入口用：按绝对路径查当前用户的团队内容级权限。 */
export interface PathPermissionInfo {
  path: string
  is_team: boolean
  my_permission: TeamPermission | null
  team_space_id?: string | null
  team_rel_path?: string | null
}

export async function fetchPathPermission(path: string): Promise<PathPermissionInfo> {
  const res = await axios.get<StandardResponse<PathPermissionInfo>>(
    '/api/v1/chat/fs/path-permission',
    { params: { path } },
  )
  return unwrap(res.data)
}
