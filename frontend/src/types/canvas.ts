/**
 * 画布类型定义的唯一来源。
 *
 * 此前该类型分散在 ChatCanvas.vue、useWorkspaceCanvas.ts、
 * workspaceFilePreview.ts、MessageRenderer.vue 四处，且已互相漂移
 * （前三处把 mermaid/compare 纳入，workspaceFilePreview 则另用联合扩展），
 * 现统一到本文件，避免继续分叉。
 */

import type { WorkspaceTextEncoding } from '@/utils/textEncoding'

/** 画布面板可渲染的内容类型 */
export type WorkspaceCanvasType =
  | 'html'
  | 'code'
  | 'mermaid'
  | 'pdf'
  | 'csv'
  | 'image'
  | 'compare'
  | 'document'

/** 交给 DocumentViewer 渲染时所需的文件元信息 */
export interface CanvasDocumentMeta {
  filename: string
  mime?: string
  size?: number
}

/** 画布面板数据 */
export interface CanvasPanelData {
  type: WorkspaceCanvasType
  title: string
  content: string
  sourcePath?: string
  langName?: string
  runnable?: boolean
  compareContent?: string
  compareTitle?: string
  /**
   * 多文件 HTML 的**目录级**签名地址（`/api/v1/chat/fs/serve/<sig>/<exp>/<dir>/<file>`）。
   *
   * 有它就说明入口页已落盘在工作区：画布改用真实 URL iframe，iframe 里的
   * `./css/style.css`、`fetch("data/v.json")` 由浏览器按目录解析，服务端按扩展名给真实 MIME。
   * 没有它（AI 直出未落盘 / 票据失败）仍走 `srcdoc` 单文件渲染。
   */
  serveUrl?: string
  /**
   * 上面那张票据的过期时间（unix 秒）。
   *
   * 只有 serveUrl 存在时才有意义：画布据此在到期前续签一次（iframe 会重载），
   * 否则 10 分钟后 iframe 内的相对链接/懒加载会撞上 403。
   */
  serveExpiresAt?: number
  /** document / pdf 类型的渲染元信息 */
  documentMeta?: CanvasDocumentMeta
  /** 仅用于「下载原文件」，不参与 canSaveWorkspaceFile 判定 */
  downloadPath?: string
  /**
   * 文本预览时探测到的**原文件**编码（UTF-8 / GBK / UTF-16…）。
   *
   * 保存时要把它回传后端：GBK 文件编辑后仍应按 GBK 落盘，否则用户下载回去用
   * Excel 打开又是一片乱码。见 `@/utils/textEncoding`。
   */
  textEncoding?: WorkspaceTextEncoding
  /**
   * 解码时是否发生过不可逆替换（U+FFFD）。
   *
   * 为 `true` 说明原始字节已丢失，画布必须禁止写回。
   */
  textDecodeLossy?: boolean
}
