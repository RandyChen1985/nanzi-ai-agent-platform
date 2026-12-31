import axios from '@/utils/axios'
import { copyToClipboard } from './clipboard'
import { buildWorkspaceDownloadUrl } from './workspaceDownloadUrl'
import { readErrorDetail } from './httpErrorDetail'
import { decodeAxiosTextData } from './textEncoding'
import { isQuickHref } from './quickButtons'
import type { WorkspaceTextEncoding } from './textEncoding'
import type { CanvasPanelData, WorkspaceCanvasType } from '@/types/canvas'
import {
  IMAGE_EXTENSIONS,
  OFFICE_EXTENSIONS,
  OFFICE_PREVIEW_EXTENSIONS,
  TEXT_EXTENSIONS,
  getWorkspaceFileExtension,
  isPreviewableTextFileName,
  resolveDocumentViewerMime,
} from './documentPreviewFormats'

// 格式判定集中在零依赖模块，便于 Node 行为测试；此处 re-export 保持既有导入路径不变
export * from './documentPreviewFormats'

export type { CanvasPanelData, WorkspaceCanvasType } from '@/types/canvas'

// 以下为依赖 axios / clipboard 的工作区编排逻辑，保持原样（normalizeWorkspacePath 起）

export function normalizeWorkspacePath(path: string): string {
  return String(path || '').replace(/\\/g, '/').replace(/\/+$/, '')
}

/** 是否是多文件站点的入口页（`.html` / `.htm`）。目录预览只对这两类生效。 */
export function isWorkspaceHtmlPreview(name: string): boolean {
  const lower = String(name || '').toLowerCase()
  return lower.endsWith('.html') || lower.endsWith('.htm')
}

/** 目录预览票据（`POST /chat/fs/serve-ticket` 的返回）。 */
export type WorkspaceServeTicket = {
  /** 入口页的签名地址，直接作为 iframe src */
  entryUrl: string
  /** 入口页所在目录的签名地址（不含文件名） */
  baseUrl: string
  /** 被签目录（相对 data 根） */
  prefix: string
  /** 过期时间（unix 秒） */
  expiresAt: number
}

/**
 * 续签排期：到期前 2 分钟续一次；已过期/无效返回 0（调用方不排期）。
 *
 * 独立成纯函数是为了能在 node 里直接测：画布里的定时器没法用源码级契约证明对错。
 * 下限 10s 防止「expiresAt 已过但仍在未来 2 分钟窗口内」时排出一个 0ms 的忙循环。
 */
export function computeServeRenewalDelay(expiresAt: number, now: number = Date.now()): number {
  const ttlMs = Number(expiresAt) * 1000 - Number(now)
  if (!Number.isFinite(ttlMs) || ttlMs <= 0) return 0
  return Math.max(10_000, ttlMs - 120_000)
}

/**
 * 换取目录预览票据。
 *
 * 画布 iframe 处于 opaque origin（sandbox 不含 allow-same-origin），既没有 Cookie 也发不出
 * 自定义头，所以「已鉴权过一次」这件事必须由签名 URL 承载：签发点仍走完整 ACL。
 *
 * 失败一律返回 `null` 且不弹 toast：回退 srcdoc 后单文件 HTML 照样能看，
 * 为一个「增强渲染」失败打断预览不值得。
 */
export async function requestWorkspaceServeTicket(options: {
  path?: string | null
  name?: string
  ref?: string | null
  artifactId?: string | null
  conversationId?: string | null
}): Promise<WorkspaceServeTicket | null> {
  const path = String(options.path || '').trim()
  const ref = String(options.ref || '').trim()
  const artifactId = String(options.artifactId || '').trim()
  if (!path && !ref && !artifactId) return null
  try {
    const response = await axios.post('/api/v1/chat/fs/serve-ticket', {
      ...(path ? { path } : {}),
      ...(ref ? { ref } : {}),
      ...(artifactId ? { artifact_id: artifactId } : {}),
      conversation_id: options.conversationId || undefined,
    })
    const data = response.data?.data
    const entryUrl = String(data?.entry_url || '').trim()
    if (!entryUrl) return null
    return {
      entryUrl,
      baseUrl: String(data?.base_url || ''),
      prefix: String(data?.prefix || ''),
      expiresAt: Number(data?.expires_at || 0),
    }
  } catch (error) {
    console.warn('目录预览票据获取失败，回退单文件渲染:', error)
    return null
  }
}

