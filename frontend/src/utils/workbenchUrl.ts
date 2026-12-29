/**
 * 工作台嵌入网页 / 快捷链接使用的路径安全判定。
 *
 * 浏览器会把 `\` 当作 `/`，并规范化 `..` 路径段：`/s/../dashboard/workbench`
 * 最终会真的加载 `/dashboard/workbench`。所以不能只看字符串前缀，必须先把
 * 路径解码（含 `%2e%2e`）并拒绝父级路径段。
 */
const CONTROL_CHAR_RE = /[\u0000-\u001f\u007f]/

export function hasUnsafeUrlPath(raw: string): boolean {
  const trimmed = String(raw || "").trim()
  if (!trimmed) return false
  // 浏览器 WHATWG URL 解析会自动剥离 \t/\n/\r，防止 ".\t." 绕过 ".." 路径段拦截
  if (CONTROL_CHAR_RE.test(trimmed)) return true
  const withoutHash = trimmed.split("#", 1)[0] || ""
  const pathPart = withoutHash.split("?", 1)[0] || ""
  let decoded: string
  try {
    decoded = decodeURIComponent(pathPart)
  } catch {
    return true
  }
  if (CONTROL_CHAR_RE.test(decoded) || decoded.includes("\\")) return true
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

/**
 * 判断外部 URL 是否指向当前站点（含同主机名 http/https 协议切换），
 * 防止 HTTPS 站点下用 http://同域名/dashboard/... 经 HSTS/301 升级后循环嵌套站内后台。
 */
export function isSameSiteNonShareUrl(raw: string, origin: string): boolean {
  const trimmed = String(raw || "").trim()
  if (!trimmed) return false
  try {
    const current = new URL(origin)
    const parsed = new URL(trimmed, current.origin)
    const sameOrigin = parsed.origin === current.origin
    const sameDefaultPortHost =
      parsed.hostname.toLowerCase() === current.hostname.toLowerCase() &&
      (parsed.port === current.port || (parsed.port === "" && current.port === ""))
    if (!sameOrigin && !sameDefaultPortHost) return false
    if (hasUnsafeUrlPath(trimmed)) return true
    return !(parsed.pathname.startsWith("/s/") || parsed.pathname.startsWith("/share/"))
  } catch {
    return false
  }
}
