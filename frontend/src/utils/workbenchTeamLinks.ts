/**
 * 团队最近更新卡里的文件链接。
 *
 * 工作空间页的 `?ref=` 只接受目录（`/fs/list` 对文件返回 400）。因此先落到
 * 父子目录，再用 `open_file` 精确指向该文件；`WorkspaceManage` 读完目录后
 * 用这个标识找到条目并直接打开预览。
 */
export function teamFileParentRef(ref: string): string {
  const value = String(ref || "").trim()
  const index = value.lastIndexOf("/")
  return index > 0 ? value.slice(0, index) : value
}

export function buildWorkbenchTeamFileUrl(ref: string): string {
  const fileRef = String(ref || "").trim()
  if (!fileRef) return ""
  const parentRef = teamFileParentRef(fileRef)
  return `/dashboard/workspace?ref=${encodeURIComponent(parentRef)}&open_file=${encodeURIComponent(fileRef)}`
}

export function findWorkbenchTeamFile<
  T extends { name: string; ref?: string | null; is_dir?: boolean },
>(items: T[], openFileRef: string): T | undefined {
  const fileName = openFileRef.split("/").pop() || ""
  return items.find(
    (entry) => entry.is_dir !== true && (entry.ref === openFileRef || entry.name === fileName),
  )
}
