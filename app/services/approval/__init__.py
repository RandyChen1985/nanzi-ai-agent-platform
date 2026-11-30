"""智能审批领域服务包。

- ``weaver``：泛微 / 流程中心 Portal 客户端（待办 / 详情 / 同意 / 驳回）
- ``domain``：审批领域编排（若存在）

领域 API 应调用本包，勿在运行时请求 Mozi HTTP。
"""

from __future__ import annotations

from app.services.approval.weaver import (
    ApproveRequest,
    ApproveResult,
    PendingItem,
    PendingQuery,
    PendingResult,
    PortalOidcHeaders,
    RecordDetail,
    RejectRequest,
    RejectResult,
    WeaverPortalClient,
    WeaverPortalConfig,
    approve,
    fetch_detail,
    load_config,
    query_pending,
    record_to_pending_item,
    reject,
)

__all__ = [
    "ApproveRequest",
    "ApproveResult",
    "PendingItem",
    "PendingQuery",
    "PendingResult",
    "PortalOidcHeaders",
    "RecordDetail",
    "RejectRequest",
    "RejectResult",
    "WeaverPortalClient",
    "WeaverPortalConfig",
    "approve",
    "domain",
    "fetch_detail",
    "load_config",
    "query_pending",
    "record_to_pending_item",
    "reject",
    "weaver",
]
