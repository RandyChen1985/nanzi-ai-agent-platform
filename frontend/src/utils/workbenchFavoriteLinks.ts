import type { WorkbenchQuickLinkItem } from "../types/workbench"

export interface FavoriteQuickLinkMergeResult {
  links: WorkbenchQuickLinkItem[]
  addedCount: number
  duplicateCount: number
  overflowCount: number
}

const CONTROL_CHAR_RE = /[\u0000-\u001f\u007f]/
const MAX_QUICK_LINK_URL_LENGTH = 2048

function isAllowedInternalQuickLinkPath(path: string): boolean {
  return (
    path === "/dashboard" ||
    path.startsWith("/dashboard/") ||
    path.startsWith("/s/") ||
    path.startsWith("/share/")
  )
}

/**
 * 校验工作台快捷链接 URL 的协议与路径安全性：
 * - 拒绝控制字符、反斜杠、协议相对路径（//...）、javascript:/data: 等危险协议；
 * - 仅允许合法的 http(s):// 外链，或单斜杠站内路径（/dashboard/...、/s/...、/share/...）且不含 .. 路径段；
 * - 站内路径在未解码与解码后均须满足前缀白名单，防止 /%73/abc 等编码绕过。
 */
export function isSafeWorkbenchQuickLinkUrl(raw: unknown): boolean {
  if (typeof raw !== "string") return false
  const url = raw.trim()
  if (!url || url.length > MAX_QUICK_LINK_URL_LENGTH) return false
  if (CONTROL_CHAR_RE.test(url)) return false
  if (url.startsWith("//")) return false

  if (url.startsWith("/")) {
    const withoutHash = url.split("#", 1)[0] || ""
    const pathPart = withoutHash.split("?", 1)[0] || ""
    if (pathPart.includes("\\")) return false
    if (pathPart.split("/").some((segment) => segment === "..")) return false
    if (!isAllowedInternalQuickLinkPath(pathPart)) return false
    let decoded: string
    try {
      decoded = decodeURIComponent(pathPart)
    } catch {
      return false
    }
    if (CONTROL_CHAR_RE.test(decoded) || decoded.includes("\\")) return false
    if (decoded.split("/").some((segment) => segment === "..")) return false
    return isAllowedInternalQuickLinkPath(decoded)
  }

  if (!/^https?:\/\//i.test(url)) return false
  try {
    const parsed = new URL(url)
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.hostname)
  } catch {
    return false
  }
}

/**
 * 把「我的收藏」转成的快捷入口合并进已有 quick_links。
 *
 * 只按 URL 去重，不修改传入的数组；先到先得，超过上限的候选只记数不加入，
 * 并过滤掉非法协议或不安全的链接地址。
 */
export function mergeFavoritesIntoQuickLinks(
  existing: WorkbenchQuickLinkItem[],
  incoming: WorkbenchQuickLinkItem[],
  maxItems = 24,
): FavoriteQuickLinkMergeResult {
  const links = Array.isArray(existing)
    ? existing
        .filter((item) => isSafeWorkbenchQuickLinkUrl(item?.url))
        .map((item) => ({ ...item, url: String(item.url).trim() }))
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
    if (!name || !url || !isSafeWorkbenchQuickLinkUrl(url)) continue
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
