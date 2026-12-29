import type { InjectionKey, Ref } from "vue"

export const WORKBENCH_REFRESH_TOKEN_KEY: InjectionKey<Ref<number>> = Symbol(
  "workbench-refresh-token",
)

export type WorkbenchMode = "active" | "quiet" | "new_user"
export type WorkbenchSourceState = "ok" | "empty" | "error"

export interface WorkbenchTarget {
  task_id?: number | string
  run_id?: number | string
  report_id?: string
  conversation_id?: string
  agent_id?: string
  scenario_id?: string
  trace_id?: string
  artifact_id?: string
  download_url?: string
  filename?: string
}

export interface WorkbenchItem {
  id: string
  business_key?: string
  type: string
  title: string
  subtitle?: string
  occurred_at?: string
  next_run_at?: string
  status?: string
  severity?: string
  execution_time_ms?: number | null
  action: string
  source?: string
  target: WorkbenchTarget
}

export interface WorkbenchAgent {
  id: string
  name: string
  description?: string
  /** 智能体自己的头像；空字符串表示未配置，卡片回退到名称首字 */
  avatar_url?: string
  execution_count?: number
  action: "open_agent"
  target: WorkbenchTarget
}

export interface WorkbenchScenario {
  id: string
  name: string
  description?: string
  category?: string
  recommended?: boolean
  available: boolean
  action: "open_scenario"
  target: WorkbenchTarget
}

export interface WorkbenchPersonalResource {
  key: string
  label: string
  value: number
  unit: string
  tab: string
  status: WorkbenchSourceState
}

export interface WorkbenchHomePayload {
  mode: WorkbenchMode
  attention: WorkbenchItem[]
  latest_results: WorkbenchItem[]
  resume_items: WorkbenchItem[]
  recent_tasks: WorkbenchItem[]
  favorite_agents: WorkbenchAgent[]
  recommended_scenarios: WorkbenchScenario[]
  running_items: WorkbenchItem[]
  next_scheduled_item: WorkbenchItem | null
  personal_resources: WorkbenchPersonalResource[]
  source_status: Record<string, WorkbenchSourceState>
  generated_at: string
}

// ==================== 自定义工作台（方案 A · 12 栏网格） ====================

export type WorkbenchWidgetSpan = 3 | 4 | 6 | 8 | 12

export type WorkbenchWidgetType =
  | "kpi"
  | "report_chart"
  | "embed_web"
  | "quick_ask"
  | "attention"
  | "feed"
  | "resources"
  | "quick_links"
  | "notes"
  // 二期 12 款扩展组件
  | "multi_kpi"
  | "kb_search"
  | "workspace_recent"
  | "task_runner"
  | "token_quota"
  | "metric_alert"
  | "scenario_launcher"
  | "inbox_feed"
  | "connector_health"
  | "memory_pin"
  | "markdown_note"
  | "focus_countdown"
  // 下一批：审批闭环 / 团队协作 / 收藏汇聚
  | "access_requests"
  | "team_recent"
  | "favorites"

export interface WorkbenchMultiKpiItem {
  id: string
  label: string
  report_id: string
  value_column?: string
  aggregation?: "first" | "last" | "sum" | "avg"
  unit?: string
}

export interface WorkbenchMilestoneItem {
  id: string
  title: string
  target_date: string
  created_at?: number
}

export interface WorkbenchQuickLinkItem {
  id: string
  name: string
  subtitle?: string
  url: string
  icon?: string
  open_in_new_tab?: boolean
}

export interface WorkbenchNoteItem {
  id: string
  text: string
  done: boolean
  created_at?: number
}

export interface WorkbenchFocusState {
  duration_minutes: number
  remaining_seconds: number
  running: boolean
  finished: boolean
  ends_at: number | null
  updated_at?: number
}

export interface WorkbenchPersonalStatePayload {
  todos: WorkbenchNoteItem[]
  milestones: WorkbenchMilestoneItem[]
  focus: WorkbenchFocusState
  server_now_ms: number
}

