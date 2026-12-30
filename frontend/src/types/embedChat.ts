import type { AgentHandoffNoticeData } from "@/types/agentHandoff";
import type { ChatBIInsightMeta } from "@/types/chatbiInsight";
import type { ChatBIMetadataGuide as ChatBIMetadataGuidePayload } from "@/types/chatbiMetadataGuide";
import type {
  GroundingBlockedPayload,
  PendingExternalExecution,
  PendingToolPermission,
} from "@/utils/agentscopeSseHandlers";
import type { BusinessConfirmationState } from "@/utils/businessConfirmation";
import type { FileToolMetadata, ProcessTimelineItem } from "@/utils/processTimeline";
import type { StreamErrorDetail } from "@/utils/streamErrorPresentation";
import type { SubagentTraceMeta } from "@/utils/subagentTrace";
import type { TurnType } from "@/utils/turnLogDisplay";
import type { UserQuestionState } from "@/utils/userQuestion";

export interface LogEntry {
  id: number | string;
  parent_id?: string | number;
  name?: string;
  title: string;
  details: string;
  // 与 AgentStreamLog / ProcessTimelineStatus 对齐：被用户中止的挂起行以
  // "interrupted" 落定（settlePendingConfirmationLocally 与终态收尾都用它）。
  status: "pending" | "success" | "error" | "interrupted";
  error_reason?: string;
  isExpanded: boolean;
  isRouter?: boolean;
  category?:
    | "router"
    | "sql"
    | "knowledge"
    | "tool"
    | "tool_resolution"
    | "intent"
    | "permission"
    | "external"
    | "model"
    | "agent"
    | "context"
    | "business_confirmation"
    | "user_question"
    | "system"
    | "default";
  tool_name?: string;
  tool_args?: string;
  tool_summary?: string;
  model?: string;
  temperature?: number;
  tool_result_state?: string;
  /** 本次工具调用真实的超时秒数（三级解析后的生效值），降级路径也要带上。 */
  timeout_seconds?: number | null;
  file_metadata?: FileToolMetadata;
  resolution_status?: "disabled" | "missing" | "filtered";
  execution_time_ms?: number | null;
  elapsed_time_ms?: number | null;
  started_at?: number | null;
  subagent?: SubagentTraceMeta;
  rowFilterApplied?: boolean;
  /** 工具输出是否被展示层截断，以及截断前的真实字符数（后端 log 事件携带）。 */
  details_truncated?: boolean;
  details_full_chars?: number;
}

export interface SavedReportPayload {
  id: string;
  title: string;
  sql_content: string;
  mode?: string;
  sql_template?: string;
  params_schema?: Array<{
    type?: string;
    name?: string;
    label?: string;
    default?: any;
    required?: boolean;
    options?: any[];
  }>;
  default_params?: Record<string, any>;
  analysis_mode?: string;
  description?: string;
  tags?: string[];
}

export interface PermissionNotice {
  row_filter_applied?: boolean;
  dataset_name?: string;
  rule_count?: number;
  message?: string;
}

export interface SkillMeta {
  id?: string;
  name: string;
  description?: string;
  scope?: string;
}

export interface ChatFile {
  type?: string;
  url: string;
  filename: string;
  size: number;
  ext: string;
  scope?: string;
  skillMeta?: SkillMeta;
  memoryMeta?: any[];
}

export interface ChatSendSnapshot {
  content: string;
  files: ChatFile[];
  clientRequestId: string;
  groundingAction?: Record<string, unknown>;
  reusableResultId?: string | null;
  quickContext?: QuickQuestionContext;
}

export interface ChatSendOverrides {
  content?: string;
  files?: ChatFile[];
  clientRequestId?: string;
  groundingAction?: Record<string, unknown>;
  reusableResultId?: string | null;
  quickContext?: QuickQuestionContext;
}

export interface QuickQuestionContext {
  source: "chatbi_result";
  result_id?: string;
  // 与 MessageRenderer 的 quickContext 对齐：那边声明的是 boolean，
  // 写死成 true 会让「带快捷上下文的问题」这件事在类型上对不上
  requires_fresh_data: boolean;
}

export interface QuickQuestionPayload {
  question: string;
  quick_context?: QuickQuestionContext;
}

export interface DatasetCapabilityQuestion {
  label: string;
  query: string;
  type?: string;
  click_count?: number;
  last_clicked_at?: string;
}

