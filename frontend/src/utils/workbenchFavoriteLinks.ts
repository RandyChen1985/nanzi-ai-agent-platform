import type { WorkbenchQuickLinkItem } from "../types/workbench"

export interface FavoriteQuickLinkMergeResult {
  links: WorkbenchQuickLinkItem[]
  addedCount: number
  duplicateCount: number
  overflowCount: number
}

/**
 * 把「我的收藏」转成的快捷入口合并进已有 quick_links。
 *
 * 只按 URL 去重，不修改传入的数组；先到先得，超过上限的候选只记数不加入。
 */
export function mergeFavoritesIntoQuickLinks(
  existing: WorkbenchQuickLinkItem[],
  incoming: WorkbenchQuickLinkItem[],
  maxItems = 24,
): FavoriteQuickLinkMergeResult {
  const links = Array.isArray(existing)
    ? existing.map((item) => ({ ...item }))
    : []
  const parsedMax = Number(maxItems)
  const capacity = Number.isFinite(parsedMax) ? Math.max(0, Math.floor(parsedMax)) : 24
  const seenUrls = new Set<string>()
  for (const item of links) {
    const url = String(item?.url || "").trim()
    if (url) seenUrls.add(url)
  }

  let addedCount = 0
  let duplicateCount = 0
  let overflowCount = 0
  for (const candidate of Array.isArray(incoming) ? incoming : []) {
    const name = String(candidate?.name || "").trim()
    const url = String(candidate?.url || "").trim()
    if (!name || !url) continue
    if (seenUrls.has(url)) {
      duplicateCount += 1
      continue
    }
    if (links.length >= capacity) {
      overflowCount += 1
      continue
    }
    seenUrls.add(url)
    links.push({ ...candidate, name, url })
    addedCount += 1
  }

  return { links, addedCount, duplicateCount, overflowCount }
}
