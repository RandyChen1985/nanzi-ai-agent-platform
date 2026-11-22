import axios from "../utils/axios";

const API_BASE = "/api/portal/metadata";

/** 一键智能收录：每 HTTP 请求最多处理的告警数（与 driftBatchResolve 同源） */
export { DRIFT_BATCH_RESOLVE_CHUNK_SIZE as ADD_COLUMN_BATCH_RESOLVE_CHUNK_SIZE } from "../utils/driftBatchResolve";

export interface DbConnectionConfig {
  id: number;
  name: string;
  db_type: string;
  host: string;
  port: number;
  db_user: string;
  password: string;
  database_name: string;
  description?: string;
  created_by: number;
  created_at: string;
  updated_at?: string;
}

export interface Dataset {
  id: number;
  name: string;
  display_name: string;
  description?: string;
  tags: string[];
  /** 业务分组：单值归属，只用于列表页页签与筛选（tags 才是进 AI 提示词的多维打标） */
  group_name?: string | null;
  data_source: string;
  status?: number;
  enable_data_perm?: boolean;
  row_filter_config?: any;
  created_at: string;
  updated_at?: string;
  rag_dataset_id?: string;
  rag_synced_at?: string;
  rag_sync_status?: number; // 0:None, 1:Syncing, 2:Synced, -1:Failed
  rag_sync_notes?: string;
  table_count?: number;
  metric_count?: number;
  relationship_count?: number;
  quality_score?: number | null;
  quality_breakdown?: {
    score: number;
    level: string;
    level_label: string;
    // 本次巡检存在物理列读取失败的表，分数基于不完整比对时由后端置为 true
    degraded?: boolean;
    degraded_reason?: string;
    dimensions: {
      key: string;
      label: string;
      weight: number;
      score: number;
      problem_count: number;
      total: number;
      detail: string;
    }[];
  } | null;
  quality_scored_at?: string | null;
  tables?: Table[];
}

export interface MetadataSyncStartResponse {
  code: number;
  message: string;
  data?: {
    rag_sync_status: number;
    task_id: string;
  };
}

export interface Column {
  id?: number;
  physical_name: string;
  term: string;
  type: string;
  description?: string;
  enums?: any[];
  synonyms?: string[];
  is_primary?: boolean;
  dimension_role?: string;  // none/time/geo/category/identifier
  hierarchy_group?: string;  // 同组字段构成下钻链
  hierarchy_order?: number | null;  // 组内层级序号，从小到大=从粗到细
}

export interface Table {
  id?: number;
  physical_name: string;
  term: string;
  description?: string;
  partition_fields?: string[];
  index_fields?: string[];
  columns: Column[];
}

export interface Metric {
  id?: number;
  name: string;
  display_name: string;
  description?: string;
  calculation_logic: string;
  unit?: string;
  tags?: string[];
}

export interface Relationship {
  id?: number;
  source_table_id: number;
  target_table_id: number;
  join_condition: string;
  join_type: string;
  description?: string;
  // Optional resolved names for UI convenience if backed by views matches
  source_table_name?: string;
  target_table_name?: string;
}

// 跨数据集 all-tables 接口返回类型
export interface AllTablesColumn {
  physical_name: string;
  term: string;
}

export interface AllTablesTable {
  id: number;
  physical_name: string;
  term: string;
  columns?: AllTablesColumn[];
}

export interface AllTablesDataset {
  dataset_id: number;
  dataset_name: string;
  display_name: string;
  tables: AllTablesTable[];
}

// 智能发现关系 - 推荐结果类型（仅预览，不入库）
export type RelationshipRelationType =
  | "one_to_one"
  | "one_to_many"
  | "many_to_one";

export type RelationshipRecommendationStrategy = "strict" | "smart";

export interface RelationshipRecommendation {
  source_table: string; // 源表物理名
  target_table: string; // 目标表物理名
  condition: string; // JOIN 表达式，如 't1.a = t2.b'
  relation_type: RelationshipRelationType;
  description: string; // 业务含义描述
  confidence: number; // 置信度 0~1
  source?: string; // 推荐来源标识，如 'AI'
}

