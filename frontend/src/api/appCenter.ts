import axios from '../utils/axios'
import {
  resolveStatusBadge,
  type AppCenterCapability,
  type AppCenterIcon,
  type AppCenterItem,
  type AppCenterTone,
} from '../constants/appCenterCatalog'

export type AppListingStatus = 'draft' | 'published' | 'unpublished'
export type AppOpenMode = 'route' | 'tab' | 'iframe'
export type AppVisibilityMode = 'all' | 'dept' | 'role'

export interface AppCenterRecord {
  app_id: string
  name: string
  path: string
  runtime_enabled: boolean
  listing_status?: AppListingStatus | string
  bound_agent_id?: string | null
  open_permission?: string
  openable?: boolean
  description?: string | null
  full_description?: string | null
  category?: string | null
  keywords?: string[]
  capabilities?: string[]
  icon?: string | null
  tone?: string | null
  publisher?: string | null
  permissions_hint?: string | null
  sort_order?: number
  status_badge?: string
  app_type?: string | null
  external_url?: string | null
  invoke_timeout_seconds?: number | null
  open_mode?: AppOpenMode | string | null
  visibility_mode?: AppVisibilityMode | string | null
  visibility_scope?: string | null
  sso_enabled?: boolean
  version_label?: string | null
}

export interface AppCenterAdminStats {
  total: number
  published: number
  pending: number
  unpublished: number
  runtime_off: number
}

export interface DeveloperPublishPayload {
  name: string
  external_url: string
  description?: string | null
  full_description?: string | null
  category?: string | null
  publisher?: string | null
  version_label?: string | null
  open_mode?: AppOpenMode
  visibility_mode?: AppVisibilityMode
  visibility_scope?: string | null
  sso_enabled?: boolean
  app_id?: string | null
}

export interface AdminCreateAppPayload {
  app_id: string
  name: string
  path: string
  description?: string | null
  category?: string | null
  icon?: string | null
  tone?: string | null
}

export interface AdminUpdateMetaPayload {
  name?: string
  description?: string | null
  category?: string | null
  icon?: string | null
  tone?: string | null
}

export interface AppCenterListData {
  items: AppCenterRecord[]
  permission_codes?: { open: string; manage: string }
}

export interface AppExecutionListItem {
  execution_id: string
  app_id: string
  agent_id?: string | null
  status: string
  created_at?: string | null
  finished_at?: string | null
}

export interface AppInvokeStartResult {
  ok: boolean
  app_id: string
  agent_id?: string | null
  status: string
  execution_id: string
  outcome?: { state?: string }
}

export interface AppInvokeResult {
  ok: boolean
  app_id?: string
  agent_id?: string | null
  status: string
  execution_id: string
  content?: string
  conversation_id?: string | null
  trace_id?: string | null
  error_code?: string | null
  message?: string | null
  outcome?: { state?: string; error?: string | null; summary?: string }
}

export interface ExternalLaunchTicket {
  ticket: string
  external_url: string
  expires_in: number
  launch_url: string
}

export interface AppCenterAuditItem {
  id: number
  app_id: string
  action: string
  user_id?: number | null
  user_name?: string | null
  status_code: number
  detail?: Record<string, unknown> | null
  created_at?: string | null
}

/** 管理台「开放与安全」。GET 兼容 packs/allowlist 与 capability_packs/ip_allowlist。 */
export interface AppOpenSecurity {
  capability_packs: string[]
  ip_allowlist: string[]
  app_secret_prefix: string | null
  has_secret: boolean
  runtime_enabled: boolean
  security_complete: boolean
}

export interface AppOpenSecurityUpdate {
  capability_packs: string[]
  ip_allowlist: string[]
}

export interface AppOpenSecretRotateResult {
  app_secret: string
}

