/**
 * 工作台嵌入网页 / 快捷链接使用的路径安全判定。
 *
 * 浏览器会把 `\` 当作 `/`，并规范化 `..` 路径段：`/s/../dashboard/workbench`
 * 最终会真的加载 `/dashboard/workbench`。所以不能只看字符串前缀，必须先把
 * 路径解码（含 `%2e%2e`）并拒绝父级路径段。
 */
const CONTROL_CHAR_RE = /[\u0000-\u001f\u007f]/

/** 与后端 `workbench_layout_service.SHARE_ID_RE` 同口径，防本地草稿绕过 `/s/<share_id>` 拼出 `/s/..`。 */
export const SHARE_ID_RE = /^[A-Za-z0-9_-]{1,64}$/

export function isValidShareId(raw: unknown): boolean {
  return typeof raw === "string" && SHARE_ID_RE.test(raw.trim())
}

function decodePercentSequencesLenient(input: string): string {
  // 仅解码连续的合法 %XX 序列（兼容多字节 UTF-8），保留字面 %（如 %25 解码后产生的 50%off）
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

/**
 * 最多执行 3 轮 percent-decoding，并与后端 `validate_safe_url` 对齐：
 * 每轮检测控制字符、反斜杠 `\` 以及 `..` 路径段，防止双重/三重编码绕过。
 * 第 1 轮严格解码（拒绝畸形 % 序列），第 2/3 轮兼容合法 %25 解码后产生的字面 %。
 * 若路径不安全返回 `null`，否则返回解码后的路径字符串。
 */
export function decodePathUpToThreeTimes(pathPart: string): string | null {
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

/**
 * 检查 http(s):// 地址原始 authority（scheme 之后首个 `[/?#]` 之前）是否含 `@`。
 * 防止空凭据（如 `https://@example.com`）被 WHATWG URL 归一化后逃过 `username/password` 检查。
 */
export function hasRawAuthorityAtSign(rawUrl: string): boolean {
  const trimmed = String(rawUrl || "").trim()
  if (!/^https?:\/\//i.test(trimmed)) return false
  const afterScheme = trimmed.replace(/^https?:\/\//i, "")
  const rawAuthority = afterScheme.split(/[/?#]/, 1)[0] || ""
  return rawAuthority.includes("@")
}

function hasNonEmptyShareId(pathname: string): boolean {
  for (const prefix of ["/s/", "/share/"]) {
    if (!pathname.startsWith(prefix)) continue
    const rest = pathname.slice(prefix.length)
    const segments = rest.split("/").filter((seg) => seg && seg !== ".")
    if (segments.length > 0) return true
  }
  return false
}

export function hasUnsafeUrlPath(raw: string): boolean {
  const trimmed = String(raw || "").trim()
  if (!trimmed) return false
  // 浏览器 WHATWG URL 解析会自动剥离 \t/\n/\r，防止 ".\t." 绕过 ".." 路径段拦截
  if (CONTROL_CHAR_RE.test(trimmed)) return true
  const withoutHash = trimmed.split("#", 1)[0] || ""
  const pathPart = withoutHash.split("?", 1)[0] || ""
  return decodePathUpToThreeTimes(pathPart) === null
}

/** 仅判断是否落在本站 /s/<share_id> 或 /share/<share_id> 分享路径内（必须传入当前 origin）。 */
export function isInternalShareUrl(raw: string, origin: string): boolean {
  const trimmed = String(raw || "").trim()
  if (!trimmed || hasUnsafeUrlPath(trimmed) || hasRawAuthorityAtSign(trimmed)) return false
  try {
    const currentOrigin = new URL(origin).origin
    const parsed = new URL(trimmed, currentOrigin)
    if (parsed.origin !== currentOrigin) return false
    const decodedPathname = decodePathUpToThreeTimes(parsed.pathname)
    if (!decodedPathname) return false
    return hasNonEmptyShareId(parsed.pathname) && hasNonEmptyShareId(decodedPathname)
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
    const decodedPathname = decodePathUpToThreeTimes(parsed.pathname)
    if (!decodedPathname) return true
    return !(hasNonEmptyShareId(parsed.pathname) && hasNonEmptyShareId(decodedPathname))
  } catch {
    return false
  }
}