export interface RelationshipRecommendationResult {
  relationships: RelationshipRecommendation[];
  _trace_id?: string;
  _batch_count?: number;
  _stop_reason?: string;
  _debug?: {
    strategy?: RelationshipRecommendationStrategy;
    schema_len?: number;
    schema_table_count?: number;
    schema_table_names_preview?: string[];
    possible_pair_count?: number;
    candidate_pair_count?: number;
    smart_candidate_pair_count?: number;
    candidate_pair_limit?: number;
    truncated_pair_count?: number;
    filtered_pair_count?: number;
    candidate_group_count?: number;
    completed_group_count?: number;
    failed_group_count?: number;
    remaining_group_count?: number;
    completed_pair_count?: number;
    remaining_pair_count?: number;
    fk_relationship_count?: number;
    probed_pair_count?: number;
    confirmed_pair_count?: number;
    unverified_pair_count?: number;
    rejected_reasons?: Record<string, number>;
    confirmed_duplicate_count?: number;
    confirmed_description_updated?: number;
    probe_duration_ms?: number;
    probe_unavailable_reason?: string | null;
    total_prompt_chars?: number;
    total_scoped_schema_chars?: number;
    batch_size?: number;
    batch_count?: number;
    stop_reason?: string;
    batches?: Array<Record<string, unknown>>;
    groups?: Array<Record<string, unknown>>;
  };
}

export type MetadataAiRunStatus =
  | "idle"
  | "running"
  | "completed"
  | "interrupted"
  | "error";

export interface MetadataAiProgress {
  status: MetadataAiRunStatus;
  recommendation_type?: "metrics" | "relationships";
  phase: string;
  message: string;
  percent: number;
  trace_id?: string;
  completed_units?: number;
  total_units?: number;
  remaining_units?: number;
  unit_label?: string;
  current_item?: string;
  current_page?: number; // 兼容旧版逐表推导批次；候选组模式固定为 0。
  batch_count?: number;
  result_count?: number;
  candidate_pair_count?: number;
  strategy?: RelationshipRecommendationStrategy;
  smart_candidate_pair_count?: number;
  candidate_pair_limit?: number;
  truncated_pair_count?: number;
  completed_pair_count?: number;
  remaining_pair_count?: number;
  estimated_remaining_seconds?: number;
  stop_reason?: string | null;
}

export interface MetricRecommendationResult {
  metrics: Metric[];
  _trace_id?: string;
}

interface MetadataAiStreamEvent<T> {
  event: "started" | "progress" | "completed" | "interrupted" | "error" | string;
  data: MetadataAiProgress & { result?: T };
}

// 凭据由同源 HttpOnly Cookie 自动携带（fetch 默认 same-origin），无需再手工注入。
const metadataStreamAuthHeaders = (): Record<string, string> => ({
  "Content-Type": "application/json",
  Accept: "text/event-stream",
});

const parseMetadataSseBlock = <T>(block: string): MetadataAiStreamEvent<T> | null => {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
  }
  if (!dataLines.length) return null;
  try {
    return {
      event,
      data: JSON.parse(dataLines.join("\n")),
    } as MetadataAiStreamEvent<T>;
  } catch (error) {
    console.error("元数据 AI SSE 事件解析失败", { event, block, error });
    throw new Error("元数据 AI 进度事件格式无效");
  }
};

/**
 * 读取 POST SSE 流。POST 用于携带表范围与提示词，completed 事件携带最终推荐结果。
 */
