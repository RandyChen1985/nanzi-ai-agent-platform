import axios from '../utils/axios'

export type DispatchMode = 'direct' | 'orchestrated'
export type IpPolicyAction = 'allow' | 'deny'

export interface IpPolicyRule {
  pattern: string
  action: IpPolicyAction
}

export interface EventSource {
  id: string
  source_key: string
  name: string
  description?: string | null
  enabled: boolean
  verify_header: string
  /** HMAC header prefix (e.g. sha256=); null/empty = no prefix. */
  verify_prefix?: string | null
  /** Masked on GET (e.g. plaintext:********); raw only from rotate once. */
  secret_ref?: string | null
  mapping_spec?: Record<string, any> | null
  mapping_draft?: Record<string, any> | null
  /** Platform user used when the dispatch worker calls the target agent. */
  owner_user_id?: number | null
  /** null / [] = 未配置，入站与查结局均拒绝。 */
  ip_policy?: IpPolicyRule[] | null
  created_at?: string | null
  updated_at?: string | null
}

export interface EventRoute {
  id: string
  source_key?: string | null
  type_pattern: string
  dispatch_mode: DispatchMode | string
  target_agent_id: string
  priority: number
  enabled: boolean
  created_at?: string | null
  updated_at?: string | null
}

export interface InboundEvent {
  id: string
  source_key: string
  external_id: string
  type: string
  subject?: string | null
  summary?: string | null
  detail?: string | null
  link?: string | null
  status: string
  route_hits?: any
  dispatch?: any
  raw_hash?: string | null
  raw_preview?: string | null
  created_at?: string | null
  updated_at?: string | null
  outcome_query_count?: number
  outcome_query_last_at?: string | null
}

export interface OutcomeQueryLog {
  id: string
  http_status: number
  deny_reason?: string | null
  matched_rule?: string | null
  event_status?: string | null
  client_ip?: string | null
  user_agent?: string | null
  created_at?: string | null
}

export interface MappingAssistResult {
  mapping_draft: Record<string, any>
  verify_header?: string | null
  verify_prefix?: string | null
  notes?: string | null
  discarded_fields?: string[]
  source: EventSource
}

export interface DryRunResult {
  ignored: boolean
  events: Array<{
    external_id?: string | null
    type: string
    subject?: string | null
    summary?: string | null
    detail?: string | null
    link?: string | null
  }>
  routed: string[]
  verified?: boolean | null
  persisted_event_id?: string | null
  queued: boolean
}

export interface IntegrationProbeStep {
  id: string
  ok: boolean
  title: string
  detail: string
  skipped?: boolean
}

export interface IntegrationProbeResult {
  ok: boolean
  steps: IntegrationProbeStep[]
  event_id?: string | null
  probe_external_id?: string | null
}

export interface SecretRotateResult {
  secret: string
  secret_ref: string
  note?: string
  follow_up?: string
}

/** 事件来源 MD 配置中的单条路由（预览 / 应用共用）。 */
export interface SourceMdRouteDoc {
  type_pattern: string
  dispatch_mode?: DispatchMode | string
  target_agent_id: string
  priority?: number
  enabled?: boolean
}

/**
 * 事件来源 MD 解析后的结构化文档。
 * 后端可能以 frontmatter 扁平字段返回，也可能嵌套 verify；UI 两侧都兼容。
 */
export interface SourceMdDocument {
  schema?: string
  source_key: string
  name: string
  description?: string | null
  enabled?: boolean
  verify_header?: string
  verify_prefix?: string | null
  verify?: {
    header?: string
    prefix?: string | null
    secret?: Record<string, any>
  }
  secret?: Record<string, any>
  mapping?: Record<string, any> | null
  routes?: SourceMdRouteDoc[]
}

export interface SourceMdPreviewResult {
  document: SourceMdDocument
  warnings: string[]
}

export interface SourceMdApplyResult {
  source: EventSource
  routes: EventRoute[]
  warnings: string[]
}

type ListData<T> = { items: T[]; total: number }

function unwrapData<T>(res: { data: { data: T } }): T {
  return res.data.data
}