export const appCenterApi = {
  async listApps(): Promise<AppCenterListData> {
    const { data } = await axios.get('/api/portal/app-center/apps')
    return unwrapAppCenterList(data)
  },
  async adminListApps(): Promise<AppCenterListData> {
    const { data } = await axios.get('/api/portal/app-center/admin/apps')
    return unwrapAppCenterList(data)
  },
  async adminListAudit(params?: { app_id?: string; limit?: number }): Promise<{ items: AppCenterAuditItem[] }> {
    const { data } = await axios.get('/api/portal/app-center/admin/audit', { params })
    const body = data?.data ?? data
    const items = Array.isArray(body?.items) ? (body.items as AppCenterAuditItem[]) : []
    return { items }
  },
  async adminListAuditByApp(appId: string, limit?: number): Promise<{ items: AppCenterAuditItem[] }> {
    return appCenterApi.adminListAudit({ app_id: appId, limit })
  },
  async adminGetApp(appId: string): Promise<AppCenterRecord> {
    const { data } = await axios.get(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}`,
    )
    return (data?.data ?? data) as AppCenterRecord
  },
  async adminCreateApp(payload: AdminCreateAppPayload): Promise<AppCenterRecord> {
    const { data } = await axios.post('/api/portal/app-center/admin/apps', payload)
    return (data?.data ?? data) as AppCenterRecord
  },
  async adminUpdateMeta(appId: string, payload: AdminUpdateMetaPayload): Promise<AppCenterRecord> {
    const { data } = await axios.patch(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/meta`,
      payload,
    )
    return (data?.data ?? data) as AppCenterRecord
  },
  async adminStats(): Promise<AppCenterAdminStats> {
    const { data } = await axios.get('/api/portal/app-center/admin/stats')
    const body = (data?.data ?? data) as AppCenterAdminStats
    return {
      total: Number(body?.total || 0),
      published: Number(body?.published || 0),
      pending: Number(body?.pending || 0),
      unpublished: Number(body?.unpublished || 0),
      runtime_off: Number(body?.runtime_off || 0),
    }
  },
  async adminReview(appId: string, action: 'approve' | 'reject'): Promise<AppCenterRecord> {
    const { data } = await axios.post(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/review`,
      { action },
    )
    return (data?.data ?? data) as AppCenterRecord
  },
  async publishApp(payload: DeveloperPublishPayload): Promise<AppCenterRecord> {
    const { data } = await axios.post('/api/portal/app-center/apps/publish', payload)
    return (data?.data ?? data) as AppCenterRecord
  },
  async setRuntime(appId: string, runtime_enabled: boolean): Promise<AppCenterRecord> {
    const { data } = await axios.patch(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/runtime`,
      { runtime_enabled },
    )
    return (data?.data ?? data) as AppCenterRecord
  },
  async setListing(appId: string, listing_status: AppListingStatus): Promise<AppCenterRecord> {
    const { data } = await axios.patch(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/listing`,
      { listing_status },
    )
    return (data?.data ?? data) as AppCenterRecord
  },
  async setBinding(appId: string, bound_agent_id: string | null): Promise<AppCenterRecord> {
    const { data } = await axios.patch(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/binding`,
      { bound_agent_id },
    )
    return (data?.data ?? data) as AppCenterRecord
  },
  async listExecutions(appId: string, limit?: number): Promise<{ items: AppExecutionListItem[] }> {
    const { data } = await axios.get(
      `/api/portal/app-center/apps/${encodeURIComponent(appId)}/executions`,
      { params: limit ? { limit } : undefined },
    )
    const body = data?.data ?? data
    const items = Array.isArray(body?.items) ? (body.items as AppExecutionListItem[]) : []
    return { items }
  },
  async invokeApp(
    appId: string,
    payload?: { prompt?: string | null; agent_id?: string | null },
  ): Promise<AppInvokeStartResult> {
    const { data } = await axios.post(
      `/api/portal/app-center/apps/${encodeURIComponent(appId)}/invoke`,
      payload ?? {},
    )
    return (data?.data ?? data) as AppInvokeStartResult
  },
  async getInvokeResult(appId: string, executionId: string): Promise<AppInvokeResult> {
    const { data } = await axios.get(
      `/api/portal/app-center/apps/${encodeURIComponent(appId)}/invoke/${encodeURIComponent(executionId)}`,
    )
    return (data?.data ?? data) as AppInvokeResult
  },
  async listMyExecutions(limit?: number): Promise<{ items: AppExecutionListItem[] }> {
    const { data } = await axios.get('/api/portal/app-center/executions', {
      params: limit ? { limit } : undefined,
    })
    const body = data?.data ?? data
    const items = Array.isArray(body?.items) ? (body.items as AppExecutionListItem[]) : []
    return { items }
  },
  async createExternalTicket(appId: string): Promise<ExternalLaunchTicket> {
    const { data } = await axios.post(
      `/api/portal/app-center/apps/${encodeURIComponent(appId)}/external-ticket`,
    )
    return (data?.data ?? data) as ExternalLaunchTicket
  },
  async getOpenSecurity(appId: string): Promise<AppOpenSecurity> {
    const { data } = await axios.get(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/open-security`,
    )
    return normalizeOpenSecurity(data)
  },
  async putOpenSecurity(appId: string, payload: AppOpenSecurityUpdate): Promise<AppOpenSecurity> {
    const { data } = await axios.put(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/open-security`,
      {
        capability_packs: payload.capability_packs,
        ip_allowlist: payload.ip_allowlist,
      },
    )
    return normalizeOpenSecurity(data)
  },
  async rotateOpenSecret(appId: string): Promise<AppOpenSecretRotateResult> {
    const { data } = await axios.post(
      `/api/portal/app-center/admin/apps/${encodeURIComponent(appId)}/open-security/secret/rotate`,
    )
    const body = (data?.data ?? data) as { app_secret?: string }
    return { app_secret: String(body?.app_secret || '') }
  },
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  const out: string[] = []
  for (const item of value) {
    const text = String(item ?? '').trim()
    if (!text || seen.has(text)) continue
    seen.add(text)
    out.push(text)
  }
  return out
}

