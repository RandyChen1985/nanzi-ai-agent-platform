/**
 * 从 axios 错误响应体里提取后端 `detail`。
 *
 * `responseType: 'blob'` 时，即使接口返回 4xx，`response.data` 也是 Blob；
 * `responseType: 'arraybuffer'`（文本预览用它来自己探测编码）时则是 ArrayBuffer。
 * 直接读 `.detail` 永远是 undefined，后端给的具体原因（例如「目标不是文件，
 * 无法下载。」）就会被兜底文案吞掉。这里统一先还原成文本再解析。
 *
 * 保持零依赖，便于 Node 直接跑行为测试。
 */
const HTML_DOCUMENT_RE = /^\s*(?:<!doctype\s+html|<html[\s>]|<head[\s>]|<body[\s>])/i
const MAX_PLAIN_TEXT_DETAIL_LENGTH = 500

function isLikelyHtmlErrorPage(text: string): boolean {
  if (HTML_DOCUMENT_RE.test(text)) return true
  if (text.length > MAX_PLAIN_TEXT_DETAIL_LENGTH && /<[a-z!/][^>]*>/i.test(text)) {
    return true
  }
  return false
}

/** 把 ArrayBuffer / TypedArray 还原成 UTF-8 文本（错误体由后端 JSON 序列化，必是 UTF-8）。 */
async function arrayBufferViewToText(payload: unknown): Promise<string | undefined> {
  const isView = ArrayBuffer.isView(payload as ArrayBufferView)
  if (!(payload instanceof ArrayBuffer) && !isView) return undefined
  try {
    if (typeof TextDecoder !== 'undefined') {
      return new TextDecoder('utf-8').decode(payload as ArrayBuffer | ArrayBufferView)
    }
    // 没有 TextDecoder 的极端环境（老 Node）：逐字节拼，错误体都很小
    const bytes = payload instanceof ArrayBuffer
      ? new Uint8Array(payload)
      : new Uint8Array(
        (payload as ArrayBufferView).buffer,
        (payload as ArrayBufferView).byteOffset,
        (payload as ArrayBufferView).byteLength,
      )
    return Array.from(bytes, (byte) => String.fromCharCode(byte)).join('')
  } catch {
    return undefined
  }
}

export async function readErrorDetail(data: unknown): Promise<string | undefined> {
  let payload = data

  if (typeof Blob !== 'undefined' && payload instanceof Blob) {
    try {
      payload = await payload.text()
    } catch {
      return undefined
    }
  }

  const decodedBuffer = await arrayBufferViewToText(payload)
  if (decodedBuffer !== undefined) {
    payload = decodedBuffer
  }

  if (typeof payload === 'string') {
    const text = payload.trim()
    if (!text) return undefined
    try {
      payload = JSON.parse(text)
    } catch {
      // 反代 / 网关返回的 HTML 错误页源码不能直接弹给用户：返回 undefined 交由调用方按状态码兜底
      if (isLikelyHtmlErrorPage(text)) return undefined
      return text
    }
  }

  if (payload && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail?: unknown }).detail
    if (typeof detail === 'string') return detail.trim() || undefined
    if (detail != null) return JSON.stringify(detail)
  }

  return undefined
}
