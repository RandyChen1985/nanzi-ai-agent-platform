"""流程中心 Portal DTO（与 Mozi adapter base 语义对齐）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class PendingQuery:
    """query_pending() 入参。"""

    user_identifier: str
    limit: int = 20
    offset: int = 0
    category: str | None = None
    portal_module: int = 1  # 1待办 7办结 8已办 9我的请求 10抄送 -9全部
    search_key: str | None = None
    request_id: str | None = None
    workflow_id: str | None = None
    show_ai_summary: bool = True


@dataclass(frozen=True)
class PendingItem:
    """query_pending() 列表单项。"""

    request_id: str
    title: str
    category: str
    category_label: str
    applicant_name: str
    applicant_id: str
    submitted_at: datetime
    summary: dict[str, Any] = field(default_factory=dict)
    urgency: str = "normal"
    external_url: str | None = None


@dataclass(frozen=True)
class PendingResult:
    """query_pending() 返回值。"""

    items: list[PendingItem]
    total: int
    system: str
    queried_at: datetime


@dataclass(frozen=True)
class ApproveRequest:
    """approve() 入参。"""

    request_id: str
    user_identifier: str
    comment: str = ""
    business_key: str = ""
    mobile_wflow_url: str = ""
    sys_code: str = ""
    workflow_name: str = ""
    main_data: list[dict[str, Any]] = field(default_factory=list)
    detail_data: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ApproveResult:
    """approve() 返回值。"""

    request_id: str
    success: bool
    message: str
    acted_at: datetime
    external_url: str | None = None
    form_required: bool = False
    form_required_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class RejectRequest:
    """reject() 入参。"""

    request_id: str
    user_identifier: str
    reason: str
    business_key: str = ""
    mobile_wflow_url: str = ""
    sys_code: str = ""
    workflow_name: str = ""
    reject_node_id: str = ""
    is_submit_direct: str = ""


@dataclass(frozen=True)
class RejectResult:
    """reject() 返回值。"""

    request_id: str
    success: bool
    message: str
    acted_at: datetime
    external_url: str | None = None
    form_required: bool = False
    form_required_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecordDetail:
    """fetch_detail() 返回值。"""

    request_id: str
    title: str
    category: str
    category_label: str
    status: str
    status_label: str
    applicant_name: str
    applicant_id: str
    submitted_at: datetime
    fields: dict[str, Any] = field(default_factory=dict)
    approval_trail: list[dict[str, Any]] = field(default_factory=list)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    external_url: str | None = None