function firstStringList(obj: Record<string, unknown>, keys: string[]): string[] | undefined {
  for (const key of keys) {
    if (Array.isArray(obj[key])) return asStringList(obj[key])
  }
  return undefined
}

/** 把开放安全响应收成固定字段；缺列表时不编造。 */
export function normalizeOpenSecurity(raw: unknown): AppOpenSecurity {
  const root = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {}
  const nested = root.data && typeof root.data === 'object' ? (root.data as Record<string, unknown>) : root
  const capability_packs = firstStringList(nested, ['capability_packs', 'packs', 'open_capability_packs']) ?? []
  const ip_allowlist = firstStringList(nested, ['ip_allowlist', 'allowlist', 'app_ip_allowlist']) ?? []
  const prefixRaw = nested.app_secret_prefix ?? nested.prefix ?? nested.secret_prefix
  const app_secret_prefix = String(prefixRaw ?? '').trim() || null
  const has_secret = Boolean(nested.has_secret ?? nested.has_app_secret)
  const runtime_enabled = Boolean(nested.runtime_enabled)
  const security_complete = 'security_complete' in nested
    ? Boolean(nested.security_complete)
    : has_secret && runtime_enabled && capability_packs.length > 0 && ip_allowlist.length > 0
  return {
    capability_packs,
    ip_allowlist,
    app_secret_prefix,
    has_secret,
    runtime_enabled,
    security_complete,
  }
}

export function unwrapAppCenterList(raw: unknown): AppCenterListData {
  if (!raw || typeof raw !== 'object') return { items: [] }
  const obj = raw as Record<string, unknown>
  if (Array.isArray(obj.items)) return obj as unknown as AppCenterListData
  if (obj.data && typeof obj.data === 'object' && Array.isArray((obj.data as AppCenterListData).items)) {
    return obj.data as AppCenterListData
  }
  return { items: [] }
}

const TONES = new Set(['blue', 'emerald', 'amber', 'slate'])
const ICONS = new Set(['approval', 'chart', 'inbox', 'tools'])

/** 把服务端 catalog 行映射为目录卡片模型。 */
export function mapRecordToAppCenterItem(row: AppCenterRecord): AppCenterItem {
  const tone = TONES.has(String(row.tone || '')) ? (row.tone as AppCenterTone) : 'slate'
  const icon = ICONS.has(String(row.icon || '')) ? (row.icon as AppCenterIcon) : 'tools'
  const caps = (row.capabilities || []).filter(
    (c): c is AppCenterCapability => c === 'Agent' || c === '事件',
  )
  const status = resolveStatusBadge(row)
  const openable = status !== '停用' && row.openable !== false
  return {
    id: row.app_id,
    name: row.name,
    description: row.description || '',
    fullDescription: row.full_description || row.description || '',
    category: row.category || '未分类',
    keywords: row.keywords || [],
    status,
    capabilities: caps,
    publisher: row.publisher || '平台内置',
    permissionsHint: row.permissions_hint || '打开与调用须具备可开权限，并受运行启停约束。',
    path: row.path.startsWith('/') ? row.path : `/${row.path}`,
    tone,
    icon,
    openable,
    app_type: row.app_type || 'internal',
    external_url: row.external_url || null,
  }
}
