/**
 * 「授权根汇总」里那条**团队根**（`<data>/team`）的识别判据。
 *
 * 背景：`get_allowed_fs_roots()` 为了让文件选择器 / 聊天抽屉能选到团队文件，会把
 * 团队根追加进可访问根集合（规格 §7「虚拟根追加团队可读根」）。于是虚拟根列表里
 * 会多出一条名叫 `team` 的目录——对它来说：
 *
 * - `team` 是**内部名**，用户不该看到；
 * - 它拿不到 `ref`（ref 语法里没有 `team` 单独一层，只有 `team/<space_id>`），
 *   所以 `build_ref()` 对它返回 null；
 * - 点进去是一串 slug（空间磁盘目录名），既不可读也不该出现在界面上。
 *
 * 两个消费者（`@` 文件选择器、聊天抽屉的「我的空间」列表）都要把它**从列表里摘掉**，
 * 再各自换成「团队空间」入口（选择器换成命名入口行，抽屉换成 tab）。判据必须只有
 * 一份：两处各写一份，迟早在「只认名字」还是「还要看 ref」上分叉，把真实的 `team`
 * 目录误伤成内部根。
 */

/** 判据只需要这几个字段；条目结构不同（选择器 / 抽屉）时也都能传进来。 */
export interface TeamRootLikeItem {
  path?: string
  is_dir?: boolean
  /** 后端下发的资源标识；团队根表达不出来，恒为空。 */
  ref?: string | null
}

/**
 * 是否是虚拟根里那条「团队根」。
 *
 * 三个条件同时成立才算：
 * 1. 目录；
 * 2. 没有 `ref`（真实目录都能表达成 `mine/...` / `pub/...` / `team/<id>/...`；
 *    只有团队根这类「根汇总容器」表达不出来）；
 * 3. basename 是 `team`。
 *
 * 只看名字会在真有 `team` 目录的工作区里误伤——那正是第 2 条存在的理由。
 */
export function isTeamRootEntry(item: TeamRootLikeItem | null | undefined): boolean {
  if (!item || !item.is_dir) return false
  if (item.ref) return false
  const path = String(item.path || '').replace(/[\\/]+$/, '')
  if (!path) return false
  return path.split(/[\\/]/).pop() === 'team'
}