export interface DatasetNavigationPayload {
  dataset_count?: number;
  dataset_menu_hash?: string;
  generated_at?: string;
  groups?: Array<{
    id?: string;
    title: string;
    summary: string;
    tags?: string[];
    questions?: DatasetCapabilityQuestion[];
    related_data?: Array<{
      dataset?: string;
      display_name?: string;
      tables?: string[];
      table_descriptions?: Array<{ name: string; description?: string }>;
      table_physical_names?: Record<string, string>;
    }>;
    followups?: DatasetCapabilityQuestion[];
    updated_at?: string;
    enabled?: boolean;
  }>;
  markdown?: string;
  is_fallback?: boolean;
  has_datasets?: boolean;
  from_cache?: boolean;
  llm_generation_failed?: boolean;
  llm_error_message?: string | null;
  refresh_disabled_reason?: string | null;
  _failed_at?: string;
}

export interface Message {
  id: number;
  trace_id?: string;
  role: "user" | "agent" | "system";
  content: string;
  errorDetail?: StreamErrorDetail;
  reasoningContent?: string;
  isReasoningExpanded?: boolean;
  files?: ChatFile[];
  logs?: LogEntry[];
  citations?: any[];
  /** 历史回放标记：引用详情解析不到时用于区分「已过期」与「加载中」 */
  isHistory?: boolean;
  /**
   * 本端 SSE 读流失败时追加到正文的临时错误后缀。
   *
   * 仅用于提示当前界面；写入恢复快照时必须剥离——它不是服务端终态，刷新后由恢复器
   * 取回真正内容即可。
   */
  clientTransportErrorSuffix?: string;
  isThinking?: boolean;
  isThoughtExpanded?: boolean;
  processNarration?: string;
  processNarrationPending?: string;
  processTimeline?: ProcessTimelineItem[];
  isProcessNarrationExpanded?: boolean;
  isCitationsExpanded?: boolean;
  /**
   * 本次工具调用的生效超时秒数（后端 `agent_max_toolcall_timeout_seconds` 三级解析后的值）。
   * agentscopeSseHandlers 在收到 run_config 时写到消息上，时间线据此显示「超时 x 秒」。
   */
  agentMaxToolcallTimeoutSeconds?: number;
  thoughtStartTime?: number;
  thoughtDuration?: string;
  thinkingText?: string;
  agentName?: string;
  agentDisplayName?: string;
  agentType?: string;
  /** 智能体专属头像（历史接口下发）；为空则继承全局官方形象 */
  agentAvatarUrl?: string;
  isSavedReportResult?: boolean;
  turnType?: TurnType | string;
  hasDataOutput?: boolean;
  chatbiInsight?: ChatBIInsightMeta;
  chatbiMetadataGuide?: ChatBIMetadataGuidePayload;
  agentHandoff?: AgentHandoffNoticeData;
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
  feedback?: "up" | "down" | null;
  /** 历史接口或终态事件回传的轮次状态（用于区分可恢复挂起态与真正终态）。 */
  status?: string;
  timestamp?: string;
  isTimeLabel?: boolean;
  pendingPermission?: PendingToolPermission;
  pendingExternalExecution?: PendingExternalExecution;
  toolResultData?: Record<
    string,
    Array<{ block_id?: string; media_type?: string; data?: unknown; url?: string | null }>
  >;
  datasetNavigation?: DatasetNavigationPayload;
  permissionNotice?: PermissionNotice;
  /** 字段级权限：SELECT 里被剔除的字段（后端 permission_notice.omitted_columns）。 */
  omittedColumns?: string[];
  /** 用户手选的数据集被智能体绑定覆盖时的提示（后端 meta 事件下发）。 */
  metadataScopeNotice?: {
    mounted: string[];
    bound: string[];
    message?: string;
  };
  groundingBlocked?: GroundingBlockedPayload;
  reusableResultStatus?: {
    status: "saved" | "reused" | "fallback" | string;
    resultId?: string | null;
    originName?: string | null;
  };
  businessConfirmation?: BusinessConfirmationState;
  userQuestion?: UserQuestionState;
  /** 补全正文拆成小节时，「任务进度」小节是否被用户收起（默认展开）。 */
  userQuestionProgressCollapsed?: boolean;
  /** 补全正文拆成小节时，「待你确认」小节是否被用户收起（默认展开）。 */
  userQuestionPendingCollapsed?: boolean;
  _hasSilentlyRefreshed?: boolean;
}

export interface EmbedNoticeView {
  title: string;
  message: string;
}

export interface UrlAgentAccessErrorView {
  code: "AGENT_NOT_FOUND" | "AGENT_FORBIDDEN";
  message: string;
  agentKey: string;
  displayName?: string;
}
