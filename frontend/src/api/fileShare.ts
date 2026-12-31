/**
 * 工作区文件在线分享的 HTTP 层。
 *
 * 与会话分享（`chatShare.ts`）同一套分工：
 * - 所有者接口走 `/api/portal/file-shares`，用全局 `request`（同源 Cookie 自动携带）；
 * - 访客接口走 `/api/v1/share/file/*`，用**独立 axios 实例**。
 *
 * 为什么访客接口不能复用默认 axios：`main.ts` 在默认实例上挂了全局 401 拦截器，会把页面
 * 直接跳去 `/login`。密码输错正是 401——若走默认实例，落地页刚显示「密码不正确」就被
 * 弹走，访客再也回不到下载页。
 *
 * 下载**不用 axios**：`downloadSharedFileUrl()` 只拼 URL，交给浏览器直接打开（响应带
 * `Content-Disposition: attachment`，浏览器会当下载处理）。走 axios 反而要把整个文件读进
 * 内存再拼 blob，大文件必崩。
 */
import axios from 'axios';

import request from '../utils/axios';
import type { StandardResponse } from './common';

/** 访客专用实例：刻意不带任何响应拦截器。 */
const visitorClient = axios.create({
  timeout: 30000,
  headers: { 'Content-Type': 'application/json' },
  // 保留 Cookie：分享人自己打开自己的链接时后端据此免密码
  withCredentials: true,
});

/** 内容模式：快照（冻结此刻内容，默认）或实时跟随（每次打开取源文件最新内容）。 */
export type FileShareContentMode = 'snapshot' | 'live';

/**
 * 访客页展示项（7 个布尔）。
 *
 * 提交给创建接口的完整形态。其中 `hide_owner` / `hide_name` / `hide_meta` / `hide_expiry` /
 * `allow_download` 由**后端裁剪或拒绝**——meta 响应里就不会出现被藏起来的值，前端只负责少画
 * 一块，不做"假装隐藏"；`hide_brand` / `header_folded` 后端裁不掉（品牌来自前端
 * `useBranding()`、顶栏状态是纯渲染），只能前端生效。
 *
 * 注意与 `FileShareViewerUi` 的区别：那一个（访客 meta 里的 `viewer_ui`）**7 项全给**，
 * 因为它回答的是「哪一块不用画」，不是「原始值是多少」。
 */
export interface FileShareViewerOptions {
  hide_owner: boolean;
  hide_brand: boolean;
  hide_name: boolean;
  hide_meta: boolean;
  hide_expiry: boolean;
  allow_download: boolean;
  header_folded: boolean;
}

/**
 * 访客 meta 里的展示开关：与 `FileShareViewerOptions` **同形且 7 项齐全**。
 *
 * 归一后的最终值。后端已经把该置空的字段置空、该换的通用名换掉，这里只告诉前端
 * 「哪一块不用画了」。原始值（分享人账号、真实文件名、真实大小、真实有效期）不会随它下发。
 *
 * 为什么开关本身要下发、且不能只给 `hide_brand` / `header_folded`：`hide_expiry` 会把
 * `expires_at` 置空，前端若只看到 null 就会把「7 天有效期」渲染成「永久有效」——比不隐藏
 * 更糟；`hide_meta` 同理只能靠 `file_size === 0` 反推。
 */
export type FileShareViewerUi = FileShareViewerOptions;

export interface ShareExpiryPayload {
  mode: 'preset' | 'custom' | 'permanent';
  preset?: string;
  value?: number;
  unit?: 'hour' | 'day';
}

export interface CreateFileSharePayload {
  /**
   * 工作区路径。与 `artifact_id` 二选一。
   *
   * 产物（生成的图片/导出件）落盘在 `<user_key>/generated/` 下，但工具交给前端的只有
   * `download_url`，路径从没出过后端——所以产物场景改传 ID，由后端反查路径。
   */
  path?: string;
  /** 产物 ID（download_url 里的 32 位 hex）。 */
  artifact_id?: string;
  access_mode: 'public' | 'secret';
  secret?: string;
  expiry?: ShareExpiryPayload;
  watermark_enabled?: boolean;
  /** 内容模式，缺省 snapshot（服务端同样以 snapshot 兜底）。 */
  content_mode?: FileShareContentMode;
  /** 访客页展示项；缺省即标准页。 */
  viewer_options?: FileShareViewerOptions;
}