export async function streamMetadataRecommendation<T>(
  url: string,
  params: {
    table_names?: string[];
    user_prompt?: string;
    strategy?: RelationshipRecommendationStrategy;
  },
  signal: AbortSignal,
  onEvent: (event: MetadataAiStreamEvent<T>) => void,
): Promise<T> {
  const response = await fetch(url, {
    method: "POST",
    headers: metadataStreamAuthHeaders(),
    credentials: "include",
    body: JSON.stringify(params || {}),
    signal,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || body.message || `请求失败（HTTP ${response.status}）`);
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error("当前浏览器不支持 AI 实时进度流");

  const decoder = new TextDecoder();
  let buffer = "";
  let completedResult: T | undefined;
  let terminalEvent = false;

  const handleBlock = (block: string) => {
    const streamEvent = parseMetadataSseBlock<T>(block);
    if (!streamEvent) return;
    console.info("元数据 AI SSE 事件", streamEvent.event, streamEvent.data);
    onEvent(streamEvent);
    if (
      (streamEvent.event === "completed" || streamEvent.event === "interrupted")
      && streamEvent.data.result !== undefined
    ) {
      completedResult = streamEvent.data.result;
      terminalEvent = true;
    } else if (streamEvent.event === "error" || streamEvent.event === "interrupted") {
      terminalEvent = true;
      throw new Error(streamEvent.data.message || "AI 推荐任务已中断");
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() || "";
    for (const block of blocks) {
      handleBlock(block);
    }
    if (terminalEvent || done) break;
  }
  if (buffer.trim() && !terminalEvent) handleBlock(buffer);
  if (completedResult === undefined) {
    throw new Error("AI 推荐进度流意外中断，未收到完成结果");
  }
  return completedResult;
}

export interface MetadataAiAnalysisConfig {
  agent_name: string;
  display_name: string;
  enabled: boolean;
  model_name: string;
  /** agent_config：来自智能体配置；system_default：系统默认模型 */
  model_source: string;
  /** agent：使用智能体提示词；builtin：使用平台内置解析模板 */
  prompt_source: "agent" | "builtin";
}

export const metadataApi = {
  // Datasets
  getDatasets: () => axios.get<Dataset[]>(`${API_BASE}/datasets`),
  getDataset: (id: number) => axios.get<Dataset>(`${API_BASE}/datasets/${id}`),
  createDataset: (data: Partial<Dataset>) =>
    axios.post<Dataset>(`${API_BASE}/datasets`, data),
  updateDataset: (id: number, data: Partial<Dataset>) =>
    axios.put<Dataset>(`${API_BASE}/datasets/${id}`, data),
  deleteDataset: (id: number) => axios.delete(`${API_BASE}/datasets/${id}`),
  // 列表视图批量删除：逐条复用后端的单条删除逻辑，返回 deleted / missing / failed
  batchDeleteDatasets: (ids: number[]) =>
    axios.post<{ code: number; data: { deleted: number[]; missing: number[]; failed: Array<{ id: number; error: string }> } }>(
      `${API_BASE}/datasets/batch-delete`,
      { ids },
    ),
  syncToRag: (id: number) =>
    axios.post<MetadataSyncStartResponse>(`${API_BASE}/datasets/${id}/rag/sync`),
  getDatasetYaml: (id: number) =>
    axios.get<any>(`${API_BASE}/datasets/${id}/yaml`),
  testRetrieval: (
    query: string,
    params?: {
      metadata_provider?: string;
      ragflow_metadata_top_k?: number;
      ragflow_similarity_threshold?: number;
      ragflow_vector_weight?: number;
    }
  ) => axios.post<any>("/api/v1/schema", { query, ...params }),

  // Tables
  saveTable: (datasetId: number, tableData: Table) =>
    axios.post<Table>(`${API_BASE}/datasets/${datasetId}/tables`, tableData),

  deleteTable: (datasetId: number, tableName: string) =>
    axios.delete(`${API_BASE}/datasets/${datasetId}/tables/${tableName}`),

  batchDeleteTables: (datasetId: number, tableNames: string[]) =>
    axios.post<{ message: string; deleted_count: number }>(
      `${API_BASE}/datasets/${datasetId}/tables/batch-delete`,
      { table_names: tableNames }
    ),

  // Metrics
  getMetrics: (datasetId: number) =>
    axios.get<Metric[]>(`${API_BASE}/datasets/${datasetId}/metrics`),
  createMetric: (datasetId: number, data: Metric) =>
    axios.post<Metric>(`${API_BASE}/datasets/${datasetId}/metrics`, data),
  updateMetric: (id: number, data: Partial<Metric>) =>
    axios.put<Metric>(`${API_BASE}/metrics/${id}`, data),
  deleteMetric: (id: number) => axios.delete(`${API_BASE}/metrics/${id}`),
  batchDeleteMetrics: (metricIds: number[]) =>
    axios.post<{ message: string; deleted_count: number }>(
      `${API_BASE}/metrics/batch-delete`,
      { metric_ids: metricIds }
    ),

  // Relationships
  getRelationships: (datasetId: number) =>
    axios.get<Relationship[]>(
      `${API_BASE}/datasets/${datasetId}/relationships`
    ),
  createRelationship: (datasetId: number, data: Relationship) =>
    axios.post<Relationship>(
      `${API_BASE}/datasets/${datasetId}/relationships`,
      data
    ),
  updateRelationship: (id: number, data: Partial<Relationship>) =>
    axios.put<Relationship>(`${API_BASE}/relationships/${id}`, data),
  deleteRelationship: (id: number) =>
    axios.delete(`${API_BASE}/relationships/${id}`),
  batchDeleteRelationships: (relationshipIds: number[]) =>
    axios.post<{ message: string; deleted_count: number }>(
      `${API_BASE}/relationships/batch-delete`,
      { relationship_ids: relationshipIds }
    ),
  getAllTables: () =>
    axios.get<AllTablesDataset[]>(`${API_BASE}/all-tables`),

  // AI Assistant / Import (Mock for Phase 4)
  getAiAnalysisConfig: () =>
    axios.get<{ code: number; message: string; data: MetadataAiAnalysisConfig }>(
      `${API_BASE}/ai-analysis-config`
    ),
  // 多表 YAML/DDL 会服务端自动切批并发；对齐 metrics recommend / drift batch-resolve 的 300s。
  // 标准元数据 YAML 走确定性解析（不调 LLM）；forceAi=true 可强制走模型。
  analyzeDDL: (
    ddl: string,
    dataSource?: string,
    signal?: AbortSignal,
    options?: { forceAi?: boolean },
  ) =>
    axios.post(
      `${API_BASE}/tables/import`,
      {
        ddl,
        ...(dataSource ? { data_source: dataSource } : {}),
        ...(options?.forceAi ? { force_ai: true } : {}),
      },
      { timeout: 300000, signal }
    ),
  
  recommendMetrics: (datasetId: number, params?: { table_names?: string[]; user_prompt?: string }, signal?: AbortSignal) =>
    axios.post(`${API_BASE}/datasets/${datasetId}/metrics/recommend`, params || {}, { timeout: 300000, signal }),

  recommendMetricsStream: (
    datasetId: number,
    params: { table_names?: string[]; user_prompt?: string },
    signal: AbortSignal,
    onEvent: (event: MetadataAiStreamEvent<MetricRecommendationResult>) => void,
  ) => streamMetadataRecommendation<MetricRecommendationResult>(
    `${API_BASE}/datasets/${datasetId}/metrics/recommend/stream`,
    params,
    signal,
    onEvent,
  ),

  // 逐表关系扫描会串行执行多次模型请求，耗时取决于表数量；仅由调用方的 AbortSignal 主动取消。
  recommendRelationships: (
    datasetId: number,
    params?: { table_names?: string[]; user_prompt?: string; strategy?: RelationshipRecommendationStrategy },
    signal?: AbortSignal
  ) =>
    axios.post<{
      code: number;
      message?: string;
      data: RelationshipRecommendationResult;
    }>(`${API_BASE}/datasets/${datasetId}/relationships/recommend`, params || {}, { timeout: 0, signal }),

  recommendRelationshipsStream: (
    datasetId: number,
    params: { table_names?: string[]; user_prompt?: string; strategy?: RelationshipRecommendationStrategy },
    signal: AbortSignal,
    onEvent: (event: MetadataAiStreamEvent<RelationshipRecommendationResult>) => void,
  ) => streamMetadataRecommendation<RelationshipRecommendationResult>(
    `${API_BASE}/datasets/${datasetId}/relationships/recommend/stream`,
    params,
    signal,
    onEvent,
  ),

  enhanceDatasetMetadata: (datasetId: number) =>
    axios.post<{ code: number; message?: string; data: { description: string; tags: string[] } }>(
      `${API_BASE}/datasets/${datasetId}/enhance-metadata`,
      {},
      { timeout: 300000 }
    ),

  // DB Import
  testDbConnection: (config: any) =>
    axios.post(`${API_BASE}/db/test-connection`, config),
  listDbTables: (config: any) =>
    axios.post(`${API_BASE}/db/tables`, config),
  getDbDdl: (config: any, tables: string[]) =>
    axios.post(`${API_BASE}/db/ddl`, { config, tables }),

  // DB Connection Configs
  // 复制新建：实时查重（name + display_name 全平台唯一）
  // 后端两个参数都是 Query 默认空串（只查 display_name 时传它即可，
  // name 缺省会返回「请填写元数据 ID」的不可用结果）
  checkDatasetUnique: (params: { name?: string; display_name?: string; exclude_id?: number }) =>
    axios.get<{ code: number; data: CloneUniqueResult }>(`${API_BASE}/datasets/check-unique`, { params }),

  // 复制新建：按向导草稿一次性建出数据集与全部子资源（单事务）
  cloneDataset: (sourceId: number, payload: CloneDatasetPayload) =>
    axios.post<{ code: number; data: CloneDatasetResult }>(`${API_BASE}/datasets/${sourceId}/clone`, payload),

  listDbConnectionConfigs: () =>
    axios.get<{ code: number; data: DbConnectionConfig[] }>(`${API_BASE}/db/connection-configs`),
  saveDbConnectionConfig: (data: {
    name: string;
    db_type: string;
    host: string;
    port: number;
    db_user: string;
    password: string;
    database_name: string;
    description?: string;
  }) => axios.post(`${API_BASE}/db/connection-configs`, data),
  updateDbConnectionConfig: (id: number, data: {
    name: string;
    db_type: string;
    host: string;
    port: number;
    db_user: string;
    password: string;
    database_name: string;
    description?: string;
  }) => axios.put(`${API_BASE}/db/connection-configs/${id}`, data),
  deleteDbConnectionConfig: (id: number) =>
    axios.delete(`${API_BASE}/db/connection-configs/${id}`),
  debugDbConnectionSql: (id: number, sql: string, limit: number = 100, includeTotal = false) =>
    axios.post<any>(`${API_BASE}/db/connection-configs/${id}/preview`, {
      sql,
      limit,
      include_total: includeTotal,
    }),

  // DB Table Profiling APIs
  triggerDbProfiling: (configId: number, full = false) =>
    axios.post<any>(`${API_BASE}/db/connection-configs/${configId}/profile`, null, {
      params: full ? { full: true } : undefined,
    }),
  cancelDbProfiling: (configId: number) =>
    axios.post<any>(`${API_BASE}/db/connection-configs/${configId}/profile/cancel`),
  getDbProfilingTask: (configId: number) =>
    axios.get<any>(`${API_BASE}/db/connection-configs/${configId}/profile-task`),
  getDbTableProfileStats: (configId: number) =>
    axios.get<any>(`${API_BASE}/db/connection-configs/${configId}/table-profiles/stats`),
  listDbTableProfiles: (
    configId: number,
    params?: {
      page?: number
      page_size?: number
      q?: string
      tag?: string
      is_ignored?: number
      status?: number
      sort_by?: 'default' | 'relevance' | 'table_name' | 'confidence_score' | 'ai_term'
      sort_order?: 'asc' | 'desc'
    }
  ) =>
    axios.get<any>(`${API_BASE}/db/connection-configs/${configId}/table-profiles`, { params }),
  getDbTableProfileDetail: (configId: number, tableName: string) =>
    axios.get<any>(
      `${API_BASE}/db/connection-configs/${configId}/table-profiles/${encodeURIComponent(tableName)}`
    ),
  getDbTableProfileRelated: (configId: number, table: string, limit = 15) =>
    axios.get<any>(`${API_BASE}/db/connection-configs/${configId}/table-profiles/related`, {
      params: { table, limit },
    }),
  importPreviewFromProfiles: (configId: number, tableNames: string[]) =>
    axios.post<any>(
      `${API_BASE}/db/connection-configs/${configId}/import-preview-from-profiles`,
      { table_names: tableNames }
    ),
  toggleDbTableProfileIgnore: (configId: number, tableName: string, isIgnored: number) =>
    axios.put<any>(`${API_BASE}/db/connection-configs/${configId}/table-profiles/ignore`, { table_name: tableName, is_ignored: isIgnored }),

  // Schema Drift Alerts & Inspection
  getDriftSummary: () =>
    axios.get<DriftSummaryResponse>(`${API_BASE}/datasets/drift-summary`),
  getDatasetDriftAlerts: (datasetId: number, status?: number) =>
    axios.get<MetaDriftAlert[]>(`${API_BASE}/datasets/${datasetId}/drift-alerts`, {
      params: status !== undefined ? { status } : undefined,
    }),
  getAllDriftAlerts: (params?: { dataset_id?: number; status?: number }) =>
    axios.get<MetaDriftAlert[]>(`${API_BASE}/drift-alerts`, { params }),
  resolveDriftAlert: (
    alertId: number,
    action: 'drop_column' | 'add_column' | 'sync_type' | 'ignore' | 'drop_table' | 'update_comment',
    metadata?: { term?: string; description?: string; synonyms?: string[] }
  ) =>
    axios.post<any>(`${API_BASE}/drift-alerts/${alertId}/resolve`, {
      action,
      ...(metadata?.term ? { term: metadata.term } : {}),
      ...(metadata?.description ? { description: metadata.description } : {}),
      ...(metadata?.synonyms?.length ? { synonyms: metadata.synonyms } : {}),
    }),
  batchResolveDriftAlerts: (
    datasetId: number,
    data: {
      action: 'drop_column' | 'add_column' | 'sync_type' | 'ignore' | 'drop_table' | 'update_comment';
      drift_type?: string;
      alert_ids?: number[];
      auto_ai?: boolean;
    }
  ) =>
    // 前端对 add_column 按 DRIFT_BATCH_RESOLVE_CHUNK_SIZE(25) 分块串行；单块仍可能多波 LLM，timeout:0 关闭 axios 默认 60s
    axios.post<any>(`${API_BASE}/datasets/${datasetId}/drift-alerts/batch-resolve`, data, {
      timeout: 0,
    }),
  batchResolveAllDriftAlerts: (
    data: {
      action: 'drop_column' | 'add_column' | 'sync_type' | 'ignore' | 'drop_table' | 'update_comment';
      drift_type?: string;
      alert_ids?: number[];
      auto_ai?: boolean;
    }
  ) =>
    // 全局路径同样 timeout:0；调用方必须分块并传入 alert_ids，禁止整库单请求
    axios.post<any>(`${API_BASE}/drift-alerts/batch-resolve`, data, {
      timeout: 0,
    }),
  analyzeNewColumn: (alertId: number, withSamples = true) =>
    axios.post<AnalyzeColumnResult>(`${API_BASE}/drift-alerts/${alertId}/analyze-new-column`, {
      with_samples: withSamples,
    }),
  analyzeUpdateComment: (alertId: number, withSamples = true) =>
    axios.post<AnalyzeUpdateCommentResult>(`${API_BASE}/drift-alerts/${alertId}/analyze-update-comment`, {
      with_samples: withSamples,
    }),
  recommendColumnSemantic: (
    datasetId: number,
    data: {
      table_name: string;
      column_name: string;
      physical_type?: string | null;
      current_term?: string | null;
      current_description?: string | null;
      with_samples?: boolean;
    }
  ) =>
    axios.post<RecommendColumnSemanticResult>(
      `${API_BASE}/datasets/${datasetId}/recommend-column-semantic`,
      data
    ),
  triggerInspection: (datasetId: number) =>
    axios.post<{ task_id: string; dataset_id: number; message: string }>(
      `${API_BASE}/datasets/${datasetId}/inspect-schema`
    ),
  triggerAllDatasetsInspection: () =>
    axios.post<{ task_id: string; dataset_id: number; message: string }>(
      `${API_BASE}/inspect-all`
    ),
  // Cron Inspection
  getCronInspectionConfig: () =>
    axios.get<CronInspectionConfig>(`${API_BASE}/cron-inspection`),
  updateCronInspectionConfig: (data: { enabled: boolean; cron_expr: string; notification_channels?: string[] }) =>
    axios.post<CronInspectionConfig>(`${API_BASE}/cron-inspection`, data),
  triggerCronInspectionImmediately: () =>
    axios.post<{ code: number; message: string; data: { task_id: number } }>(
      `${API_BASE}/cron-inspection/run`
    ),
};

export interface CronInspectionConfig {
  enabled: boolean;
  cron_expr: string;
  task_id?: number | null;
  next_run_at?: string | null;
  last_run_at?: string | null;
  run_count: number;
  health_status: 'healthy' | 'warning' | 'error' | 'skipped' | 'unknown' | string;
  last_status?: string | null;
  last_message?: string | null;
  last_error?: string | null;
  notification_channels?: string[];
}

export interface MetaDriftAlert {
  id: number;
  dataset_id: number;
  dataset_name?: string;
  table_id?: number | null;
  table_name: string;
  column_name: string;
  drift_type: 'table_missing_in_db' | 'missing_in_db' | 'new_in_db' | 'type_mismatch' | 'missing_comment' | (string & {});
  source: 'runtime' | 'manual_inspection' | 'cron_inspection' | string;
  error_sample?: string | null;
  hit_count: number;
  status: number; // 0: pending, 1: resolved, 2: ignored
  created_at?: string;
  updated_at?: string;
}

export interface DriftSummaryResponse {
  total_pending: number;
  datasets: Record<number, number>;
}

export interface AnalyzeColumnResult {
  alert_id: number;
  dataset_id: number;
  dataset_name?: string | null;
  table_name: string;
  column_name: string;
  physical_type?: string | null;
  comment?: string | null;
  sample_values?: any[];
  term?: string | null;
  description?: string | null;
  synonyms?: string[];
  llm_succeeded: boolean;
  ai_error?: string | null;
  sibling_terms?: string[];
}

export interface AnalyzeUpdateCommentResult {
  alert_id: number;
  dataset_id: number;
  dataset_name?: string | null;
  table_name: string;
  column_name: string;
  physical_type?: string | null;
  comment?: string | null;
  sample_values?: any[];
  // 该字段现有的业务术语（保留，不在此流程改动）
  current_term?: string | null;
  // 该字段当前备注
  current_description?: string | null;
  // 建议的中文业务描述
  description?: string | null;
  synonyms?: string[];
  // 结果来源：physical=物理库注释优先, ai=LLM 推断, none=均无有效结果
  from_source?: 'physical' | 'ai' | 'none' | string;
  llm_succeeded: boolean;
  ai_error?: string | null;
  sibling_terms?: string[];
}

export interface RecommendColumnSemanticResult {
  dataset_id: number;
  dataset_name?: string | null;
  table_name: string;
  column_name: string;
  physical_exists: boolean;
  physical_type?: string | null;
  comment?: string | null;
  sample_values?: any[];
  current_term?: string | null;
  current_description?: string | null;
  term?: string | null;
  description?: string | null;
  synonyms?: string[];
  llm_succeeded: boolean;
  error_message?: string | null;
  sibling_terms?: string[];
}

// --- 数据集复制新建 ---
// 提交的是向导里改完的整份草稿（表/关系/指标都可改可删），不是「复制哪些 id」

export interface CloneColumnInput {
  physical_name: string;
  term: string;
  type?: string;
  description?: string;
  enums?: any[];
  synonyms?: string[];
  is_primary?: boolean;
  dimension_role?: string;
  hierarchy_group?: string | null;
  hierarchy_order?: number | null;
}

export interface CloneTableInput {
  physical_name: string;
  term: string;
  description?: string;
  synonyms?: string[];
  partition_fields?: string[];
  index_fields?: string[];
  columns: CloneColumnInput[];
}

export interface CloneRelationshipInput {
  source_table: string;
  target_table: string;
  join_condition: string;
  join_type: string;
  description?: string;
}

export interface CloneMetricInput {
  name: string;
  display_name: string;
  description?: string;
  calculation_logic: string;
  unit?: string;
  tags?: string[];
}

export interface CloneDatasetPayload {
  name: string;
  display_name?: string;
  description?: string;
  tags?: string[];
  /** 省略时后端沿用源数据集的分组 */
  group_name?: string | null;
  data_source?: string;
  tables: CloneTableInput[];
  relationships: CloneRelationshipInput[];
  metrics: CloneMetricInput[];
  copy_permissions: boolean;
  log_mode: 'detail' | 'summary';
}

export interface CloneUniqueField {
  available: boolean;
  reason: 'ok' | 'empty' | 'invalid_format' | 'too_long' | 'taken' | string;
  message: string;
}

export interface CloneUniqueResult {
  name: CloneUniqueField;
  display_name: CloneUniqueField;
}

export interface CloneDatasetResult {
  dataset: Dataset;
  summary: {
    tables: number;
    columns: number;
    relationships: number;
    metrics: number;
    skipped_relationships: number;
  };
}
