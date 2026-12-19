from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import List, Optional, Dict, Any, Literal
from datetime import datetime

from app.utils.group_name import GROUP_NAME_MAX_LEN, normalize_group_name

# --- Table/Column Schemas (Defined first for nesting) ---

# 维度角色枚举：与前端下拉、db-prod/V159 的列注释、build_table_schema_dict 的判定保持一致。
# 用 Literal 收敛取值，避免任意字符串落库后把语义带进 ChatBI 的 Schema/prompt。
DimensionRole = Literal["none", "time", "geo", "category", "identifier"]

class ColumnSchema(BaseModel):
    physical_name: str
    term: Optional[str] = None
    type: Optional[str] = "String"
    description: Optional[str] = None
    enums: Optional[List[Dict[str, Any]]] = None # [{"value": 1, "label": "Active"}]
    synonyms: Optional[List[str]] = []
    is_primary: Optional[bool] = False # Added field for UI
    dimension_role: Optional[DimensionRole] = "none"  # none/time/geo/category/identifier
    # max_length 必须与 DB 列宽度一致（meta_columns.hierarchy_group VARCHAR(100)），
    # 否则超长值会绕到数据库层才报错，表现为整张表保存 500。
    hierarchy_group: Optional[str] = Field(default=None, max_length=100)  # 同组字段构成下钻链
    hierarchy_order: Optional[int] = None  # 组内层级序号，从小到大=从粗到细

class TableCreate(BaseModel):
    physical_name: str
    term: Optional[str] = None
    description: Optional[str] = None
    synonyms: Optional[List[str]] = []
    partition_fields: Optional[List[str]] = []
    index_fields: Optional[List[str]] = []
    columns: List[ColumnSchema] = []

class TableResponse(TableCreate):
    id: int
    dataset_id: int
    model_config = ConfigDict(from_attributes=True)

# --- Metric Schemas ---

class MetricSchema(BaseModel):
    name: str 
    display_name: str
    description: Optional[str] = None
    calculation_logic: str = ""
    unit: Optional[str] = None
    tags: Optional[List[str]] = []

class MetricRecommendRequest(BaseModel):
    table_names: Optional[List[str]] = None
    user_prompt: Optional[str] = None

class MetricResponse(MetricSchema):
    id: int
    dataset_id: int
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)

# --- Relationship Schemas ---

class RelationshipSchema(BaseModel):
    source_table_id: int
    target_table_id: int
    join_condition: str
    join_type: str = "LEFT"
    description: Optional[str] = None

class RelationshipRecommendRequest(BaseModel):
    table_names: Optional[List[str]] = None
    user_prompt: Optional[str] = None
    strategy: Literal["strict", "smart"] = "strict"

class RelationshipResponse(RelationshipSchema):
    id: int
    dataset_id: Optional[int] = None  # Logical grouping
    model_config = ConfigDict(from_attributes=True)

# --- Dataset Schemas ---

class DatasetBase(BaseModel):
    name: str
    display_name: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = []
    # 业务分组：单值。tags 是多维打标（会进 AI 数据集目录），两者分工不同，不要合并
    group_name: Optional[str] = Field(default=None, max_length=GROUP_NAME_MAX_LEN)
    data_source: Optional[str] = "clickhouse"
    status: Optional[int] = 0
    enable_data_perm: Optional[bool] = False
    row_filter_config: Optional[Dict[str, Any]] = None

    @field_validator("group_name", mode="before")
    @classmethod
    def _normalize_group_name(cls, value):
        """业务分组归一：与工具 / 智能体 / MCP 同一口径（`app/utils/group_name.py`）。

        三个前端输入框都限了 64 字符，但接口可以被直接调用：全空格的 `"   "` 会在页签上
        变成一个看不见的空分组，超长则在 MySQL 严格模式下直接 500，而不是静默截断。
        """
        return normalize_group_name(value)

class DatasetCreate(DatasetBase):
    pass

class DatasetUpdate(BaseModel):
    display_name: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = None
    group_name: Optional[str] = Field(default=None, max_length=GROUP_NAME_MAX_LEN)
    data_source: Optional[str] = None
    status: Optional[int] = None
    enable_data_perm: Optional[bool] = None
    row_filter_config: Optional[Dict[str, Any]] = None

    @field_validator("group_name", mode="before")
    @classmethod
    def _normalize_group_name(cls, value):
        """业务分组归一：与工具 / 智能体 / MCP 同一口径（`app/utils/group_name.py`）。

        三个前端输入框都限了 64 字符，但接口可以被直接调用：全空格的 `"   "` 会在页签上
        变成一个看不见的空分组，超长则在 MySQL 严格模式下直接 500，而不是静默截断。
        """
        return normalize_group_name(value)