export type FileShareSourceScope = 'personal' | 'team';
export type FileShareKind = 'file' | 'directory';

export interface FileShareItem {
  share_id: string;
  /** 相对分享人工作区根（personal）或团队空间根（team）的路径。 */
  rel_path?: string;
  /** 来源：个人工作区 / 团队空间；老数据缺省按 personal 解释。 */
  source_scope?: FileShareSourceScope;
  /** 团队空间 id（source_scope=team 时有值）。 */
  team_space_id?: string | null;
  /** 分享的是单文件还是整个目录；老数据缺省按 file 解释。 */
  share_kind?: FileShareKind;
  /** 内容模式；老数据没有该字段时按 snapshot 解释。 */
  content_mode?: FileShareContentMode;
  viewer_options?: FileShareViewerOptions;
  /** 源文件大小或修改时间已变、快照可能已落后（仅提示，不做安全判定）。 */
  source_changed?: boolean;
  /** 源文件已删除或移出工作区。 */
  source_missing?: boolean;
  file_name: string;
  file_ext: string;
  file_size: number;
  mime_type: string;
  access_mode: 'public' | 'secret';
  watermark_enabled?: boolean;
  /** 明文密码：创建响应里一定会带，列表接口能解密就带，解不开为 null。 */
  secret: string | null;
  status: 'active' | 'expired' | 'revoked';
  url: string;
  expires_at: string | null;
  created_at: string | null;
  revoked_at: string | null;
  download_count: number;
  last_downloaded_at: string | null;
  /** 在线预览次数：后端每渲染一次链接就 +1（file_shares.view_count） */
  view_count?: number;
  last_viewed_at?: string | null;
}

export interface FileShareListResponse {
  total: number;
  items: FileShareItem[];
}

export interface FileShareMeta {
  share_id: string;
  file_name: string;
  file_ext: string;
  file_size: number;
  mime_type: string;
  access_mode: 'public' | 'secret';
  watermark_enabled?: boolean;
  status: 'active' | 'expired' | 'revoked';
  expires_at: string | null;
  created_at: string | null;
  owner_display: string;
  /** 内容模式：决定页脚写「只读快照 · 冻结于 …」还是「内容跟随源文件更新」。 */
  content_mode?: FileShareContentMode;
  /** 纯前端渲染项（后端裁不掉的那两个）。 */
  viewer_ui?: FileShareViewerUi;
  view_count: number;
  download_count: number;
  /**
   * 呈现方式由后端决定（`classify_preview_kind`），前端不重复一套扩展名清单。
   * 两边各写一套「哪些算文本」，迟早出现「列表说能看、打开变下载」。
   */
  preview_kind: FilePreviewKind;
  /** 来源 / 种类：目录分享走独立的「目录整站」视图。 */
  source_scope?: FileShareSourceScope;
  share_kind?: FileShareKind;
  team_space_id?: string | null;
  /** 目录分享：根目录 index 相对分享根的路径（没有入口页时为 null）。 */
  entry_path?: string | null;
  /** 是否允许开启 `/site/` 整站同目录资源预览（仅非工作区根目录的 HTML 为 true）。 */
  site_preview_enabled?: boolean;
  /** 分享人本人免密码打开加密 HTML 站点时，后端签发的短期路径令牌（走 `/site-t/{token}/`）。 */
  site_token?: string | null;
  /** 请求带有效登录态且为分享人本人时为 true，前端据此跳过密码卡片。 */
  is_owner?: boolean;
}

/** html 进沙箱 iframe；svg/image 用 <img>；pdf 用 iframe；text 拉文本渲染；download 只能下载。 */
export type FilePreviewKind = 'html' | 'svg' | 'image' | 'pdf' | 'text' | 'download' | 'directory';

export interface FileShareTextResult {
  content: string;
  truncated: boolean;
  max_bytes: number;
  file: FileShareMeta;
}

export interface FileShareUnlockResult {
  token: string;
  expires_in: number;
}

export type AuthHeaders = () => Record<string, string> | undefined;

function ownerHeaders(getHeaders?: AuthHeaders): Record<string, string> {
  return { ...(getHeaders?.() || {}) };
}