export interface WorkbenchWidgetConfig {
  // kpi & report_chart
  report_id?: string
  report_title?: string
  value_column?: string
  label_column?: string
  unit?: string
  style?: "spark" | "progress"
  aggregation?: "first" | "last" | "sum" | "avg"
  target_value?: number | null
  accent?: string
  chart_type?: "bar" | "table"
  max_items?: number

  // embed_web
  source_mode?: "share" | "url"
  share_id?: string
  share_name?: string
  share_kind?: string
  content_mode?: string
  url?: string
  height?: "sm" | "md" | "lg"
  hide_chrome?: boolean
  clean_embed?: boolean

  // resources
  visible_keys?: string[]

  // quick_ask
  show_input?: boolean
  default_agent_id?: string
  prompts?: string[]

  // quick_links
  links?: WorkbenchQuickLinkItem[]

  // notes
  items?: WorkbenchNoteItem[]

  // multi_kpi
  metrics?: WorkbenchMultiKpiItem[]

  // kb_search
  default_dataset_id?: string
  top_n?: number

  // workspace_recent / task_runner / metric_alert / scenario_launcher / inbox_feed
  tab?: "shares" | "files"
  limit?: number
  days?: number
  mode?: "all" | "scenarios" | "commands"
  unread_only?: boolean

  // markdown_note
  content?: string

  // focus_countdown
  focus_minutes?: number
  milestones?: WorkbenchMilestoneItem[]
  // 编辑态暂存的专注时长（随草稿与撤销栈同步，发 PUT /layout 前自动剥离）
  _draft_focus_minutes?: number
}

export interface WorkbenchWidget {
  id: string
  type: WorkbenchWidgetType
  title: string
  span: WorkbenchWidgetSpan
  /** 用户手动拖拽调整的卡片外框高度（像素，吸附 36px 行轨：164~956）；缺省或 null 表示按内容自动适应高度 */
  height_px?: number | null
  /** 隐藏当前卡片的整条头部（标题栏）；编辑态控制条不受影响 */
  hide_header?: boolean
  config: WorkbenchWidgetConfig
}

export interface WorkbenchView {
  id: string
  name: string
  preset?: string
  widgets: WorkbenchWidget[]
}

export interface WorkbenchLayoutPayload {
  customized: boolean
  storage_ready: boolean
  layout_invalid?: boolean
  active_view_id: string
  /** 固定默认打开的视图；null/空表示沿用 active_view_id（迁移前没有这项）。 */
  default_view_id?: string | null
  views: WorkbenchView[]
  schema_version: number
  /** 乐观锁修订号：加载时拿到，保存时原样提交；不一致时服务端返回 409。 */
  revision: number
  updated_at?: string | null
}

export interface WorkbenchTemplate {
  id: number
  name: string
  widgets: WorkbenchWidget[]
  /** 旧模板里有无法通过当前白名单的组件；此时 widgets 为空，不可直接套用。 */
  invalid?: boolean
  schema_version?: number
  created_at?: string | null
  updated_at?: string | null
}

export interface WorkbenchReportColumnMeta {
  key: string
  label: string
  numeric: boolean
}

export interface WorkbenchReportColumnStats {
  first: number | null
  last: number | null
  sum: number | null
  avg: number | null
  count: number
  first_raw?: unknown
  last_raw?: unknown
  head_values?: number[]
  tail_values?: number[]
}

export interface WorkbenchReportMetricSnapshot {
  report_id: string
  title?: string
  data_source?: string
  dataset_name?: string
  status: "ok" | "not_found" | "forbidden" | "no_run"
  message?: string
  run_id?: number
  row_count?: number
  snapshot_row_count?: number
  rows_truncated?: boolean
  stats_truncated?: boolean
  finished_at?: string | null
  columns?: WorkbenchReportColumnMeta[]
  rows?: Record<string, unknown>[]
  column_stats?: Record<string, WorkbenchReportColumnStats>
}