export function isSameWorkspacePreviewPath(
  a: string | null | undefined,
  b: string | null | undefined,
): boolean {
  if (!a || !b) return false
  return normalizeWorkspacePath(a) === normalizeWorkspacePath(b)
}

export function resolveWorkspaceScriptLanguage(name: string): 'python' | 'shell' | null {
  const ext = getWorkspaceFileExtension(name)
  if (ext === '.py') return 'python'
  if (ext === '.sh' || ext === '.bash') return 'shell'
  return null
}

export function canPreviewWorkspaceFile(name: string): boolean {
  if (isPreviewableTextFileName(name)) return true
  const ext = getWorkspaceFileExtension(name)
  if (!ext) return false
  return (
    ext === '.pdf' ||
    IMAGE_EXTENSIONS.has(ext) ||
    OFFICE_EXTENSIONS.has(ext)
  )
}

export function resolveWorkspaceCanvasType(name: string): WorkspaceCanvasType {
  const lower = name.toLowerCase()
  if (lower.endsWith('.csv')) return 'csv'
  if (lower.endsWith('.pdf')) return 'pdf'
  if (/\.(jpe?g|png|gif|webp)$/.test(lower)) return 'image'
  if (lower.endsWith('.html') || lower.endsWith('.htm')) return 'html'
  // 只有 Office 才在画布里走 'document'（.ppt 由 useWorkspaceCanvas 单独处理成下载）；
  // 文本格式必须留在 'code'，否则会丢掉画布的 markdown 渲染与编辑能力。
  if (OFFICE_PREVIEW_EXTENSIONS.has(getWorkspaceFileExtension(name))) return 'document'
  return 'code'
}

export function canWriteWorkspaceFile(name: string): boolean {
  return isPreviewableTextFileName(name)
}

function sanitizeGeneratedFilenameBase(title: string): string {
  const base = String(title || '')
    .replace(/\\/g, '/')
    .split('/')
    .pop()
    ?.replace(/\.[^.]+$/, '')
    .replace(/[^\p{L}\p{N}_-]+/gu, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80)
  return base || 'generated-file'
}

/** 为没有 sourcePath 的画布内容生成安全、可识别的默认文件名。 */
export function buildGeneratedWorkspaceFilename(
  title: string,
  options?: { language?: string; type?: string },
): string {
  const existingExtension = getWorkspaceFileExtension(title)
  if (existingExtension && TEXT_EXTENSIONS.has(existingExtension)) {
    const filename = String(title || '').replace(/\\/g, '/').split('/').pop() || ''
    return filename || `generated-file${existingExtension}`
  }

  const language = String(options?.language || '').toLowerCase()
  const type = String(options?.type || '').toLowerCase()
  let extension = '.txt'
  if (language === 'python' || language === 'python3') extension = '.py'
  else if (language === 'shell' || language === 'sh' || language === 'bash') extension = '.sh'
  else if (type === 'html' || language === 'html' || /html|xml/i.test(title)) extension = '.html'
  else if (type === 'markdown' || type === 'md' || /markdown|\.md$/i.test(title)) extension = '.md'
  else if (type === 'csv') extension = '.csv'
  else if (type === 'mermaid') extension = '.mmd'
  else if (type === 'image') extension = '.png'
  else if (language === 'javascript' || language === 'js') extension = '.js'
  else if (language === 'typescript' || language === 'ts') extension = '.ts'
  else if (language === 'sql') extension = '.sql'
  else if (language === 'css') extension = '.css'
  else if (language === 'json') extension = '.json'

  return `${sanitizeGeneratedFilenameBase(title)}${extension}`
}