/** 创建文件分享（所有者）。 */
export async function createFileShare(
  payload: CreateFileSharePayload,
  getHeaders?: AuthHeaders,
): Promise<FileShareItem> {
  const resp = await request.post<StandardResponse<FileShareItem>>(
    '/api/portal/file-shares',
    payload,
    { headers: ownerHeaders(getHeaders) },
  );
  return resp.data.data;
}

/** 我分享出去的文件链接（所有者）。 */
export async function listFileShares(
  params: {
    include_revoked?: boolean;
    rel_path?: string;
    source_scope?: FileShareSourceScope;
    team_space_id?: string;
  } = {},
  getHeaders?: AuthHeaders,
): Promise<FileShareListResponse> {
  const resp = await request.get<StandardResponse<FileShareListResponse>>(
    '/api/portal/file-shares',
    { params, headers: ownerHeaders(getHeaders) },
  );
  return resp.data.data;
}

/** 作废文件分享（所有者，幂等）。 */
export async function revokeFileShare(
  shareId: string,
  getHeaders?: AuthHeaders,
): Promise<boolean> {
  const resp = await request.post<StandardResponse<{ revoked?: boolean }>>(
    `/api/portal/file-shares/${encodeURIComponent(shareId)}/revoke`,
    {},
    { headers: ownerHeaders(getHeaders) },
  );
  return Boolean(resp.data.data?.revoked);
}

/** 续期文件分享（所有者）：只更新到期时间，链接、密码与内容模式不变。 */
export async function renewFileShare(
  shareId: string,
  expiry: ShareExpiryPayload,
  getHeaders?: AuthHeaders,
): Promise<FileShareItem> {
  const resp = await request.post<StandardResponse<FileShareItem>>(
    `/api/portal/file-shares/${encodeURIComponent(shareId)}/renew`,
    { expiry },
    { headers: ownerHeaders(getHeaders) },
  );
  return resp.data.data;
}

/**
 * 切换某条分享的内容模式。
 *
 * `live → snapshot` 在服务端会以**此刻**的文件内容重新冻结（重算大小与指纹），链接不变；
 * 文件已不在时返回 409。`snapshot → live` 只改字段。
 */
export async function updateFileShareContentMode(
  shareId: string,
  contentMode: FileShareContentMode,
  getHeaders?: AuthHeaders,
): Promise<FileShareItem> {
  const resp = await request.post<StandardResponse<FileShareItem>>(
    `/api/portal/file-shares/${encodeURIComponent(shareId)}/content-mode`,
    { content_mode: contentMode },
    { headers: ownerHeaders(getHeaders) },
  );
  return resp.data.data;
}

/** 访客读取元信息：不计数，用于判断是否需要密码。 */
export async function fetchFileShareMeta(shareId: string): Promise<FileShareMeta> {
  const resp = await visitorClient.get<StandardResponse<FileShareMeta>>(
    `/api/v1/share/file/${encodeURIComponent(shareId)}`,
  );
  return resp.data.data;
}

/**
 * 拉取文本内容供页内渲染。
 *
 * 走 JSON 而不是直接读原始字节：能拿到 `truncated` 标记，也避免浏览器把 `.md`
 * 当纯文本附件下载。超过 2 MB 后端只返回前 2 MB 并置位 `truncated`。
 */
export async function fetchFileShareText(
  shareId: string,
  token?: string,
): Promise<FileShareTextResult> {
  const resp = await visitorClient.get<StandardResponse<FileShareTextResult>>(
    `/api/v1/share/file/${encodeURIComponent(shareId)}/text`,
    { headers: token ? { 'X-Share-Token': token } : {} },
  );
  return resp.data.data;
}

/**
 * 页内渲染的来源地址（html / 图片 / pdf 的 iframe 或 <img> 用它）。
 *
 * 令牌只能走 query：`<iframe src>` 与 `<img src>` 都无法自定义请求头。
 */
export function sharedFileRawUrl(shareId: string, token?: string): string {
  const base = `/api/v1/share/file/${encodeURIComponent(shareId)}/raw`;
  return token ? `${base}?token=${encodeURIComponent(token)}` : base;
}