class DatasetResponse(DatasetBase):
    id: int
    created_at: datetime
    updated_at: datetime

    # RAGFlow Status
    rag_dataset_id: Optional[str] = None
    rag_synced_at: Optional[datetime] = None
    rag_sync_status: Optional[int] = 0
    rag_sync_notes: Optional[str] = None

    table_count: int = 0
    metric_count: int = 0
    relationship_count: int = 0

    # 资产质量治理分（巡检结算时写入；未巡检过则为 None）
    quality_score: Optional[int] = None
    quality_breakdown: Optional[Dict[str, Any]] = None
    quality_scored_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class DatasetOptionResponse(BaseModel):
    """会话资源等场景的轻量数据集选项（不含表/指标/关系统计）。"""

    id: int
    name: str
    display_name: Optional[str] = None
    description: Optional[str] = None
    data_source: Optional[str] = None
    status: Optional[int] = 1

    model_config = ConfigDict(from_attributes=True)

class DatasetDetailResponse(DatasetResponse):
    tables: Optional[List[TableResponse]] = []
    metrics: Optional[List[MetricResponse]] = []
    relationships: Optional[List[RelationshipResponse]] = []

# --- DB Import Schemas ---

class DBConnectionConfig(BaseModel):
    type: str # 'dameng', 'mysql', 'doris', 'clickhouse', 'oracle', 'sqlserver', 'postgresql'
    host: str
    port: int
    user: str
    password: str
    database: str

class DDLRequest(BaseModel):
    config: DBConnectionConfig
    tables: List[str]


# --- Batch Delete Schemas ---

class BatchDeleteTablesRequest(BaseModel):
    table_names: List[str]


class BatchDeleteMetricsRequest(BaseModel):
    metric_ids: List[int]


class BatchDeleteRelationshipsRequest(BaseModel):
    relationship_ids: List[int]


# --- Schema Drift Alerts & Inspection Schemas ---

class MetaDriftAlertResponse(BaseModel):
    id: int
    dataset_id: int
    table_id: Optional[int] = None
    table_name: str
    column_name: str
    drift_type: str  # missing_in_db, new_in_db, type_mismatch, table_missing_in_db, missing_comment
    source: str  # runtime, manual_inspection, cron_inspection
    error_sample: Optional[str] = None
    hit_count: int = 1
    status: int = 0  # 0: pending, 1: resolved, 2: ignored, 3: ignore_expired, 4: auto_closed
    dataset_name: Optional[str] = None
    ignored_at: Optional[datetime] = None
    ignored_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


DriftResolutionAction = Literal["drop_column", "add_column", "sync_type", "ignore", "drop_table", "update_comment"]


class ResolveDriftAlertRequest(BaseModel):
    action: DriftResolutionAction
    # add_column 场景下，管理员确认（或修改）后的字段业务信息；
    # 缺省时沿用当前后端默认逻辑（物理注释 → 英文物理名兜底）。
    term: Optional[str] = None
    description: Optional[str] = None
    synonyms: Optional[List[str]] = None


class BatchResolveDriftAlertsRequest(BaseModel):
    action: DriftResolutionAction
    drift_type: Optional[str] = None  # missing_in_db, new_in_db, type_mismatch, table_missing_in_db, missing_comment
    alert_ids: Optional[List[int]] = None
    # 批量录入（add_column）时，是否自动为物理库无注释的字段调用 AI 补全中文名与描述（缺省 True）
    auto_ai: bool = True


class BatchUnignoreDriftAlertsRequest(BaseModel):
    """批量取消忽略：把已忽略的漂移告警恢复为待处理。"""

    alert_ids: List[int] = Field(..., min_length=1, description="要取消忽略的告警 ID 列表")


class AnalyzeColumnRequest(BaseModel):
    """对单个物理新增字段发起 LLM 语义分析的请求体。"""

    # 可选：是否附带样例值辅助理解；缺省 True（读空表/失败时自动降级为仅名+类型）
    with_samples: bool = True


class AnalyzeColumnResponse(BaseModel):
    """单个物理新增字段的 AI 语义分析预览结果，供管理员确认/修改后再落库。"""

    alert_id: int
    dataset_id: int
    dataset_name: Optional[str] = None
    table_name: str
    column_name: str
    physical_type: Optional[str] = None
    comment: Optional[str] = None
    sample_values: List[Any] = Field(default_factory=list)
    term: Optional[str] = None
    description: Optional[str] = None
    synonyms: List[str] = Field(default_factory=list)
    llm_succeeded: bool = False
    ai_error: Optional[str] = None
    # 上下文（同表其它字段的中文术语），供前端展示提示，也可用于拼装提示词
    sibling_terms: List[str] = Field(default_factory=list)