/**
 * 画布数据要不要带上「源文件路径」。
 *
 * 这里曾经先要求 `canWriteWorkspaceFile(name)`——把**「能不能文本编辑并写回」**
 * 当成了**「是不是工作区文件」**。后果是 .xlsx / .pdf / 图片这类二进制预览文件
 * 从工作区打开后 sourcePath 为空：画布不显示「已保存」，分享入口被置灰成
 * 「需先保存」，可它明明就在用户自己的工作区里。
 *
 * 能不能写回由 `canSaveWorkspaceFile`（它自己会再查一次文本白名单）单独判定，
 * 不要在这个函数里重复表达。`name` 参数保留是为了不动三个调用方的签名。
 */
export function shouldAttachWorkspaceSourcePath(path: string, _name: string): boolean {
  const normalized = path.replace(/\\/g, '/')
  if (normalized.includes('/agent_workspaces/') || normalized.startsWith('/workspace') || normalized.startsWith('workspace/')) {
    return true
  }
  // 团队空间里的文件同样是「有源文件」：不带上 sourcePath，画布的「保存」按钮根本
  // 不出现（`canSaveWorkspaceFile` 依赖它），分享也被置灰成「请先保存到工作区」——
  // 而团队「可编辑」正是本次功能的核心能力（覆盖写 + `.versions` 历史就是为它做的）。
  // 只读成员在这里也会带上：保存时后端会按 ACL 返回 403 并给出可读文案，
  // 比「按钮凭空消失、用户不知道发生了什么」要好。
  return /(^|\/)data\/team\/[^/]+\//.test(normalized)
}

export function buildWorkspaceCanvasPayload(path: string, name: string) {
  const scriptLanguage = resolveWorkspaceScriptLanguage(name)
  return {
    type: resolveWorkspaceCanvasType(name),
    title: name || '文件预览',
    content: `canvas://file?path=${encodeURIComponent(path)}`,
    sourcePath: shouldAttachWorkspaceSourcePath(path, name) ? path : undefined,
    langName: scriptLanguage || undefined,
    runnable: !!scriptLanguage,
  }
}

const encodeUrlSegmentSafely = (segment: string): string => {
  // 对已经 URL 编码过的路径段（如 my%20pic.png）先还原再编码，防止双重编码成 %2520 导致 404
  try {
    return encodeURIComponent(decodeURIComponent(segment))
  } catch {
    return encodeURIComponent(segment)
  }
}

