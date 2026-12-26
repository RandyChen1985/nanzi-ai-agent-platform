/**
 * 工作台嵌入网页 / 快捷链接使用的路径安全判定。
 *
 * 浏览器会把 `\` 当作 `/`，并规范化 `..` 路径段：`/s/../dashboard/workbench`
 * 最终会真的加载 `/dashboard/workbench`。所以不能只看字符串前缀，必须先把
 * 路径解码（含 `%2e%2e`）并拒绝父级路径段。
 */
export function hasUnsafeUrlPath(raw: string): boolean {
  const trimmed = String(raw || "").trim()
  if (!trimmed) return false
  const withoutHash = trimmed.split("#", 1)[0] || ""
  const pathPart = withoutHash.split("?", 1)[0] || ""
  let decoded: string
  try {
    decoded = decodeURIComponent(pathPart)
  } catch {
    return true
  }
  if (decoded.includes("\\")) return true
  return decoded.split("/").some((segment) => segment === "..")
}

/** 仅判断是否落在本站 /s/ 或 /share/ 分享路径内（必须传入当前 origin）。 */
export function isInternalShareUrl(raw: string, origin: string): boolean {
  const trimmed = String(raw || "").trim()
  if (!trimmed || hasUnsafeUrlPath(trimmed)) return false
  try {
    const currentOrigin = new URL(origin).origin
    const parsed = new URL(trimmed, currentOrigin)
    if (parsed.origin !== currentOrigin) return false
    return parsed.pathname.startsWith("/s/") || parsed.pathname.startsWith("/share/")
  } catch {
    return false
  }
}
