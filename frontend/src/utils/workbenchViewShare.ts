export function workbenchShareTargetTypeLabel(type: string): string {
  if (type === "department") return "部门"
  if (type === "role") return "角色"
  return "指定人"
}

export function workbenchShareStatusLabel(status: string): string {
  if (status === "PENDING") return "待接受"
  if (status === "ACCEPTED") return "已保存"
  return status || "未知状态"
}

/**
 * 与后端 `unique_shared_view_name` 保持同一套同名规则：
 * 去空白、截断 32 字、忽略大小写，同名时依次使用 " 2"、" 3"。
 */
export function uniqueSharedViewName(
  requestedName: string | null | undefined,
  existingNames: readonly string[],
): string {
  const clean = (requestedName || "").trim().slice(0, 32)
  const base = clean || "分享的视图"
  const existing = new Set(
    existingNames
      .map((name) => (name || "").trim().toLowerCase())
      .filter(Boolean),
  )
  if (!existing.has(base.toLowerCase())) return base
  for (let index = 2; index <= 999; index += 1) {
    const suffix = ` ${index}`
    const prefix = base.slice(0, Math.max(1, 32 - suffix.length)).trimEnd()
    const candidate = `${prefix}${suffix}`
    if (!existing.has(candidate.toLowerCase())) return candidate
  }
  return `${base.slice(0, 27)} 1000`
}