const encodeRelativeUrlPath = (rel: string): string => {
  const cleaned = rel.replace(/^\/+/, '')
  // 仅当 `?query` 或 `#hash` 出现在看起来像真实查询/锚点后缀（位于 `.ext` 之后）时保留原样，
  // 避免同时误伤带 `?v=1` / `#page=2` 的 Markdown 图片链接与真实含 `#` 的文件名（如 notes#1.md）
  const suffixMatch = cleaned.match(/(\.[a-zA-Z0-9]{1,10})([?#].*)$/)
  const pathPart = suffixMatch ? cleaned.slice(0, cleaned.length - suffixMatch[2]!.length) : cleaned
  const suffixPart = suffixMatch ? suffixMatch[2]! : ''
  const encodedPath = pathPart
    .split('/')
    .filter(Boolean)
    .map(encodeUrlSegmentSafely)
    .join('/')
  return `${encodedPath}${suffixPart}`
}

export function resolvePublicUploadsPreviewUrl(path: string): string | null {
  const normalized = path.replace(/\\/g, '/')
  if (normalized.includes('/agent_workspaces/')) return null

  const prefixes = [
    'uploads/',
    '/uploads/',
    'data/uploads/',
    '/data/uploads/',
    'app/data/uploads/',
    '/app/data/uploads/',
  ]
  for (const prefix of prefixes) {
    if (normalized.startsWith(prefix)) {
      return `/static/uploads/${encodeRelativeUrlPath(normalized.slice(prefix.length))}`
    }
  }

  const marker = '/data/uploads/'
  const markerIndex = normalized.indexOf(marker)
  if (markerIndex >= 0) {
    return `/static/uploads/${encodeRelativeUrlPath(normalized.slice(markerIndex + marker.length))}`
  }
  return null
}

/** 已是可直接用于 img/iframe/fetch 的 URL，无需再走 fs preview 转换 */
export function isDirectRenderableUrl(url: string): boolean {
  return (
    url.startsWith('http://') ||
    url.startsWith('https://') ||
    url.startsWith('data:') ||
    url.startsWith('blob:') ||
    isQuickHref(url) ||
    url.startsWith('canvas:') ||
    url.startsWith('/static/') ||
    url.startsWith('/api/') ||
    url.startsWith('/assets/')
  )
}

export function resolveFsPreviewUrl(path: string, conversationId?: string | null): string {
  if (!path) return ''
  if (isDirectRenderableUrl(path)) {
    return path
  }
  const publicUploadUrl = resolvePublicUploadsPreviewUrl(path)
  if (publicUploadUrl) return publicUploadUrl
  const convParam = conversationId ? `&conversation_id=${encodeURIComponent(conversationId)}` : ''
  return `/api/v1/chat/fs/preview?path=${encodeURIComponent(path)}${convParam}`
}

type OpenWorkspacePreviewOptions = {
  path: string
  name: string
  conversationId?: string | null
  showToast: (message: string, type?: 'success' | 'error' | 'warning' | 'info') => void
  onOpen: (data: CanvasPanelData) => void
  activeBlobUrlRef?: { value: string }
  /** 由调用方传入的过期判定（如 useWorkspaceCanvas 的递增 previewSeq），避免过期异步请求覆盖新预览。 */
  isStale?: () => boolean
}

let workspacePreviewSeq = 0

export async function openWorkspaceFileInCanvas(options: OpenWorkspacePreviewOptions) {
  const { path, name, conversationId, showToast, onOpen, activeBlobUrlRef } = options
  const localSeq = ++workspacePreviewSeq
  const isStale = () => Boolean(options.isStale?.()) || localSeq !== workspacePreviewSeq

  const replaceActiveBlobUrl = (nextUrl: string) => {
    if (!activeBlobUrlRef) return
    const prev = activeBlobUrlRef.value
    activeBlobUrlRef.value = nextUrl
    if (prev && prev !== nextUrl) {
      try {
        URL.revokeObjectURL(prev)
      } catch {
        /* ignore */
      }
    }
  }

  /**
   * 统一出口：不管哪种预览形态，都把工作区路径带上。
   *
   * 此前四个分支各自调 onOpen，只有「取文本」那条传了 sourcePath，Office / PDF /
   * 图片 / CSV 全部缺失。结果是这些文件在画布里拿不到来源路径：分享入口置灰成
   * 「需先保存」，「已保存」徽标也不出现——可文件就在用户自己的工作区里。
   * 与 useWorkspaceCanvas 里 `canvas://file` 分支同一个毛病，那边同样做了兜底。
   */
  const emitOpen = (data: CanvasPanelData) => {
    if (isStale()) return
    onOpen({
      ...data,
      sourcePath: data.sourcePath ?? (shouldAttachWorkspaceSourcePath(path, name) ? path : undefined),
    })
  }

  if (!canPreviewWorkspaceFile(name)) {
    showToast('不支持预览该类型的文件', 'error')
    return
  }

  const payload = buildWorkspaceCanvasPayload(path, name)
  const filePath = path
  const resolvedUrl = resolveFsPreviewUrl(filePath, conversationId)
  const ext = getWorkspaceFileExtension(name)

  try {
    // 只有 Office 走 DocumentViewer。文本格式（.md/.ts/.txt 等）必须落到下方
    // 取 resText 的分支，否则会被当成文档预览：徽章显示 OFFICE，且丢掉代码视图
    // 与可运行脚本能力。DOCUMENT_VIEWER_EXTENSIONS 含 50 种文本格式，那是 RAG
    // 抽屉与知识库弹窗的语义，不可用于画布 / 工作空间的分派。
    if (OFFICE_PREVIEW_EXTENSIONS.has(ext)) {
      // 只传鉴权 URL：Blob 由 DocumentViewer 用 axios 获取，
      // 避免 Blob 进入响应式状态，也避免在此处创建对象 URL。
      if (isStale()) return
      replaceActiveBlobUrl('')
      emitOpen({
        type: 'document',
        title: name,
        content: resolvedUrl,
        documentMeta: { filename: name, mime: resolveDocumentViewerMime(name) },
        downloadPath: path,
      })
      return
    }

    // 旧版二进制 .ppt 仍需走下载：它处于 OFFICE_EXTENSIONS 但不在 OFFICE_PREVIEW_EXTENSIONS
    if (OFFICE_EXTENSIONS.has(ext)) {
      const response = await axios.get(resolvedUrl, { responseType: 'blob' })
      if (isStale()) return
      const filename = name || 'download'
      const blobUrl = URL.createObjectURL(response.data)
      const link = document.createElement('a')
      link.href = blobUrl
      link.download = filename
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      URL.revokeObjectURL(blobUrl)
      showToast(`已开始下载 ${filename}`, 'success')
      return
    }

    if (payload.type === 'pdf') {
      // PDF 同样交给 DocumentViewer，只传 URL，不预取 Blob
      if (isStale()) return
      replaceActiveBlobUrl('')
      emitOpen({
        type: 'pdf',
        title: name,
        content: resolvedUrl,
        documentMeta: { filename: name, mime: 'application/pdf' },
        downloadPath: path,
      })
      return
    }

    if (payload.type === 'image' || payload.type === 'csv') {
      const response = await axios.get(resolvedUrl, { responseType: 'blob' })
      if (isStale()) return
      const blobUrl = URL.createObjectURL(response.data)
      replaceActiveBlobUrl(blobUrl)
      emitOpen({
        type: payload.type,
        title: payload.title,
        content: blobUrl,
      })
      return
    }

    // 取**原始字节**再自行解码：`responseType: 'text'` 是让浏览器按 UTF-8 解，GBK 的中文
    // 会变成一串 U+FFFD（不可逆），用户再一保存就把原文写坏了。判码见 `./textEncoding`。
    // `transformResponse` 原样透传，防止 .json / 纯数字文本被 axios 解析成对象。
    const decoded = await axios
      .get(resolvedUrl, { responseType: 'arraybuffer', transformResponse: [(data) => data] })
      .then((res) => decodeAxiosTextData(res.data))
    if (isStale()) return
    replaceActiveBlobUrl('')
    const scriptLanguage = resolveWorkspaceScriptLanguage(name)
    // 多文件 HTML：换目录级签名票据，画布才能用真实 URL iframe 渲染。
    // 拿不到票据不报错——回退 srcdoc，单文件 HTML 照旧能看（与本次改动前一致）。
    const serveTicket = isWorkspaceHtmlPreview(name)
      ? await requestWorkspaceServeTicket({ path, name, conversationId })
      : null
    if (isStale()) return
    emitOpen({
      type: payload.type,
      title: payload.title,
      content: decoded.text,
      langName: scriptLanguage || undefined,
      runnable: !!scriptLanguage,
      // 带上原文件编码：保存时按它写回，GBK 文件不会被悄悄转成 UTF-8
      textEncoding: decoded.encoding,
      textDecodeLossy: decoded.lossy,
      ...(serveTicket
        ? { serveUrl: serveTicket.entryUrl, serveExpiresAt: serveTicket.expiresAt }
        : {}),
    })
  } catch (err: any) {
    if (isStale()) return
    console.error('加载工作空间文件失败:', err)
    let errMsg = '加载文件失败'
    // transformResponse 透传字符串与 responseType=blob 都会让 err.response.data 不是普通对象，
    // 统一走 readErrorDetail 还原后端 detail 文案，避免丢掉精确提示。
    const detail = await readErrorDetail(err.response?.data)
    if (detail) {
      errMsg = detail
    } else if (err.response?.status === 404) {
      errMsg = '预览的文件不存在，请确认路径是否正确。'
    } else if (err.response?.status === 403) {
      errMsg = '安全拦截：无权访问该服务器文件。'
    } else if (err.response?.status === 400) {
      errMsg = '不支持预览该类型的文件。'
    } else {
      errMsg = err.message || String(err)
    }
    showToast(errMsg, 'error')
  }
}

export async function downloadWorkspaceFile(options: {
  path: string
  name: string
  conversationId?: string | null
  showToast: (message: string, type?: 'success' | 'error' | 'warning' | 'info') => void
}) {
  const { path, name, conversationId, showToast } = options
  // 下载走独立端点：预览接口的白名单只约束「能否在画布渲染」，
  // 复用它会把 zip / 7z / 无扩展名文件一起挡在门外。
  const resolvedUrl = buildWorkspaceDownloadUrl(path, conversationId)

  if (!resolvedUrl) {
    showToast('文件路径无效，无法下载', 'error')
    return
  }

  try {
    const response = await axios.get(resolvedUrl, { responseType: 'blob' })
    const filename = name || 'download'
    const blobUrl = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(blobUrl)
    showToast(`已开始下载 ${filename}`, 'success')
  } catch (err: any) {
    console.error('下载工作空间文件失败:', err)
    let errMsg = '下载文件失败'
    // responseType=blob 时错误体也是 Blob，先还原文本，否则 detail 永远是 undefined。
    const detail = await readErrorDetail(err.response?.data)
    if (detail) {
      errMsg = detail
    } else if (err.response?.status === 404) {
      errMsg = '文件不存在，请确认路径是否正确。'
    } else if (err.response?.status === 403) {
      errMsg = '安全拦截：无权访问该服务器文件。'
    } else if (err.response?.status === 400) {
      errMsg = '下载请求被拒绝。'
    }
    showToast(errMsg, 'error')
  }
}

export async function saveWorkspaceFileContent(options: {
  path: string
  content: string
  conversationId?: string | null
  /**
   * 原文件编码（来自预览时的探测结果）。
   *
   * 必须回传：后端按它落盘，GBK 文件保存后仍是 GBK。不回传的话后端只能读原文件头部
   * 自行探测，头部恰好全是 ASCII 时会把 GBK 文件写成 UTF-8——用户下载回去用 Excel
   * 打开又是一片乱码。
   */
  textEncoding?: WorkspaceTextEncoding | null
}) {
  const payload: Record<string, string> = {
    path: options.path,
    content: options.content,
  }
  if (options.conversationId) {
    payload.conversation_id = options.conversationId
  }
  if (options.textEncoding) {
    payload.text_encoding = options.textEncoding
  }
  return axios.put('/api/v1/chat/fs/write', payload)
}

export async function createWorkspaceEntry(options: {
  parentPath: string
  name: string
  kind: 'file' | 'dir'
  content?: string
}) {
  return axios.post('/api/v1/chat/fs/create-entry', {
    parent_path: options.parentPath,
    name: options.name,
    kind: options.kind,
    content: options.content ?? '',
  })
}

/**
 * 把公共只读文件复制一份到本人工作区。
 *
 * 公共目录（branding / skills / docs）不在分享支持的范围内——分享记录按
 * `(workspace_key, rel_path)` 定位文件，只有工作区里的文件进得来。
 * 与其让用户「下载再上传」，不如给这一步直接通道。
 */
export async function copyFileToWorkspace(sourcePath: string, targetDir?: string) {
  return axios.post('/api/v1/chat/fs/copy-to-workspace', {
    source_path: sourcePath,
    target_dir: targetDir || null,
  })
}

/**
 * 把生成产物从 `generated/` 挪到指定目录（画布「保存到目录」用）。
 *
 * 产物本来就在工作区里，移动即可。过去是「取 blob 再上传」：同一张 5–6MB 的图会在
 * `generated/` 和目标目录各留一份，中间还要过一遍浏览器内存。
 *
 * `overwrite` 只在用户点了「确认覆盖」之后传 true；默认后端会以 409 拒绝，不静默替换。
 */
export async function relocateGeneratedArtifact(
  artifactId: string,
  parentPath: string,
  name?: string,
  options: { overwrite?: boolean } = {},
) {
  return axios.post(`/api/v1/chat/generated-files/${artifactId}/relocate`, {
    parent_path: parentPath,
    name: name || null,
    overwrite: !!options.overwrite,
  })
}

export async function renameWorkspaceEntry(path: string, newName: string) {
  return axios.post('/api/v1/chat/fs/rename-entry', { path, new_name: newName })
}

export async function moveWorkspaceEntry(path: string, targetDir: string) {
  return axios.post('/api/v1/chat/fs/move-entry', { path, target_dir: targetDir })
}

export interface WorkspaceUsageStats {
  total_bytes: number
  file_count: number
  trash_bytes: number
  trash_count: number
  upload_max_bytes: number
}

export async function fetchWorkspaceUsage(refresh = false): Promise<WorkspaceUsageStats | null> {
  const res = await axios.get('/api/v1/chat/fs/usage', {
    params: refresh ? { refresh: 'true' } : undefined,
  })
  return (res.data?.data as WorkspaceUsageStats) ?? null
}

/** 打包下载多个文件或目录（ZIP 流式返回）。 */
export async function batchDownloadWorkspaceEntries(options: {
  paths: string[]
  archiveName?: string
  showToast: (message: string, type?: 'success' | 'error' | 'warning' | 'info') => void
}) {
  const { paths, archiveName, showToast } = options
  if (!paths.length) {
    showToast('请先选择要下载的文件或文件夹', 'warning')
    return
  }
  // 后端 BatchDownloadRequest 的 max_length=200：超了会先吃 422，再把整段校验 JSON 弹给用户
  if (paths.length > 200) {
    showToast(`一次最多打包 200 项（当前 ${paths.length} 项），请分批下载`, 'warning')
    return
  }
  try {
    const response = await axios.post(
      '/api/v1/chat/fs/batch-download',
      { paths, archive_name: archiveName || null },
      { responseType: 'blob', timeout: 180000 },
    )
    const fallbackName =
      archiveName ||
      (paths.length === 1
        ? `${paths[0]!.replace(/\\/g, '/').split('/').pop() || 'workspace'}.zip`
        : `workspace-files-${paths.length}.zip`)
    const filename = fallbackName.toLowerCase().endsWith('.zip') ? fallbackName : `${fallbackName}.zip`
    const blobUrl = URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(blobUrl)
    showToast(`已开始下载 ${filename}`, 'success')
  } catch (err: any) {
    console.error('打包下载失败:', err)
    const status = err?.response?.status
    if (status === 422) {
      showToast('一次最多打包 200 项，请分批下载', 'error')
      return
    }
    const detail = await readErrorDetail(err?.response?.data)
    const fallback = status === 413 ? '打包内容超出上限，请分批下载' : '打包下载失败，请稍后重试'
    showToast(detail || fallback, 'error')
  }
}

/** 解压工作区内的压缩包。同步接口，大包可能解很久，单独放宽超时。 */
export async function extractWorkspaceArchive(options: {
  archivePath: string
  targetDir: string
  subdir?: string
}) {
  return axios.post(
    '/api/v1/chat/fs/extract',
    {
      archive_path: options.archivePath,
      target_dir: options.targetDir,
      subdir: options.subdir ?? '',
    },
    { timeout: 120000 },
  )
}

export async function deleteWorkspaceEntry(path: string) {
  return axios.post('/api/v1/chat/fs/delete-entry', { path })
}

export async function restoreWorkspaceEntry(path: string) {
  return axios.post('/api/v1/chat/fs/restore-entry', { path })
}

export async function purgeWorkspaceEntry(path: string) {
  return axios.post('/api/v1/chat/fs/purge-entry', { path })
}

/**
 * 清空回收站。
 *
 * `trashPath` 缺省时后端清「当前账号自己的回收站」；管理员浏览他人工作区的回收站时
 * 必须把它传进去，否则清掉的是管理员自己的回收站，而对方条目原封不动。
 */
export async function emptyWorkspaceTrash(trashPath?: string) {
  return axios.post(
    '/api/v1/chat/fs/empty-trash',
    null,
    trashPath ? { params: { path: trashPath } } : undefined,
  )
}

export interface WorkspaceUploadTransportOptions {
  /** 文件夹上传时该文件相对 `parentPath` 的路径（含文件名）；扁平上传不传。 */
  relativePath?: string | null
  /** 进度回调。快链路下 axios 可能只触发一次（浏览器把数据写入 socket 缓冲区即算完成）。 */
  onProgress?: (payload: { loaded: number; total?: number }) => void
  /** 请求体已发送完毕，进入等待服务端落盘的阶段。 */
  onCommit?: () => void
  /** 取消信号。 */
  signal?: AbortSignal
}

export async function uploadToWorkspaceDir(
  parentPath: string,
  file: File,
  options?: WorkspaceUploadTransportOptions,
) {
  const form = new FormData()
  // 显式传 file.name：webkitdirectory 选出的 File 带有 webkitRelativePath，
  // 省略第三个参数时浏览器会把 multipart filename 填成「文件夹名/原文件名」，
  // 导致后端清洗 `/` 后落盘为「文件夹名_原文件名」；同时防御 file.name 为空/undefined 时变成 "undefined"。
  if (file.name) form.append('file', file, file.name)
  else form.append('file', file)
  // relativePath 是「含文件名的相对路径」（队列展示用），传给后端的是它的目录部分：
  // 文件名一律以 multipart 的 filename 为准，两边不会互相覆盖。
  const relativeDir = String(options?.relativePath || '')
    .split('/')
    .slice(0, -1)
    .join('/')
  // 支持绝对路径（parent_path）与资源标识 ref（如团队目录 `team/<space_id>/...` 走 parent_ref）
  const isRefAddress = Boolean(parentPath) && !parentPath.startsWith('/') && !/^[a-zA-Z]:[\\/]/.test(parentPath)
  const params: Record<string, string> = isRefAddress
    ? { parent_ref: parentPath }
    : { parent_path: parentPath }
  if (relativeDir) params.relative_path = relativeDir
  return axios.post('/api/v1/chat/fs/upload', form, {
    params,
    signal: options?.signal,
    // 大文件落盘可能远超默认 60s：此处不设超时，交由用户取消或服务端 413 终止
    timeout: 0,
    onUploadProgress: (event: any) => {
      const total = Number(event?.total) || file.size
      const loaded = Number(event?.loaded) || 0
      options?.onProgress?.({ loaded, total })
      // 请求体写完即进入服务端落盘阶段，UI 需据此切换文案，避免进度停在 100% 无解释
      if (total > 0 && loaded >= total) options?.onCommit?.()
    },
  })
}

export async function copyTextToClipboard(text: string) {
  const ok = await copyToClipboard(text)
  if (!ok) throw new Error('copy failed')
}

/**
 * 把个人工作区的文件/目录复制到团队空间目录。
 *
 * **只复制不移动**：个人目录是用户自己的"保险箱"，不该被一次「共享出去」的动作清空。
 * 与 `copyFileToWorkspace`（反方向、只收单文件、目标恒为本人工作区）是两条独立通道：
 * 合并成一个接口会让「目标到底能不能写」的判定变得含糊。
 *
 * 目标目录必须有**可编辑**权限（后端用严格口径判定）；目录重名后端回 409，
 * 文件重名按上传规则追加短后缀（不静默覆盖）。
 */
export async function copyToTeamSpace(
  source: { ref?: string | null; path?: string | null },
  targetDir: string,
) {
  return axios.post('/api/v1/chat/fs/copy-to-team-space', {
    // ref 优先（团队路径已被资源化），老接口不认 ref 时后端回落 path
    source_ref: source?.ref || null,
    source_path: source?.path || null,
    target_dir: targetDir,
  })
}
