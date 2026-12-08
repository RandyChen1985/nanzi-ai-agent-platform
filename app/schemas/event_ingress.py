"""企业事件入站 / 查结局 / 门户管理相关的请求与应答模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, computed_field


class IngestResult(BaseModel):
    """``POST /api/v1/events/in/{source_key}`` 入站应答。

    - ``ignored=True``：映射无事件（如心跳 ping），未落库。
    - ``duplicate=True``：同一 ``(source_key, external_id)`` 已存在，不再入队。
    - ``queued=True``：本次命中路由并已入队派发。
    - ``event``：与 ``event_id`` 同值，便于对齐外部协议字段名。
    """

    event_id: Optional[str] = Field(
        default=None,
        description="平台事件编号；ignored 时为 null",
    )
    duplicate: bool = Field(False, description="是否命中幂等（同来源同业务 id 已存在）")
    routed: List[str] = Field(
        default_factory=list,
        description="命中的路由 id 列表（按优先级）",
    )
    queued: bool = Field(False, description="本次是否已入队异步派发")
    ignored: bool = Field(
        False,
        description="是否被忽略（如 ping，无标准事件）",
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def event(self) -> Optional[str]:
        """与 ``event_id`` 相同，供对接方按 ``event`` 字段读取。"""
        return self.event_id


# ---------------------------------------------------------------------------
# Portal: event sources
# ---------------------------------------------------------------------------

DispatchMode = Literal["direct", "orchestrated"]
IpPolicyAction = Literal["allow", "deny"]


class IpPolicyRule(BaseModel):
    pattern: str = Field(..., min_length=1)
    action: IpPolicyAction


class EventSourceCreate(BaseModel):
    source_key: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    description: Optional[str] = None
    enabled: bool = True
    verify_header: str = Field(default="x-signature", max_length=64)
    #: HMAC header value prefix (e.g. ``sha256=``); null/empty = no prefix.
    verify_prefix: Optional[str] = Field(default=None, max_length=32)


class EventSourceUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = None
    enabled: Optional[bool] = None
    verify_header: Optional[str] = Field(default=None, max_length=64)
    verify_prefix: Optional[str] = Field(default=None, max_length=32)
    ip_policy: Optional[List[IpPolicyRule]] = None


class EventSourceOut(BaseModel):
    id: str
    source_key: str
    name: str
    description: Optional[str] = None
    enabled: bool
    verify_header: str
    verify_prefix: Optional[str] = None
    #: Masked in portal serializers — never echoes ``plaintext:<raw>`` on GET.
    secret_ref: Optional[str] = None
    mapping_spec: Optional[Dict[str, Any]] = None
    mapping_draft: Optional[Dict[str, Any]] = None
    #: Portal field; persisted as ``ip_policy_json`` on the ORM row.
    ip_policy: Optional[List[IpPolicyRule]] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class EventSourceListData(BaseModel):
    items: List[EventSourceOut]
    total: int


class SecretRotateOut(BaseModel):
    """One-time plaintext return after rotate.

    ``secret_ref`` is stored as ``enc:v1:<ciphertext>`` (masked in this response).
    New rotates must not write ``plaintext:``. Remaining gap: credentials-center
    ``secret_key`` with grants/audit/rotation overlap.
    """

    secret: str
    secret_ref: str
    note: str = (
        "plaintext returned once; secret_ref stored as enc:v1: (at-rest). "
        "Gap: credentials-center secret_key / grants / audit not wired yet."
    )
    follow_up: str = "credentials center secret_key wiring"


class MappingDraftSave(BaseModel):
    mapping_draft: Dict[str, Any]


class MappingAssistRequest(BaseModel):
    """Config-time AI helper input: sample webhook + optional human hint."""

    sample_headers: Dict[str, str] = Field(default_factory=dict)
    sample_body: Dict[str, Any]
    user_hint: Optional[str] = None


class MappingAssistOut(BaseModel):
    """AI draft stored on ``mapping_draft`` only — never auto-publishes."""

    mapping_draft: Dict[str, Any]
    verify_header: Optional[str] = None
    verify_prefix: Optional[str] = None
    notes: Optional[str] = None
    discarded_fields: List[str] = Field(default_factory=list)
    source: EventSourceOut


class DryRunRequest(BaseModel):
    body: Dict[str, Any]
    headers: Optional[Dict[str, str]] = None
    persist: bool = False
    enqueue: bool = False
    verify: bool = False
    #: Prefer ``mapping_draft`` when True; fall back to published ``mapping_spec``.
    use_draft: bool = True


class DryRunMappedEvent(BaseModel):
    external_id: Optional[str] = None
    type: str
    subject: Optional[str] = None
    summary: Optional[str] = None
    detail: Optional[str] = None
    link: Optional[str] = None


class DryRunOut(BaseModel):
    ignored: bool = False
    events: List[DryRunMappedEvent] = Field(default_factory=list)
    routed: List[str] = Field(default_factory=list)
    verified: Optional[bool] = None
    persisted_event_id: Optional[str] = None
    queued: bool = False


class IntegrationProbeRequest(BaseModel):
    """Optional body override for admin 一键验通；默认由服务构造 nanzi-probe-* 载荷。"""

    body: Optional[Dict[str, Any]] = None


class IntegrationProbeStepOut(BaseModel):
    id: str
    ok: bool
    title: str
    detail: str
    skipped: bool = False


class IntegrationProbeOut(BaseModel):
    ok: bool
    steps: List[IntegrationProbeStepOut] = Field(default_factory=list)
    event_id: Optional[str] = None
    probe_external_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Portal: event routes
# ---------------------------------------------------------------------------


class EventRouteCreate(BaseModel):
    source_key: Optional[str] = Field(default=None, max_length=64)
    type_pattern: str = Field(..., min_length=1, max_length=128)
    dispatch_mode: DispatchMode = "direct"
    target_agent_id: str = Field(..., min_length=1, max_length=64)
    priority: int = 100
    enabled: bool = True
    prompt_template: Optional[str] = None


class EventRouteUpdate(BaseModel):
    source_key: Optional[str] = Field(default=None, max_length=64)
    type_pattern: Optional[str] = Field(default=None, min_length=1, max_length=128)
    dispatch_mode: Optional[DispatchMode] = None
    target_agent_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    priority: Optional[int] = None
    enabled: Optional[bool] = None
    prompt_template: Optional[str] = None


class EventRouteOut(BaseModel):
    id: str
    source_key: Optional[str] = None
    type_pattern: str
    dispatch_mode: str
    target_agent_id: str
    priority: int
    enabled: bool
    prompt_template: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class EventRouteListData(BaseModel):
    items: List[EventRouteOut]
    total: int


# ---------------------------------------------------------------------------
# Portal: event-source Markdown import / export
# ---------------------------------------------------------------------------


class SourceMdImportPreviewRequest(BaseModel):
    """Parse Markdown into a structured preview — never writes the DB."""

    markdown: str = Field(..., min_length=1)
    use_ai: bool = False


class SourceMdRoutePreview(BaseModel):
    type_pattern: str
    dispatch_mode: DispatchMode = "direct"
    target_agent_id: str
    priority: int = 100
    enabled: bool = True
    prompt_template: Optional[str] = None


class SourceMdDocumentPreview(BaseModel):
    """Flat document shape returned by preview / accepted by apply.document."""

    source_key: str
    name: str
    description: Optional[str] = None
    enabled: bool = True
    verify_header: str = "x-signature"
    verify_prefix: Optional[str] = None
    secret: Dict[str, Any] = Field(default_factory=dict)
    mapping: Dict[str, Any]
    routes: List[SourceMdRoutePreview] = Field(default_factory=list)


class SourceMdImportPreviewOut(BaseModel):
    document: SourceMdDocumentPreview
    warnings: List[str] = Field(default_factory=list)
    exists: bool = False
    source_id: Optional[str] = None


class SourceMdImportApplyRequest(BaseModel):
    """Apply a previewed document or raw Markdown (upsert by ``source_key``)."""

    markdown: Optional[str] = None
    document: Optional[Dict[str, Any]] = None
    use_ai: bool = False
    #: When True and the source already exists, keep DB ``enabled`` instead of MD.
    keep_enabled: bool = False


class SourceMdImportApplyOut(BaseModel):
    source: EventSourceOut
    routes: List[EventRouteOut] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    created: bool = False
    mapping_note: str = "映射已写入草稿，请试投后发布"


# ---------------------------------------------------------------------------
# Portal: inbound events
# ---------------------------------------------------------------------------


class InboundEventOut(BaseModel):
    id: str
    source_key: str
    external_id: str
    type: str
    subject: Optional[str] = None
    summary: Optional[str] = None
    detail: Optional[str] = None
    link: Optional[str] = None
    status: str
    route_hits: Optional[Any] = None
    dispatch: Optional[Any] = None
    raw_hash: Optional[str] = None
    raw_preview: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    outcome_query_count: int = 0
    outcome_query_last_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class InboundEventListData(BaseModel):
    items: List[InboundEventOut]
    total: int


class OutcomeQueryLogOut(BaseModel):
    id: str
    http_status: int
    deny_reason: Optional[str] = None
    matched_rule: Optional[str] = None
    event_status: Optional[str] = None
    client_ip: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class OutcomeQueryLogListData(BaseModel):
    items: List[OutcomeQueryLogOut]
    total: int


# ---------------------------------------------------------------------------
# Public: source polls what became of an event it sent
# ---------------------------------------------------------------------------


class EventOutcomeRun(BaseModel):
    """单次派发轮次（结局查询 ``runs[]`` 元素）。"""

    run: str = Field(..., description="运行编号；排队中可能为 pending")
    rule: str = Field(..., description="命中的路由编号")
    state: str = Field(
        ...,
        description="状态：queued（排队）/ done（成功）/ cancelled（失败终态）",
    )
    attempts: int = Field(0, description="已尝试次数")
    error: Optional[str] = Field(None, description="失败原因；成功时为 null")
    finishedAt: Optional[str] = Field(
        None, description="结束时间（ISO-8601）；未结束为 null"
    )
    output: Optional[str] = Field(
        None,
        description="智能体产出正文，全量透传；内容结构由 agent / skill 的输出契约决定，事件中心不解析。未结束为 null",
    )
    ext: Optional[Any] = Field(
        None,
        description="扩展字段（可选）：需要机器可读结构时由 skill 约定填入；默认 null",
    )
    events: Optional[List[Any]] = Field(
        None,
        description="本轮派生的新事件列表；当前版本结束时多为空数组，排队中为 null",
    )


class EventOutcomeOut(BaseModel):
    """``GET /api/v1/events/{event_id}`` 查结局应答。"""

    event: str = Field(..., description="平台事件编号（与入站应答中的 event 一致）")
    routed: List[str] = Field(
        default_factory=list, description="命中的路由编号列表"
    )
    paused: List[Any] = Field(
        default_factory=list, description="暂停相关路由；当前版本恒为空数组"
    )
    runs: List[EventOutcomeRun] = Field(
        default_factory=list, description="与本事件相关的派发轮次"
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "event": "35a98788-5a78-41a1-80b8-0981a32236f0",
                    "routed": ["6e292dc5-0d6d-4084-a5f5-a3e05ed78331"],
                    "paused": [],
                    "runs": [
                        {
                            "run": "ebb66a17-53dd-41ed-bb7e-23ff03a3f6c6",
                            "rule": "6e292dc5-0d6d-4084-a5f5-a3e05ed78331",
                            "state": "done",
                            "attempts": 1,
                            "error": None,
                            "finishedAt": "2026-11-19T07:08:49.863092Z",
                            "output": "已处理该 OA 审批事件……",
                            "ext": None,
                            "events": [],
                        }
                    ],
                }
            ]
        }
    }
