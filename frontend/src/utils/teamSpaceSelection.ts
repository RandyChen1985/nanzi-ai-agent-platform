/**
 * 团队空间行的选中态判定。
 *
 * 这里出过一次线上 bug：两个团队空间同时高亮。原因是拿「当前空间的根路径」去和每一行
 * 比前缀——那个值只有一份，对每一行都成立，于是整列一起亮。
 *
 * 结论写在类型里：**路径只能区分「在根上 / 在子目录里」，不能用来判断「是不是这个空间」**。
 * 后者必须由 `activeSpaceId` 决定（`isCurrentSpace`），先过门再比路径。
 */

export type TeamSpaceSelection = 'root' | 'ancestor' | 'none'

function trimTrailingSlash(value: string | null | undefined): string {
  return String(value || '').replace(/\/+$/, '')
}

/**
 * @param isCurrentSpace 这一行是否就是当前所在的空间（来自 `activeSpaceId`，不要用路径推）
 * @param spaceRootPath  当前空间的根绝对路径（全局只有一份，因此只对当前空间有意义）
 * @param currentPath    当前浏览的绝对路径
 */
export function resolveSpaceSelection(
  isCurrentSpace: boolean,
  spaceRootPath: string | null | undefined,
  currentPath: string | null | undefined,
): TeamSpaceSelection {
  if (!isCurrentSpace) return 'none'

  const root = trimTrailingSlash(spaceRootPath)
  const current = trimTrailingSlash(currentPath)

  // 拿不到路径（旧调用方只传 id，或首屏数据未就绪）：只知道「是这个空间」，
  // 无法细分根/子目录，按根处理——行为与改造前一致，且不会误亮别的行。
  if (!root || !current) return 'root'

  if (current === root) return 'root'
  // 用 `${root}/` 前缀而不是裸 startsWith：否则 `/team/开发部2` 会被判成
  // `/team/开发部` 的子目录。
  if (current.startsWith(`${root}/`)) return 'ancestor'

  // 是当前空间，但路径不在它的根之下——数据不一致（例如用户刚删掉该目录、
  // 或 id 与路径来自两次请求）。保守地按「在根上」处理，避免整棵树没有任何选中项。
  return 'root'
}