export const eventIngressApi = {
  listSources: (params?: { enabled?: boolean }) =>
    axios
      .get<{ data: ListData<EventSource> }>('/api/portal/event-sources', { params })
      .then(unwrapData),

  getSource: (id: string) =>
    axios.get<{ data: EventSource }>(`/api/portal/event-sources/${id}`).then(unwrapData),

  createSource: (payload: {
    source_key: string
    name: string
    description?: string
    enabled?: boolean
    verify_header?: string
    verify_prefix?: string | null
  }) =>
    axios.post<{ data: EventSource }>('/api/portal/event-sources', payload).then(unwrapData),

  updateSource: (
    id: string,
    payload: Partial<{
      name: string
      description: string | null
      enabled: boolean
      verify_header: string
      verify_prefix: string | null
      ip_policy: IpPolicyRule[] | null
    }>,
  ) =>
    axios
      .patch<{ data: EventSource }>(`/api/portal/event-sources/${id}`, payload)
      .then(unwrapData),

  deleteSource: (id: string) =>
    axios.delete<{ data: EventSource }>(`/api/portal/event-sources/${id}`).then(unwrapData),

  rotateSecret: (id: string) =>
    axios
      .post<{ data: SecretRotateResult }>(`/api/portal/event-sources/${id}/secret/rotate`)
      .then(unwrapData),

  saveMappingDraft: (id: string, mapping_draft: Record<string, any>) =>
    axios
      .put<{ data: EventSource }>(`/api/portal/event-sources/${id}/mapping/draft`, {
        mapping_draft,
      })
      .then(unwrapData),

  publishMapping: (id: string) =>
    axios
      .post<{ data: EventSource }>(`/api/portal/event-sources/${id}/mapping/publish`)
      .then(unwrapData),

  assistMapping: (
    id: string,
    payload: {
      sample_body: Record<string, any>
      sample_headers?: Record<string, string>
      user_hint?: string
    },
  ) =>
    axios
      .post<{ data: MappingAssistResult }>(
        `/api/portal/event-sources/${id}/mapping/assist`,
        payload,
      )
      .then(unwrapData),

  dryRun: (
    id: string,
    payload: {
      body: Record<string, any>
      headers?: Record<string, string>
      persist?: boolean
      enqueue?: boolean
      verify?: boolean
      use_draft?: boolean
    },
  ) =>
    axios
      .post<{ data: DryRunResult }>(`/api/portal/event-sources/${id}/dry-run`, payload)
      .then(unwrapData),

  /** 管理员一键验通：IP / 入站 / 路由 / 查结局（不等待 Agent done）。 */
  integrationProbe: (id: string, payload?: { body?: Record<string, any> }) =>
    axios
      .post<{ data: IntegrationProbeResult }>(
        `/api/portal/event-sources/${id}/integration-probe`,
        payload || {},
      )
      .then(unwrapData),

  /** 导出为 Markdown 文本；默认脱敏密钥，readable 默认开。 */
  exportMarkdown: (
    id: string,
    params?: { include_secret?: boolean; readable?: boolean },
  ) =>
    axios
      .get<string>(`/api/portal/event-sources/${id}/export.md`, {
        params: {
          include_secret: params?.include_secret ? 1 : 0,
          readable: params?.readable === false ? 0 : 1,
        },
        responseType: 'text',
        transformResponse: [(data) => data],
      })
      .then((res) => {
        const raw = res.data as unknown
        if (typeof raw === 'string') return raw
        if (raw && typeof raw === 'object' && 'data' in (raw as object)) {
          const inner = (raw as { data: unknown }).data
          if (typeof inner === 'string') return inner
        }
        return String(raw ?? '')
      }),

  /** 解析 MD 预览（不写库）。 */
  previewImport: (payload: { markdown: string; use_ai?: boolean }) =>
    axios
      .post<{ data: SourceMdPreviewResult }>('/api/portal/event-sources/import/preview', payload)
      .then(unwrapData),

  /** 确认应用 MD：映射写入 draft，路由 upsert。 */
  applyImport: (payload: {
    markdown?: string
    document?: SourceMdDocument
    use_ai?: boolean
    keep_enabled?: boolean
  }) =>
    axios
      .post<{ data: SourceMdApplyResult }>('/api/portal/event-sources/import/apply', payload)
      .then(unwrapData),

  listRoutes: (params?: { source_key?: string; enabled?: boolean }) =>
    axios
      .get<{ data: ListData<EventRoute> }>('/api/portal/event-routes', { params })
      .then(unwrapData),

  createRoute: (payload: {
    source_key?: string | null
    type_pattern: string
    dispatch_mode?: DispatchMode
    target_agent_id: string
    priority?: number
    enabled?: boolean
  }) =>
    axios.post<{ data: EventRoute }>('/api/portal/event-routes', payload).then(unwrapData),

  updateRoute: (
    id: string,
    payload: Partial<{
      source_key: string | null
      type_pattern: string
      dispatch_mode: DispatchMode
      target_agent_id: string
      priority: number
      enabled: boolean
    }>,
  ) =>
    axios.patch<{ data: EventRoute }>(`/api/portal/event-routes/${id}`, payload).then(unwrapData),

  deleteRoute: (id: string) =>
    axios.delete<{ data: EventRoute }>(`/api/portal/event-routes/${id}`).then(unwrapData),

  listInboundEvents: (params?: {
    source_key?: string
    status?: string
    q?: string
    type?: string
    page?: number
    size?: number
  }) =>
    axios
      .get<{ data: ListData<InboundEvent> }>('/api/portal/inbound-events', { params })
      .then(unwrapData),

  getInboundEvent: (id: string) =>
    axios.get<{ data: InboundEvent }>(`/api/portal/inbound-events/${id}`).then(unwrapData),

  listOutcomeQueries: (eventId: string, params?: { page?: number; size?: number }) =>
    axios
      .get<{ data: ListData<OutcomeQueryLog> }>(
        `/api/portal/inbound-events/${encodeURIComponent(eventId)}/outcome-queries`,
        { params },
      )
      .then(unwrapData),

  replayInboundEvent: (id: string) =>
    axios
      .post<{ data: InboundEvent }>(`/api/portal/inbound-events/${id}/replay`)
      .then(unwrapData),

  stopInboundEvent: (id: string) =>
    axios
      .post<{ data: InboundEvent }>(`/api/portal/inbound-events/${id}/stop`)
      .then(unwrapData),

  retriggerInboundEvent: (id: string) =>
    axios
      .post<{ data: InboundEvent }>(`/api/portal/inbound-events/${id}/re-trigger`)
      .then(unwrapData),

  deleteInboundEvent: (id: string) =>
    axios
      .delete<{ data: { deleted: string } }>(`/api/portal/inbound-events/${id}`)
      .then(unwrapData),

  batchActionInboundEvents: (
    action: 'replay' | 'stop' | 're-trigger' | 'delete',
    ids: string[],
  ) =>
    axios
      .post<{
        data: { succeeded: string[]; failed: Array<{ id: string; error: string }> }
      }>('/api/portal/inbound-events/batch-action', { action, ids })
      .then(unwrapData),
}

/** 公开 ingest 路径（相对站内 origin 拼接后展示 / 复制）。 */
export function buildIngestPath(sourceKey: string): string {
  return `/api/v1/events/in/${encodeURIComponent(sourceKey)}`
}

export function buildIngestUrl(sourceKey: string, origin = window.location.origin): string {
  return `${origin}${buildIngestPath(sourceKey)}`
}

/** 公开结局查询路径（Bearer 鉴权，event 为入站应答中的平台事件编号）。 */
export function buildOutcomePath(eventId: string): string {
  return `/api/v1/events/${encodeURIComponent(eventId)}`
}

export function buildOutcomeUrl(eventId: string, origin = window.location.origin): string {
  return `${origin}${buildOutcomePath(eventId)}`
}

export const DISPATCH_MODE_LABELS: Record<DispatchMode, string> = {
  direct: '指定智能体执行',
  orchestrated: '编排协作（可委派）',
}