/**
 * 分享 HTML 的「站点入口」地址：同目录的 css / js / json / 图片随相对引用一起加载。
 *
 * - 公开分享：`/api/v1/share/file/{shareId}/site/`
 * - 加密分享（带短期令牌）：`/api/v1/share/file/{shareId}/site-t/{token}/`
 *   把短期令牌放进路径段而不是 query，iframe 内的相对引用 `./css/style.css`、
 *   `./js/app.js` 会自动保留令牌前缀，不再因丢 query 导致资源 401。
 */
export function sharedFileSiteUrl(shareId: string, token?: string): string {
  const encodedId = encodeURIComponent(shareId);
  if (token) {
    return `/api/v1/share/file/${encodedId}/site-t/${encodeURIComponent(token)}/`;
  }
  return `/api/v1/share/file/${encodedId}/site/`;
}

/** 目录分享：相对分享根的一个文件 / 子目录的站内地址（逐段编码，保留 /）。 */
export function sharedFileSiteAssetUrl(shareId: string, relPath: string, token?: string): string {
  const base = sharedFileSiteUrl(shareId, token);
  const encoded = String(relPath || '')
    .split('/')
    .filter(Boolean)
    .map(encodeURIComponent)
    .join('/');
  return encoded ? `${base}${encoded}` : base;
}

/** 目录分享：按 rel_path 的正式下载 URL（走 allow_download 门控 + 下载计数）。 */
export function sharedFileDirectoryDownloadUrl(shareId: string, relPath: string, token?: string): string {
  const encoded = String(relPath || '')
    .split('/')
    .filter(Boolean)
    .map(encodeURIComponent)
    .join('/');
  const base = `/api/v1/share/file/${encodeURIComponent(shareId)}/download-file/${encoded}`;
  return token ? `${base}?token=${encodeURIComponent(token)}` : base;
}

export interface FileShareDirectoryEntry {
  name: string;
  rel_path: string;
  is_dir: boolean;
  size: number;
  preview_kind: FilePreviewKind;
  /** 子目录的 index 路径（相对分享根）；无入口页为 null。 */
  entry_path?: string | null;
}

export interface FileShareDirectoryResult {
  path: string;
  entry_path: string | null;
  entries: FileShareDirectoryEntry[];
  truncated: boolean;
  total: number;
}

/** 目录分享：列某个相对目录（默认根）的文件清单。 */
export async function fetchFileShareDirectory(
  shareId: string,
  path = '',
  token?: string,
): Promise<FileShareDirectoryResult> {
  const resp = await visitorClient.get<StandardResponse<FileShareDirectoryResult>>(
    `/api/v1/share/file/${encodeURIComponent(shareId)}/directory`,
    {
      params: { path },
      headers: token ? { 'X-Share-Token': token } : {},
    },
  );
  return resp.data.data;
}

/** 目录分享：HEAD 探测令牌有效性（不计浏览次数）。 */
export async function probeFileShareDirectory(
  shareId: string,
  token?: string,
): Promise<void> {
  await visitorClient.head(`/api/v1/share/file/${encodeURIComponent(shareId)}/directory`, {
    params: { path: '' },
    headers: token ? { 'X-Share-Token': token } : {},
  });
}

/** 访客用访问密码换短期令牌（可能 401 密码错 / 429 尝试过多 / 404 已失效）。 */
export async function unlockFileShare(
  shareId: string,
  secret: string,
): Promise<FileShareUnlockResult> {
  const resp = await visitorClient.post<StandardResponse<FileShareUnlockResult>>(
    `/api/v1/share/file/${encodeURIComponent(shareId)}/unlock`,
    { secret },
  );
  return resp.data.data;
}

/**
 * 拼下载地址，交给浏览器直接打开。
 *
 * 令牌走 query 而不是请求头：浏览器直接打开链接时无法自定义请求头，而下载接口已经支持
 * `?token=`。代价是令牌会进入浏览器历史——令牌本身就是短期（≤12 小时）且绑 share_id 的，
 * 这个取舍与会话分享「令牌走请求头」不同，是因为下载场景根本没有得选。
 */
export function downloadSharedFileUrl(shareId: string, token?: string): string {
  const base = `/api/v1/share/file/${encodeURIComponent(shareId)}/download`;
  return token ? `${base}?token=${encodeURIComponent(token)}` : base;
}
