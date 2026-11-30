"""流程中心 Portal 客户端门面：模块级 ``query_pending`` / ``fetch_detail`` / ``approve`` / ``reject``。

实现委托 ``WeaverPortalClient``（``client.py``），便于调用方按函数风格使用，
并与 Mozi ``portal_workflow`` 语义对齐。
"""

from __future__ import annotations

from typing import Any

import httpx

from app.services.approval.weaver.client import (
    API_KEY_APPROVE,
    API_KEY_DETAIL,
    API_KEY_REJECT,
    API_KEY_TODO_LIST,
    WeaverPortalClient,
    assert_portal_success,
    write_todo_host_mismatch,
)
from app.services.approval.weaver.config import WeaverPortalConfig, load_config
from app.services.approval.weaver.constants import (
    PORTAL_ERRNO_CLIENT,
    PORTAL_ERRNO_FORM_REQUIRED,
    PORTAL_ERRNO_SUCCESS,
    PORTAL_ERRNO_TRANSPORT,
    PORTAL_ERRNO_UNAUTHORIZED,
    PORTAL_MODULE_PENDING,
)
from app.services.approval.weaver.oidc import PortalOidcHeaders
from app.services.approval.weaver.types import (
    ApproveRequest,
    ApproveResult,
    PendingQuery,
    PendingResult,
    RecordDetail,
    RejectRequest,
    RejectResult,
)


def _client(
    config: WeaverPortalConfig | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> WeaverPortalClient:
    return WeaverPortalClient(config=config or load_config(), transport=transport)


async def query_pending(
    *,
    oidc: PortalOidcHeaders,
    query: PendingQuery,
    config: WeaverPortalConfig | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> PendingResult:
    return await _client(config, transport=transport).query_pending(oidc=oidc, query=query)


async def fetch_detail(
    *,
    oidc: PortalOidcHeaders,
    request_id: str,
    category: str = "pulsar",
    config: WeaverPortalConfig | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> RecordDetail:
    return await _client(config, transport=transport).fetch_detail(
        oidc=oidc,
        request_id=request_id,
        category=category,
    )


async def approve(
    *,
    oidc: PortalOidcHeaders,
    request: ApproveRequest,
    config: WeaverPortalConfig | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ApproveResult:
    return await _client(config, transport=transport).approve(oidc=oidc, request=request)


async def reject(
    *,
    oidc: PortalOidcHeaders,
    request: RejectRequest,
    config: WeaverPortalConfig | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> RejectResult:
    return await _client(config, transport=transport).reject(oidc=oidc, request=request)


__all__ = [
    "API_KEY_APPROVE",
    "API_KEY_DETAIL",
    "API_KEY_REJECT",
    "API_KEY_TODO_LIST",
    "PORTAL_ERRNO_CLIENT",
    "PORTAL_ERRNO_FORM_REQUIRED",
    "PORTAL_ERRNO_SUCCESS",
    "PORTAL_ERRNO_TRANSPORT",
    "PORTAL_ERRNO_UNAUTHORIZED",
    "PORTAL_MODULE_PENDING",
    "WeaverPortalClient",
    "approve",
    "assert_portal_success",
    "fetch_detail",
    "query_pending",
    "reject",
    "write_todo_host_mismatch",
]