class AnalyzeUpdateCommentResponse(BaseModel):
    """备注缺失字段（missing_comment 告警）的补充分析预览结果，供管理员确认/修改后再落库。

    策略：物理库已有有效备注时直接采用（from_source='physical'）；否则由 LLM 依据现有
    业务术语、类型与样例值推断中文业务描述（from_source='ai'）；均无效时为 'none'。
    """

    alert_id: int
    dataset_id: int
    dataset_name: Optional[str] = None
    table_name: str
    column_name: str
    physical_type: Optional[str] = None
    comment: Optional[str] = None
    sample_values: List[Any] = Field(default_factory=list)
    # 该字段现有的业务术语（保留，不在此流程改动）
    current_term: Optional[str] = None
    # 该字段当前备注
    current_description: Optional[str] = None
    # 建议的中文业务描述
    description: Optional[str] = None
    synonyms: List[str] = Field(default_factory=list)
    # 结果来源：physical=物理库注释优先, ai=LLM 推断, none=均无有效结果
    from_source: Literal["physical", "ai", "none"] = "none"
    llm_succeeded: bool = False
    ai_error: Optional[str] = None
    # 上下文（同表其它字段的中文术语）
    sibling_terms: List[str] = Field(default_factory=list)


class DriftSummaryResponse(BaseModel):
    total_pending: int
    datasets: Dict[int, int]  # dataset_id -> pending alert count


class InspectionStartResponse(BaseModel):
    task_id: str
    dataset_id: int
    message: str = "巡检任务已启动"


class CronInspectionConfigResponse(BaseModel):
    enabled: bool = False
    cron_expr: str = "0 2 * * *"
    task_id: Optional[int] = None
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    run_count: int = 0
    health_status: str = "unknown"
    last_status: Optional[str] = None
    last_message: Optional[str] = None
    last_error: Optional[str] = None
    notification_channels: List[str] = Field(default_factory=lambda: ["portal"])


class CronInspectionConfigRequest(BaseModel):
    enabled: bool
    cron_expr: str = "0 2 * * *"
    notification_channels: Optional[List[str]] = Field(default_factory=lambda: ["portal"])


class RecommendColumnSemanticRequest(BaseModel):
    """为表中的某个字段推荐语义的请求体。"""

    table_name: str
    column_name: str
    physical_type: Optional[str] = None
    current_term: Optional[str] = None
    current_description: Optional[str] = None
    with_samples: bool = True


class RecommendColumnSemanticResponse(BaseModel):
    """字段语义推荐结果响应体。"""

    dataset_id: int
    dataset_name: Optional[str] = None
    table_name: str
    column_name: str
    physical_exists: bool = False
    physical_type: Optional[str] = None
    comment: Optional[str] = None
    sample_values: List[Any] = Field(default_factory=list)
    current_term: Optional[str] = None
    current_description: Optional[str] = None
    term: Optional[str] = None
    description: Optional[str] = None
    synonyms: List[str] = Field(default_factory=list)
    llm_succeeded: bool = False
    error_message: Optional[str] = None
    sibling_terms: List[str] = Field(default_factory=list)




# --- Dataset Clone Schemas ---
#
# 「复制新建」提交的是用户在向导里改完的**整份草稿**，不是「复制哪些 id」：
# 中间步骤允许改术语/描述、删表、删关系、改指标，保存时以草稿为准。
# 关系用物理表名做引用（表 id 会重新生成），join_condition 原样保留。

class CloneRelationshipPayload(BaseModel):
    source_table: str
    target_table: str
    join_condition: str = ""
    join_type: str = "LEFT"
    description: Optional[str] = None


class CloneDatasetRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    display_name: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = None
    tags: Optional[List[str]] = []
    # 复制时默认沿用源数据集的分组（前端向导里可改）
    group_name: Optional[str] = Field(default=None, max_length=GROUP_NAME_MAX_LEN)
    data_source: Optional[str] = Field(default=None, max_length=50)
    tables: List[TableCreate] = []
    relationships: List[CloneRelationshipPayload] = []
    metrics: List[MetricSchema] = []
    # 行级策略属于「数据集自身配置」，默认不继承（绑了具体部门/人，复制易越权）
    copy_permissions: bool = False
    # detail: 数据集 1 条 + 每张表/关系/指标各 1 条；summary: 只写 1 条汇总
    log_mode: Literal["detail", "summary"] = "detail"


    @field_validator("group_name", mode="before")
    @classmethod
    def _normalize_group_name(cls, value):
        """业务分组归一：与工具 / 智能体 / MCP 同一口径（`app/utils/group_name.py`）。

        三个前端输入框都限了 64 字符，但接口可以被直接调用：全空格的 `"   "` 会在页签上
        变成一个看不见的空分组，超长则在 MySQL 严格模式下直接 500，而不是静默截断。
        """
        return normalize_group_name(value)

class BatchDeleteDatasetsRequest(BaseModel):
    """批量删除数据集：一次最多 100 个，重复 id 自动去重。"""

    ids: List[int] = Field(default_factory=list)
