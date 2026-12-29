import type { WorkbenchQuickLinkItem } from "../types/workbench"

export interface FavoriteQuickLinkMergeResult {
  links: WorkbenchQuickLinkItem[]
  addedCount: number
  duplicateCount: number
  overflowCount: number
}

const CONTROL_CHAR_RE = /[\u0000-\u001f\u007f]/
const MAX_QUICK_LINK_URL_LENGTH = 2048

function decodePercentSequencesLenient(input: string): string {
  return input.replace(/(?:%[0-9a-fA-F]{2})+/g, (seq) => {
    try {
      return decodeURIComponent(seq)
    } catch {
      return seq.replace(/%[0-7][0-9a-fA-F]/g, (asciiHex) =>
        String.fromCharCode(parseInt(asciiHex.slice(1), 16)),
      )
    }
  })
}

function decodePathUpToThreeTimes(pathPart: string): string | null {
  let current = String(pathPart || "")
  for (let round = 0; round < 3; round += 1) {
    let decoded: string
    try {
      decoded = decodeURIComponent(current)
    } catch {
      if (round === 0) return null
      decoded = decodePercentSequencesLenient(current)
    }
    if (CONTROL_CHAR_RE.test(decoded) || decoded.includes("\\")) return null
    if (decoded.split("/").some((segment) => segment === "..")) return null
    if (decoded === current) return decoded
    current = decoded
  }
  return current
}

function hasRawAuthorityAtSign(rawUrl: string): boolean {
  const trimmed = String(rawUrl || "").trim()
  if (!/^https?:\/\//i.test(trimmed)) return false
  const afterScheme = trimmed.replace(/^https?:\/\//i, "")
  const rawAuthority = afterScheme.split(/[/?#]/, 1)[0] || ""
  return rawAuthority.includes("@")
}

function hasNonEmptyShareId(path: string): boolean {
  for (const prefix of ["/s/", "/share/"]) {
    if (!path.startsWith(prefix)) continue
    const rest = path.slice(prefix.length)
    const segments = rest.split("/").filter((seg) => seg && seg !== ".")
    if (segments.length > 0) return true
  }
  return false
}

function isAllowedInternalQuickLinkPath(path: string): boolean {
  return (
    path === "/dashboard" ||
    path.startsWith("/dashboard/") ||
    hasNonEmptyShareId(path)
  )
}

/**
 * 校验工作台快捷链接 URL 的协议与路径安全性：
 * - 拒绝控制字符、反斜杠、协议相对路径（//...）、javascript:/data: 等危险协议；
 * - 仅允许合法的 http(s):// 外链，或单斜杠站内路径（/dashboard/...、/s/<id>、/share/<id>）且不含 .. 路径段；
 * - 站内路径经最多 3 轮 percent-decoding 后仍须满足白名单与路径安全约束，防止双重/三重编码绕过。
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
    const decoded = decodePathUpToThreeTimes(pathPart)
    if (!decoded) return false
    return isAllowedInternalQuickLinkPath(decoded)
  }

  if (!/^https?:\/\//i.test(url)) return false
  if (hasRawAuthorityAtSign(url)) return false
  try {
    const parsed = new URL(url)
    if (parsed.username || parsed.password) return false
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
